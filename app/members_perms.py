"""members_perms：members 拆出的成员权限声明、能力边界、范围文件与检查部件。

Input:  mb 代理、tk、成员档案与权限设置、范围文件 TaskScope、permcaps 能力词表
Output: 权限判定、已批权限、范围文件读写与形状检查、能力翻译、工具范围校验与执行边界检查；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的权限部件（members_perms.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import hashlib, json, os, re, time, uuid

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['_rp', '_under', 'outside', '_covers', '_empty', 'approved', '_in_use', '_approved_rows', 'approved_items', 'revoke_approved', '_wanted_approved', 'effective', 'scoped', 'invalid_scope_tools', '_scope_refuse', '_str_list', 'scope_caps', '_scope_shape', '_member_shape', '_strict_member', '_read_scope', '_scope_kind', 'effective_scope', 'bound_agent_req', 'cloud_on', 'scope_file', '_scope_dir', '_scope_object', 'revoke_scopes', '_retired_decided', 'never', 'request', '_split', '_split_tools', '_normalized_tools', '_cap_perms', '_perm_given', '_perm_values', '_perms_of', 'acp_shell_refusal', 'shell_qualifier_exec', 'shell_qualifier_refusal', 'shell_qualifier_dropped', '_narrowed_perms']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def _rp(p): return os.path.realpath(os.path.expanduser(p))

def _under(p, roots): return any(p == r or p.startswith(r.rstrip(os.sep) + os.sep) for r in roots)

def outside(tk, m, perms=None):
    """超出成员项目的那部分权限：读仓库以外的路径、MCP、设备、动作。"""
    perms = perms if perms is not None else (m.get("perms") or {})
    repo = mb._rp(m.get("repo") or "/")
    return {"read": [r for r in (mb._rp(x) for x in perms.get("read") or []) if not mb._under(r, [repo])],
            "mcp": list(perms.get("mcp") or []), "devices": list(perms.get("devices") or []), "actions": list(perms.get("actions") or [])}

def _covers(have, want):
    """have 是不是盖住了 want：读按真实路径比（目录盖住下面的），别的按名字。"""
    if any(not mb._under(mb._rp(r), [mb._rp(x) for x in have.get("read") or []]) for r in want.get("read") or []): return False
    return all(set(want.get(k) or []) <= set(have.get(k) or []) for k in ("mcp", "devices", "actions"))

def _empty(x): return not any(x.get(k) for k in ("read", "mcp", "devices", "actions"))

def approved(tk, m):
    """成员已获批的项目外权限（主人批的，加上级下放的）。权限跟成员走（P1b MR5）：换 harness 不清、不缩小、不重批；
    记录里的 agent 只是批准当时写下的审计（批的时候成员用的是哪家），不参与判定。形状不对（不是对象）的按没有算，判定处失败关闭。"""
    a = m.get("approved") or {}
    return a if isinstance(a, dict) else {}

def _in_use(kind, value, eff):
    """已批的一项是不是落在一份范围里（eff 是成员的有效范围，或它申请的范围）：读看范围里有没有一条路径在它下面，别的看名字在不在。"""
    return any(mb._under(r, [mb._rp(value)]) for r in eff.get("read") or []) if kind == "read" else value in (eff.get(kind) or [])

def _approved_rows(tk, m):
    """一个成员已获批的项目外权限，按固定顺序拆成一行一项：/perms 的编号和收回都按这份清单。
    跟有效权限一个口径：在岗成员只列现在真生效的（已批、它当下的范围也还要），批过但范围改小以后不再要的不列，也就没有编号可撤。"""
    a = mb.approved(tk, m or {})
    eff = mb.effective(tk, m) if m and m.get("status") == "active" else None   # 在岗成员：只列现在真生效的；不在岗的没有生效一说，照档案全列
    out = []
    for kind in mb.APPROVED_PERM_KINDS:
        vals = a.get(kind) or []
        if not isinstance(vals, list): continue
        for value in vals:
            if eff is not None and not mb._in_use(kind, value, eff): continue
            shown = mb.path_text(tk, value) if kind == "read" else str(value)
            out.append({"kind": kind, "value": value, "shown": shown})
    return out

def approved_items(tk, key):
    """按成员的键取已批项目外权限清单（退场成员的也能看）；没有成员或没有已批项是空清单。"""
    m = mb.get(tk, key)
    return mb._approved_rows(tk, m) if m else []

def revoke_approved(tk, key, n, by):
    """收回成员已批项目外权限的第 n 项（顺序同 approved_items）。返回 (那一项, 总数)；没有这项返回 (None, 总数)。
    只改 approved，不改成员写下的 want：成员档案仍记着它想要这项，之后再申请要重新批；当前有效范围立即少这一项。"""
    row, total = None, 0
    with mb.editing(tk) as (ms, d):
        m = mb.at(d, key)
        rows = mb._approved_rows(tk, m) if m else []
        total = len(rows)
        if m and 1 <= n <= total:
            row = dict(rows[n - 1])
            a = dict(m.get("approved") or {})
            a[row["kind"]] = [v for v in a.get(row["kind"]) or [] if v != row["value"]]
            m["approved"] = a
    if row: tk.decide(mb.AUDIT_PERM_APPROVAL, member=key, approved=False, revoked=True, perm=row["kind"], value=str(row["value"])[:200], by=by)
    return row, total

def _wanted_approved(tk, m):
    """照成员写下的一份范围，已批的项目外权限里它还要用的那几项（四个类别都给，用不到的是空清单）。"""
    a, want = mb.approved(tk, m), mb.outside(tk, m)
    return {k: [v for v in a.get(k) or [] if mb._in_use(k, v, want)] if isinstance(a.get(k) or [], list) else [] for k in mb.APPROVED_PERM_KINDS}

def effective(tk, m):
    """成员实际能用的权限：项目内的照给；项目外的只给已获批的那部分。"""
    perms, ok = m.get("perms") or {}, mb.approved(tk, m)
    out = mb.outside(tk, m)
    repo = mb._rp(m.get("repo") or "/")
    reads = [r for r in (mb._rp(x) for x in perms.get("read") or []) if mb._under(r, [repo]) or mb._covers(ok, {"read": [r]})]
    return {"read": reads, "tools": list(perms.get("tools") or mb.TEMPLATES.get(m.get("template") or "", {}).get("tools") or ["Read", "Grep", "Glob"]),
            "mcp": [x for x in out["mcp"] if x in (ok.get("mcp") or [])], "devices": [x for x in out["devices"] if x in (ok.get("devices") or [])],
            "actions": [x for x in out["actions"] if x in (ok.get("actions") or [])], "to": perms.get("to") or "主控"}

def scoped(m): return bool(m and m.get("perms") is not None)

def invalid_scope_tools(tk, m):
    """成员有效范围里升级前留下的无效限定写法（非 shell 限定、空 shell 限定）。执行时按认不出拒；/members 用这份提示主人改。"""
    if not m: return []
    return mb._pc().invalid_legacy_tool_specs(mb.effective(tk, m).get("tools") or [])

def _scope_refuse(tk, why):
    raise ValueError(mb._i18n_tr(tk, "members.scope.denied", why=why))

def _str_list(x): return isinstance(x, list) and all(isinstance(v, str) for v in x)

def scope_caps(sc):
    """一份范围文件里的工具能力（原子能力列表）。v2 文件按冻结的词表展开 caps；升级前冻结的旧文件只有 tools，严格翻译（只许等价或更窄；大小写和别名不归一）。
    形状不对抛 ValueError，调用方按拒绝处理。"""
    bad = mb._scope_shape(sc)
    if bad: raise ValueError(bad)
    pc = mb._pc()
    if "caps" in sc: return pc.expand_caps(sc["caps"], sc.get("caps_catalog"))
    return pc.translate_legacy_tools(sc.get("tools") or [])

def _scope_shape(sc):
    """范围文件允许的形状；错一处返回机器可读的短原因，没错返回空串。"""
    if not isinstance(sc, dict): return "scope file is not an object"
    for k in mb.SCOPE_LIST_KEYS:
        if k in sc and not mb._str_list(sc[k]): return f"scope field {k} is not a string list"
    for k in mb.SCOPE_STR_KEYS:
        if k in sc and not isinstance(sc[k], str): return f"scope field {k} is not a string"
    if "enforce_read" in sc and not isinstance(sc["enforce_read"], bool): return "scope field enforce_read is not a boolean"
    if any(k in sc for k in mb.SCOPE_V2_KEYS):   # v2 头写了一半、词表没登记、能力不在词表里、默认范围却带 caps 以外的东西：都拒
        if sc.get("scope_version") != mb.SCOPE_VERSION: return "scope field scope_version is wrong"
        if sc.get("profile") not in mb.SCOPE_PROFILES: return "scope field profile is wrong"
        if sc.get("caps_catalog") not in mb._pc().CAPS_CATALOGS: return "scope field caps_catalog is unknown"
        if not isinstance(sc.get("freeze_id"), str) or not sc["freeze_id"]: return "scope field freeze_id is not a non-empty string"
        try: caps = mb._pc().expand_caps(sc.get("caps"), sc.get("caps_catalog"))
        except ValueError: return "scope field caps is wrong"
        if not isinstance(caps, list): return "scope field caps is wrong"
        if sc["profile"] == "default" and (sc.get("caps") != "*" or sc.get("read") or sc.get("enforce_read")): return "scope field default profile carries a read boundary"
        if sc["profile"] == "default" and sc.get("tools"): return "scope field default profile carries a tool whitelist"
        if sc["profile"] == "scoped" and not isinstance(sc.get("caps"), list): return "scope field scoped profile must list capabilities"
    return ""

def _member_shape(m):
    """成员档案里和范围判定有关的部分；错一处返回短原因，没错返回空串。"""
    if not isinstance(m, dict): return "member record is not an object"
    perms = m.get("perms")
    if perms is not None:
        if not isinstance(perms, dict): return "member perms is not an object"
        for k in mb.FIXED_SCOPE_KEYS + mb.LIVE_SCOPE_KEYS:
            if k in perms and not mb._str_list(perms[k]): return f"member perms field {k} is not a string list"
        if "to" in perms and not isinstance(perms["to"], str): return "member perms field to is not a string"
    a = m.get("approved") or {}
    if not isinstance(a, dict): return "member approved scope is not an object"
    for k in ("read",) + mb.FIXED_SCOPE_KEYS + mb.LIVE_SCOPE_KEYS:
        if k in a and k not in ("agent", "by") and not mb._str_list(a[k]): return f"member approved field {k} is not a string list"
    return ""

def _strict_member(tk, name):
    """范围判定用的成员档案：读不到、读坏、不在岗、形状不对都拒绝。"""
    try: d = mb.strict_load(tk)
    except ValueError as e: mb._scope_refuse(tk, str(e))
    m = mb.at(d, name)
    if not isinstance(m, dict): mb._scope_refuse(tk, f"member {name or '-'} is missing")
    if m.get("status") != "active": mb._scope_refuse(tk, f"member {name} is not active")
    bad = mb._member_shape(m)
    if bad: mb._scope_refuse(tk, bad)
    return m

def _read_scope(tk, path):
    try:
        with open(path or "", encoding="utf-8") as f: sc = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError): mb._scope_refuse(tk, "scope file is missing, unreadable, or corrupt")
    bad = mb._scope_shape(sc)
    if bad: mb._scope_refuse(tk, bad)
    return sc

def _scope_kind(t, sc):
    """范围种类只认任务记录里服务写下的 scope_kind。没有这个字段的旧任务一律按最窄的任务自带范围处理，绝不用成员、文件名或 live 猜成成员现读。"""
    k = t.get("scope_kind") or "task"
    return k if k in ("member", "task") else "bad"

def effective_scope(tk, task, sc=None):
    """这次调用动作和设备的唯一有效范围算法。返回 dict：restricted 为假表示这项本来不带范围；真时 actions/devices 是这次判定用的名单，
    devices 是 None 表示设备这项不带范围。box_only 为真是只为搭沙箱写的空范围（任务记录带 box_scope，没有所属成员）：动作名单是空的，
    发件箱、箱外命令行（Devin、agy 不进 bwrap，exec 的命令和独立验收的会话都在主机上跑）照 origin/main 按空范围拒；设备不带范围，照 origin/main 按主人链判。
    成员底稿（主人或上级直接派给成员的活）按成员当前已批范围；任务自己的被批或强制范围，与 scope_member/范围文件写的所属成员当前已批范围取交。没有所属成员的，只用任务自己的范围。
    任何读不到、读坏、成员不存在、成员已退场、形状不对都抛 ValueError，调用方按拒绝处理。"""
    t = task or {}
    if t.get("schedule") and not t.get("scope"): mb._scope_refuse(tk, "schedule scope file is missing")
    if not t.get("member") and not t.get("scope"):
        return {"read": [], "tools": [], "mcp": [], "actions": None, "devices": None, "to": "", "restricted": False, "scope_kind": "none", "member": ""}
    if t.get("scope") and not t.get("scope_kind") and sc is None:
        freezer = getattr(tk, "freeze_legacy_scope", None)
        if not callable(freezer): mb._scope_refuse(tk, "legacy scope has no scope kind")
        t = freezer(t) or {}
        if not t: mb._scope_refuse(tk, "legacy scope could not be frozen")
    if not t.get("member") and t.get("box_scope"):
        return {"read": [], "tools": [], "mcp": [], "actions": [], "devices": None, "to": "", "restricted": True, "scope_kind": "box", "member": "",
                "member_actions": [], "member_devices": [], "box_only": True}
    if t.get("scope") and not t.get("scope_kind") and sc is None:
        freezer = getattr(tk, "freeze_legacy_scope", None)
        if not callable(freezer): mb._scope_refuse(tk, "legacy scope has no scope kind")
        t = freezer(t) or {}
        if not t: mb._scope_refuse(tk, "legacy scope could not be frozen")
    sc = mb._read_scope(tk, t.get("scope")) if t.get("scope") and sc is None else dict(sc or {})
    if t.get("scope"):
        bad = mb._scope_shape(sc)
        if bad: mb._scope_refuse(tk, bad)
    kind = mb._scope_kind(t, sc) if t.get("scope") else "member"
    if kind not in ("member", "task"): mb._scope_refuse(tk, "scope kind is wrong")
    owner = ""
    if kind == "member":
        owner = t.get("member") or ""
        if not owner: mb._scope_refuse(tk, "member scope has no task member")
        if sc.get("member") and sc["member"] != owner: mb._scope_refuse(tk, f"scope member {sc['member']} does not match task member {owner}")
    else:
        if "scope_member" in t: owner = t.get("scope_member") or ""
        else:
            owner = sc.get("scope_member") or sc.get("member") or ""
            if not owner and t.get("member") and not t.get("schedule"):
                owner = t.get("member") or ""   # 旧格式快照没写 member：非定时任务的 member 就是所属；scheduler 为回报补的定时任务 member 不算
        if owner and t.get("member") and owner != t.get("member"): mb._scope_refuse(tk, f"scope member {owner} does not match task member {t.get('member')}")
    m = mb._strict_member(tk, owner) if owner else None
    out = dict(sc)
    for k in mb.SCOPE_LIST_KEYS + ("member", "repo", "schedule", "to"): out.setdefault(k, [] if k in mb.SCOPE_LIST_KEYS else "")
    member_actions, member_devices, e = [], [], {}
    if owner:
        e = mb.effective(tk, m)
        member_actions, member_devices = list((mb.approved(tk, m) or {}).get("actions") or []), list((mb.approved(tk, m) or {}).get("devices") or [])
    if kind == "member":
        out.update(actions=list(e.get("actions") or []), devices=list(e.get("devices") or []))
    elif owner:
        out.update(actions=sorted(set(sc.get("actions") or []) & set(e.get("actions") or [])),
                   devices=sorted(set(sc.get("devices") or []) & set(e.get("devices") or [])))
    else:
        out.update(actions=list(sc.get("actions") or []), devices=list(sc.get("devices") or []))
    out.update(restricted=True, scope_kind=kind, member=owner, member_actions=member_actions, member_devices=member_devices)
    return out

def bound_agent_req(tk, m):
    """成员档案里点名的智能体（agent_req：建成员、改成员时有人写下的那家）。档案里的 agent 本身只是偏好，不在这里合成点名：
    没有已批权限范围的成员，它偏好的那家接不了这件活时，派活和触发器照 tasks.may_switch_agent 换别家，回执写明换了谁、为什么；
    只有派活时点名的、/model 换过的才拒绝。
    带范围的成员不再因为它带范围就算点名（P1b MR5）：权限范围跟成员走，换 harness 不换权限，所以它偏好的那家接不了时照许换分支换别家，
    交接时按成员重新冻结同一份范围（tasks.refreeze_scope）。"""
    return (m or {}).get("agent_req") or ""

def cloud_on(tk, m):
    """Devin 成员的任务会不会上云（9.4 第 5 条）：成员自己的 cloud.on 写了以它为准，没写看总开关 tasks.agents.devin.cloud.on（跟 tasks_cloud.dcloud_plan 同一个判法）。
    上云返回平台名（成员的 cloud.platform，没有看总开关里的，再没有 linux）；不上云返回 None。评审成员、带范围的成员的任务本机跑，也返回 None。"""
    if (m.get("agent") or "claude") != "devin" or m.get("template") == "评审" or mb.scoped(m): return None
    base = (tk.agents.profile(tk._me(), "devin", probe=False).get("conf") or {}).get("cloud") or {}
    mc = m.get("cloud") or {}
    if not (mc["on"] if "on" in mc else base.get("on", False)): return None
    repo, root = m.get("repo") or "", tk._real(tk.ROOT)
    slug = tk.github_slug(repo)   # 跟 tasks_cloud.dcloud_plan 同样的几道：不是 GitHub 仓库、在实例目录里、私密路径里、不在主人列的名单里，任务都本机跑
    allow = {x.lower() for x in base.get("repos") or [] if isinstance(x, str)}
    if isinstance(mc.get("repos"), list): allow &= {x.lower() for x in mc["repos"] if isinstance(x, str)}
    if not slug or slug.lower() not in allow or tk._real(repo) == root or tk._real(repo).startswith(root + os.sep) or tk.named_private(repo): return None
    return str(mc.get("platform") or base.get("platform") or "linux").lower()

def scope_file(tk, m, schedule="", to="", tools=None, tag="", task_scope=False):
    """成员范围文件的当期底稿：开工时复制进任务目录。读、MCP、工具在这一轮启动时固定；动作和设备不写进任务快照，服务每次调用现读成员当前的有效范围。
    tools 不是 None：这一份只放这几个工具，MCP、设备、动作一律清空，不管成员的模板和权限写了什么（评审合并请求用，9.4 第 1 条）；tag 给这份单独的文件名，不和成员平时那份互相覆盖。
    默认成员（没写任何权限字段，tools 也不是强制的，也不是定时）写的也是一份，只是默认范围（P1b MR3，见下面 v2 头那段）。"""
    e = mb.effective(tk, m)
    if tools is not None: e.update(tools=mb._pc().normalize_legacy_tools(tools)["tools"], mcp=[], devices=[], actions=[], live=[], scope_kind="task")
    else:
        own = bool(schedule or task_scope)
        e["live"] = [] if own else list(mb.LIVE_SCOPE_KEYS)
        e["scope_kind"] = "task" if own else "member"
        if not own:
            for k in mb.LIVE_SCOPE_KEYS: e.pop(k, None)   # 成员底稿不写死动作/设备；任务自己的一份必须写死，之后只随交集收紧不放大
    e["to"] = mb.stored_to(tk, m, to)   # 5.0：给机器读的，投递前按它核：成员存键（stored_to），不写“主控”这个字面目标，也不写名字
    e.update(member=m["name"], repo=mb._rp(m["repo"]), member_name=mb.display(m))   # 箱里的钩子读不到成员表：名字由服务在箱外写好
    # v2 头（P1b MR3）：caps 是工具权限（原子能力），tools 只是给旧读者看的对照、不再单独当权威；默认成员（没写任何权限字段，也不是强制的）是默认范围：
    # 能力面不因成员身份再收窄，不带成员级读边界。词表版本和冻结号跟着这份快照走：词表以后加能力，旧快照里的 * 不自动获得
    pc = mb._pc()
    default = tools is None and not mb.scoped(m) and not schedule
    caps = "*" if default else pc.translate_legacy_tools(e.get("tools") or [])
    if not default and e.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")   # 具体服务器名单仍在 mcp；caps 只放不放这种能力
    # 已存档案里写了带限定的 shell（Bash(git:*)）、这家不能执行（能力表 shell_qualifier）：派活时不放宽成整个 shell，当没给 shell——
    # 能力里去掉 shell.exec、对照名单里去掉限定，记下被去掉的（shell_qualified_dropped，回报里说一句）。名单里另有整个 Bash 的本来就给的是整个 shell，不动。
    if not default and (state := pc.shell_scope_rules(e.get("tools") or []))["qualified"] and not state["whole"] \
            and not mb.shell_qualifier_exec(tk, m.get("agent") or "claude"):
        e["tools"] = [x for x in (e.get("tools") or []) if not pc.shell_qualifier_spec(x)]
        if not state["whole"]: caps = [c for c in caps if c != "shell.exec"]
        e["shell_qualified_dropped"] = {"agent": m.get("agent") or "claude", "rules": list(state["qualified"])}
        note = mb.shell_qualifier_dropped(tk, e)
        tk.decide(T('带限定的 shell 当没给 shell'), member=m["name"], agent=m.get("agent") or "claude", rules=" ".join("Bash(" + x + ")" for x in state["qualified"]), why=note[:300])
    e.update(scope_version=mb.SCOPE_VERSION, caps_catalog=pc.CATALOG_V1, freeze_id=uuid.uuid4().hex,
             profile="default" if default else "scoped", caps=caps)
    if default: e["tools"] = []
    if schedule: e["schedule"] = schedule
    # 别家 Agent 不进服务的沙箱：带读边界的范围（scoped、定时、强制）读路径由钩子按这份核。默认范围不写（#199）：它没有成员级读边界，
    # 钩子认默认范围正是不认带 enforce_read 的；写了就掉回空的 tools 名单，成员自己这家是 agy 时读、写、执行全被“范围-工具：空”拦
    if not default and (m.get("agent") or "claude") != "claude": e["enforce_read"] = True
    d = mb._scope_dir(tk, m)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, ("sched-" + re.sub(r"[^\w-]", "_", schedule) if schedule else "scope" + ("-" + re.sub(r"[^\w-]", "_", tag) if tag else "")) + ".json")
    tk.fsio.write_json(p, e, 1)
    return p

def _scope_dir(tk, m):
    """成员范围底稿的目录（state/members/ 下按成员键分的一箱）：scope_file 写、revoke_scopes 作废，认同一处。"""
    return os.path.join(tk.ROOT, "state", "members", re.sub(r"[^\w-]", "_", m["name"]) + "-" + hashlib.sha1(m["name"].encode()).hexdigest()[:6])

def _scope_object(p):
    """读一份范围文件成对象，返回 (对象, "")；读不了、不是对象返回 (None, 原因)。"""
    try:
        with open(p, encoding="utf-8") as f: sc = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e: return None, f"{type(e).__name__}: {e}"
    return (sc, "") if isinstance(sc, dict) else (None, "scope file is not an object")

def revoke_scopes(tk, name):
    """成员退场时作废它的权限范围（P1b MR3）：当期底稿和它名下各任务目录里冻结的快照都改成什么都不放（tools、caps、MCP、读边界清空，记 retired）。
    钩子在箱里读不到成员表，只认范围文件：退场不写进文件，还没退干净的旧进程、以后重跑的旧任务就照冻结的工具放行。
    “发给”、成员、仓库这些投递和核对要用的照留，交回、进展这类通道命令照旧能跑；只为搭沙箱写的范围（任务记录带 box_scope）不是权限范围，
    定时任务的范围不属于这个成员，都不动。只动实例 state 里的文件。
    读不了、不是对象的不动（范围文件读不了，钩子本来就什么都不放）：连同原因返回，调用方记进“成员退场”的决策日志。返回 (作废的份数, 没作废的 [(文件, 原因)])。"""
    files = [os.path.join(mb._scope_dir(tk, {"name": name}), b) for b in ("scope.json", "scope-forced.json")]
    files += [x["scope"] for x in tk.all_tasks() if x.get("member") == name and x.get("scope") and not x.get("schedule") and not x.get("box_scope")]
    state, n, left = mb._rp(os.path.join(tk.ROOT, "state")), 0, []
    for p in dict.fromkeys(files):
        if not mb._under(mb._rp(p), [state]): continue
        if not os.path.lexists(p):
            continue
        sc, why = mb._scope_object(p)
        if why: left.append((p, why)); continue
        if sc.get("retired") is True: continue
        sc.update(read=[], tools=[], mcp=[], retired=True)
        if "caps" in sc: sc["caps"] = []
        tk.fsio.write_json(p, sc, 1); n += 1
    return n, left

def _retired_decided(tk, name, why, left):
    """“成员退场”记进决策日志；有作废不了的范围文件（读不了、不是对象）一并写明是哪份、为什么。"""
    tk.decide(T('成员退场'), member=name, why=why, **({"scopes_not_revoked": [f"{p}: {w}" for p, w in left]} if left else {}))

def never(tk, perms):
    """批了也不给的：凭据、私密路径、机器人自己的目录。返回原因列表。"""
    out, g = [], tk._mod("grants")
    for r in perms.get("read") or []:
        p = mb._rp(r)
        if mb._under(p, [mb._rp(tk.ROOT)]): out.append(T('{0} 在机器人自己的目录里，谁都不能给', r))
        else:
            try: priv = tk.named_private(r)
            except Exception as e: out.append(tk.tr("members.never.private_unknown", path=r, error=e))
            else:
                if priv or g.never(tk, p): out.append(tk.tr("members.never.private", path=r))
    return out

def request(tk, m, want, why, by, notify=None):
    """项目外的权限：先看上级（成员）已获批的盖不盖得住，盖得住就免批下放；不然发审批给主人。返回 (结果, 说明)。
    结果："ok" 已生效（项目内或下放），"pending" 等主人批，"bad" 给不了。"""
    bad = mb.never(tk, want)
    if bad: return "bad", T('；').join(bad)
    extra = mb.outside(tk, m, want)
    if mb._empty(extra): return "ok", T('都在项目里，不用批')
    cur = mb.approved(tk, m)
    if mb._covers(cur, extra): return "ok", T('已获批的范围里')
    par = mb.get(tk, mb.parent_of(tk, m))   # 旧值（主控、项目经理）按项目主负责人算；上级是主人的没有可下放的，走审批
    if par and par.get("status") == "active" and mb._covers(mb.approved(tk, par), extra):
        mb.patch(tk, m["name"], approved=mb._merge(mb.approved(tk, m), extra, agent=m.get("agent") or "claude", by=T('{0} 下放', mb.name_of(tk, par['name']))))
        tk.decide(T('成员权限下放'), member=m["name"], by=par["name"], why=why[:200])
        return "ok", T('上级 {0} 已获批的范围盖得住，直接下放，不用批', mb.name_of(tk, par['name']))
    with mb._lock(tk):
        d = mb.load(tk); d["seq"] += 1
        aid = f"m{d['seq']}"
        d["approvals"].append({"id": aid, "member": m["name"], "want": extra, "agent": m.get("agent") or "claude", "why": why[:300], "by": by,
                               "status": "pending", "at": time.time()})
        d["approvals"] = [x for x in d["approvals"] if x["status"] == "pending"] + [x for x in d["approvals"] if x["status"] != "pending"][-200:]
        mb.save(tk, d)
    ag = m.get("agent") or "claude"
    shown_read = [mb.path_text(tk, x) for x in extra["read"]]
    lines = [T('成员：{0}（{1} · {2} · 上级 {3}）', mb.display(m), m.get('project'), m.get('template') or T('无模板'), mb.parent_shown(tk, m)),
             f"Agent：{tk.agents.AGENTS.get(ag).label if ag in tk.agents.AGENTS else ag}" + (T('。它读到的内容会发给 {0}', mb.VENDOR[ag]) if ag in mb.VENDOR else ""),
             T('要的项目外权限：')] + [f"- {k}：{T('、').join(v)}" for k, v in ((T('读'), shown_read), ("MCP", extra["mcp"]), (T('设备'), extra["devices"]), ("动作", extra["actions"])) if v] \
        + [T('为什么：{0}', why or T('没写')), T('提的人：{0}', by)]
    st, pid = tk._mod("perms").ask(tk, "项目外权限", T('成员 {0} 要项目外的权限（{1}）', mb.display(m), aid), lines, {"type": "member", "ref": aid},
                                   subject=m["name"], can_always=False, by=by)   # 批了本身就是长期的，没有“总是允许”
    tk.decide(T('成员权限申请'), id=aid, member=m["name"], by=by, perm=pid)
    return "pending", T('超出项目的部分发给主人了（权限请求 {0}），允许了才生效；之前成员只用项目内的权限', pid)

def _split(v): return [x for x in re.split(r"[\s,，、]+", v or "") if x]

def _split_tools(v):
    """范围-工具拆词：统一走 permcaps 的括号感知拆分，Bash(git status:*) 这类限定里的空格留在同一个工具名里。"""
    return mb._pc().split_legacy_tools(v)

def _normalized_tools(tk, values):
    """新写进成员档案的范围-工具：统一归一；认不出当场报错，错误里列出可用写法。
    非 shell 的 Tool(spec)（Read(/safe/*) 这类）和空限定 Bash() 当场拒：护栏只对 shell 的有效限定逐条核，
    收下会静默放宽成整个工具（secfix D）。"""
    pc = mb._pc()
    err, tools = pc.validate_scope_tools(values)
    if not err: return tools
    canonical = T('、').join(pc.canonical_permission_tools())
    aliases = T('、').join(pc.shell_tool_aliases())
    if err.startswith("empty-shell-spec:"):
        raise ValueError(tk.tr("scope.bad_empty_shell_tool_input", tool=err.split(":", 1)[1]))
    if err.startswith("wildcard-shell-spec:"):
        raise ValueError(tk.tr("scope.bad_wildcard_shell_tool_input", tool=err.split(":", 1)[1]))
    if err.startswith("case-shell-spec:"):
        raise ValueError(tk.tr("scope.bad_case_shell_tool_input", tool=err.split(":", 1)[1]))
    if err.startswith("malformed-shell-spec:"):
        raise ValueError(tk.tr("scope.bad_malformed_shell_tool_input", tool=err.split(":", 1)[1]))
    if err.startswith("nonshell-spec:"):
        tool = err.split(":", 1)[1]
        base = pc.re_match_rule(tool)[0]
        raise ValueError(T('范围-工具 {0} 的限定执行不了：带参数限定只支持 shell（写成 Bash(git:*)）；{1} 要么写整个 {1}，要么不写。', tool, base))
    bad = T('、').join(str(x) for x in err.split(":", 1)[1].split())
    raise ValueError(T('认不出范围-工具 {0}。可用写法：{1}；shell 的别名 {2} 会按 Bash 认；带参数限定写成 Bash(git:*)。', bad, canonical, aliases))

def _cap_perms(tk, cm, perms, tpl):
    """成员建、改下级时的工具上限：caller 带范围，下级也得带范围，工具不超过它的；没带范围的 caller 不设限。返回 (权限, 错误)。"""
    if perms and (perms.get("to") or "主控") != "主控": return None, T('下级的结果只发给上级，不能直接发给 {0}（不写 --to，按默认往上交）', perms['to'])
    cap = mb.tools_cap(tk, cm)
    if cap is None: return perms, ""
    if perms is None:
        perms = {"read": [], "tools": [x for x in (mb.TEMPLATES[tpl]["tools"] or ["Read", "Grep", "Glob"]) if x in cap] or ["Read"], "mcp": [], "devices": [], "actions": [], "to": "主控"}
    over = [x for x in perms["tools"] if x not in cap]
    if over: return None, T('下级的工具不能超过 {0} 的：{1} 它自己用不了（它能用 {2}）', mb.display(cm), T('、').join(over), T('、').join(sorted(cap)))
    return perms, ""

def _perm_given(req, key):
    """这个权限字段有没有明写：空串也算明写（清空），没传这个键才不算。"""
    return key in req and req.get(key) is not None

def _perm_values(req, key):
    """权限名单参数拆成清单；无/默认/空串是清空这一类。范围-工具按括号感知拆，限定里的空格不拆开；权限-读走 permcaps.split_paths，带空格的路径用引号括起来写。"""
    raw = str(req.get(key) or "").strip()
    return [] if raw in mb.CLEAR_WORDS_PROTOCOL_ALIASES else (mb._split_tools(req.get(key)) if key == "tools" else mb._pc().split_paths(req.get(key), mb._split) if key == "read" else mb._split(req.get(key)))

def _perms_of(tk, req, tpl):
    """命令里写了任何权限字段，成员就带范围跑（沙箱和钩子按它守）；都没写就是“默认”：照原来的任务那样跑。
    “发给谁”（to）是成员的存键不存名字（名字入口的 ref_key）：以后这个名字给了别人，这条还指着原来那个成员。"""
    keys = ("read", "tools", "mcp", "devices", "actions", "to")
    if not any(mb._perm_given(req, k) for k in keys): return None
    default_tools = list(mb.TEMPLATES[tpl]["tools"] or ["Read", "Grep", "Glob"])
    tools = mb._normalized_tools(tk, mb._perm_values(req, "tools")) if mb._perm_given(req, "tools") else default_tools
    return {"read": mb._perm_values(req, "read"), "tools": tools,
            "mcp": mb._perm_values(req, "mcp"), "devices": mb._perm_values(req, "devices"), "actions": mb._perm_values(req, "actions"), "to": mb.ref_key(tk, req.get("to") or "主控")}

def acp_shell_refusal(tk, agent, perms):
    """agy 走 ACP 时带范围（非默认）又有 shell 的成员当场拒的原因，能建/能改返回空串。
    ACP 的权限问答只能放或拒，改不了 shell 命令参数，MR6 的钩子改写做不了，硬边界保证不了（agents.shell_boundary_ok 同一个裁定）；
    不拦 stream-json（钩子能改写）、不拦没 shell 的（读边界照核）、不拦默认范围（不带成员级读边界）。"""
    if agent != "agy" or not perms: return ""
    if "shell.exec" not in mb._pc().translate_legacy_tools(perms.get("tools") or []): return ""
    ai = tk.agents.profile(tk._me(), "agy", probe=False)
    if (ai.get("conf") or {}).get("transport") != "acp": return ""
    return tk.tr("members.agy_acp_shell")

def shell_qualifier_exec(tk, agent):
    """这家能不能把范围-工具里的带限定 shell（Bash(git:*)）执行到位：看适配器能力表的 shell_qualifier（agents.py，各家如实填）。
    没登记的家名按不能（能力表读不出照旧抛错，不换成默认接着判）。"""
    A = tk.agents
    cls = A.AGENTS.get(str(agent or "claude"))
    if cls is None: return False
    conf = A.profile(tk._me(), cls.name, probe=False).get("conf") or {}
    return bool(A.caps_of(cls, conf).get("shell_qualifier"))

def shell_qualifier_refusal(tk, agent, perms):
    """范围-工具里写了带限定的 shell（Bash(git:*)）而这家不能执行：建成员、改范围当场拒的原因，不静默放宽成整个 Bash。
    没写限定、或者这家能执行（照存照用）返回空串。"""
    if not perms: return ""
    if not mb._pc().shell_scope_rules(perms.get("tools") or [])["qualified"]: return ""
    if mb.shell_qualifier_exec(tk, agent): return ""
    return tk.tr("members.shell_qualifier_unsupported", label=str(agent or "claude"))

def shell_qualifier_dropped(tk, sc):
    """一份范围文件里被当成没给 shell 的带限定写法（scope_file 记的 shell_qualified_dropped）：派活回报里说一句的原因；没有返回空串。"""
    d = sc.get("shell_qualified_dropped") if isinstance(sc, dict) else None
    rules = [x for x in (d or {}).get("rules") or [] if isinstance(x, str) and x] if isinstance(d, dict) else []
    if not rules: return ""
    return tk.tr("members.shell_qualifier_dropped", member=sc.get("member_name") or sc.get("member") or "", label=str(d.get("agent") or ""),
                 rules=" ".join("Bash(" + x + ")" for x in rules))

def _narrowed_perms(tk, old, new):
    """new 是不是只比 old 窄：名单逐项不增；读路径允许换成已批目录下面的更窄路径。"""
    for k in ("tools", "mcp", "devices", "actions"):
        if not set(new.get(k) or []) <= set(old.get(k) or []): return False
    roots = [mb._rp(x) for x in old.get("read") or []]
    return all(any(mb._under(mb._rp(x), [r]) for r in roots) for x in new.get("read") or [])
