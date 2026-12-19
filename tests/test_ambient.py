"""旁听：用假 lark 和假 Claude 跑 bridge 的旁听逻辑，不连飞书、不调 Claude；旁听判断带的守则“群聊旁听”一节按实例语言认（中英两种标题）。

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
import test_accept_flow as A  # noqa: E402
from bases import BOT, OWNER, TEMPLATES, copy_code_dirs, scaffold_code  # noqa: E402
from test_accept_flow import sys_path  # noqa: E402


class SlashRefusalTest(unittest.TestCase):
    """群友发主人才能改的命令：服务当场拒绝，不当普通话交给模型。"""

    def test_mate_listen_and_new_are_refused_without_model(self):
        e = A.Inst(self, cfg_patch=lambda c: c['ambient'].__setitem__('enabled', True))
        for cmd in ('/listen on', '/listen off', '/listen status', '/new'):
            with self.subTest(cmd=cmd):
                sent_before, streams_before = len(e.sent), len(e.streams)
                e.b.handle(e.ev(cmd, sender=A.MATE, chat='oc_g', chat_type='group'))
                self.assertGreater(len(e.sent), sent_before)
                out = e.sent[-1][2]
                self.assertIn('只有主人能改', out)
                self.assertEqual(len(e.streams), streams_before, '拒绝了还起模型')

    def test_owner_new_works_in_private_and_group_new_is_not_a_command_for_owner(self):
        """/new 谁能用、群里怎样（功能地图 slash-commands.md 照这里写）：私聊里主人发了就换新会话、不起模型；主人在群里发不当命令，照常交给主控。"""
        e = A.Inst(self)
        n = len(e.streams)
        e.b.handle(e.ev('/new')); e.drain()
        self.assertIn('翻篇了', e.sent[-1][2]); self.assertEqual(len(e.streams), n, '私聊里 /new 不起模型')
        e.b.handle(e.ev('/new', sender=A.MATE, chat='oc_m', chat_type='p2p')); e.drain()
        self.assertIn('翻篇了', e.sent[-1][2], '同事在自己私聊里也能换新会话'); self.assertEqual(len(e.streams), n, '同事的 /new 也不起模型')
        n = len(e.streams)
        e.b.handle(e.ev('/new', chat='oc_g', chat_type='group')); e.drain()
        self.assertGreater(len(e.streams), n, '主人在群里发 /new 不当命令，交给主控')
        replies = [s[2] for s in e.sent if s[0] == 'reply' and isinstance(s[2], str)]
        self.assertNotIn('翻篇了', replies[-1] if replies else '', '群里没有换成新会话')

    def test_owner_listen_in_group_is_answered_by_the_service(self):
        """/listen 谁能用、群里怎样（功能地图 slash-commands.md 照这里写）：只有主人能改，在群里由服务直接答，不起模型。"""
        e = A.Inst(self, cfg_patch=lambda c: c['ambient'].__setitem__('enabled', True))
        for cmd in ('/listen', '/listen status'):
            with self.subTest(cmd=cmd):
                n = len(e.streams)
                e.b.handle(e.ev(cmd, chat='oc_g', chat_type='group')); e.drain()
                out = [s[2] for s in e.sent if s[0] == 'reply' and isinstance(s[2], str)]
                out = out[-1] if out else ''
                self.assertNotIn('只有主人能改', out, '主人自己的 /listen 不被拒')
                self.assertEqual(len(e.streams), n, f'主人在群里的 {cmd} 由服务直接答：{out!r}')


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
        copy_code_dirs(inst)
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


class AmbientJudgeLanguage(unittest.TestCase):
    """旁听判断带的守则“群聊旁听”一节按实例语言认：英文实例守则里的英文节也进判断的提示（原来只认中文标题，英文实例丢了这一节）。"""

    def judge(self, lang, rules=None):
        """装成 lang 语言的实例（rules 给了就换掉盘上的守则），问一次旁听判断，返回交给后端的守则那一节。"""
        def cfg(c): c.update(language=lang, decide={'enabled': True, 'backend': 'fake', 'timeout': 1, 'points': {'ambient': 'shadow'}}); c['ambient']['enabled'] = True
        e = A.Inst(self, cfg)
        if rules is not None: (e.inst / 'rules.md').write_text(rules, encoding='utf-8')
        seen = {}
        e.b.dm.BACKENDS['fake'] = lambda point, facts, options, c: (seen.update(c), (0.1, 100))[1]
        box, _ = e.b.ambient_judge('oc_g', [{'message_id': 'om_a1', 'content': '这个怎么配？', 'create_time': '2026-01-01 10:00',
                                              'sender': {'id': 'ou_zz9', 'name': '某甲', 'sender_type': 'user'}}])
        box['th'].join(10)
        return seen.get('rule', '')

    def test_english_instance_rules_section_reaches_the_judgement(self):
        rule = self.judge('en')
        self.assertTrue(rule.startswith('## Group listening (Feishu)'), rule[:80])
        self.assertIn('speak', rule); self.assertNotIn('群聊旁听', rule)

    def test_chinese_instance_rules_section_still_reaches_the_judgement(self):
        rule = self.judge('zh')
        self.assertTrue(rule.startswith('## 群聊旁听（飞书）'), rule[:80])
        self.assertIn('speak', rule)

    def test_edited_rules_in_the_other_language_still_carry_their_section(self):
        """主人改过的守则留在原来的语言（实例换了语言服务也不换，/status 有提示）：中文的旁听节照样带上，不因为实例是英文就丢。"""
        mine = '# 测试助理守则\n\n> 由 Yonty Bot v5.0.3 生成 · 2026-12-13 · 人设：工作分身\n\n## 群聊旁听（飞书）\n\n- 我自己写的一条：拿不准就不插，speak 写 false。\n\n## 怎么回\n\n- 只写给人看的话。\n'
        rule = self.judge('en', rules=mine)
        self.assertTrue(rule.startswith('## 群聊旁听（飞书）'), rule[:80])
        self.assertNotIn('怎么回', rule)   # 只到下一个标题


if __name__ == '__main__':
    unittest.main()
