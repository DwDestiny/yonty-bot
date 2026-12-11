#!/usr/bin/env python3
"""投递：发消息的一方自己选交给谁（方案第 7 节）。

Input:  tasks.py send、任务和主控回复里的 [投递 目标 类别] 标记；tk 是调用方按路径加载的 tasks 模块
Output: state/deliveries/records.json（每条投递和状态：new 待送、queued 排队、handing 交给会话还没处理完、open 等回复、sent 已送、answered 已回、
        held 进展留着到点再发、digest 并进给主人的摘要、dropped 只进记录）；state/deliveries/limits.json（进展和主人私聊的频率）；
        state/deliveries/seq.json（投递编号和请求编号 qN，只增不减，不随记录裁剪变）；
        决策日志（改投、拦下、去重、排队、限频）；任务收件箱；给发送方的回执文字
Pos:    tasks.py 和 bridge 共用。本模块只做判断和记账；真正发到 IM、排进会话队列的是 bridge.delivery_tick
"""
import hashlib, hmac, json, os, re, time

CATS = ("授权", "花钱", "方向", "动作", "进展", "节点", "完成", "问题", "留言")
REQ_MAX = 5000   # 同事派的任务发到主人私聊的请求最多多少字（两个渠道一条消息都装得下）
OWNER_CATS = ("授权", "花钱", "方向")
MEMBER = "成员"   # 投递目标“成员 名字”的目标词
NEED_REPLY = ("授权", "花钱", "方向", "动作", "问题")
DEFAULTS = {"max_hops": 3, "owner_max_chars": 300, "other_max_chars": 2000, "dedup_min": 30, "progress_gap_min": 10,
            "progress_max": 5, "owner_per_10min": 4, "owner_per_hour": 12, "pingpong_max": 3, "pingpong_min": 10, "merge_s": 120}
TARGETS = "主人、派活人、聊天、主控、上级、成员 名字、短名#N、事 项目/事名、记录"


CC = None   # bridge 设：抄送账的记法 (谁, 方向, 正文)，真送到了才调（5.0 规格 12.8）
KEY = None   # bridge 进程启动时生成，只在它内存里：它写的投递记录带签名，送的时候只有签名对得上的才带主人身份

USED = set()   # 已经处理完的签名（bridge 内存里）：状态不在签名里，送完的记录改回 new 再送不带主人身份


def conf(cfg): return dict(DEFAULTS, **(cfg.get("delivery") or {}))


def _mac(rec):
    body = json.dumps([rec["id"], rec["ts"], rec["from"], rec["to"], rec["kind"], rec.get("text"), rec.get("full"),
                       rec.get("hop"), rec.get("need"), rec.get("about"), rec.get("im"), rec.get("src_im"), rec.get("direct"), rec.get("note"), rec.get("svc"),
                       rec.get("via"), rec.get("grant")],
                      ensure_ascii=False, sort_keys=True)
    return hmac.new(KEY, body.encode(), hashlib.sha256).hexdigest()


def signed(rec):
    """这条记录是本进程（bridge）写的，没被改过，也不是送完又改回来的。"""
    return bool(KEY and rec.get("sig") and rec["sig"] not in USED and hmac.compare_digest(str(rec["sig"]), _mac(rec)))


def vouched_owner(rec):
    """这条投递送的时候能不能带主人身份：发送方是主人，而且是 bridge 自己写的（签名对得上）。
    命令行、任务进程在 bridge 外写的，手写进 records.json 的，改过字的，送完又改回 new 的，bridge 重启前写的，一律不带。"""
    return bool(rec["from"].get("owner")) and signed(rec)


def _dir(tk): return os.path.join(tk.ROOT, "state", "deliveries")
def _file(tk): return os.path.join(_dir(tk), "records.json")
def _seq(tk): return os.path.join(_dir(tk), "seq.json")
def lock(tk): return tk._Lock(os.path.join(_dir(tk), ".lock"))


def load(tk):
    try:
        with open(_file(tk)) as f: return json.load(f)
    except (FileNotFoundError, ValueError):
        return []


def save(tk, recs):
    os.makedirs(_dir(tk), exist_ok=True)
    live = lambda r: r["status"] in ("new", "queued", "handing", "open")
    old = {id(r) for r in [r for r in recs if not live(r) and time.time() - r["ts"] < 7 * 86400][-2000:]}   # 只裁已经了结的：没送的、等回复的不丢
    keep = [r for r in recs if live(r) or id(r) in old]
    tk.fsio.write_json(_file(tk), keep)


