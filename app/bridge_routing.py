"""路由：消息给主控还是项目经理、外部事件入口、项目经理的轮、交接、投递轮、跟进。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
"""
import hashlib, json, os, re, time, uuid

br: object   # bridge.py 加载本模块前放进来
sch, tasks, team, upg, wh = br.sch, br.tasks, br.team, br.upg, br.wh   # bridge 里一次绑好、不再换的模块

__all__ = ["deps_missing", "hook_handle", "watch_fire", "watch_command", "post_note", "quoted_rec", "projects", "talk_load", "talk_get", "talk_until", "talk_set", "talk_clear", "member_prefix", "member_text", "member_info", "member_turn", "route", "can_answer", "close_requests", "own_private", "answer", "pm_body", "pm_intro", "pm_head", "pm_notes", "pm_marks", "parked_answer", "base_key", "handover", "schedule_directive", "delivery_turn", "_delivery_turn", "pending_marks", "follow_ok", "chain_src", "follow_src", "take_handoffs", "follow_marks", "follow_cmds", "stray_handover", "unrunnable", "adhoc_first", "talk_only", "reply_target", "turn_directives", "hook_command", "hook_apply", "hook_reload", "hook_staged"]


def deps_missing():
    """这台机器上缺的系统依赖（#67，清单 deps.json）：启动时报一次，/status 里一直列着。"""
    try:
        with open(os.path.join(br.ROOT, "deps.json"), encoding="utf-8") as f: man = json.load(f)
    except (OSError, ValueError): return []
    return upg.missing_deps(man, br.CFG)


def hook_handle(name, method, headers, body, query):
    """外部推送（#90）：验签、去重、限流，交给盯着这个来源的工作。返回 (状态码, 正文)。正文不回外部内容、不回原因细节。"""
    src = br.WH["sources"].get(name)
    if not src: return 404, "not found"
    per = int(src.get("rate_per_min") or br.WH["rate_per_min"])
    r, x = wh.verify(src, method, headers, body, query, window=int(br.WH["window_s"]))
    if r == "bad":   # 没过验签的不占正常事件的名额；拒收记录也限流，免得被灌满决策日志
        if br.WH_GATE.rate_ok(name + ":bad", per): tasks.decide("外部事件拒收", why=f"{name}：{x}")
        return 401, "rejected"
    if not br.WH_GATE.rate_ok(name, per): return 429, "slow down"
    if r == "crc": return 200, x
    if not br.WH_GATE.first(f"{name}:{x['delivery']}"): return 200, "duplicate"
    text = body.decode("utf-8", errors="replace")
    hs = wh.hits(br.ROOT, name, text)
    if not hs: tasks.decide("外部事件没人盯", why=f"{name} 投递 {x['delivery']}"); return 200, "ok"
    for w in hs:
        try: br.watch_fire(w, name, x, body)
        except Exception: br.log.exception("watch %s fire failed", w.get("ref"))
    return 200, "ok"


def watch_fire(w, name, info, body):
    """盯着的工作来了：交给接这件工作的任务，权限照它原来的（按留言进收件箱，不带主人身份，事件不加权限）。
    挂在成员身上的（4.0）：按成员的身份跑一次，会话接着它的线或新开；事件内容只是材料。"""
    if w.get("member"):
        mm = tasks.members; m = mm.get(tasks._me(), w["member"])
        if not m or m.get("status") != "active":
            wh.set_status(br.ROOT, w["ref"], "stopped")
            br.owner_dm("feishu", f"盯着的工作 {w['ref']}（{name}）来了事件，但成员 {w['member']} 已经不在岗，先停了这条。"); return
        idem = f"wh:{info['delivery']}:{w['id']}"
        if any(x.get("idem") == idem for x in tasks.all_tasks()): return
        body_t = (f"每次来了要做的：{w['note']}\n" if w.get("note") else "") + wh.event_text(name, info, body)
        if m.get("template") == "协调": mm.fire_coord(tasks._me(), m, body_t, w["ref"])
        else:
            o = w.get("origin") or {"channel": "feishu" if br.FEISHU_ON else "wecom", "chat_id": "", "chat_type": "p2p", "message_id": "", "key": ""}
            t = mm.fire(tasks._me(), m, f"{w['ref']} {name} 事件", body_t, o, session=w.get("session") or "", extra={"idem": idem})
            tasks.decide("外部事件交给成员", task=tasks.ref(t), member=m["name"], why=f"{w['ref']}：{name} 投递 {info['delivery']}")
        wh.fired(br.ROOT, w["id"]); return
    t = tasks.load(w["task"])
    if not t or t["status"] in ("cancelled", "rejected", "expired"):
        wh.set_status(br.ROOT, w["ref"], "stopped")
        br.owner_dm("feishu", f"盯着的工作 {w['ref']}（{name}）来了事件，但接它的任务{'没了' if not t else '已经' + tasks.LABEL.get(t['status'], t['status'])}，先停了这条。要接着盯，换个任务重挂。")
        return
    idem = f"wh:{info['delivery']}:{w['id']}"
    if tasks.inbox_seen(t["id"], idem): return
    tasks.inbox_add(t["id"], f"外部事件 {name}（{w['ref']}）", False, (f"盯着的工作：{w['note']}\n" if w.get("note") else "") + wh.event_text(name, info, body), kind="留言", idem=idem)
    if t["status"] in ("done", "failed", "lost", "waiting"): tasks.update(t["id"], status="approved")
    wh.fired(br.ROOT, w["id"])
    tasks.decide("外部事件交给任务", task=tasks.ref(t), why=f"{w['ref']}：{name} 投递 {info['delivery']}")


def watch_command(do, task="", source="", match="", note=""):
    """盯着的工作：add（挂到一个任务上）、stop、list。只在主人私聊里办。返回 (成没成, 说明)。"""
    if do == "list":
        xs = wh.watches(br.ROOT)
        if not xs: return True, "没有盯着的工作。"
        return True, "\n".join(f"{x['ref']}｜{x['source']}" + (f"｜含“{x['match']}”" if x.get("match") else "") + f"｜交给 {tasks.ref(tasks.load(x['task']) or {'id': x['task']})}｜{'在盯' if x['status'] == 'active' else '停了'}｜来过 {x.get('fired', 0)} 次"
                                for x in xs)
    if do == "stop":
        w = wh.set_status(br.ROOT, task, "stopped")
        return (True, f"{w['ref']} 停了。") if w else (False, f"没有 {task}（--task 写 短名#W编号）")
    if source not in br.WH["sources"]: return False, f"没有来源 {source}：现在有 {'、'.join(br.WH['sources']) or '（还没有，用 tasks.py hook --do add 提）'}"
    t, cands = tasks.resolve(task)
    if not t: return False, br.ambiguous(task, cands) if len(cands) > 1 else f"没有 {task} 这个任务"
    if t["status"] in ("cancelled", "rejected", "expired"): return False, f"{tasks.ref(t)} 已经{tasks.LABEL.get(t['status'])}"
    w = wh.add(br.ROOT, t.get("project") or "w", source, t["id"], match, note, br.OWNER_NAME)
    return True, f"{w['ref']} 挂上了：{source} 来了事件" + (f"（含“{match}”）" if match else "") + f"就交给 {tasks.ref(t)}，照它原来的权限办。" + ("" if br.WH.get("listen") else "注意：webhook.listen 还没配，服务没在收。")


def post_note(mid, rid):
    """记下发出去的消息 ID 对应哪条投递：引用回复靠它认。留最近 500 条，还在等回复的不裁。"""
    br.posted[mid] = rid
    if len(br.posted) > 500:
        live = {r["id"] for r in tasks.dl.load(tasks._me()) if r["status"] in ("new", "open")}
        last = set(list(br.posted)[-500:])
        for k in [k for k, v in br.posted.items() if k not in last and v not in live]: del br.posted[k]
    br.save(br.POSTED_FILE, br.posted)


def quoted_rec(ev):
    """这条消息引用的是哪条投递。飞书按消息 ID 认；企微的引用里没有消息 ID，只在主人和机器人的私聊里、
    引用的那条以 [谁 · 类别 · qN] 开头，而且那条还在等回复，才认。"""
    tk, rid = tasks._me(), br.posted.get(ev.get("parent_id") or "")
    if rid: return tasks.dl.find(tk, rid)
    if ev.get("channel") != "wecom" or ev.get("chat_type") != "p2p" or not br.is_owner(ev): return None
    mh = re.match(r"^【([^\s·】]+)", (ev.get("quoted") or {}).get("content") or "")   # 5.0：成员直达的消息，头是 【名字 · 头衔】
    if mh:
        hit = [r for r in tasks.dl.load(tk) if r.get("direct") and r["from"].get("member") == mh.group(1) and r["status"] in ("sent", "open")]
        return max(hit, key=lambda r: r["id"], default=None)
    m = br.HEAD_RE.match((ev.get("quoted") or {}).get("content") or "")
    rec = tasks.dl.by_qid(tk, f"{m.group(1)}.q{m.group(2)}") if m else None
    return rec if rec and rec["status"] == "open" else None


