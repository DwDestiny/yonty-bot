"""企微真流式回复（perf65）：WecomStream 与网关 stream_push 的行为测试。不连企微、不起真 SDK。

Input:  app/channels 渠道包（临时加载）、app/wecom_gateway.mjs、最小 mock @wecom/aibot-node-sdk
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；验证 stream_reply 开关、节流/去重/清洗/截断、finish/abort/失败回退，
        以及网关 stream_push -> reply 串行不乱序和 846608 过期降级到主动推送
"""
import importlib.util
import json
import os
import shutil
import selectors
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
TR = {
    'send.empty': '（空回复，再问一次？）',
    'send.at_all': '@所有人',
    'send.too_long': '……太长了，后面截掉了。',
}


class FakeProc:
    def __init__(self, rc=None):
        self.rc = rc

    def poll(self):
        return self.rc


class FakeTasks:
    def tr(self, key, **kw):
        return TR.get(key, key)


class FakeHost:
    WECOM_MAX_BYTES = 20000

    def __init__(self, proc=None, with_proc=True):
        if with_proc:
            self.wecom_proc = proc if proc is not None else FakeProc()
        self.tasks = FakeTasks()
        self.sent = []
        self.results = []

    def wecom_send(self, cmd):
        self.sent.append(dict(cmd))
        return self.results.pop(0) if self.results else True


def load_wecom():
    path = APP / 'channels' / '__init__.py'
    name = 'fcb_perf65_channels_' + uuid.uuid4().hex[:8]
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[str(path.parent)])
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return sys.modules[name + '.wecom']


