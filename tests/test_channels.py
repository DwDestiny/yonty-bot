"""渠道层 MR1：登记表、中立模型、假 IM、假传输和实例打包。不连 IM、不调真 Claude。

Input:  scripts/scaffold.py 生成的临时实例（test_accept_flow.Inst）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；P3 后续合并请求继续把渠道行为的测试写进这个文件
"""
import json
import os
import sys
import unittest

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


if __name__ == '__main__':
    unittest.main()
