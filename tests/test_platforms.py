"""代码平台登记表：GitHub / Codeup 适配器的公开行为（MR-C1，只加不换），和建合并请求、查合并状态经平台对象的 tasks_finish（MR-C2）。
建合并请求往公开仓库发请求之前扫私人信息（跟发帖护栏同一份判法）也在这里。

Input:  app/platforms/ 的公开入口；假进程执行器和假 Codeup API，不联网、不起子进程。
        tasks_finish 那几类用临时实例（app/ 的代码文件、指向 app/platforms 的顶层软链、最小 config.json）和本地裸仓库当 origin；
        可见性缓存、同事和群的名字文件按需写进实例的 state/，内容全是编的
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。tasks_finish 的测试碰不到真 gh（PATH 里只有记录调用的假 gh，末尾的诱饵 gh 碰到就红）
        和真网络（进程里的连接一律拒绝；命令行子进程里的 git 也是假的，不出网）
"""
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import platforms  # noqa: E402

APP = Path(platforms.__file__).resolve().parents[1]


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

    def test_local_bare_mirror_path_is_github_only_as_a_whole_directory(self):
        """远端是本地裸仓库的路径（不联网时当 GitHub 的替身）：目录 …/github.com/<owner>/<repo> 整段认，归一成 GitHub 的地址。
        路径里只是带着 github 字样的不算；带 scheme 或 user@host: 的网络地址照旧只按 host 认，路径里有没有 github.com 都不算数。"""
        for url in ('/srv/mirror/github.com/a/b.git', 'file:///srv/mirror/github.com/a/b.git', '../github.com/a/b'):
            with self.subTest(url=url):
                p = platforms.detect(url)
                self.assertEqual((p.name, p.slug, p.web_url), ('github', 'a/b', 'https://github.com/a/b'))
        for url in ('/srv/my-github.com/a/b.git', '/srv/github.com.example.org/a/b.git', '/srv/github.com/a', '/srv/github.com/a/b c',
                    'https://mirror.example/github.com/a/b.git', 'https://mirror.example/a/github.com/a/b.git',
                    'git@mirror.example:github.com/a/b.git', 'git@mirror.example:sub/github.com/a/b.git', 'ssh://git@mirror.example/sub/github.com/a/b.git'):
            with self.subTest(url=url): self.assertIsNone(platforms.detect(url))

    def assert_network_github(self, url, slug='a/b'):
        """评审和云端用的入口（network_ref）把这个远端认成 GitHub，归一成 https://github.com/<slug>（不带用户名、令牌、端口）；
        本地仓库的 origin 写成这个地址时也一样。"""
        r = platforms.network_ref(url)
        self.assertEqual((r.platform, r.slug, r.web_url, r.clone_url), ('github', slug, f'https://github.com/{slug}', f'https://github.com/{slug}.git'))
        with tempfile.TemporaryDirectory() as td:
            git = Path(td) / '.git'; git.mkdir()
            (git / 'config').write_text(f'[remote "origin"]\n\turl = {url}\n', encoding='utf-8')
            self.assertEqual(platforms.network_ref(td).slug, slug)
        return r

    def test_ssh_scheme_remote_is_github(self):
        """ssh://git@github.com/<o>/<r>：和 https、git@ 的 scp 写法一样是 GitHub（评审、云端都认）。"""
        self.assert_network_github('ssh://git@github.com/a/b.git')

    def test_uppercase_github_host_is_github(self):
        """host 和 scheme 大写（HTTPS://GITHUB.COM/<o>/<r>）照旧是 GitHub，归一成小写的 https 地址。"""
        self.assert_network_github('HTTPS://GITHUB.COM/a/b.git')

    def test_github_commit_ci_green_red_unknown_and_release(self):
        """升级前核 CI：check runs 全绿才 green；明确失败 red；接口/未完成是 unknown；v 标签对应的 Release 也算已验证。"""
        p = platforms.get('github'); ref = p.parse_remote('https://github.com/a/b.git'); sha = 'c' * 40
        def fetcher(rows):
            def fetch(url):
                if url.endswith('/tags?per_page=100'): return rows.get('tags', [])
                if '/releases/tags/' in url: return rows.get('release', {})
                if '/check-runs' in url: return rows.get('checks', {'total_count': 0, 'check_runs': []})
                if url.endswith('/status'): return rows.get('status', {})
                raise AssertionError(url)
            return fetch
        green = {'checks': {'total_count': 1, 'check_runs': [{'name': 'ci-ok', 'status': 'completed', 'conclusion': 'success'}]}, 'status': {'state': 'success'}}
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(green))['state'], 'green')
        red = dict(green, checks={'total_count': 1, 'check_runs': [{'name': 'ci', 'status': 'completed', 'conclusion': 'failure'}]})
        got = p.commit_ci(ref, sha, '1.2.0', fetcher(red)); self.assertEqual((got['state'], got['source']), ('red', 'ci'))
        pending = dict(green, checks={'total_count': 1, 'check_runs': [{'name': 'ci', 'status': 'in_progress'}]})
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(pending))['state'], 'unknown')
        legacy_pending = dict(green, status={'state': 'pending', 'statuses': [{'state': 'pending'}]})
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(legacy_pending))['state'], 'unknown')
        rel = {'tags': [{'name': 'v1.2.0', 'commit': {'sha': sha}}], 'release': {'tag_name': 'v1.2.0', 'draft': False, 'prerelease': False}, 'checks': {'total_count': 0, 'check_runs': []}, 'status': {}}
        got = p.commit_ci(ref, sha, '1.2.0', fetcher(rel)); self.assertEqual((got['state'], got['source']), ('green', 'release'))
        pre = dict(rel, release={'tag_name': 'v1.2.0', 'draft': False, 'prerelease': True}, checks={'total_count': 1, 'check_runs': [{'name': 'ci-ok', 'status': 'completed', 'conclusion': 'failure'}]})
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(pre))['state'], 'red', '预发布 Release 不能当正式发版证明')
        draft = dict(pre, release={'tag_name': 'v1.2.0', 'draft': True, 'prerelease': False})
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(draft))['state'], 'red', '草稿 Release 不能当发版证明')
        legacy_only = {'checks': {'total_count': 0, 'check_runs': []}, 'status': {'state': 'success', 'statuses': [{'state': 'success', 'context': 'outside'}]}}
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(legacy_only))['state'], 'unknown', '没有 check run 时，任意外部 status success 不算绿')
        for conclusion in ('skipped', 'neutral'):
            rows = dict(green, checks={'total_count': 1, 'check_runs': [{'name': 'ci-ok', 'status': 'completed', 'conclusion': conclusion}]})
            self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(rows))['state'], 'unknown', conclusion + ' 不算绿')
        unrelated = dict(green, checks={'total_count': 1, 'check_runs': [{'name': 'lint', 'status': 'completed', 'conclusion': 'success'}]})
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(unrelated))['state'], 'unknown', '无关检查 success 不算 ci-ok 绿')
        custom = dict(green, checks={'total_count': 1, 'check_runs': [{'name': 'main-green', 'status': 'completed', 'conclusion': 'success'}]})
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', fetcher(custom), required_check='main-green')['state'], 'green')
        def broken(url): raise OSError('offline')
        self.assertEqual(p.commit_ci(ref, sha, '1.2.0', broken)['state'], 'unknown')

    def test_github_commit_ci_paginates_second_page_green_and_red(self):
        """check-runs 超过 100 条时按需翻页合并：第 2 页补上 ci-ok 才绿，失败短路红，满页缺总数 fail-closed。"""
        p = platforms.get('github'); ref = p.parse_remote('https://github.com/a/b.git'); sha = 'd' * 40
        def run_row(i, conclusion='success'):
            return {'id': i, 'name': f'job-{i}', 'status': 'completed', 'conclusion': conclusion}
        def fetcher(pages, urls):
            def fetch(url):
                urls.append(url)
                if url.endswith('/status'): return {'state': 'success'}
                if '/check-runs' in url:
                    page = int(url.split('&page=')[1]) if '&page=' in url else 1
                    return pages[page]
                raise AssertionError(url)
            return fetch
        page1 = [run_row(i) for i in range(1, 101)]
        page2 = [run_row(i) for i in range(101, 107)] + [run_row(100)]
        page2[-1]['name'] = 'ci-ok'
        urls = []
        got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 106, 'check_runs': page1}, 2: {'total_count': 106, 'check_runs': page2}}, urls))
        self.assertEqual(got['state'], 'green')
        self.assertTrue(urls[0].endswith('/commits/' + sha + '/check-runs?per_page=100'))
        self.assertEqual(len(urls), 3)
        red_pages = {1: {'total_count': 106, 'check_runs': page1}, 2: {'total_count': 106, 'check_runs': [run_row(i) for i in range(101, 107)]}}
        red_pages[2]['check_runs'][-1]['conclusion'] = 'timed_out'
        urls = []
        got = p.commit_ci(ref, sha, '', fetcher(red_pages, urls))
        self.assertEqual((got['state'], got['source']), ('red', 'ci'))
        self.assertEqual([u for u in urls if u.endswith('/status')], [])
        fail_pages = {1: {'total_count': 106, 'check_runs': page1}, 2: {'total_count': 106, 'check_runs': [run_row(i) for i in range(101, 107)]}}
        fail_pages[2]['check_runs'][0]['conclusion'] = 'failure'
        self.assertEqual(p.commit_ci(ref, sha, '', fetcher(fail_pages, []))['state'], 'red')
        missing_total = [run_row(i) for i in range(1, 101)]
        missing_total[0]['name'] = 'ci-ok'
        urls = []
        def fetch_no_page2(url):
            urls.append(url)
            if url.endswith('/status'): return {'state': 'success'}
            if url.endswith('/check-runs?per_page=100'): return {'check_runs': missing_total}
            raise AssertionError('unexpected pagination: ' + url)
        got = p.commit_ci(ref, sha, '', fetch_no_page2)
        self.assertEqual(got['state'], 'unknown')
        self.assertIn('check-runs incomplete', got['detail'])
        self.assertFalse(any('&page=' in u for u in urls))

    def test_github_commit_ci_pagination_total_drift_and_error_fail_closed(self):
        """翻页中途 total_count 变大要继续翻到齐全；某一页出错、空页或超过 10 页没收齐都 fail-closed。"""
        p = platforms.get('github'); ref = p.parse_remote('https://github.com/a/b.git'); sha = 'e' * 40
        def run_row(i):
            return {'id': i, 'name': 'ci-ok' if i == 101 else f'job-{i}', 'status': 'completed', 'conclusion': 'success'}
        def fetcher(pages, fail=None, urls=None):
            def fetch(url):
                if urls is not None: urls.append(url)
                if url.endswith('/status'): return {'state': 'success'}
                if '/check-runs' in url:
                    page = int(url.split('&page=')[1]) if '&page=' in url else 1
                    if fail == page: raise OSError('offline')
                    return pages.get(page)
                raise AssertionError(url)
            return fetch
        page1 = [run_row(i) for i in range(1, 101)]
        drifted = {1: {'total_count': 101, 'check_runs': page1},
                   2: {'total_count': 107, 'check_runs': [run_row(i) for i in range(101, 107)]},
                   3: {'total_count': 107, 'check_runs': [run_row(107)]}}
        urls = []
        got = p.commit_ci(ref, sha, '', fetcher(drifted, urls=urls))
        self.assertEqual(got['state'], 'green')
        self.assertEqual(len([u for u in urls if '/check-runs' in u]), 3)
        short = {1: {'total_count': 101, 'check_runs': page1},
                 2: {'total_count': 107, 'check_runs': [run_row(i) for i in range(101, 107)]},
                 3: {'total_count': 107, 'check_runs': [run_row(101)]}}
        got = p.commit_ci(ref, sha, '', fetcher(short))
        self.assertEqual(got['state'], 'unknown')
        self.assertIn('page 4', got['detail'])
        got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 101, 'check_runs': page1}}, fail=2))
        self.assertEqual(got['state'], 'unknown')
        self.assertIn('page 2', got['detail'])
        self.assertIn('OSError', got['detail'])
        got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 101, 'check_runs': page1},
                                                2: {'total_count': 101, 'check_runs': []}}))
        self.assertEqual(got['state'], 'unknown')
        self.assertIn('page 2', got['detail'])
        many = {1: {'total_count': 1200, 'check_runs': page1}}
        for page in range(2, 11):
            base = (page - 1) * 100
            many[page] = {'total_count': 1200, 'check_runs': [run_row(base + i) for i in range(1, 101)]}
        got = p.commit_ci(ref, sha, '', fetcher(many))
        self.assertEqual(got['state'], 'unknown')
        self.assertIn('check-runs incomplete', got['detail'])

    def test_github_commit_ci_skipped_non_required_jobs_count_as_passed(self):
        """Actions 条件跳过的作业（completed/skipped）不算失败：ci-ok success 加若干 skipped（含翻页后第 2 页上的）算 green；
        必选汇总 ci-ok 自己 skipped 绝不判绿（unknown）；skipped 旁边的失败结论照旧红，neutral 和没跑完的照旧 unknown。"""
        p = platforms.get('github'); ref = p.parse_remote('https://github.com/a/b.git'); sha = 'f' * 40
        def job(name, conclusion='skipped', status='completed'):
            return {'name': name, 'status': status, 'conclusion': conclusion}
        def fetcher(pages, urls=None):
            def fetch(url):
                if urls is not None: urls.append(url)
                if url.endswith('/status'): return {'state': 'success'}
                if '/check-runs' in url: return pages[int(url.split('&page=')[1]) if '&page=' in url else 1]
                raise AssertionError(url)
            return fetch
        ci_ok = job('ci-ok', 'success')
        skipped = [job(n) for n in ('lint-windows', 'e2e-optional', 'docs-preview')]
        got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 4, 'check_runs': [ci_ok] + skipped}}))
        self.assertEqual((got['state'], got['detail'], got['source']), ('green', 'ci-ok success', 'ci'), '非必选的 skipped 不该把绿的提交判成 unknown')
        page1 = [ci_ok] + [job(f'job-{i}', 'success') for i in range(1, 100)]
        urls = []
        pages = {1: {'total_count': 106, 'check_runs': page1}, 2: {'total_count': 106, 'check_runs': skipped + [job(f'job-{i}', 'success') for i in range(100, 103)]}}
        got = p.commit_ci(ref, sha, '', fetcher(pages, urls))
        self.assertEqual(got['state'], 'green', '第 2 页上的 skipped 也一样放行')
        self.assertEqual(len([u for u in urls if '/check-runs' in u]), 2)
        for others in ([], skipped, [job('lint', 'success')]):
            with self.subTest(others=[x['name'] for x in others]):
                got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 1 + len(others), 'check_runs': [job('ci-ok')] + others}}))
                self.assertEqual(got['state'], 'unknown', '必选 ci-ok 自己 skipped 绝不判绿')
        for conclusion in ('failure', 'cancelled', 'timed_out', 'action_required', 'stale'):
            with self.subTest(conclusion=conclusion):
                got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 3, 'check_runs': [ci_ok, job('broken', conclusion)] + skipped[:1]}}))
                self.assertEqual((got['state'], got['source'], got['detail']), ('red', 'ci', 'check-run broken ' + conclusion), 'skipped 不能盖住失败结论')
        for other in (job('lint', 'neutral'), job('lint', status='in_progress'), job('lint', status='queued', conclusion=None)):
            with self.subTest(other=(other['status'], other['conclusion'])):
                got = p.commit_ci(ref, sha, '', fetcher({1: {'total_count': 3, 'check_runs': [ci_ok, other] + skipped[:1]}}))
                self.assertEqual(got['state'], 'unknown', 'neutral、没跑完的照旧不放行')

    def test_https_remote_with_username_is_github(self):
        """https://user:token@github.com/<o>/<r>：带用户名、令牌的也是 GitHub，归一后的地址里不带它们。"""
        r = self.assert_network_github('https://u:tok@github.com/a/b.git')
        self.assertNotIn('tok', r.web_url + r.clone_url + r.path)

    def test_https_remote_on_port_443_is_github(self):
        """https://github.com:443/<o>/<r>：带端口的也是 GitHub，归一后的地址不带端口。"""
        self.assert_network_github('https://github.com:443/a/b.git')

    def test_network_ref_does_not_take_local_mirror_paths(self):
        """评审和云端只认网络地址：本地路径的裸仓库替身（…/github.com/<o>/<r>、file:// 写法、本地仓库的 origin 指向它）都不认，
        哪怕 detect 为了建合并请求、查合并状态照旧把它当 GitHub。"""
        for url in ('/srv/mirror/github.com/a/b.git', 'file:///srv/mirror/github.com/a/b.git', '../github.com/a/b'):
            with self.subTest(url=url):
                self.assertEqual(platforms.detect(url).name, 'github')
                self.assertIsNone(platforms.network_ref(url))
        with tempfile.TemporaryDirectory() as td:
            git = Path(td) / '.git'; git.mkdir()
            (git / 'config').write_text('[remote "origin"]\n\turl = /srv/mirror/github.com/a/b.git\n', encoding='utf-8')
            self.assertEqual(platforms.detect(td).name, 'github')
            self.assertIsNone(platforms.network_ref(td))
        for url in ('https://git.example.com/a/b.git', 'https://codeup.aliyun.com/org/path/repo.git', 'https://evil.example/github.com/a/b.git'):
            with self.subTest(url=url): self.assertNotEqual((platforms.network_ref(url) or types.SimpleNamespace(platform=None)).platform, 'github')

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
        self.assertEqual(platforms.legacy_cloud_host(), platforms.get('github').host, '升级前能云端克隆的只有一家：老任务的仓库地址按它的 host 写')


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

    def test_review_event_takes_the_webhook_event_name_only_when_it_is_given(self):
        """给了 webhook 的事件名就只认 pull_request（缺失、为空、别的名字都不是合并请求事件）；不给事件名只看正文的形状。"""
        payload = {'action': 'opened', 'number': 3, 'repository': {'full_name': 'a/b'}, 'pull_request': {'number': 3, 'head': {'sha': 'abc'}}}
        gh = platforms.get('github')
        self.assertEqual((gh.review_event('github', payload).slug, gh.review_event('github', payload, 'pull_request').number), ('a/b', 3))
        for event in ('', 'push', 'PING', 'pull_request '):
            with self.subTest(event=event): self.assertIsNone(gh.review_event('github', payload, event))
        self.assertIsNone(gh.review_event('codeup', payload, 'pull_request'))


