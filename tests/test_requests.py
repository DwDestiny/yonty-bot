"""请求：编号、退回重发、怎么关、来源回不了换私聊、同事任务的动作、act 只办一次、没跑完的动作、起线程失败、转交。

Input:  test_accept_flow.Inst 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import unittest
import sys
import os
import json
import subprocess
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import BODY, DeliveryBase, LarkBase, OriginBase, RequestBase  # noqa: E402
from test_accept_flow import MATE  # noqa: E402
from test_accept_flow import OWNER  # noqa: E402

DAY = 86400


class ServiceActOnceTest(DeliveryBase):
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
        def respond(p, env, cmd):
            self.cmds(env, [['act', 'fix', '--n', '3']])
            tok = env.get('FCB_BOX')
            self.b.grant(os.getpid(), {'key': env.get('FCB_SESSION_KEY', ''), 'box': tok})
            try:
                self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {
                    'command': 'python3 tasks.py reply'}}]}})
                ok, msg = self.b.box_reply(os.getpid(), '好')
                self.assertTrue(ok, msg)
            finally:
                self.b.ungrant(os.getpid())
            return '好'
        self.e.respond = respond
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


class NumberTest(LarkBase):
    """第 3 项：编号只增不减，不随裁剪变。"""

    def clock(self):
        now = {'t': time.time()}; self.dl.time = types.SimpleNamespace(time=lambda: now['t'], **{k: getattr(time, k) for k in ('strftime', 'localtime', 'sleep')})
        return now

    def submit(self, text, key='p2p:oc_p'):
        self.dl.submit(self.tk, self.sender(key), '主人', '授权', text)
        return [x for x in self.dl.load(self.tk) if x['text'] == text][-1]

    def test_clock(self):
        now = self.clock(); t0, got = now['t'], []
        for d in (0, 5, 8, 8.01):
            now['t'] = t0 + d * DAY
            r = self.submit(f'D{d}'); got.append((r['q'], r['id'])); self.dl.update(self.tk, r['id'], status='open')
            if d != 8.01: self.dl.answered(self.tk, r['id'])
        self.assertEqual([q for q, _ in got], [1, 2, 3, 4]); self.assertEqual(len({i for _, i in got}), 4)
        self.assertEqual(self.dl.by_qid(self.tk, '主控.q4')['text'], 'D8.01')

    def test_ids_not_reused_after_all_trimmed(self):
        now = self.clock()
        a = self.submit('A'); self.dl.answered(self.tk, a['id']); self.b.post_note('om_old', a['id'])
        now['t'] += 8 * DAY
        b = self.submit('B')
        self.assertGreater(b['id'], a['id']); self.assertGreater(b['q'], a['q'])
        self.dl.update(self.tk, b['id'], status='open')
        self.b.dispatch(dict(self.e.ev('可以'), parent_id='om_old')); self.e.drain()
        self.assertEqual(self.st(b), 'open', '引用老消息不会答到新请求上')

    def test_existing_records_before_upgrade(self):
        """升级前的记录：没有计数文件，前面的已经裁了，只剩 q5（open）。"""
        a = self.submit('A')
        for f in (self.e.inst / 'state' / 'deliveries').glob('seq*'): f.unlink()
        self.dl.update(self.tk, a['id'], q=5, id=40)
        (self.e.inst / 'state' / 'posted.json').write_text(json.dumps({'om_z': 77}))
        b = self.submit('B', 'grp:oc_g')
        self.assertEqual(b['q'], 6); self.assertGreater(b['id'], 77)
        (self.e.inst / 'state' / 'deliveries' / 'seq.json').write_text('坏的')
        self.assertEqual(self.submit('C', 'grp:oc_h')['q'], 7)

    def test_by_qid_prefers_open(self):
        a = self.submit('A'); b = self.submit('B', 'grp:oc_g')
        self.dl.update(self.tk, a['id'], status='answered'); self.dl.update(self.tk, b['id'], q=a['q'], status='open')
        self.assertEqual(self.dl.by_qid(self.tk, f"主控.q{a['q']}")['text'], 'B')

    def test_owner_reply_to_numbered_question(self):
        """主人回复带编号 q=1 的提问并转交：open 期间签名仍有效，负责人收到的指令保留 owner=True；answered 后改回 new 拒重放。"""
        self.e.task(status='done')
        self.e.respond = lambda p, env, cmd: '好，转了\n[转交] proj 备注：看下' if '回复了你的' in p else '收到'
        rec = self.ask('p2p:oc_p', 'Q-1')[0]
        self.assertEqual((rec['q'], self.st(rec)), (1, 'open'))
        self.assertTrue(self.dl.signed(rec), 'open 等回复期间签名必须仍为 True')
        self.assertNotIn(rec['sig'], self.dl.USED, 'open 不应进 USED')
        self.b.dispatch(dict(self.e.ev('交给 proj 去做 WORDS-9'), parent_id=self.posted_id(rec)))
        self.e.drain(); self.tickd(); self.e.drain()
        m = self.t.members.lead_of(self.t._me(), 'proj')
        items = [x for t in self.t.all_tasks() if t.get('member') == m['name'] for x in self.t.inbox_items(t['id'])]
        words = [x for x in items if x['kind'] == '指令']
        self.assertEqual([(x['text'], x['owner']) for x in words], [('交给 proj 去做 WORDS-9', True)])
        self.assertTrue(self.t.personal(words[0]))
        self.assertEqual(self.st(rec), 'answered')
        recs = self.dl.load(self.tk)
        for x in recs:
            if x['id'] == rec['id']: x['status'] = 'new'
        self.dl.save(self.tk, recs)
        self.assertFalse(self.dl.signed(self.dl.find(self.tk, rec['id'])), 'answered 改回 new 重放也不认')

    def test_action_ids(self):
        """同类：动作审批编号按条数算，裁到 500 条后重号；待批的不裁。"""
        (self.e.inst / 'actions' / 'ask.json').write_text(json.dumps({'script': 'true', 'category': '授权'}))
        me = self.sender('p2p:oc_p'); f = self.e.inst / 'state' / 'actions.json'
        f.write_text(json.dumps([{'id': '主控.a1', 'name': 'ask', 'params': {}, 'by': '主控', 'status': 'pending', 'ts': 1}]
                                + [{'id': f'主控.a{i}', 'name': 'ask', 'params': {}, 'by': '主控', 'status': 'done', 'ts': 1} for i in range(700, 1200)]))
        self.b.acts.request(self.tk, 'ask', {}, me)
        xs = json.loads(f.read_text())
        self.assertEqual(xs[-1]['id'], '主控.a1200'); self.assertIn('主控.a1', [x['id'] for x in xs], '待批的不裁')
        f.write_text('[]'); self.b.acts.request(self.tk, 'ask', {}, me)
        self.assertEqual(json.loads(f.read_text())[-1]['id'], '主控.a1201')


class UnfinishedActTest(LarkBase):
    """第 5 项：启动时没结果的动作私聊告诉主人，不自动重跑。"""

    def test_told_once(self):
        f = self.e.inst / 'state' / 'service_acts.json'
        rec = lambda **k: dict({'ts': time.time() - 100, 'sess': 'p2p:oc_p', 'turn': 't', 'line': 'act fix --n 3', 'res': None}, **k)
        f.write_text(json.dumps({'a': rec(), 'b': rec(line='act fix --n 4', res='好了'), 'c': rec(line='act fix --n 5', ts=time.time() + 60)}))
        self.b.v2_tick(); self.b.v2_tick()
        msg = [x[2] for x in self.e.sent if x[0] == 'lark' and 'act fix --n 3' in x[2]]
        self.assertEqual(len(msg), 1); self.assertIn('没有重跑', msg[0])
        self.assertNotIn('--n 4', self.e.out()); self.assertNotIn('--n 5', self.e.out(), '这次启动之后开始、还在跑的不算')
        self.assertEqual(self.ran(), 0)

    def test_send_failure_is_retried(self):
        f = self.e.inst / 'state' / 'service_acts.json'
        f.write_text(json.dumps({'a': {'ts': 1, 'sess': 's', 'turn': 't', 'line': 'act fix --n 3', 'res': None}}))
        self.down = True; self.b.v2_tick(); self.down = False; self.e.sent.clear(); self.b.v2_tick()
        self.assertIn('act fix --n 3', self.e.out())


class ThreadTest(LarkBase):
    """第 7、8 项。"""

    def no_threads(self):
        def boom(*a, **k): raise RuntimeError("can't start new thread")
        real = self.b.threading
        self.b.threading = types.SimpleNamespace(Thread=lambda *a, **k: types.SimpleNamespace(start=boom, join=boom), Lock=threading.Lock, Semaphore=threading.Semaphore)
        return lambda: setattr(self.b, 'threading', real)

    def test_locks_released_when_thread_fails(self):
        back = self.no_threads()
        for fn, lk in ((self.b.outbox_tick, self.b.OUTBOX_BUSY), (self.b.schedules_tick, self.b.SCH_BUSY)):
            with self.subTest(fn=fn.__name__):
                try: fn()
                except RuntimeError: pass
                self.assertTrue(lk.acquire(blocking=False), '锁放了'); lk.release()
        back()

    def test_enqueue_recovers(self):
        """同类：会话队列登记了、线程没起来，之后的消息照样有人处理。"""
        back = self.no_threads()
        try: self.b.dispatch(self.e.ev('第一条 M1'))
        except RuntimeError: pass
        back()
        self.b.dispatch(self.e.ev('第二条 M2'))
        for _ in range(50):
            if self.turns('M2'): break
            time.sleep(0.1)
        self.assertTrue(self.turns('M2'))

    def outbox(self, *rows):
        (self.e.inst / 'actions' / 'slow.json').write_text(json.dumps({'script': 'echo RAN >> ran.txt; sleep 2', 'category': '修补', 'coworker_ok': True}))
        sc = self.e.inst / 'scope.json'; sc.write_text(json.dumps({'actions': ['slow'], 'to': '主控'}))
        t = self.e.task(owner=False, schedule='proj#S1', scope=str(sc)); d = Path(self.t.tdir(t['id']))
        (d / 'outbox.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return t['id'], d

    def test_slow_thread_fails(self):
        tid, d = self.outbox({'op': 'act', 'name': 'slow', 'rid': 'a' * 32})
        def boom(fn): raise RuntimeError("can't start new thread")
        self.t.outbox_drain(tid, slow=boom)
        self.assertFalse(self.t.ACTING.get(tid), '计数还回去')
        ack = [json.loads(x) for x in (d / 'outbox.ack.jsonl').read_text().splitlines()]
        self.assertEqual([a['ok'] for a in ack], [False], '没跑就说没跑'); self.assertEqual(self.ran(), 0)

    def test_acting_counter_is_locked(self):
        """计数的加减拿着锁：并发减完正好归零，不丢。"""
        class Slow(dict):   # 读和写之间让出：没锁就会丢
            def get(s, k, d=None):
                v = dict.get(s, k, d); time.sleep(0.005); return v
        self.t.ACTING = Slow({7: 20}); self.t._outbox_one = lambda *a: None
        ths = [threading.Thread(target=self.t._outbox_bg, args=(7, {})) for _ in range(20)]
        for th in ths: th.start()
        for th in ths: th.join()
        self.assertEqual(dict.get(self.t.ACTING, 7, 0), 0)

    def test_drain_does_not_hold_lock_while_acting(self):
        tid, d = self.outbox({'op': 'act', 'name': 'slow', 'rid': 'a' * 32}, {'op': 'send', 'to': '主控', 'kind': '留言', 'text': 'AFTER', 'rid': 'b' * 32})
        th = threading.Thread(target=lambda: self.t.outbox_drain(tid, budget=2)); th.start()
        for _ in range(100):
            if self.ran(): break
            time.sleep(0.02)
        t0 = time.time()
        with self.t._Lock(str(d / '.outbox.lock')): waited = time.time() - t0
        th.join(); self.t.outbox_drain(tid)
        self.assertLess(waited, 1, '动作在跑的时候锁是放着的')
        self.assertEqual(self.ran(), 1)
        self.assertEqual({json.loads(x)['rid'][0]: json.loads(x)['ok'] for x in (d / 'outbox.ack.jsonl').read_text().splitlines()}, {'a': True, 'b': True})


class LeadSender:
    def lead_sender(self, chat='oc_p'):
        """主负责人成员在自己的任务里说话的发送方（任务的来源是同事的聊天）。"""
        lead = self.t.members.lead_of(self.t._me(), 'proj')['name']
        return self.dl.task_sender(self.tk, self.e.task(member=lead, thing=f'成员-{lead}', owner=False, chat=chat, title='负责人的任务'))


class HandoverTest(LarkBase):
    """第 9 项（5.0 改）：答复那一轮写 handoff，主负责人成员收到主人的原话（一个字不改）和主控的留言；同事会话里答的不带主人身份。"""

    def go(self, key, words):
        self.e.task(status='done')   # 有 proj 这个项目
        self.e.respond = lambda p, env, cmd: '好，转了\n[转交] proj 备注：看下' if '回复了你的' in p else '收到'
        rec, _ = self.ask(key, 'Q-1')
        self.b.dispatch(dict(self.e.ev(words), parent_id=self.posted_id(rec))); self.e.drain(); self.tickd(); self.e.drain()
        m = self.t.members.lead_of(self.t._me(), 'proj')
        return [x for t in self.t.all_tasks() if t.get('member') == m['name'] for x in self.t.inbox_items(t['id'])]

    def test_owner_words_reach_lead(self):
        items = self.go('p2p:oc_p', '交给 proj 去做 WORDS-9')
        words = [x for x in items if x['kind'] == '指令']
        self.assertEqual([(x['text'], x['owner']) for x in words], [('交给 proj 去做 WORDS-9', True)])
        self.assertTrue(self.t.personal(words[0]))
        self.assertEqual([(x['text'], x['who'], x['owner']) for x in items if x['kind'] == '留言'], [('看下', '主控', False)])

    def test_coworker_session_words_reach_lead_without_owner(self):
        items = self.go('p2p:oc_mate', '交给 proj 去做 WORDS-9')
        words = [x for x in items if x['kind'] == '指令']
        self.assertEqual([('WORDS-9' in x['text'], x['owner']) for x in words], [(True, False)])
        self.assertFalse(self.t.personal(words[0]))

    def test_retry_hands_over_once(self):
        orig, n = self.b.deliver, []
        def deliver(*a):
            orig(*a); n.append(1)
            if len(n) == 1: raise RuntimeError('发完出错')
        self.b.deliver = deliver
        items = self.go('p2p:oc_p', '交给 proj WORDS-9'); self.tickd(); self.tickd()
        self.assertGreaterEqual(len(n), 2)
        m = self.t.members.lead_of(self.t._me(), 'proj')
        items = [x for t in self.t.all_tasks() if t.get('member') == m['name'] for x in self.t.inbox_items(t['id'])]
        self.assertEqual(len([x for x in items if x['kind'] == '指令' and 'WORDS-9' in x['text']]), 1, '重试不重复转')


class RouteTest(LeadSender, OriginBase):
    def test_goes_to_owner_private_not_requester(self):
        for group in (False, True):
            with self.subTest(group=group):
                self.setUp()
                t = self.mate(group, status='waiting'); rec, _ = self.put(t)
                d = self.dms(); self.assertEqual(len(d), 1)
                self.assertEqual(d[0][0][d[0][0].index('--user-id') + 1], OWNER)
                for x in (BODY, f"[{self.t.ref(t)} · 授权 · q{rec['q']}]", '同事甲', '办证书', '引用', f"{self.t.ref(t)}.q{rec['q']} "): self.assertIn(x, d[0][1])
                self.assertIn('群' if group else '私聊', d[0][1])
                self.assertEqual(self.st(rec), 'open'); self.posted_id(rec)
                self.assertFalse(self.says('BODY'), '正文不进派活人的会话')
                self.assertEqual(len(self.says('已转给主人')), 1); self.assertEqual(self.says('已转给主人')[0][0], t['origin']['message_id'])
                self.tickd(); self.assertEqual(len(self.says('已转给主人')), 1, '只说一句')

    def test_owner_task_unchanged(self):
        """对照：主人自己派的任务，在哪派的就在哪问。"""
        for chat_type in ('p2p', 'group'):
            with self.subTest(chat_type=chat_type):
                self.setUp()
                t = self.e.task(owner=True, chat='oc_x', chat_type=chat_type); rec, _ = self.put(t)
                self.assertEqual([x[0] for x in self.says('BODY')], [t['origin']['message_id']])
                self.assertFalse(self.dms()); self.assertFalse(self.says('已转给主人'))
                self.assertEqual(self.st(rec), 'open')

    def test_full_text(self):
        t = self.mate(); long = 'HEAD' + '字' * 1500 + '-TAIL'; _, out = self.put(t, long)
        self.assertIn(long, self.dms()[0][1]); self.assertNotIn('没送全', out)
        t = self.mate(); long = 'HEAD' + '字' * 9000 + '-TAIL'; _, out = self.put(t, long)
        self.assertIn('没送全', out, '真有上限就明说')
        self.assertIn('截', self.dms()[-1][1])

    def test_no_reply_needed_also_private(self):
        t = self.mate(); rec, _ = self.put(t, need=False)
        self.assertEqual(len(self.dms()), 1); self.assertFalse(self.says('BODY')); self.assertEqual(self.st(rec), 'sent')
        self.assertIn('同事甲', self.dms()[0][1]); self.assertNotIn('引用', self.dms()[0][1])

    def test_lead_request_about_coworker_task(self):
        """主负责人处理同事任务的回报时找主人：话原样发到主人私聊（它自己任务的来源），不发进同事的会话。"""
        t = self.mate()
        ls = self.lead_sender()
        self.dl.submit(self.tk, ls, '主人', '授权', BODY, extra={'about': t['id']}, trusted=True); self.tickd()
        lt = self.t.load(ls['task'])
        got = self.says('BODY')
        self.assertEqual([m for m, _ in got], [lt['origin']['message_id']], '只发了一条，发在主人私聊')
        self.assertNotIn(t['origin']['message_id'], [m for m, _ in self.say]); self.assertFalse(self.dms())


class UndeliveredTest(OriginBase):
    def test_send_failure_retries_and_tells(self):
        t = self.mate(status='waiting'); orig, self.b.lark = self.b.lark, lambda a, stdin=None, timeout=60: (self.lark(a, stdin) if '+messages-send' not in a else
            (self.e.sent.append(('lark', json.dumps(a), stdin or '')), types.SimpleNamespace(returncode=1, stdout='', stderr='x'))[1])
        rec, _ = self.put(t)
        self.assertEqual(self.st(rec), 'new'); self.assertFalse(self.says('已转给主人'))
        for _ in range(3): self.tickd()
        self.assertEqual(len(self.says('没送到')), 1); self.assertFalse(self.says('BODY'))
        self.assertEqual(len([x for x in self.inbox(t) if '没送到' in x['text'] and x['kind'] == '留言']), 1, '任务也知道')
        self.assertEqual(self.t.load(t['id'])['status'], 'waiting', '留言不叫醒它')
        self.b.lark = orig; self.dl.update(self.tk, rec['id'], send_at=0); self.tickd()
        self.assertEqual(self.st(rec), 'open'); self.assertEqual(len(self.says('已转给主人')), 1)
        keys = {a[a.index('--idempotency-key') + 1] for a, _ in self.dms()}; self.assertEqual(len(keys), 1)

    def test_notice_failure_retries_without_resending_request(self):
        t = self.mate(); self.down = False
        orig = self.b.task_say; self.b.task_say = lambda *a: False
        rec, _ = self.put(t); self.assertEqual(self.st(rec), 'open')
        self.b.task_say = orig; self.tickd()
        self.assertEqual(len(self.says('已转给主人')), 1); self.assertEqual(len(self.dms()), 1)

    def test_owner_has_no_private_chat(self):
        self.b.FEISHU_ON = False
        t = self.mate(); rec, _ = self.put(t)
        self.assertEqual(self.st(rec), 'new'); self.assertFalse(self.dms()); self.assertFalse(self.says('BODY'))
        self.assertEqual(len(self.says('没送到')), 1); self.assertTrue([x for x in self.inbox(t) if '没送到' in x['text']])
        self.b.FEISHU_ON = True; self.dl.update(self.tk, rec['id'], send_at=0); self.tickd()
        self.assertEqual(self.st(rec), 'open'); self.assertEqual(len(self.dms()), 1)

    def test_wecom_task(self):
        self.wecom()
        t = self.mate(wecom=True, status='waiting'); rec, _ = self.put(t); self.tickd()
        m = self.wx('boss'); self.assertEqual(len(m), 1); self.assertTrue(m[0].startswith(f"[{self.t.ref(t)} · 授权 · q{rec['q']}]"))
        for x in (BODY, '同事甲', f"{self.t.ref(t)}.q{rec['q']} 你的答复"): self.assertIn(x, m[0])
        self.assertEqual([x for x in self.wx('mate') if 'BODY' in x], []); self.assertEqual(len([x for x in self.wx('mate') if '已转给主人' in x]), 1)
        self.b.dispatch(dict(self.e.ev('可以 ANS', sender='mate', chat='mate', channel='wecom'), quoted={'content': m[0]})); self.e.drain()
        self.assertEqual(self.st(rec), 'open')
        self.b.dispatch(dict(self.e.ev('可以 ANS', sender='boss', chat='boss', channel='wecom'), quoted={'content': m[0]})); self.e.drain()
        self.assertEqual(self.st(rec), 'answered'); self.assertEqual(len(self.inbox(t)), 1)

    def test_wecom_bounce_retries_then_falls_back(self):
        """网关收下了、平台没发出去：不当成已送，换飞书再送；没飞书就接着重发并说没送到。"""
        for feishu in (True, False):
            with self.subTest(feishu=feishu):
                self.setUp(); self.wecom(feishu)
                t = self.mate(wecom=True, status='waiting'); rec, _ = self.put(t)
                ref = [json.loads(x[2])['ref'] for x in self.e.sent if x[0] == 'wecom' and json.loads(x[2])['chatid'] == 'boss'][0]
                self.b.wecom_sent({'type': 'sent', 'ref': ref, 'ok': False, 'error': '93006'})
                self.assertEqual(self.st(rec), 'new')
                self.tickd()
                self.assertEqual(self.st(rec), 'open')
                self.assertEqual(len(self.dms()), 1 if feishu else 0); self.assertEqual(len(self.wx('boss')), 1 if feishu else 2)
                if not feishu:
                    for _ in range(2):
                        self.b.wecom_sent({'type': 'sent', 'ref': ref, 'ok': False, 'error': '93006'})
                        self.assertEqual(self.st(rec), 'new'); self.dl.update(self.tk, rec['id'], send_at=0); self.tickd()
                    self.assertTrue([x for x in self.wx('mate') if '没送到' in x]); self.assertFalse([x for x in self.wx('mate') if 'BODY' in x])
                self.b.wecom_sent({'type': 'sent', 'ref': 'approve', 'ok': False}); self.b.wecom_sent({'type': 'sent', 'ref': ref, 'ok': True})   # 不认识的、成功的不动


    def test_wecom_bounce_before_recorded(self):
        """平台的失败结果比记账先到，也不丢。"""
        self.wecom(); t = self.mate(wecom=True, status='waiting'); orig = self.b.wecom_send

        def send(cmd):
            orig(cmd)
            if cmd.get('chatid') == 'boss': self.b.wecom_sent({'type': 'sent', 'ref': cmd['ref'], 'ok': False, 'error': 'x'})
            return True
        self.b.wecom_send = send
        rec, _ = self.put(t); self.assertEqual(self.st(rec), 'new')
        self.b.wecom_send = orig; self.tickd(); self.assertEqual(self.st(rec), 'open')
        self.assertFalse([x for x in self.wx('mate') if '已转给主人' in x]); self.tickd()
        self.assertEqual(len([x for x in self.wx('mate') if '已转给主人' in x]), 1)


class BounceTest(RequestBase):
    """必修 1：网关收下了、平台没发出去的任务请求，退回重发，不当成已送。"""

    def setUp(self):
        super().setUp(); self.wecom()

    def test_round6_owner_task_bounced_request_is_resent(self):
        """复现：主人在企微私聊派任务，投递 主人 授权，网关报没发出去，跑 5 拍再投第二条。"""
        t = self.wx_task(); rec = self.send(t, 'REQ-1', '授权', '主人')
        self.bounce(self.sends('REQ-1')[0]['ref'])
        self.assertEqual(self.st(rec), 'new', '退回去待送')
        for _ in range(5): self.tickd()
        self.assertEqual(len(self.sends('REQ-1')), 2); self.assertEqual(self.st(rec), 'open')
        rec2 = self.send(t, 'REQ-2', '授权', '主人'); self.assertEqual(self.st(rec2), 'queued')
        self.say_as(f"{self.t.ref(t)}.q{rec['q']} 可以 ANS", sender='boss', chat='boss', channel='wecom')
        self.assertEqual(self.st(rec), 'answered'); self.tickd()
        self.assertEqual(self.st(rec2), 'open', '后面排着的接着送'); self.assertEqual(len(self.sends('REQ-2')), 1)

    def test_round6_group_requester_and_coworker_action(self):
        for owner, group, kind, to in ((True, True, '授权', '主人'), (True, False, '动作', '派活人'), (True, True, '动作', '派活人'),
                                       (False, False, '动作', '派活人'), (False, True, '动作', '派活人'), (False, False, '问题', '派活人')):
            with self.subTest(owner=owner, group=group, kind=kind):
                self.setUp()
                t = self.wx_task(owner, group); rec = self.send(t, 'REQ-1', kind, to)
                for n in (1, 2):   # 重发的又被退回，还认得
                    ref = self.sends('REQ-1')[-1]['ref']; self.bounce(ref)
                    self.assertEqual(self.st(rec), 'new'); self.tickd()
                    self.assertEqual(len(self.sends('REQ-1')), n + 1); self.assertEqual(self.st(rec), 'open')
                self.bounce(ref, ok=True); self.assertEqual(self.st(rec), 'open', '成功的不动')

    def test_round6_no_reply_needed_and_merged(self):
        t = self.wx_task(); rec = self.send(t, 'NOTE-1', '节点', need=False); self.assertEqual(self.st(rec), 'sent')
        self.bounce(self.sends('NOTE-1')[0]['ref']); self.assertEqual(self.st(rec), 'new')
        self.tickd(); self.assertEqual(self.st(rec), 'sent'); self.assertEqual(len(self.sends('NOTE-1')), 2)
        me = self.dl.task_sender(self.tk, t)
        for x in ('NOTE-2', 'NOTE-3'): self.dl.submit(self.tk, me, '派活人', '节点', x)
        self.tickd(); m = self.sends('NOTE-2'); self.assertIn('NOTE-3', m[0]['content']); self.bounce(m[0]['ref'])
        self.assertEqual({x['status'] for x in self.dl.load(self.tk) if x['full'] in ('NOTE-2', 'NOTE-3')}, {'new'}, '合并的一起退回')

    def test_round6_bounce_before_recorded(self):
        t = self.wx_task(); orig = self.b.wecom_send

        def send(cmd):
            orig(cmd); self.b.wecom_sent({'type': 'sent', 'ref': cmd['ref'], 'ok': False, 'error': 'x'}); return True
        self.b.wecom_send = send
        rec = self.send(t, 'REQ-1'); self.assertEqual(self.st(rec), 'new')
        self.b.wecom_send = orig; self.tickd(); self.assertEqual(self.st(rec), 'open')

    def test_round6_old_ref_and_other_refs(self):
        """升级前发出去的引用没带时间，也认；给主控的投递编号撞上了，不重跑那一轮（后半条是对照）。"""
        t = self.wx_task(); rec = self.send(t, 'REQ-1')
        self.bounce(f"dl{rec['id']}"); self.assertEqual(self.st(rec), 'new')
        rec2 = self.send(t, 'TO-CTRL', '留言', '主控'); self.tickd(); self.assertEqual(self.st(rec2), 'sent')
        n = len(self.turns('TO-CTRL')); self.bounce(f"dl{rec2['id']}"); self.tickd()
        self.assertEqual(self.st(rec2), 'sent'); self.assertEqual(len(self.turns('TO-CTRL')), n)

    def test_round6_answered_is_not_reopened(self):
        """对照：已经回了的，晚到的退回不重开。"""
        t = self.wx_task(); rec = self.send(t, 'REQ-1'); ref = self.sends('REQ-1')[0]['ref']
        self.say_as('好了', sender='boss', chat='boss', channel='wecom'); self.assertEqual(self.st(rec), 'answered')
        self.bounce(ref); self.assertEqual(self.st(rec), 'answered')

    def test_round6_result_races_with_bookkeeping(self):
        """第 4 项：查记录和登记中间，另一边正好记完账，退回也不丢。"""
        t = self.wx_task(); orig_send, orig_load = self.b.wecom_send, self.dl.load
        looked, go, ths = threading.Event(), threading.Event(), []

        def load(tk):
            rs = orig_load(tk)
            if threading.current_thread() in ths: looked.set(); go.wait(1)
            return rs
        self.dl.load = load

        def send(cmd):
            orig_send(cmd)
            th = threading.Thread(target=lambda: self.bounce(cmd['ref'])); ths.append(th); th.start(); looked.wait(3)
            self.b.wecom_send = orig_send; return True
        self.b.wecom_send = send
        rec = self.send(t, 'REQ-1'); go.set(); ths[0].join()
        self.assertEqual(self.st(rec), 'new'); self.tickd(); self.assertEqual(self.st(rec), 'open')


class CloseTest(LeadSender, RequestBase):
    """必修 2：没编号的请求，照提示发 短名#N、主控代转、任务结束，都能关。"""

    def to_ctrl(self, mark): self.assertTrue(self.turns(mark), '交给主控'); self.assertFalse([1 for t in self.t.all_tasks() for x in self.texts(t) if mark in x], '没进任务收件箱')

    def test_round6_follow_closes_then_short_text_goes_to_controller(self):
        t = self.e.task(); rec = self.send(t, 'ACT-去登录')
        self.say_as(f'{self.t.ref(t)} 登录好了'); self.assertEqual(self.st(rec), 'answered')
        self.say_as('别的活现在到哪了 NEXT'); self.to_ctrl('NEXT')
        self.assertEqual(self.texts(t), ['登录好了'])

    def test_round6_follow_still_queued_behind_a_turn(self):
        """短名#N 还排在一轮后面没处理，接着发的短话也不吞；非主人发的，主控那一轮还在跑也一样。"""
        for owner in (True, False):
            with self.subTest(owner=owner):
                self.setUp()
                who = {} if owner else {'sender': MATE, 'chat': 'oc_mate'}
                t = self.e.task(owner=owner, **({} if owner else {'chat': 'oc_mate'})); rec = self.send(t, 'ACT-去登录')
                go, orig = threading.Event(), self.e.respond
                self.e.respond = lambda p, env, cmd: (go.wait(5), '好')[1]
                if owner: self.b.dispatch(self.e.ev('先聊一句很长很长很长很长很长很长很长很长的话 BUSY'))
                self.b.dispatch(self.e.ev(f'{self.t.ref(t)} 登录好了', **who))
                self.b.dispatch(self.e.ev('看下报错 NEXT', **who))
                go.set(); self.e.drain(); self.to_ctrl('NEXT')
                self.assertEqual(self.texts(t), ['登录好了'] if owner else [])
                self.e.respond = orig
                if not owner: self.say_as('好了 SHORT', **who); self.assertEqual(self.st(rec), 'answered', '处理完以后短话照旧能答')

    def test_round6_task_end_closes(self):
        """复现：同事群任务做完后，主人在群里说一句短话。"""
        for how in ('done', 'failed', 'lost', 'cancel'):
            for tick in (False, True) if how == 'cancel' else (True,):   # 取消当场关；别的在下一拍（5 秒，报结束的消息也在拍里发）
                with self.subTest(how=how, tick=tick):
                    self.setUp()
                    t = self.mate(group=True); rec = self.send(t, 'ACT-去登录')
                    if how == 'cancel': self.say_as(f'/task cancel {self.t.ref(t)}')
                    else: self.t.update(t['id'], status=how)
                    if tick: self.tickd(); self.assertEqual(self.st(rec), 'answered')
                    self.say_as('看下今天的报错 NEXT', chat='oc_g', chat_type='group'); self.to_ctrl('NEXT')

    def test_round6_request_sent_after_task_ended(self):
        """最后一轮输出里的 [投递]：任务先结束，请求后发出去。照样发，发完不收短话；照提示发 短名#N 接得上。"""
        t = self.e.task()
        self.t._append(t['id'], 'marks.jsonl', {'to': '派活人', 'kind': '动作', 'text': 'ACT-LAST', 'reply': None})
        self.t.update(t['id'], status='done'); self.tickd()
        self.assertEqual(len(self.says('ACT-LAST')), 1, '照样发')
        self.tickd(); rec = self.dl.load(self.tk)[-1]; self.assertEqual(self.st(rec), 'answered', '发完下一拍就关')
        self.say_as('看下今天的报错 NEXT'); self.to_ctrl('NEXT')
        self.say_as(f'{self.t.ref(t)} 登录好了'); self.assertEqual(self.texts(t), ['登录好了']); self.assertEqual(self.t.load(t['id'])['status'], 'approved')

    def test_round6_numbered_only_by_number(self):
        """对照：带编号的，短名#N 不关，按编号答才关；任务结束了就关（#65：没人等它的答复了，不挂在“要你处理”里）；在等人的任务，没编号的也不关。"""
        t = self.e.task(); rec = self.send(t, 'AUTH-1', '授权', '主人')
        self.say_as(f'{self.t.ref(t)} 先别动'); self.assertEqual(self.st(rec), 'open')
        self.say_as(f"{self.t.ref(t)}.q{rec['q']} 可以"); self.assertEqual(self.st(rec), 'answered')
        t2 = self.e.task(); r3 = self.send(t2, 'AUTH-2', '授权', '主人')
        self.t.update(t2['id'], status='failed'); self.tickd(); self.assertEqual(self.st(r3), 'expired')
        u = self.e.task(); r2 = self.send(u, 'ACT-等人'); self.t.update(u['id'], status='waiting'); self.tickd(); self.assertEqual(self.st(r2), 'open')

    def test_round6_only_this_task(self):
        t, u = self.e.task(), self.e.task(); a, b = self.send(t, 'ACT-A'), self.send(u, 'ACT-B')
        c, _ = self.ask('p2p:oc_p', 'SESSION-REQ')
        self.say_as(f'{self.t.ref(t)} 好了')
        self.assertEqual([self.st(x) for x in (a, b, c)], ['answered', 'open', 'open'])

    def test_round6_write_failure_keeps_open(self):
        t = self.e.task(); rec = self.send(t, 'ACT-A'); orig = self.t.inbox_add

        def boom(*a, **k): raise OSError('盘满了')
        self.t.inbox_add = boom
        self.say_as(f'{self.t.ref(t)} 好了'); self.assertEqual(self.st(rec), 'open', '没写进去就不标')
        with self.assertRaises(OSError): self.b.relay_followups(self.t.load(t['id']), f'[任务指令] {self.t.ref(t)} 好了')
        self.assertEqual(self.st(rec), 'open')
        self.t.inbox_add = orig; self.say_as(f'{self.t.ref(t)} 好了'); self.assertEqual(self.st(rec), 'answered')

    def test_round6_controller_relay_closes(self):
        """主控替人转的、主控处理回报时转的、主负责人投的指令，都算；非主人发的先走主控，主人才能定的不关。"""
        for how in ('chat', 'relay'):
            with self.subTest(how=how):
                self.setUp()
                t = self.mate(status='waiting'); act, auth = self.send(t, 'ACT-A'), self.send(t, 'AUTH-B', '授权')
                cmd = f'[任务指令] {self.t.ref(t)} 登录好了'
                if how == 'chat':
                    self.say_as(f'{self.t.ref(t)} 登录好了 M1', sender=MATE, chat='oc_mate')
                    self.assertEqual((self.st(act), self.st(auth)), ('open', 'open'), '主控没转，不关')
                    self.e.respond = lambda p, env, c: cmd if 'M2' in p else '好'
                    self.say_as(f'{self.t.ref(t)} 登录好了 M2', sender=MATE, chat='oc_mate')
                elif how == 'relay': self.b.relay_followups(self.t.load(t['id']), cmd)
                self.assertEqual((self.st(act), self.st(auth)), ('answered', 'open')); self.assertEqual(len(self.inbox(t)), 1)
                self.say_as(f'{self.t.ref(t)} 可以'); self.assertEqual(self.st(auth), 'answered', '主人自己说的关得掉')

    def test_lead_words_do_not_close_requests(self):
        """5.0：主负责人（成员）往任务里投的话不是人回的：要人做的动作请求照旧开着（人的答复走引用回复或“短名#N 内容”）。"""
        t = self.mate(status='waiting'); act = self.send(t, 'ACT-A')
        self.dl.submit(self.tk, self.lead_sender(), self.t.ref(t), '动作', '登录好了', trusted=True); self.tickd()
        self.assertEqual(self.st(act), 'open')

    def test_round6_cli_note_does_not_close(self):
        """对照：命令行投的留言、命令行叫起来的那一轮转的，不算人回了。"""
        t = self.e.task(); rec = self.send(t, 'ACT-A')
        self.dl.submit(self.tk, self.lead_sender('oc_p'), self.t.ref(t), '留言', '看看', extra={'via': 'cli'})
        self.b.relay_followups(self.t.load(t['id']), f'[任务指令] {self.t.ref(t)} 看看', cli=True)
        self.assertEqual(self.st(rec), 'open')

    def test_round6_controller_request_gets_a_number(self):
        """同类：主控自己投的“派活人 动作”实际发给主人，没编号就没有关它的写法。"""
        self.wecom()
        self.dl.submit(self.tk, self.sender('wx:p2p:boss'), '派活人', '动作', 'ACT-CTRL', extra={'via': 'cli'}); self.tickd()
        rec = self.dl.load(self.tk)[-1]; self.assertTrue(rec.get('q')); self.assertIn(f"{self.dl.qid(rec['from'], rec['q'])} 你的答复", self.sends('ACT-CTRL')[0]['content'])
        self.say_as(f"{self.dl.qid(rec['from'], rec['q'])} 登录好了", sender='boss', chat='boss', channel='wecom'); self.assertEqual(self.st(rec), 'answered')


