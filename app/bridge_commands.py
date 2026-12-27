"""人发的命令和派活：/tasks、/task、/status、/model、/help 这些，派活建任务、审批、停工复工。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字。owner_origin（主人私聊作为回报去处的来源，bridge 交给 tasks.HOME）、drop_tell_owner（来源会话发不出去时丢弃前转主人私聊）也在其中
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import contextlib, hashlib, json, os, re, shlex, time

br: object   # bridge.py 加载本模块前放进来
acts, dm, retro, sch, tasks, team, updates, upg = br.acts, br.dm, br.retro, br.sch, br.tasks, br.team, br.updates, br.upg   # bridge 里一次绑好、不再换的模块

BACK_CLAUDE = T('智能体换回 Claude。')   # 有 Claude 时 /model 的回执逐字不变；别家回执走 i18n 的动态缺省文案

__all__ = ["plain", "mention", "owner_ref", "owner_as", "owner_refusal", "internal_error", "rules_refusal", "owner_origin", "drop_tell_owner", "task_say", "owner_dm", "owner_channel", "owner_post", "same_chat", "group_task_visible", "group_visible_task", "speaker_actor", "visible_pool", "group_seen_pool", "command_resolve_pool", "group_read_denied", "group_ref_denied", "group_entry_visible", "group_tree_text", "group_handed_line", "in_group", "can_see", "initiator_can_see", "can_steer", "mins", "short", "age_text", "started", "task_line", "chat_line", "age_ago", "tasks_text", "status_text", "feishu_multibot_warnings", "project_conflict_lines", "need_list", "need_text", "member_facts", "members_facts", "members_text", "projects_facts", "projects_text", "ambiguous", "display_path", "find_task", "not_found", "diff_text", "task_detail", "fold_detail", "decision_rows", "why_row", "why_facts", "why_body", "why_records", "why_text", "help_usage", "help_text", "help_registry", "slash_matches", "group_detail", "private_origin_task", "private_origin_ref", "private_origin_node", "CARD_ONLY", "unknown_command", "owner_welcome", "welcome_backfill", "project_init_command", "usage_text", "model_command", "service_command", "task_command", "mid_task_ref", "mid_task", "sibling_container", "team_view", "stale_task", "stale_sibling", "task_approve", "idem_key", "unfit_note", "task_follow_put", "task_follow", "FailText", "OkText", "ctl_turn", "chat_followups", "unmarked_release", "task_directive", "dispatch_block", "dispatch_one", "plan_thing", "owner_dm_task", "thing_line", "task_event_text", "heartbeat_text", "talk_command", "v2_command"]


def plain(ev):
    """去掉群消息开头的 @机器人，拿来匹配命令；斜杠命令名不分大小写，第一个词统一按小写比。"""
    t = re.sub(r"^(@\S+\s*)+", "", (ev.get("content") or "").strip()).strip()   # 飞书是 @_user_1，企微群消息带“@机器人名”
    m = re.match(r"^(/[A-Za-z][A-Za-z0-9_-]*)(?=\s|$)", t)
    return m.group(1).lower() + t[m.end():] if m else t


def mid_task_ref(ev, text):
    """句子里任何位置恰好一个 短名#N、前后都有话时返回它：这是主人点名任务的明确信号（约定 2.8 的 A 行）。
    只负责认形状，能不能记进去由 task_command 按任务形状判。"""
    refs = list(dict.fromkeys(re.findall(r"(?<![\w#.-])([\w-]+#\d+)(?![\w#.-])", text or "")))
    if len(refs) != 1 or not br.is_owner(ev) or (text or "").startswith("/") or ev.get("parent_id") or ev.get("no_route"): return ""
    at = text.find(refs[0])
    return refs[0] if at > 0 and text[:at].strip() and text[at + len(refs[0]):].strip() else ""


MID_ENDED = ("done", "failed", "lost", "cancelled", "rejected", "expired")   # 结束了的任务接不了话：句中点到它不抢路由


def mid_task(ev, text):
    """句中那个 短名#N 在本实例里解析得到的任务（需求根、成员的任务、不带成员的普通任务都算）；解析不到的（issue#12、bug#7 这类外部编号，
    或者候选不止一个）返回 None：那是普通文字，照原来的去向走（主幕僚裁定，MR3 复审后 1）。
    解析到的任务已经结束的（MID_ENDED）也返回 None：结束了的那件接不了话，服务不替人把它重新排队，整句照原来的去向走
    （私聊里没点成员的交主控，由它用 instruct 带原因决定要不要重开；成员名前缀、/talk 的照旧送成员）。开头就写 短名#N 的不受影响。"""
    refid = br.mid_task_ref(ev, text)
    if not refid: return None
    seen, pool, by_id = br.visible_pool(ev)
    t, cands = tasks.resolve(refid, seen)
    if not t or (t.get("status") in MID_ENDED and not tasks.is_need_root(t)): return None
    return t


def mention(channel, uid, name):
    """@ 一个人的写法问渠道登记表（app/channels/）：飞书 <at user_id>，别的渠道 <@id>；没登记的渠道名退回 <@id>，不抛 KeyError。"""
    return br.channels.mention(channel, uid, name)


def owner_ref(channel, app=""):
    """@ 主人：飞书按应用用对应的 owner_open_id，企微用 owner_userid，问渠道登记表；没登记的渠道名退回迁移前的写法。"""
    return br.channels.owner_ref(channel, app)


def owner_as(to_owner):
    """对主人说话时怎么称呼主人：主人私聊里用“你”；同事、群和智能体面前用“主人”这个角色称呼。"""
    return tasks.tr("common.you") if to_owner else tasks.plabel("actor", "owner")


def internal_error(ev, kind):
    """IM 用户可见的内部错误统一格式：结果、为什么、下一步；不暴露异常类名和堆栈。"""
    nxt = tasks.tr("error.next_owner" if br.is_owner(ev) else "error.next_mate")
    return tasks.tr("error." + kind, next=nxt)


def owner_refusal(thing, kind="use"):
    """owner-only 的统一拒绝：只说“主人”这个角色，不暴露主人名字；同时给一个同事真能做的下一步。"""
    return tasks.tr("owner.only." + kind, thing=thing, next=tasks.tr("owner.only_next"))


def rules_refusal(agent, who, use=False):
    """/model 主控、/agents use 换主控之前当场核对（字节只在 rules_size 算）：这家装不下主控的规则文件，就返回“先不换”的回执——
    为什么（各节多大、精简哪里）、怎么办（现在换给谁装得下）、原来的照旧；装得下、这家没有上限，返回空串。"""
    why = tasks.rules_fit(agent)
    if not why: return ""
    label = (tasks.agents.profile(tasks._me(), agent, probe=False, bootstrap=False).get("label") if agent in tasks.agents.AGENTS else "") or agent
    others = tasks.tr("misc.join").join(l for _, l in br.switchables(exclude=agent))
    return (tasks.tr("model.rules_refuse_use" if use else "model.rules_refuse", label=label, who=who, why=why)
            + (tasks.tr("model.rules_others", others=others) if others else tasks.tr("model.rules_none"))
            + tasks.tr("model.rules_stays_use" if use else "model.rules_stays", who=who))


_GROUP_WAIT_SAID = set()   # 已回过“已请主人批准”的负责人轮次（任务号:轮次）：同一轮引出几件待批的活只回一句；进程重启后清空无妨（最多多回一句）


def task_say(t, text, key):
    """往任务的原会话发一条，怎么发由来源渠道定（app/channels/）：飞书引用派活的那条消息，企微推到原会话；
    主控代建的定时任务、触发器没有可引用的消息（5.0.1），按聊天发，连聊天都没有就私聊主人。假 IM 实例里 host.reply 已整进程转进假传输。"""
    o = tasks.origin_place(t.get("origin"), t)
    app = o.get("feishu_app") or ""   # 任务回报跟着触发它的会话走；成员主动发主人才在投递出口换成它绑定的应用
    with br.use_feishu_app(app):
        return br.channels.of(o).to_origin(o, br.origin_chat(o), text, key)


def owner_origin():
    """主人私聊作为一件任务的回报去处：渠道问 owner_channel(owner_default())（没配主人私聊的渠道退回主人的缺省渠道），聊天 ID 和会话键问渠道对象
    （企微的聊天 ID 就是主人 ID；飞书空着，发的时候按主人找私聊）。bridge 启动时把它交给 tasks.HOME。"""
    ch = br.owner_channel(br.channels.owner_default()) or br.channels.owner_default()
    c = br.channels.get(ch)
    return {"channel": ch, "chat_id": c.owner_session_chat(), "chat_type": "p2p", "message_id": ""}   # 不带会话键：origin_chat 会把键里的主人 ID 当成聊天 ID，飞书就发不成了


def drop_tell_owner(t, e, text=None, idx=None):
    """来源会话发不出去、重试到头的一条任务事件：丢弃前原样发到主人私聊一次（至少送到一次）。
    text 没给就照事件拼；连字都拼不出来的（拼的时候出错）只发任务、事件和它的原话。主人私聊也没发出去就记一条决策：这一条真丢了。
    幂等键带事件序号：同一任务后来又有事件发不出去，不能撞上前一条的键被渠道当成重复。"""
    err = ""
    if text is None:
        try: text = br.task_event_text(t, e)
        except Exception as x: text, err = f"{tasks.ref(t)} {e['kind']}\n{t['title']}\n{e['text']}", "task_event_text: " + type(x).__name__
    suffix = str(idx) if idx is not None else hashlib.sha1((text or "").encode()).hexdigest()[:10]
    try: said = br.owner_post(br.channels.owner_default(), text, f"t{t['id']}drop{suffix}")[1] is not False
    except Exception as x: said, err = False, type(x).__name__
    tasks.decide(tasks.tr("task.drop.tell" if said else "task.drop.tell_failed"), task=tasks.ref(t), why=" ".join(x for x in [e["kind"] if e else "", err] if x))
    return said


def owner_dm(channel, text):
    """私聊主人（同事私聊派的活要主人批）。优先同渠道，没配就换另一个。返回用了哪个渠道。"""
    return br.owner_post(channel, text)[0]


def owner_channel(channel, tries=0):
    """私聊主人实际走哪个渠道，一个都没配返回 None。tries：前面没送到几次，两个渠道都配了就轮着试。"""
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if br.FAKE_ON: return "fake" if fake is not None and fake.owner_id else None   # 半开的假实例不选真渠道
    return br.channels.owner_channel(channel, tries)


def owner_post(channel, text, key=None, tries=0, app=None):
    """私聊主人，返回 (渠道, 结果)：结果是消息 ID；True、None 是发出去了但没有 ID；False 是没发出去。key：重发不重复的幂等键。"""
    c = br.owner_channel(channel, tries)
    if c is None: return None, False
    ch = br.channels.get(c)   # 发到这个渠道主人的私聊：飞书 --user-id，企微往 owner_userid 发
    pick = (app or br.feishu_gateway_default_app()) if app is not None else ""   # 调用方显式给了空串也是“回主应用”，不能沿用这一线程刚处理的那个应用
    if c == br.channels.FEISHU:
        want = pick or br.feishu_app_current()
        pick, open_id = br.feishu_owner_delivery(want)
        if not open_id: return c, False
    else:
        open_id = ch.owner_id
    with br.use_feishu_app(pick):
        return c, ch.send_user(open_id, text, key=key)


def same_chat(t, ev):
    o = tasks.origin_place(t.get("origin"), t)
    return ev.get("channel") == o.get("channel") and ev.get("chat_id") == br.origin_chat(o)


def speaker_actor(who):
    """统一说话人规范化：成员合成事件（含 by_member 且带合法 initiator）按继承的发起人认，其余按事件本身认。"""
    if isinstance(who, dict) and who.get("by_member"):
        ini = tasks.clean_initiator(who.get("initiator"))
        if ini:
            return br.actor.actor_of(ini, is_owner_fn=br.is_owner)
    return br.actor.actor_of(who, is_owner_fn=br.is_owner)


def group_visible_task(t, speaker, pool=None, by_id=None):
    """群聊里一条任务能不能给这个说话人看：先按发起人认（主人全部、非主人只认自己最初发起的），
    说话人是群消息时再要求任务和所在需求根都在同一个群；私聊里只走发起人口径，非主人绝不越权看别人的。"""
    if not t or not br.initiator_can_see(t, speaker, pool=pool, by_id=by_id): return False
    if not isinstance(speaker, dict) or speaker.get("chat_type") != "group": return True
    ch = speaker.get("channel") or ""
    cid = speaker.get("chat_id") or tasks.origin_chat_id(speaker)
    return tasks.same_group_task(t, ch, cid, pool=pool, by_id=by_id)


def group_seen_pool(speaker, pool=None, by_id=None):
    """这个说话人看得到的任务列表（同群 + initiator_can_see）：群聊的读口和候选池统一用它，不在群聊里按发起人口径。"""
    pool = tasks.all_tasks() if pool is None else pool
    if by_id is None: by_id = {t.get("id"): t for t in pool if isinstance(t, dict)}
    return [t for t in pool if br.group_visible_task(t, speaker, pool=pool, by_id=by_id)]


def visible_pool(ev):
    """单遍读全部任务、建编号索引，返回 (这个说话人看得到的任务列表, 全部任务, 编号索引)。"""
    pool = tasks.all_tasks()
    by_id = {t.get("id"): t for t in pool if isinstance(t, dict)}
    return br.group_seen_pool(ev, pool=pool, by_id=by_id), pool, by_id


def command_resolve_pool(ev, pool, by_id):
    """带编号的命令解析用池：非主人一律只用见得到的 seen；主人在群里再加上私聊起源的任务（好让 ambiguous 分清
    本群候选和私聊件数），但绝不把他群任务算进来；主人不在群里就是全部 pool。"""
    if not isinstance(ev, dict): return pool
    seen = br.group_seen_pool(ev, pool=pool, by_id=by_id)
    if ev.get("chat_type") != "group" or not _speaker_is_owner(ev): return seen
    seen_ids = {t.get("id") for t in seen}
    return [t for t in pool if t.get("id") in seen_ids or br.private_origin_node(t, pool=pool, by_id=by_id)]


def group_task_visible(t, ev, pool=None, by_id=None):
    """群聊里能不能操作或列出这件任务：和 group_visible_task 同一口径（私聊不筛群限制，仍按发起人）。"""
    if not t: return False
    if not ev or ev.get("chat_type") != "group": return True
    return br.group_visible_task(t, ev, pool=pool, by_id=by_id)


def group_entry_visible(row, speaker, root=None, kind="origin"):
    return tasks.group_entry_visible(row, speaker, root=root, kind=kind)


def group_read_denied(t, speaker, pool=None, by_id=None):
    """群聊读一条已解析任务的拒绝原因：看得到的同群任务返回空串；私聊起源指回私聊；别的群回他群拒绝。"""
    if not t or not isinstance(speaker, dict) or speaker.get("chat_type") != "group": return ""
    if br.private_origin_node(t, pool=pool, by_id=by_id): return tasks.tr("task.private_origin_group")
    if not br.group_visible_task(t, speaker, pool=pool, by_id=by_id):
        if not br.initiator_can_see(t, speaker, pool=pool, by_id=by_id): return tasks.tr("task.not_visible")
        return tasks.tr("task.other_group_ref")
    return ""


def _speaker_is_owner(speaker):
    if isinstance(speaker, dict) and speaker.get("type") == "human" and "sender_id" not in speaker:
        return speaker.get("owner") is True
    return bool(speaker) and br.is_owner(speaker)


def group_ref_denied(ref_text, speaker, seen, pool, by_id=None):
    """群聊按编号读/操作时的统一拒绝：先在这个人可见的 seen 里解析，唯一命中或本群多候选歧义放行；
    seen 0 命中时非主人一律 task.not_visible，主人查全量 pool 分辨私聊起源、他群还是不存在。"""
    t, cands = tasks.resolve(ref_text, seen)
    if t or len(cands) > 1: return ""
    speaker = speaker if isinstance(speaker, dict) else {}
    if not _speaker_is_owner(speaker): return tasks.tr("task.not_visible")
    t2, cands2 = tasks.resolve(ref_text, pool)
    if t2: return br.group_read_denied(t2, speaker, pool=pool, by_id=by_id)
    if len(cands2) > 1:
        reasons = [br.group_read_denied(x, speaker, pool=pool, by_id=by_id) for x in cands2]
        priv, other = tasks.tr("task.private_origin_group"), tasks.tr("task.other_group_ref")
        if reasons and all(x == priv for x in reasons): return priv
        if reasons and all(x == other for x in reasons): return other
        return tasks.tr("task.not_visible")
    return ""


def initiator_can_see(t, initiator, pool=None, by_id=None):
    """服务认定的这一轮发起人能不能看这件任务：主人看全部；非主人只看最初发起人是自己的。
    can_see 的聊天事件口径和主控代跑命令的说话人口径共用这一个判断（app/actor.py）。"""
    return br.actor.can_show(tasks, t, br.speaker_actor(initiator), pool=pool, by_id=by_id)


def can_see(t, ev, pool=None, by_id=None):
    """这条任务能不能给发消息的人看：主人看全部；非主人只按服务认定的最初发起人认自己发起的那几件；
    群聊还要同群。口径在 app/actor.py 和 group_visible_task，飞书菜单卡片和这里问的是同一个。"""
    return br.group_visible_task(t, ev, pool=pool, by_id=by_id)


def can_steer(t, ev, pool=None, by_id=None):
    """谁能给任务补充指令、回答提问、取消：和 can_see 同一个口径——主人管全部；同事对自己最初发起、
    后来由负责人拆派的子任务一样管得了；群聊还要同群。主人专属的命令各自仍只认 is_owner。"""
    return br.group_visible_task(t, ev, pool=pool, by_id=by_id) and br.actor.can_steer(tasks, t, br.speaker_actor(ev), pool=pool, by_id=by_id)


def group_tree_text(speaker, pool=None, by_id=None):
    """群聊无参 tasks.py tree：只列这个说话人看得到的树（根和可见子节点），按根及可见子节点最大 updated 倒序，
    最多 20 棵树、1800 字；空返 tree.group.empty。"""
    pool = tasks.all_tasks() if pool is None else pool
    if by_id is None: by_id = {t.get("id"): t for t in pool if isinstance(t, dict)}
    vis = [t for t in pool if br.group_visible_task(t, speaker, pool=pool, by_id=by_id)]
    vis_ids = {t.get("id") for t in vis}
    by_id_vis = {t.get("id"): t for t in vis}
    roots, seen_r = [], set()
    for t in vis:
        r = tasks.root_task(t, pool, by_id)
        if not r or not tasks.is_need_root(r): r = t
        if r.get("id") in seen_r: continue
        seen_r.add(r.get("id")); roots.append(r)
    def latest(r):
        xs = [x for x in vis if x.get("id") == r.get("id") or (x.get("tree") or {}).get("root") == r.get("id")]
        return max((x.get("updated") or x.get("created") or 0 for x in xs), default=0)
    roots.sort(key=lambda r: -latest(r))
    nf = lambda x: x.get("id") in vis_ids
    ef = lambda row, kind="origin": br.group_entry_visible(row, speaker, kind=kind)
    out, chars = [], 0
    for r in roots[:20]:
        text = tasks.tree_text(r, pool=pool, node_filter=nf, entry_filter=ef)
        if not text: continue
        add = ("" if not out else "\n") + text
        if chars + len(add) > 1800:
            room = 1800 - chars - (1 if out else 0)
            if room > 0 and not out: out.append(add[1:][:room]) if add.startswith("\n") else out.append(add[:room])
            break
        out.append(add); chars += len(add)
    return "".join(out) if out else tasks.tr("tree.group.empty")


def group_handed_line(missing_items):
    """群聊 handoff 办成后，回复里缺的归属行一次性补齐：每项写成员名，带编号/状态时一并写。"""
    tk = tasks._me()
    parts = []
    for it in missing_items or []:
        member = it.get("member") or ""
        detail = []
        if it.get("ref"): detail.append(it["ref"])
        if it.get("status_text"): detail.append(it["status_text"])
        if detail:
            parts.append(tasks.tr("handoff.group.item", member=member, detail=tasks.tr("misc.join").join(detail)))
        else:
            parts.append(member)
    return tasks.tr("tree.handoff.given", member=tasks.tr("misc.join").join(parts)) if parts else ""


def mins(t): return int((time.time() - (t.get("started") or t["created"])) / 60)


def short(s, n=28):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def age_text(t):
    return tasks.present.fmt_duration((br.mins(t) if t.get("started") else 0) * 60, tasks.LANG)


def started(t):
    """任务开工了没有：开过会话、现在正在跑、跑过一轮、建过工作树，或者事件里有开工记录（升级前的老记录没有 session_started 这个标记）。
    没开工的任务还没有分支，详情里不显示分支那一行。"""
    if t.get("session_started") or t["status"] == "running" or (t.get("turn") or 0) > 0 or t.get("base"): return True
    return any(e.get("kind") == "start" for e in tasks.events(t["id"])) if t.get("id") else False


def disp_word(s):
    """存盘的机器词（负责人、主控、服务这类）显示成实例语言；小写英文机器词也换成现有叫法，人名和认不出的原样。deliver_target、actor 两个词表，加 budget_intent 里的 progress_prefix 一族。"""
    s = s or ""
    if tasks.inbox_proxy_parts(s)[0]: return tasks.disp_inbox_who(s)   # 旧存盘写法只在 tasks 的兼容解析点认
    for ns in ("deliver_target", "actor"):
        ident = tasks.i18n.canon(ns, s)
        if ident: return tasks.i18n.label(ns, ident, tasks.LANG)
    if tasks.i18n.canon("budget_intent", s) == "progress_prefix":   # “负责人/主负责人”这一类在 budget_intent 词表的 progress_prefix 名下（没有独立的 progress_prefix 命名空间）
        return tasks.i18n.label("budget_intent", "progress_prefix", tasks.LANG)
    return s


