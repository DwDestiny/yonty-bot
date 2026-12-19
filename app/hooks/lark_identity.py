#!/usr/bin/env python3
"""PreToolUse 钩子：按发消息的人限制 lark-cli 的身份。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_OWNER（1 = 主人本人发的）、FCB_CONFIG
Output: 违规时 exit 2，stderr 写原因（Claude 能看到）；否则 exit 0
Pos:    飞书机器人实例的硬限制，由 claude-settings.json 引用
策略（config.json 的 identity）:
  owner:  "user_no_speak"（默认）可用主人的用户身份办事，但不能以主人名义发、改、撤消息
          "user"          完全可用主人的用户身份
          "bot"           只能用机器人身份
  others: "bot_read_im"（默认）读聊天记录可用主人身份，其余只能用机器人身份
          "bot"           只能用机器人身份
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import base64, json, os, re, shlex, sys
import hook_failclosed as _hook_failclosed
_hook_failclosed.install()

def _config_read_failed(e):
    """config.json 读不了/坏了的统一说法（走实例 wfpath.config_read_line 的双语词表；wfpath 读不到时用固定英文）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is not None: return w.config_read_line(e)
    return "config.json unreadable: %s" % e

def _shell_name_set():
    """可递归解包的 shell 名称唯一清单（wfpath.SHELL_NAMES）；单文件沙箱取不到时用同一份兜底。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return getattr(w, "SHELL_NAMES", None) or frozenset(("sh", "bash", "dash", "ash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish", "rbash"))
SHELL_NAMES = _shell_name_set()

def _inline_code_interpreter(raw):
    """命令里有没有真正执行内联代码的解释器（wfpath.inline_code_execution，唯一判法）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    fn = getattr(w, "inline_code_execution", None) if w is not None else None
    return bool(fn and fn(raw))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import i18n

def _probe_shell_text(text):
    """提前退出用的粗还原：引号拼接、反斜杠续行（含 CRLF）和 ANSI-C 字符转义先化开；化出来像 lark-cli 才走完整 shell 扫描。"""
    text = re.sub(r"\\\r?\n", "", str(text or ""))
    text = re.sub(r"\$(?=')", "", text).replace("'", "").replace('"', "")
    simple = {"t": "\t", "n": "\n", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "e": "\x1b", "E": "\x1b"}
    text = re.sub(r"\\([tnrabfvEe])", lambda m: simple[m.group(1)], text)
    text = re.sub(r"\\x([0-9a-fA-F]{1,2})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\U([0-9a-fA-F]{8})", lambda m: chr(int(m.group(1), 16)) if int(m.group(1), 16) <= 0x10ffff else m.group(0), text)
    text = re.sub(r"\\([0-7]{1,3})", lambda m: chr(int(m.group(1), 8)), text)
    return text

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

def _base64_mentions_lark(text):
    """命令里藏着的 base64 字面量解出来含 lark-cli 时也算提到，免得用编码绕过管道收口。
    先按 base64 字符集和长度筛掉不可能是合法编码的片段，再解码，不靠吞异常跳过。"""
    for m in re.finditer(r"[A-Za-z0-9+/]{8,}={0,2}", str(text or "")):
        core = m.group(0).rstrip("=")
        if len(core) % 4 == 1: continue   # 不是任何合法 base64 编码的长度
        decoded = base64.b64decode(core + "=" * (-len(core) % 4), validate=True).decode("utf-8", "ignore")
        if "lark-cli" in decoded.lower(): return True
    return False

def _lark_mentioned(text):
    """整段文字算不算提到 lark-cli：粗还原后含 lark-cli，或藏着解出 lark-cli 的 base64 字面量。"""
    return "lark-cli" in _probe_shell_text(text).lower() or _base64_mentions_lark(text)


data = json.load(sys.stdin)
raw_cmd = (data.get("tool_input") or {}).get("command", "")
cmd = re.sub(r"\\\r?\n", "", _hook_failclosed.heredoc_free(raw_cmd))   # 行末 heredoc 的正文不当命令判；续行折叠后露出拆开的工具名
_cp = os.environ.get("FCB_CONFIG")
if _cp:
    try:
        with open(_cp, encoding="utf-8") as f: cfg = json.load(f)
        if not isinstance(cfg, dict): raise ValueError(T('最外层不是对象'))
    except Exception as e:
        sys.stderr.write(T('机器人规则：') + _config_read_failed(e) + "\n"); sys.exit(2)
