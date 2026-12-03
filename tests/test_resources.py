"""resources.parse_mem：任务书“资源”一行的单位和边界（#47）。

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


R = load('resources')
GB = 1024 ** 3


class ParseMemTest(unittest.TestCase):
    def test_gb(self): self.assertEqual(R.parse_mem('8G'), (8 * GB, ''))
    def test_mb(self): self.assertEqual(R.parse_mem('512M'), (512 * 1024 ** 2, ''))
    def test_fraction(self): self.assertEqual(R.parse_mem('1.5G'), (int(1.5 * GB), ''))
    def test_lowercase_unit(self): self.assertEqual(R.parse_mem('2g'), (2 * GB, ''))
    def test_kb_and_tb(self):
        self.assertEqual(R.parse_mem('4096K'), (4096 * 1024, ''))
        self.assertEqual(R.parse_mem('1T'), (1024 * GB, ''))
    def test_no_unit_means_gb(self): self.assertEqual(R.parse_mem('8'), (8 * GB, ''))
    def test_zero_and_empty(self):
        self.assertEqual(R.parse_mem('0'), (0, ''))
        self.assertEqual(R.parse_mem('0G（随便写）'), (0, ''))
        self.assertEqual(R.parse_mem(''), (0, ''))
        self.assertEqual(R.parse_mem(None), (0, ''))
    def test_no_number(self): self.assertEqual(R.parse_mem('不知道'), (0, ''))
    def test_fullwidth_basis(self):
        self.assertEqual(R.parse_mem('内存 8G（同仓库编译历史峰值 7.6G）'), (8 * GB, '同仓库编译历史峰值 7.6G'))
    def test_halfwidth_basis(self):
        self.assertEqual(R.parse_mem('内存 8G (同仓库编译历史峰值 7.6G)'), (8 * GB, '同仓库编译历史峰值 7.6G'))
    def test_mixed_brackets(self): self.assertEqual(R.parse_mem('2G（依据A)'), (2 * GB, '依据A'))
    def test_basis_stripped(self): self.assertEqual(R.parse_mem('2G（  依据  ）'), (2 * GB, '依据'))
    def test_unclosed_bracket_has_no_basis(self): self.assertEqual(R.parse_mem('3G（没闭合'), (3 * GB, ''))
    def test_basis_truncated_to_120(self):
        mem, why = R.parse_mem('2G（' + '甲' * 200 + '）')
        self.assertEqual((mem, why), (2 * GB, '甲' * 120))
    def test_first_number_wins(self): self.assertEqual(R.parse_mem('先 4G 再 16G'), (4 * GB, ''))


if __name__ == '__main__': unittest.main()
