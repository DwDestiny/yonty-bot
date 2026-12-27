"""wfpath 拆出的写入目标部件：识别 Bash 和 python -c 会写到/删到/改到的目标，收集工作流 skill 根。

Input:  wf（门面全局名字代理）；命令文字、cwd、home、实例配置和 projects.json
Output:  shell_write_targets / workflow_skill_roots 及写保护辅助、chat_write_allowed（对话轮只能写工作树 _tmp/）；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['workflow_skill_roots', '_chat_ws_protected', '_instance_core_protected', '_py_static_value', '_py_write_targets', 'shell_write_targets', 'chat_write_allowed']

def workflow_skill_roots(cfg, inst):
    """实例和各项目配置的工作流 skill 根（写保护用）：相对路径按实例目录解释；内置/特殊名字不产生文件根。
    projects.json 在却读不了或形状不对时抛 ValueError，调用方按写保护失败关闭处理。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    vals = []
    team = cfg.get("team")
    if isinstance(team, dict): vals.append(team.get("workflow"))
    pj = os.path.join(str(inst or ""), "state", "projects.json")
    if inst and os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as f: projects = json.load(f)
        except Exception as e:
            raise ValueError("projects.json is unreadable") from e
        if not isinstance(projects, dict): raise ValueError("projects.json is not an object")
        for row in projects.values():
            if isinstance(row, dict): vals.append(row.get("workflow"))
    specials = wf._i18n().tr(wf.cfg_lang(cfg), "scope.workflow_specials").split("|")
    out = []
    for v in vals:
        try: wf_setting = wf.workflow_text(v)
        except wf.ShapeError as e: raise ValueError(str(e)) from e
        if not wf_setting or wf_setting in specials: continue
        w = os.path.expanduser(wf_setting)
        if not os.path.isabs(w): w = os.path.join(str(inst), w)
        w = os.path.normpath(w)
        out.append(os.path.dirname(w) if w.endswith(".md") else w)
    return out

def _chat_ws_protected(ri, p):
    """<inst>/chat-ws/ 是 agy 会话的工作区：普通工作文件放行，智能体配置/钩子隐藏目录和实例受保护名字仍拦。"""
    root = os.path.join(ri, "chat-ws")
    if p == root: return True
    if not p.startswith(root + os.sep): return False
    for part in p[len(root) + 1:].split(os.sep):
        if part in wf._CHAT_WS_PROTECTED or part == ".env" or part.startswith(".env."): return True
    return False

def _instance_core_protected(ri, p):
    """实例根下即使落在工作区里也绝不能当工作区放行的受保护路径：hooks/、state/、logs/、config.json、claude-settings.json、.env* 等。"""
    for name in ("hooks", "state", "logs", "project-secrets", "releases", "current"):
        d = os.path.join(ri, name)
        if p == d or p.startswith(d + os.sep): return True
    for name in ("config.json", "claude-settings.json"):
        if p == os.path.join(ri, name): return True
    b = os.path.basename(p)
    if b == ".env" or b.startswith(".env."): return True
    return wf._chat_ws_protected(ri, p)

def chat_write_allowed(path, worktree):
    """对话轮（FCB_CHAT=1）的结构化写仓护栏：只许写工作树 _tmp/ 目录里的文件（不是 _tmp 本身，也不是 _tmp2/、.. 穿越或指到外面的软链落点）。
    失败关闭：path 或 worktree 不是非空字符串、含 NUL，_tmp 自己是指向工作树外的软链，或解析结果不在 _tmp/ 里，一律 False。"""
    if not isinstance(path, str) or not path or not isinstance(worktree, str) or not worktree: return False
    if "\0" in path or "\0" in worktree: return False
    try:
        wt = os.path.expanduser(worktree)
        p = os.path.expanduser(path)
        full = p if os.path.isabs(p) else os.path.join(wt, p)
        rw = os.path.realpath(wt)
        scratch_dir = os.path.join(rw, "_tmp")
        scratch_real = os.path.realpath(scratch_dir)
        if scratch_real != scratch_dir and not scratch_real.startswith(rw + os.sep): return False
        return os.path.realpath(full).startswith(scratch_real + os.sep)
    except (OSError, ValueError):
        return False

