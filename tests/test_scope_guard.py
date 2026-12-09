"""scope_guard 的实例 deny_extra 行为回归：Read 路径规则覆盖面、Claude 原生规则边界和复合 shell 命令。

Input:  一次性临时实例（假配置，不连 IM、不起任何智能体程序）；手工构造的 TaskScope JSON
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试；MR4 复审发现的 4 项回归在这里用表驱动夹具守住
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGY_MODEL = "gemini-4-neon-medium"
EXEC_CAPS = ["fs.read.file", "fs.search.content", "fs.search.path", "fs.write.file", "fs.edit.file", "shell.exec"]
LEGACY_EXEC = ["Read", "Grep", "Glob", "Write", "Edit", "Bash"]


class ScopeGuardDenyExtraTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="yb-scope-guard-test-")
        cls.work = Path(cls.tmp.name)
        cls.home = cls.work / "home"
        cls.repo = cls.work / "repo"
        cls.locked = cls.repo / "locked"
        cls.public = cls.repo / "public"
        for d in (cls.home, cls.repo, cls.locked, cls.public):
            d.mkdir(parents=True, exist_ok=True)
        (cls.repo / "a.txt").write_text("K=1\n", encoding="utf-8")
        (cls.locked / "secret.txt").write_text("K=1\n", encoding="utf-8")
        (cls.public / "notes.txt").write_text("K=1\n", encoding="utf-8")
        cls.inst = cls.work / "inst"
        (cls.inst / "work").mkdir(parents=True)
        cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
        cfg.update(workdir=str(cls.inst / "work"), owner_open_id="ou_scope_test_owner", bot_open_id="ou_scope_test_bot")
        cls.config = cls.inst / "config.json"
        cls.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(cls.inst), "--no-npm"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        if r.returncode:
            raise RuntimeError("scaffold failed:\n" + r.stdout + r.stderr)
        scopes = cls.work / "scopes"
        scopes.mkdir()
        head = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "scope-guard-test", "read": [], "actions": [], "devices": [],
                "mcp": [], "member": "rv", "member_name": "rv", "repo": str(cls.repo)}
        for name, obj in (("default", dict(head, profile="default", caps="*", tools=[])),
                          ("exec", dict(head, profile="scoped", caps=EXEC_CAPS, tools=LEGACY_EXEC))):
            (scopes / (name + ".json")).write_text(json.dumps(obj), encoding="utf-8")
        cls.scope = {name: str(scopes / (name + ".json")) for name in ("default", "exec")}
        cls.hook_log = cls.work / "hook.log"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.original_config = self.config.read_bytes()

    def tearDown(self):
        self.config.write_bytes(self.original_config)

    def set_deny(self, *rules):
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["deny_extra"] = list(rules)
        self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def call(self, harness, native, args, scope="exec"):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "LANG": "C.UTF-8",
               "FCB_OWNER": "1", "FCB_CONFIG": str(self.config), "YB_HOOK_LOG": str(self.hook_log)}
        if scope:
            env["FCB_SCOPE"] = self.scope[scope]
        if harness != "claude":
            env["YB_HARNESS"] = harness
        if harness == "agy":
            env.update(YB_AGY_MODEL=AGY_MODEL, YB_AGY_WORKSPACE=str(self.repo))
            data = {"hookEventName": "PreToolUse", "toolCall": {"name": native, "args": args}, "stepIdx": 7,
                    "modelName": AGY_MODEL, "cwd": str(self.repo)}
        elif harness == "pi":
            env["YB_PI_PROTECT"] = str(self.work / "pi-agent-config")
            data = {"tool": native, "id": "scope-test-pi", "input": args, "cwd": str(self.repo)}
        elif harness == "devin":
            env.update(XDG_CONFIG_HOME=str(self.work / "devin-xdg"), DEVIN_PROJECT_DIR=str(self.repo))
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "tool_use_id": "scope-test-devin"}
        else:
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "cwd": str(self.repo)}
        if harness in ("claude", "zcode"):
            cmd = [sys.executable, str(self.inst / "hooks" / "agent_hook.py")]
        else:
            cmd = [sys.executable, str(self.inst / "agents.py"), harness + "-hook"]
        r = subprocess.run(cmd, input=json.dumps(data), capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=40)
        out = r.stdout + r.stderr
        if harness in ("claude", "zcode", "devin"):
            return (0 if r.returncode == 0 else 2), out
        lines = [x for x in r.stdout.strip().splitlines() if x.strip()]
        if harness == "agy":
            mark = "YB-HOOK-RESULT-V1 "
            payload = lines[-1][len(mark):] if lines and lines[-1].startswith(mark) else ""
            head, sep, tail = payload.partition(" ")
            if sep and head.isdigit():
                payload = tail
            try:
                return (0 if json.loads(payload).get("decision") == "allow" else 2), out
            except ValueError:
                return 2, out
        try:
            return (0 if r.returncode == 0 and not json.loads(lines[-1] if lines else "").get("block") else 2), out
        except ValueError:
            return 2, out

    def assert_rc_table(self, rows, why, scope="exec"):
        for harness, native, args, want in rows:
            with self.subTest(harness=harness, tool=native, args=args, expect=want):
                rc, out = self.call(harness, native, args, scope=scope)
                self.assertEqual(rc, want, why + "\n" + out[-500:])

    def test_read_path_rule_covers_file_read_search_and_listing(self):
        self.set_deny("Read(" + str(self.locked) + "/**)")
        secret = str(self.locked / "secret.txt")
        rows = [
            ("claude", "Read", {"file_path": secret}, 2),
            ("claude", "Grep", {"pattern": "K", "path": str(self.locked)}, 2),
            ("claude", "Glob", {"pattern": "**/*.txt", "path": str(self.locked)}, 2),
            ("zcode", "Read", {"file_path": secret}, 2),
            ("zcode", "Grep", {"pattern": "K", "path": str(self.locked)}, 2),
            ("zcode", "Glob", {"pattern": "**/*.txt", "path": str(self.locked)}, 2),
            ("agy", "read_file", {"Path": secret}, 2),
            ("agy", "grep_search", {"query": "K", "Path": str(self.locked)}, 2),
            ("agy", "find_by_name", {"query": "**/*.txt", "Path": str(self.locked)}, 2),
            ("agy", "list_dir", {"Path": str(self.locked)}, 2),
            ("devin", "read", {"file_path": secret}, 2),
            ("devin", "grep", {"query": "K", "path": str(self.locked)}, 2),
            ("devin", "find_file_by_name", {"query": "**/*.txt", "path": str(self.locked)}, 2),
            ("devin", "grep", {"query": "K", "path": secret}, 2),
            ("pi", "read", {"path": secret}, 2),
        ]
        self.assert_rc_table(rows, "Read(路径/**) 要同时盖读文件、内容搜索、路径搜索和列目录")
        public = str(self.public / "notes.txt")
        controls = [
            ("claude", "Read", {"file_path": public}, 0),
            ("zcode", "Grep", {"pattern": "K", "path": str(self.public)}, 0),
            ("agy", "grep_search", {"query": "K", "Path": str(self.public)}, 0),
            ("devin", "grep", {"query": "K", "path": str(self.public)}, 0),
        ]
        self.assert_rc_table(controls, "对照：没命中 Read 规则的普通目录要照常放行")

    def test_unjudgable_rule_fails_closed_only_for_non_claude(self):
        self.set_deny("WebFetch(domain:example.com)")
        rows = [
            ("claude", "WebFetch", {"url": "https://example.org/x"}, 0),
            ("claude", "WebSearch", {"query": "x"}, 0),
            ("zcode", "WebFetch", {"url": "https://example.org/x"}, 2),
            ("zcode", "WebSearch", {"query": "x"}, 0),
            ("agy", "read_url_content", {"Url": "https://example.org/x"}, 2),
            ("agy", "search_web", {"query": "x"}, 0),
            ("devin", "webfetch", {"url": "https://example.org/x"}, 2),
            ("devin", "web_search", {"query": "x"}, 0),
        ]
        self.assert_rc_table(rows, "domain 规则在中立层判不了：Claude 交给原生权限，非 Claude 失败关闭", scope="default")

    def test_shell_prefix_rule_catches_compound_command_forms(self):
        self.set_deny("Bash(curl:*)")
        url = "http://example.invalid/"
        commands = [
            "echo `curl " + url + "`",
            "{ curl " + url + "; }",
            "if true; then curl " + url + "; fi",
            "while true; do curl " + url + "; done",
            "true && { curl " + url + "; }",
            "function f { curl " + url + "; }; f",
            "eval 'curl " + url + "'",
            "F=1 curl " + url,
            "time curl " + url,
            "xargs curl " + url + " </dev/null",
            "timeout 5 curl " + url,
            "nohup curl " + url,
            "sudo -n curl " + url,
            "echo $(curl " + url + ")",
            "sh -c 'curl " + url + "'",
        ]
        bypasses = [
            "! curl " + url,
            ">/dev/null curl " + url,
            "2>/dev/null curl " + url,
            "bash -lc 'curl " + url + "'",
            "find . -exec curl " + url + " \\;",
            "watch curl " + url,
            "nice -n 1 curl " + url,
            "setsid curl " + url,
            "coproc curl " + url,
            "trap 'curl " + url + "' EXIT",
        ]
        shell_shapes = (("claude", "Bash", "command"), ("zcode", "Bash", "command"), ("agy", "run_command", "CommandLine"),
                        ("devin", "exec", "command"), ("pi", "bash", "command"))
        rows = []
        for command in commands + bypasses:
            for harness, native, key in shell_shapes:
                rows.append((harness, native, {key: command}, 0 if harness == "claude" else 2))
        self.assert_rc_table(rows, "Bash(curl:*) 下非 Claude harness 任何位置的 curl 命令词都要命中；Claude 钩子层保持主干行为", scope="default")
        controls = []
        for command in ("echo ok", "echo curl " + url, "echo 'curl " + url + "'"):
            for harness, native, key in shell_shapes:
                controls.append((harness, native, {key: command}, 0))
        self.assert_rc_table(controls, "对照：简单的 echo/printf 只是把 curl 当文字打印，五家都不拦", scope="default")

    def test_instance_config_unreadable_reason_comes_from_i18n(self):
        self.config.write_text("{bad json", encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "FCB_CONFIG": str(self.config),
               "FCB_SCOPE": self.scope["exec"], "YB_HARNESS": "devin"}
        data = {"hook_event_name": "PreToolUse", "tool_name": "read", "tool_input": {"file_path": str(self.repo / "a.txt")},
                "cwd": str(self.repo)}
        r = subprocess.run([sys.executable, str(self.inst / "hooks" / "scope_guard.py")], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("实例配置读不了", r.stderr)
        self.assertNotIn("instance config is unreadable 被拦了不要绕路", r.stderr)


if __name__ == "__main__":
    unittest.main()
