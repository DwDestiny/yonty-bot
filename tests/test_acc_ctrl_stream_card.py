"""验收回放（#285 别家智能体当主控时也走流式卡片）：主人 /model 主控 换成别家后，私聊要一句长回复，走的是流式卡片——开、至少改一次、关，卡片终稿和完整回复一致，不另发一条普通文字回复。

Input:  test_accept_flow.Inst 的临时实例，假 IM 开流式卡片（channels.fake.stream_reply）；假 agy（stream-json 和 ACP 两种传输）、假 devin、假 pi，
        按真机的线上格式分几段出增量文字；主人只从 IM 入口发 /model 和一句话
Output: unittest 结果；设了 YB_ACC_EVIDENCE 目录时，把假 IM 的开/改/关记录按场景写成 JSON
Pos:    tests/ 下的验收回放测试；不联网，不跑真的 agy、devin、pi、claude
"""
import json, os, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
from test_acc_agent_discover import AGY_MODELS, DEVIN_MODELS  # noqa: E402

CHUNKS = ['**先说结论**：这次改动*整体*没大问题，`plain_inline` 只在纯文字投递时生效。\n\n',
          '第二段讲细节，要够长才能看到卡片改了好几次。流式卡片按累积文本推送，大约 300 毫秒或 80 字一次。',
          '详见[文档](https://example.com/doc)。\n\n',
          '```python\nprint("**代码块里的星号不动**")\n```\n\n',
          '最后一句收尾。']

AGY = r'''
import json, os, sys, time, uuid
CHUNKS = __CHUNKS__
a = sys.argv[1:]
w = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
if a == ['models']:
    print('Fetching available models...'); sys.stdout.write(__AGY_MODELS__); sys.exit(0)
if a[:1] == ['--version']: print('agy 1.0.0'); sys.exit(0)
if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --sandbox acp'); sys.exit(0)
if 'acp' in a:
    st = {'model': 'other-model', 'thinking_level': 'low'}
    choices = {'model': ['gemini-4-neon', 'other-model'], 'thinking_level': ['low', 'medium', 'high', 'xhigh', 'max']}
    sid = ['']
    ans = lambda i, r: w({'jsonrpc': '2.0', 'id': i, 'result': r})
    note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid[0], 'update': u}})
    opts = lambda: [{'id': k, 'currentValue': st[k], 'options': [{'value': v} for v in choices[k]]} for k in ('model', 'thinking_level')]
    for line in sys.stdin:
        try: m = json.loads(line)
        except ValueError: continue
        meth, p, i = m.get('method'), m.get('params') or {}, m.get('id')
        if meth == 'initialize': ans(i, {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True, 'resume': True}})
        elif meth in ('session/new', 'session/load', 'session/resume'):
            sid[0] = p.get('sessionId') or 'conv-' + uuid.uuid4().hex[:8]
            try: os.chdir(p.get('cwd') or os.getcwd())
            except OSError: pass
            ans(i, dict({'sessionId': sid[0]} if meth == 'session/new' else {}, configOptions=opts()))
        elif meth == 'session/set_config_option':
            k, v = p.get('configId'), p.get('value')
            if k in st and v in choices.get(k, []): st[k] = v
            ans(i, {'configOptions': opts()})
        elif meth == 'session/prompt':
            for n, x in enumerate(CHUNKS):
                time.sleep(0.6)
                note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': x}})
            note({'sessionUpdate': 'usage_update', 'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1})
            ans(i, {'stopReason': 'end_turn'})
        elif meth == 'session/cancel': sys.exit(0)
    sys.exit(0)
conv = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv-' + uuid.uuid4().hex[:8]
line = sys.stdin.readline()
model = a[a.index('--model') + 1] if '--model' in a else 'unknown'
e = lambda **k: w(k)
e(event='init', init={'model': model}, conversation_id=conv)
for n, x in enumerate(CHUNKS):
    time.sleep(0.6)
    e(event='step_update', step_update={'step_index': n + 1, 'state': 'DONE' if n + 1 == len(CHUNKS) else 'ACTIVE', 'step_type': 'agent_response', 'text_delta': x, 'usage': {}})
e(event='result', result={'conversation_id': conv, 'status': 'SUCCESS', 'response': ''.join(CHUNKS), 'usage': {}})
'''

