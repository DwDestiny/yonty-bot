"""代码平台名字面量棘轮：app/platforms/ 之外的 GitHub / Codeup 耦合只许减。

Input:  app/ 下 Python 源码的语法树（git 文件清单）
Output: unittest 结果
Pos:    P2 代码平台迁移期的静态棘轮，不是行为测试。基线分文件、分两类：host 字面量（含正则里的转义写法）
        和 kind 比较里出现的 "github" / "codeup" 各算一次；docstring 不算。
        MR-C2 已把 app/tasks_finish.py 的 host 字面量降到 0（基线里不再列它，再出现就是变多）；MR-C3 的目标是把 app/webhook.py 的 kind 比较降到 0。
        其余文件的存量也只能减：少了就把对应文件的基线改成新实数，多了不许合入。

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
HOST_LITERAL_BASELINE = {
    'app/review.py': 1,
    'app/tasks_cloud.py': 3,
    'app/tasks_finish.py': 1,   # MR-C2 归零
}
NAME_COMPARISON_BASELINE = {
    'app/bridge_routing.py': 1,
    'app/members.py': 1,
    'app/webhook.py': 1,        # MR-C3 归零
}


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


def compare_baseline(rows):
    """分文件数和各文件基线的差异。返回 (文件, host 现值, host 基线, kind 比较现值, kind 比较基线)。"""
    out = []
    for rel in sorted(set(rows) | set(HOST_LITERAL_BASELINE) | set(NAME_COMPARISON_BASELINE)):
        now_h, now_c = rows.get(rel, (0, 0))
        base_h, base_c = HOST_LITERAL_BASELINE.get(rel, 0), NAME_COMPARISON_BASELINE.get(rel, 0)
        if (now_h, now_c) != (base_h, base_c): out.append((rel, now_h, base_h, now_c, base_c))
    return out


def baseline_failure(problems):
    lines = ['代码平台名字面量基线对不上（分文件、分两类）：']
    for rel, now_h, base_h, now_c, base_c in problems:
        parts = []
        if now_h != base_h: parts.append(f'host 字面量现在 {now_h}，基线 {base_h}（{"增加" if now_h > base_h else "减少"} {abs(now_h - base_h)}）')
        if now_c != base_c: parts.append(f'kind 比较现在 {now_c}，基线 {base_c}（{"增加" if now_c > base_c else "减少"} {abs(now_c - base_c)}）')
        lines.append(f'  - {rel}: ' + '；'.join(parts))
    lines += ['', '怎么办：',
              '  1. 变多不许合入：新代码问 platforms/Caps，不按平台名分支。',
              '  2. 变少是好事：把本文件对应文件、对应类别的基线改成新实数并一起提交。',
              '  3. 迁移目标：MR-C2 已把 app/tasks_finish.py 的 host 字面量降到 0；MR-C3 把 app/webhook.py 的 kind 比较降到 0。']
    return '\n'.join(lines)


class PlatformNameRatchet(unittest.TestCase):
    def test_counts_match_baseline_and_never_grow(self):
        _totals, rows = scan_app()
        problems = compare_baseline(rows)
        if problems: self.fail(baseline_failure(problems))

    def test_baseline_comparison_is_per_file_and_per_kind(self):
        rows = {'app/tasks_cloud.py': (2, 0), 'app/new.py': (0, 1)}
        problems = compare_baseline(rows)
        by_file = {rel: (now_h, base_h, now_c, base_c) for rel, now_h, base_h, now_c, base_c in problems}
        self.assertEqual(by_file['app/tasks_cloud.py'], (2, 3, 0, 0))
        self.assertEqual(by_file['app/new.py'], (0, 0, 1, 0))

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
