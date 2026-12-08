"""仓库扫描只走 git 文件清单的结构棘轮：tests/ 不许从仓库根直接遍历文件系统。

Input:  tests/**/*.py 的语法树、本文件里的豁免登记
Output: unittest 结果
Pos:    tests/ 下的静态棘轮。扫仓库内容一律用 tests/bases.py 的 repo_files；本文件只管 os.walk、rglob、glob、iterdir、os.listdir
"""
import ast
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

METHODS = ('rglob', 'glob', 'iterdir')
ROOT_NAMES = {'ROOT', 'APP', 'TEMPLATES'}
REGISTERED_COUNT = 4
# 豁免登记：(文件, 遍历写法) → 为什么不是仓库根扫描。只许减；真仓库分支都必须先走 repo_files。
REGISTERED = {
    ('tests/test_member_names.py', "root / 'app'.rglob"): 'scan/ref_scan/direct_writes 的合成夹具不是 git 仓库；root 是真仓库时走 TB.repo_files',
    ('tests/test_repo_docs.py', "root / 'app'.rglob"): 'app_module_files 的合成夹具不是 git 仓库；root 是真仓库时走 git_repo_files',
    ('tests/test_repo_docs.py', 'os.walk(root)'): 'repo_files 的合成夹具不是 git 仓库；root 是真仓库时走 git_repo_files',
    ('tests/test_rules_layers.py', 'root.glob'): 'app_top_py 的合成夹具不是 git 仓库；root 为空（真仓库）时走 repo_files',
}


def has_root_name(node):
    return any(isinstance(x, ast.Name) and x.id in ROOT_NAMES for x in ast.walk(node))


def target_is_root(node):
    return isinstance(node, ast.Name) and node.id == 'root'


def bindings(scope):
    """这个作用域自己给 root 的绑定：仓库根、非仓库临时目录，或没绑定（参数/外层）。"""
    out = []

    def visit(node):
        for ch in ast.iter_child_nodes(node):
            if ch is not scope and isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(ch, (ast.Assign, ast.AnnAssign)):
                value = ch.value
                targets = ch.targets if isinstance(ch, ast.Assign) else [ch.target]
                if value is not None and any(target_is_root(t) for t in targets):
                    out.append(value)
            elif isinstance(ch, (ast.For, ast.AsyncFor)) and target_is_root(ch.target):
                out.append(ch.iter)
            visit(ch)
    visit(scope)
    return out


def scan_text(text, rel='<memory>'):
    """一份测试源码里从仓库根（或看不出是不是仓库根的 root）直接遍历文件系统的写法。"""
    tree = ast.parse(text)
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}

    def scope_of(node):
        while node in parent:
            node = parent[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Module)): return node
        return tree

    def root_status(scope):
        rows = bindings(scope)
        if rows and all(not has_root_name(x) for x in rows): return 'local'
        if any(has_root_name(x) for x in rows): return 'repo'
        return 'unknown'

    def rooted(expr, scope):
        if has_root_name(expr): return True
        if not any(isinstance(x, ast.Name) and x.id == 'root' for x in ast.walk(expr)): return False
        return root_status(scope) != 'local'

    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call): continue
        fn, expr, label = node.func, None, ''
        if isinstance(fn, ast.Attribute) and fn.attr in METHODS:
            expr, label = fn.value, ast.unparse(fn.value) + '.' + fn.attr
        elif isinstance(fn, ast.Attribute) and fn.attr in ('walk', 'listdir') and isinstance(fn.value, ast.Name) and fn.value.id == 'os' and node.args:
            expr, label = node.args[0], 'os.' + fn.attr + '(' + ast.unparse(node.args[0]) + ')'
        if expr is not None and rooted(expr, scope_of(node)): hits.append((rel, label, node.lineno))
    return hits


def scan_tests():
    out = []
    for path in (p for p in repo_files('tests') if p.suffix == '.py'):
        rel = path.relative_to(ROOT).as_posix()
        out += scan_text(path.read_text(encoding='utf-8'), rel)
    return out


class RepoFileScanRatchet(unittest.TestCase):
    def test_tests_do_not_scan_the_repo_by_walking_the_filesystem(self):
        found = scan_tests()
        by_key = {}
        for rel, label, line in found: by_key.setdefault((rel, label), []).append(line)
        extra = sorted(set(by_key) - set(REGISTERED))
        missing = sorted(set(REGISTERED) - set(by_key))
        problems = []
        if extra:
            problems.append('tests/ 里有从仓库根直接遍历文件系统的写法。改用 tests/bases.py 的 repo_files（git ls-files）：'
                            + '；'.join(f'{rel}:{by_key[(rel, label)][0]} {label}' for rel, label in extra))
        if missing:
            problems.append('豁免登记里有没有了的位置，删掉登记（只许减）：' + '；'.join(f'{rel} {label}' for rel, label in missing))
        self.assertLessEqual(len(REGISTERED), REGISTERED_COUNT, '豁免登记只许减，不许加')
        self.assertEqual([], problems, '\n'.join(problems))

    def test_scanner_distinguishes_repo_roots_from_local_fixture_roots(self):
        src = '''\ndef fixture():\n    root = self.e.inst / "state"\n    return sorted(root.rglob("*"))\ndef synthetic(root):\n    return sorted((root / "app").rglob("*.py"))\ndef direct():\n    return sorted((ROOT / "app").glob("*.py"))\n'''
        hits = scan_text(src)
        self.assertEqual([(x[1], x[2]) for x in hits], [("root / 'app'.rglob", 6), ("ROOT / 'app'.glob", 8)])


if __name__ == '__main__':
    unittest.main()