def projects():
    return ({t.get("project") for t in tasks.all_tasks()} | {x["project"] for x in sch.all_()} | set(tasks.members.all_projects(tasks._me()))) - {None, ""}


# ---------- 5.0 直达：主人的话原样交给成员，不经主控 ----------
def talk_load():
    d = br.load(br.TALK_FILE, {})
    return d if isinstance(d, dict) else {}


def talk_get(key):
    """这个聊天正在跟哪个成员“对话中”（/talk 或卡片按钮设的）：返回成员名，没有或过期返回 None。只对主人私聊生效，调用方先判断。"""
    e = br.talk_load().get(key)
    if not e: return None
    if time.time() - e.get("ts", 0) > br.TALK_MIN * 60 or not (m := tasks.members.get(tasks._me(), e.get("member"))) or m.get("status") != "active":
        br.talk_clear(key); return None
    return e["member"]


def talk_until(key):
    """对话中到什么时候过期（时间戳），没有返回 None。给 S5 的卡片写“几点过期”用。"""
    e = br.talk_load().get(key)
    return e["ts"] + br.TALK_MIN * 60 if e and br.talk_get(key) else None


def talk_set(key, name, now=None):
    """设成“对话中”，30 分钟（routing.talk_min）没说话过期；每说一句重新算。返回错误文字，成了返回空串。"""
    m = tasks.members.get(tasks._me(), name)
    if not m or m.get("status") != "active": return f"没有在岗的成员 {name}"
    if g := tasks.members.lead_gate(tasks._me(), m.get("repo") or "", m.get("project") or ""): return g
    d = br.talk_load(); d[key] = {"member": name, "ts": now or time.time()}
    br.save(br.TALK_FILE, d); return ""


def talk_clear(key):
    d = br.talk_load()
    if key in d: d.pop(key); br.save(br.TALK_FILE, d)


def member_prefix(ev):
    """消息开头点了成员（“成员名：”或“@成员名”）：返回 (成员名, 去掉路由前缀的原话, 去掉的前缀)；没点返回 None。
    用原始内容匹配，不经 plain()：开头的 @ 词不是都能吞，正文其余部分一个字不动。机器人自己的 @ 占位不是主人的话，一起去掉。"""
    raw, tk = (ev.get("content") or "").strip(), tasks._me()
    active = lambda n: bool(n) and (m := tasks.members.get(tk, n)) and m.get("status") == "active"
    rest = raw
    while (m := re.match(r"^@(\S+)\s*", rest)):
        nm = m.group(1).rstrip(":：,，")
        if active(nm): return nm, rest[m.end():].strip(), "@" + nm
        rest = rest[m.end():]
    m = re.match(r"^([^\s:：@]{1,20})\s*[:：]\s*(.*)$", rest, re.S)
    if m and active(m.group(1)): return m.group(1), m.group(2).strip(), m.group(0)[:len(m.group(0)) - len(m.group(2))]
    return None


def member_text(ev, name):
    """直达给 name 的原话和去掉的前缀：前缀点的是 name 就去掉前缀，对话中的不去（整句都是原话）。"""
    mp = br.member_prefix(ev) if br.is_owner(ev) else None
    if mp and mp[0] == name: return mp[1], mp[2]
    return re.sub(r"^(@_user_\d+\s*)+", "", (ev.get("content") or "").strip()).strip(), ""


def member_info(ev):
    """这条消息交给 members.deliver 的来源描述。主人身份只在主人私聊里成立；群里（含绑定的群）、同事私聊都不带。"""
    own = br.is_owner(ev)
    return {"message_id": ev.get("message_id"), "channel": ev.get("channel", "feishu"), "chat_id": ev.get("chat_id", ""), "chat_type": ev.get("chat_type", ""),
            "thread_id": ev.get("thread_id"), "root_id": ev.get("root_id"), "key": br.session_key(ev), "sender_id": ev.get("sender_id", ""),
            "sender_name": br.OWNER_NAME if own else br.sender_name(ev.get("sender_id", "")), "owner": own and ev.get("chat_type") == "p2p",
            "files": ev.get("files") or []}


def member_turn(ev, name):
    """消息路由到了成员：服务直接送，回一行“已送到 X”，不进主控队列。没送到（成员退场、项目没负责人）才叫醒主控说明。"""
    text, removed = br.member_text(ev, name)
    if not text and not ev.get("files"):
        return br.reply(ev, f"要对 {name} 说什么？写在名字后面。", br.in_topic(ev))
    if removed: tasks.decide("直达去前缀", member=name, why=f"去掉了“{removed.strip()}”，其余原样")
    try: st, t, msg = tasks.members.deliver(tasks._me(), name, text, br.member_info(ev))
    except Exception as e:
        br.log.exception("member deliver failed"); st, t, msg = "error", None, f"出错了（{type(e).__name__}）"
    if st in ("inbox", "resumed", "fired", "dup"):
        if br.is_owner(ev) and ev.get("chat_type") == "p2p" and br.talk_get(br.session_key(ev)) == name: br.talk_set(br.session_key(ev), name)   # 说一句续一次
        br.cc_note(name, "主人→成员", text)
        return br.reply(ev, msg + "。", br.in_topic(ev))
    tasks.decide("直达没送到", member=name, why=msg)
    br.enqueue(br.session_key(ev), dict(ev, no_route=True, content=f"[服务] 这句原本要直达 {name}，没送到：{msg}。\n{ev.get('content') or ''}"))


def route(ev):
    """一条人发的消息交给谁：引用回复和编号回复直接回给发送方；成员名开头、对话中、绑定的群直达成员（5.0）；其余主控。"""
    if ev.get("no_route"): return None
    text, key = br.plain(ev), br.session_key(ev)
    if text.startswith("/") or br.FOLLOW_RE.match(text): return None
    rec = br.quoted_rec(ev)
    if rec and br.can_answer(ev, rec): return ("answer", rec["id"])   # 别人引用回复审批请求：不算回答，按普通消息交给主控
    m = re.match(r"^(\S+\.q\d+)\s+\S", text)
    rec = tasks.dl.by_qid(tasks._me(), m.group(1)) if m else None
    if rec and rec["status"] == "open" and br.can_answer(ev, rec): return ("answer", rec["id"])
    b = br.bindings.get(ev.get("chat_id", ""))
    if b and ev.get("chat_type") != "p2p":   # 绑定的群：收件人是这个项目的主负责人，不带主人身份（member_info 里群消息不算主人私聊）
        lead = tasks.members.lead_of(tasks._me(), b)
        return ("member", lead["name"]) if lead else None
    if br.is_owner(ev):
        m = re.match(r"^\s*([\w.-]+)\s*[:：]", text)
        if m and m.group(1) == "主控": br.talk_clear(key); return None   # “主控：”跳出对话中，这句给主控
        if mp := br.member_prefix(ev): return ("member", mp[0])
        if ev.get("chat_type") == "p2p" and (n := br.talk_get(key)): return ("member", n)
    if br.following.get(key): return None   # 前面还有 短名#N 没处理完，它可能就是答复：这句不抢着当答复
    acts_ = tasks.dl.open_in_chat(tasks._me(), key, ("动作",))
    if len(acts_) == 1 and br.can_answer(ev, acts_[0]) and len(text) <= br.ROUTING["fast_path"]["max_chars"] and not tasks.dl.open_in_chat(tasks._me(), key, ("授权", "花钱", "方向", "问题")):
        return ("answer", acts_[0]["id"])
    return None


def can_answer(ev, rec):
    """谁能回某条要回复的投递：授权、花钱、方向只认主人本人；别的（动作、问题之类）主人或派这个任务的人。会话发的只认主人。"""
    if br.is_owner(ev): return True
    if rec.get("kind") in tasks.dl.OWNER_CATS: return False
    if rec["from"].get("type") == "member":   # 成员发给非主人的话（同事派的活、绑定的群）：只有当初派活的人能引用回复
        a = rec.get("asker") or {}
        return bool(a.get("id") and a["id"] == ev.get("sender_id") and a.get("channel") == ev.get("channel"))
    t = tasks.load(rec["from"]["task"]) if rec.get("from", {}).get("task") else None
    r = t["requester"] if t else {}
    return bool(r.get("id") and r["id"] == ev.get("sender_id") and r.get("channel") == ev.get("channel"))


