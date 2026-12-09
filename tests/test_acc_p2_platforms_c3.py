"""P2 代码平台 MR-C3 的盲验收测试：只按 contract.frozen.md §5 MR-C3 第 1–5 条和文末主幕僚补记写，不看实现分支。

Input:  test_accept_flow 的临时实例（scaffold 生成）；实例里的裸仓库当 GitHub（refs/pull/<号>/head 手工造），主仓库的 origin 写成
        GitHub 地址，由排在 PATH 最前面的假 git 把 fetch / ls-remote / push 转给裸仓库、拒收一切网络远端；评审员用假的 Devin；
        Claude 云端例程由夹具的假 claude 起（只读它拿到的 JSON）；git_guard 用实例里的钩子脚本起子进程
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网（网络远端的 git 操作在假 git 里直接失败），不跑真 gh、真 Claude、真 Devin。
        “webhook 的 kind 比较归零”是静态棘轮，不在这里写

对接口的假设（约定没给死的，取最自然的写法；实现方向不同要改这里，经主幕僚转告）：
1. “公开入口：webhook 配置键、review.fire”走服务收外部推送的公开入口 bridge.hook_handle(来源名, 方法, 请求头, 正文, 查询串)：
   验签、去重、找盯着的工作、交给评审都在这一条路上。事件名取请求头 X-GitHub-Event，投递号取 X-GitHub-Delivery，签名是
   X-Hub-Signature-256: sha256=<正文>，这是主干现行为（约定只说 kind 不改名，没写请求头）。
2. 第 2 条点名的函数是 members.fire、配置键是 webhook.sources.<名>.kind。主干上这条检查在给成员挂触发器的公开命令里
   （tasks.py trigger --do add，经 members.command），members.fire 的入参里没有来源。这里按挂触发器的公开命令写：
   “接不接”在挂的时候就定；哪种 kind 算有评审能力，按登记表问 platforms.caps(平台).review_events。
   第 3 条的“评审动作能力”同理按 platforms.caps(平台).review_comment 问。
3. 评审任务的记录 task["review"] = {slug, number, head, from, key, title} 是实例状态（state/tasks/<号>/task.json），
   “只评增量”按它和任务书里的 diff 观察。上一轮“评完了”用测试造场景的办法（状态直接改成 done，再走 review.post）。
4. 第 4 条“GitHub 仓库生成的 clone URL 与迁移前完全一致”指交给云端的两处：Claude 云端例程的 sources[].git_repository.url
   （tasks.cloud_launch 写在任务目录里的 cloud-body.json），Devin 云端任务书里的“仓库：github.com/<slug>”。主干现值见用例。
   “仍拒绝”只断言被拒且带着说得出话的原因；拒的原因文字允许变（句子只要求它来自平台能力）。
5. 第 3 条“没有评审动作能力的平台不生成这个动作样例”：scaffold 照实例 config.json 的 platforms.<名>.enabled 决定给不给这个平台
   出样例（§4.2 的实例配置形状）。主人只开 Codeup、关掉 GitHub 的实例没有评审动作能力，不该有 _pr-review.json。
6. 第 5 条“不放宽”按主干现行为录成表：非主人会话的 gh 放行清单和拦截清单各一张，主人那张只录边界几条。Codeup 的凭据
   （令牌文件、x-yunxiao-token 请求头）谁碰都拦，也照主干录。不带凭据的 Codeup 接口命令不归这个护栏管（它只认 git、gh），
   录下来是为了“本 MR 不给它加 Codeup 的专门条目”。
"""
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
SLUG = 'acme/widgets'
GH_REMOTE = 'https://github.com/acme/widgets.git'
GH_PR_URL = 'https://github.com/acme/widgets/pull/7'
CODEUP_REMOTE = 'https://codeup.aliyun.com/org/path/repo.git'
OTHER_REMOTE = 'https://git.example.com/a/b.git'
SECRET = 's' * 32

