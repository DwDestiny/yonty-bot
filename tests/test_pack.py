"""模式包 yonty.pack/v1 的校验、答案、条件和只读启用计划：读包安全、24 个错误码、条件裁剪、启用计划确定性和只读权限。

Input:  ChoiceBase 的临时实例、假 agy/devin 和临时拼出来的模式包
Output: unittest 结果
Pos:    app/pack.py、ops/tasks/bridge 的 pack 命令行为测试；不联网，不跑真的智能体
"""
import copy
import json
import os
import re
import random
import shutil
import time
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
            os.symlink("persona.md", p / "0link.md")
            (p / "0big.txt").write_bytes(b"x" * (256 * 1024 + 1))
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


class UpstreamTest(PackBase):
    """自动更新批 B 第 4 条：pack.json 的 upstream 记下改写自哪个上游、依据的版本和依据的文件（带哈希）。"""

    GOOD = {"name": "pstack", "repo": "https://github.com/cursor/plugins", "dir": "pstack", "version": "0.15.51",
            "version_url": "https://example.invalid/pstack/package.json", "raw_url": "https://example.invalid/pstack/",
            "files": {"workflow/plan.md": "sha256:" + "a" * 64, "kit/context.md": ""}}

    def with_upstream(self, **edit):
        up = dict(self.GOOD, **edit)
        return self.make_pack(lambda m, p: m.__setitem__("upstream", up))

    def test_valid_upstream_passes_and_the_sample_records_pstack(self):
        out = self.validate(self.with_upstream()); self.assertTrue(out["ok"], out)
        up = json.loads((Path(__file__).resolve().parents[1] / "app" / "packs" / "software-factory" / "pack.json").read_text(encoding="utf-8"))["upstream"]
        self.assertEqual((up["name"], up["repo"], up["dir"], up["version"]), ("pstack", "https://github.com/cursor/plugins", "pstack", "0.15.51"))
        for key in ("version_url", "raw_url", "files"): self.assertIn(key, up)

    def test_bad_upstream_is_reported_by_path_and_code(self):
        def bad(**edit):
            out = self.validate(self.with_upstream(**edit))
            return {(x["path"], x["code"]) for x in out["errors"]}
        self.assertIn(("upstream.repo", "E_MISSING_FIELD"), bad(repo=None))
        self.assertIn(("upstream.version", "E_VALUE"), bad(version="0.15"))
        self.assertIn(("upstream.repo", "E_VALUE"), bad(repo="cursor/plugins"))
        self.assertIn(("upstream.dir", "E_FILE"), bad(dir="../pstack"))
        self.assertIn(("upstream.raw_url", "E_VALUE"), bad(raw_url="file:///etc/passwd"))
        self.assertIn(("upstream.files", "E_VALUE"), bad(files={"a.md": "md5:abc"}))
        self.assertIn(("upstream.files", "E_FILE"), bad(files={"/abs/a.md": ""}))
        self.assertIn(("upstream.files", "E_TYPE"), bad(files=["a.md"]))
        self.assertIn(("upstream.extra", "E_UNKNOWN_FIELD"), bad(extra=1))
        out = self.validate(self.make_pack(lambda m, p: m.__setitem__("upstream", [])))
        self.assertEqual([(x["path"], x["code"]) for x in out["errors"]], [("upstream", "E_TYPE")])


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
        kinds = {x["kind"] for x in plan["needs_approval"]}
        self.assertTrue({"action_register", "member_permission", "webhook_source", "healthcheck_command"} <= kinds, kinds)
        self.assertIn("skill_content", kinds); self.assertIn("persona_content", kinds); self.assertIn("trigger_brief", kinds)

    def test_conditions_three_forms_and_enabled_pruning(self):
        def edit(m, p):
            m["members"][0]["enabled_when"] = "flag"
            m["project"].pop("lead", None)
            m["skills"][0]["enabled_when"] = "mode == b"
            m["files"][0]["enabled_when"] = "mode != b"
            m["triggers"][0]["enabled_when"] = "mode == \"a\""
            m["setup_questions"].append({"key": "extra", "type": "string", "question": lt("额外"), "required": False, "when": "flag"})
            m["healthcheck"] = []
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
        tok = self.e.b.box_open("p2p:mate-not-owner", "pack-test-unproven", svc=False, aud="")
        self.e.b.grant(os.getpid(), {"box": tok})
        try:
            self.e.b.box_expect(tok, {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "python3 tasks.py pack --do validate"}}]}})
            self.assertIn("err", self.e.b.box_now(os.getpid(), "pack", dict(req)))
        finally:
            self.e.b.ungrant(os.getpid())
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


