"""闸门超时叫上级、重测试排队、管理标记、上游没成的提醒、飞书任务同步。

Input:  app/gate.py、app/feishu_tasks.py；test_accept_flow 的临时实例（假 Claude、假 lark）
Output: unittest 结果
Pos:    app/gate.py、tasks.run_verify、bridge.apply_ctl / stuck_step / wait_watch / blocked_watch、feishu_tasks 的行为测试
"""
from unittest import mock
import importlib.util
import json
import os
import signal
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_accept_flow as A  # noqa: E402
import legacy_marks  # noqa: E402

APP = Path(__file__).resolve().parents[1] / 'app'


def mod(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


gate = mod('gate')


class GateRunTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = d.name; self.log = self.d + '/g.log'

    def go(self, cmd, soft=60, ctl=lambda: None, ask=lambda *a: None, **kw):
        mark = kw.pop('mark', f'x{os.getpid()}-{time.time()}')
        self.addCleanup(self.kill_family, mark)
        return gate.run(cmd, [], self.d, dict(os.environ), self.log, mark, soft, ask, ctl, poll_s=0.1, **kw)

    @staticmethod
    def kill_family(mark):
        for pid in gate.family(mark):
            try: os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError): pass

    def test_output_is_clean_and_complete(self):
        r = self.go('echo out; echo err >&2; cd / && pwd')
        self.assertEqual((r['kind'], Path(self.log).read_text()), ('ok', 'out\nerr\n/\n'))   # 记时不混进输出
        self.assertEqual([c for c, _ in gate.segments(self.log + '.trace')], ['echo out', 'echo err', 'cd /', 'pwd'])

    def test_fail_lists_names(self):
        r = self.go("printf 'FAIL: test_a (m.T)\\nFAILED tests/x.py::test_b - boom\\n--- FAIL: TestC (0.1s)\\n'; exit 3")
        self.assertEqual((r['kind'], r['code']), ('fail', 3))
        self.assertEqual(gate.failed_names(self.log), ['test_a (m.T)', 'tests/x.py::test_b', 'TestC'])

    def test_overdue_asks_then_waits_for_order(self):
        asks, orders = [], []
        def ask(level, secs, seg): asks.append((level, seg[0])); orders.append({'act': '继续等', 'min': 5})
        r = self.go('sleep 1.2; echo fin', soft=0.3, ask=ask, ctl=lambda: orders.pop() if orders else None)
        self.assertEqual((r['kind'], asks), ('ok', [(1, 'sleep 1.2')]))   # 到点没停，让继续等就跑完了

    def test_escalates_then_stops_when_nobody_answers(self):
        asks = []
        r = self.go('sleep 60', soft=0.2, ask=lambda l, *a: asks.append(l), ask_s=0.3, hard_s=0.9)
        self.assertEqual((r['kind'], asks), ('infra', [1, 2])); self.assertIn('没人处置', r['why'])

    def test_rerun_and_fail_orders_kill_the_whole_tree(self):
        mark = f'tree{os.getpid()}'
        orders = []
        threading.Timer(0.6, lambda: orders.append({'act': '重跑', 'who': '经理', 'why': '卡了'})).start()
        r = self.go('setsid sleep 300 & (nohup sleep 301 &) ; sleep 302', mark=mark, ctl=lambda: orders.pop() if orders else None)
        self.assertEqual(r['kind'], 'rerun'); self.assertEqual(gate.family(mark), [])   # 另起会话的也收掉
        r = self.go('sleep 300', ctl=lambda: {'act': '按失败收', 'who': '经理', 'why': '环境坏了'})
        self.assertEqual(r['kind'], 'infra'); self.assertIn('环境坏了', r['why'])

    def test_heavy_by_history_then_by_shape(self):
        h = self.d + '/h.json'
        self.assertTrue(gate.is_heavy(h, 'k', 'python3 -m unittest discover tests'))
        self.assertFalse(gate.is_heavy(h, 'k', 'pytest tests/test_a.py'))
        gate.remember(h, 'k', 10, lambda p, o: Path(p).write_text(json.dumps(o)))
        self.assertFalse(gate.is_heavy(h, 'k', 'npm test'))
        gate.remember(h, 'k', 400, lambda p, o: Path(p).write_text(json.dumps(o)))
        self.assertTrue(gate.is_heavy(h, 'k', './quick.sh'))

    def test_lock_is_exclusive_and_works_with_flock_cli(self):
        p = self.d + '/heavy.lock'
        a = gate.lock(p); self.assertIsNone(gate.lock(p))
        self.assertNotEqual(os.system(f'flock -n {p} true'), 0)
        a.close(); b = gate.lock(p); self.assertTrue(b); b.close()

    def test_mask(self):
        self.assertNotIn('abc123', gate.mask('curl -H "Authorization: Bearer abc123" x'))
        self.assertNotIn('s3cr3t', gate.mask('API_TOKEN=s3cr3t run'))


class Base(unittest.TestCase):
    LEGACY = False   # True：这个类测的是 3.19 以前登记的老方案，见 test_team.legacy

    def setUp(self):
        self.e = A.Inst(self); self.t, self.b = self.e.t, self.e.b
        self.e.open_gate()   # 5.0：闸门按项目开，默认不设
        if self.LEGACY:
            import test_team; test_team.legacy(self.b, self)

    def run_task(self, **kw):
        kw = dict({'status': 'running', 'launched': time.time(), 'v2': True}, **kw)
        t = self.e.task(**kw)
        return self.t.update(t['id'], _touch=False, worktree=str(self.e.repo), **{k: kw[k] for k in ('waiting_since', 'plan') if k in kw})

    def ctl(self, text, t, idem='i'):
        """主控在聊天里替人交的管任务命令（处置、改验证、取消任务、改依赖、挂起），走 relay_followups 的 apply_ctl。返回剩下的话（含没办成的说明）。"""
        return self.b.relay_followups(t, text, '经理', idem=idem)

    def lead(self, text, *mine):
        """项目主负责人（成员）在自己的对话轮里交的命令（instruct 这些），经 task_cmd 当场办，跟真任务进程交命令走同一个入口。返回回执列表。
        mine：这些任务是它派出去的（挂在它名下），它才能给它们下指令；不在它名下的任务它指挥不了。"""
        import test_team
        name = self.t.members.lead_of(self.t._me(), 'proj')['name']
        for x in mine: self.t.update(x['id'], _touch=False, member=name)
        test_team.Base.wake_lead(self)
        return self.e.as_lead(text)[1]

    def kinds(self, t): return [e['kind'] for e in self.t.events(t['id'])]


class VerifyTest(Base):
    def test_verdict_kinds(self):
        t = self.run_task(verify='echo FAIL: test_x; exit 1')
        v = self.t.run_verify(t)
        self.assertEqual((v[0], v.kind, v.names), (False, 'fail', ('test_x',))); self.assertIn('失败的测试：test_x', v[1])
        x = self.t.load(t['id']); self.assertIsNone(x['gate']); self.assertTrue(os.path.exists(x['verify_log']))

    def test_overdue_event_and_orders_through_marks(self):
        self.t.T['verify_timeout_min'] = 0.3 / 60
        t = self.run_task(verify='sleep 60')
        out = []
        th = threading.Thread(target=lambda: out.append(self.t.run_verify(t))); th.start()
        end = time.time() + 20
        while time.time() < end and 'overdue' not in self.kinds(t): time.sleep(0.1)   # gate.asked 先落盘、事件后落盘；等事件本身，机器忙时不抢跑
        self.assertIn('overdue', self.kinds(t)); self.assertIn('超时等处置', self.t.gate_text(self.t.load(t['id'])))
        self.ctl(f"[改验证] {self.t.ref(t)} test -d .git\n理由：原命令卡死", t)
        th.join(20)
        self.assertEqual(out[0][0], True)                                             # 换了命令自动重跑
        x = self.t.load(t['id']); self.assertEqual((x['verify'], x['verify_was']), ('test -d .git', 'sleep 60'))

    def test_queues_behind_other_heavy_gate(self):
        t = self.run_task(verify='true # npm test')
        held = self.t.gate.lock(self.t.HEAVY_LOCK); out = []
        th = threading.Thread(target=lambda: out.append(self.t.run_verify(t))); th.start(); end = time.time() + 20
        while time.time() < end and '排队' not in self.t.gate_text(self.t.load(t['id'])): time.sleep(0.1)   # 负载高时 0.8 秒还没排上
        self.assertIn('排队', self.t.gate_text(self.t.load(t['id']))); self.assertFalse(out)
        held.close(); th.join(10); self.assertTrue(out[0][0])

    def test_stuck_calls_boss_before_stopping(self):
        stopped = []; self.t.stop = lambda t: stopped.append(t['id']); self.t.alive = lambda t: True
        t = self.run_task(launched=time.time() - 9000, last_tool_at=time.time() - 8000)
        now = time.time()
        self.b.stuck_step(self.t.load(t['id']), now)
        self.assertEqual((self.kinds(t)[-1], stopped, self.t.load(t['id'])['status']), ('overdue', [], 'running'))
        self.b.stuck_step(self.t.load(t['id']), now + 16 * 60); self.assertEqual(self.kinds(t)[-1], 'overdue2')
        self.ctl(f"[处置] {self.t.ref(t)} 继续等 30", t)
        self.b.stuck_step(self.t.load(t['id']), time.time() + 60); self.assertEqual(self.kinds(t).count('overdue'), 1)
        self.b.stuck_step(self.t.load(t['id']), time.time() + 1900); self.assertEqual(self.kinds(t).count('overdue'), 2)
        self.ctl(f"[处置] {self.t.ref(t)} 重跑 卡在安装", t, 'i2')
        x = self.t.load(t['id']); self.assertEqual((x['status'], stopped), ('approved', [t['id']]))
        self.assertIn('卡在安装', self.t.inbox_items(t['id'])[-1]['text'])

    def test_stuck_nobody_answers(self):
        self.t.stop = lambda t: None
        t = self.run_task(launched=time.time() - 9000, last_tool_at=time.time() - 8000, stuck={'asked': time.time() - 7300, 'level2': True})
        self.b.stuck_step(self.t.load(t['id']), time.time()); self.assertEqual(self.t.load(t['id'])['status'], 'failed')


