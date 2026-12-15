"""验收回放：scp 写法的多余斜杠也要按同一组织认，并且交给 git 的是规范地址。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com/codeup.aliyun.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：多余斜杠归一后算同一个组织；
        不能授权按归一后的组织算、真正克隆却把没归一的地址交给 git。
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysScpCanonicalReplayTest(FetchAlwaysBase):
    """主人总是允许组织后，scp 地址里的双斜杠不应再问；服务必须去掉双斜杠再交给 git。"""

    def setUp(self):
        super().setUp()
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if re.match(r"(?:https?://|git@(?:github\.com|codeup\.aliyun\.com):|ssh://git@(?:github\.com|codeup\.aliyun\.com))", a): log.write(a + '\n')
for a in sys.argv[1:]:
    mapped, host, rest = False, '', ''
    m = re.fullmatch(r"https://(github\.com|codeup\.aliyun\.com)/(.+?)(?:\.git)?/?", a)
    if m: host, rest = m.group(1), m.group(2)
    elif a.startswith('git@github.com:'): host, rest = 'github.com', a.split(':', 1)[1]
    elif a.startswith('git@codeup.aliyun.com:'): host, rest = 'codeup.aliyun.com', a.split(':', 1)[1]
    elif a.startswith('ssh://git@github.com/'): host, rest = 'github.com', a.split('github.com/', 1)[1]
    elif a.startswith('ssh://git@codeup.aliyun.com/'): host, rest = 'codeup.aliyun.com', a.split('codeup.aliyun.com/', 1)[1]
    if rest:
        rest = rest.strip('/')
        if rest.endswith('.git'): rest = rest[:-4]
        #  testing mirror deliberately accepts only canonical exact paths; double slashes are not collapsed here.
        if '//' not in rest:
            p = os.path.join(ROOT, host, rest + '.git')
            if os.path.isdir(p): a, mapped = p, True
    if re.match(r"(?:https?://|git@(?:github\.com|codeup\.aliyun\.com):|ssh://git@(?:github\.com|codeup\.aliyun\.com))", a) and not mapped:
        print('test mirror accepts only canonical network URL: ' + a, file=sys.stderr)
        sys.exit(128)
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)

    def assert_variant_fetch(self, platform, first_url, variant_url, variant_name, canonical_arg):
        org_repo = 'github.com/other' if platform == 'github' else 'codeup.aliyun.com/org/ns'
        self.make_remote(org_repo + '/lib.git')
        self.make_remote(org_repo + '/' + variant_name + '.git')
        first = self.e.task(owner=False)
        first_out = self.task_fetch(first, first_url)
        self.click(self.asks()[-1], '总是允许')
        first_log = (self.mirror_root / 'git-urls.log').read_text(encoding='utf-8') if (self.mirror_root / 'git-urls.log').exists() else ''
        req = self.P.get(self.tk, 'p1')
        self.assertTrue((self.ext(first) / 'a.txt').is_file(), f'预备条件：第一次取到并立规则：{first_out!r} {req!r} {first_log!r}')
        self.assertEqual((self.ext(first) / 'a.txt').read_text(encoding='utf-8'), 'main\n')

        log = self.mirror_root / 'git-urls.log'
        log.write_text('', encoding='utf-8')
        n = len(self.asks())
        second = self.e.task(owner=False)
        out = self.task_fetch(second, variant_url)
        used = log.read_text(encoding='utf-8') if log.exists() else ''
        self.assertEqual(len(self.asks()), n, f'归一后是同一个组织，不该重新问：{out!r}')
        self.assertIn('ok', out, (out, used))
        self.assertIn(canonical_arg, used.splitlines(), f'交给 git 的必须是规范地址；实际：{used!r}')
        self.assertNotIn('//lib', used.replace('ssh://', '').replace('https://', ''), '交给 git 的地址还带着多余斜杠')
        self.assertEqual((self.ext(second, variant_name) / 'a.txt').read_text(encoding='utf-8'), 'main\n')

    def test_github_scp_extra_slash_is_canonical_before_git(self):
        self.assert_variant_fetch('github', 'git@github.com:other/lib.git', 'git@github.com:other//toolkit.git', 'toolkit', 'git@github.com:other/toolkit.git')


    def test_codeup_scp_extra_slash_is_canonical_before_git(self):
        self.assert_variant_fetch('codeup', 'git@codeup.aliyun.com:org/ns/lib.git', 'git@codeup.aliyun.com:org//ns/toolkit.git', 'toolkit', 'git@codeup.aliyun.com:org/ns/toolkit.git')



if __name__ == '__main__':
    unittest.main()
