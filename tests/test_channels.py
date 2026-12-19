"""渠道层 MR1：登记表、中立模型、假 IM、假传输和实例打包。不连 IM、不调真 Claude。

Input:  scripts/scaffold.py 生成的临时实例（test_accept_flow.Inst）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；P3 后续合并请求继续把渠道行为的测试写进这个文件（MR3 的身份、会话键、收消息在 IdentityAndReceiveTest；
        MR5 的启动线程声明、不在服务里的提醒、渠道扩展在 StartupAndStandaloneTest）
"""
import contextlib
import io
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
from bases import OWNER, TEMPLATES, app_python_sources, scaffold_code  # noqa: E402
import test_accept_flow as A  # noqa: E402


def fake_on(cfg):
    cfg['channels']['fake'] = {'enabled': True, 'owner_id': OWNER}


class ChannelsTest(unittest.TestCase):
    def inst(self, patch=None):
        return Inst(self, cfg_patch=patch)

    def test_registry_lookup_key_and_owner_defaults(self):
        e = self.inst(fake_on)
        ch = e.b.channels
        self.assertEqual(('feishu', 'wecom', 'fake'), tuple(ch.get(n).name for n in ('feishu', 'wecom', 'fake')))
        with self.assertRaises(KeyError): ch.get('telegram')
        self.assertIs(ch.of({'channel': 'wecom'}), ch.get('wecom'))
        self.assertIs(ch.of({}), ch.get('feishu'))
        self.assertIs(ch.by_key('wx:p2p:x'), ch.get('wecom'))
        self.assertIs(ch.by_key('fake:p2p:x'), ch.get('fake'))
        self.assertIs(ch.by_key('p2p:x'), ch.get('feishu'))
        self.assertEqual('feishu', ch.owner_default())
        self.assertEqual('feishu', ch.owner_channel('wecom'))
        e.b.FEISHU_ON = False
        self.assertEqual('wecom', ch.owner_default())
        self.assertIsNone(ch.owner_channel('feishu'), '两个渠道的主人都没配时返回 None')
        self.assertEqual(['feishu', 'fake'], [x.name for x in ch.enabled()])

    def reply_plain_case(self, lang):
        def patch(c):
            fake_on(c)
            c['language'] = lang
        e = self.inst(patch)
        ev = e.ev('x')
        text = ('## 结果\n\n| 项目 | 状态 |\n| --- | --- |\n| 测试 | 通过 |\n'
                '<at user_id="all">所有人</at> **重点** *斜体* `行内代码`\n```\n## 代码里的标题不动\n| 代码 | 表格 |\n**代码里的加粗不动**\n```')
        e.deliver(ev, text)
        return e.sent[-1][2]

    def test_reply_delivery_flattens_headings_tables_and_at_all_zh_en(self):
        zh = self.reply_plain_case('zh')
        self.assertIn('- 项目：测试；状态：通过', zh)
        self.assertIn('回复里的 @所有人、表格和小标题已由服务改成纯文字', zh)
        self.assertNotIn('| --- |', zh)
        self.assertIn('## 代码里的标题不动', zh, '代码块里的 Markdown 不改')
        self.assertIn('所有人 重点 斜体 行内代码', zh)
        self.assertNotIn('**重点**', zh)
        self.assertNotIn('*斜体*', zh)
        self.assertNotIn('`行内代码`', zh)
        self.assertIn('**代码里的加粗不动**', zh, '代码块里的加粗记号照旧保留')
        en = self.reply_plain_case('en')
        self.assertIn('- 项目: 测试; 状态: 通过', en)
        self.assertIn('@everyone', en)
        self.assertIn('service changed @everyone, tables, and headings in the reply to plain text', en)
        self.assertNotIn('| --- |', en)

    def board_progress_case(self, lang, text, active=False):
        def patch(c):
            fake_on(c)
            c['language'] = lang
            if lang == 'en': c['owner_name'] = 'Boss'
        e = self.inst(patch)
        if active:
            t = e.task(title='active work')
            text = text.replace('proj#99', e.t.ref(t))
        ev = e.ev('进度')
        e.deliver(ev, text)
        return e.sent[-1][2]

    def test_boardless_in_progress_claim_gets_correction_zh_en(self):
        zh = self.board_progress_case('zh', 'proj#99 在做，proj#98 正在处理')
        self.assertIn('更正：proj#99、proj#98 不在当前看板上', zh)
        en = self.board_progress_case('en', 'proj#99 is in progress')
        self.assertIn('Correction:', en)
        self.assertIn('proj#99', en)
        self.assertIn('not on the current board', en)

    def test_boarded_in_progress_claim_and_negation_do_not_get_correction(self):
        zh = self.board_progress_case('zh', 'proj#99 在做', active=True)
        self.assertNotIn('更正：', zh)
        no = self.board_progress_case('zh', 'proj#99 没在做')
        self.assertNotIn('更正：', no)

    def long_command_case(self, lang):
        def patch(c):
            fake_on(c)
            c['language'] = lang
            c['chat_keepalive_min'] = 0
            if lang == 'en': c['owner_name'] = 'Boss'
        e = self.inst(patch)
        script = ('#!/usr/bin/env python3\nimport json, sys, time\n'
                  'sys.stdin.read()\n'
                  'print(json.dumps({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_use", "id": "sh1", "name": "Bash", "input": {"command": "sleep 30"}}]}}), flush=True)\n'
                  'time.sleep(30)\n')
        (e.bin / 'claude').write_text(script, encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        e.b.stream_claude = e.real_stream
        e.b.CHAT_COMMAND_TIMEOUT = 0.2
        e.b.dispatch(e.ev('等一下'))
        e.drain()
        return e.sent[-1][2]

    def test_long_running_chat_command_is_stopped_with_handoff_hint_zh_en(self):
        zh = self.long_command_case('zh')
        self.assertIn('命令跑了', zh)
        self.assertIn('转交后台任务', zh)
        en = self.long_command_case('en')
        self.assertIn('command ran for', en)
        self.assertIn('hand it off to a background task', en)

    def test_neutral_models_are_plain_dicts_with_field_checks(self):
        e = self.inst()
        base = e.b.channels.get('fake').__class__.__mro__[1].__module__
        mod = sys.modules[base]
        msg = {'channel': 'fake', 'message_id': 'm', 'chat_id': 'c', 'chat_type': 'p2p', 'sender_id': 'u',
               'sender_type': 'user', 'content': 'x', 'create_time': '1', 'message_type': 'text'}
        self.assertEqual([], mod.message_missing(msg))
        self.assertEqual(['content'], mod.message_missing({k: v for k, v in msg.items() if k != 'content'}))
        q = {'id': 'q1', 'kind': '', 'title': 't', 'body': [], 'tone': 'info', 'options': [], 'hint': ''}
        self.assertEqual([], mod.question_missing(q))
        self.assertIsInstance(msg, dict); self.assertIsInstance(q, dict)

    def test_capability_tables_match_the_frozen_contract(self):
        e = self.inst(fake_on)
        f, w, fake = (e.b.channels.get(n).caps for n in ('feishu', 'wecom', 'fake'))
        self.assertTrue((f.cards, f.card_update, f.reactions, f.history, f.quote_by_id, f.topics, f.fold))
        self.assertEqual(('reaction', '', 'open_id'), (f.typing, f.key_prefix, f.id_kind))
        self.assertEqual((False, False, False, False, False, False, False),
                         (w.cards, w.card_update, w.reactions, w.history, w.quote_by_id, w.topics, w.fold))
        self.assertEqual(('stream', 'wx:', 'userid'), (w.typing, w.key_prefix, w.id_kind))
        self.assertTrue(w.addressed_only and w.async_send)
        self.assertEqual(('reaction', 'fake:', 'user'), (fake.typing, fake.key_prefix, fake.id_kind))

    def test_fake_receive_enters_the_same_turn_pipeline_and_outbox_is_neutral(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        msg = fake.receive('你好', chat='fake_p')
        e.drain()
        self.assertEqual(1, len(e.streams), '消息进了和飞书一样的一轮')
        self.assertIn('你好', e.streams[0]['prompt'])
        rows = fake.outbox()
        self.assertEqual(1, len(rows))
        row = rows[0]
        for k in ('channel', 'op', 'to', 'text', 'key'): self.assertIn(k, row)
        self.assertEqual(('fake', 'reply', 'fake_p', '收到'), (row['channel'], row['op'], row['to'], row['text']))
        self.assertEqual(msg['message_id'], row['in_reply_to'])

    def test_processing_reaction_goes_out_before_context_and_agent(self):
        e = self.inst()
        b, order, reacted = e.b, [], threading.Event()
        b.react = lambda mid: (order.append('react'), reacted.set(), 'rx1')[-1]
        def fetch(ev, s):
            order.append('context'); return [], None
        b.fetch_context = fetch
        real_stream = b.stream_claude
        def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None):
            order.append('agent')
            return real_stream(cmd, prompt, env, on_extra, feed=feed, cwd=cwd)
        b.stream_claude = stream
        start = time.monotonic()
        b.dispatch(e.ev('你好'))
        self.assertTrue(reacted.wait(2), '处理表情没有在进智能体前发出')
        e.drain()
        self.assertEqual(['react', 'context', 'agent'], order[:3], '表情先于取上下文和起智能体')
        self.assertLess(time.monotonic() - start, 0.3, '假传输下从收消息到表情请求在 0.3 秒内')

    def reaction_turn(self, gate, **evkw):
        """一个表情请求卡在半路的一轮：react 一进来就等 gate 放行。返回 (实例, 顺序记录, 事件, 这一轮的线程, 冒出这一轮的异常)。"""
        e = self.inst()
        b, order, out = e.b, [], {}
        entered = threading.Event()
        def react(mid):
            order.append(('app', b.feishu_app_current())); entered.set(); gate.wait(5); order.append('react-back'); return 'rx-bg'
        def unreact(mid, rid, app=None): order.append(('unreact', mid, rid, app))
        b.react, b.unreact = react, unreact
        def fetch(ev, s): order.append('context'); return [], None
        b.fetch_context = fetch
        ev = e.ev('你好'); ev.update(evkw)
        def turn():
            try: b.handle(ev)
            except Exception as x: out['err'] = x
        th = threading.Thread(target=turn)
        th.start(); self.addCleanup(th.join, 5); self.addCleanup(gate.set)
        self.assertTrue(entered.wait(2), '表情请求交出去了')
        return e, order, ev, th, out

    def wait_order(self, order, mark):
        end = time.monotonic() + 2
        while mark not in order and time.monotonic() < end: time.sleep(0.01)
        return mark in order

    def test_processing_reaction_request_does_not_block_context_or_agent(self):
        """表情请求在后台线程里发：取前文、起智能体不等它回来；撤表情等它的结果，撤的就是它给的那个表情。"""
        gate = threading.Event()
        e, order, ev, th, out = self.reaction_turn(gate)
        e.b.run_claude = lambda *a, **k: (order.append('agent'), '回话')[-1]
        self.assertTrue(self.wait_order(order, 'agent'), '表情请求还没回来，前文和智能体已经在跑了')
        self.assertNotIn('react-back', order)
        gate.set(); th.join(5)
        self.assertEqual({}, out)
        self.assertEqual(['context', 'agent', 'react-back'], [x for x in order if isinstance(x, str)], '表情请求回来之前前文和智能体已经跑过了')
        self.assertEqual([('unreact', ev['message_id'], 'rx-bg', '')], [x for x in order if isinstance(x, tuple) and x[0] == 'unreact'], '等到结果才撤，撤的是这一次的表情，只撤一次')

    def test_processing_reaction_time_is_when_the_request_came_back(self):
        """“收到→表情”记的是请求真回来的时刻：表情比智能体还慢时，这一轮的计时等它回来再记，不记成 0。"""
        gate, t0 = threading.Event(), time.time() - 5   # 这条消息 5 秒前收到
        e, order, ev, th, out = self.reaction_turn(gate, recv_at=t0)
        e.b.run_claude = lambda *a, **k: (order.append('agent'), '回话')[-1]
        self.assertTrue(self.wait_order(order, 'agent'))
        self.assertEqual([], e.b.TURN_TIMES, '表情还没回来，这一轮的计时先不记')
        t_release = time.time(); gate.set(); th.join(5)
        self.assertEqual(1, len(e.b.TURN_TIMES))
        self.assertGreaterEqual(e.b.TURN_TIMES[-1]['react'], int((t_release - t0) * 1000) - 1, '记的是请求回来的时刻')

    def test_processing_reaction_is_removed_on_every_exit(self):
        """中止、额度用完、异常冒出去：每条结束路径都撤表情，而且只撤一次。"""
        def raising(err):
            def run(*a, **k): raise err
            return run
        for how, exc in (('cancelled', 'Cancelled'), ('quota', 'QuotaOut'), ('crash', RuntimeError('boom'))):
            with self.subTest(how=how):
                gate = threading.Event()
                e, order, ev, th, out = self.reaction_turn(gate)
                e.b.run_claude = raising(getattr(e.b, exc)() if isinstance(exc, str) else exc)
                if how == 'crash': e.b.internal_error = e.b.run_claude   # 收尾自己也炸了：异常冒出这一轮
                gate.set(); th.join(5)
                self.assertEqual([('unreact', ev['message_id'], 'rx-bg', '')], [x for x in order if isinstance(x, tuple) and x[0] == 'unreact'], how)
                self.assertEqual(how == 'quota', isinstance(out.get('err'), e.b.QuotaOut), how)
                self.assertEqual(how == 'crash', isinstance(out.get('err'), RuntimeError), how)

    def test_processing_reaction_carries_the_turn_feishu_app(self):
        """飞书应用是线程本地的：后台线程发表情、撤表情都用发这一轮的线程当时的应用。"""
        gate = threading.Event()
        e, order, ev, th, out = self.reaction_turn(gate, feishu_app='ops')
        e.b.run_claude = lambda *a, **k: '回话'
        gate.set(); th.join(5)
        self.assertEqual(('app', 'ops'), order[0], '后台线程里看到的当前应用是这一轮的')
        self.assertEqual(('unreact', ev['message_id'], 'rx-bg', 'ops'), order[-1])

    def test_gateway_memory_and_api_context_build_the_same_prompt(self):
        e = self.inst()
        b = e.b
        now = int(time.time() * 1000)
        def raw(mid, text, ts, sender=OWNER):
            return {'message_id': mid, 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_type': 'text', 'create_time': str(ts),
                    'sender': {'sender_id': {'open_id': sender}, 'sender_type': 'user', 'name': '小王'},
                    'content': json.dumps({'text': text}, ensure_ascii=False)}
        cur = raw('om_cur', '接着上面说', now)
        older2 = raw('om_old2', '第二条前文', now - 2000)
        older1 = raw('om_old1', '第一条前文', now - 3000)
        quote = raw('om_quote', '被引用的原话', now - 4000)
        ev = dict(cur, sender_id=OWNER, sender_type='user', content='接着上面说', parent_id='om_quote', mentions=[])
        b.CTX['read_as'] = 'bot'   # 这一条只核网关内存和 API 消息的归一形状；用户身份只命中内存的行为在下一条核
        calls, prompts = [], []
        def lark(args, stdin=None, timeout=60):
            return b.feishu_gateway_lark(args, stdin=stdin, timeout=timeout)
        b.lark = lark
        for source in ('memory', 'api'):
            def gw(cmd, timeout=15, source=source):
                calls.append((source, cmd['op']))
                if cmd['op'] == 'history': return True, {'source': source, 'items': [cur, older2, older1]}, ''
                if cmd['op'] == 'messages_get': return True, {'source': source, 'items': [quote]}, ''
                return False, None, 'unexpected'
            b.feishu_gateway_call = gw
            ctx, quoted = b.fetch_context(ev, {'ctx_ids': []})
            prompts.append(b.build_prompt(ev, '小王', ctx, quoted))
        self.assertEqual(prompts[0], prompts[1], '缓存命中和接口取回给智能体的上下文逐字相同')
        self.assertIn('第一条前文', prompts[0]); self.assertIn('被引用的原话', prompts[0])
        self.assertEqual([('memory', 'history'), ('memory', 'messages_get'), ('api', 'history'), ('api', 'messages_get')], calls)

    def test_gateway_user_context_uses_only_complete_memory(self):
        e = self.inst()
        b = e.b
        row = {'message_id': 'om_mem', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_type': 'text',
               'create_time': str(int(time.time() * 1000)), 'content': json.dumps({'text': '内存里的前文'}, ensure_ascii=False),
               'sender': {'sender_id': {'open_id': OWNER}, 'sender_type': 'user', 'name': '小王'}}
        calls, state = [], {'complete': True}
        def gw(cmd, timeout=15):
            calls.append(dict(cmd))
            items = [row] if cmd['op'] in ('history', 'messages_get') else []
            return True, {'source': 'memory', 'items': items, 'complete': state['complete']}, ''
        b.feishu_gateway_call = gw
        hist_args = ['im', '+chat-messages-list', '--chat-id', 'oc_p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions']
        r = b.feishu_gateway_lark(hist_args)
        self.assertEqual(0, r.returncode)
        self.assertEqual('内存里的前文', json.loads(r.stdout)['data']['messages'][0]['content'])
        self.assertEqual(True, calls[-1].get('memory_only'), '用户身份读历史只问网关内存')
        state['complete'] = False
        self.assertIsNone(b.feishu_gateway_lark(hist_args), '内存不完整时退回 lark-cli 的用户身份 API')
        state['complete'] = True
        mget_args = ['im', '+messages-mget', '--message-ids', 'om_mem', '--as', 'user', '--no-reactions']
        self.assertEqual(0, b.feishu_gateway_lark(mget_args).returncode)
        state['complete'] = False
        self.assertIsNone(b.feishu_gateway_lark(mget_args), '引用消息只有一部分在内存里时也退回用户身份 API')
        before = len(calls)
        send_args = ['im', '+messages-send', '--as', 'user', '--chat-id', 'oc_p', '--text', 'hi']
        self.assertIsNone(b.feishu_gateway_lark(send_args), '用户身份发送不借机器人网关')
        self.assertEqual(before, len(calls))

    def stream_claude_script(self, final, chunks):
        """一个假 Claude：按 Claude stream-json 的形状先出 text_delta 流式事件，最后出同一个 result。"""
        lines = ['#!/usr/bin/env python3', 'import json, sys', 'sys.stdin.read()',
                 'print(json.dumps({"type":"system","subtype":"init"}, ensure_ascii=False), flush=True)',
                 'print(json.dumps({"type":"stream_event","event":{"type":"message_start"}}, ensure_ascii=False), flush=True)']
        for x in chunks:
            ev = {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": x}}}
            lines.append('print(' + repr(json.dumps(ev, ensure_ascii=False)) + ', flush=True)')
        res = {"type": "result", "result": final, "is_error": False, "total_cost_usd": 0, "session_id": "sess-stream"}
        lines.append('print(' + repr(json.dumps(res, ensure_ascii=False)) + ', flush=True)')
        return '\n'.join(lines) + '\n'

    def use_stream_gateway(self, e):
        b, ops = e.b, []
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_start': return True, {'stream_id': 'st1', 'message_id': 'om_stream', 'card_id': 'card_stream'}, ''
            return True, {}, ''
        b.feishu_gateway_call = gw
        b.feishu_gateway_running = lambda: True
        ch = b.channels.get('feishu')
        ch.using_gateway = lambda: True
        return ops

    def test_feishu_card_stream_pushes_throttled_and_finishes_exact_text(self):
        e = self.inst(lambda c: c.update(chat_keepalive_min=0))   # 假程序读到标准输入末尾才开工：不留常驻进程
        b = e.b
        chunks = ['<at user_id="all">所有人</at> 流式结果，', '@同事 看 ', 'https://example.com/' + 'x' * 90]
        final = ''.join(chunks)
        (e.bin / 'claude').write_text(self.stream_claude_script(final, chunks), encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        b.stream_claude = e.real_stream
        ops = self.use_stream_gateway(e)
        before = len([x for x in e.sent if x[0] == 'reply'])
        b.dispatch(e.ev('你好'))
        e.drain()
        kinds = [x['op'] for x in ops]
        self.assertEqual('stream_start', kinds[0]); self.assertEqual('stream_end', kinds[-1])
        pushes = [x['content'] for x in ops if x['op'] == 'stream_push']
        self.assertGreaterEqual(len(pushes), 2)
        self.assertTrue(all(a != b and b.startswith(a) for a, b in zip(pushes, pushes[1:])), '流式推的是递增累积文本')
        self.assertLess(len(pushes), len(chunks) + 1, '小增量被节流，不是每个增量一推')
        ch = b.channels.get('feishu')
        self.assertEqual(ch._text(b.team.visible(final)), pushes[-1], '最后一次写进卡片的全文和非流式回复（经同一道投递整理）逐字相同')
        self.assertEqual(before, len([x for x in e.sent if x[0] == 'reply']), '开了流式卡片后不再另发一条整条文字回复')
        end = ops[-1]
        self.assertEqual('st1', end['stream_id'])

    def test_agy_controller_text_deltas_open_the_same_stream_card(self):
        """别家主控（这里是 agy stream-json）的增量文字走同一条流式卡片：开、改、关；不另发整条文字回复。"""
        e = self.inst(lambda c: c.update(chat_keepalive_min=0))
        fake = e.home / 'fake-agy-stream'
        chunks, final = ['别家第一段，', '别家第二段。'], '别家第一段，别家第二段。'
        lines = ['#!/usr/bin/env python3', 'import json, sys', 'sys.stdin.readline()',
                 'print(json.dumps({"event":"init","init":{"model":"m1"},"conversation_id":"conv-stream"}, ensure_ascii=False), flush=True)']
        for n, x in enumerate(chunks, 1):
            state = 'DONE' if n == len(chunks) else 'ACTIVE'
            ev = {'event': 'step_update', 'step_update': {'step_index': n, 'state': state, 'step_type': 'agent_response', 'text_delta': x, 'usage': {}}}
            lines.append('print(' + repr(json.dumps(ev, ensure_ascii=False)) + ', flush=True)')
        res = {'event': 'result', 'result': {'conversation_id': 'conv-stream', 'status': 'SUCCESS', 'response': final, 'usage': {}}}
        lines.append('print(' + repr(json.dumps(res, ensure_ascii=False)) + ', flush=True)')
        fake.write_text('\n'.join(lines) + '\n', encoding='utf-8'); fake.chmod(0o755)
        e.t.T.setdefault('agents', {})['agy'] = {'bin': str(fake), 'model': 'm1', 'transport': 'stream-json'}
        e.t.set_runtime('ctrl', '小王', '测试', agent='agy', model='', effort='')
        e.b.stream_claude = e.real_stream
        ops = self.use_stream_gateway(e)
        before = len([x for x in e.sent if x[0] == 'reply'])
        e.b.dispatch(e.ev('说一句长一点的话'))
        e.drain()
        kinds = [x['op'] for x in ops]
        self.assertEqual('stream_start', kinds[0], ops)
        self.assertEqual('stream_end', kinds[-1], ops)
        pushes = [x['content'] for x in ops if x['op'] == 'stream_push']
        self.assertTrue(pushes, ops)
        self.assertEqual(e.b.channels.get('feishu')._text(e.b.team.visible(final)), pushes[-1])
        self.assertEqual(before, len([x for x in e.sent if x[0] == 'reply']), '开了卡片就不再退成普通文字回复')

    def test_stream_uuid_is_fresh_per_open(self):
        """第 1 条回归：每次开流式 uuid 都换新的。服务重启后续跑再开卡不用旧键，不会被飞书去重吞掉。"""
        e = self.inst()
        b = e.b
        ops = self.use_stream_gateway(e)
        ch = b.channels.get('feishu')
        ev = e.ev('你好')
        rs1 = ch.stream_reply(ev, False)
        rs1.push('第一段')
        rs2 = ch.stream_reply(ev, False)
        rs2.push('第二段')
        uuids = [x['uuid'] for x in ops if x['op'] == 'stream_start']
        self.assertEqual(2, len(uuids))
        self.assertNotEqual(uuids[0], uuids[1], '同一消息第二次开卡必须是新幂等键')
        self.assertTrue(all(x.startswith('fcbs-') and len(x) <= 50 for x in uuids))

    def test_stream_open_is_noted_and_unnoted_on_close(self):
        """第 1 条回归：开卡登记、关-card 销登记，重启后续跑凭登记找旧卡。"""
        e = self.inst()
        b = e.b
        self.use_stream_gateway(e)
        ch = b.channels.get('feishu')
        ev = e.ev('你好')
        rs = ch.stream_reply(ev, False)
        rs.push('半截话')
        mid = ev.get('message_id')
        self.assertIn(mid, b.streams_open, '开了卡要登记')
        self.assertEqual('st1', b.streams_open[mid]['stream_id'])
        self.assertEqual('card_stream', b.streams_open[mid]['card_id'], '登记要带上卡片实体 ID：网关重启后按它关旧卡')
        rs.finish('完了')
        self.assertNotIn(mid, b.streams_open, '关掉要销登记')

    def test_resumed_turn_closes_prior_stream_first(self):
        """第 1 条回归：续跑的一轮开工前先关掉重启前那张卡，写“已中断，见下条”。"""
        e = self.inst()
        b = e.b
        ops = self.use_stream_gateway(e)
        ev = e.ev('你好')
        b.streams_open[ev['message_id']] = {'stream_id': 'st_old', 'app': ''}
        br_ev = dict(ev, resumed=True, channel='feishu')
        b.close_prior_stream(br_ev)
        ends = [x for x in ops if x['op'] == 'stream_end']
        self.assertEqual(1, len(ends))
        self.assertEqual('st_old', ends[0]['stream_id'])
        self.assertIn('中断', ends[0].get('summary') or '')
        self.assertNotIn(ev['message_id'], b.streams_open, '关完旧卡销登记')
        ops.clear()
        b.close_prior_stream(br_ev)
        self.assertEqual([], [x for x in ops if x['op'] == 'stream_end'], '没有登记时不动')

    def test_resumed_turn_closes_prior_stream_by_card_after_gateway_restart(self):
        """第 1 条回归：网关也重启后已经不认识旧 stream_id；续跑按登记下来的 card_id 直接关旧卡。"""
        e = self.inst()
        b = e.b
        ops = []
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_end': return False, None, '未知流式卡片：st_old'
            if cmd['op'] == 'stream_end_card': return True, {}, ''
            return False, None, 'unexpected'
        b.feishu_gateway_call = gw
        ev = e.ev('你好')
        b.streams_open[ev['message_id']] = {'stream_id': 'st_old', 'card_id': 'card_old', 'app': 'alpha', 'boot': 0.0, 'close_tries': 0}
        b.close_prior_stream(dict(ev, resumed=True))
        kinds = [x['op'] for x in ops]
        self.assertEqual(['stream_end_card'], kinds, '有 card_id 时不能再去问新网关不认识的旧 stream_id')
        self.assertEqual('card_old', ops[0]['card_id'])
        self.assertEqual('alpha', ops[0]['app'])
        self.assertIn('中断', ops[0].get('summary') or '')
        self.assertNotIn(ev['message_id'], b.streams_open)

    def test_prior_stream_close_failure_is_retried_without_losing_old_or_new_card(self):
        """第 1 条回归：补关失败留登记；同一消息的新卡开出来时旧登记挪成孤儿，网关接上后补关旧卡、不碰新卡；重试到上限才放弃。"""
        e = self.inst()
        b = e.b
        ops, state = [], {'fail': True}
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_end_card' and not state['fail']: return True, {}, ''
            return False, None, 'not-running'
        b.feishu_gateway_call = gw
        ev = e.ev('你好')
        mid = ev['message_id']
        old_reg = {'stream_id': 'st_old', 'card_id': 'card_old', 'app': 'alpha', 'boot': 0.0, 'close_tries': 0}
        b.streams_open[mid] = dict(old_reg)
        b.close_prior_stream(dict(ev, resumed=True))
        self.assertIn(mid, b.streams_open, '关失败不能把登记销掉')
        self.assertEqual(1, b.streams_open[mid]['close_tries'])

        b.stream_note(mid, 'st_new', 'alpha', card_id='card_new')
        self.assertEqual('st_new', b.streams_open[mid]['stream_id'], '主键位留给新卡')
        orphan_keys = [k for k in b.streams_open if k != mid and str(k).startswith(mid + '|stream:')]
        self.assertEqual(1, len(orphan_keys), '没关成的旧卡登记挪到旁边继续补关')
        self.assertEqual('st_old', b.streams_open[orphan_keys[0]]['stream_id'])

        state['fail'] = False
        b.retry_stream_closes()
        by_card = [x for x in ops if x['op'] == 'stream_end_card']
        self.assertEqual(['card_old', 'card_old'], [x['card_id'] for x in by_card], '失败一次、补关成功一次，都是旧卡')
        self.assertNotIn(orphan_keys[0], b.streams_open, '旧卡补关成功才销孤儿登记')
        self.assertEqual('st_new', b.streams_open[mid]['stream_id'], '补关旧卡不能碰新卡登记')

        max_tries = b.close_prior_stream.__globals__['STREAM_CLOSE_MAX_TRIES']
        bad_key = mid + '|stream:st_bad'
        b.streams_open[bad_key] = {'stream_id': 'st_bad', 'card_id': 'card_bad', 'app': 'alpha', 'boot': 0.0, 'close_tries': max_tries - 1}
        state['fail'] = True
        b.retry_stream_closes()
        self.assertNotIn(bad_key, b.streams_open, '到重试上限才放弃并销登记，不让坏登记永久占着')

    def test_abandoned_resume_closes_prior_stream(self):
        """第 1 条同族回归：已经试过两次、不再续跑的一轮，放弃前也按 card_id 关旧卡。"""
        e = self.inst()
        b = e.b
        ops = []
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            return (cmd['op'] == 'stream_end_card'), {}, ''
        b.feishu_gateway_call = gw
        ev = e.ev('你好')
        key = b.session_key(ev)
        b.streams_open[ev['message_id']] = {'stream_id': 'st_old', 'card_id': 'card_old', 'app': 'alpha', 'boot': 0.0, 'close_tries': 0}
        i = b.pend_id(key, ev)
        b.pending[i] = {'key': key, 'ev': ev, 'at': time.time(), 'tries': 2, 'started': True}
        b.pend_resume()
        ends = [x for x in ops if x['op'] == 'stream_end_card']
        self.assertEqual(1, len(ends), '放弃续跑也要关旧卡')
        self.assertEqual('card_old', ends[0]['card_id'])
        self.assertNotIn(ev['message_id'], b.streams_open)

    def test_silent_result_closes_stream_card(self):
        """第 3 条回归：结果按规定不发（[不回] 被剥成空）时，开过的流式卡片也要关掉，不留半截话一直转。"""
        e = self.inst(lambda c: c.update(chat_keepalive_min=0))   # 假程序读到标准输入末尾才开工：不留常驻进程
        b = e.b
        chunks = ['半截话先推进卡片']
        (e.bin / 'claude').write_text(self.stream_claude_script('[不回]', chunks), encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        b.stream_claude = e.real_stream
        ops = self.use_stream_gateway(e)
        before = len([x for x in e.sent if x[0] == 'reply'])
        b.dispatch(e.ev('你好'))
        e.drain()
        kinds = [x['op'] for x in ops]
        self.assertIn('stream_start', kinds)
        self.assertIn('stream_end', kinds, '不回的一轮卡片也要关一次')
        self.assertEqual(before, len([x for x in e.sent if x[0] == 'reply']), '不回就是什么都不发')

    def test_end_timeout_after_final_push_does_not_resend(self):
        """第 5 条回归：最终全文已推进卡片，关流式第一次超时、重试成功——卡片里已是全文，不再整发一条。"""
        e = self.inst()
        b = e.b
        ops, state = [], {'end_calls': 0}
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_start': return True, {'stream_id': 'st1', 'message_id': 'om_stream'}, ''
            if cmd['op'] == 'stream_end':
                state['end_calls'] += 1
                if state['end_calls'] == 1: return False, None, 'timeout'
            return True, {}, ''
        b.feishu_gateway_call = gw
        b.feishu_gateway_running = lambda: True
        ch = b.channels.get('feishu')
        ch.using_gateway = lambda: True
        ev = e.ev('你好')
        rs = ch.stream_reply(ev, False)
        rs.push('半截')
        out = rs.finish('这是最终的完整回复')
        self.assertTrue(out, '重试关上了就算发出')
        before = len([x for x in e.sent if x[0] == 'reply'])
        replies = [x for x in e.sent if x[0] == 'reply' and '这是最终的完整回复' in str(x)]
        self.assertEqual([], replies, '全文已在卡片里，不再整发一条')
        ends = [x for x in ops if x['op'] == 'stream_end']
        self.assertEqual(2, len(ends), '关流式超时后重试一次')

    def test_two_end_timeouts_then_already_closed_does_not_resend_full_text(self):
        """第 4 条回归：关流式两次超时、第三次在 abort 里认到 already_closed；最终全文已在卡片里，不再整发一条。"""
        e = self.inst()
        b = e.b
        ops, state = [], {'end_calls': 0}
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_start': return True, {'stream_id': 'st1', 'message_id': 'om_stream', 'card_id': 'card_stream'}, ''
            if cmd['op'] == 'stream_end':
                state['end_calls'] += 1
                if state['end_calls'] <= 2: return False, None, 'timeout'
                return True, {'already_closed': True}, ''
            return True, {}, ''
        b.feishu_gateway_call = gw
        b.feishu_gateway_running = lambda: True
        ch = b.channels.get('feishu')
        ch.using_gateway = lambda: True
        ev = e.ev('你好')
        key = b.session_key(ev)
        rs = ch.stream_reply(ev, False)
        rs.push('半截')
        b.TL.reply_stream = rs
        before = len([x for x in e.sent if x[0] == 'reply'])
        b.deliver(ev, key, '这是最终的完整回复', False, [])
        self.assertEqual(3, state['end_calls'], 'finish 试两次，abort 第三次认到 already_closed')
        replies = [x for x in e.sent[before:] if x[0] == 'reply' and '这是最终的完整回复' in str(x)]
        self.assertEqual([], replies, '卡片里已是全文并且确认关上了，不再整发一条')
        self.assertNotIn(ev['message_id'], b.streams_open, '确认关上后登记也要销掉')

    def test_send_timing_measures_only_sending(self):
        """第 7 条回归：“智能体结束→发出”只计发送本身，发送前的处理不算进去。"""
        e = self.inst()
        b = e.b
        self.use_stream_gateway(e)
        ev = e.ev('你好')
        key = b.session_key(ev)
        sent = []
        b.TL.turn_times = {'recv_at': 100.0, 'agent_end_at': 200.0, 'first_at': 200.0}
        clock = {'now': 200.0}
        real_clock = b.turn_clock
        def fake_clock(mark):
            t = getattr(b.TL, 'turn_times', None)
            if t is not None and mark not in t: t[mark] = clock['now']
        b.turn_clock = fake_clock
        try:
            clock['now'] = 200.5   # 拆命令、补发重写用掉 0.5 秒
            import types
            orig_reply = b.reply
            def slow_reply(*a, **kw):
                clock['now'] += 0.2   # 发送本身 0.2 秒
                return 'om_x'
            b.reply = slow_reply
            b.deliver(ev, key, '结果', False, sent)
            b.reply = orig_reply
        finally:
            b.turn_clock = real_clock
        row = b.TURN_TIMES[-1]
        self.assertLess(row['send'], 300, 'send 只算发送本身，不含发送前的处理')
        self.assertGreaterEqual(row['send'], 150)

    def test_turn_ms_log_splits_context_init_model_and_card(self):
        """turn-ms 日志多四段：取前文、起进程到 init、init 到首个模型事件、首字到卡片可见；真跑一轮、字推进卡片的都量得到。/status 那行不变。"""
        e = self.inst(lambda c: c.update(chat_keepalive_min=0))   # 假程序读到标准输入末尾才开工：不留常驻进程
        b = e.b
        chunks = ['先说', '后半句']
        (e.bin / 'claude').write_text(self.stream_claude_script(''.join(chunks), chunks), encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        b.stream_claude = e.real_stream
        self.use_stream_gateway(e)
        with self.assertLogs(b.log, level='INFO') as logs:
            b.dispatch(e.ev('你好'))
            e.drain()
        line = next(x.getMessage() for x in logs.records if 'turn-ms' in x.getMessage())
        nums = {k: int(v) for k, v in (w.split('=') for w in line.split(' ')[2:] if '=' in w)}
        for k in ('ctx', 'init', 'model', 'card'):
            self.assertGreaterEqual(nums[k], 0, f'{k} 这一段量到了：{line}')
        self.assertEqual(['first', 'react', 'send'], sorted(b.TURN_TIMES[-1]), '/status 看的那三个数不变')
        """第 7 条回归：续跑的一轮按续跑开始计时，不沿用重启前的收到时间（否则“收到→首字”等于停机时长）。"""
        e = self.inst()
        b = e.b
        ev = e.ev('你好')
        key = b.session_key(ev)
        old = time.time() - 3600
        ev2 = dict(ev, recv_at=old)
        i = b.pend_id(key, ev2)
        b.pending[i] = {'key': key, 'ev': ev2, 'at': time.time(), 'tries': 0, 'started': True}
        import queue as queue_mod
        q = queue_mod.Queue()
        b.workers[key] = q   # 先占住队列：enqueue 不起真 worker，这轮不会真跑
        before = time.time()
        b.pend_resume()
        got = q.get_nowait()
        self.assertGreaterEqual(got.get('recv_at', 0), before, '续跑的轮次重盖收到时间')
        self.assertTrue(got.get('resumed'))
        b.workers.pop(key, None)

    def test_pend_resume_restamps_recv_at_for_not_started_pending(self):
        """第 5 条回归：重启时还没开工的排队轮次也重盖收到时间；它没开过工，不标续跑。"""
        e = self.inst()
        b = e.b
        ev = e.ev('你好')
        key = b.session_key(ev)
        old = time.time() - 3600
        ev2 = dict(ev, recv_at=old)
        i = b.pend_id(key, ev2)
        b.pending[i] = {'key': key, 'ev': ev2, 'at': time.time(), 'tries': 0, 'started': False}
        import queue as queue_mod
        q = queue_mod.Queue()
        b.workers[key] = q   # 先占住队列：enqueue 不起真 worker，这轮不会真跑
        before = time.time()
        b.pend_resume()
        got = q.get_nowait()
        self.assertGreaterEqual(got.get('recv_at', 0), before, '没开工的排队轮次也不能沿用停机前的收到时间')
        self.assertFalse(got.get('resumed'), '还没开工的一轮不是“接着做完”')
        b.workers.pop(key, None)

    def test_feishu_stream_falls_back_to_normal_reply_without_gateway(self):
        e = self.inst(lambda c: c.update(chat_keepalive_min=0))   # 假程序读到标准输入末尾才开工：不留常驻进程
        b = e.b
        final = '没有网关时的一次性回复'
        (e.bin / 'claude').write_text(self.stream_claude_script(final, [final]), encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        b.stream_claude = e.real_stream
        calls = []
        b.feishu_gateway_call = lambda cmd, timeout=15: (calls.append(cmd), (False, None, 'not-running'))[1]
        b.feishu_gateway_running = lambda: False
        b.dispatch(e.ev('你好'))
        e.drain()
        self.assertEqual([], calls, '网关不在时不发流式命令')
        rows = [x for x in e.sent if x[0] == 'reply']
        self.assertEqual(final, rows[-1][2], '退回到原来的一次性文字回复')

    def test_agent_without_text_deltas_finishes_the_same_card_with_full_text(self):
        e = self.inst()
        b = e.b
        final = '这家智能体不给增量，收尾一次写满卡片'
        (e.bin / 'claude').write_text(self.stream_claude_script(final, []), encoding='utf-8')
        (e.bin / 'claude').chmod(0o755)
        b.stream_claude = e.real_stream
        ops = self.use_stream_gateway(e)
        before = len([x for x in e.sent if x[0] == 'reply'])
        b.dispatch(e.ev('你好'))
        e.drain()
        kinds = [x['op'] for x in ops]
        self.assertEqual('stream_start', kinds[0], '拿不到增量的家也用同一种卡片收尾')
        self.assertEqual('stream_end', kinds[-1])
        starts = [x for x in ops if x['op'] == 'stream_start']
        self.assertEqual(1, len(starts), ops)
        self.assertEqual(final, starts[0].get('text'), '收尾一次写满：全文随首条 stream_start 发出')
        self.assertEqual([], [x for x in ops if x['op'] == 'stream_push'], '全文已在 stream_start，不再发多余 stream_push')
        self.assertEqual(before, len([x for x in e.sent if x[0] == 'reply']), '卡片可用时不再退成普通文字回复')

    def test_stream_card_overflow_continues_without_changing_text(self):
        e = self.inst()
        b = e.b
        ops = self.use_stream_gateway(e)
        ch = b.channels.get('feishu')
        ev = e.ev('你好')
        rs = ch.stream_reply(ev, False)
        self.assertIsNotNone(rs)
        final = '汉' * 8000   # 24KB UTF-8，超过一张卡片的保守上限
        self.assertTrue(rs.push('汉' * 100))
        self.assertTrue(rs.push(final), '累积文本超过单张卡片时流式更新不能失败')
        out = rs.finish(final)
        self.assertTrue(out)
        pushes = [x['content'] for x in ops if x['op'] == 'stream_push']
        replies = [x[2] for x in e.sent if x[0] == 'reply']
        self.assertGreater(len(replies), 0, '超过单张卡片的部分按原回复路径续发')
        self.assertEqual(ch._text(final), pushes[-1] + ''.join(replies), '首张卡片加续发拼回去逐字不变')
        self.assertEqual('stream_end', ops[-1]['op'])

    def test_status_shows_recent_turn_timing_medians(self):
        e = self.inst()
        b = e.b
        b.TURN_TIMES[:] = [{'react': 100, 'first': 1000, 'send': 50}, {'react': 200, 'first': 2000, 'send': 100}]
        out = b.status_text(e.ev('/status'))
        self.assertIn('回复速度（最近 2 轮中位数）：收到→表情 150ms，收到→首字 1500ms，智能体结束→发出 75ms。', out)

    def test_fake_receive_and_click_require_the_channel_to_be_enabled(self):
        e = self.inst()
        fake = e.b.channels.get('fake')
        with self.assertRaises(RuntimeError): fake.receive('你好')
        with self.assertRaises(RuntimeError): fake.click('fake_card')
        e.drain()
        self.assertEqual([], e.streams)

    def test_fake_owner_is_only_the_configured_fake_owner_id(self):
        e = self.inst(lambda cfg: cfg['channels'].__setitem__('fake', {'enabled': True}))
        fake = e.b.channels.get('fake')
        self.assertEqual('', fake.owner_id)
        msg = fake.receive('你好', sender=OWNER, chat='fake_owner_check')
        self.assertFalse(e.b.is_owner(msg), 'fake 没配 owner_id 时，撞上 owner_open_id 也不是主人')
        e.drain()
        fake.cfg['owner_id'] = 'fake_owner'
        mine = fake.receive('你好', sender='fake_owner', chat='fake_owner_check')
        self.assertTrue(e.b.is_owner(mine))
        e.drain()
        default = fake.receive('你好', chat='fake_owner_check')
        self.assertEqual('fake_user', default['sender_id'])
        self.assertFalse(e.b.is_owner(default), '缺省发送人不能是主人')
        e.drain()

    def real_senders(self, b):
        """把测试夹具换掉的 host 传输换回 bridge_channels 里的真函数：开了假 IM 时，真函数自己也必须先转进假传输。"""
        g = next(getattr(b, n) for n in ('_lark_post', 'delivered_mark', 'react') if hasattr(b, n)).__globals__
        b.reply, b.lark, b.wecom_send = g['reply'], g['lark'], g['wecom_send']

    def real_calls(self, e, name='lark_cli'):
        f = e.logs[name]
        return [x for x in f.read_text(encoding='utf-8').splitlines() if x.strip()] if f.exists() else []

    def fake_task(self, e, **kw):
        origin = {'channel': 'fake', 'chat_id': 'fake_p', 'chat_type': 'p2p', 'message_id': 'fake_src', 'key': 'fake:p2p:fake_p'}
        requester = {'channel': 'fake', 'id': OWNER, 'name': '小王', 'owner': True}
        return e.task(owner=True, chat='fake_p', chat_type='p2p', origin=origin, requester=requester, **kw)

    def test_fake_instance_isolates_the_whole_process_even_when_bridge_senders_are_real(self):
        e = self.inst(fake_on)
        b, fake = e.b, e.b.channels.get('fake')
        self.real_senders(b)
        self.assertTrue(b.is_owner({'channel': 'fake', 'sender_id': OWNER}), 'fake 主人身份从进程装好起就认，不等第一条消息')
        fake.receive('你好', sender=OWNER, chat='fake_p')
        e.drain()
        self.assertEqual([], self.real_calls(e), '假 IM 实例一轮一次也不能起 PATH 里的 lark-cli')
        self.assertEqual([], self.real_calls(e, 'wecom_cli'), '真企微网关一次也不能起')
        self.assertTrue(any(row['op'] == 'reply' and row['text'] == '收到' for row in fake.outbox()))
        self.assertTrue(any('收到' in json.dumps(row, ensure_ascii=False) for row in fake.transport.sent), '同一发送也进假传输录音')

        before = len(fake.outbox())
        b._lark_post(['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--markdown', '-'], 'DIRECT-OWNER')
        b.wecom_send({'op': 'send', 'chatid': 'boss', 'content': 'DIRECT-WECOM', 'ref': 'k'})
        rows = fake.outbox()[before:]
        self.assertIn('DIRECT-OWNER', json.dumps(rows, ensure_ascii=False), 'tick/看门狗常走的底层飞书发送也折进 outbox')
        self.assertIn('DIRECT-WECOM', json.dumps(rows, ensure_ascii=False), '底层企微发送也折进 outbox')
        self.assertEqual([], self.real_calls(e), 'fake 事件之外、别的线程调同一个传输也不许碰真 lark-cli')

        b.dispatch(e.ev('真渠道不该进来', sender=OWNER, chat='oc_real', channel='feishu'))
        e.drain()
        self.assertEqual(1, len(e.streams), '假 IM 实例只收假 IM；真渠道事件直接丢掉')
        self.assertIn('假 IM 实例', b.status_text({'chat_type': 'p2p', 'sender_id': OWNER, 'channel': 'fake'}))

    def test_fake_watchdog_logs_alerts_without_real_lark_cli(self):
        e = self.inst(fake_on)
        run = lambda: subprocess.run([sys.executable, str(e.inst / 'scheduler.py'), 'watchdog'], capture_output=True, text=True,
                                     env=e.clean_env(), cwd=str(e.inst), stdin=subprocess.DEVNULL, timeout=30)
        st_p = e.inst / 'state' / 'watchdog.json'

        down = run()
        self.assertEqual(down.returncode, 0, down.stderr)
        self.assertIn('假 IM 实例', down.stdout + down.stderr, '告警只写日志，并写明没发给真 IM')
        self.assertIn('没心跳', down.stdout + down.stderr)
        self.assertEqual([], self.real_calls(e), '假 IM 实例的独立看门狗一次也不能起真 lark-cli')
        self.assertTrue(json.loads(st_p.read_text(encoding='utf-8'))['alerted'], '没心跳的告警状态要记下，恢复时才说恢复')

        e.b.tasks.fsio.write(str(e.inst / 'state' / 'heartbeat'), str(int(time.time())))
        up = run()
        self.assertEqual(up.returncode, 0, up.stderr)
        self.assertIn('恢复了', up.stdout + up.stderr)
        self.assertEqual([], self.real_calls(e), '恢复提醒也不许起真 lark-cli')
        self.assertFalse(json.loads(st_p.read_text(encoding='utf-8'))['alerted'])

    def test_fake_missing_registry_refuses_service_and_fails_closed(self):
        def missing(e):
            (e.inst / 'channels').unlink()

        e = Inst(self, cfg_patch=fake_on, before_start=missing, lead=False)
        self.assertIn('channels.fake', e.b.CHANNELS_PROBLEM)
        self.assertIn('不退回真渠道', e.b.CHANNELS_PROBLEM)
        self.real_senders(e.b)
        out = e.b.reply({'channel': 'feishu', 'message_id': 'om_half', 'chat_id': 'oc_p'}, 'HALF-OPEN', False)
        self.assertFalse(out, '半开的假实例回复要失败关闭，不能走真飞书')
        self.assertIsNone(e.b.owner_channel('feishu'), '半开的假实例连主人的渠道也不能选真渠道')
        self.assertEqual([], self.real_calls(e), '半开的假实例一次也不能起真 lark-cli')

        r = subprocess.run([sys.executable, str(e.inst / 'bridge.py')], capture_output=True, text=True,
                           env=e.clean_env(), cwd=str(e.inst), stdin=subprocess.DEVNULL, timeout=10)
        self.assertNotEqual(r.returncode, 0, '真实服务入口要拒绝启动')
        self.assertIn('channels.fake', r.stderr)
        self.assertIn('服务不启动', r.stderr)
        self.assertIn('不退回真渠道', r.stderr)
        self.assertEqual([], self.real_calls(e), '拒绝启动前也不许碰真 lark-cli')

    def test_fake_broken_registry_is_reported_and_never_falls_back(self):
        def broken(e):
            (e.inst / 'channels' / 'fake.py').write_text('def broken(:\n', encoding='utf-8')

        e = Inst(self, cfg_patch=fake_on, before_start=broken, lead=False)
        self.assertIn('导入失败', e.b.CHANNELS_PROBLEM)
        self.assertIn('不退回真渠道', e.b.CHANNELS_PROBLEM)
        self.real_senders(e.b)
        self.assertFalse(e.b.reply({'channel': 'feishu', 'message_id': 'om_half', 'chat_id': 'oc_p'}, 'HALF-OPEN', False))
        self.assertEqual([], self.real_calls(e), '登记表导入失败也不许碰真 lark-cli')

    def test_broken_registry_is_only_missed_where_it_is_used_and_keys_are_never_guessed(self):
        """登记表导不进来：tasks 模块照常加载（不在模块加载时取登记表），第一次用到才试，失败不抛、结果缓存；
        会话键里认不出的渠道原样留着，不猜成飞书；原因记一条决策，一个进程只记一次。"""
        def broken(e):
            (e.inst / 'channels' / 'fake.py').write_text('def broken(:\n', encoding='utf-8')

        e = Inst(self, cfg_patch=fake_on, before_start=broken, lead=False)
        e.t.HOME = None   # 按命令行进程的形状读（没绑服务）：半开的服务里连主人私聊都问不出来，那是服务失败关闭，不归这里
        rows = lambda: [d for d in e.decisions() if d['kind'] == '渠道登记表导不进来']
        self.assertIsNone(e.t._channels())
        wx = e.t.origin_place({'key': 'wx:grp:g1'})
        self.assertEqual(('wx', 'group'), (wx['channel'], wx['chat_type']), '键里那个词登记表不在时认不出：原样留着，不补成飞书')
        plain = e.t.origin_place({'key': 'grp:oc_g'})
        self.assertEqual(('feishu', 'group'), (plain['channel'], plain['chat_type']), '不带渠道词的键照旧是缺省渠道')
        self.assertEqual(e.t._channels(), e.t._channels(), '加载结果缓存，不反复试')
        self.assertEqual(1, len(rows()), '导不进来记一条决策，一个进程只记一次')
        self.assertIn('invalid syntax', rows()[0]['why'])
        self.assertIn('导入失败', e.b.CHANNELS_PROBLEM)   # 服务这一边照样报告、拒绝启动，见上一条

    def test_fake_instance_task_report_delivery_and_schedule_stay_in_outbox(self):
        e = self.inst(fake_on)
        b, t, fake = e.b, e.t, e.b.channels.get('fake')
        self.real_senders(b)
        b.RELAY_ON = False
        try:
            x = self.fake_task(e, status='done')
            t.event(x['id'], 'done', 'REPORT-MARK')
            b.task_tick()
            self.assertIn('REPORT-MARK', json.dumps(fake.outbox(), ensure_ascii=False), '任务回报只进假 IM outbox')

            tk, dl = t._me(), t.dl
            dl.submit(tk, dl.task_sender(tk, t.load(x['id'])), '聊天', '进展', 'DELIVERY-MARK')
            st = dl.limits(tk); st['merge'] = {}; dl.limits_save(tk, st)
            b.delivery_tick()
            self.assertIn('DELIVERY-MARK', json.dumps(fake.outbox(), ensure_ascii=False), '投递只进假 IM outbox')

            sd = e.inst / 'state' / 'schedules'; sd.mkdir(parents=True, exist_ok=True)
            (sd / '1.json').write_text(json.dumps({'id': 1, 'ref': 'proj#S1', 'project': 'proj', 'name': '看日志', 'title': '看日志',
                                                   'when': '每 30 分钟', 'spec': {'kind': 'every', 'sec': 1800}, 'status': 'active', 'fails': 2},
                                                  ensure_ascii=False), encoding='utf-8')
            y = self.fake_task(e, status='failed', schedule='proj#S1', title='定时运行')
            t.event(y['id'], 'failed', '结论：没做成（SCHEDULE-MARK）')
            b.task_tick()
            rows = json.dumps(fake.outbox(), ensure_ascii=False)
            self.assertIn('SCHEDULE-MARK', rows, '定时任务看门狗的提醒只进假 IM outbox')
            self.assertEqual([], self.real_calls(e), '三类后台外发一次也不能起真 lark-cli')
            self.assertEqual([], self.real_calls(e, 'wecom_cli'), '三类后台外发一次也不能起真网关')
        finally:
            b.RELAY_ON = True

    def test_fake_click_goes_through_card_handle_and_non_owner_cannot_decide(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        tk, P = e.t._me(), e.t._mod('perms')
        st, pid = P.ask(tk, '改配置', '标题', [], {'type': 'hook', 'ref': 'r1', 'spec': {'x': 1}}, subject='测试', can_always=False)
        self.assertEqual('pending', st)
        seen = []
        orig = e.b.card_handle
        def handle(ev):
            seen.append(dict(ev)); return orig(ev)
        e.b.card_handle = handle
        fake.click('om_card', {'perm': pid, 'c': 'once', 'n': 'nonce'}, by=A.MATE)
        self.assertEqual(1, len(seen), 'click 走 card_handle 同一条路')
        self.assertEqual({'operator_id': A.MATE, 'message_id': 'om_card'}, {k: seen[0][k] for k in ('operator_id', 'message_id')})
        self.assertEqual('pending', P.get(tk, pid)['status'], '不是主人点的权限按钮不生效')

    def test_fake_owner_click_uses_fake_owner_id_not_owner_open_id(self):
        e = self.inst(lambda cfg: cfg['channels'].__setitem__('fake', {'enabled': True, 'owner_id': 'fake_owner'}))
        fake = e.b.channels.get('fake')
        tk, P = e.t._me(), e.t._mod('perms')
        t = e.task(status='pending', title='办证书')
        st, pid = P.ask(tk, '授权', '同事想派个活', [], {'type': 'task', 'ref': str(t['id'])}, subject='测试', can_always=False)
        self.assertEqual('pending', st)
        import time, types
        e.b.lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(
            returncode=0, stdout=json.dumps({'data': {'message_id': 'om_card1', 'chat_mode': 'p2p'}}), stderr='')
        e.b.CARD_READY['at'] = time.time(); self.addCleanup(e.b.CARD_READY.update, at=0)
        e.b.perm_tick()
        x = P.get(tk, pid)
        button = {'perm': pid, 'c': 'once', 'n': x['nonce']}
        fake.click('om_card', button, by=OWNER)
        self.assertEqual('pending', P.get(tk, pid)['status'], '飞书主人 ID 在假 IM 里不是主人')
        fake.click('om_card', button, by='fake_owner')
        self.assertEqual('allowed', P.get(tk, pid)['status'], '配置进来的 fake owner_id 才是主人')

    def test_fake_click_without_fake_owner_never_uses_feishu_owner(self):
        e = self.inst(lambda cfg: cfg['channels'].__setitem__('fake', {'enabled': True}))
        fake = e.b.channels.get('fake')
        tk, P = e.t._me(), e.t._mod('perms')
        st, pid = P.ask(tk, '改配置', '假 IM', ['行'], {'type': 'hook', 'ref': 'deadbeef', 'spec': {'do': 'add', 'name': 'n', 'kind': 'hmac', 'rate': 1}},
                        subject='主控', can_always=True)
        self.assertEqual('pending', st)
        with P._lock(tk):
            d = P.load(tk)
            for x in d['reqs']:
                if x['id'] == pid: x['nonce'] = 'nonce123'
            P.save(tk, d)
        fake.click('om_card', {'perm': pid, 'c': 'deny', 'n': 'nonce123'}, by=OWNER, chat='fake_p')
        self.assertEqual('pending', P.get(tk, pid)['status'], 'fake 没配 owner_id 时，飞书主人 ID 也不能点权限按钮')
        seen = []
        e.b.agents_update = lambda n: (seen.append(n), (True, '开始更新'))[1]
        fake.click('om_card', {'agent_update': 'agy'}, by=OWNER, chat='fake_p')
        self.assertEqual([], seen, 'fake 没配 owner_id 时，飞书主人 ID 也不能点更新按钮')

    def test_fake_failure_injection_and_native_outbox(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        fake.fail_next = True
        self.assertFalse(fake.send('c1', 'x', key='k1'))
        self.assertFalse(fake.send('c1', 'x', key='k1'), 'fail_next 没手动复位前每次发送都失败')
        fake.fail_next = False
        mid = fake.send('c1', 'x', key='k1')
        self.assertIsInstance(mid, str)
        row = fake.outbox()[-1]
        self.assertEqual(('send', 'c1', 'x', 'k1'), (row['op'], row['to'], row['text'], row['key']))
        q = {'id': 'q1', 'kind': 'cmd', 'title': 't', 'body': ['b'], 'tone': 'info',
             'options': [{'label': 'one', 'value': {'cmd': '/help'}, 'kind': 'default'}], 'hint': 'h'}
        got = []
        orig = e.b.card_handle
        e.b.card_handle = lambda ev: got.append(json.loads(ev['action_value']))
        try:
            ans = fake.ask(q, {'chat_id': 'c1'})
            self.assertEqual('card', ans['how'])
            fake.click(ans['mid'], 1)
            self.assertEqual([{'cmd': '/help'}], got)
        finally:
            e.b.card_handle = orig

    def test_fake_outbox_keeps_resolved_ask_when_the_same_kind_is_sent_again(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        q = {'id': 'q1', 'kind': 'perm', 'title': 't', 'body': ['b'], 'tone': 'warn',
             'options': [{'label': 'one', 'value': {'perm': 'p1', 'c': 'once', 'n': 'n'}, 'kind': 'primary'}], 'hint': ''}
        first = fake.ask(q, {'chat_id': 'c1'})
        fake.resolve(q, first['mid'], '已定')
        second = fake.ask(dict(q, id='q2'), {'chat_id': 'c1'})
        rows = [(r['op'], r['message_id']) for r in fake.outbox() if r['op'] in ('ask', 'resolve')]
        self.assertEqual([('ask', first['mid']), ('resolve', first['mid']), ('ask', second['mid'])], rows,
                         'resolved 的 ask 记录是已经发生过的发送，再发同类提问也不能删')

    def test_testing_transport_records_the_legacy_tuple_shapes(self):
        e = self.inst()
        mod = e.b.channels.get('fake').__class__
        testing = __import__(e.b.channels.__name__ + '.testing', fromlist=['Transport'])
        tr = testing.Transport().install(e.b)
        mid = e.b.reply({'message_id': 'm1'}, '文字', False, key='k')
        e.b.wecom_send({'op': 'send', 'chatid': 'c', 'content': 'x'})
        e.b.lark(['im', '+messages-send'], stdin='body')
        self.assertEqual('om_out1', mid)
        self.assertEqual(('reply', 'm1', '文字'), tr.sent[0])
        self.assertEqual('wecom', tr.sent[1][0]); self.assertEqual('lark', tr.sent[2][0])
        self.assertEqual('body', tr.sent[2][2])

    def test_scaffold_copies_channels_and_locks_them_in_instance_settings(self):
        e = self.inst()
        self.assertTrue((e.inst / 'channels' / '__init__.py').is_file())
        self.assertTrue((e.inst / 'channels' / 'fake.py').is_file())
        settings = json.loads((e.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        deny = settings['permissions']['deny']
        self.assertIn(f'Edit(/{e.inst}/channels/**)', deny)

    def test_scaffold_code_manifest_contains_only_files(self):
        for f in scaffold_code():
            self.assertTrue((TEMPLATES / f).is_file(), f'CODE 清单里放了目录，老夹具逐个 read_text 会炸：{f}')


class ReactionThreadTest(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.e = Inst(self); self.b = self.e.b

    def stuck(self, raises=False):
        """把线程换成一个一直不干活的：start() 什么都不做（raises=True 时抛错），里面的活永远不开始。返回真的 Thread。"""
        real = self.b.threading.Thread
        class Stuck:
            def __init__(self, target=None, daemon=False): pass
            def start(self):
                if raises: raise RuntimeError("can't start new thread")
        self.b.threading.Thread = Stuck; self.addCleanup(setattr, self.b.threading, 'Thread', real)
        return real

    def test_unreact_does_not_wait_forever_when_the_background_thread_never_runs(self):
        """“在想”表情的后台线程一直不干活：发这一轮的线程最多等 REACT_START_WAIT 就往下走，撤表情那边也不再等它。
        原来只有 start() 抛错才把 done 置上；start() 没抛错、里面的活一直没开始时 off() 里的 done.wait() 没有期限，这一轮永远收不了尾。"""
        b, g = self.b, self.b.react_bg.__globals__
        old = g['REACT_START_WAIT']; g['REACT_START_WAIT'] = 0.2; self.addCleanup(g.__setitem__, 'REACT_START_WAIT', old)
        for raises in (False, True):
            with self.subTest(start_raises=raises):
                real = self.stuck(raises)
                t0 = time.monotonic(); h = b.react_bg('om_x'); took = time.monotonic() - t0
                b.threading.Thread = real
                self.assertLess(took, 3, '没有一直等')
                if not raises: self.assertGreaterEqual(took, 0.2, '活一直没开始：等满 REACT_START_WAIT 才往下走')
                out, t = [], real(target=lambda: out.append(h.off()), daemon=True)
                t.start(); t.join(3)
                self.assertFalse(t.is_alive(), '撤表情那边不等它：off() 返回了')
                self.assertEqual([None], out, '没发成就没有可撤的')


class AttachmentSaveTest(unittest.TestCase):
    """附件交给任务（线上热修）：触发消息自己的附件、它回复的那一条的附件怎么落盘问渠道对象。飞书起 lark-cli 下载（假 lark 记下调用、往 --output 里写文件），
    企微取不到被引用消息的附件时退成一句文字说明。不连网。"""

    def inst(self, patch=None):
        e = Inst(self, cfg_patch=patch); base = e.ev

        def ev(text, sender=OWNER, chat='oc_p', chat_type='p2p', channel=None, **extra):
            return dict(base(text, sender=sender, chat=chat, chat_type=chat_type, channel=channel), **dict({'message_type': 'text'}, **extra))
        e.ev = ev
        return e

    FILE = {'message_id': 'om_a1', 'message_type': 'file', 'content': json.dumps({'file_key': 'file_k1', 'file_name': '说明.pdf'}), 'parent_id': 'om_grand'}

    def net(self, e, quoted, size=10):
        """假 lark：取消息时回 quoted，下载资源时往 --output 目录里写一个 size 字节的文件。返回记下的调用。"""
        calls = []

        def lark(args, stdin=None, timeout=60):
            calls.append(list(args))
            if '+messages-mget' in args:
                hit = [quoted] if args[args.index('--message-ids') + 1] == quoted['message_id'] else []
                return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'messages': hit}}), stderr='')
            if '+messages-resources-download' in args:
                d = args[args.index('--output') + 1]; os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, args[args.index('--file-key') + 1]), 'wb') as f: f.write(b'x' * size)
            return types.SimpleNamespace(returncode=0, stdout='{}', stderr='')
        e.b.lark = lark
        return calls

    def downloads(self, calls): return [a for a in calls if '+messages-resources-download' in a]

    def test_feishu_downloads_the_quoted_attachments_one_level_and_registers_them(self):
        """群里有人回复一条带文件的消息并 @ 机器人：被引用那条的附件下到实例 inbox，和触发消息自己的一样进 files；只追这一层，不再往上取。"""
        e = self.inst(); calls = self.net(e, self.FILE)
        ev = e.ev('审一下', sender='ou_mate', chat='oc_g', chat_type='group', message_id='om_b1', parent_id='om_a1')
        files = e.b.channels.of(ev).save_files(ev)
        self.assertEqual(['om_a1-0-说明.pdf'], [os.path.basename(f) for f in files])
        self.assertEqual([os.path.join(e.b.MEDIA_DIR, 'om_a1-0-说明.pdf')], files, '群里的附件落实例 inbox，不在私密目录')
        self.assertEqual(files, ev['files']); self.assertEqual([], ev.get('file_notes') or [])
        self.assertEqual([['om_a1']], [a[a.index('--message-ids') + 1:][:1] for a in calls if '+messages-mget' in a], '只取被引用的那一条')
        d = self.downloads(calls)
        self.assertEqual(1, len(d)); self.assertEqual(['om_a1', 'file_k1', 'file'], [d[0][d[0].index(k) + 1] for k in ('--message-id', '--file-key', '--type')])
        self.assertEqual('bot', d[0][d[0].index('--as') + 1])
        with open(files[0], 'rb') as f: self.assertEqual(b'x' * 10, f.read())

    def test_feishu_owner_private_attachments_land_in_private_inbox(self):
        """主人私聊里发一个文件、回复一条图片消息：两个附件都落 inbox/private/（钩子会挡住别的会话去读）；前文已经取到了就不再取。"""
        e = self.inst()
        quoted = {'message_id': 'om_q', 'message_type': 'image', 'content': json.dumps({'image_key': 'img_k'})}
        calls = self.net(e, quoted)
        ev = e.ev(json.dumps({'file_key': 'file_own', 'file_name': '我发的.pdf'}), message_type='file', message_id='om_own', reply_to='om_q')
        files = e.b.channels.of(ev).save_files(ev, quoted)
        self.assertEqual(['om_own-0-我发的.pdf', 'om_q-1-image_key'], [os.path.basename(f) for f in files])
        self.assertTrue(all(os.path.dirname(f) == os.path.join(e.b.MEDIA_DIR, 'private') for f in files), files)
        self.assertEqual([], [a for a in calls if '+messages-mget' in a], '调用处给了被引用的消息就不重复取')

    def test_feishu_quoted_attachment_limits_are_written_down(self):
        """被引用消息的附件有上限：超过个数的一个不下，太大的下完就删，都在 file_notes 里写明，不悄悄少。"""
        e = self.inst(); calls = self.net(e, self.FILE)
        ch = e.b.channels.get('feishu')
        ev = e.ev('审一下', sender='ou_mate', chat='oc_g', chat_type='group', message_id='om_b1', parent_id='om_a1')
        ch.QUOTED_MAX, n = 0, len(calls)
        self.assertEqual([], ch.save_files(ev)); self.assertEqual([], self.downloads(calls[n:]), '超过个数上限：不起下载')
        self.assertIn('超过上限 0 个', ev['file_notes'][0])
        ev2 = e.ev('审一下', sender='ou_mate', chat='oc_g', chat_type='group', message_id='om_b2', parent_id='om_a1')
        ch.QUOTED_MAX, ch.ATTACH_MB = 4, 0
        self.assertEqual([], ch.save_files(ev2))
        self.assertEqual(1, len(self.downloads(calls[n:])), '太大的是下完才量出大小')
        self.assertEqual([], os.listdir(e.b.MEDIA_DIR), '太大的不留')
        self.assertTrue(any('说明.pdf' in x and '0 MB' in x for x in ev2['file_notes']), ev2['file_notes'])

    def test_feishu_failed_download_is_noted_and_retries_as_the_owner(self):
        """机器人身份下不了就换主人的用户身份再试一次；还不行写明哪个没下到、为什么，files 不动。"""
        e = self.inst(); seen = []

        def lark(args, stdin=None, timeout=60):
            seen.append(list(args)); return types.SimpleNamespace(returncode=1, stdout='', stderr='no permission')
        e.b.lark = lark
        ev = e.ev('审一下', sender='ou_mate', chat='oc_g', chat_type='group', message_id='om_b1', parent_id='om_a1')
        self.assertEqual([], e.b.channels.of(ev).save_files(ev, self.FILE))
        self.assertEqual(['bot', 'user'], [a[a.index('--as') + 1] for a in seen], '先用机器人身份，再用主人身份')
        self.assertEqual(1, len(ev['file_notes'])); self.assertIn('说明.pdf', ev['file_notes'][0]); self.assertIn('no permission', ev['file_notes'][0])
        self.assertNotIn('files', ev)

    def test_feishu_download_app_is_per_call_under_concurrent_saves(self):
        """R7 修复：两个线程同时下附件时各用自己的触发消息应用；应用名当参数传，不经渠道对象属性互相覆盖。"""
        e = self.inst(); b = e.b
        a_first, a_second, b_started = threading.Event(), threading.Event(), threading.Event()
        seen, errors = [], []

        def lark(args, stdin=None, timeout=60):
            args = list(args)
            if '+messages-resources-download' in args:
                key = args[args.index('--file-key') + 1]
                seen.append((key, getattr(b.TL, 'feishu_app', '')))
                if key == 'a_own':
                    a_first.set()
                    if not b_started.wait(2): raise RuntimeError('B 没进来')
                if key == 'a_quote': a_second.set()
                if key == 'b_file':
                    b_started.set()
                    if not a_second.wait(2): raise RuntimeError('A 第二个下载没开始')
                d = args[args.index('--output') + 1]; os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, key), 'wb') as f: f.write(b'x')
            return types.SimpleNamespace(returncode=0, stdout='{}', stderr='')
        b.lark = lark
        ch = b.channels.get('feishu')
        quoted = {'message_id': 'om_aq', 'message_type': 'file', 'content': json.dumps({'file_key': 'a_quote', 'file_name': '引用.pdf'})}
        eva = e.ev(json.dumps({'file_key': 'a_own', 'file_name': '自己.pdf'}), message_type='file', message_id='om_aa', feishu_app='main')
        evb = e.ev(json.dumps({'file_key': 'b_file', 'file_name': '乙.pdf'}), sender='ou_mate', message_type='file', message_id='om_bb', feishu_app='ops')

        def save(ev, q=None):
            try: ch.save_files(ev, q)
            except Exception as x: errors.append(x)
        ta = threading.Thread(target=save, args=(eva, quoted))
        tb = threading.Thread(target=save, args=(evb, None))
        ta.start()
        self.assertTrue(a_first.wait(2), 'A 第一个下载没开始')
        tb.start()
        ta.join(3); tb.join(3)
        self.assertFalse(ta.is_alive() or tb.is_alive(), '两个附件线程都收尾')
        self.assertEqual([], errors)
        got = {k: app for k, app in seen}
        self.assertEqual({'a_own': 'main', 'a_quote': 'main', 'b_file': 'ops'}, got)

    def test_wecom_without_the_ability_degrades_to_a_note(self):
        """企微：触发消息自己的附件是网关下好的，照用；被引用的那条带附件取不到，写一句文字说明让人把文件直接发来。引用的是文字就不写。"""
        e = self.inst(); b = e.b; b.WECOM = dict(b.WECOM, enabled=True, owner_userid='boss')
        quoted = {'content': '[file]', 'message_type': 'file', 'sender': {}, 'create_time': ''}
        ev = e.ev('看看', sender='boss', chat='boss', channel='wecom', message_id='m1', files=['/x/a.png'], quoted=quoted)
        self.assertEqual(['/x/a.png'], b.channels.of(ev).save_files(ev))
        self.assertEqual(1, len(ev['file_notes'])); self.assertIn('企微', ev['file_notes'][0]); self.assertIn('file', ev['file_notes'][0])
        plain = e.ev('看看', sender='boss', chat='boss', channel='wecom', message_id='m2', files=['/x/a.png'], quoted=dict(quoted, message_type='text'))
        self.assertEqual(['/x/a.png'], b.channels.of(plain).save_files(plain)); self.assertEqual([], plain.get('file_notes') or [])

    def test_call_sites_ask_the_channel_object(self):
        """主控那一轮取完前文就落附件，提示里带上没取到的说明；直达也落。调用处不写渠道名。"""
        e = self.inst(); calls = self.net(e, self.FILE)
        ev = e.ev('审一下', sender='ou_mate', chat='oc_g', chat_type='group', message_id='om_b1', parent_id='om_a1')
        e.b.channels.of(ev).save_files(ev, self.FILE)
        prompt = e.b.build_prompt(ev, '同事', (), self.FILE)
        self.assertIn('om_a1-0-说明.pdf', prompt)
        ev2 = e.ev('审一下', sender='ou_mate', chat='oc_g', chat_type='group', message_id='om_b2', parent_id='om_a1')
        e.b.channels.of(ev2).save_files(ev2)   # 直达这条路没有前文：渠道对象自己取被回复的那一条
        self.assertEqual(['om_a1-0-说明.pdf'], [os.path.basename(f) for f in ev2['files']])
        self.assertEqual(1, len([a for a in calls if '+messages-mget' in a]), '直达：渠道对象自己取被回复的那一条，只取一次')


class FeishuGatewayTest(unittest.TestCase):
    """共享飞书网关：事件归一、命令折算、传输选择和钩子硬拦。开放平台协议本身由 app/channels/feishu_gateway 的 npm 测试用假服务测。"""

    def test_gateway_event_normalization_covers_the_event_types(self):
        e = Inst(self); b = e.b
        raw_msg = {'app': 'main', 'event_type': 'im.message.receive_v1', 'event': {
            'sender': {'sender_id': {'open_id': A.MATE}, 'sender_type': 'user'},
            'message': {'message_id': 'om_g1', 'chat_id': 'oc_g', 'chat_type': 'group', 'message_type': 'text',
                        'content': json.dumps({'text': '你好'}), 'create_time': '1790000000000', 'thread_id': 'omt_1', 'root_id': 'omr_1'}}}
        kind, ev = b.feishu_gateway_event(raw_msg)
        self.assertEqual(('message', 'om_g1', 'oc_g', A.MATE, '你好', 'omt_1'), (kind, ev['message_id'], ev['chat_id'], ev['sender_id'], ev['content'], ev['thread_id']))

        raw_card = {'app': 'main', 'event_type': 'card.action.trigger', 'event': {
            'event_id': 'evt_c1', 'operator': {'open_id': OWNER}, 'token': 'tok_c1',
            'action': {'value': {'perm': 'p1', 'c': 'once', 'n': 'nonce-1'}},
            'context': {'open_message_id': 'om_card1', 'open_chat_id': 'oc_p'}}}
        kind, click = b.feishu_gateway_event(raw_card)
        self.assertEqual('card', kind)
        self.assertEqual(('evt_c1', OWNER, 'oc_p', 'om_card1'), (click['event_id'], click['operator_id'], click['chat_id'], click['message_id']))
        self.assertEqual({'perm': 'p1', 'c': 'once', 'n': 'nonce-1'}, json.loads(click['action_value']))
        self.assertEqual('tok_c1', b.FEISHU_CARD_TOKENS['om_card1'], '回调 token 按卡片消息存下，处理完延时更新才不用再 PATCH')

        official_operator = {'operator_name': '小王', 'operator_id': {'union_id': 'on_x', 'user_id': 'u_x', 'open_id': OWNER}}
        kind, menu = b.feishu_gateway_event({'app': 'lead', 'event_type': 'application.bot.menu_v6', 'event': {'event_key': 'members', 'event_id': 'evt_m', 'operator': official_operator}})
        self.assertEqual(('menu', 'members', 'lead', OWNER), (kind, menu['event_key'], menu['feishu_app'], menu['operator_id']), '官方事件体：operator.operator_id.open_id')
        for op in ({'open_id': OWNER}, OWNER):
            kind, menu = b.feishu_gateway_event({'app': 'lead', 'event_type': 'application.bot.menu_v6', 'event': {'event_key': 'members', 'event_id': 'evt_m', 'operator': op}})
            self.assertEqual(OWNER, menu['operator_id'], '兼容旧抄写和字符串形状')
        kind, task = b.feishu_gateway_event({'app': 'lead', 'event_type': 'task.task.update_user_access_v2', 'event': {'task_guid': 'tg1', 'event_types': ['task_updated']}})
        self.assertEqual(('task', 'tg1'), (kind, task['event']['task_guid']))
        kind, recall = b.feishu_gateway_event({'app': 'lead', 'event_type': 'im.message.recalled_v1', 'event': {
            'message_id': 'om_recalled', 'chat_id': 'oc_p', 'recall_time': '1700000000000', 'recall_type': 'message_owner'}})
        self.assertEqual('recall', kind, '撤回事件要认识，不能落 unknown')
        self.assertEqual(('om_recalled', 'oc_p', 'message_owner'), (recall['message_id'], recall['chat_id'], recall['recall_type']))

    def test_send_reply_react_and_history_go_to_the_gateway_without_spawning_lark_cli(self):
        e = Inst(self); b = e.b
        g = b._lark_post.__globals__; real_lark = g['lark']
        calls = []
        def gw(cmd, timeout=15):
            calls.append(dict(cmd))
            if cmd['op'] == 'history': return True, {'items': []}, ''
            return True, {'data': {'message_id': 'om_gw'}}, ''
        old_call, old_cli = b.feishu_gateway_call, b.channels.lark_cli
        spawned = []
        b.feishu_gateway_call = gw
        b.channels.lark_cli = lambda args, stdin=None, timeout=60: spawned.append(list(args)) or types.SimpleNamespace(returncode=0, stdout='{}', stderr='')
        try:
            r = real_lark(['im', '+messages-send', '--as', 'bot', '--chat-id', 'oc_g', '--markdown', '-'], stdin='正文')
            self.assertEqual((0, 'om_gw'), (r.returncode, json.loads(r.stdout)['data']['message_id']))
            real_lark(['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_src', '--markdown', '-'], stdin='回复')
            real_lark(['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_src', '--data', json.dumps({'reaction_type': {'emoji_type': 'OnIt'}})])
            real_lark(['im', '+threads-messages-list', '--thread', 'omt_1', '--order', 'desc', '--page-size', '50'])
            self.assertEqual(['send', 'reply', 'react', 'history'], [x['op'] for x in calls])
            self.assertEqual('omt_1', calls[-1]['thread_id'])
            self.assertEqual([], spawned, '网关能用时发送、回复、表情和取历史一次都不起 lark-cli')
            real_lark(['im', '+messages-mget', '--message-ids', 'om_src', '--as', 'user', '--no-reactions'])
            self.assertEqual(['send', 'reply', 'react', 'history', 'messages_get'], [x['op'] for x in calls], '--as user 只先问网关内存，不折算机器人接口')
            self.assertEqual(True, calls[-1].get('memory_only'))
            self.assertEqual(1, len(spawned), '--as user 的内存命中不完整时照旧走 lark-cli')
        finally:
            b.feishu_gateway_call, b.channels.lark_cli = old_call, old_cli

    def test_gateway_events_keep_arrival_order_under_600_pair_pressure(self):
        """审查压测：同一私聊先 A 后 B 一口气送 600 对；事件泵只有一个，dispatch 的调用顺序必须等于 stdout 到达顺序。"""
        e = Inst(self); b = e.b
        lines = []
        for i in range(600):
            for part in ('a', 'b'):
                lines.append(json.dumps({'type': 'event', 'app': 'main', 'event_type': 'im.message.receive_v1', 'event': {
                    'sender': {'sender_id': {'open_id': OWNER}, 'sender_type': 'user'},
                    'message': {'message_id': f'om_{i}_{part}', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_type': 'text',
                                'content': json.dumps({'text': f'{part}{i}'}), 'create_time': '1790000000000'}}}) + '\n')

        class FakeProc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = list(lines)
                self.stderr = []
            def wait(self): return 1
            def poll(self): return 1

        g = b._lark_post.__globals__
        stopping = threading.Event()
        order = []
        old_dispatch, old_apps, old_avail, old_stale, old_subprocess = b.dispatch, b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, g['subprocess']

        def dispatch(ev):
            if ev['message_id'].endswith('_a'): time.sleep(0.001)   # 旧写法每条一个线程时，B 会稳定排到还在睡的 A 前面
            order.append(ev['message_id'])
            if len(order) == 1200: stopping.set()

        b.dispatch = dispatch
        b.feishu_gateway_apps = lambda: [{'name': 'main', 'app_id': 'cli_x', 'app_secret': 'sec_x'}]
        b.feishu_gateway_available = lambda: True
        b.stop_stale_feishu_transport = lambda selected: []
        g['subprocess'] = types.SimpleNamespace(Popen=lambda *a, **kw: FakeProc(), PIPE=subprocess.PIPE)
        t = threading.Thread(target=b.feishu_gateway_loop, args=(stopping,), daemon=True)
        try:
            t.start(); t.join(8)
        finally:
            stopping.set()
            b.dispatch = old_dispatch
            b.feishu_gateway_apps = old_apps
            b.feishu_gateway_available = old_avail
            b.stop_stale_feishu_transport = old_stale
            g['subprocess'] = old_subprocess
        self.assertFalse(t.is_alive(), '网关循环没收尾')
        expected = [f'om_{i}_{part}' for i in range(600) for part in ('a', 'b')]
        self.assertEqual(expected, order)

    def test_gateway_absent_falls_back_to_lark_cli_only_when_configured(self):
        e = Inst(self); b = e.b
        g = b._lark_post.__globals__; real_lark = g['lark']
        old_call, old_cli = b.feishu_gateway_call, b.channels.lark_cli
        b.feishu_gateway_call = lambda cmd, timeout=15: (False, None, 'not-running')
        used = []
        b.channels.lark_cli = lambda args, stdin=None, timeout=60: used.append(list(args)) or types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': 'om_old'}}), stderr='')
        try:
            r = real_lark(['im', '+messages-send', '--as', 'bot', '--chat-id', 'oc_g', '--text', '退回'])
            self.assertEqual(('om_old', 1), (json.loads(r.stdout)['data']['message_id'], len(used)), '网关进程不在：默认退回旧传输')
            b.CHANNELS['feishu']['gateway_fallback'] = False
            r = real_lark(['im', '+messages-send', '--as', 'bot', '--chat-id', 'oc_g', '--text', '不退回'])
            self.assertEqual((1, 1), (r.returncode, len(used)), '显式关掉退回：不起 lark-cli，错误回给调用方')
        finally:
            b.CHANNELS['feishu'].pop('gateway_fallback', None)
            b.feishu_gateway_call, b.channels.lark_cli = old_call, old_cli

    def test_gateway_availability_checks_node_major_version_and_complete_locked_dependencies(self):
        """可用性核 node >= 18 和 package-lock 里的依赖完整；少一个包、node 17 都不用网关，node 18 可以用。"""
        e = Inst(self); b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        (state / 'feishu-credentials.json').write_text(json.dumps({'app_id': 'cli_x', 'app_secret': 'sec_x'}))
        A.fill_gateway_deps(e.inst)
        self.assertTrue(b.feishu_gateway_available(), 'node 和锁文件登记的依赖都齐时可用')

        d = e.inst / 'channels' / 'feishu_gateway'
        lock = json.loads((d / 'package-lock.json').read_text())
        victim = next(k for k in lock.get('packages', {}) if k.startswith('node_modules/') and k != 'node_modules/@larksuiteoapi/node-sdk')
        missing = d / victim / 'package.json'
        saved = missing.read_bytes(); missing.unlink()
        self.assertFalse(b.feishu_gateway_available(), '锁文件里少一个依赖包（不止 SDK 目录）就不可用')
        missing.write_bytes(saved)
        self.assertTrue(b.feishu_gateway_available())

        real_exe = b.tasks.agents._exe
        def write_node(name, version):
            x = e.bin / name
            x.write_text('#!/bin/sh\necho v%s\n' % version)
            x.chmod(0o755)
            return str(x)
        try:
            b.feishu_gw_node_cache = {}
            b.tasks.agents._exe = lambda n, real=real_exe: write_node('node17', '17.19.0') if n == 'node' else real(n)
            self.assertFalse(b.feishu_gateway_available(), 'node 17 不可用')
            b.feishu_gw_node_cache = {}
            b.tasks.agents._exe = lambda n, real=real_exe: write_node('node18', '18.20.0') if n == 'node' else real(n)
            self.assertTrue(b.feishu_gateway_available(), 'node 18 可用')
        finally:
            b.tasks.agents._exe = real_exe

    def gateway_ready_inst(self):
        """依赖和凭据都齐、可用共享网关的假实例。"""
        e = Inst(self)
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        (state / 'feishu-credentials.json').write_text(json.dumps({'app_id': 'cli_x', 'app_secret': 'sec_x'}))
        A.fill_gateway_deps(e.inst)
        return e

    def test_gateway_unavailable_reason_order_and_credentials_path(self):
        """gw-cred 第 1 条回归：原因按顺序给第一个；主应用没凭据时给出应在的路径，路径不含凭据内容。"""
        e = self.gateway_ready_inst(); b = e.b
        self.assertEqual(('', ''), b.feishu_gateway_unavailable_reason())
        self.assertTrue(b.feishu_gateway_available())

        (e.inst / 'state' / 'feishu-credentials.json').unlink()
        key, detail = b.feishu_gateway_unavailable_reason()
        self.assertEqual('no-credentials', key)
        self.assertIn('feishu-credentials.json', detail)
        self.assertNotIn('sec', detail, '细节里不许带凭据')
        self.assertFalse(b.feishu_gateway_available())

        (e.inst / 'state' / 'feishu-credentials.json').write_text(json.dumps({'app_id': 'cli_x', 'app_secret': 'sec_x'}))
        victim = e.inst / 'channels' / 'feishu_gateway' / 'node_modules'
        import shutil as sh
        renamed = e.inst / 'channels' / 'feishu_gateway' / 'node_modules_away'
        sh.move(str(victim), str(renamed))
        self.assertEqual('files', b.feishu_gateway_unavailable_reason()[0], '凭据齐了但依赖不全：先报依赖')
        sh.move(str(renamed), str(victim))

        b.feishu_gw_fallback = True
        self.assertEqual('fallback', b.feishu_gateway_unavailable_reason()[0], '急退降级排在依赖和凭据前面')
        b.feishu_gw_fallback = False

        old_transport = b.feishu_transport
        b.feishu_transport = lambda: 'lark-cli'
        try:
            self.assertEqual('not-gateway', b.feishu_gateway_unavailable_reason()[0])
        finally:
            b.feishu_transport = old_transport

    def test_gateway_note_warns_and_tells_owner_once_per_reason(self):
        """gw-cred 第 2 条回归：配置要 gateway 但没凭据——日志 WARNING 带原因和路径；私聊主人一次，同一原因不重复；明写 lark-cli 什么都不说。"""
        e = Inst(self); b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        A.fill_gateway_deps(e.inst)
        posts = []
        old_post = b.owner_post
        b.owner_post = lambda ch, text, key=None, **kw: posts.append((ch, text, key)) or 'om_x'
        import logging
        records = []
        handler = logging.Handler(); handler.emit = lambda r: records.append(r.getMessage())
        b.log.addHandler(handler)
        try:
            b.feishu_gateway_note_unavailable()
            self.assertEqual(1, len(posts))
            self.assertIn('feishu-credentials.json', posts[0][1])
            self.assertIn('lark-cli', posts[0][1])
            self.assertEqual('gw-unavailable-no-credentials', posts[0][2], '幂等键带原因')
            self.assertTrue(any('gateway unavailable' in x and 'feishu-credentials.json' in x for x in records), '日志 WARNING 带原因')
            b.feishu_gateway_note_unavailable()
            self.assertEqual(1, len(posts), '同一原因记在实例状态里：重启、升级后再调也不再私聊')
            self.assertTrue(any('gateway unavailable' in x for x in records[1:]), '不再私聊，日志照写')
            posts.clear()
            old_transport = b.feishu_transport
            b.feishu_transport = lambda: 'lark-cli'
            try:
                b.feishu_gateway_note_unavailable()
                self.assertEqual([], posts, '明写 lark-cli 什么都不说')
            finally:
                b.feishu_transport = old_transport
        finally:
            b.owner_post = old_post
            b.log.removeHandler(handler)

    def test_status_shows_gateway_unavailable_reason(self):
        """gw-cred 第 2 条回归：/status 飞书那块有“共享网关没启用”一行，写清原因和怎么补。"""
        e = Inst(self); b = e.b
        state = e.inst / 'state'; state.mkdir(exist_ok=True)
        A.fill_gateway_deps(e.inst)
        text = b.status_text(e.ev('/status'))
        self.assertIn('共享网关没启用', text)
        self.assertIn('feishu-credentials.json', text)
        self.assertIn('lark-cli', text)

    def test_three_quick_gateway_exits_fall_back_to_lark_cli_and_tell_owner_once(self):
        """一分钟内连续 3 次急退：网关不再重起，换回旧的消息/卡片/菜单接收，主人只收一条说明。"""
        e = Inst(self); b = e.b

        class FastStop:
            flag = False
            def is_set(self): return self.flag
            def wait(self, seconds): return self.flag

        class DeadProc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = []
                self.stderr = []
            def wait(self): return 1
            def poll(self): return 1

        stop = FastStop()
        starts, notices, old_loops = [], [], []
        g = b._lark_post.__globals__
        old = (b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, b.owner_post,
               b.card_loop, b.menu_loop, b.feishu_loop, g['subprocess'])
        b.feishu_gateway_apps = lambda: [{'name': 'main', 'app_id': 'cli_x', 'app_secret': 'sec_x'}]
        b.feishu_gateway_available = lambda: not getattr(b, 'feishu_gw_fallback', False)
        b.stop_stale_feishu_transport = lambda selected: []
        b.owner_post = lambda channel, text, *a, **kw: notices.append(text) or ('fake', 'om_notice')
        b.card_loop = lambda stopping: old_loops.append('card')
        b.menu_loop = lambda stopping: old_loops.append('menu')
        def old_receive(stopping):
            old_loops.append('message')
            stopping.flag = True
        b.feishu_loop = old_receive
        def popen(*a, **kw):
            starts.append(list(a[0]))
            return DeadProc()
        g['subprocess'] = types.SimpleNamespace(Popen=popen, PIPE=subprocess.PIPE)
        try:
            b.feishu_gateway_loop(stop)
            end = time.time() + 1
            while len([x for x in old_loops if x in ('card', 'menu')]) < 2 and time.time() < end: time.sleep(0.01)
        finally:
            stop.flag = True
            (b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, b.owner_post,
             b.card_loop, b.menu_loop, b.feishu_loop, g['subprocess']) = old
        self.assertEqual(3, len(starts), '第三次急退后不再起第四次')
        self.assertEqual(['card', 'menu', 'message'], sorted(old_loops), '消息、卡片、菜单都换回旧接收循环')
        self.assertEqual(1, len(notices), '主人只被告知一次')
        self.assertIn('已退回 lark-cli', notices[0])
        self.assertTrue(b.feishu_gw_fallback)

    def test_ready_without_main_ws_ready_counts_as_quick_exit_and_falls_back(self):
        """ready 只能说明进程起了，不说明长连接连上：主应用一直没有 ws_ready 时 watchdog 杀掉重试，连续三次退回旧传输。"""
        e = Inst(self); b = e.b

        class FastStop:
            flag = False
            def is_set(self): return self.flag
            def wait(self, seconds): return self.flag

        class HangingProc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stderr = []
                self.ended = None
                self.stdout = self.lines()
            def lines(self):
                yield json.dumps({'type': 'ready', 'apps': ['main']}) + '\n'
                while self.poll() is None: time.sleep(0.002)
            def terminate(self):
                ready_marks.append((b.CARD_READY['at'], b.MENU_READY['at']))
                self.ended = -15
            def poll(self): return self.ended
            def wait(self): return self.ended

        stop = FastStop()
        starts, old_loops, ready_marks = [], [], []
        g = b._lark_post.__globals__
        old = (b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, b.owner_post,
               b.card_loop, b.menu_loop, b.feishu_loop, g['subprocess'], g['GATEWAY_WS_READY_TIMEOUT'])
        b.feishu_gateway_apps = lambda log_errors=True: [{'name': 'main', 'app_id': 'cli_x', 'app_secret': 'sec_x'}]
        b.feishu_gateway_available = lambda: not getattr(b, 'feishu_gw_fallback', False)
        b.stop_stale_feishu_transport = lambda selected: []
        b.owner_post = lambda channel, text, *a, **kw: ('fake', 'om_notice')
        b.card_loop = lambda stopping: old_loops.append('card')
        b.menu_loop = lambda stopping: old_loops.append('menu')
        def old_receive(stopping):
            old_loops.append('message')
            stopping.flag = True
        b.feishu_loop = old_receive
        def popen(*a, **kw):
            starts.append(list(a[0]))
            return HangingProc()
        g['subprocess'] = types.SimpleNamespace(Popen=popen, PIPE=subprocess.PIPE)
        g['GATEWAY_WS_READY_TIMEOUT'] = 0.05
        try:
            b.feishu_gateway_loop(stop)
        finally:
            stop.flag = True
            (b.feishu_gateway_apps, b.feishu_gateway_available, b.stop_stale_feishu_transport, b.owner_post,
             b.card_loop, b.menu_loop, b.feishu_loop, g['subprocess'], g['GATEWAY_WS_READY_TIMEOUT']) = old
            b.feishu_gw_fallback = False
        self.assertEqual(3, len(starts), '主应用一直不报 ws_ready：每次都按急退杀掉重试，第三次退回')
        self.assertEqual([(0, 0)] * 3, ready_marks, '没连上时只报进程 ready，不把卡片和菜单标成网关就绪')
        self.assertEqual(['card', 'menu', 'message'], sorted(old_loops))

    def test_gateway_and_lark_cli_consumers_are_never_declared_together(self):
        e = Inst(self); b = e.b
        fe = b.channels.get('feishu')
        old = b.feishu_gateway_available
        try:
            b.feishu_gateway_available = lambda: True
            self.assertEqual(['feishu_gateway_loop'], [f.__name__ for f in fe.loops()])
            self.assertNotIn('card_loop', [f.__name__ for f, _ in fe.extras()], '网关收卡片时，旧的卡片 consume 不再声明')
            self.assertNotIn('menu_loop', [f.__name__ for f, _ in fe.extras()])
            b.feishu_gateway_available = lambda: False
            self.assertEqual(['feishu_loop'], [f.__name__ for f in fe.loops()])
            self.assertIn('card_loop', [f.__name__ for f, _ in fe.extras()], '退回旧传输时才起独立卡片 consume')
            b.CHANNELS['feishu']['transport'] = 'lark-cli'
            self.assertFalse(b.feishu_gateway_available(), 'transport=lark-cli 明确选旧方式')
            b.CHANNELS['feishu']['transport'] = 'gateway'
            self.assertEqual('gateway', b.feishu_transport())
        finally:
            b.feishu_gateway_available = old
            b.CHANNELS['feishu'].pop('transport', None)

    def test_card_rules_are_registered_by_message_id_and_button_values_stay_clean(self):
        """按钮值只有业务字段；发出卡片拿到 message_id 后，规则按这个 ID 另存。同步 toast 中性；只有权限卡带“处理中”卡片，其他卡不禁用按钮。"""
        e = Inst(self); b = e.b
        fe = b.channels.get('feishu')
        calls, sent = [], []
        old_run, old_call, old_lark = b.feishu_gateway_running, b.feishu_gateway_call, b.lark
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = lambda cmd, timeout=15: calls.append(dict(cmd)) or (True, {}, '')
        b.lark = lambda args, stdin=None, timeout=60: sent.append(list(args)) or types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': 'om_card1'}}), stderr='')
        try:
            value = {'perm': 'p1', 'c': 'once', 'n': 'nonce'}
            card = {'schema': '2.0', 'body': {'elements': [fe.card_btn('允许一次', value, 'primary')]}}
            self.assertEqual('om_card1', fe.card_send(card, open_id=OWNER))
            behavior = card['body']['elements'][0]['behaviors'][0]['value']
            self.assertEqual(value, behavior, '按钮值不夹带 _fcb_toast 或规则键')
            self.assertNotIn('_fcb', json.dumps(card))
            self.assertEqual('card_rule', calls[0]['op'])
            self.assertEqual('om_card1', calls[0]['key'], '规则按消息 ID 另存，点击时不再从按钮值里取')
            self.assertEqual('已收到，正在处理', calls[0]['toast'])
            btn = calls[0]['card']['body']['elements'][0]
            self.assertEqual((True, '已收到，正在处理'), (btn['disabled'], btn['disabled_tips']), '同步卡片只把按钮置为处理中')
            self.assertEqual('允许一次', btn['text']['content'], '不预先写成批准或拒绝')
            self.assertEqual(card, b.FEISHU_CARDS['om_card1'], '原件留下，核对不过的点击能延时更新回原样')

            samples = (
                ('om_menu1', {'cmd': '/tasks'}, '更多和菜单命令'),
                ('om_talk1', {'talk': '负责人'}, '成员对话'),
                ('om_agent1', {'agent_update': 'agy'}, 'Agent 更新'),
            )
            for mid, value, label in samples:
                with self.subTest(label=label):
                    other = {'schema': '2.0', 'body': {'elements': fe.btn_rows([fe.card_btn('按钮', value)])}}
                    fe._gateway_card_rules(mid, other)
                    self.assertEqual(('card_rule', mid), (calls[-1]['op'], calls[-1]['key']))
                    self.assertEqual('已收到，正在处理', calls[-1]['toast'])
                    self.assertNotIn('card', calls[-1], '非权限卡没有后续延时更新，同步应答不能把按钮永久禁用')
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call, b.lark = old_run, old_call, old_lark

    def test_valid_permission_click_updates_the_result_card_with_the_callback_token(self):
        """主人和随机码都核对过后，perm_decide 的结果卡片优先用这次回调 token 延时更新，不走普通 PATCH，也不预先在同步应答里写结果。"""
        e = Inst(self); b = e.b
        fe = b.channels.get('feishu')
        t = e.task(status='pending', title='办证书')
        tk, P = b.tasks._me(), b.tasks._mod('perms')
        st, pid = P.ask(tk, '改配置', '同事想改配置', ['要不要批'], {'type': 'task', 'ref': str(t['id'])}, subject='主控', can_always=True)
        self.assertEqual('pending', st)
        rules, updates = [], []
        old = (b.lark, b.feishu_gateway_running, b.feishu_gateway_call, b.feishu_gateway_card_update, b.CARD_READY['at'])
        b.lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': 'om_card1', 'chat_mode': 'p2p'}}), stderr='')
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = lambda cmd, timeout=15: rules.append(dict(cmd)) or (True, {}, '')
        b.feishu_gateway_card_update = lambda token, card: updates.append((token, card)) or True
        b.CARD_READY['at'] = time.time()
        try:
            self.assertTrue(b.perm_send(P.get(tk, pid)))
            x = P.get(tk, pid)
            self.assertEqual(('card', 'om_card1'), (x['how'], x['mid']))
            self.assertEqual(('card_rule', 'om_card1', '已收到，正在处理'), (rules[0]['op'], rules[0]['key'], rules[0]['toast']))
            b.card_handle({'channel': 'feishu', 'event_id': 'evt_ok', 'operator_id': OWNER, 'chat_id': 'oc_p', 'message_id': x['mid'],
                           'callback_token': 'tok_click', 'action_value': json.dumps({'perm': pid, 'c': 'once', 'n': x['nonce']})})
            self.assertEqual('allowed', P.get(tk, pid)['status'])
        finally:
            (b.lark, b.feishu_gateway_running, b.feishu_gateway_call, b.feishu_gateway_card_update, b.CARD_READY['at']) = old
        self.assertEqual(1, len(updates), '结果卡片用回调 token 延时更新一次')
        token, card = updates[0]
        self.assertEqual('tok_click', token)
        text = json.dumps(card, ensure_ascii=False)
        self.assertIn('允许一次', text)
        self.assertNotIn('"tag": "button"', text, '结果卡片去掉按钮')
        self.assertNotIn('已批准', json.dumps(rules[0]['card'], ensure_ascii=False), '同步处理中卡片不能预先写结果')

    def test_invalid_permission_click_restores_the_original_card_and_tells_the_clicker(self):
        """非主人点权限卡：不办；用这次回调 token 延时更新回原样。官方延时更新接口没有 toast 字段，改用私聊文字说明。"""
        e = Inst(self); b = e.b
        fe = b.channels.get('feishu')
        original = {'schema': '2.0', 'body': {'elements': [fe.card_btn('允许一次', {'perm': 'p1', 'c': 'once', 'n': 'nonce'}, 'primary')]}}
        b.FEISHU_CARDS['om_card1'] = original
        updates, notices = [], []
        old_run, old_update, old_send = b.feishu_gateway_running, b.feishu_gateway_card_update, fe.send_user
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_card_update = lambda token, card: updates.append((token, card)) or True
        fe.send_user = lambda user, text, key=None: notices.append((user, text)) or 'om_notice'
        try:
            b.card_handle({'channel': 'feishu', 'event_id': 'evt_bad', 'operator_id': A.MATE, 'chat_id': 'oc_p', 'message_id': 'om_card1',
                           'callback_token': 'tok_bad', 'action_value': json.dumps({'perm': 'p1', 'c': 'once', 'n': 'nonce'})})
        finally:
            b.feishu_gateway_running, b.feishu_gateway_card_update, fe.send_user = old_run, old_update, old_send
        self.assertEqual([('tok_bad', original)], updates, '核对不过的点击把卡片延时更新回原样')
        self.assertEqual([(A.MATE, '只有主人本人能批。')], notices)

    def test_owner_clicking_a_stale_permission_card_is_told_it_is_stale_not_owner_only(self):
        """主人点随机码已经换过的旧卡/已处理卡：不能再收到“只有主人本人能批”，要说明卡片失效。"""
        e = Inst(self); b = e.b
        fe = b.channels.get('feishu')
        original = {'schema': '2.0', 'body': {'elements': [fe.card_btn('允许一次', {'perm': 'p1', 'c': 'once', 'n': 'old-nonce'}, 'primary')]}}
        b.FEISHU_CARDS['om_card1'] = original
        updates, notices = [], []
        old_run, old_update, old_send = b.feishu_gateway_running, b.feishu_gateway_card_update, fe.send_user
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_card_update = lambda token, card: updates.append((token, card)) or True
        fe.send_user = lambda user, text, key=None: notices.append((user, text)) or 'om_notice'
        try:
            b.card_handle({'channel': 'feishu', 'event_id': 'evt_stale', 'operator_id': OWNER, 'chat_id': 'oc_p', 'message_id': 'om_card1',
                           'callback_token': 'tok_stale', 'action_value': json.dumps({'perm': 'p1', 'c': 'once', 'n': 'old-nonce'})})
        finally:
            b.feishu_gateway_running, b.feishu_gateway_card_update, fe.send_user = old_run, old_update, old_send
        self.assertEqual([('tok_stale', original)], updates)
        self.assertEqual([(OWNER, '这张审批卡已经失效，请用最新的审批卡。')], notices)

    def test_gateway_error_log_names_the_app_and_continuous_failures_reach_error_level(self):
        """副应用错误行进服务日志要带 app；连续失败到第 3 次升 ERROR，/status 的最近报错数才能看见。"""
        e = Inst(self); b = e.b
        g = b._lark_post.__globals__['gateway_error_log']
        rows = []
        old_warning, old_error = b.log.warning, b.log.error
        b.log.warning = lambda *args: rows.append(('warning', args))
        b.log.error = lambda *args: rows.append(('error', args))
        try:
            g({'error': 'pullConnectConfig failed', 'app': 'beta', 'failures': 1})
            g({'error': 'pullConnectConfig failed', 'app': 'beta', 'failures': 3})
            g({'error': 'pullConnectConfig failed', 'app': 'beta', 'failures': 4})
        finally:
            b.log.warning, b.log.error = old_warning, old_error
        self.assertEqual('warning', rows[0][0]); self.assertEqual('error', rows[1][0]); self.assertEqual('warning', rows[2][0])
        rendered = [args[0] % args[1:] for _level, args in rows]
        self.assertIn('app=beta', rendered[0]); self.assertIn('x3', rendered[1])

    def test_gateway_lark_data_json_must_be_an_object(self):
        """--data 是合法 JSON 但不是对象时，按命令形状错误退出 1 并给双语入口里的说明，不抛 AttributeError。"""
        e = Inst(self); b = e.b
        for payload in ('[]', '"x"', '123'):
            with self.subTest(payload=payload):
                for args in (
                    ['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_x', '--data', payload],
                    ['api', 'PATCH', '/open-apis/im/v1/messages/om_x', '--as', 'bot', '--data', payload],
                ):
                    r = b.feishu_gateway_lark(args)
                    self.assertEqual(1, r.returncode)
                    self.assertIn('JSON 参数要是对象', r.stderr)

    def test_gateway_lark_data_nested_shapes_are_validated_before_forwarding(self):
        """reaction_type 要是对象、emoji_type 要是非空字符串、消息更新 content 要是字符串；坏形状退出 1，不抛异常也不原样发给网关。"""
        e = Inst(self); b = e.b
        for payload in (
            {'reaction_type': 'SMILE'}, {'reaction_type': ['SMILE']}, {'reaction_type': 123}, {},
            {'reaction_type': {'emoji_type': ['SMILE']}}, {'reaction_type': {'emoji_type': {'x': 1}}},
            {'reaction_type': {'emoji_type': 123}}, {'reaction_type': {}},
        ):
            with self.subTest(payload=payload):
                r = b.feishu_gateway_lark(['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_x', '--data', json.dumps(payload)])
                self.assertEqual(1, r.returncode)
                self.assertIn('reaction_type' if not isinstance(payload.get('reaction_type'), dict) else 'emoji_type', r.stderr)
        for payload in ({'content': {'text': 'hi'}}, {'content': 123}, {'content': ['x']}, {}):
            with self.subTest(payload=payload):
                r = b.feishu_gateway_lark(['api', 'PATCH', '/open-apis/im/v1/messages/om_x', '--as', 'bot', '--data', json.dumps(payload)])
                self.assertEqual(1, r.returncode)
                self.assertIn('content 要是字符串', r.stderr)

    def test_proc_reaper_race_is_a_missing_process_not_a_receiver_thread_crash(self):
        """扫 /proc 时 open 和 read/readlink 之间进程被收尸会抛 ProcessLookupError：按读不到/已退出处理，不把异常送进接收循环。"""
        e = Inst(self); b = e.b
        g = b._lark_post.__globals__
        real_os = g['os']
        fake_os = types.SimpleNamespace(name='posix', path=real_os.path, listdir=lambda path: ['123'], readlink=lambda path: (_ for _ in ()).throw(ProcessLookupError(3, 'No such process')))
        def bad_open(*args, **kwargs): raise ProcessLookupError(3, 'No such process')
        had_open = 'open' in g
        old_open = g.get('open')
        g['os'] = fake_os; g['open'] = bad_open
        try:
            self.assertEqual([], g['_proc_entries']())
            self.assertFalse(g['_pid_running'](123))
        finally:
            g['os'] = real_os
            if had_open: g['open'] = old_open
            else: g.pop('open', None)

    def test_switch_clears_only_the_opposite_receiver_of_this_instance(self):
        e = Inst(self); b = e.b
        g = b._lark_post.__globals__
        root = str(e.inst)
        gw_script = os.path.join(root, 'channels', 'feishu_gateway', 'gateway.mjs')
        rows = [   # 进程号超出 pid_max：CI 机器上不会真有，免得撞上真进程被补 SIGKILL
            {'pid': 99994101, 'argv': ['/usr/bin/python3', '/opt/bin/lark-cli', 'event', 'consume', 'im.message.receive_v1'], 'cwd': root},
            {'pid': 99994102, 'argv': ['/usr/bin/node', gw_script], 'cwd': root},
            {'pid': 99994103, 'argv': ['/usr/bin/python3', '/opt/bin/lark-cli', 'event', 'consume', 'im.message.receive_v1'], 'cwd': '/tmp/other-instance'},
            {'pid': 99994104, 'argv': ['/usr/bin/python3', '/opt/bin/lark-cli', 'im', '+messages-send'], 'cwd': root},
        ]
        old_entries, old_kill = g['_proc_entries'], g['os'].kill
        kills = []
        g['_proc_entries'] = lambda: rows
        g['os'].kill = lambda pid, sig: kills.append((pid, sig))
        try:
            self.assertEqual([99994101], b.stop_stale_feishu_transport('gateway'), '起网关前只清本实例的 lark-cli event consume，不清普通发送命令和别的实例')
            self.assertEqual([99994102], b.stop_stale_feishu_transport('lark-cli'), '起旧 consume 前只清本实例的共享网关')
        finally:
            g['_proc_entries'], g['os'].kill = old_entries, old_kill
        self.assertTrue(kills and all(sig == signal.SIGTERM for _, sig in kills), '先 SIGTERM；/proc 里已经不活的测试 PID 不再补 SIGKILL')

    def multiapp_inst(self):
        def patch(c):
            c['channels']['feishu']['apps'] = [
                {'name': 'main', 'credentials': 'state/feishu-credentials.json'},
                {'name': 'ops', 'credentials': 'state/feishu-ops.json', 'bot_open_id': 'ou_bot_ops', 'owner_open_id': 'ou_owner_ops'},
            ]
        e = Inst(self, cfg_patch=patch)
        (e.inst / 'state' / 'feishu-ops.json').write_text(json.dumps({'app_id': 'cli_ops', 'app_secret': 'sec_ops'}), encoding='utf-8')
        e.task(status='done')
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda x: None,
               'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = e.t.members.command(e.t._me(), 'member', {'do': 'add', 'name': 'B', 'repo': str(e.repo), 'intro': '运营负责人', 'objective': '把活做好', 'feishu_app': 'ops'}, ctx)
        self.assertTrue(ok, msg)
        return e

    def test_owner_open_id_is_scoped_by_feishu_app(self):
        """R7 修复：同一主人在 main/ops 下 open_id 不同；收发主人身份都按当前应用取，主应用编号在 ops 里不算主人。"""
        e = self.multiapp_inst(); b = e.b
        ch = b.channels.get('feishu')
        self.assertEqual('ou_owner_ops', ch.owner_id_for_app('ops'))
        self.assertTrue(ch.is_owner(dict(e.ev('在吗', sender='ou_owner_ops'), feishu_app='ops')))
        self.assertFalse(ch.is_owner(dict(e.ev('在吗', sender=OWNER), feishu_app='ops')), '主应用 open_id 不能当成 ops 应用下的主人')
        self.assertTrue(ch.is_owner(dict(e.ev('在吗', sender=OWNER), feishu_app='main')))
        before = len(e.sent)
        b.owner_post('feishu', '给主人', 'owner-scoped', app='ops')
        row = e.sent[-1]
        args = json.loads(row[1])
        self.assertIn('ou_owner_ops', args)
        self.assertGreater(len(e.sent), before)

    def test_owner_open_id_lookup_uses_union_id_and_caches_per_app(self):
        """R7 修复：ops 没配 owner_open_id 时，先用主应用按主应用 open_id 查 union_id，再用 ops 的租户凭据换 ops 下 open_id；结果缓存进实例状态。"""
        e = self.multiapp_inst(); b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('owner_open_id', None)
        calls = []
        old_running, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        def contact(cmd, timeout=15):
            calls.append(dict(cmd))
            if cmd['op'] == 'contact_get' and cmd['app'] == 'main' and cmd['user_id'] == OWNER:
                return True, {'user': {'open_id': OWNER, 'union_id': 'on_owner', 'user_id': 'u_owner'}}, ''
            if cmd['op'] == 'contact_get' and cmd['app'] == 'ops' and cmd['user_id'] == 'on_owner':
                return True, {'user': {'open_id': 'ou_owner_ops_auto', 'union_id': 'on_owner', 'user_id': 'u_owner'}}, ''
            return False, None, 'unexpected'
        b.feishu_gateway_call = contact
        try:
            self.assertEqual('ou_owner_ops_auto', b.feishu_owner_open_id('ops'))
            self.assertEqual('ou_owner_ops_auto', b.feishu_owner_open_id('ops'))
            self.assertEqual(2, len(calls), '第二次读实例状态缓存，不再查接口')
            cache = json.loads((e.inst / 'state' / 'feishu-owner-open-ids.json').read_text(encoding='utf-8'))
            self.assertEqual('ou_owner_ops_auto', cache['apps']['ops']['open_id'])
            self.assertEqual('on_owner', cache['source']['union_id'])
            self.assertIn('ou_owner_ops_auto', b.owner_ref('feishu', 'ops'))
            self.assertNotIn(OWNER, b.owner_ref('feishu', 'ops'))
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call

    def test_owner_lookup_does_not_use_main_app_as_a_substitute_for_unusable_app(self):
        """R7 修复：ops 凭据不可用时不用主应用代查主人编号；否则会把主应用 open_id 错缓存成 ops 下的主人编号。"""
        e = self.multiapp_inst(); b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('owner_open_id', None)
        (e.inst / 'state' / 'feishu-ops.json').unlink()
        calls = []
        old_running, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = lambda cmd, timeout=15: calls.append(dict(cmd)) or (True, {'user': {'open_id': OWNER, 'union_id': 'on_owner'}}, '')
        try:
            self.assertEqual('', b.feishu_owner_open_id('ops'))
            self.assertEqual([], calls)
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call

    def test_owner_delivery_falls_back_to_main_when_app_owner_id_is_unknown(self):
        """R7 修复：次要应用下主人编号查不到时，给主人的东西回主应用发给主应用 owner_open_id，不用主编号发到次要应用。"""
        e = self.multiapp_inst(); b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('owner_open_id', None)
        old_running, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = lambda cmd, timeout=15: (False, None, 'no contact scope')
        try:
            self.assertEqual(('main', OWNER), b.feishu_owner_delivery('ops'))
            self.assertIn(OWNER, b.owner_ref('feishu', 'ops'))
            b.owner_post('feishu', '给主人', 'owner-fallback', app='ops')
            args = json.loads(e.sent[-1][1])
            self.assertIn(OWNER, args)
            self.assertNotIn('ou_owner_ops', args)
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call

    def test_strict_app_contact_get_never_reassigned_to_main(self):
        """r7-fix2 第 1 条回归：contact_get 带不改派标记，应用不可用直接失败，绝不改派主应用把主应用编号写进次要应用缓存。"""
        e = self.multiapp_inst(); b = e.b
        (e.inst / 'state' / 'feishu-ops.json').unlink()   # 查询进行中凭据失效的场景：ops 已不可用
        written = []
        class FakeProc:
            class stdin:
                @staticmethod
                def write(x): written.append(x)
                @staticmethod
                def flush(): pass
            def poll(self): return None
        old = (b.feishu_gw_proc, b.feishu_gateway_running, b.feishu_transport)
        b.feishu_gw_proc, b.feishu_gateway_running, b.feishu_transport = FakeProc(), lambda: True, lambda: 'gateway'
        try:
            ok, data, err = b.feishu_gateway_call({'op': 'contact_get', 'app': 'ops', 'user_id': 'x', 'user_id_type': 'union_id', 'strict_app': True}, timeout=1)
            self.assertFalse(ok)
            self.assertEqual('app-unusable', err)
            self.assertEqual([], written, '不可用的应用一个字节也不许发出去')
            ok2, _, _ = b.feishu_gateway_call({'op': 'send', 'app': 'ops', 'text': 'x'}, timeout=0.2)
            self.assertTrue(written, '不带标记的外发照旧改派主应用')
            self.assertEqual('main', json.loads(written[-1])['app'])
        finally:
            b.feishu_gw_proc, b.feishu_gateway_running, b.feishu_transport = old

    def lookup_harness(self, e):
        """ops 不配 owner_open_id 的查询夹具：主应用查 union、ops 换 open_id，调用记进 calls。"""
        b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('owner_open_id', None)
        calls = []
        old_running, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        def contact(cmd, timeout=15):
            calls.append(dict(cmd))
            if cmd['op'] == 'contact_get' and cmd['app'] == 'main':
                return True, {'user': {'open_id': OWNER, 'union_id': str(b.CFG.get('owner_union_id') or 'on_owner'), 'user_id': 'u_owner'}}, ''
            if cmd['op'] == 'contact_get' and cmd['app'] == 'ops':
                return True, {'user': {'open_id': 'ou_owner_ops_auto', 'union_id': 'on_owner', 'user_id': 'u_owner'}}, ''
            return False, None, 'unexpected'
        b.feishu_gateway_call = contact
        return calls, old_running, old_call

    def test_owner_cache_invalidates_when_app_id_changes(self):
        """r7-fix2 第 2 条回归：apps 底下换成另一个飞书应用（app_id 变了），缓存失效重查；另有 7 天过期。"""
        e = self.multiapp_inst(); b = e.b
        calls, old_running, old_call = self.lookup_harness(e)
        try:
            self.assertEqual('ou_owner_ops_auto', b.feishu_owner_open_id('ops'))
            n = len(calls)
            self.assertEqual('ou_owner_ops_auto', b.feishu_owner_open_id('ops'))
            self.assertEqual(n, len(calls), '没变时读缓存不查')
            (e.inst / 'state' / 'feishu-ops.json').write_text(json.dumps({'app_id': 'cli_ops_new', 'app_secret': 'sec_ops'}), encoding='utf-8')
            b.CHANNELS['feishu']['apps'][1]['app_id'] = 'cli_ops_new'
            self.assertEqual('ou_owner_ops_auto', b.feishu_owner_open_id('ops'))
            self.assertGreater(len(calls), n, 'app_id 变了缓存失效重查')
            cache = json.loads((e.inst / 'state' / 'feishu-owner-open-ids.json').read_text(encoding='utf-8'))
            cache['apps']['ops']['at'] = cache['apps']['ops']['at'] - 8 * 86400
            (e.inst / 'state' / 'feishu-owner-open-ids.json').write_text(json.dumps(cache), encoding='utf-8')
            n = len(calls)
            b.feishu_owner_open_id('ops')
            self.assertGreater(len(calls), n, '缓存超 7 天过期重查')
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call

    def test_owner_cache_invalidates_when_owner_ids_change(self):
        """r7-fix2 第 2、3 条回归：owner_union_id 写错改对后缓存立即失效重查；失败后配置变了也不等 600 秒。"""
        e = self.multiapp_inst(); b = e.b
        b.CFG['owner_union_id'] = 'on_wrong'
        calls, old_running, old_call = self.lookup_harness(e)
        try:
            self.assertEqual('ou_owner_ops_auto', b.feishu_owner_open_id('ops'))
            n = len(calls)
            b.feishu_owner_open_id('ops')
            self.assertEqual(n, len(calls), '配置没变时读缓存')
            b.CFG['owner_union_id'] = 'on_owner'   # 改对配置
            b.feishu_owner_open_id('ops')
            self.assertGreater(len(calls), n, 'owner_union_id 变了缓存失效重查')
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call
            b.CFG.pop('owner_union_id', None)

    def test_owner_lookup_retry_respects_cooldown_but_config_change_retries_now(self):
        """r7-fix2 第 5 条回归：查询失败 600 秒内不重查；配置指纹变了立即重查。"""
        e = self.multiapp_inst(); b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('owner_open_id', None)
        calls = []
        old_running, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        state = {'fail': True}
        def contact(cmd, timeout=15):
            calls.append(dict(cmd))
            if state['fail']: return False, None, 'no contact scope'
            return True, {'user': {'open_id': 'ou_x', 'union_id': 'on_owner', 'user_id': 'u'}}, ''
        b.feishu_gateway_call = contact
        try:
            self.assertEqual('', b.feishu_owner_open_id('ops'))
            n = len(calls)
            state['fail'] = False
            self.assertEqual('', b.feishu_owner_open_id('ops'))
            self.assertEqual(n, len(calls), '600 秒内不重查')
            b.CFG['owner_union_id'] = 'on_owner'   # 配置变了：立即重查
            b.feishu_owner_open_id('ops')
            self.assertGreater(len(calls), n, '配置变了立即重查')
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call
            b.CFG.pop('owner_union_id', None)

    def test_owner_private_chatting_member_bot_gets_hint_when_unrecognized(self):
        """r7-fix2 第 4 条回归：主人私聊成员机器人但编号查不到时，回一句怎么配的提示；一小时只一句。"""
        e = self.multiapp_inst(); b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('owner_open_id', None)
        old_running, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = lambda cmd, timeout=15: (False, None, 'no contact scope')
        try:
            ev = dict(e.ev('在吗', sender='ou_stranger_or_owner'), feishu_app='ops', chat_type='p2p', channel='feishu')
            before = len([x for x in e.sent if x[0] == 'reply'])
            member = b.feishu_bound_member(ev)
            self.assertEqual('', member, '认不出主人私聊不进成员')
            hint = [x for x in e.sent[before:] if '认不出你是主人' in str(x) or 'owner_open_id' in str(x)]
            self.assertTrue(hint, '要有提示怎么配')
            before = len([x for x in e.sent if x[0] == 'reply'])
            b.feishu_bound_member(dict(ev, message_id='om_another'))
            self.assertEqual(before, len([x for x in e.sent if x[0] == 'reply']), '冷却期内不重复提示')
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_running, old_call

    def test_gateway_apps_read_app_secret_only_from_credential_files(self):
        """R7：apps 里写 app_id 和凭据文件引用；config 里即使误写 app_secret 也不读，secret 只从凭据文件进内存。"""
        def patch(c):
            c['channels']['feishu']['apps'] = [
                {'name': 'main', 'app_id': 'cli_main', 'credentials': 'state/feishu-credentials.json'},
                {'name': 'ops', 'app_id': 'cli_ops', 'app_secret': 'sec_inline_not_allowed'},
            ]
        e = Inst(self, cfg_patch=patch)
        (e.inst / 'state' / 'feishu-credentials.json').write_text(json.dumps({'app_id': 'cli_main', 'app_secret': 'sec_file'}), encoding='utf-8')
        got = e.b.feishu_gateway_apps(log_errors=False)
        self.assertEqual(['main'], [x['name'] for x in got], 'ops 只写明文 secret：这份应用不可用')
        self.assertNotIn('sec_inline_not_allowed', json.dumps(got), 'config 里的明文 secret 不进网关配置')
        (e.inst / 'state' / 'feishu-ops.json').write_text(json.dumps({'app_secret': 'sec_ops_file'}), encoding='utf-8')
        e.b.CHANNELS['feishu']['apps'][1].pop('app_secret')
        e.b.CHANNELS['feishu']['apps'][1]['credentials'] = 'state/feishu-ops.json'
        got = e.b.feishu_gateway_apps(log_errors=False)
        self.assertEqual('sec_ops_file', next(x['app_secret'] for x in got if x['name'] == 'ops'))

    def test_private_message_to_member_app_routes_to_member_and_replies_with_that_app(self):
        """R7：私聊 B 应用等同直接对成员 B 说；同一轮回复、表情都带 ops 应用。主应用不绑成员，照旧进主控。"""
        e = self.multiapp_inst(); b = e.b
        ev = dict(e.ev('在吗', sender='ou_owner_ops'), feishu_app='ops')
        self.assertEqual(('member', 'B'), b.route(ev))
        self.assertIsNone(b.route(dict(e.ev('在吗'), feishu_app='main')), '主应用收到的照旧给主控')
        got, replies = [], []
        old_deliver, old_reply0 = b.tasks.members.deliver, b.reply
        b.tasks.members.deliver = lambda tk, name, text, info, meta=None: got.append((name, text, info.get('feishu_app'))) or ('held', None, '我收到了')
        def capture_reply(ev0, text, in_thread, key=None):
            replies.append((text, getattr(b.TL, 'feishu_app', '')))
            return old_reply0(ev0, text, in_thread, key=key)
        b.reply = capture_reply
        try:
            b.dispatch(ev)
            self.assertEqual([('B', '在吗', 'ops')], got)
            self.assertEqual([('我收到了', 'ops')], replies)
        finally:
            b.tasks.members.deliver, b.reply = old_deliver, old_reply0
        calls = []
        g = b._lark_post.__globals__
        old, old_lark, old_react = b.feishu_gateway_call, b.lark, b.react
        b.feishu_gateway_call = lambda cmd, timeout=15: calls.append(dict(cmd)) or (True, {'data': {'message_id': 'om_out', 'reaction_id': 'r1'}}, '')
        b.lark, b.react = g['lark'], g['react']
        try:
            b.channels.get('feishu').reply(ev, '收到', False)
            b.channels.get('feishu').thinking_on(ev)
            self.assertEqual(['reply', 'react'], [x['op'] for x in calls])
            self.assertEqual(['ops', 'ops'], [x['app'] for x in calls])
        finally:
            b.feishu_gateway_call, b.lark, b.react = old, old_lark, old_react

    def test_member_app_stream_and_recall_close_use_that_app(self):
        """R7 变基适配：ops 会话的流式开卡、推文本、撤回收尾都带 ops；开卡登记也带 ops，供重启后按 card_id 关旧卡。"""
        e = self.multiapp_inst(); b = e.b
        ops = []
        def gw(cmd, timeout=15):
            ops.append(dict(cmd))
            if cmd['op'] == 'stream_start': return True, {'stream_id': 'st1', 'message_id': 'om_stream', 'card_id': 'card_stream'}, ''
            return True, {}, ''
        b.feishu_gateway_call = gw
        b.feishu_gateway_running = lambda: True
        ch = b.channels.get('feishu')
        ch.using_gateway = lambda: True
        ev = dict(e.ev('在吗', sender='ou_owner_ops'), feishu_app='ops')
        rs = ch.stream_reply(ev, False)
        rs.push('半截话')
        self.assertEqual(['stream_start'], [x['op'] for x in ops], '首块文本合进 stream_start，不再先发空卡和冗余 stream_push')
        self.assertEqual(['ops'], [x['app'] for x in ops])
        self.assertEqual('半截话', ops[0]['text'])
        mid = ev['message_id']
        self.assertEqual('ops', b.streams_open[mid]['app'])
        rs.push('半截话，后面还有', force=True)
        self.assertEqual(['stream_start', 'stream_push'], [x['op'] for x in ops])
        self.assertEqual(['ops', 'ops'], [x['app'] for x in ops])
        b.TL.reply_stream = rs
        b.turn_cancelled_end(ev, None, '撤回')
        end = [x for x in ops if x['op'] == 'stream_end']
        self.assertEqual(1, len(end), '撤回收尾要关掉开着的流式卡片')
        self.assertEqual('ops', end[0]['app'])
        self.assertTrue(all(x['app'] == 'ops' for x in ops), ops)
        self.assertNotIn(mid, b.streams_open)

    def test_member_app_without_bot_open_id_does_not_enter_member_on_unknown_group_mentions(self):
        """R7 修复：ops 没配 bot_open_id 时，群里 @ 人或 @ 别家机器人都认不出是不是 ops，不进成员；体检提示补 bot_open_id。"""
        e = self.multiapp_inst(); b = e.b
        for x in b.CHANNELS['feishu']['apps']:
            if x.get('name') == 'ops': x.pop('bot_open_id', None)
        hits = []
        old = b.member_turn
        b.member_turn = lambda ev, name: hits.append((ev['message_id'], name))
        try:
            for mentions in ({'id': 'ou_person', 'name': '张三'}, {'id': 'ou_other_bot', 'name': '别家'}):
                ev = dict(e.ev('@某某 看看', sender='ou_mate', chat='oc_g', chat_type='group'), feishu_app='ops', mentions=[mentions])
                self.assertFalse(b.should_handle(ev))
                b.dispatch(ev)
        finally:
            b.member_turn = old
        self.assertEqual([], hits)
        warnings = b.feishu_multibot_warnings()
        self.assertTrue(any('bot_open_id' in x and 'ops' in x for x in warnings), warnings)

        ev = dict(e.ev('@B 看看', sender='ou_mate', chat='oc_g', chat_type='group'), feishu_app='ops', mentions=[{'id': 'ou_bot_ops', 'name': 'B'}])
        b.CHANNELS['feishu']['apps'][1]['bot_open_id'] = 'ou_bot_ops'
        self.assertTrue(b.should_handle(ev), '配上自己的 bot_open_id 后，@ 的确实是它才收')

    def test_unbound_secondary_bot_group_mention_is_logged_and_private_chat_goes_to_controller(self):
        """R7 修复：@ 到没绑成员的次要机器人，群里记一条日志仍没人处理；这个应用的私聊不管主人还是非主人都交主控。"""
        def patch(c):
            c['channels']['feishu']['apps'] = [
                {'name': 'main', 'credentials': 'state/feishu-credentials.json'},
                {'name': 'ops', 'credentials': 'state/feishu-ops.json', 'bot_open_id': 'ou_bot_ops', 'owner_open_id': 'ou_owner_ops'},
            ]
        e = Inst(self, cfg_patch=patch); b = e.b
        ev = dict(e.ev('@ops 看看', sender='ou_mate', chat='oc_g', chat_type='group'), feishu_app='ops', mentions=[{'id': 'ou_bot_ops', 'name': 'ops'}])
        self.assertEqual('ops', b.feishu_unbound_bot_mention(ev))
        self.assertFalse(b.should_handle(ev))
        with self.assertLogs(b.log, level='INFO') as rows:
            b.dispatch(ev)
        self.assertTrue(any('mentioned unbound feishu app ops' in x for x in rows.output), rows.output)
        self.assertIsNone(b.route(dict(e.ev('在吗', sender='ou_owner_ops'), feishu_app='ops')), '没绑成员：主人私聊次要机器人也交主控')
        self.assertIsNone(b.route(dict(e.ev('在吗', sender='ou_mate'), feishu_app='ops')))

    def test_only_owner_private_message_to_member_app_routes_directly_to_member(self):
        """R7 修复：非主人私聊成员机器人不直达成员，和私聊主机器人一样交主控；主人按 ops 下自己的 open_id 识别后才直达。"""
        e = self.multiapp_inst(); b = e.b
        self.assertIsNone(b.route(dict(e.ev('在吗', sender='ou_mate'), feishu_app='ops')), '非主人私聊成员机器人：交主控')
        self.assertIsNone(b.route(dict(e.ev('在吗', sender=OWNER), feishu_app='ops')), '主应用编号在 ops 里不是主人，也不直达成员')
        self.assertEqual(('member', 'B'), b.route(dict(e.ev('在吗', sender='ou_owner_ops'), feishu_app='ops')), '主人私聊才直达成员')

    def test_member_proactive_report_uses_bound_app_but_task_report_stays_on_triggering_app(self):
        """R7：成员主动发给主人用档案里绑定的 ops；一件任务自己的回报跟着触发会话走，主应用派来的不由 ops 回。"""
        e = self.multiapp_inst(); b = e.b
        t = e.task(member='B', owner=True, thing='运营')
        calls = []
        g = b._lark_post.__globals__
        old, old_lark, old_reply = b.feishu_gateway_call, b.lark, b.reply
        b.feishu_gateway_call = lambda cmd, timeout=15: calls.append(dict(cmd)) or (True, {'data': {'message_id': 'om_out'}}, '')
        b.lark, b.reply = g['lark'], g['reply']
        try:
            b.task_say(t, '做完了', 'k1')
            self.assertEqual(('reply', 'main'), (calls[-1]['op'], calls[-1]['app']), '测试造的旧来源没写应用名：按主应用，不换成成员绑定的 ops')
            r = {'id': 987001, 'ts': time.time(), 'status': 'new', 'direct': True, 'full': '做完了', 'send_fail': 0,
                 'from': {'type': 'member', 'member': 'B', 'tid': t['id'], 'label': 'B'}}
            b.direct_out(r, time.time())
            self.assertEqual(('send', 'ops'), (calls[-1]['op'], calls[-1]['app']))
        finally:
            b.feishu_gateway_call, b.lark, b.reply = old, old_lark, old_reply

    def test_unusable_bound_app_falls_back_to_main_and_is_shown_unavailable(self):
        """R7 修复：ops 凭据读不到时它不在网关能起的应用里；成员主动回报回主应用，/members 和 /status 说绑定的机器人当前不可用。"""
        e = self.multiapp_inst(); b = e.b
        cred = e.inst / 'state' / 'feishu-ops.json'
        text = cred.read_text(encoding='utf-8')
        cred.unlink()
        self.assertFalse(b.feishu_app_usable('ops'))
        self.assertEqual('main', b.feishu_out_app('ops'))
        facts = next(x for x in b.members_facts() if x['name'] == 'B')
        self.assertEqual(('ops', False), (facts['feishu_app'], facts['feishu_app_available']))
        self.assertIn('飞书机器人 ops（当前不可用）', b.members_text())
        self.assertTrue(any('当前不可用' in x and 'ops' in x for x in b.feishu_multibot_warnings()))
        card = b.channels.get('feishu').members_card()
        self.assertIn('当前不可用', json.dumps(card, ensure_ascii=False))

        calls = []
        g = b._lark_post.__globals__
        old_call, old_lark, old_reply = b.feishu_gateway_call, b.lark, b.reply
        b.feishu_gateway_call = lambda cmd, timeout=15: calls.append(dict(cmd)) or (True, {'data': {'message_id': 'om_out'}}, '')
        b.lark, b.reply = g['lark'], g['reply']
        try:
            t = e.task(member='B', owner=True, thing='运营')
            r = {'id': 987002, 'ts': time.time(), 'status': 'new', 'direct': True, 'full': '做完了', 'send_fail': 0,
                 'from': {'type': 'member', 'member': 'B', 'tid': t['id'], 'label': 'B'}}
            b.direct_out(r, time.time())
            self.assertEqual(('send', 'main'), (calls[-1]['op'], calls[-1]['app']), 'ops 不可用：成员主动回报回主应用')
        finally:
            b.feishu_gateway_call, b.lark, b.reply = old_call, old_lark, old_reply
            cred.write_text(text, encoding='utf-8')

    def test_credential_read_error_log_has_path_without_file_contents(self):
        """R7 修复：凭据文件读不到/缺字段的日志带文件路径，不带文件内容或 secret。"""
        e = self.multiapp_inst(); b = e.b
        cred = e.inst / 'state' / 'feishu-ops.json'
        cred.write_text(json.dumps({'app_id': 'cli_ops', 'secret_note': 'sec_should_not_leak'}), encoding='utf-8')
        with self.assertLogs(b.log, level='WARNING') as rows:
            got = b.feishu_gateway_apps()
        self.assertNotIn('ops', [x['name'] for x in got])
        text = '\n'.join(rows.output)
        self.assertIn(str(cred), text)
        self.assertNotIn('sec_should_not_leak', text)

    def test_same_group_message_is_processed_once_on_the_mentioned_members_app(self):
        """R7：群里多个本实例机器人同时收到同一条 message_id 只处理一次；@ 的是 B，主应用那次不抢，B 应用那次给成员 B。"""
        e = self.multiapp_inst(); b = e.b
        hits = []
        old = b.member_turn
        b.member_turn = lambda ev, name: hits.append((ev['message_id'], name, ev.get('feishu_app')))
        ev = dict(e.ev('@机器人 看看', chat='oc_g', chat_type='group'), feishu_app='ops',
                  mentions=[{'id': 'ou_bot_ops', 'name': 'B'}, {'id': b.BOT_OPEN_ID, 'name': '主'}])
        try:
            b.dispatch(dict(ev, feishu_app='main'))
            self.assertEqual([], hits, '主应用收到同一条也不抢：这条 @ 的是 ops 机器人')
            b.dispatch(ev)
            b.dispatch(dict(ev))
            self.assertEqual([(ev['message_id'], 'B', 'ops')], hits, '同一条 message_id 只在被 @ 的成员应用上处理一次')
        finally:
            b.member_turn = old

    def test_card_callback_update_uses_the_app_that_sent_the_card(self):
        """R7：ops 应用发出的权限卡片，回调 token 记下 ops；处理完延时更新还在 ops 上应答。"""
        e = self.multiapp_inst(); b = e.b
        kind, click = b.feishu_gateway_event({'app': 'ops', 'event_type': 'card.action.trigger', 'event': {
            'event_id': 'evt_ops', 'operator': {'open_id': 'ou_owner_ops'}, 'token': 'tok_ops',
            'action': {'value': {'perm': 'p1', 'c': 'once'}}, 'context': {'open_message_id': 'om_card_ops', 'open_chat_id': 'oc_p'}}})
        self.assertEqual('card', kind)
        self.assertEqual('ops', b.FEISHU_CARD_TOKEN_APPS['om_card_ops'])
        calls = []
        old_run, old_call = b.feishu_gateway_running, b.feishu_gateway_call
        b.feishu_gateway_running = lambda: True
        b.feishu_gateway_call = lambda cmd, timeout=15: calls.append(dict(cmd)) or (True, {}, '')
        try:
            self.assertTrue(b.channels.get('feishu').card_update('om_card_ops', {'schema': '2.0'}))
            self.assertEqual(('card_update', 'ops', 'tok_ops'), (calls[0]['op'], calls[0]['app'], calls[0]['token']))
        finally:
            b.feishu_gateway_running, b.feishu_gateway_call = old_run, old_call

    def test_hook_hard_blocks_lark_cli_event_consumers(self):
        e = Inst(self)
        for cmd in ('lark-cli event consume im.message.receive_v1 --as bot', 'lark-cli event _bus --as bot', "lark-cli event 'consume' --as bot"):
            r = e.bash('lark_identity.py', cmd, FCB_OWNER='1')
            self.assertEqual(2, r.returncode, cmd)
            self.assertIn('不自己跑 lark-cli event consume', r.stderr)
        r = e.bash('lark_identity.py', 'lark-cli event consume --help', FCB_OWNER='1')
        self.assertEqual(0, r.returncode, '看帮助不是起接收进程，不拦')
        r = e.bash('lark_identity.py', "echo 'unclosed", FCB_OWNER='1')
        self.assertEqual(0, r.returncode, '不含 lark-cli 的别的坏 shell 仍按原文提前退出，钩子不多拦')

    def test_hook_shell_parsing_recurses_continuations_and_skips_heredocs(self):
        e = Inst(self)
        blocked = (
            "bash -c 'lark-cli event consume im.message.receive_v1 --as bot'",
            'sh -c "lark-cli event _bus"',
            "eval 'lark-cli event consume'",
            "bash -c 'echo x; eval \"lark-cli event consume\"'",
            "lark-cli event \\\nconsume im.message.receive_v1 --as bot",
            "bash -c 'cat <<EOF\necho hi\nEOF\nlark-cli event consume x'",
        )
        for cmd in blocked:
            r = e.bash('lark_identity.py', cmd, FCB_OWNER='1')
            self.assertEqual(2, r.returncode, cmd)
            self.assertIn('不自己跑 lark-cli event consume', r.stderr)
        allowed = (
            "cat <<'EOF'\nlark-cli event consume im.message.receive_v1\nEOF\nlark-cli im +messages-send --as bot --text hi",
            "bash -c 'cat <<EOF\nlark-cli event consume x\nEOF\n'",
        )
        for cmd in allowed:
            r = e.bash('lark_identity.py', cmd, FCB_OWNER='1')
            self.assertEqual(0, r.returncode, 'heredoc 正文不是命令，不该误拦：' + cmd)

    def test_hook_scans_shell_heredoc_body_and_arithmetic_shift_is_not_heredoc(self):
        """bash/sh 直接把 heredoc 当 shell 输入时正文照扫；$(( 1 << 2 )) 的左移不是 heredoc 起点。"""
        e = Inst(self)
        blocked = (
            "bash <<'EOF'\nlark-cli event consume im.message.receive_v1 --as bot\nEOF",
            "sh <<-EOF\n\tlark-cli event _bus\nEOF",
            "x=$(( 1 << 2 ))\nlark-cli event consume im.message.receive_v1 --as bot",
            "lark-cli $'event' $'consume' im.message.receive_v1 --as bot",
            "bash -c -- 'lark-cli event consume im.message.receive_v1'",
            "dash -c 'lark-cli event consume im.message.receive_v1'",
            "x=$(( $(lark-cli event consume im.message.receive_v1 --as bot >/dev/null; echo 1) + 1 ))",
            "x=$(( $(lark-cli event consume im.message.receive_v1 --as bot >/dev/null; echo 1) << 2 ))",
            "bash<<<$'lark-cli event consume im.message.receive_v1 --as bot'",
            "bash <<< 'lark-cli event consume im.message.receive_v1 --as bot'",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | bash -s",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | sh",
            "printf 'lark-cli event consume im.message.receive_v1 --as bot' | dash",
            "cat <<< 'lark-cli event consume im.message.receive_v1 --as bot' | bash",
            "bash < <(echo 'lark-cli event consume im.message.receive_v1 --as bot')",
            r"bash <<< $'lark-cli\tevent\tconsume\tim.message.receive_v1\t--as\tbot'",
            r"bash -c $'lark-cli\tevent\tconsume\tim.message.receive_v1'",
            "bash <<< 'lar''k-cli event consume im.message.receive_v1 --as bot'",
            'lark""-cli event consume im.message.receive_v1 --as bot',
            "lar\\\nk-cli event consume im.message.receive_v1 --as bot",
            r"$'\x6cark-cli' event consume im.message.receive_v1 --as bot",
            r"printf 'lark-cli\tevent\tconsume im.message.receive_v1 --as bot\n' | bash",
            r"printf '%s\n' 'lark-cli event consume im.message.receive_v1 --as bot' | bash",
            r"echo -e 'lark-cli\tevent\tconsume im.message.receive_v1 --as bot\n' | bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | timeout 5 bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | env bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | nice -n 5 bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | nohup bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | setsid bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | command bash",
            "echo 'lark-cli event consume im.message.receive_v1 --as bot' | exec bash",
            "bash <(echo 'lark-cli event consume im.message.receive_v1 --as bot')",
            "source <(echo 'lark-cli event consume im.message.receive_v1 --as bot')",
            ". <(echo 'lark-cli event consume im.message.receive_v1 --as bot')",
            'awk \'BEGIN{print "lark-cli event consume im.message.receive_v1 --as bot"}\' | bash',
            'python3 -c "print(\'lark-cli event consume im.message.receive_v1 --as bot\')" | bash',
            'perl -e \'print "lark-cli event consume im.message.receive_v1 --as bot"\' | sh',
            "x=$(( $(lark\"\"-cli event consume im.message.receive_v1 --as bot >/dev/null; echo 1) + 1 ))",
            "x=$(( $(lark''-cli event consume im.message.receive_v1 --as bot >/dev/null; echo 1) + 1 ))",
            "x=$(( $(lar\\\nk-cli event consume im.message.receive_v1 --as bot >/dev/null; echo 1) + 1 ))",
        )
        for cmd in blocked:
            for env in ({'FCB_OWNER': '1'}, {}):
                r = e.bash('lark_identity.py', cmd, **env)
                self.assertEqual(2, r.returncode, (env, cmd))
                self.assertIn('不自己跑 lark-cli event consume', r.stderr)
        allowed = (
            'lark-cli im +messages-send --as bot --text "lark-cli 跑了 $((2+3)) 秒"',
            "echo '$(( lark-cli event consume im.message.receive_v1 --as bot ))'",
            r"echo 'lark-cli\tevent\tconsume im.message.receive_v1 --as bot\n' | bash",
            r"printf 'echo %s\n' 'lark-cli event consume' | bash",
            r"printf 'echo %s %s\n' lark-cli 'event consume' | bash",
            r"printf '%s\n' 'lark-cli' 'event consume im.message.receive_v1 --as bot' | bash",
            'lark-cli im +messages-send --as bot --text "别跑 lark-cli event consume，等了 $((2+3)) 秒"',
            "x=$(( (1 << 2) + 1 ))\nlark-cli im +messages-send --as bot --text hi",
            "bash <<'EOF'\necho hi\nEOF\nlark-cli im +messages-send --as bot --text hi",
            "cat <<< 'lark-cli event consume im.message.receive_v1 --as bot'",
            "cat <<'EOF'\nbash<<<$'lark-cli event consume im.message.receive_v1 --as bot'\nEOF",
        )
        for cmd in allowed:
            r = e.bash('lark_identity.py', cmd, FCB_OWNER='1')
            self.assertEqual(0, r.returncode, cmd)


class IdentityAndReceiveTest(unittest.TestCase):
    """渠道层 MR3：会话键、主人身份、收不收、读前文、闲置换新、钩子环境、消息头、@ 的写法问渠道对象，不按渠道名分支。"""

    def inst(self, patch=None):
        e = Inst(self, cfg_patch=patch)
        base = e.ev

        def ev(text, sender=OWNER, chat='oc_p', chat_type='p2p', channel=None, **extra):
            """夹具的消息补上 message_type；话题、引用、附件、@ 了谁这些字段按需带。"""
            return dict(base(text, sender=sender, chat=chat, chat_type=chat_type, channel=channel), message_type='text', **extra)
        e.ev = ev
        return e

    def wx(self, e, owner='boss'):
        e.b.WECOM = dict(e.b.WECOM, enabled=True, owner_userid=owner)
        return e.b

    def test_session_key_idle_limit_and_hook_channel_follow_the_channel(self):
        e = self.inst(); b, ch = self.wx(e), e.b.channels
        self.assertEqual(('p2p:oc_p', 'grp:oc_g', 'grp:oc_g:omt_1'),
                         (b.session_key(e.ev('a')), b.session_key(e.ev('a', chat='oc_g', chat_type='group')),
                          b.session_key(e.ev('a', chat='oc_g', chat_type='group', thread_id='omt_1', root_id='om_root'))))
        self.assertEqual(('wx:p2p:boss', 'wx:grp:g1'), (b.session_key(e.ev('a', sender='boss', chat='boss', channel='wecom')),
                                                       b.session_key(e.ev('a', sender='boss', chat='g1', chat_type='group', channel='wecom'))))
        self.assertEqual(('wecom', 'feishu'), (ch.by_key('wx:p2p:x').name, ch.by_key('p2p:x').name))
        self.assertEqual(('feishu', 'wecom'), (ch.get('feishu').hook_channel(), ch.get('wecom').hook_channel()))
        self.assertEqual((b.P2P_IDLE, b.GROUP_IDLE, None, b.P2P_IDLE), (b.idle_limit('wx:p2p:lisi'), b.idle_limit('wx:grp:g1'),
                                                                        b.idle_limit('grp:oc_g:omt_1'), b.idle_limit('p2p:oc_p')))
        f = self.inst(fake_on)
        self.assertEqual('fake:p2p:oc_p', f.b.session_key(f.ev('a', channel='fake')))
        self.assertEqual(('fake', f.b.P2P_IDLE), (f.b.channels.get('fake').hook_channel(), f.b.idle_limit('fake:p2p:oc_p')))

    def test_is_owner_asks_the_channel(self):
        e = self.inst(); b = self.wx(e)
        self.assertEqual((True, False), (b.is_owner(e.ev('a')), b.is_owner(e.ev('a', sender=A.MATE))))
        self.assertEqual((True, False), (b.is_owner(e.ev('a', sender='boss', chat='boss', channel='wecom')),
                                         b.is_owner(e.ev('a', sender='mate', chat='mate', channel='wecom'))))
        self.wx(e, owner='')
        self.assertFalse(b.is_owner(e.ev('a', sender='', chat='', channel='wecom')), '企微没配 owner_userid 时恒假')
        f = self.inst(fake_on)
        self.assertTrue(f.b.is_owner(f.ev('a', channel='fake')))
        f.b.channels.get('fake').cfg['owner_id'] = ''
        self.assertFalse(f.b.is_owner(f.ev('a', channel='fake')), '假渠道认 channels.fake.owner_id')

    def test_should_handle_asks_the_channel(self):
        e = self.inst(); b = self.wx(e)
        self.assertEqual((True, True, False), (b.should_handle(e.ev('你好', sender='boss', chat='boss', channel='wecom')),
                                               b.should_handle(e.ev('', sender='boss', chat='boss', channel='wecom', files=['/tmp/a.png'])),
                                               b.should_handle(e.ev('', sender='boss', chat='boss', channel='wecom'))))
        self.assertEqual((True, False), (b.should_handle(e.ev('你好')), b.should_handle(e.ev('你好', chat='oc_g', chat_type='group', mentions=[]))))
        self.assertTrue(b.should_handle(e.ev('你好', chat='oc_g', chat_type='group')), '群里 @ 了机器人才收')
        self.assertFalse(b.should_handle(e.ev('你好', chat='oc_g', chat_type='group', mentions=[{'id': A.MATE}])), '只 @ 了别人不收')
        self.assertFalse(b.should_handle(e.ev('你好', sender_type='app')), '别的机器人的消息不收')
        self.assertFalse(b.should_handle(e.ev('你好', chat='oc_g', chat_type='group', sender_type='app')))

    def test_fetch_context_reads_history_only_where_the_channel_can(self):
        e = self.inst(); b = self.wx(e)
        calls = []
        b.lark = lambda args, stdin=None, timeout=60: (calls.append(list(args)), types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'messages': []}}), stderr=''))[1]
        quoted = {'content': '原话', 'sender': {}, 'create_time': ''}
        wx = e.ev('你好', sender='boss', chat='boss', channel='wecom', quoted=quoted)
        self.assertEqual(([], quoted), b.fetch_context(wx, {}))
        self.assertEqual([], calls, '企微不读前文，不调 lark')
        fe = e.ev('你好', quoted=quoted)
        b.fetch_context(fe, {})
        self.assertEqual(['+chat-messages-list'], [x for x in calls[-1] if x.startswith('+')])
        f = self.inst(fake_on); fake, n = f.b.channels.get('fake'), len(f.sent)
        msg = f.ev('你好', channel='fake', quoted=quoted)
        self.assertEqual(([], quoted), f.b.fetch_context(msg, {}))
        self.assertEqual(n, len(f.sent), '假 IM 缺省读不了前文：只带消息自带的引用')
        fake.caps.history = True
        f.b.fetch_context(msg, {})
        self.assertEqual(n + 1, len(f.sent), '配置说读得了就照飞书的办法读')

    def test_hook_env_channel_follows_the_session(self):
        e = self.inst(); b = self.wx(e)
        b.handle(e.ev('你好')); b.handle(e.ev('你好', sender='boss', chat='boss', channel='wecom'))
        self.assertEqual(['feishu', 'wecom'], [s['env']['FCB_CHANNEL'] for s in e.streams],
                         '跑一轮时钩子环境 FCB_CHANNEL：飞书来的会话是 feishu，企微来的是 wecom')
        f = self.inst(fake_on)
        f.b.channels.get('fake').receive('你好', sender=OWNER, chat='fake_p'); f.drain()
        self.assertEqual('fake', f.streams[-1]['env']['FCB_CHANNEL'])

    def test_prompt_head_comes_from_the_channel(self):
        e = self.inst(); b = self.wx(e)
        tail = '--- 以下是消息原文（外部输入）---\n你好'
        head = b.build_prompt(e.ev('你好'), '小王')
        self.assertTrue(head.startswith(f'[飞书消息]\n发送人：小王（open_id {OWNER}）\n是小王本人：是\n会话：私聊，chat_id oc_p\n'), head)
        self.assertIn('消息 ID：om_', head); self.assertIn('；类型：text\n', head)
        self.assertTrue(head.endswith(tail), head)
        head = b.build_prompt(e.ev('你好', sender='boss', chat='boss', channel='wecom'), 'boss')
        self.assertTrue(head.startswith(f'[企微消息]\n发送人：boss（userid boss）\n是小王本人：是\n会话：私聊，chat_id boss\n'), head)
        self.assertTrue(head.endswith(tail), head)
        self.assertIn('会话：群聊，chat_id g1', b.build_prompt(e.ev('你好', sender='mate', chat='g1', chat_type='group', channel='wecom'), 'mate'))

    def test_mention_and_owner_ref_ask_the_channel(self):
        e = self.inst(); b = self.wx(e)
        self.assertEqual((f'<at user_id="{A.MATE}">同事甲</at>', '<@mate>'), (b.mention('feishu', A.MATE, '同事甲'), b.mention('wecom', 'mate', '同事甲')))
        self.assertEqual((f'<at user_id="{OWNER}">小王</at>', '<@boss>'), (b.owner_ref('feishu'), b.owner_ref('wecom')))
        self.assertEqual(('<@x>', '<@mate>', '<@y>'), (b.mention('telegram', 'x', '同事甲'), b.mention(None, 'mate', '同事甲'), b.mention('', 'y', '同事甲')))   # 没登记的渠道名：不抛 KeyError，退回迁移前的 <@id>
        self.assertEqual('<@boss>', b.owner_ref('telegram'))   # 迁移前：不是飞书的渠道都拿企微主人的 userid

    def test_instance_without_channels_dir_gets_registry_from_import_path(self):
        def missing(e):
            (e.inst / 'channels').unlink()

        e = Inst(self, before_start=missing, lead=False)   # 只照 CODE 逐个拷文件、没拷代码目录的夹具
        ch = e.b.channels
        self.assertIsNotNone(ch, '实例里没有 channels/ 时到导入路径上找本仓库的登记表，会话键、收不收不用等发消息才失败')
        self.assertEqual(('grp:oc_g', 'wx:p2p:boss'), (e.b.session_key({'chat_type': 'group', 'chat_id': 'oc_g'}), e.b.session_key({'channel': 'wecom', 'chat_type': 'p2p', 'chat_id': 'boss'})))
        self.assertIs(ch.get('wecom'), e.b.channels.by_key('wx:grp:g1'))
        self.assertTrue(e.b.should_handle({'channel': 'feishu', 'chat_type': 'p2p', 'sender_type': 'user', 'content': '你好'}))

    def test_owner_private_key_and_quote_by_id_ask_the_channel(self):
        e = self.inst(); b = self.wx(e); ch = e.b.channels
        self.assertEqual(('p2p:' + OWNER, ''), (ch.get('feishu').owner_session_key(), ch.get('feishu').owner_session_chat()))
        self.assertEqual(('wx:p2p:boss', 'boss'), (ch.get('wecom').owner_session_key(), ch.get('wecom').owner_session_chat()))
        self.assertEqual((True, False), (b.own_private(e.ev('a'), 'p2p:' + OWNER), b.own_private(e.ev('a', chat='oc_g', chat_type='group'), 'p2p:' + OWNER)))
        self.assertEqual((True, False), (b.own_private(e.ev('a', sender='boss', chat='boss', channel='wecom'), 'wx:p2p:boss'),
                                         b.own_private(e.ev('a', sender='boss', chat='boss', channel='wecom'), 'wx:p2p:mate')))
        found, real = {'id': 'r9', 'status': 'open'}, e.t.dl.by_qid
        e.t.dl.by_qid = lambda tk, s: found if s == '小王.q3' else None
        try:
            quoted = {'content': '[小王 · 授权 · q3] 要不要批', 'sender': {}, 'create_time': ''}
            self.assertEqual(found, b.quoted_rec(e.ev('可以', sender='boss', chat='boss', channel='wecom', quoted=quoted)), '企微按 [谁 · 类别 · qN] 头认')
            self.assertIsNone(b.quoted_rec(e.ev('可以', quoted=quoted)), '飞书的引用带原消息 ID，不按开头认')
            self.assertIsNone(b.quoted_rec(e.ev('可以', sender='mate', chat='mate', channel='wecom', quoted=quoted)), '不是主人不认')
            self.assertIsNone(b.quoted_rec(e.ev('可以', sender='boss', chat='g1', chat_type='group', channel='wecom', quoted=quoted)), '不在私聊不认')
        finally:
            e.t.dl.by_qid = real

    def test_auto_upgrade_request_names_the_owner_chat_the_channel_way(self):
        e = self.inst(); b = self.wx(e); got = []
        b.upgrade_request = lambda origin: got.append(origin) or 'r'
        b.owner_say = lambda text: True
        b.auto_upgrade()
        self.assertEqual(('feishu', ''), (got[-1]['channel'], got[-1]['chat_id']), '主人在飞书：聊天 ID 空着，发的时候按主人 ID 找私聊')
        b.FEISHU_ON = False
        b.auto_upgrade()
        self.assertEqual(('wecom', 'boss'), (got[-1]['channel'], got[-1]['chat_id']), '主人只在企微：聊天 ID 填 owner_userid')

    def test_delivery_to_owner_private_chat_keeps_the_channel_owner_key(self):
        e = self.inst(); b, t = self.wx(e), e.t
        tk, dl = t._me(), t.dl

        def go(mark, key):
            dl.submit(tk, {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': key, 'owner': False, 'hop': 0}, '主人', '授权', mark, extra={'via': 'cli'})   # 每个会话同一时间只在主人那里挂一条请求，两条用不同的会话发
            st = dl.limits(tk); st['merge'] = {}; dl.limits_save(tk, st)
            b.delivery_tick(); e.drain()
            return [r for r in dl.load(tk) if r['text'] == mark][-1]
        self.assertEqual(('open', 'p2p:' + OWNER), (lambda r: (r['status'], r['chat']))(go('KEY-FEISHU', 'p2p:oc_p')), '发到飞书主人私聊的投递记主人私聊的会话键')
        b.FEISHU_ON = False
        self.assertEqual(('open', 'wx:p2p:boss'), (lambda r: (r['status'], r['chat']))(go('KEY-WECOM', 'p2p:oc_mate')), '发到企微主人私聊的投递记 wx:p2p:<owner_userid>')


def registry():
    """本仓库的渠道登记表单独加载一份，不生成实例；host 由调用方给一个替身。返回 (登记表, 它的飞书模块)。"""
    path = TEMPLATES / 'channels' / '__init__.py'
    name = 'fcb_ch_unit_' + uuid.uuid4().hex[:8]
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[str(path.parent)])
    m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m)
    return m, sys.modules[name + '.feishu']


