"""wfpath 拆出的 heredoc 与 shell 词法部件：剥 heredoc 正文、注释和重定向解析、通道命令判定。

Input:  wf（门面全局名字代理）；Bash 命令文字
Output:  cut_heredocs / decode_ansi_c_quotes / shell_probe_text / control_cmd 和写目标用的 shell 词法；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['_stdin_runs_code', '_shell_comment_at', '_without_shell_comment', '_text_sink', 'cut_heredocs', '_decode_ansi_c_body', 'decode_ansi_c_quotes', 'shell_probe_text', '_ctrl_line', 'control_cmd', '_rx_hit', '_shell_tokens_for_writes', '_heredoc_rows', '_write_tokens_segments']

def _stdin_runs_code(head):
    """剥掉正文之后的命令文字里，有没有拿标准输入当程序跑的命令（_STDIN_SHELL，没带脚本的 _STDIN_INTERP；点号只在命令位置上算 source）。
    切不开（引号没配对）按有算。"""
    try:
        lx = shlex.shlex(head, posix=True, punctuation_chars=True); lx.whitespace_split = True
        toks = list(lx)
    except ValueError: return True
    for k, t in enumerate(toks):
        n = os.path.basename(t)
        if n in wf._STDIN_SHELL or (n == "." and (k == 0 or set(toks[k - 1]) <= set("();&|<>"))) or (wf._STDIN_INTERP.match(n) and (k + 1 == len(toks) or toks[k + 1].startswith("-"))): return True
    return False

def _shell_comment_at(line, word=False):
    """一行里第一个 shell 注释 # 的下标；没有返回 -1。# 只在词首算：引号、反引号、$(…) 里的不算，x#y 里的也不算。
    只扫一行，给 heredoc 操作符后面那截用；初始 word 为真表示这截紧接在一个词后面（空白之后出现的 # 仍是词首）。"""
    q, esc_ok, tick = "", True, False
    sub = arith = param = 0
    j = 0
    while j < len(line):
        c = line[j]
        if c == "\\" and esc_ok:
            if j + 1 < len(line): word = True
            j += 2; continue
        if q:
            if c == q: q, esc_ok = "", True
            j += 1; continue
        if c == "`":
            tick = not tick; word = True
            j += 1; continue
        if tick: j += 1; continue
        if arith:
            if line.startswith("))", j): arith -= 1; j += 2; continue
            j += 1; continue
        ansi = line.startswith("$'", j)
        if c in "'\"" or ansi:
            q = "'" if ansi else c; esc_ok = q != "'" or ansi
            word = True
            j += 2 if ansi else 1; continue
        if line.startswith("$((", j): arith += 1; word = True; j += 3; continue
        if line.startswith("((", j): arith += 1; word = True; j += 2; continue
        if line.startswith("${", j): param += 1; word = True; j += 2; continue
        if line.startswith("$(", j) or (c in "<>" and line.startswith(c + "(", j)): sub += 1; word = False; j += 2; continue   # 替换内部重新从命令位置起算词首
        if c == ")" and sub: sub -= 1; word = True; j += 1; continue   # 整个替换是外层命令的一个词
        if c == "}" and param: param -= 1; j += 1; continue
        if c in " \t\r": word = False
        elif c == "#" and not word: return j
        elif c in ";&|()<>": word = False
        else: word = True
        j += 1
    return -1

def _without_shell_comment(line, word=False):
    """去掉一行里词首 # 开始的注释。注释本身不执行，里面的管道、分号和 << 都不是 shell 语法。"""
    k = wf._shell_comment_at(line, word)
    return line[:k] if k >= 0 else line

def _text_sink(prefix, rest):
    """一个 heredoc 交给的命令（操作符所在的那一段：前面到上一个分隔符、后面到下一个分隔符）是不是收文字的命令。"""
    rest = wf._without_shell_comment(rest, word=True)   # rest 紧接结束标记那个词；空白后的 # 是注释，注释里的 |/;/<< 不算语法
    before, after = wf._SEP.split(prefix)[-1], wf._SEP.split(rest)[0]
    seg = re.sub(r"[ \t]+", " ", before + " " + after).strip()
    if wf._FILE_SINK.fullmatch(seg): return not re.match(r"[^|&;]*\|(?!\|)", rest)   # 写进文件，后面不接管道
    seg = re.sub(r"(?:^|\s)\d*(?:>>?|&>)&?\s*[^\s<>|&;$`]+", "", seg).strip()   # 通道命令、提交说明的输出重定向（>> /dev/null、2>&1）不改变正文交给谁
    piped = bool(re.match(r"[^|&;]*\|(?!\|)", rest))
    m = wf._CTRL_HEAD.fullmatch(seg)
    unq = lambda w: w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w
    if m and os.path.basename(unq(m.group(2))) == "tasks.py": return True
    if wf._GIT_MSG.fullmatch(seg): return True
    return bool(wf._FILE_SINK.fullmatch(seg)) and not piped

