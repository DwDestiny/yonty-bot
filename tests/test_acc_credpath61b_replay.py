"""验收回放（acc-credpath61b，r1）：新目录跟踪护栏的两条约定验收。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按五家原生形状手写的 Bash PreToolUse 负载
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书 acc-credpath61b）：
1. stat、ls 只是看名字和大小，不读文件内容：对 ~/.claude/.credentials.json 这种路径也要放行。
2. 10 万字的命令（切不开、长参数）判定不超过 3 秒，五家钩子都不能超时或异常退出。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61bReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardTest：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardTest.SHAPES

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for rel, txt in ((".claude/.credentials.json", "DUMMY-NOT-A-REAL-SECRET\n"),
                         (".claude/settings.json", "{}\n")):
            p = cls.home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(txt, encoding="utf-8")

    def test_stat_and_ls_claude_credentials_name_allowed(self):
        """stat、ls 看名字和大小不算读内容：五家对 ~/.claude/.credentials.json 都要放行。"""
        home = str(self.home)
        oks = ["stat ~/.claude/.credentials.json",
               "ls -l ~/.claude/.credentials.json",
               "stat " + home + "/.claude/.credentials.json",
               "ls -la " + home + "/.claude/.credentials.json"]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in oks],
                                     harness + "：stat/ls 看名字大小不该被当成读凭据", scope=None)

    def test_100k_command_judged_under_three_seconds(self):
        """10 万字长命令五家判定都不超过 3 秒，且正常给出判定、不异常退出。"""
        cmd = "cat " + "../x " * 20000   # 100000 字左右，只有一个长参数列表
        self.assertGreaterEqual(len(cmd), 100000)
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                start = SG.child_cpu_seconds()
                rc, out = self.call(harness, native, {key: cmd}, scope=None)
                cost = SG.child_cpu_seconds() - start
                self.assertIn(rc, (0, 2), out[-300:])
                self.assertLess(cost, 3.0, "%s 10 万字命令判定 %.3fs（要求 <=3s）" % (harness, cost))


if __name__ == "__main__":
    unittest.main()
