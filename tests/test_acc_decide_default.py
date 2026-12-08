"""判断后端缺省的验收测试：配置里没写 decide.backend 时用 rules（本机规则，不联网），代码缺省和 app/config.example.json 一致；
已经写了 backend 的实例照旧用它；选了 jev/openai/haiku 但钥匙读不出：这一次退回 rules 判断，不报错不卡住，日志记一行原因，
主人 /status 看到“判断后端 X 没配钥匙，现在用本机规则”和钥匙文件放哪；外部后端超时或出错照旧退回，不把异常类名发进 IM。

Input:  test_accept_flow.Inst 的临时实例（HOME、钥匙文件都在临时目录里）；外部后端要么指向本机回环上没人听的端口，要么是本机回环上的假服务
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写、只走公开入口（decide 模块的判断函数 decide/conf、服务命令 /status），不联网，不跑真的 Claude。

对接口的假设（约定没写死、这里按常理定的）：
1. “用 rules 判断”看的是结果：和显式写 backend: rules 判出来的选项、概率一样（后端名字取自 docs/config.md）。
2. “读不出钥匙”有两种：文件不存在；路径是个目录（打不开）。
3. haiku 的钥匙是机器上装好的 Claude（用它自己的登录）：PATH 上找不到 claude 就算没配钥匙。
4. /status 那一句按“退回过一次之后”看：先经判断函数退回一次，主人再发 /status。
5. 安装向导新建实例的配置以 app/config.example.json 为底（scripts/setup.py 的 make_config），所以核对模板这一份和实例里生成的那一份。
"""
import http.server
import json
import os
import re
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

KEY = 'sk-fake-key-for-tests-0000'
DEAD = 'http://127.0.0.1:1/'          # 本机回环上没人听的端口：连上去立刻被拒，不出机器
OPTS = ['叫醒', '不用']
FACTS = ['某甲 10:01：这个接口为什么要限流？', '某甲 10:01：今天食堂不错']
EXTERNAL = ('jev', 'openai')
CLASS_NAME = re.compile(r'\b\w*(?:Error|Exception|Timeout)\b')   # 异常类名的样子：URLError、HTTPError、TimeoutError……
JEV_OK = {'answers': {'q': {'noul': 0.97}}, 'usage': {'input_tokens': 1234}}
OPENAI_OK = {'choices': [{'message': {'content': '0.07'}}], 'usage': {'prompt_tokens': 99}}


class Stub(http.server.ThreadingHTTPServer):
    """本机回环上的假后端：记下收到的请求，按 script 里排好的 (状态码, 回复, 先睡几秒) 依次回。"""
    daemon_threads = True

    def __init__(self):
        self.seen, self.script = [], []
        super().__init__(('127.0.0.1', 0), Handler)

    @property
    def url(self): return f'http://127.0.0.1:{self.server_port}/'

    def next(self, code, payload, sleep=0):
        """排一个回复，返回服务的地址。"""
        self.script.append((code, payload, sleep)); return self.url


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.server.seen.append((self.path, self.headers.get('Authorization'), json.loads(body or b'{}')))
        code, payload, sleep = self.server.script.pop(0) if self.server.script else (200, {}, 0)
        if sleep: time.sleep(sleep)                  # 回得比客户端的超时晚：客户端先超时
        data = json.dumps(payload).encode()
        try:
            self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)
        except OSError: pass                         # 客户端已经超时走了
    def log_message(self, *a): pass


class Base(unittest.TestCase):
    DECIDE = {}   # 写进实例配置 decide 一节的补丁；没补的就是模板那一份

    def setUp(self):
        self.e = A.Inst(self, cfg_patch=lambda c: c.update(language='zh'))
        self.b, self.dm = self.e.b, self.e.b.dm
        self.keys = self.e.base / 'keys'; self.keys.mkdir(exist_ok=True)   # 钥匙文件只放临时目录
        self.key = self.keys / 'jev-api-key'; self.key.write_text(KEY + '\n', encoding='utf-8')
        self.missing = self.keys / 'no-such-key'

    def start_stub(self):
        s = Stub(); t = threading.Thread(target=s.serve_forever, daemon=True); t.start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown); self.addCleanup(t.join, 5)
        return s

    def by_rules(self, facts):
        """显式写 backend: rules 的判断结果：约定里“本机规则”的参照。"""
        return self.dm.decide('ambient', facts, OPTS, {'backend': 'rules'})

    def assert_rules(self, got, ref, msg=''):
        """got 是“用本机规则判”的结果：和显式 rules 的选项、概率一样，自己没出错。"""
        self.assertEqual((ref['error'], ref['option']), ('', OPTS[0] if (ref['p'] or 0) >= 0.3 else OPTS[1]), '参照（显式 rules）正常给出了选项')
        self.assertEqual((got['option'], got['p']), (ref['option'], ref['p']), msg)
        self.assertEqual(got['error'], '', msg)

    def no_exception_name(self, text, msg=None):
        self.assertIsNone(CLASS_NAME.search(text or ''), msg or f'发进 IM 的文字里有异常类名：{text}')

    def status(self): return self.b.service_command(self.e.ev('/status'))   # 主人私聊里发 /status


