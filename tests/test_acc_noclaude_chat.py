"""没装 Claude 时的主控聊天、旁听、压缩、复盘验收：只按 contract.md 的接口写，不看实现。

Input:  test_accept_flow.Inst 的临时实例；干净 PATH 里的假 agy/devin/claude（假程序记录调用，能演成功、失败、超时）；
        主人从 IM 入口发消息和斜杠命令；压缩、旁听这种定时事只用夹具拨动时间/周期，断言仍只看主人可见输出和假程序看到的调用
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；不联网，不跑真的 agy、devin、claude
"""
import json, os, re, shutil, subprocess, sys, tempfile, time, types, unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
from test_acc_agent_discover import AGY_MODELS, DEVIN_MODELS  # noqa: E402

AGY_MODEL = 'gemini-4-neon-high'
DEVIN_MODEL = 'swe-2-high'
INTERNAL = ('FileNotFoundError', 'Errno', 'Traceback', 'No such file')

AGY = r'''
import json, os, sys, time, uuid
D = __DIR__
a = sys.argv[1:]
def rec(x):
    x['prog'] = 'agy'
    open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps(x, ensure_ascii=False) + '\n')
def rows(kind='run'):
    p = os.path.join(D, 'calls.jsonl')
    out = [json.loads(l) for l in open(p).read().splitlines() if l.strip()] if os.path.exists(p) else []
    return [x for x in out if x.get('prog') == 'agy' and x.get('kind') == kind]
def mode():
    p = os.path.join(D, 'agy.mode')
    return open(p).read().strip() if os.path.exists(p) else 'ok'
if a == ['models']:
    rec({'argv': a, 'kind': 'discovery'})
    print('Fetching available models...')
    sys.stdout.write(open(os.path.join(D, 'agy.models')).read()); sys.exit(0)
if a[:1] in (['--version'], ['--help']):
    rec({'argv': a, 'kind': 'discovery'})
    print('agy 1.0.0' if a[:1] == ['--version'] else '--input-format --output-format --conversation --model --effort --sandbox acp'); sys.exit(0)
def record_run(prompt, conv, method, argv):
    n = len(rows()) + 1
    rec({'argv': argv, 'stdin': prompt, 'cwd': os.getcwd(), 'kind': 'run', 'conversation': conv, 'method': method})
    return n
def behavior():
    m = mode()
    if m == 'fail': sys.stderr.write('agy upstream failed\n'); sys.exit(2)
    if m == 'timeout': time.sleep(8); sys.exit(0)
def text_for(prompt, run_no):
    base = 'AGY-REPLY ' + ('FIRST' if run_no == 1 else 'SECOND')
    return base + ' AGY-RETRO-ANALYSIS' if '复盘' in prompt or 'retro' in prompt.lower() else base
def acp():
    st = {'model': 'other-model', 'thinking_level': 'low'}
    choices = {'model': ['gemini-4-neon', 'other-model'], 'thinking_level': ['low', 'medium', 'high', 'xhigh', 'max']}
    sid, resumed = [''], [False]
    w = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
    note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': sid[0], 'update': u}})
    ans = lambda i, r: w({'jsonrpc': '2.0', 'id': i, 'result': r})
    opts = lambda: [{'id': k, 'currentValue': st[k], 'options': [{'value': v} for v in choices[k]]} for k in ('model', 'thinking_level')]
    for line in sys.stdin:
        try: m = json.loads(line)
        except ValueError: continue
        meth, p, i = m.get('method'), m.get('params') or {}, m.get('id')
        if meth == 'initialize': ans(i, {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True, 'resume': True}})
        elif meth in ('session/new', 'session/load', 'session/resume'):
            sid[0] = p.get('sessionId') or 'conv-' + uuid.uuid4().hex[:8]; resumed[0] = meth != 'session/new'
            try: os.chdir(p.get('cwd') or os.getcwd())
            except OSError: pass
            ans(i, dict({'sessionId': sid[0]} if meth == 'session/new' else {}, configOptions=opts()))
        elif meth == 'session/set_config_option':
            if p.get('configId') in st and p.get('value') in choices.get(p.get('configId'), []): st[p['configId']] = p['value']
            ans(i, {'configOptions': opts()})
        elif meth == 'session/prompt':
            prompt = ''.join(b.get('text') or '' for b in p.get('prompt') or [])
            run_no = record_run(prompt, sid[0], 'session/resume' if resumed[0] else 'session/new', a)
            behavior()
            note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': text_for(prompt, run_no)}})
            note({'sessionUpdate': 'usage_update', 'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1})
            ans(i, {'stopReason': 'end_turn'})
        elif meth == 'session/cancel': sys.exit(0)
    sys.exit(0)
if a == ['acp']: acp()
conv = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv-' + uuid.uuid4().hex[:8]
line = sys.stdin.readline()
model = a[a.index('--model') + 1] if '--model' in a else 'unknown'
try: prompt = json.loads(line)['message']['content']
except Exception: prompt = line
run_no = record_run(line, conv, 'stream-json', a)
behavior()
text = text_for(prompt, run_no)
e = lambda **k: print(json.dumps(k, ensure_ascii=False), flush=True)
e(event='init', init={'model': model}, conversation_id=conv)
e(event='step_update', step_update={'step_index': 1, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': text, 'usage': {}})
e(event='result', result={'conversation_id': conv, 'status': 'SUCCESS', 'response': text, 'usage': {}})
'''


