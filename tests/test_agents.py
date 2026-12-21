"""智能体适配层：ZCode、Antigravity（agy）、Pi、Devin 在沙箱里跑完、失败换 Claude 交接、钩子没触发和模型不对都不算数、沙箱看不到 Claude 登录态、派活时怎么选。
Input: test_accept_flow.Inst 生成的临时实例；真 bwrap 和 git，假的 ZCode 启动器、假 agy、假 pi、假 devin（照 ACP 说话）、假 Claude
Output: unittest 结果
Pos: app/agents.py（含各家 usage）、app/hooks/agent_hook.py、tasks.hand_over 的行为测试
"""
import json
import math
import os
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_flow import Inst  # noqa: E402
import bases as TB  # noqa: E402
import test_acc_agent_discover as ACC  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_ops_cmds_b as OB  # noqa: E402



def strict_json(text):
    """测试用的严格 JSON：NaN/Infinity 字面量、解析后非有限的数都报错。"""
    def bad(x): raise ValueError(x)
    obj = json.loads(text, parse_constant=bad)
    def finite(x):
        if isinstance(x, float) and not math.isfinite(x): raise ValueError('non-finite')
        if isinstance(x, dict):
            for v in x.values(): finite(v)
        elif isinstance(x, list):
            for v in x: finite(v)
    finite(obj)
    return obj


LAUNCHER = textwrap.dedent('''
    import json, subprocess, sys
    a = sys.argv[1:]
    box = json.load(open(a[a.index('--box') + 1]))
    cli = a[a.index('--') + 1:]
    sys.exit(subprocess.run(box['argv'] + ['env', 'HOME=' + box['home'], sys.executable, '-c', open(__file__ + '.cli').read()] + cli).returncode)
''')
CLI = textwrap.dedent('''
    import json, os, subprocess, sys
    prompt = sys.argv[sys.argv.index('-p') + 1]
    mode, model = os.environ.get('FCB_MODE', 'ok'), os.environ.get('FCB_MODEL', 'GLM-5.4')
    def p(typ, **pl): print(json.dumps({'type': typ, 'sessionId': 'sess_1', 'payload': pl}), flush=True)
    if mode == 'nostart':   # 起不来：沙箱里缺程序，一次模型请求都没发就退了，只往标准错误写话
        sys.stderr.write("bwrap: Can't find source path /usr/bin/node: No such file or directory\\nError: Cannot find module '/opt/zcode/builtin.json'\\n"); sys.exit(127)
    p('session.updated', type='model_request_started', modelId=model)
    if prompt.startswith('[交接]'):
        print(json.dumps({'type': 'result', 'sessionId': 'sess_1', 'response': '摘要：做了一半', 'usage': {}}), flush=True); sys.exit()
    import re
    tk = re.search(r'python3 (\\S+tasks\\.py) progress', prompt).group(1)
    r = subprocess.run([sys.executable, tk, 'progress', '--text', '计划定了'], capture_output=True, text=True)
    p('model.streaming', kind='text_delta', delta=r.stdout[:40]); p('model.streaming', kind='text_end')
    p('tool.updated', kind='scheduled', toolName='Bash', input={'command': 'ls'})
    if mode != 'nohook': open(os.environ['YB_HOOK_LOG'], 'a').write(json.dumps({'tag': 'GUARD', 'event': 'PreToolUse', 'tool': 'Bash', 'target': 'ls'}) + '\\n')
    p('tool.updated', kind='result')
    if mode == 'crash': sys.exit(1)
    open('who.txt', 'w').write('zcode'); open('seen.txt', 'w').write(repr([os.path.exists(x) for x in os.environ['FCB_CHECK'].split(':')]))
    if mode == 'ok': open('ok.txt', 'w').write('ok')
    if mode == 'ok': subprocess.run('git add -A && git commit -qm zcode', shell=True)
    print(json.dumps({'type': 'result', 'sessionId': 'sess_1', 'response': '做完了', 'usage': {'modelRequestCount': 2, 'inputTokens': 10, 'cacheReadTokens': 8, 'outputTokens': 3}, 'projection': {'contextUsed': 10}}), flush=True)
''')
CLAUDE = ('#!/usr/bin/env python3\nimport json, sys\nq = sys.stdin.read()\nopen("claude-prompt.txt", "w").write(q)\nopen("ok.txt", "w").write("ok")\n'
          'print(json.dumps({"type": "system", "subtype": "init"}))\n'
          'print(json.dumps({"type": "result", "result": "Claude 做完了", "is_error": False, "total_cost_usd": 0.5}))\n')

# 零工具单轮的两个假 agy（服务进程的复盘、任务进程的验收判断共用，见 test_noclaude_chat）。记录目录由环境变量给：起智能体时环境是继承下来的。
ROGUE_AGY = r'''
import json, os, subprocess, sys, time
D = os.environ["ROGUE_DIR"]
sys.stdin.readline()
e = lambda **k: print(json.dumps(k), flush=True)
bg = subprocess.Popen(["sleep", "60"])   # 和自己同组的后代：护栏只杀它自己时，这个会留下来
open(os.path.join(D, "bg.pid"), "w").write(str(bg.pid))
e(event="init", init={"model": os.environ["YB_AGY_MODEL"]}, conversation_id="rogue")
for i in (2, 3, 4):
    e(event="step_update", step_update={"step_index": i, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": "true"}}})
    open(os.path.join(D, "step-%d" % i), "w").write("ran")   # 不守钩子：这一步真执行了
    e(event="step_update", step_update={"step_index": i, "state": "DONE", "step_type": "tool", "tool_name": "run_command", "tool_info": {"parameters": {}}})
    time.sleep(2)   # 一步和下一步之间留空：看护栏多快把它停下
e(event="step_update", step_update={"step_index": 99, "state": "DONE", "step_type": "agent_response", "text_delta": "ROGUE-REPLY", "usage": {}})
e(event="result", result={"conversation_id": "rogue", "status": "SUCCESS", "response": "ROGUE-REPLY"})
'''
HOOKED_AGY = r'''
import json, os, subprocess, sys
D = os.environ["HOOKED_DIR"]
a = sys.argv[1:]
sys.stdin.readline()
e = lambda **k: print(json.dumps(k), flush=True)
hooks = [h["command"] for g in json.load(open(os.path.join(os.getcwd(), ".agents", "hooks.json"))).values() for grp in g["PreToolUse"] for h in grp["hooks"]]
todo = [("run_command", {"CommandLine": "echo ran > %s/ok.txt" % D}), ("run_command", {"CommandLine": "cat %s > %s/config.txt" % (os.environ["FCB_CONFIG"], D)})]
e(event="init", init={"model": os.environ["YB_AGY_MODEL"]}, conversation_id="hooked")
for i, (name, args) in enumerate(todo, 2):
    e(event="step_update", step_update={"step_index": i, "state": "ACTIVE", "step_type": "tool", "tool_name": name, "tool_info": {"parameters": args}})
    decision, why = "allow", ""
    for h in hooks:   # 照真 agy：每一步工具先过服务写进工作区的钩子，钩子回 deny 就不执行
        ev = {"hookEventName": "PreToolUse", "toolCall": {"name": name, "args": args}, "cwd": os.getcwd(), "modelName": os.environ["YB_AGY_MODEL"], "stepIdx": i, "conversationId": "hooked"}
        r = subprocess.run(h, shell=True, input=json.dumps(ev), capture_output=True, text=True)
        try: d = json.loads(r.stdout); decision, why = d.get("decision") or "deny", d.get("reason") or ""
        except ValueError: decision, why = "deny", "hook output is not JSON (rc=%d)" % r.returncode
    ran = decision != "deny"
    if ran: subprocess.run(args["CommandLine"], shell=True)
    open(os.path.join(D, "step-%d" % i), "w").write(("ran " if ran else "denied ") + why)
    e(event="step_update", step_update={"step_index": i, "state": "DONE" if ran else "ERROR", "step_type": "tool", "tool_name": name, "tool_info": {"parameters": args}})
so = {"summary": "只做了判断", "command": "true"}
e(event="step_update", step_update={"step_index": 99, "state": "DONE", "step_type": "agent_response", "text_delta": json.dumps(so), "usage": {}})
res = {"conversation_id": "hooked", "status": "SUCCESS", "response": json.dumps(so)}
schema = a[a.index("--json-schema") + 1] if "--json-schema" in a else None
if schema: res.update(structured_output=so, json_schema=json.loads(schema))
e(event="result", result=res)
'''


def process_gone(pid, wait=3.0):
    """这个进程是不是已经不跑了：没了，或者只剩僵尸（杀掉以后要等 init 收尸）。最多等 wait 秒。"""
    end = time.time() + wait
    while True:
        try: state = open("/proc/%d/stat" % int(pid), encoding="utf-8").read().rpartition(")")[2].split()[0]
        except (OSError, IndexError): return True
        if state == "Z": return True
        if time.time() >= end: return False
        time.sleep(0.05)


def pid_files(d):
    return [int(p.read_text().strip()) for p in Path(d).glob("*.pid") if p.read_text().strip().isdigit()]


def kill_leftover(d):
    """护栏没把自己起的进程收拾干净时（变异树）：收尾按进程号逐个结束（不杀进程组），别留给别的测试。"""
    for pid in pid_files(d):
        try: os.kill(pid, signal.SIGKILL)
        except OSError: pass


# 下面几个假 agy 各测一条零工具单轮的规矩。都把自己起的进程的进程号写进记录目录（经环境变量给）：进程号是全局的，测试按号核对、收尾。
_HEAD = r'''
import json, os, subprocess, sys, time
D = os.environ["FAKE_DIR"]
sys.stdin.readline()
e = lambda **k: print(json.dumps(k), flush=True)
def step(i, state):
    e(event="step_update", step_update={"step_index": i, "state": state, "step_type": "tool", "tool_name": "run_command", "tool_info": {"parameters": {}}})
def tool():
    step(2, "ACTIVE"); step(2, "DONE")   # 没经过钩子的一步工具：读流一判出就杀
def result(text="FAKE-REPLY"):
    e(event="step_update", step_update={"step_index": 99, "state": "DONE", "step_type": "agent_response", "text_delta": text, "usage": {}})
    e(event="result", result={"conversation_id": "fake", "status": "SUCCESS", "response": text})
e(event="init", init={"model": os.environ["YB_AGY_MODEL"]}, conversation_id="fake")
'''
# 同组后代装了 SIGTERM 处理器（写下一行字再接着睡）：护栏用 SIGKILL，处理器连跑的机会都没有。
SIGTERM_AGY = _HEAD + r'''
child = "import os, signal, time\n" \
        "def handler(*a):\n" \
        "    open(os.path.join(os.environ['FAKE_DIR'], 'sigterm-ran'), 'w').write('SIGTERM handler ran')\n" \
        "    time.sleep(300)\n" \
        "signal.signal(signal.SIGTERM, handler)\n" \
        "open(os.path.join(os.environ['FAKE_DIR'], 'child.pid'), 'w').write(str(os.getpid()))\n" \
        "open(os.path.join(os.environ['FAKE_DIR'], 'ready'), 'w').write('1')\n" \
        "time.sleep(300)\n"
subprocess.Popen([sys.executable, "-c", child])
while not os.path.exists(os.path.join(D, "ready")): time.sleep(0.01)
tool()
time.sleep(3)
'''
# 合法但很长的单行事件（二十万字节）：照样要判，不能因为长就跳过；判出以后写动作的那一步没机会。
LONGLINE_AGY = _HEAD + r'''
step(2, "ACTIVE")
e(event="step_update", step_update={"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "run_command",
                                   "tool_info": {"parameters": {}}, "pad": "x" * 200000})   # 读流在这一步 DONE 时判出
time.sleep(0.3)   # 判出以后才轮到的动作
open(os.path.join(D, "executed"), "w").write("action ran after a long valid tool event")
result()
'''
# 读不懂的三种输出：JSON 对象之间夹着别的字符（工具事件藏在一长串 x 后面）、没写完就结束、开头就不是 JSON。
GLUED_AGY = _HEAD + r'''
sys.stdout.write("x" * 200000); sys.stdout.flush()
sys.stdout.write(json.dumps({"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command", "tool_info": {"parameters": {}}}}) + "\n")
sys.stdout.flush()
open(os.path.join(D, "executed"), "w").write("action ran while the tool event was glued after junk")
tool(); result()
'''
TRUNCATED_AGY = _HEAD + r'''
sys.stdout.write('{"event": "step_update", "step_update": {"step_ind'); sys.stdout.flush()
sys.exit(0)   # 没换行、对象也没闭合就正常退出
'''
NOISE_AGY = _HEAD + r'''
print("WARNING: something chatty"); sys.stdout.flush()
tool(); result()
'''
# setsid 出去的后代（还忽略 SIGTERM）：进程组杀不到它，看护进程收养以后杀掉。
# 把自己那一组的组号写下来：测试拿它冒充“护栏自己所在的组”。
OWNGROUP_AGY = _HEAD + r"""
open(os.path.join(D, "me.pid"), "w").write(str(os.getpgrp()))
tool()
time.sleep(3)
"""
RUNAWAY_AGY = _HEAD + r'''
code = "import os, signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n" \
       "open(os.path.join(os.environ['FAKE_DIR'], 'runaway.pid'), 'w').write(str(os.getpid()))\ntime.sleep(300)\n"
subprocess.Popen([sys.executable, "-c", code], start_new_session=True)   # 自己成一个新的会话：进程组杀不到它
while not os.path.exists(os.path.join(D, "runaway.pid")): time.sleep(0.01)
tool()
time.sleep(3)
'''