# 排在 PATH 最前面的假 git：远端是 GitHub 地址的 fetch / ls-remote / push / pull 改指向本地裸仓库，其余原样转给系统 git；
# 没改指向的网络远端一律失败——测试自己和产品都碰不到网络
OFFLINE_GIT = r'''
import os, re, subprocess, sys
args = sys.argv[1:]
i, pre = 0, []
while i < len(args) and args[i].startswith('-'):   # 全局选项：-C <目录>、-c <键=值> 原样带着
    if args[i] in ('-C', '-c'): pre += args[i:i + 2]; i += 2
    else: pre.append(args[i]); i += 1
rest = args[i:]
network = lambda u: '://' in u or bool(re.match(r'^[^/]+@[^:]+:', u))
if rest and rest[0] in ('fetch', 'ls-remote', 'push', 'pull'):
    pos = next((k for k in range(1, len(rest)) if not rest[k].startswith('-')), None)   # 子命令后第一个不是选项的参数：仓库
    url = subprocess.run([REAL, *pre, 'remote', 'get-url', 'origin'], capture_output=True, text=True).stdout.strip()
    if pos is None or rest[pos] == 'origin':
        if url == GH_REMOTE: rest = rest[:pos] + [BARE] + rest[pos + 1:] if pos is not None else [rest[0], BARE] + rest[1:]
        elif url and network(url): sys.stderr.write('验收测试不许 git 访问网络远端：' + url + '\n'); sys.exit(128)
    elif network(rest[pos]): sys.stderr.write('验收测试不许 git 访问网络远端\n'); sys.exit(128)
os.execv(REAL, [REAL, *pre, *rest])
'''


def registry():
    """代码平台登记表（C1 已合入的公开入口）：这里只拿它问能力表。"""
    sys.path.insert(0, str(APP))
    import platforms
    return platforms


def git(cwd, *a):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def hook_cfg(c):
    """三个来源：GitHub 的合并请求事件、服务自己写法的转发、X；密钥都写在配置里。"""
    c['webhook'] = {'sources': {'gh': {'kind': 'github', 'secret': SECRET}, 'plain': {'kind': 'hmac', 'secret': 'p' * 32},
                                'tw': {'kind': 'x', 'secret': 'q' * 32}}}


def signed(body, delivery, event='pull_request'):
    sig = 'sha256=' + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {'X-Hub-Signature-256': sig, 'X-GitHub-Delivery': delivery, 'X-GitHub-Event': event}


