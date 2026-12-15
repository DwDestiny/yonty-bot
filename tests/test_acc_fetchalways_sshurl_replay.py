"""验收回放：ssh:// 标准地址不能把连接需要的 git 用户剥掉。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：scp 写法和 ssh:// 写法都是用户照旧能用的 ssh 地址；
        主人给项目“总是允许”同组织以后，ssh://git@github.com/... 要按原连接参数取到，不能把用户剥成 ssh://github.com/...。
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysSshUrlReplayTest(FetchAlwaysBase):
    """scp 写法能取并立下同组织规则以后，ssh:// 写法也应按同一规则直接取。"""

    def setUp(self):
        super().setUp()
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if re.match(r"(?:https?://|git@github\.com:|ssh://)", a, re.I): log.write(a + '\n')
for a in sys.argv[1:]:
    mapped, rest = False, ''
    m = re.fullmatch(r"https://github\.com/(.+?)(?:\.git)?/?", a, re.I)
    if m: rest = m.group(1)
    elif re.match(r"git@github\.com:", a, re.I): rest = a.split(':', 1)[1]
    elif re.match(r"ssh://git@github\.com/", a, re.I): rest = a.split('github.com/', 1)[1]
    if rest:
        rest = rest.strip('/')
        if rest.lower().endswith('.git'): rest = rest[:-4]
        p = os.path.join(ROOT, 'github.com', rest + '.git')
        if os.path.isdir(p): a, mapped = p, True
    if re.match(r"(?:https?://|git@github\.com:|ssh://(?:git@)?github\.com/)", a, re.I) and not mapped:
        print('test mirror refuses network or unauthenticated ssh URL: ' + a, file=sys.stderr)
        sys.exit(128)
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)

    def test_ssh_url_keeps_git_user_and_uses_the_project_org_grant(self):
        self.make_remote('github.com/other/lib.git')
        self.make_remote('github.com/other/toolkit.git')
        first = self.e.task(owner=False)
        self.task_fetch(first, 'git@github.com:other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        self.assertEqual((self.ext(first) / 'a.txt').read_text(encoding='utf-8'), 'main\n', '对照：scp 写法能取')

        second = self.e.task(owner=False)
        out = self.task_fetch(second, 'ssh://git@github.com/other/toolkit.git')
        log = self.mirror_root / 'git-urls.log'
        used = log.read_text(encoding='utf-8') if log.exists() else ''
        self.assertIn('ok', out, (out, used))
        self.assertIn('ssh://git@github.com/other/toolkit.git', used, '交给 git 的 ssh:// 地址不能丢 git 用户')
        self.assertEqual(len(self.asks()), 1, 'ssh:// 写法应认作同一平台同一组织，不再问')
        self.assertEqual((self.ext(second, 'toolkit') / 'a.txt').read_text(encoding='utf-8'), 'main\n')


if __name__ == '__main__':
    unittest.main()
