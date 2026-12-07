"""收尾：验证闸门、清理已合并任务的工作树和分支、建草稿合并请求、诊断。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
"""
import hashlib, json, os, re, shlex, subprocess, sys, time

tk: object   # tasks.py 加载本模块前放进来
agents, fsio, gate = tk.agents, tk.fsio, tk.gate   # tasks 里一次绑好、不再换的模块

__all__ = ["guard_check", "Verdict", "take_ctl", "run_verify", "_gate_once", "SECRET", "watch_turn", "overdue_open", "gate_text", "merged_why", "cleanup", "mr_cmd", "_api", "create_mr", "svc_turn", "recent_errors", "diag_text"]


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
    o = t["origin"]
    env = tk.hook_env(owner, False, o.get("chat_id", ""), o.get("channel", "feishu"), t["id"])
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
            if r.returncode == 2: return (r.stderr or "被护栏拦下").strip()[-300:]
            if r.returncode:
                detail = (r.stderr or r.stdout or "").strip()[-180:]
                return tk.tr("verify.hook_error", rc=r.returncode, tail=("。输出：" + detail) if detail else "")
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
        if c: fsio.write_json(os.path.join(tk.tdir(tid), "task.json"), tk.members.check_refs(tk._me(), t, tk.tr("member.where_task"), tk.members._read(os.path.join(tk.tdir(tid), "task.json"))), 1)
    return c