class HardeningTest(PackBase):
    def test_entry_uses_the_same_forbidden_zone_judgement(self):
        p = self.make_pack()
        self.assertTrue(self.validate(p)["ok"])
        for path in ("/", os.path.expanduser("~"), str(self.e.inst), str(self.e.inst / "state")):
            out = self.pack.validate_pack(self.t, path, self.tr)[0]
            self.assertIn("E_PACK_DIR", self.codes(out), (path, out))
        cred = f"ybcrel-{time.time_ns()}"
        cfg = dict(self.t.CFG); cfg["credential_paths"] = [cred]
        old = self.t.CFG; self.t.CFG = cfg
        relroot = p.parent / cred
        try:
            rel = relroot / "pack"; rel.mkdir(parents=True); shutil.copytree(p, rel, dirs_exist_ok=True)
            out = self.pack.validate_pack(self.t, str(rel), self.tr)[0]
            self.assertIn("E_PACK_DIR", self.codes(out), out)
        finally:
            self.t.CFG = old; shutil.rmtree(relroot, ignore_errors=True)

    def test_forbidden_entry_spellings_are_judged_by_opened_identity(self):
        state = str(self.e.inst / "state")
        home = os.path.realpath(os.path.expanduser("~"))
        hparent = os.path.dirname(home)
        cases = [
            "/" + state,
            "//" + state,
            state.replace("/state", "/./state", 1),
            state + "/",
            hparent + "/.." + home,
        ]
        link = Path(self.dir) / "pack-forbidden-link"
        os.symlink(state, link, target_is_directory=True)
        cases.append(str(link))
        for path in cases:
            with self.subTest(path=path):
                out = self.validate(path)
                self.assertIn("E_PACK_DIR", self.codes(out), (path, out))

    def test_missing_dir_inside_a_forbidden_zone_reports_the_zone(self):
        """禁区里不存在的目录：先报禁区原因，不报不存在；禁区外不存在才报不存在。回执只有 E_PACK_DIR，原因从入口抛出的错误里看。"""
        wfpath = self.pack.sibling("wfpath")
        real, raised = wfpath.open_secure_dir, []
        def spy(raw, *a, **k):
            try: return real(raw, *a, **k)
            except wfpath.WorkflowError as e: raised.append(str(e)); raise
        state = str(self.e.inst / "state")
        cred = f"ybcrel-{time.time_ns()}"   # 相对写法的凭据路径，目录本身不存在
        old = self.t.CFG; self.t.CFG = dict(self.t.CFG, credential_paths=[cred])
        try:
            zones = [state + "/nowhere", "/" + state + "/nowhere", str(self.e.inst / "nowhere"), "/etc/yb-nowhere-%d-%x" % (os.getpid(), id(self)),
                     str(self.dir / cred / "nowhere")]
            with mock.patch.object(wfpath, "open_secure_dir", spy):
                for path in zones + [str(self.dir / "nowhere-elsewhere")]:
                    with self.subTest(path=path):
                        self.assertIn("E_PACK_DIR", self.codes(self.validate(path)))
            self.assertEqual(len(raised), len(zones) + 1, raised)
            for text in raised[:-1]:
                self.assertIn("forbidden", text); self.assertNotIn("missing", text)
            self.assertIn("missing", raised[-1]); self.assertNotIn("forbidden", raised[-1])
        finally:
            self.t.CFG = old

    def test_entry_fails_closed_when_the_real_path_cannot_be_confirmed(self):
        """拿不到打开后句柄的真实路径（/proc 被盖掉，或 /proc/self/fd 被换成指向无害目录的假链接）：一律拒绝，合规的包也拒；
        身份表里没有、只靠路径规则才认得出的目录更拒。变异：fd_path 恒返回空串时，这一条会红。"""
        real = os.readlink
        def masked(p, *a, **k):
            if str(p).startswith("/proc/self/fd/"): raise FileNotFoundError("/proc 被盖掉了")
            return real(p, *a, **k)
        def spoofed(p, *a, **k):
            return str(self.dir) if str(p).startswith("/proc/self/fd/") else real(p, *a, **k)
        p = self.make_pack(); self.assertTrue(self.validate(p)["ok"])
        inside = Path(self.e.inst) / "prompts-under-instance"; inside.mkdir()   # 实例目录下的子目录：身份表里只有实例目录自己
        for fake in (masked, spoofed):
            with self.subTest(fake=fake.__name__), mock.patch.object(os, "readlink", fake):
                for path in (str(p), str(inside)):
                    out = self.validate(path)
                    self.assertIn("E_PACK_DIR", self.codes(out), (path, out))

    def test_receipt_wire_escapes_nonutf8_names_and_bounds_long_names(self):
        p = self.make_pack()
        fd = os.open(os.fsencode(str(p)) + b"/bad-\xff.md", os.O_WRONLY | os.O_CREAT, 0o644)
        os.close(fd)
        wire = self.pack.command(self.t, {"do": "validate", "dir": str(p)})
        wire.encode("utf-8")
        rec = json.loads(wire)
        self.assertIn("E_PACK_LAYOUT", self.codes(rec), rec)
        self.assertIn("\\udcff", wire, wire)
        self.assertNotIn("\udcff", rec["errors"][-1]["path"] + rec["errors"][-1]["msg"])

        long_name = "a" * 240 + ".md"
        def edit(m, p): m["members"][0]["persona_file"] = long_name
        wire = self.pack.command(self.t, {"do": "validate", "dir": str(self.make_pack(edit))})
        wire.encode("utf-8")
        rec = json.loads(wire)
        self.assertIn("E_FILE", self.codes(rec), rec)
        self.assertLess(len(wire), 8000, wire)

    def test_receipt_exit_replaces_unencodable_output_with_fixed_error(self):
        orig = self.pack.validate_pack
        bad = ({"ok": False, "errors": [{"path": "x\udcff", "code": "E_FILE", "msg": "bad\udcff"}]}, [])
        self.pack.validate_pack = lambda *a, **k: bad
        try: wire = self.pack.command(self.t, {"do": "validate", "dir": "x"})
        finally: self.pack.validate_pack = orig
        wire.encode("utf-8")
        rec = json.loads(wire)
        self.assertEqual(self.codes(rec), ["E_LIMIT"], rec)
        self.assertNotIn("\udcff", wire)

    def test_target_command_validation_and_pack_argument_safety(self):
        def bad(edit, path, answers=None):
            out = self.plan(self.make_pack(edit), answers or {"repo": "/repo/alpha"})
            self.assertFalse(out["ok"], out)
            self.assertTrue(any(x["code"] == "E_VALUE" and x["path"].startswith(path) for x in out["errors"]), out)
        bad(lambda m, p: m["members"][0].__setitem__("name", "Bad Name"), "members[0].name")
        bad(lambda m, p: m["triggers"][0].__setitem__("name", "--help"), "triggers[0].name")
        bad(lambda m, p: m["triggers"][0].__setitem__("probe_every", "not-a-duration"), "triggers[0].probe_every")
        bad(lambda m, p: m["triggers"][0].__setitem__("when", "cron 0-200000 * * * *"), "triggers[0].when")
        bad(lambda m, p: m["prompts"][0].__setitem__("target", {"kind": "project", "project": "bad name"}), "prompts[0].target")

    def test_conditionally_pruned_reference_is_a_pack_error(self):
        def edit(m, p): m["members"][0]["enabled_when"] = "flag == yes"
        out = self.plan(self.make_pack(edit), {"repo": "/repo/alpha", "flag": False})
        self.assertFalse(out["ok"], out)
        self.assertIn("E_REF", self.codes(out), out)

    def test_substitution_and_answers_limits_are_controlled(self):
        def edit(m, p):
            m["setup_questions"].append({"key": "big", "type": "string", "question": lt("大"), "required": True})
            (p / "persona.md").write_text("{{big}}" * 1000, encoding="utf-8")
        out = self.plan(self.make_pack(edit), {"repo": "/repo/alpha", "big": "A" * 300})
        self.assertFalse(out["ok"], out); self.assertTrue(any(x["code"] == "E_LIMIT" and x["path"] == "members.persona" for x in out["errors"]), out)
        p = self.make_pack()
        out = self.pack.plan_pack(self.t, str(p), {"text": "x" * (64 * 1024 + 1)}, self.tr)
        self.assertFalse(out["ok"], out); self.assertIn("E_ANSWERS", self.codes(out), out)

    def test_project_only_pack_is_valid_and_project_set_has_no_member(self):
        def edit(m, p):
            m["project"].pop("lead", None)
            m["members"] = []; m["triggers"] = []; m["healthcheck"] = []
        out = self.plan(self.make_pack(edit), {"repo": "/repo/alpha"})
        self.assertTrue(out["ok"], out)
        self.assertFalse([x for x in out["plan"]["steps"] if x["op"] == "member_upsert"], out["plan"]["steps"])
        ps = next(x for x in out["plan"]["steps"] if x["op"] == "project_set")
        self.assertEqual((ps["args"]["project"], ps["args"]["repo"]), ("alpha", "/repo/alpha"), ps)
        self.assertNotIn("member", ps["args"], ps)

    def test_plan_fields_and_structural_approval_coverage(self):
        p, out = self.good_plan() if hasattr(self, "good_plan") else (self.make_pack(), None)
        if out is None: out = self.plan(p, {"repo": "/repo/alpha"})
        self.assertTrue(out["ok"], out)
        plan = out["plan"]
        member = next(x for x in plan["steps"] if x["op"] == "member_upsert")["args"]
        project = next(x for x in plan["steps"] if x["op"] == "project_set")["args"]
        self.assertIn("parent", member); self.assertIn("repo", project)
        refs = [x["ref"] for x in plan["needs_approval"] if isinstance(x.get("ref"), dict)]
        expected = {
            "skill_register": ("source",), "skill_mount": ("name",), "file_seed": ("content",), "prompt_write": ("content",),
            "action_register": ("spec",),
            "member_upsert": ("read", "mcp", "devices", "actions", "tools", "to", "persona", "agent", "model", "effort"),
            "project_set": ("workflow",), "hook_add": ("name",),
            "trigger_upsert": ("verify", "probe", "policy", "brief"), "healthcheck_run": ("items",),
        }
        for step in plan["steps"]:
            op, args = step["op"], step["args"]
            self.assertIn(op, expected, "计划里出现没有批准登记的新 op：" + op)
            for arg in expected.get(op, ()):
                if arg not in args or args[arg] in ("", [], {}, None): continue
                if op == "project_set" and arg == "workflow" and not os.path.isabs(str(args[arg])): continue
                if op == "healthcheck_run" and arg == "items":
                    want = sum(1 for x in args["items"] if x.get("type") == "command")
                    got = sum(1 for r in refs if r.get("op") == op and r.get("arg") == arg)
                    self.assertEqual(got, want, step)
                    continue
                self.assertTrue(any(r.get("op") == op and r.get("arg") == arg for r in refs), (op, arg, step))
        self.assertTrue(any(r.get("op") == "member_upsert" and r.get("arg") == "tools" for r in refs), refs)

    def test_fuzzed_pack_always_returns_one_json_receipt(self):
        p = self.make_pack()
        original = (p / "pack.json").read_bytes()
        rng = random.Random(20261207)
        for i in range(300):
            mode = i % 8
            if mode == 0:
                data = bytearray(original); pos = rng.randrange(len(data)); data[pos] ^= 1 << rng.randrange(8)
                (p / "pack.json").write_bytes(bytes(data))
            elif mode == 1: (p / "pack.json").write_bytes(original[:rng.randrange(len(original))])
            elif mode == 2: (p / "pack.json").write_bytes(b'{"schema":"yonty.pack/v1","schema":"x"}')
            elif mode == 3: (p / "pack.json").write_bytes(b"\xff\xfe" + original)
            elif mode == 4:
                depth = rng.randrange(17, 22); cur = p
                for _ in range(depth): cur = cur / "d"; cur.mkdir(exist_ok=True)
                (cur / "x.md").write_text("x", encoding="utf-8")
            elif mode == 5:
                for j in range(rng.randrange(198, 205)): (p / f"z{j}.txt").write_text("x", encoding="utf-8")
            elif mode == 6:
                try: (p / "badlink").symlink_to("persona.md")
                except (FileExistsError, OSError): pass
            else:
                name = b"bad-\xff.md"
                try: os.unlink(os.path.join(os.fsencode(p), name))
                except FileNotFoundError: pass
                dirfd = os.open(p, os.O_RDONLY)
                try:
                    fd = os.open(name, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=dirfd)
                    os.write(fd, b"x"); os.close(fd)
                finally:
                    os.close(dirfd)
            t0 = time.time()
            wire = self.pack.command(self.t, {"do": "validate", "dir": str(p)})
            rec = json.loads(wire)
            self.assertIsInstance(rec, dict, (i, wire[:300]))
            self.assertLess(time.time() - t0, 2, i)
            (p / "pack.json").write_bytes(original)
            for victim, isdir in ((p / "d", True), (p / "badlink", False)):
                if isdir and victim.exists(): shutil.rmtree(victim)
                elif not isdir and victim.exists(): victim.unlink()
            for x in p.glob("z*.txt"): x.unlink()
            try: os.unlink(os.path.join(os.fsencode(p), b"bad-\xff.md"))
            except FileNotFoundError: pass



