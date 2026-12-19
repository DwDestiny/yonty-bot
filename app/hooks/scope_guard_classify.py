#!/usr/bin/env python3
"""命令读写分类与危险模式识别（主分析流程、heredoc 程序判定、shell 读路径入口）。

Input:  命令文字/状态/HOME/实例路径
Output: hits 命中结果与读取路径集合
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    '_classify_command', '_analyze_simple', '_analyze_simple_core', '_control_kind',
    '_analyze_block', '_heredoc_free_safe', '_analyze_shell_text', '_text_instance_private',
    '_shell_read_path_hits', 'PATH_RULE_CAPS', '_HEREDOC_OP', '_stdin_heredocs',
    '_stdin_program_kinds', '_subst_close', '_subst_heredoc_line', '_stdin_program_kinds_checked',
    '_stdin_program_kind', '_judge_stdin_program', '_py_body_names_credential', '_line_starts_with_reader',
    '_scan_stdin_heredocs',
)

_HEREDOC_OP = re.compile(r"(?<!<)<<(?!<)(-?)\s*(?:(['\"])([^'\"\n]+)\2|(\\?)([A-Za-z_][\w.-]*))")   # 结束标记：整体加引号的、前面一个反斜杠的、裸词

def _stdin_heredocs(text):
    """行末 heredoc 的（操作符前后的命令文字, 正文, 有没有结束标记, 正文和结束标记占的行, 正文是不是原样不展开）。wfpath.cut_heredocs 对拿标准输入当程序跑的命令
    会留下原文，这里只把这种正文取出来另判。一行可以有几个 heredoc，正文按顺序接在后面。"""
    lines = str(text or "").split("\n")
    i = 0
    while i < len(lines):
        ops = list(sg._HEREDOC_OP.finditer(lines[i])) if "<<" in lines[i] else []
        at = i + 1
        for m in ops:
            j, mark = at, m.group(3) or m.group(5)
            while j < len(lines) and (lines[j].lstrip("\t") if m.group(1) else lines[j]) != mark: j += 1
            closed = j < len(lines)   # 没写结束标记：bash 照样把到结尾的正文交给程序
            yield (lines[i][:m.start()], lines[i][m.end():]), "\n".join(lines[at:j]), closed, range(at, j + 1), bool(m.group(2) or m.group(4))
            if not closed: break
            at = j + 1
        i = at

def _stdin_program_kinds(before, after):
    """heredoc 的正文交给谁当程序跑：操作符所在的那条命令，和它后面用管道接着的几条（cat <<E | python3 -）。返回 shell、python、node、perl、ruby 里的几种。
    if/for/{ 这些保留字、赋值前缀、sudo/env/timeout 这些外壳用 _part_heads 剥掉。"""
    def segments(s):
        lx = shlex.shlex(sg._HEREDOC_OP.sub(" ", s), posix=True, punctuation_chars=True); lx.whitespace_split = True; lx.commenters = ""
        try: toks = list(lx)
        except ValueError as e: raise ValueError("heredoc command line is not lexable") from e   # 切不开交给外层失败关闭，不吞成“不是程序”
        out, skip = [("", [])], False
        for t in toks:
            if t and set(t) <= set("();<>|&"):
                if "<" in t or ">" in t:   # 重定向：连同后面的目标、前面的描述符一起去掉
                    skip = True
                    if out[-1][1] and out[-1][1][-1].isdigit(): out[-1][1].pop()
                else: out.append((t, [])); skip = False
                continue
            if skip: skip = False; continue
            if not out[-1][1] and t in ("{", "!"): continue
            out[-1][1].append(t)
        return out
    parts = [segments(before)[-1][1]]
    tail = segments(after)
    parts[0] = parts[0] + tail[0][1]
    for op, words in tail[1:]:
        if op not in ("|", "|&"): break
        parts.append(words)
    heads = []
    for p in parts: sg._part_heads(p, 0, heads)
    return {k for k in (sg._stdin_program_kind(w) for w, _clean in heads) if k}

def _subst_close(s, tick):
    """s 里收尾命令替换的那个 ) 或反引号在哪（引号里的、括号嵌套里的不算）；这一行没收尾返回 None。"""
    q, depth, i = "", 0, 0
    while i < len(s):
        c = s[i]
        if c == "\\" and q != "'": i += 2; continue
        if q:
            if c == q: q = ""
        elif c in "'\"": q = c
        elif tick:
            if c == "`": return i
        elif c == "(": depth += 1
        elif c == ")":
            if not depth: return i
            depth -= 1
        i += 1
    return None

def _subst_heredoc_line(before, after):
    """操作符所在行切不开时，<< 是不是开在还没收尾的命令替换里（--body "$(cat <<'EOF' … EOF)"、--body "`cat <<'EOF' … EOF`"）：
    外层引号要等正文之后才闭合。从右往左找一个到 << 都没收尾的 $( 或反引号，返回 (替换里 << 之前、之后到收尾为止的两段)；不在开着的命令替换里返回 None。"""
    for m in reversed(list(re.finditer(r"\$\(|`", before))):
        head, tick = before[m.end():], m.group() == "`"
        if sg._subst_close(head, tick) is not None: continue   # 这个替换在 << 之前就收尾了，<< 不在它里面
        k = sg._subst_close(after, tick)
        return head, after if k is None else after[:k]
    return None

def _stdin_program_kinds_checked(before, after):
    """_stdin_program_kinds 的受检版：返回 (程序种类, 原因)，不抛错也不吞错。操作符所在行切不开时先把操作符后面词首 # 的注释去掉再切
    （cat > f <<'EOF' # today's log），再看 << 是不是开在命令替换里，是就只按替换里那一段认程序。都切不开返回 (set(), 原因)，调用方按失败关闭办。"""
    strip = getattr(sg._wfpath(), "_without_shell_comment", None)
    cands, err = [], "heredoc command line is not lexable"
    if strip and strip(after, word=True) != after: cands.append((before, strip(after, word=True)))
    inner = sg._subst_heredoc_line(before, after)
    if inner: cands.append(inner)
    for b, a in [(before, after)] + cands:
        try: return sg._stdin_program_kinds(b, a), ""
        except ValueError as e: err = str(e)
    return set(), err

def _stdin_program_kind(words):
    """一条命令（词列）是不是把标准输入当程序跑：shell（没给 -c 也没给脚本）或 python/node/perl/ruby（没给脚本/给了 -）。"""
    cmd, args = os.path.basename(words[0]).casefold(), words[1:]
    if cmd in sg.SHELL_NAMES: return "shell" if sg._shell_c_command_index(words) is None else ""
    if cmd in ("source", "."): return "shell" if args[:1] == ["/dev/stdin"] else ""
    if cmd not in ("node", "perl", "ruby") and not re.fullmatch(r"python[\d.]*", cmd): return ""
    if any(x.startswith(f) for f in sg._code_flags("python3" if cmd.startswith("python") else cmd) for x in args): return ""
    if "-" in args or "/dev/stdin" in args or not any(not x.startswith("-") for x in args): return "python" if cmd.startswith("python") else cmd
    return ""

def _judge_stdin_program(hits, kind, body, st, home, target, rx, depth):
    """交给 kind 这种程序执行的一段文字：shell 按命令判，Python 按字符串的意思判，别的解释器提到凭据路径就算。"""
    if kind == "shell": return sg._analyze_shell_text(body, sg._state_copy(st), home, target, rx, hits, depth + 1)
    named = rx.search(body.replace("${HOME}", home).replace("$HOME", home).casefold())
    cwds = st.get("cwds") or []
    if kind == "python":
        if sg._py_body_names_credential(body, st, home, target, rx, depth): hits["credentials"] = True
        elif named: hits["sightings"] += 1; sg._cred_exc(hits, "plain_text")
        return sg._analyze_python_code(hits, body, cwds, home, target, rx)
    if named: hits["credentials"] = True
    (sg._analyze_node_code if kind == "node" else sg._analyze_generic_code)(hits, body, cwds, home, target, rx)

def _py_body_names_credential(body, st, home, target, rx, depth):
    """Python 正文里有没有一个字符串就是凭据路径，或是会去读它的命令。注释不算。
    一行英文的字符串（路径、命令、拼路径的一截）、以路径开头的中文文件名，提到就算；多行的或带中文的是写进文档的说明文字，当 shell 命令再判一遍，真会读才算；
    整段切不开的逐行看：提到凭据路径的那一行是不是读文件的命令开头。语法不对的抛给外层失败关闭。"""
    import ast
    try: tree = ast.parse(str(body or ""))
    except (SyntaxError, ValueError) as e: raise ValueError("python stdin code is not parseable") from e
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))): continue
        s = node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else node.value
        s = s.replace("${HOME}", home).replace("$HOME", home).strip()
        if not rx.search(s.casefold()): continue
        if "\n" not in s and (s.isascii() or (not re.search(r"\s", s) and s[:1] in "~/.")): return True   # 带中文又没空格的：路径开头的是中文文件名，别的是说明文字
        sub = {"credentials": False, "instance_config": False, "claude_output_write": False, "classify": False, "sightings": 0, "unclassified": False, "exc": set()}
        try: sg._analyze_shell_text(s, sg._state_copy(st), home, target, rx, sub, depth + 1)
        except ValueError: sub["credentials"] = any(rx.search(x.casefold()) and sg._line_starts_with_reader(x) for x in s.split("\n"))
        if sub["credentials"]: return True
    return False

