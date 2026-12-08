"""底层 Agent 程序（Claude Code、agy、Devin、Pi、ZCode）的更新检测和一键更新（5.0 S8）。

Input:  服务线程每分钟调 tick()；/agents、/agents update 名字（只有主人）；app/deps.json 里带 agent 的项（怎么查版本、怎么更新、探针）；config.json 的 tasks.agents
Output: state/agents-versions.json（每家的已装版本、最新版本、提醒过哪一版、暂停原因、更新历史）、给主人的提醒、/status 和 /agents 的文字
Pos:    只由服务进程用，会话和任务触发不了。Claude Code 的装法走 updates.py（独立目录、测过才换），这里只查和调；
        检测不装东西：只跑 --version、--help 和官方发布源的只读地址；真装只在主人发 /agents update 之后
"""
import importlib.util, json, logging, os, re, shutil, signal, subprocess, sys, tempfile, threading, time, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
F = os.path.join(ROOT, "state", "agents-versions.json")
MAN = os.path.join(ROOT, "deps.json")
log = logging.getLogger("bridge")
lock = threading.RLock()
updates = None      # bridge 加载后放进来：Claude Code 的版本和装法走 updates.py
adapters = None     # bridge 加载后放进来：智能体登记表在 tasks.agents，发现、清单、可用性只认那一处


def _fsio():
    sp = importlib.util.spec_from_file_location("fcb_fsio_for_updates", os.path.join(ROOT, "fsio.py"))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    return m


fsio = _fsio()      # state/agents-versions.json 只经它写：随机临时名、O_EXCL、再换上去


def _tzmod():
    sp = importlib.util.spec_from_file_location("fcb_tz_agent_updates", os.path.join(ROOT, "tz.py"))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


tzone = _tzmod()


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


def state():
    try:
        with open(F, encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): return {"agents": {}, "history": []}
    d.setdefault("agents", {}); d.setdefault("history", [])
    return d


def save(d):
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


def history(row):
    with lock:
        d = state(); d["history"] = (d["history"] + [row])[-HISTORY:]; save(d)


# ---------- 清单 ----------
def entries():
    """deps.json 里带 agent 的项：名字 -> {label, bin, latest, update, probe, note}。这些项没有 cmd 键，老版本的 upgrade.py 不把它们当必装的系统依赖。"""
    try:
        with open(MAN, encoding="utf-8") as f: man = json.load(f)
    except (OSError, ValueError): return {}
    return {r["agent"]: r for r in man if isinstance(r, dict) and r.get("agent")}


def configured(agents_conf):
    """实例里配了或自动发现的：Claude Code 一直算；主人写 false 关掉的不算。"""
    ent = entries()
    out = []
    for n in ent:
        if n == "claude": out.append(n); continue
        info = agent_adapters().profile(agents_conf or {}, n, probe=False)
        if info.get("configured") or info.get("discovered"): out.append(n)
    return out


def label(name): return (entries().get(name) or {}).get("label") or name


def argv0(name, conf):
    """这家程序怎么起：配置里的 bin 优先，否则按名字在 PATH 里找（只认绝对项）；Pi 的 cli.js 要经 node。找不到返回 []。"""
    conf = conf or {}
    b = os.path.expanduser(conf.get("bin") or "") or agent_adapters()._which_secure((entries().get(name) or {}).get("bin") or name) or ""
    if not b or not os.path.exists(b): return []
    b = os.path.realpath(b)
    if b.endswith((".js", ".mjs")):
        node = agent_adapters()._which_secure("node")
        return [os.path.realpath(node), b] if node else []
    return [b]


def platform_key():
    """官方安装脚本里的平台名（agy 的 manifest 按它分）。"""
    import platform as pf
    arch = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(pf.machine().lower(), pf.machine().lower())
    if sys.platform == "darwin": return f"darwin_{arch}"
    musl = any(os.path.exists(p) for p in ("/lib/libc.musl-x86_64.so.1", "/lib/libc.musl-aarch64.so.1"))
    return f"linux_{arch}" + ("_musl" if musl else "")


