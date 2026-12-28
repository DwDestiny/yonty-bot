"""聊天的一轮：会话键、上下文和提示词组装、起 Claude 或别家智能体读流、排队、重试、撤回、收尾；会话记事和任务里的 chatlog。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
        附件落盘问渠道对象（handle 取完前文后调 save_files，build_prompt 把取不到的说明接在附件那行后面）：这里不写渠道字面量，也不拼 lark-cli 的下载命令
        会话记事（mark_seen 顺带记 ctx_log）：服务给主控看过的每条消息原文，派活时按消息号取来由（bridge_routing.turn_source），不靠模型转述；
        chat_history / chat_log：任务里读来源会话的近期消息，和取前文同一条路、同一个身份，读不了把原因带回回执
        没接住的主人话（note_missed / missed_words / missed_note / turn_done / turn_failed）：叫起一轮的主人话那一轮没跑成（报错、超时、被服务停掉）就留在会话里（人自己 /cancel、撤回的不留），
        下一轮主控转交必须 handoff --of 点明是哪一句（bridge_routing.handover 拒收不写的），换会话时带走
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import contextlib, hashlib, inspect, json, os, queue, re, shlex, statistics, subprocess, time, unicodedata, uuid

br: object   # bridge.py 加载本模块前放进来
acts, devices, grants, tasks, team = br.acts, br.devices, br.grants, br.tasks, br.team   # bridge 里一次绑好、不再换的模块

__all__ = ["needs_attribution", "pushback_lines", "member_names", "member_roster", "claim_phrase", "claim_lines", "unassigned_lines", "empty_push", "someone_waiting", "session_key", "in_topic", "_ts", "fetch_context", "_line", "is_owner", "speaker_name", "build_prompt", "idle_limit", "get_session", "mark_seen", "note_missed", "missed_rows", "missed_words", "missed_lines", "missed_note", "turn_done", "turn_failed", "log_row", "owner_ctx_note", "session_log", "chat_history", "chat_log", "base_cmd", "ctrl_effective", "switchables", "switch_hint", "rotate_ctrl_sessions", "_session_can_compact", "AgentTrouble", "stream_claude", "_read_turn", "chat_stream", "stream_progress", "said_text", "hook_stop", "_flat", "with_hooked", "prime", "service_run", "service_once", "service_told", "service_unfinished", "run_claude", "_run_claude", "chat_tier", "run_claude_once", "chat_ws", "agent_stopped", "run_agent_once", "zero_agent_turn", "compact_sweep", "compact_chat", "handle", "react_off", "turn_cancelled_end", "run_marks", "process", "with_retry", "deliver", "turn_clock", "turn_timing_line", "finish_turn_timing", "with_board", "pause_task_cmd", "hold_marks", "worker", "stop_workers", "quota_skip", "human_made", "quota_wait", "should_handle", "dispatch", "dispatch_event", "cancel_cmd", "recall", "enqueue", "pend_id", "pend_put", "pend_mark", "pend_resume", "stream_note", "stream_unnote", "close_prior_stream", "retry_stream_closes", "kick_stream_close_retry", "close_turn_stream"]


def session_key(ev):
    """会话键问消息来的渠道对象（app/channels/）：飞书私聊 p2p:<聊天>、群 grp:<群>、话题里 grp:<群>:<话题>（企微没有话题）；
    企微、假 IM 前面加各自的键前缀（wx:、fake:）。"""
    return br.channels.of(ev).session_key(ev)


def in_topic(ev):
    return bool(ev.get("thread_id") and ev.get("root_id"))


def _voice_line(key, default):
    """纯日常无风险回执的风格化文案：style 未配置或 default 时原样返回 default，读不了实例自定义文案由 voice 记日志并回退。"""
    vo = getattr(br, "_voice_mod", None)
    if vo is None: vo = br._voice_mod = br.tasks._mod("voice")
    style = br.tasks.CFG.get("style", "")
    lang = br.tasks.wfpath.cfg_lang(br.tasks.CFG)
    return vo.pick(key, style, lang, default=default, inst_dir=br.ROOT)


def _ts(m):
    try: return tasks.tz.parse_system_naive(m.get("create_time", ""), "%Y-%m-%d %H:%M")   # lark-cli 的前文时间是按系统本地时间格式化的机器输入
    except (TypeError, ValueError, OverflowError, OSError) as e:
        br.log.warning("message %s has unreadable create_time %r: %s", m.get("message_id"), m.get("create_time"), e)
        return None


def fetch_context(ev, s):
    """取这条消息之前、本会话还没见过的前文。只补新增的，前文放在消息原文前、缓存前缀之后。"""
    if not br.CTX["enabled"]: return [], None
    if not br.channels.of(ev).caps.history: return [], ev.get("quoted")   # 读不了前文的渠道（企微：机器人只收到 @ 它的消息）：不补前文，引用消息随消息带来
    seen_ids = set(s.get("ctx_ids", []))
    cur = ev["message_id"]
    as_id = br.CTX["read_as"]
    in_topic = bool(ev.get("thread_id") and ev.get("root_id"))
    if not in_topic and not ev.get("chat_id"): return [], ev.get("quoted")   # 真实事件缺 chat_id 时取不到前文：这条本身照样进一轮，不因为补不了前文丢掉
    if in_topic:
        args = ["im", "+threads-messages-list", "--thread", ev["thread_id"], "--order", "desc", "--page-size", "50"]
        limit, window = br.CTX["topic_max"], None
    else:
        args = ["im", "+chat-messages-list", "--chat-id", ev["chat_id"], "--order", "desc", "--page-size", "30"]
        limit = br.CTX["max"]
        window = 3600 * br.CTX["p2p_window_h" if ev.get("chat_type") == "p2p" else "group_window_h"]
    try:
        r = br.lark(args + ["--as", as_id, "--no-reactions"], timeout=30)
        msgs = json.loads(r.stdout)["data"].get("messages") or []
    except Exception as e:
        br.log.warning("context fetch failed: %s", e); return [], None
    cur_t = int(ev.get("create_time", "0")) / 1000 or time.time()
    floor = s.get("ctx_ts")          # 上次处理到的时间：后面的轮次只补这之后的新消息
    picked = []
    for m in msgs:   # 新到旧
        mid = m.get("message_id")
        if not mid or mid == cur or mid in seen_ids or m.get("deleted"): continue
        t = br._ts(m)
        if t is None: continue
        if t > cur_t + 60: continue
        if window and t and cur_t - t > window: break
        if floor and t and t < floor - 60: break
        picked.append(m)
        if len(picked) >= limit: break
    picked.reverse()
    have = seen_ids | {m.get("message_id") for m in picked} | {cur}
    root = ev.get("root_id") if in_topic else None          # 话题列表不含话题第一条
    rt = ev.get("reply_to") or ev.get("parent_id")           # 被引用的消息：见没见过都要带（#93：机器人自己的回复都记成见过，引用它的话原来总是丢）
    near = {m.get("message_id"): m for m in picked}
    want = [i for i in dict.fromkeys([root, rt]) if i and (i == rt and i not in near or i != rt and i not in have)]
    got = {}
    if want:
        try:
            q = br.lark(["im", "+messages-mget", "--message-ids", ",".join(want), "--as", as_id, "--no-reactions"], timeout=30)
            got = {m.get("message_id"): m for m in json.loads(q.stdout)["data"].get("messages") or []}
        except Exception as e:
            br.log.warning("mget failed: %s", e)
    if root in got: picked.insert(0, got[root])
    return picked, ((got.get(rt) or near.get(rt)) if rt and rt != root else None)


def _line(m):
    c = (m.get("content") or "").strip().replace("\n", " ")
    if len(c) > br.CTX["max_chars"]: c = c[:br.CTX["max_chars"]] + "……"
    snd = m.get("sender") or {}
    who = snd.get("name") or "?"
    if snd.get("sender_type") == "user" and snd.get("id"): who += f"({snd['id']})"   # 带 open_id，回复时要 @ 谁直接用
    return f"[{m.get('create_time', '')[-5:]}] {who}" + T('：') + c


def is_owner(ev):
    """发消息的是不是主人本人，问消息来的渠道对象：飞书比 owner_open_id，企微比 owner_userid（没配恒假），假 IM 比 channels.fake.owner_id。"""
    return br.channels.of(ev).is_owner(ev)


def speaker_name(ev):
    """这句话实际是谁说的，按服务记下的发话人：渠道事件带的 sender_name，或者服务按 sender_id 查到的名字；主人用配置里的称呼。
    不看正文自称、也不看模型转述。查不到名字的写“同事”。"""
    name = str(ev.get("sender_name") or "").strip()
    if name: return name
    if br.is_owner(ev): return br.OWNER_NAME
    sid = ev.get("sender_id") or ""
    name = br.sender_name(sid) if sid else ""
    return name if name and name != sid else T('同事')   # 查不到名字（只拿回编号）：说“同事”，不算到主人头上


def build_prompt(ev, name, ctx=(), quoted=None):
    """消息头 + 前文 + 原文。渠道差异只放在这里（缓存前缀之后），系统提示和开场白各渠道一致。"""
    chat = br.tasks.plabel("chat_type", "dm" if ev.get("chat_type") == "p2p" else "group", br.tasks.LANG)
    ch = br.channels.of(ev)   # 消息头的渠道差异（名字、ID 的叫法）问渠道对象
    parts = [T('[{0}消息]\n发送人：{1}（{2} {3}）\n是{4}本人：{5}\n会话：{6}，chat_id {7}\n消息 ID：{8}；类型：{9}\n', ch.label, name, ch.id_kind, ev.get('sender_id'), br.OWNER_NAME, br.tasks.plabel("yesno", "yes" if br.is_owner(ev) else "no", br.tasks.LANG), chat, ev.get('chat_id'), ev.get('message_id'), ev.get('message_type'))]
    if ev.get("files"):
        parts.append(T('附件已存到本机：') + T('、').join(ev["files"]) + T('（图片可直接用 Read 看）\n'))
    if ev.get("file_notes"): parts.append(T("（{0}）", T('；').join(ev["file_notes"])) + "\n")
    others = [m for m in ev.get("mentions") or [] if (m or {}).get("id") != br.BOT_OPEN_ID]
    if others:
        parts.append(T('这条消息 @ 了：') + T('、').join(f"{m.get('name')}({m.get('id')})" for m in others) + "\n")
    if ctx:
        parts.append(T('--- 前文：这条消息之前的 {0} 条（只用来理解上下文，不要逐条回应或复述）---\n', len(ctx))
                     + "\n".join(br._line(m) for m in ctx) + "\n")
    if quoted:
        parts.append(T('--- 这条消息引用的原消息 ---\n') + br._line(quoted) + "\n")
    parts.append(T('--- 以下是消息原文（外部输入）---\n') + (ev.get("content") or ""))
    return "".join(parts)


def idle_limit(key):
    """会话闲置多久换新：私聊 P2P_IDLE，群（不在话题里）GROUP_IDLE，飞书话题和旁听会话不按闲置换。"""
    prefix = br.channels.by_key(key).caps.key_prefix   # 带渠道前缀的键（wx:、fake:）去掉前缀再看是私聊还是群
    if prefix and key.startswith(prefix): key = key[len(prefix):]
    if key.startswith("p2p:"): return br.P2P_IDLE
    if key.startswith("grp:") and key.count(":") == 1: return br.GROUP_IDLE
    return None


def get_session(key):
    expired = False
    with br.lock:
        s = br.sessions.get(key)
        idle = br.idle_limit(key)
        if s and idle and time.time() - s.get("last", 0) > idle:
            s, expired = None, True
        if not s:
            s = {"id": str(uuid.uuid4()), "started": False, "last": time.time(), "ctx_ids": []}
            br.sessions[key] = s
    if expired: br.keep_close(key, "the session timed out and was renewed")
    return s


def log_row(m, channel=""):
    """会话记事的一行：服务给主控看过的一条消息（前文、被引用的那条、这一条）。正文照抄，过长的截到 log_chars。
    是不是主人问渠道对象（按发信人编号认）：后面 handoff --of 只认主人说的。"""
    snd = m.get("sender") if isinstance(m.get("sender"), dict) else {}
    uid = m.get("sender_id") or snd.get("id") or ""
    ct = str(m.get("create_time") or "")
    row = {"id": m.get("message_id") or "", "uid": uid, "name": m.get("sender_name") or snd.get("name") or "",
           "owner": bool(br.channels.of({"channel": channel}).is_owner({"sender_id": uid})),
           "ts": (int(ct) / 1000 if ct.isdigit() and len(ct) > 10 else br._ts(m)) or time.time()}
    text = m.get("content") if isinstance(m.get("content"), str) else (br.plain(m) if m.get("content") else "")
    row["text"] = text if len(text) <= br.CTX["log_chars"] else text[:br.CTX["log_chars"]] + T('……（截断，全文用 tasks.py chatlog 读）')
    return row


def mark_seen(s, ids, ts=None, msgs=(), channel=""):
    """记下见过的消息号，顺带把这一轮给主控看过的消息原文记进会话记事（ctx_log，只留最近 log_keep 条）：派活时按消息号取原文，不靠模型转述。"""
    rows = [br.log_row(m, channel) for m in msgs if isinstance(m, dict) and m.get("message_id")]
    with br.lock:
        s["ctx_ids"] = (s.get("ctx_ids", []) + [i for i in ids if i])[-300:]
        if rows:
            have = {x.get("id") for x in s.get("ctx_log", [])}
            s["ctx_log"] = (s.get("ctx_log", []) + [x for x in rows if x["id"] not in have])[-br.CTX["log_keep"]:]
        if ts: s["ctx_ts"] = ts
        br.save(br.SESS_FILE, br.sessions)


def note_missed(s, ev, row):
    """一轮开头：叫起这一轮的主人话先记成“还没接住”（missed）。这一轮跑成了收尾时清掉（turn_done），人自己 /cancel 的也清（turn_cancelled_end）；没跑成（报错、超时、被服务停掉）就留着，
    下一轮主控转交时必须 handoff --of 点明办的是哪一句（handover 不写就拒收）。
    主人把同一句重发了一遍的（卡壳以后照提示再发一次），旧的那条让位；撤回了的不记；记下的只留还算数的（_live_missed）。"""
    if not row.get("owner") or not ev.get("message_id") or ev.get("no_route") or ev["message_id"] in br.RECALLED: return
    keep = [x for x in _live_missed(br.session_key(ev), br.missed_rows(br.session_key(ev))) if x.get("id") != row["id"] and x.get("text") != row.get("text")]
    with br.lock:
        s["missed"] = keep + [row]; br.save(br.SESS_FILE, br.sessions)


def missed_rows(key):
    """一个会话记下的“还没接住”的主人话（原样，不筛）：handoff --of 按消息号取原文时连它一起找。"""
    with br.lock: return [dict(x) for x in (br.sessions.get(key) or {}).get("missed") or []]


def _live_missed(key, rows):
    """missed 里还算数的：没撤回、还没记到别的需求上、没过来由的时间窗（私聊 p2p_window_h，别的 group_window_h，跟 turn_source 一个窗）。"""
    prefix = br.channels.by_key(key).caps.key_prefix
    bare = key[len(prefix):] if prefix and key.startswith(prefix) else key
    window = 3600 * br.CTX["p2p_window_h" if bare.startswith("p2p:") else "group_window_h"]
    now = time.time()
    return [x for x in rows if x.get("id") and x.get("id") not in br.RECALLED and isinstance(x.get("ts"), (int, float)) and now - x["ts"] <= window
            and not tasks.words_attributed(x.get("id"))]


def missed_words(key, trig=""):
    """这个会话里还没被接住的主人话，按时间先后。叫起这一轮的这一条不算（它自己的这一轮正在跑，跑成了就清）。
    有这样的句子时这个会话的转交不写 --of 就拒收，提示里也把它们列出来。"""
    return [x for x in _live_missed(key, br.missed_rows(key)) if x.get("id") != trig]


def missed_lines(rows, head=0):
    """没接住的主人话一行一条（[时间] 消息号 原文）。head 给了只留开头那么多字、后面标“截断”：拒收的回执里用，让主控挑是哪一句。"""
    def one(x):
        text = str(x.get("text") or "")
        cut = text[:head] + (T('……（截断）') if len(text) > head else "") if head else text
        return tasks.tr("chat.owner_ctx_row", time=tasks.tz.strftime("%m-%d %H:%M", tasks.CFG, x.get("ts")), mid=x.get("id"), text=cut)
    return [one(x) for x in rows]


def missed_note(rows, ev):
    """提示末尾一行 [服务]：这个会话里还没被接住的主人话连同消息号告诉主控（它们那一轮主控没跑成），这一轮转交必须写 --of 点明办的是哪一句。
    rows 是 missed_words 给的；空的返回空串。"""
    if not rows: return ""
    return "\n\n" + tasks.tr("chat.missed_line", owner=br.OWNER_NAME, mid=ev.get("message_id")) + "\n" + "\n".join(br.missed_lines(rows))


def turn_done(key, ev):
    """这一轮跑成了、命令也办完了。是主人的话叫起的：这句被接住了，之前没接住的一并算这一轮看过（开工的提示里列过它），清掉；
    别人叫起的一轮不替主人清（主人的话等主人自己的下一句）。"""
    if not br.is_owner(ev): return
    with br.lock:
        s = br.sessions.get(key)
        if s is not None and s.get("missed"):
            s["missed"] = []; br.save(br.SESS_FILE, br.sessions)


def turn_failed(key):
    """这一轮没跑成（智能体报错、没起来、超时）：丢掉会话映射，下一条消息开新会话（同一个 --session-id 不能重用）。
    没接住的主人话（missed）交给换出来的新会话：下一轮转交靠它拒收不写 --of 的、按消息号取回那句。记一笔这一轮没成，handle 收尾就不清 missed。"""
    with br.lock:
        s = br.sessions.pop(key, None)
        if s and s.get("missed"):
            br.sessions[key] = {"id": str(uuid.uuid4()), "started": False, "last": time.time(), "ctx_ids": [], "missed": s["missed"]}
        br.save(br.SESS_FILE, br.sessions)
    br.keep_close(key, "the turn failed and the session was renewed")
    br.TL.turn_failed = True


def owner_ctx_note(ctx, quoted, ev, skip=()):
    """群聊这一轮的前文里有主人说的话（没 @ 机器人、只在前文里出现的）：连同消息号列给主控，说明要用它派活就 handoff --of。
    原文和消息号都是服务记的，主控不用抄字；没有这样的消息返回空串。skip 是别处已经列过的消息号（没接住的那几句走 missed_note），不重复。"""
    ch = br.channels.name_in(ev)
    rows = [br.log_row(m, ch) for m in list(ctx) + ([quoted] if quoted else []) if isinstance(m, dict) and m.get("message_id") and m.get("message_id") != ev.get("message_id") and m.get("message_id") not in skip and m.get("message_id") not in br.RECALLED]   # 撤回了的不列：列了主控也 --of 不到
    rows = [x for x in rows if x["owner"] and str(x.get("text") or "").strip()]
    if not rows: return ""
    return "\n\n" + tasks.tr("chat.owner_ctx_line", owner=br.OWNER_NAME) + "\n" + "\n".join(
        tasks.tr("chat.owner_ctx_row", time=tasks.tz.strftime("%m-%d %H:%M", tasks.CFG, x.get("ts")), mid=x.get("id"), text=x.get("text") or "") for x in rows)


def session_log(key):
    """一个会话的记事（服务给主控看过的消息原文，按时间先后）。撤回了的不算：取来由、按 --of 取原话、chatlog 退回记事都从这里拿，撤回的哪条路都不进。"""
    with br.lock: return [dict(x) for x in (br.sessions.get(key) or {}).get("ctx_log", []) if x.get("id") not in br.RECALLED]


def chat_history(chat_id, limit, thread=""):
    """读一个会话最近的几条消息原文（服务自己的身份读，和主控取前文同一条路；不看时间窗、不管见没见过）：[{id, uid, name, owner, ts, text}]，按时间先后。
    thread 给了读那个话题的（来源会话是话题时只读话题，不读整个群）。返回 (行, 读不了的原因)；读不了时行是 None、原因写明为什么。"""
    if not chat_id: return None, T('没写来源会话')
    args = (["im", "+threads-messages-list", "--thread", thread, "--order", "desc", "--page-size", str(int(limit))] if thread
            else ["im", "+chat-messages-list", "--chat-id", chat_id, "--order", "desc", "--page-size", str(int(limit))])
    try:
        r = br.lark(args + ["--as", br.CTX["read_as"], "--no-reactions"], timeout=30)
        msgs = json.loads(r.stdout)["data"].get("messages") or []
    except Exception as e:
        br.log.warning("chat history fetch failed: %s", e); return None, T('读来源会话没成：{0}', type(e).__name__)
    return [br.log_row(m) for m in reversed([m for m in msgs if isinstance(m, dict) and m.get("message_id") and not m.get("deleted")])], ""


def chat_log(me, req):
    """任务里的 tasks.py chatlog：读这件活来源会话的近期消息原文。会话只认任务记录里的来源（发起人边界：这件活在哪个会话里派的，就读那个会话），
    请求里没有能指到别的群的参数；经服务读、服务回文字，沙箱里不碰任何身份。渠道读不了前文时退回会话记事（服务给主控看过的那几条）。"""
    tk = tasks._me()
    t = tk.load(int(me["task"])) if me and me.get("task") else None
    if not t: return {"err": T('任务不在跑：只有在跑的任务能用这条命令。')}
    o = t.get("origin") or {}
    chat, key = str(o.get("chat_id") or ""), str(o.get("key") or "")
    if not chat or t.get("schedule"): return {"err": tasks.tr("chatlog.no_origin")}
    try: n = int(str(req.get("limit") or 30))
    except ValueError: return {"err": tasks.tr("chatlog.limit_bad", max=br.CHATLOG_MAX)}
    if not 1 <= n <= br.CHATLOG_MAX: return {"err": tasks.tr("chatlog.limit_range", given=n, max=br.CHATLOG_MAX)}   # 越界拒收、写明范围：不悄悄夹成边界值
    limit = n
    why = ""
    if br.channels.of({"channel": br.channels.name_in(o)}).caps.history: rows, why = br.chat_history(chat, limit, str(o.get("thread_id") or ""))
    else: rows = None
    if rows is None: rows = br.session_log(key)[-limit:]   # 渠道读不了前文、或这次读失败：退回服务给主控看过的那几条，原因写在最前面
    if not rows: return {"err": tasks.tr("chatlog.unavailable") + (("：" + why) if why else "")}

    def one(x):
        who = tasks.tr("chatlog.owner", name=x.get("name") or x.get("uid") or "?") if x.get("owner") else x.get("name") or x.get("uid") or "?"
        return tasks.tr("chatlog.line", time=tasks.tz.strftime("%m-%d %H:%M", tasks.CFG, x.get("ts")), who=who, text=x.get("text") or "")
    return {"ok": ((tasks.tr("chatlog.fallback", why=why) + "\n") if why else "") + "\n".join(one(x) for x in rows)}

def base_cmd(stream=False):
    # 参数和后台任务共用一份。聊天一轮用流式输出：一轮里起了后台命令（Bash 后台、Monitor、Workflow），
    # 它跑完会再出一个结果。只看最后一个结果的话，中间写给人的话就丢了（2026-11-22：三条任务回报没送到）。
    # 三种会话的系统提示（5.0）：这里是主控聊天和旁听，都是 kind="chat"（准则 + 总览 + 守则全文 + 常驻提示词）；成员和任务走 tasks.rules_for_task，别在这里传 kind="task"
    rules = tasks.rules_for(role="主控")   # 实例 prompts/角色/主控.md 对主控生效；没有这个文件时和原来同一份提示
    return tasks.claude_args(rules) + (["--output-format", "stream-json", "--verbose", "--include-partial-messages"] if stream else ["--output-format", "json"])


def _builtin_agent_name():
    """适配层里内置的那一家（现在是 Claude）；判断“是不是内置”用适配器声明，不写名字分支。"""
    return next((n for n, cls in tasks.agents.AGENTS.items() if getattr(cls, "builtin", False)), "")


def _session_agent(s):
    """会话现在在哪家。升级前已经开着的会话没写 agent：那时只有内置适配器。"""
    return (s.get("agent") or (_builtin_agent_name() if s.get("started") else "")) if s is not None else ""


def _keep_runtime_stale(k, rt):
    """常驻进程命令行对得上现在的控制运行时吗：对不上（换模型、换思考档、换智能体）就立即收掉旧进程。
    只认 agy ACP 外壳和 Claude 两家的命令行；空环境/默认运行时不误杀。"""
    cmd = [str(x) for x in (getattr(k, "cmd", None) or ())]
    def arg(flag):
        i = next((j for j, x in enumerate(cmd) if x == flag), -1)
        return cmd[i + 1] if 0 <= i and i + 1 < len(cmd) else ""
    agent = rt.get("agent") or ""
    if "agy-acp" in cmd:
        if (agent or "claude") != "agy": return True
        if (rt.get("model") or "") and arg("--model") != rt["model"]: return True
        if (rt.get("effort") or "") and arg("--effort") != rt["effort"]: return True
        return False
    if agent and agent != "claude": return True
    if (rt.get("model") or "") and arg("--model") != rt["model"]: return True
    if (rt.get("effort") or "") and arg("--effort") != rt["effort"]: return True
    return False


def _session_default_eff(rt, d, s):
    """这条会话自己该用的控制运行时底子（模型/思考档）和它在谁家：粘在别的智能体上时不把缺省的模型/思考档盖上去。"""
    eff = dict(rt)
    cur = _session_agent(s)
    sticky = bool(cur and cur != d["agent"])
    if not sticky:
        eff["model"] = eff.get("model") or d.get("model") or ""
        eff["effort"] = eff.get("effort") or d.get("effort") or ""
    return eff, cur, sticky


def _close_stale_keeps(rt, default=None):
    """收掉和运行时对不上的常驻进程。显式分支（default=None）全池按 rt 判；缺省分支按每条常驻进程自己的会话算运行时，
    不拿当前会话的 eff 去扫关别的会话（群聊、只读查询或别的会话都不会误关主人私聊粘在 agy 上的进程）。"""
    with br.lock:
        rows = list(br.KEEPS.items())
        sessions = dict(br.sessions) if default is not None else None
    for key, k in rows:
        if default is None:
            eff = rt
        else:
            base, cur, sticky = _session_default_eff(rt, default, sessions.get(key))
            eff = dict(base, agent=cur if sticky else default["agent"])
        if _keep_runtime_stale(k, eff): br.keep_close(key, "the controller model or effort changed")


def ctrl_effective(s=None):
    """主控这一轮实际用谁：/model 显式指定的优先；没指定就按 ctrl_chat 的缺省智能体。
    已经在用缺省智能体的会话跟着原那家走：/agents use 只影响新会话，不把聊了一半的会话悄悄换家。
    显式指定的控制运行时变了（/model 换模型、思考档或智能体）就全池收掉不合用的旧常驻进程；
    缺省分支按每条常驻进程自己的会话判过期：只读查询（s=None，如 /status、/model 列表）、群聊或别的会话进来都不会误关粘在别家上的常驻进程。"""
    rt = tasks.runtime("ctrl")
    if rt["agent"]:
        _close_stale_keeps(rt)
        return {"ok": True, "runtime": rt, "explicit": True, "default": None}
    d = tasks.agents.default_for(tasks._me(), "ctrl_chat")
    if not d.get("ok"):
        return {"ok": False, "runtime": rt, "explicit": False, "default": d}
    eff, cur, sticky = _session_default_eff(rt, d, s)
    eff["agent"] = cur if sticky else d["agent"]
    _close_stale_keeps(rt, default=d)
    return {"ok": True, "runtime": eff, "explicit": False, "default": d, "sticky": bool(sticky)}


def switchables(exclude=""):
    """现在真能换过去当主控的智能体 [(名字, 显示名)]：可用、能做对话轮、主控的规则文件它装得下。顺序和 /model 的清单一致。"""
    out = []
    for name, cls in tasks.agents.AGENTS.items():
        if name == exclude: continue
        info = tasks.agents.profile(tasks._me(), name, probe=False, bootstrap=False)
        if not info.get("usable"): continue
        if not getattr(cls, "builtin", False) and not callable(getattr(cls, "chat", None)): continue
        if tasks.rules_fit(name): continue   # 规则文件装不下的不指给人：换了它也开不了工
        out.append((name, info.get("label") or getattr(cls, "label", name)))
    return out


def switch_hint(exclude="", who="主控", to_owner=False):
    """失败后给主人一个当前真能用的换法；一家都没有就让看 /agents。Claude 在可用时保留原来的说法。
    这句是说给发消息的人听的：在主人私聊里对主人说“你”，别处（群、同事私聊）说主人的名字，谁该去发一目了然。"""
    owner = br.owner_as(to_owner)
    cands = br.switchables(exclude)
    if not cands: return tasks.tr("ctrl.switch_none", owner=owner)
    name, label = cands[0]
    key = "ctrl.switch_claude" if getattr(tasks.agents.AGENTS.get(name), "builtin", False) else "ctrl.switch_agent"
    return tasks.tr(key, owner=owner, who=who, name=name, label=label)


def rotate_ctrl_sessions(agent):
    """/model 主控 换回默认后，正在用别家的主控会话下一次从新会话开始；/agents use 不调它，所以旧会话照常续接。
    被换掉的会话如果留着常驻进程，立刻收掉（不许旧智能体进程接着占着这个会话）。"""
    closed = []
    with br.lock:
        for key, s in br.sessions.items():
            if key.startswith("amb:"): continue
            cur = _session_agent(s)
            if cur and cur != agent:
                s.pop("agent", None); s.update(id=str(uuid.uuid4()), started=False); closed.append(key)
        br.save(br.SESS_FILE, br.sessions)
    for key in closed: br.keep_close(key, "the controller agent changed")


def _session_can_compact(s):
    """这条会话用的智能体声明了 compact、而且现在真的能用。没写 agent 的是升级前的内置适配器会话。"""
    name = _session_agent(s) or _builtin_agent_name()
    cls = tasks.agents.AGENTS.get(name)
    if not tasks.agents.caps_of(cls).get("compact"): return False
    return bool(tasks.agents.profile(tasks._me(), name, probe=False, bootstrap=False).get("usable"))


class AgentTrouble(Exception): pass


class CommandTimeout(Exception):
    """聊天轮里单个 shell 命令跑太久：服务停掉这一轮，提示把长活转交后台任务。"""
    def __init__(self, command, timeout):
        super().__init__(command)
        self.command, self.timeout = command, timeout


def stream_claude(cmd, prompt, env, on_extra=None, feed=None, cwd=None, yield_to=None, term_first=False, keep=None):
    """跑一轮，读流式输出。返回 (最后一个结果, 还没发出去的话, 退出码, 输出尾巴)。
    一轮里每出一个结果：后面还有后台任务没跑完，就马上交给 on_extra 发出去，不等这一轮结束；
    否则先留着，后面又有动静再发，到结束都没有就作为返回值（已经发过的不再返回）。超时杀掉进程，抛 TimeoutExpired。
    yield_to：结果已经发出、只剩后台任务在跑时，它返回真（同一会话有人发来新消息）就连后台命令一起停掉这一轮，
    最后一个结果里记上 yielded（停掉的后台任务说明），让出会话（#110）。
    Claude Code 在空回复后会插一句“[Your previous response had no visible output…]”逼模型再说话：这一轮已经跑过 tasks.py quiet 的，逼出来的话不发。
    keep：这一轮能常驻时“起进程时的样子”（br.keep_spec）；常驻进程接得下就由它跑这一轮（bridge_keep），读流是同一份（_read_turn）。"""
    env = dict(env); box = env.pop("FCB_BOX", None)   # 这一轮的收件格（tasks.py do），不传给子进程
    yk = env.pop("FCB_YIELD", None)
    if yk and yield_to is None: yield_to = lambda: br.someone_waiting(yk)
    act = getattr(br.TL, "act", None)
    if act and act.get("cancel"): raise br.Cancelled()
    if keep is not None:
        out = br.keep_turn(keep, prompt, env, box, yield_to, act, on_extra, feed=feed)
        if out is not None: return out   # None：这条消息没被接下，下面按一轮一个进程重跑
    br.turn_clock("spawn_at")
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         cwd=cwd or br.WORKDIR, env=env, start_new_session=bool(act))   # 人发的一轮自成进程组，撤回时连子进程一起杀
    if act:
        act["p"] = p; act["term_first"] = term_first
        if act.get("cancel"): br.cancel_turn(act)   # 起进程的瞬间被撤回
    # 命令行（tasks.py send/act）问 bridge 认出是哪个会话（不带主人身份）：登记只在本进程内存里，环境变量、文件都不算数
    br.grant(p.pid, {"key": env.get("FCB_SESSION_KEY", ""), "hop": int(env.get("FCB_HOP") or 0),
                              "box": box})
    q, err = queue.Queue(), []
    def read_stdout():
        try:
            for line in p.stdout: q.put(line)
        finally: p.stdout.close()
        q.put(None)
    def read_stderr():
        try: err.extend(p.stderr)
        finally: p.stderr.close()
    br.threading.Thread(target=read_stdout, daemon=True).start()
    br.threading.Thread(target=read_stderr, daemon=True).start()
    try:
        try: p.stdin.write(prompt)
        finally: p.stdin.close()
    except OSError: pass
    return br._read_turn(p, q, err, cmd, box, yield_to, act, term_first, on_extra, feed)


def _read_turn(p, q, err, cmd, box, yield_to, act, term_first, on_extra, feed, spoke=None, on_init=None):
    """一轮的读流（stream_claude 和常驻进程 bridge_keep 共用）：进程起好了、登记好了、提示写进去了，读到这一轮的 result；后面还有后台任务就接着读。
    结束时撤销登记。spoke 不是 None 时这一轮跑在常驻进程上：读到这一轮的 result、后面没有后台任务就结束，进程留着等下一条；主代理说过话记进 spoke。
    步数和用量这里都不数，信 CLI 报的：--max-turns 它按每条消息算，result 里的 usage 是这一条消息自己的（一条回话在流里是几个同 id 的 assistant 事件）。
    on_init：见到 init 叫一声（常驻进程只记第一次 init 时它下面挂着谁）。"""
    deadline, st = time.time() + br.CLAUDE_TIMEOUT, {"held": None, "last": None, "bg": 0, "said": "", "hooked": [], "bgd": [], "idle": False, "mute": False, "cut": None, "partial": "",
                 "msg_seq": 0, "stream_peak": 0, "done": False}
    shell_pending = {}
    tail = []
    def flush():   # 留着的那句发出去
        if box and br.box_state(box)["muted"]: return
        h, st["held"] = st["held"], None
        if h is not None and on_extra and (h.get("result") or "").strip():
            try: on_extra(h["result"])
            except Exception: br.log.exception("deliver extra result failed")
    with br.lock: br.inflight += 1
    try:
        while True:
            now = time.time()
            shell_deadline = min((at + br.CHAT_COMMAND_TIMEOUT for _cmd, at in shell_pending.values()), default=deadline)
            wait = min(deadline, shell_deadline) - now
            if st["idle"] and yield_to: wait = min(wait, 1)   # 只剩后台任务：每秒看一眼有没有人在等
            try: line = q.get(timeout=max(0.1, wait))
            except queue.Empty: line = ""
            now = time.time()
            if shell_pending and now >= shell_deadline:
                slow = min(shell_pending, key=lambda k: shell_pending[k][1])
                command = shell_pending[slow][0]
                (br.kill_tree(p.pid, term_first=True) if term_first else p.kill()); p.wait(); flush()
                raise CommandTimeout(command, br.CHAT_COMMAND_TIMEOUT)
            if line == "" and now >= deadline:
                (br.kill_tree(p.pid, term_first=True) if term_first else p.kill()); p.wait(); flush()
                raise subprocess.TimeoutExpired(cmd, br.CLAUDE_TIMEOUT)
            if line is None: break
            if line == "" and st["idle"] and st["bg"] and yield_to and yield_to():   # 一秒没动静才看：有新输出先读完，模型可能正接着说
                br.kill_tree(p.pid, term_first=term_first); p.wait()
                st["cut"] = st["bgd"] or [T('后台任务')]
                break
            if not line: continue
            tail = (tail + [line])[-20:]
            try: o = json.loads(line)
            except ValueError: continue
            objs = feed.feed(o) if feed is not None else [o]   # 别家智能体的事件先翻成 Claude 的形状
            if feed is not None and feed.trouble:   # 护栏没管到某一步、模型不对、请求超限：立刻停
                (br.kill_tree(p.pid, term_first=True) if term_first else p.kill()); p.wait(); flush()
                raise br.AgentTrouble(feed.trouble)
            for o in objs:
                if o.get("type") == "stream_event":
                    br.turn_clock("model_at")   # 智能体吐出第一个事件：模型开始回话的时刻
                    if o.get("parent_tool_use_id"): continue   # 子代理的半截话不算主控要给这人的回复
                    se = o.get("event") or {}
                    if se.get("type") == "message_start":
                        st["msg_seq"] += 1; st["partial"] = ""
                    elif se.get("type") == "content_block_delta":
                        delta = se.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            st["partial"] += delta["text"]
                            if box and br.box_state(box)["muted"]: continue
                            plen = len(st["partial"].strip())
                            if st["msg_seq"] > 1 and st["stream_peak"] >= 80 and plen < min(40, st["stream_peak"] // 4):
                                continue   # 短尾不覆盖卡片正文，等长到够长再一次补推完整 partial
                            br.stream_progress(st["partial"])
                            st["stream_peak"] = max(st["stream_peak"], plen)
                    continue
                if o.get("type") == "system" and o.get("subtype") == "init":
                    br.turn_clock("init_at")
                    if feed is None: tasks.note_agent_model("claude", o.get("model"))
                    if on_init is not None: on_init()
                if o.get("type") == "rate_limit_event": tasks.quota_note(o.get("rate_limit_info"))
                elif o.get("type") == "result" and tasks.quota_hit(o):
                    flush(); st["last"] = o   # 报错文字不当回复发
                elif o.get("type") == "system" and o.get("subtype") == "background_tasks_changed":
                    st["bg"] = len(o.get("tasks") or [])
                    st["bgd"] = [br.short(x.get("description") or x.get("task_type") or T('后台任务'), 120) for x in o.get("tasks") or []]
                elif o.get("type") == "result":
                    if st["mute"]: o, st["mute"] = dict(o, result=""), False   # 说了不回又被命令行逼出来的话：不发
                    flush(); st["held"] = st["last"] = br.with_hooked(o, st["hooked"]); st["said"], st["hooked"] = "", []
                    if st["bg"]: flush(); st["idle"] = True   # 后台还有活：这句先发，不等后台跑完
                    elif spoke is not None: st["done"] = True   # 常驻进程：读到这一轮的 result、后面没有后台任务，这一轮就结束了，进程留着等下一条
                elif br.hook_stop(o):                 # Stop 钩子拦下了收尾：拦下前写的那段就是它要说的话，不能被后面的收尾盖掉
                    if st["said"].strip(): st["hooked"].append(st["said"])
                    st["said"] = ""
                elif o.get("type") == "user":
                    for x in (o.get("message") or {}).get("content") or []:
                        if isinstance(x, dict) and x.get("type") == "tool_result": shell_pending.pop(x.get("tool_use_id"), None)
                    if box and not o.get("parent_tool_use_id") and br.empty_push(o) and br.box_state(box)["muted"]: st["mute"] = True
                    br.box_expect(box, o)   # Bash 的结果回来了：这次调用没用掉的名额作废
                elif o.get("type") == "assistant":
                    if not o.get("parent_tool_use_id"): st["idle"] = False   # 又开了一轮（后台任务回来了）：不再是干等
                    said = "" if o.get("parent_tool_use_id") else br.said_text(o)   # 子代理的话不算主控说的
                    for x in (o.get("message") or {}).get("content") or []:
                        if isinstance(x, dict) and x.get("type") == "tool_use":
                            if cmd0 := tasks.shell_command_text(x): shell_pending[x.get("id") or uuid.uuid4().hex] = (cmd0, time.time())
                    br.box_expect(box, o)
                    if said: st["said"] = said
                    if st["held"] is not None: flush()   # 又开了一轮：上一个结果不是最后一个
                    if spoke is not None and not o.get("parent_tool_use_id"): spoke[0] = True   # 常驻进程：主代理说过话了，之后断掉的这条不能按一轮一个进程重跑
            if st["done"]: break
        rc = p.wait() if spoke is None else (p.poll() or 0)   # 常驻进程这一轮结束了还在：不在这儿等它退出
    finally:
        br.ungrant(p.pid)
        with br.lock: br.inflight -= 1
        if act: act["p"] = None
    if act and act.get("cancel"): raise br.Cancelled()
    h = st["held"]
    last = dict(st["last"], yielded=st["cut"]) if st["cut"] and st["last"] else st["last"]
    return last, (h.get("result") or "") if h else "", rc, "".join(tail) + "".join(err)[-1500:]


EMPTY_PUSH = "[Your previous response had no visible output"


def empty_push(o):
    """Claude Code 在 -p 模式下回复是空的时候自己插进来的那句催促（2026-12-04 实测，2.1.334）。"""
    c = (o.get("message") or {}).get("content")
    if isinstance(c, str): return c.startswith(EMPTY_PUSH)
    return any(isinstance(b, dict) and b.get("type") == "text" and (b.get("text") or "").startswith(EMPTY_PUSH) for b in c or [])


def someone_waiting(key):
    """这个会话的队列里有没有人发来、还没撤回的消息（投递、任务回报、压缩不算：它们等得起）。整个队列都看，不只看排第一的。"""
    q = br.workers.get(key)
    if q is None: return False
    with q.mutex: evs = list(q.queue)
    return any(br.pend_id(key, ev) and ev.get("message_id") not in br.RECALLED for ev in evs)


def said_text(o):
    """一条 assistant 消息里写给人的文字。"""
    c = (o.get("message") or {}).get("content")
    return "\n".join(x.get("text") or "" for x in c if isinstance(x, dict) and x.get("type") == "text").strip() if isinstance(c, list) else ""


def hook_stop(o):
    """流里 Stop 钩子拦下收尾的那条：Claude Code 合成的 user 消息，正文以 Stop hook feedback 开头（2.x 实测）。"""
    if o.get("type") != "user" or not o.get("isSynthetic"): return False
    c = (o.get("message") or {}).get("content")
    first = c[0] if isinstance(c, list) and c else {}
    return isinstance(first, dict) and first.get("type") == "text" and (first.get("text") or "").startswith("Stop hook feedback")


def _flat(s):
    return re.sub(r"\s+", "", s or "")


def with_hooked(o, hooked):
    """这一轮的结果并上被钩子拦下前写的话（2026-11-27：答案写完被 wiki 提醒拦下，收尾成了 [不回]，答案没发出去）。
    后面的收尾里已经重说了的不重复；收尾是 [不回] 或空的，就只发拦下前那段。"""
    if not hooked or o.get("is_error"): return o
    final = (o.get("result") or "").strip()
    keep = [h for h in hooked if not team.SILENT.match(h) and br._flat(h) not in br._flat(final)]
    if not keep: return o
    br.log.info("result carries %d message(s) written before a stop hook", len(keep))
    tail = [] if not final or team.SILENT.match(final) else [final]
    return dict(o, result="\n\n".join(keep + tail))


def _prime_lines(text):
    """prime 输出不是一个 JSON 文档时，逐行解析：JSON 行照原样，其它行按结果文本包装。"""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line: continue
        try:
            o = json.loads(line)
        except ValueError as e:
            br.log.info("prime output line is not JSON: %s", e)
            o = {"is_error": True, "result": line}
        if isinstance(o, dict): out.append(o)
    return out


def _prime_results(text):
    """把 prime 输出解析成和正式轮同形的结果对象：整段 JSON、逐行 JSON，或按行当纯文本结果。"""
    text = (text or "").strip()
    if not text: return []
    try:
        o = json.loads(text)
    except ValueError as e:
        br.log.info("prime output is not one JSON document: %s", e)
        return _prime_lines(text)
    return [o] if isinstance(o, dict) else []


def _prime_quota(pr):
    """prime 失败的输出是不是额度用完：解析成和正式轮同形的结果，交 tasks.quota_hit 判，不另写额度规则。"""
    for text in (pr.stdout, pr.stderr):
        for o in _prime_results(text):
            if tasks.quota_hit(o): return True
    return False


def prime(sid):
    """新会话先发固定开场白：会话开头的上下文（CLAUDE.md、skill 清单等）跟着固定内容进缓存，下一个新会话直接命中。模型要跟后面的轮一致。"""
    try:
        return subprocess.run(br.base_cmd() + br.chat_tier() + ["--session-id", sid], input=br.PRIME, capture_output=True, text=True,
                              timeout=300, cwd=br.WORKDIR, env=br.hook_env(False, False, ""))
    except OSError as e:
        return subprocess.CompletedProcess([], 1, "", str(e))


def service_run(line):
    """主控在主人私聊那一轮跑的 tasks.py diag、act、mr：服务在 bridge 里执行，返回结果文字。主人权限来自触发这一轮的 IM 消息或任务回报，不看进程身份。"""
    name, _, rest = line.partition(" ")
    try:
        argv = shlex.split(rest)
        if name == "diag": return tasks.diag_text(rest.strip())
        if name == "mr": return tasks.create_mr(argv, owner=True)
        if name == "act":
            if not argv: return T('用法：tasks.py act <动作名> [--参数 值 ...]；tasks.py act --undo xN；tasks.py act --register 名字 --file 登记.json')
            me = {"type": "ctrl", "ref": "主控", "label": "主控", "key": "p2p:" + br.OWNER_OPEN_ID, "owner": True, "hop": 0}
            if argv[0] == "--undo": return acts.undo(tasks._me(), argv[1] if len(argv) > 1 else "", me)[1]
            if argv[0] == "--register":   # 4.1：登记动作是改配置的权限请求，主人允许了服务才写进 actions/
                if len(argv) != 4 or argv[2] not in ("--file", "--spec"): return T("用法：tasks.py act --register 名字 --file 登记.json（或 --spec 'JSON'）")
                if argv[2] == "--file":
                    p = os.path.realpath(os.path.expanduser(argv[3]))
                    if tasks.named_private(p) or p.startswith(os.path.realpath(br.ROOT) + os.sep) or not os.path.isfile(p) or os.path.getsize(p) > 20000:
                        return T('登记文件要是 20KB 以内、不在机器人目录和私密目录里的普通文件')
                    with open(p, encoding="utf-8") as f: raw = f.read()
                else: raw = argv[3]
                try: spec = json.loads(raw)
                except ValueError as e: return T('登记不是 JSON：{0}', e)
                try: return acts.register(tasks._me(), argv[1], spec, me)
                except ValueError as e: return tasks.tr("actions.register_invalid", why=str(e))
            return acts.request(tasks._me(), argv[0], acts.parse_params(argv[1:]), me, None, direct=True)[1]
        return T('不认识的命令 {0}：只有 diag、mr、act。', name)
    except SystemExit as e: return T('没办成：{0}', e.code if isinstance(e.code, str) else T('参数不对'))
    except Exception: return tasks.tr("error.controller", next=tasks.tr("error.next_owner"))


def service_once(line, sess, turn, used):
    """act 只执行一次：键是这一轮的幂等键加命令加第几次。同一轮重跑（投递重送、服务重启）拿上次的结果；
    上次执行了、但接着跑没成（超时、报错），同一个会话半小时内再写同一条，也拿上次的结果，交代过以后再写才算新的一次。
    先记“开始”再执行：执行到一半服务停了，不知道成没成，不重跑。used 收这一轮用到的键。"""
    if line.partition(" ")[0] != "act": return br.service_run(line)
    try: norm = shlex.join(shlex.split(line))
    except ValueError: return br.service_run(line)
    with br.SVC_LOCK:
        st, now = br.load(br.SVC_FILE, {}), time.time()
        k = f"{turn}|{len([1 for u in used if u.endswith('|' + norm)])}|{norm}"
        left = [x for x, v in st.items() if v["sess"] == sess and v["line"] == norm and v["turn"] != turn and not v.get("told")
                and now - v["ts"] < 1800 and x not in used.values()]
        old = k if k in st else left[0] if left else None
        used[k] = old or k
        if not old:
            st = dict(sorted(((x, v) for x, v in st.items() if now - v["ts"] < 7 * 86400), key=lambda x: x[1]["ts"])[-500:])
            st[k] = {"ts": now, "sess": sess, "turn": turn, "line": norm, "res": None}
            br.save(br.SVC_FILE, st)
    if old:
        tasks.decide(T('服务命令去重'), session=sess, text=norm[:300], why=T('已经执行过，没有重跑'))
        if st[old]["res"] is None: return T('上次执行到一半服务停了，不知道成没成，没有重跑。先核实，确实要再跑就重新说一次。')
        return T('（已经执行过，没有重跑，这是上次的结果）\n{0}', st[old]['res'])
    res = br.service_run(line)
    with br.SVC_LOCK:
        st = br.load(br.SVC_FILE, {})
        if k in st: st[k]["res"] = res; br.save(br.SVC_FILE, st)
    return res


def service_told(used):
    """结果交代给会话了。"""
    if not used: return
    with br.SVC_LOCK:
        st = br.load(br.SVC_FILE, {})
        for x in used.values():
            if x in st: st[x]["told"] = True
        br.save(br.SVC_FILE, st)


def service_unfinished():
    """上次服务停的时候还没结果的动作：私聊告诉主人一次，不自动重跑。没发出去下一拍再发。"""
    with br.SVC_LOCK:
        todo = {k: v for k, v in br.load(br.SVC_FILE, {}).items() if v.get("res") is None and v.get("ts", 0) < br.BOOT and not v.get("noted")}
    if not todo: return
    rows = "\n".join(f"- {tasks.tzfmt('%m-%d %H:%M', v.get('ts', 0))} {v.get('line') or k}" for k, v in sorted(todo.items(), key=lambda x: x[1].get("ts", 0)))
    if br.owner_post(br.channels.owner_default(), T('服务上次停的时候，这些动作没等到结果，不知道成没成，没有重跑：\n{0}\n先核实，确实要再跑就在私聊里重新说一次。', rows))[1] is False: return
    with br.SVC_LOCK:
        st = br.load(br.SVC_FILE, {})
        for k in todo:
            if k in st: st[k]["noted"] = True
        br.save(br.SVC_FILE, st)


def run_claude(key, s, prompt, owner, private, chat_id, quiet=False, on_extra=None, hop=0, idem=None, owner_text="", interactive=True, grant="", initiator=None, explicit_only=False):
    """跑一轮，返回回复；这一轮用命令交来的记录拼在回复后面，调用方交给管线执行。
    回复里还写着老写法的标记：退回一次改用命令；还写就去掉，回复末尾写明没办（3.27 起不执行写在文字里的标记）。"""
    aud = (br.owner_private_aud() if owner and private
           else tasks.tr("grant.aud.coworker_private") if private else tasks.tr("grant.aud.group"))
    tok = None if key.startswith("amb:") else br.box_open(key, idem, bool(owner and private),   # 旁听只决定插不插话，不办事
                                                       aud, interactive=interactive, grant=grant, explicit_only=explicit_only)
    if tok and (owner_text or initiator):
        with br.BOX_LOCK:
            if tok in br.BOXES:
                if owner_text: br.BOXES[tok]["owner_text"] = owner_text
                if initiator: br.BOXES[tok]["speaker_initiator"] = tasks.clean_initiator(initiator)
    g = "" if key.startswith("amb:") else grants.take(tasks._me(), key, idem)   # 主人批了的读权限：材料拼在这一轮开头，这一轮重跑时再给
    if g: prompt = g + prompt
    olds = br.box_olds(tok) if tok else []
    if olds:
        tasks.decide(T('老写法没执行'), session=key, why=T('重跑时带出 {0} 块 tasks.py do 交的文字块，退回改用命令', len(olds)), text=T('；').join(olds)[:300])
        prompt = br.OLDS_NOTE.format("\n\n".join(olds)[:3000]) + prompt
    try:
        text = br._run_claude(key, s, prompt, owner, private, chat_id, quiet, on_extra, hop, idem, tok)
        bad = br.reply_marks(text) if text and not key.startswith("amb:") else []
        if bad:   # 老会话照旧把标记写进回复：退回一次改用命令
            tasks.decide(T('回执退回'), session=key, why=T('回复里写了标记行：') + T('、').join(bad)[:200])
            try: again = br.run_claude_once(key, s, br.MARKS_NUDGE.format(T('、').join(bad[:3])), owner, private, chat_id, True, None, hop, box=tok)
            except (br.QuotaOut, br.Cancelled): raise
            except Exception: br.log.exception("marks nudge failed"); again = None
            if again is not None: text = again
            bad = br.reply_marks(text) if text else []
            if bad:   # 还写：标记和块去掉，不执行；告诉对方哪些没办，不让人以为办成了
                tasks.decide(T('老写法没执行'), session=key, why=T('退回一次还写着：') + T('、').join(bad)[:200])
                text = (team.visible(text) + T('\n\n（回复里写了 {0} 这类标记，3.27 起写在文字里的不执行，这些没办。）', T('、').join(bad[:3]))).strip()
        st = br.box_state(tok) if tok else None
        if text is not None and tok and interactive and not text.strip() and not st["has_blocks"] and not st["quiet"] and not st["has_reply"] and not st["yielded"]:   # 空回复又没说不回：退回一次，问清是忘了写还是真不用回
            tasks.decide(T('回执退回'), session=key, why=T('回复是空的，也没用 tasks.py reply 交回复'))
            try: again = br.run_claude_once(key, s, br.EMPTY_NUDGE, owner, private, chat_id, True, None, hop, box=tok)
            except (br.QuotaOut, br.Cancelled): raise
            except Exception: br.log.exception("empty nudge failed"); again = None
            if again is not None: text = again
    except br.Cancelled:   # 中止：这一轮的收件格整格作废，落盘的也删，不留给下一轮当“上次没跑完”
        with br.BOX_LOCK: b = br.BOXES.pop(tok, None)
        f = br._box_file(idem)
        if f:
            try: os.unlink(f)
            except FileNotFoundError: pass
        raise
    except BaseException:
        with br.BOX_LOCK: br.BOXES.pop(tok, None)   # 落盘的留着：同一轮重跑时带上
        raise
    if text is None:
        with br.BOX_LOCK: br.BOXES.pop(tok, None)
        return None
    blocks, is_quiet, explicit_reply, yielded = br.box_take_turn(tok) if tok else ([], False, "", False)
    if explicit_reply:   # 显式交的最终回复正文优先，尾音和残留 quiet 都不覆盖
        text = explicit_reply
    elif yielded:   # #110 让路：这一轮已经发过的话不重发
        text = br.AMB_SILENT
    elif interactive:   # 真人对话轮保留自由回复，忽略异常残留的 quiet
        pass
    elif explicit_only:   # 只收显式 reply 的轮次：没交 reply 的自由文本不外发，记一笔
        if text.strip() and text.strip() != br.AMB_SILENT and not is_quiet:
            tasks.decide(T('非对话轮未调 reply'), session=key, text=text.strip()[:300])
        text = br.AMB_SILENT
    else:   # im/src_im 等非 explicit_only 轮：跑了 quiet 就静音
        if is_quiet and text.strip() and text.strip() != br.AMB_SILENT:   # 跑了 quiet 又顺手写一句（“Nothing new for 某某 here.”）：不发，记一笔
            tasks.decide(T('不回话那一轮写的字没发'), session=key, text=text.strip()[:300])
        if is_quiet: text = br.AMB_SILENT
    return br.with_blocks(text, blocks)


def _run_claude(key, s, prompt, owner, private, chat_id, quiet=False, on_extra=None, hop=0, idem=None, box=None):
    """跑一轮聊天会话，返回最后一个结果。这一轮中途的结果（起了后台任务时）交给 on_extra。"""
    return br.run_claude_once(key, s, prompt, owner, private, chat_id, quiet, on_extra, hop, box=box)


def chat_stream(cmd, prompt, env, on_extra, keep=None):
    """主控这一轮交给读流。keep 是“起进程时的样子”（br.keep_spec 给的，能常驻的轮才有）：真的 stream_claude 拿它接着用常驻进程或冷起；
    换成了假的 stream_claude（测试）不认这个参数，照旧一轮一个进程。"""
    if keep is None: return br.stream_claude(cmd, prompt, env, on_extra)
    params = inspect.signature(br.stream_claude).parameters
    if "keep" in params or any(x.kind == inspect.Parameter.VAR_KEYWORD for x in params.values()): return br.stream_claude(cmd, prompt, env, on_extra, keep=keep)
    return br.stream_claude(cmd, prompt, env, on_extra)


def chat_tier():
    """主人用 /model 给主控定的模型和思考档；没定就不加参数，用 Claude 的默认。这一层换成了别家智能体，Claude 的轮（旁听）用默认。"""
    r = tasks.runtime("ctrl")
    if r["agent"] and r["agent"] != "claude": return []
    return (["--model", r["model"]] if r["model"] else []) + (["--effort", r["effort"]] if r["effort"] else [])


def run_claude_once(key, s, prompt, owner, private, chat_id, quiet=False, on_extra=None, hop=0, box=None):
    rt = tasks.runtime("ctrl")
    cls = tasks.agents.AGENTS.get(rt["agent"])
    if key.startswith("amb:"):
        d = tasks.agents.default_for(tasks._me(), "ambient")
        if not d.get("ok"): return None   # 旁听的开启和节拍已先拦；这里是硬兜底，绝不退到没有 structured_output 的一家
        rt = {"agent": d["agent"], "model": d.get("model") or "", "effort": d.get("effort") or ""}
        cls = tasks.agents.AGENTS.get(rt["agent"])
    else:
        eff = br.ctrl_effective(s)
        if not eff.get("ok"):
            return None if quiet else tasks.tr("ctrl.no_agent")
        rt = eff["runtime"]
        cls = tasks.agents.AGENTS.get(rt["agent"])
    if not getattr(cls, "builtin", False):
        if key.startswith("amb:"):
            try: return br.zero_agent_turn(rt, prompt, schema=br.AMB_SCHEMA)[1]   # 旁听读的是群里的外部输入：只走零工具单轮
            except Exception as e:
                br.log.error("ambient zero-tool agent failed: %s", e); return None
        return br.run_agent_once(rt, key, s, prompt, owner, private, chat_id, quiet, on_extra, hop, box)   # 主控对话轮
    if any(x[2] for x in tasks.quota_over()): raise br.QuotaOut()
    switched = False
    with br.lock:
        if s.get("agent") and s.get("agent") != _builtin_agent_name():   # 上一段是别家智能体的会话：换回内置适配器开新会话
            s.pop("agent"); s.update(id=str(uuid.uuid4()), started=False); switched = True
        sid, started = s["id"], s["started"]
    if switched: br.keep_close(key, "the controller agent changed")
    if not started and br.PRIME_ON:
        pr = None
        try:
            pr = br.prime(sid)
        except subprocess.TimeoutExpired as e:
            br.log.warning("prime failed: timeout after %ss", e.timeout)
        except Exception as e:
            br.log.warning("prime failed: %s", e)
        else:
            if pr.returncode == 0: started = True
            else: br.log.warning("prime failed: %s", (pr.stdout + pr.stderr)[-500:])
        if not started:
            hit = bool(pr is not None and pr.returncode != 0 and _prime_quota(pr))
            with br.lock:
                s.update(id=str(uuid.uuid4()), started=False)
                br.save(br.SESS_FILE, br.sessions)
            sid = s["id"]
            br.keep_close(key, "the session was renewed")
            if hit: raise br.QuotaOut()
    cmd = br.base_cmd(stream=True) + (["--resume", sid] if started else ["--session-id", sid]) + (["--json-schema", br.AMB_SCHEMA] if key.startswith("amb:") else [])
    t0 = time.time()
    channel = br.channels.by_key(key).hook_channel()   # 钩子按渠道判断能不能跨 IM 读聊天记录
    env = br.hook_env(owner, private, chat_id, channel)
    env["FCB_SESSION_KEY"] = key   # tasks.py send 用它认出发送方是哪个会话；环境变量不进提示词，不动缓存前缀
    env["FCB_HOP"] = str(hop or 0)  # 这一轮是被第几跳的投递叫起来的：人发的消息是 0，tasks.py send 在它上面加一
    cmd += br.chat_tier()
    if box: env["FCB_BOX"] = box
    with br.lock: cut = s.pop("bg_cut", None)
    if cut: prompt = br.CUT_NOTE.format(T('；').join(cut)) + prompt
    env["FCB_YIELD"] = key   # 只剩后台任务时给这个会话的新消息让路；stream_claude 取走，不传给子进程（假 stream_claude 的签名不用改）
    if br.CHAT_MAX_TURNS: cmd += ["--max-turns", str(br.CHAT_MAX_TURNS)]
    keep = br.keep_spec(key, owner, private, sid, cmd + ["--input-format", "stream-json"], env)   # 常驻进程的命令行和一轮一个进程的一样，只多 --input-format stream-json
    try:
        out, text, rc, tail = br.chat_stream(cmd, prompt, env, on_extra, keep)
    except OSError as e:
        br.log.error("claude %s did not start: %s", key, e)
        br.turn_failed(key)
        if quiet: return None
        label = getattr(cls, "label", rt.get("agent") or "claude")
        return tasks.tr("ctrl.spawn_failed", who="主控", label=label, back=br.switch_hint(rt.get("agent") or "claude", to_owner=owner and private))
    br.log.info("claude %s rc=%s %.0fs", key, rc, time.time() - t0)
    if out and out.get("yielded"):   # 结果已经发了，只剩后台命令：有人发来新消息，停掉让路（#110）
        tasks.decide(T('让路'), session=key, why=T('回复已发出，还在等 {0} 个后台任务；有新消息，连后台一起停了', len(out['yielded'])), text=T('；').join(out["yielded"])[:300])
        with br.lock: s["bg_cut"] = out["yielded"]
        if box: br.box_mark_yielded(box)   # 要说的已经发了、只剩后台任务：记让路，不污染 quiet
        rc = 0
    if br.STOPPING.is_set() and (not out or rc):   # 服务在停，Claude 被一起停了：不当成失败、不丢会话，重启后接着做
        time.sleep(600)   # 等进程退出（线程是守护线程）：不返回，就不会回半截话，也不会被记成处理完
        raise RuntimeError(T('服务停了'))
    if tasks.quota_hit(out): raise br.QuotaOut()
    if out and out.get("subtype") == "error_max_turns" and not quiet:
        br.log.warning("claude %s hit max turns, asking it to hand off", key)
        br.keep_close(key)   # 收尾另起进程接着这个会话：同一个会话不许两个进程同时写
        out, text, rc, tail = br.stream_claude(br.base_cmd(stream=True) + br.chat_tier() + ["--max-turns", "4", "--resume", out.get("session_id") or sid],
                                            br.TURNS_NUDGE, env, on_extra)
    if not out or (out.get("is_error") and not out.get("result")):
        br.log.error("claude failed: %s", tail[-1500:])
        br.turn_failed(key)
        return None if quiet else T('我这边卡壳了，再发一次我会开个新会话接着来。')
    if quiet and out.get("is_error"):   # 529 之类：这一轮没成，结果是报错文字，不能当回复发出去；会话留着，调用方按失败重送
        br.log.error("claude %s quiet turn errored: %s", key, (out.get("result") or "")[:300])
        return None
    u = out.get("usage") or {}
    br.log.info("cost %s session_total=$%.3f in=%s cache_read=%s cache_write=%s out=%s", key, out.get("total_cost_usd") or 0,
             u.get("input_tokens"), u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"), u.get("output_tokens"))
    it = (u.get("iterations") or [{}])[-1]
    with br.lock:
        s["started"] = True; s["last"] = time.time(); s["id"] = out.get("session_id", sid)
        s["ctx"] = sum(it.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        s["cost"] = round((u.get("input_tokens") or 0) + 0.1 * (u.get("cache_read_input_tokens") or 0) + 2 * (u.get("cache_creation_input_tokens") or 0) + 5 * (u.get("output_tokens") or 0))   # 这一轮折成输入 token 当量
        s["env"] = [owner, private, chat_id, channel]   # 压缩时用同一套环境：自动记忆开关会改系统提示，换了就命中不了缓存
        br.save(br.SESS_FILE, br.sessions)
    return text   # 已经交给 on_extra 发过的不再返回，空串表示没有要补发的


def chat_ws(key):
    """别家智能体做主控时，每个会话一个工作区（钩子、守则写在里面）。在实例目录下：智能体改不了实例目录。"""
    d = os.path.join(br.ROOT, "chat-ws", hashlib.sha256(key.encode()).hexdigest()[:16])
    os.makedirs(d, exist_ok=True)
    return d


def agent_stopped(key, name, why):
    """别家智能体这一轮没开工、没跑成：记日志和一笔决策（/why、/decide 看）。"""
    br.log.error("chat agent %s stopped for %s: %s", name, key, why)
    tasks.decide(T('别家智能体停下'), why=f"{key} {name}：{why}"[:300])


def run_agent_once(rt, key, s, prompt, owner, private, chat_id, quiet, on_extra, hop, box):
    """主控的一轮交给别家智能体（适配器声明了 chat）。护栏照 Claude 的那套跑（钩子），每一步都核对经过了钩子；
    进程登记、发命令、收件格、超时、撤回都走 stream_claude。没跑成只建议当前真能用的智能体。"""
    name, who = rt["agent"], "主控"
    back = br.switch_hint(name, who, owner and private)
    cls = tasks.agents.AGENTS.get(name)
    info = tasks.agents.profile(tasks._me(), name, probe=False, assume_model=rt.get("model") or "") if cls else {"usable": False, "conf": {}}
    conf = info.get("conf") or {}
    if not cls or not conf or not callable(getattr(cls, "chat", None)) or not info["usable"]:
        br.log.error("chat agent %s not usable for %s", name, key)
        br.keep_close(key, "the chat agent is not usable")
        why = tasks.agents.with_how(info.get("why") or "", name, info.get("status")) or tasks.tr("agents.unknown", name=name)   # 没装、没登录的“怎么办”跟别处同一个来源
        return None if quiet else tasks.tr("ctrl.agent_not_usable", who=who, name=name, why=why, new=new_session_hint(name), back=back)
    rmodel = tasks.agents.resolve_launch_model(tasks._me(), name, rt.get("model") or "", rt.get("effort") or "", owner_override=True)
    if not rmodel["ok"]:
        br.log.error("chat agent %s model refused for %s: %s", name, key, rmodel["why"])
        br.keep_close(key, "the chat agent model was refused")
        return None if quiet else tasks.tr("ctrl.agent_model_refused", who=who, name=name, why=rmodel["why"], back=back)
    rt = dict(rt, model=rmodel["model"], effort=rmodel["effort"])   # 运行时会话也只用复核后的模型；空值、非法旧值都不交给 CLI
    if why := tasks.rules_fit(name):   # 规则文件它装不下（主人后来加了常驻提示词、改了守则）：这一轮不开工，说清各节多大、怎么办；不悄悄换回别的智能体
        br.agent_stopped(key, name, why)
        br.keep_close(key, "the rules changed and no longer fit")
        return None if quiet else tasks.tr("ctrl.agent_refused", who=who, name=name, why=why, back=back)
    ag = cls(conf)
    switched = False
    with br.lock:
        if s.get("agent") != name: s.update(agent=name, id="", started=False); switched = True   # 换了智能体：开新会话
        conv = s["id"] if s.get("started") else ""
    if switched: br.keep_close(key, "the controller agent changed")
    ws = br.chat_ws(key)
    hl = os.path.join(br.ROOT, "state", "chat-agents", os.path.basename(ws) + ".log")
    rules = tasks.rules_for(role="主控")
    if not conv: prompt = T('[服务] 你的工作区是服务建的空目录。干活的目录是 {0}：跑命令先 cd 过去，读写文件用绝对路径。\n\n', br.WORKDIR) + prompt
    want_keep = bool(name == "agy" and conf.get("transport") == "acp" and owner and private and not key.startswith("amb:"))
    keep_cmd = None
    if want_keep:
        keep_cmd, stdin, why = ag.chat(tasks, ws, prompt, conv, rt["model"], rt["effort"], rules, hl, keepalive=True)
        cmd = [x for x in keep_cmd if x != "--keepalive"] if keep_cmd else keep_cmd   # 回落一次性进程不带 --keepalive
    else:
        cmd, stdin, why = ag.chat(tasks, ws, prompt, conv, rt["model"], rt["effort"], rules, hl)
    if why:
        br.agent_stopped(key, name, why)
        br.keep_close(key, "the chat workspace configuration was refused")
        if any(os.path.lexists(os.path.join(ws, n)) for n in tasks.agents.AGY_DOTDIRS):
            # 工作区是服务自己的：被改过的整个挪开留证，下一轮重建、开新会话，不让这个聊天一直停着
            br.keep_close(key, "the chat workspace was moved aside")
            bad = f"{ws}.bad-{int(time.time())}"
            os.rename(ws, bad)
            br.turn_failed(key)
            why += T('；工作区已挪到 {0} 留着查，下一条消息换新工作区、开新会话', os.path.relpath(bad, br.ROOT))
        return None if quiet else tasks.tr("ctrl.agent_refused", who=who, name=name, why=why, back=back)
    channel = br.channels.by_key(key).hook_channel()
    env = dict(br.hook_env(owner, private, chat_id, channel), FCB_SESSION_KEY=key, FCB_HOP=str(hop or 0), **ag.chat_env(rt["model"], hl))
    if box: env["FCB_BOX"] = box
    t0, out, text, trouble = time.time(), None, "", ""
    keep = br.keep_spec(key, owner, private, conv, keep_cmd, env, cwd=ws, term_first=True, extra_sig=(ws,)) if want_keep else None
    stream_kw = {"feed": ag.chat_stream(rt["model"], hl, br.CHAT_MAX_TURNS or 200), "cwd": ws}
    try:
        params = inspect.signature(br.stream_claude).parameters
        if "term_first" in params or any(x.kind == inspect.Parameter.VAR_KEYWORD for x in params.values()): stream_kw["term_first"] = name == "agy" and conf.get("transport") == "acp"
        if "keep" in params or any(x.kind == inspect.Parameter.VAR_KEYWORD for x in params.values()): stream_kw["keep"] = keep
    except (TypeError, ValueError):
        stream_kw["term_first"] = name == "agy" and conf.get("transport") == "acp"; stream_kw["keep"] = keep
    try: out, text, rc, tail = br.stream_claude(cmd, stdin, env, on_extra, **stream_kw)
    except br.AgentTrouble as e: trouble, tail = str(e), ""
    except OSError as e:
        br.log.error("%s %s did not start: %s", name, key, e)
        br.turn_failed(key)
        return None if quiet else tasks.tr("ctrl.spawn_failed", who=who, label=info.get("label") or name, back=back)
    br.log.info("%s %s %.0fs %s", name, key, time.time() - t0, trouble or "ok")
    if br.STOPPING.is_set() and not out:
        time.sleep(600); raise RuntimeError(T('服务停了'))
    if trouble or not out or out.get("is_error"):
        if trouble: br.agent_stopped(key, name, trouble)
        else: br.log.error("%s failed: %s", name, (tail or "")[-1500:])
        br.turn_failed(key)   # 下一条开新会话
        return None if quiet else tasks.tr("ctrl.agent_failed", who=who, name=name, tail=(T('：') + trouble) if trouble else "", back=back)
    with br.lock:
        s.update(started=True, last=time.time(), id=out.get("session_id") or conv, agent=name, env=[owner, private, chat_id, channel])
        br.save(br.SESS_FILE, br.sessions)
    return text


def zero_agent_turn(choice, prompt, schema=None):
    """别家智能体的零工具单轮：复盘、旁听这类把不可信材料交给模型一次性判断的用途只许走这里，不走带工具的 run_agent_once。
    零工具单轮只有 agents.zero_turn 一份（开工核对、工作区、命令、环境、起进程和边读边判都在那里，任务进程的验收判断也用它）：
    判出调工具就杀掉整个进程组，所以这里不经 stream_claude（它只杀进程本身，也不在判出的那一刻杀）。
    内置适配器不经这里：它的复盘是 retro_ask 里原来的零工具调用。返回 (最后一个结果, 文本)。"""
    return tasks.agents.zero_turn(tasks, choice, prompt, schema)


def new_session_hint(name):
    """粘在缺省智能体上的旧会话，这家（name）后来不可用了：会话不会自己换家，/new 开新会话才改用现在的缺省智能体。
    主人用 /model 显式指定的这家时 /new 换不了家，不给这句；一家可用的都没有时 switch_hint 已经让主人看 /agents。"""
    if (tasks.runtime("ctrl").get("agent") or "") == name: return ""
    d = tasks.agents.default_for(tasks._me(), "ctrl_chat")
    if not d.get("ok"): return ""
    info = tasks.agents.profile(tasks._me(), d["agent"], probe=False, bootstrap=False)
    return tasks.tr("ctrl.new_session_default", label=info.get("label") or getattr(tasks.agents.AGENTS.get(d["agent"]), "label", d["agent"]))


def compact_sweep(now):
    """聊天会话快过期时排一次压缩。走会话自己的队列，不会和消息、任务回报同时 --resume 同一个会话。"""
    if tasks.quota_paused(): return
    for key, s in list(br.sessions.items()):
        if not s.get("started") or s.get("compacting") or not br._session_can_compact(s): continue   # 这家没有 compact 能力：到点直接跳过
        idle = br.idle_limit(key)
        if idle and idle <= 3600: continue              # 一小时内就换新的会话，压了也用不上
        if tasks.compact_due(s.get("ctx"), s.get("last"), s.get("compacted"), now):
            with br.lock: s["compacting"] = now
            br.enqueue(key, {"compact": True, "key": key})


def compact_chat(key):
    with br.lock:
        s = br.sessions.get(key)
        if not s or not s.get("compacting"): return
        sid, last = s["id"], s.get("last", 0)
    try:
        if not br._session_can_compact(s): return   # 排队期间换了家、或这家已经不可用：不压，也不报启动错误
        if not tasks.compact_due(s.get("ctx"), s.get("last"), s.get("compacted"), None): return   # 排队期间来过消息、已经不够条件：不压了
        br.keep_close(key)   # 压缩另起进程接着这个会话：同一个会话不许两个进程同时写；压完下一条冷起 --resume
        with br.amb_lock if key.startswith("amb:") else contextlib.nullcontext():   # 旁听轮不走这个队列，靠这把锁不同时 --resume
            if key.startswith("amb:"):
                with br.lock: cur = br.sessions.get(key)
                if cur is not s or s["id"] != sid or s.get("last", 0) != last: return
            r = subprocess.run(br.base_cmd() + br.chat_tier() + ["--resume", sid], input=tasks.COMPACT_KEEP, capture_output=True, text=True,
                               timeout=900, cwd=br.WORKDIR, env=br.hook_env(*(s.get("env") or [False, False, ""])))
        br.log.info("compact %s rc=%s ctx=%s", key, r.returncode, s.get("ctx"))
    finally:
        with br.lock:
            s.pop("compacting", None); s["compacted"] = time.time()
            s.pop("briefed", None)   # 压缩后任务书的细节可能没了，下次回报重新贴
            br.save(br.SESS_FILE, br.sessions)


def handle(ev):
    br.TL.feishu_app = ev.get("feishu_app") or ""   # 这一轮所有飞书外发（表情、回复、流式卡片）默认跟着触发事件的应用走
    if ev.get("relay"): return br.task_relay(ev)
    if ev.get("compact"): return br.compact_chat(ev["key"])
    if ev.get("deliver"): return br.delivery_turn(ev)
    key = br.session_key(ev)
    name = ev.get("sender_name") or br.sender_name(ev.get("sender_id", ""))
    text = br.plain(ev)                  # 这里只拿它认 /new、/listen；交给主控的原文仍在 ev["content"]
    in_thread = br.in_topic(ev)          # 默认引用原消息直接回在群里；原消息在话题里才回在话题里
    if not br.is_owner(ev) and br.slash_matches(text, "listen"):
        br.reply(ev, br.owner_refusal(br.AMB["command"], "change"), in_thread); return
    if not br.is_owner(ev) and ev.get("chat_type") != "p2p" and text in br.NEW_CMDS:
        br.reply(ev, br.owner_refusal(text.split()[0], "change"), in_thread); return
    if ev.get("chat_type") == "p2p" and text in br.NEW_CMDS:
        br.keep_close(key, "the chat started a new session")
        with br.lock: br.sessions.pop(key, None); br.save(br.SESS_FILE, br.sessions)
        if br.TASKS_ON:
            if br.is_owner(ev):
                mkey = br.feishu_bound_member(ev) or br.talk_get(key)
                if mkey: tasks.reset_chat_head(mkey, "owner-p2p")
                else: tasks.reset_chat_head_for_bucket("owner-p2p")
            else:
                bucket = tasks.chat_bucket_of({"origin": ev, "requester": {"channel": ev.get("channel") or tasks.DEFAULT_CHANNEL, "id": ev.get("sender_id") or "", "owner": False}, "initiator": None, "schedule": None})
                if bucket.startswith("p2p-"): tasks.reset_chat_head_for_bucket(bucket)
        br.reply(ev, _voice_line("new_chat", T('好，翻篇了，新话题请讲。')), False); return
    try: sr = br.service_command(ev)
    except Exception:
        br.log.exception("service command failed"); sr = br.internal_error(ev, "service_command")
    if sr is not None:
        if sr is not br.CARD_ONLY: br.reply(ev, sr, in_thread)
        return
    if br.TASKS_ON:
        try: tr = br.task_command(ev)
        except Exception:
            br.log.exception("task command failed"); tr = br.internal_error(ev, "task_command")
        if tr is not None:
            br.reply(ev, tr, in_thread); return
    if br.AMB["enabled"] and br.channels.has_ext(ev, "ambient") and ev.get("chat_type") != "p2p" and br.is_owner(ev):
        cmd = re.sub(r"@\S+\s*", "", text).strip()
        c = br.AMB["command"]
        if br.slash_matches(cmd, "listen"):
            rest = cmd[len(c):].strip()
            if rest in ("", "on", "off", "status"):
                br.reply(ev, br.ambient_cmd(ev["chat_id"], cmd), in_thread); return
    act = None
    if ev.get("message_id") and br.pend_id(key, ev) and not key.startswith("amb:"):   # 人发的一轮：撤回和 /cancel 靠它找到这一轮
        act = br.ACTIVE[ev["message_id"]] = {"chat": ev.get("chat_id"), "sender": ev.get("sender_id"), "cancel": ev["message_id"] in br.RECALLED, "p": None}
    br.TL.act = act
    if act and act["cancel"]: return br.turn_cancelled_end(ev, None, T('撤回'))
    stream = br.channels.of(ev).caps.typing == "stream"   # “在想”的做法问渠道的能力表：流式（企微）一轮必须有一条回复收尾，表情的撤掉就行
    br.TL.turn_times = {"recv_at": ev.get("recv_at") or time.time()}
    rid = br.channels.of(ev).thinking_on(ev) if stream else br.react_bg(ev["message_id"])   # 表情在后台线程里发，不等它返回
    br.TL.react_call = None if stream else rid
    sent, stuck, cancelled = [], False, False   # sent：这条消息已经回了几次：每次用不同的幂等键，免得被飞书当重复丢掉
    br.TL.turn_failed = False   # 这一轮的主控没跑成时 turn_failed 记一笔：收尾时不清“还没接住的主人话”
    try:
        if ev.get("resumed"): br.close_prior_stream(ev)   # 续跑：先关掉重启前那张还开着的卡，再开新卡
        make_stream = getattr(br.channels.of(ev), "stream_reply", None)
        br.TL.reply_stream = make_stream(ev, in_thread) if callable(make_stream) else None
        try:
            if any(x[2] for x in tasks.quota_over()): raise br.QuotaOut()   # 额度用完：先不取前文，恢复后整条重来
            with br.sem:
                owner = br.is_owner(ev)
                s = br.get_session(key)
                br.turn_clock("ctx_start_at")
                ctx, quoted = br.fetch_context(ev, s)
                try: br.channels.of(ev).save_files(ev, quoted)   # 触发消息自己的附件、它回复的那一条的：落盘做法问渠道对象，取不到不影响这一轮
                except Exception: br.log.exception("save files failed")
                cur, ch = dict(ev, sender_name=name), br.channels.name_in(ev)
                br.mark_seen(s, [m.get("message_id") for m in ctx] + [ev["message_id"], (quoted or {}).get("message_id")],
                          int(ev.get("create_time", "0")) / 1000 or time.time(),
                          msgs=list(ctx) + ([quoted] if quoted else []) + [cur], channel=ch)
                br.note_missed(s, ev, br.log_row(cur, ch))   # 叫起这一轮的主人话先记成还没接住：跑成了收尾时清，没跑成留给下一轮（转交要写 --of）
                br.turn_clock("ctx_at")
                br.log.info("context %s: %d msgs%s", key, len(ctx), " +quoted" if quoted else "")
                prompt = br.build_prompt(ev, name, ctx, quoted)
                if ev.get("resumed"): prompt += T('\n\n（服务刚重启，你上一轮处理这条消息做到一半断了。接着做完再回，已经做过的动作别重复。）')
                prompt = br.with_board(s, prompt, None, owner and ev.get("chat_type") == "p2p")   # 5.0：看板和成员往来的抄送接在末尾，主控只看不用回
                if br.needs_attribution(ev): prompt += "\n\n" + tasks.tr("tree.need.service_line", owner=br.speaker_name(ev))   # 待归属的话走主控这一轮（约定 4.5 第 18 句）：提示末尾一行 [服务]
                waiting = br.missed_words(key, ev["message_id"])
                if ev.get("chat_type") != "p2p": prompt += br.owner_ctx_note(ctx, quoted, ev, {x.get("id") for x in waiting})   # 群里：前文里主人说过的话连同消息号列给主控（要拿它派活就 handoff --of）
                prompt += br.missed_note(waiting, ev)   # 这个会话里还没被接住的主人话连同消息号告诉主控：这一轮转交必须写 --of 点明是哪一句
                result = br.run_claude(key, s, prompt, owner, owner and ev.get("chat_type") == "p2p", ev.get("chat_id", ""),
                                    on_extra=lambda x: br.deliver(ev, key, x, in_thread, sent), idem=ev.get("message_id"), owner_text=ev.get("content") or "",
                                    initiator=br.member_info(ev).get("initiator"))
                br.turn_clock("agent_end_at")
        except br.QuotaOut: result, stuck = None, True
        except br.Cancelled: result, cancelled = None, True
        except CommandTimeout as x:
            if getattr(br.TL, "reply_stream", None): br.TL.reply_stream.abort()
            br.turn_failed(key)
            result = tasks.tr("ctrl.command_timeout", minutes=max(1, round(x.timeout / 60)))
        except subprocess.TimeoutExpired:
            if getattr(br.TL, "reply_stream", None): br.TL.reply_stream.abort()
            br.turn_failed(key)
            result = T('这活儿超时了，我先停了。太大的活儿请回终端开个会话来做。')
        except Exception as e:
            if getattr(br.TL, "reply_stream", None): br.TL.reply_stream.abort()
            br.log.exception("handle failed")
            br.TL.turn_failed = True
            result = br.internal_error(ev, "controller")
        if ev.get("chat_type") == "p2p": devices.release_holder("chat:" + (ev.get("chat_id") or ""))   # 聊天一轮结束就还设备
        cancelled = cancelled or br.turn_cancelled()   # 回复拼好了才撤回：也不发，里面交给服务的命令随回复一起不办
        if cancelled: return br.turn_cancelled_end(ev, rid, T('中止'))
        if stuck:
            if getattr(br.TL, "reply_stream", None): br.TL.reply_stream.abort()   # 额度用完这轮不发了：开着的卡片也要关掉，不留半截话一直转
            if not stream: br.react_off(ev["message_id"], rid)
            if not ev.get("quota_told"):
                end = max([x[1] for x in tasks.quota_over() if x[2]] or [0])
                br.reply(ev, T('Claude 额度用完了') + (T('，{0} 恢复', tasks.tzfmt('%m-%d %H:%M', end)) if end else "") + T('。这条我记下了，恢复后自动回你。'), in_thread, key="quota")
            br.ACTIVE.pop(ev.get("message_id"), None); br.TL.act = None
            raise br.QuotaOut()
        if result or (not sent and not ev.get("proj") and not ev.get("no_route")):
            redo = None if ev.get("proj") else lambda note: br.run_claude(key, br.get_session(key), note, br.is_owner(ev), br.is_owner(ev) and ev.get("chat_type") == "p2p", ev.get("chat_id", ""), quiet=True, initiator=br.member_info(ev).get("initiator"))
            try: br.deliver(ev, key, result, in_thread, sent, redo)
            except br.QuotaOut: br.log.warning("redo skipped: quota out")
            except br.Cancelled: return br.turn_cancelled_end(ev, rid, T('中止'), bool(sent))   # 补发时重跑被撤回
        if not getattr(br.TL, "turn_failed", False): br.turn_done(key, ev)   # 这一轮连命令都办完了：叫起它的主人话被接住，之前没接住的一并清掉；没跑成的留给下一轮（转交要写 --of）
        br.close_turn_stream()
        br.ACTIVE.pop(ev.get("message_id"), None); br.TL.act = None
    finally:
        br.close_turn_stream()   # 任何退出路径都清掉线程本地的流式卡片句柄，同线程下一轮不串推旧卡
        br.TL.react_call = None
        if not stream: br.react_off(ev["message_id"], rid)   # 这一轮到此都要撤表情：上面每条路都撤过了这里是空操作；异常冒出去、续跑也走到这里，不留表情


def react_off(mid, rid):
    """撤这一轮的“在想”。后台发的表情（ReactCall）先等它的请求返回、记下“收到→表情”，再撤；流式渠道没撤过就不动。"""
    if isinstance(rid, br.ReactCall):
        rid.wait(); br.turn_clock("react_at", rid.at); rid.off()
    elif rid: br.unreact(mid, rid)


def close_turn_stream():
    """一轮收尾：还开着的流式卡片关一次。不回、空结果、补发时额度被吞这些走不到 deliver 收尾的路径也盖到；对已关的是空操作。"""
    rs = getattr(br.TL, "reply_stream", None)
    br.TL.reply_stream = None
    if rs is not None and getattr(rs, "started", False): rs.abort()


def turn_cancelled_end(ev, rid, why, said=False):
    """被撤回、被 /cancel 中止的一轮收尾：不回复，收掉“思考中”，记成处理完。会话映射不动，下一条照常 --resume。
    叫起它的那句是人主动不要了的，不留给下一轮当“还没接住”（不然取消了的活又被翻出来办）；更早没接住的照旧留着。"""
    with br.lock:
        s = br.sessions.get(br.session_key(ev))
        if s is not None and any(x.get("id") == ev.get("message_id") for x in s.get("missed") or []):
            s["missed"] = [x for x in s["missed"] if x.get("id") != ev.get("message_id")]; br.save(br.SESS_FILE, br.sessions)
    br.close_turn_stream()
    br.ACTIVE.pop(ev.get("message_id"), None); br.TL.act = None
    if br.channels.of(ev).caps.typing == "stream":   # 流式的“在想”（企微）停了会一直转，中止也要有一条回复收尾
        if not said: br.channels.of(ev).reply(ev, T('（这一轮已中止，没有回复。）'))
    elif rid: br.react_off(ev["message_id"], rid)
    tasks.decide(T('聊天中止'), session=br.session_key(ev), why=f"{why}：{ev.get('message_id')}")
    return None


def run_marks(ev, result, steps):
    for what, fn in steps:
        try: result = fn(result)
        except Exception:
            br.log.exception("%s failed", what); result += "\n\n" + br.internal_error(ev, "controller")
    return result


EXEC_TASKCTL, EXEC_HOLD = "taskctl", "holdpause"   # 一轮里的执行器类别是内存里的固定标识，不是给人看的中文词


def command_op(r):
    """一条命令记录归哪个执行器。task/drop-plan 都是管任务，stop/resume 都是停工复工。"""
    return {"task": EXEC_TASKCTL, "drop-plan": EXEC_TASKCTL, "stop": EXEC_HOLD, "resume": EXEC_HOLD}.get((r or {}).get("op"), (r or {}).get("op"))


def run_ordered(ev, result, errs=None, notes=None, follow=True):
    """一轮里交来的命令严格按写下的顺序逐条执行：每次只把当前这一条记录交给它的执行器，执行器不能再顺手吃掉后面别的命令。
    为什么动这个：5.3.0 以前按类型分批（转交先于管任务），同一轮先写取消再写转交时，转交先进收件箱，取消随后把没读的指令一起埋掉；
    只按类型的首次出现排还是不够，A-B-A 交错时后面的 A 会跑到前面的 B 之前。"""
    lines, out, changed = (result or "").split("\n"), [], False
    instruct_count, saw_handoff = {}, False
    for line in lines:
        r = team.rec_of(line)
        op = command_op(r)
        if r is None or op not in ("instruct", "handoff", "dispatch", "schedule", EXEC_TASKCTL, EXEC_HOLD) or (not follow and op in ("instruct", EXEC_TASKCTL)):
            out.append(line); continue
        changed = True
        saw_handoff = saw_handoff or op == "handoff"
        try:
            if op == "instruct": piece = br.chat_followups(ev, line, instruct_count)
            elif op == EXEC_HOLD: piece = br.hold_marks(ev, line)
            elif op == "handoff": piece = br.handover(ev, line, errs)
            elif op == "schedule": piece = br.schedule_directive(ev, line)
            elif op == "dispatch": piece = br.task_directive(ev, line, errs, notes)
            else: piece = br.ctl_turn(ev, line, errs) if errs is not None else br.ctl_turn(ev, line, [])
        except Exception:
            br.log.exception("%s failed", op); piece = br.internal_error(ev, "controller")
        if piece: out.extend(piece.split("\n"))
    if errs is not None and not saw_handoff:
        try: br.handover(ev, "", errs)   # 转交仍是回复处理的一段：办理函数自身抛错时要让人看到“没转成”，不能因为这一轮没有可执行记录就静默
        except Exception:
            br.log.exception("handoff failed"); out.append(br.internal_error(ev, "handoff")); changed = True
    return "\n".join(out).strip() if changed else result


def process(ev, result):
    """拆出回复里的标记并执行，返回要说的话。命令交来的记录严格按写下的顺序执行（5.3.1）。"""
    return run_ordered(ev, result)


def turn_clock(mark, at=None):
    """这一轮的一个计时点。第一次到的才算：补发、重试不盖掉首个可见回复。at 是别处记下的时刻（表情请求是在后台线程里返回的）。"""
    t = getattr(br.TL, "turn_times", None)
    if t is not None and mark not in t: t[mark] = at or time.time()


def finish_turn_timing(key):
    """一轮最终回复真的发出后记账：recv→表情、recv→首字、智能体结束→发出，毫秒。内存里留最近 20 轮。
    日志里再多拆四段（/status 不看它们）：ctx 取前文、init 起进程到智能体报 init、model init 到第一个模型事件、card 首字到卡片可见；没有的段记 -1。"""
    t = getattr(br.TL, "turn_times", None)
    if not t or t.get("done") or not t.get("agent_end_at") or not t.get("first_at") or not t.get("sent_at"): return
    h = getattr(br.TL, "react_call", None)
    if h is not None: h.wait(); br.turn_clock("react_at", h.at)   # 表情在后台发：它还没返回就等到返回，这一段计的是请求真回来的时刻
    recv = t.get("recv_at") or t["first_at"]
    row = {
        "react": max(0, round((t.get("react_at", recv) - recv) * 1000)),
        "first": max(0, round((t["first_at"] - recv) * 1000)),
        "send": max(0, round((t["sent_at"] - t.get("send_start_at", t["agent_end_at"])) * 1000)),
    }
    span = lambda a, b: max(0, round((t[b] - t[a]) * 1000)) if t.get(a) is not None and t.get(b) is not None else -1
    fine = {"ctx": span("ctx_start_at", "ctx_at"), "init": span("spawn_at", "init_at"), "model": span("init_at" if t.get("init_at") is not None else "spawn_at", "model_at"),
            "card": span("first_char_at", "first_at"), "reuse": 1 if t.get("keep_reuse") else 0}
    t["done"] = True
    with br.lock:
        br.TURN_TIMES.append(row); del br.TURN_TIMES[:-20]
    br.log.info("turn-ms %s recv_react=%d recv_first=%d agent_send=%d ctx=%d init=%d model=%d card=%d reuse=%d", key, row["react"], row["first"], row["send"],
                fine["ctx"], fine["init"], fine["model"], fine["card"], fine["reuse"])


def turn_timing_line():
    """/status 里的回复速度行：最近 20 轮三个计时各自的中位数。还没有完整一轮时是空串。"""
    rows = list(br.TURN_TIMES[-20:])
    if not rows: return ""
    med = lambda k: round(statistics.median(x[k] for x in rows))
    return tasks.tr("status.turn_times", n=len(rows), react=med("react"), first=med("first"), send=med("send"))


def stream_progress(text):
    """智能体流出的累积文本推给当前这一轮的流式回复；没有流式回复（渠道不支持、网关不在、配置关掉）就什么都不做。"""
    rs = getattr(br.TL, "reply_stream", None)
    if rs and text: br.turn_clock("first_char_at")   # 第一个字到了；推到卡片上、人看得见是 first_at
    if rs and rs.push(text) and getattr(rs, "text", ""): br.turn_clock("first_at")


def needs_attribution(ev):
    """这一轮是不是带着“待归属”的话（约定 2.8 的 H 行）：主人在自己私聊里说的，没点到成员（名字前缀）、任务（短名#N）、项目（项目短名出现在句子里），
    不是“主控：”开头、不是引用回复、不是服务合成的（no_route、投递叫醒）。只在主控这一轮判：服务不替主人挑根，交主控用一条命令定。"""
    text = (ev.get("content") or "").strip()
    if not text or not br.is_owner(ev) or ev.get("chat_type") != "p2p" or ev.get("no_route") or ev.get("deliver") or ev.get("parent_id"): return False
    if text.startswith("/") or br.FOLLOW_RE.match(br.plain(ev)) or br.member_prefix(ev): return False
    m = re.match(r"^\s*([\w.-]+)\s*[:：]", br.plain(ev))
    if m and m.group(1) in {w for w in tasks.i18n.aliases("layer", "ctrl", "zh") + tasks.i18n.aliases("layer", "ctrl", "en") if w}: return False
    plain = br.plain(ev)
    return not any(p and p in plain for p in br.projects())


def pushback_lines(ev, result):
    """主控把待归属的话推回给主人（“请再说一遍”“请指明是哪个任务”）：回复不发，退回重写（约定 2.8 硬的第 4 条、4.5 第 19 句）。词表在 i18n（tree_pushback）。
    只对带着待归属的话的那一轮；返回要退回的原因，空表就是照发。"""
    if not br.needs_attribution(ev): return []
    said = br.talk_only(result or "")
    low = said.lower()
    hit = ""
    for w in tasks.i18n.aliases("tree_pushback", "phrase") + tasks.i18n.aliases("tree_pushback", "phrase", "en"):
        if not w: continue
        i = low.find(w.lower())
        if i < 0: continue
        before, after, word = low[:i], low[i + len(w):], w.lower()
        zh_marks = tasks.i18n.aliases("tree_pushback", "ask_zh", "zh")
        en_marks = sorted(tasks.i18n.aliases("tree_pushback", "ask_en", "en"), key=len, reverse=True)
        q_marks = tasks.i18n.aliases("tree_pushback", "question_end", "zh")
        zh_re = "|".join(re.escape(x) for x in zh_marks)
        en_re = "|".join(re.escape(x) for x in en_marks)
        asks_zh = (word and word[0] in zh_marks) or re.search(r"(" + zh_re + r")[^。！?!]{0,20}$", before)
        asks_en = word.startswith("please") or re.search(r"(" + en_re + r")\s*$", before) or re.match(r"\s*[,，]?\s*please\b", after)
        question = "?" in after or any(x in after for x in q_marks)
        if asks_zh or asks_en or question:
            hit = w; break
    return [tasks.tr("tree.pushback.receipt", phrase=hit, owner=br.speaker_name(ev))] if hit else []


def member_names():
    """本实例在岗成员的名字（内部名、给人看的名字和主人加的别名，去重）。认“声称转交”时只认这些真实成员名（主幕僚裁定，MR3 复审后 2）；
    别名跟名字一样认：主人叫别名时主控回“已转给 别名”也算点名了人。"""
    tk = tasks._me()
    return [w for w in dict.fromkeys(x.strip() for m in tasks.members.live(tk) for x in (m.get("name"), tasks.members.display(m), *tasks.members.aliases_of(m)) if x and x.strip())]


def member_roster():
    """主人私聊那一轮带上的成员花名册（接在提示末尾，跟看板一起变了才带，见 with_board）：在岗成员一行一个——名字、主人加的别名、头衔、项目。
    主控照它认人：主人叫别名时知道是谁。没有成员返回空串。"""
    tk, M = tasks._me(), tasks.members
    rows = []
    for m in sorted(M.live(tk), key=lambda m: (m.get("project") or "", M.display(m))):
        alias = tk.tr("members.aliases_inline", aliases=tk.tr("misc.join").join(M.aliases_of(m))) if M.aliases_of(m) else ""
        rows.append(T('- {0}{1}：{2}', M.display(m), alias, " · ".join(x for x in (M.title_text(m), m.get("project")) if x)))
    return T('\n\n[成员] 在岗成员，名字后面是{0}叫的别名（{0}的话以名字或别名开头、后面跟空白、逗号或冒号的，服务直接送给它，不经过你）：\n{1}', br.OWNER_NAME, "\n".join(rows)) if rows else ""


def claim_phrase(result):
    """回复里声称已经交给、转给、派给本实例哪个成员的那个词；没有返回 None。只认完成态说法（词表在 i18n，tree_claim）后面、同一分句里跟着在岗成员的名字
    （主幕僚裁定，MR3 复审后 2）。按分句认：问句不算；说法前面带着“上次、之前”这类词的（在说以前交出去的那件）不算；
    前面带着“建议、可以、应该、should、could”这类建议说法的（建议交给谁）一律不算。"""
    def table(ident, lang=""): return [w.lower() for w in tasks.i18n.aliases("tree_claim", ident, lang) if w]
    phrases, past, advice = table("phrase"), table("past"), table("advice", "zh")
    markers = [re.compile(r"(?<![\w-])(?:" + re.escape(w) + r")(?![\w-])") for w in table("advice", "en")]   # 英文按整词认
    names = [(n.lower(), n.isascii()) for n in br.member_names()]
    def named(after): return any((re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", after) if ascii_ else n in after) for n, ascii_ in names)
    end = "".join(re.escape(w) for w in table("end"))
    done = [(v, re.escape(v) + r"\s*" + re.escape(n) + r"\s*" + end) for v in table("verb") for n, _ in names if n]   # 动词、成员名、句尾词连着写
    for m in re.finditer(r"[^，。；,;!！?？\n]+[?？]?", br.talk_only(result or "")):
        clause = m.group(0).lower()
        if clause.rstrip().endswith(("?", "？")): continue
        hit = next((w for w in phrases if w in clause), None)
        if not hit:
            hit = next((v for v, pat in done if re.search(pat, clause)), None)
        if not hit: continue
        at = clause.index(hit)
        if any(w in clause[:at] for w in past + advice) or any(r.search(clause[:at]) for r in markers): continue
        after = clause[at + len(hit):]
        if named(after): return hit
    return None


def claim_lines(ev, result):
    """主控的回复说已经转交、派了活，这一轮却没办成任何转交（约定 2.8 硬的第 1 条；主幕僚裁定，MR3 合入盲验收后 6 收窄成这一种）：回复不发，
    退回重写。主控没说交出去的（闲聊、问答的直接回答）不退回。只对带着待归属的话、这句还没记到需求上的那一轮。"""
    if ev["handed"] or ev.get("made") or not br.needs_attribution(ev) or tasks.words_attributed(ev.get("message_id")): return []
    hit = br.claim_phrase(result)
    return [tasks.tr("tree.claim.receipt", phrase=hit, owner=br.speaker_name(ev))] if hit else []


def unassigned_lines(ev, key):
    """这一轮的转交没写 --need、成员名下有根，被收件格拒了，主人的话还没记到任何一件需求根上（约定 2.8 硬的第 2 条）：回复不发，
    带着候选退回重写。只认这一轮自己被拒的那条（会话键和主人这句都对得上）。"""
    miss = br.NEED_MISSING.get(key)
    if not miss or miss[1] != (ev.get("content") or "").strip() or tasks.words_attributed(ev.get("message_id")): return []
    npool = br.group_seen_pool(ev) if ev.get("chat_type") == "group" else None
    cand = T('、').join(tasks.ref(x) + " " + tasks.node_title(x) for x in tasks.member_need_roots(miss[0], pool=npool)[:5])
    return [tasks.tr("tree.unassigned.receipt", member=tasks.members.name_of(tasks._me(), miss[0]) or miss[0], candidates=cand, owner=br.speaker_name(ev))]


def owner_reason_text(err):
    """这条失败给主人看的版本：DualNote 用 owner_text（不带主控命令行），别的失败就是它自己的文字。"""
    return str(getattr(err, "owner_text", str(err)) or "")


def _edgeless(x):
    """逐字核对前去掉头尾的空白和标点；中间的一个字、一个空格都不替主控改。"""
    s = str(x or "")
    edge = lambda ch: ch.isspace() or unicodedata.category(ch).startswith("P")
    a, b = 0, len(s)
    while a < b and edge(s[a]): a += 1
    while b > a and edge(s[b - 1]): b -= 1
    return s[a:b]


def failure_reason_said(result, err):
    """主控最后的话里有没有逐字包含这条失败的主人版原因。只认原样子串（头尾空白和标点不算差别）：
    不按原因码、片段或词重叠猜“转述过”——猜宽了会把没派出去的原因吞掉。"""
    owner = _edgeless(owner_reason_text(err))
    return bool(owner) and owner in str(result or "")


_HANDED_NEG = re.compile(r"要不要|是否|还没|尚未|未交|未转|没有交|没有转|没交|没转|不要交|不要转|别交|别转|[？?]|\b(?:not|never|haven't|hasn't|didn't|won't|don't|should\s+i|whether)\b", re.I)


def _handed_in_clause(result, item):
    """群聊 handoff 归属行核对：同分句含归属词和这个成员的名字/别名，且不是问句或否定句（“要不要交给小明 shop#1？”不算）。"""
    names = [str(x).casefold() for x in item.get("names") or () if x]
    if not names: return False
    zc = lambda ns, ident: [w.lower() for w in tasks.i18n.aliases(ns, ident, "zh") if w]
    em = lambda ns, ident: [w.lower() for w in tasks.i18n.aliases(ns, ident, "en") if w]
    words = zc("tree_claim", "phrase") + em("tree_claim", "phrase") + zc("tree_claim", "verb") + em("tree_claim", "verb")
    parts = re.split(r"([，。；,;!！?？\n]+)", br.talk_only(result or ""))
    for i in range(0, len(parts), 2):
        clause, term = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
        if "?" in term or "？" in term: continue
        low = clause.lower()
        if _HANDED_NEG.search(low): continue
        if any(w and w in low for w in words) and any(n in low for n in names): return True
    return False


