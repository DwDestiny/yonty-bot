"""任务树 MR1：因果链建根、tree/need 字段和标题校验；MR2：重做、换人、取消级联和收件箱四类。

Input:  test_direct.DirectBase 生成的假 IM 临时实例
Output: unittest 结果
Pos:    任务树的行为测试。TaskTreeTest 断言 MR1 的结构；TaskTreeMR2Test 断言 MR2（contract.frozen.md §4.4）：
        重做出来的新节点带什么、旧节点怎么折叠、取消时子节点和没取的收件箱条目去哪、换人换到哪。
        TaskTreeMR3Test 断言 MR3（contract.frozen.md §4.5）：单纯问进度照任务树答、不建任务；直达记到当前所在的根；移动和作废
        TaskTreePackTest 断言 MR4 审查的必改 1–3 和主幕僚裁定（MR4 审查后 1、2）：提示头 [来龙去脉] 块的预算怎么分、末行加得平、云端不带本机路径
"""
import os
import re
import sys
import time
import json
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_direct as TD  # noqa: E402


class TaskTreeTest(TD.DirectBase):
    def test_task_detail_first_line_uses_the_shared_untitled_names(self):
        """/task、/task info 的首行和 /tree、/tasks 用同一个无标题名字（node_title）：没起标题的需求 / 没起标题的工作，不留尾空格；英文大小写一致。"""
        self.say('Max：把首页改版\n第二行')
        t = self.mine()[0]; root = self.t.load(t['tree']['parent'])
        for node in (root, t):
            for full in (False, True):
                with self.subTest(title=self.t.node_title(node), full=full):
                    ref = self.t.ref(node)
                    title_line = next(x for x in self.b.task_detail(node, True, full).splitlines() if x.startswith(ref + ' '))   # 对话轮第一行是“不是交付任务”的说明，标题行在后面
                    self.assertEqual(title_line, f"{ref} {self.t.node_title(node)}")
        text = self.t.i18n.TEXT
        self.assertEqual((text['tree.untitled']['en'].format(kind=text['tree.need.kind']['en']), text['tree.view.untitled_work']['en']), ('Untitled need', 'Untitled work'))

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
        self.assertEqual((self.t.node_title(root), self.t.node_title(t)), ('没起标题的需求', '没起标题的工作'), '没标题时只说一遍，不叠成“没起标题的没起标题的工作”')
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

    def test_handoff_to_a_titled_root_inherits_its_title(self):
        """挂到已有带标题的需求根：新起的工作节点继承根的目标标题，不再是无标题节点。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        first = self.mine()[0]; root = self.t.load(first['tree']['parent'])
        self.assertEqual(root['title'], '登录改成手机号')
        self.t.update(first['id'], status='running')
        self.t.update(first['id'], status='done', finished=time.time())
        self.t.update(first['id'], _force=True, _touch=False, updated=time.time() - 7200)
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '背景')])])
        self.say('验证码改用阿里云的')
        nodes = self.mine()
        self.assertEqual(len(nodes), 2, '根下没有活节点：另起一件工作节点')
        new = nodes[-1]
        self.assertEqual(new['tree']['parent'], root['id'])
        self.assertEqual(new['title'], root['title'], '工作节点继承需求根的标题')
        self.assertFalse(new.get('untitled'), '有标题的根下不再登记无标题')

    def test_handoff_to_an_untitled_root_keeps_the_untitled_work_node(self):
        """挂到已有无标题的需求根：工作节点照旧建出来，仍是无标题行为。"""
        self.say('Max：把首页改版')
        first = self.mine()[0]; root = self.t.load(first['tree']['parent'])
        self.assertEqual(root['title'], '')
        self.t.update(first['id'], status='running')
        self.t.update(first['id'], status='done', finished=time.time())
        self.t.update(first['id'], _force=True, _touch=False, updated=time.time() - 7200)
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '背景')])])
        self.say('第二件事')
        nodes = self.mine()
        self.assertEqual(len(nodes), 2)
        new = nodes[-1]
        self.assertEqual(new['tree']['parent'], root['id'])
        self.assertEqual(new['title'], '')
        self.assertTrue(new.get('untitled'))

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


class TaskTreeMR3Test(TD.DirectBase):
    """任务树 MR3（contract.frozen.md §4.5、主幕僚“MR3 开工前”裁定 1：什么算纯进度以 #213 为准，这里只改服务怎么答）。"""

    def _done_long_ago(self, t, body='首页改完了\n验证命令都过了'):
        self.t.event(t['id'], 'done', body.split('\n', 1)[0], body=body)
        self.t.update(t['id'], _force=True, status='done', finished=time.time() - 26 * 3600)
        self.t.update(t['id'], _force=True, _touch=False, updated=time.time() - 26 * 3600)

    def _root_of(self, t):
        return self.t.root_task(t)

    def test_pure_progress_with_no_live_task_is_answered_by_the_tree_and_creates_nothing(self):
        self.say('Max：把首页改版'); t = self.mine()[0]
        self._done_long_ago(t)
        n0, runs, inboxes = len(self.t.all_tasks()), len(self.e.streams), {x['id']: len(self.t.inbox_items(x['id'])) for x in self.t.all_tasks()}
        for words in ('现在做到哪了？', '怎么样了', '怎么样了？', '进度如何', 'is it done?'):
            self.e.sent.clear(); self.say('Max：' + words)
            self.assertIn(self.t.ref(t), self.said(), words)
            self.assertIn('首页改完了', self.said(), '末尾是最近一份报告的结论：' + words)
        self.assertEqual(len(self.t.all_tasks()), n0, '问进度不建任务')
        self.assertEqual(len(self.e.streams), runs, '主控的模型没被起')
        self.assertEqual({x['id']: len(self.t.inbox_items(x['id'])) for x in self.t.all_tasks()}, inboxes, '没有任何收件箱多东西')

    def test_member_with_no_task_at_all_is_told_so(self):
        n0 = len(self.t.all_tasks())
        self.say('Max：现在做到哪了？')
        self.assertEqual(len(self.t.all_tasks()), n0)
        self.assertIn('还没有任务', self.said())

    def test_mixed_question_and_instruction_reach_the_member_whole(self):
        t = self.mine()[0] if self.mine() else None
        if not t: self.say('Max：把首页改版'); t = self.mine()[0]
        self.t.update(t['id'], status='running')
        n0 = len(self.t.inbox_items(t['id']))
        # 约定第 24 句里不在主干 #213 封闭短句表的几句（做到哪了，现在／在吗）同样不放宽：整句送成员（主幕僚“MR3 开工前”裁定 1）
        words_all = ['完成了？那把文案也改了', '进度如何，顺便把验证码改成阿里云', '之前我们聊了什么', '为什么这么改？', '做到哪了，现在', '在吗', '好了吗？好的']
        for words in words_all:
            self.say('Max：' + words)
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], words_all, '整句逐字、不截不拆')
        self.assertTrue(all(self.t.personal(x) for x in got))
        self.assertEqual(len(self.mine()), 1, '没有另起任务')

    def test_direct_words_to_a_member_on_a_root_are_recorded_on_that_root(self):
        t = self.mine()[0] if self.mine() else None
        if not t: self.say('Max：把官网做成英文'); t = self.mine()[0]
        root = self._root_of(t)
        self.t.update(t['id'], status='running')
        self.assertIn(f"记到 {self.t.ref(root)} o1", self.said(), '新根：回执末尾写记到了哪')
        self.e.sent.clear()
        ev = self.say('Max：验证码改用阿里云')
        got = [x for x in self.t.inbox_items(t['id']) if x['kind'] == '指令'][-1]
        self.assertEqual(got['text'], '验证码改用阿里云'); self.assertTrue(self.t.personal(got))
        origin = self.t.load(root['id'])['need']['origin']
        self.assertEqual([x['text'] for x in origin], ['把官网做成英文', '验证码改用阿里云'])
        self.assertEqual(origin[1]['src']['message_id'], ev['message_id'])
        self.assertTrue(got['src'].endswith(' o2'), got['src'])
        self.assertNotIn('验证码改用阿里云', [x.get('text') for x in self.t.load(t['id']).get('adds') or []], '归属到根的原话只在根上存一份')
        self.assertIn(f"记到 {self.t.ref(root)} o2", self.said())

    def test_task_ref_progress_question_is_answered_by_the_tree(self):
        t = self.mine()[0] if self.mine() else None
        if not t: self.say('Max：把首页改版'); t = self.mine()[0]
        root = self._root_of(t)
        self.t.update(t['id'], status='running')
        n0, runs = len(self.t.inbox_items(t['id'])), len(self.e.streams)
        out = self.b.task_command(self.e.ev(f'{self.t.ref(t)} 怎么样了'))
        self.assertTrue(out.startswith(f'{self.t.ref(t)} 现在'), '先说问到的那一件（#213 的矩阵用例钉着回答以它的编号开头）：' + out)
        self.assertIn(self.t.ref(root), out, '再列它所在的件')
        self.assertTrue(out.rstrip().endswith('。') and ('最近一份报告' in out or '最近没有报告' in out), out)
        self.assertEqual(len(self.t.inbox_items(t['id'])), n0); self.assertEqual(len(self.e.streams), runs)

    def test_handoff_of_a_pure_progress_question_builds_nothing_and_answers_the_owner(self):
        n0 = len(self.t.all_tasks())
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '看看进度'], '背景')])])
        self.say('现在做到哪了？')
        self.assertEqual(len(self.t.all_tasks()), n0, '不建根、不建任务')
        self.assertTrue(any('还没有任务' in c for a, _, c in self.e.sent if a == 'reply'), self.e.sent[-3:])

    def test_move_and_void_keep_records_on_both_sides(self):
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        first = self.mine()[0]; r1 = self._root_of(first)
        self.assertEqual(len(self.mine()), 1, 'handoff 建成一件根和它下面的第一件工作节点')
        self._done_long_ago(first, '登录改好了')
        self.say('Max：验证码用阿里云的')   # 跨天补一句：Max 当前不在任何根上，按新根办
        r2node = self.mine()[-1]; r2 = self._root_of(r2node)
        self.assertNotEqual(r2['id'], r1['id'])
        self.assertIn(f"记到 {self.t.ref(r2)} o1", self.said())
        out = self.b.task_command(self.e.ev(f'/task move {self.t.ref(r2)} o1 {self.t.ref(r1)}'))
        self.assertIn('两处都留着记录', out, out)
        r1, r2 = self.t.load(r1['id']), self.t.load(r2['id'])
        o1, o2 = r1['need']['origin']
        self.assertEqual((o1['text'], o2['text']), ('把登录改成手机号', '验证码用阿里云的'))
        self.assertEqual(o2['moved_from'], f"{self.t.ref(r2)} o1")
        self.assertEqual(r2['need']['origin'][0]['moved_to'], f"{self.t.ref(r1)} o2")
        self.assertEqual(r2['need']['origin'][0]['text'], '验证码用阿里云的', '原处的文字还在')
        self.assertTrue(r2node['id'] != first['id'])
        rounds = [x for x in self.t.all_tasks() if (x.get('tree') or {}).get('root') == r1['id'] and x['id'] != r1['id']]
        self.assertEqual(len(rounds), 2, 'R1 下起了一轮')
        left = [x for x in self.t.inbox_items(r2node['id']) if x['kind'] == '留言']
        self.assertTrue(any('别按它办' in x['text'] for x in left), left)
        out = self.b.task_command(self.e.ev(f'/task void {self.t.ref(r1)} o2'))
        self.assertIn('已作废', out, out)
        o2 = self.t.load(r1['id'])['need']['origin'][1]
        self.assertEqual(o2['text'], '验证码用阿里云的', '作废了原文还在'); self.assertEqual(o2['void']['by'], '小王')
        tree = self.b.task_command(self.e.ev(f'/tree {self.t.ref(r1)}'))
        self.assertIn('已作废', tree); self.assertIn('把登录改成手机号', tree); self.assertIn('移自', tree)

    def test_move_new_splits_the_line_out_as_a_new_need(self):
        t = self.mine()[0] if self.mine() else None
        if not t: self.say('Max：把官网做成英文'); t = self.mine()[0]
        r1 = self._root_of(t); self.t.update(t['id'], status='running')
        self.say('Max：验证码改用阿里云')
        ok, out = self.t.need_command({'task': self.t.ref(r1), 'do': 'move', 'n': 2, 'to': 'new'})   # 主控、上级成员走的那一条（tasks.py need --do move）
        self.assertTrue(ok, out); self.assertIn('新需求', out, out)
        roots = [x for x in self.t.all_tasks() if x.get('kind') == '需求']
        self.assertEqual(len(roots), 2)
        r1 = self.t.load(r1['id']); r2 = [x for x in roots if x['id'] != r1['id']][0]
        self.assertEqual(r2['title'], ''); self.assertEqual(r2['need']['origin'][0]['text'], '验证码改用阿里云')
        self.assertEqual(r2['need']['origin'][0]['moved_from'], f"{self.t.ref(r1)} o2")
        self.assertTrue(any('别按它办' in x['text'] for x in self.t.inbox_items(t['id'])), '原在跑的节点收一条“别按它办”')
        self.assertEqual(self.t.load(t['id'])['status'], 'running', '它没有被叫醒、没有被打断')

    def test_move_new_round_carries_the_owner_line_in_its_inbox(self):
        t = self.mine()[0] if self.mine() else None
        if not t: self.say('Max：把官网做成英文'); t = self.mine()[0]
        r1 = self._root_of(t); self.t.update(t['id'], status='running')
        self.say('Max：验证码改用阿里云')
        out = self.b.task_command(self.e.ev(f'/task move {self.t.ref(r1)} o2 new'))
        self.assertIn('新需求', out, out)
        r2 = [x for x in self.t.all_tasks() if x.get('kind') == '需求' and x['id'] != r1['id']][0]
        kids = [x for x in self.t.all_tasks() if (x.get('tree') or {}).get('parent') == r2['id']]
        self.assertEqual(len(kids), 1, '新根下起了一轮')
        rows = [x for x in self.t.inbox_items(kids[0]['id']) if x['text'] == '验证码改用阿里云']
        self.assertTrue(rows and rows[-1]['owner'] and rows[-1]['cls'] == self.t.NEED_CLS, f'再起的那一轮收件箱里有带主人身份的这条指令（裁定 5）：{self.t.inbox_items(kids[0]["id"])}')
        self.assertEqual(rows[-1]['src'], f"{self.t.ref(r2)} o1", '来源指着根的原话，节点上不另抄进 adds')
        self.assertFalse([x for x in kids[0].get('adds') or [] if x.get('text') == '验证码改用阿里云'])

    def test_mid_sentence_task_ref_wins_over_member_prefix_and_talk(self):
        """句中 短名#N 优先于成员名前缀和 /talk：三种入口都进被点名的节点；成员名前缀仍按路由记号剥掉。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '第一件事'], '')])])
        self.say('先做第一件事')
        first = self.mine()[0]
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '第二件事'], '')])])
        self.say('再做第二件事')
        second = self.mine()[-1]
        want = self.t.ref(second)
        for mode, prefix, body in (
            ('plain', '', '看下 {r} 的 diff'),
            ('member_prefix', 'Max：', '再核对 {r} 的 diff'),
            ('talk', '', '还要看 {r} 的 diff'),
        ):
            if mode == 'talk': self.b.talk_set('p2p:oc_p', 'Max')
            words = body.format(r=want)
            self.say(prefix + words)
            rows = [x for x in self.t.inbox_items(second['id']) if x['text'] == words]
            self.assertTrue(rows, f'{mode} 没进被点名的节点：{self.t.inbox_items(second["id"])!r}')
            self.assertFalse([x for x in self.t.inbox_items(first['id']) if words in x['text']], mode)

    def test_mid_sentence_external_number_is_plain_text_and_keeps_its_route(self):
        """句中编号只在本实例里解析得到任务或需求根时才优先（主幕僚裁定，MR3 复审后 1）：issue#12、bug#7、订单号#123 这类解析不到的
        是普通文字，成员名前缀、/talk 照旧整句送成员，不起主控、不叫主控挂根。"""
        self.say('Max：先做第一件事')
        t = self.mine()[0]; root = self._root_of(t)
        self.t.update(t['id'], status='running')
        n0 = len(self.t.inbox_items(t['id']))
        cases = (('prefix', '帮我看下 issue#12 为什么没触发'), ('talk', '帮我看下 bug#7 为什么没触发'), ('prefix', '订单号#123 没发货，查一下'),
                 ('talk', '再看下 bug#8 为什么没触发'), ('prefix', '帮我看下 issue 12 为什么没触发'), ('talk', '帮我看下 bug 7 为什么没触发'))
        for mode, words in cases:
            self.b.talk_clear('p2p:oc_p')
            if mode == 'talk': self.b.talk_set('p2p:oc_p', 'Max')
            runs = len(self.e.streams)
            self.say(('Max：' if mode == 'prefix' else '') + words)
            self.assertEqual(len(self.e.streams), runs, f'{mode} {words!r}：解析不到的编号不是点名任务，不起主控')
        got = [x['text'] for x in self.t.inbox_items(t['id'])[n0:] if x['kind'] == '指令' and self.t.personal(x)]
        self.assertEqual(got, [w for _, w in cases], '整句逐字进成员在做的那一轮（成员名前缀照旧只当路由记号）')
        self.assertEqual([x['text'] for x in self.t.load(root['id'])['need']['origin']], ['先做第一件事'] + [w for _, w in cases], '都记在成员这件根上')

    def test_mid_sentence_ref_to_a_task_without_a_member_goes_into_that_task(self):
        """句中编号解析到不带成员的普通任务：整句也进那件任务（收件箱、adds 各一份），不交给主控。"""
        plain = self.e.task(title='普通任务', status='running')
        self.assertFalse(plain.get('member'))
        runs, words = len(self.e.streams), [f'看下 {self.t.ref(plain)} 的 diff', f'再核对 {self.t.ref(plain)} 的 diff']
        for line in words: self.say(line)
        self.assertEqual(len(self.e.streams), runs, '解析得到的编号不进主控')
        self.assertEqual([x['text'] for x in self.t.inbox_items(plain['id'])], words)
        self.assertEqual([x.get('text') for x in self.t.load(plain['id']).get('adds') or []], words)

    def test_mid_sentence_ref_to_an_ended_task_keeps_its_route(self):
        """句中编号解析到的任务已经结束（完成、失败、取消…）：不抢路由，服务不替人把它重新排队。结束了的那件接不了话，整句照原来的去向走：
        私聊里没点成员的交主控，由它用 instruct 带原因决定要不要重开；带成员名前缀的照旧送成员。开头就写 短名#N 加话的照旧直接进那件。"""
        done = self.e.task(title='做完的活', status='done')
        ref = self.t.ref(done)
        self.b.talk_clear('p2p:oc_p')
        runs = len(self.e.streams)
        self.say(f'让 {ref} 改按钮')
        self.assertEqual(len(self.e.streams), runs + 1, '结束了的任务不按句中编号优先：这句交主控')
        self.assertEqual(self.t.load(done['id'])['status'], 'done', '没被服务重新排队'); self.assertEqual(self.t.inbox_items(done['id']), [])
        runs = len(self.e.streams)
        self.say(f'Max：看下 {ref} 的 diff')
        self.assertEqual(len(self.e.streams), runs, '带成员名前缀的照旧送成员，不起主控')
        self.assertEqual(self.t.load(done['id'])['status'], 'done', '成员名前缀的也不动结束了的那件'); self.assertEqual(self.t.inbox_items(done['id']), [])
        self.say(f'{ref} 再改一下按钮')
        self.assertEqual(self.t.load(done['id'])['status'], 'approved', '开头就写 短名#N 加话：照旧直接进那件、接着干')

    def test_move_to_a_live_node_carries_the_full_owner_line(self):
        """move 到已有活节点：收件箱补的是主人原指令全文（不是截断的服务留言），带来源、主人身份并叫醒等答复的一轮。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '第一件事'], '')])])
        self.say('先做第一件事')
        first = self.mine()[0]; r1 = self._root_of(first)
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '第二件事'], '')])])
        self.say('再做第二件事')
        second = self.mine()[-1]; r2 = self._root_of(second)
        self.t.update(second['id'], status='running'); self.t.update(second['id'], status='waiting')
        words = '把按钮改成蓝色，' + '细节不要丢。' * 60
        self.t.append_need_origin(r1, words, {'message_id': 'om_move_live'}, 'idem_move_live')
        out = self.b.task_command(self.e.ev(f'/task move {self.t.ref(r1)} o2 {self.t.ref(r2)}'))
        self.assertIn('两处都留着记录', out, out)
        rows = [x for x in self.t.inbox_items(second['id']) if x.get('idem') == 'idem_move_live']
        self.assertEqual(len(rows), 1, self.t.inbox_items(second['id']))
        self.assertEqual(rows[0]['text'], words, '全文不截断')
        self.assertTrue(rows[0]['owner']); self.assertEqual(rows[0]['cls'], self.t.NEED_CLS)
        self.assertEqual(rows[0]['src'], f"{self.t.ref(r2)} o2")
        self.assertEqual(self.t.load(second['id'])['status'], 'approved', '等答复的被叫醒')

    def test_member_move_to_an_unrelated_root_is_refused(self):
        """ops need move 的权限闸门：项目主负责人能把自己这件根分出去，不能把原话挪进不归它办的已有根。"""
        self.say('Max：把官网做成英文')
        t = self.mine()[0]; root = self._root_of(t); self.t.update(t['id'], status='running')
        foreign = self.t.create_need_root(self.repo, '别的事', '别的事情原话', {'message_id': 'om_foreign'})
        req = {'task': self.t.ref(root), 'do': 'move', 'n': '1', 'to': self.t.ref(foreign)}
        out = self.b.task_cmd({'task': t['id'], 'type': 'task'}, 'need', dict(req))
        self.assertIn('err', out, out)
        self.assertEqual(len(self.t.load(foreign['id'])['need']['origin']), 1, '没挪进去')
        ok = self.b.task_cmd({'task': t['id'], 'type': 'task'}, 'need', dict(req, to='new'))
        self.assertIn('ok', ok, ok)
        self.assertTrue(self.t.load(root['id'])['need']['origin'][0].get('moved_to'), '主负责人分出自己的根能办')

    def test_undo_handoff_carries_only_the_owner_words(self):
        """/undo 后改交主控：服务说明行只给主控看，handoff 建新根时 need.origin 和成员收件箱里只有主人的原话。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        t = self.mine()[0]; root = self._root_of(t); self.t.update(t['id'], status='running')
        self.say('Max：验证码改用阿里云')
        runs = len(self.e.streams)
        self.turns([('明白了', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '改验证码登录'], '')])])
        self.say('/undo')
        self.assertEqual(len(self.e.streams), runs + 1, '作废后那一轮真的交给主控')
        roots = [x for x in self.t.all_tasks() if x.get('kind') == '需求']
        self.assertEqual(len(roots), 2, '主控把这句话建成了新根')
        new = next(x for x in roots if x['id'] != root['id'])
        self.assertEqual([x['text'] for x in new['need']['origin']], ['验证码改用阿里云'])
        same = [x for x in self.t.load(root['id'])['need']['origin'] if x['text'] == '验证码改用阿里云']
        self.assertEqual(len(same), 1, '原话不重进原来的根')
        kids = [x for x in self.t.all_tasks() if (x.get('tree') or {}).get('parent') == new['id']]
        self.assertEqual(len(kids), 1)
        rows = [x['text'] for x in self.t.inbox_items(kids[0]['id']) if x['kind'] == '指令']
        self.assertEqual(rows, ['验证码改用阿里云'], rows)

    def test_undo_voids_the_last_recorded_line_and_leaves_a_service_note(self):
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        t = self.mine()[0]; root = self._root_of(t); self.t.update(t['id'], status='running')
        self.say('Max：验证码改用阿里云'); self.e.sent.clear()
        self.turns([('收到', [])])
        self.say('/undo')
        self.assertIn('改给主控了', self.said())
        row = self.t.load(root['id'])['need']['origin'][1]
        self.assertEqual(row['text'], '验证码改用阿里云'); self.assertTrue(row.get('void'), row)
        notes = [x for x in self.t.inbox_items(t['id']) if '别按它办' in x['text']]
        self.assertTrue(notes and not notes[-1]['owner'] and '服务' in notes[-1]['who'], notes)
        self.assertEqual(self.t.load(t['id'])['status'], 'running', '它没有被叫醒、也没有被停')
        self.assertEqual(len([x for x in self.t.all_tasks() if x.get('kind') == '需求']), 1, '改交主控那一轮没有另建根')

    def test_void_withdraws_unfetched_words_and_warns_fetched_rounds(self):
        """void 后：没取的主人原话从收件箱公共读口撤掉；已经取到的，成员收到一条不叫醒的“别按它办”。"""
        self.say('Max：把官网做成英文')
        t = self.mine()[0]; root = self._root_of(t); self.t.update(t['id'], status='running')
        self.say('Max：先加扫码登录'); self.say('Max：再改错误提示')
        rows = [x for x in self.t.inbox_items(t['id']) if x['text'] in ('先加扫码登录', '再改错误提示')]
        self.assertEqual(len(rows), 2, self.t.inbox_items(t['id']))
        out = self.b.task_command(self.e.ev(f'/task void {self.t.ref(root)} o2'))
        self.assertIn('已作废', out, out)
        self.assertFalse([x for x in self.t.inbox_items(t['id']) if x['text'] == '先加扫码登录'], '没取的撤掉')
        self.assertFalse([x for x in self.t.inbox_items(t['id']) if '先加扫码登录' in x['text'] and '别按它办' in x['text']], '没取的不另发停用通知')
        hit = next(x for x in self.t.inbox_items(t['id']) if x['text'] == '再改错误提示')
        self.t.inbox_fetch(t['id'], hit['n'])
        out = self.b.task_command(self.e.ev(f'/task void {self.t.ref(root)} o3'))
        self.assertIn('已作废', out, out)
        notes = [x for x in self.t.inbox_items(t['id']) if '再改错误提示' in x['text'] and '别按它办' in x['text'] and x['kind'] == '留言']
        self.assertTrue(notes and not notes[-1]['owner'], self.t.inbox_items(t['id']))

    def test_move_and_void_refusals(self):
        t = self.mine()[0] if self.mine() else None
        if not t: self.say('Max：把官网做成英文'); t = self.mine()[0]
        r1 = self._root_of(t)
        self.assertIn('用法', self.b.task_command(self.e.ev('/task move')))
        self.assertIn('用法', self.b.task_command(self.e.ev(f'/task move {self.t.ref(r1)} o9')))
        self.assertNotIn('两处', self.b.task_command(self.e.ev(f'/task move {self.t.ref(r1)} o1 {self.t.ref(r1)}')))
        self.assertIn('没有第 9 条', self.b.task_command(self.e.ev(f'/task void {self.t.ref(r1)} o9')))
        self.assertIn('不是需求根', self.b.task_command(self.e.ev(f'/task void {self.t.ref(t)} o1')))

    def test_controller_pushing_an_unattributed_message_back_to_the_owner_is_bounced(self):
        self.turns([('请再说一遍，是指哪件事？', []), ('明白，你是要把首页改版。', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '首页改版'], '背景')])])
        self.say('把首页改版')
        said = self.said()
        self.assertNotIn('请再说一遍', said, '推回给主人的那条回复没发出去：' + said)
        self.assertIn('明白，你是要把首页改版', said)
        self.assertNotIn('记到', said, '主控转交给主人的回复不加“记到”一行（主幕僚裁定，MR3 作者第一轮后 2）')
        tail = '\n'.join(self.e.streams[0]['prompt'].splitlines()[-6:])
        self.assertTrue(any(l.startswith('[服务]') for l in tail.splitlines()), '待归属的那一轮提示末尾有 [服务] 一行：' + tail)
        roots = [x for x in self.t.all_tasks() if x.get('kind') == '需求']
        self.assertEqual([(x['title'], x['need']['origin'][0]['text']) for x in roots], [('首页改版', '把首页改版')])

    def test_pushback_check_does_not_touch_rounds_without_unattributed_words(self):
        self.turns([('请再说一遍，是指哪件事？', [])])
        self.say('主控：请再说一遍，是指哪件事？')
        self.assertIn('请再说一遍', self.said(), '“主控：”开头的一轮不退回')
        self.e.sent.clear()
        self.turns([('请再说一遍，是指哪件事？', [])])
        self.say('Max：把首页改版')   # 点到了成员：不进主控
        self.assertNotIn('请再说一遍', self.said())

    def test_handoff_to_an_existing_root_goes_to_its_live_node(self):
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        t = self.mine()[0]; root = self._root_of(t); self.t.update(t['id'], status='running')
        n0, k, r0 = len(self.t.inbox_items(t['id'])), len(self.mine()), len(self.t.all_tasks())
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '背景')])])
        self.say('验证码改用阿里云的')
        self.assertEqual(len(self.t.all_tasks()), r0, '根下有活节点：不另起一轮')
        self.assertEqual([x['text'] for x in self.t.inbox_items(t['id']) if x['kind'] == '指令' and self.t.personal(x)][-1], '验证码改用阿里云的')
        self.assertEqual([x['text'] for x in self.t.load(root['id'])['need']['origin']], ['把登录改成手机号', '验证码改用阿里云的'])
        self.assertNotIn('记到', self.said(), '主控转交的回复不多这一行（#213 的场景回放钉着主人收到的那句）')

    def test_bad_need_ref_only_goes_to_the_controller_retry_prompt(self):
        """--need 传成工作节点编号：退回提示里说“不是需求根”并指出所属需求根；第二轮改对后，主人收到的回复里不残留上一轮的报错。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        node = self.mine()[0]; root = self._root_of(node)
        self.t.update(node['id'], status='running')
        self._done_long_ago(node)
        self.e.sent.clear()
        k = len(self.e.streams)
        self.turns([('我想先挂到那件活上', [(['handoff', '--to', 'Max', '--need', self.t.ref(node)], '')]),
                    ('换到这棵根上', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '')])])
        self.say('验证码改用阿里云的')
        prompts = [s['prompt'] for s in self.e.streams[k:]]
        self.assertEqual(len(prompts), 2, '第一轮被拒，重写一轮办成')
        retry = [x for x in prompts if '不是需求根' in x]
        self.assertEqual(len(retry), 1, '退回提示里说了“不是需求根”')
        self.assertIn(self.t.ref(root), retry[0], '内部回执顺带指出它所属的需求根')
        said = self.said()
        self.assertIn('换到这棵根上', said)
        self.assertNotIn('不是需求根', said); self.assertNotIn('没成', said)
        new = [x for x in self.mine() if x['id'] != node['id']]
        self.assertEqual(len(new), 1, '改对后用起的这件工作节点')
        self.assertEqual(new[0]['title'], root['title'], '新节点继承需求根标题')
        self.assertFalse(new[0].get('untitled'), '有标题的根下不再登记无标题')

    def test_handoff_existing_need_reuses_same_root_chat_and_appends_origin_once(self):
        """--need 挂已有根：根下没有活节点时复用同根最近的对话轮，原话只记一次（没有消息号也不重复追加）。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        first = self.mine()[0]; root = self._root_of(first)
        self.t.update(first['id'], status='running')
        self.t.update(first['id'], status='done', finished=time.time())
        ev = self.e.ev('验证码改用阿里云的'); ev['message_id'] = ''
        info = self.b.member_info(ev)
        self.assertFalse(info.get('message_id'))
        st, t2, msg = self.t.members.deliver(self.t._me(), 'Max', '验证码改用阿里云的', info, handoff=True, need=self.t.ref(root))
        self.assertEqual((st, t2['id']), ('resumed', first['id']), msg)
        self.assertEqual(len(self.mine()), 1, '同根最近的对话轮复用，不另起工作节点')
        origin = self.t.load(root['id'])['need']['origin']
        self.assertEqual([x['text'] for x in origin], ['把登录改成手机号', '验证码改用阿里云的'], '原话只追加一条')
        got = [x for x in self.t.inbox_items(first['id']) if x['kind'] == '指令' and x['text'] == '验证码改用阿里云的']
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]['src'].endswith(' o2'), got[0]['src'])

    def test_recent_reuse_skips_cleaned_and_respects_root_none(self):
        """recent 复用跳过 cleaned/held/superseded；不传 --need（root None）照旧复用同桶最近一轮，不改成新建。"""
        me = self.t._me()
        root = self.t.create_need_root(self.repo, '登录改成手机号', '把登录改成手机号', {'message_id': 'om_root'})
        x0 = self.e.task(member='Max', thing=self.M.thing_of(self.M.get(self.me, 'Max')), status='running', tree={'parent': root['id']})
        self.t.update(x0['id'], chat=True, status='done', finished=time.time())
        n0 = len(self.t.all_tasks())
        info = self.b.member_info(self.e.ev('Max：接着聊'))
        st, t, msg = self.t.members.deliver(me, 'Max', '接着聊', info)
        self.assertEqual((st, t['id']), ('resumed', x0['id']), msg)
        self.assertEqual(len(self.t.all_tasks()), n0, 'root None 仍复用最近一轮，不新建根或任务')
        self.assertIn('接着聊', [x['text'] for x in self.t.load(root['id'])['need']['origin']])
        for i, flag in enumerate(('cleaned', 'held', 'superseded_by')):
            with self.subTest(flag=flag):
                name = f'Skip{i}'
                self.member(name)
                old = self.e.task(member=name, thing=self.M.thing_of(self.M.get(me, name)), status='running')
                self.t.update(old['id'], chat=True, status='done', finished=time.time())
                self.t.update(old['id'], _force=True, _touch=False, **{flag: True if flag == 'held' else 'yes'})
                info = self.b.member_info(self.e.ev(f'{name}：新话'))
                st, t, msg = self.t.members.deliver(me, name, '新话', info)
                self.assertEqual(st, 'fired', msg)
                self.assertNotEqual(t['id'], old['id'])
                self.assertFalse([x for x in self.t.inbox_items(old['id']) if x['text'] == '新话'], '被跳过的任务不收这句')

    def test_controller_handoff_receipt_names_the_member_without_the_root(self):
        """约定 4.5 第 18 句（主幕僚裁定，MR3 作者第一轮后 2）：待归属的话经主控 handoff --need 办成以后，主人回复末尾多一行“已交给 Max”，不带“记到 短名#R oN”。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        root = self._root_of(self.mine()[0])
        self.e.sent.clear()
        self.turns([('我理解你是要验证码改用阿里云', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '')])])
        self.say('验证码改用阿里云的')
        lines = [x for x in self.said().splitlines() if x.strip()]
        self.assertEqual(lines[-1], '已交给 Max', lines)
        self.assertIn('我理解你是要验证码改用阿里云', lines)

    def test_real_handoff_failures_stay_visible_to_the_owner(self):
        """运行态的真实失败照旧对主人可见：成员不在岗、项目没有主负责人。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        node = self.mine()[0]; root = self._root_of(node)
        self.t.update(node['id'], status='running')
        self.t.update(node['id'], status='done', finished=time.time())   # 先收掉它的任务，成员才能退场
        self.member('Sub')
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'member': 'Sub'}, self.ctx); self.assertTrue(ok, msg)
        ok, msg = self.M.command(self.me, 'member', {'do': 'retire', 'name': 'Max', 'why': '测试'}, self.ctx); self.assertTrue(ok, msg)
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '背景')])])
        self.say('验证码改用阿里云的')
        self.assertIn('没有在岗的成员叫 Max', self.said(), '成员不在岗：原因给主人看，不吞掉')

    def test_handoff_to_a_member_without_a_lead_stays_visible(self):
        """项目没有主负责人：转交失败照旧对主人可见。"""
        self.M.psave(self.me, {})   # 项目没有主负责人了
        self.assertIsNone(self.M.lead_of(self.me, 'proj'))
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        self.assertIn('主负责人', self.said(), self.said())

    def test_group_handoff_cannot_reach_a_private_root(self):
        """群聊里按编号引用私聊发起的任务：照旧拒，并对主人说清是私聊起源，不只悄悄退回。"""
        self.turns([('转了', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '背景')])])
        self.say('把登录改成手机号')
        node = self.mine()[0]; root = self._root_of(node); self.t.update(node['id'], status='running')
        self.turns([('转了', [(['handoff', '--to', 'Max', '--need', self.t.ref(root)], '背景')])])
        self.say('验证码改用阿里云的', chat='oc_g', chat_type='group')
        self.assertIn(self.t.tr('task.private_origin_group'), self.said(), self.said())

    def test_controller_reply_claiming_a_handoff_that_never_happened_is_bounced(self):
        """约定 2.8 硬的第 1 条（主幕僚裁定，MR3 合入盲验收后 6）：主控回复说“已经交给 Max 了”，这一轮却没交：回复不发，带着回执重写；真办成的那条才发。"""
        self.turns([('已经交给 Max 了', []), ('已经转给负责人', []), ('我理解你是要把首页改版', [(['handoff', '--to', 'Max', '--need', 'new', '--title', '首页改版'], '')])])
        self.say('把首页改版')
        said = self.said()
        self.assertNotIn('已经交给 Max 了', said); self.assertNotIn('已经转给负责人', said)
        self.assertIn('我理解你是要把首页改版', said)
        self.assertEqual(len(self.e.streams), 3, '退回两次')
        roots = [x for x in self.t.all_tasks() if x.get('kind') == '需求']
        self.assertEqual([(x['title'], x['need']['origin'][0]['text']) for x in roots], [('首页改版', '把首页改版')])

    def test_controller_direct_answer_to_small_talk_or_a_question_is_not_bounced(self):
        """同一条裁定的另一半：主控没说交出去的（闲聊、问答的直接回答，包括提到以前交出去的那件）照发，不退回、不建根。"""
        self.turns([('在的，你说。', [])]); self.say('在吗')
        self.assertIn('在的，你说。', self.said()); self.assertEqual(len(self.e.streams), 1, '闲聊不退回')
        self.e.sent.clear()
        self.turns([('这件上次已经交给 Max 了，做完了。', [])]); runs = len(self.e.streams); self.say('之前那件首页的做完了吗')
        self.assertIn('这件上次已经交给 Max 了', self.said()); self.assertEqual(len(self.e.streams), runs + 1, '问答不退回：只跑了这一轮')
        self.assertEqual([x for x in self.t.all_tasks() if x.get('kind') == '需求'], [], '不建根')

    def test_explanations_and_plain_answers_are_not_claims_or_pushback(self):
        """收窄裁定 6：建议、解释、说明不退回；“已经交了”这种没有说交给谁的答句不算声称转交；内部退回回执不发给主人。"""
        self.turns([('已经交了。', [])])
        runs = len(self.e.streams); self.say('材料交了吗？')
        self.assertIn('已经交了。', self.said()); self.assertEqual(len(self.e.streams), runs + 1, '直答不退回')
        self.e.sent.clear()
        self.turns([('这不是哪个任务的问题，而是整体策略。', [])])
        runs = len(self.e.streams); self.say('为什么全都延期了？')
        said = self.said()
        self.assertIn('这不是哪个任务的问题，而是整体策略。', said)
        self.assertEqual(len(self.e.streams), runs + 1, '解释说明不按推回给主人退回')
        self.assertNotIn('tasks.py handoff', said); self.assertNotIn('[服务回执]', said)

    def test_claim_needs_a_completed_phrase_and_a_real_member_name(self):
        """“主控声称转交”只认完成态说法加本实例真实成员名（主幕僚裁定，MR3 复审后 2）。带着待归属的话：表里认的退回两次，回复照发并如实告诉主人没交成；
        建议、可以、应该、should、could 这类建议，点了不是成员名的（法务、平台组）或者没点名的，都是直接回答：只跑一轮、照发。两种都不把内部回执发给主人。"""
        claims = ('已经交给 Max 了', '已转给 Max。', '已派给Max', '已经转交给 Max', '交给 Max 了', '已经转给负责人了。',
                  "I've assigned it to Max.", 'It was handed to Max.', 'I handed it to Max.', 'Forwarded to Max.', 'It has been assigned to Max.')
        answers = ('建议转交给法务确认一下。', '可以交给 Max 处理。', '可以转交给 Max。', '应该交给 Max 才对。', '这事上次已经交给 Max 了。', '已经交给法务了。',
                   '已经转给法务了。', '交给法务确认一下。', '已经交给 Max 了吗？', '已经交了。',
                   'This should be assigned to the platform team.', 'This should be assigned to Max.', 'I recommend that this be assigned to Max.',
                   'It could have been assigned to Max.', 'This needs to be handed to Max.', 'This was assigned to the platform team last week.',
                   'Who should own this? Ask Max.', "Let's hand it to Max.")
        for i, (line, rounds) in enumerate([(x, 3) for x in claims] + [(x, 1) for x in answers]):
            self.e.sent.clear()
            self.turns([(line, [])] * 3)
            runs = len(self.e.streams)
            self.say(f'把官网第{i}页改一下')
            said = self.said()
            self.assertEqual(len(self.e.streams), runs + rounds, f'{line!r}：声称却没交的退回两次，直接回答只跑一轮')
            self.assertIn(line, said, f'{line!r}：真声称的第三次照发，直接回答照发')
            self.assertEqual('没交给任何人' in said, rounds == 3, f'{line!r}：只有真声称没交成的才告诉主人没交成')
            self.assertNotIn('tasks.py handoff', said); self.assertNotIn('[服务回执]', said); self.assertNotIn('没成的', said)
            self.assertNotIn('。。', said, f'{line!r}：句末不多一个句号')
        self.assertEqual([x for x in self.t.all_tasks() if x.get('kind') == '需求'], [], '这些轮都没真交，不建根')

    def test_first_dispatch_without_need_adds_no_handed_line(self):
        """句 18 的“已交给 X”一行不另加（主幕僚裁定，MR3 复审后 3）：成员名下没有根、首派不写 --need，主控的回复本身写了交给谁，服务不再补这一行。"""
        self.turns([('好', [(['handoff', '--to', 'Max', '--title', '官网全换成英文版'], '')])])
        self.say('把官网做成英文')
        self.assertEqual(self.said().strip(), '好')
        self.assertEqual(len(self.mine()), 1)
        self.assertEqual([x['text'] for x in self.t.load(self._root_of(self.mine()[0])['id'])['need']['origin']], ['把官网做成英文'])

    def test_service_fallback_waits_for_two_refusals_of_the_same_line(self):
        """约定 2.8 硬的第 2、3 条（主幕僚裁定，MR3 合入盲验收后 5）：转交没写 --need 被拒一次、主控改口不交了：不建根、不多任务；
        同一句被拒两次还不定：服务按新根办。"""
        self.turns([('好', [(['handoff', '--to', 'Max', '--title', '登录改成手机号'], '')]), ('好', [(['handoff', '--to', 'Max', '--title', '另一件事'], '')])])
        self.say('把登录改成手机号')
        n = len(self.t.all_tasks())
        self.say('还有一件事')
        self.assertEqual(len(self.t.all_tasks()), n, '只拒一次：不多任务')
        self.e.sent.clear()
        self.turns([('我理解了', [(['handoff', '--to', 'Max', '--title', '补扫码登录'], '')]), ('我理解了', [(['handoff', '--to', 'Max', '--title', '补扫码登录'], '')])])
        self.say('再补一个扫码登录')
        roots = [x for x in self.t.all_tasks() if x.get('kind') == '需求']
        self.assertEqual([x['need']['origin'][0]['text'] for x in roots], ['把登录改成手机号', '再补一个扫码登录'], self.said())
        self.assertIn('新需求', self.said())

    def test_progress_answer_mentions_the_asked_node_once(self):
        """约定 4.5 第 5 句（主幕僚裁定，MR3 作者第一轮后 1）：问到的就是出报告的那一件时，末行“最近一份报告”不再重复它的编号——回答里它只占一行。"""
        self.say('Max：把首页改版'); t = self.mine()[0]
        self._done_long_ago(t)
        out = self.b.task_command(self.e.ev(f'{self.t.ref(t)} 怎么样了'))
        lines = [x for x in out.splitlines() if x.strip()]
        self.assertEqual(len([x for x in lines if self.t.ref(t) in x]), 1, out)
        self.assertIn('首页改完了', lines[-1], out)


