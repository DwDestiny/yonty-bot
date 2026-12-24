import importlib.util, os, stat, sys, tempfile, unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / 'app'
sys.path.insert(0, str(Path(__file__).resolve().parent))


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


F = load('fsio')


class ReadOnlyTreeCleanupTest(unittest.TestCase):
    def _make_readonly_clone(self, root):
        wt = root / '7'
        src = wt / '_ext' / 'demo' / 'src'
        src.mkdir(parents=True)
        (wt / '.git').mkdir()
        (src / 'file.txt').write_text('x', encoding='utf-8')
        for p in (wt, wt / '_ext', wt / '_ext' / 'demo', src):
            os.chmod(p, 0o555)
        os.chmod(src / 'file.txt', 0o444)
        return wt

    def test_rmdir_tree_under_removes_readonly_ext_clone(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        root = Path(d.name) / 'tasks'; root.mkdir()
        wt = self._make_readonly_clone(root)
        self.assertTrue(F.rmdir_tree_under(str(wt), str(root)))
        self.assertFalse(wt.exists())

    def test_remove_tree_at_does_not_chmod_symlink_target(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        root = Path(d.name) / 'tasks'; root.mkdir()
        wt = root / '7'
        wt.mkdir()
        (wt / '.git').mkdir()
        demo = wt / '_ext' / 'demo'
        demo.mkdir(parents=True)
        src = demo / 'src'
        src.mkdir()
        (src / 'file.txt').write_text('x', encoding='utf-8')
        # outside target
        outside = Path(d.name) / 'outside'
        outside.mkdir()
        (outside / 'file.txt').write_text('y', encoding='utf-8')
        os.chmod(outside, 0o555)
        os.chmod(outside / 'file.txt', 0o444)
        # symlink inside a 0o555 dir, created while writable then locked down
        os.chmod(demo, 0o755)
        os.chmod(src, 0o755)
        link_dir = src / 'linkdir'
        link_file = src / 'linkfile'
        os.symlink(outside, link_dir)
        os.symlink(outside / 'file.txt', link_file)
        for p in (wt, wt / '_ext', demo, src):
            os.chmod(p, 0o555)
        os.chmod(src / 'file.txt', 0o444)

        self.assertTrue(F.rmdir_tree_under(str(wt), str(root)))
        self.assertFalse(wt.exists())
        self.assertTrue(outside.is_dir())
        self.assertEqual(stat.S_IMODE(os.stat(outside).st_mode), 0o555)
        self.assertTrue((outside / 'file.txt').is_file())
        self.assertEqual(stat.S_IMODE(os.stat(outside / 'file.txt').st_mode), 0o444)

    def test_agent_unbox_succeeds_with_readonly_ext_and_fails_cleanly_if_rm_refused(self):
        import subprocess
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        base = Path(d.name)
        task_root = base / 'tasks'; task_root.mkdir()
        repo = base / 'repo'
        repo.mkdir()
        subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 't@t.com'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 't'], check=True)
        (repo / 'f').write_text('a', encoding='utf-8')
        subprocess.run(['git', '-C', str(repo), 'add', 'f'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
        sha = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD']).decode().strip()

        # (a)
        wt = task_root / '7'
        src = wt / '_ext' / 'demo' / 'src'
        src.mkdir(parents=True)
        (src / 'file.txt').write_text('x', encoding='utf-8')
        (wt / '.git').mkdir() if False else None
        for p in (wt, wt / '_ext', wt / '_ext' / 'demo', src):
            os.chmod(p, 0o555)
        os.chmod(src / 'file.txt', 0o444)

        import types, subprocess
        tk = types.SimpleNamespace()
        tk.TASK_ROOT = str(task_root)
        tk.ROOT = str(task_root)
        tk.STORE = str(task_root / 'store')
        tk.T = {}
        tk.fsio = F
        tk.wfpath = load('wfpath')
        def _git(repo, *a):
            return subprocess.run(['git', '-C', repo, *a], capture_output=True, text=True)
        tk.git = _git
        def _tr(key):
            return key
        tk.tr = _tr
        # load agent_unbox from tasks_sandbox by exec with tk in globals
        src = (Path(__file__).resolve().parent.parent / 'app' / 'tasks_sandbox.py').read_text(encoding='utf-8')
        ns = {'tk': tk}
        exec(compile(src, 'tasks_sandbox', 'exec'), ns)
        agent_unbox = ns['agent_unbox']

        t = {'worktree': str(wt), 'repo': str(repo), 'branch': 'bot/proj-7-0101',
             'base_sha': sha, 'session_started': False, 'clone': True}
        self.assertEqual(agent_unbox(t), '')
        self.assertTrue(Path(t['worktree']).is_dir())
        self.assertTrue((Path(t['worktree']) / '.git').exists())

        # (b) refused
        wt2 = task_root / '8'
        wt2.mkdir()
        t2 = {'worktree': str(wt2), 'repo': str(repo), 'branch': 'bot/proj-8-0101',
              'base_sha': sha, 'session_started': False, 'clone': True}
        orig_rm = tk.fsio.rmdir_tree_under
        tk.fsio.rmdir_tree_under = lambda *a, **k: False
        calls = []
        def fake_git(*a, **k):
            calls.append(a)
            return subprocess.run(['git'] + list(a[1:]), capture_output=True, text=True) if False else None
        # agent_unbox calls tk.git(repo, ...); track without running
        def tracked_git(repo, *a):
            calls.append((repo,) + a)
            return types.SimpleNamespace(returncode=0, stderr='', stdout='')
        tk.git = tracked_git
        tk.tr = lambda key: 'tasks.unbox_rm_failed'
        try:
            ret = agent_unbox(t2)
        finally:
            tk.fsio.rmdir_tree_under = orig_rm
            tk.git = _git
            tk.tr = _tr
        self.assertEqual(ret, 'tasks.unbox_rm_failed')
        self.assertFalse(any('add' in str(c) for c in calls))

    def test_normal_dirs_and_safety_refusals_unchanged(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        root = Path(d.name) / 'tasks'; root.mkdir()
        # normal writable workspace
        wt = root / '7'
        wt.mkdir(); (wt / 'a.txt').write_text('x', encoding='utf-8')
        (wt / '.git').mkdir()
        self.assertTrue(F.rmdir_tree_under(str(wt), str(root)))
        self.assertFalse(wt.exists())
        # target missing returns True
        self.assertTrue(F.rmdir_tree_under(str(root / 'nope'), str(root)))
        # safety refusals
        p = root / '8'; p.mkdir(); (p / '.git').mkdir()
        for bad in (os.sep, ''):
            self.assertFalse(F.rmdir_tree_under(str(p), bad))
        self.assertFalse(F.rmdir_tree_under(str(p / '.git'), str(root)))
        self.assertFalse(F.rmdir_tree_under(str(root), str(root)))
        outside = Path(d.name) / 'outside'; outside.mkdir(); (outside / '.git').mkdir()
        self.assertFalse(F.rmdir_tree_under(str(outside), str(root)))
        self.assertTrue(p.is_dir())
        self.assertTrue(outside.is_dir())
        # non-direct-child
        inner = root / '9' / 'nested'
        inner.mkdir(parents=True); (inner / '.git').mkdir()
        self.assertFalse(F.rmdir_tree_under(str(inner), str(root)))


if __name__ == '__main__':
    unittest.main()