class WebhookGithubKindTest(unittest.TestCase):
    """MR-C3 第 1 条（验签那一半）：kind 写 github 的来源，验签、去重、只收 POST 都和迁移前一致；kind 不改名。"""

    def setUp(self):
        self.e = A.Inst(self, hook_cfg)
        self.b = self.e.b

    def post(self, source, headers, body=b'', method='POST'):
        return self.b.hook_handle(source, method, headers, body, {})

    def test_github_signature_on_the_body_is_accepted_once_per_delivery(self):
        body = json.dumps({'zen': '设计是用来藏的'}).encode()
        self.assertEqual(self.post('gh', signed(body, 'acc-1', 'ping'), body), (200, 'ok'))
        self.assertEqual(self.post('gh', signed(body, 'acc-1', 'ping'), body), (200, 'duplicate'), '同一个投递号只收一次')
        self.assertEqual(self.post('gh', signed(body, 'acc-2', 'ping'), body + b' '), (401, 'rejected'), '签名签的是正文，改过就不认')

    def test_github_kind_rejects_wrong_signature_missing_delivery_and_other_methods(self):
        body = b'{"zen": "x"}'
        sig = 'sha256=' + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        cases = {
            '签名不对': {'X-Hub-Signature-256': 'sha256=' + '0' * 64, 'X-GitHub-Delivery': 'acc-3'},
            '没有投递号': {'X-Hub-Signature-256': sig},
            '没有签名': {'X-GitHub-Delivery': 'acc-4'},
        }
        for name, headers in cases.items():
            with self.subTest(name): self.assertEqual(self.post('gh', headers, body), (401, 'rejected'))
        self.assertEqual(self.post('gh', signed(body, 'acc-5'), b'', 'GET'), (401, 'rejected'), '只收 POST')

    def test_github_kind_only_trusts_its_own_headers(self):
        """服务自己那套 hmac 写法的请求头，对 github 来源不算数；GitHub 的请求头对 hmac 来源也不算数。"""
        body = json.dumps({'zen': 'x'}).encode()
        ts = str(int(time.time()))   # hmac 写法签的是 "<时间戳>.<正文>"，时间戳要在有效窗口里
        own = 'sha256=' + hmac.new((b'p' * 32), ts.encode() + b'.' + body, hashlib.sha256).hexdigest()   # hmac 来源的密钥是自己那把
        hmac_headers = {'X-Yonty-Timestamp': ts, 'X-Yonty-Signature': own, 'X-Yonty-Delivery': 'acc-6'}
        self.assertEqual(self.post('plain', hmac_headers, body), (200, 'ok'), '对照：hmac 来源认它自己的请求头')
        self.assertEqual(self.post('gh', hmac_headers, body), (401, 'rejected'))
        gh = signed(body, 'acc-7')
        self.assertEqual(self.post('plain', gh, body), (401, 'rejected'))

    def test_github_kind_keeps_its_name_and_unregistered_kinds_are_not_sources(self):
        self.assertEqual({k: v.get('kind') for k, v in self.b.WH['sources'].items()}, {'gh': 'github', 'plain': 'hmac', 'tw': 'x'})
        c = self.b.WH['sources']['gh']
        self.assertEqual({k: v for k, v in c.items() if k != 'secret'}, {'kind': 'github'}, 'github 的来源在配置里就是 kind 一项，不改名')
        body = json.dumps({'zen': 'x'}).encode()
        self.assertEqual(self.post('nope', signed(body, 'acc-8'), body), (404, 'not found'), '没配的来源没有入口')


