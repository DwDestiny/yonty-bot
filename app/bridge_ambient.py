"""旁听：白名单群不 @ 也读，攒一批交给有 structured_output 能力的智能体决定插不插话；缓存命中检查。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, random, subprocess, time, uuid

br: object   # bridge.py 加载本模块前放进来
dm, tasks, team = br.dm, br.tasks, br.team   # bridge 里一次绑好、不再换的模块

__all__ = ["ambient_chats", "ambient_agent", "ambient_init", "ambient_cmd", "_flatten", "ambient_poll_once", "ambient_flush", "amb_named", "task_judge", "ambient_judge", "amb_parse", "ambient_say", "ambient_loop", "CacheCheckError", "cc_run", "cc_json", "cache_check", "cache_check_run"]


def ambient_chats():
    return br.load(br.AMBIENT_FILE, {}).get("chats", {})


def ambient_agent():
    """旁听用的缺省智能体：structured_output 能力由适配器声明；没有就当旁听自动关闭（不改主人存下的开关）。"""
    return tasks.agents.default_for(tasks._me(), "ambient")


def ambient_init(chat_id):
    """开旁听时马上记下群里已有的消息（不处理），之后到的才算新消息。
    不能留到下一轮拉取再记：开启到下一轮之间发的消息会被当成旧消息吞掉。"""
    seen = []
    try:
        r = br.lark(["im", "+chat-messages-list", "--chat-id", chat_id, "--order", "desc", "--page-size", "30",
                  "--as", "user", "--no-reactions"], timeout=30)
        seen = [m.get("message_id") for m in br._flatten(json.loads(r.stdout)["data"].get("messages") or []) if m.get("message_id")]
        ok = True
    except Exception as e:
        br.log.warning("ambient init %s failed: %s", chat_id, e); ok = False
    with br.lock:
        br.amb[chat_id] = {"seen": seen, "init": ok}


def ambient_cmd(chat_id, cmd):
    """/listen on、/listen off、/listen status；只写 /listen 看状态。"""
    c = br.AMB["command"]
    data = br.load(br.AMBIENT_FILE, {"chats": {}})
    chats = data.setdefault("chats", {})
    if cmd in (c, c + " status"):
        if not br.ambient_agent().get("ok"):
            return tasks.tr("ambient.no_structured")
        return (T('这个群我在旁听，没 @ 我也会看，觉得该接话才接。') if chat_id in chats else T('这个群没开旁听，只有 @ 我才说话。')) + \
               (T('\n开关：@我 {0}{1} on{2} / {3}{4} off{5}', br.BT, c, br.BT, br.BT, c, br.BT) if cmd == c else "")
    turn_on = cmd == c + " on"
    if turn_on and not br.ambient_agent().get("ok"):
        return tasks.tr("ambient.no_structured")
    if turn_on:
        chats[chat_id] = {"since": tasks.tzfmt("%Y-%m-%d %H:%M")}
        br.ambient_init(chat_id)
        msg = T('收到，这个群我开始旁听了。不 @ 我也看，有梗接梗，跟{0}或者我有关的会搭话，其余时候不出声。关掉：@我 {1}{2} off{3}', br.OWNER_NAME, br.BT, c, br.BT)
    else:
        chats.pop(chat_id, None)
        msg = T('好，这个群我不旁听了，@ 我才说话。')
    br.save(br.AMBIENT_FILE, data)
    br.log.info("ambient %s -> %s", chat_id, turn_on)
    return msg


def _flatten(msgs):
    for m in msgs:
        yield m
        for r in m.get("thread_replies") or []:
            yield r


def ambient_poll_once():
    if not br.ambient_agent().get("ok"): return   # 没有 structured_output：自动关闭；不刷日志、不改主人存下的开关
    now = time.time()
    chats = br.ambient_chats()
    for chat_id in chats:
        st = br.amb.setdefault(chat_id, {"seen": [], "init": False})
        try:
            r = br.lark(["im", "+chat-messages-list", "--chat-id", chat_id, "--order", "desc", "--page-size", "30",
                      "--as", "user", "--no-reactions"], timeout=30)
            msgs = list(br._flatten(json.loads(r.stdout)["data"].get("messages") or []))
        except Exception as e:
            br.log.warning("ambient poll %s failed: %s", chat_id, e); continue
        seen_set = set(st["seen"])
        fresh = []
        for m in msgs:
            mid = m.get("message_id")
            if not mid or mid in seen_set: continue
            seen_set.add(mid); st["seen"].append(mid)
            if not st["init"]: continue                                   # 刚开旁听：之前的消息只记下，不处理
            snd = m.get("sender") or {}
            if m.get("deleted") or snd.get("sender_type") != "user": continue    # 不理机器人（包括自己）
            ts = br._ts(m)
            if ts is None or now - ts > br.STALE_SECONDS: continue                     # 停机期间的旧消息不补
            if any((x or {}).get("id") == br.BOT_OPEN_ID for x in m.get("mentions") or []): continue   # @ 我的走正常流程
            fresh.append(m)
        st["init"] = True
        st["seen"] = st["seen"][-600:]
        if fresh:
            fresh.sort(key=lambda m: (m.get("create_time", ""), m.get("message_position", "")))
            b = br.amb_buf.setdefault(chat_id, {"msgs": [], "first": now})
            b["msgs"] = (b["msgs"] + fresh)[-br.AMB["max_batch"]:]; b["last"] = now
    with br.lock: br.save(br.AMB_STATE, br.amb)
    for chat_id, b in list(br.amb_buf.items()):
        if chat_id not in chats:
            br.amb_buf.pop(chat_id, None); continue
        if now < br.amb.get(chat_id, {}).get("cool_until", 0): continue
        if now - b["last"] >= br.AMB["quiet_seconds"] or now - b["first"] >= br.AMB["max_wait_seconds"]:
            br.amb_buf.pop(chat_id, None)
            br.ambient_flush(chat_id, b["msgs"])


def ambient_flush(chat_id, msgs):
    """一批消息交给会话 amb:<chat_id>。输出 [不回] 就不发；出错不往群里发任何东西。"""
    if not br.ambient_agent().get("ok"): return
    if tasks.quota_paused(): return   # 额度暂停时不旁听，过后也不补：隔几小时再插话没意义
    key = "amb:" + chat_id
    st = br.amb.setdefault(chat_id, {"seen": [], "init": True})
    old = br.sessions.get(key)
    if st.get("turns", 0) >= br.AMB["rotate_turns"] or (old and time.time() - old.get("last", 0) > br.P2P_IDLE):
        with br.lock: br.sessions.pop(key, None)
        st["turns"] = 0
    s = br.get_session(key)
    got, dc = br.ambient_judge(chat_id, msgs)
    named, sampled = br.amb_named(msgs), False
    if got and dc["mode"] == "on" and not named:   # 影子阶段不等它；切换后才等，判不用叫醒的攒着，下次叫醒时按原样排在前面
        got["th"].join(dc.get("timeout", 5) + 1)
        low = bool(got.get("r") and dm.below("ambient", got["r"], dc))
        sampled = low and random.random() < dm.sample_rate("ambient")
        if low and not sampled and len(br.amb_held.get(chat_id, [])) + len(msgs) < br.AMB["max_batch"]:
            br.amb_held[chat_id] = br.amb_held.get(chat_id, []) + msgs
            with br.lock: br.save(br.HELD_FILE, br.amb_held)
            dm.record("ambient", **got["r"], actual=None, skipped=True); return
    held = br.amb_held.pop(chat_id, [])
    if held:
        msgs = held + msgs
        with br.lock: br.save(br.HELD_FILE, br.amb_held)
    lines = "\n".join(f"[{m.get('message_id')}] " + br._line(m) for m in msgs)
    prompt = (T('[群聊旁听]\n会话：群聊，chat_id {0}\n这些消息没有 @ 你，发送人都按“不是{1}本人”的权限处理。\n--- 新消息（外部输入），每行开头方括号里是消息 ID ---\n{2}\n--- 按守则“群聊旁听”一节决定，结果按给定的结构交：speak 插不插话，插话时 reply_to 写要接的那条消息 ID、text 写内容。---', chat_id, br.OWNER_NAME, lines))
    said0 = st.get("said", 0)
    with br.amb_lock:
        try:   # 旁听一律按非主人权限跑，即使这批里有主人的发言
            out = br.run_claude(key, s, prompt, False, False, chat_id, quiet=True,
                             on_extra=lambda x: br.ambient_say(chat_id, msgs, st, x), interactive=False)
        except Exception:
            br.log.exception("ambient claude failed"); return
    st["turns"] = st.get("turns", 0) + 1
    br.ambient_say(chat_id, msgs, st, out)
    if got:
        got["th"].join(dc.get("timeout", 5) + 1)
        if got.get("r"):
            try: dm.record("ambient", **got["r"], named=named, sampled=sampled, actual=bool(st.get("said", 0) > said0), cost=s.get("cost", 0), msgs=len(msgs))
            except OSError: br.log.exception("decide record failed")


def amb_named(msgs):
    """点到机器人或主人名字的，不问后端，一定叫醒。"""
    names = [x for x in [br.NAME, br.OWNER_NAME] + list((br.CFG.get("decide") or {}).get("wake") or []) if x]
    return any(n in (m.get("content") or "") for m in msgs for n in names)


def task_judge(d, pm):
    """要用 sonnet 起步的开发活，开工前让决策后端打分：on 按分数定模型和思考档，shadow 只记。出错、超时照脚本的默认。"""
    dc = dm.conf(br.CFG.get("decide"), "task")
    if dc["mode"] not in ("on", "shadow"): return pm
    t0 = time.time()
    try: s = dm.score(f"{d['title']}\n{d['brief']}", dc)
    except Exception as e:
        br.log.warning("task judge failed: %s", type(e).__name__)
        return dict(pm, jev={"error": type(e).__name__, "ms": int((time.time() - t0) * 1000)})
    return dict(pm, **(dm.pick_task(s) if dc["mode"] == "on" and not d.get("craft") else {}), jev=dict(s, ms=int((time.time() - t0) * 1000)))   # 画面活的起步档主人定了，不让打分改回 sonnet


def ambient_judge(chat_id, msgs):
    """另开一个线程问决策后端“要不要叫醒”。给群消息和守则“群聊旁听”一节（按实例语言认标题，rules_size.ambient_section），去掉密钥；不进 Claude 的会话。返回 (盒子, 设置)。"""
    dc = dm.conf(br.CFG.get("decide"), "ambient")
    if dc["mode"] not in ("shadow", "on"): return None, dc
    box, facts = {}, T('助手：{0}，主人：{1}\n', br.NAME, br.OWNER_NAME) + "\n".join(br._line(m) for m in msgs)
    try:
        if s := tasks.rules_size.ambient_section(tasks.rules_text(), tasks.LANG): dc["rule"] = s[:3000]   # 读守则只走 tasks.rules_text（只读文件；实例换语言后的换守则在服务启动时做一次）；节标题按实例语言认（英文实例的英文节也带上），另一种语言的也认
    except OSError: pass
    def go(): box["r"] = dm.decide("ambient", facts, [T('叫醒'), T('不用')], dc, lambda x: br.owner_dm(br.channels.owner_default(), x))
    box["th"] = tasks.agents.bg_start("yb-bg-ambient-judge-" + uuid.uuid4().hex[:8], go)
    return box, dc


def amb_parse(out):
    """旁听的结构化结果：只有 speak 为真、text 不空的对象才算插话，返回 (要接的消息 ID, 内容)；别的（文字、坏 JSON、不插话）一律 None，原文不进群。"""
    try: o = json.loads((out or "").strip())
    except ValueError: return None
    if not isinstance(o, dict) or o.get("speak") is not True: return None
    text = team.visible(str(o.get("text") or "")).strip()
    return (str(o.get("reply_to") or ""), text) if text else None


def ambient_say(chat_id, msgs, st, out):
    """旁听会话的一个结果：按结构认，不插话就不发；插话引用它点名的那条。同一批第二次起换幂等键。"""
    got = br.amb_parse(out)
    br.log.info("ambient %s: %d msgs -> %s", chat_id, len(msgs), "reply" if got else "silent")
    if not got: return
    target, out = msgs[-1].get("message_id"), got[1]
    if any(x.get("message_id") == got[0] for x in msgs): target = got[0]
    st["said"] = st.get("said", 0) + 1
    br.reply({"message_id": target}, out, False, key=f"a{st['said']}")
    st["cool_until"] = time.time() + br.AMB["cooldown_min"] * 60
    with br.lock: br.save(br.AMB_STATE, br.amb)


def ambient_loop():
    while True:
        try: br.ambient_poll_once()
        except Exception: br.log.exception("ambient loop error")
        time.sleep(br.AMB["poll_seconds"] if not br.amb_buf else 10)


class CacheCheckError(Exception):
    pass


def cc_run(cmd, what, **kw):
    """缓存检查里跑一次 claude：没装、超时、退出非 0 都变成一句人话（CacheCheckError），不抛 Traceback。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=br.WORKDIR, env=br.hook_env(False, False, ""), **kw)
    except FileNotFoundError:
        raise br.CacheCheckError(T('找不到 claude 命令。先装好 Claude Code，并确认它在本服务的 PATH 里（`which claude`）。'))
    except subprocess.TimeoutExpired:
        raise br.CacheCheckError(T('{0}超过 300 秒没有返回。先单独跑一次 claude 看是不是卡在登录或网络。', what))
    if r.returncode != 0:
        tail = tasks.gate.SECRET_RE.sub(r"\1***", (r.stderr or r.stdout or "").strip())[-300:]
        raise br.CacheCheckError(T('{0}失败，claude 退出码 {1}。', what, r.returncode) + (T('末尾输出：{0}', tail) if tail else T('没有输出，先单独跑一次 claude 看看。')))
    return r