class OriginGoneTest(RequestBase):
    """第 5 项：主人自己派的飞书任务，来源消息一直回不了，换主人私聊，告诉任务。"""

    def gone(self):
        self.b.reply = lambda ev, text, in_thread=False, key=None: (self.say.append((ev.get('message_id'), text)), False)[1]

    def test_round6_owner_task_falls_back_to_private(self):
        for chat_type, kind, to, need in (('p2p', '授权', '主人', None), ('group', '动作', '派活人', None), ('p2p', '节点', '派活人', False)):
            with self.subTest(kind=kind):
                self.setUp(); self.gone()
                t = self.e.task(chat='oc_x', chat_type=chat_type); rec = self.send(t, 'BODY-1', kind, to, need)
                for _ in range(2): self.assertEqual(self.st(rec), 'new'); self.tickd()
                self.assertEqual(len(self.says('BODY-1')), 3, '先试 3 次'); self.assertFalse(self.dms())
                self.assertEqual(len([x for x in self.inbox(t) if '私聊' in x['text'] and x['kind'] == '留言']), 1, '告诉任务')
                for _ in range(2): self.dl.update(self.tk, rec['id'], **({'send_at': 0} if self.st(rec) == 'new' else {})); self.tickd()
                d = self.dms(); self.assertEqual(len(d), 1); self.assertIn('BODY-1', d[0][1]); self.assertIn(self.t.ref(t), d[0][1])
                self.assertEqual(d[0][0][d[0][0].index('--user-id') + 1], OWNER)
                self.assertEqual(len(self.says('BODY-1')), 3); self.assertFalse(self.says('已转给主人')); self.assertFalse(self.says('没送到'))
                self.assertEqual(self.st(rec), 'sent' if need is False else 'open')
                if need is False: continue
                self.b.dispatch(dict(self.e.ev('可以 ANS'), parent_id=self.posted_id(rec))); self.e.drain()
                self.assertEqual(self.st(rec), 'answered'); self.assertTrue([x for x in self.texts(t) if 'ANS' in x])

    def test_round6_retry_count_unchanged(self):
        """对照：不用回复的一共试 20 次，要回复的一直试。"""
        for need, end in ((False, 'dropped'), (True, 'new')):
            with self.subTest(need=need):
                self.setUp(); self.gone(); self.b.owner_post = lambda *a, **k: ('feishu', False)
                t = self.e.task(); rec = self.send(t, 'BODY-1', '节点', need=need)
                for _ in range(24):
                    if self.st(rec) == 'new': self.dl.update(self.tk, rec['id'], send_at=0)
                    self.tickd()
                self.assertEqual(self.st(rec), end)
                if not need: self.assertEqual(self.dl.find(self.tk, rec['id'])['send_fail'], 20)

    def test_round6_coworker_task_is_not_moved(self):
        """对照：同事派的任务发给派活人的，不搬进主人私聊；没配主人私聊的接着试来源。"""
        self.gone(); t = self.mate(); rec = self.send(t, 'BODY-1')
        u = self.e.task(chat='oc_x'); self.b.FEISHU_ON = False; r2 = self.send(u, 'BODY-2')
        for _ in range(5): self.dl.update(self.tk, rec['id'], send_at=0); self.dl.update(self.tk, r2['id'], send_at=0); self.tickd()
        self.assertFalse(self.dms()); self.assertEqual((self.st(rec), self.st(r2)), ('new', 'new')); self.assertGreater(len(self.says('BODY-2')), 3)


