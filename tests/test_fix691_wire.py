"""按域代理（platforms.codeup.proxy，#389）接进宿主机 tasks.py fetch 的 git 通道；mr_refs 代理失败的专用原因码。

Input:  test_accept_flow.Inst 生成的临时实例、codeup.aliyun.com / github.com 的本地裸仓镜像（假 git 把平台地址换成本地镜像，代理不联网，
        只看它有没有进 git 子进程的环境）、记下每个 git 子进程参数和环境的替身、实例配置 platforms.codeup.proxy
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。真跑假 git：令牌和代理经 GIT_CONFIG_COUNT 落在走网络的 clone、fetch 上，本地的 for-each-ref、checkout 不带；
        只配代理没令牌也清 git 跟踪变量；别的域名、非默认端口、SSH、开关关着都不带，配置不合法在克隆前报错；
        git 原话里代理密码（百分号编码的、解码的）换成 ***；mr_refs 代理失败的回执（中英）指向 platforms.codeup.proxy，
        不写“Codeup 原话”，不怪个人令牌、不说账号没登录。
"""
import base64
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
from test_fetchrepo import FetchTokenBase, DeadChild, MirrorMixin, git  # noqa: E402
from bases import ProductThreadsCase  # noqa: E402

NOISY = FetchTokenBase.NOISY   # 服务自己的环境里可能开着的 git 跟踪和配置注入
ORIGIN = 'https://codeup.aliyun.com'
PROXY = 'http://proxyuser:p%40ss-SECRET-389@127.0.0.1:3128'   # 代理地址里的密码是百分号编码的：原话里编码的、解码的都不许出现
ENC_PW, RAW_PW = 'p%40ss-SECRET-389', 'p@ss-SECRET-389'
TOKEN = 'pt-token-SECRET-389'
WORDS = (f"fatal: unable to access 'https://codeup.aliyun.com/org/ns/lib.git/': proxy {PROXY} rejected password {ENC_PW} (sent {RAW_PW})")
# 老回执里怪平台原话、怪个人令牌、怪账号没登录的说法（中英）：代理的原因码不许再落到这些文案上
BLAME = ('Codeup 原话', 'Codeup said', '账号没登录', '没有能读的', '重新登录', '令牌无效或已过期', 'tasks.py secret set',
         'not logged in', 'no readable', 'token is invalid or expired', 'log in to Codeup')


def injected(env):
    """git 子进程环境里经 GIT_CONFIG_COUNT 注入的几对 (键, 值)。"""
    return [(env.get('GIT_CONFIG_KEY_' + str(i)), env.get('GIT_CONFIG_VALUE_' + str(i))) for i in range(int(env.get('GIT_CONFIG_COUNT') or 0))]


def git_noise(env):
    """环境里 git 跟踪和配置注入一族的变量名。"""
    return {k for k in env if k.startswith(('GIT_TRACE', 'GIT_CONFIG', 'GIT_CURL_VERBOSE', 'GIT_ASKPASS'))}


def closed_port():
    """本机回环上现在没人听的端口：刚关掉的这一个（连上去是连接被拒）。"""
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    return port