def lane(fr):
    """排队按谁算：任务按任务，会话按会话键（主控的会话很多，共用一个名字，不能一条没答就堵住别的会话）。"""
    return (fr.get("ref"), None if fr.get("task") else fr.get("key"))


def _next_id(tk, recs):
    """投递编号：posted.json 里记着老消息对应的投递，编号不能再用到新投递上，不然引用老消息会答到新请求。"""
    try:
        with open(os.path.join(tk.ROOT, "state", "posted.json"), encoding="utf-8") as f: old = [v for v in json.load(f).values() if isinstance(v, int)]
    except (OSError, ValueError, AttributeError): old = []
    return tk.fsio.bump(_seq(tk), "id", [r["id"] for r in recs] + old)


def origin_key(t, tk):
    o = tk.origin_place(t.get("origin"), t)
    return o.get("key") or (("p2p:" if o.get("chat_type") == "p2p" else "grp:") + o.get("chat_id", ""))


def task_sender(tk, t):
    return {"type": "schedule" if t.get("schedule") else "task", "task": t["id"], "ref": tk.ref(t), "hop": t.get("hop") or 0,
            "project": t.get("project"), "key": origin_key(t, tk), "owner": bool(t["requester"].get("owner")),
            "label": f"{tk.ref(t)}（{t['title'][:24]}）"}




UPPER = "上级"   # 成员的上级（主人或另一个成员）：成员任务往上交的写法，服务按成员档案算
def parse_target(s, sender):
    s = (s or "").strip()
    if s in ("主人", "派活人", "聊天", "主控", "记录"): return {"to": s}
    if s == UPPER: return {"to": UPPER}   # 5.0：成员的上级（主人或另一个成员），服务按成员档案算
    m = re.match(r"成员\s+(\S+)$", s)
    if m: return {"to": MEMBER, "name": m.group(1)}
    m = re.match(r"事\s+([^/\s]+)/(\S+)$", s)
    if m: return {"to": "事", "project": m.group(1), "thing": m.group(2)}
    if re.match(r"^[^\s#]*#\d+$", s): return {"to": "任务", "ref": s}
    return None


def node(x, target=False):
    """来回推的计数用：发送方或目标是哪个智能体（人和聊天不算）。"""
    if target:
        return {"任务": x.get("ref"), "主控": "主控"}.get(x["to"])
    return {"ctrl": "主控"}.get(x["type"], x.get("ref"))


def qid(sender, n):
    return f"{sender['ref']}.q{n}"


def head(rec):
    return f"[{rec['from']['ref']} · {rec['kind']} · q{rec['q']}]" if rec.get("q") else f"[{rec['from']['ref']} · {rec['kind']}]"




DIRECT_MAX, DIRECT_WIN_S = 10, 600   # 同一成员 10 分钟内最多直发主人多少条，再多的合成一条摘要


def member_task(tk, sender):
    """发送方是成员的任务（带成员名、成员在岗）就返回 (任务, 成员)，不是返回 (None, None)。"""
    t = tk.load(sender["task"]) if sender.get("task") else None
    m = tk.members.get(tk._me(), t.get("member")) if t and t.get("member") else None
    return (t, m) if m and m.get("status") == "active" else (None, None)


