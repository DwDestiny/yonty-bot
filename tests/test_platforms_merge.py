"""受控合并的平台层：GitHub / Codeup 适配器的 mr_info（合并请求此刻的样子）和 merge_mr（头提交、目标分支双重校验后合并，6.14.0）。

Input:  platforms.get('github') 配假进程执行器（记录 gh 的参数、按场景回话或抛错）；platforms.get('codeup') 配假云效接口（记录方法、地址、正文、令牌参数）
        和编的实例配置（项目令牌、不存在的令牌文件、带密码的代理）；不联网、不起子进程、不读真凭据
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。只看调用形状、抛的原因码和返回的字典；回执文案由 merge_pr 那一片测
"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import platforms  # noqa: E402
from platforms import MRInfo, Caps, MrLookupError, MrMergeError  # noqa: E402
from platforms.codeup import CodeupApiError, CodeupProxyError  # noqa: E402

GH_LINK = 'https://github.com/a/b/pull/12'
HEAD = 'cafe1234cafe1234cafe1234cafe1234cafe1234'
PROXY = 'socks5h://proxyuser:SECRETPW@10.0.0.9:1080'
TOKEN = 'HOSTTOK'


def gh_reply(**over):
    """gh pr view --json 的正常回话；over 覆盖字段（值为 None 表示删掉这个字段）。"""
    data = {'number': 12, 'title': '标题', 'state': 'OPEN', 'isDraft': False, 'headRefName': 'bot/feat-1', 'headRefOid': HEAD,
            'baseRefName': 'main', 'url': GH_LINK}
    for key, value in over.items():
        if value is None: data.pop(key, None)
        else: data[key] = value
    return json.dumps(data)


class GitHubMergeTest(unittest.TestCase):
    def setUp(self):
        self.gh = platforms.get('github'); self.calls = []

    def runner(self, reply=None, fail=None, ready_fail=None, merge_fail=None):
        """假执行器：view 回 reply（默认正常回话），fail 给了就在 view 时抛；pr ready / pr merge 按各自的回话失败。"""
        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            if fail is not None: raise fail
            step = cmd[2]
            if step == 'view': return types.SimpleNamespace(returncode=0, stdout=reply if reply is not None else gh_reply(), stderr='')
            if step == 'ready': err = ready_fail
            elif step == 'merge': err = merge_fail
            else: err = 'unknown step ' + step
            if err is None: return types.SimpleNamespace(returncode=0, stdout='', stderr='')
            return types.SimpleNamespace(returncode=1, stdout='', stderr=err)
        return run

    def test_caps_and_default_platform_say_unsupported(self):
        self.assertTrue(Caps().merge_request_merge is False)
        self.assertTrue(self.gh.caps.merge_request_merge and platforms.get('codeup').caps.merge_request_merge)
        for call in (lambda: platforms.Platform().mr_info(GH_LINK), lambda: platforms.Platform().merge_mr(GH_LINK, HEAD, 'main')):
            with self.assertRaises(MrMergeError) as got: call()
            self.assertEqual(got.exception.why, 'unsupported')
        self.assertEqual(MrMergeError('why-not-in-merge-why').why, 'unknown')
        self.assertEqual(MrMergeError('conflict', 'x' * 400).detail, 'x' * 300)
        self.assertEqual(len(platforms.MERGE_WHY), len(set(platforms.MERGE_WHY)))
        for name in ('MRInfo', 'MrMergeError', 'MERGE_WHY'): self.assertIn(name, platforms.__all__)

    def test_mr_info_reads_the_gh_reply_and_takes_only_trusted_shapes(self):
        info = self.gh.mr_info(GH_LINK, run=self.runner())
        self.assertEqual((info.platform, info.repo.slug, info.number, info.url, info.title), ('github', 'a/b', '12', GH_LINK, '标题'))
        self.assertEqual((info.state, info.draft, info.source, info.target, info.head_sha), ('open', False, 'bot/feat-1', 'main', HEAD))
        self.assertIsInstance(info, MRInfo)
        self.assertEqual(self.calls[0][0], ['gh', 'pr', 'view', '12', '--repo', 'a/b', '--json', 'number,title,state,isDraft,headRefName,headRefOid,baseRefName,url'])
        self.assertEqual((self.calls[0][1], len(self.calls)), ({'capture_output': True, 'text': True}, 1))
        self.assertEqual(self.gh.mr_info(self.gh.parse_mr_url(GH_LINK), run=self.runner(gh_reply(isDraft=True))).draft, True)
        self.assertEqual(self.gh.mr_info(GH_LINK, run=self.runner(gh_reply(state='MERGED', headRefOid=None))).state, 'merged')   # 合了的不再要头提交
        for bad in (gh_reply(state='weird'), gh_reply(state=' '), gh_reply(headRefOid=None), gh_reply(headRefOid=''), gh_reply(headRefName=''), gh_reply(baseRefName=None),
                    'not json', '[]', ''):
            with self.subTest(reply=bad):
                with self.assertRaises(MrMergeError) as got: self.gh.mr_info(GH_LINK, run=self.runner(bad))
                self.assertEqual(got.exception.why, 'bad_reply')
        with self.assertRaises(ValueError): self.gh.mr_info('https://codeup.aliyun.com/org/path/repo/change/9', run=self.runner())

    def test_mr_info_names_why_gh_did_not_answer(self):
        for runner, why in ((None, 'no_tool'), (self.runner(fail=MrLookupError('no_tool')), 'no_tool'), (self.runner(fail=MrLookupError('timeout')), 'timeout'),
                            (self.runner(fail=TimeoutError()), 'timeout'), (self.runner(fail=OSError('no gh')), 'no_tool'),
                            (self.runner(fail=MrLookupError('missing', 'gh: 404')), 'not_found'), (self.runner(fail=MrLookupError('no_access', 'gh: 403')), 'auth')):
            with self.subTest(why=why, runner=runner):
                with self.assertRaises(MrMergeError) as got: self.gh.mr_info(GH_LINK, run=runner)
                self.assertEqual(got.exception.why, why)
        for text, why in (('gh: no pull requests found (404)', 'not_found'), ('gh: HTTP 401: Bad credentials', 'auth'), ('gh: dial tcp: i/o timeout', 'offline'),
                          ('something odd', 'unknown')):
            with self.subTest(text=text):
                run = lambda cmd, **kw: types.SimpleNamespace(returncode=1, stdout='', stderr=text)
                with self.assertRaises(MrMergeError) as got: self.gh.mr_info(GH_LINK, run=run)
                self.assertEqual((got.exception.why, got.exception.detail), (why, text))

    def test_merge_mr_turns_a_draft_ready_then_merges_without_admin_or_auto(self):
        got = self.gh.merge_mr(GH_LINK, head_sha=HEAD.upper(), target='main', method='squash', delete_branch=True, run=self.runner(gh_reply(isDraft=True)))
        self.assertEqual(got, {'ok': True, 'url': GH_LINK, 'number': '12', 'head_sha': HEAD, 'target': 'main', 'method': 'squash', 'delete_branch': True})
        self.assertEqual([c[0] for c in self.calls], [
            ['gh', 'pr', 'view', '12', '--repo', 'a/b', '--json', 'number,title,state,isDraft,headRefName,headRefOid,baseRefName,url'],
            ['gh', 'pr', 'ready', '12', '--repo', 'a/b'],
            ['gh', 'pr', 'merge', '12', '--repo', 'a/b', '--squash', '--match-head-commit', HEAD, '--delete-branch']])
        self.calls.clear()
        got = self.gh.merge_mr(GH_LINK, head_sha=HEAD, target='main', run=self.runner())   # 不是草稿：不转正；不删分支、默认 merge
        self.assertEqual((got['method'], got['delete_branch']), ('merge', False))
        self.assertEqual([c[0][2] for c in self.calls], ['view', 'merge'])
        for cmd, _kw in self.calls:
            self.assertNotIn('--admin', cmd); self.assertNotIn('--auto', cmd)

    def test_merge_mr_refuses_to_merge_when_head_target_or_state_changed(self):
        for reply, head, target, why, state in ((gh_reply(headRefOid='0' * 40), HEAD, 'main', 'head_changed', ''), (gh_reply(baseRefName='dev'), HEAD, 'main', 'target_changed', ''),
                                                (gh_reply(state='MERGED'), HEAD, 'main', 'not_open', 'merged'), (gh_reply(state='CLOSED', isDraft=True), HEAD, 'main', 'not_open', 'closed')):
            with self.subTest(why=why):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.gh.merge_mr(GH_LINK, head_sha=head, target=target, run=self.runner(reply))
                self.assertEqual((got.exception.why, got.exception.state), (why, state))
                self.assertEqual([c[0][2] for c in self.calls], ['view'], '变了就停：不转正、不合')
        for head, target, method in (('', 'main', 'merge'), (HEAD, '', 'merge'), (HEAD, 'main', 'admin'), (HEAD, 'main', '')):
            with self.subTest(head=head, target=target, method=method):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.gh.merge_mr(GH_LINK, head_sha=head, target=target, method=method, run=self.runner())
                self.assertEqual(got.exception.why, 'bad_reply')
                self.assertEqual(self.calls, [])

    def test_merge_mr_names_why_the_merge_did_not_happen(self):
        for text, why in (('X Head branch was modified (409)', 'head_changed'), ('GraphQL: ... does not match the expected head commit', 'head_changed'),
                          ('HTTP 409: Conflict', 'head_changed'), ('X Pull request #12 is not mergeable: merge conflict', 'conflict'), ('X ... is dirty', 'conflict'),
                          ('X required status checks have not passed', 'gate_blocked'), ('X Pull request review required', 'gate_blocked'),
                          ('GraphQL: protected branch', 'gate_blocked'), ('HTTP 403: Resource not accessible by integration', 'auth'),
                          ('gh: HTTP 401: Bad credentials', 'auth'), ('error connecting to api.github.com', 'offline'), ('dial tcp: i/o timeout', 'timeout'),
                          ('something odd', 'unknown')):
            with self.subTest(text=text):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.gh.merge_mr(GH_LINK, head_sha=HEAD, target='main', run=self.runner(merge_fail=text))
                self.assertEqual((got.exception.why, got.exception.detail), (why, text))
                self.assertEqual(len(self.calls), 2)
        for text, why in (('X Pull request is in draft mode', 'draft_locked'), ('gh: HTTP 401', 'auth'), ('no such host', 'offline'), ('something odd', 'unknown')):
            with self.subTest(ready=text):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.gh.merge_mr(GH_LINK, head_sha=HEAD, target='main', run=self.runner(gh_reply(isDraft=True), ready_fail=text))
                self.assertEqual(got.exception.why, why)
                self.assertEqual([c[0][2] for c in self.calls], ['view', 'ready'], '转正没成就不合')
        self.calls.clear()
        with self.assertRaises(MrMergeError) as got: self.gh.merge_mr(GH_LINK, head_sha=HEAD, target='main', run=self.runner(fail=MrLookupError('timeout')))
        self.assertEqual(got.exception.why, 'timeout')


CU_LINK = 'https://codeup.aliyun.com/org/path/repo/change/9'
CU_BASE = 'https://api.example/oapi'
CR = {'title': '标题', 'status': 'UNDER_REVIEW', 'workInProgress': False, 'sourceBranch': 'bot/feat-1', 'targetBranch': 'main', 'detailUrl': CU_LINK}


class CodeupMergeTest(unittest.TestCase):
    def setUp(self):
        self.cu = platforms.get('codeup'); self.calls = []
        self.cfg = {'language': 'en', 'platforms': {'codeup': {'api': CU_BASE, 'token': os.path.join(tempfile.mkdtemp(), 'no-such-token')}}}

    def api(self, cr=None, branch=None, ready_exc=None, merge_exc=None, fail=None):
        """假云效接口：按地址回仓库号、合并请求、分支头；PUT /merge 和 POST /merge 按给的异常抛。"""
        def api(method, url, body=None, **kw):
            self.calls.append((method, url, body, kw))
            if fail is not None: raise fail
            if url.endswith('/repositories/org%2Fpath%2Frepo'): return {'id': 42}
            if '/branches/' in url: return {'name': 'bot/feat-1', 'commit': {'id': HEAD}} if branch is None else branch
            if method == 'PUT':
                if ready_exc: raise ready_exc
                return {'result': True}
            if url.endswith('/changeRequests/9'): return dict(CR) if cr is None else cr
            if url.endswith('/merge'):
                if merge_exc: raise merge_exc
                return {'result': True, 'detailUrl': CU_LINK}
            raise AssertionError('unexpected ' + method + ' ' + url)
        return api

    def merge(self, **over):
        """按默认的头提交、目标分支合并；cr / branch / ready_exc / merge_exc / fail 是给假接口的，其余参数原样交给 merge_mr。"""
        fake = {key: over.pop(key) for key in ('cr', 'branch', 'ready_exc', 'merge_exc', 'fail') if key in over}
        if 'api' not in over: over['api'] = self.api(**fake)
        args = dict(head_sha=HEAD, target='main', cfg=self.cfg); args.update(over)
        return self.cu.merge_mr(CU_LINK, **args)

    def test_mr_info_takes_the_live_head_from_get_branch_and_maps_every_status(self):
        info = self.cu.mr_info(CU_LINK, cfg=self.cfg, api=self.api(), token='proj-tok')
        self.assertEqual((info.platform, info.repo.path, info.number, info.url, info.title), ('codeup', 'org/path/repo', '9', CU_LINK, '标题'))
        self.assertEqual((info.state, info.draft, info.source, info.target, info.head_sha), ('open', False, 'bot/feat-1', 'main', HEAD))
        self.assertEqual([c[:2] for c in self.calls], [('GET', CU_BASE + '/org/repositories/org%2Fpath%2Frepo'), ('GET', CU_BASE + '/org/repositories/42/changeRequests/9'),
                                                        ('GET', CU_BASE + '/org/repositories/42/branches/bot%2Ffeat-1')])
        self.assertEqual([(c[2], c[3]) for c in self.calls], [(None, {'token': 'proj-tok'})] * 3, '项目令牌每次都带上，不读令牌文件')
        self.calls.clear()
        self.cu.mr_info(CU_LINK, cfg=self.cfg, api=self.api())
        self.assertEqual({c[3]['token_path'] for c in self.calls}, {self.cfg['platforms']['codeup']['token']}, '没给项目令牌就读 token_path')
        for status, state, draft in (('UNDER_DEV', 'open', True), ('UNDER_REVIEW', 'open', False), ('TO_BE_MERGED', 'open', False), ('OPEN', 'open', False), ('OPENED', 'open', False),
                                     ('merged', 'merged', False), (' CLOSED', 'closed', False)):
            with self.subTest(status=status):
                self.calls.clear()
                got = self.cu.mr_info(CU_LINK, cfg=self.cfg, api=self.api(cr=dict(CR, status=status)), token='proj-tok')
                self.assertEqual((got.state, got.draft), (state, draft))
                self.assertEqual(len(self.calls), 3 if state == 'open' else 2, '合了、关了的不再问分支头')
        self.assertTrue(self.cu.mr_info(CU_LINK, cfg=self.cfg, api=self.api(cr=dict(CR, workInProgress=True)), token='proj-tok').draft)
        for status, branch in (('LOCKED', None), ('', None), (None, None), ('UNDER_REVIEW', {'commit': {'id': ''}}), ('UNDER_REVIEW', {'name': 'bot/feat-1'}), ('UNDER_REVIEW', 'odd')):
            with self.subTest(status=status, branch=branch):
                with self.assertRaises(MrMergeError) as got: self.cu.mr_info(CU_LINK, cfg=self.cfg, api=self.api(cr=dict(CR, status=status), branch=branch), token='proj-tok')
                self.assertEqual(got.exception.why, 'bad_reply', '认不出的状态、问不实的头提交都不信')
        with self.assertRaises(MrMergeError) as got: self.cu.mr_info(CU_LINK, cfg=self.cfg, api=self.api(cr='odd'), token='proj-tok')
        self.assertEqual(got.exception.why, 'bad_reply')

    def test_merge_mr_turns_under_dev_ready_without_touching_the_title_then_merges(self):
        got = self.merge(cr=dict(CR, status='UNDER_DEV', workInProgress=True), method='rebase', delete_branch=True)
        self.assertEqual(got, {'ok': True, 'url': CU_LINK, 'number': '9', 'head_sha': HEAD, 'target': 'main', 'method': 'rebase', 'delete_branch': True})
        self.assertEqual([(c[0], c[1].rsplit('/', 1)[-1], c[2]) for c in self.calls], [
            ('GET', 'org%2Fpath%2Frepo', None), ('GET', '9', None), ('GET', 'bot%2Ffeat-1', None),
            ('PUT', '9', {'workInProgress': False}), ('POST', 'merge', {'mergeType': 'rebase', 'removeSourceBranch': True})])
        for method, merge_type in (('merge', 'no-fast-forward'), ('squash', 'squash')):
            with self.subTest(method=method):
                self.calls.clear()
                got = self.merge(method=method)
                self.assertEqual((got['method'], got['delete_branch']), (method, False))
                self.assertEqual([(c[0], c[2]) for c in self.calls if c[0] != 'GET'], [('POST', {'mergeType': merge_type, 'removeSourceBranch': False})], '不是草稿不转正')
        for code in (400, 404, 405):
            with self.subTest(ready_http=code):
                self.calls.clear()
                got = self.merge(cr=dict(CR, status='UNDER_DEV'), ready_exc=CodeupApiError(code, 'workInProgress not supported'), token='proj-tok')
                self.assertTrue(got['ok'])
                self.assertEqual([(c[0], c[3]) for c in self.calls][-2:], [('PUT', {'token': 'proj-tok'}), ('POST', {'token': 'proj-tok'})], '接口不支持转正不拦，照合')
        for over in ({'head_sha': ''}, {'target': ' '}, {'method': 'admin'}):
            with self.subTest(over=over):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.merge(**over)
                self.assertEqual((got.exception.why, self.calls), ('bad_reply', []))

    def test_merge_mr_stops_on_changed_head_target_or_state_and_names_merge_failures(self):
        for head, target, why in (('0' * 40, 'main', 'head_changed'), (HEAD, 'dev', 'target_changed'), (HEAD, 'main', 'not_open')):
            with self.subTest(why=why):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.merge(head_sha=head, target=target, cr=dict(CR, status='UNDER_DEV') if why != 'not_open' else dict(CR, status='MERGED'))
                self.assertEqual(got.exception.why, why)
                self.assertEqual({c[0] for c in self.calls}, {'GET'}, '变了就停：不转正、不合')
        for exc, status, why in ((CodeupApiError(409, 'merge request is work in progress'), 'UNDER_DEV', 'draft_locked'), (CodeupApiError(405, 'not allowed'), 'UNDER_DEV', 'draft_locked'),
                                 (CodeupApiError(409, 'conflict: cannot merge'), 'UNDER_REVIEW', 'conflict'), (CodeupApiError(403, '审批未通过'), 'UNDER_REVIEW', 'gate_blocked'),
                                 (CodeupApiError(409, 'review required'), 'UNDER_REVIEW', 'gate_blocked'), (CodeupApiError(401, 'invalid token'), 'UNDER_REVIEW', 'auth'),
                                 (CodeupApiError(403, 'Forbidden'), 'UNDER_REVIEW', 'auth'), (CodeupApiError(404, 'Gone'), 'UNDER_REVIEW', 'not_found'),
                                 (CodeupApiError(500, 'boom'), 'UNDER_REVIEW', 'unknown')):
            with self.subTest(exc=exc.detail, status=status):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.merge(cr=dict(CR, status=status), ready_exc=CodeupApiError(400, 'no'), merge_exc=exc)
                self.assertEqual((got.exception.why, got.exception.code, got.exception.detail), (why, exc.status, exc.detail))
        self.calls.clear()
        with self.assertRaises(MrMergeError) as got: self.merge(cr=dict(CR, status='UNDER_DEV'), ready_exc=CodeupApiError(403, 'Forbidden'))
        self.assertEqual((got.exception.why, got.exception.code), ('auth', '403'))
        self.assertEqual([c[0] for c in self.calls], ['GET', 'GET', 'GET', 'PUT'], '转正没权限就直接抛：不合')
        with self.assertRaises(MrMergeError) as got: self.merge(cr=dict(CR, status='UNDER_DEV'), ready_exc=CodeupApiError(500, 'boom'))
        self.assertEqual((got.exception.why, got.exception.code), ('unknown', '500'))

    def test_failures_name_the_cause_in_the_instance_language_without_secrets(self):
        here = {'language': 'en', 'platforms': {'codeup': {'api': CU_BASE, 'token': os.path.join(tempfile.mkdtemp(), 'host-token'), 'proxy': PROXY}}}
        with open(here['platforms']['codeup']['token'], 'w') as f: f.write(TOKEN)
        self.calls.clear()
        self.cu.mr_info(CU_LINK, cfg=here, api=self.api())   # 走通：代理地址交给接口调用，令牌文件路径不进任何回话
        self.assertEqual({(c[3]['token_path'], c[3]['proxy']) for c in self.calls}, {(here['platforms']['codeup']['token'], PROXY)})
        for exc, why, code in ((CodeupApiError(404, 'Repo.NotFound'), 'not_found', '404'), (CodeupApiError(401, 'Bad token'), 'auth', '401'), (CodeupApiError(403, 'Forbidden'), 'auth', '403'),
                               (CodeupProxyError('auth', 'CONNECT ' + PROXY + ' rejected', 'platform.codeup.proxy_auth'), 'proxy_auth', ''),
                               (CodeupProxyError('timeout', 'timed out via ' + PROXY, 'platform.codeup.proxy_timeout'), 'proxy_timeout', ''),
                               (OSError('connection reset by peer'), 'offline', '')):
            for token in (None, 'proj-tok'):
                with self.subTest(exc=type(exc).__name__ + str(getattr(exc, 'status', '')), token=token):
                    self.calls.clear()
                    with self.assertRaises(MrMergeError) as got: self.cu.mr_info(CU_LINK, cfg=here, api=self.api(fail=exc), token=token)
                    self.assertEqual((got.exception.why, got.exception.code), (why, code))
                    self.assertNotIn('SECRETPW', got.exception.detail); self.assertNotIn('10.0.0.9', got.exception.detail)
                    self.assertNotIn(TOKEN, got.exception.detail); self.assertNotIn(here['platforms']['codeup']['token'], str(got.exception))
        self.assertIn('rejected the username/password', self._why(CU_LINK, here, CodeupProxyError('auth', 'x ' + PROXY, 'platform.codeup.proxy_auth')))
        no_file = {'language': 'zh', 'platforms': {'codeup': {'api': CU_BASE, 'token': os.path.join(tempfile.mkdtemp(), 'no-such-token')}}}
        with self.assertRaises(MrMergeError) as got: self.cu.mr_info(CU_LINK, cfg=no_file, api=self.api(fail=FileNotFoundError(no_file['platforms']['codeup']['token'])))
        self.assertEqual((got.exception.why, got.exception.detail), ('no_token', ''))
        for cfg, why in ((dict(here, platforms={'codeup': {'proxy': 'ftp://' + PROXY}}), 'proxy_invalid'), (dict(here, platforms={'codeup': {'proxy': 'http://u:SECRETPW@10.0.0.9:99999'}}), 'proxy_invalid')):
            with self.subTest(why=why):
                self.calls.clear()
                with self.assertRaises(MrMergeError) as got: self.merge(cfg=cfg, api=self.api(fail=AssertionError('不该发请求')))
                self.assertEqual((got.exception.why, self.calls), (why, []))
                self.assertNotIn('SECRETPW', got.exception.detail); self.assertNotIn('10.0.0.9', got.exception.detail)
                self.assertIn('platforms.codeup.proxy', got.exception.detail)

    def _why(self, link, cfg, exc):
        with self.assertRaises(MrMergeError) as got: self.cu.mr_info(link, cfg=cfg, api=self.api(fail=exc))
        return got.exception.detail


if __name__ == '__main__':
    unittest.main()
