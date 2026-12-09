#!/usr/bin/env python3
"""PreToolUse 钩子：定时任务和带权限的成员的一次运行只能用“范围-工具”里列的工具。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_SCHEDULE、FCB_SCOPE（范围文件）
Output: 违规时 exit 2，stderr 写原因；否则 exit 0
Pos:    实例钩子，claude-settings.json 的 PreToolUse（matcher "*"）引用。按环境变量拦，所有会话挂的工具一样，缓存前缀才共用
FCB_SCOPE 指的不一定是权限范围（P1b MR3，#199 的根因）：只为搭沙箱写的 BoxSpec（升级前的精确空范围，或新写法 box_only）和默认成员的
默认范围（profile:"default"）都不是成员的工具白名单。Claude 的默认成员保持原行为；非 Claude harness 只放行映射表里的原生工具名，
表外名字在这里拒，实例通用护栏照旧由别的钩子拦。
"""
import json, os, re, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

WRITE = ("Edit", "Write", "MultiEdit", "NotebookEdit")
ALWAYS = ("TodoWrite", "ToolSearch")
data = json.load(sys.stdin)
tool = data.get("tool_name", "")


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
    """默认成员的范围：v2 头写全（版本 2、词表版本在册、冻结号），profile 是 default、caps 是 *，不带读边界和工具名单。
    缺一样、多一样都不按默认范围放，下面照权限范围判（失败关闭）。"""
    if not isinstance(sc, dict) or sc.get("profile") != "default" or sc.get("caps") != "*" or sc.get("read") or sc.get("tools") or sc.get("enforce_read"): return False
    pc = _pc()
    if not pc or sc.get("scope_version") != 2 or sc.get("caps_catalog") not in pc.CAPS_CATALOGS: return False
    return isinstance(sc.get("freeze_id"), str) and bool(sc["freeze_id"])


def scope_harness(sc):
    """这一次调用属于哪家非 Claude harness。优先认服务开工时写进环境的 YB_HARNESS；直接喂钩子的范围文件用冻结时写下的 harness。
    没有这个标记、或是 Claude，都返回空串：Claude 默认成员的原有判定一点不变。"""
    pc = _pc()
    h = str(os.environ.get("YB_HARNESS") or sc.get("harness") or "").strip().lower()
    return h if pc and h in pc.HARNESS_NAMES and h != "claude" else ""


def default_native_allowed(sc, tool):
    """默认范围下，非 Claude harness 的这个原生调用能不能放。只认 permcaps 映射表里的名字；agy/Devin/Pi 在进这个钩子前已翻成 Claude 名字，
    对这种已翻译形状按它对应的原子能力核：这家映射表里有该能力的原生工具才算表内。表外名字、只有 capability 相似但名字不在表里的，都拒。"""
    pc, harness = _pc(), scope_harness(sc)
    if not pc or not harness: return True   # 没有非 Claude 标记：不是这条规则管的对象，调用方按 Claude 原行为放
    cap = pc.capability_of(harness, tool)
    if not cap and harness in ("agy", "devin", "pi"):
        claude_cap = pc.capability_of("claude", tool)
        if claude_cap and claude_cap != pc.INTERNAL_PLAN and pc.mapping_state(harness, claude_cap) == "tools": cap = claude_cap
    if cap == pc.INTERNAL_PLAN: return True
    if not cap: return False
    caps = pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))   # 只在 is_default_scope 核过 caps/catalog 后调用；词表形状坏了就抛给失败关闭外壳
    return cap in caps and pc.mapping_state(harness, cap) == "tools"


def allowed_tools(sc):
    """这份权限范围放行的工具名（Claude 形状）。旧文件写 tools（null 当没写）；v2 文件只写 caps（原子能力）时按冻结的词表翻回 Claude 名，
    词表版本没登记、能力不在词表里就让钩子兜底拦下。caps 是 * 的不在这里展开：* 只属于默认范围，上面已经放过；走到这里的 * 是形状不对的文件。"""
    if "tools" in sc:
        return [] if sc["tools"] is None else sc["tools"]
    caps, catalog = sc.get("caps"), sc.get("caps_catalog")
    pc = _pc()
    if caps == "*" or pc is None: return []
    return [n for cap in pc.expand_caps(caps, catalog) for n in pc.HARNESS_MAP["claude"].get(cap) or ()]


sched, path = os.environ.get("FCB_SCHEDULE"), os.environ.get("FCB_SCOPE")
if not sched and not path:
    sys.exit(0)
try:
    with open(path) as f: sc = json.load(f)
except Exception:
    block("定时任务的范围文件读不了，这一轮什么工具都不放。")
default_restrict = ""
if not sched and is_box_spec(sc):
    sys.exit(0)   # 不是权限范围：升级前已经在跑的任务不用重启，进程环境里撤不掉的 FCB_SCOPE 也不再当成空的工具白名单
if not sched and is_default_scope(sc):
    if default_native_allowed(sc, tool):
        sys.exit(0)   # Claude 原行为放行；非 Claude 的映射表内原生工具也放行
    default_restrict = scope_harness(sc)   # 表外名字继续往下走，但不能借 ALWAYS、MCP 或 Claude 白名单逃生
allow = allowed_tools(sc)
READS = ("Read", "Grep", "Glob", "LS", "NotebookRead")
if sc.get("enforce_read") and tool in READS:   # 别家 Agent 的成员（4.0）：不进服务的沙箱，读路径按成员的范围核（项目、工作树、获批的路径）
    ti, cwd = data.get("tool_input") or {}, data.get("cwd") or os.getcwd()
    cand = [str(ti.get("file_path") or ti.get("path") or ti.get("notebook_path") or cwd)]
    if tool in ("Grep", "Glob"):   # 搜索工具的参数名各家不一样（directory、search_path…）：凡是像路径的值都核，Glob 的模式取通配符之前那一段；Grep 的搜索词不算路径
        skip = ("pattern", "regex", "query") if tool == "Grep" else ()
        for k, v in ti.items():
            if k in skip or not isinstance(v, str): continue
            v = re.split(r"[*?\[{]", v)[0]
            if v.startswith(("/", "~")) or ".." in v.split("/"): cand.append(v)
    roots = [os.path.realpath(os.path.expanduser(x)) for x in [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) if x]
    for p in (os.path.realpath(os.path.join(cwd, os.path.expanduser(c))) for c in cand):
        if any(p == r or p.startswith(r.rstrip("/") + "/") for r in roots): continue
        block(f"{p} 不在这个成员的读范围里（项目、工作树和主人批过的路径）。要读，让上级用 tasks.py member --do set --read 申请。")
if (tool in ALWAYS or tool.startswith("mcp__") or tool in allow) and not default_restrict:
    sys.exit(0)   # MCP 由 mcp_guard 按“范围-MCP”拦；非 Claude 默认范围的表外名字不走这个口子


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
who = f"定时任务 {sc['schedule']}" if sc.get("schedule") else f"成员 {sc.get('member_name') or sc['member']}" if sc.get("member") else "这个任务"   # 箱里读不到成员表：名字由服务开工时写进范围文件
block(f"{who} 的权限范围里没有 {tool}（范围-工具：{' '.join(allow) or '空'}）。"
      "要加，请创建者改范围。交回、进展这类跟服务说话的命令照常能跑：python3 实例的 tasks.py handback …，几条这类命令可以连着写，但不能夹别的命令。")
