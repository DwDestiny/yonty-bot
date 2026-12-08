#!/usr/bin/env python3
"""bridge 的权限请求（#114，4.1）：把各处的请求发给主人（卡片或文字），主人的选择交执行器办；超时自动拒绝并挂起；/allow /always /deny /perms。

Input:  perms.py 的请求；主人的文字命令；飞书卡片按钮回调（card.action.trigger，lark-cli 收）
Output: 执行器表 br.perm_execs()；perm_send、perm_tick（task_loop 每拍调）；perm_command；卡片的发、改、收（event_loop 收一类事件，card_loop 收按钮、menu_loop 收菜单点击，各有就绪标记）；
        统一排按钮 card_btn、btn_rows（所有带按钮的卡片都走它，窄屏换行）；more_card（“更多”菜单卡片）
Pos:    拆出去的 bridge 模块，经 br. 现取 bridge 的全局名字；按 __all__ 绑回 bridge
"""
import json, os, re, secrets, subprocess, time

__all__ = ["perm_execs", "perm_send", "perm_tick", "perm_command", "perm_decide", "perm_hold", "perm_wake", "perm_card", "perm_card_done",
           "cards_on", "card_send", "card_update", "card_loop", "card_handle", "more_card", "agents_view_card", "perm_task_ask", "perm_sched_ask", "card_btn", "btn_rows", "event_loop", "menu_loop"]

# “更多”卡片的按钮：只放不带参数、可撤回的命令（5.0 规格 7 节 S5）；带参数的和不可逆的（/upgrade /stop /task clean 等）不做按钮。
# 白名单写死在代码里，card_handle 只认这里有的命令，不信按钮值。按钮名最长 6 个汉字（BTN_MAX，测试卡住）。
MENU_GROUPS = (("看事情", {"/todo": "待办", "/tasks": "任务", "/schedules": "定时任务", "/status": "状态"}),
               ("看人和项目", {"/members": "成员", "/projects": "项目", "/team": "团队"}),
               ("其他", {"/perms": "权限请求", "/usage": "额度", "/model": "模型", "/agents": "程序版本", "/help": "全部命令"}))
MENU = {k: v for _, g in MENU_GROUPS for k, v in g.items()}
MENU_OTHERS = ("/tasks", "/help")   # 不是主人看到的
BTN_MAX, BTN_PER_ROW, FLEX = 6, 3, "flow"   # 按钮名字数上限；一排最多几个；窄屏的排法（飞书卡片 2.0 column_set 的 flex_mode，见 docs/feishu-menu.md）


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
        who = br.owner_as(br.owner_dm_task(t))   # 任务的原会话是主人私聊：对主人说“你”；群、同事那儿说主人的名字
        br.task_say(t, f"{n}（{t['title']}）" + (f"等了 {br.tasks.present.fmt_duration(x['ttl'], br.tasks.LANG)}，没人批，先挂起，{who}之后还能补批。" if st == "expired" else f"{who}没批。"), f"ap{t['id']}{st}")
        return f"{n} 不做了。" if st == "rejected" else f"{n} 挂起了。"
    br.tasks.update(t["id"], status="approved", approved_at=time.time())
    br.task_say(t, f"{br.owner_as(br.owner_dm_task(t))}批了 {n}（{t['title']}），开工后在这儿报进度。", f"ap{t['id']}")
    return f"{n} 排上了。"


def _ex_sched(tk, x, yes, why):
    ref = x["exec"]["ref"]
    if yes and ((sc := br.sch.by_ref(ref)) or {}).get("status") == "stopped":
        return tk.tr("schedule.stopped.no_need", ref=ref)
    if not yes and why == "超时自动拒绝": return f"{ref} 留在“等批”，不跑。"   # 挂起：还能补批
    return br.sch.command(tk, "approve" if yes else "stop", ref, True, _perm_exec=True)[1]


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


def perm_execs():
    return {"act": _ex_act, "grant": _ex_grant, "member": _ex_member, "task": _ex_task, "sched": _ex_sched, "schedupd": _ex_schedupd, "reg": _ex_reg, "hook": _ex_hook}


# ---------- 发给主人 ----------
def cards_on():
    """开了卡片（feishu.cards，默认开）、飞书通着、回调的消费进程起来了。"""
    return bool(br.FEISHU_ON and br.CHANNELS.get("feishu", {}).get("cards", True) and br.CARD_READY["at"])


def card_btn(text, value, kind="default"):
    """一个回调按钮。名字最长 6 个汉字（BTN_MAX）：窄屏上再长也会被截。"""
    return {"tag": "button", "text": {"tag": "plain_text", "content": text}, "type": kind,
            "behaviors": [{"type": "callback", "value": value}]}