def direct(tk, t, kind, text, note="", idem="", svc=False):
    """5.0：成员的话原样直达主人（或派活的聊天）：登记一条 direct 记录，bridge 签名，delivery_tick 照原文发。
    不改投、不截断、不去重、不合并。from 放成员不放任务（任务结束了也能引用回复）。正文是成员交回或 send 的正文，note 是服务自己的话，另起一行小字。
    svc：服务自己的催办和提醒（规格 12.2）：正文是服务的话，发的时候不署成员的名，写明是哪个成员的哪个任务；不算成员的发言，不占 10 分钟 10 条的额度。
    没有 bridge 签名（命令行里调的）返回 None，调用方按老办法办。"""
    if not KEY: return None
    name, r = t["member"], t["requester"]   # name 是成员的键：from.member、ref 记键（引用回复、按编号找都按键），label 写名字
    sender = {"type": "member", "ref": name, "member": name, "tid": t["id"], "label": tk.members.name_of(tk._me(), name), "owner": False, "hop": 0, "key": origin_key(t, tk), "project": t.get("project")}
    with lock(tk):
        recs = load(tk)
        if idem and any(x.get("idem") == idem for x in recs): return "这条已经送过，不再送。"
        rec = {"id": _next_id(tk, recs), "ts": time.time(), "from": sender, "to": {"to": "主人"}, "kind": kind, "text": text, "full": text, "hop": 1,
               "need": kind in ("问题", "授权", "花钱", "方向"), "status": "new", "direct": True, "note": note or "", "idem": idem, **({"svc": True} if svc else {}),
               **({} if r.get("owner") else {"asker": {"id": r.get("id"), "channel": r.get("channel")}})}
        rec["sig"] = _mac(rec)
        recs.append(rec); save(tk, recs)
    return "已交给主人，下一拍原样发出。"


def upper_gate(tk, sender, tg, kind, text, label, idem):
    """成员任务的话往上交：上级是主人就原样直达，是成员就写进它的收件箱（它闲着就在它的线上起一轮）。返回回执，不是成员任务返回 None。"""
    t, m = member_task(tk, sender)
    if not t or tg["to"] not in ("主人", "派活人", "主控", "上级", MEMBER): return None
    M = tk.members
    dest = tg["name"] if tg["to"] == MEMBER else M.dest_of(tk._me(), m)   # tg["name"] 在 submit 里已经换成键
    if dest == M.OWNER_PARENT:
        r = direct(tk, t, kind, text, idem=idem)
        if r is None: return None
        if (m.get("perms") or {}).get("to") == "主人" and (lead := M.lead_of(tk._me(), m.get("project") or "", m.get("repo") or "")) and lead["name"] != m["name"]:
            M.deliver(tk._me(), lead["name"], f"{M.display(m)} 直接发给主人了：{text[:80]}", {"sender_name": M.display(m), "owner": False}, kind="留言", who=M.display(m), idem=f"cc-{idem}" if idem else "")
        return r
    return to_member(tk, f"{M.display(m)}（{kind}）", dest, kind, text, idem, who_name=M.display(m))


def to_member(tk, label, dest, kind, text, idem, who_name=""):
    """写进成员 dest（键）的收件箱（kind=留言，署发送方，不带主人身份；它闲着就在它的线上起一轮）。返回回执。"""
    st, t2, msg = tk.members.deliver(tk._me(), dest, text, {"sender_name": who_name or label, "owner": False}, kind="留言", who=label, wake=True, idem=idem)
    if st not in ("inbox", "resumed", "fired", "dup"): return f"{tk.members.name_of(tk._me(), dest)} 没送到（{msg}）。别当成交过了：换个办法，或用 send --to 主人 --kind 问题 请主人定。"   # 成员退场、项目没有主负责人
    if CC and st != "dup":
        try: CC(who_name or label, f"→{tk.members.name_of(tk._me(), dest)}", text)   # 主控抄送：真送到了才记（规格 12.8）
        except Exception: pass
    return f"{msg}。"


