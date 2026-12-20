"""任务的交回、提问、进展走命令（docs/archive/plan-protocol.md 第 1 步）：结局按字段算，没交回不算做完；聊天的不回话用 tasks.py quiet。

Input:  test_accept_flow 的临时实例（假 Claude 按计划跑 tasks.py 命令）、test_team 的临时实例（聊天轮）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。起因：没写“结论:”的任务被当成做完，等它的任务直接开工
"""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as AF
import test_team as TT
import time
from pathlib import Path
from test_accept_flow import Inst  # noqa: E402

# 假 Claude：第 n 次调用照 plan.json 的第 n 步跑 tasks.py 命令，再交一条回复
FAKE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
prompt = sys.stdin.read()
st, inst = os.environ['FAKE_STATE'], os.environ['FAKE_INST']
n = len([f for f in os.listdir(st) if f.startswith('call')])
json.dump({'prompt': prompt}, open(os.path.join(st, f'call{n}.json'), 'w'))
plan = json.load(open(os.path.join(st, 'plan.json')))
step = plan[min(n, len(plan) - 1)]
for c in step.get('cli', []):
    r = subprocess.run([sys.executable, os.path.join(inst, 'tasks.py')] + c['args'], input=c.get('stdin', ''), capture_output=True, text=True)
    open(os.path.join(st, f'cli{n}.txt'), 'a').write(r.stdout + r.stderr + 'rc=%d\n' % r.returncode)
