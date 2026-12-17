"""开场白预热（prime）：额度用完不跑正式轮；其它失败换新会话号再跑，不把同一个 --session-id 用两次。

Input:  test_accept_flow 的临时实例；claude 换成本文件里的假程序（prime 走 json，正式轮走 stream-json；同一个 --session-id 第二次报 already in use）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试，不连 IM、不调真 Claude
"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import InstBase  # noqa: E402

LIMIT = "You've hit your 5-hour limit · resets 6:20am (UTC)"
FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
argv = sys.argv[1:]
if '--version' in argv:
    print('claude-code 2.1.0'); sys.exit(0)
state = os.environ['FAKE_STATE']; os.makedirs(state, exist_ok=True)
modefile = os.path.join(state, 'prime-mode.txt')
mode = open(modefile).read().strip() if os.path.exists(modefile) else 'ok'
usedfile = os.path.join(state, 'used-sids.txt')
def used():
    return open(usedfile).read().splitlines() if os.path.exists(usedfile) else []
def mark(sid):
    with open(usedfile, 'a') as f: f.write(sid + '\n')
def note(**kw):
    with open(os.path.join(state, 'calls.jsonl'), 'a') as f: f.write(json.dumps(dict(argv=argv, sid=sid, **kw), ensure_ascii=False) + '\n')
def say(o): print(json.dumps(o, ensure_ascii=False), flush=True)
sid = argv[argv.index('--session-id') + 1] if '--session-id' in argv else argv[argv.index('--resume') + 1] if '--resume' in argv else ''
fmt = argv[argv.index('--output-format') + 1] if '--output-format' in argv else ''
if fmt == 'json':
    prompt = sys.stdin.read()
    note(prompt=prompt, format=fmt)
    if sid in used():
        sys.stderr.write('Error: Session ID %s is already in use.\n' % sid); sys.exit(1)
    mark(sid)
    if mode == 'quota':
        say({'type': 'result', 'subtype': 'success', 'is_error': True, 'api_error': 'usage_limit_reached', 'api_error_status': 429,
             'result': "You've hit your 5-hour limit · resets 6:20am (UTC)", 'session_id': sid, 'usage': {}}); sys.exit(1)
    if mode == 'fail':
        sys.stderr.write('prime boom\n'); sys.exit(1)
    say({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'ok', 'session_id': sid, 'usage': {}}); sys.exit(0)
if '--session-id' in argv and sid in used():
    note(format=fmt, text=''); sys.stderr.write('Error: Session ID %s is already in use.\n' % sid); sys.exit(1)
if '--session-id' in argv: mark(sid)
elif '--resume' in argv and sid not in used():
    note(format=fmt, text=''); sys.stderr.write('Error: no session %s\n' % sid); sys.exit(1)
def answer(text):
    say({'type': 'system', 'subtype': 'init', 'session_id': sid})
    res = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': '回了', 'session_id': sid, 'usage': {}}
    if '--json-schema' in argv: res['structured_output'] = {'speak': '回了'}
    say(res)
if '--input-format' in argv:
    for line in sys.stdin:
        if not line.strip(): continue
        text = json.loads(line).get('message', {}).get('content', '')
        note(format=fmt, text=text)
        answer(text)
else:
    text = sys.stdin.read()
    note(format=fmt, text=text)
    answer(text)
'''


class PrimeChatTest(InstBase):
    def setUp(self):
        super().setUp()
        self.b = self.e.b
        self.b.PRIME_ON = True
        self.b.CHAT_KEEPALIVE_MIN = 0
        self.b.stream_claude = self.e.real_stream
        self.e.fake_state.mkdir(exist_ok=True)
        (self.e.bin / 'claude').write_text(FAKE, encoding='utf-8')
        (self.e.bin / 'claude').chmod(0o755)
        self.addCleanup(self.close_keeps)

    def close_keeps(self):
        for k in list(self.b.KEEPS.values()):
            k.close('test cleanup')

    def mode(self, value):
        (self.e.fake_state / 'prime-mode.txt').write_text(value, encoding='utf-8')

    def calls(self):
        p = self.e.fake_state / 'calls.jsonl'
        return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def say(self, text, **kw):
        self.b.dispatch(self.e.ev(text, **kw))
        self.e.drain()

    def replies(self):
        return [x[2] for x in self.e.sent if x[0] == 'reply']

    def sid(self, key):
        return self.b.get_session(key)['id']

    def test_success_keeps_prime_and_formal_commands_unchanged(self):
        key = 'p2p:oc_p'
        old = self.sid(key)
        self.say('第一句')
        calls = self.calls()
        self.assertEqual(2, len(calls), calls)
        self.assertEqual(self.b.base_cmd()[1:] + self.b.chat_tier() + ['--session-id', old], calls[0]['argv'], 'prime 命令行逐参数不变')
        self.assertEqual(self.b.PRIME, calls[0]['prompt'])
        self.assertIn('--resume', calls[1]['argv'])
        self.assertNotIn('--session-id', calls[1]['argv'])
        self.assertEqual(old, calls[1]['sid'])
        self.assertEqual(['回了'], self.replies())
        self.say('第二句')
        calls = self.calls()
        self.assertEqual(3, len(calls), '已开始的会话不再 prime')
        self.assertIn('--resume', calls[-1]['argv'])
        self.assertEqual(old, calls[-1]['sid'])

    def test_prime_failure_uses_new_session_then_resumes_it(self):
        self.mode('fail')
        key = 'p2p:oc_p'
        old = self.sid(key)
        self.say('第一句')
        calls = self.calls()
        self.assertEqual(2, len(calls), calls)
        self.assertEqual(old, calls[0]['sid'])
        self.assertIn('--session-id', calls[0]['argv'])
        new = calls[1]['sid']
        self.assertNotEqual(old, new, 'prime 失败后正式轮不能再用旧会话号')
        self.assertIn('--session-id', calls[1]['argv'])
        self.assertNotIn('--resume', calls[1]['argv'])
        self.assertEqual(new, self.sid(key))
        self.assertEqual(['回了'], self.replies())
        self.say('第二句')
        calls = self.calls()
        self.assertEqual(3, len(calls), '下一句接着新会话，不再 prime')
        self.assertIn('--resume', calls[-1]['argv'])
        self.assertEqual(new, calls[-1]['sid'])

    def test_prime_failure_in_group_uses_new_session(self):
        self.mode('fail')
        key = 'grp:oc_g'
        old = self.sid(key)
        self.say('群里的问题', chat='oc_g', chat_type='group')
        calls = self.calls()
        self.assertEqual(2, len(calls), calls)
        self.assertEqual(old, calls[0]['sid'])
        self.assertNotEqual(old, calls[1]['sid'])
        self.assertEqual(calls[1]['sid'], self.sid(key))
        self.assertEqual(['回了'], self.replies())

    def test_prime_quota_does_not_start_the_formal_turn(self):
        self.mode('quota')
        key = 'p2p:oc_p'
        old = self.sid(key)
        self.say('在吗')
        calls = self.calls()
        self.assertEqual(1, len(calls), calls)
        self.assertIn('--output-format', calls[0]['argv'])
        self.assertEqual('json', calls[0]['argv'][calls[0]['argv'].index('--output-format') + 1])
        self.assertTrue(any(x[2] for x in self.t.quota_over()), self.t.quota())
        self.assertEqual(1, len(self.b.pending))
        self.assertTrue(any('额度用完了' in x for x in self.replies()), self.replies())
        self.assertNotEqual(old, self.sid(key), '额度失败的旧会话号不能留给恢复后的重试')

    def test_prime_quota_in_group_does_not_start_the_formal_turn(self):
        self.mode('quota')
        key = 'grp:oc_g'
        self.say('群里的问题', chat='oc_g', chat_type='group')
        self.assertEqual(1, len(self.calls()), self.calls())
        self.assertTrue(any(x[2] for x in self.t.quota_over()), self.t.quota())
        self.assertEqual(1, len(self.b.pending))
        self.assertTrue(any('额度用完了' in x for x in self.replies()), self.replies())
        self.assertNotEqual('', self.sid(key))

    def test_prime_timeout_rotates_and_answers(self):
        key = 'p2p:oc_p'
        old = self.sid(key)
        def timeout(sid, layer=None):
            raise subprocess.TimeoutExpired(['claude'], 300)
        self.b.prime = timeout
        self.say('在吗')
        calls = self.calls()
        self.assertEqual(1, len(calls), calls)
        self.assertIn('--session-id', calls[0]['argv'])
        self.assertNotEqual(old, calls[0]['sid'])
        self.assertEqual(calls[0]['sid'], self.sid(key))
        self.assertEqual(['回了'], self.replies())

    def test_prime_failure_with_keep_starts_the_kept_process_on_the_new_session(self):
        real = self.b.tasks.res.snapshot
        self.b.tasks.res.snapshot = lambda root=None: dict(real(root), avail=8 * 1024 ** 3)
        self.addCleanup(setattr, self.b.tasks.res, 'snapshot', real)
        self.b.CHAT_KEEPALIVE_MIN = 15
        self.mode('fail')
        key = 'p2p:oc_p'
        old = self.sid(key)
        self.say('第一句')
        self.assertEqual(['回了'], self.replies())
        new = self.sid(key)
        self.assertNotEqual(old, new)
        self.assertIn(key, self.b.KEEPS)
        self.assertEqual(new, self.b.KEEPS[key].sid)
        calls = self.calls()
        self.assertEqual(2, len(calls), calls)
        self.assertEqual(old, calls[0]['sid'])
        self.assertEqual(new, calls[1]['sid'])
        self.assertIn('--session-id', calls[1]['argv'])
        pid = self.b.KEEPS[key].p.pid
        self.say('第二句')
        self.assertEqual(['回了', '回了'], self.replies())
        self.assertEqual(pid, self.b.KEEPS[key].p.pid, '常驻进程接着用')
        calls = self.calls()
        self.assertEqual(3, len(calls), calls)
        self.assertEqual(new, calls[-1]['sid'])
        self.assertIn('--input-format', calls[-1]['argv'])


if __name__ == '__main__':
    unittest.main()
