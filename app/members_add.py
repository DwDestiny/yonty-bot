"""members_add：members 拆出的新增成员、默认档案初始化、临时成员与升级迁移部件。

Input:  mb 代理、tk、state/members.json、state/projects.json、旧版本状态
Output: member add/撤回、云端设置、临时成员建收、4.0/5.0 升级迁移；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的新增与迁移部件（members_add.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import json, os, re, time

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['add', 'rollback_add', '_cloud_of', '_check_parent', 'TempMemberFull', '_temp_name', 'reserve_temp_member', 'temp_member', 'materialize_temp', 'retire_unstarted_temp', 'sweep_temp', 'migrate', '_backup5', '_pm_leftovers', '_projects5', 'migrate5']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def add(tk, req, ctx):
    """建成员。ctx：{"by": 谁提的, "project": 成员任务所在的项目（主控是空）}。没给名字：从内置名字表里取一个没被占用的，回执里写明。返回 (ok, 说明)。"""
    auto = not (req.get("name") or "").strip()
    name = mb.pick_name(tk) if auto else req["name"].strip()
    if auto and not name: return False, tk.tr("member.names_used_up")
    if (err := mb.name_problem(tk, name)): return False, err
    if (hit := mb._taken(mb.table_of(mb.load(tk)), name)): return False, mb._taken_msg(tk, hit, name)
    tpl = mb.canon_input(tk, "template", req.get("template")) or (req.get("template") or "执行").strip()
    if tpl == "协调": return False, T('协调模板 5.0 取消了（没有单独的项目协调会话）：要有人盯项目，用项目主负责人成员，定时和外部事件挂在它的触发器上')
    if tpl not in mb.TEMPLATES: return False, T('模板只有 {0}', T('、').join(k for k in mb.TEMPLATES if k != '协调'))
    repo, err = tk.check_repo(req.get("repo") or "")
    if err: return False, tk.tr("member.bad_repo", err=err)
    proj = mb.proj_of(tk, repo)
    if ctx.get("project") and ctx["project"] != proj: return False, T('只能建自己项目（{0}）的成员', ctx['project'])
    ag = tk.agents.ALIAS.get((req.get("agent") or "claude").lower())
    if not ag: return False, T('Agent 只能是 ') + mb.agent_names(tk)
    if req.get("agent"):
        canon, req_err = tk.agents.explicit_agent_error(tk._me(), ag, repo or proj, model=req.get("model") or "", defer_no_model=True)
        if req_err: return False, req_err
        ag = canon
    sess = req.get("session") or mb.TEMPLATES[tpl]["session"]
    sess = mb.canon_input(tk, "session", sess) or sess
    if sess not in mb.SESSIONS: return False, T('会话只能是 接着 或 新开')
    try: token = mb._check_token(req.get("token"))
    except ValueError as e: return False, str(e)
    intro, goal = (req.get("intro") or req.get("about") or "").strip(), (req.get("objective") or "").strip()
    if not intro: return False, T('缺 --intro：一句话介绍它是谁、管什么（旧参数 --about 同义）')
    if not goal: return False, T('缺 --objective：它的行为目标，一句话（线的目标是另一个参数 --goal）')
    caller = (ctx.get("caller") or "").strip()
    cm = mb.get(tk, caller) if caller else None
    if caller:   # 成员往下带团队：只在自己的项目里建，上级就是它自己，工具不超过它的
        if not mb.can_lead(tk, cm): return False, T('{0} 不是项目主负责人，名下也没有线，不能建下级', mb.name_of(tk, caller))
        if cm.get("project") != proj: return False, T('只能建自己项目（{0}）的成员', cm.get('project'))
        if (req.get("parent") or "").strip() not in ("", caller, mb.display(cm)): return False, T('{0} 建的下级，上级就是它自己，不用写 --parent', mb.display(cm))
        req = dict(req, parent=caller)
    par, err = mb._check_parent(tk, (req.get("parent") or "").strip(), proj, "")
    if err: return False, err
    err = mb.guard(tk, par)
    if err: return False, err
    if mb._perm_given(req, "tools") and not str(req.get("tools") or "").strip(): return False, tk.tr("members.add.empty_tools")
    try: perms = mb._perms_of(tk, req, tpl)
    except ValueError as e: return False, str(e)
    if cm:
        perms, err = mb._cap_perms(tk, cm, perms, tpl)
        if err: return False, err
    if perms is not None and (why := mb.acp_shell_refusal(tk, ag, perms)): return False, why
    if perms is not None and (why := mb.shell_qualifier_refusal(tk, ag, perms)): return False, why   # 带限定的 shell 这家不能执行：当场拒，不静默放宽成整个 Bash
    cloud, err = mb._cloud_of(tk, req, ag, ctx)
    if err: return False, err
    app_ch = {}
    if err := mb._feishu_app_change(tk, req, None, ctx, app_ch): return False, err
    ok, msg, owner_choice = mb._check_member_model(tk, ag, req.get("model") or "", ctx)
    if not ok: return False, msg
    t = mb.TEMPLATES[tpl]
    raw_model = (req.get("model") or (t["model"] if ag == "claude" else mb._review_model(tk, ag, tpl)) or "").strip()
    m = {"name": name, "template": tpl, "role": t["role"], "agent": ag, **({"agent_req": ag} if req.get("agent") else {}),   # name 先放着当临时的键：规则文件核对要看档案；真正的键在 create 里定（同名的前辈退场了还占着键时会不一样）

         "model": raw_model.lower() if ag == "claude" else raw_model,   # 模板里的模型名是 Claude 的：别家 Agent 不带；评审用 Devin 时优先主人定的模型（9.2）
         "effort": req.get("effort") or t["effort"], "repo": repo, "project": proj, "line": "", "parent": par, **({"model_owner": True} if owner_choice else {}),
         "perms": perms, "session": sess, "token": token, "status": "active", "created": time.time(), "by": ctx.get("by", ""),
         "intro": intro[:200], "goal": goal[:300], "persona": (req.get("persona") or "").strip()[:500], "title": (req.get("title") or "").strip()[:20],
         "about": intro[:200], **app_ch}   # about 留着：升级回滚后 4.x 还读它
    if m["model"] and m["model"] not in tk.MODELS and ag == "claude": return False, T('Claude 的模型只能是 {0}', T('、').join(tk.MODELS))
    if cloud is not None: m["cloud"] = cloud
    if ag != "claude" and (why := mb._rules_refusal(tk, ag, dict(m, **({"line": req["line"]} if req.get("line") else {})), adding=True)):
        return False, why   # 按建成后那份档案核对（新成员的档案以前按空算，建成才发现装不下）：装不下就不建，什么都不留
    m, err = mb.create(tk, m, name, auto)   # 键和名字在这里定、落盘（锁里再核一次名字没被占）
    if err: return False, err
    name = mb.display(m)
    tk.decide(T('建成员'), member=m["name"], template=tpl, agent=ag, by=ctx.get("by", ""))
    tpl_disp = tk.i18n.label("template", tk.i18n.canon("template", tpl) or "", tk.LANG) or tpl   # 显示按实例语言（存盘仍是中文系统词）
    sess_disp = tk.i18n.label("session", tk.i18n.canon("session", sess) or "", tk.LANG) or sess
    gap = " " if tk.LANG == "en" else ""   # 回执是一句一句接起来的：英文的句号后面要有空格，中文不用（照搬就是“session: continue.Permissions: …”）
    msg = T('成员 {0} 建好了：{1} · {2} · {3} · 会话{4}。', name, proj, tpl_disp, mb.label(tk, m), sess_disp) + (gap + tk.tr("member.auto_named", name=name) if auto else "")
    if req.get("line"):
        ok, lm = mb.bind_line(tk, m, req["line"], mb.canon_input(tk, "line_kind", req.get("kind")) or "常驻", req.get("goal") or "")
        seg = lm if ok else T('线没开成：{0}', lm)
        msg += gap + (seg if seg.endswith(("。", "！", "？", ".", "!", "?")) else seg + T('。'))   # 开线这句自己成句：后面的“权限：”不粘在它尾巴上
    if perms is not None:
        st, pm = mb.request(tk, mb.get(tk, m["name"]), perms, req.get("why") or "", ctx.get("by", ""), ctx.get("notify"))
        msg += gap + T('权限：{0}。', pm)
    return True, msg

def rollback_add(tk, name, created=0):
    """撤回刚刚建好的成员（/projects init 后半步失败用）。只认同一个 created 时间戳的在岗成员，避免误删别人后来建的同键档案。"""
    with mb.editing(tk) as (ms, d):
        m = ms.get(name)
        if not m or m.get("status") != "active" or (created and m.get("created") != created): return False
        del ms[name]
    tk.decide(T('撤回新建成员'), member=name)
    return True

def _cloud_of(tk, req, ag, ctx, old=None):
    """成员的 Devin 云端设置（9.1，默认关）：{on, platform, version, repos, gpu}，只写了的项。返回 (新的设置或 None 表示没写, 错误)。
    只有 Devin 成员有；只由主人这条链设（成员不能给自己、下级开云端）；能上云的仓库名单以 tasks.agents.devin.cloud.repos 为准，成员的 repos 只能再收窄。"""
    if not any(req.get(k) for k in mb.CLOUD_KEYS): return None, ""
    if ag != "devin": return None, T('云端会话只有 Devin 成员有（--agent devin）')
    if ctx.get("caller"): return None, T('云端会话只由主人开：成员不能给自己或下级设 cloud')
    c, ag_mod = dict(old or {}), tk.agents
    for k, key in (("cloud", "on"), ("cloud-gpu", "gpu")):
        if req.get(k):
            if req[k] not in ("on", "off"): return None, T('--{0} 写 on 或 off', k)
            c[key] = req[k] == "on"
    if req.get("cloud-platform"):
        if req["cloud-platform"].lower() not in ag_mod.CLOUD_PLATFORMS: return None, T('云端平台只有 {0}', T('、').join(ag_mod.CLOUD_PLATFORMS))
        c["platform"] = req["cloud-platform"].lower()
    if req.get("cloud-version"):
        v = req["cloud-version"].strip()
        if ag_mod.CLOUD_DENY.search(v): return None, T('云端的档 {0} 是极速或免费档：极速要花钱，免费档官方不让服务开的会话用', v)
        c["version"] = v
    if req.get("cloud-repos"):
        rs = mb._split(req["cloud-repos"])
        if not rs or not all(mb.SLUG.fullmatch(x) for x in rs): return None, T('--cloud-repos 写 GitHub 的 owner/name，逗号分隔')
        c["repos"] = rs
    return c, ""

def _check_parent(tk, par, proj, me):
    """上级只能是“主人”或本项目在岗的成员名；不写：项目有主负责人就是它，没有就是主人。返回 (值, 错误)。me：改的是谁（不能挂在自己或自己的下级下面）。"""
    lead = mb.lead_of(tk, proj)
    if not par: return (lead["name"] if lead and lead["name"] != me else mb.OWNER_PARENT), ""
    if par == mb.OWNER_PARENT:
        if lead and lead["name"] != me: return "", T('项目 {0} 已经有主负责人 {1}，上级写成员名；只有主负责人的上级是主人（换主负责人用 project --do set）', proj, mb.display(lead))
        return par, ""
    pm = mb.by_name(tk, par)
    if not pm or pm.get("status") != "active": return "", T('没有在岗的上级成员 {0}（上级写“主人”或成员名）', par)
    if pm.get("project") != proj: return "", T('上级 {0} 是 {1} 的成员，不是 {2} 的', par, pm.get('project'), proj)
    seen, x = set(), pm
    while me and x and x["name"] not in seen:   # 不成环
        if x["name"] == me: return "", T('{0} 是 {1} 自己或它的下级，不能做它的上级', par, mb.name_of(tk, me))
        seen.add(x["name"]); x = mb.get(tk, mb.parent_of(tk, x)) if mb.parent_of(tk, x) != mb.OWNER_PARENT else None
    return pm["name"], ""   # 上级记的是键

class TempMemberFull(str):
    """临时成员名额真满导致的派活失败：机器上按类型认，给人看的原因仍是普通文字。"""

def _temp_name(dd, proj, ms):
    """下一个临时成员键：只动 tmp_seq 计数；预约（还没建成员）和真建共用，号只会往前不会重。"""
    while True:
        dd["tmp_seq"] = dd.get("tmp_seq", 0) + 1
        suffix = f"-{dd['tmp_seq']}"
        name = mb.TEMP_NAME_PREFIX + proj[:20 - 3 - len(suffix)] + suffix
        if name not in ms: return name

def reserve_temp_member(tk, repo, proj, lead, d, perms=None):
    """先给一件待批的活预约临时成员键，不落成员表：批准时按这份说明真的建。返回存进任务 pending_member 的说明。"""
    with mb.editing(tk) as (ms, dd):
        name = mb._temp_name(dd, proj, ms)
    return {"kind": "temp", "name": name, "repo": mb._rp(repo), "project": proj,
            "parent": (lead or {}).get("name") or mb.OWNER_PARENT, "perms": perms, "reserved": time.time()}

def temp_member(tk, repo, proj, lead, d, perms=None, name=""):
    """建一个临时成员：名字 临时-<短名>-N（N 用自己的计数，不占权限请求的编号），上级是主负责人，会话每次新开。
    name：批准待批任务时按事先预约的键建；没传就现取下一个。"""
    with mb.editing(tk) as (ms, dd):
        name = name or mb._temp_name(dd, proj, ms)
        if name in ms:
            cur = ms[name]
            if cur.get("status") == "active" and cur.get("temp"): return dict(cur)   # 建完成员、还没写回任务时断过：重试认回同一个，不重复建
            raise ValueError(T('临时成员键 {0} 已被占用', name))
        title = (d.get("title") or "")[:30]
        ms[name] = {"name": name, "template": "执行", "role": "", "agent": "claude", "model": "", "effort": "", "repo": mb._rp(repo), "project": proj, "line": "",
                               "parent": (lead or {}).get("name") or mb.OWNER_PARENT, "perms": perms, "session": "新开", "token": {}, "status": "active", "created": time.time(),
                               "by": T('服务（临时成员）'), "temp": True, "title": T('临时'), "intro": mb.TEMP_INTRO_MARK + title, "goal": T('把这件事做完交回，然后退场'), "persona": "",
                               "about": mb.TEMP_ABOUT_PREFIX + title}
    tk.decide(T('建成员'), member=name, template="执行", agent="claude", by=T('服务（临时成员）'))
    return mb.get(tk, name)

def materialize_temp(tk, spec, title=""):
    """批准待批任务时把预约的临时成员真的建出来。返回 (成员, 退回的话)：名额满时成员是 None，调用方让任务继续排队。"""
    spec = spec if isinstance(spec, dict) else {}
    name = str(spec.get("name") or "")
    if not name: return None, T('这件活没记下要建的临时成员')
    cur = mb.get(tk, name)
    if cur and cur.get("status") == "active" and cur.get("temp"): return cur, ""
    proj = spec.get("project") or mb.proj_of(tk, spec.get("repo") or "")
    parent = mb.get(tk, spec.get("parent") or "")
    if not parent or parent.get("status") != "active":
        parent = mb.lead_of(tk, proj, spec.get("repo") or "")
        parent = parent if parent and parent.get("status") == "active" else None
    err = mb.guard(tk, (parent or {}).get("name") or mb.OWNER_PARENT)
    if err: return None, err
    try:
        return mb.temp_member(tk, spec.get("repo") or mb.repo_of_project(tk, proj), proj, parent, {"title": title}, spec.get("perms"), name=name), ""
    except ValueError as e:
        return None, str(e)

def retire_unstarted_temp(tk, t):
    """一件从没开工就终了的活名下的临时成员当场退场（取消、拒绝这类不会再补批的结局）。返工、超时补批不走这里。返回退没退。"""
    name = (t or {}).get("member") or ""
    m = mb.get(tk, name)
    if not m or not m.get("temp") or m.get("status") != "active": return False
    if (t or {}).get("session_started") or (t or {}).get("turn") or (t or {}).get("base"): return False
    pool = tk.member_pool(name)
    if any(x["id"] != t.get("id") and x["status"] in tk.ACTIVE + ("pending",) for x in pool): return False
    now = time.time()
    with mb.editing(tk) as (ms, d):
        cur = ms.get(name)
        if not cur or cur.get("status") != "active": return False
        cur.update(status="retired", retired=now, retire_why=T('一次活没开工就结束了'))
    mb._retired_decided(tk, name, T('临时成员，活没开工就结束了'), mb.revoke_scopes(tk, name)[1])
    try: tk._mod("projects").finish_retirements(tk)
    except Exception: mb.log.exception("project marked retirements failed")
    return True

def sweep_temp(tk, now=None):
    """临时成员退场：名下没有在跑或待跑的任务，且最后一件任务动过之后满 10 分钟（给返工留余地）；退场满 30 天的档案清掉。返回退场的名字。"""
    now, gone = now or time.time(), []
    temps = [(n, m) for n, m in mb.table_of(mb.load(tk)).items() if m.get("temp")]
    busy, last = set(), {}
    for n, m in temps:
        if m.get("status") != "active": continue
        pool = tk.member_pool(n)   # 后台一拍只看这个成员名下的索引子集，不扫全部终态任务
        if any(t["status"] in tk.ACTIVE + ("pending",) for t in pool): busy.add(n)
        last[n] = max([t.get("updated") or t.get("created") or 0 for t in pool] + [0])
    quitting = [n for n, m in temps if m.get("status") == "active" and n not in busy and now - max(last.get(n, 0), m.get("created") or 0) >= mb.TEMP_GRACE_S]
    stale = [n for n, m in temps if m.get("status") == "retired" and now - (m.get("retired") or now) >= mb.TEMP_KEEP_S]
    if quitting or stale:   # 没有要动的就不写文件（这一拍每几秒跑一次）
        with mb.editing(tk) as (ms, d):
            for n in quitting:
                if n in ms: ms[n].update(status="retired", retired=now, retire_why=T('一次活做完了')); gone.append(n)
            for n in stale: ms.pop(n, None)
    for n in gone: mb._retired_decided(tk, n, T('临时成员，活做完了'), mb.revoke_scopes(tk, n)[1])
    try: tk._mod("projects").finish_retirements(tk)
    except Exception: mb.log.exception("project marked retirements failed")
    return gone

def migrate(tk):
    """第一次跑 4.0：在跑的定时任务各建一个成员（接着原来的“定时-编号”那件事，会话照原来的规矩）；
    有负责人的方案（team3.json 里带 lead 的）对应的事标成版本线。只新增成员文件和档案里的 line 键，旧版本读得回去。返回做了什么。"""
    d = mb.load(tk)
    if d.get("migrated"): return []
    did, made = [], []
    for sc in mb._sched(tk):
        if sc.get("member") or sc.get("status") not in ("active", "paused"): continue
        name = re.sub(r"[#\s]", "-", sc["ref"])[:20]   # 键照老样子（定时编号，# 换成 -）；名字从名字表里取
        if name in mb.table_of(d): continue
        try:
            with open(os.path.join(tk._mod("scheduler").DIR, str(sc["id"]), "scope.json"), encoding="utf-8") as f: sp = json.load(f)
        except Exception: sp = {}
        m, _ = mb.create(tk, {"template": "执行", "role": sc.get("role") or "", "agent": "claude", "model": sc.get("model") or "",
                              "effort": sc.get("effort") or "", "repo": sc["repo"], "project": sc["project"], "line": T('定时-{0}', sc['ref']), "parent": "主控",
                              "perms": {k: sp.get(k) or [] for k in ("read", "tools", "mcp", "devices", "actions")} | {"to": sp.get("to") or "主控"},
                              "approved": {"read": sp.get("read") or [], "mcp": sp.get("mcp") or [], "devices": sp.get("devices") or [], "actions": sp.get("actions") or [],
                                           "agent": "claude", "by": T('4.0 升级：原定时任务的范围')},
                              "session": "接着", "token": {}, "status": "active", "created": time.time(), "by": "升级", "legacy_schedule": sc["ref"],
                              "about": T('4.0 升级时按定时任务 {0}「{1}」建的', sc['ref'], sc['name'])}, mb.pick_name(tk) or name, auto=True, key=name)
        if not m: continue
        did.append(T('成员 {0}（{1}）', mb.display(m), sc['ref'])); made.append(m)
    with mb._lock(tk):
        d = mb.load(tk); d["migrated"] = time.time(); mb.save(tk, d)
    for m in made:
        try: mb.line_open(tk, m["repo"], m["line"], '常驻', m["name"], "", "升级")
        except Exception: pass
    try:
        with open(os.path.join(tk.ROOT, "state", "team3.json"), encoding="utf-8") as f: team = json.load(f)
    except Exception: team = {}
    for proj, plans in (team.get("plans") or {}).items():
        for pname, p in plans.items():
            if "lead" not in p or p.get("dropped") or p.get("closed"): continue
            ts = [x for x in tk.all_tasks() if x.get("project") == proj and x.get("plan") == pname]
            t = next((x for x in ts if x.get("lead")), None)
            if not t or not any(x["status"] in tk.ACTIVE + ("pending",) for x in ts): continue   # 做完的方案不开线：线的清单只列还在干的
            if not mb.line_get(tk, t["repo"], t.get("thing") or pname):
                mb.line_open(tk, t["repo"], t.get("thing") or pname, "版本", "", "", "升级"); did.append(T('版本线 {0}/{1}', proj, t.get('thing') or pname))
    if did: tk.decide(T('4.0 迁移'), why=T('；').join(did)[:500])
    return did

def _backup5(tk):
    """迁移前把成员、会话、团队状态备份到 state/backup-5.0/；已经有的不覆盖（重跑、回滚后再升都留着最早的原件）。"""
    import shutil
    bd = os.path.join(tk.ROOT, "state", mb.BACKUP5)
    os.makedirs(bd, exist_ok=True)
    for n in (os.path.basename(mb._p(tk)), "sessions.json", "team3.json"):
        src, dst = os.path.join(tk.ROOT, "state", n), os.path.join(bd, n)
        if os.path.isfile(src) and not os.path.exists(dst): shutil.copy2(src, dst)
    return bd

def _pm_leftovers(tk, proj):
    """项目经理会话留下的看板和交接（team3.json 里）：写进主负责人的档案，换人接手时不白丢。"""
    try:
        with open(os.path.join(tk.ROOT, "state", "team3.json"), encoding="utf-8") as f: st = json.load(f)
    except (OSError, ValueError): return ""
    out = []
    if (st.get("notes") or {}).get(proj): out.append(T('看板：{0}', st['notes'][proj]))
    for k, v in sorted((st.get("handoff") or {}).items()):
        if k.startswith(f"proj:{proj}:") and (v or "").strip(): out.append(T('交接：{0}', v.strip()[-700:]))
    return "\n".join(out)[-1500:]

def _projects5(tk):
    """项目全集：任务、定时、会话（proj:项目:…）、成员里出现过的。返回 {短名: 仓库}，没有仓库的拿不到。"""
    out = {}
    for t in tk.all_tasks():
        if t.get("project") and t.get("repo"): out.setdefault(t["project"], t["repo"])
    try:
        for sc in tk._mod("scheduler").all_():
            if sc.get("project") and sc.get("repo"): out.setdefault(sc["project"], sc["repo"])
    except Exception: pass
    for _, m in mb.rows(tk):
        if m.get("project") and m.get("repo"): out.setdefault(m["project"], m["repo"])
    try:
        with open(os.path.join(tk.ROOT, "state", "sessions.json"), encoding="utf-8") as f: ses = json.load(f)
    except (OSError, ValueError): ses = {}
    for k in ses:
        if k.startswith("proj:") and k.count(":") >= 2: out.setdefault(k.split(":")[1], "")
    return out

def migrate5(tk):
    """5.0：成员补介绍和目标；每个项目定一个主负责人（建 projects.json），其余成员的上级改成它；没挂成员的在途任务补上主负责人。
    先备份；可重复执行（做到一半被杀，再跑接着做）。项目经理会话在这里不动，由 S3 的删除逻辑处理，看板和交接写进主负责人的档案。返回做了什么。"""
    if mb.load(tk).get("migrated5"): return []
    did = []
    mb._backup5(tk)
    projs = mb._projects5(tk)
    # 1. 成员补字段
    with mb._lock(tk):
        d, ch = mb.load(tk), False
        for m in mb.table_of(d).values():
            if not (m.get("intro") or "").strip():
                m["intro"] = (m.get("about") or "").strip()[:200] or (T('负责{0}', m['line']) if m.get("line") else T('{0} 项目的成员', m.get('project'))); ch = True
            for k, v in (("goal", mb.GOAL_TODO), ("persona", ""), ("title", "")):
                if k not in m: m[k] = v; ch = True
        if ch: mb.save(tk, d)
    # 2. 每个项目定主负责人（projects.json 先写，再改成员：做到一半重跑得到同一个结果）
    plan = {}
    for proj, repo in sorted(projs.items()):
        if mb.container_of_name(tk, proj) != proj: continue   # 短名已经是别的条目的别名（合并做到一半）：不补条目，对齐会把它并完
        d = mb.load(tk)
        ms = [m for m in mb.table_of(d).values() if m.get("project") == proj and m.get("status") == "active"]
        repo = repo or next((m["repo"] for m in ms if m.get("repo")), "")
        if not repo: continue
        lead = mb.lead_of(tk, proj, repo)
        new = None
        if not lead:
            cands = [m for m in ms if (m.get("parent") or "").strip() in ("主控", "项目经理") and not m.get("legacy_schedule") and m.get("template") != "协调"
                     and not str(m.get("by") or "").startswith(("服务", "升级"))]   # 服务替某个版本的方案自动建的负责人只管那一条线，不升成项目主负责人（实例演练：它会挤掉主人自己建的成员）
            if len(cands) == 1: lead = cands[0]
            else:
                base = mb._auto_base(proj)[:17] + T('负责人')   # 键照老样子生成；名字从名字表里取
                name = next(n for n in (base, *(f"{base[:18]}{i}" for i in range(2, 99))) if n not in mb.table_of(d))
                new = {"template": "执行", "role": "", "agent": "claude", "model": "", "effort": "", "repo": repo, "project": proj, "line": "", "parent": mb.OWNER_PARENT,
                       "perms": None, "session": "接着", "token": {}, "status": "active", "created": time.time(), "by": T('升级（5.0）'), "title": T('项目负责人'),
                       "intro": T('{0} 项目的负责人，原来项目经理会话里的事由它接手', proj), "goal": T('把项目里的事安排下去，做完向主人汇报'), "persona": "", "about": T('{0} 项目的负责人', proj)}
                lead = new
        plan[proj] = (lead["name"] if "name" in lead else name, repo, new)
    with mb._plock(tk):
        p = mb.pload(tk)
        for proj, (name, repo, new) in plan.items():
            if not (p.get(proj) or {}).get("lead") or not mb.lead_of(tk, proj, repo): p[proj] = dict(p.get(proj) or {}, lead=name, repo=repo, by=T('升级（5.0）'), at=time.time())
            tm = tk._mod_team()   # 5.0 默认不设派活闸门；还有没做完的方案的项目照旧开着内置的，免得做到一半规矩变了
            if "workflow" not in p[proj] and any(not x.get("dropped") and tm.plan_open(tk, proj, n) for n, x in ((tm.load().get("plans") or {}).get(proj) or {}).items()):
                p[proj]["workflow"] = "内置"; did.append(T('项目 {0} 还有没做完的方案，派活闸门照旧开着（内置工作流）', proj))
        mb.psave(tk, p)
    for proj, (name, repo, new) in plan.items():
        if new and not mb.get(tk, name):   # 项目原来没人负责：建主负责人。projects.json 已经先写了它的键，做到一半被杀重跑还在
            m, _ = mb.create(tk, new, mb.pick_name(tk) or name, auto=True, key=name)
            if m: did.append(T('项目 {0} 建主负责人 {1}', proj, mb.display(m)))
    with mb.editing(tk) as (ms, d):
        for proj, (name, repo, new) in plan.items():
            lead = ms.get(name)
            if not lead: continue
            if lead.get("parent") != mb.OWNER_PARENT: lead["parent"] = mb.OWNER_PARENT; did.append(T('项目 {0} 的主负责人是 {1}', proj, mb.display(lead)))
            if lead.get("title") in ("", None): lead["title"] = T('项目负责人')
            left = mb._pm_leftovers(tk, proj)
            if left and not lead.get("inherited"): lead["inherited"] = left; did.append(T('{0} 的看板和交接写进了 {1} 的档案', proj, mb.display(lead)))
            for x in ms.values():
                if x.get("project") != proj or x["name"] == name or x.get("status") != "active": continue
                par = (x.get("parent") or "").strip()
                if par in mb.OLD_PARENTS or par == mb.OWNER_PARENT or (ms.get(par) or {}).get("status") != "active":
                    x["parent"] = name
    # 2b. 协调成员（原来的项目经理会话的触发器）：触发器改挂主负责人，协调成员退场（它没有工具，只是个投递口；会话本身由 S3 处理）
    sch, wh = tk._mod("scheduler"), tk._mod("webhook")
    coords = [m for _, m in mb.rows(tk) if m.get("template") == "协调" and m.get("status") == "active" and (plan.get(m.get("project")) or ("",))[0]]
    if coords:
        wl = wh.watches(tk.ROOT)
        for c in coords:
            lead = plan[c["project"]][0]
            for sc in sch.all_():
                if sc.get("member") == c["name"]: sch.patch(tk, sc["id"], member=lead)
            for w in wl:
                if w.get("member") == c["name"]: w["member"] = lead
            mb.patch(tk, c["name"], status="retired", retired=time.time(), retire_why=T('5.0：并入项目主负责人，触发器改挂它'))
            did.append(T('协调成员 {0} 的触发器改挂 {1}，它退场', mb.display(c), mb.name_of(tk, lead)))
        wh._save(tk.ROOT, wl)
    # 3. 没挂成员的在途任务补成员：老定时归它升级时建的成员，其余是项目主负责人。档案不在这里存：下次开工按成员现渲染
    leg = {m["legacy_schedule"]: m["name"] for _, m in mb.rows(tk) if m.get("legacy_schedule") and m.get("status") == "active"}
    n = 0
    for t in tk.all_tasks():
        if t.get("member") or t["status"] not in tk.ACTIVE + ("pending",): continue
        owner = leg.get(t.get("schedule") or "") or (plan.get(t.get("project")) or ("",))[0]
        if owner: tk.update(t["id"], _touch=False, member=owner); n += 1
    if n: did.append(T('{0} 个在途任务补上了成员', n))
    d = mb.load(tk); d["migrated5"] = time.time(); mb.save(tk, d)
    if did: tk.decide(T('5.0 迁移'), why=T('；').join(did)[:500])
    return did
