"""P2 代码平台 MR-C2 的盲验收测试：只按 contract.frozen.md §5 MR-C2 第 1–4 条和文末主幕僚补记写，不看实现分支。

Input:  scripts/scaffold.py 生成的临时实例；临时 git 仓库（remote 写成 GitHub / Codeup / 未知 host，但网络型 git 操作由假 git 接住）；
        假 subprocess 把一切 gh 调用转给假 gh，假 urllib 回答 Codeup API；PATH 末尾另放一个一碰就失败的诱饵 gh
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网（TCP 和 DNS 在假层里直接失败），不跑真 gh。第 5 条是静态棘轮，不在这里写

对接口的假设（约定没给死的，取最自然的写法；实现方向不同要改这里，经主幕僚转告）：
1. “命令 python3 tasks.py mr”用当前测试解释器 sys.executable 跑实例里的 tasks.py，等同于 python3 tasks.py mr。
2. “假 gh、假 subprocess/HTTP”：子进程补丁只把命令名或 basename 是 gh 的 subprocess.run 换成假 gh 的绝对路径，其余 subprocess.run 原样放行；
   urllib.request.urlopen 按固定仓库和固定 localId 回答并记录。这样一来，即使实现改成绝对路径起 gh，测试也碰不到真 gh。
3. 假 git 只接住 fetch 和 ls-remote（返回成功，不访问 remote），其余 git 调用转给系统真 git 在临时仓库里本地执行；测试自己和产品都不 git push。
4. “与迁移前相同”的命令形状按主干现行为录期望：GitHub 是 gh pr create --draft --head <源> --title <标题> --body <正文或标题>，
   传了 --target 才在末尾加 --base <目标>；stdout 把 gh 的 stdout+stderr 去空白后原样给人。Codeup 用默认 OpenAPI 根，
   GET 回 {"id": 4242, "defaultBranch": "master"}，POST 回 {"localId": 77, "detailUrl": "https://codeup.example/mr/77"}。
5. tasks.merged_why 的公开函数从 scaffold 后的实例里按路径加载；任务字典只给约定需要的 repo、branch、target。
   “平台答不了”用 gh 退出码非 0 或返回非 JSON 两种各演一次；Codeup 不给 merged_by_mr 能力，所以一次 gh 或 HTTP 都不该发生。
6. 主幕僚补记的沙箱验收仍走公开命令：先按实例自己的 sandbox(t) 组成沙箱前缀，再在沙箱里跑同一条 tasks.py mr。
   这里测的是“沙箱里的公开命令能走到建 GitHub 草稿 MR”，不直接读 INST_KEEP 这个内部名字。
"""
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
OWNER = 'ou_' + '0' * 32
BOT = 'ou_' + '1' * 32
GH_URL = 'https://github.com/a/b/pull/77'
CODEUP_API = 'https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations'