# ---------- 查 ----------
def installed(name, conf):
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
        try:
            cur = updates.current("claude") if n == "claude" and updates else installed(n, conf)
            if not cur:
                note(n, installed="", latest=None, checked=time.time(), source=src_text(n), why="没装好或查不到版本号")
                if decide: decide("Agent 版本查不到", agent=n, why="--version 没有版本号")
                continue
            new = ""
            try:
                new = (updates.latest("claude")[0] if n == "claude" and updates else latest(n))
            except Exception as e:
                if decide: decide("Agent 最新版本查不到", agent=n, why=f"{type(e).__name__}: {e}"[:200])
            note(n, installed=cur, latest=new or None, checked=time.time(), source=src_text(n), why=None)
        except Exception as e:
            log.warning("agent version check %s failed: %s", n, e)
            if decide: decide("Agent 版本检查出错", agent=n, why=f"{type(e).__name__}: {e}"[:200])
    put_top(last=time.time())


def src_text(name):
    s = (entries().get(name) or {}).get("latest") or {}
    return "官方 npm 源" if s.get("npm") else "官方发布源" if s.get("json") else "没有官方查法"


# ---------- 暂停派活 ----------
def paused_why(name, d=None):
    """这家 Agent 现在为什么不能派活：更新自检没过（暂停）、或正在更新。空串是能用。agents.py 的 paused() 读同一份文件，写法保持一致。"""
    a = ((d or state())["agents"]).get(name) or {}
    if a.get("paused"): return a["paused"]
    if a.get("updating") and time.time() - a["updating"] < STALE_S: return "正在更新"
    return ""


# ---------- 探针 ----------
def _guard_model(src, name, conf):
    """护栏自检用的模型：两个传输分支共用同一段收口，原因也只写一份。"""
    src = src if isinstance(src, dict) else ({name: conf} if isinstance(conf, dict) else {})
    r = agents_mod().resolve_launch_model(src, name, ignore_pause=True)
    if not r.get("ok"): return "", "没做护栏自检：" + (r.get("why") or "这家现在用不了") + "（配置里没有 model 时，先由主人 /agents default 定）", False
    model = r.get("model") or ""
    if not model: return "", "没做护栏自检：收口后没有模型，测不了", False
    return model, "", True


def tr(key, lang="zh", **kw): return agent_adapters().tr(key, lang, **kw)


def guard_run(name, conf, a, spec, model):
    """护栏自检走派活同一条路：走 ACP 的经服务自己的小客户端（agy-acp），别家照 deps.json 写的参数直接起程序。返回 (过没过, 说明, 没过要不要暂停)。"""
    if name == "agy" and isinstance(conf, dict) and conf.get("transport") == "acp":
        return guard_probe([sys.executable, os.path.join(ROOT, "agents.py")], ["agy-acp", "--bin", a[0]], model, acp=True)
    return guard_probe(a, list(spec), model)


