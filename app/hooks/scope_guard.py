#!/usr/bin/env python3
"""PreToolUse 钩子：定时任务和带权限的成员的一次运行按中立能力判定。

Input:  Claude Code 形状的 PreToolUse JSON（stdin）；环境变量 FCB_SCHEDULE、FCB_SCOPE（范围文件）、YB_HARNESS
Output: 违规时 exit 2，stderr 写原因；否则 exit 0
Pos:    实例钩子，claude-settings.json 的 PreToolUse（matcher "*"）引用。原生工具名先归一成 permcaps 原子能力，再按
        TaskScope 能力、角色能力 deny、实例通用护栏同一条次序判定；映射表外的名字按未知工具拒绝。Claude 默认成员保持原行为。
"""
import json, os, re, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

WRITE = ("Edit", "Write", "MultiEdit", "NotebookEdit")
ALWAYS = ("TodoWrite", "ToolSearch")
data = json.load(sys.stdin)
tool = data.get("tool_name", "")
native_tool = str(data.get("yb_native_tool") or tool)


def block(msg):
    sys.stderr.write(msg + " 被拦了不要绕路。\n"); sys.exit(2)


def is_box_spec(sc):
    """只为搭沙箱写的范围（BoxSpec）：精确的旧空范围，或者新写法（box_only 为真、没有工具名单、三个名单都空）。形状差一点都不算，下面照权限范围判。"""
    if not isinstance(sc, dict): return False
    return sc == {"read": [], "actions": [], "devices": []} or (sc.get("box_only") is True and "tools" not in sc and "caps" not in sc
                                                               and all(sc.get(k) == [] for k in ("read", "actions", "devices")))


_PC = []


def _pc():
    """实例根目录的能力词表（permcaps.py）：按文件路径取一次。读不到返回 None，调用方按最窄处理。"""
    if not _PC:
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，词表在它上一层
        try:
            spec = importlib.util.spec_from_file_location("fcb_permcaps_scope_guard", os.path.join(root, "permcaps.py"))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _PC.append(m)
        except Exception: _PC.append(None)
    return _PC[0]


def is_default_scope(sc):
    """默认成员的范围：v2 头写全（版本 2、词表版本在册、冻结号），profile 是 default、caps 是 *，不带读边界和工具名单。"""
    if not isinstance(sc, dict) or sc.get("profile") != "default" or sc.get("caps") != "*" or sc.get("read") or sc.get("tools") or sc.get("enforce_read"): return False
    pc = _pc()
    if not pc or sc.get("scope_version") != 2 or sc.get("caps_catalog") not in pc.CAPS_CATALOGS: return False
    return isinstance(sc.get("freeze_id"), str) and bool(sc["freeze_id"])


def scope_harness(sc):
    """这一次调用属于哪家非 Claude harness。优先认服务开工时写进环境的 YB_HARNESS；直接喂钩子的范围文件用冻结时写下的 harness。"""
    pc = _pc()
    h = str(os.environ.get("YB_HARNESS") or sc.get("harness") or "").strip().lower()
    return h if pc and h in pc.HARNESS_NAMES and h != "claude" else ""


def scope_caps(sc):
    """范围文件给出的原子能力。v2 直接按冻结词表展开；旧 tools 精确翻译，翻译不了按空处理（失败关闭）。"""
    pc = _pc()
    if not pc: return []
    if sc.get("profile") == "default" and not is_default_scope(sc): return []
    if "caps" in sc:
        if sc.get("caps") == "*": return []   # 形状不对的 * 不当全量能力放；默认范围在前面已经单独放行
        return pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    if "tools" in sc: return pc.translate_legacy_tools([] if sc.get("tools") is None else sc.get("tools"))
    return []


def event_capability(harness):
    """这次事件的中立能力。适配器已经标出的以它为准；否则先查原生名，再接受这家有原生等价物的 Claude 形状。"""
    pc = _pc()
    if not pc: return ""
    marked = str(data.get("yb_capability") or "")
    if marked: return marked
    h = harness or "claude"
    if tool.startswith("mcp__"): return "mcp.use"
    return pc.event_capability(h, native_tool)


def is_internal(cap):
    pc = _pc()
    return pc and cap == pc.INTERNAL_PLAN and tool in pc.INTERNAL_PLAN_TOOLS


