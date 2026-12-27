"""路由：消息给主控还是成员、外部事件入口、交接、投递轮、跟进；转交时记这件活的来由。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
        来由（owner_words_of、turn_source、note_source）：handover 办成后，把这一轮服务给主控看过的消息原文按会话记事取出来记到需求根；
        handoff --of 让主控点明这件活回应主人的哪几句，正文只从记事按消息号取，不抄模型写的字
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import hashlib, json, os, re, time, uuid

br: object   # bridge.py 加载本模块前放进来
sch, tasks, team, upg, wh = br.sch, br.tasks, br.team, br.upg, br.wh   # bridge 里一次绑好、不再换的模块

__all__ = ["OwnerMustSee", "DualNote", "deps_missing", "feishu_gateway_missing", "workflow_problem_lines", "hook_handle", "watch_fire", "watch_command", "post_note", "quoted_rec", "projects", "talk_load", "talk_get", "talk_until", "talk_set", "talk_touch", "talk_clear", "member_prefix", "member_text", "member_info", "member_turn", "feishu_owner_unrecognized_hint", "feishu_bound_member", "feishu_unbound_bot_mention", "feishu_mentioned_app", "route", "can_answer", "close_requests", "own_private", "session_key_private", "answer", "handoff_target", "unknown_member_prefix", "owner_words_of", "turn_source", "note_source", "handover", "schedule_directive", "delivery_turn", "_delivery_turn", "pending_marks", "take_handoffs", "talk_only", "reply_target", "turn_directives", "hook_command", "hook_apply", "hook_reload", "hook_staged", "need_fallback", "handed_line", "_handed_status_text"]

def deps_missing():
    """这台机器上缺的系统依赖（#67，清单 deps.json）：启动时报一次，/status 里一直列着。
    飞书共享网关是可选增强，缺了会退回 lark-cli 传输；它的缺失不进“要你处理”的系统依赖清单。"""
    try:
        with open(os.path.join(br.ROOT, "deps.json"), encoding="utf-8") as f: man = json.load(f)
    except (OSError, ValueError): return []
    out = upg.missing_deps(man, br.CFG)
    fs = br.CHANNELS.get(br.channels.FEISHU) or {}
    if fs.get("gateway_fallback") is False:
        out += br.feishu_gateway_missing()   # 主人显式关掉退回时，网关命令不能用就是实打实的功能缺失
    return out


def feishu_gateway_missing():
    """共享飞书网关本身缺什么。只给体检用：这些是可选增强的依赖，不是让主人马上处理的系统依赖。"""
    fs = br.CHANNELS.get(br.channels.FEISHU) or {}
    if not br.FEISHU_ON or br.FAKE_ON or (fs.get("transport") or "gateway") != "gateway": return []
    out = []
    gw = os.path.join(br.ROOT, "channels", br.channels.FEISHU + "_gateway")
    if not br.feishu_gateway_node():
        out.append({"cmd": "node", "why": tasks.tr("deps.node.why"), "install": tasks.tr("deps.node.install")})
    if not br.feishu_gateway_deps_complete(gw):
        path = os.path.join(br.ROOT, "channels", br.channels.FEISHU + "_gateway")
        out.append({"cmd": br.channels.FEISHU + "-gateway-deps", "why": tasks.tr("deps.feishu_gateway.why"), "install": tasks.tr("deps.feishu_gateway.install", path=path)})
    return out


def workflow_problem_lines():
    """当前读不了的项目/缺省工作流（含改法）：启动和后台提醒主人，/status 里一直列着。"""
    if not br.TASKS_ON: return []
    try: return team.workflow_issues(tasks._me(), br.TEAM, br.ROOT, br.CFG)
    except Exception:
        br.log.exception("workflow problems not listed")
        return []


def hook_handle(name, method, headers, body, query):
    """外部推送（#90）：验签、去重、限流，交给盯着这个来源的工作。返回 (状态码, 正文)。正文不回外部内容、不回原因细节。"""
    src = br.WH["sources"].get(name)
    if not src: return 404, "not found"
    per = int(src.get("rate_per_min") or br.WH["rate_per_min"])
    r, x = wh.verify(src, method, headers, body, query, window=int(br.WH["window_s"]))
    if r == "bad":   # 没过验签的不占正常事件的名额；拒收记录也限流，免得被灌满决策日志
        if br.WH_GATE.rate_ok(name + ":bad", per): tasks.decide(T('外部事件拒收'), why=f"{name}：{x}")
        return 401, "rejected"
    if r == "crc": return 200, x
    ok_body, norm_body, why = wh.event_body(src.get("kind", "hmac"), headers, body)
    if not ok_body:   # 验过签但正文收不了：回 400，原因记进决策日志，不带正文；不占正常事件名额
        if br.WH_GATE.rate_ok(name + ":bad", per): tasks.decide(T('外部事件拒收'), why=f"{name}：{why}")
        return 400, "rejected"
    body = norm_body
    if not br.WH_GATE.rate_ok(name, per): return 429, "slow down"
    if not br.WH_GATE.first(f"{name}:{x['delivery']}"): return 200, "duplicate"
    text = body.decode("utf-8", errors="replace")
    hs = wh.hits(br.ROOT, name, text)
    if not hs: tasks.decide(T('外部事件没人盯'), why=T('{0} 投递 {1}', name, x['delivery'])); return 200, "ok"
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
            br.owner_dm(br.channels.owner_default(), T('盯着的工作 {0}（{1}）来了事件，但成员 {2} 已经不在岗，先停了这条。', w['ref'], name, tasks.members.name_of(tasks._me(), w['member']))); return
        idem = f"{tasks.WH_IDEM_PREFIX}{info['delivery']}:{w['id']}"
        if any(x.get("idem") == idem for x in tasks.all_tasks()): return
        if m.get("template") == "评审":   # 9.2：GitHub 的合并请求事件交给评审模块挑（草稿、机器人、不在评的动作跳过，新推送只评增量）
            if tasks._mod("review").fire(tasks._me(), w, m, name, info, body, idem, alert=lambda x: br.owner_dm(br.channels.owner_default(), x)): wh.fired(br.ROOT, w["id"])
            return
        body_t = (T('每次来了要做的：{0}\n', w['note']) if w.get("note") else "") + wh.event_text(name, info, body)
        if m.get("template") == "协调": mm.fire_coord(tasks._me(), m, body_t, w["ref"])
        else:
            o = w.get("origin") or dict(tasks.owner_home(), channel=br.channels.owner_default())   # 缺省形状只有 owner_home 一份，渠道照主人缺省
            t = mm.fire(tasks._me(), m, T('{0} {1} 事件', w['ref'], name), body_t, o, session=w.get("session") or "",
                        extra={"idem": idem, "initiator": tasks.system_initiator("webhook", ref=w["ref"], name=T('外部事件 {0}', name))})
            if not t:   # 开不了工（项目没有主负责人、成员的智能体现在不能用、规则文件装不下……原因在 FireRefusal 里，9.4 第 4 条）：同一条盯着的工作 1 小时内只提醒主人一次
                if time.time() - br.WATCH_NOLEAD.get(w["ref"], 0) > 3600:
                    br.WATCH_NOLEAD[w["ref"]] = time.time()
                    why = getattr(t, "owner_why", "") or getattr(t, "why", "") or tasks.tr("members.no_lead_owner", project=m.get("project") or "")   # 发给主人：对主人说“你”
                    br.owner_dm(br.channels.owner_default(), T('盯着的工作 {0}（{1}）来了事件，但成员 {2} 没开工：{3}', w['ref'], name, tasks.members.display(m), why))
                return
            tasks.decide(T('外部事件交给成员'), task=tasks.ref(t), member=m["name"], why=T('{0}：{1} 投递 {2}', w['ref'], name, info['delivery']))
        wh.fired(br.ROOT, w["id"]); return
    t = tasks.load(w["task"])
    if not t or t["status"] in ("cancelled", "rejected", "expired"):
        wh.set_status(br.ROOT, w["ref"], "stopped")
        br.owner_dm(br.channels.owner_default(), T('盯着的工作 {0}（{1}）来了事件，但接它的任务{2}，先停了这条。要接着盯，换个任务重挂。', w['ref'], name, T('没了') if not t else T('已经') + tasks.ended_label(t['status'])))
        return
    idem = f"{tasks.WH_IDEM_PREFIX}{info['delivery']}:{w['id']}"
    if tasks.inbox_seen(t["id"], idem): return
    # 外部事件只在被它唤醒的这一轮压掉主人身份：任务上记下目标轮次，run_env 只对那一轮把 FCB_OWNER 设成 0；
    # requester.owner 保持原样，后续主人再触发时仍是主人身份（私聊附件、cleanup 等权限不受影响）。
    tasks.inbox_add(t["id"], T('外部事件 {0}（{1}）', name, w['ref']), False, (T('盯着的工作：{0}\n', w['note']) if w.get("note") else "") + wh.event_text(name, info, body), kind="留言", idem=idem)
    if t["status"] in ("done", "failed", "lost", "waiting"):
        t = tasks.update(t["id"], status="approved", ext_owner_turn=(t.get("turn") or 0) + 1)
    elif t["status"] == "approved":
        if not any(tasks.is_human_instruction(x) and not x.get("fetched") for x in tasks.inbox_items(t["id"])):
            t = tasks.update(t["id"], _touch=False, ext_owner_turn=(t.get("turn") or 0) + 1)
    wh.fired(br.ROOT, w["id"])
    tasks.decide(T('外部事件交给任务'), task=tasks.ref(t), why=T('{0}：{1} 投递 {2}', w['ref'], name, info['delivery']))