def close_requests(ev, t):
    """ev 这个人的话已经写进 t 的收件箱（自己发的 短名#N，或者主控替他转的）：t 没编号的请求里他能答的，标成已回。"""
    try: tasks.dl.close_task(tasks._me(), t["id"], lambda r: br.can_answer(ev, r))
    except Exception: br.log.exception("requests of task #%s not closed", t["id"])


def own_private(ev, key):
    """这条消息是主人在自己的私聊里发的，而且会话键就是这个私聊的会话（或它的项目经理）。p2p:<主人 open_id> 是服务替主人飞书私聊用的键。"""
    if not br.is_owner(ev) or ev.get("chat_type") != "p2p": return False
    return br.base_key(key) in {br.session_key(ev)} | ({"p2p:" + br.OWNER_OPEN_ID} if ev.get("channel") != "wecom" else set())


def answer(ev, rid):
    """人对某条投递的回复：原样进发送方任务的收件箱（不经主控，不花 token）；发送方是会话的，排进那个会话。记下了才标已回。"""
    tk = tasks._me()
    cur = tasks.dl.find(tk, rid)
    if not cur or not br.can_answer(ev, cur): return
    who, text, fr = br.sender_name(ev.get("sender_id", "")), br.plain(ev), cur["from"]
    idem = f"im-{ev['message_id']}" if ev.get("message_id") else None
    if fr.get("type") == "member":   # 5.0：成员发出的消息被引用回复：原话（不加“回复 xxx：”）送回那个成员，成员已退场、任务已结束也能起新一轮
        txt, _ = br.member_text(ev, "")
        try: st, t2, msg = tasks.members.deliver(tk, fr["member"], txt, br.member_info(ev), task=fr.get("tid"))
        except Exception:
            br.log.exception("answer to member %s not delivered", fr.get("member"))
            br.reply(ev, "这句没记下来，你再回一次。", br.in_topic(ev)); return
        if st in ("inbox", "resumed", "fired", "dup"):
            tasks.dl.answered(tk, rid); br.cc_note(fr["member"], "主人→成员", txt); return br.reply(ev, msg + "。", br.in_topic(ev))
        tasks.decide("直达没送到", member=fr["member"], why=msg)
        return br.enqueue(br.session_key(ev), dict(ev, no_route=True, content=f"[服务] 这句是引用 {fr['member']} 的消息回的，没送到：{msg}。\n{ev.get('content') or ''}"))
    if not fr.get("task"):   # 会话发的请求：这次答复新建一条投递（bridge 签名），落盘了才把原请求标成已回；出错照投递的规矩重送
        # 主人身份只给一种：请求是主人自己的私聊会话发的（bridge 写的，签名对得上），又在同一个私聊里答复。别的会话只收答复文字
        me = {"type": "im", "ref": f"答复:{tasks.dl.head(cur)}:{ev.get('message_id')}", "label": who, "key": fr.get("key") or br.session_key(ev),
              "owner": tasks.dl.signed(cur) and br.own_private(ev, fr.get("key")), "hop": 0}
        im = {k: ev[k] for k in ("channel", "chat_id", "chat_type", "message_id", "sender_id", "thread_id", "root_id", "content", "create_time") if ev.get(k)}
        try:
            tasks.dl.submit(tk, me, f"项目经理 {fr['project']}" if fr.get("type") == "pm" else "主控", "留言",
                            f"{who} 回复了你的 {tasks.dl.head(cur)}：{text}", None, False, {"im": im, "auto": True, "idem": idem or f"im-{time.time()}"})
        except Exception:
            br.log.exception("answer to delivery %s not recorded", rid)
            br.reply(ev, "这句没记下来，你再回一次。", br.in_topic(ev)); return
        tasks.dl.answered(tk, rid)
        br.reply(ev, "转过去了。", br.in_topic(ev)); return
    t = tasks.load(fr["task"])
    try:   # 先写收件箱，写成了再标已回；同一条消息再来一次不重复写
        n = next((x["n"] for x in tasks.inbox_items(t["id"]) if idem and x.get("idem") == idem), None)
        if n is None: n = tasks.inbox_add(t["id"], who, br.is_owner(ev), f"回复 {tasks.dl.head(cur)}：{text}", idem=idem)
    except Exception:
        br.log.exception("answer to delivery %s not in inbox", rid)
        br.reply(ev, "这句没记下来，你再回一次。", br.in_topic(ev)); return
    tasks.update(t["id"], _touch=False, hop=0)   # 人回话了，这条链重新数
    if t["status"] == "waiting": tasks.update(t["id"], status="approved")
    tasks.dl.answered(tk, rid)
    st, rf = t["status"], tasks.ref(t)
    br.reply(ev, f"交给 {rf} 了（i{n}）。" if st in tasks.ACTIVE else
          f"记进 {rf} 的收件箱了（i{n}），但它已经{tasks.LABEL.get(st, st)}，不会自己看。要它接着干，发 {rf} 加你的话。", br.in_topic(ev))


def pm_body():
    """项目经理的角色说明：接口（roles/项目经理.md）后面接工作流的正文。写了“工作流: 另读”的才接：3.22 以前、主人改过的那份自己带着工作流，照原样用。"""
    r = tasks.roles().get("项目经理") or {}
    body = r.get("body", "")
    if r.get("workflow") != "另读": return body
    w = team.workflow(br.TEAM)
    return body + f"\n\n## 工作流：{w['name']}\n\n" + (w["body"] or f"（{w.get('error')}。照上面的命令办事，怎么拆、怎么验收拿不准的，用 {br.TASKS_CMD} send --to 主控 --kind 问题 问。）")


def pm_intro(project, key=""):
    ts = sorted((t for t in tasks.all_tasks() if t.get("project") == project), key=lambda t: t["id"])
    rec = tasks.record_text(ts[-1]) if ts and not br.STRICT else ""
    h = team.last_handoff(key) if key else ""
    if h: rec += f"\n你上一个会话留的交接：\n{h}"
    if ts: rec += f"\n仓库：{ts[-1]['repo']}"
    return (f"[项目经理 {project}] 你是项目 {project} 的项目经理。\n{br.pm_body()}\n" + (f"\n项目档案：\n{rec}\n" if rec else "") + "\n---\n")


def pm_head(project, key, s):
    """项目经理这一轮开头带的角色说明：新会话带整份；说明改过的（升级），老会话再带一次，免得照旧规矩办。跑成了才算带过。"""
    sig = hashlib.sha1(br.pm_body().encode()).hexdigest()[:10]   # 角色说明或工作流改了（升级、换工作流），老会话再带一次
    with br.lock: s["team"] = 3
    if s["started"] and s.get("pm_intro") == sig: return ""
    with br.lock: s["pm_next"] = sig
    return "（你的角色说明更新了，以这份为准，前面的作废。）\n" + br.pm_intro(project) if s["started"] and s.get("pm_intro") else br.pm_intro(project, key)


def pm_notes(project, key, text, vouch=False):
    """[交接]、[看板]、[方案] 由服务收下，不露给人。返回 (剩下的文字, 出错说明)。"""
    errs = []
    text, hs = team.blocks(text, "交接")
    for a, b in hs: team.handoff(key, (a + "\n" + b).strip())
    text, bs = team.blocks(text, "看板")
    for a, b in bs: team.note(project, a or b.split("\n")[0])
    text = "\n".join([text] + [b for a, b in bs if a and b]).strip()   # [看板] 只占一行，后面的话不吞
    text, ps = team.blocks(text, "方案")
    for a, b in ps:
        e = team.register_plan(tasks._me(), project, a, b, br.TEAM)
        if e: errs.append(e)
        elif vouch: team.vouch_plan(project, a.strip(), b)
    lines, names = text.split("\n"), {a.strip() for a, _ in ps}
    for i in [i for i, l in enumerate(lines) if (r := team.rec_of(l)) and r.get("op") == "drop-plan" and (r.get("name") or "").strip() in names][::-1]:
        errs.append(f"撤方案 {team.rec_of(lines[i])['name']}：同一条回复里又登记又撤，没撤；只留一个"); del lines[i]
    text = "\n".join(lines).strip()
    return text, errs