def run_verify(t, cmd=None):
    """在工作树里跑验证命令（默认派活定的那条），返回 Verdict。到 verify_timeout_min 没跑完叫上级处置，不直接判死；重测试排队，排队不计时。"""
    tid, main = t["id"], cmd is None
    for _ in range(6):   # 上级让重跑的最多再跑 5 次
        if main: cmd = (tk.load(tid) or {}).get("verify") if _ else t["verify"]   # 重跑时读最新的：上级可能换了命令
        why = tk.guard_check(cmd, t)
        if why: return tk.Verdict(False, "验证命令被护栏拦下：" + why, "infra")
        box = tk.sandbox(t)   # 定时运行的验证命令跟运行在同一个沙箱里；普通任务是 []
        if box is None: return tk.Verdict(False, f"定时任务的验证命令要在沙箱里跑，可沙箱没搭成：{tk.box_why(t)}", "infra")
        r, log = tk._gate_once(t, cmd, box)
        if r["kind"] != "rerun": break
    else: return tk.Verdict(False, "重跑了 5 次还没有结果", "infra")
    names = gate.failed_names(log) if r["kind"] == "fail" else []
    out = gate.tail(log) or f"（没有输出，退出码 {r['code']}）"
    if names: out = "失败的测试：" + "、".join(names[:15]) + (f" 等 {len(names)} 个" if len(names) > 15 else "") + "\n" + out
    if r["kind"] in ("infra", "gone"):
        slow = sorted(gate.segments(log + ".trace", time.time()), key=lambda x: -x[1])[:3]
        out = r["why"] + (("\n耗时最长的几段：" + "；".join(f"{c} {s:.0f} 秒" for c, s in slow)) if slow else "") + f"\n完整输出：{log}\n输出末尾：\n{tk.cut(out, 800, True)}"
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
            if c and c["act"] == "按失败收": return {"kind": "infra", "why": f"排队等重测试的时候{c.get('who', '上级')}让按失败收：{c.get('why')}", "code": None, "secs": 0}, log
            if c and c["act"] == "重跑": return {"kind": "rerun", "why": "", "code": None, "secs": 0}, log   # 换了验证命令：按新命令重新排
            if not alive(): return {"kind": "gone", "why": "任务已经不在跑了", "code": None, "secs": 0}, log
            time.sleep(3)
        tk.update(tid, _touch=False, gate=dict(st, at=time.time()))
        def ask(level, secs, seg):
            tk.update(tid, _touch=False, gate=dict((tk.load(tid) or {}).get("gate") or st, asked=time.time(), level=level))
            quiet = int((time.time() - os.path.getmtime(log)) // 60)
            tk.event(tid, "overdue" if level == 1 else "overdue2",
                  f"第 {n} 次验证跑了 {int(secs // 60)} 分钟还没完，没停，等你处置。\n命令：{gate.mask(cmd, 300)}\n" + (f"正跑到：{seg[0]}（{seg[1]:.0f} 秒）\n" if seg[0] else "")
                  + (f"{quiet} 分钟没有新输出\n" if quiet >= 2 else "一直有新输出\n") + f"输出末尾：\n{tk.SECRET(gate.tail(log, 800))}\n完整输出：{log}")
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
                tk.update(tid, status="failed", **({} if (tk.load(tid) or {}).get("agent_out") else {"agent_out": "infra"})); tk.event(tid, "failed", f"结论：BLOCKED（{c.get('who', '上级')}让按失败收：{c.get('why')}）"); p.terminate(); return
            if c or (level and now - asked > hard_after):
                st.trouble = tk.tr("tasks.turn_timeout", duration=tk.present.fmt_duration(limit, tk.LANG)) + "，" + (f"{c.get('who', '上级')}让换人重来" if c else "没人处置"); p.terminate(); return
            if now < due: continue
            if not level: asked, level = now, 1
            elif level == 1 and now - asked >= gate.ASK_MIN * 60: level = 2
            else: continue
            tk.update(tid, _touch=False, turn_over={"asked": asked, "level": level}, ctl=None)
            x = tk.load(tid) or {}
            if tk.member_perm_scope(x): tail = tk.tr("tasks.timeout_perm_scope")   # 带已批权限范围的成员任务不换智能体：别说“重跑会换谁”
            else:
                choice, _, _ = tk.handover_choice(x)
                if choice.get("ok"):
                    cls = tk.agents.AGENTS.get(choice["agent"])
                    tail = tk.tr("tasks.timeout_builtin") if getattr(cls, "builtin", False) else tk.tr("tasks.timeout_next", agent=getattr(cls, "label", choice["agent"]))
                else: tail = tk.tr("tasks.timeout_none")
            tk.event(tid, "overdue" if level == 1 else "overdue2", f"{tk.agent_of(x).label} 这一轮超过 {tk.present.fmt_duration(limit, tk.LANG)}，没停，等你处置。已调工具 {x.get('tools', 0)} 次，"
                  f"最近一次 {x.get('last_tool') or '没有'}（{tk.present.fmt_time(x.get('last_tool_at'), tk.LANG, now=now)}）。" + tail)
    finally:
        if (tk.load(tid) or {}).get("turn_over"): tk.update(tid, _touch=False, turn_over=None)


def overdue_open(t):
    """这个任务现在有没有等处置的超时。"""
    return t.get("status") == "running" and bool((t.get("gate") or {}).get("asked") or t.get("turn_over") or (t.get("stuck") or {}).get("asked"))


def gate_text(t, full=False):
    if t.get("hold") and t.get("status") == "waiting": return f"挂起：{t['hold']['why'][:80]}"
    g = t.get("gate") if t.get("status") == "running" else None
    if not g: return "超时等处置" if tk.overdue_open(t) else ""
    m = int((time.time() - g["at"]) // 60)
    if g.get("queued"): return f"第 {g['n']} 次验证排队，等别的全量测试" + (f" {m} 分钟" if full else "")
    seg = (gate.segments(g["log"] + ".trace") or [("", 0)])[-1]
    return f"第 {g['n']} 次验证" + ("超时等处置" if g.get("asked") else "中") + (f"，{m} 分钟" + (f"，跑到 {seg[0]}" if seg[0] else "") if full else "")


def merged_why(t):
    """任务分支合进去了没有：先问代码平台（squash 合并在 git 里看不出来，要合并请求的头正好是现在的分支头），再看分支头是不是目标分支的祖先。
    合进去了返回空串，否则返回原因。"""
    repo, b = t["repo"], t["branch"]
    tk.git(repo, "fetch", "--quiet", "origin")
    tip = (tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + b + "^{commit}").stdout.strip()
           or tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + b + "^{commit}").stdout.strip())
    if not tip: return ""   # 分支本地、远端都没了：只剩工作树要删
    if "github.com" in tk.git(repo, "remote", "get-url", "origin").stdout:   # 跟 create_mr 一样认 GitHub
        try:
            r = subprocess.run(["gh", "pr", "list", "--head", b, "--state", "merged", "--json", "number,headRefOid", "--limit", "10"],
                               cwd=repo, capture_output=True, text=True, timeout=60)
            prs = json.loads(r.stdout or "[]") if r.returncode == 0 else []
        except (OSError, ValueError, subprocess.TimeoutExpired): prs = []
        if any(p.get("headRefOid") == tip for p in prs): return ""
        if prs: return "的合并请求合进去以后，分支上又有新提交"
    tg = tk.default_branch(repo, t.get("target"))
    ref_ = tk.branch_ref(repo, tg)
    if tk.git(repo, "merge-base", "--is-ancestor", tip, ref_).returncode == 0: return ""
    if tk.content_merged(repo, tip, ref_): return ""   # squash 合并，没有合并请求可查的本地仓（#85）
    return f"的分支 {b} 还没合进 {tg}（查过合并请求、提交记录和内容）"