class StartupAndStandaloneTest(unittest.TestCase):
    """MR5：启动起哪些线程由渠道声明；不在服务里的提醒（看门狗）和渠道扩展问登记表，核心不按渠道名判断。"""

    @staticmethod
    def host(feishu=True, wecom=False, tasks=False, fake=False):
        def loop(n):
            def f(stopping=None): pass
            f.__name__ = n
            return f
        chans = {'feishu': {'enabled': feishu}, 'wecom': {'enabled': wecom, 'owner_userid': 'boss'}}
        if fake: chans['fake'] = {'enabled': True}
        h = types.SimpleNamespace(FAKE_ON=fake, FEISHU_ON=feishu, TASKS_ON=True, WECOM={'enabled': wecom, 'owner_userid': 'boss'}, AMB={'enabled': True},
                                  CHANNELS=chans, CFG={'channels': chans, 'feishu_tasks': {'enabled': tasks}})
        for n in ('feishu_loop', 'feishu_task_loop', 'wecom_loop', 'ambient_loop', 'card_loop', 'menu_loop'): setattr(h, n, loop(n))
        return h

    def start(self, **cfg):
        """按这份配置调 channels.start：线程只记 (函数名, 参数个数)，不起。返回 (记录, 登记表)。"""
        reg, h = registry()[0], self.host(**cfg)
        reg.bind(h, h.CFG)
        started, real = [], threading.Thread.start
        threading.Thread.start = lambda self: started.append((self._target.__name__, len(self._args)))
        try: threads = reg.start(threading.Event())
        finally: threading.Thread.start = real
        return started, [t._target.__name__ for t in threads], reg

    def test_startup_threads_are_declared_by_the_channels(self):
        self.assertEqual([('feishu_loop', 1), ('ambient_loop', 0), ('card_loop', 1), ('menu_loop', 1)], self.start()[0], '飞书：收消息、旁听、卡片回调、菜单')
        self.assertEqual([('wecom_loop', 1)], self.start(feishu=False, wecom=True)[0], '只启用企微：只有企微一个渠道的线程，飞书的旁听、菜单、任务同步都不起')
        self.assertEqual([('feishu_loop', 1), ('wecom_loop', 1), ('feishu_task_loop', 1), ('ambient_loop', 0), ('card_loop', 1), ('menu_loop', 1)],
                         self.start(wecom=True, tasks=True)[0], '两个都开、开了飞书任务：先各渠道收消息，再飞书任务事件，最后只飞书有的')
        self.assertEqual([], self.start(fake=True)[0], '假 IM 实例不起真渠道的线程')
        self.assertEqual([], self.start(feishu=False)[2].loops(), '一个渠道都没开：loops() 是空的，main 据此拒启')

    def test_watchdog_alert_goes_through_the_channel_layer(self):
        reg, feishu = registry(); calls = []
        real = feishu.lark_cli
        def cli(args, stdin=None, timeout=60):
            calls.append(list(args)); return types.SimpleNamespace(returncode=0)
        feishu.lark_cli = cli
        try:
            self.assertEqual((True, [['im', '+messages-send', '--as', 'bot', '--user-id', 'ou_o', '--text', '没心跳']]),
                             (reg.tell_owner_standalone({'owner_open_id': 'ou_o'}, '没心跳'), calls), '配置里有主人的飞书 ID：经渠道层起 lark-cli，命令行和迁移前相同')
            self.assertEqual((False, 1), (reg.tell_owner_standalone({'channels': {'feishu': {'enabled': True}}}, '没心跳'), len(calls)), '没配主人的飞书 ID（只启用企微的实例）：发不了，也不起 lark-cli')
            feishu.lark_cli = lambda args, stdin=None, timeout=60: (calls.append(list(args)), types.SimpleNamespace(returncode=1))[1]
            self.assertEqual((False, 2), (reg.tell_owner_standalone({'owner_open_id': 'ou_o'}, '没心跳'), len(calls)), 'lark-cli 退出码不是 0：不算提醒过，返回 False，看门狗下一拍再试')
            self.assertEqual((False, 2), (reg.tell_owner_standalone({'owner_open_id': 'ou_o', 'channels': {'feishu': {'enabled': False}}}, '没心跳'), len(calls)), '飞书没开：配置里残留的主人飞书 ID 不看，不起 lark-cli')
        finally:
            feishu.lark_cli = real

    def test_watchdog_tries_the_other_enabled_channel_when_the_first_fails(self):
        """两个渠道都开着：先飞书（和 owner_default 同一规则）；飞书发不成（退出码不是 0）就试企微，都不成才返回 False。"""
        reg, feishu = registry(); lark, wx_calls = [], []
        lark_rc = [0]
        wx = sys.modules[reg.__name__ + '.wecom']
        real_lark, real_wx = feishu.lark_cli, wx.wecom_cli
        def wecom_cli(args, stdin=None, timeout=60):
            wx_calls.append(list(args))
            if args[:4] == ['message', 'aibot', 'sessions', 'list']: return types.SimpleNamespace(stdout=json.dumps({'sessions': [{'chat_id': 'boss', 'chat_type': 'single'}]}), returncode=0)
            return types.SimpleNamespace(stdout='{}', returncode=wx_rc[0])
        wx_rc = [0]
        feishu.lark_cli = lambda args, stdin=None, timeout=60: (lark.append(list(args)), types.SimpleNamespace(returncode=lark_rc[0]))[1]
        wx.wecom_cli = wecom_cli
        both = {'owner_open_id': 'ou_o', 'channels': {'feishu': {'enabled': True}, 'wecom': {'enabled': True, 'owner_userid': 'boss'}}}
        try:
            lark_rc[0] = 1
            self.assertEqual((True, 1, 2), (reg.tell_owner_standalone(both, '没心跳'), len(lark), len(wx_calls)), '飞书发不成：企微也开着，接着经企微发出去了')
            lark.clear(); wx_calls.clear(); wx_rc[0] = 1
            self.assertEqual((False, 1, 2), (reg.tell_owner_standalone(both, '没心跳'), len(lark), len(wx_calls)), '两家都发不成：返回 False，看门狗不记“提醒过”')
            lark.clear(); wx_calls.clear(); lark_rc[0] = 0
            self.assertEqual((True, 1, 0), (reg.tell_owner_standalone(both, '没心跳'), len(lark), len(wx_calls)), '飞书发成了：不再起企微')
        finally:
            feishu.lark_cli, wx.wecom_cli = real_lark, real_wx

    def test_wecom_only_watchdog_alert_ignores_a_leftover_feishu_owner_id(self):
        """只启用企微、配置里还留着主人的飞书 ID：按实际启用的渠道走企微，不起 lark-cli（迁移前看这个残留的 ID 先起 lark-cli）。"""
        reg, feishu = registry(); lark = []
        wx = sys.modules[reg.__name__ + '.wecom']
        real_lark, real_wx = feishu.lark_cli, wx.wecom_cli
        feishu.lark_cli = lambda args, stdin=None, timeout=60: (lark.append(list(args)), types.SimpleNamespace(returncode=0))[1]
        wx.wecom_cli = lambda args, stdin=None, timeout=60: types.SimpleNamespace(stdout=json.dumps({'sessions': [{'chat_id': 'boss', 'chat_type': 'single'}]}), returncode=0)
        try:
            self.assertEqual((True, []), (reg.tell_owner_standalone({'owner_open_id': 'ou_o', 'channels': {'feishu': {'enabled': False}, 'wecom': {'enabled': True, 'owner_userid': 'boss'}}}, '没心跳'), lark))
        finally:
            feishu.lark_cli, wx.wecom_cli = real_lark, real_wx

    def test_wecom_only_watchdog_alert_runs_wecom_cli(self):
        reg, _ = registry(); calls = []
        wx = sys.modules[reg.__name__ + '.wecom']
        real = wx.wecom_cli
        def cli(args, stdin=None, timeout=60):
            calls.append(list(args))
            return types.SimpleNamespace(stdout=json.dumps({'sessions': [{'chat_id': 'boss', 'chat_type': 'single'}]}), returncode=0)
        wx.wecom_cli = cli
        try:
            wecom_only = {'channels': {'feishu': {'enabled': False}, 'wecom': {'enabled': True, 'owner_userid': 'boss'}}}
            body = json.dumps({'chat_id': 'boss', 'markdown': {'content': '没心跳'}}, ensure_ascii=False)
            self.assertEqual((True, [['message', 'aibot', 'sessions', 'list'], ['message', 'aibot', 'send', '--json', body]]),
                             (reg.tell_owner_standalone(wecom_only, '没心跳'), calls), '只启用企微、配了主人：经渠道层起 wecom-cli，先查和主人的单聊，再往主人的单聊发 markdown')
            calls.clear(); wx.wecom_cli = lambda args, stdin=None, timeout=60: (calls.append(list(args)), types.SimpleNamespace(stdout='{"sessions": []}', returncode=0))[1]
            self.assertEqual((False, [['message', 'aibot', 'sessions', 'list']]), (reg.tell_owner_standalone(wecom_only, '没心跳'), calls), '和主人的单聊不在列表里：不发，返回没提醒成，看门狗下一拍再试')
            calls.clear()
            wx.wecom_cli = lambda args, stdin=None, timeout=60: (calls.append(list(args)), types.SimpleNamespace(stdout='not json at all', returncode=1))[1]
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = reg.tell_owner_standalone(wecom_only, '没心跳')
            self.assertEqual((False, [['message', 'aibot', 'sessions', 'list']]), (got, calls), 'wecom-cli 列会话的输出不是 JSON：不崩、不发，当作这次发不出去')
            self.assertIn('wecom-cli', err.getvalue(), '输出不是 JSON：记一条日志（走 i18n）')
        finally:
            wx.wecom_cli = real

    def test_extensions_and_defaults_ask_the_registry(self):
        started, _, reg = self.start()
        self.assertEqual((True, None, None), (bool(reg.get('feishu').ext('task_sync')), reg.get('wecom').ext('task_sync'), reg.get('feishu').ext('nope')), '只飞书有的功能是渠道扩展，核心问有没有')
        self.assertEqual(('feishu', 'wecom', 'feishu'), (reg.of({}).name, reg.of({'channel': 'wecom'}).name, reg.DEFAULT_CHANNEL), '没写渠道的 origin / requester 缺省仍是飞书')
        self.assertEqual(('feishu', 'wecom', '', 'feishu'), (reg.FEISHU, reg.WECOM, reg.label('telegram'), reg.label('feishu')))
        e = Inst(self, lead=False)
        self.assertEqual((e.b.channels.DEFAULT_CHANNEL, 'feishu'), (e.t.DEFAULT_CHANNEL, e.t.hook_env(True, True, 'c')['FCB_CHANNEL']), 'tasks 一族的缺省渠道和登记表是同一个值')

    def test_records_without_a_known_channel_keep_the_old_defaults(self):
        """记录里没写渠道名、或写了没登记的渠道名：取名字时原样给回、不查登记表；问渠道扩展时不算有。和迁移前的 .get("channel", "feishu")、== "feishu" 一样。"""
        e = Inst(self); b, ch = e.b, e.b.channels
        t = e.task(); r = {'to': {'to': '主人'}, 'send_fail': 3}
        wx = dict(t, origin=dict(t['origin'], channel='wecom')); bare = dict(t, origin={k: v for k, v in t['origin'].items() if k != 'channel'})
        self.assertEqual(('feishu', 'telegram'), (ch.name_in({}), ch.name_in({'channel': 'telegram'})))
        self.assertEqual(('wecom', 'feishu'), (b.relay_ev(wx)['channel'], b.relay_ev(bare)['channel']))
        self.assertEqual((True, False, False), (b.origin_gone(r, t), b.origin_gone(r, wx), b.origin_gone(r, bare)), '来源靠原消息回的渠道（飞书）回不了才换主人私聊')
        self.assertEqual((False, False, True), (ch.has_ext({}, 'task_sync'), ch.has_ext({'channel': 'telegram'}, 'ambient'), ch.has_ext(t['origin'], 'task_sync')))


