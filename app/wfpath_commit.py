"""wfpath 拆出的敏感改动部件：私密路径规则、Bash 隐私命中判定、发往公开仓库的文字和提交说明检查。

Input:  wf（门面全局名字代理）；工具入参、配置、名字表和待发文字
Output:  private_hit / post_private_hits / commit_msg_hits 等隐私与提交说明检查；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：用到门面/别的部件的名字一律经 wf.X 现取
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['_claude_under', '_claude_projects_root', '_claude_transcript_project', 'claude_hook_project', 'claude_hook_session', 'claude_output_in_project', 'claude_output_resolved', 'claude_output_path', 'claude_output_shell_redacted', 'private_rules', 'is_private', 'link_hops', 'named_private', 'credential_hit', '_claude_project_write_redacted', 'private_hit', 'post_private_hits', 'post_private_clean', 'post_generic', 'commit_msg_hits', 'commit_msg_why', 'commit_msg_capped', 'commit_msg_failed', 'commit_msg_service_silent', 'commit_msg_service_partial', 'commit_msg_names_unreadable']

def _claude_under(p, root):
    return bool(root) and (p == root or p.startswith(root.rstrip(os.sep) + os.sep))

def _claude_projects_root(home):
    return wf.real_or_literal(os.path.join(home, ".claude", "projects"))

def _claude_transcript_project(transcript, home):
    """从 Claude 钩子输入的 transcript_path 认它属于 projects 下哪个工作目录名字。主会话是 <名>/<会话>.jsonl；
    子任务自己的记录是 <名>/<会话>/subagents|tool-results/<文件>.jsonl，两种都认到同一个会话目录。形状不对返回空串。"""
    s = os.path.expanduser(str(transcript or ""))
    if not s or not os.path.isabs(s) or not s.endswith(".jsonl"): return ""
    root, p = wf._claude_projects_root(home), wf.real_or_literal(s)
    if not wf._claude_under(p, root): return ""
    parts = os.path.relpath(p, root).split(os.sep)
    if len(parts) == 2 and parts[1].endswith(".jsonl") and parts[1] != ".jsonl": return os.path.join(root, parts[0])
    if len(parts) == 4 and parts[2] in ("subagents", "tool-results") and parts[3].endswith(".jsonl") and parts[3] != ".jsonl":
        return os.path.join(root, parts[0])
    return ""

def claude_hook_project(hook, home=None):
    """这次 Claude 形状的钩子输入属于 ~/.claude/projects 下哪个工作目录名字。优先 transcript_path；没有它时用 session_id + cwd
    按 Claude 的目录名拼，只有这个会话目录真实存在才算推出来。推不出返回空串（调用方按不放行处理）。"""
    if not isinstance(hook, dict): return ""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    transcript = hook.get("transcript_path")
    return wf._claude_hook_project_cached(home, transcript if isinstance(transcript, str) else "",
                                       str(hook.get("session_id") or ""), str(hook.get("cwd") or ""))

def claude_hook_session(hook, home=None):
    """这次 Claude 钩子输入自己的会话号。优先从 transcript_path 的形状取（主会话和子任务记录都认）；没有它再用 session_id，只收单层目录名。"""
    if not isinstance(hook, dict): return ""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    transcript = hook.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        s = os.path.expanduser(transcript)
        root, p = wf._claude_projects_root(home), wf.real_or_literal(s)
        if s.endswith(".jsonl") and os.path.isabs(s) and wf._claude_under(p, root):
            parts = os.path.relpath(p, root).split(os.sep)
            if len(parts) == 2 and parts[1].endswith(".jsonl"): return parts[1][:-len(".jsonl")]
            if len(parts) == 4 and parts[2] in ("subagents", "tool-results"): return parts[1]
    sid = str(hook.get("session_id") or "")
    return "" if not sid or sid in (".", "..") or os.sep in sid or "\0" in sid else sid

def claude_output_in_project(q, project):
    """q 已经是真实落点、project 已经认好时：是不是 project/<任意会话>/subagents 或 tool-results 里的东西。形状判断只有这一份。"""
    if not project: return False
    q = os.path.normpath(str(q or ""))
    root = wf.real_or_literal(project)
    if not wf._claude_under(q, root): return False
    parts = os.path.relpath(q, root).split(os.sep)
    return len(parts) >= 2 and bool(parts[0]) and parts[0] not in (".", "..") and parts[1] in ("subagents", "tool-results")

def claude_output_resolved(q, hook, home=None):
    """q 已经是真实落点时的判定主体；claude_output_path 负责把未解软链的输入落成 q。Bash/结构化读在 scope_guard 里都走这里，不另写一份。"""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    return wf.claude_output_in_project(q, wf.claude_hook_project(hook, home))

def claude_output_path(path, hook, home=None):
    """真实落点是不是这次会话所在工作目录的 Claude 后台子任务输出/工具结果：projects/<同一个名>/<任意会话>/subagents 或 tool-results 里。
    同目录下的旧会话算同一个任务工作树的记录；会话目录自己、主会话 jsonl、别的项目、经软链绕到别处的落点都不算。path 可以是未解软链的输入，这里取真实落点。"""
    return wf.claude_output_resolved(wf.real_or_literal(os.path.expanduser(str(path or ""))), hook, home)

def claude_output_shell_redacted(cmd, hook, home=None):
    """把 Bash 命令文字里完整写出来的、自己的 Claude 子任务输出路径换成记号，供 private_hit 比私密路径规则。
    先 cd 进自己这次会话目录（或它的 subagents/、tool-results/）再读相对路径时，cd 目标也换成记号；后面的相对路径由 scope_guard 按真实落点判。
    只处理 shlex 能整齐拆开、路径独立成词的简单写法；拆不开、带输出重定向前缀、靠变量/拼接/通配写出的不换（只会多拦）。
    输出形状判定仍然只有 claude_output_path 一份。"""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    text = str(cmd or "")
    base = wf.real_or_literal(str((hook or {}).get("cwd") or os.getcwd()))
    project, session = wf.claude_hook_project(hook, home), wf.claude_hook_session(hook, home)
    session_dir = os.path.join(project, session) if project and session else ""
    if not project: return text   # 认不出这次调用属于哪个工作目录就没有可放行的 output；长命令不为这份空名单逐个词解路径
    if ".claude" not in text and "claude-" not in text: return text   # 要用记号盖住的只有命令文字里直接写出的配置目录/Claude 临时 output；相对路径本身不会触发私密路径文字
    lex = shlex.shlex(text, posix=True)
    lex.whitespace_split, lex.commenters = True, ""
    try: words = list(lex)
    except ValueError: return text

    def resolved(w, base):
        cand = str(w or "")
        if cand.startswith(("$HOME/", "${HOME}/")): cand = os.path.join(home, cand.split("/", 1)[1])
        else: cand = os.path.expanduser(cand)
        if not os.path.isabs(cand): cand = os.path.join(base, cand)
        return wf.real_or_literal(cand)

    own_cd_dirs = {session_dir, os.path.join(session_dir, "subagents"), os.path.join(session_dir, "tool-results")} if session_dir else set()
    cd_words, cd_base = set(), base
    for wi, w in enumerate(words[:-1]):
        if w != "cd": continue
        j = wi + 1
        while j < len(words) and words[j] in ("-L", "-P", "--"): j += 1
        if j >= len(words): continue
        q = resolved(words[j], cd_base)
        if q in own_cd_dirs: cd_words.add(words[j])
        if os.path.isdir(q): cd_base = q

    out = text
    redir_out = re.compile(r"^\d*(?:>>?|&>|>&)$")
    for wi, w in sorted(enumerate(words), key=lambda x: len(x[1]), reverse=True):
        if not w or re.match(r"^\d*(?:>>?|&>|>&)", w): continue   # 连写的输出重定向目标不换：写仍按私密路径拦
        if wi and redir_out.match(words[wi - 1]): continue   # 分成两个词的也一样
        if w not in cd_words and ".claude" not in w and "claude-" not in w: continue   # 别的相对路径/软链名字本来就不会触发私密路径文字，不用逐个 realpath
        q = resolved(w, base)
        if w not in cd_words and not wf.claude_output_path(q, hook, home): continue
        pat = re.compile("(^|[\\s\"'])" + re.escape(w) + "(?=$|[\\s\"'])")
        out = pat.sub(r"\1<claude-output>", out)
    return out

def private_rules(cfg):
    """config.json 的 private.paths 拆成（字面路径的真实路径，正则）。字面路径按存在的算，正则照样编进去（字面路径当正则也匹配自己）。
    正则写错抛 ValueError：私密路径是安全边界，不能编不过就当这条不存在。"""
    priv = (cfg or {}).get("private", {}) if isinstance(cfg, dict) else {}
    raw = priv.get("paths", []) if isinstance(priv, dict) else []
    lang = wf.cfg_lang(cfg)
    if not isinstance(priv, dict) or not isinstance(raw, list): raise ValueError(wf._i18n().tr(lang, "cfgregex.shape.private_list"))
    for i, p in enumerate(raw, 1):
        if not isinstance(p, str): raise ValueError(wf._i18n().tr(lang, "cfgregex.shape.private_item", index=i))
    pats = [wf.X(p) for p in raw]
    rx = [wf._rx_compile(f"private.paths[{i}]", p, lang) for i, p in enumerate(pats, 1)]
    lits = [wf.real_or_literal(p) for p in pats if p.startswith("/") and os.path.lexists(p)]
    return lits, rx

def is_private(p, rules):
    """这个真实路径是不是私密的：在字面私密路径下面，或者被私密正则匹配上。"""
    lits, rx = rules
    return wf.under(p, lits) or any(x.search(p) or x.search(p + "/") for x in rx)

def link_hops(p, hops=40):
    """软链接一环一环指到哪：每一环写的路径、真正走到的路径，最后一个是真实路径。绕圈的、断的走到哪算哪。"""
    out, end = [], wf.real_or_literal(p)
    while len(out) < hops:
        try: to = os.path.join(os.path.dirname(p), os.readlink(p)).rstrip("/") or "/"
        except OSError: break
        d, name = os.path.split(to)
        p = wf.real_or_literal(to) if name in ("", ".", "..") else os.path.join(wf.real_or_literal(d), name)
        out += [os.path.normpath(to), p]
    return [h for h in dict.fromkeys(out) if h != end] + [end]

def named_private(p, rules):
    """按写法（不解析软链接）看是不是私密的：自己和每一级上级里有软链接时，链接的名字、链上每一环也算。"""
    p = os.path.normpath(os.path.abspath(p))
    if wf.is_private(wf.real_or_literal(p), rules) or any(x.search(p) or x.search(p + "/") for x in rules[1]): return True
    parts = p.split(os.sep)
    for i in range(2, len(parts) + 1):
        q = os.sep.join(parts[:i])
        if os.path.islink(q) and any(wf.is_private(h, rules) for h in wf.link_hops(q)): return True
    return False

def credential_hit(p, cfg):
    """真实路径 p 是不是落在 config.json 的 credential_paths 里。相对写法按 git_guard 的字符串命中兜底。"""
    for raw in (cfg or {}).get("credential_paths") or []:
        q = wf.X(raw).rstrip(os.sep)
        if not q: continue
        if os.path.isabs(q):
            if wf.under(p, [wf.real_or_literal(q)]): return True
        elif q in p: return True
    return False

def _claude_project_write_redacted(cmd, home):
    """Bash 里写到 ~/.claude/projects 下文件（rm/chmod/truncate/touch/mkdir/重定向写等）是写会话记录，不是读它：
    只把这条命令里属于写目标、又落在 ~/.claude/projects 的词换成中性记号，读命令、源文件和文字里提到的路径原样留着。
    只认 shlex 能拆开的普通写法；拆不开、看不懂的一律原样返回，照旧按文字拦。"""
    text = str(cmd or "")
    if not text or ".claude" not in text: return text
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|<>()")
        lex.whitespace_split = True; lex.commenters = ""
        toks = list(lex)
    except ValueError:
        return text
    root = os.path.normpath(os.path.join(os.path.expanduser(home), ".claude", "projects"))

    def is_proj(tok):
        s = str(tok or "").replace("${HOME}", home).replace("$HOME", home)
        if s == "~": s = home
        elif s.startswith("~/"): s = os.path.join(home, s[2:])
        if not os.path.isabs(s): return False
        s = os.path.normpath(s)
        return s == root or s.startswith(root + os.sep)

    def is_redir(tok):
        return bool(tok) and ">" in tok and all(c in "<>&" for c in tok) or bool(tok) and tok in ("<", ">", ">>", "<<", "<>", "<<<")

    segs, cur = [], []
    for t in toks:
        if t in wf._SHELL_BREAK:
            if cur: segs.append(cur); cur = []
        else:
            cur.append(t)
    if cur: segs.append(cur)
    changed = False
    out = []
    for seg in segs:
        redir_targets, ops = set(), set()
        for i, t in enumerate(seg):
            if is_redir(t):
                ops.add(i)
                if i + 1 < len(seg) and ">" in t and t != "<>": redir_targets.add(i + 1)
        words = [i for i in range(len(seg)) if i not in ops and i not in redir_targets]
        cmdword = seg[words[0]] if words else ""
        base = os.path.basename(cmdword)
        args = [i for i in words[1:]]
        targets = set(redir_targets)
        plain = {"rm", "rmdir", "unlink", "shred", "truncate", "chmod", "chown", "chgrp", "touch", "mkdir"}
        if base in plain:
            targets.update(i for i in args if not str(seg[i]).startswith("-"))
        elif base == "tee":
            targets.update(i for i in args if not str(seg[i]).startswith("-"))
        elif base in ("sed", "perl"):
            inplace = any((str(seg[i]) in ("--in-place", "--in-place=") or (str(seg[i]).startswith("--in-place=")) or
                           (str(seg[i]).startswith("-") and not str(seg[i]).startswith("--") and "i" in str(seg[i])[1:]))
                          for i in args)
            if inplace: targets.update(i for i in args if not str(seg[i]).startswith("-"))
        elif base in ("cp", "install", "mv", "ln"):
            positional = [i for i in args if not str(seg[i]).startswith("-")]
            if positional: targets.add(positional[-1])
        for i in targets:
            if is_proj(seg[i]): seg[i] = "<claude-projects-write>"; changed = True
        out.extend(seg)
    return " ".join(out) if changed else text

def private_hit(tool, ti, cfg, inst, home, scope_read=(), hook=None):
    """隐私钩子按路径规则的判定：hooks/private_guard.py 拦工具调用、失败回执的服务注（tasks_run.private_denied）分清是谁拦的，两边共用这一份判法
    （各写一套时服务这边漏过“搜索根目录正好写在命令末尾”，就把它误报成权限范围拦的）。返回：
    ("path", "") 入参里写到私密路径；("root", 那条搜索根目录) 对搜索根目录整个翻、整个搜；("rewrite", 改写后的命令) rg/grep 搜根目录，改成跳过私密目录后放行；
    ("", "") 不拦。cfg 是 config 的 private 段；inst 是实例目录（钩子取 FCB_CONFIG 的目录，不解析软链）；scope_read 是范围-读明确列的路径（真实路径，换成记号再比）。
    写入类工具（WRITE_TOOLS）只按写到哪判：正文（content、old_string 这些）是文字，里面写到私密路径不是在读它（成员写探测笔记时提到路径的字面量，以前被当成读拦了）；
    Bash 的命令行按文字判，行末 heredoc 的正文先剥掉（cut_heredocs，一份判法）：正文是交给程序的话，里面写到私密路径不是在读它；改写搜索命令时正文原样留着。"""
    X = lambda p: home + p[1:] if p.startswith("~") else p
    original = ti.get("command")   # Bash 的原命令：改写 rg/grep 时从它改，heredoc 的正文不丢
    if hook and tool not in wf.WRITE_TOOLS:
        ti = dict(ti)
        base = str((hook or {}).get("cwd") or os.getcwd())
        for k in wf.PATH_KEYS:
            v = ti.get(k)
            if not isinstance(v, str) or not v: continue
            x = os.path.expanduser(v)
            x = x if os.path.isabs(x) else os.path.join(base, x)
            if wf.claude_output_path(x, hook, home): ti[k] = "<claude-output>"
        if tool == "Bash" and isinstance(original, str): ti["command"] = wf.claude_output_shell_redacted(original, hook, home)
    raw = ti.get("command")
    if tool == "Bash" and isinstance(raw, str):
        head = wf.cut_heredocs(raw)[0]
        ti = dict(ti, command=wf._claude_project_write_redacted(head, home))
    text = " ".join(str(v) for k, v in ti.items() if isinstance(v, (str, int)) and (tool not in wf.WRITE_TOOLS or k in wf.PATH_KEYS))
    for k in wf.PATH_KEYS:   # 名字看不出来的软链接，落点也要看
        if isinstance(ti.get(k), str) and ti[k]: text += " " + os.path.realpath(os.path.expanduser(ti[k]))
    text = text.replace("${HOME}", home).replace("$HOME", home)
    text = re.sub(r"(?<![\w/])~(?=/|\s|$)", home, text)
    for r in scope_read: text = re.sub(re.escape(r) + r"(?=/|\s|$|['\"])", "<in-scope>", text)
    for pat in list(cfg.get("paths") or []) + ([os.path.join(inst, d) for d in ("state", "logs", "inbox/private")] if inst else []):
        p = X(pat)
        if p in text or wf._rx_hit(p, text): return "path", ""
    roots = cfg.get("search_roots") or []
    if tool == "Bash":
        cmd, new = str(ti.get("command") or ""), original if isinstance(original, str) else ""
        for sr in roots:
            root = X(sr["root"]).rstrip("/")
            whole = r"(" + re.escape(root) + r"|" + re.escape(sr["root"].rstrip("/")) + r")/?(?=[\s'\";&|)]|$)"
            cd_root = re.search(r"\bcd\s+(" + re.escape(root) + r"|" + re.escape(sr["root"].rstrip("/")) + r")/?(\s|&|;|$)", cmd)
            if not (re.search(whole, text) or cd_root): continue
            if re.search(r"\b(ag|ack|find|fd|tree|ls\s+-\w*R|cat\s+\*|xargs)\b", cmd): return "root", sr
            rg_ex = " ".join("--glob '!" + g + "'" for g in sr.get("exclude", []))
            new = re.sub(r"\brg(\s)", lambda m: "rg " + rg_ex + m.group(1), new)
            new = re.sub(r"\b(e?grep)(\s)", lambda m: m.group(1) + " " + " ".join(("--exclude-dir=" + g[:-3].split("/")[-1]) if g.endswith("/**") else ("--exclude='" + g.split("/")[-1] + "'") for g in sr.get("exclude", [])) + m.group(2), new)
        return ("rewrite", new) if new != cmd and new != raw else ("", "")
    if tool in ("Grep", "Glob"):
        path = X(str(ti.get("path", ""))).rstrip("/")
        for sr in roots:
            if path and path == X(sr["root"]).rstrip("/"): return "root", sr
    return "", ""

def post_private_hits(text, cfg, names, home=None, cap=wf.POST_MAX_HITS):
    """发往公开仓库的文字里的私人信息，逐处给出 (类别, 起始下标, 结束下标, 机器码)，没有就不产出；类别按实例语言出，机器码固定
    （feishu_id、group_id、path、owner、person、group），程序里比较、当键只用机器码。
    hooks/git_guard.py（往公开仓库提 issue、发评论、建合并请求、写接口）和 tasks_finish.create_mr（tasks.py mr 建合并请求）共用这一份判法和词表：
    成员平时走的是后一条，各写一套时一边拦、一边放。
    判定的先后固定：飞书 ID、群 ID、私人路径（~ 和家目录、/home、/Users、/root 开头的路径，前面紧挨着英文字母、数字、_、<、>、.、- 的不算，紧挨汉字的算，
    ~/.claude、~/.local 这类点开头的目录每台机器都有，不算；凭据目录里的具体文件（~/.ssh/id_rsa）和 ~/.claude/projects/（目录名是项目路径）算；
    <家目录>/x 这类示例写法照旧放），再是名字——主人真名（实例配置的 owner_name）、同事真名、群名（名字文件的 people、groups：不到两个字的不算，
    “主人”“同事”“主控”这类通称不算）。每条规矩、每个名字把命中处按文字先后各报出来，最多 cap 处（缺省 POST_MAX_HITS）；只要一处的取第一处（git_guard 只报类别，不回显原话）。
    类别按实例语言出。cfg 是实例配置，names 是实例 state/private-names.json 读出来的对象，home 是家目录（缺省取当前用户的）；
    文件不在、读不了、坏了由调用方自己定（钩子按没跑成拦下，不当“没有”）。"""
    homes = [h for h in (home or os.path.expanduser("~"), "/home", "/Users", "/root") if h and os.path.isabs(h) and h != "/"]
    def found(text, pat):
        for k, m in enumerate(re.finditer(pat, text)):
            if cap and k == cap: return
            yield m.start(), m.end()
    for code, kind, pat in (("feishu_id", T('飞书 ID'), wf.POST_ID), ("group_id", T('群 ID'), wf.POST_GROUP_ID),
                            ("path", T('私人路径'), r"(?<![A-Za-z0-9_<>.\-])~/(?!\.(?!" + wf.POST_DOT_PRIVATE + r")[A-Za-z])" + wf.POST_PATH_NEXT + r"|(?<![A-Za-z0-9_<>.\-])(?:" + "|".join(re.escape(h) + "/" + wf.POST_PATH_NEXT + (wf.POST_HOME_USER if h in ("/home", "/Users") else "") for h in homes) + r")")):
        for at, end in found(text, pat): yield kind, at, end, code
    generic = {T('主人'), T('同事'), T('主控')}
    for code, kind, rows in (("owner", T('主人真名'), [cfg.get("owner_name")]), ("person", T('同事真名'), names.get("people") or []), ("group", T('群名'), names.get("groups") or [])):
        for n in rows:
            n = str(n or "").strip()
            if len(n) < 2 or n in generic: continue
            for at, end in found(text, r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])" if n.isascii() else re.escape(n)): yield kind, at, end, code

def post_private_clean(text, cfg, names, home=None):
    """把一篇文字里的私人信息按类别换成通用写法，返回换好的文字：主人真名→主人，同事真名→同事，群名→一个群，飞书 ID、群 ID→<ID>，
    私人路径的家目录部分（~、/home/x 这一段）→<家目录>，后面的相对路径留着。
    服务替成员自动建合并请求时用（tasks_finish.create_mr 的 auto）：标题和正文是服务从总结里拿来的，成员没机会改，命中不该变成“没建成”。
    替换和判定是同一份规则：换哪里全按 post_private_hits 给的起止位置，这里不另写正则；每一处都换（不受 POST_MAX_HITS 限制）。
    几处套在一起（名字里有名字）时并成一处，按起得最早、最长的那个换：“沈六七”里套着“六七”，换成一个词，不拼成两个。换完还命不命中由调用方再扫一遍定。"""
    spans = []
    for _kind, at, end, code in sorted(wf.post_private_hits(text, cfg, names, home, cap=None), key=lambda h: (h[1], -h[2])):
        if spans and at < spans[-1][1]: spans[-1][1] = max(spans[-1][1], end)
        else: spans.append([at, end, code])
    out, pos = [], 0
    for at, end, code in spans: out += [text[pos:at], wf.post_generic(code) + ("/" if code == "path" else "")]; pos = end
    return "".join(out) + text[pos:]

def post_generic(code):
    """某一类私人信息（post_private_hits 的机器码）换上去的通用写法，按实例语言出：给合并请求的标题、正文里的人看。"""
    if code == "owner": return T('主人')
    if code == "person": return T('同事')
    if code == "group": return T('一个群')
    if code == "path": return T('<家目录>')
    return "<ID>"

def commit_msg_hits(msg, cfg, names, home=None):
    """一个提交说明里的私人信息：[(行号, 类别, 机器码)]，按行号排，行号按原说明算（第一行是标题，末尾的署名行也在内）。
    整段说明都交给 post_private_hits，跟合并请求正文同一个判法，不另外剥代码块、行内代码、网址：说明公开出去，代码块里的真名一样看得见。
    提交的作者、提交人不扫：那是用户自己的 git 身份。"""
    return sorted(set((msg.count("\n", 0, at) + 1, kind, code) for kind, at, _end, code in wf.post_private_hits(msg or "", cfg, names, home, cap=None)), key=lambda h: h[0])

def commit_msg_why(rows, tip, base, limit=wf.MSG_HITS_MAX, vis=""):
    """往公开仓库的推送被提交说明拦下时的话：哪个提交（短号）、第几行、哪一类、怎么改，命中的原话不回显。
    rows 是 [(短号, 行号, 类别)]（按提交从新到旧），tip 是这次推的分支头的短号，base 是改说明时 rebase 的起点（根提交就是 --root）。
    改法都不开编辑器（智能体用不了编辑器）：只有分支头要改就是 git commit --amend；有更早的要改，就把 rebase 的待办表编辑器换成 sed（把那几个提交的 pick 换成 edit），
    每停在一处就 amend 再 continue，命令照抄能跑。vis 是 "unknown" 时附一句：这个仓库的可见性没查到，按公开算的。
    命中的提交还没推上去，改完说明照常推，不用强推。"""
    shown = rows[:limit]
    listed = [T('提交 {0} 第 {1} 行：{2}', s, n, k) for s, n, k in shown]
    shas = list(dict.fromkeys(s for s, _n, _k in shown))
    if shas == [tip]: how = T('怎么改（不开编辑器，只改提交说明，不动文件）：\ngit commit --amend -F <新的说明文件>\n（只改标题可以写 -m "新标题"；要改的就是分支头 {0}，不用 rebase。）', tip)
    else:
        sed = " ".join("-e 's/^pick {0}/edit {0}/'".format(s) for s in shas[::-1])   # 从旧到新，分支头排在最后
        how = T('怎么改（不开编辑器，只改提交说明，不动文件）：\nGIT_SEQUENCE_EDITOR="sed -i {1}" git rebase -i {2}\n每停在一个要改的提交上：git commit --amend -F <那个提交的新说明文件>，再 git rebase --continue，直到 rebase 结束（分支头 {0} 停在最后）。', tip, sed, base)
    return (T('提交说明扫描：这次要推往公开仓库的提交，说明里带了实例的私人信息，没有推，分支和远端都没动：') + "\n"
            + "\n".join("- " + x for x in listed) + (T('\n（只列前 {0} 处，改完再推会接着报）', limit) if len(rows) > limit else "") + "\n"
            + how + T('主人写“主人”，同事写“同事”，群写“一个群”，ID 和私人路径不要带（代码块、行内代码、网址里也一样）。改完照常 git push，命中的提交还没推上去，不用强推。')
            + (T('\n这个仓库的可见性没查到（缓存里没有或者过期，现查 gh repo view 也没答上来），按公开仓库算。仓库确实是私有的话不用改说明，稍后再推；还拦请主人看一下 gh 的登录。') if vis == "unknown" else ""))

def commit_msg_capped(cap):
    """这次推送的新提交超过上限：只扫了最靠近分支头的那些，说明一句，推送照常。"""
    return T('提交说明扫描：这次推送的新提交超过 {0} 个，只扫了最靠近分支头的 {0} 个提交的说明，更早的没扫。', cap)

def commit_msg_failed(err):
    """钩子扫提交说明时自己出错了：跟密钥扫描一个做法，拦下这次推送、说清，不静默放过。"""
    return T('提交说明扫描没跑成（{0}），已拦下这次推送。修好扫描再推，不能靠评审放行。', err)

def commit_msg_service_silent(why):
    """沙箱里请服务扫提交说明，服务没回话或报错：按没推成拦下，不落到“看不见＝没有”上。"""
    return T('提交说明扫描：沙箱里看不到实例的同事、群名字文件，请服务扫这次要推的提交说明时服务没回话（{0}），没法确认里面没有私人信息，已拦下这次推送。稍后重推；还这样请主人看服务日志。', why)

def commit_msg_service_partial(limit, need):
    """这次要扫的提交说明装不进发件箱（一段最多 64KB，最多 32 段，上限不放宽）：扫不全就不推。"""
    return T('提交说明扫描：这次要推的提交说明太长，服务没法一段一段扫（最多 {0} 段，现在要 {1} 段），已拦下这次推送。请主人先看一眼说明里没有私人信息，再替这个分支推。', limit, need)

def commit_msg_names_unreadable(err):
    """服务替沙箱扫时名字文件读不了：不当“没有名字”，照拦。"""
    return T('提交说明扫描：实例的同事、群名字文件（state/private-names.json）读不了（{0}），没法确认这次要推的提交说明里没有私人信息，已拦下这次推送。请主人看一下这个文件。', err)
