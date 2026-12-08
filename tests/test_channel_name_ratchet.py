"""渠道名字面量棘轮：app/channels/ 之外的 "feishu" / "wecom" 只许减。

Input:  app/ 下 Python 源码的语法树（git 文件清单）
Output: unittest 结果
Pos:    P3 渠道层迁移期的静态棘轮，不是行为测试。按字面量逐个计数：判断＝字面量出现在比较、成员判断、条件或正则匹配里（含 wx: 会话键前缀）；写死＝其余把渠道名当值用

用法：
    python3 -m unittest tests.test_channel_name_ratchet
"""
import ast
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import app_python_sources  # noqa: E402

CHANNEL_NAMES = {'feishu', 'wecom'}
JUDGMENT_BASELINE = 51
HARD_CODED_BASELINE = 82


def scan_source(text):
    """一份源码的 (判断字面量数, 写字面量数)。同一个字面量出现几次算几次，不按行、不按写法合并。"""
    tree = ast.parse(text)
    parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}

    condition_constants = set()
    for node in ast.walk(tree):
        tests = []
        if isinstance(node, (ast.If, ast.While, ast.IfExp)): tests = [node.test]
        elif isinstance(node, ast.comprehension): tests = list(node.ifs)
        for test in tests:
            for x in ast.walk(test):
                if isinstance(x, ast.Constant): condition_constants.add(id(x))

    def ancestors(node):
        while id(node) in parents:
            node = parents[id(node)]
            yield node

    def in_compare(node):
        return any(isinstance(x, ast.Compare) for x in ancestors(node))

    def in_startswith(node):
        return any(isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == 'startswith' and node in x.args
                   for x in ancestors(node))

    def regex_use(node):
        for x in ancestors(node):
            if not isinstance(x, ast.Call): continue
            f = x.func
            if (isinstance(f, ast.Attribute) and f.attr in ('match', 'search', 'fullmatch', 'compile')
                    and x.args and x.args[0] is node):
                return True
        return False

    def target(node):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str): return False
        v = node.value
        if v in CHANNEL_NAMES or v.startswith('wx:'): return True
        return ('feishu' in v or 'wecom' in v) and regex_use(node)

    judgment = hard = 0
    for node in ast.walk(tree):
        if not target(node): continue
        if id(node) in condition_constants or in_compare(node) or in_startswith(node) or regex_use(node): judgment += 1
        else: hard += 1
    return judgment, hard


def scan_app():
    """app/ 现在的总数和分文件数；app/channels/ 是渠道名的合法集中地，不扫。"""
    total_j = total_h = 0
    rows = {}
    for p in app_python_sources():
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith('app/channels/'): continue
        j, h = scan_source(p.read_text(encoding='utf-8'))
        total_j += j; total_h += h
        if j or h: rows[rel] = (j, h)
    return (total_j, total_h), rows


class ChannelNameRatchet(unittest.TestCase):
    def test_counts_match_baseline_and_never_grow(self):
        (j, h), rows = scan_app()
        detail = '\n'.join(f'  {rel}: 判断 {a}，写死 {b}' for rel, (a, b) in sorted(rows.items()))
        self.assertEqual((JUDGMENT_BASELINE, HARD_CODED_BASELINE), (j, h),
                         f'渠道名字面量基线对不上：基线 判断 {JUDGMENT_BASELINE}、写死 {HARD_CODED_BASELINE}；现在 判断 {j}、写死 {h}。\n'
                         '变多不许合入：新代码问 channels/Caps，不按渠道名分支。\n'
                         '变少是好事：把本文件的两个基线改成新实数并一起提交。\n分文件：\n' + detail)

    def test_scanner_counts_contract_shapes(self):
        src = '''\nif ev.get("channel") == "wecom": pass\nif key.startswith("wx:"): pass\nx = {"channel": "feishu", "alt": "wecom"}\ny = ev.get("channel", "feishu") == "feishu"\n'''
        self.assertEqual((4, 2), scan_source(src))

    def test_scanner_counts_each_literal_not_each_line(self):
        src = 'x = ["feishu", "wecom"]\ny = "feishu"\nif c == "feishu": z = "wecom"\n'
        self.assertEqual((1, 4), scan_source(src))

    def test_scanner_counts_comparison_bypass_shapes(self):
        cases = [
            'if ch in ("feishu", "wecom"): pass\n',
            'if ch in {"feishu", "wecom"}: pass\n',
            'if ch not in ["feishu"]: pass\n',
            'if ch == "feishu".upper(): pass\n',
            'if ch == str("wecom"): pass\n',
            'import re\nif re.match(r"^(feishu|wecom)$", ch): pass\n',
            'if key[:3] == "wx:": pass\n',
            'if "wx:" in key: pass\n',
        ]
        for src in cases:
            with self.subTest(src=src):
                j, h = scan_source(src)
                self.assertGreater(j, 0, f'这种渠道名判断没数到：{src}')
                self.assertEqual(0, h)


if __name__ == '__main__':
    unittest.main()