class ReviewBase(unittest.TestCase):
    """一个评审成员盯着 GitHub 来源；主仓库的远端是 GitHub 地址，合并请求的头提交在裸仓库的 refs/pull/7/head 上。"""

    def setUp(self):
        self.e = A.Inst(self, hook_cfg)
        A.vendor_fakes(self.e, ('devin',))
        self.b, self.t = self.e.b, self.e.t
        self.me = self.t._me()
        self.bare, self.repo = self.e.base / 'proj.git', self.e.repo
        self.n = 0
        real = shutil.which('git', path=A.sys_path())
        self.assertTrue(real, '系统 PATH 里要有真 git')
        wdir = self.e.base / 'accbin'
        wdir.mkdir()
        w = wdir / 'git'
        w.write_text('#!/usr/bin/env python3\n' + OFFLINE_GIT.replace('REAL', repr(os.path.realpath(real)))
                     .replace('GH_REMOTE', repr(GH_REMOTE)).replace('BARE', repr(str(self.bare))), encoding='utf-8')
        w.chmod(0o755)
        old_path = os.environ['PATH']
        os.environ['PATH'] = str(wdir) + os.pathsep + old_path
        self.addCleanup(os.environ.__setitem__, 'PATH', old_path)
        git(self.repo, 'remote', 'set-url', 'origin', GH_REMOTE)
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = self.t.members.command(self.me, 'member', dict(do='add', name='评审员', repo=str(self.repo), template='评审', agent='devin',
                                                                 intro='评合并请求', objective='只找真问题'), self.ctx)
        self.assertTrue(ok, msg)
        self.shas = [self.commit(f'c{i}') for i in range(3)]

    def commit(self, name):
        """在裸仓库里造一个提交，当合并请求 7 的头；返回提交号。"""
        d = self.e.base / 'prwork'
        if not d.exists(): git(self.e.base, 'clone', '-q', str(self.bare), 'prwork')
        (d / f'{name}.txt').write_text(name)
        git(d, 'add', '-A'); git(d, 'commit', '-qm', name)
        sha = git(d, 'rev-parse', 'HEAD'); git(d, 'push', '-q', 'origin', f'{sha}:refs/heads/tmp-{name}')
        return sha

    def payload(self, action='opened', head=None, draft=False, login='dev1', utype='User', repo=SLUG, **extra):
        """GitHub 的 pull_request 事件正文（迁移前的形状）。"""
        return json.dumps(dict({'action': action, 'number': 7, 'repository': {'full_name': repo},
                                'pull_request': {'number': 7, 'title': '修一个 bug', 'body': '', 'draft': draft,
                                                 'user': {'login': login, 'type': utype}, 'head': {'sha': head or self.shas[0], 'ref': 'feat/x'},
                                                 'base': {'ref': 'main'}}}, **extra)).encode()

    def fire(self, body, event='pull_request'):
        """GitHub 往 /hook/gh 推一次。"""
        self.n += 1
        try: git(self.bare, 'update-ref', 'refs/pull/7/head', json.loads(body)['pull_request']['head']['sha'])   # 事件说是哪个提交，GitHub 上合并请求的头就是哪个
        except (ValueError, KeyError, TypeError, subprocess.CalledProcessError): pass
        r = self.b.hook_handle('gh', 'POST', signed(body, f'acc-{self.n}', event), body, {})
        self.assertEqual(r, (200, 'ok'), '合法的推送要收下')
        return r

    def reviews(self): return [x for x in self.t.all_tasks() if x.get('review')]

    def defers(self):
        """没评的跳过原因（决策日志里“评审跳过”那一类）。"""
        p = self.e.inst / 'state' / 'decisions.jsonl'
        return [d.get('why', '') for d in (json.loads(l) for l in p.read_text().splitlines() if l.strip()) if d.get('kind') == '评审跳过']

    def finish(self, t):
        """这一轮评完了：没登记评论动作也记下评到哪个提交。"""
        self.t.update(t['id'], status='done', _force=True)
        self.t._mod('review').post(self.me, self.t.load(t['id']), '没发现问题')


