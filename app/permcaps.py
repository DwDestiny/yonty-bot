#!/usr/bin/env python3
"""成员权限的中立能力词表、五家 harness 的工具名映射和旧 Claude tools 兼容翻译。

Input:  权限范围里的 caps 和 caps_catalog；人写新配置时用的能力别名；五家 harness 的原生工具名；旧 scope["tools"]
Output: CAPS_V1、CAP_INPUT_ALIASES、CAPS_CATALOGS、HARNESS_MAP、HARNESS_MAP_EVIDENCE、LEGACY_TOOL_CAPS；词表展开、原生工具归一、成员权限写入前的工具名拆分/归一、旧 tools 严格翻译、权限规则翻译、
        范围-工具名单里 shell 是整个还是带限定（shell_scope_rules）的函数；路径名单（权限-读、范围-读）拼成一个字符串和拆回来的函数（join_paths、split_paths）
Pos:    P1b 权限中立化的纯数据地基。词表字符串进状态文件后只能新增不能改名；本模块不做权限判定，也不读实例状态。
        映射表里没有的格子是“待核”，None 是已确认没有/未接入直接结构化工具；两者都不是权限拒绝。
        agy、Devin、ZCode 的一格映射由真机探针落定，证据编号在 HARNESS_MAP_EVIDENCE，夹具在 tests/fixtures/p1b_mr2/
"""

import re, shlex

CATALOG_V1 = "v1"

# v1 的 14 个原子能力。顺序就是设计契约里的顺序；存储和展示都按它，别名组名不在其中。
CAPS_V1 = (
    "fs.read.file",
    "fs.read.notebook",
    "fs.search.content",
    "fs.search.path",
    "fs.search.list",
    "fs.write.file",
    "fs.edit.file",
    "fs.edit.file_multi",
    "fs.edit.notebook",
    "shell.exec",
    "web.fetch",
    "web.search",
    "agent.spawn",
    "mcp.use",
)

# 人写新配置时可用的组名。它们只是输入别名：存进权限范围前必须展开成原子能力，旧 tools 翻译不经过这里。
CAP_INPUT_ALIASES = {
    "fs.read": ("fs.read.file", "fs.read.notebook"),
    "fs.search": ("fs.search.content", "fs.search.path", "fs.search.list"),
    "fs.edit": ("fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook"),
}

CAPS_CATALOGS = {CATALOG_V1: CAPS_V1}

INTERNAL_PLAN = "internal.plan"
SERVICE_CONTROL = "service.control"
SCOPE_EXPAND = "scope.expand"
HARNESS_NAMES = ("claude", "agy", "devin", "pi", "zcode")