DEVIN = r'''
import json, os, sys, time
D = __DIR__
a = sys.argv[1:]
def rec(x):
    x['prog'] = 'devin'
    open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps(x, ensure_ascii=False) + '\n')
def mode():
    p = os.path.join(D, 'devin.mode')
    return open(p).read().strip() if os.path.exists(p) else 'ok'
if a[:2] == ['auth', 'status']:
    rec({'argv': a, 'kind': 'discovery'})
    sys.stdout.write(open(os.path.join(D, 'devin.auth')).read())
    sys.exit(0)
if a[:2] == ['models', 'list']:
    rec({'argv': a, 'kind': 'discovery'})
    sys.stdout.write(open(os.path.join(D, 'devin.models')).read())
    sys.exit(0)
if a[:1] in (['--version'], ['--help']):
    rec({'argv': a, 'kind': 'discovery'})
    print('devin 1.0.0')
    sys.exit(0)
w = lambda o: (sys.stdout.write(json.dumps(o, ensure_ascii=False) + '\n'), sys.stdout.flush())
note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'sid-1', 'update': u}})
sys.stderr.write('INFO fake devin ready\n'); sys.stderr.flush()
# Devin 的模型、思考档、速度是三个配置项；服务按 session/new/load 回的 configOptions 核对实际模型。
FAM = {'swe-2-1': ('swe-2-1-medium', 'medium'), 'swe-2': ('swe-2-high', 'high'), 'swe-2-flash': ('swe-2-flash-medium', 'medium'), 'glm-5-2': ('glm-5-2', 'medium')}
THOUGHTS = ('low', 'medium', 'high', 'xhigh', 'max')
def split(name):
    speed = 'ultrafast' if name.endswith('-lightning') else 'standard'
    name = name[:-len('-lightning')] if speed == 'ultrafast' else name
    head, _, tail = name.rpartition('-')
    return (head, tail, speed) if head and tail in THOUGHTS else (name, None, speed)
want = a[a.index('--model') + 1] if '--model' in a else 'swe-2-high'
fam, th, sp = split(want)
st = {'model': FAM.get(fam, (None, 'medium'))[0], 'thought_level': th or FAM.get(fam, (None, 'medium'))[1], 'speed': sp}
def allowed(k):
    if k == 'model': return [{'group': 'swe', 'name': 'SWE', 'options': [{'value': v[0], 'name': v[0]} for v in FAM.values() if v[0] != 'glm-5-2']}, {'value': 'glm-5-2', 'name': 'GLM'}]
    if k == 'thought_level': return [{'value': x, 'name': x} for x in THOUGHTS]
    return [{'value': 'standard', 'name': 'Standard'}, {'value': 'ultrafast', 'name': 'Ultrafast'}]
def flat(opts): return [o['value'] for x in opts for o in (x.get('options') or [x])]
def options(): return [dict({'id': k, 'name': k, 'type': 'select', 'currentValue': st[k], 'options': allowed(k)}) for k in ('model', 'thought_level', 'speed')]
session_kind = ['new']
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
    if meth == 'initialize':
        w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
    elif meth in ('session/new', 'session/load'):
        session_kind[0] = 'new' if meth == 'session/new' else 'load'
        rec({'argv': a, 'method': meth, 'sid': p.get('sessionId'), 'cwd': os.getcwd(), 'kind': 'run'})
        w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': 'sid-1'} if meth == 'session/new' else {}, configOptions=options())})
    elif meth == 'session/set_config_option':
        k, v = p.get('configId'), p.get('value')
        if k in ('model', 'thought_level', 'speed') and v in flat(allowed(k)):
            st[k] = v
            if k == 'model': st['thought_level'] = dict(FAM.values()).get(v, 'medium')
            w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
        else:
            w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'Invalid value'}})
    elif meth == 'session/cancel':
        rec({'argv': a, 'method': meth, 'kind': 'run'})
        w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'cancelled'}})
    elif meth == 'session/prompt':
        prompt = (p.get('prompt') or [{}])[0].get('text', '')
        rec({'argv': a, 'method': meth, 'prompt': prompt, 'kind': 'run'})
        mm = mode()
        if mm == 'fail':
            sys.stderr.write('ERROR upstream failed\n'); sys.stderr.flush(); sys.exit(2)
        if mm == 'timeout':
            time.sleep(8); sys.exit(0)
        base = 'DEVIN-REPLY ' + ('FIRST' if session_kind[0] == 'new' else 'SECOND')
        text = base + ' DEVIN-RETRO-ANALYSIS' if '复盘' in prompt or 'retro' in prompt.lower() else base
        note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': text}})
        w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 2, 'outputTokens': 1}}})
'''