print(json.dumps({'type': 'system', 'subtype': 'init'}), flush=True)
print(json.dumps({'type': 'result', 'result': step.get('text', ''), 'is_error': False, 'total_cost_usd': 0.1, 'session_id': 's%d' % n}), flush=True)
'''

HB = lambda v, body='', *ev: {'args': ['handback', '--verdict', v] + [x for e in ev for x in ('--evidence', e)], 'stdin': body}


class TaskHandback(unittest.TestCase):
    def setUp(self):
        self.e = AF.Inst(self)
        (self.e.bin / 'claude').write_text(FAKE)
        self.e.fake_state.mkdir(parents=True, exist_ok=True)

    def run_plan(self, plan, **kw):
        (self.e.fake_state / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False))
        x = self.e.task(**kw); self.e.t.run(x['id'])
        return self.e.t.load(x['id']), self.e.t.events(x['id'])

    def calls(self): return len(list(self.e.fake_state.glob('call*.json')))
    def prompt(self, n): return json.loads((self.e.fake_state / f'call{n}.json').read_text())['prompt']
    def cli_out(self, n=0): return (self.e.fake_state / f'cli{n}.txt').read_text()
    def decisions(self):
        f = self.e.inst / 'state' / 'decisions.jsonl'
        return f.read_text(encoding='utf-8') if f.exists() else ''

    def test_done_by_command(self):
        t, ev = self.run_plan([{'cli': [HB('done', '改好了登录页，单测全过', 'logs/test.log')], 'text': '好了'}])
        self.assertEqual(t['status'], 'done', ev)
        self.assertIn('改好了登录页，单测全过', ev[-1]['text']); self.assertIn('证据：logs/test.log', ev[-1]['text'])
        self.assertEqual(self.calls(), 1)
        self.assertEqual(json.loads(self.cli_out().splitlines()[0])['ok'], True)
        self.assertNotIn('旧写法交回', self.decisions())

    def test_blocked_by_command_fails_without_text_verdict(self):
        """正文里一句“结论”都没写，照样按字段算卡住。"""
        t, ev = self.run_plan([{'cli': [HB('blocked', '测试库连不上')], 'text': '都弄好了'}])
        self.assertEqual(t['status'], 'failed', ev)
        self.assertIn('结论：BLOCKED（任务交回：卡住了）', ev[-1]['text']); self.assertIn('测试库连不上', ev[-1]['text'])

    def test_ask_waits(self):
        t, ev = self.run_plan([{'cli': [{'args': ['ask', '--text', '用 A 方案还是 B 方案？我建议 A']}], 'text': '两个都能做，A 改动小'}])
        self.assertEqual(t['status'], 'waiting', ev)
        self.assertEqual(ev[-1]['kind'], 'question')
        self.assertIn('我建议 A', ev[-1]['text']); self.assertIn('A 改动小', ev[-1]['text'])

    def test_progress_is_forwarded_at_once(self):
        t, ev = self.run_plan([{'cli': [{'args': ['progress', '--text', '计划定了']}, HB('done', '做完')]}])
        self.assertIn(('progress', '计划定了'), [(e['kind'], e['text']) for e in ev])
        self.assertEqual(t['status'], 'done')

    def test_missing_handback_is_sent_back_once_then_fails(self):
        t, ev = self.run_plan([{'text': '做完了'}])
        self.assertEqual(self.calls(), 2)
        self.assertTrue(self.prompt(1).startswith('[交回]')); self.assertIn('tasks.py handback --verdict done|blocked|failed', self.prompt(1))
        self.assertEqual(t['status'], 'failed', ev)
        self.assertIn('没交回结局', ev[-1]['text'])
        self.assertNotIn('done', [e['kind'] for e in ev])

    def test_handback_after_nudge_counts(self):
        t, ev = self.run_plan([{'text': '做完了'}, {'cli': [HB('done', '补交：做完了')], 'text': '交了'}])
        self.assertEqual((t['status'], self.calls()), ('done', 2), ev)

    def test_old_text_verdict_is_sent_back_once(self):
        """3.27：旧会话照旧写“结论:”，不认，退回一次让它用命令交；交了照命令算。"""
        t, ev = self.run_plan([{'text': '结论: BLOCKED 前置没满足\n没跑起来'}, {'cli': [HB('blocked', '前置没满足')], 'text': '交了'}])
        self.assertEqual((t['status'], self.calls()), ('failed', 2), ev)
        self.assertIn('写在文字里的这些服务不执行', self.prompt(1)); self.assertIn('tasks.py handback', self.prompt(1))
        self.assertIn('前置没满足', ev[-1]['text'])

    def test_old_text_question_twice_is_not_a_question(self):
        """3.27：退回以后还只写 [提问]：不当提问挂起等答复，按没交回结局收尾。"""
        t, ev = self.run_plan([{'text': '[提问] 用哪个端口？'}, {'text': '[提问] 用哪个端口？'}])
        self.assertEqual(self.calls(), 2)
        self.assertNotEqual(t['status'], 'waiting', ev); self.assertNotIn('question', [e['kind'] for e in ev])

    def test_verify_command_decides_when_no_handback(self):
        """定了验证命令的，没交回也不退回：服务复跑的验证就是结局。"""
        t, ev = self.run_plan([{'text': '做完了'}], verify='true')
        self.assertEqual((t['status'], self.calls()), ('done', 1), ev)
        self.assertIn('结论：PASS', ev[-1]['text'])

    def test_failed_handback_is_not_overridden_by_passing_verify(self):
        t, ev = self.run_plan([{'cli': [HB('failed', '需求做不了')], 'text': ''}], verify='true')
        self.assertEqual(t['status'], 'failed', ev)

    def test_service_notes_are_kept_after_handback_text(self):
        """交回的总结换掉最后一条回复，服务自己补的话（超了估计）照样接在后面。"""
        t, ev = self.run_plan([{'cli': [HB('done', '交回的总结')], 'text': '回复'}], budget=0.05, budget_why='测试')
        self.assertIn('交回的总结', ev[-1]['text']); self.assertIn('超过派活时的估计', ev[-1]['text'])

    def test_last_handback_of_the_turn_wins(self):
        t, ev = self.run_plan([{'cli': [HB('blocked', '先卡住'), HB('done', '又弄好了')]}])
        self.assertEqual(t['status'], 'done', ev); self.assertIn('又弄好了', ev[-1]['text'])

    def test_stale_handback_from_earlier_turn_is_ignored(self):
        x = self.e.task()
        self.e.t.task_op(self.e.t.load(x['id']), 'handback', {'verdict': 'done', 'text': '旧的'})
        self.e.t.update(x['id'], turn=2)
        self.assertIsNone(self.e.t.handback_take(x['id']))

    def test_bad_requests_get_json_errors(self):
        x = self.e.task()
        r = self.e.cli('handback', '--verdict', 'ok', FCB_TASK_ID=x['id'])
        self.assertEqual(r.returncode, 1); self.assertFalse(json.loads(r.stdout)['ok']); self.assertIn('hint', json.loads(r.stdout))
        r = self.e.cli('ask', '--text', '问一下')   # 不在任务里
        self.assertEqual(r.returncode, 1); self.assertIn('只在任务里用', json.loads(r.stdout)['error'])
        self.e.t.update(x['id'], status='done')
        r = self.e.cli('handback', '--verdict', 'done', FCB_TASK_ID=x['id'])
        self.assertEqual(r.returncode, 1)
        with self.assertRaises(ValueError): self.e.t.task_op(self.e.t.load(x['id']), 'handback', {'verdict': 'done', 'bogus': 1})

    def test_help_and_prompt_come_from_the_table(self):
        r = self.e.cli('help')
        for op in ('handback', 'ask', 'progress', 'quiet'): self.assertIn(f'tasks.py {op}', r.stdout)
        t, _ = self.run_plan([{'cli': [HB('done', 'x')]}])
        p = self.prompt(0)
        for op in ('handback', 'ask', 'progress'): self.assertIn(self.e.t.ops.usage(op, self.e.t.TASKS_CMD), p)
        self.assertNotIn('[提问]', p); self.assertNotIn('[进展]', p)
        self.assertNotIn('cd ' + str(self.e.t.ROOT), p, '提示里不让任务 cd 出工作树')


class OverSocket(unittest.TestCase):
    """生产上走的路：bridge 的套接字按来访进程认是哪个任务，不看环境变量。"""

    def setUp(self):
        self.e = AF.Inst(self, cfg_patch=lambda c: c['tasks'].update(identity_fallback=False))
        srv = self.e.b.ident_start(); self.addCleanup(srv.close)
        self.x = self.e.task()
        self.addCleanup(self.e.b.ungrant, os.getpid())

    def call(self, *args, stdin=''):
        import subprocess
        return subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *args], input=stdin, capture_output=True, text=True,
                              env=self.e.clean_env(), timeout=60)

    def test_task_process_hands_back_over_socket(self):
        self.e.b.grant(os.getpid(), {'task': self.x['id']})
        r = self.call('handback', '--verdict', 'blocked', '--evidence', 'logs/a.log', stdin='端口被占')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertTrue(json.loads(r.stdout)['ok'])
        hb = self.e.t.handback_take(self.x['id'])
        self.assertEqual((hb['verdict'], hb['text'], hb['evidence']), ('blocked', '端口被占', ['logs/a.log']))
        r = self.call('progress', '--text', '过半了')
        self.assertEqual(r.returncode, 0, r.stdout); self.assertEqual(self.e.t.events(self.x['id'])[-1]['text'], '过半了')

    def test_chat_session_cannot_hand_back_for_a_task(self):
        self.e.b.grant(os.getpid(), {'key': 'p2p:oc_p'})
        r = self.call('handback', '--verdict', 'done', stdin='x')
        self.assertEqual(r.returncode, 1); self.assertIn('只在任务里用', json.loads(r.stdout)['error'])
        self.assertIsNone(self.e.t.handback_take(self.x['id']))

    def test_unknown_caller_is_refused_even_with_task_env(self):
        import subprocess
        env = dict(self.e.clean_env(), FCB_TASK_ID=str(self.x['id']))
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'handback', '--verdict', 'done'], input='x',
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 1, r.stdout); self.assertIsNone(self.e.t.handback_take(self.x['id']))


class ChatQuiet(TT.Base):
    def respond_with(self, *turns):
        q = list(turns)
        def respond(prompt, env, cmd):
            self.prompts.append(prompt)
            text, quiet = q.pop(0) if q else ('', False)
            if quiet: self.b.BOXES[env['FCB_BOX']]['quiet'] = True
            return text
        self.prompts = []
        self.e.respond = respond

    def run_turn(self, interactive=True):
        s = self.b.get_session('p2p:oc_q')
        return self.b.run_claude('p2p:oc_q', s, 'x', True, True, 'oc_q', quiet=True, interactive=interactive)

    def test_quiet_means_silent(self):
        self.respond_with(('', True))
        self.assertTrue(self.b.team.SILENT.match(self.run_turn(interactive=False)))
        self.assertEqual(len(self.prompts), 1)

    def test_quiet_wins_over_trailing_words(self):
        """跑了 quiet 又顺手写一句（“Nothing new for 某某 here.”）：不发，写的字记进决策日志。"""
        self.respond_with(('Nothing new for 主人 here.', True))
        self.assertTrue(self.b.team.SILENT.match(self.run_turn(interactive=False)))
        self.assertEqual(len(self.prompts), 1, '不当空回复退回')
        log = self.b.tasks.DECISIONS
        self.assertIn('Nothing new for', Path(log).read_text() if os.path.exists(log) else '')

    def test_empty_reply_without_quiet_is_sent_back_once(self):
        self.respond_with(('', False), ('补上的话', False))
        self.assertEqual(self.run_turn(interactive=True), '补上的话')
        self.assertIn('tasks.py reply', self.prompts[1]); self.assertNotIn('tasks.py quiet', self.prompts[1])
        self.respond_with(('', False), ('', False))
        self.assertEqual(self.run_turn(interactive=True), '')
        self.assertEqual(len(self.prompts), 2)

    def test_old_silent_marker_still_accepted(self):
        self.respond_with(('[不回]', False))
        self.assertEqual(self.run_turn(interactive=True), '[不回]'); self.assertEqual(len(self.prompts), 1)

    def test_quiet_over_socket_only_from_the_main_agent(self):
        tok = self.b.box_open('p2p:oc_q', 'om_q', interactive=False)
        self.b.grant(os.getpid(), {'key': 'p2p:oc_q', 'box': tok}); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.BOX_WAIT, old = 0.1, self.b.BOX_WAIT
        self.addCleanup(setattr, self.b, 'BOX_WAIT', old)
        self.assertFalse(self.b.box_quiet(os.getpid())[0])   # 流里没看到主代理跑这条命令
        self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'python3 tasks.py quiet'}}]}})
        self.assertTrue(self.b.box_quiet(os.getpid())[0])
        self.assertEqual(self.b.box_take(tok), ([], True))


class HandbackEndTest(unittest.TestCase):
    """第 12 项：只读角色不跑验证闸门；交回写了“按失败交回”或结论就结束，不留在等回复；等回复不无限挡同一件事的排队。"""

    def setUp(self):
        from test_accept_flow import FAKE_CLAUDE
        self.e = Inst(self)
        (self.e.bin / 'claude').write_text(FAKE_CLAUDE.replace("text = '做完了'", "text = os.environ.get('FAKE_TEXT') or '做完了'"))
        os.environ['FAKE_MODE'] = 'no-handback'   # 这一组测的是旧写法：从文字里认结论（3.23 起是过渡期的兜底）
        self.addCleanup(os.environ.__setitem__, 'FAKE_MODE', 'plain')
        self.addCleanup(os.environ.pop, 'FAKE_TEXT', None)

    def go(self, text, **kw):
        os.environ['FAKE_TEXT'] = text
        x = self.e.task(**kw); self.e.t.run(x['id'])
        return self.e.t.load(x['id']), [e['kind'] for e in self.e.t.events(x['id'])]

    def test_readonly_role_skips_verify(self):
        x, ev = self.go('看完了，没问题', role='评审', verify='false')
        self.assertEqual(x['status'], 'done', ev)
        self.assertIn('只读角色', self.e.t.events(x['id'])[-1]['text'])

    def test_product_with_commits_is_verified(self):
        from unittest import mock
        with mock.patch.object(self.e.t, 'committed', lambda t: True):
            x, ev = self.go('写完了', role='产品', verify='false'); self.assertEqual(x['status'], 'failed', ev)
            x, ev = self.go('写完了', role='产品', verify='true'); self.assertIn('PASS', self.e.t.events(x['id'])[-1]['text'])

    def test_bump_hands_over_to_next_tier(self):
        t = self.e.t; x, _ = self.go('做完了', model='sonnet', effort='medium', auto_model=True, verify='true')
        old = x['session_id']; t.update(x['id'], _force=True, status='running', turn=2, bump='上级看过结果退回 2 次', redone=2, session_started=True)
        t.inbox_add(x['id'], '项目经理', True, 'REDO-去掉硬边', upper=True); t.run(x['id']); y = t.load(x['id'])
        self.assertEqual((y['status'], y['model'], y.get('bump'), y['redone']), ('done', 'opus', None, 0)); self.assertNotEqual(y['session_id'], old)

    def test_irreversible_hook_blocks_new_forms(self):
        e = self.e; a = e.task(); e.t.inbox_add(a['id'], '主人', True, '先别发版')
        gate = lambda cmd: e.bash('irreversible_gate.py', cmd, FCB_TASK_ID=a['id']).returncode
        for c in ('git push origin v1.2.3', 'git push --follow-tags origin main', 'gh api repos/o/r/releases -X POST -f tag_name=v1'):
            self.assertEqual(gate(c), 2, c)
        self.assertEqual(gate('git push origin bot/x-1'), 0)

    def test_waiting_blocks_queue_only_for_a_while(self):
        t = self.e.t
        w = self.e.task(status='waiting'); q = self.e.task(status='approved')
        self.assertTrue(t.thing_busy(t.load(q['id'])), '刚进等回复：排队的照旧等')
        t.update(w['id'], _force=True, waiting_since=time.time() - (t.T['wait_block_min'] + 1) * 60)
        self.assertFalse(t.thing_busy(t.load(q['id'])), '等太久：排队的先跑')
        self.assertFalse(t.thing_busy(t.load(q['id'])))
        nudges = [e for e in t.events(w['id']) if e['kind'] == 'question' and '提醒' in e['text']]
        self.assertEqual(len(nudges), 1, '提醒主控一次，不刷屏')
        r = self.e.task(status='running')
        self.assertTrue(t.thing_busy(t.load(q['id'])), '在跑的照旧挡')

    def test_pending_and_held_take_no_slot(self):
        """等主人批的活不占名额：等批的（pending）、因为等批挂起的（排队时带 hold）不挡同一件事，也不挡同一成员；批了变回排队，照常排。
        同一件事只跑一个是互斥，不是名额：停在提问的照旧按上一条的办法挡一阵。"""
        t = self.e.t
        why = {'why': '等主人定权限请求 p1（读权限），超时已自动拒绝', 'who': '服务'}
        held = t.load(self.e.task(status='approved', hold=why)['id'])
        pends = [t.load(self.e.task(status='pending', owner=False)['id']) for _ in range(2)]
        q = t.load(self.e.task(status='approved')['id'])
        self.assertFalse(t.thing_busy(q), '等批、挂着的都不挡同一件事')
        for x in pends: self.assertFalse(t.thing_busy(x))
        same = lambda st, created: {'id': created, 'member': '小满', 'chat': True, 'status': st, 'created': created}
        mine = [same('pending', 11), dict(same('approved', 12), hold=why), dict(same('waiting', 13), hold=why)]
        cand = same('approved', 20)
        self.assertFalse(t.member_busy(cand, mine), '等批、挂着的都不挡同一成员')
        # 批了变回排队：有在跑的就照常排（只被更早开工的在跑任务挡）
        t.update(pends[0]['id'], status='approved')
        self.assertFalse(t.thing_busy(t.load(pends[0]['id'])))
        self.assertFalse(t.member_busy(cand, mine + [same('running', 21)]), '比它晚开工的不挡它')
        self.assertFalse(t.member_busy(cand, mine + [same('running', 21), same('pending', 19)]), '等批的不挡：哪怕它比这条早')
        self.assertTrue(t.member_busy(cand, mine + [same('running', 21), same('pending', 19), same('running', 15)]), '只被在跑的挡')
        r = t.load(self.e.task(status='running')['id'])
        self.assertTrue(t.thing_busy(t.load(pends[0]['id'])), '批了的照常排在在跑的后面')
        self.assertTrue(t.thing_busy(held), '挂着的那件也不开：挡它的不是名额，是同一件事的在跑')
        t.update(r['id'], status='done')
        self.assertFalse(t.thing_busy(t.load(pends[0]['id'])))


if __name__ == '__main__':
    unittest.main()