DEVIN = r'''
import json, os, sys, time
CHUNKS = __CHUNKS__
_rp = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'reply.txt')   # 场景给这一轮排的回话：有就用它，按空行分成几段出
if os.path.exists(_rp): CHUNKS = [x for x in open(_rp, encoding='utf-8').read().rstrip('\n').split('\n\n') if x]
a = sys.argv[1:]
if a[:2] == ['auth', 'status']: sys.stdout.write('Logged in as someone@example.com\n'); sys.exit(0)
if a[:2] == ['models', 'list']: sys.stdout.write(__DEVIN_MODELS__); sys.exit(0)
if a[:1] in (['--version'], ['--help']): print('devin 1.0.0'); sys.exit(0)
w = lambda o: (sys.stdout.write(json.dumps(o, ensure_ascii=False) + '\n'), sys.stdout.flush())
note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'sid-1', 'update': u}})
sys.stderr.write('INFO fake devin ready\n'); sys.stderr.flush()
FAM = {'swe-2-1': ('swe-2-1-medium', 'medium'), 'swe-2': ('swe-2-high', 'high'), 'swe-2-flash': ('swe-2-flash-medium', 'medium'), 'glm-5-2': ('glm-5-2', 'medium')}
THOUGHTS = ('low', 'medium', 'high', 'xhigh', 'max')
want = a[a.index('--model') + 1] if '--model' in a else 'swe-2-high'
head, _, tail = want.rpartition('-')
fam, th = (head, tail) if tail in THOUGHTS else (want, None)
st = {'model': FAM.get(fam, (None, 'medium'))[0], 'thought_level': th or FAM.get(fam, (None, 'medium'))[1], 'speed': 'standard'}
def allowed(k):
    if k == 'model': return [{'group': 'swe', 'name': 'SWE', 'options': [{'value': v[0], 'name': v[0]} for v in FAM.values() if v[0] != 'glm-5-2']}, {'value': 'glm-5-2', 'name': 'GLM'}]
    if k == 'thought_level': return [{'value': x, 'name': x} for x in THOUGHTS]
    return [{'value': 'standard', 'name': 'Standard'}, {'value': 'ultrafast', 'name': 'Ultrafast'}]
def flat(opts): return [o['value'] for x in opts for o in (x.get('options') or [])]
def options(): return [dict({'id': k, 'name': k, 'type': 'select', 'currentValue': st[k], 'options': allowed(k)}) for k in ('model', 'thought_level', 'speed')]
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
    if meth == 'initialize': w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
    elif meth in ('session/new', 'session/load'):
        w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': 'sid-1'} if meth == 'session/new' else {}, configOptions=options())})
    elif meth == 'session/set_config_option':
        k, v = p.get('configId'), p.get('value')
        if k in ('model', 'thought_level', 'speed') and v in flat(allowed(k)):
            st[k] = v
            if k == 'model': st['thought_level'] = dict(FAM.values()).get(v, 'medium')
            w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
        else: w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'Invalid value'}})
    elif meth == 'session/prompt':
        for x in CHUNKS:
            time.sleep(0.6)
            note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': x}})
        w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 2, 'outputTokens': 1}}})
'''

PI = r'''
import json, sys, time
CHUNKS = __CHUNKS__
a = sys.argv[1:]
if '--version' in a: print('0.1.0'); sys.exit(0)
sys.stdin.read()
model = a[a.index('--model') + 1] if '--model' in a else 'fake/m1'
provider, _, mid = model.partition('/')
p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
p({'type': 'session', 'id': 'pi-1'})
p({'type': 'message_start', 'message': {'role': 'assistant'}})
for x in CHUNKS:
    time.sleep(0.6)
    p({'type': 'message_update', 'message': {'role': 'assistant'}, 'assistantMessageEvent': {'type': 'text_delta', 'contentIndex': 0, 'delta': x}})
p({'type': 'message_end', 'message': {'role': 'assistant', 'provider': provider, 'model': mid, 'content': [{'type': 'text', 'text': ''.join(CHUNKS)}],
    'usage': {'input': 3, 'output': 2, 'cacheRead': 0, 'totalTokens': 5}, 'stopReason': 'stop'}})
p({'type': 'agent_settled'})
'''


def fill(src):
    return src.replace('__CHUNKS__', repr(CHUNKS)).replace('__AGY_MODELS__', repr(AGY_MODELS)).replace('__DEVIN_MODELS__', repr(DEVIN_MODELS))