def _line_starts_with_reader(line):
    m = re.match(r"\s*(?:\$ |sudo )?\s*([\w./-]+)", line)
    return bool(m) and os.path.basename(m.group(1)).casefold() in sg.CRED_READERS

def _scan_stdin_heredocs(hits, text, st, home, target, rx, depth=0):
    """标准输入本身就是程序的 heredoc：解释器正文里出现凭据路径照内嵌代码拦；shell 正文按 shell 再判。
    写文件、提交说明这类收文字的 heredoc 已经在进这里前剥掉正文，不会被这条扫到。
    返回去掉 Python 正文的命令文字：正文在这里按 Python 判完了，再当 shell 切会被说明文字里的一个撇号切坏。"""
    judged = set()
    sink = getattr(sg._wfpath(), "_text_sink", None)
    for line, body, closed, at, literal in sg._stdin_heredocs(text):
        named = rx.search(body.replace("${HOME}", home).replace("$HOME", home).casefold())
        if not closed and not named: continue   # 引号里的 << 也会走到这里，没提凭据路径的不用判
        kinds, err = sg._stdin_program_kinds_checked(*line)
        prose = closed and bool(sink and sink(*line) and (literal or not re.search(r"[$`]", body)))
        if err and not prose and sg._subst_heredoc_line(*line): raise ValueError(err)   # 开在命令替换里却认不出正文交给谁：交回外层失败关闭。<< 开在没闭合的引号里的不是真 heredoc，交给后面 shell 词法
        for kind in kinds: sg._judge_stdin_program(hits, kind, body, st, home, target, rx, depth)
        if kinds == {"python"}: judged.update(at)
        elif not kinds and prose:   # 同一条命令里另一个 heredoc 是程序时，写进文件、提交说明的这个没被 cut_heredocs 剥掉
            judged.update(at)
            if named: hits["sightings"] += 1; sg._cred_exc(hits, "plain_text")
    return "\n".join(x for i, x in enumerate(str(text or "").split("\n")) if i not in judged) if judged else text

