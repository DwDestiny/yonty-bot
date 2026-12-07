"""SkillHub 登记和挂载：注册校验、并发、挂载链接、完整性、权限和提示清单。

Input:  test_accept_flow.Inst 生成的临时实例；真实 git 和子进程；假智能体，不联网
Output: unittest 结果
Pos:    SkillHub 的行为测试。沙箱写入矩阵在 test_stateguard.py；这里不重复
"""
import fcntl, importlib.util, json, os, shutil, subprocess, sys, tempfile, textwrap, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_flow import Inst  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'


def load_mod(name):
    p = APP / (name + '.py')
    spec = importlib.util.spec_from_file_location('test_' + name + '_' + str(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


fsio = load_mod('fsio')
skillhub = load_mod('skillhub')


class Lock:
    def __init__(self, path): self.path = path
    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, 'a+'); fcntl.flock(self.f, fcntl.LOCK_EX); return self
    def __exit__(self, *a): self.f.close()


class Members:
    def __init__(self, repo): self.repo = str(repo)
    def all_projects(self, tk): return ['proj']
    def pload(self, tk): return {'proj': {'repo': self.repo}}
    def load(self, tk): return {'members': {}}


class TK:
    def __init__(self, root, repo):
        self.ROOT, self.CFG, self.fsio, self._Lock = str(root), {}, fsio, Lock
        self.members = Members(repo)
    def all_tasks(self): return []


def git_repo(path):
    path.mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(path)], check=True)
    subprocess.run(['git', '-C', str(path), 'config', 'user.email', 't@t'], check=True)
    subprocess.run(['git', '-C', str(path), 'config', 'user.name', 't'], check=True)
    (path / 'a.txt').write_text('x')
    subprocess.run(['git', '-C', str(path), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(path), 'commit', '-qm', 'init'], check=True)


def skill_src(path, text='---\ndescription: Alpha skill\n---\n# Alpha\n', files=1):
    path.mkdir(parents=True)
    (path / 'SKILL.md').write_text(text, encoding='utf-8')
    for i in range(files - 1): (path / f'f{i}.txt').write_text('x', encoding='utf-8')
    return path


class RegisterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name); self.inst = self.base / 'inst'; self.repo = self.base / 'repo'
        self.inst.mkdir(); (self.inst / 'state').mkdir(); git_repo(self.repo)
        self.tk = TK(self.inst, self.repo)
        self.src = skill_src(self.base / 'src')

    def register(self, name='alpha', src=None, replace=False):
        return skillhub.register(self.tk, name, src or self.src, replace)

    def test_register_success_idempotent_replace_and_rejections(self):
        r = self.register()
        self.assertTrue(r['ok'], r); self.assertEqual((r['changed'], r['files']), ('created', 1))
        self.assertEqual(r['sha256'], skillhub.digest(skillhub.scan(self.inst / 'skillhub' / 'alpha')))
        r2 = self.register()
        self.assertTrue(r2['ok']); self.assertEqual(r2['changed'], 'none')
        (self.src / 'late.txt').write_text('source changed after registration')
        self.assertFalse((self.inst / 'skillhub' / 'alpha' / 'late.txt').exists(), '登记后改来源不能影响 Hub')
        (self.src / 'SKILL.md').write_text('---\ndescription: Changed\n---\n')
        bad = self.register()
        self.assertFalse(bad['ok'], bad)
        up = self.register(replace=True)
        self.assertTrue(up['ok'], up); self.assertEqual(up['changed'], 'updated')
        row = skillhub.list_payload(self.tk)['skills'][0]
        self.assertEqual(row['summary'], 'Changed'); self.assertTrue(row['intact'])

        for name in ('', 'A', 'a_b', '-a', 'a' * 41, '中文'):
            self.assertFalse(self.register(name)['ok'], name)
        missing = self.base / 'missing'; missing.mkdir()
        self.assertFalse(self.register('missing', missing)['ok'])
        inside = skill_src(self.inst / 'inside')
        self.assertFalse(self.register('inside', inside)['ok'])
        symlinked = self.base / 'src-link'; os.symlink(self.src, symlinked)
        self.assertFalse(self.register('srclink', symlinked)['ok'])

    def test_register_rejects_unsafe_entries_and_leaves_no_partial_tree(self):
        cases = []
        d = skill_src(self.base / 'withlink'); os.symlink('SKILL.md', d / 'ln'); cases.append(('withlink', d))
        d = skill_src(self.base / 'hardlink'); os.link(d / 'SKILL.md', d / 'hard'); cases.append(('hardlink', d))
        d = skill_src(self.base / 'fifo'); os.mkfifo(d / 'pipe'); cases.append(('fifo', d))
        d = skill_src(self.base / 'big'); (d / 'big.bin').write_bytes(b'x' * (256 * 1024 + 1)); cases.append(('big', d))
        d = skill_src(self.base / 'many', files=201); cases.append(('many', d))
        for name, src in cases:
            r = self.register(name, src)
            self.assertFalse(r['ok'], (name, r))
            self.assertFalse((self.inst / 'skillhub' / name).exists(), name)
        self.assertEqual([x for x in (self.inst / 'skillhub').iterdir() if x.name.startswith('.')], [], '失败不能留临时目录')

    def damage_hub(self, kind):
        root = self.inst / 'skillhub' / 'alpha'
        if kind == 'changed': (root / 'SKILL.md').write_text('tampered', encoding='utf-8')
        elif kind == 'added': (root / 'added.txt').write_text('added', encoding='utf-8')
        elif kind == 'missing': (root / 'SKILL.md').unlink()
        else: raise AssertionError(kind)

    def check_repair(self, kind, replace):
        self.damage_hub(kind)
        self.assertFalse(skillhub.list_payload(self.tk)['skills'][0]['intact'])
        r = self.register(replace=replace)
        self.assertTrue(r['ok'], r); self.assertEqual(r['changed'], 'updated')
        target = self.inst / 'skillhub' / 'alpha'
        self.assertTrue(skillhub.list_payload(self.tk)['skills'][0]['intact'])
        self.assertEqual(skillhub.digest(skillhub.scan(target)), skillhub.digest(skillhub.scan(self.src)))
        self.assertFalse((target / 'added.txt').exists())
        self.assertEqual((target / 'SKILL.md').read_text(encoding='utf-8'), (self.src / 'SKILL.md').read_text(encoding='utf-8'))

    def test_replace_restores_modified_added_and_missing_files(self):
        self.assertTrue(self.register()['ok'])
        for kind in ('changed', 'added', 'missing'):
            with self.subTest(kind=kind): self.check_repair(kind, True)

    def test_original_source_repairs_damaged_hub_without_replace(self):
        self.assertTrue(self.register()['ok'])
        for kind in ('changed', 'added', 'missing'):
            with self.subTest(kind=kind): self.check_repair(kind, False)
        self.damage_hub('changed')
        (self.src / 'SKILL.md').write_text('---\ndescription: New source\n---\n', encoding='utf-8')
        bad = self.register()
        self.assertFalse(bad['ok'], bad)
        self.assertFalse(skillhub.list_payload(self.tk)['skills'][0]['intact'])
        self.assertEqual((self.inst / 'skillhub' / 'alpha' / 'SKILL.md').read_text(encoding='utf-8'), 'tampered')

    def test_repair_clears_alert_once_record(self):
        self.assertTrue(self.register()['ok'])
        skillhub.mount(self.tk, 'alpha', 'proj')
        self.damage_hub('changed')
        rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, len(alerts)), ([], 1))
        rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, alerts), ([], []))
        r = self.register(replace=True)
        self.assertTrue(r['ok'], r); self.assertEqual(r['changed'], 'updated')
        self.damage_hub('changed')
        rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, len(alerts)), ([], 1), '修复后再被改要再告警')

    def test_two_processes_registering_same_name_are_serialized(self):
        runner = self.base / 'runner.py'
        runner.write_text(textwrap.dedent(f'''
            import fcntl, importlib.util, json, os, sys
            def mod(n, p):
                s = importlib.util.spec_from_file_location(n + os.path.abspath(p), p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
            fsio = mod('fsio', {str(APP / 'fsio.py')!r}); sh = mod('skillhub', {str(APP / 'skillhub.py')!r})
            class Lock:
                def __init__(self, p): self.p = p
                def __enter__(self): os.makedirs(os.path.dirname(self.p), exist_ok=True); self.f = open(self.p, 'a+'); fcntl.flock(self.f, fcntl.LOCK_EX)
                def __exit__(self, *a): self.f.close()
            class TK: pass
            tk = TK(); tk.ROOT = {str(self.inst)!r}; tk.CFG = {{}}; tk.fsio = fsio; tk._Lock = Lock
            print(json.dumps(sh.register(tk, 'alpha', {str(self.src)!r})))
        '''), encoding='utf-8')
        ps = [subprocess.Popen([sys.executable, str(runner)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        rows = []
        for p in ps:
            out, err = p.communicate(timeout=20)
            self.assertEqual(p.returncode, 0, err); rows.append(json.loads(out))
        self.assertTrue(all(x['ok'] for x in rows), rows)
        self.assertEqual(sorted(x['changed'] for x in rows), ['created', 'none'], rows)
        self.assertTrue((self.inst / 'skillhub' / 'alpha' / 'SKILL.md').exists())


class MountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name); self.inst = self.base / 'inst'; self.repo = self.base / 'repo'
        self.inst.mkdir(); (self.inst / 'state').mkdir(); git_repo(self.repo)
        self.tk = TK(self.inst, self.repo)
        self.src = skill_src(self.base / 'src')
        self.assertTrue(skillhub.register(self.tk, 'alpha', self.src)['ok'])

    def test_mount_list_unmount_and_obstructions(self):
        r = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertTrue(r['ok'], r); self.assertEqual((r['changed'], r['link']), ('created', 'created'))
        link = self.repo / '.claude' / 'skills' / 'alpha'
        self.assertEqual(os.readlink(link), str(self.inst / 'skillhub' / 'alpha'))
        self.assertEqual(subprocess.run(['git', '-C', str(self.repo), 'status', '--porcelain'], capture_output=True, text=True).stdout, '')
        again = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertEqual((again['changed'], again['link']), ('none', 'exists'))
        row = skillhub.list_payload(self.tk)['skills'][0]
        self.assertEqual(row['mounts'], ['proj'])
        self.assertFalse(skillhub.mount(self.tk, 'none', 'proj')['ok'])
        self.assertFalse(skillhub.mount(self.tk, 'alpha', 'other')['ok'])
        self.assertFalse(skillhub.delete(self.tk, 'alpha')['ok'])

        mine = link.readlink()
        os.unlink(link); os.symlink('/elsewhere', link)
        u = skillhub.unmount(self.tk, 'alpha', 'proj')
        self.assertTrue(u['ok']); self.assertEqual(u['changed'], 'deleted')
        self.assertTrue(link.is_symlink(), 'unmount 不能删不是指向 Hub 的链接')
        os.unlink(link)
        skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertEqual(os.readlink(link), str(mine))
        skillhub.unmount(self.tk, 'alpha', 'proj')
        self.assertFalse(link.exists() or link.is_symlink(), 'unmount 要删确实指向 Hub 的链接')
        self.assertEqual(skillhub.unmount(self.tk, 'alpha', 'proj')['changed'], 'none')
        self.assertEqual(skillhub.delete(self.tk, 'alpha')['changed'], 'deleted')
        self.assertEqual(skillhub.delete(self.tk, 'alpha')['changed'], 'none')

    def test_existing_path_and_symlinked_parent_are_not_touched(self):
        (self.repo / '.claude').mkdir()
        (self.repo / '.claude' / 'skills').mkdir()
        victim = self.repo / '.claude' / 'skills' / 'alpha'
        victim.write_text('mine')
        r = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertTrue(r['ok']); self.assertEqual(r['link'], 'skipped'); self.assertIn('exists', r['link_why'])
        self.assertEqual(victim.read_text(), 'mine')
        shutil.rmtree(self.repo / '.claude')
        outside = self.base / 'outside'; outside.mkdir()
        os.symlink(outside, self.repo / '.claude')
        r = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertEqual(r['link'], 'skipped'); self.assertIn('.claude', r['link_why'])
        self.assertTrue((self.repo / '.claude').is_symlink()); self.assertEqual(list(outside.iterdir()), [])

    def test_integrity_failure_skips_prompt_and_alerts_once_until_replace(self):
        skillhub.mount(self.tk, 'alpha', 'proj')
        (self.inst / 'skillhub' / 'alpha' / 'SKILL.md').write_text('tampered')
        rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, len(alerts)), ([], 1))
        rows, alerts2 = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, alerts2), ([], []), '同一 skill 同一改动只告警一次')
        self.assertFalse(skillhub.list_payload(self.tk)['skills'][0]['intact'])
        self.assertEqual(skillhub.prompt_rows(self.tk, 'proj'), [])
        (self.src / 'SKILL.md').write_text('tampered')
        r = skillhub.register(self.tk, 'alpha', self.src, replace=True)
        self.assertTrue(r['ok'], r)
        self.assertTrue(skillhub.list_payload(self.tk)['skills'][0]['intact'])

    def test_wire_permission_matrix(self):
        req = {'do': 'register', 'name': 'beta', 'from': str(self.src)}
        denied = json.loads(skillhub.wire(self.tk, req, {'write': True, 'caller': '成员'}))
        self.assertFalse(denied['ok']); self.assertFalse((self.inst / 'skillhub' / 'beta').exists())
        denied = json.loads(skillhub.wire(self.tk, req, {'write': False, 'caller': ''}))
        self.assertFalse(denied['ok'])
        ok = json.loads(skillhub.wire(self.tk, req, {'write': True, 'caller': ''}))
        self.assertTrue(ok['ok'], ok)
        listed = json.loads(skillhub.wire(self.tk, {'do': 'list'}, {'write': False, 'caller': '成员'}))
        self.assertTrue(listed['ok']); self.assertIn('beta', [x['name'] for x in listed['skills']])
        for c in ({'write': True, 'caller': '成员'}, {'write': False, 'caller': ''}):
            self.assertFalse(json.loads(skillhub.wire(self.tk, {'do': 'delete', 'name': 'beta'}, c))['ok'])
        self.assertTrue((self.inst / 'skillhub' / 'beta').exists())