else:
    cfg = {}
probe = _probe_shell_text(cmd)
norm = _shell_probe_text(cmd)
inline_raw = "lark-cli" in _probe_shell_text(raw_cmd) and _inline_code_interpreter(raw_cmd)
if ("lark-cli" not in probe.lower() and "lark-cli" not in norm.lower()
        and not _base64_mentions_lark(cmd)
        and not (("lark" in probe.lower() or "lark" in norm.lower())
                 and ("$" in cmd or "`" in cmd or "xargs" in norm))
        and not inline_raw):
    sys.exit(0)   # 原文里不一定有连着的 lark-cli：先化开引号拼接、反斜杠拆写、续行、ANSI-C 转义和 base64 字面量再决定要不要完整扫；动态拼出的目标也放进来判
pol = cfg.get("identity", {})
# 跨 IM 读取（config.json 的 cross_im_read）：关闭时，企微来的会话不能用主人身份读飞书聊天记录
cross_ok = cfg.get("cross_im_read", False) or os.environ.get("FCB_CHANNEL", "feishu") == "feishu"
owner = os.environ.get("FCB_OWNER") == "1"
mode = pol.get("owner", "user_no_speak") if owner else pol.get("others", "bot_read_im")

IM_SPEAK = re.compile(r"\bim\s+(\+messages-(send|reply|edit|forward)|messages\s+(delete|patch|forward|merge_forward|urgent_\w+))\b"
                      r"|\bapi\s+(POST|PUT|PATCH|DELETE)\s+/open-apis/im/v1/messages", re.I)
IM_READ = re.compile(r"\bim\s+\+(chat-messages-list|threads-messages-list|messages-mget|messages-search|chat-list"
                     r"|chat-search|chat-members-list|messages-resources-download)\b")

def is_help(seg):
    """只有 --help / -h 是最后一个参数、而且不是前一个选项的值时才算看帮助；写在 --text 之类的值里不算。"""
    try: tok = shlex.split(seg)
    except ValueError: return False
    return len(tok) >= 2 and tok[-1] in ("--help", "-h") and not tok[-2].startswith("-")

def block(msg):
    sys.stderr.write(T('机器人规则：') + msg + "\n"); sys.exit(2)

def no_event_consume():
    """同一个应用同时只能有一个长连接收事件：成员或任务自己 consume 会随机抢走 bot 网关/接收进程的事件。"""
    return i18n.tr(cfg.get("language", "zh"), "hook.no_event_consume")

_ARITH_MARK = "\x00"   # shell 词里本来不能有 NUL；用它记住哪段 $((…)) 是真会展开的，单引号字面量不算

def _ansi_c_escape(text, pos):
    """ANSI-C 引号里一个反斜杠转义；返回还原后的字符和下一个位置。没写全的序列保留反斜杠，不误当别的字符。"""
    c = text[pos]
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
    if c in simple: return simple[c], pos + 1
    if c == "x":
        j = pos + 1
        while j < len(text) and j < pos + 3 and text[j] in "0123456789abcdefABCDEF": j += 1
        if j > pos + 1: return chr(int(text[pos + 1:j], 16)), j
        return "\\x", pos + 1
    if c in "01234567":
        j = pos
        while j < len(text) and j < pos + 3 and text[j] in "01234567": j += 1
        return chr(int(text[pos:j], 8)), j
    if c in ("u", "U"):
        width = 4 if c == "u" else 8
        digits = text[pos + 1:pos + 1 + width]
        if len(digits) == width and all(x in "0123456789abcdefABCDEF" for x in digits):
            num = int(digits, 16)
            if num <= 0x10ffff and not 0xd800 <= num <= 0xdfff: return chr(num), pos + 1 + width
        return "\\" + c, pos + 1
    if c == "c" and pos + 1 < len(text):
        x = ord(text[pos + 1].upper())
        return (chr(127) if text[pos + 1] == "?" else chr(x & 31)), pos + 2
    return "\\" + c, pos + 1