def internal_shape_ok():
    """command_status 只查询既有命令：不能借参数表塞进一条新命令。"""
    if tool != "command_status": return True
    ti = data.get("tool_input") or {}
    allowed = {"command_id", "id", "job_id", "pid", "run_id", "wait", "timeout"}
    return isinstance(ti, dict) and all(k in allowed for k in ti)


def config():
    path = os.environ.get("FCB_CONFIG")
    if not path: return {}
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception:
        block("instance config is unreadable")


def instance_root(cfg):
    cp = os.environ.get("FCB_CONFIG")
    if cp: return os.path.realpath(os.path.dirname(os.path.abspath(cp)))
    return os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def realpath(p, cwd):
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(str(p or ""))))


def under(p, root):
    root = os.path.realpath(os.path.expanduser(str(root or "")))
    return bool(root) and (p == root or p.startswith(root.rstrip(os.sep) + os.sep))


def event_paths(ti, cwd):
    """结构化文件/搜索事件涉及的路径。写类只取目标路径；搜索类凡是像路径的参数都核。"""
    out = []
    for k in ("file_path", "path", "notebook_path"):
        if isinstance(ti.get(k), str) and ti.get(k): out.append(realpath(ti[k], cwd))
    if tool in ("Grep", "Glob", "LS"):
        skip = {"pattern", "regex", "query", "glob_pattern"}
        for k, v in ti.items():
            if k in skip or not isinstance(v, str): continue
            x = re.split(r"[*?\[{]", v)[0]
            if x.startswith(("/", "~")) or ".." in x.split("/"): out.append(realpath(x, cwd))
    if not out and tool in ("Read", "Grep", "Glob", "LS", "NotebookRead"): out.append(os.path.realpath(cwd))
    return out


def private_shape(p, cfg, inst):
    """实例通用护栏的私密路径形状：环境/凭据/实例状态。所有 harness 的结构化读写同判。"""
    base = os.path.basename(p)
    home = os.path.realpath(os.path.expanduser("~"))
    if base == ".env" or base.startswith(".env."): return True
    fixed = [os.path.join(home, ".config", "gh"), os.path.join(home, ".lark-cli"), os.path.join(home, ".config", "we" + "com"), os.path.join(home, ".config", "yonty-bot")]
    fixed += [os.path.expanduser(x) for x in cfg.get("credential_paths") or [] if isinstance(x, str)]
    if any(under(p, x) for x in fixed): return True
    if p == os.path.join(inst, "config.json") or under(p, os.path.join(inst, "state")) or under(p, os.path.join(inst, "logs")): return True
    return False


def rule_match(rule, cap, ti, cwd):
    """Narrow Claude-settings rule matcher used for instance deny_extra: Tool or Tool(spec). Path specs use fnmatch; shell specs are literal prefixes before *."""
    pc = _pc()
    if not pc: return False
    rcap, spec = pc.permission_rule(rule)
    if not rcap or rcap != cap: return False
    if not spec: return True
    import fnmatch
    if cap == "shell.exec":
        cmd = str((ti or {}).get("command") or (ti or {}).get("CommandLine") or "")
        if spec.endswith(":*"): return cmd.startswith(spec[:-2])
        if "*" in spec: return fnmatch.fnmatchcase(cmd, spec)
        return cmd == spec
    paths = event_paths(ti or {}, cwd)
    expanded = os.path.expanduser(spec)
    if expanded.startswith("//"): expanded = expanded[1:]
    return any(fnmatch.fnmatchcase(p, expanded) or fnmatch.fnmatchcase(p, os.path.realpath(expanded)) for p in paths)


def workflow_roots(cfg, inst):
    """实例和各项目配置的工作流 skill 根。相对路径按实例目录解释；内置/特殊名字不产生文件根。"""
    vals = [(cfg.get("team") or {}).get("workflow")]
    pj = os.path.join(inst, "state", "projects.json")
    if os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as f: projects = json.load(f)
        except Exception as e:
            raise ValueError("projects.json is unreadable") from e
        if isinstance(projects, dict): vals += [(v or {}).get("workflow") for v in projects.values() if isinstance(v, dict)]
    out = []
    for v in vals:
        if not isinstance(v, str) or not v.strip() or v.strip() in ("无", "默认", "内置", "版本负责人"): continue
        w = os.path.expanduser(v.strip())
        if not os.path.isabs(w): w = os.path.join(inst, w)
        w = w.rstrip(os.sep) or os.sep
        out.append(os.path.dirname(w) if w.endswith(".md") else w)
    return out