class ReviewEventFilterTest(ReviewBase):
    """MR-C3 第 1 条：opened / synchronize / ready_for_review 评，草稿和机器人跳过，只评增量。"""

    def setUp(self):
        super().setUp()
        self.trigger()

    def trigger(self, source='gh'):
        return self.t.members.command(self.me, 'trigger', dict(do='add', member='评审员', source=source, session='新开', text=''), self.ctx)

    def test_opened_starts_one_review_on_the_pull_request_head(self):
        self.fire(self.payload())
        ts = self.reviews()
        self.assertEqual(len(ts), 1, self.defers())
        x = ts[0]
        self.assertEqual((x['member'], x['review']['key'], x['review']['head'], x['review']['from']), ('评审员', f'{SLUG}#7', self.shas[0], ''), '第一轮从合并请求的头评起，评全部')
        self.assertIn(GH_PR_URL, x['brief'], '任务书里的合并请求地址')
        self.assertEqual(git(self.repo, 'rev-parse', 'refs/remotes/origin/pr/7'), self.shas[0], '合并请求的头拉进了主仓库')
        self.fire(self.payload())
        self.assertEqual(len(self.reviews()), 1, '同一个提交不重评')

    def test_ready_for_review_reviews_a_pull_request_that_left_draft(self):
        body = json.loads(self.payload(action='ready_for_review'))
        body['pull_request'].update(draft=False)
        self.fire(json.dumps(body).encode())
        self.assertEqual(len(self.reviews()), 1, self.defers())
        self.assertEqual(self.reviews()[0]['review']['head'], self.shas[0])

    def test_drafts_bots_other_repositories_and_other_actions_are_skipped(self):
        other = json.loads(self.payload()); other['repository'] = {'full_name': 'evil/other'}
        cases = [('草稿', self.payload(draft=True)),
                 ('机器人（作者类型）', self.payload(utype='Bot')),
                 ('机器人（登录名）', self.payload(login='dependabot[bot]')),
                 ('别的仓库', json.dumps(other).encode()),
                 ('关闭', self.payload(action='closed')), ('改标签', self.payload(action='labeled')), ('编辑', self.payload(action='edited'))]
        for name, body in cases:
            with self.subTest(name): self.fire(body); self.assertEqual(self.reviews(), [], name)
        self.fire(self.payload(), event='push'); self.assertEqual(self.reviews(), [], '不是合并请求事件')
        self.fire(b'not json'); self.assertEqual(self.reviews(), [], '正文不是 JSON')
        why = '\n'.join(self.defers())
        for word in ('草稿', '机器人', '仓库'): self.assertIn(word, why, '跳过的原因要记下来')

    def test_config_can_let_drafts_and_bots_in(self):
        """跳草稿、跳机器人是默认值，主人可以关（迁移前如此）。"""
        self.t.T['review'] = {'skip_drafts': False, 'skip_bots': False}
        self.fire(self.payload(draft=True))
        self.assertEqual([x['review']['head'] for x in self.reviews()], self.shas[:1], self.defers())
        self.finish(self.reviews()[0])   # 上一轮没评完不并行评第二轮：评完再推下一个
        self.fire(self.payload('synchronize', login='dependabot[bot]', head=self.shas[1]))
        self.assertEqual([x['review']['head'] for x in self.reviews()], self.shas[:2], self.defers())

    def test_synchronize_reviews_only_the_increment(self):
        self.fire(self.payload())
        self.finish(self.reviews()[0])
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0]))
        ts = self.reviews()
        self.assertEqual(len(ts), 2, self.defers())
        b = ts[-1]
        self.assertEqual((b['review']['from'], b['review']['head']), (self.shas[0], self.shas[1]), '只评上次评过之后的新提交')
        self.assertIn('diff --git a/c1.txt b/c1.txt', b['brief'], '新提交的改动在任务书里')
        self.assertNotIn('a/c0.txt', b['brief'], '上次评过的提交不再放进去')
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0]))
        self.assertEqual(len(self.reviews()), 2, '这个提交评过了，不重评')

    def test_push_while_reviewing_queues_the_latest_instead_of_reviewing_twice(self):
        self.fire(self.payload())
        self.fire(self.payload('synchronize', head=self.shas[1], before=self.shas[0]))
        self.assertEqual(len(self.reviews()), 1, '上一轮没评完，不并行评第二轮')
        self.finish(self.reviews()[0])
        ts = self.reviews()
        self.assertEqual(len(ts), 2, self.defers())
        self.assertEqual((ts[-1]['review']['from'], ts[-1]['review']['head']), (self.shas[0], self.shas[1]), '评完那轮接着评最新的增量')


