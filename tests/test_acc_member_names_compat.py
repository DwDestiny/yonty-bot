"""成员名字的兼容（议题 #134 约定 7、8）：老名字升级后照旧能用；升级、改名、建成员、派活、挂触发器之后还能退回上一个版本。

Input:  test_member_team.Base（临时实例，项目 proj 有主负责人“负责人”，命令从它的任务里交）；
        “上一个版本”＝tests/bases.py 的 release_before('5.1.0') 在 YB_UNDER_TEST 指的仓库里找到的成员键边界前发布 tag，用 git worktree 检出到临时目录
Output: unittest 结果
Pos:    tests/ 下的盲验收用行为测试：只按约定和 main 上现有的公开入口写（命令、tasks.py 子命令、tests/bases.py 夹具），没看实现分支，内容全是虚构的。
        被测版本的代码路径用环境变量 YB_UNDER_TEST 传，默认当前仓库。换被测版本就在放着这份测试的仓库根目录跑：
        YB_UNDER_TEST=/某个工作树 python3 -m unittest tests.test_acc_member_names_compat
        “升级”“退回”都照产品的做法：拿那一版的 scripts/scaffold.py 重铺实例（只换 current，状态文件不动）；
        “用哪一版的代码读”是在子进程里新加载实例的 bridge.py（像服务重启）。两边用同一段读法：归属由那一版自己的函数解析，再按成员的介绍认人，不认名字。
"""
import importlib.util, json, os, re, shutil, subprocess, sys, tempfile, time, unittest, uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402
import test_member_team as MT  # noqa: E402

LEAD = MT.LEAD
UNDER = Path(os.environ.get("YB_UNDER_TEST") or A.ROOT).resolve()   # 被测版本的代码
LONG13, LONG20 = "LongerName13x", "LongNameBeforeUpgrad"   # 升级前就有的长名字：13 个字符、旧规则的上限 20 个字符
NEW12, NEW13, NEW20 = "TwelveChar12", "ThirteenChar1", "TwentyCharsLongName1"   # 新起的：新规则的上限 12、超了的 13 和 20
WIDE = "Ａｍｙ"   # Amy 的全角写法
OLD_MAX = "升级前就有的Max"   # 退回那条里 Max 的介绍：按它认人
# 退回那条里升级后新建的成员、改名改成的名字都带数字：约定 2 说不给名字时服务从内置名字表里取，表里有哪些名字约定没说，
# 自动起名的成员先占了哪个名字都不该碍事（第一版用了“小林”，正是名字表里的名字，撞上了）。最后三个是介绍，按它认人。
LIN, BOB, MAX2, LEAD2 = "Lin7", "Bob7", "Max2", "Feng2"
NEW_LIN, NEW_BOB, AUTO = "升级后新建的成员一", "升级后新建的成员二", "自动起名的成员"

