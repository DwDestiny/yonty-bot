"""members_set：members 拆出的成员属性、模型、角色、线和项目设定的修改入口部件。

Input:  mb 代理、tk、member set / model / project / line 命令参数与成员档案
Output: 属性与权限修改、模型与智能体切换、退场、线与项目设定命令；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的修改入口部件（members_set.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import os, time

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['_check_token', 'owner_direct', '_check_member_model', 'bind_line', 'agent_switch_note', 'set_model_owner', 'set_', 'retire', '_proj_of_req', 'set_lead', 'parent_shown', '_shown_misc', '_canon_misc', 'workflow_check', 'workflow_error', 'set_switches', 'pref_agent', 'path_text', 'project_text', 'project_command']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def _check_token(raw):
    out = {}
    for kv in mb._split(raw):
        k, _, v = kv.partition("=")
        if k not in mb.TOKEN_KEYS: raise ValueError(T('token 设置只认 {0}，写成 键=值', T('、').join(mb.TOKEN_KEYS)))
        try: out[k] = (v.lower() in ("1", "true", "是", "开")) if mb.TOKEN_KEYS[k] is bool else mb.TOKEN_KEYS[k](v)
        except ValueError: raise ValueError(T('{0} 的值 {1} 不对', k, v)) from None
        if k == "cache_ttl" and v not in ("5m", "1h"): raise ValueError(T('cache_ttl 只能是 5m 或 1h'))
        if k == "compact_window" and out[k] and out[k] < 100000: raise ValueError(T('compact_window 最小 100000（Claude Code 的下限）'))
    return out

def owner_direct(ctx):
    """这条 member 命令算不算主人本人在私聊这条链上定的：主控在主人私聊里当场办、且不是某个成员任务发来的。"""
    c = (ctx or {}).get("creator") or {}
    return bool(c.get("owner") and c.get("private") and not (ctx or {}).get("caller"))

def _check_member_model(tk, ag, model, ctx):
    """非 Claude 成员档案里的 model 只认三种合法来源；这里管命令入口，存量档案在开工收口那里再核。"""
    if ag == "claude": return True, "", False
    return tk.agents.check_member_model(tk._me(), ag, model, mb.owner_direct(ctx))

def bind_line(tk, m, line, kind, goal=""):
    if kind not in mb.KINDS: return False, T('线的类型只能是 版本 或 常驻')
    lead = mb.is_lead(tk, m)   # 主负责人管整个项目，可以开多条线；别的成员一个只管一条
    if m.get("line") and m["line"] != line and not lead: return False, T('{0} 已经负责“{1}”，一个成员只管一条线（主负责人例外）', mb.display(m), m['line'])
    s = mb.line_get(tk, m["repo"], line)
    if s and s["line"].get("member") and s["line"]["member"] != m["name"] and (mb.get(tk, s["line"]["member"]) or {}).get("status") == "active":
        return False, T('“{0}”已经由 {1} 负责', line, mb.name_of(tk, s['line']['member']))
    mb.line_open(tk, m["repo"], line, kind, m["name"], goal, m.get("by", ""))
    with mb.editing(tk) as (ms, d):
        if not (lead and ms[m["name"]].get("line")): ms[m["name"]]["line"] = line   # 主负责人的第一条线记作主线，后面的不覆盖
    return True, tk.tr("line.bound", kind=mb.kind_disp(tk, kind), line=line)

def agent_switch_note(tk, m, before):
    """成员的智能体换了（member --do set --agent、主人的 /model）：新会话看不到换之前的对话。给这个成员的留言箱写一条交接：
    几点起从哪家换成哪家、换之前的对话用 tasks.py history 查、最近几件任务的编号。留言在下一次开工的提示里带上（tasks_run.mail_prompt），带过一次就不再带。
    没换（前后是同一家）不写。同一次换（这个成员、这两家、这一刻）只放一条：几个请求并发改同一个成员时不会写重。返回留言编号，没写返回 0。"""
    after = m.get("agent") or "claude"
    if before == after: return 0
    recent = sorted((x for x in tk.all_tasks() if x.get("member") == m["name"] and not tk.is_need_root(x)), key=lambda x: x.get("created") or 0, reverse=True)[:5]   # 需求根只存需求、不干活：不当作它最近的活
    label = lambda n: getattr(tk.agents.AGENTS.get(n), "label", None) or ("Claude" if n == "claude" else str(n))
    text = tk.tr("member.switch_note", at=tk.tzfmt("%m-%d %H:%M"), old=label(before), new=label(after),
                 refs=T('、').join(tk.ref(x) for x in recent) or tk.tr("member.switch_note_none"))
    return mb.mail_add(tk, m["name"], tk.tr("member.switch_note_who"), text, idem=f"agent-switch:{before}>{after}:{m.get('updated') or time.time()}")   # 留言箱以成员的键为键，同一个 idem 只在这个成员的箱里比：不用再把键拼进去

def set_model_owner(tk, name, agent, model, effort=""):
    """主人亲手发的 /model <成员名> <智能体> <模型> [思考档]：服务直接改成员档案，不经过模型。
    这里才是按模型标价的付费或价格未知模型的合法来源；模型必须在当前清单（不能自动发现的：实例配置列得出的模型）里。"""
    m = mb.by_name(tk, name)
    if not m or m.get("status") != "active": return False, mb.missing(tk, name)
    ag = tk.agents.ALIAS.get((agent or "").lower())
    if not ag: return False, T('Agent 只能是 ') + mb.agent_names(tk)
    want = str(model or "").strip()
    ag, req_err = tk.agents.explicit_agent_error(tk._me(), ag, m.get("repo") or m.get("project"), model=want, defer_no_model=True)
    if req_err: return False, req_err
    if not want: return False, T('缺模型名')
    if ag == "claude":
        wm = want.lower()
        if wm not in tk.MODELS and not wm.startswith("claude-"): return False, T('Claude 的模型只能是 {0}，或 claude- 开头的完整名字', T('、').join(tk.MODELS))
        eff = (effort or m.get("effort") or "").strip()
        if eff and eff not in tk.EFFORTS: return False, T('思考档只能是：{0}', T('、').join(tk.EFFORTS))
        ch = {"agent": ag, "agent_req": ag, "model": wm, "effort": eff, "model_owner": True}
        label_after = f"Claude · {wm}" + (f" · {eff}" if eff else "")
    else:
        info = tk.agents.profile(tk._me(), ag, probe=False, assume_model=want)
        if not info.get("usable"): return False, tk.agents.refusal(info)
        rows = {x["id"]: x for x in tk.agents.legal_model_rows(info)}
        if want not in rows:
            choices = T('、').join(list(rows)[:5]) or T('没有可选项')
            return False, T('{0} 不在 {1} 的当前合法模型里；可选：{2}', want, info['label'], choices)
        eff = (effort or "").strip()
        if eff and info.get("efforts") and eff not in info["efforts"]: return False, T('思考档只能是：{0}', T('、').join(info['efforts']))
        if not eff:
            old = str(m.get("effort") or "")
            eff = old if ag == (m.get("agent") or "claude") and old in (info.get("efforts") or []) else str(info.get("effort") or "")
        ch = {"agent": ag, "agent_req": ag, "model": want, "effort": eff, "model_owner": True}
        if why := mb._rules_refusal(tk, ag, dict(m, **ch)): return False, why   # 按改完后的那份档案核对：装不下就不换，回了“定下了”它下一轮也开不了工
        label_after = f"{info['label']} · {want}" + (f" · {eff}" if eff else "")
    cur, was = mb.patch_agent(tk, m["name"], **ch, updated=time.time())
    if not cur or cur.get("status") != "active": return False, mb.missing(tk, name)
    tk.decide(T('主人定成员模型'), member=m["name"], agent=ag, model=want, by=T('主人斜杠命令'))
    mb.agent_switch_note(tk, cur, was)
    return True, T('成员 {0} 定下了 {1}。这条是主人本人发的斜杠命令，服务直接改了档案。', mb.display(cur), label_after)

def set_(tk, req, ctx):
    name = (req.get("name") or "").strip()
    m = mb.by_name(tk, name)
    if not m or m.get("status") != "active": return False, mb.missing(tk, name)
    if ctx.get("project") and m.get("project") != ctx["project"]: return False, T('{0} 不是 {1} 的成员', mb.display(m), ctx['project'])
    caller = (ctx.get("caller") or "").strip()
    cm = mb.get(tk, caller) if caller else None
    self_narrow = bool(caller and caller == m["name"])
    if caller and not self_narrow and not (mb.can_lead(tk, cm) and mb.in_scope(tk, caller, m["name"])): return False, T('{0} 不是你的下级（只能改自己建的下级和它们的下级）', mb.display(m))
    ch, notes = {}, []
    if req.get("agent"):
        ag = tk.agents.ALIAS.get(req["agent"].lower())
        if not ag: return False, T('Agent 只能是 ') + mb.agent_names(tk)
        ag, req_err = tk.agents.explicit_agent_error(tk._me(), ag, m.get("repo") or m.get("project"), model=req.get("model") or "", defer_no_model=True)
        if req_err: return False, req_err
        ch["agent"] = ag; ch["agent_req"] = ag
        if ag != "claude" and not req.get("model") and ((m.get("model") or "") in tk.MODELS or (m.get("model") or "").startswith("claude-")): ch["model"] = ""
        if ag in mb.VENDOR and not mb._empty(m.get("approved") or {}): notes.append(tk.tr("members.agent_switch.perms_kept", vendor=mb.VENDOR[ag]))
    eff_ag = ch.get("agent") or m.get("agent") or "claude"
    owner_choice = False
    if req.get("model") or ch.get("agent"):   # 只有换家/写模型时过可用性和模型闸门：改简介这类不相关字段不因这家后来坏掉被卡住
        ok, msg, owner_choice = mb._check_member_model(tk, eff_ag, req.get("model") or "", ctx)
        if not ok: return False, msg
    for k in ("model", "effort"):
        if req.get(k): ch[k] = (req[k].lower() if eff_ag == "claude" else req[k].strip()) if k == "model" else req[k]
    if req.get("model") or ch.get("agent"): ch["model_owner"] = bool(owner_choice and req.get("model"))
    if req.get("session"):
        sess_in = mb.canon_input(tk, "session", req["session"])
        if sess_in: req = dict(req, session=sess_in)
        if req["session"] not in mb.SESSIONS: return False, T('会话只能是 接着 或 新开')
        ch["session"] = req["session"]
    if req.get("token"):
        try: ch["token"] = dict(m.get("token") or {}, **mb._check_token(req["token"]))
        except ValueError as e: return False, str(e)
    cloud, err = mb._cloud_of(tk, req, ch.get("agent") or m.get("agent") or "claude", ctx, m.get("cloud"))
    if err: return False, err
    if cloud is not None: ch["cloud"] = cloud
    try: perms = mb._perms_of(tk, req, m.get("template") or "执行")
    except ValueError as e: return False, str(e)
    selfwiden = None
    if perms is not None:
        old = m.get("perms") or {}
        perms = {k: (perms[k] if mb._perm_given(req, k) else old.get(k, perms[k])) for k in perms}
        if self_narrow:
            extra = set(req) - {"do", "name", "why", "read", "tools", "mcp", "devices", "actions", "to"}
            if extra or mb._perm_given(req, "to"):
                return False, tk.tr("members.perm.self_narrow_only")
            base = mb._self_base_perms(tk, m)
            if not mb._narrowed_perms(tk, base, perms):
                selfwiden = mb._widen_additions(tk, m, base, perms)
                if not selfwiden: return False, tk.tr("members.perm.self_narrow_only")
                if bad := mb.never(tk, {"read": selfwiden.get("read") or []}): return False, T('；').join(bad)
                if why := mb.acp_shell_refusal(tk, eff_ag, perms): return False, why   # 按成员最后想要的那一份核：拆开只核收窄后的会把不能执行的加宽收进来
                if why := mb.shell_qualifier_refusal(tk, eff_ag, perms): return False, why
                perms = mb._without_widening(perms, selfwiden)   # 没批之前只把收窄部分落档案；加宽项留在审批里
        elif cm:
            perms, err = mb._cap_perms(tk, cm, perms, m.get("template") or "执行")
            if err: return False, err
        ch["perms"] = perms
        # 把范围改小就是收回：批过、新范围里不再要的项目外权限跟着作废（以后再要得重新批），档案里不留“批过却没生效”的项
        was, keep = mb.approved(tk, m), mb._wanted_approved(tk, dict(m, perms=perms))
        if any((was.get(k) or []) != keep[k] for k in mb.APPROVED_PERM_KINDS): ch["approved"] = keep
    elif self_narrow:
        return False, tk.tr("members.perm.self_narrow_only")
    for k, key, lim in (("intro", "intro", 200), ("about", "intro", 200), ("objective", "goal", 300), ("persona", "persona", 500), ("title", "title", 20)):
        if req.get(k) and (k != "about" or not req.get("intro")): ch[key] = req[k].strip()[:lim]
    if "intro" in ch: ch["about"] = ch["intro"]
    if err := mb._feishu_app_change(tk, req, m, ctx, ch): return False, err
    if req.get("parent"):
        par, err = mb._check_parent(tk, req["parent"].strip(), m.get("project"), m["name"])
        if err: return False, err
        if mb.is_lead(tk, m) and par != mb.OWNER_PARENT: return False, T('{0} 是主负责人，上级只能是{1}（换负责人用 project --do set）', mb.display(m), mb.OWNER_PARENT)
        if caller and not mb.in_scope(tk, caller, par, self_ok=True): return False, T('新上级 {0} 不在你的团队里（只能是你自己或你的下级）', mb.name_of(tk, par))
        if par != mb.parent_of(tk, m):
            err = mb.guard(tk, par, move=m["name"])
            if err: return False, err
        ch["parent"] = par
    if not ch: return False, T('没写要改什么')
    eff_ag = ch.get("agent") or m.get("agent") or "claude"
    if ("perms" in ch or ch.get("agent")) and (why := mb.acp_shell_refusal(tk, eff_ag, ch.get("perms", m.get("perms")))): return False, why   # 改范围或换家当场拒，不等到派活才失败（P1b fixagy）
    if ("perms" in ch or ch.get("agent")) and (why := mb.shell_qualifier_refusal(tk, eff_ag, ch.get("perms", m.get("perms")))): return False, why   # 换到不能执行带限定 shell 的家也一样当场拒
    if eff_ag != "claude" and (why := mb._rules_refusal(tk, eff_ag, dict(m, **ch))): return False, why   # 按改完后的那份档案核对（同一条命令里新写的设定也算）：装不下就整条拒绝，什么都不改
    cur, was = mb.patch_agent(tk, m["name"], **ch, updated=time.time())   # 换之前是哪家以锁里读到的为准（并发时调用方读到的可能是旧的）
    m = cur or m
    tk.decide(T('改成员'), member=m["name"], fields=",".join(ch), by=ctx.get("by", ""))
    mb.agent_switch_note(tk, m, was)
    if "perms" in ch:
        msg = tk.tr("members.set.done", name=mb.display(m), fields=T('、').join(ch))
        live = [k for k in mb.LIVE_SCOPE_KEYS if req.get(k)]
        fixed = [k for k in mb.FIXED_SCOPE_KEYS if req.get(k)]
        if live: msg += tk.tr("members.perm.live_now", live=T('、').join(tk.plabel("sched_field", k) for k in live))
        if fixed: msg += mb.fixed_next_note(tk, m["name"], fixed)
    else:
        msg = tk.tr("members.set.done_next", name=mb.display(m), fields=T('、').join(ch))
    if "perms" in ch:   # 只换智能体不重新申请（P1b MR5）：已批的、待批的权限都跟成员走，换 harness 不作废也不重发
        if selfwiden:
            st, pm, aid, pid, created = mb.widen_request(tk, m, selfwiden, req.get("why") or "", ctx.get("by", ""), ctx.get("task"), ctx.get("notify"))
            msg += pm
        else:
            st, pm = mb.request(tk, m, m.get("perms") or {}, req.get("why") or "", ctx.get("by", ""), ctx.get("notify"))
            msg += T('权限：{0}。', pm)
    return True, msg + "".join(T('（{0}。）', x) for x in notes)

def retire(tk, name, ctx, why=""):
    m = mb.by_name(tk, name)
    if not m or m.get("status") != "active": return False, mb.missing(tk, name)
    name = m["name"]
    if ctx.get("project") and m.get("project") != ctx["project"]: return False, T('{0} 不是 {1} 的成员', mb.display(m), ctx['project'])
    caller = (ctx.get("caller") or "").strip()
    if caller and not (mb.can_lead(tk, mb.get(tk, caller)) and mb.in_scope(tk, caller, name)): return False, T('{0} 不是你的下级（只能让自己建的下级和它们的下级退场）', mb.display(m))
    if mb.is_lead(tk, m): return False, T('{0} 是项目 {1} 的主负责人，先用 tasks.py project --do set 换一个主负责人再退场', mb.display(m), m.get('project'))
    busy = [x for x in tk.all_tasks() if x["status"] in tk.ACTIVE + ("pending",)
            and (x.get("member") == name or (m.get("legacy_schedule") and x.get("schedule") == m["legacy_schedule"]))]
    if busy: return False, T('{0} 还有没收的任务：{1}。先收掉再退场', mb.display(m), T('、').join(tk.ref(x) for x in busy))
    mb.patch(tk, name, status="retired", retired=time.time(), retire_why=why[:200])
    left = mb.revoke_scopes(tk, name)[1]
    mb.stop_triggers(tk, name)
    mb._retired_decided(tk, name, why[:200], left)
    return True, tk.tr("member.retired", name=mb.display(m))

def _proj_of_req(tk, v):
    """--project 写短名或仓库路径，返回 (短名, 仓库路径或空, 错误)。"""
    v = (v or "").strip()
    if not v: return "", "", T('要写 --project 项目短名（新仓库写路径）')
    if "/" in v or v.startswith("~"):
        repo, err = tk.check_repo(v)
        if err: return "", "", T('仓库不对：{0}', err)
        return mb.proj_of(tk, repo), repo, ""
    if v not in mb.all_projects(tk): return "", "", T('没有项目 {0}，有：{1}；新仓库写路径', v, T('、').join(mb.all_projects(tk)) or T('没有'))
    return v, mb.repo_of_project(tk, v), ""

def set_lead(tk, proj, repo, m, by=""):
    """指定项目主负责人：它的上级是主人；项目里原来挂在旧负责人（或写着旧值、主人）下的在岗成员都转到它下面。返回说明。"""
    with mb.editing(tk) as (ms, d):
        old = (mb.pload(tk).get(proj) or {}).get("lead", "")
        moved = []
        for x in ms.values():
            if x.get("project") != proj or x["name"] == m["name"] or x.get("status") != "active": continue
            p = (x.get("parent") or "").strip()
            if p in (old, mb.OWNER_PARENT) or p in mb.OLD_PARENTS or not (ms.get(p) or {}).get("status") == "active":
                x["parent"] = m["name"]; moved.append(x["name"])
        ms[m["name"]]["parent"] = mb.OWNER_PARENT
    with mb._plock(tk):
        p = mb.pload(tk); cur = p.get(proj) or {}
        repos = mb.entry_repos(cur)
        p[proj] = dict(cur, lead=m["name"], repo=(repos[0] if repos else m["repo"]), by=by, at=time.time()); mb.psave(tk, p)
    tk.decide(T('指定主负责人'), project=proj, member=m["name"], was=old, by=by)
    return T('项目 {0} 的主负责人是 {1} 了', proj, mb.display(m)) + (T('（原来是 {0}）', mb.name_of(tk, old)) if old and old != m["name"] else "") + (T('；{0} 转到它下面', mb._join(tk, (mb.name_of(tk, x) for x in moved))) if moved else "") + T('。')

def parent_shown(tk, m):
    """成员的上级给人看：是机器词（主人）按实例语言译（deliver_target 词表），成员名原样。存盘一个字不动。"""
    p = mb.parent_of(tk, m)
    if p == mb.OWNER_PARENT: return tk.i18n.label("deliver_target", "owner", tk.LANG)
    return mb.name_of(tk, p)

def _shown_misc(tk, v):
    """存盘的中文取值机器词（无/默认/内置/版本负责人）按实例语言显示；认不出的原样。只在英文实例译。"""
    if tk.LANG != 'en' or not isinstance(v, str): return v
    ident = tk.i18n.canon("value_misc", v.strip())
    return tk.i18n.label("value_misc", ident, 'en') if ident else v

def _canon_misc(tk, v):
    """无/默认/内置/版本负责人 这类取值：英文写法（none/default/builtin/release-owner）归一成中文存盘词；认不出原样返回。"""
    if v in ("无", "默认", "内置"): return v
    ident = tk.i18n.canon("value_misc", (v or "").strip()) if isinstance(v, str) else None
    return tk.i18n.label("value_misc", ident, "zh") if ident else v

def workflow_check(tk, v):
    """自定义工作流保存前能不能用。返回（存下的真实路径，错误文字）；内置、无、默认不是路径，不查。"""
    try: v = mb.wfpath.workflow_text(v)
    except mb.wfpath.ShapeError as x: return "", str(x)
    v = mb._canon_misc(tk, v)
    if v in ("", "无", "默认", "内置", "版本负责人"): return "", ""
    rp = mb.wfpath.resolved_path(v, tk.ROOT)   # 只在主人保存时解析一次：软链接的正常写法落成真实路径，运行时照旧逐级不跟软链接
    return mb.wfpath.validate(rp or v, tk.ROOT, tk.CFG)

def workflow_error(tk, v):
    """自定义工作流路径的错误文字；能用是空串。相对路径按实例目录解释。"""
    return mb.workflow_check(tk, v)[1]

def set_switches(tk, proj, sw, by=""):
    """项目的开关（projects.json）：workflow 写了才给这个项目设派活闸门（内置 或工作流的路径；写 无 是明确不要闸门，空、默认是回到实例缺省）；accept_agent 验收用哪个 Agent（不写是 claude；没有声明 no_tools 的不派也不回落，验收记“未做”；有 no_tools、只缺结构化输出入口的才回退 Claude 并在任务事件里写明）。"""
    if pj_bad := mb.projects_file_error(tk): return False, T('projects.json {0}，没法判断项目开关，没改。主人在终端修好它。', pj_bad)
    bad = [k for k, v in sw.items() if k.endswith("_agent") and v not in mb.CLEAR_WORDS_PROTOCOL_ALIASES and v not in tk.agents.AGENTS]
    if bad: return False, T('{0} 只能是 {1}，没改。', bad[0], T('、').join(tk.agents.AGENTS))
    for k, v in sw.items():
        if k.endswith("_agent") and v not in mb.CLEAR_WORDS_PROTOCOL_ALIASES:
            repo = mb.repo_of_project(tk, proj) or (mb.lead_of(tk, proj) or {}).get("repo") or ""
            canon, req_err = tk.agents.explicit_agent_error(tk._me(), v, repo or proj)
            if req_err: return False, req_err
            sw[k] = canon
    wf_real = ""
    if "workflow" in sw:
        wf_real, err = mb.workflow_check(tk, sw["workflow"])
        if err: return False, T('workflow {0}，没改。', err)
    with mb._plock(tk):
        p = mb.pload(tk); e = dict(p.get(proj) or {})
        for k, v in sw.items():
            v = mb._canon_misc(tk, str(v or "").strip())   # 英文写法（none/default/builtin）归一成中文存盘词
            if k == "workflow":
                if v in ("", "默认"): e.pop(k, None)
                elif v in ("无", "内置", "版本负责人"): e[k] = v
                else: e[k] = wf_real   # 保存前就定死：逐级打开确认过的绝对路径；之后哪一级被换成软链接，运行时当场拒绝
            elif v in mb.CLEAR_WORDS_PROTOCOL_ALIASES: e.pop(k, None)
            else: e[k] = v
        p[proj] = e; mb.psave(tk, p)
    tk.decide(T('项目开关'), project=proj, by=by, **{k: v for k, v in sw.items()})
    msg = T('项目 {0} 的开关：', proj) + T('、').join(f"{k}={mb._shown_misc(tk, v or '默认')}" for k, v in sw.items()) + T('。')
    if wf_real and "workflow" in sw and os.path.normpath(mb.wfpath.absolute(sw["workflow"], tk.ROOT)) != wf_real:
        msg += T('已按真实路径保存：{0}。', wf_real)
    return True, msg

def pref_agent(tk, project, key):
    """项目指定的 Agent（accept_agent：独立验收用哪个）；没指定读 config tasks.<key>，再没有是 claude。写过的原样返回，不能用由调用方拒绝。"""
    v = (mb.pload(tk).get(project) or {}).get(key) or tk.T.get(key)
    if not v: return "claude"
    return tk.agents.ALIAS.get(str(v).lower(), str(v))

def path_text(tk, path):
    """给人看的仓库路径：私密路径不原文外露，其余照 present 的统一短写。"""
    return tk.tr("path.private") if path and tk.named_private(path) else tk.present.short_path(path)

def project_text(tk, proj):
    e, lead = mb.pload(tk).get(proj) or {}, mb.lead_of(tk, proj)
    ms = mb.live_in_container(tk, proj)
    if not lead: return tk.tr("projects.line.no_lead", project=proj, count=len(ms))
    repos = mb.repos_of_project(tk, proj) or ([lead.get("repo")] if lead.get("repo") else [])
    shown = tk.tr("misc.join").join(mb.path_text(tk, r) for r in repos)
    return tk.tr("projects.line", project=proj, lead=mb.display(lead), count=len(ms), repos=shown,
                 title=tk.tr("projects.title_suffix", title=mb.title_text(lead)) if mb.title_text(lead) else "",
                 workflow=tk.tr("projects.workflow_suffix", workflow=mb._shown_misc(tk, e["workflow"])) if e.get("workflow") else "")

def project_command(tk, req, ctx):
    do = req.get("do") or "list"
    try: tk._mod("projects").align(tk, {"notify": ctx.get("notify"), "binding_update": ctx.get("binding_update")})
    except Exception: mb.log.exception("projects align failed")
    if do in ("merge", "move-repo", "withdraw", "split"):
        if not ctx.get("write") or ctx.get("caller"): return False, tk.tr("project.owner_only")
        return tk._mod("projects").command(tk, req, ctx)
    if do == "list":
        if bad := mb.projects_file_problem(tk): return False, bad
        return True, "\n".join(f"- {mb.project_text(tk, p)}" for p in mb.display_projects(tk) if not ctx.get("project") or p == ctx["project"]) or T('还没有项目。')
    if do == "show":
        proj, repo, err = mb._proj_of_req(tk, req.get("project") or ctx.get("project") or "")
        if err: return False, err
        ms = sorted(mb.live_in_container(tk, proj), key=lambda m: (not mb.is_lead(tk, m), mb.display(m)))
        return True, mb.project_text(tk, proj) + "".join(T('\n  - {0}（上级 {1}）：{2}', mb.display(m), mb.parent_shown(tk, m), m.get('intro') or m.get('about') or '') for m in ms)
    if do != "set": return False, T('--do 只能是 set、list、show、merge、move-repo、withdraw、split')
    if not ctx.get("write") or ctx.get("caller"): return False, T('指定主负责人和项目的开关只在主人私聊这条链上做（主控那一轮）')
    raw_project = str(req.get("project") or "").strip()
    alias_owner = mb._projects_cached(tk)[2].get(raw_project, "")
    if raw_project and not raw_project.startswith(("/", "~")) and alias_owner and raw_project not in mb.pload(tk):
        return False, tk.tr("project.cmd.alias_in_use", name=raw_project, project=alias_owner)
    proj, repo, err = mb._proj_of_req(tk, req.get("project") or ctx.get("project") or "")
    if err: return False, err
    if ctx.get("project") and proj != ctx["project"]: return False, T('只管自己项目（{0}）', ctx['project'])
    sw = {k: (req.get(a) or "").strip() for k, a in (("workflow", "workflow"), ("accept_agent", "accept-agent")) if a in req}
    if sw and not req.get("member"):   # 只改项目的开关
        if not mb.lead_of(tk, proj, repo): return False, mb.lead_gate(tk, repo or "", proj)
        return mb.set_switches(tk, proj, sw, ctx.get("by", ""))
    m = mb.by_name(tk, req.get("member"))
    if not m or m.get("status") != "active": return False, mb.missing(tk, req.get("member")) + T('。先 member --do add 建一个')
    if m.get("project") != proj and not (repo and mb._rp(m["repo"]) == mb._rp(repo)): return False, T('{0} 是 {1} 的成员，不是 {2} 的', mb.display(m), m.get('project'), proj)
    if sw:
        ok, msg = mb.set_switches(tk, proj, sw, ctx.get("by", ""))
        if not ok: return False, msg
    msg = mb.set_lead(tk, m.get("project") or proj, repo or m["repo"], m, ctx.get("by", ""))
    return True, msg + (" " + mb.set_switches(tk, proj, sw, ctx.get("by", ""))[1] if sw else "")