class OtherControllerStreamCard(TB.ProductThreadsCase):
    """主人在私聊里 /model 主控 换成别家，再说一句要长回复的话。"""

    def setUp(self):
        super().setUp()

        def patch(c):
            c['channels']['fake'] = {'enabled': True, 'owner_id': TB.OWNER, 'stream_reply': True}   # 假 IM 提供流式卡片，主人私聊落在假渠道上
            c['chat_keepalive_min'] = 0
        self.e = A.Inst(self, cfg_patch=patch, welcomed=False)
        self.b, self.t = self.e.b, self.e.t
        self.b.stream_claude = self.e.real_stream   # 主人的聊天走真的调用链：真起进程、真读流；程序是假的
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-fs-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.fdir, ignore_errors=True))
        for name, src in (('agy', AGY), ('devin', DEVIN), ('pi', PI)):
            p = self.fdir / name
            p.write_text(f'#!{sys.executable}\n' + fill(src), encoding='utf-8'); p.chmod(0o755)
        old = os.environ.get('PATH', '')
        self.addCleanup(os.environ.__setitem__, 'PATH', old)
        os.environ['PATH'] = os.pathsep.join([str(self.fdir), old])
        self.e.env['PATH'] = os.pathsep.join([str(self.fdir), self.e.env.get('PATH', '')])
        agents = self.t.T.setdefault('agents', {})
        agents.update({'agy': {'bin': str(self.fdir / 'agy'), 'model': 'gemini-4-neon-high'},
                       'devin': {'bin': str(self.fdir / 'devin'), 'model': 'swe-2-high'},
                       'pi': {'bin': str(self.fdir / 'pi'), 'model': 'fake/m1', 'providers': {'fake': {'baseUrl': 'https://example.invalid/v1', 'apiKey': 'x'}}}})
        self.addCleanup(lambda: [agents.pop(k, None) for k in ('agy', 'devin', 'pi')])

    def model(self, agent):
        """主人从 IM 入口发 /model 主控 <agent>（实例的第一句私聊会先收到一条固定欢迎）。返回这次命令的回话。"""
        self.b.dispatch(self.e.ev(f'/model 主控 {agent}')); self.e.drain()
        return self.plain_replies()[-1]

    def say(self, text='帮我写一页很长的文档，讲讲流式卡片'):
        """主人再说一句要长回复的话。返回 (这一轮假 IM 的开改关记录, 这一轮新发的普通回复)。"""
        fake = self.b.channels.get('fake')
        n0, r0 = len(fake.outbox()), len(self.plain_replies())
        self.b.dispatch(self.e.ev(text)); self.e.drain()
        return fake.outbox()[n0:], self.plain_replies()[r0:]

    def switch_and_say(self, agent, tag):
        """主人从 IM 入口发 /model 主控 <agent>，再发一句要长回复的话。返回 (换模型的回话, 这一轮假 IM 的开改关记录, 这一轮另发的普通回复数)。"""
        receipt = self.model(agent)
        rows, extra = self.say()
        out = os.environ.get('YB_ACC_EVIDENCE')
        if out:
            with open(os.path.join(out, f'40-replay-{tag}.json'), 'w', encoding='utf-8') as f:
                json.dump({'agent': agent, 'model_receipt': receipt, 'fake_outbox': rows, 'plain_replies': extra}, f, ensure_ascii=False, indent=1)
        return receipt, rows, len(extra)

    def plain_replies(self):
        return [x[2] for x in self.e.sent if x[0] == 'reply']

    def assert_stream_card(self, rows, extra_replies, why):
        kinds = [x['op'] for x in rows]
        self.assertEqual('stream_start', kinds[0], (why, rows))
        self.assertEqual('stream_end', kinds[-1], (why, rows))
        self.assertNotIn('aborted', [k for k in kinds])
        pushes = [x['text'] for x in rows if x['op'] == 'stream_push']
        self.assertGreaterEqual(len(pushes), 3, (why, '至少开一次、改一次', rows))   # 第一次写上去 + 至少两次改动
        self.assertTrue(all(len(b) >= len(a) for a, b in zip(pushes, pushes[1:])), (why, '按累积文本推', pushes))
        end = rows[-1]['text']
        self.assertEqual(pushes[-1], end, (why, '卡片终稿就是收尾全文'))
        self.assertIn('最后一句收尾。', end, why)
        self.assertIn('**先说结论**', end, why)
        self.assertEqual(0, extra_replies, (why, '开了卡片就不再另发一条普通文字回复'))

    def test_agy_stream_json_controller_replies_through_stream_card(self):
        receipt, rows, extra = self.switch_and_say('agy', 'agy-stream-json')
        self.assertIn('主控换成 Antigravity', receipt)
        self.assert_stream_card(rows, extra, 'agy stream-json')

    def test_agy_acp_controller_replies_through_stream_card(self):
        self.t.T['agents']['agy']['transport'] = 'acp'
        receipt, rows, extra = self.switch_and_say('agy', 'agy-acp')
        self.assertIn('主控换成 Antigravity', receipt)
        self.assert_stream_card(rows, extra, 'agy ACP')

    def test_devin_controller_replies_through_stream_card(self):
        receipt, rows, extra = self.switch_and_say('devin', 'devin')
        self.assertIn('主控换成 Devin', receipt)
        self.assert_stream_card(rows, extra, 'devin')

    def test_pi_controller_replies_through_stream_card(self):
        receipt, rows, extra = self.switch_and_say('pi', 'pi')
        self.assertIn('主控换成 Pi', receipt)
        self.assert_stream_card(rows, extra, 'pi')

    # ---- 卡片不可用：退成纯文字，行内记号去掉，代码块和链接不坏 ----
    FENCE = '```python\nprint("**代码块里的星号不动**")\n```'

    def assert_plain_fallback(self, text, why):
        self.assertNotIn('**先说结论**', text, (why, '加粗记号要去掉'))
        self.assertNotIn('`plain_inline`', text, (why, '行内代码的记号要去掉'))
        self.assertIn(self.FENCE, text, (why, '代码块原样'))
        self.assertIn('[文档](https://example.com/doc)', text, (why, '链接原样'))
        self.assertNotIn('```', text.replace(self.FENCE, ''), (why, '代码块外面不该剩下栅栏'))
        marks = str.maketrans('', '', '*`_')
        self.assertEqual(''.join(CHUNKS).translate(marks), text.translate(marks), (why, '除了记号，一个字都不能少'))

    def plain_replies(self):
        return [x[2] for x in self.e.sent if x[0] == 'reply']

    def no_cards(self):
        """假 IM 不再提供流式卡片（等同实例配置 channels.fake.stream_reply=false）。"""
        fake = self.b.channels.get('fake')
        self.addCleanup(fake.cfg.__setitem__, 'stream_reply', fake.cfg.get('stream_reply'))
        fake.cfg['stream_reply'] = False

    def test_card_open_failure_falls_back_to_plain_text_without_inline_markers(self):
        """卡片发不出去（开卡就失败）：退成一条普通文字回复，不留下开着的卡片。"""
        fake = self.b.channels.get('fake')
        orig = fake.stream_reply

        def broken(msg, in_thread=False):
            st = orig(msg, in_thread)
            st._start = lambda: (setattr(st, 'failed', True), False)[1]   # 假 IM 这一次开卡失败
            return st
        fake.stream_reply = broken
        self.addCleanup(delattr, fake, 'stream_reply')
        self.assertIn('主控换成 Devin', self.model('devin'))
        rows, got = self.say()
        self.assertEqual(1, len(got), got)
        self.assertEqual([], [x for x in rows if x['op'] in ('stream_start', 'stream_end')], rows)   # 没开成的卡不会留在“生成中”
        self.assert_plain_fallback(got[0], '卡片发送失败')

    def test_channel_without_stream_card_gets_plain_text_without_inline_markers(self):
        """渠道给不出流式卡片：同样退成去掉行内记号的纯文字。"""
        self.no_cards()
        self.assertIn('主控换成 Devin', self.model('devin'))
        rows, got = self.say()
        self.assertEqual([], rows, rows)
        self.assertEqual(1, len(got), got)
        self.assert_plain_fallback(got[0], '渠道不支持卡片')

    def test_plain_text_fallback_strips_italic_markers_between_words(self):
        """斜体记号夹在字中间（这是*夹在中间的斜体*测试）：Markdown 里照样渲染成斜体，退成纯文字时星号也该去掉。
        主幕僚裁定：英文、数字夹着的星号是乘号，不当强调——a*b*c 原样保留。"""
        self.no_cards()
        self.assertIn('主控换成 Devin', self.model('devin'))
        _, got = self.say()
        self.assertEqual(1, len(got), got)
        self.assert_plain_fallback(got[0], '渠道不支持卡片')
        self.assertNotIn('*整体*', got[0], '夹在中文中间的斜体记号没去掉')
        (self.fdir / 'reply.txt').write_text('单价 a*b*c 件，公式 2*3 照旧。', encoding='utf-8')
        _, got2 = self.say()
        self.assertIn('a*b*c', got2[0], '主幕僚裁定：英文、数字夹着的星号是乘号，不当强调')
        self.assertIn('2*3', got2[0])


    def test_plain_text_fallback_keeps_underscores_and_asterisks_that_are_not_markers(self):
        """正文里的 __init__、x**2 + y**2 不是强调记号（Markdown 里原样显示），退成纯文字不能把它们改成 init、x2 + y2。"""
        self.no_cards()
        (self.fdir / 'reply.txt').write_text('先看构造函数 __init__，再看幂运算 x**2 + y**2。\n\n这是第二段，收尾。', encoding='utf-8')
        self.assertIn('主控换成 Devin', self.model('devin'))
        _, got = self.say()
        self.assertEqual(1, len(got), got)
        self.assertIn('__init__', got[0])
        self.assertIn('x**2 + y**2', got[0])
        self.assertIn('这是第二段，收尾。', got[0])


if __name__ == '__main__':
    unittest.main()
