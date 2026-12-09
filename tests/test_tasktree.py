"""任务树 MR1：因果链建根、tree/need 字段和标题校验。

Input:  test_direct.DirectBase 生成的假 IM 临时实例
Output: unittest 结果
Pos:    任务树骨架的行为测试；只断言 MR1 的结构，不碰 MR2 以后的转移、作废和移动
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_direct as TD  # noqa: E402


class TaskTreeTest(TD.DirectBase):
    def test_direct_first_words_create_need_root_and_untitled_work_node(self):
        words = '把首页改版\n第二行  两个空格'
        ev = self.say('Max：' + words)
        t = self.mine()[0]
        root = self.t.load(t['tree']['parent'])
        self.assertEqual(root['kind'], '需求')
        self.assertEqual(root['status'], 'open')
        self.assertFalse(root.get('member'))
        self.assertEqual(root['title'], '')
        self.assertTrue(root['untitled'])
        self.assertEqual(t['tree'], {'root': root['id'], 'parent': root['id'], 'depth': 1})
        self.assertEqual(t['title'], '')
        self.assertTrue(t['untitled'])
        self.assertEqual(root['need']['origin'][0]['text'], words)
        self.assertEqual(root['need']['origin'][0]['src']['message_id'], ev['message_id'])
        own = [x for x in self.t.inbox_items(t['id']) if x['kind'] == '指令'][0]
        self.assertEqual(own['text'], words)
        self.assertTrue(self.t.personal(own))
        self.assertTrue(own['src'].endswith(' o1'))
        self.assertIn(f"{self.t.ref(root)}", self.t.tree_text(root))

    def test_handoff_title_creates_named_need_root_and_work_node(self):
        words = '把首页的价格表重写一遍，别动登录页。'
        self.turns([('已经交给 Max。', [(['handoff', '--to', 'Max', '--title', '重写价格表'], '主人上周说过要对齐定价页')])])
        self.say(words)
        t = self.mine()[0]
        root = self.t.load(t['tree']['parent'])
        self.assertEqual(root['kind'], '需求')
        self.assertEqual(root['status'], 'open')
        self.assertEqual(root['title'], '重写价格表')
        self.assertEqual(root['title_source'], 'command')
        self.assertEqual(t['title'], '重写价格表')
        self.assertEqual(t['tree']['parent'], root['id'])
        self.assertEqual(root['need']['origin'][0]['text'], words)
        self.assertTrue(os.path.isfile(os.path.join(self.t.tdir(root['id']), 'rules-snap.json')))

    def test_handoff_without_or_bad_title_is_refused(self):
        words = '把首页的价格表重写一遍。'
        self.turns([('转了', [(['handoff', '--to', 'Max'], '背景')])])
        self.say(words)
        self.assertEqual(self.mine(), [])
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', words], '背景')])])
        self.say(words)
        self.assertEqual(self.mine(), [])


    def test_migrate_tree_marks_legacy_self_roots_and_parent_edges(self):
        req = {'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True}
        org = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_legacy'}
        parent = self.t.create(title='父任务', repo=self.repo, brief='b', status='done', requester=req, origin=org)
        child = self.t.create(title='子任务', repo=self.repo, brief='b', status='done', requester=req, origin=org,
                              dispatched_by={'member': 'Max', 'task': parent['id']})
        for x in (parent, child):
            self.t.update(x['id'], _force=True, _touch=False, tree=None, need=None, adds=None, kind=None)
        self.t.inbox_add(parent['id'], '小王', True, '原话补充一句')
        before = self.t.load(parent['id'])['updated']
        self.assertEqual(self.t.migrate_tree(), 2)
        p2, c2 = self.t.load(parent['id']), self.t.load(child['id'])
        self.assertEqual(p2['tree'], {'root': p2['id'], 'parent': None, 'depth': 0})
        self.assertEqual(c2['tree'], {'root': p2['id'], 'parent': p2['id'], 'depth': 1})
        self.assertTrue(p2['need']['origin_missing'])
        self.assertEqual(p2['need']['origin'], [])
        self.assertEqual(p2['adds'][-1]['text'], '原话补充一句')
        self.assertEqual(p2['updated'], before)
        path = os.path.join(self.t.tdir(parent['id']), 'task.json')
        mt = os.stat(path).st_mtime_ns
        self.assertEqual(self.t.migrate_tree(), 0)
        self.assertEqual(os.stat(path).st_mtime_ns, mt)


    def test_root_status_transitions_and_title_boundaries(self):
        root = self.t.create_need_root(self.repo, '重写价格表', '把价格表重写一遍', {'message_id': 'om_t'})
        with self.assertRaises(self.t.InvalidTransition): self.t.update(root['id'], status='approved')
        closed, err = self.t.close_need_root(root)
        self.assertTrue(closed)
        self.assertEqual(self.t.update(root['id'], status='open')['status'], 'open')
        child = self.t.create(title='做价格表', repo=self.repo, brief='b', status='approved', requester=root['requester'], origin=root['origin'],
                              tree={'parent': root['id']})
        with self.assertRaises(self.t.InvalidTransition): self.t.update(child['id'], status='open')
        words = '把首页的价格表重写一遍，别动登录页。'
        for title in (words, words[:20], '需求 abc#1', '和 Max 的对话', '收件箱续办'):
            with self.assertRaises(ValueError, msg=title):
                self.t.create(title=title, owner_text=words, repo=self.repo, brief='b', status='approved', requester=root['requester'], origin=root['origin'])
        with self.assertRaises(ValueError): self.t.create(repo=self.repo, brief='b', status='approved', requester=root['requester'], origin=root['origin'])


if __name__ == '__main__':
    unittest.main()
