"""沙箱的发件箱：箱里的请求写进发件箱，服务在箱外校验、去重、分批办。

Input:  test_accept_flow.Inst 生成的临时实例；真 bwrap
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import unittest
import unittest.mock
import sys
import fcntl
import json
import os
import subprocess
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import Box  # noqa: E402


COPY_KEYS = {'language', 'service_name', 'private', 'deny_extra', 'add_dirs', 'team', 'command_guard', 'irreversible',
            'identity', 'cross_im_read', 'mcp_open_to', 'devices', 'delivery', 'tasks'}   # 箱里的 config 副本的顶层只留这些（钩子和箱内服务通道读的策略字段）


class OutboxTest(Box):
    def test_persona_rules_readable_in_box(self):
        """#103：项目有常驻提示词时，Claude 的守则文件在 state/prompts/ 下，箱里要读得到，不然定时运行起不来。"""
        p = self.e.inst / 'prompts' / '项目' / 'proj.md'; p.parent.mkdir(parents=True, exist_ok=True); p.write_text('PERSONA-MARK\n')
        rf = self.t.rules_for_task(self.run_)
        self.assertIn('/state/prompts/', rf)
        r = self.box(f'cat {rf}')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('PERSONA-MARK', r.stdout)
        (self.e.inst / 'state' / 'prompts' / 'other.md').write_text('x'); (self.e.inst / 'state' / 'zz.json').write_text('{}')
        self.assertNotEqual(self.box(f'cat {self.e.inst}/state/prompts/other.md').returncode, 0)   # 只放回这一份，state 别的照样看不到
        self.assertNotEqual(self.box(f'cat {self.e.inst}/state/zz.json').returncode, 0)

    def test_webhook_secret_not_in_box(self):
        """箱里能连本机端口：外部事件的密钥不能让箱里读到。箱里的是副本（见下面两条），webhook 整段不进箱。"""
        f = self.e.inst / 'config.json'; c = json.loads(f.read_text(encoding='utf-8'))
        c['webhook'] = {'listen': '127.0.0.1:0', 'sources': {'fwd': {'kind': 'hmac', 'secret': 'TOP-SECRET-XYZ'}}}
        f.write_text(json.dumps(c, ensure_ascii=False), encoding='utf-8')
        r = self.box(f'cat {f}')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('TOP-SECRET-XYZ', r.stdout); self.assertNotIn('webhook', r.stdout)
        self.assertIn('TOP-SECRET-XYZ', f.read_text(encoding='utf-8'))   # 真文件不动

    def test_box_config_copy_keeps_only_policy_fields(self):
        """箱里读到的 config.json 是副本，没配 webhook 密钥时也是（不挂原文件）：只留钩子和箱内服务通道要用的策略字段。
        主人和机器人的 ID、渠道配置、providers 的 apiKey、云端环境 ID、设备的 reset/release 命令在箱里 cat 不到；真文件不动。"""
        f = self.e.inst / 'config.json'; c = json.loads(f.read_text(encoding='utf-8'))
        c.update(owner_open_id='OWNER-ID-X', bot_open_id='BOT-ID-X', channels={'feishu': {'app_id': 'APP-ID-X', 'app_secret': 'APP-SECRET-X'}},
                 name='NAME-X', persona='PERSONA-X', devices=[{'name': 'testbox', 'match': '^devcli', 'reset': 'devcli reset RESET-HOST-X',
                                                              'release': 'devcli release RELEASE-HOST-X', 'idle_max_min': 30}])
        c['tasks'] = dict(c.get('tasks') or {}, agents={'pi': {'providers': {'cheap': {'apiKey': 'API-KEY-X'}}}},
                          cloud={'environment_id': 'CLOUD-ENV-X'}, outbox_wait_s=6)
        f.write_text(json.dumps(c, ensure_ascii=False), encoding='utf-8')
        for x in ('OWNER-ID-X', 'BOT-ID-X', 'APP-SECRET-X', 'API-KEY-X', 'CLOUD-ENV-X', 'RESET-HOST-X', 'RELEASE-HOST-X'):
            self.assertIn(x, f.read_text(encoding='utf-8'))   # 夹具：真文件里确实有
        r = self.box(f'cat {f}'); self.assertEqual(r.returncode, 0, r.stderr)
        seen = json.loads(r.stdout)
        for x in ('OWNER-ID-X', 'BOT-ID-X', 'APP-ID-X', 'APP-SECRET-X', 'API-KEY-X', 'CLOUD-ENV-X', 'RESET-HOST-X', 'RELEASE-HOST-X', 'NAME-X', 'PERSONA-X'):
            self.assertNotIn(x, r.stdout, x + ' 进了箱')
        self.assertEqual(set(seen), set(c) & COPY_KEYS, '副本的顶层只留钩子和箱内服务通道读的策略字段：多出来的是' + repr(sorted(set(seen) - COPY_KEYS))
                         + '，少的是' + repr(sorted(set(c) & COPY_KEYS - set(seen))))
        self.assertEqual(seen.get('devices'), [{'name': 'testbox', 'match': '^devcli'}], '设备配置只留命令判定字段')
        self.assertNotIn('credential_paths', seen, '凭据路径名单不进箱')
        self.assertEqual(set(seen.get('team') or {}), {'workflow'} if 'team' in c else set())
        self.assertEqual(seen.get('tasks'), {'identity_fallback': seen['tasks']['identity_fallback'], 'outbox_wait_s': 6} if 'identity_fallback' in c['tasks'] else {'outbox_wait_s': 6})
        for k in ('private', 'identity', 'language'):   # 钩子在箱里判定要用的策略字段照旧在（含 private.paths）
            self.assertEqual(seen.get(k), c.get(k), k)
        r = self.box(f'cat {self.d}/config.box.json'); self.assertEqual(r.returncode, 0, r.stderr)   # 副本自己的路径也放回了箱里，是同一份
        self.assertEqual(json.loads(r.stdout), seen)
        self.assertIn('API-KEY-X', f.read_text(encoding='utf-8'))   # 真文件不动

    def test_box_config_devices_keep_only_decision_fields(self):
        """箱内副本的 devices 只有“这是不是设备命令”的判定字段：名字和命令匹配；主机、凭证、路径、MCP、闲置时限和 reset/release 命令不进箱。"""
        f = self.e.inst / 'config.json'; c = json.loads(f.read_text(encoding='utf-8'))
        c['devices'] = [{'name': 'testbox', 'match': '^devcli', 'host': 'DEVICE-HOST-X', 'token': 'DEVICE-TOKEN-X', 'path': '/secret/device',
                         'mcp': 'DEVICE-MCP-X', 'idle_max_min': 3, 'reset': 'devcli reset DEVICE-HOST-X', 'release': 'devcli release DEVICE-HOST-X'},
                        {'name': 'otherbox', 'match': '^othercli', 'credential': 'DEVICE-CREDENTIAL-X', 'release': 'othercli release DEVICE-HOST-X'}]
        f.write_text(json.dumps(c, ensure_ascii=False), encoding='utf-8')
        r = self.box(f'cat {f}'); self.assertEqual(r.returncode, 0, r.stderr)
        seen = json.loads(r.stdout)
        self.assertEqual(seen.get('devices'), [{'name': 'testbox', 'match': '^devcli'}, {'name': 'otherbox', 'match': '^othercli'}])
        for x in ('DEVICE-HOST-X', 'DEVICE-TOKEN-X', 'DEVICE-CREDENTIAL-X', '/secret/device', 'DEVICE-MCP-X'):
            self.assertNotIn(x, r.stdout, x + ' 进了箱')
        self.assertIn('DEVICE-HOST-X', f.read_text(encoding='utf-8'), '真文件不动')

    def test_service_channel_runs_in_box_with_config_copy(self):
        """箱里只有 config 的副本，服务通道照常能跑：handback、progress 写进发件箱，服务在箱外按任务记录收下；history 经发件箱交给服务办。"""
        self.serve()
        self.t.MEMBER_CMD = lambda me, op, req: {'ok': '历史取到了'}
        for cmd in (self.tp('handback', '--verdict', 'done', '--text', '副本下也交回了'), self.tp('progress', '--text', '副本下也报进展'), self.tp('history')):
            with self.subTest(cmd=cmd):
                r = self.box(cmd); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertTrue(json.loads(r.stdout.strip().splitlines()[-1])['ok'], r.stdout)
        hb = self.t.handback_take(self.run_['id'])
        self.assertEqual((hb['verdict'], hb['text']), ('done', '副本下也交回了'))
        self.assertTrue(any((e.get('text') or '') == '副本下也报进展' for e in self.t.events(self.run_['id'])), '进展记进事件')

    def test_only_outbox_is_writable(self):
        i = self.e.inst
        r = self.box(f'find {i} -writable 2>/dev/null; echo ---; for f in devices/x.json decisions.jsonl actions.json deliveries/records.json; do '
                     f'mkdir -p {i}/state/$(dirname $f) 2>/dev/null; (echo X > {i}/state/$f) 2>/dev/null && echo WROTE $f; done; '
                     f'for f in task.json inbox.state.json inbox.jsonl events.jsonl marks.jsonl outbox.ack.jsonl outbox.off; do (echo X >> {self.d}/$f) 2>/dev/null && echo WROTE $f; done; true')
        w, rest = r.stdout.split('---')
        self.assertEqual([x for x in w.split() if not x.startswith(str(self.run_['worktree'])) and not x.endswith('.lock')], [str(self.d / 'outbox.jsonl')])
        self.assertNotIn('WROTE', rest)

    def test_planted_symlink_is_not_followed(self):
        i, st = self.e.inst, self.e.inst / 'state' / 'devices'
        (i / 'claude-settings.json').write_text('SETTINGS')
        self.box(f'mkdir -p {st}; ln -s {i}/claude-settings.json {st}/testbox.json.tmp; echo "{{}}" > {st}/testbox.json')
        self.assertFalse(st.exists() and list(st.iterdir()), '箱里种不进设备目录')
        st.mkdir(exist_ok=True)
        (st / 'testbox.json.tmp').symlink_to(i / 'claude-settings.json')   # 就算有人种进去了，服务写文件也不跟软链接
        a = self.e.task(title='a')
        self.assertEqual(self.e.bash('device_guard.py', 'devcli list', FCB_OWNER=1, FCB_TASK_ID=a['id']).returncode, 0)
        self.assertEqual((i / 'claude-settings.json').read_text(), 'SETTINGS')
        self.assertTrue((st / 'testbox.json').exists())

    def test_no_predictable_temp_names_left(self):
        """服务写状态：提前种下 <文件>.tmp 软链接，task.json、投递记录、设备、动作、决策日志都不跟。"""
        i = self.e.inst; v = i / 'victim'; v.write_text('V')
        for f in (self.d / 'task.json.tmp', i / 'state' / 'actions.json.tmp', i / 'state' / 'deliveries' / 'records.json.tmp', i / 'state' / 'schedules.json.tmp',
                  self.d / 'inbox.state.json.tmp', i / 'state' / 'heartbeat.tmp', i / 'state' / 'sessions.json.tmp'):
            f.parent.mkdir(parents=True, exist_ok=True)
            if not f.is_symlink(): f.symlink_to(v)
        t = self.e.task(title='x'); self.t.update(t['id'], title='y'); self.t.inbox_add(self.run_['id'], '小王', True, 'hi'); self.t.inbox_take(self.run_['id'])
        self.t.dl.submit(self.t._me(), self.t.dl.task_sender(self.t._me(), t), '主控', '问题', 'SYM')
        self.e.b.v2_tick(); self.e.drain()
        self.assertEqual(v.read_text(), 'V')

    def test_act_success_only_when_recorded(self):
        r = self.box(self.tp('act', 'ask', '--n', '3'))
        self.assertNotEqual(r.returncode, 0, r.stdout); self.assertNotIn('已提交权限请求', r.stdout)
        self.assertFalse(self.actions(), '没有服务在收，箱外没有记录，也不说成功')
        self.serve()
        until = time.time() + 10
        while time.time() < until and not self.actions(): time.sleep(0.2)
        self.assertEqual(len(self.actions()), 1, '服务起来后照样收到')
        r = self.box(self.tp('act', 'ask', '--n', '4'))
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('已提交权限请求', r.stdout)
        self.assertEqual([x['params'] for x in self.actions()], [{'n': '3'}, {'n': '4'}])
        self.assertTrue(all(x['task'] == self.run_['id'] for x in self.actions()))

    def test_act_scope_checked_outside(self):
        self.serve()
        r = self.box(self.tp('act', 'fix')); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.e.inst / 'ran.txt').read_text().count('RAN'), 1, '登记了 coworker_ok 的修补，服务在箱外跑')
        r = self.box(self.tp('act', 'other')); self.assertNotEqual(r.returncode, 0); self.assertIn('权限范围', r.stderr)
        r = self.box(self.tp('act', 'ask', '--n', 'x')); self.assertNotEqual(r.returncode, 0); self.assertIn('不合规', r.stderr)
        self.assertEqual((self.e.inst / 'ran.txt').read_text().count('RAN'), 1); self.assertFalse(self.actions())

    def test_catastrophic_action_param_regex_times_out_without_holding_service(self):
        """成员能控制动作参数文本，正则来自登记：校验也在可杀掉的子进程里。灾难性正则跑的时候，另一条普通校验照旧立刻返回。"""
        d = self.e.inst / 'actions'
        (d / 'slow.json').write_text(json.dumps({'script': 'true', 'params': {'x': '(a+)+$'}, 'danger': ''}), encoding='utf-8')
        (d / 'quick.json').write_text(json.dumps({'script': 'true', 'params': {'x': '^[a-z]+$'}, 'danger': ''}), encoding='utf-8')
        acts = self.t._mod('actions')
        self.addCleanup(setattr, acts, 'RX_TIMEOUT', acts.RX_TIMEOUT); acts.RX_TIMEOUT = 0.45
        sender, got = {'ref': '主控', 'owner': True, 'label': '主控'}, []
        def evil():
            try: acts.request(self.t, 'slow', {'x': 'a' * 28 + 'b'}, sender, direct=True)
            except ValueError as e: got.append(str(e))
        th = threading.Thread(target=evil); th.start()
        time.sleep(0.12)
        t0 = time.time()
        ok, msg = acts.request(self.t, 'quick', {'x': 'abc'}, sender, direct=True)
        cost = time.time() - t0
        th.join(5)
        self.assertTrue(ok, msg)
        self.assertLess(cost, 0.8, f'灾难性正则占着服务进程：{cost:.2f}s')
        self.assertFalse(th.is_alive())
        self.assertTrue(got and '正则太慢' in got[0], got)

    def test_send_is_limited_to_scope_target(self):
        self.serve()
        r = self.box(self.tp('send', '--to', '主控', '--kind', '问题', '--text', 'OB-1')); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([(x['from']['task'], x['from']['owner'], x.get('via')) for x in self.recs('OB-1')], [(self.run_['id'], False, 'cli')])
        for to in ('主人', '项目经理', '聊天', 'proj#1', '派活人'):
            r = self.box(self.tp('send', '--to', f"'{to}'", '--kind', '问题', '--text', 'OB-2'))
            self.assertNotEqual(r.returncode, 0, to); self.assertIn('"ok": false', r.stdout)
        self.assertFalse(self.recs('OB-2'))
        self.t._append(self.run_['id'], 'marks.jsonl', {'to': '主人', 'kind': '授权', 'text': 'MK-2', 'reply': None})
        self.t.marks_drain(self.run_['id']); self.assertFalse(self.recs('MK-2'), '输出里的 [投递] 也按范围')

    def test_bad_lines_do_not_block_others(self):
        good = {'op': 'send', 'to': '主控', 'kind': '问题', 'rid': 'a' * 32}
        lines = ['{坏', '[1,2]', '"x"', 'null', json.dumps({'op': 'send', 'to': ['主控'], 'kind': '问题', 'text': 'T'}), json.dumps({'op': 7}),
                 json.dumps({'op': 'send', 'to': '主控', 'kind': '没这类', 'text': 'T'}), json.dumps({'to': '主控', 'kind': '问题', 'text': 5}),
                 json.dumps(dict(good, text='GOOD-1', task=999, owner=True)), '[' * 5000, 'x' * 200000, json.dumps(dict(good, text='GOOD-2', rid='b' * 32))]
        with open(self.d / 'outbox.jsonl', 'ab') as f: f.write(b'\xff\xfe\n' + '\n'.join(lines).encode() + b'\n{"op": "send", "to"')
        for _ in range(4): self.t.outbox_drain(self.run_['id'])
        self.assertEqual([x['text'] for x in self.recs()], ['GOOD-1', 'GOOD-2'])
        self.assertTrue(all(x['from']['task'] == self.run_['id'] and not x['from']['owner'] for x in self.recs()), '归属看是谁的发件箱，不信行里的字段')
        with open(self.d / 'outbox.jsonl', 'ab') as f: f.write(b': "\xe4\xb8\xbb\xe6\x8e\xa7", "kind": "\xe9\x97\xae\xe9\xa2\x98", "text": "GOOD-3"}\n')   # 半行补完
        self.t.outbox_drain(self.run_['id'])
        self.assertEqual([x['text'] for x in self.recs()][-1], 'GOOD-3')
        with open(self.d / 'outbox.jsonl', 'w') as f: f.write(json.dumps(dict(good, text='GOOD-1')) + '\n')   # 箱里把文件改短、重放
        self.t.outbox_drain(self.run_['id'])
        self.assertEqual(len(self.recs('GOOD-1')), 1, '重放的不办两次')

    def test_box_cannot_hold_service_locks(self):
        a = self.t.sandbox(self.run_)
        code = ("import fcntl,sys,time\nfor n in ('.lock','.outbox.lock'):\n  try: f=open(sys.argv[1]+'/'+n); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); globals()[n]=f\n  except OSError: pass\n"
                "print('UP',flush=True); time.sleep(15)")
        p = subprocess.Popen(a + ['python3', '-c', code, str(self.d)], cwd=self.run_['worktree'], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), 'UP')
        for n in ('.lock', '.outbox.lock'):
            with open(self.d / n, 'a') as f: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_pid_namespace(self):
        r = self.box(f'ls /proc | grep -c "^[0-9]" ; test -e /proc/{os.getpid()}/cgroup && grep -c . /proc/{os.getpid()}/environ; kill -0 {os.getpid()} && echo SEE; true')
        self.assertLess(int(r.stdout.split()[0]), 10); self.assertNotIn('SEE', r.stdout)

    def test_inbox_receipt_comes_from_service(self):
        self.t.inbox_add(self.run_['id'], '小王', True, 'MSG-1')
        r = self.box(self.tp('inbox', 'i1'))
        self.assertIn('MSG-1', r.stdout); self.assertNotEqual(r.returncode, 0, '没等到服务的回执，不说取过了')
        self.assertFalse(self.t.inbox_items(self.run_['id'])[0]['fetched'])
        self.serve()
        self.t.inbox_add(self.run_['id'], '小王', True, 'MSG-2')
        r = self.box(self.tp('inbox', 'i2')); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(all(x['fetched'] for x in self.t.inbox_items(self.run_['id'])))

    def guard(self, cmd):
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': cmd}})
        return self.box(f"printf '%s' '{inp}' | python3 {self.e.inst}/hooks/device_guard.py")

    def test_device_lease_through_outbox(self):
        f = self.e.inst / 'state' / 'devices' / 'testbox.json'
        r = self.guard('devcli list')
        self.assertEqual(r.returncode, 2, '没有服务在收，不放行'); self.assertFalse(f.exists())
        self.serve()
        r = self.guard('devcli list'); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(f.read_text())['holder'], f"task:{self.run_['id']}", '服务在箱外记的租约')
        f.write_text(json.dumps({'name': 'testbox', 'holder': f"task:{self.e.task(title='b')['id']}", 'label': 'proj#9', 'since': 1, 'last': time.time(), 'count': 1}))
        self.t.update(self.run_['id'], turn=2); self.run_ = self.t.load(self.run_['id'])
        r = self.guard('devcli list'); self.assertEqual(r.returncode, 2); self.assertIn('占着', r.stderr)

    def test_handback_through_outbox(self):
        """定时运行在沙箱里交回结局（3.23）：写进发件箱，服务在箱外按任务记录收下。"""
        self.serve()
        r = self.box(self.tp('handback', '--verdict', 'done', '--text', '定时跑完了'))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertTrue(json.loads(r.stdout.strip().splitlines()[-1])['ok'])
        hb = self.t.handback_take(self.run_['id'])
        self.assertEqual((hb['verdict'], hb['text']), ('done', '定时跑完了'))
        with open(self.d / 'outbox.jsonl', 'a') as f: f.write(json.dumps({'op': 'handback', 'verdict': 'shipped', 'rid': 'd' * 32}) + '\n')   # 绕过命令直接写
        self.t.outbox_drain(self.run_['id'])
        self.assertFalse(json.loads((self.d / 'outbox.ack.jsonl').read_text().splitlines()[-1])['ok'])

    def test_scheduled_run_without_verify_ends_done(self):
        """没有验证命令的定时运行：假 Claude 在沙箱里用命令交回，整轮按 done 收尾，不被退回。"""
        os.environ['FAKE_MODE'] = 'plain'
        self.t.run(self.run_['id'])
        t = self.t.load(self.run_['id'])
        self.assertEqual(t['status'], 'done', self.t.events(self.run_['id']))
        self.assertEqual(len(list(self.e.fake_state.glob('call*.json'))), 1, '交上了就不退回')

    def test_lease_scope_checked_outside(self):
        sc = Path(self.run_['scope']); sc.write_text(json.dumps(dict(self.scope, devices=[])))
        with open(self.d / 'outbox.jsonl', 'a') as f: f.write(json.dumps({'op': 'lease', 'device': 'testbox', 'rid': 'c' * 32}) + '\n')   # 绕过钩子直接写发件箱
        self.t.outbox_drain(self.run_['id'])
        self.assertFalse((self.e.inst / 'state' / 'devices' / 'testbox.json').exists())
        self.assertFalse(json.loads((self.d / 'outbox.ack.jsonl').read_text().splitlines()[-1])['ok'])


