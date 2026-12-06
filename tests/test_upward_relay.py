"""回程往上交（5.0）：下级成员的汇报只到自己的上级成员，主负责人的话原样直达主人，主控只收抄送；送不到才交主控。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 lark）；项目 proj 的主负责人“负责人”，它名下有下级“小乙”
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。原来在 test_pm_relay 里的“回报先到项目经理”换成新机制的同一组不变量（规格 2.3、12.3）
"""
import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

LEAD, SUB = '负责人', '小乙'


class Base(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self); self.b, self.t = self.e.b, self.e.t
        self.me = self.t._me()
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = self.t.members.command(self.me, 'member', dict(do='add', name=SUB, repo=str(self.e.repo), intro='测试下级', objective='把活做好', parent=LEAD), ctx)
        self.assertTrue(ok, msg)

    def work(self, who, **kw):
        """成员名下在跑的任务。"""
        return self.e.task(member=who, thing=f'成员-{who}', status='running', **kw)

    def finish(self, x, kind, text, **ev):
        self.t.update(x['id'], status='done' if kind == 'done' else 'waiting' if kind == 'question' else 'failed', _force=True)
        self.t.event(x['id'], kind, text, **ev)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()

    def lead_items(self):
        return [i for t in self.t.all_tasks() if t.get('member') == LEAD for i in self.t.inbox_items(t['id'])]

    def direct(self):
        return [r for r in self.t.dl.load(self.me) if r.get('direct')]

    def to_ctrl(self):
        return [r for r in self.t.dl.load(self.me) if r['to']['to'] == '主控']


class SubReportsGoUp(Base):
    def test_done_of_a_sub_goes_to_the_lead_inbox_only(self):
        """下级任务做完：写进上级成员的收件箱（署下级的名、留言、不带主人身份），不直接给主人发消息，主控也不被叫起来。"""
        x = self.work(SUB); n = len(self.e.streams)
        self.finish(x, 'done', '页面改好了', body='页面改好了')
        got = [i for i in self.lead_items() if '页面改好了' in i['text']]
        self.assertEqual(len(got), 1, self.lead_items())
        self.assertEqual((got[0]['kind'], got[0]['owner']), ('留言', False)); self.assertIn(SUB, got[0]['who'])
        self.assertEqual(self.direct(), []); self.assertNotIn('页面改好了', self.e.out())
        self.assertEqual((self.to_ctrl(), len(self.e.streams)), ([], n), '主控没收到、没被叫起来')
        self.assertEqual(self.t.load(x['id'])['posted'], 1)

    def test_report_up_to_a_member_is_logged_in_cc_as_arrow_member(self):
        """下级的完成交给上级成员：抄送账记一行“小乙 →负责人”（规格 12.8，主控靠它看往来）；没送到的不记。"""
        x = self.work(SUB); self.finish(x, 'done', '页面改好了 CC-UP', body='页面改好了 CC-UP')
        rows = [r for r in self.b.cc_rows() if 'CC-UP' in r['text']]
        self.assertEqual([(r['who'], r['dir']) for r in rows], [(SUB, f'→{LEAD}')], self.b.cc_rows())
        d = self.t.members.load(self.t._me()); d['members'][LEAD]['status'] = 'retired'; self.t.members.save(self.t._me(), d)   # 上级退场：送不到，交主控，不记 →负责人
        y = self.work(SUB, title='再来'); self.finish(y, 'done', '又做完了 CC-NO', body='又做完了 CC-NO')
        self.assertEqual([r for r in self.b.cc_rows() if 'CC-NO' in r['text'] and r['dir'] == f'→{LEAD}'], [])

    def test_sub_failure_and_question_go_to_the_lead_too(self):
        """下级失败、提问同样只到上级成员：上级用 instruct 答，主人和主控都不收。"""
        a = self.work(SUB); self.finish(a, 'failed', '测试挂了', body='测试挂了')
        b = self.work(SUB, title='问'); self.finish(b, 'question', '用 A 方案还是 B 方案？', body='用 A 方案还是 B 方案？')
        texts = [i['text'] for i in self.lead_items()]
        self.assertTrue(any('测试挂了' in x for x in texts) and any('A 方案还是 B 方案' in x for x in texts), texts)
        self.assertEqual((self.direct(), self.to_ctrl()), ([], []))
        head, outs = self.e.as_lead(f'[任务指令] {self.t.ref(b)}\n用 A 方案')   # 负责人（成员）在自己的任务里答
        self.assertIn('ok', outs[0], outs)
        it = self.t.inbox_items(b['id'])[-1]
        self.assertEqual((it['text'], it['who'], it['owner'], it['kind']), ('用 A 方案', LEAD, False, '指令'))

    def test_sub_send_to_controller_is_rerouted_up(self):
        """下级任务里用 send --to 主控 交“完成”：改投上级成员，不进主控。"""
        x = self.work(SUB)
        r = self.e.cli('send', '--to', '主控', '--kind', '完成', '--text', '做完了 UP-1', FCB_TASK_ID=x['id'])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertTrue([i for i in self.lead_items() if '做完了 UP-1' in i['text']], self.lead_items())
        self.assertEqual(self.to_ctrl(), [])


