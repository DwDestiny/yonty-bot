"""没装 Claude 时的任务运行、交接、独立验收：黑盒验收测试。

Input:  test_ops_cmds.Harness 的临时实例；PATH 只带夹具的干净目录，agy、devin、claude 都是假程序；
        任务经 tasks.py plan/dispatch 公开命令派出去，经 bridge 的调度节拍转成 running，再经 tasks.py run 这个任务入口同步跑完；
        断言只看主人的斜杠命令、tasks.py 回执、假智能体记下的调用、发给主人的消息、/status、/task
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按 acc-nc-task 的接口约定写；不联网，不跑真的 agy、devin、claude。
        假智能体用相邻的 <名字>.mode 文件扮演 ok、crash、timeout、wait；每次收到任务提示都在 calls.jsonl 记一行。
"""
import json, os, re, shlex, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_ops_cmds_b as OB  # noqa: E402
from test_acc_agent_discover import AGY_MODELS, DEVIN_MODELS  # noqa: E402

AGY_MODEL = 'gemini-4-neon-high'
DEVIN_MODEL = 'swe-2-high'

FAKE_AGY = r'''#!%(py)s
import json, os, sys, time
D = %(dir)r
a = sys.argv[1:]
def rd(name, default=''):
    p = os.path.join(D, name)
    return open(p).read().strip() if os.path.exists(p) else default
def rec(kind, prompt='', extra=None):
    d = {'prog': 'agy', 'kind': kind, 'argv': a, 'cwd': os.getcwd(), 'prompt': prompt}
    if extra: d.update(extra)
    open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps(d, ensure_ascii=False) + '\n')
if a[:1] == ['--version']: print('agy 1.0.0'); sys.exit(0)
if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox'); sys.exit(0)
if a == ['models']:
    rec('probe'); print('Fetching available models...'); sys.stdout.write(rd('agy.models')); sys.exit(0)
line = sys.stdin.readline()
try: prompt = json.loads(line)['message']['content']
except Exception: prompt = line
rec('run', prompt)
mode = rd('agy.mode', 'ok')
if mode == 'wait':
    deadline = time.time() + 20
    while not os.path.exists(os.path.join(D, 'release')) and time.time() < deadline: time.sleep(0.05)
elif mode == 'timeout': time.sleep(30)
elif mode == 'crash': sys.exit(1)
model = a[a.index('--model') + 1] if '--model' in a else 'unknown'
conv = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv-task'
print(json.dumps({'event': 'init', 'init': {'model': model}, 'conversation_id': conv}), flush=True)
text = '摘要：agy 做了一半' if prompt.startswith('[交接]') else 'agy 做完了'
print(json.dumps({'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE', 'step_type': 'agent_response', 'text_delta': text, 'usage': {}}}), flush=True)
print(json.dumps({'event': 'result', 'result': {'conversation_id': conv, 'status': 'SUCCESS', 'response': text, 'usage': {}}}), flush=True)
'''

