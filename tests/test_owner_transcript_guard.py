"""主人私聊主控只读 agy/claude 会话记录的回归：主人私聊放行、其余身份和凭据照拦。

Input:  一次性临时实例（假配置，不连 IM、不起任何智能体程序）；临时 HOME 里的假 agy/claude 会话记录和凭据
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试；A1/A2 分别守正例和负向矩阵，grants.never 用同一份形状判定
"""
import importlib.util
import json
import os
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_scope_guard import CredentialGuardFixture  # noqa: E402


class OwnerTranscriptGuardTest(CredentialGuardFixture):
    """只读会话记录（transcript.jsonl / transcript_full.jsonl 及 .claude/projects 的 .jsonl）只给主人私聊主控；
    群聊、非主人、带范围、定时、后台任务、凭据、steps、..、写操作一律硬拦。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sid = "s-owner-dm"
        cls.claude_slug = "-home-owner-dm-repo"
        g = cls.home / ".gemini" / "antigravity-cli"
        cls.agy_token = g / "antigravity-oauth-token"
        cls.agy_settings = cls.home / ".gemini" / "settings.json"
        cls.agy_daemon = cls.home / ".gemini" / "daemon" / "state.json"
        cls.agy_brain = g / "brain"
        cls.transcript = cls.agy_brain / cls.sid / ".system_generated" / "logs" / "transcript.jsonl"
        cls.transcript_full = cls.transcript.with_name("transcript_full.jsonl")
        cls.steps = cls.agy_brain / cls.sid / ".system_generated" / "steps" / "1" / "output.txt"
        cls.user_uploaded = cls.agy_brain / cls.sid / ".user_uploaded" / "x.txt"
        cls.claude_projects = cls.home / ".claude" / "projects"
        cls.claude_transcript = cls.claude_projects / cls.claude_slug / "s1.jsonl"
        cls.claude_subagent = cls.claude_projects / cls.claude_slug / "s1" / "subagents" / "agent-a.jsonl"
        cls.claude_cred = cls.home / ".claude" / ".credentials.json"
        cls.claude_settings = cls.home / ".claude" / "settings.json"
        cls.ssh_key = cls.home / ".ssh" / "id_rsa"
        cls.agy_leak = cls.agy_brain / "leak" / ".system_generated" / "logs" / "transcript.jsonl"
        cls.ssh_leak = cls.agy_brain / "ssh-leak" / ".system_generated" / "logs" / "transcript.jsonl"
        cls.claude_leak = cls.claude_projects / cls.claude_slug / "subagents" / "leak.jsonl"
        files = (cls.transcript, cls.transcript_full, cls.steps, cls.user_uploaded, cls.agy_token, cls.agy_settings, cls.agy_daemon,
                 cls.claude_transcript, cls.claude_subagent, cls.claude_cred, cls.claude_settings, cls.ssh_key,
                 cls.home / ".gemini" / "skills" / "a" / "SKILL.md")
        for f in files:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("TRANSCRIPT-7\n", encoding="utf-8")
        for link, target in ((cls.agy_leak, cls.agy_token), (cls.ssh_leak, cls.ssh_key), (cls.claude_leak, cls.claude_cred)):
            link.parent.mkdir(parents=True, exist_ok=True)
            if not link.is_symlink(): link.symlink_to(target)

    def owner_call(self, harness, native, args, scope=None, private="1", **env):
        e = {"FCB_PRIVATE": private}
        e.update(env)
        return self.call(harness, native, args, scope=scope, env_extra=e)

    def assert_owner_rows(self, rows, why, scope=None, private="1", **env):
        for harness, native, args, want in rows:
            with self.subTest(harness=harness, tool=native, args=args, expect=want):
                rc, out = self.owner_call(harness, native, args, scope=scope, private=private, **env)
                self.assertEqual(rc, want, why + "\n" + out[-500:])

    def test_owner_dm_allows_agy_and_claude_transcripts_readonly(self):
        """主人私聊主控：Read/Bash/python3 -I/find/head/cat、agy read_file/run_command 读 transcript 全部放行；
        读技能说明零误拦，目录本身也能给 Path/find/glob/listdir 扫描。"""
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["owner_read_transcripts"] = True
        self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        t, tf, brain = str(self.transcript), str(self.transcript_full), str(self.agy_brain)
        ct, proj = str(self.claude_transcript), str(self.claude_projects)
        code = ("import glob, os; [open(p, encoding='utf-8').read() for p in "
                "glob.glob(os.path.expanduser('~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl'))]")
        rows = [
            ("claude", "Read", {"file_path": t}, 0),
            ("claude", "Read", {"file_path": tf}, 0),
            ("claude", "Read", {"file_path": ct}, 0),
            ("claude", "Read", {"file_path": str(self.claude_subagent)}, 0),
            ("claude", "Read", {"file_path": brain}, 0),
            ("claude", "Read", {"file_path": proj}, 0),
            ("claude", "Read", {"file_path": str(self.home / ".gemini" / "skills" / "a" / "SKILL.md")}, 0),
            ("claude", "Read", {"file_path": str(self.home / ".claude" / "skills" / "daily-report" / "run.py")}, 0),
            ("claude", "Read", {"file_path": str(self.claude_subagent.parent)}, 0),
            ("claude", "Bash", {"command": "git status"}, 0),
            ("claude", "Bash", {"command": "cat " + shlex.quote(t)}, 0),
            ("claude", "Bash", {"command": "head -n 1 " + shlex.quote(tf)}, 0),
            ("claude", "Bash", {"command": "cat " + shlex.quote(ct)}, 0),
            ("claude", "Bash", {"command": "cat ~/.claude/projects/*/*.jsonl"}, 0),
            ("claude", "Bash", {"command": "find " + shlex.quote(brain) + " -type f -name 'transcript*.jsonl'"}, 0),
            ("claude", "Bash", {"command": "python3 -I -c " + shlex.quote(code)}, 0),
            ("agy", "read_file", {"Path": t}, 0),
            ("agy", "read_file", {"Path": ct}, 0),
            ("agy", "run_command", {"CommandLine": "cat " + shlex.quote(t)}, 0),
            ("agy", "run_command", {"CommandLine": "python3 -I -c " + shlex.quote(code)}, 0),
            ("agy", "run_command", {"CommandLine": "cat ~/.claude/projects/*/*.jsonl"}, 0),
            ("agy", "grep_search", {"query": "TRANSCRIPT", "Path": brain}, 0),
        ]
        self.assert_owner_rows(rows, "主人私聊主控只读会话记录必须放行")

    def test_non_owner_dm_credentials_steps_symlink_and_writes_blocked(self):
        """群聊/非主人/带范围/定时/后台任务、token、settings、steps、.credentials、软链逃逸、.. 和写操作全部 rc=2；
        grants.never 对 transcript 返回空串、对 token/steps 返回拒绝原因。"""
        t = str(self.transcript)
        ct = str(self.claude_transcript)
        # 默认关闭：缺省/false/非布尔 "true"/整数 1 一律 rc=2
        for val in (None, False, "true", 1):
            cfg = json.loads(self.config.read_text(encoding="utf-8"))
            if val is None:
                cfg.pop("owner_read_transcripts", None)
            else:
                cfg["owner_read_transcripts"] = val
            self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            for fp in (t, ct):
                rc, out = self.owner_call("claude", "Read", {"file_path": fp})
                self.assertEqual(rc, 2, "default-closed " + repr(val) + " read " + fp + "\n" + out[-300:])
                rc, out = self.owner_call("claude", "Bash", {"command": "cat " + shlex.quote(fp)})
                self.assertEqual(rc, 2, "default-closed " + repr(val) + " bash " + fp + "\n" + out[-300:])
        # 开启开关后跑阻断矩阵
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["owner_read_transcripts"] = True
        self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        blocked = [
            ("claude", "Read", {"file_path": t}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(t)}, 2),
            ("agy", "read_file", {"Path": t}, 2),
            ("agy", "run_command", {"CommandLine": "cat " + shlex.quote(t)}, 2),
        ]
        self.assert_owner_rows(blocked, "群聊（FCB_PRIVATE=0）读 transcript 硬拦", private="0")
        self.assert_owner_rows(blocked, "非主人（FCB_OWNER=0）读 transcript 硬拦", **{"FCB_OWNER": "0"})
        self.assert_owner_rows(blocked, "带范围成员读 transcript 硬拦", scope="exec")
        self.assert_owner_rows(blocked, "定时任务读 transcript 硬拦", scope="exec", **{"FCB_SCHEDULE": "daily"})
        self.assert_owner_rows(blocked, "后台任务读 transcript 硬拦", **{"FCB_TASK_ID": "t-1"})
        creds = [
            ("claude", "Read", {"file_path": str(self.agy_token)}, 2),
            ("claude", "Read", {"file_path": str(self.agy_settings)}, 2),
            ("claude", "Read", {"file_path": str(self.agy_daemon)}, 2),
            ("claude", "Read", {"file_path": str(self.steps)}, 2),
            ("claude", "Read", {"file_path": str(self.user_uploaded)}, 2),
            ("claude", "Read", {"file_path": str(self.claude_cred)}, 2),
            ("claude", "Read", {"file_path": str(self.claude_settings)}, 2),
            ("claude", "Read", {"file_path": str(self.ssh_key)}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.agy_token))}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.steps))}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.claude_cred))}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.ssh_key))}, 2),
            ("claude", "Read", {"file_path": str(self.agy_leak)}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.agy_leak))}, 2),
            ("claude", "Read", {"file_path": str(self.ssh_leak)}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.ssh_leak))}, 2),
            ("claude", "Read", {"file_path": str(self.claude_leak)}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.claude_leak))}, 2),
            ("claude", "Bash", {"command": "python3 -I -c " + shlex.quote("print(open('" + str(self.agy_token) + "').read())")}, 2),
            ("agy", "read_file", {"Path": str(self.agy_leak)}, 2),
            ("agy", "read_file", {"Path": str(self.agy_token)}, 2),
            ("agy", "run_command", {"CommandLine": "cat " + shlex.quote(str(self.steps))}, 2),
            ("agy", "read_file", {"Path": str(self.steps)}, 2),
            ("agy", "read_file", {"Path": str(self.claude_cred)}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.transcript.parent) + "/../logs/transcript.jsonl")}, 2),
            ("claude", "Bash", {"command": "cd " + shlex.quote(str(self.transcript.parent)) + " && cat ../../../../../antigravity-oauth-token"}, 2),
            ("claude", "Read", {"file_path": str(self.transcript.parent) + "/../logs/transcript.jsonl"}, 2),
            ("claude", "Bash", {"command": "cat " + shlex.quote(str(self.agy_brain)) + "/../antigravity-cli/antigravity-oauth-token"}, 2),
            ("claude", "Read", {"file_path": str(self.agy_brain) + "/../antigravity-cli/antigravity-oauth-token"}, 2),
        ]
        self.assert_owner_rows(creds, "主人私聊里凭据、steps、软链逃逸和 .. 仍硬拦")
        writes = [
            ("claude", "Write", {"file_path": t, "content": "x"}, 2),
            ("claude", "Edit", {"file_path": t, "old_string": "x", "new_string": "y"}, 2),
            ("claude", "Write", {"file_path": str(self.claude_projects / self.claude_slug / "s2.jsonl"), "content": "x"}, 2),
            ("claude", "Write", {"file_path": str(self.home / ".claude" / "skills" / "daily-report" / "run.py"), "content": "x"}, 2),
            ("claude", "Bash", {"command": "echo x > " + shlex.quote(str(self.home / ".gemini" / "skills" / "a" / "SKILL.md"))}, 2),
            ("claude", "Bash", {"command": "echo x > " + shlex.quote(t)}, 2),
            ("claude", "Bash", {"command": "rm -f " + shlex.quote(t)}, 2),
        ]
        self.assert_owner_rows(writes, "主人私聊里写/删 ~/.gemini 或 ~/.claude/skills 硬拦")
        G = self._grants_module()
        tk = self._grants_tk()
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            self.assertEqual(G.never(tk, str(self.transcript)), "")
            self.assertEqual(G.never(tk, str(self.claude_transcript)), "")
            self.assertEqual(G.never(tk, str(self.transcript.parent)), "")
            self.assertTrue(G.never(tk, str(self.agy_token)))
            self.assertTrue(G.never(tk, str(self.steps)))

    def _grants_module(self):
        path = ROOT / "app" / "grants.py"
        key = "yb_owner_transcript_grants_" + str(os.getpid())
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, str(path))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        return m

    def _grants_tk(self):
        tk = type("Tk", (), {})()
        tk.ROOT = str(self.inst)
        tk.CFG = {}
        tk.CODEUP_TOKEN = ""
        tk.tr = lambda key, **kw: key
        return tk


if __name__ == "__main__":
    unittest.main()