# 能力 → 各家原生工具名。只放设计契约里已经确认或明确“先按”的名字；待核的格子不写键，
# None 表示契约里写了 — 或关/未接入，或探针确认这家没有这项原生工具。mcp.use 不在这张精确名表里：Claude 的 mcp__*
# 是动态前缀，后续走专门判定。
HARNESS_MAP = {
    "claude": {
        "fs.read.file": ("Read",),
        "fs.read.notebook": ("NotebookRead",),
        "fs.search.content": ("Grep",),
        "fs.search.path": ("Glob",),
        "fs.search.list": ("LS",),
        "fs.write.file": ("Write",),
        "fs.edit.file": ("Edit",),
        "fs.edit.file_multi": ("MultiEdit",),
        "fs.edit.notebook": ("NotebookEdit",),
        "shell.exec": ("Bash",),
        "web.fetch": ("WebFetch",),
        "web.search": ("WebSearch",),
        "agent.spawn": ("Task",),
        INTERNAL_PLAN: ("TodoWrite", "ToolSearch"),
    },
    # agy 行由 MR2 真机探针落定（A1 事件流和 init.tools；A2 本机二进制只读查看旁证）。
    # write_file/read_file/edit_file 是真实调用里的别名；view_file/write_to_file/replace_file_content 是 init.tools 登记名。
    # notebook_read 在 init.tools 和二进制里都没有；notebook_edit 有。invoke_subagent 是原生子智能体调用，define/manage/browser_subagent 不直接等价于 spawn，未进表。
    "agy": {
        "fs.read.file": ("read_file", "view_file"),
        "fs.read.notebook": None,
        "fs.search.content": ("grep_search",),
        "fs.search.path": ("find_by_name",),
        "fs.search.list": ("list_dir",),
        "fs.write.file": ("write_file", "write_to_file"),
        "fs.edit.file": ("edit_file", "replace_file_content"),
        "fs.edit.file_multi": ("multi_replace_file_content",),
        "fs.edit.notebook": ("notebook_edit",),
        "shell.exec": ("run_command",),
        "web.fetch": ("read_url_content",),
        "web.search": ("search_web",),
        "agent.spawn": ("invoke_subagent",),
        INTERNAL_PLAN: ("update_steps", "command_status"),
    },
    # Devin 行由 MR2 真机探针落定（D1 的 ATIF tool_definitions 和真实调用）。3000.16.16 的工具定义里没有名为 glob 的工具；
    # 按文件名查找是 find_file_by_name。没有结构化列目录和一次多处编辑工具；notebook/web/run_subagent 在工具定义里登记。
    "devin": {
        "fs.read.file": ("read",),
        "fs.read.notebook": ("notebook_read",),
        "fs.search.content": ("grep",),
        "fs.search.path": ("find_file_by_name",),
        "fs.search.list": None,
        "fs.write.file": ("write",),
        "fs.edit.file": ("edit",),
        "fs.edit.file_multi": None,
        "fs.edit.notebook": ("notebook_edit",),
        "shell.exec": ("exec",),
        "web.fetch": ("webfetch",),
        "web.search": ("web_search",),
        "agent.spawn": ("run_subagent",),
        INTERNAL_PLAN: ("todo_write",),
    },
    "pi": {
        "fs.read.file": ("read",),
        "fs.read.notebook": None,
        "fs.search.content": None,
        "fs.search.path": None,
        "fs.search.list": None,
        "fs.write.file": ("write",),
        "fs.edit.file": ("edit",),
        "fs.edit.notebook": None,
        "shell.exec": ("bash",),
        "web.fetch": None,
        "web.search": None,
        "agent.spawn": None,
        INTERNAL_PLAN: None,
    },
    # ZCode 行全部由 MR2 真机探针落定，证据编号见 HARNESS_MAP_EVIDENCE，夹具在 tests/fixtures/p1b_mr2/（zcode-cli 0.18.0）。
    # 读/写/编辑/shell/web/内部计划的原生名就是 Claude 名，有事件或会话工具清单为证（Z1）。搜索两格仍按 Grep/Glob：
    # 运行时包里注册着这两个只读工具（Z2），但探针会话的配置没把它们暴露出来，没有事件。
    # NotebookRead/LS/MultiEdit 整个运行时包里没有，NotebookEdit 只在一张名字表里出现、没有注册：这几格是 None，
    # 是这家没有这项原生能力，不是权限拒绝。
    "zcode": {
        "fs.read.file": ("Read",),
        "fs.read.notebook": None,
        "fs.search.content": ("Grep",),
        "fs.search.path": ("Glob",),
        "fs.search.list": None,
        "fs.write.file": ("Write",),
        "fs.edit.file": ("Edit",),
        "fs.edit.file_multi": None,
        "fs.edit.notebook": None,
        "shell.exec": ("Bash",),
        "web.fetch": ("WebFetch",),
        "web.search": ("WebSearch",),
        "agent.spawn": None,
        INTERNAL_PLAN: ("TodoWrite",),
    },
}

