"""主控私聊的常驻进程：主人本人和主控的私聊里，同一个会话一直用同一个智能体进程（Claude 的 --input-format stream-json，或 agy ACP 外壳的 --keepalive）。
来一条消息往标准输入写一条，读到这一轮的 result 就算这一轮结束，进程留着等下一条；闲置 chat_keepalive_min 分钟收掉，下一条按 --resume 冷起。

Input:  bridge.py 加载时放进来的 br；run_claude_once 经 keep_spec 给的“起进程时的样子”；读流是 bridge_turns._read_turn（和一轮一个进程同一份）
Output: keep_spec（这一轮能不能常驻）、keep_turn（交给常驻进程跑一轮）、keep_close / keep_sweep / keep_close_all（收掉）、KeepProc
Pos:    bridge.py 拆出来的一块。只放代码不放状态：池子在 br.KEEPS、开关在 br.CHAT_KEEPALIVE_MIN、禁用到几点在 br.keep_banned，都经 br.X 现取。
        只做主人私聊：Claude 与 agy ACP 的主人私聊都会复用常驻进程（agy 经 run_agent_once 传 keep_spec）；其余智能体和群聊、旁听、同事私聊仍按单轮进程跑。
        能接着用的条件一样都不能少：命令行、环境变量（主人、私聊、会话、渠道这些身份相关的都在里面）、规则文件和设置文件的内容、会话号；
        任何一项不同就关掉旧的、按同一条路冷起。宁可冷起，不带错身份或权限。
        每轮会变的不进进程的环境变量：第几跳（FCB_HOP）和收件格每轮开始登记在 br.grant（服务内存里按 pid），结束撤销；
        两轮之间这个进程和它下面的进程没有身份。一轮跑完它下面还挂着这一轮留下的进程，就关掉它（一轮一个进程时它这时已经退出，那些进程跟着没了身份）。
        身份按登记那一刻算（bridge_marks._grant_of）：每轮登记带上 since（登记那一刻系统启动后的时钟滴答）和 base（init 时自带的进程），
        来访进程到它之间的每一个进程都得是登记之后才启动的、或者在 base 里才认得出。收尾那一眼（_end）之后才生出来的进程领不到下一轮的身份，所以登记之前不查。
        命令行和一轮一个进程的一样带 --max-turns，只多 --input-format stream-json。步数和用量都信 CLI 报的，服务不数（2026-12-11 实测）：--max-turns 它按每条消息算，
        result 里的 usage、num_turns 是这一条消息自己的（一条回话在流里是几个同 id 的 assistant 事件，事件里的用量是半截数）；
        total_cost_usd 是进程里累计的，和 --resume 的累计同一个性质。它报了步数用完（error_max_turns）就关掉它：收尾照旧另起一个进程接着这个会话。
"""
import hashlib, json, os, queue, subprocess, sys, time

br: object   # bridge.py 加载本模块前放进来

__all__ = ["KeepProc", "keep_on", "keep_spec", "keep_turn", "keep_close", "keep_sweep", "keep_close_all"]

KEEP_MAX = 2                      # 全实例最多留几个常驻进程
KEEP_MIN_FREE = 2 * 1024 ** 3     # 机器可用内存低于这个不留（常驻进程自己约 170MB）
KEEP_HELLO = 15                   # 新起的进程写进一条消息后，这么久还一行都不吐：它不认流式输入（读到标准输入末尾才开工的程序）
KEEP_HELLO_ACP = 60               # agy ACP 外壳冷起要先 initialize + session/new + 设模型（网络慢时几秒）：这段等待给宽一点
KEEP_BAN_S = 600                  # 认出一个不认流式输入的程序后，这么久之内不再试常驻
PER_TURN = ("FCB_HOP", "FCB_SESSION_KEY", "FCB_BOX", "FCB_YIELD")   # 每轮会变的：只进这一轮的登记，不进常驻进程的环境变量


def _env_sig(env):
    return tuple(sorted((k, v) for k, v in env.items() if k not in PER_TURN))


def _file_sig(path):
    """规则文件、设置文件的内容指纹。读不了把原因当指纹：和读得了的不一样，会关掉旧的冷起。"""
    try:
        with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
    except OSError as e: return "unreadable: " + str(e)


def _sig(sid, cmd, env, extra=()):
    return _nosess(cmd), sid, _env_sig(env), _file_sig(br.tasks.rules_for(role="主控")), _file_sig(br.SETTINGS), tuple(extra)


