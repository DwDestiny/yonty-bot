"""受控箱外合并核心 app/merge_pr.py 的纯单测：不起实例、不连平台、不调真 perms。

Input:  假平台（登记表里只有它一个，记每次 mr_info / merge_mr 调用）、假 perms 桩（ask_mergepr 三种回法、finish_auto_exec 记收口）、假 tk（真 i18n 文案、临时目录当受控主仓）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。平台层和审批层的真件在并行件里，这里只钉核心逻辑和边界：资格与任务链、纯只读规则判定、--pr/--repo 解析、三个业务入口的回执和收口。
用法：python3 -m unittest tests.test_merge_pr_core
"""
import importlib.util
import os
import re
import sys
import tempfile
import types
import unittest
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


I18N = _load("yb_merge_pr_core_i18n", ROOT / "app" / "i18n.py")
MP = _load("yb_merge_pr_core", ROOT / "app" / "merge_pr.py")
HOST = "git.example.test"


@dataclass(frozen=True)
class RepoRef:
    platform: str
    host: str
    path: str
    slug: str
    web_url: str = ""
    clone_url: str = ""


@dataclass(frozen=True)
class MRLink:
    repo: RepoRef
    number: str
    url: str = ""


@dataclass(frozen=True)
class Caps:
    merge_request_merge: bool = True


class MrMergeError(ValueError):
    """照平台层的 MrMergeError 抄形状：why 原因码、detail 平台原话、code 状态码、state 平台状态。"""
    def __init__(self, why, detail="", code="", state=""):
        super().__init__(detail or why)
        self.why, self.detail, self.code, self.state = why, detail, code, state


