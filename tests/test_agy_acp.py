"""agy ACP 传输的行为测试：假 ACP server 记录握手、会话、选项、提示、权限和取消，不连网、不跑真 agy。

Input:  临时目录里的假 agy ACP server；app/agents.py 的 agy-acp 外壳
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json, os, signal, subprocess, sys, tempfile, textwrap, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / 'app' / 'agents.py'

SERVER = r'''
import json, os, sys, time
st = {'model': 'other-model', 'thinking_level': 'low'}
rec = os.environ.get('ACP_REC') or ''
mode = os.environ.get('ACP_MODE', 'ok')
def log(x):
    if rec: open(rec, 'a').write(json.dumps(x) + '\n')
def w(o): print(json.dumps(o), flush=True)
def note(u): w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 's1', 'update': u}})
def opts(): return [
 {'id': 'model', 'currentValue': st['model'], 'options': [{'value': 'gemini-4-neon'}, {'value': 'other-model'}]},
 {'id': 'thinking_level', 'currentValue': st['thinking_level'], 'options': [{'value': x} for x in ('low', 'medium', 'high', 'xhigh', 'max')]}]
def ans(i, r): w({'jsonrpc': '2.0', 'id': i, 'result': r})
def err(i, msg): w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': msg}})
def ask(params):
    w({'jsonrpc': '2.0', 'id': 'perm-1', 'method': 'session/request_permission', 'params': params})
    r = json.loads(sys.stdin.readline())
    return (r.get('result') or {}).get('outcome') or {}
for line in sys.stdin:
    if mode == 'badjson':
        sys.stdout.write('not-json\n'); sys.stdout.flush(); sys.exit(0)
    if mode == 'large':
        sys.stdout.write('{"jsonrpc":"2.0","id":1,"result":{"pad":"' + 'x' * (8 * 1024 * 1024 + 10) + '"}}\n'); sys.stdout.flush(); sys.exit(0)
    m = json.loads(line); meth = m.get('method'); p = m.get('params') or {}; i = m.get('id')
    log({'method': meth, 'params': p, 'argv': sys.argv})
    if meth == 'initialize':
        if mode == 'badver': ans(i, {'protocolVersion': 2})
        else: ans(i, {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True, 'resume': True}})
    elif meth == 'session/new': ans(i, {'sessionId': 's1', 'configOptions': opts()})
    elif meth in ('session/load', 'session/resume'):
        if meth == 'session/load': note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'OLD-HISTORY'}})
        ans(i, {'sessionId': p.get('sessionId') or 's1', 'configOptions': opts()})
    elif meth == 'session/set_config_option':
        if mode != 'wrongmodel': st[p['configId']] = p['value']
        ans(i, {'configOptions': opts()})
    elif meth == 'session/prompt':
        if mode == 'crash': sys.exit(3)
        if mode == 'wrongid': w({'jsonrpc': '2.0', 'id': i + 99, 'result': {'stopReason': 'end_turn'}}); continue
        if mode == 'tool':
            note({'sessionUpdate': 'tool_call', 'toolCallId': '7', 'toolName': 'run_command', 'kind': 'execute', 'rawInput': {'CommandLine': 'echo x'}})
            out = ask({'toolCall': {'toolCallId': '7', 'toolName': 'run_command', 'rawInput': {'CommandLine': 'echo x'}}, 'options': [{'optionId': 'yes', 'kind': 'allow_once'}, {'optionId': 'no', 'kind': 'reject_once'}]})
            log({'method': 'permission-outcome', 'outcome': out})
            note({'sessionUpdate': 'tool_call_update', 'toolCallId': '7', 'status': 'completed' if out.get('optionId') == 'yes' else 'failed'})
        note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'REPLY'}})
        if mode == 'hang': continue
        ans(i, {'stopReason': 'end_turn'})
    elif meth == 'session/cancel':
        log({'method': 'cancel-seen'}); sys.exit(0)
    elif meth:
        err(i, 'unknown')
'''

class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(prefix='yb-agy-acp-test-'); self.addCleanup(self.d.cleanup)
        root = Path(self.d.name)
        self.bin = root / 'fake-agy'; self.bin.write_text('#!' + sys.executable + '\n' + textwrap.dedent(SERVER)); self.bin.chmod(0o755)
        self.rec = root / 'rec.jsonl'; self.hook = root / 'hook.log'; self.hook.write_text('')
        self.old_env = dict(os.environ)
        self.addCleanup(self._env_back)
        os.environ['ACP_REC'] = str(self.rec)

    def _env_back(self):
        os.environ.clear(); os.environ.update(self.old_env)

    def rows(self):
        return [json.loads(x) for x in self.rec.read_text().splitlines()] if self.rec.exists() else []

    def invoke(self, *args, mode='ok', prompt='SECRET-PROMPT', timeout=10, hook_rows=()):
        os.environ['ACP_MODE'] = mode
        os.environ['YB_HOOK_LOG'] = str(self.hook)
        self.hook.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in hook_rows))
        cmd = [sys.executable, str(AGENTS), 'agy-acp', '--bin', str(self.bin), '--model', 'gemini-4-neon-high', '--effort', 'high', *args]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.d.name, env=dict(os.environ))
        out, err = p.communicate(prompt, timeout=timeout)
        return p.returncode, [json.loads(x) for x in out.splitlines()], err

    def hook_row(self, decision='allow', step='7', target='echo x'):
        return {'tag': 'AGY', 'step': step, 'model': 'gemini-4-neon-high', 'tool': 'Bash', 'decision': decision, 'target': target}


class AgyAcpTransportTest(Base):
    def test_initialize_new_options_prompt_and_prompt_not_in_argv(self):
        rc, out, err = self.invoke()
        self.assertEqual(rc, 0, err)
        methods = [r['method'] for r in self.rows()]
        self.assertEqual(methods[:4], ['initialize', 'session/new', 'session/set_config_option', 'session/set_config_option'])
        sets = [(r['params']['configId'], r['params']['value']) for r in self.rows() if r['method'] == 'session/set_config_option']
        self.assertEqual(sets, [('model', 'gemini-4-neon'), ('thinking_level', 'high')])
        pr = next(r for r in self.rows() if r['method'] == 'session/prompt')
        self.assertEqual(pr['params']['prompt'][0]['text'], 'SECRET-PROMPT')
        self.assertFalse(any('SECRET-PROMPT' in x for r in self.rows() for x in r['argv']))
        self.assertEqual(out[-1]['event'], 'result')
        self.assertEqual(out[-1]['result']['status'], 'SUCCESS')
        self.assertEqual(out[-1]['result']['response'], 'REPLY')

    def test_resume_does_not_replay_history(self):
        rc, out, err = self.invoke('--session', 's-old')
        methods = [r['method'] for r in self.rows()]
        self.assertIn('session/resume', methods)
        text = ''.join((x.get('step_update') or {}).get('text_delta') or '' for x in out if x.get('event') == 'step_update')
        self.assertNotIn('OLD-HISTORY', text)

    def test_wrong_model_or_thinking_never_prompts(self):
        rc, out, err = self.invoke(mode='wrongmodel')
        self.assertFalse(any(r['method'] == 'session/prompt' for r in self.rows()))
        self.assertEqual(out[-1]['result']['status'], 'ERROR')
        self.assertIn('要的模型/思考档', out[-1]['result']['error'])

    def test_permission_allows_only_the_same_hooked_call(self):
        rc, out, err = self.invoke(mode='tool', hook_rows=[self.hook_row()])
        outcome = next(r['outcome'] for r in self.rows() if r['method'] == 'permission-outcome')
        self.assertEqual(outcome['optionId'], 'yes')

    def test_permission_denies_without_hook_account_and_in_zero_turn(self):
        for args, rows in (((), ()), (('--zero',), [self.hook_row()]), ((), [self.hook_row(step='8')])):
            with self.subTest(args=args, rows=rows):
                self.rec.unlink(missing_ok=True)
                self.invoke(*args, mode='tool', hook_rows=rows)
                outcome = next(r['outcome'] for r in self.rows() if r['method'] == 'permission-outcome')
                self.assertEqual(outcome['optionId'], 'no')

    def test_sigterm_cancels_before_killing(self):
        os.environ['ACP_MODE'] = 'hang'; os.environ['YB_HOOK_LOG'] = str(self.hook)
        cmd = [sys.executable, str(AGENTS), 'agy-acp', '--bin', str(self.bin), '--model', 'gemini-4-neon-high', '--effort', 'high']
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.d.name, env=dict(os.environ))
        p.stdin.write('hi'); p.stdin.close(); p.stdin = None
        time.sleep(0.8); start = time.time(); p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=10)
        self.assertLess(time.time() - start, 7)
        self.assertTrue(any(r['method'] == 'cancel-seen' for r in self.rows()), self.rows())

    def test_protocol_errors_are_turn_failures_without_fallback(self):
        for mode in ('badjson', 'wrongid', 'crash', 'badver', 'large'):
            with self.subTest(mode=mode):
                self.rec.unlink(missing_ok=True)
                rc, out, err = self.invoke(mode=mode)
                self.assertEqual(out[-1]['event'], 'result')
                self.assertEqual(out[-1]['result']['status'], 'ERROR')
                self.assertFalse(any(r['method'] == 'session/prompt' and mode in ('badjson', 'badver') for r in self.rows()))

    def test_transport_config_defaults_old_instances_to_stream_json(self):
        sys.path.insert(0, str(ROOT / 'app'))
        import agents
        self.assertEqual(agents.Agy({}).transport(), 'stream-json')
        self.assertEqual(agents.Agy({'transport': 'acp'}).transport(), 'acp')
        self.assertTrue(agents.Agy({'bin': str(self.bin), 'model': 'm', 'transport': 'acp'})._cmd('m', 'high', '')[0].endswith('agents.py') is False)
        cmd = agents.Agy({'bin': str(self.bin), 'model': 'm', 'transport': 'acp'})._cmd('m', 'high', 's1')
        self.assertIn('agy-acp', cmd); self.assertIn('--session', cmd); self.assertNotIn('--input-format', cmd)
        self.assertIn('--input-format', agents.Agy({'bin': str(self.bin), 'model': 'm'})._cmd('m', 'high', 's1'))

if __name__ == '__main__': unittest.main()
