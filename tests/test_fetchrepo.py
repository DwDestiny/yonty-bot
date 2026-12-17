"""任务取项目外仓库（#284）：本地裸仓当远端，不连网、不碰真 gh/codeup。

Input:  test_accept_flow.Inst 生成的临时实例；本地 bare 仓库摆在 github.com/<org>/<repo>.git 的镜像路径下
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。同组织直接取、跨组织主人批准、MR 链接解析、只读副本、凭据不进回执和沙箱发件箱链路；取项目外仓库的“总是允许”从假 IM 走；
        合并请求按编号取（GitHub 的 refs/pull、云效的 refs/changes 在镜像裸仓库里手工造）：源分支删了、fork 同名、强推后再取、源目标同名、没有编号引用时的人话报错；
        取云效 HTTPS 仓库带上主人本机的云效令牌（#313）：回环 HTTPS 的 smart HTTP 服务只认带令牌的请求，真 git 取，令牌只在 clone 和两次 fetch 的环境里；
        平台层只对声明的 https 来源带令牌（http、ssh、仿冒域名、非默认端口、带用户名密码的都不带）；http:// 的地址一发就退回，不起 git 不读令牌；git 原话里印着令牌时各处回执只剩 ***；
        地址写坏了照旧回答 False、不抛，另记一条不带地址的 warning；令牌文件不存在不报噪声，读不了或不是 UTF-8 记一条不带令牌和路径的 warning
"""
import base64
import dataclasses
import json
import logging
import os
import re
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import platforms  # noqa: E402
from platforms.base import MrLookupError  # noqa: E402
from platforms.codeup import CodeupApiError  # noqa: E402
from bases import OWNER, Box, ProductThreadsCase  # noqa: E402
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
    m = re.fullmatch(r"https://((?:github|codeup\\.aliyun)\\.com)/(.+?)(?:\\.git)?/?", a)
    if m:
        p = os.path.join(ROOT, m.group(1), m.group(2) + '.git')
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

    def set_mr_head(self, bare, platform, number, sha):
        """平台上按编号放合并请求头：GitHub 是 refs/pull/<号>/head，云效是 refs/changes/<号>/head。裸克隆不带 refs/pull，要手工造。"""
        git('-C', str(bare), 'update-ref', f'refs/pull/{number}/head' if platform == 'github' else f'refs/changes/{number}/head', sha)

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
        bare = self.make_remote('github.com/acme/lib.git', branches=('feature',))
        self.set_mr_head(bare, 'github', 7, git('-C', str(bare), 'rev-parse', 'refs/heads/feature').stdout.strip())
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
        bare = self.make_remote('github.com/acme/lib.git', branches=('feature',))
        self.set_mr_head(bare, 'github', 7, git('-C', str(bare), 'rev-parse', 'refs/heads/feature').stdout.strip())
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


class FetchAlwaysBase(ProductThreadsCase, MirrorMixin):
    """取项目外仓库“总是允许”的底座：开了假 IM（有卡片）的临时实例，github.com、codeup.aliyun.com 的本地镜像当远端。"""

    def cfg_patch(self, cfg):
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}

    def setUp(self):
        super().setUp()
        self.e = A.Inst(self, cfg_patch=self.cfg_patch)
        self.t, self.b = self.e.t, self.e.b
        self.tk, self.P = self.t._me(), self.t._mod('perms')
        self.setup_mirror()
        self.fake = self.b.channels.get('fake')

    def asks(self):
        """假 IM 里发给主人的权限请求卡片，按先后。"""
        return [r for r in self.fake.outbox() if r.get('op') == 'ask' and (r.get('question') or {}).get('kind') == 'perm']

    def labels(self, ask):
        return [o.get('label') for o in ask['question']['options']]

    def click(self, ask, label, by=OWNER):
        self.fake.click(ask['message_id'], self.labels(ask).index(label) + 1, by=by)
        self.e.drain()

    def owner_says(self, text):
        """主人从假 IM 发一句，返回服务回给他的全部文字。"""
        self.fake.clear()
        self.fake.receive(text, sender=OWNER, chat='fake_p', chat_type='p2p')
        self.e.drain()
        return '\n'.join(str(r.get('text') or '') for r in self.fake.outbox())

    def ext(self, task, name='lib'):
        return Path(task['worktree']) / '_ext' / name