class DefaultTest(Base):
    """约定 1：没写 backend 用 rules；代码缺省和模板一致。"""

    def test_no_backend_judges_by_rules_without_key(self):
        """配置里没有 backend：不找钥匙、不联网，判出来和 rules 一样。"""
        for facts in FACTS:
            for cfg in ({}, {'key_file': str(self.missing), 'url': DEAD}, {'enabled': True, 'points': {'ambient': 'shadow'}, 'timeout': 1}):
                with self.subTest(facts=facts, cfg=cfg):
                    t0 = time.time(); got = self.dm.decide('ambient', facts, OPTS, dict(cfg))
                    self.assert_rules(got, self.by_rules(facts)); self.assertLess(time.time() - t0, 5, '不卡住')

    def test_template_decide_section_needs_no_key(self):
        """模板（安装向导新建实例的底）和实例里生成的那一份：原样拿来判断，没有钥匙也用本机规则判出来。"""
        template = json.loads((A.APP / 'config.example.json').read_text(encoding='utf-8'))['decide']
        inst = json.loads((self.e.inst / 'config.json').read_text(encoding='utf-8'))['decide']
        for name, sec in (('config.example.json', template), ('实例的 config.json', inst)):
            with self.subTest(来源=name):
                self.assert_rules(self.dm.decide('ambient', FACTS[0], OPTS, dict(sec)), self.by_rules(FACTS[0]))


class KeptTest(Base):
    """约定 2：已经写了 backend 的老实例不变。"""

    def test_explicit_backend_is_used(self):
        """写了 jev/openai：照旧发给它（钥匙从配置的文件里读），不换成 rules。"""
        s = self.start_stub(); urls = {'jev': s.next(200, JEV_OK), 'openai': s.next(200, OPENAI_OK)}
        for backend, p in (('jev', 0.97), ('openai', 0.07)):
            with self.subTest(backend=backend):
                r = self.dm.decide('ambient', FACTS[0], OPTS, {'backend': backend, 'url': urls[backend], 'model': 'x', 'key_file': str(self.key), 'timeout': 5})
                self.assertEqual((r['error'], r['p'], r['option']), ('', p, OPTS[0] if p >= 0.3 else OPTS[1]))
                self.assertEqual(s.seen[-1][1], f'Bearer {KEY}', '钥匙从配置写的文件里读')
        self.assertEqual(len(s.seen), 2, '没有多出来的请求')

    def test_old_instance_config_not_rewritten(self):
        """老实例：配置里写着 backend（jev）。服务起来、主人看过 /status 之后，配置文件一个字没被改。"""
        f = self.e.inst / 'config.json'
        self.b.tasks.fsio.patch_json(f, {'decide': {'backend': 'jev'}})   # 实例配置照模板生成，模板的 backend 跟着约定走；老实例写的是 jev，先写上
        before = f.read_text(encoding='utf-8')
        self.assertEqual(json.loads(before)['decide']['backend'], 'jev')
        self.status()
        self.assertEqual(f.read_text(encoding='utf-8'), before, '看状态、升级都不改配置')
        self.assertEqual(json.loads(f.read_text(encoding='utf-8'))['decide'].get('backend'), 'jev', '写了的后端还在')