def cut_heredocs(s):
    """把一条命令文字切成 (要判的命令文字, 各个 heredoc 的正文)。只认引号外面的 << 和 <<-，结束标记是不加引号或整体引号包住的一个词；
    先按 bash 语义认注释（# 只在词首算，引号里的不算）：注释里的 << 不是操作符，注释本身从要判的命令文字里去掉，后面的行照常当命令判。
    标记那一行之后到独占一行的结束标记（只有 <<- 能在前面带制表符）是正文，从命令文字里拿掉，<<结束标记 换成一个空格——结束标记之后接的命令留在命令文字里照判。
    下面几种整段不切、原样返回 (原文, [])，调用方按切不开处理（正文照旧当命令判）：没有结束标记的；一行带两个以上 heredoc 的；
    结束标记没加引号而正文里有 $ 或反引号的（bash 会展开，$(cat 私密路径) 是真读）；操作符那一行到行尾还有没闭合的引号、反引号、${…、$((…，或者以反斜杠收尾的，
    以及操作符之后新开、到行尾还没闭合的 $(…)、<(…)、>(…) 的（bash 先把这些读完才轮到正文，中间的行是真的命令；操作符之前就开着的不管：
    echo $(cat <<'EOF' 这种正文紧接着来）；正文是交给拿标准输入当程序跑的命令的（_stdin_runs_code）。
    引号、反引号、${…、$((… 可以跨行：多行引号串里的 << 不是 heredoc。
    hooks/ 下看 Bash 命令行的护栏（hook_failclosed.heredoc_free）、隐私钩子认通道命令（control_cmd）和判路径规则（private_hit）、agents.py 的 agy 配置目录护栏
    都用这一份：正文是交给程序的话（交回、进展、提交说明），里面提到 claude、配置目录、私密路径不是在做它。"""
    s = str(s or "")
    if "<<" not in s and "#" not in s: return s, []   # 没有 heredoc 也没有注释：原样返回，不做逐字符扫描
    lines, out, bodies, i = s.split("\n"), [], [], 0
    q, esc_ok = "", True
    sub = tick = arith = param = 0   # 没闭合的 $(、<(、>(（命令替换、进程替换）；在反引号里；在 ((…)) 里；在 ${…} 里的层数
    while i < len(lines):
        line, buf, skip, j, cut, cont, sub0 = lines[i], [], i + 1, 0, 0, False, 0
        word = bool(q or tick or arith or param)   # 换行在外层和命令替换里都是分隔符；跨行的引号/参数/算术展开里仍是同一团语法
        while j < len(line):
            c = line[j]
            if c == "\\" and esc_ok:
                cont = j + 1 == len(line)
                if not cont: word = True
                buf.append(line[j:j + 2]); j += 2; continue
            if q:
                if c == q: q, esc_ok = "", True
                buf.append(c); j += 1; continue
            if c == "`":
                word = True
                tick = not tick; buf.append(c); j += 1; continue
            if tick: buf.append(c); j += 1; continue
            if arith:   # 算术展开到 )) 为止，里面的引号、反引号、<< 都不算
                if line.startswith("))", j): arith -= 1; buf.append("))"); j += 2; continue
                buf.append(c); j += 1; continue
            if c in " \t\r": word = False; buf.append(c); j += 1; continue
            if c == "#" and not word: break   # 词首的 # 到行尾都是注释：注释里的 << 不是 heredoc 操作符（命令替换里面的词法也按这个算）
            ansi = line.startswith("$'", j)
            if c in "'\"" or ansi:
                q = "'" if ansi else c; esc_ok = q != "'" or ansi   # 单引号里反斜杠不转义，$'…' 里转义
                word = True
                buf.append("$'" if ansi else c); j += 2 if ansi else 1; continue
            if line.startswith("$((", j): arith += 1; word = True; buf.append("$(("); j += 3; continue   # 算术展开：里面的 << 不是 heredoc
            if line.startswith("((", j): arith += 1; word = True; buf.append("(("); j += 2; continue
            if line.startswith("${", j): param += 1; word = True; buf.append("${"); j += 2; continue
            if line.startswith("$(", j) or (c in "<>" and line.startswith(c + "(", j)): sub += 1; word = False; buf.append(line[j:j + 2]); j += 2; continue   # 替换内部重新从命令位置起算词首
            if c == ")" and sub: sub -= 1; word = True; buf.append(c); j += 1; continue   # 整个替换是外层命令的一个词
            if c == "}" and param: param -= 1; buf.append(c); j += 1; continue
            if line.startswith("<<<", j): buf.append("<<<"); word = True; j += 3; continue   # here-string，不是 heredoc
            m = wf._HEREDOC.match(line, j) if line.startswith("<<", j) else None
            if m:
                if cut: return s, []
                sub0 = sub
                term, dash, k = m.group(2), line[j + 2] == "-", i + 1
                while k < len(lines) and (lines[k].lstrip("\t") if dash else lines[k]) != term: k += 1
                if k == len(lines) or (not m.group(1) and any(ch in l for l in lines[i + 1:k] for ch in "$`")): return s, []
                if not wf._text_sink("".join(buf), line[m.end():]): return s, []   # 交给的不是收文字的命令：整段照判
                bodies.append("\n".join(lines[i + 1:k])); skip = k + 1
                cut, j, word = cut + 1, m.end(), True; buf.append(" "); continue
            if c in ";&|()<>": word = False
            else: word = True
            buf.append(c); j += 1
        if cut and (q or tick or arith or param or cont or sub != sub0): return s, []
        out.append("".join(buf)); i = skip
    head = "\n".join(out)
    return (s, []) if bodies and wf._stdin_runs_code(head) else (head, bodies)

