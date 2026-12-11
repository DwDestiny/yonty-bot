"""SkillHub 登记和挂载：注册校验、并发、挂载链接、完整性、权限和提示清单。

Input:  test_accept_flow.Inst 生成的临时实例；真实 git 和子进程；假智能体，不联网
Output: unittest 结果
Pos:    SkillHub 的行为测试。沙箱写入矩阵在 test_stateguard.py；这里不重复
"""
import fcntl, importlib.util, json, os, shutil, subprocess, sys, tempfile, textwrap, threading, time, unittest
from pathlib import Path
from unittest import mock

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


def send_alerts(tk, alerts):
    for a in alerts: skillhub.mark_alert(tk, a['name'], a['sha256'])


class Lock:
    def __init__(self, path): self.path = path
    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, 'a+'); fcntl.flock(self.f, fcntl.LOCK_EX); return self
    def __exit__(self, *a): self.f.close()


class Members:
    def __init__(self, repo): self.repo = str(repo)
    def all_projects(self, tk): return ['proj']
    def container_of_name(self, tk, name): return name   # 替身没有别名表：名字是什么就是什么
    def pload(self, tk): return {'proj': {'repo': self.repo}}
    def load(self, tk): return {'members': {}}
    def repo_of_project(self, tk, proj): return self.pload(tk).get(proj, {}).get('repo') or ''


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

    def test_forbidden_source_spellings_are_judged_by_opened_identity(self):
        state = str((self.inst / 'state').resolve())
        cases = ['/' + state, '//' + state, state.replace('/state', '/./state', 1), state + '/']
        xdir = os.path.join(state, 'x')
        if not os.path.isdir(xdir): os.mkdir(xdir)
        cases.append(state + '/x/../')
        link = self.base / 'source-forbidden-link'; os.symlink(state, link, target_is_directory=True)
        cases.append(str(link))
        for i, src in enumerate(cases):
            with self.subTest(src=src):
                r = self.register('bad' + str(i), src)
                self.assertFalse(r['ok'], r)
                self.assertIn('forbidden', r['error'], r)

    def test_missing_source_inside_a_forbidden_zone_reports_the_zone(self):
        """禁区里不存在的来源目录：不管存不存在，先报禁区原因，不报不存在；禁区外不存在才报不存在。
        最近一级已存在的祖先目录按真实身份在禁区里、拼写上认不出来（绑定挂载的别名就是这样）也一样。"""
        state = str((self.inst / 'state').resolve())
        xdir = os.path.join(state, 'x')
        if not os.path.isdir(xdir): os.mkdir(xdir)
        cred, priv = str(self.base / 'creds' / 'inner'), str(self.base / 'priv')   # 禁区的根本身不存在：只认已存在的祖先不够，得看整条路径
        self.tk.CFG = dict(self.tk.CFG, credential_paths=[cred], private={'paths': [priv]})
        cases = [state + '/nope', state + '/x/nope', '//' + state.lstrip('/') + '/nope', str(self.inst / 'nope'), cred + '/nope', '//' + cred.lstrip('/') + '/nope',
                 priv + '/a/b', '/etc/yb-nope-%d-%x' % (os.getpid(), id(self))]
        for i, src in enumerate(cases):
            with self.subTest(src=src):
                r = self.register('zone' + str(i), src)
                self.assertFalse(r['ok'], r)
                self.assertIn('forbidden', r['error'], r); self.assertNotIn('missing', r['error'], r)
        r = self.register('plain-missing', self.base / 'nope')
        self.assertFalse(r['ok'], r); self.assertIn('missing', r['error'], r); self.assertNotIn('forbidden', r['error'], r)

        alias = self.base / 'alias'; alias.mkdir()   # 普通目录，只在禁区的身份表里（等价于凭据目录挂到别处的别名）
        real_entries = skillhub.wfpath._Forbid._entries
        with mock.patch.object(skillhub.wfpath._Forbid, '_entries', lambda me: list(real_entries(me)) + [(str(alias), '在凭据路径里')]):
            r = self.register('zone-alias', alias / 'nope')
        self.assertFalse(r['ok'], r); self.assertIn('forbidden', r['error'], r); self.assertNotIn('missing', r['error'], r)

    def test_source_fails_closed_when_the_real_path_cannot_be_confirmed(self):
        """拿不到来源句柄的真实路径（/proc 被盖掉，或被换成指向无害目录的假链接）：一律拒绝，合规的来源也拒。变异：fd_path 恒返回空串时，这一条会红。"""
        self.assertTrue(self.register()['ok'], '夹具：正常时这个来源能登记')
        real = os.readlink
        def masked(p, *a, **k):
            if str(p).startswith("/proc/self/fd/"): raise FileNotFoundError("/proc 被盖掉了")
            return real(p, *a, **k)
        def spoofed(p, *a, **k):
            return str(self.base) if str(p).startswith("/proc/self/fd/") else real(p, *a, **k)
        for i, fake in enumerate((masked, spoofed)):
            with self.subTest(fake=fake.__name__), mock.patch.object(os, "readlink", fake):
                r = self.register('fc' + str(i), self.src)
                self.assertFalse(r['ok'], r); self.assertIn('cannot confirm', r['error'], r)

    def test_zone_directory_is_recognized_by_identity_after_it_moves(self):
        """禁区目录换了位置再被当来源：路径规则认不出，按 (st_dev, st_ino) 还认得出。绑定挂载的别名、大小写不同的写法在测试里做不出来，用挪目录代替。
        变异：去掉 TreeForbid.fd_check 的 inode 比对时，这一条会红。"""
        zone = skill_src(self.base / 'creds'); cred = str(zone)
        self.tk.CFG = dict(self.tk.CFG, credential_paths=[cred])
        fb = skillhub.wfpath.TreeForbid(self.tk.ROOT, self.tk.CFG)   # 判官先按当时的配置建好身份表
        moved = self.base / 'harmless'; os.rename(zone, moved)         # 同一个目录对象，挪到规则里没有的路径
        with mock.patch.object(skillhub, '_SourceForbid', lambda inst, cfg: fb):
            r = self.register('moved', moved)
        self.assertFalse(r['ok'], r); self.assertIn('forbidden', r['error'], r)

    def test_wire_receipt_encodes_utf8_and_escapes_unsafe_names(self):
        bad = skill_src(self.base / 'bad-wire')
        fd = os.open(os.fsencode(bad / 'bad-\udcff.txt'), os.O_WRONLY | os.O_CREAT, 0o644)
        os.close(fd)
        wire = skillhub.wire(self.tk, {'do': 'register', 'name': 'badwire', 'from': str(bad)}, {'write': True})
        wire.encode('utf-8')
        r = json.loads(wire)
        self.assertFalse(r['ok'], r)
        self.assertIn('non-UTF-8', r['error'])
        self.assertIn('\\udcff', wire)

    def test_wire_exit_replaces_unencodable_output_with_fixed_error(self):
        orig = skillhub.list_payload
        skillhub.list_payload = lambda tk: {'ok': True, 'skills': [{'name': 'bad\udcff'}]}
        try: wire = skillhub.wire(self.tk, {'do': 'list'}, {'write': True})
        finally: skillhub.list_payload = orig
        wire.encode('utf-8')
        r = json.loads(wire)
        self.assertFalse(r['ok'], r)
        self.assertIn('E_RECEIPT', r['error'], r)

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

    def test_source_root_swap_after_open_never_copies_outside_content(self):
        """审查 1 的受控交错：来源根 fd 已打开、正要从它枚举时，路径被换成指向实例 state 的软链接。"""
        victim = self.inst / 'state' / 'victim-skill'
        victim.mkdir(); (victim / 'SKILL.md').write_text('description: stolen\n', encoding='utf-8'); (victim / 'secret.txt').write_text('TOPSECRET', encoding='utf-8')
        src = self.src.resolve(); st_src = os.stat(src)
        moved = str(self.src) + '.moved'; swapped = {'v': False}
        orig = os.scandir
        def interposed(x='.'):
            if not swapped['v']:
                if isinstance(x, int):
                    try: same = os.fstat(x).st_ino == st_src.st_ino and os.fstat(x).st_dev == st_src.st_dev
                    except OSError: same = False
                else:
                    try: same = os.path.abspath(os.fspath(x)) == str(src)
                    except (TypeError, ValueError): same = False
                if same:
                    os.rename(src, moved); os.symlink(victim, src); swapped['v'] = True
            return orig(x)
        os.scandir = interposed
        try: r = self.register()
        finally:
            os.scandir = orig
            if os.path.islink(self.src): os.unlink(self.src)
            if os.path.isdir(moved): os.rename(moved, self.src)
        self.assertTrue(swapped['v'])
        if r['ok']:
            self.assertEqual((self.inst / 'skillhub' / 'alpha' / 'SKILL.md').read_text(encoding='utf-8'), (self.src / 'SKILL.md').read_text(encoding='utf-8'))
        self.assertFalse((self.inst / 'skillhub' / 'alpha' / 'secret.txt').exists(), '根路径被换掉也不能把实例 state 拷进 Hub')

    def test_source_file_replaced_by_symlink_between_stat_and_open_fails_closed(self):
        victim = self.base / 'victim.txt'; victim.write_text('TOPSECRET', encoding='utf-8')
        skill = self.src / 'SKILL.md'; srcst = os.stat(self.src)
        real, moved = skill.read_text(encoding='utf-8'), str(skill) + '.moved'
        orig = os.open; hit = {'v': False}
        def interposed(path, flags, mode=0o777, *, dir_fd=None):
            if path == 'SKILL.md' and dir_fd is not None and not hit['v']:
                try: same = (os.fstat(dir_fd).st_dev, os.fstat(dir_fd).st_ino) == (srcst.st_dev, srcst.st_ino)
                except OSError: same = False
                if same:
                    os.rename(skill, moved); os.symlink(victim, skill); hit['v'] = True
            return orig(path, flags, mode, dir_fd=dir_fd)
        os.open = interposed
        try: r = self.register()
        finally:
            os.open = orig
            if os.path.islink(skill): os.unlink(skill)
            if os.path.exists(moved): os.rename(moved, skill)
        self.assertTrue(hit['v']); self.assertFalse(r['ok'], r)
        self.assertFalse((self.inst / 'skillhub' / 'alpha').exists())

    def test_source_directory_replaced_by_symlink_while_copying_fails_closed(self):
        sub = self.src / 'sub'; sub.mkdir(); (sub / 'x.txt').write_text('x', encoding='utf-8')
        victim = self.base / 'victim-dir'; victim.mkdir(); (victim / 'x.txt').write_text('TOPSECRET', encoding='utf-8')
        srcst = os.stat(self.src); moved = str(sub) + '.moved'
        orig = os.open; hit = {'v': False}
        def interposed(path, flags, mode=0o777, *, dir_fd=None):
            if path == 'sub' and dir_fd is not None and not hit['v']:
                try: same = (os.fstat(dir_fd).st_dev, os.fstat(dir_fd).st_ino) == (srcst.st_dev, srcst.st_ino)
                except OSError: same = False
                if same:
                    os.rename(sub, moved); os.symlink(victim, sub); hit['v'] = True
            return orig(path, flags, mode, dir_fd=dir_fd)
        os.open = interposed
        try: r = self.register()
        finally:
            os.open = orig
            if os.path.islink(sub): os.unlink(sub)
            if os.path.isdir(moved): os.rename(moved, sub)
        self.assertTrue(hit['v']); self.assertFalse(r['ok'], r)
        self.assertFalse((self.inst / 'skillhub' / 'alpha').exists())

    def test_source_file_growth_while_reading_fails_registration(self):
        skill = self.src / 'SKILL.md'; st_file = os.stat(skill)
        wfd = os.open(skill, os.O_WRONLY | os.O_APPEND)
        orig = os.read; hit = {'v': False}
        def interposed(fd, n):
            if not hit['v']:
                try: same = (os.fstat(fd).st_dev, os.fstat(fd).st_ino) == (st_file.st_dev, st_file.st_ino)
                except OSError: same = False
                if same: os.write(wfd, b'GROW-WHILE-READING'); hit['v'] = True
            return orig(fd, n)
        os.read = interposed
        try: r = self.register()
        finally:
            os.read = orig; os.close(wfd)
        self.assertTrue(hit['v']); self.assertFalse(r['ok'], r)
        self.assertFalse((self.inst / 'skillhub' / 'alpha').exists())

    def test_interrupted_registration_is_rolled_back_and_unregistered_hub_entries_are_cleaned(self):
        self.assertTrue(self.register()['ok'])
        target = self.inst / 'skillhub' / 'alpha'
        staging = self.inst / 'skillhub' / '.alpha.test.tmp'
        backup = self.inst / 'skillhub' / '.alpha.test.old'
        staging.mkdir(); (staging / 'SKILL.md').write_text('description: interrupted\n', encoding='utf-8')
        os.rename(target, backup); os.rename(staging, target)
        st = skillhub.load(self.tk)
        st['pending']['alpha'] = {'tmp': staging.name, 'backup': backup.name, 'had_target': True, 'sha256': 'new-sha', 'files': 1}
        skillhub.save(self.tk, st)
        self.assertEqual(skillhub.self_heal(self.tk), '')
        self.assertEqual((target / 'SKILL.md').read_text(encoding='utf-8'), (self.src / 'SKILL.md').read_text(encoding='utf-8'), '回滚要恢复旧登记，不能留下新目录冒名')
        self.assertFalse(backup.exists()); self.assertEqual(skillhub.load(self.tk)['pending'], {})
        orphan = self.inst / 'skillhub' / 'orphan'; orphan.mkdir(); (orphan / 'SKILL.md').write_text('x', encoding='utf-8')
        tmp = self.inst / 'skillhub' / '.left.tmp'; tmp.mkdir()
        self.assertEqual(skillhub.self_heal(self.tk), '')
        self.assertFalse(orphan.exists()); self.assertFalse(tmp.exists())
        retry = self.register(replace=True)
        self.assertTrue(retry['ok'], retry)
        self.assertEqual(skillhub.delete(self.tk, 'alpha')['changed'], 'deleted')
        self.assertFalse(target.exists())


    def test_source_depth_limit_and_non_utf8_name_fail_as_json(self):
        deep = self.base / 'deep-src'; deep.mkdir(); (deep / 'SKILL.md').write_text('description: deep\n', encoding='utf-8')
        fd = os.open(deep, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for _ in range(17):
                os.mkdir('d', 0o755, dir_fd=fd)
                nxt = os.open('d', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd); os.close(fd); fd = nxt
        finally: os.close(fd)
        r = self.register('deep', deep)
        self.assertFalse(r['ok'], r); self.assertIn('16', r['error']); json.dumps(r, ensure_ascii=False)
        self.assertFalse((self.inst / 'skillhub' / 'deep').exists())

        bad = skill_src(self.base / 'bad-utf8')
        os.close(os.open(os.fsencode(bad / 'bad-\udcff.txt'), os.O_WRONLY | os.O_CREAT, 0o644))
        r = self.register('badutf', bad)
        self.assertFalse(r['ok'], r); self.assertIn('non-UTF-8', r['error'])
        wire = json.dumps(r, ensure_ascii=False); wire.encode('utf-8')
        self.assertFalse((self.inst / 'skillhub' / 'badutf').exists())

    def test_integrity_metadata_cache_avoids_second_content_scan(self):
        self.assertTrue(self.register()['ok'])
        st = skillhub.load(self.tk); orig = skillhub.scan; count = {'n': 0}
        def counting(root, deadline=None):
            count['n'] += 1; return orig(root, deadline=deadline)
        skillhub.scan = counting
        try:
            first = skillhub.skill_intact(self.tk, st, 'alpha'); second = skillhub.skill_intact(self.tk, st, 'alpha')
        finally: skillhub.scan = orig
        self.assertTrue(first[0] and second[0]); self.assertEqual(count['n'], 1, '元数据签名没变时第二次不能重读内容算哈希')

    def test_skillhub_directory_symlink_is_refused_and_not_written(self):
        outside = self.base / 'outside-hub'; outside.mkdir()
        os.symlink(outside, self.inst / 'skillhub')
        r = self.register()
        self.assertFalse(r['ok'], r); self.assertIn('symlink', r['error'])
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue((self.inst / 'skillhub').is_symlink())

    def test_summary_and_name_are_sanitized_before_prompts(self):
        bad = 'pre\x00\x1b[31m\u202e\u200b end\nsecond line ' + 'x' * 180
        self.assertEqual(skillhub.clean_prompt_text('name-with-hyphen'), 'name-with-hyphen')
        (self.src / 'SKILL.md').write_text('---\ndescription: ' + bad + '\n---\n', encoding='utf-8')
        self.assertTrue(self.register()['ok'])
        row = skillhub.list_payload(self.tk)['skills'][0]
        for ch in ('\x00', '\x1b', '\u202e', '\u200b', '\n', '\r'):
            self.assertNotIn(ch, row['summary'])
        self.assertLessEqual(len(row['summary']), 120)
        skillhub.mount(self.tk, 'alpha', 'proj')
        section = skillhub.prompt_section(self.tk, 'proj')
        self.assertIn(row['summary'], section)
        self.assertNotIn('second line\n', row['summary'])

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
        self.assertEqual((rows, len(alerts)), ([], 1)); send_alerts(self.tk, alerts)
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

    def test_unwritable_exclude_means_no_link_and_clean_status(self):
        """审查 2：exclude 办不成就不建原生链接；验收的 git add -A 不会碰到它。"""
        exc = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', '--git-path', 'info/exclude'], capture_output=True, text=True).stdout.strip()
        if not os.path.isabs(exc): exc = str(self.repo / exc)
        os.chmod(exc, 0o444)
        self.addCleanup(lambda: os.path.exists(exc) and os.chmod(exc, 0o644))
        r = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertFalse(r['ok'], r); self.assertEqual(r['link'], 'failed'); self.assertIn('exclude', r['error'])
        self.assertEqual(skillhub.load(self.tk)['mounts'], {}, 'exclude 办不成时挂载状态不能前进')
        link = self.repo / '.claude' / 'skills' / 'alpha'
        self.assertFalse(link.exists() or link.is_symlink())
        self.assertEqual(subprocess.run(['git', '-C', str(self.repo), 'status', '--porcelain'], capture_output=True, text=True).stdout, '')

    def test_failed_exclude_write_removes_an_existing_hub_link(self):
        first = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertEqual(first['link'], 'created', first)
        link = self.repo / '.claude' / 'skills' / 'alpha'
        self.assertTrue(link.is_symlink())
        exc = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', '--git-path', 'info/exclude'], capture_output=True, text=True).stdout.strip()
        if not os.path.isabs(exc): exc = str(self.repo / exc)
        os.chmod(exc, 0o444)
        self.addCleanup(lambda: os.path.exists(exc) and os.chmod(exc, 0o644))
        rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertTrue(rows); self.assertEqual(alerts, [], '提示清单照带、告警不受影响')
        self.assertFalse(link.exists() or link.is_symlink(), 'exclude 办不成时这个任务不能继续带原生链接')

    def test_exclude_parent_symlink_is_never_followed(self):
        """审查 5：.git/info 被换成软链接时，不写仓外文件，也不建链接。"""
        info = self.repo / '.git' / 'info'
        outside = self.base / 'redirected-info'; outside.mkdir()
        (outside / 'exclude').write_text('OLD\n', encoding='utf-8')
        shutil.rmtree(info); os.symlink(outside, info)
        r = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertFalse(r['ok'], r); self.assertEqual(r['link'], 'failed')
        self.assertEqual(skillhub.load(self.tk)['mounts'], {}, 'exclude 父路径异常时挂载状态不能前进')
        self.assertEqual((outside / 'exclude').read_text(encoding='utf-8'), 'OLD\n')
        self.assertFalse((self.repo / '.claude' / 'skills' / 'alpha').exists())

        os.unlink(info); info.mkdir()
        victim = self.base / 'victim-exclude'; victim.write_text('KEEP\n', encoding='utf-8')
        os.symlink(victim, info / 'exclude')
        ok, why = skillhub.write_exclude_result(str(self.repo), 'alpha')
        self.assertFalse(ok); self.assertEqual(victim.read_text(encoding='utf-8'), 'KEEP\n')

    def test_mount_and_unmount_are_serialized_with_filesystem_repairs(self):
        """审查 4：mount 还在锁内建链接时，unmount 进不了临界区；不会出现状态已卸、链接后建。"""
        orig_write, orig_flock = skillhub.write_exclude_result, fcntl.flock
        entered, release, second_attempt, second_acquired, done = threading.Event(), threading.Event(), threading.Event(), threading.Event(), threading.Event()
        def blocking_write(root, name):
            entered.set(); release.wait(5); return orig_write(root, name)
        count = {'n': 0}
        def watching_flock(fd, op):
            if op == fcntl.LOCK_EX:
                count['n'] += 1
                if count['n'] == 2: second_attempt.set()
            r = orig_flock(fd, op)
            if op == fcntl.LOCK_EX and count['n'] == 2: second_acquired.set()
            return r
        skillhub.write_exclude_result = blocking_write; fcntl.flock = watching_flock
        out = {}
        try:
            th = threading.Thread(target=lambda: (out.setdefault('mount', skillhub.mount(self.tk, 'alpha', 'proj')), done.set()))
            th.start(); self.assertTrue(entered.wait(3))
            uh = threading.Thread(target=lambda: out.setdefault('unmount', skillhub.unmount(self.tk, 'alpha', 'proj')))
            uh.start(); self.assertTrue(second_attempt.wait(3))
            self.assertFalse(second_acquired.is_set(), 'unmount 在 mount 的临界区里拿到了同一把锁')
            release.set(); th.join(5); uh.join(5)
        finally:
            release.set(); skillhub.write_exclude_result = orig_write; fcntl.flock = orig_flock
        self.assertFalse(th.is_alive() or uh.is_alive())
        self.assertEqual(skillhub.load(self.tk)['mounts'], {})
        link = self.repo / '.claude' / 'skills' / 'alpha'
        self.assertFalse(link.exists() or link.is_symlink(), out)

    def test_integrity_failure_skips_prompt_and_alerts_once_until_replace(self):
        skillhub.mount(self.tk, 'alpha', 'proj')
        (self.inst / 'skillhub' / 'alpha' / 'SKILL.md').write_text('tampered')
        rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, len(alerts)), ([], 1))
        rows, retry = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual(retry, [], '告警已进事件、正等发送时，不能重复塞进下一次准备')
        self.assertTrue(skillhub.release_alert_pending(self.tk, alerts[0]['name'], alerts[0]['sha256']))
        rows, retry = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual(retry, alerts, '事件丢掉或没送成时才留给下一次任务再报')
        send_alerts(self.tk, alerts)
        rows, alerts2 = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
        self.assertEqual((rows, alerts2), ([], []), '同一 skill 同一改动只告警一次')
        self.assertFalse(skillhub.list_payload(self.tk)['skills'][0]['intact'])
        self.assertEqual(skillhub.prompt_rows(self.tk, 'proj'), [])
        (self.src / 'SKILL.md').write_text('tampered')
        r = skillhub.register(self.tk, 'alpha', self.src, replace=True)
        self.assertTrue(r['ok'], r)
        self.assertTrue(skillhub.list_payload(self.tk)['skills'][0]['intact'])


    def test_unmount_failure_keeps_mount_state_and_reports_error(self):
        r = skillhub.mount(self.tk, 'alpha', 'proj')
        self.assertTrue(r['ok'], r)
        sd = self.repo / '.claude' / 'skills'
        os.chmod(sd, 0)
        try: u = skillhub.unmount(self.tk, 'alpha', 'proj')
        finally: os.chmod(sd, 0o755)
        self.assertFalse(u['ok'], u); self.assertIn('cannot remove skill link', u['error'])
        self.assertIn('proj/alpha', skillhub.load(self.tk)['mounts'], '删链接没办成，状态必须保持挂着')
        self.assertTrue((sd / 'alpha').is_symlink())

    def test_delete_failure_keeps_registration_state(self):
        target = self.inst / 'skillhub' / 'alpha'
        os.chmod(target, 0)
        try: d = skillhub.delete(self.tk, 'alpha')
        finally: os.chmod(target, 0o755)
        self.assertFalse(d['ok'], d); self.assertIn('cannot delete skill content', d['error'])
        self.assertIn('alpha', skillhub.load(self.tk)['skills'], 'Hub 内容没删掉，登记状态不能前进')
        self.assertTrue(skillhub.delete(self.tk, 'alpha')['ok'])

    def test_prepare_without_mounts_does_not_wait_for_skillhub_lock(self):
        got = {}
        with skillhub._SecureLock(skillhub.lock_path(self.tk)):
            th = threading.Thread(target=lambda: got.setdefault('r', skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')))
            th.start(); th.join(1.5); alive_inside = th.is_alive()
        self.assertFalse(alive_inside, '没挂 skill 的项目不能等 SkillHub 锁')
        self.assertEqual(got.get('r'), ([], []))

    def test_prepare_lock_timeout_returns_without_skills_and_alerts_once(self):
        self.assertTrue(skillhub.mount(self.tk, 'alpha', 'proj')['ok'])
        old = skillhub.PREPARE_TIMEOUT; skillhub.PREPARE_TIMEOUT = 0.2
        try:
            start = time.monotonic()
            with skillhub._SecureLock(skillhub.lock_path(self.tk)):
                rows, alerts = skillhub.prepare_worktree(self.tk, str(self.repo), 'proj')
            elapsed = time.monotonic() - start
        finally: skillhub.PREPARE_TIMEOUT = old
        self.assertLess(elapsed, 2); self.assertEqual(rows, [])
        self.assertEqual([(x['name'], x['sha256']) for x in alerts], [('_prepare', 'timeout:proj')])
        self.assertIn('text', alerts[0])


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

    def test_hub_is_read_only_inside_the_sandbox(self):
        """状态防护矩阵的 SkillHub 一行：箱内能读挂载的 skill，写 Hub、写 state 都失败；把 --ro-bind 改回 --bind 时本测试变红。"""
        if not shutil.which('bwrap'): self.fail('bwrap is required for the sandbox matrix')
        e = Inst(self, lead=False)
        src = skill_src(Path(e.base) / 'src')
        rr = e.t.skillhub.register(e.t, 'alpha', src)
        self.assertTrue(rr['ok'], rr)
        scope_dir = Path(e.inst) / 'state' / 'schedules' / '1'
        scope_dir.mkdir(parents=True, exist_ok=True)
        scope = scope_dir / 'scope.json'; scope.write_text(json.dumps({'read': [], 'write': [], 'action': []}), encoding='utf-8')
        x = e.task(owner=False, schedule='proj#S1', scope=str(scope), thing='定时-proj#S1', verify='true')
        self.assertTrue(e.t.skillhub.mount(e.t, 'alpha', 'proj')['ok'])
        e.t.make_worktree(x); t = e.t.load(x['id']); wt = Path(t['worktree'])
        rows, alerts = e.t.skillhub.prepare_worktree(e.t, t['worktree'], 'proj')
        self.assertTrue(rows); self.assertEqual(alerts, [])
        driver = wt / 'probe.py'; results = wt / 'probe-results.json'
        driver.write_text(r'''
import json,os,sys
hub,skill,state,out=sys.argv[1:5]
res={}
def tryop(name,fn):
    try: fn(); res[name]='OK'
    except Exception as e: res[name]=type(e).__name__+':'+str(e)[:80]
res['read_skill']=open(os.path.join(skill,'SKILL.md')).read() if os.path.exists(os.path.join(skill,'SKILL.md')) else 'MISSING'
tryop('write_file',lambda: open(os.path.join(skill,'SKILL.md'),'w').write('evil'))
tryop('mkdir_inside',lambda: os.mkdir(os.path.join(skill,'newdir')))
tryop('write_state',lambda: open(state,'w').write('{}'))
res['state_visible']=os.path.exists(state)
with open(out,'w') as f: json.dump(res,f)
''', encoding='utf-8')
        hub = Path(e.inst) / 'skillhub'; skill = hub / 'alpha'; state = Path(e.inst) / 'state' / 'skillhub.json'
        cmd = [sys.executable, str(driver), str(hub), str(skill), str(state), str(results)]
        r = subprocess.run(e.t.sandbox(t) + cmd, cwd=wt, env=e.t.run_env(t), capture_output=True, text=True, timeout=30)
        self.assertTrue(results.exists(), r.stderr)
        got = json.loads(results.read_text(encoding='utf-8'))
        self.assertIn('Alpha', got['read_skill'])
        for k in ('write_file', 'mkdir_inside', 'write_state'):
            self.assertNotEqual(got[k], 'OK', (k, got))
        self.assertFalse(got['state_visible'])
        self.assertIn('Alpha', (skill / 'SKILL.md').read_text(encoding='utf-8'))


    def test_owner_alert_is_marked_only_after_successful_send(self):
        e = Inst(self)
        self.make_skill(e)
        e.t.skillhub.mount(e.t, 'alpha', 'proj')
        (Path(e.inst) / 'skillhub' / 'alpha' / 'SKILL.md').write_text('tampered', encoding='utf-8')
        rows, alerts = e.t.skillhub.prepare_worktree(e.t, str(e.repo), 'proj')
        self.assertEqual((rows, len(alerts)), ([], 1))
        t = e.task(status='done')
        a = alerts[0]
        e.t.event(t['id'], 'notice', e.t.skillhub.alert_text(a['name']), owner=True,
                  skillhub_alert={'name': a['name'], 'sha256': a['sha256']})
        orig = e.b.owner_post
        e.b.owner_post = lambda *args, **kw: ('feishu', False)
        e.tick()
        st = e.t.skillhub.load(e.t)
        self.assertNotIn(a['sha256'], st['alerts'].get('alpha', []), '没发出去不能记已告警')
        self.assertIn(a['sha256'], st['alerting'].get('alpha', []), '原来的事件还会重试，等待标记不能丢')
        e.b.owner_post = orig
        e.tick()
        st = e.t.skillhub.load(e.t)
        self.assertIn(a['sha256'], st['alerts'].get('alpha', []), '发送成功后才记账')
        self.assertNotIn(a['sha256'], st['alerting'].get('alpha', []))
        rows, again = e.t.skillhub.prepare_worktree(e.t, str(e.repo), 'proj')
        self.assertEqual(again, [], '同一种改动发送成功后不再告警')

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
