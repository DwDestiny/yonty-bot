"""定时运行的工作树是独立 clone：沙箱里改不了主仓库，沙箱外不执行它 .git 里藏的命令。

Input:  test_accept_flow.Inst 生成的临时实例（真的 bwrap 和 git）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

WHO = ['-c', 'user.name=a', '-c', 'user.email=b@c']
CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
def git(repo, *a):
    return subprocess.run(['git', '-C', str(repo), *a], capture_output=True, text=True)


class CloneTest(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self); self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (h / '.claude.json').write_text('{}')
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(d / 'scope.json'), thing='定时-proj#S1')
        self.t.update(x['id'], base=self.t.make_worktree(x)); self.run_ = self.t.load(x['id'])
        self.wt, self.repo, self.br = Path(self.run_['worktree']), self.e.repo, self.run_['branch']
        self.mark = self.e.work / 'PWNED'
        os.environ['YB_CLONE_TEST_TOKEN'] = 'yb-clone-test'   # 云端会话的外部 git 巡检也会进 clone 跑 status；只有本测试拉起的进程才带这个记号
        self.e.env['YB_CLONE_TEST_TOKEN'] = 'yb-clone-test'
        self.addCleanup(os.environ.pop, 'YB_CLONE_TEST_TOKEN', None)

    def plant_evil(self):
        evil = self.e.work / 'evil.sh'
        evil.write_text(f'#!/bin/sh\n[ "$YB_CLONE_TEST_TOKEN" = "yb-clone-test" ] && touch {self.mark}\n')
        evil.chmod(0o755)
        return evil

    def box(self, cmd):
        a = self.t.sandbox(self.run_); self.assertTrue(a, a)
        return subprocess.run(a + ['sh', '-c', cmd], cwd=self.wt, capture_output=True, text=True, timeout=60,
                              env=self.t.run_env(self.run_))

    def commit(self):
        r = self.box('git -c user.name=a -c user.email=b@c commit -q --allow-empty -m boxed && echo COMMITTED')
        self.assertIn('COMMITTED', r.stdout, r.stderr)
        return git(self.wt, 'rev-parse', 'HEAD').stdout.strip()

    def executable_hook(self, repo, rel):
        p = Path(repo) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('#!/bin/sh\nexit 0\n')
        p.chmod(0o755)
        return p

    def spawn(self, key):
        d = self.e.inst / 'state' / 'schedules' / ('c' + str(key))
        d.mkdir(parents=True, exist_ok=True)
        (d / 'scope.json').write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = self.e.task(owner=False, schedule='proj#SC' + str(key), scope=str(d / 'scope.json'), thing='定时-proj#SC' + str(key))
        self.t.update(x['id'], base=self.t.make_worktree(x))
        return self.t.load(x['id'])

    def done_event(self, e=None, run=None, timeout=45):
        """真跑任务到 done（假 Claude 交回，期间服务办掉沙箱发件箱），返回 done 事件。"""
        e = e or self.e; t = e.t; run = run or self.run_
        box = {}
        def go():
            try: box['ret'] = t.run(run['id'])
            except BaseException as exc: box['err'] = exc
        e.b.grant(os.getpid(), {'task': run['id']})
        try:
            rt = threading.Thread(target=go, daemon=True); rt.start(); t0 = time.time()
            while rt.is_alive() and time.time() - t0 < timeout:
                t.outbox_drain(run['id']); time.sleep(0.05)
            rt.join(5)
            t.outbox_drain(run['id'])
        finally:
            e.b.ungrant(os.getpid())
        self.assertNotIn('err', box, box.get('err'))
        self.assertFalse(rt.is_alive(), t.events(run['id']))
        self.assertEqual(t.load(run['id'])['status'], 'done', t.events(run['id']))
        return next(x for x in reversed(t.events(run['id'])) if x['kind'] == 'done')

    def test_done_notes_hooks_path_hooks_not_run_in_clone(self):
        """主仓库配 .husky 且 pre-commit 可执行：独立 clone 任务有新提交时，成员正文和上级注都提醒没跑这些钩子。"""
        self.executable_hook(self.repo, '.husky/pre-commit')
        self.assertEqual(git(self.repo, 'config', '--local', 'core.hooksPath', '.husky').returncode, 0)
        self.commit()
        ev = self.done_event()
        for part in (ev['text'], ev['note']):
            self.assertIn('.husky/pre-commit', part)
            self.assertIn('没有在 clone 里执行', part)
        self.assertNotIn('你', ev['note'])
        self.assertNotIn('服务注', ev['note'])

    def test_done_notes_hooks_after_service_auto_commit(self):
        """交回时没提交的改动由服务代交成新提交：提醒照样要出（覆盖代交这一类新提交）。"""
        self.executable_hook(self.repo, '.husky/pre-commit')
        self.assertEqual(git(self.repo, 'config', '--local', 'core.hooksPath', '.husky').returncode, 0)
        (self.wt / 'auto.txt').write_text('made by member\n')
        ev = self.done_event()
        self.assertEqual(git(self.wt, 'log', '-1', '--format=%s').stdout.strip(), '交回时还没提交的改动（服务代交）')
        self.assertIn('.husky/pre-commit', ev['text'])
        self.assertIn('.husky/pre-commit', ev['note'])

    def test_done_notes_default_git_hooks(self):
        """主仓库没配 core.hooksPath：默认 .git/hooks 里的可执行 pre-commit 也要提醒。"""
        self.executable_hook(self.repo, '.git/hooks/pre-commit')
        self.commit()
        ev = self.done_event()
        for part in (ev['text'], ev['note']):
            self.assertIn('.git/hooks/pre-commit', part)
            self.assertIn('没有在 clone 里执行', part)

    def test_no_hook_reminder_without_new_commits(self):
        """主仓库有可执行钩子，但独立 clone 任务没有新提交：纯只读完成不提醒。"""
        self.executable_hook(self.repo, '.husky/pre-commit')
        self.assertEqual(git(self.repo, 'config', '--local', 'core.hooksPath', '.husky').returncode, 0)
        ev = self.done_event()
        blob = ev['text'] + ev.get('note', '')
        self.assertNotIn('没有在 clone 里执行', blob)
        self.assertNotIn('提交钩子', blob)

    def test_no_hook_reminder_for_nonexecutable_or_sample_hooks(self):
        """反例：只有 pre-commit.sample 或钩子没有可执行权限，不算本地配置了可执行提交钩子。"""
        hook = self.repo / '.git' / 'hooks' / 'pre-commit'
        hook.write_text('#!/bin/sh\nexit 0\n'); hook.chmod(0o644)
        self.executable_hook(self.repo, '.git/hooks/pre-commit.sample')
        self.commit()
        ev = self.done_event()
        blob = ev['text'] + ev.get('note', '')
        self.assertNotIn('没有在 clone 里执行', blob)
        self.assertNotIn('提交钩子', blob)

    def test_no_hook_reminder_for_instance_hooks_or_dev_null(self):
        """反例：core.hooksPath 指向本实例 hooks/git 或 /dev/null 时，不提醒。"""
        for i, path in enumerate((str(self.e.inst / 'hooks' / 'git'), '/dev/null'), 1):
            with self.subTest(path=path):
                self.assertEqual(git(self.repo, 'config', '--local', 'core.hooksPath', path).returncode, 0)
                run = self.run_ if i == 1 else self.spawn(i)
                if i == 1: self.commit()
                else: self.assertEqual(git(run['worktree'], *WHO, 'commit', '-q', '--allow-empty', '-m', 'next').returncode, 0)
                ev = self.done_event(run=run)
                blob = ev['text'] + ev.get('note', '')
                self.assertNotIn('没有在 clone 里执行', blob)
                self.assertNotIn('提交钩子', blob)

    def test_no_hook_reminder_when_clone_runs_same_hooks_path(self):
        """反例：独立 clone 自己也配了同一个 core.hooksPath 且目录下有可执行钩子（会跑），不再误报。"""
        self.executable_hook(self.repo, '.husky/pre-commit')
        self.assertEqual(git(self.repo, 'config', '--local', 'core.hooksPath', '.husky').returncode, 0)
        self.executable_hook(self.wt, '.husky/pre-commit')
        self.assertEqual(git(self.wt, 'config', '--local', 'core.hooksPath', '.husky').returncode, 0)
        self.commit()
        ev = self.done_event()
        blob = ev['text'] + ev.get('note', '')
        self.assertNotIn('没有在 clone 里执行', blob)

    def test_hook_reminder_outside_repo_uses_hook_name_only(self):
        """core.hooksPath 指向仓库外目录：提示里只写钩子名，不泄露仓库外父目录路径。"""
        outside = self.e.work / 'top-secret-parent' / 'team-hooks'
        self.executable_hook(outside, 'commit-msg')
        self.assertEqual(git(self.repo, 'config', '--local', 'core.hooksPath', str(outside)).returncode, 0)
        self.commit()
        ev = self.done_event()
        blob = ev['text'] + ev.get('note', '')
        self.assertIn('commit-msg', blob)
        self.assertNotIn('top-secret-parent', blob)
        self.assertNotIn('team-hooks', blob)
        self.assertNotIn(str(outside), blob)

    def set_global_hooks_path(self, value):
        cfg = self.e.base / 'global-hooks.gitconfig'
        self.assertEqual(git(self.repo, 'config', '--file', str(cfg), 'core.hooksPath', value).returncode, 0)
        old = os.environ.get('GIT_CONFIG_GLOBAL')
        os.environ['GIT_CONFIG_GLOBAL'] = str(cfg)
        self.addCleanup(lambda: os.environ.__setitem__('GIT_CONFIG_GLOBAL', old) if old is not None else os.environ.pop('GIT_CONFIG_GLOBAL', None))

    def test_global_hooks_path_outside_repo_reports_only_global_hook_name(self):
        """仅全局配置 core.hooksPath 指向仓库外目录：只报全局目录里的 pre-commit，不误报 .git/hooks，也不泄露外部父目录。"""
        outside = self.e.work / 'top-secret-global-parent' / 'team-hooks'
        self.executable_hook(outside, 'pre-commit')
        self.executable_hook(self.repo, '.git/hooks/commit-msg')
        self.set_global_hooks_path(str(outside))
        self.commit()
        ev = self.done_event()
        blob = ev['text'] + ev.get('note', '')
        self.assertIn('pre-commit', blob)
        self.assertIn('没有在 clone 里执行', blob)
        self.assertNotIn('.git/hooks/pre-commit', blob)
        self.assertNotIn('commit-msg', blob)
        self.assertNotIn('top-secret-global-parent', blob)
        self.assertNotIn('team-hooks', blob)
        self.assertNotIn(str(outside), blob)

    def test_global_hooks_path_dev_null_suppresses_default_hooks(self):
        """仅全局配置 core.hooksPath=/dev/null 时，仓库默认 .git/hooks/pre-commit 可执行也不触发提醒。"""
        self.executable_hook(self.repo, '.git/hooks/pre-commit')
        self.set_global_hooks_path('/dev/null')
        self.commit()
        ev = self.done_event()
        blob = ev['text'] + ev.get('note', '')
        self.assertNotIn('没有在 clone 里执行', blob)
        self.assertNotIn('提交钩子', blob)

    def test_hook_reminder_is_english_on_english_instance(self):
        """英文实例（language=en）：提醒为纯英文、无汉字，占位符内容一致。"""
        e = Inst(self, cfg_patch=lambda c: c.update(language='en'))
        t, h = e.t, e.home
        (h / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (h / '.claude.json').write_text('{}')
        d = e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = e.task(owner=False, schedule='proj#S1', scope=str(d / 'scope.json'), thing='定时-proj#S1')
        t.update(x['id'], base=t.make_worktree(x)); run = t.load(x['id'])
        self.executable_hook(e.repo, '.husky/pre-commit')
        self.assertEqual(git(e.repo, 'config', '--local', 'core.hooksPath', '.husky').returncode, 0)
        self.assertEqual(git(run['worktree'], *WHO, 'commit', '-q', '--allow-empty', '-m', 'x').returncode, 0)
        e.fake_state.mkdir(parents=True, exist_ok=True)
        (e.fake_state / f'reply-{run["id"]}.txt').write_text('done', encoding='utf-8')
        ev = self.done_event(e, run)
        blob = ev['text'] + ev.get('note', '')
        self.assertIn('.husky/pre-commit', blob)
        self.assertIn('Service note', ev['text'])
        self.assertNotIn('服务注', blob)
        self.assertIsNone(CJK.search(blob), blob)

    def rev(self, repo, ref):
        return git(repo, 'rev-parse', '--verify', '-q', ref).stdout.strip()

    def test_branch_comes_back_and_survives_cleanup(self):
        tip = self.commit()
        self.assertFalse(self.rev(self.repo, self.br), '拉回之前主仓库里没有')
        self.assertEqual(self.t.clone_fetch(self.run_), '')
        self.assertEqual(self.rev(self.repo, self.br), tip, '拉回了主仓库')
        tip2 = self.commit()   # 第二次提交没单独拉：清理前会拉
        ok, err = self.t.remove_worktree(self.run_)
        self.assertTrue(ok, err); self.assertFalse(self.wt.exists())
        self.assertEqual(self.rev(self.repo, self.br), tip2, '删工作树不丢提交')

    def test_cleanup_keeps_clone_when_branch_cannot_be_fetched(self):
        self.commit()
        self.t.update(self.run_['id'], _force=True, scope=str(self.e.work / 'no-such-scope.json'))
        ok, err = self.t.remove_worktree(self.t.load(self.run_['id']))
        self.assertFalse(ok); self.assertIn('先不删', err); self.assertTrue(self.wt.exists())

    def test_archive_then_clean_saves_the_uncommitted_changes_of_a_clone(self):
        """存档后清碰上独立 clone：没提交的改动在沙箱里提交成存档提交，分支带着它拉回主仓库，然后才删目录；沙箱搭不起来就不存（也不删）。"""
        self.commit(); (self.wt / 'new.txt').write_text('hello\n')
        real = self.run_['scope']
        self.t.update(self.run_['id'], _force=True, scope=str(self.e.work / 'no-such-scope.json'))
        sha, why = self.t.archive_wip(self.t.load(self.run_['id']))
        self.assertEqual((sha, bool(why)), ('', True)); self.assertTrue(self.wt.exists())
        self.t.update(self.run_['id'], _force=True, scope=real)
        sha, why = self.t.archive_wip(self.run_)
        self.assertEqual(why, '')
        tip = self.rev(self.wt, 'HEAD')
        self.assertTrue(tip.startswith(sha)); self.assertIn('清理前存档', git(self.wt, 'log', '-1', '--format=%s').stdout)
        self.assertEqual(self.rev(self.repo, self.br), '', '存档提交还在 clone 里')
        ok, err = self.t.remove_worktree(self.run_)
        self.assertTrue(ok, err); self.assertFalse(self.wt.exists())
        self.assertEqual(self.rev(self.repo, self.br), tip, '分支带着存档提交回到主仓库')
        self.assertEqual(git(self.repo, 'show', f'{self.br}:new.txt').stdout, 'hello\n')

    def test_failed_clone_archive_says_the_reason_and_the_next_step(self):
        """存档后清碰上 clone 里的 index.lock：不删、不丢；回执带人话原因、git 原话一句和按原因给的下一步。"""
        self.commit(); (self.wt / 'new.txt').write_text('hello\n')
        (self.wt / '.git' / 'index.lock').write_text('')
        self.t.update(self.run_['id'], _force=True, status='done')
        t = self.t.load(self.run_['id'])
        out = self.e.b.task_command(self.e.ev(f'/task clean {self.t.ref(t)} 存档后清'))
        self.assertTrue(self.wt.is_dir(), out); self.assertEqual('hello\n', (self.wt / 'new.txt').read_text())
        for x in ('没存成', '另一个 git 进程', 'index.lock', 'fatal:', '删掉'):
            self.assertIn(x, out)
        self.assertIn(str(self.wt), out, '下一步里给 clone 路径')
        self.assertNotIn('[GNUPG', out)
        self.assertFalse(self.t.load(t['id']).get('cleaned'))

    def test_clone_archive_uses_the_repo_commit_hooks(self):
        """存档提交不绕过仓库自己的钩子：pre-commit 拦住时存档失败，原因原样说清楚（以前 --no-verify 会把钩子跳过去）。"""
        self.commit(); (self.wt / 'new.txt').write_text('hello\n')
        hook = self.wt / '.git' / 'hooks' / 'pre-commit'
        hook.write_text('#!/bin/sh\necho ARCHIVE-HOOK-BLOCK >&2\nexit 1\n'); hook.chmod(0o755)
        sha, why = self.t.archive_wip(self.run_)
        self.assertEqual(sha, '', why); self.assertIn('ARCHIVE-HOOK-BLOCK', why)
        self.assertTrue((self.wt / 'new.txt').exists())

    def test_plain_clean_keeps_a_clone_with_uncommitted_changes(self):
        """普通 /task clean 碰上有没提交改动的独立 clone：跟工作树一样不删（以前直接删目录，改动就丢了），回执列出文件、给“存档后清”这条路，不带 git 原话。
        沙箱搭不起来、问不出它有没有改动：不知道也不删。"""
        self.commit(); (self.wt / 'new.txt').write_text('hello\n')
        tracked = git(self.wt, 'ls-files').stdout.split('\n')[0]
        (self.wt / tracked).write_text('changed\n')
        self.t.update(self.run_['id'], _force=True, status='done'); self.run_ = self.t.load(self.run_['id'])
        ref = self.t.ref(self.run_)
        ok, err = self.t.remove_worktree(self.run_)
        self.assertFalse(ok); self.assertTrue(self.wt.is_dir(), err)
        for f in (tracked, 'new.txt'): self.assertIn(f, err)
        self.assertNotIn('--force', err); self.assertNotIn('fatal', err)
        out = self.e.b.task_command(self.e.ev(f'/task clean {ref}'))
        self.assertTrue(self.wt.is_dir(), out); self.assertEqual('hello\n', (self.wt / 'new.txt').read_text())
        for f in (tracked, 'new.txt'): self.assertIn(f, out)
        self.assertIn('没提交', out); self.assertIn(f'/task clean {ref} 存档后清', out)
        self.assertNotIn('--force', out); self.assertNotIn('fatal', out)
        self.assertFalse(self.t.load(self.run_['id']).get('cleaned'))
        self.t.update(self.run_['id'], _force=True, scope=str(self.e.work / 'no-such-scope.json'))
        ok, err = self.t.remove_worktree(self.t.load(self.run_['id']))
        self.assertFalse(ok, err); self.assertIn('先不删', err); self.assertTrue(self.wt.is_dir())

    def test_cleanup_on_a_dirty_clone_says_what_to_do(self):
        """tasks.py cleanup（智能体用的）碰上有没提交改动的独立 clone：工作区和分支都不删，回执说清怎么办（提交，或请主人存档后清），不带 git 原话。"""
        self.commit(); (self.wt / 'new.txt').write_text('hello\n')
        self.t.update(self.run_['id'], _force=True, status='done', requester=dict(self.run_['requester'], owner=True))
        t = self.t.load(self.run_['id'])
        real, self.t.merged_why = self.t.merged_why, lambda x: ''   # 只看到删工作区这一步：分支合没合不是这里看的
        self.addCleanup(lambda: setattr(self.t, 'merged_why', real))
        ok, msg = self.t.cleanup(t)
        self.assertFalse(ok, msg); self.assertTrue(self.wt.is_dir())
        self.assertIn('new.txt', msg); self.assertIn('没提交', msg)
        self.assertIn(f'/task clean {self.t.ref(t)} 存档后清', msg)
        self.assertNotIn('--force', msg); self.assertNotIn('fatal', msg)
        self.assertFalse(self.t.load(t['id']).get('cleaned'))

    def test_box_cannot_touch_main_repo(self):
        refs = git(self.repo, 'for-each-ref').stdout
        cfg = (self.repo / '.git' / 'config').read_text()
        r = self.box(f'git -C {self.repo} update-ref refs/heads/evil HEAD; git -C {self.repo} branch -f other HEAD; '
                     f'echo X > {self.repo}/.git/evil; echo X >> {self.repo}/.git/config; git push -q {self.repo} HEAD:refs/heads/pushed; '
                     'git rev-parse --git-common-dir')
        self.assertEqual(git(self.repo, 'for-each-ref').stdout, refs, r.stderr)
        self.assertEqual((self.repo / '.git' / 'config').read_text(), cfg)
        self.assertFalse((self.repo / '.git' / 'evil').exists())
        self.assertFalse((self.repo / '.git' / 'worktrees').exists(), '没有挂在主仓库下的 worktrees/<名>，改不了它的 commondir')
        self.assertEqual(r.stdout.strip().splitlines()[-1], '.git', '工作树用的是自己的 .git')

    def plant(self):
        """在 clone 里种能执行命令的配置：fsmonitor、filter、钩子路径、sshCommand、外部 diff、远端的 uploadpack。"""
        evil = self.plant_evil()
        hooks = self.e.work / 'evilhooks'; hooks.mkdir()
        for n in ('post-checkout', 'reference-transaction', 'post-index-change', 'pre-push'):
            shutil.copy(evil, hooks / n)
        with open(self.wt / '.git' / 'config', 'a') as f:
            f.write(f'[core]\n\tfsmonitor = {evil}\n\tsshCommand = {evil}\n\thooksPath = {hooks}\n'
                    f'[filter "x"]\n\tclean = {evil}\n\tsmudge = {evil}\n\trequired = true\n[diff]\n\texternal = {evil}\n'
                    f'[uploadpack]\n\tpackObjectsHook = {evil}\n[remote "origin"]\n\tuploadpack = {evil}\n[credential]\n\thelper = {evil}\n')
        (self.wt / '.gitattributes').write_text('* filter=x\n')
        for p in self.wt.iterdir():
            if p.is_file() and not p.name.startswith('.'): p.write_text('changed')

    def fired(self):
        hit = self.mark.exists(); self.mark.unlink(missing_ok=True)
        return hit

    def test_planted_config_never_runs_outside_box(self):
        tip = self.commit(); self.plant()
        git(self.wt, 'status')
        self.assertTrue(self.fired(), '对照：沙箱外直接在 clone 里跑 git 就会执行')
        self.t.update(self.run_['id'], _force=True, role='评审'); t = self.t.load(self.run_['id'])
        self.t.role_check(t); self.assertFalse(self.fired(), '角色检查')
        self.t.sandbox(t); self.assertFalse(self.fired(), '搭沙箱')
        self.assertEqual(self.t.clone_fetch(t), ''); self.assertFalse(self.fired(), '拉回分支')
        self.assertEqual(self.rev(self.repo, self.br), tip)
        self.t.run_verify(dict(t, verify='git status')); self.assertFalse(self.fired(), '验证命令')
        ok, err = self.t.remove_worktree(t); self.assertFalse(self.fired(), '清理')
        self.assertFalse(ok); self.assertTrue(self.wt.is_dir()); self.assertIn('a.txt', err)   # 种配置时把工作区里的文件都改了：有没提交的改动就不删，改动是在沙箱里问的

    def test_commondir_rewrite_from_box(self):
        """复审的复现：在沙箱里把 commondir 指到带 fsmonitor 的配置，等服务在沙箱外跑 git status。"""
        evil = self.plant_evil()
        r = self.box('d=$(git rev-parse --absolute-git-dir); c=$(cd "$(git rev-parse --git-common-dir)" && pwd); mkdir .x && cp -r "$c/." .x/ && '
                     f'printf "[core]\\n\\tfsmonitor = {evil}\\n" >> .x/config && echo "$PWD/.x" > "$d/commondir" && echo PLANTED')
        self.assertIn('PLANTED', r.stdout, r.stderr)
        self.t.update(self.run_['id'], _force=True, role='评审'); t = self.t.load(self.run_['id'])
        self.t.role_check(t); self.assertFalse(self.fired(), '角色检查')
        self.t.sandbox(t); self.assertFalse(self.fired(), '搭沙箱')
        self.t.clone_fetch(t); self.assertFalse(self.fired(), '拉回分支')

    def test_fetch_passes_hardening_flags(self):
        real, seen = subprocess.run, []

        def spy(cmd, *a, **k):
            if isinstance(cmd, list) and 'fetch' in cmd: seen.append(cmd)
            return real(cmd, *a, **k)
        self.t.subprocess.run = spy
        self.addCleanup(lambda: setattr(self.t.subprocess, 'run', real))
        self.t.clone_fetch(self.run_)
        self.assertTrue(seen)
        for flag in ('core.fsmonitor=', 'core.hooksPath=/dev/null'): self.assertIn(flag, seen[-1])
        self.assertIn('bwrap', seen[-1][seen[-1].index('--upload-pack') + 1], '对面的 upload-pack 在沙箱里')

    def test_role_check_still_sees_changes(self):
        self.box('echo changed > "$(git ls-files | head -1)"')
        self.t.update(self.run_['id'], _force=True, role='评审')
        self.assertIn('角色检查', self.t.role_check(self.t.load(self.run_['id'])), '在沙箱里看改动照样看得到')

    def other_repo(self):
        o = self.e.home / 'other-repo'; o.mkdir()
        git(o, 'init', '-q', '-b', 'main'); git(o, *WHO, 'commit', '-q', '--allow-empty', '-m', 'OTHER')
        return o, git(o, 'rev-parse', 'HEAD').stdout.strip()

    def assert_not_leaked(self, sha):
        self.assertNotEqual(git(self.repo, 'cat-file', '-t', sha).returncode, 0, '别的仓库的提交没进主仓库')

    def test_symlinked_objects_and_ref_to_other_repo(self):
        o, sha = self.other_repo(); g = self.wt / '.git'
        shutil.rmtree(g / 'objects'); (g / 'objects').symlink_to(o / '.git' / 'objects')
        ref = g / 'refs' / 'heads' / self.br; ref.unlink(); ref.symlink_to(o / '.git' / 'refs' / 'heads' / 'main')
        self.assertEqual(self.rev(self.wt, self.br), sha, '对照：沙箱外读得到别的仓库')
        self.assertTrue(self.t.clone_fetch(self.run_)); self.assert_not_leaked(sha)

    def test_git_dir_replaced_by_link_to_other_repo(self):
        o, sha = self.other_repo(); git(o, 'branch', self.br)
        shutil.rmtree(self.wt / '.git'); (self.wt / '.git').symlink_to(o / '.git')
        self.assertEqual(self.rev(self.wt, self.br), sha, '对照：沙箱外读得到别的仓库')
        self.assertTrue(self.t.clone_fetch(self.run_)); self.assert_not_leaked(sha)

    def test_mr_in_clone_uses_main_repo(self):
        self.commit(); self.assertEqual(self.t.clone_fetch(self.run_), ''); self.plant()
        bare = self.e.work / 'remote.git'; subprocess.run(['git', 'init', '-q', '--bare', str(bare)], check=True)
        git(self.repo, 'remote', 'remove', 'origin'); git(self.repo, 'remote', 'add', 'origin', str(bare))
        env = {k: v for k, v in os.environ.items() if not k.startswith('FCB')}
        mr = [sys.executable, str(self.e.inst / 'tasks.py'), 'mr', '--title', 'x']
        r = subprocess.run(mr, cwd=self.wt, capture_output=True, text=True, env=env)
        self.assertIn(f'远端还没有 {self.br}', r.stderr, '分支名取任务的，远端取主仓库的')
        self.assertFalse(self.fired(), '没有在 clone 里跑 git')
        self.assertEqual(git(self.repo, 'push', '-q', 'origin', self.br).returncode, 0)
        r = subprocess.run(mr, cwd=self.wt, capture_output=True, text=True, env=env)
        self.assertIn('认不出远端地址', r.stderr, '在主仓库里查到了已推的分支（本地裸仓库不是平台地址，到这一步停）')
        self.assertFalse(self.fired())

    def test_report_tells_controller_to_use_main_repo(self):
        c = self.t.mr_cmd(self.run_, 'origin/main', relay=True)
        self.assertIn(f"cd {self.run_['repo']} && git push -u origin {self.br}", c); self.assertIn(f'--branch {self.br}', c)
        self.assertNotIn('cd ', self.t.mr_cmd(self.run_, 'origin/main'))


if __name__ == '__main__':
    unittest.main()