def task_line(t, who=False):
    """列表里的一行：编号、状态、标题，等人的写等什么。对话轮不是交付任务：只写“对话中”，不带分支。"""
    chat = tasks.is_chat_task(t)
    st = tasks.tr("chat.active") if chat else tasks.LABEL.get(t["status"], t["status"]) + (f" {br.age_text(t)}" if t["status"] == "running" else "")
    g = tasks.gate_text(t, True)
    why = "" if chat else T('：') + tasks.disp_wait_why(t['wait_why']) if t["status"] == "approved" and t.get("wait_why") else T('：') + g if g else ""
    bn = "" if chat else f" · {br.BT}{t['branch']}{br.BT}" if t.get("branch") and (t.get("session_started") or t["status"] == "running") else ""   # #106：开工了才有分支
    shown_title = t.get("title") or (tasks.tr("tree.goal.missing") if t.get("untitled") else "")
    return f"{tasks.ref(t)} {st} · {br.short(shown_title, 16 if bn else 28)}" + why + bn + (T('（') + disp_word(t['requester']['name']) + T('）') if who else "")   # 括号按语言；存盘的中文机器词照实例语言显示   # 带分支时标题截短，一行还在 60 字以内


def _tasks_row_prefix(t):
    """需求树下的工作节点在 /tasks 里按行首编号列，方便和根区分；普通老任务保持原有点号行。"""
    root = tasks.root_task(t)
    return "" if root and tasks.is_need_root(root) else "· "


def tasks_text(mine, own_only=False):
    """/tasks：交付任务和成员对话分两区。对话轮只在“对话中”，不混进交付、不显示分支。
    own_only：非主人看 /tasks，只列他自己发起的那些；空的时候和抬头都写明只看自己的，不暗示整个项目没活。"""
    live_all = [t for t in mine if t["status"] in tasks.ACTIVE + ("pending",)]
    chats = [t for t in live_all if tasks.is_chat_task(t) and not tasks.is_held(t)]
    live = [t for t in live_all if not tasks.is_chat_task(t)]
    need = [t for t in live if t["status"] in ("waiting", "pending") and not tasks.is_held(t)]
    run = [t for t in live if t["status"] == "running"]
    rest = [t for t in live if t not in need and t not in run]
    done = sorted((t for t in mine if t not in live_all and not tasks.is_chat_task(t) and not tasks.is_need_root(t) and not br.stale_task(t)), key=lambda t: -(t.get("updated") or 0))[:3]
    if not live and not chats and not done: return tasks.tr("empty.tasks.own" if own_only else "empty.tasks")
    who = len({t["requester"]["name"] for t in live + chats}) > 1
    if live:
        queued = tasks.tr("tasks.queued_part", count=len(rest)) if rest else ""
        head = tasks.tr("tasks.live_head", run=len(run), need=len(need), queued=queued, delivery=tasks.tr("tasks.delivery_head"))
    else:
        head = tasks.tr("tasks.delivery_head") + ("：" if tasks.LANG == "zh" else ": ") + tasks.tr("tasks.none_here")
    out = ([tasks.tr("tasks.own_head")] if own_only else []) + [head]
    groups = [x for x in ((tasks.tr("tasks.group.need"), need), (tasks.tr("tasks.group.run"), run), (tasks.tr("tasks.group.rest"), rest)) if x[1]]
    for name, ts in groups:
        out.append(tasks.tr("tasks.group_head", name=name))
        for t in sorted(ts, key=lambda t: (t.get("project") or "", t.get("num") or 0)):
            out.append(_tasks_row_prefix(t) + br.task_line(t, who))
    out.append(tasks.tr("tasks.chat_head") + (tasks.tr("tasks.chat_count", count=len(chats)) if chats else tasks.tr("tasks.chat_none")))
    for t in sorted(chats, key=lambda t: (t.get("project") or "", t.get("num") or 0)): out.append(_tasks_row_prefix(t) + br.chat_line(t))
    if done: out.append(tasks.tr("tasks.recent") + tasks.tr("misc.join").join((f"{tasks.ref(t)} {tasks.LABEL.get(t['status'], t['status'])}" + ((" " + br.short(t['title'], 14)) if t.get('title') else "")) for t in done))
    return "\n".join(out)


def age_ago(ts):
    """“多久前”：一律相对写法（不到 1 分钟前、3 小时前、2 天前），不写成钟点。"""
    return tasks.tr("time.ago", text=tasks.present.fmt_duration(time.time() - ts, tasks.LANG))


def chat_line(t):
    """/tasks 里“在对话的成员”的一行：谁（成员）、和谁（跟它说话的人）、多久前。对话轮不是交付任务：不说“在干”，不带分支。
    成员的名字经名字入口取。没有成员、不知道跟谁说（升级前的老记录）：照列表里普通一行的样子写。"""
    who = (t.get("requester") or {}).get("name") or ""
    member = tasks.members.name_of(tasks._me(), t["member"]) if t.get("member") else ""
    if not (member and who): return br.task_line(t)
    line = tasks.tr("tasks.chat_line", ref=tasks.ref(t), member=member, who=who,
                    ago=br.age_ago(t.get("updated") or t.get("started") or t["created"]))
    return line + (" · " + tasks.tr("tree.goal.missing") if t.get("untitled") and not t.get("title") else "")

def need_list(act=None):
    """要主人处理的事，一条一行文字：等批的任务、等回复的任务、缺的系统依赖、别人问主人的问题。/status、/todo、待办卡片共用。act：已经取好的活跃任务。"""
    act = act if act is not None else ([t for t in tasks.all_tasks() if t["status"] in tasks.ACTIVE + ("pending",)] if br.TASKS_ON else [])
    need = [f"{tasks.ref(t)} {T('等你批') if t['status'] == 'pending' else T('等回复')}" + T('：') + br.short(t['title']) for t in act if t["status"] in ("waiting", "pending") and not tasks.is_held(t)]
    live_ids = {t["id"] for t in act if not tasks.is_held(t)}
    miss = br.deps_missing()
    if miss: need.insert(0, T('缺系统依赖：') + upg.deps_text(miss))
    need = list(br.install_problem_lines_or_error()) + list(br.config_problem_lines_or_error()) + need   # 上次安装/升级没收尾排最前：实例里的文件可能是新旧混的
    try: need += br.workflow_problem_lines()
    except Exception: br.log.exception("workflow problems not listed")
    try: need += br.project_conflict_lines()
    except Exception: br.log.exception("project conflicts not listed")
    try:
        if pj := tasks.members.projects_file_problem(tasks._me()): need.insert(0, pj)
    except Exception: br.log.exception("projects file problem not listed")
    who = lambda r: r["from"].get("label") if r["from"].get("type") == "member" else r["from"].get("ref") or r["from"].get("label")   # 成员发的写名字（记录里 ref 是键）
    try: need += [T('{0} 问你：{1}', who(r), br.short(r['text'], 40)) for r in tasks.dl.load(tasks._me())
                  if r.get("status") == "open" and r.get("need") and r["to"]["to"] == "主人"
                  and (not r["from"].get("task") or r["from"]["task"] in live_ids)][:5] if br.TASKS_ON else []   # #65：结束了的、停工项目的任务的提问不算要你处理
    except Exception: br.log.exception("open requests not listed")
    return need


def need_text(need):
    return "\n".join([T('要你处理 {0} 件：', len(need)) if need else T('没有要你处理的事。')] + ["· " + x for x in need])


_CONFLICT_LOGGED = set()


def project_conflict_lines():
    """projects.json 归属冲突的报告行：一个仓库被两条抢不失败关闭，按规矩赢，但 /status 摆一行、日志记一次（同一内容不重复）。"""
    out = []
    for x in tasks.members.projects_conflicts(tasks._me()):   # 列不出来让错误抛到调用处记日志，不换成空清单接着跑
        out.append(x)
        if x not in _CONFLICT_LOGGED:
            _CONFLICT_LOGGED.add(x); br.log.warning("projects.json: %s", x)
    return out


def feishu_multibot_warnings():
    """多飞书机器人配置需要主人处理的缺口。/status 和启动体检共用；这里不触发网络查询，只看配置和已缓存结果。"""
    if not br.FEISHU_ON: return []
    fs = br.CHANNELS.get(br.channels.FEISHU) or {}
    entries = fs.get("apps")
    if isinstance(entries, dict): entries = [entries]
    if not isinstance(entries, list): return []
    main = br.feishu_gateway_default_app()
    out = []
    for i, x in enumerate(entries):
        if not isinstance(x, dict): continue
        app = str(x.get("name") or ("main" if i == 0 else f"app{i + 1}"))
        if not app or app == main: continue
        if not br.feishu_owner_open_id(app, lookup=False):
            out.append(tasks.tr("status.feishu_owner_open_id_missing", app=app))
        if not br.feishu_app_bot_id(app):
            out.append(tasks.tr("status.feishu_bot_open_id_missing", app=app))
    for m in tasks.members.live(tasks._me()):
        app = tasks.members.feishu_app_of(tasks._me(), m)
        if app and not br.feishu_app_usable(app):
            out.append(tasks.tr("status.feishu_bound_app_unavailable", member=tasks.members.display(m), app=app))
    return out


def status_text(ev):
    """/status：额度、在干的活、要主人处理的事、最近有没有问题。日志原文在 /status log。"""
    pj_problem = tasks.members.projects_file_problem(tasks._me()) if br.TASKS_ON else ""
    act = [t for t in tasks.all_tasks() if t["status"] in tasks.ACTIVE + ("pending",)] if br.TASKS_ON else []
    run = [t for t in act if t["status"] == "running"]
    out = [br.need_text(br.need_list(act))]
    if br.FAKE_ON: out.insert(0, tasks.tr("fakeim.status"))
    if br.META.get("version"): out.append(tasks.tr("status.version", v=tasks.i18n.version_label(br.META, lang=tasks.LANG)))
    if br.event_recording_enabled():
        rec = br.event_recording_status()
        write_error, runtime_error, full = rec["write_error"], rec["runtime_error"], rec["full"]
        key = "status.event_recording_write_error" if write_error else "status.event_recording_runtime_error" if runtime_error else "status.event_recording_full" if full else "status.event_recording"
        out.append(tasks.tr(key, reason=runtime_error) if runtime_error and not write_error else tasks.tr(key))
    out.append(T('在跑的任务：') + (T('{0} 个', len(run)) if run else T('没有'))); out += ["· " + br.task_line(t) for t in run]
    held = sorted(tasks.ref(t) for t in act if tasks.is_held(t) and not tasks.is_chat_task(t))
    if held: out.append(T('停工中：') + ("、" if tasks.LANG == "zh" else ", ").join(held) + T('，{0}/resume 短名#N{1} 复工', br.BT, br.BT))
    p = tasks.quota_paused()
    if p: out.append(T('额度暂停中，{0} 恢复，{1}/quota{2} 看能不能换人干', tasks.tzfmt('%m-%d %H:%M', p['until']), br.BT, br.BT))
    out.append(tasks.quota_text() or T('额度：还没有数据（任务跑起来后才有）。'))
    if line := br.turn_timing_line(): out.append(line)
    w = tasks.rules_overrun()   # 主控是 agy 而守则太长：agy 会拒绝开工，别等它出事才发现
    eff = br.ctrl_effective()
    if not w and eff.get("ok") and (why := tasks.rules_fit(eff["runtime"].get("agent") or "")):   # 没显式指定、按缺省那家当主控的：同样先说
        w = why + br.switch_hint(eff["runtime"]["agent"], to_owner=True)
    if w: out.append(T('注意：') + w)
    if n_rules := len(br.META.get("rules_left") or []): out.append(tasks.tr("status.rules_left", n=n_rules))   # 没合进的守则：升级回执只报新出现的，这里常年数一行
    if line := tasks.rules_lang_hint(): out.append(line)   # 实例换了语言、守则还是原来那种语言的（跟模板对不上：主人改过，或是旧版模板的正文；服务没自动换）
    if eff.get("ok"):
        cn = eff["runtime"].get("agent") or ""
        cls = tasks.agents.AGENTS.get(cn)
        if not tasks.agents.caps_of(cls).get("compact"):
            out.append(tasks.tr("status.compact_unsupported", label=getattr(cls, "label", cn)))
    else:
        out.append(tasks.tr("status.compact_no_agent"))
    if br.AMB["enabled"] and not tasks.agents.default_for(tasks._me(), "ambient").get("ok"):
        out.append(tasks.tr("status.ambient_off"))
    dc = br.CFG.get("decide") or {}
    if dm.in_use(dc) and (missing := dm.key_missing(dc)):
        if missing.get("kind") == "program":
            out.append(tasks.tr("status.decide_program_missing", backend=missing["backend"], program=missing["label"]))
        elif missing.get("why") == "bad_value":
            out.append(tasks.tr("status.decide_key_bad", backend=missing["backend"]))
        else:
            out.append(tasks.tr("status.decide_key_missing", backend=missing["backend"], path=missing["path"]))
    if ev.get("chat_type") == "p2p" and br.is_owner(ev) and (line := updates.status_line(br.META)): out.append(line)   # Yonty Bot 自己有新版：只在主人私聊的 /status 里
    if line := br.agent_updates.status_line(tasks.T.get("agents"), lang=tasks.LANG): out.append(line)   # 底层 Agent 程序的版本（只读已存的记录，不跑程序）
    out += tasks.agents.config_warnings(tasks._me())
    try: out += tasks.members.agent_warnings(tasks._me())
    except Exception: br.log.exception("member agent warnings failed")
    if br.MENU_OFF["at"]: out.append(br.channels.card_ui().menu_off_line())   # 菜单事件没订阅：接收进程不再重连，告诉主人去订阅
    try: out += br.feishu_multibot_warnings()
    except Exception: br.log.exception("%s multibot warnings failed", br.channels.FEISHU)
    try:
        fs_cfg = br.CHANNELS.get(br.channels.FEISHU) or {}
        gw_node = [r for r in br.feishu_gateway_missing() if r.get("cmd") == "node"]
        if gw_node and fs_cfg.get("gateway_fallback") is not False:
            out.append(tasks.tr("status.gateway_node_missing", missing=upg.deps_text(gw_node)))   # 不进待办，但 /status 不能又是哑巴：node 太旧时主人要知道网关为什么没用上
        gw_key, gw_detail = br.feishu_gateway_unavailable_reason()
        if gw_key not in ("", "off", "not-gateway", "no-node") and br.feishu_transport() == "gateway":
            out.append(tasks.tr("status.gateway_unavailable", reason=tasks.tr(f"gateway.unavailable.{gw_key}", path=gw_detail)))   # 急退降级、依赖不全、主应用没凭据：node 那行管不着的原因在这里说
    except Exception: br.log.exception("gateway node status failed")
    sec_bad = []   # 项目密钥库体检：坏的项目各摆一行（原因和修法，不带密钥值）；体检自己出错只记日志，不拖垮 /status
    if br.TASKS_ON:
        try: sec_bad = tasks.psecrets.health(tasks._me())
        except Exception: br.log.exception("project secrets health failed")
    out += ["· " + line for _, line in sec_bad]
    n = tasks.recent_errors(3600)
    if n: out.append(T('最近一小时服务报错 {0} 条，{1}/status log{2} 看原文', n, br.BT, br.BT))
    elif not pj_problem and not sec_bad: out.append(T('服务正常。'))
    if br.TASKS_ON and not run and not pj_problem and not sec_bad:
        tk, M = tasks._me(), tasks.members
        ps = M.display_projects(tk)
        missing = [p for p in ps if not M.lead_of(tk, p)]
        if not ps or missing:
            out.append(tasks.tr("status.next_no_lead", example=br.help_usage("projects_init")))
        else:
            lead = next((M.display(M.lead_of(tk, p)) for p in ps if M.lead_of(tk, p)), "Max")
            proj = ps[0] if ps else "proj"
            out.append(tasks.tr("status.next_dispatch", example=tasks.tr("status.example_dispatch", lead=lead, project=proj)))
    return "\n".join(out)


def member_facts(tk, m, running):
    """成员名单上一个人的几项：名字、头衔、介绍、管什么、现在在干什么、目标有没有补。running：{成员的键: 在跑的任务}。文字版和卡片共用。
    名字写给人看的（members.display）；名字要主人起一下的（还是占位名、重名区分时服务临时加的）带一句改名提示（name_hint 说是哪一种），只在名单里出现，不推送。"""
    M = tasks.members
    ls = M.owned_lines(tk, m)
    scope = tasks.tr("members.scope", project=m.get("project"), lead=tasks.tr("members.lead") if M.is_lead(tk, m) else "",
                     lines=tasks.tr("members.lines", lines=T('、').join(ls[:4])) if ls else "")
    t = running.get(m["name"]); h = M.name_hint(m)
    app = M.feishu_app_of(tk, m)
    bad_tools = T('、').join(M.invalid_scope_tools(tk, m))
    hint_bad = tasks.tr("members.hint_bad_scope_tools", tools=bad_tools) if bad_tools else ""
    hint_card_bad = tasks.tr("members.hint_card_bad_scope_tools", tools=bad_tools) if bad_tools else ""
    return {"name": M.display(m), "title": M.title_text(m), "intro": M.intro_text(m) or tasks.tr("members.no_intro"),
            "scope": scope, "now": f"{tasks.ref(t)} {br.short(t['title'], 24)}" if t else tasks.tr("members.idle"), "goal_todo": M.todo_goal(m), "project": m.get("project") or "", "feishu_app": app,
            "feishu_app_available": bool(app and br.feishu_app_usable(app)),
            "hint": (tasks.tr("members.hint_" + h) if h else "") + hint_bad, "hint_card": (tasks.tr("members.hint_card_" + h) if h else "") + hint_card_bad,
            "aliases": M.aliases_of(m)}


def members_facts():
    tk = tasks._me()
    running = {}
    for t in tasks.all_tasks():
        if t["status"] == "running" and t.get("member"): running.setdefault(t["member"], t)
    return [br.member_facts(tk, m, running) for m in sorted(tasks.members.live(tk), key=lambda m: (m.get("project") or "", tasks.members.display(m)))]


def members_text(facts=None):
    """/members：所有在岗成员，按项目分组：名字、头衔、介绍、管什么、现在在干什么。不开卡片和企微用。facts 是调用处已经取好的名单。"""
    fs = br.members_facts() if facts is None else facts
    if not fs: return tasks.tr("empty.members")
    out, proj = [tasks.tr("members.header")], None
    for f in fs:
        if f["project"] != proj: proj = f["project"]; out.append(tasks.tr("members.project_head", project=proj or tasks.tr("members.none_project")))
        out.append(tasks.tr("members.row", name=f["name"], title=tasks.tr("members.title", title=f["title"]) if f["title"] else "",
                            intro=f["intro"], scope=f["scope"], now=f["now"], goal=tasks.tr("members.goal_todo") if f["goal_todo"] else "", bot=tasks.tr("members.bot" if f.get("feishu_app_available") else "members.bot_unavailable", app=f["feishu_app"]) if f.get("feishu_app") else "", hint=f.get("hint") or "",
                            aliases=tasks.tr("members.aliases_row", aliases=T('、').join(f["aliases"])) if f.get("aliases") else ""))
    return "\n".join(out)


def projects_facts():
    """每个项目：短名、主负责人（名字）、成员数、在跑几个、仓库。"""
    tk, M = tasks._me(), tasks.members
    run = {}
    for t in tasks.all_tasks():
        if t["status"] == "running":
            c = M.container_of_task(tk, t)
            if c: run[c] = run.get(c, 0) + 1
    return [{"name": p, "lead_name": M.display(M.lead_of(tk, p)) if M.lead_of(tk, p) else "", "member_count": len(M.live_in_container(tk, p)), "running": run.get(p, 0),
             "text": M.project_text(tk, p)} for p in M.display_projects(tk)]


def projects_text(facts=None):
    """/projects：所有项目和各自的主负责人、在跑几个。facts 是调用处已经取好的项目清单。"""
    if bad := tasks.members.projects_file_problem(tasks._me()): return bad
    ps = br.projects_facts() if facts is None else facts
    if not ps: return tasks.tr("empty.projects")
    return "\n".join([T('项目：')] + [T('· {0}；在跑 {1} 个', p['text'], p['running']) for p in ps])


def in_group(ev):
    """这句话的回执会不会发进群：列候选的那几个函数按它决定列不列私聊里派的任务。"""
    return bool(ev) and (ev.get("chat_type") or "p2p") != "p2p"


def ambiguous(s, cands, group=False, ev=None):
    """只写了号、好几个项目都有：列出候选，让对方带上项目名。group：回执发进群，私聊里派的只报件数，不带编号和标题；
    ev 给了就按群聊口径筛掉私聊起源和他群任务。"""
    n = tasks.parse_ref(s)[1]
    keep = (lambda t: br.group_visible_task(t, ev)) if (group and ev is not None) else (lambda t: not (group and br.private_origin_task(t)))
    show = sorted((t for t in cands if keep(t)), key=lambda t: (t.get("project") or "", t.get("num") or 0))
    if not show:
        return tasks.tr("stop.other_group") if group and ev is not None and not any(br.private_origin_node(t) for t in cands) else tasks.tr("task.private_origin_group")
    hidden = (sum(1 for t in cands if t not in show and br.private_origin_node(t)) if (group and ev is not None) else len(cands) - len(show))
    shown = T('、').join([f"{tasks.ref(t)}（{t['title']}）" for t in show] + ([tasks.tr("hold.private_count", count=hidden)] if hidden else []))
    return T('编号 {0} 有好几个任务：{1}。带上项目名再说一遍，比如 {2}。', n, shown, tasks.ref(show[0]))


def find_task(s, pool, group=False, ev=None):
    """(任务, 回给人的话)：找到了话是 None；没找到或有歧义时任务是 None。group 见 ambiguous。"""
    t, cands = tasks.resolve(s, pool)
    if t: return t, None
    return None, (br.ambiguous(s, cands, group, ev=ev) if len(cands) > 1 else br.not_found(s, pool, group, ev=ev))


