#!/usr/bin/env python3
"""别家智能体的总钩子：把实例 claude-settings.json 里的护栏原样跑一遍。护栏出任何错都按拦下处理（那些 CLI 的钩子出错是放行）。

Input:  钩子 JSON（stdin，字段名跟 Claude Code 一样）；YB_HOOK_LOG（触发记录，服务用它核对钩子真的在跑）
Output: PreToolUse：exit 0 放行（可带 updatedInput）、exit 2 拦下；PostToolUse / PostToolUseFailure：additionalContext
Pos:    agents.py 写进智能体的钩子配置
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, signal, subprocess, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

LIMIT = int(os.environ.get("YB_HOOK_LIMIT") or 40)   # 整串护栏的总时限，要小于 agents.py 里写的 timeoutMs：到那边超时就是放行
TARGET_MAX = 500


def _late(*_): raise TimeoutError()


def _target(data):
    """被判对象的一行文本：Bash 是命令，文件工具是路径，别的工具是要紧参数的紧凑 JSON。截断，控制字符由 JSON 转义。"""
    args = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    v = args.get("command") if data.get("tool_name") == "Bash" else args.get("file_path")
    if not isinstance(v, str): v = json.dumps(args, ensure_ascii=False, separators=(",", ":"))
    return v[:TARGET_MAX] + ("…" if len(v) > TARGET_MAX else "")


def _write_log(data):
    """触发账一行一个 JSON：命令里的换行、模型注入的控制字符都不会变成另一条假记录。"""
    row = {"tag": "GUARD", "event": str(data.get("hook_event_name") or ""), "tool": str(data.get("tool_name") or ""), "target": _target(data)}
    with open(os.environ["YB_HOOK_LOG"], "a", encoding="utf-8") as f: f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    data = json.load(sys.stdin)
    ev = data["hook_event_name"]
    pre, base = ev == "PreToolUse", "PreToolUse" if ev == "PreToolUse" else "PostToolUse"
    _write_log(data)
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(os.environ.get("FCB_CONFIG") and os.path.dirname(os.environ["FCB_CONFIG"]) or os.path.dirname(here), "claude-settings.json")) as f:
        groups = json.load(f)["hooks"].get(base) or []
    if pre and not groups: raise RuntimeError(T('没有护栏配置'))
    updated, notes, service = None, [], False
    for g in groups:
        m = g.get("matcher") or "*"
        if m != "*" and not re.fullmatch(m, data["tool_name"]): continue
        for h in g.get("hooks") or []:
            r = subprocess.run(h["command"], shell=True, input=json.dumps(dict(data, hook_event_name=base)), capture_output=True, text=True, timeout=20)
            if pre and r.returncode:
                sys.stderr.write(r.stderr.strip() or T('护栏出错（{0}），按拦下处理。', r.returncode)); return 2
            if not r.stdout.strip(): continue
            try: o = json.loads(r.stdout).get("hookSpecificOutput") or {}
            except (ValueError, AttributeError):
                if pre: raise
                continue
            if pre and o.get("permissionDecision") in ("deny", "ask"):
                sys.stderr.write(o.get("permissionDecisionReason") or T('护栏拦下。')); return 2
            if pre and o.get("permissionDecisionReason") == "yb-service-control": service = True   # 这条是本实例的服务通道命令（scope_guard 的标记）
            if pre and o.get("updatedInput"): updated = o["updatedInput"]; data = dict(data, tool_input=updated)
            if o.get("additionalContext"): notes.append(o["additionalContext"])
    out = {"hookEventName": ev}
    if updated is not None: out.update(permissionDecision="allow", updatedInput=updated)
    if notes: out["additionalContext"] = "\n".join(notes)
    payload = {"hookSpecificOutput": out}
    # 适配器经 agents._guard 来问时（环境里有 YB_GUARD_CALL），把“服务通道命令”的标记合并进唯一一条 JSON 输出：
    # agy、Devin 的适配器据此不把它改写进沙箱（P1b MR6）。真 harness 的钩子调用没有这个环境，照旧按 out 决定输出。
    if service and os.environ.get("YB_GUARD_CALL") == "1": payload["yb_service_control"] = True
    if len(out) > 1 or "yb_service_control" in payload: print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, _late); signal.alarm(LIMIT)
    try: rc = main()
    except BaseException as e:
        try:
            detail = str(e)
            error = type(e).__name__ + (": " + detail if detail else "")
        except BaseException: error = "unknown"
        sys.stderr.write(T('护栏没跑成（{0}），按拦下处理。', error)); rc = 2
    sys.stdout.flush(); sys.stderr.flush(); os._exit(rc)   # stderr 不冲掉的话，拦下的原因（没有换行结尾）会丢，智能体只看到“护栏拦下（2）”