class RelayTest(Base):
    """从叫上级到处置生效，走真的 task_tick 和主控会话。"""
    def test_overdue_reaches_the_controller_and_its_mark_takes_effect(self):
        """主人自己派的任务（没有成员）验证超时：叫的是主控，主控这一轮交的处置命令生效。"""
        self.t.alive = lambda t: True
        self.t.T['verify_timeout_min'] = 0.3 / 60
        t = self.run_task(verify='sleep 60', last_tool_at=time.time())
        self.e.respond = lambda prompt, env, cmd: f"查了，卡死\n[处置] {self.t.ref(t)} 按失败收 卡死" if env.get('FCB_SESSION_KEY') == 'p2p:oc_p' else '[不回]'
        out = []
        th = threading.Thread(target=lambda: out.append(self.t.run_verify(self.t.load(t['id'])))); th.start()
        end = time.time() + 20
        while time.time() < end and 'overdue' not in self.kinds(t): time.sleep(0.1)   # 先写等处置的标记、后写事件：等事件，机器忙时不抢跑
        self.e.tick(); th.join(20)
        s = self.e.streams[0]
        self.assertEqual(s['env'].get('FCB_SESSION_KEY'), 'p2p:oc_p')
        self.assertIn(f"tasks.py task --do 处置 --task {self.t.ref(t)} --arg \"继续等", s['prompt']); self.assertIn('sleep 60', s['prompt'])
        self.assertEqual(out[0].kind, 'infra'); self.assertIn('卡死', out[0][1])
        log = self.t.load(t['id'])['verify_log']; self.assertNotIn(str(self.t.STORE), log); self.assertTrue(os.path.exists(log))   # state 里会话读不到

    def test_stuck_escalates_through_ticks(self):
        stopped = []; self.t.stop = lambda t: stopped.append(t['id']); self.t.alive = lambda t: True
        self.b.STUCK_S = 60
        self.e.respond = lambda prompt, env, cmd: '再看看'
        t = self.run_task(launched=time.time() - 9000, last_tool_at=time.time() - 8000)
        for _ in range(3): self.e.tick()
        self.assertEqual(self.kinds(t), ['overdue']); self.assertTrue(self.t.overdue_open(self.t.load(t['id'])))
        self.assertEqual([s['env'].get('FCB_SESSION_KEY') for s in self.e.streams], ['p2p:oc_p'])   # 主人自己派的任务没有成员：叫的是主控，不是别的会话
        self.t.update(t['id'], stuck={'asked': time.time() - 1000}); self.e.tick(); self.e.tick()
        self.assertEqual(self.kinds(t), ['overdue', 'overdue2']); self.assertEqual(self.e.streams[-1]['env'].get('FCB_SESSION_KEY'), 'p2p:oc_p')
        self.t.update(t['id'], stuck={'asked': time.time() - 7300, 'level2': True}); self.e.tick()
        self.assertEqual((self.kinds(t)[-1], stopped), ('failed', [t['id']]))

    def test_watch_turn_orders(self):
        def go(act):
            t = self.run_task(); killed, st, over = [], types.SimpleNamespace(trouble=''), threading.Event()
            class P:
                def terminate(s): killed.append(1); over.set()
            wait = over.wait; over.wait = lambda s: wait(0.05)
            th = threading.Thread(target=self.t.watch_turn, args=(t['id'], P(), st, 0.1, over)); th.start()
            end = time.time() + 10
            while time.time() < end and 'overdue' not in self.kinds(t): time.sleep(0.02)   # 先写 turn_over 再写事件，等事件
            self.assertIn('overdue', self.kinds(t)); self.ctl(f"[处置] {self.t.ref(t)} {act}", t, act)
            if act.startswith('继续等'): time.sleep(0.5); over.set()
            th.join(10)
            return self.t.load(t['id']), killed, st.trouble
        t, killed, tr = go('重跑 卡了'); self.assertEqual((t['status'], len(killed)), ('running', 1)); self.assertIn('换人', tr)
        t, killed, tr = go('按失败收 不做了'); self.assertEqual((t['status'], len(killed), tr), ('failed', 1, ''))
        t, killed, tr = go('继续等 30'); self.assertEqual((t['status'], killed, tr), ('running', [], '')); self.assertIsNone(t['turn_over'])


class MarksTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行
    def test_cancel_once_and_tells_requester(self):
        said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        t = self.run_task(status='approved')
        self.ctl(f"[取消任务] {self.t.ref(t)} 方案换了", t)
        self.assertEqual(self.t.load(t['id'])['status'], 'cancelled'); self.assertIn('方案换了', said[0])
        self.ctl(f"[取消任务] {self.t.ref(t)} 方案换了", t); self.assertEqual(len(said), 1)

    def test_verify_change_rules(self):
        t = self.run_task(status='approved', verify='npm test'); n = self.t.ref(t)
        for bad in (f"[改验证] {n} npm run a", f"[改验证] {n} true\n理由：省事", f"[改验证] {n} exit 0\n理由：省事"):
            out = self.ctl(bad, t, bad); self.assertEqual(self.t.load(t['id'])['verify'], 'npm test')
            self.assertIn(self.t.ref(t), out, bad)                                                # 没办成的当场回错给交命令的那一轮，不再绕任务的收件箱
        self.ctl(f"[改验证] {n} npm run a\n理由：全量归 CI", t, 'ok'); self.assertEqual(self.t.load(t['id'])['verify'], 'npm run a')

    def test_plan_changes_go_to_owner_dm_by_service(self):
        said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        kw = dict(plan='P', thing='主线', last_tool_at=time.time()); t = self.run_task(title='甲', **kw); u = self.run_task(title='乙', **kw)
        self.run_task(title='同事的', requester={'channel': 'feishu', 'id': A.MATE, 'name': '同事', 'owner': False}, **kw)
        self.run_task(title='群里的', chat_type='group', **kw)
        for x in (t, u): self.t.update(x['id'], origin=dict(x['origin'], message_id='om_1'))
        now = time.time(); self.b.plan_sync(now); self.b.plan_sync(now + 30)
        self.assertEqual(len(said), 1); self.assertIn('开工：甲', said[0]); self.assertIn('开工：乙', said[0])   # 合成一条，不重发
        self.t.event(t['id'], 'progress', '改完了'); self.t.update(t['id'], _force=True, status='done')
        self.b.plan_sync(now + 60)
        self.assertIn('进展：改完了', said[1]); self.assertIn('（P 1/', said[1]); self.assertEqual(self.e.streams, [])

    def test_no_duplicate_when_in_feishu_task(self):
        said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        self.b.FT = types.SimpleNamespace(covers=lambda: True); self.addCleanup(setattr, self.b, 'FT', None)
        self.t.alive = lambda t: True
        t = self.run_task(title='甲', plan='P', thing='主线', last_tool_at=time.time()); u = self.run_task(title='乙', last_tool_at=time.time() - 60)
        for x in (t, u): self.t.event(x['id'], 'start', ''); self.t.event(x['id'], 'progress', '改完了')
        self.b.task_tick(); self.assertEqual(said, [])
        self.b.FT.covers = lambda: False                                       # 同步坏了照旧发
        self.t.event(u['id'], 'progress', '又改完了'); self.b.task_tick(); self.assertTrue(any('又改完了' in x for x in said), said)

    def test_board_rows_sync_only_changes_and_resume(self):
        calls, store = [], {}
        def lark(a, stdin=None, timeout=60):
            calls.append(a[1]); d = {}
            if a[1] == '+record-list': d = {'record_id_list': list(store), 'data': [[r['任务ID']] for r in store.values()], 'has_more': False}
            elif a[1] == '+record-batch-create':
                ids = []
                for r in json.loads(a[-1])['create_records']: ids.append(f'rec{len(store)}'); store[ids[-1]] = r
                d = {'record_id_list': ids}
            else:
                for k, r in json.loads(a[-1])['update_records'].items(): store[k] = r
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': d}), stderr='')
        b, B = self.b, self.b._mod('feishu_tasks').Board
        t = self.run_task(title='甲', cost=2.5); i = t['id']
        def tick(): b.BOARD.next = 0; b.BOARD.tick(b.board_rows)
        b.BOARD = B(lark, 'x', 'y', b.log); b.BOARD.cache = {}; tick(); tick()
        self.assertEqual(calls, ['+record-list', '+record-batch-create'])                 # 没变不写
        self.t.event(i, 'done', '好'); self.t.update(i, _force=True, status='done'); tick()
        self.assertEqual(calls[2:], ['+record-batch-update'])
        row = list(store.values())[0]; self.assertEqual((row['状态'], row['花费（美元当量）']), (['完成'], 2.5)); self.assertTrue(row['完成日'])
        b.BOARD = B(lark, 'x', 'y', b.log); b.BOARD.cache = {}; tick()                     # 重启后认得原来的行
        self.assertEqual(len(store), 1)

    def test_retro_facts_and_report(self):
        R = self.b.retro
        t = {'id': 7, 'num': 7, 'project': 'p', 'status': 'done', 'role': '开发', 'model': 'sonnet', 'effort': 'high', 'cost': 2, 'turn': 4}
        ev = [{'kind': 'start', 'ts': 1}, {'kind': 'question', 'ts': 2}, {'kind': 'done', 'ts': 10}, {'kind': 'done', 'ts': 20}, {'kind': 'done', 'ts': 30}, {'kind': 'done', 'ts': 40}]
        ib = [dict(n=1, ts=5, text='开工前', kind='指令', who='a'), dict(n=2, ts=12, text='改\n原因: 做错', kind='指令', who='a'), dict(n=3, ts=13, text='再改', kind='指令', who='a'),
              dict(n=4, ts=25, text='合并', kind='指令', who='a'), dict(n=5, ts=32, text='复工', kind='指令', who='服务'), dict(n=6, ts=33, text='留言', kind='留言', who='a')]
        f = R.facts(t, ev, ib, '/nope', {'7:3': '任务书漏', '7:4': '下一步'})
        self.assertEqual((f['redo'], f['next'], f['questions'], f['causes'], f['clean'], f['run_min']), (1, 1, 1, {'做错': 1, '任务书漏': 1}, False, None))
        self.assertEqual([k for k, _, _ in R.rework_items([(t, ev, ib, '')], {'7:4': '下一步'})], ['7:3'])
        self.assertEqual(R.parse_labels('标 7:3 做错\n标 9:9 做错\n标 7:4 乱写', ['7:3', '7:4']), {'7:3': '做错'})
        xs = R.pick([(t, ev, ib, '/nope')], {'7:4': '下一步'}, 1, now=100); out = R.report(xs, 1)
        self.assertIn('返工 1 轮（另有 1 轮', out); self.assertNotIn('开发·sonnet·high：1 个', out, '默认只给人话摘要')
        full = R.report(xs, 1, full=True); self.assertIn('开发·sonnet·high：1 个', full); self.assertIn('样本少', full)
        self.assertEqual(R.pick([(dict(t, schedule='s'), ev, ib, '')], {}, 1, now=100), [])

    def test_retro_weekly_once_and_enough(self):
        b = self.b; ran = []; sun = 1795953600 + 12 * 3600   # 周日 20:00 以后（北京时间）
        with mock.patch.object(b, 'retro_go', lambda *a: ran.append(a) or True), mock.patch.object(b.retro, 'pick', lambda *a: [1] * 5):
            b.retro_tick(sun); self.assertEqual(ran, [])                       # 默认关
            b.CFG['retro'] = {'enabled': True, 'weekday': b.tasks.tz.at(sun, b.CFG).weekday(), 'hour': 0}
            b.retro_tick(sun); b.retro_tick(sun); self.assertEqual(len(ran), 1)

    def test_retro_command_owner_private_only(self):
        ev = lambda **k: dict({'channel': 'feishu', 'sender_id': self.b.OWNER_OPEN_ID, 'chat_type': 'p2p', 'chat_id': 'oc_p', 'message_id': 'm', 'content': '/retro 3', 'text': '/retro 3', 'message_type': 'text'}, **k)
        out = self.b.service_command(ev())
        self.assertIn('最近 3 天', out); self.assertIn('/retro full', out); self.assertNotIn('按角色、模型、思考等级', out)
        t = self.run_task(title='甲', cost=1); self.t.event(t['id'], 'done', '好'); self.t.update(t['id'], _force=True, status='done')
        full = self.b.service_command(ev(text='/retro full 3', content='/retro full 3'))
        self.assertIn('按角色、模型、思考等级', full)
        self.assertIn('私聊', self.b.service_command(ev(chat_type='group')))
        self.assertIn('只有', self.b.service_command(ev(sender_id='ou_x')))

    def test_feishu_fields_from_events(self):
        t = self.run_task(title='甲', cost=1.25); i = t['id']
        self.t.event(i, 'start', ''); self.t.event(i, 'done', '结论：PASS\nhttps://github.com/o/r/pull/9 token=abc123'); self.t.update(i, _force=True, status='done')
        m = self.b.ftask_meta([self.t.load(i)])
        ev = self.t.events(i); self.assertEqual((m['start'], m['end']), (ev[0]['ts'], ev[-1]['ts']))
        self.assertEqual((m['custom']['花费（美元当量）'], m['custom']['合并请求']), (1.25, 'https://github.com/o/r/pull/9'))
        self.assertEqual(self.b.cst(0.5), '01-01 08:00'); self.assertNotIn('abc123', m['desc'])
        live = self.run_task(title='乙'); self.assertEqual(self.b.ftask_meta([live])['end'], 0)

    def test_coworker_cannot_loosen_gate(self):
        m = self.run_task(status='approved', verify='npm test', requester={'channel': 'feishu', 'id': A.MATE, 'name': '同事', 'owner': False})
        out = self.b.relay_followups(m, f"[改验证] {self.t.ref(m)} npm run a\n理由：x")
        self.assertIn('只有主人能做', out); self.assertEqual(self.t.load(m['id'])['verify'], 'npm test')

    def test_ctl_scope_follows_who_dispatched_the_reporting_task(self):
        """主控处置命令（取消任务）的范围跟着叫醒这一轮的任务的派活人走（规格 12.6 邻近、apply_ctl 的 pool）：同事派的任务叫醒的一轮只管同一个人派的任务，动不了主人和别的同事的；主人派的任务叫醒的一轮管得到同事的；命令行投递叫起来的一轮什么都不管。"""
        mate = lambda i: {'channel': 'feishu', 'id': i, 'name': '同事' + i, 'owner': False}
        mine = self.run_task(status='approved', title='主人的')
        a1 = self.run_task(status='approved', title='甲一', requester=mate(A.MATE)); a2 = self.run_task(status='approved', title='甲二', requester=mate(A.MATE))
        b1 = self.run_task(status='approved', title='乙一', requester=mate('ou_other'))
        st = lambda x: self.t.load(x['id'])['status']; cancel = lambda x, who, **kw: self.b.relay_followups(who, f"[取消任务] {self.t.ref(x)} 不要了", '经理', idem=f"k{x['id']}", **kw)
        for x in (mine, b1):
            self.assertIn('不归这边管', cancel(x, a1)); self.assertEqual(st(x), 'approved', '同事派的任务叫醒的一轮动不了别人的')
        self.assertNotIn('不归这边管', cancel(a2, a1)); self.assertEqual(st(a2), 'cancelled', '同一个人派的照办')
        self.assertNotIn('不归这边管', cancel(b1, mine)); self.assertEqual(st(b1), 'cancelled', '主人派的任务叫醒的一轮管得到同事的')
        self.assertIn('不归这边管', cancel(a1, mine, cli=True)); self.assertEqual(st(a1), 'approved', '命令行投递叫起来的一轮不管任务')

    def test_marks_never_shown(self):
        self.assertEqual(self.b.team.visible('好\n[处置] p#1 重跑\n[改依赖] p#1 无'), '好')

    def test_deps_cycle_refused_and_blocked_told_once(self):
        self.b.team.save_plan('proj', 'P', '任务:\n- a | x |\n- b | y | a\n- c | z | a')
        kw = dict(plan='P', thing='主线')
        a = self.run_task(title='a', **kw); a = self.t.update(a['id'], _force=True, project='proj')
        b = self.run_task(title='b', status='approved', deps=['a'], **kw); c = self.run_task(title='c', status='approved', deps=['a'], **kw)
        for x in (b, c): self.t.update(x['id'], project='proj')
        self.assertIn('绕成一圈', self.b.ctl_deps(self.t.update(a['id'], _force=True, status='approved'), 'b', '', '', False))
        self.t.update(a['id'], _force=True, status='cancelled')
        for x in (b, c, b): self.b.blocked_watch(self.t.load(x['id']), self.t.all_tasks())
        self.assertEqual((self.kinds(b), self.kinds(c)), (['blocked'], []))
        self.assertIn(self.t.ref(c), self.t.events(b['id'])[-1]['text'])
        self.assertEqual(self.b.ctl_deps(self.t.load(b['id']), '无', '', '', False), ''); self.assertEqual(self.t.load(b['id'])['deps'], [])

    def test_waiting_nudges_boss_then_tells_person(self):
        said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        now = time.time()
        t = self.run_task(status='waiting', waiting_since=now - 1000, posted=0)
        self.b.wait_watch(self.t.load(t['id']), now); self.assertEqual(self.kinds(t), ['nudge'])
        self.t.update(t['id'], _touch=False, posted=1)
        self.b.wait_watch(self.t.load(t['id']), now); self.assertEqual((self.kinds(t), said), (['nudge'], []))
        self.b.wait_watch(self.t.load(t['id']), now + 1000); self.b.wait_watch(self.t.load(t['id']), now + 2000)
        self.assertEqual(len(said), 1)


class LoopTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行
    """2026-11-24 发 beta 那一晚：打包没打成记成完成，下游跟着开工，项目经理有意不回被报成没人管。"""
    def plan(self, title, deps=(), **kv):
        return self.run_task(title=title, plan='P', thing='主线', deps=list(deps), files=[title], v2=True, **kv)

    def why(self, t): return self.b.team.waits(self.t._me() if hasattr(self.t, '_me') else self.t, self.t.load(t['id']), self.b.TEAM)

    def finish(self, t, text='做完'):
        self.t.update(t['id'], _force=True, status='done'); self.t.event(t['id'], 'done', text)

    def seen(self, t): self.t.update(t['id'], _touch=False, posted=len(self.t.events(t['id'])))

    def test_downstream_waits_until_boss_takes_it(self):
        a, b = self.plan('打包'), self.plan('实测', ['打包'], status='approved')
        self.finish(a); self.assertIn('还没收', self.why(b))          # 自己说完成不放行
        self.ctl(f"[处置] {self.t.ref(a)} 没达成 包没打成", a, 'i1'); self.seen(a)
        self.assertEqual(self.t.load(a['id'])['status'], 'failed'); self.assertIn('等', self.why(b))
        self.assertTrue(self.t.events(a['id'])[-1]['quiet'])
        self.lead(f"[任务指令] {self.t.ref(a)} 再打一次", a); self.assertEqual(self.t.load(a['id'])['status'], 'approved')
        self.t.update(a['id'], status='running'); self.finish(a); self.assertIn('等', self.why(b))
        self.seen(a); self.assertEqual(self.why(b), '')

    def test_rework_by_boss_never_opens_downstream(self):
        a, b, c = self.plan('打包'), self.plan('实测', ['打包']), self.plan('发版', ['打包', '实测'], status='approved')
        self.finish(b, '没包，没测成'); self.finish(a)
        self.lead(f"[任务指令] {self.t.ref(b)} 包好了，接着测", b); self.seen(a)
        self.assertIn(self.t.ref(b), self.why(c))

    def test_cap_refused_rework_is_not_accepted(self):
        a = self.plan('打包', auto_follow=10, turn=1); self.finish(a); said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        out = self.lead(f"[任务指令] {self.t.ref(a)} 再来", a); self.assertIn('err', out[0])   # 成员的指令也一样：到上限的转不进去
        self.assertEqual(self.t.load(a['id'])['status'], 'failed')   # 做完的方案任务上级还要它接着做、又转不动：不算做成，下游不放行
        self.assertEqual(len(said), 1); self.assertIn('自动追加到上限', said[0])   # 马上告诉派活人，不闷在运行记录里

    def test_extra_for_unstarted_task_is_not_capped(self):
        a = self.plan('收口', status='approved', turn=0)
        for i in range(14): self.lead(f"[任务指令] {self.t.ref(a)} 补充{i}", a)
        self.assertEqual((len(self.t.inbox_items(a['id'])), self.t.load(a['id']).get('auto_follow', 0)), (14, 0))

    def test_second_quality_rework_moves_up_a_tier(self):
        for n, kw in (('样片', {'auto_model': True}), ('规划', {'auto_up': True}), ('点名', {})):   # 主人点名模型的不升
            a = self.plan(n, turn=1, model='sonnet', effort='medium', **kw)
            for i, why in enumerate(('原因: 需求变', '质感没过', '原因: 做错')):
                self.t.update(a['id'], _force=True, status='done'); self.lead(f"[任务指令] {self.t.ref(a)}\n{why}\n再改", a)
                self.assertEqual(bool(self.t.load(a['id']).get('bump')), i == 2 and bool(kw), n + why)

    def test_direction_task_is_not_polished(self):
        a = self.plan('样片', turn=1, draft=True, auto_model=False)
        self.finish(a); self.lead(f"[任务指令] {self.t.ref(a)}\n原因: 做错\n改", a); self.assertEqual(self.t.load(a['id'])['status'], 'approved')
        self.t.update(a['id'], _force=True, status='done'); self.lead(f"[任务指令] {self.t.ref(a)}\n原因: 做错\n再改", a)
        self.assertEqual(self.t.load(a['id'])['status'], 'done')
        self.lead(f"[任务指令] {self.t.ref(a)}\n原因: 需求变\n主人要换颜色", a); self.assertEqual(self.t.load(a['id'])['status'], 'approved')

    def test_title_with_separator_resolves_as_dependency(self):
        self.b.team.save_plan('proj', 'Q', '任务:\n- 定位、竞品与证据 | a |\n- 架构 | b | 定位、竞品与证据\n')
        d = {'plan': 'Q', 'title': '架构', 'files': ['b'], 'deps': ['定位', '竞品与证据'], 'deps_raw': '定位、竞品与证据', 'role': '产品'}
        self.assertEqual(self.b.team.gate(self.t, 'proj', d, self.b.TEAM), ''); self.assertEqual(d['deps'], ['定位、竞品与证据'])

    def test_ended_tasks_question_does_not_block_next(self):
        dl, a = self.t.dl, self.plan('表达', status='running')
        s = {'type': 'task', 'task': a['id'], 'ref': self.t.ref(a), 'project': a['project'], 'key': 'p2p:oc_p', 'label': 'x', 'owner': False, 'hop': 0}
        for x in ('甲还是乙', '要登录'): dl.submit(self.t, s, '主人', '方向', x, need_reply=True)
        st = lambda: [r['status'] for r in dl.load(self.t)]
        dl.update(self.t, dl.load(self.t)[0]['id'], status='open'); self.assertEqual(st(), ['open', 'queued'])
        dl.close_ended(self.t); self.assertEqual(st(), ['open', 'queued'])
        self.finish(a); dl.close_ended(self.t); dl.release(self.t); self.assertEqual(st(), ['expired', 'new'])

    def test_ended_tasks_question_leaves_status(self):
        """#65：任务结束了，它挂着的提问（带编号的也算）不再列在 /status 的“要你处理”里。"""
        dl, a = self.t.dl, self.plan('表达', status='running')
        s = {'type': 'task', 'task': a['id'], 'ref': self.t.ref(a), 'project': a['project'], 'key': 'p2p:oc_p', 'label': 'x', 'owner': False, 'hop': 0}
        dl.submit(self.t, s, '主人', '方向', '甲还是乙', need_reply=True)
        dl.update(self.t, dl.load(self.t)[0]['id'], status='open')
        ev = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'sender_id': 'x'}
        self.assertIn('甲还是乙', self.b.status_text(ev))
        self.t.update(a['id'], held=True)
        self.assertNotIn('甲还是乙', self.b.status_text(ev), '挂起、停工的任务的提问也不算要你处理')
        self.t.update(a['id'], held=False)
        self.finish(a); dl.close_ended(self.t)
        self.assertNotIn('甲还是乙', self.b.status_text(ev))

    def test_stray_chrome_of_finished_task_only(self):
        a, b = self.plan('甲', status='running'), self.plan('乙')
        self.finish(b); cw = {'11': a['id'], '22': b['id']}
        out = types.SimpleNamespace(stdout=''.join(f'app-com.google.Chrome-{p}.scope loaded active running x\n' for p in ('11', '22', '33')))
        link = lambda p: f"{self.t.TASK_ROOT}/{cw[p.split('/')[2]]}/_tmp (deleted)" if p.split('/')[2] in cw else '/home/x'
        with mock.patch.object(self.t.subprocess, 'run', lambda *x, **k: out), mock.patch.object(self.t.os, 'readlink', link), mock.patch.object(self.t.os.path, 'realpath', lambda p: p):
            self.assertEqual(self.t.stray_scopes(), [('app-com.google.Chrome-22.scope', b['id'])])

    def test_hold_is_quiet_and_wakes_when_ready(self):
        said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        now = time.time(); a = self.plan('实测'); w = self.plan('发版', status='waiting', waiting_since=now - 9000)
        self.ctl(f"[挂起] {self.t.ref(w)} 等 {self.t.ref(a)} 测完", w, 'h1')
        for i in range(3): self.b.wait_watch(self.t.load(w['id']), now); self.b.hold_watch(self.t.load(w['id']), now)
        self.assertEqual((said, self.kinds(w)), ([], []))
        self.finish(a); self.b.hold_watch(self.t.load(w['id']), now); self.assertEqual(self.kinds(w), [])   # 没收过不叫
        self.seen(a); self.b.hold_watch(self.t.load(w['id']), now); self.assertEqual(self.kinds(w), ['nudge'])
        self.seen(w); self.b.hold_watch(self.t.load(w['id']), now); self.assertEqual(self.kinds(w), ['nudge'])
        self.lead(f"[任务指令] {self.t.ref(w)} 可以发了", w)
        self.assertIsNone(self.t.load(w['id'])['hold']); self.assertEqual(self.t.load(w['id'])['status'], 'approved')

    def test_hold_reminds_then_tells_person_and_renewal_keeps_clock(self):
        said = []; self.b.task_say = lambda t, text, key: said.append(text) or 'om'
        w = self.plan('发版', status='waiting'); now = time.time()
        for h, i in ((5, 1), (9, 2), (13, 3), (30, 4)):
            self.ctl(f"[挂起] {self.t.ref(w)} 等合并", w, f'h{i}')
            self.b.hold_watch(self.t.load(w['id']), now + h * 3600); self.seen(w)
        self.assertEqual((self.kinds(w), len(said)), (['nudge', 'nudge'], 1)); self.assertIn('等合并', said[0])

    def test_hold_stops_queued_task(self):
        t = self.plan('发版', status='approved'); self.ctl(f"[挂起] {self.t.ref(t)} 等部署", t, 'h')
        self.assertIn('挂起', self.why(t))

    def test_deps_on_waiting_goes_back_to_queue(self):
        a = self.plan('实测'); w = self.plan('发版', status='waiting'); n = self.t.ref(a)
        self.ctl(f"[改依赖] {self.t.ref(w)} {n}", w, 'd1')
        x = self.t.load(w['id']); self.assertEqual((x['status'], x['deps']), ('approved', [n])); self.assertIn(n, self.why(w))

    def test_reopened_upstream_tells_boss_about_started_downstream(self):
        a = self.plan('实测'); w = self.plan('发版', ['实测'], status='waiting'); self.finish(a); self.seen(a)
        self.lead(f"[任务指令] {self.t.ref(a)} 再测", a); self.assertEqual(self.kinds(w), ['nudge'])

    def test_replay_beta_night_through_tick(self):
        """从 task_tick 走一遍：任务回报到主控（主人自己派的任务没有成员），主控这一轮的话按脚本给，它的处置命令生效；叫回任务重做的是主负责人（成员）的指令。"""
        b, t, n = self.b, self.t, {}
        said = []; b.task_say = lambda x, text, key: said.append(text) or 'om'
        t.admit = lambda xs: xs; t.alive = lambda x: True
        launched = []; t.launch = lambda i: (launched.append(t.load(i)['title']), t.update(i, status='running', turn=(t.load(i).get('turn') or 0) + 1, launched=time.time()))
        replies = []; b.run_claude = lambda *a, **k: legacy_marks.lines(b, replies.pop(0) if replies else '知道了', True)
        a, x, c = self.plan('打包'), self.plan('实测', ['打包'], status='approved'), self.plan('发版', ['打包', '实测'], status='approved')
        for y in (a, x, c): n[y['title']] = t.ref(y)
        def end(y, text): t.update(y['id'], status='done', finished=time.time() - 6); t.event(y['id'], 'done', text)
        tick = lambda k=3: [b.task_tick() for _ in range(k)]
        end(a, '没打成'); replies.append(f"[处置] {n['打包']} 没达成 没有新包\n查日志"); tick()
        self.assertEqual((launched, t.load(a['id'])['status']), ([], 'failed'))
        self.assertNotIn('完成', [l for l in b.team.board(t).splitlines() if n['打包'] in l][0])
        self.lead(f"[任务指令] {n['打包']} 再打一次", a); tick()
        self.assertEqual(launched, ['打包'])
        end(a, '打成了'); replies[:] = ['核过了']; tick(); self.assertEqual(launched, ['打包', '实测'])
        end(x, '没测成'); self.lead(f"[任务指令] {n['实测']} 接着测", x); tick(); self.assertEqual(launched, ['打包', '实测', '实测'])   # 发版没开工
        end(x, '测过了'); replies[:] = ['看过证据']; tick(); self.assertEqual(launched[-1], '发版')
        t.update(c['id'], status='waiting'); t.event(c['id'], 'question', '前置没满足'); replies[:] = [f"[挂起] {n['发版']} 等 PR 合并\n有意不回"]; tick()
        self.e.drain()   # 回报进主控队列是异步的：等这一轮真办完再断言，不靠固定三拍碰巧够
        self.assertTrue(t.load(c['id'])['hold']); b.wait_watch(t.load(c['id']), time.time() + 9000)
        self.assertFalse([s for s in said if '没定下来' in s])

    def test_just_finished_is_not_accepted_before_its_report(self):
        a = self.plan('打包'); self.t.update(a['id'], status='done', finished=time.time()); self.assertFalse(self.t.accepted(self.t.load(a['id'])))

    def test_lead_instruct_to_own_task_not_stopped_by_hops(self):
        """主负责人给自己派出去的任务下指令不受跳数限制（跳数只拦往智能体推的投递，成员的指令不走投递）。"""
        t = self.plan('实测', status='approved')
        self.lead(f"[任务指令] {self.t.ref(t)} 补测三项", t)   # 先起它这一轮
        self.t.update(self.e.lead_task()['id'], hop=9)
        out = self.lead(f"[任务指令] {self.t.ref(t)} 再补两项")
        self.assertIn('ok', out[0], out)
        got = self.t.inbox_items(t['id'])[-1]; self.assertEqual((got['kind'], got['text']), ('指令', '再补两项'))
        self.assertGreaterEqual(self.t.load(t['id'])['hop'], 10)   # 一跳一跳往下数，只是不拦

    def test_effort_only_is_capped(self):
        with mock.patch.object(self.t, 'roles', lambda: {'验收': {'model': 'sonnet'}}):
            m = self.t.pick_model('验收', '', '', '', 'xhigh'); self.assertEqual((m['model'], m['effort']), ('sonnet', 'high'))


