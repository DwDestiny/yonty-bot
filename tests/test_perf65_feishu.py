"""perf65 飞书链路：首块合卡、异步最新优先推流、网关恢复通知、sender_name 走网关、history 带 since_ids 和正面压缩文案。

Input:  test_accept_flow.Inst 的临时实例（假 lark-cli / 假智能体），不连真飞书
Output: unittest 结果
Pos:    行为测试；网关并发和增量连续性在 app/channels/feishu_gateway/test/gateway.test.mjs
"""
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
import test_accept_flow as A  # noqa: E402


class FeishuPerfTest(unittest.TestCase):
    def stream_channel(self, e, gw):
        b = e.b
        b.feishu_gateway_call = gw
        b.feishu_gateway_running = lambda: True
        ch = b.channels.get('feishu')
        ch.using_gateway = lambda: True
        return b, ch

    def test_first_chunk_coalesced_into_stream_start(self):
        """首次 push 的可见文本直接随 stream_start 发出：只有一次 stream_start，0 次冗余 stream_push。"""
        e = Inst(self)
        ops = []
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_start': return True, {'stream_id': 'st_perf', 'message_id': 'om_perf', 'card_id': 'card_perf'}, ''
            return True, {}, ''
        b, ch = self.stream_channel(e, gw)
        ev = e.ev('你好')
        rs = ch.stream_reply(ev, False)
        self.assertTrue(rs.push('hello'))
        self.assertEqual(['stream_start'], [x['op'] for x in ops])
        self.assertEqual('hello', ops[0]['text'], '首块文本合进 stream_start，不再先发空卡')
        self.assertEqual('hello', rs.text)
        self.assertGreater(rs.last_push, 0)
        self.assertTrue(rs.finish('hello'), '收尾和首块相同：不再重复推同一内容')
        self.assertEqual([], [x for x in ops if x['op'] == 'stream_push'], '整轮没有冗余 stream_push')
        self.assertEqual('stream_end', ops[-1]['op'])

    def test_rapid_increments_async_latest_wins_and_finish_flushes_final(self):
        """推流进行中的快速增量不阻塞主控线程、自动合并成最新快照；finish 等后台收尾后同步推最终全文再 stream_end。"""
        e = Inst(self)
        ops = []
        first_push_started, release_first = threading.Event(), threading.Event()
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_start': return True, {'stream_id': 'st_perf', 'message_id': 'om_perf', 'card_id': 'card_perf'}, ''
            if cmd['op'] == 'stream_push' and cmd.get('content') == 'ab':
                first_push_started.set()
                release_first.wait(5)
            return True, {}, ''
        b, ch = self.stream_channel(e, gw)
        ev = e.ev('你好')
        rs = ch.stream_reply(ev, False)
        rs.THROTTLE_SECONDS, rs.THROTTLE_CHARS = 0, 0
        self.assertTrue(rs.push('a'))
        self.assertTrue(rs.push('ab'))
        self.assertTrue(first_push_started.wait(3), '后台线程开始推第一帧增量')
        t0 = time.monotonic()
        self.assertTrue(rs.push('abc'))
        self.assertTrue(rs.push('abcd'))
        self.assertLess(time.monotonic() - t0, 0.5, '主控线程只更新合并槽，不等 HTTP 往返')
        result = {}
        def do_finish():
            result['out'] = rs.finish('abcdef')
        th = threading.Thread(target=do_finish, daemon=True)
        th.start()
        time.sleep(0.1)
        self.assertNotIn('stream_end', [x['op'] for x in ops], '后台推送未释放前 finish 不关流式')
        release_first.set()
        th.join(5)
        self.assertFalse(th.is_alive())
        self.assertTrue(result.get('out'))
        pushes = [x['content'] for x in ops if x['op'] == 'stream_push']
        self.assertEqual(['ab', 'abcd', 'abcdef'], pushes, '中间帧 abc 被最新快照 abcd 合并跳过；最终全文同步推完')
        self.assertEqual('stream_end', ops[-1]['op'])
        self.assertTrue(rs.closed)

    def test_gateway_note_recovery_waits_for_ws_ready_and_notifies_owner_once(self):
        """正常启动不打扰；先报不可用写记事；凭据补齐但还没 ws_ready 不算恢复，不清记事也不发恢复私聊；
        主应用 ws_ready 后才清掉记事并向主人私聊一次 gw-recovered-*，再次 ws_ready 不重复。"""
        e = Inst(self)
        b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        (state / 'feishu-credentials.json').write_text(json.dumps({'app_id': 'cli_x', 'app_secret': 'sec_x'}), encoding='utf-8')
        A.fill_gateway_deps(e.inst)
        posts = []
        old_post, old_reason = b.owner_post, b.feishu_gateway_unavailable_reason
        b.owner_post = lambda ch, text, key=None, **kw: posts.append((ch, text, key)) or 'om_x'
        note_file = state / 'feishu-gateway-note.json'
        try:
            b.feishu_gateway_note_unavailable()
            self.assertEqual([], posts, '正常启动不打扰主人')
            self.assertFalse(note_file.exists() and json.loads(note_file.read_text()).get('key'))

            b.feishu_gateway_unavailable_reason = lambda: ('no-credentials', str(state / 'feishu-credentials.json'))
            b.feishu_gateway_note_unavailable()
            self.assertEqual(1, len(posts))
            self.assertEqual('gw-unavailable-no-credentials', posts[0][2])
            self.assertEqual('no-credentials', json.loads(note_file.read_text()).get('key'))
            posts.clear()

            b.feishu_gateway_unavailable_reason = old_reason
            b.feishu_gateway_note_unavailable()
            self.assertEqual([], posts, '配置/依赖齐了但长连接还没 ws_ready：不算恢复，不私聊')
            self.assertEqual('no-credentials', json.loads(note_file.read_text()).get('key'), '还没 ws_ready 不清旧记事')

            b.feishu_gateway_note_recovered()
            self.assertEqual(1, len(posts), '主应用 ws_ready 后才发一次恢复私聊')
            self.assertEqual('gw-recovered-no-credentials', posts[0][2])
            self.assertEqual(b.channels.owner_default(), posts[0][0])
            self.assertEqual(b.tasks.tr('gateway.recovered_dm'), posts[0][1])
            self.assertIn('飞书共享网关已恢复', posts[0][1])
            self.assertEqual({}, json.loads(note_file.read_text()), '恢复后清掉旧不可用记事')
            b.feishu_gateway_note_recovered()
            self.assertEqual(1, len(posts), '再次 ws_ready 不重复发恢复通知')
        finally:
            b.owner_post, b.feishu_gateway_unavailable_reason = old_post, old_reason

    def test_gateway_fallback_note_leads_to_recovered_notice_after_ws_ready(self):
        """运行期连续急退退回 lark-cli 时写 fallback 记事；下次主应用 ws_ready 才清掉并发一次 gw-recovered-fallback。"""
        e = Inst(self)
        b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        note_file = state / 'feishu-gateway-note.json'
        note_file.write_text(json.dumps({'key': 'no-credentials', 'at': 1}), encoding='utf-8')
        posts = []
        old = (b.owner_post, b.feishu_loop, b.card_loop, b.menu_loop, getattr(b, 'feishu_gw_fallback', False))
        b.owner_post = lambda ch, text, key=None, **kw: posts.append((ch, text, key)) or 'om_x'
        b.feishu_loop = b.card_loop = b.menu_loop = lambda stopping: None
        fallback = b.feishu_gateway_loop.__globals__['_gateway_fallback_to_lark_cli']
        try:
            b.feishu_gw_fallback = False
            fallback(threading.Event())
            self.assertEqual('fallback', json.loads(note_file.read_text()).get('key'), '原因不同：运行期降级写 fallback 记事')
            self.assertEqual(1, len(posts), '退回 lark-cli 通知主人一次')
            self.assertIn('已退回 lark-cli', posts[0][1])
            posts.clear()

            note_file.unlink()
            b.feishu_gw_fallback = False
            fallback(threading.Event())
            self.assertEqual('fallback', json.loads(note_file.read_text()).get('key'), '还没记事：同样写 fallback')
            posts.clear()

            b.feishu_gw_fallback = False   # 模拟下次重连/重启：进程内未降级，等主应用 ws_ready
            b.feishu_gateway_note_recovered()
            self.assertEqual(1, len(posts), '后续 ws_ready 发一次恢复私聊')
            self.assertEqual('gw-recovered-fallback', posts[0][2])
            self.assertEqual({}, json.loads(note_file.read_text()), '恢复后清掉 fallback 记事')
            b.feishu_gateway_note_recovered()
            self.assertEqual(1, len(posts), '已清记事：再次 ws_ready 不重复')
        finally:
            (b.owner_post, b.feishu_loop, b.card_loop, b.menu_loop, fb) = old
            b.feishu_gw_fallback = fb

    def test_gateway_loop_main_app_ws_ready_triggers_recovered_note_only(self):
        """feishu_gateway_loop 只在主应用 ws_ready 时清记事并发恢复私聊；副应用的 ws_ready 不算。"""
        e = Inst(self)
        b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        note_file = state / 'feishu-gateway-note.json'
        note_file.write_text(json.dumps({'key': 'fallback', 'at': 1}), encoding='utf-8')
        posts, observed = [], []
        stopping = threading.Event()
        old = (b.owner_post, b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport)
        g = b._lark_post.__globals__
        old_sub = g['subprocess']

        class FakeProc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stderr = []
                self.stdout = self.lines()
            def lines(self):
                yield json.dumps({'type': 'ws_ready', 'app': 'ops'}) + '\n'
                time.sleep(0.05)
                observed.append((list(posts), json.loads(note_file.read_text()).get('key')))
                yield json.dumps({'type': 'ready', 'apps': ['main', 'ops']}) + '\n'
                yield json.dumps({'type': 'ws_ready', 'app': 'main'}) + '\n'
                while not stopping.is_set(): time.sleep(0.002)
            def wait(self): return 0
            def poll(self): return None

        def owner_post(ch, text, key=None, **kw):
            posts.append((ch, text, key))
            stopping.set()
            return 'om_x'

        b.owner_post = owner_post
        b.feishu_gateway_apps = lambda log_errors=True: [
            {'name': 'main', 'app_id': 'cli_x', 'app_secret': 'sec_x'},
            {'name': 'ops', 'app_id': 'cli_ops', 'app_secret': 'sec_ops'}]
        b.feishu_gateway_available = lambda: True
        b.stop_stale_feishu_transport = lambda selected: []
        g['subprocess'] = types.SimpleNamespace(Popen=lambda *a, **kw: FakeProc(), PIPE=subprocess.PIPE)
        try:
            b.feishu_gateway_loop(stopping)
        finally:
            stopping.set()
            (b.owner_post, b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport) = old
            g['subprocess'] = old_sub
        self.assertEqual([], observed[0][0], '副应用 ws_ready 不触发恢复私聊')
        self.assertEqual('fallback', observed[0][1], '副应用 ws_ready 不清记事')
        self.assertEqual(1, len(posts), '只有主应用 ws_ready 才发一次恢复私聊')
        self.assertEqual('gw-recovered-fallback', posts[0][2])
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                if json.loads(note_file.read_text(encoding='utf-8')) == {}: break
            except (OSError, ValueError): pass
            time.sleep(0.01)
        self.assertEqual({}, json.loads(note_file.read_text()), '主应用 ws_ready 后清掉旧记事')

    def test_gateway_loop_ws_ready_recovered_notice_does_not_deadlock_reader(self):
        """主应用 ws_ready 触发的恢复通知在独立线程里经真 feishu_gateway_call 发 send：由同一 stdout 循环回 result，3 秒内完成并清记事。"""
        e = Inst(self)
        b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        note_file = state / 'feishu-gateway-note.json'
        note_file.write_text(json.dumps({'key': 'fallback', 'at': 1}), encoding='utf-8')
        stopping = threading.Event()
        g = b._lark_post.__globals__
        old = (b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, b.lark, g['subprocess'])
        outq = queue.Queue()
        cmds = []

        class FakeStdin:
            def write(self, s):
                for line in s.splitlines():
                    line = line.strip()
                    if not line: continue
                    cmd = json.loads(line)
                    if 'op' not in cmd: continue   # 启动时写进去的网关配置行
                    cmds.append(cmd)
                    if cmd.get('op') == 'send':
                        outq.put(json.dumps({'type': 'result', 'id': cmd.get('id'), 'ok': True, 'data': {'message_id': 'om_rec'}}) + '\n')
            def flush(self): pass

        class FakeProc:
            def __init__(self):
                self.stdin = FakeStdin()
                self.stderr = []
                self.stdout = self.lines()
            def lines(self):
                yield json.dumps({'type': 'ws_ready', 'app': 'main'}) + '\n'
                while not stopping.is_set():
                    try: line = outq.get(timeout=0.05)
                    except queue.Empty: continue
                    yield line
            def wait(self): return 0
            def poll(self): return None

        b.feishu_gateway_apps = lambda log_errors=True: [{'name': 'main', 'app_id': 'cli_x', 'app_secret': 'sec_x'}]
        b.feishu_gateway_available = lambda: True
        b.stop_stale_feishu_transport = lambda selected: []
        b.lark = g['lark']   # 用真的渠道层 lark：经 feishu_gateway_lark 把 send 写进网关
        g['subprocess'] = types.SimpleNamespace(Popen=lambda *a, **kw: FakeProc(), PIPE=subprocess.PIPE, CompletedProcess=subprocess.CompletedProcess)
        t0 = time.monotonic()
        th = threading.Thread(target=b.feishu_gateway_loop, args=(stopping,), daemon=True)
        try:
            th.start()
            deadline = t0 + 3
            while time.monotonic() < deadline:
                if json.loads(note_file.read_text(encoding='utf-8')) == {}: break
                time.sleep(0.02)
            elapsed = time.monotonic() - t0
            self.assertEqual({}, json.loads(note_file.read_text(encoding='utf-8')), '3 秒内回 result 并清掉记事（同步读线程会死锁超时）')
            self.assertLess(elapsed, 3)
            sends = [c for c in cmds if c.get('op') == 'send']
            self.assertEqual(1, len(sends), '恢复通知真的经网关 send 发出一次')
            self.assertEqual((A.OWNER, 'open_id', 'fcb-gw-recovered-fallback'), (sends[0].get('receive_id'), sends[0].get('receive_id_type'), sends[0].get('uuid')))
        finally:
            stopping.set()
            th.join(2)
            (b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, b.lark, g['subprocess']) = old

    def test_gateway_recovered_note_kept_on_failed_post_and_retried_same_key(self):
        """owner_post 返回失败或抛异常时保留旧记事，下次恢复通知仍用同一个 gw-recovered-* 幂等键重试；成功后清掉。"""
        e = Inst(self)
        b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        note_file = state / 'feishu-gateway-note.json'
        note_file.write_text(json.dumps({'key': 'no-credentials', 'at': 1}), encoding='utf-8')
        old = b.owner_post
        calls = []
        try:
            for outcome in (('feishu', False), (None, False), RuntimeError('boom')):
                calls.clear()
                def fail(ch, text, key=None, **kw):
                    calls.append((ch, text, key))
                    if isinstance(outcome, Exception): raise outcome
                    return outcome
                b.owner_post = fail
                b.feishu_gateway_note_recovered()
                self.assertEqual(['gw-recovered-no-credentials'], [x[2] for x in calls], f'{outcome!r} 也先尝试发送')
                self.assertEqual('no-credentials', json.loads(note_file.read_text(encoding='utf-8')).get('key'), f'{outcome!r} 发送失败不丢记事')
            calls.clear()
            b.owner_post = lambda ch, text, key=None, **kw: calls.append((ch, text, key)) or ('feishu', 'om_ok')
            b.feishu_gateway_note_recovered()
            self.assertEqual(['gw-recovered-no-credentials'], [x[2] for x in calls], '重试仍用同一幂等键')
            self.assertEqual({}, json.loads(note_file.read_text(encoding='utf-8')), '重试成功后清空记事')
        finally:
            b.owner_post = old

    def test_gateway_recovered_note_cleared_on_post_without_id_but_not_newer_key(self):
        """owner_post 返回 (渠道, None) 算发送成功清记事；发送期间记事被新原因覆盖成别的 key 时不能误清。"""
        e = Inst(self)
        b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        note_file = state / 'feishu-gateway-note.json'
        old = b.owner_post
        calls = []
        try:
            note_file.write_text(json.dumps({'key': 'fallback', 'at': 1}), encoding='utf-8')
            b.owner_post = lambda ch, text, key=None, **kw: calls.append(key) or ('feishu', None)
            b.feishu_gateway_note_recovered()
            self.assertEqual(['gw-recovered-fallback'], calls)
            self.assertEqual({}, json.loads(note_file.read_text(encoding='utf-8')), '没有消息 ID 但发送成功也清记事')

            calls.clear()
            note_file.write_text(json.dumps({'key': 'no-credentials', 'at': 1}), encoding='utf-8')
            def post_and_replace(ch, text, key=None, **kw):
                calls.append(key)
                note_file.write_text(json.dumps({'key': 'fallback', 'at': 2}), encoding='utf-8')
                return 'feishu', 'om_ok'
            b.owner_post = post_and_replace
            b.feishu_gateway_note_recovered()
            self.assertEqual(['gw-recovered-no-credentials'], calls)
            self.assertEqual('fallback', json.loads(note_file.read_text(encoding='utf-8')).get('key'), '发送期间被新原因覆盖：保留新 key')
        finally:
            b.owner_post = old

    def test_sender_name_prefers_gateway_contact_get_and_falls_back_to_cli(self):
        """网关可用时优先 contact_get 取名字不拉 lark-cli；网关失败或返回空再无害回落原 contact +get-user。"""
        e = Inst(self)
        b = e.b
        old_transport, old_running, old_call, old_cli = b.feishu_transport, b.feishu_gateway_running, b.feishu_gateway_call, b.channels.lark_cli
        g = b.feishu_gateway_lark.__globals__
        old_sender_name, old_lark = b.sender_name, b.lark
        b.sender_name = g['sender_name']   # Inst 给测试聊天替换了 sender_name 和 lark；这里要测真实的渠道层实现
        b.lark = g['lark']
        calls, cli_calls = [], []
        state = {'mode': 'ok'}
        def gw(cmd, timeout=15):
            calls.append((dict(cmd), timeout))
            if state['mode'] == 'ok': return True, {'user': {'name': '网关里的名字'}}, ''
            if state['mode'] == 'empty': return True, {'user': {}}, ''
            return False, None, 'timeout'
        def cli(args, stdin=None, timeout=60):
            cli_calls.append(list(args))
            return types.SimpleNamespace(returncode=0, stdout='"CLI 查到的名字"\n', stderr='')
        b.feishu_transport = lambda: 'gateway'
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = gw
        b.channels.lark_cli = cli
        try:
            name = b.sender_name('ou_perf_gateway_hit')
            self.assertEqual('网关里的名字', name)
            self.assertEqual(1, len(calls))
            cmd, timeout = calls[0]
            self.assertEqual(('contact_get', 'ou_perf_gateway_hit', 'open_id', b.feishu_app_current()), (cmd['op'], cmd['user_id'], cmd['user_id_type'], cmd['app']))
            self.assertEqual(5, timeout)
            self.assertEqual([], cli_calls, '网关命中时不拉起 lark-cli')

            for mode, oid in (('fail', 'ou_perf_gateway_fail'), ('empty', 'ou_perf_gateway_empty')):
                calls.clear(); cli_calls.clear(); state['mode'] = mode
                name = b.sender_name(oid)
                self.assertEqual('CLI 查到的名字', name)
                self.assertEqual(1, len(calls), '先试网关')
                self.assertEqual(1, len(cli_calls), '网关没给出名字就无损回落 lark-cli')
                self.assertIn('contact', cli_calls[0]); self.assertIn('+get-user', cli_calls[0]); self.assertIn('--as', cli_calls[0]); self.assertIn('user', cli_calls[0])
        finally:
            b.sender_name, b.lark = old_sender_name, old_lark
            b.feishu_transport, b.feishu_gateway_running, b.feishu_gateway_call, b.channels.lark_cli = old_transport, old_running, old_call, old_cli

    def test_status_compact_unsupported_uses_positive_session_tidy_wording_zh_and_en(self):
        """非 Claude 主控在 /status 不再说“不支持压缩”，中英文都显示正面的会话整理文案。"""
        for lang in ('zh', 'en'):
            with self.subTest(lang=lang):
                e = Inst(self, cfg_patch=lambda c, lang=lang: c.update(language=lang))
                e.t.set_runtime('ctrl', '小王', '测试', agent='agy', model='', effort='')
                st = e.b.status_text(e.ev('/status'))
                if lang == 'zh':
                    self.assertIn('会话整理', st)
                    self.assertIn('由引擎自动管理上下文', st)
                    self.assertIn('无需手动压缩', st)
                    self.assertNotIn('不支持会话压缩', st)
                else:
                    self.assertIn('Context management:', st)
                    self.assertIn('manages context automatically', st)
                    self.assertIn('no manual compaction needed', st)
                    self.assertNotIn('does not support session compaction', st)

    def test_gateway_lark_history_carries_recent_since_ids_for_private_chat(self):
        """私聊 +chat-messages-list 把该会话 ctx_ids 末尾至多 10 个带给网关；没有私聊会话时不带。"""
        e = Inst(self)
        b = e.b
        old_call = b.feishu_gateway_call
        calls = []
        def gw(cmd, timeout=15):
            calls.append(dict(cmd))
            return True, {'source': 'memory', 'items': [], 'complete': True}, ''
        b.feishu_gateway_call = gw
        try:
            ids = ['om_ctx_%d' % i for i in range(1, 13)]
            b.sessions['p2p:oc_perf_p2p'] = {'ctx_ids': ids}
            args = ['im', '+chat-messages-list', '--chat-id', 'oc_perf_p2p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions']
            r = b.feishu_gateway_lark(args)
            self.assertEqual(0, r.returncode)
            self.assertEqual(ids[-10:], calls[-1].get('since_ids'), '锁内拷贝 ctx_ids 末尾最多 10 个')
            self.assertTrue(calls[-1].get('memory_only'))

            calls.clear()
            args2 = list(args); args2[args2.index('oc_perf_p2p')] = 'oc_perf_no_session'
            r2 = b.feishu_gateway_lark(args2)
            self.assertEqual(0, r2.returncode)
            self.assertNotIn('since_ids', calls[-1], '没有私聊会话记录就不带 since_ids')
        finally:
            b.feishu_gateway_call = old_call


if __name__ == '__main__':
    unittest.main()
