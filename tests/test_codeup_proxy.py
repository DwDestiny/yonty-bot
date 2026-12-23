"""Codeup 适配器的按域代理（platforms.codeup.proxy）：地址校验与脱敏、本机回环 HTTP/SOCKS5 桩走通 api / mr_refs / create_mr、
代理连不上/超时/认证失败的脱敏双语人话错误，以及没配代理时直连的老行为不变。

Input:  platforms.get('codeup') 的 proxy_url / git_proxy / api / mr_refs / create_mr；cfg 形如 {"platforms": {"codeup": {...}}}，
        可带顶层 language（zh/en）。回环 127.0.0.1 上现起的 HTTP 代理桩、SOCKS5 桩（只按真代理会发的字节回话，部分桩故意
        1 字节分片发应答）、临时目录里的令牌文件；不联网、不改系统代理。
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。SocksProxyTest 那组断言的是握手线上真发了什么（百分号解码后的密码、ATYP=0x03、分片读满、
        0xFF/非法 0x02/REP!=0、TLS 握手超时/断开且不泄漏 FD），不是源码里有没有写某行；代理错误那组只认消息里有没有说清原因
        和配置项、有没有漏密码和令牌，以及中英两种语言都走 tr()。
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import platforms  # noqa: E402
import platforms.codeup as codeup  # noqa: E402
from platforms.base import MrLookupError  # noqa: E402

SECRETPW = 'SECRETPW'   # 非法代理里带的密码：报错和回执里都不许出现
TOKEN = 'HOSTTOK'       # 令牌文件里的值：代理报错里也不许出现
PROXY_WORDS = {
    'invalid': {'zh': '不是有效的代理地址', 'en': 'not a valid proxy URL'},
    'unreachable': {'zh': '连不上 platforms.codeup.proxy 配的代理', 'en': 'cannot reach the proxy in platforms.codeup.proxy'},
    'target_unreachable': {'zh': '已经连上 platforms.codeup.proxy 配的代理，但无法到达目标服务器', 'en': 'cannot reach the target server'},
    'timeout': {'zh': '没有及时回话', 'en': 'did not answer in time'},
    'auth': {'zh': '拒绝了用户名/密码', 'en': 'rejected the username/password'},
    'auth_too_long': {'zh': '超过 255 字节', 'en': 'longer than 255 bytes'},
}


def _recv_exact(conn, n):
    buf = b''
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk: raise OSError('connection closed')
        buf += chunk
    return buf


def _read_request(conn):
    """读完一条 HTTP 请求（头 + Content-Length 指的正文），返回 (head, body)。"""
    data = b''
    while b'\r\n\r\n' not in data:
        chunk = conn.recv(4096)
        if not chunk: break
        data += chunk
    head, _, body = data.partition(b'\r\n\r\n')
    length = 0
    for line in head.split(b'\r\n')[1:]:
        if line.lower().startswith(b'content-length:'):
            length = int(line.split(b':', 1)[1].strip() or 0)
    while len(body) < length:
        chunk = conn.recv(4096)
        if not chunk: break
        body += chunk
    return head, body


def _http_reply(conn, body, status=200, reason='OK'):
    raw = body if isinstance(body, bytes) else body.encode()
    head = 'HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % (status, reason, len(raw))
    conn.sendall(head.encode() + raw)


def _send_fragmented(conn, data, delay=0.02):
    """1 字节分片发应答：逼客户端严格读满协议要求的字节数，不能假定一次 recv 拿全。"""
    for byte in data:
        conn.sendall(bytes([byte]))
        time.sleep(delay)


class _Server:
    """本机回环桩：一个监听 socket，每个连接一个线程跑 handler(conn, received)。received 里记收到的请求头。"""

    def __init__(self, handler):
        self.handler, self.received = handler, []
        self._threads, self._lock = [], threading.Lock()
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try: conn, _ = self.sock.accept()
            except OSError: return
            t = threading.Thread(target=self._run, args=(conn,), daemon=True)
            t.start()
            with self._lock: self._threads.append(t)

    def _run(self, conn):
        try: self.handler(conn, self.received)
        except OSError: pass
        finally:
            try: conn.close()
            except OSError: pass

    def wait(self, timeout=3.0):
        """等已接的连接处理线程都退出：测 FD 不泄漏前，服务端那一头要真的关完。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if not any(t.is_alive() for t in self._threads): return
            time.sleep(0.01)

    def close(self):
        try: self.sock.close()
        except OSError: pass


