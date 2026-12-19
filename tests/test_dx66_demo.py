"""30 秒零配置本机演示入口的行为测试：自动双语演练、交互输入、--help 和临时目录清理。

Input:  scripts/demo.py；子进程跑的 python3，隔离的 TMPDIR/HOME，不需要任何凭据、网络或真智能体。
Output: unittest 结果；检查退出码、中英文关键节点、--help 参数和退出后临时目录为空。
Pos:    tests/ 下的行为测试。只走命令行公开入口，不 import demo 的内部实现，不改实例状态文件。
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "scripts" / "demo.py"


class DemoCliTest(unittest.TestCase):
    def run_demo(self, args, stdin=None, tmp=None, timeout=90, extra_env=None):
        env = {k: v for k, v in os.environ.items() if k not in ("LANG", "LC_ALL", "LC_MESSAGES")}
        env.update({"TMPDIR": tmp, "HOME": os.path.join(tmp, "home"), "PYTHONDONTWRITEBYTECODE": "1"})
        env.update(extra_env or {})
        return subprocess.run([sys.executable, str(DEMO), *args], input=stdin, capture_output=True, text=True,
                              cwd=str(ROOT), env=env, timeout=timeout)

    def test_auto_fast_en_and_zh_cover_all_four_scenarios(self):
        """--auto --fast 中英文都退出 0、覆盖四大卖点关键节点，且退出后 TMPDIR 不残留。"""
        cases = [
            ("en", ("Verify-Gate", "auto-rework", "PASS", "Battle-Face", "approval")),
            ("zh", ("说做完不算数", "自动返工", "PASS", "战斗脸", "审批")),
        ]
        for lang, needles in cases:
            with self.subTest(lang=lang), tempfile.TemporaryDirectory() as tmp:
                r = self.run_demo(["--auto", "--fast", "--lang", lang, "--no-color"], tmp=tmp)
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                for word in needles:
                    self.assertIn(word, r.stdout, f"{lang} 输出缺关键节点 {word}:\n{r.stdout}")
                self.assertNotIn("\x1b[", r.stdout, "--no-color 不应输出 ANSI 转义")
                self.assertEqual([], os.listdir(tmp), f"演示退出后残留临时文件：{os.listdir(tmp)}")

    def test_status_never_calls_host_agent_clis(self):
        """本机 PATH 上有慢 agy/devin 时，--auto 不调用它们（调用日志为空），全程离线且 30 秒内退出 0。"""
        with tempfile.TemporaryDirectory() as tmp:
            hostbin = Path(tmp) / "hostbin"
            hostbin.mkdir()
            calls = Path(tmp) / "calls.log"
            for name in ("agy", "devin"):
                p = hostbin / name
                p.write_text(f"#!/bin/sh\necho \"$0 $@\" >> {calls}\nsleep 5\necho ok\n", encoding="utf-8")
                p.chmod(0o755)
            env = {"PATH": str(hostbin) + os.pathsep + os.environ.get("PATH", "")}
            start = time.monotonic()
            r = self.run_demo(["--auto", "--fast", "--lang", "en", "--no-color"], tmp=tmp, timeout=45, extra_env=env)
            elapsed = time.monotonic() - start
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertFalse(calls.exists(), f"演示调用了本机 Agent CLI：{calls.read_text(encoding='utf-8') if calls.exists() else ''}")
            self.assertLess(elapsed, 30, f"演示耗时 {elapsed:.1f}s，超过 30 秒预期")

    def test_interactive_scenario3_leaves_pending_for_slash_approve(self):
        """交互模式场景 3 留下 pending，/approve 真能批准并给出权限边界，而不是回“没有待审批任务”。"""
        feed = "3\n/status\n/approve\n/quit\n"
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_demo(["--lang", "en", "--no-color", "--fast"], stdin=feed, tmp=tmp)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn("status=pending", r.stdout, r.stdout)
            self.assertNotIn("No pending tasks to approve", r.stdout, r.stdout)
            self.assertIn("status=approved", r.stdout, r.stdout)
            self.assertIn("Permission boundary", r.stdout, r.stdout)

    def test_interactive_stdin_and_help_exit_cleanly(self):
        """交互模式吃下 1、2、3、4 和 /status /tasks /approve /help /quit，正常退出并清理；--help 列全参数。"""
        feed = "1\n2\n3\n4\n/status\n/tasks\n/approve\n/help\n/quit\n"
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_demo(["--lang", "en", "--no-color"], stdin=feed, tmp=tmp)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            for word in ("Scenario 1", "Scenario 2", "Scenario 3", "Scenario 4", "/status", "/tasks", "Bye"):
                self.assertIn(word, r.stdout, f"交互输出缺 {word}:\n{r.stdout}")
            self.assertEqual([], os.listdir(tmp), f"交互退出后残留临时文件：{os.listdir(tmp)}")
        with tempfile.TemporaryDirectory() as tmp:
            h = self.run_demo(["--help"], tmp=tmp)
            self.assertEqual(h.returncode, 0, h.stderr + h.stdout)
            for flag in ("--lang", "--auto", "--fast"):
                self.assertIn(flag, h.stdout, f"--help 缺 {flag}:\n{h.stdout}")
            self.assertEqual([], os.listdir(tmp), f"--help 不应建临时实例：{os.listdir(tmp)}")


if __name__ == "__main__":
    unittest.main()
