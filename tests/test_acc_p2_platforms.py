"""P2 代码平台登记表（MR-C1）的盲验收测试：只按 contract.md §4.2 的登记表接口和 §5 MR-C1 第 1–3 条写，不看实现。

Input:  app/platforms/ 包（约定 §4.2：登记表和公开入口都在它的 __init__）；传进去的远端地址都是约定里的样例，不碰真仓库
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网（测试里连接一律当失败），不起子进程。第 4 条是静态棘轮，不在这里写

对接口的假设（约定没给死的，取最自然的写法；实现方向不同要改这里，经主幕僚转告）：
1. 导入：按测试加载 app 模块的通常办法——app/ 放进 sys.path 再 import platforms，且必须是本仓库 app/platforms 那一份
   （包 app/platforms/__init__.py 或单文件 app/platforms.py 都算）。主干上还没有它：每条用例各自红（加载那一步就失败），不跳过，
   也不让整份文件在导入时崩掉。
2. detect / of_repo 的入参就是远端地址字符串（§5 第 1 条把地址直接传给 platforms.detect(repo)），不是本地仓库目录。
3. detect 的返回：§5 第 1 条写“返回 platform="github"、slug="a/b"”，§4.2 写 detect -> Platform | None、slug 在 RepoRef 里，两处说法不一。
   这里两种都认：平台名取返回里的 platform，没有就取 name（Platform）；slug 取返回里的 slug，没有就取同一地址的 RepoRef
   （platforms.ref）。字段按属性或按键取都算（数据类或字典）。of_repo 认得的地址同理取平台名。
4. 没登记的 host：取约定点名的 gitlab.com、bitbucket.org，再加两个只带着 github 字样的 github.example.com、github.com.example.org——
   §4.2 写的是“解析 host/path”“GitHub 认 github.com”，所以按 host 认，不按子串认（现有的判断是 "github.com" in origin）。
5. of_repo(..., required=True)“抛带 host 名的错误”：异常类型不限，str(异常) 里要有 host；不带 required 和明写 required=True 都要抛。
   required=False 是 §4.2 签名里就有的：认不得的地址不抛，和 detect 一样给 None。
6. caps 的“为真/为假”按真值比；Caps 的字段名用 §4.2 列的七个。
7. 第 3 条“具体能力表和现有行为一致”：句子点名的格子里写死了；没点名的格子按约定自己写的现状定——
   GitHub 建草稿 PR（gh pr create --draft）、用 gh pr list 查合并（§3.1 第 1、2 条、MR-C2 第 1、4 条），
   所以 draft_mr、merge_request_status 为真；Codeup 第一期“只能建草稿 MR，不查 MR 合并状态、不接评审、不上云”
   （§3.1、§6 第 2 条、MR-C2 第 2 条），所以 draft_mr 为真，merge_request_status、review_comment、ci_status 为假。
   这几格单独成一条用例，和句子点名的格子分开红。
"""
import importlib
import os
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

APP = Path(__file__).resolve().parents[1] / 'app'
CAPS = ('merge_request_create', 'merge_request_status', 'review_events', 'review_comment', 'ci_status', 'cloud_clone', 'draft_mr')   # §4.2 列的七个能力
GITHUB_HTTPS, GITHUB_SSH, CODEUP_HTTPS = 'https://github.com/a/b.git', 'git@github.com:a/b.git', 'https://codeup.aliyun.com/org/path/repo.git'
REGISTERED = ((GITHUB_HTTPS, 'github'), (GITHUB_SSH, 'github'), (CODEUP_HTTPS, 'codeup'))
UNREGISTERED = (('https://gitlab.com/a/b.git', 'gitlab.com'), ('git@gitlab.com:a/b.git', 'gitlab.com'),
                ('https://bitbucket.org/a/b.git', 'bitbucket.org'), ('https://github.example.com/a/b.git', 'github.example.com'),
                ('https://github.com.example.org/a/b.git', 'github.com.example.org'))
GITHUB_TRUE = ('merge_request_create', 'review_events', 'review_comment', 'ci_status', 'cloud_clone')   # 第 3 条点名 GitHub 为真的
CODEUP_TRUE, CODEUP_FALSE = ('merge_request_create',), ('review_events', 'cloud_clone')                # 第 3 条点名 Codeup 为真、为假的
# 第 3 条没点名、按约定写的现状定的格子（见文件头假设 7）
GITHUB_NOW = dict.fromkeys(CAPS, True)
CODEUP_NOW = dict(dict.fromkeys(CAPS, False), merge_request_create=True, draft_mr=True)


def field(rec, name, what):
    """按属性或按键取字段：§4.2 把 RepoRef 写成 {platform, host, path, slug, web_url}、Caps 写成一串字段，数据类或字典都算。"""
    for get in (lambda: rec[name], lambda: getattr(rec, name)):
        try: return get()
        except (TypeError, KeyError, IndexError, AttributeError): pass
    raise AssertionError(f'{what} 里取不到 {name}：{rec!r}')


def has(rec, name):
    try: field(rec, name, ''); return True
    except AssertionError: return False


def platform_name(rec, what):
    """平台名：RepoRef 用 platform、Platform 用 name（约定对 detect 的返回说法不一，见文件头假设 3）；比的都是登记表里的名字。"""
    v = field(rec, 'platform' if has(rec, 'platform') else 'name', what)
    return v if isinstance(v, str) else field(v, 'name', what)


class PlatformCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        def refuse(*a, **k): raise AssertionError('登记表只按地址解析，不该联网，却发起了连接：' + repr(a[1:2]))
        old = socket.socket.connect, socket.create_connection
        socket.socket.connect, socket.create_connection = refuse, refuse
        self.addCleanup(lambda: (setattr(socket.socket, 'connect', old[0]), setattr(socket, 'create_connection', old[1])))

    def load(self):
        """app/platforms 包：app/ 放进 sys.path 再 import（见文件头假设 1）。导入不到就是这条用例红。"""
        sys.path.insert(0, str(APP))
        self.addCleanup(lambda: sys.path.remove(str(APP)) if str(APP) in sys.path else None)   # 只摘自己插的那一条（它排在最前）
        try:
            m = importlib.import_module('platforms')
        except ImportError as e:
            raise self.failureException(f'app/platforms 还导入不了：{type(e).__name__}: {e}') from e
        f = Path(getattr(m, '__file__', '') or '').resolve()
        self.assertTrue(f == APP.resolve() / 'platforms.py' or f.parent == APP.resolve() / 'platforms',
                        f'导入到的 platforms 不是本仓库 app/platforms 那一份（包 app/platforms/__init__.py 或 app/platforms.py）：{f}')
        return m

    def detected(self, url):
        """platforms.detect(url) 认出的 (平台名, slug)。"""
        p = self.load()
        r = p.detect(url)
        self.assertIsNotNone(r, f'{url} 是登记过的平台，detect 不该认不出来')
        what = f'detect({url!r}) 的返回'
        slug = field(r, 'slug', what) if has(r, 'slug') else field(p.ref(url), 'slug', f'ref({url!r}) 的返回')
        return platform_name(r, what), slug


class DetectTest(PlatformCase):
    """第 1、2 条前半：platforms.detect 按远端地址认平台。"""

    def test_https_github_address_gives_platform_github_slug_a_slash_b(self):
        self.assertEqual(self.detected(GITHUB_HTTPS), ('github', 'a/b'))

    def test_ssh_github_address_gives_platform_github_slug_a_slash_b(self):
        self.assertEqual(self.detected(GITHUB_SSH), ('github', 'a/b'))

    def test_codeup_address_gives_platform_codeup(self):
        self.assertEqual(self.detected(CODEUP_HTTPS)[0], 'codeup')

    def test_unregistered_host_returns_none(self):
        p = self.load()
        for url, host in UNREGISTERED:
            with self.subTest(url=url): self.assertIsNone(p.detect(url), f'{host} 没登记，detect 该给 None，不悄悄按 GitHub 处理')


class OfRepoTest(PlatformCase):
    """第 2 条：未注册 host 返回 None；of_repo(..., required=True) 抛带 host 名的错误，不悄悄按 GitHub 处理。"""

    def test_unregistered_host_required_raises_naming_the_host(self):
        p = self.load()
        for url, host in UNREGISTERED:
            for how in ('不带 required', 'required=True'):
                with self.subTest(url=url, how=how):
                    with self.assertRaises(Exception, msg=f'{host} 没登记，of_repo 该抛错，不悄悄按 GitHub 处理') as cm:
                        p.of_repo(url) if how == '不带 required' else p.of_repo(url, required=True)
                    self.assertIn(host, str(cm.exception), f'错误里要带着 host 名 {host}')

    def test_unregistered_host_not_required_returns_none(self):
        p = self.load()
        for url, host in UNREGISTERED:
            with self.subTest(url=url): self.assertIsNone(p.of_repo(url, required=False), f'{host} 没登记，不强制时该给 None')

    def test_registered_address_gives_that_platform(self):
        p = self.load()
        for url, name in REGISTERED:
            with self.subTest(url=url):
                r = p.of_repo(url)
                self.assertIsNotNone(r, f'{url} 是登记过的平台，of_repo 不该认不出来')
                self.assertEqual(platform_name(r, f'of_repo({url!r}) 的返回'), name)


class CapsTest(PlatformCase):
    """第 3 条：platforms.caps 的能力表。"""

    def check(self, name, expected, why):
        caps = self.load().caps(name)
        for cap, want in expected:
            with self.subTest(cap=cap):
                got = field(caps, cap, f'caps({name!r})')
                self.assertEqual(bool(got), want, f'{why}：{name} 的 {cap} 该为{"真" if want else "假"}，拿到 {got!r}')

    def test_github_caps_named_in_sentence_are_true(self):
        self.check('github', [(c, True) for c in GITHUB_TRUE], '第 3 条点名')

    def test_codeup_merge_request_create_is_true(self):
        self.check('codeup', [(c, True) for c in CODEUP_TRUE], '第 3 条点名')

    def test_codeup_review_events_and_cloud_clone_are_false(self):
        self.check('codeup', [(c, False) for c in CODEUP_FALSE], '第 3 条点名')

    def test_github_caps_match_existing_behavior(self):
        self.check('github', list(GITHUB_NOW.items()), '和现有行为一致')

    def test_codeup_caps_match_existing_behavior(self):
        self.check('codeup', list(CODEUP_NOW.items()), '和现有行为一致')


if __name__ == '__main__':
    unittest.main()
