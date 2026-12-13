"""主控私聊的常驻进程（app/bridge_keep.py）：同一个会话接着用同一个 claude 进程，读流和一轮一个进程是同一份；
身份每轮登记、结束撤销；设置、规则、会话变了冷起；上限、闲置、内存、服务停收掉；程序不认流式输入时退回一轮一个进程、不丢消息。

Input:  test_accept_flow.Inst 的临时实例；claude 换成一个认流式输入的假程序（一次读一行用户消息），流照 2026-12-11 实测的形状：每条消息前来一次 init、
        一步一条回话在流里是 3 个同 id 的 assistant 事件、result 里的 usage 是这一条消息自己的、--max-turns 按每条消息数；
        不连 IM、不调真 Claude。机器可用内存由测试替身给（不看跑测试的机器）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试
"""
import json
import os
import signal
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import InstBase  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, threading, time
if '--version' in sys.argv[1:]:
    print('claude-code 2.1.0'); sys.exit(0)
state, mode, argv = os.environ['FAKE_STATE'], os.environ.get('FAKE_KEEP_MODE', ''), sys.argv[1:]
os.makedirs(state, exist_ok=True)
stream = '--input-format' in argv          # 常驻进程：一次读一行用户消息；不然是一轮一个进程：读到标准输入末尾才有整段提示
sid = argv[argv.index('--session-id') + 1] if '--session-id' in argv else argv[argv.index('--resume') + 1] if '--resume' in argv else ''
limit = int(argv[argv.index('--max-turns') + 1]) if '--max-turns' in argv else 0   # 和真 CLI 一样按每条消息数步，不在进程里累计
def say(o): print(json.dumps(o, ensure_ascii=False), flush=True)
def note(**kw):
    with open(os.path.join(state, 'keep-turns.jsonl'), 'a') as f: f.write(json.dumps(dict(pid=os.getpid(), argv=argv, sid=sid, **kw), ensure_ascii=False) + '\n')
def steps():
    """这一条消息模型要走几步：测试放了 steps-once 文件就按它（只管下一回），不然按 FAKE_KEEP_STEPS。"""
    p = os.path.join(state, 'steps-once')
    if os.path.exists(p): v = int(open(p).read()); os.remove(p); return v
    return int(os.environ.get('FAKE_KEEP_STEPS', '2'))
if argv == ['--kid']:   # 测试里塞进去的、或者这一轮里正常生的子进程：再生一个孙进程，都记下，等着
    c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); note(child=os.getpid(), grand=c.pid, tag=os.environ.get('FAKE_KEEP_TAG', '')); time.sleep(60); sys.exit(0)
kid = [sys.executable, os.path.abspath(__file__), '--kid']   # 子进程都是这个程序自己，只是多一个 --kid
if mode == 'inject':   # 起进程时就自带的（MCP 服务器这些），和等口令生子的一个线程
    c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); note(base=c.pid)
    fifo = os.path.join(state, 'spawn.fifo')
    if not os.path.exists(fifo): os.mkfifo(fifo)
    def watch():   # 测试打开一回管道的写端，就生一个子进程（FAKE_KEEP_TAG=late）
        while True:
            try:
                with open(fifo, 'rb'): pass
                subprocess.Popen(kid, env=dict(os.environ, FAKE_KEEP_TAG='late'))
            except Exception as e: note(watch_error=str(e))
    threading.Thread(target=watch, daemon=True).start()
own = os.path.join(state, 'own-once')   # 测试放了 own-once：init 之后这一轮里生一个子进程（它再生孙进程），然后等测试放 go-on（最多 5 秒），只管一回
n = 0
for line in sys.stdin if stream else [sys.stdin.read()]:
    text = json.loads(line)['message']['content'] if stream else line
    need = steps()
    n += 1
    note(n=n, text=text, steps=need, env={k: v for k, v in os.environ.items() if k.startswith('FCB')})
    hold = os.path.join(state, 'hold-once')   # 测试放了 hold-once 文件：这一条消息记下以后先不办，等测试放 go-on（最多 5 秒），只管一回
    if os.path.exists(hold):
        os.remove(hold); end = time.time() + 5
        while not os.path.exists(os.path.join(state, 'go-on')) and time.time() < end: time.sleep(0.02)
    if os.path.exists(os.path.join(state, 'die-once')):   # 写进去、一个字没说进程就断了（测试放下这个文件、只断一回）
        os.remove(os.path.join(state, 'die-once')); sys.exit(0)
    if stream and mode == 'silent' and n == 1: time.sleep(60)   # 收到消息不吭声（不认流式输入的程序就是这个样子）
    say({'type': 'system', 'subtype': 'init', 'model': 'fake-keep'})   # 每条消息前都来一次 init
    if mode == 'child':
        time.sleep(0.3)   # init 之后这一轮里才起的
        c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); note(child=c.pid)
    if os.path.exists(own):
        os.remove(own); time.sleep(0.3); subprocess.Popen(kid, env=dict(os.environ, FAKE_KEEP_TAG='own'))
        end = time.time() + 5
        while not os.path.exists(os.path.join(state, 'go-on')) and time.time() < end: time.sleep(0.02)
    if mode == 'hang' and n == 1:
        say({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '半截'}}}); time.sleep(60)
    used = {'input_tokens': 1000 * n, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0, 'output_tokens': 5 * n}   # result 里的用量是这一条消息自己的
    if mode == 'late-child' and n == 1 and '--session-id' in argv:   # 结果发出去以后这一轮才起、还留着的进程（服务收尾那一眼还没起）；只有新会话冷起的头一个进程会这样
        say({'type': 'result', 'result': '回了', 'is_error': False, 'session_id': sid, 'usage': used})
        time.sleep(0.3); c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); note(child=c.pid); continue
    if limit and need > limit:   # 这一条的步数不够：报 error_max_turns，进程还活着
        say({'type': 'result', 'subtype': 'error_max_turns', 'is_error': True, 'result': '步数用完了', 'num_turns': limit + 1, 'session_id': sid,
             'total_cost_usd': 0.5 * n, 'usage': used}); continue
    say({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '回'}}})
    for i in range(need):   # 一步一条回话：文字加两个工具调用，在流里是 3 个同 id 的 assistant 事件，usage 相同，output_tokens 是半截数
        mid, u = 'msg_%d_%d' % (n, i), {'input_tokens': n, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0, 'output_tokens': 10 * n}
        for k, part in enumerate(('text', 'tool_use', 'tool_use')):
            say({'type': 'assistant', 'message': {'id': mid, 'role': 'assistant', 'content': [{'type': part, 'id': mid + str(k), 'name': 'Read', 'input': {}, 'text': '好'}], 'usage': u}})
        say({'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': mid + str(k), 'content': '好'} for k in (1, 2)]}})
    say({'type': 'result', 'result': '回了', 'is_error': False, 'session_id': sid, 'total_cost_usd': 0.5 * n, 'usage': used})