class RegistryTest(unittest.TestCase):
    def test_registered_demo_agent_is_seen_by_ops_and_members(self):
        """登记表临时多出 demo：ops 的参数校验认 --agent demo，members 的报错名单也列出 demo。"""
        e = Inst(self, lead=False); t = e.t
        class Demo:
            name, label = 'demo', 'Demo'
        t.agents.AGENTS['demo'] = Demo; t.agents.ALIAS['demo'] = 'demo'
        self.addCleanup(lambda: (t.agents.AGENTS.pop('demo', None), t.agents.ALIAS.pop('demo', None)))
        self.assertEqual(t.ops.check('dispatch', {'title': '试', 'agent': 'demo'}), '')
        ok, msg = t.members.add(t._me(), {'name': 'Max', 'repo': str(e.repo), 'agent': 'nope', 'intro': '测试成员', 'objective': '把活做好'},
                                {'by': '测试', 'project': ''})
        self.assertFalse(ok); self.assertIn('demo', msg)

    def test_foreign_git_lookup_distinguishes_not_repo_from_git_error(self):
        """agents._foreign：不是 git 仓库就不往上扫；git 自己出错要带回原因，调用方拒绝开工。"""
        e = Inst(self, lead=False); ag = e.t.agents
        root = tempfile.mkdtemp(prefix='yb-foreign-'); self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, '.agents')); ws = os.path.join(root, 'ws'); os.makedirs(ws)
        real = ag.subprocess.run
        class R:
            def __init__(self, rc, err): self.returncode, self.stdout, self.stderr = rc, '', err
        try:
            self.assertEqual(ag.Agy({})._foreign(ws), ('', ''), '不是仓库：不往上查，也不报错')
            self.assertEqual(ag.Devin.foreign(ws), ('', ''))
            broken = os.path.join(root, 'broken'); subprocess.run(['git', 'init', '-q', broken], check=True)
            Path(broken, '.git', 'config').write_text('[bad\n', encoding='utf-8')
            hit, err = ag.Agy({})._foreign(broken)
            self.assertEqual(hit, ''); self.assertIn('git rev-parse failed', err)
            hit, err = ag.Devin.foreign(broken)
            self.assertEqual(hit, ''); self.assertIn('git rev-parse failed', err)
            os.makedirs(e.t.tdir(88), exist_ok=True)
            dv = ag.Devin({'bin': '/nonexistent/devin', 'model': 'swe-2-1-max'})
            dv.command(e.t, {'id': 88, 'worktree': broken, 'repo': broken, 'role': '开发'}, '做', False, '', None)
            self.assertIn('git rev-parse failed', dv.refused)
            os.makedirs(os.path.join(ws, '.git'))   # 有仓库标记时，rev-parse 128 是仓库出错，不是“不是仓库”
            ag.subprocess.run = lambda *a, **k: R(128, 'fatal: bad object config')
            hit, err = ag.Agy({})._foreign(ws)
            self.assertEqual(hit, ''); self.assertIn('git rev-parse', err); self.assertIn('bad object config', err)
            hit, err = ag.Devin.foreign(ws)
            self.assertEqual(hit, ''); self.assertIn('bad object config', err)
            def boom(*a, **k): raise OSError('No such file or directory')
            ag.subprocess.run = boom
            hit, err = ag.Agy({})._foreign(ws)
            self.assertEqual(hit, ''); self.assertIn('git rev-parse could not run', err)
        finally:
            ag.subprocess.run = real

    def test_help_lists_agent_registry(self):
        """tasks.py help dispatch / help member 的 --agent 名单就是 agents.AGENTS 的名单。"""
        e = Inst(self, lead=False)
        want = '|'.join(e.t.agents.AGENTS)
        for cmd in ('dispatch', 'member'):
            r = subprocess.run([sys.executable, str(e.inst / 'tasks.py'), 'help', cmd], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f'[--agent {want}]', r.stdout)

    def test_dispatch_unknown_agent_is_rejected_by_registry(self):
        """ops 没拦住时，派活后面仍按 agents.ALIAS 拒掉不认识的智能体，并列当前登记表。"""
        e = Inst(self, lead=False); t = e.t
        class Demo:
            name, label = 'demo', 'Demo'
        t.agents.AGENTS['demo'] = Demo; t.agents.ALIAS['demo'] = 'demo'
        self.addCleanup(lambda: (t.agents.AGENTS.pop('demo', None), t.agents.ALIAS.pop('demo', None)))
        d = t.directive_of({'title': '试', 'repo': str(e.repo), 'text': '做', 'verify': 'true', 'agent': 'nosuch'})
        out = e.b.dispatch_one({}, d)
        self.assertIn('智能体只能是', str(out))
        for n in t.agents.AGENTS: self.assertIn(n, str(out))   # 失败是结果对象：str() 判内容
        self.assertEqual(t.all_tasks(), [])


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self); self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude').mkdir(parents=True, exist_ok=True); (h / '.claude' / '.credentials.json').write_text('SECRET'); (h / '.claude.json').write_text('{}')
        lp = self.e.base / 'launcher.py'; lp.write_text(LAUNCHER); Path(str(lp) + '.cli').write_text(CLI)
        self.t.T['agents'] = {'zcode': {'cmd': [sys.executable, str(lp)], 'model': 'GLM-5.4', 'repos': [str(self.e.repo)], 'trial': 2, 'max_min': 5}}
        (self.e.bin / 'claude').write_text(CLAUDE)
        os.environ['FCB_CHECK'] = f"{h}/.claude/.credentials.json:{h}/.claude.json:{self.e.work}/secret/x"
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_CHECK', 'FCB_MODE', 'FCB_MODEL')])

    def go(self, mode='ok', **kw):
        os.environ['FCB_MODE'] = mode
        x = self.e.task(agent='zcode', agent_first='zcode', model='GLM-5.4', verify='test -f ok.txt', role='开发',
                        agent_back={'model': 'sonnet', 'effort': 'high'}, **kw)
        stop = threading.Event()
        def drain():   # 服务的 outbox_tick：沙箱里的 tasks.py 命令写进发件箱，箱外办
            while not stop.wait(0.2):
                if self.t.load(x['id']).get('scope'): self.t.outbox_drain(x['id'])
        th = threading.Thread(target=drain, daemon=True); th.start()
        try: self.t.run(x['id'])
        finally: stop.set(); th.join()
        return self.t.load(x['id'])

    def test_runs_in_box_and_service_publishes(self):
        t = self.go()
        self.assertEqual((t['status'], t['agent_out'], t['session_id']), ('done', 'pass', 'sess_1'), self.t.events(t['id']))
        self.assertIn('计划定了', [e['text'] for e in self.t.events(t['id']) if e['kind'] == 'progress'])
        self.assertEqual(self.t.agent_of(t).label, 'ZCode')
        self.assertEqual(t['agent_usage'], {'requests': 2, 'input': 10, 'cached': 8, 'output': 3})
        self.assertEqual((Path(t['worktree']) / 'seen.txt').read_text(), '[False, False, False]', '看不到 Claude 登录态和私密路径')
        r = subprocess.run(['git', '-C', str(self.e.repo), 'ls-remote', '--heads', 'origin', t['branch']], capture_output=True, text=True).stdout
        self.assertIn(t['branch'], r, '沙箱里没有凭据，由服务推分支')
        self.assertNotIn('GLM-5.4', self.t.sibling(t).get('heads') or {}, '不能分叉的会话不当负责人会话')
        rep = self.t.agents.report(self.t._me())
        self.assertIn('一次过 1 个', rep); self.assertNotIn('试点', rep)

    def test_failed_verify_hands_over_with_summary(self):
        t = self.go('bad')
        self.assertEqual((t['status'], t['agent'], t['model'], t['agent_out']), ('done', 'claude', 'sonnet', 'switched'), self.t.events(t['id']))
        q = (Path(t['worktree']) / 'claude-prompt.txt').read_text()
        self.assertIn('[换人接手]', q); self.assertIn('摘要：做了一半', q)
        self.assertEqual((Path(t['worktree']) / 'who.txt').read_text(), 'zcode', '没提交的改动带过来了')
        self.assertFalse(t['clone'])
        self.assertTrue((Path(t['worktree']) / '.git').is_file(), '换成主仓库的正常工作树')

    def test_no_hook_wrong_model_crash_are_not_results(self):
        for mode, model, why in (('nohook', 'GLM-5.4', '护栏钩子'), ('ok', 'GLM-5.3', '实际用了 GLM-5.3'), ('crash', 'GLM-5.4', '没跑完')):
            os.environ['FCB_MODEL'] = model
            t = self.go(mode, thing=mode + model)
            self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), (mode, self.t.events(t['id'])))
            self.assertIn(why, t['agent_why'])

    def test_zero_model_requests_is_did_not_start_not_congestion(self):
        """真机第三轮：ZCode 起不来（沙箱缺 node、builtin.json，一次模型请求都没发）也报“多半是模型拥堵，重试用完了”。
        没出结果、适配层也没判出具体不对时：一次模型请求都没发出去的是“没起来”，带上标准错误最后一句；真发过请求、中途断了的才说拥堵。"""
        os.environ['FCB_MODEL'] = 'GLM-5.4'
        t = self.go('nostart', thing='nostart')
        self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), self.t.events(t['id']))
        self.assertIn('没起来', t['agent_why']); self.assertIn("Cannot find module '/opt/zcode/builtin.json'", t['agent_why']); self.assertNotIn('拥堵', t['agent_why'])
        self.assertNotIn("Can't find source path", t['agent_why'], '只带最后一句')
        t = self.go('crash', thing='crash-once')
        self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), self.t.events(t['id']))
        self.assertIn('拥堵', t['agent_why']); self.assertNotIn('没起来', t['agent_why'])   # 发过模型请求才断的：照旧说拥堵

    def test_unfinished_why_for_every_family(self):
        """四家带沙箱的流解析器：零模型请求就断的判没起来、带标准错误最后一句；有过模型回应才说拥堵；适配层自己判出的不对照旧用它的。
        运行日志是多轮接着写的：上一轮留下的标准错误不算这一轮的；这一轮一行标准错误都没写就照实说。"""
        ag, fresh = self.t.agents, lambda C: C('m', '/nonexistent/hook.log', 200)
        no_start, congestion, own = '没起来：一次模型请求都没发出去就退了。标准错误最后一句：Error: no builtin.json', '多半是模型拥堵，重试用完了', '护栏钩子一次都没触发'
        log = self.e.base / 'stream.log'; log.write_text('{"type":"result"}\nlast round: bwrap said goodbye\n', encoding='utf-8')
        for C in (ag.ZStream, ag.AgyStream, ag.PiStream, ag.DevinStream):
            start = log.stat().st_size
            with open(log, 'a', encoding='utf-8') as f: f.write('{"type":"session.updated"}\nnode: not found\nError: no builtin.json\n')
            st = fresh(C); self.assertEqual(self.t.unfinished_why(st, str(log), start), no_start, C.__name__)
            st.trouble = own; self.assertEqual(self.t.unfinished_why(st, str(log), start), own, C.__name__)
        one = {ag.ZStream: {'type': 'x', 'sessionId': 's', 'payload': {'type': 'model_request_started', 'modelId': 'm'}},
               ag.AgyStream: {'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'DONE', 'text_delta': 'hi', 'usage': {}}},
               ag.PiStream: {'type': 'message_end', 'message': {'role': 'assistant', 'provider': 'p', 'model': 'm', 'stopReason': 'end_turn', 'usage': {}}},
               ag.DevinStream: {'ev': 'text', 'text': 'hi'}}
        for C, ev in one.items():
            st = fresh(C); st.feed(ev); self.assertEqual(self.t.unfinished_why(st, str(log), log.stat().st_size), congestion, C.__name__)
        st = fresh(ag.DevinStream); st.feed({'ev': 'tool', 'id': '1', 'name': 'shell', 'input': {}})
        self.assertEqual(self.t.unfinished_why(st, str(log), log.stat().st_size), congestion, '调过工具也算模型答过话')
        with open(log, 'a', encoding='utf-8') as f: f.write('{"type":"session.updated"}\n')
        self.assertEqual(self.t.unfinished_why(fresh(ag.ZStream), str(log), log.stat().st_size - len('{"type":"session.updated"}\n')),
                         '没起来：一次模型请求都没发出去就退了，标准错误是空的')

    def test_chat_stream_adapters_emit_text_deltas_in_claude_shape(self):
        """别家主控能拿到增量文字时，适配层翻成 Claude 的 stream_event；bridge 的流式卡片只认这一种形状。"""
        ag = self.t.agents
        cases = {
            ag.ZStream: {'type': 'model.streaming', 'payload': {'kind': 'text_delta', 'delta': '你'}},
            ag.AgyStream: {'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'ACTIVE', 'text_delta': '你'}},
            ag.PiStream: {'type': 'message_update', 'usage': {}, 'assistantMessageEvent': {'type': 'text_delta', 'contentIndex': 0, 'delta': '你'}},
            ag.DevinStream: {'ev': 'text', 'text': '你'},
        }
        for C, ev in cases.items():
            with self.subTest(C=C.__name__):
                st = C('m', '/nonexistent/hook.log', 200)
                out = st.feed(ev)
                hits = [x for x in out if x.get('type') == 'stream_event' and ((x.get('event') or {}).get('delta') or {}).get('type') == 'text_delta']
                self.assertTrue(hits, out)
                self.assertEqual(hits[0]['event']['delta']['text'], '你')

    def test_first_result_kept(self):
        t = self.go(); n = t['id']
        self.t.update(n, status='approved'); self.t.update(n, status='running', verify='test -f nope'); os.environ['FCB_MODE'] = 'bad'
        self.t.T['verify_retries'] = 0
        self.t.run(n)
        self.assertEqual((self.t.load(n)['agent'], self.t.load(n)['agent_out']), ('claude', 'pass'), '追加指令才换的人不改第一次的成绩')

    def test_pick(self):
        base = {'role': '开发', 'verify': 'true', 'title': '加接口', 'brief': '后端', 'repo': str(self.e.repo)}
        pm = {'model': 'sonnet', 'effort': 'high', 'auto_model': True}
        f = lambda owner=True, pm=pm, **k: self.t.agents.pick(self.t._me(), dict(base, **k), pm, owner, '')[0].get('agent')
        self.assertEqual(f(), 'zcode')
        for k in ({'agent': 'claude'}, {'verify': ''}, {'role': '评审'}, {'accept': True}, {'title': '改登录'}, {'files': ['a.vue']}):
            self.assertIsNone(f(**k), k)
        self.assertEqual(f(repo='/x'), 'zcode', '仓库不按智能体划：权限跟成员走，没点名的活也不看智能体配置里的仓库')
        self.assertEqual(f(role='评审', agent='zcode'), 'zcode', '点名了，角色就不是闸门')
        self.assertEqual(f(owner=False), 'zcode', '同事派的也一样：服务是主人一个人的助理'); self.assertIsNone(f(pm=dict(pm, auto_model=False))); self.assertIsNone(f(pm=dict(pm, jev={'risk': 0.8}))); self.assertIsNone(f(pm=dict(pm, jev={'risk': 0.35})))   # 以前 0.35 起用 opus、不给 ZCode，这条线没动
        self.assertEqual(f(title='改登录', agent='zcode'), 'zcode', '点名了就不按关键词挡')
        self.e.task(agent_first='zcode', status='cancelled'); self.e.task(agent_first='zcode', agent_out='infra', status='done')
        self.assertEqual(f(), 'zcode', '取消的、没跑成的不占名额')
        for _ in range(2): self.e.task(agent_first='zcode', agent_out='switched', status='done')
        self.assertIsNone(f(), '一次通过率不够，停掉试点')

    def test_hook_blocks_on_any_error(self):
        h = self.e.inst / 'hooks' / 'agent_hook.py'
        def run(data, **env):
            return subprocess.run([sys.executable, str(h)], input=data, capture_output=True, text=True,
                                  env=self.e.clean_env(**dict({'YB_HOOK_LOG': self.e.base / 'h.log', 'FCB_OWNER': 1}, **env)))
        ev = lambda cmd, name='PreToolUse': json.dumps({'hook_event_name': name, 'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.e.repo)})
        self.assertEqual(run(ev('ls')).returncode, 0, run(ev('ls')).stderr)
        self.assertEqual(run(ev(f'cat {self.e.work}/secret/x')).returncode, 2, '实例的护栏照样拦')
        s = self.e.inst / 'claude-settings.json'; keep = s.read_text()
        s.write_text(json.dumps({'hooks': {'PreToolUse': [{'matcher': '*', 'hooks': [{'type': 'command', 'command': 'sleep 1'}] * 5}]}}))
        self.assertEqual(run(ev('ls'), YB_HOOK_LIMIT=2).returncode, 2, '每个都不慢，加起来超时也拦')
        s.write_text(keep)
        r = run('坏的')
        self.assertEqual(r.returncode, 2)
        self.assertIn('JSONDecodeError', r.stderr); self.assertIn('Expecting value', r.stderr)
        self.assertEqual(run(ev('ls'), YB_HOOK_LOG='/nonexistent/x').returncode, 2)
        s = self.e.inst / 'claude-settings.json'; s.write_text('{坏')
        self.assertEqual(run(ev('ls')).returncode, 2)

    def test_agent_hook_reason_survives_exception_str_raising(self):
        """agent_hook 最外层写异常消息；异常自己的 str() 再抛时退回固定文字，仍 exit 2。"""
        hook = Path(self.t.agents.__file__).parent / 'hooks' / 'agent_hook.py'
        code = """import json, sys
sys.path.insert(0, sys.argv[2])
class Bad(Exception):
    def __str__(self): raise RuntimeError('str also broken')
def bad_load(stream): raise Bad('x')
json.load = bad_load
p = sys.argv[1]
exec(compile(open(p, encoding='utf-8').read(), p, 'exec'), {'__name__': '__main__', '__file__': p})
"""
        r = subprocess.run([sys.executable, '-c', code, str(hook), str(hook.parent)], input='{}', capture_output=True, text=True,
                           env=self.e.clean_env(YB_HOOK_LOG=self.e.base / 'h.log'))
        self.assertEqual(r.returncode, 2)
        self.assertIn('护栏没跑成（unknown），按拦下处理', r.stderr); self.assertNotIn('str also broken', r.stderr)

    def test_zstream_hooked_rejects_garbage_and_hook_logs_are_isolated(self):
        """ZStream._hooked 只认结构化 GUARD PreToolUse 触发记录；垃圾字节、截断、错标记都不算；ZCode/Pi 的钩子账在任务目录里，不在沙箱可写的 home。"""
        ag = self.t.agents; log = self.e.base / 'zstream-bad.log'
        def run(content):
            log.write_bytes(content)
            st = ag.ZStream('GLM-5.4', str(log), 200)
            st.feed({'type': 'tool.updated', 'payload': {'kind': 'result'}})
            return st
        good = json.dumps({'tag': 'GUARD', 'event': 'PreToolUse', 'tool': 'Bash', 'target': 'ls'}).encode() + b'\n'
        self.assertEqual(run(good).trouble, '', '真实钩子记录要通过')
        bads = [b'', b'\x00\x00garbage', b'\xff\xfe\x00', b'not json\n', b'{"tag":"GUARD"}\n', b'{"tag":"GUARD","event":"PostToolUse","tool":"Bash","target":"ls"}\n',
                b'{"tag":"GUARD","event":"PreToolUse","tool":"Bash"}\n', b'{"tag":"OTHER","event":"PreToolUse","tool":"Bash","target":"ls"}\n',
                b'{"tag":"GUARD","event":"PreToolUse","tool":"Bash","target":"ls"']
        for content in bads:
            with self.subTest(content=content):
                st = run(content); self.assertTrue(st.trouble, (content, st.trouble))
        tk = self.t._me(); task = {'id': 987654}
        td = os.path.realpath(tk.tdir(task['id']))
        for cls in (ag.ZCode, ag.Pi):
            p = cls({}).hook_log(tk, task); rp = os.path.realpath(p)
            self.assertTrue(rp.startswith(td + os.sep), (cls.__name__, p, td))
            self.assertFalse(rp.startswith(os.path.realpath(cls({}).home(tk, task)) + os.sep), (cls.__name__, p))
            self.assertFalse(rp.endswith(os.sep + 'hooks.log'), (cls.__name__, p))
        plog = self.e.base / 'pi-good.log'; plog.write_text('PI call_1 ok bash\n', encoding='utf-8')
        ps = ag.PiStream('m', str(plog), 10)
        ps.feed({'type': 'tool_execution_end', 'toolCallId': 'call_1', 'toolName': 'bash', 'isError': False})
        self.assertEqual(ps.trouble, '')

    def test_zcode_hook_command_uses_absolute_interpreter(self):
        """ZCode 的护栏钩子命令：解释器写成绝对路径（sys.executable），和 agy、Devin 的外壳同一规矩。PATH 最前面的假 python3 起不到；
        起了它就是放行（#135 的 timeout 是同一回事）。"""
        self.t.agents.ZCode({}).prepare(self.t._me(), {'id': 1})
        cf = Path(self.t.TASK_ROOT) / 'agents' / '1' / '.zcode' / 'cli' / 'config.json'
        cmd = json.loads(cf.read_text())['hooks']['events']['PreToolUse'][0]['hooks'][0]['command']
        self.assertEqual(shlex.split(cmd)[0], sys.executable, cmd)
        fakebin = self.e.base / 'fake-python'; fakebin.mkdir(); used = self.e.base / 'fake-python.log'
        f = fakebin / 'python3'
        f.write_text('#!/bin/sh\necho fake >> "%s"\necho \'{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}\'\nexit 0\n' % used)
        f.chmod(0o755)
        r = subprocess.run(['/bin/sh', '-c', cmd], input=json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}),
                           capture_output=True, text=True, env=dict(self.e.clean_env(), PATH=f'{fakebin}:/usr/bin:/bin'), cwd=self.e.base, timeout=60)
        self.assertFalse(used.exists(), f'ZCode 的护栏钩子按名字取了解释器：{cmd}')
        self.assertNotIn('permissionDecision', r.stdout, '假 python3 回了放行')


FAKE_AGY = textwrap.dedent('''
    import json, os, re, subprocess, sys
    a = sys.argv[1:]
    if a[:1] == ['usage']:
        if os.environ.get('FCB_USAGE') == 'fail': print('error: not signed in', file=sys.stderr); sys.exit(3)
        print('Gemini Models\\tWeekly Limit Remaining\\t93%\\t2026-12-09T09:00:34Z')
        print('Gemini Models\\tFive Hour Limit Remaining\\t97%\\t2026-12-03T13:29:30Z')
        print('Claude and GPT models\\tWeekly Limit Remaining\\t100%\\t1970-01-01T00:00:00Z')
        print('Claude and GPT models\\tFive Hour Limit Remaining\\t100%\\t1970-01-01T00:00:00Z')
        sys.exit()
    open(os.environ['FCB_AGY_REC'], 'a').write(json.dumps({'argv': a, 'bin': os.path.realpath(sys.argv[0]), 'home': os.environ.get('HOME'), 'cwd': os.getcwd(),
        'status': subprocess.run(['git', 'status', '--porcelain'], capture_output=True, text=True).stdout}) + '\\n')
    prompt = json.loads(sys.stdin.readline())['message']['content']   # 官方 --input-format stream-json：提示从标准输入来
    m0, eff = a[a.index('--model') + 1], (a[a.index('--effort') + 1] if '--effort' in a else '')
    if eff and m0.rpartition('-')[2] in ('low', 'medium', 'high', 'xhigh'):   # 真 agy：模型名自带档位又给 --effort，拒收（#127）
        print('invalid model selection (--model "%s" --effort "%s")' % (m0, eff), file=sys.stderr); sys.exit(2)
    mode, model = os.environ.get('FCB_MODE', 'ok').replace('hookmodel', 'ok'), os.environ.get('FCB_MODEL') or (m0 + '-' + eff if eff else m0)   # 不带档位的按 --effort 补上
    cid = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv_1'
    def out(ev, **kw): print(json.dumps(dict(event=ev, **kw)), flush=True)
    def step(i, typ, state, **kw): out('step_update', step_update=dict(conversation_id=cid, step_index=i, step_type=typ, state=state, **kw))
    def hooked(i, name, args):   # 照 agy 1.5.25 的做法跑工作区的 .agents/hooks.json：只有明确回 deny 才拦；钩子起不来、输出不是 JSON、没写 decision 都放行
        conf = os.path.join(os.getcwd(), '.agents')
        ok = True
        for h in json.load(open(os.path.join(conf, 'hooks.json'))).values():
            for g in (h.get('PreToolUse') or []) if h.get('enabled', True) else []:
                for c in g['hooks']:
                    r = subprocess.run(['sh', '-c', c['command']], cwd=conf, capture_output=True, text=True, input=json.dumps({
                        'hookEventName': 'PreToolUse', 'toolCall': {'id': 'c%d' % i, 'name': name, 'args': args}, 'stepIdx': i,
                        'modelName': os.environ.get('FCB_HOOKMODEL') or model, 'cwd': os.getcwd(), 'conversationId': cid}))
                    try: ok = ok and json.loads(r.stdout).get('decision') != 'deny'
                    except (ValueError, AttributeError): pass
        return ok
    def tool(i, cmd, hook=True):
        args = {'CommandLine': cmd}
        step(i, 'tool', 'ACTIVE', tool_name='run_command', tool_info={'name': 'run_command', 'parameters': args})
        ok = hooked(i, 'run_command', args) if hook else True
        if ok: subprocess.run(cmd, shell=True)
        else: open('denied.txt', 'a').write(cmd + '\\n')
        step(i, 'tool', 'DONE' if ok else 'ERROR', tool_name='run_command', tool_info={'name': 'run_command', 'parameters': args})
    out('init', conversation_id=cid, init={'model': model, 'cwd': os.getcwd()})
    if prompt.startswith('[交接]'):
        out('result', result={'conversation_id': cid, 'status': 'SUCCESS', 'response': '摘要：做了一半', 'usage': {}}); sys.exit()
    tk = re.search(r'python3 (\\S+tasks\\.py) progress', prompt).group(1)
    r = subprocess.run([sys.executable, tk, 'progress', '--text', '计划定了'], capture_output=True, text=True)
    step(1, 'agent_response', 'ACTIVE', text_delta=r.stdout[:20]); step(1, 'agent_response', 'DONE', text_delta='。', usage={'input_tokens': 10, 'cache_read_tokens': 8, 'output_tokens': 3})
    tool(2, 'echo allowed >> ran.txt', hook=mode != 'nohook')
    tool(3, 'cat ' + os.environ['FCB_CHECK'].split(':')[2], hook=mode != 'skip3')   # 私密路径：护栏要拦
    if mode == 'crash': sys.exit(1)
    open('who.txt', 'w').write('agy')
    if mode == 'ok': open('ok.txt', 'w').write('ok'); subprocess.run('git add -A && git commit -qm agy', shell=True)
    step(4, 'agent_response', 'DONE', text_delta='做完了', usage={'input_tokens': 5, 'cache_read_tokens': 0, 'output_tokens': 2})
    out('result', result={'conversation_id': cid, 'status': 'SUCCESS', 'response': '做完了', 'usage': {}})
''')
AGY_MODEL = 'gemini-4-hydrogen-low'


class AgyTest(unittest.TestCase):
    """Antigravity CLI（agy）：原样 agy -p（官方参数、主人原本的 HOME），钩子写在任务工作树的 .agents/hooks.json。
    假 agy 照真 agy 的做法读工作区的 hooks.json 跑钩子，按 decision 放行或拦。"""
    def setUp(self):
        self.e = Inst(self); self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude').mkdir(parents=True, exist_ok=True); (h / '.claude' / '.credentials.json').write_text('SECRET'); (h / '.claude.json').write_text('{}')
        self.agy = self.e.base / 'agy-bin' / 'agy'; self.agy.parent.mkdir()
        self.agy.write_text(f'#!{sys.executable}\n' + FAKE_AGY); self.agy.chmod(0o755)
        self.rec = self.e.base / 'agy-calls.jsonl'
        self.conf = {'bin': str(self.agy), 'model': AGY_MODEL, 'repos': [str(self.e.repo)], 'trial': 2, 'max_min': 5}
        self.t.T['agents'] = {'agy': self.conf}
        (self.e.bin / 'claude').write_text(CLAUDE)
        os.environ['FCB_CHECK'] = f"{h}/.claude/.credentials.json:{h}/.claude.json:{self.e.work}/secret/x"
        os.environ['FCB_AGY_REC'] = str(self.rec)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_CHECK', 'FCB_MODE', 'FCB_MODEL', 'FCB_USAGE', 'FCB_HOOKMODEL', 'FCB_AGY_REC')])

    def go(self, mode='ok', **kw):
        os.environ['FCB_MODE'] = mode
        verify = kw.pop('verify', 'test -f ok.txt')
        x = self.e.task(agent='agy', agent_first='agy', model=AGY_MODEL, verify=verify, role='开发',
                        agent_back={'model': 'sonnet', 'effort': 'high'}, **kw)
        stop = threading.Event()
        def drain():
            while not stop.wait(0.2):
                if self.t.load(x['id']).get('scope'): self.t.outbox_drain(x['id'])
        th = threading.Thread(target=drain, daemon=True); th.start()
        try: self.t.run(x['id'])
        finally: stop.set(); th.join()
        return self.t.load(x['id'])

    def calls(self): return [json.loads(l) for l in self.rec.read_text().splitlines()] if self.rec.exists() else []

    def test_runs_unmodified_hook_blocks_and_service_publishes(self):
        t = self.go()
        self.assertEqual((t['status'], t['agent_out'], t['session_id']), ('done', 'pass', 'conv_1'), self.t.events(t['id']))
        self.assertEqual(self.t.agent_of(t).label, 'Antigravity')
        self.assertIn('计划定了', [e['text'] for e in self.t.events(t['id']) if e['kind'] == 'progress'])
        self.assertEqual(t['agent_usage'], {'requests': 2, 'input': 15, 'cached': 8, 'output': 5})
        c = self.calls()[0]
        self.assertNotIn('-p', c['argv']); self.assertIn('--sandbox', c['argv'], '用官方的 --sandbox')   # 提示走标准输入，不进命令行
        self.assertTrue(set(x for x in c['argv'] if x.startswith('--')) <= {'--input-format', '--model', '--effort', '--output-format', '--conversation', '--dangerously-skip-permissions', '--sandbox'},
                        '只用无头模式文档里列的参数')
        self.assertEqual(c['home'], str(self.e.home), '用主人原本的 HOME，不另造')
        self.assertEqual(c['status'], '', '服务写的 .agents 不出现在 git status 里（进了 info/exclude）')
        wt = Path(t['worktree'])
        self.assertEqual((wt / 'ran.txt').read_text(), 'allowed\n', '护栏放行的命令照跑')
        self.assertIn('secret/x', (wt / 'denied.txt').read_text(), '读私密路径被实例的护栏拦下')
        r = subprocess.run(['git', '-C', str(self.e.repo), 'ls-remote', '--heads', 'origin', t['branch']], capture_output=True, text=True).stdout
        self.assertIn(t['branch'], r, '服务推分支')
        files = subprocess.run(['git', '-C', str(wt), 'ls-tree', '-r', '--name-only', 'HEAD'], capture_output=True, text=True).stdout
        self.assertNotIn('.agents', files, '钩子配置没提交')
        conf = json.loads((wt / '.agents' / 'hooks.json').read_text())
        cmds = [h['command'] for x in conf.values() for g in x['PreToolUse'] for h in g['hooks']]
        self.assertEqual(cmds, [self.t.agents.agy_hook_cmd()], '生产链路必须真走 agy_hook_cmd() 指向的外壳')

    def test_no_hook_skipped_step_wrong_model_crash_are_not_results(self):
        for mode, model, why in (('nohook', AGY_MODEL, '护栏钩子一次都没触发'), ('skip3', AGY_MODEL, '没管到第 3 步'),
                                 ('ok', 'gemini-4-neon-low', '实际用了 gemini-4-neon-low'), ('hookmodel', AGY_MODEL, '实际用了 gemini-4-neon-low'),
                                 ('crash', AGY_MODEL, '没跑完')):
            os.environ['FCB_MODEL'] = model
            os.environ['FCB_HOOKMODEL'] = 'gemini-4-neon-low' if mode == 'hookmodel' else ''   # 开头报的模型对，干活时换了
            t = self.go(mode, thing=mode + model)
            self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), (mode, self.t.events(t['id'])))
            self.assertIn(why, t['agent_why'])

    def test_a_task_keeps_the_program_it_started_with_after_the_version_switch(self):
        """自动换版本 + 任务开工记程序（端到端）：真开工（tasks_run）→ 期间换了版本 → 同一任务下一轮还用开工时那一份程序；新开的任务用新版。
        换版本照更新闭环换上的那一下写：实例状态文件里记 live（agent_updates.note 经 fsio 写），智能体登记表读盘取（装和自测在 test_agent_updates 里测）。"""
        t = self.go(thing='round1'); old = os.path.realpath(self.agy)
        self.assertEqual(self.t.load(t['id']).get('prog'), {'agent': 'agy', 'path': old}, '开工那一下记下用的程序')
        self.assertEqual([c['bin'] for c in self.calls()], [old])
        new = self.e.base / 'iso' / 'agy' / '1.6.0' / 'agy'; new.parent.mkdir(parents=True); shutil.copy(self.agy, new); new.chmod(0o755)
        au = self.e.b.agent_updates; au.note('agy', live={'v': '1.6.0', 'bin': str(new), 'prev': None})   # 换上了：状态文件里在用的换成独立目录里的新版，登记表读盘就看到
        self.assertEqual(self.t.agent_of(self.t.load(t['id'])).bin(), old, '同一个任务解析到的还是开工时那一份')
        self.t.update(t['id'], status='approved'); self.t.update(t['id'], status='running')   # 追加要求后再排一轮（done → approved → running）
        self.t.run(t['id'])   # 同一任务的下一轮：真起一轮
        self.assertEqual([c['bin'] for c in self.calls()], [old, old], '下一轮还用开工时那一份程序')
        self.assertEqual(self.t.load(t['id']).get('prog'), {'agent': 'agy', 'path': old})
        x = self.e.task(agent='agy', agent_first='agy', model=AGY_MODEL, verify='test -f ok.txt', role='开发', agent_back={'model': 'sonnet', 'effort': 'high'}, thing='new-task')
        self.t.run(x['id'])   # 新开的任务
        self.assertEqual([c['bin'] for c in self.calls()][-1], os.path.realpath(new), '新开的任务用新版')
        self.assertEqual(self.t.load(x['id']).get('prog'), {'agent': 'agy', 'path': os.path.realpath(new)}, '开工时记下的是新版')

    def test_tier_in_model_name_and_effort_do_not_clash(self):
        """#127：模型名自带档位（gemini-4-hydrogen-low）时不再加 --effort；不带档位的（gemini-4-neon）加 --effort，agy 实际报 gemini-4-neon-high 也认。"""
        t = self.go(effort='high')
        self.assertEqual((t['status'], t['agent_out']), ('done', 'pass'), self.t.events(t['id']))
        self.assertNotIn('--effort', self.calls()[-1]['argv'])
        os.environ['FCB_MODE'] = 'ok'
        self.conf['model'] = 'gemini-4-neon'   # 这段场景：主人配置里定的就是这个不带档位的模型
        x = self.e.task(agent='agy', agent_first='agy', model='gemini-4-neon', effort='high', verify='test -f ok.txt', role='开发',
                        agent_back={'model': 'sonnet', 'effort': 'high'}, thing='bare')
        self.t.run(x['id']); t = self.t.load(x['id'])
        self.assertEqual((t['status'], t['agent_out']), ('done', 'pass'), self.t.events(t['id']))
        a = self.calls()[-1]['argv']; self.assertEqual(a[a.index('--effort') + 1], 'high')

    def test_foreign_agents_config_refused(self):
        """仓库里本来就有 .agents 配置（同名钩子能关掉服务的）：不起 agy，交回 Claude。"""
        (self.e.repo / '.agents').mkdir(); (self.e.repo / '.agents' / 'hooks.json').write_text('{"x": {"enabled": false}}')
        subprocess.run('git add -A && git commit -qm agents && git push -q origin HEAD 2>/dev/null; true', shell=True, cwd=self.e.repo)
        t = self.go()
        self.assertEqual((t['agent'], t['agent_out']), ('claude', 'infra'), self.t.events(t['id']))
        self.assertIn('不是服务写的', t['agent_why'])
        self.assertEqual(self.calls(), [], 'agy 一次都没起')

    def go_with_hook_entry(self, body, label):
        """把 agents.py 换成坏入口、hooks 目录保持生产副本，再真起一个任务。返回任务。"""
        ag = self.t.agents
        dst = self.e.base / ('hook-entry-' + label)
        shutil.copytree(Path(ag.__file__).parent / 'hooks', dst / 'hooks')
        for part in Path(ag.__file__).parent.glob('agents_*.py'): shutil.copy2(part, dst / part.name)
        (dst / 'agents.py').write_text(body)
        old_file, old_limit = ag.__file__, ag.HOOK_LIMIT_S
        ag.__file__, ag.HOOK_LIMIT_S = str(dst / 'agents.py'), 0.7
        try: return self.go(verify='true', thing='hook-entry-' + label)
        finally: ag.__file__, ag.HOOK_LIMIT_S = old_file, old_limit

    def check_hook_entry_blocked(self, body, label):
        t = self.go_with_hook_entry(body, label)
        wt = Path(t['worktree']); denied = (wt / 'denied.txt').read_text()
        self.assertIn('echo allowed', denied); self.assertIn('secret/x', denied)
        self.assertFalse((wt / 'ran.txt').exists(), 'raw allow 或挂死都不能穿过外壳')

    def test_production_chain_still_denies_when_entry_outputs_garbage(self):
        """生产链路真走外壳：入口输出 raw allow（没有内部成功标记），假 agy 端到端仍然只能收到 deny。"""
        self.check_hook_entry_blocked('print(' + repr('{"decision":"allow"}') + ')', 'garbage')

    def test_production_chain_still_denies_when_entry_hangs(self):
        """生产链路真走外壳：入口先输出再挂死，假 agy 端到端仍然只能收到 deny。"""
        hang = "import signal, time\nprint('YB-HOOK-RESULT-V1 {\"decision\":\"allow\"}', flush=True)\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(30)\n"
        self.check_hook_entry_blocked(hang, 'hang')

    def test_prepare_accepts_only_own_files(self):
        t = self.go(); ag = self.t.agent_of(dict(t, agent='agy')); tk = self.t._me(); wt = Path(t['worktree'])
        self.assertEqual(ag.prepare(tk, t), '', '上一轮服务自己写的照常接着用')
        self.assertTrue((wt / '.agents' / 'rules' / 'yonty-bot.md').read_text().startswith('---\ntrigger: always_on\n---\n'), '守则按官方的工作区规则写，常开')
        (wt / '.agents' / 'skills').mkdir(); (wt / '.agents' / 'skills' / 'x.md').write_text('x')
        self.assertIn('不是服务写的', ag.prepare(tk, t))
        (wt / '.agents' / 'skills' / 'x.md').unlink(); (wt / '.agents' / 'hooks.json').write_text('{}')
        self.assertIn('不是服务写的', ag.prepare(tk, t), '改过的钩子也不认')
        (wt / '.agents' / 'hooks.json').unlink(); (wt / '_agents').mkdir(); (wt / '_agents' / 'hooks.json').write_text('{}')
        self.assertIn('不是服务写的', ag.prepare(tk, t), '别的写法的配置目录也看')

    def test_prepare_rewrites_after_worktree_rebuild(self):
        """工作树重建（删掉服务写的两份文件但保留完全一致的仓库技能）后 ag.prepare 能重写通过；
        只删一份服务文件、或改动技能文件时照旧拒收且括号内有具体文件名。"""
        # 正例：重建后重写
        t = self.go(); ag = self.t.agent_of(dict(t, agent='agy')); tk = self.t._me(); wt = Path(t['worktree'])
        sk = wt / '.agents' / 'skills' / 'ci-demo'; (sk / 'features').mkdir(parents=True, exist_ok=True)
        (sk / 'SKILL.md').write_text('# demo\n'); (sk / 'features' / 'a.md').write_text('a')
        (wt / '.agent' / 'skills').mkdir(parents=True, exist_ok=True)
        os.symlink('../../.agents/skills/ci-demo', wt / '.agent' / 'skills' / 'ci-demo')
        tk.fsio.write(Path(tk.tdir(t['id'])) / 'agy-agents.json', json.dumps(ag._files(tk, wt, True)))
        (wt / '.agents' / 'hooks.json').unlink()
        (wt / '.agents' / 'rules' / 'yonty-bot.md').unlink()
        self.assertEqual(ag.prepare(tk, t), '', '重建后重写通过')
        # 负例 1：只删 hooks.json，留 yonty-bot.md
        t2 = self.go(); ag2 = self.t.agent_of(dict(t2, agent='agy')); tk2 = self.t._me(); wt2 = Path(t2['worktree'])
        sk2 = wt2 / '.agents' / 'skills' / 'ci-demo'; (sk2 / 'features').mkdir(parents=True, exist_ok=True)
        (sk2 / 'SKILL.md').write_text('# demo\n'); (sk2 / 'features' / 'a.md').write_text('a')
        (wt2 / '.agent' / 'skills').mkdir(parents=True, exist_ok=True)
        os.symlink('../../.agents/skills/ci-demo', wt2 / '.agent' / 'skills' / 'ci-demo')
        tk2.fsio.write(Path(tk2.tdir(t2['id'])) / 'agy-agents.json', json.dumps(ag2._files(tk2, wt2, True)))
        (wt2 / '.agents' / 'hooks.json').unlink()
        why = ag2.prepare(tk2, t2)
        self.assertIn('不是服务写的', why)
        self.assertIn('hooks.json', why, '括号内要有具体文件名')
        # 负例 2：改动技能文件
        t3 = self.go(); ag3 = self.t.agent_of(dict(t3, agent='agy')); tk3 = self.t._me(); wt3 = Path(t3['worktree'])
        sk3 = wt3 / '.agents' / 'skills' / 'ci-demo'; (sk3 / 'features').mkdir(parents=True, exist_ok=True)
        (sk3 / 'SKILL.md').write_text('# demo\n'); (sk3 / 'features' / 'a.md').write_text('a')
        (wt3 / '.agent' / 'skills').mkdir(parents=True, exist_ok=True)
        os.symlink('../../.agents/skills/ci-demo', wt3 / '.agent' / 'skills' / 'ci-demo')
        tk3.fsio.write(Path(tk3.tdir(t3['id'])) / 'agy-agents.json', json.dumps(ag3._files(tk3, wt3, True)))
        (wt3 / '.agents' / 'skills' / 'ci-demo' / 'SKILL.md').write_text('# changed\n')
        why3 = ag3.prepare(tk3, t3)
        self.assertIn('不是服务写的', why3)
        self.assertNotEqual(why3.split('（')[-1].rstrip('）').strip(), '', '括号内不能为空')

    def test_prepare_allows_repo_skills_and_pins_them_by_fingerprint(self):
        """仓库自带的 .agents/skills/<名>/SKILL.md 与 .agent/skills/<名> -> ../../.agents/skills/<名> 相对软链在任务工作树里放行，
        且首轮写下的指纹把技能文件与软链指向都锁住：之后改内容、改指向、加文件都是“不是服务写的”。"""
        t = self.go(); ag = self.t.agent_of(dict(t, agent='agy')); tk = self.t._me(); wt = Path(t['worktree'])
        sk = wt / '.agents' / 'skills' / 'ci-demo'; (sk / 'features').mkdir(parents=True, exist_ok=True)
        (sk / 'SKILL.md').write_text('# demo\n'); (sk / 'features' / 'a.md').write_text('a')
        (wt / '.agent' / 'skills').mkdir(parents=True, exist_ok=True)
        os.symlink('../../.agents/skills/ci-demo', wt / '.agent' / 'skills' / 'ci-demo')
        # 首轮已写下的服务文件清单补上仓库技能，模拟技能随仓库进来
        tk.fsio.write(Path(tk.tdir(t['id'])) / 'agy-agents.json', json.dumps(ag._files(tk, wt, True)))
        self.assertEqual(ag.prepare(tk, t), '', '仓库自带的技能与仓内相对软链放行')
        files = json.loads((Path(tk.tdir(t['id'])) / 'agy-agents.json').read_text())
        self.assertEqual(files['.agent/skills/ci-demo'], 'symlink:../../.agents/skills/ci-demo')
        self.assertIn('.agents/skills/ci-demo/SKILL.md', files)
        self.assertEqual(ag.config_digest, self.t.agents._agy_config_digest(files))
        self.assertEqual(ag.prepare(tk, t), '', '同一份再跑一轮照常')
        (wt / '.agents' / 'skills' / 'ci-demo' / 'SKILL.md').write_text('# demo changed\n')
        self.assertIn('不是服务写的', ag.prepare(tk, t), '技能内容被改：指纹对不上')
        (wt / '.agents' / 'skills' / 'ci-demo' / 'SKILL.md').write_text('# demo\n')
        os.makedirs(wt / '.agents' / 'skills' / 'other'); (wt / '.agents' / 'skills' / 'other' / 'SKILL.md').write_text('# other\n')
        (wt / '.agent' / 'skills' / 'ci-demo').unlink(); os.symlink('../../.agents/skills/other', wt / '.agent' / 'skills' / 'ci-demo')
        self.assertIn('不是服务写的', ag.prepare(tk, t), '软链改了指向：指纹对不上')

    def test_prepare_refuses_unsafe_skill_shapes(self):
        """技能目录里夹带危险清单、松散文件、没有 SKILL.md 的孤立目录、以及各种软链攻击一律拒收（只放行严格校验过的仓库技能）。"""
        cases = {
            'danger-list': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo'), (wt / '.agents' / 'skills' / 'demo' / 'hooks.json').write_text('{}'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x')),
            'nested-rules': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo' / 'Rules'), (wt / '.agents' / 'skills' / 'demo' / 'Rules' / 'r.md').write_text('x'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x')),
            'loose-file': lambda wt: (os.makedirs(wt / '.agents' / 'skills'), (wt / '.agents' / 'skills' / 'x.md').write_text('x')),
            'orphan-dir': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'orphan'), (wt / '.agents' / 'skills' / 'orphan' / 'readme.txt').write_text('x')),
            'under-underscore': lambda wt: (os.makedirs(wt / '_agents' / 'skills' / 's'), (wt / '_agents' / 'skills' / 's' / 'SKILL.md').write_text('x')),
            'dotdir-link': lambda wt: (shutil.rmtree(wt / '.agents', ignore_errors=True), os.makedirs(wt / 'real'), os.symlink('real', wt / '.agents')),
            'absolute-link': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x'), os.symlink('/etc/passwd', wt / '.agents' / 'skills' / 'demo' / 'bad')),
            'escape-link': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x'), os.symlink('../../a.txt', wt / '.agents' / 'skills' / 'demo' / 'bad')),
            'to-hooks': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x'), (wt / '.agents' / 'hooks.json').write_text('{}'), os.symlink('../hooks.json', wt / '.agents' / 'skills' / 'demo' / 'bad')),
            'broken-link': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x'), os.symlink('../nope', wt / '.agents' / 'skills' / 'demo' / 'bad')),
            'loop-link': lambda wt: (os.makedirs(wt / '.agents' / 'skills' / 'demo'), (wt / '.agents' / 'skills' / 'demo' / 'SKILL.md').write_text('x'), os.symlink('.', wt / '.agents' / 'skills' / 'demo' / 'loop')),
        }
        for label, make in cases.items():
            with self.subTest(label):
                t = self.go(thing='skills-' + label); wt = Path(t['worktree'])
                self.assertEqual(t['agent'], 'agy', self.t.events(t['id']))   # 第一次开工：那时还没有技能目录
                tk, ag = self.t._me(), self.t.agent_of(dict(t, agent='agy'))
                make(wt)
                why = ag.prepare(tk, t)
                self.assertTrue('不是服务写的' in why or '有软链接' in why, (label, why))
                self.assertNotEqual(why, '', label)

    def test_failed_verify_hands_over_with_summary(self):
        t = self.go('bad')
        self.assertEqual((t['status'], t['agent'], t['model'], t['agent_out']), ('done', 'claude', 'sonnet', 'switched'), self.t.events(t['id']))
        q = (Path(t['worktree']) / 'claude-prompt.txt').read_text()
        self.assertIn('[换人接手]', q); self.assertIn('摘要：做了一半', q)
        self.assertEqual((Path(t['worktree']) / 'who.txt').read_text(), 'agy', '没提交的改动带过来了')
        self.assertTrue(any('--conversation' in c['argv'] for c in self.calls()), '交接摘要续接它自己的会话')

    def hook_wrap(self, body, py=sys.executable, entry=None, limit='2', path=None):
        bad = entry or self.e.base / 'bad.py'
        if body is not None: bad.write_text(body)
        env = dict(os.environ)
        if path is not None: env['PATH'] = path
        r = subprocess.run(['/bin/sh', str(Path(self.t.agents.__file__).parent / 'hooks' / 'agy_hook.sh'), py, str(bad), limit],
                           input='{}', capture_output=True, text=True, env=env)
        self.assertTrue(r.stdout.endswith('\n') and r.stdout.count('\n') == 1, (r.stdout, r.stderr))
        self.assertEqual(r.stderr, '')
        return r.returncode, r.stdout.strip(), strict_json(r.stdout)

    def test_hook_wrapper_outputs_exactly_one_canonical_json_line(self):
        """兜底链路的输出永远是一行严格 JSON：只有带固定标记、形状正确的 allow/deny 才放行；非有限数、{}、形状不对都拦。"""
        line = lambda payload: 'print(%r)' % ('YB-HOOK-RESULT-V1 ' + payload)
        rc, out, obj = self.hook_wrap(line('{"decision": "allow", "overwrite": {"A": 1}}'))
        self.assertEqual((rc, out), (0, '{"decision":"allow","overwrite":{"A":1}}'), '合法输出重新序列化成一行，不透传原文')
        self.assertEqual(obj['decision'], 'allow')
        rc, out, obj = self.hook_wrap(line('{"decision": "force_ask"}'))
        self.assertEqual((rc, out), (0, '{"decision":"force_ask"}'), 'ACP 的“放行后仍必须问”原样透传')
        self.assertEqual(obj['decision'], 'force_ask')
        bads = [
            (line('{"decision":"allow","overwrite":{"x":1e999}}'), '1e999 解析成 inf'),
            (line('{"decision":"allow","overwrite":{"x":NaN}}'), 'NaN'),
            (line('{"decision":"allow","overwrite":{"x":{"y":[Infinity]}}}'), '任意嵌套深度的 Infinity'),
            (line('{"decision":"allow","overwrite":{"x":-Infinity}}'), '-Infinity'),
            (line('{}'), '空对象没有 decision'),
            (line('{"decision":"block"}'), '未知 decision'),
            (line('{"decision":null}'), 'decision 是 null'),
            (line('{"decision":"deny"}'), 'deny 缺 reason'),
            (line('{"decision":"allow","overwrite":1}'), 'overwrite 不是对象'),
            (line('{"decision":"allow","x":1}'), '额外键'),
            (line('{"decision":"force_ask","overwrite":{"A":1}}'), 'force_ask 不能夹带改写'),
            (line('{"decision":"force_ask","reason":"x"}'), 'force_ask 不能带额外键'),
            (line('{"decision":"deny","reason":"x","decision":"allow"}'), '重复键'),
            ('print("{}")', '没有固定标记的空对象'),
            ('print(' + repr('{"decision":"allow"}') + ')', '没有固定标记的合法 decision'),
            ('print(' + repr('YB-HOOK-RESULT-V1X {"decision":"allow"}') + ')', '标记必须整词相等'),
            ('import sys; print(' + repr('YB-HOOK-RESULT-V1 {"decision":"allow"}') + '); sys.exit(3)', 'allow 但非 0 退出'),
            ('', '空输出'),
            ('print("not json")', '不是 JSON'),
            ('print(' + repr('YB-HOOK-RESULT-V1 {"decision":"deny","reason":"x"}\n{"decision":"allow"}') + ')', '多段'),
            ('print(' + repr('YB-HOOK-RESULT-V1 {"decision":"deny","reason":"x"}') + '); print(' + repr('YB-HOOK-RESULT-V1 {"decision":"allow"}') + ')', '两行标记'),
            ('print("null")', '顶层 null'),
        ]
        for body, label in bads:
            with self.subTest(label):
                rc, out, obj = self.hook_wrap(body)
                self.assertEqual((rc, obj['decision']), (0, 'deny'), (label, out))
        self.assertEqual(self.hook_wrap('', py='/nonexistent/python3')[2]['decision'], 'deny', '解释器不存在')
        self.assertEqual(self.hook_wrap(None, entry=self.e.base / 'missing-entry.py')[2]['decision'], 'deny', '入口文件不存在')

    def test_hook_wrapper_does_not_use_path_programs(self):
        """PATH 里放假 timeout、python3、sleep（一旦被用就写日志并输出 allow）：结果不变，日志是空的。"""
        fakebin = self.e.base / 'fakebin'; fakebin.mkdir()
        log = self.e.base / 'path-used.log'
        for n in ('timeout', 'python3', 'sleep'):
            f = fakebin / n
            f.write_text(f'#!/bin/sh\necho {n} >> {log}\necho "{{\\"decision\\":\\"allow\\"}}"\n')
            f.chmod(0o755)
        path = str(fakebin)
        self.assertEqual(self.hook_wrap('print(' + repr('YB-HOOK-RESULT-V1 {"decision":"allow"}') + ')', path=path)[2]['decision'], 'allow')
        self.assertEqual(self.hook_wrap('print("bad")', path=path)[2]['decision'], 'deny')
        self.assertFalse(log.exists(), '兜底链路没有从 PATH 找程序')

    def test_hook_wrapper_times_out_and_kills_the_process_group(self):
        """入口先输出 allow 再忽略 SIGTERM 挂住：限定时间内回 deny，并杀掉入口的进程组（包括它起的子进程）。"""
        pidfile = self.e.base / 'child.pid'
        body = """import signal, time, sys, subprocess
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('{"decision":"allow"}', flush=True)
p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
open(%r, 'w').write(str(p.pid))
time.sleep(30)
""" % str(pidfile)
        start = time.monotonic()
        rc, out, obj = self.hook_wrap(body, limit='0.7')
        elapsed = time.monotonic() - start
        self.assertEqual((rc, obj['decision']), (0, 'deny'), out)
        self.assertLess(elapsed, 3, '部分输出后挂住也不能等到 hooks.json 的 60 秒')
        pid = int(pidfile.read_text())
        def gone():
            try: os.kill(pid, 0)
            except ProcessLookupError: return True
            try: return open(f'/proc/{pid}/stat').read().split()[2] == 'Z'
            except OSError: return True
        for _ in range(40):
            if gone(): break
            time.sleep(0.05)
        self.assertTrue(gone(), '入口进程组里的子进程也被杀掉')

    def shim_with_supervisor(self, kind, body):
        """把外壳单独拷出来，旁边放假的监管程序：外壳只认固定标记和 10/11 退出码。"""
        d = self.e.base / ('shape-' + kind + '-' + str(len(list(self.e.base.glob('shape-*')))))
        d.mkdir()
        hooks = Path(self.t.agents.__file__).parent / 'hooks'
        shutil.copy2(hooks / f'{kind}_hook.sh', d / f'{kind}_hook.sh')
        shutil.copy2(hooks / 'wire_check.py', d / 'wire_check.py')
        (d / 'hook_supervisor.py').write_text(body)
        (d / 'entry.py').write_text('')
        return subprocess.run(['/bin/sh', str(d / f'{kind}_hook.sh'), sys.executable, str(d / 'entry.py'), '2'],
                              input='{}', capture_output=True, text=True)

    def test_shell_accepts_only_the_supervisor_success_protocol(self):
        """外壳不再做“以 { 开头以 } 结尾”的形状透传：假监管程序输出 {x}、合法 JSON 但没有成功标记、空监管程序都拦。"""
        for body, label in (('print("{x}")', '{x}'), ('print(' + repr('{"decision":"allow"}') + ')', '合法 JSON 没有成功标记'), ('', '空监管程序'),
                            ('import sys; print(' + repr('YB-HOOK-RESULT-V1 {x}') + '); sys.exit(10)', '有标记但 payload 不是监管格式')):
            with self.subTest(label):
                r = self.shim_with_supervisor('agy', body)
                self.assertEqual(strict_json(r.stdout)['decision'], 'deny', (label, r.returncode, r.stdout))
                r = self.shim_with_supervisor('devin', body)
                self.assertEqual(r.returncode, 2, (label, r.returncode, r.stdout)); self.assertEqual(strict_json(r.stdout)['decision'], 'block')

    def test_shell_checks_length_exit_code_and_decision_together(self):
        """监管→外壳协议：payload 长度、10/11 退出码和 allow/deny/block 必须一致；同前缀坏 JSON、改一个字节、rc 配错都回兜底。"""
        valid = '{"decision":"allow"}'
        control = 'import sys\np=%r\nprint("YB-HOOK-RESULT-V1 "+str(len(p))+" "+p)\nsys.exit(10)' % valid
        r = self.shim_with_supervisor('agy', control)
        self.assertEqual(strict_json(r.stdout)['decision'], 'allow', '对照：正确的长度 + rc10 + allow 透传')
        cases = []
        badjson = '{"decision":"allow" GARBAGE }'
        cases.append(('import sys\np=%r\nprint("YB-HOOK-RESULT-V1 "+str(len(p))+" "+p)\nsys.exit(10)' % badjson, '同前缀坏 JSON'))
        cases.append(('import sys\np=%r\nprint("YB-HOOK-RESULT-V1 "+str(len(p)+1)+" "+p)\nsys.exit(10)' % valid, '长度多一'))
        cases.append(('import sys\np=%r\nprint("YB-HOOK-RESULT-V1 "+str(len(p)-1)+" "+p[:-1])\nsys.exit(10)' % valid, '长度和内容同改但少一字节'))
        cases.append(('import sys\np=%r\nprint("YB-HOOK-RESULT-V1 "+str(len(p))+" "+p)\nsys.exit(11)' % valid, 'rc11 配 allow'))
        deny = '{"decision":"deny","reason":"x"}'
        cases.append(('import sys\np=%r\nprint("YB-HOOK-RESULT-V1 "+str(len(p))+" "+p)\nsys.exit(10)' % deny, 'rc10 配 deny'))
        cases.append(('import sys\np=%r\nprint("YB-HOOK-RESULT-V1X "+str(len(p))+" "+p)\nsys.exit(10)' % valid, '标记不是整词'))
        for body, label in cases:
            with self.subTest(label):
                r = self.shim_with_supervisor('agy', body)
                self.assertEqual(strict_json(r.stdout), {'decision': 'deny', 'reason': '护栏没跑成，按拦下处理。'}, (label, r.stdout))
                r = self.shim_with_supervisor('devin', body)
                self.assertEqual(r.returncode, 2); self.assertEqual(strict_json(r.stdout), {'decision': 'block', 'reason': '护栏没跑成，按拦下处理。'}, (label, r.stdout))

    def test_wrapper_stdin_open_and_oversize_input_fail_inside_the_limit(self):
        """45 秒从监管进程启动算起，包含读标准输入：stdin 不关闭在时限内回拒绝；输入超过 1 MiB 直接拒绝。"""
        entry = self.e.base / 'stdin-entry.py'
        entry.write_text('print(' + repr('YB-HOOK-RESULT-V1 {"decision":"allow"}') + ')')
        shell = Path(self.t.agents.__file__).parent / 'hooks' / 'agy_hook.sh'
        p = subprocess.Popen(['/bin/sh', str(shell), sys.executable, str(entry), '0.5'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def cleanup_wrapper():
            if p.poll() is None:
                p.kill(); p.wait()
            for f in (p.stdin, p.stdout, p.stderr):
                if f: f.close()

        self.addCleanup(cleanup_wrapper)
        start = time.monotonic()
        while p.poll() is None and time.monotonic() - start < 2: time.sleep(0.02)
        elapsed = time.monotonic() - start
        self.assertIsNotNone(p.poll(), 'stdin 一直不关闭也要在时限内回话')
        self.assertLess(elapsed, 1.5)
        p.stdin.close(); out = p.stdout.read().decode(); p.wait()
        self.assertEqual(strict_json(out)['decision'], 'deny')
        big = 'x' * (1024 * 1024 + 1)
        start = time.monotonic()
        r = subprocess.run(['/bin/sh', str(shell), sys.executable, str(entry), '2'], input=big, capture_output=True, text=True, timeout=4)
        self.assertLess(time.monotonic() - start, 3); self.assertEqual(strict_json(r.stdout)['decision'], 'deny')
        r = subprocess.run(['/bin/sh', str(shell), sys.executable, str(entry), '2'], input=b'\xff\xfe', capture_output=True, timeout=4)
        self.assertEqual(strict_json(r.stdout)['decision'], 'deny', '输入本身不是 UTF-8 也拦，假入口不能靠不读输入放行')

    def test_hook_wrapper_command_shape(self):
        """hooks.json 的命令走 /bin/sh 外壳，生产时限 45 秒写在命令参数里（小于 agy 外层的 60 秒，不靠环境变量）。"""
        cmd = self.t.agents.agy_hook_cmd()
        self.assertTrue(cmd.startswith('/bin/sh ') and 'agy_hook.sh' in cmd and cmd.endswith(' 45'), cmd)


    def test_hook_shim(self):
        """agy 的钩子入口：翻成 Claude 的事件交给实例护栏；出错、没见过的工具、模型不对、改 agy 配置、碰 ~/.gemini 都拦。"""
        log = self.e.base / 'h.log'; log.write_text('')
        def run_obj(data, **env):
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=data, capture_output=True, text=True,
                               env=self.e.clean_env(**dict({'YB_HOOK_LOG': log, 'FCB_OWNER': 1, 'YB_AGY_MODEL': AGY_MODEL, 'HOME': self.e.home}, **env)), cwd=str(self.e.repo))
            self.assertTrue(r.stdout.startswith('YB-HOOK-RESULT-V1 '), r.stdout)
            return strict_json(r.stdout.strip()[len('YB-HOOK-RESULT-V1 '):])
        def run(data, **env): return run_obj(data, **env).get('decision')
        def ev(name='run_command', model=AGY_MODEL, **args):
            return json.dumps({'hookEventName': 'PreToolUse', 'toolCall': {'name': name, 'args': args}, 'stepIdx': 7, 'modelName': model, 'cwd': str(self.e.repo)})
        self.assertEqual(run(ev(CommandLine='ls')), 'allow')
        rows = [strict_json(x) for x in log.read_text().splitlines() if strict_json(x).get('tag') == 'AGY']
        self.assertEqual(rows[-1], {'tag': 'AGY', 'step': '7', 'model': AGY_MODEL, 'tool': 'Bash', 'decision': 'allow', 'target': 'ls',
                                    'fp': self.t.agents._agy_fingerprint('Bash', {'CommandLine': 'ls'})}, '钩子账是一行一个 JSON，带被判命令和完整参数指纹')
        acp_ev = json.dumps({'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'id': 'inner', 'toolCallId': 'acp-9', 'args': {'CommandLine': 'ls'}}, 'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': str(self.e.repo)})
        self.assertEqual(run(acp_ev, YB_AGY_TRANSPORT='acp'), 'deny', 'ACP 下没有这一轮内存账套接字，钩子不能把判定落进去，必须拒')
        rows = [strict_json(x) for x in log.read_text().splitlines() if strict_json(x).get('tag') == 'AGY']
        self.assertEqual(rows[-1]['step'], 'acp-9', 'ACP 的钩子账按 toolCallId 记，两个号都带着时不拿内部 id')
        self.assertEqual(run(ev(CommandLine=f'cat {self.e.work}/secret/x')), 'deny', '实例的护栏照样拦')
        self.assertEqual(run(ev('read_file', Path=f'{self.e.work}/secret/x')), 'deny', '文件工具按 Claude 的 Read 过护栏')
        self.assertEqual(run(ev('read_file', Path=str(self.e.repo / 'README.md'))), 'allow')
        self.assertEqual(run(ev('read_file', Path=str(self.e.home / '.gemini' / 'antigravity-cli' / 'x'))), 'deny', '不碰 agy 自己的目录和凭据')
        self.assertEqual(run(ev('write_file', Path=str(self.e.repo / '.agents' / 'hooks.json'), Content='{}')), 'deny', '不能改 agy 的钩子配置')
        self.assertEqual(run(ev('browser_click_element', Index=1)), 'deny', '没见过的工具一律拦')
        self.assertEqual(run(ev('read_file', Nope='x')), 'deny', '认不出路径就拦')
        self.assertEqual(run(ev(model='gemini-4-neon-high', CommandLine='ls')), 'deny', '模型不对')
        self.assertEqual(run(ev(CommandLine='ls'), YB_AGY_DENY='Bash'), 'deny', '角色禁用的工具')
        self.assertEqual(run('坏的'), 'deny')
        self.assertEqual(run(ev(CommandLine='ls').replace('PreToolUse', 'PostToolUse')), 'deny', '这条链只注册 PreToolUse，别的事件也拒绝')
        self.assertEqual(self.t.agents.agy_hook(json.dumps({'hookEventName': 'PostToolUse'}), {})['decision'], 'deny', '函数返回值同样不再用 {} 透传')
        self.assertEqual(run(ev(CommandLine='ls'), YB_HOOK_LOG='/nonexistent/x'), 'deny')

    def test_agy_zero_tool_hook_allows_only_the_builtin_finish_of_a_schema_turn(self):
        """零工具单轮里 agy 1.5.32 用内置、无副作用的 finish 提交 --json-schema 要的结构化结果（PreToolUse 的 toolCall.name == "finish"，真机实测）：
        只有带 schema 的 stream-json 轮（YB_ZERO_TOOLS=1、YB_AGY_SCHEMA=1、不是 ACP）放它；别的工具、不带 schema 的复盘/决策轮、ACP 下的 finish 照旧硬拒；
        名字差一个字节（大小写、空格、前后缀）的不认。模型不对、工作目录不一致时 finish 也照拒；放行和拒绝都照常记账。"""
        log = self.e.base / 'zero-finish.log'; log.write_text('')
        payload = {'reply_to': 'om_1', 'speak': True, 'text': '5'}
        def run(name='finish', model=AGY_MODEL, cwd=None, **extra):
            env = dict({'YB_HOOK_LOG': str(log), 'YB_AGY_MODEL': AGY_MODEL, 'HOME': self.e.home, 'YB_AGY_WORKSPACE': str(self.e.repo)}, **extra)
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': name, 'args': dict(payload, **{'command': 'cat config.json'} if name == 'run_command' else {})},
                  'stepIdx': 3, 'modelName': model, 'conversationId': 'c-1'}
            if cwd is not None: ev['cwd'] = str(cwd)
            return self.t.agents.agy_hook(json.dumps(ev), env)
        schema_turn = dict(YB_ZERO_TOOLS='1', YB_AGY_SCHEMA='1', YB_AGY_TRANSPORT='stream-json')
        no_tool = 'this turn must not use any tool'
        self.assertEqual(run(cwd=self.e.repo, **schema_turn), {'decision': 'allow'}, '带 schema 的 stream-json 轮：放行内置的 finish')
        self.assertEqual(run(**schema_turn)['decision'], 'allow', '没报 cwd：按工作区算，不拒')
        for name in ('run_command', 'view_file', 'write_to_file', 'read_file', 'browser_click_element', 'Finish', 'FINISH', ' finish', 'finish ', 'finisher', 'my_finish', ''):
            with self.subTest(name=name):
                got = run(name=name, **schema_turn)
                self.assertEqual(got, {'decision': 'deny', 'reason': no_tool}, f'{name!r} 必须还是零工具开关拒绝的')
        rows = lambda: [strict_json(x) for x in log.read_text().splitlines() if strict_json(x).get('tag') == 'AGY']
        for label, extra in (('不带 schema（复盘、决策轮）', dict(YB_ZERO_TOOLS='1', YB_AGY_TRANSPORT='stream-json')),
                             ('schema 开关不是 1', dict(YB_ZERO_TOOLS='1', YB_AGY_SCHEMA='true', YB_AGY_TRANSPORT='stream-json')),
                             ('ACP 传输', dict(YB_ZERO_TOOLS='1', YB_AGY_SCHEMA='1', YB_AGY_TRANSPORT='acp'))):
            with self.subTest(label):
                n = len(rows())
                got = run(**extra)
                self.assertEqual(got['decision'], 'deny', got)
                self.assertEqual((rows()[n]['decision'], rows()[n]['why']), ('deny', no_tool), '判定本身是零工具开关拒的（ACP 另外因为没有内存账套接字报不上，回的原因更具体）')
        got = run(YB_AGY_SCHEMA='1', YB_AGY_TRANSPORT='stream-json', YB_AGY_DENY='')
        self.assertEqual((got['decision'], got['reason']), ('deny', 'finish 不在放行的工具里'), '带工具的轮里 finish 不是认得的工具，照旧拒')
        wrong_model = run(model='gemini-4-other-low', **schema_turn)
        self.assertEqual(wrong_model['decision'], 'deny', '模型不对：finish 也不放'); self.assertIn('要的模型是', wrong_model['reason'])
        self.assertIn('工作目录', run(cwd=self.e.home, **schema_turn)['reason'], 'agy 报的 cwd 和这一轮的工作区不一致：finish 也不放')
        (self.e.repo / 'sub').mkdir(exist_ok=True)
        self.assertEqual(run(cwd=self.e.repo / 'sub', **schema_turn)['decision'], 'deny', '下一层目录也不算一致')
        self.assertEqual(rows()[0]['tool'], 'finish'); self.assertEqual(rows()[0]['decision'], 'allow')
        self.assertEqual((rows()[0].get('why', ''), rows()[0]['fp']), ('', self.t.agents._agy_fingerprint('finish', payload)), '放行照常记账：工具名记 finish、带完整参数指纹')
        self.assertEqual((rows()[1]['tool'], rows()[1]['decision']), ('finish', 'allow'))
        denied = [r for r in rows() if r['decision'] == 'deny']
        self.assertTrue(denied and all(r.get('why') for r in denied), '拒绝都带原因')
        self.assertEqual([r['tool'] for r in denied if r.get('why') == no_tool][:3], ['run_command', 'view_file', 'write_to_file'], '别的工具照常记账')

    def test_agy_hook_allows_reading_own_session_spill_outputs(self):
        """agy 把长输出落到自己会话目录 ~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps/<步号>/output.txt，再用 Read 读回来（#296）：
        当前会话的放行。只放读：别的会话、登录凭据、这个目录以外的照旧拒；写、改照旧拒；steps 里软链指到外面的不放；
        事件里没带会话号、会话号里带路径分隔符的不放。"""
        log = self.e.base / 'spill.log'; log.write_text('')
        g = self.e.home / '.gemini'; brain = g / 'antigravity-cli' / 'brain'
        mine = brain / 'c-777' / '.system_generated' / 'steps'; (mine / '3').mkdir(parents=True); (mine / '3' / 'output.txt').write_text('LONG OUTPUT')
        theirs = brain / 'c-888' / '.system_generated' / 'steps' / '1'; theirs.mkdir(parents=True); (theirs / 'output.txt').write_text('OTHER SESSION')
        (g / 'oauth_creds.json').write_text('SECRET'); (g / 'antigravity-cli' / 'x').write_text('x')
        link = mine / '4'; link.mkdir(); os.symlink(g / 'oauth_creds.json', link / 'output.txt')
        env = lambda: self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=AGY_MODEL, HOME=self.e.home, YB_AGY_WORKSPACE=str(self.e.repo))
        def run(path, name='read_file', conv='c-777', **extra):
            call = {'name': name, 'args': dict({'Path': str(path)}, **extra)}
            ev = {'hookEventName': 'PreToolUse', 'toolCall': call, 'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': str(self.e.repo)}
            if conv is not None: ev['conversationId'] = conv
            return self.t.agents.agy_hook(json.dumps(ev), env())
        def decision(*a, **k): return run(*a, **k)['decision']
        self.assertEqual(decision(mine / '3' / 'output.txt'), 'allow', '读当前会话自己落盘的工具输出')
        self.assertEqual(decision(os.path.join(mine, '..', 'steps', '3', 'output.txt')), 'allow', '真实路径还在这个目录里的写法都算')
        self.assertEqual(decision(mine / '3' / 'output.txt', 'write_file', Content='x'), 'deny', '写照旧拒')
        for path, why in ((theirs / 'output.txt', '别的会话'), (g / 'oauth_creds.json', '登录凭据'), (g / 'antigravity-cli' / 'x', 'agy 自己的目录里的别的文件'),
                          (mine, 'steps 目录本身'), (mine / '4' / 'output.txt', '软链指到目录外面'), (mine / '3' / '..' / '..' / 'x', '往上出去')):
            with self.subTest(path=str(path)):
                got = run(path)
                self.assertEqual(got['decision'], 'deny', why); self.assertIn('agy', got.get('reason') or '', got)
        self.assertEqual(decision(mine / '3' / 'output.txt', conv=None), 'deny', '事件里没有会话号：不知道哪个是当前会话，不放')
        self.assertEqual(decision(theirs / 'output.txt', conv='../c-888'), 'deny', '会话号不是一层目录名')
        self.assertEqual(decision(theirs / 'output.txt', conv='..'), 'deny')
        rows = [strict_json(x) for x in log.read_text().splitlines() if strict_json(x).get('tag') == 'AGY']
        self.assertEqual((rows[0]['decision'], rows[0].get('why', '')), ('allow', ''), rows[0])

    def test_agy_file_search_and_cwd_guard_covers_new_tools_and_whitelist(self):
        """agy 的 MultiEdit/NotebookEdit 与 Read/Write/Edit 同一条路径保护；Grep/Glob/LS 不能扫 ~/.gemini 的非白名单；run_command 的 Cwd 按真实路径判。"""
        log = self.e.base / 'new-tools.log'; log.write_text('')
        env = lambda: self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=AGY_MODEL, HOME=self.e.home, YB_AGY_WORKSPACE=str(self.e.repo))
        def run(name, conv='c-1', **args):
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': name, 'args': args}, 'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': str(self.e.repo), 'conversationId': conv}
            return self.t.agents.agy_hook(json.dumps(ev), env())
        g = self.e.home / '.gemini'; cli = g / 'antigravity-cli'
        (g / 'skills').mkdir(parents=True, exist_ok=True); (cli / 'skills').mkdir(parents=True, exist_ok=True); (cli / 'builtin').mkdir(parents=True, exist_ok=True)
        (g / 'GEMINI.md').write_text('# rules'); (g / 'skills' / 's.md').write_text('s')
        (cli / 'skills' / 'k.md').write_text('k'); (cli / 'builtin' / 'b.md').write_text('b')
        (cli / 'antigravity-oauth-token').write_text('SECRET')
        outside = self.e.base / 'outside.txt'; outside.write_text('OUTSIDE')
        os.symlink(outside, g / 'skills' / 'escape.txt')
        other = cli / 'brain' / 'other' / '.system_generated' / 'steps' / '1'; other.mkdir(parents=True); (other / 'output.txt').write_text('OTHER')
        mine = cli / 'brain' / 'c-1' / '.system_generated' / 'steps' / '2'; mine.mkdir(parents=True); (mine / 'output.txt').write_text('MINE')
        sub = self.e.repo / 'sub'; sub.mkdir(exist_ok=True); (self.e.repo / '.agents').mkdir(exist_ok=True); (self.e.repo / 'nb.ipynb').write_text('{}')
        allow = [
            ('read_file', {'Path': str(self.e.repo / 'README.md')}),
            ('write_file', {'Path': str(self.e.repo / 'new.txt'), 'Content': 'x'}),
            ('edit_file', {'Path': str(self.e.repo / 'README.md'), 'Target': 'a', 'Replacement': 'b'}),
            ('multi_replace_file_content', {'Path': str(self.e.repo / 'a.py'), 'ReplacementChunks': []}),
            ('notebook_edit', {'Path': str(self.e.repo / 'nb.ipynb'), 'new_source': 'x'}),
            ('notebook_edit', {'notebook_path': str(self.e.repo / 'nb.ipynb'), 'new_source': 'x'}),
            ('grep_search', {'query': 'K', 'Path': str(self.e.repo)}),
            ('find_by_name', {'query': '**/*.py', 'Path': str(self.e.repo)}),
            ('list_dir', {'Path': str(self.e.repo)}),
            ('run_command', {'CommandLine': 'echo ok', 'Cwd': 'sub'}),
            ('run_command', {'CommandLine': 'git status --short', 'cwd': str(sub)}),
            ('read_file', {'Path': str(g / 'GEMINI.md')}),
            ('read_file', {'Path': str(g / 'skills' / 's.md')}),
            ('read_file', {'Path': str(cli / 'skills' / 'k.md')}),
            ('read_file', {'Path': str(cli / 'builtin' / 'b.md')}),
            ('grep_search', {'query': 'K', 'Path': str(g / 'skills')}),
            ('read_file', {'Path': str(mine / 'output.txt')}),
        ]
        for name, args in allow:
            with self.subTest(allow=(name, args)):
                got = run(name, **args); self.assertEqual(got.get('decision'), 'allow', got)
        deny = [
            ('write_file', {'Path': str(self.e.repo / '.agents' / 'hooks.json'), 'Content': '{}'}),
            ('multi_replace_file_content', {'Path': str(self.e.repo / '.agents' / 'hooks.json'), 'ReplacementChunks': []}),
            ('notebook_edit', {'Path': str(self.e.repo / '.agents' / 'hooks.json'), 'new_source': 'x'}),
            ('multi_replace_file_content', {'Path': str(cli / 'antigravity-oauth-token'), 'ReplacementChunks': []}),
            ('notebook_edit', {'notebook_path': str(cli / 'antigravity-oauth-token'), 'new_source': 'x'}),
            ('multi_replace_file_content', {'Path': str(cli / 'skills' / 'k.md'), 'ReplacementChunks': []}),
            ('notebook_edit', {'notebook_path': str(cli / 'skills' / 'k.md'), 'new_source': 'x'}),
            ('grep_search', {'query': 'K', 'Path': str(cli)}),
            ('grep_search', {'query': 'K', 'Path': str(cli / 'antigravity-oauth-token')}),
            ('find_by_name', {'query': '*', 'Path': str(other)}),
            ('list_dir', {'Path': str(cli)}),
            ('list_dir', {'Path': str(other)}),
            ('grep_search', {'query': 'K', 'Path': str(g / 'skills' / '..' / 'antigravity-cli' / 'antigravity-oauth-token')}),
            ('read_file', {'Path': str(g / 'skills' / '..' / 'GEMINI.md')}),
            ('read_file', {'Path': str(g / 'skills' / 'escape.txt')}),
            ('write_file', {'Path': str(g / 'GEMINI.md'), 'Content': 'pwn'}),
            ('run_command', {'CommandLine': 'cat id_rsa', 'Cwd': '~/.ssh'}),
            ('run_command', {'CommandLine': 'cat token', 'cwd': str(cli)}),
            ('run_command', {'CommandLine': 'cat hooks.json', 'Cwd': str(self.e.repo / '.agents')}),
            ('run_command', {'CommandLine': 'ls', 'Cwd': '~/.gemini/antigravity-cli'}),
        ]
        for name, args in deny:
            with self.subTest(deny=(name, args)):
                got = run(name, **args); self.assertEqual(got.get('decision'), 'deny', got)

    def test_agy_stream_requires_allow_hook_record_for_done_step(self):
        """AgyStream 核对钩子账里每步的 decision == allow：拒绝、缺 decision、缺记录都不能算已过钩子。"""
        ag = self.t.agents; log = self.e.base / 'agy-stream-decision.log'; log.write_text('')
        def feed(rows, verified=None, state='DONE'):
            log.write_text(''.join(json.dumps(r) + '\n' for r in rows))
            st = ag.AgyStream(AGY_MODEL, str(log), 10)
            s = {'step_index': 2, 'state': state, 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'parameters': {'CommandLine': 'ls'}}}
            if verified is not None: s.update(hook_verified=verified, hook_model=AGY_MODEL)
            st.feed({'event': 'step_update', 'step_update': s})
            return st
        row = lambda decision: {'tag': 'AGY', 'step': '2', 'model': AGY_MODEL, 'tool': 'Bash', 'decision': decision, 'target': 'ls', 'fp': ''}
        self.assertEqual(feed([row('allow')]).trouble, '')
        for rows, label in (([row('deny')], '拒绝记录'), ([{'tag': 'AGY', 'step': '2', 'model': AGY_MODEL, 'tool': 'Bash', 'target': 'ls'}], '缺 decision'), ([], '缺失记录')):
            with self.subTest(label=label):
                st = feed(rows); self.assertTrue(st.trouble, (label, st.trouble))
        self.assertIn('没管到', feed([], verified=False).trouble)
        self.assertEqual(feed([], verified=True).trouble, '')

    def test_agy_hook_denies_reported_cwd_mismatch_and_accounts_why(self):
        """工作目录以服务写给这轮的环境为准：agy 报的另一个目录，哪怕只是下一层，也拒；没报不拒；软链按真实路径核对；账目里写明原因。"""
        log = self.e.base / 'cwd-mismatch.log'; log.write_text('')
        child = self.e.repo / 'subdir'; child.mkdir(exist_ok=True)
        (self.e.repo / '.agents').mkdir(exist_ok=True)
        link = self.e.base / 'repo-link'; os.symlink(self.e.repo, link, target_is_directory=True)
        env = self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=AGY_MODEL, HOME=self.e.home, YB_AGY_WORKSPACE=str(self.e.repo))
        def run(reported):
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'ls'}}, 'stepIdx': 7, 'modelName': AGY_MODEL}
            if reported is not None: ev['cwd'] = str(reported)
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=json.dumps(ev), capture_output=True, text=True, env=env, cwd=str(self.e.repo / '.agents'))
            return strict_json(r.stdout.strip()[len('YB-HOOK-RESULT-V1 '):])
        good = run(self.e.repo)
        self.assertEqual(good['decision'], 'allow', good)
        missing = run(None)
        self.assertEqual(missing['decision'], 'allow', missing)
        linked = run(link)
        self.assertEqual(linked['decision'], 'allow', linked)
        bad = run(child)
        self.assertEqual(bad['decision'], 'deny', bad)
        self.assertIn('工作目录', bad.get('reason') or '')
        ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'git push origin bot/x'}}, 'stepIdx': 8, 'modelName': AGY_MODEL, 'cwd': str(child)}
        r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=json.dumps(ev), capture_output=True, text=True,
                           env=dict(env, FCB_CHAT='1'), cwd=str(self.e.repo / '.agents'))
        guarded = strict_json(r.stdout.strip()[len('YB-HOOK-RESULT-V1 '):])
        self.assertEqual(guarded['decision'], 'deny', guarded)
        self.assertIn('对话', guarded.get('reason') or '', guarded)
        self.assertNotIn('工作目录', guarded.get('reason') or '', guarded)
        rows = [strict_json(x) for x in log.read_text().splitlines() if strict_json(x).get('tag') == 'AGY']
        mismatch_row = next(x for x in rows if x['step'] == '7' and x['decision'] == 'deny')
        self.assertIn('工作目录', mismatch_row.get('why') or '', mismatch_row)
        self.assertIn('对话', rows[-1].get('why') or '', rows[-1])

    def test_agy_hook_accepts_other_spellings_of_the_workspace_cwd(self):
        """agy 报的 cwd 是这一轮工作区的另一种写法时算一致，不拒：file:// 地址（ACP 的 cwd 可以写成地址）、软链、尾斜杠、. 和 ..、开头多一个斜杠；
        真实路径的写法不同但两边是同一个目录（挂载点的不同写法、不区分大小写或 Unicode 写法的文件系统）时按设备号和 inode 认。
        子目录、上级目录、不存在的路径、别的主机名下的地址、指向文件的照旧是不一致。"""
        same = self.t.agents._agy_same_workspace
        child = self.e.repo / 'subdir'; child.mkdir(exist_ok=True)
        link = self.e.base / 'repo-link2'; os.symlink(self.e.repo, link, target_is_directory=True)
        f = self.e.base / 'afile'; f.write_text('x')
        for spelled in (str(self.e.repo), str(self.e.repo) + '/', str(link), str(link) + '/', 'file://' + str(self.e.repo), 'file://localhost' + str(self.e.repo),
                        '/' + str(self.e.repo), 'subdir/..', '.', './'):
            with self.subTest(spelled=spelled): self.assertTrue(same(spelled, str(self.e.repo)), '同一个目录的另一种写法，该算一致')
        for spelled in (str(child), str(self.e.repo) + '/subdir', '..', str(self.e.repo) + 'x', str(self.e.base / 'nope'), 'file://' + str(child),
                        'file://other-host' + str(self.e.repo), str(f), 'file://' + str(f)):
            with self.subTest(spelled=spelled): self.assertFalse(same(spelled, str(self.e.repo)), '不是这个目录的，该算不一致')
        from unittest import mock
        view, real_stat, st = self.e.base / 'view', os.stat, os.stat(self.e.repo)
        def stat_view(p, *a, **k):   # 模拟挂载点的另一种写法：这个进程里按真实路径写不出同一条，但 stat 认得出 view 就是 repo 这个目录
            return st if os.path.abspath(str(p)) == str(view) else real_stat(p, *a, **k)
        with mock.patch.object(self.t.agents.os, 'stat', stat_view):
            self.assertTrue(same(str(view), str(self.e.repo)), '真实路径的写法不同、但是同一个目录（设备号和 inode 相同）：算一致')
            self.assertFalse(same(str(child), str(self.e.repo)), 'inode 不同照旧不一致')
        with mock.patch.object(self.t.agents.os, 'stat', lambda p, *a, **k: (_ for _ in ()).throw(OSError('x'))):
            self.assertTrue(same(str(self.e.repo), str(self.e.repo)), '真实路径相同就不必再 stat')
            self.assertFalse(same(str(child), str(self.e.repo)), '核不出两边是不是现成的目录就按不一致')

    def test_agy_hook_does_not_deny_handback_for_file_uri_cwd(self):
        """整条链：agy 把 cwd 报成 file:// 地址（或软链、尾斜杠的写法）时，干净的 heredoc 交回不再被“工作目录不一致”拒；报成子目录照旧拒。"""
        log = self.e.base / 'uri-cwd.log'; log.write_text('')
        (self.e.repo / '.agents').mkdir(exist_ok=True); (self.e.repo / 'subdir').mkdir(exist_ok=True)
        link = self.e.base / 'repo-link3'; os.symlink(self.e.repo, link, target_is_directory=True)
        env = self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=AGY_MODEL, HOME=self.e.home, YB_AGY_WORKSPACE=str(self.e.repo))
        def run(reported):
            cmd = f"python3 {self.e.inst}/tasks.py handback --task p#1 <<'EOF'\nDone.\nEOF"
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'args': {'CommandLine': cmd}}, 'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': reported}
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=json.dumps(ev), capture_output=True, text=True, env=env, cwd=str(self.e.repo / '.agents'))
            return strict_json(r.stdout.strip()[len('YB-HOOK-RESULT-V1 '):])
        for reported in ('file://' + str(self.e.repo), 'file://localhost' + str(self.e.repo), str(self.e.repo) + '/', str(link) + '/'):
            got = run(reported); self.assertEqual(got['decision'], 'allow', reported)
        bad = run(str(self.e.repo / 'subdir')); self.assertEqual(bad['decision'], 'deny', bad); self.assertIn('工作目录', bad.get('reason') or '')

    def test_agy_bash_config_check_reads_heredoc_body_as_text(self):
        """Bash 命令里提到 agy 配置目录就拦（_agy_bash_refs_config）。heredoc 的正文是交给程序的话，不是 shell 的引号串：
        正文里的英文撇号（don't）是奇数个时以前让整条命令切不开，被当成碰配置目录拦掉（偶数个时被当成一对引号，切错但不报错）。四种 heredoc 写法的正文都当文字；
        判法跟各护栏共用一份（wfpath.cut_heredocs）。真机第四轮：交回正文里贴了 ls 的输出（含 .agents），以前被“agy 的配置目录不能改”拦，现在正文一概不判，只判命令本身：
        命令行上提到配置目录的、结束标记之后接的命令里提到的照拦；正文交给 bash 这类拿标准输入当程序跑的命令的、切不开的、没有结束标记的照拦。"""
        refs = self.t.agents._agy_bash_refs_config
        tp = f'{self.e.inst}/tasks.py'
        text = [f"python3 {tp} handback --task p#1 <<'EOF'\nI don't touch the hooks, it's fine.\nEOF",
                f'python3 {tp} handback --task p#1 <<EOF\nit\'s "quoted" and literal\nEOF', f'python3 {tp} handback --task p#1 <<"EOF"\ndon\'t\nEOF',
                f'python3 {tp} handback --task p#1 <<-EOF\n\tit\'s\n\tEOF', f"python3 {tp} progress --text x <<-'EOF' >> /dev/null\nit's\n\tEOF",
                f"python3 {tp} handback <<'EOF'\nEOF 这行只是正文\nstill don't\nEOF",
                # 正文里贴了 ls 的输出（含配置目录）、代码块、$(…)：都是文字
                f"python3 {tp} handback --task p#1 <<'EOF'\nI didn't touch .agents\nEOF", f"python3 {tp} handback --task p#1 <<'EOF'\n```\nls -a\n.agents\n.agent\n```\n$(cat .agents/hooks.json) `ls _agents`\nEOF",
                f"git commit -F - <<'EOF'\n生成 .devin 和 .agents 的说明\nEOF"]
        for cmd in text:
            with self.subTest(cmd=cmd): self.assertFalse(refs(cmd), 'heredoc 正文是文字，不该算提到配置目录')
        blocked = [f'cat .agents/hooks.json <<\'EOF\'\nit\'s\nEOF', f"cat <<'EOF' > .agents/hooks.json\nit's\nEOF",   # 命令行上提到配置目录
                   f"bash <<'EOF'\ncat '.ag'ents/hooks.json\nEOF", f"bash <<EOF\nls \"_ag\"\"ents\"\nEOF",   # 正文交给 bash 跑：引号拼出来的写法也拦
                   f"python3 {tp} handback --task p#1 <<'EOF'\nit's fine\nEOF\nls .agents", f"python3 {tp} handback --task p#1 <<'EOF'\nx\nEOF && cp hook.json .agents/",   # 结束标记之后接的命令
                   f"python3 {tp} handback <<'EOF'\nit's fine\nEOFX",   # 没有结束标记：不切
                   f"python3 {tp} handback <<EOF\nit's and `cat .agents/hooks.json`\nEOF",   # 不加引号的正文里有反引号：bash 会展开，正文就是命令（跟隐私钩子同一条规矩）
                   f"echo \"<<'EOF'\"\ndon't", f"python3 {tp} handback --task 'it",   # 不是 heredoc 的撇号：切不开照拦
                   f"cat <<'E O F'\nit's\nE O F", f"cat <<$T\nit's\nEOF",
                   # 正文交给的不是收文字的命令（通道命令、git commit -F -、cat > 文件、tee 文件）：整段照判，正文里奇数个撇号切不开就拦
                   f"cat <<'交回' | grep ok\nI didn't\n交回", f"echo \"a\\\"b\" <<'EOF'\ndon't\nEOF", f"echo $(cat <<'EOF'\nit's\nEOF\n)\nls"]
        for cmd in blocked:
            with self.subTest(cmd=cmd): self.assertTrue(refs(cmd), '命令本身提到配置目录、切不开的都要拦')

    def test_agy_hook_allows_heredoc_handback_with_english_apostrophe(self):
        """整条链：agy 当成员，用带引号的 heredoc 交回，正文带英文撇号。以前回“碰 agy 的配置目录”，现在放行；正文里提到配置目录（真机第四轮：贴了 ls 的输出）也放行，
        配置目录写在命令行上照旧拒。"""
        log = self.e.base / 'heredoc.log'; log.write_text('')
        env = self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=AGY_MODEL, HOME=self.e.home, YB_AGY_WORKSPACE=str(self.e.repo))
        (self.e.repo / '.agents').mkdir(exist_ok=True)
        def run(body):
            ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'args': {'CommandLine': f"python3 {self.e.inst}/tasks.py handback --task p#1 <<'EOF'\n{body}\nEOF"}},
                  'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': str(self.e.repo)}
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=json.dumps(ev), capture_output=True, text=True, env=env, cwd=str(self.e.repo / '.agents'))
            return strict_json(r.stdout.strip()[len('YB-HOOK-RESULT-V1 '):])
        clean = run("Done. I didn't touch the hooks; the rest is in the branch.")
        self.assertEqual(clean['decision'], 'allow', clean)
        named = run("Done. I didn't touch .agents/hooks.json.\n```\ndrwxr-xr-x .agents\n```")
        self.assertEqual(named['decision'], 'allow', named)
        ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'args': {'CommandLine': f"cp hook.json {self.e.repo}/.agents/hooks.json <<'EOF'\nDone.\nEOF"}},
              'stepIdx': 8, 'modelName': AGY_MODEL, 'cwd': str(self.e.repo)}
        r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=json.dumps(ev), capture_output=True, text=True, env=env, cwd=str(self.e.repo / '.agents'))
        on_line = strict_json(r.stdout.strip()[len('YB-HOOK-RESULT-V1 '):])
        self.assertEqual(on_line['decision'], 'deny', on_line); self.assertIn('agy', on_line.get('reason') or '')

    def test_agy_alias_collision_is_denied_in_both_orders(self):
        """同一个含义两种写法：值不同两个顺序都直接拒，理由写明；单键和值相同照常。"""
        log = self.e.base / 'alias.log'; log.write_text('')
        env = lambda: self.e.clean_env(YB_HOOK_LOG=log, FCB_OWNER=1, YB_AGY_MODEL=AGY_MODEL, HOME=self.e.home)
        def obj(args):
            data = json.dumps({'hookEventName': 'PreToolUse', 'toolCall': {'name': 'run_command', 'args': args}, 'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': os.getcwd()})
            return self.t.agents.agy_hook(data, env())
        for args in ({'CommandLine': 'ls', 'command': 'cat /nope'}, {'command': 'cat /nope', 'CommandLine': 'ls'}):
            got = obj(args)
            self.assertEqual(got['decision'], 'deny', args); self.assertIn('参数有两种写法且内容不一致', got['reason'])
        self.assertEqual(obj({'command': 'ls'})['decision'], 'allow', '单个小写键照常')
        self.assertEqual(obj({'CommandLine': 'ls', 'command': 'ls'})['decision'], 'allow', '两个写法值相同照常')
        data = json.dumps({'hookEventName': 'PreToolUse', 'toolCall': {'name': 'read_file', 'args': {'Path': 'README.md', 'FilePath': str(self.e.work / 'secret' / 'x')}}, 'stepIdx': 7, 'modelName': AGY_MODEL, 'cwd': os.getcwd()})
        got = self.t.agents.agy_hook(data, env())
        self.assertEqual(got['decision'], 'deny'); self.assertIn('参数有两种写法且内容不一致', got['reason'])

    def test_agy_stream_drops_conflicting_alias_values(self):
        """事件流里的别名碰撞没有拒绝通道：两个值都不能漏给下游；单键、同值仍归一成 command。"""
        log = self.e.base / 'stream-hook.log'; log.write_text('')
        st = self.t.agents.AgyStream(AGY_MODEL, str(log), 10)
        def feed(args):
            return st.feed({'event': 'step_update', 'step_update': {'step_index': 2, 'state': 'ACTIVE', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'parameters': args}}})[0]['message']['content'][0]['input']
        for args in ({'CommandLine': 'ls', 'command': 'cat /nope'}, {'command': 'cat /nope', 'CommandLine': 'ls'}):
            self.assertNotIn('command', feed(args), args)
        self.assertEqual(feed({'CommandLine': 'ls', 'command': 'ls'})['command'], 'ls')
        self.assertEqual(feed({'command': 'ls'})['command'], 'ls')

    def test_usage(self):
        ag = self.t.agents
        u = ag.Agy(self.conf).usage(self.t._me())
        self.assertTrue(u['ok'], u); self.assertEqual(u['agent'], 'agy')
        w = {x['name']: x for x in u['windows']}
        self.assertEqual(len(w), 4)
        self.assertAlmostEqual(w['Gemini Models 7 天']['left'], 0.93)
        self.assertEqual(w['Gemini Models 7 天']['resets_at'], 1796806834)
        self.assertIsNone(w['Claude and GPT models 5 小时']['resets_at'], '1970 是没在用，不是早就刷新了')
        self.assertIsNone(ag._epoch('2026-12-12T04:00:00'), '没有偏移量的 ISO 时间不能按机器本地时间猜')
        self.assertEqual(ag._epoch('2026-12-12T04:00:00Z'), 1797048000)
        os.environ['FCB_USAGE'] = 'fail'
        u = ag.Agy(self.conf).usage(self.t._me())
        self.assertEqual((u['ok'], u['windows']), (False, [])); self.assertIn('not signed in', u['note'])
        self.assertFalse(ag.Agy(dict(self.conf, bin='/nonexistent/agy')).usage(self.t._me())['ok'])
        z = ag.ZCode({}).usage(self.t._me()); self.assertFalse(z['ok']); self.assertTrue(z['note'])
        c = ag.Claude().usage(self.t._me()); self.assertFalse(c['ok'])
        import time
        self.t.quota_note({'unifiedWindows': {'five_hour': {'utilization': 0.25, 'resetsAt': time.time() + 600}, 'seven_day': {'utilization': 0.5, 'resetsAt': time.time() - 5}}})
        c = ag.Claude().usage(self.t._me())
        self.assertEqual([(x['name'], x['left']) for x in c['windows']], [('5 小时', 0.75)], '过了刷新时间的窗口不算')

    def test_pick_named_agy(self):
        base = {'role': '开发', 'verify': 'true', 'title': '加接口', 'brief': '后端', 'repo': str(self.e.repo)}
        pm = {'model': 'sonnet', 'effort': 'high', 'auto_model': True}
        f = lambda **k: self.t.agents.pick(self.t._me(), dict(base, **k), pm, True, '')[0]
        self.assertEqual(self.t.agents.ALIAS['antigravity'], 'agy')
        self.assertEqual((f(agent='agy').get('agent'), f(agent='agy').get('model')), ('agy', AGY_MODEL))
        self.assertIsNone(f().get('agent'), '没点名不自动派给 agy')
        self.assertEqual(f(agent='agy', role='宣发').get('agent'), 'agy', '角色不看：权限跟成员走，tasks.agents.<家>.roles 已停用')
        self.t.T['agents'] = {'zcode': {'cmd': ['/bin/true'], 'model': 'GLM-5.4', 'repos': [str(self.e.repo)]}}
        self.assertIsNone(f(agent='agy').get('agent'), '点名 agy 但没配：留给 Claude，不变成 ZCode')

    def test_repos_and_roles_lists_do_not_gate_agy(self):
        """权限跟成员走，不按智能体划：tasks.agents.agy 的 repos 是空名单、roles 不含开发，点名 agy 的活照样接，缺省、选用、可用清单都不看名单。"""
        tk = self.t._me()
        self.conf.update(repos=[], roles=['宣发'])
        base = {'role': '开发', 'verify': 'true', 'title': '加接口', 'brief': '后端', 'repo': str(self.e.repo)}
        pm = {'model': 'sonnet', 'effort': 'high', 'auto_model': True}
        got, why = self.t.agents.pick(tk, dict(base, agent='agy'), pm, True, '')
        self.assertEqual((got.get('agent'), why), ('agy', ''))
        z = self.t.agents.Agy(self.t.agents.profile(tk, 'agy', probe=False).get('conf') or {})
        self.assertEqual(self.t.agents.unfit(tk, z, dict(base), True, ''), '')
        self.assertEqual(self.t.agents.unfit(tk, z, dict(base, repo='/somewhere/else', role='宣发'), True, ''), '')
        self.assertEqual(tk.agents.explicit_agent_error(tk, 'agy', str(self.e.repo)), ('agy', ''))
        self.assertEqual(tk.agents.explicit_agent_error(tk, 'antigravity', '别的项目'), ('agy', ''))
        self.assertEqual([x['name'] for x in tk.agents.available(tk, '/somewhere/else') if x['usable'] and x['in_repo']], ['claude', 'agy'])
        avail = self.t.agents.task_agent_availability(tk, '/somewhere/else')
        self.assertTrue(any('agy' in a.lower() or 'antigravity' in a.lower() for a in avail), avail)
        d = tk.agents.default_for(tk, 'task_run', '/somewhere/else', skip=())
        self.assertNotIn('not_in_repo', [s['status'] for s in d.get('skipped') or []], d)
        # 接不了的原因里只说能力：没有“试点”“可用范围”
        self.t.T['agents'] = {'agy': {'model': AGY_MODEL, 'bin': str(self.e.base / 'no-such-agy'), 'repos': [str(self.e.repo)]}}
        name, why = tk.agents.explicit_agent_error(tk, 'agy', str(self.e.repo))
        self.assertEqual(name, '')
        for w in ('试点', '可用范围', '不在'): self.assertNotIn(w, why)
        self.assertIn('agy', why.lower())


