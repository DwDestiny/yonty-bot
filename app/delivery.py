#!/usr/bin/env python3
"""投递：发消息的一方自己选交给谁（方案第 7 节）。

Input:  tasks.py send、任务和主控回复里的 [投递 目标 类别] 标记；tk 是调用方按路径加载的 tasks 模块
Output: state/deliveries/records.json（每条投递和状态：new 待送、queued 排队、handing 交给会话还没处理完、open 等回复、sent 已送、answered 已回、
        held 进展留着到点再发、digest 并进给主人的摘要、dropped 只进记录）；state/deliveries/limits.json（进展和主人私聊的频率）；
        state/deliveries/seq.json（投递编号和请求编号 qN，只增不减，不随记录裁剪变）；
        决策日志（改投、拦下、去重、排队、限频）；任务收件箱；给发送方的回执文字
Pos:    tasks.py 和 bridge 共用。本模块只做判断和记账；真正发到 IM、排进会话队列的是 bridge.delivery_tick
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import hashlib, hmac, json, os, re, time

CATS = ("授权", "花钱", "方向", "动作", "进展", "节点", "完成", "问题", "留言")   # 存盘和比对是中文系统词；标记里英文写法在 file() 归一
REQ_MAX = 5000   # 同事派的任务发到主人私聊的请求最多多少字（两个渠道一条消息都装得下）
OWNER_CATS = ("授权", "花钱", "方向")
MEMBER = "成员"   # 投递目标“成员 名字”的目标词
NEED_REPLY = ("授权", "花钱", "方向", "动作", "问题")
DEFAULTS = {"max_hops": 3, "owner_max_chars": 300, "other_max_chars": 2000, "dedup_min": 30, "progress_gap_min": 10,
            "progress_max": 5, "owner_per_10min": 4, "owner_per_hour": 12, "pingpong_max": 3, "pingpong_min": 10, "merge_s": 120}
TARGETS = T('主人、派活人、聊天、主控、上级、成员 名字、短名#N、事 项目/事名、记录')


CC = None   # bridge 设：抄送账的记法 (谁, 方向, 正文)，真送到了才调（5.0 规格 12.8）
KEY = None   # bridge 进程启动时生成，只在它内存里：它写的投递记录带签名，送的时候只有签名对得上的才带主人身份

USED = set()   # 已经了结的签名（bridge 内存里）：状态不在签名里，了结的记录改回 new 再送不带主人身份


DIRECT_SEND_VIA = "direct_send"  # rec["via"] 四类值：cli / grant / perm / direct_send

def conf(cfg): return dict(DEFAULTS, **(cfg.get("delivery") or {}))


MAC_FIELDS = ("id", "ts", "from", "to", "kind", "text", "full", "hop", "need", "about", "im", "src_im", "direct",
              "note", "svc", "via", "grant", "q", "idem", "asker")


def _mac(rec):
    """记录里跟身份、去向、正文、回复编号有关的那几项做 MAC；状态、重试次数、送达时间这类可变的字段不签。"""
    if not KEY or not isinstance(rec, dict): return ""
    body = json.dumps([rec.get(k) for k in MAC_FIELDS], ensure_ascii=False, sort_keys=True, default=str)
    return hmac.new(KEY, body.encode(), hashlib.sha256).hexdigest()


def _mac_ok(rec):
    """签名和 MAC 字段对得上（只核 MAC，不查已用终态签名）：via、from.turn 等签名字段被改过返回 False。"""
    if not KEY or not isinstance(rec, dict): return False
    sig = rec.get("sig")
    if not isinstance(sig, str) or not sig: return False
    expect = _mac(rec)
    if not expect: return False
    return hmac.compare_digest(sig.encode("utf-8"), expect.encode("utf-8"))


def signed(rec):
    """这条记录是本进程（bridge）写的，没被改过，也不是送完又改回来的。"""
    if not KEY or not isinstance(rec, dict): return False
    sig = rec.get("sig")
    if not isinstance(sig, str) or not sig or sig in USED: return False
    return _mac_ok(rec)


def vouched_owner(rec):
    """这条投递送的时候能不能带主人身份：发送方是主人，而且是 bridge 自己写的（签名对得上）。
    命令行、任务进程在 bridge 外写的，手写进 records.json 的，改过字的，送完又改回 new 的，bridge 重启前写的，一律不带。"""
    fr = rec.get("from") if isinstance(rec, dict) else None
    return bool(isinstance(fr, dict) and fr.get("owner")) and signed(rec)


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
    for r in recs:   # 落盘时凡是终态的签名都记进 USED：到达终态不只走 update（answered/_close/close_all/close_ended 也直接改状态）
        sig = r.get("sig")
        if isinstance(sig, str) and sig and r.get("status") in _USED_STATUS: USED.add(sig)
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
    if o.get("key"): return o["key"]
    chans = tk._channels() if callable(getattr(tk, "_channels", None)) else None
    cls = (getattr(chans, "CHANNELS", None) or {}).get(o.get("channel"))   # 只读登记表的类和能力表，不建渠道对象：任务模块自己加载的这份登记表没绑服务，known() 会抛
    prefix = cls.caps.key_prefix if cls else ""   # 渠道没登记的不带前缀；登记表不在（命令行进程）照老规矩
    return prefix + ("p2p:" if o.get("chat_type") == "p2p" else "grp:") + o.get("chat_id", "")   # 缺 key 的老记录带上自己渠道的前缀（企微 wx:、假 IM fake:）


def task_sender(tk, t):
    return {"type": "schedule" if t.get("schedule") else "task", "task": t["id"], "ref": tk.ref(t), "hop": t.get("hop") or 0,
            "project": t.get("project"), "key": origin_key(t, tk), "owner": bool(t["requester"].get("owner")),
            "label": f"{tk.ref(t)}（{t['title'][:24]}）"}




UPPER = "上级"   # 成员的上级（主人或另一个成员）：成员任务往上交的写法，服务按成员档案算
def _canon_target(word):
    """投递目标输入归一成中文存盘词：中英文写法都认（i18n 协议词表），认不出返回空串。"""
    return _canon_word("deliver_target", word)


_I18N_C = [False]   # 同目录 i18n.py，整进程一份；False=还没找过，None=找不到（认不出英文输入，存盘词不受影响）


def _i18n_c():
    if _I18N_C[0] is False:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
        m = None
        if os.path.isfile(p):
            st = os.stat(p); k = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))   # 和 tasks、agents… 同一个键：同一份词表在同一实例里只执行一次
            m = sys.modules.get(k)
            if m is None:
                s = importlib.util.spec_from_file_location(k, p)
                m = importlib.util.module_from_spec(s); s.loader.exec_module(m); sys.modules[k] = m
        _I18N_C[0] = m
    return _I18N_C[0]


def _canon_word(ns, word):
    """协议词输入归一成中文存盘词：中英文写法都认；i18n 不在旁边或认不出返回空串。"""
    mod = _i18n_c()
    if not mod: return ""
    ident = mod.canon(ns, (word or "").strip())
    return mod.label(ns, ident, "zh") if ident else ""


def _canon_cat(word):
    return _canon_word("deliver_cat", word)


def _ack_alt():
    mod = _i18n_c()
    if mod: return mod.alt("mark", "ack", "doubt")
    return "|".join((bytes.fromhex("e694b6e588b0").decode(), bytes.fromhex("e5ad98e79691").decode(), "ack", "doubt"))   # i18n 不在旁边时的回退：收到 / 存疑 / ack / doubt


ACK_MARK_RE = re.compile(r"[ \t]*`?[ \t]*\[(?:" + _ack_alt() + r")\s*i\d+[^\]]*\][ \t]*`?[ \t]*", re.I)   # 内部确认标记的唯一真源（含可选反引号包裹）


def strip_ack_marks(text):
    """去掉内部确认标记（[收到 i1]、[存疑 i1 理由]、[ack i1]、[doubt i1 …]），折叠连续空行并去首尾空白。"""
    clean = ACK_MARK_RE.sub("", text or "")
    return re.sub(r"\n{3,}", "\n\n", clean).strip()


def _disp(ns, zh_word):
    """机器词（目标、类别）给人看：按实例语言取协议词表的显示写法；词表没有的原样。"""
    mod = _i18n_c()
    if not mod: return zh_word
    ident = mod.canon(ns, zh_word)
    if not ident: return zh_word
    try: lang = mod.language()
    except Exception: lang = "zh"
    return mod.label(ns, ident, lang) if lang == "en" else zh_word   # 中文实例原样（机器词即中文），一个字不变


def disp_target(w):
    return _disp("deliver_target", w)


def disp_cat(w):
    return _disp("deliver_cat", w)


def parse_target(s, sender):
    s = (s or "").strip()
    one = _canon_target(s)
    if one: s = one   # 目标词的英文写法归一成中文存盘词，后面统一按中文机器词认；认不出的 s 原样
    if s in ("主人", "派活人", "聊天", "主控", "记录"): return {"to": s}
    if s == UPPER: return {"to": UPPER}   # 5.0：成员的上级（主人或另一个成员），服务按成员档案算
    m = re.match(r"(成员|member)\s+(\S+)$", s, re.I)
    if m: return {"to": MEMBER, "name": m.group(2)}
    m = re.match(r"(?:事|thing)\s+([^/\s]+)/(.+)$", s, re.I)   # 事名可以带空格（默认事的英文写法 main line 就带）；机器归一在 thing_note
    if m: return {"to": "事", "project": m.group(1), "thing": m.group(2).strip()}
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
    cat = disp_cat(rec['kind'])   # 存盘的中文种类机器词按实例语言显示
    return f"[{rec['from']['ref']} · {cat} · q{rec['q']}]" if rec.get("q") else f"[{rec['from']['ref']} · {cat}]"




DIRECT_MAX, DIRECT_WIN_S = 10, 600   # 同一成员 10 分钟内最多直发主人多少条，再多的合成一条摘要


def member_task(tk, sender):
    """发送方是成员的任务（带成员名、成员在岗）就返回 (任务, 成员)，不是返回 (None, None)。"""
    t = tk.load(sender["task"]) if sender.get("task") else None
    m = tk.members.get(tk._me(), t.get("member")) if t and t.get("member") else None
    return (t, m) if m and m.get("status") == "active" else (None, None)


def direct(tk, t, kind, text, note="", idem="", svc=False, via=""):
    """5.0：成员的话原样直达主人（或派活的聊天）：登记一条 direct 记录，bridge 签名，delivery_tick 照原文发。
    不改投、不截断、不去重、不合并。from 放成员不放任务（任务结束了也能引用回复）。正文是成员交回或 send 的正文，note 是服务自己的话，另起一行小字。
    svc：服务自己的催办和提醒（规格 12.2）：正文是服务的话，发的时候不署成员的名，写明是哪个成员的哪个任务；不算成员的发言，不占 10 分钟 10 条的额度。
    没有 bridge 签名（命令行里调的）返回 None，调用方按老办法办。"""
    if not KEY: return None
    if not svc:
        clean = strip_ack_marks(text)
        text = clean or (text or "").strip()
    name, r = t["member"], t["requester"]   # name 是成员的键：from.member、ref 记键（引用回复、按编号找都按键），label 写名字
    sender = {"type": "member", "ref": name, "member": name, "tid": t["id"], "label": tk.members.name_of(tk._me(), name), "owner": False, "hop": 0, "turn": int(t.get("turn") or 0), "key": origin_key(t, tk), "project": t.get("project")}
    with lock(tk):
        recs = load(tk)
        if idem and any(x.get("idem") == idem for x in recs): return T('这条已经送过，不再送。')
        rec = {"id": _next_id(tk, recs), "ts": time.time(), "from": sender, "to": {"to": "主人"}, "kind": kind, "text": text, "full": text, "hop": 1,
               "need": kind in ("问题", "授权", "花钱", "方向"), "status": "new", "direct": True, "note": note or "", "idem": idem, **({"svc": True} if svc else {}),
               **({} if r.get("owner") else {"asker": {"id": r.get("id"), "channel": r.get("channel")}}),
               **({"via": via} if via else {})}
        rec["sig"] = _mac(rec)
        recs.append(rec); save(tk, recs)
    return T('已交给主人，下一拍原样发出。')


def _reply_sent(tk, t):
    """成员任务的 reply 确认送达后才记：同一轮收尾不再补发原始 done；turn 和 handover.at 都对得上才算。"""
    if isinstance(t, dict) and t.get("id"):
        tk.update(t["id"], _touch=False, reply_sent={"turn": int(t.get("turn") or 0), "at": time.time()})


def upper_gate(tk, sender, tg, kind, text, label, idem, reply_op=False):
    """成员任务的话往上交：上级是主人就原样直达，是成员就写进它的收件箱（它闲着就在它的线上起一轮）。返回回执，不是成员任务返回 None。
    reply_op：tasks.py reply 交来的（不是普通 send）：只有确认送达（direct 落盘、或成员收件箱真的收下）才记 reply_sent。"""
    t, m = member_task(tk, sender)
    if not t or tg["to"] not in ("主人", "派活人", "主控", "上级", MEMBER): return None
    M = tk.members
    dest = tg["name"] if tg["to"] == MEMBER else M.dest_of(tk._me(), m)   # tg["name"] 在 submit 里已经换成键
    if dest == M.OWNER_PARENT:
        r = direct(tk, t, kind, text, idem=idem, via=DIRECT_SEND_VIA)
        if r is None: return None
        if reply_op: _reply_sent(tk, t)
        if (m.get("perms") or {}).get("to") == "主人" and (lead := M.lead_of(tk._me(), m.get("project") or "", m.get("repo") or "")) and lead["name"] != m["name"]:
            M.deliver(tk._me(), lead["name"], T('{0} 直接发给主人了：{1}', M.display(m), text[:80]), {"sender_name": M.display(m), "owner": False, "initiator": tk.inherited_initiator(t)}, kind="留言", who=M.display(m), idem=f"cc-{idem}" if idem else "")
        return r
    return to_member(tk, f"{M.display(m)}（{kind}）", dest, kind, text, idem, who_name=M.display(m), initiator=tk.inherited_initiator(t), reply_op=reply_op, reply_t=t)


def to_member(tk, label, dest, kind, text, idem, who_name="", initiator=None, reply_op=False, reply_t=None):
    """写进成员 dest（键）的收件箱（kind=留言，署发送方，不带主人身份；它闲着就在它的线上起一轮）。返回回执。
    reply_op：tasks.py reply 交来的；只在确认送进在岗上级的收件箱（或同一请求已送过）后记 reply_sent，没送到绝不记。"""
    st, t2, msg = tk.members.deliver(tk._me(), dest, text, {"sender_name": who_name or label, "owner": False, **({"initiator": initiator} if tk.clean_initiator(initiator) else {})}, kind="留言", who=label, wake=True, idem=idem)
    if st not in ("inbox", "resumed", "fired", "dup"): return T('{0} 没送到（{1}）。别当成交过了：换个办法，或用 send --to 主人 --kind 问题 请主人定。', tk.members.name_of(tk._me(), dest), msg)   # 成员退场、项目没有主负责人
    if reply_op: _reply_sent(tk, reply_t)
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
    reply_op = bool((extra or {}).get("reply_op"))   # 内部标记：tasks.py reply 才带；不进记录、不进 MAC_FIELDS，也不改 ops.check 协议
    extra = {k: v for k, v in (extra or {}).items() if k != "reply_op"}
    hop = (sender.get("hop") or 0) if hop is None else hop
    ck = _canon_cat(kind)
    if ck: kind = ck
    if kind not in CATS: raise ValueError(T('类别只能是：{0}', T('、').join(disp_cat(x) for x in CATS)))   # 存盘词固定中文，摆给人看的按语言
    tg = parse_target(to_s, sender)
    if not tg: raise ValueError(T('目标只能是：{0}', TARGETS))
    late = ""
    if tg["to"] == MEMBER:   # 写的“成员 X”：经名字入口换成键再往下走。先认现在叫这个名字的在岗成员，认不到再当改名前的名字（照旧任务书、旧范围文件写的）；都没有就当场拒，话里列相近的名字
        k, late = tk.members.typed_target(tk._me(), tg["name"], tk.load(sender["task"]) if sender.get("task") else None)   # 按名字认到的成员比这个任务建得晚：不投给它（late 里说明）
        if not k and not late: raise ValueError(tk.members.missing(tk._me(), tg["name"]))
        tg["name"] = k
    text = (text or "").strip()
    if not text: raise ValueError(T('正文是空的'))
    if late:   # 任务书写下时指的不是它：交上级，回执里说清（写 =键 的明确指人，不走到这里）
        r = upper_gate(tk, sender, {"to": UPPER}, kind, text, sender.get("label"), (extra or {}).get("idem") or "", reply_op=reply_op)
        return f"{late}\n{r}" if r is not None else late
    if not (tg["to"] == "聊天" and kind == "进展"):   # 5.0：成员任务往上交（主人、派活人、主控、上级）：原样，不走下面的改投、截断、去重、排队
        if (r := upper_gate(tk, sender, tg, kind, text, sender.get("label"), (extra or {}).get("idem") or "", reply_op=reply_op)) is not None: return r
    if tg["to"] == UPPER:
        raise ValueError(T('目标 上级 只有成员的任务能写；别的往上交写 主控、主人'))
    if tg["to"] == MEMBER and sender["type"] == "ctrl": raise ValueError(T('主控不直接给成员写话：用 handoff --to 成员名，主人这条消息的原话送过去，要补背景写在标准输入里（不超过 300 字）'))
    if tg["to"] == MEMBER and not member_task(tk, sender)[0]: raise ValueError(T('目标 成员 名字 只有成员的任务能写；别的往上交写 主控、主人'))
    notes = []

    def reroute(new, why, **kv):
        tk.decide(T('改投'), sender=sender["ref"], category=kind, frm=tg["to"], to=new, why=why)
        notes.append(T('改投{0}（{1}）', disp_target(new) if isinstance(new, str) else new, why))   # 目标是机器词，显示才译
        tg.clear(); tg.update(kv or parse_target(new, sender))

    if tg["to"] == "主人" and kind not in OWNER_CATS:
        reroute({"动作": "派活人", "进展": "聊天"}.get(kind, "主控"), T('发给主人的只收授权、花钱、方向，{0}不归主人', disp_cat(kind)))
    if tg["to"] == "聊天" and kind != "进展":
        if member_task(tk, sender)[0]:   # 成员的任务：往上交，不叫醒主控
            reroute("上级", T('聊天只收进展，{0}交给上级', disp_cat(kind)))
            if (r := upper_gate(tk, sender, tg, kind, text, sender.get("label"), (extra or {}).get("idem") or "", reply_op=reply_op)) is not None: return "".join(n + T('；') for n in notes) + r
            if tg["to"] == UPPER: raise ValueError(T('目标 上级 只有成员的任务能写；别的往上交写 主控、主人'))
        else: reroute("主控", T('聊天只收进展，{0}交给主控', disp_cat(kind)))
    nh, now = hop + 1, time.time()   # 服务给每次投递的跳数自动加一：人发的消息触发的那一轮是 0
    lim_h = c["max_hops"]
    if nh > lim_h and tg["to"] in ("任务", "主控"):   # 只拦接着往智能体推的；给人、聊天、记录、档案的照送
        why = T('拦下：这是这条链的第 {0} 跳，超过上限 {1} 跳（delivery.max_hops）', nh, lim_h)
        if sender["type"] == "ctrl":   # 写给智能体的原话不转给主人（#109：主人收到写给成员的第三人称留言，看不懂）。退回主控，由它在这一轮的回复里用自己的话说
            who = tg.get("ref") or tg["to"]
            reroute("记录", why + T('，没送到{0}，只进了运行记录', who))
            notes.append(T('{0}收不到这条，也不会被叫起来，别说已经交给它了。流程要它接着办的话，在这一轮的回复里用你自己的话告诉{1}停在哪、要回什么（跳数、命令这些服务里的说法别写给人看）；人一说话就重新数跳数', who, getattr(tk, 'OWNER_NAME', '主人')))
        elif tg["to"] != "主控": reroute("主控", why + T('，停下交给主控'))
        else: tk.decide(T('超跳'), sender=sender["ref"], category=kind, why=why + T('，本来就是给主控的，照送')); notes.append(why + T('，照送主控'))
    a, b = node(sender), node(tg, True)
    if a and b and tg["to"] != "主控" and sender["type"] != "ctrl":
        n = len([r for r in load(tk) if now - r["ts"] < c["pingpong_min"] * 60 and {node(r["from"]), node(r["to"], True)} == {a, b}])
        if n >= c["pingpong_max"]:
            reroute("主控", T('拦下：{0} 和 {1} {2} 分钟内已经来回 {3} 次，停下交给主控', a, b, c['pingpong_min'], n))
    if tg["to"] == "任务":
        t2, _ = tk.resolve(tg["ref"])
        if not t2: raise ValueError(T('没有 {0} 这个任务', tg['ref']))
        if t2["status"] not in tk.ACTIVE:
            lead = tk.members.lead_of(tk._me(), t2.get("project") or "", t2.get("repo") or "")   # 结束了的任务：话交给它那个项目的主负责人，没有就交主控
            if sender["type"] == "ctrl": reroute("记录", T('{0} 已经结束，主控不直接给成员写话：用 handoff --to 成员名', tk.ref(t2)))   # 主控的话只走 handoff（原话 + 不超过 300 字的留言）
            elif lead: reroute(T('成员 {0}', tk.members.name_of(tk._me(), lead['name'])), T('{0} 已经结束，交给它那个项目的主负责人', tk.ref(t2)), to=MEMBER, name=lead["name"])
            else: reroute("主控", T('{0} 已经结束，它的项目没有主负责人，交给主控', tk.ref(t2)))
    if tg["to"] == MEMBER:   # 5.0：写进成员的收件箱（它闲着就在它的线上起一轮），当场办完，不排队
        src_t, _src_m = member_task(tk, sender)
        return "".join(n + T('；') for n in notes) + to_member(tk, sender.get("label") or sender["ref"], tg["name"], kind, text, (extra or {}).get("idem") or "",
                                                              initiator=tk.inherited_initiator(src_t) if src_t else None, reply_op=reply_op,
                                                              reply_t=tk.load(sender["task"]) if reply_op and sender.get("task") else None)
    full = text
    lim = c["owner_max_chars"] if tg["to"] in ("主人", "聊天") else c["other_max_chars"]
    if (extra or {}).get("im") or (extra or {}).get("voice"): lim = len(text)   # 人的答复不截，全文送到
    asker = tk.load(sender["task"]) if sender.get("task") else None
    dm = tg["to"] == "主人" and asker and not asker["requester"].get("owner")   # 同事派的任务找主人：发到主人私聊，主人别处看不到全文，不按 300 字截
    if dm: lim = max(lim, REQ_MAX)
    if len(text) > lim:
        if tg["to"] not in ("任务", "事", "记录"):   # 这三种收的是全文（事另有上限，回执里说）
            notes.append(T('没送全：正文 {0} 字，只送了前 {1} 字', len(full), lim))
            tk.decide(T('截短'), sender=sender["ref"], category=kind, why=T('正文 {0} 字，只送前 {1} 字', len(full), lim))
        text = tk.cut(text, lim) if dm else text[:lim] + (T('……（全文：/task {0}）', sender['ref']) if sender.get("task") else T('……（后面截掉了）'))
    need = (kind in NEED_REPLY) if need_reply is None else bool(need_reply)
    with lock(tk):
        recs = load(tk)
        if (extra or {}).get("idem") and any(r.get("idem") == extra["idem"] for r in recs):   # 重送的那一轮、重放的发件箱行：已经投过
            tk.decide(T('去重'), sender=sender["ref"], category=kind, why=T('{0} 已经投过', extra['idem']))
            return T('这条已经送过，不再送。')
        if not need and not (extra or {}).get("auto"):   # 服务补投的完成不去重：同一句结论可能是两次不同的失败
            if [r for r in recs if r["from"]["ref"] == sender["ref"] and r.get("full") == full and now - r["ts"] < c["dedup_min"] * 60]:
                tk.decide(T('去重'), sender=sender["ref"], category=kind, why=T('{0} 分钟内送过一样的话', c['dedup_min']))
                return "".join(n + T('；') for n in notes) + T('去重：{0} 分钟内已经送过一样的话，这条不再送。', c['dedup_min'])
        rec = dict(extra or {}, id=_next_id(tk, recs), ts=now, **{"from": sender}, to=tg, kind=kind,
                   text=text, full=full, hop=nh, need=need, status="new")
        receipt = T('已交给{0}', disp_target(tg['to'])) + (f" {tg.get('ref') or ''}" if tg["to"] == "任务" else "") + T('，下一拍送到。')   # 目标是机器词，显示才译
        if tg["to"] == "任务":
            t2, _ = tk.resolve(tg["ref"])
            n = tk.inbox_add(t2["id"], sender["label"], False, full, kind="留言", src=sender)
            tk.update(t2["id"], _touch=False, hop=max(t2.get("hop") or 0, nh))   # 任务再往外投时从这一跳接着数
            rec["status"] = "sent"
            receipt = T('已进 {0} 的收件箱（i{1}），按留言：投递不算指令，不叫醒它；要下指令用 tasks.py instruct --task 短名#N。', tk.ref(t2), n)
        elif tg["to"] == "事":
            ok = tk.thing_note(tg["project"], tg["thing"], sender["label"], full)
            rec["status"] = "sent"
            receipt = T('已写进那件事档案的别处留言，下次谁接这件事都看得到。') + (
                T('没写全：正文 {0} 字，只留了前 {1} 字。', len(full), tk.NOTE_MAX) if len(full) > tk.NOTE_MAX else "") if ok else T('没有这件事，只记进了运行记录。')
        elif tg["to"] == "记录":
            tk.decide("记录", sender=sender["ref"], category=kind, text=full[:500]); rec["status"] = "sent"; receipt = T('记进运行记录了。')
        elif need and (tg["to"] == "主人" or (tg["to"] == "派活人" and not sender.get("task"))):   # 会话发给“派活人”的也是发给主人，没编号就没有关它的写法
            mine = [r for r in recs if r["from"]["ref"] == sender["ref"] and r.get("q")]
            rec["q"] = tk.fsio.bump(_seq(tk), "q:" + sender["ref"], [r["q"] for r in mine])
            ahead = [r for r in mine if lane(r["from"]) == lane(sender) and r["status"] in ("new", "queued", "open")]
            if ahead:
                rec["status"] = "queued"
                who = T('每个任务') if sender.get("task") else T('每个会话')
                receipt = (T('排在第 {0} 条（编号 {1}）：{2}同一时间只挂一条请求在主人那里，前一条回了再发。先做别的。', len(ahead) + 1, qid(sender, rec['q']), who))
                tk.decide(T('排队'), sender=sender["ref"], category=kind, why=T('排在第 {0}', len(ahead) + 1))
            else:
                receipt = T('下一拍发给主人（编号 {0}）。主人的回复会进你的收件箱，先做别的。', qid(sender, rec['q']))
        if KEY: rec["sig"] = _mac(rec)   # 等 q 等所有 MAC_FIELDS 字段定稿后再签
        recs.append(rec); save(tk, recs)
    return "".join(n + T('；') for n in notes) + receipt


_USED_STATUS = ("sent", "answered", "dropped", "digest", "expired")   # 终态：签名不再能重放；new、handing、open 等回复期间仍允许 signed(cur) 为 True


def update(tk, rid, **kv):
    with lock(tk):
        recs = load(tk)
        for r in recs:
            if r["id"] == rid:
                old_sig = r.get("sig")
                r.update(kv)
                if isinstance(old_sig, str) and old_sig and r.get("status") in _USED_STATUS: USED.add(old_sig)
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
    for r in hit: tk.decide(T('请求关了'), sender=r["from"]["ref"], category=r["kind"], why=T('任务取消了'))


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
    for r in hit: tk.decide(T('请求关了'), sender=r["from"]["ref"], category=r["kind"], why=T('任务已经') + tk.ended_label(end[r["from"]["task"]]))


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
            if p.get("held"): tk.decide(T('进展合并'), task=tk.ref(t), why=T('没到间隔，留最新一条，旧的只进记录'), text=p["held"]["text"][:200])
            p["held"], verdict = {"task": t["id"], "text": text}, "hold"
        else:
            p.update(n=p["n"] + 1, last=now, held=None); verdict = "send"
        limits_save(tk, st)
    if verdict == "drop":
        tk.decide(T('进展限频'), task=tk.ref(t), why=T('这个任务已经发了 {0} 条进展（delivery.progress_max），之后的只进记录', c['progress_max']), text=text[:200])
    elif verdict == "hold":
        tk.decide(T('进展限频'), task=tk.ref(t), why=T('离上一条不到 {0} 分钟，到点再发', c['progress_gap_min']))
    return verdict


def progress_due(tk, now=None):
    """到点该补发的进展：[(任务号, 文字)]，取出即算发过。"""
    c, now, out, changed = conf(tk.CFG), now or time.time(), [], False
    with lock(tk):
        st = limits(tk)
        for k, p in st["progress"].items():
            t = tk.load(p["held"]["task"]) if p.get("held") else None
            if p.get("held") and (not t or t["status"] not in tk.ACTIVE):   # 任务已经结束：完成回报之后不再补发进展
                tk.decide(T('进展作废'), task=p["held"]["task"], why=T('任务已经结束，留着的进展不发了')); p["held"] = None; changed = True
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
    tk.decide(T('合并摘要'), sender=rec["from"]["ref"], category=rec["kind"], why=T('主人私聊这段时间的条数到上限，不用回复的并进下一条摘要'))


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



def has_explicit_direct(tk, t, kinds=("完成",), recs=None):
    """本轮是否已经显式直达完成：供 Wave 2 bridge_relay.human_event_action 判定本轮是否已显式直达完成。
    只认 via=DIRECT_SEND_VIA 的 direct 记录：本轮（from.turn == t.turn）、非服务催办（svc）、未 dropped、
    类别在 kinds 里、且不早于 handover.at。传 recs 时直接用已加载记录，不再读盘。"""
    rows = load(tk) if recs is None else recs
    turn = int(t.get("turn") or 0)
    ho_at = float((t.get("handover") or {}).get("at") or 0)
    for x in (rows or []):
        if not x.get("direct"):
            continue
        if KEY and not _mac_ok(x):
            continue
        if x.get("svc"):
            continue
        if x.get("status") == "dropped":
            continue
        if x.get("via") != DIRECT_SEND_VIA:
            continue
        fr = x.get("from") or {}
        if fr.get("tid") != t["id"]:
            continue
        if int(fr.get("turn", -1)) != turn:
            continue
        if x.get("kind") not in kinds:
            continue
        if ho_at > 0 and float(x.get("ts") or 0) < ho_at:
            continue
        return True
    return False
