"""通道：飞书（lark-cli 收发、事件、飞书任务和看板）和企业微信（wecom_gateway.mjs 子进程）的收发。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
"""
import json, os, re, subprocess, time

br: object   # bridge.py 加载本模块前放进来
retro, tasks, team = br.retro, br.tasks, br.team   # bridge 里一次绑好、不再换的模块

__all__ = ["lark", "sender_name", "react", "delivered_mark", "unreact", "no_at_all", "reply", "_lark_post", "wecom_send", "wecom_trim", "wecom_reply", "wecom_event", "wecom_clean_inbox", "wecom_loop", "feishu_loop", "ftask_notify", "ftask_post", "ftask_submit", "ftask_result", "ftask_unplanned", "ftask_text", "cst", "ftask_span", "ftask_meta", "ftask_plan", "board_rows", "board_tick", "ftask_tick", "ftask_loop", "feishu_task_loop"]


def lark(args, stdin=None, timeout=60):
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if fake is not None: return fake._process_lark(args, stdin=stdin, timeout=timeout)
    if br.FAKE_ON:
        return subprocess.CompletedProcess(args, 1, "", getattr(br, "CHANNELS_PROBLEM", ""))   # 半开的假实例失败关闭：真 lark-cli 一次不起
    r = subprocess.run(["lark-cli", *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        br.log.warning("lark-cli %s failed: %s", args[:3], (r.stdout + r.stderr)[-500:])
    return r


def sender_name(open_id):
    if open_id in br.names: return br.names[open_id]
    name = open_id
    try:   # 机器人身份通常没有通讯录权限，用主人的用户身份只读查名字
        r = br.lark(["contact", "+get-user", "--user-id", open_id, "--as", "user", "--jq", ".data.user.name // .data.name"])
        v = r.stdout.strip().strip('"')
        if r.returncode == 0 and v and v != "null": name = v
    except Exception as e:
        br.log.warning("name lookup failed: %s", e)
    br.names[open_id] = name
    return name


def react(message_id, emoji=None):
    r = br.lark(["im", "reactions", "create", "--as", "bot", "--message-id", message_id,
              "--data", json.dumps({"reaction_type": {"emoji_type": emoji or br.EMOJI}})])
    try: return json.loads(r.stdout)["data"]["reaction_id"]
    except Exception: return None


def delivered_mark(ev):
    """“送到了”的回执：给人发的那条消息加一个表情回应（5.0 规格 13.1），不回文字。飞书以外的渠道、没有消息 ID、回应没加上，都返回 False，调用方改回文字。"""
    if ev.get("channel") == "wecom" or not ev.get("message_id") or not br.FEISHU_ON: return False
    return bool(br.react(ev["message_id"], br.DELIVERED_EMOJI))


def unreact(message_id, reaction_id):
    if reaction_id:
        br.lark(["api", "DELETE", f"/open-apis/im/v1/messages/{message_id}/reactions/{reaction_id}", "--as", "bot"])


def no_at_all(text):
    """不许 @所有人：把 <at user_id="all"> 之类换成普通文字。"""
    return re.sub(r'<at\s+(user_)?ids?\s*=\s*"?all"?\s*>.*?</at>', "@所有人", text)


def reply(ev, text, in_thread, key=None):
    """回复 ev 那条消息。key：同一条消息要回多次时（长任务的进度）用不同的 key，否则飞书按幂等键去重。"""
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if fake is not None: return fake._process_reply(ev, text, in_thread, key=key)
    if br.FAKE_ON: return False   # 半开的假实例失败关闭：不回真渠道
    if ev.get("channel") == "wecom": return br.wecom_reply(ev, text)
    text = text.strip() or "（空回复，再问一次？）"
    text = br.no_at_all(text)
    if len(text) > br.MAX_REPLY_CHARS:
        text = text[:br.MAX_REPLY_CHARS] + "\n\n……太长了，后面截掉了。"
    if ev.get("reply_chat"):   # 5.0：卡片按钮合成的事件没有真消息 ID（card-xxx），回不了“回复”，按聊天 ID 发
        return br._lark_post(["im", "+messages-send", "--as", "bot", "--chat-id", ev["reply_chat"], "--markdown", "-",
                              "--idempotency-key", ("fcb-" + (key or "") + ev["message_id"])[:50]], text)
    args = ["im", "+messages-reply", "--as", "bot", "--message-id", ev["message_id"], "--markdown", "-",
            "--idempotency-key", ("fcb-" + (key or "") + ev["message_id"])[:50]]
    if in_thread: args.append("--reply-in-thread")
    return br._lark_post(args, text)


def _lark_post(args, text):
    """发一条飞书消息，返回消息 ID；发出去了但拿不到 ID 返回 None，没发出去返回 False。"""
    r = br.lark(args, stdin=text)
    if getattr(r, "returncode", 0) != 0:   # markdown 失败时退回纯文本
        args = ["--text" if a == "--markdown" else a for a in args]
        r = br.lark(args, stdin=text)
    where = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("--message-id", "--chat-id", "--user-id")), "?")
    if getattr(r, "returncode", 0) != 0:   # 发没发出去要在日志里一眼看到（2026-11-28：两次“没回”只能翻会话记录才分清）
        br.log.warning("send to %s failed (%d chars): %s", where, len(text), ((r.stdout or "") + (r.stderr or ""))[-300:]); return False
    try: mid = json.loads(r.stdout)["data"]["message_id"]
    except Exception: mid = None
    br.log.info("sent to %s -> %s (%d chars)", where, mid or "?", len(text))
    return mid


