"""任务的分支（#105、#106、#107）：开工基准和合并目标分开写，写的分支找不到当场退回；/task info 看全；/task diff 看改了哪些文件。
/task clean 遇到没提交的改动：拒删说人话（列文件、给两条路，不带 git 原话）；“存档后清”先存成任务分支上的存档提交再删，存不成不删。
工作区已经清过了、git 已经不认这个目录了、普通清理因为认不出的原因没办成：只说人话，不回 git 原话和完整路径；“存档后清”失败按主人排障需要带人话原因、一句 git 原话和下一步。

Input:  test_accept_flow.Inst 的临时实例（带一个有远端的 git 仓库）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from test_tasks import run_in_bash  # noqa: E402


def g(repo, *a):
    return subprocess.run(['git', '-C', str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()


class Branches(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b, self.t, self.repo = self.e.b, self.e.t, self.e.repo
        g(self.repo, 'checkout', '-q', '-b', 'feat-x')
        (self.repo / 'x.txt').write_text('x\n'); g(self.repo, 'add', 'x.txt'); g(self.repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
        g(self.repo, 'checkout', '-q', 'main')

    def d(self, **kw):
        return self.t.directive_of(dict({'title': '甲', 'repo': str(self.repo), 'text': '做甲', 'verify': 'true'}, **kw))

    def test_start_ref(self):
        self.assertEqual(self.t.start_ref(str(self.repo)), ('origin/main', ''))
        self.assertEqual(self.t.start_ref(str(self.repo), 'feat-x'), ('refs/heads/feat-x', ''))     # 没推的本地分支也能当基准
        self.assertIn('都没有', self.t.start_ref(str(self.repo), 'nope')[1])
        self.assertIn('目标分支 nope 远端没有', self.t.start_ref(str(self.repo), '', 'nope')[1])   # 不再悄悄改从主干切

    def test_dispatch_with_base_and_refusals(self):
        d = self.d(base='feat-x')
        self.assertEqual((d['base_branch'], d['target']), ('feat-x', ''))
        out = self.b.dispatch_one(self.e.ev('派'), d)
        t = [x for x in self.t.all_tasks() if x['title'] == '甲'][-1]
        self.assertEqual(t['base_branch'], 'feat-x', out)
        self.t.make_worktree(t)
        self.assertTrue(os.path.exists(os.path.join(t['worktree'], 'x.txt')))            # 从基准切出来的
        self.assertNotIn('--target', self.t.mr_cmd(self.t.load(t['id']), self.t.load(t['id']).get('base') or ''))   # 合并请求指向默认分支，不指向基准
        for kw, why in (({'base': 'nope'}, '开工基准分支 nope'), ({'target': 'nope'}, '目标分支 nope 远端没有')):
            out = self.b.dispatch_one(self.e.ev('派'), self.d(title='乙', **kw))
            self.assertIn('派活没成', str(out)); self.assertIn(why, str(out))   # 失败结果对象：显式取 str()
        self.assertIn('不合规矩', str(self.b.dispatch_one(self.e.ev('派'), self.d(title='乙', target='-x'))))   # 不合规矩的名字不悄悄当没写
        self.t.cloud_ok = lambda *a: ''
        self.assertIn('只在本机，云端看不到', str(self.b.dispatch_one(self.e.ev('派'), self.d(title='乙', base='feat-x', cloud=True))))
        self.assertFalse([x for x in self.t.all_tasks() if x['title'] == '乙'])
        t3 = self.e.task(title='戊', target='gone', status='approved', moved=True, base='origin/main')
        self.t.make_worktree(t3)                                            # 换人接手：起点分支没了也照样从任务分支接着做
        self.assertTrue(os.path.isdir(t3['worktree']))
        t2 = self.e.task(title='丙', target='gone', status='approved')
        with self.assertRaises(RuntimeError) as c: self.t.make_worktree(t2)                # 开工时分支没了：报错，不改从主干切
        self.assertIn('gone', str(c.exception))

    def test_info_and_diff(self):
        t = self.e.task(title='丁', base_branch='feat-x', status='running')
        self.t.update(t['id'], base=self.t.make_worktree(t), session_started=True); t = self.t.load(t['id'])
        info = self.b.task_detail(t, True, True, private=True)
        self.assertIn(f"工作树 `<任务工作树>/{os.path.basename(t['worktree'])}`", info)   # 给人看的路径短写
        cmd = f"cd {t['worktree']} && claude --resume {t['session_id']}"
        self.assertIn(f'终端接手：`{cmd}`', info)   # 主人私聊里给真实路径的接手命令；照字面在 bash 里执行一次（假 claude）真能跑
        self.assertEqual(run_in_bash(cmd), (0, '', [t['worktree'], t['session_id']]))
        self.assertIn('从 `feat-x` 切出，合并到 `main`', info)
        self.assertIn('分支', self.b.task_detail(t, True))
        self.assertIn(t['branch'], self.b.tasks_text([t]))                  # /tasks 一行里带分支
        w = self.t.update(t['id'], _force=True, status='waiting')
        self.assertIn(f"等{t['requester']['name']}回答", self.b.task_detail(w, True, True))
        self.t.update(t['id'], _force=True, status='running')
        wt = t['worktree']
        open(os.path.join(wt, 'b.txt'), 'w').write('1\n2\n'); g(wt, 'add', 'b.txt'); g(wt, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'a')
        open(os.path.join(wt, 'x.txt'), 'w').write('changed\n')          # 没提交的修改
        open(os.path.join(wt, 'new.txt'), 'w').write('hello\n')          # 新建没提交
        ref = self.t.ref(t)
        out = self.b.task_command(self.e.ev(f'/task diff {ref}'))
        self.assertIn('改了 3 个文件', out); self.assertIn('新增 b.txt（+2 −0）', out); self.assertIn('修改 x.txt', out); self.assertIn('new.txt（新文件，没提交）', out)
        self.assertNotIn('a.txt', out)                                     # 基准之前的不算
        d = self.b.task_command(self.e.ev(f'/task diff {ref} x.txt'))
        self.assertIn('-x', d); self.assertIn('+changed', d)
        self.assertIn('hello', self.b.task_command(self.e.ev(f'/task diff {ref} new.txt')))
        self.assertIn('没有改动', self.b.task_command(self.e.ev(f'/task diff {ref} ../etc/passwd')))
        open(os.path.join(wt, '.env'), 'w').write('KEY=sekrit\n')
        self.assertIn('.env', self.b.task_command(self.e.ev(f'/task diff {ref}')))
        out = self.b.task_command(self.e.ev(f'/task diff {ref} .env'))
        self.assertIn('不给看', out); self.assertNotIn('sekrit', out)        # 服务替人读也守凭据
        os.symlink('/etc/hostname', os.path.join(wt, 'ln.txt'))
        self.assertIn('不给看', self.b.task_command(self.e.ev(f'/task diff {ref} ln.txt')))
        self.t.remove_worktree(self.t.load(t['id']))                       # 工作树删了：按分支看提交了的
        self.assertIn('新增 b.txt', self.b.task_command(self.e.ev(f'/task diff {ref}')))


class CleanDirty(unittest.TestCase):
    """/task clean 碰上没提交的改动：拒删要说人话、给两条路，不带 git 原话和 --force；“存档后清”只有主人能用，先存档再删，存不成不删。
