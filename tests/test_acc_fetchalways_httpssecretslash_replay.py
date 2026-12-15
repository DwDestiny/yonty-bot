"""验收回放：https 手滑密码里带斜杠时，密码也不能进权限卡片、记录或 git 参数。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 git 替身只记录参数，不碰网络
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：成员把密码粘贴进仓库地址时，秘密字符不由服务选择；
        带斜杠这类合法可能出现的秘密字符也一样要剥掉，剥不了就整条拒掉。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysHttpsSlashSecretReplayTest(FetchAlwaysBase):
    """https://user:pass/SECRET@github.com/... 里的斜杠密码不能照写进卡片或交给 git。"""

    def test_slash_secret_in_https_style_user_part_is_not_leaked(self):
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if '@' in a or '://' in a or ':' in a: log.write(a + '\n')
if any('@' in a or '://' in a for a in sys.argv[1:]):
    print('test mirror refuses network-shaped input', file=sys.stderr)
    sys.exit(128)
os.execv(REAL, [REAL] + sys.argv[1:])
''', encoding='utf-8')
        self.fake_git.chmod(0o755)
        secret = 'pass/SECRET-https'
        task = self.e.task(owner=False)
        out = self.task_fetch(task, f'https://user:{secret}@github.com/other/lib.git')
        self.assertNotIn(secret, str(out), '给任务的回执不能带冒号后的串')
        if self.asks():
            ask = self.asks()[-1]
            body = ask['question']['title'] + '\n' + '\n'.join(ask['question']['body'])
            self.assertNotIn(secret, body, '权限卡片不能把冒号后的串发给主人')
            state = (self.e.inst / 'state' / 'perms.json').read_text(encoding='utf-8')
            self.assertNotIn(secret, state, '权限状态不能记下冒号后的串')
            self.click(ask, '允许一次')
        log = (self.mirror_root / 'git-urls.log').read_text(encoding='utf-8') if (self.mirror_root / 'git-urls.log').exists() else ''
        self.assertNotIn(secret, log, '交给 git 的参数不能带冒号后的串')


if __name__ == '__main__':
    unittest.main()