# MR2 真机探针的证据编号：agy/Devin/ZCode 的一格映射由哪次探针的事件、工具清单或运行时包的注册落定。
# A1/D1/D2/Z1 是跑过小任务的探针（事件加会话工具清单；D2 是 Devin ACP 事件），A2/Z2 是静态查看运行时、没有跑东西。
# Claude 和 Pi 不在这张表里。
HARNESS_MAP_EVIDENCE = {
    "agy": {
        "fs.read.file": "A1", "fs.read.notebook": "A2", "fs.search.content": "A1", "fs.search.path": "A1",
        "fs.search.list": "A1", "fs.write.file": "A1", "fs.edit.file": "A1", "fs.edit.file_multi": "A1",
        "fs.edit.notebook": "A1", "shell.exec": "A1", "web.fetch": "A1", "web.search": "A1", "agent.spawn": "A1",
        INTERNAL_PLAN: "A1",
    },
    "devin": {
        "fs.read.file": "D2", "fs.read.notebook": "D1", "fs.search.content": "D2", "fs.search.path": "D2",
        "fs.search.list": "D1", "fs.write.file": "D2", "fs.edit.file": "D2", "fs.edit.file_multi": "D1",
        "fs.edit.notebook": "D1", "shell.exec": "D2", "web.fetch": "D1", "web.search": "D1", "agent.spawn": "D1",
        INTERNAL_PLAN: "D1",
    },
    "zcode": {
        "fs.read.file": "Z1", "fs.read.notebook": "Z2", "fs.search.content": "Z2", "fs.search.path": "Z2",
        "fs.search.list": "Z2", "fs.write.file": "Z1", "fs.edit.file": "Z1", "fs.edit.file_multi": "Z2",
        "fs.edit.notebook": "Z2", "shell.exec": "Z1", "web.fetch": "Z1", "web.search": "Z1", "agent.spawn": "Z1",
        INTERNAL_PLAN: "Z1",
    },
}

# Devin 扩大工作区边界的请求不是一次文件读写，单独归一类决策；后续判定按请求目标路径展开，不在 caps 里出现。
SCOPE_EXPAND_TOOLS = {"devin": ("request_scope",)}

# 五家合在一起的 internal.plan 精确名表。名字相近但未登记的仍不是内部工具。
INTERNAL_PLAN_TOOLS = tuple(dict.fromkeys(name for row in HARNESS_MAP.values() for name in (row.get(INTERNAL_PLAN) or ())))

# 旧 Claude tools → 原子能力。只许等价或更窄：旧列表里没有的能力不能补；TodoWrite/ToolSearch 是内部计划工具，不进 caps。
LEGACY_TOOL_CAPS = {
    "Read": "fs.read.file",
    "NotebookRead": "fs.read.notebook",
    "Grep": "fs.search.content",
    "Glob": "fs.search.path",
    "LS": "fs.search.list",
    "Write": "fs.write.file",
    "Edit": "fs.edit.file",
    "MultiEdit": "fs.edit.file_multi",
    "NotebookEdit": "fs.edit.notebook",
    "Bash": "shell.exec",
    "WebFetch": "web.fetch",
    "WebSearch": "web.search",
    "Task": "agent.spawn",
}
LEGACY_INTERNAL_TOOLS = ("TodoWrite", "ToolSearch")

# 成员权限里 shell 的输入别名：各家适配表里的原生 shell 名都认，另外收人常写的 shell / execute_command。
# 它们只是“写进成员档案前”的输入写法；存盘和范围文件里的对照名一律归一成 Claude 形状的 Bash。
def shell_tool_aliases():
    """shell.exec 在成员权限输入里认的别名（含 canonical 的 Bash），按大小写不敏感排序；只差大小写的写法列一次。"""
    out = {}
    for name in ("shell", "execute_command") + tuple(x for row in HARNESS_MAP.values() for x in (row.get("shell.exec") or ())):
        out.setdefault(name.casefold(), name)
    return tuple(sorted(out.values(), key=str.casefold))


def _legacy_canonical_map():
    out = {}
    for name in tuple(LEGACY_TOOL_CAPS) + LEGACY_INTERNAL_TOOLS:
        out[name.casefold()] = name
    for name in shell_tool_aliases():
        out[name.casefold()] = "Bash"
    return out


LEGACY_CANONICAL_MAP = _legacy_canonical_map()


