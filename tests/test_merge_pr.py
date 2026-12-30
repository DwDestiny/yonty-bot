"""受控箱外合并的端到端行为测试（6.14.0）：tasks/bridge/perms/outbox 全链路。

Input:  test_accept_flow.Inst 临时实例（假 IM 卡片、本地 bare 镜像、假 gh 状态机、真 bwrap 沙箱）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试：沙箱发件箱与身份套接字两条成员通路、主人私聊主控直调、审批/总是允许/顶替灰卡/TOCTOU/重试态、
        资格与四维拒绝矩阵、只认受控主仓不对 worktree 跑 git。
用法：python3 -m unittest tests.test_merge_pr
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import types
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import OWNER, edit_member  # noqa: E402
from test_fetchrepo import FetchAlwaysBase, git  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


class MergeBase(FetchAlwaysBase):
    """会合并请求的实例底座：假 gh 按状态文件回答 pr view / pr merge --delete-branch 并记调用。"""

    def cfg_patch(self, cfg):
        FetchAlwaysBase.cfg_patch(self, cfg)
        cfg["tasks"].update(outbox_wait_s=10)

    def setUp(self):
        super().setUp()
        self.gh_file = self.e.base / "gh-state.json"
        self.gh_log = self.e.base / "gh-merge.log"
        script = f'''#!/usr/bin/env python3
import json, os, sys
STATE, LOG = {str(self.gh_file)!r}, {str(self.gh_log)!r}
args = sys.argv[1:]
try: data = json.load(open(STATE, encoding="utf-8"))
except Exception: data = {{"prs": {{}}, "fail": {{}}}}
if args[:2] == ["pr", "view"]:
    pr = data.get("prs", {{}}).get(args[2])
    if not pr:
        print("could not resolve to a PullRequest", file=sys.stderr); sys.exit(1)
    print(json.dumps(dict(pr, number=int(args[2])))); sys.exit(0)
if args[:2] == ["pr", "ready"]:
    print("ready"); sys.exit(0)
if args[:2] == ["pr", "merge"]:
    num = args[2]
    with open(LOG, "a", encoding="utf-8") as f: f.write(json.dumps({{"argv": args, "pr": num}}) + "\\n")
    msg = (data.get("fail") or {{}}).get(num)
    if msg:
        print(msg, file=sys.stderr); sys.exit(1)
    pr = data["prs"].get(num)
    if not pr or pr.get("state") != "open":
        print("not open", file=sys.stderr); sys.exit(1)
    pr["state"] = "merged"
    json.dump(data, open(STATE, "w", encoding="utf-8")); print("merged"); sys.exit(0)
print("unexpected fake gh call: " + " ".join(args), file=sys.stderr); sys.exit(2)
'''
        self.e.bin.joinpath("gh").write_text(script, encoding="utf-8")
        self.e.bin.joinpath("gh").chmod(0o755)
        subprocess.run([self.real_git, "-C", str(self.e.repo), "remote", "set-url", "origin", "https://github.com/acme/proj.git"], check=True, capture_output=True)
        self._write_gh({"prs": {"7": self._pr(7), "8": self._pr(8), "9": self._pr(9), "10": self._pr(10)}, "fail": {}})

    def _pr(self, n, **kw):
        d = {"title": f"PR {n}", "state": "open", "isDraft": False, "headRefName": "feat", "headRefOid": SHA, "baseRefName": "main",
             "url": f"https://github.com/acme/proj/pull/{n}"}
        d.update(kw); return d

    def _write_gh(self, data):
        self.gh_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _gh(self):
        return json.loads(self.gh_file.read_text(encoding="utf-8"))

    def _gh_set(self, num, **kw):
        d = self._gh(); d.setdefault("prs", {})[str(num)] = self._pr(num, **kw); self._write_gh(d)

    def _gh_fail(self, num, msg):
        d = self._gh(); d.setdefault("fail", {})[str(num)] = msg; self._write_gh(d)

    def _merge_calls(self):
        if not self.gh_log.exists(): return []
        return [json.loads(l) for l in self.gh_log.read_text(encoding="utf-8").splitlines() if l.strip()]

    def taskm(self, **kw):
        kw.setdefault("title", "合并"); kw.setdefault("member", "负责人"); kw.setdefault("thing", "合并事")
        return self.e.task(owner=True, **kw)

    def merge(self, t, **req):
        me = dict(self.t.dl.task_sender(self.tk, t), owner=False)
        return self.b.task_cmd(me, "merge", req or {"pr": "7"})

    def req_of(self, pid):
        return self.P.get(self.tk, pid)

    def req_by_pr(self, num):
        return next((x for x in self.P.load(self.tk)["reqs"] + self.P.load(self.tk).get("superseded", [])
                     if (x.get("exec") or {}).get("ref", "").endswith("#" + str(num))), None)

    def inbox_text(self, t):
        return "\n".join(str(x.get("text") or "") for x in self.t.inbox_items(t["id"]))

    def resolve_lines(self):
        return [r.get("text") or "" for r in self.fake.outbox() if r.get("op") == "resolve"]

    def card_ask(self):
        asks = [r for r in self.fake.outbox() if r.get("op") == "ask" and (r.get("question") or {}).get("kind") == "perm"]
        return asks[-1] if asks else None

    def _owner_says(self, text):
        return self.owner_says(text)

    def _open_box(self, key, svc, aud, speaker):
        tok = self.b.box_open(key, "idem-" + uuid.uuid4().hex, svc=svc, aud=aud, interactive=True)
        with self.b.BOX_LOCK:
            b = self.b.BOXES[tok]
            b["speaker_initiator"] = speaker
            b["slots"] = {"s": 9}
        return tok


class OutboxAndIdentTest(MergeBase):
    def test_outbox_full_path_delete_branch(self):
        """真 bwrap 里 ident.sock 不可达：tasks.py merge 写 outbox.jsonl → outbox_drain → task_cmd → 发 pN 卡 → /allow → 合入（--delete-branch 穿透）。"""
        scope = self.e.inst / "state" / "scope-merge.json"
        scope.write_text(json.dumps({"read": [str(self.e.repo)], "tools": ["Bash"], "to": "主控"}), encoding="utf-8")
        t = self.taskm(title="沙箱合并", scope=str(scope))
        self.t.update(t["id"], base=self.t.make_worktree(t), turn=1)
        run = self.t.load(t["id"])
        argv = self.t.sandbox(run)
        self.assertTrue(argv, "bwrap 沙箱不可用")
        stop = threading.Event()

        def loop():
            while not stop.wait(0.1):
                try: self.t.outbox_drain(t["id"])
                except Exception: pass
        th = threading.Thread(target=loop, daemon=True); th.start()
        self.addCleanup(lambda: (stop.set(), th.join(5)))
        r = subprocess.run(argv + ["sh", "-c", f"python3 {self.e.inst}/tasks.py merge 7 --delete-branch --why 收尾"],
                           cwd=run["worktree"], capture_output=True, text=True, timeout=90, env=self.t.run_env(run))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(rec.get("ok"), rec)
        pid = rec.get("pid"); self.assertTrue(pid, rec)
        self.assertTrue((Path(self.t.tdir(t["id"])) / "outbox.jsonl").exists())
        self.assertTrue((Path(self.t.tdir(t["id"])) / "outbox.ack.jsonl").exists())
        ask = self.card_ask(); self.assertIsNotNone(ask)
        self._owner_says("/allow " + pid)
        self.assertEqual(self.req_of(pid)["status"], "allowed")
        calls = self._merge_calls(); self.assertEqual(len(calls), 1)
        self.assertIn("--delete-branch", calls[0]["argv"])
        self.assertIn("已合并", self.inbox_text(t))

    def test_ident_sock_member_channel_not_box_now(self):
        """箱外成员任务经真 ident.serve 走 TASK_CMDS 直调 task_cmd（不进 _box_now_impl）：位置参数 --pr 与审批卡、批准后合入。"""
        t = self.taskm()
        srv = self.b.ident_start(); self.addCleanup(srv.close); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.grant(os.getpid(), {"task": t["id"]})
        orig = self.b.box_now
        self.b.box_now = lambda *a, **k: (_ for _ in ()).throw(AssertionError("merge 不该进 _box_now_impl"))
        self.addCleanup(setattr, self.b, "box_now", orig)
        r = self.e.cli("merge", "7", "--why", "经套接字")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(rec.get("ok"), rec); pid = rec["pid"]
        self.assertIsNotNone(self.card_ask())
        self.assertEqual(self._merge_calls(), [], "批准前不能合并")
        self._owner_says("/allow " + pid)
        self.assertEqual(self.req_of(pid)["status"], "allowed")
        self.assertEqual(len(self._merge_calls()), 1)
        self.assertIn("已合并", self.inbox_text(t))


class ApprovalFlowTest(MergeBase):
    def test_chat_task_done_then_approve_merges_and_writes_inbox(self):
        """chat=True 对话轮先结束成 done，主人再 /allow pN：仍照办合入并把审计说明写进收件箱。"""
        t = self.taskm(); self.t.update(t["id"], chat=True)
        rec = self.merge(t, pr="7"); self.assertTrue(rec.get("ok"), rec); pid = rec["pid"]
        self.t.update(t["id"], status="done")
        self._owner_says("/allow " + pid)
        self.assertEqual(self.req_of(pid)["status"], "allowed")
        self.assertEqual(len(self._merge_calls()), 1)
        self.assertIn("已合并", self.inbox_text(t))
        self.assertIn(pid, self.inbox_text(t))

    def test_pending_reuse_and_new_head_supersedes_old_card(self):
        """同内容复用旧 pid；新 head_sha 标旧卡 SUPERSEDED，并真的调 perm_card_done + emit_approval_resolved。"""
        t = self.taskm()
        p1 = self.merge(t, pr="7")["pid"]
        p2 = self.merge(t, pr="7")["pid"]
        self.assertEqual(p1, p2, "同 fp 的 pending 要复用")
        done_calls, events = [], []
        orig_done, orig_proto = self.b.perm_card_done, getattr(self.b, "PROTO", None)
        self.b.perm_card_done = lambda x, line: (done_calls.append((x.get("id"), line)), orig_done(x, line))
        self.b.PROTO = types.SimpleNamespace(emit_approval_resolved=events.append, emit_approval_requested=lambda a: True)
        self.addCleanup(setattr, self.b, "perm_card_done", orig_done); self.addCleanup(setattr, self.b, "PROTO", orig_proto)
        self._gh_set(7, headRefOid="b" * 40)
        p3 = self.merge(t, pr="7")["pid"]
        self.assertNotEqual(p3, p1)
        self.assertEqual(self.req_of(p1)["status"], "superseded")
        self.assertTrue(any(i == p1 and self.P.superseded_text(self.tk) in line for i, line in done_calls), done_calls)
        self.assertTrue(any((a or {}).get("id") == p1 for a in events), events)

    def test_head_or_target_changed_superseded_and_card_not_allowed(self):
        """TOCTOU：申请后头提交/目标分支变了，批准结果 superseded，卡片标“已作废”而不是“允许一次”。"""
        want = self.t.present.status_word("perm", "superseded", self.t.LANG)
        for field, val in (("headRefOid", "c" * 40), ("baseRefName", "dev")):
            with self.subTest(field=field):
                self._gh_set(7, state="open", headRefOid=SHA, baseRefName="main")
                t = self.taskm(); pid = self.merge(t, pr="7")["pid"]
                self._gh_set(7, **{field: val})
                self._owner_says("/allow " + pid)
                self.assertEqual(self.req_of(pid)["status"], "superseded")
                self.assertEqual(self._merge_calls(), [], "变了就不该真合并")
                line = self.resolve_lines()[-1]
                self.assertTrue(line.startswith(want), line)
                self.assertNotIn("允许一次", line)

    def test_retryable_reasons_return_pending_without_always_rule(self):
        """草稿/冲突/闸门 → 退回 pending，且 /always 也不落规则；清掉故障后才允许并落规则。"""
        t = self.taskm(); pid = self.merge(t, pr="7")["pid"]
        for msg in ("This branch is draft and locked", "There are merge conflicts", "required status checks failed"):
            with self.subTest(msg=msg):
                self._gh_fail(7, msg)
                out = self._owner_says("/always " + pid)
                self.assertEqual(self.req_of(pid)["status"], "pending", out)
                self.assertEqual((self.P.load(self.tk).get("rules") or {}).get("负责人", []), [], "失败不存总是允许规则")
        self._gh_fail(7, "")
        self._owner_says("/allow " + pid)
        self.assertEqual(self.req_of(pid)["status"], "allowed")
        self.assertEqual(len(self._merge_calls()), 4, "三次退回后成功一次")

    def test_member_retired_or_line_closed_ends_failed(self):
        """成员退场、收线后 /allow 都终态 failed，给任务收件箱写失败说明（复用恢复类说明）。"""
        t = self.taskm(); pid = self.merge(t, pr="7")["pid"]
        edit_member(self.t, "负责人", status="retired")
        self._owner_says("/allow " + pid)
        self.assertEqual(self.req_of(pid)["status"], "failed")
        self.assertIn("不在岗", self.inbox_text(t))
        # 非主负责人、名下有线的成员：收线后同样 failed
        ctx = {"by": "测试", "project": "", "write": True, "notify": lambda s: None, "creator": {}}
        M = self.t.members
        ok, msg = M.command(self.tk, "member", {"do": "add", "name": "开发", "repo": str(self.e.repo), "intro": "开发", "objective": "干活"}, ctx)
        self.assertTrue(ok, msg)
        ok, msg = M.command(self.tk, "line", {"do": "open", "name": "线一", "member": "开发", "repo": str(self.e.repo)}, ctx)
        self.assertTrue(ok, msg)
        t2 = self.e.task(owner=True, member="开发", title="线合并", thing="线合并事")
        self.assertEqual(self.merge(t2, pr="8").get("status"), "pending")
        pid2 = self.req_by_pr(8)["id"]
        ok, msg = M.command(self.tk, "line", {"do": "close", "name": "线一", "repo": str(self.e.repo), "why": "收线"}, ctx)
        self.assertTrue(ok, msg)
        edit_member(self.t, "开发", status="active")   # 只留 open=False 这一条拒绝：成员在岗、线已收
        self._owner_says("/allow " + pid2)
        self.assertEqual(self.req_of(pid2)["status"], "failed")


class AlwaysAndScopeTest(MergeBase):
    def test_always_rule_auto_merge_crash_recovery_and_revoke(self):
        """/always 落规则 → 同成员同仓新 PR 自动 CAS 合入写 allowed；执行中崩溃经 /perms 翻 uncertain；收回后重新出卡。"""
        t1 = self.taskm(); pid = self.merge(t1, pr="7")["pid"]
        self._owner_says("/always " + pid)
        self.assertEqual(self.req_of(pid)["status"], "allowed")
        self.assertIn("负责人", self.P.load(self.tk)["rules"])
        # 同成员同仓新 PR：直接 executing → 自动合并 → allowed
        t2 = self.taskm(); out2 = self.merge(t2, pr="8")
        self.assertIn("ok", out2, out2)
        self.assertEqual(self.req_by_pr(8)["status"], "allowed")
        self.assertEqual(len(self._merge_calls()), 2)
        # 合入前崩溃：执行中进程不是本进程 → /perms 触发 recover_interrupted 翻 uncertain
        t3 = self.taskm(); real = self.t.merge_pr._perform_merge
        self.t.merge_pr._perform_merge = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash"))
        try:
            with self.assertRaises(RuntimeError): self.merge(t3, pr="9")
        finally: self.t.merge_pr._perform_merge = real
        req = self.req_by_pr(9); self.assertEqual(req["status"], "executing")
        with self.P._lock(self.tk):
            d = self.P.load(self.tk)
            for x in d["reqs"]:
                if x["id"] == req["id"]: x["execution_pid"] = os.getpid() + 999
            self.P.save(self.tk, d)
        self._owner_says("/perms")
        self.assertEqual(self.req_of(req["id"])["status"], "uncertain")
        # /perms revoke 收回后，下一个 PR 重新走审批卡、不自动合并
        self._owner_says("/perms revoke 负责人 1")
        t4 = self.taskm(); out4 = self.merge(t4, pr="10")
        self.assertEqual(out4.get("status"), "pending", out4)
        self.assertEqual(self.req_by_pr(10)["status"], "pending")
        self.assertFalse(any(c["pr"] == "10" for c in self._merge_calls()))

    def test_group_source_rejected_and_different_host_not_cross_rule(self):
        """群聊发起任务被拒且不自动合并；同平台不同 host 的仓库不套用旧规则。"""
        t1 = self.taskm(); pid = self.merge(t1, pr="7")["pid"]
        self._owner_says("/always " + pid)
        g = self.e.task(owner=True, member="负责人", title="群合并", thing="群合并事", chat="oc_g", chat_type="group")
        og = self.merge(g, pr="8")
        self.assertIn("err", og, og)
        self.assertFalse(any(c["pr"] == "8" for c in self._merge_calls()))
        # 注册一个同平台名（github）但不同 host 的解析器，并把第二个仓库挂进本项目主仓表
        reg = self.t.platforms.PLATFORMS
        base_cls = reg["github"]; RepoRef = self.t.platforms.RepoRef
        test = self

        class OtherHost(base_cls):
            name = "github"
            def parse_remote(self, url):
                m = re.match(r"^https://other\.example/([^/\s]+/[^/\s]+?)(?:\.git)?/?$", str(url or ""))
                if not m: return None
                path = m.group(1)
                return RepoRef(platform="github", host="other.example", path=path, slug=path, web_url="https://other.example/" + path,
                               clone_url="https://other.example/" + path + ".git")
            def parse_mr_url(self, url):
                m = re.match(r"^https://other\.example/([^/\s]+/[^/\s]+?)/pull/(\d{1,10})/?$", str(url or ""))
                if not m: return None
                return self.t.platforms.MRLink(self.parse_remote("https://other.example/" + m.group(1)), m.group(2), url.split("?", 1)[0])
        reg["otherhost"] = OtherHost
        self.addCleanup(lambda: reg.pop("otherhost", None))
        repo2 = self.e.base / "proj-other"
        git("clone", "-q", str(self.e.repo), str(repo2))
        git("-C", str(repo2), "remote", "set-url", "origin", "https://other.example/acme/proj.git")
        d = self.t.members.pload(self.tk)
        d["proj"] = dict(d.get("proj") or {}, repos=[str(self.e.repo), str(repo2)])
        self.t.members.psave(self.tk, d)
        t2 = self.taskm(repo=str(repo2)); out2 = self.merge(t2, pr="8", repo=str(repo2))
        self.assertEqual(out2.get("status"), "pending", out2)
        self.assertFalse(any(c["pr"] == "8" for c in self._merge_calls()), "不同 host 不套用旧规则")


class ControllerAndRejectTest(MergeBase):
    def test_owner_p2p_direct_merge_two_prs_idempotent_and_decisions(self):
        """主人私聊真人轮直调 tasks.py merge：同轮合 2 个不同 PR；同 PR 二次被幂等拦；merge_pr_ctrl_start 留痕。"""
        calls = [["merge", "7", "--repo", str(self.e.repo)], ["merge", "8", "--repo", str(self.e.repo)],
                 ["merge", "7", "--repo", str(self.e.repo)]]
        srv = self.b.ident_start(); self.addCleanup(srv.close); self.addCleanup(self.b.ungrant, os.getpid())
        outs = []

        def respond(prompt, env, cmd):
            tok = env.get("FCB_BOX")
            self.b.grant(os.getpid(), {"key": "p2p:oc_p", "box": tok})
            self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash",
                                 "input": {"command": " && ".join("python3 tasks.py " + " ".join(c) for c in calls)}}]}})
            for c in calls:
                r = subprocess.run([sys.executable, str(self.e.inst / "tasks.py"), *c], capture_output=True, text=True,
                                   env=self.e.clean_env(), timeout=60)
                outs.append(r.stdout + r.stderr)
            self.b.ungrant(os.getpid())
            return "合了。"
        self.e.respond = respond
        self.b.dispatch(self.e.ev("把 7 和 8 合了")); self.e.drain()
        recs = [json.loads(x.strip().splitlines()[-1]) for x in outs]
        self.assertTrue(recs[0].get("ok") and recs[1].get("ok"), outs)
        self.assertFalse(recs[2].get("ok"), outs); self.assertIn("已经合并过", recs[2].get("error", ""))
        self.assertEqual(len(self._merge_calls()), 2)
        kinds = [d.get("kind") for d in self.e.decisions()]
        self.assertGreaterEqual(kinds.count("merge_pr_ctrl_start"), 2)
        self.assertGreaterEqual(kinds.count("merge_pr_ctrl"), 2)

    def test_box_now_refuses_non_session_and_non_owner_turns(self):
        """[任务回报]/内部[投递]、群聊、同事私聊、非会话进程一律在 _box_now_impl 硬拒且不返 pass。"""
        req = {"pr": "7", "repo": str(self.e.repo)}
        human = lambda **kw: dict({"type": "human", "channel": "feishu", "id": OWNER, "owner": True, "name": "小王", "chat_type": "p2p"}, **kw)
        cases = [
            ("non-svc owner p2p box", False, "", "p2p:oc_report", human()),
            ("svc group speaker", True, self.b.owner_private_aud(), "grp:oc_g", human(chat_type="group")),
            ("colleague p2p", False, "", "p2p:oc_mate", human(owner=False, id="ou_mate")),
            ("no speaker", True, self.b.owner_private_aud(), "p2p:oc_p", {}),
        ]
        for name, svc, aud, key, speaker in cases:
            with self.subTest(name=name):
                tok = self._open_box(key, svc, aud, speaker)
                self.b.grant(os.getpid(), {"key": key, "box": tok})
                try: res = self.b.box_now(os.getpid(), "merge", dict(req))
                finally: self.b.ungrant(os.getpid())
                self.assertIn("err", res, res); self.assertNotIn("pass", res)
                self.assertEqual(res["err"], self.t.tr("merge.err.owner_p2p_only"))
        res = self.b.box_now(0, "merge", dict(req))
        self.assertIn("err", res); self.assertNotIn("pass", res)
        self.assertEqual(self._merge_calls(), [])

    def test_reject_matrix_links_urls_offline_and_worktree_isolation(self):
        """资格/发起链/未读/仓库/URL 拒绝矩阵；离线 fail-closed；篡改 worktree 不绕过受控主仓白名单、不对它跑 git。"""
        M, ctx = self.t.members, {"by": "测试", "project": "", "write": True, "notify": lambda s: None, "creator": {}}
        def add(name):
            ok, msg = M.command(self.tk, "member", {"do": "add", "name": name, "repo": str(self.e.repo), "intro": name, "objective": "干活"}, ctx)
            self.assertTrue(ok, msg); return name
        tmp, legacy, plain = add("临时甲"), add("遗留丁"), add("普通乙")
        edit_member(self.t, tmp, temp=True); edit_member(self.t, legacy, legacy_schedule=True)
        for m, why in ((tmp, "not_member"), (legacy, "not_member"), (plain, "not_member")):
            with self.subTest(member=m):
                t = self.e.task(owner=True, member=m, title="拒绝", thing="拒绝事")
                out = self.merge(t, pr="7")
                self.assertIn("err", out); self.assertIn("不能", out["err"])
        t = self.e.task(owner=False, member="负责人", title="同事链", thing="同事链事")
        self.assertIn("任务链", self.merge(t, pr="7")["err"])
        self.assertIn("任务链", self.merge(self.taskm(title="定时", schedule="proj#S1"), pr="7")["err"])
        w = self.taskm(title="webhook", initiator={"type": "webhook", "channel": "feishu", "ref": "w1"})
        self.assertIn("任务链", self.merge(w, pr="7")["err"])
        ext = self.taskm(title="外部事件唤醒"); self.t.update(ext["id"], ext_owner_turn=(self.t.load(ext["id"]).get("turn") or 0))
        self.assertIn("任务链", self.merge(ext, pr="7")["err"])
        un = self.taskm(title="未读"); self.t.inbox_add(un["id"], "小王", True, "先取这个", kind="指令")
        self.assertIn("收件箱", self.merge(un, pr="7")["err"])
        base = self.taskm(title="矩阵")
        for pr in ("https://github.com/evil/other/pull/7", "#20", "https://user:pw@github.com/acme/proj/pull/7",
                   "https://github.com:8443/acme/proj/pull/7"):
            with self.subTest(pr=pr):
                out = self.merge(base, pr=pr)
                self.assertIn("err", out, out)
        # 离线无服务：fail-closed
        r = self.e.cli("merge", "7", "--repo", str(self.e.repo))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("服务没在跑", r.stdout + r.stderr)
        # 篡改 worktree 的 .git/config remote URL：只认受控主仓 origin，不对 worktree 跑 git
        wt = self.e.base / "evil-wt"; (wt / ".git").mkdir(parents=True, exist_ok=True)
        (wt / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/evil/other.git\n', encoding="utf-8")
        t = self.taskm(title="篡改"); self.t.update(t["id"], _force=True, worktree=str(wt))
        calls, real_git = [], self.t.git
        def spy(repo, *a, **kw):
            calls.append(str(repo)); return real_git(repo, *a, **kw)
        self.t.git = spy; self.addCleanup(setattr, self.t, "git", real_git)
        out = self.merge(t, pr="7")
        self.assertTrue(out.get("ok"), out); self.assertEqual(out.get("status"), "pending")
        self._owner_says("/allow " + out["pid"])
        self.assertFalse(any(os.path.realpath(c).startswith(os.path.realpath(wt)) for c in calls), calls)
        row = self._merge_calls()[-1]; i = row["argv"].index("--repo")
        self.assertEqual(row["argv"][i + 1], "acme/proj")


class WiringTest(MergeBase):
    """#445 审查点名的三处接线（outbox.claim 认领、迟到回执、perm_hold 的 told）和 failed 状态词。"""

    def _post_merge_row(self, t, ts=None, wait=10):
        rid = uuid.uuid4().hex
        with open(os.path.join(self.t.tdir(t["id"]), "outbox.jsonl"), "a", encoding="utf-8") as f:
            f.write("\n" + json.dumps({"rid": rid, "op": "merge", "pr": "7", "ts": ts or time.time(), "wait": wait}) + "\n")
        return rid

    def test_outbox_claim_replay_same_rid_does_not_run_twice(self):
        t = self.taskm(); rid = self._post_merge_row(t)
        self.assertEqual(self.t.outbox_drain(t["id"]), 1)
        d = Path(self.t.tdir(t["id"]))
        self.assertIn(rid, (d / "outbox.claim").read_text(encoding="utf-8").split(), "认领了 merge 才开跑")
        self.assertIsNotNone(self.card_ask())
        (d / "outbox.off").write_text("0", encoding="utf-8")   # 服务重启后从头发：同一 rid 重放
        self.t.outbox_drain(t["id"])
        self.assertEqual(len([r for r in self.fake.outbox() if r.get("op") == "ask" and (r.get("question") or {}).get("kind") == "perm"]), 1, "重放不该再发一张卡")
        self.assertEqual(len([r for r in (d / "outbox.ack.jsonl").read_text(encoding="utf-8").splitlines() if json.loads(r)["rid"] == rid]), 1)

    def test_outbox_ack_merge_late_receipt_lands_in_inbox(self):
        t = self.taskm(); msg = self.t.tr("merge.ok.merged", method="merge", url="https://github.com/acme/proj/pull/7")
        self.t._outbox_ack(t["id"], {"rid": uuid.uuid4().hex, "op": "merge", "ts": time.time() - 100, "wait": 10}, True, msg)
        self.assertIn(self.t.tr("merge.outbox_late", state="merged", msg=msg), self.inbox_text(t))
        self.t._outbox_ack(t["id"], {"rid": uuid.uuid4().hex, "op": "merge", "ts": time.time(), "wait": 10}, True, "及时回了")
        self.assertNotIn("及时回了", self.inbox_text(t))   # 没超过 wait：只写回执，不另进收件箱

    def test_perm_hold_skips_inbox_note_when_mergepr_executor_told_member(self):
        t = self.taskm()
        x = {"id": "p1", "kind": self.t.merge_pr.KIND, "title": "合并", "exec": {"type": self.t.merge_pr.TYPE}, "to": {"task": t["id"]}}
        self.b.perm_hold(x)
        self.assertNotIn("超时已自动拒绝", self.inbox_text(t))   # mergepr 执行器自己已经告诉申请方了
        x["exec"] = {"type": "unknown_exec"}   # 不在 told 名单里的执行器
        self.b.perm_hold(x)
        self.assertIn("超时已自动拒绝", self.inbox_text(t))   # 对照：别的执行器照旧留话

    def test_failed_status_word_and_card_line(self):
        self.assertEqual((self.t.present.status_word("perm", "failed", "zh"), self.t.present.status_word("perm", "failed", "en")), ("失败", "failed"))
        t = self.taskm(); pid = self.merge(t, pr="7")["pid"]
        edit_member(self.t, "负责人", status="retired")
        self._owner_says("/allow " + pid)
        self.assertEqual(self.req_of(pid)["status"], "failed")
        line = self.resolve_lines()[-1]
        self.assertTrue(line.startswith("失败（"), line)
        self.assertNotIn("状态未知", line)


if __name__ == "__main__":
    unittest.main()
