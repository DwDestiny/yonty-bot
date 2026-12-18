"""发起人认定和任务可见性的唯一入口。

Input:  调用方交进来的事件字典或发起人记录、实例配置、tasks 模块（tk）、问主人身份的函数（bridge.is_owner）或渠道对象
Output: actor_of（唯一主体对象）、owner_ids_of（全部已知的主人编号）、can_show / can_steer（看得到、管得了）、always_key（“总是允许”的身份键）、
        visibility_initiator（可见性口径的最初发起人）
Pos:    app/ 下只放纯函数的模块：不读实例状态、不认 bridge。bridge_commands.can_see / can_steer / initiator_can_see、飞书菜单、
        tasks._requester_initiator、bridge_perms 的“总是允许”键都转到这里；别处再直接比 owner_open_id、requester["id"] 由 tests/test_actor_ratchet.py 拦。
        钩子层（app/hooks/）只读 FCB_* 环境变量，不导入本模块。
"""

INITIATOR_TYPES = ("human", "schedule", "webhook", "service")


def _s(v):
    return v if isinstance(v, str) else ""


def actor_of(ev, is_owner_fn=None, channel_of_fn=None):
    """事件字典或已有的发起人记录 → 唯一主体对象 {"type": "human"|"system", "channel": ..., "id": ..., "owner": ..., "app": ..., "name": ...}（system 另带 ref）。
    事件（带 sender_id）：编号、名字按发消息的人取；是不是主人问 is_owner_fn，没给就问渠道对象（channel_of_fn 给的）的 is_owner——整个事件原样交过去，
    次要飞书应用的 feishu_app 跟着走，主应用的编号在别的应用下不被当成主人。两边都没给时只认事件自己写的 owner（带 sender_id 的事件才算；
    没有 sender_id、type 又不是发起人记录的字典，自称的 owner 不认）。
    channel_of_fn 返回 Channel 渠道对象（具备 .name 与 .is_owner）或 None：事件自己没写渠道时才取它的 name，只读这一次。
    发起人记录（type 是 human，或定时、外部事件、服务）：照记录认，不再问——记录是服务当时认定的。"""
    d = ev if isinstance(ev, dict) else {}
    app, typ = _s(d.get("feishu_app")), d.get("type")
    if typ in INITIATOR_TYPES and "sender_id" not in d:
        if typ != "human":
            return {"type": "system", "channel": "", "id": "", "owner": False, "app": app, "name": _s(d.get("name")), "ref": _s(d.get("ref"))}
        return {"type": "human", "channel": _s(d.get("channel")), "id": _s(d.get("id")), "owner": d.get("owner") is True, "app": app, "name": _s(d.get("name"))}
    ch = channel_of_fn(d) if channel_of_fn is not None else None
    ask = is_owner_fn if is_owner_fn is not None else getattr(ch, "is_owner", None)
    # 没人可问时只认事件自己写的 owner；连 sender_id 都没有的字典不是事件，它自称的主人没人校验过，不认
    owner = bool(ask(d)) if ask is not None else d.get("owner") is True and _s(d.get("sender_id")) != ""
    return {"type": "human", "channel": _s(d.get("channel")) or (_s(ch.name) if ch is not None else ""), "id": _s(d.get("sender_id")),
            "owner": owner, "app": app, "name": _s(d.get("sender_name"))}


def owner_ids_of(cfg, extra_ids=()):
    """全部已知的主人编号，哪个渠道的不区分，只用来认“这个编号是不是主人”：顶层 owner_open_id、各渠道的 owner_id、
    各应用项（channels.*.apps）的 owner_open_id（次要飞书应用下主人的编号和主应用不同）、调用方交来的缓存编号。空串不算。"""
    ids = set()
    chans = cfg.get("channels") if isinstance(cfg, dict) and isinstance(cfg.get("channels"), dict) else {}
    if isinstance(cfg, dict): ids.add(_s(cfg.get("owner_open_id")))
    for c in chans.values():
        if not isinstance(c, dict): continue
        ids.add(_s(c.get("owner_id")))
        apps = c.get("apps") if isinstance(c.get("apps"), list) else [c.get("apps")]
        ids.update(_s(x.get("owner_open_id")) for x in apps if isinstance(x, dict))
    ids.update(_s(x) for x in (extra_ids or ()))
    ids.discard("")
    return ids


