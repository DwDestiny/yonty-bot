#!/usr/bin/env python3
"""bridge 的权限请求（#114，4.1）：把各处的请求发给主人（卡片或文字），主人的选择交执行器办；超时自动拒绝并挂起；/allow /always /deny /perms。

Input:  perms.py 的请求；主人的文字命令；飞书卡片按钮回调（card.action.trigger，lark-cli 收）
Output: 执行器表 br.perm_execs()；perm_send、perm_tick（task_loop 每拍调）；perm_command；卡片的发、改、收（card_loop）
Pos:    拆出去的 bridge 模块，经 br. 现取 bridge 的全局名字；按 __all__ 绑回 bridge
"""
import json, os, re, secrets, subprocess, time

__all__ = ["perm_execs", "perm_send", "perm_tick", "perm_command", "perm_decide", "perm_hold", "perm_wake", "perm_card", "perm_card_done",
           "cards_on", "card_send", "card_update", "card_loop", "card_handle", "help_card", "perm_task_ask", "perm_sched_ask"]

MENU = {"/status": "要我处理的", "/perms": "权限请求", "/tasks": "任务", "/schedules": "定时任务", "/usage": "额度", "/model": "模型", "/team": "团队", "/help": "全部命令"}


def P(): return br.tasks._mod("perms")


# ---------- 执行器：权限请求定了以后真正去办的事 ----------
def _ex_act(tk, x, yes, why):
    return br.acts.approve(tk, x["exec"]["ref"], yes, "" if why.startswith("主人") else why)


def _ex_grant(tk, x, yes, why):
    return br.grant_decide(x["exec"]["ref"], yes, late=x.get("was") == "expired", why=why)


def _ex_member(tk, x, yes, why):
    return br.tasks.members.approve(tk, x["exec"]["ref"], yes, late=x.get("was") == "expired", why=why)


def _ex_task(tk, x, yes, why):
    t = br.tasks.load(int(x["exec"]["ref"]))
    if not t: return "任务不在了。"
    n = br.tasks.ref(t)
    if t["status"] not in ("pending", "expired"): return f"{n} 现在是“{br.tasks.LABEL.get(t['status'])}”，不用再定。"
    if not yes:
        st = "expired" if why == "超时自动拒绝" else "rejected"
        if t["status"] != st and t["status"] == "pending": br.tasks.update(t["id"], status=st)
        br.task_say(t, f"{n}（{t['title']}）" + (f"等了 {round(x['ttl'] / 3600)} 小时没人批，先挂起，{br.OWNER_NAME}之后还能补批。" if st == "expired" else f"{br.OWNER_NAME}没批。"), f"ap{t['id']}{st}")
        return f"{n} 不做了。" if st == "rejected" else f"{n} 挂起了。"
    br.tasks.update(t["id"], status="approved", approved_at=time.time())
    br.task_say(t, f"{br.OWNER_NAME}批了 {n}（{t['title']}），开工后在这儿报进度。", f"ap{t['id']}")
    return f"{n} 排上了。"


def _ex_sched(tk, x, yes, why):
    ref = x["exec"]["ref"]
    if not yes and why == "超时自动拒绝": return f"{ref} 留在“等批”，不跑。"   # 挂起：还能补批
    return br.sch.command(tk, "approve" if yes else "stop", ref, True)[1]


def _ex_reg(tk, x, yes, why):
    name = x["exec"]["ref"]
    if not yes: return f"动作 {name} 没登记。"
    br.acts.write_spec(tk, name, x["exec"]["spec"])
    tk.decide("登记动作", action=name, perm=x["id"])
    return f"动作 {name} 登记好了。"


def _ex_hook(tk, x, yes, why):
    if not yes:
        br.hook_staged(x["exec"]["ref"], drop=True)
        return "没接这个外部来源。"
    return br.hook_apply(x["exec"]["ref"], x["exec"]["spec"], x["id"])


def perm_execs():
    return {"act": _ex_act, "grant": _ex_grant, "member": _ex_member, "task": _ex_task, "sched": _ex_sched, "reg": _ex_reg, "hook": _ex_hook}


# ---------- 发给主人 ----------
def cards_on():
    """开了卡片（feishu.cards，默认开）、飞书通着、回调的消费进程起来了。"""
    return bool(br.FEISHU_ON and br.CHANNELS.get("feishu", {}).get("cards", True) and br.CARD_READY["at"])