FAKE_DEVIN = r'''#!%(py)s
import json, os, sys, time
D = %(dir)r
a = sys.argv[1:]
def rd(name, default=''):
    p = os.path.join(D, name)
    return open(p).read().strip() if os.path.exists(p) else default
def rec(kind, prompt='', extra=None):
    d = {'prog': 'devin', 'kind': kind, 'argv': a, 'cwd': os.getcwd(), 'prompt': prompt}
    if extra: d.update(extra)
    open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps(d, ensure_ascii=False) + '\n')
if a[:1] == ['--version']: print('devin 1.0.0'); sys.exit(0)
if a[:2] == ['auth', 'status']: rec('probe'); sys.stdout.write(rd('devin.auth', 'Not logged in\n')); sys.exit(0)
if a[:2] == ['models', 'list']: rec('probe'); sys.stdout.write(rd('devin.models')); sys.exit(0)
mode = rd('devin.mode', 'ok')
w = lambda o: (sys.stdout.write(json.dumps(o) + '\n'), sys.stdout.flush())
note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'sid-task', 'update': u}})
want = a[a.index('--model') + 1] if '--model' in a else 'swe-2-high'
def split(name):
    speed = 'ultrafast' if name.endswith('-lightning') else 'standard'
    base = name[:-len('-lightning')] if speed == 'ultrafast' else name
    head, _, tail = base.rpartition('-')
    return tail if tail in ('low', 'medium', 'high', 'xhigh', 'max') else 'high', speed
thought, speed = split(want)
st = {'model': want, 'thought_level': thought, 'speed': speed}
def options():
    vals = {'model': [want], 'thought_level': ['low', 'medium', 'high', 'xhigh', 'max'], 'speed': ['standard', 'ultrafast']}
    return [{'id': k, 'name': k, 'type': 'select', 'currentValue': st[k], 'options': [{'value': v, 'name': v} for v in vals[k]]} for k in ('model', 'thought_level', 'speed')]
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
    if meth == 'initialize': w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
    elif meth in ('session/new', 'session/load'):
        rec('session', extra={'method': meth, 'sid': p.get('sessionId')})
        w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': 'sid-task'} if meth == 'session/new' else {}, configOptions=options())})
    elif meth == 'session/set_config_option':
        k, v = p.get('configId'), p.get('value')
        if k in st: st[k] = v
        w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
    elif meth == 'session/prompt':
        prompt = (p.get('prompt') or [{}])[0].get('text', '')
        rec('run', prompt, {'box': os.environ.get('YB_SHELL_BOX', '')})   # 服务这一轮交给钩子的改写箱（P1b MR6）：带读边界又给了 shell 的活才有
        if mode == 'wait':
            deadline = time.time() + 20
            while not os.path.exists(os.path.join(D, 'release')) and time.time() < deadline: time.sleep(0.05)
        elif mode == 'timeout': time.sleep(30)
        elif mode == 'crash': sys.exit(1)
        text = '摘要：devin 做了一半' if prompt.startswith('[交接]') else 'devin 做完了'
        note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': text}})
        w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1}}})
'''


