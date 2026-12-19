"""中英双语地基：文案表、协议词别名、实例语言和实例安装。不连 IM、不调真 Claude。

Input:  app/i18n.py；test_accept_flow.Inst 生成的临时实例
Output: unittest 结果
Pos:    i18n-core 的行为测试；静态中文存量检查在 test_i18n_static.py
"""
import importlib.util
import json
import os
import string
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402


def load_i18n(path):
    spec = importlib.util.spec_from_file_location('i18n_test_' + uuid.uuid4().hex[:8], path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def fields(text):
    return {x[1].split('.', 1)[0].split('[', 1)[0] for x in string.Formatter().parse(text) if x[1] is not None}


class TextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_i18n(ROOT / 'app' / 'i18n.py')

    def test_key_and_placeholder_parity(self):
        for key, row in self.m.TEXT.items():
            with self.subTest(key):
                self.assertEqual(set(row), {'zh', 'en'})
                zh, en = fields(row['zh']), fields(row['en'])
                self.assertEqual(zh, en, f'{key}: zh={sorted(zh)} en={sorted(en)}')
                self.assertNotIn('', zh, '只用命名占位符')

    def test_validate_full_table_passes(self):
        """显式调用全量校验：键完整、占位符一致、协议词完整；import i18n 不再自动跑 validate。"""
        self.assertIsNone(self.m.validate())
        self.assertTrue(self.m.TEXT)
        for key, row in self.m.TEXT.items():
            with self.subTest(text=key):
                self.assertEqual(set(row), {'zh', 'en'})
                zh, en = fields(row['zh']), fields(row['en'])
                self.assertEqual(zh, en)
                self.assertNotIn('', zh)
        self.assertTrue(self.m.PROTOCOL_ALIASES)
        for ns, table in self.m.PROTOCOL_ALIASES.items():
            self.assertTrue(table, ns)
            for ident, row in table.items():
                with self.subTest(protocol=f'{ns}/{ident}'):
                    for lang in ('zh', 'en', 'legacy'):
                        self.assertIsInstance(row.get(lang), list)
                        self.assertTrue(all(isinstance(w, str) for w in row[lang]))
                    self.assertEqual(self.m.canon(ns, ident), ident)

    def test_tr_renders_both_languages(self):
        kw = dict(who='主控', agent='claude', model='opus', effort='')
        self.assertEqual(self.m.tr('zh', 'model.changed', **kw), '主控换成 claude · opus，下一轮生效。')
        self.assertEqual(self.m.tr('en', 'model.changed', **dict(kw, who='coordinator')),
                         'coordinator now uses claude · opus; it takes effect on the next turn.')

    def test_missing_key_language_and_param_are_errors(self):
        for call, word in ((lambda: self.m.tr('zh', 'model.missing'), '文案键'),
                           (lambda: self.m.tr('fr', 'model.changed', who='x', agent='a', model='m', effort=''), '语言'),
                           (lambda: self.m.tr('zh', 'model.changed', who='x', agent='a', model='m'), 'effort')):
            with self.subTest(word):
                with self.assertRaises(KeyError) as cm: call()
                self.assertIn(word, cm.exception.args[0])

    def test_canon_accepts_canonical_english_chinese_and_legacy(self):
        for ns, words, want in (('layer', ('ctrl', 'CTRL', ' controller ', '主控', 'control'), 'ctrl'),
                                ('reset', ('reset', 'RESET', 'default', '默认'), 'reset')):
            for word in words:
                with self.subTest(ns=ns, word=word): self.assertEqual(self.m.canon(ns, word), want)
        self.assertIsNone(self.m.canon('layer', '评审'))
        self.assertIsNone(self.m.canon('reset', ''))
        self.assertIsNone(self.m.canon('reset', 1))
        with self.assertRaises(KeyError): self.m.canon('no-such-ns', 'ctrl')

    def test_label_uses_current_language_and_errors_on_bad_ids(self):
        self.assertEqual((self.m.label('layer', 'ctrl', 'zh'), self.m.label('layer', 'ctrl', 'en')), ('主控', 'coordinator'))   # 术语统一（5.8.0 english-e）：controller 旧词在别名表里照样认，见上面 canon 一行
        self.assertEqual((self.m.label('reset', 'reset', 'zh'), self.m.label('reset', 'reset', 'en')), ('默认', 'default'))
        for args in (('layer', 'missing', 'zh'), ('layer', 'ctrl', 'fr')):
            with self.subTest(args):
                with self.assertRaises(KeyError): self.m.label(*args)

    def test_language_reads_top_level_config(self):
        self.assertEqual((self.m.language({}), self.m.language({'language': 'zh'}), self.m.language({'language': 'en'})), ('zh', 'zh', 'en'))
        for bad in ('fr', '', None, 1):
            with self.subTest(bad):
                with self.assertRaises(ValueError) as cm: self.m.language({'language': bad})
                self.assertIn('language', str(cm.exception))


class InstallTest(unittest.TestCase):
    def test_instance_can_import_i18n_and_translate(self):
        e = Inst(self, cfg_patch=lambda c: c.update(language='en'), lead=False)
        code = '''import i18n
lang = i18n.language()
who = i18n.label("layer", "ctrl", lang)
print(lang)
print(i18n.tr(lang, "model.changed", who=who, agent="claude", model="opus", effort=""))'''
        r = subprocess.run([sys.executable, '-c', code], cwd=str(e.inst), env=e.clean_env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['en', 'coordinator now uses claude · opus; it takes effect on the next turn.'])
        self.assertTrue((e.inst / 'i18n.py').exists(), 'scaffold 没把 i18n.py 放进实例')
        deny = json.loads((e.inst / 'claude-settings.json').read_text(encoding='utf-8'))['permissions']['deny']
        self.assertIn(f'Edit(/{e.inst}/i18n.py)', deny)


if __name__ == '__main__':
    unittest.main()
