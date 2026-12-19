#!/usr/bin/env python3
"""命令/参数凭据读取扫描器（shell 状态推进、路径词标记、内嵌解释器代码读取分析）。

Input:  命令词列/状态/路径词与 HOME
Output: 凭据/实例/输出写入命中的 hits 字典
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    '_cwd_norm', '_uniq_paths', '_cwd_state', '_state_copy',
    '_uniq_values', '_state_merge', '_state_replace', '_literal_unknown',
    '_expand_shell_word', '_shell_program_text', '_tilde_join', '_ASSIGN_FULL',
    '_store_var', '_apply_assignment_word', '_apply_for_loop', '_cwd_literal',
    '_cwd_targets', '_merge_cwds', '_apply_cd', '_command_local_cwds',
    '_protected_write_hit', '_mark_resolved', '_mark_path_word', '_mark_write_path_word',
    '_write_option_value', '_positional_write_words', '_mark_command_write_targets', '_mark_literal_path',
    '_py_func_name', '_py_str_value', '_chdir_cwds', '_analyze_python_code',
    '_js_string', '_js_split_plus', '_js_expr_value', '_js_first_args',
    '_analyze_node_code', '_analyze_generic_code', '_analyze_interpreter_code', '_analyze_embedded_code',
)

def _cwd_norm(p): return os.path.normpath(os.path.abspath(os.path.expanduser(str(p or os.getcwd()))))
def _uniq_paths(paths, limit=sg._CRED_LIMIT):
    out = []
    for p in paths:
        if p and p not in out and len(out) < limit: out.append(p)
    return out
def _cwd_state(cwd): return {"cwds": [sg._cwd_norm(cwd)], "prevs": [], "stack": [], "vars": {}, "links": {}}
def _state_copy(st):
    return {"cwds": list(st["cwds"]), "prevs": list(st["prevs"]), "stack": [list(x) for x in st["stack"]],
            "vars": dict(st.get("vars") or {}), "links": {k: tuple(v) for k, v in (st.get("links") or {}).items()}}
def _uniq_values(values, limit=sg._CRED_LIMIT):
    out = []
    for x in values:
        if x not in out and len(out) < limit: out.append(x)
    return out
def _state_merge(dst, src):
    dst["cwds"] = sg._uniq_paths(dst["cwds"] + src["cwds"])
    dst["prevs"] = sg._uniq_paths(dst["prevs"] + src["prevs"])
    if len(dst["stack"]) < len(src["stack"]): dst["stack"] = dst["stack"] + [list(x) for x in src["stack"][len(dst["stack"]):]]
    for name, vals in (src.get("vars") or {}).items():
        dst["vars"][name] = tuple(sg._uniq_values(list((dst.get("vars") or {}).get(name) or ()) + list(vals)))
    for link, targets in (src.get("links") or {}).items():
        dst["links"][link] = tuple(sg._uniq_values(list((dst.get("links") or {}).get(link) or ()) + list(targets)))
def _state_replace(dst, src):
    dst["cwds"], dst["prevs"], dst["stack"] = list(src["cwds"]), list(src["prevs"]), [list(x) for x in src["stack"]]
    dst["vars"] = dict(src.get("vars") or {})
    dst["links"] = {k: tuple(v) for k, v in (src.get("links") or {}).items()}
def _literal_unknown(w): return not w or "\0" in w or "$" in w or "`" in w or bool(re.search(r"[*?\[]", w))
def _expand_shell_word(w, st, home, limit=sg._CRED_WORD_LIMIT):
    s = str(w or "")
    if "\0" in s or "`" in s: return None
    if "$" not in s and sg._LIT_DOLLAR not in s: return [s]
    parts, lit, i = [], [], 0
    def flush():
        if lit: parts.append(("lit", "".join(lit))); lit.clear()
    while i < len(s):
        c = s[i]
        if c == sg._LIT_DOLLAR: lit.append(sg._LIT_DOLLAR); i += 1; continue
        if c != "$": lit.append(c); i += 1; continue
        m = re.match(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", s[i:]) or re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)", s[i:])
        if not m: return None
        flush(); parts.append(("var", m.group(1))); i += len(m.group(0))
    flush()
    out = [""]
    for kind, val in parts:
        if kind == "lit":
            out = [x + val for x in out]
            continue
        if val == "HOME": vals = (home,)
        elif val == "PWD": vals = tuple(st.get("cwds") or ()) or None
        else: vals = (st.get("vars") or {}).get(val)
        if vals is None: return None
        vals = list(vals) or [""]
        new = []
        for prefix in out:
            for v in vals:
                if len(new) >= limit: break
                new.append(prefix + v)
            if len(new) >= limit: break
        out = new
    return sg._uniq_values(out, limit)
def _shell_program_text(text): return str(text or "").replace(sg._LIT_DOLLAR, "$").replace(sg._LIT_TILDE, "~")
def _tilde_join(s, base, home):
    if s == "~": s = home
    elif s.startswith("~"):
        if not s.startswith("~/"): return ""
        s = os.path.join(home, s[2:].lstrip("/"))
    return os.path.normpath(s if os.path.isabs(s) else os.path.join(base, s))
_ASSIGN_FULL = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\+?)=(.*)$", re.S)
def _store_var(st, name, vals, append=False, certain=True):
    if vals is None:
        if certain: (st.get("vars") or {}).pop(name, None)
        return
    vals = list(vals)
    if append:
        old = list((st.get("vars") or {}).get(name) or [""])
        merged = []
        for a in old:
            for b in vals:
                if len(merged) >= sg._CRED_LIMIT: break
                merged.append(a + b)
            if len(merged) >= sg._CRED_LIMIT: break
        vals = merged
    if certain or name not in (st.get("vars") or {}):
        st["vars"][name] = tuple(sg._uniq_values(vals))
    else:
        st["vars"][name] = tuple(sg._uniq_values(list(st["vars"].get(name) or ()) + vals))
def _apply_assignment_word(st, w, home, certain=True):
    m = sg._ASSIGN_FULL.match(str(w or ""))
    if not m: return False
    vals = sg._expand_shell_word(m.group(3), st, home, sg._CRED_LIMIT)
    sg._store_var(st, m.group(1), vals, append=bool(m.group(2)), certain=certain)
    return True
def _apply_for_loop(st, words, home):
    if len(words) < 2 or words[0] != "for" or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", words[1] or ""): return False
    if len(words) < 3 or words[2] != "in": return True   # for x; do 用位置参数，静态算不出
    vals = []
    for raw in words[3:]:
        expanded = sg._expand_shell_word(raw, st, home, sg._CRED_LIMIT)
        if expanded is None: continue
        for val in expanded:
            vals.extend(sg._glob_word_values(val, st.get("cwds") or [], home))
            if len(vals) >= sg._CRED_LIMIT: break
        if len(vals) >= sg._CRED_LIMIT: break
    if vals: sg._store_var(st, words[1], sg._uniq_values(vals), certain=False)
    return True
def _cwd_literal(w, base, home):
    if sg._literal_unknown(w): return ""
    s = sg._shell_path_text(w, home)
    if not s or sg._literal_unknown(s): return ""
    if s == "~": s = home
    elif s.startswith("~"):
        if not s.startswith("~/"): return ""
        s = os.path.join(home, s[2:].lstrip("/"))
    return os.path.normpath(s if os.path.isabs(s) else os.path.join(base, s))
def _cwd_targets(word, bases, home, st=None):
    values = sg._expand_shell_word(word, st or {"vars": {}}, home, sg._CRED_LIMIT) if st is not None else [word]
    if values is None: return []
    return sg._uniq_paths([x for value in values for base in bases for x in [sg._cwd_literal(value, base, home)] if x])
def _merge_cwds(bases, new): return sg._uniq_paths(list(bases) + list(new))
def _apply_cd(st, args, home, certain=True, builtin="cd"):
    args = list(args)
    while args and args[0] in ("-L", "-P", "--"): args = args[1:]
    old = list(st["cwds"])
    if builtin == "popd":
        if not st["stack"]: return False
        targets = list(st["stack"].pop())
    elif builtin == "pushd" and not args:
        return False   # 无参数 pushd 是交换栈顶，静态形状不按它猜
    elif not args:
        targets = [home]
    elif args[0] == "-":
        targets = list(st["prevs"])
        if not targets: return False
    else:
        targets = sg._cwd_targets(args[0], old, home, st)
        if not targets: return False
    valid = all(sg._isdir_cached(t) for t in targets)
    st["prevs"] = old
    if certain and valid: st["cwds"] = sg._uniq_paths(targets)
    else: st["cwds"] = sg._merge_cwds(old, targets)
    if builtin == "pushd": st["stack"].append(old)
    return True
def _command_local_cwds(words, bases, home, st=None):
    if not words: return list(bases)
    cmd = os.path.basename(words[0]).casefold()
    out = list(bases)
    def move(word):
        nonlocal out
        targets = sg._cwd_targets(word, out, home, st)
        if targets: out = targets if all(sg._isdir_cached(t) for t in targets) else sg._merge_cwds(out, targets)
    if cmd == "git":
        i = 1
        takes = ("--git-dir", "--work-tree", "--namespace", "--exec-path", "-c")
        while i < len(words):
            x = words[i]
            if x == "-C" and i + 1 < len(words): move(words[i + 1]); i += 2; continue
            if x.startswith("-C") and len(x) > 2: move(x[2:]); i += 1; continue
            if x in takes: i += 2; continue
            if x.startswith("-") and x != "-": i += 1; continue
            break
    elif cmd == "make":
        for i, x in enumerate(words[1:], 1):
            if x == "-C" and i + 1 < len(words): move(words[i + 1])
            elif x.startswith("-C") and len(x) > 2: move(x[2:])
            elif x.startswith("--directory="): move(x.split("=", 1)[1])
            elif x == "--directory" and i + 1 < len(words): move(words[i + 1])
    elif cmd == "tar":
        for i, x in enumerate(words[1:], 1):
            if x == "-C" and i + 1 < len(words): move(words[i + 1])
            elif x.startswith("--directory="): move(x.split("=", 1)[1])
            elif x == "--directory" and i + 1 < len(words): move(words[i + 1])
    elif cmd == "env":
        end = sg._option_end(words, takes=("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0"), assignments=True, dash_option=True)
        for i, x in enumerate(words[1:end], 1):
            if x in ("-C", "--chdir") and i + 1 < len(words): move(words[i + 1])
            elif x.startswith("--chdir="): move(x.split("=", 1)[1])
            elif x.startswith("-C") and len(x) > 2: move(x[2:])
    return sg._uniq_paths(out)


def _protected_write_hit(hits, p):
    """Bash 写/删/改落到实例受保护路径或工作流 skill 根：实例目录除 _tmp、主人私聊守则、工作区、chat-ws/ 普通工作文件外的路径
    （含 hooks/、claude-settings.json、config.json、state/）一律拦；工作流 skill 根一律拦。"""
    inst = hits.get("_instance_root") or ""
    if not inst or not p: return
    cfg = hits.get("_cfg")
    cfg = cfg if isinstance(cfg, dict) else {}
    ri = sg._real(inst)
    if p == ri or p.startswith(ri.rstrip(os.sep) + os.sep):
        scratch_dir = os.path.join(ri, "_tmp")
        if p == scratch_dir or p.startswith(scratch_dir + os.sep): return
        chat_dir = os.path.join(ri, "chat-ws")
        if p.startswith(chat_dir + os.sep) and not sg._chat_ws_protected(ri, p): return
        rules = cfg.get("rules_file", "rules.md")
        if not isinstance(rules, str) or not rules.strip(): rules = "rules.md"
        rp = os.path.expanduser(rules)
        if not os.path.isabs(rp): rp = os.path.join(ri, rp)
        if hits.get("_private_owner") and p == sg._real(rp): return
        wd = cfg.get("workdir")
        if isinstance(wd, str) and wd.strip():
            wp = os.path.expanduser(wd)
            if not os.path.isabs(wp): wp = os.path.join(ri, wp)
            wp = sg._real(wp)
            # 工作区必须在实例目录里面且目标不是实例受保护路径；等于实例根或是实例根的上级祖先（workdir=/tmp）不能豁免
            if (wp != ri and wp.startswith(ri.rstrip(os.sep) + os.sep) and (p == wp or p.startswith(wp + os.sep))
                    and not sg._instance_core_protected(ri, p)): return
        hits["instance_path"] = True
        return
    try: roots = sg.workflow_roots(cfg, inst)
    except Exception:
        hits["instance_path"] = True
        roots = (os.sep,)
    if any(sg.under(p, r) for r in roots): hits["instance_path"] = True

def _mark_resolved(hits, p, home, target, read=True, collect=True, instance_ok=False, boundary_only=False):
    # 读落点落在凭据里才拦；写只拦实例受保护路径（_protected_write_hit）、自己这次 Claude 会话的输出（只读放行）和
    # ~/.gemini（它的技能/说明只读白名单，写也拦）；别的凭据目录写的和主线一样放行（写 ~/.claude/skills、~/.ssh、~/.config 不是读凭据）。
    if read:
        _ok = hits.get("read_ok")
        inst = hits.get("_instance_root") or ""
        private_inst = bool(inst) and sg._instance_private(p, inst, read=True)
        if boundary_only:
            # ls/find/tree 列目录只收路径给带范围成员和定时任务判读边界，不触发凭据/实例配置/实例边界拦截。
            # 实例私密路径不看 read_ok 过滤，交给 shell_read_boundary_deny 首行按实例边界拒（绝不给申请命令）。
            if collect and (private_inst or not (_ok and _ok(p))):
                rp = hits.setdefault("read_paths", set())
                if p not in rp:
                    if len(rp) >= 256: hits["read_failed"] = True
                    else: rp.add(p)
            return
        if private_inst:
            if not (instance_ok and sg._instance_release_script(p, inst)): hits["instance_path"] = True
        else:
            if collect and not (_ok and _ok(p)):
                rp = hits.setdefault("read_paths", set())
                if p not in rp:
                    if len(rp) >= 256: hits["read_failed"] = True
                    else: rp.add(p)
        if sg.in_cred_dir(p, home, read=True): hits["credentials"] = True
    else:
        sg._protected_write_hit(hits, p)
        if sg._in_gemini_dir(p, home): hits["credentials"] = True
        if sg._own_claude_output(p, home): hits["claude_output_write"] = True
    if target and p == target: hits["instance_config"] = True
def _mark_path_word(hits, w, cwds, home, target, rx, st=None, read=True, collect=True, instance_ok=False, boundary_only=False):
    values = sg._expand_shell_word(w, st, home) if st is not None else [str(w or "")]
    if values is None:
        if hits.get("classify") and ("\0" in str(w) or re.search(r"\$(?:[A-Za-z_{]|'[A-Za-z_{])", str(w))): hits["unclassified"] = True
        values = [str(w or "")]   # 算不出变量时退回原来的保守写法：只看变量前面已经定下来的目录部分
    seen = set()
    for value in values:
        expanded_values = [value]
        if sg._path_patternish(value):
            expanded_values, glob_hits = sg._glob_word_scan(value, cwds, home, target=target)
            if not boundary_only:
                if read and glob_hits["credentials"]: hits["credentials"] = True
                if glob_hits["instance_config"]: hits["instance_config"] = True
        for expanded in expanded_values:
            s = sg._shell_path_text(expanded, home)
            if not s or s == "-": continue
            text_hit = bool(rx.match(s.casefold()))
            own_output = False
            for base in cwds:
                key = (s, base)
                if key in seen: continue
                seen.add(key)
                p = sg._resolve_shell_path(s, base, home, need_sep=False, links=(st or {}).get("links"))
                if p:
                    own_output = own_output or sg._own_claude_output(p, home)
                    sg._mark_resolved(hits, p, home, target, read=read, collect=collect, instance_ok=instance_ok, boundary_only=boundary_only)
                # 实例里的私密名字是指向实例外的软链时，上面按解开的落点判就漏了：按词面再判一遍，不给脚本豁免。
                if read and not boundary_only and sg._instance_private_literal(os.path.join(base, sg._literal_home(s, home)), hits.get("_instance_root")):
                    hits["instance_path"] = True
            if read and text_hit and not own_output and not boundary_only: hits["credentials"] = True
def _mark_write_path_word(hits, w, cwds, home, st=None, follow_links=True):
    values = sg._expand_shell_word(w, st, home) if st is not None else [str(w or "")]
    if values is None: values = [str(w or "")]
    for value in values:
        for expanded in sg._glob_word_values(value, cwds, home) if sg._path_patternish(value) else [value]:
            s = sg._shell_path_text(expanded, home)
            if not s or s == "-": continue
            for base in cwds:
                p = sg._resolve_shell_path(s, base, home, need_sep=False, links=(st or {}).get("links") if follow_links else None)
                if p: sg._protected_write_hit(hits, p)
                if p and sg._in_gemini_dir(p, home): hits["credentials"] = True
                if p and sg._own_claude_output(p, home): hits["claude_output_write"] = True
def _write_option_value(cmdword, args, i):
    w = str(args[i] or "")
    if cmdword in ("cp", "mv", "ln", "install"):
        if w in ("-t", "--target-directory") and i + 1 < len(args): return args[i + 1]
        if w.startswith("--target-directory="): return w.split("=", 1)[1]
    return ""
def _positional_write_words(cmdword, args):
    vals, end, skip = [], False, False
    takes = ("-S", "--suffix", "-b", "--backup")
    for i, w in enumerate(args):
        if skip: skip = False; continue
        x = str(w or "")
        if not end and x == "--": end = True; continue
        if not end and x in takes: skip = True; continue
        if not end and any(x.startswith(o + "=") for o in takes if o.startswith("--")): continue
        if not end and x.startswith("-") and x != "-": continue
        vals.append((i, x))
    if cmdword in ("cp", "mv", "ln", "scp", "rsync", "install"):
        return [vals[-1][1]] if vals else []
    if cmdword == "tee": return [x for _i, x in vals]
    return []
def _mark_command_write_targets(hits, cmdword, args, cwds, home, st=None):
    if cmdword == "dd":
        for w in args:
            if str(w).startswith("of="): sg._mark_write_path_word(hits, str(w).split("=", 1)[1], cwds, home, st)
        return
    follow = cmdword != "ln"
    for i, w in enumerate(args):
        v = sg._write_option_value(cmdword, args, i)
        if v: sg._mark_write_path_word(hits, v, cwds, home, st, follow_links=follow)
    for w in sg._positional_write_words(cmdword, args): sg._mark_write_path_word(hits, w, cwds, home, st, follow_links=follow)
def _mark_literal_path(hits, s, cwds, home, target, rx, read=True):
    s = str(s or "")
    if not s or "\0" in s or len(s) > 4096: return
    for base in cwds:
        p = sg._realpath_shell(s if os.path.isabs(s) else os.path.join(base, s))
        sg._mark_resolved(hits, p, home, target, read=read)
        if not read and os.path.isabs(s) and sg.in_cred_dir(p, home, read=True): hits["credentials"] = True
def _py_func_name(node):
    import ast
    if isinstance(node, ast.Name): return node.id
    if isinstance(node, ast.Attribute):
        base = sg._py_func_name(node.value)
        return (base + "." if base else "") + node.attr
    return ""
def _py_str_value(node, home):
    import ast
    if isinstance(node, ast.Constant) and isinstance(node.value, str): return node.value
    if isinstance(node, ast.JoinedStr):
        parts = [sg._py_str_value(x, home) for x in node.values]
        return "".join(parts) if all(x is not None for x in parts) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        a, b = sg._py_str_value(node.left, home), sg._py_str_value(node.right, home)
        if a is None or b is None: return None
        return os.path.join(a, b) if isinstance(node.op, ast.Div) else a + b
    if isinstance(node, ast.Call):
        name = sg._py_func_name(node.func)
        vals = [sg._py_str_value(x, home) for x in node.args]
        if name in ("Path", "PurePath", "pathlib.Path", "pathlib.PurePath") and vals: return vals[0]
        if name.endswith("expanduser"):
            x = vals[0] if vals and vals[0] is not None else None
            if x is None and isinstance(node.func, ast.Attribute): x = sg._py_str_value(node.func.value, home)
            if x is None: return None
            if x == "~": return home
            if x.startswith("~/"): return os.path.join(home, x[2:].lstrip("/"))
            return x
        if name.endswith("join") and vals and all(x is not None for x in vals): return os.path.join(*vals)
        if name.endswith("Path.home") or name == "Path.home": return home
    if isinstance(node, ast.Subscript):
        base = sg._py_func_name(node.value)
        key = sg._py_str_value(node.slice, home)
        if base == "os.environ" and key == "HOME": return home
    return None
def _chdir_cwds(cwds, word, home):
    targets = sg._cwd_targets(word, cwds, home)
    if not targets: return list(cwds)
    return targets if all(sg._isdir_cached(t) for t in targets) else sg._merge_cwds(cwds, targets)
def _analyze_python_code(hits, code, cwds, home, target, rx):
    import ast
    local = list(cwds)
    try: tree = ast.parse(str(code or ""))
    except (SyntaxError, ValueError) as e:
        raise ValueError("python -c code is not parseable") from e   # 切不开时交给外层失败关闭；跑不起来的代码不拿半套正则猜
    fs_names = {"open", "Path", "listdir", "scandir", "walk", "copyfile", "copy", "copy2", "move", "read_text", "read_bytes"}
    write_names = {"write_text", "write_bytes", "unlink", "remove", "removedirs", "rename", "replace", "touch", "mkdir", "makedirs", "rmdir",
                   "rmtree", "chmod", "chown", "lchmod", "lchown"}
    class Visit(ast.NodeVisitor):
        def visit_Call(self, node):
            nonlocal local
            name = sg._py_func_name(node.func)
            base = name.rsplit(".", 1)[-1]
            vals = [sg._py_str_value(x, home) for x in node.args]
            owner = sg._py_str_value(node.func.value, home) if isinstance(node.func, ast.Attribute) else None
            write = base in write_names
            if base == "open" and len(vals) > 1 and vals[1] and any(ch in vals[1] for ch in "wax+"): write = True
            if name.endswith("os.chdir") or base == "chdir":
                if vals and vals[0] is not None: local = sg._chdir_cwds(local, vals[0], home)
            elif base in ("rename", "replace", "move"):
                for v in vals[:2]:
                    if v is not None: sg._mark_literal_path(hits, v, local, home, target, rx, read=False)
            elif base in ("symlink", "link"):
                if len(vals) > 1 and vals[1] is not None: sg._mark_literal_path(hits, vals[1], local, home, target, rx, read=False)
            elif base in ("copy", "copy2", "copyfile", "copyfileobj"):
                if vals and vals[0] is not None: sg._mark_literal_path(hits, vals[0], local, home, target, rx, read=True)
                if len(vals) > 1 and vals[1] is not None: sg._mark_literal_path(hits, vals[1], local, home, target, rx, read=False)
            elif base in fs_names or base in write_names:
                path = owner if owner is not None and base in ("read_text", "read_bytes", "write_text", "write_bytes", "unlink", "remove", "rename", "replace", "touch", "mkdir", "makedirs", "rmdir", "removedirs") else (vals[0] if vals else None)
                if path is not None: sg._mark_literal_path(hits, path, local, home, target, rx, read=not write)
            self.generic_visit(node)
    Visit().visit(tree)
def _js_string(x):
    x = str(x or "")
    if len(x) < 2 or x[0] not in ("'", '"') or x[-1] != x[0]: return ""
    body, out, i = x[1:-1], [], 0
    simple = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
    while i < len(body):
        c = body[i]
        if c != "\\": out.append(c); i += 1; continue
        if i + 1 >= len(body): break
        n = body[i + 1]
        if n in simple: out.append(simple[n]); i += 2; continue
        width, base = (2, 16) if n == "x" else ((4, 16) if n == "u" else (0, 0))
        digits = body[i + 2:i + 2 + width] if width else ""
        if width and len(digits) == width and re.fullmatch(r"[0-9A-Fa-f]{%d}" % width, digits):
            out.append(chr(int(digits, base))); i += 2 + width; continue
        out.append(n); i += 2
    return "".join(out)
def _js_split_plus(expr):
    """只按括号/引号外的 + 拆开一个简单 JS 字符串表达式。"""
    out, cur, depth, quote, esc = [], [], 0, "", False
    for c in str(expr or ""):
        if esc: cur.append(c); esc = False; continue
        if c == "\\" and quote != "'": cur.append(c); esc = True; continue
        if quote:
            cur.append(c)
            if c == quote: quote = ""
            continue
        if c in ("'", '"', "`"): quote = c; cur.append(c); continue
        if c in "([{": depth += 1; cur.append(c); continue
        if c in ")]}": depth = max(0, depth - 1); cur.append(c); continue
        if c == "+" and depth == 0:
            out.append("".join(cur)); cur = []; continue
        cur.append(c)
    out.append("".join(cur))
    return out

def _js_expr_value(expr, home):
    """凭据护栏认得的一小段 JS 字符串表达式：字面量相加，外加 os.homedir()/process.env.HOME。"""
    vals = []
    for part in sg._js_split_plus(expr):
        x = str(part or "").strip()
        while x.startswith("(") and x.endswith(")") and len(x) > 1: x = x[1:-1].strip()
        if len(x) >= 2 and x[0] in ("'", '"') and x[-1] == x[0]:
            vals.append(sg._js_string(x)); continue
        if re.fullmatch(r"(?:require\(\s*['\"]os['\"]\s*\)\s*\.\s*)?homedir\s*\(\s*\)", x): vals.append(home); continue
        if re.fullmatch(r"(?:require\(\s*['\"]os['\"]\s*\)\s*\.\s*)?os\s*\.\s*homedir\s*\(\s*\)", x): vals.append(home); continue
        if x == "process.env.HOME": vals.append(home); continue
        return None
    return "".join(vals)

def _js_first_args(text, names):
    """扫出指定 JS 函数调用的第一个参数表达式（不做完整 JS 语法分析，括号、引号内逗号不算）。"""
    pat = re.compile(r"\b(" + "|".join(re.escape(x) for x in names) + r")\s*\(", re.S)
    for m in pat.finditer(str(text or "")):
        i, depth, quote, esc, buf = m.end(), 1, "", False, []
        while i < len(text) and depth:
            c = text[i]
            if esc: buf.append(c); esc = False; i += 1; continue
            if c == "\\" and quote != "'": buf.append(c); esc = True; i += 1; continue
            if quote:
                buf.append(c)
                if c == quote: quote = ""
                i += 1; continue
            if c in ("'", '"', "`"): quote = c; buf.append(c); i += 1; continue
            if c in "([{": depth += 1; buf.append(c); i += 1; continue
            if c in ")]}":
                depth -= 1
                if not depth: break
                buf.append(c); i += 1; continue
            if c == "," and depth == 1: break
            buf.append(c); i += 1
        yield m.group(1), "".join(buf)

def _analyze_node_code(hits, code, cwds, home, target, rx):
    local = list(cwds)
    names = ("process.chdir", "chdir", "readFileSync", "openSync", "createReadStream", "readdirSync")
    for func, expr in sg._js_first_args(str(code or ""), names):
        val = sg._js_expr_value(expr, home)
        if val is None: continue
        if func.endswith("chdir"): local = sg._chdir_cwds(local, val, home)
        else: sg._mark_literal_path(hits, val, local, home, target, rx)
def _analyze_generic_code(hits, code, cwds, home, target, rx):
    text = str(code or "")
    local = list(cwds)
    for m in re.finditer(r"\bchdir\s*\(\s*(['\"])(.*?)\1", text, re.S): local = sg._chdir_cwds(local, m.group(2), home)
    for m in re.finditer(r"(?:open|read|readfile)\s*\(?\s*(['\"])(\.{1,2}/[^'\"]+|/[^'\"]+|~/[^'\"]+|config\.json)\1", text, re.S | re.I):
        sg._mark_literal_path(hits, m.group(2), local, home, target, rx)
def _analyze_interpreter_code(hits, cmdword, args, cwds, home, target, rx, st=None):
    flags = sg._code_flags(cmdword)
    for i, w in enumerate(args):
        if w in flags and i + 1 < len(args): raw_code = args[i + 1]
        elif cut := next((f for f in flags if w.startswith(f) and len(w) > len(f)), ""): raw_code = w[len(cut):]
        else: continue
        vals = sg._expand_shell_word(raw_code, st, home) if st is not None else [raw_code]
        for raw in (vals or [raw_code]):
            code = sg._shell_program_text(raw)
            if cmdword in ("python", "python3"): sg._analyze_python_code(hits, code, cwds, home, target, rx)
            elif cmdword == "node": sg._analyze_node_code(hits, code, cwds, home, target, rx)
            else: sg._analyze_generic_code(hits, code, cwds, home, target, rx)
def _analyze_embedded_code(hits, cmdword, args, cwds, home, target, rx, st=None):
    """解释器带着内嵌代码、粗规则却没把它当读文件的程序：代码粘在开关后面（perl -e'…'、node -p"…"、python3 -c"…"），
    或者是不读文件的 osascript -e。粗规则只认开关和代码分成两个词的写法，这里补上：代码里出现凭据路径照内嵌代码拦，再按解释器分析一遍字面路径。"""
    flags = sg._code_flags(cmdword)
    for i in sorted(sg._interp_code_indexes(cmdword, args)):
        w = str(args[i] or "") if i < len(args) else ""
        attached = next((f for f in flags if w.startswith(f) and len(w) > len(f)), "")
        raw_code = w[len(attached):] if attached else w
        vals = sg._expand_shell_word(raw_code, st, home) if st is not None else [raw_code]
        for raw in (vals or [raw_code]):
            code = sg._shell_program_text(raw)
            # 引号里的 $HOME shell 不展开，代码自己（osascript 起的 sh、expandvars）会展开：搜文字前先换成家目录，和 sighting 同一个写法
            text_hit = rx.search(code.replace("${HOME}", home).replace("$HOME", home).casefold())
            if text_hit: hits["credentials"] = True
            if cmdword in ("python", "python3"): sg._analyze_python_code(hits, code, cwds, home, target, rx)
            elif cmdword == "node": sg._analyze_node_code(hits, code, cwds, home, target, rx)
            else: sg._analyze_generic_code(hits, code, cwds, home, target, rx)
