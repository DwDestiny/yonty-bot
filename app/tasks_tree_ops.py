"""handoff/hand_over、看板与跨角色操作。

Input:  任务记录、交接原因和树操作请求
Output: 交接、重做、移动、撤销和树命令函数
Pos:    tasks.py 的任务树操作部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

tk: object   # tasks.py 加载本模块前放进来

__all__ = ['SYSTEM_INITIATOR_TYPES', 'WH_IDEM_PREFIX', 'is_human_instruction', 'is_ext_webhook_turn', 'is_system_origin', 'is_system_task', 'REDO_DO', 'REASSIGN_DO', 'hand_over', '_handover_wip_commit', 'agent_publish', '_prior_of', '_carried_adds', 'REDO_COPY', '_redo_check',
    'redo_checks', 'redo_node', 'redo_returns', 'redo_tier_note', 'redo_root', 'mark_origin_moved_from', '_origin_row', '_nodes_under',
    '_service_note', '_fire_under_root', 'need_move', 'words_attributed', '_void_inbox_origin', 'need_undo', 'need_void', 'tree_full_text',
    'need_command', 'tree_command']


REDO_DO = tk.i18n.tr("zh", "tree.do.redo")            # task --do 的两个新动作；命令里写的就是中文，不跟实例语言变（ops.CTL 同一份）

REASSIGN_DO = tk.i18n.tr("zh", "tree.do.reassign")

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

def hand_over(tid, why, out, text, ask=True, out_kind=""):
    """换智能体：读当前智能体和试过的、选下一家、记下来、改任务，连同工作树拆建都在任务锁里一次做完。
    并发的第二次看到刚刚已经交接，按幂等返回同一份接手提示，不再拆第二次工作树。
    权限范围跟成员走（P1b MR5）：带范围的成员任务照样换家，不清范围；在同一个任务锁里按成员重新冻结同一份 TaskScope（refreeze_scope），
    冻结不了就交接失败，任务不改、范围不动，不许无范围开工。这家是有人为这件任务点的、系统不许换的，先判，不去要摘要、不拆工作树。
    out_kind 是这次换家的机器结果（switched/infra）：调用方按结构化原因给，服务不从给人看的原因文字里认。"""
    first = tk.load(tid)
    if not first: raise RuntimeError(tk.tr("tasks.no_such_task"))
    cur0 = tk.agent_of(first).name
    if no := tk.may_switch_agent(first, why=why):   # 换不换家只问它：这家是有人为这件任务点的，换成谁都不行，先判，不去要摘要、不拆工作树，也不去挑下一家
        raise RuntimeError(tk.switch_refused(first, "EXPLICIT_AGENT", no))
    note, started = "", first.get("session_started")
    if ask and started:
        box = tk.sandbox(first)
        if box: note = tk.agents.summary(tk._me(), first, box, dict(tk.run_env(first), **tk.agent_of(first).env(tk._me(), first)))
    if not note:
        base, wt0 = first.get("base") or "HEAD", first.get("worktree") or ""
        disk0 = bool(wt0) and os.path.isdir(os.path.join(wt0, ".git"))
        if disk0:
            t_box0 = tk.persistent_clone_box_task(first) if tk.is_persistent_chat_worktree(first) else first
            log0 = tk.clone_git(t_box0, "log", "--oneline", f"{base}..HEAD") + tk.clone_git(t_box0, "diff", "--stat", f"{base}...HEAD")
        else: log0 = (tk.git(wt0, "log", "--oneline", f"{base}..HEAD").stdout + tk.git(wt0, "diff", "--stat", f"{base}...HEAD").stdout) if wt0 else ""
        note = T('（它没能写摘要，下面是服务按 git 记录补的）\n') + tk.cut(log0, 2500) \
               + T('待办清单：') + T('；').join(f"{x.get('content')}（{x.get('status')}）" for x in first.get("todos") or []) + T('\n它最后写的：\n{0}', text[-1500:])
    got = [x for x in tk.inbox_items(tid) if x.get("kind", "指令") == "指令"]
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        t = tk.load(tid)
        if not t: raise RuntimeError(tk.tr("tasks.no_such_task"))
        cur = tk.agent_of(t).name
        last_ho = t.get("handover") or {}
        if cur != cur0:
            if last_ho.get("from") == cur0 and last_ho.get("to") == cur:
                return tk.first_prompt(t, t.get("base", ""), False)   # 它进锁前读到的还是交接前状态：这是并发重入，无害返回
            raise RuntimeError(tk.tr("tasks.handover_already", agent=cur, why=why))
        tried, refused = list(t.get("tried_agents") or []), ""
        while True:   # 沿缺省链找下一家接得住的：接不住的（没装、规则装不下、带不上范围……）记下原因码，越过它再找
            choice, tried, cur = tk.handover_choice(dict(t, tried_agents=tried))
            if not choice.get("ok"):
                tk._update_now(tid, tried_agents=tried)
                raise RuntimeError(tk.tr("tasks.no_handover", tried=T('、').join(tried), why=choice.get("error") or "") + ("\n" + refused if refused else ""))
            nxt = choice["agent"]
            if nxt not in tried: tried.append(nxt)
            if block := tk.may_switch_agent(t, nxt, why): raise RuntimeError(tk.switch_refused(t, "EXPLICIT_AGENT", block, nxt, now=True))
            code, why_not = tk.agents.switch_unfit(tk._me(), nxt, t)   # 换家只看能力（P1b MR5 的原因码）：接不住就越过它
            if not why_not: break
            refused = tk.switch_refused(t, code, why_not, nxt, now=True)
        new_scope, scope_why, fid = tk.refreeze_scope(t, nxt)   # 先冻结、后拆建工作树：冻结不了时任务还一点没动，范围也还在
        if scope_why:
            tk.decide(tk.plabel("decision", "scope_refreeze_failed"), task=tk.ref(t), to=nxt, why=scope_why[:300])
            raise RuntimeError(tk.tr("tasks.handover_scope_failed", why=scope_why) + why)
        persistent = tk.is_persistent_chat_worktree(t)
        if persistent:
            wt = t.get("worktree") or ""
            disk_clone = bool(wt) and os.path.isdir(os.path.join(wt, ".git"))
            probe = dict(t, agent=nxt, **({"scope": new_scope} if new_scope else {}))
            need_clone = bool(probe.get("schedule") or (probe.get("scope") and not tk.default_scope(probe)) or tk.agent_of(probe).boxed)
            if os.path.isdir(wt) and disk_clone != need_clone:
                if disk_clone:
                    t_box = tk.persistent_clone_box_task(t)
                    st = tk.clone_git(t_box, "status", "--porcelain", "-z", result=True)
                    err_msg = tk.box_why(t_box) if st is None else (tk.git_step_why(t_box, T('git 问工作区状态没成'), st.stderr or st.stdout) if st.returncode else "")
                else:
                    st = tk.git(wt, "status", "--porcelain", "-z")
                    err_msg = tk.git_step_why(t, T('git 问工作区状态没成'), st.stderr or st.stdout) if st.returncode else ""
                if err_msg: raise RuntimeError(T('换人没成：{0}。{1}', tk.sentence_body(err_msg), why))
                if any(not (p == "_tmp" or p.startswith("_tmp/")) for p in _status_paths(st.stdout)):
                    wip, arch_why = tk.archive_wip(t, locked=True)
                    if arch_why: raise RuntimeError(T('换人没成：{0}。{1}', tk.sentence_body(arch_why), why))
                    t["handover_wip"] = wip
        err = tk.agent_unbox(t)   # 已是这次交接的执行者：现在才拆建工作树；失败时任务还没改，下一次能原样重试
        if err: raise RuntimeError(T('换人没成：{0}。{1}', tk.sentence_body(err), why))
        cls, old = tk.agents.AGENTS.get(nxt), tk.agent_of(t).label
        builtin = bool(getattr(cls, "builtin", False))
        back = (t.get("agent_back") or tk.TIERS[0]) if builtin else {"model": choice.get("model") or "", "effort": choice.get("effort") or ""}
        wip = t.get("handover_wip") or ""
        wip_text = (T('它没提交的改动已经存成任务分支 {0} 上的 wip 提交 {1}。', t.get("branch"), wip) if wip else "")
        takeover = (T('\n[换人接手] 这个任务先由 {0}（{1}）做，{2}，现在换你开新会话接手。', old, t.get('model'), why) + wip_text
                    + T('提交历史要干净就自己整理。先看 git log、git diff 再动手，方向不对就改掉重来。你不在它的沙箱里，推送和合并请求照任务说明自己做。\n')
                    + (T('之前收到过的指令，编号 {0}，开工前逐条用 inbox 命令重新取一遍。\n', T('、').join('i%d' % x['n'] for x in got)) if got else "")
                    + T('验证命令：{0}\n', t.get('verify')) + (T('最近一次输出末尾：\n{0}\n', out[-1500:]) if out else "") + T('它的交接摘要：\n{0}\n', note))
        if tk.team_lead_task(t): kw = tk.lead_budget_reset(t)
        elif t.get("budget"): kw = {}
        else: kw = {"budget": float(tk.T["budget_default"]), "budget_why": tk.tr("budget.basis.default")}
        outcome = out_kind or ("switched" if ask else "infra")   # 机器结果由调用方按字段给，不从给人看的原因文字里认
        t = tk._update_now(tid, agent=nxt, agent_req="", agent_out=t.get("agent_out") or outcome, agent_why=why,
                   auto_model=builtin, **({"scope": new_scope, "scope_freeze": fid} if new_scope else {}), clone=(disk_clone if os.path.isdir(wt) else bool(t.get("clone"))) if persistent else False, verify_round=0, session_id=str(uuid.uuid4()), tried_agents=tried,
                   session_started=False, forked_from="", cost_base=-(t.get("cost") or 0), takeover=takeover, handover_wip=wip,   # wip 提交的短哈希记在任务上：主人用 /task 看得到旧改动在哪
                   handover={"from": cur, "to": nxt, "at": time.time(), "why": why[:200]}, **back, **kw)
    tk._note_takeover(t, why)
    if builtin: tk.event(tid, "progress", T('{0}，换 {1} 接手。', why, back['model']))
    else: tk.event(tid, "progress", tk.tr("tasks.handover_event", why=why, old=old, new=getattr(cls, "label", nxt)))
    return tk.first_prompt(t, t.get("base", ""), False)

def _handover_wip_commit(t, run_git, in_clone=False):
    """换人前把没提交的改动存成 wip 提交。run_git 是普通工作树的 git 或独立 clone 的 clone_git；成功把短哈希放进 t['handover_wip']。"""
    wt = t["worktree"]
    t["handover_wip"] = ""
    br = run_git("symbolic-ref", "--short", "HEAD")
    if br is None or br.returncode: return tk.git_step_why(t, T('git 问当前分支没成'), (br.stderr or br.stdout) if br is not None else tk.box_why(t))
    if br.stdout.strip() != t["branch"]: return T('工作树不在任务分支上（可能停在变基中途）')
    ar = run_git("add", "-A")
    if ar is None or ar.returncode: return tk.git_step_why(t, T('git 没加成'), (ar.stderr or ar.stdout) if ar is not None else tk.box_why(t))
    dr = run_git("diff", "--cached", "--quiet")
    if dr is None or dr.returncode not in (0, 1): return tk.git_step_why(t, T('git 看暂存改动没成'), (dr.stderr or dr.stdout) if dr is not None else tk.box_why(t))
    if dr.returncode == 1:
        cr = run_git("-c", "user.name=yonty-bot", "-c", "user.email=yonty-bot@localhost", "commit", "-qm", T('wip：换人前的存档'))
        if cr is None or cr.returncode: return tk.git_step_why(t, T('git 提交没成'), (cr.stderr or cr.stdout) if cr is not None else tk.box_why(t))
        head = run_git("rev-parse", "--short", "HEAD")
        if head is None or head.returncode: return tk.git_step_why(t, T('git 问分支头没成'), (head.stderr or head.stdout) if head is not None else tk.box_why(t))
        t["handover_wip"] = head.stdout.strip()
    st = run_git("status", "--porcelain")
    if st is None or st.returncode: return tk.git_step_why(t, T('git 问工作区状态没成'), (st.stderr or st.stdout) if st is not None else tk.box_why(t))
    if st.stdout.strip():
        if in_clone: return T('换人前的存档提交没成：工作区里还有没提交的改动，clone 留在 {0}，先别删。', wt)
        return T('换人前的存档提交没成：工作区里还有没提交的改动，工作树留在 {0}，先别删。', wt)
    return ""

def agent_publish(t, text):
    """沙箱里的智能体没有远端凭据：验证过了由服务推分支、建草稿合并请求。返回附在总结后面的一句话。"""
    repo, b = t["repo"], t["branch"]
    if t.get("review"): return ""   # 评审合并请求的一轮（9.2）：只读，意见由服务用动作贴到合并请求上，不推分支、不建合并请求
    if tk.is_chat_task(t): return ""   # 5.0：对话的一轮不推分支、不建合并请求（服务端硬拦；钩子和 tasks.py mr 也各拦一道）
    if not tk.git(repo, "remote").stdout.strip(): return T('分支 {0} 已拉回主仓库（没有远端）。', b)
    if not b.startswith("bot/"): return T('分支 {0} 不是 bot/ 开头，没推。', b)
    r = tk.git(repo, *(["-c", "core.hooksPath=" + tk.GIT_HOOKS] if os.path.isdir(tk.GIT_HOOKS) else []), "push", "--quiet", "-u", "origin", f"{b}:{b}")   # 带上推送钩子：查密钥
    if r.returncode and tk.wfpath.PUSH_MSG_MARK in r.stderr:   # 推送前钩子因提交说明里有私人信息拦的：不改写提交历史（成员没机会改了也不替它改），按没推成交回，原因和下一步整句给
        return T('分支 {0} 没推上去：这次要推的提交，说明里带了实例的私人信息，推送前钩子拦下了，提交历史没有改写，分支也没推。下一步：在任务工作树里按下面说的改提交说明再推一次；成员已经收工，请主人改或者派新任务。\n{1}', b,
                  r.stderr[r.stderr.index(tk.wfpath.PUSH_MSG_MARK) + len(tk.wfpath.PUSH_MSG_MARK):].strip())
    if r.returncode: return T('分支没推上去：{0}', r.stderr.strip()[-400:])
    if tk.part(t): return T('服务已推送分支 {0}。', b)
    try:
        tg = t.get("target") or ("" if t.get("base_branch") else t["base"].split("/", 1)[1] if (t.get("base") or "").startswith("origin/") else "")   # 写了开工基准没写目标：合并请求指向默认分支
        out = tk.create_mr(["--title", t["title"], "--body", text[:4000], "--repo", repo, "--branch", b] + (["--target", tg] if tg else []), auto=True).strip()
        try:
            rec = tk.mr_record_from_text(out, b, tg)
            cur = tk.load(t["id"]) if t.get("id") is not None else None
            if rec and isinstance(cur, dict) and cur and not isinstance(cur.get("mr"), dict):
                tk.update(t["id"], mr=rec)
        except Exception as e:
            logging.getLogger("bridge").warning("merge request record not saved after publish for task %s: %s", t.get("id"), type(e).__name__)
        return T('服务已推送分支并建草稿合并请求：') + out
    except (SystemExit, Exception) as e:
        why = str(e) if isinstance(e, SystemExit) else str(e)[-400:]   # 拦下的原因（哪一类、在哪一处、怎么改）整句给，不截
        # 拦的是源分支名：分支名里就带着实例的私人信息，回执前缀不带原分支名（事件、给主人的回报用的都是这句）
        return T('服务已推送这个任务的分支，合并请求没建成：{0}', why) if getattr(e, "branch_hit", False) else T('服务已推送分支 {0}，合并请求没建成：{1}', b, why)

def _prior_of(t):
    """上一份报告：events.jsonl 里最后一条 done/failed/lost，存结论行和开头 PRIOR_CHARS 字。没有就是空。"""
    es = [e for e in tk.events(t["id"]) if e.get("kind") in ("done", "failed", "lost")]
    if not es: return {}
    body = str(es[-1].get("body") or es[-1].get("text") or "")
    return {"ref": tk.ref(t), "kind": es[-1]["kind"], "head": body.split("\n", 1)[0][:300], "text": body[:tk.PRIOR_CHARS]}

def _carried_adds(t):
    """重做、换人时带给新节点的追加：旧节点 adds 里没作废、没转走的，逐字照抄，编号从 1 接着排，标来路。恢复类、材料类只在收件箱里，这里读不到它们。"""
    keep = [x for x in tk.need_adds(t) if not x.get("void") and not x.get("moved_to")]
    return [dict(x, n=i + 1, moved_from=f"{tk.ref(t)} i{x.get('n')}") for i, x in enumerate(keep)]

REDO_COPY = ("title", "brief", "verify", "role", "member", "requester", "origin", "repo", "thing", "model", "effort", "budget", "chat", "files", "base", "draft", "agent", "auto_model", "auto_up", "redone", "initiator")   # thing 要带：create 见 member 就直接读 fields["thing"]，不带就 KeyError

def _redo_check(t, stopping=False):
    """重做前共同的拒绝：已经被顶替的、没有目标的、还活着的、下面还有活着的。返回错误文字，空串就是能重做。
    stopping：换人时调用方马上要先把开过工的旧节点停下，所以“还活着”不算拒绝，其余几条照查（停下以前就问清，免得停了旧节点又建不出新的）。"""
    if t.get("superseded_by"): return tk.tr("tree.redo.superseded", ref=tk.ref(t), new=tk.tref(t["superseded_by"]))
    if not tk.title_text(t.get("title")): return tk.tr("tree.redo.untitled", ref=tk.ref(t))
    if not stopping and t.get("status") in tk.ACTIVE + ("pending",): return tk.tr("tree.redo.active", ref=tk.ref(t))
    live = tk.live_under(t)
    if live: return tk.tr("tree.redo.live_kids", ref=tk.ref(t), nodes=T('、').join(tk.ref(x) for x in live))
    return ""

def redo_checks(t, stopping=False):
    """重做、换人前的拒绝原因，给要在停下旧节点之前先问一句的调用方。空串就是能重做。"""
    return "" if tk.is_need_root(t) else tk._redo_check(t, stopping)

def redo_node(t, why="", who="", to=""):
    """重做一个工作节点（MR2 2.13）：新建一个节点顶替它的位置。parent、root、title、brief、verify、role、member 照抄，状态排队，记 redo_of；
    旧节点只多一个 superseded_by。adds 里没作废、没转走的照带，prior 存上一份报告的摘录。to：换人时给新成员（开了工的换人走这里）。
    不经过模型，不花额度。返回 (新节点, 错误)。"""
    t = tk.load(t["id"]) or t
    if tk.is_need_root(t): return tk.redo_root(t, why, who)
    e = tk._redo_check(t)
    if e: return None, e
    fields = {k: copy.deepcopy(t[k]) for k in tk.REDO_COPY if k in t and t[k] is not None}   # 空串照抄（verify="" 就还是空验证），只有没这个字段的才不带
    fields.update(status="approved", redo_of=t["id"], tree=dict(t.get("tree") or {}), prior=tk._prior_of(t), redo_why="：".join(x for x in (who, why) if x))
    old_sc = tk._read_scope(t["scope"]) if to and t.get("scope") and t.get("scope_kind") == "member" else None   # 来自旧成员的那份先读出来：读不出来就在建新节点以前拒
    if to:   # 换人：任务自带的范围原样带给新成员（不属于哪一个成员，不按新成员放宽；来自旧成员的那份建好新节点以后取交，见 _narrowed_scope）
        m = tk.members.get(tk._me(), to) or {"name": to}
        fields["member"] = m["name"]
        if tk.task_own_scope(t):
            fields.update(scope=t["scope"], scope_kind="task", scope_member=m["name"])
            if "scope_profile" in t: fields["scope_profile"] = t["scope_profile"]
    adds = tk._carried_adds(t)
    if adds: fields["adds"] = adds
    new = tk.create(**fields)
    tk.update(t["id"], _touch=False, superseded_by=new["id"])
    return tk.redo_returns(t, tk._narrowed_scope(old_sc, tk.load(new["id"])) if to else tk.load(new["id"])), ""

def redo_returns(t, new):
    """重做以后新节点记几回退回（MR2 2.13 末条：做完的任务被叫回去重做、连着两回自动升档的规矩照旧，按 redo_of 的链数）。
    做完的节点被重做算退回一回，接着旧节点原来的数往下记（redone 是跟着链抄过来的）；失败、中断、取消之后重做的不算，升档是给“做完了还是不行”的。
    够两回、模型是自动选的、还有高一档：新节点一建就在高一档上（重做的节点走首次开工，开工那里看不到 bump），redo_tier 记着为什么，回执和第一条提示都带一句。返回改后的新节点。"""
    n = (t.get("redone") or 0) + (1 if t.get("status") == "done" else 0)
    kv = {"redone": n}
    if n >= 2 and (new.get("auto_model") or new.get("auto_up")) and not new.get("agent") and (up := tk.next_tier(new)):
        why = tk.tr("tree.redo.escalate", n=n)
        kv.update(up, escalated=True, tier_ups=(t.get("tier_ups") or 0) + 1, redone=0, redo_tier=why, **tk._escalation_budget(new, up, why))   # 预算和 escalate 一样抬到这一档的底
    return tk.update(new["id"], **kv)

def redo_tier_note(t):
    """重做的回执里多的一句：新节点因为连着退回换到了高一档。没换就是空串。"""
    return tk.tr("tree.redo.escalated", why=t["redo_tier"], model=t.get("model"), effort=t.get("effort")) if t.get("redo_tier") else ""

def redo_root(old, why="", who=""):
    """重做一个需求根（MR2 2.13）：旧根下不能有活着的节点。新根继承整个 need（原话、规矩清单、goal_by）和 rules-snap.json（不按项目重算）；
    旧根下的节点全部改挂到新根，只改 tree.root 和直接挂在旧根下的 tree.parent，不动状态、不动 updated；旧根记 superseded_by，之后有人对它说话转发到新根。
    返回 (新根, 错误)。"""
    old = tk.load(old["id"]) or old
    if old.get("superseded_by"): return None, tk.tr("tree.redo.superseded", ref=tk.ref(old), new=tk.tref(old["superseded_by"]))
    if not tk.title_text(old.get("title")): return None, tk.tr("tree.redo.untitled", ref=tk.ref(old))
    live = [x for x in tk.all_tasks() if x["id"] != old["id"] and (x.get("tree") or {}).get("root") == old["id"] and x.get("status") in tk.ACTIVE + ("pending",)]
    if live: return None, tk.tr("tree.redo.live_kids", ref=tk.ref(old), nodes=T('、').join(tk.ref(x) for x in live))
    fields = {k: copy.deepcopy(old[k]) for k in ("title", "title_source", "brief", "repo", "requester", "origin", "initiator") if old.get(k) not in (None, "", [], {})}
    fields.update(kind=tk.NEED_KIND, status="open", need=copy.deepcopy(old.get("need") or tk.empty_need(True)), redo_of=old["id"],
                  redo_why="：".join(x for x in (who, why) if x))
    new = tk.create(**fields)
    snap = os.path.join(tk.tdir(old["id"]), "rules-snap.json")
    if os.path.isfile(snap): tk.fsio.write_json(os.path.join(tk.tdir(new["id"]), "rules-snap.json"), json.loads(tk.fsio.read(snap).decode("utf-8")), 1)
    pair = (old["id"], new["id"])
    for x in tk.all_tasks():
        tr_ = x.get("tree") or {}
        if x["id"] == new["id"] or tr_.get("root") != old["id"]: continue
        tree = {"root": new["id"], "parent": new["id"], "depth": tr_.get("depth")} if tr_.get("parent") == old["id"] else dict(tr_, root=new["id"])
        tk.update(x["id"], _touch=False, _rehang=pair, tree=tree)
    tk.update(old["id"], _touch=False, superseded_by=new["id"])
    return tk.load(new["id"]), ""

def mark_origin_moved_from(root, old_ref, idem=""):
    """旧根被顶替以后，主人对旧根说的话记进新根的原话链时标来路。返回改后的根。"""
    if not root: return root
    need = dict(root.get("need") or tk.empty_need(True)); rows = list(need.get("origin") or [])
    hit = [x for x in rows if (idem and x.get("idem") == idem) or not idem]
    if not hit or hit[-1].get("moved_from"): return root
    rows[rows.index(hit[-1])] = dict(hit[-1], moved_from=f"{old_ref} o{hit[-1].get('n')}")
    return tk.update(root["id"], need=dict(need, origin=rows))

def _origin_row(root, n):
    """需求根 need.origin 里编号 n 的那一条和它的位置；没有返回 (None, -1)。"""
    rows = list(((root or {}).get("need") or {}).get("origin") or [])
    try: k = int(n)
    except (TypeError, ValueError): return None, -1
    for i, x in enumerate(rows):
        if int(x.get("n") or i + 1) == k: return x, i
    return None, -1

def _nodes_under(root):
    """根下当前的节点（被顶替的旧尝试不算）和其中活着的。"""
    kids = [x for x in tk.all_tasks() if (x.get("tree") or {}).get("root") == root["id"] and x["id"] != root["id"] and not x.get("superseded_by")]
    return kids, [x for x in kids if x.get("status") in tk.ACTIVE]

def _service_note(x, text, wake=False):
    """服务写给某个活节点的留言（署名服务、不带主人身份）：经成员的投递口进收件箱，不另开收件箱的写口。
    wake=False 不叫醒它（等答复的照旧等着）；成员不在岗、项目没有主负责人就什么都不写。"""
    m = tk.members.get(tk._me(), x.get("member") or "") if x.get("member") else None
    if not m or m.get("status") != "active": return False
    st = tk.members.deliver(tk._me(), m["name"], text, {"channel": tk.DEFAULT_CHANNEL, "owner": False, "initiator": tk.inherited_initiator(x)}, kind=tk.NOTE_KIND, who=tk.tr("tree.note.who"), wake=wake, task=x["id"])
    return st[0] == "inbox"

def _fire_under_root(root, text, member=None, initiator=None, pending=False):
    """根下没有活节点时在根下再起一轮（对话轮，任务书就是这句原话）：主人对需求根再说话、挂错的原话挪过来，全仓库只有这一处。
    member 不传就取根下最近建的那个节点的。pending=True 建成等主人批的一轮（同事重开）：批以前不开工。返回 (新节点, 错误键)：成员不在岗、开不了工时新节点是空的。"""
    if not member:
        kids = [x for x in tk.all_tasks() if (x.get("tree") or {}).get("root") == root["id"] and x["id"] != root["id"]]
        member = (max(kids, key=lambda x: x.get("created") or 0, default=None) or {}).get("member")
    m = tk.members.get(tk._me(), member) if member else None
    if not m or m.get("status") != "active": return None, "tree.reopen.no_member"
    extra = {"requester": dict(root.get("requester") or {}), "chat": True, "tree": {"parent": root["id"]}, "owner_text": text,
             **({"status": "pending"} if pending else {}),
             **({"initiator": tk.clean_initiator(initiator)} if tk.clean_initiator(initiator) else {})}
    origin = dict(root.get("origin") or {})
    nt = tk.members.fire(tk._me(), m, root["title"], text, origin, extra=extra) if root.get("title") else tk.members.fire(tk._me(), m, "", text, origin, extra=extra, untitled=True)
    return (nt, "") if nt else (nt, "tree.reopen.fire_failed")

def need_move(src, n, dst, who="", entry_filter=None):
    """移动（约定 2.8“挂错了怎么改”）：src 根的 oN 挪到 dst 根；dst 是 "new" 就先建一件新根（需求根加它下面排队的一轮，标题空）。
    src 上那条标 moved_to，dst 的 need.origin 添一条同 idem 的、标 moved_from：两边的文字都留着，不是删。
    dst 下有活节点就给它留一条服务留言（等答复的叫醒），没有活节点就在 dst 下再起一轮；src 下还活着的节点收一条“别按它办”的留言，不叫醒。
    entry_filter：群聊等受限场景按原话可见性过滤，目标行不可见直接拒操作、不改盘也不发留言。返回 (回执文字, 错误)。"""
    src = tk.load(src["id"]) if src else None
    row, i = tk._origin_row(src, n)
    if not src or not tk.is_need_root(src) or not row: return "", tk.tr("tree.move.missing", ref=tk.ref(src) if src else "", n=n)
    if entry_filter is not None and not tk._entry_ok(entry_filter, row, "origin"): return "", tk.tr("task.not_visible")
    if row.get("void"): return "", tk.tr("tree.move.voided", ref=tk.ref(src), n=n)
    member = (max(tk._nodes_under(src)[0], key=lambda x: x.get("created") or 0, default=None) or {}).get("member")   # 原来那件根是谁在办
    text, idem = row.get("text") or "", row.get("idem") or f"move-{src['id']}-o{n}"
    so = tk.origin_place(src.get("origin"), src)
    gch, gcid = so.get("channel") or "", tk.origin_chat_id(so)
    legacy_group_src = ({"ref": "need-move", "channel": gch, "chat_id": gcid}
                        if not row.get("initiator") and so.get("chat_type") == "group" and gch and gcid else None)
    fresh = dst == "new"
    if fresh:
        new = tk.create_need_root(src.get("repo") or "", "", text, legacy_group_src or {"ref": "need-move"}, idem, src.get("requester"), src.get("origin"), "legacy", initiator=row.get("initiator"))
        rows, m = list((new.get("need") or {}).get("origin") or []), 1
    else:
        new = tk.load(dst["id"]) if dst else None
        if not new or not tk.is_need_root(new) or new["id"] == src["id"]: return "", tk.tr("tree.need.ref_bad")
        if new.get("status") == "closed": new = tk.update(new["id"], status="open")
        need, rows = dict(new.get("need") or tk.empty_need(True)), list((new.get("need") or {}).get("origin") or [])
        if any(x.get("idem") == idem for x in rows): return "", tk.tr("tree.need.ref_bad")
        rows.append(dict(tk.need_origin(text, legacy_group_src or row.get("src"), idem, row.get("ts"), initiator=row.get("initiator")), n=len(rows) + 1, moved_from=f"{tk.ref(src)} o{n}"))
        m = len(rows)
        new = tk.update(new["id"], need=dict(need, origin=rows, origin_missing=False))
    if fresh:
        need = dict(new.get("need") or tk.empty_need(True)); rows = list(need.get("origin") or [])
        rows[0] = dict(rows[0], moved_from=f"{tk.ref(src)} o{n}")
        new = tk.update(new["id"], need=dict(need, origin=rows))
    sneed = dict(src.get("need") or tk.empty_need(True)); srows = list(sneed.get("origin") or [])
    srows[i] = dict(srows[i], moved_to=f"{tk.ref(new)} o{m}")
    src = tk.update(src["id"], need=dict(sneed, origin=srows))
    out = [tk.tr("tree.move.done_new" if fresh else "tree.move.done", src=tk.ref(src), n=n, dst=tk.ref(new), m=m)]
    _kids, live = tk._nodes_under(new)
    row_ini = tk.clean_initiator((row or {}).get("initiator"))
    row_own = row_ini.get("owner") is True if row_ini.get("type") == "human" else True   # 升级前根上只收主人原话：认不出发起人的老行照旧按主人
    row_who = row_ini.get("name") or who or tk.OWNER_NAME
    if live:
        target = max(live, key=lambda x: x.get("updated") or x.get("created") or 0)
        if tk.FOLLOW_PUT:   # 目标根下有活节点：原话按原说话人逐字补进它的收件箱（经已登记的 task_follow_put 写口），等答复的叫醒
            tk.FOLLOW_PUT(target["id"], row_who, row_own, text, idem, {"ref": f"{tk.ref(new)} o{m}"}, [], initiator=(row or {}).get("initiator"))
            if target.get("status") == "waiting": tk.update(target["id"], status="approved")
    else:
        nt, e = tk._fire_under_root(new, text, member, initiator=(row or {}).get("initiator"))   # 新分出来的根下还没有节点：成员照原来那件根的
        if nt and tk.FOLLOW_PUT:   # 再起的那一轮收件箱里补上这条指令（主幕僚裁定，MR3 作者第一轮后 5）：经 bridge 设的 task_follow_put 写，src 指着根的原话，节点上不另抄进 adds
            tk.FOLLOW_PUT(nt["id"], row_who, row_own, text, idem, {"ref": f"{tk.ref(new)} o{m}"}, [], initiator=(row or {}).get("initiator"))
        out.append(tk.tr("tree.move.round", dst=tk.ref(new)) if nt else tk.tr(e, ref=tk.ref(new), why=getattr(nt, "why", "")))
    for x in tk._nodes_under(src)[1]: tk._service_note(x, tk.tr("tree.move.note_src", src=tk.ref(src), n=n, dst=tk.ref(new)))
    return "\n".join(out), ""

def words_attributed(mid):
    """主人这一句（消息号）有没有已经记到某件需求根的原话上：原话的 idem 里带着消息号（转交是 hand-消息号-成员，直达是 im-消息号）。
    没有消息号的（服务合成的）算已归属，不拦。"""
    if not mid: return True
    return any(str(mid) in str(x.get("idem") or "") for r in tk.all_tasks() if tk.is_need_root(r) for x in ((r.get("need") or {}).get("origin") or []))

def _void_inbox_origin(root, n, row, note, all_live=False):
    """作废的原话在根下活节点的收件箱里收尾：没取的从公共读口撤掉；已经取到的发一条“别按它办”。
    all_live=True 是 /undo：约定要求根下活着的节点都知道这条作废了。返回发过留言的节点数。"""
    src, idem, text, told = f"{tk.ref(root)} o{n}", row.get("idem") or "", row.get("text") or "", 0
    for x in tk._nodes_under(root)[1]:
        rows = [i for i in tk.inbox_items(x["id"]) if i.get("src") == src or (idem and i.get("idem") == idem and i.get("text") == text)]
        un = [i["n"] for i in rows if not i.get("fetched")]
        if un: tk.inbox_mark(x["id"], un, "withdrawn", "-")
        if all_live or any(i.get("fetched") for i in rows): told += bool(tk._service_note(x, note))
    return told

def need_undo(who="", skip_private=False, pool=None, entry_filter=None):
    """/undo（约定 4.5 第 15 句）：最近一次归属的那条主人原话标 void，根下活着的节点各收一条“别按它办”的留言（不叫醒）。
    找的是各件需求根的原话里最近的一条（按 ts）：已作废的、已经转走的（moved_to，不在这件根上了）不算，被重做顶替的旧根不算。
    skip_private：在群里撤的不碰私聊里发起的需求根（撤了就得把那句私聊原话交给群里的主控）。改交主控由调用方做。
    pool/entry_filter：群聊只在这个人看得到的任务和原话里撤。返回 (根, 条号, 原话, 错误)：没有可撤的那条时根是空的。"""
    hit = None
    for r in (tk.all_tasks() if pool is None else pool):
        if not tk.is_need_root(r) or r.get("superseded_by"): continue
        if skip_private and tk.origin_place(r.get("origin"), r)["chat_type"] == "p2p": continue
        for i, x in enumerate((r.get("need") or {}).get("origin") or []):
            if x.get("void") or x.get("moved_to"): continue
            if entry_filter is not None and not tk._entry_ok(entry_filter, x, "origin"): continue
            k = (x.get("ts") or 0, r["id"], i)
            if hit is None or k > hit[0]: hit = (k, r, i)
    if not hit: return None, 0, "", tk.tr("tree.undo.none")
    _k, root, i = hit
    need = dict(root.get("need") or tk.empty_need(True)); rows = list(need.get("origin") or []); row = rows[i]
    rows[i] = dict(row, void={"by": who, "at": time.time(), "why": "undo"})
    root = tk.update(root["id"], need=dict(need, origin=rows))
    n0 = row.get("n") or i + 1
    tk._void_inbox_origin(root, n0, row, tk.tr("tree.undo.note", ref=tk.ref(root), n=n0, text=(row.get("text") or "")[:200]), all_live=True)
    return root, n0, row.get("text") or "", ""

def need_void(root, n, who="", why="", entry_filter=None):
    """作废（约定 2.8）：根的 oN 标 void{by, at, why}，原文留着。chain 里标“已作废”，重做不带、原件包不收。返回 (回执文字, 错误)。
    entry_filter：群聊等受限场景按原话可见性过滤，目标行不可见直接拒操作、不改盘也不发留言。"""
    root = tk.load(root["id"]) if root else None
    row, i = tk._origin_row(root, n)
    if not root or not tk.is_need_root(root) or not row: return "", tk.tr("tree.move.missing", ref=tk.ref(root) if root else "", n=n)
    if entry_filter is not None and not tk._entry_ok(entry_filter, row, "origin"): return "", tk.tr("task.not_visible")
    if not row.get("void"):
        need = dict(root.get("need") or tk.empty_need(True)); rows = list(need.get("origin") or [])
        rows[i] = dict(rows[i], void={"by": who, "at": time.time(), "why": why})
        root = tk.update(root["id"], need=dict(need, origin=rows))
        n0 = row.get("n") or i + 1
        tk._void_inbox_origin(root, n0, row, tk.tr("tree.void.note", ref=tk.ref(root), n=n0, text=(row.get("text") or "")[:200]))
    return tk.tr("tree.void.done", ref=tk.ref(root), n=n), ""

def tree_full_text(root, pool=None, node_filter=None, entry_filter=None):
    """/tree 短名#R（约定 4.5 第 23 句）：树一行一个当前节点，下面是主人原话逐条（每条 200 字，作废和转走的标出来）和沿途的追加。
    只读 need.origin 和 adds：恢复类、材料类的收件箱条目不在这里。node_filter/entry_filter 过滤不可见内容。"""
    if not root: return ""
    pool = tk.all_tasks() if pool is None else pool
    def cut(x):
        y = dict(x, text=(x.get("text") or "")[:200])
        if str(y.get("moved_to") or "").startswith(tk.ref(root) + " "): y["moved_to"] = y["moved_to"][len(tk.ref(root)):].strip()   # 转到同一件根的另一条：标记里不重复写这件根的编号
        return tk._marked(y)
    lines = tk.tree_text(root, pool, node_filter=node_filter).split("\n")
    adds = [(a, [f"    i{x.get('n')} {cut(x)}" for x in tk.need_adds(a) if tk._entry_ok(entry_filter, x, "adds")][-40:])
            for a in tk.tree_nodes(root["id"], pool) if not a.get("superseded_by") and tk._node_ok(node_filter, a)]
    out = []   # 追加缩进跟在它那个节点的行下面；原话和追加的行里不再写编号：一行一个当前节点
    for l in lines:
        out.append(l)
        hit = next((rows for a, rows in adds if l.strip().startswith(tk.ref(a) + " ")), [])
        out += [" " * (len(l) - len(l.lstrip()) + 2) + r.lstrip() for r in hit]
    origin = [x for x in ((root.get("need") or {}).get("origin") or []) if tk._entry_ok(entry_filter, x, "origin")]
    if origin:
        out.append(tk.tr("tree.view.origin"))
        out += [f"o{x.get('n')} {cut(x)}" for x in origin]
    return "\n".join(out)

def need_command(req, task=None, pool=None, by_id=None, node_filter=None, entry_filter=None, speaker=None):
    """tasks.py need 的服务端实现：brief（缺省）、close、goal、origin、list-adds、单条打印。返回 (ok, 文字)。
    在任务里不带参数：打印这个任务目录里的原件包 need.txt 全文（开工时现生成的那一份；没有就现拼）。恢复类、材料类不进这份包。
    pool/by_id/node_filter/entry_filter：群聊等受限场景的可见池和内容过滤。speaker：这一轮的说话人，群聊追加原话时记来源和发起人。"""
    explicit = bool(str(req.get("task") or "").strip())
    filtered = node_filter is not None or entry_filter is not None
    if not explicit and task and str(req.get("do") or "") in ("", "brief", "show") and not req.get("entry") and not filtered:
        return True, tk.need_file_text(task)
    root, err = tk.tree_target(str(req.get("task") or ""), task, pool, by_id)
    if not root: return False, err
    node = tk._viewed_node(str(req.get("task") or ""), task, root, pool, by_id)   # 看的是根下某个工作节点：全貌带它沿途的追加
    if req.get("entry"):
        text = tk.need_entry_text(root, node, str(req.get("entry")), pool=pool, by_id=by_id, entry_filter=entry_filter)
        return (True, text) if text else (False, tk.tr("tree.need.ref_bad"))
    do = str(req.get("do") or "brief")
    if do in ("brief", "show", ""): return True, tk.need_view(root, pool=pool, node=node, node_filter=node_filter, entry_filter=entry_filter)
    if do == "close":
        t, e = tk.close_need_root(root)
        return (True, tk.close_need_text(t)) if t else (False, e)
    if do == "goal":
        t, e = tk.set_need_goal(root, str(req.get("text") or ""))
        return (True, tk.need_view(t, pool=pool, node_filter=node_filter, entry_filter=entry_filter)) if t else (False, e)
    if do == "origin":
        ini = tk.clean_initiator(speaker) or (tk.inherited_initiator(task) if task else {})
        src = {"ref": "need-command"}
        o = tk.origin_place(task.get("origin"), task) if task else {}
        if ini.get("chat_type") == "group" or o.get("chat_type") == "group":
            ch = (ini.get("channel") or "") if ini.get("chat_type") == "group" else ""
            cid = ((ini.get("chat_id") or tk.origin_chat_id(ini)) if ini.get("chat_type") == "group" else "")
            if not (ch and cid) and o.get("chat_type") == "group": ch, cid = o.get("channel") or "", tk.origin_chat_id(o)
            src.update(channel=ch, chat_id=cid)
        t = tk.append_need_origin(root, str(req.get("text") or ""), src, str(req.get("idem") or ""), initiator=ini)
        return (True, tk.need_view(t, pool=pool, node_filter=node_filter, entry_filter=entry_filter)) if t else (False, tk.tr("tree.title.empty"))
    if do == "list-adds":
        rows = [x for x in tk.need_adds(root) if tk._entry_ok(entry_filter, x, "adds")]
        return True, "\n".join(f"i{x.get('n')} {x.get('text') or ''}" for x in rows) or tk.tr("tree.view.none")
    if do in ("move", "void"):   # 移动、作废（约定 2.8）：只对需求根的原话；move 的 --to 写 短名#K 或 new
        if not tk.is_need_root(root): return False, tk.tr("tree.need.not_root", ref=tk.ref(root))
        who = str(req.get("who") or "")
        if do == "void":
            msg, e = tk.need_void(root, req.get("n"), who, str(req.get("text") or ""), entry_filter=entry_filter)
            return (True, msg) if not e else (False, e)
        to = str(req.get("to") or "").strip()
        dst = "new" if to == "new" else tk.resolve(to, tk.all_tasks() if pool is None else pool)[0]
        if to != "new" and not dst: return False, tk.tr("tree.need.ref_bad")
        msg, e = tk.need_move(root, req.get("n"), dst, who, entry_filter=entry_filter)
        return (True, msg) if not e else (False, e)
    return False, tk.Usage(tk.tr("tree.usage.need"))

def tree_command(req, task=None, pool=None, by_id=None, node_filter=None, entry_filter=None):
    """tasks.py tree 的服务端实现：一棵树一节点一行。pool/by_id/node_filter/entry_filter 同 need_command。"""
    root, err = tk.tree_target(str(req.get("task") or ""), task, pool, by_id)
    return (True, tk.tree_text(root, pool=pool, node_filter=node_filter, entry_filter=entry_filter)) if root else (False, err)


SYSTEM_INITIATOR_TYPES = ("schedule", "webhook")
WH_IDEM_PREFIX = "wh:"


def is_human_instruction(item):
    return (isinstance(item, dict) and item.get("kind") == tk.INSTRUCTION_KIND
            and not item.get("proxy")
            and (bool(item.get("owner")) or tk.clean_initiator(item.get("initiator")).get("type") == "human"))


def is_ext_webhook_turn(t, include_fetched=False):
    et = (t or {}).get("ext_owner_turn")
    if et is None:
        return False
    statuses = ("running", "done", "failed", "lost") if include_fetched else ("running",)
    here = (t.get("turn") or 0) + (0 if t.get("status") in statuses else 1)
    if et != here:
        return False
    if not t.get("id"):
        return True
    items = tk.inbox_items(t["id"])
    if not include_fetched:
        return not any(tk.is_human_instruction(x) and not x.get("fetched") for x in items)
    wh_n = max((int(x.get("n") or 0) for x in items if str(x.get("idem") or "").startswith(tk.WH_IDEM_PREFIX)), default=0)
    return not any(tk.is_human_instruction(x) and (int(x.get("n") or 0) > wh_n or not x.get("fetched")) for x in items)


def is_system_origin(t):
    """任务本身是否由系统（定时/webhook）发起且未被真人指令介入。供信箱路由隔离，保证人派出的任务被外部事件唤醒时仍归属人类路由。"""
    if not isinstance(t, dict):
        return False
    ini = tk.clean_initiator(t.get("initiator"))
    if not ini and not tk.is_chat_task(t):
        ini = tk.clean_initiator(tk._requester_initiator(t))
    base_sys = bool(t.get("schedule")) or (ini.get("type") in tk.SYSTEM_INITIATOR_TYPES)
    if not base_sys:
        return False
    if t.get("id") and any(tk.is_human_instruction(x) for x in tk.inbox_items(t["id"])):
        return False
    return True


def is_system_task(t):
    """本轮是否为系统自动静默轮（外部事件唤醒轮，或系统发起且未被人介入）。"""
    if not isinstance(t, dict):
        return False
    if tk.is_ext_webhook_turn(t, include_fetched=True):
        return True
    return tk.is_system_origin(t)