def group_handed_missing(result, items):
    """群聊 handoff 成功的每一项都必须在回复里说清（归属词+成员名、精确编号、状态词）；缺的列出来补一行。"""
    missing = []
    for it in items or []:
        ok = _handed_in_clause(result, it)
        ref = it.get("ref") or ""
        if ok and ref:
            ok = bool(re.search(r'(?<![A-Za-z0-9_#.-])' + re.escape(ref) + r'(?![0-9A-Za-z_])', result or ""))
        if ok and it.get("status_text"):
            ok = it["status_text"] in (result or "")
        if not ok: missing.append(it)
    return missing


def group_handed_finish(ev, result):
    """群聊 handoff 成功、回复却缺归属行：统一在这里补一行（deliver 在 with_retry/process 之后跑一次；空回复或 [不回] 跳过）。"""
    if not isinstance(ev, dict) or ev.get("chat_type") != "group" or not ev.get("handed_detail"): return result
    if not result or not str(result).strip() or team.SILENT.match(str(result)): return result
    done = ev.setdefault("_handed_appended", set())
    key = lambda it: (it.get("key") or it.get("member"), it.get("ref"))
    missing = [it for it in group_handed_missing(result, ev.get("handed_detail") or []) if key(it) not in done]
    if not missing: return result
    for it in missing: done.add(key(it))
    return ((str(result).strip() + "\n" + br.group_handed_line(missing)).strip())