PATCHER = r'''
import io, json, os, socket, subprocess, urllib.request


def install():
    orig_run = subprocess.run
    orig_urlopen = urllib.request.urlopen
    orig_connect = socket.socket.connect
    orig_create_connection = socket.create_connection
    orig_getaddrinfo = socket.getaddrinfo

    def gh_call(cmd):
        if isinstance(cmd, (list, tuple)) and cmd:
            first = str(cmd[0])
            return first == 'gh' or os.path.basename(first) == 'gh'
        return isinstance(cmd, str) and (cmd == 'gh' or os.path.basename(cmd) == 'gh')

    def run(cmd, *args, **kwargs):
        if gh_call(cmd):
            fake = os.environ.get('YB_ACC_FAKE_GH')
            if fake:
                if isinstance(cmd, tuple): cmd = (fake,) + tuple(cmd[1:])
                elif isinstance(cmd, list): cmd = [fake] + list(cmd[1:])
                else: cmd = fake
        return orig_run(cmd, *args, **kwargs)

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *args): self.close(); return False

    def rec(row):
        path = os.environ.get('YB_ACC_HTTP_LOG')
        if path:
            with open(path, 'a', encoding='utf-8') as f: f.write(json.dumps(row, ensure_ascii=False) + '\n')

    def urlopen(req, timeout=None, **kwargs):
        url = req if isinstance(req, str) else req.full_url
        method = 'GET' if isinstance(req, str) else req.get_method()
        data = None if isinstance(req, str) else getattr(req, 'data', None)
        headers = {} if isinstance(req, str) else {str(k).lower(): v for k, v in req.header_items()}
        body = None
        if data is not None:
            try: body = json.loads(data.decode('utf-8'))
            except Exception: body = data.decode('utf-8', 'replace')
        row = {'method': method, 'url': url, 'body': body, 'token': headers.get('x-yunxiao-token', '')}
        rec(row)
        if method == 'GET' and '/repositories/' in url:
            payload = {'id': 4242, 'defaultBranch': 'master'}
        elif method == 'POST' and url.endswith('/changeRequests'):
            payload = {'localId': 77, 'detailUrl': 'https://codeup.example/mr/77'}
        else:
            raise RuntimeError('验收假 HTTP 不认识这个请求：' + method + ' ' + url)
        return Resp(json.dumps(payload).encode('utf-8'))

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise OSError('MR-C2 验收测试禁止 TCP 网络')
        return orig_connect(sock, address)

    def create_connection(*args, **kwargs):
        raise OSError('MR-C2 验收测试禁止 TCP 网络')

    def getaddrinfo(*args, **kwargs):
        raise OSError('MR-C2 验收测试禁止 DNS')

    subprocess.run = run
    urllib.request.urlopen = urlopen
    socket.socket.connect = connect
    socket.create_connection = create_connection
    socket.getaddrinfo = getaddrinfo

    def restore():
        subprocess.run = orig_run
        urllib.request.urlopen = orig_urlopen
        socket.socket.connect = orig_connect
        socket.create_connection = orig_create_connection
        socket.getaddrinfo = orig_getaddrinfo
    return restore
'''

FAKE_GIT = r'''
import json, os, sys
args = sys.argv[1:]
log = os.environ.get('YB_ACC_GIT_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as f: f.write(json.dumps({'argv': args, 'cwd': os.getcwd()}, ensure_ascii=False) + '\n')
if 'push' in args:
    sys.stderr.write('验收测试不许 git push\n'); sys.exit(3)
if 'fetch' in args:
    sys.exit(0)
if 'ls-remote' in args:
    branch = args[-1] if args else 'bot/x'
    print('0' * 40 + '\trefs/heads/' + branch)
    sys.exit(0)
os.execv(REAL_GIT, [REAL_GIT] + args)
'''

FAKE_GH = r'''
import json, os, sys
args = sys.argv[1:]
log = os.environ.get('YB_ACC_GH_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as f: f.write(json.dumps({'argv': args, 'cwd': os.getcwd()}, ensure_ascii=False) + '\n')
here = os.path.dirname(os.path.abspath(__file__))
def read(name, default=''):
    try:
        with open(os.path.join(here, name), encoding='utf-8') as f: return f.read()
    except OSError: return default
if args[:2] == ['pr', 'create']:
    out = read('gh.create_out', 'https://github.com/a/b/pull/77\n')
    sys.stdout.write(out if out.endswith('\n') else out + '\n')
    sys.exit(0)
if args[:2] == ['pr', 'list']:
    mode = read('gh.mode', 'ok').strip() or 'ok'
    if mode == 'fail':
        sys.stderr.write('fake gh failed\n'); sys.exit(1)
    if mode == 'badjson':
        sys.stdout.write('this is not json\n'); sys.exit(0)
    sys.stdout.write(read('gh.json', '[]'))
    if not read('gh.json', '[]').endswith('\n'): sys.stdout.write('\n')
    sys.exit(0)
sys.stderr.write('验收假 gh 不认识：' + ' '.join(args) + '\n')
sys.exit(9)
'''