class FallbackToController(Base):
    def test_retired_member_report_wakes_the_controller_once(self):
        """成员已经退场、回报送不到：兜底叫醒主控转述，主人至少收到一次（规格 12.3）；不是静默丢掉。"""
        x = self.work(SUB); n = len(self.e.streams)
        M = self.t.members; d = M.load(self.me); d['members'][SUB]['status'] = 'retired'; M.save(self.me, d)
        self.finish(x, 'done', '结论：做完了 FALLBACK-1', body='结论：做完了 FALLBACK-1')
        self.assertGreater(len(self.e.streams), n, '主控被叫起来了')
        self.assertEqual((self.direct(), [i for i in self.lead_items() if 'FALLBACK-1' in i['text']]), ([], []))
        self.assertEqual(self.t.load(x['id'])['posted'], 1)


    def test_task_without_member_goes_to_controller_not_to_a_guessed_lead(self):
        """项目有主负责人，但这个任务没挂成员（老任务、定时留下的）：回报交主控，不猜给负责人（规格 12.3）。"""
        x = self.e.task(thing='老任务', status='running'); self.assertFalse(self.t.load(x['id']).get('member'))
        tx = self.t.load(x['id']); lead = self.t.members.lead_of(self.me, tx.get('project') or '', tx.get('repo') or '')
        self.assertEqual((lead or {}).get('name'), LEAD, '前提：按项目或仓库能找到主负责人，才测得出“不猜”')
        n = len(self.e.streams)
        self.finish(x, 'done', '结论：老任务做完了 NOMEM-1')
        self.assertEqual(self.lead_items(), [], '没往负责人的收件箱里塞')
        self.assertGreater(len(self.e.streams), n, '主控被叫起来了'); self.assertEqual(self.t.load(x['id'])['posted'], 1)


class LeadSteersSub(Base):
    def test_checkpoint_and_auto_follow_cap_still_guard_the_leads_instruct(self):
        """原 test_state_edges / test_relay_silent_cap 的闸门换到新入口：上级成员给停在检查点的下级说“继续”不放行（要写预算加到 X，且预算归主人）；自动追加到上限不再转。"""
        x = self.work(SUB); self.t.update(x['id'], status='waiting', checkpoint=True, auto_follow=3, _force=True)
        head, outs = self.e.as_lead(f"[任务指令] {self.t.ref(x)}\n继续")
        self.assertIn('检查点', outs[0].get('err', ''), outs); self.assertEqual(self.t.load(x['id'])['status'], 'waiting')
        self.assertEqual([i for i in self.t.inbox_items(x['id']) if i['text'] == '继续'], [])
        y = self.work(SUB, title='多'); self.t.update(y['id'], status='waiting', auto_follow=self.b.RELAY_MAX, _force=True)
        head, outs = self.e.as_lead(f"[任务指令] {self.t.ref(y)}\n再做一遍")
        self.assertIn('自动追加', outs[0].get('err', ''), outs); self.assertEqual(self.t.load(y['id'])['status'], 'waiting')
        z = self.work(SUB, title='少'); self.t.update(z['id'], status='waiting', auto_follow=1, _force=True)   # 对照：没到上限照转，并占一次
        head, outs = self.e.as_lead(f"[任务指令] {self.t.ref(z)}\n再做一遍")
        self.assertIn('ok', outs[0], outs); self.assertEqual((self.t.load(z['id'])['status'], self.t.load(z['id'])['auto_follow']), ('approved', 2))


