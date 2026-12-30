#!/usr/bin/env python3
"""bridge 的权限请求（#114，4.1）：把各处的请求发给主人（卡片或文字），主人的选择交执行器办；超时自动拒绝并挂起；/allow /always /deny /perms。

Input:  perms.py 的请求；主人的文字命令；飞书卡片按钮回调（card.action.trigger，lark-cli 收）
Output: 执行器表 br.perm_execs()；perm_send、perm_tick（task_loop 每拍调）；perm_command；卡片和菜单的旧公开名字一行转发到渠道层；event_loop 收一类事件，card_loop 收按钮、menu_loop 收菜单点击，各有就绪标记
Pos:    拆出去的 bridge 模块，经 br. 现取 bridge 的全局名字；按 __all__ 绑回 bridge
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, secrets, shlex, subprocess, time

__all__ = ["perm_execs", "perm_send", "perm_tick", "perm_command", "perm_decide", "perm_decide_structured", "perm_hold", "perm_wake", "perm_card", "perm_card_done",
           "perm_supersede_notify", "cards_on", "card_send", "card_update", "card_loop", "card_handle", "more_card", "agents_view_card", "perm_task_ask", "perm_sched_ask", "card_btn", "btn_rows", "event_loop", "menu_loop", "approval_public"]

_P = None
def P():
    """权限模块按实例加载一次；每拍不再重新编译这份模块。"""
    global _P
    if _P is None: _P = br.tasks._mod("perms")   # 本模块本身就是按实例加载的一份，缓存不会再串实例
    return _P


# ---------- 执行器：权限请求定了以后真正去办的事 ----------
def _ex_act(tk, x, yes, why):
    return br.acts.approve(tk, x["exec"]["ref"], yes, "" if why.startswith("主人") else why)


def _ex_grant(tk, x, yes, why):
    return br.grant_decide(x["exec"]["ref"], yes, late=x.get("was") == "expired", why=why)


def _ex_member(tk, x, yes, why):
    return br.tasks.members.approve(tk, x["exec"]["ref"], yes, late=x.get("was") == "expired", why=why)


def tell_member_slot_wait(t, why):
    """批了以后临时成员名额还满：原会话（发起人看得到）和主人私聊都说清这件活在等什么。幂等键按任务，重试不刷屏。"""
    n = br.tasks.ref(t)
    text = br.tasks.tr("task.member_slot.wait", ref=n, title=t.get("title") or "", why=why)
    try: br.task_say(t, text, f"ms{t['id']}")
    except Exception: br.log.exception("member slot wait origin notice failed")
    try:
        ch = br.tasks.origin_place(t.get("origin"), t).get("channel") or br.channels.owner_default()
        br.owner_post(ch, text, f"mso{t['id']}")
    except Exception: br.log.exception("member slot wait owner notice failed")


def approve_task_member(t):
    """批准前先补建预约的临时成员。返回 (任务, 还在等成员空位的原因)；空串就是成员已在（或这件活本来不预约）。"""
    if not t.get("pending_member") or t.get("member"): return t, ""
    t, ok, why = br.tasks.materialize_pending_member(t)
    return t, "" if ok else why


def _ex_task(tk, x, yes, why):
    t = br.tasks.load(int(x["exec"]["ref"]))
    if not t: return T('任务不在了。')
    n = br.tasks.ref(t)
    if t["status"] not in ("pending", "expired"): return T('{0} 现在是“{1}”，不用再定。', n, br.tasks.LABEL.get(t['status']))
    if not yes:
        st = "expired" if why == "超时自动拒绝" else "rejected"
        if t["status"] != st and t["status"] in ("pending", "expired"): br.tasks.update(t["id"], status=st)
        who = br.owner_as(br.owner_dm_task(t))   # 任务的原会话是主人私聊：对主人说“你”；群、同事那儿说主人的名字
        br.task_say(t, (T('{0}（{1}）等了 {2}，没人批，先挂起，{3}之后还能补批。', n, t['title'], br.tasks.present.fmt_duration(x['ttl'], br.tasks.LANG), who) if st == "expired" else T('{0}（{1}）{2}没批。', n, t['title'], who)), f"ap{t['id']}{st}")
        return T('{0} 不做了。', n) if st == "rejected" else T('{0} 挂起了。', n)
    t, slot_wait = approve_task_member(t)
    br.tasks.update(t["id"], status="approved", approved_at=time.time())
    if slot_wait:
        t = br.tasks.load(t["id"]) or t
        tell_member_slot_wait(t, slot_wait)
        return br.tasks.tr("task.member_slot.approved_waiting", ref=n)
    br.task_say(t, T('{0}批了 {1}（{2}），开工后在这儿报进度。', br.owner_as(br.owner_dm_task(t)), n, t['title']), f"ap{t['id']}")
    return T('{0} 排上了。', n)


def _ex_sched(tk, x, yes, why):
    ref = x["exec"]["ref"]
    if yes and ((sc := br.sch.by_ref(ref)) or {}).get("status") == "stopped":
        return tk.tr("schedule.stopped.no_need", ref=ref)
    if not yes and why == "超时自动拒绝": return T('{0} 留在“等批”，不跑。', ref)   # 挂起：还能补批
    return br.sch.command(tk, "approve" if yes else "stop", ref, True, _perm_exec=True)[1]


def _ex_reg(tk, x, yes, why):
    name = x["exec"]["ref"]
    if not yes: return T('动作 {0} 没登记。', name)
    br.acts.write_spec(tk, name, x["exec"]["spec"])
    tk.decide(T('登记动作'), action=name, perm=x["id"])
    return T('动作 {0} 登记好了。', name)


def _ex_hook(tk, x, yes, why):
    if not yes:
        br.hook_staged(x["exec"]["ref"], drop=True)
        return T('没接这个外部来源。')
    return br.hook_apply(x["exec"]["ref"], x["exec"]["spec"], x["id"])


def _ex_schedupd(tk, x, yes, why):
    ref = x["exec"]["ref"]
    if not yes:
        return br.sch.drop_keyed_update(tk, ref, x["id"], expired=why == tk.plabel("perm", "timeout_auto_deny", "zh")) or tk.tr("schedule.keyed.denied", ref=ref)
    try:
        msg = br.sch.apply_keyed_update(tk, ref, ((x["exec"] or {}).get("spec") or {}).get("key_spec"), x["id"], fp=tk._mod("perms").fp_of(x), gen=int(x.get("gen") or 0))
        if msg == tk.tr("schedule.keyed.missing", ref=ref):
            return {"failed": True, "final": True, "msg": msg, "next": tk.tr("perms.next_resubmit", deny=br.tasks.present.approval_cmd("deny", x["id"]))}
        return msg
    except br.sch.StaleKeyedUpdate as e:
        return {"superseded": True, "msg": str(e)}
    except RuntimeError as e:
        if str(e) == tk.tr("schedule.keyed.probe_changed"):
            return {"failed": True, "final": True, "msg": str(e), "next": tk.tr("perms.next_resubmit", deny=br.tasks.present.approval_cmd("deny", x["id"]))}
        raise


def _schedread_match(t, pid):
    """这件任务是不是在等这条 schedread 权限申请：按任务记录上的 perm_auto 或 hold 里的 pid 认。"""
    if not pid or not t: return False
    return ((t.get("perm_auto") or {}).get("pid") == pid) or ((t.get("hold") or {}).get("pid") == pid)


def _schedread_fail_task(tk, tid, pid, text, only_waiting=True):
    """拒绝/超时/定时任务已停用：在任务锁下把仍在等这条 pid 的任务改成 failed 并发失败事件（含 pid 和原因）。"""
    if not tid: return False
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        t = tk.load(tid)
        if not t or not _schedread_match(t, pid): return False
        if only_waiting and t.get("status") != "waiting": return False
        tk._update_now(tid, status="failed", hold=None, verify_round=0)
    tk.event(tid, "failed", text)
    return True


def _perm_recovery_note(tk, tid, text, idem=""):
    """给任务收件箱留一条恢复类说明：项目外仓库批准/拒绝/结果与 schedread 审批结果共用这一处调用。"""
    tk.inbox_add(tid, tk.SERVICE_WHO, False, text, kind="留言", cls=tk.RECOVERY_CLS, **({"idem": idem} if idem else {}))


def _ex_schedread(tk, x, yes, why):
    """独立/无归属定时任务的项目外读权限执行器：批准只把规范路径合并写进 schedules/<sid>/scope.json，并把等批的这一轮任务
    冻结范围放大、清 hold、改回 approved 续跑；拒绝或超时绝不改范围文件，只把等批任务按失败带原因交回。"""
    ex = x.get("exec") or {}
    spec = ex.get("spec") or {}
    ref = str(spec.get("schedule") or ex.get("ref") or "")
    tid = int(spec.get("task") or 0)
    raw = [p for p in (spec.get("read") or []) if isinstance(p, str) and p]
    paths = sorted(dict.fromkeys(os.path.realpath(os.path.expanduser(p)) for p in raw))
    pid = x.get("id") or "?"
    items = tk.members._want_text(tk, {"read": paths}) if paths else T('没写')
    if not yes:
        reason = (tk.tr("members.perm_widen.fail_timeout")
                  if why == tk.plabel("perm", "timeout_auto_deny", "zh") or why == "超时自动拒绝"
                  else tk.tr("members.perm_widen.fail_denied", owner=tk.OWNER_NAME))
        _schedread_fail_task(tk, tid, pid, tk.tr("schedread.failed_event", pid=pid, items=items, why=reason))
        return tk.tr("schedread.denied_owner", ref=ref, pid=pid)
    fail_msg = ""
    with br.sch._lk(tk):
        sc = br.sch.by_ref(ref)
        if not sc or sc.get("status") in ("stopped", "done"):
            fail_msg = tk.tr("schedread.schedule_gone", ref=ref)
        elif not paths:
            fail_msg = tk.tr("schedread.no_paths", ref=ref)
        elif tk.members.never(tk, {"read": paths}):
            fail_msg = tk.tr("schedread.never_path", ref=ref)
        else:
            sp = os.path.join(br.sch.DIR, str(sc["id"]), "scope.json")
            obj = None
            try:
                with open(sp, encoding="utf-8") as f: obj = json.load(f)
                if not isinstance(obj, dict): raise ValueError("scope file is not an object")
            except Exception as e:
                fail_msg = tk.tr("schedread.scope_unreadable", ref=ref, error=f"{type(e).__name__}: {e}")
            if not fail_msg:
                cur = list(obj.get("read") or [])
                roots = [os.path.realpath(os.path.expanduser(str(r))) for r in cur if isinstance(r, str) and r]
                for p in paths:
                    if not any(p == r or p.startswith(r.rstrip(os.sep) + os.sep) for r in roots):
                        cur.append(p); roots.append(p)
                obj["read"] = cur
                try: tk.fsio.write_json(sp, obj, 1)
                except Exception as e: fail_msg = tk.tr("schedread.scope_write_failed", ref=ref, error=f"{type(e).__name__}: {e}")
    if fail_msg:
        _schedread_fail_task(tk, tid, pid, tk.tr("schedread.failed_event", pid=pid, items=items, why=fail_msg))
        return {"failed": True, "final": True, "msg": fail_msg}
    if tid and tk.load(tid):
        _perm_recovery_note(tk, tid, tk.tr("schedread.inbox_approved", pid=pid, items=items), idem=f"schedread-approved:{pid}:{tid}")
    if tid:
        with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
            t = tk.load(tid)
            if t and _schedread_match(t, pid) and t.get("status") in ("waiting", "failed"):
                kv = tk.members.widen_task_scope(tk, t, {"read": paths})
                kv.pop("perm_widen_failed", None)
                kv.update(status="approved", hold=None, approved_at=time.time())
                tk._update_now(tid, **kv)
    return tk.tr("schedread.approved_owner", ref=ref, pid=pid, items=items)


def _ex_psecret(tk, x, yes, why):
    """项目密钥申请的执行器：批了只给主机上设值的命令，不写值、不改权限；拒了说原因；决策日志不带任何密钥值。"""
    spec = dict((x.get("exec") or {}).get("spec") or {})
    project, name = str(spec.get("project") or ""), str(spec.get("name") or "")
    if yes:
        cmd = tk.TASKS_CMD + " secret set " + shlex.quote(project) + " " + shlex.quote(name) + " --from-file " + tk.tr("psecret.ask.file_arg")
        tk.decide("psecret", id=x["id"], project=project, name=name, allowed=True)
        return tk.tr("psecret.ask.approved", cmd=cmd)
    # 主人选择/超时传进来的 why 是内部协议词，按当前实例语言归一后再给人看：
    # 英文实例里 perms.decide 传的是“主人Deny”，超时传的是中文“超时自动拒绝”，都不能原样漏进回执。
    if why == "超时自动拒绝" or why == tk.plabel("perm", "timeout_auto_deny", "zh"):
        reason = tk.plabel("perm", "timeout_auto_deny")
    elif not why or why.startswith("主人"):
        reason = tk.plabel("perm_choice", "deny")
    else:
        reason = why
    tk.decide("psecret", id=x["id"], project=project, name=name, allowed=False, why=why)
    return tk.tr("psecret.ask.denied", reason=reason)


def _ex_fetchrepo(tk, x, yes, why):
    """项目外仓库的主人批准执行器（#284）：批了才解析 MR 分支并落盘；结果和失败都回进任务收件箱（恢复类，一处调用）。"""
    spec = dict((x.get("exec") or {}).get("spec") or {})
    t = br.tasks.load(int(spec.get("task") or 0)) if spec else None
    n = br.tasks.ref(t) if t else str((x.get("exec") or {}).get("ref") or "")
    if yes and (not t or t.get("status") not in ("running", "waiting", "approved")):
        return tk.tr("fetch.owner_failed", ref=n or "?", error=tk.tr("fetch.worktree_missing"))
    if not yes:
        note, reply = tk.tr("fetch.denied", ref=n), tk.tr("fetch.denied", ref=n)
    else:
        req = {"repo": spec.get("input") or "", "ref": spec.get("ref") or ""}
        try:
            got, _direct = br.tasks.fetch_spec(t, req, resolve=True)
            br.tasks.fetch_execute(t, got)
        except ValueError as e:
            err = str(e)
            note, reply = tk.tr("fetch.inbox_failed", repo=spec.get("input") or "", error=err), tk.tr("fetch.owner_failed", ref=n, error=err)
        else:
            if got.get("mr"): detail = tk._mr_detail(got)   # 取的时候定下的本地分支名（同名时是别名）要和当场取的回执一致
            elif got.get("ref"): detail = tk.tr("fetch.branch_detail", branch=got["ref"])
            else: detail = ""
            note = tk.tr("fetch.inbox_result", repo=spec.get("input") or "", path="_ext/" + got["name"], detail=detail)
            reply = tk.tr("fetch.owner_done", ref=n, path="_ext/" + got["name"])
    if t: _perm_recovery_note(br.tasks, t["id"], note)
    return reply