def pm_marks(project, key, owner, text, hop=0, about=None, idem=None, src=None, follow=False):
    """项目经理回复里的 [投递 目标 类别]、[方案]、[看板]、[交接]：hop 是这一轮被第几跳叫起来的；about 是这一轮在处理哪个任务的回报。"""
    if br.STRICT: text = br.pm_notes(project, key, text)[0]
    text, marks = br.drop_marks(text)
    for i, (to, kind, body, need) in enumerate(marks):
        extra = {**({"voice": True} if br.STRICT and br.base_key(key).startswith("p2p:") else {}), **({"src_im": src} if src else {}), **({"about": about} if about else {}), **({"follow": True} if follow and to == "主控" else {}), **({"idem": f"{idem}:{i}"} if idem else {})}
        t = tasks.resolve(to.strip())[0] if re.match(r"^[^\s#]*#\d+$", (to or "").strip()) else None
        box = len(tasks.inbox_items(t["id"])) if t else 0
        try: r = tasks.dl.submit(tasks._me(), tasks.dl.pm_sender(project, key, owner), to, kind, body, hop, need, extra or None, trusted=True)
        except ValueError as e: br.log.warning("pm delivery rejected: %s", e); continue
        if t: br.parked_answer(project, key, owner, t["id"], box, r, hop)
    return text


def parked_answer(project, key, owner, tid, box, receipt, hop):
    """项目经理投给本项目任务的话只按留言进了收件箱（主人这一轮没说过话、指令超限、要发版之类），任务又停在等答复：
    留言叫不醒它，项目经理以为答了，它就一直等；问过主控的，等答复的催办也不再响。把它的提问交给主控（3.19.10）。"""
    t, new = tasks.load(tid) or {}, tasks.inbox_items(tid)[box:]
    if t.get("project") != project or t.get("status") != "waiting" or not new or any(x["kind"] != "留言" for x in new): return
    ref = tasks.ref(t)
    q = next((e["text"] for e in reversed(tasks.events(tid)) if e["kind"] in ("question", "nudge", "blocked")), "")
    body = (f"{ref} 在等答复，{project} 的项目经理投给它的话按留言进了收件箱，叫不醒它（{br.short(receipt or '', 200)}）。"
            + (f"\n它问的是：{br.short(q, 300)}" if q else "") + f"\n全文 /task {ref}\n回答用 {br.TASKS_CMD} instruct --task {ref}，正文写你的回答")
    tasks.decide("替项目经理投递", task=ref, category="问题", why="投给在等答复的任务的话按留言进了收件箱，叫不醒它（3.19.10）")
    try: tasks.dl.submit(tasks._me(), tasks.dl.pm_sender(project, key, owner), "主控", "问题", body, hop, None, {"about": tid, "auto": True}, trusted=True)
    except ValueError as x: br.log.warning("parked answer for task #%s not passed on: %s", tid, x)


def base_key(k):
    """会话键去掉项目经理前缀：proj:<项目>:p2p:xx -> p2p:xx（投递给主控、别的项目经理时按它找会话）。"""
    return k.split(":", 2)[2] if (k or "").startswith("proj:") and k.count(":") >= 2 else (k or "")


def handover(ev, result, errs=None):
    """主控交的 handoff --to 成员名（或 --project 项目，等于该项目主负责人）：主人这条消息的原话直达那个成员（带主人身份，一个字不改），
    标准输入是可选的协调留言（不超过 300 字，kind=留言、署名主控、不带主人身份）。这一轮没有主人的消息（投递叫醒的、命令行的）只送留言。
    errs 给了就把没成的写进去，不给就留在回复里，不悄悄删。"""
    result, recs = team.rec_take(result or "", {"handoff"})
    bad, tk = [], tasks._me()
    if not recs: return result
    for r in recs:
        to, proj, memo = (r.get("to") or "").strip(), (r.get("project") or "").strip(), (r.get("text") or "").strip()
        what = to or proj or "（没写对象）"
        if not to and not proj: bad.append("转交没成：要写 --to 成员名，或 --project 项目"); continue
        if len(memo) > br.MEMO_MAX: bad.append(f"转交 {what} 没成：协调留言 {len(memo)} 字，超过 {br.MEMO_MAX} 字。留言只补背景，不转述主人的话；主人的原话服务自己带，重写短一点再交"); continue
        if to: m = tasks.members.get(tk, to)
        else:
            if proj not in br.projects() and ("/" in proj or proj.startswith("~")):   # 还没有任务的仓库：写路径
                repo, e = tasks.check_repo(proj)
                if e: bad.append(f"转交 {proj} 没成：{e}"); continue
                proj = tasks.members.proj_of(tk, repo)
            m = tasks.members.lead_of(tk, proj, tasks.members.repo_of_project(tk, proj))
            if not m and (g := tasks.members.lead_gate(tk, tasks.members.repo_of_project(tk, proj), proj)): bad.append(f"转交 {what} 没成：{g}"); continue
        if not m or m.get("status") != "active": bad.append(f"转交 {what} 没成：没有在岗的成员 {to}，有：{'、'.join(x['name'] for x in tasks.members.live(tk)) or '（还没有）'}" if to else f"转交 {what} 没成：没有项目 {proj}"); continue
        name, idem0 = m["name"], r.get("idem") or ev.get("idem")
        if (idem0 or "") and (idem0, name) in br.HANDED: continue   # 投递那一轮重送：转过的不再转
        if idem0: br.HANDED.add((idem0, name))
        if name in ev.get("handed_before", ()): continue   # 退回重写时又写了一遍，前面已经转过
        if "handed" in ev: ev["handed"].add(name)
        info, mid, t2 = br.member_info(ev), ev.get("message_id"), None
        if mid and not ev.get("deliver") and not ev.get("no_handover") and (ev.get("content") or "").strip():   # 有主人这一条消息：原话直达
            text, removed = br.member_text(ev, name)
            if removed: tasks.decide("直达去前缀", member=name, why=f"去掉了“{removed.strip()}”，其余原样")
            if not text.strip(): bad.append(f"转交 {what} 没成：这条消息没有内容可转"); continue
            try: st, t2, msg = tasks.members.deliver(tk, name, text, info, idem=f"hand-{mid}-{name}")
            except Exception as e: br.log.exception("handoff deliver failed"); bad.append(f"转交 {what} 没成：出错了（{type(e).__name__}）"); continue
            if st not in ("inbox", "resumed", "fired", "dup"): bad.append(f"转交 {what} 没成：{msg}"); continue
            tasks.decide("转交", to=name, why=f"原话直达（{st}）：{text[:80]}")
            br.cc_note(name, "主控转交", text)
        if memo:   # 协调留言：署名主控，不带主人身份，是材料不是指令
            try: st2, t3, msg2 = tasks.members.deliver(tk, name, memo, dict(info, owner=False, message_id=""), kind="留言", who="主控", task=(t2 or {}).get("id"), idem=f"memo-{mid or time.time()}-{name}")
            except Exception as e: br.log.exception("handoff memo failed"); bad.append(f"留言给 {what} 没成：出错了（{type(e).__name__}）"); continue
            if st2 not in ("inbox", "resumed", "fired", "dup"): bad.append(f"转交 {what} 没成：{msg2}"); continue
            br.cc_note(name, "主控留言", memo)
        elif t2 is None: bad.append(f"转交 {what} 没成：这一轮没有{br.OWNER_NAME}的消息可转，只能写协调留言（标准输入）")
    if errs is not None: errs.extend(bad)
    elif bad: result += "\n\n" + "\n".join(f"（{x}。）" for x in bad)
    return result.strip()


def schedule_directive(ev, result):
    """建定时任务：命令交来的可以有好几条，老写法的 [定时] 块一条回复一个。"""
    owner, out = br.is_owner(ev), []
    creator = {"owner": owner, "private": owner and ev.get("chat_type") == "p2p", "name": br.sender_name(ev.get("sender_id", "")),
               "origin": {"channel": ev.get("channel", "feishu"), "chat_id": ev.get("chat_id", ""), "chat_type": ev.get("chat_type", ""),
                          "message_id": ev.get("message_id", ""), "key": br.session_key(ev)}}
    for _ in range(20):
        head, f = br.sched_block(result)
        if not f: break
        made = []
        ok, msg = sch.create(tasks._me(), f, creator, made)
        if ok and not owner and made:   # 4.1：同事建的定时任务走权限请求
            try: msg += f"（权限请求 {br.perm_sched_ask(made[-1], creator, msg)}）"
            except Exception: br.log.exception("sched perm failed")
        result = head; out.append(msg)
    return "\n\n".join([result] + out).strip() if out else result