class TaskTreePackTest(TD.DirectBase):
    """任务树 MR4 审查（必改 1–3）和主幕僚裁定（MR4 审查后 1、2）的回归：提示头 [来龙去脉] 块的预算怎么分、末行加得平、云端不带本机路径。
    造景：Max 名下一件需求，根上若干条主人原话，负责人的那一轮带沿途追加，它下面那件活带着上一份报告（重做）。"""

    CH = '乙丙丁戊己庚辛壬癸甲'
    SUMMARY = re.compile(r'共 (\d+) 条：全文 (\d+) 条、截断 (\d+) 条、只列索引 (\d+) 条')
    REST = re.compile(r'还有 (\d+) 条')

    def lines(self, n, size, start=2):
        """n 条主人原话，每条 size 字上下，开头 40 字互相认得出（带编号）。"""
        return [f'第{start + i:03d}句：' + self.CH[(start + i) % 10] * (size - 8) for i in range(n)]

    def pack(self, texts, adds=0, prior=None):
        """造一棵树：第一句原话建需求根和负责人的那一轮，其余的追加在根上；那一轮带 adds 条沿途追加。返回它下面那件活的记录（重做时带上一份报告）。"""
        self.say('Max：' + texts[0])
        node = self.mine()[0]
        root = self.t.load(node['tree']['parent'])
        for i, x in enumerate(texts[1:]): self.t.append_need_origin(self.t.load(root['id']), x, {'message_id': f'om_pack{i}'}, f'om_pack{i}')
        if adds: self.t.update(node['id'], adds=[{'n': i + 1, 'text': f'追加{i}：' + '丙' * 56, 'cls': self.t.NEED_CLS, 'owner': True, 'ts': time.time() + i} for i in range(adds)])
        kid = self.t.create(title='改验证码', repo=self.repo, brief='把验证码接上', verify='true', role='开发', member=self.lead['name'], status='approved', chat=True, tree={'parent': node['id']})['id']
        if prior: self.t.update(kid, prior=prior, _force=True)
        return self.t.load(kid)

    def where(self, blk, texts):
        """每条原话在块里的状态：F 全文、C 截断（行以“oN（”开头）、I 只列索引（头 40 字在，但没有这样的行）、- 没带。"""
        out = []
        for i, x in enumerate(texts, 1):
            if re.findall(rf'(?m)^o{i}（', blk): out.append('F' if x in blk else 'C')
            else: out.append('I' if x[:40] in blk else '-')
        return out

    def tally(self, blk):
        m = self.SUMMARY.search(blk)
        return list(map(int, m.groups())) if m else None

    def adds_up(self, blk, texts):
        """末行写的共几条、全文几条、截断几条、只列索引几条和块里实际的一样；只列索引含只剩指路行“还有 N 条”的那些，三项加起来正好是全部。"""
        st, got = self.where(blk, texts), self.tally(blk)
        m = self.REST.search(blk)
        rest = int(m.group(1)) if m else 0
        self.assertEqual(got, [len(texts), st.count('F'), st.count('C'), st.count('I') + rest], blk[-400:])
        self.assertEqual(got[1] + got[2] + got[3], len(texts), '全文、截断、只列索引三项加起来是全部：' + blk[-200:])

    def test_a_hundred_long_lines_keep_the_first_and_fill_the_rest_with_index_rows(self):
        """必改 1：100 条原话、每条 300 字。以前索引整段丢光，只剩第一条和最后一条、预算大半空着。现在第一条全文、最近的截到 200 字，
        其余尽量多的列索引（头 40 字），再剩下的末尾写“还有 N 条”；块用到九成上下、不超过预算。本地（2000）和云端的原话部分（4000）都是。"""
        texts = ['把登录改成手机号'] + self.lines(99, 300)
        rec = self.pack(texts)
        for cloud, cap in ((False, 2000), (True, 4000)):
            blk = self.t.need_context_block(rec, cloud=cloud)
            counted = blk.split('\n项目规矩（原件')[0]   # 云端的规矩节选另有一份预算
            st = self.where(blk, texts)
            self.assertEqual(st[0], 'F', f'cloud={cloud}：第一条全文')
            self.assertGreaterEqual(st.count('I'), 20, f'cloud={cloud}：索引不整段丢光：{counted[-300:]}')
            self.assertLessEqual(len(counted), cap, f'cloud={cloud}：不超过预算')
            self.assertGreater(len(counted), cap * 0.85, f'cloud={cloud}：预算用到九成上下，不大半空着')
            self.assertRegex(blk, r'还有 \d+ 条' + ('没带进来' if cloud else r'，见 need\.txt'), f'cloud={cloud}：带不下的末行写明还有几条')
            self.adds_up(blk, texts)

    def test_a_big_first_line_still_leaves_room_for_an_index(self):
        """必改 1：第一条 1200 字（装得下）、后面 20 条各 100 字。以前只带第一条和最后一条。现在第一条照旧全文，其余的列索引，带不下的末行写明还有几条。"""
        texts = ['需求说明：' + '甲' * 1195] + self.lines(20, 100)
        rec = self.pack(texts)
        for cloud in (False, True):
            blk = self.t.need_context_block(rec, cloud=cloud)
            self.assertEqual(self.where(blk, texts)[0], 'F', f'cloud={cloud}：第一条全文')
            self.assertGreaterEqual(self.where(blk, texts).count('I'), 1, f'cloud={cloud}：其余的列索引：{blk[-300:]}')
            self.adds_up(blk, texts)
        self.assertLessEqual(len(self.t.need_context_block(rec)), 2000)

    def test_the_latest_line_is_listed_once_and_the_summary_adds_up(self):
        """必改 2：第一条 1200 字、后两条各 140 字。最近那条以前既在全文里又在索引里（末行 2+0+2=4）。现在每条只出现一次，末行加起来是 3。"""
        self.assert_once(['第一条：' + '甲' * 1196], cloud=False)   # 本地 2000：第一条过预算一半、装得下

    def test_the_latest_line_is_listed_once_and_the_summary_adds_up_in_the_cloud_block(self):
        """必改 2 的云端形状（4000）：第一条 2500 字、后两条各 140 字。每条只出现一次，末行加起来是 3。"""
        self.assert_once(['第一条：' + '甲' * 2496], cloud=True)

    def assert_once(self, first, cloud):
        texts = first + ['第二条：' + '乙' * 136, '第三条：' + '丙' * 136]   # 一个实例里只能建一棵需求：两种形状各用一条测试
        rec = self.pack(texts)
        blk = self.t.need_context_block(rec, cloud=cloud)
        self.assertEqual(self.where(blk, texts), ['F', 'I', 'F'], '每条只出现一次：' + blk[-300:])
        self.assertEqual(self.tally(blk), [3, 2, 0, 1], '末行加起来是 3')

    def test_additions_and_the_redo_report_do_not_squeeze_the_first_owner_words(self):
        """必改 3：沿途追加 10 条、重做报告 700 字。以前尾巴先占预算：主人第一条只剩前 60 字、其余原话不进索引、重做那一行被硬截。
        现在首条全文优先；其次报告（不超过 600 字，截断记号后面“全文在 tasks.py need 的末尾”还在）；再其次追加和索引。"""
        first = '把登录改成手机号，' + '验证码走阿里云、旧的账号密码入口都去掉，' * 5
        texts = [first] + [f'第{i:03d}句：' + self.CH[i % 10] * 112 for i in range(2, 5)]
        rec = self.pack(texts, adds=10, prior={'ref': 'proj#1', 'kind': 'done', 'head': '结论：上一份', 'text': '结论：上一份报告\n\n' + '长' * 700})
        blk = self.t.need_context_block(rec)
        self.assertIn(first, blk, '主人第一条全文，不被追加和报告挤成几十个字')
        self.assertIn('长' * 590 + '……', blk, '报告摘录从头给到 600 字')
        self.assertNotIn('长' * 591, blk, '上一份报告只带摘录')
        self.assertTrue(blk.rstrip().endswith('全文在 tasks.py need 的末尾'), '重做那一行不被硬截：' + blk[-200:])
        self.assertLess(blk.index(first), blk.index('重做自 '), '首条排在报告前面')
        self.assertRegex(blk, r'其余 \d+ 条追加在 tasks\.py need 的全文里', '追加留不下时写明其余的在全文里')
        self.assertLessEqual(blk.count('追加'), 9, '追加最多占余下的一半')
        self.adds_up(blk, texts)
        self.assertLessEqual(len(blk), 2000)

    def test_first_words_longer_than_the_budget_are_cut_at_the_cap_and_point_to_the_full_text(self):
        """裁定 2：第一条 5000 字，装不下。按上限截（不是只给几十个字），写明全文见 need.txt（云端写明共多少字、只给前多少字）；
        其余原话带不下时索引至少留一行“还有 N 条，见 need.txt”；块不超过预算。"""
        texts = ['需求文档：' + '甲' * 4995] + self.lines(60, 300)
        rec = self.pack(texts)
        blk = self.t.need_context_block(rec)
        self.assertIn('甲' * 1500, blk, '首条按上限截')
        self.assertRegex(blk, r'甲……（全文见 need\.txt）')
        self.assertRegex(blk, r'还有 \d+ 条，见 need\.txt', blk[-200:])
        self.adds_up(blk, texts)
        self.assertLessEqual(len(blk), 2000)
        cloud = self.t.need_context_block(rec, cloud=True)
        self.assertRegex(cloud, r'甲……（共 5000 字，只给前 \d+ 字）')
        self.assertNotIn('need.txt', cloud, '云端机器上没有这个文件')

    def test_cloud_block_replaces_local_paths_and_keeps_relative_and_api_paths(self):
        """裁定 1：云端内联的各段里，家目录、实例目录、仓库这类本机绝对路径换成“<本机路径>”；工作树里的相对路径、接口路径不动；本地的块不遮。"""
        home, inst = os.path.expanduser('~'), str(self.e.inst)
        texts = ['把登录改成手机号，配置在 ' + home + '/work/private-inst/prompts/x.md，接口路径 /api/v1/login 不动，改 src/login.py',
                 '第002句：' + home + '/.claude/settings.json 里的键不要动，/src/root/main.go 前面有斜杠的不算',
                 '第003句：报告在 ~/work/yb/state/tasks/9/need.txt，接口是 POST /api/v1/code。']
        prior = {'ref': 'proj#1', 'kind': 'done', 'head': '结论', 'text': '结论：做完了\n证据在 ' + inst + '/state/tasks/9/need.txt 和 ' + self.repo + '/src/a.py。'}
        rec = self.pack(texts, prior=prior)
        cloud = self.t.need_context_block(rec, cloud=True)
        for p in (home + '/', inst, self.repo): self.assertNotIn(p, cloud, '云端块里没有本机路径')
        self.assertIn('配置在 <本机路径>，接口路径 /api/v1/login 不动，改 src/login.py', cloud)
        self.assertIn('<本机路径> 里的键不要动，/src/root/main.go 前面有斜杠的不算', cloud)
        self.assertIn('报告在 <本机路径>，接口是 POST /api/v1/code。', cloud)
        self.assertIn('证据在 <本机路径> 和 <本机路径>。', cloud)
        self.assertIn(home + '/work/private-inst/prompts/x.md', self.t.need_context_block(rec), '本地的块不遮')

    def test_cloud_block_keeps_the_redo_report_before_the_rules_section(self):
        """复审第二轮：云端块里重做报告那一行以前排在规矩节选后面，从“项目规矩”那一行切开以后它被算进规矩部分（验收句 13 在原话部分找不到“重做自”）。
        上一份报告算原话那一份预算（约定 2.7）：云端排在规矩节选之前；本地照旧垫底，末行写明全文在哪。"""
        rec = self.pack(['把登录改成手机号'], prior={'ref': 'proj#1', 'kind': 'done', 'head': '结论', 'text': '结论：上一份报告\n\n' + '长' * 300})
        cloud = self.t.need_context_block(rec, cloud=True)
        self.assertIn('重做自 proj#1', cloud.split('\n项目规矩')[0], '重做报告在规矩节选之前，算原话那部分：' + cloud[-400:])
        self.assertNotIn('tasks.py need', cloud)
        self.assertTrue(self.t.need_context_block(rec).rstrip().endswith('全文在 tasks.py need 的末尾'), '本地的重做那一行照旧垫底')

    def test_cloud_block_with_more_additions_than_it_lists_never_names_the_local_need_command(self):
        """云端机器上没有 tasks.py need：沿途追加超过列出的条数时，云端块里写“没带进来”，不写本机命令；本地照旧指向全文。"""
        rec = self.pack(['把登录改成手机号'], adds=12)
        cloud = self.t.need_context_block(rec, cloud=True)
        self.assertNotIn('tasks.py need', cloud)
        self.assertIn('其余 2 条追加没带进来', cloud)
        self.assertRegex(self.t.need_context_block(rec), r'其余 \d+ 条追加在 tasks\.py need 的全文里')

    def test_an_unreadable_rules_snapshot_or_a_failed_package_write_is_logged_not_swallowed(self):
        """根上的规矩快照读不成（文件坏了）：原件包照出，原因记进决策日志，不静默当没有快照。原件包写不成也是这样（回空路径、不拦开工）。"""
        rec = self.pack(['把登录改成手机号'])
        root = self.t.load(self.t.root_task(rec)['id'])
        with open(os.path.join(self.t.tdir(root['id']), 'rules-snap.json'), 'w', encoding='utf-8') as f: f.write('{bad')
        self.assertIn('把登录改成手机号', self.t.need_package_text(rec))
        with mock.patch.object(self.t, 'need_package_text', side_effect=OSError('disk full')):
            self.assertEqual(self.t.write_need_file(rec), '')
        kinds = [d.get('kind') for d in self.e.decisions()]
        self.assertIn('rules_snapshot_unreadable', kinds)
        self.assertIn('need_package_failed', kinds)


