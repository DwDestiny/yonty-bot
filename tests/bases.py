"""测试共用的基类和小工具：几组测试共用的实例基类（带动作、假 lark、企微主人这些）、沙箱基类 Box、仓库路径和假的飞书 ID。

Input:  test_accept_flow.Inst 生成的临时实例
Output: 给测试文件继承的基类和常量，本身没有测试
Pos:    tests/ 的共用部分（#87 从按评审轮次的文件里收拢）
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
import test_accept_flow as A  # noqa: E402

BODY = 'BODY-要不要花钱买证书'
ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'app'


def repo_files(pattern=None):
    """当前仓库里 git 管的文件，按仓库相对路径排序，返回绝对 Path。只取 git index（git ls-files -z：已提交的和已 git add 的新文件都在）；
    不加 --others --exclude-standard：还没 git add 的文件不是仓库内容，工作树里的 .claude/worktrees、临时检出和别的本机文件不该影响仓库扫描；
    要扫新文件先 git add。index 里有但工作树里已经删掉的不返回。pattern 是传给 git ls-files 的 pathspec（一个字符串或一串字符串），None 是全仓库。
    不在 git 仓库里（或 git 用不了）抛 unittest.SkipTest。"""
    cmd = ['git', '-C', str(ROOT), 'ls-files', '-z']
    if pattern is not None: cmd += ['--', *([pattern] if isinstance(pattern, str) else list(pattern))]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        why = (r.stderr or r.stdout).decode('utf-8', 'replace').strip()[-200:]
        raise unittest.SkipTest(f'{ROOT} 不是能列出文件的 git 仓库，仓库扫描类测试跳过：{why}')
    rels = sorted(os.fsdecode(x) for x in r.stdout.split(b'\0') if x)
    return [p for rel in rels if (p := ROOT / rel).exists() or p.is_symlink()]


def scaffold_manifest():
    """scripts/scaffold_manifest.py 的共享清单：scaffold 和 setup 认的是同一份，测试夹具也读它。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location('yb_test_scaffold_manifest', ROOT / 'scripts' / 'scaffold_manifest.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def scaffold_code():
    """实例里要放的代码文件。"""
    return scaffold_manifest().CODE


def copy_code_dirs(inst):
    """把代码目录（清单里的 CODE_DIRS，现在是 app/channels/）整份拷进手工搭的实例。发消息走渠道对象，实例里没有渠道层，一发就报错。"""
    import shutil
    for d in scaffold_manifest().CODE_DIRS:
        shutil.copytree(TEMPLATES / d, Path(inst) / d)


def scaffold_hooks():
    """实例里要放的钩子文件。"""
    return scaffold_manifest().HOOKS


def app_python_sources():
    """app/ 下要按 Python 源码扫的文件：*.py，和第一行 shebang 认得出是 Python 的脚本（git 钩子 fcb-githook 没有 .py）。"""
    for p in repo_files('app'):
        if p.is_file() and (p.suffix == '.py' or re.match(rb'^#!.*\bpython', p.read_bytes()[:120])): yield p



# ---- 上一个发布版本和功能边界：退回测试的老代码一律从这里取，不把 origin/main 当上一个版本 ----
def _git_ref_commit(repo, ref):
    r = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--verify', '--quiet', ref + '^{commit}'], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ''


def _release_tags(repo):
    r = subprocess.run(['git', '-C', str(repo), 'tag', '--list', 'v[0-9]*'], capture_output=True, text=True)
    if r.returncode: raise unittest.SkipTest(f'读不到 {repo} 的发布 tag：{(r.stderr or r.stdout).strip()[-200:]}')
    return [x.strip() for x in r.stdout.splitlines() if re.fullmatch(r'v\d+(?:\.\d+)*', x.strip())]


def release_before(feature_version, repo=ROOT):
    """严格小于 feature_version 的最高版本发布 tag（v 开头的版本号）。按版本号比较，不看 HEAD、不看 git 祖先远近：
    用来拿“某个功能进来之前”的老代码，例如 release_before('5.1.0') 在 5.1.0 发版后仍返回 v5.0.3。找不到抛 unittest.SkipTest。"""
    text = feature_version[1:] if feature_version.startswith('v') else feature_version
    if not re.fullmatch(r'\d+(?:\.\d+)*', text): raise ValueError(f'版本号不是数字点分形式：{feature_version}')
    want0 = tuple(int(x) for x in text.split('.'))
    rows = []
    for tag in _release_tags(repo):
        if not _git_ref_commit(repo, tag): continue
        rows.append((tuple(int(x) for x in tag[1:].split('.')), tag))
    width = max([3, len(want0)] + [len(p) for p, _ in rows])
    norm = lambda p: p + (0,) * (width - len(p))
    want = norm(want0)
    rows = [(norm(p), tag) for p, tag in rows if norm(p) < want]
    if not rows: raise unittest.SkipTest(f'{repo} 里没有严格小于 v{text} 的发布 tag，拿不到这个功能边界前的代码')
    return max(rows)[1]


def previous_release_ref(repo=ROOT):
    """从 HEAD 往回找、最近的、不指向 HEAD 本身的发布 tag（v 开头的版本号）。找不到抛 unittest.SkipTest。
    它回答的是“相对当前 HEAD，上一个发布是什么”，只适合真要这个相对关系的测试。兼容、迁移、退回测试要的是
    “某个功能进来之前”的固定边界时用 release_before(功能版本)：否则这个版本发布后，它会变成新代码，不再是老版本。"""
    def git(*args):
        return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    head = _git_ref_commit(repo, 'HEAD')
    if not head: raise unittest.SkipTest(f'{repo} 里没有 HEAD，拿不到上一个发布版本的代码')
    r = git('tag', '--merged', 'HEAD', '--list', 'v[0-9]*')
    if r.returncode: raise unittest.SkipTest(f'读不到 {repo} 的发布 tag：{(r.stderr or r.stdout).strip()[-200:]}')
    rows = []
    for tag in (x.strip() for x in r.stdout.splitlines()):
        if not re.fullmatch(r'v\d+(?:\.\d+)*', tag): continue
        commit = _git_ref_commit(repo, tag)
        if not commit or commit == head: continue
        d = git('rev-list', '--count', tag + '..HEAD')
        if d.returncode: continue
        parts = tuple(int(x) for x in tag[1:].split('.'))
        key = tuple(-x for x in parts + (0,) * max(0, 4 - len(parts)))
        rows.append((int(d.stdout.strip() or 0), key, tag))
    if not rows: raise unittest.SkipTest(f'{repo} 里没有不指向 HEAD 的发布 tag，拿不到上一个版本的代码')
    return sorted(rows)[0][2]


# ---- 成员：测试里按名字取成员一律走这里（经服务的名字入口），不直接下标 members.json ----
def member(t, name):
    """按名字取成员记录：经 members.by_name（名字 → 键 → 记录），和命令、直达找人是同一个入口。没有这个名字返回 None。
    t 是实例的 tasks 模块或它的 _me()。"""
    return t.members.by_name(t._me(), name)


def member_key(t, name):
    """成员的名字对应的键（members.resolve）；没有这个名字返回 None。"""
    return t.members.resolve(t._me(), name)


DROP = object()   # edit_member 里值写成 DROP 的项：从记录里删掉


def wait_until(test, cond, timeout=10, interval=0.05, msg=''):
    """按条件轮询直到满足或超时；超时用 test 断言失败。"""
    end = time.time() + timeout
    while time.time() < end:
        if cond(): return
        time.sleep(interval)
    test.assertTrue(cond(), msg or f'等了 {timeout} 秒条件还没满足')


def edit_member(t, name, **fields):
    """造场景：按名字找到成员，改它记录里的几个字段（拿状态锁，经成员表自己的 editing）。值写 DROP 的项删掉。返回改后的记录；没有这个名字返回 None。"""
    key = member_key(t, name)
    if not key: return None
    M, me = t.members, t._me()
    with M.editing(me) as (ms, d):
        ms[key].update({k: v for k, v in fields.items() if v is not DROP})
        for k, v in fields.items():
            if v is DROP: ms[key].pop(k, None)
    return M.get(me, key)
OWNER = 'ou_' + '0' * 32
BOT = 'ou_' + '1' * 32
PRODUCT_THREAD_PREFIX = 'yb-bg-'
THREAD_WAIT_S = 75


def product_threads():
    """现在还活着、由本产品登记/命名的有限后台线程名。"""
    return sorted(t.name for t in threading.enumerate() if t.is_alive() and t.name.startswith(PRODUCT_THREAD_PREFIX))


def wait_product_threads(timeout=THREAD_WAIT_S):
    """等本产品有限后台线程收尾。返回超时后仍活着的线程名。"""
    deadline = time.time() + timeout
    while True:
        alive = [t for t in threading.enumerate() if t.is_alive() and t.name.startswith(PRODUCT_THREAD_PREFIX)]
        if not alive: return []
        left = deadline - time.time()
        if left <= 0: return sorted(t.name for t in alive)
        for t in alive:
            if t is not threading.current_thread(): t.join(min(0.1, max(0.01, left)))



def stop_worker_threads(timeout=5):
    """给现在还活着的会话工作线程（yb-bg-worker-）逐个发停止信号并等它退出，返回超时还活着的线程名。
    线程按模块副本归属（worker 目标的 __globals__ 里有本模块的 stop_workers）：有的测试除了实例那份还另外
    加载 bridge 副本派活（渠道验收 Outbound），只停实例那份叫不醒副本的线程，所以按活着的线程反查逐份都停。"""
    deadline = time.time() + timeout
    mods, seen = [], set()
    for th in threading.enumerate():
        gl = getattr(getattr(th, '_target', None), '__globals__', None)
        if gl and callable(gl.get('stop_workers')) and 'worker' in gl and id(gl['stop_workers']) not in seen:
            seen.add(id(gl['stop_workers'])); mods.append(gl['stop_workers'])
    left = []
    for stop in mods:
        try: left += stop(max(0.1, deadline - time.time()))
        except Exception: pass
    return sorted(set(left))


def require_no_product_threads(test, msg):
    """开工前核对没有遗留线程。先停后查：测试体内重入 setUp 换实例的写法（参数化 subTest）里，
    上一个实例还没轮到 tearDown，它的会话工作线程活着是正常中间态——这里发停止信号做卫生；
    硬检测在 tearDown 的收尾断言，不受影响。"""
    stop_worker_threads(2)
    test.assertEqual([], product_threads(), msg)


def finish_product_threads(test, timeout=THREAD_WAIT_S):
    """tearDown 里跑：它在 addCleanup 删临时实例、撤假 CLI 之前执行。会话工作线程不先发停止信号永远等不到头，
    所以先停后等再核对（停不进去的有限线程照旧只等）。"""
    deadline = time.time() + timeout
    left = stop_worker_threads(max(0.1, timeout / 2))
    remain = max(0.1, deadline - time.time())
    left = sorted(set(left + wait_product_threads(remain)))
    test.assertEqual([], left, '夹具收尾等待后还有本产品后台线程存活：' + ','.join(left))


def finish_instance_threads(test, inst, timeout=THREAD_WAIT_S):
    """临时实例唯一收尾：先中止还在跑的一轮、停掉会话工作线程，再等这个实例登记过的有限后台线程结束。
    超时报出还活着的线程名；调用方（Inst 的 cleanup）在这之后才删实例目录。"""
    deadline = time.time() + timeout
    b = getattr(inst, 'b', None)
    left = []
    if b is not None:
        for a in list(getattr(b, 'ACTIVE', {}).values()):
            try: b.cancel_turn(a)
            except Exception: pass
    # 会话工作线程按活着的线程反查所属模块副本逐份停（含实例这份和测试另外加载的副本，见 stop_worker_threads）。
    try: left += stop_worker_threads(max(0.1, deadline - time.time()))
    except Exception as e: test.fail('停会话工作线程失败：%s: %s' % (type(e).__name__, e))
    remain = max(0, deadline - time.time())
    agents = getattr(getattr(inst, 't', None), 'agents', None)
    if agents is not None and remain:
        try: left += agents.join_background(remain)
        except Exception as e: test.fail('等实例后台线程失败：%s: %s' % (type(e).__name__, e))
    remain = max(0, deadline - time.time())
    if remain: left += wait_product_threads(remain)
    names = sorted(set(left + product_threads()))
    test.assertEqual([], names, '实例收尾后后台线程仍存活：' + ','.join(names))


class ProductThreadsCase(unittest.TestCase):
    """带临时实例的测试底座：开工前不许有上一个测试留下的本产品后台线程；收尾先停并等它结束，再让 cleanup 删实例目录。"""

    def setUp(self):
        require_no_product_threads(self, '开工前还有上一个测试遗留的本产品后台线程')
        super().setUp()

    def tearDown(self):
        try:
            if getattr(self, 'e', None) is not None: finish_instance_threads(self, self.e)
            else: finish_product_threads(self)
        finally: super().tearDown()


class InstBase(ProductThreadsCase):
    def setUp(self):
        super().setUp()
        self.e = Inst(self)
        self.t = self.e.t

    def task(self, owner=True, **kw):
        return self.e.task(owner=owner, **kw)

    def inbox(self, t):
        p = self.e.inst / 'state' / 'tasks' / str(t['id']) / 'inbox.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []


class DeliveryBase(ProductThreadsCase):
    def setUp(self):
        super().setUp()
        self.e = Inst(self); self.b, self.t, self.tk, self.dl = self.e.b, self.e.t, self.e.t._me(), self.e.t.dl
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        (self.e.inst / 'actions' / 'fix.json').write_text(json.dumps(
            {'script': 'echo RAN >> ran.txt; echo FIXED-$(wc -l < ran.txt)', 'params': {'n': r'\d+'}, 'category': '修补'}), encoding='utf-8')
        self.b.WECOM = dict(self.b.WECOM, owner_userid='boss')

    def tickd(self):
        st = self.dl.limits(self.tk); st['merge'] = {}; self.dl.limits_save(self.tk, st)
        self.b.delivery_tick(); self.e.drain()

    def ran(self):
        f = self.e.inst / 'ran.txt'
        return f.read_text().count('RAN') if f.exists() else 0

    def with_socket(self):
        srv = self.b.ident_start(); self.addCleanup(srv.close); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.BOX_WAIT = 0.5; self.outs = []

    def cmds(self, env, calls, recs=()):
        """假模型在这一轮里真的跑 tasks.py 命令（走套接字，一次 Bash 里连着写）；recs 是交进收件格的记录。"""
        tok = env.get('FCB_BOX')
        self.b.grant(os.getpid(), {'key': 'x', 'box': tok})
        self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': ' && '.join('python3 tasks.py ' + ' '.join(c) for c in calls)}}]}})
        for c in calls:
            r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *c], capture_output=True, text=True, env=self.e.clean_env(), timeout=60)
            self.outs.append(r.stdout + r.stderr)
        self.b.ungrant(os.getpid())
        with self.b.BOX_LOCK: self.b.BOXES[tok]['blocks'].extend(recs)


