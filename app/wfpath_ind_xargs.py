"""wfpath 拆出的 xargs 间接执行部件：解析 xargs 选项、还原字面输入、展开脚本和解释器内联代码。

Input:  wf（门面全局名字代理）；xargs 命令段和受保护目标
Output:  _ind_xargs_parts / _ind_xargs_hits 等 xargs 与内联解释器判定函数；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['_ind_xargs_parts', '_ind_xargs_head_protected', '_ind_decode_backslash_escapes', '_ind_echo_output', '_ind_printf_output', '_ind_xargs_literal_inputs', '_ind_expand_script_with_lit', '_ind_expanded_hits', '_ind_xargs_opaque_script_hits', '_ind_interp_code', '_ind_xargs_expanded_cmd_hits', '_ind_xargs_hits']

def _ind_xargs_parts(words, env=None):
    """执行 xargs 的段剥掉包装后返回 (要执行的子命令词列, 替换串)，否则 None。
    替换串取 -I <rep> / -I<rep> / -i<rep> / --replace[=rep] 及 GNU 无歧义缩写（如 --repl=Z），默认 {}；
    -i/--replace/-l/-e/--eof/--max-lines 的可选值只认紧贴或等号形式，单独出现时不吃下一个词；
    GNU 长选项按前缀唯一匹配：未知或歧义长选项放回 rest 头部并停止，交下游按选项没剥干净失败关闭。
    env 里的字面变量先展开命令头（X=xargs; $X ...）。"""
    w = wf._ind_strip(words, stop_xargs=True, env=env)
    if not w or os.path.basename(str(w[0] or "")) != "xargs": return None
    rest, rep = w[1:], "{}"
    while rest and str(rest[0]).startswith("-") and str(rest[0]) != "-":
        opt = str(rest.pop(0))
        if opt == "--": break
        if opt.startswith("--"):
            name, eq, val = opt[2:].partition("=")
            matches = [k for k in wf._IND_XARGS_LONG if k.startswith(name)] if name else []
            if len(matches) != 1:
                rest.insert(0, opt)
                break
            full = matches[0]
            kind = wf._IND_XARGS_LONG[full]
            if full == "replace":
                if eq:
                    if val: rep = val
                else:
                    rep = "{}"
            elif kind == "required":
                if not eq and rest: rest.pop(0)
            continue
        k = 1
        while k < len(opt):
            ch = "-" + opt[k]
            if ch in wf._IND_XARGS_VALUE or ch in wf._IND_XARGS_OPT_VALUE:
                optional = ch in wf._IND_XARGS_OPT_VALUE
                if k + 1 < len(opt): val, k = opt[k + 1:], len(opt)
                elif not optional and rest: val, k = str(rest.pop(0)), k + 1
                else: val, k = "", k + 1
                if ch in ("-I", "-i") and val: rep = val
                continue
            k += 1
    return rest, rep

def _ind_xargs_head_protected(xargv, head, raw_head, protected):
    """xargs 剥完选项后的命令头是不是调用方关心的受保护工具（git/gh 等）。"""
    if wf._ind_mentions(protected, head) or wf._ind_mentions(protected, raw_head): return True
    if os.path.basename(head) == "gh":
        return wf._ind_mentions(protected, " ".join(str(x) for x in xargv))
    return False

def _ind_decode_backslash_escapes(text):
    """printf 格式串/echo -e 会解释的基本转义还原；不认识的序列保留反斜杠。"""
    s, out, i, n = str(text or ""), [], 0, len(str(text or ""))
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
              "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            c = s[i + 1]
            if c in simple: out.append(simple[c]); i += 2; continue
            if c == "x":
                j = i + 2
                while j < n and j < i + 4 and s[j] in "0123456789abcdefABCDEF": j += 1
                if j > i + 2: out.append(chr(int(s[i + 2:j], 16))); i = j; continue
            if c in "01234567":
                j = i + 1
                while j < n and j < i + 4 and s[j] in "01234567": j += 1
                out.append(chr(int(s[i + 1:j], 8))); i = j; continue
            out.append("\\"); i += 1; continue
        out.append(s[i]); i += 1
    return "".join(out)

def _ind_echo_output(args):
    """纯字面 echo 参数输出文本（含 -n/-e/-E）。"""
    args = [str(x) for x in args]
    decode, newline = False, True
    while args and re.fullmatch(r"-[neE]+", args[0] or ""):
        opt = args.pop(0)
        if "n" in opt[1:]: newline = False
        if "e" in opt[1:]: decode = True
    text = " ".join(args)
    if decode: text = wf._ind_decode_backslash_escapes(text)
    return text + ("\n" if newline else "")

def _ind_printf_output(parts):
    """纯字面 printf 参数输出文本：覆盖基本转义、%s/%b/%% 和格式串重复；不认识的格式按原文。"""
    parts = [str(x) for x in parts]
    if not parts: return None
    fmt = wf._ind_decode_backslash_escapes(parts[0])
    args = parts[1:]
    out, pos = [], 0

    def one_pass():
        nonlocal pos
        piece, conversions, i = [], 0, 0
        while i < len(fmt):
            if fmt[i] != "%": piece.append(fmt[i]); i += 1; continue
            if i + 1 < len(fmt) and fmt[i + 1] == "%": piece.append("%"); i += 2; continue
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
            if conv == "b": val = wf._ind_decode_backslash_escapes(val)
            elif conv == "q": val = shlex.quote(val)
            piece.append(val)
        return "".join(piece), conversions

    while True:
        piece, conversions = one_pass()
        out.append(piece)
        if not conversions or pos >= len(args): break
    return "".join(out)

def _ind_xargs_literal_inputs(group, seg_idx):
    """尝试静态还原 xargs 的输入载荷列表；还原不了（文件/重定向/cat/find/命令替换等）返回 None 表示不透明。
    同段有 <<< 字面 here-string 就用它；否则上游紧邻段是纯字面 echo/printf 时按行还原输出。"""
    if seg_idx < 0 or seg_idx >= len(group): return None
    seg = group[seg_idx]
    seg_words = [str(x) for x in wf._ind_seg_words(seg)]
    for w in seg_words:   # -a/--arg-file 从文件读输入，不透明
        if w in ("-a", "--arg-file") or w.startswith("--arg-file=") or re.match(r"^-[^-]*a", w):
            return None
    for kind, val in seg:   # 同段输入重定向（<、<<、<<-、<>、<&）不透明
        if kind == "o" and val in ("<", "<<", "<<-", "<>", "<&"): return None
    for i, tok in enumerate(seg):
        if tok == ("o", "<<<"):
            if i + 1 < len(seg) and seg[i + 1][0] == "w":
                w = str(seg[i + 1][1] or "")
                if "$" not in w and "`" not in w and "__YBCMDSUB__" not in w: return [w]
            return None
    if seg_idx > 0:
        up = [str(x) for x in wf._ind_seg_words(group[seg_idx - 1])]
        if not up: return None
        cmd = os.path.basename(up[0] or "")
        if cmd not in ("echo", "printf"): return None
        args = up[1:]
        if any("$" in a or "`" in a or "__YBCMDSUB__" in a for a in args): return None
        out = wf._ind_echo_output(args) if cmd == "echo" else wf._ind_printf_output(args)
        if out is None: return None
        lines = out.split("\n")
        while lines and lines[-1] == "": lines.pop()
        return lines
    return None

def _ind_expand_script_with_lit(script, pos, rep, lit):
    """把 shell -c 脚本里的 rep 替换成 lit，并把 xargs 传给 $0/$1/$@ 的位置参数代入脚本。"""
    s = str(script or "")
    if rep: s = s.replace(rep, lit)
    pos2 = [str(p).replace(rep, lit) if rep else str(p) for p in pos]
    if pos2 and re.search(r"\$(?:[0-9]+|[@*]|\{[0-9]+\}|\{[@*]\})", s):
        def repl(m):
            key = m.group(0)
            if key in ("$@", "$*", "${@}", "${*}"): return " ".join(pos2)
            num = key[1:]
            if num.startswith("{") and num.endswith("}"): num = num[1:-1]
            if num.isdigit():
                idx = int(num)
                return pos2[idx] if idx < len(pos2) else ""
            return key
        s = re.sub(r"\$(?:[0-9]+|[@*]|\{[0-9]+\}|\{[@*]\})", repl, s)
    return s

def _ind_expanded_hits(expanded, protected, depth):
    """展开后的脚本/代码是否命中受保护目标，或自身含动态命令头/壳函数/内联解释器等间接执行。"""
    s = str(expanded or "")
    if wf._ind_mentions(protected, s) or wf._ind_mentions(protected, wf.shell_probe_text(s)): return True
    if depth > 8: return True
    try:
        if wf._ind_scan_indirect(s, protected, depth + 1, "all", None, xargs_only=False): return True
    except (ValueError, RecursionError):
        return True
    return False

def _ind_xargs_opaque_script_hits(script, rep, protected):
    """输入不透明时按脚本内每段子命令的命令头判：命令头含替换串/展开、提到受保护目标、或嵌套壳/解释器带替换串都拦；
    全是固定无害工具（echo/wc/grep 等）且没提受保护目标则放行。"""
    s = str(script or "")
    if wf._ind_mentions(protected, s) or wf._ind_mentions(protected, wf.shell_probe_text(s)): return True
    try:
        toks, _subs = wf._ind_scan(s)
    except (ValueError, RecursionError):
        return True
    for group in wf._ind_pipelines(toks):
        for seg in group:
            words = wf._ind_seg_words(seg)
            if not words: continue
            argv = wf._ind_strip(words)
            if not argv: continue
            head = str(argv[0] or "")
            if (rep and rep in head) or any(mark in head for mark in ("$", "`", "__YBCMDSUB__")):
                return True
            base = os.path.basename(head)
            if (base in wf._IND_XARGS_SHELLS or wf._INL_INTERP.match(base)) and rep and any(rep in str(w) for w in argv):
                return True
    return False

def _ind_interp_code(base, args):
    """解释器是否执行内联代码：返回 (kind, code, rest)。
    kind="inline" 带内联代码（code 是代码，rest 是脚本参数）；kind="stdin" 从标准输入读代码；None 是脚本文件/模块。"""
    args = [str(a or "") for a in args]
    if base.startswith("python"):
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--": return ("stdin", "", args[i + 1:]) if i + 1 >= len(args) else (None, "", [])
            if a == "-": return ("stdin", "", args[i + 1:])
            if a in ("-m", "--module") or a.startswith("-m"): return (None, "", [])
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                if letters[0] in "WXQ":
                    i += 1 if len(letters) > 1 else 2; continue
                for k, ch in enumerate(letters):
                    if ch == "c":
                        tail = letters[k + 1:]
                        if tail: return ("inline", tail, args[i + 1:])
                        if i + 1 < len(args): return ("inline", args[i + 1], args[i + 2:])
                        return ("inline", "", [])
                    if ch == "m": return (None, "", [])
                i += 1; continue
            return (None, "", [])
        return ("stdin", "", args)
    if base in ("node", "perl", "ruby"):
        val_short = {"node": ("r", "C"), "perl": ("I", "M", "m", "F"), "ruby": ("I", "r", "C", "F", "T")}[base]
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--": return ("stdin", "", args[i + 1:]) if i + 1 >= len(args) else (None, "", [])
            if a == "-": return ("stdin", "", args[i + 1:])
            if a.startswith("--"):
                if a in ("--eval", "--print"):
                    return ("inline", args[i + 1], args[i + 2:]) if i + 1 < len(args) else ("inline", "", [])
                if a.startswith("--eval="): return ("inline", a.split("=", 1)[1], args[i + 1:])
                if a.startswith("--print="): return ("inline", a.split("=", 1)[1], args[i + 1:])
                i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                consumed = False
                for k, ch in enumerate(letters):
                    if ch in ("e", "E"):
                        tail = letters[k + 1:]
                        if tail: return ("inline", tail, args[i + 1:])
                        if i + 1 < len(args): return ("inline", args[i + 1], args[i + 2:])
                        return ("inline", "", [])
                    if ch in val_short:
                        i += 2 if len(letters) == 1 else 1
                        consumed = True; break
                if consumed: continue
                i += 1; continue
            return (None, "", [])
        return ("stdin", "", args)
    if base == "php":
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--": return ("stdin", "", args[i + 1:]) if i + 1 >= len(args) else (None, "", [])
            if a == "-": return ("stdin", "", args[i + 1:])
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                if a.startswith("-r"):
                    tail = a[2:]
                    if tail: return ("inline", tail, args[i + 1:])
                    if i + 1 < len(args): return ("inline", args[i + 1], args[i + 2:])
                    return ("inline", "", [])
                if a in ("-c", "-d", "-z"): i += 2; continue
                if a.startswith(("-c", "-d", "-z")): i += 1; continue
                if a.startswith("-f") or a == "-l": return (None, "", [])
                i += 1; continue
            return (None, "", [])
        return ("stdin", "", args)
    return (None, "", [])

def _ind_xargs_expanded_cmd_hits(words, protected, depth):
    """Case A：xargs 直接命令头含替换串，按静态载荷展开后的命令是否命中受保护目标或壳/解释器间接执行。"""
    w = wf._ind_strip(words)
    if not w: return False
    head = str(w[0] or "")
    base = os.path.basename(head)
    if base in wf._IND_XARGS_SHELLS:
        if base in ("source", "."): return True
        sp = wf._ind_script_parts(w)
        if sp is None: return True
        script, _pos = sp
        return wf._ind_expanded_hits(script, protected, depth)
    if wf._INL_INTERP.match(base):
        kind, code, _rest = wf._ind_interp_code(base, [str(x) for x in w[1:]])
        if kind is None: return False
        if kind == "stdin": return True
        return wf._ind_expanded_hits(code, protected, depth)
    return wf._ind_xargs_head_protected(w, head, str(words[0] or ""), protected)

def _ind_xargs_hits(group, protected, env=None, depth=0):
    """命令里执行 xargs（管道下游，或单段 xargs 带 <<< / < / -a/--arg-file 输入）按目标语义分层判定：
    A 动态命令头含替换串：静态字面载荷展开后判 protected/壳/解释器，不透明失败关闭；
    B 壳解释器：静态载荷展开脚本后再判，不透明按子命令头/受保护目标/嵌套解释器判，固定无害工具放行；
    B2 内联解释器 python*/node/perl/ruby/php：静态载荷展开内联代码后再判，不透明且带替换串看代码是否提 protected 或含执行特征；
    C 直接运行受保护工具一律命中；D 常规非壳非受保护工具放行。
    不再要求整条命令文本出现连续受保护词根，拆词根拼装也能判；重定向目标与 -a/--arg-file 的路径不当命令头。"""
    if depth > 8: return True
    env = dict(env or {})
    for seg_idx, seg in enumerate(group):   # 每一段都扫：group[0] 也可能是单段 xargs（<<< / < / -a 喂输入）
        words = wf._ind_seg_words(seg)
        wf._ind_apply_assignments(words, env)
        parts = wf._ind_xargs_parts(words, env=env)
        if parts is None: continue
        xargv, rep = parts
        if not xargv: continue   # 空按 echo，不拦
        xa = wf._ind_strip(xargv, env=env)
        if not xa: continue
        head, raw_head = str(xa[0] or ""), str(xargv[0] or "")
        if raw_head.startswith("-"): return True   # 选项没剥干净：失败关闭
        # 命令头仍是未能静态展开的变量/命令替换：失败关闭
        if any(mark and (mark in head or mark in raw_head) for mark in ("$", "`", "__YBCMDSUB__")):
            return True
        base = os.path.basename(head)
        # A. 命令头含替换串：有静态字面载荷按每个 lit 展开后判；不透明凡含替换串失败关闭
        if rep and (rep in head or rep in raw_head):
            lits = wf._ind_xargs_literal_inputs(group, seg_idx)
            if lits is None: return True
            for lit in lits:
                lit = str(lit)
                ex = [str(w).replace(rep, lit) for w in xargv]
                if wf._ind_xargs_expanded_cmd_hits(ex, protected, depth): return True
            continue
        # B. 壳解释器
        if base in wf._IND_XARGS_SHELLS:
            if base in ("source", "."): return True   # 没有 -c 脚本，直接把标准输入的词当脚本/文件
            sp = wf._ind_script_parts(xa)
            if sp is None:
                lits = wf._ind_xargs_literal_inputs(group, seg_idx)
                if lits is None: return True   # 从 stdin 读脚本且输入不透明：失败关闭
                script_text = "\n".join(str(x) for x in lits)
                if wf._ind_expanded_hits(script_text, protected, depth): return True
                continue
            script, pos = sp
            uses_pos = bool(re.search(r"\$(?:[0-9]+|[@*]|\{[0-9]+\}|\{[@*]\})", str(script or "")))
            rep_in_script = bool(rep) and rep in str(script or "")
            rep_in_pos = bool(rep) and any(rep in str(p) for p in pos)
            if not (rep_in_script or (rep_in_pos and uses_pos)):
                continue   # 带 -c 的静态脚本不涉及替换串，交上层照常递归检查
            lits = wf._ind_xargs_literal_inputs(group, seg_idx)
            if lits is not None:
                for lit in lits:
                    expanded = wf._ind_expand_script_with_lit(script, pos, rep, str(lit))
                    if wf._ind_expanded_hits(expanded, protected, depth): return True
                continue
            if wf._ind_xargs_opaque_script_hits(script, rep, protected): return True
            continue
        # B2. 内联解释器（python*/node/perl/ruby/php）
        if wf._INL_INTERP.match(base):
            kind, code, rest = wf._ind_interp_code(base, [str(x) for x in xa[1:]])
            if kind == "stdin":
                lits = wf._ind_xargs_literal_inputs(group, seg_idx)
                if lits is None: return True
                text = "\n".join(str(x) for x in lits)
                if wf._ind_expanded_hits(text, protected, depth): return True
                continue
            if kind == "inline":
                code = str(code or "")
                rep_in_code = bool(rep) and rep in code
                rep_in_rest = bool(rep) and any(rep in str(p) for p in rest)
                if not (rep_in_code or rep_in_rest): continue
                lits = wf._ind_xargs_literal_inputs(group, seg_idx)
                if lits is not None:
                    for lit in lits:
                        lit = str(lit)
                        expanded_code = code.replace(rep, lit) if rep else code
                        expanded_rest = [str(p).replace(rep, lit) if rep else str(p) for p in rest]
                        expanded = expanded_code + ((" " + " ".join(expanded_rest)) if expanded_rest else "")
                        if wf._ind_expanded_hits(expanded, protected, depth): return True
                    continue
                if rep_in_code:
                    if (wf._ind_mentions(protected, code) or wf._ind_mentions(protected, wf.shell_probe_text(code))
                            or wf._INL_EXEC_RE.search(code)):
                        return True
                elif wf._ind_mentions(protected, code) or wf._INL_EXEC_RE.search(code):
                    return True
                continue
            continue
        # C. 直接运行受保护工具
        if wf._ind_xargs_head_protected(xargv, head, raw_head, protected):
            return True
        # D. 常规非壳非受保护工具：放行
    return False
