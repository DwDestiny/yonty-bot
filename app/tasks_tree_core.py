"""任务树模型、父子根关系与溯源。

Input:  任务记录、发起人和来源会话
Output: 需求根、可见性、父子根关系和溯源函数
Pos:    tasks.py 的任务树核心部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

tk: object   # tasks.py 加载本模块前放进来

__all__ = ['TITLE_SOURCES', 'ORIGIN_KEYS', 'INITIATOR_TYPES', '_init_text', 'clean_initiator', 'human_initiator', 'system_initiator', 'same_human',
    'round_initiator', 'round_open_to', 'initiator_needs_owner', 'owner_home', 'origin', '_origin_full_shape', 'origin_from', 'origin_place',
    'INSTRUCTION_KIND', 'NOTE_KIND', 'SERVICE_WHO', 'NEED_KIND', 'WORK_KIND', 'NEED_CLS', 'INSTRUCTION_CLS', 'RECOVERY_CLS', 'MATERIAL_CLS',
    'CHAIN_CLS', 'TREE_DEFAULT', 'TITLE_LEN_MIN', 'TITLE_LEN_MAX', 'TITLE_COPY_SIM_MIN_ZH', 'TITLE_COPY_SIM_MIN_EN', 'TITLE_COPY_VERBATIM_MIN',
    'TITLE_BAD_PREFIX', 'title_text', 'check_title', 'title_error', 'need_origin', 'empty_need', 'append_need_source', '_source_line', '_hash_text',
    'tree_conf', '_workflow_default_builtin', 'current_rules', 'rules_snapshot', '_need_root_fields', 'create_need_root', '_tree_of_parent',
    'normalize_tree_fields', 'is_need_root', 'root_task', 'origin_chat_id', '_origin_group', '_group_speaker', 'group_entry_visible',
    'group_task_filters', 'task_caller_speaker', '_task_scope_can', 'task_caller_can_show', 'task_caller_can_steer', 'task_need_scope',
    'same_group_task', 'same_group_pool', '_requester_initiator', 'task_initiator', 'inherited_initiator', 'tree_nodes', 'node_title']


TITLE_SOURCES = ("command", "goal", "plan", "schedule", "trigger", "review", "legacy")

ORIGIN_KEYS = ("channel", "chat_type", "chat_id", "message_id", "key")

INITIATOR_TYPES = ("human", "schedule", "webhook", "service")

def _init_text(v):
    return v if isinstance(v, str) else ""

def clean_initiator(d):
    """服务认定的发起人形状。human 有身份和来源会话；schedule/webhook/service 只记类型、名字和来源编号。
    不是这个形状的一律返回空 dict：调用方不许拿智能体交来的字段当发起人。"""
    if not isinstance(d, dict): return {}
    typ = d.get("type")
    if typ not in tk.INITIATOR_TYPES: return {}
    if typ != "human":
        return {"type": typ, "name": tk._init_text(d.get("name")), "ref": tk._init_text(d.get("ref"))}
    return {"type": "human", "channel": tk._init_text(d.get("channel")), "id": tk._init_text(d.get("id")), "name": tk._init_text(d.get("name")),
            "owner": d.get("owner") is True,
            "chat_type": d.get("chat_type") if d.get("chat_type") in ("p2p", "group") else "",
            "chat_id": tk._init_text(d.get("chat_id")), "key": tk._init_text(d.get("key")), "message_id": tk._init_text(d.get("message_id"))}

def human_initiator(channel="", id="", name="", owner=False, chat_type="", chat_id="", key="", message_id=""):
    """服务自己拼真人发起人；owner 是“这个人是不是主人”，和群/私聊给不给主人权限是两件事。"""
    return tk.clean_initiator({"type": "human", "channel": channel, "id": id, "name": name, "owner": owner,
                            "chat_type": chat_type, "chat_id": chat_id, "key": key, "message_id": message_id})

def system_initiator(kind, ref="", name=""):
    """定时、外部事件、服务合成轮次的发起人。它们不按非主人真人报批，批准严格度沿用各自原规则。"""
    return tk.clean_initiator({"type": kind if kind in tk.INITIATOR_TYPES and kind != "human" else "service", "ref": ref, "name": name or kind})

def same_human(a, b):
    """两个发起人是不是同一个真人：渠道和 sender id 都一样才算；缺 id 的老记录不猜。"""
    a, b = tk.clean_initiator(a), tk.clean_initiator(b)
    return a.get("type") == b.get("type") == "human" and bool(a.get("id")) and a.get("channel") == b.get("channel") and a.get("id") == b.get("id")

def round_initiator(t):
    """一件任务这一轮的发起人：5.0 起建轮时记在任务上；老任务退回requester。主人后来在同事起的那一轮里插话不改这个值。"""
    return tk.clean_initiator((t or {}).get("initiator")) or tk._requester_initiator(t or {})

def round_open_to(t, initiator, pool=None, by_id=None):
    """这一轮收不收这个真人的直达话：一轮只有一个发起人；主人谁起的轮都能插话，非发起人另起一轮。非真人（回报、服务留言）不受这条限制。
    群聊里的轮次还要同群：发起人、任务和所在需求根都在同一个群，跨群/私聊的轮次不收。"""
    init = tk.clean_initiator(initiator)
    if init.get("type") == "human" and init.get("chat_type") == "group":
        ch = init.get("channel") or ""
        cid = init.get("chat_id") or tk.origin_chat_id(init)
        if not tk.same_group_task(t, ch, cid, pool=pool, by_id=by_id): return False
    if init.get("type") != "human" or init.get("owner"): return True
    return tk.same_human(tk.round_initiator(t), init)

def initiator_needs_owner(init):
    """只有真人、且不是主人的发起人才要先请主人批；定时/外部事件/服务合成轮次不由这条规则加严。"""
    init = tk.clean_initiator(init)
    return init.get("type") == "human" and not init.get("owner")

def owner_home():
    """主人私聊作为一件任务的回报去处：服务进程里问 bridge 设的 HOME（取法照服务替主人私聊）；命令行进程里没有 bridge，按缺省渠道的私聊。"""
    home = dict(tk.HOME()) if tk.HOME else {"channel": tk.DEFAULT_CHANNEL, "chat_id": "", "chat_type": "p2p"}
    home.setdefault("message_id", "")
    home.setdefault("key", "")
    return home

def origin(channel, chat_type, chat_id="", message_id="", key="", **extra):
    """任务来源（origin）的唯一构造入口：渠道、私聊还是群必填，缺了或类型不对当场报错——
    来源形状只有一个地方拼，谁随手拼个缺字段的字典，线上就不会隔几天换个键 KeyError。
    读只经 origin_place；老任务记录缺字段的照旧能读，不迁移。extra 收 thread/thread_id/root_id/feishu_app/via 这类附带键，空值不进。"""
    if not isinstance(channel, str) or not channel: raise ValueError(tk.tr("origin.make.channel"))
    if chat_type not in ("p2p", "group"): raise ValueError(tk.tr("origin.make.chat_type"))
    for k, v in (("chat_id", chat_id), ("message_id", message_id), ("key", key)):
        if v is not None and not isinstance(v, str): raise ValueError(tk.tr("origin.make.type", field=k))
    o = {"channel": channel, "chat_type": chat_type, "chat_id": chat_id or "", "message_id": message_id or "", "key": key or ""}
    for k, v in extra.items():
        if v not in (None, ""): o[k] = v
    return o

def _origin_full_shape(o):
    """来源字典的固定形状：五个基本键都在，缺键或值不是字符串的补空串；已经齐全的原件直接给回。"""
    if all(isinstance(o.get(k), str) for k in tk.ORIGIN_KEYS): return o
    filled = dict(o)
    for k in tk.ORIGIN_KEYS:
        if not isinstance(filled.get(k), str): filled[k] = ""
    return filled

def origin_from(d, task=None):
    """外面来的数据（事件、老记录、命令行、webhook）拼任务来源：先经 origin_place 补齐（缺什么记一条决策），再进构造入口。
    chat_type 写了但认不出时按 origin_place 的同一规矩归一；只有代码自己拼错（直接调 origin）才报错。"""
    f = tk.origin_place(dict(d or {}), task)
    extra = {k: v for k, v in f.items() if k not in ("channel", "chat_type", "chat_id", "message_id", "key")}
    return tk.origin(f.get("channel"), f.get("chat_type"), f.get("chat_id"), f.get("message_id"), key=f.get("key") or "", **extra)

def origin_place(o, task=None):
    """一条记录的 origin（任务的回报去处）取齐全的渠道、聊天、私聊还是群。读 origin 的地方都从这里取，不抛 KeyError。
    没有可投递的去处（聊天、会话键、可引用的消息都没有）按主人私聊补齐并记一条决策；只记得部分的去处保留着，缺渠道照老规矩补飞书，
    会话键里写明渠道和私聊还是群的照键补。渠道登记表在而来源点名的渠道没登记：整个按主人私聊补齐并记一条决策；登记表没装或导不进来时
    认不出的渠道原样留着，不猜成飞书（_key_parts）。chat_type 写了但不是 p2p/group（含空串）时，会话键看得出的照键，看不出的按 group；
    完全没写这个键、有聊天号又不是主人私聊的也按 group，别的照缺字段的老规矩。返回的固定形状有 channel、chat_type、chat_id、message_id、key 五个键，缺的补空串；已经齐全的原样给回，不记。"""
    if not isinstance(o, dict): o = {}
    home = tk.owner_home()
    key = o.get("key") or ""
    key_channel, ps = tk._key_parts(key)
    key_type = {"p2p": "p2p", "grp": "group"}.get(ps[0] if ps else "", "")
    bad_type = o.get("chat_type") is not None and o.get("chat_type") not in ("p2p", "group")
    if bad_type: o = dict(o, chat_type="")   # 认不出的词和空串不是没写：其它去处照补，类型最后归成键里的私聊，否则成群
    registry = tk._channels()
    unknown_channel = bool(registry and isinstance(o.get("channel"), str) and o.get("channel") and o.get("channel") not in registry.CHANNELS)
    routed = bool(o.get("chat_id") or key or o.get("message_id"))
    owner_shape = not routed and o.get("channel") == home.get("channel") and o.get("chat_type") == "p2p"
    if not unknown_channel and owner_shape and (o.get("chat_id") or not home.get("chat_id")): return tk._origin_full_shape(o)   # 服务替主人私聊的形状：飞书空着也能按主人发
    miss = [k for k in ("channel", "chat_type") if not o.get(k)]
    how = ""
    if unknown_channel:
        filled, how = dict(o, **home), "unknown_channel"   # 哪个渠道对象都不认这个名字：整个按主人私聊投，不猜成飞书
    elif owner_shape:
        filled, miss, how = dict(o, chat_id=home["chat_id"]), ["chat_id"], "owner"   # 企微私聊的聊天 ID 就是主人 ID，空着发不出去
    elif not routed:
        filled = dict(o, **home)   # 没有可投递的去处（线上那种只有渠道的）：整个按主人私聊
        if not o.get("chat_id"): miss.append("chat_id")
        how = "owner"
    else:
        filled = dict(o)
        if not filled.get("channel"): filled["channel"] = key_channel if key else tk.DEFAULT_CHANNEL   # 没写渠道照老规矩是飞书；键带渠道前缀的照键，登记表不在时认不出的那个词原样留着
        if not filled.get("chat_type"):   # 键里看不出来：写着聊天号又不是主人私聊的按群，认不出不往宽处猜
            filled["chat_type"] = key_type or ("group" if o.get("chat_id") and o.get("chat_id") != home.get("chat_id") else "p2p")
        if not o.get("chat_id") and not key and o.get("message_id"):
            miss.append("chat_id")   # 只有消息号：能引用回复的渠道回那条消息，不能的转主人私聊
            how = "message"
        elif miss: how = "partial"
    if bad_type: filled["chat_type"] = key_type or "group"   # 私聊等于更大权限：认不出的类型零证据不能往宽处猜
    filled = tk._origin_full_shape(filled)
    if not miss and filled == o: return o   # 已经齐全的原件直接给回：调用方靠对象身份认“没补过”
    if how == "unknown_channel":
        mark = ((task or {}).get("id"), o.get("channel"), how)
        if mark not in tk._ORIGIN_TOLD:
            tk._ORIGIN_TOLD.add(mark)
            tk.decide(tk.tr("origin.channel_unknown"), **({"task": tk.ref(task)} if (task or {}).get("id") else {}), why=o.get("channel"))
    elif miss:
        mark = ((task or {}).get("id"), tuple(miss), how)
        if mark not in tk._ORIGIN_TOLD:
            tk._ORIGIN_TOLD.add(mark)
            why = {"owner": "origin.place.why", "message": "origin.place.why_message"}.get(how, "origin.place.why_partial")
            tk.decide(tk.tr("origin.place.decide"), **({"task": tk.ref(task)} if (task or {}).get("id") else {}), why=tk.tr(why, fields=tk.tr("misc.join").join(miss)))
    return filled

INSTRUCTION_KIND = tk.i18n.label("inbox_kind", "instruction", "zh")

NOTE_KIND = tk.i18n.label("inbox_kind", "note", "zh")

SERVICE_WHO = tk.i18n.label("actor", "service", "zh")   # 服务写进收件箱的署名；给人看时按实例语言显示

NEED_KIND = tk.i18n.label("tree_kind", "need", "zh")

WORK_KIND = tk.i18n.label("tree_kind", "work", "zh")

NEED_CLS = tk.i18n.label("tree_cls", "need", "zh")

INSTRUCTION_CLS = tk.i18n.label("tree_cls", "instruction", "zh")

RECOVERY_CLS = tk.i18n.label("tree_cls", "recovery", "zh")

MATERIAL_CLS = tk.i18n.label("tree_cls", "material", "zh")

CHAIN_CLS = (NEED_CLS, INSTRUCTION_CLS)            # 进需求链的两类：重做照带、收件箱转移照转；恢复、材料两类只留在那一个任务的收件箱里

TREE_DEFAULT = {"head_chars": 2000, "cloud_chars": 4000, "cloud_rules_chars": 2400,
                "rules_prompt_chars": 1200, "rules_shared_chars": 600, "rules_flow_chars": 600,
                "item_chars": 200, "path_items": 10, "report_chars": 600, "entry_chars": 400,
                "session_residue_chars": 6000}

# ---------- 任务树（MR1）：节点就是任务记录；tree 是结构，need 只在需求根上 ----------
TITLE_LEN_MIN, TITLE_LEN_MAX = 2, 40

TITLE_COPY_SIM_MIN_ZH, TITLE_COPY_SIM_MIN_EN = 40, 80   # 主人原话够长才查模糊重合：中文按字、英文按字符

TITLE_COPY_VERBATIM_MIN = 12   # 短原话也拦“大段逐字搬进标题”；几个字的重合不算

TITLE_BAD_PREFIX = tuple(tk.i18n.aliases("tree_bad_prefix", "dispatch") + tk.i18n.aliases("tree_bad_prefix", "instruction")) + ("[PLAN]", "[TODO]")

def title_text(s):
    """标题的规范化文本：首尾空白去掉，中间连续空白折成一个空格；服务不改写存下来的标题，只拿这份校验。"""
    return re.sub(r"\s+", " ", str(s or "").strip())

def check_title(title, owner_text=""):
    """一句话目标标题的结构校验。返回 i18n 键（空串是合格）；MR1 在建根和新建根第一次派活处硬拦，
    旧入口的兼容校验只做硬错误（空、换行、控制字符、照抄原话），长度另由入口逐步收紧。"""
    x = tk.title_text(title)
    if not x: return "tree.title.empty"
    if "\n" in str(title) or "\r" in str(title) or any(ord(c) < 32 for c in str(title)): return "tree.title.oneline"
    if x.startswith(tk.TITLE_BAD_PREFIX): return "tree.title.prefix"
    if any(x.startswith(w) for w in tk.i18n.aliases("tree_bad_start", "seen")): return "tree.title.copy"
    if x.endswith(("?", "？")): return "tree.title.question"
    if owner_text:
        y = tk.title_text(owner_text)
        if y == x or x == y[:20]: return "tree.title.copy"
        xl, yl = x.lower(), y.lower()
        if len(x) >= tk.TITLE_COPY_VERBATIM_MIN and xl in yl and len(x) * 5 >= len(y) * 3: return "tree.title.copy"   # 六成以上原话逐字搬进标题
        sim_min = tk.TITLE_COPY_SIM_MIN_ZH if any(0x4E00 <= ord(c) <= 0x9FFF for c in y) else tk.TITLE_COPY_SIM_MIN_EN
        if len(y) > sim_min and len(x) >= 8 and difflib.SequenceMatcher(None, xl, yl).ratio() >= 0.85: return "tree.title.copy"
    for ph in tk.i18n.aliases("tree_placeholder", "need") + tk.i18n.aliases("tree_placeholder", "chat"):
        pat = re.sub(r"[^\s\\]+\\#N", lambda _m: r"\S+#\d+", re.escape(ph)).replace(re.escape("X"), r"\S+")
        if re.fullmatch(pat, x): return "tree.title.copy"
    if re.search(r"#\d+", x) or re.fullmatch(r"\d+", x): return "tree.title.number"
    if x == tk.tr("task.inbox_rescue_title"): return "tree.title.copy"
    if len(x) > tk.TITLE_LEN_MAX: return "tree.title.long"
    return ""

def title_error(key):
    return tk.tr(key) if key else ""

def need_origin(text, src=None, idem="", ts=None, initiator=None):
    """主人原话一条：只追加，不改写。src 照抄触发它的消息来源，idem 让重试和迁入不重复。
    initiator 是服务在这一轮入口认定的发起人；不是服务字段的一律留空。"""
    row = {"text": str(text or ""), "src": dict(src or {}), "idem": str(idem or ""), "ts": ts or time.time()}
    ini = tk.clean_initiator(initiator or (src or {}).get("initiator"))
    if ini: row["initiator"] = ini
    return row

def empty_need(origin_missing=True):
    return {"origin": [], "rules": [], "source": [], "origin_missing": bool(origin_missing), "closed": 0}

def append_need_source(root, rows):
    """把一件活的来由记到需求根上（need.source）：主控转交那一轮服务给它看过的消息原文（前文、被引用的那条、主人那一句），
    谁说的、什么时候。按消息号去重、只增不改；原件包里印成“来由”一节。rows 是服务按会话记事取的，不收模型转述。"""
    if not root or not rows: return root
    need = dict(root.get("need") or tk.empty_need(True))
    have = {x.get("mid") for x in need.get("source") or []}
    need["source"] = list(need.get("source") or []) + [dict(x, at=time.time()) for x in rows if isinstance(x, dict) and x.get("mid") and x.get("mid") not in have]
    return tk.update(root["id"], need=need)

def _source_line(x):
    who = tk.tr("tree.entry.source_owner", name=x.get("who") or x.get("uid") or "?") if x.get("owner") else (x.get("who") or x.get("uid") or "?")
    return tk.tr("tree.entry.source_line", time=tk._fmt_entry_time(x.get("ts")), who=who, text=x.get("text") or "")

def _hash_text(text):
    return hashlib.sha256((text or "").encode()).hexdigest()[:12]

def tree_conf():
    """任务树原件包的预算。config.json 的 tasks.tree 只写要改的几项，缺的用默认。"""
    cfg = dict(tk.TREE_DEFAULT)
    extra = tk.T.get("tree")
    if isinstance(extra, dict): cfg.update({k: v for k, v in extra.items() if k in cfg})
    return cfg

def _workflow_default_builtin(project):
    """项目和实例都没写 workflow 时，需求树里按内置“版本负责人”当项目规矩；项目明写“无”不算没写。"""
    if not project: return False
    e = tk.members.pload(tk._me()).get(project) or {}   # 读不成时它自己回空档案；别的错照常抛出
    if isinstance(e, dict) and "workflow" in e: return False
    raw = (tk._mod("team").conf(tk.CFG) or {}).get("workflow")
    return raw is None or (isinstance(raw, str) and raw.strip() in ("", tk._mod("team").WF_DEFAULT))

def current_rules(project=""):
    """这个项目现在的三样规矩：常驻提示词、实例守则共享节、工作流。返回 [{kind, ref, hash, text}]，没有的不列。"""
    rows = []
    for _title, body in tk.persona_parts(project=project):
        if body: rows.append({"kind": "prompt", "ref": project, "hash": tk._hash_text(body), "text": body})
    shared = tk.shared_sections()
    if shared: rows.append({"kind": "rules", "ref": ",".join(tk.shared_titles()), "hash": tk._hash_text(shared), "text": shared})
    tm = tk._mod("team")
    gc = tm.gate_conf(tk._me(), project, tm.conf(tk.CFG)) if project else tm.conf(tk.CFG)
    if gc is None and tk._workflow_default_builtin(project): gc = dict(tm.conf(tk.CFG), workflow="")
    if gc is not None and not tm.shape_error(gc):
        wf = tm.workflow(gc, inst=tk.ROOT, cfg=tk.CFG)
        if wf.get("body"): rows.append({"kind": "workflow", "ref": wf.get("name") or wf.get("path") or "", "hash": tk._hash_text(wf["body"]), "text": wf["body"]})
    return rows

def rules_snapshot(project=""):
    """建需求根那一刻项目规矩的清单和快照：正文原样放进快照，need.rules 里只留来源和哈希。"""
    return tk.current_rules(project)

def _need_root_fields(repo, title, owner_words, src=None, idem="", requester=None, origin=None, title_source="command", initiator=None):
    rows = tk.rules_snapshot(tk.project_of(repo or "", tk.members.project_pool(tk._me())))
    need = tk.empty_need(origin_missing=not bool(owner_words))
    if owner_words: need["origin"] = [dict(tk.need_origin(owner_words, src, idem, initiator=initiator), n=1)]
    need["rules"] = [{"kind": x["kind"], "ref": x["ref"], "hash": x["hash"]} for x in rows]
    out = {"kind": tk.NEED_KIND, "title": title or "", "title_source": title_source if title else "legacy", "brief": "", "repo": repo or "",
           "status": "open", "requester": dict(requester or {"name": tk.OWNER_NAME, "type": "owner"}), "origin": dict(origin or {}),
           "need": need, "untitled": not bool(title), "_rules_snap": rows}
    ini = tk.clean_initiator(initiator or (src or {}).get("initiator"))
    if ini: out["initiator"] = ini
    return out

def create_need_root(repo, title, owner_words, src=None, idem="", requester=None, origin=None, title_source="command", initiator=None):
    """显式建一棵需求根。规矩快照写在根目录的 rules-snap.json；返回根任务。"""
    fields = tk._need_root_fields(repo, title, owner_words, src, idem, requester, origin, title_source, initiator)
    if not title: fields["untitled"] = True   # 空标题需求根只在直达建根这条因果链上登记；有标题的根不写这个跳过标记
    rows = fields.pop("_rules_snap")
    t = tk.create(**fields)
    tk.fsio.write_json(os.path.join(tk.tdir(t["id"]), "rules-snap.json"), rows, 1)
    t["need"]["rules"] = tk.load(t["id"])["need"]["rules"]
    return t

def _tree_of_parent(parent_id, existing):
    p = next((x for x in existing if x.get("id") == parent_id), None) if parent_id else None
    if not p and parent_id: p = tk.load(parent_id)
    if not p: return None, 0
    pt = p.get("tree") or {}
    root = pt.get("root") or p.get("id")
    depth = int(pt.get("depth") or 0) + 1
    return root, depth

def normalize_tree_fields(fields, existing):
    """建任务时补 tree：有 dispatched_by.task 或 tree.parent 的就是子节点，根和层深只从父节点推；否则自己是根。"""
    # dispatched_by.task 指向已经不在的父任务（升级前的旧记录、测试夹具）时按自根处理；显式写的 tree.parent 不在仍报错
    tree = dict(fields.get("tree") or {}) if isinstance(fields.get("tree") or {}, dict) else {}
    explicit = bool(tree.get("parent"))
    parent = tree.get("parent") or (fields.get("dispatched_by") or {}).get("task")
    if parent:
        if not isinstance(parent, int) and not (isinstance(parent, str) and parent.isdigit()): raise ValueError("tree parent missing")
        parent = int(parent)
    root, depth = tk._tree_of_parent(parent, existing)
    if parent and not root:
        if explicit: raise ValueError("tree parent missing")
        parent, depth = None, 0
    return {"root": int(root or fields.get("id") or 0), "parent": parent, "depth": depth}

def is_need_root(t):
    return bool(isinstance(t, dict) and t.get("kind") == tk.NEED_KIND and (t.get("tree") or {}).get("parent") is None)

def root_task(t, pool=None, by_id=None):
    if not t: return None
    rid = (t.get("tree") or {}).get("root")
    if not rid: return None
    if by_id is not None:
        x = by_id.get(rid)
        if x is not None: return x
        return tk.load(rid)
    pool = tk.all_tasks() if pool is None else pool
    return next((x for x in pool if x.get("id") == rid), None) or tk.load(rid)

def origin_chat_id(o):
    """来源记录的聊天 ID：优先 chat_id，缺时从会话键 p2p/grp 段取（和 bridge_relay.origin_chat 同口径，tasks 底层纯原语不导入 bridge）。"""
    o = o if isinstance(o, dict) else {}
    if o.get("chat_id"): return o["chat_id"]
    _ch, ps = tk._key_parts(o.get("key") or "")
    return ps[1] if len(ps) > 1 and ps[0] in ("p2p", "grp") else ""

def _origin_group(o):
    o = tk.origin_place(o)
    return (o.get("channel") or "", tk.origin_chat_id(o)) if o.get("chat_type") == "group" else ("", "")

def _group_speaker(ev_or_task):
    """从事件或任务记录取群位置：返回 (channel, chat_id)，不是群或缺字段给 ("", "")。"""
    x = ev_or_task if isinstance(ev_or_task, dict) else {}
    if isinstance(x.get("origin"), dict):
        o = tk.origin_place(x.get("origin"), x)
        return (o.get("channel") or "", tk.origin_chat_id(o)) if o.get("chat_type") == "group" else ("", "")
    return x.get("channel") or "", x.get("chat_id") or tk.origin_chat_id(x)

def group_entry_visible(row, speaker, root=None, kind="origin"):
    """群聊里每一条原话/追加给不给这句群消息看（严格失败关闭）：渠道或聊天号空一律 False。
    adds 只认发起人在本群的；origin 遇 moved_from/need-move 只认本群发起人；普通原话认本群发起人、
    同群 src 且没有异源 initiator、或历史老根首条 n==1；其余一律 False。"""
    if not isinstance(row, dict) or not isinstance(speaker, dict) or speaker.get("chat_type") != "group": return False
    ch = speaker.get("channel") or ""
    cid = speaker.get("chat_id") or tk.origin_chat_id(speaker)
    if not ch or not cid: return False
    def _ini_match(ini):
        ini = tk.clean_initiator(ini)
        return (ini.get("type") == "human" and ini.get("channel") == ch and ini.get("chat_type") == "group"
                and (ini.get("chat_id") or tk.origin_chat_id(ini)) == cid)
    def _src_match(s):
        if not isinstance(s, dict): return False
        s_ch = s.get("channel") or ""
        s_cid = s.get("chat_id") or tk.origin_chat_id(s)
        s_type = s.get("chat_type") or ("group" if s_cid and s.get("key") and ":grp:" in str(s.get("key")) else "")
        return bool(s_ch == ch and s_cid == cid and s_type != "p2p")
    ini = tk.clean_initiator(row.get("initiator"))
    if kind == "adds":
        return _ini_match(ini)
    src = row.get("src") if isinstance(row.get("src"), dict) else None
    if row.get("moved_from") or (src and src.get("ref") == "need-move"):
        return _ini_match(ini) if row.get("initiator") else _src_match(src)
    if _ini_match(ini): return True
    if _src_match(src) and (not ini or _ini_match(ini)): return True
    if not ini and not src and int(row.get("n") or 0) == 1: return True
    return False

def group_task_filters(ev_or_task, pool=None, by_id=None):
    """群聊任务读口用的 (pool, by_id, node_filter, entry_filter)；不是群返回 (pool, by_id, None, None)。"""
    x = ev_or_task if isinstance(ev_or_task, dict) else {}
    pool = tk.all_tasks() if pool is None else pool
    if by_id is None: by_id = {t.get("id"): t for t in pool if isinstance(t, dict)}
    if isinstance(x.get("origin"), dict):
        raw = x.get("origin")
        o = tk.origin_place(raw, x)
        if raw.get("chat_type") != "group" and o.get("chat_type") != "group": return pool, by_id, None, None
        ch, cid = ((raw.get("channel") or ""), (raw.get("chat_id") or "")) if raw.get("chat_type") == "group" else ((o.get("channel") or ""), tk.origin_chat_id(o))
        if not ch or not cid: return [], {}, (lambda _t: False), (lambda _row, kind="origin": False)
        speaker = tk.human_initiator(channel=ch, id="", name="", owner=False, chat_type="group", chat_id=cid)
    else:
        if x.get("chat_type") != "group": return pool, by_id, None, None
        ch, cid = x.get("channel") or "", x.get("chat_id") or tk.origin_chat_id(x)
        if not ch or not cid: return [], {}, (lambda _t: False), (lambda _row, kind="origin": False)
        speaker = dict(x, chat_type="group")
    nf = lambda t: tk.same_group_task(t, ch, cid, pool=pool, by_id=by_id)
    ef = lambda row, kind="origin": tk.group_entry_visible(row, speaker, kind=kind)
    return pool, by_id, nf, ef

def task_caller_speaker(t, pool=None):
    """任务代交 tree/need 时的调用方：可见性口径的最初发起人（不看请求字段，也不扫收件箱里后来混进来的话）。"""
    return tk.actor.visibility_initiator(tk._me(), t, pool)

def _task_scope_can(t, x, speaker, pool=None, by_id=None, steer=False):
    """任务代交 need/tree 的可见/可写判断：真人按 actor.can_show / can_steer，群聊再要求同群；
    非真人（定时、外部事件、服务）只看自己所在的需求根树。"""
    if not isinstance(x, dict) or not isinstance(t, dict): return False
    if isinstance(speaker, dict) and speaker.get("type") == "human":
        fn = tk.actor.can_steer if steer else tk.actor.can_show
        if not fn(tk._me(), x, speaker, pool=pool, by_id=by_id): return False
    else:
        root = tk.root_task(t, pool, by_id)
        rid = (root or {}).get("id") if isinstance(root, dict) else t.get("id")
        if rid is None or not (x.get("id") == rid or (x.get("tree") or {}).get("root") == rid): return False
    if isinstance(speaker, dict) and speaker.get("chat_type") == "group":
        ch = speaker.get("channel") or ""
        cid = speaker.get("chat_id") or tk.origin_chat_id(speaker)
        if not ch or not cid: return False
        if not tk.same_group_task(x, ch, cid, pool=pool, by_id=by_id): return False
    return True

def task_caller_can_show(t, x, speaker=None, pool=None, by_id=None):
    """任务代交 tree/need 的读权限：按调用方真实 actor 的 can_show（群聊还要同群）。"""
    if not isinstance(speaker, dict) or not speaker: speaker = tk.task_caller_speaker(t, pool)
    return tk._task_scope_can(t, x, speaker, pool, by_id, steer=False)

def task_caller_can_steer(t, x, speaker=None, pool=None, by_id=None):
    """任务代交 tree/need 的写权限：按调用方真实 actor 的 can_steer（群聊还要同群）。"""
    if not isinstance(speaker, dict) or not speaker: speaker = tk.task_caller_speaker(t, pool)
    return tk._task_scope_can(t, x, speaker, pool, by_id, steer=True)

def task_need_scope(t, pool=None, by_id=None):
    """任务代交 tree/need 的可见范围：(pool, by_id, node_filter, entry_filter, speaker, 全量池, 全量索引)。
    严格按继承发起人这个真实 actor 的 can_show 过滤；群聊再套 group_task_filters，缺渠道或聊天号失败关闭。"""
    allp = tk.all_tasks() if pool is None else pool
    if by_id is None: by_id = {x.get("id"): x for x in allp if isinstance(x, dict)}
    speaker = tk.task_caller_speaker(t, allp)
    false_nf = lambda _t: False
    false_ef = lambda _row, kind="origin": False
    if isinstance(speaker, dict) and speaker.get("chat_type") == "group":
        ch = speaker.get("channel") or ""
        cid = speaker.get("chat_id") or tk.origin_chat_id(speaker)
        if not ch or not cid: return [], {}, false_nf, false_ef, speaker, allp, by_id
        _p, _b, nf, ef = tk.group_task_filters(speaker, pool=allp, by_id=by_id)
    else:
        nf = ef = None
    seen = [x for x in allp if tk.task_caller_can_show(t, x, speaker, pool=allp, by_id=by_id)]
    seen_by = {x.get("id"): x for x in seen}
    if isinstance(speaker, dict) and speaker.get("chat_type") == "group" and not seen:
        return [], seen_by, false_nf, false_ef, speaker, allp, by_id
    return seen, seen_by, nf, ef, speaker, allp, by_id

def same_group_task(t, ch, cid, pool=None, by_id=None):
    """任务 t 和它所在的根都属于群里 (ch, cid)：严格失败关闭，渠道或聊天号空、根找不到、任一方不是同群都给 False。"""
    if not isinstance(t, dict) or not ch or not cid: return False
    root = tk.root_task(t, pool=pool, by_id=by_id)
    if not isinstance(root, dict): return False
    for x in (t, root):
        o = tk.origin_place(x.get("origin"), x)
        if o.get("chat_type") != "group" or o.get("channel") != ch or tk.origin_chat_id(o) != cid: return False
    return True

def same_group_pool(ev_or_task, pool=None, by_id=None):
    """单遍过滤出同群的非私聊任务列表：事件给 channel/chat_id/key，任务记录给 origin。"""
    x = ev_or_task if isinstance(ev_or_task, dict) else {}
    if isinstance(x.get("origin"), dict):
        o = tk.origin_place(x.get("origin"), x)
        ch, cid = (o.get("channel") or "", tk.origin_chat_id(o)) if o.get("chat_type") == "group" else ("", "")
    else:
        if x.get("chat_type") != "group": return []
        ch = x.get("channel") or ""
        cid = x.get("chat_id") or tk.origin_chat_id(x)
    pool = tk.all_tasks() if pool is None else pool
    if by_id is None: by_id = {t.get("id"): t for t in pool if isinstance(t, dict)}
    if not ch or not cid: return []
    return [t for t in pool if tk.same_group_task(t, ch, cid, pool=pool, by_id=by_id)]

def _requester_initiator(t):
    """升级前没有 initiator 的记录，照服务写下的 requester/origin 推一个出来。只认得出真人的才给真人：
    主人（owner 真、type 是 owner、id 是主人）是主人；有真 IM 身份的非主人按非主人。成员合成链的 member: 编号、
    服务叫醒轮留下的空编号不是真人证据，返回空，由调用方记 service——不能把它们当成非主人真人。"""
    req = t.get("requester") if isinstance(t.get("requester"), dict) else {}
    if not req: return {}
    rid = req.get("id") if isinstance(req.get("id"), str) else ""
    if t.get("schedule") or rid == "schedule": return tk.system_initiator("schedule", ref=t.get("schedule") or "", name=req.get("name") or "schedule")
    if rid == "trigger": return tk.system_initiator("webhook", name=req.get("name") or "webhook")
    o = t.get("origin") if isinstance(t.get("origin"), dict) else {}
    owner_ids = tk.actor.owner_ids_of(tk.CFG, tk._owner_ids_cached())   # 主应用、各渠道、各次要飞书应用下主人的编号：认主人只经 actor 这一个入口
    owner = req.get("owner") is True or req.get("type") == "owner" or bool(rid and rid in owner_ids)
    if not owner and (not rid or rid.startswith("member:")): return {}
    return tk.human_initiator(channel=req.get("channel") or o.get("channel") or "", id=rid, name=req.get("name") or "",
                           owner=owner,
                           chat_type=o.get("chat_type") or "", chat_id=o.get("chat_id") or "", key=o.get("key") or "", message_id=o.get("message_id") or "")

def task_initiator(t, pool=None, seen=None):
    """一件任务继承的服务侧发起人：任务自己、派它的父任务链、需求根原话、老记录的 requester。
    同一条链里只要进过非主人真人的话，后面的活就按那个非主人报批（主人原话和群友的话混在同一轮时从严，不能借主人那一头免批）。
    只供服务继承，操作请求里没有这个字段。"""
    if not isinstance(t, dict): return {}
    seen = set(seen or ())
    tid = t.get("id")
    if tid in seen: return {}
    if tid is not None: seen.add(tid)
    first = {}

    def take(ini):
        nonlocal first
        ini = tk.clean_initiator(ini)
        if not ini: return {}
        if tk.initiator_needs_owner(ini): return ini
        if not first or (first.get("type") == "service" and ini.get("type") != "service"): first = ini   # service 是认不出时的兜底，不盖住链上后来认出的真人/定时/外部事件
        return {}

    if tid is not None:
        rows = tk.inbox_items(tid)
        for row in reversed(rows):   # 最新的非主人输入最可能解释这次派活；身份用于权限请求的“这位同事”
            if hit := take((row or {}).get("initiator")): return hit
    if hit := take(t.get("initiator")): return hit
    pid = (t.get("dispatched_by") or {}).get("task")
    if pid:
        parent = next((x for x in (pool if pool is not None else []) if isinstance(x, dict) and x.get("id") == pid), None) or tk.load(pid)
        ini = tk.task_initiator(parent, pool, seen)
        if hit := take(ini): return hit
    root = t if tk.is_need_root(t) else tk.root_task(t, pool)
    if isinstance(root, dict):
        rows = ((root.get("need") or {}).get("origin") or [])
        for row in reversed(rows):
            if hit := take((row or {}).get("initiator")): return hit
        for row in rows:
            take((row or {}).get("initiator"))
    if hit := take(tk._requester_initiator(t)): return hit
    return first

def inherited_initiator(t, pool=None):
    """服务/成员合成轮往下带的发起人：能沿任务链认出来就继承；认不出来记 service。
    service 不按非主人真人报批（沿用改动前的成员派活规则），也不再被 requester 里的空编号或 member: 编号误认成真人。"""
    ini = tk.task_initiator(t, pool)
    if ini: return ini
    return tk.system_initiator("service", ref=tk.ref(t) if isinstance(t, dict) and t.get("id") else "")

def tree_nodes(root_id, pool=None):
    pool = tk.all_tasks() if pool is None else pool
    return sorted((x for x in pool if (x.get("tree") or {}).get("root") == root_id), key=lambda x: ((x.get("tree") or {}).get("depth") or 0, x.get("created") or 0, x.get("id") or 0))

def node_title(t):
    if t.get("title"): return t["title"]
    return tk.tr("tree.untitled", kind=tk.tr("tree.need.kind")) if tk.is_need_root(t) else tk.tr("tree.view.untitled_work")