# 用实例此刻指着的哪版代码读这个实例（子进程里新加载 bridge.py）。boot：像服务起来那样做迁移；probe：以主人的身份对某个成员说一句话，看落到谁的任务里。
# 名字本身不比：每样东西归谁，由这一版自己的函数解析成“那个成员的介绍”再交回去。
READER = r'''
import hashlib, importlib.util, json, os, re, sys, uuid
inst, boot = sys.argv[1], sys.argv[2] == "boot"
probe = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
out = {"errors": {}}
def run(name, fn):
    try: out[name] = fn()
    except Exception as e: out["errors"][name] = "%s: %s" % (type(e).__name__, e)
def snap():
    h = {}
    for dp, dn, fn in os.walk(os.path.join(inst, "state")):
        for f in fn:
            p = os.path.join(dp, f)
            if f.endswith((".lock", ".sock")) or not os.path.isfile(p): continue
            with open(p, "rb") as fh: h[os.path.relpath(p, inst)] = hashlib.sha256(fh.read()).hexdigest()
    return h
log = os.path.join(inst, "logs", "bridge.log"); log0 = os.path.getsize(log) if os.path.exists(log) else 0
h0 = snap()
spec = importlib.util.spec_from_file_location("yb_reader_" + uuid.uuid4().hex[:8], os.path.join(inst, "bridge.py"))
b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
tk = b.tasks._me(); M = tk.members
b.lark = lambda *a, **k: None; b.wecom_send = lambda cmd: None; b.reply = lambda *a, **k: "om_reader"
if boot: run("boot", lambda: b.migrate_start())
h1 = snap()
out["boot_changed"] = sorted(k for k in set(h0) | set(h1) if h0.get(k) != h1.get(k))
def ev(content):
    return {"channel": "feishu", "sender_id": b.OWNER_OPEN_ID, "sender_type": "user", "chat_id": "oc_p", "chat_type": "p2p", "content": content,
            "message_id": "om_" + uuid.uuid4().hex[:8], "create_time": "1", "mentions": []}
tag = lambda m: (m or {}).get("intro") or (m or {}).get("about") or ""
def who(name): return "" if not name else "主人" if name == "主人" else tag(M.get(tk, name))   # 这个名字在这一版眼里是谁；认不出是空串
def sets(d): return {k: sorted(v or []) for k, v in (d or {}).items() if k in ("read", "mcp", "devices", "actions")}
def members():
    res = {}
    for n, m in M.load(tk)["members"].items():
        res[n] = {"tag": tag(m), "status": m.get("status"), "project": m.get("project"), "repo": m.get("repo"), "line": m.get("line"), "title": m.get("title") or "",
                  "template": m.get("template"), "agent": m.get("agent"), "session": m.get("session"), "parent": who(M.parent_of(tk, m)),
                  "children": sorted(who(c) for c in M.children(tk, n)), "is_lead": bool(M.is_lead(tk, m)), "can_lead": bool(M.can_lead(tk, m)),
                  "lines": sorted(M.owned_lines(tk, m)), "approved": sets(M.approved(tk, m)),
                  "effective": {k: sorted(v) for k, v in M.effective(tk, m).items() if k in ("read", "mcp", "devices", "actions")}}
    return res
run("members", members)
run("leads", lambda: {p: tag(M.lead_of(tk, p)) for p in M.all_projects(tk)})
run("lines", lambda: sorted([s.get("project") or "", s["thing"], who((s.get("line") or {}).get("member")), bool((s.get("line") or {}).get("open"))] for s in M.lines(tk)))
def tasks():
    res = []
    for t in tk.all_tasks():
        sc = t.get("scope") or ""
        res.append({"id": t["id"], "ref": tk.ref(t), "status": t["status"], "title": t.get("title") or "", "thing": t.get("thing") or "", "project": t.get("project") or "",
                    "mine": bool(t.get("member")), "owner": tag(M.of_task(tk, t)), "scope_ok": os.path.isfile(sc) if sc else None,
                    "by": who((t.get("requester") or {}).get("member"))})
    return res
run("tasks", tasks)
def triggers():
    own = getattr(M, "_sched", None)   # 上一版自己的“这条定时挂在谁身上”
    xs = own(tk) if own else tk._mod("scheduler").all_()
    sch = [{"ref": s["ref"], "status": s.get("status"), "when": s.get("when") or "", "session": s.get("session") or "", "owner": who(s.get("member"))} for s in xs]
    src = [{"ref": w["ref"], "status": w.get("status"), "source": w.get("source") or "", "owner": who(w.get("member"))} for w in tk._mod("webhook").watches(b.ROOT)]
    return {"schedule": sch, "source": src}
run("triggers", triggers)
run("approvals", lambda: [{"id": a["id"], "status": a.get("status"), "owner": who(a.get("member")), "want": sets(a.get("want"))} for a in M.load(tk)["approvals"]])
def texts():
    ro = {"by": "主控", "project": "", "write": False, "creator": {}}
    return {"members": b.service_command(ev("/members 全部")) or "", "projects": b.service_command(ev("/projects")) or "", "tasks": b.task_command(ev("/tasks")) or "",
            "schedules": b.task_command(ev("/schedules")) or "", "member_list": M.command(tk, "member", {"do": "list"}, ro)[1],
            "trigger_list": M.command(tk, "trigger", {"do": "list"}, ro)[1], "show": {n: bool(M.command(tk, "member", {"do": "show", "name": n}, ro)[0]) for n in M.load(tk)["members"]}}
run("texts", texts)
def routes():
    res = {}
    for n, m in M.load(tk)["members"].items():
        if m.get("status") != "active" or len(n) > 20 or re.search(r"[\s:：@]", n): continue   # 直达前缀本来就写不下的名字（带空白、冒号）不试
        res[n] = b.route(ev(n + "：在吗"))
    return res
run("routes", routes)
def deliver():
    name = next(n for n, m in M.load(tk)["members"].items() if m.get("status") == "active" and tag(m) == probe["tag"])
    st, t, msg = M.deliver(tk, name, probe["text"], dict(ev("x"), sender_name=b.OWNER_NAME, owner=True, files=[]))
    return {"name": name, "status": st, "task": t["id"] if t else None, "tag": tag(M.of_task(tk, t)) if t else None, "msg": msg}
if probe.get("tag"): run("deliver", deliver)
try:
    with open(log, encoding="utf-8", errors="replace") as f: f.seek(log0); tail = f.read()
    out["log_errors"] = [l[:300] for l in tail.splitlines() if " ERROR " in l or "Traceback" in l or "CRITICAL" in l]
except OSError: out["log_errors"] = []
print(json.dumps(out, ensure_ascii=False, default=str))
'''


def drop_worktree(root, path):
    """删自己建的临时 worktree：只删这一个，不 prune（沙箱里看不到别的工作树）。"""
    subprocess.run(["git", "-C", str(root), "worktree", "remove", "--force", str(path)], capture_output=True)
    shutil.rmtree(path, ignore_errors=True)


def index(view):
    """{成员的介绍: [这一版叫它的名字…]}。"""
    out = {}
    for n, m in view["members"].items(): out.setdefault(m["tag"], []).append(n)
    return out


def rec(view, tag):
    """view 里介绍是 tag 的那个成员的记录；没有或不止一个都算没有。"""
    hit = index(view).get(tag) or []
    return view["members"][hit[0]] if len(hit) == 1 else {}


def member_problems(before, after):
    """退回前后比成员：人一个不少不多不变两个，档案、上级、下级、线、主负责人都跟原来那个人。空串是这一版认不出那是谁。"""
    bad, bi, ai = [], index(before), index(after)
    for tag in sorted(set(bi) | set(ai)):
        if len(bi.get(tag, [])) != 1 or len(ai.get(tag, [])) != 1:
            bad.append(f"成员“{tag}”：退回前是 {bi.get(tag, [])}，上一版读成 {ai.get(tag, [])}（少了、多了，或者一个成员成了两个）"); continue
        b, a = before["members"][bi[tag][0]], after["members"][ai[tag][0]]
        for k in ("status", "project", "repo", "line", "title", "template", "agent", "session", "is_lead", "can_lead", "lines"):
            if b[k] != a[k]: bad.append(f"成员“{tag}”的 {k}：退回前 {b[k]!r}，上一版读成 {a[k]!r}")
        if not a["parent"] or b["parent"] != a["parent"]: bad.append(f"成员“{tag}”的上级：退回前是“{b['parent']}”，上一版读成“{a['parent']}”")
        if "" in a["children"] or b["children"] != a["children"]: bad.append(f"成员“{tag}”的下级：退回前 {b['children']}，上一版读成 {a['children']}")
    for p in sorted(set(before["leads"]) | set(after["leads"])):
        if not after["leads"].get(p) or before["leads"].get(p) != after["leads"].get(p):
            bad.append(f"项目 {p} 的主负责人：退回前是“{before['leads'].get(p)}”，上一版读成“{after['leads'].get(p)}”")
    lb = {(x[0], x[1]): x[2:] for x in before["lines"]}; la = {(x[0], x[1]): x[2:] for x in after["lines"]}
    for k in sorted(set(lb) | set(la)):
        if k not in la or k not in lb:
            bad.append(f"线 {k[0]}/{k[1]}：退回前{'有' if k in lb else '没有'}，上一版读成{'有' if k in la else '没有'}"); continue
        if not la[k][0] or lb[k] != la[k]: bad.append(f"线 {k[0]}/{k[1]} 的负责人：退回前是“{lb[k][0]}”，上一版读成“{la[k][0]}”")
    return bad