def _nosess(cmd):
    """命令行里去掉“开新会话（--session-id X）还是接着会话（--resume X）”这一对，以及 agy 的 --session X：
    会话号另算，同一个会话头一回冷起和之后接着的命令行只差在这一对。"""
    out, i = [], 0
    while i < len(cmd):
        if cmd[i] in ("--session-id", "--resume", "--session") and i + 1 < len(cmd): i += 2
        else: out.append(cmd[i]); i += 1
    return tuple(out)


def _prog_key(cmd):
    """常驻进程的程序/命令头标识：Claude 与 agy ACP 外壳分别记禁用期，一家不认流式输入不波及另一家。"""
    args = [str(x) for x in (cmd or ())]
    if "agy-acp" in args: return "agy-acp"
    return os.path.basename(args[0]) if args else ""


def _banned_map():
    m = getattr(br, "keep_banned_by", None)
    if not isinstance(m, dict):
        m = {}; br.keep_banned_by = m
    return m


def _banned_until(cmd):
    """这个程序禁用到几点。Claude（没登记 map 的旧程序）仍是 br.keep_banned[0]：旧的 list 语义和测试断言照旧。"""
    key = _prog_key(cmd)
    if key in ("", "claude"): return br.keep_banned[0]
    return float(_banned_map().get(key, 0.0))


def _ban_program(cmd, until):
    key = _prog_key(cmd)
    if key in ("", "claude"): br.keep_banned[0] = until
    else: _banned_map()[key] = until