class Base(TB.ProductThreadsCase):
    enable_ambient = False

    def cfg_patch(self, cfg):
        if self.enable_ambient:
            cfg['ambient'].update(enabled=True, quiet_seconds=0, poll_seconds=1)

    def setUp(self):
        super().setUp()
        self.e = A.Inst(self, cfg_patch=self.cfg_patch)
        self.b, self.t = self.e.b, self.e.t
        self.b.stream_claude = self.e.real_stream   # 主人的聊天走真的调用链；只看假程序收到的调用
        self.b.CHAT_KEEPALIVE_MIN = 0   # 6.5.0 主幕僚变更验收口径：agy ACP 接入常驻复用后，本夹具按每轮冷起验 session/resume 与 agy.mode，照 test_acc_ctrl_stream_card 关掉常驻
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-nc-'))
        self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for name, src in (('agy', AGY), ('devin', DEVIN)):
            p = self.fdir / name
            p.write_text(f'#!{sys.executable}\n' + src.replace('__DIR__', repr(str(self.fdir))), encoding='utf-8')
            p.chmod(0o755)
        (self.fdir / 'agy.models').write_text(AGY_MODELS, encoding='utf-8')
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS, encoding='utf-8')
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n', encoding='utf-8')

    def install(self, *agents, claude=False):
        """把 PATH 收束成 假程序目录 + 夹具 bin + 干净的系统目录；agent 名只命中假程序，claude 不存在或只命中夹具假程序。"""
        if not claude: (self.e.bin / 'claude').unlink(missing_ok=True)
        path = os.pathsep.join([str(self.fdir), str(self.e.bin), A.sys_path()])
        old = os.environ.get('PATH', '')
        os.environ['PATH'] = path
        self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = path
        hit = shutil.which('claude', path=path)
        if claude:
            self.assertTrue(hit and os.path.realpath(hit) == os.path.realpath(self.e.bin / 'claude'), f'claude 必须是夹具假程序：{hit}')
        else:
            self.assertIsNone(hit, '这个场景 PATH 里不该有 claude：' + str(hit))
        for n in ('agy', 'devin'):
            hit = shutil.which(n, path=path)
            if n in agents:
                self.assertEqual(os.path.realpath(hit or ''), os.path.realpath(self.fdir / n), f'{n} 必须是假程序：{hit}')
            else:
                (self.fdir / n).unlink(missing_ok=True)
                self.assertIsNone(shutil.which(n, path=path), f'这个场景不该有 {n}')
        return path

    def default_for(self, purpose):
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'agents', '--do', 'default', '--purpose', purpose],
                           capture_output=True, text=True, env=self.e.clean_env(), timeout=20)
        self.assertIn(r.returncode, (0, 1), r.stderr + r.stdout)   # ok:false 时这个公开命令用退出码 1 表示没选出来
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        self.assertTrue(lines, f'agents --do default 应当输出一行 JSON 回执；stdout={r.stdout!r} stderr={r.stderr!r}')
        try: d = json.loads(lines[-1])
        except ValueError: self.fail(f'agents --do default 的最后一行不是 JSON：{lines[-1]!r}；stderr={r.stderr!r}')
        self.assertEqual(d.get('purpose'), purpose, d)
        return d

    def ready(self, *agents):
        if 'agy' in agents: self.assertIn(AGY_MODEL, self.cmd(f'/agents default agy {AGY_MODEL}'))
        if 'devin' in agents: self.assertIn(DEVIN_MODEL, self.cmd(f'/agents default devin {DEVIN_MODEL}'))
        self.cmd('/agents refresh')

    def mode(self, agent, mode):
        (self.fdir / f'{agent}.mode').write_text(mode, encoding='utf-8')

    def rows(self, agent=None, kind=None):
        f = self.fdir / 'calls.jsonl'
        rows = [json.loads(l) for l in f.read_text(encoding='utf-8').splitlines()] if f.exists() else []
        return [r for r in rows if (agent is None or r.get('prog') == agent) and (kind is None or r.get('kind') == kind)]

    def runs(self, agent):
        return self.rows(agent, 'run')

    def fire(self, text, **kw):
        ev = self.e.ev(text, **kw)
        n = len(self.e.sent)
        self.b.dispatch(ev)
        self.e.drain()
        return ev, '\n'.join(c for a, mid, c in self.e.sent[n:] if a == 'reply' and mid == ev['message_id'])

    def cmd(self, text, **kw):
        ev, out = self.fire(text, **kw)
        self.assertTrue(out.strip(), f'{text}：服务应当当场回话。全部输出：{self.e.out()[-1000:]}')
        return out

    def say(self, text, **kw):
        return self.fire(text, **kw)[1]

    def visible(self):
        return '\n'.join(str(x[2]) for x in self.e.sent) + '\n' + '\n'.join(str(x[1]) for x in self.e.sent if len(x) > 1 and x[1])

    def lark_messages(self, msgs):
        def lark(args, stdin=None, timeout=60):
            if '+messages-send' in args:
                self.e.sent.append(('lark', json.dumps(args, ensure_ascii=False), stdin or ''))
                return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': 'om_dm'}}), stderr='')
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'messages': msgs}}), stderr='')
        self.b.lark = lark

    def assert_clean(self, text):
        low = text.lower()
        for bad in INTERNAL: self.assertNotIn(bad.lower(), low)

    def assert_suggests_only(self, text, allowed):
        """错误提示里凡是给出 /model 主控 或 /agents use 的建议，建议的每一家都必须在这场真正可用；不要求一定要给建议。"""
        sug = re.findall(r'/(?:model\s+主控|agents\s+use)\s+([A-Za-z0-9_-]+)', text)
        self.assertTrue(set(x.lower() for x in sug) <= set(allowed), f'建议了这场不可用的智能体：{sug}；原文：{text}')

    def break_claude(self):
        p = self.e.bin / 'claude'
        src = p.read_text(encoding='utf-8')
        mark = 'p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)'
        self.assertIn(mark, src)
        inject = "if os.path.exists(os.path.join(state, 'fail')): sys.stderr.write('claude failed\\n'); sys.exit(3)\n"
        p.write_text(src.replace(mark, inject + mark), encoding='utf-8')
        self.e.fake_state.mkdir(parents=True, exist_ok=True)
        (self.e.fake_state / 'fail').write_text('x', encoding='utf-8')

    def make_claude_retro_capable(self):
        p = self.e.bin / 'claude'
        src = p.read_text(encoding='utf-8')
        mark = 'p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)'
        self.assertIn(mark, src)
        inject = "print(json.dumps({'type': 'result', 'subtype': 'success', 'result': 'CLAUDE-RETRO-ANALYSIS', 'is_error': False, 'total_cost_usd': 0.1, 'session_id': 'retro'}, ensure_ascii=False)); sys.exit(0)\n"
        p.write_text(src.replace(mark, inject + mark), encoding='utf-8')

    def claude_calls(self):
        out = []
        if self.e.fake_state.exists():
            for p in sorted(self.e.fake_state.glob('call*.json')):
                try: out.append(json.loads(p.read_text(encoding='utf-8')))
                except ValueError: pass
        return out


