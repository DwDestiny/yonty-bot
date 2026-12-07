"""旁听：用假 lark 和假 Claude 跑 bridge 的旁听逻辑，不连飞书、不调 Claude。

Input:  scripts/scaffold.py 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import sys
import os
import json
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import BOT, OWNER, TEMPLATES, scaffold_code  # noqa: E402
from test_accept_flow import sys_path  # noqa: E402


class AmbientTest(unittest.TestCase):
    """旁听：用假 lark 和假 Claude 跑 bridge 的旁听逻辑，不连飞书、不调 Claude。"""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        import types
        cls.tmp = tempfile.TemporaryDirectory()
        inst = Path(cls.tmp.name)
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT)
        (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        bin_dir = inst / 'bin'; bin_dir.mkdir()
        fake = bin_dir / 'claude'; fake.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8'); fake.chmod(0o755)
        cls.old_path = os.environ.get('PATH')
        os.environ['PATH'] = str(bin_dir) + os.pathsep + sys_path()   # 干净 PATH：假 claude 在前，系统底座里也不许有真 claude
        for f in scaffold_code():
            (inst / f).write_text((TEMPLATES / f).read_text(encoding='utf-8'), encoding='utf-8')
        spec = importlib.util.spec_from_file_location('fcb_bridge_test', inst / 'bridge.py')
        b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        cls.b, cls.types = b, types
        cls.sent = []
        b.reply = lambda ev, text, in_thread, key=None: cls.sent.append((ev['message_id'], text)) or 'om_out'

    @classmethod
    def tearDownClass(cls):
        if cls.old_path is None: os.environ.pop('PATH', None)
        else: os.environ['PATH'] = cls.old_path
        cls.tmp.cleanup()

    def setUp(self):
        self.sent.clear()
        self.b.amb.clear()
        self.b.amb_buf.clear()

    def msg(self, i, typ='user', at=False, old=False):
        now = time.strftime('%Y-%m-%d %H:%M')
        return {'message_id': f'om_p{i}', 'create_time': '2020-01-01 00:00' if old else now, 'content': f'msg{i}',
                'sender': {'name': 'x', 'sender_type': typ}, 'mentions': [{'id': BOT}] if at else []}

    def test_default_off_and_command_toggles(self):
        b = self.b
        b.lark = lambda args, **k: self.types.SimpleNamespace(stdout=json.dumps({'data': {'messages': []}}), returncode=0)
        self.assertEqual(b.ambient_chats(), {})
        self.assertIn('没开旁听', b.ambient_cmd('oc_a', '/listen'))        # 只写命令：看状态，不切换
        self.assertIn('开始旁听', b.ambient_cmd('oc_a', '/listen on'))
        self.assertIn('oc_a', b.ambient_chats())
        self.assertIn('在旁听', b.ambient_cmd('oc_a', '/listen status'))
        self.assertIn('不旁听', b.ambient_cmd('oc_a', '/listen off'))
        self.assertEqual(b.ambient_chats(), {})

    def test_poll_filters_and_cooldown(self):
        b = self.b
        batches = [[self.msg(1), self.msg(2)],
                   [self.msg(3), self.msg(4, typ='app'), self.msg(5, at=True), self.msg(6, old=True)]]
        batches[1][0]['thread_replies'] = [self.msg(7)]
        cur = {'i': 0}
        b.lark = lambda args, **k: self.types.SimpleNamespace(
            stdout=json.dumps({'data': {'messages': batches[cur['i']]}}), returncode=0)
        b.ambient_cmd('oc_p', '/listen on')            # 开启时群里已有 om_p1、om_p2
        batches[0].append(self.msg(9))                 # 开启后、第一轮拉取前到的消息不能被吞
        flushed = []
        orig_flush, orig_quiet = b.ambient_flush, b.AMB['quiet_seconds']
        b.ambient_flush = lambda c, msgs: flushed.append([m['message_id'] for m in msgs])
        b.AMB['quiet_seconds'] = 0
        try:
            b.ambient_poll_once()
            self.assertEqual(flushed, [['om_p9']], '开启前已有的不处理，开启后到的要处理')
            flushed.clear()
            cur['i'] = 1
            b.ambient_poll_once()
            self.assertEqual(flushed, [['om_p3', 'om_p7']], '跳过机器人、@ 机器人、过期消息，收话题回复')
            b.amb['oc_p']['cool_until'] = time.time() + 999
            batches[1].append(self.msg(8))
            b.ambient_poll_once()
            self.assertEqual(len(flushed), 1, '冷却期内不处理')
            self.assertEqual([m['message_id'] for m in b.amb_buf['oc_p']['msgs']], ['om_p8'])
        finally:
            b.ambient_flush, b.AMB['quiet_seconds'] = orig_flush, orig_quiet
            b.ambient_cmd('oc_p', '/listen off')

    def flush_with(self, output):
        b = self.b
        seen = {}
        def fake(key, s, prompt, owner, private, chat_id, quiet=False, **k):
            seen.update(owner=owner, private=private, quiet=quiet)
            return output
        orig = b.run_claude
        b.run_claude = fake
        try:
            b.ambient_flush('oc_f', [self.msg(1), self.msg(2)])
        finally:
            b.run_claude = orig
        return seen

    def test_reply_mode_and_session_key(self):
        b = self.b
        plain = {'chat_type': 'group', 'chat_id': 'oc_g', 'message_id': 'om_1'}
        reply_quote = dict(plain, root_id='om_0')                      # 引用回复但不在话题里
        topic = dict(plain, root_id='om_0', thread_id='omt_1')
        self.assertEqual(b.session_key(plain), 'grp:oc_g')
        self.assertEqual(b.session_key(reply_quote), 'grp:oc_g')
        self.assertEqual(b.session_key(topic), 'grp:oc_g:omt_1')
        self.assertFalse(b.in_topic(plain))
        self.assertTrue(b.in_topic(topic))
        self.assertEqual(b.session_key({'chat_type': 'p2p', 'chat_id': 'oc_p'}), 'p2p:oc_p')

    def test_group_session_rotates_when_idle(self):
        b = self.b
        s = b.get_session('grp:oc_idle')
        s['last'] = time.time() - b.GROUP_IDLE - 10
        self.assertNotEqual(b.get_session('grp:oc_idle')['id'], s['id'])
        t = b.get_session('grp:oc_idle:omt_1')
        t['last'] = time.time() - b.GROUP_IDLE - 10
        self.assertEqual(b.get_session('grp:oc_idle:omt_1')['id'], t['id'], '话题会话不按闲置轮换')

    def test_no_at_all_and_open_id_in_context(self):
        b = self.b
        self.assertEqual(b.no_at_all('<at user_id="all"></at> 开会'), '@所有人 开会')
        self.assertEqual(b.no_at_all('<at user_id="ou_x">小李</at> 看下'), '<at user_id="ou_x">小李</at> 看下')
        line = b._line({'create_time': '2026-11-20 10:00', 'content': 'hi', 'sender': {'name': '小李', 'id': 'ou_x', 'sender_type': 'user'}})
        self.assertIn('小李(ou_x)', line)

    def test_silent_sends_nothing(self):
        for out in ('{"speak": false, "text": "不用插话"}', '[不回]', '回复：om_p1\n接个梗', '{"speak": "true", "text": "x"}', '{"speak": true, "text": ""}', '不是 JSON'):
            with self.subTest(out): self.flush_with(out); self.assertEqual(self.sent, [], '只有 speak 为真的对象才插话，文字原样不进群')

    def test_schema_flag_only_for_ambient(self):
        b, cmds = self.b, []
        orig = b.stream_claude
        b.stream_claude = lambda cmd, prompt, env, on_extra=None: (cmds.append(list(cmd)), ({'result': '{"speak": false}', 'session_id': 's'}, '{"speak": false}', 0, ''))[1]
        try:
            b.run_claude_once('amb:oc_f', b.get_session('amb:oc_f'), 'x', False, False, 'oc_f')
            b.run_claude_once('grp:oc_f', b.get_session('grp:oc_f'), 'x', False, False, 'oc_f')
        except Exception: pass
        finally: b.stream_claude = orig
        self.assertIn('--json-schema', cmds[0]); self.assertNotIn('--json-schema', cmds[1])

    def test_failure_sends_nothing(self):
        seen = self.flush_with(None)
        self.assertEqual(self.sent, [])
        self.assertTrue(seen['quiet'])

    def test_reply_targets_chosen_message_without_owner_rights(self):
        seen = self.flush_with('{"speak": true, "reply_to": "om_p1", "text": "接个梗"}')
        self.assertEqual(self.sent, [('om_p1', '接个梗')])
        self.assertFalse(seen['owner'])
        self.assertFalse(seen['private'])
        self.assertGreater(self.b.amb['oc_f']['cool_until'], time.time())


if __name__ == '__main__':
    unittest.main()
