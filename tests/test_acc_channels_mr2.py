"""P3 渠道层 MR2 盲验收：发消息改走渠道对象后，飞书和企微的外发形状与迁移前相同。

Input:  contract.frozen.md §4“验收用的公开入口”和 MR2 第 1–9 条；test_accept_flow.Inst 生成的临时实例；
        只在进程内重载实例 bridge，并替换外部边界（lark-cli、企微网关 stdin、模型调用），不看 MR2 实现分支
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；MR2 是重构，在主干上全绿；不联网，不连 IM，不跑真 Claude
"""
import importlib.util
import json
import os
import sys
import time
import types
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402

OWNER, BOT, MATE = A.OWNER, A.BOT, A.MATE
REACT_DATA = '{"reaction_type": {"emoji_type": "OnIt"}}'


def both_channels(cfg):
    cfg['channels']['wecom'].update(enabled=True, owner_userid='boss')


def wecom_only(cfg):
    cfg['channels']['feishu']['enabled'] = False
    cfg['channels']['wecom'].update(enabled=True, owner_userid='boss')


class Gateway:
    """企微网关 stdin 的录音：wecom_send 仍然做真实的 JSON 序列化。"""

    def __init__(self):
        self.lines, self.stdin = [], self

    def poll(self):
        return None

    def write(self, s):
        self.lines.append(s)

    def flush(self):
        pass


class Outbound:
    """一个临时实例 + 一份没被高层替身改写的 bridge：只录真实外部边界。"""

    def __init__(self, test, cfg_patch=both_channels):
        self.e = A.Inst(test, cfg_patch=cfg_patch, lead=False)
        spec = importlib.util.spec_from_file_location('fcb_acc_ch2_' + uuid.uuid4().hex[:8], self.e.inst / 'bridge.py')
        self.b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.b)
        self.t = self.b.tasks
        self.lark_calls = []
        self.b.lark = self._lark
        self.gateway = Gateway()
        self.b.wecom_proc = self.gateway
        self.b.sender_name = lambda uid: {OWNER: '小王', 'boss': '小王', MATE: '同事甲'}.get(uid, uid or '某人')
        self.model()

    def _lark(self, args, stdin=None, timeout=60):
        args = list(args)
        self.lark_calls.append((args, stdin or ''))
        out = '{}'
        if args[:3] == ['im', 'reactions', 'create']:
            out = json.dumps({'data': {'reaction_id': 'ri1'}})
        elif '+messages-reply' in args or '+messages-send' in args:
            n = len([x for x in self.lark_calls if '+messages-reply' in x[0] or '+messages-send' in x[0]])
            out = json.dumps({'data': {'message_id': f'om_out{n}'}})
        elif '+chat-messages-list' in args or '+threads-messages-list' in args or '+messages-mget' in args:
            out = json.dumps({'data': {'messages': []}})
        return types.SimpleNamespace(returncode=0, stdout=out, stderr='')

    def clear(self):
        self.lark_calls[:] = []
        self.gateway.lines[:] = []

    def model(self, result='OUT-1', extras=(), exc=None):
        def run(*args, **kw):
            for x in extras:
                if kw.get('on_extra'):
                    kw['on_extra'](x)
            if exc:
                raise exc
            return result
        self.b.run_claude = run

    def ev(self, channel='feishu', text='hello', mid='om_in', chat=None, sender=None, chat_type='p2p', **kw):
        chat = chat if chat is not None else ('boss' if channel == 'wecom' else 'oc_p')
        sender = sender if sender is not None else ('boss' if channel == 'wecom' else OWNER)
        ev = {'channel': channel, 'sender_id': sender, 'sender_type': 'user', 'chat_id': chat, 'chat_type': chat_type,
              'content': text, 'message_id': mid, 'create_time': str(int(time.time() * 1000)), 'message_type': 'text',
              'mentions': []}
        ev.update(kw)
        return ev

    def drain(self):
        for _ in range(3):
            for q in list(self.b.workers.values()):
                q.join()

    def task(self, channel='feishu', owner=True, status='running', chat=None, message_id='om_src', key=None, **kw):
        chat = chat if chat is not None else ('boss' if channel == 'wecom' else 'oc_p')
        if key is None:
            key = ('wx:p2p:' if channel == 'wecom' else 'p2p:') + chat if chat else ''
        who = ('boss' if owner else 'mate') if channel == 'wecom' else (OWNER if owner else MATE)
        origin = {'channel': channel, 'chat_id': chat, 'chat_type': 'p2p', 'key': key}
        if message_id is not None:
            origin['message_id'] = message_id
        fields = dict(title='验收任务', repo=str(self.e.repo), brief='b', status=status, turn=1, model='sonnet', effort='high',
                      requester={'channel': channel, 'id': who, 'name': '小王' if owner else '同事甲', 'owner': owner},
                      origin=origin)
        fields.update(kw)
        return self.t.create(**fields)