def delivery_turn(ev):
    """投递排进主控或项目经理的会话：一轮处理完才标“已送”；中途服务重启或出错，记录停在 handing，下一拍重新送。"""
    batch, ok, out = ev.get("batch") or [ev["deliver"]], False, False
    try:
        ok = br._delivery_turn(ev) is not False
    except br.QuotaOut: out = True
    finally:
        tk = tasks._me()
        for x in batch:
            r = tasks.dl.find(tk, x["id"]) or {}
            if r.get("status") != "handing": continue
            if ok:
                if x.get("sig"): tasks.dl.USED.add(x["sig"])
                tasks.dl.update(tk, x["id"], status="sent"); continue
            if out: tasks.dl.update(tk, x["id"], status="new"); continue   # 额度用完：不算一次重送
            n = (r.get("retried") or 0) + 1   # 这一轮没成（Claude 报错、出异常）：退回 new 重送，最多 3 次；不留在 handing，免得下一拍再加一次
            if n > 3:
                tasks.dl.update(tk, x["id"], status="dropped", retried=n)
                tasks.decide("投递放弃", sender=r["from"].get("ref"), why="交给会话 3 次都没处理成")
            else: tasks.dl.update(tk, x["id"], status="new", retried=n)
        br.DL_INFLIGHT.difference_update(x["id"] for x in batch)


def _delivery_turn(ev):
    rec, key = ev["deliver"], ev["key"]
    batch = ev.get("batch") or [rec]   # 同一发送方 2 分钟内发给同一目标的，合成一轮（7.5 第 1 条）
    pm = key.split(":")[1] if key.startswith("proj:") else None
    s = br.get_session(key)
    fr = rec["from"]
    tid = fr.get("task") or rec.get("about")
    t = tasks.load(tid) if tid else None
    # 身份按投递记录定，不按这个会话上一个说话的人：群里同事的任务回报不能带着主人的权限跑
    o_owner, bk = all(tasks.dl.vouched_owner(r) for r in batch), br.base_key(key)   # 主人身份只认 bridge 自己写的记录（签名），不信记录里的字
    im = rec.get("im")
    if any(r.get("im") for r in batch): o_owner = bool(o_owner and im and len(batch) == 1 and br.own_private(im, key))   # 人答复叫起来的：只有主人自己私聊会话的请求、在同一个私聊里答复的
    o_priv, chat_id = o_owner and (bool(im) or bk.startswith("p2p:")), im["chat_id"] if im and o_owner else (t["origin"].get("chat_id", "") if t else (rec.get("src_im") or {}).get("chat_id") or bk.split(":", 1)[-1])
    hop = max(r.get("hop") or 0 for r in batch)
    go_on = None if pm else br.follow_src(batch, t)
    fol = bool(pm and all(r.get("follow") and tasks.dl.follows(r) and r["from"].get("type") == "ctrl" and r["to"].get("project") == pm and br.follow_ok(r.get("src_im")) for r in batch))
    if go_on: tip = f"\n（办完要 {fr['project']} 的项目经理接着派方案里的活、给已有任务追加要求：用 {br.TASKS_CMD} handoff --project {fr['project']}，标准输入写办成的结果；tasks.py send 给它的只是留言，它派不了活）"
    else: tip = ""
    prompt = (br.pm_head(pm, key, s) if pm else "") + "\n\n".join(
        f"[投递 来自 {r['from'].get('label', r['from'].get('ref'))} · {r['kind']}{' · 要回复' if r.get('need') else ''}]\n{r['text']}"
        for r in batch) + (f"\n（你的回复会发到 {tasks.ref(t)} 派活的那个聊天；完成、失败要对派活人汇报）" if t and rec["kind"] in ("完成", "问题") else "") \
        + (f"\n（要给 {fr.get('ref')} 下指令就用 {br.TASKS_CMD} instruct --task {fr.get('ref')}；tasks.py send 发给任务的只算留言。不用回就跑 tasks.py quiet，回复留空）"
           if fr.get("task") else f"\n（你的回复会发给{fr.get('label')}；还要问主人就用 tasks.py send --to {br.reply_target(fr)} …；不用回就跑 tasks.py quiet，回复留空）"
           if im else f"\n（你的回复会发给{br.OWNER_NAME}，用你自己的话说清楚；要项目经理接着办就用 {br.TASKS_CMD} handoff --project {fr.get('project')}；没有要说的就跑 tasks.py quiet，回复留空）"
           if rec.get("src_im") and not pm else f"\n（要回它就用 tasks.py send --to {br.reply_target(fr)} …；不用回就跑 tasks.py quiet，回复留空）") + tip
    if fol:
        prompt += f"\n（这一轮可以接着派活，只限{br.OWNER_NAME}交代过的方案里列明的任务；也可以用 {br.TASKS_CMD} instruct 让这些任务补做，不加预算、不改验收。新任务、改预算、正式发布要{br.OWNER_NAME}点头：用 {br.TASKS_CMD} send --to 主控 --kind 问题 问。）"
    if go_on: br.FOLLOW_NOW[key] = fr["project"]
    try:
        with br.sem: result = br.run_claude(key, s, prompt, o_owner, o_priv, chat_id, quiet=True, layer=pm, hop=hop, idem=f"dl{rec['id']}-{int(rec['ts'])}")
    finally: br.FOLLOW_NOW.pop(key, None)
    if result is None: return False   # 这一轮没成：调用方退回重送
    idem = f"dl{rec['id']}-{int(rec['ts'])}"
    if go_on: result = br.follow_marks(go_on, fr["project"], key, hop, result, idem)
    if br.STRICT and not pm and (t or not (rec.get("src_im") or im)):
        result = br.stray_handover(result, lambda note: br.run_claude(key, s, note, o_owner, o_priv, chat_id, quiet=True, hop=hop))
    if br.STRICT and pm:   # 项目经理的投递轮：派活按闸门，别的话不直接发人
        src = t and br.relay_ev(t) or (im if im and br.session_key(im) == bk else None) or rec.get("src_im")   # 在别的聊天里答复的：里面的派活、指令不执行
        if fol:
            result = br.unrunnable(pm, key, hop, result, lambda note: br.run_claude(key, s, note, False, False, chat_id, quiet=True, layer=pm, hop=hop), idem,
                                dict(rec["src_im"], idem=idem, hop=hop, pm=pm, no_handover=True, follow=True))
        elif src:
            ev2 = dict(src, idem=idem, hop=hop, pm=pm, no_handover=True, **({} if o_owner else {"sender_id": "", "sender_name": f"{pm} 的项目经理"}))
            redo = lambda note: br.run_claude(key, s, note, o_owner, o_priv, chat_id, quiet=True, layer=pm, hop=hop)
            result = br.with_retry(ev2, key, result, redo, pm, follow=not t)
        else:
            result = br.unrunnable(pm, key, hop, result, lambda note: br.run_claude(key, s, note, o_owner, o_priv, chat_id, quiet=True, layer=pm, hop=hop), idem)
        if t and result.strip(): result = br.turn_directives(t, result, hop, f"{pm} 的项目经理", idem=idem, plan_pm=pm, cli=any(r.get("via") == "cli" for r in batch))
        team_src = rec.get("src_im") or (im if im and br.session_key(im) == bk else None)
        result = team.visible(br.pm_marks(pm, key, o_owner, result, hop, tid, idem, team_src, fol))
        if result and bk.startswith("p2p:") and not (im and not team_src):   # 在别的聊天里答复的，照下面的老路只发主人私聊，不带进那个群
            tasks.decide("项目经理回报", session=key, text=result[:500])
            if team_src and not t:
                try: tasks.dl.submit(tasks._me(), tasks.dl.pm_sender(pm, key, o_owner), "主控", "节点", result, hop, None, {"voice": True, "auto": True, "src_im": team_src, **({"follow": True} if fol else {})}, trusted=True)
                except ValueError as x: br.log.warning("pm voice rejected: %s", x)
            return
    elif pm: result = br.pm_marks(pm, key, o_owner, result, hop, tid, idem)
    elif br.STRICT and rec.get("src_im") and not t and not im:   # 项目经理的话，主控转述：发回原来那条消息的聊天
        ev2 = dict(rec["src_im"], idem=idem, hop=hop + 1, no_handover=hop >= 2, **({} if o_owner else {"sender_id": ""}))
        redo = lambda note: br.run_claude(key, s, note, o_owner, o_priv, chat_id, quiet=True, hop=hop)
        br.deliver(ev2, key, result, br.in_topic(ev2), [1], redo); return
    if im and not t and len(batch) == 1 and result.strip() and result.strip() != br.AMB_SILENT:   # 人答复请求叫起来的那一轮：回在人答复的那个聊天里
        if br.session_key(im) == bk or (tasks.dl.signed(rec) and im.get("chat_type") == "p2p"):   # 本会话自己的聊天，或者主人的私聊
            ev2 = dict(im, idem=idem, hop=hop, **({} if o_owner else {"sender_id": "", "sender_name": f"{fr.get('label')}（答复请求，按非主人）"}))   # 不带主人身份的那一轮：里面的 [派活]、[任务指令] 也不算主人的
            br.deliver(ev2, key, (f"【{pm}】" if pm else "") + result, br.in_topic(ev2), [1])
        else:   # 在群里答复了别的会话的请求：那个会话的话不发进群，改发主人私聊；里面的派活、指令不执行
            said = br.talk_only(result)
            br.owner_dm(im.get("channel", "feishu"), f"【{pm or '主控'} 对你答复的回应】\n{said}"
                     + ("\n（里面的派活、任务指令没执行：不是在它自己的私聊里答复的。）" if said != result.strip() else ""))
    if t and result.strip() and result.strip() != br.AMB_SILENT:
        try: result = br.turn_directives(t, result, hop, f"{pm} 的项目经理" if pm else "主控", idem=idem, plan_pm=pm or "", cli=any(r.get("via") == "cli" for r in batch))
        except Exception: br.log.exception("delivery turn directives failed")
        if result.strip(): br.task_say(t, (f"【{pm}】" if pm else "") + result, f"dlr{rec['id']}")   # 跟投递本身的引用（dl 开头加编号）分开