def cleanup(t):
    """删掉已合并任务的工作树、本地和远端的 bot/ 分支。权限按任务记录：主人派的才删，不看这一轮是谁（#68：主控处理投递那一轮不带主人身份）。
    幂等：清过的再清说已经清过。返回 (成没成, 说明)。"""
    n = tk.ref(t)
    if t.get("cleaned"): return True, f"{n} 已经清理过了"
    if not (t.get("requester") or {}).get("owner"): return False, f"{n} 不是{tk.OWNER_NAME}派的，它的工作树和分支服务不删"
    if t["status"] not in ("done", "cancelled"): return False, f"{n} {tk.LABEL.get(t['status'], t['status'])}，做完或取消了才能清"
    b = t.get("branch") or ""
    if not b.startswith("bot/"): return False, f"{n} 的分支 {b or '（没有）'} 不是 bot/ 开头的，不删"
    wt, root = os.path.realpath(t.get("worktree") or ""), os.path.realpath(tk.TASK_ROOT)
    if t.get("worktree") and not wt.startswith(root + os.sep): return False, f"{n} 的工作树不在 {tk.TASK_ROOT} 下，不删"
    tm = tk._mod_team()
    if t.get("plan") and not t.get("schedule") and tm.plan_open(tk._me(), t.get("project"), t["plan"]):
        return False, f"方案“{t['plan']}”还开着，{n} 以后可能还要接着做（返修、发版），这个版本收尾后再清"
    live = [x for x in tk.all_tasks() if x["id"] != t["id"] and x["status"] in tk.ACTIVE + ("pending",)
            and (x.get("branch") == b or (t.get("plan") and x.get("plan") == t["plan"] and x.get("project") == t.get("project") and t["title"] in (x.get("deps") or [])))]
    if live: return False, f"还有没完的任务指着 {n}：" + "、".join(tk.ref(x) for x in live)
    why = tk.merged_why(t)
    if why: return False, f"{n}{why}，不删"
    done = []
    if os.path.isdir(t.get("worktree") or "") or os.path.isdir((t.get("worktree") or "") + ".claude"):
        ok, err = tk.remove_worktree(t)
        if not ok: return False, f"{n} 的工作树删不掉（{err}），可能有没提交的改动，先看一眼"
        done.append("工作树")
    tk.git(t["repo"], "worktree", "prune")
    if tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + b).returncode == 0:
        r = tk.git(t["repo"], "branch", "-D", b)
        if r.returncode: return False, f"{n} 的本地分支 {b} 删不掉：{r.stderr.strip()[-200:]}"
        done.append(f"本地分支 {b}")
    if tk.git(t["repo"], "ls-remote", "--exit-code", "--heads", "origin", b).returncode == 0:
        r = tk.git(t["repo"], "push", "--quiet", "origin", "--delete", b)
        if r.returncode: return False, f"{n} 的远端分支 {b} 删不掉：{r.stderr.strip()[-200:]}" + (f"（{'、'.join(done)}已经删了）" if done else "")
        done.append("远端分支")
    tk.update(t["id"], _touch=False, cleaned=time.time())
    tk.decide("清理任务", task=n, branch=b, why="、".join(done) or "没有要删的")
    return True, f"清理了 {n}：" + ("、".join(done) if done else "工作树和分支本来就没了") + "。以后不能再叫它接着做，要改就派新任务。"


def mr_cmd(t, base="", relay=False):
    tg = t.get("target") or ("" if t.get("base_branch") else base.split("/", 1)[1] if base.startswith("origin/") else "")
    return (f"cd {t['repo']} && git push -u origin {t['branch']} && " if relay and t.get("clone") else "") + f"python3 {os.path.abspath(tk.__file__)} mr --title '<标题>' --body-file <说明文件>" + (f" --target {tg}" if tg else "") + (f" --branch {t['branch']}" if relay and t.get("clone") else "")


def _api(method, url, body=None):
    import urllib.request
    tok = open(tk.X(tk.CODEUP_TOKEN)).read().strip()
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"x-yunxiao-token": tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Codeup 接口 {e.code}：{e.read().decode(errors='replace')[:300]}")


