"""任务树 MR1：因果链建根、tree/need 字段和标题校验；MR2：重做、换人、取消级联和收件箱四类。

Input:  test_direct.DirectBase 生成的假 IM 临时实例
Output: unittest 结果
Pos:    任务树的行为测试。TaskTreeTest 断言 MR1 的结构；TaskTreeMR2Test 断言 MR2（contract.frozen.md §4.4）：
        重做出来的新节点带什么、旧节点怎么折叠、取消时子节点和没取的收件箱条目去哪、换人换到哪；作废和移动是 MR3，不在这里
"""
import os
import sys
import json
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


class TaskTreeMR2Test(TD.DirectBase):
    """MR2 的行为：句 2、3、6、8–12、15–19（句 7 的第一条提示、句 19 的云端包等 MR4 的原件包）。"""

    def tree(self, title='重写价格表'):
        """一件有目标的需求根。返回 (根, requester, origin)。"""
        root = self.t.create_need_root(self.repo, title, '把价格表重写一遍', {'message_id': 'om_t'})
        return root, root['requester'], root['origin']

    def node(self, root, title, status='failed', brief='任务书', verify='true', member=None, parent=None, **kw):
        t = self.t.create(title=title, repo=self.repo, brief=brief, verify=verify, role='开发', requester=root['requester'], origin=root['origin'],
                          status=status, tree={'parent': (parent or root)['id']}, **({'member': member} if member else {}), **kw)
        return self.t.load(t['id'])

    def adds_texts(self, t): return [x.get('text') for x in t.get('adds') or []]

    def test_redo_copies_the_node_carries_adds_and_the_report_without_a_model(self):
        """句 6、7（数据）、15：新节点照抄 parent、root、title、brief、verify、role、member，状态排队；旧节点只多 superseded_by；
        没作废、没转走的追加逐字带过来并标来路，恢复、材料两类不带；prior 是上一份报告；假程序的调用记录没有多出来的一次。"""
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口', brief='任务书甲', verify='make test', member='Max')
        self.t.inbox_add(a['id'], '主人', True, '顺便把文案也改了', cls=self.t.NEED_CLS)
        self.t.inbox_add(a['id'], 'Max', False, '接口先只做发送验证码', upper=True, cls=self.t.INSTRUCTION_CLS)
        self.t.inbox_add(a['id'], '服务', True, '复工了，接着干', upper=True, cls=self.t.RECOVERY_CLS)
        self.t.inbox_add(a['id'], '主人', False, '[读权限 src/db/passwords.txt 的全文]', cls=self.t.MATERIAL_CLS)
        self.t.event(a['id'], 'failed', '结论：BLOCKED（接口没通）\n细节一行')
        self.t.update(a['id'], _force=True, adds=[*self.t.load(a['id'])['adds'], dict(self.t.load(a['id'])['adds'][0], n=9, text='作废的一条', void={'by': '主人', 'at': 1, 'why': '记错了'})])
        before = self.t.load(a['id'])
        calls = len(self.e.streams)
        new, err = self.t.redo_node(before, '再排一次', '主人')
        self.assertEqual(err, '')
        self.assertEqual(len(self.e.streams), calls)
        for k in ('title', 'brief', 'verify', 'role', 'member'):
            self.assertEqual(new[k], before[k], k)
        self.assertEqual(new['tree'], before['tree'])
        self.assertEqual((new['status'], new['redo_of']), ('approved', before['id']))
        old = self.t.load(before['id'])
        self.assertEqual({k: v for k, v in old.items() if k != 'superseded_by'}, {k: v for k, v in before.items() if k != 'superseded_by'})
        self.assertEqual(old['superseded_by'], new['id'])
        self.assertEqual([x['text'] for x in new['adds']], ['顺便把文案也改了', '接口先只做发送验证码'])
        self.assertEqual([x['moved_from'] for x in new['adds']], [f"{old['project']}#{old['num']} i1", f"{old['project']}#{old['num']} i2"])
        self.assertEqual([x['cls'] for x in new['adds']], [self.t.NEED_CLS, self.t.INSTRUCTION_CLS])
        self.assertTrue(new['prior']['head'].startswith('结论：BLOCKED'))
        self.assertLessEqual(len(new['prior']['text']), 600)

    def test_two_returns_along_the_redo_chain_raise_the_tier_of_the_new_node(self):
        """约定 2.13 末条：做完的任务连着退回两回自动升档，按 redo_of 的链数：做完的节点被重做算一回，够两回新节点一建就在高一档上；
        失败之后重做的不算；换过档以后从头数。"""
        root, _req, _org = self.tree()
        lost = self.node(root, '没做成的', status='failed', auto_model=True)
        self.assertEqual(self.t.redo_node(lost)[0].get('redone'), 0, '失败之后重做不算退回')
        a = self.node(root, '做完了的', status='done', auto_model=True, member='Max')
        first = self.t.redo_node(a)[0]
        self.assertEqual((first['redone'], first.get('redo_tier'), first.get('model')), (1, None, a.get('model')))
        self.t.update(first['id'], status='done', finished=1, _force=True)
        second, err = self.t.redo_node(first, '还是不行', '主人')
        self.assertEqual(err, '')
        up = self.t.next_tier(first)
        self.assertEqual((second['redo_of'], second['model'], second['effort'], second.get('escalated'), second.get('tier_ups'), second.get('redone')), (first['id'], up['model'], up['effort'], True, 1, 0))
        self.assertIn('2 回', second['redo_tier'])
        self.assertIn('高一档', self.t.redo_tier_note(second))
        self.assertEqual(self.t.redo_tier_note(first), '')

    def test_redo_is_refused_under_live_children_and_for_a_superseded_node(self):
        """句 10：旧节点下还有活着的子任务，重做被拒并说先收掉；收掉以后能重做；已经顶替过的再重做被拒。"""
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口')
        c = self.node(root, '子任务一件', status='approved', parent=a)
        new, err = self.t.redo_node(a)
        self.assertIsNone(new)
        self.assertIn(self.t.ref(c), err)
        self.assertFalse(self.t.load(a['id']).get('superseded_by'))
        self.t.update(c['id'], status='cancelled')
        new, err = self.t.redo_node(a)
        self.assertEqual(err, '')
        again, err = self.t.redo_node(a)
        self.assertIsNone(again)
        self.assertIn(self.t.ref(new), err)

    def test_cancel_cascades_to_live_children_and_names_them(self):
        """句 11：取消一个有活着的子节点的任务，子节点一起变成已取消、回执列出来；已经结束的子节点不动。"""
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口', status='running')
        live = self.node(root, '在跑的子任务', status='running', parent=a)
        done = self.node(root, '做完的子任务', status='done', parent=a)
        moved, target, stopped = self.b.cancel_task(a, '不要了')
        self.assertEqual((self.t.load(live['id'])['status'], self.t.load(done['id'])['status'], self.t.load(a['id'])['status']), ('cancelled', 'done', 'cancelled'))
        self.assertEqual(self.t.load(a['id'])['cancelled_kids'], [self.t.ref(live)])
        self.assertIn(self.t.ref(live), "\n".join(self.b.cancel_notes(a, moved, target, stopped)))
        self.assertNotIn(self.t.ref(done), "\n".join(self.b.cancel_notes(a, moved, target, stopped)))

    def redo_root_scene(self):
        root, _req, _org = self.tree()
        kids = [self.node(root, f'子任务{i}', status=st) for i, st in enumerate(('done', 'failed', 'cancelled'))]
        return root, kids

    def test_redo_root_inherits_need_and_snapshot_and_rehangs_the_children(self):
        """句 8：新根的 need 和旧根的一样、状态还是 open，rules-snap.json 逐字相同；子节点的 root 都改成新根、直接挂在旧根下的 parent 改指新根；
        子节点的状态和 updated 没变；tree 新根号列出新根和三个子节点，tree 旧根号只有旧根一行。"""
        root, kids = self.redo_root_scene()
        before = [self.t.load(k['id']) for k in kids]
        new, err = self.t.redo_node(root, '重来', '主人')
        self.assertEqual(err, '')
        old = self.t.load(root['id'])
        self.assertEqual((new['kind'], new['status'], new['redo_of'], old['superseded_by']), ('需求', 'open', root['id'], new['id']))
        self.assertEqual(new['need'], old['need'])
        def snap(t):
            with open(os.path.join(self.t.tdir(t['id']), 'rules-snap.json'), encoding='utf-8') as f: return f.read()
        self.assertEqual(snap(new), snap(old))
        for b in before:
            cur = self.t.load(b['id'])
            self.assertEqual(cur['tree'], dict(b['tree'], root=new['id'], **({'parent': new['id']} if b['tree']['parent'] == root['id'] else {})))
            self.assertEqual((cur['status'], cur['updated']), (b['status'], b['updated']))
        lines = self.t.tree_text(new).splitlines()
        self.assertEqual(len([l for l in lines if not l.lstrip().startswith('上次尝试')]), 4)   # 新根加三个子节点
        self.assertEqual(len([l for l in lines if '子任务' in l]), 3)
        self.assertEqual(lines[1].strip(), f"上次尝试 {self.t.ref(old)}：没有报告")   # 旧根折叠成一行
        self.assertEqual(len(self.t.tree_text(old).splitlines()), 1)

    def test_words_to_a_superseded_root_go_to_the_new_root(self):
        """句 9：对被顶替的旧根发 短名#R 内容，原话进了新根的 need.origin（标 moved_from），回执写着已由新根顶替。"""
        root, kids = self.redo_root_scene()
        new, err = self.t.redo_node(root)
        self.assertEqual(err, '')
        words = '验证码用阿里云的，别自己写'
        self.say(f"{self.t.ref(self.t.load(root['id']))} {words}")
        rows = self.t.load(new['id'])['need']['origin']
        self.assertEqual([x['text'] for x in rows], ['把价格表重写一遍', words])
        self.assertTrue(rows[1]['moved_from'].startswith(self.t.ref(self.t.load(root['id'])) + ' o'))
        self.assertIn('顶替', self.said())
        self.assertEqual(len(self.t.load(root['id'])['need']['origin']), 1)

    def rescue_scene(self):
        """主负责人 Max 名下一个排队的对话轮，根是自根的工作节点（照 fix/cancel-inbox 的现场）。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        x = self.e.task(status='approved', title='排队等额度', member=m['name'], thing='main')
        self.t.update(x['id'], chat=True)
        return self.t.load(x['id']), m

    def test_cancel_moves_only_the_chain_classes_and_writes_where_they_went(self):
        """句 2、19：主人的话转走了，原节点标转去了哪一件、目标节点标来路，need 短名#N 里逐字读得到；
        授权材料留在原任务的收件箱里标 left，回执写“1 条授权材料没转”；没标 cls 的条目（升级前写进去的）和恢复类也不转，回执分开写“授权材料几条、其余几条”。"""
        x, m = self.rescue_scene()
        ref = self.t.ref(x)
        mat = '[读权限 src/db/passwords.txt 的全文：hunter2]'
        self.t.inbox_add(x['id'], '主人', True, '顺便把文案也改了', cls=self.t.NEED_CLS)
        self.t.inbox_add(x['id'], '主人', False, mat, cls=self.t.MATERIAL_CLS)
        self.t.inbox_add(x['id'], '主人', True, '升级前写进来的老条目')
        self.t.inbox_add(x['id'], '服务', True, '复工了，接着干', upper=True, cls=self.t.RECOVERY_CLS)
        self.t.inbox_add(x['id'], '主控', False, '主控留的一句话', kind='留言')   # 没分类的留言：不转（约定 4.4 第 19 句：没标 cls 的一律不转）
        self.assertEqual([a['n'] for a in self.t.load(x['id'])['adds']], [1, 3])
        moved, target, stopped = self.b.cancel_task(x, '不要了')
        self.assertEqual((moved, stopped), (1, 4))
        self.assertEqual([i['text'] for i in self.t.inbox_items(target['id'])], ['顺便把文案也改了'])
        self.assertEqual([i['n'] for i in self.t.inbox_items(x['id']) if i.get('left')], [2, 3, 4, 5])
        self.assertEqual([i['n'] for i in self.t.inbox_items(x['id']) if i.get('moved')], [1])
        said = "\n".join(self.b.cancel_notes(x, moved, target, stopped))
        self.assertIn('1 条授权材料没转', said)
        self.assertIn('其余 3 条没转', said)
        adds = {a['n']: a for a in self.t.load(x['id'])['adds']}
        self.assertEqual((adds[1]['text'], adds[1]['moved_to']), ('顺便把文案也改了', f"{self.t.ref(target)} i1"))
        self.assertNotIn('moved_to', adds[3])   # 没转走的追加不带去向：重做时照带
        self.assertEqual(self.t.load(target['id'])['adds'][0]['moved_from'], f"{ref} i1")
        view = self.t.need_view(self.t.root_task(x), node=self.t.load(x['id']))
        self.assertIn(f"{ref} i1 顺便把文案也改了（已转到 {self.t.ref(target)} i1）", view)
        self.assertIn(f"{ref} i3 升级前写进来的老条目", view)
        self.assertNotIn('主控留的一句话', view)   # 留言不进需求链
        for gone in ('复工了，接着干', 'hunter2'):
            self.assertNotIn(gone, view)

    def test_moved_add_keeps_the_same_idem(self):
        """约定 2.11：转走的条目带着原来的幂等键进目标收件箱，目标节点 adds 里添的是同 idem 的一笔、标 moved_from；原节点的 adds 标 moved_to。
        同一个幂等键已经在目标收件箱里的（同一个根下两个节点各带一条）不添重复的。"""
        x, m = self.rescue_scene()
        self.t.inbox_add(x['id'], '主人', True, '带幂等键的主人追加', idem='orig-idem-1', cls=self.t.NEED_CLS)
        self.assertEqual([a.get('idem') for a in self.t.load(x['id'])['adds']], ['orig-idem-1'], '写进来的时候 adds 里那一笔就带同一个幂等键')
        moved, target, stopped = self.b.cancel_task(x, '不要了')
        self.assertEqual((moved, stopped), (1, 0))
        inbox_hit = [i for i in self.t.inbox_items(target['id']) if i['text'] == '带幂等键的主人追加']
        adds_hit = [a for a in self.t.load(target['id'])['adds'] if a['text'] == '带幂等键的主人追加']
        self.assertEqual([i.get('idem') for i in inbox_hit], ['orig-idem-1'])
        self.assertEqual([(a.get('idem'), a['n'], a.get('moved_from')) for a in adds_hit], [('orig-idem-1', inbox_hit[0]['n'], f"{self.t.ref(x)} i1")])
        self.assertEqual([a.get('moved_to') for a in self.t.load(x['id'])['adds']], [f"{self.t.ref(target)} i{inbox_hit[0]['n']}"])
        self.assertTrue(self.t.inbox_seen(target['id'], 'orig-idem-1'), '重送同一条时按原来的键就认得出已经送到')
        y = self.t.create(title='同根的另一件', repo=self.repo, brief='任务书', verify='true', role='开发', member=m['name'], status='approved', chat=True, tree={'parent': x['id']})['id']
        self.t.inbox_add(y, '主人', True, '带幂等键的主人追加', idem='orig-idem-1', cls=self.t.NEED_CLS)
        moved, again, stopped = self.b.cancel_task(self.t.load(y), '不要了')
        self.assertEqual((moved, again['id'], stopped), (1, target['id'], 0))
        self.assertEqual(len([i for i in self.t.inbox_items(target['id']) if i.get('idem') == 'orig-idem-1']), 1, '不添重复的')
        self.assertEqual([a.get('moved_to') for a in self.t.load(y)['adds']], [f"{self.t.ref(target)} i{inbox_hit[0]['n']}"])

    def test_inbox_rescue_prefers_a_live_node_of_the_same_root(self):
        """转去哪：先在同一个根的活节点里挑，不往这个成员别的根的在跑任务里转（哪怕那个更近动过）。"""
        x, m = self.rescue_scene()
        other = self.e.task(status='approved', title='另一件需求的活', member=m['name'], thing='main')
        self.t.update(other['id'], chat=True)
        self.t.inbox_add(x['id'], '主人', True, '更早直达的指令A', cls=self.t.NEED_CLS)
        moved, target, stopped = self.b.cancel_task(x, '不要了')
        self.assertEqual((moved, stopped), (1, 0))
        self.assertNotEqual(target['id'], other['id'])
        self.assertEqual(target['tree']['root'], x['tree']['root'])
        self.assertEqual(target['title'], '')
        self.assertEqual(target['tree']['parent'], x['tree']['parent'] or x['id'])
        self.assertFalse(any('更早直达的指令A' in i['text'] for i in self.t.inbox_items(other['id'])))

    def test_upper_instruction_is_in_adds_and_recovery_and_material_are_not(self):
        """句 3：上级 instruct cls=指令，在 adds 里；卡住重跑 cls=恢复、授权材料 cls=材料 只在收件箱，need 短名#N 里没有它们。"""
        x, m = self.rescue_scene()
        self.t.inbox_add(x['id'], m['name'], False, '接口先只做发送验证码', upper=True, cls=self.t.INSTRUCTION_CLS)
        self.t.inbox_add(x['id'], '服务', True, '复工了，接着干', upper=True, cls=self.t.RECOVERY_CLS)
        self.t.inbox_add(x['id'], '主人', False, '[读权限 src/db/secret]', cls=self.t.MATERIAL_CLS)
        self.t.inbox_add(x['id'], '主人', True, '直接说的一句', cls=self.t.NEED_CLS)
        adds = self.t.load(x['id'])['adds']
        self.assertEqual([(a['n'], a['text'], a['cls']) for a in adds],
                         [(1, '接口先只做发送验证码', self.t.INSTRUCTION_CLS), (4, '直接说的一句', self.t.NEED_CLS)])
        self.assertEqual(len(self.t.inbox_items(x['id'])), 4)   # 四条都照旧进收件箱、照旧叫醒
        view = self.t.need_view(self.t.root_task(x), node=self.t.load(x['id']))
        self.assertIn('接口先只做发送验证码', view)
        self.assertNotIn('复工了，接着干', view)
        self.assertNotIn('[读权限', view)
        row = self.t.inbox_items(x['id'])[0]
        self.assertEqual({k: row[k] for k in ('n', 'who', 'owner', 'text', 'kind')}, {'n': 1, 'who': m['name'], 'owner': False, 'text': '接口先只做发送验证码', 'kind': '指令'})

    def test_reassign_switches_the_member_before_start_and_redoes_after_it(self):
        """句 12：没开工的换人只改 member，别的字段不变；不存在的成员拒。开了工的：旧节点停下，新节点给新的人，带的东西同重做。"""
        self.member('Bo')
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口', status='approved', brief='任务书甲', member='Max')
        self.t.inbox_add(a['id'], '主人', True, '顺便把文案也改了', cls=self.t.NEED_CLS)
        before = self.t.load(a['id'])
        self.say(f"/task reassign {self.t.ref(a)} --to 查无此人")
        self.assertIn('不是在岗的成员', self.said())
        self.say(f"/task reassign {self.t.ref(a)} --to Bo")
        cur = self.t.load(a['id'])
        self.assertEqual(cur['member'], 'Bo')
        self.assertEqual({k: v for k, v in cur.items() if k not in ('member', 'updated')}, {k: v for k, v in before.items() if k not in ('member', 'updated')}, '记录上只改 member')
        caught = self.t.member_caught_up(cur)   # 第一次开工前：档案、权限范围按新成员重算，新成员不顶旧身份、旧权限开工
        self.assertEqual((caught['member'], caught['profile']), ('Bo', self.t.members.profile(self.t._me(), 'Bo')))
        self.assertNotEqual(caught['profile'], before['profile'])
        self.assertEqual(self.t.load(a['id'])['profile'], caught['profile'])
        self.assertEqual(self.t.member_caught_up(self.t.load(a['id'])), self.t.load(a['id']), '只算一次')
        for k in ('title', 'brief', 'verify', 'role', 'tree', 'adds'):
            self.assertEqual(caught.get(k), before.get(k), k)
        self.t.update(a['id'], _force=True, status='running', turn=1)
        n = len(self.t.all_tasks())
        self.say(f"/task reassign {self.t.ref(a)} --to Max")
        self.assertEqual(len(self.t.all_tasks()), n + 1)
        self.assertEqual(self.t.load(a['id'])['status'], 'cancelled')
        new = next(t for t in self.t.all_tasks() if t.get('redo_of') == a['id'])
        self.assertEqual((new['member'], new['status'], new['tree'], new['title']), ('Max', 'approved', a['tree'], a['title']))
        self.assertEqual(self.adds_texts(new), ['顺便把文案也改了'])
        self.assertIn('开过工', self.said())

    def test_unstarted_reassign_launches_as_the_new_member(self):
        """句 12：没开工的换人记录上只改 member；真的开工那一步把档案、权限范围按新成员重算，新成员不顶旧身份、旧权限开工。"""
        self.member('Bo')
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口', status='approved', member='Max')
        self.say(f"/task reassign {self.t.ref(a)} --to Bo")
        self.assertEqual(self.t.load(a['id'])['profile'], a['profile'], '换人这一刻记录上只改了 member')
        self.assertEqual(self.e.cli('run', str(a['id'])).returncode, 0)   # 真跑一遍开工（tasks.py run）
        now = self.t.load(a['id'])
        self.assertEqual(now['profile'], self.t.members.profile(self.t._me(), 'Bo'))
        self.assertIn('名字：Bo', now['profile'])
        self.assertNotIn('名字：Max', now['profile'])
        with open(now['scope'], encoding='utf-8') as f: frozen = json.load(f)
        self.assertEqual(frozen.get('member'), 'Bo', '冻结的权限范围是新成员的')
        self.assertNotIn('agent_req', now, '没绑定智能体的成员：不往记录里添空的智能体字段')

    def scope_of(self, t):
        with open(t['scope'], encoding='utf-8') as f: return json.load(f)

    def scope_member(self, name, tools):
        """给成员一份带工具名单的权限范围（perms 不是 None 就是带范围的成员），照 test_perms 的写法直接改成员表。"""
        p = self.e.inst / 'state' / 'members.json'
        d = json.loads(p.read_text(encoding='utf-8'))
        d['members'][name].update(perms={'read': [], 'tools': list(tools), 'mcp': [], 'devices': [], 'actions': [], 'to': '主控'})
        p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')

    def test_unstarted_reassign_keeps_the_tasks_own_scope(self):
        """审查裁定（换人不放宽权限）：任务自带的范围（强制的、被批的）不属于哪一个成员，换了人原样保留——能力、工具名单、冻结副本都不动，
        只把交集对的成员换成新成员；换到默认成员也不换成它的默认范围。"""
        self.member('Bo')
        root, _req, _org = self.tree()
        lead = self.t.members.get(self.t._me(), 'Max')
        a = self.node(root, '只看一个文件', status='approved', member='Max', scope=self.t.members.scope_file(self.t._me(), lead, tools=['Read']))
        before = self.scope_of(a)
        self.assertEqual((a['scope_kind'], before['caps'], before['tools']), ('task', ['fs.read.file'], ['Read']))
        self.say(f"/task reassign {self.t.ref(a)} --to Bo")
        caught = self.t.member_caught_up(self.t.load(a['id']))
        after = self.scope_of(caught)
        self.assertEqual((caught['scope_kind'], caught['scope'], caught.get('scope_profile')), ('task', a['scope'], a.get('scope_profile')))
        self.assertEqual({k: after.get(k) for k in ('caps', 'tools', 'profile', 'read', 'mcp')}, {k: before.get(k) for k in ('caps', 'tools', 'profile', 'read', 'mcp')}, '冻结的范围一字不动')
        self.assertEqual(caught.get('scope_member'), 'Bo', '拿这份跟新成员当前已批的范围取交')
        self.assertEqual(self.t.members.effective_scope(self.t._me(), caught)['member'], 'Bo')

    def test_unstarted_reassign_narrows_a_member_scope_to_what_both_allow(self):
        """审查裁定：只有范围来自旧成员的才按新成员重算，并且跟原来取交，不比原来宽——带范围的换到默认成员还是原来那几项，默认的换到带范围的收成新成员那几项。"""
        for n, tools in (('Al', ['Read', 'Bash']), ('Cy', ['Read', 'Grep'])): self.member(n); self.scope_member(n, tools)
        self.member('Bo')
        root, _req, _org = self.tree()
        red = self.node(root, '改一处', status='approved', member='Al')
        wide = self.node(root, '改另一处', status='approved', member='Al')
        plain = self.node(root, '看一眼', status='approved', member='Bo')
        self.assertEqual((self.scope_of(red)['caps'], self.scope_of(plain)['caps']), (['fs.read.file', 'shell.exec'], '*'))
        for node, to in ((red, 'Cy'), (wide, 'Bo'), (plain, 'Cy')):
            self.say(f"/task reassign {self.t.ref(node)} --to {to}")
            self.t.member_caught_up(self.t.load(node['id']))
        now = {x['title']: (self.scope_of(x)['caps'], x['scope_kind'], x.get('scope_profile'), self.scope_of(x)['member']) for x in map(self.t.load, (red['id'], wide['id'], plain['id']))}
        self.assertEqual(now['改一处'], (['fs.read.file'], 'member', '', 'Cy'), '两家都有的才留：Bash 不在 Cy 的范围里')
        self.assertEqual(now['改另一处'], (['fs.read.file', 'shell.exec'], 'member', '', 'Bo'), '换到默认成员：还是 Al 那几项，不放宽成 *，也不算默认范围')
        self.assertEqual(now['看一眼'], (['fs.read.file', 'fs.search.content'], 'member', '', 'Cy'), '默认范围换到带范围的成员：收成 Cy 那几项')

    def test_started_reassign_keeps_the_tasks_own_scope_and_narrows_a_member_scope(self):
        """开了工的换人按重做建新节点，范围照同一道规矩：任务自带的原样带给新节点；来自旧成员的跟原来取交。"""
        self.member('Al'); self.scope_member('Al', ['Read', 'Bash']); self.member('Bo')
        root, _req, _org = self.tree()
        lead = self.t.members.get(self.t._me(), 'Max')
        own = self.node(root, '只看一个文件', status='running', member='Max', scope=self.t.members.scope_file(self.t._me(), lead, tools=['Read']), turn=1)
        red = self.node(root, '改一处', status='running', member='Al', turn=1)
        for node in (own, red):
            self.say(f"/task reassign {self.t.ref(node)} --to Bo")
        new = {x.get('redo_of'): x for x in self.t.all_tasks() if x.get('redo_of') in (own['id'], red['id'])}
        self.assertEqual(set(new), {own['id'], red['id']})
        a, b = new[own['id']], new[red['id']]
        self.assertEqual((a['member'], b['member'], b['status']), ('Bo', 'Bo', 'approved'))
        self.assertEqual((a['scope_kind'], a.get('scope_member'), self.scope_of(a)['caps'], self.scope_of(a)['tools']), ('task', 'Bo', ['fs.read.file'], ['Read']))
        self.assertNotEqual(a['scope'], own['scope'], '新节点带自己的一份副本')
        self.assertEqual(self.scope_of(own)['caps'], ['fs.read.file'], '旧节点的不动')
        self.assertEqual((b['scope_kind'], b.get('scope_profile'), self.scope_of(b)['caps'], self.scope_of(b)['member']), ('member', '', ['fs.read.file', 'shell.exec'], 'Bo'), '换到默认成员也不放宽')

    def test_coworker_cannot_redo_or_reassign(self):
        """句 14：不是派活人也不是主人的同事发 /task redo、/task reassign，和 /task clean 一样被拒。"""
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口')
        self.say(f"/task clean {self.t.ref(a)}", sender='ou_coworker')
        refusal = self.said()
        self.e.sent.clear()
        self.say(f"/task redo {self.t.ref(a)}", sender='ou_coworker')
        self.assertEqual(self.said(), refusal)
        self.assertFalse(self.t.load(a['id']).get('superseded_by'))
        self.e.sent.clear()
        self.say(f"/task reassign {self.t.ref(a)} --to Max", sender='ou_coworker')
        self.assertEqual(self.said(), refusal)
        self.assertFalse(self.t.load(a['id']).get('member'))
        self.say(f"/task reassign {self.t.ref(a)} --to 查无此人")
        self.assertIn('不是在岗的成员', self.said())

    def test_member_can_redo_only_inside_its_subtree_and_never_reassign(self):
        """句 13：上级成员在自己的任务里 task --do 重做，只能对自己子树里的任务；换人不行。"""
        self.member('Bo', parent='Max')
        root, _req, _org = self.tree()
        lead = self.node(root, '主负责人自己的活', status='running', member='Max')
        sub = self.node(root, '下级的活', status='failed', member='Bo', parent=lead)
        m = self.t.members.get(self.me, 'Max')
        r = self.b.member_task_ctl(m, lead, {'do': self.t.REDO_DO, 'task': self.t.ref(root)})
        self.assertEqual(r.get('ok'), None)
        r = self.b.member_task_ctl(m, lead, {'do': self.t.REDO_DO, 'task': self.t.ref(sub)})
        self.assertIn(self.t.ref(sub), r.get('ok', ''))
        self.assertTrue(self.t.load(sub['id'])['superseded_by'])
        self.assertFalse(self.t.load(root['id']).get('superseded_by'))
        r = self.b.member_task_ctl(m, lead, {'do': self.t.REASSIGN_DO, 'task': self.t.ref(sub), 'arg': 'Max'})
        self.assertIn('err', r)

    def test_superseded_nodes_fold_into_one_line_and_leave_the_lists(self):
        """句 17：/tree、/task 里被顶替的旧节点折叠成一行，不计入当前节点数；/tasks 里不再列它。"""
        root, _req, _org = self.tree()
        a = self.node(root, '补价格表接口', status='failed')
        self.t.event(a['id'], 'failed', '结论：BLOCKED（接口没通）')
        new, err = self.t.redo_node(a)
        lines = self.t.tree_text(root).splitlines()
        self.assertEqual(len([l for l in lines if not l.lstrip().startswith('上次尝试')]), 2)   # 根 + 新节点
        self.assertEqual(len(lines), 3)
        self.assertIn(f"上次尝试 {self.t.ref(a)}：结论：BLOCKED（接口没通）", lines[2])
        self.assertIn(f"重做自 {self.t.ref(a)}", self.b.task_detail(new, True))
        self.assertIn(f"已由 {self.t.ref(new)} 顶替", self.b.task_detail(self.t.load(a['id']), True))
        self.say('/tasks')
        self.assertNotIn(self.t.ref(a), self.said())


if __name__ == '__main__':
    unittest.main()
