#!/usr/bin/env python3
"""PreToolUse 钩子：按发消息的人限制企业微信 CLI。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_OWNER（1 = 主人本人发的）
Output: 违规时 exit 2，stderr 写原因（Claude 能看到）；否则 exit 0
Pos:    机器人实例的硬限制，由 claude-settings.json 引用。不论是否启用企微渠道都挂上：本机装了企业微信 CLI 并授权过，飞书里的会话也能调用它
规则:
  企业微信 CLI 用的是“机器人代主人”的授权，能读主人的邮件、文档、日程、微盘。
  - 所有人：不能动授权（auth），不能以主人名义发 IM（message send）或发、回、转邮件（mail send/reply/forward）。
  - 主人本人发的：其余命令可用。
  - 其他人发的：只能用机器人发消息（message aibot）和查通讯录（contact）；读企微聊天记录（chat）按身份策略
    identity.others = "bot_read_im"（默认）放行，其余一律不行。
  - 跨 IM 读取（config.json 的 cross_im_read，默认关）：关闭时，飞书来的会话不能读企微聊天记录（chat）。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, shlex, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

def _shell_name_set():
    """可递归解包的 shell 名称唯一清单（wfpath.SHELL_NAMES）；单文件沙箱取不到时用同一份兜底。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return getattr(w, "SHELL_NAMES", None) or frozenset(("sh", "bash", "dash", "ash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish", "rbash"))
SHELL_NAMES = _shell_name_set()