def not_found(s, pool, group=False, ev=None):
    """/task 找不到：说清找的是哪个写法，列最近动过的 5 个相近任务（写了短名就只列这个项目的），给下一步。
    只从 pool（这个人在这个聊天里看得到的）里列，别处的任务不外露；成员对话轮不是交付任务，不列。group：回执发进群，私聊里派的不列；
    ev 给了就按群聊口径筛掉私聊起源和他群任务。"""
    p = tasks.parse_ref(s) if isinstance(s, str) else s
    proj = p[0] if p else None
    keep = (lambda t: br.group_visible_task(t, ev)) if (group and ev is not None) else (lambda t: not (group and br.private_origin_task(t)))
    near = sorted((t for t in pool if keep(t) and not tasks.is_chat_task(t) and (not proj or t.get("project") == proj)),
                  key=lambda t: -(t.get("updated") or t.get("created") or 0))[:5]
    return "\n".join([tasks.tr("task.not_found" if near else "task.not_found_none", ref=s, count=len(near))]
                     + [f"· {tasks.ref(t)} {br.short(t['title'], 24)}" for t in near] + [tasks.tr("task.not_found_next", cmd=br.BT + "/tasks" + br.BT)])


def diff_text(t, path=""):
    """/task diff：没写文件列改动文件和增删行数，写了文件给这个文件的 diff。"""
    n = tasks.ref(t)
    if path:
        d, err = tasks.change_diff(t, path)
        return f"{n} {path}" + T('：') + err if err else T('{0} {1} 的改动：\n{2}', n, path, d)
    rows = tasks.changes(t)
    if rows is None: return T('{0} 的工作树和分支都不在了，看不了改动。', n)
    if not rows: return T('{0} 还没有改动（对比开工时的 {1}）。', n, (t.get('base') or '').split('/', 1)[-1] or T('起点'))
    lab = {"A": T('新增'), "M": T('修改'), "D": T('删除'), "R": T('改名')}
    body = [f"{lab.get(s, s)} {p}" + (T('（') + f"+{a} −{d}" + T('）') if a not in ("-", "new") and d != "" else T('（新文件，没提交）') if a == "new" else "") for s, p, a, d in rows[:40]]
    more = T('\n…还有 {0} 个文件', len(rows) - 40) if len(rows) > 40 else ""
    return T('{0} 改了 {1} 个文件：\n', n, len(rows)) + "\n".join(body) + more + T('\n看某个文件：{0}/task diff {1} 路径{2}', br.BT, n, br.BT)


def _final_report_event(t):
    """任务最后一次带结局的回报事件；还没有就是 None。"""
    for e in reversed(tasks.events(t["id"])):
        if e.get("kind") in ("done", "failed", "lost") and (e.get("body") or e.get("text")): return e
    return None


def _unmet_lines(t, ev):
    """没达成的项：交接档案里还挂着的待办，加上最后回报里服务写明没做成的原因；去重、限量，只用于展示。"""
    rows = []
    def read_todo():
        try: return str((tasks.sibling(t) or {}).get("todo") or "").strip(), ""
        except Exception as e:
            br.log.exception("task detail todo not read")
            return "", tasks.tr("task.unmet_todo_read_error", error=type(e).__name__)
    todo, todo_err = read_todo()
    if todo_err: rows.append(todo_err)
    none_words = {x.lower() for x in tasks.i18n.aliases("value_misc", "none")} | {"nothing", "no", "n/a"}
    if todo and todo.strip(" 。.").lower() not in none_words:
        rows += [x.strip() for x in todo.splitlines() if x.strip()]
    marks = tuple(x.lower() for x in tasks.i18n.aliases("report_mark", "unmet"))
    text = "\n".join(x for x in ((ev or {}).get("body"), (ev or {}).get("note"), (ev or {}).get("text")) if x)
    for raw in text.splitlines():
        line = raw.strip().lstrip("-·* ").strip()
        low = line.lower()
        if line and (any(m in low for m in marks) or re.search(r"\berrors?\s*[:：]", low)): rows.append(line)
    if not rows and ev and t.get("status") in ("failed", "lost"):
        first = next((x.strip().lstrip("-·* ").strip() for x in text.splitlines() if x.strip()), "")
        if first: rows.append(first)
    out, seen = [], set()
    for x in rows:
        key = re.sub(r"\s+", " ", x).lower()
        if key not in seen:
            seen.add(key); out.append(tasks.cut(x, 240))
    return out[:8]


def delivery_detail_lines(t, full=False):
    """/task 固定的两栏：交付结果和没达成的项。full（/task info）给完整审计正文，/task 只给 1200 字精简摘要。还在跑、没回报过的也写明没有，让人不用猜详情是不是漏了。"""
    ev = _final_report_event(t)
    result = (((ev or {}).get("body") or (ev or {}).get("text") or "").strip())
    sep = "" if tasks.LANG == "zh" else " "
    lines = []
    if result:
        lines.append(tasks.tr("task.delivery.head"))
        lines += (result if full else tasks.cut(result, 1200)).splitlines()
    else:
        lines.append(tasks.tr("task.delivery.head") + sep + tasks.tr("task.delivery.none"))
    unmet = _unmet_lines(t, ev)
    if unmet:
        lines.append(tasks.tr("task.unmet.head"))
        lines += ["· " + x for x in unmet]
    else:
        lines.append(tasks.tr("task.unmet.head") + sep + tasks.tr("task.unmet.none"))
    return lines


def task_detail(t, owner, full=False, private=False, ev=None):
    """/task：现在在干什么、多久了、要不要人管。full（/task info）再加仓库、验证命令、收件箱这些。
    private：这句话是不是主人在私聊里问的。终端接手的真命令（完整路径、会话号）只在这时候给；同事和群里只说主人能在私聊里拿到。"""
    n = tasks.ref(t)
    st = tasks.tr("chat.active") if tasks.is_chat_task(t) else (tasks.LABEL.get(t["status"]) or tasks.present.status_word("task", t["status"], tasks.LANG))
    if t["status"] == "approved" and t.get("wait_why"): st += tasks.tr("task.wait_why", why=tasks.disp_wait_why(t["wait_why"]))
    lines = ([tasks.tr("chat.not_delivery")] if tasks.is_chat_task(t) else []) + [f"{n} {tasks.node_title(t)}", st + (tasks.tr("task.elapsed", age=br.age_text(t)) if t.get("started") and t["status"] in tasks.ACTIVE else "")]   # 标题和 /tree、/tasks 同一个来源：没起标题的说“没起标题的需求 / 工作”，不留尾空格
    if not tasks.is_chat_task(t) or t.get("status") in ("done", "failed", "lost"): lines += delivery_detail_lines(t, full=full)
    if t.get("superseded_by"): lines.append(tasks.tr("tree.superseded.by", ref=tasks.tref(t["superseded_by"])))   # 旧尝试只留一行：被谁顶替
    if t.get("redo_of"): lines.append(tasks.tr("tree.redo.from", ref=tasks.tref(t["redo_of"])))
    if (t.get("prior") or {}).get("head"): lines.append(tasks.tr("tree.prior.head", ref=t["prior"]["ref"], head=t["prior"]["head"]))
    if tasks.gate_text(t): lines.append(tasks.gate_text(t, True))
    who = br.owner_as(owner)   # 主人自己问主人：说“你”；同事问：说主人的名字
    if not owner:
        pending_need = (tasks.tr("task.coworker.pending.short", owner=br.owner_as(False), pid=t["perm"]) if t.get("perm")
                        else tasks.tr("task.coworker.pending.nopid", owner=br.owner_as(False)))
    else:
        if t.get("perm"):
            yes, no = tasks.present.approval_cmd('allow', t['perm']), tasks.present.approval_cmd('deny', t['perm'])
        else:
            yes, no = tasks.present.approval_cmd('approve', n), tasks.present.approval_cmd('reject', n)
        pending_need = tasks.tr("task.need.pending", owner=who, allow=br.BT + yes + br.BT, deny=br.BT + no + br.BT)
    go = br.BT + n + " " + tasks.tr("why.continue_word") + br.BT   # 要它接着干的那句话
    need = {"pending": pending_need, "waiting": tasks.tr("task.need.reply", cmd=br.BT + n + " " + tasks.tr("why.reply_word") + br.BT),
            "failed": tasks.tr("task.need.go_on", cmd=go), "lost": tasks.tr("task.need.go_on", cmd=go)}.get(t["status"])
    if tasks.is_held(t): need = tasks.tr("task.need.resume", cmd=br.BT + "/resume " + n + br.BT)
    wait = {"pending": tasks.tr("task.wait.owner", who=who), "waiting": tasks.tr("task.wait.reply", who=t["requester"]["name"])}.get(t["status"])   # #106：卡在谁那儿
    if wait and not tasks.is_held(t): lines.append(wait)
    if need: lines.append(need)
    evs = tasks.events(t["id"])
    q = [e for e in evs if e["kind"] == "question"]
    if t["status"] == "waiting" and q: lines.append(tasks.tr("task.asked", text=q[-1]["text"][:300]))
    mark = {"completed": "✔", "in_progress": "▶"}
    todos = t.get("todos") or []
    if todos: lines += [tasks.tr("task.plan")] + [f"{mark.get(x.get('status'), '·')} {x.get('content', '')}" for x in todos[:12]]
    prog = [e for e in evs if e["kind"] == "progress"]
    if prog: lines.append(tasks.tr("task.progress", text=prog[-1]["text"]))
    if owner and t.get("started") and not tasks.is_chat_task(t):
        if tasks.team_lead_task(t): lines.append(tasks.tr("task.cost.lead", cost=tasks.money_text(t.get("cost") or 0)))
        else: lines.append(tasks.tr("task.cost", cost=tasks.money_text(t.get("cost") or 0), budget=tasks.money_text(t.get("budget") or tasks.T["budget_default"])))
    if t.get("branch") and br.started(t) and not tasks.is_chat_task(t): lines.append(tasks.tr("task.branch_line", branch=br.BT + t["branch"] + br.BT))
    if t.get("handover_wip") and br.started(t) and not tasks.is_chat_task(t): lines.append(tasks.tr("task.wip_line", wip=br.BT + t["handover_wip"] + br.BT, branch=t["branch"]))   # 换人前的改动存成了哪个 wip 提交
    if not tasks.is_chat_task(t): lines.append(tasks.budget_snapshot_text(t))   # 检查点的金额、依据和改法在任务详情里（/task 和 /task info 都有），不进权限请求正文
    if not full:
        root0 = tasks.root_task(t)
        if root0 and (root0.get("need") or {}).get("origin_missing"): lines.append(tasks.tr("tree.need.selfroot"))
        more = tasks.tr("task.more_chat", bt=br.BT, n=n) if tasks.is_chat_task(t) else tasks.tr("task.more", info=br.BT + "/task info " + n + br.BT, diff=br.BT + "/task diff " + n + br.BT)
        return "\n".join(lines + [more])
    wt = t.get("worktree") or ""
    base = t.get("base_branch") or (t.get("base") or "").split("/", 1)[-1]
    lines.append(tasks.tr("task.repo", repo=br.BT + br.display_path(t["repo"]) + br.BT))
    if not tasks.is_chat_task(t):   # 没开工、派活时也没写基准的：还不知道从哪条分支切出来，只说合并到哪，不拿“还没开工”当分支名
        target = br.BT + (t.get("target") or tasks.default_branch(t['repo'])) + br.BT
        lines.append(tasks.tr("task.cut_merge", base=br.BT + base + br.BT, target=target) if base else tasks.tr("task.merge_to", target=target))
        lines.append(tasks.tr("task.worktree", path=br.BT + br.display_path(wt) + br.BT) + ("" if wt and os.path.isdir(wt) else tasks.tr("task.worktree.gone") if t.get("session_started") or t.get("cleaned") else tasks.tr("task.worktree.later")))
    lines.append(tasks.tr("task.model_tools", label=tasks.model_label(t), n=t.get("tools", 0)))
    if exec_note := tasks.exec_request_text(t): lines.append(exec_note)
    if t.get("legacy"): lines.append(tasks.tr("task.legacy", n=t["legacy"]))
    if owner and t.get("forked_from"): lines.append(T('接着“{0}”负责人上次的会话干', tasks.thing_label(t.get('thing') or tasks.MAIN_THING)))
    if owner and private and not tasks.is_chat_task(t):
        full_path = lambda p: tasks.tr("path.private") if p and tasks.named_private(p) else p
        detail = [tasks.tr("path.detail_repo", path=full_path(t["repo"]))]
        if wt: detail.append(tasks.tr("path.detail_worktree", path=full_path(wt)))
        lines += br.fold_detail(detail, 8, title=tasks.tr("path.detail_head"))
    if t.get("verify"): lines.append(tasks.tr("task.verify", cmd=br.BT + t["verify"] + br.BT))
    box = tasks.inbox_items(t["id"])[-6:]
    if box: lines += [T('收件箱：')] + [f"i{x['n']} {tasks.inbox_kind_label(x['kind'])}" + T('（') + disp_word(x['who']) + T('）') + T('：') + (T('已取') if x['fetched'] else T('没取')) + (T('，') + tasks.ack_label(x['ack']) if x.get("ack") else "")
                                    for x in box]
    cmd, _ = tasks.attach_command(t) if t.get("session_started") and not t.get("clone") and not tasks.is_chat_task(t) else ("", "")
    if cmd:   # 终端接手：真命令（完整路径、会话号）只在主人私聊里给；同事和群里不给命令，只说主人能在私聊里拿到
        lines.append(tasks.tr("task.attach", cmd=br.BT + cmd + br.BT) if owner and private else tasks.tr("task.attach_owner_only", owner=br.owner_as(owner)))
    root = tasks.root_task(t)
    if full and root and tasks.is_need_root(root):
        nf = ef = None
        if isinstance(ev, dict) and ev.get("chat_type") == "group":
            _seen, pool, by_id = br.visible_pool(ev)
            _p, _b, nf, ef = tasks.group_task_filters(ev, pool=pool, by_id=by_id)
            root = tasks.root_task(t, _p, _b) or root
        lines.append(tasks.need_view(root, node_filter=nf, entry_filter=ef))
    return "\n".join(lines)


def fold_detail(lines, limit, more="", title=""):
    """折叠详情：先一行“折叠详情：”标记，后面是 present.fold 折过的行（超了留“还有 N 行”）。聊天里没有真正的折叠：
    标记以后的就是折叠的部分，首屏只看标记以前的——内部算术放这儿，别写进首屏。企微没有折叠，不调用它（见 why_text）。"""
    return [tasks.tr("fold.detail_head") + title] + tasks.present.fold(lines, limit, more)


sreg = tasks._mod("slash_registry")   # 命令面唯一登记表；帮助、分发、功能地图都从这里读
HELP_ORDER = sreg.HELP_ORDER
HELP_COMMANDS, HELP_GROUPS = sreg.help_tables()


def approval_token(verb):
    return tasks.present.approval_cmd(verb)


def slash_matches(text, cid):
    """分发认命令只走唯一登记表；后面的参数怎么解析仍由这条命令自己的实现负责。"""
    return sreg.matches(text, cid, approval_token, br.AMB["command"])


def slash_exact(text, cid):
    return text == slash_token(cid)


def slash_token(cid):
    return sreg.token(sreg.COMMAND_REGISTRY[cid], approval_token, br.AMB["command"])


DETAIL_CMDS = ("schedules", "schedule", "tasks", "task", "why", "allow", "team")   # team：各项目的事，事名可能是私聊里起的（thing_line 同一个口径）


def private_origin_task(t):
    """这件任务是不是私聊里发起的：只看服务补齐后的 origin，不看请求者身份。"""
    return bool(isinstance(t, dict) and tasks.origin_place(t.get("origin"), t)["chat_type"] == "p2p")


REF_SUBS = ("brief", "info", "diff", "cancel", "redo", "clean", "close", "reassign", "void", "move")   # /task 子命令：紧跟在后面的那一个参数是任务编号


def _detail_number(text):
    """带编号的明细命令、带编号的操作命令里写的是哪个任务编号；不是这类命令返回空串。
    操作命令（/task cancel|redo|clean|close|reassign|void|move 短名#N、/approve 短名#N、/reject 短名#N）后面还可以跟别的参数（oN、原因、--to 成员、文件名），
    只认子命令后面那一个编号：群里对私聊起源的任务做这些操作和看明细同一个口径。"""
    parts = text.split()
    if br.slash_matches(text, "tree") and len(parts) == 2 and tasks.parse_ref(parts[1]): return parts[1]
    if br.slash_matches(text, "why") and len(parts) in (2, 3) and tasks.parse_ref(parts[1]): return parts[1]
    if br.slash_matches(text, "task"):
        arg = parts[1:]
        if len(arg) == 1 and tasks.parse_ref(arg[0]): return arg[0]
        if len(arg) >= 2 and arg[0] in REF_SUBS and tasks.parse_ref(arg[1]): return arg[1]
    if any(br.slash_matches(text, c) for c in ("approve", "reject", "stop", "resume")) and len(parts) == 2 and tasks.parse_ref(parts[1]): return parts[1]
    return ""


def private_origin_node(t, pool=None, by_id=None):
    """这件任务本身，或者它所在的需求根，是不是私聊里发起的。"""
    root = tasks.root_task(t, pool, by_id) if t and not tasks.is_need_root(t) else t
    return bool(t and (br.private_origin_task(t) or (root and br.private_origin_task(root))))


def private_origin_ref(ref_text, pool=None, by_id=None):
    """这个编号指的任务，或者它所在的需求根，是不是私聊里发起的。"""
    t, cands = tasks.resolve(ref_text, tasks.all_tasks() if pool is None else pool)
    return br.private_origin_node(t, pool=pool, by_id=by_id)


def group_detail(ev, owner, text):
    """主人在群里发的明细命令、带编号的操作命令：清单类不带参数或只写 list 挡回私聊；带编号的若任务是私聊起源（这件或它所在的需求根）
    或别的群的，只回一句指路/拒绝，不执行、不回显编号；同号有本群候选和私聊候选时放行给下游 ambiguous 分清件数。
    不是这种返回 None。"""
    if not owner or ev.get("chat_type") == "p2p": return None
    parts = text.split()
    ref_text = _detail_number(text)
    if ref_text:
        seen, pool, by_id = br.visible_pool(ev)
        cpool = br.command_resolve_pool(ev, pool, by_id)
        t, cands = tasks.resolve(ref_text, cpool)
        if t:
            denied = br.group_read_denied(t, ev, pool=pool, by_id=by_id)
        elif len(cands) > 1:
            denied = ""
        else:
            denied = br.group_ref_denied(ref_text, ev, seen, pool, by_id)
        if denied and any(br.slash_matches(text, c) for c in ("stop", "resume")) and denied == tasks.tr("task.other_group_ref"):
            denied = tasks.tr("stop.other_group")
        return denied or None
    if len(parts) > 2 or (len(parts) == 2 and parts[1].lower() != "list"): return None
    if not any(br.slash_matches(text, c) for c in DETAIL_CMDS): return None
    return tasks.tr("owner.group_private", cmd=slash_token(parts[0].lstrip("/")))

def help_registry():
    """帮助系统的命令登记表和分组（测试用它核对每条命令都能从某一组找到）。"""
    return HELP_COMMANDS, HELP_GROUPS


def help_visible(cid, owner, p2p):
    """这条命令在当前身份、聊天和实例开关下能不能写进帮助。群里也讲群专用命令，但不暴露私聊内容命令。"""
    spec = HELP_COMMANDS[cid]
    if spec.get("owner") and not owner: return False
    if spec.get("private") and not p2p: return False
    if spec.get("tasks") and not br.TASKS_ON: return False
    if spec.get("ambient") and not br.AMB["enabled"]: return False
    if spec.get("decide") and not (br.CFG.get("decide") or {}).get("enabled"): return False
    return True


def help_usage(cid):
    kw = {"listen": br.AMB["command"]}
    if cid == "perm_decide":
        kw["decide"] = "|".join(tasks.present.approval_cmd(v) for v in ("allow", "always", "deny")) + " pN"
    elif cid in ("approve", "reject"):
        kw["cmd"] = tasks.present.approval_cmd(cid, tasks.tr("help.number"))
    return tasks.tr(HELP_COMMANDS[cid]["usage"], **kw)


def help_line(cid):
    return f"· {br.BT}{br.help_usage(cid)}{br.BT} {tasks.tr(HELP_COMMANDS[cid]['desc'])}"


def help_text(ev, owner, group_arg=""):
    """/help：首屏按“我想做什么”分组，每组一句话和一个例子；/help 组名 展开这一组。"""
    p2p = ev.get("chat_type") == "p2p"
    arg = (group_arg or "").strip()
    lines = []
    if not owner: lines += [tasks.tr("help.mate.rule1"), tasks.tr("help.mate.rule2")]
    groups = [g for g in HELP_ORDER if any(help_visible(c, owner, p2p) for c in HELP_GROUPS[g])]
    if not arg:
        lines.append(tasks.tr("help.intro"))
        for gid in groups:
            cid = next(c for c in HELP_GROUPS[gid] if help_visible(c, owner, p2p))
            label = tasks.plabel("help_group", gid)
            lines.append(tasks.tr("help.group_line", group=label, summary=tasks.tr("help.summary." + gid).rstrip("。."), example=tasks.tr("help.example", example=f"{br.BT}{br.help_usage(cid)}{br.BT}")))
        lines.append(tasks.tr("help.footer"))
        return "\n".join(lines)
    if arg.lower() in ("all", "全部"):
        lines.append(tasks.tr("help.all_head"))
        for gid in groups:
            lines.append(tasks.tr("help.detail_head", group=tasks.plabel("help_group", gid)))
            lines += [help_line(c) for c in HELP_GROUPS[gid] if help_visible(c, owner, p2p)]
        return "\n".join(lines)
    gid = tasks.i18n.canon("help_group", arg)
    if gid not in groups:
        names = join_words(tasks.plabel("help_group", g) for g in groups)
        return tasks.tr("help.none", arg=arg, groups=names)
    lines.append(tasks.tr("help.detail_head", group=tasks.plabel("help_group", gid)))
    lines += [help_line(c) for c in HELP_GROUPS[gid] if help_visible(c, owner, p2p)]
    lines.append(tasks.tr("help.footer"))
    return "\n".join(lines)


def join_words(xs):
    """给人看的并列清单连接符：中文用顿号，英文用逗号，不写死在代码里。"""
    return tasks.tr("misc.join").join(str(x) for x in xs if str(x))