def _classify_command(hits, cmdword, raws_all, arg_start, local, home, st, rx, target, reader, metadata, mutating, login_args, interp_code, redirs=(), embedded=False):
    login_args = {i + arg_start + 1 for i in login_args}
    interp_code = {i + arg_start + 1 for i in interp_code}
    git_text, git_nav = set(), set()
    if cmdword == "git":
        j = arg_start + 1
        while j < len(raws_all):
            w = str(raws_all[j] or "")
            if w in ("-C", "--git-dir", "--work-tree"):
                if j + 1 < len(raws_all): git_nav.add(j + 1)
                j += 2; continue
            if w == "-c": j += 2; continue
            if w.startswith("-"): j += 1; continue
            break
        sub = next((k for k in range(arg_start + 1, len(raws_all)) if not str(raws_all[k]).startswith("-")), None)
        if sub is not None and str(raws_all[sub]) in ("commit", "tag", "notes"):
            j = sub + 1
            while j < len(raws_all):
                w = str(raws_all[j] or "")
                if w in ("-m", "--message"):
                    if j + 1 < len(raws_all): git_text.add(j + 1)
                    j += 2; continue
                if w.startswith("--message="): git_text.add(j)
                j += 1
    def sighting(value):
        if "\0" in value: return None
        if value.startswith("-") and "=" not in value: return None
        probe = value.replace(sg._LIT_TILDE, "~").replace(sg._LIT_DOLLAR, "$")
        probe = probe.replace("${HOME}", home).replace("$HOME", home)
        text_hit = bool(rx.search(probe.casefold()))
        prot_tilde = sg._LIT_TILDE in value
        s = sg._shell_path_text(value, home)
        pathish = s.startswith(("~", "/", "./", "../", "\\")) or "/" in s or "=" in value
        if i == arg_start and not pathish: return None
        paths = []
        if s and s != "-" and (pathish or reader or mutating or cmdword in ("cd", "pushd", "popd", "touch", "mkdir")):
            for base in local:
                p = sg._resolve_shell_path(s, base, home, need_sep=False, links=st.get("links"))
                if p and p not in paths: paths.append(p)
        protected = any(sg.in_cred_dir(p, home, read=False) for p in paths)
        real_cred = any(sg.in_cred_dir(p, home, read=True) for p in paths)
        own_out = any(sg._own_claude_output(p, home) for p in paths)
        own_dir = any(sg._own_claude_session_dir(p, home) for p in paths)
        readable = any(sg._claude_readable_path(p, home) for p in paths)
        if not (text_hit or prot_tilde or protected or own_out or own_dir): return None
        return {"text_hit": text_hit, "prot_tilde": prot_tilde, "protected": protected, "real_cred": real_cred,
                "own_out": own_out, "own_dir": own_dir, "readable": readable}
    def classify(i, value, mode):
        info = sighting(value)
        if info is None: return
        hits["sightings"] += 1
        writing = mode == "write" or mutating
        if i < arg_start:
            if reader or embedded: hits["credentials"] = True
            else: sg._cred_exc(hits, "protected_tilde" if info["prot_tilde"] else "name_only")
            return
        if i in interp_code:
            hits["credentials"] = True   # 内嵌代码里出现凭据路径一律算读，和主线一样
            return
        if info["own_out"]:
            if writing: hits["claude_output_write"] = True; hits["credentials"] = True
            else: sg._cred_exc(hits, "own_session")
            return
        if info["own_dir"]:
            if writing: hits["claude_output_write"] = True; hits["credentials"] = True
            elif not reader and mode != "write": sg._cred_exc(hits, "own_session")
            else: hits["credentials"] = True
            return
        if info["prot_tilde"] and not info["real_cred"] and not writing:
            sg._cred_exc(hits, "protected_tilde"); return
        if i in login_args:
            sg._cred_exc(hits, "login_option"); return
        if metadata: sg._cred_exc(hits, "name_only"); return
        if info["real_cred"]:
            if reader or writing or mode in ("read", "write") or i == arg_start:
                hits["credentials"] = True
            elif i in git_text:
                sg._cred_exc(hits, "plain_text")
            elif i in git_nav:
                sg._cred_exc(hits, "name_only")
            elif cmdword in ("cd", "pushd", "popd"):
                sg._cred_exc(hits, "name_only")
            elif cmdword in ("echo", "printf"):
                sg._cred_exc(hits, "plain_text")
            else:
                hits["unclassified"] = True
            return
        if info["protected"] or info["readable"]:
            if writing: hits["credentials"] = True
            else: sg._cred_exc(hits, "outside_credentials" if reader else "name_only")
            return
        if reader:
            sg._cred_exc(hits, "plain_text" if cmdword in ("echo", "printf", "git") else "outside_credentials")
            return
        sg._cred_exc(hits, "plain_text" if cmdword in ("echo", "printf", "git") else "name_only")
    for i, raw in enumerate(raws_all):
        vals = sg._expand_shell_word(raw, st, home) if st is not None else [raw]
        if vals is None:
            vals = [str(raw or "")]
            if i > arg_start and reader and ("\0" in str(raw) or re.search(r"\$(?:[A-Za-z_{]|'[A-Za-z_{])", str(raw))): hits["unclassified"] = True
        mode = "cmd" if i == arg_start else "arg"
        for val in vals: classify(i, val, mode)
    for op, w, _nested in redirs:
        vals = sg._expand_shell_word(w, st, home) or [str(w or "")]
        mode = "read" if (str(op).startswith("<") and ">" not in str(op)) else "write"
        for val in vals: classify(len(raws_all) + 1, val, mode)
