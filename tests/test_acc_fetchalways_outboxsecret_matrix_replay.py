"""验收回放：三种地址写法、五类密码字符都不能留在任务发件箱记录里。

Input:  test_fetchrepo 的本地镜像、bases.Box 的真沙箱发件箱链路；不联网、不调真智能体
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：https、ssh://、scp 三种写法里手滑带出的密码，
        含 / ? # @ : 时都只能剥掉或整条拒绝；outbox.jsonl 是服务保存的命令记录，不能留下密码原文。
"""
import shlex
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bases import Box  # noqa: E402
from test_fetchrepo import MirrorMixin  # noqa: E402


class FetchAlwaysOutboxSecretMatrixReplayTest(Box, MirrorMixin):
    """密码字符矩阵：服务可以拒绝手滑地址，但发件箱这条服务记录从一开始就不能原样收进秘密。"""

    def setUp(self):
        super().setUp()
        self.setup_mirror()

    def test_password_chars_across_https_ssh_and_scp_do_not_stay_in_the_outbox_record(self):
        chars = (('slash', '/'), ('query', '?'), ('hash', '#'), ('at', '@'), ('colon', ':'))
        cases = []
        for form in ('https', 'ssh', 'scp'):
            for label, ch in chars:
                secret = 'pass{0}SECRET-{1}-{2}'.format(ch, form, label)
                if form == 'https':
                    url = 'https://user:{0}@github.com/other/lib.git'.format(secret)
                elif form == 'ssh':
                    url = 'ssh://git:{0}@github.com/other/lib.git'.format(secret)
                else:
                    url = 'git:{0}@github.com:other/lib.git'.format(secret)
                cases.append(('{0}-{1}'.format(form, label), secret, url))
        self.serve()
        for key, _secret, url in cases:
            r = self.box(self.tp('fetch', shlex.quote(url)), timeout=30)
            self.assertIn(r.returncode, (0, 1), key + ': ' + r.stdout[-300:] + r.stderr[-300:])
        outbox = self.d / 'outbox.jsonl'
        blob = outbox.read_text(encoding='utf-8') if outbox.exists() else ''
        leaked = [key for key, secret, _url in cases if secret in blob]
        self.assertEqual(leaked, [], '任务发件箱服务记录里不能留手滑密码原文')


if __name__ == '__main__':
    unittest.main()
