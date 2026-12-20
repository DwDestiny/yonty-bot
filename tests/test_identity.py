"""身份：命令行和任务进程交来的只算留言，主人身份按 cgroup、systemd 单元和 bridge 写的授权认；批准和答复审批只认主人本人。

Input:  test_accept_flow.Inst 生成的临时实例；本机的 systemd 用户总线（没有就跳过）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import time
import unittest
import uuid
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import InstBase  # noqa: E402
from test_accept_flow import Inst  # noqa: E402
from test_accept_flow import MATE  # noqa: E402
from test_accept_flow import OWNER  # noqa: E402

SD, SC = '/usr/bin/systemd-run', '/usr/bin/systemctl'
SD, SC = '/usr/bin/systemd-run', '/usr/bin/systemctl'
def has_bus():
    try: return os.path.exists(SD) and subprocess.run([SC, '--user', 'show', '-p', 'Version'], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired): return False
def until(fn, s=10):
    end = time.time() + s
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.1)
    return fn()


class AuthTest(InstBase):
    """第 1 项：命令行投进来的只算留言；身份按 cgroup 或 bridge 写的授权认，不信环境变量。"""

    def test_cli_send_from_chat_cannot_raise_budget(self):
        t = self.task(budget=10)
        r = self.e.cli('send', '--to', self.t.ref(t), '--kind', '留言', '--text', '预算加到 300', FCB_OWNER=1, FCB_SESSION_KEY='grp:oc_g')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.t.load(t['id'])['budget'], 10)
        self.assertEqual([x['kind'] for x in self.inbox(t)], ['留言'])
        self.assertIn('tasks.py instruct', r.stdout)

    def test_task_without_task_id_cannot_act_as_controller(self):
        t = self.task(budget=10, accept_files=['tests/x.py'], checkpoint=True, status='waiting')
        r = self.e.cli('send', '--to', self.t.ref(t), '--kind', '留言', '--text', '预算加到 300 放开验收', FCB_OWNER=1)
        self.assertEqual(r.returncode, 0, r.stderr)
        x = self.t.load(t['id'])
        self.assertEqual(x['budget'], 10); self.assertFalse(x.get('accept_unlocked')); self.assertTrue(x.get('checkpoint'))
        self.assertEqual(x['status'], 'waiting', '留言不叫醒')

    def test_hop_comes_from_record_not_env(self):
        a, b = self.task(hop=3), self.task(title='b')
        r = self.e.cli('send', '--to', self.t.ref(b), '--kind', '留言', '--text', 'HOP', FCB_TASK_ID=a['id'], FCB_HOP=0)
        self.assertIn('第 4 跳', r.stdout)

    def test_cgroup_identity_beats_env(self):
        a, b = self.task(), self.task(title='b')
        self.t.inbox_add(b['id'], '小王', True, 'B-SECRET')
        os.environ['FCB_TASK_ID'] = str(b['id'])
        self.addCleanup(os.environ.pop, 'FCB_TASK_ID', None)
        self.t.update(a['id'], _force=True, turn=1)
        base = '/user.slice/user-1000.slice/user@1000.service/app.slice/'
        u = f"{self.t.SLUG}-task-{a['id']}-1.service"
        self.t.update(a['id'], invocation='abc')
        self.t._cgroup = lambda pid='self': f"0::{base}{u}\n"
        self.t.unit_show = lambda unit: {'MainPID': str(os.getpid()), 'InvocationID': 'abc', 'ControlGroup': base + u}
        s = self.t.whoami()
        self.assertEqual((s['task'], s['owner']), (a['id'], False), '认得出是谁，但不带主人')
        self.t._cgroup = lambda pid='self': f"0::{base}{self.t.SLUG}-task-{a['id']}-7.service\n"
        self.assertIsNone(self.t.whoami(), '轮次对不上的单元（冒名）不认')
        self.t._cgroup = lambda pid='self': f"0::{base}{self.t.SLUG}.service\n"
        self.assertIsNone(self.t.whoami(), '在服务单元里却没有授权：不按环境变量认')

    def test_grant_from_parent_process(self):
        srv = self.e.b.ident_start(); self.addCleanup(srv.close)   # 登记在 bridge 内存里，命令行走套接字问（第二轮复审 2）
        self.e.b.grant(os.getpid(), {'owner': False, 'key': 'grp:oc_g', 'hop': 2})
        self.addCleanup(self.e.b.ungrant, os.getpid())
        r = self.e.cli('send', '--to', '主控', '--kind', '节点', '--text', 'GRANT-节点', FCB_OWNER=1, FCB_HOP=0)
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = [x for x in self.t.dl.load(self.t._me()) if x['text'] == 'GRANT-节点'][-1]
        self.assertFalse(rec['from']['owner'], 'FCB_OWNER=1 不算数，按授权')
        self.assertEqual(rec['hop'], 3)

    def test_act_repair_needs_trusted_owner(self):
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        (self.e.inst / 'actions' / 'fix.json').write_text(json.dumps(
            {'script': 'echo RAN > ran.txt', 'params': {}, 'category': '修补'}), encoding='utf-8')
        t = self.task(owner=False)
        r = self.e.cli('act', 'fix', FCB_TASK_ID=t['id'], FCB_OWNER=1)
        self.assertFalse((self.e.inst / 'ran.txt').exists(), r.stdout + r.stderr)
        self.assertIn('权限请求', r.stdout)   # 4.1：同事派的任务提的动作，不危险也要主人定

    def test_act_scope_from_record(self):
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        (self.e.inst / 'actions' / 'fix.json').write_text(json.dumps(
            {'script': 'echo RAN > ran.txt', 'params': {}, 'category': '修补', 'coworker_ok': True}), encoding='utf-8')
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'actions': []}), encoding='utf-8')
        t = self.task(owner=False, schedule='proj#S1', scope=str(d / 'scope.json'))
        r = self.e.cli('act', 'fix', FCB_TASK_ID=t['id'])
        self.assertNotEqual(r.returncode, 0); self.assertIn('权限范围', r.stdout + r.stderr)
        self.assertFalse((self.e.inst / 'ran.txt').exists())

    def test_lead_instruct_cannot_raise_budget_of_coworker_task(self):
        """5.0（原“项目经理的标记能给同事的任务加预算”）：主负责人（成员）的指令不是主人亲口，不能加预算；文字指令照转，署负责人的名、不带主人身份。"""
        req = {'channel': 'feishu', 'id': MATE, 'name': '同事甲', 'owner': False, 'member': '负责人'}
        t = self.task(owner=False, budget=10, requester=req); n = self.t.ref(t)   # 负责人派出去的普通任务：负责人自己的任务现在没有预算，检查点守卫要在普通任务上测
        head, outs = self.e.as_lead(f'[任务指令] {n} 继续，预算加到 40')
        self.assertIn('err', outs[0]); self.assertIn('预算', outs[0]['err'])
        self.assertEqual(self.t.load(t['id'])['budget'], 10)
        head, outs = self.e.as_lead(f'[任务指令] {n} 继续')
        self.assertIn('ok', outs[0], outs)
        it = self.inbox(t)[-1]
        self.assertEqual((it['kind'], it['who'], it['owner']), ('指令', '负责人', False)); self.assertFalse(self.t.personal(it))

    def test_need_without_args_ignores_forged_task_env(self):
        """无沙箱普通进程伪造 FCB_TASK_ID 调无参 tasks.py need：不读本地原件包，走桥按进程身份鉴权拒绝。"""
        victim = self.task(owner=True, status='running', title='别人的任务')
        d = self.e.inst / 'state' / 'tasks' / str(victim['id']); d.mkdir(parents=True, exist_ok=True)
        (d / 'need.txt').write_text('LOCAL-PACK-SECRET\n', encoding='utf-8')
        scope = self.e.inst / 'state' / 'scope.json'; scope.write_text('{}', encoding='utf-8')
        self.t.update(victim['id'], _force=True, scope=str(scope))
        srv = self.e.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith('linux') else None, srv.close()))
        self.addCleanup(self.e.b.ungrant, os.getpid())
        r = self.e.cli('need', FCB_TASK_ID=victim['id'])
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('LOCAL-PACK-SECRET', r.stdout + r.stderr)

    def test_ident_of_allow_done_recognizes_terminal_task_unit_for_need(self):
        """allow_done=True（只给无参 need 读自身原件包）认已收尾任务单元，按同样四道单元校验；默认仍只认在跑。"""
        scope = self.e.inst / 'state' / 'scope.json'; scope.write_text('{}', encoding='utf-8')
        t = self.task(owner=True, status='done', title='已收尾任务', invocation='inv-done', scope=str(scope))
        self.t.update(t['id'], _force=True, turn=1)
        d = self.e.inst / 'state' / 'tasks' / str(t['id']); d.mkdir(parents=True, exist_ok=True)
        (d / 'need.txt').write_text('DONE-PACK-OK\n', encoding='utf-8')
        base = '/user.slice/user-1000.slice/user@1000.service/app.slice/'
        path = base + f"{self.t.SLUG}-task-{t['id']}-1.service"
        real_cgroup, real_show = self.t._cgroup, self.t.unit_show
        self.t._cgroup = lambda pid='self': f"0::{path}\n"
        self.t.unit_show = lambda unit: {'MainPID': str(os.getpid()), 'InvocationID': 'inv-done', 'ControlGroup': path}
        self.addCleanup(setattr, self.t, '_cgroup', real_cgroup); self.addCleanup(setattr, self.t, 'unit_show', real_show)
        self.assertIsNone(self.e.b.ident_of(os.getpid()), '默认只认在跑的任务单元')
        s = self.e.b.ident_of(os.getpid(), allow_done=True)
        self.assertTrue(s and s.get('type') == 'task' and s.get('task') == t['id'], s)
        self.assertFalse(s.get('owner'))
        a, c = socket.socketpair(socket.AF_UNIX)
        try:
            a.settimeout(10); a.sendall(json.dumps({'op': 'need'}).encode() + b'\n')
            self.e.b.ident_serve(c, None)
            out = json.loads(a.recv(65536))
        finally:
            a.close(); c.close()
        self.assertIn('ok', out, out); self.assertIn('DONE-PACK-OK', out['ok'])
        self.t.unit_show = lambda unit: {'MainPID': str(os.getpid()), 'InvocationID': 'wrong', 'ControlGroup': path}
        self.assertIsNone(self.e.b.ident_of(os.getpid(), allow_done=True), 'InvocationID 对不上仍不认')

    def test_need_without_args_service_down_reads_own_pack_from_trusted_unit(self):
        """服务没跑时无参 tasks.py need 仍按可信本机 unit_sender 认当前运行中任务单元，读回自己的 need.txt。"""
        t = self.task(owner=True, status='running', title='本机任务', invocation='inv-local')
        self.t.update(t['id'], _force=True, turn=1)
        td = self.e.inst / 'state' / 'tasks' / str(t['id']); td.mkdir(parents=True, exist_ok=True)
        (td / 'need.txt').write_text('LOCAL-PACK-OK\n', encoding='utf-8')
        base = '/user.slice/user-1000.slice/user@1000.service/app.slice/'
        path = base + f"{self.t.SLUG}-task-{t['id']}-1.service"
        real_cgroup, real_show = self.t._cgroup, self.t.unit_show
        self.t._cgroup = lambda pid='self': f"0::{path}\n"
        self.t.unit_show = lambda unit: {'MainPID': str(os.getpid()), 'InvocationID': 'inv-local', 'ControlGroup': path}
        self.addCleanup(setattr, self.t, '_cgroup', real_cgroup); self.addCleanup(setattr, self.t, 'unit_show', real_show)
        self.assertFalse(os.path.exists(self.t.SOCK), '前提：服务没在跑（没有身份套接字）')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = self.t.op_cli('need', [])
        out = buf.getvalue()
        self.assertEqual(code, 0, out); self.assertIn('LOCAL-PACK-OK', out)

    def test_need_without_args_service_down_rejects_forged_env(self):
        """服务没跑且不在可信本机任务单元里：伪造 FCB_TASK_ID 仍被拒，不读本地原件包。"""
        t = self.task(owner=True, status='running', title='别人的任务')
        td = self.e.inst / 'state' / 'tasks' / str(t['id']); td.mkdir(parents=True, exist_ok=True)
        (td / 'need.txt').write_text('FORGED-PACK-SECRET\n', encoding='utf-8')
        real_cgroup = self.t._cgroup
        self.t._cgroup = lambda pid='self': '0::/user.slice/user-1000.slice/user@1000.service/app.slice/unrelated.service\n'
        self.addCleanup(setattr, self.t, '_cgroup', real_cgroup)
        self.assertFalse(os.path.exists(self.t.SOCK), '前提：服务没在跑（没有身份套接字）')
        with unittest.mock.patch.dict(os.environ, {'FCB_TASK_ID': str(t['id'])}):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = self.t.op_cli('need', [])
            out = buf.getvalue()
        self.assertNotEqual(code, 0, out); self.assertNotIn('FORGED-PACK-SECRET', out)

    def test_ident_serve_used_is_a_copy_and_disk_io_outside_box_lock(self):
        """_box_now_impl 交给 service_once 的 used 是拷贝，外部改它不污染内部；box_rec 写盘不在 BOX_LOCK 里。"""
        b = self.e.b
        tok = b.box_open('p2p:oc_p', 'used-test', svc=True, aud=b.owner_private_aud())
        with b.BOX_LOCK: b.BOXES[tok]['slots']['b1'] = 1
        b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': tok})
        self.addCleanup(b.ungrant, os.getpid())
        captured = {}
        real_once = b.service_once
        def fake(line, sess, turn, used):
            captured['used'] = used
            used['k1'] = 'k1'
            return 'OK'
        b.service_once = fake
        self.addCleanup(setattr, b, 'service_once', real_once)
        out = b.box_now(os.getpid(), 'diag', {'task': ''})
        self.assertEqual(out, {'ok': 'OK'})
        self.assertIn('k1', b.BOXES[tok]['used'])
        self.assertIsNot(captured['used'], b.BOXES[tok]['used'], '传给 service_once 的 used 要是拷贝')
        captured['used']['evil'] = 'x'
        self.assertNotIn('evil', b.BOXES[tok]['used'], '外部改 used 不污染内部状态')
        tok2 = b.box_open('p2p:oc_p', 'lock-io-test')
        with b.BOX_LOCK: b.BOXES[tok2]['slots']['b1'] = 1
        b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': tok2})
        real_save = b.save; seen = []
        def save(path, obj):
            seen.append(b.BOX_LOCK.locked())
            return real_save(path, obj)
        b.save = save
        self.addCleanup(setattr, b, 'save', real_save)
        ok, msg = b.box_rec(os.getpid(), [{'op': 'stop', 'task': 'proj#1'}])
        self.assertTrue(ok, msg)
        self.assertEqual(seen, [False], 'box_rec 写盘时不能持有 BOX_LOCK')
        b.ungrant(os.getpid())

    def test_lead_cannot_steer_owner_task_budget_or_accept(self):
        """5.0（原“同事会话里的项目经理那一轮动不了主人的任务”）：主负责人的话对主人派的任务也一样：不加预算、不放开验收，话只是留给任务的指令（上级成员的）。"""
        req = {'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True, 'member': '负责人'}
        t = self.task(owner=True, budget=10, requester=req); n = self.t.ref(t)   # 普通任务才有检查点；负责人自己的任务现在不存预算
        for what in ('预算加到 40', '放开验收测试'):
            head, outs = self.e.as_lead(f'[任务指令] {n} {what}')
            self.assertIn('err', outs[0], (what, outs))
        x = self.t.load(t['id'])
        self.assertEqual(x['budget'], 10); self.assertFalse(x.get('unlock_accept'))
        self.assertEqual([i for i in self.inbox(t) if i['kind'] == '指令'], [])


class AnswerAuthTest(InstBase):
    """第 5 项：批准和回答审批只认主人本人；编号回复、快速通道同样查身份。"""

    def post(self, t, kind, text):
        self.t.dl.submit(self.t._me(), self.t.dl.task_sender(self.t._me(), t), '主人', kind, text, trusted=True)
        self.e.tick()
        return [i for x, i in self.e.out_ids.items() if text in x][0]

    def rec(self, text):
        return [r for r in self.t.dl.load(self.t._me()) if r['text'] == text][-1]

    def test_coworker_quote_reply_does_not_answer(self):
        t = self.task(chat='oc_g', chat_type='group')
        mid = self.post(t, '花钱', 'SPEND-买机器')
        ev = self.e.ev('批了', sender=MATE, chat='oc_g', chat_type='group'); ev['parent_id'] = mid
        self.assertIsNone(self.e.b.route(ev))
        self.e.b.answer(ev, self.rec('SPEND-买机器')['id'])
        self.assertEqual(self.rec('SPEND-买机器')['status'], 'open')
        self.assertFalse([x for x in self.inbox(t) if '批了' in x['text']])
        ev = self.e.ev('批了', chat='oc_g', chat_type='group'); ev['parent_id'] = mid
        self.assertEqual(self.e.b.route(ev), ('answer', self.rec('SPEND-买机器')['id']))

    def test_coworker_numbered_reply_and_fast_path(self):
        t = self.task(chat='oc_g', chat_type='group')
        self.post(t, '授权', 'AUTH-占前台')
        q = self.t.dl.qid(self.rec('AUTH-占前台')['from'], self.rec('AUTH-占前台')['q'])
        self.assertIsNone(self.e.b.route(self.e.ev(f'{q} 可以', sender=MATE, chat='oc_g', chat_type='group')))
        a = self.task(chat='oc_h', chat_type='group')
        self.t.dl.submit(self.t._me(), self.t.dl.task_sender(self.t._me(), a), '派活人', '动作', 'ACT-重启', trusted=True)
        self.e.tick()
        self.assertIsNone(self.e.b.route(self.e.ev('好', sender=MATE, chat='oc_h', chat_type='group')), '快速通道不吞别人的短消息')
        self.assertEqual(self.e.b.route(self.e.ev('好', chat='oc_h', chat_type='group'))[0], 'answer', '主人照样走快速通道')


class IdentityTest(unittest.TestCase):
    """第 1、2 项：兜底身份不带主人；Linux 上有 systemd 不兜底；登记只在 bridge 内存里（套接字 + SO_PEERCRED）；
    投递记录里的主人身份只认 bridge 的签名，手写进 records.json 的不算。"""

    def rec(self, e, tag):
        return [x for x in e.t.dl.load(e.t._me()) if x['text'] == tag]

    def test_escaped_process_gets_nothing_without_fallback(self):
        e = Inst(self, cfg_patch=lambda c: c['tasks'].update(identity_fallback=False))
        t = e.task()   # 主人派的、在跑
        r = e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'ESC-1', FCB_TASK_ID=t['id'], FCB_OWNER=1)
        self.assertNotEqual(r.returncode, 0, r.stdout); self.assertFalse(self.rec(e, 'ESC-1'))
        for args in (('diag',), ('inbox',)):
            self.assertNotEqual(e.cli(*args, FCB_TASK_ID=t['id'], FCB_OWNER=1).returncode, 0, args)

    def test_fallback_never_owner_and_needs_running_task(self):
        e = Inst(self)   # 测试实例开着兜底（同 macOS）
        t, done = e.task(), e.task(status='done', title='旧的')
        r = e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'ESC-2', FCB_TASK_ID=t['id'], FCB_OWNER=1)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertFalse(self.rec(e, 'ESC-2')[0]['from']['owner'])
        r = e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'ESC-3', FCB_TASK_ID=done['id'])
        self.assertNotEqual(r.returncode, 0, '已结束的任务号不认')
        self.assertNotEqual(e.cli('diag', FCB_OWNER=1).returncode, 0)

    def test_ident_serve_passes_accept_probe_to_box_lookup(self):
        """ident_serve 用 accept 当场留下的 probe 认 box_of：读请求时不再现读 /proc，短命进程 PID 复用窗口关掉。"""
        e = Inst(self); b, t = e.b, e.t
        tok = b.box_open('p2p:oc_p', 'probe-test', interactive=False)
        with b.BOX_LOCK: b.BOXES[tok]['slots']['b1'] = 1
        b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': tok})
        self.addCleanup(b.ungrant, os.getpid())
        probe = b.upgrade_probe(os.getpid())
        real_stat, real_anc = t._stat, t._ancestors
        def dead(*a, **k): raise AssertionError('ident_serve 走了现读 /proc')
        t._stat = dead; t._ancestors = dead
        self.addCleanup(setattr, t, '_stat', real_stat); self.addCleanup(setattr, t, '_ancestors', real_anc)
        a, c = socket.socketpair(socket.AF_UNIX)
        try:
            a.settimeout(10); a.sendall(json.dumps({'op': 'quiet'}).encode() + b'\n')
            b.ident_serve(c, probe)
            out = json.loads(a.recv(65536))
        finally:
            a.close(); c.close()
        self.assertTrue(out.get('ok'), out)
        self.assertTrue(b.BOXES[tok].get('quiet'))

    def test_ident_serve_quiet_refused_on_interactive_turn(self):
        """真人对话轮（interactive=True）不能跑 quiet：套接字回执硬拒，收件格不记 quiet。"""
        e = Inst(self); b = e.b
        tok = b.box_open('p2p:oc_p', 'probe-interactive')
        with b.BOX_LOCK: b.BOXES[tok]['slots']['b1'] = 1
        b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': tok})
        self.addCleanup(b.ungrant, os.getpid())
        a, c = socket.socketpair(socket.AF_UNIX)
        try:
            a.settimeout(10); a.sendall(json.dumps({'op': 'quiet'}).encode() + b'\n')
            b.ident_serve(c)
            out = json.loads(a.recv(65536))
        finally:
            a.close(); c.close()
        self.assertFalse(out.get('ok'), out)
        self.assertIn('真人发来等回复的对话轮', out.get('err', ''))
        self.assertFalse(b.BOXES[tok].get('quiet'))

    def tickd(self, e):
        tk, dl = e.t._me(), e.t.dl
        st = dl.limits(tk); st['merge'] = {}; dl.limits_save(tk, st)
        e.b.delivery_tick(); e.drain()

    def test_forged_record_runs_without_owner(self):
        e = Inst(self); tk, dl = e.t._me(), e.t.dl
        me = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': f'p2p:{OWNER}', 'owner': True, 'hop': 0}
        recs = dl.load(tk)   # 同一用户能直接改 records.json：写一条“主人发的”
        recs.append({'id': 99, 'ts': time.time(), 'from': me, 'to': {'to': '主控'}, 'kind': '问题', 'text': 'FORGED', 'full': 'FORGED',
                     'hop': 1, 'need': True, 'status': 'new'})
        dl.save(tk, recs)
        self.tickd(e)
        s = [x for x in e.streams if 'FORGED' in x['prompt']]
        self.assertTrue(s); self.assertEqual(s[-1]['env'].get('FCB_OWNER'), '0', '不是 bridge 写的记录不带主人身份')
        dl.submit(tk, me, '主控', '问题', 'GENUINE')   # 对照：bridge 自己写的
        self.tickd(e)
        s = [x for x in e.streams if 'GENUINE' in x['prompt']]
        self.assertTrue(s); self.assertEqual(s[-1]['env'].get('FCB_OWNER'), '1')
        recs = dl.load(tk); r = [x for x in recs if x['text'] == 'GENUINE'][0]; r['status'] = 'new'; dl.save(tk, recs)
        n = len(e.streams); self.tickd(e)   # 送完的真记录改回 new 重放
        self.assertEqual([x['env'].get('FCB_OWNER') for x in e.streams[n:] if 'GENUINE' in x['prompt']], ['0'], '重放不带主人身份')
        dl.submit(tk, me, '主控', '问题', 'TRUE-2')
        recs = dl.load(tk); r = [x for x in recs if x['text'] == 'TRUE-2'][0]
        self.assertTrue(dl.vouched_owner(r))
        for k, v in (('text', 'EDITED'), ('full', 'EDITED'), ('about', 1), ('need', False)):
            self.assertFalse(dl.vouched_owner(dict(r, **{k: v})), f'只改 {k}，签名也对不上')
        r['text'] = 'EDITED'; dl.save(tk, recs)   # 送的是 text，只改它
        self.tickd(e)
        s = [x for x in e.streams if 'EDITED' in x['prompt']]
        self.assertTrue(s); self.assertEqual(s[-1]['env'].get('FCB_OWNER'), '0')

    def test_socket_grants_and_forged_grant_file(self):
        e = Inst(self, cfg_patch=lambda c: c['tasks'].update(identity_fallback=False))
        srv = e.b.ident_start(); self.addCleanup(srv.close)
        live = e.inst / 'state' / 'live'; live.mkdir(parents=True, exist_ok=True)   # 复审的复现：往登记目录写主人身份
        (live / f'{os.getpid()}.json').write_text(json.dumps({'owner': True, 'private': True, 'key': f'p2p:{OWNER}'}))
        r = e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'G-0', FCB_OWNER=1)
        self.assertNotEqual(r.returncode, 0, '没在 bridge 登记过的进程不认，文件不算数'); self.assertFalse(self.rec(e, 'G-0'))
        e.b.grant(os.getpid(), {'owner': False, 'key': 'grp:oc_g'}); self.addCleanup(e.b.ungrant, os.getpid())
        r = e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'G-1', FCB_OWNER=1)
        self.assertEqual(r.returncode, 0, r.stderr)
        g1 = self.rec(e, 'G-1')[0]
        self.assertFalse(g1['from']['owner']); self.assertFalse(e.t.dl.vouched_owner(g1))
        self.assertNotEqual(e.cli('diag', FCB_OWNER=1).returncode, 0)
        e.b.grant(os.getpid(), {'owner': True, 'private': True, 'key': f'p2p:{OWNER}'})
        r = e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'G-2')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(e.t.dl.vouched_owner(self.rec(e, 'G-2')[0]), '命令行来的一律不带主人身份（第三轮复审 1）')
        self.assertNotEqual(e.cli('diag').returncode, 0, '诊断由服务执行（/status、[服务命令] diag）')
        t = e.task(owner=True, status='done'); e.b.grant(os.getpid(), {'task': t['id']})
        self.assertNotEqual(e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'G-3').returncode, 0, '登记的任务已经结束')


@unittest.skipUnless(has_bus(), '没有 systemd 用户总线')
class UnitIdentityTest(unittest.TestCase):
    """第 1 项：任务单元认 MainPID 加 InvocationID 的后代；命令行不管认出是谁都不带主人。三种冒充都在真单元上试。"""

    def setUp(self):
        self.slug = 'ybtest-' + uuid.uuid4().hex[:8]
        self.e = Inst(self, cfg_patch=lambda c: (c.update(service_name=self.slug), c['tasks'].update(identity_fallback=False)))
        self.t = self.e.t
        self.units = []
        self.addCleanup(self.clean)
        for n in ('systemctl', 'systemd-run'):   # 这里要真的，不要测试实例的假命令
            p = self.e.bin / n
            if p.exists(): p.unlink()
        srv = self.e.b.ident_start(); self.addCleanup(srv.close)
        self.task = self.e.task(owner=True); self.t.update(self.task['id'], turn=1)
        self.unit = f'{self.slug}-task-{self.task["id"]}-1.service'
        self.script = self.e.base / 'send.sh'
        self.script.write_text(f'#!/bin/sh\nexec {sys.executable} {self.e.inst}/tasks.py "$@"\n'); self.script.chmod(0o755)

    def clean(self):
        for u in self.units:
            subprocess.run([SC, '--user', 'stop', u], capture_output=True, timeout=30)
            subprocess.run([SC, '--user', 'reset-failed', u], capture_output=True, timeout=30)

    def up(self, unit, *cmd):
        self.units.append(unit)
        env = [f'--setenv={k}={v}' for k, v in self.e.clean_env().items() if k.startswith('FCB') or k in ('HOME', 'PATH')]
        subprocess.run([SD, '--user', '--quiet', '--collect', f'--unit={unit}', *env, *cmd], check=True, capture_output=True, timeout=30)

    def show(self, unit, k):
        return subprocess.run([SC, '--user', 'show', unit, '-p', k, '--value'], capture_output=True, text=True, timeout=10).stdout.strip()

    def victim(self, *cmd):
        self.up(self.unit, *(cmd or ('sleep', '60')))
        self.t.update(self.task['id'], unit=self.unit, invocation=self.show(self.unit, 'InvocationID'))

    def rec(self, tag):
        return [x for x in self.t.dl.load(self.t._me()) if x['text'] == tag]

    def sh(self, s):
        return subprocess.run(['sh', '-c', s], capture_output=True, text=True, env=self.e.clean_env(), timeout=60)

    def send(self, tag): return f'{self.script} send --to 主控 --kind 问题 --text {tag}'

    def test_real_descendant_is_known_but_never_owner(self):
        self.victim('sh', '-c', f'sleep 1; {self.send("REAL-1")} > {self.e.base}/real.log 2>&1; sleep 60')
        r = until(lambda: self.rec('REAL-1'))
        self.assertTrue(r, '真单元里的后代认得出：' + (self.e.base / 'real.log').read_text())
        self.assertEqual((r[0]['from']['task'], r[0]['from']['owner']), (self.task['id'], False), '命令行投的一律不带主人')
        self.assertFalse(self.t.dl.vouched_owner(r[0]))

    def test_launch_records_invocation(self):
        self.up(self.unit, 'sleep', '60')
        self.assertEqual(self.t.unit_show(self.unit)['InvocationID'], self.show(self.unit, 'InvocationID'))

    def test_moving_into_victim_cgroup_is_not_known(self):
        self.victim()
        cg = self.show(self.unit, 'ControlGroup')
        r = self.sh(f'echo $$ > /sys/fs/cgroup{cg}/cgroup.procs && grep -q {self.unit} /proc/self/cgroup && echo MOVED; {self.send("ATT-1")}')
        self.assertIn('MOVED', r.stdout, r.stderr)
        self.assertFalse(self.rec('ATT-1'), '写受害单元的 cgroup.procs 混进去，不认')

    def test_same_name_child_cgroup_is_not_known(self):
        self.victim()
        own = self.slug + '-att.scope'; self.units.append(own)
        s = (f'cg=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup); mkdir $cg/{self.unit} && echo $$ > $cg/{self.unit}/cgroup.procs '
             f'&& grep -q /{self.unit} /proc/self/cgroup && echo MOVED; {self.send("ATT-2")}')
        r = subprocess.run([SD, '--user', '--quiet', '--scope', f'--unit={own}', 'sh', '-c', s], capture_output=True, text=True, env=self.e.clean_env(), timeout=60)
        self.assertIn('MOVED', r.stdout, r.stderr)
        self.assertFalse(self.rec('ATT-2'), '自己 scope 下建同名子 cgroup，不认')

    def test_same_name_unit_after_exit_is_not_known(self):
        self.victim()
        subprocess.run([SC, '--user', 'stop', self.unit], check=True, capture_output=True, timeout=30)
        self.up(self.unit, 'sh', '-c', f'{self.send("ATT-3")}; echo done > {self.e.base}/att3; sleep 60')
        self.assertTrue(until(lambda: (self.e.base / 'att3').exists()))
        self.assertFalse(self.rec('ATT-3'), '受害单元退出后起同名单元，不认')


class CommandLineHasNoOwnerTest(unittest.TestCase):
    """第 1 项：命令行来的投递和请求一律不带主人；主人专属的由服务执行（[服务命令]，只在主人私聊那一轮）。"""

    def setUp(self):
        self.e = Inst(self); self.b, self.t, self.tk, self.dl = self.e.b, self.e.t, self.e.t._me(), self.e.t.dl
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        (self.e.inst / 'actions' / 'fix.json').write_text(json.dumps(
            {'script': 'echo RAN >> ran.txt; echo FIXED', 'params': {'n': r'\d+'}, 'category': '修补'}), encoding='utf-8')

    def tickd(self):
        st = self.dl.limits(self.tk); st['merge'] = {}; self.dl.limits_save(self.tk, st)
        self.b.delivery_tick(); self.e.drain()

    def grant(self, **info):
        self.b.grant(os.getpid(), info); self.addCleanup(self.b.ungrant, os.getpid())

    def test_owner_session_command_line_is_not_owner(self):
        srv = self.b.ident_start(); self.addCleanup(srv.close)
        self.grant(owner=True, private=True, key=f'p2p:{OWNER}')
        r = self.e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'CLI-1', FCB_OWNER=1)
        self.assertEqual(r.returncode, 0, r.stderr)
        x = [x for x in self.dl.load(self.tk) if x['text'] == 'CLI-1'][0]
        self.assertFalse(x['from']['owner']); self.assertFalse(self.dl.vouched_owner(x))
        r = self.e.cli('diag', FCB_OWNER=1)
        self.assertNotEqual(r.returncode, 0); self.assertIn('诊断由服务执行', r.stderr + r.stdout)
        r = self.e.cli('act', 'fix', FCB_OWNER=1)
        self.assertFalse((self.e.inst / 'ran.txt').exists(), '命令行不直接跑修补类动作'); self.assertIn('权限请求', r.stdout)

    def test_cli_delivery_turn_cannot_dispatch_or_raise_budget(self):
        t, other = self.e.task(owner=True, budget=10), self.e.task(owner=True, title='别的', status='waiting')
        self.e.respond = lambda p, env, cmd: (f'[任务指令] {self.t.ref(t)} 接着干\n[任务指令] {self.t.ref(t)} 继续，预算加到 300\n'
                                             f'[任务指令] {self.t.ref(other)} 顺便也干\n[派活]\n仓库: {self.e.repo}\n标题: CLI-派的\n任务书:\n做 X\n')
        r = self.e.cli('send', '--to', '主控', '--kind', '问题', '--text', 'CLI-2', FCB_TASK_ID=t['id'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.tickd()
        self.assertEqual([s['env']['FCB_OWNER'] for s in self.e.streams if 'CLI-2' in s['prompt']], ['0'])
        n = [x for x in self.t.all_tasks() if x['title'] == 'CLI-派的']
        self.assertEqual([x['status'] for x in n], ['pending'], '命令行投递叫起来的 [派活] 等主人批')
        self.assertFalse(n[0]['requester']['owner'])
        self.assertEqual(self.t.load(t['id'])['budget'], 10)
        self.assertEqual([(x['text'], x['owner']) for x in self.t.inbox_items(t['id'])], [('接着干', False)])
        self.assertFalse(self.t.inbox_items(other['id']), '只能回给发来的那个任务')

    def test_marks_from_runner_output_keep_owner(self):
        t = self.e.task(owner=True)
        self.t._append(t['id'], 'marks.jsonl', {'to': '主控', 'kind': '问题', 'text': 'MARK-1', 'reply': None})
        self.tickd()
        x = [x for x in self.dl.load(self.tk) if x['text'] == 'MARK-1']
        self.assertEqual(len(x), 1); self.assertTrue(x[0]['from']['owner'])
        self.assertEqual([s['env']['FCB_OWNER'] for s in self.e.streams if 'MARK-1' in s['prompt']], ['1'], '服务从 runner 输出里解析的')
        self.tickd()
        self.assertEqual(len([x for x in self.dl.load(self.tk) if x['text'] == 'MARK-1']), 1, '只投一次')

    def svc(self, calls, **ev):
        """主控这一轮真的跑 tasks.py 命令（走套接字），回执收进 self.outs。"""
        srv = self.b.ident_start(); self.addCleanup(srv.close); self.addCleanup(self.b.ungrant, os.getpid())
        self.b.BOX_WAIT = 0.5; self.outs = getattr(self, 'outs', [])
        def respond(p, env, cmd):
            tok = env.get('FCB_BOX')
            self.b.grant(os.getpid(), {'key': 'x', 'box': tok})
            self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': ' && '.join('python3 tasks.py ' + ' '.join(c) for c in calls)}}]}})
            for c in calls:
                r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *c], capture_output=True, text=True, env=self.e.clean_env(), timeout=60)
                self.outs.append(r.stdout + r.stderr)
            self.b.ungrant(os.getpid())
            return '我看看。'
        self.e.respond = respond
        self.b.dispatch(self.e.ev('看下额度', **ev)); self.e.drain()

    def test_service_command_in_owner_chat(self):
        t = self.e.task(title='DIAG-ME')
        self.svc([['diag', self.t.ref(t)]])
        self.assertIn(self.t.ref(t), self.outs[-1]); self.assertNotIn('只在', self.outs[-1])
        self.assertIn('我看看。', self.e.out())
        self.svc([['act', 'fix', '--n', '3']])
        self.assertTrue((self.e.inst / 'ran.txt').exists(), '主人私聊里由服务直接跑修补类动作')
        self.assertIn('FIXED', self.outs[-1])

    def test_service_command_elsewhere_is_refused(self):
        for ev in ({'sender': 'ou_mate', 'chat': 'oc_m'}, {'chat': 'oc_g', 'chat_type': 'group'}):
            self.svc([['act', 'fix'], ['diag']], **ev)
            self.assertIn('诊断只在', self.outs[-1], ev)
        self.assertFalse((self.e.inst / 'ran.txt').exists(), self.outs)

    def test_mr_command_line_needs_bot_branch(self):
        env = {k: v for k, v in self.e.clean_env().items() if not k.startswith('FCB_OWNER')}
        subprocess.run(['git', '-C', str(self.e.repo), 'checkout', '-q', '-B', 'feature/x'], check=True, capture_output=True)
        srv = self.b.ident_start(); self.addCleanup(srv.close); self.grant(owner=True, private=True, key=f'p2p:{OWNER}')
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'mr', '--title', 'x', '--repo', str(self.e.repo)], env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0); self.assertIn('bot/', r.stderr); self.assertIn('tasks.py mr', r.stderr)
        with self.assertRaises(SystemExit) as c: self.t.create_mr(['--title', 'x', '--repo', str(self.e.repo)], owner=True)
        self.assertIn('远端还没有 feature/x', str(c.exception.code), '服务执行的不卡 bot/ 前缀')


if __name__ == '__main__':
    unittest.main()