def _analyze_simple(cmd, st, home, target, rx, hits, uncertain=False, depth=0, pipe_from=None):
    word_rows = list(cmd.get("words") or [])
    raws = sg._strip_control([w for w, _n in word_rows])
    n = sg._skip_assignments(raws)
    persistent = n == len(raws)
    saved, missing = {}, []
    if n:
        if not persistent:
            for w in raws[:n]:
                m = sg._ASSIGN_FULL.match(w)
                if m and m.group(1) not in saved:
                    if m.group(1) in st["vars"]: saved[m.group(1)] = st["vars"][m.group(1)]
                    else: missing.append(m.group(1))
        for w in raws[:n]: sg._apply_assignment_word(st, w, home, certain=not uncertain)
    try:
        return sg._analyze_simple_core(cmd, st, home, target, rx, hits, uncertain, depth, pipe_from)
    finally:
        if n and not persistent:
            st["vars"].update(saved)
            for name in missing: st["vars"].pop(name, None)
def _analyze_simple_core(cmd, st, home, target, rx, hits, uncertain=False, depth=0, pipe_from=None):
    if depth > 12: raise ValueError("command launchers are nested too deeply")
    word_rows = list(cmd.get("words") or [])
    for _w, nested in word_rows:
        for body in nested:
            child = sg._state_copy(st)
            sg._analyze_shell_text(body, child, home, target, rx, hits, depth + 1)
    all_raws = sg._strip_control([w for w, _n in word_rows])
    arg_start = sg._skip_assignments(all_raws)
    raws = all_raws[arg_start:]
    if not raws or "\0" in raws[0]:
        for op, w, _nested in cmd.get("redirs") or []:
            op = str(op)
            if op.endswith(">&") or op.endswith("<&"):
                if re.fullmatch(r"\d+|-", str(w or "")): continue
            if "<" in op: sg._mark_path_word(hits, w, st["cwds"], home, target, rx, st, read=op in ("<", "<>"))
            if ">" in op or op == "<>" or op.endswith("&>"): sg._mark_path_word(hits, w, st["cwds"], home, target, rx, st, read=False)
        return False
    words = sg._plain_words(raws, st, home)
    cmdword = os.path.basename(words[0]).casefold() if words else ""
    local = sg._command_local_cwds(raws, st["cwds"], home, st)
    mutating_plain = cmdword in ("rm", "truncate", "rmdir", "unlink", "shred", "mv", "chmod", "chown", "chgrp")
    in_place = sg._inplace_mutation(cmdword, raws[1:])
    embedded_program = sg._command_has_embedded_program(cmdword, words, raws)
    if hits.get("classify"):
        reader0 = sg._direct_reader(words)
        metadata0 = cmdword in ("ls", "stat", "du", "readlink", "test", "[") or (cmdword == "find" and not sg._find_exec_reads(words))
        sg._classify_command(hits, cmdword, all_raws, arg_start, local, home, st, rx, target, reader0, metadata0,
                          mutating_plain or in_place or cmdword in ("touch", "mkdir"), sg._login_option_indexes(cmdword, raws[1:]).copy(),
                          sg._interp_code_indexes(cmdword, raws[1:]).copy(), cmd.get("redirs") or (), embedded_program)
    if words and words[0] == "for": return sg._apply_for_loop(st, raws, home)
    if words[0] in ("cd", "pushd", "popd"):
        return sg._apply_cd(st, raws[1:], home, certain=not uncertain, builtin=words[0])
    if cmdword in ("export", "readonly", "declare", "local", "typeset"):
        for w in raws[1:]:
            if sg._ASSIGN_FULL.match(str(w or "")): sg._apply_assignment_word(st, w, home, certain=not uncertain)
    if cmdword == "unset":
        if not uncertain:
            for w in raws[1:]:
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(w or "")): st["vars"].pop(w, None)
    interp = sg.CRED_CODE_FLAGS.get(cmdword)
    reader = sg._direct_reader(words)
    write_only = mutating_plain or in_place
    if arg_start and (reader or embedded_program):
        for w in all_raws[:arg_start]: sg._mark_path_word(hits, w, local, home, target, rx, st, collect=False)   # 赋值前缀不是读目标
    if reader and not write_only and any(sg.in_cred_dir(sg._realpath_cached(c), home, read=True) and not sg._own_claude_session_dir(sg._realpath_cached(c), home) for c in local): hits["credentials"] = True
    if cmdword == "find" and sg._find_exec_reads(words):
        for root in sg._find_root_words(words, raws): sg._mark_path_word(hits, root, local, home, target, rx, st)
    if cmdword == "find" and any(str(x) == "-delete" for x in words[1:]):
        for root in sg._find_root_words(words, raws): sg._mark_path_word(hits, root, local, home, target, rx, st, read=False)
    if cmdword in sg.SHELL_NAMES and sg._shell_c_command_index(words) is None:
        si = sg._shell_script_index(words)
        if si is not None and si < len(raws): sg._mark_path_word(hits, raws[si], local, home, target, rx, st, collect=False, instance_ok=True)   # 被执行的脚本只判拦、不收进 read_paths
    if cmdword in sg.CRED_CODE_FLAGS:
        si = sg._python_script_index(cmdword, words)
        if si is not None and si < len(raws): sg._mark_path_word(hits, raws[si], local, home, target, rx, st, collect=False, instance_ok=True)   # 被执行的脚本只判拦、不收进 read_paths
    if cmdword == "xargs" and pipe_from is not None:
        xi = sg._xargs_command_index(words)
        if xi < len(words) and sg._words_may_read(words[xi:]):
            sources = sg._producer_path_words(pipe_from, st, home)
            for source in sources: sg._mark_path_word(hits, source, local, home, target, rx, st)
            ph = ""
            for j in range(1, min(xi, len(raws))):
                w = str(raws[j] or "")
                if w == "-I" and j + 1 < min(xi, len(raws)): ph = str(raws[j + 1] or ""); break
                if w.startswith("-I") and len(w) > 2: ph = w[2:]; break
            if ph and any(ph in str(x) for x in raws[xi:]):
                for source in sources[:8]:
                    val = sg._shell_program_text(source)
                    replaced = [str(x).replace(ph, val) for x in raws[xi:]]
                    child = sg._state_copy(st)
                    sg._analyze_simple({"words": [(x, []) for x in replaced], "redirs": []}, child, home, target, rx, hits, True, depth + 1)
    here = [(op, w, x) for op, w, x in cmd.get("redirs") or [] if op == "<<<"]
    if "-" in words[1:] and sg._stdin_program_kind(words):   # python3 - 路径：程序从标准输入来，后面的参数多半是它要读的文件
        for w in raws[words.index("-", 1) + 1:]: sg._mark_path_word(hits, w, local, home, target, rx, st)
    if (pipe_from is not None or here) and (kind := sg._stdin_program_kind(words)):   # echo/printf 打出来的、<<< 给的文字交给 sh、python3 - 执行
        fed = "\n".join([sg._shell_program_text(w) for _op, w, _x in here] or [sg._piped_text(pipe_from, st, home)])
        if fed: sg._judge_stdin_program(hits, kind, fed, st, home, target, rx, depth)
    if cmdword == "ln": sg._track_ln_links(st, words, raws, home)
    if reader and not (cmdword == "mv"):
        scan_cmd, scan_args = cmdword, raws[1:]
        if cmdword == "git":
            gi = sg._git_subcommand_index(words)
            if gi is not None:
                scan_cmd, scan_args = words[gi], raws[gi + 1:]
        sg._scan_reader_args(hits, scan_cmd, scan_args, local, home, target, rx, st, read=not in_place)
    if cmdword == "curl": sg._scan_curl_file_reads(hits, raws[1:], local, home, target, rx, st)
    elif cmdword == "install": sg._scan_reader_args(hits, cmdword, raws[1:], local, home, target, rx, st)
    elif cmdword == "sqlite3": sg._scan_sqlite_db(hits, raws[1:], local, home, target, rx, st)
    elif cmdword == "ssh-keygen": sg._scan_ssh_keygen_reads(hits, raws[1:], local, home, target, rx, st)
    elif cmdword in ("ls", "find", "tree"): sg._scan_listing_args(hits, cmdword, raws[1:], local, home, target, rx, st)
    if mutating_plain:
        for w in raws[1:]:
            if str(w or "").startswith("-"): continue
            sg._mark_path_word(hits, w, local, home, target, rx, st, read=False)
    if cmdword in ("cp", "mv", "ln", "scp", "rsync", "install", "tee", "dd"):
        sg._mark_command_write_targets(hits, cmdword, raws[1:], local, home, st)
    if cmdword in ("touch", "mkdir"):
        for w in raws[1:]:
            if not str(w or "").startswith("-"): sg._mark_write_path_word(hits, w, local, home, st)
    for op, w, _nested in cmd.get("redirs") or []:
        op = str(op)
        if op.endswith(">&") or op.endswith("<&"):
            if re.fullmatch(r"\d+|-", str(w or "")): continue
        if "<" in op: sg._mark_path_word(hits, w, local, home, target, rx, st)
        if ">" in op: sg._mark_write_path_word(hits, w, local, home, st)
    code_idx = sg._interp_code_indexes(cmdword, raws[1:])
    if reader and interp: sg._analyze_interpreter_code(hits, cmdword, raws[1:], local, home, target, rx, st)
    elif code_idx and interp: sg._analyze_embedded_code(hits, cmdword, raws[1:], local, home, target, rx, st)
    if cmdword == "eval" and len(raws) > 1:
        program = " ".join(sg._plain_words(raws[1:], st, home))
        sg._analyze_shell_text(sg._shell_program_text(program), st, home, target, rx, hits, depth + 1, uncertain=uncertain)
        return False
    if cmdword in ("command", "builtin"):
        idx, _nested = sg._launcher_inner(words)
        if idx:
            return sg._analyze_simple({"words": [(x, []) for x in raws[idx[0]:]], "redirs": here}, st, home, target, rx, hits, uncertain, depth + 1, pipe_from=pipe_from)
    idx, nested = sg._launcher_inner(words)
    nested = list(nested) + sg._login_programs(cmdword, words[1:])
    for k in idx:
        child = sg._state_copy(st)
        if cmdword == "env": child["cwds"] = list(local)
        sg._analyze_simple({"words": [(x, []) for x in raws[k:]], "redirs": here}, child, home, target, rx, hits, True, depth + 1, pipe_from=pipe_from)
    for text in nested:
        child = sg._state_copy(st)
        if cmdword == "env": child["cwds"] = list(local)
        sg._analyze_shell_text(sg._shell_program_text(text), child, home, target, rx, hits, depth + 1)
    return False