def _ex_mergepr(tk, x, yes, why):
    """合并请求的审批执行器：批/拒都交给合并核心（实时重核成员、仓库、平台，按申请时的头提交和目标分支合并）；
    给任务收件箱的说明复用恢复类说明的唯一入口（不新增 inbox_add 调用点）。"""
    res, note = tk.merge_pr.execute_approved(tk, x, yes, why, run=tk._fetch_gh_run)
    tid = (x.get("to") or {}).get("task")
    if tid and note:
        _perm_recovery_note(br.tasks, int(tid), note, idem=f"perm-merge:{x['id']}")
    return res


def perm_execs():
    return {"act": _ex_act, "grant": _ex_grant, "member": _ex_member, "task": _ex_task, "sched": _ex_sched, "schedupd": _ex_schedupd,
            "schedread": _ex_schedread, "reg": _ex_reg, "hook": _ex_hook, "fetchrepo": _ex_fetchrepo, "psecret": _ex_psecret,
            "mergepr": _ex_mergepr}


# ---------- 发给主人 ----------
def _perm_question(x):
    """一条权限请求的中立提问。data 是权限请求本身：飞书靠它拼出和迁移前逐字节相同的卡片；文字版用perms.py迁移前的全文。"""
    value = lambda c: {"perm": x["id"], "c": c, "n": x.get("nonce", "")}
    options = [{"label": P().choice_label(br.tasks._me(), "once"), "kind": "primary", "value": value("once")}]
    if x.get("can_always"): options.append({"label": P().choice_label(br.tasks._me(), "always"), "kind": "default", "value": value("always")})
    options.append({"label": P().choice_label(br.tasks._me(), "deny"), "kind": "danger", "value": value("deny")})
    return {"id": x["id"], "kind": "perm", "title": x["title"], "body": list(x["lines"]), "tone": "warn",
            "options": options, "hint": "", "text": P().text_of(br.tasks._me(), x), "data": dict(x)}