'''

EOF_FAKE = r'''#!/usr/bin/env python3
import json, os, sys
prompt = sys.stdin.read()
os.makedirs(os.environ['FAKE_STATE'], exist_ok=True)
with open(os.path.join(os.environ['FAKE_STATE'], 'keep-turns.jsonl'), 'a') as f: f.write(json.dumps({'pid': os.getpid(), 'argv': sys.argv[1:], 'text': prompt}) + '\n')
print(json.dumps({'type': 'system', 'subtype': 'init'}), flush=True)
print(json.dumps({'type': 'result', 'result': '回了', 'is_error': False, 'session_id': 's-eof'}), flush=True)
'''


class ChatKeepTest(InstBase):
    KEY = 'p2p:oc_p'

    def setUp(self):
        super().setUp()
        b = self.b = self.e.b
        b.stream_claude = self.e.real_stream   # 走真的读流；claude 是下面这个假程序
        self.program(FAKE)
        real = b.tasks.res.snapshot
        self.mem = {'avail': 8 * 1024 ** 3}   # 机器可用内存（字节，同 resources.snapshot()["avail"]）：测试替身给，不看跑测试的机器
        b.tasks.res.snapshot = lambda root=None: dict(real(root), avail=self.mem['avail'])
        self.old_mode = {k: os.environ.get(k) for k in ('FAKE_KEEP_MODE', 'FAKE_KEEP_STEPS')}
        self.addCleanup(self.restore); self.addCleanup(b.keep_close_all); self.addCleanup(self.reap_kids)

    def restore(self):
        for k, v in self.old_mode.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def reap_kids(self):
        """假程序记下的子进程都收掉（没杀干净的也不留到别的测试）。"""
        for x in self.turns():
            for k in ('child', 'grand', 'base'):
                if x.get(k) and not self.dead(x[k]):
                    try: os.kill(x[k], signal.SIGKILL)
                    except ProcessLookupError: pass

    def wait_child(self, text):
        """办 text 这一条的进程留下的子进程：等到它记下了（结果发出去 0.3 秒后才起）。"""
        pid = next(x['pid'] for x in self.turns() if 'text' in x and text in x['text'])
        end = time.monotonic() + 5
        while not any('child' in x and x['pid'] == pid for x in self.turns()) and time.monotonic() < end: time.sleep(0.02)
        return next(x for x in self.turns() if 'child' in x and x['pid'] == pid)

    def gone(self, pid, s=3):
        """最多等 s 秒进程真的没了（连后代一起杀了以后，子进程要等 init 收尸）。"""
        end = time.monotonic() + s
        while not self.dead(pid) and time.monotonic() < end: time.sleep(0.02)
        return self.dead(pid)

    def program(self, text):
        (self.e.bin / 'claude').write_text(text, encoding='utf-8'); (self.e.bin / 'claude').chmod(0o755)

    def mode(self, **env):
        for k, v in env.items(): os.environ[k] = v

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain(); return ev

    def turns(self):
        """假程序记下的每一次调用。"""
        p = self.e.fake_state / 'keep-turns.jsonl'
        return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def replies(self): return [x[2] for x in self.e.sent if x[0] == 'reply']

    @staticmethod
    def dead(pid):
        try: os.kill(pid, 0); return False
        except ProcessLookupError: return True

    def test_owner_private_chat_keeps_one_process_for_the_same_session(self):
        self.say('第一句'); self.say('第二句')
        rows = self.turns()
        self.assertEqual(2, len(self.replies())); self.assertEqual(['第一句', '第二句'], [x['text'].split("外部输入）---\n")[1].split("\n")[0] for x in rows])
        self.assertEqual(2, len(rows)); self.assertEqual(rows[0]['pid'], rows[1]['pid'], '同一个会话接着用同一个进程')
        first, second = rows[0]['argv'], rows[1]['argv']
        self.assertEqual('stream-json', first[first.index('--input-format') + 1], '常驻进程认流式输入')
        self.assertEqual(['--max-turns', str(self.b.CHAT_MAX_TURNS), '--input-format', 'stream-json'], first[-4:], '命令行和一轮一个进程的一样带 --max-turns（CLI 按每条消息数步），只多 --input-format stream-json')
        self.assertEqual(1, second.count('--input-format'))
        self.assertEqual(rows[0]['argv'], second, '第二条没有另起进程：记下的还是同一个进程的命令行')
        self.assertEqual(rows[0]['sid'], rows[1]['sid'])
        for k in ('FCB_HOP', 'FCB_SESSION_KEY', 'FCB_BOX', 'FCB_YIELD'): self.assertNotIn(k, rows[0]['env'], f'{k} 每轮会变，不进进程的环境变量')
        self.assertEqual(('1', '1'), (rows[0]['env']['FCB_OWNER'], rows[0]['env']['FCB_PRIVATE']))
        self.assertNotIn(rows[0]['pid'], self.b.GRANTS, '两轮之间这个进程没有身份')
        self.assertEqual([self.KEY], list(self.b.KEEPS))
        self.assertTrue(self.b.KEEPS[self.KEY].alive())
        with self.assertLogs(self.b.log, level='INFO') as logs: self.say('第三句')
        line = next(x.getMessage() for x in logs.records if 'turn-ms' in x.getMessage())
        self.assertTrue(line.endswith('reuse=1'), f'第三条接着用了常驻进程：{line}')
        self.assertEqual(-1, int(line.split(' init=')[1].split()[0]), '没有起进程，这一段记 -1')

    def test_identity_is_registered_at_turn_start_and_revoked_at_turn_end(self):
        b, grants, pid_of = self.b, [], {}
        real = b.grant
        def grant(pid, info): grants.append((pid, dict(info))); pid_of['p'] = pid; return real(pid, info)
        b.grant = grant
        self.say('第一句')
        self.say('第二句')
        s = b.sessions[self.KEY]
        b.run_claude(self.KEY, s, '投递叫起的', True, True, 'oc_p', quiet=True, hop=2)   # 投递叫起的一轮：第几跳是 2，还是同一个进程
        pid = pid_of['p']
        self.assertEqual([self.KEY] * 3, [g[1]['key'] for g in grants], '每轮开始都登记到同一个进程号上')
        self.assertEqual([0, 0, 2], [g[1]['hop'] for g in grants], '第几跳跟着这一轮走')
        self.assertEqual([pid] * 3, [g[0] for g in grants])
        self.assertNotIn(pid, b.GRANTS, '一轮结束就撤销')
        self.assertEqual(2, len(self.replies())); self.assertIn('投递叫起的', self.turns()[-1]['text'])

    def test_usage_is_what_the_cli_reported_for_this_message(self):
        """一条回话在流里是 3 个同 id 的 assistant 事件，事件里的用量是半截数：服务不数事件，用量按 CLI 在 result 里报的，是这一条消息自己的。"""
        self.say('第一句')
        self.assertEqual(1000 + 5 * 5, self.b.sessions[self.KEY]['cost'], '第一条消息：result 里的输入 1000、输出 5 折成的当量，不是两个回话 6 个事件加起来的')
        self.say('第二句')
        self.assertEqual([2, 2], [x['steps'] for x in self.turns()], '每条消息 2 步，各拆成 3 个事件')
        self.assertEqual(2000 + 5 * 10, self.b.sessions[self.KEY]['cost'], '第二条消息：result 里的用量是这一条自己的，不是进程里累计的')

    def test_changed_settings_rules_or_session_start_a_new_process(self):
        self.say('第一句'); old = self.turns()[0]['pid']
        (self.e.inst / 'claude-settings.json').write_text('{"model": "changed"}', encoding='utf-8')   # 设置文件变了
        self.say('第二句')
        self.assertNotEqual(old, self.turns()[-1]['pid'], '设置变了关掉旧的、冷起'); self.assertTrue(self.dead(old))
        second = self.turns()[-1]['pid']
        self.say('/new')   # 会话换新：旧会话的进程收掉
        self.b.keep_sweep()
        self.assertTrue(self.dead(second)); self.assertEqual({}, self.b.KEEPS)
        self.say('第三句')
        self.assertNotIn(self.turns()[-1]['pid'], (old, second))
        self.assertEqual(4, len(self.replies())); self.assertIn('第三句', self.turns()[-1]['text'])

    def test_switch_off_or_low_memory_keeps_one_process_per_turn(self):
        b = self.b
        b.CHAT_KEEPALIVE_MIN = 0
        self.say('甲'); self.say('乙')
        rows = self.turns()
        self.assertNotEqual(rows[0]['pid'], rows[1]['pid']); self.assertNotIn('--input-format', rows[0]['argv'])
        self.assertIn('--max-turns', rows[0]['argv'], '一轮一个进程照旧让 CLI 数步')
        b.CHAT_KEEPALIVE_MIN, b.keep_banned[0] = 15, 0
        self.mem['avail'] = 1024 ** 3   # 可用内存 1GB
        self.say('丙')
        self.assertNotIn('--input-format', self.turns()[-1]['argv'], '内存不足不留常驻进程')
        self.mem['avail'] = 8 * 1024 ** 3
        self.say('丁'); pid = self.turns()[-1]['pid']
        self.assertEqual(1, len(b.KEEPS))
        self.mem['avail'] = 1024 ** 3
        b.keep_sweep()
        self.assertEqual({}, b.KEEPS, '留着以后内存掉到 2GB 以下：巡检收掉'); self.assertTrue(self.dead(pid))
        self.assertEqual(4, len(self.replies()))

    def test_the_memory_line_is_really_2gb(self):
        """内存线是 2GB：resources.snapshot()["avail"] 已经是字节，不再乘 1024（乘了这条线就成了 2TB）。可用 1.5GB 不留，2.5GB 留。"""
        b, gb = self.b, 1024 ** 3
        self.mem['avail'] = int(1.5 * gb)
        self.assertFalse(b.keep_on(), '可用 1.5GB：低于 2GB 不留')
        self.say('甲')
        self.assertNotIn('--input-format', self.turns()[-1]['argv'], '1.5GB：按一轮一个进程')
        self.mem['avail'] = int(2.5 * gb)
        self.assertTrue(b.keep_on(), '可用 2.5GB：留')
        self.say('乙'); pid = self.turns()[-1]['pid']
        self.assertIn('--input-format', self.turns()[-1]['argv'], '2.5GB：常驻进程'); self.assertFalse(self.dead(pid))
        self.mem['avail'] = int(1.5 * gb)
        b.keep_sweep()
        self.assertTrue(self.dead(pid), '留着以后掉到 1.5GB：巡检收掉'); self.assertEqual({}, b.KEEPS)
        self.mem['avail'] = int(2.5 * gb)
        self.say('丙'); pid = self.turns()[-1]['pid']
        self.assertIn('--input-format', self.turns()[-1]['argv'])
        b.keep_sweep()
        self.assertFalse(self.dead(pid), '2.5GB：巡检不收'); self.assertEqual([self.KEY], list(b.KEEPS))
        self.assertEqual(3, len(self.replies()))

    def test_idle_service_stop_and_close_all_collect_it(self):
        b = self.b
        self.say('甲'); pid = self.turns()[0]['pid']
        b.keep_sweep(time.time() + 14 * 60)
        self.assertFalse(self.dead(pid), '没到 chat_keepalive_min 不收')
        b.keep_sweep(time.time() + 15 * 60)
        self.assertEqual({}, b.KEEPS, '闲置到点收掉，下一条按 --resume 冷起'); self.assertTrue(self.dead(pid))
        self.say('乙'); pid = self.turns()[-1]['pid']
        self.assertIn('--resume', self.turns()[-1]['argv'])
        b.STOPPING.set(); b.keep_sweep()
        self.assertEqual({}, b.KEEPS, '服务在停：收掉，不留孤儿'); self.assertTrue(self.dead(pid))
        b.STOPPING.clear()
        self.say('丙'); pid = self.turns()[-1]['pid']
        b.keep_close_all()
        self.assertEqual({}, b.KEEPS); self.assertTrue(self.dead(pid))

    def test_only_the_owner_private_chat_is_kept(self):
        self.say('群里的', chat='oc_g', chat_type='group'); self.say('同事的', sender=A.MATE)
        rows = self.turns()
        self.assertEqual(2, len(rows))
        self.assertTrue(all('--input-format' not in x['argv'] for x in rows), '群聊、同事私聊照旧一轮一个进程')
        self.assertNotEqual(rows[0]['pid'], rows[1]['pid']); self.assertEqual({}, self.b.KEEPS)

    def test_at_most_two_processes_and_the_longest_idle_one_goes_first(self):
        b = self.b
        b.sessions['p2p:two'] = {'id': 'sess-two', 'started': True, 'last': time.time(), 'ctx_ids': []}
        b.sessions['p2p:three'] = {'id': 'sess-three', 'started': True, 'last': time.time(), 'ctx_ids': []}
        self.say('甲'); a = self.turns()[-1]['pid']
        b.run_claude('p2p:two', b.sessions['p2p:two'], '另一个私聊', True, True, 'two', quiet=True)
        b.run_claude('p2p:three', b.sessions['p2p:three'], '第三个私聊', True, True, 'three', quiet=True)
        self.assertEqual({'p2p:two', 'p2p:three'}, set(b.KEEPS), '全实例最多两个：最久没用的那个让位')
        self.assertTrue(self.dead(a))
        self.assertIn('--input-format', self.turns()[-1]['argv'], '第三个私聊的轮也是常驻进程')
        self.assertEqual(3, len(self.turns()), '三个会话各起了一个进程，没有谁的轮被重跑')

    def test_program_that_waits_for_eof_still_gets_every_message_answered(self):
        """不认流式输入的程序（读到标准输入末尾才开工）：写进消息后一行不吐，就关掉它、这条按一轮一个进程重跑，之后不再等。"""
        self.program(EOF_FAKE)
        g = self.b.keep_turn.__globals__
        old = g['KEEP_HELLO']; g['KEEP_HELLO'] = 0.5
        try:
            self.say('甲')
            self.assertEqual(1, len(self.replies()), '这条消息没丢')
            self.assertGreater(self.b.keep_banned[0], time.time(), '认出来了：一段时间内不再试常驻')
            used_keep = []
            real_keep_turn = self.b.keep_turn
            def spy_keep_turn(*args, **kwargs):
                used_keep.append(args)
                return real_keep_turn(*args, **kwargs)
            self.b.keep_turn = spy_keep_turn
            try: self.say('乙')
            finally: self.b.keep_turn = real_keep_turn
            self.assertEqual([], used_keep, '禁用期里下一条不再进常驻等待分支')
            self.assertEqual(2, len(self.replies()))
            rows = self.turns()
            self.assertTrue(all('--input-format' not in x['argv'] for x in rows)); self.assertNotEqual(rows[0]['pid'], rows[1]['pid'])
            self.assertEqual({}, self.b.KEEPS)
        finally: g['KEEP_HELLO'] = old

    def test_process_dying_while_idle_or_right_after_the_message_costs_only_a_cold_start(self):
        self.say('甲'); first = self.turns()[0]['pid']
        os.kill(first, signal.SIGKILL)   # 等的时候死了
        self.say('乙')
        self.assertEqual(2, len(self.replies())); second = self.turns()[-1]['pid']
        self.assertNotEqual(first, second); self.assertIn('--resume', self.turns()[-1]['argv'], '下一条冷起接着原会话')
        (self.e.fake_state / 'die-once').write_text('x', encoding='utf-8')
        self.say('丙')   # 写进去、模型没说话进程就断了：这条按没接下重跑
        self.assertEqual(3, len(self.replies()))
        last = self.turns()[-2:]
        self.assertTrue(all('丙' in x['text'] for x in last) and [second, self.turns()[-1]['pid']] == [x['pid'] for x in last], '丙先写进常驻进程（没接下），再按一轮一个进程重跑')
        self.assertNotEqual(second, self.turns()[-1]['pid'])

    def test_processes_left_under_it_after_a_turn_close_it(self):
        """一轮跑完它下面还挂着这一轮留下的进程：关掉它，下一条冷起（一轮一个进程时那些进程这时已经没了身份）。"""
        self.mode(FAKE_KEEP_MODE='child')
        self.say('甲')
        row = self.turns()[-1]; self.addCleanup(lambda: os.kill(row['child'], signal.SIGKILL))
        self.assertTrue(self.dead(row['pid']), '常驻进程关掉了'); self.assertNotIn(row['pid'], self.b.GRANTS, '它留下的进程没了身份')
        self.assertEqual({}, self.b.KEEPS)
        self.say('乙')
        self.assertNotEqual(row['pid'], self.turns()[-1]['pid'])

    def test_process_spawned_after_the_turn_end_check_never_gets_the_next_turns_identity(self):
        """上一轮收尾那一眼之后它才生的子进程：下一条照旧接着用这个进程，登记按“登记那一刻”算，子进程领不到这一轮的身份和收件格。
        这一轮跑完它还挂在下面：常驻进程关掉（它没了身份，不一定跟着死），再下一条冷起。"""
        b = self.b
        self.mode(FAKE_KEEP_MODE='late-child')
        self.say('甲'); row = self.wait_child('甲'); child = row['child']
        self.assertFalse(self.dead(child)); self.assertIsNone(b.ident_of(child), '两轮之间没有身份'); self.assertIsNone(b.box_of(child))
        (self.e.fake_state / 'hold-once').write_text('x', encoding='utf-8')   # 乙 这一条记下以后先不办
        ev = self.e.ev('乙'); b.enqueue(self.KEY, ev)
        end = time.monotonic() + 5
        while not any('text' in x and '乙' in x['text'] for x in self.turns()) and time.monotonic() < end: time.sleep(0.02)
        second = next(x for x in self.turns() if 'text' in x and '乙' in x['text'])
        self.assertEqual((row['pid'], row['pid']), (second['pid'], b.KEEPS[self.KEY].p.pid), '登记之前没查出它：乙 还是交给这个进程')
        self.assertIn(row['pid'], b.GRANTS, '乙 这一轮正跑着：跑它的进程登记着')
        self.assertIsNone(b.ident_of(child), '上一轮留下的子进程认不出身份')
        self.assertIsNone(b.box_of(child), '也认不出收件格')
        (self.e.fake_state / 'go-on').write_text('x', encoding='utf-8')
        self.e.drain()
        self.assertEqual(2, len(self.replies()))
        self.assertTrue(self.dead(row['pid']), '乙 跑完它还挂在下面：常驻进程关掉')
        self.assertNotIn(row['pid'], b.GRANTS); self.assertEqual({}, b.KEEPS); self.assertIsNone(b.ident_of(child), '乙 跑完它还是没有身份')
        self.say('丙'); third = self.turns()[-1]
        self.assertNotIn(third['pid'], (row['pid'],)); self.assertIn('--resume', third['argv'], '再下一条按同一条路冷起')
        self.assertEqual(3, len(self.replies()))

    def test_process_spawned_after_the_last_check_and_before_the_registration_never_gets_this_turns_identity(self):
        """收尾那一眼之后、这一轮登记之前才生出来的子进程（查完和登记之间，用注入点塞进去，不靠睡）：登记带 since 和 base，
        它和它再生的孙进程都认不出这一轮的身份和收件格；这一轮登记之后 claude 正常生的子进程、孙进程，和 init 时自带的（base）认得出。"""
        b = self.b
        self.mode(FAKE_KEEP_MODE='inject')
        self.say('甲'); first = next(x for x in self.turns() if 'text' in x and '甲' in x['text']); base = next(x['base'] for x in self.turns() if 'base' in x)
        self.assertIn(base, {p for p, _ in b.KEEPS[self.KEY].base}, 'init 时自带的记进了 base')
        (self.e.fake_state / 'own-once').write_text('x', encoding='utf-8')   # 乙 这一条 init 之后正常生一个子进程（它再生孙进程），然后等 go-on
        # 收尾那一眼之后、乙 开跑（登记）之前生一个子进程：先后靠事件顺序钉死——等它记下、再等启动后滴答越过它的启动时间，
        # 登记那一刻的 since 就必定严格晚于它（原来在登记回调里现生，since 先算好、生子在后，同一滴答才算"之前"，差一个滴答就红）
        n0 = len(self.turns())
        with open(self.e.fake_state / 'spawn.fifo', 'wb'): pass
        end = time.monotonic() + 5
        while len(self.turns()) == n0 and time.monotonic() < end: time.sleep(0.01)
        late = [x for x in self.turns()[n0:] if x.get('tag') == 'late']
        self.assertEqual(1, len(late), '子进程是在乙 开跑之前生的')
        bt = b.keep_turn.__globals__['_boot_ticks']
        child_start = int(b.tasks._stat(late[0]['child'])[19])
        end = time.monotonic() + 5
        while bt() <= child_start and time.monotonic() < end: time.sleep(0.005)   # 最多一两个滴答（约 10ms 一格）：建立严格的先后，不是放宽阈值
        self.assertGreater(bt(), child_start, '登记之前滴答已越过子进程的启动时间')
        real, calls = b.grant, []
        def grant(pid, info):
            calls.append(pid)
            return real(pid, info)
        b.grant = grant
        ev = self.e.ev('乙'); b.enqueue(self.KEY, ev)
        end = time.monotonic() + 5
        while not any(x.get('tag') == 'own' for x in self.turns()) and time.monotonic() < end: time.sleep(0.02)
        self.assertEqual([first['pid']], calls, '乙 接着用甲 那个进程')
        self.assertIn(first['pid'], b.GRANTS, '乙 这一轮正跑着：跑它的进程登记着')
        own = next(x for x in self.turns() if x.get('tag') == 'own')
        k = b.GRANTS[first['pid']][1]
        self.assertLessEqual(int(b.tasks._stat(late[0]['child'])[19]), k['since'], '它不晚于登记启动（同一个滴答里也算之前）')
        self.assertIn((base, b.tasks._stat(base)[19]), k['base'])
        for pid, ok in ((late[0]['child'], False), (late[0]['grand'], False), (own['child'], True), (own['grand'], True), (base, True)):
            self.assertEqual(ok, b.ident_of(pid) is not None, f'{pid} 认不认得出身份'); self.assertEqual(ok, b.box_of(pid) is not None, f'{pid} 认不认得出收件格')
        self.assertEqual([self.KEY] * 3, [b.ident_of(x)['key'] for x in (own['child'], own['grand'], base)], '这一轮正常生的和 init 自带的：按这一轮的会话认')
        tok = b.box_of(base); self.assertIn(tok, b.BOXES, '收件格是乙 这一轮的')
        self.assertEqual([tok] * 3, [b.box_of(x) for x in (own['child'], own['grand'], base)])
        (self.e.fake_state / 'go-on').write_text('x', encoding='utf-8')
        self.e.drain()
        self.assertEqual(2, len(self.replies()))
        self.assertTrue(self.dead(first['pid']), '乙 跑完它底下还挂着进程：常驻进程关掉'); self.assertNotIn(first['pid'], b.GRANTS); self.assertEqual({}, b.KEEPS)
        self.assertTrue(all(b.ident_of(x) is None and b.box_of(x) is None for x in (late[0]['child'], late[0]['grand'], own['child'], own['grand'])), '乙 收尾以后它们都没有身份')

    def test_identity_follows_the_registration_moment_and_what_init_brought(self):
        """登记带 since（登记那一刻的启动后时钟滴答）和 base（init 时自带的进程，进程号加启动时间）：从来访进程到常驻进程之间的每一个进程
        都得启动时间严格晚于 since，或者在 base 里；有一个不是、或者查不到启动时间，就当没找到。一轮一个进程的登记没有 since，照旧只认进程号加启动时间。"""
        b, K = self.b, 424242   # 常驻进程
        def facts(*chain): return {"cgroup": "", "ancestors": [p for p, _ in chain] + [K], "starts": {K: "50", **dict(chain)}}   # 来访进程在头，启动时间写 "" 是查不到
        b.GRANTS[K] = ("50", {"key": self.KEY, "hop": 1, "box": "tok", "since": 1000, "base": {(7, "900"), (8, "900")}})
        self.addCleanup(b.GRANTS.pop, K, None)
        yes = lambda f: (b.ident_of(900, f), b.box_of(900, f))
        self.assertEqual(({"type": "ctrl", "ref": "主控", "label": "主控", "key": self.KEY, "owner": False, "hop": 1}, "tok"), yes(facts((900, "1001"))), '登记之后才启动的')
        for chain in (((900, "1000"),), ((900, "999"),), ((900, "1001"), (901, "999")), ((900, "1201"), (901, "1200"), (902, "900")),
                      ((900, "1201"), (7, "901")), ((900, "1201"), (77, "900")), ((900, ""),), ((900, "1201"), (901, ""))):
            with self.subTest(chain=chain):
                f = facts(*chain)
                self.assertEqual((None, None), (b.ident_of(900, f), b.box_of(900, f)), '严格晚于 since 或在 base 里：差一个滴答、上一轮留下的进程后面再生的、只有进程号对得上 base 的、查不到启动时间，都不行')
        self.assertEqual(("tok", {"type": "ctrl", "key": self.KEY, "owner": False, "hop": 1, "ref": "主控", "label": "主控"}),
                         (b.box_of(900, facts((900, "1201"), (8, "900"))), b.ident_of(900, facts((900, "1201"), (7, "900")))), 'base 里的进程（按进程号加启动时间）后面再生的是这一轮的')
        b.GRANTS[K] = ("50", {"key": self.KEY, "hop": 0, "box": "tok"})
        self.assertEqual(({"type": "ctrl", "key": self.KEY, "owner": False, "hop": 0, "ref": "主控", "label": "主控"}, "tok"), yes(facts((900, "3"))), '一轮一个进程的登记没有 since：照旧')

    def test_what_init_brought_is_matched_by_pid_and_start_time(self):
        """init 时自带的那些（base）按“进程号加启动时间”认：它退了、进程号被后来留下的进程复用了，不算自带的。"""
        b = self.b
        k = b.KeepProc({"key": self.KEY, "sid": "s", "cmd": [], "env": {}, "sig": ()})
        k.p = types.SimpleNamespace(pid=424242, poll=lambda: None); k.base, k.base_set = {(777, "T0"), (778, "T0")}, True   # init 那一刻 777、778 是自带的
        row = lambda ppid, start: ["S", str(ppid)] + ["0"] * 17 + [start]   # 和 tasks._stat 一样：第 2 项是父进程号，第 20 项是启动时间
        rows = {"777": row(424242, "T1"), "778": row(424242, "T0")}   # 777 的进程号被别的进程复用了（启动时间变了），778 还是原来那个
        g = b.keep_turn.__globals__; real_os, real_stat = g["os"], b.tasks._stat
        g["os"], b.tasks._stat = types.SimpleNamespace(listdir=lambda _p: list(rows)), (lambda pid: rows.get(pid, []))
        self.addCleanup(lambda: (g.__setitem__("os", real_os), setattr(b.tasks, "_stat", real_stat)))
        self.assertEqual({(777, "T1")}, k.left(), '进程号复用不算自带的；778 还是原来那个进程，算')
        k.base = {(777, "T1"), (778, "T0")}
        self.assertEqual(set(), k.left(), '进程号加启动时间都对得上才算')

    def test_the_cli_counts_max_turns_per_message_and_the_handoff_runs_on_its_own_process(self):
        """步数由 CLI 按每条消息数：一个进程连着四条消息、每条 2 步（各拆成 3 个事件）都没超 --max-turns 3，四条都在同一个进程里；
        第五条要 5 步，它报 error_max_turns：常驻进程关掉，收尾另起一个进程接着这个会话；第六条冷起接着聊。"""
        b = self.b
        b.CHAT_MAX_TURNS = 3
        for t in '一二三四': self.say(t)
        rows = self.turns()
        self.assertEqual([rows[0]['pid']] * 4, [x['pid'] for x in rows], '每条 2 步没超 --max-turns 3：步数不在进程里累计，也不按事件数')
        self.assertEqual(4, len(self.replies()))
        (self.e.fake_state / 'steps-once').write_text('5', encoding='utf-8')   # 第五条要 5 步
        self.say('五')
        rows = self.turns()
        self.assertEqual(6, len(rows), '第五条写进了常驻进程，收尾另起一个进程')
        self.assertEqual(rows[0]['pid'], rows[4]['pid'])
        handoff = rows[5]['argv']
        self.assertEqual(['--max-turns', '4', '--resume'], [handoff[handoff.index('--max-turns')], handoff[handoff.index('--max-turns') + 1], handoff[handoff.index('--resume')]])
        self.assertNotIn('--input-format', handoff)
        self.assertEqual(rows[0]['sid'], rows[5]['sid'], '收尾接着同一个会话')
        self.assertIn('dispatch', rows[5]['text'])
        self.assertTrue(self.dead(rows[0]['pid']), '报了步数用完：常驻进程关掉了'); self.assertEqual({}, b.KEEPS)
        self.assertEqual(5, len(self.replies()))
        self.say('六')
        sixth = self.turns()[6]
        self.assertNotIn(sixth['pid'], (rows[0]['pid'], rows[5]['pid']), '收尾以后下一条冷起')
        self.assertEqual(['--resume', rows[0]['sid']], [sixth['argv'][sixth['argv'].index('--resume')], sixth['argv'][sixth['argv'].index('--resume') + 1]], '冷起按 --resume 接着原来的会话聊')
        self.assertIn('--input-format', sixth['argv'])
        self.assertEqual(6, len(self.replies())); self.assertEqual([self.KEY], list(b.KEEPS), '冷起的那个留着')

    def test_cancel_kills_the_whole_tree_and_the_next_turn_starts_cold(self):
        b = self.b
        self.say('甲'); first = self.turns()[0]['pid']
        self.mode(FAKE_KEEP_MODE='hang')
        ev = self.e.ev('乙'); b.enqueue(self.KEY, ev)
        end = time.monotonic() + 5
        while len(self.turns()) < 2 and time.monotonic() < end: time.sleep(0.02)
        b.cancel_turn(b.ACTIVE[ev['message_id']])
        self.e.drain()
        self.assertTrue(self.dead(first), '中止照旧杀掉整个进程组')
        self.mode(FAKE_KEEP_MODE='')
        self.say('丙')
        self.assertEqual(2, len(self.replies())); self.assertNotEqual(first, self.turns()[-1]['pid'])
        self.assertEqual([self.KEY], list(b.KEEPS), '下一条冷起的那个留着')

    def test_no_proc_means_no_kept_process(self):
        """没有 /proc 的机器（macOS）不留常驻进程，同一轮一个进程：常驻进程靠 /proc 看底下挂着谁、量登记的那一刻。"""
        b, g = self.b, self.b.keep_on.__globals__
        self.assertTrue(g["_has_proc"](), '这台机器有 /proc：留')
        for p in (mock.patch("os.path.isdir", return_value=False), mock.patch("os.path.exists", return_value=False), mock.patch.object(sys, "platform", "darwin")):
            with self.subTest(patch=p), p: self.assertFalse(b.keep_on(), '没有 /proc：不留')
        g["_has_proc"], real = lambda: False, g["_has_proc"]
        try:
            self.assertFalse(b.keep_on(), '没有 /proc：不留')
            self.assertIsNone(b.keep_spec(self.KEY, True, True, 's', ['claude'], {}), '这一轮不交给常驻进程')
            self.say('甲')
        finally: g["_has_proc"] = real
        self.assertNotIn('--input-format', self.turns()[-1]['argv'], '同一轮一个进程'); self.assertEqual({}, b.KEEPS)
        self.assertEqual(1, len(self.replies()))

    def test_sweep_does_not_read_memory_when_nothing_is_kept(self):
        """一个常驻进程都没有：巡检直接返回，不读内存快照（巡检每一拍都叫）。"""
        b, real = self.b, self.b.tasks.res.snapshot
        def boom(root=None): raise AssertionError('没有常驻进程也读了内存快照')
        b.tasks.res.snapshot = boom
        try: b.keep_sweep()
        finally: b.tasks.res.snapshot = real
        self.say('甲'); pid = self.turns()[-1]['pid']; calls = []
        def counting(root=None): calls.append(1); return dict(real(root), avail=8 * 1024 ** 3)
        b.tasks.res.snapshot = counting
        try: b.keep_sweep()
        finally: b.tasks.res.snapshot = real
        self.assertEqual([1], calls, '有常驻进程：巡检照旧看内存'); self.assertFalse(self.dead(pid), '够用：不收')

    def test_wrong_chat_keepalive_min_does_not_stop_the_service_from_starting(self):
        """chat_keepalive_min 写错（字符串、负数、列表、布尔、nan）：服务照样起，按默认 15 用；
        /status 报一行、启动日志记一条，同别的写错的配置（config_problem_lines）。写得对的照写的用：0 是不留，没写是 15。"""
        for bad in ('abc', -5, [15], True, float('nan')):
            with self.subTest(bad=bad):
                e = A.Inst(self, cfg_patch=lambda c, v=bad: c.update(chat_keepalive_min=v))
                self.assertEqual(15, e.b.CHAT_KEEPALIVE_MIN, '写错了按默认 15 用')
                self.assertTrue(any('chat_keepalive_min' in x and str(bad) in x for x in e.b.config_problem_lines()), '/status 和启动日志共用的那几行里有它')
        km = self.b.tasks.keepalive_min
        self.assertEqual((0, 7, 2, 15, 0), (km({'chat_keepalive_min': 0}), km({'chat_keepalive_min': 7}), km({'chat_keepalive_min': 2.5}), km({}), km({'chat_keepalive_min': None})))
        self.assertEqual([], [x for x in self.b.config_problem_lines() if 'chat_keepalive_min' in x], '样例配置没写错')


if __name__ == '__main__':
    unittest.main()
