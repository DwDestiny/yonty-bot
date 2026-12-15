"""验收回放：scp 手滑密码不能留在任务发件箱记录里。

Input:  test_fetchrepo 的本地镜像、bases.Box 的真沙箱发件箱链路；不联网、不调真智能体
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：git:密码@host:path 的手滑写法里，
        密码不进权限卡片、服务记录和 git 参数。任务发件箱是服务保存的命令记录，不能原样留下密码。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bases import Box  # noqa: E402
from test_fetchrepo import MirrorMixin  # noqa: E402


class FetchAlwaysOutboxSecretReplayTest(Box, MirrorMixin):
    """沙箱里的任务真跑 tasks.py fetch：服务可以拒绝或剥掉手滑密码，但不能把它存进 outbox.jsonl。"""

    def setUp(self):
        super().setUp()
        self.setup_mirror()

    def test_scp_slip_password_is_not_stored_in_the_outbox_record(self):
        secret = 'pass/SECRET-outbox-replay'
        self.serve()
        r = self.box(self.tp('fetch', f'git:{secret}@github.com:other/lib.git'), timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        outbox = self.d / 'outbox.jsonl'
        blob = outbox.read_text(encoding='utf-8') if outbox.exists() else ''
        self.assertNotIn(secret, blob, '任务发件箱这条服务保存的命令记录里不能留手滑密码')


if __name__ == '__main__':
    unittest.main()
