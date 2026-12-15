#!/usr/bin/env python3
"""PreToolUse 钩子：限制 git 和 gh 能做什么。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_OWNER（1 = 主人本人触发的会话或任务）、FCB_CHAT（1 = 对话的一轮）
Output: 违规时 exit 2，stderr 写原因（Claude 能看到）；否则 exit 0
Pos:    机器人实例的硬限制，由 claude-settings.json 引用。推送的分支由 hooks/git/pre-push 在 ref 层面再拦一遍
规则:
  - 所有人：不能绕过 git 钩子（--no-verify、改 core.hooksPath、GIT_CONFIG_*）；不能读 gh 的登录凭证；
    不能直接碰代码平台凭据（config.json 的 credential_paths、git 凭据助手、带令牌的接口请求头）。
    建合并请求走 python3 tasks.py mr，它在自己进程里读凭据、只建草稿。
  - 对话的一轮（FCB_CHAT=1，成员被主人直接说话叫起来的 chat 任务，5.0）：不能推分支、不能建合并请求，主人也不例外。
  - 主人本人：不能强推或删除 main/master。
  - 其他人（含主人批准过的同事任务）：git push 不能强推、删分支、推标签、--mirror/--all；不能删工作树（worktree remove/prune）和本地分支；
    gh 只能建草稿合并请求、看合并请求/issue/CI、提 issue 和评论、只读的 gh api。合并、发版、改仓库设置一律不行。
  - 所有人：往公开仓库发帖（提 issue、发评论、建合并请求、改 issue、写接口）的正文不许带实例的私人信息：主人真名、同事和群的名字、
    飞书 ID、私人路径；拦下时告诉它换成“主人”“同事”“一个群”。只对公开仓库拦：可见性看服务缓存的 gh repo view --json visibility，判不出按公开算。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

data = json.load(sys.stdin)
raw = str((data.get("tool_input") or {}).get("command", "") or "")
cmd = _hook_failclosed.heredoc_free(raw)   # 行末 heredoc 的正文不当命令判（各护栏共用一份判法）；发帖的正文还要看原文（raw）
owner = os.environ.get("FCB_OWNER") == "1"
chat = os.environ.get("FCB_CHAT") == "1"

def block(msg):
    sys.stderr.write(T('机器人规则：') + msg + "\n"); sys.exit(2)

# 拦凭据时说清楚：整条命令都没跑；拉代码不用碰令牌（2026-12-03：主控一条命令里夹了读凭据，整条被拦，就以为 Codeup 拉不了，叫主人自己去克隆）
CRED_HINT = (T('这一整条命令都没跑，里面别的命令要单独再跑。拉代码、看远端直接 git clone / git fetch / git ls-remote，本机的 git 凭据助手会自动带令牌，不用读令牌；报 could not read Username 说明这个仓库所在的代码组没放行，告诉主人是哪个仓库、哪个组，请主人放行。凭据文件也不能申请读（tasks.py grant 一律退回）。建合并请求用 python3 tasks.py mr。'))

# 代码平台凭据：谁触发的会话都不能直接读或拿去调接口（主人的令牌能合并、能删仓，同事任务拿到就越过了“只建草稿”）
HOME = os.path.expanduser("~")
try:
    with open(os.environ["FCB_CONFIG"]) as f: cred = json.load(f).get("credential_paths", [])
except Exception:
    cred = []
norm = re.sub(r"(?<![\w/])~(?=/)", HOME, cmd.replace("${HOME}", HOME).replace("$HOME", HOME))
for p in cred:
    p = os.path.expanduser(p).rstrip("/")
    if p and p in norm:
        block(T('不能直接读代码平台凭据。') + CRED_HINT)
if re.search(r"git-credential-\S+\s+(get|fill)|\bgit\s+credential\b|credential\.helper\s*=|x-yunxiao-token|PRIVATE-TOKEN", cmd, re.I):
    block(T('不能直接取用代码平台凭据。') + CRED_HINT)

if chat and re.search(r"\bgit\b[^|;&\n]*\bpush\b|\bgh\s+pr\s+(create|ready)\b|\btasks\.py\s+mr\b|\benv\s+(-\S*[iu]|--ignore-environment|--unset)|\bunset\s+\S*(GIT|FCB)", cmd):
    block(T('这一轮是跟人说话（对话），不是交付：不能推分支、不能建合并请求，也不能改写运行环境绕开这条。要交付改动，请对方派一个任务。'))

if not re.search(r"\b(git|gh)\b", cmd):
    sys.exit(0)

# 公开仓库发帖（提 issue、发评论、建合并请求、改 issue、写接口）：正文不许带实例的私人信息——主人真名（config.json 的 owner_name）、同事和群的名字
# （state/private-names.json，服务记下的）、飞书 ID、私人路径。只对公开仓库拦：可见性看服务缓存的 gh repo view --json visibility（state/gh-visibility.json），
# 缓存里没有、读不了的按公开算。钩子只读缓存，不起子进程。正文文件（--body-file、--input、-F 键=@文件）读内容一起看；文件路径本身不外发，不算。
POST = re.compile(r"(?:^|[\s/])gh\s+((?:issue|pr)\s+(?:create|comment|edit|close|reopen|review)\b|api\b)")
GH_WRITE = re.compile(r"(?:^|\s)(?:-X|-f|-F|--method|--field|--raw-field|--input)(?:\s|=)")   # gh api 带了这些才是写：其余是只读查询
BODY_FILE = re.compile(r"(?:--body-file|--input)(?:\s+|=)(\S+)|(?:-F|--field)\s+\S+=@(\S+)")
INSTANCE = os.path.dirname(os.environ.get("FCB_CONFIG") or "")


def _state_json(name):
    """实例 state/ 下的一个 JSON，读成对象。文件不在是新实例的正常情况，给空对象；在却读不了、不是对象，错接着抛（护栏按没跑成拦下，不当“没有”)。"""
    path = os.path.join(INSTANCE, "state", name)
    if not os.path.isfile(path): return {}
    with open(path, encoding="utf-8") as f: d = json.load(f)
    if not isinstance(d, dict): raise ValueError(name + " is not an object")
    return d


def _gh_slug(value):
    """gh 的 --repo、git 远端地址归一成 owner/repo（小写）：去掉协议、用户名@、带点的主机段和结尾的 .git。
    跟服务写缓存的那一份（tasks.gh_slug）同一个写法；两边都不认具体是哪个代码平台，缓存里只有服务查过的仓库对得上。"""
    s = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", str(value or "").strip(), flags=re.I)
    s = re.sub(r"^[^/:@]+@", "", s)
    s = re.sub(r"^[\w.\-]+\.[a-z]{2,}(?=[/:])", "", s)
    return s.strip("/:").removesuffix(".git").lower()


def _repo_of(seg):
    """这一段命令发到哪个仓库（owner/repo，小写）：写了 -R/--repo 用它；没写看工作目录 git 远端里的 GitHub 仓库（读 .git/config，不起子进程）；都没有返回空串。"""
    m = re.search(r"(?:^|\s)(?:-R|--repo)[ =](\S+)", seg)
    if m: return _gh_slug(m.group(1))
    path = os.path.join(os.getcwd(), ".git", "config")
    if not os.path.isfile(path): return ""   # 工作目录不是 git 仓库（或是工作树，.git 是文件）：判不出哪个仓库
    with open(path, encoding="utf-8") as f: cfg = f.read()
    remotes = [(n, u) for n, body in re.findall(r'\[remote "([^"]*)"\]([^\[]*)', cfg) for u in re.findall(r"^\s*url\s*=\s*(\S+)", body, re.M)]
    names = [u for n, u in remotes if n == "origin"] + [u for _n, u in remotes]
    return _gh_slug(names[0]) if names else ""


def _public_repo(seg):
    """公开仓库（含判不出的）才拦：缓存里记着 private、internal 的不拦。"""
    v = str((_state_json("gh-visibility.json").get(_repo_of(seg)) or {}).get("visibility") or "").lower()
    return v not in ("private", "internal")


def _private_hit(text):
    """正文里的私人信息是哪一类（只报类别，不回显原话）；没有返回空串。"""
    home = [h for h in (os.path.expanduser("~"), "/home", "/Users", "/root") if h and os.path.isabs(h) and h != "/"]
    if re.search(r"\b(?:ou|om|on)_\w{4,}", text): return T('飞书 ID')
    if re.search(r"\boc_\w{4,}", text): return T('群 ID')
    if re.search(r"(?<![\w<>.\-])~/|(?<![\w<>.\-])(?:" + "|".join(re.escape(h) for h in home) + r")/", text): return T('私人路径')
    names = _state_json("private-names.json")
    with open(os.environ["FCB_CONFIG"], encoding="utf-8") as f: owner_name = json.load(f).get("owner_name")
    generic = {T('主人'), T('同事'), T('主控')}
    for kind, rows in ((T('主人真名'), [owner_name]), (T('同事真名'), names.get("people") or []), (T('群名'), names.get("groups") or [])):
        for n in rows:
            n = str(n or "").strip()
            if len(n) < 2 or n in generic: continue
            pat = r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])" if n.isascii() else re.escape(n)
            if re.search(pat, text): return kind
    return ""


def _post_text(seg):
    """这条命令里会发出去的文字：命令原文（去掉正文文件的路径）加上正文文件的内容（每个最多读 256KB）。
    - 是标准输入（heredoc 的正文在原文里，已经看过）；文件这一刻还不存在的跳过：gh 也读不到它，或者它是这一条命令里才生成的，内容就在原文里。
    在却读不了的让错接着抛（护栏按没跑成拦下）。"""
    text = BODY_FILE.sub("", seg)
    for m in BODY_FILE.finditer(seg):
        name = (m.group(1) or m.group(2)).strip("'\"")
        path = os.path.expanduser(name)
        if name == "-" or not os.path.isfile(path): continue
        with open(path, encoding="utf-8", errors="replace") as f: text += "\n" + f.read(262144)
    return text

if re.search(r"--no-verify|hookspath|GIT_CONFIG_|--config-env", cmd, re.I):
    block(T('不能绕过或改写 git 钩子。'))
if not owner and re.search(r"\benv\s+(-\S*[iu]|--ignore-environment|--unset)|\bunset\s+\S*(GIT|FCB)|\bsetsid\b|systemd-run|\bsudo\b", cmd):
    block(T('这个会话不是主人本人触发的：不能清掉或改写运行环境。'))
if re.search(r"\bgh\s+auth\s+(token|status\s+.*--show-token)|\.config/gh|git\s+credential", cmd):
    block(T('不能读 GitHub 登录凭证。'))

segs = re.split(r"\|\||&&|[|;\n]|\$\(|\x60", cmd)
# 这一行里有发帖的命令（谁触发的会话都一样：发到公开仓库的东西收不回来）、发往公开或判不出的仓库：整条命令的原文都看。
# 命令按分号、换行、管道切段判别的护栏，正文换行以后的部分和 heredoc 里的正文只在原文里，所以不看单段。
posting = [x.strip() for x in segs if (g := POST.search(x)) and (not g.group(1).startswith("api") or GH_WRITE.search(x))]
if posting and any(_public_repo(x) for x in posting):
    hit = _private_hit(_post_text(raw))   # 拦下时说清是哪一类，换成“主人”“同事”“一个群”再发
    if hit: block(T('公开仓库的 issue、评论、合并请求和接口写入不许带实例的私人信息（{0}）。主人写“主人”，同事写“同事”，群写“一个群”，ID 和私人路径不要带。', hit))

for seg in segs:
    s = seg.strip()
    m = re.search(r"(?:^|[\s/])git\s+(?:-C\s+\S+\s+)?push\b(.*)", s)
    if m:
        args = m.group(1)
        force = re.search(r"(^|\s)(-f|--force\S*|--mirror|--delete|-d|--prune)(\s|$)|(^|\s)\+\S+|(^|\s):\S+", args)
        if owner:
            if force and re.search(r"\b(main|master)\b", args):
                block(T('不能强推或删除 main/master。'))
        else:
            if force or re.search(r"(^|\s)(--tags|--all|--follow-tags)(\s|$)", args):
                block(T('这个会话不是主人本人触发的：只能普通推送 bot/ 开头的分支，不能强推、删分支、推标签。'))
            for ref in re.findall(r"(?:^|\s)(?!-)(\S*:\S+)", args):   # 写明了推到哪：目标必须是 bot/ 分支
                if "@" in ref.split(":", 1)[0] or "://" in ref: continue   # 远端地址，不是 refspec
                dst = ref.split(":", 1)[1].replace("refs/heads/", "")
                if not dst.startswith("bot/"):
                    block(T('这个会话不是主人本人触发的：只能推 bot/ 开头的分支，{0} 不行。', dst))
    if owner:
        continue
    if re.search(r"(?:^|[\s/])git\s+(?:-C\s+\S+\s+)?(worktree\s+(remove|prune)|branch\s+.*(-D|-d|--delete)(\s|$))", s):
        block(T('这个会话不是主人本人触发的：不能删工作树和分支（可能是别的任务正在用的）。清理请主人来。'))
    for g in re.finditer(r"(?:^|[\s/])gh\s+(\S+)\s*(\S*)(.*)", s):
        sub, act, rest = g.group(1), g.group(2), g.group(3)
        ok = (sub == "pr" and act in ("view", "list", "diff", "checks", "status")) \
            or (sub == "pr" and act == "create" and "--draft" in rest + " " + act) \
            or (sub == "issue" and act in ("create", "view", "list", "comment", "status")) \
            or (sub in ("repo",) and act == "view") \
            or (sub == "run" and act in ("view", "list", "watch")) \
            or (sub == "search") \
            or (sub == "api" and not re.search(r"(-X|--method)\s*(?!GET\b)\S+|(^|\s)(-f|-F|--field|--raw-field|--input)(\s|=)", act + " " + rest))
        if not ok:
            block(T('这个会话不是主人本人触发的：gh 只能建草稿合并请求（gh pr create --draft）、看合并请求/issue/CI、提 issue 和评论。合并、发版、改设置请主人来。'))
sys.exit(0)
