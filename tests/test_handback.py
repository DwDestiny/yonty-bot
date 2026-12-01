"""任务的交回、提问、进展走命令（docs/archive/plan-protocol.md 第 1 步）：结局按字段算，没交回不算做完；聊天的不回话用 tasks.py quiet。

Input:  test_accept_flow 的临时实例（假 Claude 按计划跑 tasks.py 命令）、test_team 的临时实例（聊天轮）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。起因：没写“结论:”的任务被当成做完，等它的任务直接开工
"""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as AF
import test_team as TT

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

    def run_turn(self):
        s = self.b.get_session('p2p:oc_q')
        return self.b.run_claude('p2p:oc_q', s, 'x', True, True, 'oc_q', quiet=True)

    def test_quiet_means_silent(self):
        self.respond_with(('', True))
        self.assertTrue(self.b.team.SILENT.match(self.run_turn()))
        self.assertEqual(len(self.prompts), 1)

    def test_quiet_but_words_are_still_sent(self):
        self.respond_with(('其实还有一句', True))
        self.assertEqual(self.run_turn(), '其实还有一句')

    def test_empty_reply_without_quiet_is_sent_back_once(self):
        self.respond_with(('', False), ('补上的话', False))
        self.assertEqual(self.run_turn(), '补上的话')
        self.assertIn('tasks.py quiet', self.prompts[1])
        self.respond_with(('', False), ('', False))
        self.assertEqual(self.run_turn(), '')
        self.assertEqual(len(self.prompts), 2)

    def test_old_silent_marker_still_accepted(self):
        self.respond_with(('[不回]', False))
        self.assertEqual(self.run_turn(), '[不回]'); self.assertEqual(len(self.prompts), 1)

    def test_quiet_over_socket_only_from_the_main_agent(self):
        tok = self.b.box_open('p2p:oc_q', 'om_q')
        self.b.grant(os.getpid(), {'key': 'p2p:oc_q', 'box': tok}); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.BOX_WAIT, old = 0.1, self.b.BOX_WAIT
        self.addCleanup(setattr, self.b, 'BOX_WAIT', old)
        self.assertFalse(self.b.box_quiet(os.getpid())[0])   # 流里没看到主代理跑这条命令
        self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'python3 tasks.py quiet'}}]}})
        self.assertTrue(self.b.box_quiet(os.getpid())[0])
        self.assertEqual(self.b.box_take(tok), ([], True))


if __name__ == '__main__':
    unittest.main()
