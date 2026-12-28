"""任务的交回、提问、进展走命令（docs/archive/plan-protocol.md 第 1 步）：结局按字段算，没交回不算做完；聊天的不回话用 tasks.py quiet。

Input:  test_accept_flow 的临时实例（假 Claude 按计划跑 tasks.py 命令）、test_team 的临时实例（聊天轮）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。起因：没写“结论:”的任务被当成做完，等它的任务直接开工
"""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as AF
import test_team as TT
import bases as TB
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


LONG_REPLY = ('方案对比：\n' + '\n'.join(f'{i}. 方案{i}：改 {i * 3} 处，风险低，先做；测试写在 tests/test_plan{i}.py，单测通过。' for i in range(1, 9)))
NO_VERIFY = '结论：没定验证命令，服务没复核'


class ChatReplyDeliveryTest(unittest.TestCase):
    """6.10.1：成员的对话轮（chat=True）不是交付。答复写在最后一条回复里就原样交，不被交回摘要盖掉、不贴交付的外壳；
    交付轮（chat 不为真）照旧：没交回退回一次，没定验证命令贴结论。Input: test_accept_flow 的临时实例 + 假 Claude。"""

    def setUp(self):
        self.e = AF.Inst(self)
        (self.e.bin / 'claude').write_text(FAKE)
        self.e.fake_state.mkdir(parents=True, exist_ok=True)
        self.serve_ident(self.e)

    def serve_ident(self, e):
        srv = e.b.ident_start()
        self.addCleanup(srv.close)
        self.addCleanup(e.b.ungrant, os.getpid())

    def run_on(self, e, x):
        e.b.grant(os.getpid(), {'task': x['id']})
        try: e.t.run(x['id'])
        finally: e.b.ungrant(os.getpid())

    def run_plan(self, plan, chat=True, **kw):
        (self.e.fake_state / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False))
        x = self.e.task(**kw)
        if chat: self.e.t.update(x['id'], chat=True)   # 夹具的 chat 是聊天号：对话轮标记建完再打
        self.run_on(self.e, x)
        return self.e.t.load(x['id']), self.e.t.events(x['id'])

    def lead_task(self, e=None, **kw):
        e = e or self.e
        tk = e.t
        lead = tk.members.lead_of(tk._me(), 'proj')['name']
        kw.setdefault('thing', '对话测试')
        x = e.task(member=lead, **kw)
        tk.update(x['id'], chat=True)
        return tk.load(x['id'])

    def run_chat_plan(self, plan, e=None, **kw):
        e = e or self.e
        (e.fake_state / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False))
        x = self.lead_task(e, **kw)
        self.run_on(e, x)
        return e.t.load(x['id']), e.t.events(x['id'])

    def run_existing(self, plan, x):
        (self.e.fake_state / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False))
        self.run_on(self.e, x)
        return self.e.t.load(x['id']), self.e.t.events(x['id'])

    def calls(self): return len(list(self.e.fake_state.glob('call*.json')))
    def prompt(self, n): return json.loads((self.e.fake_state / f'call{n}.json').read_text())['prompt']

    def check_as_is(self, e, guide, delivery):
        """对话轮不跑 handback、直接写答复：只调一次模型，事件正文就是答复；提示词是轻量对话轮模板（教 reply/dispatch，不教交付规矩），带附件和原件包上下文。"""
        (e.bin / 'claude').write_text(FAKE); e.fake_state.mkdir(parents=True, exist_ok=True)
        root = e.t.create_need_root(str(e.repo), '对话需求', 'NEED-CTX-原话', {'message_id': 'om_need_ctx'})
        att = e.inst / 'inbox' / 'note.txt'; att.parent.mkdir(parents=True, exist_ok=True); att.write_text('ATTACH', encoding='utf-8')
        (e.fake_state / 'plan.json').write_text(json.dumps([{'text': LONG_REPLY}], ensure_ascii=False))
        x = e.task(tree={'parent': root['id'], 'root': root['id']}, attachments=[str(att)])
        e.t.update(x['id'], chat=True)
        self.run_on(e, x)
        t, ev = e.t.load(x['id']), e.t.events(x['id'])
        self.assertEqual(t['status'], 'done', ev); self.assertEqual(len(list(e.fake_state.glob('call*.json'))), 1)
        self.assertEqual(ev[-1]['kind'], 'done'); self.assertEqual(ev[-1]['text'], LONG_REPLY)
        p = json.loads((e.fake_state / 'call0.json').read_text())['prompt']
        self.assertIn(guide, p); self.assertIn(e.t.verify_line(t), p); self.assertIn(e.t.ops.usage('handback', e.t.TASKS_CMD), p); self.assertIn(e.t.ops.usage('ask', e.t.TASKS_CMD), p)
        self.assertIn(e.t.ops.usage('reply', e.t.TASKS_CMD), p); self.assertIn(e.t.ops.usage('dispatch', e.t.TASKS_CMD), p)
        prefix = f'[长任务 {e.t.ref(t)}] {t["title"]}' if e.t.LANG == 'zh' else f'[Task {e.t.ref(t)}] {t["title"]}'
        self.assertTrue(p.startswith(prefix), p[:200])
        ctx = e.t.need_context_block(e.t.load(x['id']))
        self.assertTrue(ctx); self.assertIn(ctx, p)
        self.assertIn(att.name, p); self.assertIn('材料' if e.t.LANG == 'zh' else 'material', p.lower())
        body = '\n'.join(line for line in p.splitlines() if not line.startswith(('[附件]', '[Attachments]')))   # 附件行按服务约定带工作树里的材料路径
        for bad in (t['worktree'], '只改这个工作树', t['branch'],
                    '最后一条回复是给派活人看的总结：做了什么、怎么验证的、分支和合并请求链接、还剩什么'):
            self.assertTrue(bad); self.assertNotIn(bad, body)
        for bad in ('Change only this worktree',
                    'Your final reply is the summary for the assigner: what was done, how it was verified, branch and pull request link, and what remains'):
            self.assertNotIn(bad, p)
        for bad in ('$', '美元', 'USD', 'dollar'):
            self.assertNotIn(bad, p)
        self.assertNotIn(delivery, p)
        return ev

    def test_chat_reply_without_handback_is_delivered_as_is_in_both_languages(self):
        ev = self.check_as_is(self.e, '对话轮（不是交付）：要对用户说的话必须通过', '派活时没定验证命令')
        self.assertNotIn(NO_VERIFY, ev[-1]['text']); self.assertNotIn('结论：BLOCKED', ev[-1]['text'])
        en = AF.Inst(self, cfg_patch=lambda c: c.update(language='en'))   # 英文实例：同一条规矩用英文再核一次
        self.check_as_is(en, 'Chat round (not a delivery): everything you want to say to the user must be sent explicitly', 'no verify command was set at dispatch')

    def test_human_lead_chat_explicit_reply_is_clean_and_keeps_internal_audit(self):
        audit = '[收到 i1]\n内部审计全文 AUDIT-FULL-1\n命令过程细节'
        t, ev = self.run_chat_plan([{'cli': [{'args': ['reply'], 'stdin': '给用户的干净结论 CLEAN-REPLY-1'}], 'text': audit}], title='显式回复')
        self.assertEqual(self.calls(), 1)
        self.assertEqual(t['status'], 'done', ev)
        self.assertFalse(ev[-1].get('unspoken'))
        self.assertIn('AUDIT-FULL-1', ev[-1]['text'])
        tk = self.e.t
        self.assertTrue(tk.dl.has_explicit_direct(tk._me(), t, kinds=('完成',)))
        recs = [r for r in tk.dl.load(tk._me()) if r.get('direct') and 'CLEAN-REPLY-1' in r['text']]
        self.assertEqual(len(recs), 1); self.assertEqual(recs[0]['text'], '给用户的干净结论 CLEAN-REPLY-1')
        self.assertNotIn('AUDIT-FULL-1', recs[0]['text'])
        self.assertIn('AUDIT-FULL-1', str(self.e.b.task_command(self.e.ev('/task info ' + tk.ref(t)))))
        self.assertTrue(self.e.b.member_say(t, ev[-1], len(ev) - 1))
        self.assertFalse([r for r in tk.dl.load(tk._me()) if r.get('direct') and 'AUDIT-FULL-1' in r.get('text', '')])
        self.assertTrue([d for d in self.e.decisions() if d.get('kind') == tk.plabel('decision', 'explicit_direct_skip')])

    def test_human_lead_chat_missing_reply_gets_one_nudge_then_clean_reply(self):
        for lang in ('zh', 'en'):
            with self.subTest(lang=lang):
                e = self.e if lang == 'zh' else AF.Inst(self, cfg_patch=lambda c: c.update(language='en'))
                if e is not self.e:
                    (e.bin / 'claude').write_text(FAKE); e.fake_state.mkdir(parents=True, exist_ok=True)
                    self.serve_ident(e)
                nudge = e.t.tr('tasks.reply_nudge', reply=e.t.ops.usage('reply', e.t.TASKS_CMD))
                for bad in ('$', '美元', 'USD', 'dollar'):
                    self.assertNotIn(bad, nudge)
                plan = [{'text': '第一轮内部审计 AUDIT-NUDGE-1'},
                        {'cli': [{'args': ['reply'], 'stdin': '给用户的干净结论 NUDGE-REPLY-1'}], 'text': '第二轮内部审计 AUDIT-NUDGE-2'}]
                t, ev = self.run_chat_plan(plan, e=e, title='退回提醒 ' + lang)
                calls = sorted(e.fake_state.glob('call*.json'), key=lambda p: int(p.stem[4:]))
                self.assertEqual(len(calls), 2, ev)
                p1 = json.loads(calls[1].read_text())['prompt']
                self.assertIn(nudge, p1)
                for bad in ('$', '美元', 'USD', 'dollar'):
                    self.assertNotIn(bad, p1)
                self.assertTrue([d for d in e.decisions() if d.get('kind') == e.t.i18n.T('回执退回') and d.get('task') == t['id']])
                self.assertEqual(t['status'], 'done', ev); self.assertFalse(ev[-1].get('unspoken'))
                self.assertTrue(e.t.dl.has_explicit_direct(e.t._me(), t, kinds=('完成',)))
                recs = [r for r in e.t.dl.load(e.t._me()) if r.get('direct') and 'NUDGE-REPLY-1' in r.get('text', '')]
                self.assertEqual(len(recs), 1); self.assertEqual(recs[0]['text'], '给用户的干净结论 NUDGE-REPLY-1')

    def test_human_lead_chat_without_reply_twice_marks_unspoken_and_degrades_to_brief(self):
        long_text = '方案对比：\n' + '\n'.join(f'{i}. 方案{i}：细节 LONG-DETAIL-1' for i in range(1, 9))
        t, ev = self.run_chat_plan([{'text': long_text}], title='两轮未回复')
        self.assertEqual(self.calls(), 2)
        self.assertEqual(t['status'], 'done', ev)
        self.assertTrue(ev[-1].get('unspoken'))
        tk = self.e.t
        action, brief, reason = self.e.b.human_event_action(t, ev[-1], member_display='负责人')
        self.assertEqual((action, reason), ('brief', ''))
        self.assertTrue(self.e.b.member_say(t, ev[-1], len(ev) - 1))
        recs = [r for r in tk.dl.load(tk._me()) if r.get('direct') and r.get('svc')]
        self.assertTrue(recs, tk.dl.load(tk._me()))
        got = recs[-1]['text']
        self.assertLessEqual(len(got.splitlines()), 3, got)
        self.assertIn('/task ' + tk.ref(t), got)
        self.assertNotIn('LONG-DETAIL-1', got)
        self.assertNotIn('方案 8'.replace(' ', ''), got)

    def test_human_lead_chat_pending_outbox_reply_skips_nudge_and_bridge_dedups(self):
        t = self.lead_task(title='发件箱待消费')
        d = self.e.t.tdir(t['id'])
        with open(os.path.join(d, 'outbox.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'op': 'reply', 'text': '发件箱里的干净回复 OUTBOX-REPLY-1', 'rid': 'b' * 32}, ensure_ascii=False) + '\n')
        self.assertTrue(self.e.t.outbox_has_pending_reply(t['id']))
        self.assertFalse(os.path.exists(os.path.join(d, 'outbox.off')))
        t2, ev = self.run_existing([{'text': '原始施工日志 OUTBOX-RAW-1'}], t)
        self.assertEqual(self.calls(), 1)
        self.assertEqual(t2['status'], 'done', ev)
        self.assertTrue(ev[-1].get('unspoken'))
        self.assertFalse(os.path.exists(os.path.join(d, 'outbox.off')), '只读探测不改 outbox.off')
        self.assertTrue(self.e.b.member_say(t2, ev[-1], len(ev) - 1))
        self.assertFalse(self.e.t.outbox_has_pending_reply(t2['id']))
        recs = [r for r in self.e.t.dl.load(self.e.t._me()) if r.get('direct') and 'OUTBOX-REPLY-1' in r.get('text', '')]
        self.assertEqual(len(recs), 1)
        self.assertFalse([r for r in self.e.t.dl.load(self.e.t._me()) if r.get('direct') and 'OUTBOX-RAW-1' in r.get('text', '')])
        self.assertTrue([x for x in self.e.decisions() if x.get('kind') == self.e.t.plabel('decision', 'explicit_direct_skip')])

    def test_non_human_or_unowned_chat_rounds_do_not_nudge_or_mark_unspoken(self):
        t, ev = self.run_plan([{'text': LONG_REPLY}], chat=True)
        self.assertEqual(self.calls(), 1); self.assertEqual(t['status'], 'done', ev); self.assertFalse(ev[-1].get('unspoken'))
        lead = self.e.t.members.lead_of(self.e.t._me(), 'proj')['name']
        for kind, kw in (('schedule', {'schedule': 'proj#S1', 'owner': False}),
                         ('webhook', {'owner': True, 'initiator': self.e.t.system_initiator('webhook', ref='w1', name='外部事件')})):
            with self.subTest(kind=kind):
                n0 = self.calls()
                x = self.e.task(member=lead, thing='系统对话 ' + kind, **kw)
                self.e.t.update(x['id'], chat=True, **({'turn': 1, 'ext_owner_turn': 1} if kind == 'webhook' else {}))
                t, ev = self.run_existing([{'text': LONG_REPLY}], self.e.t.load(x['id']))
                self.assertEqual(self.calls() - n0, 1, ev)
                self.assertEqual(t['status'], 'done', ev); self.assertFalse(ev[-1].get('unspoken'))
        # 退场成员：不按面向人的直属对话轮处理，不触发退回提醒、不标 unspoken
        n1 = self.calls()
        x = self.e.task(member=lead, thing='退场对话')
        self.e.t.update(x['id'], chat=True)
        TB.edit_member(self.e.t, lead, status='retired')
        orig_gone = self.e.t.scope_owner_gone
        self.e.t.scope_owner_gone = lambda t: ''   # 隔离出收尾判定：退场成员即使走到收尾也不当在岗直属对话轮
        self.addCleanup(setattr, self.e.t, 'scope_owner_gone', orig_gone)
        t, ev = self.run_existing([{'text': LONG_REPLY}], self.e.t.load(x['id']))
        self.assertEqual(self.calls() - n1, 1, ev)
        self.assertEqual(t['status'], 'done', ev); self.assertFalse(ev[-1].get('unspoken'))
        self.assertFalse([d for d in self.e.decisions() if d.get('kind') == self.e.t.i18n.T('回执退回') and d.get('task') == x['id']])

    def test_chat_dirty_files_go_to_internal_audit_only_and_tmp_drafts_are_ignored(self):
        x = self.e.task(title='脏文件')
        wt = x['worktree']; base = self.e.t.make_worktree(x)
        self.e.t.update(x['id'], chat=True, base=base, session_started=True)
        (Path(wt) / 'dirty.txt').write_text('x', encoding='utf-8')
        (Path(wt) / '_tmp').mkdir(exist_ok=True)
        (Path(wt) / '_tmp' / 'draft.md').write_text('x', encoding='utf-8')
        t, ev = self.run_existing([{'text': '内部审计'}], self.e.t.load(x['id']))
        self.assertEqual(t['status'], 'done', ev)
        self.assertIn('dirty.txt', ev[-1]['text']); self.assertIn('对话轮未提交', ev[-1]['text']); self.assertIn(wt, ev[-1]['text'])
        self.assertNotIn('draft.md', ev[-1]['text'])
        self.assertNotIn('对话轮未提交', ev[-1].get('note') or '')
        self.assertIn('dirty.txt', self.e.t.git(wt, 'status', '--porcelain').stdout)
        y = self.e.task(title='只有草稿'); wt2 = y['worktree']; base2 = self.e.t.make_worktree(y)
        self.e.t.update(y['id'], chat=True, base=base2, session_started=True)
        (Path(wt2) / '_tmp').mkdir(exist_ok=True)
        (Path(wt2) / '_tmp' / 'draft2.md').write_text('x', encoding='utf-8')
        t2, ev2 = self.run_existing([{'text': '内部审计'}], self.e.t.load(y['id']))
        self.assertEqual(t2['status'], 'done', ev2)
        self.assertNotIn('对话轮未提交', ev2[-1]['text']); self.assertNotIn('draft2.md', ev2[-1]['text'])

    def test_chat_handback_summary_does_not_swallow_the_final_reply(self):
        plan = [{'cli': [HB('done', '等你定 4 件事，详见本轮答复')], 'text': '[收到 i1]\n' + LONG_REPLY}]
        t, ev = self.run_plan(plan)
        self.assertEqual(t['status'], 'done', ev)
        self.assertTrue(ev[-1]['text'].startswith('[收到 i1]\n' + LONG_REPLY), ev[-1]['text'])   # 完整答复在前（收件标记是成员自己写的，原样留）
        self.assertIn('等你定 4 件事，详见本轮答复', ev[-1]['text'])   # 交回的摘要也留着
        self.assertNotIn(NO_VERIFY, ev[-1]['text']); self.assertNotIn('未经服务复跑', ev[-1]['text'])
        sub = '我分析了选 A 方案的前提和风险，详见本轮答复'   # 审查 F1：摘要里出现了答复的字样，不算“摘要里已经有了”
        t, ev = self.run_plan([{'cli': [HB('done', sub)], 'text': '选 A 方案'}])
        self.assertEqual(t['status'], 'done', ev); self.assertTrue(ev[-1]['text'].startswith('选 A 方案\n\n' + sub), ev[-1]['text'])   # 答复在前、摘要在后
        t, ev = self.run_plan([{'cli': [HB('done', sub)], 'text': '[收到 i1]\n\n选 A 方案'}])
        self.assertEqual(t['status'], 'done', ev); self.assertEqual(ev[-1]['text'], '[收到 i1]\n\n选 A 方案\n\n' + sub, ev[-1]['text'])   # 两段俱在，谁也不多不少
        t, ev = self.run_plan([{'cli': [HB('done', '选 A 方案')], 'text': '选 A 方案'}])   # 整段完全重复：只发一遍
        self.assertEqual(t['status'], 'done', ev); self.assertEqual(ev[-1]['text'], '选 A 方案', ev[-1]['text'])
        t, ev = self.run_plan([{'cli': [HB('done', '选 A 方案')], 'text': '[收到 i1]\n\n选 A 方案'}])   # 同一句话带着收件标记：也只一遍
        self.assertEqual(t['status'], 'done', ev); self.assertEqual(ev[-1]['text'].count('选 A 方案'), 1, ev[-1]['text'])
        _, ev = self.run_plan(plan, chat=False)   # 对照：同样的话在交付轮里，“单测通过”会被标“未经服务复跑”
        self.assertIn('未经服务复跑', ev[-1]['text'])

    def test_chat_short_substantive_reply_survives_a_longer_summary(self):
        """验收 F1：对话轮里交回的指针摘要比最后一条答复长、答复又不足 30 字（“选 A 方案”），答复照样在前、不吞。"""
        summary = '等你定 4 件事，详见本轮答复'
        for short in ('选 A', '选 A 方案', '可以'):
            t, ev = self.run_plan([{'cli': [HB('done', summary)], 'text': '[收到 i1]\n\n' + short}])
            self.assertEqual(t['status'], 'done', ev)
            self.assertEqual(ev[-1]['text'], '[收到 i1]\n\n' + short + '\n\n' + summary, ev[-1]['text'])   # 答复在前，摘要在后，两段都留
        t, ev = self.run_plan([{'cli': [HB('done', summary)], 'text': '[收到 i1]\n\n'}])   # 最后一条回复只有收件标记：只发摘要，不把空标记拼进去
        self.assertEqual(t['status'], 'done', ev); self.assertEqual(ev[-1]['text'], summary, ev[-1]['text'])
        t, ev = self.run_plan([{'cli': [HB('done', summary)], 'text': '好了'}], chat=False)   # 对照：交付轮的短回执照旧不污染摘要
        self.assertEqual(ev[-1]['text'], NO_VERIFY + '\n\n' + summary, ev[-1]['text'])

    def test_chat_ask_and_blocked_still_wait_and_fail(self):
        t, ev = self.run_plan([{'cli': [{'args': ['ask', '--text', '用 A 方案还是 B 方案？']}], 'text': LONG_REPLY}])
        self.assertEqual(t['status'], 'waiting', ev); self.assertEqual(ev[-1]['kind'], 'question'); self.assertIn('用 A 方案还是 B 方案', ev[-1]['text'])
        t, ev = self.run_plan([{'cli': [HB('blocked', '仓库读不到')], 'text': LONG_REPLY}])
        self.assertEqual(t['status'], 'failed', ev); self.assertIn('结论：BLOCKED', ev[-1]['text']); self.assertIn('仓库读不到', ev[-1]['text'])

    def test_chat_round_does_not_fetch_the_empty_clone_branch(self):
        from unittest import mock
        with mock.patch.object(self.e.t, 'clone_fetch', return_value='') as fetch:
            t, ev = self.run_plan([{'text': LONG_REPLY}], clone=True)
        self.assertEqual(t['status'], 'done', ev); fetch.assert_not_called()

    def test_delivery_round_is_unchanged(self):
        t, ev = self.run_plan([{'cli': [HB('done', '改好了登录页')], 'text': '好了'}], chat=False)   # 短回执：只发摘要
        self.assertEqual((t['status'], ev[-1]['text']), ('done', NO_VERIFY + '\n\n改好了登录页'), ev)   # “好了”不拼进去
        t, ev = self.run_plan([{'cli': [HB('done', '改好了登录页')], 'text': LONG_REPLY}], chat=False)   # 长报告不丢：摘要在前
        self.assertEqual(t['status'], 'done', ev)
        self.assertIn('改好了登录页\n\n' + LONG_REPLY.splitlines()[0], ev[-1]['text']); self.assertIn('方案 8'.replace(' ', ''), ev[-1]['text'])
        n0 = self.calls()   # 假 Claude 的调用记录在同一实例里累计：只数这一轮新增的
        t, ev = self.run_plan([{'text': '做完了'}], chat=False)   # 没交回：退回一次，再没有就失败
        self.assertEqual((t['status'], self.calls() - n0), ('failed', 2), ev); self.assertTrue(self.prompt(n0 + 1).startswith('[交回]'))
        self.assertIn('没交回结局', ev[-1]['text'])
        t, ev = self.run_plan([{'cli': [HB('done', '改好了')]}], chat=False)   # 没定验证命令：结论照贴
        self.assertEqual(t['status'], 'done', ev); self.assertTrue(ev[-1]['text'].startswith(NO_VERIFY + '\n\n改好了'), ev[-1]['text'])

    def test_member_say_note_hides_the_virtual_branch_for_a_chat_round(self):
        tk = self.e.t; lead = tk.members.lead_of(tk._me(), 'proj')['name']
        x = self.e.task(thing='方案讨论', member=lead, status='done', branch='bot/chat-1'); self.e.t.update(x['id'], chat=True)
        ev = {'kind': 'done', 'text': LONG_REPLY, 'body': LONG_REPLY}
        self.assertTrue(self.e.b.member_say(tk.load(x['id']), ev, 0))
        rec = [r for r in tk.dl.load(tk) if r.get('direct') and r['from'].get('tid') == x['id']][-1]
        self.assertNotIn('分支 ', rec.get('note') or ''); self.assertIn(tk.ref(x), rec.get('note') or '')
        y = self.e.task(thing='方案讨论', member=lead, status='done', branch='bot/real-9', title='下级的交付')   # 对话轮代收它的完成回报：分支是真的
        tk.inbox_add(x['id'], '服务', False, tk.ref(y) + ' 完成', kind='留言', src={'ref': tk.ref(y), 'about': {'task': y['id'], 'kind': 'done'}})
        done = {'kind': 'done', 'text': '下级的活做完了', 'body': '下级的活做完了'}   # 换一段正文：同一段话交过就不重复登记
        self.assertTrue(self.e.b.member_say(tk.load(x['id']), done, 1))
        rec = [r for r in tk.dl.load(tk) if r.get('direct') and r['from'].get('tid') == x['id']][-1]
        self.assertIn('，分支 ' + tk.load(y['id'])['branch'], rec.get('note') or '')   # 建任务时分支名由服务定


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


    def test_member_busy_same_worktree_running_mutex_allows_waiting(self):
        """同一持久工作区有在跑的任务时互斥（不看开工先后），等答复的 waiting 不阻断；无工作区保持只挡更早开工的运行任务。"""
        t = self.e.t
        cand = {'id': 20, 'member': '小满', 'chat': True, 'status': 'approved', 'created': 20, 'worktree': '/tmp/yb-wt-a'}
        def other(created, status='running', member='小满', worktree='/tmp/yb-wt-a'):
            return {'id': created, 'member': member, 'chat': True, 'status': status, 'created': created, 'worktree': worktree}
        self.assertTrue(t.member_busy(cand, [other(21)]), '同工作区更新开工的在跑任务也挡')
        self.assertFalse(t.member_busy(cand, [other(21, status='waiting')]), '同工作区的 waiting 不阻断')
        self.assertFalse(t.member_busy(cand, [other(21, worktree='/tmp/yb-wt-b')]), '不同工作区且更晚开工的不挡')
        self.assertTrue(t.member_busy(cand, [other(15, worktree='/tmp/yb-wt-b')]), '不同工作区仍按更早开工挡')
        self.assertFalse(t.member_busy(cand, [other(21, member='别人')]), '别的成员不挡')
        self.assertFalse(t.member_busy(cand, [{'id': 22, 'member': '小满', 'chat': True, 'status': 'running', 'created': 20}]),
                         '两边没有工作区时保持 created < mine：同 created 不挡')
        self.assertTrue(t.member_busy(cand, [{'id': 22, 'member': '小满', 'chat': True, 'status': 'running', 'created': 15}]),
                        '两边没有工作区时更早开工的照旧挡')


class SystemTaskAndMailboxIsolationTest(unittest.TestCase):
    """msg611-core Wave 1 核心原语：系统来源/系统轮区分、信箱隔离、系统任务提示词与审计外壳词。"""

    def setUp(self):
        self.e = AF.Inst(self)
        (self.e.bin / 'claude').write_text(FAKE)
        self.e.fake_state.mkdir(parents=True, exist_ok=True)

    def prompt(self, n=0):
        return json.loads((self.e.fake_state / f'call{n}.json').read_text())['prompt']

    def add_member(self, name):
        tk, me = self.e.t, self.e.t._me()
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': '小王',
                           'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = tk.members.command(me, 'member', dict(do='add', name=name, repo=str(self.e.repo), intro='测试成员', objective='把活做好'), ctx)
        self.assertTrue(ok, msg)
        return tk.members.resolve(me, name)

    def test_chat_reply_strips_handover_note_while_delivery_round_keeps_it(self):
        """对话轮答复不带内部交接链；交付轮照旧保留 handover_note。"""
        tk = self.e.t
        real_agent_of = tk.agent_of
        class Wrapped:
            def __init__(self, a):
                self._a = a; self.builtin = False; self.label = 'Devin'
            def __getattr__(self, name):
                return getattr(self._a, name)
        tk.agent_of = lambda t: Wrapped(real_agent_of(t))
        self.addCleanup(setattr, tk, 'agent_of', real_agent_of)
        handover = {'from': 'agy', 'to': 'claude', 'why': 'agy 没登录', 'at': 1}
        note = '从 Antigravity 换 Devin 接手'
        for chat, reply, summary, expect_note in ((True, '对话答复', '对话完成', False), (False, '交付答复', '交付完成', True)):
            for f in self.e.fake_state.glob('call*.json'): f.unlink()
            (self.e.fake_state / 'plan.json').write_text(json.dumps(
                [{'cli': [HB('done', summary)], 'text': reply}], ensure_ascii=False), encoding='utf-8')
            x = self.e.task(tried_agents=['agy', 'claude'], agent_why='agy 没登录', handover=handover)
            if chat: tk.update(x['id'], chat=True)
            tk.run(x['id'])
            t, ev = tk.load(x['id']), tk.events(x['id'])
            self.assertEqual(t['status'], 'done', ev)
            self.assertIn(summary, ev[-1]['text'])
            if expect_note:
                self.assertIn(note, ev[-1]['text'])
            else:
                self.assertIn(reply, ev[-1]['text'])
                self.assertNotIn(note, ev[-1]['text'])
                self.assertNotIn('agy 没登录', ev[-1]['text'])

    def test_verify_line_system_includes_handback_send_and_ask_in_both_languages(self):
        """中英双语下系统任务 verify_line 在基础交付/对话行后追加静默外发提示，保留验证命令与复跑返工说明，所有 receipt.* 模板带参数可渲染。"""
        def check(e, phrase, no_verify_phrase, rework_phrase):
            tk = e.t
            x = e.task(schedule='proj#S1', owner=False)
            line = tk.verify_line(tk.load(x['id']))
            for op in ('handback', 'send', 'ask'):
                self.assertIn(tk.ops.usage(op, tk.TASKS_CMD), line)
            for token in ('{handback}', '{send}', '{ask}'):
                self.assertNotIn(token, line)
            self.assertIn(phrase, line)
            self.assertIn(no_verify_phrase, line)
            # 带验证命令的系统任务：验证命令和复跑返工说明不能被静默行顶掉
            v = e.task(schedule='proj#S2', owner=False, verify='pytest -q')
            vline = tk.verify_line(tk.load(v['id']))
            self.assertIn('pytest -q', vline)
            self.assertIn(rework_phrase, vline)
            for op in ('handback', 'send', 'ask'):
                self.assertIn(tk.ops.usage(op, tk.TASKS_CMD), vline)
            self.assertIn(phrase, vline)
            self.assertNotIn(no_verify_phrase, vline)
            keys = sorted(k for k in tk.i18n.TEXT if k.startswith('receipt.'))
            self.assertTrue(keys)
            for key in keys:
                for lang in ('zh', 'en'):
                    out = tk.i18n.tr(lang, key, ref='proj#1', url='https://example.test/mr/1', who='Max', summary='做完了')
                    self.assertTrue(out)
                    self.assertNotIn('{', out)
        check(self.e, '自动触发任务', '派活时没定验证命令', '再跑一遍')
        en = AF.Inst(self, cfg_patch=lambda c: c.update(language='en'))
        check(en, 'Automated task', 'no verify command was set at dispatch', 'runs it again in the worktree')

    def test_is_system_task_and_ext_webhook_four_timings(self):
        tk = self.e.t
        wh = tk._mod('webhook')
        # (a) approved 任务已有未取真人指令：watch_fire 不写 ext_owner_turn
        a = self.e.task(status='approved', owner=True)
        tk.inbox_add(a['id'], '主人', True, '真人先说的', kind='指令')
        wa = wh.add(tk.ROOT, 'proj', 'gh', a['id'], '', '看看', '主人')
        self.e.b.watch_fire(wa, 'gh', {'delivery': 'd-a'}, b'{"text": "hi @me"}')
        a2 = tk.load(a['id'])
        self.assertEqual(a2['status'], 'approved')
        self.assertIsNone(a2.get('ext_owner_turn'))
        self.assertTrue(any(str(x.get('idem') or '').startswith(tk.WH_IDEM_PREFIX) for x in tk.inbox_items(a['id'])))
        # (b) 先写 ext_owner_turn，开跑前又来真人指令：_run 在 inbox_take 前清成 None
        b = self.e.task(status='approved', owner=True)
        tk.update(b['id'], turn=1, ext_owner_turn=2)
        tk.update(b['id'], status='running', turn=2)
        tk.inbox_add(b['id'], '主人', True, '开跑前插话', kind='指令')
        seen = []
        real_take = tk.inbox_take
        def spy(tid):
            seen.append(tk.load(tid).get('ext_owner_turn'))
            return real_take(tid)
        tk.inbox_take = spy
        try:
            (self.e.fake_state / 'plan.json').write_text(json.dumps(
                [{'cli': [HB('done', '完成')], 'text': '好了'}], ensure_ascii=False), encoding='utf-8')
            tk.run(b['id'])
        finally:
            tk.inbox_take = real_take
        self.assertTrue(seen)
        self.assertTrue(all(x is None for x in seen), seen)
        self.assertIn('开跑前插话', self.prompt(0))
        self.assertIsNone(tk.load(b['id']).get('ext_owner_turn'))
        # (c) 跑中主人插话 n > wh_n：is_ext_webhook_turn(include_fetched=True) 为 False
        c = self.e.task(status='running', owner=True)
        tk.update(c['id'], turn=1, ext_owner_turn=1)
        tk.inbox_add(c['id'], '外部事件', False, 'webhook 事件', kind='留言', idem=f"{tk.WH_IDEM_PREFIX}d-c:1")
        c1 = tk.load(c['id'])
        self.assertTrue(tk.is_ext_webhook_turn(c1, include_fetched=True))
        self.assertTrue(tk.is_system_task(c1))
        tk.inbox_add(c['id'], '主人', True, '跑中插话', kind='指令')
        c2 = tk.load(c['id'])
        self.assertFalse(tk.is_ext_webhook_turn(c2, include_fetched=True))
        self.assertFalse(tk.is_ext_webhook_turn(c2, include_fetched=False))
        self.assertFalse(tk.is_system_task(c2))
        # (d) 纯 webhook 轮为 True（任务本身仍是人类来源）
        d = self.e.task(status='running', owner=True)
        tk.update(d['id'], turn=1, ext_owner_turn=1)
        tk.inbox_add(d['id'], '外部事件', False, '纯事件', kind='留言', idem=f"{tk.WH_IDEM_PREFIX}d-d:1")
        d1 = tk.load(d['id'])
        self.assertTrue(tk.is_ext_webhook_turn(d1, include_fetched=True))
        self.assertTrue(tk.is_system_task(d1))
        self.assertFalse(tk.is_system_origin(d1))
        # schedule、老 requester.id == trigger、chat=True+human、真人指令介入
        sched = self.e.task(status='running', schedule='proj#S1', owner=False)
        self.assertTrue(tk.is_system_origin(tk.load(sched['id'])))
        self.assertTrue(tk.is_system_task(tk.load(sched['id'])))
        legacy = self.e.task(status='running', owner=False,
                             requester={'channel': 'feishu', 'id': 'trigger', 'name': '触发器', 'owner': False})
        self.assertTrue(tk.is_system_origin(tk.load(legacy['id'])))
        self.assertTrue(tk.is_system_task(tk.load(legacy['id'])))
        human = self.e.task(status='running', owner=True)
        tk.update(human['id'], chat=True,
                  initiator=tk.human_initiator(channel='feishu', id=AF.OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p'))
        self.assertFalse(tk.is_system_origin(tk.load(human['id'])))
        self.assertFalse(tk.is_system_task(tk.load(human['id'])))
        intervened = self.e.task(status='running', schedule='proj#S2', owner=False)
        self.assertTrue(tk.is_system_origin(tk.load(intervened['id'])))
        tk.inbox_add(intervened['id'], '主人', True, '真人介入', kind='指令')
        self.assertFalse(tk.is_system_origin(tk.load(intervened['id'])))
        self.assertFalse(tk.is_system_task(tk.load(intervened['id'])))

    def test_mailbox_isolates_system_origin_while_keeping_webhook_woken_human_task_open(self):
        tk = self.e.t
        seq = [0]
        def sys_info():
            seq[0] += 1
            return {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'key': 'p2p:oc_p',
                    'message_id': f'om_sys_{seq[0]}', 'sender_id': '', 'sender_name': '外部事件', 'owner': False,
                    'initiator': tk.system_initiator('webhook', ref='w1', name='外部事件'), 'files': []}
        def texts(x): return [i['text'] for i in tk.inbox_items(x['id'])]
        # 纯系统来源任务与真人任务在 _accept（live）和 recent（30 分钟窗口）双向隔离
        m = self.add_member('甲')
        h = self.e.task(member=m, thing='成员-' + m, status='running', owner=True,
                        initiator=tk.human_initiator(channel='feishu', id=AF.OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p'))
        s = self.e.task(member=m, thing='成员-' + m, status='running', owner=False, schedule='proj#S1',
                        initiator=tk.system_initiator('schedule', ref='proj#S1'))
        tk.update(h['id'], chat=True); tk.update(s['id'], chat=True)
        ev = self.e.ev('主人给甲的第一句')
        st, hit, msg = tk.members.deliver(tk, m, ev['content'], self.e.b.member_info(ev))
        self.assertEqual((st, hit['id']), ('inbox', h['id']), msg)
        self.assertIn('主人给甲的第一句', texts(h)); self.assertNotIn('主人给甲的第一句', texts(s))
        st, hit, msg = tk.members.deliver(tk, m, '系统给甲的第一句', sys_info())
        self.assertEqual((st, hit['id']), ('inbox', s['id']), msg)
        self.assertIn('系统给甲的第一句', texts(s)); self.assertNotIn('系统给甲的第一句', texts(h))
        tk.update(h['id'], status='done'); tk.update(s['id'], status='done')
        ev = self.e.ev('主人接着甲说')
        st, hit, msg = tk.members.deliver(tk, m, ev['content'], self.e.b.member_info(ev))
        self.assertEqual((st, hit['id']), ('resumed', h['id']), msg)
        self.assertIn('主人接着甲说', texts(h))
        st, hit, msg = tk.members.deliver(tk, m, '系统接着甲说', sys_info())
        self.assertEqual((st, hit['id']), ('resumed', s['id']), msg)
        self.assertIn('系统接着甲说', texts(s))
        # 显式 task=Y 不被更新系统轮 X 截胡
        m = self.add_member('乙')
        y = self.e.task(member=m, thing='成员-' + m, status='running', owner=True,
                        initiator=tk.human_initiator(channel='feishu', id=AF.OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p'))
        x = self.e.task(member=m, thing='成员-' + m, status='running', owner=False, schedule='proj#S2',
                        initiator=tk.system_initiator('schedule', ref='proj#S2'))
        tk.update(y['id'], chat=True); tk.update(x['id'], chat=True)
        tk.update(y['id'], _touch=False, updated=time.time() - 60)
        tk.update(x['id'], _touch=False, updated=time.time())
        ev = self.e.ev('主人点名给乙')
        st, hit, msg = tk.members.deliver(tk, m, ev['content'], self.e.b.member_info(ev), task=y['id'])
        self.assertEqual((st, hit['id']), ('inbox', y['id']), msg)
        self.assertIn('主人点名给乙', texts(y)); self.assertNotIn('主人点名给乙', texts(x))
        # 下级留言仍进正在对话的上级任务
        m = self.add_member('丙')
        u = self.e.task(member=m, thing='成员-' + m, status='running', owner=True,
                        initiator=tk.human_initiator(channel='feishu', id=AF.OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p'))
        tk.update(u['id'], chat=True)
        note_ev = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'key': 'p2p:oc_p',
                   'message_id': 'om_sub_note_1', 'sender_id': 'member:小乙', 'sender_name': '小乙', 'owner': False, 'files': []}
        st, hit, msg = tk.members.deliver(tk, m, '下级交上来的留言', note_ev, kind='留言')
        self.assertEqual((st, hit['id']), ('inbox', u['id']), msg)
        got = [i for i in tk.inbox_items(u['id']) if i['text'] == '下级交上来的留言']
        self.assertEqual(len(got), 1); self.assertEqual(got[0]['kind'], '留言')
        # 人类发起任务被 watch_fire 唤醒（带 ext_owner_turn）后，主人未点名下一句仍进原任务收件箱，不另开新任务
        m = self.add_member('丁')
        h = self.e.task(member=m, thing='成员-' + m, status='done', owner=True,
                        initiator=tk.human_initiator(channel='feishu', id=AF.OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p'))
        tk.update(h['id'], chat=True, turn=1)
        wh = tk._mod('webhook')
        w = wh.add(tk.ROOT, 'proj', 'gh', h['id'], '', '看看', '主人')
        self.e.b.watch_fire(w, 'gh', {'delivery': 'd-wake-human'}, b'{"text": "hi @me"}')
        cur = tk.load(h['id'])
        self.assertEqual((cur['status'], cur.get('ext_owner_turn')), ('approved', 2), cur)
        self.assertTrue(tk.is_system_task(cur))
        self.assertFalse(tk.is_system_origin(cur))
        before = len(tk.all_tasks())
        ev = self.e.ev('主人未点名的下一句')
        st, hit, msg = tk.members.deliver(tk, m, ev['content'], self.e.b.member_info(ev))
        self.assertEqual((st, hit['id']), ('inbox', h['id']), msg)
        self.assertEqual(len(tk.all_tasks()), before)
        self.assertIn('主人未点名的下一句', texts(h))

    def test_audit_shell_alt_covers_zh_and_en_and_matches_real_handback_headers(self):
        import re
        tk = self.e.t; mod = tk.i18n
        alt = mod.audit_shell_alt
        hit = lambda text, *keys: bool(re.search(alt(*keys), text, re.I))
        self.assertNotIn('AUDIT_SHELL', mod.PROTOCOL_ALIASES)
        for ns in mod.PROTOCOL_ALIASES: self.assertNotIn('AUDIT_SHELL', mod.PROTOCOL_ALIASES[ns])
        self.assertEqual(set(mod.AUDIT_SHELL), {'head', 'fail_empty', 'evidence', 'handover', 'section', 'note_internal', 'gate_shell'})
        for text in (tk.HB_HEAD['blocked'], tk.HB_HEAD['failed'],
                     'Conclusion: BLOCKED (task handback: stuck)', 'Conclusion: FAIL (task handback: cannot be done)',
                     'Outcome: BLOCKED (no activity)'):
            self.assertTrue(hit(text, 'head'), text)
        for word in ('结论：', 'Conclusion:', 'Outcome:'):
            self.assertIn(word, mod.audit_shell('head'))
        for text in ('任务交回：卡住了', 'task handback: stuck', '任务交回：做不成', 'task handback: cannot be done'):
            self.assertTrue(hit(text, 'fail_empty'), text)
        for text in ('证据：logs/a.log', 'evidence: logs/a.log', 'Evidence: logs/a.log'):
            self.assertTrue(hit(text, 'evidence'), text)
        self.assertIn('证据：', mod.audit_shell('evidence')); self.assertIn('evidence:', mod.audit_shell('evidence'))
        for lang in ('zh', 'en'):
            he = mod.tr(lang, 'tasks.handover_event', why='原因', old='Antigravity', new='Devin')
            hf = mod.tr(lang, 'tasks.handover_fail_event', why='原因', old='Antigravity', new='Devin')
            dp = mod.tr(lang, 'tasks.denied_private', tools='Bash')
            self.assertTrue(hit(he, 'handover'), he)
            self.assertTrue(hit(hf, 'handover'), hf)
            self.assertTrue(hit(hf, 'note_internal'), hf)
            self.assertFalse(hit(dp, 'note_internal'), dp)
        for word in ('做了什么', '怎么验证的', '分支和合并请求', '还剩什么', '任务最后的总结', '任务最后的回复', '云端的报告',
                     'What changed', 'What was done', 'Verification', 'How it was verified', 'Branch & MR', 'Branch and MR',
                     'Remaining', "The task's final summary", "The task's final reply", 'Cloud report'):
            self.assertTrue(hit(word, 'section'), word)
        self.assertTrue(hit('这次先试了 Antigravity，没跑完：原因。服务已自动换 Devin 接手，这一轮还是没成。', 'handover', 'note_internal'))
        self.assertTrue(hit('this run first tried Antigravity, which did not finish: reason. The service automatically handed it to Devin, and this round still did not succeed.', 'handover', 'note_internal'))


if __name__ == '__main__':
    unittest.main()
