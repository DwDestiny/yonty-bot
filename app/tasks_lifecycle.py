"""任务创建 create、认领、停工/复工与状态流转辅助。

Input:  派活输入、任务记录和迁移数据
Output: 任务创建、停工复工、事件和迁移函数
Pos:    tasks.py 的任务生命周期部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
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

__all__ = ['is_chat_task', 'is_held', 'team_lead_task', 'lead_budget_reset', 'explicit_budget', 'TurnReceipt', 'pause_one_task', 'started',
    '_agent_choice', 'create', 'UnreadableTask', '_grant_material_texts', '_migrate_material_cls', '_legacy_adds', '_merge_legacy_adds',
    '_migrate_tree_locked', 'migrate_tree', 'migrate', '_append', '_read', '_load_cache_mutated', 'cut', 'event', 'accepted', 'set_hold', 'events',
    'ACCEPT_ROLE', 'ACCEPT_SCHEMA']


def is_chat_task(t):
    """这条任务记录是不是成员对话的一轮。对话轮不是交付任务：展示、停工和分支处理都只认这一个判断。"""
    return bool(isinstance(t, dict) and t.get("chat"))

def is_held(t):
    """任务级停工的唯一读口：只有具体任务项能停工，项目本身没有停工状态。"""
    return bool(isinstance(t, dict) and t.get("held"))

def team_lead_task(t):
    """这条任务是不是能带团队的负责人在做：项目主负责人，或名下有线的成员。全仓库判断负责人只有这里，成员级口径用 members.can_lead。"""
    if not isinstance(t, dict) or not t.get("member"): return False
    m = tk.members.get(tk._me(), t["member"])
    return tk.members.can_lead(tk._me(), m)

def lead_budget_reset(t):
    """负责人任务不挂单任务检查点：升级前或换负责人前留下的 budget/checkpoint 一律清掉。不是负责人不改。"""
    return {"budget": None, "budget_why": None, "budget_manual": None, "checkpoint": False} if tk.team_lead_task(t) else {}

def explicit_budget(t):
    """这条任务的检查点是不是人明确写下的：派活写了 --budget（记录以“主控估”开头），或主人、主控、有权上级写过“预算加到 X”（调整时记 budget_manual）。"""
    return bool(isinstance(t, dict) and t.get("budget") and (t.get("budget_manual") or (t.get("budget_why") or "").startswith("主控估")))

class TurnReceipt:
    """一轮办事的结果对象：成没成、给人看的话、机器原因码分开带。
    不是 str 子类：字符串拼接、strip、JSON 序列化不会把类型和字段抹掉；要拼回执必须显式取 text 或 str()。"""
    fatal = False
    internal = False

    def __init__(self, text, reason="", ok=False):
        self.text = str(text)
        self.reason = str(reason or "")
        self.ok = bool(ok)

    def __str__(self):
        return self.text

    def __repr__(self):
        return f"{type(self).__name__}(ok={self.ok!r}, reason={self.reason!r}, text={self.text[:80]!r})"

def pause_one_task(t, on):
    """任务级停工/复工的唯一写口：返回 (状态码, 最新任务快照)。所有写前守卫先看最新快照；
    停：schedule、need_root、already_held、ended、cloud_running，然后 running 先转 waiting 再 stop，其余只置 held；
    复工：非 held 严格空操作；清 held 后按 held_from 和当前状态恢复（对话与交付 alike）。"""
    if not isinstance(t, dict) or not t.get("id"): return ("ended", t if isinstance(t, dict) else {})
    tid = t["id"]
    for attempt in range(2):
        t = tk.load(tid) or t
        if on:
            if t.get("schedule"): return ("schedule", t)
            if tk.is_need_root(t): return ("need_root", t)
            st = t.get("status")
            if st not in ("pending", "approved", "running", "waiting"):
                if t.get("held") or t.get("held_from") is not None:
                    tk.update(tid, held=False, held_from=None)
                    t = tk.load(tid) or t
                return ("ended", t)
            if tk.is_held(t): return ("already_held", t)
            if st == "running" and t.get("exec") == "cloud": return ("cloud_running", t)
            try:
                if st == "running":
                    tk.update(tid, status="waiting", held=True, held_from="running", _from="running")
                    tk.stop(tk.load(tid) or t)
                    return ("paused", tk.load(tid) or t)
                tk.update(tid, held=True, held_from=st, _from=st)
                return ("paused", tk.load(tid) or t)
            except tk.InvalidTransition as ex:
                if attempt > 0: raise
                tk.decide("pause_one_task_retry", task=tk.ref(t), action="stop", err=str(ex))
        else:
            if t.get("status") not in ("pending", "approved", "running", "waiting"):
                if t.get("held") or t.get("held_from") is not None: tk.update(tid, held=False, held_from=None)
                return ("ended", tk.load(tid) or t)
            if not tk.is_held(t): return ("not_held", t)
            orig_from, st = t.get("held_from"), t.get("status")
            try:
                tk.update(tid, held=False, held_from=None, waiting_since=time.time(), nudged=0, _from=st)
            except tk.InvalidTransition as ex:
                if attempt > 0: raise
                tk.decide("pause_one_task_retry", task=tk.ref(t), action="resume", err=str(ex))
            else:
                cur = tk.load(tid) or dict(t, held=False, held_from=None)
                if cur.get("status") == "waiting" and orig_from in ("running", None):
                    if not tk.is_chat_task(cur):
                        tk.inbox_add(tid, "服务", True, T('复工了，接着干，先看工作树里做到哪。'), upper=True, cls=tk.RECOVERY_CLS)
                    try:
                        tk.update(tid, status="approved", _from="waiting")
                    except tk.InvalidTransition:
                        cur2 = tk.load(tid) or cur
                        if cur2.get("status") == "waiting": tk.update(tid, status="approved", _from="waiting")
                    return ("resumed", tk.load(tid) or cur)
                return ("resumed", cur)
    return ("ended", t)

def started(t):
    """开过工没有：跑过一轮、有会话、有基线，或者已经不是排队。"""
    return bool(t.get("session_started")) or (t.get("turn") or 0) > 0 or bool(t.get("base")) or t.get("status") != "approved"

def _agent_choice(fields):
    """这个任务用哪家智能体、哪个模型和思考档（就地改 fields）：建任务（create）和没开工就换了人的任务开工前重算（member_caught_up）共用。
    成员绑定了哪家就用哪家；调用方明写 agent_req="" 是说“成员档案那家只是偏好、这次不绑”（装不下，已换别家）。定不下来抛 ValueError。"""
    r = tk.roles().get(tk.role_of(fields.get("role")))
    if r:   # 角色模板给模型和思考档的缺省值；主控在 [派活] 里写了就以主控为准
        if not fields.get("model") and r["model"] in tk.MODELS: fields["model"] = r["model"]
        if not fields.get("effort") and r["effort"] in tk.EFFORTS: fields["effort"] = r["effort"]
    if fields.get("member") and "agent_req" not in fields:
        mm0 = tk.members.get(tk._me(), fields["member"]) or {}
        mreq0 = tk.members.bound_agent_req(tk._me(), mm0)   # 成员绑定解析不出来就停下：不能把按它那一家批的权限悄悄换成不点名
        if mreq0: fields["agent_req"] = mreq0
    req = str(fields.get("agent_req") or "").strip()
    if req:
        req, err = tk.agents.explicit_agent_error(tk._me(), req, fields.get("repo") or fields.get("project"), model=fields.get("model") or "")
        if err: raise ValueError(err)
        fields["agent_req"] = req
        if req != "claude":
            if fields.get("agent") not in ("", req): raise ValueError(tk.tr("tasks.agent_field_mismatch", req=req, agent=fields.get("agent")))
            if not fields.get("agent"):
                info = tk.agents.profile(tk._me(), req, probe=False)
                rm = tk.agents.resolve_launch_model(tk._me(), req, fields.get("model") or info.get("model") or "", fields.get("effort") or info.get("effort") or "", bool(fields.get("agent_model_owner")))
                if not rm.get("ok"): raise ValueError(rm.get("why") or tk.tr("tasks.agent_model_bad"))
                fields.update(agent=req, agent_first=req, model=rm["model"], effort=rm["effort"], auto_model=False,
                              agent_back={"model": fields.get("model", ""), "effort": fields.get("effort", "")}, tried_agents=[req])
    elif not fields.get("agent"):
        try: fields.update(tk.agents.default_task_choice(tk._me(), fields, {"model": fields.get("model", ""), "effort": fields.get("effort", "")}).get("fields") or {})
        except Exception as e: tk.decide(tk.tr("tasks.default_resolve_error"), why=type(e).__name__)
    if fields.get("agent") and not fields.get("tried_agents"):
        fields["tried_agents"] = [fields["agent"]]

def create(**fields):
    with tk._no_round():   # 建任务按盘上现在的任务定编号、认“同一件事”：这一轮的快照里没有别的进程刚建的任务，建任务不用它
        if fields.get("origin"): fields["origin"] = dict(tk.origin_place(fields.get("origin")))   # 建任务的总入口：写了来源的落盘前一律补齐（补，不抛），存进去的都是齐的；空来源是没有去处，读的时候 origin_place 照样按主人私聊补
        tk._agent_choice(fields)
        if tk.team_lead_task(fields):
            fields.pop("budget", None); fields.pop("budget_why", None); fields.pop("budget_manual", None)
        elif not fields.get("budget"):
            fields["budget"], fields["budget_why"] = float(tk.T["budget_default"]), tk.tr("budget.basis.default")
        if fields.get("repo") and fields.get("origin") and fields.get("requester"):
            fields["thing"], fields["thing_new"] = (fields["thing"], False) if fields.get("plan") or fields.get("member") else tk.resolve_thing(fields)
        if fields.get("member") and not fields.get("profile"):   # 5.0：成员档案在任务建立时渲染一次存下来：续跑、压缩、沙箱用同一份，中途改下级也不换系统提示
            try: fields["profile"] = tk.members.profile(tk._me(), fields["member"])
            except Exception as e: raise ValueError(tk.tr("task.profile_failed", name=fields["member"], err=type(e).__name__))   # 算不出档案就不建任务：存空档案的话开工时会现渲染，成员一改设定同一任务的开场提示就变了
        if no := tk.launch_refusal(fields): raise ValueError(no)   # 这份要建的任务，定下来的智能体装不下它开工要用的规则文件：不建任务（派活、触发器在进来之前已经问过；这里是别的入口的兜底）。放在档案渲染以后：算不出档案先按那个拒
        if no := tk.scope_owner_gone(fields): raise ValueError(no)   # 成员已退场、成员表读坏：不建它的任务，更不按成员档案发一份活的范围；成员表里没有记录的名字不拦
        os.makedirs(tk.STORE, exist_ok=True)
        with tk._Lock(os.path.join(tk.STORE, ".lock")):   # 内部 id 和项目内编号在同一把锁里定下并写盘，并发派活不会撞号
            n = 1 + max([int(d) for d in os.listdir(tk.STORE) if d.isdigit()] or [0])
            os.makedirs(tk.tdir(n))
            existing = tk.all_tasks()
            proj = tk.project_of(fields.get("repo") or "", tk.members.project_pool(tk._me(), existing))   # 成员和主负责人登记过的短名也算占用（同名目录的仓库分得开）
            num = tk.next_num(proj, existing)
            fields["id"] = n
            owner_texts = [x.get("text") or "" for r in existing if tk.is_need_root(r) for x in ((r.get("need") or {}).get("origin") or []) if x.get("text")]
            # 活跃对话轮里派子任务：父节点是普通对话任务而非需求根，把父对话轮收件箱/首条主人原话也纳入照抄原话检测
            _parent_id = None
            if isinstance(fields.get("tree"), dict): _parent_id = fields["tree"].get("parent")
            if _parent_id is None: _parent_id = fields.get("parent")
            if isinstance(_parent_id, int) and not isinstance(_parent_id, bool): pass
            elif isinstance(_parent_id, str) and _parent_id.isdigit(): _parent_id = int(_parent_id)
            else: _parent_id = None
            if _parent_id is not None:
                _parent_task = next((r for r in existing if isinstance(r, dict) and r.get("id") == _parent_id), None)
                if _parent_task is not None and not tk.is_need_root(_parent_task):
                    for _item in (tk.inbox_items(_parent_id) or []):
                        if _item.get("text"): owner_texts.append(_item.get("text"))
                    for _x in ((_parent_task.get("need") or {}).get("origin") or []):
                        if _x.get("text"): owner_texts.append(_x.get("text"))
            if fields.get("redo_of"): owner_texts = []   # 重做、换人的标题是从被顶替的节点逐字抄来的，不再当新标题查“照抄原话”
            if fields.get("owner_text"): owner_texts.insert(0, fields["owner_text"])
            bad = tk.check_title(fields.get("title"), owner_texts[0] if owner_texts else "")
            for words in owner_texts[1:]:
                if bad: break
                bad = tk.check_title(fields.get("title"), words)
            if fields.get("untitled"):
                if "title" not in fields: fields["title"] = ""
                elif fields.get("title") and bad: raise ValueError(tk.title_error(bad))
            elif bad == "tree.title.empty" or bad in ("tree.title.oneline", "tree.title.copy") or (bad and fields.get("strict_title")):
                raise ValueError(tk.title_error(bad))
            fields.setdefault("title_source", "legacy" if fields.get("legacy") else ("plan" if fields.get("plan") else "schedule" if fields.get("schedule") else "review" if fields.get("role") == tk.REVIEW else "command"))
            if fields["title_source"] not in tk.TITLE_SOURCES: raise ValueError("title_source")
            tree = tk.normalize_tree_fields(fields, existing)
            if not tree["root"]: tree["root"] = n
            fields["tree"] = tree
            if tree["parent"] is None and fields.get("kind") == tk.NEED_KIND:
                fields.setdefault("need", tk.empty_need(True))
            fields.pop("owner_text", None); fields.pop("strict_title", None)
            fields.update(project=proj, num=num, created=time.time(), posted=0, turn=0)
            if fields.get("kind") != tk.NEED_KIND:   # 需求根只存需求：不开会话、不建分支和工作树（MR1 句 17）
                fields.update(session_id=str(uuid.uuid4()), branch=f"bot/{proj}-{num}-{tk.tz.strftime('%m%d', tk.CFG)}", worktree=os.path.join(tk.TASK_ROOT, str(n)))
                if tk.is_chat_task(fields) and fields.get("member") and fields.get("repo"):
                    m = tk.members.get(tk._me(), fields["member"])
                    if isinstance(m, dict) and m.get("status") == "active" and not m.get("temp"):
                        bucket = tk.chat_bucket_of(fields)
                        if bucket: fields["worktree"] = tk.persistent_chat_worktree_path(fields["repo"], m["name"], bucket)
            if fields.get("member") and not fields.get("scope"):   # 带权限的成员：哪个入口进来都按成员的范围文件跑（4.0）
                mm = tk.members; m = mm.get(tk._me(), fields["member"])
                if mm.scoped(m): fields.update(scope=mm.scope_file(tk._me(), m), scope_kind="member")
                elif isinstance(m, dict): fields.update(scope=mm.scope_file(tk._me(), m), scope_kind="member", scope_profile="default")   # 默认成员也有 TaskScope：默认范围（P1b MR3）
            if fields.get("scope") and not fields.get("scope_kind"):
                fields["scope_kind"] = "task"   # 显式给任务的一份就是被批/强制的任务范围；成员底稿由上面的自动分支或 members.fire 明写 member
            if fields.get("scope") and fields.get("scope_kind") not in ("member", "task"):
                raise ValueError("task scope_kind must be member or task")
            if fields.get("scope") and fields.get("scope_kind") == "task" and "scope_member" not in fields:
                fields["scope_member"] = (fields.get("member") or "") if fields.get("member") and not fields.get("schedule") else ""
            tk._freeze_scope(n, fields)
            return tk.update(n, **fields)

class UnreadableTask(RuntimeError):
    """一份任务记录在、读不出来（all_tasks(strict=True) 抛）。查“哪些目录被没结束的任务钉住”的时候它不是“没有这个任务”：那个任务可能正钉着一版，只是查不到。"""

def _grant_material_texts(tid):
    """这条任务已批读权限的材料原文（授权记录逐字对得上才算）。迁移只按这份记录补 cls，不猜。"""
    gr = tk._mod("grants")
    rows = []
    for x in gr._load(tk._me()):
        if x.get("status") not in ("approved", "given") or str((x.get("to") or {}).get("task") or "") != str(tid): continue
        p = os.path.join(gr._dir(tk._me()), x["id"] + ".txt")
        if os.path.isfile(p): rows.append(tk.fsio.read(p))
    return rows

def _migrate_material_cls(tid):
    """迁移时给授权材料补 cls=材料。只有和批准记录存下的正文逐字相同的收件箱条目才补，别的条目不补。"""
    p = os.path.join(tk.tdir(tid), "inbox.jsonl")
    if not os.path.isfile(p): return 0
    lines = tk.fsio.read(p).decode("utf-8", errors="replace").splitlines()
    rows, changed = [], 0
    materials = []
    for raw in tk._grant_material_texts(tid): materials.append(raw.decode("utf-8", errors="replace"))
    for line in lines:
        try: x = json.loads(line)
        except ValueError: x = line
        if isinstance(x, dict) and not x.get("cls") and x.get("kind") == tk.INSTRUCTION_KIND and x.get("text") in materials:
            x["cls"] = tk.MATERIAL_CLS; changed += 1
        rows.append(json.dumps(x, ensure_ascii=False) if isinstance(x, dict) else line)
    if changed: tk.fsio.write(p, "\n".join(rows) + "\n")
    return changed

def _legacy_adds(tid):
    """升级前收件箱里主人发的指令，按原顺序补进这个节点的 adds。编号不变；已写成根原件 oN 的不重抄。"""
    rows = []
    for i, x in enumerate(tk._read(tid, "inbox.jsonl"), 1):
        if x.get("kind") != tk.INSTRUCTION_KIND or not x.get("owner"): continue
        if re.fullmatch(r"[^\s#]+#\d+ o\d+", str(x.get("src") or "")): continue
        y = dict(x); y.setdefault("n", i); y["cls"] = x.get("cls", "")
        rows.append(y)
    return rows

def _merge_legacy_adds(cur, rows):
    """把迁移认出来的追加补进现有 adds：按 n 和 idem 查过没有，幂等。"""
    out = list(cur or [])
    for x in rows:
        if any(y.get("n") == x.get("n") for y in out): continue
        if x.get("idem") and any(y.get("idem") == x.get("idem") for y in out): continue
        out.append(x)
    return out

def _migrate_tree_locked():
    """给升级前的任务逐字段补 tree/adds/need。dispatched_by.task 是父边；其余任务自根。迁移过的也继续补缺字段和后来写进收件箱的主人指令，幂等。"""
    ts = tk.all_tasks()
    byid = {x["id"]: x for x in ts}
    cache, changed = {}, 0

    def shape(t, seen=()):
        tid = t["id"]
        if tid in cache: return cache[tid]
        if tid in seen: return (tid, 0, None)
        parent = (t.get("dispatched_by") or {}).get("task")
        parent = int(parent) if parent and (isinstance(parent, int) or str(parent).isdigit()) else None
        if parent in byid and parent != tid:
            root, depth, _ = shape(byid[parent], seen + (tid,))
            tree = {"root": root, "parent": parent, "depth": depth + 1}
        else:
            tree = {"root": tid, "parent": None, "depth": 0}
        cache[tid] = (tree["root"], tree["depth"], tree)
        return cache[tid]

    for old in ts:
        cur = tk.load(old["id"]) or old
        have = cur.get("tree") if isinstance(cur.get("tree"), dict) else None
        legacy = bool(cur.get("tree_legacy")) or not (have and have.get("root"))
        if not legacy: continue   # MR1 后新建的节点结构完整，也不当升级前任务补
        _, _, calc = shape(cur)
        kv = {}
        if not have or not have.get("root"):
            tree = calc
            kv.update(tree=tree, tree_legacy=True)
        else:
            tree = dict(have)
            if "parent" not in tree: tree["parent"] = calc.get("parent")
            if tree.get("depth") is None: tree["depth"] = calc.get("depth") or 0
            if tree != have: kv["tree"] = tree
        if tree.get("parent") is None and not isinstance(cur.get("need"), dict): kv["need"] = tk.empty_need(True)
        adds = tk._merge_legacy_adds(cur.get("adds") if isinstance(cur.get("adds"), list) else None, tk._legacy_adds(cur["id"]))
        if cur.get("adds") != adds: kv["adds"] = adds
        material = tk._migrate_material_cls(cur["id"])
        if kv: tk.update(cur["id"], _force=True, _touch=False, **kv)
        if kv or material: changed += 1
    return changed

def migrate_tree():
    """只跑任务树迁移（bridge 启动时由 migrate 一并跑；测试和排障也可单独跑）。返回补了几份。"""
    if not os.path.isdir(tk.STORE): return 0
    with tk._Lock(os.path.join(tk.STORE, ".lock")):
        return tk._migrate_tree_locked()

def migrate():
    """升级到按项目编号：给还没有项目内编号的旧任务按各项目的创建顺序编号，旧全局号记在 legacy（过渡期 #N 还认）。
    分支、工作树、事件都不动。幂等：编过号的跳过。bridge 启动时调；返回这次编了几个。"""
    if not os.path.isdir(tk.STORE): return 0
    with tk._Lock(os.path.join(tk.STORE, ".lock")):
        tasks_ = tk.all_tasks()
        todo = sorted((t for t in tasks_ if not t.get("num")), key=lambda t: (t.get("created") or 0, t["id"]))
        done = [t for t in tasks_ if t.get("num")]
        for t in todo:
            proj = tk.project_of(t.get("repo") or "", done)
            kv = dict(project=proj, num=tk.next_num(proj, done), legacy=t["id"])
            tk.update(t["id"], _force=True, _touch=False, **kv)
            done.append(dict(t, **kv))
        for t in tasks_:
            if t.get("scope") and not t.get("scope_kind"): tk.freeze_legacy_scope(t)   # 升级时先把旧范围定格，不等到批准后第一次调用
        tk._migrate_tree_locked()
        return len(todo)

def _append(tid, name, obj):
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        tk.fsio.append(os.path.join(tk.tdir(tid), name), json.dumps(obj, ensure_ascii=False) + "\n")

def _load_cache_mutated(p):
    with open(os.environ.get("FCB_LOAD_CHECK_LOG") or os.devnull, "a") as f: f.write(p + "\n" + "".join(__import__("traceback").format_stack(limit=6)) + "\n")
    raise AssertionError(T('{0} 的缓存被调用方原地改了', p))

def _read(tid, name):
    """读 events.jsonl 这类一行一条的文件。跟 load 一样按文件状态缓存（#119：巡检每 5 秒把每个任务的回报读一遍），每条给浅拷贝。"""
    p = os.path.join(tk.tdir(tid), name)
    try: st = os.stat(p)
    except FileNotFoundError: tk._LOADED.pop(p, None); return []
    key, hit = (st.st_ino, st.st_mtime_ns, st.st_size), tk._LOADED.get(p)
    if hit and hit[0] == key:
        if tk._LOAD_CHECK and json.dumps(hit[1], sort_keys=True) != hit[2]: tk._load_cache_mutated(p)
        return [dict(x) if isinstance(x, dict) else x for x in hit[1]]
    try:
        with open(p) as f: rows = [json.loads(l) for l in f if l.strip()]
    except FileNotFoundError: return []
    if tk._LOAD_CHECK or time.time() - st.st_mtime > 2: tk._LOADED[p] = (key, rows, json.dumps(rows, sort_keys=True) if tk._LOAD_CHECK else None)
    else: tk._LOADED.pop(p, None)
    return [dict(x) if isinstance(x, dict) else x for x in rows]