class LeadContinuesAfterReport(Base):
    def job(self, title):
        return (f"[派活]\n仓库: {self.e.repo}\n标题: {title}\n角色: 开发\n验证: true\n任务书:\n做\n已核实: 读过代码\n边界: 空、失败照旧\n验收: true\n交回: 输出\n[/派活]\n")

    def test_lead_dispatches_the_next_job_in_the_round_a_report_woke(self):
        """下级的回报叫醒闲着的主负责人（原 test_pm_dispatch_from_report、test_continues_without_owner_word）：它这一轮接着派下一件，照常开工；这一轮本身不带主人身份（FCB_OWNER=0），派出去的活也不带；主人一句话没说。"""
        x = self.work(SUB); self.finish(x, 'done', '甲做完了 NEXT-1', body='甲做完了 NEXT-1')
        rounds = [t for t in self.t.all_tasks() if t.get('member') == LEAD and t.get('chat')]
        self.assertEqual(len(rounds), 1, '回报起了负责人的一轮'); rd = rounds[0]
        self.assertIn(rd['status'], ('approved', 'running')); self.assertFalse(rd['requester']['owner'])
        self.assertTrue([i for i in self.t.inbox_items(rd['id']) if 'NEXT-1' in i['text']])
        if rd['status'] != 'running': self.t.update(rd['id'], status='running', turn=1, launched=time.time())
        self.assertEqual(self.t.run_env(self.t.load(rd['id']))['FCB_OWNER'], '0', '那一轮本身不带主人权限')
        head, outs = self.e.as_lead(self.job('乙'))
        self.assertIn('ok', outs[0], outs)
        y = [t for t in self.t.all_tasks() if t['title'] == '乙'][0]
        self.assertIn(y['status'], ('approved', 'running')); self.assertFalse(y['requester'].get('owner')); self.assertEqual(y['requester'].get('member'), LEAD)


class ScheduleRunBlocked(Base):
    BLOCKED = '结论：BLOCKED（任务交回：卡住了 SCH-BLK）'

    def test_blocked_run_of_a_sub_goes_to_its_lead_without_the_owner_saying_continue(self):
        """主人建的定时任务某次运行卡住（原 test_owner_schedule_run_blocked_goes_back_to_pm）：回报写进挂的那个成员的上级的收件箱，叫醒它去查；不用主人说“继续”，主控也不被叫起来。"""
        x = self.work(SUB, schedule='proj#S1', requester={'channel': 'feishu', 'id': 'schedule', 'name': '定时任务', 'owner': False}); n = len(self.e.streams)
        self.finish(x, 'failed', self.BLOCKED, body=self.BLOCKED)
        got = [i for i in self.lead_items() if 'SCH-BLK' in i['text']]
        self.assertEqual(len(got), 1, self.lead_items()); self.assertEqual((got[0]['kind'], got[0]['owner']), ('留言', False))
        rounds = [t for t in self.t.all_tasks() if t.get('member') == LEAD and t.get('chat')]
        self.assertEqual(len(rounds), 1, '卡住的回报叫醒了闲着的上级去查'); self.assertFalse(rounds[0]['requester']['owner'])
        self.assertEqual((self.direct(), self.to_ctrl(), len(self.e.streams)), ([], [], n), '主人没被打扰，主控没被叫起来')

    def test_blocked_run_of_the_lead_itself_goes_straight_to_the_owner(self):
        """卡住的是主负责人自己名下的定时运行：原样直达主人（它没有上级成员），主控不转述。"""
        x = self.work(LEAD, schedule='proj#S2', requester={'channel': 'feishu', 'id': 'schedule', 'name': '定时任务', 'owner': False}); n = len(self.e.streams)
        self.finish(x, 'failed', self.BLOCKED, body=self.BLOCKED)
        self.assertEqual(len([r for r in self.direct() if 'SCH-BLK' in r['text']]), 1, self.direct())
        self.assertEqual((self.to_ctrl(), len(self.e.streams)), ([], n))


