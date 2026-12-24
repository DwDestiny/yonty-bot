"""成员调度辅助、收件箱桥接与交接辅助。

Input:  成员范围、任务记录和收件箱指令
Output: 成员范围冻结、收件箱桥接和交接辅助函数
Pos:    tasks.py 的成员操作部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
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

__all__ = ['member_perm_scope', 'default_scope', 'scope_owner_gone', 'ensure_task_scope', 'refreeze_scope', '_freeze_scope', 'freeze_legacy_scope',
    '_same_project', '_member_fields', 'SWAP_FILE', 'AGENT_FIELDS', '_mark_swap', 'task_own_scope', '_read_scope', '_scope_meet', '_swap_scope',
    '_narrowed_scope', 'materialize_pending_member', 'member_caught_up', 'reassign_node', 'BUDGET_RE', 'inbox_add', 'counts', 'SteerWhy',
    '_steer_why', 'steer_block', '_inbox_state', 'inbox_items', 'inbox_seen', 'inbox_unfetched', 'inbox_mark', 'inbox_fetch', 'inbox_take',
    'inbox_unread_note', '_patch_add', 'inbox_rescue', 'PROXY_MARK', 'ACK_RE', 'NOTE_MAX', 'thing_note', 'ROLES_DIR', 'TEAM', 'MAIN_THING',
    'LEGACY_MAIN_THING_EN', 'canon_thing', 'thing_label', 'RECORD_HEAD_ALT', 'RECORD_NOTICE_ALT', 'canon_record_field', 'NO_VERIFY', 'is_none_word',
    'UNLOCK_ACCEPT_ZH', 'CRAFT_QUALITY_ZH', 'TASKS_CMD', 'HB_VERDICT', 'HB_HEAD', 'OLD_TASK']


def member_perm_scope(t):
    """这个任务带的范围是不是权限范围（成员已批的，或任务自己被批/强制的）。P1b MR5 起它不再是换智能体的理由：权限跟成员走，交接时按成员重新冻结同一份范围。
    只为搭沙箱写的空范围（BOX_SCOPE）不算。判法和 members.effective_scope 同一个口径：只认任务记录上服务写下的标记
    （#160 起成员的范围快照也放在任务目录里，按文件名、路径分不出来）。box_scope 记着“只为搭沙箱”；有范围、没有这个标记的都按权限范围算。
    默认成员的默认范围（P1b MR3，任务记录带 scope_profile:"default"）不算：它没有成员级读边界，能力面也不因成员身份收窄，跟没有范围时一样许换。"""
    return bool(t.get("scope") and (t.get("member") or t.get("scope_member"))) and not t.get("box_scope") and t.get("scope_profile") != "default"

def default_scope(t):
    """这个任务带的是不是默认范围（P1b MR3）。只认任务记录上服务写下的 scope_profile:"default"，跟 scope_kind、box_scope 同一个口径：
    服务冻结范围时当场写明，不信文件名和路径。默认成员的默认范围没有成员级读边界，能力面也不因成员身份收窄——
    沙箱开不开、工作树是不是独立 clone、收尾拉不拉分支、上不上云，带着它的都跟没有范围时一样。"""
    return bool(t.get("scope")) and t.get("scope_profile") == "default" and not t.get("schedule")

def scope_owner_gone(t):
    """这个成员任务现在还能不能有 TaskScope（P1b MR3）：能，返回空串；不能，返回说给主人的原因。
    成员在不在岗、档案读不读得出来只问 members.scope_owner_gone（成员表的路径、读法、记录的形状都只在它那里看）：只有成员明确已退场、
    成员表文件在但读坏了才失败关闭；成员表里没有记录的名字、成员表文件根本不在都不算，返回空串，照原来的行为走。
    补范围（ensure_task_scope）、建任务（create）、开工（tasks_run._run）都先问它：退场的成员记录还在，按键取得到，不问就会按它重新发一份有效范围，
    退场时作废的范围等于白作废（权限复活）。定时任务的范围不属于成员，不问。"""
    if not isinstance(t, dict) or not t.get("member") or t.get("schedule"): return ""
    return tk.members.scope_owner_gone(tk._me(), t["member"])

def ensure_task_scope(t):
    """成员任务永远有 TaskScope（P1b MR3）：升级前派的（没有范围）、交接后范围被清掉的、升级前开工时只写了沙箱范围的（记录带 box_scope），
    开工时按成员现在写没写权限字段补冻结一份；其余原样返回。成员已退场、成员表读坏的失败关闭（scope_owner_gone）：不补，原样返回，
    开工由 tasks_run._run 按原因交回——不补的话它接着按沙箱范围跑，退场的成员照样能读能写。
    成员表里没有记录的名字照原行为走：不拒绝，取不到档案就不补。"""
    if not t.get("member") or t.get("schedule") or (t.get("scope") and not t.get("box_scope")): return t
    if tk.scope_owner_gone(t): return t
    m = tk.members.get(tk._me(), t["member"])
    if not isinstance(m, dict): return t
    kv = {"scope": tk.members.scope_file(tk._me(), m), "scope_kind": "member", "box_scope": False}
    if not tk.members.scoped(m): kv["scope_profile"] = "default"
    tk._freeze_scope(t["id"], kv, agent=t.get("agent"))
    return tk.update(t["id"], **kv)

def refreeze_scope(t, new_agent="", tag="ho"):
    """换智能体时按成员重新冻结 TaskScope（P1b MR5，在任务锁里调）：返回 (新文件路径, "", 新冻结号)；不用冻结返回 ("", "", "")，冻结不了返回 ("", 原因, "")。
    fixed 的（profile、词表、caps、read、mcp）照交接前已冻结的那份逐项抄过来，不借交接扩大或重评；live 的动作/设备按成员当前有效范围重算
    （members.effective_scope：成员已退场、档案读坏、形状不对都在那里失败关闭）。冻结号每次重新生成，写进新文件（v2 文件）和任务记录的 scope_freeze；
    harness 记下换过去的那家（非 Claude 才记，钩子在箱里按它查原生工具映射表）。新文件另起名字，不覆盖、不复用旧路径。
    没有范围、或者只为搭沙箱的范围（box_scope，开工时现搭）不用冻结。写不出文件、旧范围读不出或形状不对、成员不在岗：冻结失败，调用方不许无范围开工。"""
    if not isinstance(t, dict) or not t.get("scope") or t.get("box_scope"): return "", "", ""
    try:
        if t.get("member") and not t.get("schedule"):
            gone = tk.scope_owner_gone(t)
            if gone: return "", gone, ""
        old = t["scope"]
        sc = tk.members._read_scope(tk._me(), old)
        live = tk.members.effective_scope(tk._me(), dict(t))
    except ValueError as e: return "", str(e), ""
    new, fid = dict(sc), uuid.uuid4().hex
    harness = str(new_agent or "").strip().lower()
    if harness and harness != "claude": new["harness"] = harness
    else: new.pop("harness", None)
    if live.get("scope_kind") == "task" or "actions" in sc or "devices" in sc:
        new.update(actions=list(live.get("actions") or []), devices=list(live.get("devices") or []))
    if any(k in sc for k in tk.members.SCOPE_V2_KEYS): new["freeze_id"] = fid   # 升级前冻结的旧文件不补 v2 头：照旧形状抄一份，冻结号只记在任务记录上
    dst = os.path.join(tk.tdir(t["id"]), "scope-" + re.sub(r"[^\w-]", "_", str(tag)) + "-" + fid[:12] + ".json")
    try:
        if os.path.realpath(dst) == os.path.realpath(old): return "", "scope file path is reused", ""
        tk.fsio.write_json(dst, new, 1)
        check = tk.members._read_scope(tk._me(), dst)   # 写完读回来核形状：写坏了就不拿它开工
    except (OSError, ValueError, TypeError) as e: return "", f"{type(e).__name__}: {e}", ""
    if check.get("harness") != new.get("harness"): return "", "scope file harness was not kept", ""
    return dst, "", fid

def _freeze_scope(n, fields, agent=""):
    """任务启动时固定的范围复制进本任务目录：成员底稿或定时范围后来重写，正在跑的这一轮也不变。
    非 Claude 任务在冻结副本里记下 harness：钩子在沙箱里读不到任务记录，也要知道该按哪家的原生工具映射表判。"""
    src = fields.get("scope")
    if not src: return
    try:
        with open(src, encoding="utf-8") as f: txt = f.read()
    except (OSError, UnicodeDecodeError): return
    harness = str(agent or fields.get("agent") or "").strip().lower()
    if harness and harness != "claude":
        sc = json.loads(txt)   # 范围文件按契约就是 JSON；坏了让它在这里抛出，不拿坏范围开工
        if isinstance(sc, dict) and sc.get("harness") != harness:
            sc["harness"] = harness
            txt = json.dumps(sc, ensure_ascii=False)
    base = os.path.basename(src)
    if not base: return
    dst = os.path.join(tk.tdir(n), base)
    if os.path.realpath(dst) == os.path.realpath(src): return
    tk.fsio.write(dst, txt)
    fields["scope"] = dst

def freeze_legacy_scope(t):
    """升级前建的任务没有 scope_kind：按最窄的解释补成任务自带范围，并把当时那份范围复制进本任务目录。
    返回补好的任务，任务记上 scope_legacy；已带 scope_kind 的原样返回。冻结不了返回 None（调用方按拒绝处理）。
    冻结文件只由这里独占新建（fsio.create）：任务目录里已经有一份 scope-legacy.json 时不信任它，内容和源一字不差才复用，对不上就拒绝；
    源范围不跟软链接读，是软链接、不是普通文件也拒绝。这两种不可信的情形记进决策日志。
    源范围就是 BOX_SCOPE（升级前开工时只为搭沙箱写的空范围）的不冻结：照现在开工的写法标记 box_scope，动作和设备都照 origin/main 判。"""
    if not t or not t.get("scope") or t.get("scope_kind"): return t
    tid = t.get("id")
    if not isinstance(tid, int): return None
    lock = os.path.join(tk.tdir(tid), ".scope-freeze.lock")
    try:
        with tk._Lock(lock):
            cur = tk.load(tid) or dict(t)
            if cur.get("scope_kind"): return cur
            src, dst = cur.get("scope") or "", os.path.join(tk.tdir(tid), "scope-legacy.json")
            try: raw = tk.fsio.read(src)
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.EINVAL): tk._legacy_freeze_refused(cur, "source")
                return None
            try: txt = raw.decode("utf-8")
            except UnicodeDecodeError: return None
            try: sc = json.loads(txt)
            except ValueError: sc = {}
            if tk.is_box_spec(sc):
                kv = {"scope_kind": "task", "box_scope": True}
            else:
                try: tk.fsio.create(dst, raw)
                except FileExistsError:
                    try: same = tk.fsio.read(dst) == raw and os.lstat(dst).st_nlink == 1
                    except OSError: same = False
                    if not same: tk._legacy_freeze_refused(cur, "mismatch"); return None
                kv = {"scope": dst, "scope_kind": "task", "scope_legacy": True}
            if "scope_member" not in cur:
                owner = (sc.get("scope_member") or sc.get("member") or "") if isinstance(sc, dict) else ""
                if not owner and cur.get("member") and not cur.get("schedule"): owner = cur.get("member") or ""
                kv["scope_member"] = owner
            return tk.update(tid, _force=True, _touch=False, **kv)
    except (OSError, ValueError): return None

def _same_project(m, t):
    """成员 m 是不是这件任务所在项目的人：按现在的归属容器比；任务记录里的旧短名不直接当归属。"""
    mc = tk.members.container_of_repo(tk._me(), m.get("repo") or "") or tk.members.container_of_name(tk._me(), m.get("project") or "")
    tc = tk.members.container_of_task(tk._me(), t)
    return bool(mc and tc and mc == tc)

def _member_fields(key):
    """换成这个成员以后任务上跟着变的字段：档案和权限范围，照 create 的算法。"""
    mm = tk.members; m = mm.get(tk._me(), key) or {}
    kv = {"member": m["name"], "profile": mm.profile(tk._me(), key)}
    if mm.scoped(m): kv.update(scope=mm.scope_file(tk._me(), m), scope_kind="member")
    elif isinstance(m, dict): kv.update(scope=mm.scope_file(tk._me(), m), scope_kind="member", scope_profile="default")
    return kv

SWAP_FILE = "member-swap.json"

AGENT_FIELDS = ("agent_req", "agent", "agent_first", "agent_back", "tried_agents", "auto_model", "model", "effort")   # 建任务时按成员算好的那几样里，跟智能体走的

def _mark_swap(t, m):
    """没开工的任务换了人：在任务目录里记一笔，第一次开工前 member_caught_up 看它把按成员算的那几样重算（记录上只改 member，约定 4.4 第 12 句）。
    m 是换到的成员的记录（存它的键）。先记这一笔再改 member：中间断了的话这一笔的 to 对不上现在的 member，等于没记。写不成就让换人这条命令报错，member 还没改。"""
    tk.fsio.write_json(os.path.join(tk.tdir(t["id"]), tk.SWAP_FILE), {"from": t.get("member") or "", "to": m["name"], "at": time.time()}, 1)

def task_own_scope(t):
    """这件任务带的是不是任务自带的范围：被批的、强制的、定时的（scope_kind=task）。只为搭沙箱写的空范围（box_scope）不算。"""
    return bool(t.get("scope_kind") == "task" and not t.get("box_scope"))

def _read_scope(p):
    """读一份范围文件成对象（换人时给权限范围取交用）。读不了、坏了、不是对象就按拒绝处理（members.scope.denied，调用方失败关闭）：
    读不出原来那份就没法取交，掉回按新成员算的那份等于放宽权限。"""
    sc, why = tk.members._scope_object(p)
    if why: tk.members._scope_refuse(tk._me(), why)
    return sc

def _scope_meet(old, new, agent=""):
    """换人以后两份权限范围取交，结果不比原来那份（old）宽，底子是新成员那份（new）：成员、仓库、投递目标、词表版本、冻结号都是新成员的。
    能力、读路径、MCP 按两边都有的留；工具名单是给旧读者看的对照，只留还对着留下来的能力的（没登记能力名的内部工具照留）。
    读边界：一边是默认范围（不带读边界）取另一边的，都带取交集。两边都是默认范围就是新成员那份。
    带能力名单的写成 scoped；别家 Agent 的照 scope_file 的写法带 enforce_read、记 harness。动作、设备不写死（成员底稿照旧现读成员当前已批的）。"""
    pc = tk.members._pc()
    out = dict(new)
    if not (old.get("profile") == "default" and new.get("profile") == "default"):
        caps_of = lambda sc: pc.expand_caps(sc["caps"], sc.get("caps_catalog")) if "caps" in sc else pc.translate_legacy_tools(sc.get("tools") or [])
        b = caps_of(new)
        keep = [c for c in caps_of(old) if c in b]
        bounded = lambda sc: sc.get("profile") != "default" or bool(sc.get("enforce_read"))
        read = list(old.get("read") or []) if not bounded(new) else list(new.get("read") or []) if not bounded(old) else [r for r in old.get("read") or [] if r in (new.get("read") or [])]
        tools = list(dict.fromkeys([x for x in (old.get("tools") or []) + (new.get("tools") or []) if not pc.legacy_tool_cap(x) or pc.legacy_tool_cap(x) in keep]))
        out.update(caps=keep, profile="scoped", read=read, tools=tools, mcp=[x for x in old.get("mcp") or [] if x in (new.get("mcp") or [])])
    h = str(agent or "").strip().lower()
    if h and h != "claude":
        out["harness"] = h
        if out.get("profile") != "default": out["enforce_read"] = True
    return out

def _swap_scope(t, kv, agent):
    """没开工的换人，开工前重算时任务带哪份权限范围（主幕僚裁定），就地改 kv 里的范围字段。
    任务自带的范围（scope_kind=task）不属于哪一个成员：原样保留，记录上的 scope、scope_kind、scope_profile 和冻结副本里的能力、读路径都不动，只把交集对的成员
    （scope_member）换成新成员——effective_scope 拿这份跟新成员当前已批的范围取交，只会更窄。按新成员算出来的范围字段从这里撤掉，冻结副本也就不会被它覆盖。
    范围来自旧成员的（scope_kind=member）才按新成员重算，并且跟原来那份冻结副本取交（_scope_meet），不比原来宽。
    原来没带范围、升级前没记 scope_kind 的、只为搭沙箱写的照 kv 给的（按新成员算）；旧副本读不出来就拒，不放宽。"""
    if not t.get("scope") or not (tk.task_own_scope(t) or t.get("scope_kind") == "member"): return
    old = tk._read_scope(t["scope"])
    if tk.task_own_scope(t):
        for k in ("scope", "scope_kind", "scope_profile"): kv.pop(k, None)
        kv["scope_member"] = kv.get("member") or t.get("member") or ""
        return
    out = tk._scope_meet(old, tk._read_scope(kv["scope"]), agent)
    p = os.path.join(tk.tdir(t["id"]), os.path.basename(kv["scope"]))
    tk.fsio.write(p, json.dumps(out, ensure_ascii=False))
    kv.update(scope=p, scope_kind="member", scope_profile="default" if out.get("profile") == "default" else "")

def _narrowed_scope(old_sc, new):
    """开了工的换人按重做建好新节点以后：新节点按新成员算出来的那份跟旧节点原来那份（old_sc，建新节点以前读出来的）取交。
    只有范围来自旧成员的才取交，没带 old_sc 就是不取；任务自带的 redo_node 已经原样带给新节点。就地改新节点目录里那份冻结副本和 scope_profile，返回改后的新节点。"""
    if not old_sc or not new or not new.get("scope"): return new
    out = tk._scope_meet(old_sc, tk._read_scope(new["scope"]), new.get("agent"))
    tk.fsio.write(new["scope"], json.dumps(out, ensure_ascii=False))
    return tk.update(new["id"], _touch=False, scope_profile="default" if out.get("profile") == "default" else "")

def materialize_pending_member(t):
    """把待批任务预约的临时成员补建出来并挂到任务上。返回 (任务, 能不能开工, 等/失败原因)。
    名额满时不算派丢：任务留在 approved，wait_why 记“等成员空位”，后台下一拍再试；成员已经建出来的重试认回同一个。"""
    if not isinstance(t, dict) or not t.get("pending_member") or t.get("member"): return t, True, ""
    cur = tk.load(t["id"]) or t
    if cur.get("member") or not cur.get("pending_member"): return cur, True, ""
    live = tk.ACTIVE + ("pending", "expired")   # expired 是等批超时挂起，主人还能补批；别的终态不再建人
    if cur.get("status") not in live: return cur, False, tk.tr("task.member_slot.closed")
    m, err = tk.members.materialize_temp(tk._me(), cur.get("pending_member") or {}, cur.get("title") or "")
    if err:
        if cur.get("wait_why") != "member_slot": cur = tk.update(cur["id"], _touch=False, wait_why="member_slot")
        return tk.load(cur["id"]) or cur, False, err
    cur = tk.load(t["id"]) or cur
    if cur.get("member"): return cur, True, ""
    if cur.get("status") not in live:   # 建人的当口任务被取消了：刚建的人没有活，当场退场
        tk.members.retire_unstarted_temp(tk._me(), dict(cur, member=m["name"]))
        return cur, False, tk.tr("task.member_slot.closed")
    tk._mark_swap(cur, m)   # 记录上只先换 member；档案、权限范围、智能体照换人的老规矩，第一次开工前 member_caught_up 重算
    cur = tk.update(cur["id"], _touch=False, member=m["name"], wait_why="")
    return cur, True, ""

def member_caught_up(t):
    """没开工就被换过人的任务，第一次开工前把建任务时按成员算的那几样按现在的成员重算：档案（profile）、权限范围、用哪家智能体。
    权限范围只重算来自旧成员的那份，并且跟原来取交；任务自带的原样保留（_swap_scope）。
    换人时记录上只改了 member（约定 4.4 第 12 句：别的字段不变），存着的还是旧成员的，不换的话新成员顶着旧身份开工。
    算完在记的那一笔上划掉，只算一次；新成员已经退场的不动（开工前 scope_owner_gone 照旧把它交回）。返回改后的任务。"""
    if t.get("session_started") or not t.get("member"): return t
    try: sw = json.loads(tk.fsio.read(os.path.join(tk.tdir(t["id"]), tk.SWAP_FILE)).decode("utf-8"))
    except (OSError, ValueError, AttributeError): return t
    if not isinstance(sw, dict) or sw.get("done") or sw.get("to") != t["member"]: return t
    m = tk.members.get(tk._me(), t["member"])
    if not isinstance(m, dict) or m.get("status") != "active": return t
    other = str(t.get("agent_req") or "").strip() not in ("", "claude")   # 旧成员绑的是别家：记录上的模型和思考档是那一家的，不带给新成员（按角色缺省重新定）
    pick = {k: copy.deepcopy(t[k]) for k in ("role", "repo", "project", "model", "effort") if not (other and k in ("model", "effort")) and t.get(k) not in (None, "")}
    pick["member"] = t["member"]
    tk._agent_choice(pick)   # pick 是副本：定不下来（新成员那家装不下这个模型）就在这里抛，这时记录和冻结副本都还没动
    kv = tk._member_fields(t["member"])
    kv.pop("member")
    for k in tk.AGENT_FIELDS:   # 选出来的结果里有的照写；旧成员带出来、新成员用不上的清成空值，记录的形状跟直接给新成员建的一样
        if k in pick: kv[k] = pick[k]
        elif k in t: kv[k] = [] if k == "tried_agents" else {} if k == "agent_back" else ""
    if "scope_profile" not in kv: kv["scope_profile"] = ""   # 换成了带权限范围的成员：原来记的“默认范围”要抹掉
    tk._swap_scope(t, kv, kv.get("agent"))   # 放在冻结以前：任务自带的那份冻结副本不能被按新成员算的覆盖
    tk._freeze_scope(t["id"], kv, agent=kv.get("agent"))
    tk.update(t["id"], _touch=False, **kv)
    tk.fsio.write_json(os.path.join(tk.tdir(t["id"]), tk.SWAP_FILE), dict(sw, done=time.time()), 1)   # 记录已经改好，这一笔划不掉的话下一次开工会按同一个成员再算一遍，结果一样
    return tk.load(t["id"])

def reassign_node(t, to, who="", stopped=False):
    """换人（MR2 2.13）。没开工（stopped=False）：记录上只改 member，别的字段不变（约定 4.4 第 12 句）；档案、范围、绑定的智能体是按旧成员存的，
    在任务目录记一笔换人，第一次开工前 member_caught_up 按新成员重算。开了工（调用方已经先把旧节点停下，stopped=True）：按重做建新节点给新的人。
    Y 不在岗、不是这个项目的：拒。返回 (任务, 错误)。"""
    key = tk.members.locate(tk._me(), str(to or ""))
    if not key: return None, tk.tr("tree.reassign.not_member", name=to)
    m = tk.members.get(tk._me(), key) or {}
    if m.get("status") != "active": return None, tk.tr("tree.reassign.not_member", name=tk.members.display(m) if m else to)
    if not tk._same_project(m, t): return None, tk.tr("tree.reassign.other_project", name=tk.members.display(m))
    if stopped: return tk.redo_node(t, tk.tr("tree.reassign.why"), who, to=key)
    if t.get("member") == key: return None, tk.tr("tree.reassign.same", ref=tk.ref(t), name=tk.members.display(m))
    tk._mark_swap(t, m)
    return tk.update(t["id"], member=m["name"]), ""

BUDGET_RE = re.compile(r"(?:预算\s*(?:加到|调到|改成|改为|提到|放到|到)|budget\s+(?:up\s+)?(?:to|increase\s+to|raise\s+to))\s*(\d+(?:\.\d+)?)", re.I)

def inbox_add(tid, who, owner, text, kind="指令", src=None, upper=False, idem=None, keep_budget=False, budget_out=None, budget_text=None, moves=0, cls="", notes=None, proxy=False, initiator=None):
    """收件箱加一条。kind：指令（主人、主控、上级成员发的）或留言（别的任务投来的、命令行投来的，当材料）。返回编号 n（iN）。
    upper：bridge 核过的上级（上级成员替派活人转的）。只有指令会动预算和验收：主人或 upper 写“预算加到 N”、“放开验收”才算；
    留言一律不动预算、不放开验收、不叫醒停在检查点的任务。权限只由调用方显式给，不按 who 的文字认。
    花费上限变化全在 adjust_budget_for_instruction；调用方要给人写回执时传 budget_out 收它返回的旧值和新值。
    notes：服务自己写的说明（附件在工作树的哪里、哪个没带、哪个没取到），记在这一条的 notes 上、读的时候写在原话下面：text 只存发话人的原话，不往里拼。"""
    t = tk.load(tid) or {}
    adj = tk.adjust_budget_for_instruction(tid, who, owner, budget_text if budget_text is not None else text, kind=kind, upper=upper, keep_budget=keep_budget)
    if adj and budget_out is not None: budget_out.append(adj)
    rec = getattr(text, "rec", None) or {}   # 命令交来的指令带结构化字段：控制尾行随语言翻，认放开只看字段和手写的全中文行（机器值不随语言变）
    if kind == "指令" and (tk.UNLOCK_ACCEPT_ZH in text or rec.get("unlock-accept")) and (owner or upper) and t.get("accept_files"):   # 验收测试确实写错了：主人或上级放开
        tk.update(tid, accept_unlocked=True)
    if kind == "指令" and t.get("hold"): tk.update(tid, _touch=False, hold=None)   # 上级或人发了指令：不再挂着
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        n = 1 + len(tk._read(tid, "inbox.jsonl"))
        row = {"n": n, "who": who, "owner": owner, "text": text, "ts": time.time(), "kind": kind,
               "src": (src or {}).get("ref", "")}
        ini = tk.clean_initiator(initiator)
        if ini: row["initiator"] = ini
        if isinstance((src or {}).get("about"), dict): row["about"] = dict(src["about"])
        if cls: row["cls"] = cls
        if proxy: row["proxy"] = True
        tk.fsio.append(os.path.join(tk.tdir(tid), "inbox.jsonl"),
                    json.dumps(dict(row, **({"idem": idem} if idem else {}), **({"upper": True} if upper else {}), **({"moves": moves} if moves else {}),
                                    **({"notes": list(notes)} if notes else {})), ensure_ascii=False) + "\n")
        row = dict(row, n=n, **({"idem": idem} if idem else {}))   # adds 里那一笔跟收件箱这条同一个 n、同一个 idem
    if kind == tk.INSTRUCTION_KIND and cls not in (tk.RECOVERY_CLS, tk.MATERIAL_CLS) and (owner or cls == tk.INSTRUCTION_CLS):
        # 进需求链的两类双写（MR2 2.11）：主人的话（owner=True）和上级成员的指令（cls=指令）在这个节点的 adds 里再记一笔，同一个 n、同一个 idem；
        # 恢复、材料两类只留在收件箱，重做不带、全貌不列。归属到根的原话（src 是 短名#R oN）只在根的 need.origin 里存一份
        root = tk.root_task(t)
        root_src = bool(root) and re.match(re.escape(tk.ref(root)) + r"\s+o\d+$", row.get("src") or "")   # 需求原件只在根的 need.origin，不在工作节点再抄一份
        if t and not root_src:
            adds = list(t.get("adds") or [])
            if not (idem and any(x.get("idem") == idem for x in adds)) and not any(x.get("n") == row.get("n") for x in adds):
                adds.append(dict(row, cls=cls or row.get("cls", "")))
                tk.update(t["id"], adds=adds)
    return n

def counts(x):
    """这条追加要不要计数：会让任务多跑一轮的才算（没开工、排着队的补充不算）。"""
    return 0 if x["status"] == "approved" else 1

class SteerWhy(str):
    """steer_block 拦下的原因：文字按实例语言给人看，code 是结构化原因码（机器判断不依赖翻译过的文字）。"""
    code = ""

def _steer_why(text, code):
    w = tk.SteerWhy(text); w.code = code
    return w

def steer_block(x, body, auto_max):
    """上级替派活人给任务转指令前的检查（bridge.relay_followups 和投递共用）。返回没转的原因，能转返回空串。
    自动追加到上限的那条带 code "cap"：判断走原因码，不认翻译后的文字。"""
    n = tk.ref(x)
    if not body: return tk._steer_why(T('给 {0} 的指令是空的，没转。', n), "empty")
    raise_budget = bool(tk.BUDGET_RE.search(body))
    if x.get("checkpoint") and not raise_budget: return tk._steer_why(T('{0} 停在检查点，要接着干请写“预算加到 X”，没转。', n), "checkpoint")
    if x["status"] != "approved" and x.get("auto_follow", 0) >= auto_max and not raise_budget: return tk._steer_why(T('{0} 已经自动追加 {1} 次了，下一步请人来定：{2}', n, auto_max, body), "cap")
    if x["status"] in ("pending", "cancelled", "rejected", "expired"): return tk._steer_why(T('{0} {1}，没转。', n, tk.LABEL.get(x['status'])), "gone")
    return ""

def _inbox_state(tid):
    try:
        with open(os.path.join(tk.tdir(tid), "inbox.state.json")) as f: return json.load(f)
    except Exception:   # 1.x 的实例用 inbox.off 记交到第几条：前 off 条算取过（升级不重发）
        st = {"fetched": {}, "ack": {}}
        try:
            with open(os.path.join(tk.tdir(tid), "inbox.off")) as f: st["fetched"] = {str(i + 1): 1 for i in range(int(f.read() or 0))}
        except Exception: pass
        return st

def inbox_items(tid):
    """收件箱每一条带状态：fetched 取出时间，ack 任务写的 [收到]/[存疑]。"""
    st, out = tk._inbox_state(tid), []
    for i, x in enumerate(tk._read(tid, "inbox.jsonl")):
        x.setdefault("n", i + 1); x.setdefault("kind", "指令")
        if st.get("withdrawn", {}).get(str(x["n"])): continue   # 作废后撤掉的未取原话：公共读口都看不到，原文留在根的 need.origin 里
        x["fetched"], x["ack"], x["moved"] = st.get("fetched", {}).get(str(x["n"])), st.get("ack", {}).get(str(x["n"])), st.get("moved", {}).get(str(x["n"]))
        x["left"] = st.get("left", {}).get(str(x["n"]))   # 取消时没转走的条目（材料、恢复类、没标类别的）：标着类别，留在原处
        out.append(x)
    return out

def inbox_seen(tid, idem):
    """同一个幂等键的指令已经进过收件箱。"""
    return bool(idem) and any(x.get("idem") == idem for x in tk._read(tid, "inbox.jsonl"))

def inbox_unfetched(tid, kind=None):
    return [x for x in tk.inbox_items(tid) if not x["fetched"] and not x.get("moved") and (not kind or x["kind"] == kind)]

def inbox_mark(tid, ns, field="fetched", val=None):
    with tk._Lock(os.path.join(tk.tdir(tid), ".lock")):
        st = tk._inbox_state(tid)
        for n in ns: st.setdefault(field, {})[str(n)] = val or time.time()
        tk.fsio.write_json(os.path.join(tk.tdir(tid), "inbox.state.json"), st)

def inbox_fetch(tid, n):
    """任务自己取一条（tasks.py inbox iN）：取出即回执。"""
    hit = [x for x in tk.inbox_items(tid) if x["n"] == n]
    if hit: tk.inbox_mark(tid, [n])
    return hit[0] if hit else None

def inbox_take(tid):
    """开新一轮时把没取的整条交给 Claude（算取过）。一轮中途只由钩子提示编号，正文由任务自己取。"""
    items = tk.inbox_unfetched(tid)
    if items: tk.inbox_mark(tid, [x["n"] for x in items])
    return items

def inbox_unread_note(t):
    """失败回执里顺带告诉主人：这个任务还有几条没取的指令留着没办。"""
    n = len(tk.inbox_unfetched(t["id"], kind=tk.INSTRUCTION_KIND)) if t else 0
    return tk.tr("task.inbox_unread", n=n) if n else ""

def _patch_add(tid, n, **kv):
    """给节点 adds 里第 n 条打标记（去向、来路）。不改缓存里的那份，换一条新的写回。"""
    t = tk.load(tid) or {}
    key = next(iter(kv))
    adds = [dict(x, **kv) if x.get("n") == n and not x.get(key) else x for x in t.get("adds") or []]
    if adds != t.get("adds"): tk.update(tid, _touch=False, adds=adds)

def inbox_rescue(tid):
    """任务取消后，把没取出的收件箱条目转走（MR2 2.11，收窄成一条硬规则）：
    只转明确标了 cls 是需求、上级指令的条目，带着原来的 cls 和 src；授权材料、恢复类、没标 cls 的（升级前写进去的，分不出是不是授权材料）一律不转，留在被取消那个任务的收件箱里，标 left。
    转去哪：先在同一个根的活节点里挑，没有才在原节点的父节点下新起一轮空标题的续办轮；不往这个成员别的根的在跑任务里转。
    进需求链的两类在 adds 里跟着记去向：原节点标 moved_to，目标节点添一条同 idem 的、标 moved_from。
    返回 (转走的条数, 目标任务, 没转的条数)。同一条最多转一次：第二次要转的那几条留在原地，不为了它们新起任务。换人接手的旧节点不转（新节点直接带它的 adds）。"""
    t = tk.load(tid) or {}
    name = t.get("member") or ""
    items = tk.inbox_unfetched(tid)
    if not name or not items or t.get("status") != "cancelled" or t.get("reassign_to"): return 0, None, 0
    m = tk.members.get(tk._me(), name)
    if not m or m.get("status") != "active": return 0, None, 0

    def stays(x):
        cls = x.get("cls") or ""
        if x.get("moves") or 0: return True
        return True if not cls else cls not in tk.CHAIN_CLS   # 没标 cls 的一律不转（约定 4.4 第 19 句：升级前写进去的老条目分不出是不是授权材料）
    fresh = [x for x in items if not stays(x)]
    blocked = [x for x in items if stays(x)]
    if blocked: tk.inbox_mark(tid, [x["n"] for x in blocked], "left", "-")   # 只记“没转”这个事实；类别看条目自己的 cls
    moved, target = 0, None
    if fresh:
        root = (t.get("tree") or {}).get("root") or tid
        same = {x["id"] for x in tk.all_tasks() if x.get("member") == name and x["id"] != tid and x["status"] in tk.ACTIVE and not tk.is_held(x) and (x.get("tree") or {}).get("root") == root}
        pick = tk.members._chat_target(tk._me(), name)
        pool = [x for x in tk.all_tasks() if x["id"] in same]
        target = pick if pick and pick["id"] in same else (max([x for x in pool if x["status"] == "waiting"] or pool, key=lambda x: x.get("updated") or x.get("created") or 0) if pool else None)
        if not target:
            parent = (t.get("tree") or {}).get("parent") or tid   # 挂在被取消节点的父节点下；它自己就是根时挂在它自己下
            if not tk.load(parent): parent = tid
            brief = tk.tr("task.inbox_rescue_brief", ref=tk.ref(t), status=tk.LABEL.get(t['status'], t['status']), n=len(fresh))
            target = tk.members.fire(tk._me(), m, "", brief, dict(t.get("origin") or {}), extra={"requester": dict(t.get("requester") or {}), "chat": True, "tree": {"parent": parent}, "untitled": True,
                                                                                              "initiator": tk.inherited_initiator(t)}, untitled=True)
            if not target:
                tk.decide(tk.plabel("decision", "inbox_rescue"), task=tk.ref(t), why=tk.tr("task.inbox_rescue_failed", why=getattr(target, "why", "") or type(target).__name__))
                return 0, None, len(blocked)
        for x in fresh:
            hit = next((y for y in tk.inbox_items(target["id"]) if x.get("idem") and y.get("idem") == x["idem"]), None)   # 同一个幂等键已经在目标收件箱里（同一个根下两个节点各带一条）：不再添一条重复的
            nn = hit["n"] if hit else tk.inbox_add(target["id"], x.get("who") or "", bool(x.get("owner")), x.get("text") or "", kind=x.get("kind") or tk.INSTRUCTION_KIND,
                                                src={"ref": x.get("src") or tk.ref(t), **({"about": x["about"]} if isinstance(x.get("about"), dict) else {})}, upper=bool(x.get("upper")), idem=x.get("idem"), keep_budget=True, moves=(x.get("moves") or 0) + 1, cls=x.get("cls") or "",
                                                notes=x.get("notes") or None, initiator=x.get("initiator"))   # 幂等键照原条目带过来（约定 2.11：同 idem），不另起一个
            tk.inbox_mark(tid, [x["n"]], "moved", target["id"])
            tk._patch_add(tid, x["n"], moved_to=f"{tk.ref(target)} i{nn}")
            tk._patch_add(target["id"], nn, moved_from=f"{tk.ref(t)} i{x['n']}")
            moved += 1
    if moved: tk.decide(tk.plabel("decision", "inbox_rescue"), task=tk.ref(t), why=tk.tr("task.inbox_rescue_why", n=moved, ref=tk.ref(target)))
    if blocked: tk.decide(tk.plabel("decision", "inbox_rescue"), task=tk.ref(t), why=tk.inbox_left_text(tid) or tk.tr("task.inbox_move_stopped", n=len(blocked), ref=tk.ref(t)))
    return moved, target if moved else None, len(blocked)

PROXY_MARK = "（替"   # 升级前收件箱 who 里的代理标记；新数据用 proxy 字段

# 任务回复里的 [收到 iN]、[存疑 iN 理由]：中英写法都认（英文实例的英文任务写 [ack i1]、[doubt i1 reason]），不分大小写；认出来的归一成中文存盘词
ACK_RE = re.compile(r"\[((?:" + tk.i18n.alt("mark", "ack", "doubt") + r"))\s*i(\d+)([^\]]*)\]", re.I)

NOTE_MAX = 300   # 给别的事的留言最多留多少字

def thing_note(project, thing, who, text):
    """投递给“事”：写进那件事档案的别处留言，下次谁接这件事都看得到。没有这件事返回 False。"""
    thing = tk.canon_thing(thing)
    o = next((x for x in tk.all_tasks() if x.get("project") == project and tk.canon_thing(x.get("thing") or tk.MAIN_THING) == thing), None)
    if not o or not os.path.exists(tk._sib_path(o, ".json")): return False
    q = tk._sib_path(o, ".json")
    with tk._Lock(os.path.join(os.path.dirname(q), ".lock")):
        s2 = tk.sibling(o)
        s2["inbound"] = ((s2.get("inbound") or []) + [{"from": who, "task": 0, "text": tk.cut(text, tk.NOTE_MAX), "at": time.time()}])[-20:]
        tk._sib_write(q, s2)
    return True

# ---------- 任务检查点：按同角色、同模型做完的任务实际花了多少来估；主控可在 [派活] 里改。到了交回主控定，不是硬停 ----------


# ---------- 团队：roles/*.md 是角色模板；每件事有一个负责人（项目 × 事，不分聊天），档案由服务写，会话可以换 ----------
ROLES_DIR = os.path.join(tk.ROOT, "roles")

TEAM = os.path.join(tk.ROOT, "state", "team")

MAIN_THING = "主线"   # 机器值固定中文：档案键、匹配、留存都按它，不随语言变；给人看时才译（thing_label）

LEGACY_MAIN_THING_EN = "main line"   # 5.8.0 机器值修复前英文实例存过的事名（档案键 hash 和 thing 字段）：读到时归一成主线

def canon_thing(v):
    """事名的机器归一：修复前英文实例存过的 main line 归一成主线（存盘键不分裂）；其余原样。"""
    return tk.MAIN_THING if v == tk.LEGACY_MAIN_THING_EN else v

def thing_label(thing):
    """事名给人看：默认事（主线）按实例语言译，用户起的事名原样（人起的名字不翻）。
    成员名下的事存的是“成员-键”（键不随改名变），给人看换成成员现在的名字：主人改过名后，列表里不再露出旧名。"""
    if thing in (tk.MAIN_THING, tk.LEGACY_MAIN_THING_EN): return T('主线')
    if isinstance(thing, str) and thing.startswith(tk.members.MEMBER_THING_PREFIX):
        m = tk.members.get(tk._me(), thing[len(tk.members.MEMBER_THING_PREFIX):])
        if m: return tk.members.MEMBER_THING_PREFIX + tk.members.display(m)
    return thing

RECORD_HEAD_ALT = tk.i18n.alt("record_field", "now", "todo", "decisions", "conventions", "other")

RECORD_NOTICE_ALT = tk.i18n.alt("record_field", "notice")

def canon_record_field(word):
    """交接档案栏名只经协议词表归一；other 是自由笔记栏，不是存盘键。"""
    ident = tk.i18n.canon("record_field", word or "")
    return "notes" if ident == "other" else ident

# ---------- 交回、提问、进展走命令（tasks.py handback / ask / progress，见 ops.py、docs/archive/plan-protocol.md 第 1 步） ----------
NO_VERIFY = ("无", "没有", "不用", "-", "—")   # 机器停用词固定中文和符号：认输入时大小写不敏感、英文 none/no need 也认（norm_verify），存盘和比较不随语言变

def is_none_word(word):
    """“没有/无/none”这类空值写法只经 value_misc 协议词表认；机器结果是 none 标识。"""
    return tk.i18n.canon("value_misc", word or "") == "none"

UNLOCK_ACCEPT_ZH = tk.i18n.label("body_control", "unlock_accept", "zh")   # 旧手写放行语的固定中文机器词；新数据看结构化 unlock-accept 字段

CRAFT_QUALITY_ZH = tk.i18n.label("tree_placeholder", "craft_quality", "zh")

TASKS_CMD = f"python3 {shlex.quote(os.path.join(tk.ROOT, 'tasks.py'))}"   # 提示里用绝对路径，不 cd：任务的 shell 留在工作树里；路径加引号，实例目录带空格时照抄才能跑（普通路径原样不变）

HB_VERDICT = {"done": "done", "blocked": "failed", "failed": "failed", "question": "ask"}

HB_HEAD = {"blocked": T('结论：BLOCKED（任务交回：卡住了）'), "failed": T('结论：FAIL（任务交回：做不成）')}

OLD_TASK = re.compile(r"^[\s*#>]*(?:\[(提问|交接|投递)(?:\s[^\]]*)?\]|(结论)\s*\**\s*[:：])", re.M)
