"""盲写验收：负责人不设单任务预算，去掉“同类中位数×1.5”估法（5.5.0）。

Input:  test_accept_flow.Inst 的临时实例（假 lark-cli、假 systemd）；Claude 是本文件自己的假程序：记下每轮的命令行和提示，按每件任务排好的花费交结果，
        带 --max-budget-usd 时跟真 CLI 一样花到上限就停下（error_max_budget_usd），不带就从不因花费停
Output: unittest 结果
Pos:    tests/test_acc_budget_lead.py。只按说明书的新约定写，不看实现；在 origin/main 上跑是红的才算测到了改动。约定：
        1. 项目负责人的任务启动命令里没有 --max-budget-usd；花费记到超过 1 美元、超过 20 美元都不进检查点、不被截停，花费照常记
        2. 普通成员任务没人写预算时检查点是 budget_default，不随同类历史花费变；主人显式写的预算照旧生效
        3. 升级换模型、交接不再按同类中位数改预算；显式写的预算照旧
        4. 负责人交回不会以“预算只够”为由 BLOCKED：只写能用代码断言的部分（负责人提示里没有美元数字、交回不被服务改成 BLOCKED 或到检查点）；
           纯提示词的（交回怎么写、先派活）不写
"""
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402
import test_scenario_day as SD  # noqa: E402

LEAD = '负责人'
JOB = 'SCRM 复工：旧问题核对 + 三个大缺口'   # 主人派给 scrm 负责人的那件大活
FLAG = '--max-budget-usd'
DOLLARS = re.compile(r'(?:\$|\$US|USD|美元)\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:\$|USD|美元)')

# 假 Claude：跟 test_accept_flow.FAKE_CLAUDE 一样交回（tasks.py handback），另外
#   - 每轮的命令行和提示记到 FAKE_STATE/call-<任务号>-<第几次>.json
#   - FAKE_STATE/cost-<任务号>.txt 是这一轮交的 total_cost_usd（没排就是 0.1），reply-<任务号>.txt 是交回的话（跟场景回放的 script_reply 同一个文件）
#   - 命令行里有 --max-budget-usd N 且排的花费超过 N：照真 CLI 的做法停下，结果 subtype 是 error_max_budget_usd
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
if '--version' in sys.argv[1:]:
    print('claude-code 1.0.0'); sys.exit(0)
prompt = sys.stdin.read()
state, inst = os.environ['FAKE_STATE'], os.environ['FAKE_INST']
os.makedirs(state, exist_ok=True)
tid = os.environ.get('FCB_TASK_ID', '')
n = len([f for f in os.listdir(state) if f.startswith('call-' + tid + '-')])
json.dump({'argv': sys.argv[1:], 'prompt': prompt}, open(os.path.join(state, 'call-' + tid + '-' + str(n) + '.json'), 'w'))
def staged(name, default):
    p = os.path.join(state, name + '-' + tid + '.txt')
    return open(p, encoding='utf-8').read().strip() if os.path.exists(p) else default
cost = float(staged('cost', '0.1'))
p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
if '--max-budget-usd' in sys.argv[1:] and cost > float(sys.argv[sys.argv.index('--max-budget-usd') + 1]):
    p({'type': 'result', 'subtype': 'error_max_budget_usd', 'result': '干了一半', 'is_error': True, 'total_cost_usd': cost, 'session_id': 'sess-' + tid})
    sys.exit(0)