def create_mr(argv, owner=False):
    """建草稿合并请求，返回给人看的文字，建不成抛 SystemExit。owner：主人私聊触发、服务自己执行（[服务命令] mr），不限 bot/ 分支；
    命令行来的一律 False。"""
    import argparse, urllib.parse
    ap = argparse.ArgumentParser(prog="tasks.py mr", description="在当前 git 工作树里，为当前分支建草稿合并请求")
    ap.add_argument("--title", required=True); ap.add_argument("--body-file"); ap.add_argument("--body", default="")
    ap.add_argument("--target", help="目标分支，默认仓库的默认分支")
    ap.add_argument("--branch", help="源分支，默认当前分支（云端任务没有本机工作树时用）")
    ap.add_argument("--repo", default=".", help="仓库目录，默认当前目录")
    a = ap.parse_args(argv)
    body, cwd = open(tk.X(a.body_file)).read() if a.body_file else a.body, os.path.realpath(tk.X(a.repo))
    ct = next((x for x in tk.all_tasks() if x.get("clone") and tk._under(cwd, [tk._rp(x["worktree"])])), None)
    if ct: cwd = ct["repo"]; a.branch = a.branch or ct["branch"]   # 定时运行的 clone 里不跑 git，到主仓库里用拉回来的分支
    branch = a.branch or tk.git(cwd, "branch", "--show-current").stdout.strip()
    if not branch: sys.exit("当前不在分支上")
    if next((x for x in tk.all_tasks() if tk.is_chat_task(x) and x.get("branch") == branch), None):
        sys.exit("这个分支属于对话的一轮（跟人说话，不是交付），不建合并请求。要交付改动，请主人派一个任务。")   # 5.0：服务端硬拦，不只写在提示词里
    if not owner and not branch.startswith("bot/"):
        sys.exit(f"命令行只能从 bot/ 开头的分支建合并请求（当前 {branch}）。{tk.OWNER_NAME}要从别的分支建：在{tk.OWNER_NAME}私聊的那一轮由主控跑 tasks.py mr --repo <仓库> --branch {branch} --title '<标题>'，服务按{tk.OWNER_NAME}的身份建")
    if tk.git(cwd, "ls-remote", "--exit-code", "--heads", "origin", branch).returncode != 0:
        sys.exit(f"远端还没有 {branch}，先 git push -u origin {branch}")
    url = tk.git(cwd, "remote", "get-url", "origin").stdout.strip()
    m = re.match(r"(?:https://|git@)([^/:]+)[/:](.+?)(?:\.git)?/?$", url)
    if not m: sys.exit("认不出远端地址")
    host, path = m.group(1).split("@")[-1], m.group(2)
    if host == "github.com":
        cmd = ["gh", "pr", "create", "--draft", "--head", branch, "--title", a.title, "--body", body or a.title]
        if a.target: cmd += ["--base", a.target]
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
        out = (r.stdout + r.stderr).strip()
        if r.returncode: raise SystemExit(out or r.returncode)
        return out
    if host != "codeup.aliyun.com": sys.exit(f"{host} 还不支持自动建合并请求，把分支名告诉派活人")
    org = path.split("/")[0]
    repo = tk._api("GET", f"{tk.CODEUP_API}/{org}/repositories/{urllib.parse.quote(path, safe='')}")
    rid = repo.get("id")
    if not rid: sys.exit("查不到仓库")
    target = a.target or repo.get("defaultBranch") or "main"
    if target == branch: sys.exit("源分支和目标分支一样")
    r = tk._api("POST", f"{tk.CODEUP_API}/{org}/repositories/{rid}/changeRequests",
             {"title": a.title, "description": body or a.title, "sourceBranch": branch, "targetBranch": target,
              "sourceProjectId": rid, "targetProjectId": rid, "workInProgress": True})
    return f"草稿合并请求 !{r.get('localId')}：{branch} → {target}\n{r.get('detailUrl') or ''}"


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
    """诊断文字：额度快照、在跑的任务（或单个任务的细节）、最近的报错。服务的 /status 命令和上面的 diag 共用。"""
    out = []
    out.append(tk.quota_text() or "额度：还没有数据（任务跑起来后才有）。")
    if s:
        t, cands = tk.resolve(s)
        if not t: raise LookupError("没有这个任务。" if len(cands) < 2 else "有好几个：" + "、".join(tk.ref(x) for x in cands))
        res, peak = tk.unit_result(t)
        out.append(f"{tk.ref(t)} {t['title']}：{tk.LABEL.get(t['status'], t['status'])}，第 {t.get('turn', 0)} 轮，"
                   f"单元 {t.get('unit') or '无'}" + (f"，结束原因 {res}" if res else "") + (f"，内存峰值 {peak}" if peak else "")
                   + f"，已用 {t.get('cost') or 0} 美元当量")
        out += [f"  {tk.bjtime('%H:%M', e.get('ts') or 0)} {e['kind']}：{(e.get('text') or '').splitlines()[0][:120] if e.get('text') else ''}"
                for e in tk.events(t["id"])[-8:]]
    else:
        act = [t for t in tk.all_tasks() if t["status"] in tk.ACTIVE]
        out.append("在跑的任务：" + ("、".join(f"{tk.ref(t)}（{tk.LABEL.get(t['status'])}）" for t in act) or "没有"))
    pilot = agents.report(tk._me())
    if pilot and not s: out.append(pilot)
    try:
        lines = open(os.path.join(tk.ROOT, "logs", "bridge.log"), encoding="utf-8", errors="replace").read().splitlines()[-3000:]
        bad = [l[:200] for l in lines if " ERROR " in l or " WARNING " in l][-8:]
        out.append("服务日志里最近的报错：" + ("\n  " + "\n  ".join(bad) if bad else "没有"))
    except OSError: pass
    return "\n".join(out)