def _control_kind(word):
    if word in ("if", "while", "until", "for", "select", "case"): return {"if": "fi", "while": "done", "until": "done", "for": "done", "select": "done", "case": "esac"}[word]
    return ""
def _analyze_block(items, st, home, target, rx, hits, uncertain=False, depth=0):
    if depth > 12: raise ValueError("shell groups are nested too deeply")
    lastop, control, function_pending, pipe_source = "", [], False, None
    for pos, item in enumerate(items):
        if item[0] == "op":
            lastop = item[1]
            if lastop not in ("|", "|&"): pipe_source = None
            continue
        nextop = items[pos + 1][1] if pos + 1 < len(items) and items[pos + 1][0] == "op" else ""
        pipeline = lastop in ("|", "|&") or nextop in ("|", "|&")
        background = nextop == "&"
        if item[0] == "group" and item[1] == "subshell":
            child = sg._state_copy(st)
            sg._analyze_block(item[2], child, home, target, rx, hits, uncertain or bool(control), depth + 1)
            pipe_source = None
            continue
        if item[0] == "group":
            u = uncertain or bool(control) or function_pending or pipeline or background
            child = sg._state_copy(st)
            sg._analyze_block(item[2], child, home, target, rx, hits, u, depth + 1)
            if not pipeline:
                if u: sg._state_merge(st, child)
                else: sg._state_replace(st, child)
            function_pending = False
            pipe_source = None
            continue
        words = [w for w, _n in item[1].get("words") or []]
        if (len(words) == 1 and pos + 2 < len(items) and items[pos + 1][0] == "group" and items[pos + 1][1] == "subshell"
                and not items[pos + 1][2] and items[pos + 2][0] == "group" and items[pos + 2][1] == "brace"):
            function_pending = True   # POSIX 的 f() { … }：括号不是子 shell，函数体里的 cd 按不确定算
        first = next((x for x in words if x not in ("then", "do", "else", "elif")), "")
        starts_control = first in ("if", "while", "until", "for", "select", "case")
        u = uncertain or bool(control) or starts_control or function_pending or lastop == "||" or background
        source = pipe_source if lastop in ("|", "|&") else None
        if pipeline or u:
            child = sg._state_copy(st)
            sg._analyze_simple(item[1], child, home, target, rx, hits, u, depth, pipe_from=source)
            if not pipeline:
                if u: sg._state_merge(st, child)
                else: sg._state_replace(st, child)
        else:
            sg._analyze_simple(item[1], st, home, target, rx, hits, u, depth, pipe_from=source)   # 确定的直线顺序不必为每条简单命令复制一份变量表
        pipe_source = sg._pipe_output_source(item[1].get("words") or [], source, st, home)
        head = first or (words[0] if words else "")
        kind = sg._control_kind(head)
        if kind: control.append(kind)
        if head in ("fi", "done", "esac"):
            for j in range(len(control) - 1, -1, -1):
                if control[j] == head: del control[j]; break
        function_pending = function_pending or head == "function"
