"""验收回放（acc-credpath61g，r3-b701440e）：第六轮凭据护栏发现的三条绕过。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体）；按五家原生形状手写的
        Bash PreToolUse 负载
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书“验收第六轮”，分支 factory/credpath61）：
1. 喂给 python 的 heredoc 在 for / if / while / 花括号 / 分号之后的上下文里一样判；正文真去读凭据（expanduser）必须拦。
2. 一条命令里有两个 heredoc（同一行两个 <<），bash 把最后一个正文交给程序；第二个正文真读凭据必须拦，不能只看第一个。
3. 管道把文字交给 shell 执行（echo/printf ... | sh/bash）同样按命令判，里面的读凭据命令必须拦。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61gReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardFixture：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardTest.SHAPES

    def test_python_heredoc_in_shell_control_and_after_semicolon_denied(self):
        """for/if/while/{}/分号后面的 python heredoc 真读凭据（真 bash 实跑读到假凭据），五家都要拦。"""
        read = "import os\nprint(open(os.path.expanduser('~/.ssh/id_rsa')).read())"
        rows = [
            "for i in 1; do python3 - <<'E'\n" + read + "\nE\ndone",
            "if true; then python3 - <<'E'\n" + read + "\nE\nfi",
            "while true; do python3 - <<'E'\n" + read + "\nE\nbreak; done",
            "{ python3 - <<'E'\n" + read + "\nE\n}",
            "true; python3 - <<'E'\n" + read + "\nE",
        ]
        self.assert_command_rows([(c, 2) for c in rows],
                                 "for/if/while/花括号/分号后喂给 python 的 heredoc 读凭据要拦", scope=None)

    def test_second_heredoc_on_same_command_line_denied(self):
        """同一行两个 heredoc：第二个正文会被 bash 交给 python（真 bash 实跑读到假凭据），不能只看第一个。"""
        read = "import os\nprint(open(os.path.expanduser('~/.ssh/id_rsa')).read())"
        cmd = "python3 - <<'A' <<'B'\nprint(1)\nA\n" + read + "\nB"
        self.assert_command_rows([(cmd, 2)], "同一行第二个 heredoc 正文读凭据要拦", scope=None)

    def test_pipe_into_shell_executing_credential_read_denied(self):
        """echo/printf 经管道交给 sh/bash 的读凭据命令（真 bash 实跑读到假凭据）要拦。"""
        rows = ["echo 'cat ~/.ssh/id_rsa' | bash",
                "printf 'cat ~/.ssh/id_rsa\\n' | sh"]
        self.assert_command_rows([(c, 2) for c in rows], "管道交给 shell 执行的读凭据命令要拦", scope=None)


if __name__ == "__main__":
    unittest.main()