def pending_marks(result):
    """回复里要执行才算数的命令记录：派活、任务指令、转交、定时、管任务、停工复工。返回名字列表。"""
    names, out = {"dispatch": "[派活]", "instruct": "[任务指令]", "handoff": "[转交]", "schedule": "[定时]", "stop": "[停]", "resume": "[继续]", "drop-plan": "[撤方案]"}, []
    for l in (result or "").split("\n"):
        r = team.rec_of(l)
        n = (f"[{r['do']}]" if r.get("op") == "task" else names.get(r.get("op"))) if r else None
        if n and n not in out: out.append(n)
    return out


def follow_ok(src):
    return bool(src and br.is_owner(src) and src.get("chat_type") == "p2p" and src.get("message_id"))


def chain_src(t):
    """这个任务的链条源头是不是主人私聊里交代的（#77、#96）。权限按源头认，不按这一轮是谁叫起来的。
    是就返回主人那条私聊消息（当 ev 用），不是返回 None：主人私聊里派的任务，认派活那条；主人私聊里建的定时任务的一次运行，认建它的那条。
    同事、群里、命令行起的链条什么也不给。"""
    if not t: return None
    if br.owner_dm_task(t): return br.relay_ev(t)
    sc = sch.by_ref(t["schedule"]) if t.get("schedule") else None
    cr = (sc or {}).get("creator") or {}
    o = cr.get("origin") or {}
    if not (cr.get("owner") and cr.get("private") and o.get("chat_type") == "p2p" and o.get("message_id") and o.get("chat_id")): return None
    ch = o.get("channel", "feishu")
    return {"channel": ch, "chat_id": o["chat_id"], "chat_type": "p2p", "message_id": o["message_id"],
            "sender_id": br.WECOM["owner_userid"] if ch == "wecom" else br.OWNER_OPEN_ID, "sender_name": br.OWNER_NAME}


def follow_src(batch, t):
    """主控这一轮能不能让项目经理接着办：每一条都是服务自己写的（签名对得上），链条源头是主人的私聊。返回来源消息。
    源头按任务认（chain_src）：主人交代的任务卡住、失败了，经项目经理或直接报上来，主控都能转回项目经理接着办（#96），
    不用主人再说“继续”。项目经理那一轮照接着派的规矩：只派方案里列明的、不加预算、不改验收、不发版。"""
    out = None
    if not br.STRICT: return None
    for r in batch:   # 合成一轮的每一条都要成立
        t1 = tasks.load(r["about"]) if r.get("about") else t
        if r["from"].get("type") not in ("pm", "task", "schedule") or not tasks.dl.signed(r): return None
        if t1: src = br.chain_src(t1)
        elif r["from"].get("type") == "pm" and r.get("follow") and tasks.dl.follows(r): src = r.get("src_im")   # 接着派传下来的；主人原话那条链转述的（没有 follow）照原来的路，带主人身份
        else: return None
        if not br.follow_ok(src): return None
        if r["from"].get("type") == "pm" and br.session_key(src) != br.base_key(r["from"].get("key")): return None
        out = src
    return out


def take_handoffs(result):
    """拆出这一轮命令交来的转交。返回 (剩下的文字, [(项目, 备注, 原样放回去的记录行)])。"""
    rest, recs = team.rec_take(result or "", {"handoff"})
    return rest, [(r["project"].strip(), (r.get("text") or "").strip(), team.rec_line(r)) for r in recs]


def follow_marks(src, project, key, hop, result, idem):
    """主控交的转交（命令或 [转交] 块）本项目：服务签名转给项目经理接着派。项目经理那一轮不带主人权限，派活只认方案里列明的。别的项目的照原来的路。"""
    rest, hs = br.take_handoffs(result)
    for i, (p, memo, raw) in enumerate(hs):
        if p != project: rest += "\n" + raw; continue   # 别的项目：留着，下面按没成退回
        body = memo or "办完了，按方案接着派。"
        try:
            r = tasks.dl.submit(tasks._me(), {"type": "ctrl", "ref": "主控", "label": "主控", "key": key, "owner": False, "hop": hop}, f"项目经理 {project}", "留言", body, hop, False,
                                {"voice": True, "follow": True, "src_im": src, "idem": f"{idem}:go{i}"}, trusted=True)
            if "只进了运行记录" in r:   # 超了跳数：这句给人看，流程停在哪、怎么接着走（#109：不再把给项目经理的原话转给主人）
                rest += f"\n（{project} 的项目经理这次没叫起来：这件事在智能体之间转的次数到上限了，服务停在这里防止来回转圈。要接着办，回一句要它做什么。）"
        except ValueError as x: br.log.warning("follow rejected: %s", x); rest += f"\n（转交 {project} 没成：{x}。）"
    return rest.strip()


def follow_cmds(ev, text, errs, made, idem):
    """接着派那一轮的 [任务指令]：只给本项目、主人在这个私聊里派的、方案里的任务；不加预算、不改验收、不碰发版（任务标题带 stable、正式、生产、上线的不转；给负责人的指令正文要发版的也不转，见 team.release_held，3.19.5）。自动追加次数照算。"""
    pool = [x for x in tasks.all_tasks() if x.get("project") == ev["pm"] and x.get("plan") and br.owner_dm_task(x) and x["origin"].get("channel") == ev.get("channel") and x["origin"].get("chat_id") == ev.get("chat_id")]
    def apply(s, body):
        x, cands = tasks.resolve(s, pool)
        if not x: errs.append(f"{s}：" + (br.ambiguous(s, cands) if len(cands) > 1 else f"不是{br.OWNER_NAME}在这个私聊里派的方案任务，不能追加")); return ""
        n, key = tasks.ref(x), f"{idem}:{x['id']}:{hashlib.sha1(body.encode()).hexdigest()[:12]}"
        if tasks.inbox_seen(x["id"], key): return ""
        why = ("方案已撤" if team.dropped(x.get("project"), x["plan"]) else f"{ev['pm']} 停工中" if team.held(ev["pm"]) or x.get("held") else "在等答复，这一轮不能替人答" if x["status"] == "waiting" else "是正式发布，要主人点头" if team.LIVE_RELEASE.search(x["title"])
               else f"指令里要发版（{team.release_held(x, body)}），这一轮主人没说过话，要主人点头；不是发版就换个说法" if team.release_held(x, body)
               else "不能改预算、放开验收，要主人点头" if tasks.BUDGET_RE.search(body) or "放开验收" in body else tasks.steer_block(x, body, br.RELAY_MAX))
        if why: errs.append(f"给 {n} 的指令没转：{why}"); return ""
        tasks.inbox_add(x["id"], f"{ev['pm']} 的项目经理（替{x['requester']['name']}）", False, body, idem=key, keep_budget=True)
        tasks.update(x["id"], hop=max(x.get("hop") or 0, (ev.get("hop") or 0) + 1), auto_follow=x.get("auto_follow", 0) + tasks.counts(x),
                     **({} if x["status"] in ("running", "approved") else {"status": "approved"}))
        tasks.decide("接着派", task=n, why="追加指令：" + br.short(body, 200)); made.append(f"已给 {n} 追加要求")
        return ""
    return br.apply_taskcmds(text, apply).strip()


