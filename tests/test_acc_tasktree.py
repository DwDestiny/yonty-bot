"""任务树 MR1 验收：只看冻结约定的外部行为，不看实现细节。

Input:  test_direct.DirectBase 生成的假 IM 实例
Output: unittest 结果
Pos:    tests/ 下的验收测试。覆盖 MR1 的建根因果链、标题拒收、树状态和迁移；MR2 以后（移动、作废、重做）不在这里
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_direct as TD  # noqa: E402


class TasktreeAcceptance(TD.DirectBase):
    def test_owner_direct_first_need_is_verbatim_and_untitled(self):
        words = '把登录改成手机号\n第二行  保留空白'
        ev = self.say('Max：' + words)
        work = self.mine()[0]
        root = self.t.load(work['tree']['parent'])
        self.assertEqual((root['kind'], root['status'], root['title']), ('需求', 'open', ''))
        self.assertEqual(root['need']['origin'][0]['text'], words)
        self.assertEqual(root['need']['origin'][0]['src']['message_id'], ev['message_id'])
        self.assertEqual((work['tree']['root'], work['tree']['depth']), (root['id'], 1))
        self.assertNotEqual(work['title'], words[:20])

    def test_handoff_requires_structured_goal_title(self):
        self.turns([('转了', [(['handoff', '--to', 'Max'], '背景')])])
        self.say('把官网改成英文')
        self.assertEqual(self.mine(), [])
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '官网英文版'], '背景')])])
        self.say('把官网改成英文')
        work = self.mine()[0]
        root = self.t.load(work['tree']['parent'])
        self.assertEqual((root['title'], work['title']), ('官网英文版', '官网英文版'))
        self.assertTrue(os.path.isfile(os.path.join(self.t.tdir(root['id']), 'rules-snap.json')))

    def test_need_goal_validation_and_root_close_reopen(self):
        words = '把登录改成手机号。'
        self.say('Max：' + words)
        work = self.mine()[0]
        root = self.t.load(work['tree']['parent'])
        for bad in (words, '登录？', 'x', '把登录改成手机号' + '很' * 40, 'abc#1'):
            self.assertFalse(self.t.set_need_goal(root, bad)[0], bad)
        self.assertEqual(self.t.load(root['id'])['title'], '')
        ok, _ = self.t.set_need_goal(root, '登录改手机号')
        self.assertTrue(ok)
        self.assertEqual((ok['title'], ok['title_source']), ('登录改手机号', 'goal'))
        closed, err = self.t.close_need_root(ok)
        self.assertTrue(closed, err)
        self.assertEqual(self.t.load(work['id'])['status'], 'cancelled')
        self.assertEqual(self.t.update(root['id'], status='open')['status'], 'open')
        with self.assertRaises(self.t.InvalidTransition): self.t.update(root['id'], status='running')


if __name__ == '__main__':
    unittest.main()
