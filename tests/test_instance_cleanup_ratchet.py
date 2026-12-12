"""测试实例目录删除写法棘轮：实例收尾只经 bases.finish_instance_threads / TemporaryDirectory 的 cleanup；测试 scenario 里手工 rmtree 实例目录的存量逐处登记，条数只许减。

Input:  tests/ 下 Python 源码（AST 扫描，不执行）
Output: unittest 结果
Pos:    N8 的拦法：新测试不能再绕开唯一收尾入口自己删实例目录
"""
import ast, collections, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTERED_COUNT = 13
REGISTERED = collections.Counter({
    ('tests/test_accept_flow.py', "self.e.inst / 'state' / 'devices'"): 2,
    ('tests/test_scaffold_install.py', 'self.inst'): 1,
    ('tests/test_scaffold_install.py', "self.inst / 'state'"): 1,
    ('tests/test_scaffold_install.py', "self.inst / 'node_modules'"): 1,
    ('tests/test_setup_wizard.py', 'self.inst'): 5,
    ('tests/test_setup_wizard.py', 'self.inst / "_tmp"'): 1,
    ('tests/test_setup_wizard.py', 'self.inst / "releases"'): 1,
    ('tests/test_setup_wizard.py', 'old_dir := next(p for p in (self.inst / "releases").iterdir() if p.is_dir() and not p.is_symlink())'): 1,
})


STATE_WRITE_THREADS = (
    ('app/tasks.py', 'threading.Thread(target=go, daemon=True).start(); return True'),
    ('app/tasks_run.py', 'threading.Thread(target=tk.watch_turn,'),
    ('app/bridge_watch.py', 'br.threading.Thread(target=go, daemon=True).start()'),
    ('app/bridge_watch.py', 'br.threading.Thread(target=tasks.compact_task,'),
    ('app/bridge_watch.py', 'th = br.threading.Thread(target=fn, daemon=True); th.start(); return th'),
    ('app/bridge_watch.py', 'slow=lambda fn: br.threading.Thread(target=fn, daemon=True).start()'),
    ('app/bridge_turns.py', 'br.threading.Thread(target=scan, daemon=True).start()'),
)


def _compact(text, node):
    return ' '.join(((ast.get_source_segment(text, node) or '').strip()).split())


def _target_names(node):
    if isinstance(node, ast.Name): yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for x in node.elts: yield from _target_names(x)
    elif isinstance(node, ast.Starred): yield from _target_names(node.value)


def _is_delete_fn(node, aliases):
    """认 rmtree/rmdir 函数值：shutil.rmtree、先赋别名、getattr(shutil, "rmtree")。"""
    if isinstance(node, ast.Name): return node.id in aliases or node.id in ('rmtree', 'rmdir')
    if isinstance(node, ast.Attribute): return node.attr in ('rmtree', 'rmdir')
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr' and len(node.args) >= 2:
        return isinstance(node.args[1], ast.Constant) and node.args[1].value in ('rmtree', 'rmdir')
    return False


