"""渠道层 MR1（登记表、假 IM）验收：只按 contract.frozen.md §4“验收用的公开入口”和 MR1 第 1–5 条、第 7 条的后半句写，不看实现。

Input:  test_accept_flow.Inst 的临时实例，实例配置 channels.fake.enabled=true；干净 PATH 里的假 agy（记录调用）；
        主人的消息和按钮点击都只从假 IM 进（E12），登记表经 b.channels（E1），按钮点击核对经 b.cards_on / b.card_handle（E9）
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写，在主干上全红；不联网，不连 IM，不跑真的 agy
"""
import json
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_acc_noclaude_chat as NC  # noqa: E402
import bases as TB  # noqa: E402
from bases import OWNER  # noqa: E402

MATE = A.MATE
CHAT = 'oc_p'   # 主人在假 IM 里的私聊


class Base(NC.Base):
    """没装 Claude 那份验收的底座（临时实例 + 假 agy），只多开假 IM。造场景可以用夹具和实例自己的任务模块；断言只经 E1、E9、E12。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}

    def setUp(self):
        super().setUp()
        self.fake = self.b.channels.get("fake")   # E1、E12

    def receive(self, text, **kw):
        """主人从假 IM 发一句（E12）。"""
        kw.setdefault('sender', OWNER); kw.setdefault('chat', CHAT); kw.setdefault('chat_type', 'p2p')
        self.fake.receive(text, **kw); self.e.drain()

    def said(self):
        """假 IM 里 bot 发出的话，按先后（E12 的 outbox）。"""
        return [r for r in self.fake.outbox() if r.get('op') not in ('thinking_on', 'thinking_off')]

    def message(self, text='你好', mid='om_in1'):
        """一条中立模型的消息（约定 §3.2 的必有字段），渠道是假 IM。"""
        return {'channel': 'fake', 'message_id': mid, 'chat_id': CHAT, 'chat_type': 'p2p', 'sender_id': OWNER, 'sender_type': 'user',
                'content': text, 'create_time': str(int(time.time() * 1000)), 'message_type': 'text'}

    def cards_ready(self):
        """卡片可用（E9 的 b.cards_on() 为真）。夹具层照 test_perms.CardTest 的办法拨：收回调的进程起来了、假 lark 回一个消息 ID。"""
        self.b.lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(
            returncode=0, stdout=json.dumps({'data': {'message_id': 'om_card1', 'chat_mode': 'p2p'}}), stderr='')
        self.b.CARD_READY['at'] = time.time(); self.addCleanup(self.b.CARD_READY.update, at=0)
        self.assertTrue(self.b.cards_on(), '这场要卡片可用')


class RegistryTest(Base):
    """MR1 第 1、2 条：登记表。【E1】"""

    def test_registry_has_feishu_wecom_and_fake_by_name(self):
        get = self.b.channels.get
        for name in ('feishu', 'wecom', 'fake'):
            with self.subTest(name=name): self.assertEqual(get(name).name, name)

    def test_channel_not_in_registry_raises_key_error(self):
        with self.assertRaises(KeyError): self.b.channels.get("telegram")

    def test_of_reads_the_channel_field_and_defaults_to_feishu(self):
        of = self.b.channels.of
        self.assertEqual(of({'channel': 'wecom'}).name, 'wecom')
        self.assertEqual(of({'channel': 'feishu'}).name, 'feishu')
        self.assertEqual(of({'chat_id': 'oc_x'}).name, 'feishu', '字典里没有 channel 时是飞书，和今天一样')


class FakeImTest(Base):
    """MR1 第 3–5 条：假 IM。【E9、E12】"""

    def test_received_message_is_handled_like_feishu_and_outbox_has_every_reply_in_order(self):
        self.install('agy'); self.ready('agy')
        self.cmd('/model 主控 agy')
        n = len(self.runs('agy'))
        self.receive('第一句'); self.receive('第二句')
        runs = self.runs('agy')[n:]
        self.assertEqual(len(runs), 2, '两句各进一轮主控，不多不少：' + repr(self.rows()))
        self.assertIn('第一句', runs[0].get('stdin') or '', '第一句原样交到主控')
        self.assertIn('第二句', runs[1].get('stdin') or '', '第二句原样交到主控')
        self.assertIn(runs[1].get('method'), ('session/load', 'session/resume'), '第二句接着第一句的会话，和飞书一样')
        self.assertEqual(runs[1].get('conversation'), runs[0].get('conversation'), '两句在同一个会话里')
        rows = self.said()
        texts = [str(r.get('text')) for r in rows]
        self.assertEqual(len(rows), 2, '一句一回话，按先后都在 outbox 里：' + repr(self.fake.outbox()))
        self.assertIn('AGY-REPLY FIRST', texts[0], repr(rows))
        self.assertIn('AGY-REPLY SECOND', texts[1], repr(rows))
        for r in rows:
            self.assertTrue({'op', 'to', 'text', 'key'} <= set(r), f'每条带 op、to、text、key：{r!r}')
            self.assertIn(CHAT, json.dumps(r['to'], ensure_ascii=False, default=str), f'回话发回消息来的那个聊天：{r!r}')

    def test_click_on_permission_button_by_non_owner_does_not_take_effect(self):
        self.cards_ready()
        tk, P = self.t._me(), self.t._mod('perms')
        t = self.e.task(status='pending', title='办证书')
        st, pid = P.ask(tk, '授权', '同事想派个活', ['要不要批'], {'type': 'task', 'ref': str(t['id'])}, subject='', can_always=False)
        self.assertEqual(st, 'pending')
        self.b.perm_tick()
        x = P.get(tk, pid)
        self.assertEqual((x['status'], x['how']), ('pending', 'card')); self.assertTrue(x['nonce'])
        seen, orig = [], self.b.card_handle
        self.b.card_handle = lambda ev: (seen.append(dict(ev)), orig(ev))[1]   # 只看点击是不是走了这条公开入口
        button = {'perm': pid, 'c': 'once', 'n': x['nonce']}   # 权限按钮的值，和今天的按钮值一样
        self.fake.click(x['mid'], button, by=MATE)
        self.assertEqual(len(seen), 1, '点一下、走 card_handle 一次')
        click = seen[0]
        self.assertEqual(click.get('operator_id'), MATE, '点的人带过去')
        self.assertEqual(click.get('message_id'), x['mid'], '点的是哪张卡片')
        self.assertEqual(json.loads(click['action_value']), button, '按钮值原样带回')
        self.assertTrue(click.get('event_id') and click.get('chat_id'), f'点击消息带 event_id、chat_id：{click!r}')
        self.assertEqual(P.get(tk, pid)['status'], 'pending', '不是主人点的权限按钮不生效')
        self.fake.click(x['mid'], button, by=OWNER)
        self.assertEqual(P.get(tk, pid)['status'], 'allowed', '同一个按钮换主人点就办：这条路是通的，拦的只是“不是主人”')

    def test_fail_next_makes_the_next_send_return_false(self):
        fake = self.fake
        msg = self.message()
        sends = {'send': lambda: fake.send(CHAT, '发一句'), 'send_user': lambda: fake.send_user(OWNER, '发一句'),
                 'reply': lambda: fake.reply(msg, '回一句')}
        for op, send in sends.items():
            with self.subTest(op=op):
                fake.fail_next = False
                self.assertIsNot(send(), False, '没打开失败注入时发得出去')
                fake.fail_next = True
                self.assertIs(send(), False, 'fail_next = True 后，下一次发送的返回值是 False')


class FreshInstanceTest(TB.ProductThreadsCase):
    """MR1 第 7 条的后半句：scaffold.py 新生成的实例目录里有 channels/。"""

    def test_fresh_instance_has_the_channels_package(self):
        e = A.Inst(self)
        d = e.inst / 'channels'
        self.assertTrue(d.is_dir(), 'scaffold.py 新生成的实例目录里要有 channels/')
        for f in ('__init__.py', 'base.py', 'feishu.py', 'wecom.py', 'fake.py', 'testing.py'):
            self.assertTrue((d / f).is_file(), f'实例的 channels/ 里缺 {f}')


if __name__ == '__main__':
    unittest.main()
