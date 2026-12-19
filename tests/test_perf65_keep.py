"""主控 agy（ACP）常驻进程复用与热池（app/bridge_keep.py + app/agents.py + app/bridge_turns.py）。

Input:  test_accept_flow.Inst 的临时实例；假 agy（ACP JSON-RPC 服务端，支持同一个进程连续多条 session/prompt）和假 agy 的 models/version 探测；
        不连真服务、不跑真的 agy/claude。机器可用内存由测试替身给（不看跑测试的机器）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（perf65-keep）
"""
import json
import os
import queue
import threading
import signal
import subprocess
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import InstBase  # noqa: E402
PY = sys.executable

FAKE = r'''#!__PY__
import json, os, re, sys, uuid, time
D = os.environ.get('FAKE_KEEP_DIR') or os.path.dirname(os.path.abspath(__file__))
os.makedirs(D, exist_ok=True)
a = sys.argv[1:]
def rec(**x):
    x.setdefault('pid', os.getpid()); x.setdefault('at', time.time())
    with open(os.path.join(D, 'calls.jsonl'), 'a') as f: f.write(json.dumps(x, ensure_ascii=False) + '\n')
def mode():
    p = os.path.join(D, 'mode')
    return open(p).read().strip() if os.path.exists(p) else 'text'
if a[:1] == ['--version']:
    print('agy 1.5.25'); sys.exit(0)
if a[:1] == ['--help']:
    print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox acp'); sys.exit(0)
if a == ['models']:
    print('Fetching available models...')
    print('m1\tM1 Test Model')
    sys.exit(0)
if 'acp' in a:
    st = {'model': 'other-model', 'thought_level': 'low', 'mode': 'default'}
    choices = {'model': ['m1', 'other-model'], 'thought_level': ['', 'low', 'medium', 'high', 'xhigh'], 'mode': ['default', 'accept-edits', 'plan']}
    sid = ['']
    def w(o): print(json.dumps(o, ensure_ascii=False), flush=True)
    def note(u): w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid[0], 'update': u}})
    def options():
        return [dict({'id': k, 'name': k, 'type': 'select', 'currentValue': st[k]},
                     options=[{'value': v, 'name': v} for v in vs]) for k, vs in choices.items()]
    for line in sys.stdin:
        try: m = json.loads(line)
        except ValueError: continue
        meth, i, p = m.get('method'), m.get('id'), m.get('params') or {}
        if meth is None: continue
        if meth not in ('session/new', 'session/resume', 'session/load'):
            rec(method=meth, sid=p.get('sessionId'), cwd=os.getcwd(), argv=a)
        if meth == 'initialize':
            w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1, 'agentCapabilities': {
                'loadSession': True, 'sessionCapabilities': {'resume': {}, 'fork': {}}}}})
        elif meth in ('session/new', 'session/resume', 'session/load'):
            sid[0] = (p.get('sessionId') or '') if meth != 'session/new' else 'acp-' + uuid.uuid4().hex[:8]
            try: os.chdir(p.get('cwd') or os.getcwd())
            except OSError: pass
            rec(method=meth, sid=sid[0], cwd=os.getcwd(), argv=a)
            w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': sid[0]} if meth == 'session/new' else {}, configOptions=options())})
        elif meth == 'session/set_config_option':
            k, v = p.get('configId'), p.get('value')
            if k in st and v in choices.get(k, []):
                st[k] = v
                w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
            else:
                w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'Invalid value'}})
        elif meth == 'session/prompt':
            prompt = ''.join(b.get('text') or '' for b in p.get('prompt') or [])
            rec(method='prompt', prompt=prompt, state=dict(st), sid=sid[0], cwd=os.getcwd())
            if mode() == 'badstop':
                w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'refusal', 'usage': {'inputTokens': 1, 'outputTokens': 1}}})
                continue
            marker = prompt.split('MSG:')[1].split()[0] if 'MSG:' in prompt else '?'
            text = 'AGY-REPLY-' + marker
            note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': text}})
            note({'sessionUpdate': 'usage_update', 'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1})
            w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1}}})
        elif meth == 'session/cancel':
            rec(method='cancel', sid=p.get('sessionId'))
    sys.exit(0)
sys.exit(0)
'''.replace('__PY__', PY)