class SamplePackTest(PackBase):
    def test_four_samples_validate_and_plan_match_golden_digests(self):
        golden = {
            "default-division": "sha256:56e8d8ebca218fba802128b9ce03607a06e7de8b55070b5e7fa02b425339aef1",
            "gmail-summary": "sha256:8dd776a4ae47bbb1a7218113ce8a6dbd16399b98c5edc3161e6250f1aba3649f",
            "pr-morning-summary": "sha256:15d589410c78906842b8a7e318b28d963a34485f9909ee8f7f8e5d63fd93234b",
            "software-factory": "sha256:1302f453ae06b41f2da05d8ebdf9cfe37efe1be11846075a8aca6bd9f5bc5ede",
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

    def test_notice_names_the_directories_the_pack_really_has(self):
        """自动更新批 B 第 6 条：NOTICE.md 里点名的目录跟包里实际的顶层目录对得上。"""
        p = Path(__file__).resolve().parents[1] / "app" / "packs" / "software-factory"
        have = sorted(x.name for x in p.iterdir() if x.is_dir())
        self.assertEqual(have, ["briefs", "members", "prompts", "seed", "skills"])
        line = next(x for x in (p / "NOTICE.md").read_text(encoding="utf-8").splitlines() if x.startswith("这个包里"))
        named = re.findall(r"`([a-z]+)/`", line.split("改写自")[0])   # 只看“这个包里 …”那一段，不看后面说的上游目录 pstack/
        self.assertEqual(sorted(set(named)), have)


if __name__ == "__main__":
    unittest.main()