class CodeupAdapterTest(unittest.TestCase):
    def test_credential_path_config_priority(self):
        p = platforms.get('codeup')
        self.assertEqual(p.credential_paths({}), ['~/.config/codeup'])
        self.assertEqual(p.token_path({'tasks': {'codeup_token': '~/old'}}), '~/old')
        self.assertEqual(p.token_path({'tasks': {'codeup_token': '~/old'}, 'platforms': {'codeup': {'token': '~/new'}}}), '~/new')

    def test_explicit_token_is_used_without_opening_token_path(self):
        """显式 token 直接进 x-yunxiao-token 头，不打开 token_path；create_mr / mr_refs 也把它传给两次 API。"""
        cu = platforms.get('codeup')
        seen = []
        class R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"id": 42, "localId": 7, "sourceBranch": "f", "targetBranch": "m"}'
        def open_url(req, timeout=None):
            seen.append((req.get_method(), req.full_url, req.headers['X-yunxiao-token'])); return R()
        with mock.patch.object(urllib.request, 'urlopen', open_url), mock.patch('builtins.open', side_effect=AssertionError('不该打开 token_path')):
            cu.api('GET', 'https://x/a', token='proj-tok', token_path='/no/such/token')
        self.assertEqual(seen[-1][2], 'proj-tok')
        calls = []
        def api(method, url, body=None, token_path='', token=''):
            calls.append((method, token, token_path))
            if method == 'GET' and '/repositories/org' in url: return {'id': 42}
            if method == 'POST': return {'localId': 7}
            return {'id': 42, 'sourceBranch': 'f', 'targetBranch': 'm'}
        cu.create_mr(platforms.ref(CU_URL), 'bot/x', '', '标题', '正文', cfg={'platforms': {'codeup': {'token': '/host'}}}, api=api, token='proj-tok')
        self.assertEqual([(t, p) for _m, t, p in calls], [('proj-tok', ''), ('proj-tok', '')])
        calls.clear(); cu.mr_refs(cu.parse_mr_url('https://codeup.aliyun.com/org/path/repo/change/9'), cfg={'platforms': {'codeup': {'token': '/host'}}}, api=api, token='proj-tok')
        self.assertEqual([(t, p) for _m, t, p in calls], [('proj-tok', ''), ('proj-tok', '')])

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


GH_URL, CU_URL, OTHER_URL = 'https://github.com/a/b.git', 'https://codeup.aliyun.com/org/path/repo.git', 'https://gitlab.com/a/b.git'
GH_CREATE = ['gh', 'pr', 'create', '--draft', '--head', 'bot/x-1', '--title', '标题', '--body', '说明正文\n']
GH_LIST = ['gh', 'pr', 'list', '--head', 'bot/x-1', '--state', 'merged', '--json', 'number,headRefOid', '--limit', '10']
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8").write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}, ensure_ascii=False) + "\n")
mode = os.environ.get("FAKE_GH_MODE", "ok")
if mode == "fail":
    sys.stderr.write("gh: 没登录 (HTTP 401)\n"); sys.exit(1)
if mode == "fail-empty": sys.exit(3)
if sys.argv[1:3] == ["pr", "create"]: print("https://github.com/a/b/pull/12"); sys.exit(0)
if sys.argv[1:3] == ["pr", "list"]: print(os.environ.get("FAKE_GH_JSON", "[]")); sys.exit(0)
sys.exit(9)
'''
DECOY_GH = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8").write(json.dumps({"decoy": True, "argv": sys.argv[1:]}) + "\n")
sys.exit(99)
'''
FAKE_GIT = r'''#!/usr/bin/env python3
import os, subprocess, sys
a = sys.argv[1:]
repo = a[1] if a[:1] == ["-C"] else ""
if a[:1] == ["-C"]: a = a[2:]
if a[:3] == ["remote", "get-url", "origin"]: print(os.environ.get("FAKE_ORIGIN", "https://github.com/a/b.git")); sys.exit(0)
if a[:1] == ["ls-remote"]: sys.exit(0)   # 远端有没有这个分支：测试里当有
sys.exit(subprocess.run(["__REAL_GIT__", "-C", repo, *a]).returncode)
'''