def feishu_owner_fp(cfg, app_id=""):
    """主人编号缓存认的配置指纹：app_id、owner_open_id、owner_union_id、owner_user_id 任一变了缓存就失效重查。
    指纹即原文拼接（不是密钥，不怕读）；空值和没写区分开。app_id 是这个应用有效的 app_id（凭据文件解析后的），调用方给；
    bridge_channels 写缓存和 tasks 认主人都拿这一个算，两处不各写一套。"""
    c = cfg if isinstance(cfg, dict) else {}
    return "\x1f".join([str(app_id or ""), str(c.get("owner_open_id") or ""), str(c.get("owner_union_id") or ""), str(c.get("owner_user_id") or "")])


def feishu_owner_cache_hit(row, fp, now, ttl=7 * 86400):
    """一条主人编号缓存还能不能用：形状对、指纹对得上、没过期。at 不是数当过期：重查一遍，不当命中也不当永久失效。能用返回 row，不然 None。"""
    if not isinstance(row, dict) or not row.get("open_id"): return None
    if row.get("fp") != fp: return None
    at = row.get("at")
    if not isinstance(at, (int, float)) or now - at > ttl: return None
    return row


def always_key(actor):
    """"总是允许”规则的身份键 同事:<渠道>:<编号>，定时任务和长任务两处同一个写法。永远用编号；只有老历史记录里完全没编号的才退回显示名
    （改了显示名就不再命中，宁可多问一次）。渠道、编号、名字都没有的返回空串：认不出人的请求不发“总是允许”。"""
    a = actor if isinstance(actor, dict) else {}
    who = _s(a.get("id") or a.get("sender_id")) or _s(a.get("name") or a.get("sender_name"))
    return "同事:{0}:{1}".format(_s(a.get("channel")), who) if who else ""


def visibility_initiator(tk, t, pool=None, seen=None, by_id=None):
    """可见性口径的最初发起人：先沿上游链找派出这一轮的人，再看自己建轮时记下的 initiator，最后才看需求根；
    不看后来塞进收件箱的话。混进主人轮的一句同事话会把派活批准口径从严，但不能因此把这件任务算成同事发起、
    向他露出原任务内容；同事自己起的一轮（哪怕挂在别人的需求根下）和它派出的活，他本人看得到。
    pool/by_id 给了就只用这一份快照，不再重扫全部任务。"""
    if not isinstance(t, dict): return {}
    seen = set(seen or ())
    tid = t.get("id")
    if tid in seen: return {}
    if tid is not None: seen.add(tid)
    if pool is None and by_id is None: pool = tk.all_tasks()

    def human(x):
        ini = tk.clean_initiator(x)
        return ini if ini.get("type") == "human" and ini.get("id") else {}

    pid = (t.get("dispatched_by") or {}).get("task")
    parent = None
    if pid:
        parent = (by_id.get(pid) if by_id is not None else next((x for x in pool if isinstance(x, dict) and x.get("id") == pid), None)) or tk.load(pid)
        if ini := visibility_initiator(tk, parent, pool, seen, by_id): return ini
    elif ini := human(t.get("initiator")):
        return ini   # 不是谁派出的：这件任务本身就是一轮，建轮时记下的就是这一轮的发起人
    root = tk.root_task(t, pool, by_id)
    if isinstance(root, dict) and root.get("id") != tid:
        if ini := visibility_initiator(tk, root, pool, seen, by_id): return ini
    for row in ((t.get("need") or {}).get("origin") or []):
        if ini := human((row or {}).get("initiator")): return ini
    if parent is None:
        if ini := human(t.get("initiator")): return ini
    return human(tk._requester_initiator(t))


def can_show(tk, t, actor, pool=None, by_id=None):
    """actor 能不能看到任务 t：主人看全部；非主人真人只看服务认定的最初发起人是自己的那几件（比渠道和编号，不看任务落在哪个聊天、
    不看后来混进同一轮的话）。成员替人转手的活，发起人在自己的私聊里也看得到；同群别人发起的活看不到。"""
    a = actor_of(actor)
    if a["type"] != "human" or not a["id"] and not a["owner"]: return False
    if a["owner"]: return True
    vi = visibility_initiator(tk, t, pool, by_id=by_id)
    return vi.get("type") == "human" and bool(vi.get("id")) and vi.get("channel") == a["channel"] and vi.get("id") == a["id"]


def can_steer(tk, t, actor, pool=None, by_id=None):
    """actor 能不能给任务 t 补充指令、回答提问、取消：和 can_show 同一个口径。主人管全部；同事对自己最初发起、后来由负责人拆派的子任务
    （和转手给别人的活）一样管得了——看得到就管得了。同群别人既看不到也管不了。主人专属的事（/task close、reassign、放开预算）不在这里放，各自仍只认 owner。"""
    return can_show(tk, t, actor, pool, by_id=by_id)
