"""P3 渠道层 MR3 盲验收：身份、会话键、收消息按约定归一到渠道层。

Input:  contract.frozen.md §4“验收用的公开入口”和 MR3 第 1–8 条；test_accept_flow.Inst 生成的临时实例；
        MR3 第 5 条口径：sender_type 只适用于飞书；企微不看这个字段，有文字或附件就收；
        只在进程内加载实例 bridge，并替换外部边界（lark-cli、企微网关 stdin、模型调用），不看 MR3 实现分支
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于 MR3 实现写；不联网，不连 IM，不跑真 Claude
"""
import json
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
from test_acc_channels_mr2 import Outbound, both_channels, wecom_only  # noqa: E402

OWNER, BOT, MATE = A.OWNER, A.BOT, A.MATE
WOWNER = 'boss'
FOWNER = 'fakeboss'


def wecom_without_owner(cfg):
    """企微没配主人：owner_userid 为空；enabled 保持夹具默认的关。"""
    cfg['channels']['wecom']['owner_userid'] = ''


def fake_alongside(cfg):
    """假 IM 按约定配主人；它是不是唯一传输与本组直接入口断言无关。"""
    both_channels(cfg)
    cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': FOWNER}


def ev(channel='feishu', sender=None, chat=None, chat_type='p2p', mid='om_in', text='你好', **kw):
    """一条字段齐全的中立消息（约定 §3.2）；没有点名的值按渠道给主人私聊。"""
    if sender is None:
        sender = {'feishu': OWNER, 'wecom': WOWNER, 'fake': FOWNER}.get(channel, 'someone')
    if chat is None:
        chat = {'feishu': 'oc_p', 'wecom': WOWNER, 'fake': 'fakechat'}.get(channel, 'chat')
    x = {'channel': channel, 'message_id': mid, 'chat_id': chat, 'chat_type': chat_type, 'sender_id': sender,
         'sender_type': 'user', 'content': text, 'create_time': '1796297723000', 'message_type': 'text', 'mentions': []}
    x.update(kw)
    return x


def msg(mid, text, create='2026-12-03 11:20', who='同事甲'):
    return {'message_id': mid, 'content': text, 'create_time': create, 'sender': {'name': who, 'sender_type': 'user'}}


class MR3Base(TB.ProductThreadsCase):
    def box(self, cfg_patch=both_channels):
        return Outbound(self, cfg_patch=cfg_patch)


class IdentityAndSessionKeyTest(MR3Base):
    """MR3 第 1–3 条：身份、会话键、会话键反查渠道。【E1、E7】"""

    def test_1_is_owner_rules_for_feishu_wecom_and_fake(self):
        h = self.box()
        self.assertIs(h.b.is_owner(ev('feishu')), True, '飞书 sender_id 等于 owner_open_id')
        self.assertIs(h.b.is_owner(ev('feishu', sender=MATE)), False)
        self.assertIs(h.b.is_owner(ev('wecom')), True, '企微 sender_id 等于 channels.wecom.owner_userid')
        self.assertIs(h.b.is_owner(ev('wecom', sender='mate', chat='mate')), False)

        missing = self.box(cfg_patch=wecom_without_owner)
        self.assertIs(missing.b.is_owner(ev('wecom')), False, '没配 owner_userid 时，企微消息恒不是主人')

        fake = self.box(cfg_patch=fake_alongside)
        self.assertIs(fake.b.is_owner(ev('fake')), True, '假渠道认 channels.fake.owner_id')
        self.assertIs(fake.b.is_owner(ev('fake', sender='mate', chat='fakechat')), False)

    def test_2_session_key_prefixes_by_channel_and_thread(self):
        h = self.box(cfg_patch=fake_alongside)
        topic = ev('feishu', chat='oc_g', chat_type='group', root_id='om_root', thread_id='omt_1', mentions=[{'id': BOT}])
        cases = [
            (ev('feishu'), 'p2p:oc_p', '飞书私聊'),
            (ev('feishu', chat='oc_g', chat_type='group', mentions=[{'id': BOT}]), 'grp:oc_g', '飞书群'),
            (topic, 'grp:oc_g:omt_1', '飞书话题'),
            (ev('wecom', sender='mate', chat='mate'), 'wx:p2p:mate', '企微私聊'),
            (ev('wecom', sender='mate', chat='wxg', chat_type='group'), 'wx:grp:wxg', '企微群'),
            (ev('fake'), 'fake:p2p:fakechat', '假 IM 私聊'),
            (ev('fake', chat='fg', chat_type='group'), 'fake:grp:fg', '假 IM 群'),
        ]
        for x, want, label in cases:
            with self.subTest(label=label):
                self.assertEqual(h.b.session_key(x), want)

    def test_3_by_key_routes_prefixed_and_unprefixed_keys(self):
        h = self.box()
        self.assertEqual(h.b.channels.by_key('wx:p2p:x').name, 'wecom')
        self.assertEqual(h.b.channels.by_key('p2p:x').name, 'feishu')


