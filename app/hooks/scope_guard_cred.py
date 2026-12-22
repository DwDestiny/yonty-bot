#!/usr/bin/env python3
"""凭据名录、策略与入口判定（凭据目录、只读说明白名单、粗规则 shell_reads_credentials）。

Input:  命令文字/cwd/配置与 HOME
Output: 凭据命中与例外分类
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    '_cred_home_names', '_claude_readable_names', '_gemini_readable_names', '_gemini_readable_roots',
    '_gemini_readable_path', '_own_agy_spill', '_OWN_CLAUDE_PROJECTS', '_own_claude_project',
    '_own_claude_output', '_own_claude_session_dir', '_owner_dm', '_owner_transcript_enabled', '_owner_transcript_readable', 'in_cred_dir', 'CRED_READERS',
    'CRED_CODE_FLAGS', 'CRED_DEST_LAST', 'CRED_SEARCH', 'CRED_SCRIPT',
    'CRED_TAKES', '_cred_rx', '_cred_path_word', '_proc_sub_as_cmdsub',
    '_cred_segments', '_CLAUDE_PRIVATE', '_climbs_to_credentials', 'shell_reads_credentials',
    '_CRED_LIMIT', '_CRED_WORD_LIMIT', '_LIT_DOLLAR', '_LIT_TILDE',
    'CRED_EXCEPTIONS', '_cred_exc',
)

def _cred_home_names():
    """home 下凭据类名字的唯一清单（secfix E）：wfpath.CREDENTIAL_HOME_NAMES，tasks.CRED、grants.NEVER_HOME 同一份。
    钩子沙箱里 wfpath 读不到时用内嵌兜底（和清单同步，只许多不许少）。"""
    w = sg._hook_failclosed._wfpath() if hasattr(sg._hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "CREDENTIAL_HOME_NAMES", None) or sg._CRED_FALLBACK)

def _claude_readable_names():
    """~/.claude 下给智能体读的说明：唯一清单是 wfpath.CLAUDE_READABLE，读不到时用内嵌兜底。"""
    w = sg._hook_failclosed._wfpath() if hasattr(sg._hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "CLAUDE_READABLE", None) or sg._CLAUDE_READABLE_FALLBACK)

def _gemini_readable_names():
    """~/.gemini 下只读放行的技能/说明：唯一清单是 wfpath.GEMINI_READABLE，读不到时用内嵌兜底。"""
    w = sg._hook_failclosed._wfpath() if hasattr(sg._hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "GEMINI_READABLE", None) or sg._GEMINI_READABLE_FALLBACK)

@functools.lru_cache(maxsize=16)
def _gemini_readable_roots(home):
    files, dirs = [], []
    for b in sg._home_forms(home, ".gemini"):
        for n in sg._gemini_readable_names():
            d = os.path.normpath(os.path.join(b, *n.split("/"))).casefold()
            (files if n == "GEMINI.md" else dirs).append((d, n == "GEMINI.md"))
    return tuple(files), tuple(dirs)

def _gemini_readable_path(p, home):
    """真实路径 p（调用方已解软链，这里再 realpath 一次防直接传入未解路径）是不是 ~/.gemini 的只读技能/说明白名单。"""
    q = os.path.normpath(sg._real(str(p or ""))).casefold()
    files, dirs = sg._gemini_readable_roots(home)
    if any(q == d for d, _exact in files): return True
    return any(q == d or q.startswith(d + os.sep) for d, _exact in dirs)

def _own_agy_spill(p, home):
    """这次工具调用自己的 agy 会话落盘工具输出（agents.py 的 _agy_own_spill 同形）：只读工具、会话号干净、
    真实路径在 ~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps/ 下且不是 steps 目录本身；别的方式拒。"""
    if sg.tool not in ("Read", "NotebookRead"): return False
    sid = str((sg.data or {}).get("session_id") or "")
    if not sid or sid in (".", "..") or any(c and c in sid for c in (os.sep, os.altsep, "\0")): return False
    gem = sg._real(os.path.join(home, ".gemini"))
    steps = os.path.join(gem, "antigravity-cli", "brain", sid, ".system_generated", "steps")
    q = sg._real(str(p or ""))
    return bool(steps and q != steps and sg.under(q, steps) and sg._real(steps) == steps)

_OWN_CLAUDE_PROJECTS = {}

def _own_claude_project(w, home):
    """这次钩子进程（一份 stdin）认出的 Claude projects 工作目录；长命令逐个路径判定时不为每个词重认。"""
    if home not in sg._OWN_CLAUDE_PROJECTS:
        if len(sg._OWN_CLAUDE_PROJECTS) > 8: sg._OWN_CLAUDE_PROJECTS.clear()
        sg._OWN_CLAUDE_PROJECTS[home] = w.claude_hook_project(sg.data, home)
    return sg._OWN_CLAUDE_PROJECTS[home]

def _own_claude_output(p, home):
    """这次会话自己的 Claude 后台子任务输出/工具结果。形状判定只有 wfpath 一份：结构化读和 Bash 都走它；
    wfpath 读不到时按不是处理（只会多拦）。"""
    w = sg._wfpath()
    return bool(w and w.claude_output_in_project(p, sg._own_claude_project(w, home)))

def _own_claude_session_dir(p, home):
    """这次会话自己的会话目录本身，或它的 subagents/、tool-results/。只用于“当前目录不是自己就读了什么”的判断；
    目录里的每个相对路径仍按真实落点另判。"""
    w = sg._wfpath()
    if not w: return False
    project, session = sg._own_claude_project(w, home), w.claude_hook_session(sg.data, home)
    if not project or not session: return False
    root = os.path.normpath(os.path.join(sg._real(project), session)).casefold()
    q = os.path.normpath(str(p or "")).casefold()
    return q in (root, root + os.sep + "subagents", root + os.sep + "tool-results")

def _owner_transcript_enabled(env=None):
    """主人私聊主控只读会话记录的显式开关：默认失败关闭，只有实例 config.json 里 owner_read_transcripts 严格为 True（布尔）才放行。"""
    env = os.environ if env is None else env
    if not _owner_dm(env):
        return False
    cfg = sg.config()
    if not isinstance(cfg, dict):
        path = env.get("FCB_CONFIG")
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                return False
    if not isinstance(cfg, dict):
        return False
    return cfg.get("owner_read_transcripts") is True


def _owner_dm(env=None):
    """这次工具调用是不是主人私聊主控的那一轮：FCB_OWNER=1、FCB_PRIVATE=1，且没有范围、定时或后台任务标记。"""
    env = os.environ if env is None else env
    return (env.get("FCB_OWNER") == "1" and env.get("FCB_PRIVATE") == "1" and not env.get("FCB_SCOPE")
            and not env.get("FCB_SCHEDULE") and not env.get("FCB_TASK_ID"))

def _owner_transcript_readable(p, home):
    """主人私聊主控只读会话记录的唯一判法：优先走 wfpath.owner_transcript_readable；
    钩子沙箱里 wfpath 读不到时按同一份形状在本地判（只许多拦，目标是 transcript(_full).jsonl 和那几层目录）。"""
    w = sg._wfpath()
    fn = getattr(w, "owner_transcript_readable", None) if w is not None else None
    d = (getattr(sg, "ti", None), getattr(sg, "data", None))
    for blob in d:
        if not isinstance(blob, dict): continue
        for name in ("file_path", "path", "notebook_path", "yb_raw_path"):
            v = blob.get(name)
            if isinstance(v, str) and any(x == ".." for x in re.split(r"[/\\]", v)): return False
    if fn is not None: return bool(fn(p, home))
    raw = str(p or "")
    if not raw or "\0" in raw or any(x == ".." for x in re.split(r"[/\\]", raw)): return False
    home = sg._real(home or os.path.expanduser("~"))
    if raw == "~": raw = home
    elif raw.startswith("~/"): raw = os.path.join(home, raw[2:])
    real = os.path.normpath(sg._real(raw if os.path.isabs(raw) else os.path.join(os.getcwd(), raw)))
    q = real.casefold()
    bad = ("antigravity-oauth-token", ".credentials.json", "settings.json", "settings.local.json", "history.jsonl",
           "daemon", "conversations", "steps", ".user_uploaded", ".ssh")
    if any(x.casefold() in bad for x in q.split(os.sep)): return False
    isdir, exists = os.path.isdir(real), os.path.exists(real)
    seg = lambda x: bool(x) and x not in (".", "..") and "\0" not in x
    dir_ok = lambda: isdir or not exists
    for b in sg._home_forms(home, ".gemini"):
        r = os.path.join(b, "antigravity-cli", "brain")
        if q == r: return dir_ok()
        if not q.startswith(r + os.sep): continue
        a = q[len(r) + 1:].split(os.sep)
        if not seg(a[0]): continue
        if len(a) == 1: return dir_ok()
        if a[1:] in ([".system_generated"], [".system_generated", "logs"]): return dir_ok()
        if (len(a) == 4 and a[1] == ".system_generated" and a[2] == "logs"
                and a[3] in ("transcript.jsonl", "transcript_full.jsonl")): return not isdir
    for b in sg._home_forms(home, ".claude"):
        r = os.path.join(b, "projects")
        if q == r: return dir_ok()
        if not q.startswith(r + os.sep): continue
        a = q[len(r) + 1:].split(os.sep)
        if not seg(a[0]) or not all(seg(x) for x in a[1:]): continue
        if len(a) == 1: return dir_ok()
        if len(a) == 2: return (a[1].endswith(".jsonl") and not isdir) or dir_ok()
        if len(a) == 3 and a[2] == "subagents": return dir_ok()
        if len(a) == 4 and a[2] == "subagents" and a[3].endswith(".jsonl"): return not isdir
    return False

def in_cred_dir(p, home=None, read=False):
    """路径是不是落在 home 下的凭据目录/文件里。整段路径大小写不敏感（家目录在不分大小写的文件系统上时 ~/.SSH 就是 ~/.ssh）；
    名字后面必须是结尾或分隔符（.claude.json 是单独一个清单项，不靠 ~/.claude 盖住）。read=True 是只读：~/.claude 下的技能这类说明、
    这次会话所在工作目录自己的后台子任务输出/工具结果不算。p 要先 realpath。"""
    home = home or sg._cred_home()
    q = os.path.normpath(str(p or "")).casefold()
    if read and sg._owner_transcript_enabled() and sg._owner_transcript_readable(p, home): return False
    readable, protected, external = sg._cred_prefixes(home)
    hq = os.path.normpath(home).casefold().rstrip(os.sep) + os.sep
    if read and any(q == d or q.startswith(d + os.sep) for d in readable): return False
    if read and sg._gemini_readable_path(p, home): return False
    if read and sg._own_claude_output(p, home): return False
    if read and sg._own_agy_spill(p, home): return False
    if not q.startswith(hq):
        return any(q == d or q.startswith(d + os.sep) for d in external)
    return any(q == d or q.startswith(d + os.sep) for d in protected)

# Bash 读凭据（secfix E，尽力拦）：钩子只看得到命令文字，写脚本再跑、cd 以后用相对路径、变量拼出来的路径这些拦不住，能拦的是常见读法——
# 会读文件内容的程序和清单里的凭据路径同时出现在一条命令里。每一段都看（管道、分号、命令替换、sh -c/eval、sudo/env/xargs/find -exec 套着的）。
CRED_READERS = frozenset((
    "cat", "tac", "nl", "less", "more", "head", "tail", "bat", "strings", "od", "hexdump", "xxd", "hd", "base64", "base32",
    "uuencode", "uudecode", "cp", "mv", "ln", "dd", "split", "tee", "cut", "paste", "tr", "sort", "uniq", "rev", "fold", "fmt",
    "expand", "shuf", "wc", "diff", "cmp", "comm", "md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum", "iconv",
    "tar", "zip", "unzip", "gzip", "gunzip", "zcat", "bzip2", "xz", "7z", "7za", "rar", "scp", "rsync", "sftp", "curl", "wget",
    "jq", "yq", "xsltproc", "xmlstarlet", "openssl", "gpg", "sops", "vi", "vim", "nvim", "nano", "emacs", "ex", "view",
    "read", "mapfile", "readarray", "python", "python3", "perl", "ruby", "node", "php", "lua", "awk", "sed",
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "pr", "column", "unexpand", "sdiff", "ed", "tsort",
))
CRED_CODE_FLAGS = {"python": "-c", "python3": "-c", "perl": "-e", "ruby": "-e", "node": "-e", "php": "-r", "lua": "-e", "osascript": "-e"}   # 解释器只认带代码参数的
CRED_DEST_LAST = frozenset(("cp", "mv", "ln", "tee", "install"))   # 最后一个操作数是写进去的目标，不是读
CRED_SEARCH = frozenset(("grep", "egrep", "fgrep", "rg", "ag", "ack"))   # 第一个操作数（或 -e 后面）是搜索词，不是路径
CRED_SCRIPT = frozenset(("sed", "awk"))   # 第一个操作数（或 sed 的 -e 后面）是脚本，里面也能读文件（r、getline）
CRED_TAKES = {"-e": "code", "--regexp": "code", "--expression": "code", "-f": "path", "--file": "path", "-F": "path",
              "-K": "path", "--config": "path", "--exclude-from": "path", "--include": "path", "--exclude": "path"}

def _cred_rx(home, names):
    """命令文字里凭据路径的写法：~/名字、~别的用户/名字、$HOME/名字、${HOME}/名字、家目录的绝对路径/名字。文字先 casefold 再搜，
    名字后面是结尾或分隔符。"""
    # ~/.claude、~/.gemini 下给智能体读的说明不算；后面带 .. 的照样算（会绕回登录态）。主人私聊主控另放行
    # 只读会话记录（transcript(_full).jsonl 及遍历目录）和 ~/.claude/projects；任何 .. 仍然算凭据。
    dm = sg._owner_transcript_enabled()
    blog = r"|(?<=\.gemini)/antigravity-cli/brain(?![^\s'\"]*\.\.)(?:/[^\s'\"/]+/\.system_generated/logs/transcript(?:_full)?\.jsonl(?![\w./-]))?(?=$|/(?=$|[\s'\";|&<>(){}])|[\s'\";|&<>(){}])" if dm else ""
    claude_alt = (r"(?:" + "|".join(re.escape(n.casefold()) for n in sg._claude_readable_names()) + (r"|projects(?![-\w.])(?![^\s'\"]*\.\.)(?![^\s'\"]*(?:\.credentials\.json|settings(?:\.local)?\.json|history\.jsonl|antigravity-oauth-token|daemon|conversations|\.user_uploaded)(?![\w.-]))(?![^\s'\"]*/steps(?:/|(?=[\s'\";|&<>(){}])))" if dm else "") + r")")
    docs = r"(?!(?<=\.claude)/" + claude_alt + r"(?![\w.-])(?![^\s'\"]*\.\.))"
    gm = "|".join(re.escape(n.casefold()) for n in sg._gemini_readable_names() if n != "GEMINI.md")
    docs += r"(?!(?<=\.gemini)/(?:(?:" + gm + r")(?![\w.-])|gemini\.md(?![\w./-]))(?![^\s'\"]*\.\.)" + blog + r")"
    tok = r"(?:~[\w.-]*|\$HOME|\$\{HOME\}|" + re.escape(home.casefold()) + r")/(?:" + "|".join(re.escape(n.casefold()) for n in names) + r")(?![\w.-])" + docs
    return re.compile(r"(?<![\w.~/\\-])" + tok)

def _cred_path_word(w, cwd, home, rx):
    """一个命令词按路径算是不是落在凭据目录里：--选项=路径、if=路径、变量赋值取等号后面；~、$HOME、${HOME} 展开，相对路径按 cwd 算，软链和 .. 解开；
    后面接变量的只看变量前面那截（~/.ssh/$KEY 的目录部分已经定了）；别的变量、命令替换算不出，不算。"""
    s = str(w or "")
    if "\0" in s: return False
    s = s.replace("${HOME}", home).replace("$HOME", home)
    pre = re.split(r"[$`]", s, 1)[0]
    if pre != s: s = pre if pre.endswith("/") else ""
    if "=" in s and not s.startswith(("~", "/")): s = s.split("=", 1)[1]
    if not s: return False
    if rx.match(s.casefold()): return True   # ~别的用户/.ssh：不在本用户的家目录下，也是凭据
    if not (s.startswith(("~", "/", "./", "../")) or "/" in s): return False
    if s.startswith("~"):
        if not s.startswith("~/"): return False   # ~别的用户/…：清单里的路径上面已经判了，其余的落点算不出
        s = os.path.join(home, s[2:].lstrip("/"))   # 留着开头的 / 会被 join 当成绝对路径，家目录就丢了
    return sg.in_cred_dir(sg._realpath_cached(os.path.join(cwd, s)), home, read=True)

def _proc_sub_as_cmdsub(s):
    """把引号外面的 <(、>( 写成 $(：接着 _extract_substitutions 就会把里面那条命令抽出来递归判（进程替换）。引号里的照旧是文字。"""
    out, q, i = [], "", 0
    while i < len(s):
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
            if c == q: q = ""
        elif c in "'\"": q = c
        elif c in "<>" and s.startswith(c + "(", i): out.append("$("); i += 2; continue
        out.append(c); i += 1
    return "".join(out)

def _cred_segments(cmd, segs=None, depth=0):
    """凭据护栏用的分段：一条命令按分隔符切成词列（每段命令词在首位），命令替换、sh -c/eval 里另起的命令递归切。
    用 _lex_shell 的词法，按 bash 语义：# 只在词首是注释，词中间的不算、注释到行尾为止（shlex 会把词中间的 # 当注释，后面几行整段不判）。"""
    if segs is None: segs = []
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, subs = sg._extract_substitutions(sg._proc_sub_as_cmdsub(str(cmd or "").replace("${HOME}", sg._cred_home()).replace("$HOME", sg._cred_home())))
    sg._lex_shell(masked, segs)
    for text in subs: sg._cred_segments(text, segs, depth + 1)
    return segs

_CLAUDE_PRIVATE = (".credentials.json", "settings.json", "settings.local.json", "history.jsonl")   # ~/.claude 里这几个文件还没建出来也算不给读的；别的看真有没有

def _climbs_to_credentials(text, cwd, home):
    """从 ~/.claude 的说明目录（技能这些）用 .. 绕回登录态、设置、会话记录。
    不猜 shell 和代码怎么走，只按先后记下命令里提到的、落在 ~/.claude 里的目录（当前目录也算一个），每个带 .. 的词都从这些目录各算一次落点：
    落到 ~/.claude 本身，或者里面真有的、不给读的东西，就拦。只提到技能里的文件不算进过目录，所以“跑技能脚本、参数是 ../projects/x”照样能用。
    登录态文件名跟 .claude 一起出现，不用 .. 也拦。把 .claude 这个名字拆开、编码拼出来的认不出，照旧是尽力拦的范围。"""
    if ".claude" not in str(text).casefold(): return False
    croot = os.path.join(home, ".claude")
    roots = {croot, os.path.realpath(croot)}
    docs = {n.split("/")[0].casefold() for n in sg._claude_readable_names()}
    plain = re.sub(r"['\"\\]", "", text.replace("${HOME}", home).replace("$HOME", home))
    words = [w for w in re.split(r"[\s`();|&<>=,+\[\]{}]+", plain) if w]
    says_home = any(w in ("~", home) or w.endswith(("expanduser", "homedir", "Path.home", "environ")) for w in words)

    def rel(p):
        """落在 ~/.claude 里的相对路径（本身是空串），不在里面是 None。"""
        p = os.path.normpath(p)
        for r in roots:
            if p == r: return ""
            if p.startswith(r + os.sep): return p[len(r) + 1:]
        return None

    def private(p):
        r = rel(p)
        if r is None: return False
        head = r.split(os.sep)[0]
        if not head: return True
        if head.casefold() in docs: return False
        if re.search(r"[*?\[]", r): return any(fnmatch.fnmatchcase(n, head.casefold()) for n in sg._CLAUDE_PRIVATE) or bool(glob.glob(os.path.normpath(p)))
        return head.casefold() in sg._CLAUDE_PRIVATE or any(os.path.lexists(os.path.join(x, head)) for x in roots)

    bases = []

    def enter(p):
        for q in (os.path.normpath(p), os.path.realpath(p)):
            if q not in bases and len(bases) < 64 and rel(q) is not None and not os.path.isfile(q): bases.append(q)

    enter(cwd)
    seen = bool(bases)
    for w in words:
        if w == "~" or w.startswith("~/"): w = os.path.join(home, w[2:].lstrip("/"))
        parts = w.split("/")
        low = [p.casefold() for p in parts]
        here = os.path.join(cwd, w)
        if ".claude" in low:
            seen = True
            if not os.path.lexists(here) or says_home: enter(os.path.join(croot, *[p for p in parts[low.index(".claude") + 1:] if p != ".."]))   # 代码里拼的：'~' + '/.claude/skills'
        if seen and ".credentials.json" in low: return True
        tails = {w, "/".join(parts[parts.index(".."):])} if ".." in parts else {w}   # x/../y：x 可能是刚建的软链、变量，从 .. 起再算一次
        if ".." in parts and any(private(os.path.join(b, t)) for b in [cwd, *bases] for t in tails): return True
        for b in list(bases):
            for t in tails:
                if not os.path.isabs(t) and os.path.isdir(os.path.join(b, t)): enter(os.path.join(b, t))
        if "/" in w or os.path.islink(here): enter(here)
        if bases: seen = True
    return False

def shell_reads_credentials(cmd, cwd):
    """Bash 命令是不是在读凭据（尽力拦）。cmd 是剥掉 heredoc 正文后的命令文字。读文件的程序和清单里的凭据路径各在一段里出现就算
    （cd ~/.ssh && cat id_rsa、done < ~/.ssh/id_rsa 这类分两段写的也在内）。切不开的时候，文字里出现凭据路径就按读处理（失败关闭）。
    当前目录本身在凭据目录里时（上一步 cd 进去的），有读文件的命令就算读。"""
    home, names = sg._cred_home(), sg._cred_home_names()
    rx, text = sg._cred_rx(home, names), str(cmd or "")
    cwd_in = sg.in_cred_dir(os.path.realpath(cwd), home, read=True)
    folded = text.casefold()
    # 命令文字里没有任何路径写法、家目录/转义，也不提凭据目录名（且当前目录不在凭据里）：不可能读到凭据，跳过逐段解析
    if (not cwd_in and "/" not in text and "~" not in text and "\\" not in text
            and not any(str(n).casefold() in folded for n in names)):
        return False
    try: segments = sg._cred_segments(text)
    except ValueError: return bool(rx.search(folded))   # 切不开：失败关闭
    state = {"reader": False, "hit": False}

    def path_word(w, loose=False):
        """loose：这段不是读文件的程序，只是带着路径（cd、赋值、变量）；带空格的词是文字，不算路径。"""
        if loose and re.search(r"\s", w): return False
        if sg._cred_path_word(w, cwd, home, rx): state["hit"] = True

    def walk(seg, depth=0):
        if depth > 12: raise ValueError("command launchers are nested too deeply")
        seg = sg._strip_control(list(seg))
        i = sg._skip_assignments(seg)
        for w in seg[:i]: path_word(w, loose=True)
        seg = seg[i:]
        if not seg or "\0" in seg[0]: return
        if "/" in seg[0] and rx.search(seg[0].casefold()): state["hit"] = True   # 命令词里带着凭据路径（T=~/.ssh/x 赋值、/home/u/.ssh/evil.sh）
        cmdword = os.path.basename(seg[0]).casefold()
        interp = sg.CRED_CODE_FLAGS.get(cmdword)
        reader = cmdword in sg.CRED_READERS and not (interp and interp not in seg[1:])
        if seg[0].casefold() in ("source", ".") or cmdword == "source": reader = True   # source/. 会把文件当 shell 读进来
        if cmdword == "git":
            gi = sg._git_subcommand_index(seg)
            if gi is not None and seg[gi] in ("grep", "diff") and "--no-index" in seg[gi + 1:]: reader = True   # --no-index 让 git 直接读仓库外文件
        state["reader"] = state["reader"] or reader
        args = seg[1:]
        take, first = "", True
        last = next((k for k in range(len(args) - 1, -1, -1) if not args[k].startswith("-")), -1)
        for k, w in enumerate(args):
            if reader and interp: state["hit"] = state["hit"] or bool(rx.search(w.casefold()))
            if take:
                kind, take = take, ""
                if kind == "code": state["hit"] = state["hit"] or (cmdword in sg.CRED_SCRIPT and bool(rx.search(w.casefold())))
                else: path_word(w, loose=not reader)
                continue
            if w in sg.CRED_TAKES: take = sg.CRED_TAKES[w]; continue
            if w.startswith("-"): path_word(w, loose=not reader); continue
            if first and cmdword in sg.CRED_SEARCH | sg.CRED_SCRIPT:
                first = False
                if cmdword in sg.CRED_SCRIPT: state["hit"] = state["hit"] or bool(rx.search(w.casefold()))
                continue
            first = False
            if cmdword in sg.CRED_DEST_LAST and k == last: continue
            path_word(w, loose=not reader)
        idx, nested = sg._launcher_inner(seg)
        for k in idx:
            if seg[k:]: walk(seg[k:], depth + 1)
        for t in nested:
            for s2 in sg._cred_segments(t): walk(s2, depth + 1)

    try:
        for seg in segments: walk(seg)
    except ValueError: return bool(rx.search(text.casefold()))   # 外壳套得太深：和切不开一样，文字里有凭据路径才拦
    return state["reader"] and (state["hit"] or cwd_in or sg._climbs_to_credentials(text, cwd, home))

_CRED_LIMIT = 64   # 不确定的分支最多保留多少个可能的当前目录；一个变量最多保留多少个可能的值
_CRED_WORD_LIMIT = 64   # 一个词展开出来的组合上限：两个不确定变量也不乘出组合爆炸
_LIT_DOLLAR = "\x01"   # 单引号/反斜杠里的字面 $
_LIT_TILDE = "\x02"   # 引号/反斜杠保护住的字面 ~

# 凭据路径例外表：粗规则说碰了凭据时，命令里每一处凭据路径都要被新分析器认出来并归进下面某一类，才放行。
CRED_EXCEPTIONS = {
    "login_option": "login only: ssh/scp/sftp -i/-F/-o (programs launched by ProxyCommand are judged as nested commands), ssh key in rsync -e/--rsh",
    "name_only": "name and metadata only: ls/stat/du/readlink/test/[ -e -f ]/find listing; non-reading cd/assignment",
    "protected_tilde": "~ protected by quotes or backslash and never re-expanded by shell or expanduser",
    "own_session": "this session's subagents/ and tool-results/, read-only",
    "outside_credentials": "resolved with real cwd outside credentials (including readable ~/.claude docs)",
    "plain_text": "commit message, text-sink heredoc body, echo/printf",
}


def _cred_exc(hits, kind):
    if kind not in sg.CRED_EXCEPTIONS: raise ValueError("unknown credential exception " + kind)
    hits["exc"].add(kind)