def _config_read_failed(e):
    """config.json 读不了/坏了的统一说法（走实例 wfpath.config_read_line 的双语词表；wfpath 读不到时用固定英文）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is not None: return w.config_read_line(e)
    return "config.json unreadable: %s" % e

data = json.load(sys.stdin)
raw_cmd = str((data.get("tool_input") or {}).get("command", "") or "")
cmd = re.sub(r"\\\r?\n", "", _hook_failclosed.heredoc_free(raw_cmd))   # 行末 heredoc 的正文不当命令判；续行折叠后露出拆开的工具名（如 wecom-\<换行>cli）
_cp = os.environ.get("FCB_CONFIG")
if _cp:
    try:
        with open(_cp, encoding="utf-8") as f: cfg = json.load(f)
        if not isinstance(cfg, dict): raise ValueError(T('最外层不是对象'))
    except Exception as e:
        sys.stderr.write(T('机器人规则：') + _config_read_failed(e) + "\n"); sys.exit(2)
else:
    cfg = {}
WECOM_CALL = r"wecom-cli|@wecom/cli|cli-(linux|darwin|win32)-(x64|arm64)|\.config/wecom"   # 只认 wecom-cli 的各种调用写法，代码里出现 wecom 字样不算
_WECOM_ROOT = re.compile(r"wecom", re.I)
owner = os.environ.get("FCB_OWNER") == "1"
cross_ok = cfg.get("cross_im_read", False) or os.environ.get("FCB_CHANNEL") == "wecom"
others_read = cfg.get("identity", {}).get("others", "bot_read_im") == "bot_read_im"

def block(msg):
    sys.stderr.write(T('机器人规则：') + msg + "\n"); sys.exit(2)

def _shell_probe_text(text):
    """早退门的 shell 粗归一化：去掉引号和反斜杠转义（保留被转义的字符），只用来决定要不要完整扫；宁可多扫不早退。"""
    out, i, s = [], 0, str(text or "")
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            if s[i + 1] == "\n": i += 2; continue
            out.append(s[i + 1]); i += 2; continue
        if c in ("'", '"'): i += 1; continue
        out.append(c); i += 1
    return "".join(out)

_w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
_inline = getattr(_w, "inline_code_execution", None) if _w is not None else None
if _inline is not None and (re.search(WECOM_CALL, raw_cmd, re.I) or re.search(WECOM_CALL, cmd, re.I)) and _inline(raw_cmd):
    block(T('护栏拦下。'))
probe = _shell_probe_text(cmd)
if not (re.search(WECOM_CALL, cmd, re.I) or re.search(WECOM_CALL, probe, re.I)
        or ((_WECOM_ROOT.search(cmd) or _WECOM_ROOT.search(probe))
            and ("$" in cmd or "`" in cmd or "xargs" in probe))):
    sys.exit(0)
if (_w is None or _w.indirect_shell(cmd, re.compile(WECOM_CALL, re.I))
        or _w.indirect_shell(cmd, _WECOM_ROOT, mode="head")
        or _w.indirect_shell(cmd, _WECOM_ROOT, mode="proc")):
    block(T('护栏拦下。'))

def _shell_commands(text):
    """把 Bash 命令按引号外分隔符切成各段（词引号已去掉），带上前置分隔符和 <<< 的 here-string 脚本词；引号不闭合抛 ValueError（失败关闭）。"""
    s = str(text or "").replace("\r\n", "\n")
    buf, quote, esc = [], "", False
    for ch in s:
        if esc: buf.append(ch); esc = False; continue
        if ch == "\\" and quote != "'": buf.append(ch); esc = True; continue
        if quote:
            buf.append(ch)
            if ch == quote: quote = ""
            continue
        if ch in ("'", '"'): quote = ch; buf.append(ch); continue
        if ch == "\n": buf.append(" ; "); continue
        buf.append(ch)
    if quote: raise ValueError("unclosed quote")
    lex = shlex.shlex("".join(buf), posix=True, punctuation_chars=";&|<>()")
    lex.whitespace_split = True; lex.commenters = ""
    toks = list(lex)
    entries, cur, here, pending, i = [], [], [], "", 0
    while i < len(toks):
        t = toks[i]
        if t and set(t) <= set(";&|<>()"):
            if t in (";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}"):
                if cur or here: entries.append((pending, cur, here))
                cur, here = [], []
                pending = t; i += 1; continue
            i += 1
            target = None
            if i < len(toks) and toks[i] and not set(toks[i]) <= set(";&|<>()"):
                target = toks[i]; i += 1
            if t == "<<<" and target is not None: here.append(target)
            continue
        cur.append(t); i += 1
    if cur or here: entries.append((pending, cur, here))
    return entries

def _producer_text(words):
    """管道前面 echo/printf 打出来的文字；别的命令的输出算不出来，返回空串。"""
    w = [str(x or "") for x in (words or [])]
    k = 0
    while k < len(w) and _ASSIGN.match(w[k]): k += 1
    w = w[k:]
    if not w: return ""
    base, args = os.path.basename(w[0]), w[1:]
    if base == "echo":
        while args and re.fullmatch(r"-[neE]+", args[0]): args = args[1:]
        return " ".join(args)
    if base == "printf":
        if args and args[0] == "--": args = args[1:]
        return " ".join(args).replace("\\n", "\n")
    return ""

def _is_dynamic(a):
    s = str(a or "")
    return "__YBCMDSUB__" in s or "$" in s or "`" in s

def _unwrap_words(words):
    w = list(words)
    for _ in range(8):
        while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]): w.pop(0)
        if not w: break
        base = os.path.basename(w[0])
        if base in ("time", "command", "exec", "nohup", "setsid"):
            w = w[1:]; continue
        if base == "env":
            rest = w[1:]
            while rest:
                if rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") and rest: rest.pop(0)
                elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", rest[0]): rest.pop(0)
                else: break
            w = rest; continue
        if base == "timeout":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-k", "-s", "--kill-after", "--signal") and rest: rest.pop(0)
            if rest: rest.pop(0)
            w = rest; continue
        if base == "nice":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-n", "--adjustment") and rest: rest.pop(0)
            w = rest; continue
        break
    return w

_SERVICES = ("auth", "mail", "message", "contact", "chat", "doc", "document", "schedule", "calendar", "meeting",
             "drive", "approval", "todo", "help")
_VALUE_OPTS = frozenset(("-c", "--json", "--config", "--profile", "--chat-id", "--user-id", "--file", "--to", "--subject",
                         "--body", "--content", "--format", "--output", "--token", "--timeout", "--limit", "--offset",
                         "--cursor", "--folder", "--attachment", "--cc", "--bcc", "--reply-to", "--msgtype", "--agentid",
                         "--media", "--image", "--link", "--markdown", "--template", "--department-id", "--name",
                         "--email", "--mobile", "--start", "--end", "--title", "--description"))

_BOOL_OPTS = frozenset(("-h", "--help", "--version", "-v", "--verbose", "--debug", "--quiet", "--no-color", "-y", "--yes"))

def _next_is_value(args, i):
    """当前 token 是未知选项时：下一个不是选项、也不是服务/子命令动作或动态展开，就当作它的值跳过。"""
    if i + 1 >= len(args): return False
    nxt = str(args[i + 1] or "")
    if not nxt or nxt.startswith("-") or _is_dynamic(nxt): return False
    low = nxt.lower()
    return low not in _SERVICES and low not in ("send", "reply", "forward", "list", "view", "show", "get", "search", "create", "delete")

def _parse_wecom(args):
    """从企业微信 CLI 后面的词（引号已去掉）解析 (服务, 子命令)；跳过 flags 和它们带的值。
    服务/子命令位置有命令替换、变量展开等动态写法时抛 ValueError（调用方失败关闭，绝不当空服务放行）。"""
    i, svc_i, svc = 0, None, ""
    while i < len(args):
        a = str(args[i] or "")
        if a.startswith("-"):
            if a in _VALUE_OPTS: i += 2; continue
            if "=" in a or a in _BOOL_OPTS: i += 1; continue
            i += 2 if _next_is_value(args, i) else 1; continue
        if _is_dynamic(a): raise ValueError("dynamic service")
        if a.lower() in _SERVICES:
            svc_i, svc = i, a.lower(); break
        i += 1
    if svc_i is None: return "", ""
    rest = args[svc_i + 1:]
    j, sub = 0, ""
    while j < len(rest):
        a = str(rest[j] or "")
        if a.startswith("-"):
            if a in _VALUE_OPTS: j += 2; continue
            if "=" in a or a in _BOOL_OPTS: j += 1; continue
            j += 2 if _next_is_value(rest, j) else 1; continue
        if _is_dynamic(a): raise ValueError("dynamic subcommand")
        sub = a.lower(); break
    return svc, sub

def _wecom_positionals(args):
    """跳过 flags 和它们的值后的位置参数（服务/子命令候选）。"""
    out, i = [], 0
    while i < len(args):
        a = str(args[i] or "")
        if a.startswith("-"):
            if a in _VALUE_OPTS: i += 2; continue
            if "=" in a or a in _BOOL_OPTS: i += 1; continue
            i += 2 if _next_is_value(args, i) else 1; continue
        out.append(a); i += 1
    return out

if ".config/wecom" in cmd:
    block(T('企业微信凭证目录不能碰。'))

def _fail_closed():
    block(T('护栏拦下。'))

def _read_paren(s, start):
    """从 $( 之后的 start 起读到配对的 )；返回 (内部文字, 结束下标) 或 (None, start)。"""
    depth, q, i, n = 1, "", start, len(s)
    while i < n:
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n: i += 2; continue
            if c == q: q = ""
            i += 1; continue
        if c == "\\" and i + 1 < n: i += 2; continue
        if c in "'\"": q = c; i += 1; continue
        if c == "(": depth += 1; i += 1; continue
        if c == ")":
            depth -= 1
            if not depth: return s[start:i], i + 1
            i += 1; continue
        i += 1
    return None, start

def _read_tick(s, start):
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n: i += 2; continue
        if c == "`": return s[start:i], i + 1
        i += 1
    return None, start

def _extract_subs(text):
    """抽出引号外的 $(...) 和反引号（单引号里的不算），外层换成普通占位词；切不开抛 ValueError。"""
    s, out, subs, q, i = str(text or ""), [], [], "", 0
    while i < len(s):
        c = s[i]
        if q == "'":
            out.append(c)
            if c == "'": q = ""
            i += 1; continue
        if q == '"':
            if c == "\\" and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
            if c == '"': q = ""; out.append(c); i += 1; continue
            if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
                inner, j = _read_paren(s, i + 2)
                if inner is None: raise ValueError("unclosed command substitution")
                subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
            if c == "`":
                inner, j = _read_tick(s, i + 1)
                if inner is None: raise ValueError("unclosed backtick")
                subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
            out.append(c); i += 1; continue
        if c == "\\" and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
        if c in ("'", '"'): q = c; out.append(c); i += 1; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            inner, j = _read_paren(s, i + 2)
            if inner is None: raise ValueError("unclosed command substitution")
            subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
        if c == "`":
            inner, j = _read_tick(s, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
        out.append(c); i += 1
    return "".join(out), subs

_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

def _shell_c_script(words):
    """shell -c 后面的脚本文本；不是 shell 或不是 -c 返回 None。"""
    if not words or os.path.basename(str(words[0] or "")) not in SHELL_NAMES:
        return None
    i = 1
    while i < len(words):
        x = str(words[i] or "")
        if x == "--": return str(words[i + 1]) if i + 1 < len(words) else None
        if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if x.startswith("-") and not x.startswith("--") and "c" in x[1:]:
            k = i + 1 + (1 if i + 1 < len(words) and words[i + 1] == "--" else 0)
            return str(words[k]) if k < len(words) else None
        if x.startswith("-") or x.startswith("+"): i += 1; continue
        return None
    return None

def _strip_wrappers(words):
    """剥掉 sudo/env/xargs/stdbuf/busybox/timeout/nice/time/command/exec/nohup/setsid 这层包装，返回剩余命令词。"""
    w = list(words)
    for _ in range(16):
        while w and _ASSIGN.match(str(w[0] or "")): w.pop(0)
        if not w: return w
        base = os.path.basename(str(w[0]))
        if base == "sudo":
            rest = w[1:]
            takes = ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-r", "--role",
                     "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot")
            while rest and str(rest[0]).startswith("-") and rest[0] != "--":
                opt = str(rest.pop(0))
                if opt in takes and rest: rest.pop(0)
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "env":
            rest = w[1:]
            split = None
            while rest:
                a = str(rest[0] or "")
                if a == "--": rest = rest[1:]; break
                if a in ("-S", "--split-string"):
                    split = str(rest[1]) if len(rest) > 1 else ""
                    rest = []; break
                if a.startswith("--split-string="):
                    split = a.split("=", 1)[1]; rest = rest[1:]; break
                if a.startswith("-S") and len(a) > 2:
                    split = a[2:]; rest = rest[1:]; break
                if a.startswith("-"):
                    opt = str(rest.pop(0))
                    if opt in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0") and rest: rest.pop(0)
                elif _ASSIGN.match(a): rest.pop(0)
                else: break
            if split is not None: return ["__YB_EVAL__", split]
            w = rest; continue
        if base == "stdbuf":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt == "--": break
                if opt in ("-i", "-o", "-e", "--input", "--output", "--error") and rest: rest.pop(0)
            w = rest; continue
        if base == "busybox":
            w = w[1:]; continue
        if base == "xargs":
            rest = w[1:]
            takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter", "--eof", "--replace",
                     "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt == "--": break
                if opt in takes and rest: rest.pop(0)
            w = rest; continue
        if base in ("time",):
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"): rest = rest[1:]
            w = rest; continue
        if base in ("command", "exec", "nohup", "setsid"):
            rest = w[1:]
            if base == "exec":
                while rest and str(rest[0]).startswith("-"):
                    opt = str(rest.pop(0))
                    if opt == "-a" and rest: rest.pop(0)
            else:
                while rest and str(rest[0]).startswith("-") and rest[0] != "--": rest = rest[1:]
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "timeout":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-k", "-s", "--kill-after", "--signal") and rest: rest.pop(0)
            if rest: rest.pop(0)
            w = rest; continue
        if base == "nice":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-n", "--adjustment") and rest: rest.pop(0)
            w = rest; continue
        break
    return w

def _nonowner_block():
    block(T('这条消息不是主人本人发的，企业微信这边只能用机器人发消息（wecom-cli message aibot）和查通讯录（wecom-cli contact）。主人的邮件、文档、日程、微盘不能读，请对方找主人。'))

def _analyze_words(seg, depth):
    w = _strip_wrappers(seg)
    if not w: return False
    if w[0] == "__YB_EVAL__":
        return _analyze_text(w[1] if len(w) > 1 else "", depth + 1, strict=True)
    base = os.path.basename(str(w[0]))
    if re.search(WECOM_CALL, base, re.I):
        args = [str(x) for x in w[1:]]
        try:
            svc, sub = _parse_wecom(args)
        except ValueError:
            _fail_closed()
        if svc == "auth":
            block(T('不能改企业微信授权。'))
        if svc == "mail" and sub in ("send", "reply", "forward"):
            block(T('不能以主人的名义发、回、转邮件。草拟好内容交给主人自己发。'))
        if svc == "message" and sub == "send":
            block(T('不能以主人的名义在企业微信发消息。要发用 wecom-cli message aibot send（以机器人身份），或者请主人自己发。'))
        if svc == "chat" and not cross_ok:
            block(T('跨 IM 读取已关闭：飞书里的会话不能读企业微信聊天记录。'))
        if not owner:
            pos = _wecom_positionals(args)
            static_help = svc == "help" or (svc == "" and not pos and not any(_is_dynamic(x) for x in args))
            if not (svc == "contact" or (svc == "message" and sub == "aibot") or (svc == "chat" and others_read) or static_help):
                _nonowner_block()
        return True
    if not owner and any("/" in str(x) and re.search(r"@wecom/cli|cli-(?:linux|darwin|win32)-(?:x64|arm64)", str(x), re.I) for x in w):
        _nonowner_block()
    return False

def _analyze_text(text, depth=0, strict=False):
    if depth > 8:
        if re.search(WECOM_CALL, str(text or ""), re.I): _fail_closed()
        return False
    try:
        masked, subs = _extract_subs(text)
    except ValueError:
        if not re.search(WECOM_CALL, str(text or ""), re.I): raise
        _fail_closed(); return True
    found = False
    for inner in subs:
        if re.search(WECOM_CALL, inner, re.I):
            if not _analyze_text(inner, depth + 1, strict=True): _fail_closed()
            found = True
    try:
        entries = _shell_commands(masked)
    except ValueError:
        if re.search(WECOM_CALL, str(text or ""), re.I): _fail_closed()
        return found
    prev_words = []
    for sep_before, seg, heres in entries:
        cur_prev, prev_words = prev_words, [str(x) for x in seg]
        w = [str(x) for x in seg]
        a = _strip_wrappers(w)
        base = os.path.basename(str(a[0])) if a else ""
        if base in SHELL_NAMES:
            script = _shell_c_script(a)
            if script is not None:
                if re.search(WECOM_CALL, script, re.I):
                    _analyze_text(script, depth + 1, strict=False)
                    found = True
                continue
            scripts = list(heres)
            if sep_before == "|" and cur_prev:
                text_in = _producer_text(cur_prev)
                if text_in: scripts.append(text_in)
            if scripts:
                for sc in scripts:
                    if re.search(WECOM_CALL, sc, re.I):
                        _analyze_text(sc, depth + 1, strict=False)
                        found = True
                continue
            continue
        if base == "eval":
            script = " ".join(str(x) for x in a[1:])
            if script and re.search(WECOM_CALL, script, re.I):
                _analyze_text(script, depth + 1, strict=False)
                found = True
            continue
        if a[:1] == ["__YB_EVAL__"]:
            script = a[1] if len(a) > 1 else ""
            if re.search(WECOM_CALL, script, re.I):
                _analyze_text(script, depth + 1, strict=False)
                found = True
            continue
        if not re.search(WECOM_CALL, base, re.I):
            script = _shell_c_script(a)
            if script is not None and re.search(WECOM_CALL, script, re.I):
                if not _analyze_text(script, depth + 1, strict=True): _fail_closed()
                else: found = True
                continue
        if _analyze_words(seg, depth): found = True
    if (not found and re.search(WECOM_CALL, str(text or ""), re.I)
            and (strict or re.search(r"(?i)(?:\beval\b|\b(?:" + "|".join(sorted(SHELL_NAMES)) + r")\b[^\n;|&]*\s-c\b|\$\(|`)" , str(text or "")))):
        _fail_closed()
    return found
_analyze_text(cmd, 0, False)
sys.exit(0)