def watch_command(do, task="", source="", match="", note=""):
    """盯着的工作：add（挂到一个任务上）、stop、list。只在主人私聊里办。返回 (成没成, 说明)。"""
    if do == "list":
        xs = wh.watches(br.ROOT)
        if not xs: return True, T('没有盯着的工作。')
        return True, "\n".join(f"{x['ref']}｜{x['source']}" + (T('｜含“{0}”', x['match']) if x.get("match") else "") + T('｜交给 {0}｜{1}｜来过 {2} 次', tasks.ref(tasks.load(x['task']) or {'id': x['task']}), tasks.present.status_word('trigger', x['status'], tasks.LANG), x.get('fired', 0))
                                for x in xs)
    if do == "stop":
        w = wh.set_status(br.ROOT, task, "stopped")
        return (True, T('{0} 停了。', w['ref'])) if w else (False, T('没有 {0}（--task 写 短名#W编号）', task))
    if source not in br.WH["sources"]: return False, T('没有来源 {0}：现在有 {1}', source, T('、').join(br.WH['sources']) or T('（还没有，用 tasks.py hook --do add 提）'))
    t, cands = tasks.resolve(task)
    if not t: return False, br.ambiguous(task, cands) if len(cands) > 1 else T('没有 {0} 这个任务', task)
    if t["status"] in ("cancelled", "rejected", "expired"): return False, T('{0} 已经{1}', tasks.ref(t), tasks.ended_label(t['status']))
    w = wh.add(br.ROOT, t.get("project") or "w", source, t["id"], match, note, br.OWNER_NAME)
    return True, T('{0} 挂上了：{1} 来了事件', w['ref'], source) + (T('（含“{0}”）', match) if match else "") + T('就交给 {0}，照它原来的权限办。', tasks.ref(t)) + ("" if br.WH.get("listen") else T('注意：webhook.listen 还没配，服务没在收。'))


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
    if br.channels.of(ev).caps.quote_by_id or ev.get("chat_type") != "p2p" or not br.is_owner(ev): return None   # 引用带原消息 ID 的渠道（飞书）不按开头认
    content0 = (ev.get("quoted") or {}).get("content") or ""
    mh = re.match(r"^(?:【([^\s·】]+)|\[([^\s·\]]+))", content0)   # 5.0：成员直达的消息，头是【名字 · 头衔】（英文实例用方括号）
    if mh and not br.HEAD_RE.match(content0):   # 英文实例成员话头和提问头都是方括号：形如 [谁 · 类别 · qN] 的是提问，不当成员话头
        # 按发出时记下的署名和内部标识找那条记录（delivery.by_head），不拿现在的名单去认这个名字：成员改过名、名字给了别人，会对不上人
        hit = tasks.dl.by_head(tk, mh.group(1) or mh.group(2), content0.split("\n", 1)[1] if "\n" in content0 else "")
        if hit: return hit   # 认不出是成员的话头就往下走，别把它吃掉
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
    """设成“对话中”，30 分钟（routing.talk_min）没说话过期；每说一句重新算。name 是主人写的成员名字：只经名字入口找（members.resolve），改掉的名字不认。
    返回错误文字，成了返回空串。"""
    tk = tasks._me()
    k = tasks.members.resolve(tk, name)
    m = tasks.members.get(tk, k) if k else None
    if not m or m.get("status") != "active": return T('没有在岗的成员 {0}', name)
    if g := tasks.members.lead_gate(tk, m.get("repo") or "", m.get("project") or ""): return g
    d = br.talk_load(); d[key] = {"member": k, "ts": now or time.time()}
    br.save(br.TALK_FILE, d); return ""


def talk_touch(key, now=None):
    """对话中的续期：这个聊天正在对话中，就把过期时间往后挪。"""
    d = br.talk_load()
    if key in d: d[key]["ts"] = now or time.time(); br.save(br.TALK_FILE, d)


def talk_clear(key):
    d = br.talk_load()
    if key in d: d.pop(key); br.save(br.TALK_FILE, d)


def member_prefix(ev, public=False):
    """消息开头点了成员（“成员名：”“成员名，帮我看下…”“成员名 帮我看下…”“@成员名”）：返回 (成员的键, 去掉路由前缀的原话, 去掉的前缀)；没点返回 None。
    名字和正文之间是空白、逗号或冒号（中英文）都算，三种都要有正文：只有名字的（“Max：”）不算，名字粘在正文的词上的（成员叫“小明”，“小明天来吗”）没有分隔，也不算。
    这里只管截出候选词；它是不是成员、是谁，只问 members.resolve 和 members.resolve_loose（按名字找人的唯一入口；名字和别名都认，写法差大小写、全半角的也算），不在这里比名字。
    public=True 是同事入口：只认成员现在的名字，不认主人私下起的别名；别名是主人自己的叫法，同事照它喊不直接点进成员。
    用原始内容匹配，不经 plain()：开头的 @ 词不是都能吞，正文其余部分一个字不动。机器人自己的 @ 占位不是主人的话，一起去掉。"""
    raw, tk = (ev.get("content") or "").strip(), tasks._me()
    def who(word):
        k = tasks.members.resolve(tk, word) if not word.startswith("=") else None   # “=键”是命令里按内部标识找人的写法，不当直达前缀；找不到不回落到别人
        k = k or tasks.members.resolve_loose(tk, word)
        m = tasks.members.get(tk, k) if k else None
        if public and m and tasks.members._norm(word) != tasks.members._norm(tasks.members.display(m)): return None
        return k if k and (m or {}).get("status") == "active" else None
    rest = raw
    while (m := re.match(r"^@(\S+)\s*", rest)):
        nm = m.group(1).rstrip(":：,，")
        if (k := who(nm)): return k, rest[m.end():].strip(), "@" + nm
        rest = rest[m.end():]
    m = (re.match(r"^([^\s:：@，,]{1,20})\s*[:：]\s*(\S.*)$", rest, re.S) or re.match(r"^([^\s:：@，,]{1,20})[，,]\s*(\S.*)$", rest, re.S)
         or re.match(r"^([^\s:：@，,]{1,20})\s+(\S.*)$", rest, re.S))   # 冒号，“Max，帮我看下……”的逗号，“Max 帮我看下……”的空白（含全角空格、换行）
    if m and (k := who(m.group(1))): return k, m.group(2).strip(), m.group(0)[:len(m.group(0)) - len(m.group(2))]
    return None


def unknown_member_prefix(ev):
    """主人这句开头是不是“名字：正文”地指向一个没有在岗的成员。返回 (名字, 去掉前缀的正文)；不是返回 None。
    只认冒号这种明确的称呼写法（空白、逗号日常话里歧义太大）；已经是在岗成员、主控、项目短名或别名的不算。"""
    if not br.is_owner(ev): return None
    raw = (ev.get("content") or "").strip()
    m = re.match(r"^([^\s:：@，,]{1,20})\s*[:：]\s*(\S.*)$", raw, re.S)
    if not m: return None
    word, rest = m.group(1), m.group(2).strip()
    if not word or word.startswith("=") or tasks.i18n.canon("layer", word) == "ctrl" or tasks.i18n.canon("deliver_target", word) == "ctrl": return None
    tk = tasks._me()
    k = tasks.members.resolve(tk, word) or tasks.members.resolve_loose(tk, word)
    if k and (tasks.members.get(tk, k) or {}).get("status") == "active": return None
    entries = tasks.members.pload(tk)
    if word in entries or any(word in (p.get("aliases") or []) for p in entries.values() if isinstance(p, dict)): return None
    return word, rest


def member_text(ev, name):
    """直达给 name（键）的原话和去掉的前缀：前缀点的是 name 就去掉前缀，对话中的不去（整句都是原话）。"""
    mp = br.member_prefix(ev)
    if mp and mp[0] == name: return mp[1], mp[2]
    return re.sub(r"^(@_user_\d+\s*)+", "", (ev.get("content") or "").strip()).strip(), ""


def member_info(ev):
    """这条消息交给 members.deliver 的来源描述。主人权限只在主人私聊里成立；发起人是不是主人另记在 initiator，群里也算。"""
    own = br.is_owner(ev)
    channel = br.channels.name_in(ev)
    return {"message_id": ev.get("message_id"), "channel": channel, "chat_id": ev.get("chat_id", ""), "chat_type": ev.get("chat_type", ""),
            "thread_id": ev.get("thread_id"), "root_id": ev.get("root_id"), "key": br.session_key(ev), "sender_id": ev.get("sender_id", ""),
            "sender_name": br.OWNER_NAME if own else br.sender_name(ev.get("sender_id", "")), "owner": own and ev.get("chat_type") == "p2p",
            "initiator": tasks.human_initiator(channel=channel, id=ev.get("sender_id", ""), name=br.OWNER_NAME if own else br.sender_name(ev.get("sender_id", "")),
                                               owner=own, chat_type=ev.get("chat_type", ""), chat_id=ev.get("chat_id", ""), key=br.session_key(ev),
                                               message_id=ev.get("message_id") or ""),
            "feishu_app": ev.get("feishu_app") or "",
            "files": ev.get("files") or [], "file_notes": list(ev.get("file_notes") or [])}   # 附件没取到、超了上限的说明：跟 files 一起走，deliver 写进原话下面


CC_OWNER_MEMBER = T('主人→成员')


class ControllerNote(str):
    """写给主控的命令写法类拒收（命令怎么改：--to、--need、--title 怎么写、挂哪件根的候选）：只进主控的重写提示，不拼进给人的回复。
    说得出转交给谁没成、为什么的说明不进这一类（照旧拼进回复）：主人看得到是哪件没办成、怎么回事。
    是 str：照旧当文字拼回执、记决策日志；收尾的地方（with_retry、handover 没有 errs 可写时）按 internal 认出来不外露。"""
    internal = True


class DualNote(tasks.TurnReceipt):
    """转交没成一类两头话不一样的失败：退回重写给主控看的（text，带 tasks.py 命令行，主控照着改）和给主人看的（owner_text，只说原因和主人能做的事）分开带。
    str() 是主控版：重写提示、决策日志照旧；收尾拼给主人的话（with_retry 的 sticky、handover 没 errs 可写时的直拼）要用 owner_text。"""
    def __init__(self, text, owner_text, reason="handoff_failed"):
        super().__init__(text, reason=reason, ok=False)
        self.owner_text = str(owner_text)