class CtrlChatTest(Base):
    def test_agy_is_default_controller_and_second_message_resumes_it(self):
        self.install('agy'); self.ready('agy')
        d = self.default_for('ctrl_chat'); self.assertEqual((d['ok'], d['agent']), (True, 'agy'), d)
        out = self.say('第一句')
        self.assertIn('AGY-REPLY FIRST', out, self.e.out()[-1200:])
        runs = self.runs('agy')
        self.assertEqual(len(runs), 1, self.rows('agy'))
        self.assertTrue(runs[0].get('conversation'), runs[0])
        out = self.say('第二句')
        self.assertIn('AGY-REPLY SECOND', out, self.e.out()[-1200:])
        runs = self.runs('agy')
        self.assertEqual(len(runs), 2, self.rows('agy'))
        self.assertIn(runs[-1].get('method'), ('session/load', 'session/resume'), '第二条应当是续接调用')
        self.assertEqual(runs[-1].get('conversation'), runs[0]['conversation'], '第二条应当接第一条的同一个会话')
        self.assertEqual(self.runs('devin'), [])
        self.assert_clean(out + '\n' + self.cmd('/status'))

    def test_devin_is_default_controller_and_second_message_loads_same_session(self):
        self.install('devin'); self.ready('devin')
        d = self.default_for('ctrl_chat'); self.assertEqual((d['ok'], d['agent']), (True, 'devin'), d)
        out = self.say('第一句')
        self.assertIn('DEVIN-REPLY FIRST', out, self.e.out()[-1200:])
        out = self.say('第二句')
        self.assertIn('DEVIN-REPLY SECOND', out, self.e.out()[-1200:])
        sessions = [r for r in self.rows('devin', 'run') if r.get('method') in ('session/new', 'session/load')]
        self.assertEqual([r.get('method') for r in sessions], ['session/new', 'session/load'], self.rows('devin'))
        self.assertEqual(sessions[1].get('sid'), 'sid-1', '第二条应当接第一条的同一个 Devin 会话')
        self.assertEqual(self.runs('agy'), [])
        self.assert_clean(out + '\n' + self.cmd('/status'))

    def test_agents_use_changes_new_controller_session(self):
        self.install('agy', 'devin'); self.ready('agy', 'devin')
        self.assertIn('AGY-REPLY FIRST', self.say('先开旧会话'), self.e.out()[-1200:])
        self.cmd('/agents use devin')
        d = self.default_for('ctrl_chat'); self.assertEqual((d['ok'], d['agent']), (True, 'devin'), d)
        self.cmd('/new')
        n = len(self.runs('agy'))
        out = self.say('换新会话')
        self.assertIn('DEVIN-REPLY FIRST', out, self.e.out()[-1200:])
        self.assertTrue([r for r in self.rows('devin', 'run') if r.get('method') == 'session/new'], self.rows('devin'))
        self.assertEqual(len(self.runs('agy')), n, '主人改用 devin 后，新主控会话不该再叫 agy')

    def test_explicit_model_choice_still_beats_default_agent(self):
        self.install('agy', 'devin'); self.ready('agy', 'devin')
        self.cmd('/agents use devin')
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy'))
        out = self.say('显式指定')
        self.assertIn('AGY-REPLY FIRST', out, self.e.out()[-1200:])
        self.assertEqual([r for r in self.rows('devin', 'run') if r.get('method') in ('session/new', 'session/load')], [])

    def test_explicit_devin_choice_also_beats_default_agent(self):
        self.install('agy', 'devin'); self.ready('agy', 'devin')
        self.cmd('/agents use agy')
        self.assertIn('下一轮生效', self.cmd('/model 主控 devin'))
        out = self.say('显式指定 devin')
        self.assertIn('DEVIN-REPLY FIRST', out, self.e.out()[-1200:])
        self.assertEqual(self.runs('agy'), [])

    def test_reset_to_default_names_the_real_default_agent(self):
        self.install('agy', 'devin'); self.ready('agy', 'devin')
        self.assertIn('下一轮生效', self.cmd('/model 主控 devin'))
        out = self.cmd('/model 主控 默认')
        low = out.lower()
        self.assertIn('换回', out); self.assertTrue('agy' in low or 'antigravity' in low, out)
        self.assertNotIn('/model 主控 claude', out)
        self.assertIn('AGY-REPLY FIRST', self.say('验证默认是谁'))