def split_legacy_tools(value):
    """成员权限工具列表按括号感知拆开：空白和逗号在括号外才算分隔，Bash(git status:*) 这类限定里的空格留在同一个工具名里。"""
    if isinstance(value, (list, tuple)): return list(value)
    out, buf, depth = [], [], 0
    for ch in str(value or ""):
        if ch == "(":
            depth += 1; buf.append(ch)
        elif ch == ")" and depth:
            depth -= 1; buf.append(ch)
        elif not depth and (ch.isspace() or ch in ",，、"):
            if buf: out.append("".join(buf)); buf = []
        else:
            buf.append(ch)
    if buf: out.append("".join(buf))
    return out


_PATH_LIST_MARK = re.compile(r"""["'\\]""")   # 名单值里有引号或反斜杠：按 shell 规则拆
_PATH_QUOTE = re.compile(r"""[\s"'\\]""")     # 路径里有空白、引号、反斜杠：拼进名单前先 quote


def quote_path(p):
    """路径名单里的一个路径拼进字符串前：带空白、引号、反斜杠的先过 shlex.quote，拆的那头（split_paths）按 shell 规则拆回来；普通路径原样。"""
    p = str(p)
    return shlex.quote(p) if _PATH_QUOTE.search(p) else p


def join_paths(paths):
    """路径名单（权限-读、范围-读）拼成一个字符串，别处用 split_paths 拆回来：要 quote 的路径先 quote（quote_path），空格拼。
    只用在路径名单上：工具、MCP、设备、动作的名单不动。"""
    return " ".join(quote_path(p) for p in paths or [])


def split_paths(value, plain):
    """路径名单（权限-读、范围-读）的拆法。值里有引号或反斜杠时按 shell 规则拆（shlex.split，带空格的路径用引号括起来写）；
    拆不动（撇号没配对）就退回 plain（调用方原来的拆法），没有引号和反斜杠时也照 plain：老档案、老命令的结果不变。
    plain：原来的拆法，传进来（members._split 按空白和逗号拆，定时任务那份还去掉 无、-）。"""
    if isinstance(value, (list, tuple)): return [str(x) for x in value]
    v = str(value or "")
    if _PATH_LIST_MARK.search(v):
        try: return [x for x in shlex.split(v) if x]
        except ValueError: return plain(v)   # 拆不动（撇号没配对）：退回调用方原来的拆法，不是失败，老命令的结果不变
    return plain(v)


def normalize_legacy_tool(tool):
    """一个成员权限工具名归一成存盘的 Claude 形状：大小写不敏感；shell 别名归一成 Bash；
    Tool(spec) 的限定部分原样保留。认不出返回空串。"""
    if not isinstance(tool, str): return ""
    text = tool.strip()
    m = re_match_rule(text)
    if not m: return ""
    base, _spec = m
    canon = LEGACY_CANONICAL_MAP.get(base.casefold(), "")
    return (canon + text[len(base):]) if canon else ""


def normalize_legacy_tools(tools):
    """一组成员权限工具名按输入顺序归一、去重。认不出的原样留在 tools 里，同时列进 unknown；
    这个入口只给写入前用，调用方看到 unknown 后整条拒绝；已存档案的翻译不走这里。"""
    if isinstance(tools, str) or tools is None:
        raise ValueError("legacy tools must be a sequence")
    try: values = list(tools)
    except TypeError:
        raise ValueError("legacy tools must be a sequence") from None
    out, unknown = [], []
    for tool in values:
        canon = normalize_legacy_tool(tool)
        if canon:
            if canon not in out: out.append(canon)
        else:
            if tool not in unknown: unknown.append(tool)
            if tool not in out: out.append(tool)
    return {"tools": out, "unknown": unknown}


# 带限定的 shell：范围-工具写 Bash(git:*) 时，能力翻译只说明“给了 shell”，限定留在对照的 tools 里，由钩子按命令前缀逐段核（scope_guard.shell_qualifier_ok）。
def shell_qualifier_spec(tool):
    """一个成员权限工具名里的 shell 限定：是 shell 且带了参数限定（Bash(git:*) → git:*，Bash(git status) → git status）返回限定；
    不带限定的整个 shell、不是 shell 的返回空串。只认精确的 Claude 形状（已存档案的读取口径：大小写和别名不归一）。"""
    base, spec = re_match_rule(tool) if isinstance(tool, str) else (None, "")
    if not base or LEGACY_TOOL_CAPS.get(base) != "shell.exec": return ""
    return spec.strip()