class SharedArgumentsTest(unittest.TestCase):
    """MR-C2：调用方给所有平台同一组参数（执行器、仓库目录、实例配置），平台用不着的照收；merged 的回答分四种。"""

    def test_create_mr_takes_run_cwd_and_cfg_on_every_platform(self):
        calls = []
        def run(cmd, **kw):
            calls.append(('run', cmd, kw)); return types.SimpleNamespace(returncode=0, stdout='https://github.com/a/b/pull/12\n', stderr='')
        cfg = {'platforms': {'codeup': {'token': '~/tok'}}}
        gh = platforms.get('github').create_mr(platforms.ref(GH_URL), 'bot/x', 'main', '标题', '正文', run=run, cwd='/repo', cfg=cfg)
        self.assertEqual(calls, [('run', ['gh', 'pr', 'create', '--draft', '--head', 'bot/x', '--title', '标题', '--body', '正文', '--base', 'main'],
                                  {'capture_output': True, 'text': True, 'cwd': '/repo'})])
        self.assertEqual(gh.text, 'https://github.com/a/b/pull/12')
        def api(method, url, body=None, token_path=''):
            calls.append(('api', method, token_path)); return {'id': 1} if method == 'GET' else {'localId': 5, 'detailUrl': 'https://x/mr/5'}
        cu = platforms.get('codeup').create_mr(platforms.ref(CU_URL), 'bot/x', '', '标题', '正文', run=run, cwd='/repo', cfg=cfg, api=api)
        self.assertEqual(calls[1:], [('api', 'GET', '~/tok'), ('api', 'POST', '~/tok')])
        self.assertEqual(cu.text, '草稿合并请求 !5：bot/x → main\nhttps://x/mr/5')   # 回执沿用命令行原来的印法

    def test_mr_receipt_prints_missing_number_and_address_like_before(self):
        """POST 没回编号、没回地址时印出来的和迁移前的 f-string 一样：缺号印 None，缺地址是空行。"""
        def api(method, url, body=None, token_path=''): return {'id': 1} if method == 'GET' else {'title': 'x'}
        cu = platforms.get('codeup').create_mr(platforms.ref(CU_URL), 'bot/x', '', '标题', '正文', run=lambda *a, **k: None, api=api)
        self.assertEqual(cu.text, '草稿合并请求 !None：bot/x → main\n')
        self.assertEqual((cu.number, cu.url), ('', ''))

    def test_merged_answer_is_one_of_four(self):
        gh, ref = platforms.get('github'), platforms.ref(GH_URL)
        def runner(out, rc=0):
            return lambda cmd, **kw: types.SimpleNamespace(returncode=rc, stdout=out, stderr='')
        self.assertEqual(gh.merged_answer(ref, 'bot/x', 'tip', run=runner('[{"number": 1, "headRefOid": "tip"}]')), 'merged')
        self.assertEqual(gh.merged_answer(ref, 'bot/x', 'tip', run=runner('[{"number": 1, "headRefOid": "other"}]')), 'stale')
        self.assertEqual(gh.merged_answer(ref, 'bot/x', 'tip', run=runner('[]')), 'none')
        self.assertEqual(gh.merged_answer(ref, 'bot/x', 'tip', run=runner('[{"headRefOid": "tip"}]', rc=1)), 'none')
        for out in ('{oops', '{"number": 1}', '["x"]'):
            self.assertEqual(gh.merged_answer(ref, 'bot/x', 'tip', run=runner(out)), 'none' if out == '["x"]' else None, out)
        def dead(cmd, **kw): raise OSError('gh 起不来')
        self.assertIsNone(gh.merged_answer(ref, 'bot/x', 'tip', run=dead))
        self.assertIsNone(gh.merged_answer(ref, 'bot/x', 'tip'))
        self.assertIsNone(platforms.get('codeup').merged_answer(ref, 'bot/x', 'tip', run=runner('[]')))   # 不查合并状态的平台答不了

    def test_texts_load_without_i18n_importable(self):
        """tasks.py 按路径加载时实例目录不在 sys.path，i18n 按名字导不进：文案改读 platforms/ 旁边的 i18n.py，报错照旧带 host 名。"""
        with mock.patch.dict(sys.modules, {'i18n': None}):
            with self.assertRaises(ValueError) as cm: platforms.of_repo(OTHER_URL)
        self.assertEqual(str(cm.exception), 'gitlab.com 还不支持自动建合并请求，把分支名告诉派活人')