def write_exe(path, text):
    path.write_text(text, encoding='utf-8')
    path.chmod(0o755)


class Harness:
    """一份临时实例和受控外部世界。每个用例一份，避免配置和假程序记录互相污染。"""

    def __init__(self, test, cfg_patch=None):
        self.test = test
        tmp_root = ROOT / '_tmp'
        tmp_root.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix='acc-p2c2-', dir=tmp_root)
        test.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.home = self.base / 'home'
        self.inst = self.home / 'bots' / 'demo'
        self.work = self.home / 'work'
        self.fake_state = self.base / 'fake-state'
        self.fakebin = self.base / 'fakebin'
        self.baitbin = self.base / 'baitbin'
        for d in (self.inst, self.work, self.fake_state, self.fakebin, self.baitbin): d.mkdir(parents=True, exist_ok=True)
        (self.home / '.claude').mkdir(parents=True, exist_ok=True)

        cfg = json.loads((APP / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT,
                   workdir=str(self.work), prime=False, timezone='Asia/Shanghai')
        cfg['tasks'].update(root=str(self.base / 'tasks'), identity_fallback=True, sandbox_write=[str(self.fake_state)])
        cfg['ambient']['enabled'] = False
        if cfg_patch: cfg_patch(cfg)
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        env = dict(os.environ, HOME=str(self.home))
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(self.inst), '--no-npm'],
                           capture_output=True, text=True, env=env, timeout=90)
        test.assertEqual(r.returncode, 0, r.stdout[-1000:] + r.stderr[-1000:])

        real_git = shutil.which('git', path=A.sys_path())
        test.assertTrue(real_git, '系统 PATH 里要有真 git 给假 git 转发本地操作')
        self.real_git = os.path.realpath(real_git)
        write_exe(self.fakebin / 'git', '#!/usr/bin/env python3\n' + FAKE_GIT.replace('REAL_GIT', repr(self.real_git)))
        write_exe(self.fakebin / 'gh', '#!/usr/bin/env python3\n' + FAKE_GH)
        marker = self.fake_state / 'bait-gh-hit'
        write_exe(self.baitbin / 'gh', '#!/bin/sh\necho hit > ' + shlex.quote(str(marker)) + '\necho bait gh used >&2\nexit 97\n')
        self.bait_marker = marker

        self.patchdir = self.fakebin / 'patcher'
        self.patchdir.mkdir()
        (self.patchdir / 'ybacc_patch.py').write_text(PATCHER, encoding='utf-8')
        (self.patchdir / 'sitecustomize.py').write_text('import ybacc_patch\nybacc_patch.install()\n', encoding='utf-8')
        self.gh_log = self.fake_state / 'gh.jsonl'
        self.git_log = self.fake_state / 'git.jsonl'
        self.http_log = self.fake_state / 'http.jsonl'
        parts = [str(self.fakebin)] + A.sys_path().split(os.pathsep) + [str(self.baitbin)]   # 末尾就是诱饵 gh
        self.path = os.pathsep.join(parts)

        keys = ('PATH', 'HOME', 'YB_ACC_GH_LOG', 'YB_ACC_GIT_LOG', 'YB_ACC_HTTP_LOG', 'YB_ACC_FAKE_GH')
        old = {k: os.environ.get(k) for k in keys}
        os.environ.update(PATH=self.path, HOME=str(self.home), YB_ACC_GH_LOG=str(self.gh_log),
                          YB_ACC_GIT_LOG=str(self.git_log), YB_ACC_HTTP_LOG=str(self.http_log),
                          YB_ACC_FAKE_GH=str(self.fakebin / 'gh'))
        def restore_env():
            for k, v in old.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v
        test.addCleanup(restore_env)

    def env(self, **extra):
        e = {'PATH': self.path, 'HOME': str(self.home), 'PYTHONPATH': str(self.patchdir), 'LC_ALL': 'C.UTF-8',
             'YB_ACC_GH_LOG': str(self.gh_log), 'YB_ACC_GIT_LOG': str(self.git_log), 'YB_ACC_HTTP_LOG': str(self.http_log),
             'YB_ACC_FAKE_GH': str(self.fakebin / 'gh')}
        e.update({k: str(v) for k, v in extra.items()})
        return e

    def assert_bait_clean(self):
        self.test.assertFalse(self.bait_marker.exists(), 'PATH 末尾的诱饵 gh 被碰到了')

    def rows(self, path):
        if not path.exists(): return []
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

    def gh_calls(self): return self.rows(self.gh_log)
    def git_calls(self): return self.rows(self.git_log)
    def http_calls(self): return self.rows(self.http_log)

    def git(self, *args):
        r = subprocess.run([self.real_git, *args], capture_output=True, text=True, timeout=20)
        if r.returncode: raise AssertionError('git ' + ' '.join(args) + ' 失败：' + r.stdout + r.stderr)
        return r

    def make_repo(self, name, url, shape='ahead'):
        repo = self.work / name
        self.git('init', '-q', '-b', 'main', str(repo))
        (repo / 'a.txt').write_text('base\n', encoding='utf-8')
        self.git('-C', str(repo), 'add', '.')
        self.git('-C', str(repo), '-c', 'user.email=t@example.com', '-c', 'user.name=t', 'commit', '-qm', 'base')
        self.git('-C', str(repo), 'checkout', '-q', '-b', 'bot/x')
        (repo / 'a.txt').write_text('branch\n', encoding='utf-8')
        self.git('-C', str(repo), 'add', '.')
        self.git('-C', str(repo), '-c', 'user.email=t@example.com', '-c', 'user.name=t', 'commit', '-qm', 'branch')
        if shape == 'ancestor':
            self.git('-C', str(repo), 'checkout', '-q', 'main')
            self.git('-C', str(repo), 'merge', '-q', '--ff-only', 'bot/x')
        elif shape == 'squash':
            self.git('-C', str(repo), 'checkout', '-q', 'main')
            (repo / 'a.txt').write_text('branch\n', encoding='utf-8')
            self.git('-C', str(repo), 'add', '.')
            self.git('-C', str(repo), '-c', 'user.email=t@example.com', '-c', 'user.name=t', 'commit', '-qm', 'squashed')
        elif shape != 'ahead':
            raise ValueError(shape)
        self.git('-C', str(repo), 'checkout', '-q', 'bot/x')
        self.git('-C', str(repo), 'remote', 'add', 'origin', url)
        return repo

    def tip(self, repo, branch='bot/x'):
        return self.git('-C', str(repo), 'rev-parse', 'refs/heads/' + branch).stdout.strip()

    def run_mr(self, repo, title='标题', body='正文', target=None, branch='bot/x'):
        cmd = [sys.executable, str(self.inst / 'tasks.py'), 'mr', '--title', title, '--repo', str(repo)]
        if body is not None: cmd += ['--body', body]
        if target: cmd += ['--target', target]
        if branch: cmd += ['--branch', branch]
        r = subprocess.run(cmd, capture_output=True, text=True, env=self.env(), timeout=25)
        self.assert_bait_clean()
        return r

    def edit_config(self, edit):
        p = self.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8'))
        edit(cfg)
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')

    def set_codeup_token(self, new=None, old=None):
        def edit(cfg):
            own = cfg.setdefault('platforms', {}).setdefault('codeup', {})
            if new is None: own.pop('token', None)
            else: own['token'] = new
            if old is None: cfg.setdefault('tasks', {}).pop('codeup_token', None)
            else: cfg.setdefault('tasks', {})['codeup_token'] = old
        self.edit_config(edit)

    def load_tasks(self):
        spec = importlib.util.spec_from_file_location('yb_acc_c2_tasks_' + uuid.uuid4().hex[:8], self.inst / 'tasks.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def install_patch(self):
        spec = importlib.util.spec_from_file_location('ybacc_patch_parent_' + uuid.uuid4().hex[:8], self.patchdir / 'ybacc_patch.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.install()

    def merged_why(self, tasks, t):
        restore = self.install_patch()
        try: return tasks.merged_why(t)
        finally: restore()


class GitHubCreateMrTest(unittest.TestCase):
    """MR-C2 第 1 条：GitHub 仓库仍按迁移前的 gh pr create --draft 形状建草稿。"""

    def setUp(self): self.h = Harness(self)
    def tearDown(self): self.h.assert_bait_clean()

    def test_github_mr_command_order_target_and_output_match_pre_migration(self):
        repo = self.h.make_repo('github-ahead', 'https://github.com/a/b.git')
        r = self.h.run_mr(repo, title='标题甲', body='正文乙', target='main')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), GH_URL, 'gh 的输出应照迁移前原样返回')
        calls = [c for c in self.h.gh_calls() if c['argv'][:2] == ['pr', 'create']]
        self.assertEqual(len(calls), 1, self.h.gh_calls())
        self.assertEqual(calls[0]['argv'], ['pr', 'create', '--draft', '--head', 'bot/x', '--title', '标题甲', '--body', '正文乙', '--base', 'main'])
        self.assertEqual(os.path.realpath(calls[0]['cwd']), os.path.realpath(repo))
        self.assertEqual(self.h.http_calls(), [], 'GitHub 建 MR 不该走 Codeup HTTP')

    def test_github_mr_without_target_omits_base_and_body_defaults_to_title(self):
        repo = self.h.make_repo('github-no-target', 'https://github.com/a/b.git')
        r = self.h.run_mr(repo, title='只有标题', body=None, target=None)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = [c for c in self.h.gh_calls() if c['argv'][:2] == ['pr', 'create']]
        self.assertEqual(len(calls), 1, self.h.gh_calls())
        self.assertEqual(calls[0]['argv'], ['pr', 'create', '--draft', '--head', 'bot/x', '--title', '只有标题', '--body', '只有标题'])
        self.assertNotIn('--base', calls[0]['argv'])