def validate_scope_tools(values):
    """范围-工具名单能不能真执行：认不出的名字、空限定 Bash()、通配限定 Bash(*)、大小写写错的 git 限定、非 shell 的 Tool(spec) 都不行（限定执行不了，收下会静默放宽成整个工具或变成判不了——secfix D/G）。
    畸形写法也不行（secfix4-5）：Bash(git :*) 名字和冒号之间有空格、词间不止一个空格、冒号写在别处——钩子按空白切词再比前缀，
    Bash(git :*) 就等于 Bash(git:*)，写的人却以为多了一层限制。
    返回 (错误说明或空串, 归一后的名单)。成员和定时任务写入前都过这里。"""
    detail = normalize_legacy_tools(values)
    if detail["unknown"]:
        return "unknown:" + " ".join(str(x) for x in detail["unknown"]), detail["tools"]
    for tool in detail["tools"]:
        m = re_match_rule(tool) if isinstance(tool, str) else None
        if not m or not rule_has_parens(tool): continue
        if LEGACY_TOOL_CAPS.get(m[0]) == "shell.exec":
            spec = m[1].strip()
            if not spec: return "empty-shell-spec:" + tool, detail["tools"]
            core = spec[:-2] if spec.endswith(":*") else spec
            if any(c in core for c in "*?[]"): return "wildcard-shell-spec:" + tool, detail["tools"]   # 通配不是钩子的前缀匹配，收下只会变成判不了
            if ":" in core or core != " ".join(core.split()): return "malformed-shell-spec:" + tool, detail["tools"]   # core 已经去掉结尾的 :*
            words = core.split()
            if words and words[0].casefold() == "git" and words[0] != "git": return "case-shell-spec:" + tool, detail["tools"]
        else:
            return "nonshell-spec:" + tool, detail["tools"]
    return "", detail["tools"]


def shell_scope_rules(tools):
    """一份范围-工具名单对 shell 的真实意思：whole 是名单里有不带限定的 shell（整个 shell），qualified 是带了限定的那些限定（去重、按书写顺序）。
    空限定 Bash() 不是整个 shell：它不是有效限定，按认不出留在 qualified 里（空串），执行时判不了就拒。"""
    whole, qualified = False, []
    for tool in tools if isinstance(tools, (list, tuple)) else []:
        m = re_match_rule(tool) if isinstance(tool, str) else None
        if not m or LEGACY_TOOL_CAPS.get(m[0]) != "shell.exec": continue
        spec = shell_qualifier_spec(tool)
        if spec:
            if spec not in qualified: qualified.append(spec)
        elif rule_has_parens(tool):
            if "" not in qualified: qualified.append("")
        else:
            whole = True
    return {"whole": whole, "qualified": qualified}


def rule_has_parens(tool):
    """这个旧工具名是不是 Tool(...) 形状（哪怕括号里是空的）。re_match_rule 把没写括号和空括号都收成空限定，这里单独分。"""
    if not isinstance(tool, str): return False
    import re
    m = re.fullmatch(r"([A-Za-z][A-Za-z0-9_.]*)(?:\((.*)\))?", tool.strip())
    return bool(m and m.group(2) is not None)


def invalid_legacy_tool_specs(tools):
    """旧 tools 名单里执行不了的参数限定：非 shell 的 Tool(spec)，以及空限定 Bash()。这些按认不出处理，不能翻成整个工具。"""
    out = []
    for tool in tools if isinstance(tools, (list, tuple)) else []:
        m = re_match_rule(tool) if isinstance(tool, str) else None
        if not m or not rule_has_parens(tool) or LEGACY_TOOL_CAPS.get(m[0]) not in LEGACY_TOOL_CAPS.values(): continue
        if LEGACY_TOOL_CAPS.get(m[0]) != "shell.exec" or not m[1].strip():
            if tool not in out: out.append(tool)
    return out


