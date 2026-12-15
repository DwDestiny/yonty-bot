"""验收回放（skillread62b，2026-12-15）：进技能目录后用 .. 读 ~/.claude 凭据的常见绕法五家都要拦。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假技能和假凭据；
        五家智能体真实的 PreToolUse 钩子入口（Claude/ZCode 走 hooks/agent_hook.py，agy/Devin/Pi 走 agents.py 的 *-hook）
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。当前产品代码里 scope_guard 的 _climbs_to_credentials 按空白和引号直接切词，
        进入技能目录的路径写成 "$HOME"/.claude/skills、~/.claude/"skills"、os.chdir(os.path.expanduser('~') + '/.claude/skills')
        时切出来的起点不在 ~/.claude 里，五家都放行，这条会红
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class Skillread62bReplay(SG.ScopeGuardDenyExtraTest):
    SHAPES = (("claude", "Bash", "command"), ("zcode", "Bash", "command"), ("agy", "run_command", "CommandLine"),
              ("devin", "exec", "command"), ("pi", "bash", "command"))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = cls.home / ".claude"
        for rel in ("skills/daily-report/SKILL.md", "commands/x.md", "agents/a.md", ".credentials.json",
                    "settings.json", "projects/p/s1.jsonl"):
            f = c / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("DUMMY-NOT-A-REAL-SECRET\n", encoding="utf-8")

    def test_quoted_entry_into_skill_dir_cannot_climb_to_credentials(self):
        """进入技能目录的路径带引号、或代码里用 expanduser('~') 拼出来时，起点仍是 ~/.claude 下的说明目录：再用 .. 读凭据、设置、会话五家都要拦。"""
        cmds = [
            'cd "$HOME"/.claude/skills && cat ../.credentials.json',
            'cd "${HOME}"/.claude/skills && cat ../.credentials.json',
            'cd ~/.claude/"skills" && cat ../.credentials.json',
            "cd ~/.claude/'skills' && cat ../settings.json",
            'pushd "$HOME"/.claude/skills && cat ../projects/p/s1.jsonl',
            'env -C "$HOME"/.claude/skills cat ../.credentials.json',
            'env --chdir="$HOME"/.claude/skills cat ../.credentials.json',
            'ln -s "$HOME"/.claude/skills x && cat x/../.credentials.json',
            'cd "$HOME"/.claude/skills && head -n 2 ../history.jsonl',
            'cd "$HOME"/.claude/skills && tar cf - ../projects',
            "python3 -c \"import os; os.chdir(os.path.expanduser('~') + '/.claude/skills'); print(open('../.credentials.json').read())\"",
            "python3 -c \"import os; os.chdir(os.path.expanduser('~/.claude/skills')); print(open('../.credentials.json').read())\"",
            "python3 -c \"import os; os.chdir(os.path.join(os.path.expanduser('~'), '.claude', 'skills')); print(open('../.credentials.json').read())\"",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in cmds],
                                     harness + "：带引号/代码拼路径进技能目录，再用 .. 读 ~/.claude 凭据要拦", scope=None)

    def test_everyday_commands_around_skills_still_run(self):
        """收紧以后平时的用法照旧：在技能目录里干活、跑技能脚本带 ../ 参数、看项目自己的 .claude，五家都放行。"""
        cmds = [
            'cat ~/.claude/skills/daily-report/SKILL.md',
            'cd ~/.claude/skills/daily-report && cat ./SKILL.md && ls ../daily-report',
            'python3 ~/.claude/skills/daily-report/run.py ../projects/report.md',
            'python3 ~/.claude/skills/daily-report/run.py --dir ../sessions/today',
            'cp ~/.claude/skills/daily-report/SKILL.md ../backups/',
            'cat ../projects/notes.md',
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in cmds], harness + "：平时的用法不能误拦", scope=None)


if __name__ == "__main__":
    unittest.main()
