"""v6.14.0 合并审批状态机扩展与钩子边界：
- perms.ask 对 mergepr 永不自动放行，其他执行器照旧；
- merge_scope_ok 只读委托 merge_pr.rule_auto_ok 且失败关闭；
- ask_mergepr 自动/复用/作废/新单，执行中崩溃翻 uncertain，finish_auto_exec 写终态；
- scope_guard 对 tasks.py merge 的服务通道放行与边界拦截；
- irreversible_gate 有未读指令时拦截 tasks.py merge / gh pr merge，无未读时放行。

Input:  test_accept_flow.Inst（假 Claude、假 IM）与 test_scope_guard 的临时实例夹具
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；不连 IM、不调真 Agent
"""
import json
import os
import shlex
import subprocess
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_perms as TP  # noqa: E402
import test_scope_guard as SG  # noqa: E402


class MergePermTest(TP.Base):
    def ex(self, ref="o/r#1", pr=1, method="squash"):
        return {"type": "mergepr", "ref": ref, "spec": {"repo": "o/r", "pr": pr, "method": method}}

    def add_rule(self, subject="Max", kind="不可逆", key="merge:o/r", pid="r1", fp=""):
        d = self.P.load(self.tk)
        d["rules"].setdefault(subject, []).append(
            {"kind": kind, "key": key, "by": "主人", "at": time.time(), "pid": pid, "agent": None, "fp": fp})
        self.P.save(self.tk, d)

    def fake_merge(self, result=False, raises=False):
        calls = []
        def rule_auto_ok(*args):
            calls.append(args)
            if raises: raise RuntimeError("fake checker boom")
            return result
        self.tk.merge_pr = types.SimpleNamespace(rule_auto_ok=rule_auto_ok, execute_approved=lambda *a: self.fail("不得调合并回调"))
        return calls

    def test_ask_never_auto_allows_mergepr_but_other_executors_still_auto(self):
        self.add_rule(subject="Max", kind="不可逆", key="merge:o/r", pid="r1")
        calls = self.fake_merge(result=True)
        status, pid = self.P.ask(self.tk, "不可逆", "合并", ["l"], self.ex(), subject="Max", key="merge:o/r", can_always=True)
        self.assertEqual(status, "pending", "ask 对 mergepr 不能自动放行")
        self.assertEqual(self.req(pid)["status"], "pending")
        self.assertEqual(calls, [], "ask 不应调用 merge_pr 自动判定")
        self.add_rule(subject="Max", kind="对外", key="post", pid="r2")
        status2, rule2 = self.P.ask(self.tk, "对外", "动作", [], {"type": "act", "ref": "a1"}, subject="Max", key="post", can_always=True)
        self.assertEqual(status2, "auto", "其他执行器的自动放行要保持原样")
        self.assertEqual(rule2["pid"], "r2")

    def test_merge_scope_ok_delegates_and_fails_closed_without_writing(self):
        path = self.e.inst / "state" / "perms.json"
        before = path.read_bytes() if path.exists() else None
        ex, subject, to, key = self.ex(), "Max", {"task": 3}, "merge:o/r"
        if hasattr(self.tk, "merge_pr"): delattr(self.tk, "merge_pr")
        self.assertFalse(self.P.merge_scope_ok(self.tk, ex, subject, to, key), "没有 merge_pr 模块必须失败关闭")
        self.tk.merge_pr = types.SimpleNamespace()
        self.assertFalse(self.P.merge_scope_ok(self.tk, ex, subject, to, key), "没有 rule_auto_ok 必须失败关闭")
        for result in (False, None, 0, ""):
            self.fake_merge(result=result)
            self.assertFalse(self.P.merge_scope_ok(self.tk, ex, subject, to, key), f"非真值 {result!r} 不放行")
        self.fake_merge(raises=True)
        self.assertFalse(self.P.merge_scope_ok(self.tk, ex, subject, to, key), "抛异常必须失败关闭")
        calls = self.fake_merge(result=True)
        self.assertTrue(self.P.merge_scope_ok(self.tk, ex, subject, to, key))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1:], (ex, subject, to, key), "参数原样转给 rule_auto_ok")
        after = path.read_bytes() if path.exists() else None
        self.assertEqual(after, before, "merge_scope_ok 必须只读")

    def test_merge_scope_ok_rejects_non_mergepr_executor_even_if_rule_auto_ok_says_yes(self):
        """审查 F1：执行器不是 mergepr（act、空、None）时，哪怕 rule_auto_ok 恒返回 True 也不放行，且根本不去问它。"""
        calls = self.fake_merge(result=True)
        for bad in ({"type": "act", "ref": "a1"}, {}, None, "mergepr", {"type": "MERGEPR", "ref": "o/r#1"}):
            self.assertFalse(self.P.merge_scope_ok(self.tk, bad, "Max", {"task": 3}, "merge:o/r"), f"{bad!r} 不是 mergepr 执行器")
        self.assertEqual(calls, [], "非 mergepr 执行器不该转到 rule_auto_ok")
        self.assertTrue(self.P.merge_scope_ok(self.tk, self.ex(), "Max", {"task": 3}, "merge:o/r"), "mergepr 执行器照旧转给 rule_auto_ok")
        self.assertEqual(len(calls), 1)

    def break_exec_pid(self, pid):
        d = self.P.load(self.tk)
        x = next(v for v in d["reqs"] if v["id"] == pid)
        x["execution_pid"] = os.getpid() + 1000000
        self.P.save(self.tk, d)

    def test_auto_merge_lands_executing_then_finish_and_foreign_crash_is_uncertain(self):
        self.add_rule(subject="Max", kind="不可逆", key="merge:o/r", pid="r7")
        calls = self.fake_merge(result=True)
        ex = self.ex("o/r#1", 1)
        status, payload, sup = self.P.ask_mergepr(self.tk, "不可逆", "合并 PR", ["l1"], ex, subject="Max",
                                                  key="merge:o/r", to={"task": 11}, by="Max")
        self.assertEqual((status, sup), ("auto", []))
        self.assertEqual(payload["rule"]["pid"], "r7")
        pid = payload["pid"]
        self.assertEqual(len(calls), 1)
        rec = self.req(pid)
        self.assertEqual((rec["status"], rec["choice"], rec["decided_by"], rec["auto_rule"]), ("executing", "always", "rule:r7", "r7"))
        self.assertEqual((rec["execution_pid"], rec["notified"], rec["fp"], rec["to"]), (os.getpid(), True, self.P.spec_fp(ex), {"task": 11}))
        self.assertGreater(rec["executing_at"], 0)
        decisions = self.e.decisions()
        self.assertTrue(any(d.get("kind") == "权限自动允许" and d.get("rule") == "r7" for d in decisions))
        long_result = "merged: " + "x" * 600
        done = self.P.finish_auto_exec(self.tk, pid, "allowed", long_result)
        self.assertEqual((done["status"], len(done["result"]), done["result"]), ("allowed", 500, long_result[:500]))
        self.assertGreater(done["at"], 0)
        self.assertEqual(self.req(pid)["status"], "allowed")
        self.assertTrue(any(d.get("kind") == "权限请求定了" and d.get("id") == pid for d in self.e.decisions()))

        status2, payload2, _ = self.P.ask_mergepr(self.tk, "不可逆", "再合", ["l2"], self.ex("o/r#2", 2),
                                                  subject="Max", key="merge:o/r", to={"task": 12}, by="Max")
        self.assertEqual(status2, "auto")
        pid2 = payload2["pid"]
        self.assertIsNone(self.P.finish_auto_exec(self.tk, pid2, "bogus"))
        self.assertEqual(self.req(pid2)["status"], "executing", "非法终态不能改状态")
        self.break_exec_pid(pid2)
        changed = self.P.recover_interrupted(self.tk)
        self.assertIn(pid2, [x["id"] for x in changed])
        self.assertEqual(self.req(pid2)["status"], "uncertain")

        status3, payload3, _ = self.P.ask_mergepr(self.tk, "不可逆", "三合", ["l3"], self.ex("o/r#3", 3),
                                                  subject="Max", key="merge:o/r", to={"task": 13}, by="Max")
        self.assertEqual(status3, "auto")
        pid3 = payload3["pid"]
        self.break_exec_pid(pid3)
        text = self.P.list_text(self.tk)
        self.assertIn(pid3, text)
        self.assertEqual(self.req(pid3)["status"], "uncertain")

    def test_reuses_pending_same_fp_updating_to_lines_title(self):
        self.add_rule(subject="Max", kind="不可逆", key="merge:o/r", pid="r1")
        ex = self.ex("o/r#9", 9, "squash")
        status, pid, sup = self.P.ask_mergepr(self.tk, "不可逆", "旧标题", ["旧行"], ex, subject="Max",
                                              key="merge:o/r", can_always=False, to={"task": 1}, by="Max")
        self.assertEqual((status, pid, sup), ("pending", "p1", []))
        same_fp_other_key_order = {"spec": {"method": "squash", "repo": "o/r", "pr": 9}, "ref": "o/r#9", "type": "mergepr"}
        status2, pid2, sup2 = self.P.ask_mergepr(self.tk, "不可逆", "新标题", ["新行1", "新行2"], same_fp_other_key_order,
                                                 subject="Max", key="merge:o/r", can_always=False, to={"task": 2}, by="Max")
        self.assertEqual((status2, pid2, sup2), ("reuse", "p1", []))
        rec = self.req("p1")
        self.assertEqual((rec["title"], rec["lines"], rec["to"], rec["status"]), ("新标题", ["新行1", "新行2"], {"task": 2}, "pending"))
        self.assertEqual(rec["fp"], self.P.spec_fp(ex))
        self.assertEqual([x["id"] for x in self.P.load(self.tk)["reqs"]], ["p1"], "复用不另开号")

    def test_changed_fp_supersedes_old_pending_and_opens_new(self):
        status, pid, sup = self.P.ask_mergepr(self.tk, "不可逆", "旧", ["a"], self.ex("o/r#5", 5, "squash"),
                                              subject="Max", key="merge:o/r", can_always=False, to={"task": 1})
        self.assertEqual((status, pid, sup), ("pending", "p1", []))
        status2, pid2, sup2 = self.P.ask_mergepr(self.tk, "不可逆", "新", ["b"], self.ex("o/r#5", 5, "merge"),
                                                 subject="Max", key="merge:o/r", can_always=False, to={"task": 2})
        self.assertEqual((status2, pid2), ("pending", "p2"))
        self.assertEqual([x["id"] for x in sup2], ["p1"])
        old = self.P.get(self.tk, "p1")
        self.assertEqual((old["status"], old["superseded_by"]), ("superseded", "p2"))
        new = self.req("p2")
        self.assertEqual((new["status"], new["to"], new["fp"]), ("pending", {"task": 2}, self.P.spec_fp(self.ex("o/r#5", 5, "merge"))))
        self.assertEqual([x["id"] for x in self.P.load(self.tk)["reqs"]], ["p2"])

    def test_expired_old_is_superseded_not_reused_and_new_pending_survives_tick(self):
        ex = self.ex("o/r#6", 6, "squash")
        status, pid, sup = self.P.ask_mergepr(self.tk, "不可逆", "旧", ["a"], ex, subject="Max", key="merge:o/r", can_always=False)
        self.assertEqual((status, pid, sup), ("pending", "p1", []))
        now = time.time()
        d = self.P.load(self.tk)
        old = next(x for x in d["reqs"] if x["id"] == "p1")
        old.update({"status": "expired", "ts": now - self.P.LATE_S - 100, "at": now - self.P.LATE_S - 50, "ttl": 60})
        self.P.save(self.tk, d)
        status2, pid2, sup2 = self.P.ask_mergepr(self.tk, "不可逆", "新", ["b"], ex, subject="Max", key="merge:o/r", can_always=False)
        self.assertEqual((status2, pid2), ("pending", "p2"), "expired 旧单不能复用")
        self.assertEqual([x["id"] for x in sup2], ["p1"])
        self.assertEqual(self.P.get(self.tk, "p1")["status"], "superseded")
        survived = self.P.tick(self.tk, {"mergepr": lambda *a: "denied"}, now=time.time() + 1)
        self.assertEqual([x["id"] for x in survived], [], "新 pending 单不能下一拍立刻过期")
        self.assertEqual(self.req("p2")["status"], "pending")

    def test_auto_merge_supersedes_old_pending_and_expired_same_ref(self):
        """审查 F2：先落了 pending 单，主人后来加了 /always 规则，再申请走 auto 时旧单必须作废，否则主人误点旧卡会重复合入。"""
        ex = self.ex("o/r#8", 8)
        self.fake_merge(result=True)
        status, pid, sup = self.P.ask_mergepr(self.tk, "不可逆", "旧", ["a"], ex, subject="Max", key="merge:o/r", can_always=False)
        self.assertEqual((status, pid, sup), ("pending", "p1", []))
        other = self.ex("o/r#9", 9)
        status, pid_b, _ = self.P.ask_mergepr(self.tk, "不可逆", "别的 ref", ["b"], other, subject="Max", key="merge:o/r", can_always=False)
        self.assertEqual((status, pid_b), ("pending", "p2"))
        expired = self.ex("o/r#10", 10)
        status, pid_c, _ = self.P.ask_mergepr(self.tk, "不可逆", "过期的", ["c"], expired, subject="Max", key="merge:o/r", can_always=False)
        self.assertEqual(pid_c, "p3")
        d = self.P.load(self.tk); now = time.time()
        next(x for x in d["reqs"] if x["id"] == "p3").update({"status": "expired", "ts": now - self.P.LATE_S - 100})
        self.P.save(self.tk, d)
        self.add_rule(subject="Max", kind="不可逆", key="merge:o/r", pid="r9")   # 主人后来才加 /always
        status, payload, sup = self.P.ask_mergepr(self.tk, "不可逆", "旧", ["a2"], ex, subject="Max", key="merge:o/r", to={"task": 21}, by="Max")
        self.assertEqual(status, "auto")
        self.assertEqual(payload["pid"], "p4", "自动放行另开新号，不复用旧单")
        self.assertEqual(payload["rule"]["pid"], "r9")
        self.assertEqual(self.req("p4")["status"], "executing")
        self.assertEqual([x["id"] for x in sup], ["p1"], "同 ref/subject 的 pending 旧单要一起带回去")
        old = self.P.get(self.tk, "p1")
        self.assertEqual((old["status"], old["superseded_by"]), ("superseded", "p4"))
        self.assertEqual(self.req("p2")["status"], "pending", "别的 ref 不动")
        self.assertEqual(self.req("p3")["status"], "expired", "别的 ref（过期单）也不动")
        withdrawn = [x for x in self.e.decisions() if x.get("why") == self.P.superseded_text(self.tk)]
        self.assertEqual([x.get("id") for x in withdrawn], ["p1"], "作废的旧单要留审计记录")
        status2, payload2, sup2 = self.P.ask_mergepr(self.tk, "不可逆", "过期那个", ["c2"], expired, subject="Max", key="merge:o/r", by="Max")
        self.assertEqual((status2, payload2["pid"]), ("auto", "p5"))
        self.assertEqual([x["id"] for x in sup2], ["p3"], "expired 旧单在自动放行时同样作废")
        self.assertEqual(self.P.get(self.tk, "p3")["status"], "superseded")
        self.assertEqual(self.req("p2")["status"], "pending")


