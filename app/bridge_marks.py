"""会话交来的办事：tasks.py do 的命令记录和老写法的标记块、身份套接字（谁在问、读权限申请、发消息）。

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

import hashlib, json, os, re, socket, struct, sys, time, types, uuid, weakref

br: object   # bridge.py 加载本模块前放进来
grants, sch, tasks, team = br.grants, br.sch, br.tasks, br.team   # bridge 里一次绑好、不再换的模块

__all__ = ["_box_file", "box_open", "box_olds", "box_sweep", "box_expect", "_use_slot", "owner_chain_write", "owner_private_aud", "box_take", "box_peek", "box_state", "box_mark_yielded", "box_take_turn", "box_quiet", "box_reply", "box_of", "box_put", "rec_check", "rec_layer", "note_need_missing", "owner_must_see", "box_now", "rec_refs", "rec_shape", "box_rec", "with_blocks", "directives", "directive1", "sched_block", "drop_marks", "reply_marks", "ident_of", "peer_pid", "grant_now", "grant_decide", "send_now", "fetch_now", "merge_now", "task_cmd", "member_ev", "member_instruct", "member_task_ctl", "ident_serve", "ident_connects", "ident_start", "ident_reply"]


def _box_file(idem):
    return os.path.join(br.BOX_DIR, hashlib.sha1(idem.encode()).hexdigest()[:20] + ".json") if idem else None


def _box_commit(tok, mutator):
    """收件格三元组（blocks、quiet、reply）的原子提交：锁内拍快照并调 mutator(b) 算新三元组，锁外原子写盘，锁内 CAS 核对快照后写回内存，冲突重试。
    mutator 返回 (new_blocks, new_quiet, new_reply)、拒收文字，或 None 表示无需变更（不写盘直接成功）；返回 (True, "") 或 (False, 说明/写盘异常对象)。"""
    while True:
        with br.BOX_LOCK:
            b = br.BOXES.get(tok)
            if not b: return False, T('这一轮已经收尾了，没收下。')
            prev_blocks, prev_quiet, prev_reply = list(b["blocks"]), bool(b.get("quiet")), str(b.get("reply") or "")
            res = mutator(b)
            if res is None: return True, ""
            if isinstance(res, str): return False, res
            new_blocks, new_quiet, new_reply = res
            f, key = br._box_file(b["idem"]), b["key"]
            data = {"key": key, "blocks": new_blocks, "quiet": bool(new_quiet), "reply": str(new_reply or "")}
        if f:   # 锁外写盘：三字段始终一起写，写成了才回到锁里 CAS 改内存
            try:
                os.makedirs(br.BOX_DIR, exist_ok=True)
                br.save(f, data)
            except Exception as x:
                br.log.exception("box commit write failed")
                return False, x
        with br.BOX_LOCK:
            b = br.BOXES.get(tok)
            if not b:
                if f:
                    try: os.unlink(f)
                    except OSError as x: br.log.warning("box commit unlink failed: %s", x)
                return False, T('这一轮已经收尾了，没收下。')
            if list(b["blocks"]) == prev_blocks and bool(b.get("quiet")) == prev_quiet and str(b.get("reply") or "") == prev_reply:
                b["blocks"], b["quiet"], b["reply"] = new_blocks, bool(new_quiet), str(new_reply or "")
                return True, ""
        # 快照被别人改过（比如同轮同时收命令和交回复）：回到锁里按新快照重算再写


def box_open(key, idem, svc=False, aud="", interactive=True, grant="", explicit_only=False):
    """开这一轮的收件格。同一个 idem 重跑时带上上次收下、还没执行的块、quiet 和 reply。svc：主人私聊里主控那一轮，diag、act、mr 按主人身份当场办。
    grant：这一轮是服务为某次读批准发的叫醒时，读得动的那个批准编号（grants.wake_of 认出来的）。
    interactive / explicit_only：这一轮是不是真人对话轮、是不是只收显式 reply 的轮次；老磁盘残留的 quiet 在真人轮或有 reply 时清掉。"""
    br.box_sweep()
    tok, f = uuid.uuid4().hex, br._box_file(idem)
    d = br.load(f, {}) if f else {}
    old = d.get("blocks") or []
    olds = [x for x in old if not isinstance(x, dict)]   # 3.24–3.26 用 tasks.py do 交的文字块：不执行，这一轮开头告诉会话改用命令重交
    blocks = [x for x in old if isinstance(x, dict)]
    reply = str(d.get("reply") or "")
    quiet = bool(d.get("quiet"))
    if (interactive or reply) and quiet:
        quiet = False
        if f:
            try:
                os.makedirs(br.BOX_DIR, exist_ok=True)
                br.save(f, {"key": d.get("key") or key, "blocks": blocks, "quiet": False, "reply": reply})
            except Exception:
                br.log.exception("box_open quiet reset write failed")
    with br.BOX_LOCK: br.BOXES[tok] = {"key": key, "idem": idem, "blocks": blocks, "olds": olds, "expect": 0, "slots": {},
                                 "quiet": quiet, "reply": reply, "yielded": False, "svc": svc, "used": {}, "aud": aud,
                                 "interactive": interactive, "explicit_only": explicit_only, "grant": grant}
    return tok


def box_olds(tok):
    """这一轮重跑时带出来的老写法文字块（只取一次）。"""
    with br.BOX_LOCK:
        b = br.BOXES.get(tok) or {}
        olds, b["olds"] = b.get("olds") or [], []
    return olds


def box_sweep(now=None):
    """落盘一天还没执行的块（超时、投递重送放弃的那一轮）：删掉，记一条决策日志。一小时最多扫一次。"""
    now = now or time.time()
    if now - br.BOX_SWEPT[0] < 3600: return
    br.BOX_SWEPT[0] = now
    try: names = os.listdir(br.BOX_DIR)
    except FileNotFoundError: return
    for n in names:
        p = os.path.join(br.BOX_DIR, n)
        try:
            if now - os.path.getmtime(p) < br.BOX_TTL: continue
            d = br.load(p, {}); os.unlink(p)
            tasks.decide(T('标记块过期'), session=d.get("key", ""), why=T('交了一天没执行，丢掉 {0} 块', len(d.get('blocks') or [])), text=T('；').join(d.get("blocks") or [])[:300])
        except OSError: pass


def box_expect(tok, o):
    """流里主代理的消息：assistant 里的 Bash 调用写了几次办事命令，就给这次调用记几个名额；这次调用的结果回来了（user 里的 tool_result），
    没用掉的名额作废：--help、参数写错、heredoc 里引用的命令文字都到不了服务，留着会让子代理钻空子。"""
    if not tok or o.get("parent_tool_use_id"): return
    c = (o.get("message") or {}).get("content")
    if not isinstance(c, list): return
    add = {x.get("id") or uuid.uuid4().hex: len(br.DO_CMD.findall(str((x.get("input") or {}).get("command") or ""))) for x in c
           if isinstance(x, dict) and x.get("type") == "tool_use" and x.get("name") == "Bash"} if o.get("type", "assistant") == "assistant" else {}
    done = [x.get("tool_use_id") for x in c if isinstance(x, dict) and x.get("type") == "tool_result"] if o.get("type") == "user" else []
    with br.BOX_LOCK:
        b = br.BOXES.get(tok)
        if not b: return
        b["slots"].update({k: n for k, n in add.items() if n})
        for k in done: b["slots"].pop(k, None)
        b["expect"] = sum(b["slots"].values())


def _use_slot(b):
    """占掉一个名额（在 BOX_LOCK 里调）。先来的 Bash 调用先用。"""
    for k, n in b["slots"].items():
        if n > 0:
            b["slots"][k] = n - 1; b["expect"] = sum(b["slots"].values()); return True
    return False


def box_take(tok):
    """收尾：取出这一轮收下的块和要不要不回话，删掉落盘的那份。"""
    with br.BOX_LOCK: b = br.BOXES.pop(tok, None)
    if not b: return [], False
    if b.get("used"): br.service_told(dict(b["used"]))   # 这一轮跑完了：act 的结果已经在回执里交代过，同一个会话再要就是新的一次；传拷贝，不把内部字典交出去
    f = br._box_file(b["idem"])
    if f:
        try: os.unlink(f)
        except FileNotFoundError: pass
    return b["blocks"], b.get("quiet", False)


def box_peek(tok):
    with br.BOX_LOCK: b = br.BOXES.get(tok) or {}
    return bool(b.get("blocks")), bool(b.get("quiet"))


def box_state(tok):
    """一次加锁取这一轮收件格的状态：有没有块、quiet、显式 reply、让路、只收显式回复、是否静音（muted 任一为真）。"""
    with br.BOX_LOCK:
        b = br.BOXES.get(tok) or {}
        has_blocks = bool(b.get("blocks"))
        quiet = bool(b.get("quiet"))
        has_reply = bool(b.get("reply"))
        yielded = bool(b.get("yielded"))
        explicit_only = bool(b.get("explicit_only"))
    return {"has_blocks": has_blocks, "quiet": quiet, "has_reply": has_reply, "yielded": yielded,
            "explicit_only": explicit_only, "muted": bool(quiet or has_reply or yielded or explicit_only)}


def box_mark_yielded(tok):
    """#110 让路：这一轮已经说过的话发了、只剩后台任务时来了新消息，标记让路（不写 quiet）。"""
    with br.BOX_LOCK:
        b = br.BOXES.get(tok)
        if b is not None: b["yielded"] = True


def box_take_turn(tok):
    """收尾：弹出这一轮收件格，删掉落盘文件，返回 (blocks, quiet, reply, yielded)。"""
    with br.BOX_LOCK: b = br.BOXES.pop(tok, None)
    if not b: return [], False, "", False
    if b.get("used"): br.service_told(dict(b["used"]))
    f = br._box_file(b["idem"])
    if f:
        try: os.unlink(f)
        except FileNotFoundError as x: br.log.debug("box_take_turn unlink failed: %s", x)
    return b["blocks"], bool(b.get("quiet", False)), str(b.get("reply") or ""), bool(b.get("yielded"))


def box_quiet(pid, facts=None):
    """套接字收到 tasks.py quiet：只用于兼容的非对话轮。主代理用 Bash 跑，真人对话轮和已经 reply 的轮次硬拒。"""
    tok = br.box_of(pid, facts) if pid else None
    if not tok: return False, T('认不出是哪一轮：tasks.py quiet 只在聊天、投递、任务回报这几种会话里用。')
    for _ in range(max(1, int(br.BOX_WAIT * 10))):
        with br.BOX_LOCK:
            b = br.BOXES.get(tok)
            if not b: return False, T('这一轮已经收尾了，没收下。')
            if b["key"].startswith("amb:"): return False, T('旁听这一轮不办事：不插话就把 speak 写成 false。')
            if br._use_slot(b):   # 先占掉这一次：没收下的也算用过，免得留给子代理
                break
        time.sleep(0.1)
    else: return False, T('没收下：只收主会话自己用 Bash 跑的 tasks.py quiet，子代理、后台命令交不进来。')
    def mutate(b):
        if b.get("interactive"):
            return T('没收下：这是真人发来等回复的对话轮，不能用 quiet；要回复人直接写正文或跑 tasks.py reply。')
        if b.get("reply"):
            return T('没收下：这一轮已经用 tasks.py reply 交过回复了，不能再 quiet。')
        return (list(b["blocks"]), True, str(b.get("reply") or ""))
    ok, why = _box_commit(tok, mutate)
    if not ok:
        if isinstance(why, Exception):
            return False, T('没收下：服务没能把“这一轮不回话”写盘（{0}），回复照常发。', type(why).__name__)
        return False, why
    return True, T('记下了：这一轮不回话。直接结束即可，之后写的字也不会发出去。')


