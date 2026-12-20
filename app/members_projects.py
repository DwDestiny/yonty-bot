"""members_projects：members 拆出的成员所属项目、主负责人、团队护栏、线和 token 策略部件。

Input:  mb 代理、tk、state/projects.json、成员档案、线的记录
Output: 项目归属解析、主负责人、上级与投递目标、团队层数护栏、线开收、token 策略；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的项目与线部件（members_projects.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import copy, json, os, time

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['_pp', '_plock', 'pload', 'psave', '_projects_cached', 'entry_aliases', 'container_of_repo', 'container_of_name', 'container_of_task', 'active_projects', 'projects_conflicts', 'projects_file_error', 'projects_file_problem', 'projects_dispatch_problem', 'entry_repos', 'registered', 'withdrawn_projects', 'project_pool', 'proj_of', 'lead_of', 'is_lead', 'lead_gate', 'parent_of', 'dest_of', 'target_dest', 'children', 'limits', 'depth', 'height', 'guard_detail', 'guard', 'subtree', 'in_scope', 'can_lead', 'tools_cap', 'all_projects', 'container_of_member', 'live_in_container', 'display_projects', 'live', 'of_task', 'policy', 'claude_env', 'keep_head', '_arch', 'line_get', 'lines', 'line_open', 'line_close', 'line_set_member', 'assign_line', 'line_member']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

def _pp(tk): return os.path.join(tk.ROOT, "state", "projects.json")

def _plock(tk): return tk._Lock(os.path.join(tk.ROOT, "state", ".projects.lock"))

def pload(tk):
    try:
        with open(mb._pp(tk), encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): d = {}
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}

def psave(tk, d):
    os.makedirs(os.path.dirname(mb._pp(tk)), exist_ok=True)
    tk.fsio.write_json(mb._pp(tk), d, 1)

def _projects_cached(tk):
    """projects.json 的内容和归属解析表，按文件状态缓存（和 tasks 任务索引一个写法：st_ino+st_mtime_ns+st_size）：
    每件任务每拍读归属不许多读盘，文件没变就零读盘。返回：(内容, repo realpath -> 显式归属项目, 别名 -> 项目, 冲突行, repo realpath -> 负责人对账项目)。
    只有写了 repos 的条目进显式归属表：没写 repos 的旧形状不盖任务历史和配置别名。冲突不失败关闭：写了 repos 的赢，
    都写了 repos 的文件里排前面的赢；只有 repo 的旧条目不参与归属，只按文件顺序给负责人对账兜底，重复也报一行。"""
    p = mb._pp(tk)
    try:
        st = os.stat(p); key = (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError: key = ("missing",)
    hit = mb._PCACHE.get(p)
    if hit and hit[0] == key: return copy.deepcopy(hit[1]), dict(hit[2]), dict(hit[3]), list(hit[4]), dict(hit[5])
    d = mb.pload(tk)
    repos, weak, aliases, conflicts = {}, {}, {}, []
    for name, e in d.items():   # 显式归属先算：写了 repos 的赢；都写了时排前面的先占位即赢
        if not (isinstance(e.get("repos"), list) and bool(e.get("repos"))): continue
        for r in mb.entry_repos(e):
            real = mb._rp(r)
            if real in repos:
                if repos[real] != name: conflicts.append((r, repos[real], name))
                continue
            repos[real] = name
    for name, e in d.items():   # 只有 repo 的旧形状不当显式归属；负责人对账沿用主干“文件里第一条”的口径，重复不静默
        if isinstance(e.get("repos"), list) and bool(e.get("repos")): continue
        for r in mb.entry_repos(e):
            real = mb._rp(r)
            if real in repos:
                if repos[real] != name: conflicts.append((r, repos[real], name))
            elif real in weak:
                if weak[real] != name: conflicts.append((r, weak[real], name))
            else:
                weak[real] = name
    lead_repos = dict(weak); lead_repos.update(repos)
    for name, e in d.items():
        for a in mb.entry_aliases(e):
            if a not in aliases: aliases[a] = name
    mb._PCACHE[p] = (key, d, repos, aliases, conflicts, lead_repos)
    return copy.deepcopy(d), dict(repos), dict(aliases), list(conflicts), dict(lead_repos)   # 缓存的是模块私有的那份；给调用方的是拷贝，外面改不坏缓存

def entry_aliases(e):
    """一条 projects.json 记录里并进来的项目的旧短名。形状不对当没有（形状核对在 projects_error）。"""
    if not isinstance(e, dict): return []
    a = e.get("aliases")
    return [x.strip() for x in a if isinstance(x, str) and x.strip()] if isinstance(a, list) else []

def container_of_repo(tk, repo):
    """这个仓库现在归哪个项目管：projects.json 的显式归属表（只认写了 repos 的条目）。没登记是空串。冲突不失败关闭，按规矩赢的那条算。"""
    if not repo: return ""
    return mb._projects_cached(tk)[1].get(mb._rp(repo), "")

def container_of_name(tk, name):
    """项目短名（含被并掉的旧短名）归到哪个项目：别名赢（名字既有自己的条目又是别人的别名时也按别名）；都不是是它自己。"""
    if not name: return ""
    return mb._projects_cached(tk)[2].get(name, name)

def container_of_task(tk, t):
    """这件活现在归哪个项目：先按任务的仓库在谁的 repos 里，再按记录短名是谁的别名，都没有是记录自己的 project。
    任务记录里的 project 和编号永不改写（shop-admin#7 永远能查能回），归属只是算出来的。"""
    c = mb.container_of_repo(tk, (t or {}).get("repo") or "")
    if c: return c
    p = (t or {}).get("project") or ""
    return mb._projects_cached(tk)[2].get(p, p)