class LeadReportsGoToOwner(Base):
    def test_silent_lead_still_reaches_owner_once(self):
        """主负责人做完没自己发话：主人仍收到一条服务发的完成（结论行），不是空的、也不署成员的名。"""
        x = self.work(LEAD)
        self.finish(x, 'done', '结论：做完了 SILENT-1')
        d = [r for r in self.direct() if 'SILENT-1' in r['text']]
        self.assertEqual(len(d), 1, self.direct())
        self.assertTrue(d[0].get('svc')); self.assertEqual(self.e.out().count('SILENT-1'), 1)
        self.assertEqual(self.to_ctrl(), [])

    def test_explicit_completion_is_sent_once(self):
        """主负责人自己用 send 交了完成：原样发主人；任务收尾时服务不再补一条重复的。"""
        x = self.work(LEAD)
        self.t.dl.submit(self.me, self.t.dl.task_sender(self.me, x), '主人', '完成', '我自己说的 EXPLICIT-1')   # 进程内：有 bridge 签名，命令行里没有
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([r for r in self.direct() if 'EXPLICIT-1' in r['text']]), 1, self.direct())   # 先确认 send 真的投出去了
        self.finish(x, 'done', '做完了', body='我自己说的 EXPLICIT-1')
        self.assertEqual(self.e.out().count('EXPLICIT-1'), 1, self.e.out())
        self.assertEqual(len([r for r in self.direct() if 'EXPLICIT-1' in r['text']]), 1)

    def test_explicit_completion_via_send_now_is_sent_once(self):
        """同上，但 send 走服务收到 tasks.py send 后办事的那一步 send_now（在 bridge 进程里，有签名）：收尾仍不补重复的。"""
        x = self.work(LEAD)
        out = self.b.send_now({'task': x['id'], 'type': 'task'}, {'op': 'send', 'to': '主人', 'kind': '完成', 'text': '命令入口说的 EXPLICIT-2'})
        self.assertIn('ok', out, out)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([r for r in self.direct() if 'EXPLICIT-2' in r['text']]), 1, self.direct())
        self.finish(x, 'done', '做完了', body='命令入口说的 EXPLICIT-2')
        self.assertEqual(self.e.out().count('EXPLICIT-2'), 1, self.e.out())
        self.assertEqual(len([r for r in self.direct() if 'EXPLICIT-2' in r['text']]), 1)

    def test_lead_question_goes_straight_to_owner_and_needs_a_reply(self):
        """主负责人的提问直达主人，标成要回复（主人引用回复就送回它）；不经主控。"""
        x = self.work(LEAD)
        self.finish(x, 'question', '要不要发 2.2.0？QUESTION-1', body='要不要发 2.2.0？QUESTION-1')
        d = [r for r in self.direct() if 'QUESTION-1' in r['text']]
        self.assertEqual(len(d), 1); self.assertTrue(d[0]['need']); self.assertEqual(d[0]['kind'], '问题')
        self.assertEqual((self.to_ctrl(), self.e.out().count('QUESTION-1')), ([], 1))


if __name__ == '__main__':
    unittest.main()