class CodeupCreateMrTest(unittest.TestCase):
    """MR-C2 第 2 条：Codeup 仍先 GET repository 再 POST changeRequests；token 三级优先。"""

    def setUp(self):
        self.h = Harness(self)
        (self.h.home / 'new-token').write_text('tok-new\n', encoding='utf-8')
        (self.h.home / 'old-token').write_text('tok-old\n', encoding='utf-8')
        default = self.h.home / '.config' / 'codeup' / 'token'
        default.parent.mkdir(parents=True, exist_ok=True)
        default.write_text('tok-default\n', encoding='utf-8')

    def tearDown(self): self.h.assert_bait_clean()

    def make(self, name='codeup'):
        return self.h.make_repo(name, 'https://codeup.aliyun.com/org/path/repo.git')

    def test_codeup_mr_get_then_post_body_and_output_match_pre_migration(self):
        repo = self.make()
        self.h.set_codeup_token(new=None, old='~/old-token')
        r = self.h.run_mr(repo, title='标题甲', body='正文乙')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), '草稿合并请求 !77：bot/x → master\nhttps://codeup.example/mr/77')
        calls = self.h.http_calls()
        self.assertEqual([c['method'] for c in calls], ['GET', 'POST'], calls)
        self.assertEqual(calls[0]['url'], CODEUP_API + '/org/repositories/org%2Fpath%2Frepo')
        self.assertEqual(calls[1]['url'], CODEUP_API + '/org/repositories/4242/changeRequests')
        self.assertEqual(calls[0]['token'], 'tok-old')
        body = calls[1]['body']
        self.assertIsInstance(body, dict, body)
        self.assertEqual(body, {'title': '标题甲', 'description': '正文乙', 'sourceBranch': 'bot/x', 'targetBranch': 'master',
                                'sourceProjectId': 4242, 'targetProjectId': 4242, 'workInProgress': True})
        self.assertEqual(self.h.gh_calls(), [], 'Codeup 建 MR 不该叫 gh')

    def test_codeup_token_priority_is_platform_key_then_legacy_key_then_default(self):
        repo = self.make('codeup-priority')
        scenarios = [('~/new-token', '~/old-token', 'tok-new'), (None, '~/old-token', 'tok-old'), (None, None, 'tok-default')]
        got, want = [], []
        for new, old, token in scenarios:
            self.h.http_log.unlink(missing_ok=True)
            self.h.set_codeup_token(new=new, old=old)
            r = self.h.run_mr(repo, title='标题甲', body='正文乙')
            self.assertEqual(r.returncode, 0, (new, old, r.stdout + r.stderr))
            tokens = [c['token'] for c in self.h.http_calls()]
            self.assertEqual(len(tokens), 2, self.h.http_calls())
            got += tokens
            want += [token, token]
        self.assertEqual(got, want, 'token 文件优先级应是 platforms.codeup.token → tasks.codeup_token → ~/.config/codeup/token')


