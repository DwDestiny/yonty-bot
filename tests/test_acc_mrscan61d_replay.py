"""验收回放（r1-6c801f52 第三轮）：往公开仓库建合并请求时大正文走 --body-file - ，带上目标分支后正文被丢。

Input: 临时实例（tasks.py 与平台适配器）、假 gh（记 argv 与标准输入）、假名全是编的。
Output: unittest 结果（在当前实现上应为红：大正文带 --target 时平台收到的正文为空）。
Pos: tests/ 下的验收回放测试，只按用户能碰到的入口写：成员跑 tasks.py mr（create_mr）带 --target 和大正文。
"""
import json, os, sys, types, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_platforms as TP  # noqa: E402


class BigBodyWithTargetReplay(TP.TasksCase):
    """成员用 tasks.py mr 建合并请求：正文超过一个参数能放的大小、又带了 --target（批准文案里常带的写法）时，正文须一字不差进 gh 的标准输入。"""

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': '沈六七X'})
        self.visibility('a/b', 'PUBLIC')

    def test_big_body_with_target_reaches_gh_stdin_intact(self):
        big = '中文日志行\n' * 10900  # 65400 字符、174KB：GitHub 上限内、超过 gh 的 --body 参数上限，走 --body-file -
        calls = self.fake_run(lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout='https://github.com/a/b/pull/12\n', stderr=''))
        out = self.t.create_mr(['--title', '大正文', '--body', big, '--repo', str(self.repo), '--branch', 'bot/x-1', '--target', 'main'])
        self.assertEqual(out, 'https://github.com/a/b/pull/12')
        cmd, kw = calls[-1]
        self.assertIn('--body-file', cmd, cmd)
        self.assertEqual(kw.get('input'), big)

    def test_big_body_file_with_target_reaches_gh_stdin_intact(self):
        big = '中文日志行\n' * 10900
        f = self.root / 'big-body.md'; f.write_text(big, encoding='utf-8')
        calls = self.fake_run(lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout='https://github.com/a/b/pull/12\n', stderr=''))
        out = self.t.create_mr(['--title', '大正文', '--body-file', str(f), '--repo', str(self.repo), '--branch', 'bot/x-1', '--target', 'main'])
        self.assertEqual(out, 'https://github.com/a/b/pull/12')
        cmd, kw = calls[-1]
        self.assertIn('--body-file', cmd, cmd)
        self.assertEqual(kw.get('input'), big)


if __name__ == '__main__':
    unittest.main()
