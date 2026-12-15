"""任务取项目外仓库（#284）：本地裸仓当远端，不连网、不碰真 gh/codeup。

Input:  test_accept_flow.Inst 生成的临时实例；本地 bare 仓库摆在 github.com/<org>/<repo>.git 的镜像路径下
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。同组织直接取、跨组织主人批准、MR 链接解析、只读副本、凭据不进回执和沙箱发件箱链路
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import platforms  # noqa: E402
from bases import Box, ProductThreadsCase  # noqa: E402
from test_accept_flow import Inst  # noqa: E402
import test_accept_flow as A  # noqa: E402


def git(*args, cwd=None):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True)


class MirrorMixin:
    """给测试实例摆 github.com 的本地镜像，并把项目 origin 指到 github.com/acme/proj。"""

    def setup_mirror(self):
        e = self.e
        self.mirror_root = e.base / 'remote-mirror'
        self.real_git = shutil.which('git', path=A.sys_path()) or '/usr/bin/git'
        self.fake_git = e.bin / 'git'
        self.fake_git.write_text(f'''#!/usr/bin/env python3
import os, re, sys
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
for a in sys.argv[1:]:
    m = re.fullmatch(r"https://github\\.com/([^/\\s]+/[^/\\s]+?)(?:\\.git)?/?", a)
    if m:
        slug = m.group(1)
        if slug.endswith('.git'): slug = slug[:-4]
        p = os.path.join(ROOT, 'github.com', slug + '.git')
        if os.path.isdir(p): a = p
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)
        self.fake_gh = e.bin / 'gh'
        self.fake_gh.write_text('''#!/usr/bin/env python3
import json, sys
if sys.argv[1:2] == ['pr'] and len(sys.argv) > 2 and sys.argv[2] == 'view':
    print(json.dumps({'headRefName': 'feature', 'baseRefName': 'main'}))
    sys.exit(0)
print('unexpected fake gh call: ' + ' '.join(sys.argv[1:]), file=sys.stderr)
sys.exit(2)
''', encoding='utf-8')
        self.fake_gh.chmod(0o755)
        proj_mirror = self.copy_bare(e.base / 'proj.git', 'github.com/acme/proj.git')
        git('-C', str(e.repo), 'remote', 'set-url', 'origin', str(proj_mirror))
        d = self.t.members.pload(self.t._me())
        old = d.get('proj') or {}
        d['proj'] = dict(old, lead=old.get('lead') or '负责人', repo=str(e.repo), repos=[str(e.repo)])
        self.t.members.psave(self.t._me(), d)

    def copy_bare(self, source, rel):
        dst = self.mirror_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        git('clone', '-q', '--bare', str(source), str(dst))
        return dst

    def make_remote(self, rel, branches=()):
        name = rel.replace('/', '-').replace('.git', '')
        src = self.e.base / ('src-' + name)
        git('init', '-q', '-b', 'main', str(src))
        git('-C', str(src), 'config', 'user.email', 't@t')
        git('-C', str(src), 'config', 'user.name', 't')
        (src / 'a.txt').write_text('main\n', encoding='utf-8')
        git('-C', str(src), 'add', '.')
        git('-C', str(src), 'commit', '-qm', 'main')
        for branch in branches:
            git('-C', str(src), 'checkout', '-q', '-b', branch)
            (src / 'feature.txt').write_text(branch + '\n', encoding='utf-8')
            git('-C', str(src), 'add', '.')
            git('-C', str(src), 'commit', '-qm', branch)
            git('-C', str(src), 'checkout', '-q', 'main')
        return self.copy_bare(src, rel)

    def task_fetch(self, task, url, **kw):
        if not Path(task['worktree']).is_dir(): self.t.make_worktree(task)
        return self.e.b.task_cmd({'task': task['id'], 'type': 'task'}, 'fetch', dict({'repo': url}, **kw))

    def hook_write(self, task, path):
        hook = self.e.inst / 'hooks' / 'scope_guard.py'
        payload = {'tool_name': 'Write', 'tool_input': {'file_path': str(path), 'content': 'x'}, 'cwd': task['worktree']}
        return subprocess.run([sys.executable, str(hook)], input=json.dumps(payload), capture_output=True, text=True, env=self.e.clean_env())


class FetchRepoTest(ProductThreadsCase, MirrorMixin):
    def setUp(self):
        super().setUp()
        self.e = Inst(self)
        self.t = self.e.t
        self.setup_mirror()

    def test_same_org_fetches_directly_into_readonly_ext(self):
        self.make_remote('github.com/acme/lib.git')
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/acme/lib.git')
        self.assertIn('ok', out, out)
        dest = Path(task['worktree']) / '_ext' / 'lib'
        self.assertEqual((dest / 'a.txt').read_text(encoding='utf-8'), 'main\n')
        self.assertNotIn('p', str(out.get('ok') or ''), '同组织不该走权限请求')
        for root, dirs, files in os.walk(dest):
            for name in dirs + files:
                mode = os.lstat(os.path.join(root, name)).st_mode
                self.assertFalse(stat.S_IMODE(mode) & 0o222, os.path.join(root, name))
        r = self.hook_write(task, dest / 'a.txt')
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_ref_fetches_requested_branch(self):
        self.make_remote('github.com/acme/lib.git', branches=('feature',))
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/acme/lib.git', ref='feature')
        self.assertIn('ok', out, out)
        dest = Path(task['worktree']) / '_ext' / 'lib'
        self.assertEqual((dest / 'feature.txt').read_text(encoding='utf-8'), 'feature\n')
        r = subprocess.run(['git', '-C', str(dest), 'branch', '--show-current'], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), 'feature')

    def test_cross_org_waits_for_owner_approval_then_fetches(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/other/lib.git')
        self.assertIn('ok', out, out)
        self.assertIn('p1', str(out.get('ok') or ''))
        self.assertFalse((Path(task['worktree']) / '_ext' / 'lib').exists(), '批准前不能落盘')
        perms = json.loads((self.e.inst / 'state' / 'perms.json').read_text(encoding='utf-8'))
        self.assertEqual(perms['reqs'][0]['exec']['type'], 'fetchrepo')
        msg = self.e.b.perm_decide('p1', 'once')
        self.assertTrue(msg, '批准要有回执')
        dest = Path(task['worktree']) / '_ext' / 'lib'
        self.assertEqual((dest / 'a.txt').read_text(encoding='utf-8'), 'main\n')
        inbox = '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))
        self.assertIn('_ext/lib', inbox)

    def test_mr_link_fetches_source_and_target_and_receipt_gives_diff(self):
        self.make_remote('github.com/acme/lib.git', branches=('feature',))
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/acme/lib/pull/7')
        self.assertIn('ok', out, out)
        text = str(out.get('ok') or '')
        self.assertIn('git -C _ext/lib diff main...feature', text)
        dest = Path(task['worktree']) / '_ext' / 'lib'
        for branch in ('main', 'feature'):
            r = subprocess.run(['git', '-C', str(dest), 'rev-parse', '--verify', branch], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, branch + ': ' + r.stderr)
        r = subprocess.run(['git', '-C', str(dest), 'diff', '--name-only', 'main...feature'], capture_output=True, text=True)
        self.assertIn('feature.txt', r.stdout)

    def test_failed_update_never_leaves_a_writable_partial_copy(self):
        """更新已取副本失败：要么留下上一份只读副本，要么整份删掉；不能留一份可写的半新副本。"""
        bare = self.make_remote('github.com/acme/lib.git')
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://github.com/acme/lib.git')
        self.assertIn('ok', out, out)
        dest = Path(task['worktree']) / '_ext' / 'lib'
        shutil.move(str(bare), str(bare) + '.gone')
        out = self.task_fetch(task, 'https://github.com/acme/lib.git')
        self.assertIn('err', out, out)
        if dest.exists():
            for root, dirs, files in os.walk(dest):
                for name in dirs + files:
                    path = os.path.join(root, name)
                    self.assertFalse(stat.S_IMODE(os.lstat(path).st_mode) & 0o222, path)

    def test_local_repository_paths_are_rejected_before_permission(self):
        """fetch 只收网络地址：相对、绝对和 file:// 本机路径都当场拒，话里指 tasks.py grant，不去请主人批 fetch。"""
        task = self.e.task(owner=False)
        local = str(self.e.base / 'proj.git')
        for raw in (os.path.relpath(local, os.getcwd()), local, 'file://' + local):
            with self.subTest(raw=raw):
                before = (self.e.inst / 'state' / 'perms.json').read_text(encoding='utf-8') if (self.e.inst / 'state' / 'perms.json').exists() else ''
                out = self.task_fetch(task, raw)
                text = str(out.get('err') or '')
                self.assertIn('err', out, out)
                self.assertIn('tasks.py grant', text)
                after = (self.e.inst / 'state' / 'perms.json').read_text(encoding='utf-8') if (self.e.inst / 'state' / 'perms.json').exists() else ''
                self.assertEqual(after, before, '本机路径不能变成 fetch 权限申请')

    def test_second_fetch_of_same_repo_updates_and_mr_files_link_is_same_repo(self):
        """同一任务第二次取同一仓库是更新；带 /files 的 MR 链接也认作同一来源，不报“已经存在”。"""
        self.make_remote('github.com/acme/lib.git', branches=('feature',))
        task = self.e.task(owner=False)
        first = self.task_fetch(task, 'https://github.com/acme/lib.git')
        self.assertIn('ok', first, first)
        second = self.task_fetch(task, 'https://github.com/acme/lib/pull/7/files')
        self.assertIn('ok', second, second)
        self.assertNotIn('已经存在', str(second.get('ok') or '') + str(second.get('err') or ''))
        self.assertIn('git -C _ext/lib diff main...feature', str(second.get('ok') or ''))
        dest = Path(task['worktree']) / '_ext' / 'lib'
        r = subprocess.run(['git', '-C', str(dest), 'rev-parse', '--verify', 'feature'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_second_fetch_with_ref_updates_new_branch(self):
        """同一副本第二次带 --ref 是更新取新分支，不是重新克隆也不是报占用。"""
        self.make_remote('github.com/acme/lib.git', branches=('feature',))
        task = self.e.task(owner=False)
        first = self.task_fetch(task, 'https://github.com/acme/lib.git')
        self.assertIn('ok', first, first)
        second = self.task_fetch(task, 'https://github.com/acme/lib.git', ref='feature')
        self.assertIn('ok', second, second)
        dest = Path(task['worktree']) / '_ext' / 'lib'
        r = subprocess.run(['git', '-C', str(dest), 'branch', '--show-current'], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), 'feature')
        self.assertEqual((dest / 'feature.txt').read_text(encoding='utf-8'), 'feature\n')

    def test_unmanaged_ext_directory_is_not_made_writable_or_deleted(self):
        """_ext 下不是 fetch 标记副本的既有目录只报占用：不能先加写权限，失败收尾更不能删它。"""
        self.make_remote('github.com/acme/lib.git')
        task = self.e.task(owner=False)
        if not Path(task['worktree']).is_dir(): self.t.make_worktree(task)
        dest = Path(task['worktree']) / '_ext' / 'lib'
        git('clone', '-q', str(self.e.base / 'proj.git'), str(dest))
        for root, dirs, files in os.walk(dest):
            for name in dirs + files:
                os.chmod(os.path.join(root, name), stat.S_IMODE(os.lstat(os.path.join(root, name)).st_mode) & ~0o222)
        out = self.task_fetch(task, 'https://github.com/acme/lib.git')
        self.assertIn('err', out, out)
        self.assertTrue((dest / '.git').is_dir(), '不是 fetch 副本的目录不能删')
        for root, dirs, files in os.walk(dest):
            for name in dirs + files:
                path = os.path.join(root, name)
                self.assertFalse(stat.S_IMODE(os.lstat(path).st_mode) & 0o222, path)

    def test_fetch_help_prints_usage_and_exits_zero(self):
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'fetch', '--help'],
                           capture_output=True, text=True, env=self.e.clean_env(), timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('usage: tasks.py fetch', r.stdout)
        self.assertNotIn('参数不对', r.stdout + r.stderr)

    def test_credentials_are_not_in_receipt_state_or_clone_config(self):
        self.make_remote('github.com/acme/secret.git')
        task = self.e.task(owner=False)
        token = 'token-SECRET-284'
        out = self.task_fetch(task, f'https://user:{token}@github.com/acme/secret.git')
        blob = json.dumps(out, ensure_ascii=False)
        self.assertNotIn(token, blob)
        self.assertIn('ok', out, out)
        cfg = (Path(task['worktree']) / '_ext' / 'secret' / '.git' / 'config').read_text(encoding='utf-8')
        self.assertNotIn(token, cfg)
        self.assertNotIn('user:', cfg)
        state = self.e.inst / 'state' / 'perms.json'
        if state.exists(): self.assertNotIn(token, state.read_text(encoding='utf-8'))