def active_projects(tk):
    """活着的项目：projects.json 里有条目的（被并掉、撤掉的直接删条目，没有墓碑没有 status）。"""
    return sorted(mb._projects_cached(tk)[0])

def projects_conflicts(tk):
    """归属冲突的报告行（日志、/status 用）：一个仓库被两条抢，按规矩赢的那条算，但不许无声。"""
    out = []
    for repo, winner, loser in mb._projects_cached(tk)[3]:
        out.append(tk.tr("projects.repo_conflict", repo=repo, winner=winner, loser=loser))
    return out

def projects_file_error(tk):
    """projects.json 的损坏或 workflow 形状问题；文件不存在是新实例，没有问题返回空串。"""
    try:
        with open(mb._pp(tk), encoding="utf-8") as f: d = json.load(f)
    except FileNotFoundError: return ""
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e: return tk.tr("projects.file_unreadable", err=getattr(e, 'strerror', None) or e)
    bad = mb.wfpath.projects_error(d, tk.CFG)
    return tk.tr("projects.file_shape", err=bad) if bad else ""

def projects_file_problem(tk):
    """projects.json 失败关闭时给人看的统一一句话；没坏是空串。"""
    bad = mb.projects_file_error(tk)
    return tk.tr("projects.file_broken", err=bad) if bad else ""

def projects_dispatch_problem(tk):
    """派活、转交前的同一次核对：文件坏了就回给主人——哪份文件坏了、怎么修、活没派出去（multirepo-2 第 2 条）。没坏是空串。"""
    bad = mb.projects_file_error(tk)
    return tk.tr("projects.file_broken_dispatch", err=bad) if bad else ""

def entry_repos(e):
    """一条 projects.json 记录里登记的仓库（按声明顺序，去重）。不写 repos 的旧形状就是 repo 单值；形状不对时不猜，交给 projects_file_error 失败关闭。"""
    if not isinstance(e, dict): return []
    rs = e.get("repos")
    if isinstance(rs, list) and rs and all(isinstance(x, str) and x.strip() for x in rs):
        out, seen = [], set()
        for r in rs:
            real = mb._rp(r)
            if real not in seen: out.append(r); seen.add(real)
        return out
    r = e.get("repo")
    return [r] if isinstance(r, str) and r.strip() else []

def registered(tk):
    """projects.json 和成员档案里登记过的 (项目短名, 仓库)：给 tasks.project_of 当“已占用的名字”。
    显式归属只做一份，全部从 _projects_cached 的归属表取；没写 repos 的旧条目只登记占用，不标 fixed，任务历史和配置别名照旧优先。"""
    d, owners = mb._projects_cached(tk)[:2]
    out = [{"project": proj, "repo": repo, "fixed": True} for repo, proj in owners.items()]
    for k, v in d.items():
        explicit = isinstance(v.get("repos"), list) and bool(v.get("repos"))
        for r in mb.entry_repos(v):
            if explicit and owners.get(mb._rp(r)) == k: continue   # 赢的那条已经在归属表里写成 fixed；输家和不写 repos 的一样只占名
            out.append({"project": k, "repo": r})
    out += [{"project": m.get("project"), "repo": m.get("repo")} for _, m in mb.rows(tk) if m.get("project") and m.get("repo")]
    return out