def box_reply(pid, text, facts=None):
    """套接字收到 tasks.py reply：显式交出这一轮要发给人的最终回复正文，锁定后收尾按它发，后续尾音不覆盖也不重复发。"""
    tok = br.box_of(pid, facts) if pid else None
    if not tok: return False, T('认不出是哪一轮：tasks.py reply 只在聊天、投递、任务回报这几种会话里用。')
    for _ in range(max(1, int(br.BOX_WAIT * 10))):
        with br.BOX_LOCK:
            b = br.BOXES.get(tok)
            if not b: return False, T('这一轮已经收尾了，没收下。')
            if b["key"].startswith("amb:"): return False, T('旁听这一轮不办事：不插话就把 speak 写成 false。')
            if br._use_slot(b):   # 跟 box_quiet 一样只认主会话自己用 Bash 跑的那一次
                break
        time.sleep(0.1)
    else: return False, T('没收下：只收主会话自己用 Bash 跑的 tasks.py reply，子代理、后台命令交不进来。')
    raw = str(text or "")
    clean = raw.strip()
    if not clean: return False, T('没收下：回复正文是空的，要发给人的话写出来。')
    if team.SILENT.match(clean) or clean == br.AMB_SILENT:
        return False, T('没收下：回复正文不能只写 [不回]，要发给人就直接写正文。')
    if len(clean) > br.MAX_REPLY_CHARS:
        return False, T('没收下：回复正文 {0} 字，超过上限 {1} 字，写短一点。', len(clean), br.MAX_REPLY_CHARS)
    def mutate(b):
        return (list(b["blocks"]), False, clean)
    ok, why = _box_commit(tok, mutate)
    if not ok:
        if isinstance(why, Exception):
            return False, T('没收下：服务没能把回复正文写盘（{0}），这条没记下。', type(why).__name__)
        return False, why
    return True, T('收下了 {0} 字：这一轮收尾按这条发给人，之后再吐字不覆盖也不重复发。', len(clean))


def _fact_start(facts, pid):
    """accept 快照里这个 pid 当时的启动时间；快照带了 starts 而查不到就是它当时已经不在。旧调用没快照时照原样现读 /proc。"""
    if facts and "starts" in facts:
        starts = facts.get("starts") or {}
        return starts.get(pid) or starts.get(str(pid)) or ""
    st = tasks._stat(pid)
    return st[19] if len(st) > 19 else ""


def _grant_of(pid, facts=None):
    """来访进程沿父进程链对上的那条登记（bridge 自己起的那个进程），对不上返回 None。box_of、ident_of 都走这里。
    facts 是 accept 当场留下的祖先链和启动时间，防止发完即退的进程到判定时已经消失。
    登记的进程号、启动时间都要对得上：进程号被复用了的是别的进程。
    常驻进程的登记带 since（登记那一刻系统启动后的时钟滴答，和 /proc/<pid>/stat 的启动时间同一把尺子）和 base（init 时自带的进程，进程号加启动时间）：
    从来访进程到它之间的每一个进程（来访进程自己算、它自己不算）都必须启动时间严格晚于 since，或者在 base 里；
    有一个不是、或者查不到启动时间，就当没找到。上一轮留下的进程领不到这一轮的身份，它生的也领不到。
    一轮一个进程的登记没有 since：只按进程号加启动时间认。"""
    chain = [pid] + (facts["ancestors"] if facts and "ancestors" in facts else tasks._ancestors(pid))
    for i, a in enumerate(chain):
        with br.GRANTS_LOCK: g = br.GRANTS.get(a)
        if not g or _fact_start(facts, a) != g[0]: continue
        since, base = g[1].get("since"), g[1].get("base") or ()
        if since is not None:
            for x in chain[:i]:
                st = _fact_start(facts, x)
                if not st or not (int(st) > since or (x, st) in base): return None
        return g
    return None


def box_of(pid, facts=None):
    """来访进程属于哪一轮：沿父进程找 bridge 起的那个 claude 的登记（_grant_of）。"""
    g = _grant_of(pid, facts)
    return g[1].get("box") if g else None


def box_put(pid, text):
    """套接字收到 tasks.py do（3.21–3.26 交标记块的写法）：3.27 起不收，回执写清每种块换成哪条命令。返回 (False, 给模型看的话)。"""
    old = dict.fromkeys(br.OLD_CMD.findall(text or ""))
    how = T('、').join(T('[{0}] 用 {1}', x, br.OLD_CMD_NEW[x]) for x in old) or T('转交用 handoff，派活用 dispatch，任务指令用 instruct')
    return False, T('tasks.py do 不收了（3.27）：标记块改用命令交，{0}（{1} help 看全部）。回复只写给人的话。', how, br.TASKS_CMD)


def rec_check(r, owner_text="", initiator=None):
    """命令交来的一条记录：字段照操作表校验，再查表里写不出来的规矩。返回错误文字，没问题返回空串。owner_text 是这一轮主人原话（handoff 标题不能照抄它）。"""
    op = r.get("op")
    if op not in tasks.ops.BOX: return T('{0} 不是这一轮能交的命令', op) if op != "batch" else T('batch 里不能再套 batch')
    e = tasks.ops.check(op, r)
    if e: return e
    if op == "instruct" and br.REC_ONLY_LINE.search(r.get("text") or ""): return T('正文里单独起一行写了“原因:”或“发版:”：写成 --reason、--release 参数')
    if op == "instruct" and not (r.get("text") or "").strip(): return T('指令正文是空的：从标准输入交')
    if op == "instruct" and (tasks.BUDGET_RE.search(r.get("text") or "") or tasks.UNLOCK_ACCEPT_ZH in (r.get("text") or "")): return T('正文里写了“预算加到 N”或“放开验收”：写成 --budget N、--unlock-accept 参数')
    if op == "instruct" and r.get("budget") and not re.match(r"\s*\$?\d+(?:\.\d+)?\s*$", str(r["budget"])): return T('--budget 只写美元数字')
    if op == "handoff":
        if not (r.get("to") or r.get("project")): return T('handoff 要写 --to 成员名，或 --project 项目')
        what = r.get("to") or r.get("project") or ""
        need_ref, goal_title = (r.get("need") or "").strip(), (r.get("title") or "").strip()
        to, proj = (r.get("to") or "").strip(), (r.get("project") or "").strip()
        m0 = br.handoff_target(tasks._me(), to, proj)[0]   # 对象不存在时让命令进这一轮：执行层报“没有这个人/项目”并退回重写，标题校验不抢在前面（5.3.1 的退回重写路径不能退回去）
        if m0:
            if need_ref and need_ref != "new" and goal_title: return tasks.tr("tree.handoff.title_with_need", what=what)
            if goal_title and (bad_title := tasks.check_title(goal_title, owner_text)): return tasks.tr("tree.handoff.title_bad", what=what, why=tasks.title_error(bad_title))
            if owner_text and not tasks.pure_question(owner_text):   # 单纯问进度排在归属之前（约定 4.5 第 2 句）：不建根，也就不查 --need 和标题
                ini = tasks.clean_initiator(initiator)
                all_ts = tasks.all_tasks()
                by_id0 = {x.get("id"): x for x in all_ts if isinstance(x, dict)}
                pool0 = br.group_seen_pool(ini, pool=all_ts, by_id=by_id0) if ini.get("chat_type") == "group" else all_ts
                accept = (lambda x, ini=ini: tasks.round_open_to(x, ini, pool=all_ts, by_id=by_id0)) if ini else None
                new_root = need_ref == "new" or (not need_ref and not tasks.members._chat_target(tasks._me(), m0["name"], accept=accept, pool=all_ts))   # 写进在办对话轮时不建需求根，标题不是必填；根真新建时才要派活方的一句话目标
                if new_root and not goal_title: return tasks.tr("tree.handoff.title_missing", what=what)
                if not need_ref and to:
                    roots0 = tasks.member_need_roots(m0["name"], pool=pool0)
                    if roots0:
                        cand0 = T('、').join(tasks.ref(x) + " " + tasks.node_title(x) for x in roots0[:5])
                        r["_need_missing"] = m0["name"]   # 记在记录上：收件格拒收时据此记下这一轮该归属给谁（约定 2.8 硬的第 2、3 条）
                        return tasks.tr("tree.handoff.need_required", what=what, member=tasks.members.display(m0), candidates=cand0)
        if len((r.get("text") or "").strip()) > br.MEMO_MAX: return T('协调留言 {0} 字，超过 {1} 字：只补背景，不转述主人的话，写短一点', len((r.get('text') or '').strip()), br.MEMO_MAX)
    if op in ("dispatch", "schedule", "handover", "send") and not (r.get("text") or "").strip():
        return {"dispatch": T('任务书是空的'), "schedule": T('任务书是空的'), "handover": T('交接是空的'), "send": T('要说的话是空的')}[op] + T('：从标准输入交')
    if op == "plan":
        if not (r.get("text") or "").strip() and not r.get("remove"): return T('方案正文是空的：定性和任务单从标准输入交')
        m = br.PLAN_ONLY_LINE.search(r.get("text") or "")
        if m: return T('正文里单独起一行写了“{0}:”：写成 --{1} 参数', m.group(1), tasks.i18n.canon("plan_field", m.group(1)))
    if op == "dispatch":
        if bad_title := tasks.check_title(r.get("title") or ""): return tasks.title_error(bad_title)
        ag = tasks.agents.ALIAS.get((r.get("agent") or "").lower(), "")
        if r.get("model") and ag in ("", "claude") and r["model"].strip().lower() not in tasks.MODELS: return T('--model 只能是 {0}', T('、').join(tasks.MODELS))
        if r.get("model") and ag not in ("", "claude") and not tasks.agents.valid_model_id(r["model"].strip()): return T('--model 不合规')
        if r.get("role") and not tasks.role_of(r["role"]): return T('--role 只能是 {0}', ('、' if tasks.LANG == "zh" else ', ').join(tasks.role_names(tasks.LANG)))
        if r.get("budget") and not re.match(r"\s*\$?\d+(?:\.\d+)?", r["budget"]): return T('--budget 开头写美元数字')
    if op == "plan" and r.get("budget") and not re.match(r"\s*\$?\d+(?:\.\d+)?\s*$", r["budget"]): return T('--budget 只写美元数字')
    return ""


def rec_layer(r):
    """主控这一轮能不能交这条：方案、看板、交接是成员（项目主负责人）在自己的任务里用的，聊天里不收；send 当场送。"""
    op = r.get("op")
    if op in tasks.ops.MEMBER_ONLY: return T('{0} 只有项目负责人在自己的任务里能用，主控不登记方案、不写看板、不写交接', op)
    if op == "send": return T('主控的 send 当场送，单独跑，不放进 batch')
    return ""


def owner_chain_write(key, svc, aud):
    """主人私聊链上的主控能不能写：只认这一轮启动时服务写进收件格的 svc 和 audience 证明；不查任何可被任务记录伪造的历史字段。"""
    return bool(svc) and aud == br.owner_private_aud()


def owner_private_aud():
    """主人私聊那一轮写进收件格的 audience。run_claude 开格和 owner_chain_write 核对都用它，按实例语言写，两边永远一致。"""
    return f"{br.OWNER_NAME}{tasks.tr('grant.aud.private_suffix')}" if tasks.LANG == "zh" else tasks.tr("grant.aud.owner_private")