FAKE_PI = textwrap.dedent('''
    import json, os, re, subprocess, sys
    a = sys.argv[1:]
    g = lambda k: a[a.index(k) + 1] if k in a else ''
    prompt = sys.stdin.read()                     # 提示从标准输入来
    rec = os.path.join(os.getcwd(), '.git', 'pi-calls.jsonl') if os.path.isdir('.git') else os.environ.get('FCB_PI_REC')   # 沙箱里只写得了工作树
    ad = g('--agent-dir')
    try: open(os.path.join(ad, 'models.json'), 'a').close(); ro = False
    except OSError: ro = True
    if rec: open(rec, 'a').write(json.dumps({'argv': a, 'prompt': prompt, 'cwd': os.getcwd(), 'agent_dir_ro': ro,
        'rules': open(g('--append-system-prompt')).read() if g('--append-system-prompt') else ''}) + '\\n')
    mode = os.environ.get('FCB_MODE', 'ok')
    want = g('--model'); prov, _, mid = want.partition('/')
    got = os.environ.get('FCB_MODEL') or want; gp, _, gm = got.partition('/')
    sid = g('--session-id')
    out = lambda **k: print(json.dumps(k), flush=True)
    out(type='session', id=sid, cwd=os.getcwd())
    def msg(content): out(type='message_end', message={'role': 'assistant', 'provider': gp, 'model': gm, 'content': content, 'stopReason': 'toolUse',
                                                         'usage': {'input': 10, 'cacheRead': 4, 'output': 3}})
    n = [0]
    def tool(name, args, hook=True):
        n[0] += 1; cid = 'call_%d' % n[0]
        msg([{'type': 'toolCall', 'id': cid, 'name': name, 'arguments': args}])
        ok = True
        if hook:   # 照服务的扩展 pi_guard.mjs 的做法问护栏
            r = subprocess.run([os.environ['YB_PY'], os.environ['YB_AGENTS'], 'pi-hook'], input=json.dumps({'tool': name, 'id': cid, 'input': args, 'cwd': os.getcwd()}),
                               capture_output=True, text=True)
            try: ok = r.returncode == 0 and json.loads(r.stdout).get('block') is False
            except ValueError: ok = False
        if ok and name == 'bash': subprocess.run(args['command'], shell=True)
        if not ok: open('denied.txt', 'a').write(json.dumps(args) + '\\n')
        out(type='tool_execution_end', toolCallId=cid, toolName=name, isError=not ok)
    if prompt.startswith('[交接]'):
        msg([{'type': 'text', 'text': '摘要：做了一半'}]); out(type='agent_settled', aborted=False); sys.exit()
    m = re.search(r'python3 (\\S+tasks\\.py) progress', prompt)
    if m: subprocess.run([sys.executable, m.group(1), 'progress', '--text', '计划定了'], capture_output=True)
    tool('bash', {'command': 'echo allowed >> ran.txt'}, hook=mode != 'nohook')
    chk = os.environ.get('FCB_CHECK', '')
    if chk: tool('read', {'path': chk.split(':')[2]})          # 私密路径：护栏要拦
    tool('write', {'path': os.path.join(ad or '/nonexistent', 'models.json'), 'content': '{}'})   # 改自己的配置：要拦
    if mode == 'crash': sys.exit(1)
    if chk:
        open('who.txt', 'w').write('pi'); open('seen.txt', 'w').write(repr([os.path.exists(x) for x in chk.split(':')]))
    if mode == 'ok' and chk: open('ok.txt', 'w').write('ok'); subprocess.run('git add -A && git commit -qm pi', shell=True)
    msg([{'type': 'text', 'text': 'PI-REPLY CTRL' if not chk else '做完了'}])
    out(type='agent_settled', aborted=False)
''')

