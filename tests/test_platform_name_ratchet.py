"""代码平台名字面量棘轮：app/platforms/ 之外的 GitHub / Codeup 耦合只许减。

Input:  app/ 下 Python 源码的语法树（git 文件清单）
Output: unittest 结果
Pos:    P2 代码平台迁移期的静态棘轮，不是行为测试。按字面量大小写不敏感计数：host 字面量（含正则里的转义写法）
        和 "github" / "codeup" 出现在比较里各算一次；docstring 不算

用法：
    python3 -m unittest tests.test_platform_name_ratchet
"""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import app_python_sources  # noqa: E402

HOSTS = ('github.com', 'codeup.aliyun.com')
NAMES = ('github', 'codeup')
HOST_LITERAL_BASELINE = 7
NAME_COMPARISON_BASELINE = 3


def _docstring_constants(tree):
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, 'body', None)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def host_literals(value):
    """一个字符串里的平台 host 字面量次数。直接写法和正则里的转义写法都算；api.github.com 是子域名，不算仓库平台 host。"""
    low = value.lower()
    total = 0
    for host in HOSTS:
        direct = re.escape(host)
        escaped = re.escape(host.replace('.', r'\.'))
        total += len(re.findall(r'(?<![a-z0-9.-])' + direct, low))
        total += len(re.findall(r'(?<![a-z0-9.-])' + escaped, low))
    return total


def scan_source(text):
    """一份源码的 (host 字面量数, 平台名比较数)。同一个字面量出现几次算几次。"""
    tree = ast.parse(text)
    skip = _docstring_constants(tree)
    parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}

    def in_compare(node):
        while id(node) in parents:
            node = parents[id(node)]
            if isinstance(node, ast.Compare): return True
        return False

    host = comparison = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or id(node) in skip: continue
        host += host_literals(node.value)
        if node.value.lower() in NAMES and in_compare(node): comparison += 1
    return host, comparison


def scan_app():
    """app/ 现在的总数和分文件数；app/platforms/ 是平台名的合法集中地，不扫。"""
    total_h = total_c = 0
    rows = {}
    for p in app_python_sources():
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith('app/platforms/'): continue
        h, c = scan_source(p.read_text(encoding='utf-8'))
        total_h += h; total_c += c
        if h or c: rows[rel] = (h, c)
    return (total_h, total_c), rows


class PlatformNameRatchet(unittest.TestCase):
    def test_counts_match_baseline_and_never_grow(self):
        (h, c), rows = scan_app()
        detail = '\n'.join(f'  {rel}: host {a}，比较 {b}' for rel, (a, b) in sorted(rows.items()))
        self.assertEqual((HOST_LITERAL_BASELINE, NAME_COMPARISON_BASELINE), (h, c),
                         f'代码平台名字面量基线对不上：基线 host {HOST_LITERAL_BASELINE}、比较 {NAME_COMPARISON_BASELINE}；现在 host {h}、比较 {c}。\n'
                         '变多不许合入：新代码问 platforms/Caps，不按平台名分支。\n'
                         '变少是好事：把本文件的两个基线改成新实数并一起提交。\n分文件：\n' + detail)

    def test_scanner_counts_host_literals_case_insensitively(self):
        src = '''\nif host == "GitHub.com": pass\nx = "https://GITHUB.COM/a/b"\ny = r"(?:https://|git@)github\\.com[/:]"\nz = "codeup.aliyun.com"\n'''
        self.assertEqual((4, 0), scan_source(src))

    def test_scanner_counts_platform_names_only_in_comparisons(self):
        src = '''\nx = "github"\ny = ["codeup"]\nif kind == "GitHub": pass\nif kind != 'codeup': pass\nif kind in ("hmac", "github"): pass\n'''
        self.assertEqual((0, 3), scan_source(src))

    def test_scanner_ignores_docstrings_and_subdomains(self):
        src = '''\n"""模块里写 github.com 和 codeup.aliyun.com 的说明。"""\nx = "https://api.github.com/repos/cli/cli"\n'''
        self.assertEqual((0, 0), scan_source(src))


if __name__ == '__main__':
    unittest.main()