def _under(pid):
    """pid 现在的后代（不看它自己），每个是 (进程号, 启动时间)：光进程号对上不算，复用了这个进程号的是别的进程。
    和 kill_tree 一样读一遍 /proc；读的间隙没了的进程（_stat 给的太短）不在树里就是没有。"""
    kids = {}
    for d in os.listdir("/proc"):
        if not d.isdigit(): continue
        st = br.tasks._stat(d)
        # 僵尸/死亡进程（Z/X）不是活的后台进程：真 agy acp 跑完可能暂留没 wait 的子进程，不能因此关掉常驻进程
        if len(st) > 19 and st[0] not in ("Z", "X"): kids.setdefault(int(st[1]), []).append((int(d), st[19]))
    out, todo = set(), [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in out: out.add(c); todo.append(c[0])
    return out


def _has_proc():
    """这台机器有没有 /proc（Linux 有，macOS 没有）。常驻进程靠 /proc/<pid>/stat 看底下挂着谁、靠 /proc/uptime 量登记的那一刻，没有它上一轮留下的进程就拦不住。"""
    return sys.platform != "darwin" and os.path.isdir("/proc") and os.path.exists("/proc/uptime")


def _boot_ticks():
    """现在离系统启动过了多少个时钟滴答，和 /proc/<pid>/stat 第 22 列（启动时间）同一把尺子：/proc/uptime 的秒数乘 CLK_TCK，只按整数算。
    读不到就抛出去（keep_on 先确认过它在）：量不出“登记之后才启动的”，不能悄悄登记成一个拦不住的。"""
    with open("/proc/uptime") as f: up = f.read().split()[0]
    hz = os.sysconf("SC_CLK_TCK")
    sec, _, frac = up.partition(".")
    return int(sec) * hz + int(frac or 0) * hz // 10 ** len(frac)


def keep_on(cmd=None):
    """这次运行留不留常驻进程：有 /proc（macOS 没有就不留，同一轮一个进程）、开关（chat_keepalive_min，分钟，0 是关）、没在“程序不认流式输入”的禁用期里、机器可用内存不低于 2GB。
    cmd 给了就按那个程序记的禁用期判（agy ACP 与 Claude 各记各的）；不给照旧看 br.keep_banned[0]。"""
    if not _has_proc(): return False
    banned = br.keep_banned[0] if cmd is None else _banned_until(cmd)
    return br.CHAT_KEEPALIVE_MIN > 0 and time.time() >= banned and br.tasks.res.snapshot()["avail"] >= KEEP_MIN_FREE   # snapshot()["avail"] 已经是字节


def keep_spec(key, owner, private, sid, cmd, env, cwd=None, term_first=False, extra_sig=()):
    """这一轮能不能交给常驻进程：只做主人本人和主控的私聊（旁听不算），而且这次运行留常驻进程。
    能就返回“起进程时的样子”（命令行、去掉每轮会变的环境变量、会话号、工作目录、收尾先发 SIGTERM 和额外指纹），不能返回 None。
    旧的四/六参数调用照旧：cwd 默认 br.WORKDIR，term_first 默认 False，extra_sig 默认空。"""
    if not (owner and private) or key.startswith("amb:") or not br.keep_on(cmd): return None
    env = {k: v for k, v in env.items() if k not in PER_TURN}
    return {"key": key, "sid": sid, "cmd": list(cmd), "env": env, "cwd": cwd or br.WORKDIR, "term_first": bool(term_first),
            "extra_sig": tuple(extra_sig), "sig": _sig(sid, cmd, env, extra_sig)}


def keep_turn(spec, prompt, env, box, yield_to, act, on_extra, feed=None):
    """把这一轮交给这个会话的常驻进程：进程在、还合用就接着用；不在、不合用，就关掉旧的、按同一条路冷起。底下挂着上一轮留下的进程不影响接着用：它们领不到这一轮的身份（登记带 since 和 base），这一轮跑完 _end 看到它们还挂着，照旧把常驻进程关掉。
    返回值同 stream_claude。返回 None 是这条消息没被接下（进程在等的时候死了、写不进去、程序不认流式输入、写进去后模型还没说话就断了）：调用方按一轮一个进程重跑，不丢这条消息。"""
    key, gone = spec["key"], None
    with br.lock:
        k = br.KEEPS.get(key)
        if k is not None and (k.busy or not k.alive() or k.sig != spec["sig"]):
            if k.busy: return None
            gone, k = (k, "session, command, environment or rules changed, or the process is gone"), None
            br.KEEPS.pop(key, None)
        if k is None:
            for old_key in sorted((x for x, v in br.KEEPS.items() if not v.busy), key=lambda x: br.KEEPS[x].last):   # 满了：收掉最久没用的
                if len(br.KEEPS) < KEEP_MAX: break
                gone = (br.KEEPS.pop(old_key), "kept-process limit reached")
            if len(br.KEEPS) >= KEEP_MAX:
                k = None
            else: k = br.KEEPS[key] = br.KeepProc(spec)
    if gone: gone[0].close(gone[1])
    if k is None:
        br.log.info("chat keepalive %s: %d kept processes are busy; keeping one process per turn", key, KEEP_MAX)
        return None
    return k.turn(prompt, env, box, yield_to, act, on_extra, feed=feed)


class KeepProc:
    """主控私聊一个会话的进程：起（冷起）、写一轮、读到这一轮的 result、关、判断还能不能接着用。冷起和接着用是同一个对象的两条路。"""

    def __init__(self, spec):
        self.key, self.sid, self.cmd, self.env, self.sig = spec["key"], spec["sid"], spec["cmd"], spec["env"], spec["sig"]
        self.cwd, self.term_first, self.extra_sig = spec.get("cwd") or br.WORKDIR, bool(spec.get("term_first", False)), tuple(spec.get("extra_sig") or ())
        self.p, self.q, self.err = None, queue.Queue(), []
        self.busy, self.proved, self.last = False, False, time.time()
        self.base, self.base_set = set(), False   # init 那一刻它下面挂着哪些进程（MCP 服务器这些）：(进程号, 启动时间)；之后多出来的就是某一轮留下的。每轮登记时带上，它们照旧领得到身份

    def alive(self): return self.p is not None and self.p.poll() is None

    def left(self):
        """它底下不该在的进程：(进程号, 启动时间)。init 时自带的（base）按“进程号加启动时间”认，进程号被后来留下的进程复用了不算自带的。进程没了是空集。"""
        return _under(self.p.pid) - self.base if self.alive() else set()

    def start(self):
        """冷起。程序只认绝对真实路径（agents._exe），自成进程组。返回 None 是起来了，不然是起不来的原因。"""
        br.turn_clock("spawn_at")
        exe = br.tasks.agents._exe(self.cmd[0])
        if not exe:
            br.log.error("chat keepalive %s: %s not found on an absolute PATH entry; keeping one process per turn", self.key, self.cmd[0])
            return "program not found"
        try:
            self.p = br.tasks.agents._spawn_group([exe] + self.cmd[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                  text=True, cwd=self.cwd, env=self.env)
        except OSError as e:
            br.log.error("chat keepalive %s did not start: %s", self.key, e)
            return "the process did not start"
        br.threading.Thread(target=self._read_out, args=(self.p,), daemon=True).start()
        br.threading.Thread(target=self._read_err, args=(self.p,), daemon=True).start()

    def _read_out(self, p):
        try:
            for line in p.stdout: self.q.put(line)
        finally: p.stdout.close()
        self.q.put(None)

    def _read_err(self, p):
        try:
            for line in p.stderr:   # 进程活得久：只留最后 200 行（读流只看末尾 1500 字）
                self.err.append(line)
                if len(self.err) > 200: del self.err[0]
        finally: p.stderr.close()

    def _write(self, prompt):
        """往标准输入写一条用户消息（一行 JSON）。返回 None 是写进去了，不然是没写进去的原因。"""
        try:
            self.p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}, ensure_ascii=False) + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError) as e:
            return f"could not write the message ({e})"

    def _hello(self):
        """还没证明认流式输入的进程：写进一条消息后等它吐出第一行（留在队列里给读流读）。返回 None 是有输出了，不然是原因
        （读到标准输入末尾才开工的程序就一直不吐）。agy ACP 外壳冷起要握手和开会话，等得宽一点。"""
        sec = KEEP_HELLO_ACP if any("agy-acp" in str(x) for x in self.cmd) else KEEP_HELLO
        with self.q.not_empty:
            if not self.q.queue and not self.q.not_empty.wait(sec): return f"no output {sec}s after the message was written"
        if self.q.queue[0] is None: return "the process exited right after the message was written"

    def _drain(self):
        """上一轮之后进程自己吐的行不算这一轮的：先收走。"""
        while not self.q.empty(): self.q.get()

    def turn(self, prompt, env, box, yield_to, act, on_extra, feed=None):
        """跑一轮：接着用或冷起，写一条消息，读流读到这一轮的 result（_read_turn，里面结束撤销登记）。返回值同 stream_claude，None 同 keep_turn。
        feed 是这一轮的流适配器（如 AgyStream）；它报 trouble 就立即关掉这个进程，不复用异常进程。
        CLI 报了步数用完（error_max_turns）就关掉这个进程：收尾由调用方另起一个进程接着跑，这个会话不能两个进程同时写。"""
        with br.lock:
            if self.busy: return None
            self.busy = True
        spoke, pid, reused = [False], None, self.alive()   # spoke：这一轮主代理说没说过话（_read_turn 记）
        try:
            why = None if reused else self.start()
            if why or not self.alive():
                br.log.info("chat keepalive %s: %s; keeping one process per turn", self.key, why)
                if self.p is not None and not self.alive():
                    self._shut(self.p)
                self._drop()
                return None
            pid = self.p.pid
            br.grant(pid, {"key": self.key, "hop": int(env.get("FCB_HOP") or 0), "box": box, "since": _boot_ticks(), "base": set(self.base)})   # 每轮开始登记：这一轮的会话、第几跳、收件格；登记之后才启动的、init 时自带的进程才领得到
            self._drain()
            why = self._write(prompt)
            if why is None and not self.proved: why = self._hello()
            if why is None and reused: br.turn_clock("keep_reuse")
            if why is not None:   # 这条消息没被接下：模型没说过话，重跑不会重复办事
                br.log.info("chat keepalive %s: %s; keeping one process per turn", self.key, why)
                if not self.proved and self.alive():
                    _ban_program(self.cmd, time.time() + KEEP_BAN_S)
                    self.kill()   # 硬杀，不关标准输入让它自己退：读到末尾才开工的程序会接着把这条消息办了，和重跑重复
                return None
            self.proved = True
            if act: act["p"], act["term_first"] = self.p, self.term_first
            if act and act.get("cancel"): br.cancel_turn(act)
            try:
                out = br._read_turn(self.p, self.q, self.err, self.cmd, box, yield_to, act, self.term_first, on_extra, feed, spoke, on_init=self.on_init)
            except br.AgentTrouble:
                self.close("the stream reported trouble")
                raise
            if feed is not None and getattr(feed, "trouble", ""):
                self.close("the stream reported trouble")
            if out[0] is not None and out[0].get("subtype") == "error_max_turns":
                self.close("it used up its turns for this message; the handoff runs on a process of its own")
            if out[0] is not None and out[0].get("session_id") and not out[0].get("is_error") and out[0].get("session_id") != self.sid:
                self.sid = out[0]["session_id"]   # agy 首次冷起不带 --session，结果里回新会话号：同步 sid/sig，下一轮同一进程命中复用
                self.sig = _sig(self.sid, self.cmd, self.env, self.extra_sig)
            if out[0] is None and not spoke[0]:   # 没说到 result 就断了、模型也没说过话：这条按一轮一个进程重跑，不会重复办事
                br.log.info("chat keepalive %s: the process ended before the model said anything; keeping one process per turn", self.key)
                return None
            return out
        finally:
            self._end(pid, act)

    def _end(self, pid, act):
        """一轮收尾：撤销登记、记下用完的时刻；进程没了销掉它；这一轮留下了进程还挂在它下面，就关掉它。"""
        if pid is not None: br.ungrant(pid)
        if act: act["p"] = None
        self.last = time.time()
        left = self.left()
        with br.lock: self.busy = False
        if left:
            br.log.info("chat keepalive %s: %d process(es) this turn left are still under it; closing it", self.key, len(left))
            self.close("processes from this turn are still under it")
        elif pid is not None and not self.alive():
            if self.p is not None: self._shut(self.p)
            self._drop()

    def _shut(self, p):
        """进程已经没了：关掉它标准输入的写端，不留打开的文件。"""
        if p.stdin is not None and not p.stdin.closed:
            try: p.stdin.close()
            except OSError as e: br.log.debug("chat keepalive %s: stdin already closed: %s", self.key, e)

    def on_init(self):
        """只在第一次 init 记下它下面挂着的进程（MCP 服务器这些）；之后多出来的就是某一轮留下的。CLI 每条消息前都来一次 init，后面的不重记：
        重记会把上一轮留下的进程当成自带的。"""
        if not self.base_set and self.p is not None: self.base, self.base_set = _under(self.p.pid), True

    def kill(self, why=None):
        """连后代一起杀掉这个进程（这条消息没被接下、要按一轮一个进程重跑的时候）。"""
        p, self.p = self.p, None
        self._drop()
        if p is not None and p.poll() is None:
            if why: br.log.info("chat keepalive %s killed with everything under it: %s", self.key, why)
            br.kill_tree(p.pid); p.wait()
        if p is not None: self._shut(p)

    def close(self, why):
        """关掉这个进程：先关标准输入让它自己退（流式输入读到末尾就结束），2 秒不退连后代一起杀。关过的再关是空操作。"""
        p, self.p = self.p, None
        self._drop()
        if p is None: return
        if p.poll() is not None: self._shut(p); return   # 已经没了（等的时候被杀）：只关标准输入的写端
        br.log.info("chat keepalive %s closed: %s", self.key, why)
        try: p.stdin.close()
        except OSError as e: br.log.debug("chat keepalive %s: stdin already closed: %s", self.key, e)
        try: p.wait(timeout=2)
        except subprocess.TimeoutExpired: br.kill_tree(p.pid); p.wait()

    def _drop(self):
        with br.lock:
            if br.KEEPS.get(self.key) is self: br.KEEPS.pop(self.key, None)