def wecom_send(cmd):
    """给网关发一条指令（thinking / reply / send）。网关没在跑时记日志返回 False，不抛异常。"""
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if fake is not None: return fake._process_wecom(cmd)
    if br.FAKE_ON: return False   # 半开的假实例失败关闭：不碰真网关
    with br.wecom_lock:
        p = br.wecom_proc
        if not p or p.poll() is not None:
            br.log.warning("wecom gateway not running, drop %s", cmd.get("op")); return False
        try:
            p.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n"); p.stdin.flush()
        except Exception as e:
            br.log.warning("wecom send failed: %s", e); return False
    return True   # 交给网关了；真正发没发出去看日志 wecom sent 行


def wecom_trim(text):
    b = text.encode("utf-8")
    if len(b) <= br.WECOM_MAX_BYTES: return text
    return b[:br.WECOM_MAX_BYTES - 200].decode("utf-8", "ignore") + "\n\n……太长了，后面截掉了。"


def wecom_reply(ev, text):
    text = (text or "").strip() or "（空回复，再问一次？）"
    text = re.sub(r"<@all>|@all\b", "@所有人", text)   # 不许 @所有人
    br.wecom_send({"op": "reply", "msgid": ev["message_id"], "content": br.wecom_trim(text)})
    return None


def wecom_event(raw):
    """网关事件 -> 统一事件格式（字段名和飞书事件对齐，handle 不用区分渠道）。"""
    group = raw.get("chattype") == "group"
    uid = raw.get("userid", "")
    t = int(raw.get("create_time") or 0)
    t = t * 1000 if 0 < t < 10**12 else (t or int(time.time() * 1000))   # 秒或毫秒都转成毫秒
    text = (raw.get("text") or "").strip()
    if group:   # 群消息开头带 “@机器人名”，去掉
        text = re.sub(r"^\s*@" + re.escape(br.NAME) + r"\s*", "", text)
    files = raw.get("files") or []
    if files and not group and br.WECOM["owner_userid"] and uid == br.WECOM["owner_userid"]:
        # 主人私聊发来的附件挪到 inbox/private/，钩子会挡住别的会话去读
        os.makedirs(os.path.join(br.MEDIA_DIR, "private"), exist_ok=True)
        moved = []
        for f in files:
            dst = os.path.join(br.MEDIA_DIR, "private", os.path.basename(f))
            try: os.replace(f, dst); moved.append(dst)
            except OSError: moved.append(f)
        files = moved
    q = raw.get("quote") or {}
    quoted = {"content": q.get("text") or f"[{q.get('msgtype')}]", "sender": {}, "create_time": ""} if q else None
    return {"channel": "wecom", "message_id": raw.get("msgid"), "chat_type": "group" if group else "p2p",
            "chat_id": raw.get("chatid") if group else uid, "sender_id": uid,
            "sender_name": br.OWNER_NAME if br.WECOM["owner_userid"] and uid == br.WECOM["owner_userid"] else uid,
            "sender_type": "user", "content": text, "message_type": raw.get("msgtype"), "create_time": str(t),
            "files": files, "quoted": quoted}