class ReceiveTest(MR3Base):
    """MR3 第 4–6 条：一轮里的渠道环境、收不收、上下文读取。【E3、E7、E8】"""

    def test_4_model_invocation_env_names_the_message_channel(self):
        e = A.Inst(self, cfg_patch=both_channels, lead=False)
        b = e.b
        b.stream_claude = e.real_stream   # 走真的模型调用链；模型本身是夹具里的假 claude，只记录调用

        def lark_ok(args, stdin=None, timeout=60):
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(
                {'data': {'message_id': 'om_out', 'reaction_id': 'ri1', 'messages': []}}), stderr='')
        b.lark = lark_ok
        b.wecom_send = lambda cmd: True

        b.handle(ev('feishu', mid='om_env_fs', text='环境'))
        b.handle(ev('wecom', mid='om_env_wx', text='环境'))
        rows = []
        if e.fake_state.exists():
            for p in sorted(e.fake_state.glob('call*.json')):
                rows.append(json.loads(p.read_text(encoding='utf-8')))
        self.assertEqual(len(rows), 2, '两条消息各叫一次模型：' + repr(rows))
        self.assertEqual([r.get('env', {}).get('FCB_CHANNEL') for r in rows], ['feishu', 'wecom'])

    def test_5_should_handle_rules(self):
        h = self.box()
        group_no_at = ev('feishu', chat='oc_g', chat_type='group', text='字面')
        group_at = ev('feishu', chat='oc_g', chat_type='group', text='字面', mentions=[{'id': BOT}])
        wecom_no_sender_type = ev('wecom', text='字面')
        del wecom_no_sender_type['sender_type']
        wecom_file_no_sender_type = ev('wecom', text='', files=['/inbox/a.bin'], message_type='file')
        del wecom_file_no_sender_type['sender_type']
        cases = [
            (ev('wecom', text='字面'), True, '企微有文字就收'),
            (ev('wecom', text='', files=['/inbox/a.bin'], message_type='file'), True, '企微有附件就收'),
            (ev('wecom', text=''), False, '企微既没文字也没附件不收'),
            (group_at, True, '飞书群消息 @ 了机器人才收'),
            (group_no_at, False, '飞书群消息没 @ 机器人不收'),
            (ev('feishu', sender_type='app'), False, '飞书 sender_type 不是 user 不收'),
            (ev('feishu', sender_type='app', text='', files=['/inbox/a.bin'], message_type='file'), False, '飞书附件也不放宽 sender_type'),
            (ev('wecom', sender_type='app'), True, '企微不看 sender_type'),
            (wecom_no_sender_type, True, '企微没有 sender_type 也照收'),
            (wecom_file_no_sender_type, True, '企微附件没有 sender_type 也照收'),
        ]
        for x, want, label in cases:
            with self.subTest(label=label):
                self.assertIs(h.b.should_handle(x), want)

    def context_lark(self, h):
        calls = []
        store = {
            'om_root': msg('om_root', '话题开头', '2026-12-03 11:00'),
            'om_parent': msg('om_parent', '被引用的话', '2026-12-03 11:20'),
        }

        def lark(args, stdin=None, timeout=60):
            args = list(args)
            calls.append(args)
            if '+threads-messages-list' in args:
                msgs = [msg('om_thread_old', '话题前文', '2026-12-03 11:28')]
            elif '+chat-messages-list' in args:
                msgs = [msg('om_chat_old', '前文一句', '2026-12-03 11:29')]
            elif '+messages-mget' in args:
                ids = args[args.index('--message-ids') + 1].split(',')
                msgs = [store[i] for i in ids if i in store]
            else:
                msgs = []
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'messages': msgs}}, ensure_ascii=False), stderr='')
        h.b.lark = lark
        return calls

    def test_6_fetch_context_wecom_returns_inline_quote_without_lark(self):
        h = self.box()
        calls = self.context_lark(h)
        q = {'content': '被引用的话', 'sender': {'name': '同事甲'}, 'create_time': '2026-12-03 11:20', 'message_id': 'wxq'}
        ctx, quoted = h.b.fetch_context(ev('wecom', quoted=q), {})
        self.assertEqual((ctx, quoted), ([], q), '企微不读飞书前文；引用原样返回')
        self.assertEqual(calls, [], '企微 fetch_context 不调 lark')

    def test_6_fetch_context_feishu_reads_context_topic_and_quote_as_before(self):
        h = self.box()
        calls = self.context_lark(h)

        plain = ev('feishu', reply_to='om_parent')
        ctx, quoted = h.b.fetch_context(plain, {})
        self.assertEqual([m['message_id'] for m in ctx], ['om_chat_old'])
        self.assertEqual((quoted or {}).get('message_id'), 'om_parent')
        self.assertEqual(calls, [
            ['im', '+chat-messages-list', '--chat-id', 'oc_p', '--order', 'desc', '--page-size', '30', '--as', 'user', '--no-reactions'],
            ['im', '+messages-mget', '--message-ids', 'om_parent', '--as', 'user', '--no-reactions'],
        ], '迁移前录下的飞书私聊前文和引用读取')

        calls[:] = []
        topic = ev('feishu', chat='oc_g', chat_type='group', root_id='om_root', thread_id='omt_1', reply_to='om_parent', mentions=[{'id': BOT}])
        ctx, quoted = h.b.fetch_context(topic, {})
        self.assertEqual([m['message_id'] for m in ctx], ['om_root', 'om_thread_old'])
        self.assertEqual((quoted or {}).get('message_id'), 'om_parent')
        self.assertEqual(calls, [
            ['im', '+threads-messages-list', '--thread', 'omt_1', '--order', 'desc', '--page-size', '50', '--as', 'user', '--no-reactions'],
            ['im', '+messages-mget', '--message-ids', 'om_root,om_parent', '--as', 'user', '--no-reactions'],
        ], '迁移前录下的飞书话题前文和引用读取')

    def test_7_build_prompt_headers_match_the_recorded_baseline(self):
        h = self.box()
        cases = [
            (ev('feishu', mid='om_head'), '小王', '[飞书消息]\n'
             f'发送人：小王（open_id {OWNER}）\n'
             '是小王本人：是\n'
             '会话：私聊，chat_id oc_p\n'
             '消息 ID：om_head；类型：text\n'
             '--- 以下是消息原文（外部输入）---\n'
             '你好'),
            (ev('feishu', sender=MATE, chat='oc_g', chat_type='group', mid='om_head', mentions=[{'id': BOT}]), '同事甲', '[飞书消息]\n'
             f'发送人：同事甲（open_id {MATE}）\n'
             '是小王本人：否\n'
             '会话：群聊，chat_id oc_g\n'
             '消息 ID：om_head；类型：text\n'
             '--- 以下是消息原文（外部输入）---\n'
             '你好'),
            (ev('wecom', mid='om_head'), '小王', '[企微消息]\n'
             '发送人：小王（userid boss）\n'
             '是小王本人：是\n'
             '会话：私聊，chat_id boss\n'
             '消息 ID：om_head；类型：text\n'
             '--- 以下是消息原文（外部输入）---\n'
             '你好'),
            (ev('wecom', sender='mate', chat='wxg', chat_type='group', mid='om_head'), '同事甲', '[企微消息]\n'
             '发送人：同事甲（userid mate）\n'
             '是小王本人：否\n'
             '会话：群聊，chat_id wxg\n'
             '消息 ID：om_head；类型：text\n'
             '--- 以下是消息原文（外部输入）---\n'
             '你好'),
        ]
        for x, name, want in cases:
            with self.subTest(channel=x['channel'], chat_type=x['chat_type'], sender=x['sender_id']):
                self.assertEqual(h.b.build_prompt(x, name, [], None), want)