def extra_denied(cap, ti, cwd, cfg):
    return any(rule_match(x, cap, ti, cwd) for x in cfg.get("deny_extra") or [] if isinstance(x, str))


def read_boundary_ok(p, sc, cwd, cfg):
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or [])
    return any(under(p, x) for x in roots if isinstance(x, str) and x)


def request_scope_ok(sc, cwd, cfg):
    """Devin request_scope 是一次性边界申请：按目标路径的读/写边界现判，不留下永久放行。"""
    ti = data.get("tool_input") or {}
    paths = event_paths(ti, cwd)
    if not paths: return False
    if tool in WRITE:
        roots = [cwd, sc.get("repo") or ""]
    else:
        roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or [])
    return all(any(under(p, x) for x in roots if isinstance(x, str) and x) for p in paths)


def review_scope(sc):
    caps = set(scope_caps(sc))
    legacy = sc.get("tools")
    if isinstance(legacy, list) and set(legacy) == {"Read", "Grep", "Glob"}: return True
    return bool(caps) and caps == {"fs.read.file", "fs.search.content", "fs.search.path"}


def default_native_allowed(sc):
    """默认范围下，非 Claude harness 只放映射表内、caps * 覆盖的能力；表外名字拒。Claude 默认成员不在这里收窄。"""
    pc, harness = _pc(), scope_harness(sc)
    if not pc or not harness: return True
    cap = event_capability(harness)
    if cap == pc.INTERNAL_PLAN: return is_internal(cap)
    if not cap: return False
    caps = pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    return cap in caps and pc.mapping_state(harness, cap) == "tools"


sched, path = os.environ.get("FCB_SCHEDULE"), os.environ.get("FCB_SCOPE")
if not sched and not path:
    sys.exit(0)
try:
    with open(path) as f: sc = json.load(f)
except Exception:
    block("定时任务的范围文件读不了，这一轮什么工具都不放。")
if not sched and is_box_spec(sc):
    sys.exit(0)

pc = _pc()
harness = scope_harness(sc)
cap = event_capability(harness)
ti = data.get("tool_input") or {}
cwd = data.get("cwd") or os.getcwd()
cfg = config()
inst = instance_root(cfg)

if is_internal(cap):
    if not internal_shape_ok(): block("command_status must not carry a new command")
    sys.exit(0)

# 服务通道命令在任何能力判定之前仍按精确形状放行；形状差一点都不算。
# 跟服务说话的命令不算“工具”（#98）：交回、进展、提问、交接、投递是服务自己的通道，范围里没有 Bash 也要能交，
# 不然这一轮必然“没交回结局”判失败。只放一条单独的、本实例 tasks.py 的这几个子命令，标准输入只认引号包住结束标记的 heredoc（不展开），
# 不许接别的命令、管道、替换。定时运行本来就在沙箱里，放的也只是往发件箱写一行。
# history（看自己名下任务的历史）同样放行：只读，由服务从任务记录里取，命令里只带任务编号；换智能体后的交接提示让成员用它，范围里没有 Bash 也要能跑。
CTRL_OPS = ("handback", "progress", "ask", "handover", "send", "inbox", "history", "help")
# 不加引号的词：第一个字符不能是 #，后面可以带（任务编号写成 短名#N；bash 里词中间的 # 不是注释，词首的才是，所以词首的照旧不认）
WORD = r"""(?:'[^'\n]*'|"[^"$`\\\n]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#](?:[^\s'"$`\\;&|<>(){}*?\[\]!]|#)*)"""
HEAD = re.compile(r"\s*(?:cd\s+(" + WORD + r")\s*&&\s*)?python3\s+(" + WORD + r")\s+(" + "|".join(CTRL_OPS) + r")((?:\s+" + WORD + r")*)"
                  r"(?:\s*<<(-?)\s*(['\"])(\w+)\6)?\s*")


def _unq(w): return w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w


def _one(line, cwd):
    """一行是不是一条本实例 tasks.py 的通道命令。是就返回 (heredoc 结束标记或 "", 是不是 <<-, 这行之后 shell 所在的目录)，不是返回 None。"""
    m = HEAD.fullmatch(line)
    if not m: return None
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py 在它上一层
    base = os.path.join(cwd, os.path.expanduser(_unq(m.group(1)))) if m.group(1) else cwd   # cd 之后的行在新目录里跑
    p = os.path.expanduser(_unq(m.group(2)))
    if os.path.basename(p) != "tasks.py" or os.path.realpath(os.path.join(base, p)) != os.path.realpath(os.path.join(here, "tasks.py")): return None
    return m.group(7) or "", bool(m.group(5)), base