def rmtree_hits_text(text):
    """按数据流认“实例目录或子目录被删”：别名、变量换名、属性链、Path 方法、os.walk 手工删、getattr 都算。"""
    tree = ast.parse(text)
    out = []

    def scope_nodes(root):
        """同一个变量作用域里的节点；遇到嵌套函数/类不钻进去（它们另算）。"""
        nested = []
        def walk(n):
            for ch in ast.iter_child_nodes(n):
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    nested.append(ch); continue
                yield ch
                yield from walk(ch)
        return list(walk(root)), nested

    def is_inst(node, env):
        if node is None: return False
        if isinstance(node, ast.Name): return bool(env.get(node.id))
        if isinstance(node, ast.Attribute):
            return node.attr == 'inst' or is_inst(node.value, env)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == 'getattr' and len(node.args) >= 2:
                if isinstance(node.args[1], ast.Constant) and node.args[1].value == 'inst': return True
            return is_inst(node.func, env) or any(is_inst(a, env) for a in node.args) or any(is_inst(k.value, env) for k in node.keywords)
        if isinstance(node, ast.BinOp): return is_inst(node.left, env) or is_inst(node.right, env)
        if isinstance(node, ast.NamedExpr): return is_inst(node.value, env)
        if isinstance(node, ast.IfExp): return is_inst(node.body, env) or is_inst(node.orelse, env)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)): return any(is_inst(x, env) for x in node.elts)
        if isinstance(node, ast.Subscript): return is_inst(node.value, env)
        if isinstance(node, ast.GeneratorExp):
            return is_inst(node.elt, env) or any(is_inst(g.iter, env) for g in node.generators)
        return False

    def analyse(root, inherited_env=None, inherited_aliases=None):
        nodes, nested = scope_nodes(root)
        env, aliases = dict(inherited_env or {}), dict(inherited_aliases or {})
        if isinstance(root, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for a in list(root.args.posonlyargs) + list(root.args.args) + list(root.args.kwonlyargs):
                env.pop(a.arg, None)
            if root.args.vararg: env.pop(root.args.vararg.arg, None)
            if root.args.kwarg: env.pop(root.args.kwarg.arg, None)

        for _ in range(10):
            changed = False
            for n in nodes:
                if isinstance(n, ast.Assign):
                    if _is_delete_fn(n.value, aliases):
                        for tgt in n.targets:
                            for name in _target_names(tgt):
                                if not aliases.get(name): aliases[name] = True; changed = True
                    if is_inst(n.value, env):
                        for tgt in n.targets:
                            for name in _target_names(tgt):
                                if not env.get(name): env[name] = True; changed = True
                elif isinstance(n, ast.AnnAssign) and is_inst(n.value, env):
                    for name in _target_names(n.target):
                        if not env.get(name): env[name] = True; changed = True
                elif isinstance(n, ast.NamedExpr) and is_inst(n.value, env) and isinstance(n.target, ast.Name):
                    if not env.get(n.target.id): env[n.target.id] = True; changed = True
                elif isinstance(n, ast.For) and isinstance(n.iter, ast.Call) and n.iter.args:
                    f = n.iter.func
                    walk = (isinstance(f, ast.Attribute) and f.attr == 'walk') or (isinstance(f, ast.Name) and f.id == 'walk')
                    if walk and is_inst(n.iter.args[0], env):
                        for name in _target_names(n.target):
                            if not env.get(name): env[name] = True; changed = True
            if not changed: break

        for n in nodes:
            if not isinstance(n, ast.Call): continue
            f = n.func
            attr = f.attr if isinstance(f, ast.Attribute) else ''
            deleting = _is_delete_fn(f, aliases)
            object_deleting = isinstance(f, ast.Attribute) and attr in ('rmtree', 'rmdir')
            first = n.args[0] if n.args else None
            hit_node = None
            if deleting and first is not None and is_inst(first, env): hit_node = first
            elif object_deleting and is_inst(f.value, env): hit_node = f.value
            if hit_node is not None: out.append(_compact(text, hit_node))

        for ch in nested: analyse(ch, env, aliases)

    analyse(tree)
    return out


def rmtree_hits():
    out = []
    for p in sorted((ROOT / 'tests').glob('test_*.py')):
        text = p.read_text(encoding='utf-8')
        try: hits = rmtree_hits_text(text)
        except SyntaxError: continue
        for compact in hits:
            if 'inst' in compact or compact in ('box', 'root', 'p'):
                out.append((str(p.relative_to(ROOT)), compact))
    return collections.Counter(out)


class InstanceCleanupRatchetTest(unittest.TestCase):
    def test_direct_instance_rmtree_is_registered_and_only_shrinks(self):
        hits = rmtree_hits()
        self.assertLessEqual(sum(hits.values()), REGISTERED_COUNT, '手工 rmtree 实例目录的条数只许减；新场景改用临时目录 cleanup 或先经 bases.finish_instance_threads')
        self.assertEqual(REGISTERED, hits, '登记和现状不一致：删掉写法时同步删登记；新增写法不许加登记')


    def test_instance_delete_variants_are_caught(self):
        samples = {
            'alias': 'import shutil\nx = shutil.rmtree\nx(self.e.inst)\n',
            'path_method': 'from pathlib import Path\nPath(self.e.inst).rmtree()\n',
            'renamed': 'import shutil\nbox = self.inst\nshutil.rmtree(box)\n',
            'other_attr': 'import shutil\nshutil.rmtree(self.fx.inst / "state")\n',
            'walk': 'import os\nfor root, ds, fs in os.walk(self.e.inst, topdown=False):\n    for f in fs: os.unlink(os.path.join(root, f))\n    os.rmdir(root)\n',
            'getattr': 'import shutil\ngetattr(shutil, "rmtree")(getattr(self.e, "inst"))\n',
        }
        for name, src in samples.items():
            with self.subTest(name=name):
                self.assertTrue(rmtree_hits_text(src), name + ' 没认出来')

    def test_state_writing_threads_use_registered_entry(self):
        bad = []
        for rel, needle in STATE_WRITE_THREADS:
            text = (ROOT / rel).read_text(encoding='utf-8')
            if needle in text: bad.append(rel + ' :: ' + needle)
        self.assertEqual([], bad, '会写实例状态的后台线程只经 agents.bg_start/bg_track 登记，夹具收尾才等得到')


if __name__ == '__main__': unittest.main()
