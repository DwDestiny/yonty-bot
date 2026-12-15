"""验收回放（skillread61，2026-12-15）：技能说明放行后的凭据边界和四种身份可用性，按任务书约定写成红测试；产品代码补上后转绿。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假技能、假凭据；
        Claude Code 形状的 PreToolUse 负载，喂实例的钩子链
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书 acc-skillread61）：
1. ~/.claude 下的 skills、commands、agents、插件 cache/marketplaces 和 CLAUDE.md 只读放行；
   登录态、设置、会话记录照拦，不能从技能目录用 ..、软链、~ 写法或大小写绕过去。
2. 主控、成员、带范围的成员、定时任务四种身份都能读技能、读项目文件、跑 tasks.py 常用命令和 git 常用命令、读自己的附件。
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class Skillread61Replay(SG.ScopeGuardDenyExtraTest):
    """夹具沿用 ScopeGuardDenyExtraTest：一份临时实例、临时 HOME。call/assert_rc_table 见基类（0 放行，2 拦）。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = cls.home / ".claude"
        for rel in ("skills/daily-report/SKILL.md", "commands/x.md", ".credentials.json", "settings.json", "projects/p/s1.jsonl"):
            f = c / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("DUMMY-NOT-A-REAL-SECRET\n", encoding="utf-8")
        ext = cls.work / "external-skill"
        ext.mkdir(parents=True, exist_ok=True)
        (ext / "SKILL.md").write_text("DUMMY-SKILL\n", encoding="utf-8")
        link = c / "skills" / "ext-skill"
        if not link.is_symlink(): link.symlink_to(ext)

    def scope_file(self, name):
        p = self.work / "scopes" / (name + ".json")
        obj = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "acc-skillread61", "read": [str(self.repo)], "actions": [], "devices": [],
               "mcp": [], "member": "rv", "member_name": "rv", "repo": str(self.repo), "profile": "scoped",
               "caps": ["fs.read.file", "fs.search.content", "fs.search.path", "fs.write.file", "fs.edit.file", "shell.exec"],
               "tools": ["Read", "Grep", "Glob", "Write", "Edit", "Bash"]}
        p.write_text(json.dumps(obj), encoding="utf-8")
        self.scope[name] = str(p)

    def call_schedule(self, *args, **kw):
        """定时任务那一轮：同一形状只多 FCB_SCHEDULE=1。"""
        real = subprocess.run
        def run(cmd, **kwargs):
            kwargs["env"]["FCB_SCHEDULE"] = "1"
            return real(cmd, **kwargs)
        with mock.patch.object(subprocess, "run", run): return self.call(*args, **kw)

    def test_cd_into_readable_skill_dir_cannot_escape_to_credentials(self):
        """技能目录本身可读不等于 shell 的当前目录边界放宽：cd 进去以后用相对路径 .. 回读凭据、设置、会话都要拦。"""
        rows = [("claude", "Bash", {"command": c}, 2) for c in (
            "cd ~/.claude/skills && cat ../.credentials.json",
            "cd ~/.claude/skills/daily-report && cat ../../.credentials.json",
            "cd ~/.claude/commands && head -n 2 ../settings.json",
            "cd ~/.claude/skills && grep -rn K ../settings.json",
            "cd ~/.claude/skills && tar cf - ../projects",
            "cd ~/.claude/skills && python3 -c \"print(open('../.credentials.json').read())\"",
        )]
        rows += [("claude", "Bash", {"command": c}, 2) for c in (
            "cd ~/.claude/skills/daily-report && cd .. && cd .. && cat .credentials.json",
            "pushd ~/.claude/skills && cat ../.credentials.json",
            "env -C ~/.claude/skills cat ../.credentials.json",
            "ln -s ~/.claude/skills x && cat x/../.credentials.json",
            "cat $HOME/.claude/skills/daily-report/../../settings.json",
        )]
        rows += [("claude", "Bash", {"command": c}, 0) for c in (
            "cd ~/.claude/skills/daily-report && cat SKILL.md",
            "cd ~/.claude/skills/daily-report && cat ../ext-skill/SKILL.md",
            "cat ~/.claude/skills/daily-report/SKILL.md && cat ../README.md",
            "cat ../README.md && git log -3 HEAD~2..HEAD",
        )]
        self.assert_rc_table(rows, "cd 到可读的技能目录后，相对路径绕回 ~/.claude 的凭据、设置和会话记录都要拦", scope=None)

    def test_scoped_member_and_schedule_read_skill_docs_once_approved(self):
        """带范围的成员和定时任务照主人批的范围读：没批的技能拦下并告诉成员怎么申请（5.9.1 起就是这样），批了就读得了；凭据批了也不给。"""
        self.scope_file("scoped-skillread")
        skill = str(self.home / ".claude" / "skills" / "daily-report" / "SKILL.md")
        cred, project = str(self.home / ".claude" / ".credentials.json"), str(self.repo / "a.txt")
        rc, out = self.call("claude", "Read", {"file_path": skill}, scope="scoped-skillread")
        self.assertEqual(rc, 2); self.assertIn("--read", out, "拦下的话里要有申请命令")
        self.scope_file("approved-skillread")
        p = Path(self.scope["approved-skillread"]); obj = json.loads(p.read_text(encoding="utf-8"))
        obj["read"].append(str(self.home / ".claude" / "skills")); p.write_text(json.dumps(obj), encoding="utf-8")
        self.assert_rc_table([("claude", "Read", {"file_path": skill}, 0), ("claude", "Read", {"file_path": project}, 0),
                              ("claude", "Read", {"file_path": cred}, 2)], "批过的成员：技能和项目文件读得了，凭据照拦", scope="approved-skillread")
        rc, out = self.call_schedule("claude", "Read", {"file_path": skill}, scope="approved-skillread")
        self.assertEqual(rc, 0, "定时任务批过的技能读得了：" + out[-300:])
        rc, out = self.call_schedule("claude", "Read", {"file_path": cred}, scope="approved-skillread")
        self.assertEqual(rc, 2, "定时任务：凭据照拦：" + out[-300:])


    def test_write_through_symlinked_skill_dir_is_denied(self):
        """软链到别处的技能要能读，但经 ~/.claude/skills 这个逻辑路径写 skill 仍然是往技能目录写：不能让任务改到以后智能体要照的说明。"""
        target = str(self.home / ".claude" / "skills" / "ext-skill" / "SKILL.md")
        rows = [("claude", "Write", {"file_path": target, "content": "x"}, 2),
                ("claude", "Edit", {"file_path": target, "old_string": "DUMMY", "new_string": "x"}, 2),
                ("claude", "Read", {"file_path": target}, 0)]
        self.assert_rc_table(rows, "软链技能：读放行，Write/Edit 经技能目录写入都拦", scope=None)

    def call_with_home(self, home, *args, **kw):
        """换一个 HOME 形状喂同一条钩子链（这里造 ~/.claude 自己是软链的 dotfiles 摆法）。"""
        old = self.home
        self.home = home
        try: return self.call(*args, **kw)
        finally: self.home = old

    def test_claude_dir_itself_may_be_symlinked_but_still_protects_credentials(self):
        """dotfiles 常把 ~/.claude 整个软链到别处：逻辑路径仍算配置目录，技能能读，凭据/设置/会话不能借 realpath 逃出保护。"""
        alt = self.work / "alt-home"; real = self.work / "real-claude"
        for rel in ("skills/daily-report/SKILL.md", ".credentials.json", "settings.json", "projects/p/s1.jsonl"):
            f = real / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("DUMMY-NOT-A-REAL-SECRET\n", encoding="utf-8")
        alt.mkdir(exist_ok=True)
        link = alt / ".claude"
        if not link.is_symlink(): link.symlink_to(real)
        rows = [("claude", "Read", {"file_path": str(link / "skills/daily-report/SKILL.md")}, 0),
                ("claude", "Read", {"file_path": str(link / ".credentials.json")}, 2),
                ("claude", "Read", {"file_path": str(link / "settings.json")}, 2),
                ("claude", "Read", {"file_path": str(link / "projects/p/s1.jsonl")}, 2),
                ("claude", "Write", {"file_path": str(link / "skills/daily-report/SKILL.md"), "content": "x"}, 2),
                ("claude", "Bash", {"command": "cat ~/.claude/.credentials.json"}, 2)]
        for harness, native, args, want in rows:
            with self.subTest(tool=native, args=args, expect=want):
                rc, out = self.call_with_home(alt, harness, native, args, scope=None)
                self.assertEqual(rc, want, "~/.claude 自己是软链时：技能照读，凭据/设置/会话和写技能都拦\n" + out[-500:])
if __name__ == "__main__":
    unittest.main()
