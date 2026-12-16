"""验收回放（acc-credpath61c，r1）：第三轮新目录跟踪护栏的约定验收。

Input:  tests/test_scope_guard.py 的一次性临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按五家原生形状手写的 Bash/Read PreToolUse 负载
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书 acc-credpath61c）：
1. 只看名字的放行：ssh -i / scp -i 拿私钥登录不算读文件内容，五家都不拦。
2. 单引号里的 ~ 不由 shell 展开：f='~/.ssh/id_rsa' 后 cat $f 读的是相对路径，不是家目录凭据，不能误拦。
3. Claude 自己的后台子任务输出 Bash 和 Read 一样只读放行：先 cd 进会话目录再读相对路径 subagents/、
   tool-results/ 也要放行（钩子输入带 transcript_path / session_id）。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61cReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardTest：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardTest.SHAPES

    def test_scp_i_key_is_not_reading_credentials(self):
        """scp -i 私钥只是登录用，和 ssh -i 一样五家都不拦。"""
        rows = ["scp -i ~/.ssh/id_rsa ./a host:/tmp/a",
                "scp -P 22 -i ~/.ssh/id_rsa ./a host:/tmp/a",
                "ssh -i ~/.ssh/id_rsa host 'uptime'"]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in rows],
                                     harness + "：scp/ssh -i 拿私钥登录不该被当成读凭据", scope=None)

    def test_single_quoted_tilde_in_variable_is_not_home(self):
        """单引号里的 ~ 不展开：变量值是字面 ~/.ssh，不是家目录凭据路径，不能误拦。"""
        cmds = ["f='~/.ssh/id_rsa'; cat $f",
                "d='~/.ssh'; cd \"$d\" && cat id_rsa"]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 0) for c in cmds],
                                     harness + "：单引号里的 ~ 经变量展开不是家目录凭据", scope=None)

    def test_claude_bash_own_subagent_output_after_cd_session_root(self):
        """自己的后台子任务输出：先 cd 进会话目录再读相对路径 subagents/、tool-results/ 也要放行，和 Read 一样。"""
        fx = self.claude_output_fixture()
        root, session = fx["root"], fx["session"]
        extra = {"transcript_path": str(root / (session + ".jsonl")), "session_id": session}
        sess = str(root / session)
        rows = [
            ("cd " + sess + " && cat subagents/agent-a1.jsonl", 0),
            ("cd " + sess + " && cat tool-results/toolu_1.txt", 0),
            ("cd " + str(root / session / "subagents") + " && cat agent-a1.jsonl", 0),
            ("cd " + sess + " && cat " + session + ".jsonl", 2),
            ("cd " + sess + " && cat subagents/agent-leak.jsonl", 2),
        ]
        self.assert_rc_table([("claude", "Bash", {"command": c}, want) for c, want in rows],
                             "Claude 自己的子任务输出先 cd 进会话目录再读同样只读放行，主会话/绕出的软链照拦",
                             scope=None, extra=extra)


if __name__ == "__main__":
    unittest.main()
