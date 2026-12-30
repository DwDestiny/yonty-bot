#!/usr/bin/env python3
"""PreToolUse 钩子：任务还有没取的指令时，不可逆的命令（推标签、推发布分支、建 Release、发包之类）先停。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_TASK_ID、FCB_CONFIG（irreversible：额外的命令正则列表）
Output: 命中不可逆命令且收件箱有没取的指令时 exit 2，stderr 写指令编号和取法；否则 exit 0
Pos:    实例钩子，claude-settings.json 的 PreToolUse（matcher Bash）引用；聊天会话没有 FCB_TASK_ID，不管（方案 4.6.7）
        内置的判断按参数解析（is_irreversible），配置里的正则合并进来（老实例自己加的）
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, os, re, shlex, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

# 命令拆不开（引号没配对）时退回按整段文字扫
RAW = [r"\bgit\b.*\bpush\b.*(--tags|--follow-tags|--mirror|--all|\brefs/tags/|[\s:+\"'](v\d|\d+\.\d+)|\b(stable|release|prod|production)\b)",r"\bgh\s+release\b", r"\bgh\s+api\b.*\b(releases|git/refs|git/tags)\b",
       r"\b(npm|pnpm|yarn|bun|cargo|poetry|flit|hatch)\b.*\bpublish\b", r"\btwine\s+upload\b", r"\bgem\s+push\b",
       r"\bgh\s+pr\s+merge\b", r"\btasks\.py\s+merge\b"]
VERSION = re.compile(r"^v\d+(\.\d+)*[\w.-]*$|^\d+\.\d+(\.\d+)*[\w.-]*$")
RELEASE = re.compile(r"^(stable|release|production|prod)$|^release/")
GIT_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env", "--attr-source"}
PREFIX = {"env", "sudo", "doas", "command", "builtin", "nohup", "exec", "time", "nice", "xargs"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
TEXT_ONLY = {"echo", "printf", "grep", "rg", "egrep", "fgrep"}
INTERP = re.compile(r"^(?:python[\d.]*|node|perl|ruby|php|deno|bun|lua|osascript)$")
# 本实例的 tasks.py（钩子在实例的 hooks/ 下，tasks.py 在它上一层）。只有确实指向它的调用才算本实例的合并命令；
# 项目目录里同名的 tasks.py 是用户自己的脚本，不拦
_INST_TASKS = os.path.realpath(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "tasks.py"))
# 本实例 tasks.py 里参数是消息正文的通道：正文里提到 tasks.py merge、gh pr merge 是在说话，不是在跑命令，不拆
TASKS_TEXT_OPS = {"reply", "send", "progress", "ask", "handback", "handover", "board", "instruct", "docs", "help",
                  "inbox", "history", "need", "tree", "chatlog", "quiet", "grant"}


def _load_wfpath():
    base = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    p = os.path.join(base, "wfpath.py")
    spec = importlib.util.spec_from_file_location("wfpath_irreversible_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def clean(s):
    """去掉反斜杠续行和引号外的 # 注释（到行尾），引号外的换行换成 ; 。不这么做，注释后面的整段都会被当成注释丢掉。"""
    s, out, q, i = s.replace("\\\n", " "), [], None, 0
    while i < len(s):
        c = s[i]
        if c == "\\" and q != "'" and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
        if q: q = None if c == q else q
        elif c in "'\"": q = c
        elif c == "#" and (not i or s[i - 1] in " \t\n;|&("):
            j = s.find("\n", i)
            i = len(s) if j < 0 else j; continue
        out.append(" ; " if c == "\n" and not q else c); i += 1
    return "".join(out)


def inner(s, depth=0):
    """$(…) 和反引号里的命令，一层层拆出来（单引号里的不算，双引号里的算）。"""
    out, q, i = [], False, 0
    dq = False
    while i < len(s) and depth < 4:
        c = s[i]
        if c == "\\" and not q: i += 2; continue
        if c == '"' and not q: dq = not dq
        elif c == "'" and not dq: q = not q
        elif not q and c == "`":
            j = s.find("`", i + 1)
            if j < 0: break
            out.append(s[i + 1:j]); i = j + 1; continue
        elif not q and s.startswith("$(", i):
            n, j = 1, i + 2
            while j < len(s) and n: n += {"(": 1, ")": -1}.get(s[j], 0); j += 1
            out.append(s[i + 2:j - 1 if not n else j]); i += 2; continue
        i += 1
    return [x for y in out for x in [y] + inner(y, depth + 1)]


