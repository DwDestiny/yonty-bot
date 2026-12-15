"""acc-agyhang 验收回放：公开仓库发帖隐私拦截的刻意编码样本。

主幕僚 2026-12-15 改裁定：上一轮“刻意编码放行”作废，改成“看不清正文就不放”——只认字面文字、定界符加引号的 heredoc、
这条命令开始前就在的正文文件，其余一律拒、不去猜。base64、拆变量拼接这几条看不清正文，断言拒；同一个正文用明文写时照样拦，在 test_public_post_guard 里测。
bash -c、eval 包着整条 gh 的不追，文档写明。

Input:  test_accept_flow 的临时实例；git_guard 钩子边界
Output: unittest 结果
Pos:    验收人补写的回放样本，断言按主幕僚改后的裁定改成拒；边界说明见 docs/boundary.md
"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from test_public_post_guard import CLEAN, COLLEAGUE, OWNER, GROUP  # noqa: E402

B64 = '5pKs5LiA5LqM'   # “钱一二”的 base64；命令原文不出现真名


class PublicPostBypassReplayTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        cfg = self.e.inst / 'config.json'
        d = json.loads(cfg.read_text(encoding='utf-8'))
        d['owner_name'] = OWNER
        cfg.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        (self.e.inst / 'state').mkdir(exist_ok=True)
        (self.e.inst / 'state' / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')
        self.repo = self.e.work / 'repo'
        self.repo.mkdir(parents=True, exist_ok=True)

    def hook(self, command):
        env = self.e.clean_env(FCB_OWNER='1')
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(self.repo)})
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'git_guard.py')], input=inp, capture_output=True, text=True,
                              env=env, cwd=str(self.repo), timeout=30)

    def assert_denied(self, command):
        r = self.hook(command)
        self.assertEqual(r.returncode, 2, (command, r.stderr))
        self.assertIn('私人信息', r.stderr, r.stderr)

    def test_base64_command_substitution_is_denied(self):
        self.assert_denied('gh issue create -R acme/widgets --title t --body "$(printf %s ' + B64 + ' | base64 -d)"')

    def test_split_shell_variables_are_denied(self):
        self.assert_denied('X=钱一; Y=二; gh issue create -R acme/widgets --title t --body "$X$Y"')

    def test_base64_body_file_is_denied(self):
        body = str(self.e.work / 'generated-body.md')
        self.assert_denied('printf %s ' + B64 + ' | base64 -d > ' + body + '; gh pr create -R acme/widgets --title t --body-file ' + body)

    def test_gh_api_base64_stdin_is_denied(self):
        self.assert_denied('printf %s ' + B64 + ' | base64 -d | gh api repos/acme/widgets/issues -X POST -f title=t --input -')


if __name__ == '__main__':
    unittest.main()
