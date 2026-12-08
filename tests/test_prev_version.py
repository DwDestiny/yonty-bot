"""测试里的“上一个发布版本”和功能边界：bases.previous_release_ref、release_before 的取法，和不再把主干当上一个版本的结构约束。

Input:  tests/bases.py 的 previous_release_ref、release_before；临时 git 仓库；tests/**/*.py 的语法树
Output: unittest 结果
Pos:    tests/ 下测测试基建本身的测试。结构约束只管“把 origin/main 当上一个版本/退回目标/老代码”的写法；
        拿 origin/main 做 diff 基准、查分支形状的用法不算。语法树看得见：git worktree add 的字面量命令、
        名字带 old/prev/rollback/previous 的作用域里的 origin/main 字面量、同一个字符串字面量里写出的
        worktree 命令。看不见的：先把 ref 存进变量再在别的作用域检出、拆开拼出来的 'origin' + '/main'。
        另有一条边界约束：名字带 compat/migration/rollback/upgrade/legacy 的测试或文件用 previous_release_ref 时，
        要在模块、类或函数里写“为什么用 previous_release_ref：…”；否则老版本只能经 release_before(具体版本) 取。
"""
import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ORIGIN_MAIN = 'origin' + '/main'
REF_HINT = '改用 tests/bases.py 的 previous_release_ref'
BAD_SCOPE_WORDS = ('old', 'prev', 'rollback', 'previous')
BOUNDARY_SCOPE_WORDS = ('compat', 'migration', 'rollback', 'upgrade', 'legacy')
JUSTIFY_PREVIOUS = '为什么用 previous_release_ref'
BOUNDARY_HINT = '改用 release_before(具体版本)；确需 previous_release_ref 时写 “为什么用 previous_release_ref：…”'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=True)


def commit(repo, msg):
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', msg)


class PreviousReleaseRef(unittest.TestCase):
    def repo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        git(repo, 'init', '-q', '-b', 'main')
        return repo

    def test_walks_back_to_the_nearest_release_tag_not_on_head(self):
        repo = self.repo()
        commit(repo, 'one'); git(repo, 'tag', 'v1.0.0')
        commit(repo, 'two'); git(repo, 'tag', 'v2.0.0')
        commit(repo, 'three')
        self.assertEqual(TB.previous_release_ref(repo), 'v2.0.0')
        git(repo, 'tag', 'v3.0.0')   # 发布当天 HEAD 自己也有 tag：上一个版本仍是再往前那个
        self.assertEqual(TB.previous_release_ref(repo), 'v2.0.0')

    def test_no_release_tag_behind_head_skips_with_a_clear_reason(self):
        repo = self.repo()
        commit(repo, 'one'); git(repo, 'tag', 'v1.0.0')
        with self.assertRaises(unittest.SkipTest) as cm:
            TB.previous_release_ref(repo)
        self.assertIn('没有不指向 HEAD 的发布 tag', str(cm.exception))


class ReleaseBefore(unittest.TestCase):
    def repo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        git(repo, 'init', '-q', '-b', 'main')
        return repo

    def test_picks_the_highest_release_strictly_before_the_feature_boundary(self):
        repo = self.repo()
        commit(repo, 'one'); git(repo, 'tag', 'v1.0.0')
        commit(repo, 'two'); git(repo, 'tag', 'v5.0.3')
        commit(repo, 'three'); git(repo, 'tag', 'v5.1.0')
        commit(repo, 'four')
        self.assertEqual(TB.release_before('5.1.0', repo), 'v5.0.3')
        self.assertEqual(TB.release_before('5.0.3', repo), 'v1.0.0')
        self.assertEqual(TB.release_before('5.1.1', repo), 'v5.1.0')

    def test_version_order_wins_over_git_distance(self):
        repo = self.repo()
        commit(repo, 'one'); git(repo, 'tag', 'v2.0.0')
        commit(repo, 'two'); git(repo, 'tag', 'v1.9.0')   # 离 HEAD 更近，但版本号低于 2.0.0
        self.assertEqual(TB.release_before('2.1.0', repo), 'v2.0.0')

    def test_no_release_before_the_boundary_skips_with_a_clear_reason(self):
        repo = self.repo()
        commit(repo, 'one'); git(repo, 'tag', 'v1.0.0')
        with self.assertRaises(unittest.SkipTest) as cm:
            TB.release_before('1.0.0', repo)
        self.assertIn('没有严格小于 v1.0.0 的发布 tag', str(cm.exception))


