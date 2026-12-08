"""验收测试（P3 渠道层 MR1）：登记表、中立模型和假 IM 的公开入口。假 Claude、假 IM，不连真服务。

Input:  scripts/scaffold.py 生成的临时实例；只按 contract.frozen.md 的 E1/E12 公开入口写，不看实现
Output: unittest 结果
Pos:    独立验收测试，负责人不要改。MR1 的迁移前行为基线是 origin/main e72f1f1
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
from bases import OWNER  # noqa: E402
import test_accept_flow as A  # noqa: E402


def fake_on(cfg):
    cfg['channels']['fake'] = {'enabled': True, 'owner_id': OWNER}


class ChannelsAcceptanceTest(unittest.TestCase):
    def test_e1_registry_lookup_and_defaults(self):
        e = Inst(self, cfg_patch=fake_on)
        ch = e.b.channels
        self.assertEqual('feishu', ch.get('feishu').name)
        self.assertEqual('wecom', ch.get('wecom').name)
        self.assertEqual('fake', ch.get('fake').name)
        with self.assertRaises(KeyError): ch.get('telegram')
        self.assertEqual('wecom', ch.of({'channel': 'wecom'}).name)
        self.assertEqual('feishu', ch.of({}).name)
        self.assertEqual('wecom', ch.by_key('wx:p2p:x').name)
        self.assertEqual('fake', ch.by_key('fake:p2p:x').name)
        self.assertEqual('feishu', ch.by_key('p2p:x').name)
        self.assertEqual(['feishu', 'fake'], [x.name for x in ch.enabled()])

    def test_e12_receive_goes_through_dispatch_and_outbox_is_neutral(self):
        e = Inst(self, cfg_patch=fake_on)
        fake = e.b.channels.get('fake')
        msg = fake.receive('你好')
        e.drain()
        self.assertTrue(e.streams, 'receive 拼出的消息没有进处理')
        rows = fake.outbox()
        self.assertTrue(rows, 'outbox 没有 bot 发出的消息')
        for row in rows:
            for key in ('channel', 'op', 'to', 'text', 'key'): self.assertIn(key, row)
        self.assertEqual('reply', rows[-1]['op'])
        self.assertEqual(msg['message_id'], rows[-1].get('in_reply_to'))

    def test_e12_click_uses_the_same_card_handle_checks(self):
        e = Inst(self, cfg_patch=fake_on)
        fake = e.b.channels.get('fake')
        tk, P = e.t._me(), e.t._mod('perms')
        st, pid = P.ask(tk, '改配置', '标题', [], {'type': 'hook', 'ref': 'r1', 'spec': {'x': 1}}, subject='验收', can_always=False)
        self.assertEqual('pending', st)
        fake.click('om_card', {'perm': pid, 'c': 'once', 'n': 'nonce'}, by=A.MATE)
        self.assertEqual('pending', P.get(tk, pid)['status'], '不是主人点的权限按钮生效了')

    def test_e12_fail_next_makes_next_send_false(self):
        e = Inst(self, cfg_patch=fake_on)
        fake = e.b.channels.get('fake')
        fake.fail_next = True
        self.assertIs(False, fake.send('fake_p', 'x'))
        self.assertFalse(fake.send('fake_p', 'x'), 'fail_next 没手动复位前每次发送都失败')
        fake.fail_next = False
        self.assertIsInstance(fake.send('fake_p', 'x'), str)

    def test_generated_instance_contains_channels(self):
        e = Inst(self)
        for name in ('__init__.py', 'base.py', 'feishu.py', 'wecom.py', 'fake.py', 'testing.py'):
            self.assertTrue((e.inst / 'channels' / name).is_file(), name)


if __name__ == '__main__':
    unittest.main()