主人在群里只办群里派的活，私聊里派的挡回私聊、不动工作区。"""

    def setUp(self):
        self.e = A.Inst(self); self.b, self.t, self.repo = self.e.b, self.e.t, self.e.repo
        self.dirty_task()

    def dirty_task(self, **kw):
        """建一件做完的任务（缺省私聊里派的；传 chat、chat_type 换起源），工作区里改了没提交、新建没跟踪、带一个指向项目外的软链；
        接下来 clean、branch_files 这些辅助方法都认这一件。"""
        t = self.e.task(title='己', status='running', **kw)
        self.t.update(t['id'], base=self.t.make_worktree(t), session_started=True)
        self.t.update(t['id'], _force=True, status='done')
        self.task = self.t.load(t['id'])
        self.wt, self.ref, self.br = Path(self.task['worktree']), self.t.ref(self.task), self.task['branch']
        (self.wt / 'a.txt').write_text('changed\n')                     # 改了没提交
        (self.wt / 'new.txt').write_text('hello\n')                     # 新建、没跟踪
        os.symlink('/etc/hostname', self.wt / 'ln.txt')                  # 指向项目外的软链

    def clean(self, *tail, sender=A.OWNER, **ev):
        return self.b.task_command(self.e.ev(' '.join(['/task clean', self.ref, *tail]), sender=sender, **ev))

    def plain(self, out):
        """回执里不带 git 原话，也不带这次测试目录下的任何完整路径。"""
        for raw in ('fatal', 'is not a working tree', str(self.e.base)): self.assertNotIn(raw, out)

    def branch_files(self):
        return g(self.repo, 'diff-tree', '--no-commit-id', '--name-only', '-r', self.br)

    def test_dirty_worktree_is_refused_in_plain_words_with_two_ways_out(self):
        """工作区有没提交的改动：不删；回执列出头几个文件，给“让负责人提交”和“存档后清”两条路，不带 git 原话和 --force。"""
        out = self.clean()
        self.assertTrue(os.path.isdir(self.wt), out)
        for f in ('a.txt', 'new.txt', 'ln.txt'): self.assertIn(f, out)
        self.assertIn('没提交', out); self.assertIn('负责人', out)
        self.assertIn(f'/task clean {self.ref} 存档后清', out)
        self.assertNotIn('--force', out); self.assertNotIn('fatal', out)
        self.assertFalse(self.t.load(self.task['id']).get('cleaned'))

    def test_dirty_list_names_the_first_five_and_counts_the_rest(self):
        """改动很多时只列前几个，其余报个数。"""
        for i in range(7): (self.wt / f'extra{i}.txt').write_text('x\n')
        out = self.clean()
        self.assertIn('一共 10 个', out); self.assertNotIn('extra6.txt', out)

    def test_archive_then_clean_commits_everything_and_keeps_the_branch(self):
        """存档后清：改的、没跟踪的、软链都进任务分支上的一个存档提交（软链按软链自己存），然后工作树删了、分支留着，回执写短哈希。"""
        out = self.clean('存档后清')
        self.assertFalse(os.path.exists(self.wt), out)
        self.assertTrue(os.path.isfile('/etc/hostname'), '软链指的东西不动')
        sha = re.search(r'\b[0-9a-f]{7,}\b', out)
        self.assertTrue(sha, out)
        self.assertTrue(g(self.repo, 'rev-parse', self.br).startswith(sha.group(0)), out)
        self.assertIn('清理前存档', g(self.repo, 'log', '-1', '--format=%s', self.br))
        self.assertEqual('120000', g(self.repo, 'ls-tree', self.br, 'ln.txt').split()[0])
        self.assertEqual('/etc/hostname', g(self.repo, 'show', f'{self.br}:ln.txt'))
        self.assertEqual('hello', g(self.repo, 'show', f'{self.br}:new.txt'))
        self.assertEqual('changed', g(self.repo, 'show', f'{self.br}:a.txt'))
        self.assertEqual({'a.txt', 'new.txt', 'ln.txt'}, set(self.branch_files().splitlines()))
        self.assertTrue(self.t.load(self.task['id']).get('cleaned'))

    def test_archive_then_clean_is_owner_only(self):
        """同事发存档后清：看不见的任务不承认存在，不存档、不删。"""
        out = self.clean('存档后清', sender=A.MATE)
        # 主幕僚 12-14 裁定：看不见的任务统一回没有这个任务
        self.assertIn('没有这个任务', out)
        self.assertTrue(os.path.isdir(self.wt)); self.assertTrue((self.wt / 'new.txt').exists())
        self.assertEqual('', self.branch_files())

    def test_failed_archive_keeps_the_worktree_and_says_why(self):
        """存档提交没成（提交要签名、签不了）：工作区原样留着，一个文件都不丢，回执说没存成和原因。"""
        g(self.repo, 'config', 'commit.gpgsign', 'true')
        out = self.clean('存档后清')
        self.assertTrue(os.path.isdir(self.wt), out)
        self.assertEqual('hello\n', (self.wt / 'new.txt').read_text()); self.assertTrue(os.path.islink(self.wt / 'ln.txt'))
        self.assertIn('没存成', out); self.assertIn('签名', out)
        self.assertNotIn('[GNUPG', out); self.assertNotIn('--force', out)
        self.assertEqual('', self.branch_files())
        self.assertFalse(self.t.load(self.task['id']).get('cleaned'))

    def test_archive_hash_survives_a_retry_and_the_third_archive_clean(self):
        """存档提交成了、删除被换人前留下的那一份挡住：主人处理好后再发一次，回执仍带同一个存档短哈希和分支；已经清过之后再发“存档后清”，也说已经清过并带这个哈希。"""
        old = str(self.wt) + '.claude'
        g(self.repo, 'worktree', 'add', '-q', '--detach', old, 'HEAD')
        open(os.path.join(old, 'old.txt'), 'w').write('x\n')
        first = self.clean('存档后清')
        self.assertTrue(os.path.isdir(self.wt), first)
        sha = re.search(r'\b[0-9a-f]{7,}\b', first)
        self.assertTrue(sha, first)
        os.unlink(os.path.join(old, 'old.txt'))
        second = self.clean('存档后清')
        self.assertFalse(os.path.exists(self.wt), second)
        self.assertIn(sha.group(0), second, '补做删除的回执要带来之不易的存档提交短哈希')
        self.assertIn(self.br, second, '回执要分支名')
        third = self.clean('存档后清')
        self.assertIn('已经清过了', third)
        self.assertIn(sha.group(0), third, '已经清过的回执也带当时存档的短哈希')
        self.assertIn(self.br, third)

    def test_archive_refuses_to_drop_an_embedded_repository(self):
        """工作区里嵌着一个 git 仓库（它里面没提交的东西存不进存档提交）：不存、不删，回执说原因，别的改动也不动。"""
        sub = self.wt / 'nested'; sub.mkdir()
        g(sub, 'init', '-q'); (sub / 'a.txt').write_text('a\n'); g(sub, 'add', 'a.txt'); g(sub, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'n')
        out = self.clean('存档后清')
        self.assertTrue(os.path.isdir(self.wt), out); self.assertTrue((sub / 'a.txt').exists())
        self.assertIn('nested', out); self.assertIn('没存成', out)
        self.assertEqual('', self.branch_files())

    def test_archive_names_leftovers_in_the_copy_kept_before_the_switch(self):
        """换人前留下的那一份（工作树.claude）里还有没提交的改动：主工作树的改动照样存档，两份都不删，回执说清剩的是哪一份、哪些文件，不带 git 原话。"""
        old = str(self.wt) + '.claude'
        g(self.repo, 'worktree', 'add', '-q', '--detach', old, 'HEAD')
        with open(os.path.join(old, 'old.txt'), 'w') as f: f.write('x\n')
        out = self.clean('存档后清')
        self.assertTrue(os.path.isdir(self.wt) and os.path.isdir(old), out)
        self.assertIn('old.txt', out); self.assertIn('换人前', out)
        self.assertNotIn('--force', out); self.assertNotIn('fatal', out)
        self.assertEqual('hello', g(self.repo, 'show', f'{self.br}:new.txt'), '主工作树的改动存上了')

    def test_archive_refuses_a_worktree_that_left_the_task_branch(self):
        """工作树不在任务分支上（可能停在变基中途）：存档提交不会落在任务分支上，所以不存、不删。"""
        g(self.wt, 'checkout', '-q', '--detach')
        out = self.clean('存档后清')
        self.assertTrue(os.path.isdir(self.wt), out); self.assertIn('任务分支', out); self.assertIn('没存成', out)
        self.assertTrue((self.wt / 'new.txt').exists())

    def test_archive_on_a_clean_worktree_just_cleans(self):
        """没有要存的：不造存档提交，照常删工作树、留着分支。"""
        g(self.wt, 'checkout', '-q', '--', 'a.txt'); os.unlink(self.wt / 'new.txt'); os.unlink(self.wt / 'ln.txt')
        n = g(self.repo, 'rev-list', '--count', self.br)
        out = self.clean('存档后清')
        self.assertFalse(os.path.exists(self.wt), out)
        self.assertIn('工作树删了', out); self.assertNotIn('存档提交', out)
        self.assertEqual(n, g(self.repo, 'rev-list', '--count', self.br))

    def test_archive_on_a_task_that_never_started_is_refused_in_plain_words(self):
        """需求根这类没开工的任务（记录里没有分支、没有工作区）发“存档后清”：不报服务内部出错，人话拒绝说这件还没开工、没有工作区可存档。"""
        t = self.t.create_need_root(str(self.repo), '未开工', '做点什么')
        self.assertEqual('open', t['status']); self.assertNotIn('branch', t); self.assertNotIn('worktree', t)
        out = self.b.task_command(self.e.ev(f'/task clean {self.t.ref(t)} 存档后清'))
        self.assertIn('这件还没开工，没有工作区可存档', out)
        self.assertNotIn('服务内部出错', out); self.assertNotIn('没存成', out)
        self.assertEqual('open', self.t.load(t['id'])['status'], '什么都没动')

    def test_archive_then_clean_works_for_the_owner_in_a_group(self):
        """群里派的活，主人在群里发存档后清：照办，和私聊一样（只拒非主人）。"""
        self.dirty_task(chat='oc_g', chat_type='group')
        out = self.clean('存档后清', chat='oc_g', chat_type='group')
        self.assertFalse(os.path.exists(self.wt), out)
        self.assertIn('存档提交', out); self.assertIn(f'分支 {self.br} 留着', out)
        self.assertEqual({'a.txt', 'new.txt', 'ln.txt'}, set(self.branch_files().splitlines()), '改动都进了存档提交，分支留着')

    def test_archive_then_clean_in_a_group_bounces_a_private_task_to_the_private_chat(self):
        """私聊里派的活，主人在群里发存档后清：只回一句挡回私聊，不存档、不删；照它说的回到私聊再发，照常存档后清。"""
        out = self.clean('存档后清', chat='oc_g', chat_type='group')
        self.assertEqual('这件是私聊里派的，到私聊里看。', out)
        self.assertTrue(os.path.isdir(self.wt) and os.path.islink(self.wt / 'ln.txt'), out)
        self.assertEqual('', self.branch_files(), '没存档'); self.assertFalse(self.t.load(self.task['id']).get('cleaned'), '没清')
        out = self.clean('存档后清')
        self.assertFalse(os.path.exists(self.wt), out); self.assertIn('存档提交', out)

    def test_cleaning_again_after_the_worktree_is_gone_says_so_in_plain_words(self):
        """工作区清过了再发 /task clean：回一句“工作区已经清过了（分支还在）”，不再去叫 git 删、不回它的原话和完整路径。"""
        g(self.wt, 'checkout', '-q', '--', 'a.txt'); os.unlink(self.wt / 'new.txt'); os.unlink(self.wt / 'ln.txt')
        self.assertIn('工作树删了', self.clean())
        out = self.clean()
        self.assertIn(f'{self.ref} 的工作区已经清过了', out); self.assertIn(f'分支 {self.br} 还在', out)
        self.plain(out)
        self.assertTrue(g(self.repo, 'rev-parse', self.br), '分支留着'); self.assertTrue(self.t.load(self.task['id']).get('cleaned'))

    def test_cleaning_again_is_english_in_an_english_instance(self):
        """英文实例里同一句是英文。"""
        e = A.Inst(self, cfg_patch=lambda c: c.update(language='en'))
        t = e.task(title='己', status='running')
        e.t.update(t['id'], base=e.t.make_worktree(t), session_started=True)
        e.t.update(t['id'], _force=True, status='done')
        task = e.t.load(t['id']); ref, br = e.t.ref(task), task['branch']
        e.b.task_command(e.ev(f'/task clean {ref}'))
        out = e.b.task_command(e.ev(f'/task clean {ref}'))
        self.assertIn(f'{ref} has already been cleaned', out); self.assertIn(f'branch {br} is kept', out)
        self.assertNotIn('工作区', out); self.assertNotIn('fatal', out)

    def test_clean_when_git_no_longer_knows_the_directory_does_not_quote_git(self):
        """目录还在、git 已经不把它当工作树了（登记丢了）：里面可能有没提交的东西，不删；回执说人话、带任务的短名，不带 git 原话和完整路径。"""
        away = str(self.wt) + '.away'
        os.rename(self.wt, away); g(self.repo, 'worktree', 'prune'); os.rename(away, self.wt)
        out = self.clean()
        self.assertTrue(os.path.isdir(self.wt), out)
        self.assertIn(f'{self.ref} 的工作树没删', out); self.assertIn('工作树', out.split('\n')[0])
        self.plain(out)
        self.assertFalse(self.t.load(self.task['id']).get('cleaned'))

    def test_failed_archive_with_an_unknown_reason_gives_one_git_line_and_a_manual_step(self):
        """存档时 git 因为认不出的原因没办成：回执说没存成、原因认不出来，带 git 原话一句和到工作区手动处理的下一步；完整原话进决策日志，查得到。"""
        real = self.t.git
        def fake(repo, *a):
            if a and a[0] == 'add': return subprocess.CompletedProcess((), 128, '', 'fatal: some unforeseen trouble in ' + str(self.e.base) + '/tasks/x\n')
            return real(repo, *a)
        self.t.git = fake; self.addCleanup(setattr, self.t, 'git', real)
        out = self.clean('存档后清')
        self.assertTrue(os.path.isdir(self.wt), out); self.assertIn('没存成', out); self.assertIn('认不出', out)
        self.assertIn('fatal: some unforeseen trouble', out, '回执带 git 原话一句')
        self.assertIn(str(self.wt), out); self.assertIn('手动处理', out)
        self.assertNotIn('[GNUPG', out)
        self.assertIn('some unforeseen trouble', open(self.t.DECISIONS, encoding='utf-8').read())


if __name__ == '__main__':
    unittest.main()