def _btn(text, value, kind="default"):
    return {"tag": "button", "text": {"tag": "plain_text", "content": text}, "type": kind,
            "behaviors": [{"type": "callback", "value": value}]}


def perm_card(x, state=""):
    """权限请求的卡片。state：空是等你定；不然是定了以后的结果一行（按钮去掉；超时的留着按钮能补批）。"""
    tmpl = {"": "orange", "expired": "grey", "allowed": "green", "denied": "red"}.get(x["status"] if state else "", "blue")
    body = [{"tag": "markdown", "content": "\n".join(x["lines"]) or " "}]   # 不截：长的 perm_send 改发文字
    if state: body.append({"tag": "markdown", "content": f"**{state}**"})
    if not state or x["status"] == "expired":
        v = lambda c: {"perm": x["id"], "c": c, "n": x.get("nonce", "")}
        btns = [_btn("允许一次", v("once"), "primary")] + ([_btn("总是允许", v("always"))] if x["can_always"] else []) + [_btn("拒绝", v("deny"), "danger")]
        body.append({"tag": "column_set", "columns": [{"tag": "column", "width": "auto", "elements": [b]} for b in btns]})
        tip = f"总是允许：{P().subject_label(x['subject'])}以后同类的不再问，/perms 能撤。" if x["can_always"] else ""
        tip += f"按钮没反应就回 /allow {x['id']}" + (f"、/always {x['id']}" if x["can_always"] else "") + f" 或 /deny {x['id']}。"   # 卡片回调没到时文字照样能定
        body.append({"tag": "markdown", "content": tip, "text_size": "notation"})
    return {"schema": "2.0", "config": {"update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": f"权限请求 {x['id']} · {x['kind']}"}, "subtitle": {"tag": "plain_text", "content": x["title"][:60]},
                       "template": tmpl},
            "body": {"elements": body}}


def card_send(card, open_id=None, chat_id=None):
    """发一张卡片，返回消息 ID；没发出去返回空。"""
    to = ["--chat-id", chat_id] if chat_id else ["--user-id", open_id or br.OWNER_OPEN_ID]
    r = br.lark(["im", "+messages-send", "--as", "bot", *to, "--msg-type", "interactive", "--content", json.dumps(card, ensure_ascii=False)])
    try: return json.loads(r.stdout)["data"]["message_id"]
    except Exception:
        br.log.warning("card not sent: %s", (getattr(r, "stdout", "") + getattr(r, "stderr", ""))[-300:]); return ""


def card_update(mid, card):
    r = br.lark(["api", "PATCH", f"/open-apis/im/v1/messages/{mid}", "--as", "bot", "--data", json.dumps({"content": json.dumps(card, ensure_ascii=False)}, ensure_ascii=False)])
    ok = getattr(r, "returncode", 1) == 0
    if not ok: br.log.warning("card not updated: %s", (getattr(r, "stdout", "") + getattr(r, "stderr", ""))[-300:])
    return ok


def perm_send(x):
    """把一条请求发给主人：开了卡片发卡片，发不出去、没开的发文字。返回发没发出去。"""
    tk = br.tasks._me()
    ch = x.get("channel") or ("feishu" if br.FEISHU_ON else "wecom")   # 发到请求来的那个渠道上主人的私聊
    if br.cards_on() and ch == "feishu" and len("\n".join(x["lines"])) <= 6000:   # 卡片放不下的发文字，主人要看得到全部
        nonce = secrets.token_hex(6)
        with P()._lock(tk):
            d = P().load(tk)
            for y in d["reqs"]:
                if y["id"] == x["id"]: y["nonce"] = nonce
            P().save(tk, d)
        mid = br.card_send(br.perm_card(dict(x, nonce=nonce)))
        if mid: P().mark_notified(tk, x["id"], mid, "card"); return True
    ch, res = br.owner_post(ch, P().text_of(tk, x), "perm-" + x["id"])
    if ch and res is not False: P().mark_notified(tk, x["id"], res if isinstance(res, str) else None, "text"); return True
    return False


def perm_card_done(x, line):
    if x and x.get("how") == "card" and x.get("mid"):
        try: br.card_update(x["mid"], br.perm_card(x, line))
        except Exception: br.log.exception("card update failed")