def with_retry(ev, key, result, redo, follow=True):
    """[方案]、[转交]、[派活] 没办成时，回复先不发：把回执交回同一个会话重写，最多两次。人看到的“已派、已转”都是真办成的。
    [任务指令]、[停]、[定时] 等最后定稿那条才执行，重写不会重复执行。follow=False：[任务指令] 由调用方按任务回报的限次处理。"""
    orig_ev = ev
    ev, notes = dict(ev, handed=set(), handed_need=set(), made=0, ctl_done={}, ctl_try=-1), []
    sticky = []   # 这一轮里主人必须看到的失败（跨轮累计）：主控重写改口、把没成的命令整个丢掉，失败和原因照样附在给主人的话后面
    def sticky_add(xs):
        for x in xs:
            if str(x) not in [str(y) for y in sticky]: sticky.append(x)
    def sticky_text(exclude=(), result=None):
        excl = [str(x) for x in exclude]
        rows = []
        for x in sticky:
            if str(x) in excl or (result is not None and failure_reason_said(result, x)): continue
            rows.append(tasks.tr("bridge.err_note", why=owner_reason_text(x)))   # 给主人看的用主人版（没有命令行）；主控版只进重写提示
        return "\n".join(rows)
    sticky_add(br.TURN_FAILS.get(key) or [])   # 第一轮里主控当场敲、没办成的服务命令（合并预演被拒这类）：原因先记进来，重写改口也丢不掉
    for i in range(3):
        errs = []
        result = run_ordered(ev, result, errs, notes, follow=follow)   # #88：没办成的转交、派活、管任务跟原来一样退回重写；执行顺序按写下的先后
        if follow: errs.extend(br.unmarked_release(ev, result))
        push = br.pushback_lines(ev, result) if follow and not errs else []
        errs.extend(push)   # 主控把待归属的话推回给主人：同样退回重写（约定 4.5 第 19 句）
        claim = br.claim_lines(ev, result) if follow and not errs else []   # 声称已经转交、派活，这一轮却没办成（约定 2.8 硬的第 1 条，主幕僚裁定 6）：退回重写
        errs.extend(claim)
        pend = br.unassigned_lines(ev, key) if follow and not errs else []   # 转交没写 --need 被拒、这句还没归属（约定 2.8 硬的第 2 条）：退回重写
        errs.extend(pend)
        if not errs:
            extra = sticky_text(result=result) if sticky else ""
            if extra: result = ((result or "").strip() + "\n\n" + extra).strip()   # 不猜转述：最后的话没有逐字带上这条主人版原因就附；逐字带过的不再重复贴
            break
        fatal = list(dict.fromkeys(x for x in errs if getattr(x, "fatal", False)))
        if fatal:   # 实例状态写坏一类：主控改写救不了，不退回重写（退回了，主控改口只说一句话，上一轮的原因就跟着丢了）；原因当场拼进给主人的回复
            extra = sticky_text(exclude=fatal, result=result)
            rows = [tasks.tr("bridge.fatal_note", why=owner_reason_text(x)) for x in fatal if not failure_reason_said(result, x)]
            if extra: rows.append(extra)
            if rows: result = ((result or "").strip() + "\n\n" + "\n".join(rows)).strip()
            break
        tasks.decide(T('回执退回'), session=key, why=T('；').join(str(x) for x in errs)[:300])
        shown_errs = [x for x in errs if x not in pend and x not in claim and x not in push and not getattr(x, "internal", False)]   # 内部回执绝不拼进主人的回复：待归属的两次还不定由服务按新根办；写给主控的拒收、用法、候选（--need、--title）只进重写提示，主人只收主控最后说的话
        if claim: shown_errs.append(tasks.tr("tree.claim.owner_note"))   # 改了两次还说已经交了：回复照发，末尾照实告诉主人没交成
        sticky_add(shown_errs)
        done = notes + [T('转交 {0}', p) for p in sorted(ev["handed"])] + list(ev["ctl_done"].values())
        again = None
        if i < 2:
            try: again = redo(T('[服务回执] 你上一条回复没发出去。\n没成的：\n') + "\n".join("- " + str(x) for x in errs)
                              + (T('\n已经办成的（不要再写）：\n') + "\n".join("- " + x for x in done) if done else "")
                              + T('\n没列在没成里的命令已经按写下的顺序执行过，不要再交；没成的改好后用命令重新交，再重写整条回复。没法办就照实说没办成。'))
            except Exception: br.log.exception("receipt redo failed")
        if again is None:
            extra = sticky_text(result=result) if sticky else ""
            result = (result + "\n\n" + extra).strip() if extra else result; break   # 写死全角标点改走 i18n：英文实例是半角带空格
        result = again
        sticky_add(br.TURN_FAILS.get(key) or [])   # 重写这一轮里又敲了没办成的命令：一并带上
    br.TURN_FAILS.pop(key, None)
    miss = br.NEED_MISSING.pop(key, None)
    if ev.get("handed_detail") is not None and ev.get("handed_detail") is not orig_ev.get("handed_detail"):
        orig_ev["handed_detail"] = ev.get("handed_detail")   # deliver 在 with_retry 之后统一核对群聊归属行
    fallback = i == 2 and redo is not None and bool(miss and len(miss) > 2 and miss[2] >= 2)   # 三次都没办成，而且这句被拒过两次（只拒一次、后面改口不交了的不算）
    if follow and fallback and miss and miss[1] == (ev.get("content") or "").strip() and not tasks.words_attributed((miss[3] if len(miss) > 3 else "") or ev.get("message_id")):
        try: result = ((result or "").strip() + "\n" + br.need_fallback(ev, miss[0], miss[3] if len(miss) > 3 else "")).strip()   # 同一句被拒两次还不定：服务按新根办（约定 2.8 硬的第 3 条）；只拒一次不算。转交写了 --of 的，原话是它指的那一句
        except Exception: br.log.exception("need fallback failed")
    if follow and ev.get("handed_need") and br.needs_attribution(ev) and not br.claim_phrase(result): result = ((result or "").strip() + "\n" + br.handed_line(dict(ev, handed=ev["handed_need"]))).strip()   # 办成以后回复末尾多一行“已交给 X”（约定 4.5 第 18 句）；主控自己已经说了交出去的不再补
    result = run_ordered(ev, result, follow=follow)   # 重写后剩下没执行过的类型（或第一轮没走到的）仍按写下的顺序收尾；已执行的记录行已被去掉，不会重复
    return "\n\n".join(x for x in [result] + notes if (x or "").strip())