def _py_static_value(node, home, cwd, local):
    import ast
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        v = node.value
        if v == "~": v = home
        elif v.startswith("~/"): v = os.path.join(home, v[2:].lstrip("/"))
        return v
    if isinstance(node, ast.JoinedStr):
        parts = []
        for x in node.values:
            if isinstance(x, ast.FormattedValue):
                v = wf._py_static_value(x.value, home, cwd, local)
                if v is None: return None
                parts.append(v)
            elif isinstance(x, ast.Constant) and isinstance(x.value, str): parts.append(x.value)
            else: return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        a = wf._py_static_value(node.left, home, cwd, local)
        b = wf._py_static_value(node.right, home, cwd, local)
        if a is None or b is None: return None
        return os.path.join(a, b) if isinstance(node.op, ast.Div) else a + b
    if isinstance(node, ast.Subscript):
        if isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name) and node.value.value.id == "os" and node.value.attr == "environ":
            key = wf._py_static_value(node.slice, home, cwd, local)
            if key == "HOME": return home
        return None
    if isinstance(node, ast.Call):
        f = node.func
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
        owner = getattr(f, "value", None)
        if name == "expanduser" and node.args:
            v = wf._py_static_value(node.args[0], home, cwd, local)
            if v is None and owner is not None: v = wf._py_static_value(owner, home, cwd, local)
            if v is None: return None
            if v == "~": return home
            if v.startswith("~/"): return os.path.join(home, v[2:].lstrip("/"))
            return v
        if name in ("Path", "PurePath") and node.args:
            return wf._py_static_value(node.args[0], home, cwd, local)
        if name == "home" and isinstance(owner, ast.Name) and owner.id == "Path":
            return home
        if name.endswith("home") and isinstance(owner, ast.Attribute) and owner.attr == "home":
            return home
        if name == "join" and node.args:
            vals = [wf._py_static_value(x, home, cwd, local) for x in node.args]
            if any(v is None for v in vals): return None
            return os.path.join(*vals)
        if name in ("str", "fspath") and node.args:
            return wf._py_static_value(node.args[0], home, cwd, local)
    return None

def _py_write_targets(code, cwd, home):
    """python -c 代码里会写/删/改的路径（字符串能静态定出来的）。语法不对抛 ValueError，调用方按拦下处理。"""
    import ast
    try: tree = ast.parse(str(code or ""))
    except (SyntaxError, ValueError) as e: raise ValueError("python -c code is not parseable") from e
    local = [cwd]
    out = []

    def resolve(v):
        if v is None: return None
        if not os.path.isabs(v):
            for base in local: out.append(wf.real_or_literal(os.path.join(base, v)))
        else: out.append(wf.real_or_literal(v))

    class V(ast.NodeVisitor):
        def visit_Call(self, node):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            owner = getattr(f, "value", None)
            args = [x for x in node.args]
            if name == "chdir" and args:
                v = wf._py_static_value(args[0], home, cwd, local)
                if v is not None:
                    local[:] = [wf.real_or_literal(v if os.path.isabs(v) else os.path.join(local[0], v))]
            elif name == "open" and args:
                mode = wf._py_static_value(args[1], home, cwd, local) if len(args) > 1 else "r"
                if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
                    resolve(wf._py_static_value(args[0], home, cwd, local))
            elif name in wf._PY_WRITE_ATTRS and owner is not None and wf._py_static_value(owner, home, cwd, local) is not None:
                resolve(wf._py_static_value(owner, home, cwd, local))
            elif name in wf._PY_WRITE_FUNCS and args:
                resolve(wf._py_static_value(args[0], home, cwd, local))
            elif name in ("rename", "replace", "move") and len(args) >= 2:
                resolve(wf._py_static_value(args[0], home, cwd, local))
                resolve(wf._py_static_value(args[1], home, cwd, local))
            elif name in ("symlink", "link") and len(args) >= 2:
                resolve(wf._py_static_value(args[1], home, cwd, local))
            elif name in ("copy", "copy2", "copyfile", "copyfileobj") and len(args) >= 2:
                resolve(wf._py_static_value(args[1], home, cwd, local))
            self.generic_visit(node)

    V().visit(tree)
    return out