class AgyKeepaliveTest(InstBase):
    KEY = 'p2p:oc_p'

    def setUp(self):
        super().setUp()
        self.b = self.e.b
        self.fake_dir = self.e.fake_state / 'perf65'
        self.fake_dir.mkdir(parents=True, exist_ok=True)
        old = os.environ.get('FAKE_KEEP_DIR')
        os.environ['FAKE_KEEP_DIR'] = str(self.fake_dir)
        self.addCleanup(lambda: os.environ.pop('FAKE_KEEP_DIR', None) if old is None else os.environ.__setitem__('FAKE_KEEP_DIR', old))
        fake = self.e.home / 'fake-agy'
        fake.write_text(FAKE, encoding='utf-8'); fake.chmod(0o755)
        self.fake = fake
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'm1', 'bin': str(fake), 'transport': 'acp'}
        self.t.set_runtime('ctrl', '小王', '测试指定 agy', agent='agy', model='m1', effort='high')
        self.b.stream_claude = self.e.real_stream   # 走真的读流；agy 是下面这个假程序
        real = self.b.tasks.res.snapshot
        self.mem = {'avail': 8 * 1024 ** 3}
        self.b.tasks.res.snapshot = lambda root=None: dict(real(root), avail=self.mem['avail'])
        self.addCleanup(self.b.keep_close_all)
        self.addCleanup(self.reap)

    def reap(self):
        """假 agy 记下的进程都收掉（没杀干净的也不留到别的测试）。"""
        for row in self.rows('prompt'):
            try: os.kill(row['pid'], signal.SIGKILL)
            except OSError: pass

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain(); return ev

    def rows(self, kind=None):
        p = self.fake_dir / 'calls.jsonl'
        all_rows = [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []
        return [x for x in all_rows if kind is None or x.get('method') == kind]

    def sessions(self):
        return [x for x in self.rows() if x.get('method') in ('session/new', 'session/resume', 'session/load')]

    def replies(self): return [c for a, _, c in self.e.sent if a == 'reply']

    def said(self): return '\n'.join(self.replies())

    def gone(self, pid, s=5):
        """pid 已经退出（zombie 也算没了）。"""
        end = time.time() + s
        while time.time() < end:
            try:
                st = open(f'/proc/{pid}/stat').read()
                if st.rpartition(')')[2].split()[0] == 'Z': return True
            except OSError:
                return True
            time.sleep(0.02)
        return False

    def mode(self, name):
        (self.fake_dir / 'mode').write_text(name, encoding='utf-8')

    # ---- 1. 连续两轮复用同一进程 ----
    def test_reuses_warm_acp_process(self):
        b = self.b
        self.say('MSG:one')
        self.assertIn('AGY-REPLY-one', self.said(), self.said())
        first = self.rows('prompt')[-1]
        self.assertEqual([self.KEY], list(b.KEEPS), '主人私聊 agy ACP 进了常驻池')
        self.assertEqual(1, len(self.rows('initialize')), 'initialize 只调一次')
        sess = self.sessions()
        self.assertEqual(['session/new'], [r['method'] for r in sess])
        self.assertEqual(first['sid'], sess[0]['sid'])
        with self.assertLogs(b.log, level='INFO') as logs:
            self.say('MSG:two')
        line = next(x.getMessage() for x in logs.records if 'turn-ms' in x.getMessage())
        self.assertTrue(line.endswith('reuse=1'), f'第二条接着用了常驻进程：{line}')
        self.assertEqual(-1, int(line.split(' init=')[1].split()[0]), '没有起进程，init 段记 -1')
        self.assertIn('AGY-REPLY-two', self.said(), self.said())
        rows = self.rows('prompt')
        self.assertEqual(2, len(rows))
        self.assertEqual(rows[0]['pid'], rows[1]['pid'], '同一个 agy acp 进程接着用')
        self.assertEqual(rows[0]['sid'], rows[1]['sid'], '同一个会话')
        self.assertEqual(1, len(self.rows('initialize')), '第二轮没有重新 initialize')
        self.assertEqual(1, len(self.sessions()), '第二轮没有重新开会话')
        self.assertEqual(rows[0]['sid'], b.sessions[self.KEY]['id'], '会话号更新为新会话号')
        self.assertEqual(2, len(self.replies()))

    def test_reuses_with_default_model_and_effort(self):
        # 只在 /model 里指定了智能体（没指明模型、思考档）：运行时按配置的缺省模型走，不能因为运行时的 model/effort 为空就误判常驻进程过期
        self.t.set_runtime('ctrl', '小王', '只用缺省模型', agent='agy', model='', effort='')
        self.say('MSG:default-one')
        self.say('MSG:default-two')
        rows = self.rows('prompt')
        self.assertEqual(2, len(rows))
        self.assertEqual(rows[0]['pid'], rows[1]['pid'], '缺省模型下同样复用常驻进程')
        self.assertEqual(1, len(self.rows('initialize')))
        self.assertIn('AGY-REPLY-default-two', self.said(), self.said())

    # ---- 1-zombie. 已退出的僵尸/死亡子进程不算残留活进程，但活子进程照常检出 ----
    def test_under_ignores_zombie_descendants_but_still_catches_live_ones(self):
        b = self.b
        k = b.KeepProc({"key": self.KEY, "sid": "s", "cmd": [], "env": {}, "sig": ()})
        k.p = types.SimpleNamespace(pid=424242, poll=lambda: None)
        k.base, k.base_set = {(777, "T0")}, True   # init 时自带的活子进程
        row = lambda state, ppid, start: [state, str(ppid)] + ["0"] * 17 + [start]   # 和 tasks._stat 一样：第 1 项状态，第 2 项父进程号，第 20 项启动时间
        rows = {"777": row("S", 424242, "T0"), "778": row("Z", 424242, "T1"),
                "779": row("Z", 424242, "T2"), "780": row("X", 424242, "T3")}
        g = b.keep_turn.__globals__; real_os, real_stat = g["os"], b.tasks._stat
        g["os"], b.tasks._stat = types.SimpleNamespace(listdir=lambda _p: list(rows)), (lambda pid: rows.get(pid, []))
        self.addCleanup(lambda: (g.__setitem__("os", real_os), setattr(b.tasks, "_stat", real_stat)))
        closed = []
        k.close = lambda why: closed.append(why)
        self.assertEqual(set(), k.left(), 'base 里的活子进程之外只有 Z/X 僵尸：left() 是空集，常驻进程不被误关')
        k._end(None, None)
        self.assertEqual([], closed, '只有僵尸不触发关闭')
        rows["781"] = row("S", 424242, "T4")   # 非 base 的活子进程
        self.assertEqual({(781, "T4")}, k.left(), '非 base 的活子进程立即检出')
        k._end(None, None)
        self.assertEqual(['processes from this turn are still under it'], closed, '有活子进程残留：_end 正常触发关闭')

    # ---- 1a. chat_keepalive_min=0：不进常驻池，每轮一次性进程冷起并凭会话号续接 ----
    def test_keepalive_zero_disables_agy_pool_and_uses_cold_resume(self):
        b = self.b
        b.CHAT_KEEPALIVE_MIN = 0
        self.say('MSG:zero-one')
        self.assertIn('AGY-REPLY-zero-one', self.said(), self.said())
        self.assertEqual({}, b.KEEPS, '常驻关掉：第一轮不进常驻池')
        first = self.rows('prompt')[-1]
        sess = self.sessions()
        self.assertNotIn('--keepalive', sess[0]['argv'], '一次性进程不带 --keepalive')
        self.assertEqual(['session/new'], [r['method'] for r in sess])
        self.assertEqual(first['sid'], sess[0]['sid'])
        self.assertEqual(first['sid'], b.sessions[self.KEY]['id'], '会话号存进会话表')
        with self.assertLogs(b.log, level='INFO') as logs:
            self.say('MSG:zero-two')
        self.assertIn('AGY-REPLY-zero-two', self.said(), self.said())
        line = next(x.getMessage() for x in logs.records if 'turn-ms' in x.getMessage())
        self.assertIn('reuse=0', line, f'第二轮没有复用常驻进程：{line}')
        self.assertNotIn('reuse=1', line, f'第二轮没有走常驻复用：{line}')
        self.assertGreaterEqual(int(line.split(' init=')[1].split()[0]), 0, f'第二轮冷起了一次性进程：{line}')
        self.assertEqual({}, b.KEEPS, '常驻关掉：两轮都不进常驻池')
        rows = self.rows('prompt')
        self.assertEqual(2, len(rows))
        self.assertNotEqual(rows[0]['pid'], rows[1]['pid'], '每轮各起一次性进程')
        sess = self.sessions()
        self.assertEqual(2, len(sess))
        self.assertNotIn('--keepalive', sess[1]['argv'], '第二轮也是一次性进程')
        self.assertEqual(['session/new'], [sess[0]['method']])
        self.assertIn(sess[1]['method'], ('session/resume', 'session/load'), sess)
        self.assertEqual(sess[1]['sid'], sess[0]['sid'], '第二轮带着第一轮的会话号续接')
        self.assertEqual(first['sid'], rows[1]['sid'], '第二轮提示发在续接的会话上')
        self.assertNotEqual(sess[1]['pid'], sess[0]['pid'], '续接由新起的一次性进程完成')
        self.assertEqual(2, len(self.rows('initialize')), '每轮一次性进程各自 initialize')
        self.assertEqual(2, len(self.replies()))

    # ---- 2. settings / 规则 / 模型变化：关旧进程、冷起新进程 ----
    def test_changed_settings_rules_or_model_starts_a_new_process(self):
        b = self.b
        self.say('MSG:first')
        first_pid = self.rows('prompt')[-1]['pid']
        # settings 文件变化
        Path(b.SETTINGS).write_text('{"model": "changed"}', encoding='utf-8')
        self.say('MSG:second')
        second_pid = self.rows('prompt')[-1]['pid']
        self.assertNotEqual(first_pid, second_pid, 'settings 变了：关掉旧的、冷起新的')
        self.assertTrue(self.gone(first_pid), '旧常驻进程关掉了')
        # 规则文件内容变化
        rules_file = Path(self.t.RULES)
        rules_file.write_text(rules_file.read_text(encoding='utf-8') + '\n\n## 追加的规矩\n- 测试用的新规矩。\n', encoding='utf-8')
        self.say('MSG:third')
        third_pid = self.rows('prompt')[-1]['pid']
        self.assertNotEqual(second_pid, third_pid, '规则文件变了：冷起新进程')
        self.assertTrue(self.gone(second_pid), '旧常驻进程关掉了')
        # 模型/思考档变化
        self.t.set_runtime('ctrl', '小王', '测试换思考档', agent='agy', model='m1', effort='medium')
        self.say('MSG:fourth')
        fourth_pid = self.rows('prompt')[-1]['pid']
        self.assertNotEqual(third_pid, fourth_pid, '思考档变了：冷起新进程')
        self.assertTrue(self.gone(third_pid), '旧常驻进程关掉了')
        self.assertEqual('medium', self.rows('prompt')[-1]['state']['thought_level'])
        self.assertEqual(4, len(self.replies()))
        self.assertTrue(all(x[2] for x in self.e.sent if x[0] == 'reply'))

    # ---- 3. 工作区被篡改：fail-closed，旧进程关掉，工作区挪开，下一条新工作区可用 ----
    def test_tampered_workspace_closes_keep_and_fails_closed(self):
        b = self.b
        self.say('MSG:before')
        old_pid = self.rows('prompt')[-1]['pid']
        ws = Path(b.chat_ws(self.KEY))
        (ws / '.agents' / 'rules' / 'yonty-bot.md').write_text('tampered', encoding='utf-8')
        before_prompts = len(self.rows('prompt'))
        self.say('MSG:after-tamper')
        self.assertEqual(before_prompts, len(self.rows('prompt')), '工作区被篡改：这一轮不开工，不发给旧进程')
        self.assertIn('不是服务写的', self.said(), self.said())
        self.assertTrue(self.gone(old_pid), '旧常驻进程立即关掉')
        self.assertEqual({}, b.KEEPS)
        self.assertTrue(list(ws.parent.glob(ws.name + '.bad-*')), '被改过的工作区挪开留证')
        self.say('MSG:next')
        self.assertIn('AGY-REPLY-next', self.said(), self.said())
        self.assertNotEqual(old_pid, self.rows('prompt')[-1]['pid'])
        self.assertEqual([self.KEY], list(b.KEEPS))

    # ---- 4. 群聊 / 同事私聊不进常驻池；/new 关闭常驻进程 ----
    def test_only_owner_private_is_kept_and_new_closes_it(self):
        b = self.b
        self.say('MSG:group', chat='oc_g', chat_type='group')
        self.assertEqual({}, b.KEEPS, '群聊不进常驻池')
        self.say('MSG:mate', sender=A.MATE)
        self.assertEqual({}, b.KEEPS, '同事私聊不进常驻池')
        self.say('MSG:owner')
        self.assertEqual([self.KEY], list(b.KEEPS))
        kept_pid = self.rows('prompt')[-1]['pid']
        self.say('/new')
        self.assertEqual({}, b.KEEPS, '/new 立即收掉常驻进程')
        self.assertTrue(self.gone(kept_pid), '旧常驻进程关掉了')
        self.say('MSG:again')
        self.assertIn('AGY-REPLY-again', self.said())
        self.assertNotEqual(kept_pid, self.rows('prompt')[-1]['pid'], '/new 后冷起新进程')
        self.assertEqual([self.KEY], list(b.KEEPS))
        self.assertIn('AGY-REPLY-again', self.said())

    # ---- 4a. 只读 /status、/model 列表不按缺省智能体误关粘性会话的常驻进程 ----
    def test_readonly_status_and_model_list_keep_sticky_agy_alive(self):
        b = self.b
        # 缺省主控是 agy（没有 /model 显式指定）：先跑一轮，会话粘在 agy 上并建立常驻进程
        self.t.set_runtime('ctrl', '小王', '测试回到缺省', agent='', model='', effort='')
        self.t.T['default_agent'] = 'agy'
        self.say('MSG:sticky-one')
        self.assertIn('AGY-REPLY-sticky-one', self.said(), self.said())
        rows = self.rows('prompt')
        self.assertEqual(1, len(rows))
        pid = rows[0]['pid']
        self.assertEqual([self.KEY], list(b.KEEPS), '主人私聊 agy ACP 进了常驻池')
        keep_pid = b.KEEPS[self.KEY].p.pid
        self.assertTrue(b.KEEPS[self.KEY].alive(), '第一轮结束时常驻进程还在')
        # 缺省智能体换成别的引擎（Claude），但当前主人私聊的会话仍粘在 agy 上
        self.t.T['default_agent'] = 'claude'
        d = self.t.agents.default_for(self.t._me(), 'ctrl_chat')
        self.assertEqual((True, 'claude'), (d.get('ok'), d.get('agent')), d)
        # 只读入口：/status 和 /model（不带参数列清单），走 ctrl_effective(s=None)
        self.say('/status')
        self.assertIn('服务正常。', self.said(), self.said())
        self.say('/model')
        self.assertIn('能选的智能体：', self.said(), self.said())
        self.assertIn('主控：Claude Code', self.said(), self.said())
        self.assertIn(self.KEY, b.KEEPS, '只读查询不按缺省智能体误关常驻进程')
        self.assertTrue(b.KEEPS[self.KEY].alive(), '只读查询后原常驻进程仍在运行')
        self.assertEqual(keep_pid, b.KEEPS[self.KEY].p.pid, '常驻外壳 PID 没被关掉或换掉')
        self.assertFalse(self.gone(keep_pid, s=0.2), '原常驻进程还在跑')
        self.assertFalse(self.gone(pid, s=0.2), '原 agy 会话子进程还在跑')
        # 再发一轮主人私聊：仍复用同一个 PID
        with self.assertLogs(b.log, level='INFO') as logs:
            self.say('MSG:sticky-two')
        line = next(x.getMessage() for x in logs.records if 'turn-ms' in x.getMessage())
        self.assertTrue(line.endswith('reuse=1'), f'粘性会话接着用原常驻进程：{line}')
        self.assertIn('AGY-REPLY-sticky-two', self.said(), self.said())
        rows = self.rows('prompt')
        self.assertEqual(2, len(rows))
        self.assertEqual(pid, rows[-1]['pid'], '第二个主人私聊仍由同一个 agy 进程接')
        self.assertEqual(rows[0]['sid'], rows[-1]['sid'], '仍是同一个会话')
        self.assertEqual(keep_pid, b.KEEPS[self.KEY].p.pid, '常驻外壳仍是同一个 PID')

    # ---- 4a-2. 缺省切回 Claude 后，群聊进入 ctrl_effective 不误关主人私聊粘着的 agy 常驻进程 ----
    def test_group_turn_after_default_switch_keeps_sticky_owner_agy_alive(self):
        b = self.b
        self.t.set_runtime('ctrl', '小王', '测试回到缺省', agent='', model='', effort='')
        self.t.T['default_agent'] = 'agy'
        self.say('MSG:sticky-owner-one')
        self.assertIn('AGY-REPLY-sticky-owner-one', self.said(), self.said())
        first = self.rows('prompt')[-1]
        pid = first['pid']
        self.assertEqual([self.KEY], list(b.KEEPS), '主人私聊 agy ACP 进了常驻池')
        keep_pid = b.KEEPS[self.KEY].p.pid
        self.assertTrue(b.KEEPS[self.KEY].alive(), '第一轮结束时常驻进程还在')
        # 缺省切回 Claude：主人私聊当前会话仍粘在 agy 上，常驻进程还在
        self.t.T['default_agent'] = 'claude'
        d = self.t.agents.default_for(self.t._me(), 'ctrl_chat')
        self.assertEqual((True, 'claude'), (d.get('ok'), d.get('agent')), d)
        # 群聊走一次 ctrl_effective：不能拿群聊自己的 eff（Claude）去扫关主人私聊的 agy 常驻进程
        ev = self.e.ev('MSG:group-after-switch', chat='oc_g', chat_type='group')
        group_sess = b.get_session(b.session_key(ev))
        eff = b.ctrl_effective(group_sess)
        self.assertTrue(eff.get('ok'), eff)
        self.assertEqual('claude', eff['runtime']['agent'], '群聊这一轮按新缺省 Claude')
        self.assertIn(self.KEY, b.KEEPS, '群聊不误关主人私聊粘在 agy 上的常驻进程')
        self.assertTrue(b.KEEPS[self.KEY].alive(), '常驻进程仍在运行')
        self.assertEqual(keep_pid, b.KEEPS[self.KEY].p.pid, '常驻外壳 PID 未变')
        self.assertFalse(self.gone(keep_pid, s=0.2), '原常驻进程还在跑')
        self.assertFalse(self.gone(pid, s=0.2), '原 agy 会话子进程还在跑')
        # 主人私聊再发一句：仍复用同一个 PID（reuse=1）
        with self.assertLogs(b.log, level='INFO') as logs:
            self.say('MSG:sticky-owner-two')
        line = next(x.getMessage() for x in logs.records if 'turn-ms' in x.getMessage())
        self.assertTrue(line.endswith('reuse=1'), f'粘性会话接着用原常驻进程：{line}')
        self.assertIn('AGY-REPLY-sticky-owner-two', self.said(), self.said())
        rows = self.rows('prompt')
        self.assertEqual(2, len(rows))
        self.assertEqual(pid, rows[-1]['pid'], '主人私聊仍由同一个 agy 进程接')
        self.assertEqual(first['sid'], rows[-1]['sid'], '仍是同一个会话')
        self.assertEqual(keep_pid, b.KEEPS[self.KEY].p.pid, '常驻外壳仍是同一个 PID')

    # ---- 4b. /model 换模型/思考档立即收掉旧常驻进程 ----
    def test_model_command_closes_keep_immediately(self):
        b = self.b
        self.say('MSG:before-model')
        old_pid = self.rows('prompt')[-1]['pid']
        self.say('/model 主控 agy medium')
        self.assertIn('下一轮生效', self.said(), self.said())
        self.assertEqual({}, b.KEEPS, '/model 换思考档立即收掉旧常驻进程')
        self.assertTrue(self.gone(old_pid), '旧常驻进程关掉了')
        self.say('MSG:after-model')
        self.assertIn('AGY-REPLY-after-model', self.said(), self.said())
        self.assertNotEqual(old_pid, self.rows('prompt')[-1]['pid'], '换思考档后冷起新进程')
        self.assertEqual('medium', self.rows('prompt')[-1]['state']['thought_level'])
        self.assertEqual([self.KEY], list(b.KEEPS))

    # ---- 5. AgyStream.trouble 立即关闭常驻进程 ----
    def test_stream_trouble_closes_the_keep_process(self):
        b = self.b
        self.mode('badstop')
        self.say('MSG:bad')
        self.assertEqual({}, b.KEEPS, 'AgyStream.trouble：立即关掉常驻进程')
        self.assertEqual([], self.rows('prompt')[1:], '失败的一轮没有留下可复用进程')
        self.assertTrue(self.gone(self.rows('prompt')[0]['pid']))
        self.mode('text')
        self.say('MSG:good')
        self.assertIn('AGY-REPLY-good', self.said(), self.said())
        self.assertEqual([self.KEY], list(b.KEEPS))

    # ---- 6. 回落一次性进程不丢消息 ----
    def test_fallback_one_shot_loses_no_message(self):
        b = self.b
        real = b.KeepProc.start
        calls = []
        def broken(self_):
            calls.append(1); return 'simulated keep start failure'
        with mock.patch.object(b.KeepProc, 'start', broken):
            self.say('MSG:fallback')
        self.assertEqual(1, len(calls), '先试了常驻进程')
        self.assertEqual(1, len(self.replies()), '常驻起不来：回落一次性进程，消息没丢')
        self.assertIn('AGY-REPLY-fallback', self.said(), self.said())
        self.assertEqual({}, b.KEEPS, '没起来的常驻进程不留在池里')
        self.assertEqual(1, len(self.rows('prompt')), '一次性进程照旧跑完这一轮')
        self.say('MSG:after-fallback')
        self.assertIn('AGY-REPLY-after-fallback', self.said())
        self.assertEqual([self.KEY], list(b.KEEPS), '下一条冷起常驻进程')
        self.assertEqual(2, len(self.replies()))

    # ---- 7. Agy._write_ws 幂等保活 + 篡改仍 fail-closed ----
    def test_write_ws_is_idempotent_and_tamper_fails_closed(self):
        ag = self.t.agents.Agy({'transport': 'acp', 'model': 'm1', 'bin': str(self.fake)})
        ws = self.e.home / 'idem-ws'; ws.mkdir()
        manifest = self.e.home / 'idem-ws.agents.json'
        rules_file = self.t.rules_for(role='主控')
        why = ag._write_ws(self.t, str(ws), rules_file, str(manifest))
        self.assertEqual('', why)
        hooks1 = (ws / '.agents' / 'hooks.json').read_bytes()
        digest1 = ag.config_digest
        why = ag._write_ws(self.t, str(ws), rules_file, str(manifest))
        self.assertEqual('', why)
        self.assertEqual(hooks1, (ws / '.agents' / 'hooks.json').read_bytes(), '配置没动：钩子文件原样保留（随机键不重写）')
        self.assertEqual(digest1, ag.config_digest, '配置没动：config_digest 不变，常驻 _sig 命中')
        # 规则外部文件改了：全量重写，digest 变化
        rules2 = self.e.home / 'rules2.md'
        rules2.write_text(Path(rules_file).read_text(encoding='utf-8') + '\n## extra\nhello\n', encoding='utf-8')
        why = ag._write_ws(self.t, str(ws), str(rules2), str(manifest))
        self.assertEqual('', why)
        hooks2 = (ws / '.agents' / 'hooks.json').read_bytes()
        self.assertNotEqual(hooks1, hooks2, '规则改了：全量重写（新钩子名）')
        self.assertNotEqual(digest1, ag.config_digest)
        self.assertEqual((self.t.agents.AGY_RULES_HEAD + rules2.read_text(encoding='utf-8')).encode('utf-8'),
                         (ws / '.agents' / 'rules' / 'yonty-bot.md').read_bytes())
        # 工作区里的配置被篡改：fail-closed，不改写被改过的文件
        tampered = '{"yb-guard-x": {"PreToolUse": []}}'
        (ws / '.agents' / 'hooks.json').write_text(tampered, encoding='utf-8')
        why = ag._write_ws(self.t, str(ws), rules_file, str(manifest))
        self.assertTrue(why, '工作区里的配置被篡改：失败关闭')
        self.assertIn('不是服务写的', why)
        self.assertEqual(tampered, (ws / '.agents' / 'hooks.json').read_text(encoding='utf-8'))

    # ---- 8. 常驻 agy-acp 外壳每轮开始前复查工作区，被改就 ERROR 并退出 ----
    def test_keepalive_shell_rechecks_workspace_before_each_turn(self):
        ag = self.t.agents.Agy({'transport': 'acp', 'model': 'm1', 'bin': str(self.fake)})
        ws = self.e.home / 'direct-ws'; ws.mkdir()
        manifest = self.e.home / 'direct-ws.agents.json'
        why = ag._write_ws(self.t, str(ws), self.t.rules_for(role='主控'), str(manifest))
        self.assertEqual('', why)
        env = dict(os.environ, FAKE_KEEP_DIR=str(self.fake_dir), YB_AGY_WORKSPACE=str(ws), YB_AGY_CONFIG_SHA256=ag.config_digest,
                   YB_HOOK_LOG=str(self.e.home / 'direct-hook.log'), YB_AGY_MODEL='m1', YB_AGY_DENY='')
        def cleanup():
            if p.poll() is None:
                p.kill(); p.wait()
            for h in (p.stdin, p.stdout, p.stderr):
                try: h.close()
                except OSError: pass
        p = subprocess.Popen([sys.executable, self.t.agents.__file__, 'agy-acp', '--bin', str(self.fake), '--model', 'm1', '--effort', 'high', '--keepalive'],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(ws), env=env)
        self.addCleanup(cleanup)
        q = queue.Queue()
        threading.Thread(target=lambda: [q.put(line) for line in p.stdout], daemon=True).start()
        p.stdin.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'MSG:shell-one'}}) + '\n'); p.stdin.flush()
        ev1 = self.read_result(q, 10)
        self.assertEqual('init', ev1[0].get('event'))
        self.assertEqual('SUCCESS', ev1[-1]['result']['status'])
        before = len(self.rows('prompt'))
        (ws / '.agents' / 'rules' / 'yonty-bot.md').write_text('changed-before-next-turn', encoding='utf-8')
        p.stdin.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'MSG:shell-two'}}) + '\n'); p.stdin.flush()
        ev2 = self.read_result(q, 10)
        self.assertEqual('ERROR', ev2[-1]['result']['status'], '工作区被改：下一轮开始前立刻 ERROR，不跑提示')
        self.assertEqual(before, len(self.rows('prompt')), '被污染的进程没有执行第二条提示')
        p.stdin.close()
        self.assertEqual(0, p.wait(timeout=10), 'ERROR 后退出循环并关闭进程')

    def read_result(self, q, timeout):
        events, end = [], time.time() + timeout
        while time.time() < end:
            try: line = q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty: break
            if line == '' or line is None: break
            try: o = json.loads(line)
            except ValueError: continue
            events.append(o)
            if o.get('event') == 'result': return events
        self.fail(f'等不到 agy-acp 的 result 事件（{timeout}s）：{events}')


if __name__ == '__main__':
    unittest.main()
