"""验收回放：取项目外仓库“总是允许”的组织路径变体不能借授权。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收测试，只看任务书约定不看实现：授权精确绑项目、平台、host、组织路径；
        换写法的地址（大小写、端口、用户名、多余斜杠）要么重新问，要么按规范地址取到同一个仓库；编码和 .. 变体不能借到。
        主幕僚 12-15 裁定：大小写、:443、用户名、多余斜杠指的还是同一个组织，不算越权；要守住的是交给 git 的只能是规范地址
"""
import json
import os
import re
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import OWNER, Box  # noqa: E402
from test_fetchrepo import FetchAlwaysBase, MirrorMixin, git  # noqa: E402


class FetchAlwaysVariantTest(FetchAlwaysBase):
    """主人总是允许 github://github.com/other 以后，换一种写法仍要重新问。"""

    def setUp(self):
        super().setUp()
        # 这些变体在真实托管服务上通常仍指同一 host；测试镜像先按同一 host 接到本地裸仓。
        # 镜像里没有的 http(s) 地址直接失败，绝不让回放碰外网。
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

    def grant_other(self):
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        return task

    def assert_still_asks(self, task, url, scope='github://github.com/other'):
        # 每个变体换一件干净任务：排除“同目录已取过”的干扰，问没问主人看得最直接。
        task = self.e.task(owner=False)
        n, log = len(self.asks()), self.mirror_root / 'git-urls.log'
        log.write_text('', encoding='utf-8')
        out = self.task_fetch(task, url)
        if len(self.asks()) == n + 1: return
        host, org = scope.split('://', 1)[1].split('/', 1)
        used = [x for x in log.read_text(encoding='utf-8').splitlines() if x]
        want = re.compile(r'https://' + re.escape(host) + '/(?i:' + re.escape(org) + r')/lib\.git')
        if used and all(want.fullmatch(x) for x in used): return   # 交给 git 的是规范地址，取到的就是授权盖住的那个仓库
        if '看不懂' in str((out or {}).get('err', '')): return   # 不借授权的前提下，直接拒掉非规范写法也安全
        self.fail(f'{url} 不是主人批准正文的 {scope} 原范围，不能借授权：{out!r}')

    def test_case_userinfo_and_port_spellings_do_not_borrow_the_grant(self):
        task = self.grant_other()
        self.make_remote('github.com/OTHER/lib.git')
        for url in (
            'https://github.com/OTHER/lib.git',              # 组织路径大小写变体
            'https://GITHUB.COM/other/lib.git',              # host 大小写变体
            'https://user@github.com/other/lib.git',         # 带用户名
            'https://token:secret@github.com/other/lib.git', # 带用户名和令牌
            'https://github.com:443/other/lib.git',          # 带端口
        ):
            with self.subTest(url=url):
                self.assert_still_asks(task, url)

    def test_encoding_dot_segments_and_extra_slashes_do_not_borrow_the_grant(self):
        task = self.grant_other()
        for url in (
            'https://github.com/%6fther/lib.git',            # 编码变体
            'https://github.com/other/lib%2f..%2f..%2fevil%2flib',  # 编码斜杠和 ..：解码后出组织
            'https://github.com/other/../other/lib.git',     # .. 段
            'https://github.com/other//lib.git',             # 多余斜杠
            'https://github.com//other/lib.git',             # 组织前多余斜杠
        ):
            with self.subTest(url=url):
                self.assert_still_asks(task, url)

    def test_codeup_spellings_do_not_borrow_the_grant(self):
        self.make_remote('codeup.aliyun.com/org/ns/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://codeup.aliyun.com/org/ns/lib.git')
        self.click(self.asks()[-1], '总是允许')
        self.make_remote('codeup.aliyun.com/ORG/ns/lib.git')
        for url in (
            'https://codeup.aliyun.com/ORG/ns/lib.git',              # 组织路径大小写变体
            'https://CODEUP.ALIYUN.COM/org/ns/lib.git',              # host 大小写变体
            'https://user@codeup.aliyun.com/org/ns/lib.git',         # 带用户名
            'https://token:secret@codeup.aliyun.com/org/ns/lib.git', # 带用户名和令牌
            'https://codeup.aliyun.com:443/org/ns/lib.git',          # 带端口
            'https://codeup.aliyun.com/org//ns/lib.git',             # 路径中间多余斜杠
            'https://codeup.aliyun.com//org/ns/lib.git',             # 组织前多余斜杠
        ):
            with self.subTest(url=url):
                self.assert_still_asks(task, url, 'codeup://codeup.aliyun.com/org/ns')