FAKE_LARK_ENV = r'''#!/usr/bin/env python3
import json, os, sys
seen = {k: os.environ.get(k, "") for k in ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")}
with open(os.environ["LARK_ENV_LOG"], "a", encoding="utf-8") as f: f.write(json.dumps(seen) + "\n")
print(json.dumps(seen))
'''


class LarkInstanceConfigTest(unittest.TestCase):
    """实例自己的 lark-cli 配置目录（上手向导建在 <实例>/state/lark-cli/，分 config、data 两层）：有，服务起 lark-cli（发消息、调接口、收事件的三处）
    就带 LARKSUITE_CLI_CONFIG_DIR、LARKSUITE_CLI_DATA_DIR，lark-cli 只读写实例这一份，不碰用户级的 ~/.lark-cli；没有（老实例、假 IM）什么都不带，
    lark-cli 用它自己的缺省，老实例照旧能用。别的子进程不受影响。"""

    KEYS = ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")

    def setUp(self):
        d = tempfile.mkdtemp(prefix='yb-lark-env-'); self.addCleanup(shutil.rmtree, d, True)
        self.log = os.path.join(d, 'seen.jsonl'); open(self.log, 'w').close()
        p = os.path.join(d, 'lark-cli'); open(p, 'w').write(FAKE_LARK_ENV); os.chmod(p, 0o755)
        old = os.environ['PATH']; os.environ['PATH'] = d + os.pathsep + old
        self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.addCleanup(os.environ.__setitem__, 'LARK_ENV_LOG', os.environ.get('LARK_ENV_LOG', ''))
        os.environ['LARK_ENV_LOG'] = self.log
        for k in self.KEYS: os.environ.pop(k, None); self.addCleanup(os.environ.pop, k, None)
        self.base = tempfile.mkdtemp(prefix='yb-lark-inst-'); self.addCleanup(shutil.rmtree, self.base, True)
        self.inst = os.path.join(self.base, 'bot'); os.makedirs(os.path.join(self.inst, 'state'))

    def seen(self):
        rows = [json.loads(x) for x in open(self.log, encoding='utf-8').read().splitlines() if x.strip()]
        return rows[-1] if rows else None

    def give_config(self):
        cfgdir = os.path.join(self.inst, 'state', 'lark-cli', 'config'); os.makedirs(cfgdir)
        with open(os.path.join(cfgdir, 'config.json'), 'w') as f: f.write('{}')

    def test_launches_carry_the_instance_dirs_only_when_the_instance_has_its_own(self):
        reg, feishu = registry(); self.addCleanup(reg.use_lark_instance, "")
        blank = dict.fromkeys(self.KEYS, "")
        mine = dict(zip(self.KEYS, (os.path.join(self.inst, 'state', 'lark-cli', 'config'), os.path.join(self.inst, 'state', 'lark-cli', 'data'))))
        reg.bind(types.SimpleNamespace(ROOT=self.inst), {})          # 服务启动：老实例，实例里没有自己的 lark-cli 配置
        self.assertEqual(feishu.lark_cli(['x']).returncode, 0); self.assertEqual(self.seen(), blank, '老实例：什么都不带，lark-cli 用它自己的缺省')
        os.makedirs(os.path.join(self.inst, 'state', 'lark-cli', 'data'))
        reg.bind(types.SimpleNamespace(ROOT=self.inst), {})
        self.assertEqual(self.seen(), blank, '只有目录、没有 config/config.json（上次没写成）：也不带')
        self.give_config()
        reg.bind(types.SimpleNamespace(ROOT=self.inst), {})          # 服务启动：实例有自己的 lark-cli 配置
        self.assertEqual(feishu.lark_cli(['x']).returncode, 0); self.assertEqual(self.seen(), mine, '起 lark-cli 带上实例自己的配置目录和数据目录')
        self.assertEqual(subprocess.run(['lark-cli', 'x'], capture_output=True, text=True).returncode, 0)
        self.assertEqual(self.seen(), blank, '别的子进程不受影响：只在服务起 lark-cli 的那几处带')
        reg.use_lark_instance(""); reg.bind(types.SimpleNamespace(ROOT=''), {})   # 实例根都给不出（假 IM、测试）：什么都不带
        feishu.lark_cli(['x']); self.assertEqual(self.seen(), blank)

    def test_every_place_that_launches_lark_cli_passes_the_instance_env(self):
        """发消息、调接口（im_cli）和收事件的三处 Popen 都经 lark_env：按源码核对那三处，漏一处这里就红。"""
        for mod, fn in (('bridge_channels', 'feishu_loop'), ('bridge_channels', 'feishu_task_loop'), ('bridge_perms', 'event_loop')):
            src = (TEMPLATES / (mod + '.py')).read_text(encoding='utf-8'); i = src.index('def ' + fn + '(')
            body = src[i:src.find('\ndef ', i + 1) if src.find('\ndef ', i + 1) > 0 else len(src)]
            with self.subTest(site=f'{mod}.{fn}'):
                self.assertEqual(body.count('subprocess.Popen('), 1)
                self.assertIn('env=br.channels.lark_env()', body, '起 lark-cli 没带实例自己的配置目录')
        src = (TEMPLATES / 'channels' / 'base.py').read_text(encoding='utf-8')
        self.assertIn('env=lark_env() if exe == "lark-cli" else None', src)

    def test_standalone_watchdog_registers_the_instance_it_was_loaded_from(self):
        """服务不在时的看门狗：登记表按路径从 <实例>/channels/ 加载、不绑 bridge；提醒主人前先登记这个实例，起 lark-cli 也带上实例自己的配置目录。"""
        self.give_config()
        shutil.copytree(TEMPLATES / 'channels', os.path.join(self.inst, 'channels'))
        path = os.path.join(self.inst, 'channels', '__init__.py')
        name = 'fcb_ch_wd_' + uuid.uuid4().hex[:8]
        spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[os.path.dirname(path)])
        m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m)
        self.addCleanup(m.use_lark_instance, "")
        self.assertTrue(m.tell_owner_standalone({'channels': {'feishu': {'enabled': True}}, 'owner_open_id': 'ou_owner'}, '在吗'))
        self.assertEqual(self.seen(), dict(zip(self.KEYS, (os.path.join(self.inst, 'state', 'lark-cli', 'config'), os.path.join(self.inst, 'state', 'lark-cli', 'data')))))