def withdrawn_projects(tk):
    """已经撤掉的项目名：条目没了、这个项目名下的成员全都退场。它们不再占用短名，也不再让旧任务把短名继承给新活。"""
    p = mb.pload(tk)
    names = sorted({m.get("project") for _, m in mb.rows(tk) if m.get("project")})
    return {n for n in names if n not in p and not any(m.get("project") == n and m.get("status") == "active" for _, m in mb.rows(tk))}

def project_pool(tk, existing=None):
    """给短名分配用的项目/任务池：撤掉的项目不再占名，也不再把旧短名继承给新活。"""
    withdrawn = mb.withdrawn_projects(tk)
    return [x for x in mb.registered(tk) + (tk.all_tasks() if existing is None else existing) if x.get("project") not in withdrawn]

def proj_of(tk, repo):
    """仓库的项目短名：同 tasks.project_of，另外把成员和主负责人登记过的名字也算占用的（目录名相同的仓库第二个得 -2）。"""
    return tk.project_of(repo, mb.project_pool(tk))   # registered 前头只有归属表赢家的 fixed；不写 repos 的旧条目和成员档案只算占用，没登记的仓库才沿用任务里写下的短名

def lead_of(tk, project="", repo=""):
    """项目的主负责人（在岗的成员），没有返回 None。按短名找（旧短名先过别名归到新容器）；找不到再按同一张仓库归属表对账（别名变了不丢）。"""
    cached = mb._projects_cached(tk)
    p = cached[0]
    if project and project not in p: project = mb.container_of_name(tk, project)
    e = p.get(project) if project else None
    if not e and repo:
        e = p.get(cached[4].get(mb._rp(repo), ""))
    m = mb.get(tk, (e or {}).get("lead"))
    return m if m and m.get("status") == "active" else None

def is_lead(tk, m):
    return bool(m) and (mb.lead_of(tk, m.get("project") or "", m.get("repo") or "") or {}).get("name") == m.get("name")

def lead_gate(tk, repo, proj="", to_owner=False):
    """派活闸门：项目没有主负责人不开工，返回退回的话；有就是空串。
    to_owner：这句话是说给主人听的（定时告警、主人私聊里的回执），对主人说“你”、给主人能发的命令；默认是说给智能体听的，点名让主人来定。"""
    if bad := mb.projects_file_problem(tk): return bad   # 文件写坏时点名文件，不赖“还没有主负责人”
    proj = proj or mb.proj_of(tk, repo)
    if mb.lead_of(tk, proj, repo): return ""
    if to_owner: return tk.tr("members.no_lead_owner", project=proj)
    return tk.tr("members.no_lead", project=proj, owner=getattr(tk, "OWNER_NAME", "主人"))

def parent_of(tk, m):
    """成员的上级：成员名或“主人”。写着旧值（主控、项目经理）或上级已退场的，按项目主负责人算；它自己就是主负责人时是“主人”。"""
    p = (m.get("parent") or "").strip()
    if p == mb.OWNER_PARENT: return mb.OWNER_PARENT
    pm = mb.get(tk, p) if p not in mb.OLD_PARENTS else None
    if pm and pm.get("status") == "active" and pm["name"] != m.get("name"): return pm["name"]
    lead = mb.lead_of(tk, m.get("project") or "", m.get("repo") or "")
    return lead["name"] if lead and lead["name"] != m.get("name") else mb.OWNER_PARENT

def dest_of(tk, m):
    """成员的结果发给谁：perms.to 明写了成员名或“主人”的以它为准；没写、写的是旧值“主控”“项目经理”“上级”的按上级算。返回“主人”或成员名。"""
    to = ((m.get("perms") or {}).get("to") or "").strip()
    if to == mb.OWNER_PARENT: return mb.OWNER_PARENT
    x = mb.get(tk, mb.by_ref(tk, to, at=m.get("perms_at") or m.get("created"))) if to and to not in mb.OLD_PARENTS and to != "上级" else None
    return x["name"] if x and x.get("status") == "active" and x["name"] != m.get("name") else mb.parent_of(tk, m)