class OwnerMustSee(tasks.TurnReceipt):
    """实例状态写坏一类、主人必须当场看到的失败：退回重写救不了，重试层只能原样带出（with_retry 认 fatal）。"""
    fatal = True

    def __init__(self, text, reason="owner_must_see"):
        super().__init__(text, reason=reason, ok=False)


def sentence(text):
    """服务回执补句读：消息本身已经是完整句子就不再加句号。"""
    return text if str(text).endswith(("。", ".", "！", "!", "？", "?")) else str(text) + T('。')


def member_turn(ev, name):
    """消息路由到了成员（name 是键）：服务直接送，不进主控队列。送进在跑的任务、接着对话任务这两种只给那条消息加表情回应（连着说话不刷屏）；
    起了新一轮（告诉任务编号）、这条送过了、没送到（成员退场、项目没负责人，叫醒主控说明）才回文字；渠道不能加表情回应时也回文字。"""
    br.TL.feishu_app = ev.get("feishu_app") or ""
    try: br.channels.of(ev).save_files(ev)
    except Exception: br.log.exception("save files failed")
    text, removed = br.member_text(ev, name)
    shown = tasks.members.name_of(tasks._me(), name)
    if not text and not ev.get("files"):
        return br.reply(ev, T('要对 {0} 说什么？写在名字后面。', shown), br.in_topic(ev))
    if removed: tasks.decide(T('直达去前缀'), member=name, why=T('去掉了“{0}”，其余原样', removed.strip()))
    meta, info = {}, br.member_info(ev)
    try: st, t, msg = tasks.members.deliver(tasks._me(), name, text, info, meta=meta)
    except Exception as e:
        br.log.exception("member deliver failed"); st, t, msg = "error", None, tasks.tr("error.internal_short")
    if st in ("answered", "held", "decide"):
        if st == "held": br.cc_note(name, CC_OWNER_MEMBER, text)
        return br.reply(ev, msg, br.in_topic(ev))
    if st in ("inbox", "resumed", "fired", "dup"):
        if br.is_owner(ev) and ev.get("chat_type") == "p2p" and br.talk_get(br.session_key(ev)) == name: br.talk_touch(br.session_key(ev))   # 说一句续一次
        br.cc_note(shown, CC_OWNER_MEMBER, text)
        if st in ("inbox", "resumed") and br.delivered_mark(ev):
            if meta.get("budget_adjusted") or meta.get("recorded") or meta.get("held_target"): return br.reply(ev, sentence(msg), br.in_topic(ev))   # 表情照加；钱变了、在跑的那一轮记到了哪件需求也补一条文字（约定 2.8 的 G 行）；显式写进停工任务必发文字提醒
            if meta.get("record_note") and info.get("owner"):
                br.owner_post(info.get("channel"), meta["record_note"], key=f"needrec-{ev.get('message_id')}-{(t or {}).get('id')}")   # 排队中的连续几句不重复回“已送到”；归属记录作为服务通知另发，主人仍知道记到了哪
            return None
        return br.reply(ev, sentence(msg), br.in_topic(ev))
    tasks.decide(T('直达没送到'), member=name, why=msg)
    br.enqueue(br.session_key(ev), dict(ev, no_route=True, content=T('[服务] 这句原本要直达 {0}，没送到：{1}。\n{2}', shown, msg, ev.get('content') or '')))


OWNER_HINT_COOLDOWN = 3600   # “认不出你是主人”的提示同一个会话最多一小时一句，别刷屏


def feishu_owner_unrecognized_hint(ev, app):
    """主人私聊成员机器人、但服务查不到主人在这个应用下的编号时，会被当成同事——回一句提示怎么配。
    认不出主人和陌生人本来分不开，所以这句陌生人也可能看到：不重复发、不带内部信息，可以接受。"""
    try:
        ent = br.feishu_app_entry(app)
        if str(ent.get("owner_open_id") or ""): return   # 配了编号还认不出，那是真的陌生人，不提示
        if br.feishu_owner_open_id(app, lookup=False): return   # 缓存里查到了还认不出，同理
        key = br.session_key(ev)
        now = time.time()
        hints = getattr(br, "feishu_owner_hinted", None)
        if hints is None: hints = br.feishu_owner_hinted = {}
        if now - float(hints.get(key) or 0) < OWNER_HINT_COOLDOWN: return
        hints[key] = now
        while len(hints) > 200: hints.pop(next(iter(hints)))
        br.reply(ev, tasks.tr("chat.owner_unrecognized_member_bot"), br.in_topic(ev), key="ownerhint")
    except Exception: br.log.exception("owner unrecognized hint failed")


def feishu_bound_member(ev):
    """这条飞书事件落在哪个成员自己的机器人应用上：主应用/没写应用不给成员；次要应用按成员档案的 feishu_app 反查在岗成员。
    私聊只有主人本人直达成员；非主人私聊成员机器人和非主人私聊主机器人走同一套主控规则。"""
    if br.channels.name_in(ev) != br.channels.FEISHU: return ""
    app = str(ev.get("feishu_app") or "")
    if not app or app == br.feishu_gateway_default_app(): return ""
    member = tasks.members.feishu_app_member(tasks._me(), app)
    if member and ev.get("chat_type") == "p2p" and not br.is_owner(ev):
        br.feishu_owner_unrecognized_hint(ev, app)
        return ""
    return member


def feishu_unbound_bot_mention(ev):
    """群里 @ 的是本实例一个没绑成员的次要机器人时返回这个应用名；认不出、已绑成员、主应用都返回空串。"""
    if br.channels.name_in(ev) != br.channels.FEISHU or ev.get("chat_type") == "p2p": return ""
    app = str(ev.get("feishu_app") or "")
    if not app or app == br.feishu_gateway_default_app() or tasks.members.feishu_app_member(tasks._me(), app): return ""
    bot = br.feishu_app_bot_id(app)
    if not bot: return ""
    return app if any((m or {}).get("id") == bot for m in (ev.get("mentions") or [])) else ""


def feishu_mentioned_app(ev):
    """群消息第一个 @ 到的是本实例哪个飞书机器人，返回应用名；没 @ 到本实例机器人返回空串。次要应用要在 config 的 apps 里写 bot_open_id 才能分清。"""
    if br.channels.name_in(ev) != br.channels.FEISHU or ev.get("chat_type") == "p2p": return ""
    ids = [(m or {}).get("id") for m in (ev.get("mentions") or []) if isinstance(m, dict)]
    if not ids: return ""
    entries = ((br.CHANNELS.get(br.channels.FEISHU) or {}).get("apps") or [])
    if isinstance(entries, dict): entries = [entries]
    pairs = [(str(x.get("name") or ""), str(x.get("bot_open_id") or "")) for x in entries if isinstance(x, dict)]
    main = br.feishu_gateway_default_app()
    pairs.append((main, br.BOT_OPEN_ID))
    for mid in ids:
        for name, bot in pairs:
            if name and bot and mid == bot: return name
    return ""


def route(ev):
    """一条人发的消息交给谁：引用回复和编号回复直接回给发送方；成员自己的飞书机器人、成员名开头、对话中、绑定的群直达成员（5.0）；其余主控。"""
    if ev.get("no_route"): return None
    text, key = br.plain(ev), br.session_key(ev)
    br.owner_welcome(ev)   # 第一次私聊的固定欢迎在入口分发处发；欢迎不改写这句的去向
    if text.startswith("/"): return None
    if ev.get("proto_member"): return ("member", ev["proto_member"])   # YCP bot.chat.send 直投成员/项目负责人
    if ev.get("proto_target") == "coordinator": return None   # YCP bot.chat.send 发给主控
    if bm := br.feishu_bound_member(ev): return ("member", bm)   # 主人私聊成员自己的机器人、在群里 @它：等同直接对这个成员说
    if br.FOLLOW_RE.match(text) and not br.member_prefix(ev): return None   # 点了成员的（“成员名：订单号#123 …”这种外部编号紧贴前缀的也算）成员名前缀先认，不让开头的编号形状把它抢给主控（主幕僚裁定，MR3 复审后 1）；解析得到的句中编号由下面的 mid_task 接
    rec = br.quoted_rec(ev)
    if rec and br.can_answer(ev, rec): return ("answer", rec["id"])   # 别人引用回复审批请求：不算回答，按普通消息交给主控
    m = re.match(r"^(\S+\.q\d+)\s+\S", text)
    rec = tasks.dl.by_qid(tasks._me(), m.group(1)) if m else None
    if rec and rec["status"] == "open" and br.can_answer(ev, rec): return ("answer", rec["id"])
    b = br.bindings.get(ev.get("chat_id", ""))
    if b and ev.get("chat_type") != "p2p":   # 绑定的群：收件人是这个项目的主负责人，不带主人身份（member_info 里群消息不算主人私聊）
        lead = tasks.members.lead_of(tasks._me(), b)
        return ("member", lead["name"]) if lead else None
    if ev.get("chat_type") == "p2p" and not br.is_owner(ev) and (mp := br.member_prefix(ev, public=True)):
        # 同事私聊里叫成员现在的名字也直达；别名是主人自己的叫法。只问进度的不能替主人答、也不许为它新起一轮，照旧交主控。
        if not tasks.pure_question(mp[1]): return ("member", mp[0])
    if br.is_owner(ev):
        m = re.match(r"^\s*([\w.-]+)\s*[:：]", text)
        if m and m.group(1) == "主控": br.talk_clear(key); return None   # “主控：”跳出对话中，这句给主控
        if br.mid_task(ev, text): return None   # 句中点名的 短名#N 在本实例里解析得到才先按任务走：优先于成员名前缀和 /talk 的当前根（裁定 7、MR3 复审后 1）；解析不到的是普通文字，照旧送成员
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
    """这条消息是主人在自己的私聊里发的，而且会话键就是这个私聊的会话。p2p:<主人 open_id> 是服务替主人飞书私聊用的键（问渠道对象的 owner_session_key）。"""
    if not br.is_owner(ev) or ev.get("chat_type") != "p2p": return False
    return (key or "") in {br.session_key(ev), br.channels.of(ev).owner_session_key()}


