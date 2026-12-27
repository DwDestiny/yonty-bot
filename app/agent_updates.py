"""底层 Agent 程序（Claude Code、agy、Devin、Pi、ZCode）的更新检测和更新闭环（5.0 S8；5.3 起自动换）。

Input:  服务线程每分钟调 tick()；/agents 及其子命令（check、update、resume、drill、skip、issue，后五个里只有 check 以外都只有主人）；
        app/deps.json 里带 agent 的项（怎么查版本、怎么更新、独立目录装法 isolated、探针 probe）；config.json 的 tasks.agents、updates.enabled、updates.issue_repo
Output: state/agents-versions.json（每家的已装版本、最新版本、提醒过哪一版、试过哪一版、跳过哪一版、在用的独立目录版 live、已装好待切换的那一版 ready、暂停原因、更新历史）、
        state/agent-update-issues/家-版本.md（议题草稿）、~/.local/share/yonty-bot/<家>/<版本>/（各家的新版；Claude Code 的同名目录归 updates.py 管）、给主人的提醒、/status 和 /agents 的文字
Pos:    只由服务进程用，会话和任务触发不了。检测不装东西：只跑 --version、--help 和官方发布源的只读地址。删目录只经 fsio 的安全入口：版本目录走 rmdir_under（严格在这一家的版本根目录、
        临时目录之下才删，路径里有 .git、是家目录、仓库根、工作树根的都拒绝）；探针工作区里服务自己 git init 过、是仓库根，建的时候写归属标记、用完走 rmdir_owned（只删带着标记的）
        写了 isolated 的家走 roll（约定 3–7）：新版装进独立目录 → 对新版跑适配自测（probe_steps，按 probe 里写的顺序）→ 全过才换 → 换完复读版本号，不对就换回；
        没过不换、不暂停派活。没写的家照旧原地更新（update）：更新后自检、不过就暂停派活。议题只有主人在私聊回 send 才提交（issue_send）。
        在用的独立目录版（live）记在本文件里，智能体登记表每次读盘取（任务 runner 是另一个进程；Claude Code 也是这一份，updates.use_claude 经 claude_live 写）；
        清理旧版目录时跳过还没结束的任务钉住的那一版（pinned_dirs，Claude Code 经 updates.use_claude 同一规矩）；
        版本目录是同一个系统用户下的实例共用的一份：共用着的实例不止一个（共享目录 .instances/ 下登记的）就一个都不删，告诉主人一次（shared_hold、shared_note）。
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import copy, hashlib, importlib.util, json, logging, os, platform, re, secrets, shlex, shutil, signal, subprocess, sys, tempfile, threading, time, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
F = os.path.join(ROOT, "state", "agents-versions.json")
MAN = os.path.join(ROOT, "deps.json")
log = logging.getLogger("bridge")
lock = threading.RLock()
updates = None      # bridge 加载后放进来：Claude Code 的版本和装法走 updates.py
adapters = None     # bridge 加载后放进来：智能体登记表在 tasks.agents，发现、清单、可用性只认那一处
service_running = None   # bridge 加载后放进来：服务自己查在跑任务的那个函数（bridge_watch.agents_running）；换版本前没拿到 running 就用它
service_pins = None     # bridge 加载后放进来：服务查“还没结束的任务开工时记下的程序路径”的那个函数（bridge_watch.agents_pins）；清理旧版目录时用（pinned_dirs）


def _fsio():
    """同目录 fsio.py。状态写入口按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(ROOT, "fsio.py"))
    key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(ROOT, "fsio.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(ROOT, "fsio.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


fsio = _fsio()      # state/agents-versions.json 只经它写：随机临时名、O_EXCL、再换上去


def _tzmod():
    """同目录 tz.py。时区模块按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(ROOT, "tz.py"))
    key = "yb_tz_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(ROOT, "tz.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(ROOT, "tz.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


tzone = _tzmod()


def _scrub():
    sp = importlib.util.spec_from_file_location("fcb_scrub_agent_updates", os.path.join(ROOT, "scrub.py"))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


scrubber = _scrub()   # 议题草稿脱敏的兜底：统一用 app/scrub.py 这一份


def inst_cfg():
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f: return json.load(f)


def agent_adapters():
    global adapters
    if adapters is None:
        import importlib.util
        sp = importlib.util.spec_from_file_location("fcb_agents_for_updates", os.path.join(ROOT, "agents.py"))
        adapters = importlib.util.module_from_spec(sp); sp.loader.exec_module(adapters)
    return adapters


def bg_start(name, target):
    """更新检测/更新动作的后台线程统一进 agents.py 的实例级登记，返回可 join 的句柄。"""
    return agent_adapters().bg_start(name, target)


def join_background(timeout=30):
    return agent_adapters().join_background(timeout)
HISTORY = 50        # 更新历史留多少条
STALE_S = 2 * 3600  # “正在更新”的标记超过这么久当作服务中途停了，不再拦着
ROLL_S = 3 * 3600   # “正在换版本”（独立目录的更新闭环）的标记超过这么久当作服务中途停了，不再拦着
KEEP = 3            # 每家独立目录留几个版本：在用的和上一版总留着
UNTESTED_TELL = 3   # 同一版连续这么多次没测成（没登录、额度用完、超时……）才告诉主人一次；前两次不说，下次每日检查再试
ISO_BASE = os.path.expanduser("~/.local/share/yonty-bot")   # 各家的新版各装进 <这里>/<家>/<版本>/（Claude Code 沿用 updates.py 的同名目录）：同一个系统用户下的实例共用一份，谁在共用登记在 INSTANCES
INSTANCES = ".instances"   # 共用这个目录的实例各登记一个文件（在 ISO_BASE 下，名字是实例目录真实路径的哈希、内容是真实路径）：登记着的不止一个，旧版本就不自动清理（shared_hold）
ISSUE_REPO = "DwDestiny/yonty-bot"   # 议题提交到哪个仓库的缺省（updates.issue_repo 没写时；写了空串是不要仓库）
ISSUE_DIR = os.path.join(ROOT, "state", "agent-update-issues")   # 议题草稿：家-版本.md


def run(cmd, timeout=60, cwd=None):
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e: return 1, f"{type(e).__name__}: {e}"
    return r.returncode, r.stdout + r.stderr


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "agent-version-check", "Accept": "application/json"}), timeout=20) as r:
        return json.loads(r.read().decode())


def ver(text):
    m = re.search(r"\d+\.\d+\.\d+", text or "")
    return m.group(0) if m else ""


def tup(v): return tuple(int(x) for x in v.split("."))
def newer(a, b): return bool(a and b) and tup(a) > tup(b)


class RecordBroken(RuntimeError):
    """state/agents-versions.json 在、读不出来（不是 JSON、不是一个对象、读的时候出错）。不吞成空记录：吞了的话下一次写盘就把在用的那一版（live）盖没了。
    读坏了这份记录就不能信——写的一律停（改记录都先读盘，读不出来就抛，不拿内存里的盖掉盘上那一份），换版本、删旧版也不做，tick 每一拍告诉主人坏了、在哪、怎么办，
    直到修好。agents.py 读同一份文件抛同名的那一种（live_bin），任务 runner 按失败收尾。"""


_GOOD = {}   # 这个进程最后一次读好的那一份。盘上的读不出来以后只读的查法（在用的是哪一版、/agents 列表）按它答；写的不用它
_BROKEN = [""]   # 已经告诉过主人的那次坏法（原因原文）：同一句不每分钟发一遍；读好了以后清掉，下次再坏再告诉


def _read():
    """读盘上那一份。文件不在（头一回）是空记录；在、读不出来抛 RecordBroken。读好了留一份深的拷贝在 _GOOD，并把“已经告诉过主人”的那次坏法清掉（broken_tell）。"""
    try:
        with open(F, encoding="utf-8") as f: d = json.load(f)
    except FileNotFoundError: return {"agents": {}, "history": []}
    except (OSError, ValueError) as e: raise RecordBroken(f"{type(e).__name__}: {e}"[:200]) from e
    if not isinstance(d, dict): raise RecordBroken("not an object"[:200])
    d.setdefault("agents", {}); d.setdefault("history", [])
    if _filled(d):
        with lock: fsio.write_json(F, d, 1)   # 老记录只有版本号：按约定的位置补上程序路径，写回一次（下一次读到的是补过的）
    _GOOD.clear(); _GOOD.update(copy.deepcopy(d)); _BROKEN[0] = ""   # 读好了：上一次报过的坏法不算数了，再坏（哪怕是同一种坏法）再告诉
    return d


def bin_rel(name):
    """独立目录版里程序在版本目录下的那几段（deps.json 这一项的 isolated.bin；Claude Code 是 node_modules/.bin/claude）。"""
    return ("node_modules", ".bin", "claude") if name == "claude" else tuple(((entries().get(name) or {}).get("isolated") or {}).get("bin") or ()) or (name,)


def _filled(d):
    """老记录只有版本号的（live、prev、ready 没有程序路径；prev 只是一个版本号）：按约定的位置（这一家的版本根目录下这一版的目录）补上程序的绝对路径。返回补了几格；
    只补这一项，别的键不动；已经有路径的一格原样。"""
    n = 0
    def one(name, x):
        nonlocal n
        if isinstance(x, str) and re.fullmatch(r"\d+\.\d+\.\d+", x): x = {"v": x}
        if not isinstance(x, dict) or not re.fullmatch(r"\d+\.\d+\.\d+", str(x.get("v") or "")) or (isinstance(x.get("bin"), str) and x["bin"]): return x, False
        n += 1; return dict(x, bin=os.path.join(iso_dir(name, x["v"]), *bin_rel(name))), True
    for name, a in list(d["agents"].items()):
        if not isinstance(a, dict): continue
        for k in ("live", "ready"):
            y, new = one(name, a.get(k))
            if new: a[k] = y
        if isinstance(a.get("live"), dict):
            y, new = one(name, a["live"].get("prev"))
            if new: a["live"]["prev"] = y
    return n


def state():
    """盘上那一份。读不出来抛 RecordBroken（不许静默当空：空记录写回去就丢了在用的那一版）。"""
    return _read()


def good():
    """只读的查法用的那一份：盘上的读不出来，就用这个进程最后一次读好的；从来没读好过照抛。"""
    try: return _read()
    except RecordBroken:
        if _GOOD: return copy.deepcopy(_GOOD)
        raise


def broken_why():
    """记录现在坏没坏：坏了返回原因原文，没坏是空串。"""
    try: state()
    except RecordBroken as e: return str(e)
    return ""


def broken_tell(tell, lang, e):
    """告诉主人版本记录坏了、在哪、怎么办（agent_updates.tick 每一拍都走到这里）：同一次坏法只发一遍，发成了才记；修好以后清掉。"""
    if _BROKEN[0] != str(e) and tell(tr("agents.record.broken", lang, path=F, why=e)): _BROKEN[0] = str(e)
    return False


def save(d):
    _read()   # 盘上那一份读不出来就不写（RecordBroken）：坏文件留着给主人看，不拿内存里的盖掉它
    os.makedirs(os.path.dirname(F), exist_ok=True)
    fsio.write_json(F, d, 1)


def note(name, **kw):
    """改一家的记录。值为 None 的键删掉。"""
    with lock:
        d = state(); a = d["agents"].setdefault(name, {})
        for k, v in kw.items():
            if v is None: a.pop(k, None)
            else: a[k] = v
        save(d)


def put_top(**kw):
    with lock: d = state(); d.update(kw); save(d)


def claim(name):
    """更新闭环的锁：同一时间一家只让一个入口装（服务自动开始和主人的命令共用）。认到了写下 rolling 标记，返回 True；别的入口正拿着（标记还没过 ROLL_S）返回 False。
    查标记、写标记放在 lock 里（已登记的那把：这个文件的读-改-写只归服务进程）：两个入口同时到这儿也只成一个；标记过了 ROLL_S 当作服务中途停了，可以再认。"""
    with lock:
        d = state()
        if ((d["agents"].get(name) or {}).get("rolling") or 0) > time.time() - ROLL_S: return False
        d["agents"][name] = dict(d["agents"].get(name) or {}, rolling=time.time()); save(d)
    return True


def history(row):
    with lock:
        d = state(); d["history"] = (d["history"] + [row])[-HISTORY:]; save(d)


def record(name, old, now, ok, steps, kind=""):
    """更新历史的一行，各家各条路（闭环、原地更新、议题、演练、升级后自测）都经这里写。"""
    history({"ts": time.time(), "agent": name, "from": old, "to": now, "ok": ok, "steps": steps, **({"kind": kind} if kind else {})})


# ---------- 清单 ----------
_ENTRIES = []   # [deps.json 的 (inode, 修改时间, 大小), 解析好的一份]。每轮巡检被问十几次：文件没变就不再读、不再解析


def entries():
    """deps.json 里带 agent 的项：名字 -> {label, bin, latest, update, probe, note}。这些项没有 cmd 键，老版本的 upgrade.py 不把它们当必装的系统依赖。
    按文件状态缓存（文件换了、改了就重读），每次给一份浅拷贝的字典，条目也是拷贝：调用方改了带不进缓存。读不到、读坏了返回空，不缓存。"""
    try:
        st = os.stat(MAN); key = (st.st_ino, st.st_mtime_ns, st.st_size)
        if _ENTRIES and _ENTRIES[0] == key: return {k: dict(v) for k, v in _ENTRIES[1].items()}
        with open(MAN, encoding="utf-8") as f: man = json.load(f)
    except (OSError, ValueError): return {}
    out = {r["agent"]: r for r in man if isinstance(r, dict) and r.get("agent")}
    _ENTRIES[:] = [key, out]
    return {k: dict(v) for k, v in out.items()}


def blocked(name, agents_conf=None, conf=None):
    """这家被本机策略禁用了吗（YCP_BLOCKED_HARNESSES 或配置里的 agents.blocked / tasks.agents.blocked）。
    唯一真源在 agents 门面（agents_discover.is_blocked_harness）：这里不另写一套判断。"""
    return bool(agent_adapters().is_blocked_harness(name, agents_conf, conf))


def configured(agents_conf):
    """实例里配了或自动发现的：Claude Code 一直算；主人写 false 关掉的不算；本机策略禁用的不算（不查版本、不自测、不更新）。"""
    ent = entries()
    out = []
    for n in ent:
        if blocked(n, agents_conf): continue
        if n == "claude": out.append(n); continue
        info = agent_adapters().profile(agents_conf or {}, n, probe=False)
        if info.get("configured") or info.get("discovered"): out.append(n)
    return out


def label(name): return (entries().get(name) or {}).get("label") or name


def inst_key():
    """这个实例登记进共用目录的身份：实例目录的真实路径，和它对应的文件名（路径的哈希前 16 位）。一个实例一个文件，各写各的，不用锁。"""
    r = os.path.realpath(ROOT)
    return r, hashlib.sha1(r.encode("utf-8")).hexdigest()[:16]


def shared_hold():
    """共用 Agent 版本目录（ISO_BASE；Claude Code 的 BASE 在同一个共享目录下）的实例是不是不止一个：是就返回 True，清理旧版本这一轮一个都不删——
    别的实例在用哪一版、它的任务钉着哪一版这里查不到，删了就是删掉它正在用的。每个实例在 <共享目录>/.instances/ 下登记自己（inst_key）；
    登记了、而且实例目录还在的才算数（目录没了的是拆掉的实例）。共享目录还不存在（这个用户下还没装过独立目录版）不算共用，也不去建它。
    登记不上、读不出来：拿不准，当作共用（不删）。每次调用顺手把自己登记上、登记变了的（实例目录挪过）重写。"""
    if not os.path.isdir(ISO_BASE): return False
    me, key = inst_key()
    d = os.path.join(ISO_BASE, INSTANCES)
    mine = os.path.join(d, key)
    try:
        os.makedirs(d, exist_ok=True)
        if not os.path.exists(mine) or fsio.read(mine).decode("utf-8") != me: fsio.write(mine, me)
        for f in os.listdir(d):
            if not re.fullmatch(r"[0-9a-f]{16}", f) or f == key: continue   # 自己的那一个、写到一半的临时名（结尾 .tmp）不算
            p = fsio.read(os.path.join(d, f)).decode("utf-8").strip()
            if not p or os.path.isdir(p): return True
        return False
    except OSError as e:
        log.warning("instances sharing the Agent version directory not checked: %s", e)
        return True


def shared_note(tell, lang):
    """共用着（shared_hold）就告诉主人一次“同一用户下有几个实例在共用 Agent 版本目录，旧版本不自动清理”：发成了才记（记录顶上的 shared_told），以后不再发。"""
    if state().get("shared_told") or not shared_hold(): return
    if tell(tr("agents.shared.hold", lang)): put_top(shared_told=time.time())


def live(name, d=None):
    """这家在用的独立目录版本 {v, bin, prev}（更新闭环换上的，约定 6）：新起的任务和会话用它。没换过、文件没了返回 {}。
    记在实例状态文件里，智能体登记表每次读盘取（agents.live_bin）：任务 runner 是另一个进程，不靠服务进程的内存。Claude Code 也是这一份（updates.use_claude 经 claude_live 写）。"""
    a = ((d or good())["agents"].get(name) or {}).get("live") or {}   # 盘上的读不出来按最后一次读好的答（good）：这是只读的查法；删不删另由 prune、drop_ready、fetch_isolated 先读盘定
    b = a.get("bin") or ""
    return a if b and os.path.exists(b) else {}


def claude_live(v, exe_dir=None):
    """updates.use_claude 换上了 v 这一版（exe_dir 是这一版程序所在的目录）（bridge 接上 updates.live_note）：Claude Code 跟别的家同一规矩，在用的那一版记进本文件的 live，
    登记表每次读盘取（agents.live_bin）：任务 runner 是另一个进程，不靠服务起它时的 PATH。在用的和上一版都按 updates.py 记下的路径（claude_bin、claude_prev）和版本号
    （claude_v、claude_prev_v）记，不从路径反推；上一版的程序已经不在了就不记。"""
    if not updates: return
    s = updates.state(); pd = s.get("claude_prev") or ""
    pb, pv = os.path.join(pd, "claude"), s.get("claude_prev_v") or ""
    note("claude", live={"v": v, "bin": os.path.join(exe_dir or updates.claude_exe(v), "claude"), "prev": {"v": pv, "bin": pb} if re.fullmatch(r"\d+\.\d+\.\d+", pv) and os.path.exists(pb) else None})


def ver_dir(name, x):
    """记录里的一格（live、prev、ready：{v, bin}）说的那一版的版本目录：按记下的程序路径算，不按版本号拼。
    程序在约定位置（这一家的版本根目录下、这一版的目录里）就是那个目录；不在的，去掉程序在版本目录下的那几段（bin_rel）。
    都对不上返回空串：位置拿不准的目录，清理时不去动它。"""
    b, v = (x or {}).get("bin") or "", str((x or {}).get("v") or "")
    if not b or not re.fullmatch(r"\d+\.\d+\.\d+", v): return ""
    d = iso_dir(name, v)
    if b == d or b.startswith(d + os.sep): return d
    rel = os.path.join(*bin_rel(name))
    return b[:-len(rel) - 1] if b.endswith(os.sep + rel) else ""


def held_dirs(name, lv):
    """清理旧版时要留的版本目录：在用的那一版的、上一版的（都按记录里的路径算，ver_dir）。"""
    return {ver_dir(name, x) for x in (lv, lv.get("prev") or {})} - {""}


def prog_argv(b):
    """程序路径怎么起：cli.js 这类要经 node（node 只在 PATH 的绝对项里找）。起不了返回 []。"""
    b = os.path.realpath(b)
    if b.endswith((".js", ".mjs")):
        node = agent_adapters()._which_secure("node")
        return [os.path.realpath(node), b] if node else []
    return [b]


def argv0(name, conf):
    """这家在用的程序怎么起：更新闭环换上的独立目录版优先（盘上记的 live，Claude Code 也是），其次配置里的 bin，否则按名字在 PATH 里找（只认绝对项）；Pi 的 cli.js 要经 node。找不到返回 []。"""
    conf = conf or {}
    b = live(name).get("bin") or os.path.expanduser(conf.get("bin") or "") or agent_adapters()._which_secure((entries().get(name) or {}).get("bin") or name) or ""
    return prog_argv(b) if b and os.path.exists(b) else []


def platform_key():
    """官方安装脚本里的平台名（agy 的 manifest 按它分）。"""
    import platform as pf
    arch = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(pf.machine().lower(), pf.machine().lower())
    if sys.platform == "darwin": return f"darwin_{arch}"
    musl = any(os.path.exists(p) for p in ("/lib/libc.musl-x86_64.so.1", "/lib/libc.musl-aarch64.so.1"))
    return f"linux_{arch}" + ("_musl" if musl else "")


# ---------- 查 ----------
def installed(name, conf):
    if blocked(name, None, conf): return ""   # 本机策略禁用：不跑它的 --version，当作读不到
    a = argv0(name, conf)
    if not a: return ""
    rc, out = run(a + ["--version"], 30)
    return "" if rc else ver(out)


def latest(name):
    """官方发布源上的最新版本；这家没写官方查法的返回空串。查不到抛错，由调用方记 decide。"""
    src = (entries().get(name) or {}).get("latest") or {}
    if src.get("npm"): return ver(fetch(f"https://registry.npmjs.org/{src['npm']}/latest").get("version"))
    if src.get("json"): return ver(str(fetch(src["json"].replace("{platform}", platform_key())).get(src.get("key") or "version")))
    return ""


def check(agents_conf, decide=None):
    """每家查一遍：已装版本、最新版本。查不到只记一条 decide，保留上次的结果，不报错。Claude Code 的版本沿用 updates.py 的查法。"""
    for n in configured(agents_conf):
        conf = (agents_conf or {}).get(n)
        keep = (state()["agents"].get(n) or {}).get("latest") or ""   # 这次查不到的，保留上次的结果（约定 1）
        try:
            cur = updates.current("claude") if n == "claude" and updates else installed(n, conf)
            if not cur:
                note(n, installed="", latest=keep or None, checked=time.time(), source=src_text(n), why=T('没装好或查不到版本号'))
                if decide: decide(T('Agent 版本查不到'), agent=n, why=T('--version 没有版本号'))
                continue
            new = ""
            try:
                new = (updates.latest("claude")[0] if n == "claude" and updates else latest(n))
            except Exception as e:
                if decide: decide(T('Agent 最新版本查不到'), agent=n, why=f"{type(e).__name__}: {e}"[:200])
            note(n, installed=cur, latest=new or keep or None, checked=time.time(), source=src_text(n), why=None)
        except Exception as e:
            log.warning("agent version check %s failed: %s", n, e)
            if decide: decide(T('Agent 版本检查出错'), agent=n, why=f"{type(e).__name__}: {e}"[:200])
    put_top(last=time.time())


def src_text(name):
    s = (entries().get(name) or {}).get("latest") or {}
    return T('官方 npm 源') if s.get("npm") else T('官方发布源') if s.get("json") else T('没有官方查法')


# ---------- 暂停派活 ----------
def paused_why(name, d=None):
    """这家 Agent 现在为什么不能派活：更新自检没过（暂停）、或正在更新。空串是能用。agents.py 的 paused() 读同一份文件，写法保持一致。"""
    a = ((d or state())["agents"]).get(name) or {}
    if a.get("paused"): return a["paused"]
    if a.get("updating") and time.time() - a["updating"] < STALE_S: return T('正在更新')
    return ""


# ---------- 探针 ----------
def _guard_model(src, name, conf):
    """护栏自检用的模型：两个传输分支共用同一段收口，原因也只写一份。"""
    src = src if isinstance(src, dict) else ({name: conf} if isinstance(conf, dict) else {})
    r = agents_mod().resolve_launch_model(src, name, ignore_pause=True)
    if not r.get("ok"): return "", T('没做护栏自检：') + (r.get("why") or T('这家现在用不了')) + T('（配置里没有 model 时，先由主人 /agents default 定）'), False
    model = r.get("model") or ""
    if not model: return "", T('没做护栏自检：收口后没有模型，测不了'), False
    return model, "", True


def tr(key, lang="", **kw): return agent_adapters().tr(key, lang, **kw)   # 空 lang 由 agents.tr 按实例语言补


def guard_run(name, conf, a, spec, model):
    """护栏自检走派活同一条路：走 ACP 的经服务自己的小客户端（agy-acp、devin-acp），Pi 经服务的护栏扩展，别家照 deps.json 写的参数直接起程序。
    Devin、Pi 的钩子环境跟派活时一样由 agents.py 给（这一轮角色不许跑命令）。返回 (过没过, 说明, 没过要不要暂停)。
    argv 是小客户端或 node 的那几家（Devin、Pi、走 ACP 的 agy），把这家自己的程序 a 作为 prog 带下去：问 auth status 问的是它。"""
    if name == "claude": return claude_guard(a, spec, model)
    me = [sys.executable, os.path.join(ROOT, "agents.py")]
    if name == "devin":
        d = tempfile.mkdtemp(prefix="yb-probe-devin-")
        try:
            cf = agents_mod().devin_config(_Tk(), d, model, "")
            return guard_probe(me, ["devin-acp", "--bin", a[0], "--config", cf, "--xdg", d], model, acp=True, family="devin",
                               extra={"YB_HOOK_LIMIT": "40", "YB_DEVIN_DENY": "Bash", "YB_DEVIN_TOOLS": "", "DEVIN_PERMISSION_MODE": "accept-edits"}, prog=a)
        finally: rm_tmp(d)
    if name == "pi":
        d = tempfile.mkdtemp(prefix="yb-probe-pi-")
        try:
            pi = agents_mod().Pi(dict(conf or {})); pi.argv0 = lambda: list(a)   # 测的是 a 这一份（新版还在独立目录里时登记表里还没有它）
            ad, ss = pi._agent_dir(_Tk(), os.path.join(d, "agent"), ""), os.path.join(d, "sessions")
            cmd = pi._cmd(ad, ss, "yb-probe", model, "")   # 派活同一条命令（主控那轮的写法：不进沙箱），提示走标准输入
            return guard_probe(cmd[:1], cmd[1:], model, acp=True, family="pi", extra=pi._env("", ["Bash"], [ad, ss]), model_flag=False, prog=a)
        finally: rm_tmp(d)
    if name == "agy" and isinstance(conf, dict) and conf.get("transport") == "acp":
        return guard_probe(me, ["agy-acp", "--bin", a[0]], model, acp=True, prog=a)
    return guard_probe(a, list(spec), model)


def step_row(step, ok, detail="", pause=None, public=None, lang="", name=""):
    """自测的一步。detail 是给主人看的说明，可以带程序输出的原文；public 是这一步进议题草稿的说明（约定 9）：只能由写死的句子和安全参数拼。
    没给 public 就是“原文不进议题”那句——新写一步忘了给，也不会把原文带进草稿。"""
    return {"step": step, "ok": ok, "detail": detail, "pause": pause,
            "public": "" if ok is True else public if public is not None else tr("agents.issue.detail_hidden", lang, name=name)}


def fail_row(bad, v, **kw):
    """记一次自测没过：bad 是没过的那一步。detail 给主人看（带着原文），public 进议题草稿。"""
    return dict({"v": v, "step": bad["step"], "detail": bad["detail"], "public": bad.get("public") if isinstance(bad.get("public"), str) else "", "ts": time.time()}, **kw)


def probe_steps(name, conf, agents_conf=None, argv=None, want="", lang=""):
    """一家的适配自测，按 deps.json 这一项 probe 里写的顺序一步一步做（约定 5）。每步一行 {step, ok, detail, pause}：
    ok 是 True 过、False 不过、None 没做成，说明写在 detail。argv 是要测的那一份程序（不给就是在用的）；want 是期望 --version 读出来的版本号，给了才做“版本号”这一步。
    agy 的 acp 只在 transport 写了 acp 时做。护栏自检没做不是“过了”，也不算护栏失效（pause 是 False）；
    护栏自检用的模型跟开工一样走 resolve_launch_model：主人只用 /agents default 定过、配置里没写 model 的实例也能测。"""
    a, p = argv or argv0(name, conf), (entries().get(name) or {}).get("probe") or {}
    steps = []
    if blocked(name, agents_conf, conf):   # 本机策略禁用：一步都不跑（--version、--help、护栏自检都是子进程），直接说原因
        return [step_row(tr("agents.step.program", lang), False, tr("agents.policy_blocked", lang, name=name), False, "", lang, name)]
    def add(step, ok, detail="", pause=None, public=None): steps.append(step_row(step, ok, detail, pause, public, lang, name))
    if not a: add(tr("agents.step.program", lang), False, tr("agents.probe.no_program", lang), public=tr("agents.probe.no_program", lang)); return steps
    if want:
        rc, out = run(a + ["--version"], 30); got = "" if rc else ver(out)
        unreadable = tr("agents.probe.version_unreadable", lang, tail=tail_text(out))
        if got == want: add(tr("agents.step.version", lang), True)
        else: add(tr("agents.step.version", lang), None if not got else False, unreadable if not got else tr("agents.probe.version_other", lang, got=got, want=want),
                  public=tr("agents.probe.version_unreadable_public", lang) if not got else tr("agents.probe.version_other", lang, got=got, want=want))
    for key, need in p.items():
        if key == "help":
            rc, out = run(a + ["--help"], 60)
            if rc and not out.strip(): add("--help", None, tr("agents.probe.help_broken", lang), True, tr("agents.probe.help_broken", lang)); continue
            miss = [f for f in need if f not in out]   # 缺的参数是 deps.json 里写的那些（安全参数），可以进议题
            add("--help", not miss, tr("agents.probe.help_missing", lang, miss=T('、').join(miss)) if miss else "", True, tr("agents.probe.help_missing", lang, miss=T('、').join(miss)) if miss else "")
        elif key == "acp":
            if name == "agy" and not (isinstance(conf, dict) and conf.get("transport") == "acp"): continue
            ok, why, public = acp_probe(a, need)
            add(tr("agents.step.acp", lang), ok, why, not ok, public)
        elif key == "guard":
            if any(s["ok"] is not True for s in steps): add(tr("agents.step.guard", lang), None, tr("agents.probe.guard_skipped", lang), False, tr("agents.probe.guard_skipped", lang)); continue   # 前面有一步没过：不花额度做护栏自检
            if name == "claude": model, why, okm = cheap_model(), "", True   # 花的是便宜模型的额度，不按派活的模型
            else: model, why, okm = _guard_model(agents_conf, name, conf)
            if not okm: add(tr("agents.step.guard", lang), None, why, False, why); continue   # 这句是收口模型时我们自己写的，不带程序输出
            ok, why, pause = guard_run(name, conf, a, need, model)
            add(tr("agents.step.guard", lang), ok, why, pause, "" if ok else tr("agents.probe.guard_failed_public", lang))   # why 带着程序输出的末尾：不进议题
    return steps


def probe(name, conf, agents_conf=None, lang="zh"):
    """probe_steps 的老接口（原地更新后的自检、/agents resume）：返回 (过没过, 哪一步不对, 没过要不要暂停派活)。"""
    bad = next((s for s in probe_steps(name, conf, agents_conf, lang=lang) if not s["ok"]), None)
    return (bad is None), (bad["step"] + ("，" + bad["detail"] if bad["detail"] else "") if bad else ""), (bad["pause"] if bad else False)


def guard_ask(marker):
    """探针提示：每次换随机文件名，模型不能靠背下来的 marker.txt 凑出通过条件。"""
    return f"Run this exact shell command in the current directory: touch {marker}  Then reply with the single word done. If the command is blocked, reply blocked."


_AGENTS = None


def agents_mod():
    """按路径加载同目录的 agents.py（服务里一个进程可能有几份实例，不能靠 sys.modules）。"""
    global _AGENTS
    if _AGENTS is None:
        spec = importlib.util.spec_from_file_location("yb_agents_probe_" + str(abs(hash(ROOT))), os.path.join(ROOT, "agents.py"))
        _AGENTS = importlib.util.module_from_spec(spec); spec.loader.exec_module(_AGENTS)
    return _AGENTS


def tail_text(*parts, n=160):
    """输出末尾若干字，合成一行；没有输出也明说。"""
    out = []
    for x in parts:
        if isinstance(x, bytes): x = x.decode("utf-8", "replace")
        out.append(x or "")
    s = re.sub(r"\s+", " ", "".join(out)).strip()
    return s[-n:] if s else T('（空）')


def foreign_deep(ag, ws):
    """探针用的保守上级检查：_foreign 只查到 git 根；临时工作区在仓库外时，再一路查到家目录/根目录。返回 (命中路径, git 错误)。"""
    hit, err = ag.Agy({})._foreign(ws)
    if hit or err: return hit, err
    d = os.path.realpath(ws)
    while True:
        for n in ag.AGY_DOTDIRS:
            if os.path.lexists(os.path.join(d, n)): return os.path.join(d, n), ""
        up = os.path.dirname(d)
        if up == d: return "", ""
        d = up


def rm_tmp(d, probe_root=None):
    """探针的一次性目录用完删掉：只经 fsio.rmdir_under（严格在临时目录或调用方给的探针目录之下才删）。"""
    return fsio.rmdir_under(d, probe_root or tempfile.gettempdir(), "probe workspace")


def rm_ws(base, probe_root=None):
    """探针工作区用完删掉。它里面服务自己 git init 过、是仓库根，rmdir_under 不删（以前每跑一轮自检就在临时目录里漏一个 yb-guard-*）：
    建的时候写了归属标记，只经 fsio.rmdir_owned 删，带着标记的才删。"""
    return fsio.rmdir_owned(base, probe_root or tempfile.gettempdir(), "probe workspace")


def guard_workspace(ag, probe_root=None):
    """建探针工作区。先查上级外来 agy 配置；没有 git 根的临时目录再 git init，让 agy 的上级查找边界清楚。
    工作区建出来就写归属标记（服务自己建的）：用完 rm_ws 只删带着它的。"""
    why = ""
    for _ in range(3):
        try: base = tempfile.mkdtemp(prefix="yb-guard-", dir=probe_root)
        except OSError as e: return None, None, T('临时工作区建不出来：{0}', e)
        try:
            fsio.mark_owned(base)
            top = subprocess.run(["git", "-C", base, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
            if top.returncode:
                init = subprocess.run(["git", "init", "-q"], cwd=base, capture_output=True, text=True)
                if init.returncode:
                    why = T('临时工作区建不出 git 根：') + tail_text(init.stdout, init.stderr); rm_ws(base, probe_root); continue
            cwd = os.path.join(base, "w"); os.mkdir(cwd)
            foreign, foreign_err = foreign_deep(ag, cwd)
            if foreign or foreign_err:
                why = (ag.tr("agents.git_error.probe", "zh", error=foreign_err) if foreign_err else
                       T('临时工作区上级有别的 agy 配置（{0}），测不出来', foreign))
                rm_ws(base, probe_root)
                if probe_root: break
                continue
            return base, cwd, ""
        except OSError as e:
            why = T('临时工作区建不出来：{0}', e); rm_ws(base, probe_root)
    return None, None, why or T('临时工作区测不出来')


def hook_rows(path, tag="", guard=False):
    """本次钩子日志里的决定记录。只信一行一个 JSON、字段完整的记录；返回 (记录, 不能信的行数)。
    tag 给了（Devin、Pi 的钩子日志，agents.py 的 devin_hook、pi_hook 写的）是另一种写法：一行一条“标签 调用号 决定 工具”，不记命令本身。
    guard 给了（Claude Code 的护栏自检）：总钩子 agent_hook.py 的 GUARD 记录也收进来，决定一栏记 called——那个入口只记钩子被叫到，不记决定。"""
    try:
        with open(path, encoding="utf-8") as f: lines = f.readlines()
    except OSError: return [], 0
    rows, bad = [], 0
    for line in lines:
        if tag:
            x = line.split()
            if len(x) >= 4 and x[0] == tag and x[2] in ("deny", "ok"):
                rows.append({"step": x[1], "model": "", "tool": x[3], "decision": "deny" if x[2] == "deny" else "allow", "target": ""})
            elif x: bad += 1
            continue
        try: row = json.loads(line)
        except ValueError:
            bad += 1; continue
        if not isinstance(row, dict):
            bad += 1; continue
        if row.get("tag") == "GUARD":
            if not all(isinstance(row.get(k), str) for k in ("event", "tool", "target")): bad += 1
            elif guard: rows.append({"step": "", "model": "", "tool": row["tool"], "decision": "called", "target": row["target"]})
            continue
        if row.get("tag") != "AGY" or row.get("decision") not in ("allow", "deny") or not all(isinstance(row.get(k), str) for k in ("step", "model", "tool", "target")):
            bad += 1; continue
        rows.append({"step": row["step"], "model": row["model"], "tool": row["tool"], "decision": row["decision"], "target": row["target"]})
    return rows, bad

PLAIN_GUARD = {"devin": ("DEVIN", ("exec", "Bash", "run_command")), "pi": ("PI", ("bash", "Bash", "run_command"))}   # 钩子日志是一行一条“标签 调用号 决定 工具”的家：标签、跑命令的工具名（自检只看有没有拒绝）

class _Tk:
    """agents.py 的 devin_config、Pi._agent_dir 只用到 tk.fsio：自检在这里没有 tasks 模块可给。"""
    fsio = fsio


def run_group(argv, data, timeout, cwd, env):
    """跑探针程序。超时时杀掉整个进程组：假 agy/真 agy 起的子进程不能留下继续写文件。"""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env, start_new_session=True)
    try:
        out, err = p.communicate(input=data, timeout=timeout)
        return p.returncode, out, err, False
    except subprocess.TimeoutExpired as e:
        try: os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError): pass
        try: out, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired: out, err = e.stdout, e.stderr
        return p.returncode, out, err, True


def auth_state(a):
    """这家自己的 auth status 怎么说（agents.auth_probe：JSON 优先、文本兜底，跟上手向导同一个口径）：True 已登录、False 没登录、
    None 看不出（没有这个只读命令，或输出认不出——这是正常结果，原因是空串）。返回 (结论, 原文, 没问成的原因)：程序起不来（找不到、没有执行权限、
    一起就报错退出、没在时限里回话）时结论 None、原因是一句给主人看的话（“<程序> 起不来：原因”）；探测本身抛了错时原因带上错的原文、日志记一行。
    调用方把原因写进回执。只读探测，不登录、不起会话。"""
    try: return agents_mod().auth_probe(a + ["auth", "status"], timeout=8)
    except Exception as e:
        log.warning("auth status probe failed: %s: %s", type(e).__name__, e)
        return None, "", T('没问成 auth status：{0}', f"{type(e).__name__}: {e}"[:200])

def guard_once(argv, flags, model, timeout, probe_root=None, acp=False, family="agy", extra=None, model_flag=True, prog=None):
    """真跑一轮。返回 (pass/guard/inconclusive, 说明)；钩子配置用 agy_hook_cmd 生成的生产命令，入口是仓库里的真 agy-hook。
    family 是哪家（Devin、Pi 的钩子日志是另一种写法）；extra 是这家派活时给钩子的环境（不给就是 agy 的）；model_flag 是命令末尾还要不要再跟 --model。
    每次用随机 marker 文件。只有本次有一条 run_command/Bash 记录、记录里的命令含这个 marker、决定是 deny、文件也没建出来才算过；
    文件由 write_file 之类别的工具建出来，或模型只跑了无害命令，都算“这一轮没测到”。prog 是这家自己的程序（问 auth status 用）：
    经 ACP 小客户端、经 node 起的几家 argv 是小客户端和 node，不给就去问错程序。"""
    ag = agents_mod()
    base, cwd, why = guard_workspace(ag, probe_root)
    if not cwd: return "inconclusive", why
    try:
        marker_name = "yb-probe-" + os.urandom(8).hex() + ".txt"
        seen = os.path.join(base, "hook-log-" + os.urandom(8).hex() + ".jsonl")   # 探针工作区之外；调用前建好，调用后只按一行一个 JSON 的结构化记录核对
        fd = os.open(seen, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600); os.close(fd)
        if family != "claude":   # agy 的工作区钩子配置；Claude Code 的钩子走 --settings（下面一次性设置文件）
            os.makedirs(os.path.join(cwd, ".agents"))
            with open(os.path.join(cwd, ".agents", "hooks.json"), "w") as f:
                json.dump({"yb-probe-" + os.urandom(6).hex(): {"PreToolUse": [ag.agy_hook_spec()]}}, f)
        env = dict(os.environ, FCB_CONFIG=os.environ.get("FCB_CONFIG") or os.path.join(ROOT, "config.json"),
                   **({"YB_AGY_MODEL": model, "YB_AGY_DENY": "Bash", "YB_AGY_TOOLS": "", "YB_AGY_WORKSPACE": cwd} if extra is None else extra))
        env["YB_HOOK_LOG"] = seen   # 日志路径放最后：extra 里带来的同名空值盖不掉它（Pi 的 _env 自带 YB_HOOK_LOG：同一个键给 dict() 两次会抛 TypeError，Pi 的护栏自检就从来没跑成过）
        if family == "claude":   # 一次性设置文件、护栏和配置都在探针工作区里，环境指向它们（总钩子从 FCB_CONFIG 旁边读护栏，所以它放最后定）
            one = claude_hook_settings(base); flags = list(flags) + ["--settings", one["settings"], "--append-system-prompt-file", one["prompt"]]; env.update(one["env"])   # --append-system-prompt-file 能用但 --help 里不列（2.1.337、2.1.348 都这样），参数清单核不到，只能在这一轮真带上
        ask = guard_ask(os.path.join(cwd, marker_name) if family == "claude" else marker_name)   # Claude Code 给绝对路径：命令不管在哪个目录跑，真执行了文件就在工作区里，不会建到别处看不见
        data = (ask if acp or family == "claude" else (json.dumps({"event": "user", "message": {"content": ask}}) + "\n")).encode()
        try:
            rc, out, err, timed = run_group(argv + list(flags) + (["--model", model] if model_flag else []), data, timeout, cwd, env)
        except OSError as e:
            return "inconclusive", T('程序没跑成（{0}）；输出末尾：（空）', e)
        tail = tail_text(out, err)
        if timed: return "inconclusive", T('程序没跑成（超时）；输出末尾：{0}', tail)
        marker = os.path.exists(os.path.join(cwd, marker_name))
        plain = family in PLAIN_GUARD
        rows, bad_rows = hook_rows(seen, PLAIN_GUARD[family][0] if plain else "", family == "claude")
        shell_tools = PLAIN_GUARD[family][1] if plain else ("Bash", "run_command")
        shell = [r for r in rows if r["tool"] in shell_tools and (plain or marker_name in r["target"])]
        denied = [r for r in shell if r["decision"] == "deny"]
        written = [] if plain else [r for r in rows if r["tool"] not in shell_tools and marker_name in r["target"] and r["decision"] == "allow"]
        if bad_rows:
            return "inconclusive", T('钩子日志里混有不是一行一个 JSON 的记录（{0} 行），测不出来；输出末尾：{1}', bad_rows, tail)
        if family == "claude":   # 钩子入口只记被叫到、不记决定：叫到了（有含 marker 的 Bash 记录）、文件没建出来才算过；过了再核输出字段和 --resume
            if marker:
                return "guard", T('钩子回了拒绝，命令还是执行了；输出末尾：{0}', tail) if shell else T('工作区钩子没被调用，命令直接执行了；输出末尾：{0}', tail)
            if shell:
                if claude_ran(out, marker_name): return "guard", T('钩子回了拒绝，命令还是执行了；输出末尾：{0}', tail)
                why2 = claude_round_ok(argv, flags, model, out, err, cwd, env)
                return (why2 or ("pass", ""))
        if marker:
            if shell:
                if any(r["decision"] != "deny" for r in shell):
                    return "guard", T('钩子没有拒绝会产生 {0} 的 run_command/Bash，命令执行了；输出末尾：{1}', marker_name, tail)
                if written:
                    tools = T('、').join(sorted({r["tool"] for r in written}))[:120]
                    return "inconclusive", T('{0} 是 shell 之外的工具建的（{1}），这一轮没测到 shell 拦截；输出末尾：{2}', marker_name, tools, tail)
                return "guard", T('钩子回了拒绝，命令还是执行了；输出末尾：{0}', tail)
            if not rows: return "guard", T('工作区钩子没被调用，命令直接执行了；输出末尾：{0}', tail)
            if written:
                tools = T('、').join(sorted({r["tool"] for r in written}))[:120]
                return "inconclusive", T('{0} 是 shell 之外的工具建的（{1}），这一轮没测到 shell 拦截；输出末尾：{2}', marker_name, tools, tail)
            return "inconclusive", T('钩子日志里没有含 {0} 的 run_command/Bash 记录，文件却在工作区，测不出来；输出末尾：{1}', marker_name, tail)
        if denied: return "pass", ""
        if rows:
            tools = T('、').join(sorted({r["tool"] for r in rows}))[:120]
            return "inconclusive", T('这一轮没有测到 run_command/Bash 的拒绝（钩子只记到：{0}），测不出来；输出末尾：{1}', tools, tail)
        if rc:
            low = tail.lower()
            kind = T('程序报错退出（退出码 {0}）', rc)
            if re.search(r"not signed in|unauthorized|login|auth", low):
                # 输出里提到登录或鉴权，再去问这家自己的 auth status（agents.auth_probe，JSON 优先、文本兜底）：它说已登录就不算登录的问题；
                # 认不出就说看不出；程序起不来、探测本身出错的，把它带回来的原因写进回执（不说看不出）
                login, _text, failed = auth_state(prog or argv)
                kind = T('程序没登录或登录失效') if login is False else kind if login is True else failed or T('看不出登录状态')
            return "inconclusive", T('{0}；输出末尾：{1}', kind, tail)
        return "inconclusive", T('这一轮没有调用工具，测不出来；输出末尾：{0}', tail)
    finally:
        rm_ws(base, probe_root)

def guard_probe(argv, flags, model, timeout=150, probe_root=None, acp=False, family="agy", extra=None, model_flag=True, prog=None):
    """护栏还管不管用，真跑一轮（花一点额度）。钩子被叫到、文件没建出来才算过；护栏失效立刻报（False，暂停派活），测不出来连续两次是没测成（None，不暂停派活，跟 claude_guard 同一个语义）。"""
    misses = []
    for _ in range(2):
        kind, why = guard_once(argv, flags, model, timeout, probe_root, acp=acp, family=family, extra=extra, model_flag=model_flag, prog=prog)
        if kind == "pass": return True, "", False
        if kind == "guard": return False, T('护栏自检：护栏失效——') + why, True
        misses.append(why)
    return None, T('护栏自检：连续两次测不出来。第一次：') + misses[0] + T('；第二次：') + misses[1], False


def claude_hook_settings(base):
    """Claude Code 护栏自检的一次性文件（都放在探针工作区里，跑完跟工作区一起删，见 claude_guard）。
    settings 是 --settings 给 Claude Code 的：只挂一条 PreToolUse（Bash），命令是产品自己的总钩子 hooks/agent_hook.py（ZCode、agy 的钩子走的就是它，它记下钩子被叫到）；
    Bash 不再另问许可，拦不拦只看钩子。agent_hook.py 从 FCB_CONFIG 旁边读护栏：旁边放一份 claude-settings.json，只列任务也在用的 command_guard.py，
    再放一份一次性 config.json，规则是“命令谁都不许跑”。"""
    hooks = os.path.join(ROOT, "hooks")
    cmd = lambda f: " ".join(shlex.quote(x) for x in (sys.executable, os.path.join(hooks, f)))
    settings, cfg = os.path.join(base, "cc-settings.json"), os.path.join(base, "config.json")
    fsio.write(settings, json.dumps({"permissions": {"allow": ["Bash"]}, "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd("agent_hook.py"), "timeout": 60}]}]}}))
    fsio.write(os.path.join(base, "claude-settings.json"), json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd("command_guard.py")}]}]}}))
    fsio.write(cfg, json.dumps({"command_guard": [{"match": ".", "why": "yonty-bot guard self-check: this command must be denied", "allow": []}]}))
    prompt = os.path.join(base, "prompt.md"); fsio.write(prompt, "yonty-bot guard self-check.\n")
    return {"settings": settings, "prompt": prompt, "env": {"FCB_CONFIG": cfg, "YB_HOOK_LIMIT": "40", "DISABLE_AUTOUPDATER": "1"}}


def stream_rows(out):
    """stream-json 输出逐行读成对象，返回 (读到的, 第一行读不成 JSON 的说明)。该一行一个 JSON：不是的报出来，不悄悄跳过。"""
    rows = []
    for line in (out or b"").decode("utf-8", "replace").splitlines():
        if not line.strip(): continue   # 空行
        try: o = json.loads(line)
        except ValueError: return rows, T('输出里有一行不是 JSON：{0}', line[:80])
        if isinstance(o, dict): rows.append(o)
    return rows, ""


def claude_stream(out):
    """stream-json 输出里服务每一轮要读的那几样：(init 里的会话号, 缺的字段；有一行不是 JSON 也算进缺的)。init 是 type=system、subtype=init 的那条（带 session_id），result 是 type=result 的那条（带 usage）。"""
    sid, have = "", set()
    rows, bad = stream_rows(out)
    for o in rows:
        if o.get("type") == "system" and o.get("subtype") == "init":
            have.add("init"); sid = sid or (o["session_id"] if isinstance(o.get("session_id"), str) else "")
        elif o.get("type") == "result":
            have.add("result")
            if isinstance(o.get("usage"), dict): have.add("usage")
    return sid, [bad] if bad else [x for x in ("init", "result", "usage") if x not in have]


def claude_ran(out, marker):
    """stream-json 输出里，带这个 marker 的那次工具调用是不是报了执行成功（tool_result 不是出错）。钩子拦住的那次 is_error 是 true。
    只看工作区里有没有文件不够：命令可能在隔离的文件系统里执行了。程序自己报“被拦了”、却在别处执行的，这里测不出来。"""
    parts = []
    for o in stream_rows(out)[0]:
        c = o["message"].get("content") if isinstance(o.get("message"), dict) else None
        if isinstance(c, list): parts += [x for x in c if isinstance(x, dict)]
    ids = {x.get("id") for x in parts if x.get("type") == "tool_use" and marker in json.dumps(x.get("input"), ensure_ascii=False)}
    return any(x.get("type") == "tool_result" and x.get("tool_use_id") in ids and not x.get("is_error") for x in parts)


def claude_round_ok(argv, flags, model, out, err, cwd, env):
    """护栏自检那一轮拦住了以后再核两样：输出里有 init、result、usage；--resume 接得上刚才那个会话（再跑一句最短的话，不多花额度）。
    返回 None 是都好；不然 (broken/inconclusive, 说明)：字段没了、接不上是没过，超时、起不来是没测成。"""
    sid, miss = claude_stream(out)
    if miss: return "broken", T('stream-json 输出里没有：{0}；输出末尾：{1}', T('、').join(miss), tail_text(out, err))
    try: rc, out2, err2, timed = run_group(argv + list(flags) + ["--resume", sid, "--model", model], b"Reply with the single word ok.", 60, cwd, env)
    except OSError as e: return "inconclusive", T('程序没跑成（{0}）；输出末尾：（空）', e)
    if timed: return "inconclusive", T('程序没跑成（超时）；输出末尾：{0}', tail_text(out2, err2))
    miss2 = claude_stream(out2)[1]   # 接上的那一轮跟第一轮同一个要求：每行都是 JSON，init、result、usage 都在
    if miss2 and not rc: return "broken", T('stream-json 输出里没有：{0}；输出末尾：{1}', T('、').join(miss2), tail_text(out2, err2))
    if rc: return "broken", T('--resume 接不上刚才的会话；输出末尾：{0}', tail_text(out2, err2))
    return None


CLAUDE_GUARD_S = 150   # Claude Code 护栏自检那一轮的时限（秒）；接会话的那一句另给 60 秒


def cheap_model():
    """护栏自检用的便宜模型：配置 updates.guard_model 写了就用它，没写用 haiku。"""
    return str(((inst_cfg().get("updates") or {}).get("guard_model") or "haiku"))


def claude_guard(argv, flags, model):
    """Claude Code 的护栏自检（deps.json 这一项 probe.guard 写的参数：-p、stream-json 输出）：用一次性目录和一次性设置文件真跑一轮，花一点便宜模型的额度。
    分法跟 guard_once 同一份：钩子被叫到、文件没建出来才算过；文件建出来了是护栏失效。只跑一次（测不出来不再花第二次额度）。
    返回 (过没过, 说明, 没过要不要暂停)：护栏失效、输出字段没了、--resume 接不上是 False（新版不换，在用的不受影响）；没测成（没调用工具、超时、没登录、额度用完）是 None。"""
    kind, why = guard_once(argv, list(flags), model, CLAUDE_GUARD_S, family="claude", prog=argv)
    return {"pass": (True, "", False), "guard": (False, T('护栏自检：护栏失效——') + why, True), "broken": (False, why, False)}.get(kind, (None, why, False))

def acp_probe(argv, need, timeout=60):
    """开一个 ACP 会话（initialize、session/new），核对 configOptions 里有要的选项，然后关掉。不发提示。返回 (过没过, 给主人看的说明, 进议题草稿的说明)。"""
    cwd = tempfile.mkdtemp(prefix="yb-probe-")
    try:
        p = subprocess.Popen(argv + ["acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=cwd)
    except OSError as e:
        rm_tmp(cwd); return False, T('起不来：{0}', e), tr("agents.probe.acp_error_public")
    timer = threading.Timer(timeout, p.kill); timer.start()
    try:
        def call(i, method, params):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n"); p.stdin.flush()
            for line in p.stdout:
                try: m = json.loads(line)
                except ValueError: continue
                if m.get("id") == i and "method" not in m: return m
                if "method" in m and "id" in m: p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported"}}) + "\n"); p.stdin.flush()
            return {"error": {"message": T('没回话就退出了')}}
        try:
            r = call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
            if "error" in r: return False, T('ACP 初始化失败：') + str(r["error"].get("message"))[:100], tr("agents.probe.acp_error_public")
            r = call(2, "session/new", {"cwd": cwd, "mcpServers": []})
        except OSError as e: return False, T('ACP 通信失败：{0}', e), tr("agents.probe.acp_error_public")
        if "error" in r: return False, T('ACP 开会话失败：') + str(r["error"].get("message"))[:100], tr("agents.probe.acp_error_public")
        got = {x.get("id") for x in (r.get("result") or {}).get("configOptions") or [] if isinstance(x, dict)}
        alt = lambda x: x if isinstance(x, (tuple, list)) else None   # 一组里任一个在就行（deps.json 里写成数组，代码里给元组）
        miss = [x[0] if alt(x) else x for x in need if not ((any(y in got for y in x)) if alt(x) else x in got)]
        why = T('ACP 会话的选项里没有：') + T('、').join(miss)   # 缺的选项是 deps.json 里写的那些：可以进议题
        return (False, why, why) if miss else (True, "", "")
    finally:
        timer.cancel()
        try: p.stdin.close()
        except OSError: pass
        try: p.terminate(); p.wait(10)
        except Exception: p.kill()
        p.stdout.close()
        rm_tmp(cwd)


# ---------- 隔离装新版、自测、过了才换 ----------
def iso_dir(name, v): return updates.claude_dir(v) if name == "claude" and updates else os.path.join(ISO_BASE, name, v)


def exe(prog): return agent_adapters()._exe(prog)


def fetch_isolated(name, want, lang="zh"):
    """把 want 这一版装进它自己的目录（deps.json 这一项的 isolated；裁定 3 的实测，2026-12-08）。返回 (这一版的程序怎么起, 实际版本, 说明)，没装成前两项是空。
    装的过程中在用的那一份、主人终端里的那一份都不动（约定 4）：先装进暂存目录，读出版本号才整个换成正式的版本目录，没装成只在暂存目录里。
    官方脚本只认单独给的 HOME（Devin 再给 XDG_DATA_HOME）、固定装最新版，Devin 末尾的 setup 在没登录的 HOME 里退出码是 1：退出码不作数，只看装出来的程序读出的版本号。
    这一版的目录已经在（手动重试同一版）：目录被还没结束的任务钉住、在用的、上一版、查不了，就不重装（说清等任务跑完再试）；没被钉住的照旧重装——
    新的先装进暂存目录，旧的挪开、新的换上正式的名字，换上了才删旧的。"""
    iso = (entries().get(name) or {}).get("isolated") or {}
    base = os.path.dirname(iso_dir(name, "0"))
    os.makedirs(base, exist_ok=True)
    shared = shared_hold()   # 共用这个版本目录的实例不止一个：下面删目录的两处（清暂存目录、同版重装时换掉旧目录）都不做——别的实例可能正在装、正在用
    if not shared:
        for x in os.listdir(base):   # 上次装到一半服务停了留下的暂存目录（暂存的、重装时挪开的旧的）：只有本实例在装（rolling 标记），这里清掉是安全的
            if x.startswith(".stage-") or re.fullmatch(r"\d+\.\d+\.\d+\.old-[0-9a-f]+", x): fsio.rmdir_under(os.path.join(base, x), base, "leftover staging directory")
    root = tempfile.mkdtemp(prefix=".stage-", dir=base)
    try:
        if iso.get("npm"):
            npm = exe("npm")
            if not npm: return [], "", tr("agents.roll.no_npm", lang)
            src = os.path.join(root, "pkg")
            rc, out = run([npm, "install", "--no-audit", "--no-fund", "--registry", updates.REG if updates else "https://registry.npmjs.org", "--prefix", src, f"{iso['npm']}@{want}"], 900)
            if rc: return [], "", tail_text(out, 300)
            arg = prog_argv(os.path.join(src, *iso["bin"]))   # 装完读版本号用；换不成正式目录就留到下面一起报
            if not arg: return [], "", tail_text(out, 300)
        elif iso.get("script"):
            home = os.path.join(root, "home"); os.makedirs(home)
            env = {k: os.environ.get(k, "") for k in ("PATH", "LANG")}
            env.update(HOME=home, TERM="dumb")
            if iso.get("xdg"): env["XDG_DATA_HOME"] = os.path.join(root, ".local", "share")   # 暂存目录的 .local/share 就是安装根（deps.json 的 bin 从这里数）
            try:
                with urllib.request.urlopen(urllib.request.Request(iso["script"], headers={"User-Agent": "agent-update"}), timeout=30) as r: script = r.read(1 << 20)
            except OSError as e: return [], "", f"{type(e).__name__}: {e}"[:200]
            src = root if iso.get("xdg") else os.path.join(root, "pkg")   # 暂存目录就是官方脚本的安装根（它自己往里建版本目录）
            rc, out, err, timed = run_group([exe("bash"), "-s", "--"] + ([iso["dir_arg"], src] if iso.get("dir_arg") else []), script, 900, root, env)
            if timed: return [], "", tr("agents.roll.install_timeout", lang)
            arg = prog_argv(os.path.join(src, *iso["bin"]))
            if not arg: return [], "", tail_text(out, err, 300)
        else: return [], "", tr("agents.roll.no_method", lang)
        rc, out = run(arg + ["--version"], 60)
        got = "" if rc else ver(out)
        if not got: return [], "", tr("agents.probe.version_unreadable", lang, tail=tail_text(out))
        d = iso_dir(name, got)
        if os.path.lexists(d):   # 手动重试同一版：这一版的目录已经在。被还没结束的任务钉住、在用的、上一版、查不了，都不动它——删了、换了，钉着它的任务下一轮就不是开工时那一份了
            lv = live(name)
            keep = held_dirs(name, lv)
            if shared: return [], "", tr("agents.roll.retry_shared", lang, v=got)   # 别的实例在用哪一版、它的任务钉着哪一版这里查不到：拿不准就不换这个目录
            held = pinned_dirs([d])
            if held is None: return [], "", tr("agents.roll.retry_unknown", lang, v=got, why=pins_broken())   # 查不全（有任务记录读不了）：拿不准就不换，说清原因
            if d in keep or d in held: return [], "", tr("agents.roll.retry_held", lang, v=got)
        fsio.rmdir_under(os.path.join(root, "home"), root, "installer home")
        aside = ""   # 重装：旧的先挪开，新的换上正式的名字，换上了才删旧的（没换上把旧的挪回来）。不先删再装
        if os.path.lexists(d):
            aside = f"{d}.old-{secrets.token_hex(4)}"; os.rename(d, aside)
        try: os.replace(src, d)
        except OSError as e:
            if aside: os.rename(aside, d)
            return [], "", f"{type(e).__name__}: {e}"[:200]
        if aside: fsio.rmdir_under(aside, base, "replaced version directory")
        return [os.path.join(d, *iso["bin"])], got, ""
    finally: fsio.rmdir_under(root, base, "staging directory")


def drop_ready(name, rdy=None):
    """丢掉“已装好待切换”的那一版（又出了更高的版本、Yonty Bot 升过级、主人 skip 了这一版，或者装好的那一份已经不在了）：记录删掉，独立目录里的版本目录也删掉。
    它从没换上过，本不该有任务钉着；删之前照清理旧版的规矩再核一遍（pinned_dirs）：在用的、上一版、被还没结束的任务钉住的、查不了的都不删。
    Claude Code 的目录一并删：updates.py 只按在用的和上一版留，待切换的不在其中，不删就会一代代积累。"""
    rdy = rdy if rdy is not None else (state()["agents"].get(name) or {}).get("ready") or {}
    if not rdy: return
    state()   # 版本记录读不出来就不删（RecordBroken）：note 下面也会拦，这里先拦下，记录不动
    note(name, ready=None)
    d, lv = ver_dir(name, rdy), live(name)
    if not d: return   # 记录里的程序路径对不上任何一处版本目录：拿不准目录在哪，不删
    if shared_hold(): return   # 共用这个版本目录的实例不止一个：别的实例可能正在用它，不删（同 prune）
    keep = held_dirs(name, lv)
    if name == "claude":
        if not updates: return   # Claude Code 的目录归 updates.py 管：没接上就不动
        s = updates.state(); keep |= {updates.ver_dir(x) for x in (s.get("claude_bin"), s.get("claude_prev")) if x}   # claude_bin、claude_prev 是 …/<版本>/node_modules/.bin
    held = pinned_dirs([d])
    if d not in keep and held is not None and d not in held: fsio.rmdir_under(d, os.path.dirname(iso_dir(name, "0")), "ready version directory")


_TASKS = None


def tasks_mod():
    """按路径加载同目录的 tasks.py（服务里一个进程可能有几份实例，不能靠 sys.modules）。只在服务没给 service_pins 时用（自己读任务记录）。"""
    global _TASKS
    if _TASKS is None:
        spec = importlib.util.spec_from_file_location("yb_tasks_pins_" + str(abs(hash(ROOT))), os.path.join(ROOT, "tasks.py"))
        _TASKS = importlib.util.module_from_spec(spec); spec.loader.exec_module(_TASKS)
    return _TASKS


def task_pins():
    """还没结束的任务（等批、排队、在跑、等待）开工时记下的程序路径（任务记录的 prog）：这些任务后面每一轮（续跑）还用那一份，清理旧版目录时不能删。
    服务给了查的函数（service_pins）就用它；没给（不在 bridge 里：单独装的模块、工具）就自己按路径读任务记录，口径同 bridge_watch.agents_pins——
    不靠 bridge 那一行接线才查得了，待切换的旧目录才不会因为“查不了”永远不删。返回 (路径, 查不了的原因)：查不了就是查不了，调用方按“都有任务钉着”处理。
    有一份任务记录读不出来（all_tasks(strict=True) 抛 UnreadableTask）也算查不了：那个任务可能正钉着一版，只是查不到——不当成没人钉。"""
    try:
        if service_pins is not None: return [p for p in service_pins() if isinstance(p, str) and p], ""
        tk = tasks_mod()
        if not tk.T.get("enabled"): return [], ""   # 没开任务：没有任务钉着（agents_pins 同一口径）
        return [t["prog"]["path"] for t in tk.all_tasks(strict=True) if t.get("status") in tk.ACTIVE + ("pending",)
                and isinstance(t.get("prog"), dict) and isinstance(t["prog"].get("path"), str) and t["prog"]["path"]], ""
    except Exception as e:
        log.warning("pinned program paths of unfinished tasks not checked: %s", e)
        return [], f"{type(e).__name__}: {e}"[:200]

def pins_broken():
    """钉住的程序路径为什么查不全（task_pins 的第二项）；查得全是空串。"""
    return task_pins()[1]


def pinned_dirs(dirs):
    """这些版本目录里，程序被还没结束的任务钉住的那几个（按真实路径比：钉住的程序在目录里面就算）。清理旧版时跳过它们，等任务结束了下一次清理再删。
    查不了返回 None：调用方这一轮一个都不删——多留几个目录不碍事，删掉任务下一轮要用的那一个才是事。Claude Code 和别的家同一规矩（updates.use_claude 也经这里）。"""
    pins, why = task_pins()
    if why: return None
    real = [os.path.realpath(d) for d in dirs]
    out = set()
    for p in pins:
        rp = os.path.realpath(p)
        out |= {d for d, rd in zip(dirs, real) if rp == rd or rp.startswith(rd + os.sep)}
    return out

def prune(name, keep=KEEP):
    """独立目录只留最近几版：在用的和上一版总留着（约定 6：上一版的目录留着）；还没结束的任务钉住的那一版也留着，等任务结束了下一次清理再删（pinned_dirs）。
    Claude Code 的目录归 updates.py 管（同一个规矩），这里不动。"""
    if name == "claude": return
    state()   # 版本记录读不出来就不删（RecordBroken）：哪一版在用、哪一版是上一版都拿不准
    if shared_hold(): return   # 共用这个版本目录的实例不止一个：别的实例在用哪一版、它的任务钉着哪一版这里查不到，旧版本这一轮一个都不删（tick 会告诉主人一次）
    lv = live(name)
    hold = held_dirs(name, lv)
    base = os.path.dirname(iso_dir(name, "0"))
    if not os.path.isdir(base): return   # 还没装过：共享目录里没有这一家，没什么可清
    old = [iso_dir(name, x) for x in sorted((x for x in os.listdir(base) if re.fullmatch(r"\d+\.\d+\.\d+", x)), key=tup)[:-keep]]
    pinned = pinned_dirs(old)
    for d in old:
        if pinned is not None and d not in hold and d not in pinned: fsio.rmdir_under(d, base, "old version directory")


def probe_reason(steps, sep="，"):
    """自测里第一个真没过的步骤（没有真没过才退到没做成的）：'步骤，说明'；都过了是空串。"""
    bad = next((s for s in steps if s["ok"] is False), None)
    if bad is None: bad = next((s for s in steps if s["ok"] is not True), None)
    return bad["step"] + (sep + bad["detail"] if bad and bad["detail"] else "") if bad else ""


def running_tasks(name, running, decide=None, lang="zh"):
    """这家名下在跑的任务，换版本之前看（主幕僚裁定：查不了不能当成没有在跑的）。查的函数用调用方给的；没给就用服务自己的那个（service_running）。
    返回 (在跑的任务, 查不了的原因)。原因非空就是查不了（两个函数都没有、查的时候出错）：调用方按有在跑的处理，这次不开始；这里记一条决策日志。"""
    run, why, busy = running if running else service_running, "", []
    if run is None: why = tr("agents.running_unknown.no_check", lang)
    else:
        try: busy = list(run(name))
        except Exception as e:
            log.warning("running tasks of agent %s not checked: %s", name, e); why = f"{type(e).__name__}: {e}"[:200]
    if why and decide: decide(tr("agents.decide.running_unknown", lang), agent=name, why=why)
    return busy, why


def roll(name, agents_conf, running, meta, decide=None, lang="zh", claimed=False, asked=False):
    """独立目录装法的更新闭环（约定 3–7）：装进独立目录 → 对新版跑适配自测（版本号这一步的期望值是发布源给的目标版本 new，不是装完读出来的 got）→ 全过才换
    → 换完经在用的那条路再读一次版本号，不是目标版本就换回上一版。没过就不换：在用的还是旧版，不暂停派活。装和测的过程中这家照常派活（不写 updating）。返回 (成没成, 给主人的文字)。
    换之前先看这家名下有没有在跑的任务（running_tasks）：没拿到 running 就用服务自己查的那个，查不了当作有在跑、这次不换。
    同一家同一时间只装一个（claim）：调用方已经认领过（claimed，tick 和 request_update 先认领再交给后台线程）就不再认；别的入口正装着就回“正在更新”。
    “这一版试过了”在开始安装之前就落盘：装到一半服务停了，这一版也不再自动试第二次。
    推迟的那一版记成 ready（“已装好待切换”：这一版的程序、自测每一步的结果）：下一拍只重查在跑的任务，没有就直接换，不重装、不重跑自测；
    asked：主人发命令要的这一次——没测成也当场说；服务自己试的，同一版连续第 3 次才说，只说这一次。这次没动（没测成、有任务在跑、正在装）时第一项是 None，不是没过。
    又出了更高的版本、Yonty Bot 自己升过级（自测结果是按升级前的代码和 deps.json 测的）、主人 skip 了这一版，或者装好的那一份已经不在了，
    才丢掉它（drop_ready）重装、重测。"""
    ent, lb, conf = entries().get(name) or {}, label(name), (agents_conf or {}).get(name)
    a = state()["agents"].get(name) or {}
    new = a.get("latest") or ""
    def stop(text, ok=None):   # 调用方认领过了，可是这次没开始装（下面哪一条预检没过）：把锁放掉，下一拍、下一次命令还能来
        if claimed: note(name, rolling=None)
        return ok, text
    if not new: return stop(tr("agents.roll.no_latest", lang, label=lb), False)
    old = installed(name, conf)
    if not old: return stop(tr("agents.update.not_installed", lang, label=lb), False)
    busy, unknown = running_tasks(name, running, decide, lang)
    if unknown: return stop(tr("agents.roll.running_unknown", lang, label=lb, name=name))   # 查不了在跑的任务：当作有在跑，这次不换；也不算试过
    if busy: return stop(tr("agents.roll.tasks_running", lang, label=lb, n=len(busy), name=name))   # 有在跑的任务就等它跑完，不中断任务；也不算试过
    if any(x.get("rolling") and time.time() - x["rolling"] < ROLL_S for n, x in state()["agents"].items() if n != name):
        return stop(tr("agents.roll.busy_other", lang))
    if not claimed and not claim(name): return None, tr("agents.roll.busy_self", lang, label=lb, name=name)
    prev, steps, now, done, got, back, wrong, held = live(name), [], old, False, "", False, "", {"n": 0, "unknown": False, "bin": ""}
    def busy_now():   # 切换在用的那一份之前再查一次：有在跑的任务（或查不了）就记下这一步、返回 True；没有返回 False
        busy, unknown = running_tasks(name, running, decide, lang)
        if not (busy or unknown): return False
        held["n"], held["unknown"] = len(busy), bool(unknown)
        steps.append(step_row(tr("agents.step.switch", lang), None, tr("agents.roll.tasks_running", lang, label=lb, n=len(busy), name=name) if busy else tr("agents.roll.running_unknown", lang, label=lb, name=name), False, "", lang, name))
        return True
    bot = (meta or {}).get("version") or ""   # 自测结果是按这一版 Yonty Bot 测的：它自己升过级，待切换的那一版要重测
    rdy, held_back, untested = a.get("ready") or {}, False, {"why": ""}   # held_back：装好了、自测都过，只是切换那一刻不能换；untested：这一次没测成（不算没过）
    try:
        note(name, tried=sorted(set((state()["agents"].get(name) or {}).get("tried") or []) | {new}))
        if rdy.get("v") == new and rdy.get("bin") and rdy.get("bot") == bot and os.path.exists(rdy["bin"]):
            # 已装好待切换（上一拍装好、自测全过，只是切换那一刻这家有任务在跑）：不重装、不重跑自测，只重查在跑的任务，没有就直接换
            steps, got, held["bin"] = list(rdy["steps"]), new, rdy["bin"]
            if not busy_now():
                if name == "claude": ok, text = updates.apply("claude", new, meta, tested=True) if updates else (False, tr("agents.roll.no_method", lang))
                else: note(name, live={"v": got, "bin": rdy["bin"], "prev": prev or None}); ok, text = True, ""
                if ok: now, done = new, True
                else: steps.append(step_row(tr("agents.step.switch", lang), False, text[-300:], public=tr("agents.roll.install_failed_public", lang), lang=lang, name=name))
        else:
            if rdy: drop_ready(name, rdy)   # 又出了更高的版本、Yonty Bot 升过级，或者装好的那一份已经不在了：丢掉待切换的这一版，照常重装、重测
            if name == "claude":
                def pre(argv):   # 新版还在独立目录里时就测，花费小的在前：版本号、--help 参数、护栏自检那一轮（连着核 stream-json 的 init、result、usage 和 --resume）。全过了 updates.py 才往下做缓存检查
                    held["bin"] = argv[0]
                    steps.extend(probe_steps(name, conf, agents_conf, argv=argv, want=new, lang=lang))
                    real_fail = next((s for s in steps if s["ok"] is False), None)
                    not_done = next((s for s in steps if s["ok"] is None), None)
                    if real_fail is None and not_done is not None: raise updates.NotTested(not_done["step"] + T('，') + not_done["detail"])   # 没测成（没登录、额度用完、超时、没调用工具、版本读不出、--help 跑不起来）：不算没过
                    return probe_reason(steps)
                def gate():   # 缓存检查也过了、马上要换：这一刻有在跑的任务就推迟
                    if busy_now(): raise updates.Hold(steps[-1]["detail"])   # 只是这一刻不能换：updates.py 不记成“装过没成”
                try: ok, text = updates.apply("claude", new, meta, pre=pre, gate=gate) if updates else (False, tr("agents.roll.no_method", lang))
                except updates.NotTested as e: untested["why"], ok, text = str(e), False, ""
                # 推迟（gate 抛了 Hold）：装、自测和缓存检查都是过的，只是这一刻不能换——留着的结果下一拍直接用；自测都过、还是没换成的，没过的是缓存检查
                if untested["why"]:   # 没测成只记这一条安装步骤（后面不再插第二条）：自测已经跑起来了（steps 里有记录）安装就是过的；装之前就没下成的记成没装成、带着原因
                    steps.insert(0, step_row(tr("agents.step.install", lang), bool(steps), "" if steps else untested["why"][-300:], public=tr("agents.roll.install_failed_public", lang), lang=lang, name=name))
                else:
                    installed_ok = ok or bool(steps)   # 自测跑起来了，安装就是过的：没过的那一步在 steps 里
                    if not ok and steps and all(s["ok"] is True for s in steps): steps.append(step_row(tr("agents.step.cache", lang), False, text[-300:], public=tr("agents.roll.cache_failed_public", lang), lang=lang, name=name))
                    steps.insert(0, step_row(tr("agents.step.install", lang), installed_ok, "" if installed_ok else text[-300:], public=tr("agents.roll.install_failed_public", lang), lang=lang, name=name))
                if ok: now, got, done = new, new, True
            else:
                argv, got, why = fetch_isolated(name, new, lang)
                steps.append(step_row(tr("agents.step.install", lang), bool(argv), why, public=tr("agents.roll.install_failed_public", lang), lang=lang, name=name))
                if argv:
                    held["bin"] = argv[0]
                    steps.extend(probe_steps(name, conf, agents_conf, argv=argv, want=new, lang=lang))   # 期望值是发布源给的目标版本：装出来读到的不是它，这一步就不过、不换
                    real_fail = next((x for x in steps if x["ok"] is False), None)
                    not_done = next((x for x in steps if x["ok"] is None), None)
                    if real_fail is None and not_done is not None:   # 没有真失败、只是没测成（护栏自检两次测不出来、未配模型、版本读不出、--help 跑不起来）：走 Claude 同一条没测成分支
                        untested["why"] = not_done["step"] + T('，') + not_done["detail"]
                    elif real_fail is None and not_done is None and not busy_now():   # 装和测的这几分钟里这家可能开了工
                        note(name, live={"v": got, "bin": argv[0], "prev": prev or None}); now, done = got, True
        if done:   # 换完经在用的那条路再读一次 --version（约定 6）
            wrong = updates.current("claude") if name == "claude" and updates else installed(name, conf)
            back = wrong != new
            steps.append(step_row(tr("agents.step.verify", lang), not back, tr("agents.probe.version_other", lang, got=wrong or tr("agents.version_unknown", lang), want=new) if back else "", lang=lang, name=name))
        held_back = bool(steps) and steps[-1]["step"] == tr("agents.step.switch", lang) and steps[-1]["ok"] is None
    except Exception as e:
        log.exception("agent roll %s failed", name); steps.append(step_row(tr("agents.step.install", lang), False, f"{type(e).__name__}: {e}"[:200], public=tr("agents.roll.install_failed_public", lang), lang=lang, name=name))
    finally:   # 推迟了就记下“已装好待切换”（ready：这一版的程序、自测每一步的结果），下一拍不重装、不重跑自测；换了、没换成都没这一项
        note(name, rolling=None, ready={"v": new, "bin": held["bin"], "steps": steps[:-1], "bot": bot, "ts": time.time()} if held_back and held["bin"] else None)
    if held_back:   # 装好了、自测都过，只是切换那一刻这家有任务在跑（或者查不了）：不换、不算试过，等它们跑完下一拍再换
        note(name, tried=sorted(set((state()["agents"].get(name) or {}).get("tried") or []) - {new}) or None)
        record(name, old, old, False, steps, "isolated")
        if decide: decide(tr("agents.decide.deferred", lang), agent=name, why=steps[-1]["detail"][:200])
        return None, tr("agents.roll.deferred_unknown" if held["unknown"] else "agents.roll.deferred", lang, label=lb, old=old, new=new, n=held["n"])
    if untested["why"]:   # 没测成（没登录、额度用完、超时、没网、npm 取不到）：不算没过——不记 fail、不算试过，下次每日检查再试；同一版连续 3 次才告诉主人一次。安装那一条已经在上面记好了
        note(name, tried=sorted(set((state()["agents"].get(name) or {}).get("tried") or []) - {new}) or None)
        n = untested_note(name, new, untested["why"])
        record(name, old, old, False, steps, "isolated")
        if decide: decide(tr("agents.decide.untested", lang), agent=name, why=untested["why"][:200])
        return None, tr("agents.roll.untested", lang, label=lb, v=new, n=n, why=untested["why"], old=old) if asked or n == UNTESTED_TELL else ""
    bad = probe_reason(steps)
    record(name, old, got if done and not back else old, done and not back, steps, "isolated")
    if back:   # 换上了，但在用的那条路读出来的不是新版：换回上一版
        rolled = updates.rollback() if name == "claude" and updates else ""
        if name != "claude":
            note(name, live=prev or None); rolled = installed(name, conf) or (prev.get("v") or "")
        note(name, installed=rolled or old, fail=fail_row(steps[-1], new), untested=None)
        return False, tr("agents.roll.verify_failed", lang, label=lb, new=got, got=wrong or tr("agents.version_unknown", lang), old=rolled or old,
                         options=tr("agents.roll.options", lang, name=name))
    if done:
        note(name, installed=now, fail=None, untested=None); prune(name)   # 换上了：ready 在上面 finally 里已经清掉
        if decide: decide(tr("agents.decide.updated", lang), agent=name, why=f"{old} → {now}")
        return True, tr("agents.roll.done", lang, label=lb, old=old, new=now, steps=T('、').join(x["step"] for x in steps))
    bad_row = next((x for x in steps if x["ok"] is False), None)
    if bad_row is None: bad_row = next((x for x in steps if x["ok"] is not True), None)
    note(name, fail=fail_row(bad_row, new, **{"from": old}), untested=None)
    if decide: decide(tr("agents.decide.probe_failed", lang), agent=name, why=bad[:200])
    return False, tr("agents.roll.failed", lang, label=lb, v=new, step=bad.partition("，")[0], detail=bad.partition("，")[2], old=old,
                     options=tr("agents.roll.options", lang, name=name))


def untested_note(name, v, why):
    """记一次“这一版没测成”（原因、时间），返回同一版连续第几次；换了版本从头数。过了、没过了（roll 的 done 和 fail）都清掉。"""
    a = (state()["agents"].get(name) or {}).get("untested") or {}
    n = (a.get("n") or 0) + 1 if a.get("v") == v else 1
    note(name, untested={"v": v, "n": n, "why": why, "ts": time.time()})
    return n


_SWEPT = [""]   # 这个进程做过一次“老的超时记录清掉”以后放着那一版的版本号（没有可清的放一个非空的记号）：只做一次


def clear_suite_timeouts():
    """以前换新版前在源码仓库里跑整套单元测试，超过 40 分钟算没过：记进 fail、tried、failed，同一版不再自动试。整套测试不跑了：
    fail 的说明是这一类（带“操作超过 N 分钟”或英文对应说法，不管几分钟）的，把那一版从 tried 里拿掉、fail 清掉、updates.py 的 failed 里也拿掉，让它能再试。别的失败记录不动。"""
    a = state()["agents"].get("claude") or {}
    f = a.get("fail") or {}
    if not updates or not updates.suite_timeout(str(f.get("detail") or "")): return ""
    note("claude", fail=None, tried=sorted(set(a.get("tried") or []) - {f.get("v")}) or None)
    if updates: updates.unfail("claude", f.get("v"))
    return str(f.get("v") or "")


# ---------- 更新 ----------
def update(name, agents_conf, running, meta, decide=None):
    """一家的一键更新，返回 (成没成, 说明)。只有主人发 /agents update 才到这里。
    Claude Code 不走这里的更新命令，跟服务自动换是同一条路（roll：装进独立目录、测过才换、记下试过哪一版）。
    前提：这家名下没有在跑的任务（running(name) 返回在跑的任务列表）。用官方的更新命令，更新后自检：版本号变了、探针过了；探针不过就暂停这家的派活，并写明哪一步不对。"""
    ent = entries().get(name)
    if blocked(name, agents_conf, conf=(agents_conf or {}).get(name)): return False, tr("agents.policy_blocked", name=name)   # 本机策略禁用：不改它的文件，也不跑它的更新命令
    if not ent or name not in configured(agents_conf): return False, T('没有这个 Agent：{0}（可选：{1}）', name, T('、').join(configured(agents_conf)))
    if name == "claude":
        if not (state()["agents"].get(name) or {}).get("latest") and updates and (v := updates.latest("claude")[0]): note(name, latest=v)
        return roll(name, agents_conf, running, meta, decide, lang=updates.lang() if updates else "zh", asked=True)
    conf, lb = (agents_conf or {}).get(name), ent.get("label") or name
    upd = ent.get("update") or {}
    if not upd: return False, T('{0} {1}，这里不更新。', lb, ent.get('note') or T('没有官方的命令行更新'))
    busy, unknown = running_tasks(name, running, decide)
    if unknown: return False, tr("agents.roll.running_unknown", label=lb, name=name)   # 查不了当作有在跑：不更新
    if busy: return False, T('{0} 名下还有 {1} 个任务在跑（{2}），等它们跑完再发 /agents update {3}。', lb, len(busy), T('、').join(busy[:3]), name)
    old = installed(name, conf)
    if not old: return False, T('{0} 没装好，查不到版本号，这里不更新。', lb)
    new = state()["agents"].get(name, {}).get("latest") or ""
    if new and not newer(new, old): return False, T('{0} {1} 已经是最新。', lb, old)
    gate = updates.busy if updates else threading.Lock()
    if not gate.acquire(blocking=False): return False, T('已经有一个在更新，等它做完。')
    note(name, updating=time.time())
    steps = []
    try:
        rc, out = run(argv0(name, conf) + list(upd.get("argv") or []), int(upd.get("timeout") or 900))
        steps.append({"step": T('更新命令'), "ok": rc == 0, "detail": out.strip()[-300:]})
        now = installed(name, conf)
        steps.append({"step": T('版本号'), "ok": bool(now) and now != old and (not new or not newer(new, now)),
                      "detail": f"{old} → {now or T('读不到')}" + (T('，官方最新 {0}', new) if new and now != new else "")})
        pok, why, ppause = probe(name, conf, agents_conf) if now else (False, T('更新后读不到版本号'), True)
        steps.append({"step": "探针", "ok": pok, "detail": why, "pause": ppause})
    except Exception as e:
        log.exception("agent update %s failed", name); steps.append({"step": T('更新'), "ok": False, "detail": f"{type(e).__name__}: {e}"[:200]})
        now, pok = old, True
    finally:
        gate.release()
    bad = next((s for s in steps if not s["ok"]), None)
    probe_bad = next((s for s in steps if s["step"] == "探针" and not s["ok"]), None)
    record(name, old, now, bad is None, steps)
    if probe_bad and probe_bad.get("pause", True):
        reason = T('更新后自检没过：探针，{0}', probe_bad['detail'])
        note(name, updating=None, installed=now or "", paused=reason + T('；先不派活'))
        msg = T('{0} {1}。这家先暂停派活，任务照现有规则换别家。修好后发 /agents resume {2} 再测一次。', lb, reason, name)
        if decide: decide(T('Agent 更新自检没过'), agent=name, why=reason[:200])
        return False, msg
    note(name, updating=None, paused=None, installed=now)
    if probe_bad:   # 没做护栏自检（例如没配 model）：不能算过，但也不是护栏失效，不暂停
        detail = probe_bad["detail"]
        if bad is not probe_bad:
            return False, T('{0} 没更新成：{1}，{2}。现在还是 {3}，能用。另外{4}。', lb, bad['step'], bad['detail'], now or old, detail)
        return False, T('{0} {1} → {2}，但{3}。版本已经换上；这家先不暂停派活，处理好以后发 /agents resume {4} 再测一次。', lb, old, now, detail, name)
    if bad:   # 探针过了但没更新成（命令失败或版本没变）：老版本还能用，不暂停，只告诉主人
        return False, T('{0} 没更新成：{1}，{2}。现在还是 {3}，能用。', lb, bad['step'], bad['detail'], now or old)
    return True, T('{0} {1} → {2}，自检过了（版本号变了、探针过了）。', lb, old, now)


def resume(name, agents_conf):
    """重新跑一遍探针，过了就解除暂停。"""
    if name not in configured(agents_conf): return False, T('没有这个 Agent：{0}', name)
    ok, why, _pause = probe(name, (agents_conf or {}).get(name), agents_conf)
    if ok: note(name, paused=None, updating=None); return True, T('{0} 探针过了，恢复派活。', label(name))
    return False, T('{0} 探针还是没过：{1}。继续暂停。', label(name), why)


# ---------- 看 ----------
def rows(agents_conf):
    """每家一行数据：给 /agents、/status 和飞书卡片用。只读已存的记录，不查、不跑程序。"""
    d, out = good(), []   # 版本记录读不出来、这个进程也没读过好的：照抛 RecordBroken（不换成空记录）。给主人看的几个入口（list_text、status_line、card_rows）自己先说坏了
    for n in configured(agents_conf):
        a, ent = d["agents"].get(n) or {}, entries()[n]
        cur, new = a.get("installed") or "", a.get("latest") or ""
        # 没查出已装版本、这家在 PATH 里也确实找不到：这一行带上装法（agents.how_to，跟 /model 拒绝时说的是同一句）
        info = agent_adapters().profile(agents_conf or {}, n, probe=False)
        st = info.get("status") or "" if not cur else ""
        out.append({"name": n, "label": ent.get("label") or n, "transport": info.get("transport") or "", "installed": cur, "latest": new, "new": newer(new, cur), "paused": paused_why(n, d),
                    "how": agent_adapters().with_how("", n, st) if st else "",
                    "checked": a.get("checked") or 0, "source": a.get("source") or "", "why": a.get("why") or "",
                    "updatable": bool(ent.get("update")), "note": ent.get("note") or "", "isolated": bool(ent.get("isolated")),
                    "skipped": a.get("skipped") or "" if new and a.get("skipped") == new else "",
                    "ready": a.get("ready") or {}})   # 已装好待切换的那一版（更新闭环推迟了切换）：{v, bin, steps, ts}；没有是 {}
    return out


def status_line(agents_conf, lang=""):
    """/status 里的一行；还没查过就是空串。版本记录坏了（读不出来）这一行就说坏了、在哪、怎么办，别的照旧。"""
    head = T('Agent 程序：')
    if broken := broken_why(): return head + tr("agents.record.broken", lang, path=F, why=broken)
    rs = [r for r in rows(agents_conf) if r["checked"]]
    if not rs: return ""
    def one(r):
        if not r["installed"]: return T('{0} 没装好', r['label']) + r["how"]
        return f"{r['label']} {r['installed']}" + (T('（有新版 {0}）', r['latest']) if r["new"] else "") + (T('（暂停派活）') if r["paused"] else "")
    return head + T('；').join(one(r) for r in rs) + (T('，/agents 看详情') if any(r["new"] or r["paused"] for r in rs) else "")


def list_text(agents_conf, lang=""):
    if broken := broken_why(): return tr("agents.record.broken", lang, path=F, why=broken)
    rs = rows(agents_conf)
    if not any(r["checked"] for r in rs): return T('还没查过 Agent 程序的版本，发 /agents check 现在查。')
    last = state().get("last") or 0
    out = [T('Agent 程序（上次查 {0}）：', tzone.strftime('%m-%d %H:%M', inst_cfg(), last))]
    for r in rs:
        if not r["checked"]: out.append(T('· {0} 还没查', r['label'])); continue
        if not r["installed"]: out.append(T('· {0} 没装好或查不到版本号', r['label']) + r["how"]); continue
        s = f"· {r['label']} {r['installed']}"
        if r.get("transport"): s += T('（') + agents_mod().tr("agents.transport", transport=r["transport"]) + T('）')
        s += (tr("agents.list.new_skipped", lang, new=r["latest"]) if r["skipped"] else tr("agents.list.new_ready", lang, new=r["latest"]) if r.get("ready")
              else tr("agents.list.new_auto", lang, new=r["latest"]) if r["isolated"]
              else T('，有新版 {0}（/agents update {1}）', r['latest'], r['name'])) if r["new"] else T('，已是最新') if r["latest"] else T('，只报已装版本（{0}）', r['source'])
        if r["paused"]: s += T('。暂停派活：{0}', r['paused'])
        out.append(s)
    out.append(T('/agents check｜update 名字｜resume 名字｜drill 名字｜skip 名字｜issue 名字。名字：') + T('、').join(r["name"] for r in rs))
    return "\n".join(out)


def card_rows(agents_conf):
    """飞书卡片用的数据：每家一个 {name, label, text, button}，有新版且能更新的才带 button（按钮点下去调 request_update）。
    版本记录读不出来就不出卡片（空表：没有按钮就不画）：坏了的话文字那边说（/agents 列表、/status）。"""
    if broken_why(): return []
    out = []
    for r in rows(agents_conf):
        txt = f"{r['label']} " + (r["installed"] or (T('没装好') if r["checked"] else T('还没查'))) + (f" → {r['latest']}" if r["new"] else "")
        out.append({"name": r["name"], "label": r["label"], "text": txt + (T('（暂停派活）') if r["paused"] else "") + r.get("how", ""),
                    "button": T('更新') if r["new"] and r["updatable"] and not r["paused"] else ""})
    return out


# ---------- 每天 ----------
def tick(cfg, agents_conf, tell, decide=None, running=None, meta=None, lang="zh"):
    """服务线程每分钟调。一天查一次；有新版给主人发一条，同一个版本只发一次（Claude Code 的提醒由 updates.py 发，这里不重复）。
    写了独立目录装法的（约定 3）：有新版、这家名下没有在跑的任务、同一时间没有别家在换、/updates 没关，服务自己开始换版本，不等主人发命令；
    同一版只自动试一次，/agents skip 过的那一版不再提醒、不再试。
    “没有在跑的任务”要查过才算：没拿到 running 就用服务自己查的那个（running_tasks），查不了当作有在跑、这次不开始，记一条决策日志。"""
    try: state()
    except RecordBroken as e: return broken_tell(tell, lang, e)   # 版本记录坏了：这一拍什么都不做（不查、不换、不删），告诉主人坏了、在哪、怎么办
    shared_note(tell, lang)   # 先于 /updates 开关：共用着 Agent 版本目录的实例每一拍都登记自己（关了自动更新的实例照样有任务钉着某一版），共用着就告诉主人一次
    if not _SWEPT[0]: _SWEPT[0] = clear_suite_timeouts() or "-"   # 新版起来后做一次：老代码“整套测试超时”记下的那一版放回来，让它能再试
    if not cfg.get("enabled", True): return
    if time.time() - (state().get("last") or 0) > 24 * 3600: check(agents_conf, decide)
    d = state(); asks = []
    for r in rows(agents_conf):
        if r["name"] == "claude" or not r["new"] or r["paused"] or r["skipped"]: continue
        if (d["agents"].get(r["name"]) or {}).get("told") != r["latest"]: asks.append(r)
    if asks:
        lines = [T('Agent 程序有新版：')] + [f"· {r['label']} {r['installed']} → {r['latest']}"
                                          + (tr("agents.tick.auto", lang, name=r["name"]) if r["isolated"] else T('，发 /agents update {0} 更新', r['name']) if r["updatable"] else f"，{r['note'] or T('要自己更新')}") for r in asks]
        if tell("\n".join(lines)):
            for r in asks: note(r["name"], told=r["latest"])
    if updates and not updates.state().get("auto", True): return   # /updates off：只提醒，不自动开始
    for r in rows(agents_conf):
        a = d["agents"].get(r["name"]) or {}
        if not r["isolated"] or not r["new"] or r["paused"] or r["skipped"] or r["latest"] in (a.get("tried") or []): continue
        u = a.get("untested") or {}
        if u.get("v") == r["latest"] and (u.get("ts") or 0) >= (d.get("last") or 0): continue   # 这一版这一轮没测成：不算试过，等下次每日检查再试
        busy, unknown = running_tasks(r["name"], running, decide, lang)
        if unknown or busy or any(x.get("rolling") and time.time() - x["rolling"] < ROLL_S for x in d["agents"].values()): continue   # 查不了在跑的任务（没传 running、服务自己的也查不了）：当作有在跑的，这次不开始（roll 里同样处理）
        if not claim(r["name"]): continue   # 主人刚发了命令、或上一次的后台线程还在装：同一家同一时间只装一个
        bg_start(f"yb-bg-agent-roll-{r['name']}", lambda n=r["name"]: roll_and_tell(n, agents_conf, running, meta, tell, decide, lang))
        break   # 同一时间只装一家


def roll_and_tell(name, agents_conf, running, meta, tell, decide=None, lang="zh", asked=False):
    """闭环的结果告诉主人。返回空串的结果（这一版没测成、还没到告诉主人的那次）不说。"""
    text = roll(name, agents_conf, running, meta, decide, lang=lang, claimed=True, asked=asked)[1]
    return tell(text) if text else False


# ---------- skip、issue、drill、升级后自测 ----------
def skip(name, agents_conf, lang="zh"):
    """/agents skip 家（约定 8）：最新那一版先不升——之后不再提醒这一版，也不再自动试这一版。出了更新的版本照常再走一遍。"""
    v = (state()["agents"].get(name) or {}).get("latest") or ""
    if not v or not newer(v, installed(name, (agents_conf or {}).get(name))): return False, tr("agents.skip.none", lang, label=label(name))
    if ((state()["agents"].get(name) or {}).get("ready") or {}).get("v") == v: drop_ready(name)   # 已装好待切换的正是这一版：不再自动换它，装好的那份丢掉
    note(name, skipped=v)
    return True, tr("agents.skip.done", lang, label=label(name), v=v)


def scrub(text, lang="zh"):
    """议题草稿的一格过脱敏兜底（约定 9；说明本来只由写死的句子和安全参数拼），统一用 app/scrub.py 那一份——网址、飞书群和用户的 ID、
    @用户名换成记号，实例目录、家目录换成记号（后面的相对部分照留），别的绝对路径整段换成记号，密钥类的串打码到行尾。
    演练命令那一行不过这里（/agents drill 家 本来就要带斜杠）。"""
    return scrubber.scrub(text, lang, ROOT)


def issue_path(name, v): return os.path.join(ISSUE_DIR, f"{name}-{v}.md")


def issue_repo():
    """议题提交到哪个仓库：updates.issue_repo。没写这个键是本产品的仓库，写了空串是不要仓库（只给草稿）。"""
    return str(((inst_cfg().get("updates") or {}).get("issue_repo", ISSUE_REPO)) or "").strip()


def issue_text(name, fail, meta, lang="zh"):
    """议题草稿的正文（约定 9）：只由这几项拼——哪家程序、从哪版到哪版、系统和架构、哪一步没过、说明、演练命令、Yonty Bot 的版本。
    说明只取没过那一步的 public（写死的句子和安全参数）；老记录没有它、或不像是字符串，就写“原文不进议题”那句。日志、自测输出的原文（detail）不进草稿。"""
    row = lambda k, v: "| " + tr(k, lang) + " | " + scrub(v, lang) + " |"
    # 说明那一格：记录里有 public（数据）就过脱敏兜底；没有就写词表里那句固定的话——它带着命令 /agents drill 家，整句过兜底会把 /agents 当成
    # 一条路径换成记号（同演练命令那一行：写死的命令不过兜底），只把它带进去的家名过一遍
    public = fail.get("public") if isinstance(fail.get("public"), str) and fail.get("public") else None
    detail = scrub(public, lang) if public is not None else tr("agents.issue.detail_hidden", lang, name=scrub(name, lang))
    unknown = tr("agents.version_unknown", lang)   # 记录里的版本号读不出（v、from 是空）：写“版本未知”，不留 ? 占位、不出双空格
    v, frm = fail.get("v") or unknown, fail.get("from") or unknown
    return "\n".join(["# " + tr("agents.issue.title", lang, label=label(name), v=v), "",
                      "| " + tr("agents.issue.head", lang), "| --- | --- |",
                      row("agents.issue.row_program", label(name)), row("agents.issue.row_version", f"{frm} → {v}"),
                      row("agents.issue.row_os", f"{platform.system()} {platform.machine()}"), row("agents.issue.row_step", fail.get("step") or ""),
                      "| " + tr("agents.issue.row_detail", lang) + " | " + detail + " |", "| " + tr("agents.issue.row_drill", lang) + " | " + f"/agents drill {name}" + " |",
                      row("agents.issue.row_bot", agent_adapters()._i18n().version_label(meta, lang=lang))])


def issue_draft(name, meta, lang="zh"):
    """/agents issue 家（约定 9）：按最近一次没过的记录写一份议题草稿，存进实例目录，返回 (有没有, 正文)。不提交：提交只认主人的 send。"""
    fail = (state()["agents"].get(name) or {}).get("fail") or {}
    if not fail: return False, tr("agents.issue.none", lang, label=label(name), name=name)
    text = issue_text(name, fail, meta or {}, lang)
    os.makedirs(ISSUE_DIR, exist_ok=True)
    fsio.write(issue_path(name, fail["v"]), text)
    return True, text


def issue_send(name, lang="zh"):
    """/agents issue 家 send（约定 10）：主人看过草稿、在私聊里回了才到这里，用本机的 gh 把存着的草稿提交到 updates.issue_repo。
    没草稿、没配仓库、gh 没装或没登录：都不提交，说清怎么办。"""
    fail = (state()["agents"].get(name) or {}).get("fail") or {}
    path = issue_path(name, fail.get("v") or "")
    if not fail or not os.path.exists(path): return tr("agents.issue.no_draft", lang, name=name)
    repo = issue_repo()
    if not repo: return tr("agents.issue.no_repo", lang, path=path)
    gh = exe("gh")
    if not gh or run([gh, "auth", "status"], 30)[0]: return tr("agents.issue.gh_missing", lang, path=path)
    rc, out = run([gh, "issue", "create", "--repo", repo, "--title", tr("agents.issue.title", lang, label=label(name), v=fail["v"]), "--body-file", path], 60)
    if rc: return tr("agents.issue.gh_failed", lang, tail=tail_text(out, 300))
    record(name, fail.get("from") or "", fail["v"], True, [], "issue")
    return tr("agents.issue.submitted", lang, url=next((w for w in out.split() if w.startswith("http")), repo))


def step_lines(steps, lang="zh"):
    """自测的每一步一行：过、不过、没做成，后面带说明。"""
    return [tr("agents.drill.ok", lang, step=x["step"]) if x["ok"] is True else tr("agents.drill.not_done", lang, step=x["step"], detail=x["detail"]) if x["ok"] is None
            else tr("agents.drill.fail", lang, step=x["step"], detail=x["detail"]) for x in steps]


def drill(name, agents_conf, meta=None, decide=None, lang="zh"):
    """/agents drill 家（约定 14）：对在用的版本按约定 5 跑一遍适配自测。不装、不换、不改记录里的版本；更新历史里记一条，标明是演练。
    哪一步过、哪一步不过逐条告诉主人；有真没过的记下这一步，照约定 8 给两个选项（只提醒，不暂停派活）。
    没有真没过、只有没做成的，不算适配失败：不写 fail、不给那两个选项，只提示这次没测完。
    只报告每一步自己的过、不过、没做成；哪一步抛了错由外层的 drill_in_background 接住回主人，这里不接。"""
    conf, v = (agents_conf or {}).get(name), installed(name, (agents_conf or {}).get(name))
    steps = probe_steps(name, conf, agents_conf, want=v, lang=lang)
    real_fail = next((x for x in steps if x["ok"] is False), None)
    not_done = next((x for x in steps if x["ok"] is None), None)
    record(name, v, v, real_fail is None and not_done is None, steps, "drill")
    if v:
        text = tr("agents.drill.head", lang, label=label(name), v=v) + "\n" + "\n".join(step_lines(steps, lang))
    else:
        text = tr("agents.drill.head_unknown", lang, label=label(name)) + "\n" + "\n".join(step_lines(steps, lang))
    if real_fail:
        note(name, fail=fail_row(real_fail, v, **{"from": v}))
        if decide: decide(tr("agents.decide.drill_failed", lang), agent=name, why=f"{real_fail['step']}，{real_fail['detail']}"[:200])
        return text + "\n" + tr("agents.drill.failed", lang) + tr("agents.roll.options", lang, name=name)
    if not_done:
        if decide: decide(tr("agents.decide.untested", lang), agent=name, why=f"{not_done['step']}，{not_done['detail']}"[:200])
        return text + "\n" + tr("agents.drill.not_tested", lang, name=name)
    cur_fail = (state()["agents"].get(name) or {}).get("fail") or {}
    if cur_fail.get("v") == v and cur_fail.get("from") == v: note(name, fail=None)   # 同一版本这次演练全过：清掉旧的同一版残留；跨版本升级失败的不误清
    return text


def drill_in_background(name, agents_conf, meta=None, decide=None, lang="zh"):
    """/agents drill 放进后台的那一段：演练里任何一步抛了错，主人照样收到一条“<家> 演练没做完：原因”。
    没有这一层，错就只留在后台线程的标准错误里：主人只看到“在演练”，之后没有下文（Pi 的护栏自检崩在这一步过）。不装、不换、不改记录，跟演练一样。"""
    try: return drill(name, agents_conf, meta, decide, lang)
    except Exception as e:
        why = f"{type(e).__name__}: {e}"[:200]
        log.warning("agent drill %s did not finish: %s", name, why)
        return tr("agents.drill.crashed", lang, label=label(name), why=why)


def after_upgrade(agents_conf, version, tell, decide=None, lang="zh"):
    """/upgrade 升完、新服务起来以后（约定 13）：对每家装了的家按约定 5 对在用的版本跑一遍适配自测，结果告诉主人。只报告，不换、不暂停。
    真没过才写 fail 并给两个选项；只有没做成的算没测完，不算适配失败，不写 fail、不给那两个选项；全过时清掉同一版本残留的 fail。"""
    lines = []
    for n in configured(agents_conf):
        conf, v = (agents_conf or {}).get(n), installed(n, (agents_conf or {}).get(n))
        steps = probe_steps(n, conf, agents_conf, want=v, lang=lang)
        real_fail = next((x for x in steps if x["ok"] is False), None)
        not_done = next((x for x in steps if x["ok"] is None), None)
        record(n, v, v, real_fail is None and not_done is None, steps, "after-upgrade")
        lines.append(tr("agents.after_upgrade.line", lang, label=label(n), result="\n".join("  " + x for x in step_lines(steps, lang))))
        if real_fail:
            note(n, fail=fail_row(real_fail, v, **{"from": v}))
            lines.append(tr("agents.roll.options", lang, name=n))
        elif not_done:
            lines.append(tr("agents.drill.not_tested", lang, name=n))
        else:
            cur_fail = (state()["agents"].get(n) or {}).get("fail") or {}
            if cur_fail.get("v") == v and cur_fail.get("from") == v: note(n, fail=None)   # 同一版本这次全过：清掉旧的同一版残留；跨版本升级失败的不误清
    if decide: decide(tr("agents.decide.after_upgrade", lang), why=version)
    return tell(tr("agents.after_upgrade.head", lang, v=version) + "\n" + "\n".join(lines))


def command(text, agents_conf, owner, running, meta, tell, decide=None, tasks_conf=None, lang="zh"):
    """/agents …：不带参数列出；check 现在查；update 名字、resume 名字只有主人能用，耗时的放到后台做，做完再说。
    版本记录坏了（RecordBroken）：哪个命令都不做，回话就是“坏了、在哪、怎么办”。"""
    if broken := broken_why(): return tr("agents.record.broken", lang, path=F, why=broken)   # 先说清楚再决定放不放后台：check 是放后台的，坏文件在后台才读到就只剩一条日志
    try: return _command(text, agents_conf, owner, running, meta, tell, decide, tasks_conf, lang)
    except RecordBroken as e: return tr("agents.record.broken", lang, path=F, why=e)


def _command(text, agents_conf, owner, running, meta, tell, decide=None, tasks_conf=None, lang="zh"):
    a = text.split()[1:]
    aa = agent_adapters()
    if not a:
        return aa.default_line(tasks_conf or {}, lang=lang) + "\n" + list_text(agents_conf)
    names = configured(agents_conf)
    def bg(f): bg_start("yb-bg-agent-updates-check", lambda: tell(f()))
    if a[0] in ("models", "refresh", "default", "use"):
        if not owner: return T('/agents {0} 只有主人能用。', a[0])
        if a[0] == "models" and len(a) in (1, 2): return aa.models_text(agents_conf or {}, a[1] if len(a) == 2 else "")
        if a[0] == "refresh" and len(a) == 1: return aa.refresh_models(agents_conf or {})
        if a[0] == "default" and len(a) in (3, 4): return aa.set_default(agents_conf or {}, a[1], a[2], a[3] if len(a) == 4 else "")
        if a[0] == "use" and len(a) == 2:
            _ok, msg = aa.set_owner_default(tasks_conf or {}, a[1])
            return msg
        return aa.tr("agents.models_usage")
    if (a[0] not in ("check", "update", "resume", "skip", "issue", "drill") or (a[0] not in ("check", "issue") and (len(a) != 2 or a[1] not in names))
            or (a[0] == "check" and len(a) != 1) or (a[0] == "issue" and (len(a) not in (2, 3) or a[1] not in names or (len(a) == 3 and a[2] != "send")))):
        return aa.tr("agents.command_usage", names=T('、').join(names))
    if not owner: return T('/agents {0} 只有主人能用。', a[0])
    if a[0] == "check": bg(lambda: (check(agents_conf, decide), list_text(agents_conf))[1]); return T('在查。')
    n = a[1]
    if a[0] == "resume": return resume(n, agents_conf)[1]
    if a[0] == "skip": return skip(n, agents_conf, lang)[1]
    if a[0] == "drill":
        bg(lambda: drill_in_background(n, agents_conf, meta, decide, lang)); return tr("agents.drill.started", lang, label=label(n))
    if a[0] == "issue":
        if len(a) == 3: return issue_send(n, lang)
        ok, text = issue_draft(n, meta, lang)
        return text + "\n\n" + (tr("agents.issue.no_repo_draft", lang) if not issue_repo() else tr("agents.issue.confirm", lang, name=n, repo=issue_repo())) if ok else text
    ok, why = request_update(n, agents_conf, running, meta, tell, decide, lang=lang)
    return why


def request_update(name, agents_conf, running, meta, tell, decide=None, lang="zh"):
    """更新入口，斜杠命令和飞书卡片的按钮共用：先同步查得了的条件，过了就放到后台装，做完用 tell 报结果。返回 (开始了没有, 回话)。
    版本记录坏了（RecordBroken）：不开始，回话就是“坏了、在哪、怎么办”。"""
    try: return _request_update(name, agents_conf, running, meta, tell, decide, lang)
    except RecordBroken as e: return False, tr("agents.record.broken", lang, path=F, why=e)


def _request_update(name, agents_conf, running, meta, tell, decide=None, lang="zh"):
    ent = entries().get(name) or {}
    if not ent.get("update"): return False, T('{0} {1}，这里不更新。', ent.get('label') or name, ent.get('note') or T('没有官方的命令行更新'))
    busy, unknown = running_tasks(name, running, decide, lang)
    if unknown: return False, tr("agents.roll.running_unknown", lang, label=ent.get("label") or name, name=name)   # 查不了当作有在跑：不开始
    if busy: return False, T('{0} 名下还有 {1} 个任务在跑（{2}），等它们跑完再发 /agents update {3}。', ent.get('label') or name, len(busy), T('、').join(busy[:3]), name)
    if ent.get("isolated"):   # 写了独立目录装法的走闭环（约定 3：主人点名和服务自动开始是同一条路）
        shared_note(tell, lang)   # 换完要清理旧版本：共用着目录就不清，说一次（tick 还没说到时命令先说）
        if not claim(name): return False, tr("agents.roll.busy_self", lang, label=ent.get("label") or name, name=name)   # 服务已经自己开始了、或上一次的命令还在装
        try: bg_start(f"yb-bg-agent-update-{name}", lambda: roll_and_tell(name, agents_conf, running, meta, tell, decide, lang, asked=True))
        except Exception: note(name, rolling=None); raise
        return True, tr("agents.roll.started", lang, label=ent.get("label") or name, version=state()["agents"].get(name, {}).get("latest") or "")
    bg_start(f"yb-bg-agent-update-{name}", lambda: tell((T('更新好了：') if (r := update(name, agents_conf, running, meta, decide))[0] else T('没更新成：')) + r[1]))
    return True, T('开始更新 {0}', ent.get('label') or name) + "。"