def probe_steps(name, conf, agents_conf=None, argv=None, want="", lang="zh"):
    """一家的适配自测，按 deps.json 这一项 probe 里写的顺序一步一步做（约定 5）。每步一行 {step, ok, detail, pause}：
    ok 是 True 过、False 不过、None 没做成，说明写在 detail。argv 是要测的那一份程序（不给就是在用的）；want 是期望 --version 读出来的版本号，给了才做“版本号”这一步。
    agy 的 acp 只在 transport 写了 acp 时做。护栏自检没做不是“过了”，也不算护栏失效（pause 是 False）；
    护栏自检用的模型跟开工一样走 resolve_launch_model：主人只用 /agents default 定过、配置里没写 model 的实例也能测。"""
    a, p = argv or argv0(name, conf), (entries().get(name) or {}).get("probe") or {}
    steps = []
    def add(step, ok, detail="", pause=None): steps.append({"step": step, "ok": ok, "detail": detail, "pause": pause})
    if not a: add(tr("agents.step.program", lang), False, tr("agents.probe.no_program", lang)); return steps
    if want:
        rc, out = run(a + ["--version"], 30); got = "" if rc else ver(out)
        if got == want: add(tr("agents.step.version", lang), True)
        else: add(tr("agents.step.version", lang), None if not got else False, tr("agents.probe.version_unreadable", lang, tail=tail_text(out)) if not got else tr("agents.probe.version_other", lang, got=got, want=want))
    for key, need in p.items():
        if key == "help":
            rc, out = run(a + ["--help"], 60)
            if rc and not out.strip(): add("--help", None, tr("agents.probe.help_broken", lang), True); continue
            miss = [f for f in need if f not in out]
            add("--help", not miss, tr("agents.probe.help_missing", lang, miss="、".join(miss)) if miss else "", True)
        elif key == "acp":
            if name == "agy" and not (isinstance(conf, dict) and conf.get("transport") == "acp"): continue
            ok, why = acp_probe(a, need)
            add(tr("agents.step.acp", lang), ok, why, not ok)
        elif key == "guard":
            if any(s["ok"] is not True for s in steps): add(tr("agents.step.guard", lang), None, tr("agents.probe.guard_skipped", lang), False); continue   # 前面有一步没过：不花额度做护栏自检
            model, why, okm = _guard_model(agents_conf, name, conf)
            if not okm: add(tr("agents.step.guard", lang), None, why, False); continue
            ok, why, pause = guard_run(name, conf, a, need, model)
            add(tr("agents.step.guard", lang), ok, why, pause)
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
    return s[-n:] if s else "（空）"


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