class FailureTest(Base):
    def test_agent_failure_is_clean_and_suggests_only_available_agent(self):
        self.install('agy'); self.ready('agy')
        self.cmd('/model 主控 agy')
        self.mode('agy', 'fail')
        out = self.say('会失败的一句')
        status = self.cmd('/status')
        text = out + '\n' + status
        self.assert_clean(text)
        self.assertNotIn('/model 主控 claude', out)
        self.assert_suggests_only(out, {'agy'})

    def test_devin_failure_is_clean_and_suggests_only_devin(self):
        self.install('devin'); self.ready('devin')
        self.cmd('/model 主控 devin')
        self.mode('devin', 'fail')
        out = self.say('会失败的一句')
        status = self.cmd('/status')
        self.assert_clean(out + '\n' + status)
        self.assertNotIn('/model 主控 claude', out)
        self.assert_suggests_only(out, {'devin'})

    def test_agent_timeout_is_clean_and_does_not_spam_owner(self):
        self.install('agy'); self.ready('agy')
        self.cmd('/model 主控 agy')
        self.mode('agy', 'timeout')
        old_timeout = self.b.CLAUDE_TIMEOUT
        self.b.CLAUDE_TIMEOUT = 1   # 夹具缩短超时；只影响这一条用例
        self.addCleanup(setattr, self.b, 'CLAUDE_TIMEOUT', old_timeout)
        before = len(self.e.sent)
        out = self.say('会超时的一句')
        self.e.drain()
        replies = [x for x in self.e.sent[before:] if x[0] == 'reply']
        self.assertLessEqual(len(replies), 2, '一次超时不该反复给主人刷错误：' + repr(self.e.sent[before:]))
        status = self.cmd('/status')
        self.assert_clean(out + '\n' + status)

    def test_no_usable_agent_gets_fixed_service_reply_once(self):
        self.install()
        d = self.default_for('ctrl_chat'); self.assertFalse(d['ok'], d)
        ev, out = self.fire('没人能接')
        self.assertTrue(out.strip(), '应当由服务直接给固定回复，不该崩')
        low = out.lower()
        self.assertTrue(('没有可用' in out or '还没有可用' in out or '不可用' in out) and '/agents' in low, out)
        self.assert_clean(out + '\n' + self.cmd('/status'))
        n = len(self.e.sent)
        for _ in range(3): self.e.drain()
        self.assertEqual(len(self.e.sent), n, '固定回复不该重试刷屏')

    def test_installed_but_unusable_agents_are_not_called_for_fixed_reply(self):
        """agy、devin 程序在 PATH 里，但主人都没定模型，所以仍是一家可用的都没有：固定回复由服务直接给，连一轮模型调用都不起。"""
        self.install('agy', 'devin')
        d = self.default_for('ctrl_chat'); self.assertFalse(d['ok'], d)
        ev, out = self.fire('没人能接')
        self.assertTrue(out.strip(), '应当由服务直接给固定回复，不该崩')
        self.assertIn('/agents', out.lower(), out)
        self.assertEqual(self.runs('agy'), [], self.rows('agy'))
        self.assertEqual(self.runs('devin'), [], self.rows('devin'))
        self.assert_clean(out + '\n' + self.cmd('/status'))