class TaskIntegrationTest(unittest.TestCase):
    def make_skill(self, e, name='alpha', text='---\ndescription: Alpha skill\n---\n# Alpha\n'):
        src = skill_src(e.base / ('src-' + name), text)
        r = e.t.skillhub.register(e.t, name, src)
        self.assertTrue(r['ok'], r)
        return r

    def test_linked_and_independent_clone_worktrees_are_clean(self):
        e = Inst(self)
        self.make_skill(e)
        r = e.t.skillhub.mount(e.t, 'alpha', 'proj')
        self.assertTrue(r['ok'], r)
        t = e.task()
        e.t.make_worktree(t)
        t = e.t.load(t['id'])
        rows, alerts = e.t.skillhub.prepare_worktree(e.t, t['worktree'], t['project'])
        self.assertEqual(alerts, []); self.assertEqual([x['name'] for x in rows], ['alpha'])
        link = Path(t['worktree']) / '.claude' / 'skills' / 'alpha'
        self.assertEqual(os.readlink(link), str(Path(e.inst) / 'skillhub' / 'alpha'))
        self.assertEqual((link / 'SKILL.md').read_text(encoding='utf-8'), (Path(e.inst) / 'skillhub' / 'alpha' / 'SKILL.md').read_text(encoding='utf-8'))
        self.assertEqual(subprocess.run(['git', '-C', t['worktree'], 'status', '--porcelain'], capture_output=True, text=True).stdout, '')

        scope = Path(e.inst) / 'state' / 'schedules' / '1' / 'scope.json'
        scope.parent.mkdir(parents=True, exist_ok=True); scope.write_text('{}')
        x = e.task(owner=False, schedule='proj#S1', scope=str(scope), thing='定时-proj#S1')
        e.t.make_worktree(x)
        x = e.t.load(x['id'])
        self.assertTrue(x.get('clone'))
        rows, alerts = e.t.skillhub.prepare_worktree(e.t, x['worktree'], x['project'])
        self.assertEqual((alerts, [r['name'] for r in rows]), ([], ['alpha']))
        self.assertEqual(os.readlink(Path(x['worktree']) / '.claude' / 'skills' / 'alpha'), str(Path(e.inst) / 'skillhub' / 'alpha'))
        self.assertEqual(subprocess.run(['git', '-C', x['worktree'], 'status', '--porcelain'], capture_output=True, text=True).stdout, '')

    def test_first_prompt_lists_mounted_skill_and_unmount_removes_it(self):
        e = Inst(self)
        r = self.make_skill(e)
        e.t.skillhub.mount(e.t, 'alpha', 'proj')
        t = e.task()
        p = e.t.first_prompt(t, 'origin/main')
        self.assertIn('## 已挂载的 skill', p)
        self.assertIn('alpha', p); self.assertIn('Alpha skill', p)
        self.assertIn(str(Path(e.inst) / 'skillhub' / 'alpha' / 'SKILL.md'), p)
        e.t.skillhub.unmount(e.t, 'alpha', 'proj')
        p = e.t.first_prompt(t, 'origin/main')
        self.assertNotIn('## 已挂载的 skill', p)
        (Path(e.inst) / 'skillhub' / 'alpha' / 'SKILL.md').write_text('tampered')
        e.t.skillhub.mount(e.t, 'alpha', 'proj')
        p = e.t.first_prompt(t, 'origin/main')
        self.assertNotIn('## 已挂载的 skill', p, '完整性坏了的 skill 不能进提示')


    def test_identity_socket_owner_can_write_group_cannot(self):
        e = Inst(self)
        srv = e.b.ident_start(); self.addCleanup(srv.close); self.addCleanup(e.b.ungrant, os.getpid())
        src = skill_src(e.base / 'socket-src')
        def run_box(args, svc, aud):
            tok = e.b.box_open(('p2p:oc_p' if svc else 'grp:oc_g'), None, svc=svc, aud=aud)
            e.b.grant(os.getpid(), {'key': 'x', 'box': tok})
            e.b.box_expect(tok, {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'b' + aud, 'name': 'Bash',
                                                                               'input': {'command': 'python3 tasks.py skillhub ' + ' '.join(args)}}]}})
            return subprocess.run([sys.executable, str(e.inst / 'tasks.py'), 'skillhub', *args], capture_output=True, text=True, env=e.clean_env(), timeout=20)
        r = run_box(['--do', 'register', '--name', 'alpha', '--from', str(src)], True, '小王私聊')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(set(json.loads(r.stdout)), {'ok', 'name', 'changed', 'sha256', 'files'})
        r = run_box(['--do', 'delete', '--name', 'alpha'], False, '群聊')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(json.loads(r.stdout)['ok']); self.assertTrue((Path(e.inst) / 'skillhub' / 'alpha').exists())
        r = run_box(['--do', 'list'], False, '群聊')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)['skills'][0]['name'], 'alpha')

    def test_upgrade_backup_includes_skillhub_and_scaffold_copies_module(self):
        e = Inst(self)
        self.assertTrue((Path(e.inst) / 'skillhub.py').is_file())
        self.assertTrue((Path(e.inst) / 'current' / 'skillhub.py').is_file())
        self.make_skill(e)
        spec = importlib.util.spec_from_file_location('upgrade_test', Path(e.inst) / 'upgrade.py')
        up = importlib.util.module_from_spec(spec); spec.loader.exec_module(up)
        up.backup()
        import tarfile
        with tarfile.open(Path(e.inst) / 'state' / 'upgrade-backup.tgz') as tf:
            self.assertIn('skillhub/alpha/SKILL.md', tf.getnames())


if __name__ == '__main__': unittest.main()
