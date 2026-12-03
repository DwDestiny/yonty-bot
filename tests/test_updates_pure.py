"""updates.ver、newer、patch：决定自动装还是先问主人的三个纯函数（#48）。

Input:  app/ 下被测模块（按文件路径加载）；全是假数据，不连任何服务
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import importlib.util, os, sys, tempfile, unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


U = load('updates')


class VerTest(unittest.TestCase):
    def test_claude_banner(self): self.assertEqual(U.ver('claude 2.1.332 (Claude Code)'), '2.1.332')
    def test_prefix_and_suffix(self): self.assertEqual(U.ver('v1.2.3-beta'), '1.2.3')
    def test_empty_and_none(self):
        self.assertEqual(U.ver(''), '')
        self.assertEqual(U.ver(None), '')
    def test_no_version(self):
        self.assertEqual(U.ver('command not found'), '')
        self.assertEqual(U.ver('1.2'), '')
    def test_first_of_many(self): self.assertEqual(U.ver('1.0.0 -> 2.0.0'), '1.0.0')


class NewerTest(unittest.TestCase):
    def test_numeric_not_string_compare(self):
        self.assertTrue(U.newer('1.10.0', '1.9.0'))
        self.assertFalse(U.newer('1.9.0', '1.10.0'))
    def test_patch_major(self):
        self.assertTrue(U.newer('1.0.1', '1.0.0'))
        self.assertTrue(U.newer('2.0.0', '1.99.99'))
    def test_equal_is_not_newer(self): self.assertFalse(U.newer('1.0.0', '1.0.0'))
    def test_empty_side_is_false(self):
        self.assertFalse(U.newer('', '1.0.0'))
        self.assertFalse(U.newer('1.0.0', ''))
        self.assertFalse(U.newer('', ''))


class PatchTest(unittest.TestCase):
    def test_same_minor(self): self.assertTrue(U.patch('3.17.0', '3.17.4'))
    def test_other_minor(self): self.assertFalse(U.patch('3.17.0', '3.18.0'))
    def test_other_major(self): self.assertFalse(U.patch('3.17.0', '4.17.0'))
    def test_empty_is_false(self):
        self.assertFalse(U.patch('', '3.17.0'))
        self.assertFalse(U.patch('3.17.0', ''))


if __name__ == '__main__': unittest.main()
