"""花费和额度：每轮记花费、订阅 5 小时和 7 天窗口、检查点估算。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
"""
import json, os, time, uuid

tk: object   # tasks.py 加载本模块前放进来
agents, fsio = tk.agents, tk.fsio   # tasks 里一次绑好、不再换的模块

__all__ = ["spend_add", "spent_since", "spent_today", "quota_note", "quota", "quota_hit", "quota_over", "quota_paused", "quota_park", "to_agent", "left_text", "quota_text", "quota_line", "quota_alerts", "budget_basis", "checkpoint_text"]


def spend_add(tid, usd):
    if usd <= 0: return
    os.makedirs(tk.STORE, exist_ok=True)
    with tk._Lock(os.path.join(tk.STORE, ".lock")):
        with fsio.opened(os.path.join(tk.STORE, "spend.jsonl")) as f:
            f.write(json.dumps({"day": tk.bjtime("%Y-%m-%d"), "at": int(time.time()), "task": tid, "usd": round(usd, 4)}) + "\n")


def spent_since(ts):
    """{任务号: 从 ts 起入账的花费}。一轮跑完才入账，在跑的这一轮不在里面；2026-11-25 之前的记录没有时间，不算。"""
    out = {}
    try:
        with open(os.path.join(tk.STORE, "spend.jsonl")) as f:
            for l in f:
                try: r = json.loads(l)
                except ValueError: continue
                if (r.get("at") or 0) >= ts: out[r.get("task")] = out.get(r.get("task"), 0) + (r.get("usd") or 0)
    except FileNotFoundError: pass
    return out


def spent_today():
    day, total = tk.bjtime("%Y-%m-%d"), 0.0
    try:
        with open(os.path.join(tk.STORE, "spend.jsonl")) as f:
            for l in f:
                if l.strip():
                    r = json.loads(l)
                    if r.get("day") == day: total += r.get("usd") or 0
    except FileNotFoundError: pass
    return total


def quota_note(info):
    info = info or {}
    w, k = dict(info.get("unifiedWindows") or {}), info.get("rateLimitType")
    if info.get("status") == "rejected" and k and not info.get("isUsingOverage"):   # 按模型分的窗口不在 unifiedWindows 里，也记上
        w = w or dict(tk.quota().get("windows") or {})
        w[k] = dict(w.get(k) or {}, status="rejected", utilization=1, resetsAt=info.get("resetsAt") or time.time() + 1800)
    if not w: return
    os.makedirs(tk.STORE, exist_ok=True)
    fsio.write_json(tk.QUOTA, {"at": time.time(), "windows": w})


def quota():
    try:
        with open(tk.QUOTA) as f: return json.load(f)
    except (FileNotFoundError, ValueError): return {}


def quota_hit(o):
    """这个结果是不是撞了订阅额度。是就保证快照里有一个用完的窗口，bridge 下一拍就暂停。"""
    if not o or not o.get("is_error") or (o.get("api_error") != "usage_limit_reached" and not tk.LIMIT_RE.match(o.get("result") or "")): return False
    if not any(x[2] for x in tk.quota_over()):
        tk.quota_note({"status": "rejected", "rateLimitType": "five_hour", "resetsAt": time.time() + 1800, "unifiedWindows": tk.quota().get("windows")})
    return True


def quota_over(q=None, now=None, on=()):
    """[(窗口, 刷新时间, 是不是已经用完, 用量)]：要暂停的窗口。on 是已经为它暂停的窗口：用量要回落 5 个点才算缓过来，免得来回跳。"""
    q, now, out = q if q is not None else tk.quota(), now or time.time(), []
    line = float(tk.T.get("quota_pause", 0.95) or 0)
    for k, w in (q.get("windows") or {}).items():
        u, reset, dead = w.get("utilization") or 0, w.get("resetsAt") or 0, w.get("status") == "rejected"
        if reset + tk.QUOTA_MARGIN_S <= now or not line: continue
        if dead or u >= line - (0.05 if k in on else 0) - 1e-9: out.append((k, reset, dead, u))
    return out


def quota_paused():
    """bridge 写的暂停状态；没暂停返回 None。"""
    try:
        with open(tk.PAUSE) as f: p = json.load(f)
    except (OSError, ValueError): return None
    return p if p.get("on") else None