def owner_must_see(out):
    """当场办的命令没办成（结果带 err），原因要不要附给主人看：只说给主控自己听的注记不算，按结果上的结构化标记认，不按文字猜——
    usage：参数写法错（主控自己看用法改了再敲）；ctl：命令根本没进这一轮（不是主会话自己用 Bash 跑的、这一轮已经收尾了）；
    unowned：认不出是哪一轮。其余没办成的（合并预演被拒这类）主人要看。"""
    if not (isinstance(out, dict) and out.get("err")): return False
    return not (out.get("usage") or out.get("ctl") or out.get("unowned"))


def _speaker_of(b):
    """这一轮叫人说话的真人（聊天一轮在 run_claude 开收件格时记下）。投递、回报这类没有这一轮说话人的自动化轮次是空。"""
    return tasks.clean_initiator((b or {}).get("speaker_initiator"))


def _internal_read_refusal(op, speaker):
    """主控代查内部清单时，和同一个人自己发斜杠命令一个口径：非主人不能看；主人在群里被请回私聊。
    没有这一轮说话人的自动化轮次返回空串，沿用原来的服务内部链口径。"""
    if not speaker: return ""
    thing = {"member": "/members", "line": "/members", "trigger": "/members", "project": "/projects", "hook": "/webhook", "sched": "/schedules"}.get(op, "/" + op)   # 线、触发器是成员身上的东西，指到 /members
    if not speaker.get("owner"): return br.owner_refusal(thing, "view")
    if speaker.get("chat_type") != "p2p": return tasks.tr("owner.group_private", cmd=thing)
    return ""


def _need_read_denied(req, speaker, seen=None, pool=None, by_id=None):
    """need/tree 的读操作给不给这一轮说话人看，和本人发斜杠命令（/tree、/task 短名#N）一个口径。返回空串是能看，不然是回给主控的那一句。
    非主人只看得到自己发起的；查不到和不能看同一个说法，不借回执泄露有没有这件。群聊里统一按 group_ref_denied 分辨私聊、他群和同群。"""
    if not speaker: return ""
    ref = str(req.get("task") or "")
    if speaker.get("chat_type") == "group":
        if seen is None: seen, pool, by_id = br.visible_pool(speaker)
        return br.group_ref_denied(ref, speaker, seen, pool, by_id)
    if speaker.get("owner"): return ""
    root, _err = tasks.tree_target(ref, None)
    return "" if root and br.initiator_can_see(root, speaker) else tasks.tr("task.not_visible")


def box_now(pid, op, req, facts=None):
    """当场办的命令见 _box_now_impl。这里包一层：主人私聊那一轮（svc）里执行没办成的，登记进 TURN_FAILS——主控自己在 Bash 输出里见过这条错，
    它改口不说主人就不知道；收尾时服务把原因附给主人（验收 tclose：合并预演被拒不能只回“收到”）。只说给主控自己听的注记不算（owner_must_see）。"""
    out = _box_now_impl(pid, op, req, facts=facts)
    if br.owner_must_see(out):
        tok = br.box_of(pid, facts) if pid else None
        with br.BOX_LOCK:
            b = br.BOXES.get(tok) or {}
            key, svc = b.get("key"), bool(b.get("svc"))
            if key and svc and str(out["err"]) not in [str(x) for x in br.TURN_FAILS.get(key, [])]:
                br.TURN_FAILS.setdefault(key, []).append(str(out["err"]))
    return out


def _box_now_impl(pid, op, req, facts=None):
    """当场办的命令（diag、cleanup，主人私聊那一轮的 act、mr）：跟收件格一样只认主会话自己用 Bash 跑的那一次，办完结果直接回给它。
    返回 (结果 dict)：{"ok": 文字} 或 {"err": 文字}；不是聊天会话的一轮返回 {"pass": True}（act、mr 照命令行的老规矩）。"""
    tok = br.box_of(pid, facts) if pid else None
    if not tok:
        if op in ("act", "mr"): return {"pass": True}
        err = {"diag": T('诊断由服务执行：只在{0}私聊里由主控用（{1}自己也可以发 /status）。', br.OWNER_NAME, br.OWNER_NAME),
               "cleanup": T('认不出是哪一轮：tasks.py cleanup 只在聊天、投递、任务回报这几种会话里用。'),
               "watch": T('盯着的工作只在{0}私聊里由主控挂。', br.OWNER_NAME),
               "hook": T('外部事件来源和公网入口只在{0}私聊里由主控配。', br.OWNER_NAME),
               "persona": T('常驻提示词只在{0}私聊里由主控交。', br.OWNER_NAME),
               "attach": tasks.tr("attach.refused"),   # 没核出来是哪一轮（终端、任务会话、脱离了会话的进程）：不给
               "sched": T('认不出是哪一轮：tasks.py sched 只在聊天、投递、任务回报这几种会话里用；定时运行自己不能开关定时任务。'),
               "merge": tasks.tr("merge.err.ctrl_only"),
               **{x: T('认不出是哪一轮：tasks.py {0} 只在主控那一轮，或成员的任务里用（不属于成员的任务、定时运行本身不能建成员、开线、挂触发器、指定主负责人）。', x) for x in ("member", "line", "trigger", "project")}}.get(op, T('认不出是哪一轮'))
        return {"err": err, "unowned": True}
    if op in tasks.ops.OPS:
        e = tasks.ops.check(op, req)   # 直接传原对象：check 里中英文写法归一会写回 req，拷贝就归了个寂寞
        if e: return {"err": e, "usage": True}   # 参数写法错是主控自己的事，不进主人必看
    speaker = {}
    for _ in range(max(1, int(br.BOX_WAIT * 10))):
        with br.BOX_LOCK:
            b = br.BOXES.get(tok)
            if not b: return {"err": T('这一轮已经收尾了，没办。'), "ctl": True}   # 只说给主控自己听：命令没进这一轮
            if b["key"].startswith("amb:"): return {"err": T('旁听这一轮不办事，只决定插不插话。')}
            if op in ("act", "mr") and not b.get("svc"): return {"pass": True}   # 别的会话：照命令行的老规矩（不带主人身份）
            if op == "diag" and not b.get("svc"): return {"err": T('诊断只在{0}私聊里由主控用。', br.OWNER_NAME)}
            if br._use_slot(b):
                key, idem, used, svc, aud = b["key"], b["idem"], dict(b.get("used") or {}), bool(b.get("svc")), b.get("aud") or ""
                speaker = _speaker_of(b)
                break
        time.sleep(0.1)
    else: return {"err": T('没办：只收主会话自己用 Bash 跑的命令，子代理、后台命令交不进来。'), "ctl": True}   # 只说给主控自己听：命令没进这一轮
    try:
        if op == "merge":
            if not (br.owner_chain_write(key, svc, aud) and speaker.get("type") == "human" and speaker.get("owner") is True and speaker.get("chat_type") == "p2p"):
                return {"err": tasks.tr("merge.err.owner_p2p_only")}
            mreq = {k.replace("-", "_"): v for k, v in req.items() if k != "op"}
            before = dict(used)
            res = tasks.merge_pr.merge_from_ctrl(tasks._me(), mreq, used=used, run=tasks._fetch_gh_run)
            if used != before:
                with br.BOX_LOCK:
                    b2 = br.BOXES.get(tok)
                    if b2 is not None: b2["used"].update(used)
            return res
        if op == "secret":
            return {"err": tasks.tr("psecret.ask.lead_only", project=str(req.get("project") or "")), "unowned": True}
        if op == "attach":   # 终端接手的命令里有完整路径和会话号：只给主人私聊这一轮的主控（这一轮启动时服务写下的 svc），别的会话一律拒。身份只按来访进程认，不看环境变量
            if not svc: return {"err": tasks.tr("attach.refused")}
            cmd, why = tasks.attach_text(str(req.get("task") or ""))
            return {"ok": cmd} if cmd else {"err": why}
        if op == "cleanup":   # 聊天轮次（含同事群轮次）照既有约定：按任务记录的安全校验放行，不看这一轮是谁；后台任务子进程另在 task_op 判 can_steer
            ref = str(req.get("task") or "")
            alld = tasks.all_tasks()
            t, cands = tasks.resolve(ref, alld)
            if not t:
                return {"err": br.ambiguous(ref, cands, br.in_group(speaker), ev=speaker) if len(cands) > 1 else T('没有 {0} 这个任务', req.get('task'))}
            ok, msg = tasks.cleanup(t)
            return {"ok": msg} if ok else {"err": msg}
        if op == "persona":
            if not svc: return {"err": T('常驻提示词只在{0}私聊里由主控交。', br.OWNER_NAME)}
            ok, msg = tasks.persona_set(str(req.get("target") or ""), str(req.get("text") or ""), br.OWNER_NAME)
            return {"ok": msg} if ok else {"err": msg}
        if op == "watch":
            if not svc: return {"err": T('盯着的工作只在{0}私聊里由主控挂。', br.OWNER_NAME)}
            ok, msg = br.watch_command(str(req.get("do") or "add"), str(req.get("task") or ""), str(req.get("source") or ""), str(req.get("match") or ""), str(req.get("note") or ""))
            return {"ok": msg} if ok else {"err": msg}
        if op == "hook":   # 4.2：外部事件来源、公网入口（#112）
            if str(req.get("do") or "list") == "list" and (denied := _internal_read_refusal(op, speaker)): return {"err": denied}
            if not svc: return {"err": T('外部事件来源和公网入口只在{0}私聊里由主控配。', br.OWNER_NAME)}
            ok, msg = br.hook_command(str(req.get("do") or "list"), {k.replace("-", "_"): v for k, v in req.items() if k != "op"}, "主控")
            return {"ok": msg} if ok else {"err": msg}
        if op in ("need", "tree"):
            fn = tasks.need_command if op == "need" else tasks.tree_command
            if op == "tree" and not str(req.get("task") or "").strip() and speaker.get("chat_type") == "group":
                return {"ok": br.group_tree_text(speaker)}
            seen, pool, by_id = br.visible_pool(speaker) if speaker else (None, None, None)
            read_op = op == "tree" or str(req.get("do") or "brief") in ("brief", "show", "list-adds", "")
            if read_op and (denied := _need_read_denied(req, speaker, seen=seen, pool=pool, by_id=by_id)): return {"err": denied}
            if op == "need" and str(req.get("do") or "brief") not in ("brief", "show", "list-adds", "") and not br.owner_chain_write(key, svc, aud):
                return {"err": tasks.tr("tree.owner_only", owner=br.OWNER_NAME)}
            nf = ef = None
            if speaker and speaker.get("chat_type") == "group":
                _p, _b, nf, ef = tasks.group_task_filters(speaker, pool=pool, by_id=by_id)
            ok, msg = fn({k: v for k, v in req.items() if k != "op"}, pool=seen, by_id=by_id, node_filter=nf, entry_filter=ef,
                         **(dict(speaker=speaker) if op == "need" else {}))
            return {"ok": msg} if ok else {"err": msg, "usage": isinstance(msg, tasks.Usage)}   # 用法写错：主控自己的事，不进主人必看
        ctl_by = "主控"
        if op == "skillhub":
            ctx = {"by": ctl_by, "project": "", "write": br.owner_chain_write(key, svc, aud), "caller": ""}
            return {"wire": tasks.skillhub.wire(tasks._me(), {k: v for k, v in req.items() if k != "op"}, ctx)}
        if op in ("member", "line", "trigger", "project"):   # 4.0：成员、线、触发器；5.0：项目的主负责人。主人私聊这条链上的主控能改，别处只能看
            ch = br.channels.owner_default()
            def binding_apply(changes):
                for chat, proj in (changes or {}).items():
                    if proj is None: br.bindings.pop(chat, None)
                    else: br.bindings[chat] = proj
            if (req.get("do") or "list") in READ_DO.get(op, ()) and (denied := _internal_read_refusal(op, speaker)):   # 成员、线、触发器、项目的清单读法都按说话人
                return {"err": denied}
            ctx = {"by": ctl_by, "project": "", "write": br.owner_chain_write(key, svc, aud),
                   "notify": lambda txt: br.owner_post(ch, txt, "member-" + uuid.uuid4().hex[:8]), "binding_update": binding_apply,
                   "creator": {"owner": True, "private": True, "name": br.OWNER_NAME, "origin": tasks.origin(ch, "p2p", br.origin_chat({"key": key}), "", key=key)}}
            ok, msg = tasks.members.command(tasks._me(), op, {k: v for k, v in req.items() if k != "op"}, ctx)
            meta = ctx.pop("_receipt", {})
            return {"ok": msg, **meta} if ok else {"err": msg}
        if op == "sched":   # 主人私聊那一轮（svc）算主人当面；别的轮次按定时任务的记录认链（sch.can_ctl）
            if str(req.get("do") or "list") == "list" and (denied := _internal_read_refusal(op, speaker)): return {"err": denied}
            decider = (lambda pid: br.perm_decide(pid, "once", br.OWNER_NAME)) if svc else None
            ok, msg = sch.command(tasks._me(), req["do"], str(req.get("ref") or ""), svc,
                                  {"key": key}, str(req.get("why") or ""), agent=True, perm_decide=decider)
            return {"ok": msg} if ok else {"err": msg}
        if op == "diag":
            bits = ["diag"]
            if req.get("task"): bits.append(str(req.get("task")))
            if req.get("errors"): bits.append("--errors")
            if req.get("days") is not None: bits += ["--days", str(req.get("days"))]
            if req.get("detail") is not None: bits += ["--detail", str(req.get("detail"))]
            if req.get("versions"): bits.append("--versions")
            line = " ".join(bits)
        else:
            line = req["line"] if op in ("act", "mr") else ("diag " + str(req.get("task") or "")).strip()
        tasks.decide("服务命令", session=key, text=line[:300])
        res = br.service_once(line, key, idem or uuid.uuid4().hex, used)
        with br.BOX_LOCK:
            b2 = br.BOXES.get(tok)
            if b2 is not None and used: b2["used"].update(used)   # service_once 拿的是拷贝；写完再并回内部，不把它暴露给外部
        return {"ok": res}
    except ValueError as x:
        br.log.exception("box_now %s refused", op)
        if str(x): return {"err": str(x)}
        return {"err": T('出错了（{0}）', type(x).__name__)}
    except Exception as x:
        br.log.exception("box_now %s failed", op)
        return {"err": T('出错了（{0}）', type(x).__name__)}