class WecomStreamTest(unittest.TestCase):
    """WecomStream、WecomChannel.stream_reply 的行为。"""

    @classmethod
    def setUpClass(cls):
        cls.wx = load_wecom()

    def channel(self, host=None, **cfg):
        host = host or FakeHost()
        return self.wx.WecomChannel(host, cfg), host

    def test_stream_reply_requires_switch_message_id_and_running_gateway(self):
        ch, host = self.channel()
        msg = {'message_id': 'm1', 'chat_id': 'u1', 'chat_type': 'p2p'}
        self.assertIsInstance(ch.stream_reply(msg, False), self.wx.WecomStream)
        ch_off = self.wx.WecomChannel(host, {'stream_reply': False})
        self.assertIsNone(ch_off.stream_reply(msg, False), '配置关掉退回原路径')
        self.assertIsNone(ch.stream_reply({'chat_id': 'u1'}, False), '没有 message_id 不流式')
        dead = self.wx.WecomChannel(FakeHost(proc=FakeProc(rc=1)), {})
        self.assertIsNone(dead.stream_reply(msg, False), '网关进程退出不流式')
        none_host = FakeHost()
        none_host.wecom_proc = None
        none_proc = self.wx.WecomChannel(none_host, {'enabled': True})
        self.assertIsNone(none_proc.stream_reply(msg, False), '有 wecom_proc 句柄但为 None 不流式')
        no_attr = FakeHost(with_proc=False)
        ch_no_attr = self.wx.WecomChannel(no_attr, {'enabled': True})
        self.assertIsInstance(ch_no_attr.stream_reply(msg, False), self.wx.WecomStream,
                              '没有进程句柄时渠道启用且 wecom_send 可用也能走流式')
        ch_no_attr.cfg['enabled'] = False
        self.assertIsNone(ch_no_attr.stream_reply(msg, False))

    def test_stream_push_throttles_dedups_filters_and_truncates(self):
        ch, host = self.channel()
        rs = ch.stream_reply({'message_id': 'm1'}, False)
        clock = [100.0]
        with mock.patch.object(self.wx.time, 'monotonic', side_effect=lambda: clock[0]):
            self.assertTrue(rs.push('Hello <@all> @all 中文'))
            self.assertEqual(
                [{'op': 'stream_push', 'msgid': 'm1', 'content': 'Hello @所有人 @所有人 中文'}],
                host.sent, 'push 发 stream_push 指令并清洗 @all')
            self.assertTrue(rs.started)
            self.assertEqual('Hello @所有人 @所有人 中文', rs.text)
            n = len(host.sent)
            clock[0] = 100.1
            self.assertTrue(rs.push('Hello <@all> @all 中文，多一点'), '不到 0.4 秒且新增不到 80 字先节流')
            self.assertEqual(n, len(host.sent))
            clock[0] = 100.5
            self.assertTrue(rs.push('Hello <@all> @all 中文，多一点'))
            self.assertEqual(n + 1, len(host.sent), '过了 0.4 秒要推')
            n = len(host.sent)
            self.assertTrue(rs.push('Hello <@all> @all 中文，多一点'))
            self.assertEqual(n, len(host.sent), '相同内容去重')
            clock[0] = 100.51
            self.assertTrue(rs.push('Hello <@all> @all 中文，多一点' + '字' * 85))
            self.assertEqual(n + 1, len(host.sent), '距上次不到 0.4 秒但新增超过 80 字也要推')
        long_text = '汉' * 9000
        self.assertTrue(rs.push(long_text, force=True))
        last = host.sent[-1]
        self.assertEqual('stream_push', last['op'])
        self.assertLessEqual(len(last['content'].encode('utf-8')), host.WECOM_MAX_BYTES)
        self.assertTrue(last['content'].endswith(TR['send.too_long']))
        for i, cmd in enumerate(host.sent):
            self.assertEqual({'op', 'msgid', 'content'}, set(cmd), f'第 {i} 条指令形状不对')

    def test_stream_push_and_finish(self):
        ch, host = self.channel()
        msg = {'message_id': 'm1'}
        rs = ch.stream_reply(msg, False)
        self.assertTrue(rs.push('第一段'))
        self.assertTrue(rs.finish('最终 <@all> 结果'))
        self.assertEqual(
            [
                {'op': 'stream_push', 'msgid': 'm1', 'content': '第一段'},
                {'op': 'reply', 'msgid': 'm1', 'content': '最终 @所有人 结果'},
            ],
            host.sent, 'finish 用 reply 一次写最终全文（finished=true 由网关发）')
        self.assertTrue(rs.closed)
        self.assertTrue(rs.final_complete)
        self.assertEqual('最终 @所有人 结果', rs.text)
        self.assertFalse(rs.finish('再来一次'), '已经收尾不再重发')
        self.assertEqual(2, len(host.sent))
        empty = ch.stream_reply({'message_id': 'm2'}, False)
        self.assertTrue(empty.finish(''))
        self.assertEqual({'op': 'reply', 'msgid': 'm2', 'content': TR['send.empty']}, host.sent[-1])
        long_text = '汉' * 9000
        big = ch.stream_reply({'message_id': 'm3'}, False)
        self.assertTrue(big.finish(long_text))
        self.assertLessEqual(len(host.sent[-1]['content'].encode('utf-8')), host.WECOM_MAX_BYTES,
                             'finish 也按 WECOM_MAX_BYTES 截断')

    def test_stream_abort_and_send_failure_fallback(self):
        ch, host = self.channel()
        rs = ch.stream_reply({'message_id': 'm1'}, False)
        self.assertFalse(rs.abort(), '还没推过内容不算 started，abort 返回 False')
        self.assertFalse(rs.closed)
        self.assertTrue(rs.push('半截'))
        self.assertTrue(rs.abort(), '已 started 可安全关闭')
        self.assertTrue(rs.closed)
        self.assertEqual(1, len(host.sent), 'abort 不提前耗掉流式帧，后续 reply 还能收尾')
        self.assertIsNone(ch.reply({'message_id': 'm1'}, '收尾'))
        self.assertEqual({'op': 'reply', 'msgid': 'm1', 'content': '收尾'}, host.sent[-1])

        fail_host = FakeHost()
        fail_host.results = [False]
        ch_f = self.wx.WecomChannel(fail_host, {})
        rs_f = ch_f.stream_reply({'message_id': 'm2'}, False)
        self.assertFalse(rs_f.push('推不出去'), 'push 发送失败返回 False')
        self.assertTrue(rs_f.failed)
        self.assertFalse(rs_f.finish('最终'), 'push 失败后 finish 不冒充成功，留给调用方退回 reply')
        self.assertFalse(rs_f.closed)
        self.assertFalse(rs_f.final_complete)
        ch_f.reply({'message_id': 'm2'}, '退回最终')
        self.assertEqual({'op': 'reply', 'msgid': 'm2', 'content': '退回最终'}, fail_host.sent[-1])

        fail_host2 = FakeHost()
        fail_host2.results = [False]
        ch_f2 = self.wx.WecomChannel(fail_host2, {})
        rs_f2 = ch_f2.stream_reply({'message_id': 'm3'}, False)
        self.assertFalse(rs_f2.finish('最终'), 'finish 发送失败也要退回')
        self.assertTrue(rs_f2.failed)
        self.assertFalse(rs_f2.final_complete)