def slash_candidates(owner, p2p):
    """打错斜杠命令时的候选：只从这个人、这个聊天场景当前可用的命令里出。"""
    out = []
    for cid, spec in HELP_COMMANDS.items():
        if not help_visible(cid, owner, p2p): continue
        first = br.help_usage(cid).split()[0]
        if first.startswith("/"): out.append(first)
        if cid == "perm_decide": out += [tasks.present.approval_cmd(v) for v in ("allow", "always", "deny")]
        out += spec.get("extra") or []
    return sorted(set(out), key=lambda x: (len(x), x))


def edit_distance(a, b, limit=2):
    """Levenshtein 编辑距离，只算到 limit；不像前缀、也不按相似度放宽。"""
    if abs(len(a) - len(b)) > limit: return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = i
        for j, cb in enumerate(b, 1):
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            cur.append(v); best = min(best, v)
        if best > limit: return limit + 1
        prev = cur
    return prev[-1]


FOREIGN_SLASH_WORDS = {"retry", "project", "helpme", "compact", "init", "login", "logout", "cost", "permissions"}


def typo_hits(token, cands):
    """只差一两个字符的候选。输入在已知命令后面多尾巴、或属于别的编程 CLI / 机器人常见命令时整体不猜。"""
    if any(token.startswith(c) for c in cands): return []
    if token[1:].lower() in FOREIGN_SLASH_WORDS: return []
    out = []
    for c in cands:
        if abs(len(token) - len(c)) > 2: continue
        d = edit_distance(token, c, 2)
        if d <= 2: out.append((d, len(c), c))
    return [c for _, _, c in sorted(out)[:2]]


KNOWN_SLASH_TOKENS = {tok for _cid, tok, _row in sreg.slash_rows(approval_token, "/listen")}   # 分发认得的斜杠词也从唯一登记表现算；旁听命令真正发到实例时由 slash_matches 用配置值


PATH_SLASH_PREFIXES = ("/tmp", "/home", "/etc", "/var", "/usr", "/opt")
ARG_WORD = re.compile(r"(?:--?[A-Za-z][A-Za-z0-9_-]*(?:[=:][^\s]+)?|(?=\S*[0-9_.,=:+@~/#-])\S+)")


def unknown_slash_token(text):
    """第一个词是不是命令样的斜杠词。路径开头不算；命令名在 plain() 里已统一成小写。"""
    words = text.split()
    if not words or not words[0].startswith("/"): return ""
    token = words[0]
    if text.startswith(PATH_SLASH_PREFIXES): return ""
    return token if re.fullmatch(r"/[a-z][a-z0-9_-]*", token) else ""


def prose_tail(rest):
    """斜杠词后面跟着的是正文：几个普通词连成一句话，不是命令参数。中文和中文标点也算正文。"""
    if not rest: return False
    if re.search(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff，。！？；：、“”‘’]", rest): return True
    words = rest.split()
    return len(words) > 1 and not all(ARG_WORD.fullmatch(w) for w in words)


def unknown_command(ev, text):
    """服务不认识的斜杠命令：当场说明，不伪装成普通消息交给主控。返回回执；不是斜杠命令返回 None。
    单独一个词、带参数样的东西，或有相近候选时按命令处理；没有相近候选、后面又接着正文的，照常交给主控。"""
    token = unknown_slash_token(text)
    if not token: return None
    if token in KNOWN_SLASH_TOKENS: return None   # 认识的命令写错参数由它自己的用法提示管；/tasks please 这类也照常给主控
    owner, private = br.is_owner(ev), ev.get("chat_type") == "p2p"
    hit = typo_hits(token, slash_candidates(owner, private))
    if not hit and prose_tail(text[len(token):].strip()): return None
    shown = join_words(hit)
    choices = tasks.tr("help.suggest", choices=shown) if hit else tasks.tr("help.unknown_help", help=br.BT + "/help" + br.BT)
    return tasks.tr("help.unknown_command", cmd=f"{br.BT}{token}{br.BT}", choices=choices, plain=tasks.tr("help.unknown_plain"))


def display_path(path):
    """要给人看的路径：私密路径不原文外露；其余统一走 present.short_path。"""
    return tasks.tr("path.private") if path and tasks.named_private(path) else tasks.present.short_path(path)


def welcome_next():
    """欢迎里的下一步按实例现状分：没项目先建负责人；有项目缺负责人先补；已有负责人就直接给对负责人说话的例子。"""
    try:
        M, tk = tasks.members, tasks._me()
        ps = sorted(M.display_projects(tk))
        if not ps: return tasks.tr("welcome.next_no_project")
        missing = [p for p in ps if not M.lead_of(tk, p)]
        listed = tasks.tr("welcome.projects", projects=join_words(ps))
        if missing: return tasks.tr("welcome.next_need_lead", projects=listed, project=missing[0])
        proj = ps[0]
        lead = M.display(M.lead_of(tk, proj))
        return tasks.tr("welcome.next_ready", projects=listed, lead=lead, project=proj)
    except Exception:
        br.log.exception("welcome next step failed")
        return tasks.tr("welcome.next_no_project")


WELCOME_SENT = set()


def _welcome_existing_use():
    """升级前这个实例已经用过没有：主人发过话的聊天记录（没写主人标记的老会话也算）、任一成员档案或任务。同事自己在群里聊过不算。"""
    try:
        for s in (br.sessions or {}).values():
            env = s.get("env") if isinstance(s, dict) else None   # 会话环境 [主人?, 私聊?, 聊天, 渠道]，每轮写一次
            if not env or env[0]: return True
    except Exception: br.log.exception("welcome existing sessions check failed")
    try:
        if tasks.members.any_member(tasks._me()): return True
    except Exception: br.log.exception("welcome existing members check failed")
    try:
        if tasks.all_tasks(): return True
    except Exception: br.log.exception("welcome existing tasks check failed")
    return False


def welcome_backfill():
    """老实例升级到带欢迎的版本：升级前已有主人聊天、成员或任务，启动时把“已欢迎”补上，第一条私聊不突然刷新手引导。"""
    path = os.path.join(br.STATE, "owner-welcome.json")
    if os.path.exists(path) or not _welcome_existing_use(): return False
    try: br.save(path, {"done": True, "at": time.time(), "channel": "preexisting"})
    except Exception:
        br.log.exception("owner welcome backfill not saved")
        return False
    return True


def owner_welcome(ev):
    """主人第一次私聊：服务自己发固定欢迎和下一步，只发一次；这句话本身仍按原路由交给主控或成员。"""
    if not br.is_owner(ev) or ev.get("chat_type") != "p2p" or ev.get("reply_chat") or not (ev.get("content") or "").strip(): return
    path = os.path.join(br.STATE, "owner-welcome.json")
    with br.lock:
        if path in WELCOME_SENT: return
        try:
            with open(path, encoding="utf-8") as f: st = json.load(f)
        except FileNotFoundError: st = {}
        except Exception:
            WELCOME_SENT.add(path)
            br.log.warning("owner welcome state unreadable; treating as already sent", exc_info=True)
            return
        if st.get("done"):
            WELCOME_SENT.add(path); return
        try: br.save(path, {"done": True, "at": time.time(), "channel": ev.get("channel")})
        except Exception:
            br.log.exception("owner welcome state not saved; welcome not sent")
            return
        WELCOME_SENT.add(path)
        text = tasks.tr("welcome.body", name=br.NAME, next=welcome_next())
        ev["welcome_sent"] = True
        try: br.reply(ev, text, br.in_topic(ev), key="welcome")
        except Exception:
            br.log.exception("owner welcome not sent")
            return


def has_control_chars(v):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in v)


def project_init_command(ev, text, owner):
    """/projects init <仓库路径> [成员名]：主人私聊里一步建好成员并指定项目主负责人。先验完再写；后半步失败就撤回新成员。
    不写成员名：服务从内置名字表里取一个没被占用的，回执里写明（不再是“<项目>负责人”这种占位名）。"""
    m = re.match(r"\A/projects\s+init(?:\s+([\s\S]*))?\Z", text)
    if not m: return None
    if not owner: return tasks.tr("project_init.no_perm", owner=br.owner_as(False))
    if ev.get("chat_type") != "p2p": return tasks.tr("project_init.not_private")
    usage = tasks.tr("project_init.usage")
    try: parts = shlex.split(m.group(1) or "")
    except ValueError: return usage
    if len(parts) not in (1, 2) or any(has_control_chars(x) for x in parts): return usage
    repo, err = tasks.check_repo(parts[0])
    if err: return tasks.tr("project_init.bad_repo", err=err)
    tk, M = tasks._me(), tasks.members
    proj = M.proj_of(tk, repo)
    if not proj or has_control_chars(proj): return usage
    if perr := M.projects_file_error(tk): return tasks.tr("project_init.project_file_bad", err=perr)
    alias_owner = M._projects_cached(tk)[2].get(proj, "")
    if alias_owner and proj not in M.pload(tk): return tasks.tr("project.cmd.alias_in_use", name=proj, project=alias_owner)
    lead = M.lead_of(tk, proj, repo)
    if lead: return tasks.tr("project_init.exists", project=proj, lead=M.display(lead))
    auto = len(parts) == 1
    name = M.pick_name(tk) if auto else parts[1]
    if not name: return tasks.tr("member.names_used_up")
    if M.name_problem(tk, name): return tasks.tr("project_init.bad_name")
    if M.taken(tk, name): return tasks.tr("project_init.name_taken", name=name)
    origin = tasks.origin_from({"channel": ev.get("channel"), "chat_type": ev.get("chat_type"), "chat_id": ev.get("chat_id"), "message_id": ev.get("message_id"), "key": br.session_key(ev)})
    ctx = {"by": br.OWNER_NAME, "project": "", "write": True, "notify": lambda x: None,
           "creator": {"owner": True, "private": True, "name": br.OWNER_NAME, "origin": origin}}
    ok, msg = M.command(tk, "member", {"do": "add", "name": name, "repo": repo, "intro": tasks.tr("project_init.intro", project=proj), "objective": tasks.tr("project_init.objective")}, ctx)
    if not ok: return tasks.tr("project_init.member_failed", msg=msg)
    made = M.by_name(tk, name) or {}
    shown = M.display(made) if made else name   # 键可能和名字不一样（同名的前辈退场了还占着键）：后面一律按名字找、按键撤回
    try: ok, msg = M.command(tk, "project", {"do": "set", "project": proj, "member": shown}, ctx)
    except Exception as e:
        br.log.exception("project lead assignment failed")
        ok, msg = False, tasks.tr("error.internal_short")
    if ok:
        return tasks.tr("project_init.success", project=proj, name=shown, repo=br.display_path(repo)) + ((" " if tasks.LANG == "en" else "") + tasks.tr("member.auto_named", name=shown) if auto else "")
    try: rolled = M.rollback_add(tk, made.get("name", name), made.get("created") or 0)
    except Exception:
        br.log.exception("rollback of project-init member failed")
        rolled = False
    key = "project_init.rolled_back" if rolled else "project_init.rollback_failed"
    return tasks.tr(key, name=shown, msg=msg)


def usage_text():
    """/usage：各家智能体的额度（#95）。Claude 用服务存的快照；配了的别家各自去查，查不到写原因。"""
    ag, out = tasks.agents, []
    for name, cls in ag.AGENTS.items():
        info = ag.profile(tasks._me(), name, probe=False)
        if name != "claude" and not (info.get("configured") or info.get("discovered")): continue
        try: u = cls(info.get("conf") or {}).usage(tasks)
        except Exception as e: u = {"ok": False, "windows": [], "note": tasks.tr("error.internal_short")}
        lab = getattr(cls, "label", name)
        if not u.get("ok"): out.append(lab + T('：') + (u.get('note') or T('查不到'))); continue
        out.append(lab + T('：') + T('；').join(T('{0} 剩 {1}%', w['name'], round(w['left'] * 100)) + (T('（{0} 刷新）', tasks.tzfmt('%m-%d %H:%M', w['resets_at'])) if w.get("resets_at") else "") for w in u["windows"]))
    return "\n".join([T('各家额度：')] + out)


def model_command(args, private=True):
    """/model：看或换主控、某个任务用的智能体、模型、思考档。服务自己办，不花额度。"""
    if not args:
        ctrl_key = next(iter(tasks.RUNTIME_LAYERS))
        def line(n):
            shown = tasks.plabel("layer", "ctrl") if n == ctrl_key else n
            if n != ctrl_key: return shown + T('：') + tasks.tier_label(tasks.runtime(tasks.RUNTIME_LAYERS[n]))
            eff = br.ctrl_effective()
            return shown + T('：') + tasks.tier_label(eff['runtime']) if eff.get("ok") else tasks.tr("model.ctrl_no_agent")
        live = [tasks.ref(t) + T('：') + tasks.model_label(t) for t in tasks.all_tasks() if t["status"] in tasks.ACTIVE][:10] if private else []   # 群里不列在干的任务（编号）：可能是私聊里派的
        yes, no = [], []
        for name, cls in tasks.agents.AGENTS.items():
            info = tasks.agents.profile(tasks._me(), name, probe=False)
            if not info["usable"]: no.append(cls.label + T('（') + name + T('）')); continue
            if getattr(cls, "builtin", False): yes.append(cls.label + T('（') + name + T('）')); continue
            yes.append(cls.label + T('（') + name + T('，') + (T('配置模型 ') if info.get('model_source') == 'config' else '') + info['model'] + T('）'))
        return "\n".join([line(ctrl_key)] + ([T('在干的任务：')] + live if live else [])
                          + [T('能选的智能体：'), T('可用：') + T('、').join(yes), T('还没配置：') + (T('、').join(no) if no else T('没有')),
                             T('Claude 模型别名：{0}（也可以写 claude- 开头的完整名字）', T('、').join(tasks.MODELS)),
                             T('思考档：{0}', T('、').join(tasks.EFFORTS)),
                             tasks.tr("model.usage")])
    who, rest = args[0], args[1:]
    if tasks.i18n.canon("layer", who) == "ctrl": who = next(iter(tasks.RUNTIME_LAYERS))
    mem = tasks.members.by_name(tasks._me(), who)
    if mem and mem.get("status") == "active" and who not in tasks.RUNTIME_LAYERS:
        if not private: return T('给成员定模型只能在主人私聊里发。')
        if len(rest) not in (2, 3): return T('写法：{0}/model <成员名> <智能体> <模型> [思考档]{1}', br.BT, br.BT)
        ok, msg = tasks.members.set_model_owner(tasks._me(), who, rest[0], rest[1], rest[2] if len(rest) > 2 else "")
        return msg
    kv, err = tasks.parse_tier(rest)
    if err: return err
    if who in tasks.RUNTIME_LAYERS:
        cur = tasks.runtime(tasks.RUNTIME_LAYERS[who])
        ag = kv.get("agent") or (cur.get("agent") if "agent" not in kv else "")
        if not ag and "agent" not in kv:
            eff0 = br.ctrl_effective()
            if eff0.get("ok"): ag = eff0["runtime"].get("agent") or ""
        info, conf = None, {}
        if ag:
            cls = tasks.agents.AGENTS.get(ag)
            want_model = kv.get("model") or ""
            carry_model = (cur.get("model") or "") if cur.get("agent") == ag else ""
            eff_model = want_model or carry_model
            info0 = tasks.agents.profile(tasks._me(), ag, probe=False)
            info = info0
            if not getattr(cls, "builtin", False) and not callable(getattr(cls, "chat", None)): return tasks.tr("model.no_chat_adapter", agent=ag, who=who)
            if eff_model and not info0.get("usable") and info0.get("status") == "no_model":
                trial = tasks.agents.profile(tasks._me(), ag, probe=False, assume_model=eff_model)
                if trial.get("usable"): info = trial
            if not info["usable"]: return tasks.agents.refusal(info, T('，先不换'))   # 原因、先不换、怎么办（没装给装法，没登录给登录命令）
            if not getattr(cls, "builtin", False) and eff_model:
                current = info0.get("base_model") or info0.get("model")
                if want_model and current and want_model != current:
                    return T('模型由主人定：{0} 当前用 {1}。要换模型，主人发 /agents default。', info.get('label') or ag, current)
                if eff_model != current:
                    rows = {m["id"]: m for m in tasks.agents.legal_model_rows(info)}
                    if eff_model not in rows:
                        choices = T('、').join(list(rows)[:5]) or T('没有可选项')
                        return tasks.tr("agents.bad_model", model=eff_model, label=info.get("label") or ag, choices=choices)
            conf = info["conf"]
        if "agent" in kv:   # 换智能体（换回缺省那家也算）：当场核对这家的规则文件装不装得下，装不下就不换。回执说了“换成”，下一轮就得真能开工
            target = kv["agent"]
            if not target:
                d0 = tasks.agents.default_for(tasks._me(), "ctrl_chat")
                target = d0["agent"] if d0.get("ok") else ""
            if refusal := br.rules_refusal(target, who): return refusal
        if "agent" in kv and (kv["agent"] or "claude") != (cur["agent"] or "claude") and "model" not in kv: kv["model"] = ""   # 换了智能体，原来的模型名对它没意义
        if ag and ag != "claude" and "effort" not in kv and not cur["effort"] and conf.get("effort"): kv["effort"] = str(conf["effort"])   # 这家配了思考档：没明说的按配置跑
        r = tasks.set_runtime(tasks.RUNTIME_LAYERS[who], br.OWNER_NAME, T('主人用 /model 换的'), **kv)
        shown = br.ctrl_effective()
        disp_who = tasks.plabel("layer", "ctrl") if who in tasks.RUNTIME_LAYERS else who
        out = T('{0}换成 {1}，下一轮生效。', disp_who, tasks.tier_label(shown['runtime'])) if shown.get("ok") else tasks.tr("model.reset_default", who=disp_who)
        prefix = ""
        if kv.get("agent") == "":
            if shown.get("ok"):
                br.rotate_ctrl_sessions(shown["runtime"]["agent"])
                cls = tasks.agents.AGENTS.get(shown["runtime"]["agent"])
                prefix = BACK_CLAUDE if getattr(cls, "builtin", False) else tasks.tr("model.back_to_agent", label=getattr(cls, "label", shown["runtime"]["agent"]), name=shown["runtime"]["agent"])
            else:
                br.rotate_ctrl_sessions("")
                prefix = tasks.tr("model.back_to_none")
        elif (r["agent"] or "claude") == "claude" and (cur["agent"] or "claude") != "claude":
            prefix = BACK_CLAUDE
        return prefix + ((" " if tasks.LANG == "en" and prefix else "") + out)
    t, cands = tasks.resolve(who, tasks.all_tasks())
    if not t: return br.ambiguous(who, cands, not private) if len(cands) > 1 else tasks.tr("model.no_target", target=who, ctrl=tasks.plabel("layer", "ctrl"))
    before = t.get("agent") or "claude"
    e = br.ctl_retier(t, " ".join(rest), T('主人用 /model 换的'), br.OWNER_NAME, False)
    if e: return e
    after = tasks.load(t["id"])
    reset = any(w.strip().lower() in ("默认", "default", "reset") for w in rest)
    back = (after.get("agent") or "claude") == "claude" and (before != "claude" or reset)
    if back:
        d = tasks.agents.default_for(tasks._me(), "task_run")
        cls = tasks.agents.AGENTS.get(d.get("agent") or "")
        if d.get("ok") and getattr(cls, "builtin", False): prefix = BACK_CLAUDE
        elif d.get("ok"): prefix = tasks.tr("model.back_to_agent", label=getattr(cls, "label", d.get("agent") or ""), name=d.get("agent") or "")
        else: prefix = tasks.tr("model.back_to_none")
    else:
        prefix = ""
    return prefix + (" " if tasks.LANG == "en" and prefix else "") + T('{0} 换成 {1}，下一轮生效。', tasks.ref(after), tasks.model_label(after))


class CARD_ONLY:
    """服务命令已经用卡片自足地回答了：bridge_turns 不再补一条文字回执。"""


def _display_question(kind, text, data=None):
    """一条纯展示提问：正文由调用处既有的文字版给出；渠道层按 kind 拼迁移前的卡片。按钮的中立形状从卡片界面的同一份按钮关系取。"""
    data = dict(data or {})
    return {"id": kind, "kind": kind, "title": "", "body": [], "tone": "info",
            "options": br.channels.card_ui().question_options(kind, data), "hint": "", "text": text, "data": data, "fallback": False}