class CoworkerActionTest(RequestBase):
    """第 6 项：同事任务的“动作”，派活人的答复算，按派活人身份送；要主人授权的只认主人。"""

    def test_round6_requester_answers_action(self):
        for how in ('quote', 'short'):
            for group in (False, True):
                with self.subTest(how=how, group=group):
                    self.setUp()
                    t = self.mate(group, status='waiting'); rec = self.send(t, 'ACT-去登录')
                    ev = self.e.ev('好了 ANS', sender=MATE, chat='oc_g' if group else 'oc_mate', chat_type='group' if group else 'p2p')
                    if how == 'quote': ev['parent_id'] = self.posted_id(rec)
                    self.b.dispatch(ev); self.e.drain()
                    self.assertEqual(self.st(rec), 'answered'); box = self.inbox(t)
                    self.assertEqual([('ANS' in x['text'], x['owner'], x['who']) for x in box], [(True, False, '同事甲')])
                    self.assertFalse(self.turns('ANS'), '不经主控'); self.assertEqual(self.t.load(t['id'])['status'], 'approved')
                    self.assertFalse(self.t.load(t['id'])['requester']['owner'])

    def test_round6_owner_kinds_and_others_still_not(self):
        """对照：授权、花钱、方向只认主人；别的同事、另一个渠道里同名的号都不算。"""
        t = self.mate(group=True, status='waiting'); act = self.send(t, 'ACT-1'); auth = self.send(t, 'AUTH-1', '授权')
        g = {'chat': 'oc_g', 'chat_type': 'group'}
        for rec, ev in ((auth, self.e.ev('可以 X', sender=MATE, **g)), (act, self.e.ev('可以 X', sender='ou_other', **g)),
                        (act, self.e.ev('可以 X', sender=MATE, channel='wecom', **g))):
            self.b.dispatch(dict(ev, parent_id=self.posted_id(rec))); self.e.drain(); self.b.answer(ev, rec['id'])
        self.assertEqual((self.st(act), self.st(auth)), ('open', 'open')); self.assertFalse(self.inbox(t))

    def test_round6_hint_matches_who_counts(self):
        t = self.mate(status='waiting'); self.send(t, 'ACT-1'); self.send(t, 'AUTH-1', '授权')
        a, b = self.says('ACT-1')[0][1], self.says('AUTH-1')[0][1]
        self.assertIn(f'{self.t.ref(t)} 你的答复', a); self.assertNotIn('只认', a)
        self.assertIn('只认主人', b); self.assertNotIn(self.b.OWNER_NAME, b)
        u = self.e.task(); self.send(u, 'AUTH-2', '授权'); self.assertNotIn('只认', self.says('AUTH-2')[0][1])


if __name__ == '__main__':
    unittest.main()