def session_key_private(key):
    """会话键是不是私聊：渠道和渠道前缀问登记表的能力表，不认写死的飞书写法（企微是 wx:p2p:、假 IM 是 fake:p2p:）。"""
    _name, parts = br.channels.key_parts(key or "")   # 只读登记表的能力表，认不出的键分段是它自己，不抛
    return bool(parts and parts[0] == "p2p")


def answer(ev, rid):
    """人对某条投递的回复：原样进发送方任务的收件箱（不经主控，不花 token）；发送方是会话的，排进那个会话。记下了才标已回。"""
    tk = tasks._me()
    cur = tasks.dl.find(tk, rid)
    if not cur or not br.can_answer(ev, cur): return
    who, text, fr = br.sender_name(ev.get("sender_id", "")), br.plain(ev), cur["from"]
    retry = T('这句没记下来，你再回一次。')
    idem = f"im-{ev['message_id']}" if ev.get("message_id") else None
    if fr.get("type") == "member":   # 5.0：成员发出的消息被引用回复：原话（不加“回复 xxx：”）送回那个成员，成员已退场、任务已结束也能起新一轮
        try: br.channels.of(ev).save_files(ev)
        except Exception: br.log.exception("save files failed")
        txt, _ = br.member_text(ev, "")
        shown = tasks.members.name_of(tk, fr["member"])   # 记录里存的是键
        meta = {}
        try: st, t2, msg = tasks.members.deliver(tk, fr["member"], txt, br.member_info(ev), task=fr.get("tid"), meta=meta)
        except Exception:
            br.log.exception("answer to member %s not delivered", fr.get("member"))
            br.reply(ev, retry, br.in_topic(ev)); return
        if st == "answered": return br.reply(ev, msg, br.in_topic(ev))   # 只是在问：回答进度，原来的问题保持待答
        if st in ("inbox", "resumed", "fired", "dup", "held"):
            tasks.dl.answered(tk, rid); br.cc_note(shown, CC_OWNER_MEMBER, txt)
            if st in ("inbox", "resumed") and br.delivered_mark(ev):
                if meta.get("budget_adjusted") or meta.get("held_target"): return br.reply(ev, sentence(msg), br.in_topic(ev))   # 钱变了、话记进了停工任务：表情照加，文字也要发（提醒复工）
                return None   # 同直达：送到了只加表情回应
            return br.reply(ev, sentence(msg), br.in_topic(ev))
        tasks.decide(T('直达没送到'), member=fr["member"], why=msg)
        return br.enqueue(br.session_key(ev), dict(ev, no_route=True, content=T('[服务] 这句是引用 {0} 的消息回的，没送到：{1}。\n{2}', shown, msg, ev.get('content') or '')))
    if not fr.get("task"):   # 会话发的请求：这次答复新建一条投递（bridge 签名），落盘了才把原请求标成已回；出错照投递的规矩重送
        # 主人身份只给一种：请求是主人自己的私聊会话发的（bridge 写的，签名对得上），又在同一个私聊里答复。别的会话只收答复文字
        me = {"type": "im", "ref": '答复:{0}:{1}'.format(tasks.dl.head(cur), ev.get('message_id')), "label": who, "key": fr.get("key") or br.session_key(ev),
              "owner": tasks.dl.signed(cur) and br.own_private(ev, fr.get("key")), "hop": 0}
        im = {k: ev[k] for k in ("channel", "chat_id", "chat_type", "message_id", "sender_id", "thread_id", "root_id", "content", "create_time") if ev.get(k)}
        try:
            tasks.dl.submit(tk, me, "主控", "留言",
                            T('{0} 回复了你的 {1}：{2}', who, tasks.dl.head(cur), text), None, False, {"im": im, "auto": True, "idem": idem or f"im-{time.time()}"})
        except Exception:
            br.log.exception("answer to delivery %s not recorded", rid)
            br.reply(ev, retry, br.in_topic(ev)); return
        tasks.dl.answered(tk, rid)
        br.reply(ev, T('转过去了。'), br.in_topic(ev)); return
    t = tasks.load(fr["task"])
    reply_head = T('回复 ') + tasks.dl.head(cur) + T('：')
    if br.is_owner(ev):
        intent = tasks.owner_intent(text)
        if tasks.owner_asks_progress(text, t):   # 只认问进度的；问内容、问历史的照下面送成员
            return br.reply(ev, tasks.owner_progress_text(t), br.in_topic(ev))   # 只回答；原问题保持待答，不写字、不续钱
        if intent == tasks.intent_hold():
            try: tasks.inbox_add(t["id"], who, True, f"{reply_head}{text}", idem=idem, cls=tasks.NEED_CLS, initiator=br.member_info(ev).get("initiator"))
            except Exception:
                br.log.exception("hold answer not in inbox")
                br.reply(ev, retry, br.in_topic(ev)); return
            tasks.update(t["id"], _touch=False, hop=0)   # 记下，但不让它继续跑
            tasks.dl.answered(tk, rid)
            return br.reply(ev, tasks.tr("owner.hold", ref=tasks.ref(t)), br.in_topic(ev))
    adjusted = []
    try:   # 先写收件箱，写成了再标已回；同一条消息再来一次不重复写
        n = next((x["n"] for x in tasks.inbox_items(t["id"]) if idem and x.get("idem") == idem), None)
        if n is None:
            n = tasks.inbox_add(t["id"], who, br.is_owner(ev), f"{reply_head}{text}", idem=idem, budget_out=adjusted, budget_text=text, cls=tasks.NEED_CLS if br.is_owner(ev) else "", initiator=br.member_info(ev).get("initiator"))
    except Exception:
        br.log.exception("answer to delivery %s not in inbox", rid)
        br.reply(ev, retry, br.in_topic(ev)); return
    tasks.update(t["id"], _touch=False, hop=0)   # 人回话了，这条链重新数
    held = tasks.is_held(t)   # 停工中：答复记进收件箱，不改状态、不叫醒（复工只认 /resume）
    if t["status"] == "waiting" and not held: tasks.update(t["id"], status="approved")
    tasks.dl.answered(tk, rid)
    st, rf = t["status"], tasks.ref(t)
    base = (tasks.tr("task.answer.held", ref=rf, n=n) if held else
            T('交给 {0} 了（i{1}）。', rf, n) if st in tasks.ACTIVE else
            T('记进 {0} 的收件箱了（i{1}），但它已经{2}，不会自己看。要它接着干，发 {3} 加你的话。', rf, n, tasks.ended_label(st), rf))
    note = tasks.budget_adjust_text(adjusted[-1], rf) if adjusted else ""
    br.reply(ev, base + (("\n" + note) if note else ""), br.in_topic(ev))


def handoff_target(tk, to, proj, to_owner=False):
    """handoff 的对象解析成在岗成员。返回 (成员, 归一后的项目短名, 错误原因)；对象是成员时项目短名原样带回。
    对象本身不存在（或项目还没有能接的主负责人）时，错误原因留给执行那一层报：命令先进这一轮，退回重写的热修路径才走得到。
    to_owner：错误原因是说给主人听的——写主人能做的事，不写主控的 tasks.py 命令行。"""
    if to:
        m = tasks.members.by_name(tk, to)
        if not m or m.get("status") != "active": return None, proj, tasks.members.missing(tk, to)
        return m, proj, ""
    if proj not in br.projects() and ("/" in proj or proj.startswith("~")):   # 还没有任务的仓库：写路径
        repo, e = tasks.check_repo(proj)
        if e: return None, proj, e
        proj = tasks.members.proj_of(tk, repo)
    m = tasks.members.lead_of(tk, proj, tasks.members.repo_of_project(tk, proj))
    if not m and proj not in tasks.members.all_projects(tk): return None, proj, T('没有项目 {0}，有：{1}；写项目短名，或仓库路径', proj, T('、').join(tasks.members.all_projects(tk)) or T('（还没有）'))   # 写错的项目名不说成“没有负责人”
    if not m and (g := tasks.members.lead_gate(tk, tasks.members.repo_of_project(tk, proj), proj, to_owner=to_owner)): return None, proj, g
    if not m or m.get("status") != "active": return None, proj, T('没有项目 {0}', proj)
    return m, proj, ""


def owner_words_of(ev, of):
    """handoff --of：主控点明这件活回应主人的哪几句（消息号，逗号分开）。只认这个会话记事里主人说、还没记到别的需求上的话，
    原文由服务按消息号从记事里取，不抄模型写的字。记事里找不到的看会话留下的“还没接住”的那几句（那一轮没跑成、会话换了，前文里读不到）；
    撤回了的不算。返回 ([(消息号, 原文)…], 拒收原因)。"""
    ids = [x.strip() for x in re.split(r"[,，\s]+", str(of or "")) if x.strip()]
    if not ids: return [], T('--of 要写主人那句话的消息号')
    log = {x.get("id"): x for x in br.session_log(br.session_key(ev))}
    for x in br.missed_rows(br.session_key(ev)):
        if x.get("id") and x.get("id") not in br.RECALLED: log.setdefault(x.get("id"), x)
    out = []
    for i in dict.fromkeys(ids):
        row = log.get(i)
        if not row: return [], T('--of {0}：这个会话没记下这条消息（只认主控在这个会话里看过的）', i)
        if not row.get("owner"): return [], T('--of {0}：这句不是主人说的', i)
        if i != ev.get("message_id") and tasks.words_attributed(i): return [], T('--of {0}：这句已经记到别的需求上了', i)
        out.append((i, row.get("text") or ""))
    return out, ""