def submit(tk, sender, to_s, kind, text, hop=None, need_reply=None, extra=None, trusted=False):
    """记一条投递，返回给发送方的回执。目标、类别不合法抛 ValueError。
    trusted：bridge 自己从回复里解析出的 [投递]（服务补投）。命令行 tasks.py send 投进来的不可信。
    投给任务的一律按留言进收件箱（规格 12.4），不动预算、不放开验收、不改任务状态、不叫醒；叫得醒任务的只有主人的话和上级成员的指令（tasks.py instruct，走成员的检查）。
    hop：发送方这一轮是被第几跳叫起来的（不传就看 sender["hop"]），这条投递记成它加一。"""
    c = conf(tk.CFG)
    hop = (sender.get("hop") or 0) if hop is None else hop
    if kind not in CATS: raise ValueError(f"类别只能是：{'、'.join(CATS)}")
    tg = parse_target(to_s, sender)
    if not tg: raise ValueError(f"目标只能是：{TARGETS}")
    late = ""
    if tg["to"] == MEMBER:   # 写的“成员 X”：经名字入口换成键再往下走。先认现在叫这个名字的在岗成员，认不到再当改名前的名字（照旧任务书、旧范围文件写的）；都没有就当场拒，话里列相近的名字
        k, late = tk.members.typed_target(tk._me(), tg["name"], tk.load(sender["task"]) if sender.get("task") else None)   # 按名字认到的成员比这个任务建得晚：不投给它（late 里说明）
        if not k and not late: raise ValueError(tk.members.missing(tk._me(), tg["name"]))
        tg["name"] = k
    text = (text or "").strip()
    if not text: raise ValueError("正文是空的")
    if late:   # 任务书写下时指的不是它：交上级，回执里说清（写 =键 的明确指人，不走到这里）
        r = upper_gate(tk, sender, {"to": UPPER}, kind, text, sender.get("label"), (extra or {}).get("idem") or "")
        return f"{late}\n{r}" if r is not None else late
    if not (tg["to"] == "聊天" and kind == "进展"):   # 5.0：成员任务往上交（主人、派活人、主控、上级）：原样，不走下面的改投、截断、去重、排队
        if (r := upper_gate(tk, sender, tg, kind, text, sender.get("label"), (extra or {}).get("idem") or "")) is not None: return r
    if tg["to"] == MEMBER and sender["type"] == "ctrl": raise ValueError("主控不直接给成员写话：用 handoff --to 成员名，主人这条消息的原话送过去，要补背景写在标准输入里（不超过 300 字）")
    if tg["to"] == MEMBER and not member_task(tk, sender)[0]: raise ValueError("目标 成员 名字 只有成员的任务能写；别的往上交写 主控、主人")
    notes = []

    def reroute(new, why, **kv):
        tk.decide("改投", sender=sender["ref"], category=kind, frm=tg["to"], to=new, why=why)
        notes.append(f"改投{new}（{why}）")
        tg.clear(); tg.update(kv or parse_target(new, sender))

    if tg["to"] == "主人" and kind not in OWNER_CATS:
        reroute({"动作": "派活人", "进展": "聊天"}.get(kind, "主控"), f"发给主人的只收授权、花钱、方向，{kind}不归主人")
    if tg["to"] == "聊天" and kind != "进展":
        if member_task(tk, sender)[0]:   # 成员的任务：往上交，不叫醒主控
            reroute("上级", f"聊天只收进展，{kind}交给上级")
            if (r := upper_gate(tk, sender, tg, kind, text, sender.get("label"), (extra or {}).get("idem") or "")) is not None: return "".join(n + "；" for n in notes) + r
        else: reroute("主控", f"聊天只收进展，{kind}交给主控")
    nh, now = hop + 1, time.time()   # 服务给每次投递的跳数自动加一：人发的消息触发的那一轮是 0
    lim_h = c["max_hops"]
    if nh > lim_h and tg["to"] in ("任务", "主控"):   # 只拦接着往智能体推的；给人、聊天、记录、档案的照送
        why = f"拦下：这是这条链的第 {nh} 跳，超过上限 {lim_h} 跳（delivery.max_hops）"
        if sender["type"] == "ctrl":   # 写给智能体的原话不转给主人（#109：主人收到写给成员的第三人称留言，看不懂）。退回主控，由它在这一轮的回复里用自己的话说
            who = tg.get("ref") or tg["to"]
            reroute("记录", why + f"，没送到{who}，只进了运行记录")
            notes.append(f"{who}收不到这条，也不会被叫起来，别说已经交给它了。流程要它接着办的话，在这一轮的回复里用你自己的话告诉{getattr(tk, 'OWNER_NAME', '主人')}停在哪、要回什么（跳数、命令这些服务里的说法别写给人看）；人一说话就重新数跳数")
        elif tg["to"] != "主控": reroute("主控", why + "，停下交给主控")
        else: tk.decide("超跳", sender=sender["ref"], category=kind, why=why + "，本来就是给主控的，照送"); notes.append(why + "，照送主控")
    a, b = node(sender), node(tg, True)
    if a and b and tg["to"] != "主控" and sender["type"] != "ctrl":
        n = len([r for r in load(tk) if now - r["ts"] < c["pingpong_min"] * 60 and {node(r["from"]), node(r["to"], True)} == {a, b}])
        if n >= c["pingpong_max"]:
            reroute("主控", f"拦下：{a} 和 {b} {c['pingpong_min']} 分钟内已经来回 {n} 次，停下交给主控")
    if tg["to"] == "任务":
        t2, _ = tk.resolve(tg["ref"])
        if not t2: raise ValueError(f"没有 {tg['ref']} 这个任务")
        if t2["status"] not in tk.ACTIVE:
            lead = tk.members.lead_of(tk._me(), t2.get("project") or "", t2.get("repo") or "")   # 结束了的任务：话交给它那个项目的主负责人，没有就交主控
            if sender["type"] == "ctrl": reroute("记录", f"{tk.ref(t2)} 已经结束，主控不直接给成员写话：用 handoff --to 成员名")   # 主控的话只走 handoff（原话 + 不超过 300 字的留言）
            elif lead: reroute(f"成员 {tk.members.name_of(tk._me(), lead['name'])}", f"{tk.ref(t2)} 已经结束，交给它那个项目的主负责人", to=MEMBER, name=lead["name"])
            else: reroute("主控", f"{tk.ref(t2)} 已经结束，它的项目没有主负责人，交给主控")
    if tg["to"] == MEMBER:   # 5.0：写进成员的收件箱（它闲着就在它的线上起一轮），当场办完，不排队
        return "".join(n + "；" for n in notes) + to_member(tk, sender.get("label") or sender["ref"], tg["name"], kind, text, (extra or {}).get("idem") or "")
    full = text
    lim = c["owner_max_chars"] if tg["to"] in ("主人", "聊天") else c["other_max_chars"]
    if (extra or {}).get("im") or (extra or {}).get("voice"): lim = len(text)   # 人的答复不截，全文送到
    asker = tk.load(sender["task"]) if sender.get("task") else None
    dm = tg["to"] == "主人" and asker and not asker["requester"].get("owner")   # 同事派的任务找主人：发到主人私聊，主人别处看不到全文，不按 300 字截
    if dm: lim = max(lim, REQ_MAX)
    if len(text) > lim:
        if tg["to"] not in ("任务", "事", "记录"):   # 这三种收的是全文（事另有上限，回执里说）
            notes.append(f"没送全：正文 {len(full)} 字，只送了前 {lim} 字")
            tk.decide("截短", sender=sender["ref"], category=kind, why=f"正文 {len(full)} 字，只送前 {lim} 字")
        text = tk.cut(text, lim) if dm else text[:lim] + (f"……（全文：/task {sender['ref']}）" if sender.get("task") else "……（后面截掉了）")
    need = (kind in NEED_REPLY) if need_reply is None else bool(need_reply)
    with lock(tk):
        recs = load(tk)
        if (extra or {}).get("idem") and any(r.get("idem") == extra["idem"] for r in recs):   # 重送的那一轮、重放的发件箱行：已经投过
            tk.decide("去重", sender=sender["ref"], category=kind, why=f"{extra['idem']} 已经投过")
            return "这条已经送过，不再送。"
        if not need and not (extra or {}).get("auto"):   # 服务补投的完成不去重：同一句结论可能是两次不同的失败
            if [r for r in recs if r["from"]["ref"] == sender["ref"] and r.get("full") == full and now - r["ts"] < c["dedup_min"] * 60]:
                tk.decide("去重", sender=sender["ref"], category=kind, why=f"{c['dedup_min']} 分钟内送过一样的话")
                return "".join(n + "；" for n in notes) + f"去重：{c['dedup_min']} 分钟内已经送过一样的话，这条不再送。"
        rec = dict(extra or {}, id=_next_id(tk, recs), ts=now, **{"from": sender}, to=tg, kind=kind,
                   text=text, full=full, hop=nh, need=need, status="new")
        if KEY: rec["sig"] = _mac(rec)
        receipt = f"已交给{tg['to']}" + (f" {tg.get('ref') or ''}" if tg["to"] == "任务" else "") + "，下一拍送到。"
        if tg["to"] == "任务":
            t2, _ = tk.resolve(tg["ref"])
            n = tk.inbox_add(t2["id"], sender["label"], False, full, kind="留言", src=sender)
            tk.update(t2["id"], _touch=False, hop=max(t2.get("hop") or 0, nh))   # 任务再往外投时从这一跳接着数
            rec["status"] = "sent"
            receipt = f"已进 {tk.ref(t2)} 的收件箱（i{n}），按留言：投递不算指令，不叫醒它；要下指令用 tasks.py instruct --task 短名#N。"
        elif tg["to"] == "事":
            ok = tk.thing_note(tg["project"], tg["thing"], sender["label"], full)
            rec["status"] = "sent"
            receipt = "已写进那件事档案的别处留言，下次谁接这件事都看得到。" + (
                f"没写全：正文 {len(full)} 字，只留了前 {tk.NOTE_MAX} 字。" if len(full) > tk.NOTE_MAX else "") if ok else "没有这件事，只记进了运行记录。"
        elif tg["to"] == "记录":
            tk.decide("记录", sender=sender["ref"], category=kind, text=full[:500]); rec["status"] = "sent"; receipt = "记进运行记录了。"
        elif need and (tg["to"] == "主人" or (tg["to"] == "派活人" and not sender.get("task"))):   # 会话发给“派活人”的也是发给主人，没编号就没有关它的写法
            mine = [r for r in recs if r["from"]["ref"] == sender["ref"] and r.get("q")]
            rec["q"] = tk.fsio.bump(_seq(tk), "q:" + sender["ref"], [r["q"] for r in mine])
            ahead = [r for r in mine if lane(r["from"]) == lane(sender) and r["status"] in ("new", "queued", "open")]
            if ahead:
                rec["status"] = "queued"
                who = "每个任务" if sender.get("task") else "每个会话"
                receipt = (f"排在第 {len(ahead) + 1} 条（编号 {qid(sender, rec['q'])}）：{who}同一时间只挂一条请求在主人那里，"
                           "前一条回了再发。先做别的。")
                tk.decide("排队", sender=sender["ref"], category=kind, why=f"排在第 {len(ahead) + 1}")
            else:
                receipt = f"下一拍发给主人（编号 {qid(sender, rec['q'])}）。主人的回复会进你的收件箱，先做别的。"
        recs.append(rec); save(tk, recs)
    return "".join(n + "；" for n in notes) + receipt