def cards_on():
    return br.channels.card_ui().cards_on()


def card_btn(text, value, kind="default"):
    return br.channels.card_ui().card_btn(text, value, kind)


def btn_rows(btns, per=None):
    return br.channels.card_ui().btn_rows(btns, per)


def perm_card(x, state=""):
    return br.channels.card_ui().perm_card(x, state)


def card_send(card, open_id=None, chat_id=None):
    return br.channels.card_ui().card_send(card, open_id=open_id, chat_id=chat_id)


def card_update(mid, card):
    return br.channels.card_ui().card_update(mid, card)


_PROTO_REQUESTED = {}   # 有序：超过 2048 条按插入先后淘汰最旧

def approval_public(x):
    """权限请求的脱敏快照：去掉卡片 nonce，decision 用协议词。"""
    out = dict(x or {})
    out.pop("nonce", None)
    raw = out.get("choice") or out.get("decision")
    out["decision"] = {"once": "allow_once", "always": "allow_always", "deny": "deny"}.get(raw)
    return out

def _proto_call(name, approval):
    """有协议服务就广播一条权限事件；没有、方法不在或广播抛异常都返 False。"""
    proto = getattr(br, "PROTO", None)
    fn = getattr(proto, name, None) if proto is not None else None
    if not callable(fn): return False
    error = ""
    try: fn(approval)
    except Exception as exc:
        br.log.exception("PROTO.%s failed", name)
        error = str(exc) or type(exc).__name__
    return not error