def task_problems(before, after):
    """退回前后比任务：一个不少，状态不变，归的还是原来那个成员，派活人也还是。"""
    bad, b, a = [], {x["id"]: x for x in before["tasks"]}, {x["id"]: x for x in after["tasks"]}
    for i in sorted(set(b) | set(a)):
        if i not in a: bad.append(f"任务 {b[i]['ref']}（{b[i]['title']}）：退回后上一版读不到了"); continue
        if i not in b: bad.append(f"退回后多出一个任务 {a[i]['ref']}"); continue
        for k in ("status", "title", "thing", "project", "mine"):
            if b[i][k] != a[i][k]: bad.append(f"任务 {b[i]['ref']} 的 {k}：退回前 {b[i][k]!r}，上一版读成 {a[i][k]!r}")
        if b[i]["mine"] and (not a[i]["owner"] or b[i]["owner"] != a[i]["owner"]):
            bad.append(f"任务 {b[i]['ref']}（{b[i]['title']}）：退回前归“{b[i]['owner']}”，上一版读成归“{a[i]['owner']}”")
        if b[i]["by"] and (not a[i]["by"] or b[i]["by"] != a[i]["by"]):
            bad.append(f"任务 {b[i]['ref']} 的派活人：退回前是“{b[i]['by']}”，上一版读成“{a[i]['by']}”")
        if a[i]["scope_ok"] is False: bad.append(f"任务 {b[i]['ref']} 的范围文件上一版读不到")
    return bad


def trigger_problems(before, after):
    """退回前后比触发器（定时、外部事件）：一个不少，启停不变，挂的还是原来那个成员。"""
    bad = []
    for kind, keys in (("schedule", ("status", "when", "session")), ("source", ("status", "source"))):
        b = {x["ref"]: x for x in before["triggers"][kind]}; a = {x["ref"]: x for x in after["triggers"][kind]}
        for r in sorted(set(b) | set(a)):
            if r not in a or r not in b:
                bad.append(f"{kind} 触发器 {r}：退回前{'有' if r in b else '没有'}，上一版读成{'有' if r in a else '没有'}"); continue
            for k in keys:
                if b[r][k] != a[r][k]: bad.append(f"{kind} 触发器 {r} 的 {k}：退回前 {b[r][k]!r}，上一版读成 {a[r][k]!r}")
            if not a[r]["owner"] or b[r]["owner"] != a[r]["owner"]:
                bad.append(f"{kind} 触发器 {r}：退回前挂在“{b[r]['owner']}”身上，上一版读成挂在“{a[r]['owner']}”身上")
    return bad


def perm_problems(before, after):
    """退回前后比已批的项目外权限：成员手里已批的不变、实际能用不变，申请记录还指着原来那个成员。"""
    bad, bi, ai = [], index(before), index(after)
    for tag in sorted(set(bi) & set(ai)):
        b, a = rec(before, tag), rec(after, tag)
        for k in ("approved", "effective"):
            if b and a and b[k] != a[k]: bad.append(f"“{tag}”的 {k}：退回前 {b[k]}，上一版读成 {a[k]}")
    b = {x["id"]: x for x in before["approvals"]}; a = {x["id"]: x for x in after["approvals"]}
    for i in sorted(set(b) | set(a)):
        if i not in a or i not in b:
            bad.append(f"权限申请 {i}：退回前{'有' if i in b else '没有'}，上一版读成{'有' if i in a else '没有'}"); continue
        if b[i]["status"] != a[i]["status"] or b[i]["want"] != a[i]["want"]: bad.append(f"权限申请 {i}：退回前 {b[i]}，上一版读成 {a[i]}")
        if not a[i]["owner"] or b[i]["owner"] != a[i]["owner"]: bad.append(f"权限申请 {i}：退回前是“{b[i]['owner']}”的，上一版读成“{a[i]['owner']}”的")
    return bad


def old_view_problems(after):
    """上一版自己的看法：名单里有每个在岗成员、详情看得出来、名字开头的话认得是直达。"""
    bad = []
    act = sorted(n for n, m in after["members"].items() if m["status"] == "active")
    for k in ("members", "member_list"):
        for n in act:
            if n not in (after["texts"].get(k) or ""): bad.append(f"上一版的 {k} 名单里没有 {n}")
    for n, ok in (after["texts"].get("show") or {}).items():
        if not ok: bad.append(f"上一版 member --do show 认不出 {n}")
    for n in act:
        if after["routes"].get(n) != ["member", n]: bad.append(f"上一版的直达不认 {n}：{after['routes'].get(n)}")
    return bad