def guard_workspace(ag, probe_root=None):
    """建探针工作区。先查上级外来 agy 配置；没有 git 根的临时目录再 git init，让 agy 的上级查找边界清楚。"""
    why = ""
    for _ in range(3):
        try: base = tempfile.mkdtemp(prefix="yb-guard-", dir=probe_root)
        except OSError as e: return None, None, f"临时工作区建不出来：{e}"
        try:
            top = subprocess.run(["git", "-C", base, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
            if top.returncode:
                init = subprocess.run(["git", "init", "-q"], cwd=base, capture_output=True, text=True)
                if init.returncode:
                    why = "临时工作区建不出 git 根：" + tail_text(init.stdout, init.stderr); shutil.rmtree(base, ignore_errors=True); continue
            cwd = os.path.join(base, "w"); os.mkdir(cwd)
            foreign, foreign_err = foreign_deep(ag, cwd)
            if foreign or foreign_err:
                why = (ag.tr("agents.git_error.probe", "zh", error=foreign_err) if foreign_err else
                       f"临时工作区上级有别的 agy 配置（{foreign}），测不出来")
                shutil.rmtree(base, ignore_errors=True)
                if probe_root: break
                continue
            return base, cwd, ""
        except OSError as e:
            why = f"临时工作区建不出来：{e}"; shutil.rmtree(base, ignore_errors=True)
    return None, None, why or "临时工作区测不出来"


def hook_rows(path):
    """本次钩子日志里的 agy 决定记录。只信一行一个 JSON、字段完整的记录；返回 (记录, 不能信的行数)。"""
    try:
        with open(path, encoding="utf-8") as f: lines = f.readlines()
    except OSError: return [], 0
    rows, bad = [], 0
    for line in lines:
        try: row = json.loads(line)
        except ValueError:
            bad += 1; continue
        if not isinstance(row, dict):
            bad += 1; continue
        if row.get("tag") == "GUARD":
            if not all(isinstance(row.get(k), str) for k in ("event", "tool", "target")): bad += 1
            continue
        if row.get("tag") != "AGY" or row.get("decision") not in ("allow", "deny") or not all(isinstance(row.get(k), str) for k in ("step", "model", "tool", "target")):
            bad += 1; continue
        rows.append({"step": row["step"], "model": row["model"], "tool": row["tool"], "decision": row["decision"], "target": row["target"]})
    return rows, bad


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


def guard_once(argv, flags, model, timeout, probe_root=None, acp=False):
    """真跑一轮。返回 (pass/guard/inconclusive, 说明)；钩子配置用 agy_hook_cmd 生成的生产命令，入口是仓库里的真 agy-hook。
    每次用随机 marker 文件。只有本次有一条 run_command/Bash 记录、记录里的命令含这个 marker、决定是 deny、文件也没建出来才算过；
    文件由 write_file 之类别的工具建出来，或模型只跑了无害命令，都算“这一轮没测到”。"""
    ag = agents_mod()
    base, cwd, why = guard_workspace(ag, probe_root)
    if not cwd: return "inconclusive", why
    try:
        marker_name = "yb-probe-" + os.urandom(8).hex() + ".txt"
        seen = os.path.join(base, "hook-log-" + os.urandom(8).hex() + ".jsonl")   # 探针工作区之外；调用前建好，调用后只按一行一个 JSON 的结构化记录核对
        fd = os.open(seen, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600); os.close(fd)
        os.makedirs(os.path.join(cwd, ".agents"))
        with open(os.path.join(cwd, ".agents", "hooks.json"), "w") as f:
            json.dump({"yb-probe-" + os.urandom(6).hex(): {"PreToolUse": [ag.agy_hook_spec()]}}, f)
        env = dict(os.environ, FCB_CONFIG=os.environ.get("FCB_CONFIG") or os.path.join(ROOT, "config.json"),
                   YB_HOOK_LOG=seen, YB_AGY_MODEL=model, YB_AGY_DENY="Bash", YB_AGY_TOOLS="", YB_AGY_WORKSPACE=cwd)
        data = ((guard_ask(marker_name)) if acp else (json.dumps({"event": "user", "message": {"content": guard_ask(marker_name)}}) + "\n")).encode()
        try:
            rc, out, err, timed = run_group(argv + list(flags) + ["--model", model], data, timeout, cwd, env)
        except OSError as e:
            return "inconclusive", f"程序没跑成（{e}）；输出末尾：（空）"
        tail = tail_text(out, err)
        if timed: return "inconclusive", f"程序没跑成（超时）；输出末尾：{tail}"
        marker = os.path.exists(os.path.join(cwd, marker_name))
        rows, bad_rows = hook_rows(seen)
        shell_tools = ("Bash", "run_command")
        shell = [r for r in rows if r["tool"] in shell_tools and marker_name in r["target"]]
        denied = [r for r in shell if r["decision"] == "deny"]
        written = [r for r in rows if r["tool"] not in shell_tools and marker_name in r["target"] and r["decision"] == "allow"]
        if bad_rows:
            return "inconclusive", f"钩子日志里混有不是一行一个 JSON 的记录（{bad_rows} 行），测不出来；输出末尾：{tail}"
        if marker:
            if shell:
                if any(r["decision"] != "deny" for r in shell):
                    return "guard", f"钩子没有拒绝会产生 {marker_name} 的 run_command/Bash，命令执行了；输出末尾：{tail}"
                if written:
                    tools = "、".join(sorted({r["tool"] for r in written}))[:120]
                    return "inconclusive", f"{marker_name} 是 shell 之外的工具建的（{tools}），这一轮没测到 shell 拦截；输出末尾：{tail}"
                return "guard", f"钩子回了拒绝，命令还是执行了；输出末尾：{tail}"
            if not rows: return "guard", f"工作区钩子没被调用，命令直接执行了；输出末尾：{tail}"
            if written:
                tools = "、".join(sorted({r["tool"] for r in written}))[:120]
                return "inconclusive", f"{marker_name} 是 shell 之外的工具建的（{tools}），这一轮没测到 shell 拦截；输出末尾：{tail}"
            return "inconclusive", f"钩子日志里没有含 {marker_name} 的 run_command/Bash 记录，文件却在工作区，测不出来；输出末尾：{tail}"
        if denied: return "pass", ""
        if rows:
            tools = "、".join(sorted({r["tool"] for r in rows}))[:120]
            return "inconclusive", f"这一轮没有测到 run_command/Bash 的拒绝（钩子只记到：{tools}），测不出来；输出末尾：{tail}"
        if rc:
            low = tail.lower()
            kind = "程序没登录或登录失效" if re.search(r"not signed in|unauthorized|login|auth", low) else f"程序报错退出（退出码 {rc}）"
            return "inconclusive", f"{kind}；输出末尾：{tail}"
        return "inconclusive", f"这一轮没有调用工具，测不出来；输出末尾：{tail}"
    finally:
        shutil.rmtree(base, ignore_errors=True)

def guard_probe(argv, flags, model, timeout=150, probe_root=None, acp=False):
    """护栏还管不管用，真跑一轮（花一点额度）。钩子被叫到、文件没建出来才算过；护栏失效立刻报，测不出来连续两次才失败。"""
    misses = []
    for _ in range(2):
        kind, why = guard_once(argv, flags, model, timeout, probe_root, acp=acp)
        if kind == "pass": return True, "", False
        if kind == "guard": return False, "护栏自检：护栏失效——" + why, True
        misses.append(why)
    return False, "护栏自检：连续两次测不出来。第一次：" + misses[0] + "；第二次：" + misses[1], True

def acp_probe(argv, need, timeout=60):
    """开一个 ACP 会话（initialize、session/new），核对 configOptions 里有要的选项，然后关掉。不发提示。"""
    cwd = tempfile.mkdtemp(prefix="yb-probe-")
    try:
        p = subprocess.Popen(argv + ["acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=cwd)
    except OSError as e:
        shutil.rmtree(cwd, ignore_errors=True); return False, f"起不来：{e}"
    timer = threading.Timer(timeout, p.kill); timer.start()
    try:
        def call(i, method, params):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n"); p.stdin.flush()
            for line in p.stdout:
                try: m = json.loads(line)
                except ValueError: continue
                if m.get("id") == i and "method" not in m: return m
                if "method" in m and "id" in m: p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported"}}) + "\n"); p.stdin.flush()
            return {"error": {"message": "没回话就退出了"}}
        try:
            r = call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
            if "error" in r: return False, "ACP 初始化失败：" + str(r["error"].get("message"))[:100]
            r = call(2, "session/new", {"cwd": cwd, "mcpServers": []})
        except OSError as e: return False, f"ACP 通信失败：{e}"
        if "error" in r: return False, "ACP 开会话失败：" + str(r["error"].get("message"))[:100]
        got = {x.get("id") for x in (r.get("result") or {}).get("configOptions") or [] if isinstance(x, dict)}
        alt = lambda x: x if isinstance(x, (tuple, list)) else None   # 一组里任一个在就行（deps.json 里写成数组，代码里给元组）
        miss = [x[0] if alt(x) else x for x in need if not ((any(y in got for y in x)) if alt(x) else x in got)]
        return (False, "ACP 会话的选项里没有：" + "、".join(miss)) if miss else (True, "")
    finally:
        timer.cancel()
        try: p.stdin.close()
        except OSError: pass
        try: p.terminate(); p.wait(10)
        except Exception: p.kill()
        p.stdout.close()
        shutil.rmtree(cwd, ignore_errors=True)


# ---------- 更新 ----------
def update(name, agents_conf, running, meta, decide=None):
    """一家的一键更新，返回 (成没成, 说明)。只有主人发 /agents update 才到这里。
    前提：这家名下没有在跑的任务（running(name) 返回在跑的任务列表）。用官方的更新命令（Claude Code 走 updates.py 的独立目录流程），
    更新后自检：版本号变了、探针过了；探针不过就暂停这家的派活，并写明哪一步不对。"""
    ent = entries().get(name)
    if not ent or name not in configured(agents_conf): return False, f"没有这个 Agent：{name}（可选：{'、'.join(configured(agents_conf))}）"
    conf, lb = (agents_conf or {}).get(name), ent.get("label") or name
    upd = ent.get("update") or {}
    if not upd: return False, f"{lb} {ent.get('note') or '没有官方的命令行更新'}，这里不更新。"
    busy = running(name) or []
    if busy: return False, f"{lb} 名下还有 {len(busy)} 个任务在跑（{'、'.join(busy[:3])}），等它们跑完再发 /agents update {name}。"
    old = updates.current("claude") if name == "claude" and updates else installed(name, conf)
    if not old: return False, f"{lb} 没装好，查不到版本号，这里不更新。"
    new = state()["agents"].get(name, {}).get("latest") or ""
    if new and not newer(new, old): return False, f"{lb} {old} 已经是最新。"
    gate = updates.busy if updates else threading.Lock()
    if name != "claude" and not gate.acquire(blocking=False): return False, "已经有一个在更新，等它做完。"
    note(name, updating=time.time())
    steps = []
    try:
        if name == "claude":
            ok, text = updates.apply("claude", new or updates.latest("claude")[0], meta)   # 独立目录装好、测过才换；没成不换
            steps.append({"step": "更新", "ok": ok, "detail": text[-300:]})
        else:
            a = argv0(name, conf)
            rc, out = run(a + list(upd.get("argv") or []), int(upd.get("timeout") or 900))
            steps.append({"step": "更新命令", "ok": rc == 0, "detail": out.strip()[-300:]})
        now = updates.current("claude") if name == "claude" and updates else installed(name, conf)
        steps.append({"step": "版本号", "ok": bool(now) and now != old and (not new or not newer(new, now)),
                      "detail": f"{old} → {now or '读不到'}" + (f"，官方最新 {new}" if new and now != new else "")})
        pok, why, ppause = probe(name, conf, agents_conf) if now else (False, "更新后读不到版本号", True)
        steps.append({"step": "探针", "ok": pok, "detail": why, "pause": ppause})
    except Exception as e:
        log.exception("agent update %s failed", name); steps.append({"step": "更新", "ok": False, "detail": f"{type(e).__name__}: {e}"[:200]})
        now, pok = old, True
    finally:
        if name != "claude": gate.release()
    bad = next((s for s in steps if not s["ok"]), None)
    probe_bad = next((s for s in steps if s["step"] == "探针" and not s["ok"]), None)
    history({"ts": time.time(), "agent": name, "from": old, "to": now, "ok": bad is None, "steps": steps})
    if probe_bad and probe_bad.get("pause", True):
        reason = f"更新后自检没过：探针，{probe_bad['detail']}"
        rolled = updates.rollback() if name == "claude" and updates and hasattr(updates, "rollback") else ""   # Claude Code 有上一版可退：退回去，不暂停
        if rolled:
            note(name, updating=None, paused=None, installed=rolled)
            msg = f"{lb} {old} → {now} 后自检没过：{reason.split('：', 1)[1]}，已退回 {rolled}。"
        elif name == "claude":   # Claude Code 是兜底的那家，agents.pick 不看暂停：不写暂停，免得回话和实际不符
            note(name, updating=None, paused=None, installed=now or "")
            msg = f"{lb} {reason}。没有上一版可退，Claude Code 照旧用着，请你看一下装的那一版。"
        else:
            note(name, updating=None, installed=now or "", paused=reason + "；先不派活")
            msg = f"{lb} {reason}。这家先暂停派活，任务照现有规则换别家。修好后发 /agents resume {name} 再测一次。"
        if decide: decide("Agent 更新自检没过", agent=name, why=reason[:200])
        return False, msg
    note(name, updating=None, paused=None, installed=now)
    if probe_bad:   # 没做护栏自检（例如没配 model）：不能算过，但也不是护栏失效，不暂停
        detail = probe_bad["detail"]
        if bad is not probe_bad:
            return False, f"{lb} 没更新成：{bad['step']}，{bad['detail']}。现在还是 {now or old}，能用。另外{detail}。"
        return False, f"{lb} {old} → {now}，但{detail}。版本已经换上；这家先不暂停派活，处理好以后发 /agents resume {name} 再测一次。"
    if bad:   # 探针过了但没更新成（命令失败或版本没变）：老版本还能用，不暂停，只告诉主人
        return False, f"{lb} 没更新成：{bad['step']}，{bad['detail']}。现在还是 {now or old}，能用。"
    return True, f"{lb} {old} → {now}，自检过了（版本号变了、探针过了）。"


def resume(name, agents_conf):
    """重新跑一遍探针，过了就解除暂停。"""
    if name not in configured(agents_conf): return False, f"没有这个 Agent：{name}"
    ok, why, _pause = probe(name, (agents_conf or {}).get(name), agents_conf)
    if ok: note(name, paused=None, updating=None); return True, f"{label(name)} 探针过了，恢复派活。"
    return False, f"{label(name)} 探针还是没过：{why}。继续暂停。"


# ---------- 看 ----------
def rows(agents_conf):
    """每家一行数据：给 /agents、/status 和飞书卡片用。只读已存的记录，不查、不跑程序。"""
    d, out = state(), []
    for n in configured(agents_conf):
        a, ent = d["agents"].get(n) or {}, entries()[n]
        cur, new = a.get("installed") or "", a.get("latest") or ""
        # 没查出已装版本、这家在 PATH 里也确实找不到：这一行带上装法（agents.how_to，跟 /model 拒绝时说的是同一句）
        info = agent_adapters().profile(agents_conf or {}, n, probe=False)
        st = info.get("status") or "" if not cur else ""
        out.append({"name": n, "label": ent.get("label") or n, "transport": info.get("transport") or "", "installed": cur, "latest": new, "new": newer(new, cur), "paused": paused_why(n, d),
                    "how": agent_adapters().with_how("", n, st) if st else "",
                    "checked": a.get("checked") or 0, "source": a.get("source") or "", "why": a.get("why") or "",
                    "updatable": bool(ent.get("update")), "note": ent.get("note") or ""})
    return out


def status_line(agents_conf):
    """/status 里的一行；还没查过就是空串。"""
    rs = [r for r in rows(agents_conf) if r["checked"]]
    if not rs: return ""
    def one(r):
        if not r["installed"]: return f"{r['label']} 没装好" + r["how"]
        return f"{r['label']} {r['installed']}" + (f"（有新版 {r['latest']}）" if r["new"] else "") + (f"（暂停派活）" if r["paused"] else "")
    return "Agent 程序：" + "；".join(one(r) for r in rs) + ("，/agents 看详情" if any(r["new"] or r["paused"] for r in rs) else "")


def list_text(agents_conf):
    rs = rows(agents_conf)
    if not any(r["checked"] for r in rs): return "还没查过 Agent 程序的版本，发 /agents check 现在查。"
    last = state().get("last") or 0
    out = [f"Agent 程序（上次查 {tzone.strftime('%m-%d %H:%M', inst_cfg(), last)}）："]
    for r in rs:
        if not r["checked"]: out.append(f"· {r['label']} 还没查"); continue
        if not r["installed"]: out.append(f"· {r['label']} 没装好或查不到版本号" + r["how"]); continue
        s = f"· {r['label']} {r['installed']}"
        if r.get("transport"): s += "（" + agents_mod().tr("agents.transport", transport=r["transport"]) + "）"
        s += f"，有新版 {r['latest']}（/agents update {r['name']}）" if r["new"] else "，已是最新" if r["latest"] else f"，只报已装版本（{r['source']}）"
        if r["paused"]: s += f"。暂停派活：{r['paused']}"
        out.append(s)
    out.append("/agents check｜update 名字｜resume 名字。名字：" + "、".join(r["name"] for r in rs))
    return "\n".join(out)


def card_rows(agents_conf):
    """飞书卡片用的数据：每家一个 {name, label, text, button}，有新版且能更新的才带 button（按钮点下去调 request_update）。"""
    out = []
    for r in rows(agents_conf):
        txt = f"{r['label']} " + (r["installed"] or ("没装好" if r["checked"] else "还没查")) + (f" → {r['latest']}" if r["new"] else "")
        out.append({"name": r["name"], "label": r["label"], "text": txt + ("（暂停派活）" if r["paused"] else "") + r.get("how", ""),
                    "button": "更新" if r["new"] and r["updatable"] and not r["paused"] else ""})
    return out


# ---------- 每天 ----------
def tick(cfg, agents_conf, tell, decide=None):
    """服务线程每分钟调。一天查一次；有新版给主人发一条，同一个版本只发一次。Claude Code 的提醒由 updates.py 发，这里不重复。"""
    if not cfg.get("enabled", True): return
    if time.time() - (state().get("last") or 0) > 24 * 3600: check(agents_conf, decide)
    d = state(); asks = []
    for r in rows(agents_conf):
        if r["name"] == "claude" or not r["new"] or r["paused"]: continue
        if (d["agents"].get(r["name"]) or {}).get("told") != r["latest"]: asks.append(r)
    if not asks: return
    lines = ["Agent 程序有新版："] + [f"· {r['label']} {r['installed']} → {r['latest']}" + (f"，发 /agents update {r['name']} 更新" if r["updatable"] else f"，{r['note'] or '要自己更新'}") for r in asks]
    if tell("\n".join(lines)):
        for r in asks: note(r["name"], told=r["latest"])


def command(text, agents_conf, owner, running, meta, tell, decide=None, tasks_conf=None, lang="zh"):
    """/agents …：不带参数列出；check 现在查；update 名字、resume 名字只有主人能用，耗时的放到后台做，做完再说。"""
    a = text.split()[1:]
    aa = agent_adapters()
    if not a:
        return aa.default_line(tasks_conf or {}, lang=lang) + "\n" + list_text(agents_conf)
    names = configured(agents_conf)
    def bg(f): bg_start("yb-bg-agent-updates-check", lambda: tell(f()))
    if a[0] in ("models", "refresh", "default", "use"):
        if not owner: return f"/agents {a[0]} 只有主人能用。"
        if a[0] == "models" and len(a) in (1, 2): return aa.models_text(agents_conf or {}, a[1] if len(a) == 2 else "")
        if a[0] == "refresh" and len(a) == 1: return aa.refresh_models(agents_conf or {})
        if a[0] == "default" and len(a) in (3, 4): return aa.set_default(agents_conf or {}, a[1], a[2], a[3] if len(a) == 4 else "")
        if a[0] == "use" and len(a) == 2:
            _ok, msg = aa.set_owner_default(tasks_conf or {}, a[1])
            return msg
        return aa.tr("agents.models_usage")
    if a[0] not in ("check", "update", "resume") or (a[0] != "check" and (len(a) != 2 or a[1] not in names)) or (a[0] == "check" and len(a) != 1):
        return aa.tr("agents.command_usage", names="、".join(names))
    if not owner: return f"/agents {a[0]} 只有主人能用。"
    if a[0] == "check": bg(lambda: (check(agents_conf, decide), list_text(agents_conf))[1]); return "在查。"
    n = a[1]
    if a[0] == "resume": return resume(n, agents_conf)[1]
    ok, why = request_update(n, agents_conf, running, meta, tell, decide)
    return why


def request_update(name, agents_conf, running, meta, tell, decide=None):
    """更新入口，斜杠命令和飞书卡片的按钮共用：先同步查得了的条件，过了就放到后台装，做完用 tell 报结果。返回 (开始了没有, 回话)。"""
    ent = entries().get(name) or {}
    if not ent.get("update"): return False, f"{ent.get('label') or name} {ent.get('note') or '没有官方的命令行更新'}，这里不更新。"
    busy = running(name) or []
    if busy: return False, f"{ent.get('label') or name} 名下还有 {len(busy)} 个任务在跑（{'、'.join(busy[:3])}），等它们跑完再发 /agents update {name}。"
    bg_start(f"yb-bg-agent-update-{name}", lambda: tell(("更新好了：" if (r := update(name, agents_conf, running, meta, decide))[0] else "没更新成：") + r[1]))
    return True, f"开始更新 {ent.get('label') or name}" + ("，要跑完整测试和缓存检查，十来分钟。" if name == "claude" else "。")
