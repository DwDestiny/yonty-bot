"""中文字面量存量的静态闸门：只许减，不许增。

Input:  app/**/*.py、tests/i18n_baseline.json
Output: unittest 结果；--update 重写基线
Pos:    i18n 迁移期的 ratchet，不是行为测试。AST 只数字符串字面量：docstring 不算，注释不在 AST 里；app/i18n.py 自己不算，
        名字叫 LEGACY_ALIASES / PROTOCOL_ALIASES / TOKEN_ALIASES（可带大写前缀）的明确别名表不算。

用法：
    python3 -m unittest tests.test_i18n_static   # 正常检查（或 python3 tests/test_i18n_static.py）
    python3 tests/test_i18n_static.py --update   # 这次改动确实减少了中文字面量后，更新基线并一起提交
"""
import ast
import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / 'tests' / 'i18n_baseline.json'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402
CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
ALIAS_TABLE = re.compile(r'^(?:[A-Z0-9]+_)*(?:LEGACY|PROTOCOL|TOKEN)_ALIASES$')


def _docstring_constants(tree):
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, 'body', None)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def _target_names(node):
    if isinstance(node, ast.Name): yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for x in node.elts: yield from _target_names(x)
    elif isinstance(node, ast.Starred): yield from _target_names(node.value)


def _alias_table_constants(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign): targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign): targets, value = [node.target], node.value
        else: continue
        if value is not None and any(ALIAS_TABLE.fullmatch(name) for t in targets for name in _target_names(t)):
            out.update(id(x) for x in ast.walk(value) if isinstance(x, ast.Constant))
    return out


def count_source(text, filename='<memory>'):
    """一份 Python 源码里非 docstring 的中文字符串字面量片数。f-string 的中文片段按 AST 里的 Constant 计，和调研口径一致。"""
    tree = ast.parse(text, filename=filename)
    skip = _docstring_constants(tree) | _alias_table_constants(tree)
    return sum(1 for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip and CJK.search(node.value))


def scan_all():
    """app/**/*.py 的当前计数。app/i18n.py 是词表本身，不算存量；没有中文的文件不写进结果，等价于基线 0。"""
    rows = {}
    for p in (x for x in repo_files('app') if x.suffix == '.py'):
        rel = p.relative_to(ROOT).as_posix()
        if rel == 'app/i18n.py': continue
        n = count_source(p.read_text(encoding='utf-8'), str(p))
        if n: rows[rel] = n
    return rows


def load_baseline():
    with open(BASELINE, encoding='utf-8') as f: rows = json.load(f)
    if not isinstance(rows, dict) or not all(isinstance(k, str) and isinstance(v, int) and v >= 0 for k, v in rows.items()):
        raise ValueError(f'{BASELINE} 要写成 {{文件: 数量}}')
    return rows


def compare(current, baseline):
    rows = []
    for path in sorted(set(current) | set(baseline)):
        now, old = current.get(path, 0), baseline.get(path, 0)
        if now != old: rows.append((path, now, old))
    return rows


def failure_text(rows):
    lines = ['中文字面量基线对不上：']
    for path, now, old in rows[:30]:
        lines.append(f'  - {path}: 现在 {now}，基线 {old}（{"增加" if now > old else "减少"} {abs(now - old)}）')
    if len(rows) > 30: lines.append(f'  … 还有 {len(rows) - 30} 个文件')
    lines += ['', '怎么办：',
              '  1. 新增或迁移人可见文案时，不要直接写中文字符串：放进 app/i18n.py 的 TEXT，用 tr() 取；协议词放进 PROTOCOL_ALIASES 或 *_LEGACY_ALIASES。',
              '  2. 如果这次改动确实减少了中文字面量，运行 python3 tests/test_i18n_static.py --update，把 tests/i18n_baseline.json 一起提交。',
              '  3. 不允许把基线调大；变多说明还有文案没进词表。']
    return '\n'.join(lines)


class StaticBaselineTest(unittest.TestCase):
    def test_counts_match_committed_baseline(self):
        rows = compare(scan_all(), load_baseline())
        if rows: self.fail(failure_text(rows))

    def test_scanner_excludes_docstrings_comments_and_alias_tables(self):
        src = '''"""模块 docstring 中文。"""
# 注释里的中文不在 AST 里
LEGACY_ALIASES = {"遗留": "中文"}
TEAM_LEGACY_ALIASES = {"旧词": "中文"}

def f():
    """函数 docstring 中文。"""
    x = "正文中文"
    return x
'''
        self.assertEqual(count_source(src), 1)

    def test_scanner_counts_fstring_chinese_pieces(self):
        self.assertEqual(count_source('x = f"前缀{name}中文"\n'), 2)


def update_baseline():
    rows = scan_all()
    BASELINE.write_text(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(f'已更新 {BASELINE}：{sum(rows.values())} 片，分布在 {len(rows)} 个文件')


if __name__ == '__main__':
    if sys.argv[1:] == ['--update']:
        update_baseline()
    else:
        unittest.main()