def _http_proxy(conn, received):
    received.append(_read_request(conn)[0])
    _http_reply(conn, json.dumps({'ok': True}))


def _connect_407(conn, received):
    """HTTPS 走 HTTP 代理：CONNECT 隧道回 407（不是云效接口答的）。"""
    received.append(_read_request(conn)[0])
    conn.sendall(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="t"\r\nContent-Length: 0\r\n\r\n')


def _codeup_reply(conn, received):
    """云效 OpenAPI 的最小替身：按请求行回仓库号、合并请求分支、建单结果。"""
    head, _body = _read_request(conn)
    received.append(head)
    method, path = head.split(b'\r\n', 1)[0].split(b' ')[:2]
    if method == b'POST' and path.endswith(b'/changeRequests'):
        out = {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}
    elif b'/changeRequests/' in path:
        out = {'sourceBranch': 'feat/x', 'targetBranch': 'main'}
    else:
        out = {'id': 42}
    _http_reply(conn, json.dumps(out))


def _read_socks_target(conn, seen):
    req = _recv_exact(conn, 4)
    seen['atyp'] = req[3]
    if req[3] == 1: seen['host'] = _recv_exact(conn, 4)
    elif req[3] == 4: seen['host'] = _recv_exact(conn, 16)
    else: seen['host'] = _recv_exact(conn, _recv_exact(conn, 1)[0])
    seen['port'] = int.from_bytes(_recv_exact(conn, 2), 'big')


def _socks5_handler(seen, fragment=False, rep=0):
    """最小 SOCKS5 服务端：greeting 有 0x02 就选账号密码、否则无认证；记下账号密码和 CONNECT 的地址类型；
    然后变成 HTTP 服务端回一条 JSON。fragment=True 时所有应答 1 字节分片发。rep!=0 模拟连不上目标。"""
    def handler(conn, _received):
        send = (lambda data: _send_fragmented(conn, data)) if fragment else conn.sendall
        ver, count = _recv_exact(conn, 2)
        methods = _recv_exact(conn, count)
        seen['version'], seen['methods'] = ver, methods
        pick = 2 if 2 in methods else 0
        send(bytes([5, pick]))
        if pick == 2:
            auth_ver = _recv_exact(conn, 1)[0]
            user = _recv_exact(conn, _recv_exact(conn, 1)[0])
            pwd = _recv_exact(conn, _recv_exact(conn, 1)[0])
            seen.update(auth_version=auth_ver, user=user, pwd=pwd)
            send(b'\x01\x00')
        _read_socks_target(conn, seen)
        send(bytes([5, rep, 0, 1]) + socket.inet_aton('127.0.0.1') + b'\x00\x00')
        if rep != 0: return
        _read_request(conn)
        _http_reply(conn, json.dumps({'ok': 'socks'}))
    return handler


def _socks5_method_reply(reply, seen):
    """只做 greeting 应答就停：用来验证 0xFF 与没给凭据却收到 0x02。记下客户端之后有没有再发字节。"""
    def handler(conn, _received):
        _ver, count = _recv_exact(conn, 2)
        seen['methods'] = _recv_exact(conn, count)
        conn.sendall(reply)
        conn.settimeout(1.0)
        try: seen['after'] = conn.recv(16)
        except (socket.timeout, TimeoutError): seen['after'] = b'<timeout>'
        except OSError: seen['after'] = b'<error>'
    return handler


SOCKS_OK = b'\x05\x00\x00\x01' + socket.inet_aton('127.0.0.1') + b'\x00\x00'


def _socks5_until_connect(conn, seen):
    ver, count = _recv_exact(conn, 2)
    seen['version'], seen['methods'] = ver, _recv_exact(conn, count)
    conn.sendall(b'\x05\x00')
    _read_socks_target(conn, seen)
    conn.sendall(SOCKS_OK)


def _socks5_connect_then_close(seen):
    """CONNECT 成功后代理立即断开：客户端 TLS 握手读不到 ServerHello。"""
    def handler(conn, _received):
        _socks5_until_connect(conn, seen)
    return handler


def _socks5_connect_then_stall(seen, release):
    """CONNECT 成功后代理不回话：客户端 TLS 握手等到超时。release 由测试在客户端的调用结束后放行。"""
    def handler(conn, _received):
        _socks5_until_connect(conn, seen)
        release.wait(2.0)
    return handler


def _socks5_connect_then_garbage(seen):
    """CONNECT 成功后回非 TLS 字节：触发 ssl.SSLError。"""
    def handler(conn, _received):
        _socks5_until_connect(conn, seen)
        conn.settimeout(1.0)
        try: conn.recv(4096)
        except OSError: pass
        conn.sendall(b'not tls\r\n')
    return handler


def _stall(conn, _received):
    """接了连接但一直不回话：客户端只能等到自己定的超时。"""
    try:
        conn.recv(4096)
        time.sleep(0.5)
    except OSError:
        pass


def _deny_proxy(conn, _received):
    """HTTP 代理要认证：回 407。"""
    _read_request(conn)
    _http_reply(conn, b'denied', status=407, reason='Proxy Authentication Required')


def _closed_port():
    """本机现在空着的端口：绑一下拿号再关，代理连它必被拒。"""
    s = socket.socket(); s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]; s.close()
    return port