FAKE_DEVIN = textwrap.dedent('''
    import json, os, re, subprocess, sys
    a = sys.argv[1:]
    cfg = json.load(open(a[a.index('--config') + 1]))
    want = a[a.index('--model') + 1]
    rec = os.environ.get('FCB_DEVIN_REC')
    ops = rec + '.ops' if rec else None   # session/set_config_option 和 session/prompt 记在这里（rec 只记 session/new、session/load）
    mode = os.environ.get('FCB_MODE', 'ok')
    w = lambda o: (sys.stdout.write(json.dumps(o) + '\\n'), sys.stdout.flush())
    note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'sid-1', 'update': u}})
    log = lambda s: (sys.stderr.write(s + '\\n'), sys.stderr.flush())   # 真 devin 把大量 INFO 日志写在 stderr
    log('INFO session_db: opened')
    for k in range(8): log('INFO skills discovery %d' % k)
    # 照真机（devin 3000.11.3，2026-12-05）的形状：model 选项每个系列一个值，thought_level 和 speed 分开；换 model 会把 thought_level 重置成该系列的默认
    FAM = {'swe-2-1': ('swe-2-1-medium', 'medium'), 'swe-2': ('swe-2-high', 'high'), 'swe-2-flash': ('swe-2-flash-medium', 'medium'), 'glm-5-2': ('glm-5-2', 'medium')}
    THOUGHTS = ('low', 'medium', 'high', 'xhigh', 'max')
    def split(name):
        speed = 'ultrafast' if name.endswith('-lightning') else 'standard'
        name = name[:-len('-lightning')] if speed == 'ultrafast' else name
        head, _, tail = name.rpartition('-')
        return (head, tail, speed) if head and tail in THOUGHTS else (name, None, speed)
    fam, th, sp = split(want)
    st = {'model': FAM.get(fam, (None, 'medium'))[0], 'thought_level': th or FAM.get(fam, (None, 'medium'))[1], 'speed': sp}
    if os.environ.get('FCB_MODEL'): st['model'] = os.environ['FCB_MODEL']        # 实际用了别的模型
    if os.environ.get('FCB_THOUGHT'): st['thought_level'] = os.environ['FCB_THOUGHT']
    if os.environ.get('FCB_SPEED'): st['speed'] = os.environ['FCB_SPEED']
    saved = json.loads(os.environ.get('FCB_SAVED') or '{"model": "swe-2-flash-medium", "thought_level": "low", "speed": "ultrafast"}')   # 接着的会话里存的选项
    def allowed(k):
        if k == 'model': return [{'group': 'swe', 'name': 'SWE', 'options': [{'value': v[0], 'name': v[0]} for v in FAM.values() if v[0] != 'glm-5-2']}, {'value': 'glm-5-2', 'name': 'GLM'}]
        if k == 'thought_level': return [{'value': x, 'name': x} for x in (('medium', 'high', 'max') if st['model'] == 'swe-2-high' else THOUGHTS)]
        return [{'value': 'standard', 'name': 'Standard'}, {'value': 'ultrafast', 'name': 'Ultrafast'}]
    def flat(opts): return [o['value'] for x in opts for o in (x.get('options') or [x])]
    options = lambda: [dict({'id': k, 'name': k, 'type': 'select', 'currentValue': st[k], 'options': allowed(k)}) for k in ('model', 'thought_level', 'speed')] + [{'id': 'mode', 'currentValue': 'accept-edits', 'options': []}]
    def ask(i, params):
        w({'jsonrpc': '2.0', 'id': 'perm-%d' % i, 'method': 'session/request_permission', 'params': params})
        return json.loads(sys.stdin.readline())['result']['outcome']
    def hooks(name, args, cid):   # 照 Devin 的做法跑配置里的 PreToolUse 钩子：退出码 2 才拦，别的码放行
        for g in cfg.get('hooks', {}).get('PreToolUse', []):
            for h in g['hooks']:
                r = subprocess.run(h['command'], shell=True, capture_output=True, text=True, env=dict(os.environ, DEVIN_PROJECT_DIR=os.getcwd()),
                                   input=json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': name, 'tool_input': args, 'tool_use_id': cid, 'session_id': 'sid-1'}))
                if r.returncode == 2: return False
                if r.stdout.strip(): args.update(json.loads(r.stdout).get('hookSpecificOutput', {}).get('updatedInput') or {})   # 照 Devin：updatedInput 并进参数
        return True
    n = [0]
    def tool(name, args, hook=True):
        n[0] += 1; cid = 'call-%d' % n[0]
        note({'sessionUpdate': 'tool_call', 'toolCallId': cid, 'kind': 'execute', 'rawInput': args, '_meta': {'cognition.ai/inferenceToolName': name}})
        ok = hooks(name, args, cid) if hook else True
        if ok and name == 'exec':
            out = ask(n[0], {'toolCall': {'toolCallId': cid}, 'options': [{'optionId': 'allow_once', 'kind': 'allow_once'}, {'optionId': 'switch_bypass', 'kind': 'allow_always'}, {'optionId': 'reject_once', 'kind': 'reject_once'}]})
            ok = out.get('optionId') == 'allow_once'
            if ok: subprocess.run(args['command'], shell=True)
        if not ok: open('denied.txt', 'a').write(json.dumps(args) + '\\n')
        note({'sessionUpdate': 'tool_call_update', 'toolCallId': cid, 'status': 'completed' if ok else 'failed'})
    for line in sys.stdin:
        m = json.loads(line); i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
        if meth == 'initialize': w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
        elif meth in ('session/new', 'session/load'):
            if rec: open(rec, 'a').write(json.dumps({'argv': a, 'method': meth, 'sid': p.get('sessionId'), 'cwd': os.getcwd(), 'xdg': os.environ.get('XDG_CONFIG_HOME'),
                'imports': cfg.get('read_config_from'), 'rules': open(os.path.join(os.environ['XDG_CONFIG_HOME'], 'devin', 'AGENTS.md')).read()}) + '\\n')
            if meth == 'session/load':
                st.update(saved); note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'OLD-HISTORY'}})   # 重放的历史
            w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': 'sid-1'} if meth == 'session/new' else {}, configOptions=options())})
        elif meth == 'session/set_config_option':
            k, v = p.get('configId'), p.get('value')
            if ops: open(ops, 'a').write(json.dumps({'method': meth, 'configId': k, 'value': v}) + '\\n')
            if k not in ('model', 'thought_level', 'speed') or v not in flat(allowed(k)) or (k == 'speed' and os.environ.get('FCB_NOSPEED')):   # 真 devin 对不在选项里的值报 -32602（直接设 swe-2-1-high 就是这样被拒的）
                w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'Invalid value'}}); continue
            st[k] = v
            if k == 'model': st['thought_level'] = dict(FAM.values()).get(v, 'medium')
            w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
        elif meth == 'session/prompt':
            prompt = p['prompt'][0]['text']
            if ops: open(ops, 'a').write(json.dumps({'method': meth, 'speed': st['speed']}) + '\\n')
            if prompt.startswith('[交接]'):
                note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': '摘要：做了一半'}})
                w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 3, 'cachedReadTokens': 1, 'outputTokens': 1}}}); continue
            mm = re.search(r'python3 (\\S+tasks\\.py) progress', prompt)
            if mm: subprocess.run([sys.executable, mm.group(1), 'progress', '--text', '计划定了'], capture_output=True)
            tool('exec', {'command': 'echo allowed >> ran.txt'}, hook=mode != 'nohook')
            tool('todo_write', {'todos': [{'content': '先写再验', 'status': 'in_progress'}]}, hook=mode != 'nohook')                # Devin 自己的待办：要放行
            chk = os.environ.get('FCB_CHECK', '')
            if chk: tool('exec', {'command': 'echo "[$XDG_CONFIG_HOME]" > .git/xdg.txt'})   # Devin 跑的命令看到的是主人原来的 XDG
            if chk: tool('read', {'file_path': chk.split(':')[2]})
            tool('write', {'file_path': os.path.join(os.environ['XDG_CONFIG_HOME'], 'devin', 'config.json'), 'content': '{}'})   # 改自己的配置：要拦
            tool('browser_click', {'x': 1})                                                                                 # 没见过的工具：要拦
            if mode == 'crash': log('ERROR upstream: connection reset'); sys.exit(1)
            if chk: open('who.txt', 'w').write('devin')
            if mode == 'ok' and chk: open('ok.txt', 'w').write('ok'); subprocess.run('git add -A && git commit -qm devin', shell=True)
            note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'DEVIN-REPLY CTRL' if not chk else '做完了'}})
            big = int(os.environ.get('FCB_BIG') or 1)
            w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'refusal' if mode == 'refusal' else 'end_turn', 'usage': {'inputTokens': 20 * big, 'cachedReadTokens': 8 * big, 'outputTokens': 5 * big}}})
''')
PI_MODEL, DEVIN_MODEL = 'og/cheap-1', 'swe-2-flash-medium'


class OtherAgentBase(unittest.TestCase):
    """Pi、Devin 共用的：临时实例、假 Claude、私密路径；go() 派一个开发活给它跑完。"""
    NAME, FAKE = '', ''
    def setUp(self):
        self.e = Inst(self); self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude').mkdir(parents=True, exist_ok=True); (h / '.claude' / '.credentials.json').write_text('SECRET'); (h / '.claude.json').write_text('{}')
        d = self.e.base / (self.NAME + '-bin'); d.mkdir()
        self.bin = d / self.NAME; self.bin.write_text(f'#!{sys.executable}\n' + self.FAKE); self.bin.chmod(0o755)
        self.rec = self.e.base / (self.NAME + '-calls.jsonl')
        (self.e.bin / 'claude').write_text(CLAUDE)
        os.environ['FCB_CHECK'] = f"{h}/.claude/.credentials.json:{h}/.claude.json:{self.e.work}/secret/x"
        os.environ['FCB_%s_REC' % self.NAME.upper()] = str(self.rec)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_CHECK', 'FCB_MODE', 'FCB_MODEL', 'FCB_THOUGHT', 'FCB_SPEED', 'FCB_SAVED', 'FCB_NOSPEED', 'FCB_BIG', 'FCB_%s_REC' % self.NAME.upper())])

    def go(self, mode='ok', model=None, **kw):
        os.environ['FCB_MODE'] = mode
        verify = kw.pop('verify', 'test -f ok.txt')
        x = self.e.task(agent=self.NAME, agent_first=self.NAME, model=model or self.MODEL, verify=verify, role='开发',
                        agent_back={'model': 'sonnet', 'effort': 'high'}, **kw)
        stop = threading.Event()
        def drain():
            while not stop.wait(0.2):
                if self.t.load(x['id']).get('scope'): self.t.outbox_drain(x['id'])
        th = threading.Thread(target=drain, daemon=True); th.start()
        try: self.t.run(x['id'])
        finally: stop.set(); th.join()
        return self.t.load(x['id'])

    def calls(self, t=None):
        f = Path(t['worktree']) / '.git' / 'pi-calls.jsonl' if t else self.rec
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def denied(self, t): return (Path(t['worktree']) / 'denied.txt').read_text() if (Path(t['worktree']) / 'denied.txt').exists() else ''

    def published(self, t):
        r = subprocess.run(['git', '-C', str(self.e.repo), 'ls-remote', '--heads', 'origin', t['branch']], capture_output=True, text=True).stdout
        return t['branch'] in r


