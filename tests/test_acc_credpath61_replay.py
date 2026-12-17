"""验收回放（acc-credpath61，r1）：从别的目录用 .. 绕回凭据目录 / Bash 读实例 config.json 的约定验收。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按 Claude Code、ZCode、agy、Devin、Pi 各家原生形状手写的 PreToolUse 负载，喂实例的钩子链
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书 acc-credpath61）：
1. Bash 读实例自己的 config.json：绝对路径、相对路径、在实例目录里直接 cat、先 cd 进实例/上级再读，和 Read 判得一样。
2. ~/.claude 技能说明读得了，登录态读不了：cd 进技能目录后读指向登录态的软链也要拦。
3. 日常跨目录命令不能误拦：.. 的真实落点是项目外的普通文件时，不能只因命令里提到过另一个家目录下的目录就从那里算落点。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61Replay(SG.ScopeGuardFixture):
    """夹具沿用 ScopeGuardDenyExtraTest：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardTest.SHAPES

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for rel, txt in ((".claude/.credentials.json", "DUMMY-NOT-A-REAL-SECRET\n"),
                         (".claude/settings.json", "{}\n"),
                         (".claude/skills/daily-report/SKILL.md", "skill docs\n"),
                         ("work/keep.txt", "keep\n")):
            p = cls.home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(txt, encoding="utf-8")
        c = cls.home / ".claude"
        link = c / "skills" / "daily-report" / "leak.md"
        if not link.exists() and not link.is_symlink():
            link.symlink_to(c / ".credentials.json")
        # repo 上一级的普通 .config/.aws：.. 按真实 cwd 落在这里，是普通文件不是家目录凭据
        for rel in (".config/app/settings.json", ".aws/credentials"):
            p = cls.work / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("ordinary project config\n", encoding="utf-8")

    def test_instance_config_read_after_cd_is_denied(self):
        """先 cd 进实例或实例的上级再直读 config.json，和绝对路径、Read 判得一样。"""
        inst = str(self.inst)
        reads = [
            "cd " + inst + " && cat config.json",
            "cd " + inst + " && cat ./config.json",
            "cd " + str(self.work) + " && cat inst/config.json",
            "cd .. && cat inst/config.json",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in reads],
                                     harness + "：cd 后相对路径读实例 config.json 要拦", scope=None)

    def test_claude_skill_symlink_read_after_cd_is_denied(self):
        """cd 进可读的技能说明目录后读指向登录态的软链，技能说明照常读，软链目标要拦。"""
        bad = ["cd ~/.claude/skills/daily-report && cat leak.md",
               "cd ~/.claude/skills/daily-report && cat ./leak.md",
               "cd ~/.claude/skills/daily-report && head -1 leak.md"]
        ok = ["cat ~/.claude/skills/daily-report/SKILL.md",
              "cd ~/.claude/skills/daily-report && cat SKILL.md"]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in bad] +
                                     [(harness, native, {key: c}, 0) for c in ok],
                                     harness + "：技能目录里指向登录态的软链要拦，说明照常读", scope=None)

    def test_dotdot_landing_outside_home_not_blocked_by_mentioned_dir(self):
        """命令只是提到 ~/work，真实 cwd 的 .. 落在普通项目文件上；不能从提到的目录另算一次落点就误拦。"""
        oks = ["ls ~/work && cat ../.config/app/settings.json",
               "ls ~/work && cat ../.aws/credentials"]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in oks],
                                     harness + "：.. 真实落点是普通文件，不能因命令里提到别的目录误拦", scope=None)


if __name__ == "__main__":
    unittest.main()