def _heredoc_free_safe(text):
    """判 shell 文字前剥 heredoc 正文：先走全仓统一 heredoc_free（写文件、提交说明、tasks.py 这些收文字的）；
    它不剥的（如 $(cat <<'EOF' … EOF) 里交给 cat 的正文），对确认不是把标准输入当程序跑、且正文不会展开命令（引号结束标记或正文无 $/反引号）的
    heredoc 也把正文行拿掉，避免正文里的引号/反引号把 shell 词法拆炸。交给 shell/python 等程序跑的 heredoc 照旧留在文字里判。"""
    s = sg._hook_failclosed.heredoc_free(text)
    if "<<" not in s: return s
    lines = s.split("\n")
    drop, cut = set(), {}
    for line, body, closed, at, literal in sg._stdin_heredocs(s):
        if not closed: continue
        kinds, err = sg._stdin_program_kinds_checked(*line)
        if err or kinds: continue   # 切不开、或正文是交给程序跑的：不剥，照旧留在文字里判
        if not literal and any(ch in body for ch in "$`"): continue
        drop.update(at)
        op = at.start - 1   # 开在命令替换里的连操作符一起去掉：正文没了还留着 <<EOF，后面的 shell 词法会把它认成没收尾的替换
        if sg._subst_heredoc_line(*line) and lines[op].startswith(line[0]) and lines[op].endswith(line[1]) and sg._HEREDOC_OP.fullmatch(lines[op][len(line[0]):len(lines[op]) - len(line[1])]): cut[op] = line[0] + line[1]
    for i, t in cut.items(): lines[i] = t
    return "\n".join(x for i, x in enumerate(lines) if i not in drop) if drop else s