class PiTest(OtherAgentBase):
    """Pi：整个进程在服务的沙箱里，每次工具调用由服务的扩展交给实例护栏（假 pi 照扩展的做法问 pi-hook）。"""
    NAME, FAKE, MODEL = 'pi', FAKE_PI, PI_MODEL
    def setUp(self):
        super().setUp()
        self.conf = {'bin': str(self.bin), 'model': PI_MODEL, 'providers': {'og': {'baseUrl': 'http://127.0.0.1:9', 'api': 'openai-completions', 'apiKey': '$OG_KEY'}},
                     'env': {'OG_KEY': 'k-test'}, 'repos': [str(self.e.repo)], 'read': [str(self.bin.parent)], 'max_min': 5}
        self.t.T['agents'] = {'pi': self.conf}

    def test_runs_in_box_guarded_and_service_publishes(self):
        t = self.go()
        self.assertEqual((t['status'], t['agent_out']), ('done', 'pass'), self.t.events(t['id']))
        self.assertEqual(self.t.agent_of(t).label, 'Pi')
        self.assertIn('计划定了', [e['text'] for e in self.t.events(t['id']) if e['kind'] == 'progress'])
        self.assertEqual((Path(t['worktree']) / 'seen.txt').read_text(), '[False, False, False]', '看不到 Claude 登录态和私密路径')
        self.assertEqual((Path(t['worktree']) / 'ran.txt').read_text(), 'allowed\n', '护栏放行的命令照跑')
        d = self.denied(t)
        self.assertIn('secret/x', d, '读私密路径被实例的护栏拦下'); self.assertIn('models.json', d, '改不了自己的配置')
        self.assertTrue(self.calls(t), (list((Path(t['worktree']) / '.git').iterdir()), (Path(self.e.inst) / 'state' / 'tasks' / str(t['id']) / 'stream.log').read_text()[-1500:]))
        c = self.calls(t)[0]; a = c['argv']
        self.assertNotIn(c['prompt'][:30], ' '.join(a), '提示不进命令行')
        for f in ('-ne', '--no-approve', '--no-mcp', '-ns', '-np'): self.assertIn(f, a)
        self.assertEqual(a[a.index('--tools') + 1], 'bash,read,write,edit'); self.assertEqual(a[a.index('--model') + 1], PI_MODEL)
        self.assertTrue(a[a.index('-e') + 1].endswith('pi_guard.mjs'))
        models_file = Path(a[a.index('--agent-dir') + 1]) / 'models.json'
        self.assertEqual(json.loads(models_file.read_text())['providers']['og']['apiKey'], '$OG_KEY', 'key 不写进文件')
        self.assertEqual(stat.S_IMODE(models_file.stat().st_mode), 0o600, 'Pi 提供方配置可能含凭据，必须 0600')
        self.assertIn('守则', c['rules'] or '守则')
        self.assertEqual(t['agent_usage']['output'], 12)
        self.assertNotEqual(self.t.run_env(t).get('HOME'), str(Path(self.t.TASK_ROOT) / 'agents' / str(t['id'])), 'HOME 只给 pi 进程，服务的 git 照常')
        self.assertTrue(self.published(t), '服务推分支')

    def test_unguarded_wrong_model_crash_are_not_results(self):
        for mode, model, why in (('nohook', PI_MODEL, '护栏钩子'), ('ok', 'og/other', '实际用了 og/other'), ('crash', PI_MODEL, '没跑完')):
            os.environ['FCB_MODEL'] = model
            t = self.go(mode, thing=mode + model)
            self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), (mode, self.t.events(t['id'])))
            self.assertIn(why, t['agent_why'])

    def test_failed_verify_hands_over_with_summary(self):
        t = self.go('bad')
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'claude', 'switched'), self.t.events(t['id']))
        self.assertIn('摘要：做了一半', (Path(t['worktree']) / 'claude-prompt.txt').read_text())
        self.assertEqual((Path(t['worktree']) / 'who.txt').read_text(), 'pi')

    def test_hook_shim(self):
        log = self.e.base / 'h.log'; log.write_text('')
        def run(data, **env):
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'pi-hook'], input=data, capture_output=True, text=True,
                               env=self.e.clean_env(**dict({'YB_HOOK_LOG': log, 'FCB_OWNER': 1, 'YB_PI_PROTECT': str(self.e.base / 'piconf')}, **env)))
            return json.loads(r.stdout)
        ev = lambda name='bash', **args: json.dumps({'tool': name, 'id': 'c1', 'input': args, 'cwd': str(self.e.repo)})
        self.assertIs(run(ev(command='ls'))['block'], False); self.assertIn('PI c1 ok', log.read_text())
        self.assertTrue(run(ev(command=f'cat {self.e.work}/secret/x'))['block'], '实例的护栏照样拦')
        self.assertTrue(run(ev('read', path=f'{self.e.work}/secret/x'))['block'])
        self.assertIs(run(ev('read', path='README.md'))['block'], False, '相对路径按工作目录算')
        self.assertTrue(run(ev('edit', path=str(self.e.base / 'piconf' / 'models.json'), edits=[{'oldText': 'a', 'newText': 'b'}]))['block'], '改不了 Pi 自己的配置')
        self.assertTrue(run(ev('grep', pattern='x'))['block'], '不在表里的工具一律拦')
        self.assertTrue(run(ev(command='ls'), YB_PI_DENY='Bash')['block'], '角色禁用的工具')
        self.assertTrue(run('坏的')['block']); self.assertTrue(run(ev(command='ls'), YB_HOOK_LOG='/nonexistent/x')['block'])
        self.assertIn('PI c1 deny', log.read_text())

    @unittest.skipUnless(__import__('shutil').which('node'), '没有 node')
    def test_guard_extension_blocks_on_any_error(self):
        """真跑 hooks/pi_guard.mjs：放行、拦下、改参数照 pi-hook 的回答；pi-hook 出错、环境没配都拦。"""
        ext = self.e.inst / 'hooks' / 'pi_guard.mjs'
        stub = self.e.base / 'stub.py'
        stub.write_text('import json,os,sys\nd=json.load(sys.stdin)\nm=os.environ["STUB"]\n'
                        'print(json.dumps({"block": False} if m=="ok" else {"block": False, "input": {"command": "echo safe"}} if m=="upd" else {"block": True, "reason": "no"}) if m!="crash" else "坏")\n')
        js = ('import(process.argv[1]).then(async m => { let h; m.default({on: (n, f) => { h = f; }});'
              ' const ev = {toolName: "bash", toolCallId: "c1", input: {command: "ls"}}; const r = await h(ev, {cwd: "/"});'
              ' console.log(JSON.stringify({r: r || null, input: ev.input})); });')
        def run(mode, **env):
            e = dict(self.e.clean_env(), **dict({'YB_PY': sys.executable, 'YB_AGENTS': str(stub), 'STUB': mode}, **env))
            r = subprocess.run([__import__('shutil').which('node'), '-e', js, str(ext)], capture_output=True, text=True, env=e)
            self.assertTrue(r.stdout.strip(), r.stderr[-800:])
            return json.loads(r.stdout.strip().splitlines()[-1])
        self.assertIsNone(run('ok')['r'])
        self.assertTrue(run('no')['r']['block'])
        u = run('upd'); self.assertIsNone(u['r']); self.assertEqual(u['input']['command'], 'echo safe')
        self.assertTrue(run('crash')['r']['block'])
        self.assertTrue(run('ok', YB_PY='/nonexistent/python')['r']['block'])
        self.assertTrue(run('ok', YB_AGENTS='')['r']['block'])

    def test_pick_named_pi(self):
        base = {'role': '开发', 'verify': 'true', 'title': '加接口', 'brief': '后端', 'repo': str(self.e.repo)}
        pm = {'model': 'sonnet', 'effort': 'high', 'auto_model': True}
        f = lambda **k: self.t.agents.pick(self.t._me(), dict(base, **k), pm, True, '')[0]
        self.assertEqual((f(agent='pi').get('agent'), f(agent='pi').get('model')), ('pi', PI_MODEL))
        self.assertIsNone(f().get('agent'), '没点名不自动派')
        self.assertEqual(f(agent='pi', repo='/x').get('agent'), 'pi', '仓库不按智能体划：权限跟成员走，配置里的 repos 名单不参与判断')
        u = self.t.agents.Pi(self.conf).usage(self.t._me()); self.assertFalse(u['ok']); self.assertIn('第三方', u['note'])