def perm_send(x):
    """把一条请求发给主人：渠道支持且卡片可用时发卡片；不支持、不可用或发不出去时发同一个提问的文字版。"""
    tk = br.tasks._me()
    cur = P().get(tk, x["id"])
    proto_ok = x["id"] in _PROTO_REQUESTED or bool(cur and cur.get("notified") and cur.get("how") == "proto")
    if not (cur and cur.get("notified")) and not proto_ok:
        if _proto_call("emit_approval_requested", br.approval_public(x)):
            proto_ok = True
            _PROTO_REQUESTED[x["id"]] = time.time()
            if len(_PROTO_REQUESTED) > 2048: _PROTO_REQUESTED.pop(next(iter(_PROTO_REQUESTED)), None)
    preferred = x.get("channel") or br.channels.owner_default()   # 发到请求来的那个渠道上主人的私聊；没配时 owner_channel 照老规矩换能用的
    cname = br.owner_channel(preferred)
    if not cname:
        if proto_ok:
            P().mark_notified(tk, x["id"], None, "proto", "")
            return True
        return False
    ch = br.channels.get(cname)
    q = _perm_question(x)
    if ch.can_card(q):
        nonce = secrets.token_hex(6)
        with P()._lock(tk):
            d = P().load(tk)
            for y in d["reqs"]:
                if y["id"] == x["id"]: y["nonce"] = nonce
            P().save(tk, d)
        x = dict(x, nonce=nonce)
        q = _perm_question(x)
    app = br.tasks.members.feishu_app_of(tk, x.get("subject") or "")
    with br.use_feishu_app(app or br.feishu_gateway_default_app()):
        ans = ch.ask(q, {"owner": True}, key="perm-" + x["id"])
    if ans.get("how") == "failed":
        if proto_ok:
            P().mark_notified(tk, x["id"], None, "proto", "")
            return True
        return False
    P().mark_notified(tk, x["id"], ans.get("mid"), ans.get("how") or "", ans.get("channel") or cname, app=app)
    return True