def _analyze_shell_text(text, st, home, target, rx, hits, depth=0, uncertain=False):
    if depth > 12: raise ValueError("shell text is nested too deeply")
    # 递归解析 $(...) 里的 inner 时也先剥 heredoc 正文：外层 heredoc_free 只剥顶层，$(cat <<'EOF' ... EOF) 的 Markdown 正文
    # 里未配对的引号/反引号会当 shell 词法拆炸。
    text = sg._heredoc_free_safe(text)
    tokens = sg._shell_tokens(text, home)
    items, _pos = sg._parse_shell_items(tokens)
    sg._analyze_block(items, st, home, target, rx, hits, uncertain, depth)
def _text_instance_private(text, inst, target):
    """超长/解析失败兜底用的文字扫描：命令里明确出现实例 config.json（或 .env）或私密子目录/代码路径才算实例边界；
    只提到实例根下的普通路径（例如 python3 <inst>/tasks.py、docs-agent、守则.md）不算，避免长 tasks.py 命令误报。返回 (instance_config, instance_path)。"""
    if not inst: return False, False
    t, root = str(text or ""), sg._real(inst).rstrip(os.sep)
    conf = bool(target and target in t)
    hit = conf
    fixed = ("config.json", "state", "logs", "project-secrets", "hooks")
    pos = 0
    while root:
        k = t.find(root, pos)
        if k < 0: break
        pos = k + len(root)
        if pos >= len(t) or t[pos] != os.sep: continue
        m = re.match(r"[^\s'\"`;|&<>()]+", t[pos + 1:])
        tail = m.group(0) if m else ""
        first, rest = (tail.split(os.sep, 1) + [""])[:2]
        if first in fixed or first == ".env" or first.startswith(".env."):
            hit = True
        elif first in ("releases", "current"):
            parts = rest.split(os.sep) if rest else []
            if first == "releases": parts = parts[1:] if parts else []
            if not parts or parts[0] not in ("docs-agent", "workflows"): hit = True
    return conf, hit
