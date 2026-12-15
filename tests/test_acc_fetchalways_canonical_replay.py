"""验收回放：fetch 的 https 规范化和 /perms 的项目收回提示。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：多余斜杠指的是同一个组织；交给 git 的只能是同一个仓库的规范地址；
        /perms 列出项目规则时，页内收回写法要告诉主人项目短名和同名冲突时的 项目:短名。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class VariantMirrorMixin:
    """把 github.com/codeup.aliyun.com 的网络地址接到本地镜像，并记录外层 git 收到的原 URL。"""

    def setup_variant_mirror(self):
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
with open(os.path.join(ROOT, 'git-urls.log'), 'a', encoding='utf-8') as log:
    for a in sys.argv[1:]:
        if re.match(r"https?://", a, re.I): log.write(a + '\n')
for a in sys.argv[1:]:
    mapped = False
    m = re.fullmatch(r"https://(?:[^/@\s]+@)?(github\.com|codeup\.aliyun\.com)(?::\d+)?/(.+?)(?:\.git)?/?", a, re.I)
    if m:
        host = m.group(1).lower()
        path = re.sub(r"/+", "/", m.group(2).lstrip('/'))
        p = os.path.join(ROOT, host, path + '.git')
        if os.path.isdir(p):
            a = p
            mapped = True
    if re.match(r"https?://", a, re.I) and not mapped:
        print('test mirror refuses network URL: ' + a, file=sys.stderr)
        sys.exit(128)
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)


class FetchAlwaysCanonicalReplayTest(VariantMirrorMixin, FetchAlwaysBase):
    """主人批准 GitHub 地址里的多余斜杠后：授权键和真正克隆的地址都要归一到同一个仓库。"""

    def setUp(self):
        super().setUp()
        self.setup_variant_mirror()

    def test_github_extra_slash_uses_the_canonical_repository_url(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        log = self.mirror_root / 'git-urls.log'
        log.write_text('', encoding='utf-8')
        out = self.task_fetch(task, 'https://github.com/other//lib.git')
        self.assertIn('p1', str(out.get('ok') or ''), out)
        ask = self.asks()[-1]
        body = ask['question']['title'] + '\n' + '\n'.join(ask['question']['body'])
        self.assertIn('github://github.com/other', body, body)
        self.assertNotIn('github://github.com/other/', body.replace('github://github.com/other 下', ''), body)
        self.click(ask, '总是允许')
        used = [x for x in log.read_text(encoding='utf-8').splitlines() if x]
        copy = Path(task['worktree']) / '_ext' / 'lib' / 'a.txt'
        if copy.exists():
            self.assertEqual(used, ['https://github.com/other/lib.git'], '交给 git 的必须是同一个仓库的规范地址')
        self.assertEqual(self.P.load(self.tk)['rules']['项目:proj'][0]['key'], 'github://github.com/other')


class FetchAlwaysPermsUsageReplayTest(FetchAlwaysBase):
    """/perms 页内列出项目规则时，收回写法不能把项目主体漏掉。"""

    def test_perms_list_tells_how_to_revoke_a_project_rule(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        listed = self.owner_says('/perms')
        self.assertIn('项目 proj 第 1 条', listed)
        self.assertIn('项目短名', listed, listed)
        self.assertIn('项目:短名', listed, listed)


if __name__ == '__main__':
    unittest.main()