class FetchRepoPlatformTest(unittest.TestCase):
    def test_github_parse_mr_url_and_refs(self):
        gh = platforms.get('github')
        link = gh.parse_mr_url('https://github.com/acme/lib/pull/7/files')
        self.assertIsNotNone(link)
        self.assertEqual((link.repo.slug, link.number), ('acme/lib', '7'))
        self.assertTrue(platforms.caps('github').parse_mr_url)
        self.assertTrue(platforms.caps('github').mr_refs)

        def run(cmd, **kw):
            self.assertEqual(cmd[:4], ['gh', 'pr', 'view', '7'])
            self.assertIn('acme/lib', cmd)
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'headRefName': 'feature', 'baseRefName': 'main'}), stderr='')
        self.assertEqual(gh.mr_refs(link, run=run), ('feature', 'main'))

    def test_codeup_parse_mr_url_and_refs(self):
        cu = platforms.get('codeup')
        for url in ('https://codeup.aliyun.com/org/path/repo/change_requests/77',
                    'https://codeup.aliyun.com/org/path/repo/changeRequests/77',
                    'https://codeup.aliyun.com/org/path/repo/change/77',   # 网页地址栏里复制出来的就是这种
                    'https://codeup.aliyun.com/org/path/repo/change/77?tab=diff'):
            with self.subTest(url=url):
                link = cu.parse_mr_url(url)
                self.assertIsNotNone(link)
                self.assertEqual((link.repo.slug, link.number), ('org/path/repo', '77'))
        self.assertTrue(platforms.caps('codeup').parse_mr_url)
        self.assertTrue(platforms.caps('codeup').mr_refs)
        calls = []

        def api(method, url, body=None, token_path=''):
            calls.append((method, url))
            if '/repositories/org%2Fpath%2Frepo' in url: return {'id': 42}
            return {'sourceBranch': 'feature', 'targetBranch': 'main'}
        link = cu.parse_mr_url('https://codeup.aliyun.com/org/path/repo/change_requests/77')
        got = cu.mr_refs(link, api=api, cfg={'platforms': {'codeup': {'api': 'https://api.example/oapi/v1/codeup/organizations'}}})
        self.assertEqual(got, ('feature', 'main'))
        self.assertTrue(any('/changeRequests/77' in u for _m, u in calls), calls)

    def test_non_mr_urls_do_not_parse(self):
        for platform_name, url in (('github', 'https://github.com/a/b.git'), ('codeup', 'https://codeup.aliyun.com/org/path/repo.git')):
            self.assertIsNone(platforms.get(platform_name).parse_mr_url(url))