def cut(s, n, tail=False):
    """太长就截，截了在文字里写明（tail：留后面那段）。"""
    if len(s) <= n: return s
    return T('（前面截掉 {0} 字）……', len(s) - n) + s[-n:] if tail else s[:n] + T('……（后面截掉 {0} 字）', len(s) - n)

def event(tid, kind, text="", **kv):
    """kind: start / progress / question / done / failed / lost，加上要上级处理的 overdue / overdue2（超时，等处置）、blocked（等的任务没成）、nudge（催一下）。
    bridge 按顺序发回原聊天或交给上级。quiet=True 的只记下来（上级自己改判的，不再回报一遍）。"""
    if tk.stale(tid): return   # 旧轮迟到的回报不发（#80）
    tk._append(tid, "events.jsonl", dict({"kind": kind, "text": text, "ts": time.time()}, **kv))

def accepted(t):
    """做完，而且上级收过：所有回报都处理完了，没叫它接着干，也没改判。依赖放行只认这个，不认任务自己说的完成。"""
    return bool(t) and t["status"] == "done" and time.time() - (t.get("finished") or 0) > 5 and (t.get("posted") or 0) >= len(tk.events(t["id"]))   # 先写状态后写回报，隔 5 秒再认

def set_hold(tid, why, who, on=()):
    """挂起：有意不回、不开工，等 why。on 是要等的任务号，都有结果了 bridge 叫醒上级。续挂不重新计时。"""
    old = (tk.load(tid) or {}).get("hold") or {}
    return tk.update(tid, _touch=False, hold={"why": why[:300], "who": who, "on": list(on), "ts": old.get("ts") or time.time(), "at": time.time(), "told": old.get("told") or 0})

def events(tid, start=0): return tk._read(tid, "events.jsonl")[start:]

# ---------- 独立验收：负责人开工前，先由验收角色按任务书写测试；负责人不许改，验证闸门会查 ----------
ACCEPT_ROLE = "验收"

ACCEPT_SCHEMA = json.dumps({"type": "object", "properties": {"summary": {"type": "string", "description": T('写给负责人：测了哪些、对接口做了哪些假设')},
                                                         "command": {"type": "string", "description": T('跑这些新测试的命令（在工作树里跑）')}},
                           "required": ["summary"]}, ensure_ascii=False)   # 验收会话的结果按结构交（3.27），验收命令不从文字里认