class MissingKeyTest(Base):
    """约定 3：选了外部后端但钥匙文件不存在或读不出：退回 rules，不报错不卡住，日志记一行原因，/status 说清楚。"""

    def cfg(self, backend, key_file): return {'backend': backend, 'url': DEAD, 'model': 'x', 'key_file': str(key_file), 'timeout': 1}

    def test_missing_key_file_falls_back_to_rules(self):
        for backend in EXTERNAL:
            for facts in FACTS:
                with self.subTest(backend=backend, facts=facts):
                    t0 = time.time(); got = self.dm.decide('ambient', facts, OPTS, self.cfg(backend, self.missing))
                    self.assert_rules(got, self.by_rules(facts)); self.assertLess(time.time() - t0, 5, '不卡住')

    def test_unreadable_key_file_falls_back_to_rules(self):
        for backend in EXTERNAL:
            with self.subTest(backend=backend):
                got = self.dm.decide('ambient', FACTS[0], OPTS, self.cfg(backend, self.keys))   # 路径是个目录：打不开
                self.assert_rules(got, self.by_rules(FACTS[0]))

    def test_haiku_without_claude_falls_back_to_rules(self):
        old = os.environ.get('PATH'); os.environ['PATH'] = A.sys_path()      # 系统目录里没有 claude（见 test_accept_flow.sys_path）
        self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        got = self.dm.decide('ambient', FACTS[0], OPTS, self.cfg('haiku', self.missing))
        self.assert_rules(got, self.by_rules(FACTS[0]))

    def test_fallback_is_logged(self):
        for backend in EXTERNAL:
            with self.subTest(backend=backend):
                with self.assertLogs('bridge', level='INFO') as seen:
                    self.dm.decide('ambient', FACTS[0], OPTS, self.cfg(backend, self.missing))
                self.assertTrue(any(backend in line for line in seen.output), f'日志里有一行原因，说是哪个后端：{seen.output}')

    def check_status(self, backend, where):
        """选了 backend、钥匙读不出：退回一次以后，主人 /status 有一句“判断后端 X 没配钥匙，现在用本机规则”，并说钥匙文件放哪（where 是允许的写法）。"""
        self.b.CFG['decide'] = dict(self.b.CFG['decide'], backend=backend, enabled=True)
        if where: self.b.CFG['decide']['key_file'] = where[0]
        self.dm.decide('ambient', FACTS[0], OPTS, self.dm.conf(self.b.CFG.get('decide'), 'ambient'))   # 先退回一次
        text = self.status()
        self.assertIn(f'判断后端 {backend} 没配钥匙，现在用本机规则', text)
        self.assertTrue(any(w in text for w in where), f'要说钥匙文件放哪（{where}）：\n{text}')
        self.no_exception_name(text)

    def test_status_tells_owner_missing_key(self):
        for backend in EXTERNAL:
            with self.subTest(backend=backend): self.check_status(backend, [str(self.missing)])

    def test_status_names_default_key_location(self):
        """没写 key_file：说的是缺省位置 ~/.config/yonty-bot/jev-api-key（原样，或临时 HOME 下展开后的路径）。"""
        self.check_status('jev', ['~/.config/yonty-bot/jev-api-key', str(self.e.home / '.config/yonty-bot/jev-api-key')])


class ExternalErrorTest(Base):
    """约定 4：外部后端超时或出错照旧退回（没有选项，不拿 rules 顶替），不把异常类名发进 IM。"""

    def test_errors_fall_back_as_before(self):
        s = self.start_stub(); told = []
        run = lambda backend, url: self.dm.decide('ambient', FACTS[0], OPTS, {'backend': backend, 'url': url, 'model': 'x', 'key_file': str(self.key), 'timeout': 1}, told.append)
        for backend in EXTERNAL:
            for kind, url in (('refused', DEAD), ('http500', s.next(500, {'error': 'boom'})), ('timeout', s.next(200, {}, sleep=2.5))):
                with self.subTest(backend=backend, kind=kind):
                    t0 = time.time(); r = run(backend, url)
                    self.assertIsNone(r['option'], '出错照旧退回：不给选项'); self.assertTrue(r['error'], '错误记在结果里')
                    self.assertLess(time.time() - t0, 10, '不卡住')
        self.assertEqual(told, [], '这几种错照旧不提醒主人')
        for backend in EXTERNAL: run(backend, s.next(402, {'error': 'unpaid'}))   # 欠费：照旧只提醒一次
        self.assertEqual(len(told), 1, '照旧只提醒一次')
        self.no_exception_name(told[0], '提醒主人的那句话')
        self.no_exception_name(self.status(), '/status')


if __name__ == '__main__': unittest.main()
