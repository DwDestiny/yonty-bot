"""members_cli：members 拆出的成员命令行/管理查询、触发器和产品说明部件。

Input:  mb 代理、tk、member/line/trigger 命令参数、定时与外部事件记录、docs-agent 说明
Output: command 入口、触发器增删与开工、产品说明主题与读取；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的命令行部件（members_cli.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import os, re

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['_sched', 'spec_version', '_session_text', '_match_text', '_one_line', 'trigger_add', 'stop_triggers', 'FireRefusal', 'agent_block', 'fire_refused', 'fire', 'command', 'docs_dir', 'recipe_name', 'recipe_topics', 'topics', 'topic_names', 'docs']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def _sched(tk):
    """全部定时任务，每条带上它挂在哪个成员（4.0 新挂的认记录里的 member；升级时从定时任务变来的成员认 legacy_schedule，原记录不改）。"""
    try: scs = tk._mod("scheduler").all_()
    except Exception: return []
    leg = {m["legacy_schedule"]: m["name"] for _, m in mb.rows(tk) if m.get("legacy_schedule")}
    return [dict(sc, member=sc.get("member") or leg.get(sc.get("ref")) or "",
                 session=sc.get("session") or ("接着" if not sc.get("member") and sc.get("ref") in leg else "")) for sc in scs]

def spec_version(tk, spec):
    """键控内容的一小段版本指纹：list 用它区分已生效版和待批版，不展示密钥或长篇任务书。"""
    return tk._mod("perms").content_fp(spec or {})[:8]

def _session_text(tk, member, sess):
    """会话方式写成主人听得懂的话。"""
    return tk.tr("trigger.session.continue", member=member) if sess == "接着" else tk.tr("trigger.session.new")

def _match_text(tk, match):
    return tk.tr("trigger.match.contains", match=match) if match else tk.tr("trigger.match.any")

def _one_line(text, limit=80):
    """任务内容在清单里只留第一行，太长截断。"""
    s = " ".join((text or "").strip().split())
    return s if len(s) <= limit else s[:limit - 1] + "…"

def trigger_add(tk, req, ctx, creator):
    """给成员挂触发器：--when 是定时，--source 是外部事件。会话方式：接着（进成员的长期会话）或新开（每次一个新会话）。"""
    m = mb.by_name(tk, req.get("member"))
    if not m or m.get("status") != "active": return False, mb.missing(tk, req.get("member"))
    if ctx.get("project") and m.get("project") != ctx["project"]: return False, T('{0} 不是 {1} 的成员', mb.display(m), ctx['project'])
    caller = (ctx.get("caller") or "").strip()
    to_member = ""
    if caller:   # 成员挂的触发器：只挂给自己和下级；结果只能发给自己或自己的上级（不绕过“下级的汇报只到上级”）
        if not mb.in_scope(tk, caller, m["name"], self_ok=True): return False, T('{0} 不是你的下级：触发器只能挂给你自己或你的下级', mb.display(m))
        want = (req.get("to") or "").strip()
        ups, x = [caller], mb.get(tk, caller)
        while x and mb.parent_of(tk, x) != mb.OWNER_PARENT and mb.parent_of(tk, x) not in ups: ups.append(mb.parent_of(tk, x)); x = mb.get(tk, ups[-1])
        top = [mb.OWNER_PARENT] if mb.parent_of(tk, mb.get(tk, caller)) == mb.OWNER_PARENT else []
        to = mb.resolve(tk, want) or "" if want and want != mb.OWNER_PARENT else want   # --to 写的是名字：换成键再比（记录里记键）
        if want and to not in ups + top:
            return False, T('成员挂的触发器，结果只能发给你自己或你的上级（{0}），不能发给 {1}', mb._join(tk, [mb.name_of(tk, u) for u in ups[1:]] + top) or '没有', want)
        dest = want or (mb.effective(tk, m).get("to") or "主控")
        if dest == mb.OWNER_PARENT and mb.parent_of(tk, m) != mb.OWNER_PARENT: return False, T('{0} 是下级，结果不能直接发给{1}：下级的汇报只到它的上级（--to 写你自己或你的上级）', mb.display(m), mb.OWNER_PARENT)
        to_member = to if to in ups else ""
        req = dict(req, to=mb.OWNER_PARENT if want == mb.OWNER_PARENT else "")   # 投递目标认不了成员名：先走成员自己的 to，目标成员记在记录里等回程接
    sess = req.get("session") or ("接着" if m.get("session") == "接着" else "新开")
    if sess not in mb.SESSIONS: return False, T('会话只能是 接着 或 新开')
    if bool(req.get("when")) == bool(req.get("source")): return False, T('写 --when（定时）或 --source（外部事件），二选一')
    key = str(req.get("key") or "")
    if "key" in req and (e := tk.ops.key_error(key)): return False, e
    brief = (req.get("text") or "").strip()
    if req.get("when") and not brief: return False, T('任务书是空的：每次来了要它做什么，从标准输入交')
    if m.get("template") != "协调" and m.get("perms") is None:   # 触发器自己跑，没人盯着：成员从此带范围跑（默认只到项目）
        m = mb.patch(tk, m["name"], perms=mb._perms_of(tk, {"to": req.get("to") or "主控"}, m.get("template") or "执行")) or m
    if req.get("source"):
        wh = tk._mod("webhook")
        srcs = (wh.conf(tk.CFG, tk.ROOT).get("sources") or {})
        if req["source"] not in srcs: return False, T('没有来源 {0}：config.json 的 webhook.sources 里有：{1}', req['source'], T('、').join(srcs) or T('（还没配）'))
        if m.get("template") == "评审":
            kind = srcs[req["source"]].get("kind") or ""
            platform = tk.platforms.get(kind) if tk.platforms and kind in tk.platforms.PLATFORMS else None
            if not platform or not platform.caps.review_events: return False, T('评审成员只接 GitHub 的来源（来源的 kind 写 github）：它按合并请求事件的形状挑要评的')
        cr = dict(creator or {})
        if cr.get("origin") is not None: cr["origin"] = dict(tk.origin_place(cr.get("origin")))
        if caller: cr.update(owner=False, private=False, name=mb.name_of(tk, caller), member=mb.ref_key(tk, caller))   # 成员自己挂的：创建者记成员，触发出来的活不按主人链免批
        kw = dict(member=m["name"], session=sess, creator=cr,
                  origin=dict(tk.origin_place(dict(tk.owner_home(), **(creator.get("origin") or {})))))   # 缺省形状只有 owner_home 一份；落盘那一刻补齐
        if key:
            spec = {"kind": "source", "member": m["name"], "project": m.get("project") or "w", "source": req["source"],
                    "match": req.get("match") or "", "note": brief[:500], "session": sess}
            w, changed = wh.add(tk.ROOT, m.get("project") or "w", req["source"], 0, req.get("match") or "", brief[:500], ctx.get("by", ""),
                                key=key, key_spec=spec, **kw)
            ctx["_receipt"] = {"ref": w["ref"], "changed": changed, "status": w.get("status")}
        else:
            w = wh.add(tk.ROOT, m.get("project") or "w", req["source"], 0, req.get("match") or "", brief[:500], ctx.get("by", ""), **kw)
        tk.decide(T('挂触发器'), member=m["name"], ref=w["ref"], via=T('外部事件'), **({"key": key, "changed": changed} if key else {}))
        return True, tk.tr("trigger.source.added", ref=w["ref"], source=req["source"],
                           match=mb._match_text(tk, req.get("match") or ""), member=mb.display(m), brief=mb._one_line(req.get("text") or ""),
                           status=tk.present.status_word("trigger", w.get("status"), tk.LANG),
                           session_text=mb._session_text(tk, mb.display(m), sess))
    sch = tk._mod("scheduler")
    e = mb.effective(tk, m)
    to_ref = mb.ref_text(tk, req.get("to") or e.get("to") or "主控")   # 存下来的引用：成员写键（“成员 键”），给人看的那句另写名字
    f = {"仓库": m["repo"], "时间表": req["when"], "名字": req.get("name") or T('{0}·定时', mb.display(m)), "标题": req.get("title") or req.get("name") or T('{0} 定时', mb.display(m)),
         "任务书": brief, "角色": m.get("role") or "", "模型": m.get("model") or "", "思考": m.get("effort") or "", "验证": req.get("verify") or "",
         "发给": to_ref, "范围-读": mb._pc().join_paths(e["read"]), "范围-工具": " ".join(e["tools"]), "范围-MCP": " ".join(e["mcp"]),
         "范围-设备": " ".join(e["devices"]), "范围-动作": " ".join(e["actions"]), "探针": req.get("probe") or "", "探针频率": req.get("probe-every") or ""}
    made = []
    # 项目外的部分主人已经批过（成员权限）：按主人给的身份建，不再走同事那套“定时任务要批”
    F = {x: tk.plabel("sched_field", x, "zh") for x in ("name", "title", "brief", "role", "model", "effort", "verify", "to", "read", "tools", "mcp", "devices", "actions", "probe", "probe_every")}
    spec = {"kind": "schedule", "member": m["name"], "session": sess, "repo": m["repo"], "when": req["when"], "name": f[F["name"]], "title": f[F["title"]],
            "brief": brief, "role": f[F["role"]], "model": f[F["model"]], "effort": f[F["effort"]], "verify": tk.norm_verify(f[F["verify"]]), "to": to_ref,
            "read": sorted(mb._pc().split_paths(f[F["read"]], mb._split)), "tools": sorted(mb._split_tools(f[F["tools"]])), "mcp": sorted((f[F["mcp"]] or "").split()),
            "devices": sorted((f[F["devices"]] or "").split()), "actions": sorted((f[F["actions"]] or "").split()),
            "probe": f[F["probe"]], "probe_every": f[F["probe_every"]], "probe_sig": sch.probe_sig(f[F["probe"]], m["repo"])}
    outcome = {} if key else None
    P = tk._mod("perms")

    def issue_perm(ref, cand, fields):
        sep = "、" if tk.LANG == "zh" else ", "
        none = tk.tr("common.none")
        lines = [tk.tr("trigger.perm.intro", ref=ref, member=mb.display(m), stable_key=key),
                 tk.tr("trigger.perm.sensitive", fields=sep.join(fields)),
                 tk.tr("trigger.perm.old_live"),
                 tk.tr("trigger.perm.when", when=req["when"]), tk.tr("trigger.perm.brief", brief=brief[:1200]),
                 tk.tr("trigger.perm.verify", verify=tk.norm_verify(f[F['verify']]) or none), tk.tr("trigger.perm.probe", probe=f[F['probe']] or none),
                 tk.tr("trigger.perm.read", items=sep.join(mb.path_text(tk, x) for x in (spec.get("read") or []))), tk.tr("trigger.perm.tools", items=sep.join(spec.get("tools") or [])),
                 tk.tr("trigger.perm.mcp", items=sep.join(spec.get("mcp") or [])), tk.tr("trigger.perm.devices", items=sep.join(spec.get("devices") or [])), tk.tr("trigger.perm.actions", items=sep.join(spec.get("actions") or []))]
        exspec = sch.keyed_exec_spec(ref, key, spec)
        ex = {"type": "schedupd", "ref": ref, "spec": exspec}
        if caller and isinstance(cand, dict):
            cand.update(creator=dict(creator, owner=False, private=False, name=caller, member=caller), to_member=to_member)
        gen = int((cand or {}).get("generation") or 0) if isinstance(cand, dict) else 0
        _, pid = P.ask_keyed(tk, tk.plabel("perm", "config", "zh"), tk.tr("trigger.perm.title", by=ctx.get("by") or tk.plabel("layer", "ctrl", "zh"), ref=ref), lines,
                             ex, ref, key, spec, subject=tk.plabel("layer", "ctrl", "zh"), by=ctx.get("by") or "", _in_lock=True, gen=gen)
        rq = P.get(tk, pid) or {}
        return {"pid": pid, "fp": P.spec_fp(ex), "gen": int(rq.get("gen") or gen or 0)}

    def withdraw_pending(ref0):
        if ref0: P.supersede_keyed(tk, "schedupd", ref0, key, _in_lock=True)

    ok, msg = sch.create(tk, {k: v for k, v in f.items() if v != ""}, dict(creator, owner=True, private=True), made,
                         key=key, key_member=m["name"], key_session=sess, key_spec=spec, outcome=outcome,
                         keyed_perm=issue_perm if key else None, keyed_withdraw=withdraw_pending if key else None)
    if not ok: return False, msg
    sc = made[-1]
    ref = (outcome or {}).get("ref") or sc["ref"]
    if key:
        ctx["_receipt"] = {"ref": ref, "changed": outcome.get("changed") or "created", "status": outcome.get("status") or sc.get("status")}
        if outcome.get("pending") and outcome.get("pid"): msg = tk.tr("trigger.perm.reply", ref=ref, pid=outcome["pid"])
    if not key or (outcome.get("changed") != "none" and not outcome.get("pending")):
        sch.patch(tk, sc["id"], member=m["name"], session=sess,
                  **({"creator": dict(creator, owner=False, private=False, name=caller, member=caller), "to_member": to_member} if caller else {}))   # 创建者记成员，不带主人身份
    tk.decide(T('挂触发器'), member=m["name"], ref=sc["ref"], via="定时", **({"by_member": caller} if caller else {}), **({"key": key, "changed": outcome.get("changed")} if key else {}))
    if (outcome or {}).get("pending"): return True, msg
    tail = tk.tr("trigger.added.tail", member=mb.display(m), brief=mb._one_line(brief), session_text=mb._session_text(tk, mb.display(m), sess))
    return True, msg + ((" " if tk.LANG == "en" else "") + tail)

def stop_triggers(tk, name):
    sch, wh = tk._mod("scheduler"), tk._mod("webhook")
    for sc in mb._sched(tk):
        if sc.get("member") == name and sc["status"] in ("active", "paused", "proposed"):
            try: sch.stop_schedule(tk, sc["id"], by=tk.plabel("actor", "system", "zh"), why=tk.plabel("trigger", "member_exit", "zh"))
            except Exception: pass
    for w in wh.watches(tk.ROOT):
        if w.get("member") == name and w["status"] == "active": wh.set_status(tk.ROOT, w["ref"], "stopped", by=tk.plabel("actor", "system", "zh"), why=tk.plabel("trigger", "member_exit", "zh"))

class FireRefusal:
    """members.fire 没开工的回执：布尔值仍是 False（老调用方不受影响），why 带真实原因。
    owner_why 是同一条原因说给主人听的写法（对主人说“你”，不说主人的名字；定时告警、主人私聊里的回执用它），没给就跟 why 一样。"""
    def __init__(self, why, owner_why=""): self.why, self.owner_why = str(why or T('不能开工')), str(owner_why or "") or str(why or T('不能开工'))
    def __bool__(self): return False
    def __repr__(self): return f"<FireRefusal {self.why[:80]}>"

def agent_block(tk, m):
    """这个成员现在不能开工的原因：非 Claude 的可用性、模型收口，再加它的规则文件这家装不装得下（跟 fire 建任务前核对的是同一个函数、同一份数据）；空串是能开。"""
    ag = m.get("agent") or "claude"
    if ag == "claude": return ""
    r = tk.agents.resolve_launch_model(tk._me(), ag, m.get("model") or "", m.get("effort") or "", bool(m.get("model_owner")))
    if not r["ok"]: return r["why"]
    return tk.rules_fit(ag, mb.rules_input(tk, m))

def fire_refused(tk, m, title, why, owner_why=""):
    """触发器没开工：记一笔决策（/why 看得到），回给调用方 FireRefusal——布尔值 False，带真实原因（说给主人听的那句另给，没有就用同一句）。
    定时、外部事件、直达对话走 members.fire，老定时任务走 scheduler.fire，都从这里出。"""
    tk.decide(T('触发器没开工'), member=m["name"], title=title[:60], why=why[:300])
    return mb.FireRefusal(why, owner_why)

def fire(tk, m, title, brief, origin=None, schedule="", to="", session="", extra=None, tools=None, untitled=False):
    """触发器来了：按成员的身份建一次运行。老“协调”成员不建任务，交给调用方投给项目主负责人。返回任务。
    开不了工返回 FireRefusal（布尔值 False，why 是真实原因）：记一条决策，调用方按原因提醒；项目没有主负责人不开工（不变量 6，跟派活一样的闸门）。
    tools：只放这几个工具（评审合并请求传 Read、Grep、Glob），范围文件强制带上，成员自己的权限和模板改不动它。"""
    if m.get("status") != "active":   # 成员已退场：不开工，也不按它的档案发范围（退场时作废的范围不能从这里再发一份活的，P1b MR3）
        return mb.fire_refused(tk, m, title, tk.tr("tasks.scope_member_retired", member=mb.display(m)))
    if gate := mb.lead_gate(tk, m.get("repo") or "", m.get("project") or ""):
        return mb.fire_refused(tk, m, title, gate, mb.lead_gate(tk, m.get("repo") or "", m.get("project") or "", to_owner=True))
    tpl = mb.TEMPLATES.get(m.get("template") or "执行") or mb.TEMPLATES["执行"]
    origin = tk.origin_place(origin)   # 定时、触发器、评审从这建任务：升级前没记来源的也取齐全（缺的按主人私聊）
    req = {"channel": (origin or {}).get("channel") or tk.DEFAULT_CHANNEL, "id": "trigger", "name": f"{T('定时任务 ') + schedule if schedule else T('触发器')}（{mb.display(m)}）", "owner": False}
    kw = dict(title=title[:mb.FIRE_TITLE_MAX], repo=m["repo"], brief=brief, role=m.get("role") or tpl["role"], model=m.get("model") or "", effort=m.get("effort") or "",
              status="approved", requester=req, origin=origin or {}, member=m["name"], thing=m.get("line") or mb.thing_of(m), v2=True, budget=0,
              verify="", fresh=(session or m.get("session")) == "新开")
    if schedule: kw["schedule"] = schedule
    task_round = tools is not None or bool(schedule) or not tk.is_chat_task(extra or {})
    given_scope = (extra or {}).get("scope")
    if given_scope: kw["scope"] = given_scope
    else:
        if tools is not None: kw["scope"] = mb.scope_file(tk, m, schedule, to, tools=tools, tag="forced")
        elif mb.scoped(m) or schedule: kw["scope"] = mb.scope_file(tk, m, schedule, to, task_scope=task_round)
    if kw.get("scope"): kw["scope_kind"] = "task" if task_round else "member"
    if kw.get("scope") and task_round: kw["scope_member"] = m["name"]
    kw.update(extra or {})   # 调用方补充的字段先进来；下面的模型收口最后写，extra 也盖不掉
    if schedule and not tk.clean_initiator(kw.get("initiator")): kw["initiator"] = tk.system_initiator("schedule", ref=schedule, name=req.get("name") or schedule)
    if untitled: kw.update({"untitled": untitled})
    ag = m.get("agent") or "claude"
    req = mb.bound_agent_req(tk, m)
    def refuse(why):
        tk.decide(T('触发器没开工'), member=m["name"], title=title[:60], why=why[:300]); return mb.FireRefusal(why)
    if req:
        req, req_err = tk.agents.explicit_agent_error(tk._me(), req, m.get("repo") or m.get("project"), model=m.get("model") or "")
        if req_err: return refuse(req_err)
        kw["agent_req"] = req
    if ag != "claude":
        r = tk.agents.resolve_launch_model(tk._me(), ag, m.get("model") or "", m.get("effort") or "", bool(m.get("model_owner")))
        if not r["ok"]: return refuse(r["why"])
        kw.update(agent=ag, agent_first=ag, model=r["model"], effort=r["effort"] or "high", auto_model=False,
                  **({"agent_model_owner": True} if m.get("model_owner") else {}))
        if why := tk.rules_fit(ag, kw):   # 建任务用的就是这份字段：开工读的规则文件这家装不下（项目的常驻提示词太长……）
            # 是不是点名只看 may_switch_agent（P1b MR5：带范围不再拒，只有点名的才拒）。按成员现生成的任务范围这会儿还没落到记录上、分不分得出“只为搭沙箱”，所以只按成员档案判；
            # 调用方给的、已批的任务范围（given_scope）照算带着权限范围
            probe = {k: v for k, v in kw.items() if k not in ("scope", "scope_kind", "scope_member")}
            if given_scope or tk.may_switch_agent(probe, why=why): return mb.fire_refused(tk, m, title, tk.may_switch_agent(kw, why=why) or why)
            # 档案里写的只是偏好：这件活换别家做。任务上记下偏好和原因（agent_first、agent_why，/why 看得到），智能体由 create 按缺省链定
            for k in ("agent", "agent_first", "agent_model_owner"): kw.pop(k, None)
            kw.update(agent_first=ag, agent_why=why, model="", effort="", auto_model=True, agent_req="")   # agent_req 明写成空：档案里点过的那家这次也只是偏好
            t = tk.create(**{k: v for k, v in kw.items() if v != "" or k in ("brief", "verify", "agent_req")})
            tk.task_agent_unfit(t); tk._note_takeover(tk.load(t["id"]), why)
            return tk.load(t["id"])
    return tk.create(**{k: v for k, v in kw.items() if v != "" or k in ("brief", "verify")})

def command(tk, op, req, ctx):
    """member、line、trigger、project 四个命令（当场办）。ctx：{"by", "project"（成员任务所在的项目，主控是空）, "write"（能不能改）, "creator"}。返回 (ok, 文字)。"""
    do = req.get("do") or "list"
    if op == "member":
        if do == "list": return True, mb.listing(tk, ctx.get("project") or None)
        if do == "show":
            m = mb.by_name(tk, req.get("name"))   # 退场的也认：看档案
            return (True, mb.show(tk, m)) if m else (False, mb.missing(tk, req.get("name")))
        if do == "templates": return True, "\n".join(T('- {0}：{1}（角色 {2}，会话{3}）', k, v['about'], v['role'], v['session']) for k, v in mb.TEMPLATES.items() if k != "协调")
        if not ctx.get("write"): return False, T('成员只由主人私聊这条链上的主控，或带团队的成员（项目主负责人、名下有线的）建、改')
        if do == "add": return mb.add(tk, req, ctx)
        if do == "set": return mb.set_(tk, req, ctx)
        if do == "retire": return mb.retire(tk, req.get("name") or "", ctx, req.get("why") or "")
        return False, T('--do 只能是 add、set、retire、list、show、templates')
    if op == "line":
        repo = req.get("repo") or ""
        if do == "list":
            ls = mb.lines(tk, project=ctx.get("project") or None)
            who = lambda key: mb.name_of(tk, key) if key else T('没人')
            return True, "\n".join(T('- {0}（{1} · {2}线 · {3} · 负责 {4}）', s['thing'], s['line'].get('project'), mb.kind_disp(tk, s['line'].get('kind')), T('开着') if s['line'].get('open') else T('收了'), who(s['line'].get('member'))) for s in ls) or T('还没有线。')
        if not ctx.get("write"): return False, T('线只由主人私聊这条链上的主控，或带团队的成员开、收')
        caller = (ctx.get("caller") or "").strip()
        cm = mb.get(tk, caller) if caller else None
        if caller and not mb.can_lead(tk, cm): return False, T('{0} 不是项目主负责人，名下也没有线，不能开线、收线', mb.name_of(tk, caller))
        mine = lambda n: not caller or mb.is_lead(tk, cm) or mb.in_scope(tk, caller, n or "", self_ok=True)   # 主负责人管整个项目；别的成员只管自己和下级的线
        name = (req.get("name") or "").strip()
        if not name or not mb.NAME.fullmatch(name.replace(" ", "")): return False, T('线的名字 1–20 个字')
        m = mb.by_name(tk, req.get("member")) if req.get("member") else None
        if req.get("member") and (not m or m.get("status") != "active"): return False, mb.missing(tk, req.get("member"))
        if not repo and m: repo = m["repo"]
        if not repo and caller: repo = cm["repo"]
        rp, err = tk.check_repo(repo)
        if err: return False, T('仓库不对：{0}', err)
        proj = mb.proj_of(tk, rp)
        if ctx.get("project") and proj != ctx["project"]: return False, T('只能开自己项目（{0}）的线', ctx['project'])
        if caller and m and not mb.in_scope(tk, caller, m["name"], self_ok=True): return False, T('{0} 不是你的下级：线只能交给你自己或你的下级', mb.display(m))
        if do == "open":
            kind = mb.canon_input(tk, "line_kind", req.get("kind")) or "常驻"
            if caller and not m and not mb.is_lead(tk, cm): return False, T('要写 --member：线只能交给你自己或你的下级')
            if m:
                if m["repo"] != rp: return False, T('{0} 是 {1} 的成员，不是 {2} 的', mb.display(m), m.get('project'), proj)
                ok, msg = mb.bind_line(tk, m, name, kind, req.get("goal") or "")
                return ok, (T('开了{0}线“{1}”，', mb.kind_disp(tk, kind), name) + msg) if ok else msg
            if kind not in mb.KINDS: return False, T('线的类型只能是 版本 或 常驻')
            mb.line_open(tk, rp, name, kind, "", req.get("goal") or "", ctx.get("by", ""))
            return True, T('开了{0}线“{1}”，还没有负责的成员：用 member --do add --line {2} 建一个，或派活时服务按任务起。', mb.kind_disp(tk, kind), name, name)
        if do == "assign":
            if not name or not m: return False, T('assign 要写 --name 线名 和 --member 成员')
            if caller and not mine((mb.line_get(tk, rp, name) or {}).get("line", {}).get("member")): return False, T('“{0}”这条线现在的负责人不在你的团队里，不能改', name)
            return mb.assign_line(tk, rp, name, m)
        if do == "close":
            if caller and not mine((mb.line_get(tk, rp, name) or {}).get("line", {}).get("member")): return False, T('“{0}”这条线的负责人不在你的团队里，不能收', name)
            s = mb.line_close(tk, rp, name, req.get("why") or "")
            if not s: return False, T('没有“{0}”这条线', name)
            mm = mb.get(tk, s["line"].get("member"))
            note = ""
            if mm and mb.is_lead(tk, mm): note = T('{0} 是项目主负责人，不退场。', mb.display(mm))
            elif mm and mm.get("status") == "active" and mm.get("template") != "协调" and mm["name"] != caller and not [x for x in mb.owned_lines(tk, mm) if x != name]:
                ok, note = mb.retire(tk, mm["name"], {}, T('线“{0}”收了', name))
                note = "" if ok else T('（{0} 没退场：{1}）', mb.display(mm), note)
                if ok: note = T('{0} 跟着退场。', mb.display(mm))
            return True, T('线“{0}”收了。', name) + note
        return False, T('--do 只能是 open、close、assign、list')
    if op == "project": return mb.project_command(tk, req, ctx)
    if op == "trigger":
        if do == "list":
            sep = "、" if tk.LANG == "zh" else ", "
            sch = tk._mod("scheduler")
            out = []
            for x in mb._sched(tk):
                if not x.get("member") or (ctx.get("project") and x.get("project") != ctx["project"]): continue
                row = tk.tr("trigger.list.schedule_row", ref=x["ref"], name=x.get("name") or "", title=mb._one_line(x.get("brief") or x.get("title") or x.get("name") or ""),
                            when=sch.when_text(tk, x.get("when"), x.get("spec")), member=mb.name_of(tk, x["member"]), status=sch.state_text(tk, x),
                            next=sch.next_display(tk, x, agent=True), session_text=mb._session_text(tk, mb.name_of(tk, x["member"]), x.get("session") or "接着"))
                if x.get("key"): row += tk.tr("trigger.list.key", stable_key=x["key"]) + tk.tr("trigger.list.state", status=x.get("status") or "")   # 带键的是模板包核对用的：行尾写状态标识（跟回执的 status 同一套词）
                row += tk.tr("trigger.list.pending", live=mb.spec_version(tk, x.get('key_spec')), pending=mb.spec_version(tk, (x.get('pending_update') or {}).get('spec')),
                             fields=sep.join((x.get('pending_update') or {}).get('fields') or [])) if x.get("pending_update") else ""
                out.append(row)
            for w in tk._mod("webhook").watches(tk.ROOT):
                if not w.get("member") or (ctx.get("project") and w.get("project") != ctx["project"]): continue
                row = tk.tr("trigger.list.source_row", ref=w["ref"], source=w["source"], match=mb._match_text(tk, w.get("match") or ""),
                            member=mb.name_of(tk, w["member"]), brief=mb._one_line(w.get("note") or ""), status=tk.present.status_word("trigger", w["status"], tk.LANG),
                            session_text=mb._session_text(tk, mb.name_of(tk, w["member"]), w.get("session") or "接着"))
                if w.get("key"): row += tk.tr("trigger.list.key", stable_key=w["key"]) + tk.tr("trigger.list.state", status=w.get("status") or "")
                out.append(row)
            return True, "\n".join(out) or tk.tr("trigger.list.empty")
        if not ctx.get("write"): return False, T('触发器只由主人私聊这条链上的主控，或带团队的成员挂')
        caller = (ctx.get("caller") or "").strip()
        if caller and not mb.can_lead(tk, mb.get(tk, caller)): return False, T('{0} 不是项目主负责人，名下也没有线，不能挂、停触发器', mb.name_of(tk, caller))
        if do == "add": return mb.trigger_add(tk, req, ctx, ctx.get("creator") or {})
        if do == "stop":
            ref = (req.get("ref") or "").strip()
            sc = next((x for x in mb._sched(tk) if x["ref"] == ref and x.get("member")), None)
            wm = next((w.get("member") for w in tk._mod("webhook").watches(tk.ROOT) if w["ref"] == ref), "") if not sc else ""
            if caller and not mb.in_scope(tk, caller, (sc or {}).get("member") or wm or "", self_ok=True): return False, T('{0} 挂的成员不在你的团队里，不能停', ref)
            if sc:
                if ctx.get("project") and sc.get("project") != ctx["project"]: return False, T('{0} 不是 {1} 的', ref, ctx['project'])
                who = caller or mb.OWNER_PARENT
                tk._mod("scheduler").stop_schedule(tk, sc["id"], by=who, why="trigger --do stop")
                return True, tk.tr("trigger.stopped", ref=ref)
            who = caller or mb.OWNER_PARENT
            w = tk._mod("webhook").set_status(tk.ROOT, ref, "stopped", by=who, why="trigger --do stop") if ref else None
            return (True, tk.tr("trigger.stopped", ref=ref)) if w else (False, T('没有挂在成员身上的 {0}', ref))
        return False, T('--do 只能是 add、stop、list')
    return False, T('不认识 {0}', op)

def docs_dir(tk):
    for d in (os.path.join(tk.ROOT, "docs-agent"),):
        if os.path.isdir(d): return d
    return os.path.join(tk.ROOT, "docs-agent")

def recipe_name(name):
    """recipes/ 下一层的合法篇名：只允许这一层，不许点、斜杠和 .. 拼出去。"""
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name or "")) and ".." not in name

def recipe_topics(tk):
    d = os.path.join(mb.docs_dir(tk), "recipes")
    return sorted("recipes/" + f[:-3] for f in os.listdir(d) if f.endswith(".md") and mb.recipe_name(f[:-3])) if os.path.isdir(d) else []

def topics(tk):
    d = mb.docs_dir(tk)
    top = sorted(f[:-3] for f in os.listdir(d) if f.endswith(".md") and f[:-3] + ".md" != tk.i18n.DOC_CHARTER) if os.path.isdir(d) else []   # 准则每个会话都带，不当主题列
    return sorted(top + mb.recipe_topics(tk))

def topic_names(tk):
    """列主题时写的名字：英文实例里读了英文件的篇写英文名（i18n.doc_topic），退回中文原件的篇照中文篇名。"""
    d = mb.docs_dir(tk)
    return [tk.i18n.doc_topic(n, tk.LANG) if mb.wfpath.doc_path(d, n + ".md", tk.CFG) != os.path.join(d, n + ".md") else n for n in mb.topics(tk)]

def docs(tk, what=""):
    """tasks.py docs [主题|命令名]：没写列出主题和命令；写主题给那一篇（英文实例读 docs-agent/en/ 的同名英文件，没有退回中文原件；英文名和中文篇名都认）；写命令给参数、谁能调（从操作表出）。"""
    what = (what or "").strip()
    if tk.i18n.canon("layer", what) == "ctrl": what = tk.plabel("layer", "ctrl", "zh")   # docs-agent 篇名仍是中文系统词；英文别名集中走协议词表
    dt = tk.i18n.canon("docs_topic", what)
    if dt: what = tk.i18n.label("docs_topic", dt, "zh")   # 主题名的英文写法也认（overview/members/agents…）；文件名仍是中文
    ops = tk.ops
    sep = lambda xs: tk.tr("docs.sep").join(xs)
    if not what:
        return tk.tr("docs.topics") + sep(mb.topic_names(tk)) + tk.tr("docs.ops") + sep(ops.OPS) + tk.tr("docs.overview_hint")
    asked = what
    what = tk.i18n.doc_stem(what, tk.LANG)
    if what in ops.OPS:
        who = {"task": T('任务（含定时运行）'), "chat": T('聊天、投递、任务回报这几种会话的主代理')}
        return ops.help_text(what) + T('\n谁能调：') + T('、').join(who.get(w, w) for w in ops.OPS[what]["who"])
    d = mb.docs_dir(tk)
    names = {f[:-3] for f in os.listdir(d) if f.endswith(".md")} if os.path.isdir(d) else set()   # 只认 docs-agent 里现有的篇名：what 不当路径用（绝对路径、../ 都读不到别处的 .md）
    p = mb.wfpath.doc_path(d, what + ".md", tk.CFG)
    if what.startswith("recipes/"):
        one = what[len("recipes/"):]
        rd = os.path.join(d, "recipes")
        rnames = {f[:-3] for f in os.listdir(rd) if f.endswith(".md")} if os.path.isdir(rd) else set()
        p = mb.wfpath.doc_path(rd, one + ".md", tk.CFG)
        if "/" not in one and mb.recipe_name(one) and one in rnames and os.path.isfile(p):
            with open(p, encoding="utf-8") as f: return f.read().strip()
    elif what in names and os.path.isfile(p):
        with open(p, encoding="utf-8") as f: return f.read().strip()
    return tk.tr("docs.no_topic", asked=asked, topics=sep(mb.topic_names(tk)), ops=sep(ops.OPS))
