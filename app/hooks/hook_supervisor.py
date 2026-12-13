#!/usr/bin/env python3

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

# Input: argv = <agy|devin> <总时限秒> <Python 解释器> <agents.py>；标准输入是智能体给的钩子事件
# Output: 标准输出是内部协议一行 `YB-HOOK-RESULT-V1 <payload长度> <payload>`，退出码 10 是 allow/force_ask、11 是拦下；外壳只认这个信号。入口出错、超时、输出不对都按拦下
# Pos: agy/devin 钩子的监管进程。只用 Python 标准库，不从 PATH 找程序；子进程自成进程组，超时会杀整组；入口 stdout 走管道，孙子不能覆盖已经写出的字节
# 入口→监管协议：入口的标准输出必须是一行 `YB-HOOK-RESULT-V1 <紧凑JSON>\n`；JSON 的 decision 是 allow、force_ask（只给 agy）或 deny。
# agy 的 allow 可带 overwrite 对象，force_ask 不能带别的键（ACP 下放行不能夹带改写，改写必须等 ACP 权限复核）；Devin 的 allow 可带 updatedInput 对象，deny 必须带 reason 字符串；别的键、重复键、非有限数都非法。
# 监管→外壳的 payload 用 ASCII JSON，长度按字符数算（全是 ASCII，字符数等于字节数），外壳核对长度和 10/11 退出码代表的决定，对不上就回兜底拒绝。
import json, math, os, select, signal, subprocess, sys, tempfile, time

START = time.monotonic()
MAX_IO = 1024 * 1024
MARK = "YB-HOOK-RESULT-V1"
ALLOW_RC, DENY_RC = 10, 11
AGY_DENY = {"decision": "deny", "reason": T('护栏没跑成，按拦下处理。')}
AGY_BAD = {"decision": "deny", "reason": T('护栏输出不是规范 JSON，按拦下处理。')}
DEVIN_BLOCK = {"decision": "deny", "reason": T('护栏没跑成，按拦下处理。')}
DEVIN_BAD = {"decision": "deny", "reason": T('护栏输出不是规范 JSON，按拦下处理。')}


def finite(obj):
    """递归拒掉 NaN、Infinity，以及 1e999 这种解析后变成 inf 的数。"""
    if isinstance(obj, float) and not math.isfinite(obj): raise ValueError("non-finite number")
    if isinstance(obj, dict):
        for v in obj.values(): finite(v)
    elif isinstance(obj, list):
        for v in obj: finite(v)


def compact(obj):
    """一行紧凑 JSON；字符串里的换行一定转义，不会有裸换行。序列化层再拒一次非有限数。"""
    finite(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def no_dupes(pairs):
    """JSON 对象里重复的键按非法处理（json 默认取最后一个，太容易被误读）。"""
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError("duplicate key")
        out[k] = v
    return out


def bad_constant(x):
    raise ValueError("non-finite constant " + x)


def strict_json(text):
    """严格 JSON：NaN/Infinity 字面量、1e999 变成的非有限数、重复键都非法。"""
    obj = json.loads(text, object_pairs_hook=no_dupes, parse_constant=bad_constant)
    finite(obj)
    return obj


def valid_result(obj, mode):
    """入口结果的形状。额外键也算形状不对：下游不应该猜它是什么意思。"""
    if not isinstance(obj, dict): raise ValueError("not an object")
    decision = obj.get("decision")
    if decision == "deny":
        if set(obj) != {"decision", "reason"} or not isinstance(obj.get("reason"), str): raise ValueError("bad deny")
        return obj
    if decision == "force_ask" and mode == "agy":
        if set(obj) != {"decision"}: raise ValueError("bad force_ask")
        return obj
    if decision == "allow":
        key = "overwrite" if mode == "agy" else "updatedInput"
        if any(k not in ("decision", key) for k in obj): raise ValueError("bad allow keys")
        if key in obj and not isinstance(obj[key], dict): raise ValueError("bad " + key)
        return obj
    raise ValueError("bad decision")


def parse_envelope(data, mode):
    """入口→监管的一层：固定标记、恰好一行、UTF-8、严格 JSON、严格结果形状。"""
    if not data or len(data) > MAX_IO: raise ValueError("bad size")
    text = data.decode("utf-8")
    if not text.startswith(MARK + " ") or not text.endswith("\n") or text.count("\n") != 1: raise ValueError("bad envelope")
    return valid_result(strict_json(text[len(MARK) + 1:-1]), mode)


def read_stdin(deadline):
    """在 deadline 前读完整份标准输入。不关闭、超过上限都在时限内报错，不把后面的执行时间吃光。"""
    fd = sys.stdin.buffer.fileno()
    chunks, total = [], 0
    while True:
        left = deadline - time.monotonic()
        if left <= 0: raise TimeoutError("stdin timeout")
        ready, _, _ = select.select([fd], [], [], left)
        if not ready: raise TimeoutError("stdin timeout")
        part = os.read(fd, min(65536, MAX_IO + 1 - total))
        if not part: return b"".join(chunks)
        chunks.append(part); total += len(part)
        if total > MAX_IO: raise ValueError("stdin too large")


def kill_group(p, sig):
    try: os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError): pass


