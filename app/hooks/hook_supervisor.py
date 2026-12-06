#!/usr/bin/env python3
# Input: argv = <agy|devin> <总时限秒> <Python 解释器> <agents.py>；标准输入是智能体给的钩子事件
# Output: agy 的标准输出恰好一行规范 JSON；devin 照它的协议以退出码 0/2 回答。入口出错、超时、输出不对都按拦下
# Pos: agy/devin 钩子的监管进程。只用 Python 标准库，不从 PATH 找程序；子进程自成进程组，超时会杀整组
import json, math, os, signal, subprocess, sys, tempfile, time

MAX_OUT = 1024 * 1024
AGY_DENY = {"decision": "deny", "reason": "护栏没跑成，按拦下处理。"}
AGY_BAD = {"decision": "deny", "reason": "护栏输出不是规范 JSON，按拦下处理。"}
DEVIN_BLOCK = {"decision": "block", "reason": "护栏没跑成，按拦下处理。"}


def compact(obj):
    """一行紧凑 JSON；字符串里的换行一定转义，不会有裸换行。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def emit(obj):
    sys.stdout.write(compact(obj) + "\n")
    sys.stdout.flush()


def no_dupes(pairs):
    """JSON 对象里重复的键按非法处理（json 默认取最后一个，太容易被误读）。"""
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError("duplicate key")
        out[k] = v
    return out


def parse_one(data):
    """整份标准输入必须恰好是一个 JSON 对象；多段 JSON、后面带垃圾、非法 Unicode 都报错。"""
    if len(data) > MAX_OUT: raise ValueError("too large")
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=no_dupes)
    if not isinstance(obj, dict): raise ValueError("not an object")
    return obj


def valid_agy(data):
    """agy 的合法回答：{}，或顶层 decision 是 allow/deny；overwrite 只允许挂在 allow 上且必须是对象。"""
    obj = parse_one(data)
    if not obj: return obj
    decision = obj.get("decision")
    if decision not in ("allow", "deny"): raise ValueError("bad decision")
    if "overwrite" in obj and (decision != "allow" or not isinstance(obj["overwrite"], dict)): raise ValueError("bad overwrite")
    return obj


def kill_group(p, sig):
    try: os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError): pass


def run_entry(mode, limit, py, entry, data):
    """跑入口。stdout/stderr 落临时文件，不经过管道：孙子进程握着管道也不会把 communicate 拖住。"""
    end = time.monotonic() + limit
    grace = min(0.8, max(0.05, limit * 0.25))
    outp, errp = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    try:
        p = subprocess.Popen([py, entry, mode + "-hook"], stdin=subprocess.PIPE, stdout=outp, stderr=errp, start_new_session=True)
    except OSError:
        outp.close(); errp.close(); raise
    timed = False
    try:
        try:
            p.communicate(input=data, timeout=max(0.01, min(limit - grace, end - time.monotonic())))
        except subprocess.TimeoutExpired:
            timed = True
            kill_group(p, signal.SIGTERM)
            try:
                p.communicate(timeout=max(0.01, min(grace * 0.5, end - time.monotonic())))
            except subprocess.TimeoutExpired:
                kill_group(p, signal.SIGKILL)
                try: p.communicate(timeout=max(0.01, end - time.monotonic()))
                except subprocess.TimeoutExpired: pass
        outp.seek(0)
        return p.returncode, timed, outp.read(MAX_OUT + 1)
    finally:
        outp.close(); errp.close()


def agy_main(rc, timed, data):
    if timed or rc != 0:
        emit(AGY_DENY); return 0
    try: obj = valid_agy(data)
    except (UnicodeDecodeError, ValueError):
        emit(AGY_BAD); return 0
    emit(obj); return 0


def devin_main(rc, timed, data):
    """Devin：0 是放行，2 是拦下。放行时只认空输出或 hookSpecificOutput；其余一律改成拦下。"""
    if timed or rc not in (0, 2):
        emit(DEVIN_BLOCK); return 2
    if rc == 2:
        try: obj = parse_one(data)
        except (UnicodeDecodeError, ValueError): obj = DEVIN_BLOCK
        emit(obj); return 2
    if not data:
        return 0
    try:
        obj = parse_one(data)
        if not isinstance(obj.get("hookSpecificOutput"), dict): raise ValueError("not a Devin allow answer")
    except (UnicodeDecodeError, ValueError):
        emit(DEVIN_BLOCK); return 2
    emit(obj); return 0


def main(argv):
    if len(argv) != 5 or argv[1] not in ("agy", "devin"): return 2
    mode = argv[1]
    try:
        limit = float(argv[2])
        if not math.isfinite(limit) or limit <= 0: raise ValueError
    except ValueError: return 2
    data = sys.stdin.buffer.read()
    try: rc, timed, out = run_entry(mode, limit, argv[3], argv[4], data)
    except (OSError, ValueError):
        if mode == "agy": emit(AGY_DENY); return 0
        emit(DEVIN_BLOCK); return 2
    return agy_main(rc, timed, out) if mode == "agy" else devin_main(rc, timed, out)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
