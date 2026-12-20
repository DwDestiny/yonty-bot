"""members_profile：members 拆出的成员档案读写、提示词装配与摘要部件。

Input:  mb 代理、tk、成员档案、规则文件与模板
Output: 成员档案渲染与摘要、名单行、规则输入与核对、派活字段；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的档案部件（members_profile.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import json, os, time

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['rules_input', '_rules_refusal', '_review_model', 'label', 'show', 'wanted_note', 'listing', 'title_text', 'intro_text', 'todo_goal', 'owned_lines', 'agent_warnings', 'profile', '_member_fields']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def rules_input(tk, m):
    """这个成员的任务开工时跟规则文件有关的那份数据：project、role（没写按模板的）、member、profile，跟 fire 建任务时带的一样。
    profile 是按交给它的这份成员记录渲染的档案：m 可以是存盘的成员，也可以是“改完以后”的那份（还没存盘的新建成员、同一条命令改了设定的成员）——
    核对要用的就是改完后的那份，开工时读的才是它。核对成员那一份规则文件的地方（建成员、改成员、换智能体、成员现在能不能开工、启动体检）都把它交给 tasks.rules_fit。"""
    tpl = mb.TEMPLATES.get(m.get("template") or "执行") or mb.TEMPLATES["执行"]
    return {"project": m.get("project") or "", "role": m.get("role") or tpl["role"], "member": m.get("name") or "", "profile": mb.profile(tk, m) or ""}

def _rules_refusal(tk, ag, m, adding=False):
    """建成员、给成员换智能体之前当场核对：这家的规则文件装不装得下成员那一份（准则、共享节、档案、常驻提示词、清单；字节只在 rules_size 算）。
    m 是改完以后的那份成员记录（新建的还没存盘、改设定的带着新设定），档案按它渲染——核对的就是它第一轮开工要用的。
    装不下返回回执（为什么、成员照旧 / 没建成），装得下、这家没有上限都是空串。adding：是 member add（回执说“先不建”）。
    算不出改完后的那份（渲染档案出错）同样拒绝：回了“建好了 / 改好了 / 定下了”的，下一轮就得真能开工，不按装得下放过去。"""
    try: why = tk.rules_fit(ag, mb.rules_input(tk, m))
    except Exception as e:   # 以前算不出来就按没有算：建成、改好以后第一轮开工才发现装不下
        return tk.tr("model.rules_unknown_add" if adding else "model.rules_unknown_member", label=tk.agents.AGENTS[ag].label, name=m["name"], err=type(e).__name__)
    if not why: return ""
    label = tk.agents.AGENTS[ag].label
    return tk.tr("model.rules_refuse_add" if adding else "model.rules_refuse_member", label=label, name=m["name"], why=why)

def _review_model(tk, ag, tpl):
    """评审成员自动用 Devin 时：主人已经定下 Devin 模型就用主人定的；没定保持原来的免费档。"""
    if ag != "devin" or tpl != "评审": return ""
    info = tk.agents.profile(tk._me(), ag, probe=False)
    return info.get("model") or "swe-2-1-max"

def label(tk, m):
    ag = m.get("agent") or "claude"
    conf = tk.agents.profile(tk._me(), ag, probe=False).get("conf") or {} if ag != "claude" else {}
    return " · ".join(x for x in ((tk.agents.AGENTS[ag].label if ag in tk.agents.AGENTS else ag), m.get("model") or conf.get("model") or T('按活定'), (m.get("effort") or conf.get("effort")) and T('思考 ') + (m.get("effort") or conf.get("effort"))) if x)

def show(tk, m):
    p = mb.policy(tk, m.get("agent"), m)
    granted = [r["value"] for r in mb._approved_rows(tk, m)]   # 现在真生效的已批项，跟 /perms 一个口径
    perms = T('默认（照普通任务跑）') if m.get("perms") is None else T('；').join(
        (T('to 成员 {0}', mb.name_of(tk, v)) if k == "to" and mb.get(tk, v) else f"{k} {T('、').join(v) if isinstance(v, list) else v}") for k, v in mb.effective(tk, m).items() if v)
    trig = [f"{x['ref']} {x['when']}" for x in mb._sched(tk) if x.get("member") == m["name"] and x["status"] in ("active", "paused", "proposed")] + \
           [f"{w['ref']} {w['source']}" for w in tk._mod("webhook").watches(tk.ROOT) if w.get("member") == m["name"] and w["status"] == "active"]
    kids = mb.children(tk, m["name"])
    return (T('{0}{1}（{2}）：{3} · {4} · {5} · 上级 {6}', mb.display(m), '「' + mb.title_text(m) + '」' if mb.title_text(m) else '', tk.present.status_word('member', m.get('status'), tk.LANG), m.get('project'), m.get('template'), mb.label(tk, m), mb.parent_shown(tk, m))
            + (T('（项目主负责人）') if mb.is_lead(tk, m) else "") + T('\n介绍：{0}；目标：{1}', mb.intro_text(m) or T('（没写）'), T('（待补）') if (m.get('goal') or '').strip() in ('', mb.GOAL_TODO, mb.GOAL_TODO_EN) else m.get('goal')) + (T('；设定：{0}', m['persona']) if m.get("persona") else "") + "\n" +
            (tk.tr("members.bot_line", app=mb.feishu_app_of(tk, m)) + "\n" if mb.feishu_app_of(tk, m) else "") +
            T('线：{0}；下级：{1}；会话：{2}；token：', T('、').join(mb.owned_lines(tk, m)) or T('没有'), mb._join(tk, (mb.name_of(tk, k) for k in kids)) or T('没有'), m.get('session')) + T('、').join(f"{k}={v}" for k, v in p.items()) + T('\n权限：{0}', perms) + (T('；已获批的项目外：{0}', T('、').join(granted)) if granted else "") + mb.wanted_note(tk, m) + T('\n触发器：{0}', T('、').join(trig) or T('无'))
            + (T('\n云端：{0}', '开' if m['cloud'].get('on') else T('关')) + "".join(f"；{k} {m['cloud'][k]}" for k in ("platform", "version", "repos", "gpu") if k in m["cloud"]) if m.get("cloud")
               else T('\n云端：开（实例总开关 tasks.agents.devin.cloud.on）；platform {0}', mb.cloud_on(tk, m)) if mb.cloud_on(tk, m) else "")
            + (tk.tr("members.aliases_detail", aliases=T('、').join(mb.aliases_of(m))) if mb.aliases_of(m) else ""))

def wanted_note(tk, m):
    """成员档案里“想要但没批”的那一句：它申请的项目外权限里现在没生效的那几项，写明是没批、不生效，不混进已获批。没有返回空串。"""
    if not m or m.get("perms") is None or m.get("status") != "active": return ""
    eff, want = mb.effective(tk, m), mb.outside(tk, m)
    items = [(k, v) for k in ("mcp", "devices", "actions") for v in want[k] if v not in eff[k]] + [("read", r) for r in want["read"] if r not in eff["read"]]
    return tk.tr("members.perm.wanted_unapproved", items="；".join(f"{k} {v}" for k, v in items)) if items else ""

def listing(tk, project=None):
    """在岗成员一行一个（tasks.py member --do list 的回执，主控和成员照它认人）。名字后面带上主人加的别名：主人叫别名时主控知道是谁；没有别名的不多写。"""
    ms = sorted(mb.live(tk, project), key=lambda m: (m.get("project") or "", mb.display(m)))
    if not ms: return T('还没有成员。') + (T('用 tasks.py member --do add 建') if True else "")
    return "\n".join(T('- {0}{1}：{2} · {3} · {4} · 线 {5} · 会话{6}', mb.display(m) + (tk.tr("members.aliases_inline", aliases=mb._join(tk, mb.aliases_of(m))) if mb.aliases_of(m) else ""), '「' + mb.title_text(m) + '」' if mb.title_text(m) else '', m.get('project'), m.get('template'), mb.label(tk, m), ('、' if tk.LANG == 'zh' else ', ').join(mb.owned_lines(tk, m)) or T('无'), m.get('session'))
                     + (tk.tr("members.bot", app=mb.feishu_app_of(tk, m)) if mb.feishu_app_of(tk, m) else "")
                     + (T(' · 主负责人') if mb.is_lead(tk, m) else "") + (T(' · 带权限') if mb.scoped(m) else "") + (T(' · 目标待补') if mb.todo_goal(m) else "") for m in ms)

def title_text(m):
    """成员头衔给人看：临时成员的机器称谓（临时）按实例语言译；修复前英文实例存的 Temporary 也按它译；人起的头衔原样。"""
    t = (m.get("title") or "").strip()
    return T('临时') if mb.i18n.canon("member_title", t) == "temporary" else t

def intro_text(m):
    """成员介绍给人看：临时成员的机器标记（临时成员，只做一件事：/ 临时成员：）按实例语言译，后面的正事原样；
    中英文两种存盘写法都认（老实例改语言后，另一种语言写进的标记照样译）。"""
    intro = (m.get("intro") or m.get("about") or "").strip()
    for mark, key in ((mb.TEMP_INTRO_MARK, '临时成员，只做一件事：'), (mb.TEMP_ABOUT_PREFIX, '临时成员：')):
        if intro.startswith(mark):
            return T(key) + intro[len(mark):]
    for mark_en, key in (("Temporary member, does one thing only:", '临时成员，只做一件事：'), ("Temporary member:", '临时成员：')):
        if intro.startswith(mark_en):
            return T(key) + intro[len(mark_en):].lstrip()
    return intro

def todo_goal(m): return not (m.get("goal") or "").strip() or m["goal"].strip() in (mb.GOAL_TODO, mb.GOAL_TODO_EN)   # 机器值固定中文；修复前英文实例存的英文写法也认

def owned_lines(tk, m):
    """成员名下的线：线档案里 member 是它的（主负责人可以有多条）；4.x 没记到档案里的，用成员自己的 line。"""
    out = [s["thing"] for s in mb.lines(tk, repo=m.get("repo"), open_only=True) if (s.get("line") or {}).get("member") == m["name"]]
    return out or ([m["line"]] if m.get("line") else [])

def agent_warnings(tk):
    """/status 用的智能体模型提醒：存量成员档案里不合法的 model、过期的模型清单。存量档案的提醒每个成员只发一次。"""
    out, notices = [], {}
    try:
        cat = tk.agents._cat_load()
        for ag, ent in sorted((cat.get("agents") or {}).items()):
            if isinstance(ent, dict) and isinstance(ent.get("checked"), (int, float)) and time.time() - ent["checked"] >= tk.agents.CACHE_S:
                out.append(T('模型清单超过 24 小时没重查（{0}），成员和任务先按缓存跑；主人可发 /agents refresh。', ag))
    except Exception: pass
    np = os.path.join(tk.ROOT, "state", "member-model-notices.json")
    try:
        with open(np, encoding="utf-8") as f: notices = json.load(f)
        if not isinstance(notices, dict): notices = {}
    except (OSError, ValueError): notices = {}
    changed = False
    for m in mb.live(tk):
        ag = m.get("agent") or "claude"
        if ag == "claude": continue
        r = tk.agents.resolve_launch_model(tk._me(), ag, m.get("model") or "", m.get("effort") or "", bool(m.get("model_owner")))
        info = r.get("info") or {}
        if r.get("ignored"):
            key = f"{m['name']}:{ag}:{r['ignored']}"
            if not notices.get(key):
                out.append(T('成员 {0} 档案里的模型 {1} 不是主人定的合法模型，开工不会采用，会用 {2}。', mb.display(m), r['ignored'], r.get('model') or T('这家的合法模型')))
                notices[key] = time.time(); changed = True
    if changed:
        os.makedirs(os.path.dirname(np), exist_ok=True); tk.fsio.write_json(np, notices, 1)
    return out

def profile(tk, who):
    """成员档案渲染成一段：名字、头衔、介绍、设定、目标、管什么、上级、下级。不写 Agent 和模型（服务的话，不是成员的设定）。who：成员的键或成员记录。
    名字、上级、下级都写名字（不写键）：成员照着这些名字写命令（member set、dispatch），服务按名字找。"""
    m = who if isinstance(who, dict) else mb.get(tk, who)
    if not m: return ""
    owner = getattr(tk, "OWNER_NAME", "") or "主人"
    par = mb.parent_of(tk, m)
    kids = mb.children(tk, m["name"])
    ls = mb.owned_lines(tk, m)
    clip = lambda s, n: (s or "").strip()[:n]
    rows = [T('## 你是谁'), T('名字：{0}', mb.display(m)) + (T('（{0}）', clip(mb.title_text(m), 20)) if mb.title_text(m) else ""),
            T('介绍：{0}', clip(mb.intro_text(m), 200) or T('（没写）'))]
    if m.get("persona"): rows.append(T('设定：{0}', clip(m['persona'], 400)))
    g = clip(m.get("goal"), 300)
    rows.append(T('行为目标：{0}', T('（待补）') if not g.strip() or g.strip() in (mb.GOAL_TODO, mb.GOAL_TODO_EN) else g))   # 存盘的待补记号按实例语言译，人写的目标原样
    own = (T('项目 {0} 的主负责人，管整个项目：开线、定谁来做、把线交给下级', m.get('project')) if mb.is_lead(tk, m) else T('项目 {0}', m.get('project'))) + (T('；线：{0}', T('、').join(ls[:6])) if ls else "")
    rows.append(T('管什么：{0}', own))
    rows.append(T('上级：{0}（主人）', owner) if par == mb.OWNER_PARENT else T('上级：{0}', mb.name_of(tk, par)))
    if kids: rows.append(T('下级：{0}', mb._join(tk, (mb.name_of(tk, k) for k in kids[:10]))))
    if mb.can_lead(tk, m): rows.append(T('你能带团队：tasks.py member --do add 建下级（上级自动是你，工具不超过你的），line 开线，dispatch 派活（非主人发起要主人批），instruct 给下级任务下指令；只动你的下级。用法 tasks.py docs 成员'))
    if (cl := mb.cloud_on(tk, m)) is not None: rows.append(T('你的任务在云端机器上跑（{0}）：云端不过本机的护栏，只有主人列了的仓库能上云；只推任务分支，不碰别的仓库；做完服务把分支拉回本机复验，没有 tasks.py 命令可用。', cl))
    if m.get("inherited"): rows.append(T('接手时留下的看板和交接：\n{0}', clip(m['inherited'], 400)))
    return "\n".join(rows)

def _member_fields(tk, m, d):
    """成员定的 Agent、模型、思考档、角色，并进任务（派活里写了的以派活为准）。"""
    out = {"member": m["name"]}
    if not d.get("agent") and (m.get("agent") or "claude") != "claude": out.update(agent=m["agent"], agent_model=m.get("model") or "", agent_model_owner=bool(m.get("model_owner")))
    req = mb.bound_agent_req(tk, m)
    if req and not d.get("agent_req"): out["agent_req"] = req
    if not d.get("model") and m.get("model") and (m.get("agent") or "claude") == "claude": out["model"] = m["model"]
    if not d.get("effort") and m.get("effort"): out["effort"] = m["effort"]
    if not d.get("role") and m.get("role") and m["role"] != "项目经理": out["role"] = m["role"]
    return out