def perm_card_done(x, line):
    if x and x.get("how") == "card" and x.get("mid"):
        try:
            cname = x.get("notified_channel") or x.get("channel") or br.channels.owner_default()
            br.channels.get(cname).resolve(_perm_question(x), x["mid"], line)
        except Exception: br.log.exception("card update failed")


def perm_supersede_notify(old_reqs):
    """被同内容新单顶替的旧单：把旧卡标成已作废，并广播一条权限已解决事件。逐条兜底，单条通知失败不影响新单。"""
    tk = br.tasks._me()
    for old in old_reqs or []:
        if not isinstance(old, dict): continue
        try: br.perm_card_done(old, P().superseded_text(tk))
        except Exception: br.log.exception("supersede card update failed for %s", old.get("id"))
        _proto_call("emit_approval_resolved", br.approval_public(old))


# ---------- 挂起和叫醒 ----------
def perm_hold(x):
    """超时自动拒绝以后挂起请求方：等着的任务挂起（不开工、不回复）；在跑的任务和会话留一句话。"""
    tk, to = br.tasks._me(), x.get("to") or {}
    why = T('等{0}定权限请求 {1}（{2}：{3}），超时已自动拒绝', br.OWNER_NAME, x['id'], P().kind_label(tk, x['kind']), x['title'][:60])
    told = x["exec"]["type"] in ("grant", "act", "mergepr")   # 这三类的执行器自己已经告诉申请方了
    if to.get("task"):
        t = br.tasks.load(int(to["task"]))
        if not t: return
        if t["status"] in ("waiting", "approved"): br.tasks.set_hold(t["id"], why, "服务")
        elif t["status"] == "running" and not told: br.tasks.inbox_add(t["id"], "服务", False, why + T('。这件事先挂起，别换路去做，做别的部分。'), kind="留言")
    elif to.get("sender") and not told:
        try: br.tasks.dl.submit(tk, dict(to["sender"], owner=False, hop=0), "主控", "授权",
                                why + T('。这件事先挂起，别换路去做。'), None, False, {"via": "perm"}, trusted=True)
        except ValueError as e: br.log.warning("perm hold %s: %s", x["id"], e)


def perm_wake(x):
    """补批了：解开当时的挂起。"""
    t = br.tasks.load(int((x.get("to") or {}).get("task") or 0)) if (x.get("to") or {}).get("task") else None
    if t and (t.get("hold") or {}).get("why", "").find(x["id"]) >= 0: br.tasks.update(t["id"], _touch=False, hold=None)


