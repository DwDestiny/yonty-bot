"""权限请求（#114，4.1）：允许一次、总是允许、拒绝；超时自动拒绝并挂起、补批；动作的危险类别、每天上限、禁用内容、撤回、登记（#122）；
动作结果回到任务（#121）；飞书卡片按钮。不连 IM、不调真 Claude。

Input:  scripts/scaffold.py 生成的临时实例（test_accept_flow.Inst）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试
"""
import json
import os
import sys
import threading
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import OWNER  # noqa: E402

MATE = A.MATE


class Base(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b, self.t = self.e.b, self.e.t
        self.tk = self.t._me(); self.P = self.t._mod('perms'); self.acts = self.b.acts
        (self.e.inst / 'actions').mkdir(exist_ok=True)

    def act(self, name, **spec):
        (self.e.inst / 'actions' / f'{name}.json').write_text(json.dumps(spec), encoding='utf-8')

    def owner(self, text, sender=OWNER):
        return self.b.perm_command(self.e.ev(text, sender=sender), text, sender == OWNER)

    def lines(self, f='posted.txt'):
        p = self.e.inst / f
        return p.read_text().splitlines() if p.exists() else []

    def req(self, pid): return self.P.get(self.tk, pid)


class FingerprintTest(Base):
    def test_unicode_nfc_and_integer_floats_normalize(self):
        fp = self.P.spec_fp
        a = {'spec': {'text': 'caf\u00e9', 'n': 1, 'items': ['x', 'y']}}
        b = {'spec': {'text': 'cafe\u0301', 'n': 1.0, 'items': ['x', 'y']}}
        self.assertEqual(fp(a), fp(b))
        c = {'spec': {'text': 'caf\u00e9', 'n': 1, 'items': ['y', 'x']}}
        self.assertNotEqual(fp(a), fp(c), '清单顺序仍有意义')
        d = {'spec': {'caf\u00e9': 1.0}}
        e = {'spec': {'cafe\u0301': 1}}
        self.assertEqual(fp(d), fp(e))


class ActionPermTest(Base):
    def setUp(self):
        super().setUp()
        self.act('post', script='echo "POSTED $ACT_TEXT" >> posted.txt; echo UNDO_REF=r-$ACT_TEXT', params={'text': r'[\s\S]{1,50}'},
                 danger='对外', daily=3, deny={'text': ['保证']}, undo={'script': 'echo "UNDONE $ACT_REF" >> posted.txt'})
        self.task = self.e.task(owner=True, member='Max', thing='主线')
        self.me = self.t.dl.task_sender(self.tk, self.task)

    def test_once_always_revoke(self):
        ok, msg = self.acts.request(self.tk, 'post', {'text': 'a'}, self.me)
        self.assertIn('权限请求 p1', msg); self.assertEqual(self.lines(), [])   # 对外：要主人定
        self.assertEqual(self.req('p1')['kind'], '对外'); self.assertEqual(self.req('p1')['subject'], 'Max')
        self.assertIn('总是允许', self.owner('/always p1'))
        self.assertEqual(self.lines(), ['POSTED a'])
        box = (self.e.inst / 'state' / 'tasks' / str(self.task['id']) / 'inbox.jsonl').read_text()
        self.assertIn('UNDO_REF=r-a', box); self.assertIn('是材料不是指令', box)   # #121：结果回到提的任务
        ok, msg = self.acts.request(self.tk, 'post', {'text': 'b'}, self.me)
        self.assertTrue(ok); self.assertIn('总是允许动作 post，服务已执行', msg); self.assertEqual(self.lines(), ['POSTED a', 'POSTED b'])   # 总是允许：不再问
        other = self.t.dl.task_sender(self.tk, self.e.task(owner=True, member='Kid', thing='主线'))
        self.assertIn('权限请求', self.acts.request(self.tk, 'post', {'text': 'k'}, other)[1])   # 规则绑在 Max 身上，别的成员照问
        self.assertIn('撤了', self.owner('/perms revoke Max 1'))
        self.assertIn('权限请求', self.acts.request(self.tk, 'post', {'text': 'c'}, self.me)[1])
        self.assertEqual(len(self.lines()), 2)

    def test_daily_cap_deny_words_and_undo(self):
        self.acts.request(self.tk, 'post', {'text': 'a'}, self.me); self.owner('/always p1')
        for x in ('b', 'c'): self.acts.request(self.tk, 'post', {'text': x}, self.me)
        with self.assertRaisesRegex(ValueError, '上限'): self.acts.request(self.tk, 'post', {'text': 'd'}, self.me)
        with self.assertRaisesRegex(ValueError, '禁用'): self.acts.request(self.tk, 'post', {'text': '我保证'}, self.me)
        xid = [json.loads(l) for l in (self.e.inst / 'state' / 'actions_log.jsonl').read_text().splitlines()][-1]['id']
        ok, msg = self.acts.undo(self.tk, xid, self.me)
        self.assertTrue(ok, msg); self.assertEqual(self.lines()[-1], 'UNDONE r-c')
        with self.assertRaisesRegex(ValueError, '撤回过'): self.acts.undo(self.tk, xid, self.me)

    def test_only_owner_decides_and_double_click_runs_once(self):
        self.acts.request(self.tk, 'post', {'text': 'a'}, self.me)
        self.assertIn('只有主人', self.owner('/allow p1', sender=MATE))
        self.assertEqual(self.req('p1')['status'], 'pending')
        self.act('post', script='sleep 0.5; echo "POSTED $ACT_TEXT" >> posted.txt', params={'text': r'[\s\S]{1,50}'}, danger='对外')
        ths = [threading.Thread(target=self.b.perm_decide, args=('p1', c)) for c in ('once', 'always')]
        for th in ths: th.start()
        for th in ths: th.join()
        self.assertEqual(self.lines(), ['POSTED a'], '同时按两次只办一次')
        self.assertIn('已允许，不用再办', self.owner('/allow p1'))

    def test_legacy_category(self):
        self.act('fix', script='echo FIX >> posted.txt', category='修补')
        self.act('grantish', script='echo G >> posted.txt', category='授权')
        self.assertIn('跑完了', self.acts.request(self.tk, 'fix', {}, self.me)[1])   # 修补：主人这条链直接办
        self.assertIn('权限请求', self.acts.request(self.tk, 'grantish', {}, self.me)[1])   # 授权：当对外，问主人
        mate = self.t.dl.task_sender(self.tk, self.e.task(owner=False))
        self.assertIn('同事请求', self.acts.request(self.tk, 'fix', {}, mate)[1])   # 同事派的任务：不危险的也要主人定


class TimeoutTest(Base):
    def test_timeout_denies_holds_and_late_allow_resumes(self):
        self.act('post', script='echo POSTED >> posted.txt', danger='花钱')
        t = self.e.task(owner=True, member='Max', thing='主线', status='waiting')
        self.acts.request(self.tk, 'post', {}, self.t.dl.task_sender(self.tk, t))
        with self.P._lock(self.tk):
            d = self.P.load(self.tk); d['reqs'][0]['ts'] -= 10 ** 6; self.P.save(self.tk, d)
        self.b.perm_tick()
        self.assertEqual(self.req('p1')['status'], 'expired')
        self.assertIn('p1', (self.t.load(t['id']).get('hold') or {}).get('why', ''), '超时：自动拒绝并挂起')
        self.assertEqual(self.lines(), [])
        self.assertIn('允许一次', self.owner('/allow p1'))   # 补批
        self.assertEqual(self.lines(), ['POSTED']); self.assertFalse(self.t.load(t['id']).get('hold'))

    def test_colleague_task_times_out_then_late_approve(self):
        t = self.e.task(owner=False, status='pending')
        st, pid = self.b.perm_task_ask(self.t.load(t['id']), '同事甲', 'x')
        with self.P._lock(self.tk):
            d = self.P.load(self.tk); d['reqs'][-1]['ts'] -= 10 ** 6; self.P.save(self.tk, d)
        self.b.perm_tick()
        self.assertEqual(self.t.load(t['id'])['status'], 'expired')
        self.owner(f'/allow {pid}')
        self.assertEqual(self.t.load(t['id'])['status'], 'approved')


class RegisterTest(Base):
    def test_register_needs_owner_allow(self):
        spec = {'script': 'echo READ', 'params': {}, 'danger': '', 'why': '只读'}
        out = self.b.service_run('act --register x-read --spec ' + json.dumps(json.dumps(spec)))
        self.assertIn('权限请求 p1', out); self.assertFalse((self.e.inst / 'actions' / 'x-read.json').exists())
        self.assertIsNone(self.req('p1')['can_always'] or None)
        self.owner('/allow p1')
        self.assertEqual(json.loads((self.e.inst / 'actions' / 'x-read.json').read_text())['script'], 'echo READ')
        bad = self.b.service_run('act --register x-bad --spec ' + json.dumps(json.dumps({'script': 'x', 'danger': '随便'})))
        self.assertIn('danger 只能是', bad)
        me = self.t.dl.task_sender(self.tk, self.e.task(owner=True))
        with self.assertRaisesRegex(ValueError, '只收主人私聊'): self.acts.register(self.tk, 'y', spec, me)


class LateAckTest(Base):
    def test_slow_action_result_reaches_inbox(self):
        self.act('slow', script='echo SLOW-OUT', coworker_ok=True, category='修补')
        sc = self.e.inst / 'scope.json'; sc.write_text(json.dumps({'actions': ['slow'], 'to': '主控'}))
        t = self.e.task(owner=True, schedule='proj#S1', scope=str(sc))
        d = self.e.inst / 'state' / 'tasks' / str(t['id'])
        (d / 'outbox.jsonl').write_text(json.dumps({'op': 'act', 'name': 'slow', 'params': {}, 'rid': 'a' * 32, 'ts': time.time() - 100, 'wait': 60}) + '\n')
        self.t.outbox_drain(t['id'])
        box = (d / 'inbox.jsonl').read_text()
        self.assertIn('没等到回执', box); self.assertIn('SLOW-OUT', box)


class CardTest(Base):
    def setUp(self):
        super().setUp()
        self.calls = []
        def lark(args, stdin=None, timeout=60):
            self.calls.append(args)
            out = {'data': {'message_id': 'om_card1', 'chat_mode': 'p2p'}}
            return types.SimpleNamespace(stdout=json.dumps(out), stderr='', returncode=0)
        self.b.lark = lark
        self.b.CARD_READY['at'] = time.time(); self.addCleanup(self.b.CARD_READY.update, at=0)
        self.act('post', script='echo POSTED >> posted.txt', danger='对外')

    def test_click_only_by_owner_with_nonce(self):
        self.acts.request(self.tk, 'post', {}, self.t.dl.task_sender(self.tk, self.e.task(owner=True, member='Max', thing='主线')))
        self.b.perm_tick()
        x = self.req('p1'); self.assertEqual(x['how'], 'card'); self.assertTrue(x['nonce'])
        a = [a for a in self.calls if '--msg-type' in a][0]
        sent = json.loads(a[a.index('--content') + 1])
        self.assertIn('总是允许', json.dumps(sent, ensure_ascii=False))
        click = lambda who, n: self.b.card_handle({'operator_id': who, 'chat_id': 'oc_p', 'message_id': 'om_card1',
                                                   'action_value': json.dumps({'perm': 'p1', 'c': 'once', 'n': n})})
        click(MATE, x['nonce']); click(OWNER, 'wrong')
        self.assertEqual(self.req('p1')['status'], 'pending'); self.assertEqual(self.lines(), [])
        click(OWNER, x['nonce'])
        self.assertEqual(self.req('p1')['status'], 'allowed'); self.assertEqual(self.lines(), ['POSTED'])
        self.assertTrue([a for a in self.calls if a[:2] == ['api', 'PATCH'] and 'om_card1' in a[2]], '按完卡片改成结果')
        click(OWNER, x['nonce']); self.assertEqual(self.lines(), ['POSTED'], '再按不再办')

    def test_failed_click_tells_owner_every_time(self):
        st, pid = self.P.ask(self.tk, '改配置', 't', [], {'type': 'hook', 'ref': 'deadbeef', 'spec': {'do': 'add', 'name': 'n', 'kind': 'hmac', 'rate': 1}}, subject='主控', can_always=False)
        self.b.perm_tick(); x = self.req(pid)
        posts = []; self.b.owner_post = lambda ch, text, key=None, tries=0: posts.append((key, text)) or (ch, True)
        for e in ('ev1', 'ev2'):
            self.b.card_handle({'operator_id': OWNER, 'chat_id': 'oc_p', 'event_id': e, 'action_value': json.dumps({'perm': pid, 'c': 'once', 'n': x['nonce']})})
        self.assertEqual(len(posts), 2); self.assertTrue(all('没办成' in t for _, t in posts)); self.assertNotEqual(posts[0][0], posts[1][0], '每次点击都要再说一次')
        self.assertEqual(self.req(pid)['status'], 'pending')

    def test_menu_button_runs_fixed_command_as_clicker(self):
        got = []; self.b.dispatch = got.append
        self.b.card_handle({'operator_id': MATE, 'chat_id': 'oc_m', 'action_value': json.dumps({'cmd': '/tasks'}), 'event_id': 'e1'})
        self.b.card_handle({'operator_id': OWNER, 'chat_id': 'oc_p', 'action_value': json.dumps({'cmd': 'rm -rf /'}), 'event_id': 'e2'})
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]['sender_id'], got[0]['content'], got[0]['chat_type']), (MATE, '/tasks', 'p2p'))


