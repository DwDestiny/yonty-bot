"""验收回放（r3-7b61eb67）：主人在群里写错编号查明细，不能借“最近动过的”把私聊里发起任务的
编号、标题带进群（约定 4/5：私聊内容不进群；群里只写动词或写错编号不贴私聊清单）。

Input:  临时实例（tests/test_accept_flow.Inst；假模型、假 IM，不连真服务）
Output: unittest 结果
Pos:    tests/test_acc_whosaid61_replay.py，验收人照 verify ctl 实测写的红测试
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402


class GroupWrongRefLeakTest(unittest.TestCase):
    """2026-12-16 验收 r3-7b61eb67 实测：主人在群里发 /task proj#999、/task info proj#999、
    /why proj#999、/tree proj#999 时，回执“最近动过的”列出私聊里派的任务编号和标题。"""

    def setUp(self):
        self.e = Inst(self)
        self.t = self.e.t
        self.b = self.e.b
        self.priv = self.e.task(title='私聊标题SECRET', brief='私聊原话SECRET', owner=True)
        self.ref = self.t.ref(self.priv)

    def group_cmd(self, text):
        ev = self.e.ev(text, chat='oc_g', chat_type='group')
        return str(self.b.task_command(ev))

    def test_wrong_ref_in_group_does_not_list_private_tasks(self):
        for cmd in (f'/task proj#999', f'/task info proj#999', f'/task brief proj#999', f'/task diff proj#999',
                    f'/tree proj#999', f'/why proj#999', '/why bogus', '/task #999', '/why #999'):
            with self.subTest(cmd=cmd):
                out = self.group_cmd(cmd)
                self.assertNotIn('私聊标题SECRET', out, f'{cmd} 把私聊任务的标题带进群了：{out}')
                self.assertNotIn('私聊原话SECRET', out, f'{cmd} 把私聊任务的原话带进群了：{out}')
                self.assertNotIn(self.ref, out, f'{cmd} 把私聊任务的编号带进群了：{out}')

    def test_ambiguous_ref_in_group_counts_private_tasks_only(self):
        """撞号：两个项目都有 #N，一件是群里派的、一件是私聊里派的。群里只列群里那件，私聊的报件数；主人私聊里两件都列。"""
        num = self.t.load(self.priv['id'])['num']
        g = self.e.task(title='群里标题', brief='群里任务书', owner=True, chat='oc_g', chat_type='group')
        self.t.update(g['id'], _force=True, project='other', num=num)
        for cmd in (f'/task #{num}', f'/task info #{num}', f'/task cancel #{num}', f'/tree #{num}', f'#{num} 接着做'):
            with self.subTest(cmd=cmd):
                out = self.group_cmd(cmd)
                self.assertNotIn('私聊标题SECRET', out); self.assertNotIn(self.ref, out)
                self.assertIn('群里标题', out); self.assertIn('私聊里派的 1 件', out)
        self.assertIn('私聊标题SECRET', str(self.b.task_command(self.e.ev(f'/task #{num}'))))

    def test_wrong_ref_in_private_still_lists_recent(self):
        self.assertIn('私聊标题SECRET', str(self.b.task_command(self.e.ev('/task proj#999'))))

    def test_group_origin_task_still_visible_in_group(self):
        g = self.e.task(title='群里标题', brief='群里任务书', owner=True, chat='oc_g', chat_type='group')
        out = self.group_cmd('/task ' + self.t.ref(g))
        self.assertIn('群里标题', out)
        self.assertNotIn('私聊标题SECRET', out)


if __name__ == '__main__':
    unittest.main()