def perm_tick():
    """task_loop 每拍：命令行进程记下、还没发的请求发出去；超时的自动拒绝并挂起。"""
    tk = br.tasks._me()
    for x in P().unnotified(tk)[:5]:
        try: br.perm_send(x)
        except Exception: br.log.exception("perm %s not sent", x["id"])
    for x in P().tick(tk, br.perm_execs()):
        try:
            br.perm_hold(x)
            _proto_call("emit_approval_resolved", br.approval_public(x))
            line = T('超时没人定，自动拒绝并挂起（{0}）。还能补批。', x.get('result') or '')
            if x.get("how") == "card": br.perm_card_done(x, line)
            else:
                preferred = x.get("notified_channel") or x.get("channel") or br.channels.owner_default()
                br.owner_post(preferred, T('{0} {1}回 {2} 补批。', x['id'], line, br.tasks.present.approval_cmd('allow', x['id'])), "perm-x-" + x["id"], app=x.get("notified_app") or "")
        except Exception: br.log.exception("perm %s expire follow-up failed", x["id"])


def perm_decide_structured(pid, choice, by=None):
    """主人定了一条请求，返回结构化结果（供原命令和 bot.approvals.decide 共用）。
    error：not_found / conflict / \"\"；状态落定后更新卡片并按需广播协议事件。"""
    tk = br.tasks._me()
    by = by or br.OWNER_NAME
    P_ = P()
    x0 = P_.get(tk, pid)
    if not x0:
        return {"ok": False, "error": "not_found", "approval": None, "message": T('没有 {0} 这条请求。', pid)}
    if choice == "deny" and x0.get("status") == "allowed" and (x0.get("exec") or {}).get("type") == "grant":
        msg = br.grant_decide(x0["exec"]["ref"], False)   # 读权限批准以后是一段时间的能力：再点拒绝就是收回，不是重复拒绝原请求
        return {"ok": True, "error": "", "approval": br.approval_public(x0), "message": str(msg)}
    msg, x = P_.decide(tk, pid, choice, by, br.perm_execs())
    if x:
        if x0.get("status") == "expired": br.perm_wake(x)
        if x.get("status") in (P_.SUPERSEDED, "failed", "uncertain"):
            line = tk.present.status_word("perm", x["status"], tk.LANG) + T('（') + f"{by} {br.tasks.tzfmt('%m-%d %H:%M')}" + T('）')
        else:
            line = P_.choice_label(tk, choice) + T('（') + f"{by} {br.tasks.tzfmt('%m-%d %H:%M')}" + T('）')
        br.perm_card_done(x, line)
        approval = br.approval_public(x)
        _proto_call("emit_approval_resolved", approval)
        return {"ok": True, "error": "", "approval": approval, "message": str(msg)}
    cur = P_.get(tk, pid) or x0
    st = cur.get("status")
    late = st == "expired" and time.time() - float(cur.get("at") or cur.get("ts") or 0) > P_.LATE_S
    conflict = st in ("allowed", "denied", "executing", "uncertain", "failed", "deciding", P_.SUPERSEDED) or late
    return {"ok": False, "error": "conflict" if conflict else "", "approval": br.approval_public(cur), "message": str(msg)}


def perm_decide(pid, choice, by="主人", terse=False):
    """terse（主人在群里回 /allow pN 这类）：办成了只回一句“已批准”“已拒绝”，请求和结果的明细不进群；
    没办成（没有这条、被顶替、办失败、结果不确定）照回原因，不装作批了。"""
    x0 = P().get(br.tasks._me(), pid)
    res = br.perm_decide_structured(pid, choice, by)
    if x0 and choice == "deny" and x0.get("status") == "allowed" and (x0.get("exec") or {}).get("type") == "grant": return res["message"]
    if terse and res.get("ok") and (res.get("approval") or {}).get("status") == ("denied" if choice == "deny" else "allowed"):
        return T('已拒绝') if choice == "deny" else T('已批准')
    return res["message"]