class FakeLark:
    def __init__(self): self.calls, self.task, self.comments, self.n = [], {}, [], 0
    def __call__(self, args, stdin=None, timeout=60):
        o = lambda k: json.loads(args[args.index(k) + 1]) if k in args else None
        m, p, d = args[1], args[2].replace('/open-apis/task/v2', ''), o('--data')
        self.calls.append((m, p, d))
        out = {}
        if p.endswith('register_agent'): out = {'agent': {'app_id': 'cli_me'}}
        elif m == 'GET' and p.startswith('/tasks/'): out = {'task': self.task}
        elif m == 'GET' and p == '/sections': out = {'items': [{'name': 'b', 'guid': 'S-old'}]}
        elif m == 'GET': out = {'items': self.comments}
        elif m == 'POST' and p == '/custom_fields': out = {'custom_field': {'guid': 'F-' + d['name']}}
        elif m == 'POST' and p == '/sections': out = {'section': {'guid': 'S-' + d['name']}}
        elif m == 'POST' and p == '/tasks': self.n += 1; out = {'task': {'guid': f'g{self.n}', 'url': f'https://applink/{self.n}'}}
        return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': out}), stderr='')


class FeishuApiShapeTest(unittest.TestCase):
    """lark-cli 输出不是字典（null、数组、空串）：api() 和 Board.call 按失败处理，调用方拿到说得清的 RuntimeError，不是 .get 崩出来的 AttributeError。"""
    def _f(self, stdout):
        import logging, tempfile
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(returncode=0, stdout=stdout, stderr='')
        return mod('feishu_tasks').FeishuTasks(lark, 'ou_me', d.name + '/s.json', lambda p, o: None, logging.getLogger('x'),
                                               lambda t: ('om1', 'oc1'), lambda *a: None, lambda *a: 'om')

    def test_non_dict_output_is_clear_failure(self):
        for bad in ('null', '[]', '"str"'):
            f = self._f(bad)
            try: f.api('GET', '/tasks/g1')
            except RuntimeError as e:
                self.assertIn('GET', str(e)); self.assertIn('/tasks/g1', str(e)), str(e)
            else: self.fail(f'输出 {bad!r} 没有报错')
            # 不许是 AttributeError 这种崩
            try: f.api('GET', '/tasks/g1')
            except Exception as e: self.assertIs(type(e), RuntimeError, (bad, type(e)))
        self.assertEqual(self._f('').api('GET', '/tasks/g1'), {})   # 退出码 0、没有输出：当成功的空结果，不误报失败

    def test_board_call_non_dict_is_clear_failure(self):
        import logging
        lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(returncode=0, stdout='null', stderr='')
        b = mod('feishu_tasks').Board(lark, 'ba', 'ta', logging.getLogger('x'))
        try: b.call('+record-list')
        except RuntimeError as e: self.assertIn('+record-list', str(e))
        else: self.fail('输出 null 没有报错')


class FeishuTaskTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.lark, self.said, self.sub, self.lines = FakeLark(), [], [], []
        import logging
        self.f = mod('feishu_tasks').FeishuTasks(self.lark, 'ou_me', d.name + '/s.json', lambda p, o: Path(p).write_text(json.dumps(o)), logging.getLogger('x'),
                                                 lambda t: self.said.append(t) or ('om1', 'oc1'), lambda *a: self.sub.append(a), lambda *a: self.lines.append(a) or 'om_line')
        self.f.register()
        self.lark.task = {'summary': '写报告', 'creator': {'id': 'ou_me'}, 'members': [{'id': 'cli_me', 'type': 'app', 'role': 'assignee'}], 'completed_at': '0'}
        self.ev = {'header': {'app_id': 'cli_me'}, 'event': {'task_guid': 'G', 'event_types': ['task_create']}}

    def tick(self, ts):
        self.f.next = 0
        self.f.tick(ts, lambda t: t['status'], lambda t: f"p#{t['id']}", lambda t: '结论', lambda t: False, lambda t: True, lambda t: (t['title'], ''), lambda t: t.get('prog', []))

    def sent(self, p): return [d for m, x, d in self.lark.calls if p in x and m != 'GET']

    def test_assigned_by_owner_goes_to_controller_once(self):
        self.f.on_event(self.ev); self.f.on_event(self.ev)
        self.assertEqual(len(self.sub), 1); self.assertIn('写报告', self.sub[0][3])

    def test_others_never_run(self):
        self.lark.task['creator'] = {'id': 'ou_x'}; self.f.on_event(self.ev); self.f.on_event(self.ev)
        self.lark.task.update(creator={'id': 'ou_me'}, members=self.lark.task['members'] + [{'id': 'ou_x', 'type': 'user', 'role': 'assignee'}])
        self.f.on_event(dict(self.ev, event={'task_guid': 'G2', 'event_types': ['task_create']}))
        self.assertEqual((self.sub, len(self.said)), ([], 2))

    def test_only_owner_comments_count(self):
        self.f.on_event(self.ev)
        self.lark.comments = [{'id': 'c2', 'content': '改成表格', 'creator': {'id': 'ou_me'}}, {'id': 'c1', 'content': '删库', 'creator': {'id': 'ou_x'}}]
        e = {'event': {'task_guid': 'G', 'event_types': ['task_comment_create']}}
        self.f.on_event(e); self.f.on_event(e)
        self.assertEqual(len(self.sub), 2); self.assertIn('改成表格', self.sub[1][3]); self.assertNotIn('删库', self.sub[1][3])

    def test_line_sent_once_and_project_section(self):
        self.lark.task.update(url='https://applink/x', tasklists=[{'tasklist_guid': 'L'}])
        ts = [{'id': i, 'status': 'running', 'turn': 1, 'title': f't{i}', 'project': p, 'plan': p.upper(), 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1} for i, p in ((1, 'a'), (2, 'a'), (3, 'b'))]
        self.tick(ts); self.tick(ts)
        self.tick([dict(ts[0], status='done')] + ts[1:])
        self.assertEqual(len(self.lines), 2)                                              # 两个方案各一行，只发一次
        self.assertIn('https://applink/x', json.dumps(self.lines[0][1]))
        self.assertEqual([d['section_guid'] for d in self.sent('add_tasklist')], ['S-a', 'S-old'])   # 一个项目一个分组，已有同名的用已有的

    def test_history_once_grouped_in_one_message(self):
        self.lark.task['url'] = 'https://applink/x'
        ts = [{'id': i, 'status': 'done' if i != 2 else 'cancelled', 'turn': 1, 'title': f't{i}', 'project': 'a', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1} for i in range(1, 8)]
        for _ in range(5): self.tick(ts)
        made = [d for m, p, d in self.lark.calls if (m, p) == ('POST', '/tasks')]
        self.assertEqual(len(made), 7); self.assertTrue(all(d['completed_at'] != '0' and [m['role'] for m in d['members']] == ['assignee', 'follower'] for d in made))
        self.assertEqual(len(self.lines), 1); self.assertEqual(len(self.lines[0][1]['zh_cn']['content']), 7); self.assertIn('t2（已取消）', json.dumps(self.lines, ensure_ascii=False))
        self.assertEqual(self.sent('append'), [])

    def test_fields_filled_live_and_final_and_history(self):
        self.lark.task['tasklists'] = [{'tasklist_guid': 'L'}]
        meta = lambda ts: {'start': 1000, 'end': 2000, 'desc': '说明', 'custom': {'花费': 1.5, '模型': 'sonnet'}}
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': 't', 'project': 'a', 'plan': 'A', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1}
        h = dict(t, id=2, plan='H', status='done')
        def tick(ts):
            self.f.next = 0
            self.f.tick(ts, lambda t: t['status'], lambda t: f"p#{t['id']}", lambda t: '结论', lambda t: False, lambda t: True, lambda t: (t['title'], ''), lambda t: [], meta)
        for _ in range(3): tick([t, h])
        full = [d['task'] for d in self.sent('/tasks/g') if 'description' in (d.get('task') or {})]
        live, hist = [x for x in full if 'completed_at' not in x], [x for x in full if 'completed_at' in x]
        zero = [i for i, (m, p, d) in enumerate(self.lark.calls) if ((d or {}).get('task') or {}).get('completed_at') == '0']
        self.assertEqual(len(zero), 1); self.assertEqual(self.lark.calls[zero[0] + 1][2]['task'], hist[0])   # 已完成的先置零再写
        self.assertEqual((len(live), len(hist)), (1, 1))                                   # 没变不重写
        self.assertEqual((live[0]['start']['timestamp'], hist[0]['due']['timestamp'], hist[0]['completed_at']), ('1000000', '2000000', '2000000'))
        self.assertEqual([c.get('number_value') or c['text_value'] for c in live[0]['custom_fields']], ['1.50', 'sonnet'])
        self.f.st['g1'].update(closed=True, user_closed=True, filled=None); before = len(self.sent('/tasks/g1'))
        tick([t, h]); self.assertEqual(len(self.sent('/tasks/g1')), before)                # 主人提前勾掉，活没完：先不写
        tick([dict(t, status='done'), h]); got = self.sent('/tasks/g1')[before:]
        self.assertEqual(len(got), 1); self.assertIn('due', got[0]['task']); self.assertNotIn('completed_at', got[0]['task'])   # 完了补字段，不动勾选
        self.f.st['g1'].update(closed=False, user_closed=False, filled=None)
        tick([dict(t, status='done'), h]); self.assertTrue(self.f.st['g1']['closed'])
        self.assertEqual(sum('completed_at' in (d.get('task') or {}) for d in self.sent('/tasks/g1')), 1)

    def test_mixed_plan_group_keeps_full_aggregate_after_restart(self):
        """ftask-flap 回归：一个方案里有已完成和未完成的任务，第一拍全量、后几拍稳态（终态不在池里）——
        不许再有第二次写飞书；任务数、开始时间都按整个方案算；全部做完后正常收尾“执行完成”。"""
        self.lark.task['tasklists'] = [{'tasklist_guid': 'L'}]
        meta = lambda ts: {'start': min((t.get('started') or 0 for t in ts), default=0),
                           'end': 0 if any(t['status'] not in ('done', 'cancelled', 'failed', 'lost') for t in ts) else max(t.get('ended') or 0 for t in ts),
                           'desc': 'x', 'custom': {'任务数': f"{sum(t['status'] == 'done' for t in ts)}/{len(ts)}"}}
        plan = 'FLAP'
        done1 = {'id': 1, 'status': 'done', 'turn': 1, 'title': '早做完', 'project': 'a', 'plan': plan, 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1, 'started': 1000, 'ended': 2000}
        done2 = dict(done1, id=2, title='也做完', started=1100)
        live = dict(done1, id=3, title='还在跑', status='running', started=1200)
        def tick(ts, full=None):
            self.f.next = 0
            self.f.tick(ts, lambda t: t['status'], lambda t: f"p#{t['id']}", lambda t: '结论', lambda t: False, lambda t: True, lambda t: (t['title'], ''), lambda t: [], meta, full=full)
        full_pool = [done1, done2, live]
        tick(full_pool, full=lambda k: full_pool)   # 第一拍全量：建卡写字段
        writes1 = len(self.sent('/tasks/g'))
        self.assertTrue(writes1 > 0)
        # 后几拍稳态：池里只剩没结束的，全量索引照样给得出整组
        for _ in range(3):
            tick([live], full=lambda k: full_pool)
        self.assertEqual(writes1, len(self.sent('/tasks/g')), '稳态不许再写：签名和汇总都按整组算，不因终态不在池里变')
        # 任务数按整个方案算：2/3，不是 0/1
        desc_writes = [d for d in self.sent('/tasks/g') if (d.get('task') or {}).get('custom_fields')]
        cf = json.dumps(desc_writes, ensure_ascii=False)
        self.assertIn('2/3', cf, '任务数按整组算')
        # 全部做完：收尾“执行完成”
        tick([dict(live, status='done')], full=lambda k: full_pool + [dict(live, status='done')])
        rec = next(iter(self.f.st.values()))
        self.assertEqual(4, (rec.get('want') or [None])[0], '收尾成执行完成')
        self.assertTrue(rec.get('closed'), '服务自己建的做完勾掉')
        # 全部结束很久的方案：重启后再拍也不再写
        writes2 = len(self.sent('/tasks/g'))
        for _ in range(2):
            tick([], full=lambda k: full_pool + [dict(live, status='done')])
        self.assertEqual(writes2, len(self.sent('/tasks/g')), '已收尾的方案重启后不再写')

    def test_single_task_closes_after_leaving_the_round_pool(self):
        """5.5.2：不在方案里的单个任务做完，等后续的几分钟里已经不在这一轮的池里了，照样收尾成“执行完成”，不变成“正在处理”。"""
        def tick(ts, full):
            self.f.next = 0
            self.f.tick(ts, lambda t: t['status'], lambda t: f"p#{t['id']}", lambda t: '结论', lambda t: False, lambda t: True, lambda t: (t['title'], ''), full=full)
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': 't', 'project': 'a', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': time.time()}
        tick([t], lambda k: [])
        fresh = dict(t, status='done')
        tick([fresh], lambda k: [])
        rec = next(iter(self.f.st.values()))
        self.assertFalse(rec.get('closed'), '刚做完先等后续')
        old = dict(fresh, updated=time.time() - 3600)
        tick([], lambda k: [old] if k == '#1' else [])
        self.assertEqual(4, rec['want'][0]); self.assertTrue(rec.get('closed'))

    def test_own_result_not_commented(self):
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': 't', 'project': 'a', 'plan': 'A', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1}
        self.tick([t]); self.tick([dict(t, status='done')])
        self.assertEqual(self.sent('/comments'), []); self.assertIn('结论', json.dumps(self.sent('append'), ensure_ascii=False))

    def test_cancelled_own_task_gets_mark_and_reason_comment_once(self):
        """服务自己同步出去的飞书任务取消后：标题前标（已取消），评论写真实取消原因；重复同步不重复写。"""
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': '补工具权限', 'project': 'a', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1}
        self.tick([t])
        dead = dict(t, status='cancelled', cancel_why='工具权限已补齐，重开', updated=2)
        self.tick([dead]); self.tick([dead])
        patches = [d for d in self.sent('/tasks/g1') if 'summary' in (d.get('task') or {})]
        self.assertEqual(len(patches), 1, self.lark.calls)
        self.assertEqual(patches[0]['task']['summary'], '（已取消）补工具权限')
        comments = self.sent('/comments')
        self.assertEqual(len(comments), 1, self.lark.calls)
        self.assertEqual(comments[0]['content'], '任务已取消。原因：工具权限已补齐，重开')

    def test_failed_own_task_gets_mark_and_failure_comment_once(self):
        """服务自己同步出去的飞书任务失败后：标题前标（失败），评论写失败结论；重复同步不重复写。"""
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': '修登录', 'project': 'a', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1}
        self.tick([t])
        dead = dict(t, status='failed', updated=2)
        self.tick([dead]); self.tick([dead])
        patches = [d for d in self.sent('/tasks/g1') if 'summary' in (d.get('task') or {})]
        self.assertEqual(len(patches), 1, self.lark.calls)
        self.assertEqual(patches[0]['task']['summary'], '（失败）修登录')
        comments = self.sent('/comments')
        self.assertEqual(len(comments), 1, self.lark.calls)
        self.assertEqual(comments[0]['content'], '任务失败。原因：结论')

    def test_no_section_permission_does_not_block(self):
        real = self.f.api
        def api(m, p, d=None, **k):
            if 'sections' in p: raise RuntimeError('99991672')
            return real(m, p, d, **k)
        self.f.api = api; self.lark.task.update(url='https://applink/x', tasklists=[{'tasklist_guid': 'L'}])
        self.tick([{'id': 1, 'status': 'running', 'turn': 1, 'title': 't', 'project': 'a', 'plan': 'A', 'origin': {'channel': 'feishu', 'chat_id': 'oc1'}, 'updated': 1}])
        self.assertEqual((len(self.lines), len(self.sent('append')), self.f.st['g1']['want'][0]), (1, 1, 2))

    def test_agents_own_list_is_not_someone_elses(self):
        self.lark.task['tasklists'] = [{'tasklist_guid': 'L'}]
        self.f.on_event(self.ev); self.assertEqual(self.sub, [])
        self.f.st['g0'] = {'at': time.time(), 'own': True}                 # 服务自己建的任务也挂着 L
        self.f.on_event(dict(self.ev, event={'task_guid': 'G3', 'event_types': ['task_create']})); self.assertEqual(len(self.sub), 1)

    def test_auto_completed_by_feishu_still_gets_end_time(self):
        real = self.f.api
        def api(m, p, d=None, **k):
            if m == 'PATCH' and 'completed_at' in ((d or {}).get('task') or {}) and d['task']['completed_at'] != '0': raise RuntimeError(("cannot set non-zero completed_at for a completed task " + "x" * 400 + " to 0, then update its 'completed'_at to new value. code=1470400&method_id=1")[-300:])
            return real(m, p, d, **k)
        self.f.api = api
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': 't', 'project': 'a', 'plan': 'A', 'updated': 1}
        self.tick([t]); self.f.st['g1']['meta'] = 1
        self.f.meta = lambda ts: {'desc': 'd', 'start': 1000, 'end': 2000, 'custom': {}}
        self.f.fill('g1', self.f.st['g1'], [t], True)
        last = self.sent('/tasks/g1')[-1]; self.assertIn('due', last['task']); self.assertNotIn('completed_at', last['task'])
        self.f.st['g1'].update(closed=True, user_closed=True, want=[4, '执行完成'])
        self.tick([dict(t, id=2)]); self.assertIn('g2', self.f.st)     # 服务收掉的方案又来新活：另建
        self.f.st['g2'].update(closed=True, user_closed=True, want=[2, 'x'])
        self.tick([dict(t, id=3)]); self.assertNotIn('g3', self.f.st)  # 主人自己勾掉的不再建

    def test_own_subtask_event_is_ignored_and_note_becomes_step(self):
        self.lark.task = dict(self.lark.task, creator={'id': 'cli_me', 'type': 'app'})
        self.f.on_event(dict(self.ev, event={'task_guid': 'SUB', 'event_types': ['task_create']})); self.assertEqual((self.said, self.sub, self.f.st), ([], [], {}))
        t = {'id': 1, 'status': 'running', 'turn': 1, 'title': 't', 'project': 'a', 'plan': 'A', 'updated': 1}
        self.tick([t]); self.f.note(t, '留一种，淘汰一种'); self.tick([t]); self.tick([t])
        self.assertEqual(json.dumps(self.sent('append'), ensure_ascii=False).count('留一种'), 1)

    def test_whole_batch_listed_at_once_then_updated(self):
        rec, n, real = {'own': True}, [0], self.f.api
        def api(m, p, d=None, **k):
            if p.endswith('/subtasks'): n[0] += 1; real(m, p, d, **k); return {'subtask': {'guid': f's{n[0]}'}}
            return real(m, p, d, **k)
        self.f.api = api
        rows = [('甲', '进行中', 'p#1', None), ('乙', '排队', 'p#2', None)] + [(f'丙{i}', '未派', '', None) for i in range(8)]
        self.assertFalse(self.f.subs('g', rec, rows)); self.assertTrue(self.f.subs('g', rec, rows))     # 一拍最多 8 次写
        self.assertEqual(n[0], 10); k = len(self.lark.calls)
        self.f.subs('g', rec, rows); self.assertEqual(len(self.lark.calls), k)                          # 没变不写
        self.f.subs('g', rec, [('甲', '完成', 'p#1', None)] + rows[1:])
        self.assertNotEqual(self.sent('/tasks/s1')[-1]['task']['completed_at'], '0')
        self.f.subs('g', rec, rows); self.assertEqual(self.sent('/tasks/s1')[-1]['task']['completed_at'], '0')   # 又叫回去：重新打开
        self.f.subs('g', rec, rows[:-1]); self.assertIn('不做了', self.sent('/tasks/s10')[-1]['task']['summary'])

    def sub_env(self):
        self.lark.task['tasklists'] = [{'tasklist_guid': 'L'}]
        self.f.meta = lambda ts, sub=False: {'start': 1000 if ts[0]['status'] != 'approved' else 0, 'end': 2000 if ts[0]['status'] == 'done' else 0, 'desc': 'sub' if sub else 'all', 'custom': {'花费': 1.5}}
        real = self.f.api
        def api(m, p, d=None, **k):
            out = real(m, p, d, **k)
            return {'subtask': {'guid': 's1'}} if p.endswith('/subtasks') else out
        self.f.api = api
        return {'own': True, 'lists': ['L']}, {'id': 1, 'status': 'running', 'turn': 1, 'title': '甲', 'project': 'a', 'plan': 'A', 'updated': 1}

    def test_subtask_gets_its_own_fields(self):
        rec, t = self.sub_env()
        fills = lambda: [d for d in self.sent('/tasks/s1') if 'custom_fields' in (d.get('task') or {})]
        self.f.subs('g', rec, [('甲', '进行中', 'p#1', t)])
        x = fills()[-1]['task']; self.assertEqual((x['description'], x['start']['timestamp'], 'due' in x, 'completed_at' in x), ('sub', '1000000', False, False))
        d = dict(t, status='done'); self.f.subs('g', rec, [('甲', '完成', 'p#1', d)])
        x = fills()[-1]['task']; self.assertEqual((x['due']['timestamp'], 'completed_at' in x), ('2000000', False))
        k = len(self.lark.calls); self.f.subs('g', rec, [('甲', '完成', 'p#1', d)]); self.assertEqual(len(self.lark.calls), k)   # 没变不写
        self.f.subs('g', rec, [('甲', '进行中', 'p#1', dict(t, turn=2))])
        self.assertIn('due', fills()[-1]['update_fields']); self.assertNotIn('due', fills()[-1]['task'])                       # 又叫回去：清掉截止
        self.assertEqual(sum('section_guid' in d for d in self.sent('add_tasklist')), 1)

    def test_old_subtasks_backfilled_open_and_closed(self):
        rec, t = self.sub_env(); d = dict(t, status='done')
        rec['subs'] = {'甲': {'g': 's1', 's': '完成|p#1', 'done': True}}
        self.assertTrue(self.f.subs('g', rec, [('甲', '完成', 'p#1', d)])); self.assertEqual(sum('due' in (x.get('task') or {}) for x in self.sent('/tasks/s1')), 1)
        self.f.st = {'g': {'own': True, 'closed': True, 'filled': '1:done:1', 'keys': ['a/A'], 'lists': ['L'], 'subs': {'甲': {'g': 's2', 's': '完成|p#1', 'done': True}}}}
        self.f.plan = lambda ts: [('甲', '完成', 'p#1', d), ('新来的', '完成', 'p#2', d)]
        self.f.refill([d]); self.f.refill([d])
        self.assertEqual(sum('due' in (x.get('task') or {}) for x in self.sent('/tasks/s2')), 1); self.assertEqual(self.sent('/subtasks'), [])

    def test_subtask_fill_gives_up_without_blocking(self):
        rec, t = self.sub_env(); d, real, n = dict(t, status='done'), self.f.api, [0]
        def api(m, p, b=None, **k):
            if 'custom_fields' in ((b or {}).get('task') or {}): n[0] += 1; raise RuntimeError('1470400')
            return real(m, p, b, **k)
        self.f.api = api
        for _ in range(6): self.assertTrue(self.f.subs('g', rec, [('甲', '完成', 'p#1', d)]))
        self.assertEqual((n[0], rec['subs']['甲']['done']), (3, True))

    def test_user_closed_filled_while_running_gets_end_time(self):
        _, t = self.sub_env(); d = dict(t, status='done')
        self.f.st = {'g': {'own': True, 'closed': True, 'user_closed': True, 'filled': '1:running:1', 'keys': ['a/A'], 'lists': ['L']}}
        self.f.refill([d]); self.f.refill([d])
        got = self.sent('/tasks/g'); self.assertEqual(len(got), 1); self.assertIn('due', got[0]['task'])

    def test_steps_limited_still_marks_doing(self):
        self.f.on_event(self.ev)
        real = self.f.api
        def api(m, p, d=None, **k):
            if 'append' in p: raise RuntimeError('99991400')
            return real(m, p, d, **k)
        self.f.api = api
        t = {'id': 7, 'status': 'running', 'turn': 1, 'title': 'x', 'origin': {'message_id': 'om1'}, 'updated': 1}
        self.tick([t]); self.assertEqual(self.sent('/tasks/G')[0]['task']['agent_task_status'], 2)
        self.f.api = real; self.f.st['G'].pop('retry'); self.tick([t]); self.assertEqual(len(self.sent('append')), 1)   # 补写

    def test_status_written_by_service(self):
        self.f.on_event(self.ev)
        t = {'id': 7, 'status': 'running', 'turn': 1, 'title': 'x', 'origin': {'message_id': 'om1'}, 'updated': time.time() - 999, 'prog': ['改完了']}
        self.tick([t]); self.tick([t])
        got = self.sent('append_task_steps')
        self.assertEqual([[s['content'] for s in d['task_steps']] for d in got], [['p#7 running：x', 'p#7 改完了']])   # 一次写一批
        self.assertLess(got[0]['task_steps'][0]['timestamp'], 10 ** 11)                                                # 秒：真接口不收毫秒
        self.tick([dict(t, status='done')])
        self.assertEqual([d['task']['agent_task_status'] for d in self.sent('/tasks/G')], [2, 4])
        self.assertEqual(len(self.sent('/comments')), 1)
        self.tick([dict(t, status='done')]); self.assertEqual(len(self.sent('/comments')), 1)

    def test_board_is_mirrored_one_per_plan_and_closed(self):
        ts = [{'id': i, 'status': 'running', 'turn': 1, 'title': f't{i}', 'project': 'p', 'plan': 'A', 'origin': {}, 'updated': 1} for i in (1, 2)]
        self.tick(ts); self.tick(ts)
        made = [d for m, p, d in self.lark.calls if (m, p) == ('POST', '/tasks')]
        self.assertEqual(len(made), 1); self.assertIn({'id': 'cli_me', 'type': 'app', 'role': 'assignee'}, made[0]['members'])
        self.tick([dict(t, status='done') for t in ts])
        self.assertTrue(any('completed_at' in (d or {}).get('task', {}) for d in self.sent('/tasks/g1')))


if __name__ == '__main__':
    unittest.main()