def docstring_ids(tree):
    """语法树里当文档字符串用的 Constant 节点 id：里面的 origin/main 是说人的话，不是代码引用。"""
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, 'body', None)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def parents_of(tree):
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def scope_names(node, parent):
    """节点所在的类和函数名（由内向外）。模块不算。"""
    out, cur = [], node
    while cur in parent:
        cur = parent[cur]
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): out.append(cur.name)
    return out


def string_lists(node, parent):
    """包住节点的列表/元组/集合，各自直接元素里的字符串字面量。"""
    cur = node
    while cur in parent:
        cur = parent[cur]
        if isinstance(cur, (ast.List, ast.Tuple, ast.Set)):
            yield [x.value for x in cur.elts if isinstance(x, ast.Constant) and isinstance(x.value, str)]


def origin_as_previous_bad(path):
    """一份测试文件里把主干当上一个版本的可报位置：[（行号，为什么）]。"""
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    parent, docs, bad = parents_of(tree), docstring_ids(tree), []
    for node in ast.walk(tree):
        if id(node) in docs or not isinstance(node, ast.Constant) or not isinstance(node.value, str) or ORIGIN_MAIN not in node.value:
            continue
        why = []
        if 'worktree' in node.value:
            why.append('字符串里的 worktree 命令拿它当检出目标')
        if node.value == ORIGIN_MAIN:
            if any(any(w in name.lower() for w in BAD_SCOPE_WORDS) for name in scope_names(node, parent)):
                why.append('它出现在名字带 old/prev/rollback/previous 的作用域里')
            if any('worktree' in vals and 'add' in vals for vals in string_lists(node, parent)):
                why.append('git worktree add 拿它当检出目标')
        bad += [(node.lineno, w) for w in why]
    return bad


def previous_release_call(node):
    """这个语法节点是不是在调 previous_release_ref（TB.previous_release_ref、bases.previous_release_ref、直接导入都算）。"""
    f = node.func if isinstance(node, ast.Call) else None
    return bool(f) and (isinstance(f, ast.Attribute) and f.attr == 'previous_release_ref' or isinstance(f, ast.Name) and f.id == 'previous_release_ref')


def boundary_scope(path, node, parent):
    """节点是不是在兼容/迁移/退回类测试里：文件名、类名、函数名带这些词就算。"""
    names = [path.stem] + scope_names(node, parent)
    return any(any(w in name.lower() for w in BOUNDARY_SCOPE_WORDS) for name in names)


def previous_release_justified(text, tree, node, parent):
    """模块、类或函数里有没有写明“为什么用 previous_release_ref”。类文档字符串管类里的每个方法；函数体里的注释也算。"""
    chunks = []
    doc = ast.get_docstring(tree, clean=False)
    if doc: chunks.append(doc)
    cur = node
    while cur in parent:
        cur = parent[cur]
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            seg = ast.get_source_segment(text, cur)
            if seg: chunks.append(seg)
    return any(JUSTIFY_PREVIOUS in x for x in chunks)


def previous_in_boundary_bad(path):
    """一份测试文件里，兼容/迁移/退回测试不经功能边界取老版本的可报位置：[（行号，为什么）]。"""
    text = path.read_text(encoding='utf-8')
    tree = ast.parse(text, filename=str(path))
    parent, bad = parents_of(tree), []
    for node in ast.walk(tree):
        if not previous_release_call(node) or not boundary_scope(path, node, parent): continue
        if previous_release_justified(text, tree, node, parent): continue
        bad.append((node.lineno, '兼容/迁移/退回测试用 previous_release_ref 取老版本，又没写为什么'))
    return bad