def control_cmd(cmd, cwd):
    """整条 Bash 只由通道命令组成（可以几条连着写，各带各的 heredoc；实测模型常把交回和交接写在同一次里）。"""
    lines, i, n, cwd = (cmd or "").split("\n"), 0, 0, cwd or os.getcwd()
    while i < len(lines):
        if not lines[i].strip(): i += 1; continue
        r = _one(lines[i], cwd)
        if r is None: return False
        (term, dash, cwd), n, i = r, n + 1, i + 1
        if term:   # 跟 bash 一样：结束标记得独占一整行，只有 <<- 能在前面有制表符
            while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != term: i += 1
            if i == len(lines): return False   # 没有结束标记：后面的都会被当成标准输入以外的东西，不认
            i += 1
    return n > 0


if tool == "Bash" and control_cmd((data.get("tool_input") or {}).get("command", ""), data.get("cwd")):
    sys.exit(0)

if pc and cap == pc.SCOPE_EXPAND:
    if not request_scope_ok(sc, cwd, cfg): block("requested path is outside the approved boundary")
    sys.exit(0)

# Claude 的默认成员保持升级前行为：默认范围不做成员级工具白名单和读边界。
if not sched and is_default_scope(sc) and not harness:
    sys.exit(0)

if not sched and is_default_scope(sc):
    deny_src = os.environ.get("YB_ROLE_DENY") or os.environ.get(("YB_" + harness.upper() + "_DENY") if harness else "YB_ROLE_DENY") or ""
    if pc and cap and cap in pc._deny_capabilities(deny_src): block(f"role deny covers capability {cap}")
    if cap and extra_denied(cap, ti, cwd, cfg): block("instance deny_extra rule matched")
    if not default_native_allowed(sc): block(f"unknown or unmapped tool for harness {harness}: {native_tool}")
    sys.exit(0)

if harness and cap:
    state = pc.mapping_state(harness, cap) if cap in pc.CAPS_V1 else "none"
    if state != "tools": block(f"tool is not wired for harness {harness}: {native_tool}")

if not cap:
    block(f"unknown tool: {native_tool}")

deny_src = os.environ.get("YB_ROLE_DENY") or os.environ.get(("YB_" + harness.upper() + "_DENY") if harness else "YB_ROLE_DENY") or ""
if pc and cap in pc._deny_capabilities(deny_src):
    block(f"role deny covers capability {cap}")

if review_scope(sc) and cap not in ("fs.read.file", "fs.search.content", "fs.search.path", "fs.search.list"):
    block(f"review scope does not allow capability {cap}")

caps = set(scope_caps(sc))
if cap == "mcp.use":
    if "mcp.use" not in caps: block("scope does not allow capability mcp.use")
    sys.exit(0)   # 具体服务器仍由 mcp_guard 按范围名单判定

if cap not in caps:
    who = f"定时任务 {sc['schedule']}" if sc.get("schedule") else f"成员 {sc.get('member_name') or sc['member']}" if sc.get("member") else "这个任务"
    block(f"{who} 的权限范围里没有 {tool}（范围-工具：{' '.join(sorted(caps)) or '空'}）。"
          "要加，请创建者改范围。交回、进展这类跟服务说话的命令照常能跑：python3 实例的 tasks.py handback …，几条这类命令可以连着写，但不能夹别的命令。")

paths = event_paths(ti, cwd)
if paths:
    if any(private_shape(p, cfg, inst) for p in paths): block("path is protected by the instance boundary")
    if tool in WRITE and any(under(p, inst) for p in paths): block("instance files are outside the task write boundary")
    if tool in WRITE and any(any(under(p, w) for w in workflow_roots(cfg, inst)) for p in paths): block("workflow files are outside the task write boundary")
    if (sc.get("enforce_read") or sc.get("profile") == "scoped") and cap in ("fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list"):
        for p in paths:
            if not read_boundary_ok(p, sc, cwd, cfg): block("path is outside the approved read boundary")

if extra_denied(cap, ti, cwd, cfg): block("instance deny_extra rule matched")
sys.exit(0)