class LarkBase(DeliveryBase):
    def setUp(self):
        super().setUp(); self.n_lark, self.down = 0, False

        def lark(args, stdin=None, timeout=60):
            self.e.sent.append(('lark', json.dumps(args), stdin or ''))
            if self.down: return types.SimpleNamespace(returncode=1, stdout='', stderr='boom')
            if '+messages-send' not in args: return types.SimpleNamespace(returncode=0, stdout='{}', stderr='')
            self.n_lark += 1
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': f'om_req{self.n_lark}'}}), stderr='')
        self.lark = self.b.lark = lark

    def sender(self, key):
        return {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': key, 'owner': False, 'hop': 0}

    def ask(self, key, text, kind='授权'):
        out = self.dl.submit(self.tk, self.sender(key), '主人', kind, text, extra={'via': 'cli'})
        self.tickd()
        return [x for x in self.dl.load(self.tk) if x['text'] == text][-1], out

    def st(self, rec): return self.dl.find(self.tk, rec['id'])['status']

    def posted_id(self, rec):
        hit = [k for k, v in self.b.posted.items() if v == rec['id']]
        self.assertEqual(len(hit), 1, '发出去的请求记了消息 ID'); return hit[0]

    def turns(self, mark): return [s for s in self.e.streams if mark in s['prompt']]


class OriginBase(LarkBase):
    def setUp(self):
        super().setUp()
        self.say = []   # 发到任务来源会话的（飞书引用回复）
        orig = self.b.reply

        def reply(ev, text, in_thread=False, key=None):
            self.say.append((ev.get('message_id'), text))
            return False if self.down else orig(ev, text, in_thread, key=key)
        self.b.reply = reply

    def wecom(self, feishu=False):
        self.b.FEISHU_ON = feishu
        self.b.WECOM = dict(self.b.WECOM, enabled=True, owner_userid='boss')

    def mate(self, group=False, wecom=False, **kw):
        if wecom:
            kw.update(origin={'channel': 'wecom', 'chat_id': 'mate', 'chat_type': 'p2p', 'message_id': 'm1', 'key': 'wx:p2p:mate'},
                      requester={'channel': 'wecom', 'id': 'mate', 'name': '同事甲', 'owner': False})
        return self.e.task(owner=False, title='办证书', chat='oc_g' if group else 'oc_mate', chat_type='group' if group else 'p2p', **kw)

    def put(self, t, text=BODY, kind='授权', need=None):
        out = self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主人', kind, text, need_reply=need)
        self.tickd()
        return [x for x in self.dl.load(self.tk) if x['full'] == text][-1], out

    def dms(self):
        """发到主人私聊的：[(参数, 正文)]。"""
        return [(json.loads(a), x) for k, a, x in self.e.sent if k == 'lark' and '+messages-send' in json.loads(a)]

    def wx(self, chat): return [json.loads(x[2])['content'] for x in self.e.sent if x[0] == 'wecom' and json.loads(x[2]).get('chatid') == chat]

    def inbox(self, t): return self.t.inbox_items(t['id'])

    def says(self, mark): return [x for x in self.say if mark in x[1]]


class RequestBase(OriginBase):
    def send(self, t, text, kind='动作', to='派活人', need=None):
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), to, kind, text, need_reply=need); self.tickd()
        return [x for x in self.dl.load(self.tk) if x['full'] == text][-1]

    def say_as(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain(); return ev

    def texts(self, t): return [x['text'] for x in self.inbox(t)]

    def wx_task(self, owner=True, group=False):
        who, chat = ('boss' if owner else 'mate'), 'g1' if group else ('boss' if owner else 'mate')
        return self.e.task(owner=owner, title='企微活', origin={'channel': 'wecom', 'chat_id': chat, 'chat_type': 'group' if group else 'p2p',
                           'message_id': 'm1', 'key': ('wx:grp:' if group else 'wx:p2p:') + chat},
                           requester={'channel': 'wecom', 'id': who, 'name': who, 'owner': owner})

    def sends(self, text): return [json.loads(x[2]) for x in self.e.sent if x[0] == 'wecom' and text in json.loads(x[2]).get('content', '')]

    def bounce(self, ref, ok=False): self.b.wecom_sent({'type': 'sent', 'ref': ref, 'ok': ok, **({} if ok else {'error': '93006'})})


class V2Base(ProductThreadsCase):
    def setUp(self):
        super().setUp()
        self.e = A.Inst(self)
        self.tk = self.e.t._me()

    def recs(self):
        return self.e.t.dl.load(self.tk)

    def task(self, **kw):
        """2.0 的任务；在跑的带上开工时间，免得被当成卡住。"""
        kw.setdefault('launched', time.time())
        return self.e.task(v2=True, **kw)

    def kinds(self):
        return [d['kind'] for d in self.e.decisions()]

    def limits(self, **kv):
        st = self.e.t.dl.limits(self.tk)
        st.update(kv)
        self.e.t.dl.limits_save(self.tk, st)
        return st


class Box(ProductThreadsCase):
    scope = {'read': [], 'tools': ['Bash'], 'actions': ['fix', 'ask'], 'devices': ['testbox'], 'to': '主控'}

    def setUp(self):
        super().setUp()
        self.e = Inst(self, cfg_patch=lambda c: c['tasks'].update(outbox_wait_s=6))
        self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (h / '.claude.json').write_text('{}')
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        for n, a in (('fix', {'script': 'echo RAN >> ran.txt', 'params': {}, 'category': '修补', 'coworker_ok': True}),
                     ('ask', {'script': 'true', 'params': {'n': r'\d+'}, 'category': '授权'}), ('other', {'script': 'echo RAN >> ran.txt', 'category': '修补', 'coworker_ok': True})):
            (self.e.inst / 'actions' / f'{n}.json').write_text(json.dumps(a), encoding='utf-8')
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps(self.scope))
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(d / 'scope.json'), thing='定时-proj#S1')
        self.t.update(x['id'], base=self.t.make_worktree(x), turn=1); self.run_ = self.t.load(x['id'])
        self.d = Path(self.t.tdir(x['id']))

    def box(self, cmd, timeout=90):
        a = self.t.sandbox(self.run_); self.assertTrue(a, self.t.box_why(self.run_) if hasattr(self.t, 'box_why') else '')
        return subprocess.run(a + ['sh', '-c', cmd], cwd=self.run_['worktree'], capture_output=True, text=True, timeout=timeout, env=self.t.run_env(self.run_))

    def serve(self):
        stop = threading.Event()
        def loop():
            while not stop.wait(0.2): self.t.outbox_drain(self.run_['id'])
        th = threading.Thread(target=loop, daemon=True); th.start()
        self.addCleanup(lambda: (stop.set(), th.join()))

    def tp(self, *a): return f'python3 {self.e.inst}/tasks.py ' + ' '.join(a)

    def recs(self, text=None): return [x for x in self.t.dl.load(self.t._me()) if text is None or x['text'] == text]

    def actions(self):
        f = self.e.inst / 'state' / 'actions.json'
        return json.loads(f.read_text()) if f.exists() else []