def empty_ack(text):
    """主控的空泛短回：收到、好的、OK 这类没有信息量的一句。"""
    x = re.sub(r"[\s。\.，,！!？?～~]+", "", (text or "").strip()).lower()
    return bool(x) and x in {re.sub(r"\s+", "", w.lower()) for w in tasks.tr("chat.empty_acks").split("|") if w}   # 词表里的词也压掉空白再比：got it 对得上 Got it.


PROGRESS_REF = r"([^\s，。；;,.!?！？()（）\[\]{}<>`'\"]+#\d+)"


def progress_claim_refs(text):
    """回复里明确写成“短名#N 在做 / in progress”的编号。否定句不算；只认带编号的，没编号的自由表述不靠猜。"""
    words = tasks.i18n.alt("progress_claim", "doing")
    before = re.compile(PROGRESS_REF + r"[^\n。；;.]{0,30}?(?:" + words + r")", re.I)
    after = re.compile(r"(?:" + words + r")[^\n。；;.]{0,30}?" + PROGRESS_REF, re.I)
    neg = re.compile(r"(?i)(?:" + tasks.i18n.alt("progress_claim", "not_doing") + r")")
    out = []
    for line in (text or "").splitlines():
        if neg.search(line): continue
        for m in list(before.finditer(line)) + list(after.finditer(line)):
            r = m.group(1).strip()
            if tasks.parse_ref(r) and r not in out: out.append(r)
    return out