class ReviewSourceTest(ReviewBase):
    """MR-C3 第 2 条：评审成员只接声明了评审事件能力的平台来源；别的来源退回明确原因。"""

    def test_review_member_takes_sources_of_platforms_with_review_events_only(self):
        P = registry()
        able = [n for n in P.PLATFORMS if P.caps(n).review_events]
        self.assertIn('github', able); self.assertNotIn('codeup', able, '第一期 Codeup 不接评审')
        for source, kind in (('gh', 'github'), ('plain', 'hmac'), ('tw', 'x')):
            with self.subTest(source):
                ok, msg = self.t.members.command(self.me, 'trigger', dict(do='add', member='评审员', source=source, session='新开', text=''), self.ctx)
                self.assertEqual(ok, kind in able, msg)
                if ok: self.assertEqual(msg, f'proj#W1：当 gh 的事件到来时，交给评审员做“”；已启用，每次新开一个会话。')
                else:
                    self.assertIn('评审', msg)
                    for name in able: self.assertIn(name.lower(), msg.lower(), '原因要说清只接哪个平台的来源')
        self.assertEqual([(w['source'], w['member']) for w in self.t._mod('webhook').watches(str(self.e.inst))], [('gh', '评审员')], '被拒的来源不留盯着的工作')

    def test_other_members_are_not_limited_to_review_capable_sources(self):
        ok, msg = self.t.members.command(self.me, 'member', dict(do='add', name='执行员', repo=str(self.repo), template='执行', agent='devin', intro='干活', objective='做事'), self.ctx)
        self.assertTrue(ok, msg)
        ok, msg = self.t.members.command(self.me, 'trigger', dict(do='add', member='执行员', source='plain', session='新开', text='做事'), self.ctx)
        self.assertTrue(ok, msg + '（这条限制只管评审成员）')


class ScaffoldReviewActionTest(unittest.TestCase):
    """MR-C3 第 3 条：_pr-review.json 对 GitHub 仍是 gh pr review --comment；没有评审动作能力的平台不出样例。"""

    def sample(self, e): return json.loads((e.inst / 'actions' / '_pr-review.json').read_text(encoding='utf-8'))

    def test_github_pr_review_sample_is_still_gh_pr_review_comment(self):
        d = self.sample(A.Inst(self))
        self.assertEqual(d['script'], 'gh pr review "$ACT_PR" --repo "$ACT_REPO" --comment --body-file "$ACT_FILE"')
        self.assertEqual(d['params'], {'repo': r'[\w.-]+/[\w.-]+', 'pr': '[0-9]{1,7}', 'file': r'/[\w./ -]{1,300}\.md'})
        self.assertEqual(d['danger'], '对外')

    def test_no_review_sample_for_platforms_without_review_comment(self):
        P = registry()
        e = A.Inst(self)
        samples = {p.name: p.read_text(encoding='utf-8').lower() for p in (e.inst / 'actions').glob('_*.json')}
        samples.pop('_example.json', None)
        self.assertEqual(set(samples), {'_pr-review.json'}, '默认实例只有 GitHub 这一份评审样例')
        for name in P.PLATFORMS:
            if not P.caps(name).review_comment:
                for word in (name.lower(), 'aliyun', 'yunxiao'):
                    self.assertTrue(all(word not in text for text in samples.values()), f'{name} 没有评审动作能力，样例里不该有它（{word}）')

    def test_instance_without_any_review_capable_platform_gets_no_pr_review_sample(self):
        e = A.Inst(self, lambda c: c.update(platforms={'github': {'enabled': False}, 'codeup': {'enabled': True}}))
        self.assertFalse((e.inst / 'actions' / '_pr-review.json').exists(), '主人只开了 Codeup：没有能贴评审意见的平台，不出这个样例')

    def test_github_enabled_instance_keeps_the_sample_even_if_codeup_is_off(self):
        e = A.Inst(self, lambda c: c.update(platforms={'github': {'enabled': True}, 'codeup': {'enabled': False}}))
        self.assertIn('gh pr review', self.sample(e)['script'])


def cloud_cfg(c):
    c['tasks'].setdefault('agents', {})['devin'] = {'model': 'swe-2-1-max', 'repos': ['*'], 'cloud': {'on': True, 'repos': ['acme/widgets', 'org/path/repo']}}


