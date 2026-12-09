"""P1b MR1 的中立能力词表、harness 工具映射和旧工具名兼容翻译。

Input:  app/permcaps.py（按文件路径加载）；纯数据和纯函数，不连任何服务
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；逐条覆盖 contract.frozen.md §4 MR1 的七条行为句子
"""
import importlib.util
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


P = load('permcaps')

CAPS_V1 = [
    'fs.read.file',
    'fs.read.notebook',
    'fs.search.content',
    'fs.search.path',
    'fs.search.list',
    'fs.write.file',
    'fs.edit.file',
    'fs.edit.file_multi',
    'fs.edit.notebook',
    'shell.exec',
    'web.fetch',
    'web.search',
    'agent.spawn',
    'mcp.use',
]


class CapsCatalogTest(unittest.TestCase):
    def test_caps_v1_exact_and_atomic(self):
        self.assertEqual(list(P.CAPS_V1), CAPS_V1)
        self.assertEqual(len(P.CAPS_V1), 14)
        self.assertEqual(len(set(P.CAPS_V1)), len(P.CAPS_V1))
        self.assertTrue(all(isinstance(cap, str) and cap for cap in P.CAPS_V1))
        for group in P.CAP_INPUT_ALIASES:
            self.assertNotIn(group, P.CAPS_V1)

    def test_star_expands_to_frozen_catalog(self):
        got = P.expand_caps('*', 'v1')
        self.assertEqual(got, CAPS_V1)
        for cap in ('web.fetch', 'web.search', 'agent.spawn', 'mcp.use'):
            self.assertIn(cap, got)
        with self.assertRaises(ValueError):
            P.expand_caps('*', 'v0')

    def test_expand_caps_keeps_explicit_order_and_rejects_non_atoms(self):
        got = P.expand_caps(['shell.exec', 'fs.read.file', 'shell.exec'], 'v1')
        self.assertEqual(got, ['shell.exec', 'fs.read.file'])
        for bad in ('fs.read', 'fs.unknown', '', None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    P.expand_caps([bad], 'v1')

    def test_input_aliases_expand_only_for_new_input(self):
        self.assertEqual(P.expand_input_caps(['fs.read'], 'v1'), ['fs.read.file', 'fs.read.notebook'])
        self.assertEqual(P.expand_input_caps(['fs.search'], 'v1'), ['fs.search.content', 'fs.search.path', 'fs.search.list'])
        self.assertEqual(P.expand_input_caps(['fs.edit'], 'v1'), ['fs.edit.file', 'fs.edit.file_multi', 'fs.edit.notebook'])
        with self.assertRaises(ValueError):
            P.expand_input_caps(['mcp'], 'v1')


if __name__ == '__main__':
    unittest.main()