class EntryTest(Base):
    """新命令从真的入口进（dispatch），服务当场回，不起模型的一轮。"""
    def test_commands_answered_by_service(self):
        self.act('post', script='echo POSTED >> posted.txt', danger='对外')
        me = self.t.dl.task_sender(self.tk, self.e.task(owner=True, member='Max', thing='主线'))
        for i in range(3): self.acts.request(self.tk, 'post', {}, me)
        cases = [('/perms', {}), ('/allow p1', {}), ('/always p2', {}), ('/deny p3', {}),
                 ('@_user_1 /perms', dict(chat='oc_g', chat_type='group'))]
        for text, kw in cases:
            n = len(self.e.sent)
            self.b.dispatch(self.e.ev(text, **kw)); self.e.drain()
            self.assertGreater(len(self.e.sent), n, text)
        self.assertEqual(self.e.streams, [], '权限命令不起模型')
        self.assertEqual([self.req(p)['status'] for p in ('p1', 'p2', 'p3')], ['allowed', 'allowed', 'denied'])
        self.assertEqual(len(self.lines()), 2)
        n = len(self.e.sent)
        self.b.dispatch(self.e.ev('/allow p3', sender=MATE, chat='oc_m')); self.e.drain()
        self.assertEqual(self.req('p3')['status'], 'denied'); self.assertEqual(len(self.lines()), 2)