def legacy_spec_blocked_caps(tools):
    """旧 tools 里只因无效限定而得来的能力：同一能力另有一条有效写法时不挡；否则这些能力不能从 caps 快照里放行。"""
    valid, blocked = set(), set()
    for tool in tools if isinstance(tools, (list, tuple)) else []:
        m = re_match_rule(tool) if isinstance(tool, str) else None
        cap = LEGACY_TOOL_CAPS.get(m[0]) if m else ""
        if not cap: continue
        if tool in invalid_legacy_tool_specs([tool]): blocked.add(cap)
        else: valid.add(cap)
    return blocked - valid


def catalog_caps(catalog=CATALOG_V1):
    """一个冻结词表版本的原子能力，按词表顺序返回新列表；版本未登记时报错。"""
    key = str(catalog or "")
    if key not in CAPS_CATALOGS:
        raise ValueError(f"unknown caps catalog: {catalog!r}")
    return list(CAPS_CATALOGS[key])


def _expand_atoms(values, known):
    out = []
    for cap in values:
        if not isinstance(cap, str) or cap not in known:
            raise ValueError(f"unknown capability in catalog: {cap!r}")
        if cap not in out: out.append(cap)
    return out


def expand_caps(caps, catalog=CATALOG_V1):
    """权限范围里的 caps 展开成原子能力列表。`*` 只展开到指定冻结词表；数组按原顺序去重，别名和未登记能力都报错。"""
    known = catalog_caps(catalog)
    if caps == "*": return list(known)
    if isinstance(caps, str) or caps is None:
        raise ValueError("caps must be '*' or a sequence of atomic capabilities")
    try: values = list(caps)
    except TypeError:
        raise ValueError("caps must be '*' or a sequence of atomic capabilities") from None
    return _expand_atoms(values, known)


def expand_input_caps(values, catalog=CATALOG_V1):
    """人写新配置的能力或组名展开成原子能力。这个入口只用于新输入；旧 Claude tools 的兼容翻译另有入口。"""
    known = catalog_caps(catalog)
    if isinstance(values, str) or values is None:
        raise ValueError("capability input must be a sequence")
    try: items = list(values)
    except TypeError:
        raise ValueError("capability input must be a sequence") from None
    atoms = []
    for item in items:
        atoms += CAP_INPUT_ALIASES.get(item, (item,))
    return _expand_atoms(atoms, known)


def legacy_tool_base(tool):
    """一个旧工具名的基名（去掉参数限定）。只做精确名匹配：空白、大小写和 shell 别名都不归一，认不出返回空串。"""
    if not isinstance(tool, str): return ""
    m = re_match_rule(tool)
    if not m: return ""
    base, _spec = m
    return base if base in LEGACY_TOOL_CAPS or base in LEGACY_INTERNAL_TOOLS else ""


def legacy_tool_cap(tool):
    """一个旧 Claude 工具名对应的原子能力；Tool(spec) 按基名精确认，大小写和 shell 别名不归一。
    带限定的 shell（Bash(git:*)）仍是 shell.exec；非 shell 的限定、空限定 Bash() 执行不了，按认不出返回空串。
    内部工具和未登记名字返回空串。空串表示没有 caps 项，不按任何 fs.* 猜。"""
    base = legacy_tool_base(tool)
    cap = LEGACY_TOOL_CAPS.get(base, "")
    if cap and rule_has_parens(tool) and (cap != "shell.exec" or not shell_qualifier_spec(tool)): return ""
    return cap