text = staged('reply', '做完了')
subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'handback', '--verdict', staged('verdict', 'done')], input=text, capture_output=True, text=True)
p({'type': 'system', 'subtype': 'init', 'session_id': 'sess-' + tid})
p({'type': 'result', 'subtype': 'success', 'result': text, 'is_error': False, 'total_cost_usd': cost, 'session_id': 'sess-' + tid})
'''


def flag_of(argv):
    """命令行里 --max-budget-usd 后面的数；没带这个参数返回 None。"""
    return float(argv[argv.index(FLAG) + 1]) if FLAG in argv else None


class Staged:
    """混进来：把夹具的假 Claude 换成本文件的，按任务排花费、读每轮的命令行和提示。"""

    def setUp(self):
        super().setUp()
        f = self.e.bin / 'claude'
        f.write_text(FAKE_CLAUDE, encoding='utf-8'); f.chmod(0o755)
        self.state = self.e.fake_state

    def stage(self, tid, cost=None, reply=None):
        self.state.mkdir(parents=True, exist_ok=True)
        if cost is not None: (self.state / f'cost-{tid}.txt').write_text(str(cost), encoding='utf-8')
        if reply is not None: (self.state / f'reply-{tid}.txt').write_text(reply, encoding='utf-8')

    def calls(self, tid):
        """这件任务每一轮启动 Claude 的 (命令行, 提示)，按先后。"""
        files = sorted(self.state.glob(f'call-{tid}-*.json'), key=lambda p: int(p.stem.rsplit('-', 1)[1]))   # 文件名末尾是第几次
        return [(c['argv'], c['prompt']) for c in (json.loads(p.read_text(encoding='utf-8')) for p in files)]

    def spent_on(self, *costs):
        """造同类历史：几个做完的活各花了这么多。"""
        for role, model, cost in costs:
            x = self.e.task(owner=False, title=f'历史 {role} {model} {cost}', role=role, model=model, status='done')
            self.t.update(x['id'], cost=cost, posted=99)


# ================= 一、负责人的任务：不传花费上限，花多了也不停 =================
class LeadHasNoCheckpoint(Staged, SD.Day):
    def lead_round(self):
        """项目负责人的一轮任务（夹具现成的 wake_lead：没有在跑的对话轮就起一轮并放出去，跟主人私聊把活交给它走的是同一个建任务入口）。"""
        return self.t.load(self.e.wake_lead()['id'])

    def finish(self, t):
        """项目负责人这一轮收掉（不真跑），下一句话才会新开一轮。"""
        self.t.update(t['id'], _force=True, status='done', posted=99); self.beat(2)

    def test_lead_task_starts_without_budget_flag_and_spending_over_1_and_20_is_not_stopped(self):
        """主人原话的情境：负责人接一件大活，同类活以前都只花几毛。它的命令行里没有 --max-budget-usd；
        这一轮花到 1.5 美元、下一轮花到 25 美元都照常交回（done），不进检查点、不停下等加预算，花费照常记。"""
        first = self.lead_round()
        self.spent_on(*[(first['role'], first['model'], 0.7)] * 3)   # 同角色同模型最近几个活各花 0.7：以前按中位数估出来的检查点不到 1.5
        self.finish(first)
        lead = self.lead_round()
        self.stage(lead['id'], cost=1.5, reply='已派出 3 件，等你定 1 件事')
        after = self.run_task(lead)
        argvs = [a for a, _ in self.calls(lead['id'])]
        self.assertTrue(argvs, self.table())
        for argv in argvs: self.assertIsNone(flag_of(argv), f'负责人的任务不带花费上限：{argv}')
        self.assertEqual(after['status'], 'done', self.t.events(lead['id']))
        self.assertFalse(after.get('checkpoint'), '负责人的任务不进检查点')
        self.assertEqual(after.get('cost'), 1.5, '花费照常记')
        self.beat(2)
        self.finish(lead)
        big = self.lead_round()
        # 这一轮分叉接着上一轮的会话，假 CLI 报的累计带着父会话花的 1.5：本轮自己花 25，报的累计是 26.5。
        # 依据（主幕僚裁定）：负责人不设预算只表现为不挂单任务检查点，花费记法跟普通任务完全一样，记账时减父会话底数
        self.stage(big['id'], cost=26.5, reply='已派出 5 件，等你定 2 件事')
        after = self.run_task(big)
        argvs = [a for a, _ in self.calls(big['id'])]
        self.assertTrue(argvs, self.table())
        for argv in argvs: self.assertIsNone(flag_of(argv), f'负责人的任务不带花费上限：{argv}')
        self.assertEqual(after['status'], 'done', self.t.events(big['id']))
        self.assertFalse(after.get('checkpoint'), '负责人的任务不进检查点')
        self.assertEqual(after.get('cost'), 25, '花费照常记')

    def test_lead_report_is_not_blocked_or_parked_for_spending_and_prompt_has_no_dollar_figure(self):
        """负责人花了很多以后交回：交回不被服务改成 BLOCKED、不按“到检查点”退回，它的话照原样到主人；
        给负责人的提示里不出现美元数字（提示里看不到预算，才不会以“预算只够”收尾）。"""
        lead = self.lead_round()
        self.stage(lead['id'], cost=25, reply='已派出 3 件，等你定 1 件事')
        after = self.run_task(lead)
        self.assertEqual(after['status'], 'done', self.t.events(lead['id']))
        self.assertEqual([e['kind'] for e in self.t.events(lead['id']) if e['kind'] in ('failed', 'question')], [], self.t.events(lead['id']))
        self.beat(3)
        said = [e['text'] for e in self.t.events(lead['id']) if e['kind'] == 'done'] + self.owner_saw()
        self.assertTrue(any('已派出 3 件，等你定 1 件事' in x for x in said), said)
        prompts = [p for _, p in self.calls(lead['id'])]
        self.assertTrue(prompts, self.table())
        for prompt in prompts:
            self.assertIsNone(DOLLARS.search(prompt), '负责人的提示里不出现美元数字：' + '\n'.join(m.group(0) for m in DOLLARS.finditer(prompt)))


# ================= 二、普通成员任务：没人写预算就是 budget_default =================
class MemberDefaultCheckpoint(Staged, TB.InstBase):
    def test_member_task_without_written_budget_is_budget_default_whatever_similar_tasks_cost(self):
        """同角色同模型的活以前各花 4、6、8 美元：没写预算的新活检查点还是 budget_default（20），不按中位数估。"""
        default = self.t.T['budget_default']
        self.spent_on(*[('排查', 'haiku', c) for c in (4, 6, 8)])
        x = self.t.load(self.e.task(owner=False, role='排查', model='haiku', title='没写预算的活')['id'])
        self.assertEqual(x['budget'], default)
        self.spent_on(*[('排查', 'haiku', c) for c in (0.2, 0.2, 100)])   # 历史变了，新活的检查点不变
        y = self.t.load(self.e.task(owner=False, role='排查', model='haiku', title='还是没写预算的活')['id'])
        self.assertEqual(y['budget'], default)

    def test_budget_written_by_owner_still_wins(self):
        """对照：同类历史再怎么估，主人显式写的预算照旧生效，派活时写的和“预算加到 X”都算。"""
        self.spent_on(*[('排查', 'haiku', c) for c in (4, 6, 8)])
        d = self.t.directive_of({'title': '主人定了预算的活', 'repo': str(self.e.repo), 'budget': '12（我定的）', 'member': 'tester'})
        x = self.t.load(self.t.create(**{k: v for k, v in d.items() if v != ''}, owner=False)['id'])
        self.assertEqual(x['budget'], 12)
        y = self.e.task(owner=False, role='排查', model='haiku', title='加预算的活')
        self.t.inbox_add(y['id'], '主人', True, '继续，预算加到 40')
        self.assertEqual(self.t.load(y['id'])['budget'], 40)


# ================= 三、升级换模型、交接：不按同类中位数改预算 =================
class NoMedianOnSwitch(Staged, TB.InstBase):
    def setUp(self):
        super().setUp()
        A.vendor_fakes(self.e)   # 交接要有别家能接：装假的 agy/devin

    def low_then_high(self, switch, role, task_model, history_model):
        """先在没有历史时建两件没写预算的活（task_model），各做一次 switch：第一件前面只有便宜的历史，第二件前面有贵的历史
        （history_model 是 switch 以后那一档的模型，历史按它造）。返回两件活 switch 后的预算。"""
        xs = [self.e.task(owner=False, title=f'{role} {task_model} {i}', role=role, model=task_model, verify='true') for i in (1, 2)]
        self.assertEqual([self.t.load(x['id'])['budget'] for x in xs], [self.t.T['budget_default']] * 2, '没写预算的活开工前是 budget_default')
        self.spent_on(*[(role, history_model, 0.2)] * 3)
        switch(xs[0]['id']); low = self.t.load(xs[0]['id'])['budget']
        self.spent_on(*[(role, history_model, 100)] * 3)
        switch(xs[1]['id']); high = self.t.load(xs[1]['id'])['budget']
        return low, high

    def test_escalation_does_not_take_budget_from_similar_history(self):
        """换高一档的模型接手（sonnet 的活升到 opus）：升档后的检查点不随 opus 同类活以前花多少变，也不降到 budget_default 以下。"""
        low, high = self.low_then_high(lambda tid: self.t.escalate(tid, '验证两次没过', '', '做完了'), '排查', 'sonnet', 'opus')
        self.assertEqual(low, high, '同类历史不同，升档后的检查点要一样')
        self.assertGreaterEqual(low, self.t.T['budget_default'])
        self.assertLessEqual(high, self.t.T['budget_default'] * 2)   # 至多按默认检查点给 xhigh 的系数抬一次，不按历史抬

    def test_handover_does_not_take_budget_from_similar_history(self):
        """换别家接手：交接后的检查点不随接手那一档同类活以前花多少变，也不降到 budget_default 以下。"""
        probe = self.e.task(owner=False, title='探路', role='排查', model='sonnet', verify='true')
        self.t.hand_over(probe['id'], '模型请求超了', '', '')
        back = self.t.load(probe['id'])['model']
        low, high = self.low_then_high(lambda tid: self.t.hand_over(tid, '模型请求超了', '', ''), '排查', 'sonnet', back)
        self.assertEqual(low, high, '同类历史不同，交接后的检查点要一样')
        self.assertGreaterEqual(low, self.t.T['budget_default'])
        self.assertLessEqual(high, self.t.T['budget_default'])

    def test_written_budget_survives_escalation_and_handover(self):
        """对照：主人或有权上级估过的预算，升档、交接都不动。"""
        x = self.e.task(owner=False, title='估过预算的活', role='排查', model='sonnet', verify='true', budget=12, budget_why='主控估：同类活一般 10 左右')
        self.spent_on(*[('排查', 'opus', 100)] * 3, *[('排查', 'sonnet', 0.2)] * 3)
        self.t.escalate(x['id'], '验证两次没过', '', '做完了')
        self.assertEqual(self.t.load(x['id'])['budget'], 12)
        y = self.e.task(owner=False, title='估过预算的活 2', role='排查', model='sonnet', verify='true', budget=12, budget_why='主控估：同类活一般 10 左右')
        self.t.hand_over(y['id'], '模型请求超了', '', '')
        self.assertEqual(self.t.load(y['id'])['budget'], 12)


if __name__ == '__main__':
    unittest.main()