def _lex_shell(text):
    """shell 文本切成词和运算符：引号里的 |、;、空白不当分隔符；反斜杠换行先接起来。只取词形，不求值。"""
    toks, buf, quote, started, i = [], [], "", False, 0

    def arith_end(pos):
        depth, j = 2, pos + 3
        while j < len(text) and depth:
            if text[j] == "(": depth += 1
            elif text[j] == ")": depth -= 1
            j += 1
        if depth: raise ValueError("unclosed arithmetic expansion")
        return j

    def flush():
        nonlocal buf, started
        if started or buf:
            toks.append(("w", "".join(buf)))
        buf, started = [], False

    while i < len(text):
        c = text[i]
        if quote == "ansi":
            if c == "'": quote = ""; i += 1; continue
            if c == "\\" and i + 1 < len(text):
                esc, i = _ansi_c_escape(text, i + 1)
                buf.append(esc); continue
            buf.append(c); i += 1; continue
        if quote == "'":
            if c == "'": quote = ""
            else: buf.append(c)
            i += 1; continue
        if quote == '"':
            if c == '"': quote = ""; i += 1; continue
            if c == "\\" and i + 1 < len(text) and text[i + 1] in '\\"$`\n':
                if text[i + 1] != "\n": buf.append(text[i + 1])
                i += 2; continue
            if c == "$" and text.startswith("((", i + 1):
                j = arith_end(i)
                buf.append(_ARITH_MARK + text[i:j] + _ARITH_MARK); i = j; continue   # 双引号里的算术展开仍会求值；标出来和单引号字面量分开
            buf.append(c); i += 1; continue
        if c == "\\":
            if i + 1 >= len(text): raise ValueError("dangling backslash")
            if text[i + 1] == "\n": i += 2; continue   # 续行：两个字符合起来，不产生空白
            buf.append(text[i + 1]); started = True; i += 2; continue
        if c == "$" and i + 1 < len(text) and text[i + 1] == "'":
            quote, started = "ansi", True; i += 2; continue   # ANSI-C 引号求值后没有前导 $；\t、\x.. 这类转义也还原后再比词形
        if c == "$" and text.startswith("((", i + 1):
            j = arith_end(i)
            buf.append(_ARITH_MARK + text[i:j] + _ARITH_MARK); started = True; i = j; continue   # $(( 1 << 2 )) 里的 << 是左移，不是 heredoc
        if c in ("'", '"'):
            quote, started = c, True; i += 1; continue
        if c in " \t\r": flush(); i += 1; continue
        if c == "\n": flush(); toks.append(("o", "\n")); i += 1; continue
        if c == "#" and not started:
            j = text.find("\n", i + 1)
            i = len(text) if j < 0 else j
            continue
        if text.startswith("<<<", i):
            flush(); toks.append(("o", "<<<")); i += 3; continue
        two = text[i:i + 2]
        if two in ("&&", "||", "|&"):
            flush(); toks.append(("o", two)); i += 2; continue
        if two == "<<":
            flush(); i += 2
            if i < len(text) and text[i] == "-": toks.append(("o", "<<-")); i += 1
            else: toks.append(("o", "<<"))
            continue
        if c in ";&|(){}": flush(); toks.append(("o", c)); i += 1; continue
        if c in "<>": flush(); toks.append(("o", c)); i += 1; continue
        buf.append(c); started = True; i += 1
    if quote: raise ValueError("unclosed quote")
    flush()
    return toks


def _strip_heredocs(toks):
    """heredoc 的正文不是命令：按 <<EOF / <<-EOF / <<'EOF' 记下结束词，正文整段从命令扫描里拿掉。
    例外：正文直接喂给 bash/sh/eval/source 时，它本身就是 shell 代码，不能拿掉。"""
    out, pending, active, at_line_start, i = [], [], None, True, 0

    def current_command_words():
        words = []
        for kind, text in reversed(out[:-1]):
            if kind == "o" and text in (";", "\n", "&", "|", "&&", "||", "|&", "(", ")", "{", "}"): break
            if kind == "w": words.append(text)
        return list(reversed(words))

    while i < len(toks):
        kind, text = toks[i]
        if active is not None:
            if kind == "w" and at_line_start and text == active and (i + 1 == len(toks) or toks[i + 1] == ("o", "\n")):
                active = pending.pop(0) if pending else None
                at_line_start = False
            else:
                at_line_start = kind == "o" and text == "\n"
            i += 1; continue
        out.append((kind, text))
        if kind == "o" and text in ("<<", "<<-") and i + 1 < len(toks) and toks[i + 1][0] == "w":
            words = current_command_words()
            shell_target = any(os.path.basename(w) in SHELL_NAMES or w in ("eval", "source") for w in words)
            if not shell_target: pending.append(toks[i + 1][1])
        if kind == "o" and text == "\n" and pending:
            active = pending.pop(0)
            at_line_start = True
        i += 1
    return out