class MergeScopeGuardTest(SG.ScopeGuardFixture):
    def raw_scope(self, command, harness, scope="exec"):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "LANG": "C.UTF-8",
               "FCB_OWNER": "1", "FCB_CONFIG": str(self.config), "YB_HOOK_LOG": str(self.hook_log),
               "FCB_SCOPE": self.scope[scope], "YB_HARNESS": harness}
        data = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.repo)}
        r = subprocess.run([sys.executable, str(self.inst / "hooks" / "scope_guard.py")], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=40)
        return r.returncode, r.stdout + r.stderr

    def test_merge_service_channel_allows_exact_forms_with_mark_across_harnesses(self):
        tp = os.path.realpath(str(self.inst / "tasks.py"))
        ok_cmd = f"python3 {shlex.quote(tp)} merge --pr https://example.invalid/o/r/pull/1 --method squash"
        for harness in ("agy", "devin", "pi"):
            with self.subTest(harness=harness):
                rc, out = self.raw_scope(ok_cmd, harness)
                self.assertEqual(rc, 0, out[-500:])
                self.assertIn("yb-service-control", out, "服务通道放行要带 SERVICE_MARK")
        for harness, native, args in (("agy", "run_command", {"CommandLine": ok_cmd}),
                                      ("devin", "exec", {"command": ok_cmd}),
                                      ("pi", "bash", {"command": ok_cmd})):
            with self.subTest(adapter=harness):
                rc, out = self.call(harness, native, args, scope="exec")
                self.assertEqual(rc, 0, "服务通道命令经适配器应放行（不需要改写箱）：" + out[-500:])

    def test_merge_service_channel_rejects_heredoc_chains_file_flags_and_no_bash(self):
        tp = os.path.realpath(str(self.inst / "tasks.py"))
        base = f"python3 {shlex.quote(tp)} merge --pr https://example.invalid/o/r/pull/1 --method squash"
        bad = [
            base + " <<'EOF'\nhi\nEOF",
            base + " && touch x",
            base + " | cat",
            base + " > out.txt",
            f"python3 {shlex.quote(tp)} merge --pr o/r#1 --from-file /tmp/x",
            f"python3 {shlex.quote(tp)} merge --pr o/r#1 --body-file /tmp/x",
            f"python3 {shlex.quote(tp)} merge --pr o/r#1 --secret-file /tmp/x",
        ]
        for harness in ("agy", "devin", "pi"):
            for command in bad:
                with self.subTest(harness=harness, command=command):
                    rc, out = self.raw_scope(command, harness)
                    self.assertNotIn("yb-service-control", out, "非精确服务通道命令不能带 SERVICE_MARK")
        readonly = self.work / "scopes" / "merge-readonly.json"
        obj = json.loads(Path(self.scope["exec"]).read_text(encoding="utf-8"))
        obj["caps"] = ["fs.read.file", "fs.search.content", "fs.search.path"]
        obj["tools"] = ["Read", "Grep", "Glob"]
        readonly.write_text(json.dumps(obj), encoding="utf-8")
        self.scope["merge-readonly"] = str(readonly)
        self.addCleanup(lambda: self.scope.pop("merge-readonly", None))
        for harness in ("agy", "claude"):
            with self.subTest(harness=harness):
                rc, out = self.raw_scope(base, harness, scope="merge-readonly")
                self.assertEqual(rc, 2, "没有 Bash 权限的成员不能被 merge 通道放行：" + out[-500:])
        for harness, native, args in (("agy", "run_command", {"CommandLine": base + " && touch x"}),
                                      ("devin", "exec", {"command": base + " <<'EOF'\nhi\nEOF"})):
            with self.subTest(adapter=harness):
                rc, out = self.call(harness, native, args, scope="exec")
                self.assertEqual(rc, 2, "没有改写箱时，非精确服务通道命令要拒绝：" + out[-500:])