class WecomGatewayStreamTest(unittest.TestCase):
    """用最小 mock SDK 起真 node 网关进程，验证 stream_push/reply 串行和 846608 降级。"""

    MOCK_SDK = r"""
import { EventEmitter } from 'node:events';
import { appendFileSync } from 'node:fs';
const LOG = process.env.MOCK_WECOM_LOG;
function record(obj) { if (LOG) appendFileSync(LOG, JSON.stringify(obj) + '\n'); }
export function generateReqId(prefix) { return prefix + '_test_1'; }
export default {
  WSClient: class WSClient extends EventEmitter {
    constructor(opts) { super(); this.opts = opts; }
    connect() {
      record({ op: 'connect' });
      setTimeout(() => {
        this.emit('authenticated');
        this.emit('message', { body: { msgid: 'm1', chattype: 'single', userid: 'u1', msgtype: 'text', text: 'hi', from: { userid: 'u1' }, create_time: 1 } });
      }, 10);
    }
    disconnect() { record({ op: 'disconnect' }); }
    async replyStream(frame, streamId, content, finished) {
      record({ op: 'replyStream:start', streamId, content, finished });
      if (!finished && content === 'P1') await new Promise((r) => setTimeout(r, 250));
      if (!finished && content === 'EXPIRE') {
        const e = new Error('stream expired'); e.errcode = 846608; throw e;
      }
      if (!finished && content === 'ERR') throw new Error('boom');
      record({ op: 'replyStream:done', streamId, content, finished });
    }
    async sendMessage(target, payload) { record({ op: 'sendMessage', target, payload }); }
  },
};
"""

    def setUp(self):
        self.node = shutil.which('node')
        if not self.node:
            self.skipTest('本机没有 node')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = Path(self.tmp.name)
        shutil.copy(APP / 'wecom_gateway.mjs', self.td / 'wecom_gateway.mjs')
        pkg = self.td / 'node_modules' / '@wecom' / 'aibot-node-sdk'
        pkg.mkdir(parents=True)
        (pkg / 'package.json').write_text(json.dumps(
            {'name': '@wecom/aibot-node-sdk', 'version': '0.0.0', 'type': 'module', 'main': 'index.mjs'}), encoding='utf-8')
        (pkg / 'index.mjs').write_text(self.MOCK_SDK, encoding='utf-8')
        self.creds = self.td / 'credentials.json'
        self.creds.write_text(json.dumps({'bot_id': 'bot-test', 'secret': 'secret-test'}), encoding='utf-8')
        self.log = self.td / 'mock.log'
        self.err = self.td / 'stderr.log'

    def start_gateway(self):
        env = dict(os.environ, FCB_WECOM_CREDENTIALS=str(self.creds), MOCK_WECOM_LOG=str(self.log))
        errf = self.err.open('w', encoding='utf-8')
        self.addCleanup(lambda: errf.closed or errf.close())
        p = subprocess.Popen([self.node, str(self.td / 'wecom_gateway.mjs')], cwd=str(self.td), env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf, text=True)
        lines = []
        th = threading.Thread(target=lambda: [lines.append(x) for x in p.stdout], daemon=True)
        th.start()
        deadline = time.time() + 8
        while time.time() < deadline:
            if any('"type":"message"' in x or '"type": "message"' in x for x in lines):
                break
            if p.poll() is not None:
                break
            time.sleep(0.02)
        self.assertTrue(any('"type":"message"' in x or '"type": "message"' in x for x in lines),
                        '网关没收到 mock 消息：stdout=' + repr(lines) + ' stderr=' + self.read_err())
        return p

    def stop_gateway(self, p):
        try:
            if p.poll() is None and p.stdin:
                p.stdin.close()
            p.wait(timeout=3)
        except Exception:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except Exception:
                    p.kill(); p.wait(timeout=3)
        try:
            if p.stdout: p.stdout.close()
        except Exception:
            pass

    def read_err(self):
        try:
            return self.err.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''

    def records(self):
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text(encoding='utf-8').splitlines() if x.strip()]

    def wait_records(self, pred, timeout=8):
        deadline = time.time() + timeout
        while time.time() < deadline:
            rows = self.records()
            if pred(rows):
                return rows
            if not rows and time.time() > deadline - timeout + 0.2:
                pass
            time.sleep(0.02)
        return self.records()

    def send_cmds(self, p, cmds):
        for cmd in cmds:
            p.stdin.write(json.dumps(cmd, ensure_ascii=False) + '\n')
        p.stdin.flush()

    def test_gateway_stream_push_and_reply_are_serialized(self):
        p = self.start_gateway()
        self.addCleanup(self.stop_gateway, p)
        self.send_cmds(p, [
            {'op': 'stream_push', 'msgid': 'missing', 'content': 'x'},
            {'op': 'thinking', 'msgid': 'm1'},
            {'op': 'stream_push', 'msgid': 'm1', 'content': 'P1'},
            {'op': 'reply', 'msgid': 'm1', 'content': 'FINAL'},
            {'op': 'stream_push', 'msgid': 'm1', 'content': 'LATE'},
        ])
        rows = self.wait_records(lambda rs: any(
            r.get('op') == 'replyStream:done' and r.get('content') == 'FINAL' for r in rs))
        self.assertTrue(any(r.get('op') == 'replyStream:done' and r.get('content') == 'FINAL' for r in rows),
                        '最终 reply 没执行：' + repr(rows) + ' stderr=' + self.read_err())
        done_p1 = next(i for i, r in enumerate(rows) if r.get('op') == 'replyStream:done' and r.get('content') == 'P1')
        start_final = next(i for i, r in enumerate(rows) if r.get('op') == 'replyStream:start'
                           and r.get('content') == 'FINAL' and r.get('finished') is True)
        self.assertLess(done_p1, start_final, 'reply 必须排在未完成的 stream_push 之后，不能乱序覆盖最终全文')
        self.assertFalse(any(r.get('content') == 'LATE' for r in rows), 'reply 之后迟到的增量要跳过')
        missing_err = self.read_err()
        self.assertIn('stream_push', missing_err, '找不到 msgid 要记一行日志')
        self.assertIn('missing', missing_err)
        self.stop_gateway(p)

    def test_gateway_stream_expired_falls_back_to_active_push(self):
        p = self.start_gateway()
        self.addCleanup(self.stop_gateway, p)
        self.send_cmds(p, [
            {'op': 'stream_push', 'msgid': 'm1', 'content': 'EXPIRE'},
            {'op': 'stream_push', 'msgid': 'm1', 'content': 'AFTER'},
            {'op': 'reply', 'msgid': 'm1', 'content': 'FINAL'},
        ])
        rows = self.wait_records(lambda rs: any(r.get('op') == 'sendMessage' for r in rs))
        sends = [r for r in rows if r.get('op') == 'sendMessage']
        self.assertEqual(1, len(sends), '过期后最终 reply 要走主动推送：' + repr(rows) + ' stderr=' + self.read_err())
        self.assertEqual('u1', sends[0]['target'])
        self.assertEqual({'msgtype': 'markdown', 'markdown': {'content': 'FINAL'}}, sends[0]['payload'])
        expired = [r for r in rows if r.get('op') == 'replyStream:start' and r.get('content') == 'EXPIRE']
        self.assertEqual(1, len(expired))
        self.assertFalse(any(r.get('content') == 'AFTER' for r in rows), '过期后的 stream_push 直接跳过')
        self.assertIn('stream_push failed', self.read_err())
        self.stop_gateway(p)

    def test_gateway_syntax_check(self):
        r = subprocess.run([self.node, '--check', str(APP / 'wecom_gateway.mjs')], capture_output=True, text=True)
        self.assertEqual(0, r.returncode, r.stderr)


if __name__ == '__main__':
    unittest.main()