def translate_legacy_tools_detail(tools):
    """旧 tools 数组的翻译明细：caps 按旧数组顺序去重；TodoWrite/ToolSearch 进 internal；未登记名字进 unknown，不静默猜能力。
    这是已存档案的严格读取入口：大小写和别名不归一。"""
    if isinstance(tools, str) or tools is None:
        raise ValueError("legacy tools must be a sequence")
    try: values = list(tools)
    except TypeError:
        raise ValueError("legacy tools must be a sequence") from None
    caps, internal, unknown = [], [], []
    for tool in values:
        cap = legacy_tool_cap(tool)
        if cap:
            if cap not in caps: caps.append(cap)
        elif legacy_tool_base(tool) in LEGACY_INTERNAL_TOOLS:
            name = legacy_tool_base(tool)
            if name not in internal: internal.append(name)
        else:
            if tool not in unknown: unknown.append(tool)
    return {"caps": caps, "internal": internal, "unknown": unknown}


def translate_legacy_tools(tools, strict=False):
    """旧 tools 数组翻成原子能力列表。默认把未登记名字留在翻译结果外（结果更窄）；strict=True 时遇到未登记名字报错。"""
    detail = translate_legacy_tools_detail(tools)
    if strict and detail["unknown"]:
        raise ValueError("unknown legacy tools: " + ",".join(repr(x) for x in detail["unknown"]))
    return list(detail["caps"])


def legacy_caps(tools, strict=False):
    """translate_legacy_tools 的短名入口。"""
    return translate_legacy_tools(tools, strict=strict)


def reverse_map(harness):
    """一家的原生工具名 → 能力/内部决策。重复登记当场报错；未知 harness 名也报错。"""
    if harness not in HARNESS_MAP:
        raise ValueError(f"unknown harness: {harness!r}")
    out = {}
    for cap, names in HARNESS_MAP[harness].items():
        for name in names or ():
            if name in out:
                raise ValueError(f"native tool maps to more than one capability: {harness}/{name}")
            out[name] = cap
    return out


def capability_of(harness, native_tool):
    """一个原生工具名归一成哪个能力/决策；映射表外返回空串。返回空串不是放行，调用方必须按未知工具拒绝。"""
    if not isinstance(native_tool, str) or not native_tool: return ""
    out = reverse_map(harness)
    if native_tool in SCOPE_EXPAND_TOOLS.get(harness, ()): return SCOPE_EXPAND
    return out.get(native_tool, "")


def mapping_state(harness, capability):
    """一格映射的状态：tools 有精确名、none 已确认没有/未接入、unknown 待核。未知 harness 报错。"""
    if harness not in HARNESS_MAP:
        raise ValueError(f"unknown harness: {harness!r}")
    row = HARNESS_MAP[harness]
    if capability not in row: return "unknown"
    return "none" if row[capability] is None else "tools"


def event_capability(harness, native_tool):
    """Hook-facing capability normalization. Exact native names win; adapters that already canonicalized an event to the Claude
    representative are accepted only when this harness has a native spelling for that same capability. Anything else is unknown."""
    cap = capability_of(harness, native_tool)
    if cap: return cap
    if harness != "claude":
        ccap = capability_of("claude", native_tool)
        if ccap and ccap != INTERNAL_PLAN and mapping_state(harness, ccap) == "tools": return ccap
    return ""


def claude_tool_for(capability, internal_name=""):
    """The Claude-shaped representative used by the instance guard chain. internal.plan keeps the exact native internal name."""
    if capability == INTERNAL_PLAN: return str(internal_name or "")
    names = HARNESS_MAP["claude"].get(capability) or ()
    return names[0] if names else ""


def native_tool_map(harness):
    """native tool -> Claude-shaped representative, derived only from HARNESS_MAP. Unknown names are deliberately absent."""
    if harness not in HARNESS_MAP: raise ValueError(f"unknown harness: {harness!r}")
    out = {}
    for cap, names in HARNESS_MAP[harness].items():
        for native in names or ():
            tool = claude_tool_for(cap, native)
            if tool: out[native] = tool
    return out


def _capability_name(name):
    """One user/config spelling -> one or more atomic capabilities. Accepts atomic names, input aliases and legacy Claude names."""
    if not isinstance(name, str) or not name.strip(): return []
    x = name.strip()
    if x in CAPS_V1: return [x]
    if x in CAP_INPUT_ALIASES: return list(CAP_INPUT_ALIASES[x])
    cap = legacy_tool_cap(x)
    return [cap] if cap else []


