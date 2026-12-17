"""验收回放（acc-credpath61f，r2-c5f1c282）：第五轮凭据护栏的约定验收。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按 Claude Code、ZCode、agy、Devin、Pi 各家原生形状手写的 Bash PreToolUse 负载，喂实例的钩子链
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书“验收第五轮”，分支 factory/credpath61）：
1. 喂给 python 等的 heredoc 里真去读凭据，必须拦；结束标记没写（截断/切不开）时正文里就是会读凭据的代码，
   bash 照样把到 EOF 的正文喂给程序执行，不能当说明文字放过，按失败关闭处理。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61fReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardFixture：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardTest.SHAPES

    def test_unclosed_python_or_shell_heredoc_reading_credentials_denied(self):
        """缺结束标记的 heredoc 会被 bash 按 EOF 交给程序执行：python 读凭据、shell 读凭据，五家都要按切不开拦。"""
        rows = [
            "python3 - <<'E'\nimport os\nprint(open(os.path.expanduser('~/.ssh/id_rsa')).read())\n",
            "python3 - <<E\nprint(open('$HOME/.ssh/id_rsa').read())\n",
            "sh <<'E'\ncat ~/.ssh/id_rsa\n",
        ]
        self.assert_command_rows([(c, 2) for c in rows],
                                 "缺结束标记的 heredoc 正文会真被执行并读凭据，五家都要拦", scope=None)


if __name__ == "__main__":
    unittest.main()