def commands(s, depth=0):
    """拆成一条条命令（参数列表）：按 ; && || | & 换行和括号分开，去掉 env、sudo、VAR=… 这类前缀，拆开 sh -c、bash -c、eval、<<< 和命令替换。
    拆不开返回 None。"""
    s = clean(s)
    try:
        lx = shlex.shlex(s, posix=True, punctuation_chars=True)
        lx.whitespace_split, lx.commenters = True, ""
        toks = list(lx)
    except ValueError:
        return None
    out, cur, skip, res = [], [], "", []
    for x in inner(s) if depth < 4 else ():
        res += commands(x, 4) or []
    for tk in toks:
        if skip:
            if skip == "<<<" and depth < 4: res += commands(tk, depth + 1) or []
            skip = ""; continue
        if tk and set(tk) <= set("();&|"):
            if cur: out.append(cur); cur = []
            continue
        if tk and set(tk) <= set("<>"):   # 重定向：连同后面的文件名跳过
            skip = tk; continue
        cur.append(tk)
    if cur: out.append(cur)
    for c in out:
        if os.path.basename(c[0]) not in TEXT_ONLY and {"xargs", "parallel"} & {os.path.basename(x) for x in c}: res.append(["xargs", *c])   # 参数从标准输入来，见 from_stdin
        while c and (os.path.basename(c[0]) in PREFIX or re.match(r"^[A-Za-z_]\w*=", c[0])):
            c = c[1:]
            while c and c[0].startswith("-"): c = c[1:]   # env -i、sudo -E 之类的选项
        if not c: continue
        if os.path.basename(c[0]) in SHELLS and depth < 4:
            i = next((k for k, a in enumerate(c[1:], 1) if re.match(r"^-[a-zA-Z]*c[a-zA-Z]*$", a)), None)
            if i is not None and i + 1 < len(c):
                sub = commands(c[i + 1], depth + 1)
                if sub is None: return None
                res += sub; continue
        if c[0] == "eval" and depth < 4:
            sub = commands(" ".join(c[1:]), depth + 1)
            if sub is None: return None
            res += sub; continue
        res.append(c)
    return res


def git_push(c):
    """git [全局选项] push …：推标签、--mirror、--all、推到版本号或发布分支（stable、release、release/*、prod）。"""
    i = 1
    while i < len(c) and c[i].startswith("-"):
        i += 2 if c[i] in GIT_ARG else 1
    if i >= len(c) or c[i] != "push": return False
    a, pos, k = c[i + 1:], [], 0
    while k < len(a):
        x = a[k]
        if len(x) > 3 and any(o.startswith(x) for o in ("--tags", "--follow-tags", "--mirror", "--all")): return True   # git 认选项的前缀
        if x.startswith("--repo"): pos.append("remote")   # 远端写在选项里，位置参数全是 refspec
        if x in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"): k += 2; continue
        if not x.startswith("-"): pos.append(x)
        k += 1
    if any("$" in x or "`" in x for x in pos): return True   # 变量、命令替换：算不出推到哪，按命中处理
    for r in pos[1:]:   # 第一个是远端，后面的是 refspec
        dst = r.lstrip("+").split(":")[-1]
        if dst.startswith(("refs/tags/", "refs/*")) or ("{" in r and "," in r): return True
        dst = dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst
        if VERSION.match(dst) or RELEASE.match(dst): return True
    return False


MERGE_API = re.compile(r"(?:^|/)pulls/\d+/merge(?:$|[/?#])")


def _merge_api(xs):
    """gh api 的合并写法：REST 的 pulls/N/merge，或 GraphQL 的 mergePullRequest 变更（参数里有 graphql，且任一参数含 mergePullRequest）。"""
    return any(MERGE_API.search(x) for x in xs) or (any("graphql" in x for x in xs) and any("mergePullRequest" in x for x in xs))