def canonical_permission_tools():
    """成员权限工具名的 canonical 写法（Claude 形状，含内部计划工具）；给人列可用写法用。"""
    return tuple(LEGACY_TOOL_CAPS) + LEGACY_INTERNAL_TOOLS


def _deny_capabilities(values):
    """Role deny entries -> atomic capabilities. Input may be a comma-separated environment value or a sequence."""
    if values is None: return []
    items = [x for x in re_split_commas(values)] if isinstance(values, str) else list(values or [])
    out = []
    for item in items:
        for cap in _capability_name(str(item)):
            if cap not in out: out.append(cap)
    return out


def native_deny_tools(values):
    """角色禁用的条目翻成 Claude 形状的原生工具名（Claude Code 的 --disallowedTools、ZCode 的 --disallowed-tools 只认工具名，能力名和组名它不认）。
    能力名、组名、旧工具名都收，组名展开成它的全部工具；没登记的名字原样留着交给原生（TodoWrite 这类内部工具的原名只有原生认得）。"""
    out = []
    items = re_split_commas(values) if isinstance(values, str) else list(values or [])
    for item in items:
        caps = _capability_name(str(item)) or [str(item)]
        for cap in caps:
            for name in (HARNESS_MAP["claude"].get(cap) if cap in CAPS_V1 else (cap,)):
                if name and name not in out: out.append(name)
    return out


def re_split_commas(value):
    return [x.strip() for x in str(value or "").split(",") if x.strip()]


def permission_rule(rule):
    """Parse the narrow Claude-settings permission-rule shape used by this instance: Tool or Tool(spec).
    Returns (capability, spec). Unknown tools and internal tools are not permission capabilities and produce an empty capability."""
    if not isinstance(rule, str) or not rule.strip(): return "", ""
    text = rule.strip()
    m = re_match_rule(text)
    if not m: return "", ""
    tool, spec = m
    caps = _capability_name(tool)
    return (caps[0] if len(caps) == 1 else ""), spec


def permission_rule_caps(rule):
    """一条权限规则盖哪些原子能力。Claude 的 Read 路径规则同时盖读、搜和列目录；其余规则保持一对一。"""
    cap, spec = permission_rule(rule)
    if not cap: return [], spec
    if legacy_tool_base(rule) == "Read" and cap == "fs.read.file":
        return ["fs.read.file", "fs.search.content", "fs.search.path", "fs.search.list"], spec
    return [cap], spec


def re_match_rule(text):
    import re
    m = re.fullmatch(r"([A-Za-z][A-Za-z0-9_.]*)(?:\((.*)\))?", text)
    if not m: return None
    return m.group(1), (m.group(2) if m.group(2) is not None else "")


__all__ = ["CATALOG_V1", "CAPS_V1", "CAP_INPUT_ALIASES", "CAPS_CATALOGS", "INTERNAL_PLAN", "SERVICE_CONTROL", "SCOPE_EXPAND",
           "HARNESS_NAMES", "HARNESS_MAP", "HARNESS_MAP_EVIDENCE", "SCOPE_EXPAND_TOOLS", "INTERNAL_PLAN_TOOLS",
           "catalog_caps", "expand_caps", "expand_input_caps", "LEGACY_TOOL_CAPS", "LEGACY_INTERNAL_TOOLS",
           "shell_tool_aliases", "canonical_permission_tools", "split_legacy_tools", "normalize_legacy_tool", "normalize_legacy_tools", "legacy_tool_base",
           "shell_qualifier_spec", "shell_scope_rules", "rule_has_parens", "invalid_legacy_tool_specs", "legacy_spec_blocked_caps",
           "legacy_tool_cap", "translate_legacy_tools_detail", "translate_legacy_tools", "legacy_caps",
           "reverse_map", "capability_of", "mapping_state", "event_capability", "claude_tool_for", "native_tool_map",
           "permission_rule", "permission_rule_caps", "native_deny_tools"]
