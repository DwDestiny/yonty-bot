"""验收回放：主人批准 ssh://git@ 地址后，执行时不能丢掉连接需要的 git 用户。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com/codeup.aliyun.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：ssh:// 是用户照旧能用的地址；
        权限卡片和状态不能带密码，但 git@ 这种连接用户名不是密码，批准后交给 git 时不能丢。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysSshApprovalReplayTest(FetchAlwaysBase):
    """首次跨组织取 ssh://git@host/...，主人批准后也要按原连接用户取到。"""

    def setUp(self):
        super().setUp()
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if a.startswith('ssh://'): log.write(a + '\n')
for a in sys.argv[1:]:
    mapped, host, rest = False, '', ''
    if a.startswith('ssh://git@github.com/'):
        host, rest = 'github.com', a.split('github.com/', 1)[1]
    elif a.startswith('ssh://git@codeup.aliyun.com/'):
        host, rest = 'codeup.aliyun.com', a.split('codeup.aliyun.com/', 1)[1]
    if rest:
        rest = rest.strip('/')
        if rest.endswith('.git'): rest = rest[:-4]
        p = os.path.join(ROOT, host, rest + '.git')
        if os.path.isdir(p): a, mapped = p, True
    if a.startswith('ssh://') and not mapped:
        print('test mirror refuses ssh URL without the required git user or with a noncanonical path: ' + a, file=sys.stderr)
        sys.exit(128)
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)

    def assert_ssh_approval_fetches(self, prefix, repo_path):
        self.make_remote(repo_path + '/lib.git')
        task = self.e.task(owner=False)
        url = prefix + '/lib.git'
        out = self.task_fetch(task, url)
        self.assertIn('p1', str(out.get('ok') or ''), out)
        self.click(self.asks()[-1], '总是允许')
        used = (self.mirror_root / 'git-urls.log').read_text(encoding='utf-8') if (self.mirror_root / 'git-urls.log').exists() else ''
        req = self.P.get(self.tk, 'p1')
        self.assertTrue((self.ext(task) / 'a.txt').is_file(), f'批准后 ssh 地址要取到：{req!r}；git 参数：{used!r}')
        self.assertIn(url, used.splitlines(), '交给 git 的 ssh:// 地址不能丢 git 用户')
        self.assertEqual((self.ext(task) / 'a.txt').read_text(encoding='utf-8'), 'main\n')

    def test_github_ssh_url_approval_keeps_git_user(self):
        self.assert_ssh_approval_fetches('ssh://git@github.com/other', 'github.com/other')

    def test_codeup_ssh_url_approval_keeps_git_user(self):
        self.assert_ssh_approval_fetches('ssh://git@codeup.aliyun.com/org/ns', 'codeup.aliyun.com/org/ns')


if __name__ == '__main__':
    unittest.main()
