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


def rmtree_hits():
    out = []
    for p in sorted((ROOT / 'tests').glob('test_*.py')):
        text = p.read_text(encoding='utf-8')
        try: tree = ast.parse(text)
        except SyntaxError: continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call) or not n.args: continue
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
            if name != 'rmtree': continue
            seg = (ast.get_source_segment(text, n.args[0]) or '').strip()
            if 'inst' not in seg: continue
            compact = ' '.join(seg.split())
            if 'self.inst' in compact or 'self.e.inst' in compact or compact.startswith('e.inst'):
                out.append((str(p.relative_to(ROOT)), compact))
    return collections.Counter(out)


class InstanceCleanupRatchetTest(unittest.TestCase):
    def test_direct_instance_rmtree_is_registered_and_only_shrinks(self):
        hits = rmtree_hits()
        self.assertLessEqual(sum(hits.values()), REGISTERED_COUNT, '手工 rmtree 实例目录的条数只许减；新场景改用临时目录 cleanup 或先经 bases.finish_instance_threads')
        self.assertEqual(REGISTERED, hits, '登记和现状不一致：删掉写法时同步删登记；新增写法不许加登记')

    def test_state_writing_threads_use_registered_entry(self):
        bad = []
        for rel, needle in STATE_WRITE_THREADS:
            text = (ROOT / rel).read_text(encoding='utf-8')
            if needle in text: bad.append(rel + ' :: ' + needle)
        self.assertEqual([], bad, '会写实例状态的后台线程只经 agents.bg_start/bg_track 登记，夹具收尾才等得到')


if __name__ == '__main__': unittest.main()
