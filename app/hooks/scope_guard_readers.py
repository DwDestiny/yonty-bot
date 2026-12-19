#!/usr/bin/env python3
"""文件读取类命令参数解析（读文件程序、参数、管道与登录选项）。

Input:  命令词列/参数/HOME
Output: 读取路径标记与解析结果
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    '_shell_tokens', '_parse_shell_items', '_pattern_option', '_scan_listing_args',
    '_scan_reader_args', '_curl_payload_file', '_scan_curl_file_reads', '_scan_sqlite_db',
    '_scan_ssh_keygen_reads', '_LOGIN_PROGRAM', '_login_programs', '_direct_reader',
    '_words_may_read', '_find_root_words', '_find_exec_reads', '_shell_script_index',
    '_python_script_index', '_xargs_command_index', '_producer_path_words', '_PIPE_PASS',
    '_pipe_output_source', '_piped_text', '_track_ln_links', '_claude_readable_path',
    '_inplace_mutation', '_login_option_indexes', '_awk_code_indexes', '_code_flags',
    '_interp_code_indexes', '_command_has_embedded_program', '_script_reads_credential', '_script_text_reads',
    '_plain_words',
)

def _shell_tokens(text, home):
    s = str(text or "")
    out, cur, cur_nested, started, i = [], [], [], False, 0
    def endword():
        nonlocal cur, cur_nested, started
        if started: out.append(("word", "".join(cur), list(cur_nested)))
        cur, cur_nested, started = [], [], False
    def emit(kind, val):
        endword(); out.append((kind, val, []))
    while i < len(s):
        c = s[i]
        if c in " \t\r": endword(); i += 1; continue
        if c == "\n": emit("op", ";"); i += 1; continue
        if c == "#" and not started:
            endword(); j = s.find("\n", i + 1); i = len(s) if j < 0 else j; continue
        if not started and c.isdigit():
            j = i
            while j < len(s) and s[j].isdigit(): j += 1
            if j < len(s) and s[j] in "<>":
                op = next((o for o in ("&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<") if s.startswith(o, j)), "")
                if op: emit("redir", s[i:j] + op); i = j + len(op); continue
        if c in ";&|":
            endword()
            op = next((o for o in ("&>>", "&>", "&&", "||", ";;", "|&") if s.startswith(o, i)), c)
            emit("redir" if op in ("&>", "&>>") else "op", op); i += len(op)
            continue
        if c in "()": emit("op", c); i += 1; continue
        if c in "{}" and not started and (i + 1 == len(s) or s[i + 1] in " \t\r\n;&|"): emit("op", c); i += 1; continue
        if c in "<>":
            if i + 1 < len(s) and s[i + 1] == "(":
                r = sg._scan_dollar_sub(s, i)
                if not r: raise ValueError("unclosed process substitution")
                inner, i = r; cur.append("\0"); cur_nested.append(inner); started = True; continue
            endword()
            op = next((o for o in ("<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<") if s.startswith(o, i)), c)
            emit("redir", op); i += len(op); continue
        if c == "\\":
            if i + 1 >= len(s): raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            cur.append(sg._LIT_DOLLAR if s[i + 1] == "$" else sg._LIT_TILDE if s[i + 1] == "~" else s[i + 1]); started = True; i += 2; continue
        if c == "~" and i + 1 < len(s) and s[i + 1] in "\\'\"":
            cur.append(sg._LIT_TILDE); started = True; i += 1; continue
        if c == '"' or (c == "$" and i + 1 < len(s) and s[i + 1] == '"'):
            if c == "$": i += 1
            i += 1; buf = []
            while i < len(s):
                ch = s[i]
                if ch == '"': i += 1; break
                if ch == "\\" and i + 1 < len(s):
                    nxt = s[i + 1]
                    if nxt == "\n": i += 2; continue
                    if nxt in '\\"$`':
                        buf.append(sg._LIT_DOLLAR if nxt == "$" else nxt); i += 2; continue
                    buf.append(ch); i += 1; continue
                if ch == "$" and s.startswith("$((", i):
                    r = sg._scan_arith(s, i)
                    if not r: raise ValueError("unclosed arithmetic expansion")
                    inner, i = r; buf.append("\0")
                    _masked, subs = sg._extract_substitutions(inner)
                    cur_nested.extend(subs); continue
                if ch == "$" and i + 1 < len(s) and s[i + 1] == "(":
                    r = sg._scan_dollar_sub(s, i)
                    if not r: raise ValueError("unclosed command substitution")
                    inner, i = r; buf.append("\0"); cur_nested.append(inner); continue
                if ch == "`":
                    r = sg._scan_backtick(s, i)
                    if not r: buf.append("`"); i += 1; continue   # 双引号正则里未配对的字面反引号（bash 本身也跑不起来）：按文字，不把整条命令拆炸
                    inner, i = r; buf.append("\0"); cur_nested.append(inner.replace("\\`", "`")); continue
                buf.append(sg._LIT_TILDE if ch == "~" else ch); i += 1
            else: raise ValueError("unclosed quote")
            cur.append("".join(buf)); started = True; continue
        if c == "'" or (c == "$" and i + 1 < len(s) and s[i + 1] == "'"):
            ansi, qpos = c == "$", i + 1 if c == "$" else i
            r = sg._scan_quote(s, qpos)
            if not r: raise ValueError("unclosed quote")
            raw, cooked, end, qsub = r
            if ansi: cooked = sg._ansi_cooked(raw)
            cooked = cooked.replace("$", sg._LIT_DOLLAR)
            cur.append(cooked.replace("~", sg._LIT_TILDE)); started = True; i = end; continue
        if c == "$" and s.startswith("$((", i):
            r = sg._scan_arith(s, i)
            if not r: raise ValueError("unclosed arithmetic expansion")
            inner, i = r; cur.append("\0")
            _masked, subs = sg._extract_substitutions(inner)
            cur_nested.extend(subs); started = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            r = sg._scan_dollar_sub(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; cur.append("\0"); cur_nested.append(inner); started = True; continue
        if c == "`":
            r = sg._scan_backtick(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; cur.append("\0"); cur_nested.append(inner.replace("\\`", "`")); started = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "{":
            r = sg._scan_parameter(s, i)
            if not r: raise ValueError("unclosed parameter expansion")
            inner, i = r
            cur.append("${" + inner + "}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", inner) else "\0")
            started = True
            _masked, subs = sg._extract_substitutions(inner)
            cur_nested.extend(subs); continue
        cur.append(c); started = True; i += 1
    endword()
    return out
def _parse_shell_items(tokens, pos=0, closer=""):
    items, words, redirs, pending = [], [], [], ""
    def flush():
        nonlocal words, redirs, pending
        if words or redirs:
            items.append(("cmd", {"words": list(words), "redirs": list(redirs)}))
        words, redirs, pending = [], [], ""
    while pos < len(tokens):
        kind, val, nested = tokens[pos]
        if kind == "word":
            if pending: redirs.append((pending, val, nested)); pending = ""
            else: words.append((val, nested))
            pos += 1; continue
        if kind == "redir": pending = val; pos += 1; continue
        if val in ("(", "{"):
            flush()
            child, pos = sg._parse_shell_items(tokens, pos + 1, ")" if val == "(" else "}")
            items.append(("group", "subshell" if val == "(" else "brace", child)); continue
        if val in (")", "}"):
            if val == closer:
                flush(); return items, pos + 1
            flush(); items.append(("op", ";")); pos += 1; continue   # case 的模式括号这类：保守地只当分隔
        flush(); items.append(("op", val)); pos += 1
    flush()
    return items, pos
def _pattern_option(cmdword, w):
    return ((cmdword in sg.CRED_SEARCH and w in ("-e", "--regexp", "--expression"))
            or (cmdword in sg.CRED_SCRIPT and w in ("-e", "--expression")))
def _script_reads_credential(script, cwds, home, target, rx, hits, st=None):
    """sed、awk 的脚本里有没有写凭据路径。引号里的 ~ 脚本自己不展开，替换文字里提到不算；写在 r、R、w、W 后面当文件名的照算（跟主线一样拦）。"""
    known = dict((st or {}).get("vars") or {}, HOME=(home,))
    texts = [str(script)]
    for m in list(dict.fromkeys(re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", str(script)))):   # 双引号里的变量由 shell 先换掉，换成它可能的每个值各看一遍
        if known.get(m): texts = [re.sub(r"\$(?:\{%s\}|%s(?![A-Za-z0-9_]))" % (m, m), lambda _m, v=v: str(v), t) for t in texts for v in list(known[m])[:8]][:64]
    return any([sg._script_text_reads(t, cwds, home, target, rx, hits, st) for t in texts])
def _script_text_reads(script, cwds, home, target, rx, hits, st):
    if rx.search(str(script).casefold()): return True
    text = sg._shell_program_text(script)
    if st is not None:
        for m in re.finditer(r"(?:^|[\s;{}\d$/!])e[ \t]+([^\n]+)", text): sg._analyze_shell_text(m.group(1), sg._state_copy(st), home, target, rx, hits, 6)   # sed 的 e：后面那一行交给 sh 执行
        for m in re.finditer(r"s([^\w\s\\])(?:\\.|(?!\1).)*\1((?:\\.|(?!\1).)*)\1[gpiIm\d]*e", text, re.S):   # s///e：换出来的那一行交给 sh 执行
            sg._analyze_shell_text(re.sub(r"\\(.)", r"\1", m.group(2)), sg._state_copy(st), home, target, rx, hits, 6)
    for m in re.finditer(r"(?:^|[\s;{}\d$/!])[rR]\s*(\.{1,2}/[^\s;}]+)", text): sg._mark_literal_path(hits, m.group(1), cwds, home, target, rx)   # 相对路径按当前目录算落点
    return bool(re.search(r"(?:^|[\s;{}\d$/!])[rRwW]\s*~", text) and rx.search(text.casefold()))
def _scan_listing_args(hits, cmdword, args, cwds, home, target, rx, st=None):
    """ls/find/tree 只列目录也读路径：跳过选项旗标，只把路径参数纳入读目标；忽略规则照旧走 _shell_read_ignored。"""
    args = [str(x or "") for x in args]
    if cmdword == "find":
        i = 0
        while i < len(args) and args[i] in ("-H", "-L", "-P"): i += 1
        while i < len(args):
            if args[i] == "-D" and i + 1 < len(args): i += 2; continue
            if args[i].startswith("-O"): i += 1; continue
            break
        if i < len(args) and args[i] == "--": i += 1
        roots = []
        while i < len(args) and args[i] not in ("!", "(", ")", ",") and not args[i].startswith("-"):
            roots.append(args[i]); i += 1
        for w in roots or ["."]: sg._mark_path_word(hits, w, cwds, home, target, rx, st, boundary_only=True)
        return
    # 只列目录按读路径收进读边界，不触发凭据/实例拦截。ls 的 --color/--hyperlink/--classify 参数值可选（--color=auto 是一个词，
    # 单独写时下一个词是路径不是选项值），绝不能吞下一词；这里只留必带独立参数的选项。
    takes = {"ls": ("-I", "-w", "-T", "--ignore", "--block-size", "--format", "--time-style", "--sort", "--quoting-style", "--hide", "--indicator-style", "--tabsize", "--width"),
             "tree": ("-L", "-P", "-I", "-o", "-H", "-T", "--filelimit", "--timefmt", "--charset", "--sort", "--filesfrom")}[cmdword]
    i, end = 0, False
    while i < len(args):
        x = args[i]
        if not end and x == "--": end = True; i += 1; continue
        if not end and x in takes: i += 2; continue
        if not end and x.startswith("-") and x != "-": i += 1; continue
        sg._mark_path_word(hits, x, cwds, home, target, rx, st, boundary_only=True); i += 1

def _scan_reader_args(hits, cmdword, args, cwds, home, target, rx, st=None, read=True):
    interp = sg.CRED_CODE_FLAGS.get(cmdword)
    script_pending = bool(interp) and not any(any(w == f or (f.startswith("-") and w.startswith(f) and len(w) > len(f)) for f in sg._code_flags(cmdword)) for w in args)
    if cmdword == "make":
        takes = ("-f", "--file", "--makefile")
        for i, w in enumerate(args):
            if w in takes and i + 1 < len(args): sg._mark_path_word(hits, args[i + 1], cwds, home, target, rx, st, read=read)
            elif any(w.startswith(x + "=") for x in takes if x.startswith("--")): sg._mark_path_word(hits, w, cwds, home, target, rx, st, read=read)
        return
    take, first, pattern_option, end_options = "", True, False, False
    last = next((k for k in range(len(args) - 1, -1, -1) if not args[k].startswith("-")), -1)
    for k, w in enumerate(args):
        if w == "--" and not end_options:
            end_options = True; continue
        if not end_options and cmdword in ("scp", "sftp"):
            if w in ("-i", "-F", "-o"): take = "skip"; continue
            if len(w) > 2 and w[:2] in ("-i", "-F", "-o"): continue
        if not end_options and cmdword == "rsync":
            if w in ("-e", "--rsh"): take = "skip"; continue
            if w.startswith("--rsh="): continue
        if take:
            kind, take = take, ""
            if kind == "path": sg._mark_path_word(hits, w, cwds, home, target, rx, st, read=read)
            elif kind == "code" and cmdword in sg.CRED_SCRIPT and sg._script_reads_credential(w, cwds, home, target, rx, hits, st): hits["credentials"] = True
            if kind == "code" and pattern_option: first = False
            pattern_option = False
            continue
        if interp and not end_options and (w in sg._code_flags(cmdword) or (w.startswith(interp) and len(w) > len(interp) and k == 0)):
            script_pending = False; take = "code"; continue
        if cmdword in ("tar", "make") and w in ("-C", "--directory", "--chdir"): take = "skip"; continue
        if cmdword in sg.CRED_SEARCH and w == "-F": continue
        if w in sg.CRED_TAKES:
            if interp and w == interp: take = "code"; continue
            take = sg.CRED_TAKES[w]; pattern_option = sg._pattern_option(cmdword, w); continue
        if w.startswith("-"):
            if "=" in w:
                base = w.split("=", 1)[0]
                if sg._pattern_option(cmdword, base): first = False
                if sg.CRED_TAKES.get(base) != "code": sg._mark_path_word(hits, w, cwds, home, target, rx, st, read=read)
            continue
        if first and cmdword in sg.CRED_SEARCH | sg.CRED_SCRIPT:
            first = False
            if cmdword in sg.CRED_SCRIPT and sg._script_reads_credential(w, cwds, home, target, rx, hits, st): hits["credentials"] = True
            continue
        first = False
        if cmdword in sg.CRED_DEST_LAST and k == last: continue
        sg._mark_path_word(hits, w, cwds, home, target, rx, st, read=read, instance_ok=script_pending)
        if script_pending: script_pending = False

def _curl_payload_file(value, form=False):
    """curl 的数据参数里真正按文件读的那一段：-d/-F 的 @文件、-F 的 name=@文件；--data-raw/--form-string 不在这里。"""
    s = str(value or "")
    body = s.split("=", 1)[1] if form and "=" in s else s
    if body.startswith(("@", "<")): return body[1:]
    if not form and "@" in s and not s.startswith("@"): return s.rsplit("@", 1)[1]   # --data-urlencode name@文件
    return ""

def _scan_curl_file_reads(hits, args, cwds, home, target, rx, st=None):
    """curl 把本地文件内容带上网络的几种写法：-F f=@文件、-d/--data-binary @文件、file:// 地址。"""
    file_flags = ("-d", "--data", "--data-ascii", "--data-binary", "--data-urlencode", "-F", "--form")
    i, end = 0, False
    while i < len(args):
        w = str(args[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        val, form, consumed = "", False, False
        if not end:
            for opt in file_flags:
                if w == opt and i + 1 < len(args): val, form, consumed = str(args[i + 1] or ""), opt in ("-F", "--form"), True; break
                if opt.startswith("--") and w.startswith(opt + "="): val, form = w.split("=", 1)[1], opt == "--form"; break
                if opt in ("-d", "-F") and w.startswith(opt) and len(w) > len(opt): val, form = w[len(opt):], opt == "-F"; break
        if val:
            path = sg._curl_payload_file(val, form)
            if path: sg._mark_path_word(hits, path, cwds, home, target, rx, st)
            i += 2 if consumed else 1
            continue
        if (end or not w.startswith("-")) and w.startswith("file://"):
            sg._mark_path_word(hits, w[len("file://"):], cwds, home, target, rx, st)
        i += 1

def _scan_sqlite_db(hits, args, cwds, home, target, rx, st=None):
    """sqlite3 的第一个位置参数是数据库文件；后面的 .dump/SQL 是命令文本，不按路径算。"""
    takes, end, skip = ("-init", "-cmd", "-nullvalue", "-separator", "-newline"), False, False
    for w in args:
        w = str(w or "")
        if skip: skip = False; continue
        if not end and w == "--": end = True; continue
        if not end and w in takes: skip = True; continue
        if not end and w.startswith("-") and w != "-": continue
        sg._mark_path_word(hits, w, cwds, home, target, rx, st)
        return

def _scan_ssh_keygen_reads(hits, args, cwds, home, target, rx, st=None):
    """ssh-keygen -y 要读出私钥再算公钥；-l 只看指纹，不算把私钥内容读出来。"""
    if "-y" not in [str(x or "") for x in args]: return
    for i, w in enumerate(args):
        w = str(w or "")
        if w == "-f" and i + 1 < len(args): sg._mark_path_word(hits, args[i + 1], cwds, home, target, rx, st)
        elif w.startswith("-f") and len(w) > 2: sg._mark_path_word(hits, w[2:], cwds, home, target, rx, st)

_LOGIN_PROGRAM = re.compile(r"^\s*(?:ProxyCommand|LocalCommand|KnownHostsCommand)\s*(?:=|\s)\s*(.+)$", re.I | re.S)
def _login_programs(cmdword, args):
    out = []
    if cmdword not in ("ssh", "scp", "sftp", "rsync"): return out
    for i, w in enumerate(args):
        w, nxt = str(w or ""), str(args[i + 1] or "") if i + 1 < len(args) else ""
        if cmdword == "rsync":
            if w in ("-e", "--rsh") or re.fullmatch(r"-[A-Za-z]+e", w): out.append(nxt)   # -ae 'ssh …' 这种合写也算
            elif w.startswith("--rsh="): out.append(w.split("=", 1)[1])
            elif w.startswith("-e"): out.append(w[2:])
            continue
        val = nxt if w == "-o" else w[2:] if w.startswith("-o") else ""
        m = sg._LOGIN_PROGRAM.match(val)
        if m: out.append(m.group(1))
    return [x for x in out if x.strip()]
def _plain_words(raws, st, home):
    out = []
    for raw in raws:
        vals = sg._expand_shell_word(raw, st, home, 1)
        out.append(vals[0] if vals else str(raw or "").replace(sg._LIT_DOLLAR, "$"))
    return out
def _direct_reader(words):
    if not words: return False
    cmdword = os.path.basename(words[0]).casefold()
    interp = sg.CRED_CODE_FLAGS.get(cmdword)
    if (cmdword in sg.CRED_READERS or cmdword == "make") and not (interp and not any(f in words[1:] for f in sg._code_flags(cmdword))): return True
    if words[0].casefold() in ("source", ".") or cmdword == "source": return True
    if cmdword == "git":
        gi = sg._git_subcommand_index(words)
        if gi is not None and words[gi] in ("grep", "diff") and "--no-index" in words[gi + 1:]: return True
    return False
def _words_may_read(words, depth=0):
    if depth > 5 or not words: return False
    if sg._direct_reader(words): return True
    idx, nested = sg._launcher_inner(words)
    for k in idx:
        if sg._words_may_read(words[k:], depth + 1): return True
    for text in nested:
        items, _pos = sg._parse_shell_items(sg._shell_tokens(text, os.path.expanduser("~")))
        for item in items:
            if item[0] != "cmd": continue
            inner = [w for w, _n in item[1].get("words") or []]
            inner = sg._strip_control(inner)
            inner = inner[sg._skip_assignments(inner):]
            if sg._words_may_read(inner, depth + 1): return True
    return False
def _find_root_words(words, raws):
    i = 1
    while i < len(words) and words[i] in ("-H", "-L", "-P"): i += 1
    roots = []
    while i < len(words):
        x = words[i]
        if x in ("!", "(", ")", ",") or x.startswith("-"): break
        roots.append(raws[i] if i < len(raws) else x)
        i += 1
    return roots or ["."]
def _find_exec_reads(words): return any(x in ("-exec", "-execdir", "-ok") and sg._words_may_read(words[i + 1:]) for i, x in enumerate(words[1:], 1))
def _shell_script_index(words):
    """sh/bash 的词列里脚本文件的位置：没有 -c 时第一个非选项参数（跳过 -o/-O/--rcfile 这类带参数的选项）。"""
    i, takes, end = 1, {"-o", "-O", "+o", "+O", "--rcfile", "--init-file"}, False
    while i < len(words):
        w = str(words[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        if not end and w in takes: i += 2; continue
        if not end and w.startswith("-") and w != "-": i += 1; continue
        return i
    return None
def _python_script_index(cmdword, words):
    """python 等解释器的脚本文件位置：没有 -c/-m/-e 这类内嵌代码开关时第一个非选项参数（跳过 -W/-X 这类带参数的选项）。"""
    interp = sg.CRED_CODE_FLAGS.get(cmdword)
    if not interp: return None
    flags = sg._code_flags(cmdword)
    if any(any(w == f or (f.startswith("-") and w.startswith(f) and len(w) > len(f)) for f in flags) for w in words[1:]): return None
    i, takes, end = 1, {"-W", "-X", "--check-hash-based-pycs", interp}, False
    while i < len(words):
        w = str(words[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        if not end and w in takes:
            if w == interp: return None
            i += 2; continue
        if not end and w.startswith("-") and w != "-": i += 1; continue
        return i
    return None
def _xargs_command_index(words):
    takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s",
             "--arg-file", "--delimiter", "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
    return sg._option_end(words, takes=takes)
def _producer_path_words(word_rows, st, home):
    raws = [w for w, _n in word_rows or []]
    words = sg._plain_words(raws, st, home)
    if not words: return []
    cmd = os.path.basename(words[0]).casefold()
    if cmd == "find": return sg._find_root_words(words, raws)
    if cmd in ("echo", "printf"):
        i = 1
        if cmd == "echo":
            while i < len(words) and re.fullmatch(r"-[neE]+", words[i] or ""): i += 1
        elif i < len(words) and words[i] == "--": i += 1
        return raws[i:]
    if cmd == "ls":
        takes = ("-I", "-w", "-T", "--ignore", "--block-size", "--format", "--time-style", "--sort", "--quoting-style", "--hide", "--indicator-style", "--tabsize", "--width")
        out, i = [], 1
        while i < len(words):
            x = words[i]
            if x == "--":
                out.extend(raws[i + 1:]); break
            if x in takes: i += 2; continue
            if x.startswith("-") and x != "-": i += 1; continue
            out.append(raws[i]); i += 1
        return out
    return []
_PIPE_PASS = frozenset(("sort", "uniq", "head", "tail", "tr", "cut", "sed", "awk", "grep", "egrep", "fgrep", "rg"))
def _pipe_output_source(word_rows, inherited, st, home):
    raws = [w for w, _n in word_rows or []]
    for _ in range(8):   # 剥掉前面的保留字、赋值和 timeout、env 这些外壳，剩下真正往管道里写的那条命令
        bare = sg._strip_control(raws); bare = bare[sg._skip_assignments(bare):]
        if bare: bare = bare[(sg._launcher_inner(sg._plain_words(bare, st, home))[0] or [0])[0]:]
        if len(bare) == len(raws): break
        raws = bare
    if not raws: return None
    word_rows = word_rows[len(word_rows) - len(raws):]
    first = sg._expand_shell_word(raws[0], st, home, 1)
    cmd = os.path.basename((first[0] if first else str(raws[0] or "")).casefold())
    if cmd not in ("find", "echo", "printf", "ls") and cmd not in sg._PIPE_PASS: return None
    if cmd in ("find", "echo", "printf", "ls") and sg._producer_path_words(word_rows, st, home): return word_rows
    return inherited if inherited is not None and cmd in sg._PIPE_PASS else None
def _piped_text(word_rows, st, home):
    """管道前面的 echo/printf 打出来的文字（\\n 算换行）；别的命令的输出算不出来，返回空。"""
    head = sg._plain_words([w for w, _n in (word_rows or [])[:1]], st, home)
    if not head or os.path.basename(head[0]).casefold() not in ("echo", "printf"): return ""
    return " ".join(sg._shell_program_text(x) for x in sg._producer_path_words(word_rows, st, home)).replace("\\n", "\n")
def _track_ln_links(st, words, raws, home):
    if len(words) < 3: return
    sym, positional, end = False, [], False
    for wi, x in enumerate(words[1:], 1):
        if not end and x == "--": end = True; continue
        if not end and x.startswith("--"):
            sym = sym or x == "--symbolic"; continue
        if not end and x.startswith("-") and x != "-":
            sym = sym or "s" in x[1:]
            continue
        positional.append((wi, x))
    if not sym or len(positional) != 2: return
    ti, di = positional[0][0], positional[1][0]
    targets = sg._expand_shell_word(raws[ti], st, home, 8) or []
    dests = sg._expand_shell_word(raws[di], st, home, 8) or []
    made = 0
    for base in st.get("cwds") or []:
        for dv in dests:
            link = sg._tilde_join(dv, base, home)
            if not link: continue
            for tv in targets:
                if len(tv) > 4096 or len(link) > 4096: continue
                if tv == "~": tv = home
                elif tv.startswith("~/"): tv = os.path.join(home, tv[2:].lstrip("/"))
                cur = list(st["links"].get(link) or [])
                if tv not in cur and len(cur) < 8:
                    cur.append(tv); st["links"][link] = tuple(cur); made += 1
                if made >= sg._CRED_LIMIT: return
def _claude_readable_path(p, home):
    readable, _protected, _external = sg._cred_prefixes(home)
    q = os.path.normpath(str(p or "")).casefold()
    return any(q == d or q.startswith(d + os.sep) for d in readable) or sg._gemini_readable_path(p, home)
def _inplace_mutation(cmdword, args):
    if cmdword not in ("sed", "perl"): return False
    for w in args:
        w = str(w or "")
        if w == "--": break
        if w == "--in-place" or w.startswith("--in-place="): return True
        if w.startswith("-") and len(w) > 1 and not w.startswith("--") and ("i" in w[1:]): return True
    return False
def _login_option_indexes(cmdword, args):
    out = set()
    if cmdword not in ("ssh", "scp", "sftp", "rsync"): return out
    i = 0
    while i < len(args):
        w = str(args[i] or "")
        if cmdword == "rsync":
            if w in ("-e", "--rsh"):
                if i + 1 < len(args): out.add(i + 1)
                i += 2; continue
            if w.startswith("--rsh=") or w.startswith("-e") or re.fullmatch(r"-[A-Za-z]+e", w):
                out.add(i); i += 1; continue
        else:
            if w in ("-i", "-F", "-o"):
                if i + 1 < len(args): out.add(i + 1)
                i += 2; continue
            if len(w) > 2 and w[:2] in ("-i", "-F", "-o"):
                out.add(i); i += 1; continue
        i += 1
    return out
def _awk_code_indexes(args):
    """awk 的内嵌程序下标：第一个位置参数，或 -e/--program 的值；-f 指明程序文件时位置参数不是程序。"""
    out, i, end, file_prog, program_seen = set(), 0, False, False, False
    while i < len(args):
        w = str(args[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        if not end and w in ("-e", "--program"):
            if i + 1 < len(args): out.add(i + 1); program_seen = True
            i += 2; continue
        if not end and ((w.startswith("-e") and len(w) > 2) or w.startswith("--program=")):
            out.add(i); program_seen = True; i += 1; continue
        if not end and w in ("-f", "--file"):
            file_prog = True; i += 2; continue
        if not end and ((w.startswith("-f") and len(w) > 2) or w.startswith("--file=")):
            file_prog = True; i += 1; continue
        if not end and w in ("-F", "-v", "--field-separator", "--assign"):
            i += 2; continue
        if not end and w.startswith("-") and w != "-":
            i += 1; continue
        if not program_seen and not file_prog:
            out.add(i); program_seen = True
        i += 1
    return out

def _code_flags(cmdword):
    """解释器带内嵌代码的开关：CRED_CODE_FLAGS 那一个，加上同一个意思的别的写法（node 的 -p 求值后打印，也带着代码）。"""
    flag = sg.CRED_CODE_FLAGS.get(cmdword)
    return ((flag,) if flag else ()) + {"node": ("-pe", "-p", "--eval", "--print"), "perl": ("-E", "-ne", "-pe", "-lne", "-lpe", "-nle", "-ple", "-ane", "-lane", "-nE"), "ruby": ("-ne", "-pe", "-lne"), "php": ("--run",)}.get(cmdword, ())
def _interp_code_indexes(cmdword, args):
    out = set()
    for flag in sg._code_flags(cmdword):
        for i, w in enumerate(args):
            w = str(w or "")
            if w == flag and i + 1 < len(args): out.add(i + 1); i += 2; continue
            if w.startswith(flag) and len(w) > len(flag): out.add(i)
    if cmdword in ("awk", "gawk", "mawk", "nawk"): out.update(sg._awk_code_indexes(args))
    return out

def _command_has_embedded_program(cmdword, words, raws):
    """这条命令是不是带着一段会被再解释的内嵌程序：解释器 -c/-e/-r、awk 程序、sh/bash -c。"""
    if sg._interp_code_indexes(cmdword, raws[1:]): return True
    return cmdword in sg.SHELL_NAMES and sg._shell_c_command_index(words) is not None
