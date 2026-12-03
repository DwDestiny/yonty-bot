"""fsio.bump：只增不减的编号，计数文件没了或写坏时不回退（#49）。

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


F = load('fsio')


class BumpTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.p = os.path.join(d.name, 'count.json')

    def test_increments(self):
        self.assertEqual([F.bump(self.p, 'a') for _ in range(3)], [1, 2, 3])

    def test_seen_larger_wins(self):
        F.bump(self.p, 'a')
        self.assertEqual(F.bump(self.p, 'a', seen=[10, 4]), 11)
        self.assertEqual(F.bump(self.p, 'a'), 12)

    def test_seen_smaller_ignored(self):
        for _ in range(5): F.bump(self.p, 'a')
        self.assertEqual(F.bump(self.p, 'a', seen=[2]), 6)

    def test_file_deleted_continues_from_seen(self):
        for _ in range(3): F.bump(self.p, 'a')
        os.unlink(self.p)
        self.assertEqual(F.bump(self.p, 'a', seen=[3]), 4)

    def test_file_deleted_no_seen_restarts(self):
        F.bump(self.p, 'a'); os.unlink(self.p)
        self.assertEqual(F.bump(self.p, 'a'), 1)

    def test_not_json(self):
        Path(self.p).write_text('{坏了', encoding='utf-8')
        self.assertEqual(F.bump(self.p, 'a', seen=[7]), 8)
        self.assertEqual(F.bump(self.p, 'a'), 9)

    def test_not_object(self):
        for raw in ('[1, 2]', '5', 'null', '"x"'):
            Path(self.p).write_text(raw, encoding='utf-8')
            self.assertEqual(F.bump(self.p, 'a', seen=[20]), 21, raw)

    def test_bad_value_for_key(self):
        Path(self.p).write_text('{"a": "abc", "b": 4}', encoding='utf-8')
        self.assertEqual(F.bump(self.p, 'a', seen=[2]), 3)

    def test_bad_value_keeps_other_keys(self):
        # 已知问题：一个键的值写坏时 int() 抛 ValueError，整个文件当坏文件，别的键的计数被清零（这里得 1，应为 5），编号会回退
        Path(self.p).write_text('{"a": "abc", "b": 4}', encoding='utf-8')
        F.bump(self.p, 'a')
        self.assertEqual(F.bump(self.p, 'b'), 5)

    def test_keys_independent(self):
        self.assertEqual([F.bump(self.p, 'a'), F.bump(self.p, 'a'), F.bump(self.p, 'b'), F.bump(self.p, 'a'), F.bump(self.p, 'b')], [1, 2, 1, 3, 2])

    def test_persisted_before_return(self):
        F.bump(self.p, 'a', seen=[41])
        import json
        self.assertEqual(json.loads(Path(self.p).read_text(encoding='utf-8')), {'a': 42})


if __name__ == '__main__': unittest.main()