def note_need_missing(key, member, words, of=""):
    """记一次“转交没写 --need、成员名下有根，被拒”（约定 2.8 硬的第 2、3 条）：会话键 -> (该归属给谁的成员键, 叫起这一轮的这一句, 这句被拒了几次, --of 指的消息号)。
    同一句每被拒一次加一，换了一句从头数；一批里几条都缺、一次只算一次（调用方一批只记一次）。收尾时（bridge_turns.with_retry）看次数：
    同一句被拒两次还不定，服务按新根办；只拒一次、主控改口不交了，不建根（主幕僚裁定，MR3 合入盲验收后 5）。
    of：转交写了 --of 就记它指的第一句的消息号——这一笔办的主人是那一句，不是叫起这一轮的这一条，兜底建根时按它带原话；没写是空串。"""
    of_mid = next((x for x in re.split(r"[,，\s]+", str(of or "")) if x.strip()), "")
    before = br.NEED_MISSING.get(key)
    br.NEED_MISSING[key] = (member, words, before[2] + 1 if before and len(before) > 2 and before[1] == words else 1, of_mid)


REC_REFS = {"handoff": ("to",), "dispatch": ("member",), "schedule": ("to",)}   # 收件格收的命令里写成员的字段（都是 members.REF_FIELDS 里的；键是操作机器名）
REC_REF_FREE = {("schedule", "to")}   # 这些字段还收主控、主人、上级这些机器目标词：认不出成员的原样留着，执行层照旧核


def rec_refs(recs):
    """收件格收下之前，把记录里的成员引用换成键（#283）：--to、--member 写的是 /members 里显示的名字或别名，落盘的写 =键。
    只按名字找（members.resolve）：写的就是键的名字（没改过名的成员）原样不动；写了改掉的名字（裸的旧键）、=没有的键，找不找人。
    找不到人的字段要是只能写成员（REC_REFS 减 REC_REF_FREE），当场退回，话里写没有叫 X 的成员、可选的名字；别的字段原样留。
    交来的记录是调用方的，不改它：返回 (换好键的新记录, 错误文字)。"""
    tk, M = tasks._me(), tasks.members
    out = []
    for r in recs:
        r2 = dict(r)
        for f in REC_REFS.get(r.get("op"), ()):
            v = r.get(f)
            if not isinstance(v, str) or not v.strip(): continue
            k = M.resolve(tk, v.strip())
            if k and k != v.strip(): r2[f] = "=" + k
            elif not k and (r.get("op"), f) not in REC_REF_FREE: return [], M.missing(tk, v.strip()).rstrip(".。")   # 整批的那句由 box_rec 接在后面
        out.append(r2)
    return out, ""


def rec_shape(recs):
    """交来的一批记录的形状：每条是一个对象，op、text、rid 只能是文字（JSON 字符串）或不写。返回 (第几条, 字段名；整条不对时字段名空)，没问题返回 None。"""
    for i, r in enumerate(recs or []):
        if not isinstance(r, dict): return i, ""
        for k in ("op", "text", "rid"):
            v = r.get(k)
            if v is not None and not isinstance(v, str): return i, k
    return None


def box_rec(pid, recs, facts=None):
    """套接字收到办事命令（一条或一批）：校验后放进这一轮的收件格，收尾时执行。跟 tasks.py do 一样只收主会话自己用 Bash 跑的那一次。
    这一批先落盘、写成了才进内存（落盘失败整批没收，回话说清）；成员引用字段先换成键（rec_refs）。
    校验和写盘都在 BOX_LOCK 外做，锁里只预留名额和改内存。"""
    tok = br.box_of(pid, facts) if pid else None
    if not tok: return False, T('认不出是哪一轮：handoff、stop、resume 这些命令只在主控的聊天、投递、任务回报几种会话里用；成员在自己的任务里办事，用 tasks.py help 里标了“任务”的那些命令（给下级下指令用 instruct，往上说话用 send）。')
    bad, recs = br.rec_shape(recs), [{k: v for k, v in r.items() if k != "rid"} for r in recs or [] if isinstance(r, dict)]   # 形状先在去掉 rid 之前查：请求号不是文字的也退回
    for _ in range(max(1, int(br.BOX_WAIT * 10))):
        with br.BOX_LOCK:
            b = br.BOXES.get(tok)
            if not b: return False, T('这一轮已经收尾了，没收下。')
            if b["key"].startswith("amb:"): return False, T('旁听这一轮不办事，只决定插不插话。')
            if br._use_slot(b):   # 先占掉这一次：没收下的也算用过，免得留给子代理
                owner_text = b.get("owner_text") or ""
                box_key = b["key"]
                speaker_initiator = b.get("speaker_initiator")
                break
        time.sleep(0.1)
    else: return False, T('没收下：只收主会话自己用 Bash 跑的命令，子代理、后台命令交不进来。')
    whole = T('。整批都没收，改好重新交。')
    if bad: return False, (T('第 {0} 条不对：不是对象（一条命令一个 JSON 对象）', bad[0] + 1) if not bad[1] else T('第 {0} 条不对：--{1} 只能是文字（命令名、正文、请求号在 JSON 里都写成字符串，多行的内容从标准输入交）', bad[0] + 1, bad[1])) + whole   # 形状不对的当场退回：说清第几条、哪个字段，不让它带着 Python 的报错原文掉进兜底
    e = T('没有命令') if not recs else next((x + whole for x in (br.rec_layer(r) or br.rec_check(r, owner_text, speaker_initiator) for r in recs) if x), "")
    if not e: recs, e = br.rec_refs(recs); e = e + whole if e else ""
    if e:
        miss = next((r for r in recs if r.get("_need_missing")), None)   # 转交没写 --need 而成员名下有根：记下该归属给谁，这一轮收尾时退回重写
        if miss: br.note_need_missing(box_key, miss["_need_missing"], (owner_text or "").strip(), miss.get("of"))
        return False, e
    added = []
    def mutate(b):
        nonlocal added
        added = [r for r in recs if r not in b["blocks"]]   # 同一轮重跑时又交了一次
        if not added: return None   # 没有新块：不写盘，也不受写盘故障影响
        return (list(b["blocks"]) + added, bool(b.get("quiet")), str(b.get("reply") or ""))
    ok, why = _box_commit(tok, mutate)
    if not ok:
        if isinstance(why, Exception):
            return False, T('没收下：服务没能把这一批写盘（{0}），这 {1} 条一条都没收，改好重新交。', type(why).__name__, len(recs))
        return False, why
    if not added: return True, T('这几条已经收下过了，不再收一遍。')
    return True, T('收下了 {0} 条。这一轮你写完回复后服务执行；没办成会退回给你，那时改好重新交。回复里不要说已经办成，也不要再写成标记块。', len(added))


def with_blocks(text, blocks):
    """回复拼上收下的记录（一行一条）：有话时话在前、记录在后；没话（空或 [不回]）时记录在前、[不回] 收尾。"""
    recs = [b for b in blocks or [] if isinstance(b, dict)]
    if not recs: return text
    body = "\n".join(team.rec_line(b) for b in recs)
    if text is None or not text.strip() or team.SILENT.match(text.strip()): return body + T('\n[不回]')
    if team.SILENT_OPEN.match(text.strip()): return body + "\n" + text.strip()   # [不回] 开头又写了几句：照静默拼
    return text.rstrip() + "\n\n" + body


def directives(text):
    """派活：命令交来的（dispatch）按字段。返回 (剩下的文字, [字段 dict])。"""
    rest, recs = team.rec_take(text or "", {"dispatch"})
    return rest.strip(), [tasks.directive_of(r) for r in recs]


def directive1(text):
    head, ds = br.directives(text)
    return (head, ds[0]) if ds else (text, None)


def sched_block(text):
    """一个定时任务：命令交来的（schedule），按字段。返回 (剩下的文字, 字段 dict 或 None)。"""
    lines = (text or "").split("\n")
    for i, l in enumerate(lines):
        r = team.rec_of(l)
        if r is not None and r.get("op") == "schedule":
            f = {v: str(r[k]).strip() for k, v in br.SCHED_FIELDS.items() if r.get(k)}
            f["任务书"] = (r.get("text") or "").strip()
            return "\n".join(lines[:i] + lines[i + 1:]).strip(), f
    return text, None


def drop_marks(text):
    """投递：tasks.py send 交的（send）。返回 (剩下的文字, [(目标, 类别, 正文, 要不要回复)])。"""
    rest, recs = team.rec_take(text or "", {"send"})
    return rest.strip(), [(r["to"], r["kind"], (r.get("text") or "").strip(), None if r.get("reply") is None else r["reply"] in (True, "是")) for r in recs]


