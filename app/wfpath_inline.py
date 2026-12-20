"""wfpath 拆出的内联代码部件：判命令有没有真正执行 python/node/perl/ruby/php 的内联代码或标准输入代码。

Input:  wf（门面全局名字代理）；shell 命令文字
Output:  inline_code_execution 及 _inl_tokenize/_inl_scan 等内联执行判定；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['_inl_tokenize', '_inl_shell_c', '_inl_interp_inline', '_inl_scan', 'inline_code_execution']

def _inl_tokenize(text):
    """带 heredoc 正文剥离的 shell 词法：返回 (词/操作符列表, 命令替换里的内层文字)。heredoc 正文不扫，否则正文里一行 python3 -c 会误当命令。"""
    s = str(text or "")
    toks, subs, buf = [], [], []
    started, pending, heredoc_wait = False, [], None
    i, n = 0, len(s)

    def flush():
        nonlocal buf, started, heredoc_wait
        if started or buf:
            word = "".join(buf)
            toks.append(("w", word))
            if heredoc_wait is not None:
                pending.append((word, heredoc_wait == "<<-"))
                heredoc_wait = None
        buf, started = [], False

    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 < n:
                if s[i + 1] == "\n": i += 2; continue
                buf.append(s[i + 1]); started = True; i += 2; continue
            i += 1; continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0: raise ValueError("unclosed quote")
            buf.append(s[i + 1:j]); started = True; i = j + 1; continue
        if c == "$" and i + 1 < n and s[i + 1] == "'":
            j = i + 2
            while j < n:
                if s[j] == "\\": j += 2; continue
                if s[j] == "'": break
                j += 1
            if j >= n: raise ValueError("unclosed quote")
            buf.append(s[i + 2:j]); started = True; i = j + 1; continue
        if c == '"':
            i += 1; started = True
            while i < n and s[i] != '"':
                if s[i] == "\\" and i + 1 < n:
                    nxt = s[i + 1]
                    if nxt == "\n": i += 2; continue
                    if nxt in '\\"$`': buf.append(nxt); i += 2; continue
                    buf.append("\\"); i += 1; continue
                if s[i] == "$" and i + 1 < n and s[i + 1] == "(":
                    if i + 2 < n and s[i + 2] == "(":
                        depth, j = 2, i + 3
                        while j < n and depth:
                            depth += s[j] == "("; depth -= s[j] == ")"; j += 1
                        if depth: raise ValueError("unclosed arithmetic")
                        buf.append(s[i:j]); i = j; continue
                    inner, j = wf._ind_read_paren(s, i + 2)
                    if inner is None: raise ValueError("unclosed substitution")
                    subs.append(inner); buf.append("__INLSUB__"); i = j; continue
                if s[i] == "`":
                    inner, j = wf._ind_read_tick(s, i + 1)
                    if inner is None: raise ValueError("unclosed backtick")
                    subs.append(inner); buf.append("__INLSUB__"); i = j; continue
                buf.append(s[i]); i += 1
            if i >= n: raise ValueError("unclosed quote")
            i += 1; continue
        if c == "`":
            inner, j = wf._ind_read_tick(s, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); buf.append("__INLSUB__"); started = True; i = j; continue
        if c == "$" and i + 1 < n and s[i + 1] == "(":
            if i + 2 < n and s[i + 2] == "(":
                depth, j = 2, i + 3
                while j < n and depth:
                    depth += s[j] == "("; depth -= s[j] == ")"; j += 1
                if depth: raise ValueError("unclosed arithmetic")
                buf.append(s[i:j]); started = True; i = j; continue
            inner, j = wf._ind_read_paren(s, i + 2)
            if inner is None: raise ValueError("unclosed substitution")
            subs.append(inner); buf.append("__INLSUB__"); started = True; i = j; continue
        if c == "#" and not started:
            j = s.find("\n", i + 1)
            if j < 0: i = n; continue
            i = j; continue
        if c in " \t\r": flush(); i += 1; continue
        if c == "\n":
            flush(); toks.append(("o", "\n")); i += 1
            if pending:
                for term, strip_tabs in pending:
                    while i < n:
                        j = s.find("\n", i)
                        end = n if j < 0 else j
                        line = s[i:end]
                        i = end + 1 if j >= 0 else n
                        if (line.lstrip("\t") if strip_tabs else line) == term: break
                pending.clear()
            continue
        op = next((x for x in wf._INL_OPS if s.startswith(x, i)), None)
        if op:
            if op in wf._INL_REDIR and buf and all(ch.isdigit() for ch in "".join(buf)): buf, started = [], False
            flush(); toks.append(("o", op))
            if op in ("<<", "<<-"): heredoc_wait = op
            i += len(op); continue
        buf.append(c); started = True; i += 1
    flush()
    return toks, subs

def _inl_shell_c(words):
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

def _inl_interp_inline(base, args):
    """解释器调用是不是内联代码：带内联选项，或没有脚本文件参数（含参数 - / 从标准输入读代码）。"""
    if base.startswith("python"):
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if a == "--": return False
            if a == "-": return True
            if a in ("-m", "--module") or a.startswith("-m"): return False
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                if letters[0] in "WXQ":
                    i += 1 if len(letters) > 1 else 2; continue
                for ch in letters:
                    if ch == "c": return True
                    if ch == "m": return False
                i += 1; continue
            return False
        return True
    if base in ("node", "perl", "ruby"):
        val_short = {"node": ("r", "C"), "perl": ("I", "M", "m", "F"), "ruby": ("I", "r", "C", "F", "T")}[base]
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if a == "--": return i + 1 >= len(args)
            if a == "-": return True
            if a.startswith("--"):
                if a in ("--eval", "--print") or a.startswith("--eval=") or a.startswith("--print="): return True
                i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                consumed = False
                for ch in letters:
                    if ch in ("e", "E"): return True
                    if ch in val_short:
                        if len(letters) == 1: i += 2
                        else: i += 1
                        consumed = True; break
                if consumed: continue
                i += 1; continue
            return False
        return True
    if base == "php":
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if a == "--": return i + 1 >= len(args)
            if a == "-": return True
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                if a.startswith("-r"): return True
                if a in ("-c", "-d", "-z"): i += 2; continue
                if a.startswith(("-c", "-d", "-z")): i += 1; continue
                if a.startswith("-f") or a == "-f" or a == "-l": return False
                i += 1; continue
            return False
        return True
    return False

def _inl_scan(text, depth=0):
    if depth > 8: return False
    try:
        toks, subs = wf._inl_tokenize(wf.decode_ansi_c_quotes(text))
    except (ValueError, RecursionError):
        return True   # 切不开按内联处理（调用方只在提到受保护程序名时用）
    for inner in subs:
        if wf._inl_scan(inner, depth + 1): return True
    segments, words, skip = [], [], False
    for kind, val in toks:
        if kind == "o":
            if val in wf._INL_REDIR:
                skip = True
            else:
                if words: segments.append(words)
                words, skip = [], False
            continue
        if skip:
            skip = False; continue
        words.append(val)
    if words: segments.append(words)
    for words in segments:
        w = list(words)
        for _ in range(8):
            if not w: break
            w = wf._ind_strip(w)
            if not w: break
            if len(w) == 1 and " " in str(w[0]):
                try: parts = shlex.split(str(w[0]))
                except ValueError: return True
                if parts: w = parts; continue
            base = os.path.basename(str(w[0] or ""))
            if base in wf.SHELL_NAMES:
                script = wf._inl_shell_c(w)
                if script is not None and wf._inl_scan(script, depth + 1): return True
                break
            if base == "eval":
                script = " ".join(str(x) for x in w[1:])
                if script and wf._inl_scan(script, depth + 1): return True
                break
            if wf._INL_INTERP.match(base):
                if wf._inl_interp_inline(base, [str(x) for x in w[1:]]): return True
                break
            break
    return False

def inline_code_execution(cmd):
    """整条命令里有没有真正执行内联代码的解释器（python/node/perl/ruby/php 带 -c/-e/-E/-r 或从标准输入读代码）。
    递归解包 shell -c、eval、env/sudo/xargs/busybox 等包装；普通命令参数里提到解释器不算。heredoc 正文先按语法剥掉再判。"""
    return wf._inl_scan(cmd, 0)