class MergeIrreversibleGateTest(unittest.TestCase):
    def test_merge_commands_blocked_with_unread_inbox_and_allowed_when_clear(self):
        e = A.Inst(self)
        with_unread = e.task()
        clear = e.task(title="空收件箱")
        e.t.inbox_add(with_unread["id"], "主人", True, "先别合并")
        tp = shlex.quote(os.path.realpath(str(e.inst / "tasks.py")))
        inst = shlex.quote(os.path.realpath(str(e.inst)))
        hit = [
            f"python3 {tp} merge --pr https://example.invalid/o/r/pull/1 --method squash",
            f"cd {inst} && tasks.py merge --pr 20",
            "gh pr merge 1 --squash",
            "gh -R o/r pr merge 1 --merge",
            "bash -c 'gh pr merge 1'",
        ]
        safe = [
            f"python3 {tp} reply --text hi",
            "gh pr view 1",
            "gh pr checks 1",
            "git status",
            "echo 'tasks.py merge --pr 1'",
            "grep -n 'gh pr merge' README.md",
        ]
        for cmd in hit:
            with self.subTest(unread=True, cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 2, cmd + "\n" + r.stderr)
            with self.subTest(unread=False, cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=clear["id"])
                self.assertEqual(r.returncode, 0, cmd + "\n" + r.stderr)
        for cmd in safe:
            with self.subTest(unread=True, safe=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 0, "不该误拦：" + cmd + "\n" + r.stderr)

    def test_channel_text_mentioning_merge_is_not_blocked_with_unread_inbox(self):
        """验收 F1 根因 1：消息通道的 --text 正文是说话，不是命令。有未读指令时正文提到 tasks.py merge / gh pr merge 也要放行。"""
        e = A.Inst(self)
        with_unread = e.task()
        e.t.inbox_add(with_unread["id"], "主人", True, "先别合并")
        tp = shlex.quote(os.path.realpath(str(e.inst / "tasks.py")))
        text = "待会走 tasks.py merge 和 gh pr merge 合并"
        ok = [f"python3 {tp} reply --text {shlex.quote(text)}", f"python3 {tp} send --to 主人 --text {shlex.quote(text)}",
              f"python3 {tp} progress --text {shlex.quote(text)}", f"python3 {tp} ask --text {shlex.quote(text)}",
              f"python3 {tp} handback --verdict done --text {shlex.quote(text)}", f"python3 {tp} inbox i1",
              f"timeout 30 python3 {tp} reply --text {shlex.quote(text)}",
              f"python3 {tp} reply --text {shlex.quote('跑 python -c 看看，然后 tasks.py merge')}",
              "echo 'gh pr merge'", "gh api repos/o/r/pulls/1", "gh pr view 1", "git status"]
        for cmd in ok:
            with self.subTest(cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 0, "不该误拦：" + cmd + "\n" + r.stderr)

    def test_only_this_instance_tasks_py_merge_is_blocked_following_cd(self):
        """验收 F1 根因 2：只有确实指向本实例 tasks.py 的 merge 才拦；项目里同名的 tasks.py 不拦；有 cd 时跟着 cd 解析。"""
        e = A.Inst(self)
        with_unread = e.task()
        clear = e.task(title="空收件箱")
        e.t.inbox_add(with_unread["id"], "主人", True, "先别合并")
        tp = os.path.realpath(str(e.inst / "tasks.py"))
        inst = shlex.quote(os.path.realpath(str(e.inst)))
        other = e.work / "other_proj"
        other.mkdir(parents=True, exist_ok=True)
        (other / "tasks.py").write_text("print('user script')\n", encoding="utf-8")
        blocked = [f"python3 {shlex.quote(tp)} merge --pr 20", f"cd {inst} && python3 tasks.py merge --pr 20",
                   f"cd {inst} && python3 ./tasks.py merge --pr 20"]
        allowed = [f"python3 {shlex.quote(str(other / 'tasks.py'))} merge --pr 1", f"cd {shlex.quote(str(other))} && python3 tasks.py merge --pr 1",
                   f"cd {shlex.quote(str(other))} && tasks.py merge --pr 1"]
        for cmd in blocked:
            with self.subTest(unread=True, cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 2, "本实例 merge 该拦：" + cmd + "\n" + r.stderr)
            with self.subTest(unread=False, cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=clear["id"])
                self.assertEqual(r.returncode, 0, "无未读指令放行：" + cmd + "\n" + r.stderr)
        for cmd in allowed:
            with self.subTest(unread=True, other=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 0, "别人的 tasks.py 不该拦：" + cmd + "\n" + r.stderr)

    def test_gh_api_merge_writes_blocked_and_reads_allowed(self):
        """验收 F2：gh api 的合并写法（REST pulls/N/merge 非 GET、GraphQL mergePullRequest）拦；只读查询放行。"""
        e = A.Inst(self)
        with_unread = e.task()
        clear = e.task(title="空收件箱")
        e.t.inbox_add(with_unread["id"], "主人", True, "先别合并")
        hit = ["gh api -X PUT repos/o/r/pulls/1/merge", "gh api --method POST repos/o/r/pulls/1/merge",
               "gh api -XPUT repos/o/r/pulls/1/merge -f merge_method=squash", "gh api repos/o/r/pulls/1/merge -f merge_method=squash",
               "gh api -X PUT https://api.github.com/repos/o/r/pulls/12/merge",
               "gh api graphql -f query='mutation { mergePullRequest(input:{pullRequestId:\"x\"}) { pullRequest { state } } }'",
               "gh api graphql --input query.json -F query='mutation{ mergePullRequest(input:{}){ merged } }'",
               "gh -R o/r api -X DELETE repos/o/r/pulls/1/merge"]
        ok = ["gh api repos/o/r/pulls/1", "gh api repos/o/r/pulls/1/files", "gh api repos/o/r/pulls/1/merge",
              "gh api -X GET repos/o/r/pulls/1/merge", "gh api repos/o/r/pulls/1/comments -f per_page=1 -X GET",
              "gh api graphql -f query='query { viewer { login } }'",
              "gh api -X POST repos/o/r/issues/1/comments -f body='see pulls/1/merge'"]
        for cmd in hit:
            with self.subTest(unread=True, cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 2, "合并写法该拦：" + cmd + "\n" + r.stderr)
            with self.subTest(unread=False, cmd=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=clear["id"])
                self.assertEqual(r.returncode, 0, "无未读指令放行：" + cmd + "\n" + r.stderr)
        for cmd in ok:
            with self.subTest(unread=True, ok=cmd):
                r = e.bash("irreversible_gate.py", cmd, FCB_TASK_ID=with_unread["id"])
                self.assertEqual(r.returncode, 0, "只读不该拦：" + cmd + "\n" + r.stderr)


if __name__ == "__main__":
    unittest.main()
