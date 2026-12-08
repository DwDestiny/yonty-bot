"""代码平台登记表：GitHub / Codeup 适配器的公开行为（MR-C1，只加不换）。

Input:  app/platforms/ 的公开入口；假进程执行器和假 Codeup API，不联网、不起子进程
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试
"""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import platforms  # noqa: E402


class RegistryTest(unittest.TestCase):
    def test_detect_github_https_and_ssh(self):
        for url in ('https://github.com/a/b.git', 'git@github.com:a/b.git'):
            with self.subTest(url=url):
                p = platforms.detect(url)
                self.assertIsNotNone(p)
                self.assertEqual(p.name, 'github')
                self.assertEqual(p.platform, 'github')
                self.assertEqual(p.slug, 'a/b')
                r = platforms.ref(url)
                self.assertEqual((r.platform, r.host, r.path, r.slug), ('github', 'github.com', 'a/b', 'a/b'))
                self.assertEqual(r.web_url, 'https://github.com/a/b')

    def test_detect_codeup(self):
        p = platforms.detect('https://codeup.aliyun.com/org/path/repo.git')
        self.assertIsNotNone(p)
        self.assertEqual((p.name, p.platform, p.slug, p.host), ('codeup', 'codeup', 'org/path/repo', 'codeup.aliyun.com'))

    def test_detect_https_with_port_and_userinfo(self):
        """https 地址带端口、用户名或 user:token@ 时仍按真实 host 认平台；归一后的 RepoRef 不带用户名、令牌和端口。"""
        cases = [
            ('https://github.com:443/a/b.git', 'github', 'a/b', 'https://github.com/a/b'),
            ('https://user@github.com/a/b.git', 'github', 'a/b', 'https://github.com/a/b'),
            ('https://user:token-123@github.com:8443/a/b.git', 'github', 'a/b', 'https://github.com/a/b'),
            ('https://codeup.aliyun.com:443/org/path/repo.git', 'codeup', 'org/path/repo', 'https://codeup.aliyun.com/org/path/repo'),
            ('https://user@codeup.aliyun.com/org/path/repo.git', 'codeup', 'org/path/repo', 'https://codeup.aliyun.com/org/path/repo'),
            ('https://user:token-123@codeup.aliyun.com:8443/org/path/repo.git', 'codeup', 'org/path/repo', 'https://codeup.aliyun.com/org/path/repo'),
        ]
        for url, name, slug, web in cases:
            with self.subTest(url=url):
                p = platforms.detect(url)
                self.assertIsNotNone(p)
                self.assertEqual((p.name, p.slug, p.web_url, p.clone_url), (name, slug, web, web + '.git'))
                self.assertNotIn('token-123', p.web_url + p.clone_url)

    def test_error_for_unknown_host_does_not_echo_userinfo_token(self):
        url = 'https://user:token-123@git.example.com:8443/a/b.git'
        self.assertIsNone(platforms.detect(url))
        with self.assertRaises(ValueError) as cm:
            platforms.of_repo(url)
        message = str(cm.exception)
        self.assertIn('git.example.com', message)
        self.assertNotIn('token-123', message)
        self.assertNotIn('user:token-123@', message)

    def test_detect_reads_local_origin_config_without_starting_git(self):
        with tempfile.TemporaryDirectory() as td:
            git = Path(td) / '.git'; git.mkdir()
            (git / 'config').write_text('[remote "origin"]\n\turl = git@github.com:a/b.git\n', encoding='utf-8')
            p = platforms.detect(td)
            self.assertIsNotNone(p)
            self.assertEqual((p.name, p.slug), ('github', 'a/b'))
            self.assertEqual(platforms.ref(td).slug, 'a/b')

    def test_unknown_host_is_not_github_by_default(self):
        self.assertIsNone(platforms.detect('https://git.example.com/a/b.git'))
        self.assertIsNone(platforms.of_repo('https://git.example.com/a/b.git', required=False))
        with self.assertRaises(ValueError) as cm:
            platforms.of_repo('https://git.example.com/a/b.git', required=True)
        self.assertIn('git.example.com', str(cm.exception))
        with self.assertRaises(KeyError): platforms.get('gitlab')

    def test_caps_match_current_platform_abilities(self):
        gh = platforms.caps('github')
        self.assertTrue(all((gh.merge_request_create, gh.review_events, gh.review_comment, gh.ci_status, gh.cloud_clone, gh.draft_mr)))
        self.assertTrue(gh.merge_request_status)
        cu = platforms.caps('codeup')
        self.assertTrue(cu.merge_request_create)
        self.assertTrue(cu.draft_mr)
        self.assertFalse(any((cu.merge_request_status, cu.review_events, cu.review_comment, cu.ci_status, cu.cloud_clone)))