class Fix691WireTest(ProductThreadsCase, MirrorMixin):
    def setUp(self):
        super().setUp()
        self.e = Inst(self)
        self.t = self.e.t
        self.setup_mirror()
        self.tk = self.t._me()
        self.g = self.t.fetch_execute.__globals__   # 实例副本里的 tasks_box 不在 sys.modules
        self.own = self.tk.CFG.setdefault('platforms', {}).setdefault('codeup', {})
        self.token_file = self.e.base / 'codeup-token'
        self.token_file.write_text(TOKEN + '\n', encoding='utf-8')
        self.calls, self.spawn = [], self.t.agents._spawn_group

        def record(argv, **kw):
            self.calls.append((list(argv), dict(kw.get('env') or {})))
            return self.spawn(argv, **kw)
        patch = mock.patch.object(self.t.agents, '_spawn_group', record)
        patch.start(); self.addCleanup(patch.stop)

    def task(self):
        task = self.e.task(owner=False)
        self.t.make_worktree(task)
        return task

    def mr_spec(self, task, number=7):
        """合并请求链接的执行规格：分支由平台层答（替身），走的是真实的 fetch_spec。"""
        with mock.patch.object(self.t.platforms.get('codeup'), 'mr_refs', lambda link, run=None, cfg=None, api=None: ('feature', 'main')):
            return self.t.fetch_spec(task, {'repo': f'https://codeup.aliyun.com/org/ns/lib/change/{number}'}, resolve=True)[0]

    def net_local(self):
        """起过的 git 子进程：走网络的（clone、fetch）和只动本地的（for-each-ref、checkout）各是 (参数, 环境)。"""
        pick = lambda names: [(argv, env) for argv, env in self.calls if set(names) & set(argv)]
        return pick(('clone', 'fetch')), pick(('for-each-ref', 'checkout'))

    def test_fetch_env_injects_scoped_codeup_proxy_with_and_without_token(self):
        """令牌和代理一起带：走网络的三步 GIT_CONFIG_COUNT=2（.extraHeader 在前、.proxy 在后），本地步骤一个变量不加；
        只配代理没令牌：COUNT=1 只有 .proxy，外围的 git 跟踪和配置注入照样清；都没配时环境和原来逐字一致。"""
        bare = self.make_remote('codeup.aliyun.com/org/ns/lib.git', branches=('feature',))
        self.set_mr_head(bare, 'codeup', 7, git('-C', str(bare), 'rev-parse', 'refs/heads/feature').stdout.strip())
        self.own.update(token=str(self.token_file), proxy=PROXY)
        task = self.task()
        spec = self.mr_spec(task)
        plain = dict(GIT_TERMINAL_PROMPT='0', LC_ALL='C')
        header = ('http.' + ORIGIN + '/.extraHeader', 'Authorization: Basic ' + base64.b64encode(('oauth2:' + TOKEN).encode()).decode())
        only_proxy = [('http.' + ORIGIN + '/.proxy', PROXY)]
        with mock.patch.dict(os.environ, NOISY):   # 服务自己的环境里开着 git 跟踪和配置注入
            out = self.t.fetch_execute(task, spec)
            net, local = self.net_local()
            self.assertEqual(len(net), 3, [argv for argv, _ in net])
            self.assertTrue(local, 'checkout 是本地步骤')
            for _argv, env in net:
                self.assertEqual(injected(env), [header, *only_proxy])
                self.assertEqual(git_noise(env), {'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_KEY_1', 'GIT_CONFIG_VALUE_0', 'GIT_CONFIG_VALUE_1'})
            for _argv, env in local:
                self.assertFalse([kv for kv in injected(env) if '.proxy' in kv[0] or 'extraHeader' in kv[0]], '本地步骤不带代理和令牌')
                self.assertEqual(env, dict(os.environ, **plain), '本地步骤不走网络：环境照旧，代理和令牌都不带')
            for argv, _env in net + local: self.assertNotIn('SECRET-389', ' '.join(argv), '代理和令牌不进参数')
            dest = Path(task['worktree']) / '_ext' / 'lib'
            self.assertEqual((dest / 'feature.txt').read_text(encoding='utf-8'), 'feature\n')
            config = (dest / '.git' / 'config').read_text(encoding='utf-8')
            self.assertNotIn('SECRET-389', config + out); self.assertNotIn('proxy', config)
            self.token_file.unlink()
            self.calls.clear()
            self.t.fetch_execute(task, spec)
            net, local = self.net_local()
            self.assertEqual(len(net), 3, [argv for argv, _ in net])
            for _argv, env in net:
                self.assertEqual(injected(env), only_proxy)
                self.assertEqual(git_noise(env), {'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0'}, '只配代理没令牌：外围的跟踪和配置注入也清')
            for _argv, env in local: self.assertEqual(env, dict(os.environ, **plain))
            self.own['proxy'] = ''
            self.assertEqual(self.g['_fetch_env'](None, None), dict(os.environ, **plain), '都没配：外围的 git 变量原样带走，一个不多一个不少')

    def test_fetch_proxy_skipped_for_github_odd_port_and_disabled_codeup(self):
        """配了 platforms.codeup.proxy：GitHub、仿冒域名、非默认端口、SSH/SCP 写法都不带；云效开关关着也不带；
        配置不合法在克隆前报错，不起 git、不读令牌，报错里只有配置项。"""
        self.own.update(proxy=PROXY, token=str(self.token_file))
        self.make_remote('github.com/other/lib.git')
        task, other = self.task(), self.task()
        codeup = self.t.fetch_spec(other, {'repo': 'https://codeup.aliyun.com/org/ns/lib.git'})[0]
        # 配置不合法：克隆之前就报错，不起 git、不读令牌，报错里只有配置项
        cu = self.t.platforms.get('codeup')
        reads, real_token = [], type(cu).git_token
        spy = lambda platform, cfg=None: (reads.append(1), real_token(platform, cfg))[1]
        self.own['proxy'] = 'ftp://u:pw-SECRET-389@127.0.0.1:8080'
        self.calls.clear()
        with mock.patch.object(type(cu), 'git_token', spy):
            with self.assertRaises(ValueError) as got: self.t.fetch_execute(other, codeup)
        self.assertEqual(self.calls, [], '配置不合法在克隆之前就报错，不起 git')
        self.assertEqual(reads, [], '代理配置不合法时不该读令牌')
        self.assertIn('platforms.codeup.proxy', str(got.exception))
        for secret in ('pw-SECRET-389', '127.0.0.1', str(self.e.base)): self.assertNotIn(secret, str(got.exception))
        # 配了合法的代理：GitHub 真跑一遍，环境里一个字都不进
        self.own['proxy'] = PROXY
        github = self.t.fetch_spec(task, {'repo': 'https://github.com/other/lib.git'})[0]
        with mock.patch.dict(os.environ, NOISY):
            self.t.fetch_execute(task, github)
            net, = self.net_local()[0]
            self.assertEqual(net[1], dict(os.environ, GIT_TERMINAL_PROMPT='0', LC_ALL='C'), 'GitHub：不注入，外围的 git 变量原样带走，代理一个字都不进环境')
        self.assertEqual(self.g['_fetch_proxy'](dict(github, platform='codeup')), None, '就算硬说它是云效的：地址不是云效声明的来源，不带')
        self.assertEqual(self.g['_fetch_proxy'](dict(codeup, clone='https://codeup.aliyun.com:8443/org/ns/lib.git')), None, '非默认端口不带')
        for url in ('https://codeup.aliyun.com:8443/org/ns/lib.git', 'https://codeup.aliyun.com.evil.io/org/ns/lib.git',
                    'git@codeup.aliyun.com:org/ns/lib.git', 'ssh://git@codeup.aliyun.com/org/ns/lib.git', 'https://github.com/other/lib.git'):
            with self.subTest(url=url):
                self.assertEqual(self.g['_fetch_proxy'](self.t.fetch_spec(other, {'repo': url})[0]), None, url)
        self.own['enabled'] = False
        self.assertEqual(self.g['_fetch_proxy'](codeup), None, '云效开关关着：同一个地址也不带')
        self.own['enabled'] = True
        self.assertEqual(self.g['_fetch_proxy'](codeup), (ORIGIN, PROXY), '对照：开关开着、地址一字不差、配置合法就带')

    def test_fetch_redact_strips_proxy_password_plain_and_encoded(self):
        """git 没取成、原话里印着代理地址和密码（百分号编码的、解码的）：回给任务的话里都换成 ***，原话本身照旧带到。"""
        self.assertIn(ENC_PW, WORDS); self.assertIn(RAW_PW, WORDS)   # 造的原话里两种写法都在，下面的断言才有意义
        self.own['proxy'] = PROXY
        self.make_remote('codeup.aliyun.com/org/ns/lib.git', branches=('feature',))
        task = self.task()
        spec = self.t.fetch_spec(task, {'repo': 'https://codeup.aliyun.com/org/ns/lib.git'})[0]
        dead = lambda argv, **kw: DeadChild(argv, WORDS)
        with mock.patch.object(self.t.agents, '_spawn_group', dead):
            with self.assertRaises(ValueError) as got: self.t.fetch_execute(task, spec)
        text = str(got.exception)
        self.assertIn('git clone 失败', text, text)
        self.assertIn('***', text, '原话本身照旧带到，密码换成 ***')
        for secret in (RAW_PW, ENC_PW, PROXY, 'SECRET-389'): self.assertNotIn(secret, text)
        self.assertFalse((Path(task['worktree']) / '_ext' / 'lib').exists(), '没取成不落盘')
        half = lambda argv, **kw: DeadChild(argv, WORDS) if 'fetch' in argv else self.spawn(argv, **kw)
        with mock.patch.object(self.t.agents, '_spawn_group', half):   # clone 取到了，合并请求的 fetch 那一步没取成
            with self.assertRaises(ValueError) as got: self.t.fetch_execute(task, self.mr_spec(task))
        text = str(got.exception)
        self.assertIn('***', text)
        for secret in (RAW_PW, ENC_PW, PROXY, 'SECRET-389'): self.assertNotIn(secret, text)
        # 地址里直接写解码后的密码（user:p@ss@host）：配置里那条地址整段换掉；原话里换了用户名的同一条（整条对不上）先剥 user:pass@ 会剩下半截，
        # 要按密码换干净
        raw_url = 'http://proxyuser:' + RAW_PW + '@127.0.0.1:3128'
        self.assertEqual(self.g['_redact']('connect to ' + raw_url + ' failed', None, (ORIGIN, raw_url)), 'connect to *** failed')
        self.assertEqual(self.g['_redact']('connect to http://git:' + RAW_PW + '@127.0.0.1:3128/ failed', None, (ORIGIN, raw_url)), 'connect to http://127.0.0.1:3128/ failed')
        self.assertIn(RAW_PW, self.g['_redact'](WORDS), '对照：不告诉它代理，原话里的密码原样留着，上面的 *** 确实是按代理换的')

    def test_mr_lookup_failed_proxy_reasons_never_claim_codeup_said_or_blame_token(self):
        """mr_refs 代理失败（配置不合法、连不上、超时、认证失败）的回执：原因和下一步都指向 platforms.codeup.proxy，
        中英都不写“Codeup 原话”，不怪个人令牌、不说账号没登录；带着项目令牌时也不改写成项目令牌坏了。"""
        cu = self.t.platforms.get('codeup')
        mod = cu.mr_refs.__globals__   # 实例那份 platforms/codeup.py 的全局名字
        ProxyError, keys = mod['CodeupProxyError'], mod['PROXY_KEYS']
        task = self.task()
        url = 'https://codeup.aliyun.com/org/ns/lib/change/9'
        self.own.update(token=str(self.token_file), proxy=PROXY)
        for lang in ('zh', 'en'):
            for kind, why in (('invalid', 'proxy_invalid'), ('unreachable', 'proxy_unreachable'), ('timeout', 'proxy_timeout'), ('auth', 'proxy_auth')):
                with self.subTest(lang=lang, kind=kind), mock.patch.object(self.t, 'LANG', lang), mock.patch.dict(self.tk.CFG, language=lang):
                    seen = []

                    def api(method, path, body=None, token_path='', token='', proxy=''):
                        seen.append(proxy)
                        raise ProxyError(kind, 'diagnosis', keys[kind])
                    with mock.patch.object(cu, 'api', api):
                        with self.assertRaises(ValueError) as got: self.t.fetch_spec(task, {'repo': url}, resolve=True)
                    text = str(got.exception)
                    self.assertEqual(seen, [PROXY], '接口调用确实带着代理地址，是代理这一层出的错')
                    self.assertIn(url, text)
                    self.assertEqual(text.count('platforms.codeup.proxy'), 2, '原因和下一步都指向这个配置项：' + text)
                    self.assertIn('Codeup', text)
                    for word in BLAME: self.assertNotIn(word, text, f'{word!r} 混进了代理失败的回执：{text}')
                    if lang == 'en': self.assertNotRegex(text, r'[\u4e00-\u9fff]', text)
        # 不经替身、真走到平台层：配置不合法和连不上（回环上没人听的端口）各一次
        for proxy in ('ftp://u:pw-SECRET-389@127.0.0.1:8080', 'http://127.0.0.1:%d' % closed_port()):
            with self.subTest(proxy='invalid' if proxy.startswith('ftp') else 'unreachable'):
                self.own['proxy'] = proxy
                with self.assertRaises(ValueError) as got: self.t.fetch_spec(task, {'repo': url}, resolve=True)
                text = str(got.exception)
                self.assertIn('platforms.codeup.proxy', text)
                for word in BLAME + ('pw-SECRET-389', '127.0.0.1'): self.assertNotIn(word, text, text)
        # 带着项目令牌、代理认证失败：不改写成“项目自己的令牌无效或已过期”
        text = self.g['_mr_lookup_failed'](url, cu, self.t.platforms.MrLookupError('proxy_auth', 'diagnosis'), token_project='pt-project-SECRET-389')
        self.assertIn('platforms.codeup.proxy', text)
        self.assertNotIn('pt-project-SECRET-389', text)
        for word in BLAME: self.assertNotIn(word, text, text)


if __name__ == '__main__':
    unittest.main()
