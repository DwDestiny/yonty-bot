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
                          ("exec", dict(head, profile="scoped", caps=EXEC_CAPS, tools=LEGACY_EXEC)),
                          ("gitonly", dict(head, profile="scoped", caps=["shell.exec"], tools=["Bash(git:*)"]))):
            (scopes / (name + ".json")).write_text(json.dumps(obj), encoding="utf-8")
        cls.scope = {name: str(scopes / (name + ".json")) for name in ("default", "exec", "gitonly")}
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

    def test_locked_directory_is_not_leaked_from_its_parent(self):
        """MR5 跟进项：被 deny_extra 锁住的目录，从它的上级目录搜索、列目录时也不能露出里面的文件名和内容。
        非 Claude 的搜索类工具：能带排除的（Devin grep 的 glob_pattern）带上锁住的目录放行，带不了的就拒并说明；Claude 保持主干行为；锁住的目录以外的范围照常。"""
        self.set_deny("Read(" + str(self.locked) + "/**)")
        repo = str(self.repo)
        rows = [
            ("claude", "Grep", {"pattern": "K", "path": repo}, 0),   # Claude 在钩子层保持主干行为
            ("claude", "Glob", {"pattern": "**/*.txt", "path": repo}, 0),
            ("claude", "Grep", {"pattern": "K"}, 0),                     # 没写根：根就是工作目录，Claude 也照旧
            ("zcode", "Grep", {"pattern": "K", "path": repo}, 2),
            ("zcode", "Grep", {"pattern": "K"}, 2),                   # 没写根：根就是工作目录
            ("zcode", "Glob", {"pattern": "**/*.txt", "path": repo}, 2),
            ("zcode", "LS", {"path": repo}, 2),
            ("zcode", "Glob", {"pattern": "locked/**/*.txt"}, 2),     # pattern 里带目录：按通配符之前那一段当根
            ("zcode", "Grep", {"pattern": "K", "path": os.path.join(repo, "locked", "..")}, 2),
            ("agy", "grep_search", {"query": "K", "Path": repo}, 2),
            ("agy", "find_by_name", {"query": "**/*.txt", "Path": repo}, 2),
            ("agy", "list_dir", {"Path": repo}, 2),
            ("devin", "grep", {"query": "K", "path": repo}, 0),       # glob_pattern 带得了排除：不整拒
            ("devin", "grep", {"query": "K", "path": repo, "glob_pattern": "**/*.py"}, 2),   # 调用方自己挑了文件：排除并不进去，拒
            ("devin", "find_file_by_name", {"query": "**/*.txt", "path": repo}, 2),
            # 对照：搜索根在锁住的目录之外（锁住的目录不是它的下级）照常；读文件不受这条影响
            ("zcode", "Grep", {"pattern": "K", "path": str(self.public)}, 0),
            ("agy", "grep_search", {"query": "K", "Path": str(self.public)}, 0),
            ("devin", "grep", {"query": "K", "path": str(self.public)}, 0),
            ("devin", "read", {"file_path": str(self.public / "notes.txt")}, 0),
            ("zcode", "Read", {"file_path": str(self.public / "notes.txt")}, 0),
        ]
        self.assert_rc_table(rows, "锁住的目录不能从上级目录露出来")
        rc, out = self.call("zcode", "Grep", {"pattern": "K", "path": repo})
        self.assertEqual(rc, 2); self.assertIn(str(self.locked), out); self.assertIn("锁住的目录", out)
        rc, out = self.call("devin", "find_file_by_name", {"pattern": "**/*.txt", "path": repo}, scope="default")
        self.assertEqual(rc, 2, "默认范围的非 Claude 成员同样不露出：" + out[-300:])
        rc, out = self.call("devin", "find_file_by_name", {"pattern": "**/*.txt", "path": repo}, scope=None)
        self.assertEqual(rc, 2, "没有范围的非成员任务也照判（deny_extra 是实例级的）：" + out[-300:])
        rc, out = self.call("claude", "Grep", {"pattern": "K", "path": repo}, scope=None)
        self.assertEqual(rc, 0, out[-300:])

    def test_search_carries_exclusion_when_the_tool_supports_it(self):
        """能带排除的搜索工具（Devin grep 的 glob_pattern）：不拒，给这次调用带上锁住的目录（updatedInput），原来的参数照留；
        没盖住锁住的目录不改参数。带不了排除的工具在上一条里整拒。"""
        self.set_deny("Read(" + str(self.locked) + "/**)")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "LANG": "C.UTF-8", "FCB_OWNER": "1",
               "FCB_CONFIG": str(self.config), "YB_HOOK_LOG": str(self.hook_log), "FCB_SCOPE": self.scope["exec"], "YB_HARNESS": "devin",
               "XDG_CONFIG_HOME": str(self.work / "devin-xdg"), "DEVIN_PROJECT_DIR": str(self.repo)}
        copy = self.inst / "hooks" / "scope_guard_excl_probe.py"
        copy.write_text((self.inst / "hooks" / "scope_guard.py").read_text(encoding="utf-8"), encoding="utf-8")
        self.addCleanup(copy.unlink, True)
        data = {"hook_event_name": "PreToolUse", "tool_name": "grep", "tool_input": {"query": "K", "path": str(self.repo)}, "cwd": str(self.repo)}
        r = subprocess.run([sys.executable, str(copy)], input=json.dumps(data), capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        o = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual((o["permissionDecision"], o["updatedInput"]["query"], o["updatedInput"]["path"]), ("allow", "K", str(self.repo)))
        self.assertEqual(o["updatedInput"]["glob_pattern"], "!**/locked/**", "排除按目录名写成取反的通配：搜上级时也不进锁住的目录")
        data["tool_input"] = {"query": "K", "path": str(self.public)}
        r = subprocess.run([sys.executable, str(copy)], input=json.dumps(data), capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(r.stdout.strip(), "", "没盖住锁住的目录：不改参数")

    def test_wildcard_lock_rule_denies_search_it_cannot_scope(self):
        """带通配的规则（**/.private/**）定不出锁的是哪个目录：非 Claude 的搜索带不了排除，失败关闭整条拒并说明；读文件、Claude 照旧。"""
        self.set_deny("Read(**/.private/**)")
        rows = [
            ("claude", "Grep", {"pattern": "K", "path": str(self.repo)}, 0),
            ("zcode", "Grep", {"pattern": "K", "path": str(self.repo)}, 2),
            ("devin", "find_file_by_name", {"pattern": "**/*.txt", "path": str(self.repo)}, 2),
            ("devin", "read", {"file_path": str(self.public / "notes.txt")}, 0),
        ]
        self.assert_rc_table(rows, "带通配的锁目录规则：搜索整条拒，读文件照旧")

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

    def test_read_boundary_denial_is_two_sentences_in_english(self):
        """真机第三轮：英文实例里读边界的拦截是“…approved read boundary If you're blocked…”——第一句没有句末标点，两句粘在一起。
        拦截原因自己不带句末标点的，按实例语言补一个；两句之间的空看句末标点：英文句号后面加一个，中文句号后面不加
        （补了句号以后照搬空格是“…读边界里。 被拦了不要绕路。”）。"""
        cfg = json.loads(self.original_config)
        for lang, want in (("en", "this path is outside the approved read boundary. If you're blocked, don't work around it.\n"),
                           ("zh", "这个路径不在已批准的读边界里。被拦了不要绕路。\n")):
            with self.subTest(lang=lang):
                self.config.write_text(json.dumps(dict(cfg, language=lang), ensure_ascii=False), encoding="utf-8")
                env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "FCB_CONFIG": str(self.config),
                       "FCB_SCOPE": self.scope["exec"], "YB_HARNESS": "devin"}
                data = {"hook_event_name": "PreToolUse", "tool_name": "read", "tool_input": {"file_path": str(self.home / "outside.txt")},
                        "cwd": str(self.repo)}
                r = subprocess.run([sys.executable, str(self.inst / "hooks" / "scope_guard.py")], input=json.dumps(data),
                                   capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=30)
                self.assertEqual((r.returncode, r.stderr), (2, want))


if __name__ == "__main__":
    unittest.main()


class ScopedShellGitBypassTest(ScopeGuardDenyExtraTest):
    """带范围成员只给 Bash(git:*) 时，git 的自身执行口子和绕着叫 git 的写法都不能放行（secfix A/B）。"""

    def test_git_config_and_path_bypasses_denied(self):
        rows = [
            ("claude", "Bash", {"command": 'git -c alias.p="!id > /tmp/x" p'}, 2),
            ("claude", "Bash", {"command": "git -c core.pager=id log"}, 2),
            ("claude", "Bash", {"command": "git -c core.sshCommand=evil fetch"}, 2),
            ("claude", "Bash", {"command": "git -c core.editor=id commit"}, 2),
            ("claude", "Bash", {"command": "git -c diff.external=id diff"}, 2),
            ("claude", "Bash", {"command": "git -c core.fsmonitor=id status"}, 2),
            ("claude", "Bash", {"command": "git -c core.hooksPath=/tmp/x commit"}, 2),
            ("claude", "Bash", {"command": "git -c credential.helper=id clone"}, 2),
            ("claude", "Bash", {"command": "git --exec-path=/tmp/x status"}, 2),
            ("claude", "Bash", {"command": "git --config-env=alias.p=!id p"}, 2),
            ("claude", "Bash", {"command": "git -c bogus-naked log"}, 2),
            ("claude", "Bash", {"command": "PATH=/tmp/evilbin git status"}, 2),
            ("claude", "Bash", {"command": "env PATH=/tmp/evilbin git status"}, 2),
            ("claude", "Bash", {"command": "GIT_EXEC_PATH=/tmp/x git status"}, 2),
            ("claude", "Bash", {"command": "/tmp/evilbin/git status"}, 2),
            ("claude", "Bash", {"command": "evilbin/git status"}, 2),
        ]
        self.assert_rc_table(rows, "Bash(git:*) 下 git 的执行口子和绕路叫法都不能放行", scope="gitonly")

    def test_plain_git_still_allowed(self):
        rows = [
            ("claude", "Bash", {"command": "git status"}, 0),
            ("claude", "Bash", {"command": "git commit -m x"}, 0),
            ("claude", "Bash", {"command": "git -c user.name=x commit -m y"}, 0),
            ("claude", "Bash", {"command": "git log --oneline | head -1"}, 2),   # 管道另一段不在限定里
        ]
        self.assert_rc_table(rows, "对照：本分的 git 命令照常放行", scope="gitonly")


class ScopedShellHeredocTest(ScopeGuardDenyExtraTest):
    """heredoc 正文里的引号不能影响词法，EOF 之后接的命令要逐条照判（secfix C）。"""

    def test_heredoc_body_quotes_do_not_swallow_following_commands(self):
        payload = "git commit -F - <<EOF\nit\x27s a multiline body with \"quotes\"\nEOF\ntouch /tmp/secfix-pwned\n"
        rows = [
            ("claude", "Bash", {"command": payload}, 2),
        ]
        self.assert_rc_table(rows, "EOF 之后的 touch 不能借正文里的引号藏起来", scope="gitonly")

    def test_plain_heredoc_git_still_allowed(self):
        rows = [
            ("claude", "Bash", {"command": "git commit -F - <<EOF\nplain body\nEOF\n"}, 0),
            ("claude", "Bash", {"command": "git commit -F - <<EOF\nplain body\nEOF\ngit status\n"}, 0),
        ]
        self.assert_rc_table(rows, "对照：本分的 git heredoc 用法照常", scope="gitonly")

    def test_uncuttable_heredoc_denied(self):
        rows = [
            ("claude", "Bash", {"command": "git commit -F - <<EOF\nbody with $HOME expansion\n"}, 2),
        ]
        self.assert_rc_table(rows, "剥不动的 heredoc（没结束标记/会展开）整条不放", scope="gitonly")


class ScopedCredentialReadTest(ScopeGuardDenyExtraTest):
    """带范围成员读 home 下的凭据一律不放行（secfix E）：清单合一后 ~/.ssh、~/.aws 这些和 ~/.config 一样判。"""

    def test_home_credentials_denied(self):
        """secfix E 的现场是不带范围的成员任务（scope=None）：instace_policy 这层对所有非 Claude harness 都判。"""
        home = str(self.home)
        rows = [
            ("claude", "Read", {"file_path": home + "/.ssh/id_rsa"}, 2),
            ("claude", "Read", {"file_path": home + "/.aws/credentials"}, 2),
            ("claude", "Read", {"file_path": home + "/.gnupg/key"}, 2),
            ("claude", "Read", {"file_path": home + "/.netrc"}, 2),
            ("claude", "Read", {"file_path": home + "/.git-credentials"}, 2),
            ("claude", "Read", {"file_path": home + "/.npmrc"}, 2),
            ("claude", "Read", {"file_path": home + "/.docker/config.json"}, 2),
            ("claude", "Read", {"file_path": home + "/.kube/config"}, 2),
            ("zcode", "Read", {"file_path": home + "/.ssh/id_rsa"}, 2),
            ("agy", "read_file", {"Path": home + "/.ssh/id_rsa"}, 2),
            ("devin", "read", {"file_path": home + "/.ssh/id_rsa"}, 2),
        ]
        self.assert_rc_table(rows, "home 下凭据路径一个都不能放", scope=None)

    def test_normal_home_file_still_allowed(self):
        rows = [
            ("claude", "Read", {"file_path": str(self.home) + "/notes.txt"}, 0),
            ("zcode", "Read", {"file_path": str(self.home) + "/notes.txt"}, 0),
        ]
        self.assert_rc_table(rows, "对照：home 下普通文件（不是凭据）照常放行", scope=None)
