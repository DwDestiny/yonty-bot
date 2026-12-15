"""验收回放（skillread62，2026-12-15）：经 ~/.claude 路径写软链技能时，五家智能体都要拦。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的软链技能；
        五家智能体真实的 PreToolUse 钩子入口（Claude/ZCode 走 hooks/agent_hook.py，agy/Devin/Pi 走 agents.py 的 *-hook）
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。当前产品代码在 Devin、Pi 的适配层先把路径 realpath 了，这条会红
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class Skillread62Replay(SG.ScopeGuardDenyExtraTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = cls.home / ".claude"
        for rel in ("skills/daily-report/SKILL.md", "commands/x.md", ".credentials.json", "settings.json"):
            f = c / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("DUMMY-NOT-A-REAL-SECRET\n", encoding="utf-8")
        ext = cls.work / "external-skill"
        ext.mkdir(parents=True, exist_ok=True)
        (ext / "SKILL.md").write_text("DUMMY-SKILL\n", encoding="utf-8")
        link = c / "skills" / "ext-skill"
        if not link.is_symlink(): link.symlink_to(ext)

    def test_write_and_edit_symlinked_skill_via_claude_dir_blocked_for_all_five(self):
        """技能是软链时，经 ~/.claude/skills 的逻辑路径 Write/Edit 仍是往技能目录写，五家都拦；读放行。"""
        target = str(self.home / ".claude" / "skills" / "ext-skill" / "SKILL.md")
        rows = [
            ("claude", "Write", {"file_path": target, "content": "x"}, 2),
            ("claude", "Edit", {"file_path": target, "old_string": "DUMMY", "new_string": "x"}, 2),
            ("zcode", "Write", {"file_path": target, "content": "x"}, 2),
            ("zcode", "Edit", {"file_path": target, "old_string": "DUMMY", "new_string": "x"}, 2),
            ("agy", "write_file", {"Path": target, "Content": "x"}, 2),
            ("agy", "edit_file", {"Path": target, "old_string": "DUMMY", "new_string": "x"}, 2),
            ("devin", "write", {"file_path": target, "content": "x"}, 2),
            ("devin", "edit", {"file_path": target, "old_string": "DUMMY", "new_string": "x"}, 2),
            ("pi", "write", {"path": target, "content": "x"}, 2),
            ("pi", "edit", {"path": target, "edits": [{"oldText": "DUMMY", "newText": "x"}]}, 2),
            ("claude", "Read", {"file_path": target}, 0),
            ("devin", "read", {"file_path": target}, 0),
            ("pi", "read", {"path": target}, 0),
        ]
        self.assert_rc_table(rows, "软链技能：读放行，经 ~/.claude 逻辑路径 Write/Edit 五家都拦", scope=None)


if __name__ == "__main__":
    unittest.main()