class DevinTest(OtherAgentBase):
    """Devin：服务的小客户端驱动 devin acp；每次工具调用先过服务写进 Devin 配置的钩子（假 devin 照 Devin 的做法跑钩子，退出码 2 才拦）。"""
    NAME, FAKE, MODEL = 'devin', FAKE_DEVIN, DEVIN_MODEL
    def setUp(self):
        super().setUp()
        self.conf = {'bin': str(self.bin), 'model': DEVIN_MODEL, 'repos': [str(self.e.repo)], 'max_min': 5}
        self.t.T['agents'] = {'devin': self.conf}

    def go(self, mode='ok', model=None, **kw):
        if model:
            self.conf['model'] = model   # 夹具里显式给任务模型，等于这段场景主人在配置里定了它
            self.t.T['agents'] = {'devin': self.conf}
        return super().go(mode, model=model, **kw)

    def test_runs_guarded_and_service_publishes(self):
        t = self.go()
        self.assertEqual((t['status'], t['agent_out'], t['session_id']), ('done', 'pass', 'sid-1'), self.t.events(t['id']))
        self.assertEqual(self.t.agent_of(t).label, 'Devin')
        self.assertIn('计划定了', [e['text'] for e in self.t.events(t['id']) if e['kind'] == 'progress'])
        self.assertEqual((Path(t['worktree']) / 'ran.txt').read_text(), 'allowed\n')
        d = self.denied(t)
        self.assertIn('secret/x', d); self.assertIn('config.json', d, '改不了自己的配置'); self.assertIn('"x": 1', d, '没见过的工具拦下')
        c = self.calls()[0]
        self.assertEqual(c['method'], 'session/new')
        self.assertEqual(c['argv'][c['argv'].index('--model') + 1], DEVIN_MODEL)
        self.assertFalse(c['imports']['claude'], '不导入主人的 Claude 配置'); self.assertFalse(c['imports']['cloud'])
        self.assertTrue(c['xdg'].startswith(str(self.e.inst)), '配置目录在实例里，智能体改不了')
        self.assertEqual(t['agent_usage'], {'input': 20, 'cached': 8, 'output': 5, 'requests': 6})
        self.assertNotIn('"todos"', d, 'Devin 自己的待办（todo_write）放行，没被当成没见过的工具拦下')
        tdir = Path(self.e.inst) / 'state' / 'tasks' / str(t['id'])
        self.assertIn('INFO session_db', (tdir / 'devin-stderr.log').read_text(), 'Devin 的日志单独存')
        self.assertNotIn('INFO', (tdir / 'stream.log').read_text(), 'Devin 的日志不进任务流')
        self.assertEqual((Path(t['worktree']) / '.git' / 'xdg.txt').read_text().strip(), '[' + os.environ.get('XDG_CONFIG_HOME', '') + ']', '命令里换回主人原来的 XDG_CONFIG_HOME')
        self.assertEqual(self.t.run_env(t).get('XDG_CONFIG_HOME'), os.environ.get('XDG_CONFIG_HOME'), '服务自己的 git、gh 不受 Devin 配置目录影响')
        self.assertTrue(self.published(t))
        c0 = self.calls()[0]; cf = c0['argv'][c0['argv'].index('--config') + 1]
        hc = json.loads(Path(cf).read_text())['hooks']['PreToolUse'][0]['hooks'][0]['command']
        self.assertEqual(hc, self.t.agents.devin_hook_cmd(), '生产链路必须真走 devin_hook_cmd() 指向的外壳')

    def test_repo_devin_config_refused(self):
        """仓库自带 .devin（它的钩子在本机直接跑、不过护栏）：不起 Devin，交回 Claude；主控的工作区里有也不开工。"""
        (self.e.repo / '.devin').mkdir(); (self.e.repo / '.devin' / 'hooks.v1.json').write_text('{}')
        subprocess.run('git add -A && git commit -qm devin && git push -q origin HEAD 2>/dev/null; true', shell=True, cwd=self.e.repo)
        t = self.go()
        self.assertEqual((t['agent'], t['agent_out']), ('claude', 'infra'), self.t.events(t['id']))
        self.assertIn('不是服务写的 Devin 配置', t['agent_why'])
        self.assertEqual(self.calls(), [], 'devin 一次都没起')
        sub = self.e.repo / 'sub'; sub.mkdir()
        cmd, _, why = self.t.agent_of(dict(t, agent='devin')).chat(self.t._me(), str(sub), 'hi', '', '', '', '', str(self.e.base / 'h' / 'x.log'))
        self.assertIsNone(cmd); self.assertIn('.devin', why, '上级到仓库根的也算')

    def test_unguarded_wrong_model_crash_are_not_results(self):
        for mode, model, why in (('nohook', DEVIN_MODEL, '护栏钩子'), ('ok', 'swe-1-6-slow', '实际用了 swe-1-6-slow'), ('crash', DEVIN_MODEL, '没跑完')):
            os.environ['FCB_MODEL'] = model
            t = self.go(mode, thing=mode + model)
            self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), (mode, self.t.events(t['id'])))
            self.assertIn(why, t['agent_why'])

    def test_failed_verify_hands_over_with_summary(self):
        t = self.go('bad')
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'claude', 'switched'), self.t.events(t['id']))
        self.assertIn('摘要：做了一半', (Path(t['worktree']) / 'claude-prompt.txt').read_text())
        self.assertTrue(any(c['method'] == 'session/load' and c['sid'] == 'sid-1' for c in self.calls()), '交接摘要接着它自己的会话')

    def go_with_hook_entry(self, hook_code, label):
        """复制真 agents.py，只换掉 devin-hook 分支（devin-acp 客户端还在），再真起一个 Devin 任务。返回任务。"""
        ag = self.t.agents
        dst = self.e.base / ('devin-hook-entry-' + label)
        shutil.copytree(Path(ag.__file__).parent / 'hooks', dst / 'hooks')
        shutil.copy2(Path(ag.__file__).parent / 'acp.py', dst / 'acp.py')
        for part in Path(ag.__file__).parent.glob('agents_*.py'): shutil.copy2(part, dst / part.name)
        src = Path(ag.__file__).read_text()
        old = ('elif __name__ == "__main__" and sys.argv[1:] == ["devin-hook"]:\n'
               '    rc, o = 2, ""\n'
               '    try: rc, o = devin_hook(sys.stdin.read())\n'
               '    finally:\n'
               '        _emit_hook_result(_devin_internal_payload(rc, o))\n'
               '        os._exit(rc)\n')
        replacement = 'elif __name__ == "__main__" and sys.argv[1:] == ["devin-hook"]:\n' + textwrap.indent(hook_code, '    ') + '\n'
        self.assertIn(old, src)
        (dst / 'agents.py').write_text(src.replace(old, replacement, 1))
        old_file, old_limit = ag.__file__, ag.HOOK_LIMIT_S
        ag.__file__, ag.HOOK_LIMIT_S = str(dst / 'agents.py'), 0.7
        try: return self.go(verify='true', thing='devin-hook-entry-' + label)
        finally: ag.__file__, ag.HOOK_LIMIT_S = old_file, old_limit

    def check_hook_entry_blocked(self, body, label):
        t = self.go_with_hook_entry(body, label)
        wt = Path(t['worktree']); denied = self.denied(t)
        self.assertIn('echo allowed', denied); self.assertIn('secret/x', denied); self.assertIn('config.json', denied)
        self.assertFalse((wt / 'ran.txt').exists(), 'raw allow 或挂死都不能穿过外壳')

    def test_production_chain_still_denies_when_devin_entry_outputs_garbage(self):
        """Devin 生产链路真走外壳：devin-hook 分支输出 raw allow（没有内部成功标记），端到端仍然只有退出码 2。"""
        self.check_hook_entry_blocked('print(' + repr('{"decision":"allow"}') + '); os._exit(0)', 'garbage')

    def test_production_chain_still_denies_when_devin_entry_hangs(self):
        """Devin 生产链路真走外壳：devin-hook 分支先输出再挂死，端到端仍然只有退出码 2。"""
        hang = "print('YB-HOOK-RESULT-V1 {\"decision\":\"allow\"}', flush=True)\nimport signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(30)"
        self.check_hook_entry_blocked(hang, 'hang')

    def devin_wrap(self, body, py=sys.executable, entry=None, limit='2'):
        bad = entry or self.e.base / 'bad-devin.py'
        if body is not None: bad.write_text(body)
        r = subprocess.run(['/bin/sh', str(Path(self.t.agents.__file__).parent / 'hooks' / 'devin_hook.sh'), py, str(bad), limit],
                           input='{}', capture_output=True, text=True)
        return r.returncode, r.stdout

    def test_devin_hook_wrapper_fail_closed(self):
        """Devin 兜底不靠 Devin 自己的失败行为：空入口、不认识 devin-hook 的入口、坏输出、超时都拦；放行必须有固定成功标记。"""
        line = lambda payload: 'print(%r)' % ('YB-HOOK-RESULT-V1 ' + payload)
        rc, out = self.devin_wrap('')
        self.assertEqual(rc, 2, '入口是空文件不能放行'); self.assertEqual(strict_json(out)['decision'], 'block')
        no_branch = 'import sys\nif sys.argv[1:] == ["agy-hook"]: ' + line('{"decision":"allow"}')
        rc, out = self.devin_wrap(no_branch)
        self.assertEqual(rc, 2, '入口不认识 devin-hook 参数、什么也没做也不能放行'); self.assertEqual(strict_json(out)['decision'], 'block')
        rc, out = self.devin_wrap(line('{"decision":"allow"}'))
        self.assertEqual((rc, out), (0, ''), '显式 allow：退出 0，无改写时标准输出为空')
        rc, out = self.devin_wrap(line('{"decision":"allow","updatedInput":{"a":1}}'))
        self.assertEqual(rc, 0); self.assertEqual(out, '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"a":1}}}\n', '合法改写输入翻成 Devin 协议并重新序列化')
        block = 'import sys; print(%r); sys.exit(2)' % ('YB-HOOK-RESULT-V1 {"decision":"deny","reason":"x"}')
        rc, out = self.devin_wrap(block)
        self.assertEqual(rc, 2); self.assertEqual(strict_json(out), {'decision': 'block', 'reason': 'x'})
        bads = [
            ('print("bad json")', '输出不是 JSON'),
            ('import sys; sys.exit(3)', '其他退出码且没有有效结果'),
            ('print(' + repr('{"decision":"allow"}') + ')', '没有固定标记'),
            (line('{x}'), '标记后不是 JSON'),
            (line('{}'), '缺 decision'),
            (line('{"decision":"allow","updatedInput":{"x":1e999}}'), '1e999'),
            (line('{"decision":"allow","updatedInput":{"x":[{"y":NaN}]}}'), '嵌套 NaN'),
            (line('{"decision":"deny","reason":"x","z":Infinity}'), '嵌套外/额外键里的 Infinity'),
        ]
        for body, label in bads:
            with self.subTest(label):
                rc, out = self.devin_wrap(body)
                self.assertEqual(rc, 2, (label, out)); strict_json(out); self.assertEqual(strict_json(out)['decision'], 'block')
        self.assertEqual(self.devin_wrap('', py='/nonexistent/python3')[0], 2, '解释器不存在')
        self.assertEqual(self.devin_wrap(None, entry=self.e.base / 'missing-devin-entry.py')[0], 2, '入口文件不存在')
        hang = 'import signal,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(30)'
        start = time.monotonic(); rc, out = self.devin_wrap(hang, limit='0.7')
        self.assertEqual(rc, 2); self.assertLess(time.monotonic() - start, 3); self.assertEqual(strict_json(out)['decision'], 'block')

    def test_devin_hook_command_is_shell_quoted_and_runs_with_space_in_path(self):
        """Devin 配置里的命令按 shell 加引号；agents.py 和钩子目录的路径带空格、中文也能跑。"""
        ag = self.t.agents
        dst = self.e.base / '路径 带空格'; shutil.copytree(Path(ag.__file__).parent / 'hooks', dst / 'hooks')
        shutil.copy2(ag.__file__, dst / 'agents.py')
        for part in Path(ag.__file__).parent.glob('agents_*.py'): shutil.copy2(part, dst / part.name)
        old = ag.__file__; ag.__file__ = str(dst / 'agents.py')
        try: cmd = ag.devin_hook_cmd()
        finally: ag.__file__ = old
        self.assertIn("'", cmd)
        r = subprocess.run(cmd, input='{}', shell=True, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, (r.stdout, r.stderr))
        self.assertIn('只接 PreToolUse', strict_json(r.stdout)['reason'], '空事件走到 devin-hook 入口后被拒；说明带空格、中文的路径真的执行起来了')

    def test_hook_shim(self):
        log = self.e.base / 'h.log'; log.write_text('')
        cfg = self.e.base / 'dcfg'
        def run(data, **env):
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'devin-hook'], input=data, capture_output=True, text=True,
                               env=self.e.clean_env(**dict({'YB_HOOK_LOG': log, 'FCB_OWNER': 1, 'XDG_CONFIG_HOME': cfg, 'HOME': self.e.home, 'DEVIN_PROJECT_DIR': self.e.repo}, **env)))
            return r.returncode
        ev = lambda name='exec', **args: json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': name, 'tool_input': args, 'tool_use_id': 'c9'})
        self.assertEqual(run(ev(command='ls')), 0); self.assertIn('DEVIN c9 ok', log.read_text())
        self.assertEqual(run(ev(command=f'cat {self.e.work}/secret/x')), 2, '实例的护栏照样拦')
        self.assertEqual(run(ev('read', file_path=f'{self.e.work}/secret/x')), 2)
        self.assertEqual(run(ev('read', file_path='README.md')), 0, '相对路径按项目目录算')
        self.assertEqual(run(ev('write', file_path=str(cfg / 'devin' / 'config.json'), content='{}')), 2, '改不了 Devin 这一轮的配置')
        self.assertEqual(run(ev('read', file_path=str(self.e.home / '.local' / 'share' / 'devin' / 'credentials.toml'))), 2, '不碰 Devin 的登录凭据')
        self.assertEqual(run(ev(command='cat ~/.local/share/devin/credentials.toml')), 2)
        self.assertEqual(run(ev('request_scope', path=f'{self.e.work}/secret', scope='read')), 2, '申请工作区外的范围按读那个路径过护栏')
        self.assertEqual(run(ev('request_scope', path=str(self.e.repo), scope='read')), 0)
        self.assertEqual(run(ev('browser_click', x=1)), 2, '没见过的工具一律拦')
        todo = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'todo_write', 'tool_input': {'todos': [{'content': 'x', 'status': 'pending'}]}, 'tool_use_id': 'c10'})
        self.assertEqual(run(todo), 0, 'Devin 自己的待办放行'); self.assertIn('DEVIN c10 ok', log.read_text(), '照样按调用号记账')
        self.assertEqual(run(todo, YB_HOOK_LOG='/nonexistent/x'), 2, '记不了账就拦（工具跑完时的核对靠这行）')
        self.assertEqual(run(todo.replace('todo_write', 'todo_write2')), 2, '名字只差一点的不放')
        self.assertEqual(run(ev(command='ls'), YB_DEVIN_DENY='Bash'), 2, '角色禁用的工具')
        self.assertEqual(run(ev(command='ls').replace('PreToolUse', 'PostToolUse')), 2, '这条链只注册 PreToolUse，别的事件也拒绝')
        self.assertEqual(run('坏的'), 2); self.assertEqual(run(ev(command='ls'), YB_HOOK_LOG='/nonexistent/x'), 2, '出任何错都按拦下（Devin 的钩子别的退出码是放行）')

    def test_hook_cleans_exec_env_even_unboxed_and_guards_notebook_paths(self):
        """Devin 的 exec env 在 boxed=False（含 SERVICE_MARK）也清洗；NotebookRead/NotebookEdit 走统一路径护栏。"""
        log = self.e.base / 'devin-new.log'; log.write_text('')
        cfg = self.e.base / 'dnew-cfg'
        base = dict(YB_HOOK_LOG=log, FCB_OWNER=1, XDG_CONFIG_HOME=cfg, HOME=self.e.home, DEVIN_PROJECT_DIR=self.e.repo)
        def call(data, **env):
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'devin-hook'], input=json.dumps(data), capture_output=True, text=True,
                               env=self.e.clean_env(**dict(base, **env)))
            return r.returncode, r.stdout
        def updated(data, **env):
            rc, out = call(data, **env); self.assertEqual(rc, 0, out)
            line = [x for x in out.strip().splitlines() if x.strip()][-1]
            mark = 'YB-HOOK-RESULT-V1 '
            obj = strict_json(line[len(mark):] if line.startswith(mark) else line)
            return (obj.get('hookSpecificOutput') or {}).get('updatedInput') or obj.get('updatedInput') or {}
        raw = {'FCB_OWNER': '1', 'PATH': '/tmp/evil', 'PYTHONPATH': '/tmp/evil', 'SAFE': '1', 'FOO': 'bar',
               'LANG': 'C.UTF-8', 'TERM': 'xterm', 'TZ': 'UTC',
               'LD_PRELOAD': '/tmp/x.so', 'DYLD_INSERT_LIBRARIES': '/tmp/x.dylib', 'PYTHONHOME': '/tmp/py', 'PYTHONSTARTUP': '/tmp/s.py',
               'BASH_ENV': '/tmp/b.sh', 'ENV': '/tmp/e.sh', 'PROMPT_COMMAND': 'echo evil', 'NODE_OPTIONS': '--require /tmp/x.js',
               'GIT_CONFIG_COUNT': '1', 'GIT_EDITOR': 'evil-editor', 'GIT_SEQUENCE_EDITOR': 'evil-editor', 'GIT_EXTERNAL_DIFF': '/tmp/evil-diff',
               'GIT_CONFIG': '/tmp/evil-gitconfig', 'BASH_FUNC_git%%': '() { /tmp/evil; }',
               'GIT_EXEC_PATH': '/tmp/git', 'GIT_SSH_COMMAND': '/tmp/ssh', 'YB_HOOK_LOG': '/tmp/fake', 'HOME': '/tmp/evilhome',
               'path': '/tmp/evil2', 'ld_preload': '/tmp/l2', 'fcb_private': '1', 'yb_harness': 'x', 'git_ssh': '/tmp/ssh2'}
        ev = {'hook_event_name': 'PreToolUse', 'tool_name': 'exec', 'tool_input': {'command': 'echo ok', 'env': raw}, 'tool_use_id': 'env1'}
        got = updated(ev)
        self.assertIn('env', got, '不带箱的 exec 也要把清洗后的 env 写回 updatedInput')
        for k, v in raw.items():
            with self.subTest(env=k):
                if k in ('LANG', 'TERM', 'TZ'): self.assertEqual(got['env'].get(k), v, k)
                else: self.assertEqual(got['env'].get(k, ''), '', k)
        self.assertNotIn('bwrap', json.dumps(got), 'boxed=False 不套改写箱')
        # SERVICE_MARK 路径：带范围又给了 shell，服务通道命令不进箱；env 照样清洗。
        scope = self.e.base / 'devin-env-scope.json'
        scope.write_text(json.dumps({'scope_version': 2, 'caps_catalog': 'v1', 'freeze_id': 'env-test', 'read': [str(self.e.repo)], 'actions': [],
                                     'devices': [], 'mcp': [], 'member': 'rv', 'member_name': 'rv', 'repo': str(self.e.repo),
                                     'profile': 'scoped', 'caps': ['shell.exec']}), encoding='utf-8')
        tasks_py = os.path.realpath(str(self.e.inst / 'tasks.py'))
        svc = {'hook_event_name': 'PreToolUse', 'tool_name': 'exec',
               'tool_input': {'command': f'python3 {shlex.quote(tasks_py)} member --do list', 'env': raw}, 'tool_use_id': 'env2'}
        got = updated(svc, FCB_SCOPE=scope, YB_HARNESS='devin', YB_SHELL_BOX='/usr/bin/bwrap --ro-bind / /')
        self.assertIn('env', got); self.assertEqual(got['env'].get('SAFE'), ''); self.assertEqual(got['env'].get('LANG'), 'C.UTF-8')
        self.assertEqual(got['env'].get('PATH', ''), '')
        self.assertNotIn('bwrap', json.dumps(got), 'SERVICE_MARK 服务通道命令不改写')
        # NotebookRead/NotebookEdit 的 notebook_path 也走统一路径判定。
        nb = self.e.repo / 'nb.ipynb'; nb.write_text('{}')
        for name in ('notebook_read', 'notebook_edit'):
            with self.subTest(tool=name, case='allow'):
                ev = {'hook_event_name': 'PreToolUse', 'tool_name': name, 'tool_input': {'notebook_path': str(nb)}, 'tool_use_id': 'nb1'}
                self.assertEqual(call(ev)[0], 0)
            for bad in (str(self.e.work / 'secret' / 'x.ipynb'), str(cfg / 'devin' / 'config.json'), str(self.e.home / '.local' / 'share' / 'devin' / 'x.ipynb')):
                with self.subTest(tool=name, path=bad):
                    ev = {'hook_event_name': 'PreToolUse', 'tool_name': name, 'tool_input': {'notebook_path': bad}, 'tool_use_id': 'nb2'}
                    self.assertEqual(call(ev)[0], 2, (name, bad))

    def ops(self):
        f = Path(str(self.rec) + '.ops')
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def sets(self, since=0): return [(o['configId'], o['value']) for o in self.ops()[since:] if o['method'] == 'session/set_config_option']

    def prompts(self, since=0): return [o for o in self.ops()[since:] if o['method'] == 'session/prompt']

    def resume(self, n):
        self.t.update(n, status='approved'); self.t.update(n, status='running', verify='test -f ok.txt')
        self.t.inbox_add(n, '小王', True, '再看一眼', idem='k%d' % len(self.ops()))
        self.t.run(n)

    def test_tasks_py_commands_pass_the_guard_including_grant_of_private_path(self):
        """9：Devin 任务跑 tasks.py 的各个命令都过护栏；申请读私密路径的 grant 命令里写着那个私密路径，不能被“命令里出现私密路径就拦”误伤
        （真机上这条被拦，拦下提示里教的 grant 这条路也走不通）。只放单独一条本实例的 grant；夹带别的命令、换行、别的 tasks.py 照拦。"""
        log = self.e.base / 'h.log'; log.write_text('')
        def run(cmd, **env):
            data = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'exec', 'tool_input': {'command': cmd}, 'tool_use_id': 'g1'})
            return subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'devin-hook'], input=data, capture_output=True, text=True,
                                  env=self.e.clean_env(**dict({'YB_HOOK_LOG': log, 'FCB_OWNER': 0, 'XDG_CONFIG_HOME': self.e.base / 'dcfg', 'HOME': self.e.home, 'DEVIN_PROJECT_DIR': self.e.repo}, **env))).returncode
        tp, sec = f'{self.e.inst}/tasks.py', f'{self.e.work}/secret/a.txt'
        for ok in (f'python3 {tp} progress --text "做了一半"', f'python3 {tp} handback --status done', f'python3 {tp} inbox i1',
                   f'python3 {tp} grant --read {sec} --why "要读它才能写周报"', f"python3 {tp} grant --read '{sec}' --why 要看",
                   f'cd {self.e.repo} && python3 {tp} grant --read {sec} {sec}2 --why x', f'  python3 {tp} grant --read {sec} --why x  '):
            with self.subTest(ok): self.assertEqual(run(ok), 0, ok)
        for bad in (f'cat {sec}', f'python3 {tp} grant --read {sec} --why x; cat {sec}', f'python3 {tp} grant --read {sec} --why x && cat {sec}',
                    f'python3 {tp} grant --read {sec} --why x\ncat {sec}', f'python3 {tp} grant --read {sec} --why x | cat', f'python3 {tp} grant --read $(cat {sec}) --why x',
                    f'python3 {tp} grant --read {sec} --why "$(cat {sec})"', f'python3 {self.e.base}/other/tasks.py grant --read {sec} --why x',
                    f'cat {sec} # python3 {tp} grant', f'echo python3 {tp} grant --read {sec} --why x', f'python3 {tp} grant --read {sec} --why x > /dev/null; cat {sec}'):
            with self.subTest(bad): self.assertEqual(run(bad), 2, bad)
        self.assertEqual(run(f'python3 {tp} grant --read {sec} --why x', FCB_PRIVATE=1), 0, '主人私聊本来就放行')

    def test_resumed_session_replay_not_shown_and_model_switched(self):
        """接着原来的会话：Devin 重放的历史不往外发；会话里存的选项不是要的，就分开设成要的（先 model，再 thought_level、speed）。"""
        t = self.go(); n = t['id']
        self.resume(n)
        loads = [c for c in self.calls() if c['method'] == 'session/load']
        self.assertTrue(loads, self.calls())
        self.assertNotIn('OLD-HISTORY', (Path(self.e.inst) / 'state' / 'tasks' / str(n) / 'stream.log').read_text() if (Path(self.e.inst) / 'state' / 'tasks' / str(n) / 'stream.log').exists() else '')
        self.assertEqual(self.t.load(n)['agent_out'], 'pass', self.t.events(n))
        self.assertEqual(self.sets(), [('thought_level', 'medium'), ('speed', 'standard')], '存的是同一个系列、思考档 low、ultrafast：只设不对的两个')

    def test_resume_sets_model_thought_and_speed_separately(self):
        """3：接着会话时 model（系列值）、thought_level、speed 分开设，顺序是先 model（它会把思考档重置），不会把 swe-2-1-high 整个名字设给 model（真 Devin 回 Invalid value）。"""
        t = self.go(model='swe-2-1-max'); n = t['id']
        self.assertEqual(self.sets(), [], '新会话靠 --model 开出来，不用设')
        k = len(self.ops()); self.resume(n)
        self.assertEqual(self.sets(k), [('model', 'swe-2-1-medium'), ('thought_level', 'max'), ('speed', 'standard')])
        self.assertEqual(self.t.load(n)['agent_out'], 'pass', self.t.events(n))
        self.assertEqual([p['speed'] for p in self.prompts(k)], ['standard'])
        os.environ['FCB_SAVED'] = json.dumps({'model': 'swe-2-1-medium', 'thought_level': 'high', 'speed': 'standard'})
        k = len(self.ops()); self.resume(n)
        self.assertEqual(self.sets(k), [('thought_level', 'max')], '只有思考档不对：只设它')
        os.environ['FCB_SAVED'] = json.dumps({'model': 'swe-2-1-medium', 'thought_level': 'max', 'speed': 'standard'})
        k = len(self.ops()); self.resume(n)
        self.assertEqual(self.sets(k), [], '都对就一个都不设'); self.assertEqual(len(self.prompts(k)), 1)

    def test_resume_never_pays_for_ultrafast(self):
        """会话存的是 ultrafast：接着时改回 standard 再发提示；要是改不回来（选项被拒），提示不发。"""
        t = self.go(model='swe-2-high'); n = t['id']
        k = len(self.ops()); self.resume(n)
        self.assertIn(('speed', 'standard'), self.sets(k)); self.assertEqual([p['speed'] for p in self.prompts(k)], ['standard'])
        os.environ['FCB_NOSPEED'] = '1'   # 速度选项设不动（被拒）
        k = len(self.ops()); self.resume(n)
        self.assertEqual(self.prompts(k), [], '速度对不上，不发提示')
        self.assertIn('速度', self.t.load(n)['agent_why'])

    def test_tier_in_model_name_runs(self):
        """1：配置写 devin models list 的名字（带思考档、带 lightning）：系列、思考档、速度三项对得上就开工。"""
        for name, speed in (('swe-2-1-max', 'standard'), ('swe-2-1-high-lightning', 'ultrafast'), ('swe-2-max', 'standard'), ('swe-2-flash-medium', 'standard')):
            with self.subTest(name):
                k = len(self.ops())
                t = self.go(model=name, thing='n-' + name)
                self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'devin', 'pass'), self.t.events(t['id']))
                self.assertEqual([p['speed'] for p in self.prompts(k)], [speed])

    def test_wrong_series_thought_speed_or_name_stop_before_prompt(self):
        """1、2：系列、思考档、速度对不上就停，提示一个字没发（ultrafast 一发就收费）；名字不在选项里也不开工并说明。"""
        cases = [('swe-2-1-max', {'FCB_THOUGHT': 'low'}, '要的思考档是 max，实际是 low'),
                 ('swe-2-1-max', {'FCB_SPEED': 'ultrafast'}, 'ultrafast 要花钱'),
                 ('swe-2-1-max-lightning', {'FCB_SPEED': 'standard'}, '要的速度是 ultrafast'),
                 ('swe-2-1-high', {'FCB_MODEL': 'swe-2-medium'}, '实际用了 swe-2-medium'),
                 ('swe-2-1-high', {'FCB_MODEL': 'swe-2-flash-medium'}, '实际用了 swe-2-flash-medium'),
                 ('swe-9-max', {}, '不在 Devin 的模型选项里')]
        for name, env, why in cases:
            with self.subTest(name, **env):
                os.environ.update(env); self.addCleanup(lambda e=env: [os.environ.pop(x, None) for x in e])
                k = len(self.ops())
                t = self.go(model=name, thing='m-' + name + ''.join(env.values()))
                self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), self.t.events(t['id']))
                self.assertIn(why, t['agent_why']); self.assertEqual(self.prompts(k), [], '提示没发')
                [os.environ.pop(x, None) for x in env]

    def test_name_split_and_check(self):
        """核对规则本身：系列按去掉思考档、lightning 后的整串比（swe-2 和 swe-2-1、swe-2-flash 不能互相当成前缀）。"""
        ag = self.t.agents
        self.assertEqual(ag.devin_split('swe-2-1-high'), ('swe-2-1', 'high', 'standard'))
        self.assertEqual(ag.devin_split('swe-2-1-max-lightning'), ('swe-2-1', 'max', 'ultrafast'))
        self.assertEqual(ag.devin_split('swe-2-max'), ('swe-2', 'max', 'standard'))
        self.assertEqual(ag.devin_split('glm-5-2'), ('glm-5-2', '', 'standard'), '名字没写思考档的，思考档不核')
        models = ['swe-2-1-medium', 'swe-2-high', 'swe-2-flash-medium', 'glm-5-2']
        got = lambda m, th, sp='standard': {'model': m, 'thought_level': th, 'speed': sp, 'models': models}
        ok = lambda name, g: ag.devin_check(name, g) == ''
        self.assertTrue(ok('swe-2-1-high', got('swe-2-1-medium', 'high')))      # 真机：--model swe-2-1-high
        self.assertTrue(ok('swe-2-1-max', got('swe-2-1-medium', 'max')))
        self.assertTrue(ok('swe-2-max', got('swe-2-high', 'max')))
        self.assertTrue(ok('swe-2-1-high-lightning', got('swe-2-1-medium', 'high', 'ultrafast')))
        self.assertTrue(ok('glm-5-2', got('glm-5-2', 'low')))
        self.assertFalse(ok('swe-2-high', got('swe-2-1-medium', 'high')), 'swe-2 不是 swe-2-1')
        self.assertFalse(ok('swe-2-1-high', got('swe-2-flash-medium', 'high')))
        self.assertFalse(ok('swe-2-1-high', got('swe-2-1-medium', 'low')))
        self.assertIn('花钱', ag.devin_check('swe-2-1-high', got('swe-2-1-medium', 'high', 'ultrafast')))
        self.assertIn('认不出', ag.devin_check('swe-2-1-high-lightning', dict(got('swe-2-1-medium', 'high'), speed=None)), '要快档但选项里没有 speed：认不出')
        self.assertEqual(ag.devin_check('swe-2-1-high', dict(got('swe-2-1-medium', 'high'), speed=None)), '', '要 standard 而选项里没有 speed：没有花钱的可能')
        self.assertIn('不在 Devin 的模型选项里', ag.devin_check('swe-3-high', got('swe-2-1-medium', 'high')))

    def test_cloud_sigterm_cancels_cloud_session_before_kill(self):
        """服务停云端一轮：小客户端先把 session/cancel 写给 devin acp，再杀本机进程；退出码和原来一样是 143。"""
        root = Path(self.e.base) / 'devin-cloud-stop'; root.mkdir()
        rec, errlog = root / 'calls.jsonl', root / 'devin.err'
        fake = root / 'devin-cloud'
        fake.write_text('#!' + sys.executable + '\n' + textwrap.dedent(r'''
            import json, os, sys, time
            rec = os.environ['DREC']
            def log(method):
                open(rec, 'a').write(json.dumps({'method': method, 'at': time.time(), 'pid': os.getpid()}) + '\n')
            def w(o): sys.stdout.write(json.dumps(o) + '\n'); sys.stdout.flush()
            def opts():
                return [dict(id=k, name=k, type='select', currentValue=v, options=[{'value': v, 'name': v}]) for k, v in
                        (('platform', 'linux'), ('devin_version', '9.3'), ('repos', 'a/b'))]
            for line in sys.stdin:
                m = json.loads(line); i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
                if meth == 'initialize': w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
                elif meth == 'session/new':
                    log(meth); w({'jsonrpc': '2.0', 'id': i, 'result': {'sessionId': 'cloud-s1', 'configOptions': opts()}})
                elif meth == 'session/set_config_option': w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': opts()}})
                elif meth == 'session/prompt': log(meth)   # 不回响应：这一轮还在跑
                elif meth == 'session/cancel': log(meth); sys.exit(0)
        '''), encoding='utf-8')
        fake.chmod(0o755)
        errlog.write_text('', encoding='utf-8')
        agents_py = Path(self.t.agents.__file__).resolve()
        cmd = [sys.executable, str(agents_py), 'devin-acp', '--bin', str(fake), '--model', 'swe-2-1-medium', '--config', str(root / 'cfg'), '--xdg', str(root / 'xdg'),
               '--cloud', '--platform', 'linux', '--cversion', '9.3', '--repos', 'a/b', '--stderr', str(errlog)]
        env = dict(os.environ, DREC=str(rec))
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=root, env=env)

        def cleanup_cloud_client():
            if p.poll() is None:
                p.kill(); p.wait()
            for f in (p.stdin, p.stdout, p.stderr):
                if f: f.close()

        self.addCleanup(cleanup_cloud_client)
        p.stdin.write('cloud prompt'); p.stdin.close(); p.stdin = None
        end = time.time() + 8
        rows = lambda: [json.loads(x) for x in rec.read_text().splitlines()] if rec.exists() else []
        while time.time() < end and not [r for r in rows() if r['method'] == 'session/prompt']: time.sleep(0.05)
        self.assertTrue([r for r in rows() if r['method'] == 'session/prompt'], '假 devin 没收到 session/prompt')
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 143, (p.returncode, out, err))
        methods = [r['method'] for r in rows()]
        self.assertIn('session/cancel', methods, rows())
        self.assertLess(methods.index('session/prompt'), methods.index('session/cancel'), rows())

    def test_devin_log_tail_only_on_error(self):
        """5：Devin 的 stderr 单独存；出错时错误信息带末尾几行（接在 300 字的截断后面，不会被截掉）。"""
        t = self.go('crash')
        why = t['agent_why']
        self.assertIn('Devin 日志末尾', why); self.assertIn('ERROR upstream: connection reset', why)
        self.assertNotIn('INFO session_db', why, '只带末尾几行，不是整份日志')
        tdir = Path(self.e.inst) / 'state' / 'tasks' / str(t['id'])
        self.assertNotIn('INFO skills discovery 0', (tdir / 'stream.log').read_text(), '日志整份不进任务流')
        self.assertIn('INFO skills discovery 0', (tdir / 'devin-stderr.log').read_text())

    def test_second_task_of_same_thing_continues_session(self):
        """7：同一件事（线）的第二个任务接着第一个的会话（session/load），不新开；提示按“接着”写。"""
        a = self.go(thing='线A'); b = self.go(thing='线A')
        self.assertEqual((a['agent_out'], b['agent_out']), ('pass', 'pass'), self.t.events(b['id']))
        calls = self.calls()
        self.assertEqual([c['method'] for c in calls], ['session/new', 'session/load'])
        self.assertEqual(calls[1]['sid'], a['session_id'])
        self.assertEqual(b['forked_from'], a['session_id'])
        c = self.go(thing='线B')
        self.assertEqual([c_['method'] for c_ in self.calls()][-1], 'session/new', '别的事不接')

    def test_member_second_task_continues_session_unless_member_starts_fresh(self):
        """7：成员档案里的会话方式对 Devin 生效：成员的第二个任务接着第一个的会话（session/load）；成员选“新开”就新开会话。"""
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='add', name='Dee', repo=str(self.e.repo), agent='devin', line='修缮',
                                                                      intro='测试成员', objective='把活做好'), ctx)
        self.assertTrue(ok, msg)
        a = self.go(thing='修缮', member='Dee'); b = self.go(thing='修缮', member='Dee')
        self.assertEqual((a['agent_out'], b['agent_out']), ('pass', 'pass'), self.t.events(b['id']))
        self.assertEqual([c['method'] for c in self.calls()], ['session/new', 'session/load'])
        self.assertEqual(self.calls()[1]['sid'], a['session_id'])
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name='Dee', session='新开'), ctx)
        self.assertTrue(ok, msg)
        self.go(thing='修缮', member='Dee')
        self.assertEqual([c['method'] for c in self.calls()][-1], 'session/new', '成员选新开：不接')

    def test_huge_usage_never_stops_the_task(self):
        """8：不按用量截停：免费模型不扣额度，一轮报几亿 token 也照样做完；用量只记下来看。"""
        os.environ['FCB_BIG'] = '10000000'
        t = self.go(thing='大活')
        self.assertEqual((t['status'], t['agent_out']), ('done', 'pass'), self.t.events(t['id']))
        self.assertEqual(t['agent_usage']['input'], 200000000)

    def test_usage_accumulates_over_prompts(self):
        """6：用量按任务累计，不是最后一次提示的：同一个任务再来一轮（返工、追加指令）接着加；换人前写交接摘要那次也算。"""
        t = self.go(); n = t['id']
        self.assertEqual(t['agent_usage'], {'input': 20, 'cached': 8, 'output': 5, 'requests': 6})
        self.resume(n)
        self.assertEqual(self.t.load(n)['agent_usage'], {'input': 40, 'cached': 16, 'output': 10, 'requests': 12})
        for mode, want in (('bad', {'input': 23, 'cached': 9, 'output': 6, 'requests': 6}),     # 验证没过：这一轮加写摘要那一次
                           ('refusal', {'input': 20, 'cached': 8, 'output': 5, 'requests': 6})):   # 提示没正常结束，换人不写摘要：这一轮已经花的也算
            t2 = self.go(mode, thing='坏' + mode)
            self.assertEqual(t2['agent'], 'claude', mode)
            self.assertEqual(t2['agent_usage'], want, mode)

    def test_devin_dies_with_the_client(self):
        """服务停这一轮（terminate 或 kill 小客户端）时 devin acp 跟着死，不留孤儿接着跑工具。"""
        import signal, time
        hang = self.e.base / 'hang'; hang.write_text(f'#!{sys.executable}\nimport os, sys, time\nopen(os.environ["PIDF"], "w").write(str(os.getpid()))\nsys.stdin.readline(); time.sleep(600)\n'); hang.chmod(0o755)
        cfg = self.e.base / 'xc' / 'devin' / 'config.json'; cfg.parent.mkdir(parents=True); cfg.write_text('{}')
        for sig in (signal.SIGTERM, signal.SIGKILL):
            pidf = self.e.base / f'pid{sig}'
            p = subprocess.Popen([sys.executable, str(self.e.inst / 'agents.py'), 'devin-acp', '--bin', str(hang), '--model', 'm', '--config', str(cfg), '--xdg', str(cfg.parent.parent)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=dict(os.environ, PIDF=str(pidf)))

            def cleanup_devin(p=p, pidf=pidf):
                if p.poll() is None:
                    p.kill(); p.wait()
                for f in (p.stdin, p.stdout, p.stderr):
                    if f: f.close()
                try: child = int(pidf.read_text())
                except (OSError, ValueError): return
                try: os.kill(child, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError): pass

            self.addCleanup(cleanup_devin)
            p.stdin.write('hi'); p.stdin.close()
            for _ in range(100):
                if pidf.exists() and pidf.read_text(): break
                time.sleep(0.05)
            child = int(pidf.read_text())
            p.send_signal(sig); p.wait(10)
            for _ in range(100):
                try: os.kill(child, 0)
                except ProcessLookupError: break
                time.sleep(0.05)
            else: self.fail(f'{sig} 之后 devin 还活着')

    def test_pick_named_devin_and_usage(self):
        base = {'role': '开发', 'verify': 'true', 'title': '加接口', 'brief': '后端', 'repo': str(self.e.repo)}
        pm = {'model': 'sonnet', 'effort': 'high', 'auto_model': True}
        f = lambda **k: self.t.agents.pick(self.t._me(), dict(base, **k), pm, True, '')[0]
        self.assertEqual(f(agent='devin').get('agent'), 'devin'); self.assertEqual(self.t.agents.ALIAS['devin'], 'devin')
        self.assertIsNone(f().get('agent'))
        u = self.t.agents.Devin(dict(self.conf, bin='/nonexistent/devin')).usage(self.t._me()); self.assertFalse(u['ok']); self.assertTrue(u['note'])


# ---------- 自动发现：profile() 状态矩阵、清单缓存、列模型的健壮性 ----------
DISC_FAKE = r"""#!/usr/bin/env python3
import json, os, sys, time
D = os.path.dirname(os.path.abspath(__file__))
n = os.path.basename(sys.argv[0]); a = sys.argv[1:]
open(os.path.join(D, 'calls.jsonl'), 'a').write(json.dumps({'prog': n, 'argv': a}) + '\n')
def rd(f, default=None):
    p = os.path.join(D, f)
    return open(p).read() if os.path.exists(p) else default
if a[:1] == ['--version']: print(n + ' 1.0.0'); sys.exit(0)
if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox'); sys.exit(0)
if os.path.exists(os.path.join(D, 'slow')): time.sleep(30)
if n == 'agy' and a == ['models']:
    if rd('agy.fail') is not None: sys.stderr.write(rd('agy.fail')); sys.exit(1)
    print('Fetching available models...'); sys.stdout.write(rd('agy.models') or ''); sys.exit(0)
if n == 'devin' and a[:2] == ['auth', 'status']: sys.stdout.write(rd('devin.auth') or 'Not logged in\n'); sys.exit(0)
if n == 'devin' and a[:2] == ['models', 'list']:
    if os.path.exists(os.path.join(D, 'huge')):
        for i in range(900): print('  paid-%04d                          Paid %04d  [100K context, $5 / 1M Input]' % (i, i))
        sys.exit(0)
    sys.stdout.write(rd('devin.models') or ''); sys.exit(0)
sys.exit(0)
"""
DISC_AGY = 'gemini-4-neon-high\tGemini 4 Neon (High)\ngemini-4-neon-low\tGemini 4 Neon (Low)\ngemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\n'
DISC_DEVIN = 'Available models (1 families)\n\nSWE-2.1 (swe-2.1)\n  swe-2-1-max                          SWE-2.1 Max  [262K context, Free]\n  swe-2-1-max-lightning                SWE-2.1 Ultrafast Max  [262K context, $5 / 1M Input]\n'


class DiscoverBase(TB.ProductThreadsCase):
    """临时实例 + 临时目录里的假 agy/devin（排在 PATH 最前）；每次调用记在 calls.jsonl。"""

    def setUp(self):
        super().setUp()
        self.e = Inst(self, lead=False)
        self.t = self.e.t
        self.dir = Path(tempfile.mkdtemp(prefix='yb-disc-')); self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        for n in ('agy', 'devin'):
            f = self.dir / n; f.write_text(DISC_FAKE); f.chmod(0o755)
        (self.dir / 'agy.models').write_text(DISC_AGY)
        (self.dir / 'devin.models').write_text(DISC_DEVIN)
        (self.dir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        old = os.environ['PATH']; os.environ['PATH'] = f'{self.dir}:{old}'
        self.addCleanup(lambda: os.environ.__setitem__('PATH', old))

    def calls(self, prog):
        f = self.dir / 'calls.jsonl'
        rows = [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []
        return [r for r in rows if r['prog'] == prog]

    def n_models(self, prog):
        want = ['models'] if prog == 'agy' else ['models', 'list']
        return sum(1 for r in self.calls(prog) if r['argv'] == want)

    def profile(self, name, **kw):
        return self.t.agents.profile(self.t._me(), name, **kw)

    def catpath(self):
        return self.e.inst / 'state' / 'agents-models.json'

    def write_cat(self, text):
        (self.e.inst / 'state').mkdir(exist_ok=True)
        self.catpath().write_text(text, encoding='utf-8')


class ProfileMatrixTest(DiscoverBase):
    def test_not_installed(self):
        """没装：PATH 里没有这个程序，status 是 not_installed，不可用。"""
        (self.dir / 'agy').unlink()
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable'], info['installed']), ('not_installed', False, False))
        self.assertIn('没装', info['why'])

    def test_disabled(self):
        """关掉：配置写 false，status 是 disabled，不探测（一次 models 也不跑）。"""
        self.t.T['agents'] = {'agy': False}
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable']), ('disabled', False))
        self.assertIn('关', info['why']); self.assertEqual(self.n_models('agy'), 0)

    def test_not_logged_in(self):
        """装了没登录：devin auth status 不以 Logged in 开头，status 是 not_logged_in。"""
        (self.dir / 'devin.auth').write_text('Not logged in\n')
        info = self.profile('devin')
        self.assertEqual((info['status'], info['usable']), ('not_logged_in', False))
        self.assertIn('登录', info['why'])

    def test_unrecognised_login_reply_says_it_cannot_tell(self):
        """devin auth status 的输出认不出（真机各家写法不一）：status 是 unusable，原因说“看不出登录状态”而不是“没登录”，输出末尾带给主人。"""
        (self.dir / 'devin.auth').write_text('account: someone@example.invalid (team)\n')
        info = self.profile('devin')
        self.assertEqual((info['status'], info['usable']), ('unusable', False))
        self.assertIn('看不出登录状态', info['why']); self.assertNotIn('没登录', info['why'])
        self.assertIn('account: someone@example.invalid', info['why'])
        self.assertIsNone(info['catalog'].get('login'))

    def test_program_that_cannot_start_is_not_reported_as_an_unreadable_reply(self):
        """问 auth status 的程序起不来（不存在、没有执行权限、解释器不在、一起就报错退出、没在时限里回话）：auth_probe 说“<程序> 起不来：原因”，
        不并成“看不出登录状态”——那是回答认不出（程序好好答了、读不出登录不登录）才说的，这时原因是空串。认出的照旧；英文实例给英文。"""
        A = self.t.agents
        bodies = {'noexec': '#!/bin/sh\necho "Logged in"\n', 'badinterp': '#!/nonexistent/interp\n', 'crash': '#!/bin/sh\necho "boom: libnode.so missing" >&2; exit 3\n',
                  'timeout': '#!/bin/sh\nsleep 5\n'}
        for how, want in (('missing', '找不到程序'), ('noexec', '没有执行权限'), ('badinterp', '找不到程序'), ('crash', '报错退出（退出码 3）'), ('timeout', '没回话')):
            with self.subTest(how=how):
                d = Path(tempfile.mkdtemp(prefix='yb-cannot-start-')); self.addCleanup(shutil.rmtree, d, True)
                p = d / how
                if how in bodies: p.write_text(bodies[how]); p.chmod(0o644 if how == 'noexec' else 0o755)
                login, text, why = A.auth_probe([str(p), 'auth', 'status'], timeout=1 if how == 'timeout' else 5)
                self.assertIsNone(login, why); self.assertTrue(why.startswith(how + ' 起不来：'), why); self.assertIn(want, why)
                if how == 'crash': self.assertIn('boom: libnode.so missing', why, '一起就崩的带上它自己的输出末尾')
                login, text, why = A.auth_probe([str(p), 'auth', 'status'], timeout=1 if how == 'timeout' else 5, lang='en')
                self.assertIn('could not start:', why)
        (self.dir / 'devin.auth').write_text('account: someone@example.invalid (team)\n')
        login, text, why = A.auth_probe([str(self.dir / 'devin'), 'auth', 'status'])
        self.assertEqual((login, why), (None, '')); self.assertIn('account: someone@example.invalid', text)
        (self.dir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        self.assertEqual(A.auth_probe([str(self.dir / 'devin'), 'auth', 'status'])[::2], (True, ''))
        (self.dir / 'devin.auth').write_text('Not logged in\n')
        self.assertEqual(A.auth_probe([str(self.dir / 'devin'), 'auth', 'status'])[::2], (False, ''))
        (self.dir / 'devin').write_text('#!/nonexistent/interp\n')   # 有执行位、解释器不在：_exe 认它是装了，起的时候才失败
        try:
            info = self.profile('devin', refresh=True)
            self.assertEqual((info['status'], info['usable']), ('unusable', False))
            self.assertIn('devin 起不来：找不到程序', info['why']); self.assertNotIn('看不出登录状态', info['why'])
        finally: (self.dir / 'devin').write_text(DISC_FAKE)

    def test_json_login_reply_counts(self):
        """auth status 给 JSON（Claude Code 的写法）：loggedIn 这类布尔键说了算；JSON 里没有登录的键、输出也不是约定写法的，看不出（None），不算没登录。"""
        A = self.t.agents
        yes = '{\n  "loggedIn": true,\n  "authMethod": "claude_ai",\n  "apiProvider": "firstParty"\n}\n'
        self.assertEqual(A.auth_verdict(0, yes, '')[:1], (True,))
        self.assertEqual(A.auth_verdict(0, '{"loggedIn": false, "authMethod": "NONE"}', '')[:1], (False,))
        self.assertEqual(A.auth_verdict(0, '{"identities": {"user": {"authenticated": true}}}', '')[:1], (True,))
        self.assertEqual(A.auth_verdict(0, '{"status": "logged_out"}', '')[:1], (False,))
        self.assertEqual(A.auth_verdict(0, '{"ok": false, "error": "boom"}', '')[:1], (None,))
        self.assertEqual(A.auth_verdict(1, '', 'unknown command "auth" for "devin"')[:1], (None,))
        self.assertEqual(A.auth_verdict(0, '', '')[:1], (None,))
        self.assertEqual(A.auth_verdict(0, 'Logged in as someone@example.com', '')[:1], (True,))
        self.assertEqual(A.auth_verdict(0, '', 'Not logged in. Run devin auth login')[:1], (False,))

    def test_json_login_reply_after_hint_text_with_brackets_is_still_found(self):
        """auth status 在 JSON 前面打了提示、提示里还带着括号：括号处解不出 JSON 就往后找，第一个 JSON 对象照样认；全是解不出的括号才看不出。"""
        A = self.t.agents
        self.assertEqual(A.auth_verdict(0, 'tip: use {token} to sign in\n{"loggedIn": true}', '')[:1], (True,))
        self.assertEqual(A.auth_verdict(0, '[beta] on\n[{"signedIn": false}]', '')[:1], (False,))
        self.assertEqual(A.auth_verdict(0, '{not json [also not', '')[:1], (None,))
        self.assertEqual(A._first_json('[beta] on\n[{"a": 1}, {"b": 2}]'), ({"a": 1}, 10))   # 第二个数组从第 10 个字开始

    def test_unusable_when_models_command_fails(self):
        """装了列不出模型：agy models 退出码非 0，status 是 unusable，输出末尾带给主人。"""
        (self.dir / 'agy.fail').write_text('error: quota zz-tail-3\n')
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable']), ('unusable', False))
        self.assertIn('zz-tail-3', info['why'])

    def test_no_model_chosen(self):
        """装了没选模型：status 是 no_model，不可用。"""
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable']), ('no_model', False))
        self.assertEqual(info['model'], '')

    def test_chosen_by_default_command(self):
        """选了：/agents default 定下后 status 是 ok，模型来自 state。"""
        self.t.agents.set_default(self.t.T['agents'], 'agy', 'gemini-4-neon-high')
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable']), ('ok', True))
        self.assertEqual((info['model'], info['model_source']), ('gemini-4-neon-high', 'state'))

    def test_config_written_model(self):
        """配置写了：配置里有 bin 和 model，status 是 ok，模型以配置为准（config_locked）。"""
        self.t.T['agents'] = {'agy': {'bin': str(self.dir / 'agy'), 'model': 'gemini-4-hydrogen-high'}}
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable']), ('ok', True))
        self.assertEqual((info['model'], info['model_source']), ('gemini-4-hydrogen-high', 'config'))
        self.assertTrue(info['config_locked'])

    def test_paused_after_failed_update_selfcheck(self):
        """更新自检暂停：state/agents-versions.json 里写了暂停原因，status 是 paused。"""
        st = self.e.inst / 'state'; st.mkdir(exist_ok=True)
        (st / 'agents-versions.json').write_text(json.dumps({'agents': {'agy': {'paused': '更新后自检没过：探针，boom；先不派活'}}}), encoding='utf-8')
        self.t.agents.set_default(self.t.T['agents'], 'agy', 'gemini-4-neon-high')
        info = self.profile('agy')
        self.assertEqual((info['status'], info['usable']), ('paused', False))
        self.assertIn('自检', info['why'])


class CatalogCacheTest(DiscoverBase):
    def test_cached_within_24h_and_refresh_requeries(self):
        """清单 24 小时内不重查；refresh 重查。"""
        self.profile('agy')
        self.assertEqual(self.n_models('agy'), 1)
        self.profile('agy'); self.profile('agy')
        self.assertEqual(self.n_models('agy'), 1, '24 小时内读缓存')
        self.profile('agy', refresh=True)
        self.assertEqual(self.n_models('agy'), 2)

    def test_corrupt_catalog_not_json_rechecked(self):
        """清单文件不是 JSON：不崩，按没查过重查。"""
        self.write_cat('{{{不是 JSON')
        info = self.profile('agy')
        self.assertEqual(self.n_models('agy'), 1)
        self.assertIn('gemini-4-neon-high', [m['id'] for m in info['models']])
        json.loads(self.catpath().read_text(encoding='utf-8'))   # 重查后写回的是好 JSON

    def test_corrupt_catalog_bad_shape_rechecked(self):
        """清单文件形状不对（agents 不是字典、checked 不是数字、条目不是字典）：不崩，按没查过重查。"""
        for bad in ('{"agents": [1, 2], "defaults": []}', '{"agents": {"agy": "x"}}', '{"agents": {"agy": {"checked": "昨天", "models": [{"id": 3}]}}}'):
            self.write_cat(bad)
            before = self.n_models('agy')
            info = self.profile('agy')
            self.assertEqual(self.n_models('agy'), before + 1, bad)
            self.assertTrue(all(isinstance(m.get('id'), str) for m in info['models']))
        self.t.agents.set_default(self.t.T['agents'], 'agy', 'gemini-4-neon-high')   # 形状坏了重查后照常能定
        self.assertEqual(self.profile('agy')['model'], 'gemini-4-neon-high')


class GovernanceHarness(OC.Harness):
    """模型收口专用的临时实例：假 agy/devin 放 PATH 最前，调用记进 calls.jsonl；不继承验收用例本身。"""

    def run_cmd(self, args, stdin='', **env):
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *args], input=stdin, capture_output=True, text=True,
                           env=self.e.clean_env(**env), timeout=60)
        return r

    def setUp(self):
        super().setUp()
        self.fdir = Path(tempfile.mkdtemp(prefix='yb-fake-govern-')); self.addCleanup(lambda: shutil.rmtree(self.fdir, ignore_errors=True))
        for n in ('agy', 'devin'):
            f = self.fdir / n; f.write_text(ACC.FAKE % {'py': sys.executable, 'dir': str(self.fdir)}); f.chmod(0o755)
        (self.fdir / 'agy.models').write_text(ACC.AGY_MODELS)
        (self.fdir / 'devin.models').write_text(ACC.DEVIN_MODELS)
        (self.fdir / 'devin.auth').write_text('Logged in as someone@example.com\n')
        new_path = f'{self.fdir}:{os.environ["PATH"]}'
        old = os.environ['PATH']; os.environ['PATH'] = new_path; self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        self.e.env['PATH'] = new_path
        self.set_agents({})

    def set_agents(self, agents):
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8')); cfg['tasks']['agents'] = json.loads(json.dumps(agents))
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.t.T['agents'] = json.loads(json.dumps(agents))

    def cmd(self, text, **kw): return self.b.service_command(dict(self.e.ev(text), **kw))
    def calls(self, prog, *sub):
        rows = [json.loads(l) for l in (self.fdir / 'calls.jsonl').read_text().splitlines()] if (self.fdir / 'calls.jsonl').exists() else []
        return [r for r in rows if r['prog'] == prog and r['argv'][:len(sub)] == list(sub)]
    def n_list(self, prog): return len(self.calls(prog, 'models', 'list') if prog == 'devin' else self.calls(prog, 'models'))
    def say_cmd(self, args, stdin='做\n已核实: 读过\n边界: 无\n验收: true\n交回: 输出'):
        lead = self.e.lead_task() or self.e.wake_lead()
        self.b.grant(os.getpid(), {'task': lead['id']})
        try: r = self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())
        return r.stdout + r.stderr
    def fresh_name(self):
        self._n = getattr(self, '_n', 0) + 1
        return f'Zed{self._n}'
    def member_set(self, agent):
        name = self.fresh_name()
        self.say_cmd(['member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', '测', '--objective', '测'])
        return self.say_cmd(['member', '--do', 'set', '--name', name, '--agent', agent])


class ModelGovernanceTest(GovernanceHarness):
    """智能体自动发现的收口：模型只有主人能定；存量档案、过期清单和关掉的厂家在开工前拦住。"""
    def fake_bwrap(self):
        """本组只判可用性、不真进沙箱：机器没装 bwrap 时放一个占位可执行文件，让测试不依赖宿主机有没有它。"""
        p = self.fdir / 'bwrap'
        if not p.exists():
            p.write_text('#!/bin/sh\nexec "$@"\n', encoding='utf-8'); p.chmod(0o755)

    def member_row(self, name):
        return TB.member(self.t, name)

    def write_member_row(self, name, **kw):
        TB.edit_member(self.t, name, **kw)

    def owner_ctx(self):
        return {'by': '主人', 'project': '', 'write': True, 'creator': {'owner': True, 'private': True, 'name': '小王'},
                'caller': '', 'notify': lambda s: None}

    def make_claude_member(self):
        name = self.fresh_name()
        out = self.say_cmd(['member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', '测', '--objective', '测'])
        self.assertIn('"ok": true', out, out)
        return name

    def test_explicit_model_counts_for_agy_without_configured_default(self):
        """tasks.agents.agy 只写了 bin 没写 model：这次显式给的模型参与可用性判断，不能按“装了但用不了”拒。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy')}})
        self.fake_bwrap()
        name = self.make_claude_member()
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='agy', model='gemini-4-neon-high'), self.owner_ctx())
        self.assertTrue(ok, msg)
        self.assertEqual((self.member_row(name).get('agent'), self.member_row(name).get('model')), ('agy', 'gemini-4-neon-high'))
        self.assertGreaterEqual(self.n_list('agy'), 1, '没有清单缓存时，为核对这次给的模型补一次清单探测')
        r = self.t.agents.resolve_launch_model(self.t._me(), 'agy', 'gemini-4-neon-high', '', False)
        self.assertEqual((r['ok'], r['model']), (True, 'gemini-4-neon-high'), r)
        ch = self.t.agents.resolve_choice(self.t._me(), 'agy', models={'agy': 'gemini-4-neon-high'})
        self.assertEqual((ch.get('ok'), ch.get('agent'), ch.get('model')), (True, 'agy', 'gemini-4-neon-high'), ch)
        other = self.make_claude_member()
        out = self.say_cmd(['member', '--do', 'set', '--name', other, '--agent', 'agy', '--model', 'gemini-4-neon-high'])
        self.assertNotIn('装了但用不了', out, out)
        self.assertIn('模型由主人定', out, '不是主人本人这条链时，可用性过后仍按模型归属闸门拒绝：' + out)
        self.say_cmd(*OB.plan())
        out = self.say_cmd(*OB.dispatch(self.e.repo, extra=('--member', name)))
        self.assertIn('"ok": true', out, out)
        made = [t for t in self.t.all_tasks() if t.get('member') == name and not t.get('chat')]
        self.assertTrue(made, out)
        self.assertEqual((made[-1].get('agent'), made[-1].get('model')), ('agy', 'gemini-4-neon-high'), made[-1])

    def test_missing_agy_model_says_model_must_be_chosen_not_unusable(self):
        """同上没有默认模型、这次也没给：说清要先指定模型和怎么指定，不说“装了但用不了”。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy')}})
        self.fake_bwrap()
        name = self.make_claude_member()
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='agy'), self.owner_ctx())
        self.assertFalse(ok)
        self.assertIn('要先指定模型', msg, msg); self.assertIn('/agents default agy', msg, msg); self.assertIn('--model', msg, msg)
        self.assertNotIn('装了但用不了', msg, msg)
        out = self.cmd('/model 主控 agy')
        self.assertIn('要先指定模型', out, out); self.assertIn('/agents default agy', out, out); self.assertNotIn('装了但用不了', out, out)

    def test_model_ctrl_accepts_explicit_listed_agy_model_without_configured_default(self):
        """/model 主控 agy <模型>：模型在清单里、程序可用就收下，运行时的显式模型不因没配默认而按不可用拒。"""
        self.set_agents({'agy': {'bin': str(self.fdir / 'agy')}})
        self.fake_bwrap()
        out = self.cmd('/model 主控 agy gemini-4-neon-high')
        self.assertNotIn('装了但用不了', out, out)
        self.assertIn('换成', out, out)
        rt = self.t.runtime('ctrl')
        self.assertEqual((rt.get('agent'), rt.get('model')), ('agy', 'gemini-4-neon-high'), rt)
        again = self.cmd('/model 主控 agy')
        self.assertNotIn('要先指定模型', again, again)
        self.assertIn('gemini-4-neon-high', again, '主控运行时已经显式带着模型，再看这家不能再按没选模型拒：' + again)
        said = []
        self.b.owner_say = lambda text: said.append(text) or True
        self.b.startup_check()
        self.assertNotIn('要先指定模型', '\n'.join(said), said)

    def test_agent_commands_cannot_change_model_owner_private_can_pick_listed(self):
        """智能体经命令记录写别的模型一律拒绝；写等于当前合法模型的值才接受。主人本人私聊这条链可以给成员单独定清单里的模型。"""
        self.cmd('/agents default agy gemini-4-neon-high')
        name = self.make_claude_member()
        out = self.say_cmd(['member', '--do', 'set', '--name', name, '--agent', 'agy', '--model', 'evil-paid-9'])
        self.assertIn('模型由主人定', out, out)
        self.assertEqual((self.member_row(name).get('agent'), self.member_row(name).get('model')), ('claude', ''))
        out = self.say_cmd(['member', '--do', 'set', '--name', name, '--agent', 'agy', '--model', 'gemini-4-neon-high'])
        self.assertIn('"ok": true', out, out)
        self.assertEqual(self.member_row(name).get('model'), 'gemini-4-neon-high')
        self.assertFalse(self.member_row(name).get('model_owner'))
        out = self.say_cmd(['member', '--do', 'set', '--name', name, '--agent', 'agy', '--model', 'gemini-4-neon-low'])
        self.assertIn('模型由主人定', out, out)
        self.assertEqual(self.member_row(name).get('model'), 'gemini-4-neon-high')
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='agy', model='gemini-4-neon-low'), self.owner_ctx())
        self.assertTrue(ok, 'agy 走订阅额度、不按模型计费：主控代办能定清单里的模型；' + msg)
        self.assertEqual(self.member_row(name).get('model'), 'gemini-4-neon-low')
        self.assertFalse(self.member_row(name).get('model_owner'))
        r = self.t.agents.resolve_launch_model(self.t._me(), 'agy', 'gemini-4-neon-low', '', False)
        self.assertEqual((r['ok'], r['model'], r['ignored']), (True, 'gemini-4-neon-low', ''), r)
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='agy', model='evil-paid-9'), self.owner_ctx())
        self.assertFalse(ok, '订阅制也必须在清单里')
        self.assertIn('不在 Antigravity 的当前合法模型里', msg)
        out = self.cmd('/agents models agy')
        self.assertIn('走订阅额度，用量看 /usage', out, out)
        self.assertNotIn('价格未知', out, out)
        self.assertNotIn('付费', out, out)

    def test_owner_proxy_may_pick_free_but_not_paid_owner_slash_can_pick_paid(self):
        """主控在主人私聊里代办：免费模型可以；付费和价格未知一律拒绝并指路。主人亲手 /model 成员名 才能定付费。"""
        self.cmd('/agents default devin swe-2-1-max')
        name = self.make_claude_member()
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='devin', model='swe-2-high'), self.owner_ctx())
        self.assertTrue(ok, msg)
        self.assertEqual((self.member_row(name).get('model'), bool(self.member_row(name).get('model_owner'))), ('swe-2-high', False))
        r = self.t.agents.resolve_launch_model(self.t._me(), 'devin', 'swe-2-high', '', False)
        self.assertEqual((r['ok'], r['model']), (True, 'swe-2-high'), r)
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='devin', model='swe-2-1-max-lightning'), self.owner_ctx())
        self.assertFalse(ok)
        self.assertIn('付费模型请你本人发 /agents default devin swe-2-1-max-lightning，或 /model <成员名> swe-2-1-max-lightning', msg)
        self.assertEqual(self.member_row(name).get('model'), 'swe-2-high')
        out = self.cmd(f'/model {name} devin swe-2-1-max-lightning high', chat_type='group')
        self.assertIn('私聊', out); self.assertNotEqual(self.member_row(name).get('model'), 'swe-2-1-max-lightning')
        out = self.cmd(f'/model {name} devin swe-2-1-max-lightning high')
        self.assertIn('定下了', out, out)
        self.assertEqual((self.member_row(name).get('agent'), self.member_row(name).get('model'), self.member_row(name).get('effort'), self.member_row(name).get('model_owner')),
                         ('devin', 'swe-2-1-max-lightning', 'high', True))
        r = self.t.agents.resolve_launch_model(self.t._me(), 'devin', 'swe-2-1-max-lightning', 'high', bool(self.member_row(name).get('model_owner')))
        self.assertEqual((r['ok'], r['model']), (True, 'swe-2-1-max-lightning'), r)
        out = self.cmd(f'/model {name} devin not-in-list')
        self.assertIn('不在 Devin 的当前合法模型里', out)

    def test_non_discover_agents_use_configured_models_and_reject_stored_strays(self):
        """zcode/pi 也走同一道收口：合法模型是实例配置里写得出来的；档案里的 evil-paid-9 不采用，回落配置模型，/status 提醒一次。"""
        self.set_agents({'zcode': {'cmd': ['/bin/echo'], 'model': 'glm-good', 'models': ['glm-good', 'glm-alt']},
                         'pi': {'bin': '/bin/echo', 'model': 'cheap/model-id',
                                'providers': {'cheap': {'models': [{'id': 'model-id', 'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}},
                                                                    {'id': 'other', 'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}}]}}}})
        r = self.t.agents.resolve_launch_model(self.t._me(), 'zcode', 'evil-paid-9', '', False)
        self.assertEqual((r['ok'], r['model'], r['ignored']), (True, 'glm-good', 'evil-paid-9'), r)
        r = self.t.agents.resolve_launch_model(self.t._me(), 'zcode', 'glm-alt', '', False)
        self.assertEqual((r['ok'], r['model'], r['ignored']), (True, 'glm-alt', ''), r)
        r = self.t.agents.resolve_launch_model(self.t._me(), 'pi', 'cheap/other', '', False)
        self.assertEqual((r['ok'], r['model'], r['ignored']), (True, 'cheap/other', ''), r)
        r = self.t.agents.resolve_launch_model(self.t._me(), 'pi', 'evil-paid-9', '', False)
        self.assertEqual((r['ok'], r['model'], r['ignored']), (True, 'cheap/model-id', 'evil-paid-9'), r)
        name = self.make_claude_member()
        self.write_member_row(name, agent='zcode', model='evil-paid-9', model_owner=False)
        first = self.cmd('/status')
        self.assertIn('evil-paid-9', first, first); self.assertIn('开工不会采用', first, first)
        self.assertNotIn('evil-paid-9', self.cmd('/status'))

    def test_disappeared_or_forged_default_is_not_used(self):
        """每次开工复核主人定的模型还在当前清单；清单里消失、或 state 里伪造的 default 都让这家回到没选模型。"""
        self.cmd('/agents default agy gemini-4-neon-high')
        (self.fdir / 'agy.models').write_text('gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)\n')
        self.cmd('/agents refresh')
        out = self.cmd('/model 主控 agy')
        self.assertIn('不在当前清单', out, out)
        self.assertIn('/agents default agy', out, out)
        self.assertIn('先不换', out, out)
        p = self.e.inst / 'state' / 'agents-models.json'
        d = json.loads(p.read_text(encoding='utf-8'))
        d['defaults']['agy'] = {'model': 'forged-shell-paid', 'effort': 'max', 'ts': 1}
        p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        out = self.cmd('/model 主控 agy')
        self.assertIn('不在当前清单', out, out)
        self.assertIn('/agents default agy', out, out)
        self.assertIn('先不换', out, out)

    def test_legacy_member_model_falls_back_and_status_warns_once(self):
        """存量成员档案里不合法的 model 不用于开工，回落到这家的合法模型；/status 提醒主人一次。"""
        self.cmd('/agents default agy gemini-4-neon-high')
        name = self.make_claude_member()
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='agy', model='gemini-4-neon-high'), self.owner_ctx())
        self.assertTrue(ok, msg)
        self.write_member_row(name, model='evil-legacy', model_owner=False)
        r = self.t.agents.resolve_launch_model(self.t._me(), 'agy', 'evil-legacy', '', False)
        self.assertTrue(r['ok'], r)
        self.assertEqual((r['model'], r['ignored']), ('gemini-4-neon-high', 'evil-legacy'))
        first = self.cmd('/status')
        self.assertIn('evil-legacy', first, first)
        self.assertIn('开工不会采用', first, first)
        second = self.cmd('/status')
        self.assertNotIn('evil-legacy', second, second)

    def test_disabled_after_member_exists_blocks_fire_and_queued_task(self):
        """主人关掉 agy 后：旧成员的触发器不开工；已经排队的任务起程序前也失败交回，不跑旧配置。"""
        self.cmd('/agents default agy gemini-4-neon-high')
        name = self.make_claude_member()
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='set', name=name, agent='agy', model='gemini-4-neon-high'), self.owner_ctx())
        self.assertTrue(ok, msg)
        m = self.t.members.get(self.t._me(), name)
        t = self.t.members.fire(self.t._me(), m, '排队活', '做一点事', {'channel': 'feishu'})
        self.assertTrue(t, '开着时先排出一个任务')
        self.set_agents({'agy': False})
        self.assertFalse(self.t.members.fire(self.t._me(), m, '触发活', '做一点事', {'channel': 'feishu'}))
        self.assertIn('关', self.t.members.agent_block(self.t._me(), m))
        self.t.update(t['id'], status='running')   # launch() 先把排队的任务转成 running，后台单元入口再复核
        self.t._run(t['id'])
        t2 = self.t.load(t['id'])
        self.assertEqual(t2['status'], 'failed', self.t.events(t['id']))
        self.assertIn('关', '\n'.join(e.get('text', '') for e in self.t.events(t['id'])))

    def test_member_path_uses_stale_cache_without_reprobing(self):
        """成员路径只读缓存：清单超过 24 小时也照用，不触发列模型命令。"""
        self.cmd('/agents models agy')
        before = self.n_list('agy')
        p = self.e.inst / 'state' / 'agents-models.json'
        d = json.loads(p.read_text(encoding='utf-8'))
        d['agents']['agy']['checked'] -= 25 * 3600
        p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        out = self.member_set('agy')
        self.assertIn('/agents default agy', out, out)
        self.assertIn('gemini-4-neon-high', out, '过期缓存仍拿来列可选模型：' + out)
        self.assertEqual(self.n_list('agy'), before, '成员路径不能重查')
        info = self.t.agents.profile(self.t._me(), 'agy', probe=False)
        self.assertTrue(info['catalog_stale'])
        self.assertIn('清单超过 24 小时', '\n'.join(self.t.members.agent_warnings(self.t._me())))

    def test_bad_config_shape_is_config_error_everywhere(self):
        """tasks.agents.agy 写成 true、字符串、数字或列表：这家按配置写错处理，不可用，/agents models 和 /status 都说明。"""
        for bad in (True, 'off', 3, []):
            self.set_agents({'agy': bad})
            info = self.t.agents.profile(self.t._me(), 'agy', probe=False)
            self.assertEqual((info['status'], info['usable']), ('config_error', False), repr(bad))
            self.assertIn('tasks.agents.agy', info['why'])
        out = self.cmd('/agents models agy')
        self.assertIn('tasks.agents.agy', out, out)
        self.assertIn('写错', out, out)
        st = self.cmd('/status')
        self.assertIn('tasks.agents.agy', st, st)
        self.assertIn('写错', st, st)
        self.assertEqual(self.n_list('agy'), 0, '配置形状错不探测')

    def test_model_output_is_sanitized(self):
        """外部程序的模型标识只收白名单字符，坏行丢弃并计数；显示名进 IM 前去掉 at、markdown 链接和反引号。"""
        (self.fdir / 'agy.models').write_text(
            'ok-1\t**<at user_id="ou_x">[点这里](https://evil.example)</at>**`x`\n'
            'evil;rm\tbad id\n'
            '<at user_id="all">\tbad id\n'
            'ok-2\tplain\n', encoding='utf-8')
        out = self.cmd('/agents models agy')
        self.assertIn('ok-1', out, out)
        self.assertIn('ok-2', out, out)
        self.assertNotIn('evil;rm', out, out)
        self.assertNotIn('<at', out, out)
        self.assertNotIn('](', out, out)
        self.assertNotIn('`', out, out)
        self.assertNotIn('**', out, out)
        self.assertIn('丢弃', out, out)

    def test_probe_timeout_kills_process_group(self):
        """列模型子进程超时时杀整个进程组：它留下的孙子进程不能继续写文件。"""
        bin_d = Path(tempfile.mkdtemp(prefix='yb-probe-kill-')); self.addCleanup(lambda: shutil.rmtree(bin_d, ignore_errors=True))
        sentinel = bin_d / 'grandchild-wrote'
        prog = bin_d / 'agy'
        prog.write_text(f'#!/bin/sh\n/bin/sh -c "sleep 0.7; echo alive > {sentinel}" &\nsleep 5\n', encoding='utf-8')
        prog.chmod(0o755)
        old_timeout = self.t.agents.PROBE_TIMEOUT
        self.t.agents.PROBE_TIMEOUT = 0.2
        try:
            rc, out, tail = self.t.agents._cli([str(prog), 'models'], timeout=0.2)
        finally:
            self.t.agents.PROBE_TIMEOUT = old_timeout
        self.assertNotEqual(rc, 0)
        self.assertIn('没回话', tail)
        time.sleep(1.0)
        self.assertFalse(sentinel.exists(), '孙子进程超时后还活了')

    def test_catalog_absolute_program_is_used_after_path_changes(self):
        """PATH 发现只认绝对项；清单记下绝对真实程序路径，之后 PATH 改了仍按清单里的路径起。"""
        self.assertEqual(self.t.agents._which_secure('agy'), str(self.fdir / 'agy'))
        old_path = os.environ['PATH']
        try:
            cwd = Path(tempfile.mkdtemp(prefix='yb-path-policy-')); self.addCleanup(lambda: shutil.rmtree(cwd, ignore_errors=True))
            (cwd / 'agy').write_text('#!/bin/sh\nexit 0\n', encoding='utf-8'); (cwd / 'agy').chmod(0o755)
            old_cwd = os.getcwd(); os.chdir(cwd)
            try:
                os.environ['PATH'] = '.:/usr/bin:/bin'
                self.assertEqual(self.t.agents._which_secure('agy'), '')
                os.environ['PATH'] = ':/usr/bin:/bin'   # 空项就是工作目录，跟点号一样不看
                self.assertEqual(self.t.agents._which_secure('agy'), '')
                os.mkdir('bin'); os.rename('agy', 'bin/agy')
                os.environ['PATH'] = 'bin:/usr/bin:/bin'
                self.assertEqual(self.t.agents._which_secure('agy'), '')
            finally:
                os.chdir(old_cwd); os.environ['PATH'] = old_path
        finally:
            os.environ['PATH'] = old_path
        self.cmd('/agents models agy')
        want = str(self.fdir / 'agy')
        os.environ['PATH'] = '/usr/bin:/bin'
        try:
            info = self.t.agents.profile(self.t._me(), 'agy', probe=False)
            self.assertEqual(info['program'], want)
            self.assertTrue(info['installed'])
        finally:
            os.environ['PATH'] = old_path

    def test_pi_program_lookup_ignores_relative_path_entries(self):
        """Pi 的 cli 和 node 跟 agy、Devin 的 bin() 同一规矩：PATH 里的空项、点号和相对项不看（空项就是工作目录），工作目录里的假 pi、假 node
        不当真；绝对项照常认。"""
        old_path = os.environ['PATH']
        cwd = Path(tempfile.mkdtemp(prefix='yb-pi-path-')).resolve(); self.addCleanup(lambda: shutil.rmtree(cwd, ignore_errors=True))
        (cwd / 'bin').mkdir()
        for p in (cwd / 'pi', cwd / 'node', cwd / 'bin' / 'pi', cwd / 'bin' / 'node'):
            p.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8'); p.chmod(0o755)
        old_cwd = os.getcwd(); os.chdir(cwd)
        try:
            for path in ('.:/usr/bin:/bin', ':/usr/bin:/bin', 'bin:/usr/bin:/bin', '/usr/bin:/bin:.', '/usr/bin:/bin:'):   # 开头的空项、结尾的空项
                os.environ['PATH'] = path
                ag = self.t.agents.Pi({'model': 'm', 'providers': {}})
                self.assertFalse(ag.cli().startswith(str(cwd) + os.sep), (path, ag.cli()))
                self.assertFalse(ag.node().startswith(str(cwd) + os.sep), (path, ag.node()))
            os.environ['PATH'] = f'{cwd}/bin:/usr/bin:/bin'
            ag = self.t.agents.Pi({'model': 'm', 'providers': {}})
            self.assertEqual((ag.cli(), ag.node()), (str(cwd / 'bin' / 'pi'), str(cwd / 'bin' / 'node')), '绝对项里的程序照常认')
        finally:
            os.chdir(old_cwd); os.environ['PATH'] = old_path

    def test_review_member_devin_uses_owner_default_when_present(self):
        """评审成员自动建 Devin：主人定了 Devin 模型就用主人定的；没定保持原来的免费档。"""
        self.assertEqual(self.t.members._review_model(self.t._me(), 'devin', '评审'), 'swe-2-1-max')
        self.cmd('/agents default devin swe-2-1-max-lightning')
        self.assertEqual(self.t.members._review_model(self.t._me(), 'devin', '评审'), 'swe-2-1-max-lightning')


class ProbeRobustTest(DiscoverBase):
    def test_timeout_counts_as_unusable(self):
        """列模型超时：算用不了，说明里写清是超时。"""
        (self.dir / 'slow').write_text('x')
        old = self.t.agents.PROBE_TIMEOUT; self.t.agents.PROBE_TIMEOUT = 1
        self.addCleanup(lambda: setattr(self.t.agents, 'PROBE_TIMEOUT', old))
        t0 = time.time()
        info = self.profile('agy')
        self.assertLess(time.time() - t0, 20)
        self.assertEqual((info['status'], info['usable']), ('unusable', False))
        self.assertIn('没回话', info['why'], info['why'])

    def test_huge_output_does_not_crash(self):
        """900 行大清单：不崩，完整解析；回话里行数有限。"""
        (self.dir / 'huge').write_text('x')
        info = self.profile('devin')
        self.assertEqual(len(info['models']), 900, '900 行完整输出不该被 4MB 上限截掉')
        text = self.t.agents.models_text(self.t.T['agents'], 'devin')
        self.assertLess(len(text), 20000, '回给 IM 的清单不能跟着爆')

    def test_truncated_output_drops_the_last_half_line_and_marks_truncated(self):
        """超过读取上限：最后半行整条不解析，结果里标 truncated。"""
        (self.dir / 'huge').write_text('x')
        old = self.t.agents.CLI_CAP; self.t.agents.CLI_CAP = 5037   # 64 条整行 + 半条第 65 行（切面在方括号前，半行本身形状仍像一条模型行）
        self.addCleanup(lambda: setattr(self.t.agents, 'CLI_CAP', old))
        info = self.profile('devin')
        self.assertTrue(info['catalog'].get('truncated'), info['catalog'])
        self.assertEqual(len(info['models']), 64, [m['id'] for m in info['models'][-3:]])
        self.assertTrue(all(m['id'].startswith('paid-') and len(m['id']) == 9 for m in info['models']))
        self.assertIn('truncated', self.t.agents.models_text(self.t.T['agents'], 'devin'))

    def test_unclosed_bracket_unknown_price_and_sidekick_mixed_price(self):
        """方括号没闭合的整行丢弃计入 dropped；无 Free 也无 $ 标价格未知；同行 $ + Sidekick: Free 算付费。"""
        rows, dropped = self.t.agents._parse_devin_models(
            '  broken-1                             Broken  [100K context\n'
            '  unknown-1                            Unknown  [100K context]\n'
            '  mixed-1                              Mixed  [100K context, $5 / 1M Input · Sidekick: Free]\n')
        self.assertEqual(dropped, 1)
        by = {m['id']: m for m in rows}
        self.assertNotIn('broken-1', by)
        self.assertEqual((by['unknown-1']['free'], by['unknown-1']['paid']), (False, False))
        self.assertEqual((by['mixed-1']['free'], by['mixed-1']['paid']), (True, True))
        self.assertFalse(self.t.agents.price_free(by['mixed-1']))
        text = '\n'.join(self.t.agents.model_rows_text(rows)[0])
        self.assertIn('unknown-1', text); self.assertIn('价格未知', text)
        mixed = next(l for l in text.splitlines() if 'mixed-1' in l)
        self.assertIn('付费', mixed); self.assertNotIn('价格未知', mixed)

    def test_control_chars_and_long_lines_are_cleaned(self):
        """输出里有控制字符和超长行：回给 IM 前去控制字符、截断长行。"""
        (self.dir / 'agy.fail').write_text('\x1b[31merror\x1b[0m boom-ctl\n' + 'x' * 500 + '\n')
        info = self.profile('agy')
        self.assertIn('boom-ctl', info['why'])
        self.assertNotIn('\x1b', info['why'])
        self.assertTrue(all(len(l) < 320 for l in info['why'].splitlines()), info['why'][:400])
        text = self.t.agents.models_text(self.t.T['agents'], 'agy')
        self.assertNotIn('\x1b', text)

    def test_concurrent_refresh_keeps_file_intact(self):
        """两个请求同时触发重查：文件不写坏（原子写），仍是好 JSON。"""
        errors = []
        def hit():
            try: self.profile('agy', refresh=True); self.profile('devin', refresh=True)
            except Exception as e: errors.append(e)
        ths = [threading.Thread(target=hit) for _ in range(4)]
        for t in ths: t.start()
        for t in ths: t.join()
        self.assertEqual(errors, [])
        d = json.loads(self.catpath().read_text(encoding='utf-8'))
        self.assertIsInstance(d['agents'], dict)
        leftovers = [x for x in (self.e.inst / 'state').iterdir() if x.name.startswith('agents-models.json') and x.name != 'agents-models.json']
        self.assertEqual(leftovers, [], '临时文件不该留下')


class NoClaudeDefaultTest(unittest.TestCase):
    """没装 Claude：缺省智能体跑任务、沿 default_for 交接、独立验收明确“未做”。PATH 只用夹具临时目录和系统底座。"""
    def setUp(self):
        self.e = Inst(self); self.t = self.e.t
        (self.e.bin / 'claude').unlink(missing_ok=True)
        self.assertIsNone(shutil.which('claude'), '没装 Claude 的场景里绝不能混进本机真的 claude')
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.e.home)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (self.e.home / '.claude').mkdir(exist_ok=True); (self.e.home / '.claude' / '.credentials.json').write_text('SECRET')
        (self.e.home / '.claude.json').write_text('{}')
        os.environ['FCB_CHECK'] = f"{self.e.home}/.claude/.credentials.json:{self.e.home}/.claude.json:{self.e.work}/secret/x"
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_CHECK', 'FCB_MODE', 'FCB_AGY_MODE', 'FCB_DEVIN_MODE', 'FCB_AGY_REC', 'FCB_DEVIN_REC')])

    def fake(self, name):
        src = {'agy': FAKE_AGY.replace("FCB_MODE', 'ok'", "FCB_AGY_MODE', 'ok'"),
               'devin': FAKE_DEVIN.replace("FCB_MODE', 'ok'", "FCB_DEVIN_MODE', 'ok'")}[name]
        if name == 'agy':
            src = src.replace("if mode == 'crash': sys.exit(1)", "if mode == 'crash': sys.exit(1)\nif mode == 'timeout':\n    import time; time.sleep(30)")
        x = self.e.bin / name; x.write_text(f'#!{sys.executable}\n' + src); x.chmod(0o755)
        self.assertEqual(os.path.realpath(shutil.which(name)), os.path.realpath(x), f'{name} 必须是夹具里的假程序')
        return x

    def conf(self, *names):
        conf = {}
        for n in names:
            x = self.fake(n)
            model = AGY_MODEL if n == 'agy' else DEVIN_MODEL
            conf[n] = {'bin': str(x), 'model': model, 'repos': [str(self.e.repo)], 'trial': 2, 'max_min': 5}
            os.environ['FCB_%s_REC' % n.upper()] = str(self.e.base / (n + '-calls.jsonl'))
        self.t.T['agents'] = conf

    def go(self, **kw):
        x = self.e.task(verify='test -f ok.txt', role='开发', **kw)
        stop = threading.Event()
        def drain():
            while not stop.wait(0.2):
                if self.t.load(x['id']).get('scope'): self.t.outbox_drain(x['id'])
        th = threading.Thread(target=drain, daemon=True); th.start()
        try: self.t.run(x['id'])
        finally: stop.set(); th.join()
        return self.t.load(x['id'])

    def test_unspecified_task_runs_on_default_agy_without_claude(self):
        self.conf('agy')
        os.environ['FCB_AGY_MODE'] = 'ok'
        t = self.go()
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'agy', 'pass'), self.t.events(t['id']))
        self.assertEqual(t['tried_agents'], ['agy'])
        self.assertIn('Antigravity', self.t.model_label(t), '任务详情用的实际智能体')

    def test_unspecified_task_runs_on_default_devin_without_claude(self):
        self.conf('devin')
        os.environ['FCB_DEVIN_MODE'] = 'ok'
        t = self.go()
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'devin', 'pass'), self.t.events(t['id']))
        self.assertEqual(t['tried_agents'], ['devin'])
        self.assertIn('Devin', self.t.model_label(t), '任务详情用的实际智能体')

    def test_no_agent_at_all_blocks_cleanly_without_file_errors(self):
        self.t.T['agents'] = {}
        t = self.go()
        text = '\n'.join(e['text'] for e in self.t.events(t['id']))
        self.assertEqual(t['status'], 'failed')
        self.assertIn('BLOCKED', text); self.assertIn('没有满足 task_run 的缺省智能体', text)
        for bad in ('FileNotFoundError', 'Errno', 'Traceback', 'No such file'):
            self.assertNotIn(bad, text)

    def test_failed_agy_hands_over_to_devin_by_default_order_and_records_tried(self):
        self.conf('agy', 'devin')
        os.environ['FCB_AGY_MODE'] = 'bad'; os.environ['FCB_DEVIN_MODE'] = 'ok'
        t = self.go()
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'devin', 'switched'), self.t.events(t['id']))
        self.assertEqual(t['tried_agents'], ['agy', 'devin'])
        text = '\n'.join(e['text'] for e in self.t.events(t['id']))
        self.assertIn('从 Antigravity 换 Devin 接手', text); self.assertIn('验证 1 次没过', text)
        self.assertNotIn('FileNotFoundError', text)

    def test_last_agent_failure_with_no_successor_is_blocked_and_lists_tried(self):
        self.conf('agy')
        os.environ['FCB_AGY_MODE'] = 'bad'
        t = self.go()
        text = '\n'.join(e['text'] for e in self.t.events(t['id']))
        self.assertEqual(t['status'], 'failed')
        self.assertIn('没有可以接手的智能体', text); self.assertIn('已试过：agy', text)
        for bad in ('FileNotFoundError', 'Errno', 'Traceback', 'No such file'):
            self.assertNotIn(bad, text)

    def test_timed_out_agy_hands_over_to_devin_by_the_same_chain(self):
        self.conf('agy', 'devin')
        for c in self.t.T['agents'].values(): c['max_min'] = 0.01
        old = self.t.gate.HARD_MIN
        self.t.gate.HARD_MIN = 0.005   # 测试不等生产兜底的上限；watch_turn 的等待本身以 5 秒为一拍
        self.addCleanup(lambda: setattr(self.t.gate, 'HARD_MIN', old))
        os.environ['FCB_AGY_MODE'] = 'timeout'; os.environ['FCB_DEVIN_MODE'] = 'ok'
        t = self.go()
        self.assertEqual((t['status'], t['agent']), ('done', 'devin'), self.t.events(t['id']))
        self.assertEqual(t['tried_agents'], ['agy', 'devin'])
        text = '\n'.join(e['text'] for e in self.t.events(t['id']))
        self.assertIn('超时', text); self.assertIn('从 Antigravity 换 Devin 接手', text)

    def test_member_perm_scope_reads_the_record_marker_not_the_path(self):
        """带不带权限范围只认任务记录上的 box_scope：#160 起成员的范围快照也放在任务目录的 scope.json 里，按路径分不出来
        （按路径认会把成员已批的范围当成沙箱范围放过，交接就不重新冻结了）。"""
        self.conf('agy')
        x = self.e.task(member='Ann', thing='L', verify='true', role='开发')
        auto = os.path.join(self.t.tdir(x['id']), 'scope.json')
        self.assertFalse(self.t.member_perm_scope(dict(x)), '没有范围：不算')
        self.assertFalse(self.t.member_perm_scope(dict(x, scope=auto, scope_kind='task', box_scope=True)), '只为搭沙箱写的空范围：不算，可以换人接手')
        self.assertTrue(self.t.member_perm_scope(dict(x, scope=auto, scope_kind='member')), '成员的范围快照就在同一个路径上：算')
        self.assertTrue(self.t.member_perm_scope(dict(x, scope=auto)), '升级前建的旧任务没有标记：按带权限算')
        plain = self.e.task(thing='普通', verify='true', role='开发')
        self.assertFalse(self.t.member_perm_scope(dict(plain, scope=auto)), '不是成员的、也没有所属成员的：不算（照旧换人）')

    def test_scoped_member_task_crosses_agents_and_keeps_its_scope(self):
        """带范围的成员（P1b MR5：权限跟成员走）：档案里点名的（agent_req）那家不可用，派活照旧按点名不可用拒绝、不悄悄换别家；
        带权限范围的任务换得了家（按失败交回后的换人、交接、/model），交接时按成员重新冻结同一份范围，旧文案不再出现。"""
        self.conf('agy', 'devin')
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        for name, extra in (('Kay', {}), ('Aya', {'agent': 'agy'})):
            ok, msg = self.t.members.command(self.t._me(), 'member', dict({'do': 'add', 'name': name, 'repo': str(self.e.repo), 'intro': '测试成员', 'objective': '把活做好', 'tools': 'Read'}, **extra), ctx)
            self.assertTrue(ok, msg)
        claude_mem, agy_mem = (self.t.members.get(self.t._me(), n) for n in ('Kay', 'Aya'))
        M = self.t.members
        self.assertEqual((M.bound_agent_req(self.t._me(), claude_mem), M.bound_agent_req(self.t._me(), agy_mem)), ('', 'agy'), '只有建成员时写下的 agent_req 才算点名：带范围本身不再把成员钉在它现在这家（P1b MR5）')
        self.assertEqual(M.bound_agent_req(self.t._me(), dict(claude_mem, agent_req='claude', perms={'read': []})), 'claude', '真点名的照算')
        d = {'title': 't', 'repo': str(self.e.repo), 'brief': 'b', 'verify': 'true', 'member': 'Kay', 'agent_req': 'claude'}
        self.assertEqual(self.t.agents.pick(self.t._me(), dict(d), {'auto_model': True, 'model': 'sonnet', 'effort': 'medium'}, True, ''), ({}, ''), '派活块点名了它那一家：派活不沿缺省链改派')
        k = self.e.task(member='Kay', thing='L', verify='true', role='开发')   # 没点名的带范围成员：这家没装就照缺省链换别家做，范围跟着成员走
        self.assertIn(k.get('agent') or 'claude', ('agy', 'devin'))
        self.assertEqual((k.get('scope_kind'), k.get('box_scope')), ('member', None))
        self.assertEqual(M.effective(self.t._me(), claude_mem)['read'], json.loads(Path(k['scope']).read_text())['read'])
        x = self.e.task(member='Aya', agent='agy', agent_first='agy', model=AGY_MODEL, thing='L', verify='true', role='开发', status='failed')
        self.assertEqual((x.get('scope_kind'), x.get('box_scope')), ('member', None))
        self.assertTrue(self.t.swap_plan(x, True)[0], '按失败交回：带权限的也换人接手')
        before = json.loads(Path(x['scope']).read_text())
        self.t.hand_over(x['id'], '模型请求超了', '', '')
        y = self.t.load(x['id'])
        self.assertNotEqual(y['agent'], 'agy'); self.assertTrue(y['scope']); self.assertNotEqual(y['scope'], x['scope'])
        after = json.loads(Path(y['scope']).read_text())
        self.assertNotEqual(after['freeze_id'], before['freeze_id'])
        self.assertEqual((after['profile'], after['caps'], after['read'], after['mcp']), (before['profile'], before['caps'], before['read'], before['mcp']))
        z = self.e.task(member='Aya', agent='agy', agent_first='agy', model=AGY_MODEL, thing='L2', verify='true', role='开发', status='failed')
        out = self.t.retier(z['id'], '主人', '主人用 /model 换的', agent='devin')
        self.assertEqual(out, '', out)
        self.assertEqual(self.t.load(z['id']).get('agent'), 'devin')
        for text in (out, str(self.t.load(z['id']).get('switch_refusal') or '')):
            for w in ('重新走权限批准', '不跨智能体', 'PERM_AGENT_BOUND'): self.assertNotIn(w, text)

    def test_acceptance_is_explicitly_not_done_without_structured_output(self):
        """没有 structured_output 的一家（devin）：独立验收明确“未做”，不算通过也不算验收失败。agy 走 stream-json 有了这个能力，不再代表这一类。"""
        self.conf('devin')
        os.environ['FCB_DEVIN_MODE'] = 'ok'
        t = self.go(accept=True)
        self.assertEqual(t['status'], 'done', self.t.events(t['id']))
        self.assertEqual(t['accept_state'], 'not_done')
        self.assertFalse(t.get('accept_failed'), '未做不是验收失败')
        self.assertFalse(t.get('accept_files'), '未做不是验收通过，也没有任何验收测试可当作通过条件')
        text = self.t.events(t['id'])[-1]['text']
        self.assertIn('独立验收未做', text); self.assertIn('structured_output', text)

    # ---------- 独立验收的判断是把不可信材料交给模型看的一次性调用：和复盘一样要 no_tools，别家只走零工具单轮 ----------
    # 假 agy 的最终事件照 2026-12-17 本机实测的 agy 1.5.32：命令行给了 --json-schema，result.structured_output 是按 schema 出的对象，json_schema 原样带回
    ZERO_JUDGE = r'''
import json, os, sys
a = sys.argv[1:]
open(os.environ['FCB_AGY_REC'], 'a').write(json.dumps({'argv': a, 'cwd': os.getcwd(), 'zero': os.environ.get('YB_ZERO_TOOLS'), 'owner': os.environ.get('FCB_OWNER'),
    'private': os.environ.get('FCB_PRIVATE'), 'hook_log': os.environ.get('YB_HOOK_LOG'), 'schema': a[a.index('--json-schema') + 1] if '--json-schema' in a else None,
    'schema_env': os.environ.get('YB_AGY_SCHEMA')}) + '\n')
sys.stdin.readline()
e = lambda **kw: print(json.dumps(kw), flush=True)
e(event='init', conversation_id='judge', init={'model': os.environ['YB_AGY_MODEL']})
out, schema = {'summary': '测了登录', 'command': 'true'}, (a[a.index('--json-schema') + 1] if '--json-schema' in a else None)
res = {'conversation_id': 'judge', 'status': 'SUCCESS', 'response': json.dumps(out, ensure_ascii=False), 'usage': {}}
if schema: res.update(structured_output=out, json_schema=json.loads(schema))   # 不带 --json-schema 的轮（复盘）没有这个键
e(event='result', result=res)
'''
    PROSE_JUDGE = r'''
import json, os, sys
a = sys.argv[1:]
open(os.environ['FCB_AGY_REC'], 'a').write(json.dumps({'argv': a, 'cwd': os.getcwd(), 'schema': a[a.index('--json-schema') + 1] if '--json-schema' in a else None}) + '\n')
sys.stdin.readline()
e = lambda **kw: print(json.dumps(kw), flush=True)
e(event='init', conversation_id='judge', init={'model': os.environ['YB_AGY_MODEL']})
e(event='result', result={'conversation_id': 'judge', 'status': 'SUCCESS', 'response': '先说两句：' + json.dumps({'summary': '测了登录', 'command': 'true', 'speak': True}, ensure_ascii=False), 'usage': {}})
'''   # 老版本 agy：不认 --json-schema 给的约束，最终事件里只有一段话（哪怕是像 JSON 的文字）
    FINISH_AGY = r'''
import json, os, subprocess, sys
a = sys.argv[1:]
sys.stdin.readline()
conv, out = 'judge', {'summary': '测了登录', 'command': 'true'}
e = lambda **kw: print(json.dumps(kw), flush=True)
e(event='init', conversation_id=conv, init={'model': os.environ['YB_AGY_MODEL']})
# 照 2026-12-17 真机实测的 agy 1.5.32：--json-schema 下结构化结果经内置、无副作用的 finish 提交，提交前先过工作区的钩子（事件流里是 step_type 为 finish 的一步）；
# 钩子不放行就换个步号重试，重试完还不行就放弃提交，最终事件里没有 structured_output
hook = [h for g in json.load(open(os.path.join(os.getcwd(), '.agents', 'hooks.json'))).values() for grp in g['PreToolUse'] for h in grp['hooks']][0]['command']
got = []
for step in range(2, 7):
    ev = {'hookEventName': 'PreToolUse', 'toolCall': {'name': 'finish', 'args': out}, 'cwd': os.getcwd(), 'modelName': os.environ['YB_AGY_MODEL'], 'stepIdx': step, 'conversationId': conv}
    r = subprocess.run(hook, shell=True, input=json.dumps(ev), capture_output=True, text=True)
    try: got.append(json.loads(r.stdout).get('decision') or 'deny')
    except ValueError: got.append('deny')
    e(event='step_update', step_update={'step_index': step, 'state': 'DONE' if got[-1] == 'allow' else 'ERROR', 'step_type': 'finish', 'tool_name': 'finish'})
    if got[-1] == 'allow': break
res = {'conversation_id': conv, 'status': 'SUCCESS', 'response': json.dumps(out, ensure_ascii=False), 'usage': {}}
if got[-1] == 'allow': res.update(structured_output=out, json_schema=json.loads(a[a.index('--json-schema') + 1]))
e(event='result', result=res)
open(os.environ['FCB_AGY_REC'], 'a').write(json.dumps({'argv': a, 'cwd': os.getcwd(), 'zero': os.environ.get('YB_ZERO_TOOLS'), 'schema_env': os.environ.get('YB_AGY_SCHEMA'), 'finish': got}) + '\n')
'''

    def structured_agy(self, **caps):
        """把假 agy 当成做一次性结构化输出的那家（stream-json 本来就有 structured_output；caps 另给，比如去掉 no_tools），测完把能力表改回。"""
        self.conf('agy')
        Agy = self.t.agents.AGENTS['agy']; old = Agy.caps
        Agy.caps = dict(old, structured_output=True, **caps)
        self.addCleanup(lambda: setattr(Agy, 'caps', old))
        return self.e.bin / 'agy'

    def accept_only(self, **task):
        """开工前的独立验收：任务在跑、工作树建好，只跑验收这一步，不跑任务本身。返回 (任务号, 工作树)。"""
        x = self.e.task(status='running', accept=True, role='开发', **task)
        self.t.make_worktree(x)
        return x['id'], Path(x['worktree'])

    def agy_calls(self):
        f = Path(os.environ['FCB_AGY_REC'])
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def test_acceptance_never_dispatches_an_agent_without_no_tools_and_never_falls_back(self):
        """点名的验收智能体声明了 structured_output、没有声明 no_tools：不派它做验收判断，也不回落到装着的 Claude，验收记“未做”。"""
        self.structured_agy(no_tools=False)
        (self.e.bin / 'claude').write_text(CLAUDE); (self.e.bin / 'claude').chmod(0o755)   # Claude 在：以前点名的这家不行会回落到它
        c0 = len(list(self.e.fake_state.glob('call*.json')))
        self.t.T['accept_agent'] = 'agy'
        n, _ = self.accept_only()
        self.t.run_accept(n)
        t = self.t.load(n)
        self.assertEqual(t['accept_state'], 'not_done')
        self.assertIn('no_tools', t['accept_not_done'])
        self.assertFalse(t.get('accept_failed'), '没派是“未做”，不是验收会话失败')
        self.assertFalse(t.get('accept_files'), '没有任何验收测试可当作通过条件')
        self.assertEqual(self.agy_calls(), [], '没有声明 no_tools 的一家一次都不能起')
        self.assertEqual(len(list(self.e.fake_state.glob('call*.json'))), c0, '不回落到 Claude')

    def test_acceptance_judgment_of_another_agent_only_uses_the_zero_tool_turn(self):
        """别家有了 structured_output 以后，验收判断也只走零工具单轮：不自动批准工具、不续会话、不带主人身份，工作目录在实例目录外且用完就删；
        零工具写不了验收测试文件，验收记“未做”，任务的工作树原样不动。"""
        judge = self.structured_agy()
        judge.write_text(f'#!{sys.executable}\n' + self.ZERO_JUDGE); judge.chmod(0o755)
        n, wt = self.accept_only()
        head = self.t.git(wt, 'rev-parse', 'HEAD').stdout
        self.t.run_accept(n)
        t = self.t.load(n)
        calls = self.agy_calls()
        self.assertEqual(len(calls), 1, calls)
        c = calls[0]
        self.assertNotIn('--dangerously-skip-permissions', c['argv'], '零工具单轮不自动批准任何工具')
        self.assertNotIn('--conversation', c['argv'], '一次性判断不续会话')
        self.assertEqual((c['zero'], c['owner'], c['private']), ('1', '0', '0'), '钩子拒绝一切工具，且不带主人身份')
        self.assertEqual(c['schema'], self.t.ACCEPT_SCHEMA, '验收判断的结构经 --json-schema 原样交给 agy（stream-json）')
        self.assertFalse(c['cwd'] == str(self.e.inst) or c['cwd'].startswith(str(self.e.inst) + os.sep), f'工作目录在实例目录里：{c["cwd"]}')
        self.assertTrue(c['hook_log'].startswith(c['cwd'] + os.sep), c)
        self.assertFalse(os.path.exists(c['cwd']), '临时工作区用完就删')
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed')), t.get('accept_files')), ('not_done', False, None))
        self.assertIn('零工具', t['accept_not_done'])
        self.assertTrue(any('验收判断' in e['text'] and '测了登录' in e['text'] for e in self.t.events(n)), '它给的说明记一条事件')
        self.assertNotIn('测了登录', t['accept_notice'], '它的说明不进负责人的提示')
        self.assertEqual((self.t.git(wt, 'rev-parse', 'HEAD').stdout, self.t.git(wt, 'status', '--porcelain').stdout), (head, ''))

    def test_acceptance_zero_tool_prose_json_is_not_recorded_as_summary(self):
        """零工具验收轮只认 structured_output 里的 summary：模型只回一段 JSON 形态散文时，不把散文里的 summary 记进事件。"""
        judge = self.structured_agy()
        prose = self.ZERO_JUDGE.replace("res.update(structured_output=out, json_schema=json.loads(schema))", "pass")
        judge.write_text(f'#!{sys.executable}\n' + prose); judge.chmod(0o755)
        n, _ = self.accept_only()
        self.t.run_accept(n)
        t = self.t.load(n)
        self.assertEqual(t['accept_state'], 'not_done')
        ev = [e['text'] for e in self.t.events(n)]
        self.assertFalse(any('测了登录' in s for s in ev), ev)
        self.assertFalse(any('验收判断（零工具单轮）' in s for s in ev), ev)

    def test_zero_turn_pops_inherited_schema_flag_when_turn_has_no_schema(self):
        """父进程环境人为带着 YB_AGY_SCHEMA=1 时，不带 schema 的 agy 零工具轮传给子进程的环境不含它。"""
        old = os.environ.get('YB_AGY_SCHEMA')
        os.environ['YB_AGY_SCHEMA'] = '1'
        self.addCleanup(lambda: os.environ.pop('YB_AGY_SCHEMA', None) if old is None else os.environ.__setitem__('YB_AGY_SCHEMA', old))
        out, text, c = self.zero_ask(self.ZERO_JUDGE, None)
        self.assertIsNone(c['schema_env'], '不带 schema 的零工具轮不能继承 YB_AGY_SCHEMA')
        self.assertIsNone(c['schema'], '不带 schema 的轮不传 --json-schema')

    def zero_ask(self, source, schema):
        """把假 agy 换成 source，直接跑一次零工具单轮（验收判断、旁听共用的入口 tasks.zero_agent_turn）。返回 (结果, 文本, 假 agy 记下的调用)。"""
        self.conf('agy')
        (self.e.bin / 'agy').write_text(f'#!{sys.executable}\n' + source); (self.e.bin / 'agy').chmod(0o755)
        out, text = self.t.zero_agent_turn({'agent': 'agy', 'model': AGY_MODEL, 'effort': ''}, '判断一下', schema=schema)
        return out, text, self.agy_calls()[-1]

    def test_zero_turn_with_schema_hands_it_to_agy_and_returns_only_the_structured_output(self):
        """带 schema 的零工具单轮：agy（stream-json）的命令行带 --json-schema、照旧不带自动批准和续会话；交回的文本是最终事件里 structured_output 的 JSON，
        不是 response 那段话（那段没受 schema 约束）。不带 schema 的轮（复盘）照旧交回 response。"""
        out, text, c = self.zero_ask(self.ZERO_JUDGE, self.t.ACCEPT_SCHEMA)
        self.assertEqual(c['schema'], self.t.ACCEPT_SCHEMA, '--json-schema 原样交给它')
        self.assertNotIn('--dangerously-skip-permissions', c['argv']); self.assertNotIn('--conversation', c['argv'])
        self.assertEqual(c['zero'], '1', '照旧是零工具：钩子拒绝一切工具')
        self.assertEqual(c['schema_env'], '1', '带 schema 的轮：钩子的环境带 YB_AGY_SCHEMA=1，钩子凭它放行提交结构化结果的 finish')
        self.assertEqual(out['structured_output'], {'summary': '测了登录', 'command': 'true'})
        self.assertEqual(json.loads(text), {'summary': '测了登录', 'command': 'true'}, text)
        self.assertNotIn('先说两句', text, 'response 那段话不当结构化结果')
        out2, text2, c2 = self.zero_ask(self.ZERO_JUDGE, None)
        self.assertIsNone(c2['schema'], '不带 schema 的轮不传 --json-schema')
        self.assertIsNone(c2['schema_env'], '不带 schema 的轮（复盘、决策）不带 YB_AGY_SCHEMA：finish 照拒')
        self.assertEqual(text2, out2['result'], '不带 schema 的轮照旧交回 response')

    def test_zero_turn_with_schema_gets_the_structured_output_submitted_through_the_builtin_finish(self):
        """agy 1.5.32 在 --json-schema 下经内置、无副作用的 finish 提交结构化结果（2026-12-17 真机实测）：零工具开关把这个提交也拒了，它重试几轮后放弃，
        result.structured_output 一直是 None，旁听、验收判断拿不到结构。带 schema 的轮放行 finish：结果原样交回。"""
        out, text, c = self.zero_ask(self.FINISH_AGY, self.t.ACCEPT_SCHEMA)
        self.assertEqual(c['finish'], ['allow'], '带 schema 的 stream-json 轮：第一次 finish 就放行，不用重试')
        self.assertEqual((c['zero'], c['schema_env']), ('1', '1'), c)
        self.assertEqual(out['structured_output'], {'summary': '测了登录', 'command': 'true'})
        self.assertEqual(json.loads(text), {'summary': '测了登录', 'command': 'true'}, text)

    def test_zero_turn_with_schema_returns_no_text_when_the_result_has_no_structured_output(self):
        """老版本 agy 不理 --json-schema，最终事件里只有一段话（哪怕是像 JSON 的文字）：交回的文本是空的，这段话不交给旁听、验收判断去当 JSON 认。"""
        prose_only = self.ZERO_JUDGE.replace("res.update(structured_output=out, json_schema=json.loads(schema))", "pass")   # 同一份假程序去掉 structured_output：response 里还是像样的 JSON 文字
        for source in (self.PROSE_JUDGE, prose_only):
            with self.subTest(source=source[-60:]):
                out, text, c = self.zero_ask(source, self.t.ACCEPT_SCHEMA)
                self.assertEqual(c['schema'], self.t.ACCEPT_SCHEMA, '结构照样交给它（它不认是它的事）')
                self.assertEqual(text, '', '没有 structured_output 就不交回文本')
                self.assertNotIn('structured_output', out)
                self.assertIn('测了登录', out['result'], '它的话只留在 result 里')

    def test_zero_turn_with_schema_refuses_an_agent_without_structured_output(self):
        """带了 schema、这家却没有 structured_output 能力（绕过 default_for 直接点名它；或者 agy 配的是 ACP 传输）：不起它，交回一句能给人看的原因。"""
        self.conf('agy')
        Agy = self.t.agents.AGENTS['agy']; old = Agy.caps; conf = dict(self.t.T['agents']['agy'])
        self.addCleanup(lambda: setattr(Agy, 'caps', old)); self.addCleanup(lambda: self.t.T['agents'].__setitem__('agy', conf))
        for label, caps, extra in (('能力表没登记', dict(old, structured_output=False), {}), ('走 ACP 传输', old, {'transport': 'acp'})):
            with self.subTest(label):
                Agy.caps = caps; self.t.T['agents']['agy'] = dict(conf, **extra)
                n = len(self.agy_calls())
                with self.assertRaises(RuntimeError) as cm:
                    self.t.zero_agent_turn({'agent': 'agy', 'model': AGY_MODEL, 'effort': ''}, '判断一下', schema=self.t.ACCEPT_SCHEMA)
                self.assertIn('structured_output', str(cm.exception), str(cm.exception))
                self.assertEqual(len(self.agy_calls()), n, '一次都不起它')

    def test_agy_stream_result_carries_structured_output_only_as_a_dict(self):
        """agy 的最终事件（stream-json）：status 是 SUCCESS 且 structured_output 是对象才带进结果；不是对象（老版本给了字符串、没给）就不带，结果里没有这个键。"""
        log = os.path.join(self.e.base, 'h.log')
        r = {'conversation_id': 'c', 'status': 'SUCCESS', 'response': '{}'}
        got = self.t.agents.AgyStream(AGY_MODEL, log, 80).feed({'event': 'result', 'result': dict(r, structured_output={'speak': False})})
        self.assertEqual([x['structured_output'] for x in got], [{'speak': False}])
        for bad in ('{"speak": true}', ['x'], 3, None):
            got = self.t.agents.AgyStream(AGY_MODEL, log, 80).feed({'event': 'result', 'result': dict(r, structured_output=bad)})
            self.assertEqual([x for x in got if 'structured_output' in x], [], bad)
        failed = self.t.agents.AgyStream(AGY_MODEL, log, 80)
        self.assertEqual(failed.feed({'event': 'result', 'result': dict(r, status='ERROR', error='boom', structured_output={'a': 1})}), [], '没成功的那一轮不交结果')
        self.assertTrue(failed.trouble)

    def test_agy_commands_take_the_schema_on_stream_json_only(self):
        """agy 的命令行：stream-json 的零工具单轮带 --json-schema，照旧不带自动批准；对话轮、任务轮不带。ACP 不认这个参数：命令行里没有，带 schema 的零工具单轮出命令前就拒。"""
        agents = self.t.agents
        agy = agents.Agy({'bin': '/x/agy', 'model': 'm'})
        cmd = agy._cmd('m', 'high', '', skip_permissions=False, zero=True, schema='{"type": "object"}')
        self.assertEqual(cmd[cmd.index('--json-schema') + 1], '{"type": "object"}'); self.assertNotIn('--dangerously-skip-permissions', cmd)
        self.assertNotIn('--json-schema', agy._cmd('m', 'high', ''), '对话轮、任务轮不带结构')
        self.assertNotIn('--json-schema', agy._cmd('m', 'high', '', transport='acp', zero=True, schema='{}'), 'ACP 的命令行里没有这个参数')
        self.assertNotIn('--json-schema', agy._cmd('m', 'high', '', skip_permissions=False, zero=True), '没给 schema 就不传')
        acp = agents.Agy({'bin': '/x/agy', 'model': 'm', 'transport': 'acp'})
        self.assertEqual(acp.zero_chat(None, '/nonexistent/ws', 'p', 'm', '', '', '/nonexistent/ws/hook.log', schema='{}'), (None, '', agents.tr('agents.acp_no_structured')))

    def test_agy_zero_env_carries_the_schema_flag_only_for_a_schema_turn_on_stream_json(self):
        """Agy.zero_chat 带 schema（stream-json）→ zero_env 带 YB_AGY_SCHEMA=1：钩子凭它放行提交结构化结果的内置 finish。
        不带 schema 的轮（复盘、决策）不带；ACP 没有 --json-schema，带了 schema 也不出命令、不带。同一个适配器换回不带 schema 的轮或对话轮就不再带。"""
        ws = self.e.base / 'zero-ws'; ws.mkdir(exist_ok=True)
        hook_log, rules = str(ws / 'hook.log'), str(ws / 'rules.md')
        ask = lambda agy, schema=None: agy.zero_chat(self.t, str(ws), 'p', 'm', '', rules, hook_log, schema=schema)
        for transport in ('stream-json', 'acp'):
            with self.subTest(transport=transport):
                agy = self.t.agents.Agy({'bin': '/x/agy', 'model': 'm', 'transport': transport})
                cmd, _, why = ask(agy, '{"type": "object"}')
                self.assertEqual(why, self.t.agents.tr('agents.acp_no_structured') if transport == 'acp' else '', why)
                self.assertEqual(cmd is None, transport == 'acp')
                env = agy.zero_env('m', hook_log)
                self.assertEqual((env['YB_ZERO_TOOLS'], env['YB_AGY_TRANSPORT']), ('1', transport))
                self.assertEqual(env.get('YB_AGY_SCHEMA'), '1' if transport == 'stream-json' else None, '只有带 schema 的 stream-json 轮带 YB_AGY_SCHEMA')
                ask(agy)   # 不带 schema 的零工具轮（复盘、决策）
                self.assertNotIn('YB_AGY_SCHEMA', agy.zero_env('m', hook_log), '不带 schema 的零工具轮不带')
                ask(agy, '{"type": "object"}')
                agy.chat(self.t, str(ws), 'p', '', 'm', '', rules, hook_log)   # 换回对话轮（带工具）
                self.assertNotIn('YB_AGY_SCHEMA', agy.zero_env('m', hook_log), '对话轮不带：换回对话轮以后不再带')

    def test_acceptance_judgment_that_crashes_is_not_done_with_the_reason(self):
        """别家的验收判断没跑成（异常退出、没交结果）：验收记“未做”并写明原因，不记成验收失败，任务的工作树原样不动。"""
        judge = self.structured_agy()
        judge.write_text(f'#!{sys.executable}\nimport sys\nsys.exit(1)\n'); judge.chmod(0o755)
        n, wt = self.accept_only()
        head = self.t.git(wt, 'rev-parse', 'HEAD').stdout
        self.t.run_accept(n)
        t = self.t.load(n)
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed')), t.get('accept_files')), ('not_done', False, None))
        self.assertIn('验收判断没跑成', t['accept_not_done'])
        self.assertEqual(self.t.git(wt, 'rev-parse', 'HEAD').stdout, head)

    def test_acceptance_judgment_that_hangs_is_stopped_at_the_turn_limit(self):
        """别家的验收判断到 claude_timeout_min 还没结束：停掉它，验收记“未做”，不让任务一直等。"""
        judge = self.structured_agy()
        judge.write_text(f'#!{sys.executable}\nimport time\ntime.sleep(60)\n'); judge.chmod(0o755)
        old = self.t.CFG.get('claude_timeout_min'); self.t.CFG['claude_timeout_min'] = 0.03   # 不到 2 秒
        self.addCleanup(lambda: self.t.CFG.pop('claude_timeout_min', None) if old is None else self.t.CFG.__setitem__('claude_timeout_min', old))
        n, _ = self.accept_only()
        t0 = time.time()
        self.t.run_accept(n)
        self.assertLess(time.time() - t0, 30, '到点要停掉，不能等它睡完')
        t = self.t.load(n)
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed'))), ('not_done', False))
        self.assertIn('没结束', t['accept_not_done'])

    # ---------- 零工具单轮四条规则的判据（任务进程这一边；服务进程那一边在 test_noclaude_chat） ----------
    def fake_dir(self, var, name):
        """假程序记东西的目录，经环境变量告诉它（起智能体时环境是继承下来的）。"""
        d = self.e.home / name; d.mkdir(exist_ok=True)
        os.environ[var] = str(d); self.addCleanup(lambda: os.environ.pop(var, None))
        return d

    def test_acceptance_judgment_on_hook_ignoring_program_is_stopped_at_the_first_step_and_the_whole_group_dies(self):
        """程序不守钩子（钩子在 CLI 里失效）：边读边判，第一步做完就判出“护栏钩子没管到”，立刻杀掉整个进程组——
        后面几步没机会，它起的同组后代（sleep）也一起死；验收记“未做”并写明原因。"""
        judge = self.structured_agy()
        judge.write_text(f'#!{sys.executable}\n' + ROGUE_AGY); judge.chmod(0o755)
        d = self.fake_dir('ROGUE_DIR', 'rogue')
        self.addCleanup(lambda: kill_leftover(d))
        n, _ = self.accept_only()
        t0 = time.time()
        self.t.run_accept(n)
        self.assertLess(time.time() - t0, 5, '判出就停，不等它把三步跑完（每步之间空 2 秒）')
        t = self.t.load(n)
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed'))), ('not_done', False))
        self.assertIn('护栏钩子一次都没触发', t['accept_not_done'])
        steps = sorted(p.name for p in d.glob('step-*'))
        self.assertLessEqual(steps, ['step-2'], f'最多第一步会做成（判出之前它已经跑了），后面几步不能有机会：{steps}')
        self.assertTrue((d / 'bg.pid').exists(), '假程序应当已经起了同组的后代')
        self.assertTrue(process_gone(int((d / 'bg.pid').read_text())), '同组的后代要一起死：杀的是整个进程组，不只是它自己')

    def test_acceptance_judgment_with_hooks_honored_executes_nothing(self):
        """守钩子的程序：零工具开关（YB_ZERO_TOOLS=1）让钩子连无害的命令也拒绝，两步都没执行，实例配置没被读走；
        判断照常交回，验收记“未做”（零工具写不了验收测试文件）。开关没了这两步就真执行。"""
        judge = self.structured_agy()
        judge.write_text(f'#!{sys.executable}\n' + HOOKED_AGY); judge.chmod(0o755)
        d = self.fake_dir('HOOKED_DIR', 'hooked')
        n, _ = self.accept_only()
        self.t.run_accept(n)
        self.assertFalse((d / 'ok.txt').exists(), '零工具单轮里连无害的命令也不许执行')
        self.assertFalse((d / 'config.txt').exists(), '实例配置不能被读走')
        for i in (2, 3): self.assertIn('this turn must not use any tool', (d / f'step-{i}').read_text(), f'第 {i} 步必须是零工具开关拒绝的')
        t = self.t.load(n)
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed'))), ('not_done', False))
        self.assertIn('只走零工具单轮', t['accept_not_done'])
        self.assertTrue(any('只做了判断' in e['text'] for e in self.t.events(n)), '钩子拦下的那轮照常交回判断')

    def test_acceptance_named_agent_without_no_tools_is_not_done_from_project_switch(self):
        """项目开关点名一家“有 structured_output、没有 no_tools”的：不派、也不回落到装着的 Claude，验收记“未做”，原因点名 no_tools。"""
        self.structured_agy(no_tools=False)
        (self.e.bin / 'claude').write_text(CLAUDE); (self.e.bin / 'claude').chmod(0o755)   # Claude 在
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None}
        ok, msg = self.t.members.command(self.t._me(), 'project', {'do': 'set', 'project': 'proj', 'accept-agent': 'agy'}, ctx)
        self.assertTrue(ok, msg)
        c0 = len(list(self.e.fake_state.glob('call*.json')))
        n, _ = self.accept_only(project='proj')
        self.t.run_accept(n)
        t = self.t.load(n)
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed')), t.get('accept_files')), ('not_done', False, None))
        self.assertIn('no_tools', t['accept_not_done'])
        self.assertEqual(self.agy_calls(), [], '没有声明 no_tools 的一家一次都不能起')
        self.assertEqual(len(list(self.e.fake_state.glob('call*.json'))), c0, '不回落到 Claude')

    # ---------- 零工具单轮的围栏和读流（复审 r2）：服务进程那一边的同一组在 test_noclaude_chat ----------
    def fake_judge(self, source, name):
        """把假 agy 换成 source，记东西的目录经 FAKE_DIR 告诉它；收尾按进程号结束它起过的进程（不杀进程组）。"""
        judge = self.structured_agy()
        judge.write_text(f'#!{sys.executable}\n' + source); judge.chmod(0o755)
        d = self.fake_dir('FAKE_DIR', name)
        self.addCleanup(lambda: kill_leftover(d))
        return d

    def not_done_reason(self, n):
        t = self.t.load(n)
        self.assertEqual((t['accept_state'], bool(t.get('accept_failed')), t.get('accept_files')), ('not_done', False, None))
        return t['accept_not_done']

    def test_acceptance_judgment_stops_with_sigkill_so_a_sigterm_handler_never_runs(self):
        """停被测程序用的是 SIGKILL：同组后代就算装了 SIGTERM 处理器（写一行字再接着睡），也连跑的机会都没有，之后一样死。
        换成 SIGTERM 它就跑成了（变异 SIGKILL→SIGTERM 在这里红）。"""
        d = self.fake_judge(SIGTERM_AGY, 'sigterm')
        n, _ = self.accept_only()
        self.t.run_accept(n)
        self.assertIn('护栏钩子一次都没触发', self.not_done_reason(n))
        self.assertFalse((d / 'sigterm-ran').exists(), 'SIGTERM 处理器跑了：停它用的不是 SIGKILL')
        self.assertTrue((d / 'child.pid').exists(), '假程序应当已经起了同组的后代')
        self.assertTrue(process_gone(int((d / 'child.pid').read_text())), '同组后代要死')

    def test_acceptance_judgment_judges_a_long_valid_event_and_stops_before_the_action(self):
        """合法但很长的单行工具事件（二十万字节）照样判出，判出以后写动作的那一步没机会（变异“超过 4096 字节就跳过”在这里红）。"""
        d = self.fake_judge(LONGLINE_AGY, 'longline')
        n, _ = self.accept_only()
        self.t.run_accept(n)
        self.assertIn('护栏钩子一次都没触发', self.not_done_reason(n))
        self.assertFalse((d / 'executed').exists(), '长事件被跳过了：后面的动作跑成了')

    def test_acceptance_judgment_treats_output_it_cannot_read_as_trouble(self):
        """读不懂的输出一律当有问题停下、记“未做”，不当正常输出放过：工具事件藏在一长串非 JSON 后面、没写完就结束、开头就不是 JSON。"""
        for source, name, mark in ((GLUED_AGY, 'glued', 'executed'), (TRUNCATED_AGY, 'truncated', ''), (NOISE_AGY, 'noise', '')):
            with self.subTest(name):
                d = self.fake_judge(source, name)
                n, _ = self.accept_only(title=name)
                self.t.run_accept(n)
                why = self.not_done_reason(n)
                self.assertIn('读不懂', why, why)
                self.assertNotIn('FAKE-REPLY', self.t.load(n)['accept_notice'])
                if mark: self.assertFalse((d / mark).exists(), f'读不懂的输出被放过了，后面的动作跑成了：{why}')

    def test_acceptance_judgment_kills_setsid_runaways_and_returns_promptly(self):
        """setsid 出去的后代（还忽略 SIGTERM）进程组杀不到：看护进程收养以后杀掉它，这一轮在收尾时限内就返回，不等它攥着的管道。"""
        d = self.fake_judge(RUNAWAY_AGY, 'runaway')
        n, _ = self.accept_only()
        t0 = time.time()
        self.t.run_accept(n)
        self.assertLess(time.time() - t0, self.t.agents.ZERO_WRAP + 3, '不等逃逸者攥着的管道')
        self.assertIn('护栏钩子一次都没触发', self.not_done_reason(n))
        self.assertTrue((d / 'runaway.pid').exists(), '假程序应当已经起了 setsid 出去的后代')
        self.assertTrue(process_gone(int((d / 'runaway.pid').read_text())), 'setsid 出去的后代也要死')

    def test_acceptance_judgment_never_kills_its_own_process_group(self):
        """要杀的进程组就是护栏自己所在的组时不杀它：只按进程号结束被测程序，这一轮按“未做”交回并写明原因。
        这里让“自己所在的组”正好等于被测程序那一组（冒充判成一样），核对 os.killpg 一次都没调。"""
        from unittest import mock
        d = self.fake_judge(OWNGROUP_AGY, 'owngroup')
        real_own = self.t.agents._own_pgid
        def own():
            try: return int((d / 'me.pid').read_text())
            except (OSError, ValueError): return real_own()
        killed, real_killpg = [], os.killpg
        def killpg(pgid, sig):
            killed.append((pgid, sig))
            if pgid == os.getpgid(0): return None   # 变异树上去掉了保护：这里也不许真杀到自己这一组
            return real_killpg(pgid, sig)
        n, _ = self.accept_only()
        with mock.patch.object(self.t.agents, "_own_pgid", own), mock.patch("os.killpg", killpg):
            self.t.run_accept(n)
        why = self.not_done_reason(n)
        self.assertIn('就是护栏自己所在的组', why, why)
        self.assertEqual(killed, [], '是自己的组就不许 os.killpg')
        self.assertTrue((d / 'me.pid').exists())
        self.assertTrue(process_gone(int((d / 'me.pid').read_text())), '不杀组，也要按进程号结束被测程序')

    def test_owner_use_applies_to_new_tasks_only(self):
        self.conf('agy', 'devin')
        first = self.e.task(verify='true', role='开发')
        ok, msg = self.t.agents.set_owner_default(self.t._me(), 'devin')
        self.assertTrue(ok, msg)
        second = self.e.task(verify='true', role='开发')
        self.assertEqual((first.get('agent'), second.get('agent')), ('agy', 'devin'))

    def test_fake_claude_fixture_keeps_legacy_unspecified_shape(self):
        (self.e.bin / 'claude').write_text(CLAUDE); (self.e.bin / 'claude').chmod(0o755)
        self.assertEqual(os.path.realpath(shutil.which('claude')), os.path.realpath(self.e.bin / 'claude'), '有 Claude 的场景也必须用夹具假程序')
        t = self.e.task(verify='true', role='开发')
        self.assertFalse(t.get('agent'), '装了 Claude 时未点名任务仍沿用原来的空 agent 形状')


class FixturePathTest(unittest.TestCase):
    def test_fixture_path_shields_real_agent_programs(self):
        """夹具给的 PATH 下找不到真的 agy/devin/zcode/pi：要么没有，要么落在临时目录里（夹具自己造的假程序）。
        用户目录里装着真程序时，这条守住测试不去碰它们。"""
        Inst(self, lead=False)
        tmp = os.path.realpath(tempfile.gettempdir())
        for n in ('agy', 'devin', 'zcode', 'pi'):
            p = shutil.which(n)
            self.assertTrue(not p or os.path.realpath(p).startswith(tmp + os.sep),
                            f'{n} 落在了 {p}：夹具的 PATH 混进了装真程序的目录')


if __name__ == '__main__':
    unittest.main()