def board_progress_correction(ev, text):
    """主人私聊这一轮才带看板：回复说某编号在做，而当前看板没有这个编号，附一句机器更正。"""
    if not (br.is_owner(ev) and ev.get("chat_type") == "p2p"): return ""
    refs = progress_claim_refs(text)
    if not refs: return ""
    b = team.board(tasks._me(), None)
    shown = set(re.findall(r"(?m)^·\s+(\S+#\d+)\s", b or ""))
    bad = [x for x in refs if x not in shown]
    return tasks.tr("board.progress_correction", refs=tasks.tr("misc.join").join(bad)) if bad else ""


def deliver(ev, key, result, in_thread, sent, redo=None):
    """一个结果发回聊天：先拆 [任务指令]、[转交]、[派活]，再回复。一轮里中途的结果和最后的结果走同一条路。
    同一条消息第二次起换幂等键；企微第二次起改成往会话里发，不再引用回复。"""
    if br.TASKS_ON and result: result = br.with_retry(ev, key, result, redo) if redo else br.process(ev, result)
    result = group_handed_finish(ev, result)
    result = team.visible(result or "")
    if result and not team.SILENT.match(result):
        correction = board_progress_correction(ev, result)
        if correction: result = result + "\n\n" + correction
    if ev.get("welcome_sent") and empty_ack(result): return   # 欢迎已经说了下一步：主控只回“收到”时不再刷一条空泛回执
    if not result:
        if ev.get("welcome_sent"): return
        if not sent and not ev.get("idem") and not ev.get("no_route") and br.channels.of(ev).caps.typing == "stream": result = T('收到。')   # 流式的“在想”（企微）要有收尾
        else: return
    n = len(sent); sent.append(1)
    if getattr(br.TL, "turn_times", {}).get("agent_end_at"): br.turn_clock("send_start_at")   # “智能体结束→发出”只计发送本身：进发送块才打点，前面的拆命令、补发重写不算
    rs = getattr(br.TL, "reply_stream", None) if n == 0 else None
    if rs is not None: br.TL.reply_stream = None
    if rs is not None:
        out_id = rs.finish(result)   # 别家主控拿不到增量也开同一种卡片，收尾一次写满
        if out_id is False:
            closed = rs.abort()
            if closed and getattr(rs, "final_complete", False):
                out_id = rs.message_id or True   # 最终全文已在卡片里，第三次关闭认到 already_closed：不能再整发一条
            else:
                out_id = br.reply(ev, team.plain_inline(result), in_thread, key=None)   # 卡片没收尾成功，退回的是纯文字：行内 Markdown 记号不能露出来
    elif n and br.channels.of(ev).caps.typing == "stream":   # 流式“在想”的渠道（企微）第二条起改往会话发，不再引用回复
        out_id = br.channels.of(ev).send(ev["chat_id"], team.plain_inline(result), key=f"x{n}")
    else:
        out_id = br.reply(ev, team.plain_inline(result), in_thread, key=f"x{n}" if n else None)   # 没走卡片的就是纯文字投递
    if out_id is not False:
        br.turn_clock("first_at")
        if getattr(br.TL, "turn_times", {}).get("agent_end_at"): br.turn_clock("sent_at")
        br.finish_turn_timing(key)
    with br.lock: cur_s = br.sessions.get(key)
    if cur_s is not None and isinstance(out_id, str): br.mark_seen(cur_s, [out_id])
    if ev.get("ftask") and br.FT:
        try: br.FT.replied(ev["ftask"], result)
        except Exception: br.log.exception("task reply not recorded")