class TasksCase(unittest.TestCase):
    """临时实例：app/ 的代码文件、指向 app/platforms 的顶层软链（scaffold 也这样摆）、最小 config.json；本地裸仓库当 origin。
    tasks.py 按路径加载，实例目录不进 sys.path。HOME 换成临时目录；PATH 里只有记录调用的假 gh、假 git 和系统目录，末尾是碰到就红的诱饵 gh。"""

    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix='p2c2-'); self.addCleanup(t.cleanup)
        self.root = Path(t.name); self.home = self.root / 'home'; self.inst = self.root / 'inst'; self.bin = self.root / 'bin'
        for d in (self.home, self.inst, self.bin, self.bin / 'decoy'): d.mkdir(parents=True)
        app = Path(platforms.__file__).resolve().parent.parent
        for f in app.glob('*.py'): shutil.copy(f, self.inst / f.name)
        shutil.copytree(app / 'texts', self.inst / 'texts')
        os.symlink(app / 'platforms', self.inst / 'platforms')
        self.log = self.root / 'gh.log'
        self.real_git = shutil.which('git', path='/usr/bin:/bin')
        for name, text in (('gh', FAKE_GH), ('decoy/gh', DECOY_GH), ('git', FAKE_GIT.replace('__REAL_GIT__', self.real_git))):
            (self.bin / name).write_text(text, encoding='utf-8'); (self.bin / name).chmod(0o755)
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin:{self.bin / "decoy"}', 'FAKE_GH_LOG': str(self.log), 'FAKE_GH_MODE': 'ok'}
        patcher = mock.patch.dict(os.environ, env); patcher.start(); self.addCleanup(patcher.stop)
        self.refuse_net()
        self.tok = {'tok-default': self.home / '.config' / 'codeup' / 'token', 'tok-old': self.root / 'tok-old', 'tok-new': self.root / 'tok-new'}
        for text, path in self.tok.items(): path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text + '\n', encoding='utf-8')
        # 本地裸仓库当 origin：main 上一个提交；bot/x-1 领先一个提交（没合）；bot/gone 是 main 的祖先（合了）
        origin, self.repo = self.root / 'origin.git', self.root / 'repo'
        self.git('init', '-q', '--bare', str(origin), repo=None); self.git('clone', '-q', str(origin), str(self.repo), repo=None)
        (self.repo / 'a').write_text('a\n'); self.git_in('add', 'a'); self.git_in('commit', '-q', '-m', 'c1'); self.git_in('branch', '-M', 'main')
        self.git_in('push', '-q', 'origin', 'main'); self.git_in('checkout', '-q', '-b', 'bot/gone'); self.git_in('checkout', '-q', 'main')
        self.git_in('checkout', '-q', '-b', 'bot/x-1'); (self.repo / 'b').write_text('b\n'); self.git_in('add', 'b'); self.git_in('commit', '-q', '-m', 'c2')
        self.git_in('push', '-q', 'origin', 'bot/x-1'); self.git_in('push', '-q', 'origin', 'bot/gone'); self.git_in('checkout', '-q', 'main')
        self.body = self.root / 'body.md'; self.body.write_text('说明正文\n', encoding='utf-8')

    def refuse_net(self):
        def refuse(*a, **k): raise AssertionError('不许连真网络：' + repr(a[1:2]))   # noqa: E731
        old = socket.socket.connect; socket.socket.connect = refuse
        self.addCleanup(setattr, socket.socket, 'connect', old)

    def git(self, *a, repo='default'):
        """建仓库用真 git（不走 PATH 上的假的）；repo=None 时不带 -C。"""
        where = [self.real_git] + ([] if repo is None else ['-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@x'])
        subprocess.run([*where, *a], check=True, capture_output=True)
    def git_in(self, *a): self.git(*a)

    def load(self, extra=None):
        """照配置重建实例的 tasks：extra 并进 config.json 的顶层。"""
        cfg = {'service_name': 'p2c2', 'owner_name': '主人', 'workdir': str(self.root), 'tasks': {'root': str(self.root / 'bot-tasks')}}
        cfg.update(extra or {})
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        spec = importlib.util.spec_from_file_location('p2c2_tasks_' + uuid.uuid4().hex[:8], self.inst / 'tasks.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

    def origin(self, url):
        """这个测试里 git remote get-url origin 的输出（PATH 上的假 git 给）。"""
        os.environ['FAKE_ORIGIN'] = url; self.addCleanup(os.environ.pop, 'FAKE_ORIGIN', None)

    def visibility(self, slug, value=None):
        """服务缓存的仓库可见性（实例 state/gh-visibility.json）：写了就不再问 gh；value 不给是删掉缓存（查不到按公开算）。"""
        path = self.inst / 'state' / 'gh-visibility.json'
        if value is None: path.unlink(missing_ok=True); return
        path.parent.mkdir(exist_ok=True)
        rows = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        path.write_text(json.dumps(dict(rows, **{slug: {'visibility': value, 'at': time.time()}})), encoding='utf-8')

    def gh_calls(self):
        self.log.write_text('', encoding='utf-8'); return lambda: [json.loads(x) for x in self.log.read_text(encoding='utf-8').splitlines() if x.strip()]

    def mr_args(self, *extra, branch='bot/x-1'):
        return ['--title', '标题', '--body-file', str(self.body), '--repo', str(self.repo), '--branch', branch, *extra]

    def fake_run(self, behave):
        """进程里的假 subprocess.run：只拦 gh（交给 behave），别的照真跑。返回记录到的 (命令, 关键字)。"""
        calls, real = [], subprocess.run
        def run(cmd, **kw):
            if not (isinstance(cmd, list) and cmd[:1] == ['gh']): return real(cmd, **kw)
            calls.append((cmd, kw)); return behave(cmd, **kw)
        patcher = mock.patch.object(subprocess, 'run', run); patcher.start(); self.addCleanup(patcher.stop); return calls

    def fake_http(self, replies):
        """假 Codeup 接口：按顺序回 replies（{"error": 码} 或返回的 JSON），记下 (方法, 地址, 令牌, 正文)。"""
        calls = []
        def open_url(req, timeout=None):
            calls.append((req.get_method(), req.full_url, req.headers['X-yunxiao-token'], req.headers['Content-type'], json.loads(req.data) if req.data else None))
            step = replies.pop(0) if replies else {}
            if 'error' in step: raise urllib.error.HTTPError(req.full_url, step['error'], 'err', {}, io.BytesIO(step.get('bytes', '').encode()))
            data = json.dumps(step).encode()
            class R:
                def __enter__(s): return s
                def __exit__(s, *x): return False
                def read(s): return data
            return R()
        patcher = mock.patch.object(urllib.request, 'urlopen', open_url); patcher.start(); self.addCleanup(patcher.stop); return calls


class CreateMrViaPlatformTest(TasksCase):
    """tasks.py mr（tasks_finish.create_mr）经平台对象：gh 的参数顺序、目标分支、回执和报错文字，Codeup 的两次请求和草稿标记，
    token 文件的优先级，未知 host 的文字，都和迁移前逐字节相同。"""

    def setUp(self):
        super().setUp(); self.t = self.load()
        self.visibility('a/b', 'private')   # 可见性缓存里记着私有仓库：建合并请求不扫私人信息、不多问 gh，gh 的调用逐条和以前一样（公开仓库那一路见 MrPublicPostGuardTest）

    def test_github_runs_the_same_gh_create_draft_command(self):
        calls = self.gh_calls()
        self.assertEqual(self.t.create_mr(self.mr_args('--target', 'develop')), 'https://github.com/a/b/pull/12')
        self.assertEqual(calls(), [{'argv': ['pr', 'create', '--draft', '--head', 'bot/x-1', '--title', '标题', '--body', '说明正文\n', '--base', 'develop'],
                                    'cwd': os.path.realpath(self.repo)}])

    def test_github_without_target_sends_no_base_and_title_is_the_body_by_default(self):
        calls = self.gh_calls()
        self.assertEqual(self.t.create_mr(['--title', '只有标题', '--repo', str(self.repo), '--branch', 'bot/x-1']), 'https://github.com/a/b/pull/12')
        self.assertEqual([c['argv'] for c in calls()], [['pr', 'create', '--draft', '--head', 'bot/x-1', '--title', '只有标题', '--body', '只有标题']])

    def test_github_ssh_remote_and_failure_raise_the_same_text(self):
        self.origin('git@github.com:a/b.git')
        with mock.patch.dict(os.environ, {'FAKE_GH_MODE': 'fail'}):
            with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
            self.assertEqual(c.exception.code, 'gh: 没登录 (HTTP 401)')
            (self.root / 'gh.log').write_text('', encoding='utf-8')
            with mock.patch.dict(os.environ, {'FAKE_GH_MODE': 'fail-empty'}):
                with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
        self.assertEqual(c.exception.code, 3)   # 什么都没输出时退出码原样交出去

    def test_codeup_gets_the_repository_then_posts_a_draft_change_request(self):
        self.origin(CU_URL)
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}])
        calls = self.gh_calls()
        self.assertEqual(self.t.create_mr(self.mr_args('--target', 'develop')), '草稿合并请求 !7：bot/x-1 → develop\nhttps://codeup.example/mr/7')
        base = 'https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations'
        self.assertEqual(http, [('GET', base + '/org/repositories/org%2Fpath%2Frepo', 'tok-default', 'application/json', None),
                                ('POST', base + '/org/repositories/42/changeRequests', 'tok-default', 'application/json',
                                 {'title': '标题', 'description': '说明正文\n', 'sourceBranch': 'bot/x-1', 'targetBranch': 'develop',
                                  'sourceProjectId': 42, 'targetProjectId': 42, 'workInProgress': True})])
        self.assertEqual(calls(), [])   # Codeup 不起 gh

    def test_codeup_default_branch_fallbacks_and_failures(self):
        self.origin(CU_URL); self.assertEqual(self.t.platforms.caps('codeup').merge_request_create, True)   # 实例里有登记表
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7}])
        self.assertEqual(self.t.create_mr(['--title', '只有标题', '--repo', str(self.repo), '--branch', 'bot/x-1']), '草稿合并请求 !7：bot/x-1 → master\n')
        for replies, code in (([{'name': 'x'}], '查不到仓库'), ([{'id': 42}], '源分支和目标分支一样'),
                              ([{'error': 404, 'bytes': '{"errorMessage":"not found"}'}], 'Codeup 接口 404：{"errorMessage":"not found"}'),
                              ([{'id': 42}, {'error': 403, 'bytes': 'denied'}], 'Codeup 接口 403：denied')):
            with self.subTest(code=code):
                http = self.fake_http(list(replies))
                with self.assertRaises(SystemExit) as c:
                    self.t.create_mr(self.mr_args(*(['--target', 'bot/x-1'] if '一样' in code else [])))
                self.assertEqual(c.exception.code, code)
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7}])
        self.t.create_mr(['--title', '只有标题', '--repo', str(self.repo), '--branch', 'bot/x-1'])
        self.assertEqual(http[1][4]['description'], '只有标题')   # 没给正文时描述就是标题

    def test_codeup_project_token_wins_and_broken_project_secret_fails_closed(self):
        """项目配了 codeup_token：建 MR 的 OpenAPI 两次请求都用项目令牌；项目密钥文件坏了停住，以 mr.secrets_broken 报错，主机令牌文件 0 次打开。"""
        self.origin(CU_URL)
        proj = self.t.members.proj_of(self.t._me(), str(self.repo))
        self.t.psecrets.set_secret(self.t._me(), proj, "codeup_token", "tok-project")
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}])
        self.assertTrue(self.t.create_mr(self.mr_args()).startswith('草稿合并请求 !7'))
        self.assertEqual(sorted({row[2] for row in http}), ['tok-project'])
        path = Path(str(self.t.ROOT)) if hasattr(self.t, 'ROOT') else None
        sec = Path(self.inst) / 'state' / 'project-secrets' / proj / 'secrets.json'
        os.chmod(sec, 0o644)
        host_file = self.tok['tok-default']
        real_open = open
        def no_host(file, *a, **kw):
            if str(file) == str(host_file): raise AssertionError('项目密钥坏了却打开了主机令牌文件')
            return real_open(file, *a, **kw)
        with mock.patch('builtins.open', no_host), mock.patch('io.open', no_host):
            with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
        self.assertIn('建不了合并请求', str(c.exception.code))
        self.assertIn('0644', str(c.exception.code))

    def test_codeup_token_file_platforms_key_then_tasks_key_then_default(self):
        self.origin(CU_URL)
        for extra, want in ((None, 'tok-default'), ({'tasks': {'codeup_token': str(self.tok['tok-old'])}}, 'tok-old'),
                            ({'tasks': {'codeup_token': str(self.tok['tok-old'])}, 'platforms': {'codeup': {'token': str(self.tok['tok-new'])}}}, 'tok-new'),
                            ({'platforms': {'codeup': {'token': str(self.tok['tok-new'])}}}, 'tok-new')):
            with self.subTest(want=want):
                t = self.load(extra)
                http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7}])
                self.assertTrue(t.create_mr(self.mr_args()).startswith('草稿合并请求 !7'))
                self.assertEqual(sorted({row[2] for row in http}), [want])

    def test_unknown_host_and_unreadable_remote_keep_their_messages(self):
        for url, code in ((OTHER_URL, 'gitlab.com 还不支持自动建合并请求，把分支名告诉派活人'),
                          ('git@gitlab.com:a/b.git', 'gitlab.com 还不支持自动建合并请求，把分支名告诉派活人'),
                          ('/srv/git/x', '认不出远端地址'), ('file:///srv/git/x', '认不出远端地址'), ('ssh://git@github.com/a/b.git', '认不出远端地址')):
            with self.subTest(url=url):
                self.origin(url); calls = self.gh_calls()
                with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
                self.assertEqual(c.exception.code, code); self.assertEqual(calls(), [])

    def test_addresses_with_user_token_are_accepted_and_never_echo_the_token(self):
        """带 user:token@ 的地址照建：GitHub、Codeup 都建合并请求；报错和输出里只有 host、分支和平台回的地址，
        不带 user:token@，也不带令牌。未知 host 的报错写真实的 host，不是用户名。"""
        token, texts = 'token-123', []
        def gh(out='', err='', rc=0): return lambda cmd, **kw: types.SimpleNamespace(returncode=rc, stdout=out, stderr=err)
        def never(cmd, **kw): raise AssertionError('未知 host 不该起 gh：' + repr(cmd))
        self.origin(f'https://user:{token}@github.com/a/b.git'); calls = self.fake_run(gh('https://github.com/a/b/pull/12'))
        texts.append(self.t.create_mr(self.mr_args())); self.assertEqual(texts[-1], 'https://github.com/a/b/pull/12')
        self.assertEqual(calls[0][0][:3], ['gh', 'pr', 'create']); self.assertEqual(calls[0][0][calls[0][0].index('--head') + 1], 'bot/x-1')
        self.fake_run(gh('', 'gh: 没登录 (HTTP 401)', 1))
        with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
        texts.append(c.exception.code); self.assertEqual(c.exception.code, 'gh: 没登录 (HTTP 401)')
        self.origin(f'https://user:{token}@codeup.aliyun.com/org/path/repo.git')
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}])
        texts.append(self.t.create_mr(self.mr_args())); self.assertEqual(texts[-1], '草稿合并请求 !7：bot/x-1 → master\nhttps://codeup.example/mr/7')
        base = 'https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations'   # 接口地址由仓库路径拼出来，用户名和令牌不进去
        self.assertEqual([row[1] for row in http], [base + '/org/repositories/org%2Fpath%2Frepo', base + '/org/repositories/42/changeRequests'])
        self.fake_http([{'error': 404, 'bytes': 'not found'}])
        with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
        texts.append(c.exception.code); self.assertEqual(c.exception.code, 'Codeup 接口 404：not found')
        self.origin(f'https://user:{token}@git.example.com:8443/a/b.git'); calls = self.fake_run(never)
        with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr_args())
        texts.append(c.exception.code)
        self.assertEqual(c.exception.code, 'git.example.com 还不支持自动建合并请求，把分支名告诉派活人')
        for text in texts: self.assertNotIn(token, text); self.assertNotIn('user:', text)

    def test_command_line_script_imports_the_registry_through_the_instance_link(self):
        """真的起 python3 tasks.py mr：脚本方式运行时 platforms 从实例顶层的软链导入，gh 照旧按 PATH 上的假货起。"""
        calls = self.gh_calls()
        r = subprocess.run([sys.executable, str(self.inst / 'tasks.py'), 'mr', '--title', '标题', '--body', '说明正文', '--repo', str(self.repo), '--branch', 'bot/x-1'],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'https://github.com/a/b/pull/12\n', ''), r.stderr)
        self.assertEqual([c['argv'] for c in calls()], [['pr', 'create', '--draft', '--head', 'bot/x-1', '--title', '标题', '--body', '说明正文']])