class DefaultlessFeatureTest(Base):
    enable_ambient = True

    def ambient_off_check(self, agent):
        self.install(agent); self.ready(agent)
        d = self.default_for('ambient'); self.assertFalse(d['ok'], d)
        now = time.strftime('%Y-%m-%d %H:%M')
        msgs = []
        self.lark_messages(msgs)
        self.cmd('/listen on', chat='oc_g', chat_type='group')
        msgs.append({'message_id': 'om_amb1', 'create_time': now, 'content': '群里有人说话', 'sender': {'id': 'ou_x', 'name': '某甲', 'sender_type': 'user'}})
        before_poll = len(self.e.sent)
        self.b.ambient_poll_once()   # 夹具拨过一个旁听周期；断言只看公开结果
        self.b.ambient_poll_once()
        self.assertEqual(len(self.e.sent), before_poll, '旁听自动关闭时不该每个周期给主人发错误或别的消息：' + repr(self.e.sent[before_poll:]))
        st = self.cmd('/status')
        self.assertIn('旁听', st, st)
        self.assertTrue('关' in st or '不支持' in st or 'structured_output' in st, st)
        self.assertTrue('structured_output' in st or '结构化' in st or '不支持' in st, st)
        self.assertEqual(self.runs(agent), [], '没有 structured_output 能力时不该起旁听模型')
        self.assert_clean(st + '\n' + self.visible())
        log = self.e.inst / 'logs' / 'bridge.log'
        tail = log.read_text(encoding='utf-8', errors='replace')[-4000:] if log.exists() else ''
        self.assert_clean(tail)
        self.assertEqual([l for l in tail.splitlines() if ' ERROR ' in l], [], tail)

    def test_ambient_turns_off_without_structured_output_and_status_says_why(self):
        # 用走 ACP 传输的 agy 代表“没有 structured_output”的一家：agy 走 stream-json 起有了这个能力（官方 --json-schema），agy acp 没有这个参数
        self.t.T.setdefault('agents', {})['agy'] = dict(self.t.T['agents'].get('agy') or {}, transport='acp')
        self.ambient_off_check('agy')

    def test_ambient_turns_off_with_devin_only_too(self):
        self.ambient_off_check('devin')

    def compact_skip_check(self, agent, reply):
        self.install(agent); self.ready(agent)
        d = self.default_for('compact'); self.assertFalse(d['ok'], d)
        self.cmd(f'/model 主控 {agent}')
        self.assertIn(reply, self.say('先聊一句'), self.e.out()[-1000:])
        key = 'p2p:oc_p'
        self.assertIn(key, self.b.sessions)
        s = self.b.sessions[key]
        s.update(started=True, ctx=200000, last=time.time() - 51 * 60)
        n = len(self.runs(agent))
        before_sweep = len(self.e.sent)
        self.b.compact_sweep(time.time())   # 夹具拨到压缩时机；断言只看公开结果和假程序调用
        self.e.drain()
        self.assertEqual(len(self.e.sent), before_sweep, '不支持压缩时应当静默跳过，不该给主人发错误：' + repr(self.e.sent[before_sweep:]))
        st = self.cmd('/status')
        self.assertIn('压缩', st, st)
        self.assertTrue('不支持' in st or '跳过' in st, st)
        self.assertTrue(agent in st.lower() or (agent == 'agy' and 'antigravity' in st.lower()), st)
        self.assertEqual(len(self.runs(agent)), n, '不支持压缩时不该再叫这家做压缩')
        self.assert_clean(st + '\n' + self.visible())

    def test_compact_is_skipped_when_controller_agent_has_no_compact_capability(self):
        self.compact_skip_check('agy', 'AGY-REPLY FIRST')

    def test_compact_is_skipped_with_devin_only_too(self):
        self.compact_skip_check('devin', 'DEVIN-REPLY FIRST')

    def retro_analysis_check(self, agent, mark):
        self.install(agent); self.ready(agent)
        d = self.default_for('retro'); self.assertEqual((d['ok'], d['agent']), (True, agent), d)
        x = self.e.task(status='done')
        self.t.event(x['id'], 'done', '做完了')
        data = self.cmd('/retro 3')
        self.assertIn('最近 3 天', data, data)
        before = len(self.e.sent)
        out = self.cmd('/retro 复盘')
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        text = out + '\n' + '\n'.join(str(x[2]) for x in self.e.sent[before:])
        self.assertIn('最近', text, text)
        self.assertIn(mark, text, text + '\n' + self.e.out()[-1200:])
        self.assertTrue(self.runs(agent), f'复盘分析应当交给缺省 retro 智能体 {agent}')
        self.assert_clean(text)

    def test_retro_analysis_goes_to_default_retro_agent(self):
        self.retro_analysis_check('agy', 'AGY-REPLY')

    def test_retro_analysis_goes_to_devin_when_devin_is_default(self):
        self.retro_analysis_check('devin', 'DEVIN-REPLY')

    def test_retro_without_any_agent_gives_data_and_explanation(self):
        self.install()
        d = self.default_for('retro'); self.assertFalse(d['ok'], d)
        x = self.e.task(status='done')
        self.t.event(x['id'], 'done', '做完了')
        data = self.cmd('/retro 3')
        self.assertIn('最近 3 天', data, data)
        before = len(self.e.sent)
        out = self.cmd('/retro 复盘')
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        text = out + '\n' + '\n'.join(str(x[2]) for x in self.e.sent[before:])
        self.assertIn('最近', text, text)
        self.assertTrue(('没有可用' in text or '没有一家' in text or '不能分析' in text or '只看数据' in text), text)
        self.assertEqual(self.rows(), [], '一家都没有时不该起任何智能体')
        self.assert_clean(text)


