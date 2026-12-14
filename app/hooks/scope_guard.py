#!/usr/bin/env python3
"""PreToolUse 钩子：定时任务和带权限的成员的一次运行按中立能力判定。

Input:  Claude Code 形状的 PreToolUse JSON（stdin）；环境变量 FCB_SCHEDULE、FCB_SCOPE（范围文件）、YB_HARNESS
Output: 违规时 exit 2，stderr 写原因；否则 exit 0（给搜索带上排除时 exit 0，stdout 写 PreToolUse 的 updatedInput）
Pos:    实例钩子，claude-settings.json 的 PreToolUse（matcher "*"）引用。原生工具名先归一成 permcaps 原子能力，再按
        TaskScope 能力、角色能力 deny、实例通用护栏同一条次序判定；映射表外的名字按未知工具拒绝。Claude 默认成员保持原行为。
        带范围的权限另有写边界（#199）：结构化写只许写工作目录和项目仓库，项目外的路径在这一层就拦，不靠沙箱兜底。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, shlex, sys, unicodedata
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

WRITE = ("Edit", "Write", "MultiEdit", "NotebookEdit")
ALWAYS = ("TodoWrite", "ToolSearch")
data = json.load(sys.stdin)
tool = data.get("tool_name", "")
native_tool = str(data.get("yb_native_tool") or tool)


SENTENCE_END = ("。", "！", "？", ".", "!", "?")
ZH_END = SENTENCE_END[:3]


def sentence_gap(msg):
    """写完的一句和下一句之间的间隔，看前一句的句末标点：中文的句号、叹号、问号后面不加空格，英文的后面加一个
    （空格写死在下一句开头的话，中文实例是“…读边界里。 被拦了不要绕路。”）。private_guard 的 block 是同一条规则。"""
    return "" if msg.endswith(ZH_END) else " "


def block(msg):
    """拦截原因接一句“被拦了不要绕路”。词表里的原因多数自己不带句末标点（scope.read_boundary 这些）：按实例语言补一个再接，
    不然英文实例是“…approved read boundary If you're blocked…”，两句粘在一起；两句之间留多少空看句末标点（sentence_gap）。"""
    msg = msg.rstrip()
    msg = msg if msg.endswith(SENTENCE_END) else msg + T('。')
    sys.stderr.write(msg + sentence_gap(msg) + T('被拦了不要绕路。\n')); sys.exit(2)


def shell_has_bad_control(cmd):
    """shell 命令里有没有 NUL 或别的控制字符：换行和制表符是 shell 本身的空白，其余 Cc 一律不当成能安全表达的输入。"""
    return any(unicodedata.category(ch) == "Cc" and ch not in ("\n", "\t") for ch in str(cmd or ""))


def _upgrade_text_words(text):
    return [w for w in re.split(r"[\s'\"`\\;&|(){}<>\[\],=]+", str(text or "")) if w]


def _upgrade_text_hit(cmd, segments=()):
    """整条命令文字里有没有同时出现以 tasks.py 结尾的词和 upgrade 词。
    只看词形，不执行；引号、-c 字符串、heredoc 正文都在同一份命令文字里扫。能拆开时连 shell 拼起来的词也扫。"""
    words = _upgrade_text_words(cmd)
    for ws in segments or ():
        for w in ws: words.extend(_upgrade_text_words(w))
    return any(w.endswith("tasks.py") for w in words) and "upgrade" in words


def tasks_upgrade_command(cmd):
    """命令里有没有直接调 tasks.py upgrade。按词判断：只有命令位置是 python/python3、参数里连着 tasks.py upgrade 才拦；
    引号里整段提到这句话只是 echo、commit、grep 的参数，不是命令。切不开、命令名由变量或命令替换拼出时，
    只有整条命令文字里同时出现以 tasks.py 结尾的词和 upgrade 词，才按可能升级拒绝。返回 direct/unknown/空串，调用方按原因给提示。"""
    try: segments = shell_word_segments(cmd)
    except ValueError: return "unknown" if _upgrade_text_hit(cmd) else ""
    unknown = False
    for words in segments:
        if not words: continue
        if "\0" in words[0] or "$" in words[0]:
            unknown = True
            continue
        if os.path.basename(words[0]) not in ("python", "python3"): continue
        for i, w in enumerate(words[1:-1], 1):
            if os.path.basename(w) == "tasks.py" and words[i + 1] == "upgrade": return "direct"
    return "unknown" if unknown and _upgrade_text_hit(cmd, segments) else ""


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


_I18N = []


def _i18n():
    """实例根目录的 i18n.py 按文件路径取一次；读不到返回 None，调用方按失败关闭处理。"""
    if not _I18N:
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            spec = importlib.util.spec_from_file_location("fcb_i18n_scope_guard", os.path.join(root, "i18n.py"))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _I18N.append(m)
        except Exception: _I18N.append(None)
    return _I18N[0]


_WFPATH = []


def _wfpath():
    """实例根目录的 wfpath.py 按文件路径取一次；读不到返回 None，公共运行时名单按空处理（失败关闭）。"""
    if not _WFPATH:
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            spec = importlib.util.spec_from_file_location("fcb_wfpath_scope_guard", os.path.join(root, "wfpath.py"))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _WFPATH.append(m)
        except Exception: _WFPATH.append(None)
    return _WFPATH[0]