def gh_write(c):
    """gh release 改动类子命令；gh pr merge；gh api 对 releases、git/refs、git/tags、合并端点（pulls/N/merge、GraphQL mergePullRequest）发非 GET 的请求（带 -f/-F/--input 默认是 POST）。"""
    a, k = [], 1
    while k < len(c):   # -R、--repo 写在哪儿都行，先去掉再认子命令
        if c[k] in ("-R", "--repo"): k += 2; continue
        if not (c[k].startswith("--repo=") or re.match(r"^-R.", c[k])): a.append(c[k])
        k += 1
    c = [c[0], *a]
    if len(c) > 4 and c[1:3] == ["alias", "set"]: return gh_write(["gh", *" ".join(c[4:]).split()])
    if len(c) > 2 and c[1] == "release" and c[2] in ("create", "edit", "delete", "upload", "delete-asset"): return True
    if len(c) > 2 and c[1] == "pr" and c[2] == "merge": return True
    if len(c) < 2 or c[1] != "api": return False
    method, fields = None, False
    for k, x in enumerate(c[2:], 2):
        if x in ("-X", "--method") and k + 1 < len(c): method = c[k + 1]
        elif x.startswith("--method="): method = x.split("=", 1)[1]
        elif re.match(r"^-X.", x): method = x[2:]
        elif x in ("-f", "-F", "--field", "--raw-field", "--input") or re.match(r"^-[fF].|^--(raw-)?field=|^--input=", x): fields = True
    method = (method or ("POST" if fields else "GET")).upper()
    return method != "GET" and (any(re.search(r"\b(releases|git/refs|git/tags)\b", x) for x in c[2:]) or _merge_api(c[2:]))


def _tasks_args(c, cwd=None, inst_tasks=None):
    """c 是 python/python3 <script> … 或 <script> …，而 script 落到的就是本实例的 tasks.py（按 realpath 比，跟着 cd 走）：返回 script 之后的参数。
    别的目录里的 tasks.py、认不出路径的，返回 None。"""
    if not c: return None
    a = c[1:] if os.path.basename(c[0]) in ("python", "python3") else c
    if not a or os.path.basename(a[0]) != "tasks.py": return None
    p = os.path.realpath(os.path.join(cwd or os.getcwd(), os.path.expanduser(a[0])))
    return a[1:] if p == os.path.realpath(inst_tasks or _INST_TASKS) else None


def channel_call(c, cwd=None, inst_tasks=None):
    """本实例 tasks.py 的消息通道调用（reply、send、progress…）：是就返回子命令名，不是返回空。"""
    a = _tasks_args(c, cwd, inst_tasks)
    return a[0] if a and a[0] in TASKS_TEXT_OPS else ""


def _channel_in(c, cwd=None):
    """c 从哪个词开始是本实例 tasks.py 的消息通道调用（前面套着 timeout 10 之类的也算）。"""
    return any(channel_call(c[k:], cwd) for k, x in enumerate(c) if os.path.basename(x) in ("python", "python3", "tasks.py"))


def tasks_merge(c, cwd=None, inst_tasks=None):
    """python3 <本实例 tasks.py> merge … 或 <本实例 tasks.py> merge …：合并命令也先停。别的目录里同名的 tasks.py 不算。"""
    a = _tasks_args(c, cwd, inst_tasks)
    return bool(a) and a[0] == "merge"


def _cwds(cs, cwd):
    """按顺序过一遍，记下每条命令跑到时 shell 所在的目录（只认 cd 目录；别的都不改）。"""
    out, cur = [], cwd or os.getcwd()
    for c in cs:
        out.append(cur)
        if os.path.basename(c[0]) == "cd" and len(c) == 2 and not c[1].startswith("-"):
            cur = os.path.join(cur, os.path.expanduser(c[1]))
    return out


def publish(c):
    n = os.path.basename(c[0])
    if n in ("npm", "pnpm", "yarn", "bun"): return "publish" in c[1:]
    if n in ("cargo", "poetry", "flit", "hatch"): return [x for x in c[1:] if not x.startswith("-")][:1] == ["publish"]
    if n == "twine": return "upload" in c[1:]
    if n == "gem": return "push" in c[1:]
    return False


def from_stdin(c):
    """xargs、parallel 后面接 git push：推什么从标准输入来，算不出，按命中处理。"""
    return c[0] == "xargs" and "push" in c and any(os.path.basename(x) == "git" for x in c)


def alias_values(c):
    """alias x='…'、git config alias.x '…'、git -c alias.x='…' 里藏的命令。"""
    out = []
    for k, a in enumerate(c[1:], 1):
        m = re.match(r"^alias\.[\w.-]+(?:=(.*))?$", a, re.S)
        if os.path.basename(c[0]) == "git" and m:
            v = m.group(1) if m.group(1) is not None else (c[k + 1] if k + 1 < len(c) else "")
            out.append(v[1:] if v.startswith("!") else "git " + v)
        elif c[0] == "alias" and "=" in a: out.append(a.split("=", 1)[1])
    return out


def scripted(c):
    """python -c、node -e 这类：代码按文字扫。"""
    return any(INTERP.match(os.path.basename(x)) and any(re.match(r"^-\w*[cer]\w*$|^--(?:eval|print)$|^-$", y) for y in c[k + 1:]) for k, x in enumerate(c))