class CodeupProxyTest(unittest.TestCase):
    def setUp(self):
        self.cu = platforms.get('codeup')
        tmp = tempfile.TemporaryDirectory(prefix='codeup-proxy-')
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.token_file = self.tmp / 'token'
        self.token_file.write_text(TOKEN, encoding='utf-8')

    def _server(self, handler):
        srv = _Server(handler)
        self.addCleanup(srv.close)
        return srv

    def _cfg(self, proxy, api='http://api.example/oapi', lang=None):
        cfg = {'platforms': {'codeup': {'proxy': proxy, 'api': api, 'token': str(self.token_file)}}}
        if lang: cfg['language'] = lang
        return cfg

    def _fds(self):
        """当前进程打开的 FD 数：代理失败后 socket 必须关掉，不能越漏越多。"""
        return len(os.listdir('/proc/self/fd'))

    def assert_redacted(self, message, raw=None):
        """报错和回执里不许有代理密码、代理原地址和令牌。"""
        self.assertNotIn(SECRETPW, message)
        self.assertNotIn(TOKEN, message)
        if raw is not None:
            self.assertNotIn(raw, message)
        self.assertIn('platforms.codeup.proxy', message)

    def test_proxy_url_validation_and_userinfo_redaction(self):
        for proxy in ('http://127.0.0.1:8080',
                      'socks5://u:p@127.0.0.1:1080', 'socks5h://u:p%40ss@127.0.0.1:1080'):
            with self.subTest(proxy=proxy):
                cfg = {'platforms': {'codeup': {'proxy': proxy}}}
                self.assertEqual(self.cu.proxy_url(cfg), proxy)
                self.assertEqual(self.cu.git_proxy(cfg), proxy)
        bad = ('https://u:%s@127.0.0.1:8443' % SECRETPW,   # urllib 的 ProxyHandler 不和 https:// 代理做 TLS 握手：明确拒绝
               'ftp://u:%s@127.0.0.1:8080' % SECRETPW,
               'socks4://u:%s@127.0.0.1:1080' % SECRETPW,
               'http://u:%s@bad host' % SECRETPW,
               'http://u:%s@host\n:80' % SECRETPW,
               'http://u:%s@' % SECRETPW,
               'http://u:%s@127.0.0.1:notaport' % SECRETPW,
               'http://u:%s@127.0.0.1:0' % SECRETPW,
               'no-scheme')
        for lang in ('zh', 'en'):
            for proxy in bad:
                with self.subTest(lang=lang, proxy=proxy):
                    with self.assertRaises(ValueError) as cm:
                        self.cu.proxy_url({'language': lang, 'platforms': {'codeup': {'proxy': proxy}}})
                    msg = str(cm.exception)
                    self.assert_redacted(msg, proxy)
                    self.assertIn(PROXY_WORDS['invalid'][lang], msg)
                    self.assertIn('http', msg)
                    self.assertIn('socks5', msg)
                    self.assertIn('socks5h', msg)
                    self.assertNotIn('https', msg)   # 报错只列三种合法 scheme
        for cfg in ({}, {'platforms': {'codeup': {}}}, {'platforms': {'codeup': {'proxy': None}}},
                    {'platforms': {'codeup': {'proxy': '   '}}}):
            with self.subTest(cfg=cfg):
                self.assertEqual(self.cu.proxy_url(cfg), '')
                self.assertEqual(self.cu.git_proxy(cfg), '')

    def test_api_uses_local_http_proxy_without_mutating_global_opener(self):
        srv = self._server(_http_proxy)
        before = urllib.request._opener
        result = self.cu.api('GET', 'http://api.example/oapi/org/repositories/x', token='proj',
                             proxy='http://127.0.0.1:%d' % srv.port)
        self.assertEqual(result, {'ok': True})
        self.assertEqual(len(srv.received), 1)
        self.assertTrue(srv.received[0].startswith(
            b'GET http://api.example/oapi/org/repositories/x HTTP/1.1'), srv.received[0])
        self.assertIs(urllib.request._opener, before)   # 只给本次请求用，全局 opener 不动
        # HTTPS 走 HTTP 代理，CONNECT 返回 407：是代理认证失败，不是接口错，也不能归成 unreachable
        for lang in ('zh', 'en'):
            with self.subTest(lang=lang):
                deny = self._server(_connect_407)
                raw_proxy = 'http://u:%s@127.0.0.1:%d' % (SECRETPW, deny.port)
                with self.assertRaises(codeup.CodeupProxyError) as cm:
                    self.cu.api('GET', 'https://api.example/oapi/x', token='proj', cfg={'language': lang}, proxy=raw_proxy)
                err = cm.exception
                self.assertEqual(err.kind, 'auth')
                self.assert_redacted(str(err), raw_proxy)
                self.assertIn(PROXY_WORDS['auth'][lang], str(err))
                self.assertTrue(deny.received and deny.received[0].startswith(b'CONNECT api.example:443 HTTP/1.'),
                                deny.received)
                self.assertIs(urllib.request._opener, before)

    def test_api_uses_local_socks5h_proxy_with_noauth_and_userpass(self):
        cases = (
            ('socks5h://127.0.0.1:{port}', None, None, False),
            ('socks5h://127.0.0.1:{port}', None, None, True),                    # greeting 1 字节分片
            ('socks5h://u:p@127.0.0.1:{port}', b'u', b'p', False),
            ('socks5h://u%40x:p%40ss@127.0.0.1:{port}', b'u@x', b'p@ss', True),   # greeting/auth 都 1 字节分片
        )
        for template, want_user, want_pwd, fragment in cases:
            with self.subTest(proxy=template, fragment=fragment):
                seen = {}
                srv = self._server(_socks5_handler(seen, fragment=fragment))
                result = self.cu.api('GET', 'http://api.example/api', token='proj',
                                     proxy=template.format(port=srv.port))
                self.assertEqual(result, {'ok': 'socks'})
                self.assertEqual((seen['version'], seen['atyp'], seen['port']), (5, 3, 80))   # socks5h 让代理解析域名
                self.assertEqual(seen['host'], b'api.example')
                self.assertEqual(seen.get('user'), want_user)
                self.assertEqual(seen.get('pwd'), want_pwd)
                if want_user is None:
                    self.assertEqual(seen['methods'], b'\x00')   # 没配账号密码就不提认证
                else:
                    self.assertEqual(seen['methods'], b'\x00\x02')
                    self.assertEqual(seen['auth_version'], 1)
        # 超 255 字节的用户名/密码拒掉，消息里不回显
        long_secret = 'x' * 300
        for lang in ('zh', 'en'):
            for template in ('socks5h://u:%s@127.0.0.1:9', 'socks5h://%s:p@127.0.0.1:9'):
                with self.subTest(lang=lang, template=template):
                    with self.assertRaises(codeup.CodeupProxyError) as cm:
                        self.cu.api('GET', 'http://api.example/api', token='proj', cfg={'language': lang},
                                    proxy=template % long_secret)
                    err = cm.exception
                    self.assertEqual(err.kind, 'auth')
                    self.assertNotIn(long_secret, str(err))
                    self.assert_redacted(str(err))
                    self.assertIn(PROXY_WORDS['auth_too_long'][lang], str(err))
        # socks5（不带 h）照旧可用：本机解析出 IP，ATYP=0x01
        seen = {}
        srv = self._server(_socks5_handler(seen))
        result = self.cu.api('GET', 'http://127.0.0.1:8080/api', token='proj',
                             proxy='socks5://127.0.0.1:%d' % srv.port)
        self.assertEqual(result, {'ok': 'socks'})
        self.assertEqual(seen['atyp'], 1)
        self.assertEqual(seen['host'], socket.inet_aton('127.0.0.1'))
        # socks5（不带 h）本机解析不了目标主机：已经连上代理了，报目标不可达，不误报成连不上代理
        real_getaddrinfo = socket.getaddrinfo
        def fake_getaddrinfo(host, *args, **kwargs):
            if host == 'unresolved.invalid':
                raise socket.gaierror(socket.EAI_NONAME, 'Name or service not known')
            return real_getaddrinfo(host, *args, **kwargs)
        for lang in ('zh', 'en'):
            with self.subTest(case='socks5 target resolve fails', lang=lang):
                seen = {}
                srv = self._server(_socks5_handler(seen))
                before = self._fds()
                with mock.patch.object(codeup.socket, 'getaddrinfo', side_effect=fake_getaddrinfo):
                    with self.assertRaises(codeup.CodeupProxyError) as cm:
                        self.cu.api('GET', 'http://unresolved.invalid/api', token='proj', cfg={'language': lang},
                                    proxy='socks5://127.0.0.1:%d' % srv.port)
                srv.wait()
                self.assertEqual(self._fds(), before, '目标解析失败后 socket 没关（FD 泄漏）')
                err = cm.exception
                self.assertEqual(err.kind, 'unreachable')
                self.assert_redacted(str(err))
                self.assertIn(PROXY_WORDS['target_unreachable'][lang], str(err))
                self.assertEqual(seen.get('version'), 5)

        def expect_proxy_error(factory, lang, kind, word, scheme='socks5h', url='http://api.example/api'):
            seen = {}
            srv = self._server(factory(seen))
            before = self._fds()
            with self.assertRaises(codeup.CodeupProxyError) as cm:
                self.cu.api('GET', url, token='proj', cfg={'language': lang},
                            proxy=scheme + '://127.0.0.1:%d' % srv.port)
            srv.wait()
            self.assertEqual(self._fds(), before, '代理失败后 socket 没关（FD 泄漏）')
            err = cm.exception
            self.assertEqual(err.kind, kind)
            self.assert_redacted(str(err))
            self.assertIn(PROXY_WORDS[word][lang], str(err))
            return err, seen

        for lang in ('zh', 'en'):
            with self.subTest(case='0xFF', lang=lang):
                _err, seen = expect_proxy_error(lambda s: _socks5_method_reply(b'\x05\xff', s), lang, 'auth', 'auth')
                self.assertEqual(seen['after'], b'', '服务端回 0xFF 后不得发空账号空密码')
            with self.subTest(case='unexpected 0x02', lang=lang):
                _err, seen = expect_proxy_error(lambda s: _socks5_method_reply(b'\x05\x02', s), lang, 'auth', 'auth')
                self.assertEqual(seen['after'], b'', '没提供凭据却收到 0x02 时不得发空账号空密码')
            with self.subTest(case='REP!=0', lang=lang):
                expect_proxy_error(lambda s: _socks5_handler(s, rep=5), lang, 'unreachable', 'target_unreachable')
            with self.subTest(case='https disconnect', lang=lang):
                expect_proxy_error(lambda s: _socks5_connect_then_close(s), lang, 'unreachable', 'unreachable',
                                   url='https://api.example/oapi/x')
            with self.subTest(case='https timeout', lang=lang):
                release = threading.Event()
                seen = {}
                srv = self._server(_socks5_connect_then_stall(seen, release))
                before = self._fds()
                with mock.patch.object(codeup, 'TIMEOUT', 0.2):
                    with self.assertRaises(codeup.CodeupProxyError) as cm:
                        self.cu.api('GET', 'https://api.example/oapi/x', token='proj', cfg={'language': lang},
                                    proxy='socks5h://127.0.0.1:%d' % srv.port)
                release.set()
                srv.wait()
                self.assertEqual(self._fds(), before, 'TLS 握手超时后 socket 没关（FD 泄漏）')
                err = cm.exception
                self.assertEqual(err.kind, 'timeout')
                self.assert_redacted(str(err))
                self.assertIn(PROXY_WORDS['timeout'][lang], str(err))
        with self.subTest(case='https ssl error'):
            expect_proxy_error(lambda s: _socks5_connect_then_garbage(s), 'zh', 'unreachable', 'unreachable',
                               url='https://api.example/oapi/x')

    def test_mr_refs_and_create_mr_route_through_configured_proxy_and_handle_errors(self):
        link = self.cu.parse_mr_url('https://codeup.aliyun.com/org/path/repo/change/9')
        ref = platforms.ref('https://codeup.aliyun.com/org/path/repo.git')
        self.assertIsNotNone(link)
        # 1) 配了代理：mr_refs 和 create_mr 都真的走回环代理（直连 api.example 是不通的，去掉透传这条必红）
        srv = self._server(_codeup_reply)
        cfg = self._cfg('http://127.0.0.1:%d' % srv.port)
        self.assertEqual(self.cu.mr_refs(link, cfg=cfg), ('feat/x', 'main'))
        mr = self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=cfg)
        self.assertEqual((mr.number, mr.target, mr.url), ('7', 'main', 'https://codeup.example/mr/7'))
        lines = [head.split(b'\r\n', 1)[0] for head in srv.received]
        self.assertEqual(len(lines), 4, lines)
        for line in lines:
            self.assertIn(b' http://api.example/oapi/', line)   # 代理收到的是绝对 URI
        # 自定义替身（签名里没有 proxy，只有老的那几个参数）即使配了代理也不该被塞 proxy：老桩零回归
        seen = []
        def fake(method, url, body=None, token_path=''):
            seen.append(method)
            if method == 'POST': return {'localId': 7}
            if '/changeRequests/' in url: return {'sourceBranch': 'f', 'targetBranch': 'm'}
            return {'id': 42}
        self.assertEqual(self.cu.mr_refs(link, cfg=cfg, api=fake), ('f', 'm'))
        self.assertEqual(self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=cfg, api=fake).number, '7')
        self.assertEqual(seen, ['GET', 'GET', 'GET', 'POST'])
        # mock.patch.object 换掉的 5 参 api（没有 proxy）：没配代理时 kw 原样（6.9.0 行为），配了代理也不塞多余参数
        patched_seen = []
        def fake5(method, url, body=None, token_path='', token=''):
            patched_seen.append((method, token_path))
            if method == 'POST': return {'localId': 7, 'detailUrl': 'https://codeup.example/mr/7'}
            if '/changeRequests/' in url: return {'sourceBranch': 'f2', 'targetBranch': 'm2'}
            return {'id': 42}
        with mock.patch.object(self.cu, 'api', fake5):
            self.assertEqual(self.cu.mr_refs(link, cfg=self._cfg('')), ('f2', 'm2'))
            self.assertEqual(self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=self._cfg('')).number, '7')
            self.assertEqual(self.cu.mr_refs(link, cfg=cfg), ('f2', 'm2'))
            self.assertEqual(self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=cfg).number, '7')
        self.assertEqual([m for m, _t in patched_seen], ['GET', 'GET', 'GET', 'POST', 'GET', 'GET', 'GET', 'POST'])
        # **kwargs 替身能收到 proxy
        kw_seen = []
        def fake_kw(method, url, **kw):
            kw_seen.append((method, kw.get('proxy')))
            if method == 'POST': return {'localId': 7}
            if '/changeRequests/' in url: return {'sourceBranch': 'f', 'targetBranch': 'm'}
            return {'id': 42}
        self.assertEqual(self.cu.mr_refs(link, cfg=cfg, api=fake_kw), ('f', 'm'))
        self.assertEqual(kw_seen, [('GET', cfg['platforms']['codeup']['proxy']),
                                   ('GET', cfg['platforms']['codeup']['proxy'])])
        # 2) 非法配置：说清是 platforms.codeup.proxy 坏了，中英都走 tr()，不回显地址和密码
        bad_url = 'ftp://u:%s@127.0.0.1:8080' % SECRETPW
        for lang in ('zh', 'en'):
            with self.subTest(case='invalid', lang=lang):
                bad = self._cfg(bad_url, lang=lang)
                with self.assertRaises(MrLookupError) as cm:   # MrLookupError 是 ValueError
                    self.cu.mr_refs(link, cfg=bad)
                self.assertEqual(cm.exception.why, 'proxy_invalid')   # 代理配置坏了是专用原因码，不再混成 unknown
                self.assert_redacted(str(cm.exception), bad_url)
                self.assertIn(PROXY_WORDS['invalid'][lang], str(cm.exception))
                with self.assertRaises(SystemExit) as cm:
                    self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=bad)
                self.assert_redacted(str(cm.exception), bad_url)
                self.assertIn(PROXY_WORDS['invalid'][lang], str(cm.exception))
        # 3) 代理连不上
        dead_url = 'http://127.0.0.1:%d' % _closed_port()
        for lang in ('zh', 'en'):
            with self.subTest(case='dead', lang=lang):
                dead = self._cfg(dead_url, lang=lang)
                with self.assertRaises(MrLookupError) as cm:
                    self.cu.mr_refs(link, cfg=dead)
                self.assertEqual(cm.exception.why, 'proxy_unreachable')   # 代理连不上不说成平台连不上（offline）
                self.assert_redacted(str(cm.exception), dead_url)
                self.assertIn(PROXY_WORDS['unreachable'][lang], str(cm.exception))
                with self.assertRaises(SystemExit) as cm:
                    self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=dead)
                self.assert_redacted(str(cm.exception), dead_url)
                self.assertIn(PROXY_WORDS['unreachable'][lang], str(cm.exception))
        # 4) 代理超时：回环桩接了不回话，把等回话的时间调小，测真超时
        stall = self._server(_stall)
        slow_url = 'http://127.0.0.1:%d' % stall.port
        for lang in ('zh', 'en'):
            with self.subTest(case='timeout', lang=lang):
                slow = self._cfg(slow_url, lang=lang)
                with mock.patch.object(codeup, 'TIMEOUT', 0.2):
                    with self.assertRaises(MrLookupError) as cm:
                        self.cu.mr_refs(link, cfg=slow)
                    self.assertEqual(cm.exception.why, 'proxy_timeout')
                    self.assert_redacted(str(cm.exception), slow_url)
                    self.assertIn(PROXY_WORDS['timeout'][lang], str(cm.exception))
                    with self.assertRaises(SystemExit) as cm:
                        self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=slow)
                    self.assert_redacted(str(cm.exception), slow_url)
                    self.assertIn(PROXY_WORDS['timeout'][lang], str(cm.exception))
        # 5) 代理认证失败（HTTP 407）
        deny = self._server(_deny_proxy)
        deny_url = 'http://u:%s@127.0.0.1:%d' % (SECRETPW, deny.port)
        for lang in ('zh', 'en'):
            with self.subTest(case='407', lang=lang):
                denied = self._cfg(deny_url, lang=lang)
                with self.assertRaises(MrLookupError) as cm:
                    self.cu.mr_refs(link, cfg=denied)
                self.assertEqual(cm.exception.why, 'proxy_auth')   # 代理要认证不是个人令牌坏了（auth）
                self.assert_redacted(str(cm.exception), deny_url)
                self.assertIn(PROXY_WORDS['auth'][lang], str(cm.exception))
                with self.assertRaises(SystemExit) as cm:
                    self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=denied)
                self.assert_redacted(str(cm.exception), deny_url)
                self.assertIn(PROXY_WORDS['auth'][lang], str(cm.exception))
        # 6) socks5h + https：CONNECT 成功后代理立即断开 -> offline；代理不回话 -> timeout
        for lang in ('zh', 'en'):
            with self.subTest(case='socks https disconnect', lang=lang):
                srv = self._server(_socks5_connect_then_close({}))
                cfg = self._cfg('socks5h://127.0.0.1:%d' % srv.port, api='https://api.example/oapi', lang=lang)
                with self.assertRaises(MrLookupError) as cm:
                    self.cu.mr_refs(link, cfg=cfg)
                self.assertEqual(cm.exception.why, 'proxy_unreachable')
                self.assert_redacted(str(cm.exception))
                self.assertIn(PROXY_WORDS['unreachable'][lang], str(cm.exception))
                with self.assertRaises(SystemExit) as cm:
                    self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=cfg)
                self.assert_redacted(str(cm.exception))
                self.assertIn(PROXY_WORDS['unreachable'][lang], str(cm.exception))
        for lang in ('zh', 'en'):
            with self.subTest(case='socks https timeout', lang=lang):
                release = threading.Event()
                srv = self._server(_socks5_connect_then_stall({}, release))
                cfg = self._cfg('socks5h://127.0.0.1:%d' % srv.port, api='https://api.example/oapi', lang=lang)
                with mock.patch.object(codeup, 'TIMEOUT', 0.2):
                    with self.assertRaises(MrLookupError) as cm:
                        self.cu.mr_refs(link, cfg=cfg)
                    self.assertEqual(cm.exception.why, 'proxy_timeout')
                    self.assert_redacted(str(cm.exception))
                    self.assertIn(PROXY_WORDS['timeout'][lang], str(cm.exception))
                    with self.assertRaises(SystemExit) as cm:
                        self.cu.create_mr(ref, 'bot/x', '', '标题', '正文', cfg=cfg)
                    self.assert_redacted(str(cm.exception))
                    self.assertIn(PROXY_WORDS['timeout'][lang], str(cm.exception))
                release.set()
                srv.wait()


if __name__ == '__main__':
    unittest.main()