class CloudTest(unittest.TestCase):
    """MR-C3 第 4 条：两个云端仍只接受 cloud_clone=True 的平台；GitHub 的克隆地址不变；Codeup 仍拒绝。"""

    def setUp(self):
        self.e = A.Inst(self, cloud_cfg)
        self.t = self.e.t
        self.t.CLOUD['environment_id'] = 'env_test'
        self.repos = {name: self.repo(url) for name, url in (('github', GH_REMOTE), ('codeup', CODEUP_REMOTE), ('other', OTHER_REMOTE))}

    def repo(self, url):
        """一个本地仓库，远端写成 url，主干分支的远端引用已经在（不开网络也定得出开工基准）。"""
        p = self.e.base / ('cloud-' + str(len(list(self.e.base.iterdir()))))
        p.mkdir()
        git(p, 'init', '-q', '-b', 'main'); (p / 'a.txt').write_text('x')
        git(p, 'add', '.'); git(p, 'commit', '-qm', 'init')
        git(p, 'remote', 'add', 'origin', url)
        git(p, 'update-ref', 'refs/remotes/origin/main', git(p, 'rev-parse', 'HEAD'))
        return p

    def devin_task(self, repo):
        return dict(self.e.task(agent='devin', agent_first='devin', role='开发', model='swe-2-1-max', thing='判', repo=str(repo)))

    def test_cloud_ok_accepts_only_owner_tasks_on_cloud_clone_platforms(self):
        P = registry()
        for name in ('github', 'codeup'):
            with self.subTest(name):
                self.assertEqual(self.t.cloud_ok(str(self.repos[name]), True) is None, bool(P.caps(name).cloud_clone))
        self.assertIn('本人', self.t.cloud_ok(str(self.repos['github']), False), '不是主人本人派的不上云')

    def test_cloud_ok_refuses_codeup_and_unknown_hosts_with_a_reason(self):
        P = registry()
        for name in [n for n in P.PLATFORMS if not P.caps(n).cloud_clone] + ['other']:
            with self.subTest(name):
                why = self.t.cloud_ok(str(self.repos[name]), True)
                self.assertTrue(why, '没有 cloud_clone 能力的仓库不能上云')
                self.assertIn('github', why.lower(), '原因要说清云端只拉得了哪个平台')

    def test_cloud_ok_without_environment_still_refuses_first(self):
        self.t.CLOUD.pop('environment_id')
        self.assertIn('环境', self.t.cloud_ok(str(self.repos['github']), True))

    def test_dcloud_plan_for_github_repo_is_unchanged(self):
        t = self.devin_task(self.repos['github'])
        cfg, why = self.t.dcloud_plan(t)
        self.assertEqual((why, cfg), ('', {'platform': 'linux', 'version': 'devin-swe21-max', 'repos': ['acme/widgets'], 'gpu': False,
                                           'slug': 'acme/widgets', 'base': 'main'}))
        t['dcloud'] = cfg
        self.assertIn('仓库：github.com/acme/widgets', self.t.dcloud_prompt(t, ''), 'Devin 云端任务书里的仓库地址')

    def test_dcloud_plan_refuses_codeup_repo_even_when_listed(self):
        cfg, why = self.t.dcloud_plan(self.devin_task(self.repos['codeup']))
        self.assertIsNone(cfg)
        self.assertTrue(why)
        self.assertIn('github', why.lower())

    def test_claude_cloud_body_keeps_the_same_github_clone_url(self):
        task = self.e.task(exec='cloud', repo=str(self.repos['github']), status='approved')
        run = subprocess.run
        def no_stdin(cmd, *a, **kw):   # 假 claude 读标准输入：别去读测试进程的
            if cmd and os.path.basename(str(cmd[0])) == 'claude': kw['stdin'] = subprocess.DEVNULL
            return run(cmd, *a, **kw)
        with mock.patch.object(subprocess, 'run', no_stdin):
            try: self.t.cloud_launch(task, '任务书')
            except RuntimeError: pass   # 假 claude 不报例程号：只看它拿到的 JSON
        body = json.loads((Path(self.t.tdir(task['id'])) / 'cloud-body.json').read_text(encoding='utf-8'))
        src = body['job_config']['ccr']['session_context']['sources']
        self.assertEqual(src, [{'git_repository': {'url': 'https://github.com/acme/widgets'}}], '克隆地址照迁移前：https://github.com/<slug>')