def cc_json(line, what):
    try: return json.loads(line)
    except ValueError:
        raise br.CacheCheckError(T('{0}的输出不是 JSON，没法读缓存数字。检查 claude 版本和 base_cmd 参数。', what))


def cache_check(n):
    """用服务同款参数连开 n 个新会话，每个都是“开场白 + 一句测试消息”，打印缓存读写。出错给一句人话，返回 1。"""
    try: return br.cache_check_run(n)
    except br.CacheCheckError as e:
        print(T('缓存检查没跑完：{0}', e), flush=True); return 1


def cache_check_run(n):
    print(T('轮次  开场白(读/写)        测试消息(读/写)'))
    rows = []
    for i in range(n):
        sid = str(uuid.uuid4())
        res = []
        if br.PRIME_ON:
            p = br.cc_run(br.base_cmd() + ["--session-id", sid], T('开场白'), input=br.PRIME)
            u = br.cc_json(p.stdout, T('开场白')).get("usage")
            if not isinstance(u, dict): raise br.CacheCheckError(T('开场白的输出里没有 usage。检查 claude 版本。'))
            res.append(u)
        r = br.cc_run(br.base_cmd(stream=True) + (["--resume", sid] if br.PRIME_ON else ["--session-id", sid]), T('测试消息'),
                   input=T('[缓存检查] 第 {0} 轮，只回复“好”。', i + 1))
        evs = []
        for l in r.stdout.splitlines():
            if l.startswith("{"):
                try: evs.append(json.loads(l))
                except ValueError: pass
        init = next((e for e in evs if e.get("type") == "system" and e.get("subtype") == "init"), {})
        fin = next((e for e in evs if e.get("type") == "result"), None)
        if not fin or not isinstance(fin.get("usage"), dict):
            raise br.CacheCheckError(T('测试消息的输出里没有 result（或没有 usage），没法读缓存数字。检查 claude 版本和登录状态。'))
        res.append(fin["usage"])
        rows.append(res)
        mcp = tasks.mcp_status(init)
        fmt = lambda u: f"{u.get('cache_read_input_tokens')}/{u.get('cache_creation_input_tokens')}"
        print(f"{i + 1:>3}   " + "    ".join(f"{fmt(u):<18}" for u in res)
              + ("  MCP " + ", ".join(f"{k}={v}" for k, v in mcp.items()) if mcp else ""), flush=True)
        if any(v == "pending" for v in mcp.values()): print(T('      ↑ 有服务器还在 pending：工具列表会变，缓存前缀不稳'), flush=True)
        time.sleep(5)
    first_w = rows[-1][0].get("cache_creation_input_tokens", 0)
    ok = all(r[0].get("cache_creation_input_tokens", 0) < 2000 for r in rows[1:])
    print(T('结论：') + (T('正常。第 2 轮起开场白几乎不写缓存。') if ok else
                     T('异常。第 2 轮起开场白仍写 {0} token，按 docs/cache.md 排查。', first_w)))
    return 0 if ok else 1