def keep_close(key, why="another process is about to resume this session"):
    """收掉这个会话的常驻进程：别的进程要 --resume 这个会话之前（压缩、轮数用完的收尾）叫。正在跑一轮的不动：那一轮结束时自己收。"""
    with br.lock:
        k = br.KEEPS.get(key)
        if k is None or k.busy: return
        br.KEEPS.pop(key, None)
    k.close(why)


def keep_sweep(now=None):
    """巡检一拍：进程没了的销掉；闲置到点、会话换新了（/new、换模型、闲置轮换、出错丢了会话）、内存不足、开关关了、服务在停，都收掉。"""
    now = time.time() if now is None else now
    with br.lock: rows, sessions = list(br.KEEPS.items()), dict(br.sessions)
    if not rows: return   # 一个常驻进程都没有：不读内存快照
    tight = br.CHAT_KEEPALIVE_MIN <= 0 or br.tasks.res.snapshot()["avail"] < KEEP_MIN_FREE
    for key, k in rows:
        s = sessions.get(key) or {}
        why = ("service is stopping" if br.STOPPING.is_set() else "keepalive switched off or memory low" if tight else "idle limit reached" if now - k.last >= br.CHAT_KEEPALIVE_MIN * 60
               else "the session was renewed" if not (s.get("started") and s.get("id") == k.sid) else "")
        if why or not k.alive(): br.keep_close(key, why or "the process is gone")


def keep_close_all(why="service is stopping"):
    """服务停、重启、升级前：常驻进程全收掉，不留孤儿。"""
    with br.lock: keys = list(br.KEEPS)
    for key in keys: br.keep_close(key, why)