def tr(key, **kw):
    """钩子里的拦截原因。实例语言读不到时按中文；词表缺失是护栏故障，交给失败关闭外壳。"""
    m = _i18n()
    if m is None: raise RuntimeError("i18n catalog is unreadable")
    lang = "zh"
    cp = os.environ.get("FCB_CONFIG") or ""
    if cp and os.path.isfile(cp):
        try:
            with open(cp, encoding="utf-8") as f: lang = json.load(f).get("language", "zh")
        except Exception:
            lang = "zh"
    return m.tr(lang if lang in ("zh", "en") else "zh", key, **kw)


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
    """范围文件给出的原子能力。v2 直接按冻结词表展开；旧 tools 严格翻译，大小写和别名不归一；翻译不了按空处理（失败关闭）。"""
    pc = _pc()
    if not pc: return []
    if sc.get("profile") == "default" and not is_default_scope(sc): return []
    if "caps" in sc:
        if sc.get("caps") == "*": return []   # 形状不对的 * 不当全量能力放；默认范围在前面已经单独放行
        return pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    if "tools" in sc:
        caps = pc.translate_legacy_tools([] if sc.get("tools") is None else sc.get("tools"))
        if sc.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")   # 旧范围里已批的具体 MCP 名单不能因能力化变窄
        return caps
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
        block(tr("scope.instance_config_unreadable"))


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
    """结构化文件/搜索事件涉及的路径。写类只取目标路径；搜索类凡是像路径的参数都核。
    Glob/find_file_by_name 的 pattern/query 本身也能带目录：取通配符之前那一段按路径核；Grep 的搜索词不是路径。"""
    out = []

    def add(v):
        x = re.split(r"[*?\[{]", str(v), 1)[0]
        if x.startswith(("/", "~")) or ".." in x.split("/"): out.append(realpath(x, cwd))

    for k in ("file_path", "path", "notebook_path"):
        if isinstance(ti.get(k), str) and ti.get(k): out.append(realpath(ti[k], cwd))
    if tool in ("Grep", "Glob", "LS"):
        content_keys = {"pattern", "regex", "query"} if tool == "Grep" else set()
        for k, v in ti.items():
            if k in content_keys or k in ("file_path", "path", "notebook_path") or not isinstance(v, str): continue
            add(v)
    if not out and tool in ("Read", "Grep", "Glob", "LS", "NotebookRead"): out.append(os.path.realpath(cwd))
    return out


_CRED_FALLBACK = (".claude", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                  ".netrc", ".git-credentials", ".npmrc", ".pypirc")


