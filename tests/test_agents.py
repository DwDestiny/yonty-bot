"""智能体适配层：ZCode、Antigravity（agy）在沙箱里跑完、失败换 Claude 交接、钩子没触发和模型不对都不算数、沙箱看不到 Claude 登录态、派活时怎么选。
Input: test_accept_flow.Inst 生成的临时实例；真 bwrap 和 git，假的 ZCode 启动器、假 agy、假 Claude
Output: unittest 结果
Pos: app/agents.py（含各家 usage）、app/hooks/agent_hook.py、tasks.hand_over 的行为测试
"""
import json
import os
import subprocess
import sys
import textwrap
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_flow import Inst  # noqa: E402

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
    p('session.updated', type='model_request_started', modelId=model)
    if prompt.startswith('[交接]'):
        print(json.dumps({'type': 'result', 'sessionId': 'sess_1', 'response': '摘要：做了一半', 'usage': {}}), flush=True); sys.exit()
    import re
    tk = re.search(r'python3 (\\S+tasks\\.py) progress', prompt).group(1)
    r = subprocess.run([sys.executable, tk, 'progress', '--text', '计划定了'], capture_output=True, text=True)
    p('model.streaming', kind='text_delta', delta=r.stdout[:40]); p('model.streaming', kind='text_end')
    p('tool.updated', kind='scheduled', toolName='Bash', input={'command': 'ls'})
    if mode != 'nohook': open(os.environ['YB_HOOK_LOG'], 'a').write('PreToolUse Bash')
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
        self.assertIn('一次过 1 个', self.t.agents.report(self.t._me()))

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
        for k in ({'agent': 'claude'}, {'verify': ''}, {'role': '评审'}, {'accept': True}, {'repo': '/x'}, {'title': '改登录'}, {'files': ['a.vue']}):
            self.assertIsNone(f(**k), k)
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
        self.assertEqual(run('坏的').returncode, 2)
        self.assertEqual(run(ev('ls'), YB_HOOK_LOG='/nonexistent/x').returncode, 2)
        s = self.e.inst / 'claude-settings.json'; s.write_text('{坏')
        self.assertEqual(run(ev('ls')).returncode, 2)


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
    open(os.environ['FCB_AGY_REC'], 'a').write(json.dumps({'argv': a, 'home': os.environ.get('HOME'), 'cwd': os.getcwd(),
        'status': subprocess.run(['git', 'status', '--porcelain'], capture_output=True, text=True).stdout}) + '\\n')
    prompt = json.loads(sys.stdin.readline())['message']['content']   # 官方 --input-format stream-json：提示从标准输入来
    mode, model = os.environ.get('FCB_MODE', 'ok').replace('hookmodel', 'ok'), os.environ.get('FCB_MODEL') or a[a.index('--model') + 1]
    cid = a[a.index('--conversation') + 1] if '--conversation' in a else 'conv_1'
    def out(ev, **kw): print(json.dumps(dict(event=ev, **kw)), flush=True)
    def step(i, typ, state, **kw): out('step_update', step_update=dict(conversation_id=cid, step_index=i, step_type=typ, state=state, **kw))
    def hooked(i, name, args):   # 照 agy 的做法跑工作区的 .agents/hooks.json：出错、没写 allow 都算拦
        conf = os.path.join(os.getcwd(), '.agents')
        ok = True
        for h in json.load(open(os.path.join(conf, 'hooks.json'))).values():
            for g in (h.get('PreToolUse') or []) if h.get('enabled', True) else []:
                for c in g['hooks']:
                    r = subprocess.run(['sh', '-c', c['command']], cwd=conf, capture_output=True, text=True, input=json.dumps({
                        'hookEventName': 'PreToolUse', 'toolCall': {'id': 'c%d' % i, 'name': name, 'args': args}, 'stepIdx': i,
                        'modelName': os.environ.get('FCB_HOOKMODEL') or model, 'cwd': os.getcwd(), 'conversationId': cid}))
                    try: ok = ok and not r.returncode and json.loads(r.stdout).get('decision') == 'allow'
                    except ValueError: ok = False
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
        x = self.e.task(agent='agy', agent_first='agy', model=AGY_MODEL, verify='test -f ok.txt', role='开发',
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

    def test_no_hook_skipped_step_wrong_model_crash_are_not_results(self):
        for mode, model, why in (('nohook', AGY_MODEL, '护栏钩子一次都没触发'), ('skip3', AGY_MODEL, '没管到第 3 步'),
                                 ('ok', 'gemini-4-neon-low', '实际用了 gemini-4-neon-low'), ('hookmodel', AGY_MODEL, '实际用了 gemini-4-neon-low'),
                                 ('crash', AGY_MODEL, '没跑完')):
            os.environ['FCB_MODEL'] = model
            os.environ['FCB_HOOKMODEL'] = 'gemini-4-neon-low' if mode == 'hookmodel' else ''   # 开头报的模型对，干活时换了
            t = self.go(mode, thing=mode + model)
            self.assertEqual((t['status'], t['agent_out']), ('done', 'infra'), (mode, self.t.events(t['id'])))
            self.assertIn(why, t['agent_why'])

    def test_foreign_agents_config_refused(self):
        """仓库里本来就有 .agents 配置（同名钩子能关掉服务的）：不起 agy，交回 Claude。"""
        (self.e.repo / '.agents').mkdir(); (self.e.repo / '.agents' / 'hooks.json').write_text('{"x": {"enabled": false}}')
        subprocess.run('git add -A && git commit -qm agents && git push -q origin HEAD 2>/dev/null; true', shell=True, cwd=self.e.repo)
        t = self.go()
        self.assertEqual((t['agent'], t['agent_out']), ('claude', 'infra'), self.t.events(t['id']))
        self.assertIn('不是服务写的', t['agent_why'])
        self.assertEqual(self.calls(), [], 'agy 一次都没起')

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

    def test_failed_verify_hands_over_with_summary(self):
        t = self.go('bad')
        self.assertEqual((t['status'], t['agent'], t['model'], t['agent_out']), ('done', 'claude', 'sonnet', 'switched'), self.t.events(t['id']))
        q = (Path(t['worktree']) / 'claude-prompt.txt').read_text()
        self.assertIn('[换人接手]', q); self.assertIn('摘要：做了一半', q)
        self.assertEqual((Path(t['worktree']) / 'who.txt').read_text(), 'agy', '没提交的改动带过来了')
        self.assertTrue(any('--conversation' in c['argv'] for c in self.calls()), '交接摘要续接它自己的会话')

    def test_hook_shim(self):
        """agy 的钩子入口：翻成 Claude 的事件交给实例护栏；出错、没见过的工具、模型不对、改 agy 配置、碰 ~/.gemini 都拦。"""
        log = self.e.base / 'h.log'; log.write_text('')
        def run(data, **env):
            r = subprocess.run([sys.executable, str(self.e.inst / 'agents.py'), 'agy-hook'], input=data, capture_output=True, text=True,
                               env=self.e.clean_env(**dict({'YB_HOOK_LOG': log, 'FCB_OWNER': 1, 'YB_AGY_MODEL': AGY_MODEL, 'HOME': self.e.home}, **env)))
            return json.loads(r.stdout).get('decision')
        def ev(name='run_command', model=AGY_MODEL, **args):
            return json.dumps({'hookEventName': 'PreToolUse', 'toolCall': {'name': name, 'args': args}, 'stepIdx': 7, 'modelName': model, 'cwd': str(self.e.repo)})
        self.assertEqual(run(ev(CommandLine='ls')), 'allow')
        self.assertIn('AGY 7 ' + AGY_MODEL, log.read_text())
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
        self.assertEqual(run(ev(CommandLine='ls'), YB_HOOK_LOG='/nonexistent/x'), 'deny')

    def test_usage(self):
        ag = self.t.agents
        u = ag.Agy(self.conf).usage(self.t._me())
        self.assertTrue(u['ok'], u); self.assertEqual(u['agent'], 'agy')
        w = {x['name']: x for x in u['windows']}
        self.assertEqual(len(w), 4)
        self.assertAlmostEqual(w['Gemini Models 7 天']['left'], 0.93)
        self.assertEqual(w['Gemini Models 7 天']['resets_at'], 1796806834)
        self.assertIsNone(w['Claude and GPT models 5 小时']['resets_at'], '1970 是没在用，不是早就刷新了')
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
        self.assertIsNone(f(agent='agy', role='宣发').get('agent'), '默认只接开发类')
        self.conf['roles'] = ['宣发']
        self.assertEqual(f(agent='agy', role='宣发').get('agent'), 'agy', '配置 roles 后能接宣发')
        self.t.T['agents'] = {'zcode': {'cmd': ['/bin/true'], 'model': 'GLM-5.4', 'repos': [str(self.e.repo)]}}
        self.assertIsNone(f(agent='agy').get('agent'), '点名 agy 但没配：留给 Claude，不变成 ZCode')


if __name__ == '__main__':
    unittest.main()