class PrevVersion:
    """成员键进来之前的代码：每个测试类用 git worktree 把 release_before('5.1.0') 检出到一个临时目录，类跑完删掉。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = TB.release_before('5.1.0', UNDER)
        prev = Path(tempfile.mkdtemp(prefix="yb-prev-")).resolve()
        cls.addClassCleanup(drop_worktree, UNDER, prev)
        r = subprocess.run(["git", "-C", str(UNDER), "worktree", "add", "--detach", str(prev), ref], capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(f"没法把 {ref} 检出成上一个版本（{UNDER}）：{(r.stderr or r.stdout).strip()[-400:]}")
        cls.prev = prev


class Base(PrevVersion, MT.Base):
    def setUp(self):
        # 被测版本的代码：夹具按 test_accept_flow 的 ROOT、APP 铺实例，YB_UNDER_TEST 给了就换成它
        for mod, key, val in ((A, "ROOT", UNDER), (A, "APP", UNDER / "app"), (TB, "ROOT", UNDER), (TB, "TEMPLATES", UNDER / "app")):
            self.addCleanup(setattr, mod, key, getattr(mod, key)); setattr(mod, key, val)
        super().setUp()
        self.assertTrue((UNDER / "scripts" / "scaffold.py").is_file(), f"YB_UNDER_TEST 不是仓库目录：{UNDER}")
        self.t.T["members"] = {"max_subs": 40}   # 名下下级的默认上限是 8：这里一次建十来个成员，新名字被拒只能是名字的缘故，不是撞了人数上限
        self.octx = {"by": "主控", "project": "", "write": True, "notify": lambda s: None, "creator": {"owner": True, "private": True, "name": "小王", "origin": {"channel": "feishu", "key": "p2p:oc_p", "chat_type": "p2p"}}}
        self.ro = {"by": "主控", "project": "", "write": False, "creator": {}}
        self.n = 0

    # ---- 升级、退回：拿那一版的 scaffold 重铺实例 ----
    def lay(self, root):
        r = subprocess.run([sys.executable, str(root / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"], capture_output=True, text=True, env=self.e.env, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout[-600:] + r.stderr[-600:])
        meta = json.loads((self.e.inst / "yonty-bot.json").read_text(encoding="utf-8"))
        self.assertEqual(os.path.realpath(meta["source"]), str(root), "实例换过去的那一版不对")

    def to_prev(self):
        """实例换成上一版的代码，返回它的 tasks 模块（跟夹具加载 bridge.py 是同一个办法：按路径加载）。"""
        self.lay(self.prev)
        spec = importlib.util.spec_from_file_location("yb_prev_" + uuid.uuid4().hex[:8], self.e.inst / "tasks.py")
        tk = importlib.util.module_from_spec(spec); spec.loader.exec_module(tk)
        tk.members.migrate(tk._me()); tk.members.migrate5(tk._me())   # 上一版的服务起来时做的迁移：升级前的实例早跑过了
        self.old = tk
        return tk

    def old_add(self, name, **kw):
        """用上一版的代码建成员（旧规则：1–20 个字符，只差大小写、全半角的也收）。介绍和头衔里各带一个只属于它的记号，之后认人靠它。"""
        code = uuid.uuid4().hex[:8]
        kw.setdefault("intro", f"旧成员{code}"); kw.setdefault("title", f"旧头衔{code}"); kw.setdefault("objective", "把活做好")
        ok, msg = self.old.members.command(self.old._me(), "member", dict(kw, do="add", name=name, repo=str(self.e.repo)), self.octx)
        self.assertTrue(ok, msg)
        return self.old.members.get(self.old._me(), name)

    def old_fire(self, name, title):
        """用上一版的代码给成员起一轮对话（升级前就在它名下的任务）。"""
        me = self.old._me()
        origin = {"channel": "feishu", "chat_id": "oc_p", "chat_type": "p2p", "message_id": "om_" + uuid.uuid4().hex[:6], "key": "p2p:oc_p"}
        t = self.old.members.fire(me, self.old.members.get(me, name), title, "旧版起的对话轮", origin,
                                  extra={"requester": {"channel": "feishu", "id": A.OWNER, "name": "小王", "owner": True}, "chat": True})
        self.old.update(t["id"], status="running", turn=1, launched=time.time())
        return t

    def old_trigger(self, name, when):
        ok, msg = self.old.members.command(self.old._me(), "trigger", {"do": "add", "member": name, "when": when, "session": "接着", "text": "看一眼数据"}, self.octx)
        self.assertTrue(ok, msg)

    def upgrade(self):
        """升到被测版本：重铺实例，再像服务起来那样做一遍迁移。"""
        self.lay(UNDER)
        if hasattr(self.b, "migrate_start"): self.b.migrate_start()

    # ---- 主人、主负责人在手上的入口 ----
    def say(self, text, **kw):
        """主人在私聊里发一句，返回服务回的话。"""
        n0 = len(self.e.sent)
        self.b.dispatch(self.e.ev(text, **kw)); self.e.drain()
        return "\n".join(c for a, _, c in self.e.sent[n0:] if a == "reply")

    def add(self, name=None, *extra, ok=True, **kw):
        """主负责人在自己的任务里建成员（tasks.py member --do add，真的子进程、经身份套接字）。不给名字是让服务自己起。"""
        args = ["member", "--do", "add", "--repo", str(self.e.repo), "--intro", kw.pop("intro", "新成员"), "--objective", "把活做好", *extra]
        if name is not None: args += ["--name", name]
        rec = self.go(*args)
        if ok: self.assertTrue(rec["ok"], rec)
        return rec

    def tag(self, name):
        """档案里叫这个名字的成员的介绍（夹具自己的看法，走 members.get）。它只用来认没改过名的老名字：
        改名后的名字档案里存在哪个键是实现自己的事（约定 8 允许旧版显示回原来的名字），认人走公开的 shown_tag。"""
        return (self.mem(name) or {}).get("intro") or ""

    def shown(self, name):
        ok, text = self.M.command(self.me, "member", {"do": "show", "name": name}, self.ro)
        return bool(ok), text or ""

    @staticmethod
    def heads(text, name):
        """回话是不是以名字 name 开头（约定 3：成员详情跟名单一样以名字开头；开头的项目符号、加粗记号不算，Amy2 也不算以 Amy 开头）。"""
        return bool(re.match(r"\s*[·\-\*\s]*\**" + re.escape(name) + r"(?!\w)", text))

    def shown_tag(self, name):
        """公开办法认人：member --do show --name name，拿回话里的记号对在岗成员的介绍（记号在介绍里，头衔里也有一份）。认不出、对上不止一个，返回空串。"""
        ok, text = self.shown(name)
        if not ok: return ""
        hit = {m["intro"] for m in self.M.live(self.me) if m.get("intro") and (m["intro"] in text or m["intro"].replace("旧成员", "旧头衔", 1) in text)}
        return next(iter(hit)) if len(hit) == 1 else ""

    def shown_as(self, name, tag, head=False):
        """member --do show --name name 认出来的那个成员，介绍或头衔里带着 tag 的记号。
        head=True 还要求回话以 name 开头：断定“没有叫这个名字的成员”时用，认不出名字的回话里就算提到了别的成员也不算。"""
        ok, text = self.shown(name)
        return bool(ok) and (not head or self.heads(text, name)) and (tag in text or tag.replace("旧成员", "旧头衔", 1) in text)

    def rename_fields(self):
        """操作表里 member 命令中管改名的字段（约定 4 的第二种写法：现有成员设置命令加改名字段）。"""
        args = (self.t.ops.OPS.get("member") or {}).get("args") or {}
        hit = [k for k in ("rename", "new-name") if k in args]
        return hit + [k for k, a in args.items() if k not in hit and k not in ("name", "do") and re.search(r"改名|新名字|新的名字", str((a or {}).get("help") or ""))]

    def rename(self, old, new, tag=""):
        """主人给成员改名，返回 (成了没有, 交上去没有, 服务回的话)。约定 4 让实现二选一：/member rename 旧 新，或 member --do set 加改名字段，这里两种都认。
        成没成看“新名字下认出来的是原来那个成员”（公开办法：member --do show），不看档案里的名字存在哪个键。
        tag 是这个成员的介绍，调用方手里有就传进来（改过名的成员用新名字去查档案未必查得到）；没传就现认。带空白的新名字斜杠命令写不下，只走 member --do set。"""
        tag = tag or self.shown_tag(old) or self.tag(old)
        self.assertTrue(tag, f"改名前没有叫 {old} 的在岗成员")
        said, sent, tried = "", False, []
        if not re.search(r"\s", new):
            tried.append("/member rename"); sent = True; said = self.say(f"/member rename {old} {new}")
            if self.shown_as(new, tag): return True, True, said or "（服务没回话）"
        for f in self.rename_fields():
            tried.append(f"member --do set --{f}"); sent = True
            ok, msg = self.M.command(self.me, "member", {"do": "set", "name": old, f: new}, self.octx)
            if self.shown_as(new, tag): return True, True, msg
        return False, sent, f"试过 {'、'.join(tried) or '（没有能交这个名字的写法）'}；斜杠命令回的是：{said or '（没发）'}"

    def direct(self, name, body, form="colon"):
        """主人在私聊里对 name 说 body：colon 是“name：body”，at 是“@name body”，talk 是先发 /talk name 进对话中、再不带前缀说。
        返回 (落到哪个成员的介绍, 任务)，没落到成员身上测试当场红（不返回空值）。"""
        n0 = len(self.e.streams)
        self.say({"colon": f"{name}：{body}", "at": f"@{name} {body}", "talk": f"/talk {name}"}[form])
        if form == "talk": self.say(body)
        self.assertEqual(len(self.e.streams), n0, "直达的话不经过主控")
        hit = [t for t in self.t.all_tasks() if any(x["kind"] == "指令" and x["text"] == body for x in self.t.inbox_items(t["id"]))]
        self.assertEqual(len(hit), 1, f"这句原话该落进一个任务的收件箱，找到 {len(hit)} 个")
        return (self.M.of_task(self.me, hit[0]) or {}).get("intro") or "", hit[0]

    def unique(self, why="看看这件事"):
        self.n += 1
        return f"{why}（第{self.n}句）"

    # ---- 用实例此刻指着的那版代码读实例 ----
    def read(self, boot=False, probe=None):
        args = [sys.executable, "-c", READER, str(self.e.inst), "boot" if boot else "noboot", json.dumps(probe or {}, ensure_ascii=False)]
        r = subprocess.run(args, capture_output=True, text=True, env=self.e.clean_env(), cwd=str(self.e.inst), timeout=240)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + "\n" + r.stderr[-4000:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def state_problems(self):
        """实例 state/ 下的 JSON、JSONL 都读得出来（哪一版写的都算）。"""
        bad = []
        for p in sorted((self.e.inst / "state").rglob("*")):
            if p.is_symlink() or not p.is_file() or p.suffix not in (".json", ".jsonl"): continue
            try:
                text = p.read_text(encoding="utf-8")
                for line in (text.splitlines() if p.suffix == ".jsonl" else [text]):
                    if line.strip(): json.loads(line)
            except (OSError, ValueError) as e: bad.append(f"state/{p.relative_to(self.e.inst / 'state')}：{e}")
        return bad


class FixtureNames(unittest.TestCase):
    def test_names_have_the_meant_lengths(self):
        """夹具里的名字按字符数算（不按字节）：13、12、20 各就各位，孪生只差全半角。"""
        self.assertEqual([len(x) for x in (LONG13, NEW13)], [13, 13]); self.assertEqual(len(NEW12), 12)
        self.assertEqual([len(x) for x in (LONG20, NEW20)], [20, 20]); self.assertLessEqual(len(MAX2), 12)
        self.assertEqual(("".join(chr(ord(c) - 0xFEE0) for c in WIDE), len(WIDE)), ("Amy", 3))


class OldNames(Base):
    """约定 7：升级前已经有的名字原样保留，直达、改名都认；新规则只管新起的名字和改名后的名字。"""

    OLD = (LONG13, LONG20, "Max", "max", "Amy", WIDE)

    def setUp(self):
        super().setUp()
        self.to_prev()
        for n in self.OLD: self.old_add(n)
        self.old_fire(LONG13, "升级前的对话")
        self.old_trigger(LONG13, "每 30 分钟")
        self.upgrade()

    # ---- 老名字原样保留、继续可用（main 上也该绿） ----
    def test_old_names_are_kept_verbatim(self):
        """长名字（13、20 个字符）、只差大小写的一对、只差全半角的一对：升级后不改名、不合并、不少人。"""
        names = {m["name"] for m in self.M.live(self.me)}
        for n in self.OLD: self.assertIn(n, names, f"升级后老名字 {n} 不见了")
        self.assertEqual(len(names), len(self.OLD) + 1, "加上主负责人，没有多出成员")
        for n in self.OLD: self.assertEqual(self.mem(n)["name"], n)
        for text in (self.say("/members 全部") + self.say("/members all"), json.dumps(self.go("member", "--do", "list"), ensure_ascii=False)):
            for n in self.OLD: self.assertIn(n, text)

    def test_old_names_still_work_in_member_commands(self):
        """老名字继续可用：详情、改头衔、挂触发器、派活，写老名字都认（长名字、只差大小写和全半角的两对都试）。"""
        for n in self.OLD: self.assertTrue(self.shown_as(n, self.tag(n)), f"member --do show 认不出老名字 {n}")
        for n in (LONG13, "max", WIDE):
            self.assertTrue(self.go("member", "--do", "set", "--name", n, "--title", "升级后改的头衔")["ok"], n)
            self.assertEqual(self.mem(n)["title"], "升级后改的头衔")
        self.assertTrue(self.go("trigger", "--do", "add", "--member", LONG13, "--when", "每 45 分钟", "--session", "新开", "--name", "升级后挂的定时", text="再看一眼")["ok"])
        self.dispatch("给长名字成员的活", "--member", LONG20)
        self.assertEqual((self.M.of_task(self.me, self.made("给长名字成员的活")) or {}).get("intro"), self.tag(LONG20), "派给老名字的活归它")

    def test_direct_reaches_old_long_names(self):
        """直达认老名字：“长名字：…”、“@长名字 …”、/talk 长名字 之后不带前缀说，都送到那个成员，不经过主控；升级前挂在它名下的任务和触发器还在。"""
        for n, form in ((LONG13, "colon"), (LONG20, "at"), (LONG13, "talk")):
            self.assertEqual(self.direct(n, self.unique(), form)[0], self.tag(n), f"{n}（{form}）")
        old = [t for t in self.t.all_tasks() if t["title"] == "升级前的对话"]
        self.assertEqual(len(old), 1); self.assertEqual((self.M.of_task(self.me, old[0]) or {}).get("intro"), self.tag(LONG13))
        self.assertIn(LONG13, json.dumps(self.go("trigger", "--do", "list"), ensure_ascii=False))

    def test_direct_tells_old_twins_apart(self):
        """只差大小写（Max、max）、只差全半角（Amy、Ａｍｙ）的老名字：各找各的，不会送到孪生那个。"""
        for n in ("Max", "max", "Amy", WIDE):
            got, t = self.direct(n, self.unique(f"只找 {n}"))
            self.assertEqual(got, self.tag(n), f"对 {n} 说的话没送到 {n}")

    # ---- 改名认老名字（main 上没有改名，这几条红） ----
    def test_rename_accepts_old_long_name(self):
        """/member rename 写老的长名字也认；改完用新名字叫得应，升级前就在它名下的任务跟着走。"""
        tag = self.tag(LONG13)
        ok, sent, why = self.rename(LONG13, "短短")
        self.assertTrue(ok, why)
        self.assertTrue(self.shown_as("短短", tag), "改完以后新名字下该是原来那个成员")
        self.assertEqual(self.direct("短短", self.unique("改名以后叫新名字"))[0], tag)
        old = [t for t in self.t.all_tasks() if t["title"] == "升级前的对话"][0]
        self.assertEqual((self.M.of_task(self.me, old) or {}).get("intro"), tag, "升级前就在它名下的任务跟着走")

    def test_rename_accepts_old_twin_names_exactly(self):
        """老名字里有只差大小写、只差全半角的一对：改名认准写的那个，另一个一动不动。"""
        tags = {n: self.tag(n) for n in ("Max", "max", "Amy", WIDE)}
        for old, new in (("Max", "Maxine"), ("max", "Min"), (WIDE, "Amelia")):
            ok, sent, why = self.rename(old, new); self.assertTrue(ok, f"{old} 改成 {new}：{why}")
            self.assertTrue(self.shown_as(new, tags[old]), f"{new} 下面该是原来叫 {old} 的成员")
            self.assertEqual(self.direct(new, self.unique())[0], tags[old])
        self.assertTrue(self.shown_as("Amy", tags["Amy"]), "没让改的那个还是它")

    # ---- 新起的名字守新规则（main 上没有新规则，这几条红） ----
    def test_new_name_is_1_to_12_characters(self):
        """新起的名字 1–12 个字符收，13 个、20 个不收，不收要说明原因。"""
        for good in ("X", NEW12): self.assertTrue(self.add(good)["ok"], good)
        for bad in (NEW13, NEW20):
            rec = self.add(bad, ok=False)
            self.assertFalse(rec["ok"], f"{len(bad)} 个字符的新名字 {bad} 不该收：{rec}")
            self.assertTrue(rec.get("error") or rec.get("msg"), "不收要说明原因")
            self.assertIsNone(self.mem(bad), f"{bad} 不该建出来")

    def test_new_name_has_no_space_at_hash_or_slash(self):
        """新起的名字不带空白和 @、#、/。"""
        self.assertTrue(self.add("ab")["ok"], "对照：普通的名字能建")
        for bad in ("a b", "a@b", "a#b", "a/b"):
            rec = self.add(bad, ok=False)
            self.assertFalse(rec["ok"], f"新名字 {bad!r} 不该收：{rec}"); self.assertIsNone(self.mem(bad), f"{bad!r} 不该建出来")

    def test_new_name_cannot_differ_only_by_case_or_width(self):
        """新起的名字不能和在岗的成员只差大小写或全半角：对方是升级前就有的（Max、max、Amy、Ａｍｙ）也一样，新建的（Bob）也一样。"""
        for bad in ("MAX", "ｍａｘ", "AMY", "ａｍｙ"):
            rec = self.add(bad, ok=False)
            self.assertFalse(rec["ok"], f"新名字 {bad} 只差大小写或全半角，不该收：{rec}"); self.assertIsNone(self.mem(bad))
        self.assertTrue(self.add("Bob")["ok"], "对照：不相干的名字能建")
        for bad in ("bob", "Ｂｏｂ"):
            rec = self.add(bad, ok=False)
            self.assertFalse(rec["ok"], f"新名字 {bad} 只差大小写或全半角，不该收：{rec}"); self.assertIsNone(self.mem(bad))

    def test_rename_to_a_name_breaking_new_rules_is_rejected(self):
        """改名后的名字守新规则：超 12 个字符、带 @、跟别人只差大小写或全半角、已被别人占用，都拒，拒了原名不动。
        带空白的名字斜杠命令写不下，只有 member --do set 那种写法在的时候才交得上。"""
        tag = self.tag("Max")   # 记号在改名前取好，带着走：改过名以后再拿新名字去查档案，是实现自己的事
        ok, sent, why = self.rename("Max", "Maxine", tag); self.assertTrue(ok, f"对照：合规的名字改得动。{why}")
        self.assertTrue(self.shown_as("Maxine", tag), "对照：改完以后新名字下是原来那个成员")
        for bad in (NEW13, "Ma@x", "Ma#x", "Ma/x", "MAX", "Ｍａｘ", "ＡＭＹ", "max", "Amy"):
            ok, sent, why = self.rename("Maxine", bad, tag)
            self.assertTrue(sent, why); self.assertFalse(ok, f"把 Maxine 改成 {bad!r} 不该成：{why}")
            self.assertTrue(self.shown_as("Maxine", tag), f"改成 {bad!r} 被拒以后原名不动")
            self.assertFalse(self.shown_as(bad, tag, head=True), f"改成 {bad!r} 不该生效")
        if self.rename_fields():
            ok, sent, why = self.rename("Maxine", "Ma x", tag)
            self.assertTrue(sent); self.assertFalse(ok, f"把 Maxine 改成带空白的名字不该成：{why}")
            self.assertTrue(self.shown_as("Maxine", tag), "改成带空白的名字被拒以后原名不动")