class OriginMainNotPreviousStructure(unittest.TestCase):
    def scan(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'test_sample.py'
        path.write_text(text, encoding='utf-8')
        return origin_as_previous_bad(path)

    def test_scanner_catches_the_two_found_previous_version_forms(self):
        text = (
            'def old_version():\n'
            '    ref = next((r for r in ("%s", "main") if r), None)\n'
            'def checkout(wt):\n'
            '    subprocess.run(["git", "worktree", "add", wt, "%s"])\n'
        ) % (ORIGIN_MAIN, ORIGIN_MAIN)
        bad = self.scan(text)
        self.assertEqual(len(bad), 2, bad)
        self.assertTrue(any('old/prev/rollback/previous' in why for _, why in bad), bad)
        self.assertTrue(any('git worktree add' in why for _, why in bad), bad)

    def test_origin_main_as_a_diff_base_is_not_a_previous_version_use(self):
        text = 'def test_prompt(self):\n    first_prompt(t, "%s")\n' % ORIGIN_MAIN
        self.assertEqual(self.scan(text), [])

    def test_tests_do_not_use_origin_main_as_the_previous_version(self):
        bad = []
        for path in (p for p in TB.repo_files('tests') if p.name.startswith('test_') and p.suffix == '.py'):
            rel = path.relative_to(ROOT)
            bad += [f'{rel}:{line} {why}；{REF_HINT}' for line, why in origin_as_previous_bad(path)]
        self.assertEqual(bad, [])


class PreviousRefBoundaryStructure(unittest.TestCase):
    def scan(self, text, name='test_sample.py'):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / name
        path.write_text(text, encoding='utf-8')
        return previous_in_boundary_bad(path)

    def test_scanner_rejects_unexplained_previous_release_ref_in_boundary_tests(self):
        text = (
            'class RollbackReads:\n'
            '    def test_x(self):\n'
            '        ref = TB.previous_release_ref(repo)\n'
        )
        bad = self.scan(text)
        self.assertEqual(len(bad), 1, bad)
        self.assertIn('没写为什么', bad[0][1])

    def test_scanner_rejects_unexplained_previous_release_ref_in_a_compat_file(self):
        text = 'def test_x():\n    ref = TB.previous_release_ref(repo)\n'
        bad = self.scan(text, name='test_acc_member_names_compat.py')
        self.assertEqual(len(bad), 1, bad)

    def test_scanner_ignores_previous_release_ref_outside_boundary_tests(self):
        text = (
            'class PreviousReleaseRef:\n'
            '    def test_x(self):\n'
            '        ref = TB.previous_release_ref(repo)\n'
        )
        self.assertEqual(self.scan(text), [])

    def test_scanner_accepts_release_before_with_a_specific_version(self):
        text = (
            'class RollbackReads:\n'
            '    def test_x(self):\n'
            "        ref = TB.release_before('5.1.0', repo)\n"
        )
        self.assertEqual(self.scan(text), [])

    def test_scanner_accepts_previous_release_ref_with_a_reason_in_the_class(self):
        text = (
            'class MigrationTest:\n'
            '    """为什么用 previous_release_ref：这条测的就是相对当前 HEAD 的上一个发布。"""\n'
            '    def test_x(self):\n'
            '        ref = TB.previous_release_ref(repo)\n'
        )
        self.assertEqual(self.scan(text), [])

    def test_scanner_accepts_previous_release_ref_with_a_reason_in_the_function(self):
        text = (
            'def test_rollback_x():\n'
            '    # 为什么用 previous_release_ref：这条要相对当前 HEAD 的上一个发布，不是功能边界\n'
            '    ref = TB.previous_release_ref(repo)\n'
        )
        self.assertEqual(self.scan(text), [])

    def test_compat_migration_rollback_tests_pin_feature_boundaries(self):
        bad = []
        for path in (p for p in TB.repo_files('tests') if p.name.startswith('test_') and p.suffix == '.py'):
            rel = path.relative_to(ROOT)
            bad += [f'{rel}:{line} {why}；{BOUNDARY_HINT}' for line, why in previous_in_boundary_bad(path)]
        self.assertEqual(bad, [])


if __name__ == '__main__':
    unittest.main()
