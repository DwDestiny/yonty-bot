#!/usr/bin/env python3
"""主判定流程与拒绝/放行回执组装（范围能力、配置、deny_extra、搜索锁定目录、读边界与拒绝文案）。

Input:  tool_input/范围/配置与事件上下文
Output: 判定结果、拒绝原因、更新后的输入与放行标记
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    'is_box_spec', 'is_default_scope', 'scope_harness', 'scope_caps',
    'event_capability', 'is_internal', 'internal_shape_ok', 'config',
    'extra_denied', 'SEARCH_CAPS', 'SEARCH_EXCLUDE_KEY', 'locked_dirs',
    'search_hits_locked', 'search_exclusion', 'UPDATED', 'SERVICE_MARK',
    'needs_shell_box', 'ok', 'shell_read_boundary_deny', 'read_boundary_deny',
    'deny_record', 'fetch_ext_hit', 'literal_paths', 'request_scope_ok',
    'review_scope', 'default_native_allowed',
)

def is_box_spec(sc):
    """只为搭沙箱写的范围（BoxSpec）：精确的旧空范围，或者新写法（box_only 为真、没有工具名单、三个名单都空）。形状差一点都不算，下面照权限范围判。"""
    if not isinstance(sc, dict): return False
    return sc == {"read": [], "actions": [], "devices": []} or (sc.get("box_only") is True and "tools" not in sc and "caps" not in sc
                                                               and all(sc.get(k) == [] for k in ("read", "actions", "devices")))

def is_default_scope(sc):
    """默认成员的范围：v2 头写全（版本 2、词表版本在册、冻结号），profile 是 default、caps 是 *，不带读边界和工具名单。"""
    if not isinstance(sc, dict) or sc.get("profile") != "default" or sc.get("caps") != "*" or sc.get("read") or sc.get("tools") or sc.get("enforce_read"): return False
    pc = sg._pc()
    if not pc or sc.get("scope_version") != 2 or sc.get("caps_catalog") not in pc.CAPS_CATALOGS: return False
    return isinstance(sc.get("freeze_id"), str) and bool(sc["freeze_id"])

def scope_harness(sc):
    """这一次调用属于哪家非 Claude harness。优先认服务开工时写进环境的 YB_HARNESS；直接喂钩子的范围文件用冻结时写下的 harness。"""
    pc = sg._pc()
    h = str(os.environ.get("YB_HARNESS") or sc.get("harness") or "").strip().lower()
    return h if pc and h in pc.HARNESS_NAMES and h != "claude" else ""

def scope_caps(sc):
    """范围文件给出的原子能力。v2 直接按冻结词表展开；旧 tools 严格翻译，大小写和别名不归一；翻译不了按空处理（失败关闭）。
    手写 scope 里 caps 与 tools 并存时，tools 里升级前留下的无效限定（Read(/x)、Bash()）照旧不认：它对应的能力没有别的有效写法给过，就从 caps 里也扣掉。"""
    pc = sg._pc()
    if not pc: return []
    if sc.get("profile") == "default" and not sg.is_default_scope(sc): return []
    if "caps" in sc:
        if sc.get("caps") == "*": return []   # 形状不对的 * 不当全量能力放；默认范围在前面已经单独放行
        caps = pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    elif "tools" in sc:
        caps = pc.translate_legacy_tools([] if sc.get("tools") is None else sc.get("tools"))
        if sc.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")   # 旧范围里已批的具体 MCP 名单不能因能力化变窄
    else:
        return []
    blocked = pc.legacy_spec_blocked_caps(sc.get("tools") or [])
    return [c for c in caps if c not in blocked]

def event_capability(harness):
    """这次事件的中立能力。适配器已经标出的以它为准；否则先查原生名，再接受这家有原生等价物的 Claude 形状。"""
    pc = sg._pc()
    if not pc: return ""
    marked = str(sg.data.get("yb_capability") or "")
    if marked: return marked
    h = harness or "claude"
    if sg.tool.startswith("mcp__"): return "mcp.use"
    return pc.event_capability(h, sg.native_tool)

def is_internal(cap):
    pc = sg._pc()
    return pc and cap == pc.INTERNAL_PLAN and sg.tool in pc.INTERNAL_PLAN_TOOLS

def internal_shape_ok():
    """command_status 只查询既有命令：不能借参数表塞进一条新命令。"""
    if sg.tool != "command_status": return True
    ti = sg.data.get("tool_input") or {}
    allowed = {"command_id", "id", "job_id", "pid", "run_id", "wait", "timeout"}
    return isinstance(ti, dict) and all(k in allowed for k in ti)

def config():
    path = os.environ.get("FCB_CONFIG")
    if not path: return {}
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception:
        sg.block(sg.tr("scope.instance_config_unreadable"))

def extra_denied(cap, ti, cwd, cfg, failclosed=True, strict_shell=False):
    """实例 deny_extra。规则和本次能力无关才跳过；非 Claude harness 有关但判不了时整个能力拒，Claude 的这类规则交给原生权限判。"""
    pc = sg._pc()
    if not pc: return True
    for rule in cfg.get("deny_extra") or []:
        if not isinstance(rule, str): continue
        rcaps, spec = pc.permission_rule_caps(rule)
        if cap not in rcaps: continue
        if cap == "shell.exec" and not strict_shell: continue   # Claude 的 Bash deny 已由原生 permissions 判；这里不加新口径
        if not sg.rule_spec_judgable(cap, spec):
            if failclosed: return True
            continue
        if sg.rule_match(rule, cap, ti, cwd, strict_shell=strict_shell): return True
    return False

SEARCH_CAPS = ("fs.search.content", "fs.search.path", "fs.search.list")
# 非 Claude 搜索类工具的排除参数：带得了的写参数名（钩子给这次调用带上锁住的目录）；None 是带不了，只能拒。
# 依据是真机工具定义（tests/fixtures/p1b_mr2）：Devin grep 只有 case_insensitive/context_lines/glob_pattern/max_results/output_mode/path/pattern，
# find_file_by_name 只有 path/pattern；agy 的 grep_search/find_by_name/list_dir 只有名字、没登记到输入定义，按带不了算。没登记的一律按带不了。
# Devin grep 的 glob_pattern 是排除参数：写 !**/目录名/** 就不搜这个目录（“MR5 开工前”裁定 1：能带排除就带，不整拒）。
SEARCH_EXCLUDE_KEY = {
    ("devin", "grep"): "glob_pattern", ("devin", "find_file_by_name"): None,
    ("agy", "grep_search"): None, ("agy", "find_by_name"): None, ("agy", "list_dir"): None,
    ("zcode", "Grep"): None, ("zcode", "Glob"): None,
}

def locked_dirs(cap, cfg):
    """实例 deny_extra 里被这次搜索类能力盖到的“锁住的目录”：Read(目录) 或 Read(目录/**) 这种写死一个目录的规则，返回真实路径；
    带通配的规则（**/.private/**）定不出是哪个目录，返回None，调用方按整个搜索都可能在锁住的目录里处理。"""
    pc = sg._pc()
    out, wild = [], False
    for rule in cfg.get("deny_extra") or []:
        if not isinstance(rule, str): continue
        rcaps, spec = pc.permission_rule_caps(rule)
        if cap not in rcaps or not spec: continue
        d = os.path.expanduser(spec)
        if d.startswith("//"): d = d[1:]
        core = d[:-3] if d.endswith(os.sep + "**") else d   # 结尾的 /** 是“这个目录往下都锁”，不算定不出目录的通配
        if any(c in core for c in "*?["):
            wild = True   # 别处带通配，定不出锁的是哪个目录：按失败关闭，交给调用方整个拒
            continue
        out.append(sg._real(core.rstrip(os.sep) or os.sep))
    return sorted(set(out)), wild

def search_hits_locked(cap, ti, cwd, cfg):
    """这次搜索或列目录会不会露出锁住的目录里的东西：搜索根（或搜索根的上级）盖住了被锁的目录，或者规则带通配定不出目录。
    返回 (盖住的锁住目录, 是不是带通配定不出)。"""
    dirs, wild = sg.locked_dirs(cap, cfg)
    roots = sg.event_paths(ti, cwd) or [sg._real(cwd)]
    return [d for d in dirs if any(sg.under(d, r) for r in roots)], wild

def search_exclusion(harness, native_tool, ti, locked):
    """给这次搜索带上排除（能带就带）：这家这个工具有排除参数时返回改好的 tool_input，带不了返回 None。
    调用方已经写了这个参数（自己挑了要搜哪些文件）时排除和它并不成一条：按带不了算，交给调用方拒。"""
    key = sg.SEARCH_EXCLUDE_KEY.get((harness, native_tool))
    if not key or not locked: return None
    upd = dict(ti or {})
    if str(upd.get(key) or "").strip(): return None
    names = [os.path.basename(d.rstrip(os.sep) or os.sep) for d in locked]
    if any(not n or any(c in n for c in "*?[!") for n in names): return None   # 目录名里带通配符，排除写不准：不猜
    upd[key] = " ".join("!**/" + n + "/**" for n in dict.fromkeys(names))
    return upd

UPDATED = []   # 带上排除后改过的参数：记在这里，最后放行时一起交回（中间的能力白名单、读边界照旧按原来的根判完）

SERVICE_MARK = "yb-service-control"   # 放行时交给适配器的标记：这条命令是本实例的服务通道。agy、Devin 的适配器据此不把它改写进沙箱（P1b MR6）

def needs_shell_box():
    """这份调用要不要 shell 读边界（P1b MR6）：Claude 不要；服务写了 YB_SHELL_BOX 就要（跟 agents.shell_boundary_required 单一真源一致，
    定时任务同样带这个箱）；否则按范围判：非 Claude、不是默认范围、带读边界并且给了 shell.exec。只为搭沙箱的范围、形状不对的不要。"""
    if not sg.harness: return False
    if str(os.environ.get("YB_SHELL_BOX") or "").strip(): return True
    if sg.sc.get("profile") == "default" or sg.sc.get("caps") == "*": return False
    try: caps = set(sg.scope_caps(sg.sc))
    except ValueError: return True   # 范围的能力读不出：按要边界算（失败关闭），下面的能力白名单同样什么都不放
    return "shell.exec" in caps and bool(sg.sc.get("profile") == "scoped" or sg.sc.get("enforce_read") or sg.sc.get("read"))

def ok(reason=""):
    """放行。带上了排除的，把改过的参数交回给智能体（PreToolUse 的 updatedInput）；带不了又必须带的在前面已经拦了。
    reason 非空是给适配器的标记（服务通道命令），只在要 shell 读边界的范围下写，别的范围照旧什么都不输出。"""
    if sg.UPDATED: sys.stdout.write(json.dumps({"hookSpecificOutput": sg.UPDATED[-1]}, ensure_ascii=False))
    elif reason: sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecisionReason": reason}}))
    sys.exit(0)

def shell_read_boundary_deny(shell_hits, sc, cwd, cfg, inst):
    """带范围成员的 shell 命令：读的路径在宿主上真存在、不在它看得到的范围里（工作树、仓库、已批准读范围、add_dirs、
    公共运行文件）也不在系统目录里，当场按 Read 同一口径拒绝并给出申请命令。只判解析器认出的读目标（写目标、说明文字、
    提交说明、安全 heredoc 正文不在里面）；宿主上不存在的路径放行让命令自己报没有这个文件（bwrap 箱内看不到宿主项目外
    文件，带 YB_IN_BOX=1 时不再按存在与否跳过，直接给出申请命令；箱内自己的 /tmp 不拦）；凭据、私密路径照旧由前面的
    凭据/私密护栏拒，跳过去，不给申请命令也不透露它存不存在。忽略哪些路径只有 _shell_read_ignored 一份判法。
    解析失败（超长、嵌套过深）或有效读路径超过 256 个时 read_failed 为真：已经采集到的越界路径照旧逐个拒并给申请命令；
    没有命中具体路径也按失败关闭拒绝，说明读边界拆不清请拆短命令。"""
    shell_hits = shell_hits if isinstance(shell_hits, dict) else {}
    read_paths = shell_hits.get("read_paths") or ()
    if not read_paths and not shell_hits.get("read_failed"): return
    ignored = sg._shell_read_ignored(sc, cwd, cfg, inst)
    for p in read_paths:
        if sg.private_shape(p, cfg, inst, read=True): sg.block(sg.tr("scope.instance_path"))
        if ignored(p): continue
        sg.block(sg.read_boundary_deny(p, sc))
    if shell_hits.get("read_failed"): sg.block(sg.tr("scope.read_boundary_unclear"))

def read_boundary_deny(p, sc):
    """读边界拦下的原因。有成员归属的任务（含挂在成员上的定时运行）把那条申请命令直接写进拒绝的话里，成员名、路径都填好：
    权限不够要主动申请，不该直接卡住。独立/无归属（或挂在无权限成员上）的定时运行不给不存在的 member 命令，但同样把路径记进发件箱，
    等交回卡住时服务按记录替它走 schedread 审批。凭据、实例目录这类申请不了的在 instance_policy 里已经先拒了，走不到这里。
    认得出是哪件任务（FCB_TASK_ID）时再把路径记进本任务的发件箱：箱里只有它写得进服务。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py、outbox.py 在它上一层
    if not sc.get("member"):
        if sg.sched: sg.deny_record(root, p)
        return sg.tr("scope.read_boundary")
    failed = sg.deny_record(root, p)
    # 每个要照抄进 shell 的词都过 shlex.quote：实例目录、成员名带空格时命令才拆得对。--read 是“空格分开的多个路径”：被拦的路径带空白、引号时要 quote 两层
    # （里层给 --read 的名单，走 permcaps.join_paths；外层给 shell），普通路径原样不变。--why 的占位不 quote（中文实例是 --why 理由），英文的 <reason> 词表里自带引号
    pc = sg._pc()
    cmd = " ".join(["python3", shlex.quote(os.path.join(root, "tasks.py")), "member", "--do", "set", "--name", shlex.quote(str(sc["member"])), "--read",
                    shlex.quote(pc.join_paths([p]) if pc else p), "--why", sg.tr("scope.apply_why")])
    return sg.tr("scope.read_boundary_apply", path="".join(c if c.isprintable() else "?" for c in p)[:200], cmd=cmd) + (sg.tr("scope.deny_record_failed", why=failed) if failed else "")

def deny_record(root, p):
    """把被读边界拦下的路径记进本任务的发件箱（op 是 guard_denied，服务记到任务记录的 guard_denied 上）。记不成不影响拦截：返回原因，
    拒绝的话里带上它（成员看得到服务不会替它申请，自己申请这条路还在）。不在任务里跑、或这件任务没有发件箱时返回空串。"""
    tid = os.environ.get("FCB_TASK_ID") or ""
    if not tid.isdigit(): return ""
    d = os.path.join(root, "state", "tasks", tid)
    if not os.path.isfile(os.path.join(d, "outbox.jsonl")): return ""
    try:
        spec = importlib.util.spec_from_file_location("fcb_outbox_scope_guard", os.path.join(root, "outbox.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        m.request(d, {"op": "guard_denied", "path": p}, 0)
        return ""
    except Exception as e:
        return f"{type(e).__name__}: {e}"[:200]

def fetch_ext_hit(cwd):
    """这次写是不是落在任务工作树的 _ext/ 服务只读副本里。原始路径按词面归一再判：_ext 被换成软链接也不能绕过去。"""
    root = os.path.normpath(os.path.join(os.path.abspath(cwd or os.getcwd()), "_ext"))
    vals = []
    for k in ("file_path", "path", "notebook_path"):
        v = sg.ti.get(k)
        if isinstance(v, str) and v: vals.append(v)
    for v in vals:
        p = os.path.normpath(os.path.abspath(os.path.join(cwd, os.path.expanduser(v))))
        if p == root or p.startswith(root.rstrip(os.sep) + os.sep): return True
    return any(sg.under(p, root) for p in sg.paths)

def literal_paths(cwd):
    """这次事件写的原样路径（只展开 ~ 和 ..，不解软链），外加只解上级目录软链的写法。"""
    out = []
    for v in [sg.ti.get(k) for k in ("file_path", "path", "notebook_path")] + [sg.data.get("yb_raw_path")]:   # 后一个是适配层带来的原样路径（Devin、Pi 交来的 file_path 已经解过软链）
        if not isinstance(v, str) or not v: continue
        p = os.path.normpath(os.path.join(os.path.abspath(cwd or os.getcwd()), os.path.expanduser(v)))
        home = os.path.expanduser("~")
        out += [p] + ([os.path.join(sg._cred_home(), os.path.relpath(p, home))] if sg.under(p, home) else [])
    return out

def request_scope_ok(sc, cwd, cfg):
    """Devin request_scope 是一次性边界申请：按目标路径的读/写边界现判，不留下永久放行。"""
    ti = sg.data.get("tool_input") or {}
    paths = sg.event_paths(ti, cwd)
    if not paths: return False
    if sg.tool in sg.WRITE: return all(sg.write_boundary_ok(p, sc, cwd) for p in paths)
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or [])
    return all(any(sg.under(p, x) for x in roots if isinstance(x, str) and x) for p in paths)

def review_scope(sc):
    caps = set(sg.scope_caps(sc))
    legacy = sc.get("tools")
    if isinstance(legacy, list) and set(legacy) == {"Read", "Grep", "Glob"}: return True
    return bool(caps) and caps == {"fs.read.file", "fs.search.content", "fs.search.path"}

def default_native_allowed(sc):
    """默认范围下，非 Claude harness 只放映射表内、caps * 覆盖的能力；表外名字拒。Claude 默认成员不在这里收窄。"""
    pc, harness = sg._pc(), sg.scope_harness(sc)
    if not pc or not harness: return True
    cap = sg.event_capability(harness)
    if cap == pc.INTERNAL_PLAN: return sg.is_internal(cap)
    if not cap: return False
    caps = pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    return cap in caps and pc.mapping_state(harness, cap) == "tools"