def is_irreversible(cmd, extra=(), cwd=None):
    """cwd：命令在哪个目录里跑（Claude Code 给的 tool_input.cwd）；relative 的 tasks.py 跟着 cd 和它解析。不给就按当前目录。"""
    cs = commands(cmd)
    if cs is None:
        hit = any(re.search(p, cmd) for p in RAW)
    else:
        for c in list(cs):
            for v in alias_values(c): cs += commands(v, 1) or []
        # 同一条命令里有把文字当命令跑的（管道给 sh、eval、source……）：echo、printf 的文字也按命令拆
        if any(os.path.basename(c[0]) not in TEXT_ONLY and ({os.path.basename(x) for x in c} & (SHELLS | {"xargs", "ssh", "parallel"}) or c[0] in (".", "source"))
               for c in cs):
            for c in list(cs):
                if os.path.basename(c[0]) in TEXT_ONLY: cs += commands(" ".join(c[1:]).replace("\\n", "\n"), 1) or []
        # 有解释器跑代码：整条命令去掉括号引号逗号，按文字扫（本实例 tasks.py 的消息通道参数是正文，不算跑代码）
        flat = re.sub(r"[\"'\[\](),]+", " ", cmd)
        cw = _cwds(cs, cwd)
        if any(scripted(c) and not _channel_in(c, w) for c, w in zip(cs, cw)) and any(re.search(p, flat) for p in RAW): return True
        if any(from_stdin(c) for c in cs): return True
        # 命令前面可能还套着别的（timeout 60 git push、then git push、ssh 主机 npm publish）：从每个词开始都看一遍；只是打印、搜索的不算
        # 参数里带空格的（ssh 主机 '…'、timeout 5 bash -c '…'）当命令再拆一层；git、gh 自己的参数是说明文字，不拆
        # 本实例 tasks.py 的消息通道（reply、send…）参数是正文，也不拆：正文里提到 tasks.py merge、gh pr merge 不是在跑命令
        for c, w in zip(list(cs), cw):
            if os.path.basename(c[0]) in TEXT_ONLY | {"git", "gh"} or _channel_in(c, w): continue
            for a in c[1:]:
                if re.search(r"\s", a): cs += commands(a, 1) or []
        cw = _cwds(cs, cwd)
        subs = [(c[k:], w) for c, w in zip(cs, cw) for k in range(1 if os.path.basename(c[0]) in TEXT_ONLY else len(c))]
        hit = any(not channel_call(c, w) and ((os.path.basename(c[0]) == "git" and git_push(c)) or (os.path.basename(c[0]) == "gh" and gh_write(c))
                                               or tasks_merge(c, w) or publish(c)) for c, w in subs)
    for p in extra:
        hit = hit or bool(re.search(p, cmd))
    return hit


if __name__ == "__main__":
    tid = os.environ.get("FCB_TASK_ID")
    data = json.load(sys.stdin)
    if not tid or data.get("tool_name") != "Bash":
        sys.exit(0)
    cmd = _hook_failclosed.heredoc_free((data.get("tool_input") or {}).get("command") or "")   # 行末 heredoc 的正文不当命令判（各护栏共用一份判法）
    cfg_error = ""
    try:
        with open(os.environ["FCB_CONFIG"]) as f: cfg_bad_cfg = json.load(f)
    except Exception as e:
        cfg_bad_cfg, cfg_error = {}, str(e)
    pats = cfg_bad_cfg.get("irreversible") or []
    wfpath = _load_wfpath()
    bad_rx = [p for p in wfpath.regex_problems(cfg_bad_cfg) if p["key"].startswith("irreversible")]
    if cfg_error:
        sys.stderr.write(wfpath.config_read_line(cfg_error, wfpath.cfg_lang(cfg_bad_cfg)) + "\n")
        sys.exit(2)
    if bad_rx:
        sys.stderr.write(wfpath.regex_problem_line(bad_rx[0], wfpath.cfg_lang(cfg_bad_cfg)) + "\n")
        sys.exit(2)
    if not is_irreversible(cmd, pats, cwd=data.get("cwd") or os.getcwd()):
        sys.exit(0)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)
    import tasks
    unf = tasks.inbox_unfetched(int(tid), "指令")
    if unf:
        ns = "、".join(f"i{x['n']}" for x in unf)
        sys.stderr.write(T('有没取的指令 {0}：不可逆的命令先停。先取出来看：python3 {1} inbox {2}，处理完再决定要不要跑这条。\n', ns, shlex.quote(os.path.join(root, 'tasks.py')), ns.split('、')[0]))
        sys.exit(2)
    sys.exit(0)