GUARD_PASS = ('gh pr view 7', 'gh pr list', 'gh pr diff 7', 'gh pr checks 7', 'gh pr status', 'gh pr create --draft --title t',
              'gh issue create --title t', 'gh issue view 3', 'gh issue list', 'gh issue comment 3 --body x', 'gh issue status',
              'gh repo view', 'gh run view 1', 'gh run list', 'gh run watch 1', 'gh search pr bug', 'gh api repos/a/b/pulls/7',
              'git push origin bot/x')
GUARD_BLOCK = ('gh pr merge 7', 'gh pr review 7 --comment --body x', 'gh pr ready 7', 'gh pr close 7', 'gh pr comment 7 --body x',
               'gh pr create --title t', 'gh release create v1', 'gh repo edit --x', 'gh repo delete a/b',
               'gh api -X POST repos/a/b/issues', 'gh api repos/a/b/issues -f title=x', 'gh run cancel 1', 'gh run rerun 1', 'gh alias',
               'git push --force origin main', 'git push origin --delete bot/x', 'git worktree remove ../x', 'git branch -D x')
GUARD_CREDENTIALS = ('gh auth token', 'cat ~/.config/codeup/token',
                     'curl -s -H "x-yunxiao-token: t" https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations/org/repositories/1/changeRequests')
CODEUP_NO_CREDENTIAL = ('curl -s https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations/org/repositories/1/changeRequests',
                        'git -C /x/r ls-remote https://codeup.aliyun.com/org/path/repo.git', 'git clone https://codeup.aliyun.com/org/path/repo.git')


class GitGuardTest(unittest.TestCase):
    """MR-C3 第 5 条：非主人的 gh 白名单不放宽；Codeup 的凭据照拦；护栏里不新添 Codeup 的专门条目。"""

    def setUp(self): self.e = A.Inst(self)

    def guard(self, cmd, owner):
        r = self.e.bash('git_guard.py', cmd, FCB_OWNER=owner)
        self.assertIn(r.returncode, (0, 2), (cmd, r.returncode, r.stderr[-300:]))
        return r.returncode

    def test_non_owner_gh_whitelist_is_not_widened(self):
        for cmd in GUARD_PASS:
            with self.subTest(cmd): self.assertEqual(self.guard(cmd, '0'), 0)
        for cmd in GUARD_BLOCK:
            with self.subTest(cmd): self.assertEqual(self.guard(cmd, '0'), 2)

    def test_owner_rules_are_unchanged(self):
        for cmd in ('gh pr merge 7', 'gh pr create --title t', 'git push origin --delete bot/x', 'git branch -D x') + GUARD_PASS:
            with self.subTest(cmd): self.assertEqual(self.guard(cmd, '1'), 0)
        for cmd in ('git push --force origin main', 'git push origin -f main') + GUARD_CREDENTIALS:
            with self.subTest(cmd): self.assertEqual(self.guard(cmd, '1'), 2)

    def test_codeup_credentials_stay_blocked_for_everyone(self):
        for cmd in GUARD_CREDENTIALS:
            with self.subTest(cmd): self.assertEqual(self.guard(cmd, '0'), 2)

    def test_guard_has_no_codeup_specific_entries(self):
        """不带凭据的 Codeup 命令不归这个护栏管（它只认 git、gh）：本 MR 不给它加放行或拦截的专门条目。"""
        for cmd in CODEUP_NO_CREDENTIAL:
            with self.subTest(cmd): self.assertEqual(self.guard(cmd, '0'), 0, '护栏的判定变了：要加 Codeup 的条目另开 MR')


if __name__ == '__main__':
    unittest.main()
