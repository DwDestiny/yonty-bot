"""项目主负责人、成员档案和 5.0 升级迁移（5.0 S2）。

Input:  test_accept_flow 的临时实例（scaffold 生成；Claude、systemd、lark-cli 都是假的）；默认带一个主负责人“负责人”，lead=False 的不带
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class Base(unittest.TestCase):
    lead = True

    def setUp(self):
        self.e = A.Inst(self, lead=self.lead)
        self.b, self.t = self.e.b, self.e.t
        self.M, self.me, self.repo = self.t.members, self.t._me(), str(self.e.repo)
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}

    def cmd(self, op, ctx=None, **req):
        return self.M.command(self.me, op, req, ctx or self.ctx)

    def add(self, name, **kw):
        kw.setdefault('intro', '测试成员'); kw.setdefault('objective', '把活做好')
        ok, msg = self.cmd('member', do='add', name=name, repo=self.repo, **kw)
        self.assertTrue(ok, msg)
        return self.M.get(self.me, name)

    def projects(self):
        return json.loads((self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8'))


class ProfileFieldsTest(Base):
    def test_add_needs_intro_and_objective(self):
        for kw, word in (({'objective': '目标'}, '--intro'), ({'intro': '介绍'}, '--objective')):
            ok, msg = self.cmd('member', do='add', name='Z', repo=self.repo, **kw)
            self.assertFalse(ok); self.assertIn(word, msg)
        self.assertIsNone(self.M.get(self.me, 'Z'))
        m = self.add('Amy', intro='', about='旧参数写的介绍', title='宣发', persona='爱用短句')   # --about 是 --intro 的别名
        self.assertEqual((m['intro'], m['goal'], m['title'], m['persona']), ('旧参数写的介绍', '把活做好', '宣发', '爱用短句'))
        # 线的目标（--goal）和成员的行为目标（--objective）是两回事
        m = self.add('Bob', line='文档', goal='把文档补全', objective='文档不过时')
        self.assertEqual(m['goal'], '文档不过时')
        self.assertEqual(self.M.line_get(self.me, self.repo, '文档')['goal'], '把文档补全')

    def test_set_fields_and_show(self):
        self.add('Amy')
        ok, msg = self.cmd('member', do='set', name='Amy', intro='新介绍', objective='新目标', title='编辑', persona='严谨')
        self.assertTrue(ok, msg)
        m = self.M.get(self.me, 'Amy')
        self.assertEqual((m['intro'], m['goal'], m['title'], m['persona']), ('新介绍', '新目标', '编辑', '严谨'))
        out = self.cmd('member', do='show', name='Amy')[1]
        for w in ('新介绍', '新目标', '编辑', '严谨', '上级 负责人'):
            self.assertIn(w, out)

    def test_profile_renders_and_is_stored_on_task(self):
        self.add('Amy', title='编辑', persona='爱用短句', intro='管稿子', objective='稿子没有机器味')
        self.add('Kid', parent='Amy')
        p = self.M.profile(self.me, 'Amy')
        for w in ('Amy', '编辑', '管稿子', '爱用短句', '稿子没有机器味', '上级：负责人', '下级：Kid'):
            self.assertIn(w, p)
        self.assertLess(len(p.encode()), 1300)
        for w in ('Claude', 'sonnet', 'opus', '说话风格'):
            self.assertNotIn(w, p)
        t = self.e.task(member='Amy', thing='成员-Amy', status='approved')
        self.assertEqual(t['profile'], p)
        self.add('Kid2', parent='Amy')   # 之后下级变了，这个任务的档案不变
        self.assertEqual(self.t.load(t['id'])['profile'], p)
        sys_prompt = Path(self.t.rules_for_task(self.t.load(t['id']))).read_text(encoding='utf-8')   # 成员任务的系统提示带着这份档案
        self.assertIn(p, sys_prompt); self.assertNotIn('Kid2', sys_prompt)

    def test_listing_marks_goal_todo(self):
        self.add('Amy')
        self.M.set_(self.me, {'name': 'Amy', 'objective': self.M.GOAL_TODO}, self.ctx)
        self.assertIn('目标待补', self.cmd('member', do='list')[1])


class ParentTest(Base):
    def test_default_parent_is_lead_and_owner_only_for_lead(self):
        self.assertEqual(self.M.get(self.me, '负责人')['parent'], '主人')
        self.assertEqual(self.add('Amy')['parent'], '负责人')
        ok, msg = self.cmd('member', do='add', name='Z', repo=self.repo, intro='x', objective='y', parent='主人')
        self.assertFalse(ok); self.assertIn('已经有主负责人', msg)
        ok, msg = self.cmd('member', do='add', name='Z', repo=self.repo, intro='x', objective='y', parent='没有这人')
        self.assertFalse(ok); self.assertIn('没有在岗的上级', msg)
        self.assertEqual(self.add('Kid', parent='Amy')['parent'], 'Amy')

    def test_no_lead_first_member_under_owner(self):
        e = A.Inst(self, lead=False)
        M, me = e.t.members, e.t._me()
        ok, msg = M.command(me, 'member', dict(do='add', name='Amy', repo=str(e.repo), intro='x', objective='y'), self.ctx)
        self.assertTrue(ok, msg); self.assertEqual(M.get(me, 'Amy')['parent'], '主人')
        self.assertIsNone(M.lead_of(me, 'proj'))   # 不会自动成主负责人：只靠 project set

    def test_legacy_parents_read_as_lead(self):
        m = self.add('Amy')
        for old in ('主控', '项目经理', ''):
            d = self.M.load(self.me); d['members']['Amy']['parent'] = old; self.M.save(self.me, d)
            self.assertEqual(self.M.parent_of(self.me, self.M.get(self.me, 'Amy')), '负责人', old)
        d = self.M.load(self.me); d['members']['负责人']['parent'] = '主控'; self.M.save(self.me, d)
        self.assertEqual(self.M.parent_of(self.me, self.M.get(self.me, '负责人')), '主人')   # 主负责人自己没有上级成员

    def test_set_parent_rejects_cycle_and_lead_under_member(self):
        self.add('Amy'); self.add('Kid', parent='Amy')
        ok, msg = self.cmd('member', do='set', name='Amy', parent='Kid')
        self.assertFalse(ok); self.assertIn('下级', msg)
        ok, msg = self.cmd('member', do='set', name='负责人', parent='Amy')
        self.assertFalse(ok)
        self.assertTrue(self.cmd('member', do='set', name='Kid', parent='负责人')[0])


class ProjectCmdTest(Base):
    def test_set_list_show_and_moves_children(self):
        self.add('Amy'); self.add('Kid', parent='Amy'); self.add('Bob')
        self.assertIn('主负责人 负责人', self.cmd('project', do='list')[1])
        ok, msg = self.cmd('project', do='set', project='proj', member='Amy')
        self.assertTrue(ok, msg); self.assertIn('原来是 负责人', msg)
        self.assertEqual(self.projects()['proj']['lead'], 'Amy')
        get = lambda n: self.M.get(self.me, n)['parent']
        self.assertEqual((get('Amy'), get('负责人'), get('Bob'), get('Kid')), ('主人', 'Amy', 'Amy', 'Amy'))   # 旧负责人和它的下级一并转到新负责人下
        show = self.cmd('project', do='show', project='proj')[1]
        self.assertIn('主负责人 Amy', show); self.assertIn('Kid', show)

    def test_set_only_on_owner_chain_and_checks_member(self):
        self.add('Amy')
        ok, msg = self.cmd('project', dict(self.ctx, write=False), do='set', project='proj', member='Amy')
        self.assertFalse(ok); self.assertIn('主人私聊', msg)
        self.assertTrue(self.cmd('project', dict(self.ctx, write=False), do='list')[0])   # 看可以
        self.assertFalse(self.cmd('project', do='set', project='proj', member='没人')[0])
        self.assertFalse(self.cmd('project', do='set', project='没有的项目', member='Amy')[0])
        self.assertFalse(self.cmd('project', dict(self.ctx, project='别的'), do='set', project='proj', member='Amy')[0])
        self.assertEqual(self.projects()['proj']['lead'], '负责人')

    def test_retire_lead_refused_until_replaced(self):
        self.add('Amy')
        ok, msg = self.cmd('member', do='retire', name='负责人')
        self.assertFalse(ok); self.assertIn('主负责人', msg)
        self.cmd('project', do='set', project='proj', member='Amy')
        self.assertTrue(self.cmd('member', do='retire', name='负责人')[0])

    def test_lead_gate(self):
        e = A.Inst(self, lead=False)
        me = e.t._me()
        self.assertIn('先让', e.t.members.lead_gate(me, str(e.repo)))
        e.seed_lead()
        self.assertEqual(e.t.members.lead_gate(me, str(e.repo)), '')


class MultiLineTest(Base):
    def test_lead_owns_many_lines_others_one(self):
        lead = '负责人'
        for ln in ('A', 'B'):
            ok, msg = self.cmd('line', do='open', name=ln, member=lead)
            self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, lead)['line'], 'A')   # 第一条记作主线，后面的不覆盖
        self.assertEqual(self.M.owned_lines(self.me, self.M.get(self.me, lead)), ['A', 'B'])
        self.add('Amy', line='C')
        ok, msg = self.cmd('line', do='open', name='D', member='Amy')
        self.assertFalse(ok); self.assertIn('只管一条线', msg)

    def test_assign_and_close(self):
        lead = '负责人'
        self.cmd('line', do='open', name='A', member=lead)
        self.add('Amy'); self.add('Bob')
        ok, msg = self.cmd('line', do='assign', name='A', member='Amy')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.line_member(self.me, self.repo, 'A')['name'], 'Amy')
        self.assertEqual(self.M.get(self.me, 'Amy')['line'], 'A')
        ok, msg = self.cmd('line', do='assign', name='A', member='Bob')   # 转给 Bob：Amy 不再管这条线
        self.assertTrue(ok); self.assertEqual(self.M.get(self.me, 'Amy')['line'], '')
        self.cmd('line', do='open', name='B', member='Amy')
        ok, msg = self.cmd('line', do='assign', name='A', member='Amy')   # Amy 又有一条线了
        self.assertFalse(ok); self.assertIn('只管一条线', msg)
        self.assertTrue(self.cmd('line', do='assign', name='A', member=lead)[0])   # 主负责人可以拿回来
        ok, msg = self.cmd('line', do='close', name='A', repo=self.repo)
        self.assertTrue(ok); self.assertIn('不退场', msg)
        self.assertEqual(self.M.get(self.me, lead)['status'], 'active')
        ok, msg = self.cmd('line', do='close', name='B', repo=self.repo)
        self.assertIn('Amy 跟着退场', msg)


if __name__ == '__main__':
    unittest.main()