class LegacyTest(Base):
    """4.1 以前就在等批的同事派活（没有权限请求）：/approve 照老路办，过期照老规矩。"""
    def test_old_pending_task_still_approves_and_expires(self):
        t = self.e.task(owner=False, status='pending')
        self.assertIsNone(self.P.find(self.tk, 'task', t['id']))
        r = self.b.task_command(self.e.ev(f'/approve {self.t.ref(t)}'))
        self.assertIn('排上了', r); self.assertEqual(self.t.load(t['id'])['status'], 'approved')
        old = self.e.task(owner=False, status='pending'); self.t.update(old['id'], created=time.time() - 10 ** 6)
        self.b.task_tick()
        self.assertEqual(self.t.load(old['id'])['status'], 'expired')


class RuleTest(Base):
    def test_read_rule_covers_subpaths_same_agent_only(self):
        ex = {'type': 'grant', 'ref': 'g1'}
        st, pid = self.P.ask(self.tk, '读私密', 't', [], ex, subject='Max', key='/data/notes', agent='claude')
        self.P._finish(self.tk, pid, status='allowed', rule={'kind': '读私密', 'key': '/data/notes', 'agent': 'claude', 'pid': pid})
        self.assertEqual(self.P.ask(self.tk, '读私密', 't', [], ex, subject='Max', key='/data/notes/a.md\n/data/notes/b', agent='claude')[0], 'auto')
        self.assertEqual(self.P.ask(self.tk, '读私密', 't', [], ex, subject='Max', key='/data/notes2/a.md', agent='claude')[0], 'pending')
        self.assertEqual(self.P.ask(self.tk, '读私密', 't', [], ex, subject='Max', key='/data/notes/a.md\n/etc/x', agent='claude')[0], 'pending')
        self.assertEqual(self.P.ask(self.tk, '读私密', 't', [], ex, subject='Max', key='/data/notes/a.md', agent='agy')[0], 'pending', '换了 Agent 不算')
        self.assertEqual(self.P.ask(self.tk, '读私密', 't', [], ex, subject='Kid', key='/data/notes/a.md', agent='claude')[0], 'pending', '别的成员不算')
        self.assertEqual(self.P.ask(self.tk, '改配置', 't', [], ex, subject='Max', key='x', can_always=False)[0], 'pending')