def update(tk, rid, **kv):
    with lock(tk):
        recs = load(tk)
        for r in recs:
            if r["id"] == rid: r.update(kv)
        save(tk, recs)


def find(tk, rid):
    return next((r for r in load(tk) if r["id"] == rid), None)


def by_qid(tk, s):
    """“proj#12.q2”“proj.q1”这种编号对应的投递。升级前重过号的：先认还在等回复的，再认最新的。"""
    m = re.match(r"^(.+)\.q(\d+)$", s or "")
    if not m: return None
    hit = [r for r in load(tk) if r["from"]["ref"] == m.group(1) and r.get("q") == int(m.group(2))]
    return max(hit, key=lambda r: (r["status"] == "open", r["id"]), default=None)


def by_head(tk, head, body=""):
    """企微的引用里没有消息 ID：按引用开头的【名字】和引用的正文找成员直达的记录。不拿现在的名单去认这个名字——成员连着改名、
    名字后来给了别人，同一个名字就对得上好几个人。记录里记的是发出时的署名（from.label）和成员的内部标识（from.member），发出时就定下了。
    署名对得上的记录里（发出去过的都算，回过了的也在），正文对得上的那条才是；正文对不上（引用被截短了、发出去的是好几条合成的摘要），
    而这个署名只有一位成员的记录，也算它的；好几位成员用过这个署名、正文又分不清，返回 None，不猜。"""
    recs = [r for r in load(tk) if r.get("direct") and not r.get("svc") and r["status"] != "new" and (r.get("from") or {}).get("label") == head]
    body, said = (body or "").strip(), lambda r: (r.get("full") or r.get("text") or "").strip()
    hit = [r for r in recs if body and (_same_text(body, said(r)) or (len(said(r)) >= 8 and said(r)[:40] in body))]
    if hit: return max(hit, key=lambda r: r["id"]) if len({r["from"].get("member") for r in hit}) == 1 else None
    return max(recs, key=lambda r: r["id"]) if recs and len({r["from"].get("member") for r in recs}) == 1 else None