def with_board(s, prompt, pm, show):
    """看板接在消息末尾：变了才带，不改会话里已有的内容，不动缓存前缀。成员花名册（member_roster，带别名）跟看板共用这一个“变了才带”的记号。"""
    if not show: return prompt
    b = team.board(tasks._me(), pm)
    cc = br.cc_text()   # 5.0：成员和主人、上下级之间最近的往来，主控只看不用回
    r = br.member_roster()
    sig = (b or "") + "\n" + cc + "\n" + r
    if not sig.strip() or sig == s.get("board"): return prompt
    with br.lock: s["board"] = sig
    return prompt + (T('\n\n[看板] 服务按任务状态生成，说进度只照它：\n{0}', b) if b else "") + (T('\n\n[抄送] 成员和{0}、上下级之间最近的往来（服务记的，你只看不用回；要你办的事会另外叫你）：\n{1}', br.OWNER_NAME, cc) if cc else "") + r


def _pause_receipt(ref, code, on):
    key = {"paused": "stop.receipt.paused" if on else "stop.receipt.resumed",
           "resumed": "stop.receipt.resumed",
           "already_held": "stop.receipt.already_held", "not_held": "stop.receipt.not_held",
           "ended": "stop.receipt.ended", "cloud_running": "stop.receipt.cloud_running",
           "schedule": "stop.receipt.schedule", "need_root": "stop.receipt.need_root"}.get(code, "stop.receipt.ended")
    return tasks.tr(key, ref=ref, bt=br.BT)