def _shell_segments(toks):
    """按引号外真正的命令分隔符分段；返回每段的词。括号只是分组，本身不当命令内容。"""
    out, cur = [], []

    def flush():
        nonlocal cur
        if cur: out.append(cur)
        cur = []

    for kind, text in toks:
        if kind == "o" and text in (";", "\n", "&", "|", "&&", "||", "|&", "(", ")", "{", "}"):
            flush(); continue
        if kind == "w": cur.append(text)
    flush()
    return out


def _pipelines(toks):
    """按管道分开的相近命令段；重定向符号忽略，here-string 的词仍留在源命令段里。"""
    pipes, pipe, cur = [], [], []

    def flush_seg():
        nonlocal cur
        if cur: pipe.append(cur)
        cur = []

    def flush_pipe():
        flush_seg()
        if pipe: pipes.append(pipe.copy())
        pipe.clear()

    for kind, text in toks:
        if kind == "o" and text in ("|", "|&"):
            flush_seg(); continue
        if kind == "o" and text in (";", "\n", "&", "&&", "||", "(", ")", "{", "}"):
            flush_pipe(); continue
        if kind == "w": cur.append(text)
    flush_pipe()
    return pipes


def _decode_backslash_escapes(text):
    """printf 格式串和 echo -e 会解释的转义先还原；不认识的序列保留反斜杠。"""
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            esc, i = _ansi_c_escape(text, i + 1)
            out.append(esc)
        else:
            out.append(text[i]); i += 1
    return "".join(out)


_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

def _unwrap_command(words):
    """剥掉前导赋值和 env/sudo/xargs/stdbuf/busybox/time/timeout/nice/command/exec/nohup/setsid 包装，返回真正要执行的命令词。"""
    w = list(words)
    for _ in range(16):
        while w and _ASSIGN.match(str(w[0] or "")): w.pop(0)
        if not w: return []
        base = os.path.basename(str(w[0] or ""))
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
            rest = w[1:]; split = None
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
            if split is not None:
                try: w = shlex.split(split)
                except ValueError: return [split]
                continue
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
        if base == "time":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-f", "--format") and rest: rest.pop(0)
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
            if rest: rest.pop(0)   # timeout 的时长
            w = rest; continue
        if base == "nice":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-n", "--adjustment") and rest: rest.pop(0)
            w = rest; continue
        break
    return w


def _shell_receiver(words):
    """管道/进程替换接收端（可带包装词）是不是 shell。"""
    w = _unwrap_command(words)
    return bool(w) and os.path.basename(str(w[0])) in SHELL_NAMES


def _printf_output(parts):
    """静态展开 printf 的格式串：覆盖 %s/%b 和重复用格式串吃剩余参数；够判断喂给 shell 的文本，不求数值宽度。"""
    if not parts: return ""
    fmt, args = _decode_backslash_escapes(parts[0]), parts[1:]
    out, pos = [], 0

    def one_pass():
        nonlocal pos
        piece, conversions, i = [], 0, 0
        while i < len(fmt):
            if fmt[i] != "%":
                piece.append(fmt[i]); i += 1; continue
            if i + 1 < len(fmt) and fmt[i + 1] == "%":
                piece.append("%"); i += 2; continue
            j = i + 1
            while j < len(fmt) and fmt[j] in "-+ #0": j += 1
            while j < len(fmt) and fmt[j].isdigit(): j += 1
            if j < len(fmt) and fmt[j] == ".":
                j += 1
                while j < len(fmt) and fmt[j].isdigit(): j += 1
            if j >= len(fmt) or fmt[j] not in "bcdiouxXsq":
                piece.append(fmt[i]); i += 1; continue
            conv = fmt[j]; i = j + 1; conversions += 1
            val = args[pos] if pos < len(args) else ""
            if pos < len(args): pos += 1
            if conv == "b": val = _decode_backslash_escapes(val)
            elif conv == "q": val = shlex.quote(val)
            piece.append(val)
        return "".join(piece), conversions

    while True:
        piece, conversions = one_pass()
        out.append(piece)
        if not conversions or pos >= len(args): break
    return "".join(out)


