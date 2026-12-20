"""Claude Code 适配与事件流解析（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

__all__ = ('claude_init', 'claude_bin', 'claude_session_command', 'claude_accept_command', 'claude_command', 'claude_env', 'claude_tips', 'claude_stream', 'claude_usage', 'Passthrough', '_claude_stream_text')

def claude_init(self, conf=None): self.conf = conf or {}

def claude_bin(self):
    """Claude Code 在用的那一份程序：任务开工时记下的（pinned）优先，它也会被自动换；其次是盘上记的在用版（live_bin：更新闭环换上的那一版，
    updates.use_claude 写的，跟别的家同一份记录——任务 runner 读盘取，不靠服务起它时的 PATH）；没记过再按 claude 在 PATH 的绝对项里找
    （排在最前的是 updates.py 换上的独立目录版）。找不到返回空串（起程序时照旧按名字写，跟以前一样）。"""
    p = ag._pinned(self) or ag.live_bin("claude") or ag._which_secure("claude")
    return os.path.realpath(os.path.expanduser(p)) if p else ""

def claude_session_command(self, tk, t):
    """Claude 自己的会话命令；模型、思考档、角色禁用的工具、常驻提示词整个任务不变。程序写绝对真实路径（bin()）：开工时记下的那一份。"""
    cmd = tk.claude_args(tk.rules_for_task(t))
    if (b := self.bin()): cmd[0] = b
    if t.get("model"): cmd += ["--model", t["model"]]
    if t.get("effort"): cmd += ["--effort", t["effort"]]
    deny = ag.permcaps.native_deny_tools(tk.roles().get(t.get("role") or "", {}).get("deny") or [])   # 能力名、组名翻成工具名，原生才认
    if deny: cmd += ["--disallowedTools"] + deny
    return cmd

def claude_accept_command(self, tk, t, sid, budget):
    cmd = self.session_command(tk, t) + ["--output-format", "stream-json", "--verbose", "--session-id", sid, "--json-schema", tk.ACCEPT_SCHEMA]
    if budget: cmd += ["--max-budget-usd", f"{budget:.2f}"]
    return cmd

def claude_command(self, tk, t, prompt, resume, fork, box):
    cmd = tk.session_cmd(t) + ["--output-format", "stream-json", "--verbose"]
    if not tk.team_lead_task(t):
        left = (t.get("budget") or tk.T["budget_default"]) - (t.get("cost") or 0)
        cmd += ["--max-budget-usd", f"{max(0.5, left):.2f}"]   # 这一轮到检查点为止（CLI 按单次调用算）；停下后会话还在，加了预算接着跑
    if resume: cmd += ["--resume", t["session_id"]]
    elif fork: cmd += ["--resume", fork, "--fork-session", "--session-id", t["session_id"]]
    else: cmd += ["--session-id", t["session_id"]]
    return box + cmd, prompt

def claude_env(self, tk, t): return tk.advisor_env(t)

def claude_tips(self):
    """只有 Claude Code 才有的工具和拦截，给任务首条提示加几句；别家的 Agent 没有这些，不提。"""
    return [T('先用待办工具列计划。'),
            T('派子代理时按子活儿挑模型：查找、汇总、机械改动用 haiku，常规编码和测试用 sonnet，难的设计和排查才用 opus。'),
            T('读被拦的路径时，Claude Code 自己的权限拦截也一样走 `tasks.py grant` 申请，别换路去读。')]

def claude_stream(self, tk, t): return ag.Passthrough()

def claude_usage(self, tk):
    """订阅额度：只读服务存的快照（tasks.quota()，Claude 每轮的 rate_limit_event 写的）。过了刷新时间的窗口不算。"""
    import time
    q, now, ws = tk.quota(), time.time(), []
    for k, n in (("five_hour", T('5 小时')), ("seven_day", T('7 天'))):
        w = (q.get("windows") or {}).get(k)
        if not w or (w.get("resetsAt") and w["resetsAt"] <= now): continue
        u = 1 if w.get("status") == "rejected" else (w.get("utilization") or 0)
        ws.append({"name": n, "left": max(0.0, min(1.0, 1 - u)), "resets_at": w.get("resetsAt") or None})
    return ag._usage(self, windows=ws, note="" if ws else T('还没有数据（任务跑起来后才有），或者窗口已经刷新'))

class Passthrough:
    trouble, quiet = "", False
    def feed(self, obj): return [obj]

def _claude_stream_text(text, start=False):
    """别家智能体的增量文字翻成 Claude stream-json 的流式事件；bridge 只认这一种形状。"""
    out = []
    if start: out.append({"type": "stream_event", "event": {"type": "message_start"}})
    if text: out.append({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}})
    return out