def _same_text(quoted, sent):
    """引用的正文和发出去的正文对不对得上：引用会被截短，发出去的还可能多一行服务注，所以比开头。"""
    quoted, sent = quoted.strip(), sent.strip()
    return bool(quoted) and bool(sent) and (sent.startswith(quoted[:60]) or quoted.startswith(sent[:60]))


def open_in_chat(tk, key, kinds=None):
    """这个聊天里在等人回复的投递（待人回复清单）。"""
    return [r for r in load(tk) if r["status"] == "open" and r.get("chat") == key and (not kinds or r["kind"] in kinds)]


def answered(tk, rid):
    """一条请求回了：标成已回，同一个任务、同一个会话排队的下一条放出来。"""
    with lock(tk):
        recs = load(tk)
        rec = next((r for r in recs if r["id"] == rid), None)
        if not rec: return None
        rec["status"], rec["answered_at"] = "answered", time.time()
        _release(recs)
        save(tk, recs)
        return rec


def _close(recs, tid, status=("open",)):
    """任务没编号的请求标成已回（带编号的只按编号关）。返回关了哪些。"""
    hit = [r for r in recs if r["status"] in status and not r.get("q") and r["from"].get("task") == tid and r.get("need")]
    for r in hit: r["status"], r["answered_at"] = "answered", time.time()
    return hit


