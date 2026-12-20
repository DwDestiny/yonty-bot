"""按用途路由、缺省智能体选择、有效运行时与后台自测收尾（门面 app/agents.py 的部件）。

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

__all__ = ('zero_launch', '_JsonObjects', '_fenced', '_own_pgid', '_kill_group', '_kids_of', '_tasks_conf', '_raw_config_default', 'config_default_agent', 'agents_order', 'agents_config_problems', 'owner_default_agent', 'set_owner_default', '_default_skip', 'default_for', 'default_line', 'command_payload', 'probe_background', '_read_json', 'paused', 'get', 'pin_path', 'task_pin', 'stats', 'report', '_explicit_agent_model', 'pick', 'summary')
__const__ = ('ZERO_WRAP', 'ZERO_MAX_OBJECT', '_FENCE', 'DEFAULT_ORDER', 'PURPOSES', 'FRONT', 'RISKY')

ZERO_WRAP = 2.0   # 判出、超时以后最多再等这么多秒就返回：杀完整组就走，不等管道 EOF（逃出去的后代可能一直攥着管道）

ZERO_MAX_OBJECT = 8 * 1024 * 1024   # 零工具单轮里一个事件的最大字节数：超过还没闭合按读不懂停下

_FENCE = r"""
import ctypes, os, signal, sys, time
libc = ctypes.CDLL(None, use_errno=True)
libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
if libc.prctl(36, 1, 0, 0, 0) != 0:   # PR_SET_CHILD_SUBREAPER: without it the tested program is not started
    sys.stderr.write("child subreaper unavailable: %s\n" % os.strerror(ctypes.get_errno())); sys.exit(126)
libc.prctl(1, signal.SIGKILL, 0, 0, 0)   # PR_SET_PDEATHSIG: the supervisor leaves with the thread that started it
report, cmd = int(sys.argv[1]), sys.argv[2:]
pid = os.fork()
if pid == 0:
    os.setsid()   # own session and process group: the guard kills this group without touching the supervisor or itself
    try: os.execvp(cmd[0], cmd)
    except OSError: os._exit(127)
try:
    os.write(report, str(pid).encode("ascii"))
finally: os.close(report)
_, status = os.waitpid(pid, 0)   # clean up only after the tested program is gone (finished or killed)
def kids():
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == pid: continue
        try: ppid = int(open("/proc/%s/stat" % d, "rb").read().rpartition(b")")[2].split()[1])
        except (OSError, ValueError, IndexError): continue
        if ppid == os.getpid(): out.append(int(d))
    return out
def reap():
    while True:   # collect zombies; leave when there is nothing left to collect
        try:
            if not os.waitpid(-1, os.WNOHANG)[0]: return
        except ChildProcessError: return
quiet, end = 0, time.time() + 1.5
while quiet < 2 and time.time() < end:   # kill until two passes in a row find nobody: setsid runaways and SIGTERM-ignorers die here
    ks = kids()
    for k in ks:
        try: os.kill(k, signal.SIGKILL)
        except OSError: pass
    reap()
    quiet = 0 if ks else quiet + 1
    if ks: time.sleep(0.02)
