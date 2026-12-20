"""members_widen：members 拆出的权限临时/永久放宽、审批与续期部件。

Input:  mb 代理、tk、权限请求、任务范围、决策日志
Output: 加宽申请、批准/收回、任务范围冻结与恢复、等批关闭与自动加宽；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的放宽部件（members_widen.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import copy, os, time, uuid

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['_perm_for_aid', '_mark_perm_wait', 'widen_request', '_merge', '_names', 'fixed_next_note', 'revoked_note', 'legacy_frozen_note', '_apply_selfwiden', 'approve', '_perm_wait_rows', '_approval_row', '_perm_row_state', '_perm_wait_states', '_perm_fail_reason', '_perm_fail_text', '_merge_scope_list', 'widen_task_scope', '_widen_scope_for_rows', 'perm_wait_close', 'resolve_perm_wait', 'perm_round_start', 'perm_auto_widen', 'pending_ids', '_add_unique', '_widen_additions', '_self_base_perms', '_without_widening', '_want_text']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def _perm_for_aid(tk, aid):
    """成员审批 mN 对应的权限卡片 pN（落盘以后可能重启过，按执行器引用反查）。"""
    P = tk._mod("perms")
    rows = sorted(P.load(tk)["reqs"], key=lambda x: x.get("n") or 0, reverse=True)
    x = next((y for y in rows if (y.get("exec") or {}).get("type") == "member" and (y.get("exec") or {}).get("ref") == aid), None)
    return (x or {}).get("id") or ""

def _mark_perm_wait(tk, task, aid, pid):
    """在这件在跑任务上登记“这一轮已经向主人申请加宽”：收尾时按结构化登记挂起，不靠成员回不回报、也不猜 BLOCKED 文本。"""
    if not task: return
    tid = int(task)
    lp = os.path.join(tk.tdir(tid), ".lock")
    with tk._Lock(lp):
        t = tk.load(tid)
        if not t or t.get("status") != "running": return
        rows = list(t.get("perm_wait") or [])
        if any(x.get("pid") == pid for x in rows): return
        rows.append({"aid": aid, "pid": pid, "turn": int(t.get("turn") or 0)})
        tk._update_now(tid, perm_wait=rows)

def widen_request(tk, m, want, why, by, task=None, notify=None, auto=False):
    """成员自己申请加宽：收窄部分已经写进档案，只有 want 里这份增量进审批。同一件任务、同一个成员、同一份内容只留一条待批；
    任务记录里登记 perm_wait，批准/拒绝/超时由服务接管。返回 (结果, 给成员的话, mN, pN, 是否新建)。"""
    bad = mb.never(tk, {"read": list((want or {}).get("read") or [])})
    if bad: return "bad", T('；').join(bad), "", "", False
    want = {k: sorted(dict.fromkeys((want or {}).get(k) or [])) for k in mb.WIDEN_KINDS if (want or {}).get(k)}
    if not want: return "bad", T('没写要加宽什么'), "", "", False
    P = tk._mod("perms")
    tid = int(task or 0)
    t = tk.load(tid) if tid else None
    why = (why or "").strip()[:300]
    spec = {"member": m["name"], "task": tid, "want": copy.deepcopy(want), "why": why, **({"auto": True} if auto else {})}   # auto：服务替成员发的（perm_auto_widen）
    fp = P.content_fp(spec)
    aid, hit = "", None
    with mb._lock(tk):
        d = mb.load(tk)
        hit = next((a for a in d["approvals"] if a.get("mode") == "selfwiden" and a.get("member") == m["name"] and int(a.get("task") or 0) == tid
                    and a.get("fp") == fp and a.get("status") == "pending"), None)
        if hit:
            aid = hit["id"]
        else:
            d["seq"] += 1
            aid = f"m{d['seq']}"
            hit = {"id": aid, "member": m["name"], "want": copy.deepcopy(want), "agent": m.get("agent") or "claude", "why": why,
                   "by": by, "status": "pending", "at": time.time(), "mode": "selfwiden", "task": tid, "fp": fp, **({"auto": True} if auto else {})}
            d["approvals"].append(hit)
        pid = hit.get("perm") or mb._perm_for_aid(tk, aid)
        created = not bool(pid)
        if created:
            ref = tk.ref(t) if t else (f"#{tid}" if tid else T('没有任务'))
            lines = [tk.tr("members.perm_widen.line_member", member=mb.display(m), project=m.get("project") or "", parent=mb.parent_shown(tk, m))]
            if t: lines.append(tk.tr("members.perm_widen.line_task", task=ref, title=t.get("title") or ""))
            lines += [tk.tr("members.perm_widen.line_add", items=mb._want_text(tk, want)),
                      tk.tr("members.perm_widen.line_why", why=why or tk.tr("members.perm_widen.no_why")),
                      tk.tr("members.perm_widen.line_by", by=by)]
            st, pid = P.ask(tk, "项目外权限", tk.tr("members.perm_widen.title", member=mb.display(m), aid=aid), lines,
                            {"type": "member", "ref": aid, "spec": copy.deepcopy(spec)}, subject=m["name"], key=fp,
                            can_always=False, to={"task": tid} if tid else {}, by=by)
            hit["perm"] = pid
        d["approvals"] = [x for x in d["approvals"] if x["status"] == "pending"] + [x for x in d["approvals"] if x["status"] != "pending"][-200:]
        mb.save(tk, d)
    if tid: mb._mark_perm_wait(tk, tid, aid, pid)
    tk.decide(T('成员权限申请'), id=aid, member=m["name"], by=by, perm=pid, mode="selfwiden", task=tid)
    items = mb._want_text(tk, want)
    key = "members.perm_widen.receipt" if created else "members.perm_widen.receipt_duplicate"
    return "pending", tk.tr(key, pid=pid, items=items), aid, pid, created

def _merge(a, extra, agent, by):
    out = {k: list(dict.fromkeys(list(a.get(k) or []) + list(extra.get(k) or []))) for k in ("read", "mcp", "devices", "actions")}
    out.update(agent=agent, by=by, at=time.time())
    return out

def _names(refs): return T('、').join(refs)

def fixed_next_note(tk, member, fixed):
    """启动时固定的权限改完后，给主人的生效说明：哪几类从下一个任务起算，哪些在跑任务还按旧快照。"""
    running = [tk.ref(t) for t in tk.all_tasks() if t.get("member") == member and t.get("status") in tk.ACTIVE]
    tail = tk.tr("members.perm.running", items=mb._names(running)) if running else tk.tr("members.perm.no_running")
    names = mb._names(tk.plabel("sched_field", k) for k in fixed)
    return tk.tr("members.perm.fixed_next", fixed=names, running=tail) + T('。')

def revoked_note(tk, member, kind):
    """收回成员已批权限后的生效说明：动作、设备马上收紧；读、MCP、工具从下一个任务起不再给，正在跑的还按开工快照。"""
    label = tk.plabel("sched_field", kind)
    if kind in mb.LIVE_SCOPE_KEYS: return tk.tr("members.perm.live_now", live=label)
    running = [tk.ref(t) for t in tk.all_tasks() if t.get("member") == member and t.get("status") in tk.ACTIVE]
    key = "members.perm.revoked_fixed_running" if running else "members.perm.revoked_fixed_next"
    return tk.tr(key, kind=label, items=mb._names(running))

def legacy_frozen_note(tk, member):
    """升级时冻结了旧范围的在跑任务（scope_legacy）：这次批的权限这一轮到不了它们。批准回执里点名是哪几个、说清怎么办；没有这样的任务返回空串。"""
    frozen = [tk.ref(t) for t in tk.all_tasks() if t.get("member") == member and t.get("scope_legacy") and t.get("status") in tk.ACTIVE]
    return tk.tr("members.perm.legacy_frozen", items=mb._names(frozen)) if frozen else ""

def _apply_selfwiden(tk, m, want):
    """批准成员自己申请的加宽：只把申请里的增量合进它现有范围（收窄、重写在申请时已经落了，不能借批准回填），返回项目外那部分供已批范围记账。"""
    p = copy.deepcopy(m.get("perms") or {})
    if p:
        for k in ("tools", "mcp", "devices", "actions"):
            cur = list(p.get(k) or [])
            mb._add_unique(cur, (want or {}).get(k) or [])
            p[k] = cur
        cur, roots = list(p.get("read") or []), [mb._rp(x) for x in p.get("read") or []]
        for x in (want or {}).get("read") or []:
            rp = mb._rp(x)
            if not any(mb._under(rp, [r]) for r in roots):
                cur.append(rp); roots.append(rp)
        p["read"] = cur
        m["perms"] = p
    return mb.outside(tk, m, want)

def approve(tk, aid, yes=True, late=False, why=""):
    """主人批或不批一条成员权限申请（经权限请求 pN）。返回给主人的话。late：超时自动拒绝以后补批。"""
    with mb._lock(tk):
        d = mb.load(tk)
        x = next((a for a in d["approvals"] if a["id"] == aid), None)
        if not x: return T('没有 {0} 这条申请。', aid)
        if late and x["status"] == "expired": x["status"] = "pending"   # 超时以后补批或再点拒绝：都按这次的选择重新结算
        if x["status"] != "pending": return T('{0} 已经{1}。', aid, T('批过了') if x['status'] == 'approved' else T('处理过了'))
        m = mb.at(d, x["member"])
        if not m or m.get("status") != "active": x["status"] = "void"; mb.save(tk, d); return T('{0} 的成员 {1} 已经不在了，作废。', aid, mb.name_of(tk, x['member']))
        # 申请以后成员换了 harness（P1b MR5）：申请不作废、不用重新申请。批的是成员的项目外权限，不写 harness 条件；
        # 申请和批准记录里的 agent 只是当时用哪家的审计，不参与以后的判定。
        x["status"] = "approved" if yes else "expired" if why == "超时自动拒绝" else "rejected"; x["done"] = time.time()
        if yes:
            extra = mb._apply_selfwiden(tk, m, x["want"]) if x.get("mode") == "selfwiden" else x["want"]
            m["approved"] = mb._merge(mb.approved(tk, m), extra, agent=m.get("agent") or "claude", by=T('主人批 {0}', aid))
        mb.save(tk, d)
    tk.decide(mb.AUDIT_PERM_APPROVAL, id=aid, member=x["member"], approved=yes)
    if x.get("mode") == "selfwiden": mb.resolve_perm_wait(tk, x, yes, why)
    if not yes:
        if x.get("mode") == "selfwiden": return tk.tr("members.perm_widen.denied_owner", aid=aid, member=mb.name_of(tk, x['member']))
        return T('没批 {0}，{1} 照旧只用项目内的权限。', aid, mb.name_of(tk, x['member']))
    if x.get("mode") == "selfwiden":
        return tk.tr("members.perm_widen.approved_owner", aid=aid, member=mb.name_of(tk, x["member"])) + mb.legacy_frozen_note(tk, x["member"])
    msg = tk.tr("members.perm.approved", aid=aid, member=mb.name_of(tk, x["member"]))
    fixed = [k for k in mb.FIXED_SCOPE_KEYS if (x.get("want") or {}).get(k)]
    if fixed: msg += mb.fixed_next_note(tk, x["member"], fixed)
    return msg + mb.legacy_frozen_note(tk, x["member"])

def _perm_wait_rows(t):
    return [x for x in (t.get("perm_wait") or []) if isinstance(x, dict) and x.get("aid")]

def _approval_row(tk, aid):
    return next((a for a in mb.load(tk)["approvals"] if a.get("id") == aid), None)

def _perm_row_state(tk, row):
    a = mb._approval_row(tk, row.get("aid"))
    st = (a or {}).get("status")
    if st == "pending": return "pending", a
    if st == "approved": return "approved", a
    if st == "expired": return "timeout", a
    if st == "rejected": return "denied", a
    return "void", a

def _perm_wait_states(tk, rows):
    return [(row, *mb._perm_row_state(tk, row)) for row in rows]

def _perm_fail_reason(tk, state):
    if state == "timeout": return tk.tr("members.perm_widen.fail_timeout")
    if state == "denied": return tk.tr("members.perm_widen.fail_denied", owner=tk.OWNER_NAME)
    return tk.tr("members.perm_widen.fail_void")

def _perm_fail_text(tk, row, a, state):
    return tk.tr("members.perm_widen.failed", pid=row.get("pid") or (a or {}).get("perm") or "?",
                 items=mb._want_text(tk, (a or {}).get("want") or {}), why=mb._perm_fail_reason(tk, state))

def _merge_scope_list(cur, adds, kind):
    out = list(cur or [])
    if kind == "read":
        roots = [mb._rp(x) for x in out]
        for x in adds or []:
            rp = mb._rp(x)
            if not any(mb._under(rp, [r]) for r in roots):
                out.append(rp); roots.append(rp)
    else: mb._add_unique(out, adds or [])
    return out

def widen_task_scope(tk, t, want):
    """主人批准后，把这件任务冻结的 TaskScope 精确放大到申请项：只合并不重写，旧的收窄保留；动作/设备只有任务快照本来就冻结时才写，
    成员范围的这两项本来就是每次现读。文件不在任务目录（旧数据）先复制进来再改。返回要补进任务记录的字段；放大不了记日志、返回已能补的部分。"""
    p = t.get("scope") or ""
    if not p: return {}
    kv = {}
    td = mb._rp(tk.tdir(t["id"]))
    if not mb._under(mb._rp(p), [td]):
        fields = {"scope": p}
        try: tk._freeze_scope(t["id"], fields, agent=t.get("agent") or "")
        except Exception as e:
            mb.log.warning("perm widen scope freeze failed task=%s: %s: %s", t.get("id"), type(e).__name__, e)
            return {"perm_widen_failed": f"freeze {type(e).__name__}: {e}"[:300]}   # 带原因交回调用方，由它记进决策日志（_widen_scope_for_rows）
        if fields.get("scope") and fields["scope"] != p:
            p = fields["scope"]; kv["scope"] = p
    sc, why = mb._scope_object(p)
    if why:
        mb.log.warning("perm widen scope unreadable task=%s path=%s: %s", t.get("id"), p, why)
        return kv
    touched = set()
    for k in mb.FIXED_SCOPE_KEYS + mb.LIVE_SCOPE_KEYS:
        vals = list((want or {}).get(k) or [])
        if not vals or (k in mb.LIVE_SCOPE_KEYS and k not in sc): continue
        old = list(sc.get(k) or [])
        new = mb._merge_scope_list(old, vals, k)
        if new != old:
            sc[k] = new; touched.add(k)
    if not touched: return kv
    fid = uuid.uuid4().hex
    if isinstance(sc.get("caps"), list) and ({"tools", "mcp"} & touched):
        try:
            caps = mb._pc().translate_legacy_tools(sc.get("tools") or [])
            rules = mb._pc().shell_scope_rules(sc.get("tools") or [])
            if sc.get("shell_qualified_dropped") and rules["qualified"] and not rules["whole"]: caps = [x for x in caps if x != "shell.exec"]
            if sc.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")
            sc["caps"] = caps
        except ValueError as e:
            mb.log.warning("perm widen scope caps failed task=%s path=%s: %s", t.get("id"), p, e)
            return kv
    if any(k in sc for k in mb.SCOPE_V2_KEYS): sc["freeze_id"] = fid
    try: tk.fsio.write_json(p, sc, 1)
    except Exception as e:
        mb.log.warning("perm widen scope write failed task=%s path=%s: %s: %s", t.get("id"), p, type(e).__name__, e)
        return kv
    kv.update(scope=p, scope_freeze=fid)
    tk.decide(T('权限批准刷新任务范围'), task=tk.ref(t), member=t.get("member") or "", items=",".join(sorted(touched)))
    return kv

def _widen_scope_for_rows(tk, t, states):
    kv = {}
    for row, state, a in states:
        if state != "approved" or not a: continue
        got = mb.widen_task_scope(tk, t, a.get("want") or {})
        failed = got.pop("perm_widen_failed", None)
        if failed:   # 放大任务范围没成：权限已经批了，任务这一轮还按旧的冻结范围跑；记进决策日志，不悄悄略过
            tk.decide(T('权限批准刷新任务范围'), task=tk.ref(t), member=t.get("member") or "", why=T('任务范围没放大：{0}', failed))
        kv.update(got)
    return kv

def perm_wait_close(tk, tid):
    """一件在跑任务收尾时，先结算本轮登记过的加宽申请。返回 True 表示这件任务的结果已经由权限等待链路接管，调用方不再按智能体自己的 handback 交回。"""
    action, text = "", ""
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        t = tk.load(tid)
        rows = mb._perm_wait_rows(t or {})
        if not t or not rows or t.get("status") != "running": return False
        states = mb._perm_wait_states(tk, rows)
        bad = next(((row, state, a) for row, state, a in states if state in ("denied", "timeout", "void")), None)
        if bad:
            row, state, a = bad
            text = mb._perm_fail_text(tk, row, a, state)
            tk._update_now(tid, status="failed", perm_wait=None, hold=None, verify_round=0)
            action = "failed"
        elif all(state == "approved" for _row, state, _a in states):
            kv = mb._widen_scope_for_rows(tk, t, states)
            kv.update(status="approved", perm_wait=None, hold=None, approved_at=time.time())
            tk._update_now(tid, **kv)
            action = "approved"
        else:
            row, _a = next((row, a) for row, state, a in states if state == "pending")
            why = tk.tr("members.perm_widen.hold", owner=tk.OWNER_NAME, pid=row.get("pid") or "?", items=mb._want_text(tk, (_a or {}).get("want") or {}))
            now = time.time()
            hold = {"why": why[:300], "who": tk.SERVICE_WHO, "on": [], "ts": now, "at": now, "told": 0}
            tk._update_now(tid, status="waiting", hold=hold)
            action = "waiting"
    if action == "failed": tk.event(tid, "failed", text)
    return bool(action)

def resolve_perm_wait(tk, x, yes, why=""):
    """成员加宽申请定了以后接管对应任务：批准先给任务留恢复类说明；申请都批了就把 waiting/超时失败中的任务重新排队，拒了或超时就把等着的任务带原因交回。
    还在跑的这一轮不硬停：收尾由 perm_wait_close 结算。"""
    tid = int((x or {}).get("task") or 0)
    if not tid: return
    first = tk.load(tid)
    if not first or not any(row.get("aid") == x.get("id") for row in mb._perm_wait_rows(first)): return
    items = mb._want_text(tk, x.get("want") or {})
    if yes:
        tk.inbox_add(tid, tk.SERVICE_WHO, False, tk.tr("members.perm_widen.inbox_approved", pid=x.get("perm") or "?", items=items),
                     kind="留言", cls=tk.RECOVERY_CLS, idem=f"perm-widen-approved:{x.get('id')}:{tid}")
    action, text = "", ""
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        t = tk.load(tid)
        rows = mb._perm_wait_rows(t or {})
        if not t or not any(row.get("aid") == x.get("id") for row in rows): return
        states = mb._perm_wait_states(tk, rows)
        if yes and t.get("status") in ("waiting", "failed") and all(state == "approved" for _row, state, _a in states):
            kv = mb._widen_scope_for_rows(tk, t, states)
            kv.update(status="approved", perm_wait=None, hold=None, approved_at=time.time())
            tk._update_now(tid, **kv)
            action = "approved"
        elif not yes and t.get("status") == "waiting":
            bad = next(((row, state, a) for row, state, a in states if state in ("denied", "timeout", "void")), None)
            if bad:
                row, state, a = bad
                text = mb._perm_fail_text(tk, row, a, state)
                tk._update_now(tid, status="failed", perm_wait=None, hold=None, verify_round=0)
                action = "failed"
    if action == "failed": tk.event(tid, "failed", text)

def perm_round_start(tk, tid):
    """开一轮前：上一轮护栏记下的读边界拒绝不算这一轮的；带范围的成员任务（含定时任务）把发件箱建好（箱里的护栏记拒绝只写得进它）。"""
    t = tk.load(tid)
    if not t or not t.get("scope") or (not t.get("member") and not t.get("schedule")): return
    if t.get("guard_denied"): tk.update(tid, guard_denied=[])
    p = os.path.join(tk.tdir(tid), "outbox.jsonl")
    if not os.path.exists(p): tk.fsio.write(p, "")

def perm_auto_widen(tk, tid, hb):
    """兜底（主人 2026-12-15 定：权限不够要主动申请，不该直接卡住）：成员没自己申请就按卡住交回，而这一轮护栏记下它读项目外路径被读边界拦过——
    服务照记录替它发申请，任务挂起等批。只按结构化记录判（交回命令里的结局字段、任务记录上护栏经发件箱记的 guard_denied），不看正文关键词；
    凭据、实例目录这类申请不了的路径不进申请（凭据、实例边界类的拒绝护栏本来就不记）；同一件任务只自动替它申请一次（perm_auto），免得来回循环。
    返回 True 表示这件任务的结果由权限等待链路接管。"""
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        t = tk.load(tid)
        if not t or t.get("status") != "running" or (hb or {}).get("verdict") != "blocked": return False
        if mb._perm_wait_rows(t) or t.get("perm_auto"): return False
        sched = bool(t.get("schedule"))
        if sched:
            sm = t.get("scope_member") or ""
            m = mb.by_name(tk, sm) if sm else None
            use_member = bool(m and m.get("status") == "active" and m.get("perms"))
        else:
            m = mb.by_name(tk, t.get("member") or "") if t.get("member") else None
            if not m or m.get("status") != "active": return False
            use_member = True
        repo = mb._rp((m.get("repo") if use_member and m else "") or t.get("repo") or "/")
        paths = []
        for p in sorted({mb._rp(x["path"]) for x in t.get("guard_denied") or [] if isinstance(x, dict) and isinstance(x.get("path"), str) and x.get("path")}):
            if mb._under(p, [repo]) or mb.never(tk, {"read": [p]}): continue
            paths.append(p)
        if not paths: return False
        snapshot = dict(t)
    if sched and not use_member:
        return tk._mod("scheduler").widen_read_request(tk, snapshot, paths)
    first = mb.path_text(tk, paths[0])
    shown = first if len(paths) == 1 else tk.tr("members.perm_widen.more_paths", first=first, n=len(paths))
    st, _msg, aid, pid, _created = mb.widen_request(tk, m, {"read": paths}, tk.tr("members.perm_widen.auto_why", path=shown), tk.tr("members.perm_widen.auto_by"), tid, auto=True)
    if st != "pending": return False
    tk.update(tid, perm_auto={"aid": aid, "pid": pid, "at": time.time()})
    return mb.perm_wait_close(tk, tid)

def pending_ids(tk): return [a["id"] for a in mb.load(tk)["approvals"] if a["status"] == "pending"]

def _add_unique(dst, vals):
    for v in vals:
        if v not in dst: dst.append(v)

def _widen_additions(tk, m, old, new):
    """成员自己写宽的那一版，相对原范围多出来的是哪几项。读路径按真实路径归一并按包含关系判；项目仓库里的读本来就有，不算要批的加宽。
    名单按精确项判；只写增量，排序后同一份申请有稳定内容。"""
    out = {}
    for k in ("tools", "mcp", "devices", "actions"):
        cur = set(old.get(k) or [])
        vals = []
        mb._add_unique(vals, [x for x in new.get(k) or [] if x not in cur])
        if vals: out[k] = sorted(vals)
    roots, repo = [mb._rp(x) for x in old.get("read") or []], mb._rp(m.get("repo") or "/")
    vals = []
    for x in new.get("read") or []:
        rp = mb._rp(x)
        if not mb._under(rp, [repo]) and not any(mb._under(rp, [r]) for r in roots): mb._add_unique(vals, [rp])
    if vals: out["read"] = sorted(vals)
    return out

def _self_base_perms(tk, m):
    """成员自己改权限时的原范围。还没写过权限字段的默认成员没有档案里的清单：按它模板的默认工具、空的加读/MCP/设备/动作算；
    这样它第一次写范围仍是先收窄、项目外增量等主人批，不会因为“原来没清单”被直接拒掉。"""
    if m.get("perms") is not None: return m.get("perms") or {}
    return {"read": [], "tools": list(mb.TEMPLATES.get(m.get("template") or "执行", mb.TEMPLATES["执行"]).get("tools") or []),
            "mcp": [], "devices": [], "actions": []}

def _without_widening(new, adds):
    """成员自己写宽的那版先落多少：收窄、重写当场生效，加宽项留下等主人批；没批之前绝不能先把加宽写进范围。"""
    out = copy.deepcopy(new)
    for k, vals in (adds or {}).items():
        if k == "read": out[k] = [x for x in out.get(k) or [] if mb._rp(x) not in vals]
        else: out[k] = [x for x in out.get(k) or [] if x not in vals]
    return out

def _want_text(tk, want):
    """一份要加宽的权限给人看：按固定顺序列哪几类、哪几项。"""
    parts = []
    for k in mb.WIDEN_KINDS:
        vals = list((want or {}).get(k) or [])
        if not vals: continue
        shown = [mb.path_text(tk, x) for x in vals] if k == "read" else vals
        parts.append(tk.tr("members.perm_widen.item", kind=tk.plabel("sched_field", k), items=T('、').join(shown)))
    return T('；').join(parts) or T('没写')