def turn_source(ev, owner_mids=()):
    """这一轮办的事的来由：服务给主控看过的消息原文（前文、被引用的那条、叫起这一轮的这一条），从会话记事按消息号取，不靠模型转述。
    从上一次转交记过来由的那条之后取到这一条；--of 点了别的话时，叫起这一轮的那句主人话不进来由（它不是这件活的原话）。
    记完把记号挪到这一条：同一个会话后面才说的话进不了前面派出去的活。撤回了的不算（session_log 取出来时已经剔掉）。返回 [{mid, uid, who, owner, ts, text}]。"""
    key, log, trig = br.session_key(ev), br.session_log(br.session_key(ev)), ev.get("message_id")
    with br.lock: mark = (br.sessions.get(key) or {}).get("src_mark")
    i = next((k for k, x in enumerate(log) if mark and x.get("id") == mark), -1)
    window = 3600 * br.CTX["p2p_window_h" if ev.get("chat_type") == "p2p" else "group_window_h"]
    now = time.time()

    def keep(x):
        if not isinstance(x.get("ts"), (int, float)) or now - x["ts"] > window: return False
        return x.get("id") != trig or not x.get("owner") or not owner_mids or trig in owner_mids
    rows = [x for x in log[i + 1:] if keep(x)][-br.SOURCE_MAX:]
    with br.lock:
        s = br.sessions.get(key)
        if s is not None and trig: s["src_mark"] = trig; br.save(br.SESS_FILE, br.sessions)
    return [dict(mid=x.get("id") or "", uid=x.get("uid") or "", who=x.get("name") or "", owner=bool(x.get("owner")), ts=x.get("ts"), text=x.get("text") or "") for x in rows]


def note_source(ev, t, named=()):
    """转交办成了：把这一轮的来由记到这件活所在的需求根上（主人原话之外的那几条群消息原文，原件包里印出来由一节）；
    --of 点了好几句时，第二句起接着记成主人原话。记不上不拦转交（来由是视图的料，不是状态的存放处）。"""
    try:
        root = tasks.root_task(t) if t else None
        if not root or not tasks.is_need_root(root): return
        ini = tasks.clean_initiator(br.member_info(ev).get("initiator"))
        for mid2, txt in list(named)[1:]:
            root = tasks.append_need_origin(root, txt, {"channel": ev.get("channel"), "chat_id": ev.get("chat_id"), "message_id": mid2}, f"hand-{mid2}-{(t or {}).get('member') or 'x'}", initiator=ini) or root   # 接住写回的根：下面记来由要带着刚追加的原话，拿旧根写会把 o2 盖掉
        rows = br.turn_source(ev, [m for m, _x in named] if named else ())
        if len(rows) == 1 and rows[0].get("mid") == ev.get("message_id") and not named: return   # 就主人这一句（已经记成原话 o1）：不重复记来由
        if rows: tasks.append_need_source(root, rows)
    except Exception: br.log.exception("need source not recorded")


def _handed_status_text(t):
    """群聊 handoff 回执里写任务现在的真实状态：停工中、等批、等的原因或闸门说明，其余空。"""
    if not isinstance(t, dict) or not t: return ""
    if tasks.is_held(t): return tasks.tr("handoff.status.held")
    st = t.get("status")
    if st == "pending": return tasks.LABEL.get("pending") or tasks.present.status_word("task", "pending", tasks.LANG)
    if st == "approved" and t.get("wait_why"): return tasks.disp_wait_why(t["wait_why"])
    return tasks.gate_text(t, True) or ""


def handover(ev, result, errs=None):
    """主控交的 handoff --to 成员名（或 --project 项目，等于该项目主负责人）：主人这条消息的原话直达那个成员（带主人身份，一个字不改），
    标准输入是可选的协调留言（不超过 300 字，kind=留言、署名主控、不带主人身份）。这一轮没有主人的消息（投递叫醒的、命令行的）只送留言。
    --to 写的名字只经名字入口找（members.by_name）：写错、写了改掉的名字都送不到，退回的话里列在岗的名字。errs 给了就把没成的写进去，不给就留在回复里，不悄悄删。"""
    result, recs = team.rec_take(result or "", {"handoff"})
    bad, tk, budget_notes, noted = [], tasks._me(), [], False
    speaker_ini = tasks.clean_initiator(br.member_info(ev).get("initiator"))
    all_ts = tasks.all_tasks()
    gby = {x.get("id"): x for x in all_ts if isinstance(x, dict)}
    is_group = ev.get("chat_type") == "group"
    seen_g = [x for x in all_ts if br.group_visible_task(x, ev, pool=all_ts, by_id=gby)] if is_group else None
    root_pool = seen_g if is_group else all_ts
    round_accept = (lambda x, ini=speaker_ini: tasks.round_open_to(x, ini, pool=all_ts, by_id=gby)) if speaker_ini else None
    def refuse(text): bad.append(ControllerNote(text))   # 只有命令写法类的拒收（--to、--need、--title 怎么写、挂哪件根的候选）只写给主控；说得出“转交给谁没成、原因”的照旧是给人的，走 bad.append
    if not recs: return result
    for r in recs:
        to, proj, memo = (r.get("to") or "").strip(), (r.get("project") or "").strip(), (r.get("text") or "").strip()
        goal_title, need_ref = (r.get("title") or "").strip(), (r.get("need") or "").strip()
        what = (tasks.members.name_of(tk, tasks.members.locate(tk, to)) if to.startswith("=") else to) or proj or T('（没写对象）')   # 收件格里成员引用存的是 =键（#283）：话里写它现在的名字
        if not to and not proj: refuse(T('转交没成：要写 --to 成员名，或 --project 项目')); continue
        if broken := tasks.members.projects_dispatch_problem(tk): bad.append(br.OwnerMustSee(tasks.tr("handoff.failed", what=what, why=broken), reason="projects_corrupt")); continue   # 文件坏着：先不建任何东西，原因当场给主人
        if (ump := br.unknown_member_prefix(ev)) and not r.get("not-name") and (not to or to.strip().casefold() != ump[0].casefold()):
            word = ump[0]   # 点的就是这个不存在的名字时照原来的“没有这个人”报；拦的是没问主人就改交别人
            refuse(tasks.tr("tree.unknown_member.receipt", name=word, missing=tasks.members.missing(tk, word)))
            continue
        if len(memo) > br.MEMO_MAX: bad.append(T('转交 {0} 没成：协调留言 {1} 字，超过 {2} 字。留言只补背景，不转述主人的话；主人的原话服务自己带，重写短一点再交', what, len(memo), br.MEMO_MAX)); continue
        m, proj, target_err = br.handoff_target(tk, to, proj)   # 主控版进重写提示：带 tasks.py 命令，主控照着改
        if target_err:
            owner_err = br.handoff_target(tk, to, proj, to_owner=True)[2]   # 主人版（没有命令行、说主人能做的事）：两头不一样才包 DualNote，一样的照原样
            err = T('转交 {0} 没成：{1}', what, target_err)
            bad.append(br.DualNote(err, T('转交 {0} 没成：{1}', what, owner_err)) if owner_err != target_err else err)
            continue
        if need_ref and need_ref != "new" and goal_title:
            refuse(tasks.tr("tree.handoff.title_with_need", what=what)); continue
        mid = ev.get("message_id")
        has_owner_words = bool(mid and not ev.get("deliver") and not ev.get("no_handover") and (ev.get("content") or "").strip())
        if has_owner_words:   # 服务自己发起的转交没有主人原话，不建需求根，也不要求标题
            just_asking = tasks.pure_question(br.member_text(ev, m["name"])[0])   # 单纯问进度排在归属之前（约定 4.5 第 2 句）：不建根、不建任务，也就不查 --need 和标题；下面 deliver 照树答
            new_root = not just_asking and (need_ref == "new" or (not need_ref and not tasks.members._chat_target(tk, m["name"], accept=round_accept, pool=all_ts)))
            if new_root and not goal_title:
                refuse(tasks.tr("tree.handoff.title_missing", what=what)); continue
            existing_roots = tasks.member_need_roots(m["name"], pool=root_pool)
            if existing_roots and not need_ref and not just_asking:
                if has_owner_words and not noted: noted = True; br.note_need_missing(br.session_key(ev), m["name"], (ev.get("content") or "").strip(), r.get("of"))   # 重写的那几轮收件格没有主人原话、拦不到，在这里拒：同样记一次被拒（一批只记一次）
                cand = T('、').join(tasks.ref(x) + " " + tasks.node_title(x) for x in existing_roots[:5])
                refuse(tasks.tr("tree.handoff.need_required", what=what, member=shown if (shown := tasks.members.display(m)) else m["name"], candidates=cand)); continue
        name, idem0 = m["name"], r.get("idem") or ev.get("idem") or mid
        memo_h = hashlib.sha256(memo.encode()).hexdigest()[:12]
        hand_key = (idem0, name, memo_h)
        if (idem0 or "") and hand_key in br.HANDED: continue   # 同一轮重送同一条转交：转过的不再转；留言内容不同是另一条
        shown = tasks.members.display(m)
        info, t2 = br.member_info(ev), None
        if has_owner_words:   # 有主人这一条消息：原话直达
            named = []
            if r.get("of"):   # 主控点明这件活回应主人的哪几句：原话按消息号从会话记事取（服务取，不抄模型的字）；触发这一轮的那条不再自动算
                named, of_why = br.owner_words_of(ev, r.get("of"))
                if of_why: refuse(T('转交 {0} 没成：{1}', what, of_why)); continue
                info = dict(info, message_id=named[0][0])
            elif not just_asking and not ev.get("handover_text") and br.is_owner(ev) and (waiting := br.missed_words(br.session_key(ev), mid)):
                # 这个会话里有主人的话还没被接住（说它那一轮主控没跑成）：服务不猜这件活回应的是哪一句。拒收，列出编号和开头让主控挑，这一轮重试
                refuse(tasks.tr("handoff.of_required", what=what, owner=br.OWNER_NAME, mid=mid, rows="\n".join(br.missed_lines(waiting, 60))))
                continue
            text, removed = br.member_text(ev, name)
            if ev.get("handover_text"): text, removed = str(ev.get("handover_text") or ""), ""   # 服务改交主控的：need.origin 里存下的主人原话逐字带，不带服务说明行
            if named: text, removed = named[0][1], ""
            if removed: tasks.decide(T('直达去前缀'), member=name, why=T('去掉了“{0}”，其余原样', removed.strip()))
            if not text.strip(): bad.append(T('转交 {0} 没成：这条消息没有内容可转', what)); continue
            if goal_title and not just_asking and (bad_title := tasks.check_title(goal_title, text)):
                refuse(tasks.tr("tree.handoff.title_bad", what=what, why=tasks.title_error(bad_title))); continue
            need_pool = seen_g if is_group else None
            if need_ref and need_ref != "new" and is_group:
                denied = br.group_ref_denied(need_ref, ev, seen_g, all_ts, gby)
                if denied: bad.append(T('转交 {0} 没成：{1}', what, denied)); continue
            if need_ref and need_ref != "new" and not just_asking:   # --need 引用写错是命令写法问题：只进主控的重写提示，不写进给主人的回复
                need_root, need_why = tasks.need_root_ref(need_ref, m.get("repo") or "", pool=need_pool)
                if not need_root:
                    if tasks.tr("tree.need.not_root", ref="") in need_why:
                        pool0 = seen_g if is_group else all_ts
                        hit, _ = tasks.resolve(need_ref, pool0)
                        r0 = tasks.root_task(hit, pool0, gby) if hit else None
                        if r0 and r0.get("status") != "closed" and (r0.get("repo") or "") == (m.get("repo") or "") and any(x.get("id") == r0.get("id") for x in pool0):
                            need_why += T('（{0}）', tasks.tr('tree.progress.in_tree') + tasks.ref(r0))
                    refuse(T('转交 {0} 没成：{1}', what, need_why)); continue
            meta = {}
            try: st, t2, msg = tasks.members.deliver(tk, name, text, info, idem=f"hand-{named[0][0] if named else mid}-{name}", meta=meta, need="" if just_asking else need_ref, goal_title=goal_title, handoff=True, need_pool=need_pool)
            except Exception as e: br.log.exception("handoff deliver failed"); bad.append(br.internal_error(ev, "handoff")); continue
            if st not in ("inbox", "resumed", "fired", "dup", "answered", "held"): bad.append(T('转交 {0} 没成：{1}', what, msg)); continue
            if st == "answered": budget_notes.append(msg); continue   # 单纯问进度（约定 4.5 第 2 句）：不建根、不建任务，进度答回给主人，不往下发
            if meta.get("budget_note"): budget_notes.append(meta["budget_note"])
            tasks.decide("转交", to=name, why=T('原话直达（{0}）：{1}', st, text[:80]))
            if st != "dup": br.note_source(ev, t2, named)   # 办成了：这一轮的来由（服务给主控看过的群消息原文）记到这件活的需求根上
            if t2 is not None and st in ("inbox", "resumed", "fired", "dup", "held"):
                det_ref = ""
                if is_group and not br.private_origin_task(t2):
                    ch, cid = ev.get("channel") or "", ev.get("chat_id") or tasks.origin_chat_id(ev)   # 任务 t2 和所在根都在本群
                    if tasks.same_group_task(t2, ch, cid, pool=all_ts, by_id=gby): det_ref = tasks.ref(t2)
                names = [w for w in dict.fromkeys([m.get("name"), tasks.members.display(m), *tasks.members.aliases_of(m)]) if w]
                rows = ev.setdefault("handed_detail", [])
                if not any((x.get("key"), x.get("ref")) == (name, det_ref) for x in rows):
                    rows.append({"member": shown, "key": name, "names": names, "ref": det_ref, "status_text": br._handed_status_text(t2)})
            br.cc_note(shown, T('主控转交'), text)
        if memo:   # 协调留言：署名主控，不带主人身份，是材料不是指令
            try: st2, t3, msg2 = tasks.members.deliver(tk, name, memo, dict(info, owner=False, message_id="", files=[]), kind="留言", who="主控", wake=t2 is None, task=(t2 or {}).get("id"), idem=f"memo-{mid or idem0 or time.time()}-{name}-{memo_h}", goal_title=goal_title, handoff=True)
            except Exception as e: br.log.exception("handoff memo failed"); bad.append(br.internal_error(ev, "handoff")); continue
            if st2 not in ("inbox", "resumed", "fired", "dup", "boxed"): bad.append(T('转交 {0} 没成：{1}', what, msg2)); continue
            br.cc_note(shown, T('主控留言'), memo)
        elif t2 is None:
            bad.append(T('转交 {0} 没成：这一轮没有{1}的消息可转，只能写协调留言（标准输入）', what, br.owner_as(False))); continue
        if idem0: br.HANDED.add(hand_key)
        if "handed" in ev: ev["handed"].add(name)
        if need_ref and "handed_need" in ev: ev["handed_need"].add(name)   # 约定 4.5 第 18 句只认 --need 的待归属转交；普通首派不补归属行
    if budget_notes: result += "\n" + "\n".join(dict.fromkeys(budget_notes))
    if errs is not None: errs.extend(bad)
    else:
        if any(getattr(x, "internal", False) for x in bad): br.log.info("handoff refusal not shown (no retry prompt): %s", " | ".join(str(x) for x in bad)[:300])
        shown = [x for x in bad if not getattr(x, "internal", False)]
        if shown: result += "\n\n" + "\n".join(T('（') + tasks.sentence_body(str(getattr(x, "owner_text", str(x)))) + T('。') + T('）') for x in shown)   # 两头话不一样的用主人版
    return result.strip()


