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

import json, os, re, shlex, sys
import hook_failclosed as _hook_failclosed
_hook_failclosed.install()

def _config_read_failed(e):
    """config.json 读不了/坏了的统一说法（走实例 wfpath.config_read_line 的双语词表；wfpath 读不到时用固定英文）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is not None: return w.config_read_line(e)
    return "config.json unreadable: %s" % e
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import i18n

def _probe_shell_text(text):
    """提前退出用的粗还原：引号拼接、反斜杠续行和 ANSI-C 字符转义先化开；化出来像 lark-cli 才走完整 shell 扫描。"""
    text = str(text or "").replace("\\\n", "")
    text = re.sub(r"\$(?=')", "", text).replace("'", "").replace('"', "")
    simple = {"t": "\t", "n": "\n", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "e": "\x1b", "E": "\x1b"}
    text = re.sub(r"\\([tnrabfvEe])", lambda m: simple[m.group(1)], text)
    text = re.sub(r"\\x([0-9a-fA-F]{1,2})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\U([0-9a-fA-F]{8})", lambda m: chr(int(m.group(1), 16)) if int(m.group(1), 16) <= 0x10ffff else m.group(0), text)
    text = re.sub(r"\\([0-7]{1,3})", lambda m: chr(int(m.group(1), 8)), text)
    return text


data = json.load(sys.stdin)
cmd = _hook_failclosed.heredoc_free((data.get("tool_input") or {}).get("command", ""))   # 行末 heredoc 的正文不当命令判（各护栏共用一份判法）
_cp = os.environ.get("FCB_CONFIG")
if _cp:
    try:
        with open(_cp, encoding="utf-8") as f: cfg = json.load(f)
        if not isinstance(cfg, dict): raise ValueError(T('最外层不是对象'))
    except Exception as e:
        sys.stderr.write(T('机器人规则：') + _config_read_failed(e) + "\n"); sys.exit(2)
else:
    cfg = {}
if "lark-cli" not in _probe_shell_text(cmd):
    sys.exit(0)   # 原文里不一定有连着的 lark-cli：先化开引号拼接、续行和 ANSI-C 转义再决定要不要完整扫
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
            shell_target = any(os.path.basename(w) in ("bash", "sh", "eval", "source") for w in words)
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


def _unwrap_command(words):
    """timeout/env/nice/nohup/setsid/command/exec 这层包装剥掉，返回真正要执行的命令词。"""
    w = list(words)
    for _ in range(8):
        while w and re.match(r"^[A-Za-z_]\w*=", w[0]): w.pop(0)
        if not w: return []
        base = os.path.basename(w[0])
        if base in ("nohup", "setsid", "command", "exec"):
            w.pop(0); continue
        if base == "timeout":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-k", "-s", "--kill-after", "--signal") and rest: rest.pop(0)
            if rest: rest.pop(0)   # timeout 的时长
            w = rest; continue
        if base == "env":
            rest = w[1:]
            while rest:
                if rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") and rest: rest.pop(0)
                elif re.match(r"^[A-Za-z_]\w*=", rest[0]): rest.pop(0)
                else: break
            w = rest; continue
        if base == "nice":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-n", "--adjustment") and rest: rest.pop(0)
            w = rest; continue
        break
    return w


def _shell_receiver(words):
    """管道/进程替换接收端（可带包装词）是不是 bash/sh/dash。"""
    w = _unwrap_command(words)
    return bool(w) and os.path.basename(w[0]) in ("bash", "sh", "dash")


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
    shells = ("bash", "sh", "dash")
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
        if any(os.path.basename(w) in ("bash", "sh", "dash", "eval", "source") for w in words):
            if scans_event_consumer(toks[i + 1][1], depth + 1): return True
    return False


def _recursive_consumer(words, depth):
    """bash -c / sh -c / eval 的参数还是 shell 文本，递归按同一套规则看。变量和命令替换不求值（任务书接受这个盲区）。"""
    if depth >= 8: return True   # 包得太深切不清，按有消费进程处理（失败关闭）
    for i, w in enumerate(words):
        base = os.path.basename(w)
        if base in ("bash", "sh", "dash"):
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

if scans_event_consumer(cmd):
    sys.stderr.write(no_event_consume() + "\n"); sys.exit(2)

try:
    segments = _shell_segments(_strip_heredocs(_lex_shell(cmd)))
except ValueError as e:
    sys.stderr.write(i18n.tr(cfg.get("language", "zh"), "hook.bad_shell") + "\n"); sys.exit(2)
if not segments:
    segments = [shlex.split(x) if x.strip() else [] for x in re.split(r"\|\||&&|[|;\n]", cmd)]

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

def _wrapper_script(words):
    """bash/sh -c 的脚本文字、eval 的参数；不是这些 shell 包装返回空串。"""
    w = _unwrap_command(words)
    if not w: return ""
    base = os.path.basename(w[0])
    if base in ("bash", "sh", "dash"):
        for j in range(1, len(w) - 1):
            if re.fullmatch(r"-[A-Za-z]*c", w[j]):
                k = j + 1 + (1 if w[j + 1] == "--" else 0)
                if k < len(w): return w[k]
    if base == "eval" and len(w) > 1: return " ".join(w[1:])
    return ""

def _check_words(words, depth=0):
    if depth > 8:
        block(T('这个场景只能用机器人身份。lark-cli 命令要显式加 --as bot，做不到的事请对方找主人。'))
    words = [x.replace(_ARITH_MARK, "") for x in words]
    script = _wrapper_script(words)
    if script:
        try: inner = _shell_segments(_strip_heredocs(_lex_shell(script)))
        except ValueError:
            sys.stderr.write(i18n.tr(cfg.get("language", "zh"), "hook.bad_shell") + "\n"); sys.exit(2)
        for w in inner: _check_words(w, depth + 1)
        return
    seg = " ".join(words)
    if "lark-cli" not in seg:
        return
    if is_help(seg):   # 看帮助不算办事
        return
    if _has_bot_as(words):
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

for words in segments:
    _check_words(words, 0)
sys.exit(0)