class MergedWhyViaPlatformTest(TasksCase):
    """tasks.merged_why 经平台对象：GitHub 只在合并请求的头等于分支 tip 时认定平台已合并；平台答不了时退回提交记录和内容比较；
    Codeup、没登记的 host 不添网络查询。行为和迁移前相同。"""
    NOT_MERGED = '的分支 bot/x-1 还没合进 main（查过合并请求、提交记录和内容）'
    STALE = '的合并请求合进去以后，分支上又有新提交'

    def setUp(self):
        super().setUp(); self.t = self.load()
        self.tip = subprocess.run([self.real_git, '-C', str(self.repo), 'rev-parse', 'refs/heads/bot/x-1'], capture_output=True, text=True).stdout.strip()

    def merged(self, branch='bot/x-1'):
        return self.t.merged_why({'id': 't1', 'repo': str(self.repo), 'branch': branch, 'target': ''})

    @staticmethod
    def answered(out, rc=0):
        return lambda cmd, **kw: types.SimpleNamespace(returncode=rc, stdout=out, stderr='')

    def test_github_merged_only_when_a_merge_request_head_is_the_branch_tip(self):
        calls = self.fake_run(self.answered(json.dumps([{'number': 1, 'headRefOid': self.tip}])))
        self.assertEqual(self.merged(), '')
        self.assertEqual(calls, [(GH_LIST, {'capture_output': True, 'text': True, 'cwd': os.path.realpath(self.repo), 'timeout': 60})])
        calls = self.fake_run(self.answered(json.dumps([{'number': 1, 'headRefOid': 'deadbeef'}])))
        self.assertEqual(self.merged(), self.STALE); self.assertEqual(len(calls), 1)

    def test_github_without_merge_requests_falls_back_to_git(self):
        stale = json.dumps([{'number': 1, 'headRefOid': 'deadbeef'}])
        for out, rc, want in (('[]', 0, self.NOT_MERGED), (stale, 0, self.STALE), (stale, 1, self.NOT_MERGED), ('{oops', 0, self.NOT_MERGED),
                              ('{"number": 1}', 0, self.NOT_MERGED), ('["x"]', 0, self.NOT_MERGED)):
            with self.subTest(out=out, rc=rc):
                calls = self.fake_run(self.answered(out, rc=rc))
                self.assertEqual(self.merged(), want)
                # 平台没认定已合并（或答不了）的，照旧看提交记录和内容：bot/gone 是 main 的祖先，算合了
                self.assertEqual(self.merged('bot/gone'), '' if want == self.NOT_MERGED else self.STALE)
                self.assertEqual(len(calls), 2)
        for error in (OSError('gh 起不来'), subprocess.TimeoutExpired(GH_LIST, 60)):
            with self.subTest(error=type(error).__name__):
                def dead(cmd, **kw): raise error
                self.fake_run(dead)
                self.assertEqual(self.merged(), self.NOT_MERGED); self.assertEqual(self.merged('bot/gone'), '')

    def test_github_merge_request_output_survives_a_real_process(self):
        """走真进程：PATH 上的假 gh 回一份头等于 tip 的清单，认定已合并，不再往下比较。"""
        os.environ['FAKE_GH_JSON'] = json.dumps([{'number': 1, 'headRefOid': self.tip}])
        (self.repo / 'unrelated-change').write_text('让提交记录和内容都对不上\n'); self.git_in('add', 'unrelated-change'); self.git_in('commit', '-q', '-m', 'c3')
        self.assertNotEqual(self.tip, '')   # tip 仍是 rev-parse 时的 bot/x-1：下面对比的是内容合并前的判定，故先确认 tip 不是当前提交
        self.assertEqual(self.merged('bot/x-1'), '')
        os.environ['FAKE_GH_JSON'] = '[]'; self.assertNotEqual(self.merged('bot/x-1'), '')

    def test_platforms_that_cannot_answer_add_no_network_query(self):
        """Codeup 没声明能查合并状态、没登记的 host 没有平台：不起 gh、不发请求，直接看提交记录和内容。"""
        real, seen = subprocess.run, []
        def only_git(cmd, **kw):
            if isinstance(cmd, list) and cmd[:1] == ['gh']: seen.append(cmd); raise AssertionError('不该起 gh：' + repr(cmd))
            return real(cmd, **kw)
        def never_http(req, timeout=None): raise AssertionError('不该发请求：' + req.full_url)
        for url in (CU_URL, OTHER_URL, 'https://my-github.com/a/b.git'):
            with self.subTest(url=url):
                self.origin(url)
                with mock.patch.object(subprocess, 'run', only_git), mock.patch.object(urllib.request, 'urlopen', never_http):
                    self.assertEqual(self.merged(), self.NOT_MERGED); self.assertEqual(self.merged('bot/gone'), '')
        self.assertEqual(seen, [])
        self.assertEqual(self.t.platforms.caps('codeup').merge_request_status, False)

    def test_local_bare_mirror_under_a_github_com_directory_asks_github(self):
        """远端是本地裸仓库 …/github.com/<owner>/<repo>.git（不联网的 GitHub 替身，tests/test_ops_cmds_b 的老夹具就是这个形状）：
        照旧问 gh，合并请求合进去以后分支上又有新提交的说“又有新提交”，不删；目录名只是带着 github 字样的不问。"""
        mirror = self.root / 'mirror' / 'github.com' / 'acme' / 'origin.git'
        mirror.parent.mkdir(parents=True); self.git('init', '-q', '--bare', str(mirror), repo=None)
        self.git_in('remote', 'set-url', 'origin', str(mirror))
        for branch in ('main', 'bot/x-1', 'bot/gone'): self.git_in('push', '-q', 'origin', branch)
        self.origin(str(mirror)); calls = self.fake_run(self.answered(json.dumps([{'number': 1, 'headRefOid': 'deadbeef'}])))
        self.assertEqual(self.merged(), self.STALE); self.assertEqual([c[0] for c in calls], [GH_LIST])
        calls = self.fake_run(self.answered('[]'))
        self.assertEqual(self.merged(), self.NOT_MERGED); self.assertEqual(self.merged('bot/gone'), ''); self.assertEqual(len(calls), 2)
        self.origin(str(self.root / 'mirror' / 'my-github.com' / 'acme' / 'origin.git')); calls = self.fake_run(self.answered('[]'))
        self.assertEqual(self.merged(), self.NOT_MERGED); self.assertEqual(calls, [])


class RegistryInInstanceTest(TasksCase):
    """实例里装没装登记表：装了，任务沙箱也看得到它（INST_KEEP）；没装（老实例），哪个 host 都算不支持，查合并状态不添网络查询。"""

    def test_sandbox_whitelist_keeps_the_registry(self):
        """任务沙箱里的 tasks.py mr 也要导入登记表：INST_KEEP 里有 platforms，_inst_files() 把实例里那一份算进去。"""
        t = self.load()
        self.assertIn('platforms', t.INST_KEEP)
        self.assertIn(str(self.inst / 'platforms'), t._inst_files())

    def test_instance_without_the_registry_treats_every_host_as_unsupported(self):
        os.unlink(self.inst / 'platforms'); t = self.load(); calls = self.gh_calls()
        self.assertIsNone(t.platforms)
        with self.assertRaises(SystemExit) as c: t.create_mr(self.mr_args())
        self.assertEqual(c.exception.code, 'github.com 还不支持自动建合并请求，把分支名告诉派活人')
        why = t.merged_why({'id': 't1', 'repo': str(self.repo), 'branch': 'bot/x-1', 'target': ''})
        self.assertEqual(why, '的分支 bot/x-1 还没合进 main（查过合并请求、提交记录和内容）')
        self.assertEqual(calls(), [])