def handed_line(ev):
    """主控这一轮真把主人的话转交给了谁（约定 4.5 第 18 句）：办成以后回复末尾多的一行“已交给 X”。不带“记到 短名#R oN”
    （主幕僚裁定，MR3 作者第一轮后 2：主人看不懂、也用不上；直达回执那行照旧）。没有转交成的返回空串。"""
    tk = tasks._me()
    names = [tasks.members.name_of(tk, x) or x for x in sorted(ev.get("handed") or ())]
    return tasks.tr("tree.handoff.given", member=T('、').join(names)) if names else ""


def need_fallback(ev, name, of=""):
    """转交没写 --need 被拒两次，主控还是没定这句属于哪件需求（约定 2.8 硬的第 3 条；主幕僚裁定，MR3 合入盲验收后 5：只拒一次不算）：
    服务按新根办——主人的原话交给这一轮转交点名的成员，建一件新根（标题空）加它下面排队的一轮，X 手上有活也一样。回主人一句怎么挪。
    写口还是 deliver 那几处，不另开。of：被拒的转交写了 --of（它指的消息号），原话就是那一句——按消息号从记事取，不是叫起这一轮的这一条。
    建成的根和转交一样记来由（note_source）。"""
    tk = tasks._me()
    shown = tasks.members.name_of(tk, name) or name
    info, named = br.member_info(ev), []
    if of:   # 服务兜底办的就是主控那条转交：写了 --of，主人原话是它指的那一句（同 handover），消息号也跟着换
        named, of_why = br.owner_words_of(ev, of)
        if of_why or not named: return tasks.tr("tree.fallback.failed", member=shown, why=of_why)
        info = dict(info, message_id=named[0][0])
    text = str(ev.get("handover_text") or (named[0][1] if named else br.member_text(ev, name)[0]))   # 服务改交主控的：兜底建新根同样只带主人原话
    try: st, t, msg = tasks.members.deliver(tk, name, text, info, idem=f"fall-{named[0][0] if named else ev.get('message_id')}-{name}", need="new")
    except Exception: br.log.exception("need fallback failed"); st, t, msg = "", None, br.internal_error(ev, "need_fallback")
    if st not in ("fired", "inbox", "resumed", "dup"): return tasks.tr("tree.fallback.failed", member=shown, why=msg)
    if st != "dup": br.note_source(ev, t, named)   # 兜底建的根同样记来由（need.source）：写了 --of 的和没写的都记，--of 点了好几句的第二句起也记成主人原话，同 handover
    root = tasks.root_task(t) if t else None
    return tasks.tr("tree.fallback.done", member=shown, ref=tasks.ref(root), n=len((root.get("need") or {}).get("origin") or [])) if root else ""


def schedule_directive(ev, result):
    """建定时任务：命令交来的可以有好几条，老写法的 [定时] 块一条回复一个。"""
    owner, out = br.is_owner(ev), []
    creator = {"owner": owner, "private": owner and ev.get("chat_type") == "p2p", "name": br.sender_name(ev.get("sender_id", "")),
               "id": ev.get("sender_id") or "", "channel": br.channels.name_in(ev), "feishu_app": ev.get("feishu_app") or "",   # “总是允许”按编号认人（actor.always_key）
               "origin": tasks.origin_from({"channel": br.channels.name_in(ev), "chat_type": ev.get("chat_type"), "chat_id": ev.get("chat_id"), "message_id": ev.get("message_id"), "key": br.session_key(ev)})}
    for _ in range(20):
        head, f = br.sched_block(result)
        if not f: break
        made = []
        ok, msg = sch.create(tasks._me(), f, creator, made)
        if ok and not owner and made:   # 4.1：同事建的定时任务走权限请求；同事回执只说“已请主人批准”，pN 在主人那张请求里
            try:
                pst, _pid = br.perm_sched_ask(made[-1], creator, msg)
                if pst == "auto":   # “总是允许”当场批准：按批准后的状态重写回执，别说还在等批
                    sc0 = sch.by_ref(made[-1]["ref"]) or made[-1]
                    msg = tasks.tr("schedule.created", ref=sc0["ref"], name=sc0["name"], action=tasks.tr("schedule.action.replace" if sc0.get("replaced") else "schedule.action.create"),
                                   when=sch.when_text(tasks._me(), sc0.get("when"), sc0.get("spec")), next=sch.next_display(tasks._me(), sc0))
            except Exception: br.log.exception("sched perm failed")
        result = head; out.append(msg)
    return "\n\n".join([result] + out).strip() if out else result


