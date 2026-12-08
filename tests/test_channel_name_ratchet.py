"""渠道名字面量棘轮：app/channels/ 之外的 "feishu" / "wecom" 只许减。

Input:  app/ 下 Python 源码的语法树（git 文件清单）
Output: unittest 结果
Pos:    P3 渠道层迁移期的静态棘轮，不是行为测试。判断＝和渠道名比较、或按 wx: 会话键前缀分支；写死＝比较之外把渠道名当值用，同一行几个字面量算一处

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
JUDGMENT_BASELINE = 43
HARD_CODED_BASELINE = 64


def scan_source(text):
    """一份源码的 (判断处数, 写死处数)。写死按行去重：同一行写两个渠道名也是一处写法。"""
    tree = ast.parse(text)
    parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}

    def inside_compare(node):
        while id(node) in parents:
            node = parents[id(node)]
            if isinstance(node, ast.Compare): return True
        return False

    judgment = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            parts = [node.left] + node.comparators
            if any(isinstance(x, ast.Constant) and x.value in CHANNEL_NAMES for x in parts): judgment += 1
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'startswith':
            if any(isinstance(x, ast.Constant) and x.value == 'wx:' for x in node.args): judgment += 1

    hard_lines = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in CHANNEL_NAMES and not inside_compare(node):
            hard_lines.add(node.lineno)
    return judgment, len(hard_lines)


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
        self.assertEqual((3, 1), scan_source(src))

    def test_scanner_counts_each_hard_coded_line_once(self):
        src = 'x = ["feishu", "wecom"]\ny = "feishu"\nif c == "feishu": z = "wecom"\n'
        self.assertEqual((1, 3), scan_source(src))


if __name__ == '__main__':
    unittest.main()
