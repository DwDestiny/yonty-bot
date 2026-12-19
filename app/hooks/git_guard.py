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
  - 所有人：往公开仓库发帖（提 issue、发评论、建合并请求、改 issue、写接口）只认看得清正文的写法——字面文字、定界符加引号的 heredoc、
    这条命令开始前就在的正文文件（而且命令里只有 cd 和 gh）；看得清的，正文不许带实例的私人信息：主人真名、同事和群的名字、飞书 ID、私人路径，
    拦下时告诉它换成“主人”“同事”“一个群”；其余写法一律拒，告诉它分两步：先把正文写进文件，再单独 gh … --body-file。
    只对公开仓库拦：可见性看服务缓存的 gh repo view --json visibility，判不出按公开算。
    建合并请求另一条路（python3 tasks.py mr，钩子看不到）由 tasks_finish.create_mr 自己扫：判法和词表是同一份（wfpath.post_private_hits）。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, sys, time
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

def _shell_name_set():
    """可递归解包的 shell 名称唯一清单（wfpath.SHELL_NAMES）；单文件沙箱取不到时用同一份兜底。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return getattr(w, "SHELL_NAMES", None) or frozenset(("sh", "bash", "dash", "ash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish", "rbash"))
SHELL_NAMES = _shell_name_set()
_NON_SHELL_C = frozenset(("git", "gh", "wecom-cli", "lark-cli", "grep", "egrep", "fgrep", "rg", "sed", "awk",
                          "gawk", "mawk", "jq", "perl", "ruby", "node", "php", "ssh", "scp", "rsync", "curl", "wget",
                          "tar", "zip", "unzip", "find", "xargs", "make", "cmake", "date", "sort", "cut", "tr", "wc",
                          "diff", "patch", "nix", "column", "pr"))

def _config_read_failed(e):
    """config.json 读不了/坏了的统一说法（走实例 wfpath.config_read_line 的双语词表；wfpath 读不到时用固定英文）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is not None: return w.config_read_line(e)
    return "config.json unreadable: %s" % e

data = json.load(sys.stdin)
raw_cmd = str((data.get("tool_input") or {}).get("command", "") or "")
cmd = re.sub(r"\\\r?\n", "", _hook_failclosed.heredoc_free(raw_cmd))   # 行末 heredoc 的正文不当命令判；续行折叠后露出拆开的工具名（直接交给 gh 的不剥，发帖时要看）
_w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
if _w is not None and hasattr(_w, "decode_ansi_c_quotes"):
    cmd = _w.decode_ansi_c_quotes(cmd)   # ANSI-C 引号 $'…' 在进入解析和规则判定前统一解码
owner = os.environ.get("FCB_OWNER") == "1"
chat = os.environ.get("FCB_CHAT") == "1"

def block(msg):
    sys.stderr.write(T('机器人规则：') + msg + "\n"); sys.exit(2)

# 拦凭据时说清楚：整条命令都没跑；拉代码不用碰令牌（2026-12-03：主控一条命令里夹了读凭据，整条被拦，就以为 Codeup 拉不了，叫主人自己去克隆）
CRED_HINT = (T('这一整条命令都没跑，里面别的命令要单独再跑。拉代码、看远端直接 git clone / git fetch / git ls-remote，本机的 git 凭据助手会自动带令牌，不用读令牌；报 could not read Username 说明这个仓库所在的代码组没放行，告诉主人是哪个仓库、哪个组，请主人放行。凭据文件也不能申请读（tasks.py grant 一律退回）。建合并请求用 python3 tasks.py mr。'))

# 代码平台凭据：谁触发的会话都不能直接读或拿去调接口（主人的令牌能合并、能删仓，同事任务拿到就越过了“只建草稿”）
HOME = os.path.expanduser("~")
_full = {}
_cp = os.environ.get("FCB_CONFIG")
if _cp:
    try:
        with open(_cp, encoding="utf-8") as f: _full = json.load(f)
        if not isinstance(_full, dict): raise ValueError(T('最外层不是对象'))
    except Exception as e:
        sys.stderr.write(T('机器人规则：') + _config_read_failed(e) + "\n"); sys.exit(2)
cred = _full.get("credential_paths", [])
norm = re.sub(r"(?<![\w/])~(?=/)", HOME, cmd.replace("${HOME}", HOME).replace("$HOME", HOME))
for p in cred:
    p = os.path.expanduser(p).rstrip("/")
    if p and p in norm:
        block(T('不能直接读代码平台凭据。') + CRED_HINT)
if re.search(r"git-credential-\S+\s+(get|fill)|\bgit\s+credential\b|credential\.helper\s*=|x-yunxiao-token|PRIVATE-TOKEN", cmd, re.I):
    block(T('不能直接取用代码平台凭据。') + CRED_HINT)

if chat and re.search(r"\bgit\b[^|;&\n]*\bpush\b|\bgh\s+pr\s+(create|ready)\b|\btasks\.py\s+mr\b|\benv\s+(-\S*[iu]|--ignore-environment|--unset)|\bunset\s+\S*(GIT|FCB)", cmd):
    block(T('这一轮是跟人说话（对话），不是交付：不能推分支、不能建合并请求，也不能改写运行环境绕开这条。要交付改动，请对方派一个任务。'))

_GIT_WRITE_KW = re.compile(r"\b(?:push|branch|tag|merge|pr|release|reset|rebase|checkout)\b|(?<![A-Za-z0-9_-])-[dD](?![A-Za-z0-9_-])", re.I)
_inline = getattr(_w, "inline_code_execution", None) if _w is not None else None
if _inline is not None and re.search(r"\b(?:git|gh)\b", cmd) and _GIT_WRITE_KW.search(cmd) and _inline(raw_cmd):
    block(T('护栏拦下。'))