class Rollback(Base):
    """约定 8：升级到被测版本、改过名字、建过新成员、派过任务、加过触发器以后，退回上一个版本，它读得懂所有状态。"""

    def setUp(self):
        super().setUp()
        self.to_prev()
        shared = self.e.work / "shared"; shared.mkdir(exist_ok=True)
        self.old_add("Max", line="增长", intro=OLD_MAX, read=str(shared))   # 升级前就批过的项目外权限
        pend = self.old.members.pending_ids(self.old._me())
        self.assertEqual(len(pend), 1, "升级前建带项目外权限的成员，应该有一条申请等主人批")
        self.assertIn("批了", self.old.members.approve(self.old._me(), pend[0], True))
        self.old_add(LONG13); self.old_add("max")
        self.old_fire("Max", "升级前的对话")
        self.old_trigger("Max", "每 30 分钟")
        self.upgrade()

    def fresh(self):
        """被测版本带没带这次的改动（议题 #134）。两个信号有一个就算带了：建成员不给名字服务自己起（约定 2）；13 个字符的新名字被拒（约定 7）。
        main 上两样都没有。探这一下会建出一个成员：带了改动的是自动起名的那位（名字从名字表来，可能是任何人名），
        没带的是 13 个字符的长名字成员（旧规则本来就收）。返回 (带了没有, 自动起出来的名字或空串)。"""
        auto = self.add(None, intro=AUTO, ok=False)
        long = self.add(NEW13, ok=False)
        named = next((m["name"] for m in self.M.live(self.me) if m.get("intro") == AUTO), "") if auto["ok"] else ""
        return (bool(auto["ok"]) or not long["ok"]), named

    def evolve(self, lead_rename=False):
        """在被测版本上过日子：改名、建新成员、派任务、加触发器、批项目外权限。返回记下的事实。
        带了这次改动的被测版本，“改过名字”就要真改，改不成当场红；main 上改不了名，其余几样照样走。"""
        fresh, auto = self.fresh()
        f = {"renamed": False, "who": "Max"}
        if fresh:
            ok, sent, why = self.rename("Max", MAX2)
            self.assertTrue(ok, f"被测版本上改不了名：{why}")
            f.update(renamed=True, who=MAX2)
        self.assertTrue(self.add(LIN, intro=NEW_LIN)["ok"])
        self.dispatch("升级后给它的活", "--member", f["who"]); self.t_who = self.made("升级后给它的活")["id"]
        self.dispatch("给新成员一的活", "--member", LIN)
        if auto: self.dispatch("给自动起名成员的活", "--member", auto)
        self.assertTrue(self.go("trigger", "--do", "add", "--member", f["who"], "--when", "每 45 分钟", "--session", "新开", "--name", "升级后挂的定时", text="定时看一眼")["ok"])
        self.assertTrue(self.go("trigger", "--do", "add", "--member", LIN, "--when", "每 45 分钟", "--name", "新成员一的定时", text="再看一眼")["ok"])
        for c in (self.b.CFG, self.t.CFG): c["webhook"] = {"sources": {"gh": {"kind": "hmac", "secret": "s" * 32}}}
        self.assertTrue(self.go("trigger", "--do", "add", "--member", LIN, "--source", "gh", "--match", "@me", "--session", "接着", text="有人提到就回")["ok"])
        had = set(self.M.pending_ids(self.me))
        self.assertTrue(self.add(BOB, "--devices", "testbox", "--why", "要用测试盒子", intro=NEW_BOB)["ok"])
        new = set(self.M.pending_ids(self.me)) - had
        self.assertEqual(len(new), 1, "建带项目外权限的成员，应该有一条申请等主人批")
        self.say(f"/approve {new.pop()}")
        self.assertIn("testbox", self.M.effective(self.me, self.mem(BOB))["devices"])
        if lead_rename and fresh:
            ok, sent, why = self.rename(LEAD, LEAD2); self.assertTrue(ok, why)
            self.assertEqual((self.M.lead_of(self.me, "proj") or {}).get("intro"), "测试用的项目负责人", "改了名的主负责人还是这个项目的主负责人")
        return f

    def rollback(self):
        """记下退回前的样子（被测版本自己读），退回上一版，让它像服务重启那样起来、读一遍。两遍都要读得出来。"""
        self.e.drain()
        self.before = self.read()
        self.assertEqual(self.before["errors"], {}, "被测版本读不出自己的状态")
        self.lay(self.prev)
        self.after = self.read(boot=True, probe={"tag": OLD_MAX, "text": "回滚以后主人又说的一句"})
        self.assertEqual(self.after["errors"], {}, "上一版读不懂")

    # ---- main 对 main 也该绿的几条：升级后的每一样都走一遍 ----
    def test_members_and_their_records_survive_rollback(self):
        """成员一个不少不多：档案、上级、下级、线、主负责人都还是原来那个人；上一版的名单、详情、直达都认。"""
        self.evolve(); self.rollback()
        self.assertTrue(6 <= len(self.before["members"]) <= 8, "升级前 4 个，升级后新建 2 个起")
        self.assertEqual(member_problems(self.before, self.after), [])
        self.assertEqual(old_view_problems(self.after), [])

    def test_tasks_survive_rollback_and_stay_with_their_member(self):
        """任务一个不少：状态不变，归的还是原来那个成员，派活人也还是；新版本派的任务，上一版按它显示的名字找得到人。"""
        self.evolve(); self.rollback()
        self.assertEqual(task_problems(self.before, self.after), [])
        self.assertIn(self.t_who, {x["id"] for x in self.before["tasks"]}, "被测版本派的那个任务要先在")
        d = self.after["deliver"]
        self.assertIn(d["status"], ("inbox", "resumed", "dup"), f"退回后主人对它说话，没落进它自己的任务：{d}")
        self.assertEqual(d["tag"], OLD_MAX)
        self.assertIn(d["task"], {x["id"] for x in self.before["tasks"]}, "这句话该落进退回前就有的任务，不该另起一个")

    def test_triggers_survive_rollback_and_stay_on_their_member(self):
        """定时触发器、外部事件触发器一个不少：启停不变，挂的还是原来那个成员。"""
        self.evolve(); self.rollback()
        self.assertEqual(len(self.before["triggers"]["schedule"]), 3, "升级前一条、升级后两条")
        self.assertEqual(len(self.before["triggers"]["source"]), 1)
        self.assertEqual(trigger_problems(self.before, self.after), [])

    def test_approved_permissions_survive_rollback(self):
        """已批的项目外权限（升级前批的、升级后批的）都在成员手里，实际能用；申请记录还指着原来那个成员。"""
        self.evolve(); self.rollback()
        self.assertIn(str(self.e.work / "shared"), rec(self.before, OLD_MAX)["effective"]["read"], "升级前批的读权限先要在")
        self.assertEqual(rec(self.before, NEW_BOB)["approved"]["devices"], ["testbox"], "升级后批的设备权限先要在")
        self.assertEqual(perm_problems(self.before, self.after), [])

    def test_previous_version_boots_and_reads_without_rewriting(self):
        """上一版起来（做迁移）不报错，不改任何状态文件；每个 JSON、JSONL 都读得出来。"""
        self.evolve(); self.rollback()
        self.assertEqual(self.after["log_errors"], [], "上一版启动、读的时候报了错")
        self.assertEqual(self.after["boot_changed"], [], "上一版一起来就改了状态文件")
        self.assertEqual(self.state_problems(), [])

    # ---- 约定 8 的“改过名字”：带了这次改动的被测版本上成员和主负责人都真改名 ----
    def test_after_renames_previous_version_still_finds_everyone(self):
        """成员和主负责人都改过名字再退回：上一版读得懂，成员、任务、触发器、权限谁都没丢、没认错。
        被测版本没带这次改动的（main）改不了名，这条就是把上面几样合起来再走一遍。"""
        self.evolve(lead_rename=True)
        self.rollback()
        for probs in (member_problems, task_problems, trigger_problems, perm_problems):
            self.assertEqual(probs(self.before, self.after), [])
        self.assertEqual(old_view_problems(self.after), [])
        self.assertEqual(self.after["boot_changed"], []); self.assertEqual(self.after["log_errors"], [])
        d = self.after["deliver"]
        self.assertIn(d["status"], ("inbox", "resumed", "dup"), f"退回后主人对改过名的成员说话，没落进它自己的任务：{d}")
        self.assertEqual(d["tag"], OLD_MAX)


if __name__ == "__main__":
    unittest.main()