def stray_handover(result, redo):
    """主控这一轮的 [转交] 没人执行（不是项目经理发来的、同事的任务、转给别的项目）：退回重写一次，还写就换成一句话，不悄悄丢。"""
    for i in range(2):
        rest, hs = br.take_handoffs(result)
        if not hs: return result
        names = "、".join(p or "（没写项目）" for p, _, _ in hs)
        tasks.decide("回执退回", why=f"这一轮的 [转交] {names} 没人执行")
        again = None
        if not i:
            try: again = redo(f"[服务回执] 你上一条回复没发出去：这一轮不能转交（{names}）。这条链条不是{br.OWNER_NAME}私聊里交代的（同事、群里或命令行起的），或者转的不是这个任务的项目。重写整条回复，不交 tasks.py handoff，不要说已经转了；要接着办，把要{br.OWNER_NAME}定的事写清楚交给{br.OWNER_NAME}。")
            except Exception: br.log.exception("receipt redo failed")
        if again is None: return f"{rest}\n\n（转交 {names} 没成：这条链条不是{br.OWNER_NAME}私聊里交代的，要{br.OWNER_NAME}发话才能接着办。）".strip()
        result = again
    return result


def unrunnable(pm, key, hop, result, redo, idem, ev=None):
    """没有来源消息的投递轮（主控用 tasks.py send 叫起来的）没有派活的身份：里面的派活、指令不执行。
    退回重写，最多两次，这期间 [投递]、[看板]、[方案] 都不落地，免得别人当成已经派了；还写，就不收这条，告诉主控。"""
    done = []
    for i in range(3):
        bad = [x for x in br.pending_marks(result) if not (ev and x in ("[派活]", "[任务指令]"))]
        if not bad and not ev: return result
        if not bad:   # 接着派：派活、追加指令按白名单放行，没过的退回；已经派出去的不重复（幂等键按方案和标题）
            result, fresh, errs = br.adhoc_first(pm, result) if br.STRICT else (result, [], [])   # 临时小活要先登记方案才能派（#77）
            made = []
            left = br.follow_cmds(ev, br.task_directive(ev, result, errs, made), errs, made, idem)
            done += made
            if not errs: return "\n\n".join(x for x in [left] + done if x.strip())
            for n in fresh: team.drop_plan(tasks._me(), pm, n, "接着派没派成，退回重写", "服务")   # 没派成：这次新登记的临时方案不留（重写时同名重登就恢复）
            bad = errs
        tasks.decide("回执退回", session=key, why=f"{'接着派' if ev else '这一轮没有来源消息'}，没执行：{'；'.join(bad)}"[:300])
        again = None
        if i < 2:
            try: again = redo(f"[服务回执] 你上一条回复没发出去。没成的：{'；'.join(bad)}。" + (f"已经办成的（不要再写）：{'；'.join(done)}。" if done else "")
                              + f"\n这一轮只能派{br.OWNER_NAME}交代过的方案里列明的任务、登记并派临时小活（tasks.py plan --version 临时）、给{br.OWNER_NAME}派过的方案任务追加指令。重写整条回复：没成的改好后用命令重新交，改不了就不交，用 {br.TASKS_CMD} send --to 主控 --kind 问题 请{br.OWNER_NAME}点头，不要说已经派了。" if ev else
                              f"[服务回执] 你上一条回复没生效，一条都没发出去，也没登记。\n{'、'.join(bad)} 在这一轮执行不了：这一轮是留言叫起来的，不带派活人的身份。\n"
                              f"重写整条回复，不交这些命令，也不要说已经派了。要接着派活，用 {br.TASKS_CMD} send --to 主控 --kind 问题 说清要派哪几条：{br.OWNER_NAME}交代的链条里，主控能直接转交给你，那一轮再派；别的链条要{br.OWNER_NAME}点头。方案、看板、交接（plan、board、handover）照样能交。")
            except Exception: br.log.exception("receipt redo failed")
        if again is None: break
        result = again
    tell = f"{pm} 的项目经理要{'、'.join(bad)}，这一轮办不了，没有派出去，流程停在这里。{'已经派的：' + '；'.join(done) + '。' if done else ''}{br.OWNER_NAME}交代的链条里，你能直接转交给它接着办；不是的，把要{br.OWNER_NAME}定的事写清楚问{br.OWNER_NAME}。"
    try: tasks.dl.submit(tasks._me(), tasks.dl.pm_sender(pm, key, False), "主控", "问题", tell, hop, False, {"auto": True, "idem": f"{idem}:lost"}, trusted=True)
    except ValueError as x: br.log.warning("lost dispatch notice rejected: %s", x)
    return br.talk_only(result)


def adhoc_first(pm, text):
    """接着派那一轮：先登记版本写“临时”的方案（派活要先有方案）；别的方案、看板、交接留在文字里，派成了照常落地，没派成不落地。
    返回 (剩下的文字, 这次新登记的方案名, 出错)。"""
    keep, fresh, errs = [], [], []
    for line in text.split("\n"):
        r = team.rec_of(line)
        if r and r.get("op") == "plan":
            a, b = team.rec_block(r)
            if team.version_of(b) == team.ADHOC:
                had = team.plan_of(pm, a)
                e = team.register_plan(tasks._me(), pm, a, b, br.TEAM)
                if e: errs.append(e)
                elif not had or had.get("dropped"): fresh.append(a)
                continue
        keep.append(line)
    return "\n".join(keep), fresh, errs


def talk_only(result):
    """去掉 [派活]、[任务指令]、[转交]、[定时]，只留说的话。"""
    head = br.directive1(br.sched_block(result)[0])[0]
    head = "\n".join(b for s, b in br.split_taskcmds(head) if s is None)
    return team.visible(head)


def reply_target(fr):
    if fr.get("type") == "im": return "主人"   # 人答复的：发件人不是智能体，回话直接写在回复里，要再问就找主人
    return {"pm": f"项目经理 {fr.get('project')}", "ctrl": "主控"}.get(fr.get("type"), fr.get("ref"))


def turn_directives(t, result, hop, who, idem=None, cli=False, plan_pm=""):
    """投递轮回复里的 [任务指令]、[派活]：按任务回报的规矩转（派活人的权限、每个任务最多自动追加 RELAY_MAX 次）。
    这一轮已经到跳数上限，再转就是下一跳，不转，记决策日志。
    cli：这一轮是命令行投递叫起来的，不带主人权限：[派活] 一律等主人批；[任务指令] 只能回给发来的那个任务，不改预算、不放开验收。"""
    mx = tasks.dl.conf(br.CFG)["max_hops"]
    if hop >= mx and not cli:   # 管理标记不算再转一跳，照办
        ow = bool(t["requester"].get("owner"))
        result, bad = br.apply_ctl(result, [x for x in tasks.all_tasks() if ow or x["requester"].get("id") == t["requester"].get("id")], who, idem or "", own=ow, plan_pm=plan_pm)
        if plan_pm: br.ctl_bad(t, [x for x in bad if x.startswith("[撤方案]")])
        if bad: result += "\n\n" + br.ctl_said(bad)
    if hop >= mx:
        if [s for s, _ in br.split_taskcmds(result) if s] or br.directive1(result)[1]:
            tasks.decide("超跳不转", task=tasks.ref(t), why=f"这一轮是第 {hop} 跳，到了上限 {mx}，里面的任务指令和派活不转")
            d1 = br.directive1(result)[1]
            held = list(dict.fromkeys(f"给 {s} 的指令" for s, _ in br.split_taskcmds(result) if s)) + ([f"派活“{d1.get('title') or '未命名'}”"] if d1 else [])
            result = "\n".join(b for s, b in br.split_taskcmds(br.directive1(result)[0]) if s is None)
            if br.owner_dm_task(t) or br.chain_src(t):   # 服务写的摘要（#77）：停在哪、哪些没转出去，不让主人猜要回什么
                br.owner_dm(t["origin"].get("channel", "feishu"), f"{tasks.ref(t)}（{t['title'][:40]}）这条链在智能体之间转了 {hop} 次，服务按上限停下，防止来回转圈。"
                         f"没转出去的：{'、'.join(held) or '派活和指令'}。任务现在{tasks.LABEL.get(t['status'], t['status'])}。要接着办，直接说要它做什么。")
        return result
    text = br.relay_followups(t, result, f"{who}（替{t['requester']['name']}）", hop, idem, cli, plan_pm=plan_pm)
    if br.TASKS_ON and br.directive1(text)[1]:
        rev = br.relay_ev(t)
        if cli and t["requester"].get("owner"): rev.update(sender_id="", sender_name=f"{tasks.ref(t)}（命令行投递）")
        if tasks.load(t["id"]).get("auto_follow", 0) >= br.RELAY_MAX:
            text = br.directive1(text)[0] + f"\n\n（{tasks.ref(t)} 已经自动追加 {br.RELAY_MAX} 次，新活儿请人来派。）"
        else:
            tasks.update(t["id"], auto_follow=tasks.load(t["id"]).get("auto_follow", 0) + 1)
            text = br.task_directive(dict(rev, idem=idem) if idem else rev, text)
    return text