def _cred_home_names():
    """home 下凭据类名字的唯一清单（secfix E）：wfpath.CREDENTIAL_HOME_NAMES，tasks.CRED、grants.NEVER_HOME 同一份。
    钩子沙箱里 wfpath 读不到时用内嵌兜底（和清单同步，只许多不许少）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "CREDENTIAL_HOME_NAMES", None) or _CRED_FALLBACK)


def private_shape(p, cfg, inst):
    """实例通用护栏的私密路径形状：环境/凭据/实例状态。所有 harness 的结构化读写同判。"""
    base = os.path.basename(p)
    home = os.path.realpath(os.path.expanduser("~"))
    if base == ".env" or base.startswith(".env."): return True
    fixed = [os.path.join(home, ".config", "we" + "com"), os.path.join(home, ".config", "yonty-bot")]
    fixed += [os.path.join(home, x) for x in _cred_home_names()]
    fixed += [os.path.expanduser(x) for x in cfg.get("credential_paths") or [] if isinstance(x, str)]
    if any(under(p, x) for x in fixed): return True
    if p == os.path.join(inst, "config.json") or under(p, os.path.join(inst, "state")) or under(p, os.path.join(inst, "logs")): return True
    return False


PATH_RULE_CAPS = {
    "fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list",
    "fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook",
}


def _newline_masked(cmd):
    """引号外的换行先当命令分隔符；引号里的换行照旧是字符串内容。"""
    out, quote, esc = [], "", False
    for c in str(cmd or ""):
        if esc:
            out.append(c); esc = False; continue
        if c == "\\" and quote != "'":
            out.append(c); esc = True; continue
        if quote:
            if c == quote: quote = ""
            out.append(c); continue
        if c in ("'", '"'):
            quote = c; out.append(c); continue
        out.append(";" if c == "\n" else c)
    return "".join(out)


def _scan_dollar_sub(s, start):
    depth, quote, esc = 1, "", False
    for j in range(start + 2, len(s)):
        c = s[j]
        if esc:
            esc = False; continue
        if c == "\\" and quote != "'":
            esc = True; continue
        if quote:
            if c == quote: quote = ""
            continue
        if c in ("'", '"'):
            quote = c; continue
        if c == "(": depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0: return s[start + 2:j], j + 1
    return None


def _scan_backtick(s, start):
    esc = False
    for j in range(start + 1, len(s)):
        c = s[j]
        if esc:
            esc = False; continue
        if c == "\\":
            esc = True; continue
        if c == "`": return s[start + 1:j], j + 1
    return None


def _extract_substitutions(cmd):
    """命令替换先抽出来递归判；外层原位留一个普通词。单引号里的替换不执行，双引号里的照常执行。"""
    s, out, buf, quote, esc, n, i = str(cmd or ""), [], [], "", False, 0, 0
    while i < len(s):
        c = s[i]
        if esc:
            buf.append(c); esc = False; i += 1; continue
        if c == "\\" and quote != "'":
            buf.append(c); esc = True; i += 1; continue
        if quote:
            if c == quote:
                quote = ""; buf.append(c); i += 1; continue
            active = quote == '"' and ((c == "$" and i + 1 < len(s) and s[i + 1] == "(") or c == "`")
            if not active:
                buf.append(c); i += 1; continue
        elif c in ("'", '"'):
            quote = c; buf.append(c); i += 1; continue
        elif not ((c == "$" and i + 1 < len(s) and s[i + 1] == "(") or c == "`"):
            buf.append(c); i += 1; continue
        r = _scan_dollar_sub(s, i) if c == "$" else _scan_backtick(s, i)
        if not r: raise ValueError("unclosed command substitution")
        inner, i = r
        if c == "`": inner = inner.replace("\\`", "`")
        n += 1; out.append(inner); buf.append("\0YB_SUB_" + str(n) + "\0")
    return "".join(buf), out


def _scan_quote(s, start):
    """扫一对引号，返回 (原文, 去掉引号和转义后的文本, 结束下标, 双引号里有没有命令替换)。"""
    q, raw, cooked, subst, j = s[start], [], [], False, start + 1
    while j < len(s):
        c = s[j]
        if c == q: return "".join(raw), "".join(cooked), j + 1, subst
        if q == '"' and c == "\\" and j + 1 < len(s) and s[j + 1] in '\\"$`\n':
            raw.append(c); raw.append(s[j + 1])
            if s[j + 1] != "\n": cooked.append(s[j + 1])
            j += 2; continue
        if q == '"' and (c == "`" or (c == "$" and j + 1 < len(s) and s[j + 1] == "(")): subst = True
        raw.append(c); cooked.append(c); j += 1
    return None


def _ansi_cooked(raw):
    """bash 的 $'...' 里常见的反斜杠转义。只用于判断命令词，不执行任何内容。"""
    out, i = [], 0
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
              "\\": "\\", "'": "'", '"': '"', "?": "?"}
    while i < len(raw):
        if raw[i] != "\\" or i + 1 >= len(raw):
            out.append(raw[i]); i += 1; continue
        c = raw[i + 1]; i += 2
        if c in simple: out.append(simple[c]); continue
        if c in ("x", "u", "U"):
            n = {"x": 2, "u": 4, "U": 8}[c]
            digits = raw[i:i + n]
            take = 0
            while take < len(digits) and digits[take] in "0123456789abcdefABCDEF": take += 1
            if take:
                out.append(chr(int(digits[:take], 16))); i += take
            continue
        if c in "01234567":
            digits = c + raw[i:i + 2]
            take = 1
            while take < 3 and take < len(digits) and digits[take] in "01234567": take += 1
            out.append(chr(int(digits[:take], 8))); i += take - 1; continue
        if c == "c" and i < len(raw):
            out.append(chr(ord(raw[i].upper()) & 0x1f)); i += 1; continue
        out.append(c)
    return "".join(out)


def _scan_parameter(s, start):
    """${...} 的内容。这里只为继续往里找命令替换，不按 shell 求值。"""
    depth, quote, esc = 1, "", False
    for j in range(start + 2, len(s)):
        c = s[j]
        if esc:
            esc = False; continue
        if c == "\\" and quote != "'":
            esc = True; continue
        if quote:
            if c == quote: quote = ""
            continue
        if c in ("'", '"'):
            quote = c; continue
        if c == "{": depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0: return s[start + 2:j], j + 1
    return None


def _lex_shell(cmd):
    """把一条 shell 文本拆成词。返回 (本层词, 分隔符, 引号/替换里的文本, 有没有命令替换)；只取词形，不执行。"""
    s, words, ops, nested, cur, i = str(cmd or ""), [], [], [], [], 0
    started, substitution = False, False

    def endword():
        nonlocal cur, started
        if started: words.append("".join(cur))
        cur, started = [], False

    while i < len(s):
        c = s[i]
        if c in " \t\r": endword(); i += 1; continue
        if c == "\n": endword(); ops.append(";"); i += 1; continue
        if c == "#" and not started:
            j = s.find("\n", i + 1); i = len(s) if j < 0 else j; continue
        if c in ";&|(){}":
            endword(); ops.append(c); i += 1; continue
        if c in "<>":
            endword(); ops.append(c)
            if i + 1 < len(s) and s[i + 1] == "(":
                r = _scan_dollar_sub(s, i)   # <(...) / >(...) 和 $(...) 的括号形状相同
                if not r: raise ValueError("unclosed process substitution")
                inner, i = r; nested.append(inner); substitution = True; continue
            i += 1; continue
        if c == "\\":
            if i + 1 >= len(s): raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            cur.append(s[i + 1]); started = True; i += 2; continue
        if c in ("'", '"') or (c == "$" and i + 1 < len(s) and s[i + 1] in ("'", '"')):
            ansi, qpos = c == "$" and s[i + 1] == "'", i + 1 if c == "$" else i
            r = _scan_quote(s, qpos)
            if not r: raise ValueError("unclosed quote")
            raw, cooked, end, qsub = r
            if ansi:
                cooked = _ansi_cooked(raw); nested.append(cooked)
            nested.append(raw); cur.extend(cooked); started = True; substitution = substitution or qsub; i = end; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            r = _scan_dollar_sub(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; nested.append(inner); cur.append("\0"); started = True; substitution = True; continue
        if c == "`":
            r = _scan_backtick(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; nested.append(inner); cur.append("\0"); started = True; substitution = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "{":
            r = _scan_parameter(s, i)
            if not r: raise ValueError("unclosed parameter expansion")
            inner, i = r; nested.append(inner); cur.append("\0"); started = True; substitution = True; continue
        cur.append(c); started = True; i += 1
    endword()
    return words, ops, nested, substitution


def shell_words_recursive(cmd, depth=0):
    """整层命令的词；引号里的内容按 shell 文本再拆一遍，替换里的命令也递归拆。"""
    if depth > 8: raise ValueError("shell quoting is nested too deeply")
    words, ops, nested, substitution = _lex_shell(cmd)
    out = list(words)
    for text in nested:
        if text: out.extend(shell_words_recursive(text, depth + 1)[0])
    return out, ops, substitution


def simple_echo_or_printf(cmd):
    """整条命令是不是只有 echo/printf 和它的重定向：没有管道、分号、子命令或替换。切不开时报错，由调用方按命中处理。"""
    words, ops, _nested, substitution = _lex_shell(cmd)
    if substitution or any(c not in "<>" for c in ops): return False
    return bool(words) and words[0] in ("echo", "printf")


def _prefix_parts(prefix):
    try: return shlex.split(prefix)
    except ValueError: return [x for x in prefix.split() if x]


def _command_word_is(word, prefix):
    return bool(prefix) and (word == prefix or word.endswith("/" + prefix))


def strict_shell_rule_match(spec, cmd):
    """非 Claude harness 的 shell 前缀规则：整条命令拆词后任何位置命中都算；简单 echo/printf 是唯一例外。"""
    if not spec.endswith(":*"): return shell_rule_match(spec, cmd)
    prefix = spec[:-2]
    try:
        simple = simple_echo_or_printf(cmd)
        words, _ops, _substitution = shell_words_recursive(cmd)
    except ValueError: return True   # 切不开时 shell 拒绝规则按命中处理：失败关闭
    if simple: return False
    parts = _prefix_parts(prefix)
    if not parts: return False
    if len(parts) == 1: return any(_command_word_is(x, parts[0]) for x in words)
    n = len(parts)
    return any(_command_word_is(words[i], parts[0]) and words[i + 1:i + n] == parts[1:] for i in range(0, len(words) - n + 1))


_ASSIGN_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")


def _skip_assignments(words):
    i = 0
    while i < len(words) and _ASSIGN_WORD.match(words[i] or ""): i += 1
    return i


def _strip_control(words):
    w = list(words)
    while w and w[0] in ("then", "do", "else", "elif", "if", "while", "until"): w = w[1:]
    return w


def _shell_c_command_index(words):
    """sh/bash 词列里由 -c 指出的命令串下标。短选项可以连写（-lc、-xc）；
    -o/-O 后面是它的参数，那个参数里的 c 不是命令开关。遇到第一个非选项或 -- 就不是 shell 自己的选项区了。"""
    i, long_takes = 1, {"--init-file", "--rcfile"}
    while i < len(words):
        x = words[i]
        if x == "--" or not x.startswith("-") or x == "-": return None
        if x in long_takes: i += 2; continue
        if x.startswith("--"): i += 1; continue
        cluster = x[1:]
        j = 0
        while j < len(cluster):
            ch = cluster[j]
            if ch == "c": return i + 1
            if ch in ("o", "O"):
                if j + 1 == len(cluster): i += 1   # 参数在下一个词
                break   # 余下的是 -o/-O 的参数，不是选项
            j += 1
        i += 1
    return None


def _option_end(words, takes=(), assignments=False, dash_option=False):
    """外壳程序选项区的结束下标。takes 是带一个值的选项；短选项的值连写时只占当前词。认不全的选项按不占下一个词处理。"""
    i = 1
    while i < len(words):
        x = words[i]
        if x == "--": return i + 1
        if x == "-" and dash_option: i += 1; continue
        if x.startswith("--"):
            if "=" in x: i += 1; continue
            i += 2 if x in takes else 1
            continue
        if x.startswith("-") and x != "-":
            if x in takes: i += 2; continue
            if len(x) > 2:
                hit = next((j for j, ch in enumerate(x[1:]) if "-" + ch in takes), None)
                if hit is not None:
                    i += 2 if hit + 1 == len(x) - 1 else 1
                    continue
            i += 1; continue
        if assignments and _ASSIGN_WORD.match(x): i += 1; continue
        break
    return i


def _launcher_inner(words):
    """会另外起一条命令的常用外壳和前置程序。返回候选下标和要递归拆的命令串；调用方递归剥到剥不动为止。"""
    if not words: return [], []
    cmd, idx, nested = os.path.basename(words[0]), [], []

    def add(i):
        if 0 <= i < len(words) and i not in idx: idx.append(i)

    if cmd in ("nohup", "command", "builtin", "setsid"):
        add(_option_end(words))
    elif cmd == "exec":
        add(_option_end(words, takes=("-a",)))
    elif cmd == "time":
        add(_option_end(words, takes=("-o", "-f", "--output", "--format")))
    elif cmd == "nice":
        add(_option_end(words, takes=("-n", "--adjustment")))
    elif cmd == "ionice":
        add(_option_end(words, takes=("-c", "-n", "-p", "-P", "-u", "--class", "--classdata", "--pid", "--pgid", "--uid")))
    elif cmd == "stdbuf":
        add(_option_end(words, takes=("-i", "-o", "-e", "--input", "--output", "--error")))
    elif cmd == "timeout":
        i = _option_end(words, takes=("-k", "--kill-after", "-s", "--signal"))
        if i < len(words): i += 1
        add(i)
    elif cmd == "chrt":
        i = _option_end(words, takes=("-T", "-P", "-D", "--sched-runtime", "--sched-period", "--sched-deadline"))
        if i < len(words): i += 1
        add(i)
    elif cmd == "taskset":
        i, cpu_list = 1, False
        while i < len(words):
            x = words[i]
            if x == "--": i += 1; break
            if x in ("-c", "--cpu-list"):
                cpu_list = True; i += 2; continue
            if (x.startswith("-c") and len(x) > 2) or x.startswith("--cpu-list="):
                cpu_list = True; i += 1; continue
            if x.startswith("-") and x != "-": i += 1; continue
            break
        if i < len(words) and not cpu_list: i += 1
        add(i)
    elif cmd == "sudo":
        takes = ("-u", "-g", "-h", "-p", "-C", "-T", "-R", "-D", "-U", "-c", "-r", "-t",
                 "--user", "--group", "--host", "--prompt", "--close-from", "--login-timeout", "--command-timeout",
                 "--chdir", "--chroot", "--login-class", "--role", "--type")
        add(_option_end(words, takes=takes, assignments=True))
    elif cmd == "xargs":
        takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s",
                 "--arg-file", "--delimiter", "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
        add(_option_end(words, takes=takes))
    elif cmd == "env":
        takes = ("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0")
        add(_option_end(words, takes=takes, assignments=True, dash_option=True))
        for i, x in enumerate(words[1:], 1):
            if x in ("-S", "--split-string") and i + 1 < len(words): nested.append(words[i + 1])
            elif x.startswith("-S") and len(x) > 2: nested.append(x[2:])
            elif x.startswith("--split-string="): nested.append(x.split("=", 1)[1])
    elif cmd == "systemd-run":
        takes = ("-H", "-M", "-u", "-p", "-E", "--host", "--machine", "--unit", "--property", "--description", "--slice", "--service-type",
                 "--uid", "--gid", "--nice", "--working-directory", "--setenv", "--path-property", "--socket-property", "--expand-environment",
                 "--timer-property", "--on-active", "--on-boot", "--on-startup", "--on-unit-active", "--on-unit-inactive", "--on-calendar", "--watchdog")
        add(_option_end(words, takes=takes))
    elif cmd == "find":
        for i, x in enumerate(words[1:], 1):
            if x in ("-exec", "-execdir"): add(i + 1)
    elif cmd == "ssh":
        takes = ("-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-R", "-S", "-W", "-w")
        i = _option_end(words, takes=takes)
        if i < len(words):
            add(i + 1)
            if i + 1 < len(words): nested.append(" ".join(words[i + 1:]))
    elif cmd in ("sh", "bash", "dash", "zsh", "ksh"):
        k = _shell_c_command_index(words)
        if k is not None and k < len(words): nested.append(words[k])
    elif cmd == "eval" and len(words) > 1:
        raw = " ".join(words[1:])
        nested.append(raw)
        grouped = " ".join(shlex.quote(x) if any(c.isspace() for c in x) else x for x in words[1:])
        if grouped != raw: nested.append(grouped)
        idx.append(1)
    return idx, nested


def _command_word_variants(part):
    """一个 shell 片段的候选命令词列：原样、去掉复合命令保留字、去掉赋值前缀、递归去掉会再起命令的外壳。
    词列不再拼回去：引号包住的一个参数仍是一个词，句子里提到命令文字不会变成命令位置。"""
    out, nested, seen = [], [], set()

    def add(words):
        key = tuple(words)
        if words and key not in seen:
            seen.add(key); out.append(list(words)); return True
        return False

    def launchers(words, depth=0):
        if depth > 12: raise ValueError("command launchers are nested too deeply")
        idx, inner = _launcher_inner(words)
        nested.extend(inner)
        for k in idx:
            rest = words[k:]
            if add(rest): launchers(rest, depth + 1)

    if not part: return out, nested
    add(part)
    w = _strip_control(part)
    if w != part: add(w)
    launchers(w)
    i = _skip_assignments(w)
    if i:
        add(w[i:]); launchers(w[i:])
    return out, nested


def _command_variants(part):
    """一个 shell 片段的候选命令头：原样、去掉复合命令保留字、去掉赋值前缀、去掉会再起命令的外壳。"""
    variants, nested = _command_word_variants(part)
    out = []
    for words in variants:
        text = " ".join(words).strip()
        if text and text not in out: out.append(text)
    return out, nested


def shell_word_segments(cmd, depth=0):
    """shell 命令拆成候选命令词列。命令替换、sh -c 和 eval 的字面参数递归拆；切不开时报错，由调用方按命中处理。"""
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, substitutions = _extract_substitutions(cmd)
    try:
        lex = shlex.shlex(_newline_masked(masked), posix=True, punctuation_chars=";&|()")
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError as e:
        raise ValueError("shell command cannot be segmented safely") from e
    parts, cur = [], []
    for tok in tokens:
        if tok in ("{", "}") or (tok and all(c in ";&|()" for c in tok)):
            if cur: parts.append(cur); cur = []
        else:
            cur.append(tok)
    if cur: parts.append(cur)
    out, seen = [], set()

    def add(words):
        key = tuple(words)
        if words and key not in seen:
            seen.add(key); out.append(words)

    for part in parts:
        variants, nested = _command_word_variants(part)
        for words in variants: add(words)
        for text in nested + substitutions:
            for x in shell_word_segments(text, depth + 1): add(x)
        substitutions = []
    return out


def shell_segments(cmd, depth=0):
    """shell 命令拆成候选命令头。命令替换、sh -c 和 eval 的字面参数递归拆；切不开时报错，由调用方按命中处理。"""
    out = []
    for words in shell_word_segments(cmd, depth):
        text = " ".join(words).strip()
        if text and text not in out: out.append(text)
    return out


def _part_heads(part, depth, out, laundered=False):
    """一段命令里真正执行的命令词列，追加进 out：去掉保留字和赋值前缀，会再起命令的外壳程序（sudo、env、xargs、find -exec 这些）换成它们起的
    那几条（一段里带起几条就列几条），递归到剥不动为止；sh -c、eval 的字面参数按命令再拆。
    每条是 (词列, 干净)：剥掉过赋值前缀、经外壳程序倒手、命令词带路径分隔（evilbin/git、/opt/x/git）都算不干净——
    带限定的 shell 只认干净的：这些写法下"git"两个字保证不了跑的是真 git（secfix A/B）。"""
    if depth > 12: raise ValueError("command launchers are nested too deeply")
    w = _strip_control(list(part))
    skipped = _skip_assignments(w)
    if skipped: laundered = True
    w = w[skipped:]
    if not w: return
    idx, nested = _launcher_inner(w)
    if not idx: out.append((w, not laundered and "/" not in w[0] and os.sep not in w[0]))
    for k in idx:
        if w[k:]: _part_heads(w[k:], depth + 1, out, laundered=True)
    for text in nested:
        for hw in shell_command_heads(text, depth + 1):
            out.append((hw[0], True))   # 命令替换里跑什么取决于替换结果，按不干净算
    return


def shell_command_heads(cmd, depth=0):
    """一条 shell 命令里每一段真正执行的命令的词列（整条命令按 ;、&&、管道、换行分段，每段见 _part_heads）。
    命令替换里的命令递归拆；切不开抛 ValueError，由调用方按不放行处理。给带限定的 shell 用：每一段都得落在限定里。"""
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, substitutions = _extract_substitutions(cmd)
    try:
        lex = shlex.shlex(_newline_masked(masked), posix=True, punctuation_chars=";&|()")
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError as e:
        raise ValueError("shell command cannot be segmented safely") from e
    parts, cur = [], []
    for tok in tokens:
        if tok in ("{", "}") or (tok and all(c in ";&|()" for c in tok)):
            if cur: parts.append(cur); cur = []
        else:
            cur.append(tok)
    if cur: parts.append(cur)
    out = []
    for part in parts:
        _part_heads(part, depth, out)
        for text in substitutions:
            out.extend(shell_command_heads(text, depth + 1))
    return out


def _spec_parts(spec):
    """一条 shell 限定钩子能判时的词列：前缀:* 去掉结尾的 :*，整条命令原样；别的通配写法判不了，返回空。"""
    core = spec[:-2] if spec.endswith(":*") else spec
    if not core.strip() or any(c in core for c in "*?[]"): return []
    return core.split()


def _head_matches(words, parts, prefix):
    """一段命令的词列是不是这条限定：命令词等于限定的第一个词（带路径的只看最后一截），多词限定后面几个词也得对上；整条相等的限定不许再多词。"""
    if not words or not (words[0] == parts[0] or words[0].endswith("/" + parts[0])): return False
    if words[1:len(parts)] != parts[1:]: return False
    return prefix or len(words) == len(parts)


def shell_qualifier_miss(sc, cmd, raw=None):
    """范围-工具只给了带限定的 shell（Bash(git:*)，没有不带限定的 Bash）时，这条命令里第一段不在限定里的命令词；全在限定里返回空串。
    名单里有整个 Bash、或者没有限定时不用核，返回空串。限定里判不了的写法（通配）不猜，命令切不开也不猜：整条不放（返回 ?）。
    cmd 是剥掉 heredoc 正文后的（wfpath.cut_heredocs，和别的护栏同一份）：正文里的引号不影响词法，EOF 之后接的命令留在里面逐条判（secfix C）。
    raw 是原文：剥完和原文一样、原文又带着 heredoc 操作符，是剥不动（没有结束标记、bash 会展开、多行引号），按判不清整条不放。"""
    if raw is not None and raw == cmd and re.search(r"<<-?[\'\"]?[A-Za-z_]", raw): return "?"
    pc = _pc()
    state = pc.shell_scope_rules(sc.get("tools")) if pc else {"whole": False, "qualified": []}
    if state["whole"] or not state["qualified"]: return ""
    rules = [(spec, _spec_parts(spec)) for spec in state["qualified"]]
    judgeable = [(spec, parts) for spec, parts in rules if parts]
    if not judgeable: return "?"
    try: heads = shell_command_heads(cmd)
    except ValueError: return "?"
    if not heads: return "?"
    for entry in heads:
        words, clean = entry if isinstance(entry, tuple) else (entry, False)
        if not clean: return "?"
        if not any(_head_matches(words, parts, spec.endswith(":*")) for spec, parts in judgeable): return words[0]
        if any(parts[0] == "git" for spec, parts in judgeable if _head_matches(words, parts, spec.endswith(":*"))) and _git_exec_smell(words): return words[0]
    return ""


# git 自己的执行口子（secfix A）：-c 的危险键、--exec-path、--config-env。判不清（-c 没写 key=value）也拒。
_GIT_BAD_KEYS = ("alias.", "core.pager", "core.sshcommand", "core.editor", "diff.external", "core.fsmonitor",
                 "core.hookspath", "credential.helper", "core.sshvariant", "gpg.program", "core.pager ")
_GIT_BAD_FLAGS = ("--exec-path", "--config-env")


def _git_exec_smell(words):
    """git 调用里有没有借 git 自己执行任意命令的写法。-c 的键按小写比对（git 配置键不分大小写）；
    键值切不开、写法认不出都按有味道算（判不清就拒）。"""
    if not words or words[0] != "git": return ""
    i = 1
    while i < len(words):
        w = words[i]
        if w == "--": return ""
        if any(w == f or w.startswith(f + "=") for f in _GIT_BAD_FLAGS): return w
        if w == "-c":
            if i + 1 >= len(words): return w
            kv = words[i + 1]
            i += 2
        elif w.startswith("-c") and len(w) > 2:
            kv = w[2:]
            i += 1
        elif w.startswith("--"):
            i += 1
            continue
        else:
            i += 1
            continue
        if "=" not in kv: return "-c"
        key = kv.split("=", 1)[0].strip().lower()
        if any(key.startswith(k.strip()) for k in _GIT_BAD_KEYS): return kv
    return ""


def shell_rule_match(spec, cmd):
    """shell 规则逐段判：复合命令里任何一段命中都算命中；切不开按命中处理（拒绝规则失败关闭）。"""
    import fnmatch
    try: segments = shell_segments(cmd)
    except ValueError: return True   # 切不开时 shell 拒绝规则按命中处理：失败关闭
    if spec.endswith(":*"):
        prefix = spec[:-2]
        return any(x.startswith(prefix) for x in segments)
    if "*" in spec: return any(fnmatch.fnmatchcase(x, spec) for x in segments)
    return any(x == spec for x in segments)


def rule_spec_judgable(cap, spec):
    """这条带参数的规则能不能在中立事件上判。路径类能力的 fnmatch 和 shell 前缀能判；domain 这类没有中立目标语义的规则判不了。"""
    if not spec: return True
    if cap == "shell.exec": return True
    return cap in PATH_RULE_CAPS


def rule_match(rule, cap, ti, cwd, strict_shell=False):
    """Narrow Claude-settings rule matcher used for instance deny_extra: Tool or Tool(spec). Path specs use fnmatch; non-Claude shell prefixes apply to every shell word."""
    pc = _pc()
    if not pc: return False
    rcaps, spec = pc.permission_rule_caps(rule)
    if cap not in rcaps: return False
    if not spec: return True
    import fnmatch
    if cap == "shell.exec":
        if not strict_shell: return False   # Claude 的 Bash 规则由原生 permissions 判，钩子层保持主干行为
        cmd = str((ti or {}).get("command") or (ti or {}).get("CommandLine") or "")
        return strict_shell_rule_match(spec, cmd)
    paths = event_paths(ti or {}, cwd)
    expanded = os.path.expanduser(spec)
    if expanded.startswith("//"): expanded = expanded[1:]
    variants = {expanded, os.path.realpath(expanded)}
    if expanded.endswith(os.sep + "**"):
        variants.add(expanded[:-3].rstrip(os.sep) or os.sep)
        variants.add(os.path.realpath(expanded[:-3].rstrip(os.sep) or os.sep))
    return any(fnmatch.fnmatchcase(p, x) or p == x for p in paths for x in variants)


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
        if not isinstance(v, str) or not v.strip() or v.strip() in tr("scope.workflow_specials").split("|"): continue
        w = os.path.expanduser(v.strip())
        if not os.path.isabs(w): w = os.path.join(inst, w)
        w = w.rstrip(os.sep) or os.sep
        out.append(os.path.dirname(w) if w.endswith(".md") else w)
    return out


def extra_denied(cap, ti, cwd, cfg, failclosed=True, strict_shell=False):
    """实例 deny_extra。规则和本次能力无关才跳过；非 Claude harness 有关但判不了时整个能力拒，Claude 的这类规则交给原生权限判。"""
    pc = _pc()
    if not pc: return True
    for rule in cfg.get("deny_extra") or []:
        if not isinstance(rule, str): continue
        rcaps, spec = pc.permission_rule_caps(rule)
        if cap not in rcaps: continue
        if cap == "shell.exec" and not strict_shell: continue   # Claude 的 Bash deny 已由原生 permissions 判；这里不加新口径
        if not rule_spec_judgable(cap, spec):
            if failclosed: return True
            continue
        if rule_match(rule, cap, ti, cwd, strict_shell=strict_shell): return True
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
    pc = _pc()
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
        out.append(os.path.realpath(core.rstrip(os.sep) or os.sep))
    return sorted(set(out)), wild


def search_hits_locked(cap, ti, cwd, cfg):
    """这次搜索或列目录会不会露出锁住的目录里的东西：搜索根（或搜索根的上级）盖住了被锁的目录，或者规则带通配定不出目录。
    返回 (盖住的锁住目录, 是不是带通配定不出)。"""
    dirs, wild = locked_dirs(cap, cfg)
    roots = event_paths(ti, cwd) or [os.path.realpath(cwd)]
    return [d for d in dirs if any(under(d, r) for r in roots)], wild


def search_exclusion(harness, native_tool, ti, locked):
    """给这次搜索带上排除（能带就带）：这家这个工具有排除参数时返回改好的 tool_input，带不了返回 None。
    调用方已经写了这个参数（自己挑了要搜哪些文件）时排除和它并不成一条：按带不了算，交给调用方拒。"""
    key = SEARCH_EXCLUDE_KEY.get((harness, native_tool))
    if not key or not locked: return None
    upd = dict(ti or {})
    if str(upd.get(key) or "").strip(): return None
    names = [os.path.basename(d.rstrip(os.sep) or os.sep) for d in locked]
    if any(not n or any(c in n for c in "*?[!") for n in names): return None   # 目录名里带通配符，排除写不准：不猜
    upd[key] = " ".join("!**/" + n + "/**" for n in dict.fromkeys(names))
    return upd


UPDATED = []   # 带上排除后改过的参数：记在这里，最后放行时一起交回（中间的能力白名单、读边界照旧按原来的根判完）


SERVICE_MARK = "yb-service-control"   # 放行时交给适配器的标记：这条命令是本实例的服务通道。agy、Devin 的适配器据此不把它改写进沙箱（P1b MR6）

# ReadSpec 的 runtime_public（P1b MR6）：启动智能体和操作系统要用的公共运行文件，显式逐项列，不写整棵 /。
# 结构化读检查放行它们，和沙箱同判：沙箱里这些本来就读得到，shell 能读、结构化工具却读不到就不是同一条边界。
# 两个 shell 解释器是服务自己点名要起的那两个（改写箱的 -- /bin/bash 或 /bin/sh、假 shell 和最小命令都经它们跑），按真实路径比：
# /bin 是 /usr/bin 的软链时，/bin/sh、/usr/bin/sh、dash 落到同一个真实路径。
RUNTIME_PUBLIC = tuple(getattr(_wfpath(), "RUNTIME_PUBLIC", ()))


def needs_shell_box():
    """这份范围要不要 shell 读边界（P1b MR6）：非 Claude、不是定时运行、带读边界并且给了 shell.exec。默认范围、只为搭沙箱的范围、形状不对的不要。"""
    if not harness or sched or sc.get("profile") == "default" or sc.get("caps") == "*": return False
    try: caps = set(scope_caps(sc))
    except ValueError: return True   # 范围的能力读不出：按要边界算（失败关闭），下面的能力白名单同样什么都不放
    return "shell.exec" in caps and bool(sc.get("profile") == "scoped" or sc.get("enforce_read") or sc.get("read"))


def ok(reason=""):
    """放行。带上了排除的，把改过的参数交回给智能体（PreToolUse 的 updatedInput）；带不了又必须带的在前面已经拦了。
    reason 非空是给适配器的标记（服务通道命令），只在要 shell 读边界的范围下写，别的范围照旧什么都不输出。"""
    if UPDATED: sys.stdout.write(json.dumps({"hookSpecificOutput": UPDATED[-1]}, ensure_ascii=False))
    elif reason: sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecisionReason": reason}}))
    sys.exit(0)


def read_boundary_ok(p, sc, cwd, cfg):
    """读边界：工作目录、项目仓库、已批准的项目外读、实例级额外工作根（add_dirs），和登记的公共运行文件。私密、凭据、实例状态在前面已经拒了。"""
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or []) + [os.path.realpath(x) for x in RUNTIME_PUBLIC]
    return any(under(p, x) for x in roots if isinstance(x, str) and x)


def write_boundary_ok(p, sc, cwd):
    """写边界：工作目录和项目仓库以内。已批的范围-读只给读；实例目录、工作流文件在 instance_policy 里已经拒了。"""
    roots = [cwd, sc.get("repo") or ""]
    return any(under(p, x) for x in roots if isinstance(x, str) and x)


def request_scope_ok(sc, cwd, cfg):
    """Devin request_scope 是一次性边界申请：按目标路径的读/写边界现判，不留下永久放行。"""
    ti = data.get("tool_input") or {}
    paths = event_paths(ti, cwd)
    if not paths: return False
    if tool in WRITE: return all(write_boundary_ok(p, sc, cwd) for p in paths)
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
sc = {}
if sched or path:
    try:
        with open(path) as f: sc = json.load(f)
    except Exception:
        block(T('定时任务的范围文件读不了，这一轮什么工具都不放。'))

pc = _pc()
harness = scope_harness(sc)
cap = event_capability(harness)
ti = data.get("tool_input") or {}
# 行末 heredoc 的正文（<<EOF … EOF）是交给程序的标准输入，不是命令：判命令的几处先剥掉正文，只判命令本身（判法和别的护栏共用一份 wfpath.cut_heredocs）。
# 认通道命令（control_cmd）照旧用原命令。
judge = dict(ti, command=_hook_failclosed.heredoc_free(ti["command"])) if tool == "Bash" and isinstance(ti.get("command"), str) else ti
cwd = data.get("cwd") or os.getcwd()
cfg = config()
inst = instance_root(cfg)
paths = event_paths(ti, cwd)

WRITE_CAPS = {"fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook"}


def instance_policy():
    """实例通用路径策略。 Claude 的默认/普通任务由原生 permissions 覆盖；这里不重判，保持钩子层零变化。其余范围和 harness 先过这一层。"""
    if not paths: return
    if any(private_shape(p, cfg, inst) for p in paths): block(tr("scope.instance_path"))
    if cap in WRITE_CAPS or tool in WRITE:
        if any(under(p, inst) for p in paths): block(tr("scope.instance_write"))
        if any(any(under(p, w) for w in workflow_roots(cfg, inst)) for p in paths): block(tr("scope.workflow_write"))


# NUL 和控制字符先拒：钩子里的 shell 词法用 NUL 当内部哨兵，别的控制字符也不能保证拆开后和执行器看到的是同一条命令。
if tool == "Bash" and shell_has_bad_control((data.get("tool_input") or {}).get("command", "")):
    block(tr("scope.shell_control_chars"))

upgrade_command_shape = tasks_upgrade_command(judge.get("command", "")) if tool == "Bash" else ""
if upgrade_command_shape:
    block(tr("upgrade.cli_sandbox" if upgrade_command_shape == "direct" else "upgrade.cli_shape_unknown"))

# 实例策略和 deny_extra 是实例级硬边界：不依赖成员有没有范围，也不等默认范围放行。
instance_policy()
if cap and extra_denied(cap, judge, cwd, cfg, failclosed=bool(harness), strict_shell=bool(harness)): block(tr("scope.deny_extra"))

# 锁住的目录不能从上级目录露出来（P1b MR5 跟进项，只管非 Claude）：搜索、列目录的根盖住了被 deny_extra 锁住的目录时，能带排除就带上，带不了就拒。
# 没有范围的非成员任务也照判：deny_extra 是实例级的硬边界。Claude 在钩子层保持主干行为。
if harness and cap in SEARCH_CAPS:
    locked, wild = search_hits_locked(cap, ti, cwd, cfg)
    if locked or wild:
        upd = search_exclusion(harness, native_tool, ti, locked) if locked else None
        if upd is None:   # 带不了排除，或者规则带通配定不出锁的是哪个目录（失败关闭）：拒，并说清是哪些目录、哪条规则
            block(tr("scope.search_locked", dirs="、".join(locked) or "、".join(str(x) for x in cfg.get("deny_extra") or [])))
        UPDATED.append({"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": upd,
                        "permissionDecisionReason": tr("scope.search_excluded", dirs="、".join(locked))})

if not sched and not path:
    ok()
if not sched and is_box_spec(sc):
    ok()

if is_internal(cap):
    if not internal_shape_ok(): block(tr("scope.command_status_shape"))
    ok()

# 服务通道命令在实例策略之后、能力白名单之前放行；形状差一点都不算。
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


# 非 Claude 的四家：角色禁用的能力盖住这次调用，排在放行服务通道命令之前（#199）。角色禁用 shell 时五家一律连通道命令也拦：
# Claude Code 的原生 --disallowedTools 带着 Bash，整个工具发不出去；agy、Devin、Pi 的适配器进护栏之前就按角色拒；ZCode 在这里判。
# 内置角色都不禁 shell。表：ZCode 在 YB_ROLE_DENY，别家在各自的 YB_<家>_DENY；工具名、能力名、组名都认。
deny_src = os.environ.get("YB_ROLE_DENY") or os.environ.get(("YB_" + harness.upper() + "_DENY") if harness else "YB_ROLE_DENY") or ""
if harness and pc and cap and cap in pc._deny_capabilities(deny_src): block(tr("scope.role_deny", cap=cap))

if tool == "Bash" and control_cmd((data.get("tool_input") or {}).get("command", ""), data.get("cwd")):
    ok(SERVICE_MARK if needs_shell_box() else "")

if pc and cap == pc.SCOPE_EXPAND:
    if not request_scope_ok(sc, cwd, cfg): block(tr("scope.request_outside"))
    ok()

# Claude 的默认成员保持升级前行为：默认范围不做成员级工具白名单和读边界。
if not sched and is_default_scope(sc) and not harness:
    ok()

if not sched and is_default_scope(sc):
    if not default_native_allowed(sc): block(tr("scope.unmapped_default", harness=harness, tool=native_tool))
    ok()

if harness and cap:
    state = pc.mapping_state(harness, cap) if cap in pc.CAPS_V1 else "none"
    if state != "tools": block(tr("scope.not_wired", harness=harness, tool=native_tool))

if not cap:
    block(tr("scope.unknown_tool", tool=native_tool))

if review_scope(sc) and cap not in ("fs.read.file", "fs.search.content", "fs.search.path", "fs.search.list"):
    block(tr("scope.review_deny", cap=cap))

caps = set(scope_caps(sc))
if cap == "mcp.use":
    if "mcp.use" not in caps: block(tr("scope.mcp_deny"))
    ok()   # 具体服务器仍由 mcp_guard 按范围名单判定

if cap not in caps:
    who = T('定时任务 {0}', sc['schedule']) if sc.get("schedule") else T('成员 {0}', sc.get('member_name') or sc['member']) if sc.get("member") else T('这个任务')
    block(T('{0} 的权限范围里没有 {1}（范围-工具：{2}）。要加，请创建者改范围。交回、进展这类跟服务说话的命令照常能跑：python3 实例的 tasks.py handback …，几条这类命令可以连着写，但不能夹别的命令。', who, tool, ' '.join(sorted(caps)) or T('空')))

# 带限定的 shell（Bash(git:*)）：范围-工具里只有带限定的 shell、没有整个 Bash 时，整条命令的每一段都得落在限定里。
# claude 原生认这条规则；agy、ZCode、Devin、Pi 自己不认——五家在实例护栏这一层同一个判法，都是按命令前缀拦（各家的钩子入口都先过这里），
# 拦截原话点明是哪条限定、哪一段越界。以前这里只判“有没有 shell 能力”，限定被当成整个 Bash 放行。
if cap == "shell.exec" and (miss := shell_qualifier_miss(sc, str(judge.get("command") or ""), raw=str(ti.get("command") or ""))):
    _state = pc.shell_scope_rules(sc.get("tools")) if pc else {"qualified": []}
    _who = T('定时任务 {0}', sc['schedule']) if sc.get("schedule") else T('成员 {0}', sc.get('member_name') or sc['member']) if sc.get("member") else T('这个任务')
    block(tr("scope.shell_qualifier", who=_who, rules=" ".join("Bash(" + x + ")" for x in _state["qualified"]), head=miss))

# 写边界（#199）：带范围的权限给了写，也只许写工作目录和项目仓库。以前这一层只判能力，项目外的路径（~/.bashrc 这类）钩子放行、靠沙箱兜底，
# agy、Devin 不进沙箱就真写成了。现在五家在钩子层同拦；有沙箱的照旧进沙箱，两层都在。
if paths and (sc.get("enforce_read") or sc.get("profile") == "scoped") and cap in WRITE_CAPS:
    for p in paths:
        if not write_boundary_ok(p, sc, cwd): block(tr("scope.write_boundary", path="".join(c if c.isprintable() else "?" for c in p)[:200]))

if paths and (sc.get("enforce_read") or sc.get("profile") == "scoped") and cap in ("fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list"):
    for p in paths:
        if not read_boundary_ok(p, sc, cwd, cfg): block(tr("scope.read_boundary"))

ok()