def _producer_payloads(words):
    """生产者写进 stdout 的候选文本。echo/printf 先按它们自己解释的转义还原；cat/here-string 保留两种拼法。"""
    if len(words) < 2: return []
    parts = [x for x in words[1:] if x]
    if not parts: return []
    cmd = os.path.basename(words[0])
    if cmd == "echo":
        args, decode = list(parts), False
        while args and re.fullmatch(r"-[neE]+", args[0]):
            decode = decode or "e" in args.pop(0)[1:]
        text = " ".join(args) + "\n"
        return [_decode_backslash_escapes(text) if decode else text]
    if cmd == "printf":
        return [_printf_output(parts)]
    return [x for x in (" ".join(parts), "\n".join(parts)) if x]

_ECHO_OPTS = re.compile(r"-[neE]+")
_LITERAL_ESCAPES = frozenset("abefnrtvE\\'\"?")

def _printf_literal_exact(parts):
    """printf 参数能不能被 _producer_payloads 精确还原：只认简单转义和 %s/%b/%%；选项、宽度、精度、八进制和 \\c 都可能还原偏，不放行。"""
    if not parts: return False
    fmt = str(parts[0])
    if fmt.startswith("-"): return False
    i = 0
    while i < len(fmt):
        c = fmt[i]
        if c == "\\":
            if i + 1 >= len(fmt) or fmt[i + 1] not in _LITERAL_ESCAPES: return False
            i += 2; continue
        if c == "%":
            if i + 1 < len(fmt) and fmt[i + 1] == "%": i += 2; continue
            if i + 1 < len(fmt) and fmt[i + 1] in "sb": i += 2; continue
            return False
        i += 1
    for a in parts[1:]:
        a = str(a); j = 0
        while j < len(a):
            if a[j] == "\\":
                if j + 1 >= len(a) or a[j + 1] not in _LITERAL_ESCAPES: return False
                j += 2; continue
            j += 1
    return True

def _echo_literal_exact(parts):
    """echo 带 -e 时的转义要能精确还原（和 _decode_backslash_escapes 对得上）；不带 -e 是原样输出。"""
    args = [str(x) for x in parts]
    decode = False
    while args and _ECHO_OPTS.fullmatch(args[0]):
        decode = decode or "e" in args[0][1:]
        args.pop(0)
    if not decode: return True
    for a in args:
        j = 0
        while j < len(a):
            if a[j] == "\\":
                if j + 1 >= len(a) or a[j + 1] not in _LITERAL_ESCAPES: return False
                j += 2; continue
            j += 1
    return True

def _literal_shell_pipe(segs):
    """管道喂给 shell 的上游每段都是纯字面量 echo/printf（不含 $、反引号、未解开的展开），且输出能被 _producer_payloads 精确还原。"""
    for words in segs:
        ws = [str(x) for x in words]
        if not ws: return False
        cmd = os.path.basename(ws[0])
        if cmd not in ("echo", "printf"): return False
        parts = ws[1:]
        if any("$" in x or "`" in x or "__YBCMDSUB__" in x for x in parts): return False
        if cmd == "printf" and not _printf_literal_exact(parts): return False
        if cmd == "echo" and not _echo_literal_exact(parts): return False
    return True


def _pipe_consumer(toks, depth):
    """stdout 喂给 bash/sh/dash 时，左边生产者的参数不是普通文字，是会执行的 shell 文本。"""
    if depth >= 8: return True
    for pipe in _pipelines(toks):
        for idx, seg in enumerate(pipe):
            if not seg or idx == 0 or not _shell_receiver(seg): continue
            for src in pipe[:idx]:
                producer = os.path.basename(src[0]) if src else ""
                if producer not in ("echo", "printf", "cat"):
                    hint = _probe_shell_text("\n".join(src[1:])).lower()
                    if re.search(r"\blark-cli\b", hint) and re.search(r"\bevent\b", hint): return True   # awk/python/perl 这类输出没法静态求值；喂给 shell 且文本沾边就失败关闭
                    continue   # 这类生产者的 argv 不是输出本身，不按空格/换行胡乱拼出来误拦；能静态展开的 echo/printf/cat 才细扫
                for text in _producer_payloads(src):
                    if scans_event_consumer(text, depth + 1): return True
    return False


