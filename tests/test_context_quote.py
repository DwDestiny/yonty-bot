"""引用的原消息要带进提示词（#93）。

Input:  test_accept_flow.Inst 的临时实例；lark 换成假的，按参数回前文列表和 mget 结果
Output: unittest 结果
Pos:    bridge.fetch_context：被引用的消息“见过”（例如机器人自己的回复）也要带上；内容全是虚构的
"""
import json
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


def msg(mid, text, t='2026-12-03 11:30', who='机器人'):
    return {'message_id': mid, 'content': text, 'create_time': t, 'sender': {'name': who, 'sender_type': 'app'}}


class QuoteTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b
        self.b.CTX['enabled'] = True
        self.calls = []
        self.listed, self.store = [], {}

        def lark(args, timeout=None):
            self.calls.append(args)
            if '+messages-mget' in args:
                ids = args[args.index('--message-ids') + 1].split(',')
                data = {'messages': [self.store[i] for i in ids if i in self.store]}
            else:
                data = {'messages': list(self.listed)}
            return types.SimpleNamespace(stdout=json.dumps({'data': data}), returncode=0)
        self.b.lark = lark

    def ev(self, parent):
        return {'channel': 'feishu', 'message_id': 'om_new', 'chat_id': 'oc_x', 'chat_type': 'p2p',
                'create_time': '1796297723000', 'reply_to': parent}

    def test_quote_of_seen_bot_reply_is_kept(self):
        self.store['om_bot'] = msg('om_bot', '要不要把 S1 停掉？')
        ctx, quoted = self.b.fetch_context(self.ev('om_bot'), {'ctx_ids': ['om_bot']})
        self.assertIsNotNone(quoted, '机器人自己的回复记成见过，引用它时也要带上')
        self.assertEqual(quoted['message_id'], 'om_bot')
        self.assertIn('S1', self.b.build_prompt(self.ev('om_bot'), '主人', ctx, quoted))

    def test_quote_inside_fresh_context_reused(self):
        self.listed = [msg('om_bot', '要不要把 S1 停掉？')]
        ctx, quoted = self.b.fetch_context(self.ev('om_bot'), {})
        self.assertEqual((quoted or {}).get('message_id'), 'om_bot')
        self.assertFalse(any('+messages-mget' in c for c in self.calls), '前文里已经有，不用再取')

    def test_bad_context_timestamp_is_skipped(self):
        """前文里有一条 create_time 坏了：这条不进上下文，不能当成 epoch 0 骗过时间窗。"""
        self.listed = [msg('om_good', '正常'), msg('om_bad', '坏了', t='bad-time')]
        ctx, quoted = self.b.fetch_context(self.ev(None), {})
        self.assertEqual([m['message_id'] for m in ctx], ['om_good'])
        self.assertIsNone(quoted)

    def test_no_quote(self):
        ctx, quoted = self.b.fetch_context(self.ev(None), {})
        self.assertIsNone(quoted)


if __name__ == '__main__':
    unittest.main()