probe = _w.shell_probe_text(cmd) if _w is not None and hasattr(_w, "shell_probe_text") else cmd
if not (re.search(r"\b(git|gh)\b", cmd) or re.search(r"\b(git|gh)\b", probe)
        or re.search(r"\bxargs\b", probe)):
    sys.exit(0)

# 间接执行只覆盖 git 和受控的 gh 危险/写动作：单纯 gh issue create/comment/edit 交给后面的
# 正文可见性检查（主幕僚 12-15 裁定：bash -c、eval 包住整条 gh 发帖的不追）。
_CONTROLLED_GH = r"(?:pr|release|repo|auth|api|secret|variable|workflow|ssh-key|gpg-key|config)"
_DIRECT_GH = re.compile(r"\bgh\s+(?:(?:(?:-R|--repo|--hostname)(?:=|\s+)\S+|-R\S+)\s+)*" + _CONTROLLED_GH + r"\b")
_GH_ASSIGN = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*['\"]?gh['\"]?")

def _indirect_target(text):
    """命令提到 git，或提到受控的 gh 危险/写动作（含变量拼接的命令头）才算间接执行目标；单纯 gh issue/comment/edit 不算。"""
    s = str(text or "")
    if re.search(r"\bgit\b", s) or _DIRECT_GH.search(s): return True
    for m in _GH_ASSIGN.finditer(s):
        if re.search(r"\$\{?" + re.escape(m.group(1)) + r"\}?\s+" + _CONTROLLED_GH + r"\b", s): return True
    return False

if _w is None or _w.indirect_shell(cmd, _indirect_target):
    block(T('护栏拦下。'))

# 公开仓库发帖（提 issue、发评论、建合并请求、改 issue、写接口）只认看得清正文的写法，看得清的照旧扫私人信息（主人真名、同事和群的名字、飞书 ID、私人路径）：
#   - 标题、正文是字面文字：gh 这条命令里没有 $、反引号、进程替换；
#   - 正文是定界符加引号的 heredoc 直接交给 gh（<<'EOF'，正文不展开）；
#   - 正文文件是这条命令开始前就在的普通文件（--body-file、--input、-F 键=@文件），而且这条命令里除了 cd、gh 没有别的命令（文件可能是它们现生成、改写的）。
# 其余一律拒、不去猜里面是什么（一种一种补写法不收敛，主幕僚 12-15 裁定）。bash -c、eval、bash <<EOF 包着整条 gh 的不追：gh 的参数是交给别的程序的文字。
# 只对公开仓库拦：可见性看服务缓存的 gh repo view --json visibility（state/gh-visibility.json），缓存里没有、读不了的按公开算。钩子只读缓存，不起子进程。
# 这道拦防的是手滑，不是安全边界。
GH_WRITE = re.compile(r"(?:^|\s)(?:-X(?:\s*=|\s*[A-Za-z]|(?=\s|$))|-[fF](?:[A-Za-z_]|\s|=)|--(?:field|raw-field|input|method)(?:\s|=))")   # gh api 带了这些才是写：其余是只读查询；-f、-F、-X 粘着写（-Fbody=@f、-XPOST）也算
POST = re.compile(r"(?:^|[\s/])gh\s+((?:issue|pr)\s+(?:create|comment|edit|close|reopen|review)\b|api\b)")   # 粗筛和切不开时的兜底
ACTIONS = ("create", "comment", "edit", "close", "reopen", "review")
ASSIGN = re.compile(r"[A-Za-z_]\w*=")
_OPS = re.compile(r"&&|\|\||\|&|[;|&()\n]")
_REDIR = re.compile(r"<<<|<<-?|<>|<&|>&|>\||&>>|&>|>>|[<>]")
READS = ("view", "list", "status", "diff", "checks")   # 同一条命令里陪着发帖的 gh 只认这些和发帖动作：别的（pr checkout、release download）会换掉磁盘上的正文文件
VISIBILITY_S = 24 * 3600   # 可见性缓存多久算过期。服务每轮开工时刷新本仓库、满 6 小时才真查（tasks_finish.GH_VISIBILITY_S），这里放宽到一天，跑得久的一轮不误拦私有仓库


class Unclear(Exception):
    """发往公开仓库的这一条看不清正文，消息是原因。"""
_DELIM = re.compile(r"[ \t]*(\S+)")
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


def _git_config(base):
    """base 所在 git 仓库的 config 路径：往上找 .git；.git 是文件（工作树）时沿 gitdir、commondir 找到主仓库。找不到返回空串。"""
    d = base
    while d and not os.path.exists(os.path.join(d, ".git")):
        up = os.path.dirname(d)
        if up == d: return ""
        d = up
    if not d: return ""
    g = os.path.join(d, ".git")
    if os.path.isfile(g):
        with open(g, encoding="utf-8") as f: m = re.match(r"gitdir:\s*(.+)", f.read())
        if not m: return ""
        g = os.path.normpath(os.path.join(d, m.group(1).strip()))
        common = os.path.join(g, "commondir")
        if os.path.isfile(common):
            with open(common, encoding="utf-8") as f: g = os.path.normpath(os.path.join(g, f.read().strip()))
    path = os.path.join(g, "config")
    return path if os.path.isfile(path) else ""