class MrPublicPostGuardTest(TasksCase):
    """tasks.py mr 往公开仓库建合并请求之前也扫实例的私人信息（git_guard 只看 git、gh 的命令，成员平时用的这一条它看不到）：
    标题（连源分支、目标分支名）和正文里有主人真名、同事和群的名字、飞书 ID、私人路径就不建，说清哪一类、在哪一处、怎么改，不回显原话；
    判法和词表跟钩子共用一份（wfpath.post_private_hits）。只拦公开仓库：可见性看服务缓存，查不到按公开算；
    云效没有可见性的概念（企业内的仓库），不扫。名字、ID 全是编的，照 test_public_post_guard 的办法拼出来写，免得被仓库的实例数据扫描扫到。"""

    OWNER, COLLEAGUE, GROUP = '沈六七', '尹二九', '土星排期群'
    CLEAN = '构建在 Linux 上失败：见 #12，请主人看一下。\n\n```\nmake test\n```\n\n日志在 <家目录>/notes/build.log，发信人 <ID>。'
    FEISHU, GROUP_ID = 'ou' + '_8f2c1b4d6e90a7c1', 'oc' + '_1a2b3c4d5e6f7a8b'
    PRIVATE_LOG = '/home' + '/ubuntu/work/notes/build.log'
    HITS = [('主人真名', OWNER), ('同事真名', COLLEAGUE), ('群名', GROUP), ('飞书 ID', FEISHU), ('群 ID', GROUP_ID),
            ('私人路径', PRIVATE_LOG), ('私人路径', '~/notes/build.log')]
    CREATED = 'https://github.com/a/b/pull/12'

    def setUp(self):
        super().setUp(); self.t = self.load({'owner_name': self.OWNER}); self.names()

    def names(self):
        """服务记下的同事、群的名字（发帖护栏和这里读同一份）；“主人”和单字不算私人名字。"""
        state = self.inst / 'state'; state.mkdir(exist_ok=True)
        (state / 'private-names.json').write_text(json.dumps({'people': [self.COLLEAGUE, '主人', 'a'], 'groups': [self.GROUP]}, ensure_ascii=False), encoding='utf-8')
    def mr(self, *extra, branch='bot/x-1', title='构建失败', body=None):
        return ['--title', title, '--body', body if body is not None else self.CLEAN, '--repo', str(self.repo), '--branch', branch, *extra]
    def dirty(self, kind):
        """一处带私人信息的参数（kind 说在哪一处）。"""
        if kind == '标题': return self.mr(title=self.CLEAN + ' 由 ' + self.OWNER)
        if kind == '正文': return self.mr(body=self.CLEAN + '\n\n' + self.COLLEAGUE + '\n')
        if kind == '分支名': return self.mr(branch='bot/x-' + self.GROUP)
        return self.mr()
    def refused(self, t, argv, owner=False):
        """create_mr 拦下了：返回拒绝的文字；平台的 create_mr 不许被调用。"""
        with mock.patch.object(t.platforms.get('github'), 'create_mr') as create:
            with self.assertRaises(SystemExit) as c: t.create_mr(argv, owner=owner)
            create.assert_not_called()
        self.assertIsInstance(c.exception.code, str, c.exception.code)
        return c.exception.code
    def secrets(self): return (self.OWNER, self.COLLEAGUE, self.GROUP, self.FEISHU, self.GROUP_ID, self.PRIVATE_LOG, '/home' + '/ubuntu')
    def refs(self):
        """本地仓库和远端裸仓库的全部引用、工作区状态：拦下以后分支和已推的代码一处都不该动。"""
        g = lambda *a: subprocess.run([self.real_git, '-C', *[str(x) for x in a]], check=True, capture_output=True, text=True).stdout
        return g(self.repo, 'for-each-ref'), g(self.root / 'origin.git', 'for-each-ref'), g(self.repo, 'status', '--porcelain')
    def hook(self, command):
        """护栏钩子判一条命令（同一个实例的配置和名字文件）：gh 那条路的判法。"""
        env = dict(os.environ, FCB_CONFIG=str(self.inst / 'config.json'), FCB_OWNER='1', PYTHONDONTWRITEBYTECODE='1')
        r = subprocess.run([sys.executable, str(APP / 'hooks' / 'git_guard.py')], input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(self.repo)}),
                           capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=30)
        return r.returncode, r.stderr

    def test_public_blocks_private_internal_and_codeup_do_not_and_unknown_counts_as_public(self):
        """公开仓库：标题、正文、分支名里有私人信息都不建，都不命中照建。私有、企业内部仓库照旧，也不多问 gh。
        缓存里没有这个仓库：建之前问一次 gh，问不到按公开算。云效没有可见性的概念，不扫。"""
        for vis, blocked in (('PUBLIC', True), ('private', False), ('internal', False), (None, True)):
            self.visibility('a/b', vis)
            asked = [['repo', 'view']] if vis is None else []
            for kind in ('标题', '正文', '分支名', '都不命中'):
                with self.subTest(vis=vis, kind=kind):
                    calls = self.gh_calls()
                    if blocked and kind != '都不命中':
                        why = self.refused(self.t, self.dirty(kind))
                        self.assertIn('公开仓库的合并请求没建', why)
                        for s in self.secrets(): self.assertNotIn(s, why)
                        self.assertEqual([c['argv'][:2] for c in calls()], asked, '只问了可见性，没建')
                    else:
                        self.assertEqual(self.t.create_mr(self.dirty(kind)), self.CREATED)
                        self.assertEqual([c['argv'][:2] for c in calls()], asked + [['pr', 'create']])
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}]); self.origin(CU_URL); calls = self.gh_calls()
        argv = self.mr(branch='bot/x-' + self.GROUP, title=self.CLEAN + ' 由 ' + self.OWNER,
                       body=self.CLEAN + '\n\n报告人 ' + self.COLLEAGUE + ' ' + self.FEISHU + ' ' + self.PRIVATE_LOG)
        self.assertTrue(self.t.create_mr(argv).startswith('草稿合并请求 !7'))
        self.assertEqual([row[0] for row in http], ['GET', 'POST'], '云效照旧：两次接口请求，不扫、不问可见性'); self.assertEqual(calls(), [])

    def test_every_kind_is_refused_wherever_it_is_without_echoing_and_leaves_the_branch_alone(self):
        """七类私人信息，在标题、正文（--body、--body-file）、源分支名、目标分支名里各拦一次：说清哪一类、在哪一处、怎么改，不回显原话；
        平台没被叫去建，本地和远端的引用、工作区一处没动。"""
        self.visibility('a/b', 'PUBLIC'); before = self.refs()
        for what, secret in self.HITS:
            self.body.write_text(secret + '\n' + self.CLEAN, encoding='utf-8')
            from_file = self.mr(); from_file[2:4] = ['--body-file', str(self.body)]
            for place, argv, said in (
                ('标题', self.mr(title=self.CLEAN + ' 由 ' + secret), '标题里有' + what),
                ('正文 --body', self.mr(body=self.CLEAN + '\n\n' + secret + '\n'), '正文第 9 行里有' + what),
                ('正文 --body-file', from_file, '正文第 1 行里有' + what),
                ('源分支名', self.mr(branch='bot/x/' + secret), '源分支名里有' + what),
                ('目标分支名', self.mr('--target', 'release/' + secret), '目标分支名里有' + what)):
                with self.subTest(what=what, place=place):
                    calls = self.gh_calls()
                    why = self.refused(self.t, argv)
                    self.assertIn(said, why); self.assertIn('主人写“主人”，同事写“同事”', why); self.assertIn('改完重跑这条命令就能建', why)
                    for s in self.secrets(): self.assertNotIn(s, why, '拒绝的话不回显原话')
                    self.assertNotIn('pr', [c['argv'][0] for c in calls()]); self.assertEqual(self.refs(), before, '分支和已推的代码没动')

    def test_owner_private_chat_path_is_checked_too_and_clean_still_creates(self):
        """主人私聊让主控建（服务按主人身份执行，不限 bot/ 分支）也走这一道：带私人信息不建，干净的照旧建。公开仓库里干净的标题正文照建，
        --body、--body-file 两种写法都行，中文、代码块、<家目录>/x 这类示例写法照旧放（~ 开头的按现有规矩算私人路径）。"""
        self.visibility('a/b', 'PUBLIC')
        self.assertEqual(self.t.create_mr(self.mr(title='整理登录', branch='feature/login'), owner=True), self.CREATED)
        why = self.refused(self.t, self.mr(title=self.CLEAN + ' 由 ' + self.OWNER, branch='feature/login'), owner=True)
        self.assertIn('标题里有主人真名', why); self.assertNotIn(self.OWNER, why)
        with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr(branch='feature/login'))
        self.assertIn('bot/', str(c.exception.code), '命令行来的照旧先卡 bot/ 分支，走不到这一道')
        self.body.write_text(self.CLEAN, encoding='utf-8')
        for form in ('--body', '--body-file'):
            with self.subTest(form=form):
                argv = self.mr(title='修好构建'); argv[2:4] = [form, self.CLEAN if form == '--body' else str(self.body)]
                calls = self.gh_calls()
                self.assertEqual(self.t.create_mr(argv), self.CREATED)
                self.assertEqual(calls()[0]['argv'][calls()[0]['argv'].index('--title') + 1], '修好构建')

    def test_refusal_lists_every_place_and_how_to_fix(self):
        self.visibility('a/b', 'PUBLIC')
        body = '报告人 ' + self.COLLEAGUE + '\n干净的一行\n报告人 ' + self.COLLEAGUE + '\n' + self.FEISHU + '\n'
        why = self.refused(self.t, self.mr(body=body, title=self.CLEAN + ' 由 ' + self.OWNER, branch='bot/x-' + self.GROUP, *['--target', 'release/' + self.PRIVATE_LOG]))
        for said in ('标题里有主人真名', '源分支名里有群名', '目标分支名里有私人路径', '正文第 1、3 行里都有同事真名', '正文第 4 行里有飞书 ID',
                     '主人写“主人”，同事写“同事”，群写“一个群”，ID 和私人路径不要带。', '改完重跑这条命令就能建，分支和已推的代码没动。'):
            self.assertIn(said, why)
        for s in self.secrets(): self.assertNotIn(s, why)

    def test_hook_and_command_line_judge_the_same_text_the_same_way(self):
        """同一份文字，钩子（gh 那条路）和 tasks.py mr 判得一样：判法和词表是同一份函数。"""
        self.visibility('a/b', 'PUBLIC'); calls = self.gh_calls()
        for text in ('构建失败，见 #12。', '主人让同事在“一个群”里说的：见 #12。'):
            self.assertEqual(self.hook("gh issue create -R a/b --title t --body '" + text + "'")[0], 0)
            self.assertEqual(self.t.create_mr(self.mr(title=text, body=text)), self.CREATED)
        self.assertEqual([c['argv'][:2] for c in calls()], [['pr', 'create']] * 2)
        for what, secret in self.HITS:
            with self.subTest(what=what):
                text = '构建失败，见 #12。 ' + secret
                rc, err = self.hook("gh issue create -R a/b --title t --body '" + text + "'")
                self.assertEqual((rc, what in err, secret in err), (2, True, False), err)
                why = self.refused(self.t, self.mr(title=text, body=text))
                self.assertEqual(what in why, True, why)

    def test_unknown_visibility_asks_gh_once_and_takes_its_answer(self):
        """缓存里没有这个仓库：建之前问一次 gh repo view。答不出（没装、没登录、仓库不在）按公开算，缓存不写；答得出私有就按私有不扫，记进缓存。"""
        self.visibility('a/b', None); calls = self.gh_calls()
        why = self.refused(self.t, self.dirty('标题'))
        self.assertIn('标题里有主人真名', why); self.assertEqual([c['argv'] for c in calls()], [['repo', 'view', 'a/b', '--json', 'visibility']])
        self.assertFalse((self.inst / 'state' / 'gh-visibility.json').exists(), '答不出不写缓存')
        gh = self.bin / 'gh'
        gh.write_text('#!' + sys.executable + '\nimport json, os, sys\nopen(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8").write(json.dumps({"argv": sys.argv[1:]}) + "\\n")\n'
                      'print(json.dumps({"visibility": "PRIVATE"}) if sys.argv[1:3] == ["repo", "view"] else "https://github.com/a/b/pull/12")\n', encoding='utf-8'); gh.chmod(0o755)
        calls = self.gh_calls()
        self.assertEqual(self.t.create_mr(self.dirty('标题')), self.CREATED, 'gh 答得出私有：不扫，照建')
        self.assertEqual([c['argv'][:2] for c in calls()], [['repo', 'view'], ['pr', 'create']])
        self.assertEqual(json.loads((self.inst / 'state' / 'gh-visibility.json').read_text(encoding='utf-8'))['a/b']['visibility'], 'private')
        calls = self.gh_calls()
        self.assertEqual(self.t.create_mr(self.dirty('标题')), self.CREATED); self.assertEqual([c['argv'][:2] for c in calls()], [['pr', 'create']], '缓存里有了：不再问')

    def test_unreadable_names_file_blocks_a_public_repo_and_is_not_read_for_a_private_one(self):
        """名字文件坏了：公开仓库判不了，按没建成拦下、说清是哪个文件；私有仓库不扫，读不读无所谓。"""
        (self.inst / 'state' / 'private-names.json').write_text('not json', encoding='utf-8')
        self.visibility('a/b', 'PUBLIC')
        why = self.refused(self.t, self.dirty('标题'))
        for said in ('公开仓库的合并请求没建', 'state/private-names.json', '请主人看一下这个文件'): self.assertIn(said, why)
        for s in self.secrets(): self.assertNotIn(s, why)
        self.visibility('a/b', 'private')
        self.assertEqual(self.t.create_mr(self.dirty('标题')), self.CREATED)

    def test_english_instance_gets_the_english_refusal(self):
        """英文实例的拒绝话是英文：哪一类、在哪一行、怎么改。"""
        app = Path(platforms.__file__).resolve().parents[1]
        self.inst = self.root / 'inst-en'; self.inst.mkdir()   # 另摆一个实例目录：tr.py 按目录记语言，头一份已经按中文读过了
        for f in app.glob('*.py'): shutil.copy(f, self.inst / f.name)
        for d in ('platforms', 'texts'): os.symlink(app / d, self.inst / d)
        t = self.load({'owner_name': self.OWNER, 'language': 'en'})
        (self.inst / 'state').mkdir(); (self.inst / 'state' / 'private-names.json').write_text(json.dumps({'people': [self.COLLEAGUE]}, ensure_ascii=False), encoding='utf-8')
        self.visibility('a/b', 'PUBLIC')
        why = self.refused(t, self.mr(body='\n'.join(self.CLEAN.splitlines()[2:]) + '\n\n' + self.COLLEAGUE + '\n', title=self.CLEAN + ' by ' + self.OWNER))
        for said in ('The merge request was not created', "the title has the owner's real name", "line 7 of the body has a colleague's real name",
                     'Write "Owner" for the owner', 'leave out IDs and private paths', 'Fix it and rerun this command'): self.assertIn(said, why)
        self.assertNotRegex(why, '[\u4e00-\u9fff]', why)
        for s in self.secrets(): self.assertNotIn(s, why)

    SWAP = {'主人真名': '主人', '同事真名': '同事', '群名': '一个群', '飞书 ID': '<ID>', '群 ID': '<ID>', '私人路径': '<家目录>'}   # auto 换上去的通用写法

    def auto(self, argv):
        """服务替成员自动建：create_mr(auto=True)。建成了返回 (回执, gh 实际收到的 --title、--body)。"""
        calls = self.gh_calls(); text = self.t.create_mr(argv, auto=True)
        return text, {x: c['argv'][i + 1] for c in calls() for i, x in enumerate(c['argv']) if x in ('--title', '--body')}

    def test_private_hits_next_to_chinese(self):
        """汉字紧挨着 ID、路径都要认出来，换完后面的汉字一个不少；斜杠隔开的普通词、示例写法不误伤。"""
        self.t = self.load({'owner_name': '沈六七'}); wf = self.t.wfpath
        uid, gid, home = 'ou' + '_8f2c1b4d', 'oc' + '_8f2c1b4d', '/ho' + 'me/'
        for src, want in ((f'负责人是{uid}已处理', '负责人是<ID>已处理'), (f'群{gid}，完', '群<ID>，完'), (f'沈六七{uid}好', '主人<ID>好'),
                          (f'在{home}bob/x看', '在<家目录>/x看'), (f'从{home}bob和{home}al/z', '从<家目录>/和<家目录>/z'), ('见~/a', '见<家目录>/a')):
            self.assertEqual(wf.post_private_clean(src, {'owner_name': '沈六七'}, {}), want, src)
        for ok in ('主人/同事/主控', '首页/组件', 'you_have_many', '<家目录>/x', 'https://e.com' + home + 'bob', 'a' + gid):
            self.assertEqual(list(wf.post_private_hits(ok, {'owner_name': '沈六七'}, {})), [], ok)

    def test_home_path_replacement_drops_user_name(self):
        """/home/<用户名> 换掉时用户名一起走，后面不带斜杠、紧跟中文或句号也一样；换完再扫一处不剩；网址里的 /home/ 不动。"""
        w = self.load({'language': 'zh'}).wfpath; h, u = '/home' + '/', '/Users' + '/'
        for text, want in ((h + 'bob/x/y', '<家目录>/x/y'), (h + 'bob', '<家目录>/'), ('见 ' + h + 'bob。', '见 <家目录>/。'), (h + 'bob上的', '<家目录>/上的'),
                           (u + 'a.b/c', '<家目录>/c'), (h + 'a/ 和 ' + h + 'b/z', '<家目录>/ 和 <家目录>/z'), ('https://e.com/home/bob/x',) * 2):
            with self.subTest(text=text):
                got = w.post_private_clean(text, {}, {}); self.assertEqual(got, want); self.assertEqual(list(w.post_private_hits(got, {}, {})), [])

    def test_auto_path_replaces_each_kind_then_creates_and_leaves_private_repos_alone(self):
        """服务替成员自动建（agent_publish、云端收尾都走 create_mr(auto=True)）：公开仓库里标题或正文命中，按类别换成通用写法再建，回执说明换过哪几类；
        私有仓库照原文建，不换也不提。七类各来一次；换过的那份才是发到平台的，里面一处原话都不剩。"""
        clean = '结论：PASS\n\n改动说明。'
        for vis, swap in (('PUBLIC', True), ('private', False)):
            self.visibility('a/b', vis)
            for what, secret in self.HITS:
                with self.subTest(vis=vis, what=what):
                    title = '构建失败' + (' 由 ' + self.OWNER if what == '主人真名' else '')
                    body = clean + '\n\n报告人 ' + secret + '：见上。'
                    text, sent = self.auto(self.mr(title=title, body=body))
                    want = {'--title': title, '--body': body}
                    if swap:
                        want = {'--title': title.replace(self.OWNER, '主人'), '--body': clean + '\n\n报告人 ' + (self.SWAP[what] + secret[len('/home' + '/ubuntu'):] if secret.startswith('/home') else self.SWAP[what] + secret[1:] if secret.startswith('~') else self.SWAP[what]) + '：见上。'}
                        self.assertIn('标题或正文里的私人信息（' + what + '）已换成通用写法。', text)
                    self.assertEqual(sent, want)
                    self.assertTrue(text.startswith(self.CREATED), text)
                    if swap:
                        for s in self.secrets(): self.assertNotIn(s, text + sent['--title'] + sent['--body'])
                    self.assertEqual('已换成通用写法' in text, swap)

    def test_auto_path_replaced_text_reads_as_sentences(self):
        """标题、正文里七类一起来：换完读得通（主人、同事、一个群、<ID>、<家目录>/后面的相对路径留着），回执一句列全换过的类别。"""
        self.visibility('a/b', 'PUBLIC')
        body = ('结论：PASS\n\n' + self.OWNER + ' 让 ' + self.COLLEAGUE + ' 在“' + self.GROUP + '”里说的（' + self.FEISHU + '、' + self.GROUP_ID + '），日志在 '
                + self.PRIVATE_LOG + ' 和 ~/notes/build.log。\n')
        text, sent = self.auto(self.mr(title='由 ' + self.OWNER + ' 修', body=body))
        self.assertEqual(sent['--title'], '由 主人 修')
        self.assertEqual(sent['--body'], '结论：PASS\n\n主人 让 同事 在“一个群”里说的（<ID>、<ID>），日志在 <家目录>/work/notes/build.log 和 <家目录>/notes/build.log。\n')   # 换的是判法给出的那一截：测试里 HOME 是临时目录，/home 加用户名的路径只换到 /home，用户名当相对路径留着
        self.assertIn('标题或正文里的私人信息（主人真名、飞书 ID、群 ID、私人路径、同事真名、群名）已换成通用写法。', text)   # 先标题后正文，各按判法的先后：ID、路径、名字
        clean = '结论：PASS\n\n' + self.CLEAN
        self.assertEqual(self.auto(self.mr(title='构建失败', body=clean)), (self.CREATED, {'--title': '构建失败', '--body': clean}))   # 不命中的照旧，回执不提换过

    def test_auto_path_still_refuses_a_branch_name_and_whatever_is_left_after_replacing(self):
        """分支名改不了：auto 也照拦，原因整句在、不回显原话，平台没被叫去建。换完再扫还有（名字文件里就有“一个群”这条群名，换上去的又是一条）：不建。"""
        self.visibility('a/b', 'PUBLIC')
        with mock.patch.object(self.t.platforms.get('github'), 'create_mr') as create:
            with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr(branch='bot/x-' + self.GROUP, body='报告人 ' + self.COLLEAGUE), auto=True)
            why = c.exception.code
            self.assertIn('源分支名里有群名', why); self.assertIn('改完重跑这条命令就能建，分支和已推的代码没动。', why); self.assertNotIn(self.GROUP, why); self.assertNotIn(self.COLLEAGUE, why)
            names = self.inst / 'state' / 'private-names.json'
            names.write_text(json.dumps({'people': [self.COLLEAGUE], 'groups': [self.GROUP, '一个群']}, ensure_ascii=False), encoding='utf-8')
            with self.assertRaises(SystemExit) as c: self.t.create_mr(self.mr(body=self.CLEAN + '\n\n' + self.GROUP + '\n'), auto=True)
            self.assertIn('正文第 9 行里有群名', c.exception.code); self.assertNotIn(self.GROUP, c.exception.code)
            create.assert_not_called()

    def test_inside_a_sandbox_the_service_scans_because_the_names_cannot_be_seen(self):
        """带沙箱的成员在箱里跑 tasks.py mr：state 被 tmpfs 盖掉、config.json 进箱的是副本（没有 owner_name），名字文件“不在”其实是看不见。
        这时不按“没有名字”放过：写一条 mr_scan 进本任务的发件箱，服务在箱外扫——回执里有原因就拦、没等到回执也拦（说清是服务没回话）；
        回执干净才建。箱外真没有名字文件的新实例照旧按没有。"""
        (self.inst / 'state' / 'private-names.json').unlink(); self.visibility('a/b', 'PUBLIC')
        self.assertEqual(self.t.create_mr(self.mr(body='报告人 ' + self.COLLEAGUE)), self.CREATED, '箱外、文件真不在：按没有名字')
        argv = self.mr(title='构建失败', body='报告人 ' + self.COLLEAGUE)
        why = '公开仓库的合并请求没建：标题、分支名和正文里不许带实例的私人信息（正文第 1 行里有同事真名）。'
        for answer, said in (({'ok': True, 'msg': why}, why), (None, '等了 30 秒没等到回执'), ({'ok': False, 'msg': '服务办这条时出错：x'}, '服务办这条时出错：x')):
            with self.subTest(answer=answer):
                with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'request', return_value=answer) as ask:
                    got = self.refused(self.t, argv)
                self.assertIn(said, got)
                if answer and answer.get('msg') == why: self.assertEqual(got, why, '服务的回执原样当拦下的原因')
                else: self.assertIn('请服务扫标题和正文时服务没回话', got)
                self.assertEqual(ask.call_count, 1); self.assertEqual(ask.call_args.args[0], self.t.tdir(7))
                req = ask.call_args.args[1]
                self.assertEqual((req['op'], req['branch'], req['title'], req['body']), ('mr_scan', 'bot/x-1', '构建失败', '报告人 ' + self.COLLEAGUE))
                for s in self.secrets(): self.assertNotIn(s, got)
        with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'request', return_value={'ok': True, 'msg': ''}):
            self.assertEqual(self.t.create_mr(argv), self.CREATED)

    def test_big_github_body_goes_by_stdin_and_oversize_body_is_refused_before_gh(self):
        """正文超过 BODY_ARG_MAX 字节：gh 的参数从 --body 换成 --body-file -，正文从标准输入给，一字不差；小正文照旧 --body、不起标准输入。
        GitHub 正文上限 65536 个字符：过了建之前就拒（说清现在多少字、上限多少、删短再跑），不起 gh；正好 65536 建成。云效没有上限的依据，不拦。"""
        self.visibility('a/b', 'private')   # 私有仓库：不扫，正文原样给 gh
        big = '中文日志行\n' * 10900   # 6.5 万字、174KB：在 GitHub 正文上限以内，超过一个参数能放的 128KB
        calls = self.fake_run(lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout='https://github.com/a/b/pull/12\n', stderr=''))
        self.assertEqual(self.t.create_mr(self.mr(body=big)), self.CREATED)
        cmd, kw = calls[-1]
        self.assertEqual(cmd[cmd.index('--body-file'):], ['--body-file', '-']); self.assertNotIn('--body', cmd)
        self.assertEqual((kw['input'], kw['encoding']), (big, 'utf-8'))
        f = self.root / 'big.md'; f.write_text(big, encoding='utf-8')
        self.assertEqual(self.t.create_mr(['--title', '标题', '--body-file', str(f), '--repo', str(self.repo), '--branch', 'bot/x-1']), self.CREATED)
        self.assertEqual((calls[-1][0][-2:], calls[-1][1]['input']), (['--body-file', '-'], big))
        self.t.create_mr(self.mr(body='短正文\n')); cmd, kw = calls[-1]
        self.assertEqual(cmd[cmd.index('--body'):], ['--body', '短正文\n']); self.assertNotIn('input', kw); self.assertNotIn('--body-file', cmd)
        exact = '字' * 65536   # 正好是上限：建成
        self.assertEqual(self.t.create_mr(self.mr(body=exact)), self.CREATED); self.assertEqual(calls[-1][1]['input'], exact)
        n = len(calls); why = self.refused(self.t, self.mr(body=exact + 'x'))   # 多一个字符：建之前就拒
        self.assertIn('最多 65536 个字符，现在有 65537 个', why); self.assertIn('删短再跑', why); self.assertEqual(len(calls), n)
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}]); self.origin(CU_URL)
        self.assertTrue(self.t.create_mr(self.mr(branch='bot/x', body='字' * 70000)).startswith('草稿合并请求 !7'))
        self.assertEqual(http[-1][4]['description'], '字' * 70000)   # 云效照旧经接口建，不按 GitHub 的上限拦

    def test_agent_publish_receipt_never_echoes_a_branch_name_that_was_blocked(self):
        """服务替成员收尾自动建（tasks.agent_publish）：拦的是源分支名时，回执说“这个任务的分支”，不带原分支名（分支名里就是私人信息）；
        别的原因没建成照旧说分支名，建成了照旧。"""
        self.visibility('a/b', 'PUBLIC')
        bad = 'bot/x-' + self.GROUP
        self.git_in('checkout', '-q', '-b', bad); self.git_in('push', '-q', 'origin', bad); self.git_in('checkout', '-q', '-b', 'bot/x-ok'); self.git_in('push', '-q', 'origin', 'bot/x-ok')
        t = {'id': 9, 'repo': str(self.repo), 'branch': bad, 'title': '标题', 'base': 'origin/main', 'status': 'running'}
        out = self.t.agent_publish(t, self.CLEAN)
        self.assertIn('源分支名里有群名', out); self.assertIn('这个任务的分支', out); self.assertNotIn('服务已推送分支 ', out)
        for s in self.secrets(): self.assertNotIn(s, out)
        (self.inst / 'state' / 'private-names.json').write_text('not json', encoding='utf-8')
        out = self.t.agent_publish(dict(t, branch='bot/x-ok'), self.CLEAN)
        self.assertIn('服务已推送分支 bot/x-ok，合并请求没建成：', out); self.assertNotIn('这个任务的分支', out)
        (self.inst / 'state' / 'private-names.json').unlink()
        self.assertIn('服务已推送分支并建草稿合并请求：', self.t.agent_publish(dict(t, branch='bot/x-ok'), self.CLEAN))

    def test_inside_a_sandbox_visibility_is_judged_first_so_private_repos_do_not_wait(self):
        """箱里先自己判可见性：私有、内部仓库直接建，不扫、不换、不等服务；查不到（缓存看不到、gh 不答）或公开才请服务扫；云效照旧不扫不等。"""
        dirty = self.mr(title='构建失败', body='报告人 ' + self.COLLEAGUE)
        for vis in ('private', 'internal'):
            self.visibility('a/b', vis)
            with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'request') as ask:
                self.assertEqual(self.t.create_mr(dirty), self.CREATED); ask.assert_not_called()
        self.visibility('a/b', None); calls = self.gh_calls()   # 缓存里没有、gh 答不出：按公开算，现问一次 gh 再请服务扫
        with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'request', return_value={'ok': True, 'msg': ''}) as ask:
            self.assertEqual(self.t.create_mr(self.mr()), self.CREATED)
        self.assertEqual((ask.call_count, [c['argv'][:2] for c in calls()]), (1, [['repo', 'view'], ['pr', 'create']]))
        http = self.fake_http([{'id': 42, 'defaultBranch': 'master'}, {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}]); self.origin(CU_URL)
        with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'request') as ask:
            self.assertTrue(self.t.create_mr(self.mr(branch='bot/x', title='由 ' + self.OWNER, body='报告人 ' + self.COLLEAGUE)).startswith('草稿合并请求 !7')); ask.assert_not_called()

    def _scan_reqs(self, body, title='构建失败'):
        return self.t._mr_scan_reqs('https://github.com/a/b.git', 'bot/x-1', '', title, body)

    def test_big_body_goes_to_the_service_in_line_sized_pieces(self):
        """箱里的正文装不进发件箱一行（64KB，上限不放宽）：按行切成几段各发一条，每段一行装得下，行号接着算；
        几段一起写进去再一起等（总共最多等 30 秒，不是每段 30 秒）；一段没等到、服务说太长都按没建成拦；段数有上限。"""
        line = 'clean log line\n' * 4300   # 6.45 万字符，转成 JSON 一行超过 64KB
        reqs = self._scan_reqs(line)
        self.assertGreater(len(reqs), 1); self.assertEqual(''.join(r['body'] for r in reqs), line)   # 按行切：不丢、不重
        n = 1
        for r in reqs:
            self.assertEqual((r['line'], r.get('skip', 0)), (n, 0)); n += r['body'].count('\n')
            self.assertEqual({k: v for k, v in r.items() if k not in ('body', 'line')}, {'op': 'mr_scan', 'url': 'https://github.com/a/b.git', 'branch': 'bot/x-1', 'target': '', 'title': '构建失败'})
            self.assertLessEqual(len(json.dumps(dict(r, rid='0' * 32), ensure_ascii=False).encode()), self.t.outbox.LINE_MAX)
        small = '报告人 ' + self.COLLEAGUE
        self.assertEqual(self._scan_reqs(small), [{'op': 'mr_scan', 'url': 'https://github.com/a/b.git', 'branch': 'bot/x-1', 'target': '', 'title': '构建失败', 'body': small}])   # 装得下：还是一条，形状照旧
        self.visibility('a/b', 'PUBLIC'); posted, untils, first = [], [], []
        def post(_d, r, w=30): posted.append(r); first.append(time.time()); return 'p%d' % len(posted)
        def wait_for(_d, rid, end): untils.append(end); return {'ok': True, 'msg': ''}
        with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'request', side_effect=AssertionError('装不下的正文还走单条请求')), \
             mock.patch.object(self.t.outbox, 'post', side_effect=post), mock.patch.object(self.t.outbox, 'wait_for', side_effect=wait_for):
            self.assertEqual(self.t.create_mr(self.mr(title='构建失败', body=line)), self.CREATED)
        self.assertEqual(len(posted), len(reqs)); self.assertEqual(len(set(untils)), 1); self.assertLessEqual(untils[0] - first[0], 30)   # 从写第一段算起最多等 30 秒
        for answer, said in ((None, '等了 30 秒没等到回执'), ({'ok': False, 'msg': '这一行太长，服务没办'}, '这一行太长，服务没办')):
            posted.clear()   # 请求号从 p1 重新编：第二段是 p2
            with self.subTest(answer=answer), mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'post', side_effect=post), \
                 mock.patch.object(self.t.outbox, 'wait_for', side_effect=lambda _d, rid, end, a=answer: a if rid.endswith('2') else {'ok': True, 'msg': ''}):
                self.assertIn(said, self.refused(self.t, self.mr(title='构建失败', body=line)))
        huge = ('a' * 70000 + '\n') * 20   # 每一行都装不进：要的段数过了上限
        need = len(self._scan_reqs(huge)); self.assertGreater(need, 32)   # 段数上限 32（tasks_finish.MR_SCAN_PARTS）
        with mock.patch.object(self.t.outbox, 'in_box', return_value=7), mock.patch.object(self.t.outbox, 'post', side_effect=AssertionError('段数过了上限还往发件箱写')):
            why = self.refused(self.t, self.mr(title='构建失败', body=huge))
        self.assertIn('正文太长，服务没法一段一段扫（最多 32 段', why); self.assertIn('现在要 %d 段' % need, why)

    def test_name_straddling_a_cut_is_scanned_once_with_the_right_line_number(self):
        """单行超长按固定长度切、两段之间留重叠：正好跨在切口上的名字要扫到，整处落在重叠里的只报一次，行号还是它在整篇里的行号。"""
        self.visibility('a/b', 'PUBLIC'); self.names()
        cut = len(self._scan_reqs('a' * 90000)[0]['body'])   # 全是字母时第一段的切口
        for start in (cut - 4, cut - 20):   # 跨在切口上；整处落在重叠里
            one = 'a' * start + self.COLLEAGUE + 'a' * 9000
            reqs = self._scan_reqs(one)
            self.assertGreater(len(reqs), 1); self.assertGreater(reqs[1]['skip'], 0)
            got = [self.t.mr_scan_wire(dict(r, rid='f' * 32)) for r in reqs]
            self.assertEqual(sum('同事真名' in g for g in got), 1, 'start=%d' % start)
            self.assertTrue(any('正文第 7 行里有同事真名' in self.t.mr_scan_wire(dict(r, rid='f' * 32)) for r in self._scan_reqs('x\n' * 6 + one)[1:]), 'start=%d' % start)   # 前面还有 6 行：行号接着算
        with self.assertRaises(ValueError): self.t.mr_scan_wire({'op': 'mr_scan', 'url': 'https://github.com/a/b.git', 'branch': 'b', 'target': '', 'title': 't', 'body': 'x', 'line': 0})
        with self.assertRaises(ValueError): self.t.mr_scan_wire({'op': 'mr_scan', 'url': 'https://github.com/a/b.git', 'branch': 'b', 'target': '', 'title': 't', 'body': 'x', 'skip': True})

    def test_service_side_of_mr_scan_reads_the_real_names_and_never_exits(self):
        """服务这边办发件箱的 mr_scan（mr_scan_wire）：箱外读得到名字文件，按同一份判法回原因；没命中、私有仓库回空串。
        名字文件坏了回拦下的话而不抛 SystemExit（这是在服务的发件箱里跑的，抛出去会打断巡检）；字段不对才报错。"""
        url = self.t.git(str(self.repo), 'remote', 'get-url', 'origin').stdout.strip()
        r = {'op': 'mr_scan', 'rid': 'f' * 32, 'url': url, 'branch': 'bot/x-1', 'target': '', 'title': '构建失败', 'body': '报告人 ' + self.COLLEAGUE}
        self.visibility('a/b', 'PUBLIC')
        self.assertIn('正文第 1 行里有同事真名', self.t.mr_scan_wire(r)); self.assertNotIn(self.COLLEAGUE, self.t.mr_scan_wire(r))
        self.assertEqual(self.t.mr_scan_wire(dict(r, body=self.CLEAN)), '')
        self.visibility('a/b', 'private'); self.assertEqual(self.t.mr_scan_wire(r), '')
        self.visibility('a/b', 'PUBLIC'); (self.inst / 'state' / 'private-names.json').write_text('not json', encoding='utf-8')
        got = self.t.mr_scan_wire(r); self.assertIn('state/private-names.json', got); self.assertIn('请主人看一下这个文件', got)
        with self.assertRaises(ValueError): self.t.mr_scan_wire(dict(r, body=['不是字符串']))

    def test_publish_receipt_keeps_the_whole_reason(self):
        """agent_publish 的回执：服务自动建被拦下的原因整句给，不再截到 200 字；建的时候带 auto。"""
        why = '公开仓库的合并请求没建：' + '源分支名里有群名；' * 40
        task = {'repo': str(self.repo), 'branch': 'bot/x-1', 'title': '构建失败'}
        with mock.patch.object(self.t, 'git', return_value=subprocess.CompletedProcess([], 0, 'origin\n', '')), mock.patch.object(self.t, 'create_mr', side_effect=SystemExit(why)) as build:
            out = self.t.agent_publish(task, '总结')
        self.assertTrue(out.endswith('合并请求没建成：' + why), out); self.assertEqual(build.call_args.kwargs.get('auto'), True)
        with mock.patch.object(self.t, 'git', return_value=subprocess.CompletedProcess([], 0, 'origin\n', '')), mock.patch.object(self.t, 'create_mr', return_value='https://github.com/a/b/pull/12\n标题或正文里的私人信息（群名）已换成通用写法。') as build:
            self.assertEqual(self.t.agent_publish(task, '总结'), '服务已推送分支并建草稿合并请求：https://github.com/a/b/pull/12\n标题或正文里的私人信息（群名）已换成通用写法。')
            self.assertEqual(build.call_args.kwargs.get('auto'), True)

    def test_cloud_finish_also_creates_through_the_auto_path_and_keeps_the_whole_refusal(self):
        """云端收尾（tasks_cloud._cloud_poll）也走自动建：带 auto 调 create_mr，标题、正文、仓库、分支照旧；回执（连换过的那句）原样进事件，
        拦下时事件里“合并请求：”后面是整句原因，不截。"""
        head = 'e' * 40
        def git(_repo, *a, **k):
            out = head + '\trefs/heads/bot/x-1\n' if a[:1] == ('ls-remote',) else 'feat: x\n\nCloud-Run: done\n\n报告人说明。\n' if a[:1] == ('log',) else ''
            return subprocess.CompletedProcess([*a], 0, out, '')
        task = {'id': 5, 'repo': str(self.repo), 'branch': 'bot/x-1', 'title': '构建失败', 'cloud': {'trigger': 'trig', 'after': '', 'since': time.time()}}
        for answer, receipt in ((None, self.CREATED + '\n标题或正文里的私人信息（同事真名）已换成通用写法。'), (SystemExit('原因；' * 120), '合并请求没建成：' + '原因；' * 120)):
            with self.subTest(refused=bool(answer)):
                with mock.patch.object(self.t, 'load', return_value=task), mock.patch.object(self.t, 'git', side_effect=git), mock.patch.object(self.t, 'update'), \
                     mock.patch.object(self.t, 'event') as event, mock.patch.object(self.t, 'create_mr', return_value=receipt, side_effect=answer) as build:
                    self.assertTrue(self.t._cloud_poll(5))
                self.assertEqual(build.call_args.kwargs.get('auto'), True)
                argv = build.call_args.args[0]
                self.assertEqual([argv[argv.index(k) + 1] for k in ('--title', '--body', '--repo', '--branch')], ['构建失败', 'feat: x\n\n\n\n报告人说明。', str(self.repo), 'bot/x-1'])   # 正文是提交说明去掉 Cloud-Run 行
                sent = event.call_args
                self.assertTrue(sent.kwargs['note'].endswith('合并请求：' + receipt), sent.kwargs['note']); self.assertIn('合并请求：' + receipt, sent.args[2])


if __name__ == '__main__':
    unittest.main()
