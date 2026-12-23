"""6.9.1 proto 返工回归测试：方法层拆分预算、每轮 msgSeq、非有限值帧、审批英文回执、standalone 提示与普通文件 stdin。

Input:  app/proto_handlers.py、app/proto_channels.py、app/channels/proto_app.py、app/proto_wire.py、
        app/bridge_watch.py、scripts/proto_proxy.py；test_accept_flow.Inst 的临时实例；tests/test_proto_cli.py 的假服务和假实例
Output: unittest 结果
Pos:    tests/ 下按功能放的回归测试（#385 返工）。不连 IM、不调真模型；A1–A4 各一条，改回旧实现必红。
"""
import ast
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_proto_cli as C  # noqa: E402
import test_proto_wire as W  # noqa: E402
from app import proto_handlers as PH  # noqa: E402
from app import proto_wire as PW  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "scripts" / "proto_proxy.py"


def app_only(cfg):
    """只让 app 渠道起作用：飞书、企微都关掉，纯 app 实例。"""
    cfg['channels'].setdefault('app', {})
    cfg['channels']['app'].update({'enabled': True, 'owner_id': 'app_owner_test'})
    cfg['channels']['wecom']['enabled'] = False
    cfg['channels']['feishu']['enabled'] = False


def load_file(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ProtoPolish691Test(unittest.TestCase):
    def load_watch(self, bridge):
        """按实例的 bridge_watch.py 现装一份，把 br 指到实例的 bridge 上（和 bridge.py 的 _part 同一形状）。"""
        spec = importlib.util.spec_from_file_location('yb_watch_691_probe', str(Path(bridge.__file__).with_name('bridge_watch.py')))
        mod = importlib.util.module_from_spec(spec)
        mod.br = bridge
        spec.loader.exec_module(mod)
        return mod

    def test_proto_handlers_split_and_line_budget(self):
        """A1：proto_handlers.py <= 460 行且带 Input/Output/Pos 文件头、无死名；proto_channels.py <= 300 行；配置零回显与原子回滚不变。"""
        handlers = ROOT / 'app' / 'proto_handlers.py'
        text = handlers.read_text(encoding='utf-8')
        self.assertLessEqual(len(text.splitlines()), 460, '拆分后 proto_handlers.py 必须 <= 460 行')
        tree = ast.parse(text)
        doc = ast.get_docstring(tree) or ''
        for field in ('Input:', 'Output:', 'Pos:'):
            self.assertIn(field, doc, '文件头顶部要有 %s' % field)
        self.assertIn('proto_channels.py', doc, '文件头要说明渠道配置已拆入 proto_channels.py')
        assigned = set()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                assigned.update(t.id for t in node.targets if isinstance(t, ast.Name))
        self.assertNotIn('_PATH_KEYS', assigned, '_PATH_KEYS 已随拆分删掉，不再是 proto_handlers 的模块名')
        self.assertNotIn('_SNAP_UNSET', assigned, '_SNAP_UNSET 是死名')
        channels = ROOT / 'app' / 'proto_channels.py'
        self.assertLessEqual(len(channels.read_text(encoding='utf-8').splitlines()), 300,
                             'proto_channels.py 必须 <= 300 行')

        e = A.Inst(self, cfg_patch=app_only)
        h = PH.ProtoHandlers(e.b, PW.EventHub())
        plain = 'TOP-SECRET-PLAIN-691'
        res = h.dispatch('bot.channels.configure',
                         {'channel': 'app', 'patch': {'stream_reply': False, 'app_secret': plain}}, threading.Event())
        self.assertTrue(res['ok'], res)
        self.assertNotIn(plain, json.dumps(res, ensure_ascii=False), '密钥明文不能回显')
        self.assertTrue(res['secretFingerprints']['app_secret'].startswith('sha256:'), res)
        cfg_path = os.path.join(e.inst, 'config.json')
        with open(cfg_path, encoding='utf-8') as f:
            before_bad = f.read()
        with self.assertRaises(PW.YcpError) as cm:
            h.dispatch('bot.channels.configure',
                       {'channel': 'app', 'patch': {'stream_reply': True, 'app_secret': '   '}}, threading.Event())
        self.assertEqual(-32602, cm.exception.code, cm.exception)
        with open(cfg_path, encoding='utf-8') as f:
            self.assertEqual(before_bad, f.read(), '坏补丁不得半截改写 config.json')

        app_obj = e.b.channels.get('app')
        app_obj._write_credentials = mock.Mock(side_effect=ValueError('cannot write credentials'))
        with open(cfg_path, encoding='utf-8') as f:
            before_writer = f.read()
        with self.assertRaises(PW.YcpError) as cm2:
            h.dispatch('bot.channels.configure',
                       {'channel': 'app', 'patch': {'stream_reply': True, 'app_secret': 'new-secret-691'}},
                       threading.Event())
        self.assertEqual(-32602, cm2.exception.code, cm2.exception)
        with open(cfg_path, encoding='utf-8') as f:
            self.assertEqual(before_writer, f.read(), '写凭据失败不得改 config.json')
        self.assertFalse(app_obj.cfg.get('stream_reply'))
        self.assertEqual(plain, e.t.psecrets.get_secret(e.t._me(), '_channel_app', 'app_secret'), 'writer 失败后旧密钥要还原')

    def test_app_channel_seq_monotonic_across_over_512_turns_and_unknown_key_lists_allowed(self):
        """A2：600+ 普通轮后 send:<chat>/user:<user> 绝不重用 1，新普通轮仍从 1 起；8 线程 0.2ms 满表并发淘汰零异常/零重号、全新轮首号恒为 1；未知配置键报错列明合法键。"""
        e = A.Inst(self, cfg_patch=app_only)
        ch = e.b.channels.get('app')
        events = []
        ch.bind_emitter(events.append)
        ch.bind_history(lambda rec: None)
        self.assertEqual(1, ch.stream_reply({'channel': 'app', 'turn_id': 'turn-old'}).msg_seq, '普通轮从 msgSeq 1 起')
        for i in range(1, 651):
            self.assertEqual(1, ch.stream_reply({'channel': 'app', 'turn_id': 'turn-%d' % i}).msg_seq,
                             '每个新普通轮都要从 msgSeq 1 起')
            self.assertTrue(ch.send('chat-691', '你好'), 'send 要能投递')
            self.assertTrue(ch.send_user('user-691', '你好'), 'send_user 要能投递')
        send_seqs = [ev['msgSeq'] for ev in events if ev['turnId'] == 'send:chat-691']
        user_seqs = [ev['msgSeq'] for ev in events if ev['turnId'] == 'user:user-691']
        self.assertEqual(list(range(1, 651)), send_seqs, 'send:<chat> 跨 650 轮不能淘汰后回绕重用 1')
        self.assertEqual(list(range(1, 651)), user_seqs, 'user:<user> 跨 650 轮不能淘汰后回绕重用 1')
        self.assertEqual(2, ch.stream_reply({'channel': 'app', 'turn_id': 'turn-old'}).msg_seq,
                         '被淘汰的普通轮再来一条不能重发 msgSeq 1（客户端按幂等会丢掉）')
        self.assertEqual(1, ch.stream_reply({'channel': 'app', 'turn_id': 'turn-651'}).msg_seq,
                         '淘汰只针对老键，新普通轮照样从 1 起')

        # 8 线程、0.2ms 切换间隔的满表淘汰并发压测（跨越 512 阈值）：零异常、同轮严格唯一递增、
        # 全新普通轮首号恒为 1、send:<chat>/user:<user> 跨轮会话键绝不回绕重用 1。
        class SlowSeqDict(dict):
            """插入后在淘汰前、迭代取值前各让出一次 GIL：没串行保护的旧实现会看到表在迭代中被改，必抛 RuntimeError。"""
            def setdefault(self, key, default=None):
                out = super().setdefault(key, default)
                time.sleep(0.0002)
                return out
            def __iter__(self):
                it = super().__iter__()
                while True:
                    time.sleep(0.0002)
                    try: k = next(it)
                    except StopIteration: return
                    yield k
        bare = type(ch)(types.SimpleNamespace(), {})
        bare._seqs = SlowSeqDict()
        self.assertEqual(1, bare._next_seq('race-evict-me'), '淘汰前的普通轮从 1 起')
        threads_n, rounds = 8, 120
        shared = 'race-shared-turn'
        results = [[] for _ in range(threads_n)]
        errors = []
        start = threading.Barrier(threads_n)
        def stress(tid):
            rows = results[tid]
            try:
                start.wait(10)
                for i in range(rounds):
                    rows.append(('new', bare._next_seq('race-new-%d-%d' % (tid, i))))
                    rows.append(('shared', bare._next_seq(shared)))
                    rows.append(('send', bare._next_seq('send:race-chat')))
                    rows.append(('user', bare._next_seq('user:race-user')))
            except BaseException as exc:
                errors.append(exc)
        old_interval = sys.getswitchinterval()
        try:
            sys.setswitchinterval(0.0002)
            threads = [threading.Thread(target=stress, args=(i,)) for i in range(threads_n)]
            for t in threads: t.start()
            for t in threads: t.join(30)
        finally:
            sys.setswitchinterval(old_interval)
        self.assertEqual([], [t for t in threads if t.is_alive()], '并发压测线程不得卡死')
        self.assertEqual([], errors, '满表并发淘汰不得抛 RuntimeError/KeyError 等异常: %r' % (errors,))
        by_kind = {}
        for rows in results:
            for kind, seq in rows:
                by_kind.setdefault(kind, []).append(seq)
        total = threads_n * rounds
        self.assertEqual([1] * total, by_kind['new'], '全新普通轮首号恒为 1，不能重复也不能跳号')
        self.assertEqual(list(range(1, total + 1)), sorted(by_kind['shared']), '同一轮并发序号必须严格唯一递增')
        for kind in ('send', 'user'):
            self.assertEqual(1, by_kind[kind].count(1), '%s 只能出现一次 msgSeq 1' % kind)
            self.assertEqual(list(range(1, total + 1)), sorted(by_kind[kind]),
                             '%s 跨 %d 次并发投递必须严格递增，绝不回绕重用 1' % (kind, total))
        self.assertEqual(2, bare._next_seq('race-evict-me'),
                         '满表淘汰后的普通轮再来一条不能重发 msgSeq 1')
        with self.assertRaises(ValueError) as cm:
            ch.apply_configure({'bogus': 1})
        msg = str(cm.exception)
        self.assertIn('unsupported app config key', msg)
        for key in ('enabled', 'owner_id', 'stream_reply'):
            self.assertIn(key, msg, '未知配置键的报错要列明合法键')

    def test_wire_rejects_nonfinite_id_and_version_error_states_1x(self):
        """A3：id 为 NaN 的帧显式回 -32700；protocolVersion "2.0" 的报错含 "1.x"。"""
        conn = W.Conn(self, PW.EventHub())
        self.addCleanup(conn.close)
        conn.ready()
        self.assertNotIn('error', conn.initialize())
        conn.send_raw(b'{"jsonrpc":"2.0","id":NaN,"method":"ycp/ping"}\n')
        try:
            err = conn.read()
        except OSError as exc:
            self.fail('id 为 NaN 的帧没回错误帧（等到超时）：%r' % (exc,))
        self.assertIn('error', err, err)
        self.assertIsNone(err.get('id'), '解析失败时 id 只能回 null，不能把 NaN 原样带回来')
        self.assertEqual(-32700, err['error']['code'], err)
        self.assertEqual('PARSE_ERROR', err['error']['data']['code'], err)
        conn.request(2, 'ycp/ping')
        self.assertTrue(conn.read()['result']['pong'], '坏帧之后连接还能用')
        conn.request(3, 'initialize', protocolVersion='2.0')
        bad = conn.read()['error']
        self.assertEqual(-32001, bad['code'], bad)
        self.assertIn('1.x', bad['message'], '不支持的版本要说明只支持 1.x')

    def test_client_session_eof_waits_for_inflight_bot_replies_20_rounds(self):
        """真实 ClientSession 批量收 initialize + 3 条 bot.* 后立即 EOF：等完在途 handler 回帧再关连接，连跑 20 轮零丢帧。"""
        def slow_dispatch(method, params, cancel_event):
            if method.startswith("bot."):
                time.sleep(0.03)
                return {"ok": True, "method": method}
            return W.ok_dispatcher(method, params, cancel_event)

        for round_no in range(20):
            conn = W.Conn(self, PW.EventHub(), dispatcher=slow_dispatch)
            try:
                batch = b"".join(W.frame({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
                                 for rid, method, params in (
                                     (1, "initialize", {"protocolVersion": "1.0"}),
                                     (2, "bot.snapshot", {}),
                                     (3, "bot.status", {}),
                                     (4, "bot.agents.discover", {})))
                conn.send_raw(batch)
                conn.in_cli.shutdown(socket.SHUT_WR)
                ready = conn.read()
                self.assertEqual("ycp/ready", ready.get("method"), (round_no, ready))
                replies = [conn.read() for _ in range(4)]
                by_id = {msg.get("id"): msg for msg in replies}
                self.assertEqual({1, 2, 3, 4}, set(by_id), (round_no, replies))
                for msg in replies:
                    self.assertNotIn("error", msg, (round_no, msg))
                self.assertEqual("1.0", by_id[1]["result"]["protocolVersion"], (round_no, by_id[1]))
                for rid, method in ((2, "bot.snapshot"), (3, "bot.status"), (4, "bot.agents.discover")):
                    self.assertEqual({"ok": True, "method": method}, by_id[rid]["result"], (round_no, by_id))
                self.assertEqual(b"", conn.writer.readline(), (round_no, "回帧发完后服务端应关闭连接"))
            finally:
                conn.close()

    def test_approvals_decide_not_found_english_and_standalone_stderr_notice_and_member_sync_dedup(self):
        """A4：审批缺失回英文；--standalone 命中活服务只在 stderr 提示；普通文件 stdin 不崩；并发成员同步只广播一次。"""
        e = A.Inst(self, cfg_patch=app_only, lead=True)
        h = PH.ProtoHandlers(e.b, PW.EventHub())
        with self.assertRaises(PW.YcpError) as cm:
            h.dispatch('bot.approvals.decide', {'approvalId': 'no-such-691', 'decision': 'allow_once'}, threading.Event())
        self.assertEqual(-32002, cm.exception.code, cm.exception)
        self.assertEqual('approval not found', cm.exception.message, '协议回执固定英文，不跟实例语言走')

        tmp = Path(tempfile.mkdtemp(prefix='yb-proto-691-'))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        instance, marker = C._make_instance(tmp)
        os.chmod(instance / 'state', 0o755)
        server = C.MockProtoServer(instance / 'state' / 'proto.sock')
        self.addCleanup(server.close)
        proxy = load_file(PROXY, 'yb_proto_proxy_691_probe')
        attached = C._run_proxy(instance, b'{"id":691}\n', '--standalone')
        self.assertEqual(0, attached.returncode, attached.stderr)
        self.assertEqual([b'{"id":691}', b'{"eof":true}'], attached.stdout.splitlines(), 'stdout 只能有协议字节')
        notice = proxy._M['attached'].format(path=str(instance / 'state' / 'proto.sock'))
        self.assertIn(notice.encode(), attached.stderr, '--standalone 命中活服务要把 _M 的提示打进 stderr')
        self.assertFalse(marker.exists(), '命中活服务时绝不再加载实例 bridge 起第二份')

        req = tmp / 'req.jsonl'
        req.write_bytes(b'{"id":692}\n')
        with open(req, 'rb') as f:   # stdin 重定向成普通文件：selectors 注册会抛 PermissionError
            redir = subprocess.run([sys.executable, str(PROXY), '--instance', str(instance)],
                                   stdin=f, capture_output=True, timeout=20)
        self.assertEqual(0, redir.returncode, redir.stderr)
        self.assertNotIn(b'PermissionError', redir.stderr, '普通文件 stdin 不能甩 Traceback')
        self.assertNotIn(b'Traceback', redir.stderr)
        self.assertEqual([b'{"id":692}', b'{"eof":true}'], redir.stdout.splitlines(), '逐块读完文件后照样等回包')

        watch = self.load_watch(e.b)
        rows = [{'id': 'm-691', 'displayName': '甲', 'role': 'member', 'project': 'proj', 'line': '',
                 'harness': 'claude', 'model': 'm', 'status': 'active'}]

        class FakeProto:
            def __init__(self):
                self.handlers, self.events = self, []

            def members_list(self):
                return {'members': [dict(r) for r in rows]}

            def emit_member_updated(self, payload):
                time.sleep(0.05)   # 让并发的另一条先读到旧基线，不靠抢 GIL 碰巧红
                self.events.append(dict(payload))

        fake = FakeProto()
        saved = e.b.PROTO
        e.b.PROTO = fake
        try:
            watch._proto_member_sync()   # 先记基线
            self.assertEqual([], fake.events, '第一次同步只记基线不广播')
            rows[0]['displayName'] = '乙'
            threads = [threading.Thread(target=watch._proto_member_sync) for _ in range(4)]
            for th in threads: th.start()
            for th in threads: th.join(10)
            self.assertEqual(1, len(fake.events), '并发成员同步只许广播一次: %r' % (fake.events,))
            self.assertEqual(('m-691', 'updated'), (fake.events[0]['memberId'], fake.events[0]['action']))
        finally:
            e.b.PROTO = saved


if __name__ == '__main__':
    unittest.main()
