"""PR #6 第四轮复审：答复会话请求的身份（第 1 项）、act 的幂等（第 3 项，3.27 起是 tasks.py act，原来的 [服务命令] act）、任务请求的答复先写收件箱（第 6 项）、设备钩子的长度上限（第 8 项）。
Input: test_accept_flow.Inst 生成的临时实例
Output: unittest 结果
Pos: 每条在 734fe80 上都挂（写明“对照”的除外）；沙箱和发件箱在 test_review_round4_box.py
"""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_flow import Inst, MATE, OWNER  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self); self.b, self.t, self.tk, self.dl = self.e.b, self.e.t, self.e.t._me(), self.e.t.dl
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        (self.e.inst / 'actions' / 'fix.json').write_text(json.dumps(
            {'script': 'echo RAN >> ran.txt; echo FIXED-$(wc -l < ran.txt)', 'params': {'n': r'\d+'}, 'category': '修补'}), encoding='utf-8')
        self.b.WECOM = dict(self.b.WECOM, owner_userid='boss')

    def tickd(self):
        st = self.dl.limits(self.tk); st['merge'] = {}; self.dl.limits_save(self.tk, st)
        self.b.delivery_tick(); self.e.drain()

    def ran(self):
        f = self.e.inst / 'ran.txt'
        return f.read_text().count('RAN') if f.exists() else 0

    def with_socket(self):
        srv = self.b.ident_start(); self.addCleanup(srv.close); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.BOX_WAIT = 0.5; self.outs = []

    def cmds(self, env, calls, recs=()):
        """假模型在这一轮里真的跑 tasks.py 命令（走套接字，一次 Bash 里连着写）；recs 是交进收件格的记录。"""
        tok = env.get('FCB_BOX')
        self.b.grant(os.getpid(), {'key': 'x', 'box': tok})
        self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': ' && '.join('python3 tasks.py ' + ' '.join(c) for c in calls)}}]}})
        for c in calls:
            r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *c], capture_output=True, text=True, env=self.e.clean_env(), timeout=60)
            self.outs.append(r.stdout + r.stderr)
        self.b.ungrant(os.getpid())
        with self.b.BOX_LOCK: self.b.BOXES[tok]['blocks'].extend(recs)


class AnswerIdentityTest(Base):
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
        self.assertTrue(self.outs and all('已提交审批' in o for o in self.outs), self.outs)   # 同事那边的动作走审批，不当场跑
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


class TaskAnswerTest(Base):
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


class ServiceActOnceTest(Base):
    """第 3 项：主人私聊那一轮的 tasks.py act 按这一轮的幂等键只执行一次，结果在回执里，不丢。"""

    def setUp(self):
        super().setUp(); self.with_socket()

    def acting(self, n=1, reply='好'):
        def respond(p, env, cmd):
            self.cmds(env, [['act', 'fix', '--n', '3']] * n)
            return reply
        return respond

    def test_redelivery_does_not_run_again(self):
        t = self.e.task(owner=True, status='waiting')
        self.e.respond = self.acting()
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主控', '问题', 'Q-1')
        orig = self.b.task_say
        self.b.task_say = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('标已送之前出错')); self.tickd()
        self.b.task_say = orig; self.tickd()
        self.assertEqual(len(self.outs), 2, '重送的那一轮照样拿到结果')
        self.assertEqual(self.ran(), 1, '只执行一次')
        self.assertTrue(all('FIXED-1' in o for o in self.outs), self.outs)

    def test_two_acts_in_one_turn_both_run(self):
        """对照：同一轮里真跑了两次同样的命令，是两次。"""
        self.e.respond = self.acting(2)
        self.b.dispatch(self.e.ev('跑两次')); self.e.drain()
        self.assertEqual(self.ran(), 2)
        self.b.dispatch(self.e.ev('再跑')); self.e.drain()
        self.assertEqual(self.ran(), 4, '新的一条消息照样跑')

    def test_failed_turn_retry_does_not_rerun_but_finished_turn_does(self):
        """act 跑了、这一轮没跑完（超时）：同一个会话半小时内再要，拿上次的结果不重跑；这一轮跑完了（结果交代过）再要，就是新的一次。"""
        real = self.b.stream_claude
        def stream(cmd, prompt, env, on_extra=None):
            self.cmds(env, [['act', 'fix', '--n', '3']]); raise subprocess.TimeoutExpired(cmd, 1)
        self.b.stream_claude = stream
        self.b.dispatch(self.e.ev('修一下')); self.e.drain()
        self.b.stream_claude = real
        self.assertEqual(self.ran(), 1)
        self.e.respond = self.acting(1, '看到结果了')
        self.b.dispatch(self.e.ev('刚才超时了，再来')); self.e.drain()
        self.assertEqual(self.ran(), 1, '上次执行过、这一轮没跑完的，重试不再跑')
        self.assertIn('FIXED-1', self.outs[-1]); self.assertIn('已经执行过', self.outs[-1])
        self.b.dispatch(self.e.ev('再跑一次')); self.e.drain()
        self.assertEqual(self.ran(), 2, '结果交代过以后再要，就是新的一次')

    def test_crash_while_running_is_not_rerun(self):
        orig = self.b.acts.execute

        class Crash(BaseException): pass
        def boom(*a): orig(*a); raise Crash('服务停了')
        self.b.acts.execute = boom
        with self.assertRaises(Crash): self.b.service_once('act fix', 'p2p:oc_p', 'om_same', {})
        self.b.acts.execute = orig
        self.assertEqual(self.ran(), 1)
        self.assertIn('没有重跑', self.b.service_once('act fix', 'p2p:oc_p', 'om_same', {}))
        self.assertEqual(self.ran(), 1, '执行到一半服务停了，不知道成没成：不重跑，说清楚')


class DeviceLengthTest(Base):
    """第 8 项：命令太长、太绕，设备钩子按拦处理并说明原因，不拖到钩子超时被放行。"""

    def run_(self, cmd):
        t0 = time.time()
        r = self.e.bash('device_guard.py', cmd, FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p')
        return r, time.time() - t0

    def test_long_command_is_blocked_fast(self):
        r, s = self.run_('echo $(a b) "x" ; ' * 22000 + 'devcli list')
        self.assertEqual(r.returncode, 2); self.assertIn('太长', r.stderr); self.assertLess(s, 5)

    def test_deeply_nested_command_is_blocked_fast(self):
        r, s = self.run_('$(' * 30 + 'echo a ' * 300 + ')' * 30)
        self.assertEqual(r.returncode, 2); self.assertIn('太绕', r.stderr); self.assertLess(s, 20)

    def test_normal_long_command_passes(self):
        """对照：几十 KB 的 heredoc 照常放行。"""
        r, s = self.run_("cat > f.txt <<'EOF'\n" + 'some text line here\n' * 2500 + 'EOF\n')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertLess(s, 10)


if __name__ == '__main__':
    unittest.main()