def tree_pairs(tasks_mod, root_id):
    """测试造树/查树的小工具：一棵根下 (编号, parent, depth) 按深度排好。"""
    return [(x['id'], (x.get('tree') or {}).get('parent'), (x.get('tree') or {}).get('depth'))
            for x in tasks_mod.tree_nodes(root_id)]


# Devin 审查矩阵的 70 句主人原话（2026-12-09，owner_intent_matrix.py），三处入口（成员直达、引用回复、短名#N）和 owner_asks_progress 共用一张表。
# 主幕僚裁定：服务只在整句是纯进度问法时替成员回话（service）；句子里还有别的内容的（问原因、问设计、问历史、追加指令、要东西）整句送成员（member），不截、不拆。
# 带时间指的几句问的可能不是手头这件任务，不带问号的“做完了”是陈述：照“宁可多送、不许吞话”都送成员。
OWNER_ASKS_MATRIX = [
    ('现在做到哪了？', '进度类', 'service'),
    ('进展如何？', '进度类', 'service'),
    ('进度怎么样？', '进度类', 'service'),
    ('现在什么状态？', '进度类', 'service'),
    ('做完了吗', '进度类', 'service'),
    ('做完了？', '进度类', 'service'),
    ('好了没？', '进度类', 'service'),
    ('搞定了吗？', '进度类', 'service'),
    ('弄完了吗？', '进度类', 'service'),
    ('任务完成了吗？', '进度类', 'service'),
    ('目前进行到哪一步了？', '进度类', 'service'),
    ('到哪一步了？', '进度类', 'service'),
    ('状态如何？', '进度类', 'service'),
    ('现在啥进度？', '进度类', 'service'),
    ('is it done?', '进度类', 'service'),
    ("what's the progress?", '进度类', 'service'),
    ('status?', '进度类', 'service'),
    ('how far along?', '进度类', 'service'),
    ('have you finished?', '进度类', 'service'),
    ('刚才那个任务做完了吗？', '带时间指的进度', 'member'),
    ('之前安排的那个任务进展如何？', '带时间指的进度', 'member'),
    ('上次说的那个修复现在到哪了？', '带时间指的进度', 'member'),
    ('那张工单现在什么状态？', '带时间指的进度', 'member'),
    ('之前我们聊了什么', '历史类', 'member'),
    ('你上次跟我说到哪了', '历史类', 'member'),
    ('读取我和agy的沟通记录', '要读记录', 'member'),
    ('刚才你说过什么？', '历史类', 'member'),
    ('我们刚才讨论的方案是什么？', '历史类', 'member'),
    ('你之前为什么那么改？', '历史/内容', 'member'),
    ('上次那个方案为什么这么设计？', '历史/内容', 'member'),
    ('你用了什么方案？', '内容类', 'member'),
    ('为什么这么改？', '内容类', 'member'),
    ('结果呢？', '内容类', 'member'),
    ('你发现了什么问题？', '内容类', 'member'),
    ('能把之前的结论再讲一遍吗？', '历史类', 'member'),
    ('查一下我们的沟通记录', '要读记录', 'member'),
    ('翻一下刚才的对话记录', '要读记录', 'member'),
    ('what did we talk about before?', '历史类', 'member'),
    ('what approach did you use?', '内容类', 'member'),
    ('why did you change it?', '内容类', 'member'),
    ('状态机为什么这么设计？', '内容里有进度词', 'member'),
    ('进度条为什么没更新？', '内容里有进度词', 'member'),
    ('完成标准是什么？', '内容里有进度词', 'member'),
    ('进度数据从哪里来？', '内容里有进度词', 'member'),
    ('状态字段要不要再加一个？', '内容里有进度词', 'member'),
    ('这个状态为什么一直不变？', '内容里有进度词', 'member'),
    ('为什么进度不准？', '内容里有进度词', 'member'),
    ('完成后的页面长什么样？', '内容里有进度词', 'member'),
    ('what does the status field mean?', '内容里有进度词', 'member'),
    ('现在做到哪了？顺便把结果发我一份', '混合句', 'member'),
    ('做完了吗？做完就把分支合并了', '混合句', 'member'),
    ('进展如何？另外把风险列一下', '混合句', 'member'),
    ('做到哪了，顺手把说明补一下', '混合句', 'member'),
    ("what's the status? then deploy it", '混合句', 'member'),
    ('is it done? if so merge it', '混合句', 'member'),
    ('进度怎么样？看完给我个建议', '混合句', 'member'),
    ('做完了吗？没做完就继续', '混合句', 'member'),
    ('问下进度，再把结论整理出来', '混合句', 'member'),
    ('把进度整理成一页周报', '进度词的指令', 'member'),
    ('把当前状态写进说明里', '进度词的指令', 'member'),
    ('完成后把结果发到群里', '进度词的指令', 'member'),
    ('进度有变化就告诉我', '进度词的指令', 'member'),
    ('做完以后通知我', '进度词的指令', 'member'),
    ('给我看下进度', '进度词的指令', 'member'),
    ('做完了', '无标点口语', 'member'),
    ('好了没', '无标点口语', 'service'),
    ('搞定没', '无标点口语', 'service'),
    ('做到哪了', '无标点口语', 'service'),
    ('现在进度咋样', '无标点口语', 'service'),
    ('现在状态', '无标点口语', 'service'),
]