def quota_park(tid, **kv):
    """额度不够：退回排队，会话和工作树都留着，恢复后接着跑。不发事件，不算失败。"""
    t = tk.load(tid) or {}
    try: return tk.update(tid, _from="running", status="approved", quota_hold=time.time(), quota_turn=(t.get("turn") or 0) + 1, wait_why="等额度恢复", **kv)
    except tk.InvalidTransition: return None


def to_agent(tid, name="zcode"):
    """额度不够时换另一个智能体接着干（Claude → ZCode）。摘要不叫 Claude 写，用 git 记录和待办补。返回没换成的原因，空串是换好了。
    原来的工作树挪到旁边留着（没进 Git 的产物不丢），新智能体从分支上另开一份。"""
    t = tk.load(tid)
    why = agents.movable(tk._me(), t, name)
    if why: return why
    if t["status"] != "approved": return "不在排队"
    if tk.alive(t):
        tk.stop(t)
        if tk.alive(t): return "上一轮还没停下来，过一会儿再换"
    wt, b, note = t["worktree"], t["branch"], ""
    if os.path.isdir(wt + ".claude"): return "已经换过一次"
    if os.path.isdir(wt):
        if tk.git(wt, "symbolic-ref", "--short", "HEAD").stdout.strip() != b: return "工作树不在任务分支上（可能停在变基中途）"
        tk.git(wt, "add", "-A")
        if tk.git(wt, "diff", "--cached", "--quiet").returncode:
            r = tk.git(wt, "-c", "user.name=yonty-bot", "-c", "user.email=yonty-bot@localhost", "commit", "-qm", "wip：换人前的存档", "--no-verify")
            if r.returncode: return "没提交的改动存不下来：" + (r.stderr or r.stdout).strip()[-150:]
        base = t.get("base") or "HEAD"
        note = tk.cut(tk.git(wt, "log", "--oneline", f"{base}..HEAD").stdout + tk.git(wt, "diff", "--stat", f"{base}...HEAD").stdout, 2500)
        r = tk.git(wt, "checkout", "-q", "--detach")
        if r.returncode == 0: r = tk.git(t["repo"], "worktree", "move", wt, wt + ".claude")
        if r.returncode:
            tk.git(wt, "checkout", "-q", b); return "工作树挪不开：" + r.stderr.strip()[-150:]
    got = [x for x in tk.inbox_items(tid) if x.get("kind", "指令") == "指令"]
    old, conf = tk.agent_of(t).label, tk.agents.profile(tk._me(), name, probe=False).get("conf") or {}
    takeover = (f"\n[换人接手] 这个任务先由 {old}（{t.get('model')}）做，额度用完了，现在换你接着做。已有的提交都在分支上（没提交的存成了一个“wip”提交），"
                f"先看 git log、git diff 再动手。\n" + (f"之前收到过的指令，编号 {'、'.join('i%d' % x['n'] for x in got)}，开工前逐条用 inbox 命令重新取一遍。\n" if got else "")
                + "待办清单：" + "；".join(f"{x.get('content')}（{x.get('status')}）" for x in t.get("todos") or []) + f"\n分支上的改动：\n{note}\n") if t.get("session_started") else t.get("takeover", "")
    tk.update(tid, agent=name, model=conf.get("model"), effort=conf.get("effort", "high"), agent_back={"model": t.get("model"), "effort": t.get("effort")},
           moved=tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + b).returncode == 0, session_id=str(uuid.uuid4()), session_started=False, forked_from="", cost_base=-(t.get("cost") or 0),
           takeover=takeover, scope="", verify_round=0, next_prompt=None, quota_hold=None, wait_why="", auto_model=True)
    tk.decide("换智能体接手", task=tk.ref(t), why="Claude 额度不够，主人要换")
    return ""