class FakePlatform:
    name, host, secret_name, caps = "fakehub", HOST, "fakehub_token", Caps()

    def __init__(self):
        self.calls, self.states, self.head, self.target, self.last = [], {}, "a" * 40, "main", ""   # states: 每个合并请求各自的状态，缺省 open
        self.info_why, self.info_why_after, self.merge_why, self.state_after_timeout = "", "", "", None
        self.enabled_flag, self.probe_run = True, False   # probe_run: 照真平台那样经注入的执行器起程序（run 是 None 就起不了）
        self.run_calls, self.info_why_seq = [], []   # info_why_seq: 依次消耗的 mr_info 异常原因码

    def enabled(self, cfg): return self.enabled_flag

    def parse_remote(self, url):
        m = re.match(r"^https://" + re.escape(HOST) + r"/([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url or "")
        return RepoRef(self.name, HOST, m.group(1), m.group(1).split("/")[-1]) if m else None

    def parse_mr_url(self, url):   # 照真平台的正则抄：host 后面直接是 /，不认端口
        m = re.match(r"^https://" + re.escape(HOST) + r"/([\w.-]+/[\w.-]+)/pull/(\d+)/?$", url or "")
        ref = self.parse_remote("https://" + HOST + "/" + m.group(1)) if m else None
        return MRLink(ref, m.group(2), url) if ref else None

    def _run(self, run, link):
        if not self.probe_run: return
        if run is None: raise MrMergeError("no_tool", "no runner injected")
        self.run_calls.append(run(["gh", "api", "info", link.number], capture_output=True, text=True))

    def _info(self, link, state):
        return types.SimpleNamespace(platform=self.name, repo=link.repo, number=link.number, title="标题",
                                     url=link.url or f"https://{HOST}/{link.repo.path}/pull/{link.number}", state=state, draft=False,
                                     source="feat", target=self.target, head_sha=self.head, raw={})

    def mr_info(self, link, run=None, cfg=None, token=""):
        self.calls.append(("mr_info", link.number, token))
        if self.info_why_seq: raise MrMergeError(self.info_why_seq.pop(0), "plat info")
        if self.info_why: raise MrMergeError(self.info_why, "plat info")
        after_merge, self.last = self.last == "merge", "info"   # 上一次调用是 merge_mr：这是合并后的自查
        if after_merge and self.info_why_after: raise MrMergeError(self.info_why_after, "plat recheck")
        if after_merge and self.merge_why == "timeout" and self.state_after_timeout is not None:
            return self._info(link, self.state_after_timeout)   # 超时后的自查看到的
        self._run(run, link)
        return self._info(link, self.states.get(link.number, "open"))

    def merge_mr(self, link, head_sha=None, target=None, method="", delete_branch=False, run=None, cfg=None, token=""):
        self.calls.append(("merge_mr", link.number, head_sha, target, method, delete_branch, token))
        self.last = "merge"
        if method not in ("merge", "squash", "rebase"): raise MrMergeError("bad_reply", f"bad method {method!r}")   # 照真平台：空串、别的写法都不收
        if self.merge_why: raise MrMergeError(self.merge_why, "plat said no")
        self._run(run, link)
        self.states[link.number] = "merged"
        return {"ok": True}


class FakePerms:
    PROJECT = "项目:"

    def __init__(self):
        self.reqs, self.finished, self.asked, self.seq, self.mode = {}, [], [], 0, "pending"   # mode: pending / auto / reuse / 被顶替旧单的列表
        self.auto_sup = []   # auto 路径同样作废掉的同 (ref, subject) 旧单（ask_mergepr 第三项）

    def ask_mergepr(self, tk, kind, title, lines, exec_, subject="", key="", can_always=True, to=None, by="", channel=""):
        self.asked.append({"kind": kind, "title": title, "lines": list(lines), "exec": exec_, "subject": subject, "key": key,
                           "can_always": can_always, "to": to, "by": by, "channel": channel})
        self.seq += 1
        pid = f"p{self.seq}"
        if self.mode == "reuse": return "reuse", "p7", []
        if self.mode == "auto":   # 已原子写成 executing，等核心模块执行后 finish_auto_exec
            self.reqs[pid] = {"id": pid, "status": "executing", "exec": exec_, "to": to, "subject": subject, "key": key}
            return "auto", {"rule": {"pid": "p0"}, "pid": pid}, list(self.auto_sup)
        self.reqs[pid] = {"id": pid, "status": "pending", "exec": exec_, "to": to, "subject": subject, "key": key}
        return "pending", pid, list(self.mode)

    def finish_auto_exec(self, tk, pid, status, result=""):
        self.finished.append((pid, status, result))
        self.reqs[pid]["status"] = status

    def get(self, tk, pid): return self.reqs.get(pid)

    def _finish(self, tk, pid, **kv):
        self.reqs[pid].update(kv)
        return dict(self.reqs[pid])


class FakeMembers:
    def __init__(self):
        self.rows, self.sibs, self.lead, self.repos = {}, [], "", {}   # repos: 主仓真实路径 -> 项目短名

    def get(self, tk, key): return self.rows.get(key)
    def display(self, m): return m.get("display") or m["name"]
    def is_lead(self, tk, m): return bool(m) and self.lead == m.get("name")

    def lines(self, tk, repo=None, project=None, open_only=False):
        return [s for s in self.sibs if (s.get("line") or {}).get("project") == project and (s["line"].get("open") or not open_only)]

    def line_get(self, tk, repo, name): return next((s for s in self.sibs if s["thing"] == name and s.get("line")), None)
    def container_of_repo(self, tk, repo): return self.repos.get(os.path.realpath(repo), "")
    def container_of_name(self, tk, name): return name
    def repos_of_project(self, tk, proj): return [r for r, c in self.repos.items() if c == proj]
    def active_projects(self, tk): return sorted(set(self.repos.values()))


class FakeTk:
    def __init__(self, platform, perms):
        self.members, self.platform, self.perms = FakeMembers(), platform, perms
        self.platforms = types.SimpleNamespace(PLATFORMS={"fakehub": platform}, MRLink=MRLink, MrMergeError=MrMergeError, ref=platform.parse_remote)
        self.CFG, self.LANG, self.i18n, self.INSTRUCTION_KIND = {}, "zh", I18N, "指令"
        self.decisions, self.unread, self.tasks, self.git_calls, self.sent, self.notified = [], [], {}, [], [], []
        self._psecrets = None

    def tr(self, key, **kw): return I18N.tr("zh", key, **kw)
    def _mod(self, name): return self.perms if name == "perms" else None
    def load(self, tid): return self.tasks.get(tid)
    def inbox_unfetched(self, tid, kind=None): return [x for x in self.unread if x["tid"] == tid and kind in (None, x.get("kind"))]
    def is_system_task(self, t): return bool(t.get("system"))
    def task_initiator(self, t): return t.get("initiator") or {}
    def clean_initiator(self, d): return dict(d) if isinstance(d, dict) and d.get("type") == "human" else {}
    def decide(self, kind, **kv): self.decisions.append((kind, kv))
    def check_repo(self, path): return (os.path.realpath(path), "") if os.path.isdir(path) else (None, "not a repo")

    def git(self, repo, *a):
        self.git_calls.append((repo, a))
        return types.SimpleNamespace(returncode=0, stdout=f"https://{HOST}/org/{os.path.basename(repo)}\n")

    def send_perm(self, x):
        self.sent.append(x)
        return x is not None

    def supersede_notify(self, sup):
        self.notified.append(list(sup))


OWNER_P2P = {"type": "human", "channel": "feishu", "id": "ou_1", "owner": True, "chat_type": "p2p", "chat_id": "oc_1"}
OWNER_GROUP = dict(OWNER_P2P, chat_type="group", chat_id="oc_g")
COWORKER = dict(OWNER_P2P, owner=False, id="ou_2")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.shop = os.path.join(self.tmp.name, "shop")
        os.makedirs(self.shop)
        self.platform, self.perms = FakePlatform(), FakePerms()
        self.tk = FakeTk(self.platform, self.perms)
        self.tk.members.repos[self.shop] = "shop"
        self.tk.members.lead = "Lead"
        self.lead = {"name": "Lead", "status": "active", "project": "shop", "repo": self.shop}
        self.worker = {"name": "Worker", "status": "active", "project": "shop", "repo": self.shop, "line": "feat-x"}
        self.tk.members.rows = {"Lead": self.lead, "Worker": self.worker}
        self.t = {"id": 7, "status": "running", "member": "Lead", "project": "shop", "initiator": OWNER_P2P}
        self.tk.tasks[7] = self.t
        self.url = f"https://{HOST}/org/shop/pull/20"

    def req(self, pr, **kw): return dict({"pr": pr}, **kw)


class Eligibility(Base):
    def test_open_line_in_archive_counts(self):
        self.tk.members.sibs = [{"thing": "feat-x", "line": {"project": "shop", "member": "Worker", "open": True}}]
        self.assertTrue(MP.member_has_open_line(self.tk, self.worker))
        self.assertTrue(MP.member_can_merge(self.tk, self.worker))
    def test_closed_line_archive_is_false_even_with_line_field(self):
        self.tk.members.sibs = [{"thing": "feat-x", "line": {"project": "shop", "member": "Worker", "open": False}}]
        self.assertFalse(MP.member_has_open_line(self.tk, self.worker))
    def test_4x_member_without_archive_counts_as_open(self):
        self.assertTrue(MP.member_has_open_line(self.tk, self.worker))   # 没有 line_get 档案
    def test_no_line_field_and_not_lead_is_false(self):
        self.assertFalse(MP.member_has_open_line(self.tk, {"name": "Noline", "project": "shop"}))
        self.assertFalse(MP.member_can_merge(self.tk, {"name": "Noline", "project": "shop"}))
    def test_lead_temp_legacy_and_retired(self):
        self.assertTrue(MP.member_can_merge(self.tk, self.lead))
        for patch in ({"temp": True}, {"legacy_schedule": True}, {"status": "retired"}):
            self.assertFalse(MP.member_can_merge(self.tk, dict(self.lead, **patch)), patch)
        self.assertFalse(MP.member_can_merge(self.tk, None))
    def test_task_chain_owner_p2p_and_rejections(self):
        self.assertTrue(MP.task_chain_ok(self.tk, self.t))
        self.assertTrue(MP.task_chain_ok(self.tk, dict(self.t, initiator=OWNER_GROUP)))   # 群聊这条链本身合格，拦在 rule_auto_ok 和入口
        self.assertFalse(MP.task_chain_ok(self.tk, dict(self.t, initiator=COWORKER)))
        self.assertFalse(MP.task_chain_ok(self.tk, dict(self.t, schedule={"cron": "0 0 * * *"})))
        self.assertFalse(MP.task_chain_ok(self.tk, dict(self.t, system=True)))   # 外部事件轮：主人后来介入过也算系统轮
        self.assertFalse(MP.task_chain_ok(self.tk, None))


class RuleAuto(Base):
    def setUp(self):
        super().setUp()
        self.tk.members.sibs = [{"thing": "feat-x", "line": {"project": "shop", "member": "Worker", "open": True}}]
        self.t["member"] = "Worker"
        self.spec = {"platform": "fakehub", "host": HOST, "path": "org/shop", "slug": "shop", "number": "20", "url": self.url,
                     "source": "feat", "target": "main", "head_sha": "a" * 40, "method": "", "delete_branch": False,
                     "member": "Worker", "project": "shop", "who": "Worker"}
        self.exec_ = {"type": "mergepr", "spec": self.spec, "ref": "fakehub:org/shop#20"}
        self.key = "merge:fakehub:" + HOST + "/org/shop"
    def ok(self, **kw):
        return MP.rule_auto_ok(self.tk, kw.get("exec_", self.exec_), kw.get("subject", "Worker"), kw.get("to", {"task": 7}), kw.get("key", self.key))
    def test_passes_and_never_touches_platform(self):
        self.assertTrue(self.ok())
        self.assertEqual(self.platform.calls, [])   # 纯只读：mr_info / merge_mr 一次都不调
    def test_group_chain_unread_inbox_and_shape_block_auto(self):
        self.assertFalse(self.ok(exec_={"type": "merge", "spec": self.spec}, to={"task": 7}))
        self.assertFalse(self.ok(exec_={"type": "mergepr", "spec": "x"}))
        self.assertFalse(self.ok(subject="项目:shop"))
        self.t["initiator"] = OWNER_GROUP
        self.assertFalse(self.ok())
        self.t["initiator"] = OWNER_P2P
        self.tk.unread.append({"tid": 7, "kind": "指令", "n": 3})
        self.assertFalse(self.ok())
        self.tk.unread.clear()
        self.t["status"] = "done"
        self.assertFalse(self.ok())
        self.t["status"] = "running"
    def test_repo_key_member_and_platform_block_auto(self):
        self.assertFalse(self.ok(key="merge:fakehub:" + HOST + "/org/other"))
        self.assertFalse(self.ok(exec_=dict(self.exec_, spec=dict(self.spec, path="org/other"))))
        self.t["member"] = "Lead"
        self.assertFalse(self.ok())
        self.t["member"] = "Worker"
        self.worker["status"] = "retired"
        self.assertFalse(self.ok())
        self.worker["status"] = "active"
        self.platform.enabled_flag = False
        self.assertFalse(self.ok())
        self.platform.enabled_flag = True
        self.platform.caps = Caps(merge_request_merge=False)
        self.assertFalse(self.ok())
        self.assertEqual(self.platform.calls, [])


class ParsePr(Base):
    def test_url_and_number_with_default_repo(self):
        platform, link = MP.parse_pr_arg(self.tk, self.url, default_repo=self.shop)
        self.assertIs(platform, self.platform)
        self.assertEqual((link.repo.path, link.number), ("org/shop", "20"))
        platform, link = MP.parse_pr_arg(self.tk, " 007 ", repo=self.shop)
        self.assertEqual(link.number, "7")
        self.assertEqual(link.url, "")   # 地址由 mr_info 补全
    def test_rejects_hash_negative_space_letters_and_garbage(self):
        for bad in ("#20", "-3", "2 0", "20a", "", "abc", "1" * 11, "ftp://x/1", "org/shop#20"):
            with self.assertRaises(ValueError, msg=bad): MP.parse_pr_arg(self.tk, bad, repo=self.shop)
    def test_rejects_credentials_non_https_and_non_default_port(self):
        for bad in (f"https://user:pw@{HOST}/org/shop/pull/20", f"https://{HOST}:8443/org/shop/pull/20", f"http://{HOST}/org/shop/pull/20",
                    f"https://{HOST}:x/org/shop/pull/20", f"https://{HOST}/org/other/pull/20"):
            with self.assertRaises(ValueError, msg=bad): MP.parse_pr_arg(self.tk, bad, project_repos=MP._project_repos_map(self.tk, "shop"))
        self.assertEqual(MP.parse_pr_arg(self.tk, f"https://{HOST}:443/org/shop/pull/20", project_repos=MP._project_repos_map(self.tk, "shop"))[1].number, "20")
    def test_non_numeric_port_is_bad_pr_not_raw_value_error(self):
        with self.assertRaises(MP.MrFailed) as cm: MP.parse_pr_arg(self.tk, f"https://{HOST}:x/org/shop/pull/20")
        self.assertEqual(cm.exception.msg, I18N.tr("zh", "merge.err.bad_pr"))
    def test_explicit_default_port_443_is_stripped_before_platform_parse(self):
        platform, link = MP.parse_pr_arg(self.tk, f"https://{HOST}:443/org/shop/pull/20")
        self.assertEqual((link.number, link.url), ("20", self.url))   # 假平台的正则跟真平台一样不认端口：去掉 :443 才解析得出，地址也不带端口
        for bad in (f"https://{HOST}:8443/org/shop/pull/20", f"https://{HOST}:80/org/shop/pull/20"):
            with self.assertRaises(ValueError, msg=bad): MP.parse_pr_arg(self.tk, bad)
    def test_ctrl_number_without_repo_is_rejected_and_outside_repo(self):
        with self.assertRaisesRegex(ValueError, "--repo"): MP.parse_pr_arg(self.tk, "20")
        with self.assertRaisesRegex(ValueError, "shop"): MP._resolve_pr(self.tk, "20", repo=self.tmp.name, project_repos=MP._project_repos_map(self.tk, "shop"), project="shop")
        got = MP._resolve_pr(self.tk, "20", repo=self.shop)
        self.assertEqual(got[2], os.path.realpath(self.shop))
        self.assertEqual(got[1].repo.path, "org/shop")


class RequestFromTask(Base):
    def run_req(self, m=None, **kw):
        self.platform.last = ""   # 每次申请从干净的一轮开始
        return MP.request_from_task(self.tk, m or self.lead, self.t, self.req(kw.pop("pr", self.url), **kw), send_perm=self.tk.send_perm, supersede_notify=self.tk.supersede_notify)
    def test_pending_sends_card_and_notifies_superseded(self):
        self.perms.mode = ["p3"]
        r = self.run_req(why="发布", method="squash", delete_branch="true")
        self.assertEqual((r["status"], r["pid"]), ("pending", "p1"))
        self.assertEqual(self.tk.sent, [self.perms.reqs["p1"]])
        self.assertEqual(self.tk.notified, [["p3"]])
        a = self.perms.asked[0]
        self.assertEqual((a["kind"], a["subject"], a["key"], a["to"], a["can_always"]), ("不可逆", "Lead", "merge:fakehub:" + HOST + "/org/shop", {"task": 7}, True))
        self.assertEqual(a["exec"]["type"], "mergepr")
        self.assertNotIn("task", a["exec"]["spec"])
        self.assertNotIn("why", a["exec"]["spec"])
        self.assertTrue(any("任意合并请求" in x for x in a["lines"]))
        self.assertIn("理由：发布", a["lines"])
        self.assertEqual([c[0] for c in self.platform.calls], ["mr_info"])   # 等主人批：只查了快照，没合并
        self.assertEqual(a["exec"]["spec"]["method"], "squash")
    def test_reuse_and_unsent_and_blocked(self):
        self.perms.mode = "reuse"
        self.assertEqual(self.run_req()["status"], "pending")
        self.assertEqual(self.tk.sent, [])
        self.perms.mode = "pending"
        self.assertEqual(MP.request_from_task(self.tk, self.lead, self.t, {"pr": self.url}), {"err": I18N.tr("zh", "merge.err.unsent")})   # 发不出卡：新单作废
        self.assertEqual(self.perms.reqs["p2"]["status"], "denied")
        self.assertEqual(MP.request_from_task(self.tk, {"name": "Noline", "status": "active", "project": "shop"}, self.t, {"pr": self.url}, send_perm=self.tk.send_perm)["err"], I18N.tr("zh", "merge.err.not_member"))
        self.t["initiator"] = COWORKER
        self.assertEqual(MP.request_from_task(self.tk, self.lead, self.t, {"pr": self.url}, send_perm=self.tk.send_perm)["err"], I18N.tr("zh", "merge.err.chain_denied"))
        self.t["initiator"] = OWNER_GROUP
        self.assertIn("群聊", MP.request_from_task(self.tk, self.lead, self.t, {"pr": self.url}, send_perm=self.tk.send_perm)["err"])
        self.t["initiator"] = OWNER_P2P
        self.tk.unread.append({"tid": 7, "kind": "指令", "n": 5})
        self.assertIn("i5", MP.request_from_task(self.tk, self.lead, self.t, {"pr": self.url}, send_perm=self.tk.send_perm)["err"])
        self.tk.unread.clear()
        self.platform.states["20"] = "merged"
        self.assertIn("merged", MP.request_from_task(self.tk, self.lead, self.t, {"pr": self.url}, send_perm=self.tk.send_perm)["err"])
        self.assertFalse(any(c[0] == "merge_mr" for c in self.platform.calls))
    def test_auto_merges_and_finishes_auto_exec(self):
        self.perms.mode = "auto"
        r = self.run_req()
        self.assertEqual((r["status"], r["pid"]), ("merged", "p1"))
        self.assertEqual([c[0] for c in self.platform.calls], ["mr_info", "merge_mr"])   # 复用前置快照：只查 1 次 mr_info
        self.assertEqual(self.perms.finished, [("p1", "allowed", I18N.tr("zh", "merge.ok.merged", method="merge", url=self.url))])   # 没写 --method：真按 merge 合的，回执也说 merge
        self.assertEqual(self.perms.reqs["p1"]["status"], "allowed")
        self.assertEqual(self.tk.sent, [])
    def test_auto_notifies_superseded_old_cards(self):
        self.perms.mode, self.perms.auto_sup = "auto", ["p3"]
        r = self.run_req()
        self.assertEqual((r["status"], self.tk.notified), ("merged", [["p3"]]))   # 自动放行也作废了同内容的旧单：照样灰卡、广播
        def boom(sup): raise RuntimeError("im down")
        self.tk.notified, self.perms.auto_sup, self.platform.states["20"] = [], ["p4"], "open"
        r = MP.request_from_task(self.tk, self.lead, self.t, self.req(self.url), supersede_notify=boom)
        self.assertEqual((r["status"], self.perms.finished[-1][1]), ("merged", "allowed"))   # 通知发不出去不影响合并
        self.tk.notified.clear()
        self.platform.states["20"] = "open"
        self.assertEqual(MP.request_from_task(self.tk, self.lead, self.t, self.req(self.url))["status"], "merged")   # 没给通知函数也照合
    def test_omitted_method_is_merge_and_bad_method_rejected(self):
        r = self.run_req()
        self.assertEqual(r["status"], "pending")
        spec, merge_calls = self.perms.asked[0]["exec"]["spec"], [c for c in self.platform.calls if c[0] == "merge_mr"]
        self.assertEqual((spec["method"], merge_calls), ("merge", []))   # 进指纹的是 merge，空串不进审批单
        self.assertEqual(self.run_req(method=" Merge ")["status"], "pending")
        self.assertEqual(self.perms.asked[-1]["exec"]["spec"]["method"], "merge")
        for bad in ("garbage", "merg", "force"):
            self.assertIn(f"--method {bad}", self.run_req(method=bad)["err"])
        self.assertEqual(len(self.perms.asked), 2)   # 写错 --method 的没走到审批
    def test_auto_head_changed_superseded_and_timeout_selfcheck(self):
        self.perms.mode = "auto"
        self.platform.merge_why = "head_changed"
        r = self.run_req()
        self.assertEqual((r["status"], self.perms.finished[0][1]), ("head_changed", "superseded"))
        self.platform.merge_why, self.platform.state_after_timeout = "timeout", "merged"
        r = self.run_req()
        self.assertEqual((r["status"], self.perms.finished[-1][1]), ("merged", "allowed"))
        self.platform.state_after_timeout, self.platform.info_why_after = None, "offline"   # 自查也查不了
        r = self.run_req()
        self.assertEqual((r["status"], self.perms.finished[-1][1]), ("uncertain", "uncertain"))


class PlatformRegistry(Base):
    def test_class_entry_uses_registry_singleton(self):
        made = []
        class Cls(FakePlatform):
            def __init__(self): made.append(1); super().__init__()
        gets = []
        def get(name):
            gets.append(name)
            if name != "fakehub": raise KeyError(name)
            return self.platform   # 登记表里的单例
        self.tk.platforms = types.SimpleNamespace(PLATFORMS={"fakehub": Cls}, get=get, MRLink=MRLink, ref=self.platform.parse_remote)
        self.assertEqual(list(MP._platforms(self.tk)), [self.platform])
        self.assertIs(MP._platform_named(self.tk, "fakehub"), self.platform)
        self.assertEqual((made, gets), ([], ["fakehub", "fakehub"]))   # 走 ps.get 的单例，没有 cls() 重新造


class MergeFromCtrl(Base):
    def test_logs_before_merge_and_blocks_same_pr_twice(self):
        used = {}
        r = MP.merge_from_ctrl(self.tk, {"pr": self.url}, used=used)
        self.assertEqual((r["status"], used), ("merged", {"fakehub:" + HOST + "/org/shop#20": True}))
        self.assertEqual([c[0] for c in self.platform.calls], ["mr_info", "merge_mr"])   # 决策日志与合并校验共用同一份快照
        self.assertEqual([k for k, _ in self.tk.decisions], ["merge_pr_ctrl_start", "merge_pr_ctrl"])
        self.assertEqual(MP.merge_from_ctrl(self.tk, {"pr": self.url}, used=used)["err"], I18N.tr("zh", "merge.err.already_merged_turn", url=self.url))
        self.assertEqual(len([c for c in self.platform.calls if c[0] == "merge_mr"]), 1)
    def test_two_prs_in_one_turn_and_rejections(self):
        used = {}
        self.assertEqual(MP.merge_from_ctrl(self.tk, {"pr": "20", "repo": self.shop}, used=used)["status"], "merged")
        self.assertEqual(MP.merge_from_ctrl(self.tk, {"pr": f"https://{HOST}/org/shop/pull/21"}, used=used)["status"], "merged")
        self.assertEqual(len(used), 2)
        self.assertIn("--repo", MP.merge_from_ctrl(self.tk, {"pr": "22"})["err"])
        self.platform.enabled_flag = False
        self.assertIn("fakehub", MP.merge_from_ctrl(self.tk, {"pr": f"https://{HOST}/org/shop/pull/23"})["err"])
    def test_omitted_method_is_merge_in_platform_call_and_logs(self):
        self.assertEqual(MP.merge_from_ctrl(self.tk, {"pr": self.url})["status"], "merged")
        self.assertEqual([c[4] for c in self.platform.calls if c[0] == "merge_mr"], ["merge"])
        self.assertEqual([(k, kv["method"]) for k, kv in self.tk.decisions], [("merge_pr_ctrl_start", "merge"), ("merge_pr_ctrl", "merge")])
        self.assertEqual(MP.merge_from_ctrl(self.tk, {"pr": "21", "repo": self.shop, "method": "REBASE"})["status"], "merged")
        self.assertEqual([c[4] for c in self.platform.calls if c[0] == "merge_mr"], ["merge", "rebase"])
        self.assertIn("--method nope", MP.merge_from_ctrl(self.tk, {"pr": "22", "repo": self.shop, "method": "nope"})["err"])
        self.assertEqual(len(self.tk.decisions), 4)   # 写错 --method 的没写决策日志、没合并


class Runner(Base):
    """_runner：平台层执行器的来源。真环境里 tasks 导出的 _fetch_gh_run 优先；没导出就退回登记过的 updates.run（程序名先锁成绝对路径）。"""

    def setUp(self):
        super().setUp()
        self.platform.probe_run = True
        self.updates = types.SimpleNamespace(calls=[])
        self.updates.run = lambda cmd, **kw: (self.updates.calls.append((cmd, kw)) or (0, "ok"))
        self.tk._mod = lambda name: self.perms if name == "perms" else (self.updates if name == "updates" else None)
        self.tk.ROOT = self.shop
        self.tk.agents = types.SimpleNamespace(_which_secure=self.which)
        self.which_calls = []
        self.exe = "/usr/bin/gh"

    def which(self, prog):
        self.which_calls.append(prog)
        return self.exe

    def test_explicit_run_then_fetch_gh_run_win(self):
        mine, theirs = lambda cmd, **kw: "mine", lambda cmd, **kw: "theirs"
        self.assertIs(MP._runner(self.tk, mine), mine)
        self.tk._fetch_gh_run = theirs
        self.assertIs(MP._runner(self.tk), theirs)
        self.assertIs(MP._runner(self.tk, None), theirs)
        self.assertEqual((self.which_calls, self.updates.calls), ([], []))

    def test_falls_back_to_updates_run_with_absolute_path(self):
        run = MP._runner(self.tk)
        self.assertTrue(callable(run))
        r = run(["gh", "pr", "view", "20", "--repo", "org/shop"], capture_output=True, text=True, timeout=5)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "ok", ""))
        self.assertEqual(self.which_calls, ["gh"])
        cmd, kw = self.updates.calls[0]
        self.assertEqual(cmd, [self.exe, "pr", "view", "20", "--repo", "org/shop"])
        self.assertEqual((kw["timeout"], kw["cwd"], kw["env"]["GIT_TERMINAL_PROMPT"]), (60, self.shop, "0"))

    def test_default_path_runs_end_to_end_without_fetch_gh_run(self):
        r = MP.merge_from_ctrl(self.tk, {"pr": self.url})
        self.assertEqual(r["status"], "merged", r)
        self.assertEqual(self.tk.decisions[-1][1]["method"], "merge")
        self.assertEqual([c[0][0] for c in self.updates.calls], [self.exe] * 2)   # 快照、合并：两次平台调用都经退回的执行器，没把 None 交给平台

    def test_no_tool_when_program_not_found_or_nothing_registered(self):
        self.exe = ""
        with self.assertRaises(MP.MrFailed) as cm: MP._runner(self.tk)(["gh", "x"])
        self.assertEqual(cm.exception.why, "no_tool")
        self.exe, self.tk.agents = "/usr/bin/gh", None
        with self.assertRaises(MP.MrFailed) as cm: MP._runner(self.tk)(["gh", "x"])
        self.assertEqual(cm.exception.why, "no_tool")
        self.tk.agents, self.tk._mod = types.SimpleNamespace(_which_secure=self.which), lambda name: self.perms if name == "perms" else None
        with self.assertRaises(MP.MrFailed) as cm: MP._runner(self.tk)(["gh", "x"])
        self.assertEqual(cm.exception.why, "no_tool")
        self.exe, self.tk._mod = "", lambda name: self.perms if name == "perms" else self.updates
        self.assertIn(I18N.tr("zh", "merge.err.no_tool"), MP.merge_from_ctrl(self.tk, {"pr": self.url})["err"])   # 到入口是 no_tool 的回执，不是 bad_reply


    def test_updates_run_timeout_texts_raise_timeout_error(self):
        zh, en = I18N.tr("zh", "update.run_timeout_one", minutes=1), I18N.tr("en", "update.run_timeout_one", minutes=1)
        for text in (zh, en, I18N.tr("zh", "update.run_timeout", minutes=3), "git: operation timed out and took more than 1 minute"):
            self.updates.run = lambda cmd, _t=text, **kw: (1, _t)
            with self.assertRaises(TimeoutError, msg=text) as cm: MP._runner(self.tk)(["gh", "pr", "view", "20"])
            self.assertEqual(str(cm.exception), text)
        self.updates.run = lambda cmd, **kw: (1, "fatal: authentication failed")
        self.assertEqual(MP._runner(self.tk)(["gh", "pr", "view", "20"]).returncode, 1)   # 其它失败照旧返回，不冒充超时

    def test_updates_run_timeout_triggers_mr_info_selfcheck_end_to_end(self):
        zh, en = I18N.tr("zh", "update.run_timeout_one", minutes=1), I18N.tr("en", "update.run_timeout_one", minutes=1)
        for text in (zh, en):   # 中英文超时文案都触发只读自查；已合入按成功收口
            self.platform.calls.clear(); self.platform.states = {}; self.platform.last = ""
            seq = []
            self.updates.run = lambda cmd, _seq=seq, _t=text, **kw: (_seq.append(1) or ((self.platform.states.update({"20": "merged"}) or (1, _t)) if len(_seq) == 2 else (0, "ok")))
            r = MP.merge_from_ctrl(self.tk, {"pr": self.url})
            self.assertEqual(r.get("status"), "merged", (text, r))
            self.assertEqual([c[0] for c in self.platform.calls], ["mr_info", "merge_mr", "mr_info"])   # 合并写调用超时后又查了一次快照
        self.platform.calls.clear(); self.platform.states = {}; self.platform.last = ""; self.platform.info_why_after = "offline"   # 自查查不到
        seq = []
        self.updates.run = lambda cmd, _seq=seq, **kw: (_seq.append(1) or ((1, en) if len(_seq) == 2 else (0, "ok")))
        r = MP.merge_from_ctrl(self.tk, {"pr": self.url})
        self.assertEqual((r.get("status"), r.get("err")), ("uncertain", I18N.tr("zh", "merge.err.uncertain", url=self.url)))
        self.assertEqual(self.tk.decisions[-1][1]["status"], "uncertain")