def _flag_repo(vals):
    """gh 的参数里写明的仓库：-R/--repo（分开、粘着写都认）、gh api 的 repos/<o>/<r>、参数里的 issue 或合并请求链接；没写明返回空串。"""
    for k, v in enumerate(vals):
        if v in ("-R", "--repo"): return _gh_slug(vals[k + 1]) if k + 1 < len(vals) else ""
        if m := re.fullmatch(r"(?:-R=?|--repo=)(\S+)", v): return _gh_slug(m.group(1))
    for v in vals[:8]:
        if "api" in vals[:4] and (m := re.match(r"/?repos/([\w.\-]+/[\w.\-]+)(?:/|$)", v)): return m.group(1).lower()
        if m := re.match(r"https?://[^/\s]+/([\w.\-]+/[\w.\-]+)/(?:issues|pull)/\d+", v): return m.group(1).lower()
    return ""


def _repo_of(vals, base):
    """这一段命令发到哪个仓库（owner/repo，小写）：参数里写明了用它；没写看 base（前面 cd 到的目录）所在仓库的 git 远端（读 config，不起子进程），
    按 gh 的次序 upstream、github、origin 取；都没有返回空串。"""
    if named := _flag_repo(vals): return named
    path = _git_config(base)
    if not path: return ""   # 不在 git 仓库里：判不出哪个仓库
    with open(path, encoding="utf-8") as f: cfg = f.read()
    remotes = [(n, u) for n, body in re.findall(r'\[remote "([^"]*)"\]([^\[]*)', cfg) for u in re.findall(r"^\s*url\s*=\s*(\S+)", body, re.M)]
    names = [u for want in ("upstream", "github", "origin") for n, u in remotes if n == want] + [u for _n, u in remotes]
    return _gh_slug(names[0]) if names else ""


def _public_repo(vals, base):
    """公开仓库（含判不出的）才拦：缓存里记着 private、internal 而且没过期的不拦（过期的不算：仓库后来可能转公开了）。"""
    row = _state_json("gh-visibility.json").get(_repo_of(vals, base)) or {}
    fresh = time.time() - float(row.get("at") or 0) < VISIBILITY_S
    return not (fresh and str(row.get("visibility") or "").lower() in ("private", "internal"))


def _api_write(vals):
    """gh api 的这些参数是不是写：写明方法的按最后一个方法判（GET 的 -f 是查询参数）；没写明的，带了字段、输入就是写。"""
    method = None
    for k, v in enumerate(vals):
        m = re.fullmatch(r"(?:-X|--method=)=?(.+)", v)
        if m: method = m.group(1)
        elif v in ("-X", "--method"): method = vals[k + 1] if k + 1 < len(vals) else ""
    return method.upper() != "GET" if method is not None else bool(GH_WRITE.search(" " + " ".join(vals) + " "))