def shell_write_targets(cmd, cwd, home=None, _depth=0):
    """Bash 命令文字里写到/删到/改到的文件目标（绝对真实路径列表，去重）。
    认重定向 > >> >| &> &>>、tee、cp/mv/ln/install、rm/chmod/chown/truncate/touch/mkdir/sed -i/perl -i、dd of=、python -c 的写入调用，
    支持前置变量赋值、env -S、timeout 等包装、cd 跟踪、引号与 $HOME/${HOME}/~ 展开；shell 集合含 ash/mksh/fish 等（wfpath.SHELL_NAMES），
    支持 bash <<<、echo ... | bash/sh/ash、bash/python3 - <<'EOF'（正文按内部程序再判）；未知 shell 带 -c 按脚本保守解包。
    切不开抛 ValueError（调用方按拦下处理）。"""
    if _depth > 16: raise ValueError("shell wrappers are nested too deeply")
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    raw = str(cmd or "")
    cwd0 = cwd or os.getcwd()
    extra = []

    # 正文是脚本的 heredoc（交给 shell/python 标准输入）：正文按内部程序再判，并从普通命令文字里拿掉，免得正文里的标点拆坏后面的词法
    lines = raw.split("\n")
    drop = set()
    for li, ms, me, head, body, quoted, term_li, dash in wf._heredoc_rows(raw):
        pre_segs = wf._write_tokens_segments(wf._shell_tokens_for_writes(head[:ms]) if head[:ms].strip() else [])
        owner = wf._strip_simple_wrappers(pre_segs[-1]) if pre_segs else []
        post_segs = wf._write_tokens_segments(wf._shell_tokens_for_writes(head[me:]) if head[me:].strip() else []) if "|" in head[me:] else []

        def script_targets(words):
            ww = wf._strip_simple_wrappers(words)
            if not ww: return None
            base, args = os.path.basename(ww[0]), [str(x) for x in ww[1:]]
            if re.fullmatch(r"python[\d.]*", base):
                if any(a in ("-c", "-m") or a.startswith("-c") or a.startswith("-m") for a in args): return None
                if any(not a.startswith("-") and a != "-" for a in args): return None
                return wf._py_write_targets(body, cwd0, home)
            if base in wf.SHELL_NAMES:
                if wf._shell_c_script_arg(args) is not None: return None
                if any(not a.startswith("-") and a != "-" for a in args): return None
                return wf.shell_write_targets(body, cwd0, home, _depth + 1)
            return None

        got = script_targets(owner)
        if got is None:
            for seg in post_segs:
                got = script_targets(seg)
                if got is not None: break
        if got is not None:
            extra.extend(got)
            lines[li] = lines[li][:ms] + " " + lines[li][me:]
            drop.update(range(li + 1, term_li + 1))
    clean = "\n".join(x for i, x in enumerate(lines) if i not in drop) if drop else raw

    text = wf.cut_heredocs(clean)[0]
    toks = wf._shell_tokens_for_writes(text)
    segs, words, redirs, heres, pending = [], [], [], [], ""
    i, n = 0, len(toks)
    SEP = (";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}")
    REDIR = re.compile(r"^(?:\d+)?(&>>|&>|>>|>\||<>|>&|<<<|<<-|<<|<&|>|<)$")

    def flush():
        nonlocal words, redirs, heres, pending
        if words or redirs or heres:
            segs.append((pending, words, redirs, heres))
        words, redirs, heres = [], [], []

    while i < n:
        t = toks[i]
        if t in SEP:
            flush(); pending = t; i += 1; continue
        m = REDIR.match(t)
        if m:
            op = m.group(1)
            i += 1
            if i >= n or toks[i] in SEP: continue
            target = toks[i]
            if op == "<<<": heres.append(target); i += 1; continue
            if op in ("<", "<<", "<<-"): i += 1; continue
            if op in ("<&", ">&") and (target.isdigit() or target == "-"): i += 1; continue
            if op in (">", ">>", ">|", "&>", "&>>", "<>", ">&"):
                redirs.append(target); i += 1; continue
            i += 1; continue
        words.append(t); i += 1
    flush()

    vars_, cwd_ = {"HOME": home}, cwd0
    out, seen = [], set()
    for p in extra:
        if p and p not in seen: seen.add(p); out.append(p)
    real_cache = {}

    def expand(raw, local_vars, base):
        s = str(raw or "")
        s = s.replace("${HOME}", home).replace("$HOME", home)
        def sub_var(m):
            k = m.group(1) or m.group(2)
            if k in local_vars: return str(local_vars[k])
            return m.group(0)
        s = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", sub_var, s)
        if s == "~": s = home
        elif s.startswith("~/"): s = os.path.join(home, s[2:].lstrip("/"))
        if not os.path.isabs(s): s = os.path.join(base, s)
        key = os.path.normpath(s)
        got = real_cache.get(key)
        if got is None:
            got = wf.real_or_literal(key)
            if len(real_cache) < 4096: real_cache[key] = got
        return got

    def add(raw, local_vars, base=None):
        if raw is None: return
        raw = str(raw)
        if not raw or raw.startswith("-") and raw != "-": return
        p = expand(raw, local_vars, cwd_ if base is None else base)
        if p and p not in seen:
            seen.add(p); out.append(p)

    def flagged(args, value_opts):
        """(位置参数列表, 是否结束了选项)。"""
        vals, end = [], False
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if not end and a == "--": end = True; i += 1; continue
            if not end and a in value_opts:
                i += 2; continue
            if not end and a.startswith("--") and "=" in a: i += 1; continue
            if not end and a.startswith("-") and a != "-": i += 1; continue
            vals.append(a); i += 1
        return vals

    prev_words = []
    assign_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
    for sep_before, words0, redirs0, heres0 in segs:
        cur_prev, prev_words = prev_words, words0
        w = [str(x) for x in words0]
        k = 0
        while k < len(w) and assign_re.match(w[k]): k += 1
        if k == len(w):
            # 纯赋值段：直接记进 vars_，不复制已有变量表（长命令避免 O(n²)）
            for idx in range(k):
                name, val = w[idx].split("=", 1)
                vars_[name] = expand(val, vars_, cwd_) if val else ""
            for r in redirs0: add(r, vars_)
            continue
        local_vars = dict(vars_)
        for idx in range(k):
            name, val = w[idx].split("=", 1)
            local_vars[name] = expand(val, local_vars, cwd_) if val else ""
        w = w[k:]
        # 剥包装命令
        while w:
            base = os.path.basename(str(w[0]))
            if base == "env":
                rest = w[1:]
                split = None
                j = 0
                while j < len(rest):
                    a = str(rest[j] or "")
                    if a == "--": j += 1; break
                    if a in ("-S", "--split-string"):
                        split = str(rest[j + 1]) if j + 1 < len(rest) else ""
                        j += 2; continue
                    if a.startswith("--split-string="):
                        split = a.split("=", 1)[1]; j += 1; continue
                    if a.startswith("-S") and len(a) > 2:
                        split = a[2:]; j += 1; continue
                    if a.startswith("-"):
                        opt = a; j += 1
                        if opt in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0") and j < len(rest): j += 1
                        continue
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", a): j += 1; continue
                    break
                if split is not None:
                    for p in wf.shell_write_targets(split, cwd_, home, _depth + 1):
                        if p not in seen: seen.add(p); out.append(p)
                w = rest[j:]
                while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]):
                    name, val = w.pop(0).split("=", 1)
                    local_vars[name] = expand(val, local_vars, cwd_)
                continue
            if base in ("command", "exec", "nohup", "time", "setsid", "sudo"):
                w = w[1:]
                while w and w[0].startswith("-"):
                    opt = w.pop(0)
                    if base == "sudo" and opt in ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
                                                  "-C", "--close-from", "-r", "--role", "-t", "--type", "-U", "--other-user",
                                                  "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot") and w: w.pop(0)
                if base == "sudo" and w and w[0] == "--": w = w[1:]
                while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]):
                    name, val = w.pop(0).split("=", 1)
                    local_vars[name] = expand(val, local_vars, cwd_)
                continue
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
            if base == "stdbuf":
                rest = w[1:]
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-i", "-o", "-e", "--input", "--output", "--error") and rest: rest.pop(0)
                w = rest; continue
            if base == "busybox":
                w = w[1:]; continue
            if base == "xargs":
                rest = w[1:]
                takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter", "--eof", "--replace",
                         "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in takes and rest: rest.pop(0)
                w = rest; continue
            break
        # 重定向目标
        for r in redirs0: add(r, local_vars)
        if not w: continue
        cmd = os.path.basename(w[0])
        args = w[1:]
        if cmd == "find":
            if "-delete" in args:
                k = 0
                while k < len(args) and args[k] in ("-H", "-L", "-P"): k += 1
                roots = []
                while k < len(args):
                    x = str(args[k] or "")
                    if x in ("!", "(", ")", ",") or x.startswith("-"): break
                    roots.append(x); k += 1
                for r in roots or ["."]: add(r, local_vars)
            continue
        if cmd == "cd":
            target = next((a for a in args if not a.startswith("-")), None)
            if target:
                cwd_ = expand(target, local_vars, cwd_)
            continue
        if cmd in wf.SHELL_NAMES:
            script = wf._shell_c_script_arg(args)
            if script is not None:
                for p in wf.shell_write_targets(script, cwd_, home, _depth + 1):
                    if p not in seen: seen.add(p); out.append(p)
                continue
            scripts = list(heres0)
            if sep_before == "|":
                t = wf._literal_producer_text(cur_prev)
                if t: scripts.append(t)
            for sc in scripts:
                for p in wf.shell_write_targets(sc, cwd_, home, _depth + 1):
                    if p not in seen: seen.add(p); out.append(p)
            continue
        if cmd == "eval" and args:
            for p in wf.shell_write_targets(" ".join(args), cwd_, home, _depth + 1):
                if p not in seen: seen.add(p); out.append(p)
            continue
        if cmd == "tee":
            for a in flagged(args, ("--output-error", "-p", "--pread")):
                add(a, local_vars)
            continue
        if cmd in ("cp", "install"):
            tdir = []
            for j, a in enumerate(args):
                if a in ("-t", "--target-directory") and j + 1 < len(args): tdir.append(args[j + 1])
                elif a.startswith("--target-directory="): tdir.append(a.split("=", 1)[1])
            for d in tdir: add(d, local_vars)
            pos = flagged(args, ("-S", "--suffix", "-t", "--target-directory", "-m", "-o", "-g", "--mode", "--owner", "--group"))
            if pos: add(pos[-1], local_vars)
            continue
        if cmd in ("mv", "ln"):
            tdir = []
            for j, a in enumerate(args):
                if a in ("-t", "--target-directory") and j + 1 < len(args): tdir.append(args[j + 1])
                elif a.startswith("--target-directory="): tdir.append(a.split("=", 1)[1])
            for d in tdir: add(d, local_vars)
            pos = flagged(args, ("-S", "--suffix", "-t", "--target-directory", "-n", "-v"))
            if cmd == "mv":
                for a in pos: add(a, local_vars)
            elif pos: add(pos[-1], local_vars)
            continue
        if cmd == "dd":
            for a in args:
                if str(a).startswith("of="): add(str(a)[3:], local_vars)
            continue
        if cmd in ("sed", "perl"):
            inplace = False
            script_given = False
            skip_next = False
            pos = []
            for j, a in enumerate(args):
                a = str(a)
                if skip_next: skip_next = False; continue
                if a in ("-e", "--expression", "-f", "--file"):
                    script_given = script_given or a in ("-e", "--expression"); skip_next = True; continue
                if a.startswith("-") and not a.startswith("--") and "i" in a[1:]: inplace = True; continue
                if a == "--in-place" or a.startswith("--in-place="): inplace = True; continue
                if a.startswith("--"): continue
                if a.startswith("-"): continue
                pos.append(a)
            if inplace:
                if cmd == "sed" and not script_given and pos: pos = pos[1:]
                for a in pos: add(a, local_vars)
            continue
        if cmd in ("rm", "rmdir", "unlink", "shred", "truncate", "chmod", "chown", "chgrp", "touch", "mkdir"):
            vals = flagged(args, ("-n", "-s", "--size", "-m", "--mode", "-o", "--owner", "-g", "--group", "-d", "--date", "-r", "--reference"))
            if cmd in ("chmod", "chown", "chgrp") and vals: vals = vals[1:]
            for a in vals: add(a, local_vars)
            continue
        if re.fullmatch(r"python[\d.]*", cmd):
            has_code = False
            for j, a in enumerate(args):
                code = None
                if a == "-c" and j + 1 < len(args): code = args[j + 1]
                elif a.startswith("-c") and len(a) > 2: code = a[2:]
                if code is not None:
                    has_code = True
                    for p in wf._py_write_targets(code, cwd_, home):
                        if p not in seen: seen.add(p); out.append(p)
                    break
            if not has_code:
                scripts = list(heres0)
                if sep_before == "|":
                    t = wf._literal_producer_text(cur_prev)
                    if t: scripts.append(t)
                reads_stdin = "-" in args or not any(not x.startswith("-") for x in args)
                if reads_stdin:
                    for sc in scripts:
                        for p in wf._py_write_targets(sc, cwd_, home):
                            if p not in seen: seen.add(p); out.append(p)
            continue
        # 未知 shell 带 -c：按脚本保守解包（常见命令自己的 -c 另有含义，不按 shell 认）
        if cmd not in wf._NON_SHELL_C:
            script = wf._shell_c_script_arg(args)
            if script is not None:
                for p in wf.shell_write_targets(script, cwd_, home, _depth + 1):
                    if p not in seen: seen.add(p); out.append(p)
    return out