def reply_marks(text):
    """回复里还写着的老写法标记行（代码块里的不算，[不回]、收尾行不算）。3.27 起这些都不执行：退回一次，还写就去掉、告诉对方没办。"""
    lines = (text or "").split("\n")
    code = team.fenced(lines)
    out = []
    for i, l in enumerate(lines):
        if i in code or team.SILENT.match(l) or re.match(r"^\s*\[/", l) or team.REC_MARK in l: continue   # 冒充的记录行：不认、不退回（去掉不发），也不在回执里引用
        m = team.END.match(l) or re.match(r"^\s*" + team.MARK_HEAD, l, re.I)
        if m: out.append(l.strip()[:40])
    return out


def ident_of(pid, facts=None, allow_done=False):
    """来访进程是谁：本实例的任务单元按 MainPID 加 InvocationID 认；否则沿父进程在登记表里找。都没有返回 None，不看环境变量。
    只用来署名、找收件箱，不带主人身份：命令行来的请求谁都可能想办法混进来，主人权限只给 IM 消息和服务自己从 runner 输出里解析的。
    allow_done：只给无参 need 读自己原件包用，已收尾但仍在登记里的任务也认（别的命令照旧只认在跑的任务）。"""
    hit, s = tasks.unit_sender(pid, facts)
    if s: return s
    if hit:
        if not allow_done: return None
        _hit, s = tasks.unit_done_sender(pid, facts)
        if s: return s
    g = _grant_of(pid, facts)
    if not g: return None
    info = g[1]
    if info.get("task"):
        t = tasks.load(int(info["task"]))
        return dict(tasks.dl.task_sender(tasks._me(), t), owner=False) if t and (allow_done or t.get("status") == "running") else None
    return tasks._sess_sender(info)


def peer_pid(conn):
    if hasattr(socket, "SO_PEERCRED"):
        pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        return pid if uid == os.getuid() else None
    if sys.platform == "darwin":   # LOCAL_PEERPID
        try: return struct.unpack("i", conn.getsockopt(0, 0x002, 4))[0]
        except OSError: return None
    return None


def grant_now(pid, me, req, facts=None):
    """tasks.py grant：申请读权限，当场发给主人（#70）。聊天那一轮占这次 Bash 的名额；任务按任务单元认。"""
    req = {k: v for k, v in req.items() if k != "op"}
    e = tasks.ops.check("grant", req)
    if e: return {"err": e}
    tok = br.box_of(pid, facts) if pid else None
    if tok:
        with br.BOX_LOCK:
            b = dict(br.BOXES.get(tok) or {})
            ok = bool(b) and br._use_slot(br.BOXES[tok])
        if not ok: return {"err": tasks.tr("grant.err.no_slot")}
        if b["key"].startswith("amb:"): return {"err": tasks.tr("grant.err.ambient")}
        if not me: return {"err": tasks.tr("grant.err.unknown_caller")}
        who = grants.actor_label(tasks._me(), tasks.plabel("layer", "ctrl", "zh"))
        where = tasks.tr("grant.where.chat", aud=b.get('aud') or tasks.tr("grant.aud.this"), actor=who)
        if not b.get("svc"): where += tasks.tr("grant.where.visible_suffix")
        to = {"key": b["key"], "label": who, "sender": dict(me, key=b["key"]),
              "owner_private": bool(b.get("svc")), "interactive": bool(b.get("interactive", True)), "aud": b.get("aud") or ""}   # 叫醒按这一轮的会话键找回来；批准后也按这份上下文认
        ctx = {"kind": "chat", "key": b["key"], "svc": bool(b.get("svc")), "interactive": bool(b.get("interactive", True)), "grant": b.get("grant") or ""}
    elif me and me.get("type") in ("task", "schedule"):
        t = tasks.load(int(me["task"]))
        if not t or t["status"] != "running": return {"err": tasks.tr("grant.err.task_not_running")}
        rq = t.get("requester") or {}
        where = tasks.tr("grant.where.task", ref=tasks.ref(t), name=rq.get('name') or tasks.tr("grant.someone"),
                         owner_part="" if rq.get("owner") else tasks.tr("grant.where.task_not_owner"))
        to = {"task": t["id"], "label": tasks.ref(t)}
        ctx = {"kind": "task", "task": t["id"]}
    else: return {"err": tasks.tr("grant.err.unknown_caller_grant")}
    tk = tasks._me()
    if req.get("do") == "read": return grants.read_command(tk, me, req, ctx)
    try: gid, text, receipt = grants.request(tk, me, req, to, where)
    except ValueError as x: return {"err": str(x)}
    g = next((y for y in grants._load(tk) if y["id"] == gid), {})
    subject, _, agent, _ = br.acts.who(tk, me)
    P = tasks._mod("perms")   # 4.1：读申请是“读私密”类的权限请求；主体有“总是允许”这些路径的直接给
    st, pid = P.ask(tk, "读私密", tk.tr("grant.perm_title", actor=grants.actor_label(tk, me.get('label') or me.get('ref')), n=len(g.get('paths') or []), id=gid), text.split("\n")[1:],
                    {"type": "grant", "ref": gid}, subject=subject, key="\n".join(g.get("paths") or []), to=to, agent=agent,
                    ttl_s=int(g.get("ttl") or 60) * 60, by=me.get("ref") or "")
    if st == "auto":
        br.grant_decide(gid, True, why=T('总是允许'))
        dest = tk.tr("grant.dest.inbox" if to.get("task") else "grant.dest.chat")
        return {"ok": tk.tr("grant.auto_receipt", dest=dest)}
    x = P.get(tk, pid)
    if not x or not br.perm_send(x):
        grants.unsent(tk, gid)
        with P._lock(tk):
            d = P.load(tk)
            for y in d["reqs"]:
                if y["id"] == pid: y["status"] = "denied"; y["result"] = T('没发到主人')
            P.save(tk, d)
        return {"err": tasks.tr("grant.err.unsent")}
    perm = tasks.tr("grant.perm_clause", pid=pid, id=gid)
    return {"ok": grants.receipt_text(tk, gid, int(g.get("ttl") or 60), to, perm)}


def grant_decide(gid, yes, late=False, why=""):
    """权限请求定了（4.1 起老的 /approve gN 也走这里）：服务替它读（或不读），叫醒申请的那个会话或任务。批了以后主人再 /reject gN 是收回授权。
    批了的叫醒投递记着批准编号并签进签名：被叫醒的那一轮读得动它（grants.wake_of），不用等主人再说话。"""
    tk = tasks._me()
    if not yes:
        cur = next((x for x in grants._load(tk) if x["id"] == gid), None)
        if cur and cur.get("status") in ("approved", "given"): return grants.revoke(tk, gid, br.OWNER_NAME)
    msg, x = grants.approve(tk, gid, yes, late=late, why=why)
    if not x: return msg
    to = x["to"]
    if to.get("task"):
        t = tasks.load(to["task"])
        if t and t["status"] == "waiting": tasks.update(t["id"], status="approved")   # 停在提问等它：接着跑
    else:
        try:
            tasks.dl.submit(tk, dict(to["sender"], owner=False, hop=0), "主控", "授权",
                            tasks.tr("grant.wake_yes" if yes else "grant.wake_no", id=gid), None, False,
                            {"via": "grant", **({"grant": gid} if yes else {})}, trusted=True)   # 批了的叫醒记下叫的是哪个批准（签名盖住）：被叫醒的那一轮读得动它
            if yes:
                rec = max((r for r in tasks.dl.load(tk) if r.get("via") == "grant" and r.get("grant") == gid), key=lambda r: r["id"], default=None)
                if rec and grants.wake_seal(x, rec): tasks.dl.update(tk, rec["id"], wake_seal=grants.wake_seal(x, rec))   # 重启后内存签名钥匙换了，也认得出这一条原样叫醒
        except ValueError as e: br.log.warning("grant wake %s: %s", gid, e)
    return msg


def send_now(me, req):
    """tasks.py send 当场送（任务、主控那一轮）：按来访进程认身份，不带主人身份；投给任务的按留言进收件箱。
    reply_op：内部标记，tasks.py reply 走这条时传 True；不进 ops.check 的请求字段，只在确认送达后由 delivery 记 reply_sent。"""
    if not me: return {"err": T('认不出调用方：命令行只在任务或聊天会话里用，环境变量不算数。')}
    reply_op = bool(req.get("reply_op"))
    r0 = {k: v for k, v in req.items() if k not in ("op", "reply_op")}
    e = tasks.ops.check("send", r0)
    if e: return {"err": e}
    if me.get("type") in ("task", "schedule"):
        try:
            if reply_op:
                t = tasks.load(int(me["task"]))
                if not t or t.get("status") != "running": raise ValueError(T('任务不在跑：交回、提问、进展、交接、投递只在任务自己的这一轮里用'))
                text = str(r0.get("text") or "").strip()
                if not text: raise ValueError(T('要说的话是空的：从标准输入交，或写 --text'))
                to = tasks._to_ok(t, r0.get("to", ""))
                return {"ok": tasks.dl.submit(tasks._me(), dict(tasks.dl.task_sender(tasks._me(), t), owner=False), to or r0.get("to", ""), r0.get("kind", ""), text, None, None,
                                               {"via": "cli", "reply_op": True, **({"idem": "ob-" + r0["rid"]} if r0.get("rid") else {})})}
            return {"ok": tasks.task_op(tasks.load(int(me["task"])), "send", r0)}
        except ValueError as x: return {"err": str(x)}
    if not str(r0.get("text") or "").strip(): return {"err": T('要说的话是空的：从标准输入交，或写 --text')}
    rp = r0.get("reply")
    try: return {"ok": tasks.dl.submit(tasks._me(), me, str(r0.get("to") or ""), str(r0.get("kind") or ""), str(r0.get("text") or ""), None,
                                       None if rp is None else rp in (True, "是"), {"via": "cli", **({"reply_op": True} if reply_op else {})})}
    except ValueError as x: return {"err": str(x)}


TASK_CMDS = ("member", "line", "trigger", "project", "dispatch", "instruct", "plan", "board", "task", "skillhub", "need", "tree", "history", "fetch", "chatlog", "secret", "merge")   # 成员的任务能交的办事命令（5.0 S4）；history 看自己名下的任务历史
READ_DO = {"member": ("list", "show", "templates"), "line": ("list",), "trigger": ("list",), "project": ("list", "show")}


def member_ev(m, t, idem=""):
    """成员派活用的合成消息：不是主人（is_owner 假），by_member 只有 task_cmd 校验过才带。发起人从父任务链继承，只由服务写。"""
    o = tasks.origin_place(t.get("origin"), t)
    return {"channel": o.get("channel") or br.channels.owner_default(), "chat_id": o.get("chat_id", ""), "chat_type": o["chat_type"],
            "message_id": o.get("message_id", ""), "sender_id": "member:" + m["name"], "sender_name": tasks.members.display(m), "proj": m.get("project") or "",
            "by_member": m["name"], "by_task": t["id"], "idem": idem, "thread_id": o.get("thread_id"), "root_id": o.get("root_id"), "hop": 0,
            "initiator": tasks.inherited_initiator(t)}