def close_task(tk, tid, can):
    """人的话写进了任务的收件箱：它没编号的、can 说这个人能答的请求，算回了。"""
    with lock(tk):
        recs = load(tk)
        if _close([r for r in recs if can(r)], tid): save(tk, recs)


def close_all(tk, tid):
    """失败后被取消的任务：它留下的要人回的请求全关，带编号的、还没发出去的也算，后面排队的放出来。"""
    with lock(tk):
        recs = load(tk)
        hit = [r for r in recs if r["from"].get("task") == tid and r.get("need") and r["status"] in ("open", "new", "queued")]
        for r in hit: r["status"], r["answered_at"] = "answered", time.time()
        if hit: _release(recs); save(tk, recs)
    for r in hit: tk.decide("请求关了", sender=r["from"]["ref"], category=r["kind"], why="任务取消了")


def close_ended(tk):
    """任务结束了（完成、失败、中断、取消）：挂着的没编号请求关掉，不再把短话当成它的答复；取消的，没发出去的也不发了。
    结束以后才发出去的（最后一轮输出里的 [投递]）照样发，发完再关；要接着说发 短名#N。"""
    ids = {r["from"]["task"] for r in load(tk) if r["status"] in ("open", "new") and r["from"].get("task")}
    end = {i: t["status"] for i in ids for t in [tk.load(i)] if t and t["status"] not in tk.ACTIVE + ("pending",)}
    if not end: return
    with lock(tk):
        recs = load(tk)
        hit = [r for i, st in end.items() for r in _close(recs, i, ("open", "new") if st == "cancelled" else ("open",))]
        for r in recs:   # #65：带编号的提问也关掉，不再挂在“要你处理”里；它的答复以后当普通消息给主控
            if r["status"] == "open" and r.get("q") and r.get("need") and r["from"].get("task") in end:
                r["status"], r["answered_at"] = "expired", time.time(); hit.append(r)
        if hit: save(tk, recs)
    for r in hit: tk.decide("请求关了", sender=r["from"]["ref"], category=r["kind"], why="任务已经" + tk.ended_label(end[r["from"]["task"]]))


def _release(recs, ended=()):
    """前面没有挂着的、正要发的，排队的第一条就放出来。ended：已经结束的任务，它挂着的问题还能按编号答，但不再挡后面的。返回放了几条。"""
    busy, n = {lane(r["from"]) for r in recs if r.get("q") and (r["status"] == "new" or r["status"] == "open" and r["from"].get("task") not in ended)}, 0
    for r in sorted((r for r in recs if r["status"] == "queued"), key=lambda r: r["id"]):
        if lane(r["from"]) not in busy: r["status"], n = "new", n + 1; busy.add(lane(r["from"]))
    return n


def release(tk):
    """每拍看一遍：没人挡着的放出来（升级前按发送方排的队、放行那一下没落盘的，都不会一直卡着）。"""
    if not any(r["status"] == "queued" for r in load(tk)): return
    with lock(tk):
        recs = load(tk)
        ids = {r["from"]["task"] for r in recs if r["status"] in ("queued", "open") and r["from"].get("task")}
        if _release(recs, {i for i in ids for t in [tk.load(i)] if t and t["status"] not in tk.ACTIVE + ("pending",)}): save(tk, recs)


# ---------- 防刷屏（方案 7.5）：进展限频、主人私聊限额。bridge 每拍送投递时调 ----------
def _lim(tk): return os.path.join(_dir(tk), "limits.json")