def target_dest(tk, m, target, how=None, at=None):
    """一个“发给”的写法落到谁：返回“主人”或成员的键；任务、事、记录这类认不出的、成员不在岗的返回 None。
    “主控”“上级”“派活人”、空（老写法和默认）按成员的上级算，“主人”“成员 名”、裸的成员名照写。perms.to 和触发器的“发给”都按这条换算，不拿“主控”当字面目标。
    how：拿名字入口的哪个找法认成员。默认 by_ref（存下来的引用，先当键，at 是引用的建立时间）；范围文件里写的是成员现在的名字、任务里的人照着写的，传 locate（先当名字）。"""
    s = (target or "").strip()
    if s in mb.UPWARD: return mb.parent_of(tk, m)
    if s == mb.OWNER_PARENT: return mb.OWNER_PARENT
    x = mb.get(tk, mb.by_ref(tk, mb._member_word(s), at) if how is None else how(tk, mb._member_word(s)))
    return x["name"] if x and x.get("status") == "active" and x["name"] != m.get("name") else None

def children(tk, name):
    me = mb.get(tk, name)
    return [m["name"] for m in mb.live(tk, (me or {}).get("project")) if m["name"] != name and mb.parent_of(tk, m) == name]

def limits(tk):
    c = tk.T.get("members") or {}
    return tuple(int(c.get(k) or d) for k, d in (("max_depth", mb.MAX_DEPTH), ("max_subs", mb.MAX_SUBS), ("max_total", mb.MAX_TOTAL)))

def depth(tk, m):
    """成员在第几层：主负责人（上级是主人）是第 1 层。"""
    n, seen = 1, set()
    while m and m["name"] not in seen:
        seen.add(m["name"]); p = mb.parent_of(tk, m)
        if p == mb.OWNER_PARENT: break
        m = mb.get(tk, p); n += 1 if m else 0
    return n

def height(tk, name):
    """name 往下还有几层（没有下级是 0）。"""
    n, level, seen = 0, [name], {name}
    while True:
        level = [c for x in level for c in mb.children(tk, x) if c not in seen]
        if not level: return n
        seen.update(level); n += 1

def guard_detail(tk, parent, move=None):
    """guard 的机器分类和退回的话：total/subs 是空出来会好的名额，depth 是结构上限。返回 (类别, 话)，放行是 ("", "")。"""
    md, ms, mt = mb.limits(tk)
    if not move and len(mb.live(tk)) >= mt: return "total", T('整个实例在岗的成员已经 {0} 个（上限，config.json 的 tasks.members.max_total），先让用不上的退场', mt)
    p = mb.get(tk, parent) if parent and parent != mb.OWNER_PARENT else None
    if p:
        below = (mb.height(tk, move) if move else 0) + 1
        if mb.depth(tk, p) + below > md: return "depth", T('团队最多 {0} 层：{1} 在第 {2} 层，{3}（config.json 的 tasks.members.max_depth）', md, mb.display(p), mb.depth(tk, p), T('挪过去后') + move + T('连同它的下级会到第 ') + str(mb.depth(tk, p) + below) + T(' 层') if move else T('不能再往下建'))
        if len(mb.children(tk, p["name"])) >= ms: return "subs", T('{0} 名下在岗的下级已经 {1} 个（上限，config.json 的 tasks.members.max_subs），先让用不上的退场', mb.display(p), ms)
    return "", ""

def guard(tk, parent, move=None):
    """建成员（命令建的、服务自建的临时成员和版本负责人）前的护栏：整个实例在岗总数、层数、上级名下在岗的下级数。返回退回的话，空串放行。
    move：改上级时是被挪动的成员名，不新增人所以不查总数，层数按它带着的整棵子树算。"""
    return mb.guard_detail(tk, parent, move)[1]

def subtree(tk, name):
    """name 的下级、下级的下级……（不含它自己）。"""
    out, todo = [], [name]
    while todo:
        for c in mb.children(tk, todo.pop()):
            if c != name and c not in out: out.append(c); todo.append(c)
    return out

def in_scope(tk, caller, name, self_ok=False):
    """成员 caller 能不能动 name：自己的子树里的（self_ok：加上它自己）。"""
    return (self_ok and name == caller) or name in mb.subtree(tk, caller)

