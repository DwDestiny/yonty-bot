"""验收回放（acc-authz3，2026-12-14）：同事私聊直达成员的批准边界、任务可见性的对抗复验里找到的口子，写成红测试；产品代码补上后转绿。

Input:  test_ops_cmds.Harness（一次性临时实例、假 Claude、假 IM，不连任何真服务；项目 proj 的主负责人“负责人”）
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看约定。不改产品代码；每条红对应验收报告里的一条。单个测试方法可以点名跑。

约定（任务书 acc-authz3 复验）：
1. 同事私聊里叫成员名字直达，负责人顺着这话派出的活先等主人批，同事收一句“已请主人批准”。
   同事在同一会话里再提一件、负责人再派出一件，这句照回：不能因为这一轮会话是同一条消息开的头，后面的活就没回话。
2. 主人发起的在跑任务，同事私聊里叫成员名字的那句不能直接落进它的收件箱：docs/usage.md 对“短名#N 内容”写的边界是
   主人发的直接转、同事发的先交主控由主控决定转不转，叫名字是同一条路的另一种写法。
"""

import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_member_team as MT  # noqa: E402
import test_ops_cmds as OC  # noqa: E402


class DirectRoundNotice(OC.Harness):
    """同事私聊叫名字直达后，负责人在同一轮会话里接连派活，每件待批的活同事都要收到回话。"""

    def setUp(self):
        super().setUp()
        self.e.open_gate(workflow='')   # 这条链测发起人批准，不测方案闸门

    job = staticmethod(MT.InitiatorApproval.job)

    def mate_asks(self, words, title):
        """同事私聊叫名字直达；负责人交一件 [派活]。发话前清空回话，回来时 self.e.sent 里只有这件活引出的。"""
        self.say(words, sender=A.MATE, chat='oc_mate', chat_type='p2p')
        self.e.sent.clear()
        self.e.lead_script[:] = [self.job(self.e.repo, title)]
        self.wake_lead(); self.e.lead_step(); self.e.tick()
        return self.by(title)

    def test_second_request_in_the_same_round_is_told_again(self):
        """第一件活同事收“已请主人批准”；同一会话里再提一件、负责人再派出一件，同事要再收一句。"""
        first = self.mate_asks('负责人：帮我加一个导出 PDF', '导出 PDF')
        self.assertEqual(first['status'], 'pending', first)
        self.assertIn('已请主人批准', '\n'.join(c for a, _, c in self.e.sent if a == 'reply'), self.e.sent)

        self.e.sent.clear()
        second = self.mate_asks('负责人：再加一个打印按钮', '打印按钮')
        self.assertEqual(second['status'], 'pending', second)   # 批准闸门不受影响
        said = '\n'.join(c for a, _, c in self.e.sent if a == 'reply')
        self.assertIn('已请主人批准', said, '同一会话里第二件待批的活，同事也要收到“已请主人批准”')


class MateNamedLineIntoRunningTask(OC.Harness):
    """同事私聊叫名字直达，成员手上有主人发起的在跑任务：同事的话不能不经主控、不请主人批就落进这个任务。"""

    def setUp(self):
        super().setUp()
        self.e.open_gate(workflow='')   # 这条链测发起人批准，不测方案闸门

    def test_mate_named_line_does_not_drop_into_owners_running_task(self):
        run = self.e.task(title='主人的在跑活', member=MT.LEAD, thing='负责人-主人的在跑活', status='running')
        self.say('负责人：先别做主人那个，帮我把结果发我', sender=A.MATE, chat='oc_mate', chat_type='p2p')
        mine = [x for x in self.t.inbox_items(run['id']) if (x.get('initiator') or {}).get('id') == A.MATE or x.get('who') == '同事甲']
        self.assertFalse(mine, '同事叫名字的那句直接进了主人发起的在跑任务：' + repr(mine))


if __name__ == '__main__':
    unittest.main()