def service_command(ev):
    """/help、/status、/upgrade：服务自己答，不经过 Claude，不花 token。不是这些就返回 None。"""
    text, owner = br.plain(ev), br.is_owner(ev)
    private = ev.get("chat_type") == "p2p"
    r = br.perm_command(ev, text, owner)   # 4.1：权限请求 /allow /always /deny /perms，/approve /reject 带 pN 和老编号的
    if r is not None: return r
    if r := br.project_init_command(ev, text, owner): return r
    m_help = re.match(r"^" + re.escape(slash_token("help")) + r"(?:\s+(\S+))?\s*$", text)
    if m_help:
        out = br.help_text(ev, owner, m_help.group(1) or "")
        if private and not m_help.group(1):
            try:
                ch = br.channels.of(ev)
                q = _display_question("more", out, {"owner": owner})
                if ch.caps.cards and ch.can_card(q): ch.ask(q, {"chat_id": ev.get("chat_id")})
            except Exception: br.log.exception("help card failed")
        return out
    if slash_exact(text, "persona"):
        if not owner: return br.owner_refusal(text.split()[0])
        ls = tasks.persona_list()
        return (T('常驻提示词：\n') + "\n".join("· " + x for x in ls) if ls else T('还没有常驻提示词。')) + T('\n文件在实例的 prompts/ 下（角色/名字.md、项目/短名.md），也可以直接让我改。')
    if br.slash_matches(text, "model"):
        if not owner: return br.owner_refusal(text.split()[0])
        return br.model_command(text[len(slash_token("model")):].split(), private)
    if slash_exact(text, "usage"):
        if not owner: return br.owner_refusal(text.split()[0])
        return br.usage_text()
    qr = br.quota_command(ev, text)
    if qr is not None: return qr
    news_cid = next((c for c in ("updates", "decide", "retro") if br.slash_matches(text, c)), "")
    if news_cid:
        if not owner: return br.owner_refusal(text.split()[0])
        if ev.get("chat_type") != "p2p": return T('请在私聊里发。')
        if news_cid == "decide":
            arg = text[len(slash_token("decide")):].strip().lower()
            if arg not in ("", "detail"): return tasks.tr("decide.usage")
            if arg == "detail": return dm.report("ambient", dm.conf(br.CFG.get("decide"), "ambient")) + "\n" + dm.report_task({t["id"]: t for t in tasks.all_tasks()}, dm.conf(br.CFG.get("decide"), "task"))
            lines = [tasks.tr("decide.summary_head")]
            for point in ("ambient", "task"):
                cfg = dm.conf(br.CFG.get("decide"), point)
                mode = cfg.get("mode") or "off"
                lines.append("· " + tasks.tr("decide.summary_line", point=tasks.tr("decide." + point), mode=tasks.tr("decide.mode." + mode), mean=tasks.tr("decide.mean." + ("off" if mode == "off" else mode + "." + point))))
                recorded = dm.rows(point)
                fb = sum(bool(r.get("fallback")) for r in recorded)
                if fb:
                    normal = [r for r in recorded if not r.get("fallback")]
                    lines.append("· " + tasks.tr("decide.summary_fallback", n=fb, judged=len(normal), errors=sum(bool(r.get("error")) for r in normal)))
            return "\n".join(lines + [tasks.tr("decide.detail_hint")])
        if news_cid == "retro":
            parts, analyze, full, days, bad = text.split()[1:], False, False, None, False
            for w in parts:
                if tasks.i18n.canon("review", w): analyze = True
                elif tasks.i18n.canon("scope", w) == "all": full = True
                elif w.isdigit() and days is None: days = int(w)
                else: bad = True
            if bad: return tasks.tr("retro.usage")
            days = max(1, min(365, days or retro.conf(br.CFG)["days"]))
            if analyze:
                if not tasks.agents.default_for(tasks._me(), "retro").get("ok"): return br.retro_run(days)
                return T('在分析，几分钟后发你。') if br.retro_go(days, f"retro-{ev.get('message_id')}") else T('正在分析，别重复发。')
            out = retro.report(retro.pick(br.retro_rows(), br.load(br.RETRO_LABELS, {}), days), days, full=full, cont=lambda t: tasks.members.container_of_task(tasks._me(), t))
            return out if full else out + "\n" + tasks.tr("retro.summary_hint")
        return updates.command(text, br.META, br.owner_say, lambda: br.upgrade_request(ev))
    if br.slash_matches(text, "agents"):   # 底层 Agent 程序的版本和一键更新（S8）：只有主人
        if not owner: return br.owner_refusal("/agents")
        if not private: return T('请在私聊里发。')
        out = br.agents_command(text, owner)
        if slash_exact(text, "agents"):
            try:   # 有能更新的：另发一张带“更新”按钮的卡片；卡片出不来不影响后面的文字
                ch = br.channels.of(ev)
                if ch.caps.cards:
                    rows = br.agents_card()
                    q = _display_question("agents_update", out, {"rows": rows})
                    if ch.can_card(q): ch.ask(q, {"chat_id": ev.get("chat_id")})
            except Exception: br.log.exception("agents card not sent")
        return out
    if br.slash_matches(text, "status"):
        if not owner: return br.owner_refusal("/status", "view")
        if not private: return tasks.tr("owner.group_private", cmd="/status")
        arg = text[len(slash_token("status")):].strip()
        if not arg: return br.status_text(ev)
        try: return tasks.diag_text("" if arg == "log" else arg)
        except LookupError as e: return str(e)
    if slash_exact(text, "webhook_list"):
        if not owner: return br.owner_refusal("/webhook", "view")
        if not private: return tasks.tr("owner.group_private", cmd="/webhook")
        return br.hook_command("list", {}, by=br.OWNER_NAME)[1]
    parts = text.split()
    full_list = len(parts) == 2 and parts[0] == slash_token("members") and tasks.i18n.canon("scope", parts[1]) == "all"   # 文字版的全部介绍（成员多时卡片每人只写一行）
    if full_list: text = slash_token("members")
    if br.slash_matches(text, "member_rename"):   # /member rename 旧名字 新名字：主人给成员改名（#134）；/member alias、/member unalias 加删别名，服务直接办，不经模型
        if re.match(r"^/member\s+(?:alias|unalias)(?:\s|$)", text):
            if not owner or not private: return tasks.tr("member.alias_owner", owner=br.owner_as(False))
            m = re.match(r"^/member\s+(alias|unalias)\s+(\S+)\s+(\S+)\s*$", text)
            if not m: return tasks.tr("member.usage")
            fn = tasks.members.alias_add if m.group(1) == "alias" else tasks.members.alias_remove
            return fn(tasks._me(), m.group(2), m.group(3), by=br.OWNER_NAME)[1]
        if not owner: return tasks.tr("member.rename_owner", owner=br.owner_as(False))
        if not private: return tasks.tr("member.rename_private")
        m = re.match(r"^/member\s+rename\s+(\S+)\s+(\S+)\s*$", text)
        if not m: return tasks.tr("member.usage")
        return tasks.members.rename(tasks._me(), m.group(1), m.group(2), by=br.OWNER_NAME)[1]
    if any(slash_exact(text, c) for c in ("members", "projects", "todo")):   # 5.0：成员名单、项目、等我处理的事。里面有内部信息，只给主人，只在私聊
        if not owner: return br.owner_refusal(text, "view")
        if not private: return tasks.tr("owner.group_private", cmd=text)
        if full_list: return br.members_text()
        if text == "/todo": return br.need_text(br.need_list())
        if text == "/projects" and (bad := tasks.members.projects_file_problem(tasks._me())): return bad
        ch = br.channels.of(ev)
        text_out = None
        if ch.caps.cards:   # 渠道有卡片就发卡片（成员卡片上有“对话”按钮），文字版给没卡片和卡片发不出去的时候
            try:
                facts = br.members_facts() if text == "/members" else br.projects_facts()
                text_out = br.members_text(facts) if text == "/members" else br.projects_text(facts)
                q = _display_question("members" if text == "/members" else "projects", text_out, {"rows": facts})
                if ch.can_card(q) and ch.ask(q, {"chat_id": ev.get("chat_id")}).get("how") == "card":
                    if not ch.roster_card_companion(): return br.CARD_ONLY
                    return tasks.tr("menu.members_sent") if text == "/members" else T('上面是名单。')
            except Exception: br.log.exception("%s card failed", text)
            if text_out is not None: return text_out
        return br.members_text() if text == "/members" else br.projects_text()
    if br.slash_matches(text, "upgrade"):
        if not owner: return br.owner_refusal("/upgrade")
        if not private: return T('升级请在私聊里发。')
        return br.upgrade_request(ev)
    return None


def task_command(ev):
    """/tasks、/task …、/team、/approve、/reject、#N 补充。不是这些就返回 None，照常交给 Claude。"""
    if ev.get("no_route"): return None   # 服务改交主控的话不照编号、斜杠再截一次：整轮给主控判
    text = br.plain(ev)
    owner = br.is_owner(ev)
    if (bounced := br.group_detail(ev, owner, text)) is not None: return bounced   # 群里主人的明细清单：挡回私聊
    usage = tasks.tr("task.usage", bt=br.BT, clean=tasks.tr("task.usage.clean", bt=br.BT) if owner else "")
    v2 = br.v2_command(ev, text, owner)
    if v2 is not None: return v2
    seen, pool, by_id = br.visible_pool(ev)
    cpool = br.command_resolve_pool(ev, pool, by_id)
    if slash_exact(text, "tasks"):
        mine = [t for t in seen if not t.get("superseded_by")]   # 被顶替的旧尝试不列成一行：看 /task、/tree 里折叠的那一行
        return br.tasks_text(mine, own_only=not owner)
    if br.slash_matches(text, "tree"):
        arg = text[len(slash_token("tree")):].split()
        if len(arg) != 1 or not tasks.parse_ref(arg[0]): return tasks.tr("tree.usage.slash")
        t, err = br.find_task(arg[0], cpool, br.in_group(ev), ev=ev)
        if not t: return err
        root = t if tasks.is_need_root(t) else tasks.root_task(t, pool, by_id)
        if not root: return tasks.tr("tree.usage.slash")
        nf = ef = None
        if ev.get("chat_type") == "group":
            _p, _b, nf, ef = tasks.group_task_filters(ev, pool=pool, by_id=by_id)
        return tasks.tree_full_text(root, pool=pool, node_filter=nf, entry_filter=ef)   # 树加下面的原话和追加（约定 4.5 第 23 句）
    if slash_exact(text, "undo"): return task_undo(ev, owner)   # /undo：撤回最近一次归属的那条原话，改交主控（约定 4.5 第 15 句）
    if br.slash_matches(text, "task"):
        arg = text[len(slash_token("task")):].split()
        if arg and arg[0] in ("move", "void"): return task_move_void(arg, ev, owner)   # /task move 短名#R oN 短名#K|new；/task void 短名#R oN [原因]
        if arg and arg[0] == "diff" and len(arg) >= 2 and tasks.parse_ref(arg[1]):   # /task diff 短名#N [文件]（#107）
            t, err = br.find_task(arg[1], cpool, br.in_group(ev), ev=ev)
            if not t: return err
            return br.diff_text(t, " ".join(arg[2:]))
        if arg and arg[0] == "reassign":   # /task reassign 短名#N --to 成员
            if len(arg) != 4 or arg[2] != "--to" or not tasks.parse_ref(arg[1]): return tasks.tr("tree.reassign.usage")
            return task_reassign(arg[1], arg[3], ev, owner)
        if arg and arg[0] == "redo" and len(arg) >= 2 and tasks.parse_ref(arg[1]):   # /task redo 短名#N [理由]
            t, err = br.find_task(arg[1], cpool, br.in_group(ev), ev=ev)
            if not t: return err
            if not br.can_steer(t, ev, pool=pool, by_id=by_id): return br.owner_refusal(tasks.tr("owner.clean_worktree"), "do")   # 和 /task clean 同一种拒绝：只有主人、派活人
            who = ev.get("sender_name") or (br.OWNER_NAME if owner else str(ev.get("sender_id") or ""))
            new, e = tasks.redo_node(t, " ".join(arg[2:]), who)
            if e: return f"{tasks.ref(t)} {e}"
            done = "tree.redo.root_done" if tasks.is_need_root(t) else "tree.redo.done"
            return tasks.tr(done, ref=tasks.ref(t), new=tasks.ref(new)) + tasks.redo_tier_note(new)
        archive = len(arg) == 3 and arg[0] == "clean" and tasks.i18n.canon("clean_mode", arg[2]) == "archive"   # /task clean 短名#N 存档后清（英文 archive）
        if archive: arg = arg[:2]
        if not arg or len(arg) > 2 or (len(arg) == 2 and arg[0] not in ("brief", "cancel", "clean", "close", "info")) or not tasks.parse_ref(arg[-1]):
            return usage
        t, err = br.find_task(arg[-1], cpool, br.in_group(ev), ev=ev)
        if not t: return err
        n = tasks.ref(t)
        if len(arg) == 1: return br.task_detail(t, owner, ev=ev)
        if arg[0] == "info": return br.task_detail(t, owner, True, private=ev.get("chat_type") == "p2p", ev=ev)
        if arg[0] == "brief": return T('{0} {1} 的任务书：\n{2}', n, t['title'], t['brief'])
        if arg[0] == "close":
            if not owner: return br.owner_refusal(tasks.tr("tree.owner_only", owner=br.owner_as(False)), "do")
            closed, close_err = tasks.close_need_root(t)
            return tasks.close_need_text(closed) if closed else close_err
        if arg[0] == "cancel":
            if not br.can_steer(t, ev, pool=pool, by_id=by_id): return T('{0} 不是你派的，取消找{1}或{2}。', n, t['requester']['name'], br.owner_as(False))
            no = br.cancel_no(t)
            if no: return f"{n} {no}" + T('。')
            moved, target, stopped = br.cancel_task(t)
            return T('{0} 停了。', n) + "".join(x if x.endswith(("。", "！", "？", ".", "!", "?")) else x + T('。') for x in br.cancel_notes(t, moved, target, stopped)) + (T('分支 {0}{1}{2} 留着。', br.BT, t['branch'], br.BT) if t.get("session_started") else "")   # 收尾标点按语言：英文译文自带句点的不再加
        if not owner: return br.owner_refusal(tasks.tr("owner.clean_worktree"), "do")
        if t["status"] in tasks.ACTIVE: return T('{0} 还没结束。', n)
        if not t.get("worktree"):   # 需求根这类没开工的：没有工作区，直接回人话，不去调 remove_worktree
            if archive: return T('{0} 这件还没开工，没有工作区可存档。', n)
            return T('{0} 还没开工，没有工作区可清理。', n)
        sha = ""
        if archive and not t.get("branch"): return T('{0} 这件还没开工，没有工作区可存档。', n)   # 需求根这类没开工的：没有工作区，谈不上存档
        if archive:   # 先存档：存不成就不删
            sha, why = tasks.archive_wip(t)
            if why: return T('{0} 的改动没存成档，工作树没删：{1}', n, why)
            if sha: tasks.update(t["id"], archive_sha=sha)   # 删除这步失败也能在补做和重复清理时说出当时的存档提交
        archived = sha or t.get("archive_sha") or ""
        ok, err = tasks.remove_worktree(t)
        if ok: tasks.update(t["id"], cleaned=True)
        if ok and err:   # 工作区已经清过了（上次清的，或者从来没用上）：不再说没删成，分支留没留照实说
            branch = t.get("branch") or ""
            left = bool(branch and t.get("repo")) and tasks.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + branch).returncode == 0
            out = T('{0} 的工作区已经清过了', n) + (T('，改动已存成存档提交 {0}', archived) if archived else "")
            return out + (T('（分支 {0} 还在）', branch) if left else T('，分支也不在了'))
        if ok and archived: return T('{0} 的改动存成了存档提交 {1}，工作树删了，分支 {2} 留着。', n, archived, t.get("branch") or "")
        if ok: return T('{0} 的工作树删了，分支留着。', n)
        dirty = tasks.uncommitted(t)   # git 因为没提交的改动拒删：说人话、列文件、给两条路，不回它的原话（用户入口没有 --force）
        if dirty and sha: return T('{0} 的改动存成了存档提交 {1}，工作树没删成：换人前留下的那一份里还有没提交的改动（{2}）。让负责人提交它，再清一次。', n, sha, tasks.uncommitted_text(dirty))
        if dirty:
            return T('{0} 的工作树没删：工作区里有没提交的改动（{1}）。让负责人提交，或者发 {2}/task clean {0} 存档后清{3}：服务先把改动存成任务分支上的一个存档提交，再删工作树。',
                      n, tasks.uncommitted_text(dirty), br.BT, br.BT)
        return T('{0} 的改动存成了存档提交 {1}，工作树没删成：{2}', n, sha, err) if sha else T('{0} 的工作树没删，分支也没动：{1}', n, err)
    if slash_exact(text, "team"):
        if not owner: return br.owner_refusal("/team", "view")
        return br.team_view()
    m = br.APPROVE_RE.match(text)
    if m: return br.task_approve(ev, m.group(1) == br.APPROVE_CMD, m.group(2))
    for v in ("approve", "reject"):
        tok = tasks.present.approval_cmd(v)
        if text == tok or (text.startswith(tok) and len(text) > len(tok) and text[len(tok)].isspace()):
            return T('用法：{0}{1} 短名#N{2}', br.BT, tok, br.BT)
    m = br.FOLLOW_RE.match(text)
    if m and owner:   # 主人的话直接转给任务；没有这个任务（议题号、“问题#3”）就照常交给聊天，不吞
        t, cands = tasks.resolve(m.group(1), cpool)
        if t and ev.get("chat_type") == "group" and br.private_origin_node(t, pool=pool, by_id=by_id): return tasks.tr("task.private_origin_group")
        if t: return br.task_follow(ev, t, m.group(2).strip())
        if len(cands) > 1: return br.ambiguous(m.group(1), cands, br.in_group(ev), ev=ev)
        if ev.get("chat_type") == "group":
            denied = br.group_ref_denied(m.group(1), ev, seen, pool, by_id)
            if denied: return denied
    if t := br.mid_task(ev, text):   # 句中点名的 短名#N 在本实例里解析得到才优先于成员名前缀和 /talk 的当前根（约定 4.5 第 12 句、裁定 7、MR3 复审后 1）；解析不到的是普通文字
        mp = br.member_prefix(ev)
        return br.task_follow(ev, t, mp[1] if mp else text)   # 成员名前缀仍是路由记号，剥掉；/talk、无前缀的整句逐字进
    return br.unknown_command(ev, text)   # 不像已有命令的照旧交给主控：它决定转不转、怎么转（[任务指令]），见 chat_followups


def sibling_container(s):
    """一条事档案现在归哪个项目容器：线档案按线的仓库，普通事按最近任务的仓库和记录短名；找不到任务时退回档案键原来的仓库名。"""
    tk, M = tasks._me(), tasks.members
    repo = (s.get("line") or {}).get("repo") or ""
    if repo:
        c = M.container_of_repo(tk, repo)
        if c: return c
    last = next((x for x in (tasks.load(tid) for tid in reversed(s.get("tasks") or [])) if x), None)
    if last:
        c = M.container_of_task(tk, last)
        if c: return c
    return str(s.get("project") or "").rsplit("-", 1)[0]


def stale_task(t):
    """这条活是不是同名重建前老项目的（撤掉再同名重建）：它现在归的项目条目记着重建时间（at），活最后动得比它早就是。
    /tasks、/team 共用这一条过滤（看板 team.board 里是同一条规矩）。"""
    ent = tasks.members.pload(tasks._me()).get(tasks.members.container_of_task(tasks._me(), t) or "") or {}
    return bool(ent.get("at")) and (t.get("updated") or 0) < float(ent["at"])


def stale_sibling(s):
    """一件事项档案是不是同名重建前老项目的：做过的活全是老的，或者一件没做过、最后动得比重建早。"""
    ts = [x for x in (tasks.load(tid) for tid in s.get("tasks") or []) if x]
    if ts: return all(br.stale_task(x) for x in ts)
    ent = tasks.members.pload(tasks._me()).get(br.sibling_container(s) or "") or {}
    return bool(ent.get("at")) and (s.get("last_used") or s.get("updated") or 0) < float(ent["at"])


def team_view():
    """角色和各项目上的事：谁在负责、做到哪。"""
    rs = tasks.roles()
    out = [T('角色：') + (T('、').join(tasks.role_label(r["name"]) for r in rs.values()) or T('没有（实例的 roles/ 目录是空的）'))]
    sibs = [s for s in tasks.all_siblings() if not br.stale_sibling(s)]   # 撤掉再同名重建：老项目的事不带进新项目，跟 /tasks 一个口径
    if not sibs: return tasks.tr("empty.team")
    out.append(T('各项目的事（最近动过的在前）：'))
    for s in sorted(sibs, key=lambda s: -s.get("last_used", 0))[:15]:
        m = int((time.time() - (s.get("last_used") or s.get("updated") or time.time())) / 60)
        now_ = br.short((s.get("now") or "").splitlines()[0], 40) if s.get("now") else ""
        thing = s.get("thing") or tasks.MAIN_THING
        if str(thing).startswith(tasks.members.MEMBER_THING_PREFIX):
            mn = str(thing)[len(tasks.members.MEMBER_THING_PREFIX):]   # 成员的键（不随改名变）
            mm = tasks.members.get(tasks._me(), mn) or {}
            if mm.get("status") == "retired": continue   # 退场成员名下的事已经收了，不再列
            if mm.get("temp") or mn.startswith(tasks.members.TEMP_NAME_PREFIX):
                doing = ""
                hit = re.search(re.escape(tasks.members.TEMP_INTRO_MARK) + r"\s*(.+)$", mm.get("intro") or "")
                if hit: doing = hit.group(1).strip()
                if not doing and (mm.get("about") or "").startswith(tasks.members.TEMP_ABOUT_PREFIX): doing = mm["about"].split("：", 1)[1].strip()
                if not doing: doing = s.get("goal") or ""
                if not doing:
                    last = next((x for x in (tasks.load(tid) for tid in reversed(s.get("tasks") or [])) if x), {})
                    doing = last.get("title") or ""
                thing = tasks.tr("team.temp_member", doing=br.short(doing or now_ or tasks.tr("chat.member_conversation"), 24))
            else:
                thing = tasks.members.display(mm) if mm else mn   # 写成员现在的名字：改过名的不露旧名
        else:
            thing = tasks.thing_label(thing)
        # 没有任务的占位（无）按实例语言显示
        out.append(T('· {0} · {1}（{2}前，做过 {3}）', br.sibling_container(s), thing, tasks.left_text(m * 60), T('、').join(tasks.tref(x) for x in s.get('tasks', [])[-3:]) or T('无'))
                   + (T('：') + now_ if now_ else "") + (T('；{0} 条留言没看', len(s['inbound'])) if s.get("inbound") else ""))
    return "\n".join(out)


def task_undo(ev, owner):
    """/undo：撤回最近一次归属（约定 4.5 第 15 句）。那条原话标 void，根下活着的节点收一条不叫醒的“别按它办”留言，
    这句话改交主控定（同一条会话的队列里排在 /undo 后面，照“没送到、转主控”的写法带一行 [服务]）。只有主人。"""
    if not owner: return br.owner_refusal(tasks.tr("tree.owner_only", owner=br.owner_as(False)), "do")
    pool = ef = None
    if ev.get("chat_type") == "group":
        seen, _pool, by_id = br.visible_pool(ev)
        pool = seen
        ef = lambda row, kind="origin": br.group_entry_visible(row, ev, kind=kind)
    root, n, text, e = tasks.need_undo(ev.get("sender_name") or br.OWNER_NAME, skip_private=ev.get("chat_type") != "p2p", pool=pool, entry_filter=ef)   # 群里撤的不碰私聊/他群的需求根和不可见原话
    if e or not root: return e
    br.enqueue(br.session_key(ev), dict(ev, no_route=True, handover_text=text, content=tasks.tr("tree.undo.hand", owner=br.OWNER_NAME, ref=tasks.ref(root), n=n) + "\n" + text))
    return tasks.tr("tree.undo.done", ref=tasks.ref(root), n=n)