class Receipt(Base):
    """给人看的回执：超时没带平台原话时括号里是本地话；合并回执以句号收尾（/always 回执后面还要接话）。"""

    def test_timeout_without_platform_detail_never_shows_bare_english_code(self):
        def boom(): raise TimeoutError("boom")   # 只知道是超时，平台没给原话
        with self.assertRaises(MP.MrFailed) as cm: MP._call(self.tk, self.url, boom)
        self.assertEqual((cm.exception.why, cm.exception.msg), ("timeout", I18N.tr("zh", "merge.err.network", detail=I18N.tr("zh", "merge.err.timeout_detail"))))
        self.assertNotIn("（timeout）", cm.exception.msg)
        self.assertNotRegex(I18N.tr("en", "merge.err.network", detail=I18N.tr("en", "merge.err.timeout_detail")), r"[㐀-䶿一-鿿]")   # 英文实例不混中文
        self.assertEqual(MP._msg(self.tk, "timeout", detail="plat said slow"), I18N.tr("zh", "merge.err.network", detail="plat said slow"))   # 平台给了原话照用原话

    def test_merged_receipts_end_with_full_stop_in_both_languages(self):
        for lang in ("zh", "en"):
            text = I18N.tr(lang, "merge.ok.merged", method="squash", url=self.url)
            self.assertTrue(text.endswith({"zh": "。", "en": "."}[lang]) and self.url in text, text)
        r = MP.merge_from_ctrl(self.tk, {"pr": self.url, "method": "squash"})
        self.assertEqual(r.get("ok"), I18N.tr("zh", "merge.ok.merged", method="squash", url=self.url))   # 主控直办的回执就是这句

    def test_timeout_texts_match_any_minute_count_but_not_other_failures(self):
        for text in (I18N.tr("zh", "update.run_timeout", minutes=2), I18N.tr("en", "update.run_timeout", minutes=5), "git: operation timed out and took more than 1 minute"):
            self.assertTrue(MP._timeout_out(self.tk, text), text)
        for text in ("fatal: authentication failed", "remote: Operation exceeded quota", "", None):
            self.assertFalse(MP._timeout_out(self.tk, text), text)