def member_instruct(m, t, req, rid=""):
    """成员给任务下指令：只能指挥自己和下级的任务（含自己派出去的）。署成员的名，不带主人身份；不能发版、加预算、放开验收。返回 {"ok"|"err"}。"""
    tk, M, shown = tasks._me(), tasks.members, tasks.members.display(m)   # m 的键用来认任务、记日志；给人看的写名字
    for k, w in (("release", T('发版要主人点头，成员不能写 --release')), ("budget", T('预算只有主人和有权定的上级能加，成员不能写 --budget')), ("unlock-accept", T('放开验收测试只有主人能定'))):
        if req.get(k): return {"err": w}
    e = br.rec_check(dict(req, op="instruct"))
    if e: return {"err": e}
    mine = set(M.subtree(tk, m["name"])) | {m["name"]}
    pool = [x for x in tasks.all_tasks() if x["id"] != t["id"] and (x.get("member") in mine or (x.get("requester") or {}).get("member") == m["name"])]
    x, cands = tasks.resolve(str(req.get("task") or ""), pool)
    if not x: return {"err": (br.ambiguous(req.get("task"), cands) if len(cands) > 1 else T('{0} 不是你和你的下级的任务（只能指挥自己和下级的任务）', req.get('task'))) + T('，没转')}
    body = team.rec_body(dict(req, op="instruct"))
    n, tid = tasks.ref(x), x["id"]
    why = tasks.steer_block(x, body, br.RELAY_MAX)
    if why and getattr(why, "code", "") == "cap":   # 结构化原因码：翻译过的文字不当机器值用
        if x["status"] == "done" and x.get("plan"): br.judge_unmet(x, shown, T('还要它接着做，自动追加到上限了：') + br.short(body, 150))   # 做完的方案任务没人能再推它：不算做成，下游别往下走
        if x.get("cap_told") != tid * 1000 + len(tasks.events(tid)):   # 没人能再自动推它了：马上告诉派活人，不闷在运行记录里
            tasks.update(tid, _touch=False, cap_told=tid * 1000 + len(tasks.events(tid)))
            try: br.task_say(x, T('{0} 自动追加到上限 {1} 次，停在这里等你定：{2}\n{3}想让它做：{4}\n同意就回 {5}{6} 继续{7}，或直接说怎么做。', n, br.RELAY_MAX, x['title'], shown, br.short(body, 200), br.BT, n, br.BT), f"t{tid}cap{len(tasks.events(tid))}")
            except Exception: br.log.exception("cap notice failed")
    if why: return {"err": why}
    if x["status"] == "done" and x.get("draft") and x.get("redone") and not br.NOT_REDO.search(body):
        return {"err": T('{0} 写了“交付: 看方向”，已经退过一次，不再磨：现在的样子用 {1} send --to 主控 --kind 完成 交给主人挑，毛病照实写。没转', n, br.TASKS_CMD)}
    if rid: key = f"mi{t['id']}:{rid}:{tid}"   # 发件箱重送同一个请求号：只转一次
    else:
        with br.lock:
            k = (tasks.load(t["id"]).get("instruct_n") or 0) + 1; tasks.update(t["id"], _touch=False, instruct_n=k)
        key = f"mi{t['id']}:n{k}:{tid}"
    if tasks.inbox_seen(tid, key): return {"ok": T('这条已经转给 {0} 了，不重复转。', n)}
    bump = {}
    if x["status"] == "done" and not br.NOT_REDO.search(body):   # 做完的任务被叫回去重做：和主控转的指令一样记返工次数，连着退回两次自动升档
        bump["redone"] = (x.get("redone") or 0) + 1
        if bump["redone"] >= 2 and (x.get("auto_model") or x.get("auto_up")) and tasks.next_tier(x) and not x.get("agent"): bump["bump"] = T('上级看过结果退回 {0} 次', bump['redone'])
    again = team.opened_on(tk, x, tasks.all_tasks()) if x["status"] == "done" else []
    tasks.inbox_add(tid, shown, False, body, upper=True, idem=key, cls=tasks.INSTRUCTION_CLS)
    tasks.update(tid, auto_follow=x.get("auto_follow", 0) + tasks.counts(x), hop=max(x.get("hop") or 0, (t.get("hop") or 0) + 1), **bump, **({} if x["status"] in ("running", "approved") else {"status": "approved"}))
    for y in again: tasks.event(y["id"], "nudge", T('它依赖的 {0} 又叫回去接着干了，它已经{1}。停在提问的要它等，用 {2} task --do 改依赖 或 --do 挂起；在跑的先看有没有受影响。', n, T('在跑') if y['status'] == 'running' else T('停在提问'), br.TASKS_CMD))
    tasks.decide(T('成员下指令'), task=n, by=m["name"], why=str(body)[:200])
    return {"ok": T('转给 {0} 了（署 {1}，不带{2}的身份）。', n, shown, br.OWNER_NAME)}


MEMBER_CTL = ("取消任务", "挂起", "恢复", tasks.REDO_DO)   # 成员只能处置下级的任务：取消、挂起、恢复、重做（MR2 2.13）；换人、改验证、换模型、改依赖、处置（超时）、预算、验收都不行


def member_task_ctl(m, t, req):
    """成员处置下级的任务（task --do 取消任务|挂起|恢复|重做）：只对自己子树里成员的任务，不含自己和同级、上级、别的项目的。取消不替它给派活人发话（它的上级就是你）。返回 {"ok"|"err"}。"""
    tk, M, shown = tasks._me(), tasks.members, tasks.members.display(m)
    what = req.get("do")
    if what not in MEMBER_CTL: return {"err": T('成员的任务里 task 只能用 {0}；{1} 要主控或{2}定', T('、').join(MEMBER_CTL), what, br.OWNER_NAME)}
    pool = [x for x in tasks.all_tasks() if x["id"] != t["id"] and x.get("member") and M.in_scope(tk, m["name"], x["member"])]
    x, cands = tasks.resolve(str(req.get("task") or ""), pool)
    if not x: return {"err": (br.ambiguous(req.get("task"), cands) if len(cands) > 1 else T('{0} 不是你下级的任务（只能处置自己下级的任务，同级、上级和别的项目的不行）', req.get('task'))) + T('，没办')}
    arg, why = str(req.get("arg") or "").strip(), str(req.get("why") or "").strip()
    e = {"取消任务": br.ctl_cancel, "挂起": br.ctl_hold, "恢复": br.ctl_resume, tasks.REDO_DO: br.ctl_redo}[what](x, arg, why, shown, False)
    if e: return {"err": T('{0}：{1}，没办', tasks.ref(x), e)}
    if what == tasks.REDO_DO:   # 重做不经过模型：新节点已经排上，把它的编号告诉成员
        new = tasks.load(tasks.load(x["id"]).get("superseded_by") or 0) or {}
        return {"ok": tasks.tr("tree.redo.done", ref=tasks.ref(x), new=tasks.ref(new)) + tasks.redo_tier_note(new)} if new else {"err": tasks.tr("tree.redo.active", ref=tasks.ref(x))}
    tasks.decide(what, task=tasks.ref(x), why=f"{shown}：{arg} {why}".strip()[:300])
    return {"ok": T('{0} {1}办好了（{2} 定的）。', tasks.ref(x), what, shown)}


def fetch_now(me, req):
    """tasks.py fetch（#284）：任务要项目外仓库。同平台同组织直接取；主人给这个项目“总是允许”过的组织也直接取；
    否则发权限请求（认得出组织的带“总是允许”，绑项目和组织路径），批了由执行器取。"""
    req = {k: v for k, v in req.items() if k != "op"}
    e = tasks.ops.check("fetch", req)
    if e: return {"err": e}
    if not me or me.get("type") not in ("task", "schedule") or not str(me.get("task") or "").isdigit(): return {"err": tasks.tr("fetch.unknown_caller")}
    t = tasks.load(int(me["task"]))
    if not t or t.get("status") != "running": return {"err": T('任务不在跑：只有在跑的任务能用这条命令。')}
    try:
        spec, direct, msg = tasks.fetch_direct(t, req)
        if direct: return {"ok": msg}
    except ValueError as x: return {"err": str(x)}
    P = tasks._mod("perms")
    subject, key = tasks.fetch_perm_scope(t, spec)   # 范围由服务按任务归属和地址算，请求里带不进来；认不出组织时主体是空的，只能批一次
    title = tasks.tr("fetch.perm_title", ref=tasks.ref(t), repo=spec["input"])
    try:
        st, pid = P.ask(tasks._me(), "项目外权限", title, tasks.fetch_perm_lines(t, spec, subject, key),
                        {"type": "fetchrepo", "ref": tasks.ref(t), "spec": spec}, subject=subject, key=key,
                        to={"task": t["id"]}, by=tasks.ref(t))
    except Exception as x:
        return {"err": str(x)}
    if st == "auto":
        try:   # 这个项目“总是允许”过这个组织：当场取，和同组织直接取一样
            got, _direct = tasks.fetch_spec(t, req, resolve=True)
            return {"ok": tasks.fetch_execute(t, got)}
        except ValueError as x: return {"err": str(x)}
    x = P.get(tasks._me(), pid) if st == "pending" else None
    if st != "pending" or not x or not br.perm_send(x):
        if x:
            with P._lock(tasks._me()):
                d = P.load(tasks._me())
                for y in d["reqs"]:
                    if y["id"] == pid: y["status"] = "denied"; y["result"] = T('没发到主人')
                P.save(tasks._me(), d)
        return {"err": tasks.tr("fetch.unsent")}
    return {"ok": tasks.tr("fetch.pending", pid=pid)}


def merge_now(me, m, t, req, rid=""):
    """成员任务里申请合并（tasks.py merge）：参数键归一化连字符写法（--delete-branch → delete_branch）后交给合并核心，按任务身份走审批通道。"""
    mreq = {k.replace("-", "_"): v for k, v in (req or {}).items() if k != "op"}
    return tasks.merge_pr.request_from_task(tasks._me(), m, t, mreq, rid=rid, run=tasks._fetch_gh_run,
                                            send_perm=br.perm_send, supersede_notify=br.perm_supersede_notify)