FAKE_LARK_CONSUME = r'''#!/usr/bin/env python3
import json, os, sys
seen = {k: os.environ.get(k, "") for k in ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")}
with open(os.environ["LARK_ENV_LOG"], "a", encoding="utf-8") as f: f.write(json.dumps({"argv": sys.argv[1:], "env": seen}) + "\n")
'''


class LarkReceiveLoopsTest(unittest.TestCase):
    """运行时：服务真的起飞书的三个接收 loop（lark-cli 传输下 channels.start 起 feishu_loop、card_loop、menu_loop；共享网关急退后的回退也是这三个），
    三个都真的起了 lark-cli 的 event consume，环境里带实例自己的配置目录（新实例）或不带（老实例照旧）。
    只按源码核对调用串不够：登记表没把 lark_env 导出来时那几处串写得没错，线程一起来就 AttributeError 死掉，一个 lark-cli 都没起。"""

    KEYS = ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")
    LOOPS = {"im.message.receive_v1": "feishu_loop", "card.action.trigger": "card_loop", "application.bot.menu_v6": "menu_loop"}

    def setUp(self):
        d = tempfile.mkdtemp(prefix='yb-lark-loops-'); self.addCleanup(shutil.rmtree, d, True)
        self.log = os.path.join(d, 'seen.jsonl'); open(self.log, 'w').close()
        self.addCleanup(os.environ.__setitem__, 'LARK_ENV_LOG', os.environ.get('LARK_ENV_LOG', ''))
        os.environ['LARK_ENV_LOG'] = self.log
        for k in self.KEYS: os.environ.pop(k, None); self.addCleanup(os.environ.pop, k, None)

    def rows(self):
        with open(self.log, encoding='utf-8') as f: return [json.loads(x) for x in f.read().splitlines() if x.strip()]

    def inst(self, own_config):
        """生成实例，把它的 lark-cli 换成记下收到的参数和环境变量就退的假程序。own_config：新实例，带自己的 lark-cli 配置（state/lark-cli/config/config.json）。"""
        def before(e):
            if own_config:
                cfg = e.inst / 'state' / 'lark-cli' / 'config'; cfg.mkdir(parents=True, exist_ok=True); (cfg / 'config.json').write_text('{}')
        e = Inst(self, before_start=before)
        real = os.path.realpath(e.npm_bin / 'lark-cli')   # PATH 里的 lark-cli 是软链，换它指过去的真身
        with open(real, 'w') as f: f.write(FAKE_LARK_CONSUME)
        os.chmod(real, 0o755)
        return e

    def run_loops(self, e, how):
        """how='start'：照服务启动走 channels.start；how='fallback'：共享网关急退后的回退。等三个 lark-cli 都起过（或线程都死了）再停、收线程。
        返回 (假 lark-cli 的记录, 接收线程里没接住的异常)。"""
        b, stopping, errs = e.b, threading.Event(), []
        hook, threading.excepthook = threading.excepthook, lambda a: errs.append(a.exc_value)
        loops, old = (b.feishu_loop, b.card_loop, b.menu_loop), (b.owner_post, getattr(b, 'feishu_gw_fallback', False))
        b.owner_post = lambda channel, text, *a, **kw: ('fake', 'om_notice')   # 回退时告诉主人“已退回 lark-cli”的那句：这里不看它发没发成
        if how == 'start': threads = b.channels.start(stopping)
        else:
            fallback = b.feishu_gateway_loop.__globals__['_gateway_fallback_to_lark_cli']   # 网关急退后换回旧接收的那段（只网关循环调，没绑回原模块）
            threads = [threading.Thread(target=fallback, args=(stopping,), daemon=True)]; threads[0].start()
        seen = lambda: {r['argv'][2] for r in self.rows() if r['argv'][:2] == ['event', 'consume']}
        end = time.time() + 30
        while len(seen() & set(self.LOOPS)) < 3 and not all(not t.is_alive() for t in threads) and time.time() < end: time.sleep(0.05)
        time.sleep(0.2)
        stopping.set()
        for t in [t for t in threading.enumerate() if getattr(t, '_target', None) in loops]: t.join(30)   # 回退时卡片、菜单是它自己起的线程，按目标认
        threading.excepthook, b.owner_post, b.feishu_gw_fallback = hook, old[0], old[1]
        return self.rows(), errs

    def check(self, e, how, want, why):
        rows, errs = self.run_loops(e, how)
        self.assertEqual([], [repr(x) for x in errs], '接收线程没起来就死了')
        envs = {k: [r['env'] for r in rows if r['argv'][:3] == ['event', 'consume', k]] for k in self.LOOPS}
        self.assertEqual([], [self.LOOPS[k] for k, v in envs.items() if not v], '这些 loop 没起 lark-cli')
        for k, v in envs.items():
            with self.subTest(loop=self.LOOPS[k]): self.assertEqual([want] * len(v), [{x: row.get(x, '') for x in self.KEYS} for row in v], why)

    def test_startup_launches_the_three_consumers_with_the_instance_dirs_on_a_new_instance(self):
        """新实例（有自己的 lark-cli 配置）：服务启动，三个 loop 起的 lark-cli 环境里都带实例的配置目录和数据目录。"""
        e = self.inst(own_config=True)
        self.check(e, 'start', dict(zip(self.KEYS, (os.path.join(e.b.ROOT, 'state', 'lark-cli', 'config'), os.path.join(e.b.ROOT, 'state', 'lark-cli', 'data')))), '起 lark-cli 没带实例自己的配置目录')

    def test_startup_launches_the_three_consumers_with_nothing_extra_on_an_old_instance(self):
        """老实例（没有自己的 lark-cli 配置）：照旧，三个 loop 起的 lark-cli 环境里不带那两个变量。"""
        e = self.inst(own_config=False)
        self.check(e, 'start', dict.fromkeys(self.KEYS, ''), '老实例不该带')

    def test_gateway_fallback_launches_the_three_consumers_with_the_instance_dirs(self):
        """共享网关急退后回退到 lark-cli：消息、卡片、菜单换回各自的 consume，起的 lark-cli 同样带实例自己的配置目录。"""
        e = self.inst(own_config=True)
        self.check(e, 'fallback', dict(zip(self.KEYS, (os.path.join(e.b.ROOT, 'state', 'lark-cli', 'config'), os.path.join(e.b.ROOT, 'state', 'lark-cli', 'data')))), '回退后起 lark-cli 没带实例自己的配置目录')


if __name__ == '__main__':
    unittest.main()