def can_lead(tk, m):
    """能往下带团队的成员：项目主负责人，或名下有线。"""
    return bool(m) and m.get("status") == "active" and not m.get("legacy_schedule") and (mb.is_lead(tk, m) or bool(mb.owned_lines(tk, m)))   # 4.0 升级时从定时任务变来的成员没人盯着，不带团队

def tools_cap(tk, cm):
    """caller 能给下级的工具上限：没带范围的成员按普通任务跑，不设限（None）；带范围的以它实际能用的为限。"""
    return set(mb.effective(tk, cm)["tools"]) if mb.scoped(cm) else None

def all_projects(tk):
    """项目全集：任务、成员、线、projects.json 里出现过的。逻辑解析用原始短名都在这里，展示分组另走 display_projects。"""
    out = {t.get("project") for t in tk.all_tasks()} | {m.get("project") for _, m in mb.rows(tk)} | set(mb.pload(tk))
    out |= {(s.get("line") or {}).get("project") for s in mb.lines(tk)}
    return sorted(x for x in out if x)

def container_of_member(tk, m):
    """成员现在归哪个项目容器：先按档案短名（含别名）归——组织归属不因仓库被挪走而变（主仓库挪走后，负责人和成员还是原项目的，不算到接收仓库的项目名下）；
    档案短名既不是条目也不是别名时，再看它登记的仓库在谁的 repos 里。"""
    m = m or {}
    by_name = mb.container_of_name(tk, m.get("project") or "")
    return by_name if by_name in mb.active_projects(tk) else mb.container_of_repo(tk, m.get("repo") or "") or by_name

def live_in_container(tk, project):
    """在岗成员按归属容器算进哪个项目：别名成员、成员仓库被写进容器 repos 的都并进去。"""
    return [m for m in mb.live(tk) if mb.container_of_member(tk, m) == project]

def display_projects(tk):
    """人看的项目清单：projects.json 的条目都在；活跃任务按归属容器并入条目。既不是别名、也不属于任何条目仓库的老短名，只有有活才列。"""
    out = set(mb.active_projects(tk))
    for t in tk.all_tasks():
        if t.get("status") in tk.ACTIVE + ("pending",):
            c = mb.container_of_task(tk, t)
            if c: out.add(c)
    return sorted(out)

def live(tk, project=None):
    """在岗的成员。"""
    return [m for _, m in mb.rows(tk) if m.get("status") == "active" and (project is None or m.get("project") == project)]

def of_task(tk, t):
    """任务属于哪个成员（派活、触发器写进任务的 member）。没有返回 None。"""
    return mb.get(tk, t.get("member")) if t and t.get("member") else None

def policy(tk, agent="claude", m=None):
    """这个 Agent（和成员）的 token 设置：Agent 默认 ← 实例配置 agents.<名字>.token ← 成员自己的。
    Claude 的 warm_min、max_ctx 仍认老配置 sibling_warm_min、sibling_max_ctx（改过的实例照旧）。"""
    agent = agent or "claude"
    out = dict(mb.TOKEN.get(agent) or {})
    if agent == "claude": out.update(warm_min=tk.T.get("sibling_warm_min", 55), max_ctx=tk.T.get("sibling_max_ctx", 150000))
    out.update((tk.agents.profile(tk._me(), agent, probe=False).get("conf") or {}).get("token") or {})
    out.update((m or {}).get("token") or {})
    return out

def claude_env(tk, t):
    """成员的 Claude 会话带的环境：自动压缩窗口、缓存时长。开工、续接、压缩用同一套（工具和系统提示不变，缓存前缀不变）。
    不是成员的任务不带，照原来的。"""
    m = mb.of_task(tk, t)
    if not m or (t.get("agent") or "claude") != "claude": return {}
    p, env = mb.policy(tk, "claude", m), {}
    if p.get("compact_window"): env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(int(p["compact_window"]))
    if p.get("cache_ttl") in ("5m", "1h"): env["CLAUDE_CODE_PROMPT_CACHE_TTL"] = p["cache_ttl"]
    return env

