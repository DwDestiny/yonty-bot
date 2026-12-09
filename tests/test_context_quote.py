"""引用的原消息要带进提示词（#93）。

Input:  test_accept_flow.Inst 的临时实例；lark 换成假的，按参数回前文列表和 mget 结果
Output: unittest 结果
Pos:    bridge.fetch_context：被引用的消息“见过”（例如机器人自己的回复）也要带上；内容全是虚构的
        被引用的是带文件的消息时，附件下到实例 inbox、提示里带路径（渠道对象的 save_files；线上热修的现场）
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

    def test_reply_to_a_file_message_downloads_it_and_names_it_in_the_prompt(self):
        """线上现场：有人回复一条带文件的消息并 @ 机器人“审一下”。主控这一轮取前文拿到被引用的那条，渠道对象把它的附件下到实例 inbox，提示里带上路径。"""
        self.listed = [dict(msg('om_file', json.dumps({'file_key': 'file_k9', 'file_name': '需求说明.pdf'}), who='同事'), message_type='file',
                           sender={'name': '同事', 'sender_type': 'user'})]
        inner = self.b.lark

        def lark(args, timeout=None):
            self.calls.append(args)
            if '+messages-resources-download' not in args: return inner(args, timeout)
            d = args[args.index('--output') + 1]; os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, 'file_k9'), 'wb') as f: f.write(b'PDF')
            return types.SimpleNamespace(stdout='{}', returncode=0)
        self.b.lark = lark
        ev = dict(self.ev('om_file'), message_type='text', content='审一下', sender_id='ou_mate')
        ctx, quoted = self.b.fetch_context(ev, {})
        files = self.b.channels.of(ev).save_files(ev, quoted)
        self.assertEqual(['om_file-0-需求说明.pdf'], [os.path.basename(f) for f in files])
        self.assertTrue(files[0].startswith(self.b.MEDIA_DIR + os.sep) and 'private' not in files[0], '不是主人私聊里的：落实例 inbox')
        self.assertIn('附件已存到本机：' + files[0], self.b.build_prompt(ev, '同事', ctx, quoted))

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