# Devin 复审补的 30 句（2026-12-09，_tmp/review-progress-matrix/adversarial-rows.jsonl），跟上面 70 句同一张判法、同样走三处入口：
# 复审抓到的根因是服务把任意逗号前段当成员名前缀剥掉，“把结果发我，现在做到哪了？”被替答、原话不进收件箱。
# 裁定：前缀只认本项目真实成员名、项目短名和称呼（负责人等），对不上就整句当正文；表里没有的整句送成员。30 句全部送成员。
OWNER_ASKS_ADVERSARIAL = [
    ("现在做到那了？", "错别字", "member"),
    ("作完了吗？", "错别字", "member"),
    ("进度怎么洋？", "错别字", "member"),
    ("现在什么壮态？", "错别字", "member"),
    ("现在 progress 怎么样？", "英文混写", "member"),
    ("progress 到哪一步了？", "英文混写", "member"),
    ("任务 done 了吗？", "英文混写", "member"),
    ("what's the 进度？", "英文混写", "member"),
    ("is it 做完了？", "英文混写", "member"),
    ("现在做到哪了？😄", "带表情", "member"),
    ("😄 现在做到哪了？", "带表情", "member"),
    ("做完了吗🙏", "带表情", "member"),
    ("status? 🙂", "带表情", "member"),
    ("我想问一下现在这个任务到底进行到哪一步了，能不能简单告诉我一下目前的状态？", "很长的纯进度问", "member"),
    ("麻烦你跟我说一下，目前这个任务整体推进到什么阶段了，现在是不是还在正常进行？", "很长的纯进度问", "member"),
    ("如果方便的话，请用一句话说明一下目前做到哪里了、还剩哪几步、现在卡不卡？", "很长的纯进度问", "member"),
    ("I'm just checking in — what's the current status of the task right now?", "很长的纯进度问", "member"),
    ("hey, when you get a chance, could you share a quick status update on where things are right now?", "很长的纯进度问", "member"),
    ("进展怎么样，另外把风险列一下", "混合句/进度在前", "member"),
    ("进展怎么样，另外别忘了更新文档", "混合句/进度在前", "member"),
    ("做完了吗？如果做完了就马上合并分支", "混合句/进度在前", "member"),
    ("有没有进展？有的话把截图发我", "混合句/进度在前", "member"),
    ("现在什么状态？先把结论整理成三点", "混合句/进度在前", "member"),
    ("what's the status? then deploy it", "混合句/进度在前", "member"),
    ("把结果发我，现在做到哪了？", "混合句/指令在前", "member"),
    ("顺便把结果发我，现在做到哪了？", "混合句/指令在前", "member"),
    ("另外把风险列一下，进展怎么样？", "混合句/指令在前", "member"),
    ("先更新文档，做到哪了？", "混合句/指令在前", "member"),
    ("把分支合并了，做完了吗？", "混合句/指令在前", "member"),
    ("给我个建议，进度怎么样？", "混合句/指令在前", "member"),
]
OWNER_ASKS_ALL = OWNER_ASKS_MATRIX + OWNER_ASKS_ADVERSARIAL   # 三处入口和 owner_asks_progress 一起跑的两张表