def _process_substitution_consumer(toks, depth):
    """bash < <(echo '…') 把生产者输出当 bash 的标准输入；目标真是 shell 时扫生产者参数。"""
    if depth >= 8: return True
    shells = SHELL_NAMES
    for i in range(len(toks) - 1):
        if toks[i] != ("o", "<") or toks[i + 1] != ("o", "("): continue
        before = []
        for kind, text in reversed(toks[:i]):
            if kind == "o" and text in (";", "\n", "&", "|", "&&", "||", "|&", "(", ")", "{", "}"): break
            if kind == "w": before.append(text)
        before.reverse()
        target = _unwrap_command(before)
        if not target or not (os.path.basename(target[0]) in shells or target[0] in ("source", ".")): continue
        depth_par, inner, j = 1, [], i + 2
        while j < len(toks) and depth_par:
            kind, text = toks[j]
            if kind == "o" and text == "(": depth_par += 1
            elif kind == "o" and text == ")":
                depth_par -= 1
                if not depth_par: break
            inner.append((kind, text)); j += 1
        words = [text for kind, text in inner if kind == "w"]
        for text in _producer_payloads(words):
            if scans_event_consumer(text, depth + 1): return True
    return False


def _event_consumer(words):
    raw_low = [x.lower() for x in words]
    low = [x.replace(_ARITH_MARK, "").lower() for x in words]   # 词本身已经由 lexer 去掉引号/续行并还原 ANSI-C；粗 probe 只给算术展开原文用
    unwrapped = [x.replace(_ARITH_MARK, "").lower() for x in _unwrap_command(words)]
    producer_only = bool(unwrapped) and os.path.basename(unwrapped[0]) in ("echo", "printf")
    has_lark = any(os.path.basename(x) == "lark-cli" for x in low)
    if not producer_only and has_lark and any(low[i] == "event" and i + 1 < len(low) and low[i + 1] in ("consume", "_bus") for i in range(len(low))): return True   # echo/printf 的参数只是要打印的字，不是这条 shell 里执行的命令；它们经管道喂 shell 时由生产者展开后的文本再判
    def active_arith(word):
        bits = word.split(_ARITH_MARK)
        return bits[1::2]   # 记号成对包住真会展开的 $((…))；词里其他说明文字不算进算术展开

    return any("lark-cli" in (probe := _probe_shell_text(part).lower()) and re.search(r"\bevent\s+(consume|_bus)\b", probe)
               for raw in raw_low for part in active_arith(raw))   # 算术展开里的命令替换才危险；还要真像 event consume，普通说明文字不拦


def _herestring_consumer(toks, depth):
    """bash/sh <<< 'shell 文本' 的 here-string 会喂给 shell 执行；目标真是 shell 时把内容按 shell 递归扫。"""
    if depth >= 8: return True
    for i, (kind, text) in enumerate(toks):
        if kind != "o" or text != "<<<" or i + 1 >= len(toks) or toks[i + 1][0] != "w": continue
        words = []
        for k, x in reversed(toks[:i]):
            if k == "o" and x in (";", "\n", "&", "|", "&&", "||", "|&", "(", ")", "{", "}"): break
            if k == "w": words.append(x)
        words.reverse()
        if any(os.path.basename(w) in SHELL_NAMES or w in ("eval", "source") for w in words):
            if scans_event_consumer(toks[i + 1][1], depth + 1): return True
    return False


def _recursive_consumer(words, depth):
    """bash -c / sh -c / eval 的参数还是 shell 文本，递归按同一套规则看。变量和命令替换不求值（任务书接受这个盲区）。"""
    if depth >= 8: return True   # 包得太深切不清，按有消费进程处理（失败关闭）
    for i, w in enumerate(words):
        base = os.path.basename(w)
        if base in SHELL_NAMES:
            for j in range(i + 1, len(words) - 1):
                if re.fullmatch(r"-[A-Za-z]*c", words[j]):
                    k = j + 1 + (1 if j + 1 < len(words) and words[j + 1] == "--" else 0)
                    if k < len(words) and scans_event_consumer(words[k], depth + 1): return True
        if base == "eval" and i + 1 < len(words) and scans_event_consumer(" ".join(words[i + 1:]), depth + 1): return True
    return False