class UnknownHostCreateMrTest(unittest.TestCase):
    """MR-C2 第 3 条：未知 host 的错误和退回办法不变。"""

    def test_unknown_host_error_names_host_and_tells_user_to_give_branch_to_dispatcher(self):
        h = Harness(self)
        repo = h.make_repo('unknown-host', 'https://git.example.com/a/b.git')
        r = h.run_mr(repo)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('git.example.com 还不支持自动建合并请求，把分支名告诉派活人', r.stderr)
        self.assertEqual(h.gh_calls(), [])
        self.assertEqual(h.http_calls(), [])


class MergedWhyTest(unittest.TestCase):
    """MR-C2 第 4 条：GitHub 只认 MR head 等于分支 tip；平台答不了仍退回 git/内容；Codeup 不新增查询。"""

    def setUp(self): self.h = Harness(self)
    def tearDown(self): self.h.assert_bait_clean()

    def task(self, repo):
        return {'repo': str(repo), 'branch': 'bot/x', 'target': 'main'}

    def list_calls(self):
        return [c for c in self.h.gh_calls() if c['argv'][:2] == ['pr', 'list']]

    def test_github_merged_true_only_when_mr_head_equals_branch_tip(self):
        repo = self.h.make_repo('github-tip', 'https://github.com/a/b.git')
        tip = self.h.tip(repo)
        tasks = self.h.load_tasks()
        (self.h.fakebin / 'gh.json').write_text(json.dumps([{'number': 5, 'headRefOid': tip}]), encoding='utf-8')
        self.assertEqual(self.h.merged_why(tasks, self.task(repo)), '', 'MR head 等于分支 tip 时平台已合并')
        (self.h.fakebin / 'gh.json').write_text(json.dumps([{'number': 5, 'headRefOid': '0' * 40}]), encoding='utf-8')
        why = self.h.merged_why(tasks, self.task(repo))
        self.assertIn('合并请求合进去以后，分支上又有新提交', why)
        calls = self.list_calls()
        self.assertEqual(len(calls), 2, self.h.gh_calls())
        want = ['pr', 'list', '--head', 'bot/x', '--state', 'merged', '--json', 'number,headRefOid', '--limit', '10']
        self.assertEqual([c['argv'] for c in calls], [want, want])

    def test_github_platform_failure_falls_back_to_merge_base(self):
        repo = self.h.make_repo('github-ancestor', 'https://github.com/a/b.git', shape='ancestor')
        (self.h.fakebin / 'gh.mode').write_text('fail', encoding='utf-8')
        tasks = self.h.load_tasks()
        self.assertEqual(self.h.merged_why(tasks, self.task(repo)), '', 'gh 答不了时，tip 已是 main 祖先仍算合入')
        verbs = [x for c in self.h.git_calls() for x in c['argv'] if x in ('merge-base', 'merge-tree')]
        self.assertIn('merge-base', verbs, self.h.git_calls())

    def test_github_platform_bad_answer_falls_back_to_content_comparison(self):
        repo = self.h.make_repo('github-squash', 'https://github.com/a/b.git', shape='squash')
        (self.h.fakebin / 'gh.mode').write_text('badjson', encoding='utf-8')
        tasks = self.h.load_tasks()
        self.assertEqual(self.h.merged_why(tasks, self.task(repo)), '', 'gh 答不了时，squash 后内容相同仍算合入')
        verbs = [x for c in self.h.git_calls() for x in c['argv'] if x in ('merge-base', 'merge-tree')]
        self.assertIn('merge-base', verbs, self.h.git_calls())
        self.assertIn('merge-tree', verbs, self.h.git_calls())

    def test_codeup_merged_why_does_not_query_platform_or_network(self):
        repo = self.h.make_repo('codeup-unmerged', 'https://codeup.aliyun.com/org/path/repo.git')
        (self.h.fakebin / 'gh.json').write_text(json.dumps([{'number': 5, 'headRefOid': self.h.tip(repo)}]), encoding='utf-8')
        tasks = self.h.load_tasks()
        why = self.h.merged_why(tasks, self.task(repo))
        self.assertIn('还没合进 main', why)
        self.assertEqual(self.h.gh_calls(), [], 'Codeup 没有 merged_by_mr 能力，不该叫 gh')
        self.assertEqual(self.h.http_calls(), [], 'Codeup 第一期不新增网络查询')