def run_entry(mode, deadline, py, entry, data):
    """跑入口。stdout 走管道：孙子只能往后面追加字节（输出就不再是恰好一行），不能像覆盖临时文件那样改掉前面的放行/拦截；stderr 落临时文件。"""
    total = max(0.01, deadline - time.monotonic())
    grace = min(0.8, max(0.05, total * 0.25))
    errp = tempfile.TemporaryFile()
    try:
        p = subprocess.Popen([py, entry, mode + "-hook"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errp, start_new_session=True)
    except OSError:
        errp.close(); raise
    timed = False
    try:
        try:
            out, _ = p.communicate(input=data, timeout=max(0.01, min(total - grace, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            timed = True
            kill_group(p, signal.SIGTERM)
            try:
                p.communicate(timeout=max(0.01, min(grace * 0.5, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                kill_group(p, signal.SIGKILL)
                try: p.communicate(timeout=max(0.01, deadline - time.monotonic()))
                except subprocess.TimeoutExpired: pass
            out = b""
        return p.returncode, timed, out[:MAX_IO + 1]
    finally:
        errp.close()


def final_obj(mode, payload):
    """监管→外壳的一行里放的最终 JSON。Devin 无改写放行不带 JSON（外壳只回退出码 0）。"""
    if payload["decision"] == "deny":
        if mode == "agy": return {"decision": "deny", "reason": payload["reason"]}
        return {"decision": "block", "reason": payload["reason"]}
    if mode == "agy":
        if payload["decision"] == "force_ask": return {"decision": "force_ask"}
        out = {"decision": "allow"}
        if "overwrite" in payload: out["overwrite"] = payload["overwrite"]
        return out
    if "updatedInput" in payload:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": payload["updatedInput"]}}
    return None


def compact_wire(obj):
    """监管→外壳的 ASCII JSON：全是 ASCII 时字符数就是字节数，外壳能按长度核对整串没被改过。"""
    finite(obj)
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def emit_result(mode, payload):
    """监管→外壳：固定标记后先写 payload 长度，再写 payload；退出码 10 是 allow/force_ask、11 是拦下。空输出永远不代表放行。"""
    obj = final_obj(mode, payload)
    text = "" if obj is None else compact_wire(obj)
    line = MARK + " " + str(len(text)) + ((" " + text) if text else "") + "\n"
    sys.stdout.write(line)
    sys.stdout.flush()
    return ALLOW_RC if payload["decision"] in ("allow", "force_ask") else DENY_RC


def fallback(mode, bad=False):
    payload = (AGY_BAD if bad else AGY_DENY) if mode == "agy" else (DEVIN_BAD if bad else DEVIN_BLOCK)
    try: return emit_result(mode, payload)
    except Exception: return DENY_RC


def main(argv):
    if len(argv) != 5 or argv[1] not in ("agy", "devin"): return 2
    mode = argv[1]
    try:
        limit = float(argv[2])
        if not math.isfinite(limit) or limit <= 0: raise ValueError
    except ValueError: return 2
    deadline = START + limit
    reserve = min(0.2, max(0.02, limit * 0.05))
    try:
        data = read_stdin(deadline - reserve)
        data.decode("utf-8")   # 钩子事件本身必须是 UTF-8；假入口也不能靠不读输入把坏事件变成放行
    except (OSError, TimeoutError, ValueError, UnicodeDecodeError):
        return fallback(mode)
    try:
        rc, timed, out = run_entry(mode, deadline, argv[3], argv[4], data)
    except (OSError, ValueError):
        return fallback(mode)
    if timed: return fallback(mode)
    try:
        payload = parse_envelope(out, mode)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return fallback(mode, bad=True)
    if payload["decision"] == "allow" and rc != 0: return fallback(mode)
    return emit_result(mode, payload)


if __name__ == "__main__":
    try: sys.exit(main(sys.argv))
    except Exception:
        try: sys.exit(fallback(sys.argv[1] if len(sys.argv) > 1 else "agy"))
        except Exception: sys.exit(2)