def _private_hit(text):
    """正文里的私人信息是哪一类（只报类别，不回显原话）；没有返回空串。判法和词表只有一份（wfpath.post_private_hits，经 hook_failclosed 取），
    tasks_finish.create_mr 建合并请求走同一个函数：成员平时用 tasks.py mr，钩子看不到，那边自己扫。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is None: raise RuntimeError(T('实例的 wfpath.py 读不到，判不了发往公开仓库的文字里有没有私人信息'))   # 判不了按没跑成拦下（hook_failclosed），不放
    names = _state_json("private-names.json")
    with open(os.environ["FCB_CONFIG"], encoding="utf-8") as f: cfg = json.load(f)
    return next(w.post_private_hits(text, cfg, names), ("", ""))[0]


def _quoted(s, i, val):
    """s[i] 是一个引号的开头或反斜杠：里面的字接到 val 后面，返回 (读完的下标, 纯字面)。双引号里的 $ 和反引号会展开，不算纯字面。引号不闭合抛 ValueError。"""
    c = s[i]
    if c == "\\":
        if i + 1 < len(s) and s[i + 1] != "\n": val.append(s[i + 1])
        return min(i + 2, len(s)), True
    if c == "'":
        j = s.find("'", i + 1)
        if j < 0: raise ValueError("quote")
        val.append(s[i + 1:j]); return j + 1, True
    i, plain = i + 1, True
    while i < len(s) and s[i] != '"':
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] != "\n": i += 1
        elif s[i] == "$" and s.startswith("$(", i): i = _sub(s, i); plain = False; continue
        elif s[i] in "$\x60" and (s[i] == "\x60" or s[i + 1:i + 2] != '"'): plain = False
        val.append(s[i]); i += 1
    if i >= len(s): raise ValueError("quote")
    return i + 1, plain


def _sub(s, i):
    """s[i] 起是 $(…)、<(…)、>(…) 或反引号：读到配对的右括号、结束的反引号之后，里面嵌套的括号和引号串跳过。"""
    if s[i] == "\x60":
        i += 1
        while i < len(s) and s[i] != "\x60": i += 2 if s[i] == "\\" else 1
        return i + 1
    depth, i = 1, i + 2
    while i < len(s) and depth:
        c = s[i]
        if c == "\\": i += 2
        elif c in "'\"": j = s.find(c, i + 1); i = len(s) if j < 0 else j + 1
        elif s.startswith("$(", i) or s.startswith("<(", i) or s.startswith(">(", i): depth += 1; i += 2
        else: depth += c == "("; depth -= c == ")"; i += 1
    return i


def _word(s, i):
    """s[i] 起的一个词（到空白、操作符为止）：(值, 读完的下标, 纯字面)。纯字面 = 引号外面没有 $ 和反引号；$ 后面紧挨空白或到头的那个 $ 是字面。"""
    val, plain = [], True
    while i < len(s) and s[i] not in " \t\r\n|&;()<>":
        c = s[i]
        if c == "\\" or c in "'\"": i, q = _quoted(s, i, val); plain = plain and q
        elif c == "$" and s[i + 1:i + 2] not in ("", " ", "\t", "\r", "\n"): plain = False; i = _sub(s, i) if s.startswith("$(", i) else i + 1
        elif c == "\x60": plain = False; i = _sub(s, i)
        else: val.append(c); i += 1
    return "".join(val), i, plain


def _after_body(s, i, heres):
    """i 是带 heredoc 的那一行行尾的换行：按顺序跳过各个 heredoc 的正文（记进各自的第三格），返回最后一个结束标记那一行之后的位置。找不到结束标记抛 ValueError。"""
    k = i
    for row in heres:
        term, start = row[1], k
        j = k
        while True:
            k = s.find("\n", j + 1); line = s[j + 1:k if k >= 0 else len(s)]
            if (line.lstrip("\t") if row[3] else line) == term: break   # 只有 <<- 的结束标记前面能带制表符
            if k < 0: raise ValueError("heredoc")
            j = k
        row[2] = s[start + 1:j]
    return k + 1 if k >= 0 else len(s)


def _lex(s):
    """命令文字（heredoc 正文已按 wfpath.cut_heredocs 剥过）切成简单命令：[(词, 标准输入的来源, 接着管道, 输出写到的文件)]。
    词是 (值, 纯字面)；标准输入的来源是 (种类, 附加)：('', '') 没接，('<', 目标) 文件重定向（here-string、进程替换的目标记成空串），('<<', [[定界符加没加引号, 结束标记, 正文, 是不是 <<-]])。输出写到的文件是 [(值, 纯字面)]。
    gh 不是收文字的命令，交给它的 heredoc 剥不掉，这里连正文一起跳过。引号不闭合、heredoc 找不到结束标记抛 ValueError。"""
    out, words, src, pipe, here, last, outs = [], [], [("", "")], False, [], -1, []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c in " \t\r": i += 1; continue
        if c == "#": i = s.find("\n", i); i = n if i < 0 else i; continue   # 词首的 # 到行尾是注释
        if m := (_REDIR.match(s, i) if c in "<>" or s.startswith("&>", i) else _OPS.match(s, i)):
            op = m.group(0)
            if words and words[-1][0].isdigit() and last == i: words.pop()   # 2>、2>&1 的描述符号不是参数
            if c in "<>" or s.startswith("&>", i):
                i = m.end()
                while i < n and s[i] in " \t": i += 1
                if i < n and s[i] == "(": i = _sub(s, i - 1); src[0] = ("<", "") if op == "<" else src[0]   # 进程替换
                elif op.startswith("<<") and op != "<<<":
                    d = _DELIM.match(s, i)
                    if not d: raise ValueError("heredoc")
                    term, i, _p = _word(s, d.start(1))
                    here.append(["'" in d.group(1) or '"' in d.group(1), term, "", op == "<<-"]); src[0] = ("<<", here)
                elif op[0] == "<" and op != "<<<": t, i, _p = _word(s, i); src[0] = ("<", t)
                elif op == "<<<": _t, i, _p = _word(s, i); src[0] = ("<", "")
                else:
                    t, i, p = _word(s, i)
                    if not (op in (">&", "<&") and re.fullmatch(r"\d+|-", t)): outs.append((t, p))   # 2>&1、>&- 不写文件
                continue
            out.append((words, src[0], pipe, outs)); words, src, pipe, outs = [], [("", "")], op in ("|", "|&"), []; i = m.end()
            if op == "\n" and here: i = _after_body(s, i - 1, here); here = []
            continue
        v, i, p = _word(s, i); words.append((v, p)); last = i
    if here: raise ValueError("heredoc")
    out.append((words, src[0], pipe, outs))
    return out


def _body_files(vals, comment):
    """gh 发帖命令里读正文的参数值：--body-file、--input、--template、--recover，-F / --field 的 键=@文件（键=字面值 不读文件）。
    值可以粘着写（--body-file=f、-Fkey=@f）；从标准输入读的记成 -。提评论时 -t 是 --template 的短写。"""
    out, k = [], 0
    while k < len(vals):
        v = vals[k]; k += 1
        m = re.fullmatch(r"--(body-file|input|template|recover|field)(?:=(.*))?", v) or re.fullmatch(r"(-F)(.*)", v)
        if not m:
            if comment and v == "-t" and k < len(vals): out.append(vals[k]); k += 1
            continue
        name, x = m.group(1), m.group(2) or None
        if x is None:
            if k >= len(vals): continue
            x = vals[k]; k += 1
        if name in ("field", "-F"):
            if not re.fullmatch(r"[^=]*=@.+", x): continue
            x = x.split("=", 1)[1][1:]
        out.append(x)
    return out


def _why(ws, src, pipe, other):
    """一条发往公开仓库的 gh 命令看不看得清正文（ws 是它的词，从 gh 起）。看得清返回 ('', 正文文件的值)；看不清返回 (原因, [])。"""
    if any(not p for _v, p in ws): return T('命令里有命令替换、反引号、变量展开（$…、`…`）或进程替换'), []
    if pipe or (src[0] == "<" and src[1] != "/dev/null"): return T('标准输入接着管道、重定向或进程替换'), []
    if src[0] == "<<" and not (len(src[1]) == 1 and src[1][0][0]): return T("heredoc 的定界符没加引号（写成 <<'EOF'），正文会被 shell 展开"), []
    vals = [v for v, _p in ws]
    if any(v.startswith("--fill") for v in vals): return T('正文取自提交说明（--fill）'), []
    files = _body_files(vals[1:], "comment" in vals[1:5])
    if "-" in files and src[0] != "<<": return T('正文从标准输入读，标准输入不是定界符加引号的 heredoc'), []
    files = [v for v in files if v != "-"]
    if files and other: return T('同一条命令里除了 cd、gh 还有别的命令，又用了正文文件'), []
    return "", files


def _unwrap(ws):
    """去掉照原参数直接执行后面命令的前缀：变量赋值、time、command、exec、nohup、env、nice、timeout（连同它们的选项和 timeout 的时长）。"""
    while ws:
        if ASSIGN.match(ws[0][0]): ws = ws[1:]; continue
        name = os.path.basename(ws[0][0])
        if name not in ("time", "command", "exec", "nohup", "env", "nice", "timeout"): break
        ws = ws[1:]
        while ws and ws[0][0].startswith("-"): ws = ws[2 if ws[0][0] in ("-k", "-s", "-n", "-u") else 1:]
        if name == "timeout": ws = ws[1:]
    return ws


def _posts(cmds):
    """返回 (发帖的 gh 命令, 有没有别的命令, 输出写到的文件)。发帖的一条：(从 gh 起的词, 标准输入的来源, 接着管道, 它前面 cd 到的目录, 发往公开仓库)；
    写到的文件是绝对路径，看不清写到哪的记成 None。"""
    rows, base, other, wrote = [], os.getcwd(), False, []
    for words, src, pipe, outs in cmds:
        wrote += [os.path.realpath(os.path.join(base, os.path.expanduser(t))) if p and t and base else None for t, p in outs]
        ws = _unwrap(words)
        if not ws or ws[0][0] in "{}": continue
        name = os.path.basename(ws[0][0])
        if name == "cd":
            base = os.path.abspath(os.path.join(base, os.path.expanduser(ws[1][0]))) if len(ws) == 2 and ws[1][1] else (os.path.expanduser("~") if len(ws) == 1 else "")
            continue
        other = other or name != "gh"
        rows.append((ws, src, pipe, base, name == "gh"))
    out = []
    for ws, src, pipe, base, is_gh in rows:
        if not is_gh: continue
        rest = ws[1:]
        j = next((j for j, w in enumerate(rest[:4]) if w[0] in ("issue", "pr", "api")), None)
        if j is None: other = True; continue
        api, act = rest[j][0] == "api", rest[j + 1][0] if j + 1 < len(rest) else ""
        if not (_api_write([w[0] for w in rest[j + 1:]]) if api else act in ACTIONS):
            other = other or not (api or act in READS)
            continue
        out.append((ws, src, pipe, base, _public_repo([w[0] for w in rest], base)))
    return out, other, wrote


def _post_text(posts, other, wrote):
    """这条命令里会发出去的看得清的文字：发往公开仓库的 gh 的参数、heredoc 正文，加上正文文件（每个最多读 256KB，一条命令最多读 64 个）。
    有一处看不清抛 Unclear。正文文件的路径、cd 到的目录、别的命令不外发，不算。"""
    text, read = "", []
    for ws, src, pipe, base, public in posts:
        if not public: continue
        why, files = _why(ws, src, pipe, other)
        if why: raise Unclear(why)
        for v in files:
            path = os.path.abspath(os.path.join(base or "", os.path.expanduser(v)))
            if v.startswith(("/dev/", "/proc/")) or not base or not os.path.isfile(path): raise Unclear(T('正文文件不是这条命令开始前就在的普通文件'))
            if None in wrote or os.path.realpath(path) in wrote: raise Unclear(T('同一条命令里有输出重定向改写了正文文件，或者看不清写到哪个文件'))
            read.append(path)
        for v, _p in ws[1:]:
            f = next((f for f in files if v == f or (v.startswith("-") and v.endswith(f))), "")
            text += "\n" + (v[:-len(f)] if f else v)
        if src[0] == "<<": text += "\n" + src[1][0][2]
    for path in list(dict.fromkeys(read))[:64]:
        with open(path, encoding="utf-8", errors="replace") as f: text += "\n" + f.read(262144)
    return text


if re.search(r"--no-verify|hookspath|GIT_CONFIG_|--config-env", cmd, re.I):
    block(T('不能绕过或改写 git 钩子。'))
if not owner and re.search(r"\benv\s+(-\S*[iu]|--ignore-environment|--unset)|\bunset\s+\S*(GIT|FCB)|\bsetsid\b|systemd-run|\bsudo\b", cmd):
    block(T('这个会话不是主人本人触发的：不能清掉或改写运行环境。'))
if re.search(r"\bgh\s+auth\s+(token|status\s+.*--show-token)|\.config/gh|git\s+credential", cmd):
    block(T('不能读 GitHub 登录凭证。'))

segs = re.split(r"(\|\||&&|[|;\n]|\$\(|\x60)", cmd)   # 切不开时的兜底按正则切
# 这一行里有发帖的命令（谁触发的会话都一样：发到公开仓库的东西收不回来）、发往公开或判不出的仓库：只认看得清正文的写法，看得清的扫会发出去的那些字。
text = ""   # 没发帖、发往私有仓库的没有要扫的正文
try:
    posts, other, wrote = _posts(_lex(cmd))
    text = _post_text(posts, other, wrote)
except (Unclear, ValueError) as e:   # 看不清的直接拒；切不开的按正则切兜底找发帖的命令，发往公开仓库的才拒，其余照旧往下判
    posting = [y for y in segs[0::2] if (g := POST.search(y)) and (not g.group(1).startswith("api") or GH_WRITE.search(y))]
    if isinstance(e, Unclear) or any(_public_repo(y.split(), os.getcwd()) for y in posting):
        block(T("公开仓库的 issue、评论、合并请求和接口写入只认看得清正文的写法，这一条看不清（{0}），没法确认里面没有实例的私人信息，不放。标题和正文写成字面文字（单引号最稳），或者用定界符加引号的 heredoc（<<'EOF'）直接交给 gh；要发文件里的正文，先单独一条命令把正文写进文件，再单独一条 gh … --body-file 文件。",
                e.args[0] if isinstance(e, Unclear) else T('命令切不开（引号没闭合、heredoc 没有结束标记）')))
if text:
    hit = _private_hit(text)   # 拦下时说清是哪一类，换成“主人”“同事”“一个群”再发
    if hit: block(T('公开仓库的 issue、评论、合并请求和接口写入不许带实例的私人信息（{0}）。主人写“主人”，同事写“同事”，群写“一个群”，ID 和私人路径不要带。', hit))

def _unwrap_cmd(words):
    """剥掉命令前导的环境变量赋值和 env/timeout/nice 等包装，返回真正执行的词。"""
    w = list(words)
    for _ in range(8):
        while w and ASSIGN.match(w[0]): w.pop(0)
        if not w: break
        base = os.path.basename(w[0])
        if base in ("time", "command", "exec", "nohup", "setsid"):
            w = w[1:]
            if base == "command":
                while w and w[0].startswith("-"): w = w[1:]
            continue
        if base == "env":
            rest = w[1:]
            while rest:
                if rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") and rest: rest.pop(0)
                elif ASSIGN.match(rest[0]): rest.pop(0)
                else: break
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


def _read_paren_g(s, start):
    depth, q, i, n = 1, "", start, len(s)
    while i < n:
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n: i += 2; continue
            if c == q: q = ""
            i += 1; continue
        if c == "\\" and i + 1 < n: i += 2; continue
        if c in "'\"": q = c; i += 1; continue
        if c == "(": depth += 1; i += 1; continue
        if c == ")":
            depth -= 1
            if not depth: return s[start:i], i + 1
            i += 1; continue
        i += 1
    return None, start

def _read_tick_g(s, start):
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n: i += 2; continue
        if c == "`": return s[start:i], i + 1
        i += 1
    return None, start

def _extract_subs_g(text):
    s, out, subs, q, i = str(text or ""), [], [], "", 0
    while i < len(s):
        c = s[i]
        if q == "'":
            out.append(c)
            if c == "'": q = ""
            i += 1; continue
        if q == '"':
            if c == "\\" and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
            if c == '"': q = ""; out.append(c); i += 1; continue
            if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
                inner, j = _read_paren_g(s, i + 2)
                if inner is None: raise ValueError("unclosed command substitution")
                subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
            if c == "$" and i + 1 < len(s) and (s[i + 1].isalnum() or s[i + 1] in "_{@*#?$!-"):
                out.append("__YBDYNAMIC__"); i += 1; continue
            if c == "`":
                inner, j = _read_tick_g(s, i + 1)
                if inner is None: raise ValueError("unclosed backtick")
                subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
            out.append(c); i += 1; continue
        if c == "\\" and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
        if c in ("'", '"'): q = c; out.append(c); i += 1; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            inner, j = _read_paren_g(s, i + 2)
            if inner is None: raise ValueError("unclosed command substitution")
            subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
        if c == "$" and i + 1 < len(s) and (s[i + 1].isalnum() or s[i + 1] in "_{@*#?$!-"):
            out.append("__YBDYNAMIC__"); i += 1; continue
        if c == "`":
            inner, j = _read_tick_g(s, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); out.append(" __YBCMDSUB__ "); i = j; continue
        out.append(c); i += 1
    return "".join(out), subs

def _shell_c_script(words):
    i = 1
    while i < len(words):
        x = str(words[i] or "")
        if x == "--": return str(words[i + 1]) if i + 1 < len(words) else None
        if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if x.startswith("-") and not x.startswith("--") and "c" in x[1:]:
            k = i + 1 + (1 if i + 1 < len(words) and words[i + 1] == "--" else 0)
            return str(words[k]) if k < len(words) else None
        if x.startswith("-") or x.startswith("+"): i += 1; continue
        return None
    return None

def _head_cmds(head):
    """heredoc 那一行的命令词；这一行本身引号切不开时返回 (None, 原因)，由调用方显式处理。"""
    try: return _lex(head), ""
    except ValueError as e: return None, str(e) or type(e).__name__

def _heredoc_scripts(cmd):
    """标准输入是 shell 程序的 heredoc（bash <<'EOF'、cat <<'EOF' | bash）：返回正文，交给 _rule_cmds 按 shell 再拆。"""
    lines, out, i = str(cmd or "").split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        ms = list(re.finditer(r"<<-?\s*(['\"]?)(\w+)\1", line)) if "<<" in line else []
        if not ms:
            i += 1; continue
        at, progressed = i + 1, False
        for m in ms:
            dash = line[m.start():m.end()].startswith("<<-")
            term, j = m.group(2), at
            while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != term: j += 1
            if j >= len(lines): return out
            body = "\n".join(lines[at:j])
            head = line[:m.start()] + " " + line[m.end():]
            cmds, err = _head_cmds(head)
            if err: continue   # 操作符在引号里（如 bash -c '... <<'EOF''）：不是本层 heredoc，外层 _lex 照常判
            for words, _src, _pipe, _outs in cmds:
                w = _unwrap_cmd([v for v, _p in words])
                while w and os.path.basename(str(w[0])) == "busybox": w = w[1:]
                if w and os.path.basename(str(w[0])) in SHELL_NAMES and _shell_c_script(w) is None:
                    out.append(body); break
            at, progressed = j + 1, True
        i = at if progressed else i + 1
    return out

def _rule_cmds(cmd, depth=0):
    """把命令按 shell 分隔和 shell 包装（bash/sh/ash… -c、eval、命令替换）递归拆成真正执行的词列；
    返回 [(词列, 是不是经 xargs 接收标准输入参数)]。"""
    if depth > 8: raise ValueError("command wrappers are nested too deeply")
    masked, subs = _extract_subs_g(cmd)
    out = []
    if "<<" in str(cmd or ""):
        for body in _heredoc_scripts(cmd):
            if re.search(r"\b(git|gh)\b", body): out.extend(_rule_cmds(body, depth + 1))
    for inner in subs:
        if re.search(r"\b(git|gh)\b", inner): out.extend(_rule_cmds(inner, depth + 1))
    for words, _src, _pipe, _outs in _lex(masked):
        vals = [v for v, _p in words]
        out.extend(_rule_from_words(vals, depth))
    return out

def _carry_via(items, via):
    return [(ws, v or via) for ws, v in items]

def _rule_from_words(words, depth=0, via_xargs=False):
    if depth > 8: raise ValueError("command wrappers are nested too deeply")
    w = list(words)
    via = via_xargs
    for _ in range(16):
        while w and ASSIGN.match(str(w[0] or "")): w.pop(0)
        if not w: return []
        base = os.path.basename(str(w[0]))
        if base in SHELL_NAMES:
            script = _shell_c_script(w)
            if script is not None: return _carry_via(_rule_cmds(script, depth + 1), via)
            return [(w, via)]
        if base == "eval":
            script = " ".join(str(x) for x in w[1:])
            return _carry_via(_rule_cmds(script, depth + 1), via) if script else []
        if base == "sudo":
            rest = w[1:]
            takes = ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-r", "--role",
                     "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot")
            while rest and str(rest[0]).startswith("-") and rest[0] != "--":
                opt = str(rest.pop(0))
                if opt in takes and rest: rest.pop(0)
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "env":
            rest = w[1:]
            split = None
            while rest:
                a = str(rest[0] or "")
                if a == "--": rest = rest[1:]; break
                if a in ("-S", "--split-string"):
                    split = str(rest[1]) if len(rest) > 1 else ""
                    rest = []; break
                if a.startswith("--split-string="):
                    split = a.split("=", 1)[1]; rest = rest[1:]; break
                if a.startswith("-S") and len(a) > 2:
                    split = a[2:]; rest = rest[1:]; break
                if a.startswith("-"):
                    opt = str(rest.pop(0))
                    if opt in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0") and rest: rest.pop(0)
                elif ASSIGN.match(a): rest.pop(0)
                else: break
            if split is not None: return _carry_via(_rule_cmds(split, depth + 1), via)
            w = rest; continue
        if base == "stdbuf":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt == "--": break
                if opt in ("-i", "-o", "-e", "--input", "--output", "--error") and rest: rest.pop(0)
            w = rest; continue
        if base == "busybox":
            w = w[1:]; continue
        if base == "xargs":
            rest = w[1:]
            takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter", "--eof", "--replace",
                     "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt == "--": break
                if opt in takes and rest: rest.pop(0)
            w = rest; via = True; continue
        if base == "time":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-f", "--format") and rest: rest.pop(0)
            w = rest; continue
        if base in ("command", "exec", "nohup", "setsid"):
            rest = w[1:]
            if base == "exec":
                while rest and str(rest[0]).startswith("-"):
                    opt = str(rest.pop(0))
                    if opt == "-a" and rest: rest.pop(0)
            else:
                while rest and str(rest[0]).startswith("-") and rest[0] != "--": rest = rest[1:]
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "timeout":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-k", "-s", "--kill-after", "--signal") and rest: rest.pop(0)
            if rest: rest.pop(0)
            w = rest; continue
        if base == "nice":
            rest = w[1:]
            while rest and str(rest[0]).startswith("-"):
                opt = str(rest.pop(0))
                if opt in ("-n", "--adjustment") and rest: rest.pop(0)
            w = rest; continue
        if base not in _NON_SHELL_C:
            script = _shell_c_script(w)
            if script is not None and re.search(r"\b(git|gh)\b", script):
                return _carry_via(_rule_cmds(script, depth + 1), via)
        break
    return [(w, via)] if w else []

def _git_parse(words):
    """剥掉环境变量赋值、包装命令和 git 全局选项；返回 (子命令, 子命令参数, -c 配置列表) 或 None。"""
    w = _unwrap_cmd(words)
    if not w or os.path.basename(w[0]) != "git": return None
    i, cfg_opts = 1, []
    takes = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path", "--config-env", "--attr-source", "--list-cmds")
    while i < len(w):
        x = w[i]
        if x in takes:
            if x == "-c" and i + 1 < len(w): cfg_opts.append(w[i + 1])
            i += 2; continue
        if x.startswith("-c") and len(x) > 2: cfg_opts.append(x[2:]); i += 1; continue
        if x.startswith("-C") and len(x) > 2: i += 1; continue
        if x.startswith("--") and "=" in x: i += 1; continue
        if x.startswith("--") or (x.startswith("-") and x != "-"): i += 1; continue
        break
    if i >= len(w): return None
    return w[i], w[i + 1:], cfg_opts


def _push_positionals(args):
    """git push 的位置参数（跳过选项和它们带的值）：第一个通常是远端，其余是 refspec。"""
    takes = ("--repo", "--receive-pack", "--exec", "-o", "--push-option", "--signed", "--recurse-submodules",
             "--shallow-since", "--shallow-exclude", "--deepen")
    pos, i, end = [], 0, False
    while i < len(args):
        a = args[i]
        if not end and a == "--": end = True; i += 1; continue
        if not end and a in takes: i += 2; continue
        if not end and a.startswith("--") and "=" in a: i += 1; continue
        if not end and a.startswith("-") and a != "-": i += 1; continue
        pos.append(a); i += 1
    return pos


def _gh_parse(words):
    """剥掉环境变量赋值、包装和 gh 全局选项；返回 (子命令, 子命令后的词) 或 None。"""
    w = _unwrap_cmd(words)
    if not w or os.path.basename(w[0]) != "gh": return None
    i, takes = 1, ("-R", "--repo", "--hostname")
    while i < len(w):
        x = w[i]
        if x in takes: i += 2; continue
        if x.startswith("--") and "=" in x: i += 1; continue
        if x.startswith("-"): i += 1; continue
        break
    if i >= len(w): return None
    return w[i], w[i + 1:]


def _draft_flag_ok(rest):
    """gh pr create 最终生效是草稿：只要出现任意 --draft=false/0/no/off（或 --no-draft、--draft 后跟 false/0/no/off）就不是草稿；
    否则要有 --draft、--draft=true、--draft=1。"""
    vals = [str(x).lower() for x in rest]
    for i, y in enumerate(vals):
        if y in ("--draft=false", "--draft=0", "--draft=no", "--draft=off", "--no-draft"): return False
        if y == "--draft" and i + 1 < len(vals) and vals[i + 1] in ("false", "0", "no", "off"): return False
    for y in vals:
        if y in ("--draft", "--draft=true", "--draft=1"): return True
    return False


try: rule_cmds = _rule_cmds(cmd)
except ValueError:
    block(T('护栏拦下。'))
for words, via_xargs in rule_cmds:
    gp = _git_parse(words)
    if gp is not None:
        sub, args, cfg_opts = gp
        if sub == "push":
            joined = " ".join(args)
            force = re.search(r"(^|\s)(-f|--force\S*|--mirror|--delete|-d|--prune)(\s|$)|(^|\s)\-[A-Za-z]*f[A-Za-z]*(?=\s|$)|(^|\s)\+\S+|(^|\s):\S+", joined)
            if owner:
                if force and re.search(r"\b(main|master)\b", joined):
                    block(T('不能强推或删除 main/master。'))
                if force:
                    pos = _push_positionals(args)
                    refs = pos[1:] if len(pos) > 1 else []
                    if via_xargs or any(re.search(r"[$`]|__YBCMDSUB__|__YBDYNAMIC__", str(a)) for a in args):
                        block(T('护栏拦下。'))
                    if not refs:
                        block(T('护栏拦下。'))
                    for ref in refs:
                        r = str(ref)
                        if re.search(r"[$`]|__YBCMDSUB__|__YBDYNAMIC__", r):
                            block(T('护栏拦下。'))
                        dst = r[1:] if r.startswith("+") else r
                        dst = dst.split(":", 1)[1] if ":" in dst else dst
                        dst = dst.replace("refs/heads/", "")
                        if re.search(r"(^|/)(main|master)$", dst):
                            block(T('不能强推或删除 main/master。'))
                        if not dst or dst in ("HEAD", "@") or dst.startswith("-"):
                            block(T('护栏拦下。'))
            else:
                if force or re.search(r"(^|\s)(--tags|--all|--follow-tags)(\s|$)", joined):
                    block(T('这个会话不是主人本人触发的：只能普通推送 bot/ 开头的分支，不能强推、删分支、推标签。'))
                pos = _push_positionals(args)
                refs = pos[1:] if len(pos) > 1 else []
                if not refs:
                    block(T('这个会话不是主人本人触发的：只能推 bot/ 开头的分支，{0} 不行。', "(no refspec)"))
                for ref in refs:
                    if "@" in ref.split(":", 1)[0] or "://" in ref: continue   # 远端地址，不是 refspec
                    ref = ref[1:] if ref.startswith("+") else ref
                    if ":" in ref:
                        dst = ref.split(":", 1)[1]
                    else:
                        dst = ref
                    dst = dst.replace("refs/heads/", "")
                    if dst != "HEAD" and not dst.startswith("bot/"):
                        block(T('这个会话不是主人本人触发的：只能推 bot/ 开头的分支，{0} 不行。', dst))
        if owner: continue
        if sub == "worktree" and args[:1] in (["remove"], ["prune"]):
            block(T('这个会话不是主人本人触发的：不能删工作树和分支（可能是别的任务正在用的）。清理请主人来。'))
        if sub == "branch" and re.search(r"(^|\s)(-D|-d|--delete)(?=\s|$)", " ".join(args)):
            block(T('这个会话不是主人本人触发的：不能删工作树和分支（可能是别的任务正在用的）。清理请主人来。'))
    if owner: continue
    gh = _gh_parse(words)
    if gh is None: continue
    sub, rest = gh
    act = next((x for x in rest if not str(x).startswith("-")), "")
    ok = (sub == "pr" and act in ("view", "list", "diff", "checks", "status")) \
        or (sub == "pr" and act == "create" and _draft_flag_ok(rest[1:])) \
        or (sub == "issue" and act in ("create", "view", "list", "comment", "status")) \
        or (sub == "repo" and act == "view") \
        or (sub == "run" and act in ("view", "list", "watch")) \
        or (sub == "search") \
        or (sub == "api" and not _api_write(rest))
    if not ok:
        block(T('这个会话不是主人本人触发的：gh 只能建草稿合并请求（gh pr create --draft）、看合并请求/issue/CI、提 issue 和评论。合并、发版、改设置请主人来。'))
sys.exit(0)