def btn_rows(btns, per=None):
    """把按钮排成行：返回 column_set 的列表，放进卡片 body.elements。所有带按钮的卡片都走它，不各自拼 column_set。
    flex_mode 取 FLEX（flow）：窄屏（手机）一行放不下时整列换到下一行，按钮名不被压成省略号；默认的 none 是按比例压窄，字就被截了。
    每列 width 写 auto（飞书文档：width 只在 flex_mode 为 none 时生效，别的模式下被忽略，写着无害）。一排最多 BTN_PER_ROW 个。"""
    per = per or BTN_PER_ROW
    return [{"tag": "column_set", "flex_mode": FLEX, "horizontal_spacing": "small",
             "columns": [{"tag": "column", "width": "auto", "elements": [b]} for b in btns[i:i + per]]} for i in range(0, len(btns), per)]


def perm_card(x, state=""):
    """权限请求的卡片。state：空是等你定；不然是定了以后的结果一行（按钮去掉；超时的留着按钮能补批）。"""
    tmpl = {"": "orange", "expired": "grey", "allowed": "green", "denied": "red"}.get(x["status"] if state else "", "blue")
    body = [{"tag": "markdown", "content": "\n".join(x["lines"]) or " "}]   # 不截：长的 perm_send 改发文字
    if state: body.append({"tag": "markdown", "content": f"**{state}**"})
    if not state or x["status"] == "expired":
        v = lambda c: {"perm": x["id"], "c": c, "n": x.get("nonce", "")}
        btns = [br.card_btn("允许一次", v("once"), "primary")] + ([br.card_btn("总是允许", v("always"))] if x["can_always"] else []) + [br.card_btn("拒绝", v("deny"), "danger")]
        body.extend(br.btn_rows(btns))
        tip = f"总是允许：{P().subject_label(br.tasks._me(), x['subject'])}以后同类的不再问，/perms 能撤。" if x["can_always"] else ""
        cmd = lambda verb: br.tasks.present.approval_cmd(verb, x["id"])
        tip += f"按钮没反应就回 {cmd('allow')}" + (f"、{cmd('always')}" if x["can_always"] else "") + f" 或 {cmd('deny')}。"   # 卡片回调没到时文字照样能定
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
        try: br.tasks.dl.submit(tk, dict(to["sender"], owner=False, hop=0), "主控", "授权",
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
            else: br.owner_post("feishu" if br.FEISHU_ON else "wecom", f"{x['id']} {line}回 {br.tasks.present.approval_cmd('allow', x['id'])} 补批。", "perm-x-" + x["id"])
        except Exception: br.log.exception("perm %s expire follow-up failed", x["id"])


def perm_decide(pid, choice, by="主人"):
    x0 = P().get(br.tasks._me(), pid)
    msg, x = P().decide(br.tasks._me(), pid, choice, by, br.perm_execs())
    if x:
        if x0 and x0["status"] == "expired" and choice != "deny": br.perm_wake(x)
        br.perm_card_done(x, f"{P().CHOICES[choice]}（{by} {br.tasks.tzfmt('%m-%d %H:%M')}）")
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
    st, res = P().ask(tk, "同事请求", f"{creator.get('name')} 建了一个定时任务 {sc['ref']}", [msg] + br.sch.scope_text(sc, tk).split("\n")[:15],
                      {"type": "sched", "ref": sc["ref"]}, subject=sc.get("member") or "", key=f"同事:{(creator.get('origin') or {}).get('channel')}:{creator.get('name')}",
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
def more_card(owner):
    """“更多”卡片（菜单的 more 键和 /help 都发它）：现有的无参命令做成按钮，分组排；非主人只有 /tasks 和 /help。"""
    els = []
    for name, g in MENU_GROUPS:
        btns = [br.card_btn(v, {"cmd": k}) for k, v in g.items() if owner or k in MENU_OTHERS]
        if btns: els += [{"tag": "markdown", "content": f"**{name}**"}] + br.btn_rows(btns)
    return {"schema": "2.0", "config": {"update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": "常用命令"}, "template": "blue"},
            "body": {"elements": els + [{"tag": "markdown", "content": "也可以直接打字发命令，/help 看全部。", "text_size": "notation"}]}}


def agents_view_card():
    """“Agent 程序”卡片（规格第 10 节）：每家一行版本；有新版、能更新的那家下面带一个“更新”按钮。没有哪家能更新就返回 None（文字够了）。"""
    rows = br.agents_card()
    if not any(r["button"] for r in rows): return None
    els = []
    for r in rows:
        els.append({"tag": "markdown", "content": r["text"]})
        if r["button"]: els += br.btn_rows([br.card_btn(r["button"], {"agent_update": r["name"]}, "primary")])
    return {"schema": "2.0", "config": {"update_multi": True},
            "header": {"title": {"tag": "plain_text", "content": "Agent 程序有新版"}, "template": "blue"},
            "body": {"elements": els + [{"tag": "markdown", "content": "点“更新”就装，装完自动自检；也可以发 /agents update 名字。", "text_size": "notation"}]}}


def _p2p(chat):
    """这个聊天是不是私聊（按钮在群里被点，不能当成主人私聊里的操作）。"""
    try: info = json.loads(br.lark(["im", "chats", "get", "--as", "bot", "--params", json.dumps({"chat_id": chat})]).stdout or "{}").get("data") or {}
    except Exception: info = {}
    return info.get("chat_mode") == "p2p"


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
    if v.get("talk") or v.get("back"):   # 5.0：成员卡片的“对话”、确认卡片的“回到主控”：只认主人在私聊里点的；按钮值只带成员名，权限不看按钮值
        if who != br.OWNER_OPEN_ID or not chat or not _p2p(chat): br.log.warning("talk click ignored by %s", who[-6:]); return
        return br.talk_click(v, chat, ev)
    if v.get("agent_update"):   # “Agent 程序”卡片的“更新”：只认主人在私聊里点的；装哪家只按名字在配置里找，不信按钮里别的值
        if who != br.OWNER_OPEN_ID or not chat or not _p2p(chat): br.log.warning("agent update click ignored by %s", who[-6:]); return
        _, msg = br.agents_update(str(v["agent_update"]))
        br.owner_post("feishu", msg, "agents-c-" + str(ev.get("event_id") or secrets.token_hex(6))[-12:])
        return
    cmd = v.get("cmd")
    if cmd in MENU and chat:   # 固定的几条命令；身份、聊天类型取事件里的，不信按钮值
        if not _p2p(chat): return   # 菜单卡片只发在私聊里；群里照旧 @我 打字
        br.dispatch({"channel": ev.get("channel") or "feishu", "chat_id": chat, "chat_type": "p2p", "message_id": "card-" + (ev.get("event_id") or secrets.token_hex(6)),
                     "reply_chat": chat,   # 合成的消息 ID 不是真的，回话按聊天 ID 发（reply 认这个字段）
                     "message_type": "text", "content": cmd, "create_time": str(int(time.time() * 1000)), "sender_id": who, "sender_type": "user"})


def event_loop(stopping, key, handler, ready, tag):
    """收飞书的一类事件（lark-cli 一个事件键一个 event consume 进程）。ready 是这个进程自己的就绪标记 {"at": 时间}：起来了才写，退出清零；
    两类事件各一份，一个退出不影响另一个。退出就隔一会儿重连。handler(事件 dict) 出错只记日志。"""
    fails = 0
    while not stopping.is_set():
        t0 = time.time()
        p = subprocess.Popen(["lark-cli", "event", "consume", key, "--as", "bot"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        def err(p=p):
            for l in p.stderr:
                br.log.info("[lark-%s] %s", tag, l.rstrip())
                if "ready" in l.lower(): ready["at"] = time.time()
        th = br.threading.Thread(target=err, daemon=True); th.start()
        for line in p.stdout:
            ready["at"] = ready["at"] or time.time()
            try: handler(json.loads(line))
            except Exception: br.log.exception("bad %s event: %s", tag, line[:300])
        rc = p.wait()
        th.join(5)   # 读完 stderr 再清零：晚到的“ready”不能把已退出的进程又标成就绪
        ready["at"] = 0
        fails = fails + 1 if time.time() - t0 < 60 else 0   # 起来不到一分钟就退（没订阅、没权限）：隔得越来越久再试，最多 5 分钟，日志不被刷屏
        br.log.warning("%s consumer exited rc=%s", tag, rc)
        stopping.wait(min(30 * 2 ** max(fails - 1, 0), 300))


def card_loop(stopping):
    """收卡片按钮回调。起来了才发卡片；退出就隔一会儿重连，期间请求发文字。"""
    br.event_loop(stopping, "card.action.trigger", br.card_handle, br.CARD_READY, "card")


def menu_loop(stopping):
    """收机器人自定义菜单的点击（application.bot.menu_v6）。有自己的就绪标记：没起来只影响菜单，不影响卡片按钮和斜杠命令。"""
    br.event_loop(stopping, "application.bot.menu_v6", br.menu_handle, br.MENU_READY, "menu")