class MR2OutboundTest(TB.ProductThreadsCase):
    def box(self, cfg_patch=both_channels):
        return Outbound(self, cfg_patch=cfg_patch)

    def test_1_same_message_round_trip_matches_recorded_bytes(self):
        h = self.box()
        h.model('OUT-ONE')
        ev = h.ev(text='same words', mid='om_same')
        h.b.handle(ev)
        self.assertEqual(h.gateway.lines, [])
        self.assertEqual(h.lark_calls, [
            (['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_same', '--data', REACT_DATA], ''),
            (['im', '+chat-messages-list', '--chat-id', 'oc_p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions'], ''),
            (['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_same', '--markdown', '-', '--idempotency-key', 'fcb-om_same'], 'OUT-ONE'),
            (['api', 'DELETE', '/open-apis/im/v1/messages/om_same/reactions/ri1', '--as', 'bot'], ''),
        ])

        h.clear()
        h.b.handle(h.ev(channel='wecom', text='same words', mid='om_same'))
        self.assertEqual(h.lark_calls, [])
        self.assertEqual(h.gateway.lines, [
            '{"op": "thinking", "msgid": "om_same"}\n',
            '{"op": "reply", "msgid": "om_same", "content": "OUT-ONE"}\n',
        ])

    def test_2_reply_entry_variants_match_recorded_bytes_and_returns(self):
        h = self.box()
        out = h.b.reply({'channel': 'feishu', 'message_id': 'om_base'}, 'R1', False)
        self.assertIsInstance(out, str)
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_base', '--markdown', '-', '--idempotency-key', 'fcb-om_base'], 'R1')])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        out = h.b.reply({'channel': 'feishu', 'message_id': 'card-9', 'reply_chat': 'oc_c'}, 'R2', False, key='k2')
        self.assertIsInstance(out, str)
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-send', '--as', 'bot', '--chat-id', 'oc_c', '--markdown', '-', '--idempotency-key', 'fcb-k2card-9'], 'R2')])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        out = h.b.reply({'channel': 'feishu', 'message_id': 'om_thread'}, 'R3', True)
        self.assertIsInstance(out, str)
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_thread', '--markdown', '-', '--idempotency-key', 'fcb-om_thread', '--reply-in-thread'], 'R3')])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        out = h.b.reply({'channel': 'wecom', 'message_id': 'wxm1'}, 'R4', False)
        self.assertIsNone(out)
        self.assertEqual(h.gateway.lines, ['{"op": "reply", "msgid": "wxm1", "content": "R4"}\n'])
        self.assertEqual(h.lark_calls, [])

    def test_3_second_result_in_one_round_uses_send_for_wecom_and_new_key_for_feishu(self):
        h = self.box()
        h.model('SECOND', extras=['FIRST'])
        h.b.handle(h.ev(mid='om_multi'))
        self.assertEqual(h.lark_calls, [
            (['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_multi', '--data', REACT_DATA], ''),
            (['im', '+chat-messages-list', '--chat-id', 'oc_p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions'], ''),
            (['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_multi', '--markdown', '-', '--idempotency-key', 'fcb-om_multi'], 'FIRST'),
            (['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_multi', '--markdown', '-', '--idempotency-key', 'fcb-x1om_multi'], 'SECOND'),
            (['api', 'DELETE', '/open-apis/im/v1/messages/om_multi/reactions/ri1', '--as', 'bot'], ''),
        ])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        h.b.handle(h.ev(channel='wecom', mid='om_multi'))
        self.assertEqual(h.gateway.lines, [
            '{"op": "thinking", "msgid": "om_multi"}\n',
            '{"op": "reply", "msgid": "om_multi", "content": "FIRST"}\n',
            '{"op": "send", "chatid": "boss", "content": "SECOND", "ref": "x1"}\n',
        ])
        self.assertEqual(h.lark_calls, [])

    def test_4_empty_round_ack_only_exists_for_wecom(self):
        h = self.box()
        h.model('')
        h.b.handle(h.ev(mid='om_empty'))
        self.assertEqual(h.lark_calls, [
            (['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_empty', '--data', REACT_DATA], ''),
            (['im', '+chat-messages-list', '--chat-id', 'oc_p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions'], ''),
            (['api', 'DELETE', '/open-apis/im/v1/messages/om_empty/reactions/ri1', '--as', 'bot'], ''),
        ])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        h.b.handle(h.ev(channel='wecom', mid='om_empty'))
        self.assertEqual(h.gateway.lines, [
            '{"op": "thinking", "msgid": "om_empty"}\n',
            '{"op": "reply", "msgid": "om_empty", "content": "收到。"}\n',
        ])
        self.assertEqual(h.lark_calls, [])

    def test_5_thinking_lifecycle_including_cancelled_round(self):
        h = self.box()
        h.model(exc=h.b.Cancelled())
        h.b.handle(h.ev(mid='om_cancel'))
        self.assertEqual(h.lark_calls, [
            (['im', 'reactions', 'create', '--as', 'bot', '--message-id', 'om_cancel', '--data', REACT_DATA], ''),
            (['im', '+chat-messages-list', '--chat-id', 'oc_p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions'], ''),
            (['api', 'DELETE', '/open-apis/im/v1/messages/om_cancel/reactions/ri1', '--as', 'bot'], ''),
        ])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        h.b.handle(h.ev(channel='wecom', mid='om_cancel'))
        self.assertEqual(h.gateway.lines, [
            '{"op": "thinking", "msgid": "om_cancel"}\n',
            '{"op": "reply", "msgid": "om_cancel", "content": "（这一轮已中止，没有回复。）"}\n',
        ])
        self.assertEqual(h.lark_calls, [])

    def test_6_owner_channel_rotation_fallback_and_post_entry(self):
        h = self.box()
        self.assertEqual([h.b.owner_channel('feishu', i) for i in range(4)], ['feishu', 'wecom', 'feishu', 'wecom'])
        self.assertEqual([h.b.owner_channel('wecom', i) for i in range(4)], ['wecom', 'feishu', 'wecom', 'feishu'])
        ch, out = h.b.owner_post('feishu', 'OWNER-MSG', 'ok1')
        self.assertEqual((ch, isinstance(out, str)), ('feishu', True))
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--markdown', '-', '--idempotency-key', 'fcb-ok1'], 'OWNER-MSG')])
        self.assertEqual(h.gateway.lines, [])
        h.clear()
        ch, out = h.b.owner_post('wecom', 'OWNER-MSG', 'ok2')
        self.assertEqual((ch, out), ('wecom', True))
        self.assertEqual(h.gateway.lines, ['{"op": "send", "chatid": "boss", "content": "OWNER-MSG", "ref": "ok2"}\n'])
        self.assertEqual(h.lark_calls, [])
        h.clear()
        self.assertEqual(h.b.owner_dm('wecom', 'OWNER-DM'), 'wecom')
        self.assertEqual(h.gateway.lines, ['{"op": "send", "chatid": "boss", "content": "OWNER-DM", "ref": "approve"}\n'])
        self.assertEqual(h.lark_calls, [])

        f = self.box(cfg_patch=lambda c: None)
        self.assertEqual([f.b.owner_channel('wecom', i) for i in range(3)], ['feishu', 'feishu', 'feishu'])
        w = self.box(cfg_patch=wecom_only)
        self.assertEqual([w.b.owner_channel('feishu', i) for i in range(3)], ['wecom', 'wecom', 'wecom'])

    def test_7_task_say_origin_paths_match_recorded_bytes(self):
        h = self.box()
        wx = h.task(channel='wecom', owner=False, chat='wxg')
        self.assertIs(h.b.task_say(wx, 'TS-WX', 'kwx'), True)
        self.assertEqual(h.gateway.lines, ['{"op": "send", "chatid": "wxg", "content": "TS-WX", "ref": "kwx"}\n'])
        self.assertEqual(h.lark_calls, [])

        h.clear()
        fs = h.task(channel='feishu', message_id='om_src')
        out = h.b.task_say(fs, 'TS-FS', 'kfs')
        self.assertIsInstance(out, str)
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_src', '--markdown', '-', '--idempotency-key', 'fcb-kfsom_src'], 'TS-FS')])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        no_mid = h.task(channel='feishu', chat='oc_c', message_id=None, key='p2p:oc_c')
        out = h.b.task_say(no_mid, 'TS-CHAT', 'kc')
        self.assertIsInstance(out, str)
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-send', '--as', 'bot', '--chat-id', 'oc_c', '--markdown', '-', '--idempotency-key', 'fcb-kc'], 'TS-CHAT')])
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        no_chat = h.task(channel='feishu', chat='', message_id=None, key='')
        out = h.b.task_say(no_chat, 'TS-DM', 'kd')
        self.assertIsInstance(out, str)
        self.assertEqual(h.lark_calls, [
            (['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--markdown', '-', '--idempotency-key', 'fcb-kd'], 'TS-DM')])
        self.assertEqual(h.gateway.lines, [])

    def test_8_why_wecom_has_no_folded_detail_while_feishu_keeps_it(self):
        h = self.box()
        running = h.task(title='在跑的', status='running')
        queued = h.task(title='排队', status='approved', wait_why='等内存')
        n, rn = h.t.ref(queued), h.t.ref(running)
        h.t.decide('等待', task=n, why='等内存：可用 3G，底线 4G')

        h.b.dispatch(h.ev(text=f'/why {n}', mid='om_why_f'))
        h.drain()
        sent = [x for x in h.lark_calls if '+messages-reply' in x[0]]
        self.assertEqual(len(sent), 1, h.lark_calls)
        lines = sent[0][1].splitlines()
        self.assertEqual(lines[:3], [f'{n} 还没开工，等内存。预计等到了就轮到它，具体时间说不准。', '能做的：', f'· 取消别的任务让它先上：`/task cancel {rn}`'])
        self.assertIn('折叠详情：决策记录（内部怎么算的）', lines)
        self.assertTrue(any('等内存：可用 3G，底线 4G' in x for x in lines), lines)
        self.assertFalse(any('单独看' in x for x in lines), lines)
        self.assertEqual(h.gateway.lines, [])

        h.clear()
        h.b.dispatch(h.ev(text=f'/why {n}', channel='wecom', mid='om_why_w'))
        h.drain()
        self.assertEqual(len(h.gateway.lines), 1, h.gateway.lines)
        got = json.loads(h.gateway.lines[0])
        self.assertEqual(got['op'], 'reply')
        self.assertEqual(got['content'].splitlines(), [
            f'{n} 还没开工，等内存。预计等到了就轮到它，具体时间说不准。',
            '能做的：',
            f'· 取消别的任务让它先上：`/task cancel {rn}`',
            f'详情：发 `/why {n} 详情` 单独看',
        ])
        self.assertEqual(h.lark_calls, [])

    def test_9_delivery_to_owner_marks_wait_only_for_wecom(self):
        h = self.box()
        tk, dl = h.t._me(), h.t.dl
        fs = h.task(channel='feishu', owner=False, chat='oc_mate', message_id='om_fs')
        wx = h.task(channel='wecom', owner=False, chat='mate', message_id='wx_fs')
        dl.submit(tk, dl.task_sender(tk, fs), '主人', '授权', '需要主人定 FS')
        dl.submit(tk, dl.task_sender(tk, wx), '主人', '授权', '需要主人定 WX')
        h.clear()
        h.b.delivery_tick()
        recs = {r['text']: r for r in dl.load(tk) if r['text'] in ('需要主人定 FS', '需要主人定 WX')}
        self.assertEqual(set(recs), {'需要主人定 FS', '需要主人定 WX'})
        self.assertFalse((recs['需要主人定 FS'].get('tell') or {}).get('wait'), recs['需要主人定 FS'].get('tell'))
        self.assertIs((recs['需要主人定 WX'].get('tell') or {}).get('wait'), True, recs['需要主人定 WX'].get('tell'))

        fsr, wxr = h.t.ref(fs), h.t.ref(wx)
        self.assertEqual(len(h.lark_calls), 2, h.lark_calls)
        owner = [x for x in h.lark_calls if '+messages-send' in x[0]]
        notice = [x for x in h.lark_calls if '+messages-reply' in x[0]]
        self.assertEqual(len(owner), 1, h.lark_calls)
        self.assertEqual(len(notice), 1, h.lark_calls)
        args, body = owner[0]
        self.assertEqual(args[:9], ['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--markdown', '-', '--idempotency-key'])
        self.assertRegex(args[9], r'^fcb-dl\d+-\d+$')
        self.assertEqual(body, f'[{fsr} · 授权 · q1] 同事甲 在飞书私聊派的任务 {fsr}《验收任务》：\n需要主人定 FS\n（引用这条回，或者发：{fsr}.q1 你的答复）')
        args, body = notice[0]
        self.assertEqual(args[:9], ['im', '+messages-reply', '--as', 'bot', '--message-id', 'om_fs', '--markdown', '-', '--idempotency-key'])
        self.assertRegex(args[9], r'^fcb-dl\d+t0om_fs$')
        self.assertEqual(body, f'{fsr}：有件事要主人定，已转给主人。')

        self.assertEqual(len(h.gateway.lines), 1, h.gateway.lines)
        got = json.loads(h.gateway.lines[0])
        self.assertEqual(list(got), ['op', 'chatid', 'content', 'ref'])
        self.assertEqual((got['op'], got['chatid']), ('send', 'boss'))
        self.assertRegex(got['ref'], r'^dl\d+-\d+$')
        self.assertEqual(got['content'], f'[{wxr} · 授权 · q1] 同事甲 在企微私聊派的任务 {wxr}《验收任务》：\n需要主人定 WX\n（回这条就发：{wxr}.q1 你的答复）')


if __name__ == '__main__':
    unittest.main()