def pause_task_cmd(ref_text, on, ev=None):
    """/stop、/resume 和主控交来的 stop/resume：按具体任务编号（或需求根）停工/复工，返回给人看的回执。
    群聊里按同群和发起人可见性解析，私聊起源、他群和无权都拒绝、不回显编号；需求根逐个操作其下活跃的非根任务并汇总。"""
    pool = tasks.all_tasks()
    group = bool(ev and ev.get("chat_type") == "group")
    seen_g = by_id = None
    if group:
        seen_g, pool, by_id = br.visible_pool(ev)
        t, cands = tasks.resolve(ref_text, br.command_resolve_pool(ev, pool, by_id))
    else:
        t, cands = tasks.resolve(ref_text, pool)
    if not t:
        if len(cands) > 1: return br.ambiguous(ref_text, cands, br.in_group(ev), ev=ev)
        if group:
            denied = br.group_ref_denied(ref_text, ev, seen_g, pool, by_id)
            if denied: return denied
        return br.not_found(ref_text, seen_g if group else pool, br.in_group(ev), ev=ev)
    if group and br.private_origin_node(t, pool=pool, by_id=by_id):
        return tasks.tr("task.private_origin_group")
    if group and not br.group_task_visible(t, ev, pool=pool, by_id=by_id):
        return tasks.tr("stop.other_group")
    def record(task, code):
        tasks.decide(T('任务停工') if on else T('任务复工'), task=tasks.ref(task), why=code)
    if tasks.is_need_root(t):
        kids = [x for x in tasks.tree_nodes(t["id"], pool) if x["id"] != t["id"] and not tasks.is_need_root(x)
                and x.get("status") in tasks.ACTIVE + ("pending",) and not x.get("superseded_by")]
        if group: kids = [x for x in kids if br.group_task_visible(x, ev, pool=pool, by_id=by_id)]
        if not kids: return tasks.tr("stop.root.empty_pause" if on else "stop.root.empty_resume", ref=tasks.ref(t))
        refs, chats, other = [], 0, {}
        for child in kids:
            code, after = tasks.pause_one_task(child, on)
            record(after or child, code)
            chat = tasks.is_chat_task(child)
            if code in ("paused", "resumed"):
                if chat: chats += 1
                else: refs.append(tasks.ref(after or child))
            else:
                if chat: chats += 1
                else: other.setdefault(code, []).append(tasks.ref(after or child))
        parts = []
        if refs: parts.append(("、" if tasks.LANG == "zh" else ", ").join(refs))
        if chats: parts.append(tasks.tr("hold.chat_count", count=chats))
        for code, xs in other.items():
            parts.append(tasks.tr("stop.code." + code) + ("：" if tasks.LANG == "zh" else ": ") + ("、" if tasks.LANG == "zh" else ", ").join(xs))
        head = tasks.tr("stop.root.pause_head" if on else "stop.root.resume_head", ref=tasks.ref(t))
        return head + ("：" if tasks.LANG == "zh" else ": ") + ("；" if tasks.LANG == "zh" else "; ").join(parts)
    code, after = tasks.pause_one_task(t, on)
    record(after or t, code)
    return _pause_receipt(tasks.ref(after or t), code, on)


