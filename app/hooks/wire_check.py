#!/usr/bin/env python3

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

# Input: argv = <agy|devin> <Python 解释器> <hook_supervisor.py> <总时限秒> <agents.py>；标准输入原样交给监管进程
# Output: 通过核验的 payload 原样一行；agy 失败输出 deny，Devin 失败输出 block。退出码照 agy/Devin 协议
# Pos: 外壳的一部分。shell 变量存不下 NUL 和结尾空行，所以监管输出的原始字节由这份独立校验程序核对；它不 import 监管文件
import json, math, os, signal, subprocess, sys

MARK = b"YB-HOOK-RESULT-V1"
MAX_PAYLOAD = 1024 * 1024


def finite(x):
    if isinstance(x, float) and not math.isfinite(x): raise ValueError("nonfinite")
    if isinstance(x, dict):
        for v in x.values(): finite(v)
    if isinstance(x, list):
        for v in x: finite(v)


def nodup(pairs):
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError("duplicate key")
        out[k] = v
    return out


def bad_const(x): raise ValueError("bad constant")


def compact(obj):
    finite(obj)
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()


def canonical_payload(mode, payload):
    """payload 必须是严格 JSON，并且整串等于监管能写出的 ASCII 紧凑形式之一。"""
    obj = json.loads(payload, object_pairs_hook=nodup, parse_constant=bad_const)
    finite(obj)
    if not isinstance(obj, dict): raise ValueError("not object")
    if mode == "agy":
        if obj.get("decision") == "allow":
            if set(obj) == {"decision"}: canon = {"decision": "allow"}
            elif set(obj) == {"decision", "overwrite"} and isinstance(obj["overwrite"], dict): canon = {"decision": "allow", "overwrite": obj["overwrite"]}
            else: raise ValueError("bad allow")
            kind = "allow"
        elif obj.get("decision") == "force_ask" and set(obj) == {"decision"}:
            canon = {"decision": "force_ask"}; kind = "ask"
        elif obj.get("decision") == "deny" and set(obj) == {"decision", "reason"} and isinstance(obj["reason"], str):
            canon = {"decision": "deny", "reason": obj["reason"]}; kind = "deny"
        else: raise ValueError("bad decision")
    else:
        if obj.get("decision") == "block" and set(obj) == {"decision", "reason"} and isinstance(obj["reason"], str):
            canon = {"decision": "block", "reason": obj["reason"]}; kind = "deny"
        elif set(obj) == {"hookSpecificOutput"}:
            h = obj["hookSpecificOutput"]
            if not isinstance(h, dict) or set(h) != {"hookEventName", "updatedInput"} or h["hookEventName"] != "PreToolUse" or not isinstance(h["updatedInput"], dict): raise ValueError("bad hook output")
            canon = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": h["updatedInput"]}}; kind = "allow"
        else: raise ValueError("bad decision")
    if compact(canon) != payload: raise ValueError("not canonical")
    return kind


def parse_wire(mode, data):
    """监管→外壳的原始字节：恰好一行；标记整词相等；长度字段无多余字符且和 payload 字节数一致。"""
    if not data.startswith(MARK + b" ") or not data.endswith(b"\n") or data.count(b"\n") != 1: raise ValueError("bad envelope")
    rest = data[len(MARK) + 1:-1]
    if rest == b"0":
        payload = b""
    else:
        length, sep, payload = rest.partition(b" ")
        if not sep or not length or length.startswith(b"0") or not length.isdigit(): raise ValueError("bad length")
        if len(payload) != int(length): raise ValueError("length mismatch")
    if len(payload) > MAX_PAYLOAD: raise ValueError("too large")
    if not payload:
        if mode != "devin": raise ValueError("empty payload")
        return "allow", payload
    return canonical_payload(mode, payload), payload


def run_supervisor(mode, py, sup, limit, entry):
    """标准输入直接交给监管进程；监管自己超时失灵时，外壳这一层也到点杀整组。"""
    cmd = [py, sup, mode, limit, py, entry]
    try:
        p = subprocess.Popen(cmd, stdin=sys.stdin.buffer, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError:
        return None, b""
    try:
        out, _ = p.communicate(timeout=float(limit) + 5)
        return p.returncode, out
    except (ValueError, subprocess.TimeoutExpired):
        try: os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError): pass
        try: p.communicate(timeout=1)
        except subprocess.TimeoutExpired: pass
        return None, b""


def main():
    mode, py, sup, limit, entry = sys.argv[1:6]
    rc, data = run_supervisor(mode, py, sup, limit, entry)
    payload, kind = b"", ""
    try:
        kind, payload = parse_wire(mode, data)
    except (ValueError, UnicodeDecodeError, RecursionError):
        kind, payload = "", b""
    valid = (rc == 10 and kind in ("allow", "ask")) or (rc == 11 and kind == "deny")
    if valid:
        if payload: sys.stdout.buffer.write(payload + b"\n")
        return 0 if kind in ("allow", "ask") or mode == "agy" else 2
    if mode == "agy":
        sys.stdout.write(T('{"decision":"deny","reason":"护栏没跑成，按拦下处理。"}\n'))
        return 0
    sys.stdout.write(T('{"decision":"block","reason":"护栏没跑成，按拦下处理。"}\n'))
    return 2


if __name__ == "__main__":
    try: rc = main()
    except Exception:
        if len(sys.argv) > 1 and sys.argv[1] == "devin":
            sys.stdout.write(T('{"decision":"block","reason":"护栏没跑成，按拦下处理。"}\n')); rc = 2
        else:
            sys.stdout.write(T('{"decision":"deny","reason":"护栏没跑成，按拦下处理。"}\n')); rc = 0
    sys.stdout.flush()
    os._exit(rc)