class FetchRepoBoxTest(Box, MirrorMixin):
    def setUp(self):
        super().setUp()
        self.setup_mirror()

    def test_clone_redirected_to_a_login_page_says_so_plainly(self):
        err = ("fatal: unable to update url base from redirection:\n  asked for: https://codeup.aliyun.com/org/repo/tree/dev/info/refs?service=git-upload-pack\n"
               "   redirect: https://account.example.com/login?next_url%253Dhttp%25253A%25252F%25252Fcodeup")
        g = self.t.fetch_execute.__globals__   # 实例副本里的 tasks_box 不在 sys.modules
        done = types.SimpleNamespace(returncode=128, stdout='', stderr=err)
        with mock.patch.dict(g, {'_fetch_git': lambda *a, **k: done}):
            with self.assertRaises(ValueError) as got: g['_git_fetch_ok'](['clone'], 'clone')
        self.assertIn('不是仓库本身', str(got.exception))
        self.assertNotIn('%25', str(got.exception))

    @unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
    def test_scoped_task_invokes_fetch_through_outbox(self):
        self.make_remote('github.com/acme/lib.git')
        self.serve()
        r = self.box(self.tp('fetch', 'https://github.com/acme/lib.git'), timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        line = r.stdout.strip().splitlines()[-1]
        receipt = json.loads(line)
        self.assertTrue(receipt['ok'], receipt)
        self.assertTrue((Path(self.run_['worktree']) / '_ext' / 'lib' / 'a.txt').is_file())


if __name__ == '__main__':
    unittest.main()