class WhoSaidTest(TD.DirectBase):
    """需求根上的补话按这一轮真实说话人记：主人还是主人，派活同事只是同事，主控代转不算本人亲手。"""

    def setUp(self):
        super().setUp()
        self.member('Bob', parent='Max')

    def _ids(self, channel, speaker):
        if channel == 'wecom':
            self.b.WECOM = dict(self.b.WECOM, enabled=True, owner_userid='boss')
            return {'owner': 'boss', 'mate': 'mate', 'other': 'other'}[speaker]
        return {'owner': TD.A.OWNER, 'mate': TD.A.MATE, 'other': 'ou_' + '3' * 32}[speaker]

    def _home(self, channel, chat_type):
        if channel == 'wecom': return ('mate', 'wx:p2p:mate') if chat_type == 'p2p' else ('wg', 'wx:grp:wg')
        return ('oc_mate', 'p2p:oc_mate') if chat_type == 'p2p' else ('oc_g', 'grp:oc_g')

    def _initiator(self, channel, chat_type):
        chat, key = self._home(channel, chat_type)
        rid = self._ids(channel, 'mate')
        return self.t.human_initiator(channel=channel, id=rid, name='同事甲', owner=False,
                                      chat_type=chat_type, chat_id=chat, key=key, message_id='om_root')

    def _requester(self, channel):
        return {'channel': channel, 'id': self._ids(channel, 'mate'), 'name': '同事甲', 'owner': False}

    def _ev(self, text, channel, chat_type, speaker):
        chat, _key = self._home(channel, chat_type)
        return self.e.ev(text, sender=self._ids(channel, speaker), chat=chat, chat_type=chat_type, channel=channel)

    def _origin(self, channel, chat_type):
        chat, key = self._home(channel, chat_type)
        return {'channel': channel, 'chat_id': chat, 'chat_type': chat_type, 'message_id': 'om_root', 'key': key}

    def _child(self, root, channel, chat_type, status='running'):
        t = self.e.task(owner=False, title='干活', member='Bob', thing='成员-Bob', status=status,
                        requester=self._requester(channel), origin=self._origin(channel, chat_type),
                        initiator=self._initiator(channel, chat_type), tree={'parent': root['id']})
        return self.t.update(t['id'], chat=True)

    def _root_case(self, channel='feishu', chat_type='p2p', obj='live'):
        ini, req, org = self._initiator(channel, chat_type), self._requester(channel), self._origin(channel, chat_type)
        root = self.t.create_need_root(self.repo, '同事派的活', '最初需求', {'message_id': 'om_root'}, 'om_root', req, org, 'command', initiator=ini)
        effective = root
        if obj == 'superseded':
            effective = self.t.create_need_root(self.repo, '同事派的活', '最初需求', {'message_id': 'om_root2'}, 'om_root2', req, org, 'command', initiator=ini)
            self.t.update(root['id'], superseded_by=effective['id'])
            root = self.t.load(root['id'])
        status = 'running' if obj == 'live' else 'done'
        child = self._child(effective, channel, chat_type, status=status)
        if obj == 'closed':
            closed, err = self.t.close_need_root(root)
            self.assertTrue(closed, err)
        return {'root': root, 'effective': effective, 'child': child}

    def _ordinary_case(self, channel='feishu', chat_type='p2p'):
        return self.e.task(owner=False, title='普通任务', member='Bob', thing='成员-Bob', status='running',
                           requester=self._requester(channel), origin=self._origin(channel, chat_type),
                           initiator=self._initiator(channel, chat_type))

    def _row(self, task, text):
        return next((x for x in self.t.inbox_items(task['id']) if x.get('text') == text), None)

    def test_root_follow_speaker_channel_matrix(self):
        """说话人 × 渠道矩阵：飞书私聊、飞书群、企微私聊；主人和派活同事都按本人记，别的同事不能补。"""
        for channel, chat_type in (('feishu', 'p2p'), ('feishu', 'group'), ('wecom', 'p2p')):
            for speaker in ('owner', 'mate', 'other'):
                with self.subTest(channel=channel, chat_type=chat_type, speaker=speaker):
                    case, text = self._root_case(channel, chat_type, 'live'), '普通补充一句'
                    out = self.b.task_follow(self._ev(text, channel, chat_type, speaker), case['root'], text, 'k-' + channel + speaker)
                    row = self._row(case['child'], text)
                    if speaker == 'other':
                        self.assertIsNone(row)
                        self.assertTrue(out)
                        continue
                    self.assertIsNotNone(row, out)
                    want = speaker == 'owner'
                    self.assertEqual(row['owner'], want)
                    self.assertEqual(self.t.personal(row), want)
                    self.assertEqual(bool(row.get('cls') == self.t.NEED_CLS), want)

    def test_root_follow_content_matrix_owner_effects(self):
        """内容矩阵：预算、放开验收、发版、普通补充；同一句话主人说才带主人效果，派活同事说不带。"""
        cases = [('预算加到 50', 'budget'), ('放开验收', 'unlock'), ('发版', 'release'), ('普通补充一句', 'plain')]
        for speaker in ('owner', 'mate'):
            for text, kind in cases:
                with self.subTest(speaker=speaker, kind=kind):
                    case = self._root_case(obj='live')
                    self.t.update(case['child']['id'], budget=10, accept_files=['tests/test_acc_x.py'])
                    self.b.task_follow(self._ev(text, 'feishu', 'p2p', speaker), case['root'], text, 'kc-' + speaker + kind)
                    row = self._row(self.t.load(case['child']['id']), text)
                    self.assertIsNotNone(row)
                    want = speaker == 'owner'
                    self.assertEqual(row['owner'], want)
                    self.assertEqual(self.t.personal(row), want)
                    cur = self.t.load(case['child']['id'])
                    self.assertEqual(cur.get('budget'), 50 if want and kind == 'budget' else 10)
                    self.assertEqual(bool(cur.get('accept_unlocked')), want and kind == 'unlock')

    def test_follow_object_matrix_and_reopen_approval(self):
        """对象矩阵：普通任务照旧；有活节点的根照写；没活节点、关了、被顶替的根重开时同事要等主人批。"""
        for obj in ('ordinary', 'live', 'dead', 'closed', 'superseded'):
            for speaker in ('owner', 'mate'):
                with self.subTest(obj=obj, speaker=speaker):
                    text = '预算加到 50'
                    if obj == 'ordinary':
                        root = self._ordinary_case()
                        self.t.update(root['id'], budget=10)
                        target = root
                        evobj = root
                    else:
                        case = self._root_case(obj=obj)
                        root, evobj, target = case['effective'], case['root'], case['child']
                        self.t.update(case['child']['id'], budget=10)
                    before = {x['id'] for x in self.t.all_tasks()}
                    out = self.b.task_follow(self._ev(text, 'feishu', 'p2p', speaker), evobj, text, 'ko-' + obj + speaker)
                    if obj in ('dead', 'closed', 'superseded'):
                        made = [x for x in self.t.all_tasks() if x['id'] not in before and x.get('member') == 'Bob']
                        self.assertEqual(len(made), 1, out)
                        target = made[0]
                    row = self._row(self.t.load(target['id']), text)
                    self.assertIsNotNone(row, out)
                    want = speaker == 'owner'
                    self.assertEqual(row['owner'], want)
                    self.assertEqual(self.t.personal(row), want)
                    cur = self.t.load(target['id'])
                    if obj in ('dead', 'closed', 'superseded') and not want:
                        self.assertEqual(cur['status'], 'pending')
                        self.assertTrue(cur.get('perm'), '同事重开一轮要有权限请求')
                        self.assertNotEqual(cur.get('budget'), 50)
                    else:
                        self.assertNotEqual(cur['status'], 'pending')
                        self.assertEqual(cur.get('budget'), 50 if want else 10)

    def test_controller_relay_on_root_is_instruction_but_never_personal(self):
        """入口矩阵的主控代转半边：落到根上仍是指令并送到；哪怕是替主人转，也不记成主人亲手。"""
        for speaker in ('owner', 'mate'):
            with self.subTest(speaker=speaker):
                case, text = self._root_case(obj='live'), '主控转来的补充'
                self.b.task_follow(self._ev(text, 'feishu', 'p2p', speaker), case['root'], text, 'kr-' + speaker, note=True)
                row = self._row(case['child'], text)
                self.assertIsNotNone(row)
                self.assertEqual(row['kind'], '指令')
                self.assertEqual(row['owner'], speaker == 'owner')
                self.assertTrue(row.get('proxy'))
                self.assertFalse(self.t.personal(row))

    def test_controller_relay_budget_still_applies_for_owner_only(self):
        """主控代转到根上的预算补充：主人经主控转的照旧作为指令生效，派活同事经主控转的不动预算；两行都不算主人亲手。"""
        for speaker in ('owner', 'mate'):
            with self.subTest(speaker=speaker):
                case, text = self._root_case(obj='live'), '预算加到 50'
                self.t.update(case['child']['id'], budget=10)
                self.b.task_follow(self._ev(text, 'feishu', 'p2p', speaker), case['root'], text, 'krb-' + speaker, note=True)
                row = self._row(self.t.load(case['child']['id']), text)
                self.assertIsNotNone(row)
                self.assertEqual(row['kind'], '指令')
                self.assertEqual(self.t.load(case['child']['id']).get('budget'), 50 if speaker == 'owner' else 10)
                self.assertFalse(self.t.personal(row))

    def test_controller_relay_object_matrix(self):
        """主控代转的对象矩阵：有活节点的根、没活节点的根、关了的根、被顶替的根、普通任务。落到哪儿都送到，都不算本人亲手。
        根上：代主人转的是指令、预算生效；代同事转的不动预算，重开一轮（没活节点、关了、被顶替）要等主人批。普通任务上是留言，谁转的都不动预算。"""
        for obj in ('live', 'dead', 'closed', 'superseded', 'ordinary'):
            for speaker in ('owner', 'mate'):
                with self.subTest(obj=obj, speaker=speaker):
                    text = '预算加到 50'
                    if obj == 'ordinary':
                        target = evobj = self._ordinary_case()
                    else:
                        case = self._root_case(obj=obj)
                        evobj, target = case['root'], case['child']
                    self.t.update(target['id'], budget=10)
                    before = {x['id'] for x in self.t.all_tasks()}
                    out = self.b.task_follow(self._ev(text, 'feishu', 'p2p', speaker), evobj, text, 'kro-' + obj + speaker, note=True)
                    if obj in ('dead', 'closed', 'superseded'):
                        made = [x for x in self.t.all_tasks() if x['id'] not in before and x.get('member') == 'Bob']
                        self.assertEqual(len(made), 1, out)
                        target = made[0]
                    row = self._row(self.t.load(target['id']), text)
                    self.assertIsNotNone(row, out)
                    self.assertTrue(row.get('proxy'), row)
                    self.assertFalse(self.t.personal(row), row)
                    cur = self.t.load(target['id'])
                    if obj == 'ordinary':
                        self.assertEqual((row['kind'], row['owner']), ('留言', False))
                        self.assertEqual(cur.get('budget'), 10, '普通任务上的代转是留言，谁转的都不动预算')
                        continue
                    self.assertEqual((row['kind'], row['owner']), ('指令', speaker == 'owner'))
                    if obj != 'live' and speaker == 'mate':
                        self.assertEqual(cur['status'], 'pending')
                        self.assertTrue(cur.get('perm'), '同事重开一轮要有权限请求')
                        self.assertNotEqual(cur.get('budget'), 50)
                    else:
                        self.assertNotEqual(cur['status'], 'pending')
                        self.assertEqual(cur.get('budget'), 50 if speaker == 'owner' else 10)

    def test_legacy_owner_row_with_non_owner_initiator_is_not_personal(self):
        """老记录兼容：initiator 明确是非主人真人时，owner=True 也不许再算主人亲手；没写或认不出的照旧。"""
        ini = self.t.human_initiator(channel='feishu', id=TD.A.MATE, name='同事甲', owner=False, chat_type='p2p', chat_id='oc_mate')
        base = {'owner': True, 'who': '小王', 'kind': '指令'}
        self.assertFalse(self.t.personal(dict(base, initiator=ini)))
        self.assertTrue(self.t.personal(dict(base)))
        self.assertTrue(self.t.personal(dict(base, initiator={'bad': 'shape'})))
        own = self.t.human_initiator(channel='feishu', id=TD.A.OWNER, name='小王', owner=True, chat_type='group', chat_id='oc_g')
        self.assertTrue(self.t.personal(dict(base, initiator=own)))

    def test_moved_non_owner_origin_keeps_non_owner_identity(self):
        """同事原话被 /task move 挪走、目标根下新起一轮：写进新节点收件箱的仍是同事的话。"""
        case = self._root_case(obj='live')
        root = case['root']
        ok, out = self.t.need_command({'task': self.t.ref(root), 'do': 'move', 'n': 1, 'to': 'new'})
        self.assertTrue(ok, out)
        new_root = max((x for x in self.t.all_tasks() if self.t.is_need_root(x) and x['id'] != root['id']), key=lambda x: x['id'])
        kids = [x for x in self.t.all_tasks() if (x.get('tree') or {}).get('parent') == new_root['id']]
        self.assertEqual(len(kids), 1)
        row = self._row(kids[0], '最初需求')
        self.assertIsNotNone(row)
        self.assertFalse(row['owner'])
        self.assertFalse(self.t.personal(row))


class PushbackPhraseTest(TD.DirectBase):
    """“再发一遍”硬拦只拦让对方重发；主控说自己会重发不是把话推回主人。"""

    def hits(self, text):
        with mock.patch.object(self.b, 'needs_attribution', return_value=True):
            return self.b.pushback_lines({}, text)

    def test_requesting_the_owner_to_send_again_is_blocked_in_chinese_and_english(self):
        for text in ('请主人再发一遍', '麻烦你把全文重新发一遍', '能把全文再发一遍吗？',
                     'please send it again', 'could you send it again', 'can you resend it?'):
            self.assertTrue(self.hits(text), text)

    def test_the_controller_sending_it_again_itself_is_not_blocked_in_chinese_and_english(self):
        for text in ('我把全文再发一遍', '我现在重新发一遍', '由我来重发一遍',
                     'I will send it again', 'I am going to resend it', 'let me send it again'):
            self.assertFalse(self.hits(text), text)