class ClaudeGuardTest(Base):
    enable_ambient = True

    def test_claude_controller_chat_and_resume_are_unchanged(self):
        self.install('agy', claude=True); self.ready('agy')
        out = self.say('第一句')
        self.assertIn('做完了', out, self.e.out()[-1200:])
        out = self.say('第二句')
        self.assertIn('做完了', out, self.e.out()[-1200:])
        calls = self.claude_calls()
        self.assertGreaterEqual(len(calls), 2, calls)
        self.assertTrue(any('--resume' in c['argv'] for c in calls[1:]), calls)
        self.assertEqual(self.runs('agy'), [], '装了 Claude 时主控仍先用 Claude')

    def test_claude_failure_reply_is_unchanged(self):
        self.install(claude=True)
        self.break_claude()
        out = self.say('会失败的一句')
        self.assertEqual(out, '我这边卡壳了，再发一次我会开个新会话接着来。', out)

    def test_claude_ambient_still_calls_claude_with_json_schema(self):
        self.install(claude=True)
        now = time.strftime('%Y-%m-%d %H:%M')
        msgs = []
        self.lark_messages(msgs)
        self.assertIn('开始旁听', self.cmd('/listen on', chat='oc_g', chat_type='group'))
        msgs.append({'message_id': 'om_amb1', 'create_time': now, 'content': '群里有人说话', 'sender': {'id': 'ou_x', 'name': '某甲', 'sender_type': 'user'}})
        n = len(self.claude_calls())
        self.b.ambient_poll_once(); self.b.ambient_poll_once()
        new = self.claude_calls()[n:]
        self.assertTrue(any('--json-schema' in c['argv'] for c in new), new)

    def test_claude_compact_still_compacts_with_resume(self):
        self.install(claude=True)
        self.assertIn('做完了', self.say('先聊一句'))
        key = 'p2p:oc_p'
        self.b.sessions[key].update(started=True, ctx=200000, last=time.time() - 51 * 60)
        n = len(self.claude_calls())
        self.b.compact_sweep(time.time()); self.e.drain()
        new = self.claude_calls()[n:]
        self.assertTrue(any(c['prompt'].startswith('/compact') and '--resume' in c['argv'] for c in new), new)

    def test_claude_retro_analysis_is_unchanged(self):
        self.install(claude=True)
        self.make_claude_retro_capable()
        x = self.e.task(status='done')
        self.t.event(x['id'], 'done', '做完了')
        before = len(self.e.sent)
        out = self.cmd('/retro 复盘')
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        text = out + '\n' + '\n'.join(str(x[2]) for x in self.e.sent[before:])
        self.assertIn('CLAUDE-RETRO-ANALYSIS', text, text)
        self.assertTrue(any(c['prompt'].strip() and '--model' in c['argv'] and 'opus' in c['argv'] for c in self.claude_calls()), self.claude_calls())

    def test_claude_reset_default_receipt_is_unchanged(self):
        self.install(claude=True)
        self.cmd('/model 主控 opus')
        out = self.cmd('/model 主控 默认')
        self.assertEqual(out, '智能体换回 Claude。主控换成 Claude Code · 模型和思考档未固定，由 Claude Code 当场决定 · 固定：/model 主控 opus xhigh，下一轮生效。', out)


if __name__ == '__main__':
    unittest.main()
