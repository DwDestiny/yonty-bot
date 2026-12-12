"""任务的分支（#105、#106、#107）：开工基准和合并目标分开写，写的分支找不到当场退回；/task info 看全；/task diff 看改了哪些文件。

Input:  test_accept_flow.Inst 的临时实例（带一个有远端的 git 仓库）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import os
import subprocess
import sys
import unittest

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


if __name__ == '__main__':
    unittest.main()
