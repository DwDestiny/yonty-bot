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
        r = self.e.cli('send', '--to', '主人', '--kind', '完成', '--text', '我自己说的 EXPLICIT-1', FCB_TASK_ID=x['id'])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.finish(x, 'done', '做完了', body='我自己说的 EXPLICIT-1')
        self.assertEqual(self.e.out().count('EXPLICIT-1'), 1, self.e.out())

    def test_lead_question_goes_straight_to_owner_and_needs_a_reply(self):
        """主负责人的提问直达主人，标成要回复（主人引用回复就送回它）；不经主控。"""
        x = self.work(LEAD)
        self.finish(x, 'question', '要不要发 2.2.0？QUESTION-1', body='要不要发 2.2.0？QUESTION-1')
        d = [r for r in self.direct() if 'QUESTION-1' in r['text']]
        self.assertEqual(len(d), 1); self.assertTrue(d[0]['need']); self.assertEqual(d[0]['kind'], '问题')
        self.assertEqual((self.to_ctrl(), self.e.out().count('QUESTION-1')), ([], 1))


if __name__ == '__main__':
    unittest.main()