# ---------- 挂起和叫醒 ----------
def perm_hold(x):
    """超时自动拒绝以后挂起请求方：等着的任务挂起（不开工、不回复）；在跑的任务和会话留一句话。"""
    tk, to, why = br.tasks._me(), x.get("to") or {}, f"等{br.OWNER_NAME}定权限请求 {x['id']}（{x['kind']}：{x['title'][:60]}），超时已自动拒绝"
    told = x["exec"]["type"] in ("grant", "act")   # 这两类的执行器自己已经告诉申请方了
    if to.get("task"):
        t = br.tasks.load(int(to["task"]))
        if not t: return
        if t["status"] in ("waiting", "approved"): br.tasks.set_hold(t["id"], why, "服务")
        elif t["status"] == "running" and not told: br.tasks.inbox_add(t["id"], "服务", False, why + "。这件事先挂起，别换路去做，做别的部分。", kind="留言")
    elif to.get("sender") and not told:
        try: br.tasks.dl.submit(tk, dict(to["sender"], owner=False, hop=0), f"项目经理 {to['pm']}" if to.get("pm") else "主控", "授权",
                                why + "。这件事先挂起，别换路去做。", None, False, {"via": "perm"}, trusted=True)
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
            line = f"超时没人定，自动拒绝并挂起（{x.get('result') or ''}）。还能补批。"
            if x.get("how") == "card": br.perm_card_done(x, line)
            else: br.owner_post("feishu" if br.FEISHU_ON else "wecom", f"{x['id']} {line}回 /allow {x['id']} 补批。", "perm-x-" + x["id"])
        except Exception: br.log.exception("perm %s expire follow-up failed", x["id"])


def perm_decide(pid, choice, by="主人"):
    x0 = P().get(br.tasks._me(), pid)
    msg, x = P().decide(br.tasks._me(), pid, choice, by, br.perm_execs())
    if x:
        if x0 and x0["status"] == "expired" and choice != "deny": br.perm_wake(x)
        br.perm_card_done(x, f"{P().CHOICES[choice]}（{by} {br.tasks.bjtime('%m-%d %H:%M')}）")
    return msg


# ---------- 发起请求的几处 ----------
def perm_task_ask(t, name, snap):
    """同事派的活：发权限请求。成员有“总是允许这个同事”的直接开工。返回 (状态, pN 或说明)。"""
    tk = br.tasks._me()
    rq = t.get("requester") or {}
    st, res = P().ask(tk, "同事请求", f"{name} 想派个长任务 {br.tasks.ref(t)}", snap.split("\n")[:20], {"type": "task", "ref": t["id"]},
                      subject=t.get("member") or "", key=f"同事:{rq.get('channel')}:{rq.get('id')}", to={"task": t["id"]}, by=name, channel=rq.get("channel"))
    if st == "auto":
        br.tasks.update(t["id"], status="approved", approved_at=time.time()); return "auto", ""
    br.tasks.update(t["id"], _touch=False, perm=res)
    x = P().get(tk, res)
    if x: br.perm_send(x)
    return "pending", res


def perm_sched_ask(sc, creator, msg):
    tk = br.tasks._me()
    st, res = P().ask(tk, "同事请求", f"{creator.get('name')} 建了一个定时任务 {sc['ref']}", [msg] + br.sch.scope_text(sc).split("\n")[:15],
                      {"type": "sched", "ref": sc["ref"]}, subject=sc.get("member") or "", key=f"同事:{(creator.get('origin') or {}).get('channel')}:{creator.get('name')}",
                      by=creator.get("name") or "")
    if st == "auto": return br.sch.command(tk, "approve", sc["ref"], True)[1]
    x = P().get(tk, res)
    if x: br.perm_send(x)
    return res


# ---------- 主人的命令 ----------
LEGACY = (("grant", r"g\d+"), ("member", r"m\d+"), ("act", r"\S+\.a\d+"))