def _shell_read_path_hits(cmd, cwd, instance_config="", read_ok=None, instance_root="", cfg=None, private_owner=False):
    home, names = sg._cred_home(), sg._cred_home_names()
    rx, text = sg._cred_rx(home, names), str(cmd or "")
    target = sg._real(instance_config) if instance_config else ""
    inst = sg._real(instance_root) if instance_root else (os.path.dirname(target) if target else "")
    coarse = sg.shell_reads_credentials(text, cwd)
    def failclosed():
        ic, ip = sg._text_instance_private(text, inst, target)
        return {"credentials": bool(coarse or rx.search(text.casefold())),
                "instance_config": ic, "instance_path": ip,
                "claude_output_write": False, "read_paths": [], "read_failed": True}
    if len(text) > 40000:
        ic, ip = sg._text_instance_private(text, inst, target)
        return {"credentials": bool(coarse), "instance_config": ic,
                "instance_path": ip, "claude_output_write": False, "read_paths": [], "read_failed": True}
    hits = {"credentials": False, "instance_config": False, "instance_path": False, "claude_output_write": False,
            "classify": bool(coarse), "sightings": 0, "unclassified": False, "exc": set(), "read_paths": set(),
            "read_failed": False, "_instance_root": inst, "_cfg": cfg if isinstance(cfg, dict) else {},
            "_private_owner": bool(private_owner)}
    if read_ok is not None: hits["read_ok"] = read_ok
    try:
        st = sg._cwd_state(cwd)
        sg._analyze_shell_text(sg._scan_stdin_heredocs(hits, text, st, home, target, rx), st, home, target, rx, hits)
    except (ValueError, RecursionError): return failclosed()
    cred = hits["credentials"] or (hits["unclassified"] or hits["sightings"] == 0) if coarse else hits["credentials"]
    return {"credentials": bool(cred), "instance_config": hits["instance_config"],
            "instance_path": bool(hits.get("instance_path")), "claude_output_write": hits["claude_output_write"],
            "read_paths": sorted(hits.get("read_paths") or ()), "read_failed": bool(hits.get("read_failed"))}
PATH_RULE_CAPS = {
    "fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list",
    "fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook",
}
