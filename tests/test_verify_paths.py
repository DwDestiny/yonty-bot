"""验证命令指向主仓目录时当场退回（#94）。

Input:  tasks.verify_outside；test_accept_flow.Inst 的临时实例
Output: unittest 结果
Pos:    派活、改验证、建定时任务三处都用它；内容全是虚构的
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class VerifyOutside(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.b.tasks; self.repo = str(self.e.repo)

    def test_abs_path_into_main_repo_refused(self):
        why = self.t.verify_outside(f"test -s {self.repo}/02-方案/路线.md && echo ok", self.repo)
        self.assertIn('指向主仓目录', why); self.assertIn('02-方案/路线.md', why)

    def test_tilde_and_assignment_forms(self):
        home = os.path.expanduser('~')
        if self.repo.startswith(home):
            self.assertTrue(self.t.verify_outside('test -f ~' + self.repo[len(home):] + '/a', self.repo))
        self.assertTrue(self.t.verify_outside(f'OUT={self.repo}/dist python3 -m pytest', self.repo))

    def test_relative_and_system_paths_pass(self):
        for cmd in ('test -s 02-方案/路线.md', '/usr/bin/python3 -m unittest discover tests', 'npm test', ''):
            self.assertEqual(self.t.verify_outside(cmd, self.repo), '', cmd)


if __name__ == '__main__':
    unittest.main()
