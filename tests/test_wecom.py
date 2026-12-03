"""企微渠道：只启用企微的实例能生成；事件归一、会话 key、主人识别、守则渲染。不连企微、不调 Claude。

Input:  scripts/scaffold.py 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT, TEMPLATES  # noqa: E402


class WecomTest(unittest.TestCase):
    """企微渠道：只启用企微的实例能生成；事件归一、会话 key、主人识别、守则渲染。不连企微、不调 Claude。"""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name) / 'home'
        cls.inst = cls.home / 'bots' / 'wx'
        cls.inst.mkdir(parents=True)
        (cls.home / 'work').mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', workdir='~/work')
        cfg.pop('owner_open_id'); cfg.pop('bot_open_id')
        cfg['channels'] = {'feishu': {'enabled': False}, 'wecom': {'enabled': True, 'owner_userid': 'wangxiao'}}
        (cls.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        cls.out = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(cls.inst), '--no-npm'],
                                 capture_output=True, text=True, env=dict(os.environ, HOME=str(cls.home)))
        spec = importlib.util.spec_from_file_location('fcb_bridge_wx', cls.inst / 'bridge.py')
        cls.b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.b)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scaffold_wecom_only(self):
        self.assertEqual(self.out.returncode, 0, self.out.stderr)
        self.assertTrue((self.inst / 'wecom_gateway.mjs').exists())
        self.assertIn('@wecom/aibot-node-sdk', (self.inst / 'package.json').read_text(encoding='utf-8'))
        rules = (self.inst / 'rules.md').read_text(encoding='utf-8')
        self.assertNotIn('{{', rules)
        self.assertIn('## 企业微信', rules)
        self.assertIn('[企微消息]', rules)
        self.assertNotIn('lark-cli im +chat-messages-list', rules, '没启用飞书就不教它翻飞书记录')

    def test_cross_im_needs_confirmation(self):
        d = self.home / 'bots' / 'both'
        d.mkdir(parents=True, exist_ok=True)
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id='ou_test', bot_open_id='ou_bot', workdir='~/work',
                   cross_im_read=True)
        cfg['channels'] = {'feishu': {'enabled': True}, 'wecom': {'enabled': True, 'owner_userid': 'wangxiao'}}
        (d / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        run = lambda *a: subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(d), '--no-npm', *a],
                                        capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))
        r = run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('--confirm-cross-im', r.stderr)
        self.assertEqual(run('--confirm-cross-im').returncode, 0)
        self.assertEqual(run().returncode, 0, '确认过一次，之后重新生成不用再确认')

    def test_requires_owner_userid(self):
        bad = self.home / 'bots' / 'wxbad'
        bad.mkdir(parents=True, exist_ok=True)
        cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
        cfg['channels']['wecom']['owner_userid'] = ''
        (bad / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(bad), '--no-npm'],
                           capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))
        self.assertNotEqual(r.returncode, 0)

    def test_event_normalized(self):
        b = self.b
        ev = b.wecom_event({'msgid': 'm1', 'chattype': 'group', 'chatid': 'g1', 'userid': 'wangxiao',
                            'msgtype': 'text', 'text': '@测试助理 看下这个', 'create_time': 1763600000,
                            'quote': {'msgtype': 'text', 'text': '原话'}})
        self.assertEqual((ev['channel'], ev['chat_type'], ev['chat_id']), ('wecom', 'group', 'g1'))
        self.assertEqual(ev['content'], '看下这个', '去掉开头的 @机器人')
        self.assertEqual(ev['create_time'], '1763600000000', '秒转毫秒')
        self.assertTrue(b.is_owner(ev))
        self.assertEqual(b.session_key(ev), 'wx:grp:g1')
        p2p = b.wecom_event({'msgid': 'm2', 'chattype': 'single', 'userid': 'lisi', 'msgtype': 'text', 'text': 'hi'})
        self.assertEqual((p2p['chat_type'], p2p['chat_id'], b.session_key(p2p)), ('p2p', 'lisi', 'wx:p2p:lisi'))
        self.assertFalse(b.is_owner(p2p))
        prompt = b.build_prompt(ev, '小王', *b.fetch_context(ev, {}))
        self.assertTrue(prompt.startswith('[企微消息]'))
        self.assertIn('原话', prompt)

    def test_idle_rotation_with_channel_prefix(self):
        b = self.b
        self.assertEqual(b.idle_limit('wx:p2p:lisi'), b.P2P_IDLE)
        self.assertEqual(b.idle_limit('wx:grp:g1'), b.GROUP_IDLE)
        self.assertEqual(b.idle_limit('grp:oc:omt'), None)
        s = b.get_session('wx:grp:g9')
        s['last'] = time.time() - b.GROUP_IDLE - 10
        self.assertNotEqual(b.get_session('wx:grp:g9')['id'], s['id'])

    def test_wecom_reply_trims_bytes_and_blocks_at_all(self):
        b = self.b
        sent = []
        orig = b.wecom_send
        b.wecom_send = sent.append
        try:
            b.wecom_reply({'channel': 'wecom', 'message_id': 'm1'}, '中' * 9000 + ' <@all>')
        finally:
            b.wecom_send = orig
        c = sent[0]['content']
        self.assertLessEqual(len(c.encode('utf-8')), 20480)
        self.assertNotIn('<@all>', c)


if __name__ == '__main__':
    unittest.main()