def keep_head(tk, t, h, now=None):
    """接着这条线上一段会话的条件（成员按自己的策略，非成员照原来的 55 分钟、15 万）。返回不接的原因，接就返回空串。"""
    now = now or time.time()
    m = mb.of_task(tk, t)
    if t.get("fresh") or (m and m.get("session") == "新开"): return T('这次新开会话')
    p = mb.policy(tk, t.get("agent") or "claude", m)
    ctx, idle = h.get("ctx") or 0, now - (h.get("last_used") or 0)
    if p.get("max_ctx") is not None and ctx > p["max_ctx"]: return T('上下文 {0} 超过 {1}', ctx, p['max_ctx'])
    if p.get("warm_min") is not None and idle > p["warm_min"] * 60:
        if not m or ctx > (p.get("cold_ctx") or 0): return T('缓存凉了')
    return ""

def _arch(tk, repo, name):
    return {"repo": repo, "thing": name}

def line_get(tk, repo, name):
    s = tk.sibling(mb._arch(tk, repo, name))
    return s if s.get("line") else None

def lines(tk, repo=None, project=None, open_only=False):
    out = []
    for s in tk.all_siblings():
        ln = s.get("line")
        if not ln: continue
        if repo and ln.get("repo") != os.path.realpath(repo): continue
        if project and mb.container_of_name(tk, ln.get("project") or "") != mb.container_of_name(tk, project): continue   # 线的 project 永不改写，归属按容器算
        if open_only and not ln.get("open"): continue
        out.append(s)
    return out

def line_open(tk, repo, name, kind, member="", goal="", by=""):
    """开一条线（就是那件事的档案，加上线的字段）。已有同名的事：把它升成线，档案和会话接着用。"""
    t = mb._arch(tk, repo, name)
    p = tk._sib_path(t, ".json"); os.makedirs(os.path.dirname(p), exist_ok=True)
    proj, _ = tk.sibling_key(t)
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t)
        old = s.get("line") or {}
        s.update(project=proj, thing=name, goal=s.get("goal") or goal, updated=time.time())
        s.setdefault("tasks", [])
        s["line"] = dict(old, kind=kind, member=member or old.get("member", ""), open=True, repo=os.path.realpath(repo),
                         project=mb.proj_of(tk, repo), opened=old.get("opened") or time.time(), by=old.get("by") or by,
                         **({"goal": goal} if goal else {}))
        tk._sib_write(p, s)
    return s

def line_close(tk, repo, name, why=""):
    t = mb._arch(tk, repo, name)
    p = tk._sib_path(t, ".json")
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t)
        if not s.get("line"): return None
        s["line"] = dict(s["line"], open=False, closed=time.time(), close_why=why)
        tk._sib_write(p, s)
    return s

def line_set_member(tk, repo, name, member):
    t = mb._arch(tk, repo, name)
    p = tk._sib_path(t, ".json")
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t)
        if s.get("line"): s["line"] = dict(s["line"], member=member); tk._sib_write(p, s)

def assign_line(tk, repo, name, m):
    """把一条开着的线交给成员。一个成员只管一条线，主负责人例外；原来的负责人（不是主负责人）不再管这条线。"""
    s = mb.line_get(tk, repo, name)
    if not s: return False, T('没有“{0}”这条线', name)
    if not s["line"].get("open"): return False, T('“{0}”这条线已经收了', name)
    if m["repo"] != repo and mb._rp(m["repo"]) != mb._rp(repo): return False, T('{0} 是 {1} 的成员，不是这条线所在项目的', mb.display(m), m.get('project'))
    lead = mb.is_lead(tk, m)
    if m.get("line") and m["line"] != name and not lead: return False, T('{0} 已经负责“{1}”，一个成员只管一条线（主负责人例外）', mb.display(m), m['line'])
    old = mb.get(tk, s["line"].get("member"))
    mb.line_set_member(tk, repo, name, m["name"])
    with mb.editing(tk) as (ms, d):
        if old and old["name"] != m["name"] and ms[old["name"]].get("line") == name and not mb.is_lead(tk, old): ms[old["name"]]["line"] = ""
        if not (lead and ms[m["name"]].get("line")): ms[m["name"]]["line"] = name
    tk.decide(T('线交给成员'), line=name, member=m["name"], was=(old or {}).get("name", ""))
    return True, T('线“{0}”交给 {1} 了', name, mb.display(m)) + (T('（原来是 {0}）', mb.display(old)) if old and old["name"] != m["name"] else "") + T('。')

def line_member(tk, repo, name):
    s = mb.line_get(tk, repo, name)
    return mb.get(tk, (s or {}).get("line", {}).get("member")) if s else None