def limits(tk):
    try:
        with open(_lim(tk)) as f: return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"progress": {}, "owner": [], "digest": []}


def limits_save(tk, st):
    os.makedirs(_dir(tk), exist_ok=True)
    tk.fsio.write_json(_lim(tk), st)


def progress_key(tk, t):
    """进展按最终落到的聊天、按任务算；定时任务按每个定时任务、每天算。"""
    return f"sched:{t['schedule']}:{tk.tzfmt('%Y-%m-%d')}" if t.get("schedule") else f"task:{t['id']}"


def progress_gate(tk, t, text, now=None):
    """这条进展现在发不发：send 发；hold 没到间隔，留最新一条到点再发；drop 到了条数上限，只进记录。"""
    c, now = conf(tk.CFG), now or time.time()
    with lock(tk):
        st = limits(tk)
        p = st["progress"].setdefault(progress_key(tk, t), {"n": 0, "last": 0})
        if p["n"] >= c["progress_max"]:
            verdict = "drop"
        elif now - p["last"] < c["progress_gap_min"] * 60:
            if p.get("held"): tk.decide("进展合并", task=tk.ref(t), why="没到间隔，留最新一条，旧的只进记录", text=p["held"]["text"][:200])
            p["held"], verdict = {"task": t["id"], "text": text}, "hold"
        else:
            p.update(n=p["n"] + 1, last=now, held=None); verdict = "send"
        limits_save(tk, st)
    if verdict == "drop":
        tk.decide("进展限频", task=tk.ref(t), why=f"这个任务已经发了 {c['progress_max']} 条进展（delivery.progress_max），之后的只进记录", text=text[:200])
    elif verdict == "hold":
        tk.decide("进展限频", task=tk.ref(t), why=f"离上一条不到 {c['progress_gap_min']} 分钟，到点再发")
    return verdict


def progress_due(tk, now=None):
    """到点该补发的进展：[(任务号, 文字)]，取出即算发过。"""
    c, now, out, changed = conf(tk.CFG), now or time.time(), [], False
    with lock(tk):
        st = limits(tk)
        for k, p in st["progress"].items():
            t = tk.load(p["held"]["task"]) if p.get("held") else None
            if p.get("held") and (not t or t["status"] not in tk.ACTIVE):   # 任务已经结束：完成回报之后不再补发进展
                tk.decide("进展作废", task=p["held"]["task"], why="任务已经结束，留着的进展不发了"); p["held"] = None; changed = True
            elif p.get("held") and now - p["last"] >= c["progress_gap_min"] * 60:
                if p["n"] < c["progress_max"]:
                    out.append((p["held"]["task"], p["held"]["text"])); p.update(n=p["n"] + 1, last=now)
                p["held"] = None; changed = True
        if changed: limits_save(tk, st)   # 改了才写：原来每 5 秒把 limits.json 原样重写一遍（bot 空闲时也在写盘）
    return out


def owner_room(tk, now=None):
    """主人私聊这段时间还能不能再落一条（10 分钟 4 条、1 小时 12 条，服务告警不算）。"""
    c, now = conf(tk.CFG), now or time.time()
    ts = [x for x in limits(tk)["owner"] if now - x < 3600]
    return len([x for x in ts if now - x < 600]) < c["owner_per_10min"] and len(ts) < c["owner_per_hour"]


def owner_sent(tk, now=None):
    now = now or time.time()
    with lock(tk):
        st = limits(tk)
        st["owner"] = [x for x in st["owner"] if now - x < 3600] + [now]
        limits_save(tk, st)


def digest_add(tk, rec):
    with lock(tk):
        st = limits(tk)
        st["digest"].append({"head": head(rec), "text": tk.cut(rec["text"], 200), "id": rec["id"]})
        limits_save(tk, st)
    tk.decide("合并摘要", sender=rec["from"]["ref"], category=rec["kind"], why="主人私聊这段时间的条数到上限，不用回复的并进下一条摘要")


def digest_back(tk, dg):
    with lock(tk):
        st = limits(tk)
        st["digest"] = dg + st["digest"]
        limits_save(tk, st)


def digest_take(tk):
    with lock(tk):
        st = limits(tk)
        out, st["digest"] = st["digest"], []
        limits_save(tk, st)
    return out

