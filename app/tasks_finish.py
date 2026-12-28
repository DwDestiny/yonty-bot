"""收尾：验证闸门、清理已合并任务的工作树和分支、建草稿合并请求、诊断。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import hashlib, json, logging, os, re, shlex, subprocess, sys, time

tk: object   # tasks.py 加载本模块前放进来
agents, fsio, gate = tk.agents, tk.fsio, tk.gate   # tasks 里一次绑好、不再换的模块

__all__ = ["guard_check", "Verdict", "take_ctl", "run_verify", "_gate_once", "SECRET", "watch_turn", "overdue_open", "gate_text", "merged_why", "cleanup", "mr_cmd", "create_mr", "mr_record_from_text", "mr_scan_wire", "push_scan_wire", "_mr_scan_reqs", "gh_visibility", "refresh_visibility", "gh_slug", "svc_turn", "recent_errors", "diag_text"]


def guard_check(cmd, t):
    """返回拦截原因；放行返回 None。"""
    owner = bool(t["requester"].get("owner"))
    lines = tk.settings_problem_lines()
    if lines: return lines[0]   # 读得出但没有可用 PreToolUse 钩子，同样不能让验证裸跑；说法和 /status、启动体检一致
    try:
        with open(tk.SETTINGS) as f: data = json.load(f)
    except Exception:
        lines = tk.settings_problem_lines()
        return lines[0] if lines else tk.tr("hooksettings.line", path=tk.SETTINGS, problem=tk.tr("hooksettings.problem.unreadable", error="unknown"))
    hooks = data.get("hooks") if isinstance(data, dict) else {}
    groups = hooks.get("PreToolUse") if isinstance(hooks, dict) else []
    if not isinstance(groups, list): groups = []
    o = tk.origin_place(t.get("origin"), t)
    env = tk.hook_env(owner, False, o.get("chat_id", ""), o.get("channel") or tk.DEFAULT_CHANNEL, t["id"])
    data = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": t["worktree"]})
    ran = False
    for g in groups:
        if not isinstance(g, dict) or not tk.hook_matcher_hit(g.get("matcher")): continue
        hs = g.get("hooks")
        if not isinstance(hs, list): continue
        for h in hs:
            if not tk.usable_hook_command(h): continue
            ran = True
            try: r = subprocess.run(h["command"], shell=True, input=data, capture_output=True, text=True, env=env, cwd=tk.ROOT if t.get("clone") or not os.path.isdir(t["worktree"]) else t["worktree"])
            except OSError as e: return tk.tr("verify.hook_spawn_error", error=e)
            if r.returncode == 2: return (r.stderr or T('被护栏拦下')).strip()[-300:]
            if r.returncode:
                detail = (r.stderr or r.stdout or "").strip()[-180:]
                return tk.tr("verify.hook_error", rc=r.returncode, tail=(T('。输出：') + detail) if detail else "")
    if not ran:
        lines = tk.settings_problem_lines()
        return lines[0] if lines else tk.tr("hooksettings.line", path=tk.SETTINGS, problem=tk.tr("hooksettings.problem.no_pre"))
    return None


class Verdict(tuple):
    """验证结果，当 (通过?, 输出末尾) 用；kind 分 ok / fail（真没通过）/ infra（没跑完：超时停了、护栏拦了、沙箱没搭成）；names 是失败的测试。"""
    def __new__(cls, ok, out, kind="", names=()):
        v = super().__new__(cls, (ok, out)); v.kind, v.names = kind or ("ok" if ok else "fail"), tuple(names); return v


def take_ctl(tid):
    """取走上级的处置（bridge 写进 task.json 的 ctl）。"""
    if not (tk.load(tid) or {}).get("ctl"): return None
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        t = tk.load(tid) or {}; c = t.pop("ctl", None)
        if c: fsio.write_json(os.path.join(tk.tdir(tid), "task.json"), t, 1); tk._snap_put(tid, t)   # 巡检正在跑的那一轮也当轮看得到
    return c


def run_verify(t, cmd=None):
    """在工作树里跑验证命令（默认派活定的那条），返回 Verdict。到 verify_timeout_min 没跑完叫上级处置，不直接判死；重测试排队，排队不计时。"""
    tid, main = t["id"], cmd is None
    for _ in range(6):   # 上级让重跑的最多再跑 5 次
        if main: cmd = (tk.load(tid) or {}).get("verify") if _ else t["verify"]   # 重跑时读最新的：上级可能换了命令
        why = tk.guard_check(cmd, t)
        if why: return tk.Verdict(False, T('验证命令被护栏拦下：') + why, "infra")
        box = tk.sandbox(t)   # 定时运行的验证命令跟运行在同一个沙箱里；普通任务是 []
        if box is None: return tk.Verdict(False, tk.tr("tasks.verify_box_failed", who=tk.task_who(t), why=tk.box_why(t)), "infra")   # 按任务类型说：成员任务、定时任务各是各的
        r, log = tk._gate_once(t, cmd, box)
        if r["kind"] != "rerun": break
    else: return tk.Verdict(False, T('重跑了 5 次还没有结果'), "infra")
    names = gate.failed_names(log) if r["kind"] == "fail" else []
    out = gate.tail(log) or T('（没有输出，退出码 {0}）', r['code'])
    if names: out = T('失败的测试：') + T('、').join(names[:15]) + (T(' 等 {0} 个', len(names)) if len(names) > 15 else "") + "\n" + out
    if r["kind"] in ("infra", "gone"):
        slow = sorted(gate.segments(log + ".trace", time.time()), key=lambda x: -x[1])[:3]
        out = r["why"] + ((T('\n耗时最长的几段：') + T('；').join(T('{0} {1} 秒', c, f"{s:.0f}") for c, s in slow)) if slow else "") + T('\n完整输出：{0}\n输出末尾：\n{1}', log, tk.cut(out, 800, True))
    return tk.Verdict(r["kind"] == "ok", out, "infra" if r["kind"] == "gone" else r["kind"], names)


def _gate_once(t, cmd, box):
    tid, sup = t["id"], t.get("exec") != "cloud"   # 云端复跑在 bridge 的轮询里跑，没人能处置，照旧到点停
    n = ((tk.load(tid) or {}).get("gate_n") or 0) + 1
    gd = os.path.join(tk.TASK_ROOT, "gates", str(tid)); os.makedirs(gd, mode=0o700, exist_ok=True)   # 不放 state：那里会话读不到，上级查不了
    log = os.path.join(gd, f"gate-{n}.log")
    key = hashlib.sha1(f"{t.get('repo')}|{cmd}".encode()).hexdigest()[:16]
    st = {"n": n, "cmd": gate.mask(cmd, 160), "at": time.time(), "log": log}
    tk.update(tid, _touch=False, gate=dict(st, queued=True), gate_n=n, verify_log=log, ctl=None)
    held = None
    alive = lambda: not sup or (tk.load(tid) or {}).get("status") == "running"
    try:
        while sup and gate.is_heavy(tk.GATE_HIST, key, cmd):
            held = gate.lock(tk.HEAVY_LOCK)
            if held: break
            c = tk.take_ctl(tid)
            if c and c["act"] == "按失败收": return {"kind": "infra", "why": T('排队等重测试的时候{0}让按失败收：{1}', c.get('who', '上级'), c.get('why')), "code": None, "secs": 0}, log
            if c and c["act"] == "重跑": return {"kind": "rerun", "why": "", "code": None, "secs": 0}, log   # 换了验证命令：按新命令重新排
            if not alive(): return {"kind": "gone", "why": T('任务已经不在跑了'), "code": None, "secs": 0}, log
            time.sleep(3)
        tk.update(tid, _touch=False, gate=dict(st, at=time.time()))
        def ask(level, secs, seg):
            tk.update(tid, _touch=False, gate=dict((tk.load(tid) or {}).get("gate") or st, asked=time.time(), level=level))
            quiet = int((time.time() - os.path.getmtime(log)) // 60)
            tk.event(tid, "overdue" if level == 1 else "overdue2",
                  T('第 {0} 次验证跑了 {1} 分钟还没完，没停，等你处置。\n命令：{2}\n', n, int(secs // 60), gate.mask(cmd, 300)) + (T('正跑到：{0}（{1} 秒）\n', seg[0], f"{seg[1]:.0f}") if seg[0] else "")
                  + (T('{0} 分钟没有新输出\n', quiet) if quiet >= 2 else T('一直有新输出\n')) + T('输出末尾：\n{0}\n完整输出：{1}', tk.SECRET(gate.tail(log, 800)), log))
        r = gate.run(cmd, box, t["worktree"], tk.run_env(t), log, f"{tid}-{n}", int(tk.T["verify_timeout_min"] * 60), ask, lambda: tk.take_ctl(tid), alive, supervised=sup)
        if r["kind"] in ("ok", "fail"): gate.remember(tk.GATE_HIST, key, r["secs"], fsio.write_json)
        return r, log
    finally:
        if held: held.close()
        tk.update(tid, _touch=False, gate=None, ctl=None)
        for i in range(max(1, n - 8), n - 4):   # 只留最近 5 次的输出
            for p in (f"gate-{i}.log", f"gate-{i}.log.trace"):
                try: os.remove(os.path.join(gd, p))
                except OSError: pass


def SECRET(s): return gate.SECRET_RE.sub(r"\1***", s)


def watch_turn(tid, p, st, limit, over):
    """别的智能体一轮超过 max_min：先叫上级，按处置重跑（沿交接链换人）、按失败收、继续等；没人管到兜底时间才换人。"""
    due, asked, level = time.time() + limit, 0, 0
    hard_after = gate.HARD_MIN * 60 if agents._exe("claude") else min(gate.HARD_MIN * 60, max(10.0, limit * 2))   # 装了 Claude 保持原升降级；没装时兜底随单轮时限收缩，让交接链能真正接上
    try:
        while not over.wait(5):
            c = tk.take_ctl(tid) if level else None
            now = time.time()
            if c and c["act"] == "继续等":
                due, asked, level = now + c.get("min", 30) * 60, 0, 0; tk.update(tid, _touch=False, turn_over=None); continue
            if c and c["act"] == "按失败收":
                tk.update(tid, status="failed", **({} if (tk.load(tid) or {}).get("agent_out") else {"agent_out": "infra"})); tk.event(tid, "failed", T('结论：BLOCKED（{0}让按失败收：{1}）', c.get('who', '上级'), c.get('why'))); p.terminate(); return
            if c or (level and now - asked > hard_after):
                st.trouble = tk.tr("tasks.turn_timeout", duration=tk.present.fmt_duration(limit, tk.LANG)) + "，" + (T('{0}让换人重来', c.get('who', '上级')) if c else T('没人处置')); p.terminate(); return
            if now < due: continue
            if not level: asked, level = now, 1
            elif level == 1 and now - asked >= gate.ASK_MIN * 60: level = 2
            else: continue
            tk.update(tid, _touch=False, turn_over={"asked": asked, "level": level}, ctl=None)
            x = tk.load(tid) or {}
            choice, _, _ = tk.handover_choice(x)   # 带权限范围的成员任务也照交接链换人（P1b MR5：权限跟成员走，交接时按成员重新冻结范围）
            if choice.get("ok"):
                cls = tk.agents.AGENTS.get(choice["agent"])
                tail = tk.tr("tasks.timeout_builtin") if getattr(cls, "builtin", False) else tk.tr("tasks.timeout_next", agent=getattr(cls, "label", choice["agent"]))
            else: tail = tk.tr("tasks.timeout_none")
            tk.event(tid, "overdue" if level == 1 else "overdue2", T('{0} 这一轮超过 {1}，没停，等你处置。已调工具 {2} 次，最近一次 {3}（{4}）。', tk.agent_of(x).label, tk.present.fmt_duration(limit, tk.LANG), x.get('tools', 0), x.get('last_tool') or '没有', tk.present.fmt_time(x.get('last_tool_at'), tk.LANG, now=now)) + tail)
    finally:
        if (tk.load(tid) or {}).get("turn_over"): tk.update(tid, _touch=False, turn_over=None)


def overdue_open(t):
    """这个任务现在有没有等处置的超时。"""
    return t.get("status") == "running" and bool((t.get("gate") or {}).get("asked") or t.get("turn_over") or (t.get("stuck") or {}).get("asked"))


def gate_text(t, full=False):
    if t.get("hold") and t.get("status") == "waiting": return T('挂起：{0}', t['hold']['why'][:80])
    g = t.get("gate") if t.get("status") == "running" else None
    if not g: return T('超时等处置') if tk.overdue_open(t) else ""
    m = int((time.time() - g["at"]) // 60)
    if g.get("queued"): return T('第 {0} 次验证排队，等别的全量测试', g['n']) + (T(' {0} 分钟', m) if full else "")
    seg = (gate.segments(g["log"] + ".trace") or [("", 0)])[-1]
    return T('第 {0} 次验证', g['n']) + (T('超时等处置') if g.get("asked") else T('中')) + (T('，{0} 分钟', m) + (T('，跑到 {0}', seg[0]) if seg[0] else "") if full else "")


GH_VISIBILITY_S = 6 * 3600   # 仓库可见性缓存多久算过期（发帖护栏只读缓存，钩子自己不起子进程）


def gh_visibility(slug):
    """仓库对不对外公开（public / private / internal），查 gh repo view --json visibility，结果留 6 小时，写进实例的 state/gh-visibility.json。
    hooks/git_guard.py 往公开仓库发帖的判定只读这份缓存：缓存里没有的按公开算。_gh 每次替平台查合并状态时顺带刷新它查的那个仓库。
    查不到、写不了都返回空串，不挡正事。"""
    slug = str(slug or "").strip().lower()
    if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", slug): return ""
    path = os.path.join(tk.ROOT, "state", "gh-visibility.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f: cache = json.load(f)
        if not isinstance(cache, dict): raise ValueError("gh-visibility.json is not an object")
    else: cache = {}
    row = cache.get(slug)
    if isinstance(row, dict) and row.get("visibility") and time.time() - float(row.get("at") or 0) < GH_VISIBILITY_S: return str(row["visibility"])
    rc, out = tk._mod("updates").run(["gh", "repo", "view", slug, "--json", "visibility"], timeout=30)   # 项目里跑外部程序的包装入口（exec_path 棘轮登记的那一个）
    v = ""   # 没装 gh、没登录、没网、仓库不在：查不到就是判不出，护栏按公开算（往多拦的方向）
    if rc == 0:
        try: v = str(json.loads(out or "{}").get("visibility") or "").lower()
        except (ValueError, AttributeError) as e: logging.getLogger("bridge").warning("gh repo view output unreadable for %s: %s", slug, type(e).__name__)
    if v:
        try: fsio.write_json(path, dict(cache, **{slug: {"visibility": v, "at": time.time()}}), 1)
        except OSError as e: logging.getLogger("bridge").warning("visibility cache not written for %s: %s", slug, type(e).__name__)
    return v


def refresh_visibility(repo):
    """任务开工时把它仓库各个远端的可见性缓存刷新一次（满 6 小时才真查；gh 没写 -R 时可能发到 upstream，所以不只看 origin），发帖护栏才认得出私有仓库。
    只查声明了能查可见性的平台；查不到、出错都不挡开工，护栏按公开算。开工处放在后台线程里跑，断网也不拖慢任务。"""
    try:
        path = tk.platforms._git_config_path(repo) if tk.platforms and repo else ""
        if not path or not os.path.isfile(path): return
        with open(path, encoding="utf-8") as f: cfg = f.read()
        for url in dict.fromkeys(re.findall(r'^\s*url\s*=\s*"?([^\s"]+)', cfg, re.M)):
            p = _platform(url)
            if p and p.caps.repo_visibility: tk.gh_visibility(tk.platforms.ref(url).slug)
    except Exception as e: logging.getLogger("bridge").warning("visibility refresh skipped: %s", type(e).__name__)


def gh_slug(value):
    """gh 的 --repo 写法归一成 owner/repo（小写）：地址去掉协议、用户名@、带点的主机段和结尾的 .git；owner/repo 的简写原样。不认具体是哪个代码平台。"""
    s = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", str(value or "").strip(), flags=re.I)
    s = re.sub(r"^[^/:@]+@", "", s)
    s = re.sub(r"^[\w.\-]+\.[a-z]{2,}(?=[/:])", "", s)
    return s.strip("/:").removesuffix(".git").lower()


def _repo_flag(cmd):
    """一条 gh 命令里 --repo / -R 写的仓库（owner/repo）；没写返回空串。"""
    c = [str(x) for x in (cmd or [])]
    for i, x in enumerate(c[:-1]):
        if x in ("--repo", "-R"): return gh_slug(c[i + 1])
        if x.startswith("--repo="): return gh_slug(x[7:])
    return ""


def _gh(cmd, **kw):
    """平台对象查合并状态时的进程执行器：gh 的一条只读查询。60 秒没回按答不了交回（非零退出码），调用方照旧退回提交记录和内容比较。
    命令里写了仓库的，顺带刷新这个仓库的可见性缓存（gh_visibility 走 updates.run，不经过这里）。"""
    slug = _repo_flag(cmd)
    if slug:
        try: gh_visibility(slug)
        except Exception as e: logging.getLogger("bridge").warning("visibility refresh skipped for %s: %s", slug, type(e).__name__)   # 缓存坏了不挡合并状态的查询
    try: return subprocess.run(cmd, timeout=60, **kw)
    except subprocess.TimeoutExpired: return subprocess.CompletedProcess(cmd, 124)


def _platform(origin):
    """远端地址 → 平台对象；没登记的 host、实例里没装登记表（老实例、只拷了代码文件的测试夹具）都算没有平台，返回 None。"""
    return tk.platforms.of_repo(origin, required=False) if tk.platforms else None


def _remote_host(url, m):
    """报错里写的 host。https://user:token@host/… 里用户名和令牌不是 host（create_mr 的老正则取到的是用户名），登记表按真实 host 取；
    没装登记表时照老写法。host 和地址都不带用户名、令牌。"""
    return (tk.platforms.remote_host(url) if tk.platforms else "") or m.group(1).split("@")[-1]


def merged_why(t):
    """任务分支合进去了没有：先问代码平台里声明了能查合并状态的那一家（squash 合并在 git 里看不出来，要合并请求的头正好是现在的分支头；
    平台答不了就不添这一次判断），再看分支头是不是目标分支的祖先。合进去了返回空串，否则返回原因。"""
    repo, b = t["repo"], t["branch"]
    tk.git(repo, "fetch", "--quiet", "origin")
    tip = (tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + b + "^{commit}").stdout.strip()
           or tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + b + "^{commit}").stdout.strip())
    if not tip: return ""   # 分支本地、远端都没了：只剩工作树要删
    origin = tk.git(repo, "remote", "get-url", "origin").stdout
    platform = _platform(origin)
    if platform is not None and platform.caps.merge_request_status:
        answer = platform.merged_answer(origin, b, tip, run=_gh, cwd=repo)
        if answer == "merged": return ""
        if answer == "stale": return T('的合并请求合进去以后，分支上又有新提交')
    tg = tk.default_branch(repo, t.get("target"))
    ref_ = tk.branch_ref(repo, tg)
    if tk.git(repo, "merge-base", "--is-ancestor", tip, ref_).returncode == 0: return ""
    if tk.content_merged(repo, tip, ref_): return ""   # squash 合并，没有合并请求可查的本地仓（#85）
    return T('的分支 {0} 还没合进 {1}（查过合并请求、提交记录和内容）', b, tg)


def cleanup(t):
    """删掉已合并任务的工作树、本地和远端的 bot/ 分支。权限按任务记录：主人派的才删，不看这一轮是谁（#68：主控处理投递那一轮不带主人身份）。
    幂等：清过的再清说已经清过。返回 (成没成, 说明)。"""
    n = tk.ref(t)
    if t.get("cleaned"): return True, T('{0} 已经清理过了', n)
    if not (t.get("requester") or {}).get("owner"): return False, T('{0} 不是{1}派的，它的工作树和分支服务不删', n, tk.OWNER_NAME)
    if t["status"] not in ("done", "cancelled"): return False, T('{0} {1}，做完或取消了才能清', n, tk.LABEL.get(t['status'], t['status']))
    b = t.get("branch") or ""
    if not b.startswith("bot/"): return False, T('{0} 的分支 {1} 不是 bot/ 开头的，不删', n, b or T('（没有）'))
    wt, root = os.path.realpath(t.get("worktree") or ""), os.path.realpath(tk.TASK_ROOT)
    if t.get("worktree") and not wt.startswith(root + os.sep): return False, T('{0} 的工作树不在 {1} 下，不删', n, tk.present.short_path(tk.TASK_ROOT))   # 路径给人看的短写
    if tk.is_persistent_chat_worktree(t):
        m = tk.members.get(tk._me(), t.get("member") or "")
        if m and m.get("status") == "active":
            return False, T('{0} 是常驻成员 {1} 的持久对话工作区，{1} 还在岗，不能自动清理', n, m.get("name") or t.get("member") or "")
        sharers = [x for x in tk.all_tasks() if x.get("id") != t.get("id") and x.get("worktree") and x.get("status") in tk.ACTIVE + ("pending",)
                   and os.path.realpath(x.get("worktree") or "") == wt]
        if sharers:
            return False, T('{0} 的工作区和还没做完的任务 {1} 共用，不能自动清理：先等它们做完', n, T('、').join(tk.ref(x) for x in sharers))
    tm = tk._mod_team()
    if t.get("plan") and not t.get("schedule") and tm.plan_open(tk._me(), t.get("project"), t["plan"]):
        return False, T('方案“{0}”还开着，{1} 以后可能还要接着做（返修、发版），这个版本收尾后再清', t['plan'], n)
    live = [x for x in tk.all_tasks() if x["id"] != t["id"] and x["status"] in tk.ACTIVE + ("pending",)
            and (x.get("branch") == b or (t.get("plan") and x.get("plan") == t["plan"] and x.get("project") == t.get("project") and t["title"] in (x.get("deps") or [])))]
    if live: return False, T('还有没完的任务指着 {0}：', n) + T('、').join(tk.ref(x) for x in live)
    why = tk.merged_why(t)
    if why: return False, T('{0}{1}，不删', n, why)
    done = []
    if os.path.isdir(t.get("worktree") or "") or os.path.isdir((t.get("worktree") or "") + ".claude"):
        ok, err = tk.remove_worktree(t)
        if not ok:   # 没提交的改动挡的：err 已经是人话（列文件），这里给智能体说清怎么办；别的原因 err 也是人话（git_why），不回 git 原话
            return False, (T('{0} 的工作树和分支都没删：{1}。先提交，再清一次；要留着这些改动又想清，请{2}发 /task clean {0} 存档后清。', n, err, tk.OWNER_NAME)
                           if tk.uncommitted(t) else T('{0} 的工作树删不掉，分支也没删：{1}', n, err))
        if not err: done.append(T('工作树'))   # 说明不是空串：工作区本来就清过了，这次没删东西
    tk.git(t["repo"], "worktree", "prune")
    if tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + b).returncode == 0:
        r = tk.git(t["repo"], "branch", "-D", b)
        if r.returncode: return False, T('{0} 的本地分支 {1} 删不掉：{2}', n, b, tk.git_why(t, r.stderr))   # 原话带着那个工作区的完整路径，不回
        done.append(T('本地分支 {0}', b))
    if tk.git(t["repo"], "ls-remote", "--exit-code", "--heads", "origin", b).returncode == 0:
        r = tk.git(t["repo"], "push", "--quiet", "origin", "--delete", b)
        if r.returncode: return False, T('{0} 的远端分支 {1} 删不掉：{2}', n, b, tk.git_why(t, r.stderr)) + (T('（{0}已经删了）', T('、').join(done)) if done else "")   # 远端的原话里可能有带令牌的地址，不回
        done.append(T('远端分支'))
    tk.update(t["id"], _touch=False, cleaned=time.time())
    tk.decide(T('清理任务'), task=n, branch=b, why=T('、').join(done) or T('没有要删的'))
    return True, T('清理了 {0}：', n) + (T('、').join(done) if done else T('工作树和分支本来就没了')) + T('。以后不能再叫它接着做，要改就派新任务。')


def mr_cmd(t, base="", relay=False):
    tg = t.get("target") or ("" if t.get("base_branch") else base.split("/", 1)[1] if base.startswith("origin/") else "")
    return (f"cd {shlex.quote(t['repo'])} && git push -u origin {t['branch']} && " if relay and t.get("clone") else "") + T("python3 {0} mr --title '<标题>' --body-file <说明文件>", shlex.quote(os.path.abspath(tk.__file__))) + (f" --target {tg}" if tg else "") + (f" --branch {t['branch']}" if relay and t.get("clone") else "")


def _plat_cfg(project=""):
    """平台对象读的实例配置。platforms.<平台>.token / api 是新键；没写新键时沿用迁移前的两个名字的现值：
    tasks.CODEUP_TOKEN（配置里的 tasks.codeup_token，没写是默认的 ~/.config/codeup/token）和 tasks.CODEUP_API。
    project 是当前任务所属项目短名，令牌由 resolve_codeup_token 单独解析后经 platform 的 token 参数传入。"""
    own = dict(((tk.CFG.get("platforms") or {}).get("codeup") or {}))
    return dict(tk.CFG, platforms=dict(tk.CFG.get("platforms") or {}, codeup=dict(own, token=own.get("token") or tk.CODEUP_TOKEN, api=own.get("api") or tk.CODEUP_API)))


def _mr_project(cwd, task=None):
    """当前建合并请求的任务所属项目短名：先按这棵工作树的任务算归属，再按仓库相同的任务，再按项目的仓库归属表，最后按仓库短名。"""
    if task is None:
        ts = tk.all_tasks()
        task = next((x for x in ts if x.get("worktree") and tk._under(cwd, [tk._rp(x["worktree"])])), None)
        if task is None: task = next((x for x in ts if x.get("repo") and tk._rp(x["repo"]) == cwd), None)
    if task is not None:
        p = tk.members.container_of_task(tk._me(), task)
        if p: return p
    p = tk.members.container_of_repo(tk._me(), cwd) if getattr(tk, "members", None) else ""
    return p or tk.members.proj_of(tk._me(), cwd)


def _mr_token(platform, project, cfg):
    """建合并请求用的平台令牌（唯一真源）：平台有项目级密钥保留名时走 resolve_codeup_token。
    返回 (要传给平台的 token 或 None, 来源)；项目密钥坏了以 mr.secrets_broken 停住，不回退也不打开主机令牌文件。"""
    if not getattr(platform, "secret_name", ""): return None, "none"
    try:
        token, source, _rp = tk.psecrets.resolve_codeup_token(tk._me(), project, cfg=cfg, platform=platform)
    except tk.psecrets.SecretStoreError as e:
        raise SystemExit(tk.tr("mr.secrets_broken", why=str(e))) from e
    return (token if token else None), source


def _mr_public(platform, url):
    """这个仓库的合并请求要不要按公开仓库扫私人信息，口径跟 hooks/git_guard.py 一样：平台没有可见性概念的（云效：企业内的仓库）不扫；
    有可见性的看服务那份缓存（gh_visibility：缓存里没有、满了 6 小时的现查 gh repo view），查到 private、internal 的不扫，
    查不到的（没装 gh、没登录、缓存坏了）按公开算，往多拦的方向。"""
    if not platform.caps.repo_visibility: return False
    try: return tk.gh_visibility(tk.platforms.ref(url).slug).lower() not in ("private", "internal")
    except Exception as e:   # 缓存读不了、写不了：判不出按公开算，不挡建合并请求（_gh 查合并状态时同样不挡）
        logging.getLogger("bridge").warning("visibility unknown for merge request: %s", type(e).__name__)
        return True


def _mr_private_why(url, branch, target, title, body, platform, names, public=None, first=1, skip=0):
    """公开仓库的合并请求标题（连源分支、目标分支名）和正文里带了实例的私人信息时，说清是哪一类、在哪一处、怎么改，命中的原话不回显；不拦返回空串。
    判法和词表跟发帖护栏共用一份（wfpath.post_private_hits）：成员平时用 tasks.py mr 建合并请求，钩子只看 git、gh 的命令，这一条要在这里自己扫。
    只对公开仓库拦，口径见 _mr_public（调用方判过了就经 public 传进来，不重复问 gh：缓存里没有时每问一次都是一次 gh repo view）。
    names 是名字文件读出来的对象，读不读得了由调用方定（create_mr 读不了按没建成拦下，不当“没有名字”）。"""
    if not (_mr_public(platform, url) if public is None else public): return ""
    hits, where = tk.wfpath.post_private_hits, []
    def kinds(text): return list(dict.fromkeys(kind for kind, _at, _end, _code in hits(text, tk.CFG, names)))   # 一段文字里命中了哪几类，同类只报一次
    for kind in kinds(title): where.append(T('标题里有{0}', kind))
    for kind in kinds(branch): where.append(T('源分支名里有{0}', kind))
    for kind in kinds(target or ""): where.append(T('目标分支名里有{0}', kind))
    lines, prev, n = {}, 0, first   # 正文里每一类各在哪几行，按在正文里的先后；first 是这段正文第一行在整篇里的行号（正文切段发来时接着算）
    for kind, at, _end, _code in sorted(hits(body, tk.CFG, names), key=lambda h: h[1]):
        if at < skip and _end <= skip: continue   # 整处落在跟上一段重叠的那几个字符里：上一段已经报过，不重复报
        n += body.count("\n", prev, at); prev = at; lines.setdefault(kind, []).append(n)
    for kind, ns in lines.items():
        ns = sorted(set(ns)); shown = T('、').join(map(str, ns[:5]))   # 超过 5 行只列前 5 个行号，再说一共几行（“正文第 1、2、3、4、5 行等共 7 行里有同事真名”）
        where.append(T('正文第 {0} 行里有{1}', shown, kind) if len(ns) == 1 else T('正文第 {0} 行等共 {1} 行里都有{2}', shown, len(ns), kind) if len(ns) > 5 else T('正文第 {0} 行里都有{1}', shown, kind))
    hit_branch = bool(kinds(branch))
    if not where: return ""
    out = MrWhy(T('公开仓库的合并请求没建：标题、分支名和正文里不许带实例的私人信息（{0}）。主人写“主人”，同事写“同事”，群写“一个群”，ID 和私人路径不要带。改完重跑这条命令就能建，分支和已推的代码没动。', T('；').join(where)))
    out.branch_hit = hit_branch
    return out


class MrWhy(str):
    """拦下的原因（给人看的一句话）。branch_hit：命中的里有源分支名——分支名里就是实例的私人信息，回执里不能再带原分支名（tasks.agent_publish）。
    服务替沙箱扫回来的原因是普通字符串（只有一句话）：按不是分支名算，那条路回执里本来也不带分支名。"""
    branch_hit = False


class MrRefused(SystemExit):
    """建合并请求被拦下：args[0] 是给人看的原因。branch_hit：拦的是源分支名，回执里不能再带原分支名。"""
    def __init__(self, why, branch_hit=False):
        super().__init__(why); self.branch_hit = branch_hit


def _mr_scan(url, branch, target, title, body, platform, auto):
    """create_mr 发请求之前的那一道：公开仓库扫标题、分支名和正文里的私人信息，返回 (拦下的原因， 建的时候用的标题, 正文, 换过的是哪几类)。
    auto（服务替成员自动建：agent_publish、云端收尾）：标题和正文是服务从总结里拿来的，成员没机会改，命中时按类别换成通用写法再建（wfpath.post_private_clean），
    换完再扫一遍，必须一处不剩才建；分支名改不了，照拦。
    不是 auto（成员自己跑 tasks.py mr、主人私聊让主控建）：照旧拦下让他改。
    沙箱里看不见名字文件和配置里的主人真名（state 被 tmpfs 盖掉、config.json 进箱的是副本）：分清“真没有”和“看不见”，交给服务经发件箱扫（_mr_scan_by_service）。"""
    if not platform.caps.repo_visibility: return "", title, body, []   # 云效这类没有公开概念的平台：在不在沙箱里都不扫，不等服务
    if tk.outbox.in_box(tk.ROOT):   # 箱里先自己判可见性：看得到服务的缓存就按缓存，看不到现查 gh repo view；私有、内部仓库直接建，不扫也不等，查不到或公开才请服务扫
        if not _mr_public(platform, url): return "", title, body, []
        return _mr_scan_by_service(url, branch, target, title, body), title, body, []
    public = _mr_public(platform, url)
    if not public: return "", title, body, []   # 私有仓库、云效：不扫也不换、不读名字文件，照原文建
    try: names = _private_names()
    except (OSError, ValueError) as e:
        sys.exit(T('公开仓库的合并请求没建：实例的同事、群名字文件（state/private-names.json）读不了（{0}），没法确认标题和正文里没有私人信息。请主人看一下这个文件。', type(e).__name__))
    hits, fixed = tk.wfpath.post_private_hits, []
    if auto:
        fixed = list(dict.fromkeys(kind for text in (title, body) for kind, _at, _end, _code in hits(text, tk.CFG, names)))
        title, body = tk.wfpath.post_private_clean(title, tk.CFG, names), tk.wfpath.post_private_clean(body, tk.CFG, names)
    return _mr_private_why(url, branch, target, title, body, platform, names, public), title, body, fixed


def _mr_scan_by_service(url, branch, target, title, body):
    """沙箱里的 tasks.py mr：名字文件在箱里被盖掉了，读不到不等于没有。写一条 mr_scan 进本任务的发件箱，服务在箱外按同一份判法扫，回执是拦下的原因（没命中是空串）。
    等不到回执、服务报错都按没建成拦下，不落到“看不见＝没有”那条路上。"""
    reqs = _mr_scan_reqs(url, branch, target, title, body)
    if len(reqs) > MR_SCAN_PARTS:
        sys.exit(T('公开仓库的合并请求没建：正文太长，服务没法一段一段扫（最多 {0} 段，现在要 {1} 段）。把正文删短再跑；分支和已推的代码没动。', MR_SCAN_PARTS, len(reqs)))
    tdir, answers = tk.tdir(tk.outbox.in_box(tk.ROOT)), []
    if len(reqs) == 1: answers = [tk.outbox.request(tdir, reqs[0], wait=30)]
    else:   # 几段一起写进去再一起等：总共最多等 30 秒，不是每段 30 秒
        end = time.time() + 30
        rids = [tk.outbox.post(tdir, r, 30) for r in reqs]   # 先全写进去，不边写边等
        answers = [tk.outbox.wait_for(tdir, rid, end) for rid in rids]
    for a in answers:
        if not isinstance(a, dict) or not a.get("ok"):
            sys.exit(T('公开仓库的合并请求没建：沙箱里看不到实例的同事、群名字文件，请服务扫标题和正文时服务没回话（{0}），没法确认里面没有私人信息。稍后重跑这条命令；还这样请主人看服务日志。',
                      (a or {}).get("msg") if isinstance(a, dict) else T('等了 30 秒没等到回执')))
    return "\n".join(dict.fromkeys(str(a.get("msg") or "") for a in answers if a.get("msg")))

MR_SCAN_PARTS, MR_SCAN_OVERLAP = 32, 512   # 正文切段发时最多几段；单行超长按固定长度切时两段之间留多少个字符的重叠（放得下一个名字和一条路径）

def _mr_scan_reqs(url, branch, target, title, body):
    """沙箱里请服务扫的请求，按发件箱一行上限（outbox.LINE_MAX 字节，不许放宽）切：正文装得下是一条，形状照旧；
    装不下按行切成几段各发一条，行号接着算（名字、ID、路径都不跨行，按行切不丢）；单行本身就超长的按固定长度切，两段之间留 MR_SCAN_OVERLAP 个字符的重叠。"""
    base = {"op": "mr_scan", "url": url, "branch": branch, "target": target or "", "title": title}
    def fits(piece, extra):
        return len(json.dumps({"rid": "0" * 32, **base, **extra, "body": piece}, ensure_ascii=False).encode()) <= tk.outbox.LINE_MAX
    if fits(body, {}): return [dict(base, body=body)]
    out, cur, first = [], [], 1
    def flush():
        nonlocal cur
        if cur: out.append(dict(base, body="".join(cur), line=first)); cur = []
    for n, ln in enumerate(body.splitlines(keepends=True), 1):
        if cur and not fits("".join(cur) + ln, {"line": first}): flush()
        if fits(ln, {"line": n}):
            if not cur: first = n
            cur.append(ln); continue
        flush(); at, skip = 0, 0
        while True:   # 单行超长：从 at 起取还装得下一行的最多字符
            size = MR_SCAN_OVERLAP * 2
            if not fits(ln[at:at + size], {"line": n, "skip": skip}): raise SystemExit(T('公开仓库的合并请求没建：标题太长，服务扫正文的一行装不进发件箱（一行最多 {0}KB）。把标题删短再跑。', tk.outbox.LINE_MAX // 1024))
            step = max(1, len(ln) - at - size)
            while step: step //= 2; size += step; size = size - step if not fits(ln[at:at + size], {"line": n, "skip": skip}) else size
            size = min(size, len(ln) - at)
            out.append(dict(base, body=ln[at:at + size], line=n, skip=skip))
            if at + size >= len(ln): break
            at, skip = at + size - MR_SCAN_OVERLAP, MR_SCAN_OVERLAP   # 下一段从重叠处起：跨在切口上的名字、路径在前一段的末尾看不全，在后一段的开头看全
    flush()
    return out


def mr_scan_wire(r):
    """服务替沙箱里的 tasks.py mr 扫（发件箱的 mr_scan，tasks_box._outbox_do）：箱子里的进程给的是标题、正文、分支名和远端地址，这里在箱外读得到名字文件和整份配置。
    回执是 _mr_private_why 的话（没命中回空串），调用方照它拦或接着建。不抛 SystemExit：这是在服务的发件箱里跑的，拦的话当回执交回去。
    正文装不进发件箱一行时箱里分段发来（_mr_scan_reqs）：line 是这一段第一行在整篇里的行号，skip 是这一段开头跟上一段重叠的字符数（重叠里整处落下的命中上一段报过，不再报）。"""
    f = {k: r.get(k) for k in ("url", "branch", "target", "title", "body")}
    first, skip = r.get("line", 1), r.get("skip", 0)
    if any(not isinstance(v, str) or len(v) > tk.outbox.LINE_MAX for v in f.values()): raise ValueError(T('发件箱这条请求的字段不对'))
    if not (_int(first) and first > 0) or not (_int(skip) and 0 <= skip <= tk.outbox.LINE_MAX): raise ValueError(T('发件箱这条请求的字段不对'))
    platform = _platform(f["url"])
    if platform is None or not platform.caps.merge_request_create: return ""
    try: names = _private_names()
    except (OSError, ValueError) as e:
        return T('公开仓库的合并请求没建：实例的同事、群名字文件（state/private-names.json）读不了（{0}），没法确认标题和正文里没有私人信息。请主人看一下这个文件。', type(e).__name__)
    return _mr_private_why(f["url"], f["branch"], f["target"], f["title"], f["body"], platform, names, first=first, skip=skip)

def push_scan_wire(r):
    """服务替沙箱里的 pre-push 钩子扫提交说明（发件箱的 push_scan，tasks_box._outbox_do）：箱子里的钩子给的是远端地址和这次要推的新提交
    [(短号, 说明)]，这里在箱外读得到名字文件和整份配置，按同一份判法（wfpath.commit_msg_hits → post_private_hits）扫。
    回执是一段 JSON（{"hits": [[短号, 行号, 类别], …]}），拦下的话由钩子拼（它知道分支头和 rebase 的起点）；名字文件读不了回 {"why": 原因}，不当“没有名字”。
    先扫、后问可见性（跟钩子同一个次序）：云效这类没有可见性概念的平台不扫；没命中回空表，公开、私有都不问；命中了才按 tasks.py mr 的口径判（_mr_public：
    缓存里没有、满了 6 小时的现查 gh repo view），私有、internal 回空表，查不到按公开算把命中交回去。不抛 SystemExit：这是在服务的发件箱里跑的，拦的话当回执交回去。"""
    url, msgs = r.get("url"), r.get("msgs")
    if not isinstance(url, str) or len(url) > 4096 or not isinstance(msgs, list) or len(msgs) > tk.wfpath.MSG_SCAN_CAP \
            or any(not isinstance(m, list) or len(m) != 2 or not all(isinstance(x, str) for x in m) or len(m[0]) > 7 for m in msgs):
        raise ValueError(T('发件箱这条请求的字段不对'))
    platform = _platform(url)
    if platform is not None and not platform.caps.repo_visibility: return json.dumps({"hits": []}, ensure_ascii=False)
    try: names = _private_names()
    except (OSError, ValueError) as e: return json.dumps({"why": tk.wfpath.commit_msg_names_unreadable(type(e).__name__)}, ensure_ascii=False)
    hits = [(s, n, k) for s, msg in msgs for n, k, _c in tk.wfpath.commit_msg_hits(msg, tk.CFG, names)][:tk.wfpath.MSG_HITS_MAX]
    if hits and platform is not None and not _mr_public(platform, url): return json.dumps({"hits": []}, ensure_ascii=False)
    return json.dumps({"hits": hits}, ensure_ascii=False)


def _int(v): return isinstance(v, int) and not isinstance(v, bool)


def _private_names():
    """实例 state/private-names.json（服务记下的同事、群的名字；发帖护栏读的也是它）：不在是新实例的正常情况，给空对象；在却读不了、不是对象，错接着抛。
    沙箱里不走到这里：state 被盖掉时文件“不在”，其实是看不见，create_mr 先交给服务扫（_mr_scan_by_service）。"""
    path = os.path.join(tk.ROOT, "state", "private-names.json")
    if not os.path.isfile(path): return {}
    with open(path, encoding="utf-8") as f: d = json.load(f)
    if not isinstance(d, dict): raise ValueError("private-names.json is not an object")
    return d


_MR_URL_RE = re.compile(r"https?://[^\s<>'\"()\[\]]+")
_MR_STATES = ("draft", "open", "merged", "closed")


def _mr_clean_url(url):
    text = str(url or "").strip().rstrip(".,;，。；）)]}")
    if not re.match(r"^https?://", text, re.I): return ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    text = re.sub(r"^(https?://)[^/@\s]+@", r"\1", text, flags=re.I)
    return text[:1000]


def _mr_number(value):
    if isinstance(value, bool) or value is None: return None
    if isinstance(value, int): return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit(): return int(value.strip())
    return None


def _mr_parse_url(url):
    """(platform, number) of a merge-request URL through the registered platform adapters."""
    clean = _mr_clean_url(url)
    if not clean: return "", None
    ps = getattr(tk, "platforms", None)
    if ps is not None:
        for name in getattr(ps, "PLATFORMS", ()):
            link = ps.get(name).parse_mr_url(clean)
            if link is not None:
                return str(getattr(getattr(link, "repo", None), "platform", "") or name), _mr_number(getattr(link, "number", None))
    m = re.search(r"/pull/(\d{1,10})(?:[/?#]|$)", clean, re.I)
    if m: return "github", int(m.group(1))
    m = re.search(r"/(?:change_requests|changeRequests|merge_requests|change|code-review)/(\d{1,10})(?:[/?#]|$)", clean)
    if m: return "codeup", int(m.group(1))
    return "", None


def _mr_record_from_parts(url, number, platform, branch, target, state="draft"):
    clean = _mr_clean_url(url)
    plat = str(platform or "")
    num = _mr_number(number)
    if clean and (not plat or num is None):
        parsed_plat, parsed_num = _mr_parse_url(clean)
        plat = plat or parsed_plat
        if num is None: num = parsed_num
    state = state if state in _MR_STATES else "draft"
    return {"url": clean, "number": num, "platform": plat, "state": state,
            "branch": str(branch or ""), "target": str(target or "")}


def _mr_record(platform, res, branch, target):
    url = getattr(res, "url", "") or ""
    if not _mr_clean_url(url):
        m = _MR_URL_RE.search(str(getattr(res, "text", "") or ""))
        if m: url = m.group(0)
    number = _mr_number(getattr(res, "number", None))
    name = getattr(res, "platform", "") or platform.name or ""
    target = getattr(res, "target", "") or target or ""
    state = "draft" if getattr(res, "draft", True) else "open"
    return _mr_record_from_parts(url, number, name, getattr(res, "source", "") or branch, target, state)


def mr_record_from_text(text, branch, target=""):
    """Structured merge-request record parsed from a receipt text; empty dict when no merge-request URL is found."""
    for m in _MR_URL_RE.finditer(str(text or "")):
        url = m.group(0)
        platform, number = _mr_parse_url(url)
        if platform or number is not None:
            return _mr_record_from_parts(url, number, platform, branch, target, "draft")
    return {}


def create_mr(argv, owner=False, auto=False, task=None):
    """建草稿合并请求，返回给人看的文字，建不成抛 SystemExit。owner：主人私聊触发、服务自己执行（[服务命令] mr），不限 bot/ 分支；
    命令行来的一律 False。auto：服务替成员收尾自动建（tasks.agent_publish、云端收尾 tasks_cloud._cloud_poll），标题或正文里的私人信息换成通用写法再建，
    回执里说明换过；命令行、主人私聊让主控建的照旧拦下让人改。
    发请求、起 gh 都由平台对象做（app/platforms）：这里只认远端地址的形状、挑平台、把进程执行器和配置交给它。
    公开仓库的在建之前先扫标题（连源分支、目标分支名）和正文里的私人信息（_mr_scan）：这是建合并请求唯一的入口，每条路都经过它。
    task 是已知的任务记录（agent_publish 传入）；没传时按工作树或仓库加分支找，建成了把结构化 mr 原子写回 task.json。"""
    import argparse
    ap = argparse.ArgumentParser(prog="tasks.py mr", description=T('在当前 git 工作树里，为当前分支建草稿合并请求'))
    ap.add_argument("--title", required=True); ap.add_argument("--body-file"); ap.add_argument("--body", default="")
    ap.add_argument("--target", help=T('目标分支，默认仓库的默认分支'))
    ap.add_argument("--branch", help=T('源分支，默认当前分支（云端任务没有本机工作树时用）'))
    ap.add_argument("--repo", default=".", help=T('仓库目录，默认当前目录'))
    a = ap.parse_args(argv)
    body, cwd = open(tk.X(a.body_file)).read() if a.body_file else a.body, os.path.realpath(tk.X(a.repo))
    ct = next((x for x in tk.all_tasks() if x.get("clone") and tk._under(cwd, [tk._rp(x["worktree"])])), None)
    if task is None: task = ct or next((x for x in tk.all_tasks() if x.get("worktree") and tk._under(cwd, [tk._rp(x["worktree"])])), None)
    if ct: cwd = ct["repo"]; a.branch = a.branch or ct["branch"]   # 定时运行的 clone 里不跑 git，到主仓库里用拉回来的分支
    branch = a.branch or tk.git(cwd, "branch", "--show-current").stdout.strip()
    if not branch: sys.exit(T('当前不在分支上'))
    if task is None: task = next((x for x in tk.all_tasks() if x.get("branch") == branch and x.get("repo") and tk._rp(x.get("repo")) == tk._rp(cwd)), None)
    if next((x for x in tk.all_tasks() if tk.is_chat_task(x) and x.get("branch") == branch), None):
        sys.exit(T('这个分支属于对话的一轮（跟人说话，不是交付），不建合并请求。要交付改动，请主人派一个任务。'))   # 5.0：服务端硬拦，不只写在提示词里
    if not owner and not branch.startswith("bot/"):
        sys.exit(T("命令行只能从 bot/ 开头的分支建合并请求（当前 {0}）。{1}要从别的分支建：在{2}私聊的那一轮由主控跑 tasks.py mr --repo <仓库> --branch {3} --title '<标题>'，服务按{4}的身份建", branch, tk.OWNER_NAME, tk.OWNER_NAME, branch, tk.OWNER_NAME))
    if tk.git(cwd, "ls-remote", "--exit-code", "--heads", "origin", branch).returncode != 0:
        sys.exit(T('远端还没有 {0}，先 git push -u origin {1}', branch, branch))
    url = tk.git(cwd, "remote", "get-url", "origin").stdout.strip()
    m = re.match(r"(?:https://|git@)([^/:]+)[/:](.+?)(?:\.git)?/?$", url)
    if not m: sys.exit(T('认不出远端地址'))
    platform = _platform(url)
    if platform is None or not platform.caps.merge_request_create:   # 没登记的 host、登记了但不会建合并请求的平台
        sys.exit(tk.i18n.tr("zh", "platform.unsupported_host", host=_remote_host(url, m)))   # 照迁移前只出中文：这条命令其余的文字还没进 i18n
    why, title, body, fixed = _mr_scan(url, branch, a.target, a.title, body, platform, auto)   # 发请求之前最后一道：拦下时分支和已推的代码不动
    if why: raise MrRefused(why, getattr(why, "branch_hit", False))
    if platform.caps.mr_body_max_chars and len(body or title) > platform.caps.mr_body_max_chars:   # 平台有出处明确的正文上限：建之前就拒，不把平台的报错原样甩出来
        sys.exit(T('{0} 的合并请求正文最多 {1} 个字符，现在有 {2} 个，没建。把正文删短再跑；分支和已推的代码没动。', getattr(platform, "label", platform.name), platform.caps.mr_body_max_chars, len(body or title)))
    project = _mr_project(cwd, task)
    cfg = _plat_cfg(project)
    token, _source = _mr_token(platform, project, cfg)
    kw = {"token": token} if token else {}
    res = platform.create_mr(url, branch, a.target, title, body, draft=True, run=subprocess.run, cwd=cwd, cfg=cfg, **kw)
    text = res.text
    if task is not None and task.get("id") is not None and tk.load(task["id"]):
        try: tk.update(task["id"], mr=_mr_record(platform, res, branch, a.target))
        except Exception: logging.getLogger("bridge").warning("merge request record not saved for task %s", task.get("id"), exc_info=True)
    return text + ("\n" + T('标题或正文里的私人信息（{0}）已换成通用写法。', T('、').join(fixed)) if fixed else "")


def svc_turn(name, argv):
    """act、mr 在主人私聊的那一轮由主控跑：交给服务按主人身份执行（原来的 [服务命令]，3.25），结果打出来。
    不是那样的一轮（任务里、同事的会话、服务没在跑）返回 False，照命令行的老规矩办（act 写审批单，mr 只限 bot/ 分支）。"""
    r = tk.ask_bridge({"op": "svc", "line": shlex.join([name] + list(argv))})
    if not r or r.get("pass"): return False
    if r.get("err"): sys.exit(r["err"])
    print(r.get("ok", ""), flush=True); return True


def recent_errors(sec):
    """服务日志里最近 sec 秒的报错条数（ERROR）。"""
    try: lines = open(os.path.join(tk.ROOT, "logs", "bridge.log"), encoding="utf-8", errors="replace").read().splitlines()[-3000:]
    except OSError: return 0
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - sec))
    return sum(1 for l in lines if " ERROR " in l and re.match(r"\d{4}-\d\d-\d\d ", l) and l[:19] >= since)


def diag_text(s=""):
    """诊断文字：额度快照、在跑的任务（或单个任务的细节）、最近的报错；带 --errors 时交给 tasks_diag 按日期和类型归类。"""
    toks = (s or "").split()
    if toks and (toks[0] in ("errors", "error") or "--errors" in toks):
        days, detail, versions, i = 7, None, False, 0
        while i < len(toks):
            t = toks[i]
            if t == "--versions":
                versions = True; i += 1; continue
            if t == "--days" and i + 1 < len(toks):
                if not re.fullmatch(r"-?\d+", toks[i + 1]): return tk.tr("diag.errors.bad_days")
                days = int(toks[i + 1])
                if days < 1 or days > 60: return tk.tr("diag.errors.bad_days")
                i += 2; continue
            if t.startswith("--days="):
                if not re.fullmatch(r"-?\d+", t.split("=", 1)[1]): return tk.tr("diag.errors.bad_days")
                days = int(t.split("=", 1)[1])
                if days < 1 or days > 60: return tk.tr("diag.errors.bad_days")
                i += 1; continue
            if t == "--detail" and i + 1 < len(toks):
                if not re.fullmatch(r"-?\d+", toks[i + 1]): return tk.tr("diag.errors.bad_detail")
                detail = int(toks[i + 1]); i += 2; continue
            if t.startswith("--detail="):
                if not re.fullmatch(r"-?\d+", t.split("=", 1)[1]): return tk.tr("diag.errors.bad_detail")
                detail = int(t.split("=", 1)[1]); i += 1; continue
            i += 1
        return tk.diag_errors_text(days=days, detail=detail, versions=versions)
    out = []
    out.append(tk.quota_text() or T('额度：还没有数据（任务跑起来后才有）。'))
    if s:
        t, cands = tk.resolve(s)
        if not t: raise LookupError(T('没有这个任务。') if len(cands) < 2 else T('有好几个：') + T('、').join(tk.ref(x) for x in cands))
        res, peak = tk.unit_result(t)
        out.append(T('{0} {1}：{2}，第 {3} 轮，单元 {4}', tk.ref(t), t['title'], tk.LABEL.get(t['status'], t['status']), t.get('turn', 0), t.get('unit') or T('无')) + (T('，结束原因 {0}', res) if res else "") + (T('，内存峰值 {0}', peak) if peak else "")
                   + T('，已用 {0} 美元当量', t.get('cost') or 0))
        out += [f"  {tk.tzfmt('%H:%M', e.get('ts') or 0)} {e['kind']}" + T('：') + ((e.get('text') or '').splitlines()[0][:120] if e.get('text') else '')
                for e in tk.events(t["id"])[-8:]]
    else:
        act = [t for t in tk.all_tasks() if t["status"] in tk.ACTIVE]
        out.append(T('在跑的任务：') + (T('、').join(tk.ref(t) + T('（') + str(tk.LABEL.get(t['status'])) + T('）') for t in act) or T('没有')))
    pilot = agents.report(tk._me())
    if pilot and not s: out.append(pilot)
    try:
        lines = open(os.path.join(tk.ROOT, "logs", "bridge.log"), encoding="utf-8", errors="replace").read().splitlines()[-3000:]
        bad = [l[:200] for l in lines if " ERROR " in l or " WARNING " in l][-8:]
        out.append(T('服务日志里最近的报错：') + ("\n  " + "\n  ".join(bad) if bad else T('没有')))
    except OSError: pass
    return "\n".join(out)
