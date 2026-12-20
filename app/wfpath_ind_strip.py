"""wfpath 拆出的间接命令剥壳部件：剥赋值和 env/sudo/timeout 等包装，认 shell -c 脚本和 shell 函数。

Input:  wf（门面全局名字代理）；shell 词列或 token 段
Output:  _ind_strip / _ind_script_parts / _ind_reads_stdin_shell 等剥壳与脚本切分函数；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['_ind_var_word_name', '_ind_apply_assignments', '_ind_strip', '_ind_proc_sub_shell', '_ind_script_parts', '_ind_script', '_ind_reads_stdin_shell', '_ind_mentions', '_shell_c_script_arg', '_strip_simple_wrappers', '_literal_producer_text']

def _ind_var_word_name(word):
    """词是不是正好是 $VAR / ${VAR} 形式，是则返回变量名。"""
    m = re.fullmatch(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})", str(word or ""))
    return (m.group(1) or m.group(2)) if m else None

def _ind_apply_assignments(words, env):
    """收集顺序段开头的简单字面赋值：只认 KEY=VAL 且值纯字面（不含 $/反引号/命令替换）；
    后续重新赋值更新，含展开或空值的清空；unset 也清。"""
    for w in words:
        s = str(w or "")
        if not wf._IND_ASSIGN.match(s): break
        name, val = s.split("=", 1)
        if val and "$" not in val and "`" not in val and "__YBCMDSUB__" not in val:
            env[name] = val
        else:
            env.pop(name, None)
    if words and os.path.basename(str(words[0] or "")) == "unset":
        for w in words[1:]:
            s = str(w or "")
            if s and not s.startswith("-") and wf._IND_IDENT.match(s):
                env.pop(s, None)

def _ind_strip(words, stop_xargs=False, env=None):
    """剥掉命令前导的 KEY=VAL 赋值和 env/sudo/xargs/stdbuf/busybox 等包装，返回真正执行的词列；stop_xargs 时停在 xargs 本身。
    env 是有字面值的变量表，命令头是 $VAR/${VAR} 且表里有值时先展开。"""
    w = list(words)
    for _ in range(16):
        while w and wf._IND_ASSIGN.match(str(w[0] or "")): w.pop(0)
        if not w: return w
        if env:
            vn = wf._ind_var_word_name(w[0])
            if vn is not None and vn in env: w[0] = env[vn]
        base = os.path.basename(str(w[0] or ""))
        if base == "xargs" and stop_xargs: return w
        if base == "sudo":
            rest, takes = w[1:], ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-r", "--role",
                                  "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot")
            while rest and rest[0].startswith("-") and rest[0] != "--":
                opt = rest.pop(0)
                if opt in takes and rest: rest.pop(0)
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "env":
            rest = w[1:]
            while rest:
                a = rest[0]
                if a == "--": rest = rest[1:]; break
                if a in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0"):
                    rest = rest[2:] if len(rest) > 1 else []; continue
                if a.startswith("-"): rest = rest[1:]; continue
                if wf._IND_ASSIGN.match(a): rest = rest[1:]; continue
                break
            w = rest; continue
        if base == "stdbuf":
            rest = w[1:]
            takes = ("-i", "-o", "-e", "--input", "--output", "--error")
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt == "--": break
                if opt in takes and rest: rest.pop(0)
            w = rest; continue
        if base == "xargs":
            parts = wf._ind_xargs_parts(w)
            w = parts[0] if parts else []
            continue
        if base == "busybox":
            w = w[1:]; continue
        if base == "time":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-f", "--format") and rest: rest.pop(0)
            w = rest; continue
        if base in ("command", "exec", "nohup", "setsid"):
            rest = w[1:]
            if base == "exec":
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt == "-a" and rest: rest.pop(0)
            else:
                while rest and rest[0].startswith("-") and rest[0] != "--": rest = rest[1:]
            if rest and rest[0] == "--": rest = rest[1:]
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

def _ind_proc_sub_shell(toks):
    """命令里的进程替换 `<(…)` 是不是直接交给了 shell / source / . 当脚本跑：从 <( 往前找同一条命令的命令头（剥掉赋值、包装）。"""
    for i in range(len(toks) - 1):
        if toks[i] != ("o", "<") or toks[i + 1] != ("o", "("): continue
        words = []
        for kind, val in reversed(toks[:i]):
            if kind == "o" and val in wf._IND_CTRL: break
            if kind == "o" and val in wf._IND_REDIRS: continue
            if kind == "w": words.append(val)
        words.reverse()
        argv = wf._ind_strip(words)
        if not argv: continue
        base = os.path.basename(argv[0])
        if base in wf.SHELL_NAMES or base in ("source", "."): return True
    return False

def _ind_script_parts(argv):
    """shell -c 的 (脚本文本, 脚本之后的位置参数) 或 eval 的 (参数文字, [])；不是这两种返回 None。"""
    if not argv: return None
    base = os.path.basename(argv[0])
    if base in wf.SHELL_NAMES:
        i = 1
        while i < len(argv):
            x = argv[i]
            if x == "--": return (argv[i + 1], argv[i + 2:]) if i + 1 < len(argv) else None
            if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
            if x.startswith("-") and not x.startswith("--") and "c" in x[1:]:
                k = i + 1 + (1 if i + 1 < len(argv) and argv[i + 1] == "--" else 0)
                return (argv[k], argv[k + 1:]) if k < len(argv) else None
            if x.startswith("-") or x.startswith("+"): i += 1; continue
            return None
        return None
    if base == "eval" and len(argv) > 1: return " ".join(argv[1:]), []
    return None

def _ind_script(argv):
    """shell -c 的脚本或 eval 的参数；不是这两种返回 None。"""
    parts = wf._ind_script_parts(argv)
    return parts[0] if parts else None

def _ind_reads_stdin_shell(argv):
    """下游实际命令是不是不带 -c、没有脚本文件参数、从标准输入读脚本的 shell。"""
    if not argv or os.path.basename(argv[0]) not in wf.SHELL_NAMES: return False
    i = 1
    while i < len(argv):
        x = argv[i]
        if x == "--": return i + 1 >= len(argv)
        if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if x.startswith("-") and not x.startswith("--") and "c" in x[1:]: return False
        if x.startswith("-") or x.startswith("+"): i += 1; continue
        return False
    return True

def _ind_mentions(protected, text):
    if callable(protected): return bool(protected(str(text or "")))
    pat = protected if hasattr(protected, "search") else re.compile(str(protected))
    return bool(pat.search(str(text or "")))

def _shell_c_script_arg(args):
    """shell 的词列（不含 shell 自己）里 -c 后面的脚本文本；没有 -c 返回 None。短选项可连写（-lc、-xc）。"""
    i = 0
    while i < len(args):
        a = str(args[i] or "")
        if a == "--": return str(args[i + 1]) if i + 1 < len(args) else None
        if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
            k = i + 1 + (1 if i + 1 < len(args) and args[i + 1] == "--" else 0)
            return str(args[k]) if k < len(args) else None
        if a.startswith("-") or a.startswith("+"): i += 1; continue
        return None
    return None

def _strip_simple_wrappers(words):
    """剥掉前导赋值和会照原参数起后面命令的外壳（env -S 除外，那需要按脚本重解析）。"""
    w = [str(x) for x in words]
    for _ in range(10):
        while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]): w.pop(0)
        if not w: return w
        base = os.path.basename(w[0])
        if base == "sudo":
            rest, takes, i = w[1:], ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-r", "--role",
                                     "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot"), 0
            while i < len(rest) and rest[i].startswith("-") and rest[i] != "--":
                opt = rest[i]; i += 1
                if opt in takes and i < len(rest): i += 1
            if i < len(rest) and rest[i] == "--": i += 1
            w = rest[i:]; continue
        if base == "env":
            rest, i = w[1:], 0
            while i < len(rest):
                a = rest[i]
                if a == "--": i += 1; break
                if a.startswith("-"):
                    opt = a; i += 1
                    if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0") and i < len(rest): i += 1
                    continue
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", a): i += 1; continue
                break
            w = rest[i:]; continue
        if base == "timeout":
            rest, i = w[1:], 0
            while i < len(rest) and rest[i].startswith("-"):
                opt = rest[i]; i += 1
                if opt in ("-k", "-s", "--kill-after", "--signal") and i < len(rest): i += 1
            if i < len(rest): i += 1
            w = rest[i:]; continue
        if base == "nice":
            rest, i = w[1:], 0
            while i < len(rest) and rest[i].startswith("-"):
                opt = rest[i]; i += 1
                if opt in ("-n", "--adjustment") and i < len(rest): i += 1
            w = rest[i:]; continue
        if base in ("time", "command", "exec", "nohup", "setsid", "stdbuf"):
            rest, i = w[1:], 0
            if base == "exec":
                while i < len(rest) and rest[i].startswith("-"):
                    opt = rest[i]; i += 1
                    if opt == "-a" and i < len(rest): i += 1
            elif base == "stdbuf":
                while i < len(rest) and rest[i].startswith("-"):
                    opt = rest[i]; i += 1
                    if opt in ("-i", "-o", "-e", "--input", "--output", "--error") and i < len(rest): i += 1
            elif base == "time":
                while i < len(rest) and rest[i].startswith("-"):
                    opt = rest[i]; i += 1
                    if opt in ("-f", "--format", "-o", "--output") and i < len(rest): i += 1
            else:
                while i < len(rest) and rest[i].startswith("-") and rest[i] != "--": i += 1
                if i < len(rest) and rest[i] == "--": i += 1
            w = rest[i:]; continue
        if base == "busybox":
            w = w[1:]; continue
        break
    return w

def _literal_producer_text(words):
    """管道前面 echo/printf 打出来的文字；别的命令的输出算不出来，返回空串。"""
    w = [str(x or "") for x in (words or [])]
    k = 0
    while k < len(w) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[k]): k += 1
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