def task_move_void(arg, ev, owner):
    """/task move 短名#R oN 短名#K（或 new）、/task void 短名#R oN [原因]：记错了真的挪走、真的作废，两边的记录都留着（约定 2.8“挂错了怎么改”）。只有主人。"""
    if not owner: return br.owner_refusal(tasks.tr("tree.owner_only", owner=br.owner_as(False)), "do")
    mv = arg[0] == "move"
    shape = (len(arg) >= 3 and bool(tasks.parse_ref(arg[1])) and bool(re.fullmatch(r"o\d+", arg[2]))
             and ((len(arg) == 4 and (arg[3] == "new" or bool(tasks.parse_ref(arg[3])))) if mv else True))
    if not shape: return tasks.tr("tree.move.usage" if mv else "tree.void.usage")
    seen, pool, by_id = br.visible_pool(ev)
    group = ev.get("chat_type") == "group"
    t, err = br.find_task(arg[1], seen, br.in_group(ev), ev=ev)
    if not t:
        if group and (denied := br.group_ref_denied(arg[1], ev, seen, pool, by_id)): return denied
        return err
    if not tasks.is_need_root(t): return f"{tasks.ref(t)} {tasks.tr('tree.move.root_only')}"
    who = ev.get("sender_name") or br.OWNER_NAME
    dst = arg[3] if mv else ""
    t2, cands = (None, []) if dst in ("", "new") else tasks.resolve(dst, seen)
    if mv and dst != "new" and not t2:
        if len(cands) > 1: return br.ambiguous(dst, cands, br.in_group(ev), ev=ev)
        if group and (denied := br.group_ref_denied(dst, ev, seen, pool, by_id)): return denied
        return f"{tasks.tr('tree.need.ref_bad')}"
    ef = (lambda row, kind="origin": br.group_entry_visible(row, ev, root=t, kind=kind)) if group else None
    msg, e = (tasks.need_move(t, arg[2][1:], dst if dst == "new" else t2, who, entry_filter=ef) if mv
              else tasks.need_void(t, arg[2][1:], who, " ".join(arg[3:]), entry_filter=ef))
    return f"{tasks.ref(t)} {e}" if e else msg


def task_reassign(ref, to, ev, owner):
    """/task reassign 短名#N --to 成员：只有主人。没开工的直接换人（别的字段不变）；开过工的旧节点停下、新节点给新的人。
    旧节点的收件箱不转给旧成员：进需求链的追加由新节点直接带上，恢复类、材料类留在旧节点那里。"""
    seen, pool, by_id = br.visible_pool(ev)
    t, err = br.find_task(ref, br.command_resolve_pool(ev, pool, by_id), br.in_group(ev), ev=ev)
    if not t: return err
    n = tasks.ref(t)
    if not owner: return br.owner_refusal(tasks.tr("owner.clean_worktree"), "do")
    e = br.ctl_reassign(t, to, "", ev.get("sender_name") or br.OWNER_NAME, False)
    if e: return f"{n} {e}"
    cur = tasks.load(t["id"])
    return tasks.tr("tree.reassign.started", ref=n, new=tasks.tref(cur["superseded_by"]), name=to) if cur.get("superseded_by") else tasks.tr("tree.reassign.done", ref=n, name=to)


def task_approve(ev, yes, s):
    if not br.is_owner(ev): return br.owner_refusal(tasks.tr("owner.this_approval"), "approve")   # 先认人：候选列表里有别的聊天的任务名
    seen, pool, by_id = br.visible_pool(ev)
    t, cands = tasks.resolve(s, br.command_resolve_pool(ev, pool, by_id))
    if not t and len(cands) > 1:   # 只写了号：只有一个在等批的就是它
        wait = [x for x in cands if x["status"] == "pending"]
        t = wait[0] if len(wait) == 1 else None
        if not t: return br.ambiguous(s, cands, br.in_group(ev), ev=ev)
    if not t:
        if ev.get("chat_type") == "group":
            denied = br.group_ref_denied(s, ev, seen, pool, by_id)
            if denied: return denied
        return T('没有这个任务。')
    if br.in_group(ev) and br.private_origin_node(t, pool=pool, by_id=by_id): return tasks.tr("task.private_origin_group")   # 只写了号、同号里只有私聊起源的那件在等批：群里的候选不列它，也不替它批、不回显编号
    n, tid = tasks.ref(t), t["id"]
    if t.get("perm"): return br.perm_decide(t["perm"], "once" if yes else "deny", br.OWNER_NAME)   # 4.1：走权限请求
    if t["status"] != "pending": return T('{0} 现在是“{1}”，不用批。', n, tasks.LABEL.get(t['status']))
    if time.time() - t["created"] > br.APPROVAL_S:
        tasks.update(tid, status="expired"); return T('{0} 过期了，让对方重新提。', n)
    tasks.update(tid, status="approved" if yes else "rejected", approved_at=time.time())
    if not br.same_chat(t, ev):   # 在私聊里批的：回原会话说一声（原会话是主人私聊就说“你”）
        br.task_say(t, f"{br.owner_as(br.owner_dm_task(t))}{T('批了') if yes else T('没批')} {n}" + T('（') + t['title'] + T('）') + (T('，开工后在这儿报进度。') if yes else T('。')), f"ap{tid}")
    return T('批了，{0} 排上了。', n) if yes else T('好，{0} 不做了。', n)


def idem_key(idem, tid, count, text=""):
    """一轮里给同一个任务的指令去重键：按内容取，重写时前面插进别条也不撞；同一条写几遍，第几遍照旧区分开。"""
    if not idem: return None
    h = hashlib.sha256((text or "").encode()).hexdigest()[:12] if text else ""
    k = (tid, h) if h else tid
    count[k] = count.get(k, 0) + 1
    return f"{idem}:{tid}:{h + ':' if h else ''}{count[k]}"


def task_follow_put(tid, who, own, text, idem=None, src=None, budget_out=None, memo=False, initiator=None, proxy=False):
    """短名#N 的话写进收件箱的那一处（约定 2.11 登记）：自己发的按是不是主人记需求；主控替人转的留言（memo，聊天轮 task_follow 和投递轮 relay_followups 都经这里）
    署主控的名、不带主人身份、是留言：不改任务状态、不叫醒、不进 adds；标 cls=指令（MR2 审查后裁定 1）：取消时随主人话转给下一轮。
    proxy=True 但 memo=False 只用于主控代转落到需求根的一行：内容仍按指令送到，但不许再算主人亲手。"""
    return tasks.inbox_add(tid, "主控" if memo else who, False if memo else own, text, idem=idem, src=None if memo else src, budget_out=None if memo else budget_out,
                           cls=tasks.INSTRUCTION_CLS if memo else (tasks.NEED_CLS if own else ""), proxy=memo or proxy, initiator=initiator, **({"kind": "留言"} if memo else {}))


def task_follow(ev, t, text, idem=None, note=False, pool=None, by_id=None):
    if not t or not br.can_see(t, ev, pool=pool, by_id=by_id): return T('没有这个任务。')
    n, tid = tasks.ref(t), t["id"]
    name = ev.get("sender_name") or br.sender_name(ev.get("sender_id", ""))
    if not br.can_steer(t, ev, pool=pool, by_id=by_id): return T('{0} 不是你派的，有想法找{1}或{2}。', n, t['requester']['name'], br.owner_as(False))
    if br.is_owner(ev) and tasks.pure_question(text, None if tasks.is_need_root(t) else t):   # 单纯问进度（约定 2.9）：排在归属之前，照任务树答，不往下发
        seen, pool, by_id = br.visible_pool(ev)
        root = tasks.root_task(t, pool, by_id)
        nf = ef = None
        if ev.get("chat_type") == "group":
            _p, _b, nf, ef = tasks.group_task_filters(ev, pool=pool, by_id=by_id)
        return tasks.tree_progress_text(root, None if tasks.is_need_root(t) else t, pool=pool, by_id=by_id, node_filter=nf, entry_filter=ef)
    reopen, src, said = None, None, ""   # reopen：(根, 落到的节点, 原本就活着)。主人对需求根说的话落到它下面的一个节点：写收件箱那一步和直达共用下面同一处调用（约定 2.11 登记的是两处）
    if tasks.is_need_root(t):   # 人对需求根再说话：原话续进原件链；关着的根重新打开，根下没有活节点就再起一轮
        words_src = {"channel": ev.get("channel"), "chat_id": ev.get("chat_id"), "message_id": ev.get("message_id")}
        old = t
        t = tasks.load(t["superseded_by"]) if t.get("superseded_by") and tasks.load(t["superseded_by"]) else t   # 被重做顶替的旧根（MR2 2.13 第 4 条）：原话记进新根
        root = tasks.append_need_origin(t, text, words_src, idem or ev.get("message_id") or "", initiator=br.member_info(ev).get("initiator")) or t
        if t is not old and root.get("id") == t["id"]: root = tasks.mark_origin_moved_from(root, tasks.ref(old), idem or ev.get("message_id") or "")
        said = "" if t is old else tasks.tr("tree.forward.superseded", old=tasks.ref(old), new=tasks.ref(t)) + "\n"
        if root.get("status") == "closed": root = tasks.update(root["id"], status="open")
        kids = [x for x in tasks.all_tasks() if (x.get("tree") or {}).get("root") == root["id"] and x["id"] != root["id"]]
        live = [x for x in kids if x.get("status") in tasks.ACTIVE and not tasks.is_held(x)]   # 停工的节点不算活节点：根下只剩停工节点时另起一轮，不写进它、不替它复工
        target = max(live or kids, key=lambda x: x.get("created") or 0, default=None)
        if not live:
            ini = br.member_info(ev).get("initiator")
            nt, e = tasks._fire_under_root(root, text, (target or {}).get("member"), initiator=ini, pending=tasks.initiator_needs_owner(ini))   # 根下再起一轮只有 tasks._fire_under_root 这一处（空标题的三处登记不变）
            if not nt: return said + tasks.tr(e, ref=tasks.ref(root), why=getattr(nt, "why", ""))
            target, src = nt, {"ref": f"{tasks.ref(root)} o{len((root.get('need') or {}).get('origin') or [])}"}
        reopen = (root, target, bool(live))
        t, tid, n = target, target["id"], tasks.ref(target)
    st = t["status"]
    if not reopen and st == "pending": return T('{0} 还在等{1}批。', n, br.owner_as(br.is_owner(ev)))
    if not reopen and st in ("cancelled", "rejected", "expired"): return T('{0} 已经{1}了，要做就重新提。', n, tasks.ended_label(st))
    if note and not reopen:   # 5.0（规格 12.4）：主控替人转的话是留言：署主控的名、不带主人身份、不改任务状态、不叫醒；主人自己发的 短名#N 内容 才原样直送、才叫得醒
        br.task_follow_put(tid, None, False, text, idem, memo=True)
        br.close_requests(ev, t)
        if tasks.is_held(t): return tasks.tr("task.follow.held", ref=n)   # 停工中：留言记进了收件箱，但它不会继续跑；普通 str，主控那一轮把它拼进回复（OkText 会被吞掉）
        if st in ("running", "approved"): return br.OkText(T('收到，留言放进 {0} 的收件箱了，它下一步读到。', n))
        return T('{0} 已经{1}，留言放进收件箱了，没叫醒它；要它接着干，请{2}直接说 {3} 加他的话，或由它的上级成员下指令。', n, tasks.ended_label(st), br.owner_as(False), n)
    if not reopen and br.is_owner(ev):
        intent = tasks.owner_intent(text)
        if intent == tasks.intent_hold():
            tasks.inbox_add(tid, name, True, text, idem=idem, cls=tasks.NEED_CLS)
            br.close_requests(ev, t)
            tasks.update(tid, auto_follow=0)   # 记下，但不放行、不叫醒
            return tasks.tr("owner.hold", ref=n)
    adjusted = []
    own = br.is_owner(ev)   # 谁说的按谁记：落到根下节点的也一样；主人在群里说的话仍算主人说的
    ini = br.member_info(ev).get("initiator")
    br.task_follow_put(tid, name, own, text, idem, src, adjusted, initiator=ini, proxy=bool(note and reopen))
    if reopen:
        root, target, was_live = reopen
        cur = tasks.load(tid) or target
        if cur.get("status") == "pending" and not cur.get("perm") and tasks.initiator_needs_owner(ini):
            where = T('群里') if ini.get("chat_type") != 'p2p' else br.CHANNEL_LABEL.get(ini.get("channel") or ev.get("channel"), (ini.get("channel") or ev.get("channel") or "")) + T('私聊')
            snap = "\n".join([f"{tasks.ref(cur)} {cur.get('title') or text.splitlines()[0][:80]}", text[:600]])
            st, pid = br.perm_task_ask(cur, (ini.get("name") or name) + T('（') + where + T('）'), snap)
            cur = tasks.load(tid) or cur
        if cur.get("status") == "pending":
            if ev.get("chat_type") == "group": return said + tasks.tr("task.coworker.pending.nopid", owner=br.owner_as(False))
            return said + tasks.tr("task.coworker.pending", owner=br.owner_as(False), pid=cur.get("perm") or "", ref=tasks.ref(cur))
        if was_live:
            tasks.update(tid, auto_follow=0, hop=0)
            return said + tasks.tr("tree.reopen.sent", ref=tasks.ref(root), task=tasks.ref(target))
        return said + tasks.tr("tree.reopen.started", ref=tasks.ref(root), task=tasks.ref(target))
    br.close_requests(ev, t)
    if tasks.is_held(t):   # 停工中：话记进了收件箱，不改状态、不叫醒（复工只认 /resume）；普通 str，不当成“话已送到”的 OkText
        note = tasks.budget_adjust_text(adjusted[-1], n) if adjusted else ""
        return tasks.tr("task.follow.held", ref=n) + (("\n" + note) if note else "")
    hop = 0 if ev.get("hop") is None else max(t.get("hop") or 0, ev["hop"] + 1)   # 人发话归零；投递轮里转的接着数
    tasks.update(tid, auto_follow=0, hop=hop)   # 人亲自发话了：主控的自动追加次数重新算
    if st == "running" and t.get("exec") == "cloud": base = T('收到。{0} 在云端跑，这一轮交了结果后接着带上这条再跑。', n)
    elif st == "running": base = T('收到，转给 {0} 了。', n)
    elif st == "approved": base = T('收到，{0} 开工时一起带上。', n)
    else:
        tasks.update(tid, status="approved")   # 等回复、完成、失败、中断：排队接着跑同一个会话和工作树
        base = T('收到，{0} 接着干。', n)
    note = tasks.budget_adjust_text(adjusted[-1], n) if adjusted else ""
    return br.OkText(base + (("\n" + note) if note else ""))


def ctl_turn(ev, result, errs):
    """聊天这一轮交的管任务命令（task、drop-plan）：当场办，没办成的放进 errs 退回重写。权限同 chat_followups。"""
    name = ev.get("sender_name") or br.sender_name(ev.get("sender_id", ""))
    seen, raw_pool, by_id = br.visible_pool(ev)
    pool = [t for t in seen if br.can_steer(t, ev, pool=raw_pool, by_id=by_id)]
    k = ev["ctl_try"] = ev.get("ctl_try", -1) + 1   # 重写后再交的命令换一个幂等键，不被当成重送跳过
    result, bad = br.apply_ctl(result, pool, '主控（替' + name + '）', f"chat{ev.get('idem') or ev.get('message_id') or ''}" + (f"#{k}" if k else ""), told=False, own=br.is_owner(ev), done=ev.setdefault("ctl_done", {}), group=br.in_group(ev), ev=ev)
    errs.extend(br.ctl_human(x) for x in bad)
    return result


def chat_followups(ev, result, count=None):
    """聊天回复里的 [任务指令] 短名#N 内容：主控替发消息的人转给任务。权限跟这个人自己发 短名#N 一样（只能管他能管的任务）。
    count：同一轮逐条执行时跨记录接着数，同一内容写几遍就分出第几遍，重写时再交同一条能按同一个幂等键认出。"""
    name = ev.get("sender_name") or br.sender_name(ev.get("sender_id", ""))
    seen, raw_pool, by_id = br.visible_pool(ev)
    pool, count = [t for t in seen if br.can_steer(t, ev, pool=raw_pool, by_id=by_id)], {} if count is None else count
    result, bad = br.apply_ctl(result, pool, '主控（替' + name + '）', f"chat{ev.get('idem') or ev.get('message_id') or ''}", told=False, own=br.is_owner(ev), group=br.in_group(ev), ev=ev)
    if bad: result += "\n\n" + br.ctl_said(bad)
    def apply(s, body):
        t, cands = tasks.resolve(s, pool)
        if not t: return T('（{0}没转。）', br.ambiguous(s, cands, br.in_group(ev))) if len(cands) > 1 else T('（{0} 不归这边管，没转。）', s)
        if not body: return T('（给 {0} 的指令是空的，没转。）', tasks.ref(t))
        if w := team.release_unmarked(t, body): return T('（给 {0} 的指令要发版（{1}），没转：{2}。）', tasks.ref(t), w, team.RELEASE_HOW)   # 重写机会用完了还没补（3.19.7）
        key = br.idem_key(ev.get("idem") or ev.get("message_id"), t["id"], count, body)
        if tasks.inbox_seen(t["id"], key): return ""   # 这一轮是重送，上一次已经转过
        r = br.task_follow(ev, t, body, key, note=True)
        return "" if isinstance(r, br.OkText) else T('（') + str(r) + T('）')
    return br.apply_taskcmds(result, apply).strip()


def unmarked_release(ev, result):
    """有人说过话的这一轮：[任务指令] 明说要主人派的负责人发版，却没写“发版:”那一行的，退回重写（这时候指令还没执行，3.19.7）。"""
    cmds = [(s, body) for s, body in br.split_taskcmds(result) if s is not None and body]
    if not cmds: return []
    seen, raw_pool, by_id = br.visible_pool(ev)
    pool, out = [t for t in seen if br.can_steer(t, ev, pool=raw_pool, by_id=by_id)], []
    for s, body in cmds:
        t, _ = tasks.resolve(s, pool)
        if t and (w := team.release_unmarked(t, body)): out.append(T('给 {0} 的指令要发版（{1}）：{2}', tasks.ref(t), w, team.RELEASE_HOW))
    return out


def _to_owner(why, broken):
    """派活没成的原因：projects.json 坏着时是主人必须当场看到的（不进退回重写），说法换成怎么修、活没派出去。"""
    if not broken: return why
    text = str(why)   # 失败结果对象先取显式文本，不对对象本身做字符串方法
    return br.OwnerMustSee(text.replace(tasks.members.projects_file_problem(tasks._me()), tasks.members.projects_dispatch_problem(tasks._me()), 1), reason="projects_corrupt")


def task_directive(ev, result, errs=None, notes=None):
    """回复里的每个 [派活] 块建一个任务，把块换成排期或审批的说明。errs、notes 给了就把没成的、成了的分开写进去。"""
    head, ds = br.directives(result)
    if not ds: return result
    out = [head]
    broken = tasks.members.projects_file_problem(tasks._me())   # projects.json 坏着：派活没成不进退回重写（文件坏不是主控改得了的），原因当场给主人
    for i, d in enumerate(ds):
        # 重送去重的键：方案里的按标题认；别的按第几个办成的认，前一块没成时后面的不占它的键
        idem, i = ev.get("idem"), ev.get("made", i)
        e1 = dict(ev, idem=f"{idem}#{d['plan']}/{d['title']}" if d["plan"] and ev.get("proj") else f"{idem}#{i}") if idem and (i or d["plan"]) else ev
        sent = idem and any(x.get("idem") == e1["idem"] for x in tasks.all_tasks())
        bad = "" if sent else br.dispatch_block(ev, d)
        owner_bad = tasks.tr("dispatch.owner_relay_only") if bad and not broken and br.is_owner(ev) and not ev.get("proj") else bad   # 这条只在主控越权直接派活时出：按入口条件认，不按文案认
        if bad and errs is not None:
            ctrl_why = T('派活没成：') + bad
            why = br.DualNote(ctrl_why, T('派活没成：') + owner_bad, reason="dispatch_failed") if owner_bad != bad else ctrl_why   # 命令行是写给主控的；给主人看的换主人版
            errs.append(_to_owner(why, broken)); continue   # 闸门先查文件：文件坏着时拦下的原因就是它
        if not bad and "made" in ev: ev["made"] += 1
        shown_bad = owner_bad if br.is_owner(ev) else bad   # 不重写的直发回执直接给主人看：同样不带主控命令行
        txt = br.FailText(T('（派活没成：{0}。）', shown_bad), reason="projects_corrupt" if broken and bad else "dispatch_failed") if bad else br.dispatch_one(e1, d)   # 人自己在消息里写的块：回给写的人（主人自己对主人说“你”，to_owner 不写就按发消息的人定）
        if errs is not None and isinstance(txt, br.FailText): errs.append(_to_owner(txt.text.strip("（）()"), txt.reason == "projects_corrupt")); continue   # 是不是状态写坏按结果对象的原因码，不在给人看的文本里找子串
        if notes is not None and not bad: notes.append(str(txt))
        else: out.append(str(txt))
    return "\n\n".join(x for x in out if x.strip()).strip()