def perm_command(ev, text, owner):
    """/allow /always /deny pN；/approve /reject 收 pN 和老编号；/perms。不是这些返回 None。"""
    m = re.match(r"^/(allow|always|deny|approve|reject)\s+(\S+)\s*$", text)
    if m:
        verb, ref = m.groups()
        choice = {"allow": "once", "approve": "once", "always": "always", "deny": "deny", "reject": "deny"}[verb]
        tk = br.tasks._me()
        pid = ref if re.fullmatch(r"p\d+", ref) else None
        for typ, pat in LEGACY:
            if not pid and re.fullmatch(pat, ref):
                x = P().find(tk, typ, ref)
                if not x: return None if verb in ("approve", "reject") else f"没有 {ref} 对应的权限请求。"   # 老的待批单：交给原来的命令
                pid = x["id"]
        if not pid:
            if verb in ("approve", "reject"): return None   # /approve 短名#N：任务审批另有处理
            return f"写法：/{verb} pN（权限请求的编号）。"
        if not owner: return "权限请求只有主人能定。"
        return br.perm_decide(pid, choice, br.OWNER_NAME)
    m = re.match(r"^/perms(?:\s+revoke\s+(\S+)\s+(\d+))?\s*$", text)
    if m:
        if not owner: return "只有主人能看、能撤。"
        tk = br.tasks._me()
        if m.group(1): return P().revoke(tk, m.group(1), int(m.group(2)), br.OWNER_NAME)
        if br.cards_on() and ev.get("chat_type") == "p2p":
            for x in [y for y in P().load(tk)["reqs"] if y["status"] in ("pending", "expired")][:10]:
                if not x.get("mid") or x.get("how") != "card": br.perm_send(x)
        return P().list_text(tk)
    return None


# ---------- 卡片回调 ----------
def help_card(owner):
    btns = [_btn(v, {"cmd": k}) for k, v in MENU.items() if owner or k in ("/tasks", "/help")]
    rows = [btns[i:i + 4] for i in range(0, len(btns), 4)]
    return {"schema": "2.0", "config": {"update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": "常用命令"}, "template": "blue"},
            "body": {"elements": [{"tag": "column_set", "columns": [{"tag": "column", "width": "auto", "elements": [b]} for b in r]} for r in rows]
                     + [{"tag": "markdown", "content": "也可以直接打字发命令，/help 看全部。", "text_size": "notation"}]}}


def card_handle(ev):
    """一次按钮点击。权限按钮只认主人本人按的、随机码对得上的；菜单按钮按点的人的身份、在卡片所在的聊天里当作他发了那条命令。"""
    try: v = json.loads(ev.get("action_value") or "{}")
    except ValueError: return
    who, chat = ev.get("operator_id") or "", ev.get("chat_id") or ""
    if not isinstance(v, dict) or not who: return
    if v.get("perm"):
        tk = br.tasks._me()
        x = P().get(tk, str(v["perm"]))
        if who != br.OWNER_OPEN_ID or not x or not x.get("nonce") or v.get("n") != x["nonce"] or v.get("c") not in P().CHOICES:
            br.log.warning("card click ignored: %s by %s", v.get("perm"), who[-6:]); return
        msg = br.perm_decide(x["id"], v["c"], br.OWNER_NAME)
        br.owner_post("feishu", msg, "perm-c-" + x["id"] + v["c"] + "-" + str(ev.get("event_id") or secrets.token_hex(6))[-12:])   # 每次点击一个编号：没办成的再点要再说一次
        return
    cmd = v.get("cmd")
    if cmd in MENU and chat:   # 固定的几条命令；身份、聊天类型取事件里的，不信按钮值
        try: info = json.loads(br.lark(["im", "chats", "get", "--as", "bot", "--params", json.dumps({"chat_id": chat})]).stdout or "{}").get("data") or {}
        except Exception: info = {}
        if info.get("chat_mode") != "p2p": return   # 菜单卡片只发在私聊里；群里照旧 @我 打字
        br.dispatch({"channel": "feishu", "chat_id": chat, "chat_type": "p2p", "message_id": "card-" + (ev.get("event_id") or secrets.token_hex(6)),
                     "message_type": "text", "content": cmd, "create_time": str(int(time.time() * 1000)), "sender_id": who, "sender_type": "user"})


def card_loop(stopping):
    """收卡片按钮回调。起来了才发卡片；退出就隔一会儿重连，期间请求发文字。"""
    while not stopping.is_set():
        p = subprocess.Popen(["lark-cli", "event", "consume", "card.action.trigger", "--as", "bot"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        def err(p=p):
            for l in p.stderr:
                br.log.info("[lark-card] %s", l.rstrip())
                if "ready" in l.lower(): br.CARD_READY["at"] = time.time()
        br.threading.Thread(target=err, daemon=True).start()
        for line in p.stdout:
            br.CARD_READY["at"] = br.CARD_READY["at"] or time.time()
            try: br.card_handle(json.loads(line))
            except Exception: br.log.exception("bad card event: %s", line[:300])
        br.CARD_READY["at"] = 0
        br.log.warning("card consumer exited rc=%s", p.wait())
        stopping.wait(30)
