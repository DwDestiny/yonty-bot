"""任务回报先到项目经理：项目经理收尾或交给主控。

Input:  test_accept_flow.Inst 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import unittest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import V2Base, pm_or_ctrl  # noqa: E402


# ================= 1. 任务回报先到项目经理（方案 4.3 第 2 条、7.4）=================
class PmRelayTest(V2Base):
    def done_task(self, kind='done', text='结论：PASS\n合并请求 https://github.com/o/r/pull/7', **kw):
        t = self.task(status='done' if kind != 'question' else 'waiting', **kw)
        self.e.t.event(t['id'], kind, text)
        return self.e.t.load(t['id'])

    def test_report_goes_to_pm_session_not_controller(self):
        """完成回报排进 proj:<项目>:<受众> 的项目经理会话，那一轮带 FCB_LAYER=pm，提示里有任务回报和二选一的要求。"""
        self.e.respond = pm_or_ctrl('[处理掉] 小改动')
        t = self.done_task()
        self.e.tick()
        relays = [k for k, ev in self.e.enq if '"relay": true' in ev]
        self.assertEqual(relays, [f"proj:{t['project']}:p2p:oc_p"])
        s = self.e.streams[-1]
        self.assertEqual(s['env'].get('FCB_LAYER'), 'pm')
        self.assertIn('[任务回报]', s['prompt'])
        self.assertIn('tasks.py dismiss', s['prompt'])

    def test_absorbed_report_stays_with_pm(self):
        """项目经理写 [处理掉] 理由：不投给主控，理由进决策日志，聊天里不发东西。"""
        self.e.respond = pm_or_ctrl('[处理掉] 文档小改，不用报\n看过了，没问题')
        t = self.done_task()
        self.e.tick(); self.e.tick()
        self.assertFalse([r for r in self.recs() if r['to']['to'] == '主控'])
        d = [x for x in self.e.decisions() if x['kind'] == '项目经理处理掉']
        self.assertEqual(len(d), 1); self.assertIn('文档小改', d[0]['why'])
        self.assertNotIn('看过了，没问题', self.e.out())
        self.assertEqual(self.e.t.load(t['id'])['posted'], 1)

    def test_silent_pm_gets_auto_completion_to_controller(self):
        """项目经理既没上交也没写 [处理掉]：服务替它投一条完成给主控（结论行和链接），主控那一轮在派活的聊天会话里跑，回复发回派活的聊天。"""
        self.e.respond = pm_or_ctrl('看过了。', 'CTRL-已经知会主人')
        t = self.done_task()
        self.e.tick()
        rs = [r for r in self.recs() if r['to']['to'] == '主控']
        self.assertEqual(len(rs), 1)
        self.assertEqual(rs[0]['kind'], '完成'); self.assertEqual(rs[0]['about'], t['id'])
        self.assertIn('结论：PASS', rs[0]['text']); self.assertIn('pull/7', rs[0]['text'])
        self.assertIn('替项目经理投递', self.kinds())
        self.e.tick()
        self.assertIn('p2p:oc_p', [k for k, ev in self.e.enq if '"deliver"' in ev])
        self.assertNotEqual(self.e.streams[-1]['env'].get('FCB_LAYER'), 'pm')
        self.assertIn('CTRL-已经知会主人', self.e.out())

    def test_explicit_escalation_is_sent_once(self):
        """项目经理自己写了 [投递 主控 完成]：只有这一条，服务不再补投。"""
        self.e.respond = pm_or_ctrl('[投递 主控 完成]\nPM-结论 PASS，合并请求 pull/7')
        self.done_task()
        self.e.tick()
        rs = [r for r in self.recs() if r['to']['to'] == '主控']
        self.assertEqual(len(rs), 1); self.assertIn('PM-结论', rs[0]['text'])
        self.assertNotIn('替项目经理投递', self.kinds())

    def test_pm_answers_question_without_controller(self):
        """任务提问，项目经理用 [任务指令] 答了：答复进任务收件箱、任务接着跑，主控不收。"""
        t = self.task(status='waiting')
        ref = self.e.t.ref(t)
        self.e.respond = pm_or_ctrl(f'[任务指令] {ref} 加缓存，用 LRU')
        self.e.t.event(t['id'], 'question', '要不要加缓存？')
        self.e.tick()
        inbox = (self.e.inst / 'state' / 'tasks' / str(t['id']) / 'inbox.jsonl').read_text(encoding='utf-8')
        self.assertIn('用 LRU', inbox); self.assertIn('项目经理', inbox)
        self.assertIn(self.e.t.load(t['id'])['status'], ('approved', 'running'))   # 放行和开工可能在同一拍
        self.assertFalse([r for r in self.recs() if r['to']['to'] == '主控'])

    def test_unanswered_question_escalates_as_question(self):
        """项目经理没答提问也没写 [处理掉]：服务投一条“问题”给主控，要回复。"""
        self.e.respond = pm_or_ctrl('这个我定不了。')
        t = self.task(status='waiting')
        self.e.t.event(t['id'], 'question', '要不要改对外接口？')
        self.e.tick()
        rs = [r for r in self.recs() if r['to']['to'] == '主控']
        self.assertEqual([r['kind'] for r in rs], ['问题']); self.assertTrue(rs[0]['need'])
        self.assertIn('要不要改对外接口', rs[0]['text'])

    def test_pm_failure_falls_back_to_controller(self):
        """项目经理那一轮没跑成：回报原样退回派活的聊天会话（主控老路），保证至少送到一次。"""
        orig = self.e.b.stream_claude

        def stream(cmd, prompt, env, on_extra=None):
            if env.get('FCB_LAYER') == 'pm': return None, '', 1, 'boom'
            return orig(cmd, prompt, env, on_extra)
        self.e.b.stream_claude = stream
        self.e.respond = lambda p, env, c: 'CTRL-兜底汇报'
        self.done_task()
        self.e.tick(); self.e.tick()
        self.assertIn('回报退回主控', self.kinds())
        self.assertIn('CTRL-兜底汇报', self.e.out())

    def test_legacy_task_still_relays_to_controller(self):
        """1.x 留下来的任务（没有 v2 标记）照旧交给派活的聊天会话。"""
        t = self.e.task(status='done')
        self.e.t.event(t['id'], 'done', '做完了')
        self.e.tick()
        self.assertEqual([k for k, ev in self.e.enq if '"relay": true' in ev], ['p2p:oc_p'])


if __name__ == '__main__':
    unittest.main()
