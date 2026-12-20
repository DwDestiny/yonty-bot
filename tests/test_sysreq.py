"""安装/升级系统前提预检的行为测试。

Input:  注入的 Python/Node 版本、PATH 查找结果、tzdata 有无
Output: scripts/setup.py 第一步和升级共用的那句人话
Pos:    tests/ 下 linux-matrix 的预检判据；不碰真系统、不联网
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import sysreq  # noqa: E402
import setup as setup_script  # noqa: E402
import ci.linux_matrix as linux_matrix  # noqa: E402


class SysreqTest(unittest.TestCase):
    def test_missing_bwrap_health_hint_follows_the_distro(self):
        """向导体检和 deps_text 的装法按发行版走：Rocky/Fedora 是 dnf，不写死 apt。"""
        row = {"cmd": "bwrap", "why": "沙箱", "install": "apt install bubblewrap"}
        rocky = setup_script.upgrade.deps_text([row], distro="rocky")
        self.assertIn("dnf install bubblewrap", rocky)
        self.assertNotIn("apt install bubblewrap", rocky)
        debian = setup_script.upgrade.deps_text([row], distro="debian")
        self.assertIn("apt install bubblewrap", debian)
        self.assertNotIn("dnf install bubblewrap", debian)

        out, err = io.StringIO(), io.StringIO()
        wiz = setup_script.Wizard(answers={"language": "zh"}, interactive=False, out=out, err=err,
                                  env={"PATH": "/usr/bin"}, dep_which=lambda c: "" if c == "bwrap" else "/usr/bin/" + c)
        self.addCleanup(wiz.close)
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "config.json"), "w") as f:
                json.dump({"language": "zh"}, f)
            wiz.data["instance_dir"] = td
            with unittest.mock.patch.object(setup_script.sysreq, "os_id", return_value="rocky"):
                wiz.step_health()
        text = out.getvalue() + err.getvalue()
        self.assertIn("dnf install bubblewrap", text)
        self.assertNotIn("apt install bubblewrap", text)

    def test_setup_first_step_missing_tzdata_blocks_immediately(self):
        """缺 tzdata 在第一步说清并停下；缺 git/bwrap 这类仍留给体检，不在第一步混进来。"""
        out, err = io.StringIO(), io.StringIO()
        wiz = setup_script.Wizard(answers={"language": "zh"}, interactive=False, out=out, err=err,
                                  env={"PATH": "/usr/bin"}, dep_which={"git": "", "bwrap": "", "systemd-run": ""})
        self.addCleanup(wiz.close)
        with unittest.mock.patch.object(setup_script.sysreq, "tzdata_error", return_value="injected missing tzdata"):
            with self.assertRaises(setup_script.StepFailure) as cm:
                wiz.step_language()
        text = str(cm.exception)
        self.assertIn("系统没有时区数据", text)
        self.assertIn("先装 tzdata", text)
        self.assertNotIn("缺命令 git", text)
        self.assertNotIn("缺命令 bwrap", text)

    def test_matrix_service_after_rejects_a_stale_instance_commit(self):
        """升级后服务自检不只认版本号：实例生成记录的 commit 必须正是当前提交。"""
        with tempfile.TemporaryDirectory() as td:
            inst = os.path.join(td, "inst")
            state = os.path.join(inst, "state")
            logs = os.path.join(td, "logs")
            os.makedirs(state)
            with open(os.path.join(inst, "bridge.py"), "w") as f:
                f.write("import json, os, time\n"
                        "os.makedirs('state', exist_ok=True)\n"
                        "json.dump({'version': '9.9.9'}, open(os.path.join('state', 'started.json'), 'w'))\n"
                        "time.sleep(30)\n")
            os.makedirs(os.path.join(inst, "releases", "0001-oldsha"))
            os.symlink(os.path.join("releases", "0001-oldsha"), os.path.join(inst, "current"))
            with open(os.path.join(inst, "yonty-bot.json"), "w") as f:
                json.dump({"commit": "oldsha"}, f)
            got = linux_matrix.start_service(inst, dict(os.environ), logs, "unit", expect_commit="newsha")
            self.assertFalse(got["ok"])
            self.assertIn("commit", got.get("error", ""))
            got = linux_matrix.start_service(inst, dict(os.environ), logs, "unit", expect_commit="oldsha")
            self.assertTrue(got["ok"], got)
            os.makedirs(os.path.join(inst, "releases", "0002-newsha"))
            os.unlink(os.path.join(inst, "current"))
            os.symlink(os.path.join("releases", "0001-oldsha"), os.path.join(inst, "current"))
            with open(os.path.join(inst, "yonty-bot.json"), "w") as f:
                json.dump({"commit": "newsha"}, f)
            got = linux_matrix.start_service(inst, dict(os.environ), logs, "unit", expect_commit="newsha")
            self.assertFalse(got["ok"])
            self.assertIn("current release", got.get("error", ""))

    def test_python_too_old_sentence_says_minimum_and_how_to_install(self):
        probs = sysreq.problems(which=lambda c: "/usr/bin/" + c, plat="linux", pyver=(3, 8, 9), tz_ok=True)
        zh = sysreq.sentence("zh", probs, distro="ubuntu")
        en = sysreq.sentence("en", probs, distro="ubuntu")
        self.assertIn("Python 太旧（现在 3.8，最低 3.9）", zh)
        self.assertIn("Python 先装 3.9 或更新", zh)
        self.assertNotIn("bubblewrap", zh)
        self.assertNotIn("Node.js", zh)
        self.assertIn("Python is too old (current 3.8, minimum 3.9)", en)
        self.assertNotIn("\n", zh + en)

    def test_missing_program_sentence_names_it_and_package_command(self):
        have = {"bwrap": "/usr/bin/bwrap", "systemd-run": "/usr/bin/systemd-run", "node": "/usr/bin/node"}
        def run(argv):
            class R:
                returncode = 0
                stdout = "v22.11.0\n"
                stderr = ""
            return R()
        probs = sysreq.problems(which=lambda c: have.get(c, ""), run=run, plat="linux", pyver=(3, 11, 2), tz_ok=True)
        zh = sysreq.sentence("zh", probs, distro="debian")
        self.assertIn("缺命令 git", zh)
        self.assertIn("sudo apt update && sudo apt install git", zh)
        self.assertNotIn("bubblewrap", zh)
        self.assertEqual(zh.count("前提不满足"), 1)

    def test_old_node_is_only_a_warning_when_node_is_present(self):
        def run(argv):
            class R:
                returncode = 0
                stdout = "v12.22.9\n"
                stderr = ""
            return R()
        probs = sysreq.problems(which=lambda c: "/usr/bin/" + c, run=run, plat="linux", pyver=(3, 10, 12), tz_ok=True)
        self.assertEqual([], probs)
        zh = sysreq.warning_sentence("zh", sysreq.node_warnings(which=lambda c: "/usr/bin/" + c, run=run))
        self.assertIn("Node.js 太旧（现在 v12.22.9，最低 18）", zh)
        self.assertIn("不挡安装和升级", zh)


    def test_old_node_warns_but_does_not_block_setup_or_upgrade_preflight(self):
        def run(argv):
            class R:
                returncode = 0
                stdout = "v12.22.9\n"
                stderr = ""
            return R()
        have = {"git": "/usr/bin/git", "bwrap": "/usr/bin/bwrap", "systemd-run": "/usr/bin/systemd-run", "node": "/usr/bin/node"}
        probs = sysreq.problems(which=lambda c: have.get(c, ""), run=run, plat="linux", pyver=(3, 10, 12), tz_ok=True)
        self.assertEqual([], probs)
        warnings = sysreq.node_warnings(which=lambda c: have.get(c, ""), run=run)
        self.assertEqual("node_old", warnings[0]["kind"])
        text = sysreq.warning_sentence("zh", warnings)
        self.assertIn("Node.js 太旧", text)
        self.assertIn("lark-cli", text)

        out, err = io.StringIO(), io.StringIO()
        wiz = setup_script.Wizard(answers={"language": "zh"}, interactive=False, out=out, err=err,
                                  env={"PATH": "/usr/bin"}, dep_which=have,
                                  command_runner=lambda argv, **kw: run(argv))
        self.addCleanup(wiz.close)
        wiz.step_language()
        self.assertEqual("done", wiz.data["steps"]["language"])
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "config.json"), "w") as f:
                json.dump({"language": "zh"}, f)
            wiz.data["instance_dir"] = td
            wiz.step_health()
        self.assertIn("提示", out.getvalue())
        self.assertIn("Node.js 太旧", out.getvalue())
        self.assertNotIn("前提不满足", out.getvalue())

    def test_only_missing_bwrap_hint_installs_only_bubblewrap(self):
        probs = [{"kind": "missing_cmd", "cmd": "bwrap"}]
        zh = sysreq.sentence("zh", probs, distro="debian")
        self.assertIn("sudo apt update && sudo apt install bubblewrap", zh)
        self.assertNotIn(" git ", zh)
        self.assertNotIn("systemd tzdata", zh)
        self.assertNotIn("Node.js", zh)

    def test_required_commands_and_tzdata_remain_blocking(self):
        have = {"git": "/usr/bin/git", "node": "/usr/bin/node"}
        probs = sysreq.problems(which=lambda c: have.get(c, ""), run=lambda argv: None, plat="linux", pyver=(3, 11, 2), tz_ok=False)
        kinds = {p["kind"] for p in probs}
        cmds = {p.get("cmd") for p in probs}
        self.assertIn("missing_cmd", kinds)
        self.assertIn("bwrap", cmds)
        self.assertIn("systemd-run", cmds)
        self.assertIn("no_tzdata", kinds)

    def test_upgrade_source_still_runs_target_sysreq_before_dependency_check(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "upgrade.py")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        sysreq_pos = src.find("sysreq.sentence")
        deps_pos = src.rfind("missing_deps(")
        self.assertGreater(sysreq_pos, 0, "app/upgrade.py 的升级预检被删了")
        self.assertGreater(deps_pos, sysreq_pos, "升级预检必须在系统依赖检查前运行")

    def test_macos_hint_is_honest_about_not_being_verified(self):
        text = sysreq.hint("zh", distro="macos")
        self.assertIn("没验证过", text)


    def test_latest_release_tag_skips_current_commit_and_non_formal_tags(self):
        class R:
            def __init__(self, stdout):
                self.stdout = stdout
        tags = "v5.5.2\nv5.5.3-rc.1\nv5.5.1\n"
        def fake_must(argv, **kw):
            if argv[3:] == ["rev-parse", "HEAD"]:
                return R("headsha\n")
            if argv[3:] == ["tag", "--list", "--sort=-v:refname"]:
                return R(tags)
            if argv[3:] == ["rev-parse", "v5.5.2^{commit}"]:
                return R("headsha\n")
            if argv[3:] == ["rev-parse", "v5.5.1^{commit}"]:
                return R("oldsha\n")
            raise AssertionError(argv)
        with unittest.mock.patch.object(linux_matrix, "must_sh", side_effect=fake_must):
            self.assertEqual("v5.5.1", linux_matrix.latest_release_tag("/src"))
        with unittest.mock.patch.dict(os.environ, {"LM_FROM": "v9.9.9"}):
            self.assertEqual("v9.9.9", linux_matrix.matrix_from_ref("/src"))


    def test_upgrade_preflight_with_node12_warns_and_still_reaches_dependency_check(self):
        """当前 upgrade.py 的预检行为：PATH 上只有会打印 v12.22.9 的 node 时，写一行提示但不挡。"""
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        spec = importlib.util.spec_from_file_location("test_upgrade_preflight", os.path.join(root, "app", "upgrade.py"))
        up = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(up)
        with tempfile.TemporaryDirectory() as td:
            inst = os.path.join(td, "inst")
            state = os.path.join(inst, "state")
            src = os.path.join(td, "src")
            os.makedirs(state)
            os.makedirs(os.path.join(src, ".git"))
            os.makedirs(os.path.join(src, "app"))
            for name in ("sysreq.py", "i18n.py", "agents.py", "tz.py"):
                shutil.copy(os.path.join(root, "app", name), os.path.join(src, "app", name))
            shutil.copy(os.path.join(root, "app", "i18n.py"), os.path.join(inst, "i18n.py"))
            for name in os.listdir(os.path.join(root, "app")):
                if name.startswith("agents") and name.endswith(".py"):
                    shutil.copy(os.path.join(root, "app", name), os.path.join(src, "app", name))
                    shutil.copy(os.path.join(root, "app", name), os.path.join(inst, name))
            with open(os.path.join(src, "VERSION"), "w") as f:
                f.write("9.9.9\n")
            with open(os.path.join(src, "app", "deps.json"), "w") as f:
                json.dump([], f)
            with open(os.path.join(inst, "config.json"), "w") as f:
                json.dump({"language": "zh"}, f)
            with open(os.path.join(inst, "yonty-bot.json"), "w") as f:
                json.dump({"source": src, "service": "svc", "version": "9.9.8", "commit": "oldmeta"}, f)
            with open(os.path.join(state, "upgrade.json"), "w") as f:
                json.dump({"status": "queued", "token": "tok"}, f)
            bindir = os.path.join(td, "bin")
            os.makedirs(bindir)
            for name, body in {
                "node": "#!/bin/sh\necho v12.22.9\n",
                "git": "#!/bin/sh\nexit 0\n",
                "bwrap": "#!/bin/sh\nexit 0\n",
                "systemd-run": "#!/bin/sh\nexit 0\n",
            }.items():
                path = os.path.join(bindir, name)
                with open(path, "w") as f:
                    f.write(body)
                os.chmod(path, 0o755)

            def fake_git(_src, *args, timeout=120):
                if args[:1] in (("rev-parse",), ("show",)):
                    if args[:2] == ("rev-parse", "HEAD") or args[:2] == ("rev-parse", "origin/main"):
                        return "newsha"
                    if args[:1] == ("show",):
                        return "9.9.9"
                if args[:1] == ("branch",):
                    return "main"
                return ""

            class ReachedDeps(Exception):
                pass

            old_vals = (up.INST, up.STATE, up.F, up.BACKUP)
            up.INST, up.STATE, up.F, up.BACKUP = inst, state, os.path.join(state, "upgrade.json"), os.path.join(state, "backup.tgz")
            out = io.StringIO()
            try:
                with unittest.mock.patch.object(up, "git", side_effect=fake_git), \
                     unittest.mock.patch.object(up, "ci_state", return_value={"state": "green"}), \
                     unittest.mock.patch.object(up, "missing_deps", side_effect=ReachedDeps), \
                     unittest.mock.patch.dict(os.environ, {"PATH": bindir, "FCB_UPGRADE_TOKEN": "tok"}), \
                     unittest.mock.patch("zoneinfo.ZoneInfo", return_value=object()), \
                     contextlib.redirect_stdout(out):
                    with self.assertRaises(ReachedDeps):
                        up.main()
            finally:
                up.INST, up.STATE, up.F, up.BACKUP = old_vals
            text = out.getvalue()
            self.assertIn("提示", text)
            self.assertIn("Node.js 太旧", text)
            self.assertEqual(1, len([x for x in text.splitlines() if "Node.js" in x]))

    def test_setup_first_step_program_missing_does_not_block_before_health(self):
        out, err = io.StringIO(), io.StringIO()
        wiz = setup_script.Wizard(answers={"language": "zh"}, interactive=False, out=out, err=err,
                                  env={"PATH": "/usr/bin"}, dep_which={"git": "", "bwrap": "/usr/bin/bwrap", "systemd-run": "/usr/bin/systemd-run"})
        self.addCleanup(wiz.close)
        wiz.step_language()
        self.assertEqual("done", wiz.data["steps"]["language"])
        self.assertNotIn("agents", wiz.data.get("steps", {}))


if __name__ == "__main__":
    unittest.main()