class GitHubAdapterTest(unittest.TestCase):
    def test_create_mr_command_shape_is_the_existing_gh_shape(self):
        calls = []
        def run(cmd, **kw):
            calls.append((cmd, kw))
            return types.SimpleNamespace(returncode=0, stdout='https://github.com/a/b/pull/12\n', stderr='')
        ref = platforms.ref('https://github.com/a/b.git')
        mr = platforms.get('github').create_mr(ref, 'bot/x', 'main', '标题', '正文', run=run, cwd='/repo')
        self.assertEqual(calls[0][0], ['gh', 'pr', 'create', '--draft', '--head', 'bot/x', '--title', '标题', '--body', '正文', '--base', 'main'])
        self.assertEqual(calls[0][1]['cwd'], '/repo')
        self.assertEqual((mr.url, mr.text), ('https://github.com/a/b/pull/12', 'https://github.com/a/b/pull/12'))

    def test_merged_by_mr_only_true_when_head_matches_tip(self):
        def run(cmd, **kw):
            import json
            return types.SimpleNamespace(returncode=0, stdout=json.dumps([{'number': 2, 'headRefOid': 'tip'}]), stderr='')
        ref = platforms.ref('https://github.com/a/b.git')
        self.assertTrue(platforms.get('github').merged_by_mr(ref, 'bot/x', 'tip', run=run, cwd='/repo'))
        self.assertFalse(platforms.get('github').merged_by_mr(ref, 'bot/x', 'other', run=run, cwd='/repo'))
        self.assertIsNone(platforms.get('github').merged_by_mr(ref, 'bot/x', 'tip'))

    def test_review_event_and_cloud_clone_url(self):
        payload = {'action': 'opened', 'number': 3,
                   'repository': {'full_name': 'a/b'},
                   'pull_request': {'number': 3, 'title': 't', 'draft': False, 'user': {'login': 'botter[bot]', 'type': 'Bot'},
                                    'head': {'sha': 'abc', 'ref': 'bot/x'}, 'base': {'ref': 'main'}}}
        ev = platforms.get('github').review_event('github', payload)
        self.assertEqual((ev.platform, ev.slug, ev.number, ev.head, ev.base_ref, ev.bot), ('github', 'a/b', 3, 'abc', 'main', True))
        self.assertEqual(ev.url, 'https://github.com/a/b/pull/3')
        self.assertEqual(platforms.get('github').cloud_clone_url(platforms.ref('git@github.com:a/b.git')), 'https://github.com/a/b')


class CodeupAdapterTest(unittest.TestCase):
    def test_credential_path_config_priority(self):
        p = platforms.get('codeup')
        self.assertEqual(p.credential_paths({}), ['~/.config/codeup'])
        self.assertEqual(p.token_path({'tasks': {'codeup_token': '~/old'}}), '~/old')
        self.assertEqual(p.token_path({'tasks': {'codeup_token': '~/old'}, 'platforms': {'codeup': {'token': '~/new'}}}), '~/new')

    def test_create_mr_uses_repository_lookup_then_change_requests(self):
        calls = []
        def api(method, url, body=None, token_path=''):
            calls.append((method, url, body, token_path))
            if method == 'GET': return {'id': 42, 'defaultBranch': 'master'}
            return {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}
        cfg = {'platforms': {'codeup': {'token': '~/tok', 'api': 'https://api.example/oapi'}}}
        ref = platforms.ref('https://codeup.aliyun.com/org/path/repo.git')
        mr = platforms.get('codeup').create_mr(ref, 'bot/x', '', '标题', '正文', cfg=cfg, api=api)
        self.assertEqual(calls[0][:2], ('GET', 'https://api.example/oapi/org/repositories/org%2Fpath%2Frepo'))
        self.assertEqual(calls[1][0:2], ('POST', 'https://api.example/oapi/org/repositories/42/changeRequests'))
        self.assertEqual(calls[0][3], '~/tok')
        body = calls[1][2]
        self.assertEqual((body['sourceBranch'], body['targetBranch'], body['workInProgress']), ('bot/x', 'master', True))
        self.assertEqual((mr.number, mr.target, mr.url), ('7', 'master', 'https://codeup.example/mr/7'))
        self.assertIn('草稿合并请求 !7', mr.text)


if __name__ == '__main__':
    unittest.main()
