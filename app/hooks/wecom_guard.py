#!/usr/bin/env python3
"""PreToolUse 钩子：按发消息的人限制 wecom-cli（企业微信 CLI）。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_OWNER（1 = 主人本人发的）
Output: 违规时 exit 2，stderr 写原因（Claude 能看到）；否则 exit 0
Pos:    机器人实例的硬限制，由 claude-settings.json 引用。不论是否启用企微渠道都挂上：本机装了 wecom-cli 并授权过，飞书里的会话也能调用它
规则:
  wecom-cli 用的是“机器人代主人”的授权，能读主人的邮件、文档、日程、微盘。
  - 所有人：不能动授权（auth），不能以主人名义发 IM（message send）或发、回、转邮件（mail send/reply/forward）。
  - 主人本人发的：其余命令可用。
  - 其他人发的：只能用机器人发消息（message aibot）和查通讯录（contact）；读企微聊天记录（chat）按身份策略
    identity.others = "bot_read_im"（默认）放行，其余一律不行。
  - 跨 IM 读取（config.json 的 cross_im_read，默认关）：关闭时，飞书来的会话不能读企微聊天记录（chat）。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, shlex, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

def _config_read_failed(e):
    """config.json 读不了/坏了的统一说法（走实例 wfpath.config_read_line 的双语词表；wfpath 读不到时用固定英文）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is not None: return w.config_read_line(e)
    return "config.json unreadable: %s" % e

data = json.load(sys.stdin)
cmd = _hook_failclosed.heredoc_free((data.get("tool_input") or {}).get("command", ""))   # 行末 heredoc 的正文不当命令判（各护栏共用一份判法）
_cp = os.environ.get("FCB_CONFIG")
if _cp:
    try:
        with open(_cp, encoding="utf-8") as f: cfg = json.load(f)
        if not isinstance(cfg, dict): raise ValueError(T('最外层不是对象'))
    except Exception as e:
        sys.stderr.write(T('机器人规则：') + _config_read_failed(e) + "\n"); sys.exit(2)
else:
    cfg = {}
WECOM_CALL = r"wecom-cli|@wecom/cli|cli-(linux|darwin|win32)-(x64|arm64)|\.config/wecom"   # 只认 wecom-cli 的各种调用写法，代码里出现 wecom 字样不算
if not re.search(WECOM_CALL, cmd, re.I):
    sys.exit(0)
owner = os.environ.get("FCB_OWNER") == "1"
cross_ok = cfg.get("cross_im_read", False) or os.environ.get("FCB_CHANNEL") == "wecom"
others_read = cfg.get("identity", {}).get("others", "bot_read_im") == "bot_read_im"

def block(msg):
    sys.stderr.write(T('机器人规则：') + msg + "\n"); sys.exit(2)

def _shell_commands(text):
    """把 Bash 命令按引号外分隔符切成各段的词（引号和转义已去掉）；引号不闭合抛 ValueError（失败关闭）。"""
    s = str(text or "").replace("\r\n", "\n")
    buf, quote, esc = [], "", False
    for ch in s:
        if esc: buf.append(ch); esc = False; continue
        if ch == "\\" and quote != "'": buf.append(ch); esc = True; continue
        if quote:
            buf.append(ch)
            if ch == quote: quote = ""
            continue
        if ch in ("'", '"'): quote = ch; buf.append(ch); continue
        if ch == "\n": buf.append(" ; "); continue
        buf.append(ch)
    if quote: raise ValueError("unclosed quote")
    lex = shlex.shlex("".join(buf), posix=True, punctuation_chars=";&|<>()")
    lex.whitespace_split = True; lex.commenters = ""
    toks = list(lex)
    segs, cur, i = [], [], 0
    while i < len(toks):
        t = toks[i]
        if t and set(t) <= set(";&|<>()"):
            if t in (";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}"):
                if cur: segs.append(cur); cur = []
                i += 1; continue
            i += 1
            if i < len(toks) and toks[i] and not set(toks[i]) <= set(";&|<>()"): i += 1   # 重定向目标
            continue
        cur.append(t); i += 1
    if cur: segs.append(cur)
    return segs

def _unwrap_words(words):
    w = list(words)
    for _ in range(8):
        while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]): w.pop(0)
        if not w: break
        base = os.path.basename(w[0])
        if base in ("time", "command", "exec", "nohup", "setsid"):
            w = w[1:]; continue
        if base == "env":
            rest = w[1:]
            while rest:
                if rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") and rest: rest.pop(0)
                elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", rest[0]): rest.pop(0)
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

_SERVICES = ("auth", "mail", "message", "contact", "chat", "doc", "document", "schedule", "calendar", "meeting",
             "drive", "approval", "todo", "help")