def delivery_turn(ev):
    """投递排进主控的会话：一轮处理完才标“已送”；中途服务重启或出错，记录停在 handing，下一拍重新送。"""
    batch, ok, out = ev.get("batch") or [ev["deliver"]], False, False
    try:
        ok = br._delivery_turn(ev) is not False
    except br.QuotaOut: out = True
    finally:
        tk = tasks._me()
        wake = br.grants.wake_of(tk, batch, ev.get("key") or "")
        for x in batch:
            r = tasks.dl.find(tk, x["id"])
            if not r or r.get("status") != "handing": continue
            if ok:
                if wake and x.get("grant") == wake: br.grants.consume_wake(tk, wake, x["id"])
                if x.get("sig"): tasks.dl.USED.add(x["sig"])
                tasks.dl.update(tk, x["id"], status="sent"); continue
            if out: tasks.dl.update(tk, x["id"], status="new"); continue   # 额度用完：不算一次重送
            n = (r.get("retried") or 0) + 1   # 这一轮没成（Claude 报错、出异常）：退回 new 重送，最多 3 次；不留在 handing，免得下一拍再加一次
            if n > 3:
                tasks.dl.update(tk, x["id"], status="dropped", retried=n)
                tasks.decide(T('投递放弃'), sender=r["from"].get("ref"), why=T('交给会话 3 次都没处理成'))
            else: tasks.dl.update(tk, x["id"], status="new", retried=n)
        br.DL_INFLIGHT.difference_update(x["id"] for x in batch)


def _delivery_turn(ev):
    rec, key = ev["deliver"], ev["key"]
    batch = ev.get("batch") or [rec]   # 同一发送方 2 分钟内发给同一目标的，合成一轮（7.5 第 1 条）
    s = br.get_session(key)
    fr = rec["from"]
    tid = fr.get("task") or rec.get("about")
    t = tasks.load(tid) if tid else None
    # 身份按投递记录定，不按这个会话上一个说话的人：群里同事的任务回报不能带着主人的权限跑
    o_owner, bk = all(tasks.dl.vouched_owner(r) for r in batch), key or ""   # 主人身份只认 bridge 自己写的记录（签名），不信记录里的字
    im = rec.get("im")
    explicit_only = not (im or rec.get("src_im"))   # 内部任务/成员投递轮默认静默：自由文本绝不外发，只有显式 tasks.py reply 才发人；人答复 im、转述 src_im 轮照旧照发
    if any(r.get("im") for r in batch): o_owner = bool(o_owner and im and len(batch) == 1 and br.own_private(im, key))   # 人答复叫起来的：只有主人自己私聊会话的请求、在同一个私聊里答复的
    o_priv, chat_id = o_owner and (bool(im) or br.session_key_private(bk)), im["chat_id"] if im and o_owner else (br.origin_chat(tasks.origin_place(t.get("origin"), t)) if t else (rec.get("src_im") or {}).get("chat_id") or bk.split(":", 1)[-1])
    hop = max(r.get("hop") or 0 for r in batch)
    prompt = "\n\n".join(
        T('[投递 来自 {0} · {1}{2}]\n{3}', r['from'].get('label', r['from'].get('ref')), r['kind'], T(' · 要回复') if r.get('need') else '', r['text'])
        for r in batch) + (T('\n（你的回复会发到 {0} 派活的那个聊天；完成、失败要对派活人汇报）', tasks.ref(t)) if t and rec["kind"] in ("完成", "问题") else "") \
        + (T('\n（你给 {0} 的话只算留言（{1} instruct --task {2} 也一样），不叫醒它；要它接着干请主人直接发 {3} 加他的话。本轮默认不对外发话，真要发给派活人请用 {4} reply（多行走标准输入）；不用回直接结束，不需要跑 quiet，也不用留空）', fr.get('ref'), br.TASKS_CMD, fr.get('ref'), fr.get('ref'), br.TASKS_CMD)
           if fr.get("task") else T('\n（你的回复会发给{0}；也可以用 {1} reply 锁定回复；还要问主人就用 tasks.py send --to {2} …；不用回就跑 tasks.py quiet 直接结束，不用留空）', fr.get('label'), br.TASKS_CMD, br.reply_target(fr))
           if im else T('\n（你的回复会发给{0}；也可以用 {1} reply 锁定回复；要交给成员办就用 {1} handoff --to 成员名（或 --project 项目）；没有要说的就跑 tasks.py quiet 直接结束，不用留空）', br.OWNER_NAME, br.TASKS_CMD)
           if rec.get("src_im") else T('\n（本轮默认不对外发话：要回它就用 tasks.py send --to {0} …，要发给人请用 {1} reply（多行走标准输入）；不用回直接结束，不需要跑 quiet，也不用留空）', br.reply_target(fr), br.TASKS_CMD))
    wake = br.grants.wake_of(tasks._me(), batch, bk)   # 本服务为某次读批准发的叫醒：这一轮读得动这一个编号；合成一批的算不出来
    with br.sem: result = br.run_claude(key, s, prompt, o_owner, o_priv, chat_id, quiet=True, hop=hop, idem=f"dl{rec['id']}-{int(rec['ts'])}", interactive=False, grant=wake, explicit_only=explicit_only)
    if result is None: return False   # 这一轮没成：调用方退回重送
    idem = f"dl{rec['id']}-{int(rec['ts'])}"
    if rec.get("src_im") and not t and not im:   # 转述：发回原来那条消息的聊天
        ev2 = dict(rec["src_im"], idem=idem, hop=hop + 1, no_handover=hop >= 2, **({} if o_owner else {"sender_id": ""}))
        redo = lambda note: br.run_claude(key, s, note, o_owner, o_priv, chat_id, quiet=True, hop=hop, interactive=False, explicit_only=explicit_only)
        br.deliver(ev2, key, result, br.in_topic(ev2), [1], redo); return
    if im and not t and len(batch) == 1 and result.strip() and result.strip() != br.AMB_SILENT:   # 人答复请求叫起来的那一轮：回在人答复的那个聊天里
        if br.session_key(im) == bk or (tasks.dl.signed(rec) and im.get("chat_type") == "p2p"):   # 本会话自己的聊天，或者主人的私聊
            ev2 = dict(im, idem=idem, hop=hop, **({} if o_owner else {"sender_id": "", "sender_name": T('{0}（答复请求，按非主人）', fr.get('label'))}))   # 不带主人身份的那一轮：里面的 [派活]、[任务指令] 也不算主人的
            br.deliver(ev2, key, result, br.in_topic(ev2), [1])
        else:   # 在群里答复了别的会话的请求：那个会话的话不发进群，改发主人私聊；里面的派活、指令不执行
            said = br.talk_only(result)
            br.owner_dm(br.channels.name_in(im), T('【主控 对你答复的回应】\n{0}', said)
                     + (T('\n（里面的派活、任务指令没执行：不是在它自己的私聊里答复的。）') if said != result.strip() else ""))
    if t and result.strip() and result.strip() != br.AMB_SILENT:
        try: result = br.handover(dict(br.relay_ev(t), idem=idem, deliver=rec, message_id="", content=""), result)   # 这一轮没有主人的消息：handoff 只送协调留言（kind=留言、署主控、不带主人身份），记录标签不外露
        except Exception: br.log.exception("delivery turn handover failed")
        try: result = br.turn_directives(t, result, hop, "主控", idem=idem, cli=any(r.get("via") == "cli" for r in batch))
        except Exception: br.log.exception("delivery turn directives failed")
        said = team.visible(result)
        if said: br.task_say(t, said, f"dlr{rec['id']}")   # 跟投递本身的引用（dl 开头加编号）分开；剥掉命令块和 [不回] 后真的还有话才发，静默轮绝不把 [不回] 发进 IM


def pending_marks(result):
    """回复里要执行才算数的命令记录：派活、任务指令、转交、定时、管任务、停工复工。返回名字列表。"""
    names, out = {"dispatch": T('[派活]'), "instruct": T('[任务指令]'), "handoff": T('[转交]'), "schedule": T('[定时]'), "stop": T('[停]'), "resume": T('[继续]'), "drop-plan": T('[撤方案]')}, []
    for l in (result or "").split("\n"):
        r = team.rec_of(l)
        n = (f"[{r['do']}]" if r.get("op") == "task" else names.get(r.get("op"))) if r else None
        if n and n not in out: out.append(n)
    return out


def take_handoffs(result):
    """拆出这一轮命令交来的转交。返回 (剩下的文字, [(项目, 备注, 原样放回去的记录行)])。"""
    rest, recs = team.rec_take(result or "", {"handoff"})
    return rest, [(r["project"].strip(), (r.get("text") or "").strip(), team.rec_line(r)) for r in recs]


def talk_only(result):
    """去掉 [派活]、[任务指令]、[转交]、[定时]，只留说的话。"""
    head = br.directive1(br.sched_block(result)[0])[0]
    head = "\n".join(b for s, b in br.split_taskcmds(head) if s is None)
    return team.visible(head)


def reply_target(fr):
    if fr.get("type") == "im": return "主人"   # 人答复的：发件人不是智能体，回话直接写在回复里，要再问就找主人
    return {"ctrl": "主控"}.get(fr.get("type"), fr.get("ref"))