def task_cmd(me, op, req):
    """成员的任务交来的 member、line、trigger、project、dispatch、instruct、plan、board（5.0）：认人看任务记录里的成员，不看请求；当场办，不进收件格。
    看（list、show）在岗成员都行；写要是项目主负责人或名下有线的成员。返回 {"ok": 文字} 或 {"err": 文字}。"""
    tk, M = tasks._me(), tasks.members
    t = tasks.load(int(me["task"])) if me and me.get("task") else None
    if not t or t.get("status") != "running": return {"err": T('任务不在跑：只有在跑的任务能用这条命令。')}
    if t.get("schedule") and not t.get("scope_member") and op in ("member", "line", "trigger", "project"):
        do = str(req.get("do") or "").strip()
        readonly = ((op == "member" and do in ("", "list", "show", "templates")) or (op in ("line", "trigger") and do in ("", "list"))
                    or (op == "project" and do in ("", "list", "show")))
        if not readonly:
            return {"err": tasks.tr("schedule.unowned.member_write", op=op)}
    m = M.of_task(tk, t)
    if op == "skillhub":
        req = {k: v for k, v in req.items() if k != "op"}
        e = tasks.ops.check(op, dict(req))
        if e: return {"err": e}
        w = tasks.skillhub.wire(tk, req, {"write": False, "caller": (m or {}).get("name") or me.get("ref") or "task"})
        try: wo = json.loads(w)
        except ValueError: wo = {}
        if isinstance(wo, dict) and not wo.get("ok"): return {"err": str(wo.get("error") or "skillhub operation failed")}
        return {"wire": w}
    if op == "grant": return br.grant_now(0, me, req)   # 沙箱里的任务经发件箱来：服务进程里按任务号认人，申请和分页读走同一张表
    if op == "fetch": return br.fetch_now(me, req)   # 任何在跑的任务都能取项目外仓库；同组织判断和批准都在 fetch_now 里
    if op == "chatlog": return br.chat_log(me, req)   # 任何在跑的任务都能读自己来源会话的近期消息；会话只认任务记录里的来源，请求里没有能指到别处的参数
    if not m or m.get("status") != "active": return {"err": T('这个任务不属于在岗的成员，不能用 {0}：member、line、dispatch 这些只给成员的任务（项目主负责人、名下有线的成员）。', op)}
    shown = M.display(m)   # 给人看的写名字；认团队、记创建者身份用键（caller、member）
    req = {k: v for k, v in req.items() if k != "op"}
    e = tasks.ops.check(op, dict(req))   # 套接字、发件箱两条路都在这里查字段
    if e: return {"err": e}
    rid = ((me.get("outbox_envelope") or {}) if isinstance(me, dict) else {}).get("rid") or ""
    if op == "merge": return br.merge_now(me, m, t, req, rid=rid)
    if op == "secret":
        do = str(req.get("do") or "")
        own = str(m.get("project") or "")
        own_proj = tk.psecrets.resolve_project(tk, own) if own else ""
        requested = str(req.get("project") or own)
        resolved_proj = tk.psecrets.resolve_project(tk, requested) if requested else own_proj
        if resolved_proj != own_proj:
            return {"err": tk.tr("psecret.ask.lead_only", project=resolved_proj or own_proj)}
        if do == "list":
            try: return {"ok": tk.psecrets.list_text(tk, resolved_proj)}
            except tk.psecrets.SecretStoreError as e: return {"err": str(e)}
        if not (M.is_lead(tk, m) and resolved_proj == own_proj):
            return {"err": tk.tr("psecret.ask.lead_only", project=resolved_proj or own_proj)}
        name = str(req.get("name") or "").strip()
        purpose = str(req.get("why") or "").strip()
        if not name or not purpose: return {"err": tk.tr("psecret.ask.why_required")}
        secret_names = set()
        if tk.platforms:
            for cls in tk.platforms.PLATFORMS.values():
                sn = getattr(cls, "secret_name", "") or ""
                if sn: secret_names.add(sn)
        if tk._mod("grants").SECRET_NAME.search(name) or name in secret_names:
            return {"err": tk.tr("psecret.ask.never", name=name)}
        try: rows = tk.psecrets.list_meta(tk, resolved_proj)
        except tk.psecrets.SecretStoreError as e: return {"err": str(e)}
        row = next((x for x in rows if x.get("name") == name), None)
        if row:
            body = tk.tr("psecret.ask.body_replace", project=resolved_proj, who=shown, name=name, fp=row.get("fp", ""), purpose=purpose)
        else:
            body = tk.tr("psecret.ask.body", project=resolved_proj, who=shown, name=name, purpose=purpose)
        title = tk.tr("psecret.ask.title", project=resolved_proj, name=name)
        P = tasks._mod("perms")
        st, pid = P.ask(tk, "改配置", title, [body],
                        {"type": "psecret", "ref": f"{resolved_proj}/{name}",
                         "spec": {"project": resolved_proj, "name": name, "purpose": purpose, "who": shown, "task": t["id"]}},
                        subject="", can_always=False, to={"task": t["id"]}, by=shown)
        return {"ok": tk.tr("psecret.ask.sent", project=resolved_proj, name=name, pid=pid)}
    if op in ("need", "tree"):
        do = str(req.get("do") or "brief")
        read_op = op == "tree" or do in ("brief", "show", "list-adds", "")
        if op == "need" and do in ("close", "void"):   # 作废主人原话只有主人能办；移动上级也能办，但只能动自己所在的那件根（下面一句）
            return {"err": tasks.tr("tree.owner_only", owner=br.OWNER_NAME)}
        if op == "need" and do == "move":
            lead = M.lead_of(tk, m.get("project") or "", m.get("repo") or "")
            allow = bool(lead and lead.get("name") == m.get("name"))   # 移动原话只有主人或该项目主负责人能办；成员越权挪到别人的根会扩散上下文
            dst = str(req.get("to") or "")
            if allow and dst != "new":
                target, _cands = tasks.resolve(dst, tasks.all_tasks())
                allow = bool(target and tasks.is_need_root(target) and any(x.get("member") == m.get("name") for x in tasks.all_tasks() if (x.get("tree") or {}).get("root") == target["id"]))   # 挪进已有的根：那件的执行也归它负责；否则只有主人能跨根并线
            if not allow: return {"err": tasks.tr("tree.owner_only", owner=br.OWNER_NAME)}
        cur = tasks.root_task(t)
        vpool, vby, nf, ef, speaker, allp, allby = tasks.task_need_scope(t)
        root, root_err = tasks.tree_target(str(req.get("task") or ""), t, pool=vpool, by_id=vby)
        if root is not None and root.get("id") not in vby: return {"err": tasks.tr("task.not_visible")}
        if not read_op:
            if not root: return {"err": root_err}
            if cur and root.get("id") != cur.get("id"): return {"err": tasks.tr("tree.need.not_root", ref=tasks.ref(root))}
            if not tasks.task_caller_can_steer(t, root, speaker, pool=allp, by_id=allby):
                return {"err": tasks.tr("task.not_visible")}
            if op == "need" and do == "move":
                dst = str(req.get("to") or "").strip()
                if dst and dst != "new":
                    target, _cands = tasks.resolve(dst, vpool)
                    if not target or not tasks.is_need_root(target) or not tasks.task_caller_can_steer(t, target, speaker, pool=allp, by_id=allby):
                        return {"err": tasks.tr("task.not_visible")}
        fn = tasks.need_command if op == "need" else tasks.tree_command
        ok, msg = fn(req, t, pool=vpool, by_id=vby, node_filter=nf, entry_filter=ef,
                     **(dict(speaker=speaker) if op == "need" else {}))
        return {"ok": msg} if ok else {"err": msg, "usage": isinstance(msg, tasks.Usage)}
    if (req.get("do") or "list") in READ_DO.get(op, ()):
        ok, msg = M.command(tk, op, req, {"by": shown, "project": m.get("project") or "", "write": False, "caller": m["name"]})
        return {"ok": msg} if ok else {"err": msg}
    if op == "history": return tasks.history_wire(tk, m["name"], req)   # 自己名下的任务历史：在岗成员都能看，不用带团队
    op_labels = dict((('member', T('建、改成员')), ('line', T('开、收线')), ('trigger', T('挂、停触发器')), ('dispatch', '派活'), ('instruct', T('给任务下指令')), ('plan', T('登记方案')), ('board', T('更新看板')), ('project', T('改项目')), ('task', T('处置下级的任务'))))   # 操作名到给人看的说法；键是操作机器名不是成员引用
    target = M.by_name(tk, req.get("name")) if op == "member" and req.get("do") == "set" else None
    self_perm_apply = bool(target and target.get("name") == m.get("name") and not (set(req) - {"do", "name", "why", *M.WIDEN_KINDS}))
    if not M.can_lead(tk, m) and not self_perm_apply: return {"err": T('{0} 不是项目 {1} 的主负责人，名下也没有线：不能{2}。先让上级给你一条线，或让{3}指定你做主负责人。', shown, m.get('project'), op_labels.get(op, op), br.OWNER_NAME)}
    try:
        if op in ("member", "line", "trigger", "project"):
            ctx = {"by": shown, "project": m.get("project") or "", "write": True, "caller": m["name"], "notify": lambda txt: None,
                   "creator": {"owner": False, "private": False, "name": shown, "origin": t.get("origin") or {}}, "task": t["id"]}
            ok, msg = M.command(tk, op, req, ctx)
            meta = ctx.pop("_receipt", {})
            return {"ok": msg, **meta} if ok else {"err": msg}
        if op == "instruct": return br.member_instruct(m, t, req, rid=rid)
        if op == "task": return br.member_task_ctl(m, t, req)
        if op == "board":
            if not str(req.get("text") or "").strip(): return {"err": T('看板的话是空的')}
            team.note(m["project"], str(req["text"]).split("\n")[0]); return {"ok": T('{0} 的看板更新了。', m['project'])}
        proj = m.get("project") or ""
        if op == "plan":
            e = br.rec_check(dict(req, op="plan"))
            if e: return {"err": e}
            a, b = team.rec_block(dict(req, op="plan"))
            e = team.register_plan(tk, proj, a, b, br.TEAM)
            return {"err": e} if e else {"ok": T('方案“{0}”登记好了：', a) + T('、').join((team.plan_of(proj, a) or {}).get("items") or []) + ("" if team.gate_conf(tk, proj, br.TEAM) else T('（这个项目没设派活闸门，派活不要求先有方案）'))}
        if op == "dispatch":
            e = br.rec_check(dict(req, op="dispatch"))
            if e: return {"err": e}
            d = tasks.directive_of(dict(req, repo=req.get("repo") or m["repo"], op="dispatch"))
            repo, err = tasks.check_repo(d["repo"])
            if err: return {"err": f"“{d['title']}”{err}"}
            if M.is_lead(tk, m):
                allowed = {proj, M.container_of_name(tk, proj), M.container_of_repo(tk, m.get("repo") or "")}   # 主负责人可以在自己项目的任何仓库派活：项目按自己仓库的归属容器算（组织项目名可能还是合并前的旧短名）
                if M.proj_of(tk, repo) not in allowed: return {"err": T('“{0}”的仓库不是 {1} 这个项目的：成员只在自己的项目里派活', d['title'], proj)}
            elif os.path.realpath(os.path.expanduser(repo)) != os.path.realpath(os.path.expanduser(m.get("repo") or "")):
                return {"err": tasks.tr("dispatch.plain_member_own_repo", title=d['title'])}
            for k, w in (("budget", T('不能自己定预算，按默认检查点')), ("forced", T('不能指定模型：模型是主人才能定的')), ("review_ok", T('--review-again 成员派活不能带')), ("release", T('--now 只有主人能用'))):
                if d.get(k): return {"err": f"“{d['title']}”{w}"}
            if team.LIVE_RELEASE.search(d["title"]): return {"err": T('“{0}”是正式发布，要{1}点头，成员派不了', d['title'], br.OWNER_NAME)}
            with br.lock:
                n = (tasks.load(t["id"]).get("dispatch_n") or 0) + 1
                tasks.update(t["id"], _touch=False, dispatch_n=n)
            ev = br.member_ev(m, t, f"ob{t['id']}-{rid}" if rid else f"mt{t['id']}:{n}")
            cur_root = tasks.root_task(t)
            if cur_root and tasks.is_need_root(cur_root) and not cur_root.get("title"):
                return {"err": tasks.tr("tree.dispatch.goal_missing")}
            bad = br.dispatch_block(ev, d)
            if bad: return {"err": bad}
            txt = br.dispatch_one(ev, d, to_owner=False)   # 回给主控的回执：点名让主人来定，不对主人说“你”。先判类型再 strip：str 子类的 strip 返回的是 str，子类标记会掉
            return {"err": txt.text.strip().strip("（）()。"), "reason": txt.reason} if isinstance(txt, br.FailText) else {"ok": txt.strip()}
    except ValueError as x:
        br.log.exception("task_cmd %s refused", op)
        if str(x): return {"err": str(x)}
        return {"err": T('出错了（{0}）', type(x).__name__)}
    except Exception as x:
        br.log.exception("task_cmd %s failed", op)
        return {"err": T('出错了（{0}）', type(x).__name__)}
    return {"err": T('不认识 {0}', op)}