_VALUE_OPTS = frozenset(("--json", "--config", "--profile", "--chat-id", "--user-id", "--file", "--to", "--subject",
                         "--body", "--content", "--format", "--output", "--token", "--timeout", "--limit", "--offset",
                         "--cursor", "--folder", "--attachment", "--cc", "--bcc", "--reply-to", "--msgtype", "--agentid",
                         "--media", "--image", "--link", "--markdown", "--template", "--department-id", "--name",
                         "--email", "--mobile", "--start", "--end", "--title", "--description"))

_BOOL_OPTS = frozenset(("-h", "--help", "--version", "-v", "--verbose", "--debug", "--quiet", "--no-color", "-y", "--yes"))

def _next_is_value(args, i):
    """当前 token 是未知选项时：下一个不是选项、也不是服务/子命令动作，就当作它的值跳过。"""
    if i + 1 >= len(args): return False
    nxt = str(args[i + 1] or "")
    if not nxt or nxt.startswith("-"): return False
    low = nxt.lower()
    return low not in _SERVICES and low not in ("send", "reply", "forward", "list", "view", "show", "get", "search", "create", "delete")

def _parse_wecom(args):
    """从 wecom-cli 后面的词（引号已去掉）解析 (服务, 子命令)；跳过 flags 和它们带的值（引号包裹的 flag 值不算服务）。"""
    i, svc_i, svc = 0, None, ""
    while i < len(args):
        a = str(args[i] or "")
        if a.startswith("-"):
            if a in _VALUE_OPTS: i += 2; continue
            if "=" in a or a in _BOOL_OPTS: i += 1; continue
            i += 2 if _next_is_value(args, i) else 1; continue
        if a.lower() in _SERVICES:
            svc_i, svc = i, a.lower(); break
        i += 1
    if svc_i is None: return "", ""
    rest = args[svc_i + 1:]
    j, sub = 0, ""
    while j < len(rest):
        a = str(rest[j] or "")
        if a.startswith("-"):
            if a in _VALUE_OPTS: j += 2; continue
            if "=" in a or a in _BOOL_OPTS: j += 1; continue
            j += 2 if _next_is_value(rest, j) else 1; continue
        sub = a.lower(); break
    return svc, sub

if ".config/wecom" in cmd:
    block(T('企业微信凭证目录不能碰。'))
parsed_wecom = []
for seg in _shell_commands(cmd):
    w = _unwrap_words(seg)
    if not w: continue
    cmdword = os.path.basename(w[0])
    if re.search(WECOM_CALL, cmdword, re.I):
        svc, sub = _parse_wecom(w[1:])
        parsed_wecom.append((svc, sub, seg))
    elif not owner and any(re.search(WECOM_CALL, str(x), re.I) for x in w):
        block(T('这条消息不是主人本人发的，企业微信这边只能用机器人发消息（wecom-cli message aibot）和查通讯录（wecom-cli contact）。主人的邮件、文档、日程、微盘不能读，请对方找主人。'))
if not owner:
    for svc, sub, seg in parsed_wecom:
        help_only = svc in ("", "help") and any(x in ("-h", "--help") for x in seg)
        if not (svc == "contact" or (svc == "message" and sub == "aibot") or (svc == "chat" and others_read) or help_only):
            block(T('这条消息不是主人本人发的，企业微信这边只能用机器人发消息（wecom-cli message aibot）和查通讯录（wecom-cli contact）。主人的邮件、文档、日程、微盘不能读，请对方找主人。'))
    if not parsed_wecom and re.search(WECOM_CALL, cmd, re.I):
        block(T('这条消息不是主人本人发的，企业微信这边只能用机器人发消息（wecom-cli message aibot）和查通讯录（wecom-cli contact）。主人的邮件、文档、日程、微盘不能读，请对方找主人。'))
for svc, sub, seg in parsed_wecom:
    if svc == "chat" and not cross_ok:
        block(T('跨 IM 读取已关闭：飞书里的会话不能读企业微信聊天记录。'))
    if svc == "auth":
        block(T('不能改企业微信授权。'))
    if svc == "message" and sub == "send":
        block(T('不能以主人的名义在企业微信发消息。要发用 wecom-cli message aibot send（以机器人身份），或者请主人自己发。'))
    if svc == "mail" and sub in ("send", "reply", "forward"):
        block(T('不能以主人的名义发、回、转邮件。草拟好内容交给主人自己发。'))
    if not owner and not (svc == "contact" or (svc == "message" and sub == "aibot") or (svc == "chat" and others_read)
                          or svc in ("", "help")):
        block(T('这条消息不是主人本人发的，企业微信这边只能用机器人发消息和查通讯录。主人的邮件、文档、日程、微盘不能读，请对方找主人。'))
sys.exit(0)
