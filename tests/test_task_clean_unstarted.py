"""未开工任务的 /task clean：没有工作区时回人话提示，不抛 KeyError 报服务内部出错；已开工任务照旧能清。

Input:  test_accept_flow.Inst 的临时实例（带一个 git 仓库；需求根和没开工的任务记录里没有 worktree/branch）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试，内容全是虚构的，不连 IM、不调真 Claude
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class TaskCleanUnstartedTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b, self.t, self.repo = self.e.b, self.e.t, self.e.repo

    def clean(self, t, *tail):
        return self.b.task_command(self.e.ev(' '.join(['/task clean', self.t.ref(t), *tail])))

    def assert_friendly(self, out):
        self.assertIn('还没开工', out)
        self.assertNotIn('服务内部出错', out)
        self.assertNotIn('KeyError', out)
        self.assertNotIn('Traceback', out)

    def test_clean_unstarted_task_without_worktree_returns_friendly_message(self):
        """需求根没有 branch/worktree 字段：普通清理和存档后清都回人话，不抛异常，任务不动。"""
        t = self.t.create_need_root(str(self.repo), '未开工', '做点什么')
        self.assertNotIn('branch', t); self.assertNotIn('worktree', t)
        for tail in ((), ('存档后清',), ('archive',)):
            out = self.clean(t, *tail)
            self.assert_friendly(out)
        self.assertEqual('open', self.t.load(t['id'])['status'], '什么都没动')

    def test_clean_task_with_branch_but_no_worktree_returns_friendly_message(self):
        """有分支但没有工作区（worktree 为空）：照样回人话，不去叫 git 删一个不存在的目录。"""
        t = self.e.task(title='没工作区', status='done')
        self.t.update(t['id'], worktree=None)
        out = self.clean(t)
        self.assert_friendly(out)
        out = self.clean(t, '存档后清')
        self.assert_friendly(out)

    def test_clean_started_task_still_removes_worktree(self):
        """正例：已开工任务照旧能清掉工作树，分支留着。"""
        t = self.e.task(title='已开工', status='approved')
        self.t.update(t['id'], base=self.t.make_worktree(t), session_started=True)
        self.t.update(t['id'], _force=True, status='done')
        t = self.t.load(t['id'])
        wt = t['worktree']
        self.assertTrue(os.path.isdir(wt))
        out = self.clean(t)
        self.assertFalse(os.path.exists(wt), out)
        self.assertIn('工作树删了', out)
        self.assertTrue(self.t.load(t['id']).get('cleaned'))


if __name__ == '__main__':
    unittest.main()
