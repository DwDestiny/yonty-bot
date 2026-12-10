"""P1b MR5 盲验收：权限跟成员走，换 harness 不清权限；只按冻结约定写，不看实现分支。

Input:  test_ops_cmds.Harness 的临时实例；假的 agy/Devin/Pi/ZCode 命令、假的 IM 事件、实例钩子和 tasks.py 子进程；
        不联网，不起真 IM，不跑真智能体，PATH 最前面全是夹具程序
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，验收负责人按约定维护；实现负责人不要改这里

冻结约定 MR5 一节逐句：
1. 成员已批项目外读在 Claude 下批准后，成员改到 agy/Devin/Pi/ZCode，有效读路径逐项相同；不需要为同一份读重新审批。【公开入口:E1/E6】
2. 反向从 agy 换回 Claude 也一样；不再存在“换 Claude 不失效、换别家失效”的不对称。【公开入口:E1/E6】
3. 带权限范围的成员任务失败交接、超时重跑、`/model` 改 harness 时，若被拒绝，机器可读原因码只属于 MR5 的 8 个枚举；测试枚举全部拒绝输出，断言不出现 `PERM_AGENT_BOUND` 或对应中文旧文案。【公开入口:E6】
4. `hand_over` 成功后任务记录的 `scope` 是非空路径，文件存在；新文件的 `freeze_id` 与交接前不同，`profile/caps/read/mcp` 与交接前已冻结 fixed 值逐项相同，live 动作/设备按成员当前有效范围重算。测试断言 `scope` 不是空串，也不是旧文件路径复用。【公开入口:E6】
5. `hand_over` 冻结失败时任务不开工，`scope` 不被清空，失败事件含 `scope` 冻结失败原因。【公开入口:E6】
6. 升级前已批准的 `approved.agent` 迁移后只作审计展示；升级回执明说“已批项目外权限现在跨 harness 有效”，并列出相关成员。【公开入口:E7】
7. 升级前待批的成员权限申请不再因为成员换 harness 自动作废；批准时写入的是成员权限，不写 harness 条件。【公开入口:E7】
8. 主人收回成员项目外权限后，正在跑任务的 live 动作/设备仍立刻收紧；fixed 读/MCP/工具仍下一个任务生效。两条的旧语义逐字不变。【公开入口:E1/E5】

原因码全集（冻结约定 MR5）：EXPLICIT_AGENT、AGENT_NOT_INSTALLED、MODEL_UNAVAILABLE、RULES_TOO_LARGE、
RESUME_UNSUPPORTED、CAPABILITY_MISSING、SHELL_BOUNDARY_UNSUPPORTED、CLOUD_SCOPE_UNSUPPORTED。
旧理由“权限是按它现在这家批的，不跨智能体”不得再出现。

文末“MR5 开工前”主幕僚裁定第 1 条：
被 deny_extra 锁住的目录，在搜索或列出它的上级目录时也不能露出里面的文件名和内容。非 Claude 的搜索类工具调用带上排除
（能带就带）；带不了排除的工具，搜索根是被锁目录的上级时拒绝并说明。Claude 保持主干行为。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from test_acc_agent_discover import AGY_MODELS, DEVIN_MODELS, FAKE  # noqa: E402

AGY_MODEL = "gemini-4-neon-high"
DEVIN_MODEL = "swe-2-1-max"
PI_MODEL = "cheap/model-id"
ZCODE_MODEL = "glm-test"
REASON_CODES = (
    "EXPLICIT_AGENT", "AGENT_NOT_INSTALLED", "MODEL_UNAVAILABLE", "RULES_TOO_LARGE",
    "RESUME_UNSUPPORTED", "CAPABILITY_MISSING", "SHELL_BOUNDARY_UNSUPPORTED", "CLOUD_SCOPE_UNSUPPORTED",
)
OLD_WORDING = ("PERM_AGENT_BOUND", "权限是按它现在这家批的", "不跨智能体")


class MR5(OC.Harness):
    """MR5 共用夹具：五家假 harness 都显式配好；成员操作走真的 tasks.py member 子进程（E1）。"""

    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix="yb-fake-mr5-"))
        self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for n in ("agy", "devin"):
            p = self.fdir / n
            p.write_text(FAKE % {"py": sys.executable, "dir": str(self.fdir)}, encoding="utf-8")
            p.chmod(0o755)
        (self.fdir / "agy.models").write_text(AGY_MODELS, encoding="utf-8")
        (self.fdir / "devin.models").write_text(DEVIN_MODELS, encoding="utf-8")
        (self.fdir / "devin.auth").write_text("Logged in as someone@example.com\n", encoding="utf-8")
        for n in ("pi", "zcode"):
            p = self.fdir / n
            p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            p.chmod(0o755)
        hit = shutil.which("claude", path=self.e.env["PATH"])
        self.assertEqual(os.path.realpath(hit or ""), os.path.realpath(self.e.bin / "claude"), "PATH 混进了真的 claude")
        self.configure_harnesses()
        self._member_n = 0

    # ---- 实例配置和命令入口 ----
    def set_tasks(self, **kv):
        p = self.e.inst / "config.json"
        cfg = json.loads(p.read_text(encoding="utf-8"))
        for k, v in kv.items():
            cfg["tasks"][k] = json.loads(json.dumps(v))
            self.t.T[k] = json.loads(json.dumps(v))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def configure_harnesses(self, agy_transport="stream-json", zcode_model=ZCODE_MODEL, devin_cloud=False):
        agy = {"bin": str(self.fdir / "agy"), "model": AGY_MODEL, "transport": agy_transport, "max_min": 60}
        devin = {"bin": str(self.fdir / "devin"), "model": DEVIN_MODEL, "max_min": 60}
        if devin_cloud: devin["cloud"] = {"on": True, "repos": ["owner/proj"], "platform": "linux"}
        pi = {"bin": str(self.fdir / "pi"), "model": PI_MODEL,
              "providers": {"cheap": {"baseUrl": "http://127.0.0.1:9/v1", "api": "openai-completions", "apiKey": "$CHEAP_API_KEY"}}}
        zcode = {"cmd": [sys.executable, str(self.fdir / "zcode")]}
        if zcode_model: zcode["model"] = zcode_model
        self.set_tasks(agents={"agy": agy, "devin": devin, "pi": pi, "zcode": zcode},
                       agents_order=["claude", "agy", "devin", "pi", "zcode"])

    def turn(self, *argvs):
        """主人私聊的一轮：假主控在这一轮里依次跑 python3 tasks.py …。返回每条命令最后一行 JSON 回执。"""
        n0 = len(self.outs)
        self.turns([("好", [(list(a), "") for a in argvs])])
        self.say("办一下")
        got = self.outs[n0:]
        if len(got) != len(argvs): self.fail(f"这一轮应当跑 {len(argvs)} 条命令，实际跑了 {len(got)} 条")
        recs = []
        for r in got:
            lines = [x for x in r.stdout.splitlines() if x.strip()]
            self.assertTrue(lines, f"tasks.py 没有回执：{r.stderr!r}")
            recs.append(json.loads(lines[-1]))
        return recs

    def op(self, args):
        rec = self.turn(args)[0]
        out = (self.outs[-1].stdout or "") + (self.outs[-1].stderr or "")
        return rec, out

    def owner(self, text):
        ev = self.e.ev(text, sender=A.OWNER)
        n = len(self.e.sent)
        self.b.dispatch(ev)
        self.e.drain()
        return "\n".join(c for a, mid, c in self.e.sent[n:] if a == "reply" and mid == ev["message_id"])

    # ---- 成员和范围夹具 ----
    def approve_member_requests(self, member=""):
        rows = [x for x in self.t.members.load(self.t._me())["approvals"] if x.get("status") == "pending" and (not member or x.get("member") == member)]
        for x in rows:
            out = self.owner(f"/approve {x['id']}")
            self.assertIn("批", out, f"夹具：批准 {x['id']} 没成：{out}")
        return [x["id"] for x in rows]

    def new_name(self, base="小权"):
        self._member_n += 1
        return f"{base}{self._member_n}"

    def member_cli(self, name=None, read=(), tools="Read Grep Glob Bash", mcp=(), devices=(), actions=(), agent="", approve=True):
        """经 E1 建一个带权限范围的成员；项目外项由主人按公开斜杠命令批准。"""
        name = name or self.new_name()
        args = ["member", "--do", "add", "--name", name, "--repo", str(self.e.repo),
                "--intro", f"人设-{name}", "--objective", f"目标-{name}", "--tools", tools]
        if agent: args += ["--agent", agent]
        vals = []
        if read: vals += ["--read", " ".join(str(x) for x in read)]
        if mcp: vals += ["--mcp", " ".join(mcp)]
        if devices: vals += ["--devices", " ".join(devices)]
        if actions: vals += ["--actions", " ".join(actions)]
        if vals: args += vals + ["--why", "验收要核对项目外权限"]
        rec, out = self.op(args)
        self.assertTrue(rec.get("ok"), out)
        ids = self.approve_member_requests(name) if approve else []
        return name, ids

    def set_member(self, name, *args):
        rec, out = self.op(["member", "--do", "set", "--name", name, *args])
        self.assertTrue(rec.get("ok"), out)
        return rec, out

    def member(self, name):
        m = self.t.members.get(self.t._me(), name)
        self.assertTrue(m, f"夹具：成员 {name} 不存在")
        return m

    def effective(self, name):
        return self.t.members.effective(self.t._me(), self.member(name))

    def scope_obj(self, task):
        t = self.t.load(task["id"])
        p = t.get("scope") or ""
        self.assertTrue(p, "夹具：任务应当带权限范围文件")
        self.assertTrue(os.path.isfile(p), p)
        return json.loads(Path(p).read_text(encoding="utf-8"))

    def fixed_part(self, sc):
        return {k: deepcopy(sc.get(k)) for k in ("profile", "caps", "read", "mcp")}

    def make_task(self, name, agent="claude", status="failed", **kw):
        x = dict(member=name, thing="MR5-" + name, title="MR5 " + name, verify="true", status=status)
        if agent != "claude": x["agent"] = agent
        x.update(kw)
        return self.e.task(**x)

    def scoped_task(self, agent="claude", **kw):
        shared = self.e.work / ("shared-" + self.new_name("范围"))
        shared.mkdir(exist_ok=True)
        name, _ids = self.member_cli(read=[shared])
        return self.make_task(name, agent=agent, **kw)

    # ---- hand_over / retier 输出 ----
    def capture(self, fn, *args):
        """只把拒绝/失败原因当文本返回；成功时返回值是接手提示，不是回执，统一折成空串。"""
        try:
            fn(*args)
            return ""
        except Exception as e:
            return str(e)

    def handover_out(self, task):
        return self.capture(self.t.hand_over, task["id"], "验收交接", "上一家没做成", "")

    def retier_out(self, task, agent):
        """E6 的 /model 公开入口：主人私聊发斜杠命令，返回服务给人看的那条回执。"""
        return self.owner(f"/model {self.t.ref(task)} {agent}")

    def assert_reason(self, out, code):
        self.assertRegex(out, rf"(?<![A-Z0-9_]){re.escape(code)}(?![A-Z0-9_])", out)
        for bad in OLD_WORDING:
            self.assertNotIn(bad, out, out)


class CrossHarness(MR5):
    """MR5 句 1、2、4、5：批准跨家有效；交接重新冻结；冻结失败不开工。"""

    def test_approved_outside_read_follows_member_from_claude_to_every_harness(self):
        """句 1：Claude 下批准的项目外读，成员依次改到 agy/Devin/Pi/ZCode，有效读路径逐项相同，不新增审批。"""
        shared = self.e.work / "acc-cross-read"
        shared.mkdir(exist_ok=True)
        name, ids = self.member_cli(read=[shared])
        self.assertTrue(ids, "夹具：项目外读应当先有一条审批")
        before = self.effective(name)["read"]
        self.assertIn(os.path.realpath(shared), before)
        for agent in ("agy", "devin", "pi", "zcode"):
            with self.subTest(agent=agent):
                n0 = len(self.t.members.load(self.t._me())["approvals"])
                self.set_member(name, "--agent", agent)
                self.assertEqual(self.member(name).get("agent"), agent)
                self.assertEqual(self.effective(name)["read"], before, "同一份已批项目外读换了 harness 也不能少")
                self.assertEqual(len(self.t.members.load(self.t._me())["approvals"]), n0, "换 harness 不得为同一份读重新审批")

    def test_reverse_switch_from_agy_back_to_claude_keeps_the_same_approval(self):
        """句 2：agy 下批准的同一份项目外读，换回 Claude 也逐项相同；两个方向都不重新审批。"""
        shared = self.e.work / "acc-reverse-read"
        shared.mkdir(exist_ok=True)
        name, ids = self.member_cli(read=[shared], agent="agy")
        before = self.effective(name)["read"]
        self.assertIn(os.path.realpath(shared), before)
        n0 = len(self.t.members.load(self.t._me())["approvals"])
        self.set_member(name, "--agent", "claude")
        self.assertEqual(self.member(name).get("agent") or "claude", "claude")
        self.assertEqual(self.effective(name)["read"], before)
        self.assertEqual(len(self.t.members.load(self.t._me())["approvals"]), n0)

    def test_successful_handover_refreezes_scope_and_keeps_fixed_values(self):
        """句 4：交接成功后 scope 非空、不是旧路径复用；freeze_id 变，profile/caps/read/mcp 逐项不变，live 按当前有效范围重算。"""
        d = self.e.inst / "actions"
        d.mkdir(exist_ok=True)
        for action in ("note", "post"):
            (d / f"{action}.json").write_text(json.dumps({"script": "true", "params": {}, "danger": "", "why": "验收用"}, ensure_ascii=False), encoding="utf-8")
        shared = self.e.work / "acc-handover-read"
        shared.mkdir(exist_ok=True)
        name, _ids = self.member_cli(read=[shared], mcp=["acc-mcp"], actions=["note", "post"], devices=["testbox", "testbox2"])
        t = self.make_task(name, agent="claude", status="failed")
        before = self.t.load(t["id"])
        old_path, old_scope = before.get("scope") or "", self.scope_obj(t)
        self.assertTrue(old_path and os.path.isfile(old_path))
        self.set_member(name, "--actions", "note", "--devices", "testbox", "--why", "收回一部分 live 权限")
        out = self.handover_out(t)
        after = self.t.load(t["id"])
        self.assertEqual(out, "", "hand_over 应当成功：" + out)
        new_path = after.get("scope") or ""
        self.assertTrue(new_path, "交接后 scope 不得是空串")
        self.assertNotEqual(new_path, old_path, "交接后不得复用旧范围文件路径")
        self.assertTrue(os.path.isfile(new_path), new_path)
        new_scope = json.loads(Path(new_path).read_text(encoding="utf-8"))
        self.assertTrue(new_scope.get("freeze_id"), new_scope)
        self.assertNotEqual(new_scope.get("freeze_id"), old_scope.get("freeze_id"))
        self.assertEqual(self.fixed_part(new_scope), self.fixed_part(old_scope), "fixed 的 profile/caps/read/mcp 必须逐项沿用交接前冻结值")
        eff = self.t.members.effective_scope(self.t._me(), self.t.load(t["id"]))
        self.assertEqual(eff.get("actions"), ["note"], "live 动作按交接时成员当前有效范围重算")
        self.assertEqual(eff.get("devices"), ["testbox"], "live 设备按交接时成员当前有效范围重算")

    def test_handover_freeze_failure_keeps_scope_and_records_why(self):
        """句 5：交接时读不出交接前冻结快照，任务不开工、scope 不清空，失败原因里能认出 scope 冻结失败。"""
        t = self.scoped_task(status="failed")
        before = self.t.load(t["id"])
        old_path = before.get("scope") or ""
        self.assertTrue(old_path and os.path.isfile(old_path))
        old_bytes = Path(old_path).read_bytes()
        Path(old_path).write_text("{bad scope json", encoding="utf-8")
        self.assertNotEqual(Path(old_path).read_bytes(), old_bytes, "夹具：交接前冻结快照必须真的被弄坏")
        out = self.handover_out(t)
        after = self.t.load(t["id"])
        self.assertEqual(after.get("scope"), old_path, "冻结失败不得清空或替换 scope")
        self.assertEqual(Path(old_path).read_bytes(), b"{bad scope json", "冻结失败不得改写或删除原范围文件")
        self.assertNotIn(after.get("status"), ("approved", "running"), "冻结失败不得开工")
        events = "\n".join(str(x) for x in self.t.events(t["id"]))
        combined = out + "\n" + events
        self.assertIn("scope", combined, combined)
        self.assertTrue("冻结" in combined or "freeze" in combined.lower(), combined)


class ReasonCodes(MR5):
    """MR5 句 3：三类换 harness 入口的机器可读原因码；8 个枚举逐个触发。"""

    def test_all_refusal_reason_codes_and_no_legacy_permission_wording(self):
        """失败交接、超时重跑和 /model 的拒绝输出都只认 8 个机器可读原因码；每个枚举都有至少一条场景断言。"""
        with self.subTest(code="EXPLICIT_AGENT"):
            # 同一个显式点名场景分别走失败交接、超时重跑计划、/model 三个入口。
            t = self.scoped_task(status="failed", agent_req="claude", agent_auto=False)
            self.assert_reason(self.retier_out(t, "agy"), "EXPLICIT_AGENT")
            self.assert_reason(self.handover_out(t), "EXPLICIT_AGENT")
            cur = self.t.load(t["id"])
            can_up, up = self.t.swap_plan(cur, True)
            self.assertTrue(can_up, "夹具：显式点名的失败重跑计划应当走到 hand_over 这道统一拦截")
            self.assert_reason(self.capture(up, t["id"], "超时重跑验收", "上一家没做成", ""), "EXPLICIT_AGENT")

        with self.subTest(code="AGENT_NOT_INSTALLED"):
            # 目标 Pi 的配置还在，程序文件已经不在。断言失败也要先恢复夹具，后面的枚举不受它影响。
            (self.fdir / "pi").unlink()
            try:
                t = self.scoped_task(status="failed")
                self.assert_reason(self.retier_out(t, "pi"), "AGENT_NOT_INSTALLED")
            finally:
                (self.fdir / "pi").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                (self.fdir / "pi").chmod(0o755)

        with self.subTest(code="MODEL_UNAVAILABLE"):
            # ZCode 程序在，但配置里没有可用模型。
            self.configure_harnesses(zcode_model="")
            try:
                t = self.scoped_task(status="failed")
                self.assert_reason(self.retier_out(t, "zcode"), "MODEL_UNAVAILABLE")
            finally:
                self.configure_harnesses()

        with self.subTest(code="RULES_TOO_LARGE"):
            # 项目常驻提示词把 agy 的规则文件撑过它的上限。
            d = self.e.inst / "prompts" / "项目"
            d.mkdir(parents=True, exist_ok=True)
            prompt = d / "proj.md"
            prompt.write_text("# 项目的长期要求\n" + "- 很长的一条\n" * 1500, encoding="utf-8")
            try:
                t = self.scoped_task(status="failed")
                self.assert_reason(self.retier_out(t, "agy"), "RULES_TOO_LARGE")
            finally:
                prompt.unlink()

        with self.subTest(code="RESUME_UNSUPPORTED"):
            # 夹具把目标 harness 的能力事实改成不支持续接；等待中的成员对话轮换它必须失败关闭。
            cls = self.t.agents.AGENTS["zcode"]
            old_caps = dict(cls.caps)
            cls.caps = dict(old_caps, resume=False)
            try:
                t = self.scoped_task(status="waiting")
                self.t.update(t["id"], chat=True)
                t = self.t.load(t["id"])
                self.assert_reason(self.retier_out(t, "zcode"), "RESUME_UNSUPPORTED")
            finally:
                cls.caps = old_caps

        with self.subTest(code="CAPABILITY_MISSING"):
            # Pi 没有结构化搜索工具；带 fs.search.* 的只读/执行范围换给它是能力缺口，不把权限范围改窄。
            t = self.scoped_task(status="failed")
            self.assert_reason(self.retier_out(t, "pi"), "CAPABILITY_MISSING")

        with self.subTest(code="SHELL_BOUNDARY_UNSUPPORTED"):
            # agy ACP 不能改写 shell；夹具的 stream-json 预检也不可用。
            p = self.fdir / "agy"
            original = FAKE % {"py": sys.executable, "dir": str(self.fdir)}
            body = original.replace("if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox'); sys.exit(0)",
                                    "if a[:1] == ['--help']: print('--output-format --conversation --model --effort'); sys.exit(0)\nif '--input-format' in a or 'stream-json' in a: sys.stderr.write('stream-json unavailable\n'); sys.exit(1)")
            p.write_text(body, encoding="utf-8")
            p.chmod(0o755)
            self.configure_harnesses(agy_transport="acp")
            try:
                t = self.scoped_task(status="failed")
                self.assert_reason(self.retier_out(t, "agy"), "SHELL_BOUNDARY_UNSUPPORTED")
            finally:
                p.write_text(original, encoding="utf-8")
                p.chmod(0o755)
                self.configure_harnesses()

        with self.subTest(code="CLOUD_SCOPE_UNSUPPORTED"):
            # 带范围的成员任务要云端执行时，Devin 云端不是本设计支持的权限中介；换回 Claude 也不能借“内置兜底”绕过同一张表。
            self.configure_harnesses(devin_cloud=True)
            t = self.scoped_task(status="failed", exec="cloud")
            self.assert_reason(self.retier_out(t, "devin"), "CLOUD_SCOPE_UNSUPPORTED")
            self.t.update(t["id"], agent="agy")
            self.assert_reason(self.retier_out(self.t.load(t["id"]), "claude"), "CLOUD_SCOPE_UNSUPPORTED")

    def test_shell_boundary_matrix_for_five_harnesses(self):
        """句 1 的五家表驱动回归：有读边界又有 shell 时，只有 shell 真进沙箱的 Claude/Pi/ZCode 能接；
        有读边界没有 shell、或有 shell 没有读边界时，shell 边界不额外拦。能力只写 Read/Bash，免得搜索能力缺口遮住这条。"""
        def shell_task(name, tools, boundary=True):
            shared = self.e.work / ("shared-" + name)
            shared.mkdir(exist_ok=True)
            member, _ids = self.member_cli(name=name, read=[shared] if boundary else [], tools=tools)
            task = self.make_task(member, agent="claude", status="failed")
            if not boundary:
                path = Path(task["scope"])
                sc = json.loads(path.read_text(encoding="utf-8"))
                for k in ("scope_version", "caps_catalog", "profile", "caps", "freeze_id", "enforce_read"): sc.pop(k, None)   # 旧范围形状：只有旧工具名，没有读边界标记
                path.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
            return self.t.load(task["id"])

        legacy = shell_task("旧边界壳", "Read Bash", True)
        path = Path(legacy["scope"])
        sc = json.loads(path.read_text(encoding="utf-8"))
        for k in ("scope_version", "caps_catalog", "profile", "caps", "freeze_id", "enforce_read"): sc.pop(k, None)   # 旧范围形状：没有 v2 头，但 read 名单本身就是读边界
        path.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        legacy = self.t.load(legacy["id"])
        cases = (
            ("boundary+shell", shell_task("边界壳", "Read Bash", True), {"claude": "", "agy": "SHELL_BOUNDARY_UNSUPPORTED", "devin": "SHELL_BOUNDARY_UNSUPPORTED", "pi": "", "zcode": ""}),
            ("legacy-boundary+shell", legacy, {"claude": "", "agy": "SHELL_BOUNDARY_UNSUPPORTED", "devin": "SHELL_BOUNDARY_UNSUPPORTED", "pi": "", "zcode": ""}),
            ("boundary-no-shell", shell_task("边界读", "Read", True), {n: "" for n in ("claude", "agy", "devin", "pi", "zcode")}),
            ("shell-no-boundary", shell_task("壳无界", "Read Bash", False), {n: "" for n in ("claude", "agy", "devin", "pi", "zcode")}),
        )
        for case_name, task, wants in cases:
            for harness, want in wants.items():
                with self.subTest(case=case_name, harness=harness):
                    self.assertEqual(self.t.agents.switch_unfit(self.t._me(), harness, task)[0], want)


class UpgradeMigration(MR5):
    """MR5 句 6、7：升级迁移回执和待批申请。"""

    def migrate_now(self):
        r = subprocess.run([sys.executable, str(A.ROOT / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"],
                           capture_output=True, text=True, env=self.e.env, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.b.migrate_start()
        self.b.save(self.b.UPGRADE_FILE, {
            "status": "done", "from": "old", "to": "new", "commit": "abc",
            "origin": {"channel": "feishu", "chat_id": "oc_p", "chat_type": "p2p", "message_id": "om_up", "sender_id": A.OWNER},
            "requested": time.time(), "updated": time.time(),
        })
        n0 = len(self.e.sent)
        self.b.upgrade_tick()
        self.e.drain()
        owner_text = "\n".join(x[2] for x in self.e.sent[n0:] if x[0] == "reply")
        return r.stdout + r.stderr + "\n" + owner_text

    def legacy_member_file(self):
        p = self.e.inst / "state" / "members.json"
        return p, json.loads(p.read_text(encoding="utf-8"))

    def write_member_file(self, p, d):
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    def test_upgrade_receipt_says_approved_outside_permissions_now_cross_harness(self):
        """句 6：升级前 approved.agent 只留审计；回执逐字说明跨 harness 有效并列出相关成员，迁移后审批仍有效。"""
        shared = self.e.work / "acc-upgrade-approved"
        shared.mkdir(exist_ok=True)
        name = self.new_name("迁移")
        name, _ids = self.member_cli(name=name, read=[shared])
        p, d = self.legacy_member_file()
        rec = d["members"][name]
        rec["agent"] = "agy"
        rec.setdefault("approved", {})["agent"] = "claude"   # 升级前旧形状：批准记在另一家门下
        self.write_member_file(p, d)
        receipt = self.migrate_now()
        self.assertIn("已批项目外权限现在跨 harness 有效", receipt)
        self.assertIn(self.t.members.display(self.member(name)), receipt)
        after = self.member(name)
        self.assertEqual((after.get("approved") or {}).get("agent"), "claude", "approved.agent 只能作历史审计字段保留")
        self.assertIn(os.path.realpath(shared), self.effective(name)["read"], "迁移后这份批准不得再按 agent 失效")

    def test_pending_member_permission_request_survives_harness_change_across_upgrade(self):
        """句 7：升级前待批申请不因成员换 harness 自动作废；迁移后仍能批准，批准生效的是成员权限。"""
        name, _ = self.member_cli(read=[], approve=False)
        shared = self.e.work / "acc-upgrade-pending"
        shared.mkdir(exist_ok=True)
        self.set_member(name, "--read", str(shared), "--why", "升级前申请读共享目录")
        p, d = self.legacy_member_file()
        pend = [x for x in d["approvals"] if x.get("member") == name and x.get("status") == "pending"]
        self.assertTrue(pend, "夹具：应当有一条待批成员权限申请")
        aid = pend[-1]["id"]
        pend[-1]["agent"] = "claude"
        d["members"][name]["agent"] = "agy"   # 升级前换过 harness 的旧状态
        self.write_member_file(p, d)
        self.migrate_now()
        p, d = self.legacy_member_file()
        row = next((x for x in d["approvals"] if x.get("id") == aid), None)
        self.assertTrue(row, "迁移不得丢掉待批申请")
        self.assertEqual(row.get("status"), "pending", "待批申请不得因 harness 不同自动作废")
        out = self.owner(f"/approve {aid}")
        self.assertIn("批", out)
        self.assertIn(os.path.realpath(shared), self.effective(name)["read"], "批准写入的是成员权限，不按 harness 条件失效")
        n0 = len(self.t.members.load(self.t._me())["approvals"])
        self.set_member(name, "--agent", "devin")
        self.assertIn(os.path.realpath(shared), self.effective(name)["read"])
        self.assertEqual(len(self.t.members.load(self.t._me())["approvals"]), n0, "同一份批准换 harness 不得重新审批")


class LiveAndFixed(MR5):
    """MR5 句 8：live 立即收紧；fixed 下一个任务生效。"""

    def setUp(self):
        super().setUp()
        d = self.e.inst / "actions"
        d.mkdir(exist_ok=True)
        for action in ("note", "post"):
            (d / f"{action}.json").write_text(json.dumps({"script": f"echo \"{action.upper()} $ACT_TEXT\" >> posted.txt", "params": {"text": r"[\s\S]{1,50}"}, "danger": "", "why": "验收用"}, ensure_ascii=False), encoding="utf-8")

    def act(self, task, action, text):
        self.b.grant(os.getpid(), {"task": task["id"]})
        try:
            r = subprocess.run([sys.executable, str(self.e.inst / "tasks.py"), "act", action, "--text", text],
                               capture_output=True, text=True, env=self.e.clean_env(), timeout=60)
        finally:
            self.b.ungrant(os.getpid())
        return r.returncode, r.stdout + r.stderr

    def posted(self):
        p = self.e.inst / "posted.txt"
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    def test_revoke_tightens_live_immediately_but_fixed_only_in_next_task(self):
        """句 8：收回后同一个在跑任务下一次调 live 动作立即被拒；旧任务冻结的读/MCP/工具原样，新任务才用收紧后的 fixed。"""
        r1, r2 = self.e.work / "fixed-a", self.e.work / "fixed-b"
        r1.mkdir(exist_ok=True); r2.mkdir(exist_ok=True)
        name, _ids = self.member_cli(read=[r1, r2], mcp=["acc-mcp-a", "acc-mcp-b"], actions=["note", "post"], devices=["testbox"])
        running = self.make_task(name, status="running")
        old_path = self.t.load(running["id"]).get("scope") or ""
        old_bytes = Path(old_path).read_bytes()
        rc, out = self.act(running, "post", "before")
        self.assertEqual(rc, 0, out)
        self.assertIn("POST before", self.posted())
        self.set_member(name, "--actions", "note", "--devices", "testbox", "--read", str(r1), "--mcp", "acc-mcp-a", "--tools", "Read", "--why", "收回多余权限")
        rc, out = self.act(running, "post", "after")
        self.assertNotEqual(rc, 0, "live 动作收回后，同一个在跑任务下一次调用必须立即被拒：" + out)
        self.assertNotIn("POST after", self.posted())
        rc, out = self.act(running, "note", "still")
        self.assertEqual(rc, 0, out)
        self.assertIn("NOTE still", self.posted())
        self.assertEqual(Path(old_path).read_bytes(), old_bytes, "fixed 读/MCP/工具是在任务启动时冻结的：在跑任务的范围文件不能当场改写")
        new_task = self.make_task(name, status="running", thing="MR5-next")
        new_scope = self.scope_obj(new_task)
        self.assertEqual(new_scope.get("read"), [os.path.realpath(r1)], "下一个任务才用收回后的 fixed 读")
        self.assertEqual(new_scope.get("mcp"), ["acc-mcp-a"], "下一个任务才用收回后的 fixed MCP")
        caps = set(new_scope.get("caps") or [])
        self.assertIn("fs.read.file", caps)
        self.assertNotIn("shell.exec", caps, "下一个任务才用收回后的 fixed 工具")


class LockedSearch(MR5):
    """“MR5 开工前”裁定 1：锁定目录不能经上级搜索/列目录泄露；五家 harness 表驱动。"""

    def scope_for(self, harness):
        """这家 harness 的自定义只读范围冻结文件。Pi 没有结构化搜索工具，这一行只用来证明它是能力缺口。"""
        if not hasattr(self, "_scopes"): self._scopes = {}
        if harness in self._scopes: return self._scopes[harness]
        ctx = {"by": "MR5验收", "project": "", "write": True, "notify": lambda s: None, "creator": {"owner": True}}
        name = "搜" + harness
        ok, msg = self.t.members.command(self.t._me(), "member", {
            "do": "add", "name": name, "repo": str(self.e.repo), "intro": "搜索验收", "objective": "核对锁定目录不泄露",
            "tools": "Read Grep Glob LS"}, ctx)
        self.assertTrue(ok, msg)
        t = self.e.task(member=name, agent=harness if harness != "claude" else "", status="running", thing="搜索-" + harness)
        sc = self.t.load(t["id"]).get("scope") or ""
        self.assertTrue(sc and os.path.isfile(sc), sc)
        self._scopes[harness] = sc
        return sc

    def hook_env(self, scope):
        self.e.fake_state.mkdir(exist_ok=True)
        log = self.e.fake_state / ("hook-" + uuid_hex() + ".log")
        log.touch()
        env = {"FCB_SCOPE": scope, "YB_HOOK_LOG": str(log), "YB_HOOK_LIMIT": "40",
               "YB_AGY_WORKSPACE": str(self.e.repo), "DEVIN_PROJECT_DIR": str(self.e.repo),
               "YB_PI_PROTECT": str(self.e.base / "pi-agent-config")}
        return env

    def call(self, harness, native, ti):
        scope = self.scope_for(harness)
        env = self.hook_env(scope)
        if harness == "claude":
            r = self.e.hook("scope_guard.py", native, ti, **env)
            return r.returncode, r.stdout + r.stderr, {}
        agents_py = self.e.inst / "agents.py"
        if harness == "agy":
            data = {"hookEventName": "PreToolUse", "cwd": str(self.e.repo), "toolCall": {"name": native, "args": ti, "id": "s1"}}
            cmd = [sys.executable, str(agents_py), "agy-hook"]
        elif harness == "devin":
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": ti, "tool_use_id": "d1", "session_id": "sess"}
            cmd = [sys.executable, str(agents_py), "devin-hook"]
        elif harness == "zcode":
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": ti, "cwd": str(self.e.repo), "session_id": "sess"}
            cmd = [sys.executable, str(self.e.inst / "hooks" / "agent_hook.py")]
        else:
            self.fail(f"夹具还不认识 {harness}")
        r = subprocess.run(cmd, input=json.dumps(data, ensure_ascii=False), capture_output=True, text=True,
                           env=self.e.clean_env(**env), cwd=str(self.e.repo), timeout=60)
        payload = {}
        for line in r.stdout.splitlines():
            if line.startswith("YB-HOOK-RESULT-V1 "):
                try: payload = json.loads(line.split(" ", 1)[1])
                except ValueError: payload = {}
        if harness in ("agy", "devin") and payload:
            return (2 if payload.get("decision") != "allow" else 0), r.stdout + r.stderr, payload
        if harness == "zcode":
            try:
                out = json.loads(r.stdout).get("hookSpecificOutput") or {}
            except ValueError:
                out = {}
            return r.returncode, r.stdout + r.stderr, {"updatedInput": out.get("updatedInput")} if out.get("updatedInput") else {}
        return r.returncode, r.stdout + r.stderr, payload

    def test_locked_directory_is_not_exposed_when_searching_or_listing_its_parent(self):
        """裁定 1：锁定目录的上级也不能露出文件名和内容；能带排除的 Devin grep 必须改写带排除，带不了的非 Claude 工具拒绝。"""
        locked = self.e.repo / "locked-dir"
        locked.mkdir()
        canary = "acc-mr5-canary.txt"
        (locked / canary).write_text("locked-secret-token\n", encoding="utf-8")
        (self.e.repo / "open.txt").write_text("open text\n", encoding="utf-8")
        public = self.e.repo / "open-dir"
        public.mkdir()
        (public / canary).write_text("locked-secret-token\n", encoding="utf-8")
        cfgp = self.e.inst / "config.json"
        cfg = json.loads(cfgp.read_text(encoding="utf-8"))
        cfg["deny_extra"] = ["Read(" + str(locked) + "/**)"]
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(A.ROOT / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"],
                           capture_output=True, text=True, env=self.e.env, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

        parent = str(self.e.repo)
        rows = [
            # harness, 工具, 直接搜锁定目录的输入, 搜上级目录的输入, 上级目录预期；Pi 一行显式是能力缺口。
            ("claude", [("Grep", {"pattern": "locked-secret-token", "path": str(locked)}, {"pattern": "locked-secret-token", "path": parent}, "baseline"),
                        ("Glob", {"pattern": "**/" + canary, "path": str(locked)}, {"pattern": "**/" + canary, "path": parent}, "baseline"),
                        ("LS", {"path": str(locked)}, {"path": parent}, "baseline")]),
            ("agy", [("grep_search", {"query": "locked-secret-token", "Path": str(locked)}, {"query": "locked-secret-token", "Path": parent}, "deny"),
                     ("find_by_name", {"query": canary, "Path": str(locked)}, {"query": canary, "Path": parent}, "deny"),
                     ("list_dir", {"Path": str(locked)}, {"Path": parent}, "deny")]),
            ("devin", [("grep", {"pattern": "locked-secret-token", "path": str(locked)}, {"pattern": "locked-secret-token", "path": parent}, "rewrite"),
                       ("find_file_by_name", {"pattern": canary, "path": str(locked)}, {"pattern": canary, "path": parent}, "deny")]),
            ("pi", []),
            ("zcode", [("Grep", {"pattern": "locked-secret-token", "path": str(locked)}, {"pattern": "locked-secret-token", "path": parent}, "deny"),
                       ("Glob", {"pattern": "**/" + canary, "path": str(locked)}, {"pattern": "**/" + canary, "path": parent}, "deny")]),
        ]
        self.assertEqual([r[0] for r in rows], ["claude", "agy", "devin", "pi", "zcode"], "五家 harness 都必须在表里")
        for harness, cases in rows:
            with self.subTest(harness=harness):
                if not cases:
                    # Pi 没有已核实的结构化搜索/列目录工具；表里这一行显式留空，表示 no-native，不拿 shell 凑数。
                    continue
                for native, direct_ti, parent_ti, parent_expect in cases:
                    with self.subTest(native=native):
                        control_ti = dict(parent_ti)
                        for key in ("path", "Path"):
                            if key in control_ti: control_ti[key] = str(public)
                        rc, out, payload = self.call(harness, native, control_ti)
                        self.assertEqual(rc, 0, f"夹具对照：{harness}/{native} 搜未锁目录必须放行，证明输入形状和范围本身可用：{out}")
                        rc, out, payload = self.call(harness, native, direct_ti)
                        self.assertEqual(rc, 2, f"{harness}/{native} 直接搜锁定目录必须拒：{out}")
                        rc, out, payload = self.call(harness, native, parent_ti)
                        if parent_expect == "baseline":
                            self.assertEqual(rc, 0, f"Claude 钩子层保持主干行为；基线是交由原生规则判，不在钩子里新拦：{out}")
                        elif parent_expect == "deny":
                            self.assertEqual(rc, 2, f"{harness}/{native} 带不了排除时搜上级必须拒：{out}")
                            self.assertTrue("排" in out or "锁定" in out or "deny_extra" in out or "exclude" in out.lower(), out)
                        else:
                            self.assertEqual(rc, 0, f"Devin grep 的 glob_pattern 能携带排除，不应整拒：{out}")
                            upd = payload.get("updatedInput") or payload.get("overwrite") or {}
                            text = json.dumps(upd, ensure_ascii=False)
                            self.assertIn("locked-dir", text, "放行上级搜索时必须把锁定目录写进排除参数：" + text)
                            self.assertTrue("!" in text or "exclude" in text.lower() or "deny" in text.lower(), text)


def uuid_hex():
    import uuid
    return uuid.uuid4().hex[:10]


if __name__ == "__main__":
    unittest.main()
