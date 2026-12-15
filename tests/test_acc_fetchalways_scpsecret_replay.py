"""验收回放：scp 写法里误带 user:pass@ 时，冒号后的串不能进权限卡片或 git 参数。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 git 替身只记录参数，不碰网络
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：密码和令牌不进 git 参数、不进回执；
        scp 写法本身没有密码字段，用户手滑写成 user:pass@host:path 时也要拒绝或剥掉，不能照写照传。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysScpSecretReplayTest(FetchAlwaysBase):
    """git:pass-SECRET@github.com:other/lib.git 不是能带上秘密的合法 scp 地址；服务不能把这个串交给 git 或发给主人。"""

    def test_colon_secret_in_scp_style_user_part_is_not_leaked(self):
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if '@' in a or '://' in a: log.write(a + '\n')
if any('@' in a or '://' in a for a in sys.argv[1:]):
    print('test mirror refuses network-shaped input', file=sys.stderr)
    sys.exit(128)
os.execv(REAL, [REAL] + sys.argv[1:])
''', encoding='utf-8')
        self.fake_git.chmod(0o755)
        secret = 'pass-SECRET-scp'
        task = self.e.task(owner=False)
        self.task_fetch(task, f'git:{secret}@github.com:other/lib.git')
        ask = self.asks()[-1]
        body = ask['question']['title'] + '\n' + '\n'.join(ask['question']['body'])
        self.assertNotIn(secret, body, '权限卡片不能把冒号后的串发给主人')
        self.click(ask, '允许一次')
        log = (self.mirror_root / 'git-urls.log').read_text(encoding='utf-8') if (self.mirror_root / 'git-urls.log').exists() else ''
        self.assertNotIn(secret, log, '交给 git 的参数不能带冒号后的串')


if __name__ == '__main__':
    unittest.main()