def scans_event_consumer(cmd, depth=0):
    """整串 Bash 里有没有真的会起 lark-cli event consume/_bus 的命令。heredoc 正文先拿掉；分段按引号切。"""
    try:
        toks = _strip_heredocs(_lex_shell(str(cmd or "")))
        if _herestring_consumer(toks, depth) or _pipe_consumer(toks, depth) or _process_substitution_consumer(toks, depth): return True
    except ValueError:
        return bool(re.search(r"\blark-cli\b[^;&\n]*\bevent\s+(consume|_bus)\b", str(cmd or ""), re.I))
    for words in _shell_segments(toks):
        direct = _event_consumer(words) and not is_help(" ".join(words))
        if direct or _recursive_consumer(words, depth): return True
    return False

_w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
if scans_event_consumer(cmd):
    sys.stderr.write(no_event_consume() + "\n"); sys.exit(2)   # event consume 有专门回执：放在通用间接执行拦截前面

if mode != "user" and inline_raw:
    block(T('护栏拦下。'))
if _w is None or _w.indirect_shell(cmd, r"lark", mode="head"):
    block(T('护栏拦下。'))
if (mode != "user" or IM_SPEAK.search(cmd)) and (
        _w is None
        or _w.indirect_shell(cmd, _lark_mentioned, skip_pipes=_literal_shell_pipe)
        or _w.indirect_shell(cmd, r"lark", mode="proc")):
    block(T('护栏拦下。'))

_LARK_VALUE_OPTS = frozenset(("--text", "--title", "--chat-id", "--message-id", "--user-id", "--open-id", "--union-id",
                              "--thread-id", "--content", "--json", "--data", "--body", "--file", "--path", "-q", "--query",
                              "--page-size", "--page-token", "--receive-id", "--receive-id-type", "--folder-token",
                              "--parent-node", "--token", "--config", "--profile", "--format", "--output"))

def _has_bot_as(words):
    """token 级识别真正的 --as bot / --as=bot：后面跟值的选项（如 --text）的值不算参数。"""
    i = 0
    while i < len(words):
        w = str(words[i] or "")
        lw = w.lower()
        if lw == "--as":
            if i + 1 < len(words) and str(words[i + 1] or "").lower() == "bot": return True
            i += 2; continue
        if lw == "--as=bot": return True
        if w in _LARK_VALUE_OPTS:
            i += 2; continue
        if any(lw.startswith(opt + "=") for opt in _LARK_VALUE_OPTS): i += 1; continue
        i += 1
    return False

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
                subs.append(inner); out.append("__YBCMDSUB__"); i = j; continue
            if c == "`":
                inner, j = _read_tick(s, i + 1)
                if inner is None: raise ValueError("unclosed backtick")
                subs.append(inner); out.append("__YBCMDSUB__"); i = j; continue
            out.append(c); i += 1; continue
        if c == "\\" and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
        if c in ("'", '"'): q = c; out.append(c); i += 1; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            inner, j = _read_paren(s, i + 2)
            if inner is None: raise ValueError("unclosed command substitution")
            subs.append(inner); out.append("__YBCMDSUB__"); i = j; continue
        if c == "`":
            inner, j = _read_tick(s, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); out.append("__YBCMDSUB__"); i = j; continue
        out.append(c); i += 1
    return "".join(out), subs

def _shell_input_scripts(toks):
    """返回会交给 shell 当脚本执行的标准输入文字：管道生产者输出、here-string、进程替换。"""
    out = []
    for pipe in _pipelines(toks):
        for idx, seg in enumerate(pipe):
            if idx == 0 or not seg or not _shell_receiver(seg): continue
            for src in pipe[:idx]:
                producer = os.path.basename(str(src[0])) if src else ""
                if producer in ("echo", "printf", "cat"):
                    out.extend(_producer_payloads(src))
                else:
                    hint = _probe_shell_text("\n".join(str(x) for x in src[1:]))
                    m = re.search(r"\blark-cli\b.*", hint, re.I | re.S)
                    if m: out.append(m.group(0))
    for i, (kind, text) in enumerate(toks):
        if kind != "o" or text != "<<<" or i + 1 >= len(toks) or toks[i + 1][0] != "w": continue
        words = []
        for k, x in reversed(toks[:i]):
            if k == "o" and x in (";", "\n", "&", "|", "&&", "||", "|&", "(", ")", "{", "}"): break
            if k == "w": words.append(x)
        words.reverse()
        if any(os.path.basename(str(w)) in SHELL_NAMES or str(w) in ("eval", "source") for w in words):
            out.append(toks[i + 1][1])
    for i in range(len(toks) - 1):
        if toks[i] != ("o", "<") or toks[i + 1] != ("o", "("): continue
        before = []
        for kind, x in reversed(toks[:i]):
            if kind == "o" and x in (";", "\n", "&", "|", "&&", "||", "|&", "(", ")", "{", "}"): break
            if kind == "w": before.append(x)
        before.reverse()
        target = _unwrap_command(before)
        if not target or not (os.path.basename(str(target[0])) in SHELL_NAMES or target[0] in ("source", ".")): continue
        depth_par, inner, j = 1, [], i + 2
        while j < len(toks) and depth_par:
            kind, x = toks[j]
            if kind == "o" and x == "(": depth_par += 1
            elif kind == "o" and x == ")":
                depth_par -= 1
                if not depth_par: break
            inner.append((kind, x)); j += 1
        words = [x for kind, x in inner if kind == "w"]
        out.extend(_producer_payloads(words))
    return out