os._exit(os.waitstatus_to_exitcode(status) & 255)
"""

def _fenced(cmd, report_fd):
    """零工具单轮的起法：Linux 上经看护进程起（看护再起被测程序，标准输入输出原样接过来），返回 (命令, 要留给看护的文件描述符)；
    别的系统没有 /proc 和 prctl，原样返回，只靠进程组。"""
    if not (sys.platform.startswith("linux") and os.path.isdir("/proc")): return list(cmd), ()
    return [sys.executable, "-c", ag._FENCE, str(report_fd), *cmd], (report_fd,)

def _own_pgid():
    """我们自己所在的进程组号；问不到给 -1（和任何进程组都不等）。"""
    try: return os.getpgid(0)
    except OSError: return -1

def _kill_group(pgid):
    """杀一个进程组（SIGKILL；零工具单轮停的是不可信程序，不给 SIGTERM 处理器跑的机会）。要杀的组就是我们自己所在的组时不杀、返回 False：
    宁可这一轮按失败交回，也绝不杀到护栏自己。组已经不在是收尾的正常抢尾；别的错误交给调用方写进失败原因。"""
    if not pgid or pgid == ag._own_pgid(): return False
    try: os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError: pass
    return True

def _kids_of(pid):
    """/proc 里父进程是 pid 的进程号。/proc 整个读不到不是“没有孩子”：交给调用方写进失败原因。"""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit(): continue
        try: ppid = int(open("/proc/%s/stat" % d, "rb").read().rpartition(b")")[2].split()[1])
        except (OSError, ValueError, IndexError): continue
        if ppid == pid: out.append(int(d))
    return out

class _JsonObjects:
    """把别家智能体的标准输出切成一个个 JSON 对象：只认空白隔开的 {} 对象，按括号和引号配对找边界，对象一闭合就交出去，不等换行。
    别的都算读不懂（reason 非空）：对象之间出现了别的字符、闭合了但不是合法 JSON、一个对象超过上限还没完、输出到一半就断了。"""

    def __init__(self, cap=ZERO_MAX_OBJECT):
        self.cap, self.buf, self.pos, self.start, self.depth, self.in_str, self.esc, self.reason = cap, "", 0, 0, 0, False, False, ""

    def _closed(self):
        """从 pos 往后扫，扫到当前对象闭合返回 True，buf 用完返回 False（状态留着，下一段接着扫）。"""
        n = len(self.buf)
        while self.pos < n:
            c = self.buf[self.pos]
            if self.in_str:
                if self.esc: self.esc = False
                elif c == "\\": self.esc = True
                elif c == '"': self.in_str = False
            elif c == '"': self.in_str = True
            elif c in "{[": self.depth += 1
            elif c in "}]":
                self.depth -= 1
                if self.depth == 0: return True
            self.pos += 1
        return False

    def push(self, text):
        """喂一段新文本。返回 (这一段里切出来的对象, 读不懂的原因)；原因非空以后不再切。"""
        self.buf += text
        objs = []
        while not self.reason:
            if self.depth == 0:
                n = len(self.buf)
                while self.pos < n and self.buf[self.pos] in " \t\r\n": self.pos += 1
                if self.pos >= n: self.buf, self.pos = "", 0; break   # 到现在只有空白
                if self.buf[self.pos] != "{":
                    self.reason = ag.tr("agents.zero_bad_head", head=ag.safe_display(self.buf[self.pos:], 48)); break
                self.start, self.depth, self.pos = self.pos, 1, self.pos + 1
            if not self._closed():   # 这个对象还没完：留着，等下一段
                if len(self.buf) - self.start > self.cap: self.reason = ag.tr("agents.zero_too_long", cap=self.cap)
                break
            try: o = json.loads(self.buf[self.start:self.pos + 1])
            except ValueError: self.reason = ag.tr("agents.zero_bad_json")
            else:
                objs.append(o)
                self.buf, self.pos, self.depth = self.buf[self.pos + 1:], 0, 0
        return objs, self.reason

    def finish(self):
        """输出结束了：还剩半个对象就是读不懂。"""
        if not self.reason and self.depth: self.reason = ag.tr("agents.zero_truncated", tail=ag.safe_display(self.buf[self.start:], 48))
        return self.reason

def zero_launch(cmd, stdin, env, feed, cwd, limit, agent=""):
    """零工具单轮的起进程和读流，服务进程（复盘、旁听）和任务进程（验收判断）共用这一份。
    围栏：被测程序用 start_new_session 起（Linux 上经看护进程，见 _FENCE），自成进程组；它起的子进程跟着死，setsid 出去的成了孤儿归看护进程，逐个杀掉。
    边读边判：标准输出切成一个个 JSON 对象，对象一闭合就交给适配器判，不等换行；适配器一判出不对（模型不对、有一步工具没经过护栏、
    请求超限），或者输出读不懂（不是 JSON、超长没完、半截就断），就在读到的地方动手停它。不等管道 EOF：判出、超时以后最多再等 ZERO_WRAP 秒就返回。
    杀进程组之前先核对那不是我们自己所在的组（_kill_group）：是自己的组就不杀它，只按进程号结束被测程序和看护，这一轮按失败交回。
    读流自己管原始管道（os.read / os.close），每个读端只归一个线程关。输出只在内存里留最后一截。
    返回 (最后一个结果, 文本, 退出码, 输出尾巴)；起不来抛 OSError，判出不对、读不懂、超时抛 RuntimeError。"""
    in_r, in_w = os.pipe(); out_r, out_w = os.pipe(); err_r, err_w = os.pipe(); rep_r, rep_w = os.pipe()
    argv, keep = ag._fenced(cmd, rep_w)
    try:
        p = ag._spawn_group(argv, cwd=cwd, env=env, stdin=in_r, stdout=out_w, stderr=err_w, pass_fds=keep)
    except BaseException:
        for fd in (in_r, in_w, out_r, out_w, err_r, err_w, rep_r, rep_w):
            try: os.close(fd)
            except OSError: pass
        raise
    for fd in (in_r, out_w, err_w, rep_w): os.close(fd)   # 这几端是交给看护和被测程序的
    for fd in (in_w, out_r, err_r): os.set_blocking(fd, False)   # 读、写都先 select 再做：线程最多等一个轮询间隔就看得到 stop
    tail, err, last, why, target = bytearray(), bytearray(), [], [], [0]
    stop = threading.Event()
    def kill_pid(pid):
        """按进程号结束一个进程（我们自己除外）：组杀不到它时用。进程已经退出是收尾的正常抢尾；别的错误交给 kill() 写进失败原因。"""
        if pid and pid != os.getpid():
            try: os.kill(pid, signal.SIGKILL)
            except ProcessLookupError: pass
    def kill():
        """杀被测程序那一组（它自己 setsid 过的组；组号没报上来就先找看护的孩子），再按进程号补一刀（它自己又换过组时组杀不到它）。
        看护进程留着：被测程序一死，它那些成了孤儿的后代（setsid 出去的也是）归看护，由看护逐个杀掉，所以这里不动看护。
        要杀的组就是我们自己所在的组时不杀它，记成失败：绝不杀到护栏自己那一组。杀不动也不是清干净了：同样记成失败。"""
        try:
            pg = target[0]
            if not pg:   # 组号没报上来：看护的孩子就是被测程序
                for kid in ag._kids_of(p.pid):
                    if not ag._kill_group(kid): why.insert(0, ag.tr("agents.zero_own_group", pgid=kid))   # 记在最前面：这一轮没跑成的原因就是它
                    kill_pid(kid)
                return
            if not ag._kill_group(pg): why.insert(0, ag.tr("agents.zero_own_group", pgid=pg))
            kill_pid(pg)
        except OSError as e:
            why.insert(0, ag.tr("agents.zero_kill_failed", error=e))
    def pipe_failed(stream, error):
        """管道读写自己出错：不是 EOF，也不是对端正常离场；这一轮按没跑成交回。"""
        if stop.is_set(): return
        why.append(ag.tr("agents.zero_pipe_error", agent=agent, stream=stream, error=error))
        kill(); stop.set()
    def feed_in():
        """提示交给被测程序就关写端（读到 EOF 才开工的程序等着它）。写端只归这个线程关。"""
        data = stdin.encode("utf-8")
        try:
            while data and not stop.is_set():
                if not select.select([], [in_w], [], 0.1)[1]: continue
                try: n = os.write(in_w, data[:65536])
                except BlockingIOError: continue
                data = data[n:]
        except BrokenPipeError: pass   # 对面不读就关了管道：它交回什么由读端判，提示写端不卡住这边
        except OSError as e: pipe_failed("stdin", e)
        finally:
            try: os.close(in_w)
            except OSError: pass
    def judge():
        """读线程：读到就切、切出来就判，判出不对就在这里动手，不交回调用线程；输出读不懂也按不对处理。读端只归这个线程关。"""
        dec, objs = codecs.getincrementaldecoder("utf-8")(), ag._JsonObjects()
        def stop_with(reason):
            why.append(reason); kill(); stop.set()
        try:
            while not stop.is_set():
                if not select.select([out_r], [], [], 0.1)[0]: continue
                try: data = os.read(out_r, 65536)
                except BlockingIOError: continue
                if not data:   # 输出完了：解码器里还剩半个字、或者还剩半个对象，都是读不懂
                    try: text = dec.decode(b"", True)
                    except UnicodeDecodeError: return stop_with(ag.tr("agents.zero_unreadable", agent=agent, why=ag.tr("agents.zero_bad_utf8")))
                    bad = objs.push(text)[1] or objs.finish()
                    if bad: return stop_with(ag.tr("agents.zero_unreadable", agent=agent, why=bad))
                    return
                tail.extend(data); del tail[:-1500]
                try: text = dec.decode(data)
                except UnicodeDecodeError: return stop_with(ag.tr("agents.zero_unreadable", agent=agent, why=ag.tr("agents.zero_bad_utf8")))
                xs, bad = objs.push(text)
                if bad: return stop_with(ag.tr("agents.zero_unreadable", agent=agent, why=bad))
                for o in xs:
                    for x in feed.feed(o):
                        if x.get("type") == "result": last[:] = [x]
                    if feed.trouble: why.append(feed.trouble); kill(); stop.set(); return
        except OSError as e: pipe_failed("stdout", e)
        finally:
            try: os.close(out_r)
            except OSError: pass
    def drain():
        """标准错误只留最后一截，写进没跑成的原因。读端只归这个线程关。"""
        try:
            while not stop.is_set():
                if not select.select([err_r], [], [], 0.1)[0]: continue
                try: data = os.read(err_r, 65536)
                except BlockingIOError: continue
                if not data: return
                err.extend(data); del err[:-2000]
        except OSError as e: pipe_failed("stderr", e)
        finally:
            try: os.close(err_r)
            except OSError: pass
    judge_th = threading.Thread(target=judge, daemon=True)
    others = [threading.Thread(target=feed_in, daemon=True), threading.Thread(target=drain, daemon=True)]
    for t in [judge_th] + others: t.start()
    try:
        if rep_w in keep:   # 看护 fork 完就把被测程序的进程号（也是它那一组的组号）报上来；报不上来不能当围栏边界已经确认
            report_bad = False
            try:
                if select.select([rep_r], [], [], 2.0)[0]: target[0] = int(os.read(rep_r, 64) or 0)
            except (OSError, ValueError): report_bad = True
            if report_bad or not target[0]: why.append(ag.tr("agents.zero_report_missing", agent=agent))
        else: target[0] = p.pid   # 没有看护进程的系统：被测程序自己开了新会话，进程号就是组号
        judge_th.join(limit)
        if judge_th.is_alive(): why.append(ag.tr("tasks.zero_timeout", agent=agent, minutes=int(limit // 60)))
    finally:
        try: os.close(rep_r)
        except OSError: pass
        stop.set()
        kill()   # 判出、超时、读不懂、读完了都清一遍：钩子、工具起的子进程不能留下来接着用马上要删的工作区
        try: p.wait(timeout=ag.ZERO_WRAP / 2)
        except subprocess.TimeoutExpired: p.kill()   # 看护没在时限里收完场：不再等它，也不去等管道 EOF
        for t in [judge_th] + others: t.join(ag.ZERO_WRAP / 6)
    if why: raise RuntimeError(why[0])
    rc = p.poll()
    return (last[0] if last else None), "", (rc if rc is not None else -1), tail.decode("utf-8", "replace") + err.decode("utf-8", "replace")[-300:]

DEFAULT_ORDER = ("claude", "agy", "devin", "pi", "zcode")

PURPOSES = ("ctrl_chat", "member_chat", "task_run", "accept", "ambient", "compact", "retro", "decide", "cloud_launch", "terminal_handoff")

def _tasks_conf(src):
    """完整 tasks 配置。纯函数测试也常只传 tasks.agents 那张表，这时没有缺省配置。"""
    if isinstance(src, dict):
        t = src.get("tasks")
        if isinstance(t, dict): return t
        return src if any(k in src for k in ("agents", "default_agent", "agents_order", "root")) else {}
    return getattr(src, "T", {}) or {}

def _raw_config_default(src):
    return str(ag._tasks_conf(src).get("default_agent") or "").strip()

def config_default_agent(src):
    raw = ag._raw_config_default(src)
    return ag._canon_name(raw) if raw else ""

def agents_order(src):
    """tasks.agents_order 归一成正式名字；不认识的忽略，漏掉的按缺省顺序接在后面。"""
    raw = ag._tasks_conf(src).get("agents_order")
    out = []
    if isinstance(raw, (list, tuple)):
        for x in raw:
            n = ag._canon_name(x) if isinstance(x, str) else ""
            if n and n not in out: out.append(n)
    for n in ag.DEFAULT_ORDER:
        if n not in out: out.append(n)
    return out

def agents_config_problems(src):
    """tasks.default_agent / tasks.agents_order 的形状和名字错误；解析时忽略，/status 里给人看。"""
    out, t = [], ag._tasks_conf(src)
    raw_default = ag._raw_config_default(src)
    if raw_default and not ag._canon_name(raw_default):
        out.append(ag.tr("agents.bad_default_agent", name=raw_default))
    if "agents_order" in t and not isinstance(t.get("agents_order"), (list, tuple)):
        out.append(ag.tr("agents.bad_agents_order_type"))
    elif isinstance(t.get("agents_order"), (list, tuple)):
        bad = [str(x) for x in t.get("agents_order") if not isinstance(x, str) or not ag._canon_name(x)]
        if bad: out.append(ag.tr("agents.bad_agents_order_names", names=T('、').join(bad)))
    return out

def owner_default_agent():
    with ag._CAT_LOCK:
        raw = ag._cat_load().get("default_agent")
    return ag._canon_name(raw) if isinstance(raw, str) else ""

def set_owner_default(src, name):
    """/agents use：主人本人定缺省智能体。存 state/agents-models.json，不改 config.json。"""
    raw = str(name or "").strip()
    if ag._raw_config_default(src): return False, ag.tr("agents.use_config_locked")
    if raw.lower() == "auto":
        with ag._CAT_LOCK:
            d = ag._cat_load(); d.pop("default_agent", None); ag._cat_save(d)
        return True, ag.tr("agents.use_cleared")
    canon = ag._canon_name(raw)
    if not canon: return False, ag.tr("agents.unknown", name=raw)
    info = ag.profile(src, canon, probe=False, bootstrap=False)
    if not info.get("usable"): return False, ag.refusal(info, ag.tr("agents.use_not_saved"))
    with ag._CAT_LOCK:
        d = ag._cat_load(); d["default_agent"] = canon; ag._cat_save(d)
    return True, ag.tr("agents.use_saved", label=info.get("label") or canon, name=canon)

def _default_skip(src, info, repo, need):
    """候选不满足要求的第一原因：可用性沿用 list 的同一判断，再看能力。不看仓库（权限跟成员走），repo 参数留着兼容调用方。"""
    name, label = info.get("name") or "", info.get("label") or info.get("name") or ""
    if not info.get("usable"):
        return {"name": name, "status": info.get("status") or "unusable", "why": info.get("why") or ""}
    missing = ag.missing_caps(info.get("cls"), need, info.get("conf"))
    if missing:
        return {"name": name, "status": "no_capability", "why": ag.tr("agents.no_capability", label=label, capability=", ".join(missing))}
    return None

def default_for(src, purpose="task_run", repo=None, skip=()):
    """按 配置 → 主人定的 → agents_order 找缺省智能体。纯查询：只读配置、状态和清单缓存，不起程序、不写文件。skip 是交接时已试过的，直接越过。"""
    purpose = str(purpose or "task_run").strip() or "task_run"
    if purpose not in ag.PURPOSES:
        return {"ok": False, "purpose": purpose, "error": ag.tr("agents.unknown_purpose", purpose=purpose), "skipped": []}
    need = ag.PURPOSE_CAPS.get(purpose)
    infos = ag._choice_profiles(src)
    cfg, owner = ag.config_default_agent(src), ag.owner_default_agent()
    planned = ([("config", cfg)] if cfg else []) + ([("owner", owner)] if owner else []) + [("order", n) for n in ag.agents_order(src)]
    candidates, seen = [], set()
    for source, name in planned:
        if name and name not in seen:
            seen.add(name); candidates.append((source, name))
    skipped, preferred_bad = [], ""
    skipnames = {ag._canon_name(x) for x in skip if isinstance(x, str) and ag._canon_name(x)}
    top_preferred = cfg or owner or ""
    for source, name in candidates:
        if name in skipnames: continue
        info = infos.get(name) or ag.profile(src, name, probe=False, bootstrap=False)
        bad = ag._default_skip(src, info, repo, need)
        if bad:
            skipped.append(bad)
            if source in ("config", "owner") and not preferred_bad:
                preferred_bad = ag.tr("agents.default_preferred_bad_" + source, source=ag.tr("agents.source_" + source), name=name,
                                   why=ag.with_how(bad["why"] or bad["status"], name, bad.get("status")))
            continue
        degraded = bool(top_preferred and top_preferred != name)
        why = preferred_bad if degraded else ""
        return {"ok": True, "purpose": purpose, "agent": name, "model": info.get("model") or "", "effort": info.get("effort") or "",
                "source": source, "degraded": bool(degraded), "why": why, "skipped": skipped}
    reasons = T('；').join(ag._tried_reason(x) for x in skipped)   # 回执里的 skipped 还是原来的 why；这句给人看的 error 接上怎么办
    return {"ok": False, "purpose": purpose, "error": ag.tr("agents.default_none", purpose=purpose, reasons=reasons), "skipped": skipped}

def default_line(src, repo=None, lang="zh"):
    """/agents 总览开头的缺省说明唯一拼装处：当前缺省是谁、来自哪里；自动选的同屏给固定、恢复自动和改顺序的办法，降级时写清原定的谁、为什么、这次用了谁。"""
    def display(name):
        label = getattr(ag.AGENTS.get(name), "label", name)
        if not name or label == name: return label or name
        return f"{label}（{name}）" if lang == "zh" else f"{label} ({name})"

    d = ag.default_for(src, "task_run", repo)
    if not d.get("ok"): return ag.tr("agents.default_line_none", lang)
    label = getattr(ag.AGENTS.get(d["agent"]), "label", d["agent"])
    first = ag.tr("agents.default_line", lang, label=label, name=d["agent"], source=ag.tr("agents.source_" + d["source"], lang))
    lines = [first, ag.tr("agents.default_explain_" + d["source"], lang, name=d["agent"])]
    if d.get("degraded") and d.get("skipped"):
        skipped = d["skipped"][0]
        preferred = display(skipped.get("name") or "")
        def degraded_text(key):
            return ag.tr(key, lang, preferred=preferred, why=skipped.get("why") or skipped.get("status") or "", label=label, name=d["agent"])
        if skipped.get("name") == ag.config_default_agent(src):
            lines = [degraded_text("agents.default_degraded_config"), ag.tr("agents.default_explain_config_degraded", lang)]
        else:
            lines.append(degraded_text("agents.default_degraded"))
    return "\n".join(lines)

def command_payload(src, req):
    """操作表 agents 命令的纯数据回执；ops.payload_receipt 按接口约定包成一行 JSON。"""
    do = str((req or {}).get("do") or "")
    repo = str((req or {}).get("repo") or "").strip()
    if do == "list": return {"ok": True, "agents": ag.available(src, repo or None)}
    if do == "default": return ag.default_for(src, (req or {}).get("purpose") or "task_run", repo or None)
    if do != "choose": return {"ok": False, "error": ag.tr("agents.choice_bad_do")}
    try:
        models = ag.assignment_map((req or {}).get("model") or "", "model")
        efforts = ag.assignment_map((req or {}).get("effort") or "", "effort")
    except ValueError as e:
        return {"ok": False, "error": str(e), "tried": []}
    return ag.resolve_choice(src, (req or {}).get("prefer") or "", (req or {}).get("fallback") or (), repo or None, models, efforts)

def probe_background(src):
    """服务启动后的后台清单探测：只补过期或没有的缓存，成员和任务路径不触发。"""
    def go():
        for n, cls in ag.AGENTS.items():
            if getattr(cls, "discover", False):
                try: ag.profile(src, n, probe=True, probe_configured=True, wait_probe=False)
                except Exception: pass
    return ag.bg_start("yb-bg-agent-catalog-startup", go)

def _read_json(path):
    """整读一份 JSON；读不到、读坏了照常抛出去，怎么兜由调用方定（给 _file_json 当读取函数：抛了就不缓存，下一回重试）。"""
    with open(path, encoding="utf-8") as f: return json.load(f)

def paused(tk, name):
    """这家 Agent 现在为什么不派活：更新后自检没过，或正在更新（state/agents-versions.json，agent_updates.py 写）。空串是能用。
    按文件状态缓存（_file_json）：每轮巡检每件活都来问，文件没变不再读、不再解析；agent_updates 换上去的是新文件，下一次就重读。读不到、读坏了不缓存，照旧每回重试。"""
    import time
    try:
        p = os.path.join(getattr(tk, "ROOT", os.path.dirname(os.path.abspath(ag.__file__))), "state", "agents-versions.json")
        a = (ag._file_json(p, lambda: ag._read_json(p)).get("agents") or {}).get(name) or {}
    except (OSError, ValueError): return ""
    if a.get("paused"): return T('暂停派活：') + a["paused"]
    return T('正在更新，先不派活') if a.get("updating") and time.time() - a["updating"] < 2 * 3600 else ""

def get(tk, t):
    """这个任务的适配器。任务开工时记下的程序路径（任务记录的 prog：{"agent", "path"}，tasks_run 开工那一下写的）放进去：这家后面换了版本，在跑的任务后续每一轮还用开工时那一份。
    failed、lost 接着干时同样：prog 还是这家自己的、文件还在就沿用（旧程序还在就用旧的），不在了才记下现在在用的那一版（agents.task_pin、tasks_run._run）。"""
    n = (t or {}).get("agent") or "claude"
    z = ag.AGENTS.get(n, ag.Claude)(ag.profile(tk, n, probe=False).get("conf") or {})
    pin = (t or {}).get("prog")
    if isinstance(pin, dict) and pin.get("agent") == n and isinstance(pin.get("path"), str): z.pinned = pin["path"]
    return z

def pin_path(adapter):
    """开工时记进任务记录的程序路径：这家按 bin()（Pi 按 cli()，Claude Code 也按 bin()：盘上记的在用版，没记过才是 PATH 最前的独立目录版）现在解析出来的那一份。按 cmd 起的家不记（它的程序不走这条查法）。
    解析程序路径出了错就让它抛出去：这里不吞——同一个查法下一步起程序还要用，路径都解析不出的任务本来也开不了工。"""
    if isinstance(adapter.conf.get("cmd"), list) and adapter.conf["cmd"]: return ""
    if callable(getattr(adapter, "bin", None)): return ag._exe(adapter.bin())
    if callable(getattr(adapter, "cli", None)): return ag._exe(adapter.cli(), script_ok=True)
    return ""

def task_pin(t, adapter):
    """任务记录里的 prog 还算不算数：是这家自己的、文件还在。"""
    pin = (t or {}).get("prog")
    return isinstance(pin, dict) and pin.get("agent") == adapter.name and isinstance(pin.get("path"), str) and bool(os.path.exists(pin["path"]))

FRONT = r'前端|界面|页面|样式|布局|交互稿|视觉|frontEnd/|\.(vue|tsx|jsx|css|scss|less|html|svelte)\b|\b(?:frontend|front-end|ui|ux|styling|layout|web\s?design)\b'   # 内部比对词：活的内容中英文都认，不包 T（英文实例翻成英文正则就废了）

RISKY = r'权限|鉴权|登录|支付|付款|账单|订阅|密钥|凭据|加密|数据迁移|并发|生产环境|billing|payment|\bauth|\b(?:permission|login|credential|secret|encrypt|migration|production)\b'   # 内部比对词：同上

def stats(tk, name="zcode"):
    """自动选的成绩：开了几个、结束几个、一次过几个。取消的、没跑成的（拥堵、沙箱、护栏没触发，跟质量无关）不算。"""
    ts = [t for t in tk.all_tasks() if t.get("agent_first") == name and t.get("status") != "cancelled" and t.get("agent_out") != "infra"]
    end = [t for t in ts if t.get("agent_out") or t.get("status") == "failed"]
    return len(ts), len(end), sum(t.get("agent_out") == "pass" for t in end)

def report(tk, name="zcode"):
    n, end, ok = ag.stats(tk, name)
    if not any(t.get("agent_first") == name for t in tk.all_tasks()): return ""
    us = [t["agent_usage"] for t in tk.all_tasks() if t.get("agent_first") == name and t.get("agent_usage")]
    g = lambda k: sum(u.get(k) or 0 for u in us)
    bad = sum(t.get("agent_out") == "infra" for t in tk.all_tasks() if t.get("agent_first") == name)
    return ag.tr("agents.report", getattr(tk, "LANG", "zh"), label=ag.AGENTS[name].label, n=n, end=end, ok=ok, bad=bad,
              input=g('input'), cached=g('cached'), output=g('output'))

def _explicit_agent_model(d):
    """这次点名智能体时显式给的模型：成员档案带出来的是 agent_model，派活块直写的是 agent_model_req。"""
    return str((d or {}).get("agent_model") or (d or {}).get("agent_model_req") or "").strip()

def pick(tk, d, pm, owner, ex):
    """派活时定智能体，返回要并进任务的字段和没选上的原因。主人派的、本机跑、有验证命令、没配独立验收的开发活才考虑；
    没点名智能体时，前端、高风险、Jev 判风险不低的留给 Claude。"""
    import re
    want = d.get("agent_req") or d.get("agent") or ""
    def no_choice(why):
        """自动选没选上时，没点名的活按缺省链走；点名的照旧把原因交回派活处。"""
        if want: return {}, why
        ch = ag.default_task_choice(tk, d, pm)
        return (ch["fields"], "") if ch.get("fields") else ({}, why)
    if d.get("member") and want in ag.AGENTS and want != "claude":   # 成员的 Agent 是上级定的：不走自动选的条件，只看边界（4.0）
        z = ag.AGENTS[want](ag.profile(tk, want, probe=False, assume_model=ag._explicit_agent_model(d)).get("conf") or {})
        why = ag.unfit(tk, z, d, owner, ex)
        if why: return {}, why
        info = ag.profile(tk, want, probe=False, assume_model=ag._explicit_agent_model(d))
        base_model = info.get("base_model") or info.get("model") or z.conf.get("model") or ""
        if d.get("agent_model_req") and d.get("agent_model_req") != base_model:
            return {}, T('模型由主人定：{0} 当前用 {1}。要换模型，主人发 /agents default。', info.get('label') or want, base_model)
        rmodel = ag.resolve_launch_model(tk, want, d.get("agent_model") or "", d.get("effort") or "", bool(d.get("agent_model_owner")))
        if not rmodel["ok"]: return {}, rmodel["why"]
        return {"agent": want, "agent_first": want, "model": rmodel["model"],
                "effort": rmodel["effort"] or z.conf.get("effort", "high"), "auto_model": False, "agent_back": {"model": pm["model"], "effort": pm["effort"]},
                **({"agent_model_owner": True} if d.get("agent_model_owner") else {})}, ""
    name = want if want in ag.AGENTS and want != "claude" else "zcode"   # 没点名只试 ZCode；点名 agy 就只看 agy，没配就留给 Claude，不会变成 ZCode
    z = ag.AGENTS[name](ag.profile(tk, name, probe=False, assume_model=ag._explicit_agent_model(d)).get("conf") or {})
    if want == "claude" or (want and not ag.profile(tk, want, probe=False).get("configured") and not ag.profile(tk, want, probe=False).get("discovered")) or not z.conf: return no_choice("")
    hard = ag.unfit(tk, z, d, owner, ex) or (T('主人指定了模型') if d.get("forced") else "")
    if hard: return no_choice(hard)
    if not want and (d.get("role") or "") not in tk.AUTO_ROLES: return no_choice(ag.tr("agents.auto_dev_roles_only"))   # 自动选只拿开发的活（系统自己挑活时的保守规矩，不是按智能体划的权限）；点名的只看边界
    if not pm.get("auto_model") or pm.get("model") == "opus": return no_choice(T('要用更强的模型'))
    if d.get("lead") and not want: return no_choice(T('负责人的活留给 Claude'))   # 一个负责人做完整个版本，自动选只拿小活比
    if sum(t.get("agent_out") == "infra" for t in tk.all_tasks() if t.get("agent_first") == name) >= 5: return no_choice(T('没跑成的满 5 个，先查原因'))
    n, end, ok = ag.stats(tk, name); trial, floor = int(z.conf.get("trial", 10)), float(z.conf.get("min_pass", 0.7))
    if end >= trial and ok / end < floor: return no_choice(T('先不自动派给它：{0} 个里一次过 {1} 个，不到 {2}', end, ok, f"{floor:.0%}"))
    if n >= trial and end < trial: return no_choice(T('先接着的几个还没出结果，等一等'))
    if not want:
        where = " ".join([d.get("title", ""), d.get("verify", ""), d.get("brief", ""), *(d.get("files") or [])])
        if re.search(ag.FRONT, where, re.I): return no_choice(T('前端活'))
        if re.search(ag.RISKY, where, re.I) or (pm.get("jev") or {}).get("risk", 0) >= 0.35: return no_choice(T('风险高'))   # 3.17 起不按风险分用 opus 了，这条线接上原来那道
    info = ag.profile(tk, name, probe=False, assume_model=ag._explicit_agent_model(d))
    base_model = info.get("base_model") or info.get("model") or z.conf.get("model") or ""
    if d.get("agent_model_req") and d.get("agent_model_req") != base_model:
        return {}, T('模型由主人定：{0} 当前用 {1}。要换模型，主人发 /agents default。', info.get('label') or name, base_model)
    rmodel = ag.resolve_launch_model(tk, name, d.get("agent_model") or "", d.get("effort") or "", bool(d.get("agent_model_owner")))
    if not rmodel["ok"]: return {}, rmodel["why"]
    return {"agent": name, "agent_first": name, "model": rmodel["model"], "effort": rmodel["effort"] or z.conf.get("effort", "high"),
            "agent_back": {"model": pm["model"], "effort": pm["effort"]},
            **({"agent_auto": True} if not want else {"agent_auto": False}),   # 点名的是定下来的；没点名、自动选挑中的是系统自己选的：这家接不了时 tasks.may_switch_agent 才许换别家
            **({"agent_model_owner": True} if d.get("agent_model_owner") else {})}, ""

def summary(tk, t, box, env):
    """换人前让前一个智能体写交接摘要（它自己的会话，缓存还热）。写不出返回空，由服务按 git 记录补。"""
    adapter = ag.get(tk, t)
    try:
        cmd, stdin = adapter.command(tk, t, T('[交接] 这个任务要换另一个智能体接手。不要再改任何东西，只写一份压缩摘要：做到哪一步、改了哪些文件、定了什么做法和为什么、试过但没成的、还没做的、坑在哪。不超过 1500 字。'), True, "", box)
        r = subprocess.run(cmd, cwd=t["worktree"], env=env, capture_output=True, text=True, timeout=300, input=stdin or "")
        st, got = adapter.stream(tk, t), ""
        for l in r.stdout.splitlines():
            try: rows = st.feed(json.loads(l))
            except ValueError: continue
            got = next((x["result"] for x in rows if x.get("type") == "result"), got)
        try: tk.usage_add(t["id"], getattr(st, "spent", None))   # 写摘要这一次的用量也算进任务的累计
        except Exception: pass
        return "" if st.trouble else got.strip()[:4000]
    except Exception as e:
        tk.decide(T('没写成交接摘要'), task=tk.ref(t), why=type(e).__name__); return ""