class SandboxedMrTest(unittest.TestCase):
    """主幕僚补记：沙箱里的 python3 tasks.py mr 也能找到 platforms 并走完公开命令。"""

    def test_tasks_py_mr_inside_task_sandbox_can_create_github_mr(self):
        h = Harness(self)
        repo = h.make_repo('sandbox-github', 'https://github.com/a/b.git')
        scope = h.work / 'scope.json'
        scope.write_text(json.dumps({'read': []}, ensure_ascii=False), encoding='utf-8')
        (h.inst / 'state' / 'tasks' / '1').mkdir(parents=True, exist_ok=True)
        tasks = h.load_tasks()
        t = {'id': 1, 'scope': str(scope), 'worktree': str(repo), 'repo': str(repo), 'branch': 'bot/x'}
        box = tasks.sandbox(t)
        self.assertTrue(box, '沙箱要搭得起来：' + tasks.box_why(t))
        cmd = box + [sys.executable, str(h.inst / 'tasks.py'), 'mr', '--title', '沙箱标题', '--body', '沙箱正文', '--repo', str(repo), '--branch', 'bot/x', '--target', 'main']
        # 6.1 起箱里看不见名字文件，私人信息交服务在箱外扫：线上是 bridge 的节拍办发件箱，这里起一个线程代替它
        (h.inst / 'state' / 'tasks' / '1' / 'task.json').write_text(json.dumps({**t, 'title': '沙箱标题', 'status': 'running', 'turn': 1, 'requester': {'owner': True}, 'origin': {'key': 'x'}}, ensure_ascii=False), encoding='utf-8')
        stop = threading.Event()
        def serve():
            while not stop.wait(0.2): tasks.outbox_drain(1)
        th = threading.Thread(target=serve, daemon=True); th.start()
        try: r = subprocess.run(cmd, capture_output=True, text=True, env=h.env(), timeout=35)
        finally: stop.set(); th.join(5)
        h.assert_bait_clean()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), GH_URL)
        calls = [c for c in h.gh_calls() if c['argv'][:2] == ['pr', 'create']]
        self.assertEqual(len(calls), 1, h.gh_calls())
        self.assertEqual(calls[0]['argv'], ['pr', 'create', '--draft', '--head', 'bot/x', '--title', '沙箱标题', '--body', '沙箱正文', '--base', 'main'])


if __name__ == '__main__':
    unittest.main()