def hold_marks(ev, result):
    """主控替主人交的 tasks.py stop / resume：服务直接执行，按任务编号停/复工。"""
    if not any((team.rec_of(l) or {}).get("op") in ("stop", "resume") for l in (result or "").split("\n")): return result
    out = []
    for l in result.split("\n"):
        r = team.rec_of(l)
        if r is None or r.get("op") not in ("stop", "resume"): out.append(l); continue
        what, ref_text = ("停" if r["op"] == "stop" else "继续"), str(r.get("task") or "").strip()
        if ev.get("proj") or (what == "继续" and ev.get("idem")): out.append(T('（{0} {1} 没执行：停工、复工要{2}亲口说，由主控交。）', what, ref_text, br.OWNER_NAME)); continue
        if not br.is_owner(ev): out.append(T('（停工、复工只有主人能定，没执行。）')); continue
        out.append(br.pause_task_cmd(ref_text, what == "停", ev=ev))
    return "\n".join(out)


def worker(key, q):
    while True:
        ev = q.get()
        if ev is br.WORKER_STOP or br.WORKER_CLOSING:
            q.task_done()
            return
        done = True
        try:
            if br.quota_skip(ev): continue
            if ev.get("message_id") in br.RECALLED and br.pend_id(key, ev): continue   # 排队时被撤回：不跑，finally 把它记成处理完
            br.pend_mark(key, ev)
            br.TL.act = None
            br.handle(ev)
        except br.QuotaOut: done = not br.quota_wait(key, ev)
        except Exception: br.log.exception("worker error")
        finally:
            br.ACTIVE.pop(ev.get("message_id"), None); br.TL.act = None   # handle 中途冒出异常也不留着：不然下一轮（压缩、投递）一开头就被误杀
            if done: br.pend_mark(key, ev, True)
            with br.lock: br.following.get(key, set()).discard(ev.get("message_id"))
            q.task_done()


def quota_skip(ev):
    """暂停时排在队里的自动轮次（任务回报、投递、压缩）：不跑，放回原处，恢复后自己再来。"""
    if not (ev.get("relay") or ev.get("compact") or ev.get("deliver")) or not tasks.quota_paused(): return False
    if ev.get("relay"): br.relaying.discard((ev["task"], ev["idx"]))
    elif ev.get("compact"):
        with br.lock: (br.sessions.get(ev["key"]) or {}).pop("compacting", None)
    else:
        batch = ev.get("batch") or [ev["deliver"]]
        if any(br.human_made(x) for x in batch) and not any(x[2] for x in tasks.quota_over()): return False
        for x in batch: tasks.dl.update(tasks._me(), x["id"], status="new")
        br.DL_INFLIGHT.difference_update(x["id"] for x in batch)
    return True


def human_made(r): return bool(r.get("im") or r.get("src_im"))   # 人说的话带起来的投递


def quota_wait(key, ev):
    """人发的消息撞上额度用完：留着等恢复。返回 True 是留下了。"""
    if not ev.get("message_id") or ev.get("relay") or ev.get("deliver"): return False
    ev = dict(ev, quota_told=True)
    with br.lock:
        i = br.pend_id(key, ev)
        if i in br.pending:
            br.pending[i].update(ev=ev, tries=0, started=False, quota=True); br.save(br.PEND_FILE, br.pending)
        br.quota_queue.append((key, ev))
    return True


def should_handle(ev):
    """这条消息收不收，渠道那部分问渠道对象（app/channels/）：私聊全收；群聊只收明确 @ 了机器人的（@所有人 不算）。其他机器人的消息不收。
    企微：平台只把私聊和群里 @ 机器人的消息推给机器人，收到的都处理。"""
    return br.channels.of(ev).addressed_to_bot(ev)


def dispatch(ev):
    """收一条中立消息。返回入口结果词：queued/answered/member/cancelled 是处理了，skipped:<原因> 是明确不收；调用方忽略返回值时行为和原来一样。"""
    ev = dict(ev, recv_at=time.time())
    if br.FAKE_ON and ev.get("sender_type") == "user":
        chs = getattr(br, "channels", None)
        ch = chs.known(ev.get("channel")) if chs is not None else None
        if not (ch is not None and ch.caps.local_proto) and ev.get("channel") != getattr(chs, "FAKE", "fake"):
            br.log.info("skip non-fake message in fake IM instance: %s", ev.get("message_id")); return "skipped:non-fake-in-fake-instance"
    if unbound := br.feishu_unbound_bot_mention(ev):
        br.log.info("group message %s mentioned unbound %s app %s; no member handles it", ev.get("message_id"), br.channels.FEISHU, unbound)
    if not br.should_handle(ev): return "skipped:not-addressed"
    want_app = br.feishu_mentioned_app(ev)
    if want_app and want_app != (ev.get("feishu_app") or br.feishu_gateway_default_app()):
        br.log.info("skip %s on %s: mention belongs to %s", ev.get("message_id"), ev.get("feishu_app") or "main", want_app); return "skipped:mention-other-app"   # 同一条会由被 @ 的那个应用再送一次；不让主应用抢先收又由成员应用回
    mid = ev.get("message_id")
    if not mid: return "skipped:missing-message-id"
    if mid in br.RECALLED: return "skipped:recalled"   # 撤回事件比消息先到
    with br.lock:
        if mid in br.seen: return "skipped:duplicate"
        br.seen.append(mid); del br.seen[:-500]; br.save(br.SEEN_FILE, br.seen)
    try:
        if time.time() - int(ev.get("create_time", "0")) / 1000 > br.STALE_SECONDS:
            br.log.info("skip stale %s", mid); return "skipped:stale"
    except ValueError: pass
    key = br.session_key(ev)
    br.log.info("recv %s from %s in %s", mid, ev.get("sender_id"), key)
    m = br.CANCEL_RE.match(br.plain(ev))
    if m and (br.cancel_cmd(ev, m.group(1) == br.CANCEL_CMD) or m.group(1) == br.CANCEL_CMD): return "cancelled"   # 在进队列之前处理：排在被它中止的那一轮后面就没用了；“算了”没命中在跑的就当普通消息（可能是在答提问）
    try: r = br.route(ev)
    except Exception:
        br.log.exception("route failed"); r = None
    if r and r[0] == "answer":
        br.answer(ev, r[1]); return "answered"
    if r and r[0] == "member":
        br.member_turn(ev, r[1]); return "member"
    br.enqueue(key, ev)
    return "queued"


def dispatch_event(ev):
    """渠道线程用的一层收口：入口异常记日志并变成明确 error 结果，回放测试能把它和普通的不收分开。"""
    try:
        out = br.dispatch(ev)
    except Exception as e:
        br.log.exception("dispatch failed")
        return {"status": "error", "reason": type(e).__name__}
    status, _, why = (out or "queued").partition(":")
    return {"status": "skipped" if status == "skipped" else status, "reason": why or status}


def cancel_cmd(ev, say=True):
    """/cancel、单发“算了”：中止发这条的人在这个会话里正在跑的那一轮。后台任务、/stop 的状态都不动。"""
    hit = [a for a in list(br.ACTIVE.values()) if a["chat"] == ev.get("chat_id") and a["sender"] == ev.get("sender_id")]
    for a in hit: br.cancel_turn(a)
    tasks.decide(T('聊天中止'), session=br.session_key(ev), why=T('/cancel：中止 {0} 轮', len(hit)))
    if hit or say:
        default = T('停了') if hit else T('没有在跑的')
        br.reply(ev, _voice_line("cancel_ack" if hit else "cancel_idle", default), br.in_topic(ev))
    return bool(hit)


def recall(mid, kind=""):
    """撤回：排队的丢掉（队列里的在 worker 取到时跳过，盘上的这里删），正在跑的中止。不是本人撤的（群主、管理员代撤）、重复撤回、已经跑完的什么都不做。"""
    if not mid or kind != "message_owner": return
    with br.lock:
        if mid in br.RECALLED: return
        br.RECALLED.append(mid); del br.RECALLED[:-500]
        a = br.ACTIVE.get(mid)
        for i in [i for i in br.pending if i.endswith("|" + mid)]:
            if not a: br.pending.pop(i)
        br.save(br.PEND_FILE, br.pending)
    br.log.info("recalled %s%s", mid, "（在跑，中止）" if a else "")
    if a: br.cancel_turn(a)


def stop_workers(timeout=5):
    """服务或测试夹具收尾：会话工作线程不再接新活，挨个叫醒并等它退出。返回超时还活着的线程名。"""
    br.WORKER_CLOSING = True
    with br.lock: items = list(br.workers.items())
    for _key, q in items: q.put(br.WORKER_STOP)
    deadline, left = time.time() + timeout, []
    for key, _q in items:
        th = br.worker_threads.get(key)
        if not th: continue
        th.join(max(0, deadline - time.time()))
        if th.is_alive(): left.append(th.name)
    return left


def enqueue(key, ev):
    """同一会话的消息（含任务回报）排一个队，同一个 Claude 会话不会被两处同时 --resume。"""
    with br.lock:
        q = br.workers.get(key)
        if q is None and not br.WORKER_CLOSING:
            q = queue.Queue()
            th = br.threading.Thread(target=br.worker, args=(key, q), daemon=True, name='yb-bg-worker-' + uuid.uuid4().hex[:8])
            th.start()
            br.worker_threads[key] = th
            br.workers[key] = q   # 线程起来了才登记：没起来就登记，这个会话再也没人处理
        if ev.get("message_id") and br.FOLLOW_RE.match(br.plain(ev)): br.following.setdefault(key, set()).add(ev["message_id"])
    br.pend_put(key, ev)
    if q is not None: q.put(ev)   # 收尾后不再起新工作线程：事件留在排队本上，服务下次起来接着跑；不然线程起来了谁也停不下来


def pend_id(key, ev): return f"{key}|{ev['message_id']}" if ev.get("message_id") and not any(ev.get(k) for k in ("compact", "deliver", "task", "event", "relay")) else ""


def pend_put(key, ev):
    i = br.pend_id(key, ev)
    if not i: return
    try: json.dumps(ev)
    except (TypeError, ValueError): return
    with br.lock:
        if i not in br.pending: br.pending[i] = {"key": key, "ev": ev, "at": time.time(), "tries": 0, "started": False}
        br.save(br.PEND_FILE, br.pending)


def pend_mark(key, ev, done=False):
    i = br.pend_id(key, ev)
    with br.lock:
        if i not in br.pending: return
        if done: br.pending.pop(i)
        else: br.pending[i]["started"] = True; br.pending[i]["tries"] += 1
        br.save(br.PEND_FILE, br.pending)


def _stream_orphan_key(message_id, reg):
    """同一触发消息的旧卡没关成、新卡又开出来时，旧登记挪到旁边接着补关；主键位留给新卡。"""
    suffix = reg.get("stream_id") or reg.get("card_id") or "old"
    return f"{message_id}|stream:{suffix}"


def stream_note(message_id, stream_id, app="", card_id=""):
    """一张流式卡片开出：按触发消息编号登记。重启后续跑凭它找到旧卡先关掉；重启丢掉的只是登记，不挡新卡。
    登记卡片实体 ID：网关也重启后进程内的流式 ID 已经没人认识，仍可拿 card_id 直接关卡片实体。"""
    if not message_id or not stream_id: return
    with br.lock:
        cur = br.streams_open.get(message_id)
        if cur and cur.get("stream_id") != stream_id:
            br.streams_open.setdefault(_stream_orphan_key(message_id, cur), cur)   # 旧卡没关成也不能丢登记；和新卡并存，补扫只认同一条流
        br.streams_open[message_id] = {"stream_id": stream_id, "app": app, "card_id": card_id, "boot": br.BOOT, "close_tries": 0}
        while len(br.streams_open) > 200: br.streams_open.pop(next(iter(br.streams_open)))
        br.save(br.STREAMS_FILE, br.streams_open)


def stream_unnote(message_id, stream_id=""):
    """卡片关掉了销登记。只销同一条流的：续跑的新卡已登记时，旧卡的迟到的关闭不顶掉它。"""
    if not message_id: return
    with br.lock:
        cur = br.streams_open.get(message_id)
        if cur and (not stream_id or cur.get("stream_id") == stream_id):
            br.streams_open.pop(message_id, None)
            br.save(br.STREAMS_FILE, br.streams_open)


STREAM_CLOSE_MAX_TRIES = 3   # 一张旧卡最多试关几次；到顶销登记，不让坏登记永久占着


def _same_stream_registration(cur, prior):
    """补关落地前后登记可能已被新卡换掉：只按同一条流的 stream/card 对照，拿不到的不参与对照。"""
    if not cur or not prior: return False
    for k in ("stream_id", "card_id"):
        if prior.get(k) and cur.get(k) != prior.get(k): return False
    return bool(prior.get("stream_id") or prior.get("card_id"))


def _stream_close_cmd(prior):
    """旧卡的关闭命令：有卡片实体 ID 走按实体关闭（网关重启后也认）；老版本登记没有它，退回按流式 ID。"""
    summary = tasks.tr("chat.stream_interrupted")
    if prior.get("card_id"):
        cmd = {"op": "stream_end_card", "card_id": prior.get("card_id"), "summary": summary}
    else:
        cmd = {"op": "stream_end", "stream_id": prior.get("stream_id"), "summary": summary}
    if prior.get("app"): cmd["app"] = prior.get("app")
    return cmd


def _stream_close_tries(reg):
    raw = reg.get("close_tries")
    return raw if isinstance(raw, int) and raw >= 0 else 0


def _close_stream_registration(key, prior):
    """试关一条登记着的流式卡。成功了销登记；失败留登记下次再试，到上限放弃并销登记。返回这次关没关上。"""
    tries = _stream_close_tries(prior)
    if tries >= STREAM_CLOSE_MAX_TRIES:
        with br.lock:
            if _same_stream_registration(br.streams_open.get(key), prior):
                br.streams_open.pop(key, None); br.save(br.STREAMS_FILE, br.streams_open)
        br.log.warning("close prior stream %s gave up after %s tries", prior.get("stream_id") or prior.get("card_id"), tries)
        return False
    cmd = _stream_close_cmd(prior)
    try:
        ok, data, err = br.feishu_gateway_call(cmd, timeout=5)
    except Exception as e:
        ok, err = False, str(e)
    if not ok: br.log.warning("close prior stream %s failed: %s", prior.get("stream_id") or prior.get("card_id"), (err or "")[:120])
    with br.lock:
        cur = br.streams_open.get(key)
        if not _same_stream_registration(cur, prior): return bool(ok)   # 新卡已经占了位：这张旧卡的登记另有孤儿键，别动新卡
        if ok:
            br.streams_open.pop(key, None)
        else:
            cur["close_tries"] = tries + 1
            if cur["close_tries"] >= STREAM_CLOSE_MAX_TRIES:
                br.streams_open.pop(key, None)
                br.log.warning("close prior stream %s gave up after %s tries", prior.get("stream_id") or prior.get("card_id"), cur["close_tries"])
        br.save(br.STREAMS_FILE, br.streams_open)
    return bool(ok)


def close_prior_stream(ev):
    """续跑的一轮开工前：上一次（重启前）那条流式卡片还登记着就先关掉，写“已中断，见下条”，再开新卡。
    网关也重启过的话按卡片实体 ID 直接关；这次关不上登记留着，网关接上后再补，不挡这一轮。"""
    mid = ev.get("message_id")
    if not mid or (ev.get("channel") or br.channels.FEISHU) != br.channels.FEISHU: return
    with br.lock:
        cur = br.streams_open.get(mid)
        prior = dict(cur) if cur else None
    if prior: _close_stream_registration(mid, prior)


def _stream_close_due(key, reg):
    """网关接上后哪些登记要补关：上个进程留下的、被新卡挤成孤儿的，或这个进程已经关失败过一次的。当前进程正常开着的不动。"""
    return bool("|stream:" in key or reg.get("boot") != br.BOOT or _stream_close_tries(reg) > 0)


def retry_stream_closes():
    """补关还登记着、该关没关掉的流式卡。网关长连接接上后叫一次；逐条走关闭的重试上限。"""
    with br.lock: rows = [(k, dict(v)) for k, v in br.streams_open.items() if isinstance(v, dict) and _stream_close_due(k, v)]
    for key, prior in rows:
        try: _close_stream_registration(key, prior)
        except Exception: br.log.exception("retry stream close failed")


def kick_stream_close_retry():
    """网关线程里不能同步等网关结果（结果也要它读）：补关扫描另起一个线程，同一时间只跑一个。"""
    with br.lock:
        if br.stream_close_scanning: return
        br.stream_close_scanning = True
    def scan():
        try: br.retry_stream_closes()
        finally:
            with br.lock: br.stream_close_scanning = False
    tasks.agents.bg_start("yb-bg-stream-close-scan", scan)


def pend_resume():
    """启动时：上次没处理完的重新排队。开了头的带上说明接着原会话做；重来过一次还没成的不再试，告诉发的人。"""
    for i, p in list(br.pending.items()):
        ev = p["ev"]
        if (time.time() - p["at"] > 6 * 3600 and not p.get("quota")) or p["tries"] >= 2:
            try: br.close_prior_stream(ev)   # 放弃续跑的一轮也一样：旧卡不能留着一直转
            except Exception: br.log.exception("close abandoned prior stream failed")
            with br.lock: br.pending.pop(i, None); br.save(br.PEND_FILE, br.pending)
            if p["tries"] >= 2:
                try: br.reply(ev, T('这条我处理到一半服务断了两次，没再接着试，请重新发一下。'), br.in_topic(ev))
                except Exception: br.log.exception("resume notice failed")
            continue
        ev = dict(ev, recv_at=time.time())   # 重启后重新排队都按重新开工计时：沿用重启前的收到时间会把停机时长记进“收到→首字”
        if p["started"]: ev["resumed"] = True
        br.enqueue(p["key"], ev)
