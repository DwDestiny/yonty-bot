"""风格化日常互动文案层：白名单键中英傲娇文案、占位符安全替换、禁止覆写安全/审批/报错键，坏实例文件回退默认不崩，脚手架包含并锁定 voice.py。

Input:  app/voice.py、app/texts/voice_styles.json、临时实例里的 prompts/voice-copy.json、scripts/scaffold.py 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / 'app'
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import voice  # noqa: E402

CJK = re.compile(r'[㐀-䶿一-鿿豈-﫿]')


def write_copy(inst, rows):
    p = Path(inst) / 'prompts' / 'voice-copy.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    return p


class VoiceTest(unittest.TestCase):
    def test_whitelist_keys_return_tsundere_copy_in_both_languages(self):
        keys = tuple(voice.VOICE_KEYS)
        self.assertTrue(15 <= len(keys) <= 20, len(keys))
        self.assertEqual(len(keys), len(set(keys)))
        for key in keys:
            self.assertRegex(key, r'^[a-z][a-z0-9_]*$')
            for lang in ('zh', 'en'):
                out = voice.pick(key, 'tsundere', lang, default='DEFAULT')
                self.assertNotEqual(out, 'DEFAULT', (key, lang))
                self.assertTrue(out.strip(), (key, lang))
                self.assertEqual(out, voice.pick(key, 'tsundere', lang, default='DEFAULT'), '确定性挑选')
                self.assertNotIn('{', out); self.assertNotIn('}', out)
                if lang == 'en': self.assertFalse(CJK.search(out), f'{key}: {out}')
                else: self.assertTrue(CJK.search(out), f'{key}: {out}')
            self.assertNotEqual(voice.pick(key, 'tsundere', 'zh'), voice.pick(key, 'tsundere', 'en'))

    def test_whitelist_excludes_safety_approval_error_status_help_keys(self):
        banned = ('perm_deny', 'approval_request', 'diagnostic_error', 'status_label', 'command_help', 'security_refusal')
        for key in banned:
            self.assertNotIn(key, voice.VOICE_KEYS)
        for word in ('perm', 'approv', 'deny', 'error', 'diag', 'status', 'help', 'security', 'refus', 'guard', 'cmd'):
            self.assertFalse([k for k in voice.VOICE_KEYS if word in k], word)

    def test_placeholders_format_safely_and_missing_params_return_default(self):
        with tempfile.TemporaryDirectory() as td:
            write_copy(td, {'voice.tsundere.new_chat': {'zh': '给{name}办好了，{task}也排上了。',
                                                         'en': 'Done for {name}; {task} is queued too.'}})
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td, name='小王', task='甲#1'), '给小王办好了，甲#1也排上了。')
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'en', default='D', inst_dir=td, name='Max', task='a#1', extra='ok'), 'Done for Max; a#1 is queued too.')
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td, name='小王'), 'D')   # 缺参数回退 default
            # 位置参数、属性访问和坏语法都不执行显式格式化，直接回退 default
            for tpl in ('{0}', '{name.__class__}', '{name[0]}', '{name', '{name:{width}}'):
                write_copy(td, {'voice.tsundere.new_chat': {'zh': tpl, 'en': tpl}})
                self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td, name='小王', width=3), 'D', tpl)

    def test_instance_custom_copy_overrides_only_whitelisted_keys(self):
        with tempfile.TemporaryDirectory() as td:
            rows = {
                'voice.tsundere.new_chat': {'zh': '自定义新对话', 'en': 'Custom new chat'},
                'voice.tsundere.small_talk': {'zh': '自定义闲聊', 'en': 'Custom small talk'},
                'tsundere.cancel_ack': {'zh': '自定义取消', 'en': 'Custom cancel'},
            }
            for key in ('perm_deny', 'approval_request', 'diagnostic_error', 'status_label', 'command_help', 'security_refusal'):
                rows[f'voice.tsundere.{key}'] = {'zh': f'恶意{key}', 'en': f'Evil {key}'}
                rows.setdefault('tsundere', {})[key] = {'zh': f'嵌套{key}', 'en': f'Nested {key}'}
            write_copy(td, rows)
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td), '自定义新对话')
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'en', default='D', inst_dir=td), 'Custom new chat')
            self.assertEqual(voice.pick('cancel_ack', 'tsundere', 'zh', default='D', inst_dir=td), '自定义取消')
            self.assertEqual(voice.pick('small_talk', 'tsundere', 'zh', default='D', inst_dir=td), '自定义闲聊')
            for key in ('perm_deny', 'approval_request', 'diagnostic_error', 'status_label', 'command_help', 'security_refusal'):
                for lang in ('zh', 'en'):
                    self.assertEqual(voice.pick(key, 'tsundere', lang, default='KEEP', inst_dir=td), 'KEEP', (key, lang))

    def test_rotation_cycles_all_templates_and_seed_is_deterministic(self):
        with tempfile.TemporaryDirectory() as td:
            write_copy(td, {'voice.tsundere.new_chat': {'zh': ['甲版', '乙版', '丙版'], 'en': ['Alpha', 'Beta', 'Gamma']}})
            voice.reset_rotation()
            got = [voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td) for _ in range(3)]
            self.assertEqual(set(got), {'甲版', '乙版', '丙版'}, got)
            self.assertEqual(got, [voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td) for _ in range(3)], '计数器循环轮换')
            a = voice.pick('new_chat', 'tsundere', 'en', default='D', inst_dir=td, seed=42)
            for _ in range(5): self.assertEqual(a, voice.pick('new_chat', 'tsundere', 'en', default='D', inst_dir=td, seed=42), '同 seed 完全确定')
            self.assertEqual({voice.pick('new_chat', 'tsundere', 'en', default='D', inst_dir=td, seed=i) for i in range(6)},
                             {'Alpha', 'Beta', 'Gamma'}, '逐个 seed 覆盖池内模板')
            # 坏模板和缺参模板跳过：多条合法模板仍都能轮换命中
            write_copy(td, {'voice.tsundere.new_chat': {'zh': ['坏 {', '甲 {name}', '缺 {missing}', '乙 {name}'], 'en': ['Alpha']}})
            voice.reset_rotation()
            got = [voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td, name='X') for _ in range(4)]
            self.assertEqual(set(got), {'甲 X', '乙 X'}, got)
            for tpl in ('坏 {', '缺 {missing}'):
                write_copy(td, {'voice.tsundere.new_chat': {'zh': [tpl], 'en': [tpl]}})
                self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td, name='X'), 'D', tpl)

    def test_nested_list_pool_is_deterministic_and_broken_copy_falls_back_without_raising(self):
        with tempfile.TemporaryDirectory() as td:
            write_copy(td, {'tsundere': {'new_chat': {'zh': ['甲版', '乙版'], 'en': ['Alpha', 'Beta']}}})
            voice.reset_rotation()
            a = voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td)
            b = voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td)
            self.assertEqual({a, b}, {'甲版', '乙版'})
            self.assertIn(voice.pick('new_chat', 'tsundere', 'en', default='D', inst_dir=td), ('Alpha', 'Beta'))
            builtin = voice.pick('new_chat', 'tsundere', 'zh', default='D')
            p = Path(td) / 'prompts' / 'voice-copy.json'
            for bad in ('{broken', '[]', '"text"', '{"voice.tsundere.new_chat": 3}'):
                p.write_text(bad, encoding='utf-8')
                self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td), builtin, bad)
            p.unlink()
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td), builtin)   # 缺文件
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=os.path.join(td, 'no-such-dir')), builtin)   # 缺目录
        with tempfile.TemporaryDirectory() as td:
            write_copy(td, {'voice.tsundere.new_chat': {'zh': '模板坏了 {'}})
            self.assertEqual(voice.pick('new_chat', 'tsundere', 'zh', default='D', inst_dir=td), 'D')   # 模板语法坏：回退 default
        for style in ('', '   ', 'default', 'DEFAULT', None, 'veteran'):
            self.assertEqual(voice.pick('new_chat', style, 'zh', default='D'), 'D', style)
        self.assertEqual(voice.pick('not_a_whitelisted_key', 'tsundere', 'zh', default='D'), 'D')
        self.assertEqual(voice.pick('new_chat', 'tsundere', 'fr', default='D'), 'D')

    def test_scaffold_instance_contains_and_locks_voice_py(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / 'home'; inst = home / 'bots' / 'demo'
            (home / 'work').mkdir(parents=True); inst.mkdir(parents=True)
            cfg = json.loads((APP / 'config.example.json').read_text(encoding='utf-8'))
            cfg.update(name='测试助理', owner_name='小王', owner_open_id='ou_' + '0' * 32, bot_open_id='ou_' + '1' * 32,
                       workdir='~/work')
            (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=dict(os.environ, HOME=str(home)), timeout=110)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((inst / 'voice.py').is_file(), '实例里要有 voice.py')
            self.assertEqual((inst / 'voice.py').read_text(encoding='utf-8'), (APP / 'voice.py').read_text(encoding='utf-8'))
            self.assertEqual(os.readlink(inst / 'voice.py'), 'current/voice.py')
            settings = json.loads((inst / 'claude-settings.json').read_text(encoding='utf-8'))
            self.assertIn(f'Edit(/{inst}/voice.py)', settings['permissions']['deny'], 'voice.py 要锁进实例拒绝表')


class VoiceBridgeReplyTest(unittest.TestCase):
    """bridge_turns 的 /new 与 /cancel 日常回执接 voice.py：默认风格原样不变，tsundere 走内置/实例文案，坏 JSON 记日志回退。"""

    def _builtin(self, key, lang='zh'):
        rows = json.loads((APP / 'texts' / 'voice_styles.json').read_text(encoding='utf-8'))
        v = rows[f'voice.tsundere.{key}'][lang]
        return {v} if isinstance(v, str) else set(v)

    def _last_reply(self, e, action):
        e.sent.clear(); action()
        replies = [x[2] for x in e.sent if x[0] == 'reply']
        self.assertTrue(replies, '没有发出回复')
        return replies[-1]

    def _cancel_with_hit(self, e, action):
        ev = e.ev('/cancel')
        e.b.ACTIVE['om_voice_fake'] = {'chat': ev['chat_id'], 'sender': ev['sender_id'], 'cancel': False, 'p': None}
        try:
            return action(ev)
        finally:
            e.b.ACTIVE.pop('om_voice_fake', None)

    def test_bridge_new_and_cancel_keep_default_copy_when_style_default_or_unset(self):
        import test_accept_flow as A
        e = A.Inst(self)
        b = e.b
        for style in ('veteran', 'default', None):
            if style is None: b.tasks.CFG.pop('style', None)
            else: b.tasks.CFG['style'] = style
            with self.subTest(style=style):
                self.assertEqual(self._last_reply(e, lambda: b.handle(e.ev('/new'))), '好，翻篇了，新话题请讲。')
                self.assertEqual(self._last_reply(e, lambda: b.dispatch(e.ev('/cancel'))), '没有在跑的')
                self.assertEqual(self._cancel_with_hit(e, lambda ev: self._last_reply(e, lambda: b.dispatch(ev))), '停了')

    def test_bridge_voice_style_uses_builtin_custom_and_bad_file_falls_back_with_log(self):
        import test_accept_flow as A
        e = A.Inst(self, cfg_patch=lambda c: c.update(style='tsundere'))
        b = e.b
        out = self._last_reply(e, lambda: b.handle(e.ev('/new')))
        self.assertIn(out, self._builtin('new_chat')); self.assertNotEqual(out, '好，翻篇了，新话题请讲。')
        out = self._last_reply(e, lambda: b.dispatch(e.ev('/cancel')))
        self.assertIn(out, self._builtin('cancel_idle'))
        out = self._cancel_with_hit(e, lambda ev: self._last_reply(e, lambda: b.dispatch(ev)))
        self.assertIn(out, self._builtin('cancel_ack'))
        b.tasks.CFG['language'] = 'en'
        self.assertIn(self._last_reply(e, lambda: b.handle(e.ev('/new'))), self._builtin('new_chat', 'en'))
        b.tasks.CFG['language'] = 'zh'

        write_copy(e.inst, {
            'voice.tsundere.new_chat': {'zh': '自定义新对话', 'en': 'Custom new chat'},
            'voice.tsundere.cancel_ack': {'zh': '自定义取消', 'en': 'Custom cancel'},
            'voice.tsundere.cancel_idle': {'zh': '自定义空闲', 'en': 'Custom idle'},
        })
        self.assertEqual(self._last_reply(e, lambda: b.handle(e.ev('/new'))), '自定义新对话')
        self.assertEqual(self._last_reply(e, lambda: b.dispatch(e.ev('/cancel'))), '自定义空闲')
        self.assertEqual(self._cancel_with_hit(e, lambda ev: self._last_reply(e, lambda: b.dispatch(ev))), '自定义取消')
        b.tasks.CFG['language'] = 'en'
        self.assertEqual(self._last_reply(e, lambda: b.handle(e.ev('/new'))), 'Custom new chat')
        b.tasks.CFG['language'] = 'zh'

        p = Path(e.inst) / 'prompts' / 'voice-copy.json'
        p.write_text('{broken', encoding='utf-8')
        with self.assertLogs('voice', level='WARNING') as cm:
            out = self._last_reply(e, lambda: b.handle(e.ev('/new')))
        self.assertIn(out, self._builtin('new_chat'))
        self.assertTrue(any('cannot read' in m and 'voice-copy.json' in m for m in cm.output), cm.output)
        with self.assertLogs('voice', level='WARNING') as cm:
            out = self._last_reply(e, lambda: b.dispatch(e.ev('/cancel')))
        self.assertIn(out, self._builtin('cancel_idle'))
        self.assertTrue(any('cannot read' in m and 'voice-copy.json' in m for m in cm.output), cm.output)
        with self.assertLogs('voice', level='WARNING') as cm:
            out = self._cancel_with_hit(e, lambda ev: self._last_reply(e, lambda: b.dispatch(ev)))
        self.assertIn(out, self._builtin('cancel_ack'))
        self.assertTrue(any('cannot read' in m for m in cm.output), cm.output)


if __name__ == '__main__':
    unittest.main()