# ---------- 4.2：外部事件来源由主控提、主人允许、服务来配（#112）。公网入口（隧道、Worker）是项目自己搭的，不归服务管 ----------
def _hook_file(path, cap):
    """主控交来的密钥、令牌文件：绝对路径、普通文件、不大；不在机器人目录和私密目录里。读出来去掉首尾空白。"""
    raw = os.path.expanduser(str(path or ""))
    if not os.path.isabs(raw): raise ValueError("要写绝对路径")
    p = os.path.realpath(raw)
    if p.startswith(os.path.realpath(br.ROOT) + os.sep) or tasks.named_private(p): raise ValueError("文件不能在机器人目录或私密目录里")
    if not os.path.isfile(p) or os.path.getsize(p) > cap: raise ValueError(f"要是 {cap} 字节以内的普通文件")
    with open(p, encoding="utf-8") as f: return f.read().strip()


def _stage(text):
    sid = uuid.uuid4().hex[:16]
    wh._write_private(os.path.join(br.ROOT, wh.STAGED, sid), text)
    return sid


def hook_staged(sid, drop=False):
    p = os.path.join(br.ROOT, wh.STAGED, re.sub(r"[^0-9a-f]", "", str(sid)))
    try:
        with open(p, encoding="utf-8") as f: s = f.read()
    except OSError: s = None
    if drop:
        try: os.remove(p)
        except OSError: pass
    return s


def _fp(s): return hashlib.sha256(s.encode()).hexdigest()[:12]


def hook_reload():
    """按 config.json 和服务管的来源重算 br.WH；该听没在听的，当场起监听（不用重启）。端口起不来抛 OSError。"""
    br.WH = wh.conf(br.CFG, br.ROOT)
    if br.WH.get("listen") and br.WH["sources"] and not br.WH_SRV:
        try: br.WH_SRV = wh.serve(br.WH, br.hook_handle)
        except OSError:
            if not br.WH.get("auto_listen"): raise   # config.json 里写死的端口：照实报错，主人的配置不替他改
            br.WH_SRV = wh.serve(dict(br.WH, listen="127.0.0.1:0"), br.hook_handle)   # 默认端口被别的程序占了：换一个空的，记下来，下次照用
            m = wh.managed(br.ROOT); m["listen"] = br.WH["listen"] = f"127.0.0.1:{br.WH_SRV.server_address[1]}"; wh.managed_save(br.ROOT, m)
            br.log.warning("webhook default port busy, listening on %s instead", br.WH["listen"])
        if br.WH_SRV: br.log.info("webhook listening on %s (%s)", br.WH["listen"], "、".join(br.WH["sources"]))
    return br.WH_SRV



def hook_command(do, req, by="主控"):
    """tasks.py hook：list 看；add 提权限请求（改配置，主人允许了服务才配）；remove 当场办（只收不放）。返回 (成没成, 说明)。"""
    tk, P, root = tasks._me(), tasks._mod("perms"), br.ROOT
    m, cfg_src = wh.managed(root), (br.CFG.get("webhook") or {}).get("sources") or {}
    name, why = str(req.get("name") or ""), str(req.get("why") or "").strip()
    if do == "list":
        out = []
        for k in sorted(set(cfg_src) | set(m["sources"])):
            v = cfg_src.get(k) or m["sources"].get(k) or {}
            out.append(f"- {k}｜{v.get('kind', 'hmac')}｜{'config.json 里的' if k in cfg_src else '服务管的'}｜"
                       + ("在收" if k in br.WH["sources"] and br.WH_SRV else "没在收（缺密钥或监听没起来）") + f"｜/hook/{k}")
        out.append(f"本机监听：{br.WH.get('listen') or '没有'}" + ("，在听" if br.WH_SRV else "，没在听"))
        return True, ("外部事件来源：\n" if len(out) > 2 else "还没有外部事件来源。\n") + "\n".join(out)
    if do == "add" and not why: return False, "要写 --why：接它做什么用（主人看这个决定）"
    if do == "add":
        if not re.fullmatch(wh.NAME_RE, name): return False, "--name 只用字母、数字、短横线：它就是地址里 /hook/ 后面那一段"
        if name in cfg_src or name in m["sources"] or name in wh.secrets_load(root): return False, f"来源 {name} 已经有了。要换密钥，先 --do remove 再加"
        kind = str(req.get("kind") or "hmac")
        if kind not in wh.KINDS: return False, f"--kind 只能是 {'、'.join(wh.KINDS)}"
        try: rate = int(req.get("rate") or 60)
        except ValueError: rate = 0
        if not 1 <= rate <= 600: return False, "--rate 写每分钟最多收几次，1 到 600"
        if not req.get("secret_file"): return False, "要 --secret-file：hmac、github 写你生成、同时填给对方的随机串；x 写 X 应用的 API Secret"
        try: sec = _hook_file(req["secret_file"], 4096)
        except ValueError as e: return False, f"密钥文件：{e}"
        if re.search(r"\s", sec) or len(sec) < (16 if kind == "x" else 32):
            return False, "密钥不能带空白；hmac、github 至少 32 个字符（python3 -c \"import secrets; print(secrets.token_hex(32))\"）"
        sid = _stage(sec)
        lines = [f"来源名：{name}（地址路径 /hook/{name}）", f"验法：{kind}" + ("（X 直推，服务自己答 CRC）" if kind == "x" else ""), f"每分钟最多收 {rate} 次",
                 f"密钥：{by}交来的，指纹 {_fp(sec)}，只存服务的 state/，不进这条记录",
                 f"本机监听：{br.WH.get('listen') or wh.DEFAULT_LISTEN}（只听本机）", f"用途：{why}",
                 "外部事件只当材料，不带任何权限；要有人接，还要另挂 tasks.py watch 或成员的触发器。"]
        st, pid = P.ask(tk, "改配置", f"{by} 要接外部事件来源 {name}", lines, {"type": "hook", "ref": sid, "spec": {"do": "add", "name": name, "kind": kind, "rate": rate}},
                        subject="主控", can_always=False, by=by)
        return True, f"交给{br.OWNER_NAME}了（权限请求 {pid}），允许了服务当场开始收，不用重启。密钥你那份留着填给对方。"
    if do == "remove":
        if name in cfg_src: return False, f"{name} 写在 config.json 里，只能{br.OWNER_NAME}自己改"
        if name not in m["sources"]: return False, f"没有服务管的来源 {name}"
        m["sources"].pop(name); wh.managed_save(root, m)
        s = wh.secrets_load(root); s.pop(name, None); wh.secrets_save(root, s)
        br.hook_reload(); tasks.decide("撤外部来源", name=name, by=by)
        return True, f"来源 {name} 撤了，/hook/{name} 不再收。"
    return False, "--do 只能是 list、add、remove"


def hook_apply(sid, sp, pid):
    """主人允许了：把等着的密钥落到 state/，当场生效。出错抛异常，请求退回等主人再定（密钥还留着）。"""
    root, text = br.ROOT, br.hook_staged(sid)
    if text is None: raise RuntimeError("交来的密钥不在了，让主控重新提")
    m = wh.managed(root)
    if sp["do"] == "add":
        name = sp["name"]
        if name in ((br.CFG.get("webhook") or {}).get("sources") or {}) or name in m["sources"] or name in wh.secrets_load(root):
            br.hook_staged(sid, drop=True); return f"来源 {name} 在这期间已经有了，没动它。"
        s0, m0 = wh.secrets_load(root), json.loads(json.dumps(m))
        s = dict(s0, **{name: text}); wh.secrets_save(root, s)
        m["sources"][name] = {"kind": sp["kind"], "rate_per_min": sp["rate"], "perm": pid, "at": time.time()}; wh.managed_save(root, m)
        try: br.hook_reload()
        except OSError:
            wh.secrets_save(root, s0); wh.managed_save(root, m0); br.WH = wh.conf(br.CFG, root); raise
        br.hook_staged(sid, drop=True); tasks.decide("接外部来源", name=name, verify=sp["kind"], perm=pid)
        return (f"来源 {name} 接上了：本机 http://{br.WH['listen']}/hook/{name} 在收（项目的公网入口指到这个端口）。公网地址怎么转进来由项目自己搭；"
                "要有人接，还要挂 tasks.py watch 或成员的触发器。")
    raise ValueError(f"不认识的配置：{sp.get('do')}")