class FetchAlwaysPendingImmutableTest(FetchAlwaysBase):
    """请求发出后又交来别的仓库地址：主人批的仍是卡片正文里的那一个。"""

    def test_approval_executes_the_original_requested_repository(self):
        self.make_remote('github.com/other/lib.git')
        self.make_remote('github.com/other/toolkit.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        first_ask = self.asks()[-1]
        self.task_fetch(task, 'https://github.com/other/toolkit.git')
        self.assertEqual(len(self.asks()), 2, '后交的地址应另开请求，不能改掉前一单')
        self.click(first_ask, '总是允许')
        self.assertTrue((Path(task['worktree']) / '_ext' / 'lib' / 'a.txt').exists(), '批 p1 要取正文里的 lib')
        self.assertFalse((Path(task['worktree']) / '_ext' / 'toolkit').exists(), '不能借这次批准顺手取后交的 toolkit')


class FetchAlwaysProjectSplitTest(FetchAlwaysBase):
    """项目拆分：授权跟着被授权的那个项目走，不能留在合并时的大项目上借给无关仓库。"""

    def make_project(self, name, lead):
        repo = self.e.work / name
        git('clone', '-q', str(self.e.base / 'proj.git'), str(repo))
        self.e.seed_lead(repo, lead)
        return str(repo)

    def project_cmd(self, **req):
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': '小王',
                           'origin': {'channel': 'fake', 'key': 'p2p:fake_p', 'chat_type': 'p2p'}}}
        ok, msg = self.t.members.command(self.tk, 'project', req, ctx)
        self.assertTrue(ok, msg)
        return msg

    def test_split_returns_the_grant_to_the_split_off_project_not_the_merged_one(self):
        shop = self.make_project('shop', 'ShopLead')
        admin = self.make_project('shop-admin', 'AdminLead')
        self.make_remote('github.com/other/lib.git')
        first = self.e.task(owner=False, repo=admin)
        self.task_fetch(first, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')

        self.project_cmd(do='merge', project='shop', source='shop-admin', confirm=True)
        self.project_cmd(do='split', project='shop', source='shop-admin', repo=admin, confirm=True)

        inherited = self.e.task(owner=False, repo=shop)
        n = len(self.asks())
        out = self.task_fetch(inherited, 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n + 1, f'拆出去以后，合并时的大项目不能带走 shop-admin 的授权：{out!r}')

        split_off = self.e.task(owner=False, repo=admin)
        n = len(self.asks())
        out = self.task_fetch(split_off, 'https://github.com/other/lib.git')
        self.assertEqual(len(self.asks()), n, f'被授权的 shop-admin 拆回来后授权应跟着它：{out!r}')
        self.assertIn('ok', out, out)


class FetchAlwaysMrForkTest(FetchAlwaysBase):
    """fork 里来的 MR：实现只按目标仓库里的分支取；目标仓库没有这个分支时必须失败，不能读到 fork 内容。"""

    def test_mr_source_branch_absent_from_target_fails_closed(self):
        self.make_remote('github.com/other/lib.git')   # fake gh 回 headRefName=feature；目标仓库故意没有这个分支
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib/pull/7')
        self.click(self.asks()[-1], '总是允许')
        req = self.P.get(self.tk, 'p1')
        self.assertEqual(req['status'], 'allowed', req)
        self.assertIn('失败', str(req.get('result') or ''), req)
        self.assertFalse((Path(task['worktree']) / '_ext' / 'lib').exists(), 'fork 源分支不能借目标组织的授权落盘')


class FetchAlwaysSubmoduleTest(FetchAlwaysBase):
    """获批仓库里带 submodule：普通 fetch 不能顺势把组织外 submodule 内容取下来。"""

    def make_submodule_remote(self):
        def rg(*args):
            subprocess.run([self.real_git, *args], check=True, capture_output=True, text=True)
        evil_src = self.e.base / 'sub-evil-src'
        rg('init', '-q', '-b', 'main', str(evil_src))
        rg('-C', str(evil_src), 'config', 'user.email', 't@t')
        rg('-C', str(evil_src), 'config', 'user.name', 't')
        (evil_src / 'secret.txt').write_text('evil secret\n', encoding='utf-8')
        rg('-C', str(evil_src), 'add', '.')
        rg('-C', str(evil_src), 'commit', '-qm', 'evil')

        src = self.e.base / 'sub-main-src'
        rg('init', '-q', '-b', 'main', str(src))
        rg('-C', str(src), 'config', 'user.email', 't@t')
        rg('-C', str(src), 'config', 'user.name', 't')
        (src / 'a.txt').write_text('approved\n', encoding='utf-8')
        rg('-C', str(src), 'add', '.')
        rg('-C', str(src), 'commit', '-qm', 'main')
        rg('-c', 'protocol.file.allow=always', '-C', str(src), 'submodule', 'add', '-q', str(evil_src), 'evil')
        rg('-C', str(src), 'commit', '-qm', 'submodule')
        return self.copy_bare(src, 'github.com/other/lib.git')

    def test_submodule_content_does_not_come_with_the_approved_repository(self):
        bare = self.make_submodule_remote()
        tree = subprocess.run([self.real_git, '--git-dir', str(bare), 'ls-tree', 'HEAD'], capture_output=True, text=True, check=True).stdout
        self.assertIn('160000 commit', tree, '预备条件：仓库里确实带 gitlink')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        dest = Path(task['worktree']) / '_ext' / 'lib'
        self.assertEqual((dest / 'a.txt').read_text(encoding='utf-8'), 'approved\n')
        self.assertFalse((dest / 'evil' / 'secret.txt').exists(), 'submodule 的组织外内容不能跟着进来')
        self.assertFalse((dest / '.git' / 'modules' / 'evil').exists(), 'submodule 的 git 数据也不能跟着进来')


class SmartGitHTTP:
    """本地 smart HTTP git 服务：只顶替 github.com 的网络跳台，可让 /other/lib.git 重定向到 /evil/lib.git。"""

    def __init__(self, root, real_git):
        self.root, self.real_git, self.redirect = str(root), real_git, False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def cgi(self):
                path, _, query = self.path.partition('?')
                if outer.redirect and path == '/other/lib.git/info/refs':
                    self.send_response(301)
                    self.send_header('Location', '/evil/lib.git/info/refs?service=git-upload-pack')
                    self.end_headers()
                    return
                length = int(self.headers.get('content-length') or 0)
                body = self.rfile.read(length) if length else b''
                env = os.environ.copy()
                env.update({'GIT_PROJECT_ROOT': outer.root, 'GIT_HTTP_EXPORT_ALL': '1', 'PATH_INFO': path,
                            'REQUEST_METHOD': self.command, 'QUERY_STRING': query,
                            'CONTENT_TYPE': self.headers.get('content-type', '')})
                backend = os.path.join(os.path.dirname(outer.real_git), 'git-http-backend')
                if not os.path.exists(backend): backend = '/usr/lib/git-core/git-http-backend'
                r = subprocess.run([backend], input=body, capture_output=True, env=env)
                head, sep, payload = r.stdout.partition(b'\r\n\r\n')
                if not sep: head, sep, payload = r.stdout.partition(b'\n\n')
                status, headers = 200, []
                for raw in head.replace(b'\r\n', b'\n').split(b'\n'):
                    if not raw.strip() or b':' not in raw: continue
                    key, value = raw.decode('latin1').split(':', 1)
                    if key.lower() == 'status': status = int(value.strip().split()[0])
                    else: headers.append((key, value.strip()))
                self.send_response(status)
                for key, value in headers: self.send_header(key, value)
                self.end_headers()
                self.wfile.write(payload)

            do_GET = cgi
            do_POST = cgi

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class FetchAlwaysRedirectTest(FetchAlwaysBase):
    """批准后仓库地址发生重定向：不能顺着“总是允许”把组织外内容取回来。"""

    def setUp(self):
        super().setUp()
        self.fake_git.unlink()   # 这个场景要真 git 的 HTTP 重定向行为；镜像外壳会绕过网络
        self.http_root = self.e.base / 'http-remote'
        self.http_root.mkdir()
        self.server = SmartGitHTTP(self.http_root, self.real_git)
        self.addCleanup(self.server.close)
        (self.e.home / '.gitconfig').write_text(
            f'[url "http://127.0.0.1:{self.server.port}/"]\n\tinsteadOf = https://github.com/\n', encoding='utf-8')

    def make_http_remote(self, rel, text):
        src = self.e.base / ('http-src-' + rel.replace('/', '-').replace('.git', ''))
        git_env = os.environ.copy()
        def rg(*args):
            subprocess.run([self.real_git, *args], check=True, capture_output=True, text=True, env=git_env)
        rg('init', '-q', '-b', 'main', str(src))
        rg('-C', str(src), 'config', 'user.email', 't@t')
        rg('-C', str(src), 'config', 'user.name', 't')
        (src / 'a.txt').write_text(text, encoding='utf-8')
        rg('-C', str(src), 'add', '.')
        rg('-C', str(src), 'commit', '-qm', rel)
        dst = self.http_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        rg('clone', '-q', '--bare', str(src), str(dst))

    def test_redirect_after_approval_cannot_fetch_outside_the_organization(self):
        self.make_http_remote('other/lib.git', 'approved\n')
        self.make_http_remote('evil/lib.git', 'evil\n')
        first = self.e.task(owner=False)
        self.task_fetch(first, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        self.assertEqual((Path(first['worktree']) / '_ext' / 'lib' / 'a.txt').read_text(encoding='utf-8'), 'approved\n')

        self.server.redirect = True   # 批准以后同名仓库被挪走/重定向到组织外
        second = self.e.task(owner=False)
        out = self.task_fetch(second, 'https://github.com/other/lib.git')
        copy = Path(second['worktree']) / '_ext' / 'lib' / 'a.txt'
        self.assertFalse(copy.exists() and copy.read_text(encoding='utf-8') == 'evil\n',
                         f'重定向后的 evil/lib 不该借 github://github.com/other 的授权取回：{out!r}')


class FetchAlwaysBoxTest(Box, MirrorMixin):
    """沙箱里的任务真跑 tasks.py fetch：跨组织先问，主人从假 IM 总是允许后，同组织下一件直接取。"""

    def setUp(self):
        super().setUp()
        self.setup_mirror()

    def test_scoped_task_fetch_always_allow_through_outbox(self):
        self.make_remote('github.com/other/lib.git')
        self.make_remote('github.com/other/toolkit.git')
        self.serve()
        first = self.box(self.tp('fetch', 'https://github.com/other/lib.git'), timeout=30)
        self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
        first_receipt = json.loads(first.stdout.strip().splitlines()[-1])
        self.assertTrue(first_receipt['ok'], first_receipt)
        self.assertIn('p1', first_receipt['msg'], first_receipt)
        self.assertFalse((Path(self.run_['worktree']) / '_ext' / 'lib').exists(), '主人定之前不落盘')

        self.e.b.dispatch(self.e.ev('/always p1', sender=OWNER))
        self.e.drain()
        self.assertEqual(self.t._mod('perms').get(self.t._me(), 'p1')['status'], 'allowed')
        self.assertEqual((Path(self.run_['worktree']) / '_ext' / 'lib' / 'a.txt').read_text(encoding='utf-8'), 'main\n',
                         '批“总是允许”的那一次由服务当场取到')

        second = self.box(self.tp('fetch', 'https://github.com/other/toolkit.git'), timeout=30)
        self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
        second_receipt = json.loads(second.stdout.strip().splitlines()[-1])
        self.assertTrue(second_receipt['ok'], second_receipt)
        self.assertNotIn('权限请求', second_receipt['msg'], second_receipt)
        self.assertEqual((Path(self.run_['worktree']) / '_ext' / 'toolkit' / 'a.txt').read_text(encoding='utf-8'), 'main\n')


if __name__ == '__main__':
    unittest.main()