def turn_directives(t, result, hop, who, idem=None, cli=False):
    """投递轮回复里的 [任务指令]、[派活]：按任务回报的规矩转（派活人的权限、每个任务最多自动追加 RELAY_MAX 次）。
    这一轮已经到跳数上限，再转就是下一跳，不转，记决策日志。
    cli：这一轮是命令行投递叫起来的，不带主人权限：[派活] 一律等主人批；[任务指令] 只能回给发来的那个任务，不改预算、不放开验收。"""
    mx = tasks.dl.conf(br.CFG)["max_hops"]
    if hop >= mx and not cli:   # 管理标记不算再转一跳，照办
        ow = bool(t["requester"].get("owner"))
        rs = br.relay_speaker(t, ow)
        raw_pool = tasks.all_tasks()
        by_id = {x.get("id"): x for x in raw_pool if isinstance(x, dict)}
        result, bad = br.apply_ctl(result, [x for x in raw_pool if br.group_visible_task(x, rs, pool=raw_pool, by_id=by_id)], who, idem or "", own=ow, group=not br.private_origin_task(t), ev=rs)
        if bad: result += "\n\n" + br.ctl_said(bad)
    if hop >= mx:
        if [s for s, _ in br.split_taskcmds(result) if s] or br.directive1(result)[1]:
            tasks.decide(T('超跳不转'), task=tasks.ref(t), why=T('这一轮是第 {0} 跳，到了上限 {1}，里面的任务指令和派活不转', hop, mx))
            d1 = br.directive1(result)[1]
            held = list(dict.fromkeys(T('给 {0} 的指令', s) for s, _ in br.split_taskcmds(result) if s)) + ([T('派活“{0}”', d1.get('title') or T('未命名'))] if d1 else [])
            result = "\n".join(b for s, b in br.split_taskcmds(br.directive1(result)[0]) if s is None)
            if br.owner_dm_task(t):   # 服务写的摘要（#77）：停在哪、哪些没转出去，不让主人猜要回什么
                br.owner_dm(br.channels.name_in(t.get("origin")), T('{0}（{1}）这条链在智能体之间转了 {2} 次，服务按上限停下，防止来回转圈。没转出去的：{3}。任务现在{4}。要接着办，直接说要它做什么。', tasks.ref(t), t['title'][:40], hop, T('、').join(held) or T('派活和指令'), tasks.LABEL.get(t['status'], t['status'])))
        return result
    text = br.relay_followups(t, result, T('{0}（替{1}）', who, t['requester']['name']), hop, idem, cli)   # 写死全角改走 i18n
    if br.TASKS_ON and br.directive1(text)[1]:
        rev = br.relay_ev(t)
        if cli and t["requester"].get("owner"): rev.update(sender_id="", sender_name=T('{0}（命令行投递）', tasks.ref(t)))
        if tasks.load(t["id"]).get("auto_follow", 0) >= br.RELAY_MAX:
            text = br.directive1(text)[0] + T('\n\n（{0} 已经自动追加 {1} 次，新活儿请人来派。）', tasks.ref(t), br.RELAY_MAX)
        else:
            tasks.update(t["id"], auto_follow=tasks.load(t["id"]).get("auto_follow", 0) + 1)
            text = br.task_directive(dict(rev, idem=idem) if idem else rev, text)
    return text


# ---------- 4.2：外部事件来源由主控提、主人允许、服务来配（#112）。公网入口（隧道、Worker）是项目自己搭的，不归服务管 ----------
def _hook_file(path, cap):
    """主控交来的密钥、令牌文件：绝对路径、普通文件、不大；不在机器人目录和私密目录里。读出来去掉首尾空白。"""
    raw = os.path.expanduser(str(path or ""))
    if not os.path.isabs(raw): raise ValueError(T('要写绝对路径'))
    p = os.path.realpath(raw)
    if p.startswith(os.path.realpath(br.ROOT) + os.sep) or tasks.named_private(p): raise ValueError(T('文件不能在机器人目录或私密目录里'))
    if not os.path.isfile(p) or os.path.getsize(p) > cap: raise ValueError(T('要是 {0} 字节以内的普通文件', cap))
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
        if br.WH_SRV: br.log.info("webhook listening on %s (%s)", br.WH["listen"], T('、').join(br.WH["sources"]))
    return br.WH_SRV



def hook_command(do, req, by="主控"):
    """tasks.py hook：list 看；add 提权限请求（改配置，主人允许了服务才配）；remove 当场办（只收不放）。返回 (成没成, 说明)。"""
    tk, P, root = tasks._me(), tasks._mod("perms"), br.ROOT
    m, cfg_src = wh.managed(root), (br.CFG.get("webhook") or {}).get("sources") or {}
    name, why = str(req.get("name") or ""), str(req.get("why") or "").strip()
    if do == "list":
        names = sorted(set(cfg_src) | set(m["sources"]))
        out = []
        for k in names:
            v = cfg_src.get(k) or m["sources"].get(k) or {}
            origin = tasks.tr("hook.origin.config" if k in cfg_src else "hook.origin.managed")
            active = bool(k in br.WH["sources"] and br.WH_SRV)
            state = tasks.present.status_word("source", "active" if active else "inactive", tasks.LANG)
            if not active: state += tasks.tr("hook.state.detail")
            out.append(tasks.tr("hook.list.row", name=k, kind=v.get('kind', 'hmac'), origin=origin, state=state))
        listen_state = tasks.present.status_word("source", "active" if br.WH_SRV else "inactive", tasks.LANG)
        listen = br.WH.get('listen') or tasks.tr("hook.listen.none")
        out.append(tasks.tr("hook.listen", listen=listen, state=tasks.tr("hook.listen.state", state=listen_state)))
        return True, (tasks.tr("hook.list.head") if names else tasks.tr("hook.list.none")) + "\n" + "\n".join(out)
    if do == "add" and not why: return False, T('要写 --why：接它做什么用（主人看这个决定）')
    if do == "add":
        if not wh.valid_source_name(name): return False, T('--name 只用字母、数字、短横线：它就是地址里 /hook/ 后面那一段')
        if name in cfg_src or name in m["sources"] or name in wh.secrets_load(root): return False, T('来源 {0} 已经有了。要换密钥，先 --do remove 再加', name)
        kind = str(req.get("kind") or "hmac")
        if kind not in wh.KINDS: return False, T('--kind 只能是 {0}', T('、').join(wh.KINDS))
        try: rate = int(req.get("rate") or 60)
        except ValueError: rate = 0
        if not 1 <= rate <= 600: return False, T('--rate 写每分钟最多收几次，1 到 600')
        if not req.get("secret_file"): return False, T('要 --secret-file：hmac、github 写你生成、同时填给对方的随机串；x 写 X 应用的 API Secret')
        try: sec = _hook_file(req["secret_file"], 4096)
        except ValueError as e: return False, T('密钥文件：{0}', e)
        if re.search(r"\s", sec) or len(sec) < (16 if kind == "x" else 32):
            return False, T('密钥不能带空白；hmac、github 至少 32 个字符（python3 -c "import secrets; print(secrets.token_hex(32))"）')
        sid = _stage(sec)
        kind_label = tasks.tr(f"hook.kind.{kind}")
        cfg_listen = (br.CFG.get("webhook") or {}).get("listen")
        if br.WH_SRV and br.WH.get("listen"):
            change_key, listen = "hook.perm.change_existing", br.WH["listen"]
        elif cfg_listen:
            change_key, listen = "hook.perm.change_fixed", cfg_listen
        else:
            change_key, listen = "hook.perm.change_auto", br.WH.get('listen') or wh.DEFAULT_LISTEN
        xnote = tasks.tr("hook.perm.xnote") if kind == "x" else ""
        lines = [tasks.tr("hook.perm.what", kind_label=kind_label, name=name),
                 tasks.tr("hook.perm.service", rate=rate),
                 tasks.tr(change_key, listen=listen),
                 tasks.tr("hook.perm.risk"),
                 tasks.tr("hook.perm.why", why=why),
                 tasks.tr("hook.perm.detail", kind=kind, xnote=xnote, fingerprint=_fp(sec)),
                 tasks.tr("hook.perm.next")]
        st, pid = P.ask(tk, "改配置", T('{0} 要接外部事件来源 {1}', by, name), lines, {"type": "hook", "ref": sid, "spec": {"do": "add", "name": name, "kind": kind, "rate": rate}},
                        subject="主控", can_always=False, by=by)
        return True, T('交给{0}了（权限请求 {1}），允许了服务当场开始收，不用重启。密钥你那份留着填给对方。', br.OWNER_NAME, pid)
    if do == "remove":
        if name in cfg_src: return False, T('{0} 写在 config.json 里，只能{1}自己改', name, br.OWNER_NAME)
        if name not in m["sources"]: return False, T('没有服务管的来源 {0}', name)
        m["sources"].pop(name); wh.managed_save(root, m)
        s = wh.secrets_load(root); s.pop(name, None); wh.secrets_save(root, s)
        br.hook_reload(); tasks.decide(T('撤外部来源'), name=name, by=by)
        return True, T('来源 {0} 撤了，/hook/{1} 不再收。', name, name)
    return False, T('--do 只能是 list、add、remove')


def hook_apply(sid, sp, pid):
    """主人允许了：把等着的密钥落到 state/，当场生效。出错抛异常，请求退回等主人再定（密钥还留着）。"""
    root, text = br.ROOT, br.hook_staged(sid)
    if text is None: raise RuntimeError(T('交来的密钥不在了，让主控重新提'))
    m = wh.managed(root)
    if sp["do"] == "add":
        name = sp["name"]
        if name in ((br.CFG.get("webhook") or {}).get("sources") or {}) or name in m["sources"] or name in wh.secrets_load(root):
            br.hook_staged(sid, drop=True); return T('来源 {0} 在这期间已经有了，没动它。', name)
        s0, m0 = wh.secrets_load(root), json.loads(json.dumps(m))
        s = dict(s0, **{name: text}); wh.secrets_save(root, s)
        m["sources"][name] = {"kind": sp["kind"], "rate_per_min": sp["rate"], "perm": pid, "at": time.time()}; wh.managed_save(root, m)
        try: br.hook_reload()
        except OSError:
            wh.secrets_save(root, s0); wh.managed_save(root, m0); br.WH = wh.conf(br.CFG, root); raise
        br.hook_staged(sid, drop=True); tasks.decide(T('接外部来源'), name=name, verify=sp["kind"], perm=pid)
        kind = sp["kind"] or ""
        platform = tasks.platforms.get(kind) if tasks.platforms and kind in tasks.platforms.PLATFORMS else None
        example_key = "hook.apply.example_github" if platform and platform.caps.review_events else "hook.apply.example_other"
        example = tasks.tr(example_key, name=name)
        return (tasks.tr("hook.apply.connected", name=name, url=f"http://{br.WH['listen']}/hook/{name}")
                + "\n" + tasks.tr("hook.apply.next", name=name, example=example))
    raise ValueError(T('不认识的配置：{0}', sp.get('do')))