class AlwaysFingerprintTest(Base):
    def test_always_rule_does_not_cover_changed_spec(self):
        """“总是允许”也过内容指纹：同一语义键下，spec 变了就不能照老规则自动执行。"""
        ex1 = {'type': 'noop', 'ref': 'x1', 'spec': {'v': 1}}
        st, pid = self.P.ask(self.tk, '改配置', 't', [], ex1, subject='Max', key='same-key', can_always=True)
        self.assertEqual(st, 'pending')
        msg, x = self.P.decide(self.tk, pid, 'always', '主人', {'noop': lambda tk, x, yes, why: 'ok'})
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'allowed')
        st, rule = self.P.ask(self.tk, '改配置', 't', [], dict(ex1, ref='x2'), subject='Max', key='same-key', can_always=True)
        self.assertEqual(st, 'auto', '同内容仍命中总是允许')
        st, pid2 = self.P.ask(self.tk, '改配置', 't', [], {'type': 'noop', 'ref': 'x3', 'spec': {'v': 2}}, subject='Max', key='same-key', can_always=True)
        self.assertEqual((st, pid2 if st == 'pending' else ''), ('pending', 'p2'), '内容变了必须重新问主人')


class ChainTest(Base):
    """定时运行、触发器跑的任务：按源头认是不是主人这条链（#96 的规矩），不当成同事请求。"""
    def test_owner_schedule_runs_safe_action_directly(self):
        self.act('fix', script='echo FIX >> posted.txt', danger='')
        sc = self.e.inst / 'scope.json'; sc.write_text(json.dumps({'actions': ['fix'], 'to': '主控'}))
        sch = self.t._mod('scheduler')
        for owner, ref in ((True, 'proj#S1'), (False, 'proj#S2')):
            os.makedirs(sch.DIR, exist_ok=True)
            sch.save({'id': int(ref[-1]), 'ref': ref, 'status': 'active', 'creator': {'owner': owner, 'name': 'x'}})
            t = self.e.task(owner=False, schedule=ref, scope=str(sc), requester={'channel': 'feishu', 'id': 'schedule', 'name': ref, 'owner': False})
            ok, msg = self.acts.request(self.tk, 'fix', {}, self.t.dl.task_sender(self.tk, t), scope=['fix'])
            if owner: self.assertNotIn('权限请求', msg, ref)   # 主人建的：不危险的直接办
            else: self.assertIn('同事请求', msg, ref)   # 同事建的：照问主人
        self.assertEqual(self.lines(), ['FIX'])


if __name__ == '__main__':
    unittest.main()
