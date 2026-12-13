"""验收回放（fixbox-acc）：带权限范围的成员在独立 clone 里写了文件没提交就交回，服务代交不了时，回报里说清改动还在哪、怎么取。

Input: test_tasks.TaskTest 的夹具（手工搭的临时实例、假成员、建任务、跑任务）；机器上要有 bwrap（没有就跳过）
Output: unittest 结果
Pos:    tests/ 下的验收回放，只按约定写、只看交回回报和任务分支，不看实现。不联网，不跑真的 Claude。

约定（任务书 fixbox-acc 第 2 条）：带范围成员用独立 clone 的任务，交回时没提交的改动由服务代交进任务分支；
代交不了，回报里说清改动在哪、怎么取（/task clean 短名#N 存档后清）。

真机复现（2026-12-13，假模型 + 真开工）：clone 里留着一把没清的 .git/index.lock 时交回，任务 done、任务分支上没有代交提交、
notes.md 还留在 clone 里，回报正文和给上级的注里都没有一个字提到它。只借夹具：本类里定义的用例由下面的 load_tests 挑出来跑，
TaskTest 自己的用例不在这里重跑。
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_tasks as T  # noqa: E402


class CloneHandbackNoteTest(T.TaskTest):
    HB = T.TaskTest.HB

    def _run(self, extra_lines):
        body = ('open("notes.md", "w").write("clone 里做的\\n")   # 写了不提交\n' + extra_lines
                + self.HB + 'hb("done", "做完了")\n'
                'print(json.dumps({"type": "result", "result": "做完了", "is_error": False, "total_cost_usd": 0.1}))\n')
        bindir = self.fake_bin(body)
        scope = Path(self.tmp.name) / ('scope-' + uuid.uuid4().hex[:6] + '.json')
        scope.write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}), encoding='utf-8')
        n = self.new_task(scope=str(scope))
        self.run_with(bindir, n)
        t = self.t.load(n)
        self.assertEqual(t['status'], 'done', self.t.events(n))
        self.assertTrue(t.get('clone'), '这条任务应该走独立 clone')
        self.assertTrue(os.path.exists(os.path.join(t['worktree'], 'notes.md')), '改动还在 clone 的工作区里')
        return t

    def _assert_told_where_and_how(self, t, text):
        self.assertIn('代交没成', text, '代交不了时回报里要说清没代交成')
        self.assertIn('clone', text, '要说清改动还在哪个 clone 的工作区里')
        self.assertIn('/task clean ' + self.t.ref(t) + ' 存档后清', text, '要说清怎么取')

    @unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
    def test_commit_failure_is_told(self):
        """提交那一步失败（clone 的 git 配置要求签名、签不成）：任务分支上没有代交提交，回报里说清改动在哪、怎么取。"""
        git = '__import__("subprocess").run(["git", "config", '   # 假成员的脚本头只带了 json、sys、os
        t = self._run(git + '"commit.gpgsign", "true"])\n'
                      + git + '"user.signingkey", "0000000000000000000000000000000000000000"])\n')
        main = subprocess.run(['git', '-C', str(self.repo), 'show', t['branch'] + ':notes.md'], capture_output=True, text=True)
        self.assertNotEqual(main.returncode, 0, '签不成时代交没成，任务分支上不该有 notes.md')
        e = self.t.events(t['id'])[-1]
        self._assert_told_where_and_how(t, e['text'] + e.get('note', ''))

    @unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
    def test_add_failure_is_told(self):
        """添加那一步失败（clone 里留着上一条 git 命令半路被杀留下的 .git/index.lock）：任务分支上没有代交提交，
        改动还在 clone 里，回报里同样要说清改动在哪、怎么取，不能一个字不提。"""
        t = self._run('open(".git/index.lock", "w").close()\n')
        main = subprocess.run(['git', '-C', str(self.repo), 'show', t['branch'] + ':notes.md'], capture_output=True, text=True)
        self.assertNotEqual(main.returncode, 0, '代交没成，任务分支上不该有 notes.md')
        e = self.t.events(t['id'])[-1]
        self._assert_told_where_and_how(t, e['text'] + e.get('note', ''))


class PlainWorktreeHandbackNoteTest(T.TaskTest):
    """不带范围的成员在普通工作树里没提交就交回（fixbox-acc2）：服务代交按仓库自己的提交钩子走，钩子拒绝时回报里不能说「已代为提交」。"""

    def test_hook_rejection_is_told(self):
        """仓库的 pre-commit 钩子总是失败：任务分支上没有代交提交，回报里说清没代交成、改动在哪、怎么取。"""
        hooks = Path(self.repo) / '.git' / 'hooks'
        hooks.mkdir(exist_ok=True)
        hook = hooks / 'pre-commit'
        hook.write_text('#!/bin/sh\necho "pre-commit 拒绝：验收用的总是失败的钩子" >&2\nexit 1\n', encoding='utf-8')
        hook.chmod(0o755)
        body = ('open("notes.md", "w").write("工作树里做的\\n")   # 写了不提交\n'
                + self.HB + 'hb("done", "做完了")\n'
                'print(json.dumps({"type": "result", "result": "做完了", "is_error": False, "total_cost_usd": 0.1}))\n')
        bindir = self.fake_bin(body)
        n = self.new_task()
        self.run_with(bindir, n)
        t = self.t.load(n)
        self.assertEqual(t['status'], 'done', self.t.events(n))
        self.assertFalse(t.get('clone'), '这条任务应该走普通工作树')
        self.assertTrue(os.path.exists(os.path.join(t['worktree'], 'notes.md')), '改动还在工作树里')
        main = subprocess.run(['git', '-C', str(self.repo), 'show', t['branch'] + ':notes.md'], capture_output=True, text=True)
        self.assertNotEqual(main.returncode, 0, '钩子拒绝时代交没成，服务不绕钩子，任务分支上不该有 notes.md')
        e = self.t.events(t['id'])[-1]
        text = e['text'] + e.get('note', '')
        self.assertNotIn('已代为提交', text, '没提交成，回报里不能说服务已代为提交')
        self.assertIn('代交没成', text, '代交不了时回报里要说清没代交成')
        self.assertIn(t['worktree'], text, '要说清改动还在哪个工作树里')
        self.assertIn('/task clean ' + self.t.ref(t) + ' 存档后清', text, '要说清怎么取')


def load_tests(loader, standard_tests, pattern):   # 只跑本文件里写的用例：TaskTest 自己的用例在它自己的文件里跑
    cases = []
    for cls in (CloneHandbackNoteTest, PlainWorktreeHandbackNoteTest):
        names = sorted(n for n in cls.__dict__ if n.startswith('test_'))
        cases += [__name__ + '.' + cls.__name__ + '.' + n for n in names]
    return loader.loadTestsFromNames(cases)