def _shell_c_script(words):
    """shell -c 后面的脚本文本；不是 -c 返回 None。"""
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

def _wrapper_script(words):
    """shell -c 的脚本文字、eval 的参数；不是这些 shell 包装返回空串。"""
    w = _unwrap_command(words)
    if not w: return ""
    base = os.path.basename(str(w[0]))
    if base in SHELL_NAMES:
        script = _shell_c_script(w)
        if script is not None: return script
    if base == "eval" and len(w) > 1: return " ".join(str(x) for x in w[1:])
    return ""

def _check_script(text, depth=0):
    """一段 shell 文字：先抽命令替换/反引号递归查内部，再按引号分段查每段。"""
    if depth > 8:
        block(T('这个场景只能用机器人身份。lark-cli 命令要显式加 --as bot，做不到的事请对方找主人。'))
    try:
        masked, subs = _extract_subs(_hook_failclosed.heredoc_free(text))
    except ValueError:
        sys.stderr.write(i18n.tr(cfg.get("language", "zh"), "hook.bad_shell") + "\n"); sys.exit(2)
    try:
        toks = _strip_heredocs(_lex_shell(masked))
        segments = _shell_segments(toks)
    except ValueError:
        sys.stderr.write(i18n.tr(cfg.get("language", "zh"), "hook.bad_shell") + "\n"); sys.exit(2)
    for inner in subs:
        _check_script(inner, depth + 1)
    for fed in _shell_input_scripts(toks):
        _check_script(fed, depth + 1)
    if not segments:
        try: segments = [shlex.split(x) if x.strip() else [] for x in re.split(r"\|\||&&|[|;\n]", masked)]
        except ValueError:
            sys.stderr.write(i18n.tr(cfg.get("language", "zh"), "hook.bad_shell") + "\n"); sys.exit(2)
    for words in segments:
        _check_words(words, depth)

def _check_words(words, depth=0):
    if depth > 8:
        block(T('这个场景只能用机器人身份。lark-cli 命令要显式加 --as bot，做不到的事请对方找主人。'))
    words = [x.replace(_ARITH_MARK, "") for x in words]
    script = _wrapper_script(words)
    if script != "":
        _check_script(script, depth + 1)
        return
    u = _unwrap_command(words)
    if not u: return
    target = str(u[0] or "")
    dynamic = bool(re.search(r"[$`]|__YBCMDSUB__", target))   # 命令替换/变量拼出的目标可能指向 lark-cli，按身份规则失败关闭
    if os.path.basename(target) != "lark-cli" and not dynamic:
        return   # 实际执行的不是 lark-cli：参数里提到 lark-cli 只是文字，不按身份规则拦
    seg = " ".join(str(x) for x in u)
    if is_help(seg):   # 看帮助不算办事
        return
    if _has_bot_as(u):
        return
    if not cross_ok and IM_READ.search(seg):
        block(T('跨 IM 读取已关闭：企业微信里的会话不能用主人身份读飞书聊天记录。'))
    if mode == "user":
        return
    if mode == "user_no_speak":
        if IM_SPEAK.search(seg):
            block(T('不能以主人的名义在飞书发、改、撤消息。要发消息用 --as bot，或者请主人自己发。'))
        return
    if mode == "bot_read_im" and IM_READ.search(seg):
        return
    block(T('这个场景只能用机器人身份。lark-cli 命令要显式加 --as bot，做不到的事请对方找主人。'))

_check_script(cmd, 0)
sys.exit(0)
