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
cmd = _hook_failclosed.heredoc_free((data.get("tool_input") or {}).get("command", ""))   # 行末 heredoc 的正文不当命令判（各护栏共用一份判法）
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

if re.search(r"--no-verify|hookspath|GIT_CONFIG_|--config-env", cmd, re.I):
    block(T('不能绕过或改写 git 钩子。'))
if not owner and re.search(r"\benv\s+(-\S*[iu]|--ignore-environment|--unset)|\bunset\s+\S*(GIT|FCB)|\bsetsid\b|systemd-run|\bsudo\b", cmd):
    block(T('这个会话不是主人本人触发的：不能清掉或改写运行环境。'))
if re.search(r"\bgh\s+auth\s+(token|status\s+.*--show-token)|\.config/gh|git\s+credential", cmd):
    block(T('不能读 GitHub 登录凭证。'))

segs = re.split(r"\|\||&&|[|;\n]|\$\(|\x60", cmd)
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