def _decode_ansi_c_body(body):
    """$'…' 里的 ANSI-C 转义解码（shell_probe_text / decode_ansi_c_quotes 共用这一份）。"""
    s, out, i, n = str(body or ""), [], 0, len(str(body or ""))
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
              "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            e = s[i + 1]
            if e in simple: out.append(simple[e]); i += 2; continue
            if e == "x":
                j = i + 2
                while j < n and j < i + 4 and s[j] in "0123456789abcdefABCDEF": j += 1
                if j > i + 2: out.append(chr(int(s[i + 2:j], 16))); i = j; continue
            if e in "uU":
                width = 4 if e == "u" else 8
                hexs = s[i + 2:i + 2 + width]
                if len(hexs) == width and all(ch in "0123456789abcdefABCDEF" for ch in hexs):
                    cp = int(hexs, 16)
                    if cp <= 0x10ffff: out.append(chr(cp)); i += 2 + width; continue
            if e in "01234567":
                j = i + 1
                while j < n and j < i + 4 and s[j] in "01234567": j += 1
                out.append(chr(int(s[i + 1:j], 8))); i = j; continue
            out.append(e); i += 2; continue
        out.append(s[i]); i += 1
    return "".join(out)

def decode_ansi_c_quotes(cmd):
    """把 Bash ANSI-C 引号 $'…'（只在引号外，与 Bash 语义一致）解码后替换成 shlex.quote(decoded)。
    单引号/双引号里的不算（双引号只跳过 \" / \\）；相邻拼接（$'\\x67'it → 'g'it）交给后续 shell 词法自然合成一个词；
    $' 未闭合原样保留，交后续词法按切不开失败关闭。"""
    s, out, i, n = str(cmd or ""), [], 0, len(str(cmd or ""))
    quote = ""
    while i < n:
        c = s[i]
        if quote == "'":
            out.append(c); i += 1
            if c == "'": quote = ""
            continue
        if quote == '"':
            if c == "\\" and i + 1 < n and s[i + 1] in ('"', "\\"):
                out.append(s[i:i + 2]); i += 2; continue
            out.append(c); i += 1
            if c == '"': quote = ""
            continue
        if c == "\\" and i + 1 < n:
            out.append(s[i:i + 2]); i += 2; continue
        if c in ("'", '"'):
            quote = c; out.append(c); i += 1; continue
        if c == "$" and i + 1 < n and s[i + 1] == "'":
            j = i + 2
            while j < n:
                if s[j] == "\\":
                    j += 2 if j + 1 < n else 1
                    continue
                if s[j] == "'": break
                j += 1
            if j >= n:
                out.append(s[i:]); break
            out.append(shlex.quote(wf._decode_ansi_c_body(s[i + 2:j])))
            i = j + 1; continue
        out.append(c); i += 1
    return "".join(out)