# ---------- 发起请求的几处 ----------
def perm_task_ask(t, name, snap):
    """非主人真人派的活：发权限请求。成员有“总是允许这个同事”的直接开工。返回 (状态, pN 或说明)。
    成员转手的任务按服务记下的原始发起人认人，不按当前写命令的成员。"""
    tk = br.tasks._me()
    rq = t.get("requester") or {}
    ini = br.tasks.clean_initiator(t.get("initiator"))
    who = ini if ini.get("type") == "human" else {}
    channel = who.get("channel") or rq.get("channel")
    subject = t.get("member") or (t.get("pending_member") or {}).get("name") or ""
    key = br.actor.always_key({"channel": channel, "id": who.get("id") or rq.get("id"), "name": who.get("name") or rq.get("name")})
    st, res = P().ask(tk, "同事请求", T('{0} 想派个长任务 {1}', name, br.tasks.ref(t)), snap.split("\n")[:20], {"type": "task", "ref": t["id"]},
                      subject=subject, key=key, can_always=bool(subject and key),   # 认不出人（键是空串）不给“总是允许”：不然存下一条谁都能套的空键规则
                      to={"task": t["id"]}, by=name, channel=channel)
    if st == "auto":
        t, slot_wait = approve_task_member(br.tasks.load(t["id"]) or t)
        br.tasks.update(t["id"], status="approved", approved_at=time.time())
        if slot_wait: tell_member_slot_wait(br.tasks.load(t["id"]) or t, slot_wait)
        return "auto", ""
    br.tasks.update(t["id"], _touch=False, perm=res)
    x = P().get(tk, res)
    if x: br.perm_send(x)
    return "pending", res


def perm_sched_ask(sc, creator, msg):
    """同事建的定时任务：发权限请求，主体有“总是允许这个同事”的直接批准。挂成员的定时任务按成员记主体；[定时] 块建的不挂成员，
    归到所属项目（项目:<容器短名>），项目合并、改名、撤销跟着项目走——不然主体是空的，主人没法“总是允许”。"""
    tk = br.tasks._me()
    member = sc.get("member") or ""
    subject = member or (P().project_subject(tk, sc["project"]) if sc.get("project") else "")
    key = br.actor.always_key(dict(creator, channel=creator.get("channel") or br.tasks.origin_place(creator.get("origin")).get("channel")))
    st, res = P().ask(tk, "同事请求", T('{0} 建了一个定时任务 {1}', creator.get('name'), sc['ref']), [msg] + br.sch.scope_text(sc, tk).split("\n")[:15],
                      {"type": "sched", "ref": sc["ref"]}, subject=subject, key=key, can_always=bool(subject and key),   # 认不出人不给“总是允许”
                      by=creator.get("name") or "")
    if st == "auto":
        br.sch.command(tk, "approve", sc["ref"], True, _perm_exec=True)
        return "auto", ""
    x = P().get(tk, res)
    if x: br.perm_send(x)
    return "pending", res


# ---------- 主人的命令 ----------
LEGACY = (("grant", r"g\d+"), ("member", r"m\d+"), ("act", r"\S+\.a\d+"))


def perm_command(ev, text, owner):
    """/allow /always /deny pN；/approve /reject 收 pN 和老编号；/perms。不是这些返回 None。"""
    sreg = br.tasks._mod("slash_registry")
    verbs = [sreg.token(sreg.COMMAND_REGISTRY[c], br.tasks.present.approval_cmd).lstrip("/") for c in ("allow", "always", "deny", "approve", "reject")]
    if (bounced := br.group_detail(ev, owner, text)) is not None and any(br.slash_matches(text, v) for v in verbs): return bounced   # 群里主人的 /allow 不带编号：明细看私聊
    m = re.match(r"^/(" + "|".join(re.escape(v) for v in verbs) + r")\s+(\S+)\s*$", text)
    if m:
        verb, ref = m.groups()
        choice = {"allow": "once", "approve": "once", "always": "always", "deny": "deny", "reject": "deny"}[verb]
        tk = br.tasks._me()
        pid = ref if re.fullmatch(r"p\d+", ref) else None
        for typ, pat in LEGACY:
            if not pid and re.fullmatch(pat, ref):
                x = P().find(tk, typ, ref)
                if not x: return None if verb in ("approve", "reject") else T('没有 {0} 对应的权限请求。', ref)   # 老的待批单：交给原来的命令
                pid = x["id"]
        if not pid:
            if verb in ("approve", "reject"): return None   # /approve 短名#N：任务审批另有处理
            return T('写法：/{0} pN（权限请求的编号）。', verb)
        if not owner: return T('权限请求只有主人能定。')
        return br.perm_decide(pid, choice, br.OWNER_NAME, terse=ev.get("chat_type") != "p2p")   # 群里只回一句已批准，明细不进群
    bad = re.match(r"^/(" + "|".join(re.escape(v) for v in verbs) + r")(?:\s|$)", text)
    if bad: return T('写法：/{0} pN（权限请求的编号）。', bad.group(1))
    perms_tok = sreg.token(sreg.COMMAND_REGISTRY["perms"], br.tasks.present.approval_cmd)
    m = re.match(r"^" + re.escape(perms_tok) + r"(?:\s+(.*))?$", text)
    if m:
        if not owner: return T('只有主人能看、能撤。')
        if ev.get("chat_type") != "p2p": return br.tasks.tr("owner.group_private", cmd=perms_tok)
        tk = br.tasks._me()
        arg = (m.group(1) or "").split()
        # /perms 后面只有 revoke 一个小命令；revoke 要写全“主体 序号”。少写、多写、序号不是数、写错小命令：服务当场回用法（并列出能收回的编号），不交给主控会话
        if arg and arg[0] != "revoke": return tk.tr("perms.usage")
        if len(arg) == 3 and arg[2].isdigit() and int(arg[2]) > 0: return P().revoke(tk, arg[1], int(arg[2]), br.OWNER_NAME)
        if arg: return P().revoke_usage(tk, arg[1] if len(arg) > 1 else None)
        if br.cards_on() and ev.get("chat_type") == "p2p":
            for x in [y for y in P().load(tk)["reqs"] if y["status"] in ("pending", "expired")][:10]:
                if not x.get("mid") or x.get("how") != "card": br.perm_send(x)
        return P().list_text(tk)
    return None


