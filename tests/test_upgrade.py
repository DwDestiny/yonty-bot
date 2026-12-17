"""没发版的更新也看得出升到了哪：builds 次数、唯一的显示函数、升级回执从哪到哪、老记录兼容。

Input:  临时 git 仓库（0、1、20 次主线合并、浅克隆、没有 git）、test_accept_flow.Inst 生成的临时实例（假 Claude、假 IM、假 systemd）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试，内容全是虚构的
"""
import importlib.util, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases  # noqa: E402
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


I18N = load_module('t_upgrade_i18n', APP / 'i18n.py')


def git_env(home):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('FCB_', 'GIT_'))}
    env.update(HOME=str(home), GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_SYSTEM='/dev/null', LANG='C.UTF-8')
    return env


def git(repo, *args, home):
    r = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
                       capture_output=True, text=True, env=git_env(home), timeout=60)
    if r.returncode:
        raise AssertionError(f"git {' '.join(args)} 失败：{(r.stdout + r.stderr)[-300:]}")
    return r.stdout.strip()


def make_source_repo(root, home, with_app=False):
    """临时 git 仓库：一次改 VERSION 的提交，之后可加主线合并。with_app 时带一份 app、scripts 供 scaffold 用。"""
    src = Path(root) / 'src'; src.mkdir()
    git(src, 'init', '-q', '-b', 'main', home=home)
    if with_app:
        shutil.copytree(APP, src / 'app', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        (src / 'scripts').mkdir()
        for name in ('scaffold.py', 'scaffold_manifest.py'):
            shutil.copy2(ROOT / 'scripts' / name, src / 'scripts' / name)
    (src / 'VERSION').write_text('6.0.0\n', encoding='utf-8')
    git(src, 'add', '-A', home=home)
    git(src, 'commit', '-q', '-m', 'release 6.0.0', home=home)
    return src


def add_merges(src, home, n, start=1):
    """加 n 次主线合并（--no-ff，每次一个第一父提交）；不碰 VERSION。"""
    for i in range(start, start + n):
        branch = f'feature-{i}'
        git(src, 'checkout', '-q', '-b', branch, home=home)
        git(src, 'commit', '-q', '--allow-empty', '-m', f'work {i}', home=home)
        git(src, 'checkout', '-q', 'main', home=home)
        git(src, 'merge', '-q', '--no-ff', '-m', f'merge {i}', branch, home=home)


class BuildsTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.d = Path(t.name); self.home = self.d / 'home'; self.home.mkdir()
        self.up = load_module('t_upgrade_unit', APP / 'upgrade.py')
        self.upd = load_module('t_upgrade_updates', APP / 'updates.py')

    def test_zero_one_and_twenty_merges(self):
        src = make_source_repo(self.d, self.home)
        self.assertEqual((self.up.builds_of(str(src)), self.upd.builds_of(str(src))), (0, 0), 'VERSION 那次提交自己是 0')
        add_merges(src, self.home, 1)
        self.assertEqual((self.up.builds_of(str(src)), self.upd.builds_of(str(src))), (1, 1))
        add_merges(src, self.home, 19, start=2)
        self.assertEqual((self.up.builds_of(str(src)), self.upd.builds_of(str(src))), (20, 20))
        head = git(src, 'rev-parse', 'HEAD', home=self.home)
        self.assertEqual(self.up.builds_of(str(src), head), 20, '指定提交也算得出')

    def test_shallow_clone_and_missing_git_do_not_compute(self):
        src = make_source_repo(self.d, self.home)
        add_merges(src, self.home, 1)
        shallow = self.d / 'shallow'
        git(self.d, 'clone', '-q', '--depth', '1', 'file://' + str(src), str(shallow), home=self.home)
        self.assertEqual(git(shallow, 'rev-parse', '--is-shallow-repository', home=self.home), 'true')
        self.assertEqual((self.up.builds_of(str(shallow)), self.upd.builds_of(str(shallow))), (-1, -1))
        plain = self.d / 'plain'; plain.mkdir(); (plain / 'VERSION').write_text('6.0.0\n', encoding='utf-8')
        self.assertEqual(self.up.builds_of(str(plain)), -1, '源码不是仓库')
        empty = self.d / 'empty-bin'; empty.mkdir()
        old = os.environ.get('PATH')
        os.environ['PATH'] = str(empty)
        try:
            self.assertEqual(self.up.builds_of(str(src)), -1, '没有 git 也算不出来')
            self.assertEqual(self.upd.builds_of(str(src)), -1)
        finally:
            if old is None: os.environ.pop('PATH', None)
            else: os.environ['PATH'] = old

    def test_scaffold_writes_builds_zero_one_twenty_and_omits_when_uncomputable(self):
        src = make_source_repo(self.d, self.home, with_app=True)
        bin_dir = self.d / 'bin'; bin_dir.mkdir()
        git_exe = shutil.which('git')
        if git_exe: os.symlink(git_exe, bin_dir / 'git')
        work = self.home / 'work'; work.mkdir()
        cfg = json.loads((APP / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id='ou_' + '1' * 32, bot_open_id='ou_' + '2' * 32,
                   workdir=str(work), timezone='Asia/Shanghai')
        env = git_env(self.home)
        env.update(PATH=str(bin_dir), PYTHONDONTWRITEBYTECODE='1')

        def scaffold(source, inst, path_override=None):
            e = dict(env)
            if path_override is not None: e['PATH'] = path_override
            inst.mkdir(parents=True, exist_ok=True)
            (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            r = subprocess.run([sys.executable, str(Path(source) / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=e, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return json.loads((inst / 'yonty-bot.json').read_text(encoding='utf-8'))

        inst = self.d / 'inst'
        meta = scaffold(src, inst)
        self.assertEqual(meta.get('builds'), 0, '生成时记 0 次')
        add_merges(src, self.home, 1)
        meta = scaffold(src, inst)   # 升级同一条路：重跑 scaffold
        self.assertEqual(meta.get('builds'), 1)
        add_merges(src, self.home, 19, start=2)
        meta = scaffold(src, inst)
        self.assertEqual(meta.get('builds'), 20)

        shallow = self.d / 'shallow-src'
        git(self.d, 'clone', '-q', '--depth', '1', 'file://' + str(src), str(shallow), home=self.home)
        meta = scaffold(shallow, self.d / 'inst-shallow')
        self.assertNotIn('builds', meta, '浅克隆不写 builds 字段')

        no_git = self.d / 'no-git-bin'; no_git.mkdir()
        meta = scaffold(src, self.d / 'inst-nogit', path_override=str(no_git))
        self.assertNotIn('builds', meta, '没有 git 不写 builds 字段，也不拦生成')


class DisplayTest(unittest.TestCase):
    def test_version_label_zh_en_and_old_records(self):
        full = 'a66f72b26ebd16a75d722a27a84b59eb60840aec'
        cases = [
            (('6.0.0', 20, full, 'zh'), '6.0.0 之后第 20 次更新（a66f72b）'),
            (('6.0.0', 20, full, 'en'), '6.0.0 + 20 updates (a66f72b)'),
            (('6.0.0', 1, full, 'zh'), '6.0.0 之后第 1 次更新（a66f72b）'),
            (('6.0.0', 1, full, 'en'), '6.0.0 + 1 update (a66f72b)'),
            (('6.0.0', 0, full, 'zh'), '6.0.0'),
            (('6.0.0', 0, full, 'en'), '6.0.0'),
            (('6.0.0', None, full, 'zh'), '6.0.0（a66f72b）'),
            (('6.0.0', None, full, 'en'), '6.0.0 (a66f72b)'),
            (('6.0.0', None, '', 'zh'), '6.0.0'),
            (({'version': '6.0.0', 'builds': 20, 'commit': full}, None, '', 'en'), '6.0.0 + 20 updates (a66f72b)'),
        ]
        for args, want in cases:
            with self.subTest(args=args): self.assertEqual(I18N.version_label(*args), want)

    def test_updates_bot_lines_use_the_display_function_in_both_languages(self):
        upd = load_module('t_upgrade_bot_lines', APP / 'updates.py')
        upd.inst_cfg = lambda: {}
        x = {'current': '6.0.0', 'current_builds': 19, 'current_commit': '760c8b4aaaa', 'latest': '6.0.0',
             'latest_builds': 20, 'latest_commit': 'a66f72b26ebd', 'manual': '', 'wait': False, 'points': ['要点']}
        zh = upd.bot_lines(x, 'zh')[0]
        en = upd.bot_lines(x, 'en')[0]
        self.assertEqual(zh, '· yonty-bot 6.0.0 之后第 19 次更新（760c8b4） → 6.0.0 之后第 20 次更新（a66f72b）')
        self.assertEqual(en, '· yonty-bot 6.0.0 + 19 updates (760c8b4) → 6.0.0 + 20 updates (a66f72b)')


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.e = A.Inst(self)
        self.b = self.e.b
        self.o = {'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up', 'chat_type': 'p2p', 'sender_id': A.OWNER}
        self.old_meta = dict(self.b.META)

    def tearDown(self):
        self.b.META.clear(); self.b.META.update(self.old_meta)
        super().tearDown()

    def tick(self, **up):
        s = dict(status='done', origin=self.o, requested=time.time(), updated=time.time()); s.update(up)
        self.b.save(self.b.UPGRADE_FILE, s)
        n = len(self.e.sent)
        self.b.upgrade_tick()
        self.e.drain()
        return '\n'.join(str(x[2]) for x in self.e.sent[n:] if x[0] == 'reply')

    def test_chinese_receipts_from_to_and_old_record(self):
        self.b.META.update(version='6.0.0', builds=20, commit='a66f72b26ebd16a75d722a27a84b59eb60840aec')
        text = self.tick(**{'from': '6.0.0', 'from_builds': 19, 'from_commit': '760c8b4aaaa', 'to': '6.0.0',
                            'to_builds': 20, 'to_commit': 'a66f72b26ebd', 'commit': 'a66f72b26e', 'agents_probed': True})
        self.assertIn('升级好了：从 6.0.0 之后第 19 次更新（760c8b4） 升到 6.0.0 之后第 20 次更新（a66f72b）', text)
        text = self.tick(status='announce', announced=False, **{'from': '6.0.0', 'from_builds': 19, 'from_commit': '760c8b4',
                                                               'to': '6.0.0', 'to_builds': 20, 'to_commit': 'a66f72b'})
        self.assertIn('测试过了，从 6.0.0 之后第 19 次更新（760c8b4） 升到 6.0.0 之后第 20 次更新（a66f72b），马上重启', text)
        text = self.tick(status='failed', detail='坏了', **{'from': '6.0.0', 'from_builds': 19, 'from_commit': '760c8b4',
                                                           'to': '6.0.0', 'to_builds': 20, 'to_commit': 'a66f72b'})
        self.assertIn('6.0.0 之后第 20 次更新（a66f72b）', text)
        self.assertIn('这次升级：从 6.0.0 之后第 19 次更新（760c8b4） 升到 6.0.0 之后第 20 次更新（a66f72b）', text)

        # 老记录：没有 builds，只有提交号；/status、排队回执、失败回执都显示 6.0.0（a66f72b）
        self.b.META.clear(); self.b.META.update({'version': '6.0.0', 'commit': 'a66f72b26ebd16a75d722a27a84b59eb60840aec', 'source': str(ROOT)})
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('6.0.0（a66f72b）', st)
        text = self.tick(status='failed', detail='坏了')
        self.assertIn('当前服务仍是 6.0.0（a66f72b）', text)

    def test_old_upgrade_record_without_new_fields_still_reports(self):
        self.b.META.update(version='6.0.0', builds=20, commit='a66f72b26ebd16a75d722a27a84b59eb60840aec')
        text = self.tick(**{'from': '1.0.0', 'to': '1.0.1', 'commit': 'abc123', 'agents_probed': True})
        self.assertIn('升级好了：从 1.0.0 升到 1.0.1（abc123）', text)

    def test_uptodate_receipt_goes_through_up_text_and_falls_back_to_meta(self):
        """六种状态都走 _up_text：uptodate 带 to 用记录里的目标版本；没有 to 时回退 meta 的版本显示。"""
        bw = self.b._part('bridge_watch')
        self.b.META.update(version='6.0.0', builds=20, commit='a66f72b26ebd16a75d722a27a84b59eb60840aec')
        self.assertEqual(bw._up_text({'to': '6.0.0', 'to_builds': 21, 'to_commit': 'abcdef123456'}, self.b.META, 'uptodate'),
                         '已经是最新版，没动：6.0.0 之后第 21 次更新（abcdef1）。')
        self.assertEqual(bw._up_text({}, self.b.META, 'uptodate'),
                         '已经是最新版，没动：6.0.0 之后第 20 次更新（a66f72b）。')
        self.assertEqual(bw._up_text({'to': '6.0.0', 'to_builds': 21, 'to_commit': 'abcdef123456'}, {}, 'uptodate'),
                         '已经是最新版，没动：6.0.0 之后第 21 次更新（abcdef1）。')
        text = self.tick(status='uptodate')
        self.assertIn('已经是最新版，没动：6.0.0 之后第 20 次更新（a66f72b）。', text)

    def test_old_commit_comes_from_release_name_not_from_pulled_source(self):
        """旧版升级单元写的记录没有 from_commit：旧提交号先认升级前 current 指的 release 名（prev）；有人先手动 git pull 过源码时 old 等于 new，不能拿它当旧提交号。"""
        new, a66 = '2a16370bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', 'a66f72b26ebd16a75d722a27a84b59eb60840aec'
        self.b.META.update(version='6.0.0', builds=24, commit=new)
        base = {'from': '6.0.0', 'to': '6.0.0', 'to_builds': 24, 'to_commit': new, 'old': new, 'new': new, 'agents_probed': True}
        text = self.tick(**dict(base, prev='releases/0081-' + a66))
        self.assertIn('升级好了：从 6.0.0（a66f72b） 升到 6.0.0 之后第 24 次更新（2a16370）', text)
        # prev 缺或形状不对、old==new：只写版本号，不出现两个一样的提交号
        for prev in (None, '', 'current', 'releases/0081-v6.0.0', 'releases/0081-2a1637', 'releases/0081-' + new):
            text = self.tick(**dict(base, prev=prev))
            self.assertIn('升级好了：从 6.0.0 升到 6.0.0 之后第 24 次更新（2a16370）', text, repr(prev))
            self.assertEqual(text.count('2a16370'), 1, repr(prev))
        # prev 缺、old 不等于 new：用 old
        text = self.tick(**dict(base, old=a66))
        self.assertIn('升级好了：从 6.0.0（a66f72b） 升到 6.0.0 之后第 24 次更新（2a16370）', text)
        # from_commit 有值照旧优先
        text = self.tick(**dict(base, prev='releases/0081-' + a66, from_commit='760c8b4aaaa', from_builds=23))
        self.assertIn('升级好了：从 6.0.0 之后第 23 次更新（760c8b4） 升到 6.0.0 之后第 24 次更新（2a16370）', text)

    def test_cross_harness_note_only_when_upgrading_from_before_5_4_1(self):
        """跨 harness 那条说明是 5.4.1 的一次性说明：从 5.4.1 以前升上来照发并列成员；从 5.4.1、6.0.0 升上来不发，也不读成员表；旧版本读不出来的老记录照发。"""
        rows = self.b.tasks.members.rows
        try:
            for frm, want in (("5.3.2", True), ("5.4.0", True), ("5.4.1", False), ("6.0.0", False), ("old", True), ("", True)):
                calls = []
                def rows_spy(tk, strict=False, calls=calls): calls.append(tk); return [("m1", {"name": "小张", "approved": {"read": ["/shared"]}})]
                self.b.tasks.members.rows = rows_spy
                text = self.tick(**{'from': frm, 'to': '6.0.0', 'agents_probed': True})
                self.assertEqual('已批项目外权限现在跨 harness 有效' in text, want, frm)
                self.assertEqual('小张' in text, want, frm)
                self.assertEqual(bool(calls), want, frm)
            def rows_broken(tk, strict=False): raise OSError("members.json unreadable")
            self.b.tasks.members.rows = rows_broken
            text = self.tick(**{'from': '5.4.0', 'to': '6.0.0', 'agents_probed': True})
            self.assertIn('这次列不全', text)
        finally:
            self.b.tasks.members.rows = rows

    def test_english_receipts_and_status(self):
        e = A.Inst(self, cfg_patch=lambda cfg: cfg.update(language='en'))
        b = e.b
        old = dict(b.META)
        try:
            b.META.update(version='6.0.0', builds=20, commit='a66f72b26ebd')
            b.save(b.UPGRADE_FILE, dict(status='done', origin=self.o, requested=time.time(), updated=time.time(),
                                        agents_probed=True, **{'from': '6.0.0', 'from_builds': 19, 'from_commit': '760c8b4aaaa',
                                                               'to': '6.0.0', 'to_builds': 20, 'to_commit': 'a66f72b26ebd'}))
            n = len(e.sent); b.upgrade_tick(); e.drain()
            text = '\n'.join(str(x[2]) for x in e.sent[n:] if x[0] == 'reply')
            self.assertIn('Upgrade done: from 6.0.0 + 19 updates (760c8b4) to 6.0.0 + 20 updates (a66f72b).', text)
            self.assertIn('Version: 6.0.0 + 20 updates (a66f72b)', b.status_text(e.ev('/status')))
        finally:
            b.META.clear(); b.META.update(old)


if __name__ == '__main__':
    unittest.main()