def shell_probe_text(cmd):
    """早退门的 shell 粗归一化：去掉引号拼接和反斜杠转义（保留被转义字符），解出 $'…' 的 ANSI-C 转义。
    只用来决定要不要完整扫（宁可多扫不早退），不代表真实执行语义；g''it / g\\it / x''args / w''ecom-cli 等都还原成连续词。"""
    s = str(cmd or "")
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n:
            if s[i + 1] == "\n": i += 2; continue
            if s[i + 1] == "\r" and i + 2 < n and s[i + 2] == "\n": i += 3; continue
            out.append(s[i + 1]); i += 2; continue
        if c == "$" and i + 1 < n and s[i + 1] == "'":
            j = i + 2
            while j < n:
                if s[j] == "\\":
                    j += 2 if j + 1 < n else 1
                    continue
                if s[j] == "'": break
                j += 1
            out.append(wf._decode_ansi_c_body(s[i + 2:j]))
            i = j + 1 if j < n else n
            continue
        if c in ("'", '"'): i += 1; continue
        out.append(c); i += 1
    return "".join(out)

def _ctrl_line(line, ops, base, tasks_py):
    """一行是不是本实例 tasks.py 的一条通道命令。是就返回 (heredoc 的结束标记或 "", 是不是 <<-, 结束标记加没加引号, 这行之后 shell 所在的目录)，不是返回 None。"""
    m = wf._CTRL_HEAD.fullmatch(line)
    if not m or m.group(3) not in ops: return None
    unq = lambda w: w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w
    if m.group(1): base = os.path.join(base, os.path.expanduser(unq(m.group(1))))   # cd 之后的相对路径按新目录算
    p = os.path.expanduser(unq(m.group(2)))
    if os.path.basename(p) != "tasks.py" or os.path.realpath(os.path.join(base, p)) != os.path.realpath(tasks_py): return None
    return m.group(7) or "", bool(m.group(5)), m.group(6) or "", base

def control_cmd(ops, cmd, base, tasks_py):
    """cmd 是不是只由本实例 tasks.py 的通道命令组成（ops 是放行的子命令）：每条可以带前面的 cd … &&，cd 之后的相对路径按 base 算；
    参数都是普通单词（词首不是 #）或不含 $ ` \\ 的引号串，词之间只有空格和制表符，不许接别的命令、管道、替换、重定向。只有一条时引号串里可以换行。
    标准输入用 heredoc 交的也算（<<EOF、<<'EOF'、<<"EOF"、<<-）：结束标记之前是交给服务的正文，不是命令，也不是在读路径，里面的文字不判；
    结束标记得独占一行（只有 <<- 能在前面带制表符），后面要么没了、要么还是通道命令，别的都不算。结束标记没加引号时 bash 会展开正文里的 $ 和反引号
    （$(cat 私密路径) 是真读）：这种正文里一出现 $ 或反引号就不算通道命令，整条照旧按路径规则判。
    哪些 heredoc 的正文能当文字（上面这几条，加上“正文不是交给拿标准输入当程序跑的命令”）由 cut_heredocs 一份判：切得开的，切完只剩命令行，逐行认通道命令；
    切不开的，原文逐行认，带 heredoc 操作符的行不算。
    hooks/private_guard.py 放行、失败回执的服务注（tasks_run.private_denied）分清是谁拦的，两边共用这一份。tasks_py 是本实例 tasks.py 的路径。"""
    text = (cmd or "").strip()
    if "tasks.py" not in text: return False   # 通道命令一定带本实例 tasks.py 字面
    whole = wf._CTRL_HEAD.fullmatch(text) if text else None
    if whole and not whole.group(7): return wf._ctrl_line(text, ops, base, tasks_py) is not None   # 不带 heredoc 的一条：引号串里的换行是参数内容
    head, bodies = wf.cut_heredocs(text)
    lines, i, n = head.split("\n"), 0, 0
    while i < len(lines):
        if not lines[i].strip(): i += 1; continue
        r = wf._ctrl_line(lines[i].strip() if bodies else lines[i], ops, base, tasks_py)   # 切过的行里 <<结束标记 换成了一个空格
        if r is None: return False   # 引号切不开、接了别的命令、重定向：都不算
        (term, dash, quoted, base), n, i = r, n + 1, i + 1
        if bodies:   # 正文已经切掉：命令行上不该再留 heredoc 操作符，留着的（认不出的写法）不算
            if term: return False
            continue
        if not term: continue
        body = []
        while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != term: body.append(lines[i]); i += 1
        if i == len(lines): return False   # 没有结束标记：不认
        i += 1
        if not quoted and any(c in l for l in body for c in "$`"): return False
    return n > 0

