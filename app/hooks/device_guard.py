#!/usr/bin/env python3
"""PreToolUse 钩子：设备命令的红线、身份和独占租约（方案 4.8）。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_TASK_ID、FCB_OWNER、FCB_PRIVATE、FCB_CHAT_ID、FCB_SCOPE、FCB_CONFIG
Output: 命中设备命令且不该放时 exit 2，stderr 写原因（被谁占着、排第几、红线）；否则 exit 0
Pos:    实例钩子，claude-settings.json 的 PreToolUse（matcher Bash）引用；判断都在实例的 devices.py 里。
        行末 heredoc 的正文先剥掉（hook_failclosed.heredoc_free，各护栏共用一份判法），只判命令本身
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, os, signal, sys, threading, time
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

data = json.load(sys.stdin)
if data.get("tool_name") != "Bash":
    sys.exit(0)
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("fcb_devices", os.path.join(root, "devices.py"))
dev = importlib.util.module_from_spec(spec); spec.loader.exec_module(dev)
def too_slow(*_):
    sys.stderr.write(T('命令太绕，设备钩子 {0} 秒没查完，按拦处理。拆成几条简单的命令再跑。\n', dev.SCAN_S)); sys.stderr.flush()
    sys.exit(2)   # 独立脚本里同样是 exit 2、同样两句 stderr；进程内执行不能把宿主服务 os._exit 掉

is_main = threading.current_thread() is threading.main_thread()
old_handler = old_timer = None
t0 = 0.0
if is_main:
    # 记下外层（agent_hook.py 整串护栏时限）的 SIGALRM 处理器和剩余时间，查完原样还回去
    old_handler = signal.getsignal(signal.SIGALRM); old_timer = signal.getitimer(signal.ITIMER_REAL)
    t0 = time.monotonic()
    signal.signal(signal.SIGALRM, too_slow); signal.setitimer(signal.ITIMER_REAL, dev.SCAN_S)
try:
    scanned = (lambda: signal.setitimer(signal.ITIMER_REAL, 0)) if is_main else (lambda: None)
    rc, msg = dev.check(_hook_failclosed.heredoc_free((data.get("tool_input") or {}).get("command") or ""), scanned=scanned)
except RecursionError: rc, msg = 2, T('命令太绕（套的层数太多），设备钩子查不完，按拦处理。拆成几条简单的命令再跑。')
finally:
    if is_main:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        if old_timer and old_timer[0] > 0:
            left = old_timer[0] - (time.monotonic() - t0)
            if left > 0: signal.setitimer(signal.ITIMER_REAL, left, old_timer[1])
            else: signal.setitimer(signal.ITIMER_REAL, 0.0001)
if rc:
    sys.stderr.write(msg + "\n")
sys.exit(rc)
