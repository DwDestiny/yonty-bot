"""花费和额度：每轮记花费、订阅 5 小时和 7 天窗口、检查点估算。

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

import json, os, re, time, uuid

tk: object   # tasks.py 加载本模块前放进来
agents, fsio = tk.agents, tk.fsio   # tasks 里一次绑好、不再换的模块
INTENT_CONTINUE = tk.i18n.label("intent", "continue", "zh")
INTENT_QUESTION = tk.i18n.label("intent", "question", "zh")
INTENT_HOLD = tk.i18n.label("intent", "hold", "zh")
INTENT_NEW = tk.i18n.label("intent", "new", "zh")

__all__ = ["spend_add", "spent_since", "spent_today", "quota_note", "quota", "quota_hit", "quota_over", "quota_paused", "quota_park", "to_agent", "left_text", "quota_text", "quota_line", "quota_alerts", "adjust_budget_for_instruction", "budget_adjust_text", "budget_snapshot_text", "checkpoint_text", "owner_intent", "owner_progress_text", "pure_question", "tree_progress_text", "member_progress_text", "money_text" , "intent_question", "intent_hold", "owner_asks_progress"]


def spend_add(tid, usd):
    if usd <= 0: return
    os.makedirs(tk.STORE, exist_ok=True)
    with tk._Lock(os.path.join(tk.STORE, ".lock")):
        with fsio.opened(os.path.join(tk.STORE, "spend.jsonl")) as f:
            f.write(json.dumps({"day": tk.tzfmt("%Y-%m-%d"), "at": int(time.time()), "task": tid, "usd": round(usd, 4)}) + "\n")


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
    day, total = tk.tzfmt("%Y-%m-%d"), 0.0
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


def _status_paths(raw):
    out, rows, i = [], raw.split("\0"), 0
    while i < len(rows):
        row = rows[i]; i += 1
        if len(row) < 4: continue
        out.append(row[3:])
        if row[0] in "RC" or row[1] in "RC":
            if i < len(rows) and rows[i]: out.append(rows[i])
            i += 1
    return out


def to_agent(tid, name="zcode"):
    """额度不够时换另一个智能体接着干（Claude → ZCode）。摘要不叫 Claude 写，用 git 记录和待办补。返回没换成的原因，空串是换好了。
    原来的工作树挪到旁边留着（没进 Git 的产物不丢），新智能体从分支上另开一份。
    常驻成员的持久对话工作区不挪不拆：先重冻范围，按盘上形态读摘要；形态要切换且 _tmp 外有改动时先存档到主仓，失败就拒绝切换。"""
    t = tk.load(tid)
    if block := tk.may_switch_agent(t, name):   # 不许换：原因码记在任务上，也跟着回执给主人（P1b MR5，只取 SWITCH_REASONS）
        return tk.switch_refused(t, "EXPLICIT_AGENT", block, name)
    code, why = agents.movable(tk._me(), t, name, coded=True)   # 能力边界和 /model、失败交接同一条判定（movable 里调 switch_unfit）
    if why: return tk.switch_refused(t, code, why, name)   # 原因码空串（本来就不是 Claude 在做）也落账：note_switch_refusal 按 CAPABILITY_MISSING 记
    if t["status"] != "approved": return T('不在排队')
    if tk.alive(t):
        tk.stop(t)
        if tk.alive(t): return T('上一轮还没停下来，过一会儿再换')
    wt, b, note, wip = t["worktree"], t["branch"], "", ""
    persistent = tk.is_persistent_chat_worktree(t)
    new_scope = scope_why = fid = ""
    disk_clone = False
    if persistent:
        new_scope, scope_why, fid = tk.refreeze_scope(t, name, "quota")
        if scope_why: return tk.switch_refused(t, "CAPABILITY_MISSING", tk.tr("tasks.handover_scope_failed", why=scope_why), name)
        disk_clone = os.path.isdir(os.path.join(wt, ".git"))
        probe = dict(t, agent=name, **({"scope": new_scope} if new_scope else {}))
        need_clone = bool(probe.get("schedule") or (probe.get("scope") and not tk.default_scope(probe)) or tk.agent_of(probe).boxed)
        if os.path.isdir(wt):
            base = t.get("base") or "HEAD"
            t_box = tk.persistent_clone_box_task(t) if disk_clone else t
            if disk_clone:
                note = tk.cut(tk.clone_git(t_box, "log", "--oneline", f"{base}..HEAD") + tk.clone_git(t_box, "diff", "--stat", f"{base}...HEAD"), 2500)
            else:
                note = tk.cut(tk.git(wt, "log", "--oneline", f"{base}..HEAD").stdout + tk.git(wt, "diff", "--stat", f"{base}...HEAD").stdout, 2500)
            if disk_clone != need_clone:
                if disk_clone:
                    st = tk.clone_git(t_box, "status", "--porcelain", "-z", result=True)
                    if st is None: return T('没提交的改动存不下来：') + tk.box_why(t_box)
                    if st.returncode: return T('没提交的改动存不下来：') + (st.stderr or st.stdout).strip()[-150:]
                else:
                    st = tk.git(wt, "status", "--porcelain", "-z")
                    if st.returncode: return T('没提交的改动存不下来：') + (st.stderr or st.stdout).strip()[-150:]
                if any(not (p == "_tmp" or p.startswith("_tmp/")) for p in _status_paths(st.stdout)):
                    wip, arch_why = tk.archive_wip(t)
                    if arch_why: return T('没提交的改动存不下来：') + arch_why
                    b = t.get("branch") or b
    else:
        if os.path.isdir(wt + ".claude"): return T('已经换过一次')
        if os.path.isdir(wt):
            if tk.git(wt, "symbolic-ref", "--short", "HEAD").stdout.strip() != b: return T('工作树不在任务分支上（可能停在变基中途）')
            tk.git(wt, "add", "-A")
            if tk.git(wt, "diff", "--cached", "--quiet").returncode:
                r = tk.git(wt, "-c", "user.name=yonty-bot", "-c", "user.email=yonty-bot@localhost", "commit", "-qm", T('wip：换人前的存档'))
                if r.returncode: return T('没提交的改动存不下来：') + (r.stderr or r.stdout).strip()[-150:]
                wip = tk.git(wt, "rev-parse", "--short", "HEAD").stdout.strip()
            base = t.get("base") or "HEAD"
            note = tk.cut(tk.git(wt, "log", "--oneline", f"{base}..HEAD").stdout + tk.git(wt, "diff", "--stat", f"{base}...HEAD").stdout, 2500)
            r = tk.git(wt, "checkout", "-q", "--detach")
            if r.returncode == 0: r = tk.git(t["repo"], "worktree", "move", wt, wt + ".claude")
            if r.returncode:
                tk.git(wt, "checkout", "-q", b); return T('工作树挪不开：') + r.stderr.strip()[-150:]
    got = [x for x in tk.inbox_items(tid) if x.get("kind", "指令") == "指令"]
    old, conf = tk.agent_of(t).label, tk.agents.profile(tk._me(), name, probe=False).get("conf") or {}
    wip_text = (T('它没提交的改动存成任务分支 {0} 上的 wip 提交 {1}。', b, wip) if wip else "")
    takeover = (T('\n[换人接手] 这个任务先由 {0}（{1}）做，额度用完了，现在换你接着做。已有的提交都在分支上。', old, t.get('model')) + wip_text + T('先看 git log、git diff 再动手。\n') + (T('之前收到过的指令，编号 {0}，开工前逐条用 inbox 命令重新取一遍。\n', T('、').join('i%d' % x['n'] for x in got)) if got else "")
                + T('待办清单：') + T('；').join(f"{x.get('content')}（{x.get('status')}）" for x in t.get("todos") or []) + T('\n分支上的改动：\n{0}\n', note)) if t.get("session_started") else t.get("takeover", "")
    if not persistent:
        new_scope, scope_why, fid = tk.refreeze_scope(t, name, "quota")   # 换家不清范围（P1b MR5）：按成员重新冻结同一份，冻结不了就不挪
        if scope_why: return tk.switch_refused(t, "CAPABILITY_MISSING", tk.tr("tasks.handover_scope_failed", why=scope_why), name)
    tk.update(tid, agent=name, model=conf.get("model"), effort=conf.get("effort", "high"),
              agent_back={"model": t.get("model"), "effort": t.get("effort")},
              moved=(False if persistent else tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + b).returncode == 0),
              session_id=str(uuid.uuid4()), session_started=False, forked_from="", cost_base=-(t.get("cost") or 0),
              takeover=takeover, handover_wip=wip,
              **({"scope": new_scope, "scope_freeze": fid} if new_scope else {}),
              **({"clone": disk_clone if os.path.isdir(wt) else bool(t.get("clone"))} if persistent else {}),
              verify_round=0, next_prompt=None, quota_hold=None, wait_why="", auto_model=True, agent_auto=True)   # 额度不够系统挪过去的：接不了时 may_switch_agent 许换；wip 提交的短哈希记在任务上
    tk.decide(T('换智能体接手'), task=tk.ref(t), why=T('Claude 额度不够，主人要换'))
    return ""


def left_text(sec):
    """还剩多久：统一走 present.fmt_duration（2 天 3 小时、1 小时 48 分钟、12 分钟、不到 1 分钟）。"""
    return tk.present.fmt_duration(sec, tk.LANG)


def quota_text(q=None, now=None):
    """额度还剩多少、多久后刷新。所有给人看额度的地方都用它；快照超过 30 分钟才说是多久前的。"""
    q, now, out = q if q is not None else tk.quota(), now or time.time(), []
    for k, n in (("five_hour", T('5 小时')), ("seven_day", T('7 天'))):
        w = (q.get("windows") or {}).get(k)
        if not w: continue
        r = w.get("resetsAt") or 0
        if r and r <= now: out.append(T('{0}额度：已经刷新，还没有新数据', n)); continue
        out.append(T('{0}额度：剩 {1}%', n, max(0, round((1 - (w.get('utilization') or 0)) * 100))) + (T('，{0}后刷新', tk.left_text(r - now)) if r else ""))
    if not out: return ""
    old = now - (q.get("at") or now)
    return "\n".join(out) + (T('\n（{0}前的数据）', tk.left_text(old)) if old > 1800 else "")


def quota_line(q=None):
    return tk.quota_text(q)


def quota_alerts(q=None, now=None):
    """[(窗口, 用量, 重置时间, 说明)]：5 小时窗口快满了、用得比时间快很多（five_hour_pace），或 7 天窗口照现在的速度撑不到重置。只提醒，不停。"""
    q, now, a, out = q or tk.quota(), now or time.time(), tk.T.get("quota_alert") or {}, []
    for k, w in (q.get("windows") or {}).items():
        u, reset = w.get("utilization") or 0, w.get("resetsAt") or 0
        if k == "five_hour" and u >= a.get("five_hour", 0.85):
            out.append((k, u, reset, T('5 小时额度只剩 {0}%', max(0, round((1 - u) * 100)))))
        elif k == "five_hour" and reset > now and u >= 0.25 and a.get("five_hour_pace", 1.5) and now - (q.get("at") or now) <= 600:   # 快照过了 10 分钟就不提，免得服务重启、活都停了还拿旧数说事。   # 2026-11-25 主人定：才过 1 小时用了 40% 这种就该提醒。回放 11-21~25 十四个窗口，1.5 响 3 次
            sec = max(60, tk.WINDOW_S[k] - (reset - min(q.get("at") or now, now)))   # 快照那一刻窗口开了多久
            if u / (sec / tk.WINDOW_S[k]) >= a.get("five_hour_pace", 1.5) - 1e-9:
                out.append(("five_hour_pace", u, reset, T('5 小时额度才过 {0}，已经用了 {1}，照这个速度再过 {2}就用完', tk.left_text(sec), f"{u:.0%}", tk.left_text(sec * (1 - u) / u))))
        if k == "seven_day" and reset > now:
            elapsed = 1 - (reset - now) / tk.WINDOW_S[k]
            if elapsed > 0.05 and u >= 0.3 and u / elapsed >= a.get("seven_day_pace", 1.1):
                out.append((k, u, reset, T('7 天额度剩 {0}%，时间才过 {1}，照这个速度撑不到刷新', max(0, round((1 - u) * 100)), f"{elapsed:.0%}")))
    return out


def _intent_re(ident):
    """一类输入意图的匹配正则：词表在 i18n 的 budget_intent，代码里不另写一份。"""
    return "(" + "|".join(re.escape(x) for x in tk.i18n.aliases("budget_intent", ident)) + ")"


def _phrase_re(ident, start=False, end=False):
    """budget_intent 词表拼正则：中文按出现位置匹配，英文短语加词界，代码里不另写一份词。"""
    zh = [re.escape(x) for x in tk.i18n.aliases("budget_intent", ident, "zh")]
    en = [r"\b" + re.escape(x) + r"\b" for x in tk.i18n.aliases("budget_intent", ident, "en")]
    body = "|".join(zh + en)
    return ("^(?:" if start else "(?:") + body + (r")\s*$" if end else ")")


def _continue_zh_re():
    """中文“让接着干”的句首写法。词表拆成前缀、动作和“继续吗/继续不”的阻断词，形状跟原来的手写正则一致。"""
    zhon = lambda ident: tk.i18n.aliases("budget_intent", ident, "zh")
    plain = "|".join(re.escape(x) for x in zhon("continue_prefix_plain"))
    punct = "|".join(re.escape(x) + r"[，,]?\s*" for x in zhon("continue_prefix_punct"))
    prefix = "|".join(x for x in (plain, punct) if x)
    blockers = "|".join(re.escape(x) for x in zhon("continue_blocker"))
    first = "|".join(re.escape(x) + r"(?!" + blockers + ")" for x in zhon("continue_open"))
    more = "|".join(re.escape(x) for x in zhon("continue_more"))
    action = "|".join(x for x in (first, more) if x)
    return re.compile(r"^(?:" + prefix + r")?(?:" + action + r")")


def intent_question():
    return INTENT_QUESTION


def intent_hold():
    return INTENT_HOLD


def owner_intent(text):
    """主人一句话的意图，全仓库只有这里判：继续 / 只是问 / 先别动 / 新要求。
    停在检查点时，不是问句、不是叫停的话一律宽口径当继续；明确的追加工作或改动要求才算新要求。"""
    s = (text or "").strip()
    if not s: return INTENT_CONTINUE
    if re.match(_phrase_re("hold_start", start=True), s, re.I):
        return INTENT_HOLD
    ask = ("?" in s or "？" in s
           or bool(re.search(_phrase_re("question"), s, re.I))
           or bool(re.search(_phrase_re("question_end", end=True), s, re.I))
           or bool(re.match(_phrase_re("question_aux", start=True), s, re.I)))
    if ask or (re.search(_intent_re("status"), s, re.I) and not re.search(_intent_re("work"), s, re.I)): return INTENT_QUESTION
    z = re.sub(r"^[，,。\s]+", "", s)
    if (_continue_zh_re().match(z)
            or re.match(r"^(?:please\s+)?(?:continue|go ahead|carry on|go on|keep going)\b", z, re.I)
            or re.search(_phrase_re("continue_any"), s, re.I)):
        return INTENT_CONTINUE
    if re.search(_intent_re("work"), s, re.I) or re.search(_phrase_re("work_extra"), s, re.I):
        return INTENT_NEW
    return INTENT_CONTINUE


_ASK_PUNCT = r"[，,、。．.!！~～…\s]*"


def _ask_re(mark=False, named=False):
    """只问进度的封闭短句表，每一条和称呼、语气词都在 i18n 的 budget_intent 里，代码里不另写一份。
    整句 = 若干开头的称呼/语气词 + 表里的一句 + 若干句尾的语气词 + 标点；问号只许出现在最后。
    named=True 在最前面多留一个“名字：”的捕获组（who，可省略）：是不是成员名前缀由 _prefix_ok 另判，这里只管截出候选。
    mark=True 取 progress_ask_mark 那几句（“做完了？”）：它们本身是陈述的说法，带问号才算问，由调用处看匹配到的整句里有没有问号。"""
    on = lambda ident, lang: tk.i18n.aliases("budget_intent", ident, lang)
    zh = lambda ident: "|".join(on(ident, "zh"))
    en = lambda ident: "|".join(r"\b(?:" + x + r")\b" for x in on(ident, "en"))
    heads = [re.escape(w) for w in on("progress_head", "zh")] + [r"\b" + re.escape(w) + r"\b" for w in on("progress_head", "en")]
    tails = [re.escape(w) for w in on("progress_tail", "zh")] + [r"\b" + re.escape(w) + r"\b" for w in on("progress_tail", "en")]
    row = "progress_ask_mark" if mark else "progress_ask"
    sep = r"[\s，,、：:]*"
    return re.compile((r"(?P<who>(?:[^\s:：，,。！？!?]{1,20})\s*[：:，,]\s*)?" if named else "")   # 成员名前缀的候选（“Max：现在做到哪了”），对不对得上另判
                      + r"(?:" + sep + r"(?:" + "|".join(heads) + r")" + sep + r")*"
                      + r"(?:" + zh(row) + "|" + en(row) + r")"
                      + r"(?:" + sep + r"(?:" + "|".join(tails) + r"))*"
                      + _ASK_PUNCT + r"(?:[?？]+" + _ASK_PUNCT + r")?", re.I)   # 问号只许在最后一句的末尾：句中带问号的（做完了吗？做完就合并）整句对不上


def _prefix_ok(who, t=None):
    """逗号或冒号前面那一段能不能当成员名前缀剥掉：只认本项目在岗成员的名字或键（members.locate，只经名字入口）、项目短名、称呼（负责人等，i18n 的 progress_prefix）。
    对不上的（“把结果发我，现在做到哪了”的“把结果发我”）不剥，整句当正文。没给任务时分不出项目，只认实例里在岗的成员。"""
    w = (who or "").strip()
    if not w: return True   # 没有前缀
    word = re.sub(r"[\s:：，,]+$", "", w).strip()
    if not word: return True
    M = tk.members
    if M._norm(word) in {M._norm(x) for x in tk.i18n.aliases("budget_intent", "progress_prefix")}: return True   # 称呼
    if t and t.get("project") and word.casefold() == str(t["project"]).casefold(): return True   # 项目短名
    k = M.locate(tk, word)
    m = M.get(tk, k) if k else None
    return bool(m and m.get("status") == "active" and (t is None or tk._same_project(m, t)))


def owner_asks_progress(text, t=None):
    """主人这句话是不是整句只问任务的进度/状态：服务替成员答的只有这一种，三处入口（成员直达、引用回复、短名#N）都只认它。t 是被问的任务：成员名前缀只认它这个项目的。
    去掉对得上本项目成员的成员名前缀、称呼、语气词和标点以后，整句落在 i18n 的封闭短句表里才算（进展怎么样、做到哪了、做完了吗/没、好了没、搞定没、现在什么情况，含无标点的写法）。
    句子里只要还有别的内容（问原因、问设计、问历史、追加指令、要东西），一律整句送成员，不截、不拆：宁可多送，不许吞话。
    逗号前面对不上成员的（“把结果发我，现在做到哪了？”）是指令在前，不是成员名前缀：整句送成员。
    “做完了”这种不带问号的说法是陈述，不算问；带了问号（做完了？）才算。不看 owner_intent：“好了没”“搞定没”在那边是“继续”，在这里照样只问进度。"""
    s = (text or "").strip()
    if not s: return False
    for mark in (False, True):
        m = _ask_re(mark).fullmatch(s)   # 先按不带前缀判：称呼、语气词后面带逗号的（“老铁，做到哪了”）不算成员名前缀
        if not m: m = _ask_re(mark, named=True).fullmatch(s)
        if not m or not _prefix_ok(m.groupdict().get("who"), t): continue
        if not mark or "?" in s or "？" in s: return True
    return False


def pure_question(text, t=None):
    """单纯问进度（约定 2.9、4.5）：以 owner_asks_progress 的封闭短句表为准，不放宽（主幕僚“MR3 开工前”裁定 1）。
    句子里还有别的内容（问原因、问历史、追加指令、要东西）的不是：整句送成员或照路由走，不截、不拆、不吞。MR3 改的只是服务怎么答（照任务树答）。"""
    return tk.owner_asks_progress(text, t)


def tree_progress_text(root, node=None, pool=None, by_id=None, node_filter=None, entry_filter=None):
    """照任务树答进度（约定 2.14 短版）：根目标一行，下面一行一个当前节点（被顶替的旧尝试不列），末尾是最近一份报告的结论。
    node：问到的就是根下这个节点时，先说它自己（照旧是 owner_progress_text：状态加最近一条进展，回答以它的编号开头——#213 的矩阵用例钉着这个），
    再列它所在的件；升级前的自根工作节点只有它自己这一行。pool/by_id/node_filter/entry_filter：受限场景的可见池和内容过滤。"""
    if not root: return tk.tr("owner.progress.none")
    pool = tk.all_tasks() if pool is None else pool
    nodes = [x for x in tk.tree_nodes(root["id"], pool) if not x.get("superseded_by") and tk._node_ok(node_filter, x)]
    out = []
    if node is not None and node["id"] != root["id"]:
        out.append(tk.owner_progress_text(node)); out.append(tk.tr("tree.progress.in_tree"))
    for x in nodes:
        depth = max(int((x.get("tree") or {}).get("depth") or 0) - 1, 0) if x["id"] != root["id"] else 0
        if node is not None and x["id"] == node["id"]:
            if x["id"] == root["id"]: out.append(tk.owner_progress_text(x))
            continue
        st = tk.LABEL.get(x.get("status"), x.get("status") or "")
        out.append("  " * depth + f"{tk.ref(x)} {st} · {tk.node_title(x)}")
    hit, best = None, -1
    for x in nodes:
        for e in tk.events(x["id"]):
            if e.get("kind") in ("done", "failed", "lost") and (e.get("ts") or 0) >= best: hit, best = (x, e), e.get("ts") or 0
    if hit:
        body = str(hit[1].get("body") or hit[1].get("text") or "")
        head = body.split("\n", 1)[0][:200]
        if node is not None and hit[0]["id"] == node["id"]: out.append(tk.tr("tree.progress.last_here", head=head))   # 报告就是问到的那一件的：第一行已经说了它是谁，不再带编号（一行一个节点）
        else: out.append(tk.tr("tree.progress.last", ref=tk.ref(hit[0]), head=head))
    else: out.append(tk.tr("tree.progress.no_report"))
    return "\n".join(out)


def member_progress_text(member, t=None, pool=None, by_id=None, node_filter=None, entry_filter=None):
    """点到成员的问进度（约定 2.9）：它名下有活节点的需求根，一件就展开，几件各一行；有问到的那件就先说它。
    没有在办的就说它最近一件的状态和结论；一件任务都没有也照实说。问进度不建任务、不叫醒任何人。"""
    shown = tk.members.name_of(tk._me(), member) or member
    pool, active = (tk.all_tasks() if pool is None else pool), tk.ACTIVE
    mine = [x for x in pool if x.get("member") == member and not x.get("superseded_by") and tk._node_ok(node_filter, x)]
    roots = []
    for x in mine:
        r = tk.root_task(x, pool, by_id)
        if r is not None and x["status"] in active and r["id"] not in [y["id"] for y in roots]: roots.append(r)
    if t is not None and len(roots) > 1: return tk.owner_progress_text(t) + "\n" + _root_rows(shown, roots, mine, pool, active)
    if len(roots) == 1: return tk.tree_progress_text(roots[0], t, pool=pool, by_id=by_id, node_filter=node_filter, entry_filter=entry_filter)
    if len(roots) > 1: return _root_rows(shown, roots, mine, pool, active)
    last = max(mine, key=lambda x: x.get("updated") or x.get("created") or 0, default=None)
    return tk.tree_progress_text(tk.root_task(last, pool, by_id), last, pool=pool, by_id=by_id, node_filter=node_filter, entry_filter=entry_filter) if last else tk.tr("tree.progress.none", name=shown)


def _root_rows(shown, roots, mine, pool, active):
    """几件需求在办：各一行（编号、目标、几件在办），由主人点明要问哪件。"""
    rows = [tk.tr("tree.progress.root_row", ref=tk.ref(r), title=tk.node_title(r), k=sum(1 for x in mine if x["status"] in active and (tk.root_task(x, pool) or {}).get("id") == r["id"])) for r in roots]
    return tk.tr("tree.progress.roots", name=shown, n=len(roots)) + "\n" + "\n".join(rows)


def _continue_intent(text):
    """停在检查点的任务该不该放行：宽口径，只有“只是问”和“先别动”不放行。"""
    return owner_intent(text) not in (INTENT_QUESTION, INTENT_HOLD)


def _status_inquiry(text):
    """只问进度/状态，不带新工作要求的指令。自动续预算不能把它当成追加要求。"""
    return owner_intent(text) == INTENT_QUESTION


def owner_progress_text(t):
    """主人只问进度时的直接回答：任务状态加最近一条进展；没有进展就如实说。"""
    evs = tk.events(t["id"])
    prog = [e for e in evs if e["kind"] == "progress"]
    state = tk.tr("owner.progress.pending_state") if t["status"] == "pending" else tk.LABEL.get(t["status"], t["status"])
    if t["status"] == "approved" and t.get("wait_why"): state += T('（{0}）', tk.disp_wait_why(t["wait_why"]))
    detail = prog[-1]["text"][:300] if prog else tk.tr("owner.progress.none")
    return tk.tr("owner.progress", ref=tk.ref(t), state=state, progress=detail)


def _money(x):
    """人看的钱数统一格式：整数不带 .0，小数去掉尾零。"""
    x = round(float(x), 3)
    return str(int(x)) if x == int(x) else str(x).rstrip("0").rstrip(".")


def money_text(x):
    return _money(x)


def adjust_budget_for_instruction(tid, who, owner, text, kind=None, upper=False, keep_budget=False):
    """一条指令引起的花费上限调整（全仓库只有这里自动调）。返回 None 或 {"old", "new", "kind", "who"}。
    主人或上级明写预算加到 N 是手工调整；主人明确说“继续”才解开检查点并自动续一段；做完后追加新要求才自动续一段。
    同事、主控留言、上级普通指令和只问进度的话都不自动改钱。"""
    kind = tk.INSTRUCTION_KIND if kind is None else kind
    if kind != tk.INSTRUCTION_KIND or keep_budget: return None
    t = tk.load(tid) or {}
    if not t: return None
    if tk.team_lead_task(t):
        if t.get("budget") or t.get("budget_why") or t.get("checkpoint"): tk.update(tid, **tk.lead_budget_reset(t))
        return None
    cost, budget = t.get("cost") or 0, t.get("budget") or tk.T["budget_default"]
    m = tk.BUDGET_RE.search(text or "")
    if m and (owner or upper):
        nb = float(m.group(1))
        tk.update(tid, budget=nb, budget_why=tk.tr("budget.why.manual", who=who, amount=m.group(1)), budget_manual=True, checkpoint=False)
        return {"old": budget, "new": nb, "kind": "manual", "who": who} if nb != budget else None
    if not owner or upper: return None
    if t.get("checkpoint"):
        if not _continue_intent(text): return None
        nb = round(max(cost * 1.5, cost + 5))
        tk.update(tid, budget=nb, budget_why=tk.tr("budget.why.continue", who=who, amount=nb), checkpoint=False)
        return {"old": budget, "new": nb, "kind": "continue", "who": who}
    if budget - cost < max(5, budget * 0.25) and not _status_inquiry(text):
        nb = round(cost + max(5, budget * 0.5), 1)
        tk.update(tid, budget=nb, budget_why=tk.tr("budget.why.followup", who=who, amount=nb))
        return {"old": budget, "new": nb, "kind": "followup", "who": who}
    return None


def budget_why_shown(tk, why):
    """存盘的检查点依据按实例语言显示：没参数的固定句式（默认依据、没记录）按句式整句映射；带参数或认不出的原样不动。"""
    if tk.LANG != "en" or not why: return why
    for key in ("budget.basis.default", "budget.basis.unrecorded"):
        row = tk.i18n.TEXT.get(key) or {}
        if why == row.get("zh"): return row.get("en") or why
    return why


def budget_snapshot_text(t, approval=False):
    """检查点同一份说明：/task info 和同事审批快照都用它。金额、估计依据、什么时候触发、怎么改在一处拼。负责人任务没有单任务检查点，照实说。"""
    if tk.team_lead_task(t): return tk.tr("budget.snapshot.lead")
    amount = t.get("budget") or tk.T["budget_default"]
    why = budget_why_shown(tk, t.get("budget_why") or tk.tr("budget.basis.unrecorded"))
    nxt = max(round(float(amount) + 5, 1), round(float(amount) * 1.5, 1))
    command = tk.tr("budget.command", ref=tk.ref(t), amount=_money(nxt))
    out = tk.tr("budget.snapshot", amount=_money(amount), why=why, command=command)
    if approval: out += "\n" + tk.tr("budget.snapshot.approval")
    return out


def budget_adjust_text(adj, ref):
    """自动调花费上限的回执尾巴。数字和原因只用 adjust_budget_for_instruction 返回的值，不在这里另算。"""
    if not adj or adj.get("kind") not in ("continue", "followup"): return ""
    key = "budget.receipt." + adj["kind"]
    command = tk.tr("budget.command", ref=ref, amount=_money(adj["new"]))
    return tk.tr(key, old=_money(adj["old"]), new=_money(adj["new"]), command=command)


def checkpoint_text(t, cost, text=""):
    nb = round(max(cost * 1.5, cost + 5))
    return (T('结论：到检查点（已用 {0} 美元当量，派活时估的是 {1}：{2}）。停在这里，分支和会话都留着。\n要接着干：主控用 tasks.py instruct --task {3}，正文写“继续，预算加到 {4}”；人直接回 {5} 继续。\n\n{6}', cost, t.get('budget'), t.get('budget_why', ''), tk.ref(t), nb, tk.ref(t), text)).strip()