def ident_serve(conn, probe=None):
    try:
        conn.settimeout(10)
        pid, buf = br.peer_pid(conn), b""
        while not buf.endswith(b"\n") and len(buf) < 1 << 20:
            x = conn.recv(65536)
            if not x: break
            buf += x
        if len(buf) >= 1 << 20 and not buf.endswith(b"\n"):   # 超过 1 MB 还没完：读掉剩下的（最多再读 16 MB，免得对方一直堵着写）再退回，不拿半截去解析
            left = 16 << 20
            while left > 0 and not x.endswith(b"\n"):
                x = conn.recv(65536)
                if not x: break
                left -= len(x)
            return br.ident_reply(conn, {"err": T('这条请求太长（超过 1 MB），没办。长内容先写进文件，正文里给路径。')})
        req = json.loads(buf.decode() or "{}")
        if not isinstance(req, dict): return br.ident_reply(conn, {"err": T('请求要是 JSON 对象（一条命令一个对象），交来的不是对象，没办。')})
        me = br.ident_of(pid, probe) if pid and req.get("op") != "upgrade" else None   # upgrade 在 upgrade_local 里判，免得同一条连接多等一遍 systemctl
        need_own = req.get("op") == "need" and not any(req.get(k) for k in ("task", "do", "entry"))
        me_done = br.ident_of(pid, probe, allow_done=True) if need_own and pid and not me else None
        if req.get("op") == "whoami": out = {"sender": me}
        elif req.get("op") == "do":
            ok, msg = br.box_put(pid, str(req.get("text") or ""))
            out = {"ok": msg} if ok else {"err": msg}
        elif req.get("op") in ("handback", "ask", "progress"):   # 任务的交回、提问、进展：按任务单元认是哪个任务
            if not me or me.get("type") not in ("task", "schedule"): out = {"err": T('认不出调用方：tasks.py {0} 只在任务里用。', req.get('op'))}
            else:
                try: out = {"ok": tasks.task_op(tasks.load(int(me["task"])), req["op"], {k: v for k, v in req.items() if k != "op"})}
                except ValueError as e: out = {"err": str(e)}
        elif req.get("op") == "quiet":
            ok, msg = br.box_quiet(pid, probe)
            out = {"ok": msg} if ok else {"err": msg}
        elif req.get("op") == "reply":
            if pid and br.box_of(pid, probe):   # 主控收件格：100% 保持原样
                ok, msg = br.box_reply(pid, str(req.get("text") or ""), probe)
                out = {"ok": msg} if ok else {"err": msg}
            elif me and me.get("type") in ("task", "schedule"):   # 成员任务：按完成直交上级，不传 rid
                text = str(req.get("text") or "").strip()
                if not text: out = {"err": T('要说的话是空的：从标准输入交，或写 --text')}
                else:
                    out = br.send_now(me, {"to": "上级", "kind": "完成", "text": text, "reply_op": True})
            else:
                ok, msg = br.box_reply(pid, str(req.get("text") or ""), probe)
                out = {"ok": msg} if ok else {"err": msg}
        elif req.get("op") == "grant": out = br.grant_now(pid, me, req, probe)
        elif req.get("op") == "upgrade":
            if not probe or probe.get("pid") != pid: probe = br.upgrade_probe(pid)
            out = br.upgrade_local(pid, probe.get("me"), probe=probe, conn=conn)   # 本机命令行入口：属主、非沙箱在 upgrade_local 里核；证据用 accept 当场那份
        elif need_own and me_done and me_done.get("type") in ("task", "schedule"):   # 已收尾任务仍登记在服务里：只放行读自己原件包，别的照旧不认
            t = tasks.load(int(me_done["task"]))
            out = {"ok": tasks.need_file_text(t)} if (t and t.get("scope") and os.path.isfile(os.path.join(tasks.tdir(t["id"]), "need.txt"))) else {"err": tasks.tr("tree.cmd.not_running")}
        elif req.get("op") in TASK_CMDS and me and me.get("type") in ("task", "schedule") and not (br.box_of(pid, probe) if pid else None):   # 5.0：成员的任务办 member、dispatch 这些
            e = tasks.ops.check(req["op"], {k: v for k, v in req.items() if k != "op"})
            out = {"err": e} if e else br.task_cmd(me, req["op"], req)
        elif req.get("op") == "history": out = {"err": tasks.tr("history.only_member_task")}   # 不在成员的任务里：认不出是谁名下的
        elif req.get("op") == "cleanup" and me and me.get("type") in ("task", "schedule") and not (br.box_of(pid, probe) if pid else None):   # 后台任务子进程调 cleanup：按任务自身的可见发起人 can_steer 判
            try: out = {"ok": tasks.task_op(tasks.load(int(me["task"])), "cleanup", {k: v for k, v in req.items() if k != "op"})}
            except ValueError as e: out = {"err": str(e)}
        elif req.get("op") in tasks.ops.NOW:
            out = br.box_now(pid, req["op"], req, probe)
        elif req.get("op") == "svc":   # tasks.py act / mr：主人私聊那一轮按主人身份办，别的照老规矩
            line = str(req.get("line") or "")
            out = br.box_now(pid, line.split(" ", 1)[0], {"line": line}, probe) if line.split(" ", 1)[0] in ("act", "mr") else {"err": T('不认识的请求')}
        elif req.get("op") == "handover" and not (br.box_of(pid, probe) if pid else None):   # 任务写交接：按任务单元认是哪个任务
            if not me or me.get("type") not in ("task", "schedule"): out = {"err": T('认不出调用方：tasks.py handover 只在任务里用。')}
            else:
                try: out = {"ok": tasks.task_op(tasks.load(int(me["task"])), "handover", {k: v for k, v in req.items() if k != "op"})}
                except ValueError as e: out = {"err": str(e)}
        elif req.get("op") == "send":
            tok = br.box_of(pid, probe) if pid else None
            if tok:   # 主控那一轮当场送：占掉这次的名额，免得留给子代理
                with br.BOX_LOCK:
                    if br.BOXES.get(tok): br._use_slot(br.BOXES[tok])
            out = br.send_now(me, req)
        elif req.get("op") == "batch" and me and me.get("type") in ("task", "schedule") and not (br.box_of(pid, probe) if pid else None):   # 5.0：成员的任务一次交几条办事命令，一条一条办，遇到办不成的就停
            try: recs = json.loads(req.get("text") or "")
            except ValueError as e: recs = None; out = {"err": T('标准输入不是 JSON：{0}', e)}
            if recs is not None and not (isinstance(recs, list) and all(isinstance(x, dict) for x in recs)): recs = None; out = {"err": T('标准输入要是 JSON 数组，每项一个对象')}
            if recs is not None:
                oks = []
                for r in recs:
                    op = str(r.get("op") or "")
                    x = br.task_cmd(me, op, {k: v for k, v in r.items() if k != "op"}) if op in TASK_CMDS else {"err": T('批里的 {0} 成员的任务不能用（能用的：{1}）', op or T('空'), T('、').join(TASK_CMDS))}
                    if "err" in x: out = {"err": T('第 {0} 条 {1}：{2}', len(oks) + 1, op, x['err']) + (T('（前 {0} 条已办）', len(oks)) if oks else "")}; break
                    oks.append(x.get("ok") or x.get("wire") or "")
                else: out = {"ok": T('；').join(oks)}
        elif req.get("op") in tasks.ops.BOX or req.get("op") == "batch":
            if req.get("op") == "batch":
                try: recs = json.loads(req.get("text") or "")
                except ValueError as e: recs = None; out = {"err": T('标准输入不是 JSON：{0}', e)}
                if recs is not None and not (isinstance(recs, list) and all(isinstance(x, dict) for x in recs)): recs = None; out = {"err": T('标准输入要是 JSON 数组，每项一个对象')}
            else: recs = [{k: v for k, v in req.items()}]
            if recs is not None:
                ok, msg = br.box_rec(pid, recs, probe)
                out = {"ok": msg} if ok else {"err": msg}
        else: out = {"err": T('不认识的请求')}
        try:
            conn.sendall((json.dumps(out, ensure_ascii=False) + "\n").encode())
        except (BrokenPipeError, ConnectionResetError):
            br.log.debug("ident reply failed: peer disconnected")
    except Exception as x:
        if isinstance(x, (BrokenPipeError, ConnectionResetError)):
            br.log.debug("ident request failed: peer disconnected")
        else:
            br.log.exception("ident request failed")
        br.ident_reply(conn, {"err": T('服务办这条时出错：{0}', " ".join(str(x).split())[:200] or type(x).__name__)})   # 调用栈只进日志；命令行拿到的是一句原因，不说成“服务没在跑”
    finally: conn.close()


def ident_reply(conn, out):
    """回一行 JSON 给命令行；对方已经走了（发不出去）只记日志，这一条到此为止。"""
    try: conn.sendall((json.dumps(out, ensure_ascii=False) + "\n").encode())
    except (BrokenPipeError, ConnectionResetError): br.log.debug("ident reply failed: peer disconnected")
    except OSError: br.log.exception("ident reply failed")


def _ident_link(path):
    """连一次身份套接字：返回 (连不连得上, 对端进程号)。连不上或读不出对端时进程号是 None。"""
    if not hasattr(socket, "AF_UNIX") or not os.path.exists(path): return False, None
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        c.settimeout(1)
        if c.connect_ex(path) != 0: return False, None   # connect_ex 把“连不上”作为结果交回来：那就是可清的旧套接字，不是要吞掉的异常
        return True, br.peer_pid(c)
    finally:
        c.close()


def ident_connects(path=None):
    """这个身份套接字现在连不连得上：连得上说明同实例的服务在跑，不能删它；连不上或没有才算可清的旧文件。"""
    return _ident_link(path or tasks.SOCK)[0]


def _ident_home(path):
    """本进程里这条身份套接字的登记：模块按实例重载后也找得到上一份监听；锁借用身份登记那把，不再开新锁。"""
    key = "yb_ident_sock:" + os.path.realpath(path)
    m = types.ModuleType(key)
    m.lock = br.GRANTS_LOCK
    m.sock = None
    return sys.modules.setdefault(key, m)


class _IdentSocket(socket.socket):
    """身份监听：同进程重启会先收掉它，测试和收尾随后再停一次也不能报错。"""

    def shutdown(self, how):
        if self.fileno() >= 0: return super().shutdown(how)


def _ident_close(srv):
    if sys.platform.startswith("linux") and srv.fileno() >= 0:
        try: srv.shutdown(socket.SHUT_RDWR)   # 只 close 叫不醒阻塞在 accept 里的线程
        except OSError as x: br.log.debug("identity socket shutdown before close failed: %s", x)
    srv.close()


def ident_start():
    """开身份套接字（state/ident.sock，只给本用户）。另一个进程的服务连得上时拒绝并保留它的套接字；本进程里那份先收掉再起。返回监听的 socket，测试里关掉它就停。"""
    path = tasks.SOCK
    os.makedirs(os.path.dirname(path), exist_ok=True)
    home = _ident_home(path)
    with home.lock:
        connected, pid = _ident_link(path)
        old = home.sock() if home.sock else None
        if connected and (pid != os.getpid() or old is None): raise RuntimeError(tasks.tr("bridge.cli_already_running"))
        if old is not None: _ident_close(old)
        home.sock = None
        try: os.unlink(path)
        except FileNotFoundError: pass
        srv = _IdentSocket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try: srv.bind(path)
        finally: os.umask(old_umask)
        srv.listen(32)
        home.sock = weakref.ref(srv)
    def loop():
        while True:
            try: c, _ = srv.accept()
            except OSError: return
            probe = br.upgrade_probe_conn(c)   # 先留证据再交给线程：客户端发完即退时，读请求那一刻 /proc 可能已经没了
            br.threading.Thread(target=br.ident_serve, args=(c, probe), daemon=True).start()
    br.threading.Thread(target=loop, daemon=True).start()
    return srv