class ExecuteApproved(Base):
    def x(self, **spec):
        s = {"platform": "fakehub", "host": HOST, "path": "org/shop", "number": "20", "url": self.url, "target": "main", "head_sha": "a" * 40,
             "method": "", "delete_branch": False, "member": "Lead", "project": "shop"}
        return {"id": "p9", "exec": {"type": "mergepr", "spec": dict(s, **spec)}, "to": {"task": 7}}

    def test_denied_and_merged_even_when_task_done(self):
        reply, note = MP.execute_approved(self.tk, self.x(), False, "主人拒绝")
        self.assertEqual((reply, note), (I18N.tr("zh", "merge.ok.denied", url=self.url, reason="主人拒绝"), I18N.tr("zh", "merge.inbox.denied", pid="p9", url=self.url, reason="主人拒绝")))
        self.t["status"] = "done"
        reply, note = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual((reply, note), (I18N.tr("zh", "merge.ok.merged", method="merge", url=self.url), I18N.tr("zh", "merge.inbox.merged", pid="p9", url=self.url)))
        self.assertEqual([c[0] for c in self.platform.calls], ["mr_info", "merge_mr"])   # 批准执行仍实时先查快照再合并

    def test_old_empty_spec_method_merges_as_merge_and_bad_reply_is_unknown(self):
        reply, _ = MP.execute_approved(self.tk, self.x(method=""), True, "主人允许一次")   # 6.13 老单存的是空串（那时交给平台默认）
        self.assertEqual(([c[4] for c in self.platform.calls if c[0] == "merge_mr"], reply), (["merge"], I18N.tr("zh", "merge.ok.merged", method="merge", url=self.url)))
        self.platform.states["20"] = "open"
        reply, _ = MP.execute_approved(self.tk, self.x(method="squash"), True, "主人允许一次")
        self.assertEqual([c[4] for c in self.platform.calls if c[0] == "merge_mr"], ["merge", "squash"])
        self.platform.states["20"] = "open"
        self.platform.merge_why = "bad_reply"
        reply, _ = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual(reply, {"failed": True, "final": True, "msg": I18N.tr("zh", "merge.err.unknown", url=self.url, detail="plat said no", state="")})   # 回话不对：按未知错误终态，不冒充网络超时
        self.assertNotEqual(MP.WHY_KEY["bad_reply"], "merge.err.network")

    def test_head_changed_superseded_lost_member_failed_final(self):
        self.platform.head = "b" * 40
        reply, note = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual(reply, {"superseded": True, "msg": I18N.tr("zh", "merge.err.head_changed", url=self.url)})
        self.platform.head = "a" * 40
        self.platform.states["20"] = "closed"
        reply, _ = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual(reply, {"failed": True, "final": True, "msg": I18N.tr("zh", "merge.err.not_open", url=self.url, state="closed")})
        self.platform.states["20"] = "open"
        self.lead["status"] = "retired"
        reply, _ = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual(reply, {"failed": True, "final": True, "msg": I18N.tr("zh", "merge.err.member_lost")})

    def test_retryable_failures_raise_perm_public(self):
        for why in ("draft_locked", "gate_blocked", "conflict", "auth", "no_token", "no_tool", "offline", "proxy_timeout"):
            self.platform.merge_why = why
            with self.assertRaises(ValueError, msg=why) as cm: MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
            self.assertTrue(cm.exception.perm_public, why)
            self.assertEqual(cm.exception.args[0], I18N.tr("zh", MP.WHY_KEY.get(why, "merge.err.network"), url=self.url, detail="plat said no", state=""))

    def test_timeout_selfcheck_merged_still_open_or_uncertain(self):
        self.platform.merge_why, self.platform.state_after_timeout = "timeout", "merged"
        reply, _ = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual(reply, I18N.tr("zh", "merge.ok.merged", method="merge", url=self.url))
        self.platform.last, self.platform.state_after_timeout = "", "open"   # 每次执行从干净的一轮开始
        with self.assertRaises(ValueError) as cm: MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertTrue(cm.exception.perm_public)
        self.platform.last, self.platform.info_why_after, self.platform.state_after_timeout = "", "offline", None   # 自查也查不了
        reply, _ = MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
        self.assertEqual(reply, {"uncertain": True, "msg": I18N.tr("zh", "merge.err.uncertain", url=self.url)})

    def test_precheck_timeout_never_selfchecks_or_marks_uncertain(self):
        for seq in (["timeout"], ["timeout", "timeout"]):   # 若误走自查：前者会看到 merged 误报已合并，后者会返回 uncertain
            self.platform.calls.clear(); self.platform.info_why_seq = list(seq); self.platform.states["20"] = "merged"; self.platform.last = ""
            with self.assertRaises(ValueError) as cm: MP.execute_approved(self.tk, self.x(), True, "主人允许一次")
            self.assertTrue(cm.exception.perm_public)
            self.assertEqual(cm.exception.args[0], I18N.tr("zh", "merge.err.network", detail="plat info"))
            self.assertEqual([c[0] for c in self.platform.calls], ["mr_info"])   # 合并前只读快照超时：不二次自查、不调 merge_mr
            self.assertEqual(self.platform.last, "")


if __name__ == "__main__":
    unittest.main()