class NoClaudeTask(OC.Harness):
    """四种命令行环境共用的夹具。PATH 只由假程序目录、实例夹具 bin、去掉 claude 的系统目录组成。"""
    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-nctask-')); self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for n, src in (('agy', FAKE_AGY), ('devin', FAKE_DEVIN)):
            p = self.fdir / n; p.write_text(src % {'py': sys.executable, 'dir': str(self.fdir)}); p.chmod(0o755)
        (self.fdir / 'agy.models').write_text(AGY_MODELS)
        (self.fdir / 'devin.models').write_text(DEVIN_MODELS)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        self.set_agents({})
        parts = [str(self.fdir), str(self.e.bin), A.sys_path()]
        path = os.pathsep.join(x for x in parts if x)
        old = os.environ['PATH']; os.environ['PATH'] = path; self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = path
        self.path = path
        self.e.meminfo(64, 60)
        self.plan_n = 0
        self.visible_base = 0

    # ---------- 场景 ----------
    def set_tasks(self, **kv):
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8'))
        for k, v in kv.items():
            if v is None: cfg['tasks'].pop(k, None); self.t.T.pop(k, None)
            else: cfg['tasks'][k] = json.loads(json.dumps(v)); self.t.T[k] = json.loads(json.dumps(v))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
    def set_agents(self, agents): self.set_tasks(agents=agents)

    def assert_clean_path(self, claude):
        for n in ('agy', 'devin'):
            hit = shutil.which(n, path=self.path)
            if (self.fdir / n).exists():
                self.assertEqual(os.path.realpath(hit or ''), os.path.realpath(self.fdir / n), f'PATH 里的 {n} 必须是假程序')
        hit = shutil.which('claude', path=self.path)
        if claude:
            self.assertEqual(os.path.realpath(hit or ''), os.path.realpath(self.e.bin / 'claude'), f'PATH 混进了真的 claude：{hit}')
        else:
            self.assertIsNone(hit, f'没装 Claude 的场景里 PATH 混进了 claude：{hit}')
        for d in self.path.split(os.pathsep):
            if d not in (str(self.fdir), str(self.e.bin)):
                self.assertFalse(os.path.exists(os.path.join(d, 'claude')), f'系统目录 {d} 里有 claude，夹具 PATH 不干净')

    def environment(self, *have, claude=False):
        """只保留点名的假 agy/devin；claude=False 时连夹具的假 claude 也从 PATH 里拿掉。"""
        for n in ('agy', 'devin'):
            if n not in have: (self.fdir / n).unlink(missing_ok=True)
        if not claude: (self.e.bin / 'claude').unlink(missing_ok=True)
        self.assert_clean_path(claude)
        if 'agy' in have: self.assertIn(AGY_MODEL, self.cmd(f'/agents default agy {AGY_MODEL}'))
        if 'devin' in have: self.assertIn(DEVIN_MODEL, self.cmd(f'/agents default devin {DEVIN_MODEL}'))
        self.cmd('/agents refresh')
        self.visible_base = len(self.e.sent)

    def configure_agents(self, max_min=None):
        """显式配置两家（写 config.json），给超时用例一个尽量短的单家时限。"""
        conf = {}
        for n, m in (('agy', AGY_MODEL), ('devin', DEVIN_MODEL)):
            if (self.fdir / n).exists():
                conf[n] = {'bin': str(self.fdir / n), 'model': m, 'repos': [str(self.e.repo)]}
                if max_min is not None: conf[n]['max_min'] = max_min
        self.set_agents(conf)
        self.cmd('/agents refresh')
        self.visible_base = len(self.e.sent)

    def mode(self, name, mode):
        p = self.fdir / f'{name}.mode'
        if mode == 'ok': p.unlink(missing_ok=True)
        else: p.write_text(mode)

    # ---------- 公开入口 ----------
    def cmd(self, text, **kw):
        """主人在私聊发斜杠命令；返回这条消息收到的回复。"""
        ev = self.e.ev(text, **kw); n = len(self.e.sent)
        self.b.dispatch(ev); self.e.drain()
        return '\n'.join(c for a, mid, c in self.e.sent[n:] if a == 'reply' and mid == ev['message_id'])

    def lead(self): return self.e.lead_task() or self.e.wake_lead()
    def run_as(self, tid, args, stdin=''):
        self.b.grant(os.getpid(), {'task': tid})
        try: return self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())

    def agents_default(self, purpose='task_run', repo='proj'):
        lead = self.lead()
        r = self.run_as(lead['id'], ['agents', '--do', 'default', '--purpose', purpose, '--repo', repo])
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        self.assertEqual(len(lines), 1, r.stdout + r.stderr)
        return json.loads(lines[0])

    def agents_list(self, repo='proj'):
        lead = self.lead()
        r = self.run_as(lead['id'], ['agents', '--do', 'list', '--repo', repo])
        lines = [l for l in r.stdout.splitlines() if l.strip()]
        self.assertEqual(len(lines), 1, r.stdout + r.stderr)
        d = json.loads(lines[0])
        self.assertTrue(d['ok'], d)
        return {a['name']: a for a in d['agents']}

    def configure_devin_outside_project(self):
        """两家都显式配置；devin 的 repos 写的是另一个项目（老实例留下的名单，已停用：权限跟成员走，不影响它能不能接 proj 的活）。"""
        other = self.e.work / 'elsewhere'; os.makedirs(other, exist_ok=True)
        conf = {
            'agy': {'bin': str(self.fdir / 'agy'), 'model': AGY_MODEL, 'repos': [str(self.e.repo)]},
            'devin': {'bin': str(self.fdir / 'devin'), 'model': DEVIN_MODEL, 'repos': [str(other)]},
        }
        self.set_agents(conf)
        self.cmd('/agents refresh')
        self.visible_base = len(self.e.sent)

    def dispatch_task(self, title='主', extra=()):
        """走 tasks.py plan + dispatch 派一个没指定智能体的任务（extra 可公开指定验收、成员等），返回 (短名, 数字 id, 派活回执)。"""
        lead = self.lead()
        self.plan_n += 1
        task_title = ('主', '副', '三')[self.plan_n - 1]
        body = "先定底座\n任务:\n- 主 | src |\n- 副 | src | | 独立：验收夹具要同时有两个新任务\n- 三 | src | | 独立：验收夹具要同时有两个新任务\n- 评审 | | 主\n"
        steps = ([OB.plan(body=body)] if self.plan_n == 1 else []) + [OB.dispatch(self.e.repo, title=task_title, extra=extra)]
        for args, stdin in steps:
            r = self.run_as(lead['id'], args, stdin)
            try: rec = json.loads(r.stdout.strip().splitlines()[-1])
            except Exception: self.fail('tasks.py 回执不是 JSON：' + r.stdout + r.stderr)
            self.assertTrue(rec['ok'], rec)
        msg = rec.get('msg', '')
        m = re.search(r'proj#(\d+)', msg)
        self.assertTrue(m, '派活回执里要有任务短名：' + msg)
        # 夹具里负责人这一轮是人工拉起的：让它像真任务一样交完话结束，不占并行名额；随后走调度节拍把派出去的活转成 running。
        self.t.update(lead['id'], status='done', posted=99)
        self.e.tick()
        return 'proj#' + m.group(1), int(m.group(1)), rec

    def run_task(self, ref):
        tid = int(ref.rsplit('#', 1)[1])
        self.e.tick()
        r = self.e.cli('run', str(tid))
        for _ in range(2):
            self.b.delivery_tick(); self.e.tick()
        return r

    def slash_task(self, ref, full=True):
        return self.cmd(f'/task {"info " if full else ""}{ref}')

    def reports(self, ref):
        """主人收到的这个任务的任务回报（斜杠命令的当场回复不算）。"""
        return [str(c) for _, _, c in self.e.sent[self.visible_base:]
                if ref in str(c) and ('结论：' in str(c) or '服务提醒' in str(c) or '任务回报' in str(c))]

    def visible(self, ref=None):
        """主人能看到的字：IM 里发来的、/task 两个详略、/status。"""
        parts = [str(c) for _, _, c in self.e.sent[self.visible_base:]]
        if ref: parts.extend((self.slash_task(ref), self.slash_task(ref, full=True)))
        parts.append(self.cmd('/status'))
        return '\n'.join(parts)

    def rows(self):
        f = self.fdir / 'calls.jsonl'
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []
    def runs(self):
        return [r for r in self.rows() if r['kind'] == 'run']
    def attempts(self):
        """真正让一家做任务的调用；失败后用原会话要一段“[交接]”摘要不算又试了一次。"""
        return [r for r in self.runs() if not r.get('prompt', '').startswith('[交接]')]
    def attempt_seq(self):
        return [r['prog'] for r in self.attempts()]
    def run_order(self):
        out = []
        for r in self.runs():
            if r['prog'] not in out: out.append(r['prog'])
        return out

    def assert_clean_human_text(self, text):
        for bad in ('FileNotFoundError', 'Errno', 'Traceback', 'No such file'):
            self.assertNotIn(bad, text)
    def has_agent(self, text, name):
        low = text.lower()
        words = {'agy': ('agy', 'antigravity'), 'devin': ('devin',), 'claude': ('claude', 'claude code')}[name]
        return any(w in low for w in words)

    def assert_blocked_cleanly(self, ref, *tried):
        text = self.visible(ref)
        self.assertTrue('卡住' in text or 'BLOCKED' in text, text)
        self.assertIn('没有可以接手的智能体', text, text)
        for n in tried: self.assertTrue(self.has_agent(text, n), text)
        self.assert_clean_human_text(text)

    # ---------- 1：没指定智能体的任务能跑完并写明实际哪一家 ----------
    def test_agy_only_unspecified_task_finishes_and_names_actual_agent(self):
        self.environment('agy')
        d = self.agents_default('task_run', 'proj'); self.assertEqual((d['ok'], d['agent']), (True, 'agy'), d)
        ref, _, _ = self.dispatch_task('agy家跑')
        self.run_task(ref)
        detail, text = self.slash_task(ref), self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertTrue(self.reports(ref), '主人没有收到这个任务的任务回报：' + text)
        shown = detail + '\n' + '\n'.join(self.reports(ref))
        self.assertTrue('agy' in shown.lower() or 'antigravity' in shown.lower(), '任务详情或回报要写明实际是哪一家：' + shown)
        self.assertEqual(self.attempt_seq(), ['agy'], self.rows())

    def test_devin_only_unspecified_task_finishes_and_names_actual_agent(self):
        self.environment('devin')
        d = self.agents_default('task_run', 'proj'); self.assertEqual((d['ok'], d['agent']), (True, 'devin'), d)
        ref, _, _ = self.dispatch_task('devin家跑')
        self.run_task(ref)
        detail, text = self.slash_task(ref), self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertTrue(self.reports(ref), '主人没有收到这个任务的任务回报：' + text)
        shown = detail + '\n' + '\n'.join(self.reports(ref))
        self.assertIn('devin', shown.lower(), '任务详情或回报要写明实际是哪一家：' + shown)
        self.assertEqual(self.attempt_seq(), ['devin'], self.rows())

    # ---------- 2：失败、超时沿缺省顺序交接，事件文字写清从谁到谁、为什么 ----------
    def test_failed_first_agent_hands_over_to_next_and_event_says_from_to_why(self):
        self.environment('agy', 'devin')
        self.mode('agy', 'crash')
        ref, _, _ = self.dispatch_task('失败后换人')
        self.run_task(ref)
        text = self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertEqual(self.attempt_seq(), ['agy', 'devin'], self.rows())
        low = text.lower()
        self.assertTrue(self.has_agent(text, 'agy'), text); self.assertTrue(self.has_agent(text, 'devin'), text)
        a_positions = [p for p in (low.find('agy'), low.find('antigravity')) if p >= 0]
        self.assertLess(min(a_positions), low.index('devin'), '交接文字要先写从谁、再写换到谁：' + text)
        self.assertTrue(any(w in text for w in ('失败', '没跑完', '异常', '退出')), '交接文字要写为什么：' + text)
        self.assertNotIn('claude', [r['prog'] for r in self.rows()])

    def test_timed_out_first_agent_hands_over_to_next(self):
        self.environment('agy', 'devin')
        self.configure_agents(max_min=0.02)
        self.mode('agy', 'timeout')
        ref, _, _ = self.dispatch_task('超时后换人')
        self.run_task(ref)
        text = self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertEqual(self.attempt_seq(), ['agy', 'devin'], self.rows())
        self.assertTrue(any(w in text for w in ('超时', '太久', '时间到')), text)

    def test_never_hands_over_to_claude_when_it_is_not_installed(self):
        self.environment('agy')
        self.mode('agy', 'crash')
        ref, _, _ = self.dispatch_task('不换给没装的')
        self.run_task(ref)
        self.assertNotIn('claude', [r['prog'] for r in self.rows()])
        self.assert_blocked_cleanly(ref, 'agy')

    def test_handover_ignores_stale_repos_list_of_next_agent(self):
        """下一家本身可用，配置里留着的 repos 名单写的是另一个项目：名单已停用（权限跟成员走），照样算可交接，失败后换过去；文字里不说“可用范围”“试点”。"""
        self.environment('agy', 'devin')
        self.configure_devin_outside_project()
        d = self.agents_default('task_run', 'proj'); self.assertEqual((d['ok'], d['agent']), (True, 'agy'), d)
        self.mode('agy', 'crash')
        ref, _, _ = self.dispatch_task('下一家名单写着别处')
        self.run_task(ref)
        text = self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertEqual(self.attempt_seq(), ['agy', 'devin'], self.rows())
        self.assertNotIn('可用范围', text); self.assertNotIn('试点', text)

    # ---------- 3：没有可交接的，干净地卡住 ----------
    def test_all_candidates_failed_blocks_with_tried_agents_and_no_traceback(self):
        self.environment('agy', 'devin')
        self.mode('agy', 'crash'); self.mode('devin', 'crash')
        ref, _, _ = self.dispatch_task('两家都失败')
        self.run_task(ref)
        self.assertEqual(self.attempt_seq(), ['agy', 'devin'], self.rows())
        self.assert_blocked_cleanly(ref, 'agy', 'devin')

    def test_no_agent_at_all_blocks_without_starting_or_traceback(self):
        self.environment()
        ref, _, _ = self.dispatch_task('一家都没有')
        self.run_task(ref)
        self.assertEqual(self.runs(), [])
        self.assert_blocked_cleanly(ref)

    # ---------- 4：带已批权限的成员任务失败后照样换智能体（权限跟成员走）；换过去那家的 shell 进箱，项目外没批的路径仍读不到 ----------
    def test_member_task_with_approved_permissions_hands_over_and_keeps_its_read_boundary(self):
        """主幕僚裁定（MR6 CI 后）：MR5 起权限跟成员走，agy 失败后交给 Devin 是对的；MR6 起 Devin 的 shell 进箱，已批的项目外读权限不放宽。"""
        self.environment('agy', 'devin')
        lead = self.lead()
        shared = self.e.work / 'shared'; os.makedirs(shared, exist_ok=True)
        (shared / 'notes.txt').write_text('已批的共享材料\n', encoding='utf-8')
        unapproved = self.e.work / 'not-approved'; os.makedirs(unapproved, exist_ok=True)   # 项目外、没批过的目录
        (unapproved / 'secret.txt').write_text('没批的项目外材料\n', encoding='utf-8')
        add = self.run_as(lead['id'], ['member', '--do', 'add', '--name', '小权', '--repo', str(self.e.repo),
                                       '--intro', '测试成员', '--objective', '把活做好', '--agent', 'agy',
                                       '--read', str(shared), '--why', '要读共享目录'])
        self.assertTrue(json.loads(add.stdout.strip().splitlines()[-1])['ok'], add.stdout + add.stderr)
        self.assertIn('批了', self.cmd('/approve m1'), '用主人的公开批准入口把项目外权限批给小权')
        self.mode('agy', 'crash')
        ref, _, _ = self.dispatch_task('带权限的活', extra=('--member', '小权'))
        self.run_task(ref)
        self.assertEqual(self.attempt_seq(), ['agy', 'devin'], self.rows())
        text = self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        # Devin 那一轮的 shell 跑在箱里：服务开工时把改写箱交给这一轮（在 Devin 进程的环境里），钩子把 shell 命令改写进这个箱再执行
        box = [r for r in self.attempts() if r['prog'] == 'devin'][-1].get('box') or ''
        self.assertTrue(box.startswith(shutil.which('bwrap') or '\0'), '服务要把 shell 的改写箱交给 Devin 这一轮：' + (box or 'Devin 进程的环境里没有改写箱'))
        cur = self.t.load(int(ref.rsplit('#', 1)[1]))
        ag = self.t.agents.get(self.t._me(), cur)
        env = self.e.clean_env(); env.update({k: str(v) for k, v in dict(self.t.run_env(cur), **ag.env(self.t._me(), cur)).items()}); env['YB_SHELL_BOX'] = box
        def shell_read(path):
            """Devin 的 exec 读一个文件：钩子改写后的命令交给 /bin/sh 真跑（真 bwrap）。返回 (改写后的命令, 退出码, 钩子的输出)。"""
            data = {'hook_event_name': 'PreToolUse', 'tool_name': 'exec', 'tool_input': {'command': 'cat ' + shlex.quote(str(path))}, 'tool_use_id': 'acc-boxed-1'}
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'devin-hook'], input=json.dumps(data), capture_output=True, text=True, env=env, timeout=60)
            out = r.stdout + r.stderr
            lines = [x for x in r.stdout.strip().splitlines() if x.strip()]
            self.assertTrue(lines and lines[-1].startswith('YB-HOOK-RESULT-V1 '), 'Devin 的钩子没有给出结论\n' + out[-400:])
            rest = lines[-1][len('YB-HOOK-RESULT-V1 '):]
            head, sep, tail = rest.partition(' ')   # 固定成功标记后可能有一个字节数，再是 JSON
            o = json.loads(tail if sep and head.isdigit() else rest)
            upd = o.get('updatedInput') or (o.get('hookSpecificOutput') or {}).get('updatedInput') or {}
            cmd = upd.get('command') or ''
            x = subprocess.run(['/bin/sh', '-c', cmd], cwd=cur['worktree'], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)
            return cmd, x.returncode, out
        cmd, rc, out = shell_read(shared / 'notes.txt')
        self.assertTrue(cmd.startswith(box) and rc == 0, 'Devin 那一轮读已批的项目外文件：命令要改进箱里，读得到\n' + out[-400:])
        cmd, rc, out = shell_read(unapproved / 'secret.txt')
        self.assertTrue(cmd.startswith(box) and rc != 0, 'Devin 那一轮读项目外没批的路径：进了箱就读不到\n' + out[-400:])
        self.assert_clean_human_text(text)

    # ---------- 5：独立验收没有 structured_output 能力时标未做，任务照常 ----------
    def test_accept_task_without_structured_output_capability_is_marked_not_done(self):
        # 用 devin 代表“没有 structured_output”的一家：agy 走 stream-json 起有了这个能力（官方 --json-schema），不能再代表这一类
        self.environment('devin')
        d = self.agents_default('accept', 'proj')
        self.assertFalse(d['ok'], 'devin 没有 structured_output，accept 用途不该选中它：' + str(d))
        ref, _, _ = self.dispatch_task('要独立验收', extra=('--accept',))
        self.run_task(ref)
        text = self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertIn('独立验收未做', text, text)
        self.assertIn('structured_output', text, text)
        self.assertNotIn('独立验收通过', text.replace('独立验收未做', ''), text)
        self.assertEqual(self.attempt_seq(), ['devin'], self.rows())

    # ---------- 6：装了 Claude 的守卫 ----------
    def test_claude_installed_unspecified_task_still_uses_claude_and_detail_is_unchanged(self):
        self.environment('agy', 'devin', claude=True)
        d = self.agents_default('task_run', 'proj'); self.assertEqual((d['ok'], d['agent']), (True, 'claude'), d)
        ref, _, _ = self.dispatch_task(' Claude 守卫 ')
        self.run_task(ref)
        detail = self.slash_task(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), self.visible(ref))
        self.assertIn('Claude Code · sonnet · 思考 medium', detail, detail)
        self.assertIn('claude --resume', detail, detail)
        self.assertEqual(self.run_order(), [], '假 Claude 走实例夹具自己的记录；这里只核对外部两家没被叫来跑任务')

    def test_claude_installed_acceptance_behavior_is_unchanged(self):
        self.environment('agy', 'devin', claude=True)
        d = self.agents_default('accept', 'proj'); self.assertEqual((d['ok'], d['agent']), (True, 'claude'), d)
        ref, _, _ = self.dispatch_task('验收守卫', extra=('--accept',))
        self.run_task(ref)
        text = self.visible(ref)
        self.assertIn('完成', self.slash_task(ref, full=False), text)
        self.assertIn('没有独立验收', text, text)
        self.assertIn('Claude Code', self.slash_task(ref), text)

    # ---------- 7：/agents use 只影响新任务 ----------
    def test_agents_use_applies_to_new_tasks_not_already_running_one(self):
        self.environment('agy', 'devin')
        self.assertTrue(self.cmd('/agents use agy').strip())
        self.mode('agy', 'wait')
        ref1, id1, _ = self.dispatch_task('先跑的')
        proc = subprocess.Popen([sys.executable, str(self.e.inst / 'tasks.py'), 'run', str(id1)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.e.clean_env())
        try:
            for _ in range(100):
                if any(r['prog'] == 'agy' for r in self.runs()): break
                if proc.poll() is not None: break
                time.sleep(0.03)
            self.assertTrue(any(r['prog'] == 'agy' for r in self.runs()), '第一个任务应当已经由 agy 起跑')
            self.assertTrue(self.cmd('/agents use devin').strip())
            ref2, id2, _ = self.dispatch_task('后派的')
        finally:
            (self.fdir / 'release').write_text('go')
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, out[-400:] + err[-800:])
        self.run_task(ref2)
        first = [r for r in self.runs() if r['prog'] == 'agy']
        second = [r for r in self.runs() if r['prog'] == 'devin']
        self.assertTrue(first, self.rows()); self.assertTrue(second, self.rows())
        self.assertIn('完成', self.slash_task(ref1, full=False), self.visible(ref1))
        self.assertIn('完成', self.slash_task(ref2, full=False), self.visible(ref2))
        self.assertNotIn('claude', [r['prog'] for r in self.rows()])


if __name__ == '__main__':
    unittest.main()