class OutboxBatchTest(Box):
    def write(self, rows):
        with open(self.d / 'outbox.jsonl', 'ab') as f: f.write(b''.join(json.dumps(r, ensure_ascii=False).encode() + b'\n' for r in rows))

    def acks(self):
        f = self.d / 'outbox.ack.jsonl'
        return [json.loads(x) for x in f.read_text().split('\n') if x] if f.exists() else []

    def test_same_rid_act_runs_once(self):
        row = {'op': 'act', 'name': 'fix', 'params': {}, 'rid': 'a' * 32}
        self.write([row, row])
        ths = []
        def slow(fn): th = threading.Thread(target=fn); ths.append(th); th.start()
        self.t.outbox_drain(self.run_['id'], slow=slow); [x.join() for x in ths]
        self.assertEqual((self.e.inst / 'ran.txt').read_text().count('RAN'), 1)
        with open(self.d / 'outbox.jsonl', 'w') as f: f.write(json.dumps(row) + '\n')   # 改短重放
        self.t.outbox_drain(self.run_['id'], slow=slow); [x.join() for x in ths]
        self.assertEqual((self.e.inst / 'ran.txt').read_text().count('RAN'), 1)

    def test_replay_before_ack_after_restart(self):
        """动作还在跑服务就重启了，箱里把文件改短重放：不再跑第二次。"""
        row = {'op': 'act', 'name': 'fix', 'params': {}, 'rid': 'b' * 32}
        self.write([row, {'op': 'send', 'to': '记录', 'kind': '留言', 'text': '垫一行'}])
        held = []
        self.t.outbox_drain(self.run_['id'], slow=held.append)   # 认领了，还没跑完
        self.e.start()   # 服务重启
        with open(self.d / 'outbox.jsonl', 'w') as f: f.write(json.dumps(row) + '\n')
        self.e.t.outbox_drain(self.run_['id'])
        held[0]()
        self.assertEqual((self.e.inst / 'ran.txt').read_text().count('RAN'), 1)

    def test_network_bound_rows_go_to_slow_lane(self):
        """mr_scan 在可见性缓存过期时要现查 gh，不许在服务的节拍里原地办：有慢通道就交出去，节拍马上返回。"""
        self.write([{'op': 'mr_scan', 'url': 'https://github.com/a/b.git', 'branch': 'b', 'target': '', 'title': 't', 'body': 'x', 'rid': 'e' * 32}])
        held = []
        with unittest.mock.patch.object(self.t, 'mr_scan_wire', side_effect=AssertionError('在节拍里原地办了')): self.t.outbox_drain(self.run_['id'], slow=held.append)
        self.assertEqual(len(held), 1); self.assertFalse(self.acks(), '还没办，不能先给回执')
        with unittest.mock.patch.object(self.t, 'mr_scan_wire', return_value=''): held[0]()
        self.assertEqual([a['ok'] for a in self.acks()], [True])

    def test_too_long_line_gets_a_receipt_only_when_the_rid_is_at_the_head(self):
        """超长的行照旧丢（一行 64KB 的上限不放宽）：行首就是请求号的，服务回一条“太长”（ok 是假），箱里不用干等到超时；
        行首取不到请求号的不回，只记决策日志；前后的行照常办。"""
        with open(self.d / 'outbox.jsonl', 'ab') as f:
            f.write(b'\n{"rid": "' + b'c' * 32 + b'", "op": "send", "to": "\xe8\xae\xb0\xe5\xbd\x95", "kind": "\xe7\x95\x99\xe8\xa8\x80", "text": "' + b'x' * self.t.outbox.LINE_MAX + b'"}\n')
            f.write(b'{"op": "send", "text": "' + b'y' * self.t.outbox.LINE_MAX + b'", "rid": "' + b'd' * 32 + b'"}\n')
        self.write([{'op': 'send', 'to': '记录', 'kind': '留言', 'text': '垫一行', 'rid': '1' * 32}])
        self.t.outbox_drain(self.run_['id'])
        acks = self.acks()
        self.assertEqual([(a['rid'][0], a['ok']) for a in acks], [('c', False), ('1', True)])
        self.assertIn('太长', acks[0]['msg']); self.assertIn('64KB', acks[0]['msg'])
        self.assertEqual(self.t.outbox_drain(self.run_['id']), 0)   # 丢掉的那两行不留到下一拍
        self.assertEqual(self.t.outbox.head_rid(self.d / 'outbox.jsonl', 0), 'c' * 32, '前面隔开的空行不算这一行的内容')
        with open(self.d / 'outbox.jsonl', 'ab') as f: f.write(b'half garbage{"rid": "' + b'e' * 32 + b'", "op": "send", "text": "' + b'z' * self.t.outbox.LINE_MAX + b'"}\n')
        self.assertEqual(self.t.outbox.head_rid(self.d / 'outbox.jsonl', self.d.joinpath('outbox.jsonl').stat().st_size - self.t.outbox.LINE_MAX - 80), None)   # 行首有别的字：取不到就是取不到
        self.assertEqual(self.t.outbox_drain(self.run_['id']), 1); self.assertEqual([(a['rid'][0], a['ok']) for a in self.acks()], [('c', False), ('1', True)])

    def test_flood_does_not_hold_delivery(self):
        self.write([{'op': 'send', 'to': '主控', 'kind': '留言', 'text': f'FLOOD-{i}', 'rid': f'{i:032x}'} for i in range(3000)])
        t2 = self.e.task(owner=True, title='别的')
        self.t.dl.submit(self.t._me(), self.t.dl.task_sender(self.t._me(), t2), '主控', '问题', 'NORMAL-1')
        t0 = time.time(); self.e.b.delivery_tick(); s = time.time() - t0
        self.assertLess(s, 5, '一拍不被发件箱拖住')
        self.addCleanup(lambda: (self.e.b.OUTBOX_BUSY.acquire(timeout=30), self.e.drain()))   # 等后台那一批办完再删临时目录
        self.e.drain()
        self.assertTrue([x for x in self.e.streams if 'NORMAL-1' in x['prompt']], '别的投递照送')

    def test_batches_lose_nothing(self):
        n = 250
        self.write([{'op': 'send', 'to': '记录', 'kind': '留言', 'text': f'R-{i}', 'rid': f'{i:032x}'} for i in range(n)])
        end = time.time() + 60
        while time.time() < end and len(self.acks()) < n: self.e.b.delivery_tick(); time.sleep(0.2)
        self.assertEqual(len({a['rid'] for a in self.acks() if a['ok']}), n)
        self.assertEqual(len(self.recs()), n)

    def test_open_requests_survive_many_records(self):
        """记录超过 2000 条时，只裁已经了结的，没送的、等回复的不丢。"""
        self.t.dl.submit(self.t._me(), self.t.dl.task_sender(self.t._me(), self.e.task(owner=True)), '主控', '问题', 'OLD-OPEN')
        recs = self.recs()
        self.t.dl.save(self.t._me(), recs + [dict(recs[0], id=i + 10, text=f'n{i}') for i in range(2500)])
        self.assertTrue(self.recs('OLD-OPEN')); self.assertEqual(len(self.recs()), 2501)
        self.t.dl.save(self.t._me(), [dict(x, status='sent') for x in self.recs()])
        self.assertEqual(len(self.recs()), 2000)

    def test_rows_split_on_newline_only(self):
        sep = '甲' + chr(0x2028) + '乙' + chr(0x85) + '丙' + chr(0x1e) + '丁'
        (self.d / 'outbox.ack.jsonl').write_text(json.dumps({'rid': 'c' * 32, 'ok': True, 'msg': sep}, ensure_ascii=False) + '\n', encoding='utf-8')
        self.assertEqual(self.t.outbox.acked(str(self.d), 'c' * 32)['msg'], sep)


if __name__ == '__main__':
    unittest.main()
