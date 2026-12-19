#!/usr/bin/env python3
"""shell 词法、命令拆解与引号还原。

Input:  shell 命令文字/词列
Output: 词列、分段、命令头与切不开的异常
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    '_scan_arith', '_skip_heredoc_body', '_scan_dollar_sub', '_scan_backtick',
    '_extract_substitutions', '_scan_quote', '_ansi_cooked', '_scan_parameter',
    '_lex_shell', 'shell_words_recursive', 'simple_echo_or_printf', '_prefix_parts',
    '_command_word_is', 'strict_shell_rule_match', '_ASSIGN_WORD', '_skip_assignments',
    '_strip_control', '_shell_c_command_index', '_option_end', '_launcher_inner',
    '_command_word_variants', '_command_line_parts', 'shell_word_segments', 'shell_segments',
    '_part_heads', 'shell_command_heads', '_spec_parts', 'simple_shell_words',
)

def _scan_arith(s, start):
    """扫算术展开 $(( … ))：从 start 处的 $(( 开始，返回 (内部表达式, 结束下标)；括号配不平返回 None。
    算术表达式里的普通括号按层数配对，结尾是第 0 层上的 ))，不把其中的 (( 当子命令解析。"""
    depth, j = 0, start + 3
    while j < len(s):
        c = s[j]
        if c == "\\": j += 2; continue
        if c == "(": depth += 1; j += 1; continue
        if c == ")":
            if depth == 0:
                if j + 1 < len(s) and s[j + 1] == ")": return s[start + 3:j], j + 2
                return None
            depth -= 1; j += 1; continue
        j += 1
    return None

def _skip_heredoc_body(s, j):
    """j 指向 << 操作符：跳过整段 heredoc 正文（行首到结束标记行尾），返回结束标记之后的扫描位置；没有结束标记返回 None。"""
    m = sg._HEREDOC_OP.match(s, j)
    if not m: return None
    dash, term = m.group(1), m.group(3) or m.group(5)
    nl = s.find("\n", m.end())
    if nl < 0: return None
    k = nl + 1
    while k <= len(s):
        e = s.find("\n", k)
        line = s[k:] if e < 0 else s[k:e]
        if (line.lstrip("\t") if dash else line) == term: return len(s) if e < 0 else e + 1
        if e < 0: return None
        k = e + 1
    return None
def _scan_dollar_sub(s, start):
    depth, quote, esc, j = 1, "", False, start + 2
    while j < len(s):
        c = s[j]
        if esc:
            esc = False; j += 1; continue
        if c == "\\" and quote != "'":
            esc = True; j += 1; continue
        if quote:
            if c == quote: quote = ""
            j += 1; continue
        if c in ("'", '"'):
            quote = c; j += 1; continue
        if s.startswith("$((", j):
            r = sg._scan_arith(s, j)
            if not r: return None
            _inner, j = r; continue
        if s.startswith("<<", j) and not s.startswith("<<<", j):
            nxt = sg._skip_heredoc_body(s, j)
            if nxt is None: return None
            j = nxt; continue
        if c == "(": depth += 1; j += 1; continue
        if c == ")":
            depth -= 1
            if depth == 0: return s[start + 2:j], j + 1
            j += 1; continue
        j += 1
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
        r = sg._scan_dollar_sub(s, i) if c == "$" else sg._scan_backtick(s, i)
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

def _lex_shell(cmd, segs=None, split_redirs=True, quoted=None):
    """把一条 shell 文本拆成词。返回 (本层词, 分隔符, 引号/替换里的文本, 有没有命令替换)；只取词形，不执行。
    segs 给了列表时，另外按分隔符（换行、; & |、括号、词首的 # 注释）把词分段追加进去。split_redirs 为真时重定向也分段
    （每段第一个词可能是重定向后的路径，凭据护栏用）；为假时重定向符留在本段词里，命令护卫按执行顺序判。
    quoted 给了列表时，每个词另交一条等长的标记（引号里、反斜杠转义来的字符是 q，裸的是 .）：shell 还会不会展开这个词要看它。"""
    s, words, ops, nested, cur, qcur, i = str(cmd or ""), [], [], [], [], [], 0
    started, substitution = False, False
    mark = [0]   # segs 用：当前段在 words 里的起点

    def put(ch, from_quote):
        cur.append(ch); qcur.append("q" if from_quote else ".")

    def endword():
        nonlocal cur, qcur, started
        if started:
            words.append("".join(cur))
            if quoted is not None: quoted.append("".join(qcur))
        cur, qcur, started = [], [], False

    def endseg():
        endword()
        if segs is not None and len(words) > mark[0]: segs.append(words[mark[0]:])
        mark[0] = len(words)

    while i < len(s):
        c = s[i]
        if c in " \t\r": endword(); i += 1; continue
        if c == "\n": endseg(); ops.append(";"); i += 1; continue
        if c == "#" and not started:
            endseg(); j = s.find("\n", i + 1); i = len(s) if j < 0 else j; continue
        if c in ";&|(){}":
            endseg(); ops.append(c); i += 1; continue
        if c in "<>":
            process_sub = i + 1 < len(s) and s[i + 1] == "("
            if split_redirs: endseg()
            else:
                endword()
                if not process_sub: put(c, False); started = True
            ops.append(c)
            if process_sub:
                r = sg._scan_dollar_sub(s, i)   # <(...) / >(...) 和 $(...) 的括号形状相同
                if not r: raise ValueError("unclosed process substitution")
                inner, i = r; nested.append(inner); substitution = True; continue
            i += 1; continue
        if c == "\\":
            if i + 1 >= len(s): raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            put(s[i + 1], True); started = True; i += 2; continue
        if c in ("'", '"') or (c == "$" and i + 1 < len(s) and s[i + 1] in ("'", '"')):
            ansi, qpos = c == "$" and s[i + 1] == "'", i + 1 if c == "$" else i
            r = sg._scan_quote(s, qpos)
            if not r: raise ValueError("unclosed quote")
            raw, cooked, end, qsub = r
            if ansi:
                cooked = sg._ansi_cooked(raw); nested.append(cooked)
            nested.append(raw)
            for ch in cooked: put(ch, True)
            started = True; substitution = substitution or qsub; i = end; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            r = sg._scan_dollar_sub(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; nested.append(inner); put("\0", True); started = True; substitution = True; continue
        if c == "`":
            r = sg._scan_backtick(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; nested.append(inner); put("\0", True); started = True; substitution = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "{":
            r = sg._scan_parameter(s, i)
            if not r: raise ValueError("unclosed parameter expansion")
            inner, i = r; nested.append(inner); put("\0", True); started = True; substitution = True; continue
        put(c, False); started = True; i += 1
    endseg()
    return words, ops, nested, substitution

def shell_words_recursive(cmd, depth=0):
    """整层命令的词；引号里的内容按 shell 文本再拆一遍，替换里的命令也递归拆。"""
    if depth > 8: raise ValueError("shell quoting is nested too deeply")
    words, ops, nested, substitution = sg._lex_shell(cmd)
    out = list(words)
    for text in nested:
        if text: out.extend(sg.shell_words_recursive(text, depth + 1)[0])
    return out, ops, substitution

def simple_echo_or_printf(cmd):
    """整条命令是不是只有 echo/printf 和它的重定向：没有管道、分号、子命令或替换。切不开时报错，由调用方按命中处理。"""
    words, ops, _nested, substitution = sg._lex_shell(cmd)
    if substitution or any(c not in "<>" for c in ops): return False
    return bool(words) and words[0] in ("echo", "printf")

def _prefix_parts(prefix):
    try: return shlex.split(prefix)
    except ValueError: return [x for x in prefix.split() if x]

def _command_word_is(word, prefix):
    return bool(prefix) and (word == prefix or word.endswith("/" + prefix))

def strict_shell_rule_match(spec, cmd):
    """非 Claude harness 的 shell 前缀规则：整条命令拆词后任何位置命中都算；简单 echo/printf 是唯一例外。"""
    if not spec.endswith(":*"): return sg.shell_rule_match(spec, cmd)
    prefix = spec[:-2]
    try:
        simple = sg.simple_echo_or_printf(cmd)
        words, _ops, _substitution = sg.shell_words_recursive(cmd)
    except ValueError: return True   # 切不开时 shell 拒绝规则按命中处理：失败关闭
    if simple: return False
    parts = sg._prefix_parts(prefix)
    if not parts: return False
    if len(parts) == 1: return any(sg._command_word_is(x, parts[0]) for x in words)
    n = len(parts)
    return any(sg._command_word_is(words[i], parts[0]) and words[i + 1:i + n] == parts[1:] for i in range(0, len(words) - n + 1))

_ASSIGN_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")

def _skip_assignments(words):
    i = 0
    while i < len(words) and sg._ASSIGN_WORD.match(words[i] or ""): i += 1
    return i

def _strip_control(words):
    w = list(words)
    while w and w[0] in ("then", "do", "else", "elif", "if", "while", "until", "!"): w = w[1:]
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
        if assignments and sg._ASSIGN_WORD.match(x): i += 1; continue
        break
    return i

def _launcher_inner(words):
    """会另外起一条命令的常用外壳和前置程序。返回候选下标和要递归拆的命令串；调用方递归剥到剥不动为止。"""
    if not words: return [], []
    cmd, idx, nested = os.path.basename(words[0]), [], []

    def add(i):
        if 0 <= i < len(words) and i not in idx: idx.append(i)

    if cmd in ("nohup", "command", "builtin", "setsid"):
        add(sg._option_end(words))
    elif cmd == "exec":
        add(sg._option_end(words, takes=("-a",)))
    elif cmd == "time":
        add(sg._option_end(words, takes=("-o", "-f", "--output", "--format")))
    elif cmd == "nice":
        add(sg._option_end(words, takes=("-n", "--adjustment")))
    elif cmd == "ionice":
        add(sg._option_end(words, takes=("-c", "-n", "-p", "-P", "-u", "--class", "--classdata", "--pid", "--pgid", "--uid")))
    elif cmd == "stdbuf":
        add(sg._option_end(words, takes=("-i", "-o", "-e", "--input", "--output", "--error")))
    elif cmd == "timeout":
        i = sg._option_end(words, takes=("-k", "--kill-after", "-s", "--signal"))
        if i < len(words): i += 1
        add(i)
    elif cmd == "chrt":
        i = sg._option_end(words, takes=("-T", "-P", "-D", "--sched-runtime", "--sched-period", "--sched-deadline"))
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
        add(sg._option_end(words, takes=takes, assignments=True))
    elif cmd == "xargs":
        takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s",
                 "--arg-file", "--delimiter", "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
        add(sg._option_end(words, takes=takes))
    elif cmd == "env":
        takes = ("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0")
        add(sg._option_end(words, takes=takes, assignments=True, dash_option=True))
        for i, x in enumerate(words[1:], 1):
            if x in ("-S", "--split-string") and i + 1 < len(words): nested.append(words[i + 1])
            elif x.startswith("-S") and len(x) > 2: nested.append(x[2:])
            elif x.startswith("--split-string="): nested.append(x.split("=", 1)[1])
    elif cmd == "systemd-run":
        takes = ("-H", "-M", "-u", "-p", "-E", "--host", "--machine", "--unit", "--property", "--description", "--slice", "--service-type",
                 "--uid", "--gid", "--nice", "--working-directory", "--setenv", "--path-property", "--socket-property", "--expand-environment",
                 "--timer-property", "--on-active", "--on-boot", "--on-startup", "--on-unit-active", "--on-unit-inactive", "--on-calendar", "--watchdog")
        add(sg._option_end(words, takes=takes))
    elif cmd == "find":
        for i, x in enumerate(words[1:], 1):
            if x in ("-exec", "-execdir"): add(i + 1)
    elif cmd == "ssh":
        takes = ("-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-R", "-S", "-W", "-w")
        i = sg._option_end(words, takes=takes)
        if i < len(words):
            add(i + 1)
            if i + 1 < len(words): nested.append(" ".join(words[i + 1:]))
    elif cmd == "busybox":
        add(1)
    elif cmd in sg.SHELL_NAMES:
        k = sg._shell_c_command_index(words)
        if k is not None and k < len(words): nested.append(words[k])
    elif cmd == "eval" and len(words) > 1:
        raw = " ".join(words[1:])
        nested.append(raw)
        grouped = " ".join(shlex.quote(x) if any(c.isspace() for c in x) else x for x in words[1:])
        if grouped != raw: nested.append(grouped)
        idx.append(1)
    elif cmd not in sg._NON_SHELL_C:
        k = sg._shell_c_command_index(words)
        if k is not None and k < len(words): nested.append(words[k])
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
        idx, inner = sg._launcher_inner(words)
        nested.extend(inner)
        for k in idx:
            rest = words[k:]
            if add(rest): launchers(rest, depth + 1)

    if not part: return out, nested
    add(part)
    w = sg._strip_control(part)
    if w != part: add(w)
    launchers(w)
    i = sg._skip_assignments(w)
    if i:
        add(w[i:]); launchers(w[i:])
    return out, nested

def _command_line_parts(cmd):
    """shell 文本本层按真正的命令分隔切成词列：用 _lex_shell 的同一份词法，# 只在词首是注释，重定向不冒充新命令。"""
    parts = []
    sg._lex_shell(cmd, parts, split_redirs=False)
    return parts

def shell_word_segments(cmd, depth=0):
    """shell 命令拆成候选命令词列。命令替换、sh -c 和 eval 的字面参数递归拆；切不开时报错，由调用方按命中处理。"""
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, substitutions = sg._extract_substitutions(sg._proc_sub_as_cmdsub(cmd))
    parts = sg._command_line_parts(masked)
    out, seen = [], set()

    def add(words):
        key = tuple(words)
        if words and key not in seen:
            seen.add(key); out.append(words)

    for part in parts:
        variants, nested = sg._command_word_variants(part)
        for words in variants: add(words)
        for text in nested + substitutions:
            for x in sg.shell_word_segments(text, depth + 1): add(x)
        substitutions = []
    return out

def shell_segments(cmd, depth=0):
    """shell 命令拆成候选命令头。命令替换、sh -c 和 eval 的字面参数递归拆；切不开时报错，由调用方按命中处理。"""
    out = []
    for words in sg.shell_word_segments(cmd, depth):
        text = " ".join(words).strip()
        if text and text not in out: out.append(text)
    return out

def _part_heads(part, depth, out, laundered=False):
    """一段命令里真正执行的命令词列，追加进 out：去掉保留字和赋值前缀，会再起命令的外壳程序（sudo、env、xargs、find -exec 这些）换成它们起的
    那几条（一段里带起几条就列几条），递归到剥不动为止；sh -c、eval 的字面参数按命令再拆。
    每条是 (词列, 干净)：剥掉过赋值前缀、经外壳程序倒手、命令词带路径分隔（evilbin/git、/opt/x/git）都算不干净——
    带限定的 shell 只认干净的：这些写法下"git"两个字保证不了跑的是真 git（secfix A/B）。"""
    if depth > 12: raise ValueError("command launchers are nested too deeply")
    w = sg._strip_control(list(part))
    skipped = sg._skip_assignments(w)
    if skipped: laundered = True
    w = w[skipped:]
    if not w: return
    idx, nested = sg._launcher_inner(w)
    if not idx: out.append((w, not laundered and "/" not in w[0] and os.sep not in w[0]))
    for k in idx:
        if w[k:]: sg._part_heads(w[k:], depth + 1, out, laundered=True)
    for text in nested:
        for hw in sg.shell_command_heads(text, depth + 1):
            out.append((hw[0], True))   # 命令替换里跑什么取决于替换结果，按不干净算
    return

def shell_command_heads(cmd, depth=0):
    """一条 shell 命令里每一段真正执行的命令的词列（整条命令按 ;、&&、管道、换行分段，每段见 _part_heads）。
    命令替换里的命令递归拆；切不开抛 ValueError，由调用方按不放行处理。给带限定的 shell 用：每一段都得落在限定里。"""
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, substitutions = sg._extract_substitutions(sg._proc_sub_as_cmdsub(cmd))
    parts = sg._command_line_parts(masked)
    out = []
    for part in parts:
        sg._part_heads(part, depth, out)
    for text in substitutions:
        out.extend(sg.shell_command_heads(text, depth + 1))
    return out

def _spec_parts(spec):
    """一条 shell 限定钩子能判时的词列：前缀:* 去掉结尾的 :*，整条命令原样；别的通配写法判不了，返回空。"""
    core = spec[:-2] if spec.endswith(":*") else spec
    if not core.strip() or any(c in core for c in "*?[]"): return []
    return core.split()

def simple_shell_words(cmd, heredoc_tail=False, quoted=None):
    """剥掉安全 heredoc 后是不是正好一条简单命令。换行、分隔符、管道、重定向、后台符、命令/参数替换、切不开都不是；
    # 只在词首由 _lex_shell 按注释剥掉。heredoc 剥掉正文会留下结束换行，只有这一种尾巴不算第二条命令。
    返回 (词列, 切不开的原因)。不是简单命令时词列是 None；原因空串表示只是形状不符，非空表示词法本身拿不准。"""
    if heredoc_tail:
        cmd = cmd.rstrip(" \t\r\n")   # cut_heredocs 留下的结束标记换行；不剥掉会把唯一合法 heredoc 也误拒
    elif "\n" in cmd or "\r" in cmd:
        return None, ""
    else:
        cmd = cmd.rstrip(" \t")   # 行尾空格不影响这是不是同一条命令；换行不是空格，不能放宽
    if "\n" in cmd or "\r" in cmd: return None, ""
    if quoted is not None: quoted.clear()
    try: words, ops, _nested, substitution = sg._lex_shell(cmd, quoted=quoted)
    except ValueError as e: return None, str(e) or type(e).__name__
    if substitution or ops or not words: return None, ""
    if any("\0" in w for w in words): return None, ""
    return words, ""