class FetchAlwaysTest(FetchAlwaysBase):
    """取项目外仓库的“总是允许”，从假 IM 入口走：问 → 主人点“总是允许” → 同项目的下一个任务直接取；别的组织、像但不相同的路径、别的项目仍问；/perms 收回后又问。

    Input:  FetchAlwaysBase 的临时实例
    Output: unittest 结果
    Pos:    tests/ 下按功能放的行为测试。授权绑项目（按现在的归属算）和“平台://host/组织路径”，不绑任务、不绑单个仓库
    """

    def test_always_allow_fetches_now_and_lets_next_task_of_the_project_fetch_directly(self):
        self.make_remote('github.com/other/lib.git')
        self.make_remote('github.com/other/toolkit.git')
        first = self.e.task(owner=False)
        out = self.task_fetch(first, 'https://github.com/other/lib.git')
        self.assertIn('p1', str(out.get('ok') or ''), out)
        ask, = self.asks()
        self.assertEqual(self.labels(ask), ['允许一次', '总是允许', '拒绝'])
        self.assertFalse(self.ext(first).exists(), '主人定之前不落盘')
        body = ask['question']['title'] + '\n' + '\n'.join(ask['question']['body'])
        for word in ('proj', 'github://github.com/other', '只读'):
            self.assertIn(word, body, f'请求正文要写清范围（{word}）：\n{body}')
        self.click(ask, '总是允许')
        self.assertEqual(self.P.get(self.tk, 'p1')['status'], 'allowed')
        self.assertEqual((self.ext(first) / 'a.txt').read_text(encoding='utf-8'), 'main\n', '批“总是允许”的那一次也当场取')
        self.assertIn('_ext/lib', '\n'.join(x.get('text', '') for x in self.t.inbox_items(first['id'])), '结果回进等着的那件任务')
        second = self.e.task(owner=False)
        out = self.task_fetch(second, 'https://github.com/other/toolkit.git')
        self.assertIn('ok', out, out)
        self.assertNotIn('权限请求', str(out.get('ok') or ''), f'同项目、同组织不再问：{out!r}')
        self.assertEqual(len(self.asks()), 1)
        self.assertEqual((self.ext(second, 'toolkit') / 'a.txt').read_text(encoding='utf-8'), 'main\n')

    def test_other_org_lookalike_path_and_other_project_still_ask(self):
        self.make_remote('github.com/other/lib.git')
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        for url in ('https://github.com/other/lib.git', 'https://codeup.aliyun.com/org/ns/lib.git'):
            self.task_fetch(task, url)
            self.click(self.asks()[-1], '总是允许')
        self.assertEqual((self.ext(task) / 'a.txt').read_text(encoding='utf-8'), 'main\n', '嵌套命名空间的也直接取到了')
        for url in ('https://github.com/third/lib.git', 'https://github.com/other-tools/lib.git',   # 别的组织；前缀相似
                    'https://codeup.aliyun.com/org/ns2/lib.git', 'https://codeup.aliyun.com/org/lib.git'):   # 兄弟；上级
            with self.subTest(url=url):
                n = len(self.asks())
                out = self.task_fetch(task, url)
                self.assertEqual(len(self.asks()), n + 1, f'{url} 不在授权范围里，仍要问：{out!r}')
        other = self.e.base / 'proj2'
        git('clone', '-q', str(self.e.base / 'proj.git'), str(other))
        d = self.t.members.pload(self.tk)
        d['proj2'] = dict(d.get('proj2') or {}, lead='负责人', repo=str(other), repos=[str(other)])
        self.t.members.psave(self.tk, d)
        n = len(self.asks())
        out = self.task_fetch(self.e.task(owner=False, repo=str(other)), 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n + 1, f'别的项目取同一组织仍要问：{out!r}')
        self.assertIn('proj2', '\n'.join(self.asks()[-1]['question']['body']), '请求正文写的是这个项目')

    def test_perms_lists_and_revokes_then_asks_again(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        listed = self.owner_says('/perms')
        self.assertIn('项目 proj', listed)
        self.assertIn('github://github.com/other（p1）', listed)
        self.assertIn('撤了', self.owner_says('/perms revoke proj 1'))
        self.assertNotIn('github://github.com/other', self.owner_says('/perms'))
        n = len(self.asks())
        second = self.e.task(owner=False)
        out = self.task_fetch(second, 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n + 1, f'收回后下一次取又要问：{out!r}')
        self.assertFalse(self.ext(second).exists())
        self.assertEqual(self.labels(self.asks()[-1]), ['允许一次', '总是允许', '拒绝'])

    def test_grant_follows_the_project_through_a_merge(self):
        """授权存的是批当时的短名；项目并进别的短名以后，按现在的归属算，旧短名下的规则盖得住并进去的项目，按现在的短名也收得回。"""
        self.make_remote('github.com/other/lib.git')
        shop = self.e.base / 'shop'
        git('clone', '-q', str(self.e.base / 'proj.git'), str(shop))
        d = self.t.members.pload(self.tk)
        d['shop'] = {'lead': '负责人', 'repo': str(shop), 'repos': [str(shop)]}
        self.t.members.psave(self.tk, d)
        task = self.e.task(owner=False, repo=str(shop))
        out = self.task_fetch(task, 'https://github.com/other/lib.git')
        self.assertIn('p1', str(out.get('ok') or ''), out)
        self.click(self.asks()[-1], '总是允许')
        d = self.t.members.pload(self.tk)
        d['mall'] = dict(d.pop('shop'), aliases=['shop'])
        self.t.members.psave(self.tk, d)
        second = self.e.task(owner=False, repo=str(shop))
        out = self.task_fetch(second, 'https://github.com/other/lib.git')
        self.assertIn('ok', out, out)
        self.assertEqual(len(self.asks()), 1, f'并进去的项目还认这条授权：{out!r}')
        self.assertIn('项目 mall', self.owner_says('/perms'))
        self.assertIn('撤了', self.owner_says('/perms revoke mall 1'), '按现在的短名也收得回')
        n = len(self.asks())
        out = self.task_fetch(self.e.task(owner=False, repo=str(shop)), 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n + 1, f'收回后并进去的项目也要问：{out!r}')

    def test_revoke_of_a_name_shared_with_a_member_points_at_the_project_form(self):
        """项目和成员同名：不带“项目:”时按成员认，不误撤项目的规则，也不说“没有能收回的”，把项目那条列出来。"""
        self.make_remote('github.com/other/lib.git')
        self.task_fetch(self.e.task(owner=False), 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        with mock.patch.object(self.t.members, 'resolve', lambda tk, n: n if n == 'proj' else ''):
            said = self.owner_says('/perms revoke proj 1')
        self.assertNotIn('现在没有能收回的', said)
        self.assertIn('github://github.com/other', said)
        self.assertIn('项目:短名', said)
        self.assertTrue(self.P.load(self.tk)['rules'], '没有误撤')
        self.assertIn('撤了', self.owner_says('/perms revoke 项目:proj 1'))

    def test_unrecognized_org_gets_no_always_button_and_only_owner_decides(self):
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/lib.git')
        ask, = self.asks()
        self.assertEqual(self.labels(ask), ['允许一次', '拒绝'], '路径只有一层、认不出组织：只能批一次')
        self.make_remote('github.com/other/lib.git')
        self.task_fetch(task, 'https://github.com/other/lib.git')
        ask = self.asks()[-1]
        n = len(self.asks())
        self.click(ask, '总是允许', by=A.MATE)
        self.assertEqual(self.P.get(self.tk, ask['question']['id'])['status'], 'pending', '不是主人点的，不算')
        self.assertFalse(self.ext(task).exists())
        self.click(ask, '总是允许')
        self.assertEqual(self.P.get(self.tk, ask['question']['id'])['status'], 'allowed')

    def test_member_cannot_bring_scope_fields(self):
        task = self.e.task(owner=False)
        for extra in ({'org': 'other'}, {'project': 'mall'}, {'always': '1'}, {'subject': '项目:proj'}, {'key': 'github://github.com/other'}):
            with self.subTest(extra=extra):
                out = self.e.b.task_cmd({'task': task['id'], 'type': 'task'}, 'fetch', dict({'repo': 'https://github.com/other/lib.git'}, **extra))
                self.assertIn('err', out, out)
        self.assertEqual(self.asks(), [], '带范围字段的请求当场退回，不去问主人')

    def test_platform_switch_off_never_passes(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        self.tk.CFG.setdefault('platforms', {})['github'] = {'enabled': False}
        self.addCleanup(self.tk.CFG.get('platforms', {}).pop, 'github', None)
        n = len(self.asks())
        second = self.e.task(owner=False)
        out = self.task_fetch(second, 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n + 1, f'平台开关关着，“总是允许”不放行：{out!r}')
        self.assertEqual(self.labels(self.asks()[-1]), ['允许一次', '拒绝'], '关着的时候也不给新的“总是允许”')


class FetchMrByNumberTest(FetchAlwaysBase):
    """合并请求按编号取：源分支删了、源在别人 fork 里（名字和本仓库另一个分支同名）、强推以后再取、源和目标同名，两家平台各走一遍；
    平台没有编号引用时退回按源分支名取，取不到要说人话。"""

    MR = {'github': ('https://github.com/other/lib/pull/{n}', 'refs/pull/{n}/head'),
          'codeup': ('https://codeup.aliyun.com/org/ns/lib/change/{n}', 'refs/changes/{n}/head')}
    REMOTE = {'github': 'github.com/other/lib.git', 'codeup': 'codeup.aliyun.com/org/ns/lib.git'}

    def mr_head(self, platform, text, number=7):
        """往镜像裸仓库的编号引用上强推一个不在任何分支上的提交（fork 的、或已删分支上的合并请求头）：feature.txt 写成 text。返回提交号。"""
        bare = self.mirror_root / self.REMOTE[platform]
        work = self.e.base / ('mr-' + platform + '-' + text.strip())
        git('clone', '-q', '--no-checkout', str(bare), str(work))
        git('-C', str(work), 'checkout', '-q', '-b', 'mr', 'origin/main')
        (work / 'feature.txt').write_text(text, encoding='utf-8')
        git('-C', str(work), 'add', '.')
        git('-C', str(work), '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', text.strip())
        sha = git('-C', str(work), 'rev-parse', 'HEAD').stdout.strip()
        git('-C', str(work), 'push', '-q', '--force', str(bare), 'HEAD:' + self.MR[platform][1].format(n=number))
        return sha

    def mr_fetch(self, task, platform, source='feature', target='main', number=7, by_number=True, user=''):
        """跨组织取合并请求：请求 → 主人允许一次。回 (权限请求记录, 任务收件箱全文)。by_number=False 时平台当作没有编号引用。"""
        url = 'https://' + user + self.MR[platform][0].format(n=number).split('://', 1)[1]
        obj = self.tk.platforms.get(platform)
        real_ref = obj.review_ref
        with mock.patch.object(obj, 'mr_refs', lambda link, run=None, cfg=None, api=None: (source, target)), \
             mock.patch.object(obj, 'review_ref', lambda n: '' if not by_number else real_ref(n)):
            out = self.task_fetch(task, url)
            self.assertNotIn('err', out, out)
            ask = self.asks()[-1]
            self.click(ask, '允许一次')   # 批准以后才解析分支、才取：补丁要盖到这一步
        return self.P.get(self.tk, ask['question']['id']), '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))

    def head_of(self, repo, ref):
        return git('-C', str(repo), 'rev-parse', ref).stdout.strip()

    def test_deleted_source_branch_still_fetches_the_merge_request_code(self):
        """源分支合并后删了：按编号还取得到，落进副本还叫源分支名，回执照旧给 diff 命令。"""
        for platform in ('github', 'codeup'):
            with self.subTest(platform=platform):
                bare = self.make_remote(self.REMOTE[platform], branches=('feature',))
                fork = self.mr_head(platform, 'merge request\n')
                git('-C', str(bare), 'update-ref', '-d', 'refs/heads/feature')
                task = self.e.task(owner=False)
                req, inbox = self.mr_fetch(task, platform)
                self.assertEqual(req['status'], 'allowed', req)
                self.assertIn('git -C _ext/lib diff main...feature', inbox, inbox)
                dest = self.ext(task)
                self.assertEqual((dest / 'feature.txt').read_text(encoding='utf-8'), 'merge request\n')
                self.assertEqual(self.head_of(dest, 'feature'), fork)
                self.assertEqual(self.head_of(dest, 'refs/remotes/origin/feature'), fork)
                self.assertEqual(self.head_of(dest, 'main'), self.head_of(bare, 'refs/heads/main'))

    def test_fork_branch_named_like_a_local_branch_fetches_the_merge_request_copy(self):
        """源分支在别人 fork 里，名字和本仓库另一个分支同名：必须取到合并请求那份，不能取成本仓库同名的分支。"""
        for platform in ('github', 'codeup'):
            with self.subTest(platform=platform):
                bare = self.make_remote(self.REMOTE[platform], branches=('feature',))   # 本仓库自己的 feature
                fork = self.mr_head(platform, 'from fork\n')
                task = self.e.task(owner=False)
                req, inbox = self.mr_fetch(task, platform)
                self.assertEqual(req['status'], 'allowed', req)
                dest = self.ext(task)
                self.assertEqual((dest / 'feature.txt').read_text(encoding='utf-8'), 'from fork\n')
                self.assertEqual(self.head_of(dest, 'feature'), fork)
                self.assertEqual(self.head_of(dest, 'refs/remotes/origin/feature'), fork)

    def test_refetch_after_force_push_gets_the_new_head(self):
        """同一个合并请求再取一次，期间强推过：已有副本换成最新的那份。"""
        for platform in ('github', 'codeup'):
            with self.subTest(platform=platform):
                self.make_remote(self.REMOTE[platform])
                old = self.mr_head(platform, 'first\n')
                task = self.e.task(owner=False)
                self.mr_fetch(task, platform)
                self.assertEqual(self.head_of(self.ext(task), 'feature'), old)
                new = self.mr_head(platform, 'rewritten\n')
                self.assertNotEqual(new, old)
                req, _inbox = self.mr_fetch(task, platform)
                self.assertEqual(req['status'], 'allowed', req)
                self.assertEqual((self.ext(task) / 'feature.txt').read_text(encoding='utf-8'), 'rewritten\n')
                self.assertEqual(self.head_of(self.ext(task), 'feature'), new)

    def test_same_source_and_target_names_do_not_overwrite_each_other(self):
        """fork 的 main 合到 main：目标落在本地的 main，合并请求的代码落在不撞名的本地分支上，回执写清是哪个。"""
        for platform in ('github', 'codeup'):
            with self.subTest(platform=platform):
                bare = self.make_remote(self.REMOTE[platform], branches=('mr-7',))   # 仓库里已经有叫 mr-7 的分支：别名要让开
                fork = self.mr_head(platform, 'fork main\n')
                task = self.e.task(owner=False)
                req, inbox = self.mr_fetch(task, platform, source='main', target='main')
                self.assertEqual(req['status'], 'allowed', req)
                self.assertIn('都叫 main', inbox, inbox)
                self.assertIn('git -C _ext/lib diff main...mr-7-1', inbox, inbox)
                dest = self.ext(task)
                self.assertEqual(self.head_of(dest, 'mr-7-1'), fork)
                self.assertEqual(self.head_of(dest, 'main'), self.head_of(bare, 'refs/heads/main'))
                self.assertEqual(self.head_of(dest, 'refs/remotes/origin/main'), self.head_of(bare, 'refs/heads/main'))
                self.assertEqual(self.head_of(dest, 'refs/remotes/origin/mr-7'), self.head_of(bare, 'refs/heads/mr-7'), '仓库自己的 mr-7 没被合并请求的代码盖掉')
                self.assertEqual(git('-C', str(dest), 'branch', '--show-current').stdout.strip(), 'mr-7-1')

    def test_without_number_ref_says_plainly_what_is_missing_and_what_to_do(self):
        """平台没有编号引用：退回按源分支名取；源分支删了就说清哪个合并请求、哪条分支、下一步，git 原话脱敏后放最后，不落盘。"""
        for platform in ('github', 'codeup'):
            with self.subTest(platform=platform):
                self.make_remote(self.REMOTE[platform])   # 没有 feature 分支
                task = self.e.task(owner=False)
                req, inbox = self.mr_fetch(task, platform, by_number=False, user='user:token-SECRET-311@')
                self.assertIn('失败', str(req.get('result') or ''), req)
                text = str(req.get('result') or '') + inbox
                for word in (self.MR[platform][0].format(n=7), '源分支 feature', '已经没有了', '或者账号没有读权限', '下一步',
                             "couldn't find remote ref refs/heads/feature"):
                    self.assertIn(word, text, text)
                self.assertLess(text.index('下一步'), text.index("couldn't find remote ref"), text)
                self.assertNotIn('token-SECRET-311', text)
                self.assertFalse(self.ext(task).exists(), '没取到就不落盘')

    def test_missing_target_branch_is_explained_too(self):
        """目标分支在远端没了：说清是哪个合并请求的哪条目标分支、下一步，git 原话在后。"""
        for platform in ('github', 'codeup'):
            with self.subTest(platform=platform):
                bare = self.make_remote(self.REMOTE[platform], branches=('develop',))
                self.mr_head(platform, 'merge request\n')
                git('-C', str(bare), 'symbolic-ref', 'HEAD', 'refs/heads/develop')
                git('-C', str(bare), 'update-ref', '-d', 'refs/heads/main')
                task = self.e.task(owner=False)
                req, inbox = self.mr_fetch(task, platform)
                self.assertIn('失败', str(req.get('result') or ''), req)
                text = str(req.get('result') or '') + inbox
                for word in ('目标分支 main', '已经没有了', '或者账号没有读权限', '下一步', "couldn't find remote ref refs/heads/main"):
                    self.assertIn(word, text, text)
                self.assertFalse(self.ext(task).exists())


class FetchMrMissingTest(FetchAlwaysBase):
    """平台查不到合并请求的源分支和目标分支：三条路（批准后取、同组织直取、总是允许当场取）都回人话——哪个合并请求、可能的原因、下一步，
    平台原话脱敏后放最后；云效接口的 SystemExit 不漏成“服务没回话”，令牌和令牌文件路径不进回执。"""

    def test_mr_lookup_api_error_after_approval_is_a_plain_receipt(self):
        """批准后取：云效接口回 404（api 抛的是 SystemExit）：回执进任务收件箱，带链接、原因、下一步，接口原话在最后；不漏 SystemExit。"""
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        url = 'https://codeup.aliyun.com/org/ns/lib/change/9999'
        out = self.task_fetch(task, url)
        self.assertNotIn('err', out, out)
        obj = self.tk.platforms.get('codeup')
        with mock.patch.object(obj, 'api', side_effect=CodeupApiError(404, 'Repo.NotFound: no repo org/ns/lib')):
            reply = self.e.b.perm_decide('p1', 'once')   # 漏 SystemExit 这里就会抛出去
        req = self.P.get(self.tk, 'p1')
        text = str(req.get('result') or '') + '\n' + '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))
        self.assertEqual(req['status'], 'allowed', req)
        for word in (url, '没取成合并请求', '可能的原因', '没有这个编号的合并请求', '下一步', '核对链接里的仓库路径和编号', 'Codeup 原话：Repo.NotFound: no repo org/ns/lib'):
            self.assertIn(word, text, text)
        self.assertLess(text.index('下一步'), text.index('Codeup 原话'), text)
        self.assertNotIn('token', text)
        self.assertFalse(self.ext(task).exists(), '没取到就不落盘')
        self.assertIn(url, reply, reply)

    def test_mr_lookup_api_error_denies_quietly_on_direct_and_always_allowed_paths(self):
        """云效接口没权限（403）、注入的 api 直接抛 SystemExit、没配令牌：原因各认各的，原话不带令牌文件路径；直取和当场取两条路都是回执不是异常。"""
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        url = 'https://codeup.aliyun.com/org/ns/lib/change/9999'
        obj = self.tk.platforms.get('codeup')
        first = self.task_fetch(task, url)
        self.click(self.asks()[-1], '总是允许')   # 这个项目以后取 codeup://codeup.aliyun.com/org/ns 不再问
        for exc, word in ((CodeupApiError(403, 'Forbidden'), '没有读这个仓库的权限'), (SystemExit('platform.codeup.api_error'), '没给出认得出的原因')):
            with self.subTest(exc=exc):
                n = len(self.asks())
                with mock.patch.object(obj, 'api', side_effect=exc):
                    out = self.task_fetch(task, url)
                self.assertEqual(len(self.asks()), n, f'总是允许过的组织不再问：{out!r}')
                self.assertIn('err', out, out)
                for want in (url, '可能的原因', word, '下一步'):
                    self.assertIn(want, out['err'], out['err'])
        out = self.task_fetch(task, url)   # 真的去读令牌：这台机器没配，回执说清原因和下一步，不带令牌文件的路径
        self.assertIn('err', out, out)
        self.assertIn('没配，或者令牌文件读不了', out['err'], out['err'])
        self.assertNotIn('.config/codeup', out['err'], out['err'])


class FetchMrMissingEnglishTest(FetchAlwaysBase):
    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['language'] = 'en'

    def test_mr_lookup_failure_is_english_with_link_and_next_step(self):
        """英文实例：gh 没登录的回话认成没权限，回执全英文，带链接和下一步，gh 原话脱敏后放最后。"""
        self.make_remote('github.com/acme/lib.git')   # 和项目仓库同一个组织：不问主人，直接取，当场解析分支
        task = self.e.task(owner=False)
        url = 'https://github.com/acme/lib/pull/9999'
        obj = self.tk.platforms.get('github')
        err = MrLookupError('no_access', 'HTTP 401: Bad credentials (https://user:token-SECRET-311@api.github.com/x)')
        with mock.patch.object(obj, 'mr_refs', side_effect=err):
            out = self.task_fetch(task, url)
        text = str(out.get('err') or '')
        for word in (url, 'Possible cause:', 'not logged in', 'Next:', 'GitHub said:', 'Bad credentials'):
            self.assertIn(word, text, text)
        self.assertNotRegex(text, r'[\u4e00-\u9fff]', text)
        self.assertNotIn('token-SECRET-311', text)
        self.assertIn('https://api.github.com/x', text)


class FetchAlwaysEnglishTest(FetchAlwaysBase):
    """英文实例：请求正文、按钮、/perms 清单和收回的回执都是英文。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['language'] = 'en'

    def test_english_instance_gets_english_request_list_and_revoke(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        ask, = self.asks()
        labels = self.labels(ask)
        self.assertEqual(len(labels), 3)
        self.assertEqual(labels[1], 'always allow')
        body = ask['question']['title'] + '\n' + '\n'.join(ask['question']['body'])
        for word in ('Project: proj', 'github://github.com/other', 'read-only'):
            self.assertIn(word, body, body)
        self.assertNotRegex(body, r'[\u4e00-\u9fff]', body)
        self.click(ask, labels[1])
        listed = self.owner_says('/perms')
        self.assertIn('project proj', listed)
        self.assertIn('github://github.com/other', listed)
        self.assertNotRegex(listed, r'[\u4e00-\u9fff]', listed)
        self.assertNotRegex(self.owner_says('/perms revoke project:proj 1'), r'[\u4e00-\u9fff]')   # 英文写法也认
        self.assertFalse(self.P.load(self.tk)['rules'], '收回了')
        self.assertNotIn('github://github.com/other', self.owner_says('/perms'))


class TokenGitHTTP:
    """回环 HTTPS 的 smart HTTP git 服务（#313）：自签证书（实例的测试家目录里关了 git 的证书校验），只认带指定 Authorization 的请求，
    收到的每个请求（方法、路径、Authorization）都记下来；redirect 打开时一律 302 去别的主机。"""

    def __init__(self, root, real_git, pem_dir, want):
        self.root, self.real_git, self.want, self.redirect = str(root), real_git, want, False
        self.seen, self.lock = [], threading.Lock()
        pem_dir.mkdir(parents=True, exist_ok=True)
        cert, key = str(pem_dir / 'cert.pem'), str(pem_dir / 'key.pem')
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert, '-days', '2', '-subj', '/CN=127.0.0.1'],
                       check=True, capture_output=True)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def finish(self):   # TLS 连接要发 close_notify 再关，不然 git（GnuTLS）报连接被非正常终止
                try: self.wfile.flush(); self.connection.unwrap()
                except (OSError, ssl.SSLError, AttributeError): pass
                super().finish()

            def refuse(self, code, extra=()):
                self.send_response(code)
                for k, v in extra: self.send_header(k, v)
                self.end_headers()

            def cgi(self):
                path, _, query = self.path.partition('?')
                with outer.lock: outer.seen.append((self.command, path, self.headers.get('authorization')))
                if outer.redirect: return self.refuse(302, [('Location', 'https://other.example.net' + self.path)])
                if self.headers.get('authorization') != outer.want: return self.refuse(401, [('WWW-Authenticate', 'Basic realm="codeup"')])
                length = int(self.headers.get('content-length') or 0)
                body = self.rfile.read(length) if length else b''
                env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}   # 测试往服务环境里放的 git 跟踪变量不给服务端后端
                env.update({'GIT_PROJECT_ROOT': outer.root, 'GIT_HTTP_EXPORT_ALL': '1', 'PATH_INFO': path,
                            'REQUEST_METHOD': self.command, 'QUERY_STRING': query, 'CONTENT_TYPE': self.headers.get('content-type', '')})
                backend = os.path.join(os.path.dirname(outer.real_git), 'git-http-backend')
                if not os.path.exists(backend): backend = '/usr/lib/git-core/git-http-backend'
                r = subprocess.run([backend], input=body, capture_output=True, env=env)
                head, sep, payload = r.stdout.partition(b'\r\n\r\n')
                if not sep: head, sep, payload = r.stdout.partition(b'\n\n')
                status, headers = 200, []
                for raw in head.replace(b'\r\n', b'\n').split(b'\n'):
                    if not raw.strip() or b':' not in raw: continue
                    k, value = raw.decode('latin1').split(':', 1)
                    if k.lower() == 'status': status = int(value.strip().split()[0])
                    else: headers.append((k, value.strip()))
                self.send_response(status)
                for k, value in headers: self.send_header(k, value)
                self.end_headers()
                self.wfile.write(payload)

            do_GET = cgi
            do_POST = cgi

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class DeadChild:
    """替身子进程：不起真 git，一律失败并带回给定的原话。"""
    def __init__(self, argv, err):
        self.args, self.returncode, self.pid, self.err = argv, 128, 0, err

    def communicate(self, timeout=None):
        return ('', self.err)


class FetchTokenBase(FetchAlwaysBase):
    """#313 的底座：云效站点取仓库的地点换成本机回环 HTTPS 服务（只认带令牌的请求），成员写的仍是云效的 https 地址；
    实例配置里云效令牌指向测试建的一份；记下服务起的每个 git 子进程的参数和环境。"""

    TOKEN = 'pt-token-SECRET-313'
    NOISY = {'GIT_TRACE_CURL': '1', 'GIT_CURL_VERBOSE': '1', 'GIT_TRACE_REDACT': '0', 'GIT_ASKPASS': '/bin/false', 'GIT_CONFIG': '/tmp/nope-gitconfig',
             'GIT_CONFIG_COUNT': '2', 'GIT_CONFIG_KEY_0': 'credential.helper', 'GIT_CONFIG_VALUE_0': 'store',   # 本身是合法的一组：不带令牌的本地步骤原样继承也还能跑
             'GIT_CONFIG_KEY_1': 'user.name', 'GIT_CONFIG_VALUE_1': 'nope', 'GIT_CONFIG_PARAMETERS': "'user.name=nope'",
             'GIT_CONFIG_GLOBAL': '/tmp/nope-global', 'GIT_CONFIG_SYSTEM': '/tmp/nope-system', 'GIT_CONFIG_NOSYSTEM': '1'}   # GIT_CONFIG 一族里原先漏清的三个（验收 psec313-1-acc2）；不存在的文件，不带令牌的步骤原样继承也还能跑

    def setUp(self):
        super().setUp()
        self.token_path = self.e.base / 'codeup-token'
        self.token_path.write_text(self.TOKEN + '\n', encoding='utf-8')
        self.tk.CFG.setdefault('platforms', {}).setdefault('codeup', {})['token'] = str(self.token_path)
        self.server = TokenGitHTTP(self.mirror_root / 'codeup.aliyun.com', self.real_git, self.e.base / 'tls', self.basic('oauth2', self.TOKEN))
        self.addCleanup(self.server.close)
        self.origin = f'https://127.0.0.1:{self.server.port}'
        (self.e.home / '.gitconfig').write_text('[http]\n\tsslVerify = false\n', encoding='utf-8')
        cls = type(self.tk.platforms.get('codeup'))
        real = cls.parse_remote

        def parse_remote(platform, url, real=real, origin=self.origin):
            got = real(platform, url)
            return got and dataclasses.replace(got, clone_url=origin + '/' + got.path + '.git')
        for patch in (mock.patch.object(cls, 'git_origin', self.origin), mock.patch.object(cls, 'parse_remote', parse_remote)):
            patch.start(); self.addCleanup(patch.stop)
        self.calls = []
        spawn = self.tk.agents._spawn_group

        def record(argv, **kw):
            self.calls.append((list(argv), dict(kw.get('env') or {})))
            return spawn(argv, **kw)
        patch = mock.patch.object(self.tk.agents, '_spawn_group', record)
        patch.start(); self.addCleanup(patch.stop)

    def basic(self, user, token):
        return 'Basic ' + base64.b64encode((user + ':' + token).encode()).decode()

    def steps(self, *names):
        """起过的 git 子进程里子命令是这些的：(参数, 环境)。clone、fetch 走网络；for-each-ref、checkout 只动本地。"""
        return [(argv, env) for argv, env in self.calls if set(names) & set(argv)]

    def assert_no_token(self, text):
        for secret in (self.TOKEN, self.basic('oauth2', self.TOKEN)[6:], 'pt-token', 'extraHeader', 'codeup-token', str(self.token_path)):   # 令牌文件在哪也不说
            self.assertNotIn(secret, text, f'令牌或它的 base64 漏进了给任务、给主人或落盘的文字：{secret!r}')


class FetchHostTokenTest(FetchTokenBase):
    """取云效 HTTPS 仓库时服务带上主人本机的云效令牌：令牌只在走网络的三步的环境里，不进参数、不进 .git/config、不进回执、任务记录、决策日志；
    本机没有令牌时照旧失败；地址不是平台声明的那个来源时不带，环境和原来逐字一样；外围开着 git 跟踪时带令牌的那一步把它清掉；跳转不跟。"""

    def approve_mr(self, task, number=7):
        obj = self.tk.platforms.get('codeup')
        with mock.patch.object(obj, 'mr_refs', lambda link, run=None, cfg=None, api=None: ('feature', 'main')):
            out = self.task_fetch(task, f'https://codeup.aliyun.com/org/ns/lib/change/{number}')
            self.assertNotIn('err', out, out)
            ask = self.asks()[-1]
            with mock.patch.dict(os.environ, self.NOISY):   # 服务自己的环境里开着 git 跟踪和配置注入
                self.click(ask, '允许一次')
        req = self.P.get(self.tk, ask['question']['id'])
        return req, str(out) + '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))

    def test_approved_fetch_carries_the_host_token_on_clone_and_both_fetches_only(self):
        bare = self.make_remote('codeup.aliyun.com/org/ns/lib.git', branches=('feature',))
        self.set_mr_head(bare, 'codeup', 7, git('-C', str(bare), 'rev-parse', 'refs/heads/feature').stdout.strip())
        task = self.e.task(owner=False)
        req, inbox = self.approve_mr(task)
        self.assertEqual(req['status'], 'allowed', req)
        self.assertNotIn('没取成', str(req.get('result') or ''), req)   # 没带令牌服务回 401，取不到
        dest = self.ext(task)
        self.assertEqual((dest / 'feature.txt').read_text(encoding='utf-8'), 'feature\n')
        net, local = self.steps('clone', 'fetch'), self.steps('for-each-ref', 'checkout')
        self.assertEqual(len(net), 3, [argv for argv, _ in net])
        want = 'http.' + self.origin + '/.extraHeader'
        for argv, env in net:
            self.assertEqual((env.get('GIT_CONFIG_COUNT'), env.get('GIT_CONFIG_KEY_0'), env.get('GIT_CONFIG_VALUE_0')), ('1', want, 'Authorization: ' + self.basic('oauth2', self.TOKEN)))
            self.assertEqual({k for k in env if k.startswith(('GIT_TRACE', 'GIT_CONFIG', 'GIT_CURL_VERBOSE', 'GIT_ASKPASS'))},   # 外围的跟踪、配置注入都清了，只剩本次这三个
                             {'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0'})
            for gone in ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM', 'GIT_CONFIG_NOSYSTEM'):   # 外围带着的这三个也在清的范围里：原先漏了，跟着令牌进了子进程
                self.assertNotIn(gone, env, gone)
        self.assertTrue(local, 'checkout 是本地步骤')
        for argv, env in net + local:
            self.assert_no_token(' '.join(argv))
        for _argv, env in local:
            self.assertEqual(env, dict(os.environ, **self.NOISY, GIT_TERMINAL_PROMPT='0', LC_ALL='C'), '本地步骤不带令牌：环境照旧（approve_mr 那一刻外围的变量都在），一个变量不加')
        self.assertTrue(all(a == self.server.want for _m, _p, a in self.server.seen), self.server.seen)
        self.assertGreaterEqual(len(self.server.seen), 4, 'clone 的 info/refs 和上传包，两次 fetch 各至少一次 info/refs')
        self.assertIn(('POST', '/org/ns/lib.git/git-upload-pack', self.server.want), self.server.seen, '上传包那一步也带着令牌')
        self.assert_no_token(inbox + json.dumps(req, ensure_ascii=False) + json.dumps(self.t.load(task['id']), ensure_ascii=False))
        self.assert_no_token((dest / '.git' / 'config').read_text(encoding='utf-8'))
        for root, _dirs, files in os.walk(dest / '.git'):
            for name in files:
                if name == 'config': self.assert_no_token((Path(root) / name).read_text(encoding='utf-8'))
        log = (self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8')
        self.assertIn('经主人本机的云效令牌取', log)
        self.assert_no_token(log)
        self.assertEqual([a for _m, _p, a in self.server.seen if a != self.server.want], [])

    def test_without_a_token_file_the_fetch_fails_like_before_and_nothing_is_injected(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        self.token_path.unlink()
        task = self.e.task(owner=False)
        out = self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
        ask = self.asks()[-1]
        self.click(ask, '允许一次')
        req = self.P.get(self.tk, ask['question']['id'])
        text = str(out) + str(req) + '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))
        self.assertIn('失败', text, text)
        self.assertFalse(self.ext(task).exists(), '没令牌取不到，不落盘')
        self.assert_no_token(text)
        net, = self.steps('clone')
        self.assertEqual(net[1], dict(os.environ, GIT_TERMINAL_PROMPT='0', LC_ALL='C'), '不注入的那一次，环境和原来逐字一致')
        self.assertTrue([a for _m, _p, a in self.server.seen if a is None], self.server.seen)
        self.assertNotIn('fetch_host_token', (self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8'))

    def test_other_targets_never_get_the_token_and_the_env_is_unchanged(self):
        task = self.e.task(owner=False)
        self.t.make_worktree(task)
        plain = self.tk.fetch_spec(task, {'repo': 'https://codeup.aliyun.com/org/ns/lib.git'})[0]
        cases = [('https://codeup.aliyun.com/org/ns/lib.git', False)]   # 平台开关关着：同一个地址也不带
        cases += [(url, True) for url in ('git@codeup.aliyun.com:org/ns/lib.git', 'ssh://git@codeup.aliyun.com/org/ns/lib.git',   # SSH、SCP
                                          'https://codeup.aliyun.com.evil.io/org/ns/lib.git', 'https://codeup.aliyun.com:8443/org/ns/lib.git',   # 仿冒域名；非默认端口
                                          'https://github.com/org/ns/lib.git')]   # GitHub：没声明带令牌的平台
        cases.append((dict(plain, clone='https://user:pw-SECRET-313@codeup.aliyun.com/org/ns/lib.git'), True))   # 交给 git 的地址里还带着用户名密码
        for url, on in cases:
            with self.subTest(url=url):
                self.tk.CFG['platforms']['codeup']['enabled'] = on
                spec = self.tk.fetch_spec(task, {'repo': url})[0] if isinstance(url, str) else url
                seen = []

                def fail(argv, **kw):
                    seen.append(kw['env'])
                    return DeadChild(argv, "fatal: could not read Username for 'x': terminal prompts disabled")
                with mock.patch.dict(os.environ, self.NOISY), mock.patch.object(self.tk.agents, '_spawn_group', fail):
                    with self.assertRaises(ValueError): self.tk.fetch_execute(task, spec)
                    self.assertEqual(len(seen), 1)
                    self.assertEqual(seen[0], dict(os.environ, GIT_TERMINAL_PROMPT='0', LC_ALL='C'), '不注入：外围的 git 变量原样带走，一个不多一个不少')
        self.tk.CFG['platforms']['codeup']['enabled'] = True   # 对照：同一个地址、开关开着就带，上面各条确实是因为地址不带
        for url in ('https://codeup.aliyun.com/org/ns/lib.git', 'https://user:pw-SECRET-313@codeup.aliyun.com/org/ns/lib.git'):
            # 成员写的用户名密码在 fetch_spec 就剥掉、换成平台给的地址：按整理后的地址判，和干净地址一样带主人本机的令牌，成员自己写的不用
            with self.subTest(url=url):
                seen = []

                def fail(argv, **kw):
                    seen.append((argv, kw['env']))
                    return DeadChild(argv, 'fatal')
                with mock.patch.object(self.tk.agents, '_spawn_group', fail):
                    with self.assertRaises(ValueError): self.tk.fetch_execute(task, self.tk.fetch_spec(task, {'repo': url})[0])
                self.assertEqual((seen[0][1].get('GIT_CONFIG_COUNT'), seen[0][1].get('GIT_CONFIG_VALUE_0')), ('1', 'Authorization: ' + self.basic('oauth2', self.TOKEN)))
                self.assertNotIn('pw-SECRET-313', ' '.join(seen[0][0]))

    def test_custom_git_user_is_used_and_default_is_oauth2(self):
        task = self.e.task(owner=False)
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        self.server.want = self.basic('ali.yu', self.TOKEN)
        self.tk.CFG['platforms']['codeup']['git_user'] = ' ali.yu '
        self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
        self.click(self.asks()[-1], '允许一次')
        self.assertNotIn('没取成', str(self.P.get(self.tk, 'p1').get('result') or ''), '服务只认 ali.yu 这个用户名')
        self.assertEqual((self.ext(task) / 'a.txt').read_text(encoding='utf-8'), 'main\n', '服务按配置把用户名从 oauth2 换成了 ali.yu')
        net, = self.steps('clone')
        self.assertEqual(net[1]['GIT_CONFIG_VALUE_0'], 'Authorization: ' + self.basic('ali.yu', self.TOKEN))

    def test_redirect_to_another_host_is_not_followed_with_the_token(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        self.server.redirect = True
        req, inbox = self.approve_mr(task)
        text = str(req) + inbox
        self.assertIn('转到了网页', text, text)
        self.assertNotIn('other.example.net', text, '跳转目标不进回执')
        self.assert_no_token(text)
        self.assertEqual([p for _m, p, a in self.server.seen if a is not None], ['/org/ns/lib.git/info/refs'], '只发了第一个带令牌的请求，跳转目标一个都没发')

    def test_plain_http_address_is_turned_away_before_any_git_runs_or_the_token_is_read(self):
        """http:// 的云效地址（明文那头是不是同一个服务说不准，不借平台的授权）：成员一发就退回，不起 git、不读令牌，也不发权限请求。"""
        task = self.e.task(owner=False)
        self.t.make_worktree(task)
        cls = type(self.tk.platforms.get('codeup'))
        with mock.patch.object(cls, 'git_token', side_effect=AssertionError('这种地址不许读令牌文件')) as reader, \
             mock.patch.object(self.tk.agents, '_spawn_group', side_effect=AssertionError('这种地址不许起 git')):
            for url in ('http://codeup.aliyun.com/org/ns/lib.git', 'http://codeup.aliyun.com/org/ns/lib/change/7',
                        'http://user:pw-SECRET-313@codeup.aliyun.com/org/ns/lib.git'):
                with self.subTest(url=url):
                    out = self.task_fetch(task, url)
                    self.assertIn('err', out, out)
                    self.assert_no_token(str(out))
        reader.assert_not_called()
        self.assertEqual(self.asks(), [], '没发权限请求')

    def test_git_words_that_print_the_token_are_redacted_in_every_receipt(self):
        """git 没取成、原话里印着令牌时：回给任务的话、权限请求的结果、收件箱里都只剩 ***。clone 那一步（原话里是令牌原文）和合并请求的 fetch 那一步
        （原话里是请求头中的 base64）各走一遍批准后的真流程。"""
        b64 = self.basic('oauth2', self.TOKEN)[6:]
        words = {'clone': f"fatal: unable to access 'https://codeup.aliyun.com/org/ns/lib.git/': {self.TOKEN} rejected",
                 'fetch': "fatal: couldn't find remote ref refs/heads/main\ninfo: " + b64}
        self.make_remote('codeup.aliyun.com/org/ns/lib.git', branches=('feature',))
        for step in ('clone', 'fetch'):
            with self.subTest(step=step):
                task = self.e.task(owner=False)
                with mock.patch.object(self.tk.platforms.get('codeup'), 'mr_refs', lambda *a, **k: ('feature', 'main')):
                    self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib/change/7' if step == 'fetch' else 'https://codeup.aliyun.com/org/ns/lib.git')
                    ask = self.asks()[-1]
                    inner = self.tk.agents._spawn_group
                    dead = lambda argv, **kw: DeadChild(argv, words[step]) if step in argv else inner(argv, **kw)
                    with mock.patch.object(self.tk.agents, '_spawn_group', dead): self.click(ask, '允许一次')   # 批准后解析分支、取，都在这个替身下
                req = self.P.get(self.tk, ask['question']['id'])
                text = str(req) + '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))
                self.assert_no_token(text)
                self.assertIn('git 原话：' if step == 'fetch' else 'git clone 失败：', text, text)
                self.assertIn('***', text, '原话里的令牌换成 ***，原话本身照旧带到')
                self.assertFalse(self.ext(task).exists(), '没取成不落盘')
                self.assert_no_token((self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8'))


class FetchProjectTokenTest(FetchTokenBase):
    """项目自己的 codeup_token 是唯一真源：取仓库用项目令牌、决策日志写项目来源不带值；项目密钥坏了失败关闭、不回退主机、审批正文不碰任何令牌文件；别的正常项目照常用主机令牌。"""
    PROJECT = 'pt-project-SECRET-313'

    def test_project_token_is_used_for_fetch_and_logged_without_value(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        proj = self.tk.members.container_of_task(self.tk._me(), task)
        self.tk.psecrets.set_secret(self.tk._me(), proj, 'codeup_token', self.PROJECT)
        self.server.want = self.basic('oauth2', self.PROJECT)
        self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
        ask = self.asks()[-1]
        self.click(ask, '允许一次')
        req = self.P.get(self.tk, ask['question']['id'])
        self.assertNotIn('没取成', str(req.get('result') or ''), req)
        self.assertEqual((self.ext(task) / 'a.txt').read_text(encoding='utf-8'), 'main\n')
        self.assertTrue(all(a == self.server.want for _m, _p, a in self.server.seen), self.server.seen)
        log = (self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8')
        self.assertIn(f'经项目 {proj} 自己的平台令牌取', log)
        self.assertNotIn(self.PROJECT, log)
        self.assert_no_token(log)

    def test_broken_project_secret_fails_closed_and_perm_lines_open_no_token_file(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        proj = self.tk.members.container_of_task(self.tk._me(), task)
        self.tk.psecrets.set_secret(self.tk._me(), proj, 'codeup_token', self.PROJECT)
        sec = self.e.inst / 'state' / 'project-secrets' / proj / 'secrets.json'
        os.chmod(sec, 0o644)
        opened = []
        real_open = open
        targets = {str(sec), str(self.token_path)}
        def counting(file, *a, **kw):
            if str(file) in targets: opened.append(str(file))
            return real_open(file, *a, **kw)
        with mock.patch('builtins.open', counting), mock.patch('io.open', counting):
            out = self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
        ask = self.asks()[-1]
        self.assertEqual(opened, [], '审批正文 fetch_perm_lines 不打开项目或主机令牌文件')
        with mock.patch('builtins.open', counting), mock.patch('io.open', counting):
            self.click(ask, '允许一次')
        req = self.P.get(self.tk, ask['question']['id'])
        text = str(req) + '\n' + '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id']))
        self.assertIn('取不了仓库', text)
        self.assertIn('0644', text)
        self.assertNotIn(self.PROJECT, text); self.assertNotIn(self.TOKEN, text)
        self.assertNotIn(str(self.token_path), opened, '项目密钥坏了：主机令牌文件 0 次打开')
        log = (self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8')
        self.assertIn('fetch_secrets_broken', log); self.assertNotIn(self.PROJECT, log)
        self.assert_no_token(text + log)
        # 另一个正常项目照常用主机令牌
        other = self.e.base / 'proj2'; shutil.copytree(self.e.repo, other)
        task2 = self.e.task(owner=False, repo=str(other))
        self.assertEqual(self.tk.members.container_of_task(self.tk._me(), task2) != proj, True)
        self.server.want = self.basic('oauth2', self.TOKEN)
        self.task_fetch(task2, 'https://codeup.aliyun.com/org/ns/lib.git')
        ask2 = self.asks()[-1]
        self.click(ask2, '允许一次')
        req2 = self.P.get(self.tk, ask2['question']['id'])
        self.assertNotIn('没取成', str(req2.get('result') or ''), req2)
        log2 = (self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8')
        self.assertIn('经主人本机的云效令牌取', log2)


    def test_mr_link_uses_project_token_and_invalid_token_names_the_project(self):
        """云效 MR 链接：项目 codeup_token 取仓库和查分支成功；项目令牌被接口判 InvalidToken 时报项目自己的令牌，
        点名 secret set，绝不误报成这台机器上的账号没登录。"""
        bare = self.make_remote('codeup.aliyun.com/org/ns/lib.git', branches=('feature',))
        self.set_mr_head(bare, 'codeup', 7, git('-C', str(bare), 'rev-parse', 'refs/heads/feature').stdout.strip())
        task = self.e.task(owner=False)
        proj = self.tk.members.container_of_task(self.tk._me(), task)
        self.tk.psecrets.set_secret(self.tk._me(), proj, 'codeup_token', self.PROJECT)
        self.server.want = self.basic('oauth2', self.PROJECT)
        obj = self.tk.platforms.get('codeup')
        seen = []
        def api(method, url, body=None, token_path='', token=''):
            seen.append((method, token, token_path))
            if '/repositories/org%2Fns%2Flib' in url: return {'id': 42}
            return {'sourceBranch': 'feature', 'targetBranch': 'main'}
        with mock.patch.object(obj, 'api', api):
            out = self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib/change/7')
            self.assertNotIn('err', out, out)
            ask = self.asks()[-1]
            self.click(ask, '允许一次')
        req = self.P.get(self.tk, ask['question']['id'])
        self.assertEqual(req['status'], 'allowed', req)
        self.assertNotIn('没取成', str(req.get('result') or ''), req)
        self.assertEqual((self.ext(task) / 'feature.txt').read_text(encoding='utf-8'), 'feature\n')
        self.assertTrue(seen and all(t == self.PROJECT and p == '' for _m, t, p in seen), seen)
        self.assertNotIn(self.PROJECT, '\n'.join(x.get('text', '') for x in self.t.inbox_items(task['id'])))
        task2 = self.e.task(owner=False)
        def bad(method, url, body=None, token_path='', token=''):
            raise CodeupApiError(401, '{"errorCode":"InvalidToken"}')
        with mock.patch.object(obj, 'api', bad):
            out2 = self.task_fetch(task2, 'https://codeup.aliyun.com/org/ns/lib/change/7')
            self.assertNotIn('err', out2, out2)
            ask2 = self.asks()[-1]
            self.click(ask2, '允许一次')
        req2 = self.P.get(self.tk, ask2['question']['id'])
        text2 = str(req2.get('result') or '') + '\n' + '\n'.join(x.get('text', '') for x in self.t.inbox_items(task2['id']))
        for want in (f'项目 {proj} 自己的 Codeup 令牌无效或已过期', f'tasks.py secret set {proj} codeup_token', '值走标准输入'):
            self.assertIn(want, text2, text2)
        self.assertNotIn('这台机器在 Codeup 上的账号没登录', text2)
        self.assertFalse(self.ext(task2).exists(), '没取到就不落盘')

    def test_platform_without_secret_name_never_reads_the_project_token(self):
        task = self.e.task(owner=False)
        self.t.make_worktree(task)
        obj = self.tk.platforms.get('codeup')
        spec = self.tk.fetch_spec(task, {'repo': 'https://codeup.aliyun.com/org/ns/lib.git'})[0]
        seen = []
        def dead(argv, **kw):
            seen.append(kw['env'])
            return DeadChild(argv, 'fatal')
        with mock.patch.object(obj, 'secret_name', ''), \
             mock.patch.object(self.tk.psecrets, 'resolve_codeup_token', side_effect=AssertionError('未声明 secret_name 的平台不许读项目 token')), \
             mock.patch.object(self.tk.agents, '_spawn_group', dead):
            with self.assertRaises(ValueError): self.tk.fetch_execute(task, spec)
        self.assertEqual(len(seen), 1)
        self.assertNotIn('GIT_CONFIG_VALUE_0', seen[0])


class FetchPermTokenLineTest(FetchTokenBase):
    """请求正文里那句带令牌的说明：云效 HTTPS 的项目外仓库有（中英文都有），别的没有；写正文时绝不打开令牌文件。"""

    def test_codeup_https_ask_carries_the_token_line_without_opening_the_token_file(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        self.make_remote('github.com/other/lib.git')
        cls = type(self.tk.platforms.get('codeup'))
        task = self.e.task(owner=False)
        missing = self.e.base / 'no-such-codeup-token'   # 令牌文件指向不存在的路径：写正文要是去开它，这里就记下来（开了也是白开，所以不能只靠文件在不在）
        self.tk.CFG['platforms']['codeup']['token'] = str(missing)
        opened, real_open = [], open

        def counting_open(file, *args, **kw):
            if str(file) == str(missing): opened.append(file)
            return real_open(file, *args, **kw)
        with mock.patch('builtins.open', counting_open), mock.patch('io.open', counting_open), \
             mock.patch.object(cls, 'git_token', side_effect=AssertionError('写请求正文时不许读令牌文件')) as reader:
            self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
            self.task_fetch(task, 'https://github.com/other/lib.git')
            self.task_fetch(task, 'git@codeup.aliyun.com:org/ns/lib.git')
        reader.assert_not_called()
        self.assertEqual(opened, [], f'写请求正文时打开了令牌文件 {len(opened)} 次')
        cu, gh, ssh = [ask['question']['body'] for ask in self.asks()]
        self.assertIn('批准后服务按项目优先、主机兜底的规则给这次取仓库带上云效访问令牌，令牌不进任务。', cu)
        self.assertNotIn('云效访问令牌', '\n'.join(gh + ssh))
        self.assert_no_token('\n'.join(cu))


class FetchPermTokenLineEnglishTest(FetchTokenBase):
    """英文实例的那一句是英文。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['language'] = 'en'

    def test_english_ask_line(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
        body = '\n'.join(self.asks()[-1]['question']['body'])
        self.assertIn('attaches the Codeup access token to this fetch', body, body)
        self.assertNotRegex(body, r'[\u4e00-\u9fff]', body)


class FetchRepoPlatformTest(unittest.TestCase):
    def test_only_the_declared_https_origin_gets_the_host_token(self):
        """平台层（#313）：交给 git 的地址和平台声明的来源一字不差才带本机令牌——https、默认端口（写不写一样）、host 分毫不差、不带用户名密码；
        http、ssh、scp、非默认端口、仿冒域名、别的站点、带 user:pass@ 的、带查询串的都不带；没声明来源的平台（GitHub）永远不带；令牌文件没有也不带。"""
        cu, gh = platforms.get('codeup'), platforms.get('github')
        d = tempfile.mkdtemp(); tok = os.path.join(d, 'tok')
        cfg = {'platforms': {'codeup': {'token': tok, 'git_user': '  '}}}
        self.assertIsNone(cu.git_auth({'clone': 'https://codeup.aliyun.com/org/ns/lib.git'}, cfg), '令牌文件还没有：不带')
        Path(tok).write_text('  tok-313\n', encoding='utf-8')
        for url in ('https://codeup.aliyun.com/org/ns/lib.git', 'https://codeup.aliyun.com:443/org/ns/lib.git', 'https://CODEUP.ALIYUN.COM/org/ns/lib.git'):
            self.assertEqual(cu.git_auth({'clone': url}, cfg), ('https://codeup.aliyun.com', 'oauth2', 'tok-313'), url)
        for url in ('http://codeup.aliyun.com/org/ns/lib.git', 'https://codeup.aliyun.com:8443/org/ns/lib.git', 'https://codeup.aliyun.com:bad/org/ns/lib.git',
                    'https://codeup.aliyun.com.evil.io/org/ns/lib.git', 'https://codeup.aliyun.com@evil.io/org/ns/lib.git', 'https://user:pw@codeup.aliyun.com/org/ns/lib.git',
                    'https://codeup.aliyun.com/org/ns/lib.git?x=1', 'https://codeup.aliyun.com/org/ns/lib.git#frag', 'ssh://git@codeup.aliyun.com/org/ns/lib.git', 'git@codeup.aliyun.com:org/ns/lib.git', '', None):
            with self.subTest(url=url):
                self.assertFalse(cu.git_auth_accepts({'clone': url}), url)
                self.assertIsNone(cu.git_auth({'clone': url}, cfg), url)
        for url in ('https://github.com/org/ns/lib.git', 'https://codeup.aliyun.com/org/ns/lib.git'):
            self.assertIsNone(gh.git_auth({'clone': url}, {'platforms': {'github': {'token': tok}}}), '没声明来源的平台永远不带')

    def warnings(self):
        """收 bridge 记录器的日志记录。自己挂处理器，不用 assertNoLogs（README 写的是 Python 3.9 起，它 3.10 才有）。"""
        rows, handler = [], logging.Handler()
        handler.emit = rows.append
        logger = logging.getLogger('bridge')
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        return rows

    def test_malformed_address_is_answered_false_with_one_warning_that_carries_no_address(self):
        """平台层：写坏了的地址（端口不是数字或超出范围、方括号不配对、NFKC 归一后变样的字符）照旧回答 False、不抛，不带令牌；
        原先这一条是静默的，现在每条记一条 warning：只带错误的种类，不带地址——地址里可能带着用户名密码，ValueError 的原文里也有 netloc。
        写得好但不是声明的来源的（http、别的端口、带用户名密码、带查询串、片段）照旧 False，不记日志；没声明来源的平台连日志也不记。"""
        cu, gh, rows = platforms.get('codeup'), platforms.get('github'), self.warnings()
        cfg = {'platforms': {'codeup': {}}}   # 令牌文件走默认路径：这里只判地址，不该读到令牌
        for url in ('https://codeup.aliyun.com:bad/org/ns/lib.git', 'https://codeup.aliyun.com:99999/org/ns/lib.git', 'https://codeup.aliyun.com:-1/org/ns/lib.git',
                    'https://codeup.aliyun.com:443:5/org/ns/lib.git', 'https://[codeup.aliyun.com/org/ns/lib.git', 'https://codeup.aliyun.com]/org/ns/lib.git',
                    'https://ali:pw-SECRET-313@codeup.aliyun.com：443/org/ns/lib.git'):   # 全角冒号：NFKC 那条 ValueError 的原文里带着 netloc（含密码）
            with self.subTest(url=url):
                self.assertIs(cu.git_auth_accepts({'clone': url}), False)
                self.assertIsNone(cu.git_auth({'clone': url}, cfg))
        said = [(logging.WARNING, 'git token origin check turned away a malformed address (ValueError)')]
        self.assertEqual([(r.levelno, r.getMessage()) for r in rows], said * 14, '每条地址判两次（直接一次、git_auth 里再一次），各记一条 warning')
        for url in ('http://codeup.aliyun.com/org/ns/lib.git', 'https://codeup.aliyun.com:8443/org/ns/lib.git', 'https://user:pw@codeup.aliyun.com/org/ns/lib.git',
                    'https://codeup.aliyun.com/org/ns/lib.git?x=1', 'https://codeup.aliyun.com/org/ns/lib.git#frag', 'git@codeup.aliyun.com:org/ns/lib.git',
                    'https://github.com/org/ns/lib.git', '', None):
            self.assertIs(cu.git_auth_accepts({'clone': url}), False, url)
        self.assertIs(gh.git_auth_accepts({'clone': 'https://github.com:bad/org/ns/lib.git'}), False)
        self.assertIs(cu.git_auth_accepts({'clone': 'https://codeup.aliyun.com/org/ns/lib.git'}), True)
        self.assertIs(cu.git_auth_accepts({'clone': 'https://codeup.aliyun.com:443/org/ns/lib.git'}), True)
        self.assertEqual(len(rows), 14, '写得好但不是声明的来源、没声明来源的平台、收得下的地址：都不记日志')

    def test_missing_token_file_is_quiet_and_an_unreadable_or_undecodable_one_says_so_without_the_token_or_path(self):
        """平台层：令牌文件不存在返回空串、不记日志（正常的没配，取仓库那一头像原来一样失败，不报噪声）；文件在却读不了（这里是个目录）、
        或不是 UTF-8，也返回空串、不抛，但各记一条 warning：只带错误的种类，不带令牌内容，也不带文件路径（路径是凭据的位置，OSError 的原文里有它）。
        这几种之下取仓库都不带令牌。"""
        cu, d, rows = platforms.get('codeup'), tempfile.mkdtemp(), self.warnings()
        folder, junk = os.path.join(d, 'token-is-a-directory'), os.path.join(d, 'token-not-utf8')
        os.mkdir(folder)
        Path(junk).write_bytes(b'\xff\xfe tok-SECRET-313\n')
        want = []   # 日志记录一路累加，期望值也累加
        for token, why in ((os.path.join(d, 'no-such-token'), None), (folder, 'IsADirectoryError'), (junk, 'UnicodeDecodeError')):
            with self.subTest(token=os.path.basename(token)):
                cfg = {'platforms': {'codeup': {'token': token}}}
                self.assertEqual(cu.git_token(cfg), '')
                self.assertIsNone(cu.git_auth({'clone': 'https://codeup.aliyun.com/org/ns/lib.git'}, cfg))
                if why: want += [(logging.WARNING, f'codeup token file cannot be read ({why}): fetching without the host token')] * 2   # 直接读一次、git_auth 里再读一次，各记一条
                self.assertEqual([(r.levelno, r.getMessage()) for r in rows], want, '文件不存在不报噪声；读不了、编码坏各记一条')
        said = ' '.join(r.getMessage() for r in rows)
        for secret in ('tok-SECRET-313', d, 'token-not-utf8', 'token-is-a-directory', 'no-such-token'): self.assertNotIn(secret, said, secret)

    def test_mr_lookup_failures_carry_a_reason_and_the_platform_words(self):
        """平台层：gh 的回话按字样认原因（404 找不到、没登录或 403 没权限、连不上、回的不是 JSON），云效接口的 SystemExit 在 mr_refs 里收成原因错；
        令牌文件读不了算没配令牌，原话里不带路径；create_mr 那头照旧是 SystemExit。"""
        gh, cu = platforms.get('github'), platforms.get('codeup')
        link = gh.parse_mr_url('https://github.com/acme/lib/pull/9999')

        def run(text, rc=1, err=True):
            return lambda *a, **kw: types.SimpleNamespace(returncode=rc, stdout='' if err else text, stderr=text if err else '')
        for text, why in (('HTTP 404: Not Found (https://api.github.com/repos/acme/lib/pulls/9999)', 'missing'),
                          ('To get started with GitHub CLI, please run:  gh auth login', 'no_access'),
                          ('HTTP 403: Resource not accessible by integration', 'no_access'),
                          ('dial tcp: lookup api.github.com: no such host', 'offline'), ('something odd', 'unknown'),
                          ('not json', 'bad_reply')):
            with self.subTest(text=text):
                with self.assertRaises(MrLookupError) as got: gh.mr_refs(link, run=run(text, 0 if text == 'not json' else 1, text != 'not json'))
                self.assertEqual((got.exception.why, got.exception.detail), (why, text))
        self.assertEqual(gh.mr_refs(link, run=run(json.dumps({'headRefName': 'f', 'baseRefName': 'm'}), 0, False)), ('f', 'm'))
        clink = cu.parse_mr_url('https://codeup.aliyun.com/org/path/repo/change/77')
        cfg = {'platforms': {'codeup': {'api': 'https://api.example/oapi/v1/codeup/organizations'}}}
        d = tempfile.mkdtemp(); tok = os.path.join(d, 'tok'); open(tok, 'w').write('x')
        here = dict(cfg, platforms={'codeup': {'api': 'https://api.example/x', 'token': tok}})
        for exc, why, detail in ((CodeupApiError(404, 'Repo.NotFound'), 'missing', 'Repo.NotFound'), (CodeupApiError(403, 'Forbidden'), 'no_access', 'Forbidden'),
                                 (CodeupApiError(500, 'boom'), 'unknown', 'boom'), (SystemExit('platform.codeup.api_error'), 'unknown', ''),
                                 (urllib.error.URLError('no route'), 'offline', ''), (TimeoutError(), 'offline', ''),
                                 (ValueError('not json'), 'bad_reply', ''), (RuntimeError('/home/u/secret/' + 'tok'), 'unknown', '')):
            def api(method, url, body=None, token_path='', exc=exc): raise exc
            with self.subTest(exc=exc):
                with self.assertRaises(MrLookupError) as got: cu.mr_refs(clink, api=api, cfg=here)
                self.assertEqual((got.exception.why, got.exception.detail), (why, detail))
                self.assertNotIn('/home/u/secret', str(got.exception))
        def no_file(method, url, body=None, token_path=''): raise FileNotFoundError(token_path)
        c = dict(cfg, platforms={'codeup': {'token': os.path.join(d, 'missing')}})
        with self.assertRaises(MrLookupError) as got: cu.mr_refs(clink, api=no_file, cfg=c)   # 令牌文件读不了
        self.assertEqual((got.exception.why, got.exception.detail), ('no_token', ''), f'{got.exception.why}: 令牌文件的路径不进原话')
        self.assertNotIn(d, str(got.exception))
        self.assertIsInstance(got.exception, ValueError)
        def boom(method, url, body=None, token_path=''): raise CodeupApiError(500, 'boom')
        with self.assertRaises(SystemExit) as got: cu.create_mr('https://codeup.aliyun.com/org/path/repo.git', 's', 't', 'ti', 'b', cfg=cfg, api=boom)
        self.assertEqual(str(got.exception), 'Codeup 接口 500：boom')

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
