#!/usr/bin/env python3
"""别家智能体的总钩子：把实例 claude-settings.json 里的护栏原样跑一遍。护栏出任何错都按拦下处理（那些 CLI 的钩子出错是放行）。

Input:  钩子 JSON（stdin，字段名跟 Claude Code 一样）；YB_HOOK_LOG（触发记录，服务用它核对钩子真的在跑）
Output: PreToolUse：exit 0 放行（可带 updatedInput）、exit 2 拦下；PostToolUse / PostToolUseFailure：additionalContext
Pos:    agents.py 写进智能体的钩子配置

进程内执行（perf65）：claude-settings.json 里纯 Python 调用本实例 hooks/ 下内建护栏脚本的命令，走同进程执行引擎：
每次调用都用全新命名空间 exec 缓存下来的编译结果（不会残留上一次的配置、身份或全局列表/字典缓存），编译结果按
(realpath, st_ino, st_mtime_ns, st_size) 缓存；其余任意命令（shell 脚本、带参数、外部二进制、用户自定义钩子）原样回落
subprocess.run(shell=True, timeout=20)。YB_HOOK_INPROC=0 强制全部退回子进程（排障对比与等价性测试用；不是 run_inproc 多线程并发的替代）。
run_inproc(data, env=None, cwd=None, settings_path=None, lock=None) -> (rc, stdout, stderr) 供上层同进程调用方直接使用；
它会临时切进程级状态且不自带全局锁，非线程安全：单线程调用方可直接调用；并发调用方必须由外部传入共享锁（lock=）
把所有同进程调用串行化，或改用子进程（在同进程调用 run_inproc 时设 YB_HOOK_INPROC=0 不能让它变成线程安全）。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import contextlib, io, json, os, re, signal, subprocess, sys, threading, time
try:
    import hook_failclosed as _hook_failclosed
except ImportError:
    _spec = importlib.util.spec_from_file_location("hook_failclosed", os.path.join(os.path.dirname(os.path.abspath(__file__)), "hook_failclosed.py"))
    _hook_failclosed = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_hook_failclosed)

_hook_failclosed.install()

LIMIT = int(os.environ.get("YB_HOOK_LIMIT") or 40)   # 整串护栏的总时限，要小于 agents.py 里写的 timeoutMs：到那边超时就是放行
TARGET_MAX = 500

# 本引擎认得的内建护栏：只做纯 Python 调本实例 hooks/ 下这些固定文件名的脚本；其余命令一律走子进程。
_INPROC_GUARDS = frozenset(("private_guard.py", "git_guard.py", "lark_identity.py", "wecom_guard.py",
                            "scope_guard.py", "mcp_guard.py", "device_guard.py", "command_guard.py",
                            "irreversible_gate.py", "task_inbox.py"))
_PY_NAME = re.compile(r"^python(?:\d+(?:\.\d+)*)?$")
_NO_TARGET = object()      # 命令不是可安全进程内执行的内建护栏（回落子进程）
_MISSING = object()
_CODE_CACHE = {}           # (realpath, ino, mtime_ns, size) -> compile 结果（每次用全新命名空间 exec）
_HELPER_CACHE = {}         # (path, ino, mtime_ns, size, ...) -> 实例里的 hook_failclosed.py / i18n.py 模块
_TASKS_CACHE = {}          # 实例根目录 -> (key, tasks 模块)：同实例重复调用复用，换实例或状态变了重读
_INSTANCE_ROOTS = set()    # 进程内出现过的实例根真实路径（换实例时清掉旧实例带进来的 sys.modules 条目）
_SETTINGS_OVERRIDE = None
_ACTIVE_ROOT = None

class _Result:
    __slots__ = ("returncode", "stdout", "stderr")
    def __init__(self, returncode, stdout, stderr):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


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


def _settings_path(here):
    """claude-settings.json 的路径：run_inproc 显式给了就用它，否则跟原来一样读 FCB_CONFIG 旁边或钩子上一层。"""
    if _SETTINGS_OVERRIDE: return _SETTINGS_OVERRIDE
    return os.path.join(os.environ.get("FCB_CONFIG") and os.path.dirname(os.environ["FCB_CONFIG"]) or os.path.dirname(here), "claude-settings.json")


def _file_key(path):
    st = os.stat(path)
    return (os.path.realpath(path), st.st_ino, st.st_mtime_ns, st.st_size)


def _pure_python_words(command):
    """严格拆出恰好两个词：Python 解释器 + 本地 .py 脚本路径。引号内按 shell 词法还原；任何重定向/管道/变量/通配/
    命令替换/注释/换行/额外参数都判为不是纯调用（返回 _NO_TARGET，原样回落子进程）。"""
    if not isinstance(command, str) or not command or len(command) > 4096: return _NO_TARGET
    if "\n" in command or "\r" in command or "\0" in command: return _NO_TARGET
    words, cur, started, i, n = [], [], False, 0, len(command)
    while i < n:
        c = command[i]
        if c in " \t":
            if started: words.append("".join(cur)); cur, started = [], False
            i += 1; continue
        if c == "'":
            started = True; i += 1; j = command.find("'", i)
            if j < 0: return _NO_TARGET
            cur.append(command[i:j]); i = j + 1; continue
        if c == '"':
            started = True; i += 1
            while i < n:
                ch = command[i]
                if ch == '"': i += 1; break
                if ch in "$`": return _NO_TARGET
                if ch == "\\":
                    if i + 1 >= n: return _NO_TARGET
                    nxt = command[i + 1]
                    if nxt in '"\n':
                        if nxt == "\n": i += 2; continue
                        cur.append(nxt); i += 2; continue
                    if nxt in "$`":
                        cur.append(nxt); i += 2; continue
                    cur.append(ch); i += 1; continue
                cur.append(ch); i += 1
            else: return _NO_TARGET
            continue
        if c == "\\":
            if i + 1 >= n or command[i + 1] in "\r\n": return _NO_TARGET
            started = True; cur.append(command[i + 1]); i += 2; continue
        if c in "|&;<>()$`*?[#": return _NO_TARGET
        started = True; cur.append(c); i += 1
    if started: words.append("".join(cur))
    if len(words) != 2: return _NO_TARGET
    return words[0], words[1]


def _inproc_script(command, roots):
    """命令是否严格是 python3 <本实例 hooks 内建 .py>：是则返回 (realpath, 调用路径, stat, hooks_dir, root)，否则 _NO_TARGET。
    roots 是该实例可能的根（settings 所在目录、FCB_CONFIG 所在目录）；脚本调用路径和真实路径都必须落在
    该根的 hooks/ 下（真实路径校验挡住软链逃逸）。"""
    words = _pure_python_words(command)
    if words is _NO_TARGET: return _NO_TARGET
    interp, script = words
    if not _PY_NAME.match(os.path.basename(interp)): return _NO_TARGET
    if not script.endswith(".py") or not os.path.isabs(script): return _NO_TARGET
    base = os.path.basename(script)
    if base not in _INPROC_GUARDS: return _NO_TARGET
    script_abs = os.path.abspath(script)
    try:
        real = os.path.realpath(script); st = os.stat(real)
    except OSError:
        return _NO_TARGET
    if not os.path.isfile(real): return _NO_TARGET
    for root in roots:
        hooks_dir = os.path.join(root, "hooks")
        if os.path.dirname(script_abs) != hooks_dir: continue           # 命令给的路径必须在实例 hooks/ 下
        if os.path.dirname(real) != os.path.realpath(hooks_dir): continue  # 真实路径也不得靠软链逃出 hooks/
        return (real, script_abs, st, hooks_dir, root)
    return _NO_TARGET


def _compiled(real, st):
    key = (real, st.st_ino, st.st_mtime_ns, st.st_size)
    code = _CODE_CACHE.get(key)
    if code is not None: return code
    with open(real, "rb") as f: src = f.read()
    code = compile(src, real, "exec")
    _CODE_CACHE[key] = code
    for k in [k for k in _CODE_CACHE if k[0] == real and k != key]: _CODE_CACHE.pop(k, None)
    return code


def _load_code(path):
    """进程内护栏加载同级部件用的编译缓存回调：按 (realpath, ino, mtime_ns, size) 命中 _CODE_CACHE，文件换了自然失效。"""
    real = os.path.realpath(path)
    st = os.stat(real)
    return _compiled(real, st)


def _helper_module(path, extra=()):
    """按文件状态缓存实例里的辅助模块（hook_failclosed.py、i18n.py）；不存在返回 _MISSING。"""
    if not os.path.isfile(path): return _MISSING
    try:
        key = _file_key(path)
        for p in extra:
            if os.path.isfile(p): key += _file_key(p)
    except OSError:
        return _MISSING
    mod = _HELPER_CACHE.get(key)
    if mod is not None: return mod
    name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _HELPER_CACHE[key] = mod
    for k in [k for k in _HELPER_CACHE if k[0] == key[0] and k != key]: _HELPER_CACHE.pop(k, None)
    return mod


def _tasks_key(root):
    tp = os.path.join(root, "tasks.py")
    if not os.path.isfile(tp): return _MISSING
    try:
        key = _file_key(tp)
        cp = os.path.join(root, "config.json")
        if os.path.isfile(cp): key += _file_key(cp)
    except OSError:
        return _MISSING
    return key


def _swap_module(saved, name, mod):
    saved["mods"].append((name, sys.modules.get(name, _MISSING)))
    if mod is _MISSING: sys.modules.pop(name, None)
    else: sys.modules[name] = mod


def _enter_guard_env(basename, hooks_dir, root):
    """隔离一次护栏执行的外部环境：临时加 sys.path、清掉别的实例带进来的模块、换实例自己的辅助模块。"""
    global _ACTIVE_ROOT
    saved = {"path": sys.path[:], "excepthook": sys.excepthook, "mods": [], "root": root, "basename": basename}
    if _ACTIVE_ROOT != root:
        # 换实例才需要清旧实例带进 sys.modules 的模块；同一实例的重复调用不扫（避免每次几百次 realpath）
        for name, mod in list(sys.modules.items()):
            f = getattr(mod, "__file__", None)
            if not isinstance(f, str) or not f: continue
            rf = os.path.realpath(f)
            for other in _INSTANCE_ROOTS:
                if other != root and (rf == other or rf.startswith(other + os.sep)):
                    sys.modules.pop(name, None); break
        _ACTIVE_ROOT = root
    _INSTANCE_ROOTS.add(root)
    sys.path.insert(0, hooks_dir)
    if root != hooks_dir: sys.path.insert(0, root)
    hf = _helper_module(os.path.join(hooks_dir, "hook_failclosed.py"))
    _swap_module(saved, "hook_failclosed", hf)
    if basename == "lark_identity.py":
        i18n = _helper_module(os.path.join(root, "i18n.py"))
        _swap_module(saved, "i18n", i18n)
    if basename in ("task_inbox.py", "irreversible_gate.py"):
        key = _tasks_key(root)
        cached = _TASKS_CACHE.get(root)
        if key is not _MISSING and cached is not None and cached[0] == key:
            _swap_module(saved, "tasks", cached[1])
        else:
            _swap_module(saved, "tasks", _MISSING)
    return saved


def _leave_guard_env(saved):
    basename, root = saved["basename"], saved["root"]
    if basename in ("task_inbox.py", "irreversible_gate.py"):
        key = _tasks_key(root)
        cur = sys.modules.get("tasks")
        if cur is not None and key is not _MISSING:
            f = getattr(cur, "__file__", "")
            if os.path.realpath(str(f or "")) == os.path.realpath(os.path.join(root, "tasks.py")):
                _TASKS_CACHE[root] = (key, cur)
    for name, old in reversed(saved["mods"]):
        if old is _MISSING: sys.modules.pop(name, None)
        else: sys.modules[name] = old
    sys.path[:] = saved["path"]
    sys.excepthook = saved["excepthook"]


def _exit_code(exc, err):
    """SystemExit(code) 按独立脚本的退出语义还原：None/0→0，整数→该整数，其它→写 stderr 且 1。"""
    code = exc.code
    if code is None: return 0
    if isinstance(code, int): return code
    try: text = str(code)
    except BaseException: text = type(code).__name__
    if text: err.write(text if text.endswith("\n") else text + "\n")
    return 1


def _failclosed_detail(exc, failclosed=_hook_failclosed):
    """跟 hook_failclosed 同一口径的护栏没跑成提示。"""
    try:
        return failclosed._message("", type(exc), exc)
    except BaseException:
        return "guard did not run; blocked.\n"


def _run_guard(real, script_abs, st, hooks_dir, root, payload):
    """执行一条内建护栏：隔离 stdin/stdout/stderr/env/cwd/argv，捕获 SystemExit 与所有异常（失败关闭 rc=2）。"""
    basename = os.path.basename(real)
    out, err = io.StringIO(), io.StringIO()
    saved_streams = (sys.stdin, sys.stdout, sys.stderr, sys.argv[:])
    saved = None
    use_timer = threading.current_thread() is threading.main_thread()
    old_handler = old_timer = None
    t0 = 0.0
    if use_timer:
        old_handler = signal.getsignal(signal.SIGALRM); old_timer = signal.getitimer(signal.ITIMER_REAL)
        rem = old_timer[0] if old_timer and old_timer[0] > 0 else 0.0
        budget = 20.0 if rem <= 0 else min(20.0, max(0.001, rem))
        t0 = time.monotonic()
        signal.signal(signal.SIGALRM, _late); signal.setitimer(signal.ITIMER_REAL, budget)
    rc = 2
    try:
        sys.stdin, sys.stdout, sys.stderr, sys.argv = io.StringIO(payload), out, err, [script_abs]
        saved = _enter_guard_env(basename, hooks_dir, root)
        try:
            code = _compiled(real, st)
            # __file__ 用命令调用的路径（跟独立子进程一致）：实例 hooks/ 是通往 releases/<版本>/ 的软链，护栏按 __file__ 找实例根
            ns = {"__name__": "__main__", "__file__": script_abs, "__package__": None, "__spec__": None, "_YB_LOAD_CODE": _load_code}
            old_load = getattr(sys, "_yb_load_code", _MISSING)
            sys._yb_load_code = _load_code
            try:
                exec(code, ns)
            finally:
                if old_load is _MISSING: delattr(sys, "_yb_load_code")
                else: sys._yb_load_code = old_load
            rc = 0
        except SystemExit as e:
            rc = _exit_code(e, err)
        except BaseException as e:
            err.write(_failclosed_detail(e)); rc = 2
    finally:
        if saved is not None: _leave_guard_env(saved)
        sys.stdin, sys.stdout, sys.stderr = saved_streams[0], saved_streams[1], saved_streams[2]
        sys.argv = saved_streams[3]
        if use_timer:
            elapsed = time.monotonic() - t0
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer and old_timer[0] > 0:
                left = old_timer[0] - elapsed
                if left > 0: signal.setitimer(signal.ITIMER_REAL, left, old_timer[1])
                else: signal.setitimer(signal.ITIMER_REAL, 0.0001)
            else:
                signal.setitimer(signal.ITIMER_REAL, 0)
    return _Result(rc, out.getvalue(), err.getvalue())


def _save_call_state():
    return {"stdin": sys.stdin, "stdout": sys.stdout, "stderr": sys.stderr, "argv": sys.argv[:],
            "path": sys.path[:], "excepthook": sys.excepthook, "environ": dict(os.environ),
            "cwd": os.getcwd()}


def _restore_call_state(saved):
    sys.stdin, sys.stdout, sys.stderr, sys.argv = saved["stdin"], saved["stdout"], saved["stderr"], saved["argv"]
    sys.path[:] = saved["path"]
    sys.excepthook = saved["excepthook"]
    os.environ.clear(); os.environ.update(saved["environ"])
    os.chdir(saved["cwd"])


def run_inproc(data, env=None, cwd=None, settings_path=None, lock=None):
    """同进程执行整套护栏，返回 (rc, stdout, stderr)；与 `python3 agent_hook.py` 的结果一致。

    env 是叠加到当前进程环境上的覆盖（值为 None 表示删掉这个变量），cwd 临时切换，settings_path 指定 claude-settings.json。
    会临时切换进程级 sys.stdin/stdout/stderr、os.environ、cwd、sys.argv、sys.path，不自带进程内全局锁、非线程安全：
    单线程调用方（独立钩子入口、agy_acp 单事件循环等）直接调用即可；并发调用方必须由外部传入共享锁（lock=）把
    所有同进程调用串行化，或改用子进程（在同进程调用 run_inproc 时设 YB_HOOK_INPROC=0 不是线程安全替代）。
    执行完无条件恢复上述进程状态与 SIGALRM 定时。
    """
    global _SETTINGS_OVERRIDE
    with (lock if lock is not None else contextlib.nullcontext()):
        saved = _save_call_state()
        out, err = io.StringIO(), io.StringIO()
        rc = 2
        old_handler = old_timer = None
        timer_set = False
        try:
            if env is not None:
                for k, v in env.items():
                    if v is None: os.environ.pop(str(k), None)
                    else: os.environ[str(k)] = str(v)
            if cwd is not None: os.chdir(str(cwd))
            sys.stdin = io.StringIO(json.dumps(data))
            sys.stdout, sys.stderr = out, err
            _SETTINGS_OVERRIDE = str(settings_path) if settings_path is not None else None
            limit = int(os.environ.get("YB_HOOK_LIMIT") or 40)
            if threading.current_thread() is threading.main_thread():
                old_handler = signal.getsignal(signal.SIGALRM); old_timer = signal.getitimer(signal.ITIMER_REAL)
                if limit > 0:
                    signal.signal(signal.SIGALRM, _late); signal.setitimer(signal.ITIMER_REAL, limit); timer_set = True
            try:
                rc = main()
            finally:
                if timer_set:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    signal.signal(signal.SIGALRM, old_handler)
                    if old_timer and old_timer[0] > 0: signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except BaseException as e:
            try:
                detail = str(e)
                error = type(e).__name__ + (": " + detail if detail else "")
            except BaseException: error = "unknown"
            err.write(T('护栏没跑成（{0}），按拦下处理。', error)); rc = 2
        finally:
            _SETTINGS_OVERRIDE = None
            _restore_call_state(saved)
        return (rc, out.getvalue(), err.getvalue())


def main():
    data = json.load(sys.stdin)
    ev = data["hook_event_name"]
    pre, base = ev == "PreToolUse", "PreToolUse" if ev == "PreToolUse" else "PostToolUse"
    _write_log(data)
    here = os.path.dirname(os.path.abspath(__file__))
    settings_file = _settings_path(here)
    with open(settings_file) as f:
        groups = json.load(f)["hooks"].get(base) or []
    if pre and not groups: raise RuntimeError(T('没有护栏配置'))
    roots = [os.path.dirname(os.path.abspath(settings_file))]
    if os.environ.get("FCB_CONFIG"):
        cr = os.path.dirname(os.path.abspath(os.environ["FCB_CONFIG"]))
        if cr not in roots: roots.append(cr)
    updated, notes, service = None, [], False
    for g in groups:
        m = g.get("matcher") or "*"
        if m != "*" and not re.fullmatch(m, data["tool_name"]): continue
        for h in g.get("hooks") or []:
            inp = json.dumps(dict(data, hook_event_name=base))
            r = None
            if os.environ.get("YB_HOOK_INPROC") != "0":
                target = _inproc_script(h.get("command") or "", roots)
                if target is not _NO_TARGET:
                    r = _run_guard(target[0], target[1], target[2], target[3], target[4], inp)
            if r is None:
                r = subprocess.run(h["command"], shell=True, input=inp, capture_output=True, text=True, timeout=20)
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