# ---------- 卡片回调 ----------
def more_card(owner):
    return br.channels.card_ui().more_card(owner)


def agents_view_card():
    return br.channels.card_ui().agents_view_card()


def card_handle(ev):
    return br.channels.of(ev).card_handle(ev)


UNSUBSCRIBED = "failed_precondition"   # lark-cli 起不来时报的状态词：这个事件没在开发者后台订阅，重连多少次都一样


def event_loop(stopping, key, handler, ready, tag, off=None):
    """收飞书的一类事件（lark-cli 一个事件键一个 event consume 进程）。ready 是这个进程自己的就绪标记 {"at": 时间}：起来了才写，退出清零；
    两类事件各一份，一个退出不影响另一个。退出就隔一会儿重连。handler(事件 dict) 出错只记日志。
    off 是“没订阅”的标记 dict，给了才认：进程的输出（stderr、stdout）里有 UNSUBSCRIBED，就写 off["at"]、记一条决策日志，不再重连。
    配置只在启动时读，服务重启（配置变了也一样要重启）才清。别的错照旧重连。"""
    fails = 0
    while not stopping.is_set():
        t0 = time.time()
        br.stop_stale_feishu_transport("lark-cli")
        p = subprocess.Popen(["lark-cli", "event", "consume", key, "--as", "bot"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env=br.channels.lark_env())   # 带上实例自己的 lark-cli 配置目录（有才带）
        unsub = []   # 进程自己报的 UNSUBSCRIBED 行
        def err(p=p):
            for l in p.stderr:
                br.log.info("[lark-%s] %s", tag, l.rstrip())
                if "ready" in l.lower(): ready["at"] = time.time()
                if off is not None and UNSUBSCRIBED in l.lower(): unsub.append(l.rstrip())
        th = br.threading.Thread(target=err, daemon=True); th.start()
        for line in p.stdout:
            ready["at"] = ready["at"] or time.time()
            if off is not None and UNSUBSCRIBED in line.lower(): unsub.append(line.rstrip())
            try:
                raw = json.loads(line)
                if tag in ("card", "menu"): br.feishu_lark_kind_event(raw, tag)
                else: handler(raw)
            except Exception: br.log.exception("bad %s event: %s", tag, line[:300])
        rc = p.wait()
        th.join(5)   # 读完 stderr 再清零：晚到的“ready”不能把已退出的进程又标成就绪
        ready["at"] = 0
        if unsub:
            off["at"] = time.time()
            br.tasks.decide("menu_unsubscribed", why=br.channels.card_ui().menu_off_line(), rc=rc, detail=unsub[-1][:300])
            br.log.warning("%s consumer gave up: event not subscribed (%s), no retry until restart; rc=%s", tag, UNSUBSCRIBED, rc)
            return
        fails = fails + 1 if time.time() - t0 < 60 else 0   # 起来不到一分钟就退（没订阅、没权限）：隔得越来越久再试，最多 5 分钟，日志不被刷屏
        br.log.warning("%s consumer exited rc=%s", tag, rc)
        stopping.wait(min(30 * 2 ** max(fails - 1, 0), 300))


def card_loop(stopping):
    """收卡片按钮回调。起来了才发卡片；退出就隔一会儿重连，期间请求发文字。"""
    br.event_loop(stopping, "card.action.trigger", br.card_handle, br.CARD_READY, "card")


def menu_loop(stopping):
    """收机器人自定义菜单的点击（application.bot.menu_v6）。有自己的就绪标记：没起来只影响菜单，不影响卡片按钮和斜杠命令。
    没在开发者后台订阅这个事件：不再重连，/status 提示；文字命令照用。"""
    br.event_loop(stopping, "application.bot.menu_v6", br.menu_handle, br.MENU_READY, "menu", br.MENU_OFF)