def dispatch_block(ev, d):
    """3.0 的派活规矩。返回不放行的原因，空串放行。"""
    if bad := tasks.members.projects_file_problem(tasks._me()): return bad
    proj = ev.get("proj")
    if proj:
        repo, err = tasks.check_repo(d["repo"]) if d["repo"] else (None, T('没写仓库'))
        if err: return f"“{d['title']}”{err}"
        if g := tasks.members.lead_gate(tasks._me(), repo): return f"“{d['title']}”" + T('：') + g
        if tasks.members.proj_of(tasks._me(), repo) not in {proj, tasks.members.container_of_name(tasks._me(), proj)}: return T('“{0}”的仓库不是 {1} 这个项目的', d['title'], proj)
        if not d["brief"]: return T('“{0}”任务书是空的', d['title'])
        vo = tasks.verify_outside(d.get("verify", ""), repo)
        if vo: return f"“{d['title']}”{vo}"
        wf = team.gate_conf(tasks._me(), proj, br.TEAM)   # 5.0：项目写了 workflow 用它，没写用 team.workflow 缺省；两处都没写或项目写“无”就不设
        if wf is None:
            if d.get("plan") and not (team.plan_of(proj, d["plan"]) or {}) or team.dropped(proj, d.get("plan")): return T('没有登记过方案“{0}”（或已撤）：不写 --plan 也能派，要用方案先 tasks.py plan 登记', d['plan'])
            return "" if br.is_owner(ev) else team.limits(d)   # 没设闸门也守钱和发版：不是主人亲口发的派活（成员、同事）不自定预算、不发版
        return team.gate(tasks._me(), proj, d, wf) or ("" if br.is_owner(ev) else team.limits(d))
    if br.is_owner(ev): return T('主控不派任务，用 {0} handoff --to 成员名（或 --project 项目短名），主人这条消息的原话送过去；要补背景写在标准输入里（不超过 300 字）', br.TASKS_CMD)
    return ""


class FailText(tasks.TurnReceipt):
    """派活没成的结果：是不是失败看类型和 ok 字段，给人看的话在 text，机器原因码在 reason。"""

    def __init__(self, text, reason="dispatch_failed"):
        super().__init__(text, reason=reason, ok=False)


class OkText(str):
    """话已送到的回执（“收到，……”那类）：送达是结构信号，不认翻译后的字面前缀。str 的用法都不受影响。"""


def dispatch_failed(head, err):
    """派活没成的回执：原因单独一段，接在开头的说明后面。"""
    return FailText((head + T('\n\n（派活没成：{0}。）', str(err).rstrip('.。'))).strip())  # noqa: 类定义在同一个文件，dispatch_failed 本身的返回不拆   # 原因自带句号的不再叠一个


def unfit_note(label, why):
    """点名的智能体接不了这件活（边界不符、规则文件装不下……）：派活回执里说清原因，活交给内置的那家（任务上没点名智能体就是它）。
    是哪一家看适配器上的 builtin 声明，名字不写死。"""
    builtin = next(c for c in tasks.agents.AGENTS.values() if getattr(c, "builtin", False))
    return T('（{0} 接不了：{1}，改用 {2}。）', label, why, builtin.label)


class FreshMembers:
    """派活没成（被拒、建任务出错）就撤掉这次派活新建的临时成员，成员表跟派活前一致；任务建成了（keep）才留下。只认这期间新建的、标着 temp 的在岗成员。"""
    def __init__(self, before): self.before, self.keep = before, False
    def __enter__(self): return self
    def __exit__(self, exc, val, tb):
        if not self.keep:
            tk = tasks._me()
            for name, m in tasks.members.rows(tk):   # 整张表（含退场的）经名字入口拿
                if name not in self.before and m.get("temp"): tasks.members.rollback_add(tk, name, m.get("created"))
        return False


def tell_temp_member_full(ev, initiator, title, err):
    """临时成员名额真满、活没建成：告诉发起人“没派出去、为什么、下一步”；同事发起的，主人私聊也留一条。负责人由派活命令的回执知道。"""
    if not isinstance(err, tasks.members.TempMemberFull): return
    ini = tasks.clean_initiator(initiator)
    text = tasks.tr("dispatch.temp_full.notice", title=title, why=str(err))
    tag = hashlib.sha256((ini.get("channel", "") + ":" + ini.get("id", "") + ini.get("type", "") + ":" + title + ":" + str(err)).encode()).hexdigest()[:12]
    if ini.get("type") == "human":
        try:
            o = tasks.origin(ini.get("channel") or tasks.DEFAULT_CHANNEL, ini.get("chat_type") or "p2p", ini.get("chat_id") or "",
                             ini.get("message_id") or "", ini.get("key") or "")
            br.channels.of(o).to_origin(o, br.origin_chat(o), text, "df" + tag)
        except Exception: br.log.exception("dispatch failure initiator notice failed")
    if ini.get("type") != "human" or not ini.get("owner"):
        try: br.owner_post(ini.get("channel") or ev.get("channel"), text, "dfo" + tag)
        except Exception: br.log.exception("dispatch failure owner notice failed")


def dispatch_one(ev, d, to_owner=None):
    """按一个 [派活] 块建任务，返回要说的话。to_owner：这段话是不是说给主人听的——是就对主人说“你”，不说主人的名字。
    不写按发消息的人定（主人的消息回给主人）；主控交的 dispatch 命令是回给主控的回执，哪怕是从主人那句话叫起来的，也传 False。"""
    head, idem = "", ev.get("idem")   # 投递轮重送（出错、重启）时同一条投递再出一次 [派活]：同一个键只建一次
    done = [x for x in tasks.all_tasks() if idem and x.get("idem") == idem]
    if done:
        tasks.decide(T('派活去重'), task=tasks.ref(done[0]), why=T('投递 {0} 重送，这条投递已经派过', idem))
        return T('（这条已经派过 {0}，不重复派。）', tasks.ref(done[0]))
    owner = br.is_owner(ev)
    bym = ev.get("by_member") or ""   # 成员派的活：task_cmd 校验过才带这个标记；发不发权限请求看服务继承的原始发起人
    initiator = tasks.clean_initiator(ev.get("initiator")) if bym else {}   # 真人消息里夹带的字段不信；成员合成消息才带服务继承的发起人
    if not initiator and bym and ev.get("by_task"):
        parent = tasks.load(ev.get("by_task"))
        if parent: initiator = tasks.inherited_initiator(parent)
    if not initiator and ev.get("sender_id") and not str(ev.get("sender_id") or "").startswith("member:"):
        initiator = tasks.human_initiator(channel=ev.get("channel") or "", id=ev.get("sender_id") or "", name=ev.get("sender_name") or br.sender_name(ev.get("sender_id", "")),
                                          owner=owner, chat_type=ev.get("chat_type") or "", chat_id=ev.get("chat_id") or "", key=br.session_key(ev), message_id=ev.get("message_id") or "")
    if bad := tasks.members.projects_file_problem(tasks._me()): return dispatch_failed(head, bad)
    repo, err = tasks.check_repo(d["repo"]) if d["repo"] else (None, T('没写仓库'))
    if not err and not d["brief"]: err = T('任务书是空的')
    if not err and d.get("agent_bad"): err = T('智能体只能是 ') + T('、').join(tasks.agents.AGENTS)
    if not err: err = tasks.verify_outside(d.get("verify", ""), repo)   # #94：指向主仓的验证命令必然判失败，当场退回
    if not err: err = d.get("branch_err", "")
    if err: return dispatch_failed(head, err)
    name = ev.get("sender_name") or br.sender_name(ev.get("sender_id", ""))
    ex, cloud_note = d.get("exec", ""), ""
    cloud_why = ""
    if ex == "cloud":
        why = tasks.cloud_ok(repo, owner) or (T('独立验收只在本机做') if d.get("accept") else "")
        if why: ex, cloud_note, cloud_why = "", T('（云端跑不了：{0}，改在本机跑。）', why), why
    if d.get("base_branch") or d.get("target"):   # #105：写的分支找不到当场退回；云端只看得到远端分支
        start, err = tasks.start_ref(repo, d.get("base_branch", ""), d.get("target", ""))
        if not err and ex == "cloud" and not start.startswith("origin/"): err = T('开工基准分支 {0} 只在本机，云端看不到：先推上去，或者不用云端', d['base_branch'])
        if err: return dispatch_failed(head, err)
    before = {key for key, _ in tasks.members.rows(tasks._me())}   # 派活前的成员名单（键）：没建成任务就撤掉这期间新建的临时成员
    needs_owner = (not owner) and ((not bym) or (not tasks.clean_initiator(initiator)) or tasks.initiator_needs_owner(initiator))
    mf, merr = tasks.members.dispatch_fields(tasks._me(), d, repo, plan=bool(d.get("plan")), caller=bym, defer_temp=needs_owner)   # 4.0：--line 交给线上的成员；5.0：项目没有主负责人退回，没写线的小活建临时成员；等主人批的小活先只预约临时成员键
    if merr:
        if (br.is_owner(ev) if to_owner is None else to_owner) and tasks.members.lead_of(tasks._me(), tasks.members.proj_of(tasks._me(), repo), repo) is None: merr = tasks.members.lead_gate(tasks._me(), repo, "", to_owner=True)
        tell_temp_member_full(ev, initiator, d.get("title") or "", merr)
        return dispatch_failed(head, merr)
    mf = mf or {}
    with FreshMembers(before) as fresh:   # 没建成任务（被拒、建任务出错）就撤掉这次派活新建的临时成员，成员表跟派活前一致
        how = mf.get("_how", "")
        block_named = bool(d.get("agent_req"))   # 派活块自己点名了智能体；成员档案带出来的 agent_req 不算（下面按 d 里有没有它判偏好）
        if mf: d = dict(d, **{k: v for k, v in mf.items() if k in ("agent", "agent_req", "agent_model", "agent_model_owner", "model", "effort", "role")}, forced=d.get("forced") or bool(mf.get("model")))
        req0 = str(d.get("agent_req") or "").strip()
        if req0:
            req0, req_err = tasks.agents.explicit_agent_error(tasks._me(), req0, repo or ev.get("proj"), model=d.get("agent_model") or "")
            if req_err: return dispatch_failed(head, req_err)
            d["agent_req"] = req0
        redo = bool(d.get("plan") and d["model"]) and any(x["status"] == "failed" and x.get("plan") == d["plan"] and x["title"] == d["title"] and x.get("project") == ev.get("proj") for x in tasks.all_tasks())
        exec_req = {"agent": req0, "model": d.get("model") or "", "effort": d.get("effort") or "", "exec": "cloud" if d.get("exec") == "cloud" else "",
                    **({"exec_why": cloud_why} if cloud_why else {})}
        pm = tasks.pick_model(d.get("role", ""), d.get("verify", ""), ex, d["model"], d["effort"], (d.get("forced") and (owner or bool(mf.get("model")))) or (redo and (owner or bool(bym))), d.get("craft", ""))   # 上一个没达成、重派的：听主负责人写的模型（成员派的也听；强行指定模型成员派不了，task_cmd 已拒）
        if pm["auto_model"]: pm = br.task_judge(d, pm)
        if d["model"] and pm["model"] != d["model"]: cloud_note += T('（写的模型是 {0}，实际用 {1}：这类活由服务定，验证或返工两次没过自动升档。）', d['model'], pm['model'])
        if d.get("craft") and pm["model"] == "opus" and d["model"] != "opus": cloud_note += T('（画面活“{0}”，从 opus 起步。）', d['craft'][:30])
        plan = (team.plan_of(ev["proj"], d["plan"]) or {}) if ev.get("proj") and d.get("plan") else {}
        kind = ({"lead": True} if d["title"] == plan["lead"] else {"wait_all": True} if d.get("role") == "评审"
                else {"extra": (plan.get("extra") or {}).get(d["title"], "")}) if "lead" in plan else {}   # 一个负责人的版本：负责人、评审、另开的各走各的
        if d.get("agent") in tasks.agents.AGENTS and d["agent"] != "claude":
            ai = tasks.agents.profile(tasks._me(), d["agent"], probe=False, assume_model=d.get("agent_model") or "")
            if not ai["usable"]: return dispatch_failed(head, tasks.agents.refusal(ai))
        ag, ag_why = tasks.agents.pick(tasks._me(), dict(d, repo=repo, **kind, **({"member": mf["member"]} if mf.get("member") and how != "temp" else {})), pm, owner, ex)   # 临时成员不改选 Agent 的条件
        pm = dict(pm, **ag)
        if block_named and pm.get("agent"): pm["agent_auto"] = False   # 派活时点名的：任务上记着，以后换不换家由 may_switch_agent 按它判
        pref = not block_named and d.get("agent") in tasks.agents.AGENTS and d["agent"] != "claude" and bool(tasks.rules_fit(d["agent"], dict(d, repo=repo, **({"member": mf["member"]} if mf.get("member") else {}))))   # 成员档案带来的那家只是装不下规则文件（没人在派活块里点名）：偏好；装不了、不可用那些照点名不可用拒
        if not pref and d.get("agent_req") and d.get("agent_req") != "claude" and not ag:   # 点名的智能体接不了：拒绝并说明，绝不沿缺省链改投别家
            label = tasks.agents.AGENTS.get(d["agent_req"], tasks.agents.AGENTS.get("claude")).label if d.get("agent_req") in tasks.agents.AGENTS else d["agent_req"]
            why = ag_why or tasks.tr("agents.task_out_of_scope")
            avail = T('、').join(tasks.agents.task_agent_availability(tasks._me(), repo)) or tasks.tr("agents.none_available")
            return br.FailText((head + "\n\n" + tasks.tr("bridge.explicit_reject", label=label, why=why, avail=avail)).strip(), reason="explicit_agent_rejected")   # 失败回执要带类型标记：下游按 FailText 判成败，不拼翻译后的字面
        pref_note = None
        if pref and not ag and ag_why:   # 偏好的那家接不了这件活：换不换家只问 may_switch_agent（点名的任务在这里拒；带范围的成员 P1b MR5 起照样许换）
            if no := tasks.may_switch_agent(dict(pm, agent=d["agent"], member=mf.get("member")), why=ag_why): return dispatch_failed(head, no)
            d = dict(d, agent_req="")   # 档案里点过的那家这次也只是偏好：建任务时 agent_req 明写成空，create 不再按成员档案把它绑回点名
            pm.update(agent_first=d["agent"], agent_why=ag_why); pref_note = (tasks.agents.AGENTS[d["agent"]].label, ag_why.rstrip("\u3002"))   # 建任务时 agent_req 明写成空（档案里点过的这次也只是偏好）；建完任务在回执里写明换了谁、为什么
        with team.LK if d["plan"] and ev.get("proj") else contextlib.nullcontext():   # 跟撤方案用同一把锁：撤完的不会再派出去
            if ev.get("proj") and team.dropped(ev["proj"], d["plan"]): return br.FailText((head + T('\n\n（派活没成：方案“{0}”已撤。）', d['plan'])).strip(), reason="plan_dropped")   # 同上：失败要 FailText
            tree_kw = {}
            if d.get("need"):
                _np, _nby = None, None
                if ev.get("chat_type") == "group":
                    if ev.get("by_member"):
                        ch, cid = ev.get("channel") or "", ev.get("chat_id") or tasks.origin_chat_id(ev)
                        _all = tasks.all_tasks()
                        _nby = {x.get("id"): x for x in _all if isinstance(x, dict)}
                        _np = [x for x in _all if ch and cid and (tasks.same_group_task(x, ch, cid, pool=_all, by_id=_nby)
                               or (isinstance(x.get("initiator"), dict) and x["initiator"].get("chat_type") == "group"
                                   and x["initiator"].get("channel") == ch and x["initiator"].get("chat_id") == cid))] if ch and cid else []
                    else:
                        _np, _all, _nby = br.visible_pool(ev)
                need_root, need_why = tasks.need_root_ref(d.get("need"), repo, pool=_np, by_id=_nby)
                if not need_root: return dispatch_failed(head, need_why)
                tree_kw["tree"] = {"parent": need_root["id"]}
            ckw = dict(title=d["title"], repo=repo, brief=d["brief"], **pm, **tree_kw,
                         verify=d.get("verify", ""), exec=ex, role=d.get("role", ""), thing=mf["thing"] if mf.get("thing") else br.plan_thing(ev, d, plan), accept=d.get("accept", False), **kind,
                         **({"agent_req": d["agent_req"]} if d.get("agent_req") else ({"agent_req": ""} if pref_note else {})),
                         **({"member": mf["member"]} if mf.get("member") else {}),
                         **({"pending_member": mf["pending_member"]} if mf.get("pending_member") else {}),
                         **({"craft": d["craft"]} if d.get("craft") else {}),
                         budget=d.get("budget") or 0, budget_why=d.get("budget_why", ""), v2=True, exec_req=exec_req,
                         mem_est=d.get("mem_est") or 0, mem_why=d.get("mem_why", ""), release=d.get("release", ""),
                         status="pending" if needs_owner else "approved", **({"idem": idem} if idem else {}),
                         **({"initiator": initiator} if tasks.clean_initiator(initiator) else {}),
                         **({"dispatched_by": {"member": bym, "task": ev.get("by_task")}} if bym else {}),
                         **({"plan": d["plan"], "files": d["files"], "deps": d["deps"], "closing": d["closing"], "draft": d.get("draft", False), "plan_text": ((team.plan_of(ev["proj"], d["plan"]) or {}).get("text") or "")[:team.PLAN_TEXT],
                             **({"adhoc": True} if team.canon_ver((team.plan_of(ev["proj"], d["plan"]) or {}).get("version")) == team.ADHOC else {})}
                            if ev.get("proj") else {}),
                         requester={"channel": ev["channel"], "id": ev["sender_id"], "name": name, "owner": owner, **({"member": bym} if bym else {})},
                         origin=dict(tasks.origin_from({"channel": ev.get("channel"), "chat_type": ev.get("chat_type"), "chat_id": ev.get("chat_id"), "message_id": ev.get("message_id"), "key": br.session_key(ev)}),
                                     **{k: v for k, v in (("thread", br.in_topic(ev)), ("feishu_app", ev.get("feishu_app")), ("thread_id", ev.get("thread_id")), ("root_id", ev.get("root_id"))) if v}),
                         target=d["target"], base_branch=d.get("base_branch", ""))
            inherited = tasks.attach_inherit(tasks.load(ev["by_task"]) or {}, ckw) if bym and ev.get("by_task") else []   # 负责人再派活：子任务沿用上级任务记的附件（私聊附件在上级那边已经按来源判过），开工时拷进自己的工作树、写进提示
            if keep := list(dict.fromkeys([f for f in ev.get("files") or [] if f and tasks.attach_allowed(ckw, f)] + inherited)):
                ckw["attachments"] = keep   # 这一轮消息带的附件记到任务上，开工时拷进工作树；带不带按这件任务自己的来源判，主人私聊里的只给主人私聊发起的
            if no := tasks.launch_refusal(ckw): return dispatch_failed(head, no)   # 定下来的智能体装不下开工要用的规则文件，又不许换别家：不建任务
            t = tasks.create(**ckw)
            fresh.keep = True   # 任务建成了：临时成员留下
        if t.get("lead") and not t.get("member"):   # 4.0：一个负责人的版本就是一条版本线，负责人是一个有名字的成员
            try: t = tasks.members.lead_member(tasks._me(), t) or t
            except Exception: br.log.exception("lead member for %s failed", tasks.ref(t))
        named = t.get("agent") or ""
        why, switched = tasks.task_agent_unfit(t)   # 建好任务、挂上成员以后的这条记录才是开工真用的那份（临时成员、版本负责人这会儿才在）
        if switched:   # 系统自己选的那家装不下：换成内置的那家接手，回执写明
            t = tasks.load(t["id"]); cloud_note += br.unfit_note(tasks.agents.AGENTS[named].label, why)
        elif why: cloud_note += tasks.tr("model.named_stays", label=tasks.agents.AGENTS[named].label, why=why)   # 定下来的那家（建完任务才挂上的版本负责人的档案把它顶过了上限）：不换别家，说清
        if pref_note:   # 成员偏好的那家装不下：这件活已经在别家上了，回执写明换了谁、为什么
            t = tasks.load(t["id"]); cloud_note += tasks.tr("bridge.dispatch_fallback", label=pref_note[0], why=pref_note[1], fallback=tasks.agents.AGENTS[t.get("agent") or "claude"].label)
            tasks._note_takeover(t, pref_note[1])
        t = tasks.load(t["id"])
        if exec_note := tasks.exec_request_text(t): cloud_note += "\n" + exec_note
        if t.get("jev"): dm.record("task", task=t["id"], model=t["model"], effort=t["effort"], **t["jev"])
        if t.get("craft"): tasks.decide(T('画面活起步'), task=tasks.ref(t), why=T('{0} 派的，写了“画面: {1}”，起步 {2}/{3}', name, t['craft'][:60], t['model'], t['effort']))
        if not bym: br.note_briefed(br.session_key(ev), t["id"])   # 任务书是这个会话自己写的，回报时不用再贴；成员写的不算主控会话见过
        n, tid = tasks.ref(t), t["id"]
        br.log.info("task %s created by %s (%s): %s", n, ev.get("sender_id"), "owner" if owner else "pending", repo)
        head = (head + ("\n\n" + cloud_note if cloud_note else "")).strip()
        if d.get("thing") and not d.get("line") and how not in ("line", "member") and not t.get("plan"):   # 老写法 --thing：照归事，提示改用线（4.0 起，下一个大版本不收）
            head = (head + T('\n\n（--thing 是老写法：一直要做的事用 tasks.py line --do open 开线、派活写 --line；一次就完的不写。）')).strip()
        if t.get("plan") and not needs_owner: return (head + T('\n\n派了 {0} {1}', n, t['title']) + (T('，交给 {0}', tasks.members.name_of(tasks._me(), t['member'])) if t.get("member") else "") + T('。')).strip()
        head = (head + "\n\n" + br.thing_line(t)).strip()
        if bym and not needs_owner: return (head + T('\n\n排上了，任务 {0}（你派的，不用{1}批；受预算检查点和并行上限管，不上云端）。', n, br.owner_as(False))).strip()
        if owner:
            return (head + T('\n\n排上了，任务 {0}。', n)).strip()
        assignee = tasks.members.name_of(tasks._me(), t.get("member")) if t.get("member") else ""
        brief = str(d["brief"] or "").strip()
        more = tasks.tr("perm.task.brief_more", n=len(brief) - 600, cmd=f"{br.BT}/task brief {n}{br.BT}") if len(brief) > 600 else ""
        cap = (tasks.tr("budget.snapshot.lead") if tasks.team_lead_task(t)
               else tasks.tr("perm.task.cap", amount=tasks.money_text(t.get("budget") or tasks.T["budget_default"]), cmd=tasks.tr("budget.command", ref=n, amount=30)))
        # 权限请求正文只留批准要看的：做什么、派给谁、仓库或范围、验证、花费上限和改法一行、独立验收、任务书（超过 600 字写明还剩多少、怎么看全）；
        # 预算依据在 /task info 里看（task_detail 已经带 budget_snapshot_text）
        planned = t.get("pending_member") or {}   # 等批的活先记着要建的临时成员，批准后才建
        snap = "\n".join([
            f"{n} {d['title']}",
            (tasks.tr("perm.task.assignee", member=assignee) if assignee else
             tasks.tr("perm.task.assignee.planned", member=planned.get("name") or "", lead=tasks.members.name_of(tasks._me(), planned.get("parent") or "")) if planned else
             tasks.tr("perm.task.assignee.none")),
            tasks.tr("task.repo", repo=br.BT + br.display_path(repo) + br.BT),
            *([tasks.tr("task.verify", cmd=br.BT + t["verify"] + br.BT)] if t.get("verify") else []),
            cap,
            *([T('独立验收：先由验收角色写测试，负责人不能改')] if t.get("accept") else []),
            *([tasks.tr("perm.task.brief", text=brief[:600] + more)] if brief else []),
        ])
        ini = tasks.clean_initiator(initiator)
        actor_name = ini.get("name") or name
        actor_channel = ini.get("channel") or ev.get("channel")
        actor_chat = ini.get("chat_type") or ev.get("chat_type")
        where = T('群里') if actor_chat != 'p2p' else br.CHANNEL_LABEL.get(actor_channel, actor_channel or "") + T('私聊')
        st, pid = br.perm_task_ask(t, actor_name + T('（') + where + T('）'), snap)   # 4.1：非主人真人请求走权限请求；成员转手的按原始发起人认人
        if st == "auto":
            shown_member = tasks.members.name_of(tasks._me(), t.get('member') or (t.get('pending_member') or {}).get('name') or '')
            return (head + T('\n\n{0} 有{1}的“总是允许”，排上了，任务 {2}。', shown_member, br.owner_as(False), n)).strip()
        detailed = (head + "\n\n" + tasks.tr("task.coworker.pending", owner=br.owner_as(False), pid=pid, ref=n)).strip()
        if actor_chat in ("group", "p2p"):
            if bym:   # 成员任务里的回执不给原聊天；原聊天服务只回一句，不带任务明细。负责人同一轮派出的几件活只回一句，下一轮再派再回（验收 acc-authz3）
                parent = tasks.load(ev.get("by_task")) if ev.get("by_task") else None
                said = f"{ev.get('by_task')}:{(parent or {}).get('chat_round') or (parent or {}).get('turn') or 0}" if parent else ""
                if not said or said not in _GROUP_WAIT_SAID:
                    if said: _GROUP_WAIT_SAID.add(said)
                    br.task_say(t, tasks.tr("task.coworker.pending.nopid", owner=br.owner_as(False)), f"ap{t['id']}wait")
            elif actor_chat == "group": return tasks.tr("task.coworker.pending.nopid", owner=br.owner_as(False))
        return detailed


