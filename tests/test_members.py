"""成员、线、触发器、权限、token 策略和产品说明（4.0）。

Input:  test_accept_flow 的临时实例（scaffold 生成；Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from bases import OWNER  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class Base(unittest.TestCase):
    @property
    def notes(self):
        """4.1：成员项目外权限走权限请求，发给主人的是请求的文字版。"""
        P = self.me._mod('perms')
        return [P.text_of(self.me, x) for x in P.load(self.me)['reqs'] if x['exec']['type'] == 'member']

    def setUp(self):
        def patch(c):
            c['tasks'].setdefault('agents', {})['agy'] = {'model': 'gemini-4-neon-medium'}
            c['webhook'] = {'sources': {'gh': {'kind': 'hmac', 'secret': 's' * 32}}}
        self.e = A.Inst(self, patch)
        A.vendor_fakes(self.e)   # member add 要 agy/devin 真的可用：夹具装假程序、种好默认模型
        self.b, self.t = self.e.b, self.e.t
        self.M = self.t.members
        self.me = self.t._me()
        self.repo = str(self.e.repo)
        self.e.task(status='done')   # 有 proj 这个项目
        self.shared = str(self.e.work / 'shared'); os.makedirs(self.shared)
        self.t.T['sibling_warm_min'] = 55
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}

    def cmd(self, op, ctx=None, **req):
        return self.M.command(self.me, op, req, ctx or self.ctx)

    def add(self, name='Max', **kw):
        kw.setdefault('intro', '测试成员'); kw.setdefault('objective', '把活做好')
        ok, msg = self.cmd('member', do='add', name=name, repo=self.repo, **kw)
        self.assertTrue(ok, msg)
        return self.M.get(self.me, name)


class MemberTest(Base):
    def test_coordinator_template_is_gone(self):
        """5.0：协调模板跟着项目经理会话取消，新建退回；老实例里已有的由迁移处理。"""
        ok, msg = self.cmd('member', do='add', name='经理', repo=self.repo, intro='测试成员', objective='把活做好', template='协调')
        self.assertFalse(ok); self.assertIn('取消', msg); self.assertNotIn('项目经理', msg)
        self.assertIsNone(self.M.get(self.me, '经理'))

    def test_add_list_show_retire(self):
        m = self.add('Max', template='调研', line='X运营', kind='常驻')
        self.assertEqual((m['template'], m['role'], m['line'], m['session'], m['project']), ('调研', '产品', 'X运营', '接着', 'proj'))
        self.assertIn('Max', self.cmd('member', do='list')[1])
        self.assertIn('常驻线', self.cmd('line', do='list')[1])
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y')
        self.assertFalse(ok); self.assertIn('已经有叫 Max', msg)
        self.assertFalse(self.cmd('member', do='add', name='有 空格', repo=self.repo, intro='x', objective='y')[0])
        self.assertFalse(self.cmd('member', do='add', name='Z', repo=self.repo, template='乱写', intro='x', objective='y')[0])
        self.assertFalse(self.cmd('member', do='add', name='Z', repo=self.repo, agent='zcode', intro='x', objective='y')[0])   # 实例没配 zcode
        self.assertIn('X运营', self.cmd('member', do='show', name='Max')[1])
        ok, msg = self.cmd('member', do='retire', name='Max', why='不要了')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, 'Max')['status'], 'retired')
        self.assertFalse(self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y')[0])   # 退场的也占着名字

    def test_only_owner_chain_writes_and_lead_only_own_project(self):
        ro = dict(self.ctx, write=False)
        ok, msg = self.cmd('member', ro, do='add', name='Max', repo=self.repo, intro='x', objective='y')
        self.assertFalse(ok); self.assertIn('主人私聊', msg)
        self.assertTrue(self.cmd('member', ro, do='list')[0])   # 看可以
        other = dict(self.ctx, project='别的项目', by='别的项目 的负责人')
        self.assertIn('只能建自己项目', self.cmd('member', other, do='add', name='Max', repo=self.repo, intro='x', objective='y')[1])

    def test_retire_refuses_while_busy(self):
        self.add('Max', line='L1')
        self.e.task(member='Max', thing='L1', status='running')
        ok, msg = self.cmd('member', do='retire', name='Max')
        self.assertFalse(ok); self.assertIn('没收的任务', msg)


class LineTest(Base):
    def test_dispatch_line_goes_to_member_and_unknown_line_rejected(self):
        self.add('Max', agent='devin', model='swe-2-1-max', effort='medium', line='X运营')
        f, err = self.M.dispatch_fields(self.me, {'line': 'X运营'}, self.repo)
        self.assertEqual(err, '')
        self.assertEqual((f['thing'], f['member'], f['agent'], f['agent_model'], f['effort']), ('X运营', 'Max', 'devin', 'swe-2-1-max', 'medium'))
        f, err = self.M.dispatch_fields(self.me, {'line': '没这条'}, self.repo)
        self.assertIsNone(f); self.assertIn('没有“没这条”这条线', err); self.assertIn('X运营', err)
        f, err = self.M.dispatch_fields(self.me, {'thing': 'X运营'}, self.repo)   # 老写法的名字正好是线：照交
        self.assertEqual(f['member'], 'Max')
        self.assertEqual(self.M.dispatch_fields(self.me, {'thing': '随便一件事'}, self.repo), ({}, ''))   # 不是线：照老规矩
        ok, msg = self.cmd('line', do='close', name='X运营', repo=self.repo, why='做完了')
        self.assertTrue(ok, msg); self.assertIn('Max 跟着退场', msg)
        f, err = self.M.dispatch_fields(self.me, {'line': 'X运营'}, self.repo)
        self.assertIn('已经收了', err)

    def test_dispatch_one_with_line(self):
        self.add('Max', line='文档', model='opus', effort='high')
        d = self.t.directive_of({'title': '补一节', 'repo': self.repo, 'text': '把安装一节补上', 'verify': '无', 'line': '文档'})
        out = self.b.dispatch_one(self.e.ev('x'), d)
        t = [x for x in self.t.all_tasks() if x['title'] == '补一节'][-1]
        self.assertEqual((t['member'], t['thing'], t['model'], t['effort']), ('Max', '文档', 'opus', 'high'))
        self.assertIn('交给 Max', out)
        d = self.t.directive_of({'title': '乱派', 'repo': self.repo, 'text': 'x', 'verify': '无', 'line': '不存在'})
        self.assertIn('派活没成', self.b.dispatch_one(self.e.ev('x'), d))
        self.assertFalse([x for x in self.t.all_tasks() if x['title'] == '乱派'])
        d = self.t.directive_of({'title': '老写法', 'repo': self.repo, 'text': 'x', 'verify': '无', 'thing': '杂事'})
        self.assertIn('--thing 是老写法', self.b.dispatch_one(self.e.ev('x'), d))

    def test_one_member_one_line(self):
        self.add('Max', line='A')
        ok, msg = self.cmd('line', do='open', name='B', member='Max')
        self.assertFalse(ok); self.assertIn('只管一条线', msg)
        self.add('Amy')
        ok, msg = self.cmd('line', do='open', name='A', member='Amy')
        self.assertFalse(ok); self.assertIn('已经由 Max 负责', msg)


class PermTest(Base):
    def test_project_default_and_outside_needs_owner(self):
        inside = str(self.e.repo / 'docs')
        m = self.add('Max', read=inside)
        self.assertEqual(self.notes, [])   # 项目里的不用批
        self.assertIn(os.path.realpath(inside), self.M.effective(self.me, m)['read'])
        out = self.shared
        ok, msg = self.cmd('member', do='set', name='Max', read=out, why='要看对照材料')
        self.assertTrue(ok, msg); self.assertIn('权限请求', msg)
        self.assertEqual(len(self.notes), 1); self.assertIn('/allow p1', self.notes[0]); self.assertIn('m1', self.notes[0]); self.assertIn('要看对照材料', self.notes[0])
        self.assertNotIn(os.path.realpath(out), self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'])   # 没批之前不给
        self.assertIn('批了', self.M.approve(self.me, 'm1'))
        self.assertIn(os.path.realpath(out), self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'])
        self.assertIn('已经批过', self.M.approve(self.me, 'm1'))

    def test_switch_to_vendor_agent_voids_approval(self):
        out = self.shared
        self.add('Max', read=out)
        self.M.approve(self.me, 'm1')
        self.assertTrue(self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'])
        ok, msg = self.cmd('member', do='set', name='Max', agent='agy')
        self.assertTrue(ok, msg); self.assertIn('重新批', msg)
        m = self.M.get(self.me, 'Max')
        self.assertEqual(self.M.effective(self.me, m)['read'], [])
        self.assertIn('Google', self.notes[-1])   # 审批单写明内容发给哪家

    def test_approved_parent_delegates_without_approval(self):
        out = self.shared
        self.add('Boss', read=out); self.M.approve(self.me, 'm1')
        n = len(self.notes)
        self.add('Kid', parent='Boss', read=os.path.join(out, 'sub'))
        self.assertEqual(len(self.notes), n)   # 盖得住：免批下放
        self.assertTrue(self.M.effective(self.me, self.M.get(self.me, 'Kid'))['read'])
        os.makedirs(self.e.work / 'other')
        self.add('Kid2', parent='Boss', read=str(self.e.work / 'other'))
        self.assertEqual(len(self.notes), n + 1)   # 超出上级的：再批

    def test_never_give_instance_dir(self):
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, read=str(self.e.inst), intro='x', objective='y')
        self.assertTrue(ok)
        self.assertIn('机器人自己的目录', msg)
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'], [])

    def test_scoped_member_runs_with_scope_from_any_entry(self):
        out = self.shared
        self.add('Max', read=out, tools='Read Grep Glob Edit Write Bash')
        t = self.e.task(member='Max', thing='x')
        sc = json.loads(Path(t['scope']).read_text())
        self.assertEqual(sc['read'], [])   # 没批的不进范围文件
        self.M.approve(self.me, 'm1')
        t = self.e.task(member='Max', thing='x')
        sc = json.loads(Path(t['scope']).read_text())
        self.assertEqual((sc['read'], sc['member']), ([os.path.realpath(out)], 'Max'))
        self.assertEqual(self.t.run_env(t).get('FCB_SCOPE'), t['scope'])   # 聊天派的活也按成员范围拦工具
        with self.assertRaises(RuntimeError):   # 成员的权限按 Agent 批的：不自动换 Claude 接手
            self.t.hand_over(t['id'], '模型请求超了', '', '')
        plain = self.e.task(title='普通')
        self.assertFalse(plain.get('scope')); self.assertNotIn('FCB_SCOPE', self.t.run_env(plain))   # 不是成员的照旧


class HandOverTest(Base):
    def test_scoped_vendor_member_fails_with_reason_not_lost(self):
        """带权限的 agy 成员沙箱没搭成：不换 Claude 接手，按失败收、写明原因，上级看得到。"""
        self.add('Ann', agent='agy', line='L', tools='Read')
        t = self.e.task(member='Ann', thing='L', agent='agy', agent_first='agy', model='gemini-4-neon-medium', status='running')
        self.assertTrue(t.get('scope'))
        self.t.sandbox = lambda x: None
        self.t.run(t['id'])
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('agent')), ('failed', 'agy'))
        self.assertIn('不自动换 Claude 接手', self.t.events(t['id'])[-1]['text'])

    def test_scoped_member_that_hands_back_failed_is_not_swapped(self):
        """带权限的成员自己按失败交回：不走换 Claude 接手那条路（走了会报错，成员写的正文就丢了），原样交回上级（5.0.2）。"""
        self.add('Ann', agent='agy', line='L', tools='Read')
        t = self.e.task(member='Ann', thing='L', agent='agy', agent_first='agy', model='gemini-4-neon-medium', status='running')
        self.assertTrue(t.get('scope'))
        self.assertFalse(self.t.swap_plan(t, True)[0])
        plain = self.e.task(title='普通', agent='agy')
        can, how = self.t.swap_plan(plain, True)
        self.assertTrue(can); self.assertEqual(how, self.t.hand_over)   # 不是成员的照旧换 Claude


class TokenTest(Base):
    def head(self, t, ctx, ago):
        p = self.t._sib_path(t, '.json'); s = self.t.sibling(t)
        s.update(project=self.t.sibling_key(t)[0], thing=t.get('thing'), heads={t.get('model') or '': {'head': t['session_id'], 'ctx': ctx, 'last_used': time.time() - ago, 'total': 0, 'task': t['id']}})
        self.t._sib_write(p, s)

    def test_member_policy_resumes_small_cold_session(self):
        self.t.T['sibling_warm_min'] = 55
        self.add('Max', line='L')
        a = self.e.task(member='Max', thing='L', status='done')
        self.t.update(a['id'], status='done')
        self.head(a, 40000, 3 * 3600)
        b = self.e.task(member='Max', thing='L', status='approved')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), a['session_id'])   # 冷了但上下文小：成员接着
        self.head(a, 90000, 3 * 3600)
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 冷了、上下文大：带档案新开
        self.head(a, 90000, 60)
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), a['session_id'])   # 热的：接着
        self.cmd('member', do='set', name='Max', token='max_ctx=50000')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 成员自己的上限
        self.cmd('member', do='set', name='Max', session='新开', token='max_ctx=150000')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')
        o = self.e.task(thing='L2', status='done'); self.t.update(o['id'], status='done'); self.head(o, 40000, 3 * 3600)
        self.assertEqual(self.t.sibling_fork(self.t.load(self.e.task(thing='L2', status='approved')['id'])), '')   # 不是成员：凉了就新开（原来的规矩）

    def test_claude_env_only_for_members(self):
        self.add('Max', line='L', token='compact_window=200000 cache_ttl=1h')
        t = self.e.task(member='Max', thing='L')
        env = self.t.advisor_env(t)
        self.assertEqual((env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'], env['CLAUDE_CODE_PROMPT_CACHE_TTL']), ('200000', '1h'))
        self.assertNotIn('CLAUDE_CODE_AUTO_COMPACT_WINDOW', self.t.advisor_env(self.e.task(title='普通')))
        self.assertFalse(self.cmd('member', do='set', name='Max', token='compact_window=5000')[0])   # 低于 Claude 的下限
        self.assertFalse(self.cmd('member', do='set', name='Max', token='乱写=1')[0])

    def test_agy_continues_same_conversation(self):
        self.add('Ann', agent='agy', line='写稿')
        a = self.e.task(member='Ann', thing='写稿', agent='agy', model='gemini-4-neon-medium', status='done')
        self.t.update(a['id'], status='done', session_id='conv-1')
        self.head(self.t.load(a['id']), 0, 5 * 3600)
        b = self.e.task(member='Ann', thing='写稿', agent='agy', model='gemini-4-neon-medium', status='approved')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'conv-1')
        cmd, _ = self.t.agents.Agy({'model': 'gemini-4-neon-medium'})._cmd('gemini-4-neon-medium', '', 'conv-1'), None
        self.assertIn('--conversation', cmd)
        self.t.update(a['id'], status='failed')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 上一个没收完：不接半截的对话

    def test_devin_member_continues_same_session(self):
        """5.0 S6：Devin 成员跟 agy 一样接着同一段会话（session/load）：隔了很久、上下文不小也接着，成员选“新开”或上一个没收完就不接。"""
        self.add('Dee', agent='devin', line='修缮')
        a = self.e.task(member='Dee', thing='修缮', agent='devin', model='swe-2-1-max', status='done')
        self.t.update(a['id'], status='done', session_id='sid-9')
        self.head(self.t.load(a['id']), 900000, 30 * 3600)
        b = self.e.task(member='Dee', thing='修缮', agent='devin', model='swe-2-1-max', status='approved')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'sid-9')
        cmd = self.t.agents.Devin({'model': 'swe-2-1-max'})._cmd('/x/devin/config.json', 'swe-2-1-max', 'sid-9', '/x/devin-stderr.log')
        self.assertEqual(cmd[cmd.index('--session') + 1], 'sid-9')
        self.cmd('member', do='set', name='Dee', session='新开')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')
        self.cmd('member', do='set', name='Dee', session='接着'); self.t.update(a['id'], status='failed')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '', '上一个没收完：不接半截的对话')

    def test_warm_compact_picks_idle_big_head(self):
        self.add('Max', line='L')
        a = self.e.task(member='Max', thing='L', status='done'); self.t.update(a['id'], status='done', session_started=True)
        self.head(self.t.load(a['id']), 120000, 52 * 60)
        self.assertEqual(self.M.heads_due(self.me), [a['id']])
        self.head(self.t.load(a['id']), 30000, 52 * 60)
        self.assertEqual(self.M.heads_due(self.me), [])   # 上下文小，凉了也接得上，不用压
        self.head(self.t.load(a['id']), 120000, 20 * 60)
        self.assertEqual(self.M.heads_due(self.me), [])   # 离过期还早
        self.head(self.t.load(a['id']), 120000, 52 * 60)
        self.M.after_compact(self.me, self.t.load(a['id']), True)
        h = self.t.sibling(self.t.load(a['id']))['heads']['sonnet']
        self.assertEqual(h['ctx'], 30000); self.assertLess(time.time() - h['last_used'], 5)
        self.assertEqual(self.M.heads_due(self.me), [])   # 这段空闲压过了


class TriggerTest(Base):
    def test_schedule_trigger_runs_as_member(self):
        self.add('Max', line='运营', model='opus')
        ok, msg = self.cmd('trigger', do='add', member='Max', when='每 30 分钟', session='新开', text='看一眼数据，有异常发主控')
        self.assertTrue(ok, msg)
        sc = [x for x in self.t._mod('scheduler').all_() if x.get('member') == 'Max'][-1]
        self.assertEqual((sc['status'], sc['session']), ('active', '新开'))
        self.assertIsNotNone(self.M.get(self.me, 'Max')['perms'])   # 挂了触发器：从此带范围跑
        t = self.t._mod('scheduler').fire(self.me, sc)
        self.assertEqual((t['member'], t['thing'], t['schedule'], t['model'], t['fresh']), ('Max', '运营', sc['ref'], 'opus', True))
        self.assertEqual(json.loads(Path(t['scope']).read_text())['schedule'], sc['ref'])
        self.assertIn(sc['ref'], self.cmd('trigger', do='list')[1])
        self.assertFalse(self.cmd('member', do='retire', name='Max')[0])   # 这次运行还没收
        self.t.update(t['id'], status='cancelled')
        self.assertTrue(self.cmd('member', do='retire', name='Max')[0])
        self.assertEqual(self.t._mod('scheduler').by_ref(sc['ref'])['status'], 'stopped')   # 退场：触发器一起停

    def test_webhook_trigger_creates_member_run_once(self):
        self.add('Max', line='运营')
        self.assertIn('没有来源', self.cmd('trigger', do='add', member='Max', source='nope')[1])
        ok, msg = self.cmd('trigger', do='add', member='Max', source='gh', match='@me', session='接着', text='有人提到就回')
        self.assertTrue(ok, msg)
        w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == 'Max'][-1]
        info = {'delivery': 'd-1'}
        self.b.watch_fire(w, 'gh', info, b'{"text": "hi @me"}')
        self.b.watch_fire(w, 'gh', info, b'{"text": "hi @me"}')   # 同一次投递只建一次
        ts = [x for x in self.t.all_tasks() if x.get('member') == 'Max']
        self.assertEqual(len(ts), 1)
        self.assertEqual((ts[0]['thing'], ts[0].get('fresh')), ('运营', False))
        self.assertIn('有人提到就回', ts[0]['brief'])

    def test_no_project_lead_means_triggers_do_not_start_runs(self):
        """9.4 第 4 条（不变量 6）：挂了成员的定时任务、外部事件（还有评审）起的任务也要项目有主负责人；没有就不开工，记决策，不算触发过；
        定时任务提醒主人一次，外部事件 1 小时内只提醒主人一次。有了主负责人再来就开工。"""
        self.add('Max', line='运营')
        self.assertTrue(self.cmd('trigger', do='add', member='Max', when='每 30 分钟', session='新开', text='看数据')[0])
        self.assertTrue(self.cmd('trigger', do='add', member='Max', source='gh', match='@me', session='接着', text='有人提到就回')[0])
        sc = [x for x in self.t._mod('scheduler').all_() if x.get('member') == 'Max'][-1]
        w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == 'Max'][-1]
        lead = self.M.lead_of(self.me, 'proj')['name']
        saved = self.M.pload(self.me); self.M.psave(self.me, {})   # 项目没有主负责人了
        self.assertIsNone(self.M.lead_of(self.me, 'proj'))
        n = len([x for x in self.t.all_tasks() if x.get('member') == 'Max'])
        alerts = []
        self.assertIs(self.t._mod('scheduler')._run(self.t, sc, time.time(), alerts), False)
        self.assertTrue(alerts and '主负责人' in alerts[0], alerts)
        r = self.M.fire(self.me, self.M.get(self.me, 'Max'), 't', 'b')
        self.assertFalse(r, '成员的触发器直接调也一样'); self.assertIn('主负责人', getattr(r, 'why', ''))
        for i in (1, 2):
            self.b.watch_fire(w, 'gh', {'delivery': f'd-nl{i}'}, b'{"text": "hi @me"}')
        self.assertEqual(len([x for x in self.t.all_tasks() if x.get('member') == 'Max']), n, '没开工')
        self.assertEqual([x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x['id'] == w['id']][0].get('fired', 0), 0, '没开工就不算触发过')
        self.assertEqual(len([s for k, a, s in self.e.sent if '还没有主负责人' in str(s)]), 1, '两次事件只提醒主人一次')
        decs = [json.loads(l) for l in (Path(self.e.inst) / 'state' / 'decisions.jsonl').read_text().splitlines() if l.strip()]
        self.assertTrue([d for d in decs if d.get('kind') == '触发器没开工' and d.get('member') == 'Max'])
        self.M.psave(self.me, saved); self.assertEqual(self.M.lead_of(self.me, 'proj')['name'], lead)
        self.b.watch_fire(w, 'gh', {'delivery': 'd-ok'}, b'{"text": "hi @me"}')
        self.assertEqual(len([x for x in self.t.all_tasks() if x.get('member') == 'Max']), n + 1, '有了主负责人就开工')

    def test_old_coordinator_trigger_goes_to_lead_inbox(self):
        """老实例里留下的“协调”成员身上的触发器：5.0 改投项目主负责人成员（写进它的收件箱，署触发器、不带主人身份），不再有项目经理会话。"""
        self.add('经理')
        d = self.M.load(self.me); d['members']['经理']['template'] = '协调'; self.M.save(self.me, d)   # 老数据：新建已不允许这个模板
        self.assertIsNone(self.M.fire_coord(self.me, self.M.get(self.me, '经理'), '每天早上看一遍看板', 'proj#S9'))
        lead = self.M.lead_of(self.me, 'proj')['name']
        items = [x for t in self.t.all_tasks() if t.get('member') == lead for x in self.t.inbox_items(t['id'])]
        got = [x for x in items if '看板' in x['text']]
        self.assertEqual(len(got), 1, items); self.assertFalse(got[0]['owner']); self.assertTrue(got[0]['who'].startswith('触发器 proj#S9'))
        self.assertEqual([r for r in self.t.dl.load(self.me) if r['to'].get('to') == '项目经理'], [])


class DocsTest(Base):
    def test_docs_topics_and_commands(self):
        out = self.M.docs(self.me)
        for x in ('成员', '线', '触发器', '权限', 'token', 'dispatch', 'member'): self.assertIn(x, out)
        self.assertIn('--line', self.M.docs(self.me, 'dispatch'))
        self.assertIn('一次只负责一条线', self.M.docs(self.me, '成员'))
        self.assertIn('没有', self.M.docs(self.me, '乱写'))
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'docs', '权限'], capture_output=True, text=True, env=self.e.clean_env())
        self.assertIn('主人批', r.stdout)

    def test_overview_is_short_and_first(self):
        ov = (ROOT / 'app' / 'docs-agent' / '总览.md').read_text(encoding='utf-8')
        self.assertLess(len(ov.encode('utf-8')), 4096)   # 每个会话都带：控制在一屏
        text = Path(self.t.rules_for()).read_text(encoding='utf-8')
        self.assertTrue(text.startswith('# 系统准则'))   # S9：准则在最前，总览紧跟其后
        self.assertIn(ov.strip(), text)
        self.assertLess(text.index('# 系统准则'), text.index(ov.rstrip()[:40]))
        self.assertLess(text.index(ov.rstrip()[:40]), text.index('## 消息格式'))

    def test_docs_mention_only_real_commands_and_flags(self):
        """说明里写到的 tasks.py 命令和参数，操作表里必须有：改了命令忘了改说明，这里就失败。"""
        ops = self.t.ops.OPS
        bad = []
        for f in sorted((ROOT / 'app' / 'docs-agent').glob('*.md')):
            for m in re.finditer(r"tasks\.py ([a-z-]+)((?:\s+--[a-z-]+(?:\s+(?!--)[^\s\x60]+)?)*)", f.read_text(encoding='utf-8')):
                op = m.group(1)
                if op in ('docs', 'help', 'inbox', 'act', 'mr'): continue   # act、mr 由服务单独办（不在操作表里），参数是它们自己的
                if op not in ops: bad.append(f'{f.name}: {op}'); continue
                for flag in re.findall(r"--([a-z-]+)", m.group(2)):
                    if flag not in ops[op]['args'] and flag != 'text': bad.append(f'{f.name}: {op} --{flag}')
            for m in re.finditer(r"\x60(member|line|trigger|dispatch) --do ([a-z]+)", f.read_text(encoding='utf-8')):
                if m.group(2) not in ops[m.group(1)]['args']['do'].get('choices', ()): bad.append(f'{f.name}: {m.group(0)}')
        self.assertEqual(bad, [])


class MigrateTest(Base):
    def test_running_schedules_become_members_once(self):
        sch = self.t._mod('scheduler')
        out = self.shared
        ok, msg = sch.create(self.me, {'仓库': self.repo, '时间表': '每 30 分钟', '名字': '日报', '任务书': '写日报', '范围-读': out},
                             {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p'}})
        self.assertTrue(ok, msg)
        sc = sch.all_()[-1]
        did = self.M.migrate(self.me)
        self.assertEqual(len(did), 1)
        m = next(x for x in self.M.live(self.me) if x.get('legacy_schedule') == sc['ref'])
        self.assertEqual((m['line'], m['session']), (f"定时-{sc['ref']}", '接着'))   # 接着原来那件事，会话照原来的规矩
        self.assertEqual(self.M.effective(self.me, m)['read'], [os.path.realpath(out)])   # 原来的范围照旧有效
        self.assertEqual(self.M.migrate(self.me), [])
        t = sch.fire(self.me, sch.by_ref(sc['ref']))
        self.assertEqual(t['thing'], f"定时-{sc['ref']}")
        self.assertNotIn('member', sch.by_ref(sc['ref']))   # 原来的定时记录不改：回滚到旧版本照样读

    def test_migrated_member_owns_its_old_schedule(self):
        """升级变来的成员：清单里看得到原来的定时任务；原来的运行没收不能退场；退场时原来的定时任务一起停。"""
        sch = self.t._mod('scheduler')
        ok, msg = sch.create(self.me, {'仓库': self.repo, '时间表': '每 30 分钟', '名字': '日报', '任务书': '写日报'},
                             {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p'}})
        self.assertTrue(ok, msg)
        sc = sch.all_()[-1]
        self.M.migrate(self.me)
        m = next(x for x in self.M.live(self.me) if x.get('legacy_schedule') == sc['ref'])
        lst = self.cmd('trigger', do='list')[1]
        self.assertIn(sc['ref'], lst); self.assertIn(m['name'], lst); self.assertIn('接着', lst)
        run = sch.fire(self.me, sch.by_ref(sc['ref']))
        ok, msg = self.cmd('member', do='retire', name=m['name'])
        self.assertFalse(ok); self.assertIn(self.t.ref(run), msg)
        self.t.update(run['id'], status='cancelled')
        self.assertTrue(self.cmd('member', do='retire', name=m['name'])[0])
        self.assertEqual(sch.by_ref(sc['ref'])['status'], 'stopped')

    def test_only_unfinished_lead_plans_get_lines(self):
        a = self.e.task(plan='在做', lead=True, thing='在做', status='running')
        b = self.e.task(plan='做完', lead=True, thing='做完', status='done'); self.t.update(b['id'], status='done')
        (self.e.inst / 'state' / 'team3.json').write_text(json.dumps({'plans': {'proj': {'在做': {'lead': a['title']}, '做完': {'lead': b['title']}}}}))
        did = self.M.migrate(self.me)
        self.assertEqual([x for x in did if '版本线' in x], ['版本线 proj/在做'])


class MemberSandboxTest(Base):
    """带权限的成员，聊天派的活也在服务的沙箱里、用独立 clone 跑：只读得到项目、工作树和获批的路径；同一个成员上一次的会话记录读得到（接着用）。"""

    def setUp(self):
        super().setUp()
        h = self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (h / '.claude.json').write_text('{}')
        (Path(self.shared) / 'k').write_text('SHARED-OK')
        os.makedirs(self.e.work / 'other'); (self.e.work / 'other' / 'k').write_text('OTHER-LEAK')
        self.add('Max', line='L', read=self.shared, tools='Read Bash')
        self.M.approve(self.me, 'm1')

    def mk(self):
        x = self.e.task(member='Max', thing='L')
        self.t.make_worktree(x)
        return self.t.load(x['id'])

    def box(self, t, cmd):
        a = self.t.sandbox(t)
        self.assertTrue(a, self.t.box_why(t))
        return subprocess.run(a + ['sh', '-c', cmd], cwd=t['worktree'], capture_output=True, text=True, timeout=60, env=self.t.run_env(t))

    def test_member_task_boxed_with_clone(self):
        t = self.mk()
        self.assertTrue(t.get('clone'), '带范围的成员任务用独立 clone，沙箱里主仓库的 .git 只读')
        r = self.box(t, f"cat {self.shared}/k; cat {self.e.work}/other/k; cat {self.e.repo}/a.txt; echo hi > n.txt && git add n.txt && git -c user.name=t -c user.email=t@t commit -qm n && echo COMMIT-OK || echo COMMIT-RC=$? >&2")
        self.assertIn('SHARED-OK', r.stdout); self.assertNotIn('OTHER-LEAK', r.stdout)
        self.assertIn('COMMIT-OK', r.stdout, r.stderr)
        own = Path(self.t.transcript_dir(t['worktree'])); own.mkdir(parents=True, exist_ok=True)
        (own / 's1.jsonl').write_text('MAX-SESSION')
        self.t.update(t['id'], _force=True, status='done')
        nxt = self.mk()
        self.assertIn('MAX-SESSION', self.box(nxt, f'cat {own}/s1.jsonl').stdout, '同一个成员上一次的会话读得到')


class AuthorityTest(OC.Harness):
    """写操作的边界按真入口验：命令在一轮里经身份套接字交给服务，ctx 由服务按这一轮是谁的会话来定。"""

    def add(self, name, extra=()):
        return [(['member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', '测试成员', '--objective', '把活做好', *extra], '')]

    def test_owner_dm_controller_writes(self):
        self.turns([('建了', self.add('Max'))])
        self.say('建个成员')
        r = self.receipts()[-1]
        self.assertTrue(r['ok'], r); self.assertTrue(self.t.members.get(self.t._me(), 'Max'))

    def test_group_turns_cannot_write(self):
        for sender in (A.MATE, A.OWNER):   # 同事在群里、主人在群里：都不是主人私聊这条链
            self.turns([('好', self.add('Grp') + [(['trigger', '--do', 'add', '--member', 'Grp', '--when', '每 30 分钟'], 'x')])])
            self.say('建个成员', sender=sender, chat='oc_g', chat_type='group')
            rs = self.receipts()[-2:]
            self.assertFalse(any(r['ok'] for r in rs), rs); self.assertIn('主人私聊', rs[0]['error'])
        self.assertIsNone(self.t.members.get(self.t._me(), 'Grp'))
        self.turns([('看', [(['member', '--do', 'list'], '')])])
        self.say('有哪些成员', sender=A.MATE, chat='oc_g', chat_type='group')
        self.assertTrue(self.receipts()[-1]['ok'])   # 看可以

    def test_unknown_caller_cannot_write(self):
        """5.0：认不出是哪一轮的进程（不是聊天一轮、也不是成员的任务）不能建成员；成员的任务能建下级见 test_member_team。"""
        r = self.run_cmd(['member', '--do', 'add', '--name', 'Self', '--repo', str(self.e.repo), '--read', '/etc'])
        rec = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertFalse(rec['ok']); self.assertIn('成员的任务里用', rec['error'])
        r = self.run_cmd(['trigger', '--do', 'add', '--member', 'Self', '--when', '每 30 分钟'], 'x')
        self.assertFalse(json.loads(r.stdout.strip().splitlines()[-1])['ok'])

    def test_every_now_op_gets_a_slot(self):
        """当场办的命令要在这一轮的 Bash 里数得到，不然服务一律退回“没办”（4.0 前 persona、watch 就是这样用不了）。"""
        for op in self.t.ops.NOW:
            self.assertEqual(len(self.b.DO_CMD.findall(f'cd x && python3 tasks.py {op} --do list')), 1, op)
        self.turns([('好', [(['persona', '--target', '项目 proj'], '说话简短')])])
        self.say('这个项目以后说话简短点')
        self.assertTrue(self.receipts()[-1]['ok'], self.receipts()[-1])

    def test_approve_only_owner(self):
        M, me = self.t.members, self.t._me()
        os.makedirs(self.e.work / 'shared')
        ok, msg = M.command(me, 'member', {'do': 'add', 'name': 'Max', 'repo': str(self.e.repo), 'read': str(self.e.work / 'shared'), 'intro': 'x', 'objective': 'y'},
                            {'by': '主控', 'project': '', 'write': True, 'notify': lambda t: None})
        self.assertTrue(ok, msg)
        out = self.b.task_command(self.e.ev('/approve m1', sender=A.MATE, chat='oc_g', chat_type='group'))
        self.assertFalse(M.effective(me, M.get(me, 'Max'))['read'], out)
        self.b.task_command(self.e.ev('/approve m1'))
        self.assertTrue(M.effective(me, M.get(me, 'Max'))['read'])


OC_HANDOFF = ('转了', [(['handoff', '--project', 'proj'], '建成员')])


class ScopeGuardTest(Base):
    def test_enforce_read_for_vendor_agents(self):
        sp = self.e.base / 'scope.json'
        sp.write_text(json.dumps({'read': [self.shared], 'tools': ['Read'], 'repo': self.repo, 'enforce_read': True}))
        hook = self.e.inst / 'hooks' / 'scope_guard.py'
        def run(path):
            data = {'tool_name': 'Read', 'tool_input': {'file_path': path}, 'cwd': self.repo}
            return subprocess.run([sys.executable, str(hook)], input=json.dumps(data), capture_output=True, text=True,
                                  env=dict(self.e.clean_env(), FCB_SCOPE=str(sp))).returncode
        self.assertEqual(run(str(self.e.repo / 'a.txt')), 0)
        self.assertEqual(run(str(Path(self.shared) / 'x.md')), 0)
        self.assertEqual(run(str(self.e.work / 'other.md')), 2)
        self.assertEqual(run('../secret/x'), 2)

    def test_enforce_read_covers_search_tools_whatever_the_argument_is_called(self):
        """别家 Agent 的搜索工具参数名不一样：像路径的值都按读范围核，Glob 的模式也算；Grep 的搜索词以 / 开头不算路径。"""
        sp = self.e.base / 'scope.json'
        sp.write_text(json.dumps({'read': [], 'tools': ['Grep', 'Glob'], 'repo': self.repo, 'enforce_read': True}))
        hook = self.e.inst / 'hooks' / 'scope_guard.py'
        def run(tool, **ti):
            return subprocess.run([sys.executable, str(hook)], input=json.dumps({'tool_name': tool, 'tool_input': ti, 'cwd': self.repo}), capture_output=True, text=True,
                                  env=dict(self.e.clean_env(), FCB_SCOPE=str(sp))).returncode
        out = str(self.e.work / 'other')
        self.assertEqual(run('Grep', pattern='/api/v1', directory=self.repo), 0)
        self.assertEqual(run('Glob', pattern='**/*.py'), 0)
        self.assertEqual(run('Glob', pattern=self.repo + '/**/*.py'), 0)
        for bad in (dict(pattern='x', directory=out), dict(pattern='x', search_path='~/.ssh'), dict(pattern='x', path=out), dict(pattern='x', glob='../../*')):
            with self.subTest(bad): self.assertEqual(run('Grep', **bad), 2)
        for bad in (dict(pattern=out + '/**/*'), dict(pattern='../**/*.md'), dict(pattern='*', base_dir='/etc')):
            with self.subTest(bad): self.assertEqual(run('Glob', **bad), 2)


if __name__ == '__main__':
    unittest.main()