def left_text(sec):
    """还剩多久：2 天 3 小时、1 小时 48 分、12 分、不到 1 分钟。"""
    m = int(sec // 60)
    if m < 1: return "不到 1 分钟"
    d, h, m = m // 1440, m // 60 % 24, m % 60
    if d: return f"{d} 天" + (f" {h} 小时" if h else "")
    return (f"{h} 小时" + (f" {m} 分" if m else "")) if h else f"{m} 分"


def quota_text(q=None, now=None):
    """额度还剩多少、多久后刷新。所有给人看额度的地方都用它；快照超过 30 分钟才说是多久前的。"""
    q, now, out = q if q is not None else tk.quota(), now or time.time(), []
    for k, n in (("five_hour", "5 小时"), ("seven_day", "7 天")):
        w = (q.get("windows") or {}).get(k)
        if not w: continue
        r = w.get("resetsAt") or 0
        if r and r <= now: out.append(f"{n}额度：已经刷新，还没有新数据"); continue
        out.append(f"{n}额度：剩 {max(0, round((1 - (w.get('utilization') or 0)) * 100))}%" + (f"，{tk.left_text(r - now)}后刷新" if r else ""))
    if not out: return ""
    old = now - (q.get("at") or now)
    return "\n".join(out) + (f"\n（{tk.left_text(old)}前的数据）" if old > 1800 else "")


def quota_line(q=None):
    return tk.quota_text(q)


def quota_alerts(q=None, now=None):
    """[(窗口, 用量, 重置时间, 说明)]：5 小时窗口快满了、用得比时间快很多（five_hour_pace），或 7 天窗口照现在的速度撑不到重置。只提醒，不停。"""
    q, now, a, out = q or tk.quota(), now or time.time(), tk.T.get("quota_alert") or {}, []
    for k, w in (q.get("windows") or {}).items():
        u, reset = w.get("utilization") or 0, w.get("resetsAt") or 0
        if k == "five_hour" and u >= a.get("five_hour", 0.85):
            out.append((k, u, reset, f"5 小时额度只剩 {max(0, round((1 - u) * 100))}%"))
        elif k == "five_hour" and reset > now and u >= 0.25 and a.get("five_hour_pace", 1.5) and now - (q.get("at") or now) <= 600:   # 快照过了 10 分钟就不提，免得服务重启、活都停了还拿旧数说事。   # 2026-11-25 主人定：才过 1 小时用了 40% 这种就该提醒。回放 11-21~25 十四个窗口，1.5 响 3 次
            sec = max(60, tk.WINDOW_S[k] - (reset - min(q.get("at") or now, now)))   # 快照那一刻窗口开了多久
            if u / (sec / tk.WINDOW_S[k]) >= a.get("five_hour_pace", 1.5) - 1e-9:
                out.append(("five_hour_pace", u, reset, f"5 小时额度才过 {tk.left_text(sec)}，已经用了 {u:.0%}，照这个速度再过 {tk.left_text(sec * (1 - u) / u)}就用完"))
        if k == "seven_day" and reset > now:
            elapsed = 1 - (reset - now) / tk.WINDOW_S[k]
            if elapsed > 0.05 and u >= 0.3 and u / elapsed >= a.get("seven_day_pace", 1.1):
                out.append((k, u, reset, f"7 天额度剩 {max(0, round((1 - u) * 100))}%，时间才过 {elapsed:.0%}，照这个速度撑不到刷新"))
    return out


def budget_basis(role, model):
    done = [t for t in tk.all_tasks() if t.get("status") == "done" and (t.get("cost") or 0) > 0]
    follow = "跟随 Claude Code 自身设置"
    pools = ((lambda t: t.get("role") == role and t.get("model") == model, f"{role or '没分角色'}·{model or follow}"),
             (lambda t: t.get("model") == model, model or follow))
    for ok, what in pools:
        c = sorted(t["cost"] for t in [t for t in done if ok(t)][-10:])
        if len(c) >= 2:
            med = c[len(c) // 2]
            return max(1.0, round(med * tk.T["budget_factor"], 1)), f"同类（{what}）最近 {len(c)} 个任务花费中位数 {med:.1f}，乘 {tk.T['budget_factor']}"
    return float(tk.T["budget_default"]), "还没有同类任务的记录，先用默认值"


def checkpoint_text(t, cost, text=""):
    nb = round(max(cost * 1.5, cost + 5))
    return (f"结论：到检查点（已用 {cost} 美元当量，派活时估的是 {t.get('budget')}：{t.get('budget_why', '')}）。"
            f"停在这里，分支和会话都留着。\n要接着干：主控用 tasks.py instruct --task {tk.ref(t)}，正文写“继续，预算加到 {nb}”；人直接回 {tk.ref(t)} 继续。\n\n{text}").strip()