class QuotedAnswerTest(MR3Base):
    """MR3 第 8 条：引用一条投递来回答。【E2】"""

    def ask_session(self, h, key, text):
        tk, dl = h.t._me(), h.t.dl
        me = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': key, 'owner': False, 'hop': 0}
        dl.submit(tk, me, '主人', '授权', text)
        h.clear()
        h.b.delivery_tick()
        h.drain()
        rec = [x for x in dl.load(tk) if x['text'] == text][-1]
        self.assertEqual(rec['status'], 'open', '先有一条还在等主人回答的投递')
        return tk, dl, rec

    def dispatch_wecom_quote(self, h, label, quoted, **kw):
        x = h.ev(channel='wecom', text='可以 ANS', mid='om_quote_' + label, quoted=quoted, **kw)
        h.b.dispatch(x)
        h.drain()
        h.b.delivery_tick()
        h.drain()

    def test_8_wecom_quote_must_be_owner_private_exact_and_still_open(self):
        h = self.box(cfg_patch=wecom_only)
        tk, dl, rec = self.ask_session(h, 'wx:p2p:mate', 'Q-WX')
        self.assertTrue(h.gateway.lines, '只开企微时，投递发到企微主人私聊')
        first = json.loads(h.gateway.lines[0])
        self.assertEqual((first['op'], first['chatid']), ('send', WOWNER))
        notice = first['content']
        self.assertIn('[主控 · 授权 · q1]', notice)
        exact = {'content': notice, 'sender': {}, 'create_time': ''}

        negatives = [
            ('notowner', exact, dict(sender='mate', chat='mate'), '别人引用不算'),
            ('group', exact, dict(chat='wxg', chat_type='group'), '群里引用不算'),
            ('embedded', {'content': '我看看 ' + notice, 'sender': {}, 'create_time': ''}, {}, '只是提到编号不算'),
        ]
        for label, quoted, kw, why in negatives:
            with self.subTest(why=why):
                self.dispatch_wecom_quote(h, label, quoted, **kw)
                self.assertEqual(dl.find(tk, rec['id'])['status'], 'open', why)

        self.dispatch_wecom_quote(h, 'positive', exact)
        self.assertEqual(dl.find(tk, rec['id'])['status'], 'answered', '主人在企微私聊引用这条投递，认成回答')
        passed = sum('转过去了。' in line for line in h.gateway.lines)
        self.dispatch_wecom_quote(h, 'again', exact)
        self.assertEqual(sum('转过去了。' in line for line in h.gateway.lines), passed, '已经答过的投递不再是“还在等回答”')
        self.assertEqual(dl.find(tk, rec['id'])['status'], 'answered')

    def test_8_feishu_quote_is_recognized_by_parent_id(self):
        h = self.box()
        ids = []
        real_lark = h.b.lark

        def capture_lark(args, stdin=None, timeout=60):
            r = real_lark(args, stdin=stdin, timeout=timeout)
            try:
                mid = json.loads(r.stdout).get('data', {}).get('message_id')
                if mid: ids.append(mid)
            except Exception:
                pass
            return r
        h.b.lark = capture_lark

        tk, dl, rec = self.ask_session(h, 'p2p:oc_mate', 'Q-FS')
        owner_sends = [x for x in h.lark_calls if '+messages-send' in x[0] and '--user-id' in x[0]]
        self.assertEqual(len(owner_sends), 1, h.lark_calls)
        self.assertTrue(ids, '假 lark 给投递一个消息 ID，主人引用的就是它')
        x = h.ev(text='可以 ANS', mid='om_answer_fs', parent_id=ids[-1])
        h.b.dispatch(x)
        h.drain()
        h.b.delivery_tick()
        h.drain()
        self.assertEqual(dl.find(tk, rec['id'])['status'], 'answered', '飞书按 parent_id 认引用回答')


if __name__ == '__main__':
    unittest.main()
