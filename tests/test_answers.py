"""答复：主人和派活人答复会话、任务的请求，身份怎么认、全文送到、引用回复、先写收件箱再标已回、出错重送。

Input:  test_accept_flow.Inst 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import sys
import os
import json
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import DeliveryBase, LarkBase, OriginBase  # noqa: E402
from test_accept_flow import Inst  # noqa: E402
from test_accept_flow import MATE  # noqa: E402
from test_accept_flow import OWNER  # noqa: E402
import legacy_marks  # noqa: E402


class AnswerRetryTest(unittest.TestCase):
    """第 3 项：主人答复会话类的请求，新建一条带签名的投递，出错重送；重送的那一轮 [任务指令] 不转两次。"""

    def setUp(self):
        self.e = Inst(self); self.b, self.t, self.tk, self.dl = self.e.b, self.e.t, self.e.t._me(), self.e.t.dl

    def tickd(self):
        st = self.dl.limits(self.tk); st['merge'] = {}; self.dl.limits_save(self.tk, st)
        self.b.delivery_tick(); self.e.drain()

    def ask(self, text='能不能改'):
        me = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': f'p2p:{OWNER}', 'owner': True, 'hop': 0}
        self.dl.submit(self.tk, me, '主人', '授权', text)
        self.tickd()
        return [x for x in self.dl.load(self.tk) if x['text'] == text][0]

    def ans(self, rid, text='可以', mid=None):
        ev = self.e.ev(text)
        if mid: ev['message_id'] = mid
        self.b.answer(ev, rid); self.e.drain()

    def test_owner_answer_turn_is_owner_and_retries(self):
        rec, calls = self.ask(), []

        def stream(cmd, prompt, env, on_extra=None):
            calls.append((prompt, env.get('FCB_OWNER'), env.get('FCB_PRIVATE')))
            if len(calls) == 1: return {'is_error': True, 'result': 'API Error: 529', 'session_id': 's', 'usage': {}}, 'API Error: 529', 0, ''
            return {'result': '改好了', 'session_id': 's', 'usage': {}}, '改好了', 0, ''
        self.b.stream_claude = stream
        self.ans(rec['id'], '可以 ANSWER-1')
        self.tickd(); self.tickd()
        self.assertEqual([(o, p) for _, o, p in calls], [('1', '1'), ('1', '1')], '主人答复那一轮带主人身份，529 之后重送')
        self.assertTrue(all('ANSWER-1' in p for p, *_ in calls))
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'answered')
        self.assertIn('改好了', self.e.out())
        self.tickd(); self.assertEqual(len(calls), 2, '成了就不再送')

    def test_same_words_twice_both_arrive(self):
        a, b = self.ask('第一件'), None
        self.ans(a['id'], '可以', 'om_1'); self.tickd()
        b = self.ask('第二件'); self.ans(b['id'], '可以', 'om_2'); self.tickd()
        p = [s['prompt'] for s in self.e.streams if '回复了你的' in s['prompt']]
        self.assertEqual(len(p), 2, '同样一句“可以”答两条，都要送到')
        self.ans(b['id'], '可以', 'om_2'); self.tickd()
        self.assertEqual(len([s for s in self.e.streams if '回复了你的' in s['prompt']]), 2, '同一条 IM 只算一次')

    def test_redelivery_does_not_steer_twice(self):
        t = self.e.task(owner=True, status='waiting')
        self.e.respond = lambda p, env, cmd: f'好\n[任务指令] {self.t.ref(t)} 接着干'
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主控', '问题', 'Q-1')
        orig = self.b.task_say
        def crash(*a, **k): raise RuntimeError('转完指令、标已送之前出错')
        self.b.task_say = crash; self.tickd()
        self.b.task_say = orig; self.tickd()
        self.assertEqual(len([s for s in self.e.streams if 'Q-1' in s['prompt']]), 2)
        self.assertEqual([x['text'] for x in self.t.inbox_items(t['id'])], ['接着干'], '重送的那一轮不再转一次')

    def test_relay_rerun_does_not_steer_twice(self):
        t = self.e.task(owner=True, status='waiting')
        self.e.respond = lambda p, env, cmd: f'好\n[任务指令] {self.t.ref(t)} 用方案一'
        self.t.event(t['id'], 'question', '选哪个')
        ev = {'relay': True, 'task': t['id'], 'idx': 0, 'event': self.t.events(t['id'], 0)[0]}
        orig = self.b.relay_post
        self.b.relay_post = lambda *a: None   # 转完指令、记 posted 之前服务停了
        self.b.task_relay(ev)
        self.b.relay_post = orig
        self.b.task_relay(ev)
        self.assertEqual([x['text'] for x in self.t.inbox_items(t['id'])], ['用方案一'])

    def test_answer_after_restart_is_not_owner(self):
        rec = self.ask('重启前问的')
        self.ans(rec['id'], '可以 AFTER-RESTART')
        self.dl.KEY = b'x' * 32   # 服务重启：签名钥匙换了
        self.addCleanup(setattr, self.dl, 'KEY', self.dl.KEY)
        self.tickd()
        s = [s for s in self.e.streams if 'AFTER-RESTART' in s['prompt']]
        self.assertEqual([x['env']['FCB_OWNER'] for x in s], ['0'], '签名对不上就不带主人身份')


class AnswerIdentityTest(DeliveryBase):
    """第 1 项：只有主人自己的私聊会话发的请求、又在同一个私聊里答复的，那一轮才带主人身份和私密。"""
    def setUp(self):
        super().setUp(); self.with_socket()

    def evil(self, env):
        """答复那一轮里请服务办事：跑动作、诊断，派活。"""
        self.cmds(env, [['act', 'fix'], ['diag']], [{'op': 'dispatch', 'repo': str(self.e.repo), 'title': '答复派的', 'text': '做 X'}])
        return '收到 OUT-1'

    def ask(self, key, pm=None, text='能不能改', kind='授权'):
        me = {'type': 'pm', 'project': pm, 'ref': pm, 'label': f'{pm} 的项目经理'} if pm else {'type': 'ctrl', 'ref': '主控', 'label': '主控'}
        self.dl.submit(self.tk, dict(me, key=key, owner=False, hop=0), '主人', kind, text, extra={'via': 'cli'})   # 跟 bridge 收到 tasks.py send 时写的一样
        self.tickd()
        rec = [x for x in self.dl.load(self.tk) if x['text'] == text][-1]
        self.assertEqual(rec['status'], 'open')
        return rec

    def go(self, key, pm=None, ev=None, text='可以 ANS-1'):
        self.e.respond = lambda p, env, cmd: self.evil(env) if '回复了你的' in p else '好'
        rec = self.ask(key, pm)
        self.sent0 = len(self.e.sent)
        ev = self.e.ev(f"{self.dl.qid(rec['from'], rec['q'])} {text}", **(ev or {}))
        self.b.dispatch(ev); self.e.drain(); self.tickd(); self.tickd()
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'answered')
        turns = [s for s in self.e.streams if 'ANS-1' in s['prompt'] and '回复了你的' in s['prompt']]
        self.assertEqual(len(turns), 1, '答复文字照送，只送一次')
        self.assertEqual(turns[0]['env']['FCB_SESSION_KEY'], key)
        return ev, turns[0]

    def denied(self, turn):
        self.assertEqual((turn['env']['FCB_OWNER'], turn['env']['FCB_PRIVATE']), ('0', '0'))
        self.assertEqual(self.ran(), 0, 'act 没按主人身份执行')
        self.assertTrue(any('诊断只在' in o for o in self.outs), self.outs)
        new = [x for x in self.t.all_tasks() if x['title'] == '答复派的']
        self.assertTrue(all(x['status'] == 'pending' and not x['requester']['owner'] for x in new), '[派活] 不免批')

    def test_coworker_private_session(self):
        _, t = self.go('p2p:oc_mate'); self.denied(t)
        self.b.dispatch(self.e.ev('接着说 NEXT-1', sender=MATE, chat='oc_mate')); self.e.drain()
        n = [s for s in self.e.streams if 'NEXT-1' in s['prompt']]
        self.assertEqual([(s['env']['FCB_OWNER'], s['env']['FCB_PRIVATE']) for s in n], [('0', '0')])

    def test_wecom_coworker_private_session(self):
        _, t = self.go('wx:p2p:mate'); self.denied(t)

    def test_wecom_owner_answers_coworker(self):
        _, t = self.go('wx:p2p:mate', ev=dict(sender='boss', chat='boss', channel='wecom')); self.denied(t)

    def test_group_session_from_private(self):
        _, t = self.go('grp:oc_g'); self.denied(t)

    def test_group_session_from_same_group(self):
        ev, t = self.go('grp:oc_g', ev=dict(chat='oc_g', chat_type='group')); self.denied(t)
        self.assertTrue([x for x in self.e.sent[self.sent0:] if x[1] == ev['message_id'] and 'OUT-1' in x[2]], '本群会话的话回在本群（对照）')

    def test_coworker_project_manager(self):
        _, t = self.go('proj:proj:p2p:oc_mate', 'proj'); self.denied(t)

    def test_own_private_session_answered_in_group(self):
        for key, pm in (('p2p:oc_p', None), (f'p2p:{OWNER}', None), ('proj:proj:p2p:oc_p', 'proj')):
            with self.subTest(key=key):
                self.setUp()
                ev, t = self.go(key, pm, ev=dict(chat='oc_g', chat_type='group')); self.denied(t)
                out = self.e.sent[self.sent0:]
                self.assertFalse([x for x in out if x[0] == 'reply' and 'OUT-1' in x[2]], '私聊会话的话不发进群')
                self.assertTrue([x for x in out if x[0] == 'lark' and 'OUT-1' in x[2] and OWNER in x[1]], '改发主人私聊，不丢')
                self.assertFalse([x for x in self.t.all_tasks() if x['origin'].get('chat_id') == 'oc_g'], '不把任务挂到群里')

    def test_other_private_session_answered_in_group(self):
        ev, t = self.go('p2p:oc_mate', ev=dict(chat='oc_g', chat_type='group')); self.denied(t)
        self.assertFalse([x for x in self.e.sent[self.sent0:] if x[0] == 'reply' and 'OUT-1' in x[2]])

    def test_own_private_session_same_chat_is_owner(self):
        """对照：主人自己私聊会话发的，又在同一个私聊里答复，照旧带主人身份和私密。"""
        for key, pm, ev in (('p2p:oc_p', None, {}), (f'p2p:{OWNER}', None, {}), ('proj:proj:p2p:oc_p', 'proj', {}),
                            ('wx:p2p:boss', None, dict(sender='boss', chat='boss', channel='wecom'))):
            with self.subTest(key=key):
                self.setUp()
                _, t = self.go(key, pm, ev=ev)
                self.assertEqual((t['env']['FCB_OWNER'], t['env']['FCB_PRIVATE']), ('1', '1'))
                if not pm: self.assertEqual(self.ran(), 1)
                self.assertIn('OUT-1', self.e.out())

    def test_owner_private_other_channel(self):
        """飞书私聊会话发的请求，从企微私聊答：不是同一个私聊。"""
        _, t = self.go('p2p:oc_p', ev=dict(sender='boss', chat='boss', channel='wecom')); self.denied(t)

    def test_request_not_written_by_service_is_not_owner(self):
        """请求本身的签名对不上（手写的、服务重启前写的）：分不清是不是主人私聊会话发的，答复照送，不带主人身份。"""
        self.e.respond = lambda p, env, cmd: self.evil(env) if '回复了你的' in p else '好'
        rec = self.ask('p2p:oc_p')
        self.dl.update(self.tk, rec['id'], **{'from': dict(rec['from'], label='改过')})
        self.b.dispatch(self.e.ev(f"主控.q{rec['q']} 可以 ANS-1")); self.e.drain(); self.tickd()
        t = [s for s in self.e.streams if 'ANS-1' in s['prompt'] and '回复了你的' in s['prompt']]
        self.assertEqual(len(t), 1); self.denied(t[0])

    def test_retry_keeps_the_rule(self):
        calls = []

        def stream(cmd, prompt, env, on_extra=None):
            if '回复了你的' in prompt: calls.append((env['FCB_OWNER'], env['FCB_PRIVATE']))
            if len(calls) == 1 and '回复了你的' in prompt: return {'is_error': True, 'result': 'API Error: 529', 'session_id': 's', 'usage': {}}, 'API Error: 529', 0, ''
            self.cmds(env, [['act', 'fix']])   # 同事会话那一轮跑动作：照命令行的规矩，不按主人身份
            return {'result': 'OUT-2', 'session_id': 's', 'usage': {}}, 'OUT-2', 0, ''
        self.with_socket()
        rec = self.ask('p2p:oc_mate')
        self.b.stream_claude = stream
        self.b.answer(self.e.ev('可以'), rec['id']); self.e.drain()
        for _ in range(3): self.tickd()
        self.assertEqual(calls, [('0', '0'), ('0', '0')]); self.assertEqual(self.ran(), 0)
        self.assertTrue(self.outs and all('已提交权限请求' in o for o in self.outs), self.outs)   # 同事那边的动作走审批，不当场跑
        self.assertIn('OUT-2', self.e.out())

    def test_restart_does_not_leak_private_session_into_group(self):
        self.e.respond = lambda p, env, cmd: 'OUT-3' if '回复了你的' in p else '好'
        rec = self.ask('p2p:oc_p')
        ev = self.e.ev('可以 ANS-1', chat='oc_g', chat_type='group')
        self.b.answer(ev, rec['id']); self.e.drain()
        self.dl.KEY = b'y' * 32
        self.tickd()
        t = [s for s in self.e.streams if 'ANS-1' in s['prompt']]
        self.assertEqual([(s['env']['FCB_OWNER'], s['env']['FCB_PRIVATE']) for s in t], [('0', '0')])
        self.assertFalse([x for x in self.e.sent if x[0] == 'reply' and 'OUT-3' in x[2]]); self.assertIn('OUT-3', self.e.out())

    def test_reply_target_is_valid(self):
        """第 7 项：提示里给的回复目标要能用。"""
        _, t = self.go('p2p:oc_mate')
        self.assertNotIn('--to 答复:', t['prompt'])
        self.assertTrue(self.dl.parse_target(self.b.reply_target({'type': 'im', 'ref': '答复:x'}), {}))

    def test_session_answer_not_recorded_is_not_answered(self):
        rec = self.ask('p2p:oc_mate')
        self.b.tasks.dl.submit = lambda *a, **k: (_ for _ in ()).throw(OSError('盘满了'))
        try: self.b.answer(self.e.ev('可以'), rec['id'])
        except OSError: pass
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'open')
        self.assertNotIn('转过去了', self.e.out())


class TaskAnswerTest(DeliveryBase):
    """第 6 项：任务请求的答复先写收件箱，再标已回。"""

    def ask(self):
        t = self.e.task(owner=True, status='waiting')
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主人', '授权', 'TASK-Q'); self.tickd()
        return t, [x for x in self.dl.load(self.tk) if x['text'] == 'TASK-Q'][0]

    def test_inbox_failure_keeps_request_open(self):
        t, rec = self.ask()
        orig = self.t.inbox_add
        self.t.inbox_add = lambda *a, **k: (_ for _ in ()).throw(OSError('盘满了'))
        ev = self.e.ev('可以')
        try: self.b.answer(ev, rec['id'])
        except OSError: pass
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'open', '没写进收件箱，不标已回')
        self.assertEqual(self.t.load(t['id'])['status'], 'waiting')
        self.t.inbox_add = orig
        self.b.answer(ev, rec['id'])
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'answered')
        self.assertEqual([x['owner'] for x in self.t.inbox_items(t['id'])], [True], '任务请求的答复身份不丢')
        self.assertEqual(self.t.load(t['id'])['status'], 'approved')

    def test_mark_failure_does_not_write_twice(self):
        t, rec = self.ask()
        orig = self.dl.answered
        self.dl.answered = lambda *a: (_ for _ in ()).throw(OSError('盘满了'))
        ev = self.e.ev('可以')
        try: self.b.answer(ev, rec['id'])
        except OSError: pass
        self.dl.answered = orig
        self.b.answer(ev, rec['id'])
        self.assertEqual(len(self.t.inbox_items(t['id'])), 1, '同一条 IM 只进一次收件箱')
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'answered')


class FullAnswerTest(LarkBase):
    """第 1 项：主人的 IM 答复不截。"""

    def test_session_answer_not_cut(self):
        for key, pm, n in (('p2p:oc_mate', None, 400), ('p2p:oc_p', None, 5000), ('proj:proj:p2p:oc_mate', 'proj', 2500)):
            with self.subTest(key=key):
                self.setUp()
                rec, _ = self.ask(key, 'Q-1', pm)
                self.b.dispatch(self.e.ev(f"{self.dl.qid(rec['from'], rec['q'])} HEAD" + '字' * n + '-TAIL')); self.e.drain(); self.tickd()
                t = self.turns('回复了你的')
                self.assertEqual(len(t), 1)
                self.assertIn('HEAD' + '字' * n + '-TAIL', t[0]['prompt'])

    def test_cut_is_said(self):
        """智能体之间的投递照旧有上限，截了在回执里明说。"""
        r = self.dl.submit(self.tk, self.sender('p2p:oc_p'), '项目经理 proj', '留言', '长' * 2300)
        self.assertIn('没送全', r); self.assertIn('2000', r)
        r = self.dl.submit(self.tk, self.sender('p2p:oc_p'), '项目经理 proj', '留言', '短话')
        self.assertNotIn('没送全', r)

    def test_thing_note_cut_is_said(self):
        t = self.e.task(thing='甲'); self.t.sibling_save(self.t.load(t['id']), 1, '现状：x')
        r = self.dl.submit(self.tk, self.sender('p2p:oc_p'), '事 proj/甲', '留言', '长' * 400)
        self.assertIn('没写全', r)
        self.assertIn('截', self.t.sibling(self.t.load(t['id']))['inbound'][-1]['text'][-20:])

    def test_digest_cut_is_said(self):
        self.dl.digest_add(self.tk, {'from': {'ref': 'x'}, 'kind': '留言', 'text': '长' * 250, 'id': 1})
        self.assertIn('截', self.dl.limits(self.tk)['digest'][0]['text'][-20:])

    def test_verify_command_not_cut(self):
        cmd = 'true ' + ' && true' * 80 + ' && echo END'
        _, d = legacy_marks.parse_directive(self.b, f"好\n[派活]\n仓库: {self.e.repo}\n标题: x\n验证: {cmd}\n任务书:\n做")
        self.assertEqual(d['verify'], cmd)


class QuoteReplyTest(LarkBase):
    """第 2 项：引用回复会话请求有人认；一条没答的不堵别的会话。"""

    def quote(self, rec, text='可以，照办 ANS', **kw):
        ev = dict(self.e.ev(text, **kw), parent_id=self.posted_id(rec)); self.b.dispatch(ev); self.e.drain(); self.tickd()
        return ev

    def test_quote_answers_coworker_session_without_owner(self):
        for key, pm in (('p2p:oc_mate', None), ('wx:p2p:mate', None), ('grp:oc_g', None), ('proj:proj:p2p:oc_mate', 'proj')):
            with self.subTest(key=key):
                self.setUp()
                rec, _ = self.ask(key, 'Q-1', pm)
                self.e.respond = lambda p, env, cmd: '[服务命令] act fix\nOUT' if '回复了你的' in p else '好'
                self.quote(rec)
                self.assertEqual(self.st(rec), 'answered')
                t = self.turns('ANS')
                self.assertEqual([(x['env']['FCB_SESSION_KEY'], x['env']['FCB_OWNER'], x['env']['FCB_PRIVATE']) for x in t], [(key, '0', '0')],
                                 '只进发起会话，不进主人自己的会话，不带主人身份')
                self.assertEqual(self.ran(), 0)

    def test_quote_own_private_is_owner(self):
        for key, pm in (('p2p:oc_p', None), ('proj:proj:p2p:oc_p', 'proj')):
            with self.subTest(key=key):
                self.setUp()
                rec, _ = self.ask(key, 'Q-1', pm); self.quote(rec)
                self.assertEqual([(x['env']['FCB_SESSION_KEY'], x['env']['FCB_OWNER']) for x in self.turns('ANS')], [(key, '1')])

    def test_others_quote_is_not_an_answer(self):
        rec, _ = self.ask('p2p:oc_mate', 'Q-1')
        ev = dict(self.e.ev('可以 ANS', sender=MATE, chat='oc_mate'), parent_id=self.posted_id(rec))
        self.b.dispatch(ev); self.e.drain(); self.tickd()
        self.assertEqual(self.st(rec), 'open')
        self.assertFalse(self.turns('回复了你的'))

    def test_quote_survives_restart_and_500_other_messages(self):
        rec, _ = self.ask('p2p:oc_mate', 'Q-1'); mid = self.posted_id(rec)
        for i in range(600): self.b.post_note(f'om_x{i}', 100000 + i)
        self.e.start(); self.b, self.t, self.tk, self.dl = self.e.b, self.e.t, self.e.t._me(), self.e.t.dl; self.b.lark = self.lark
        self.assertEqual(self.b.posted.get(mid), rec['id'], '还没答的请求，消息 ID 不裁')
        self.b.dispatch(dict(self.e.ev('可以 ANS'), parent_id=mid)); self.e.drain(); self.tickd()
        self.assertEqual(self.st(rec), 'answered')

    def test_open_request_does_not_block_other_sessions(self):
        a, _ = self.ask('p2p:oc_mate', 'Q-A')
        b, out = self.ask('grp:oc_g', 'Q-B')
        c, _ = self.ask('proj:proj:p2p:oc_mate', 'Q-C', 'proj'); d, _ = self.ask('proj:proj:grp:oc_g', 'Q-D', 'proj')
        self.assertEqual([self.st(x) for x in (a, b, c, d)], ['open'] * 4); self.assertNotIn('排在第', out)
        self.assertEqual(len({(x['from']['ref'], x['q']) for x in (a, b, c, d)}), 4, '编号仍然各是各的')
        e, out = self.ask('p2p:oc_mate', 'Q-E')
        self.assertEqual(self.st(e), 'queued', '对照：同一个会话还是一次挂一条'); self.assertIn('排在第 2', out)
        self.dl.limits_save(self.tk, {'progress': {}, 'owner': [], 'digest': []})   # 主人私聊的限额不是这里要测的
        self.quote(a); self.tickd()
        self.assertEqual(self.st(e), 'open')

    def test_queued_before_upgrade_is_released(self):
        """升级前按发送方排的队：堵着它的那条是别的会话的，升级后放出来。"""
        a, _ = self.ask('p2p:oc_mate', 'Q-A'); b, _ = self.ask('grp:oc_g', 'Q-B')
        self.dl.update(self.tk, b['id'], status='queued')
        self.tickd()
        self.assertEqual(self.st(b), 'open'); self.assertEqual(self.st(a), 'open', '不丢、不当成同意')

    def test_send_failure_is_not_open(self):
        self.down = True
        rec, _ = self.ask('p2p:oc_mate', 'Q-1')
        self.assertEqual(self.st(rec), 'new', '没发出去不算挂在主人那里')
        self.tickd(); self.assertEqual(self.st(rec), 'new')
        self.down = False; self.tickd()
        self.assertEqual(self.st(rec), 'open'); self.posted_id(rec)
        keys = {a[a.index('--idempotency-key') + 1] for a in (json.loads(x[1]) for x in self.e.sent if x[0] == 'lark') if '+messages-send' in a}
        self.assertEqual(len(keys), 1, '重发用同一个幂等键')

    def test_task_request_send_failure_is_not_open(self):
        t = self.e.task(owner=True)
        orig, self.b.reply = self.b.reply, lambda *a, **k: False
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主人', '授权', 'TQ'); self.tickd()
        rec = [x for x in self.dl.load(self.tk) if x['text'] == 'TQ'][0]
        self.assertEqual(self.st(rec), 'new')
        self.b.reply = orig; self.tickd(); self.assertEqual(self.st(rec), 'open')

    def test_reply_returns_false_when_send_fails(self):
        from importlib import util
        sp = util.spec_from_file_location('b5', self.e.inst / 'bridge.py'); m = util.module_from_spec(sp); sp.loader.exec_module(m)
        m.lark = lambda *a, **k: types.SimpleNamespace(returncode=1, stdout='', stderr='x')
        self.assertIs(m.reply({'channel': 'feishu', 'message_id': 'om_1'}, 'x', False), False)
        self.assertIs(m.wecom_send({'op': 'send'}), False)

    def test_request_says_how_to_reply(self):
        rec, _ = self.ask('p2p:oc_mate', 'Q-1')
        msg = [x[2] for x in self.e.sent if x[0] == 'lark' and 'Q-1' in x[2]][0]
        self.assertIn(f"主控.q{rec['q']} ", msg); self.assertIn('引用', msg)
        self.b.lark = lambda args, stdin=None, timeout=60: self.e.sent.append(('lark', json.dumps(args), stdin or '')) or types.SimpleNamespace(returncode=0, stdout='不是 JSON', stderr='')
        rec, _ = self.ask('grp:oc_g', 'Q-2')
        self.assertEqual(self.st(rec), 'open')
        self.b.dispatch(self.e.ev(f"主控.q{rec['q']} 可以 ANS2")); self.e.drain(); self.tickd()
        self.assertEqual(self.st(rec), 'answered', '拿不到 ID，按写的办法回得到')

    def wecom(self):
        self.b.FEISHU_ON = False
        self.b.WECOM = dict(self.b.WECOM, enabled=True, owner_userid='boss')

    def test_wecom_request_says_how_and_quote_works(self):
        self.wecom()
        rec, _ = self.ask('wx:p2p:mate', 'Q-1')
        self.assertEqual(self.st(rec), 'open')
        msg = [json.loads(x[2])['content'] for x in self.e.sent if x[0] == 'wecom' and 'Q-1' in x[2]][0]
        self.assertIn(f"主控.q{rec['q']} ", msg)
        bev = lambda **k: dict(self.e.ev('可以 ANS', sender='boss', chat='boss', channel='wecom'), **k)
        q = {'content': msg, 'sender': {}, 'create_time': ''}
        self.b.dispatch(dict(bev(), sender_id='mate', chat_id='mate', quoted=q)); self.e.drain()
        self.b.dispatch(dict(bev(chat_type='group', chat_id='g'), quoted=q)); self.e.drain()
        self.b.dispatch(dict(bev(), quoted={'content': '我看看 ' + msg})); self.e.drain()
        self.assertEqual(self.st(rec), 'open', '别人引用、群里引用、只是提到编号的，都不算')
        self.b.dispatch(dict(bev(), quoted=q)); self.e.drain(); self.tickd()
        self.assertEqual(self.st(rec), 'answered')
        t = self.turns('回复了你的'); self.assertEqual([(x['env']['FCB_SESSION_KEY'], x['env']['FCB_OWNER']) for x in t], [('wx:p2p:mate', '0')])

    def test_wecom_task_question_says_how(self):
        t = self.e.task(owner=False, origin={'channel': 'wecom', 'chat_id': 'mate', 'chat_type': 'p2p', 'message_id': 'm1', 'key': 'wx:p2p:mate'},
                        requester={'channel': 'wecom', 'id': 'mate', 'name': '同事', 'owner': False})
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '派活人', '问题', 'WQ'); self.tickd()
        msg = [x[2] for x in self.e.sent if x[0] == 'wecom' and 'WQ' in x[2]][0]
        self.assertIn(self.t.ref(t) + ' 你的答复', msg)


class CoworkerAnswerTest(OriginBase):
    def test_owner_answers(self):
        for how in ('quote', 'number'):
            with self.subTest(how=how):
                self.setUp()
                t = self.mate(status='waiting'); rec, _ = self.put(t); self.assertEqual(len(self.dms()), 1)
                long = '可以 ANS' + '字' * 3000 + '-END'
                ev = self.e.ev(long) if how == 'quote' else self.e.ev(f"{self.t.ref(t)}.q{rec['q']} {long}")
                if how == 'quote': ev['parent_id'] = self.posted_id(rec)
                n = len(self.e.streams)
                self.b.dispatch(ev); self.e.drain(); self.tickd()
                self.b.answer(ev, rec['id'])   # 同一条消息再来一次
                box = self.inbox(t); self.assertEqual(len(box), 1, '只进一次'); self.assertIn(long, box[0]['text'])
                self.assertEqual(self.st(rec), 'answered'); self.assertEqual(self.t.load(t['id'])['status'], 'approved')
                self.assertFalse(self.t.load(t['id'])['requester']['owner'])
                self.assertEqual(len(self.e.streams), n, '哪个会话都没被叫起来')
                self.assertFalse([x for x in self.say if 'ANS' in x[1]], '答复不进派活人的会话')
                self.b.dispatch(self.e.ev('接着说 NEXT', sender=MATE, chat='oc_mate')); self.e.drain()
                self.assertEqual([(s['env']['FCB_OWNER'], s['env']['FCB_PRIVATE']) for s in self.turns('NEXT')], [('0', '0')])
                env = self.t.hook_env(self.t.load(t['id'])['requester'].get('owner'), False, 'oc_mate', 'feishu', t['id'])
                self.assertEqual(env['FCB_OWNER'], '0')

    def test_requester_and_others_are_not_owner(self):
        t = self.mate(status='waiting'); rec, _ = self.put(t); self.assertEqual(len(self.dms()), 1)
        for who, chat in ((MATE, 'oc_mate'), ('ou_other', 'oc_o')):
            for text, pid in (('可以 X', self.posted_id(rec)), (f"{self.t.ref(t)}.q{rec['q']} 可以 X", None)):
                ev = self.e.ev(text, sender=who, chat=chat)
                if pid: ev['parent_id'] = pid
                self.b.dispatch(ev); self.e.drain(); self.b.answer(ev, rec['id'])
        self.assertEqual(self.st(rec), 'open'); self.assertFalse(self.inbox(t))

    def test_task_command_once_on_529(self):
        """对照：主控那一轮 529 重送，[任务指令] 不转两次（第四轮的规则，同事的任务也一样）。"""
        t = self.mate(status='waiting'); e = {'kind': 'question', 'text': 'x'}
        for _ in range(2): self.b.relay_followups(self.t.load(t['id']), f"[任务指令] {self.t.ref(t)} 先别动", idem='pm1e1')
        self.assertEqual(len(self.inbox(t)), 1); self.assertFalse(self.inbox(t)[0]['owner'])

    def test_answer_after_task_finished_is_said(self):
        t = self.mate(); rec, _ = self.put(t); self.t.update(t['id'], status='failed')
        ev = self.e.ev(f"{self.t.ref(t)}.q{rec['q']} 可以"); self.b.dispatch(ev); self.e.drain()
        got = [x[1] for x in self.say if x[0] == ev['message_id']]
        self.assertEqual(len(got), 1); self.assertIn('失败', got[0]); self.assertIn(f"{self.t.ref(t)} ", got[0])
        self.assertEqual(len(self.inbox(t)), 1, '不丢')


if __name__ == '__main__':
    unittest.main()