def _rx_hit(p, text):
    try: return bool(re.search(p, text))
    except re.error: return True   # 配置里的正则写错了：钩子见什么都拦，照拦下的算

def _shell_tokens_for_writes(text):
    """写目标扫描用的 shell 词法：引号/转义按 POSIX 规则去掉，重定向连同前置数字合成一个词（>|、&>>、&>、2>、2>& 等），
    操作符和重定向分隔成词；引号没闭合或反斜杠没收尾抛 ValueError。"""
    s = str(text or "").replace("\r\n", "\n")
    toks, cur, started, i, n = [], [], False, 0, len(s)

    def flush():
        nonlocal cur, started
        if started:
            toks.append("".join(cur)); cur, started = [], False

    def quoted(q):
        nonlocal i
        i += 1
        while i < n:
            c = s[i]
            if c == q: i += 1; return
            if q == '"' and c == "\\" and i + 1 < n:
                nx = s[i + 1]
                if nx in '\\"$`': cur.append(nx); i += 2; continue
                if nx == "\n": i += 2; continue
                cur.append(c); i += 1; continue
            cur.append(c); i += 1
        raise ValueError("unclosed quote")

    OPS = ("&>>", "&>", ";;", "&&", "||", "|&", "<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<", "|", ";", "&", "(", ")")
    while i < n:
        c = s[i]
        if c in " \t\r": flush(); i += 1; continue
        if c == "\n": flush(); toks.append(";"); i += 1; continue
        if not started and c.isdigit():
            j = i
            while j < n and s[j].isdigit(): j += 1
            if j < n and s[j] in "<>":
                op = next((o for o in OPS if o[0] in "<>" and s.startswith(o, j)), "")
                if op:
                    toks.append(s[i:j] + op); i = j + len(op); continue
        if c in ";|&<>()":
            flush()
            op = next((o for o in OPS if s.startswith(o, i)), "")
            if not op: raise ValueError("unknown shell operator")
            toks.append(op); i += len(op); continue
        if c in ("'", '"'):
            started = True; quoted(c); continue
        if c == "\\":
            if i + 1 >= n: raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            cur.append(s[i + 1]); started = True; i += 2; continue
        cur.append(c); started = True; i += 1
    flush()
    return toks

def _heredoc_rows(text):
    """扫出 text 里每个 heredoc 的行位置和正文：[(行下标, 操作符起, 操作符止, 那一行, 正文, 加没加引号, 结束标记行, 是不是 <<-)]。"""
    lines = str(text or "").split("\n")
    rows, i = [], 0
    while i < len(lines):
        line = lines[i]
        ms = list(wf._HEREDOC.finditer(line)) if "<<" in line else []
        if not ms:
            i += 1; continue
        at, progressed = i + 1, False
        for m in ms:
            dash = line[m.start():m.end()].startswith("<<-")
            term = m.group(2)
            j = at
            while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != term: j += 1
            if j >= len(lines): return rows
            rows.append((i, m.start(), m.end(), line, "\n".join(lines[at:j]), bool(m.group(1)), j, dash))
            at, progressed = j + 1, True
        i = at if progressed else i + 1
    return rows

def _write_tokens_segments(toks):
    """把写目标词法切出的词按分隔符/管道切成段（丢掉重定向标记本身，保留目标作为参数之外的东西）。"""
    SEP = (";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}")
    REDIR = re.compile(r"^(?:\d+)?(&>>|&>|>>|>\||<>|>&|<<<|<<-|<<|<&|>|<)$")
    segs, cur, i = [], [], 0
    while i < len(toks):
        t = toks[i]
        if t in SEP:
            if cur: segs.append(cur); cur = []
            i += 1; continue
        if REDIR.match(t):
            i += 2 if i + 1 < len(toks) and toks[i + 1] not in SEP else 1
            continue
        cur.append(t); i += 1
    if cur: segs.append(cur)
    return segs
