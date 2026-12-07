"""模式包 yonty.pack/v1：读包安全、24 个错误码、答案、条件裁剪、启用计划确定性和只读权限。

Input:  ChoiceBase 的临时实例、假 agy/devin 和临时拼出来的模式包
Output: unittest 结果
Pos:    app/pack.py、ops/tasks/bridge 的 pack 命令行为测试；不联网，不跑真的智能体
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_agent_choice import ChoiceBase  # noqa: E402


def lt(zh, en=None):
    return {"zh-CN": zh, "en-US": en or zh}


def base_manifest():
    return {
        "schema": "yonty.pack/v1", "id": "p", "version": "0.1.0",
        "source": {"type": "local", "publisher": "tests"},
        "i18n": {"zh-CN": {"name": "P", "summary": "S", "audience": "A"}},
        "setup_questions": [
            {"key": "repo", "type": "path", "question": lt("仓库"), "target": "project.repo"},
            {"key": "mode", "type": "choice", "question": lt("模式"), "default": "a",
             "options": [{"value": "a", "label": lt("A")}, {"value": "b", "label": lt("B")}]},
            {"key": "flag", "type": "boolean", "question": lt("开关"), "default": True, "required": False},
            {"key": "secret", "type": "secret_file", "question": lt("密钥"), "target": "secret_file.hk", "required": False},
        ],
        "vars": {"suffix": "x"},
        "agent_policy": {"main": {"prefer": "claude", "fallback": ["agy"], "model": {"claude": "sonnet"}, "effort": "low"}},
        "members": [{"key": "bot", "name": "Bot{{suffix}}", "repo": "{{repo}}", "intro": lt("介绍"), "objective": lt("目标"),
                     "persona_file": "persona.md", "permissions": {"mcp": ["m"], "why": lt("要用")}, "never": ["不发送"], "agent": {"prefer": "claude"}}],
        "triggers": [{"key": "tick", "member": "bot", "type": "schedule", "when": "每 1 小时", "name": "tick", "brief_file": "brief.md"}],
        "webhook_sources": [{"key": "hk", "why": lt("收事件")}],
        "skills": [{"name": "sk", "source": "skills/sk", "mount": True}],
        "project": {"repo": "{{repo}}", "lead": "bot"},
        "prompts": [{"key": "pr", "target": {"kind": "project", "project": "{{project}}"}, "file": "prompt.md"}],
        "actions": [{"key": "act", "name": "act", "file": "action.json"}],
        "files": [{"key": "seed", "path": "RULES.md", "content_file": "seed.md"}],
        "healthcheck": [
            {"type": "member", "key": "bot", "expect": {"status": "active"}},
            {"type": "trigger", "key": "tick", "expect": {"status": "active"}},
            {"type": "skill", "name": "sk", "expect": {"mounted": True}},
            {"type": "mcp", "name": "m", "expect": {"allowed_to_member": "bot"}},
            {"type": "command", "run": "printf ok", "expect": {"exit": 0}},
        ],
        "uninstall": {"mode": "disable"},
    }


class PackBase(ChoiceBase):
    def setUp(self):
        super().setUp()
        self.pack = self.t._mod("pack")
        self.tr = lambda key, **kw: self.t.i18n.tr(self.t.LANG, key, **kw)
        self.set_agents({
            "agy": {"bin": str(self.dir / "agy"), "model": "gemini-4-neon-high", "repos": ["*"]},
            "devin": {"bin": str(self.dir / "devin"), "model": "swe-2-1-max", "repos": ["*"]},
        })

    def make_pack(self, edit=None, raw=None):
        td = tempfile.TemporaryDirectory(prefix="yb-pack-test-")
        self.addCleanup(td.cleanup)
        p = Path(td.name)
        (p / "skills" / "sk").mkdir(parents=True)
        (p / "skills" / "sk" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
        for name in ("persona.md", "brief.md", "prompt.md", "seed.md"):
            (p / name).write_text("正文 {{suffix}} {{project}}\n", encoding="utf-8")
        (p / "action.json").write_text(json.dumps({"script": "echo ok"}), encoding="utf-8")
        m = base_manifest()
        if edit: edit(m, p)
        if raw is not None: (p / "pack.json").write_text(raw, encoding="utf-8")
        else: (p / "pack.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        return p

    def validate(self, path):
        return self.pack.validate_pack(self.t, str(path), self.tr)[0]

    def answers_file(self, answers):
        f = tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8")
        json.dump(answers, f, ensure_ascii=False); f.close()
        self.addCleanup(lambda: os.path.exists(f.name) and os.unlink(f.name))
        return f.name

    def plan(self, path, answers=None):
        req = {"text": ""}
        if answers is not None: req["answers-file"] = self.answers_file(answers)
        return self.pack.plan_pack(self.t, str(path), req, self.tr)

    def state_bytes(self):
        root = Path(self.e.inst) / "state"
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()} if root.exists() else {}

    def codes(self, out):
        return [x["code"] for x in out.get("errors", [])]


class ValidationTest(PackBase):
    def test_every_error_code_has_a_negative_case(self):
        cases = []
        cases.append(("E_PACK_DIR", None))
        cases.append(("E_PACK_JSON", lambda m, p: None))
        cases.append(("E_PACK_LAYOUT", lambda m, p: os.symlink("persona.md", p / "link.md")))
        cases.append(("E_SCHEMA", lambda m, p: m.__setitem__("schema", "yonty.pack/v2")))
        cases.append(("E_UNKNOWN_FIELD", lambda m, p: m.__setitem__("memebers", [])))
        cases.append(("E_MISSING_FIELD", lambda m, p: m["members"][0].pop("objective")))
        cases.append(("E_TYPE", lambda m, p: m["agent_policy"]["main"].__setitem__("fallback", "agy")))
        cases.append(("E_VALUE", lambda m, p: m["webhook_sources"][0].__setitem__("rate", 0)))
        cases.append(("E_LOCALE", lambda m, p: m.__setitem__("i18n", {"en-US": {"name": "P", "summary": "S", "audience": "A"}})))
        cases.append(("E_UNSUPPORTED", lambda m, p: m["triggers"][0].__setitem__("type", "event")))
        cases.append(("E_VAR_UNKNOWN", lambda m, p: m["members"][0].__setitem__("name", "{{nope}}")))
        cases.append(("E_VAR_SECRET", lambda m, p: (p / "brief.md").write_text("{{secret}}", encoding="utf-8")))
        cases.append(("E_COND", lambda m, p: m["members"][0].__setitem__("enabled_when", "mode and flag")))
        cases.append(("E_REF", lambda m, p: m["triggers"][0].__setitem__("member", "missing")))
        cases.append(("E_DUP", lambda m, p: m["members"].append(copy.deepcopy(m["members"][0]))))
        cases.append(("E_AGENT", lambda m, p: m["agent_policy"]["main"].__setitem__("prefer", "gpt")))
        cases.append(("E_FILE", lambda m, p: m["members"][0].__setitem__("persona_file", "../outside.md")))
        cases.append(("E_KEY_LEN", lambda m, p: (m.__setitem__("id", "a" * 30), m["triggers"][0].__setitem__("key", "k" * 30))))
        cases.append(("E_FEATURE", lambda m, p: m.__setitem__("requires", {"features": ["time-travel"]})))
        seen = set()
        for code, edit in cases[2:]:
            with self.subTest(code=code):
                out = self.validate(self.make_pack(edit))
                self.assertIn(code, self.codes(out), out)
                seen.add(code)
        out = self.pack.validate_pack(self.t, str(self.e.inst / "state"), self.tr)[0]
        self.assertIn("E_PACK_DIR", self.codes(out), out); seen.add("E_PACK_DIR")
        out = self.validate(self.make_pack(raw='{"schema":"yonty.pack/v1","schema":"x"}'))
        self.assertIn("E_PACK_JSON", self.codes(out), out); seen.add("E_PACK_JSON")
        self.assertEqual(len(seen), 19)

    def test_answer_error_codes(self):
        p = self.make_pack()
        f = tempfile.NamedTemporaryFile("w", delete=False); f.write("[]"); f.close()
        self.addCleanup(lambda: os.path.exists(f.name) and os.unlink(f.name))
        out = self.pack.plan_pack(self.t, str(p), {"answers-file": f.name}, self.tr)
        self.assertIn("E_ANSWERS", self.codes(out), out)
        out = self.plan(p, {"repo": str(self.e.repo), "proxy": "x"})
        self.assertIn("E_ANSWER_UNKNOWN", self.codes(out), out)
        out = self.plan(p, {})
        self.assertIn("E_ANSWER_MISSING", self.codes(out), out)
        out = self.plan(p, {"repo": str(self.e.repo), "mode": 3})
        self.assertIn("E_ANSWER_TYPE", self.codes(out), out)

    def test_all_errors_are_reported_and_sorted(self):
        def edit(m, p):
            m["schema"] = "bad"; m["memebers"] = []; m["members"][0].pop("objective"); m["triggers"][0]["member"] = "none"
        out = self.validate(self.make_pack(edit))
        errs = out["errors"]
        self.assertGreaterEqual(len(errs), 4, out)
        self.assertEqual(errs, sorted(errs, key=lambda x: (x["path"], x["code"])))
        for x in errs: self.assertEqual(set(x), {"path", "code", "msg"})

    def test_layout_limits_symlink_large_file_and_file_count(self):
        def edit(m, p):
            os.symlink("persona.md", p / "link.md")
            (p / "big.txt").write_bytes(b"x" * (256 * 1024 + 1))
            for i in range(201): (p / f"f{i}.txt").write_text("x", encoding="utf-8")
        out = self.validate(self.make_pack(edit))
        self.assertIn("E_PACK_LAYOUT", self.codes(out), out)
        self.assertGreaterEqual(self.codes(out).count("E_PACK_LAYOUT"), 3, out)

    def test_controlled_file_swap_after_open_cannot_redirect_the_read(self):
        """受控交错：句柄打开后、读取前把路径换成指向包外秘密的软链接。安全实现仍读原句柄，计划里不能出现秘密。"""
        p = self.make_pack()
        outside = p.parent / (p.name + "-outside-secret")
        outside.write_text("OUTSIDE-SECRET", encoding="utf-8")
        def hook(phase, rel):
            if phase == "before_read" and rel == "persona.md":
                link = p / "persona.new"
                try: link.symlink_to(outside)
                except FileExistsError: pass
                os.replace(link, p / "persona.md")
        self.pack.READ_HOOK = hook
        try: out, pack, _m = self.pack.validate_pack(self.t, str(p), self.tr)
        finally: self.pack.READ_HOOK = None
        self.assertTrue(out["ok"], out)
        data = pack.files["persona.md"]["data"].decode("utf-8")
        self.assertIn("正文", data)
        self.assertNotIn("OUTSIDE-SECRET", data)


class PlanTest(PackBase):
    def good_plan(self, answers=None):
        p = self.make_pack()
        a = {"repo": "/repo/alpha"}
        if answers: a.update(answers)
        return p, self.plan(p, a)

    def test_step_order_self_contained_secret_masking_and_approval(self):
        secret = str(Path(self.e.inst) / "secret.txt")
        Path(secret).write_text("sekrit", encoding="utf-8")
        p, out = self.good_plan({"secret": secret})
        self.assertTrue(out["ok"], out)
        plan = out["plan"]
        self.assertEqual([x["op"] for x in plan["steps"]], ["skill_register", "skill_mount", "file_seed", "prompt_write", "action_register", "member_upsert", "project_set", "hook_add", "trigger_upsert", "healthcheck_run"])
        self.assertEqual(plan["answers"]["secret"], "已提供")
        blob = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn(secret, blob); self.assertNotIn("sekrit", blob)
        hook = next(x for x in plan["steps"] if x["op"] == "hook_add")
        self.assertEqual(hook["args"]["secret_question"], "secret")
        member = next(x for x in plan["steps"] if x["op"] == "member_upsert")
        self.assertIn("## 不做", member["args"]["persona"])
        self.assertIn("正文 x alpha", member["args"]["persona"])
        self.assertEqual(member["args"]["agent"], plan["agents"]["member:bot"]["agent"])
        kinds = [x["kind"] for x in plan["needs_approval"]]
        self.assertEqual(kinds, ["action_register", "member_permission", "webhook_source", "healthcheck_command"])

    def test_conditions_three_forms_and_enabled_pruning(self):
        def edit(m, p):
            m["members"][0]["enabled_when"] = "flag"
            m["skills"][0]["enabled_when"] = "mode == b"
            m["files"][0]["enabled_when"] = "mode != b"
            m["triggers"][0]["enabled_when"] = "mode == \"a\""
            m["setup_questions"].append({"key": "extra", "type": "string", "question": lt("额外"), "required": False, "when": "flag"})
        p = self.make_pack(edit)
        out = self.plan(p, {"repo": "/repo/alpha", "flag": True, "mode": "a", "extra": "yes"})
        self.assertTrue(out["ok"], out)
        ops = [x["op"] for x in out["plan"]["steps"]]
        self.assertIn("member_upsert", ops); self.assertIn("file_seed", ops); self.assertIn("trigger_upsert", ops)
        self.assertNotIn("skill_register", ops)
        self.assertEqual(out["plan"]["answers"]["extra"], "yes")
        out = self.plan(p, {"repo": "/repo/alpha", "flag": False, "mode": "b", "extra": "hidden"})
        self.assertTrue(out["ok"], out)
        ops = [x["op"] for x in out["plan"]["steps"]]
        self.assertNotIn("member_upsert", ops); self.assertNotIn("trigger_upsert", ops); self.assertNotIn("file_seed", ops)
        self.assertIn("skill_register", ops)
        self.assertNotIn("extra", out["plan"]["answers"])

    def test_variable_references_and_protocol_enums_are_checked_after_substitution(self):
        def edit(m, _p):
            m["vars"].update({"worker_key": "bot", "worker_tpl": "执行", "session_kind": "接着"})
            m["members"][0]["template"] = "{{worker_tpl}}"
            m["members"][0]["session"] = "{{session_kind}}"
            m["triggers"][0]["member"] = "{{worker_key}}"
            m["project"]["lead"] = "{{worker_key}}"
            m["healthcheck"][0]["key"] = "{{worker_key}}"
        p = self.make_pack(edit)
        out = self.validate(p)
        self.assertTrue(out["ok"], out)
        plan = self.plan(p, {"repo": "/repo/alpha"})
        self.assertTrue(plan["ok"], plan)
        def bad_edit(m, _p):
            edit(m, _p); m["vars"]["worker_tpl"] = "不存在"
        badp = self.make_pack(bad_edit)
        out = self.plan(badp, {"repo": "/repo/alpha"})
        self.assertFalse(out["ok"], out)
        self.assertIn("E_VALUE", self.codes(out), out)

    def test_determinism_and_answer_key_order(self):
        p, one = self.good_plan()
        two = self.plan(p, {"repo": "/repo/alpha"})
        self.assertTrue(one["ok"] and two["ok"], (one, two))
        self.assertEqual(self.pack.canonical(one), self.pack.canonical(two))
        self.assertEqual(one["plan"]["digest"], two["plan"]["digest"])
        three = self.plan(p, {"mode": "a", "repo": "/repo/alpha", "flag": True})
        self.assertTrue(three["ok"], three)
        self.assertEqual(one["plan"], three["plan"])

    def test_no_candidate_agent_is_available(self):
        self.set_agents({"claude": False, "agy": False, "zcode": False, "pi": False, "devin": False})
        def edit(m, _p):
            m["agent_policy"]["main"]["prefer"] = "agy"; m["members"][0]["agent"]["prefer"] = "agy"
        p = self.make_pack(edit)
        out = self.plan(p, {"repo": "/repo/alpha"})
        self.assertFalse(out["ok"], out)
        self.assertIn("E_AGENT_UNAVAILABLE", self.codes(out), out)
        self.assertTrue(any(x["path"].startswith("agents.") for x in out["errors"]), out)

    def test_plan_is_read_only_and_never_executes_agent_programs(self):
        before = self.state_bytes()
        p, out = self.good_plan({"secret": "/tmp/secret-never-in-plan"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.state_bytes(), before)
        self.assertFalse((self.dir / "calls.jsonl").exists(), "plan 不能执行假 CLI")
        self.assertNotIn("/tmp/secret-never-in-plan", json.dumps(out, ensure_ascii=False))

    def test_permission_owner_private_chain_only(self):
        p = self.make_pack()
        req = {"do": "validate", "dir": str(p)}
        self.assertIn("pack", self.t.ops.OPS)
        self.assertNotIn("task", self.t.ops.OPS["pack"]["who"])
        r = self.e.b.box_now(0, "pack", req)
        self.assertIn("err", r)
        for svc, want in ((False, False), (True, True)):
            tok = self.e.b.box_open("k" + str(svc), "pack-test-" + str(svc), svc=svc, aud=(self.e.b.OWNER_NAME + "私聊") if svc else "群聊")
            self.e.b.grant(os.getpid(), {"box": tok})
            try:
                self.e.b.box_expect(tok, {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "python3 tasks.py pack --do validate"}}]}})
                r = self.e.b.box_now(os.getpid(), "pack", dict(req))
            finally:
                self.e.b.ungrant(os.getpid())
            if want:
                self.assertIn("wire", r, r)
                self.assertTrue(json.loads(r["wire"])["ok"], r)
            else: self.assertIn("err", r, r)

    def test_tasks_cli_returns_the_plan_wire_through_identity_socket(self):
        import subprocess
        p = self.make_pack()
        srv = self.e.b.ident_start(); self.addCleanup(srv.close)
        tok = self.e.b.box_open("kwire", "pack-wire", svc=True, aud=self.e.b.OWNER_NAME + "私聊")
        self.e.b.grant(os.getpid(), {"box": tok})
        self.addCleanup(lambda: self.e.b.ungrant(os.getpid()))
        self.e.b.box_expect(tok, {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "python3 tasks.py pack --do plan --dir x"}}]}})
        answers = json.dumps({"repo": "/repo/alpha"}, ensure_ascii=False)
        r = subprocess.run([sys.executable, str(self.e.inst / "tasks.py"), "pack", "--do", "plan", "--dir", str(p)],
                           input=answers, capture_output=True, text=True, env=self.e.clean_env(), timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(out["ok"], out)
        self.assertIn("plan", out)
        self.assertNotIn("op", out, "纯数据回执不能再包一层操作表 msg/op")


class SamplePackTest(PackBase):
    def test_four_samples_validate_and_plan_match_golden_digests(self):
        golden = {
            "default-division": "sha256:c598f2adc1eed28cb4d1921fba39654b11ceb3c55dd7fe4f42c981c1da87b184",
            "gmail-summary": "sha256:71b62b09841f5dae41ae2aad0be34f0ec48fd6f21e503fd407ff76692ffc3c60",
            "pr-morning-summary": "sha256:d6164acf3a7064ea7539774e6d1f37859e0b75092d5ac9f36607bf2907b6a3e7",
            "software-factory": "sha256:b0a49e63afb9a1f3a9d477e463e007d75043a5af9e2c592a69bbf5c201baaae0",
        }
        root = Path(__file__).resolve().parents[1] / "app" / "packs"
        for name in sorted(golden):
            with self.subTest(name=name):
                p = root / name
                out = self.validate(p)
                self.assertTrue(out["ok"], out)
                answers = {"repo": "/repo/alpha"}
                if name == "software-factory": answers.update(factory_goal="把重复劳动工厂化", acceptance="测试通过")
                plan = self.plan(p, answers)
                self.assertTrue(plan["ok"], plan)
                self.assertRegex(plan["plan"]["digest"], r"^sha256:[0-9a-f]{64}$")
                self.assertEqual(plan["plan"]["digest"], golden[name])


if __name__ == "__main__":
    unittest.main()
