#!/usr/bin/env python3
"""PreToolUse 钩子：按 config.json 的 command_guard 规则，限制哪些会话能跑某类 Bash 命令。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_OWNER、FCB_PRIVATE、FCB_TASK_ID、FCB_CONFIG
Output: 违规时 exit 2，stderr 写原因（Claude 能看到）；否则 exit 0
Pos:    机器人实例的硬限制，由 claude-settings.json 引用（matcher: Bash）
配置（config.json）:
  command_guard: [{"match": "<正则>", "allow": ["owner_private", ...], "why": "<可选，写给 Claude 的原因>"}]
  allow 可写：owner_private（主人私聊）、owner（主人在任何聊天里）、owner_task（主人派的任务）、task（任何任务）、anyone
  命令匹配到多条规则时，每条都要放行才放行。
为什么：把 MCP 换成命令行（如 mcporter）后，工具名的权限规则管不到它，只能按命令文字拦。
  按文字拦挡得住正常使用，挡不住存心绕过；凭据文件另由 credential_paths 拦。行末 heredoc 的正文不当命令判（wfpath.cut_heredocs，各护栏共用一份）。
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, os, re, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

def _load_wfpath():
    base = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    p = os.path.join(base, "wfpath.py")
    spec = importlib.util.spec_from_file_location("wfpath_command_guard_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


wfpath = _load_wfpath()
RULE_PREFIX = T('机器人规则：')
data = json.load(sys.stdin)
if data.get("tool_name") != "Bash": sys.exit(0)
cmd = wfpath.cut_heredocs((data.get("tool_input") or {}).get("command") or "")[0]   # 行末 heredoc 的正文先剥掉（各护栏共用一份判法），只判命令本身
try:
    with open(os.environ["FCB_CONFIG"]) as f: full = json.load(f)
except Exception as e:
    sys.stderr.write(RULE_PREFIX + wfpath.config_read_line(e) + "\n")
    sys.exit(2)
rules = full.get("command_guard") or []
bad = [p for p in wfpath.regex_problems(full) if p["key"].startswith("command_guard")]
if bad:
    sys.stderr.write(RULE_PREFIX + wfpath.regex_problem_line(bad[0], wfpath.cfg_lang(full)) + "\n")
    sys.exit(2)
owner, private, task = os.environ.get("FCB_OWNER") == "1", os.environ.get("FCB_PRIVATE") == "1", bool(os.environ.get("FCB_TASK_ID"))
who = {"anyone"}
if task: who |= {"task"} | ({"owner_task"} if owner else set())
elif owner: who |= {"owner"} | ({"owner_private"} if private else set())
for r in rules:
    hit = re.search(r.get("match") or "(?!)", cmd)
    if hit and not who & set(r.get("allow") or []):
        why = r.get("why") or T('这条命令这个会话不能用')
        sys.stderr.write(T('{0}{1}（{2}）。不要再试，也不要换别的命令或方式去做；需要的话请对方找主人。\n', RULE_PREFIX, why, hit.group(0)))
        sys.exit(2)
sys.exit(0)
