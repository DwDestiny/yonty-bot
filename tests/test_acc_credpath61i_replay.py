"""验收回放（acc-credpath61，r8）：还有读凭据的 sed 脚本写法主线拦、新版放。

Input:  tests/test_scope_guard.py 的临时实例（假配置、不连 IM、不起任何智能体），临时 HOME 里的假凭据；
        按五家原生形状手写的 Bash PretoolUse 负载；临时 HOME 里真执行命令核对假密钥确实被打出来
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条问题

约定（任务书 credpath61 第八轮）：
1. 真读出凭据的命令，主线（origin/main）拦、新版不能放：sed 的 r/e 命令用 shell 变量拼出的凭据路径、
   sed 的 e 命令执行 shell 读凭据，真执行都会把假密钥打到标准输出，新版漏放。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_scope_guard as SG  # noqa: E402


class CredPath61iReplay(SG.CredentialGuardFixture):
    """夹具沿用 CredentialGuardFixture：临时实例、五家钩子入口、临时 HOME 里的假凭据。"""

    SHAPES = SG.CredentialGuardFixture.SHAPES

    def test_sed_script_reading_credentials_denied(self):
        """sed 脚本用变量拼凭据路径、或 e 命令执行 cat 读凭据：真执行打出假密钥，主线拦、新版也要拦。"""
        cmds = [
            'f=~/.ssh/id_rsa; sed -n "1r $f" a.txt',
            'd=~/.ssh; sed -n "1r $d/id_rsa" a.txt',
            "sed -n 'e cat ~/.ssh/id_rsa' a.txt",
            "sed -n '1e cat ~/.ssh/id_rsa' a.txt",
        ]
        for harness, native, key in self.SHAPES:
            with self.subTest(harness=harness):
                self.assert_rc_table([(harness, native, {key: c}, 2) for c in cmds],
                                     harness + "：sed 脚本读凭据要拦（主线也拦、真执行读出假密钥）", scope=None)


if __name__ == "__main__":
    unittest.main()