def plan_thing(ev, d, plan=None):
    """方案任务归哪件事。一个负责人的版本：负责人的活是这个版本这件事（负责人写了“事情:”就接着那件事，档案、会话跟着走），
    各轮评审共用一份档案（复核轮看得到第一轮的必修），另开的各是一件；老方案一个任务一件。"""
    if not ev.get("proj"): return d.get("thing", "")
    if "lead" in (plan or {}):
        if d["title"] == plan["lead"]: return d.get("thing") or d["plan"]
        if d.get("role") == "评审": return T('{0}·评审', d['plan'])
    return f"{d['plan']}·{d['title']}"


def owner_dm_task(t):
    return tasks.by_owner(t) and br.private_origin_task(t)


def thing_line(t):
    """派活后告诉人这活归到哪件事；新开的事列出已有的，归错了好改。
    事的名字可能是主人在私聊里起的，只在主人私聊里列别的事，群里和同事那边不列。"""
    name = tasks.thing_label(t.get("thing") or tasks.MAIN_THING)
    if t.get("member"):
        M, tk = tasks.members, tasks._me()
        m = M.get(tk, t["member"]) or {}
        if m.get("temp"): return T('交给临时成员 {0}（上级 {1}），这件做完它就退场。', M.display(m), M.name_of(tk, M.parent_of(tk, m)))
        return T('交给 {0}（线“{1}”），接着它的会话和档案干。', M.display(m) if m else t['member'], name)
    others = [s["thing"] for s in tasks.things_of(t) if s["thing"] != name] if br.owner_dm_task(t) else []
    if not t.get("thing_new"): return T('归到“{0}”这件事。', name)
    return T('新开了一件事“{0}”。', name) + (T('这个项目已有：{0}；归错了说一声。', T('、').join(others)) if others else "")


def task_event_text(t, e):
    subject = tasks.report_subject(t) if e["kind"] == "done" else t
    n, k, r, o = tasks.ref(subject), e["kind"], t["requester"], tasks.origin_place(t.get("origin"), t)
    at = (br.mention(o["channel"], r["id"], r["name"]) + " ") if o["chat_type"] != "p2p" else ""
    title = tasks.node_title(subject)
    if k == "start":
        return T('{0} 开工：{1}\n{2}', n, title, tasks.model_label(t)) + (("\n" + tasks.exec_request_text(t)) if tasks.exec_request_text(t) else "")
    if k == "progress": return T('{0} 进展：{1}', n, e['text'])
    if k == "question": return T('{0}{1} 有事要你定：\n{2}\n\n', at, n, e['text']) + ("" if o["chat_type"] == "p2p" else T('@我 ')) + T('回 {0}{1} 你的意见{2}', br.BT, n, br.BT)
    if k == "done":
        return T('{0}{1} 完成：{2}\n{3}', at, n, title, e['text'])
    if k in br.OVERDUE: return T('{0}{1} 跑太久了，没停：{2}\n{3}\n要停就 {4}/task cancel {5}{6}', at, n, title, e['text'], br.BT, n, br.BT)
    if k in ("blocked", "nudge"): return f"{at}{n} {br.RELAY_HEAD[k]}" + T('：') + title + "\n" + e['text']
    if k == "notice": return T('{0} 要你知道：\n{1}', n, e['text'])
    unread = tasks.inbox_unread_note(t) if k == "failed" else ""
    return T('{0}{1} {2}：{3}', at, n, T('挂了') if k == 'failed' else T('中断了'), title) + "\n" + e['text'] + (f"\n{unread}" if unread else "") + "\n" + ("" if o["chat_type"] == "p2p" else T('@我 ')) + T('回 {0}{1} 继续{2} 接着干', br.BT, n, br.BT)   # 状态词后的冒号跟整句走译文，英文实例不出全角


def heartbeat_text(t):
    now = next((x.get("activeForm") or x.get("content") for x in (t.get("todos") or []) if x.get("status") == "in_progress"), "")
    if t.get("frozen"): return T('{0} 冻着：{1}。内存缓过来自动解冻。', tasks.ref(t), t.get('frozen_why') or T('内存紧'))
    return T('{0} 还在干，{1} 分钟了', tasks.ref(t), br.mins(t)) + (T('，正在：{0}', now) if now else "") + T('。')


def talk_command(ev, text, owner):
    """/talk 成员名、/back：设置和退出“对话中”（5.0 直达）。只对主人私聊生效：群里不开，同事不能用。不是这两条返回 None。"""
    if not any(br.slash_matches(text, c) for c in ("talk", "back")): return None
    m = re.match(r"^/(talk|back)(?:\s+(\S+))?\s*$", text)
    if not m: return None
    if not owner: return br.owner_refusal("/" + m.group(1))
    if ev.get("chat_type") != "p2p": return T('/{0} 只在你和我的私聊里用，群里不开（群里想找成员，在消息开头写“成员名：”）。', m.group(1))
    key, name = br.session_key(ev), m.group(2)
    M, tk = tasks.members, tasks._me()
    if m.group(1) == "back" or name == "主控":
        was = br.talk_get(key); br.talk_clear(key)
        return tasks.tr("talk.back", name=M.name_of(tk, was)) if was else tasks.tr("talk.back_none")
    if not name:
        cur = br.talk_get(key)   # 对话中记的是成员的键，给人看的是名字
        if not cur: return tasks.tr("talk.none")
        return tasks.tr("talk.status", name=M.name_of(tk, cur), until=tasks.present.fmt_time(br.talk_until(key), tasks.LANG, cfg=tasks.CFG))
    err = br.talk_set(key, name)
    if err:
        close = M.near(tk, name, n=1)   # 写错了：列相近的名字给人挑（找名字只经名字入口）
        suggest = tasks.tr("help.suggest", choices=join_words(close)) if close else ""
        return tasks.tr("talk.not_member", name=name, suggest=suggest)
    tasks.decide(T('对话中'), member=br.talk_get(key), why="/talk")
    return tasks.tr("talk.enter", name=M.name_of(tk, br.talk_get(key)))


def v2_command(ev, text, owner):
    if (r := br.talk_command(ev, text, owner)) is not None: return r
    m = re.match(r"^/(stop|resume)(?:\s+(\S+))?$", text) if any(br.slash_matches(text, c) for c in ("stop", "resume")) else None
    if m:
        if not owner: return br.owner_refusal("/" + m.group(1))
        is_stop, arg = m.group(1) == "stop", (m.group(2) or "").strip()
        _seen, _pool, _by_id = br.visible_pool(ev)
        if arg and (tasks.parse_ref(arg) or tasks.resolve(arg, br.command_resolve_pool(ev, _pool, _by_id))[0]):
            return br.pause_task_cmd(arg, is_stop, ev=ev)
        tk = tasks._me()
        all_words = {x.lower() for x in tasks.i18n.aliases("scope", "all")} | {"所有"}
        known_proj = bool(arg) and (arg in br.projects() or tasks.members.container_of_name(tk, arg) in br.projects())
        lines = [T('用法：{0}/stop 短名#N{1} 停一个任务，{0}/resume 短名#N{1} 复工。', br.BT, br.BT)]
        if (arg and arg.lower() in all_words) or known_proj:
            lines.append(T('项目级停工已取消：整个项目不会一起停，请指定具体任务的 短名#N。'))
        group = ev.get("chat_type") == "group"
        live = tasks.live_tasks()
        if is_stop:
            cand = [t for t in live if not t.get("schedule") and not tasks.is_chat_task(t) and not tasks.is_held(t)
                    and t.get("status") in ("pending", "approved", "running", "waiting")]
        else:
            cand = [t for t in live if tasks.is_held(t) and not tasks.is_chat_task(t)]
        if group: cand = [t for t in cand if br.group_task_visible(t, ev, pool=_pool, by_id=_by_id)]
        cand = sorted(cand, key=lambda t: (t.get("project") or "", t.get("num") or 0))[:10]
        verb = tasks.tr("stop.verb.pause" if is_stop else "stop.verb.resume")
        if cand: lines.append(T('现在可以{0}的任务：{1}', verb, T('、').join(tasks.ref(t) for t in cand)))
        else: lines.append(T('现在没有可以{0}的任务。', verb))
        return "\n".join(lines)
    if (br.slash_matches(text, "schedules") or br.slash_matches(text, "schedule")) and not owner:
        return br.owner_refusal("/schedules", "view")   # 清单会带主人私聊里建的定时任务标题；docs/tasks.md 约定这是主人命令
    if slash_exact(text, "schedules"): return sch.list_text(tasks._me())
    m = re.match(r"^/schedule\s+(pause|resume|stop|approve)\s+(\S+)$", text) if br.slash_matches(text, "schedule") else None
    if m:
        decider = (lambda pid: br.perm_decide(pid, "once", br.OWNER_NAME)) if owner else None
        return sch.command(tasks._me(), m.group(1), m.group(2), owner, {"key": br.session_key(ev)}, perm_decide=decider)[1]
    if br.slash_matches(text, "schedule"):
        if re.match(r"^/schedule\s+(pause|resume|stop|approve)\s*$", text): return sch.usage(tasks._me())
        bad = re.match(r"^/schedule\s+(\S+)", text)
        if bad and bad.group(1) not in ("pause", "resume", "stop", "approve"):
            return sch.unknown_verb(tasks._me(), bad.group(1)) + "\n" + sch.usage(tasks._me())
        return sch.list_text(tasks._me()) + "\n\n" + sch.usage(tasks._me())   # #97：单发或写错，回列表和用法，不交给主控
    approve_pat = "(" + re.escape(br.APPROVE_CMD) + "|" + re.escape(br.REJECT_CMD) + ")"
    m = re.match(r"^" + approve_pat + r"\s+(g\d+)\s*$", text)
    if m: return br.grant_decide(m.group(2), m.group(1) == br.APPROVE_CMD) if owner else T('读权限只有主人能批。')
    m = re.match(r"^" + approve_pat + r"\s+(m\d+)\s*$", text)
    if m: return tasks.members.approve(tasks._me(), m.group(2), m.group(1) == br.APPROVE_CMD) if owner else T('成员权限只有主人能批。')
    m = re.match(r"^" + approve_pat + r"\s+(\S+\.a\d+)\s*$", text)
    if m: return acts.approve(tasks._me(), m.group(2), m.group(1) == br.APPROVE_CMD) if owner else T('动作只有主人能批。')
    if br.slash_matches(text, "why") and not re.match(r"^/why\s+\S+(?:\s+\S+)?$", text): return tasks.tr("why.usage")   # 没写看哪个任务、写多了：当场回用法，不交给主控
    m = re.match(r"^/why\s+(\S+)(?:\s+(\S+))?$", text) if br.slash_matches(text, "why") else None
    if m: return br.why_text(m.group(1), ev, bool(m.group(2)) and m.group(2).lower() in {"all", "detail", "details"} | {tasks.tr("why.all").lower(), tasks.tr("why.detail").lower()})
    m = re.match(r"^/(bind|unbind)(?:\s+(\S+))?$", text) if any(br.slash_matches(text, c) for c in ("bind", "unbind")) else None
    if m:
        if not owner: return T('绑定只有主人能改。')
        if ev.get("chat_type") == "p2p": return T('绑定是给群用的：在群里发 /bind 短名。')
        if m.group(1) == "unbind": br.bindings.pop(ev.get("chat_id", ""), None); br.save(br.BIND_FILE, br.bindings); return T('解绑了，这个群的消息回到主控。')
        if not m.group(2):   # 群里只发了 /bind：当场说要写项目短名、列出现有的，不交给主控
            ps = sorted(br.projects())
            return tasks.tr("bind.usage", projects="、".join(ps)) if ps else tasks.tr("bind.usage_no_project")
        if m.group(2) not in br.projects(): return T('没有项目 {0}。', m.group(2))
        br.bindings[ev.get("chat_id", "")] = m.group(2); br.save(br.BIND_FILE, br.bindings)
        return T('绑好了：这个群的消息直接交给 {0} 的主负责人。/unbind 解绑。', m.group(2))
    return None


def decision_rows(s):
    """决策日志里跟这个写法有关的记录（任务、定时任务、发消息的人），时间在前。日志还没有就是空的。"""
    if not os.path.exists(tasks.DECISIONS): return []
    with open(tasks.DECISIONS) as f: return [r for r in (json.loads(l) for l in f if l.strip()) if s in (r.get("task"), r.get("sender"), r.get("schedule"))]


def why_row(r):
    """决策记录的一行：时间、原因。原因开头已经写着这件事（“等待：等内存…”）就不再把名字重复一遍。"""
    kind, why = r.get("kind") or "", str(r.get("why") or r.get("to") or "")
    if kind and why and (why.startswith(kind) or kind[0] == why[0]): return f"{tasks.tzfmt('%m-%d %H:%M', r['ts'])} {why}"
    return f"{tasks.tzfmt('%m-%d %H:%M', r['ts'])} {kind}" + T('：') + why


def why_facts(t, ev):
    """/why 的结论和能做的事：(一句话结论, [能做的事])。结论先说在等什么、预计何时轮到；能做的事只列这个人真能发的命令，主人的命令不替同事写。"""
    n, BT, owner = tasks.ref(t), br.BT, br.is_owner(ev)
    _seen, _pool, _by_id = br.visible_pool(ev)
    can = br.can_steer(t, ev, pool=_pool, by_id=_by_id)
    st, why, proj = t["status"], t.get("wait_why") or "", t.get("project") or ""
    cmd = lambda c: BT + c + BT
    acts = []
    if tasks.is_held(t):
        concl = tasks.tr("why.held", ref=n)
        if owner: acts.append(tasks.tr("why.do_resume", cmd=cmd(f"/resume {n}")))
    elif st == "pending":
        concl = tasks.tr("why.pending", ref=n, owner=br.owner_as(owner))
        if owner:
            verb, pid = ("allow", t["perm"]) if t.get("perm") else ("approve", n)
            acts.append(tasks.tr("why.do_decide", allow=cmd(tasks.present.approval_cmd(verb, pid)), deny=cmd(tasks.present.approval_cmd("deny" if verb == "allow" else "reject", pid))))
    elif st == "approved":
        paused = tasks.quota_paused()
        if paused and (t.get("quota_hold") or tasks.agent_of(t).name == "claude"):   # 跟放不放它开工的判断同一个条件（bridge_watch）
            concl = tasks.tr("why.quota", ref=n, until=tasks.tzfmt('%m-%d %H:%M', paused["until"]))
            if owner: acts += [tasks.tr("why.do_quota", cmd=cmd(f"/quota zcode {n}")), tasks.tr("why.do_quota_status", cmd=cmd("/quota"))]
            else: acts.append(tasks.tr("why.do_ask_owner", owner=br.owner_as(False), cmd=cmd("/quota")))
        else:
            concl = tasks.tr("why.waiting", ref=n, why=tasks.disp_wait_why(why)) if why else tasks.tr("why.queued", ref=n)
            others = [tasks.ref(x) for x in _seen if x["status"] == "running" and x["id"] != t["id"] and not tasks.is_chat_task(x) and br.can_steer(x, ev, pool=_pool, by_id=_by_id)][:3]
            acts.append(tasks.tr("why.do_cancel", cmds=join_words(cmd(f"/task cancel {x}") for x in others)) if others else tasks.tr("why.do_nothing"))
    elif st == "running":
        concl = tasks.tr("why.running", ref=n, age=br.age_text(t))
        if can: acts.append(tasks.tr("why.do_stop", cmd=cmd(f"/task cancel {n}")))
    elif st == "waiting":
        concl = tasks.tr("why.waiting_reply", ref=n, who=br.owner_as(owner) if t["requester"].get("owner") else t["requester"]["name"])
        if can: acts.append(tasks.tr("why.do_reply", cmd=cmd(f"{n} " + tasks.tr("why.reply_word"))))
    else:
        concl = tasks.tr("why.ended", ref=n, state=tasks.LABEL.get(st, st))
        if st in ("failed", "lost") and can: acts.append(tasks.tr("why.do_continue", cmd=cmd(f"{n} " + tasks.tr("why.continue_word"))))
    return concl, acts


def why_body(t, ev):
    """/why 的首屏：一句结论，接着是能做的事（没有就说不用做什么）。"""
    concl, acts = br.why_facts(t, ev)
    return [concl, tasks.tr("why.can")] + ["· " + x for x in acts] if acts else [concl, tasks.tr("why.do_nothing")]


def why_records(rows, full, ref, plain=False):
    """/why 的决策记录（内部怎么算的），最近的在前。默认折叠：只留 3 条，末尾提示怎么看全部；展开最多 20 条，超了在标题里写明只显示了多少、一共多少。
    plain（企微，没有折叠）：不写“折叠详情”标记，当一条单独的详情消息。"""
    recs = [br.why_row(r) for r in rows[::-1]]
    if not full: return br.fold_detail(recs, 3, br.BT + f"/why {ref} " + tasks.tr("why.all") + br.BT, title=tasks.tr("why.records"))
    shown, total = recs[:20], len(recs)
    head = tasks.tr("why.plain_head" if plain else "fold.detail_head") + tasks.tr("why.records")
    if total > len(shown): head += tasks.tr("why.shown_of_total", shown=len(shown), total=total)
    return [head] + shown


def why_text(s, ev, full=False):
    """/why 短名#N：首屏只有一句结论（在等什么、预计何时轮到）和能做的事。决策记录是内部怎么算的，放在末尾的折叠详情里
    （最近的在前，只留 3 条），写“全部”或“详情”才展开（最多 20 条，超了写明一共多少条）。
    企微没有折叠：默认只发结论和能做的事，详情要用“/why 短名#N 详情”单独看。
    找不到这个任务，或者说话的人看不到它（别的聊天的）：都按没有此任务回，不说它的近况，也不拿决策记录承认它存在（两种情况只差编号）。"""
    seen_pool, pool, by_id = br.visible_pool(ev)
    t, cands = tasks.resolve(s, br.command_resolve_pool(ev, pool, by_id))
    if t and ev.get("chat_type") == "group" and br.private_origin_node(t, pool=pool, by_id=by_id):
        return tasks.tr("task.private_origin_group")
    plain, seen = not br.channels.of(ev).caps.fold, bool(t)   # 不支持折叠的渠道（企微）不带折叠详情
    if not seen:   # 编号不存在和被藏的一样回，不留差别；和 /task 一样只从这个人在这个聊天里看得到的任务里列相近的
        if len(cands) > 1: return br.ambiguous(s, cands, br.in_group(ev), ev=ev)
        if ev.get("chat_type") == "group":
            denied = br.group_ref_denied(s, ev, seen_pool, pool, by_id)
            if denied: return denied
        return br.not_found(s, seen_pool, br.in_group(ev), ev=ev)
    rows = br.decision_rows(s)
    ref = tasks.ref(t)
    if plain and not full:   # 企微：详情不带出去，只留一句怎么单独要
        out = br.why_body(t, ev)
        return "\n".join(out + [tasks.tr("why.detail_hint", cmd=br.BT + f"/why {ref} " + tasks.tr("why.detail") + br.BT)] if rows else out)
    if plain:   # 企微要详情时单独给详情这一条，不重复结论
        return "\n".join(br.why_records(rows, full, ref, plain)) if rows else tasks.tr("why.no_records", ref=s)
    out = br.why_body(t, ev)
    if rows: out += br.why_records(rows, full, ref, plain)
    return "\n".join(out)