def wecom_clean_inbox():
    for d in (br.MEDIA_DIR, os.path.join(br.MEDIA_DIR, "private")):
        try:
            for f in os.listdir(d):
                p = os.path.join(d, f)
                if os.path.isfile(p) and time.time() - os.path.getmtime(p) > 3 * 86400: os.remove(p)
        except FileNotFoundError: pass


def wecom_loop(stopping):
    """长连接网关常驻；退出就隔一会儿重启。被别处的新连接挤下线（退出码 3）时等久一点，免得两边互相挤。"""
    gw = os.path.join(br.ROOT, "wecom_gateway.mjs")
    while not stopping.is_set():
        br.wecom_clean_inbox()
        env = dict(os.environ, FCB_WECOM_CREDENTIALS=br.X(br.WECOM["credentials"]), FCB_WECOM_MEDIA_DIR=br.MEDIA_DIR)
        p = subprocess.Popen(["node", gw], cwd=br.ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        with br.wecom_lock: br.wecom_proc = p
        br.threading.Thread(target=lambda: [br.log.info("%s", l.rstrip()) for l in p.stderr], daemon=True).start()
        for line in p.stdout:
            try: raw = json.loads(line)
            except Exception: continue
            if raw.get("type") == "ready": br.log.info("wecom ready")
            elif raw.get("type") == "sent":
                try: br.wecom_sent(raw)
                except Exception: br.log.exception("bad wecom sent: %s", line[:300])
            elif raw.get("type") == "message":
                try: br.dispatch(br.wecom_event(raw))
                except Exception: br.log.exception("bad wecom event: %s", line[:300])
        rc = p.wait()
        br.log.warning("wecom gateway exited rc=%s", rc)
        stopping.wait(300 if rc == 3 else 10)


def feishu_loop(stopping):
    while not stopping.is_set():
        # stdin 用管道保持打开：lark-cli 在不限时运行时把 stdin EOF 当退出信号
        p = subprocess.Popen(["lark-cli", "event", "consume", "im.message.receive_v1", "--as", "bot"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        br.feishu_proc = p
        br.threading.Thread(target=lambda: [br.log.info("[lark] %s", l.rstrip()) for l in p.stderr], daemon=True).start()
        for line in p.stdout:
            line = line.strip()
            if not line: continue
            try: br.dispatch(dict(json.loads(line), channel="feishu"))
            except Exception: br.log.exception("bad event: %s", line[:300])
        rc = p.wait()
        br.log.warning("lark-cli exited rc=%s", rc)
        stopping.wait(10)


def ftask_notify(text):
    r = br.lark(["im", "+messages-send", "--as", "bot", "--user-id", br.OWNER_OPEN_ID, "--text", br.no_at_all(text)])
    try: d = json.loads(r.stdout)["data"]; return d.get("message_id"), d.get("chat_id")
    except Exception: return None, None


def ftask_post(chat, body, key):
    """发一行任务链接，返回消息 ID，没成返回空。"""
    body = json.dumps(body, ensure_ascii=False)
    r = br.lark(["im", "+messages-send", "--as", "bot", "--chat-id", chat, "--msg-type", "post", "--content", body, "--idempotency-key", ("ftc-" + key)[:50]])
    try: mid = json.loads(r.stdout)["data"]["message_id"]
    except Exception: return ""
    with br.lock: s = br.sessions.get("p2p:" + chat)
    if s is not None: br.mark_seen(s, [mid])   # 主控有看板，不用从前文里再读
    return mid


def ftask_submit(guid, mid, chat, text):
    ev = {"channel": "feishu", "message_id": mid, "chat_id": chat, "chat_type": "p2p", "sender_id": br.OWNER_OPEN_ID, "sender_type": "user", "sender_name": br.OWNER_NAME,
          "content": text, "create_time": str(int(time.time() * 1000)), "ftask": guid, "no_route": True}
    br.enqueue(br.session_key(ev), ev)


def ftask_result(t):
    e = [x["text"] for x in tasks.events(t["id"]) if x["kind"] in ("done", "failed", "lost")]
    return br.short(tasks.gate.SECRET_RE.sub(r"\1***", e[-1]), 600) if e else ""


def ftask_unplanned(t, pool=None):
    """方案里还有没派出去的活。pool 是这一轮已经读好的全部任务（#119：原来每条活重读一遍全部任务）。"""
    p = team.plan_of(t.get("project"), t["plan"]) if t.get("plan") else None
    if not p or p.get("dropped"): return False
    have = {x["title"] for x in (tasks.all_tasks() if pool is None else pool) if x.get("plan") == t["plan"]}
    return any(i not in have for i in p["items"])


def ftask_text(t):
    """同步出去的飞书任务的标题和说明：方案用方案的任务单，单个任务用任务书开头。"""
    if t.get("plan"): return f"{t.get('project')} · {t['plan']}", (team.plan_of(t.get("project"), t["plan"]) or {}).get("text", "")
    return f"{tasks.ref(t)} {t['title']}", br.short(t.get("brief") or "", 800)


def cst(ts): return tasks.tz.strftime("%m-%d %H:%M", br.CFG, ts) if ts else ""


def ftask_span(t):
    """任务真正的开始、结束时间：看事件；还没结束的结束时间是 0。"""
    evs = tasks.events(t["id"])
    if not t.get("turn") and t["status"] in tasks.ACTIVE + ("pending",) and not any(e["kind"] == "start" for e in evs): return 0, 0   # 还没开工
    start = next((e["ts"] for e in evs if e["kind"] == "start" and e.get("ts")), 0) or t.get("started") or t.get("launched") or t.get("created") or 0
    if t["status"] in tasks.ACTIVE + ("pending",): return start, 0
    end = next((e["ts"] for e in reversed(evs) if e["kind"] in ("done", "failed", "lost") and e.get("ts")), 0) or t.get("finished") or t.get("updated") or 0
    return start, max(start, end)


def ftask_meta(ts, sub=False):
    """飞书任务里能给的字段：说明、开始结束时间、自定义字段。sub：子任务，说明用它自己的任务书，不重复整个方案。"""
    spans = [br.ftask_span(t) for t in ts]
    start, live = min((s for s, _ in spans if s), default=0), any(not e for _, e in spans)
    end = 0 if live else max(e for _, e in spans)
    cost, models = sum(t.get("cost") or 0 for t in ts), list(dict.fromkeys(tasks.model_label(t) for t in ts))
    mrs = list(dict.fromkeys(u for t in ts for e in tasks.events(t["id"]) if e["kind"] == "done" for u in br.MR_URL.findall(e["text"])))
    t0, mins_ = ts[0], int(((end or time.time()) - start) / 60) if start else 0
    plan = team.plan_of(t0.get("project"), t0["plan"]) if t0.get("plan") else None
    who = list(dict.fromkeys(tasks.members.name_of(tasks._me(), t["member"]) for t in ts if t.get("member")))   # 任务记的是成员的键，这里要名字
    lines = [f"项目：{t0.get('project')}" + (f"　方案：{t0['plan']}" if t0.get("plan") else "") + (f"　成员：{'、'.join(who)}" if who else ""), f"派活人：{t0['requester'].get('name')}",
             f"时间（{tasks.tz.label(br.CFG, tasks.LANG)}）：" + (f"{br.cst(start)} 开始" if start else "还没开工") + (f"，{br.cst(end)} 结束，共 {mins_} 分钟" if end else "，还在进行" if start else ""),
             f"模型：{'、'.join(models)}", f"花费：{cost:.2f} 美元当量", f"仓库：{os.path.basename(t0.get('repo') or '')}　目标分支：{t0.get('target') or (t0.get('base') or '').split('/', 1)[-1] or '默认'}"]
    if mrs: lines.append("合并请求：" + " ".join(mrs[:5]))
    lines += ["", "任务："] + [f"{tasks.ref(t)} {tasks.LABEL.get(t['status'], t['status'])}　{t['title']}　{br.cst(s)}" + (f"–{br.cst(e)}" if e else "") + (f"　{t['branch']}" if t.get("branch") else "") for t, (s, e) in zip(ts, spans)]
    body = (not sub and (plan or {}).get("text")) or t0.get("brief") or ""
    desc = "\n".join(lines) + ("\n\n" + br.short(body, 1200) if body else "")
    return {"start": start, "end": end, "desc": tasks.gate.SECRET_RE.sub(r"\1***", desc),
            "custom": {"项目": t0.get("project") or "", "模型": "、".join(models), "花费（美元当量）": float(cost), "用时（分钟）": float(mins_), "任务数": f"{sum(t['status'] == 'done' for t in ts)}/{len(ts)}", "合并请求": " ".join(mrs[:5]),
                       "成员": "、".join(dict.fromkeys(tasks.members.name_of(tasks._me(), t["member"]) for t in ts if t.get("member")))}}


def ftask_plan(ts):
    """这一批的全部任务：[(标题, 状态, 短名#N, 任务)]。按方案的任务单来，没派的也列；同标题取最新一个。"""
    t0 = ts[0]
    if not t0.get("plan"): return []
    items = list((team.plan_of(t0.get("project"), t0["plan"]) or {}).get("items") or [])
    by = {t["title"]: t for t in sorted((x for x in tasks.all_tasks() if x.get("plan") == t0["plan"] and x.get("project") == t0.get("project")), key=lambda x: x["id"])}
    cut = team.dropped(t0.get("project"), t0["plan"])
    if cut: items = [i for i in items if i in by]
    def state(t):
        if not t: return "未派"
        s = t["status"]
        if cut and s in ("failed", "lost"): return "不做了"
        if t.get("held") and s in tasks.ACTIVE: return "停工"
        if s == "done": return "完成" if tasks.accepted(t) else "待验收"
        return {"running": "进行中", "waiting": "等答复", "approved": "排队", "pending": "排队", "failed": "没做成", "lost": "没做成"}.get(s, "已取消")
    return [(i, state(by.get(i)), tasks.ref(by[i]) if i in by else "", by.get(i)) for i in items + [k for k in by if k not in items]]


def board_rows():
    """仪表盘每个任务一行；已结束又没变的用缓存，不反复读事件。"""
    out, br.BOARD.labels = {}, br.load(br.RETRO_LABELS, {})
    for t in tasks.all_tasks():
        key = (len([k for k in br.BOARD.labels if k.startswith(f"{t['id']}:")]), t["status"], t.get("updated"), t.get("cost"), t.get("held"))
        live = t["status"] not in ("done", "failed", "lost", "cancelled", "rejected", "expired")
        hit = br.BOARD.cache.get(t["id"])
        if hit and hit[0] == key and not live: out[t["id"]] = hit[1]; continue
        s, e = br.ftask_span(t)
        st = "停工" if t.get("held") and live else {"done": "完成", "running": "进行中", "waiting": "等你答复", "cancelled": "已取消", "rejected": "已取消", "expired": "已取消", "failed": "没做成", "lost": "没做成"}.get(t["status"], "排队")
        stamp = lambda x: tasks.tz.strftime("%Y-%m-%d %H:%M", br.CFG, x) if x else None
        mrs = list(dict.fromkeys(u for x in tasks.events(t["id"]) if x["kind"] == "done" for u in br.MR_URL.findall(x["text"])))
        row = {"任务ID": t["id"], "任务": tasks.gate.SECRET_RE.sub(r"\1***", f"{tasks.ref(t)} {t['title']}")[:200], "项目": t.get("project") or "（无）", "状态": [st],
               "模型": t.get("model") or "默认", "角色": t.get("role") or "（无）", "方案": t.get("plan") or "", "开始": stamp(s), "结束": stamp(e),
               "完成日": tasks.tz.strftime("%m-%d", br.CFG, e) if e and st == "完成" else "",
               "花费（美元当量）": round(t.get("cost") or 0, 2), "用时（分钟）": int((e - s) / 60) if e and s else None, "合并请求": " ".join(mrs[:5])}
        if ((br.CFG.get("feishu_tasks") or {}).get("board") or {}).get("retro"):
            f = retro.facts(t, tasks.events(t["id"]), tasks.inbox_items(t["id"]), os.path.join(tasks.tdir(t["id"]), "stream.log"), br.BOARD.labels)
            row.update({"思考": t.get("effort") or "默认", "轮数": f["rounds"], "返工轮数": f["redo"], "验证没过": f["verify_fails"], "提问次数": f["questions"], "执行分钟": f["run_min"],
                        "返工原因": "、".join(f["causes"]), "一次过": ("是" if f["clean"] else "否") if st in ("完成", "没做成") else ""})
        br.BOARD.cache[t["id"]] = (key, row); out[t["id"]] = row
    return out


def board_tick():
    c = (br.CFG.get("feishu_tasks") or {}).get("board") or {}
    if not (c.get("base") and c.get("table")): return
    if br.BOARD is None: br.BOARD = br._mod("feishu_tasks").Board(br.lark, c["base"], c["table"], br.log); br.BOARD.cache = {}
    br.BOARD.tick(br.board_rows)


def ftask_tick():
    br.board_tick()
    if not br.FT: return
    pool = tasks.all_tasks()
    br.FT.tick(pool, lambda t: tasks.gate_text(t) or tasks.LABEL.get(t["status"], t["status"]), tasks.ref, br.ftask_result, lambda t: br.ftask_unplanned(t, pool),
                   br.owner_dm_task, br.ftask_text, lambda t: [e["text"] for e in tasks.events(t["id"]) if e["kind"] == "progress"], br.ftask_meta, br.ftask_plan, team.left_over)


def ftask_loop(stopping):
    """单独一个线程写飞书：网络慢不拖住任务调度。"""
    while not stopping.wait(5):
        try: br.ftask_tick()
        except Exception: br.log.exception("feishu task sync failed")


def feishu_task_loop(stopping):
    """注册成任务智能体，收任务事件。权限没开通就每 10 分钟再试，开通了不用重启。"""
    ft, last = br._mod("feishu_tasks").FeishuTasks(br.lark, br.OWNER_OPEN_ID, os.path.join(br.STATE, "feishu_tasks.json"), br.save, br.log, br.ftask_notify, br.ftask_submit, br.ftask_post), ""
    br.threading.Thread(target=br.ftask_loop, args=(stopping,), daemon=True).start()
    while not stopping.is_set():
        try: ft.register()
        except Exception as e:
            why = re.sub(r"\d{6,}\w*", "", str(e))
            if why != last: br.log.warning("feishu tasks not ready: %s", str(e)[:300]); last = why
            stopping.wait(600); continue
        br.FT = ft
        p = br.ftask_proc = subprocess.Popen(["lark-cli", "event", "consume", "task.task.update_user_access_v2", "--as", "bot"],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        br.threading.Thread(target=lambda p=p: [br.log.info("[lark-task] %s", l.rstrip()) for l in p.stderr], daemon=True).start()
        for line in p.stdout:
            if not line.strip(): continue
            try: ft.on_event(json.loads(line))
            except Exception: br.log.exception("bad task event: %s", line[:300])
        br.log.warning("feishu task events exited rc=%s", p.wait())
        stopping.wait(120)
