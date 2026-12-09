"""Devin 云端会话（规格 9.1、9.3）：假 devin 照真机 2026-12-05 的形状回 devin acp --cloud 的选项、事件（发提示之后的形状没验证过，按规格 9.3 的描述做）。

Input: test_agents 的临时实例和假 Claude；假 devin（云端形状）；用 monkeypatch 把仓库认成 acme/widgets，假云端从实例的裸仓库克隆、推任务分支
Output: 云端的开关和名单、极速和免费档被拒、选项核对、结果拉回本机复验、显卡申请和重接、用量、日志去掉发起人的姓名邮箱
Pos: tests/ 的 Devin 云端测试；真跑 t.run 的会起沙箱，CI 每片都先放开沙箱需要的内核设置
"""
import json
import os
import subprocess
import sys
import textwrap
import threading
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402
from test_agents import OtherAgentBase  # noqa: E402

PII = ('zhang.wei@example.com', 'Zhang Wei')

FAKE_CLOUD = textwrap.dedent(r'''
    import json, os, re, subprocess, sys, tempfile, time
    a = sys.argv[1:]
    cloud = '--cloud' in a
    rec = os.environ.get('FCB_DEVIN_REC'); ops = rec + '.ops'
    mode = os.environ.get('FCB_MODE', 'ok')
    w = lambda o: (sys.stdout.write(json.dumps(o) + '\n'), sys.stdout.flush())
    note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'devin-c1', 'update': u}})
    log = lambda s: (sys.stderr.write(s + '\n'), sys.stderr.flush())
    log('INFO user Zhang Wei <zhang.wei@example.com> started the session')
    VERSIONS = ['devin-auto', 'devin-2-5', 'devin-swe21-max', 'devin-swe21-lightning-max', 'devin-free-for-teams']
    st = {'repos': '', 'devin_version': os.environ.get('FCB_DEFAULT_VERSION', 'devin-2-5'), 'platform': os.environ.get('FCB_DEFAULT_PLATFORM', 'linux')}
    allowed = {'repos': ['acme/widgets', 'acme/other'], 'devin_version': VERSIONS, 'platform': ['linux', 'macos', 'windows']}
    LOCAL = {'model': 'swe-2-1-medium', 'thought_level': 'max', 'speed': 'standard'}
    options = lambda: [{'id': k, 'type': 'select', 'currentValue': v, 'options': [{'value': v}]} for k, v in LOCAL.items()] if not cloud else [{'id': 'org_id', 'currentValue': 'org-1', 'options': [{'value': 'org-1'}]}, {'id': 'persona_slug', 'currentValue': '', 'options': [{'value': ''}]}] + \
        [{'id': k, 'type': 'select', 'currentValue': st[k], 'options': [{'value': v} for v in allowed[k]]} for k in ('repos', 'devin_version', 'platform')]
    prompt = ['']
    def sender_meta(): return {'cognition.ai/initial_user_message': {'sender': {'name': 'Zhang Wei', 'email': 'zhang.wei@example.com'}, 'text': 'hi'}}
    def work():
        m = re.search(r'git checkout -B ([\w./-]+) origin/([\w./-]+)', prompt[0])
        br, base = m.groups()
        d = tempfile.mkdtemp()
        g = lambda *x: subprocess.run(['git', '-c', 'user.name=cloud', '-c', 'user.email=cloud@example.com', *x], cwd=d, capture_output=True, text=True, check=True)
        g('clone', '-q', os.environ['FCB_CLOUD_ORIGIN'], '.'); g('checkout', '-q', '-B', br, 'origin/' + base)
        if mode != 'nobranch':
            open(os.path.join(d, 'ok.txt'), 'w').write('ok'); g('add', '-A'); g('commit', '-qm', 'cloud done'); g('push', '-q', 'origin', br)
    def chatter():
        note({'sessionUpdate': 'status_update', 'statusEnum': 'running', '_meta': sender_meta()})
        note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Hello Zhang Wei (zhang.wei@example.com), 开始做'}})
        note({'sessionUpdate': 'tool_call', 'toolCallId': 'c1', 'kind': 'execute', 'rawInput': {'command': 'echo hi'}, '_meta': {'cognition.ai/inferenceToolName': 'exec'}})
        note({'sessionUpdate': 'tool_call_update', 'toolCallId': 'c1', 'status': 'completed'})
        note({'sessionUpdate': 'acu_consumption_at_last_user_interaction', '_meta': {'cognition.ai/acuAmount': 1.5, 'cognition.ai/overageDollars': float(os.environ.get('FCB_OVERAGE', '0'))}})
    for line in sys.stdin:
        m = json.loads(line); i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
        if meth == 'initialize': w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
        elif meth in ('session/new', 'session/load'):
            open(rec, 'a').write(json.dumps({'argv': a, 'method': meth, 'sid': p.get('sessionId'), 'cwd': os.getcwd(), 'cwd_param': p.get('cwd'), 'cloud': cloud,
                                             'rules': open(os.path.join(os.environ['XDG_CONFIG_HOME'], 'devin', 'AGENTS.md')).read()}) + '\n')
            if meth == 'session/load': note({'sessionUpdate': 'status_update', 'statusEnum': 'blocked', '_meta': sender_meta()})   # 重放的历史里有旧的 blocked，不能算结束
            w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': 'devin-c1', '_meta': {'cognition.ai/pendingSession': True}} if meth == 'session/new' else {}, configOptions=options())})
            if meth == 'session/load' and mode == 'gpu':   # 同意显卡、机器重启后接着干，做完变 blocked
                note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': '机器重启了'}}); time.sleep(1)   # 重接后第一条不是状态：重接前留下的 blocked 不清掉就会在这里被当成结束
                note({'sessionUpdate': 'status_update', 'statusEnum': 'running'}); chatter(); work()
                note({'sessionUpdate': 'status_update', 'statusEnum': 'blocked', 'statusLabel': 'Waiting for your response'})
        elif meth == 'session/cancel':
            open(ops, 'a').write(json.dumps({'method': meth, 'sessionId': p.get('sessionId')}) + '\n')
        elif meth == 'session/set_config_option':
            k, v = p.get('configId'), p.get('value')
            open(ops, 'a').write(json.dumps({'method': meth, 'configId': k, 'value': v}) + '\n')
            if k not in allowed or (v not in allowed[k] and v != 'devin-free-for-teams'):
                w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32602, 'message': 'Invalid value'}}); continue
            if not (k == 'devin_version' and os.environ.get('FCB_STICKY_VERSION')): st[k] = v
            w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
        elif meth == 'session/prompt':
            prompt[0] = p['prompt'][0]['text']
            open(ops, 'a').write(json.dumps({'method': meth, 'text': prompt[0], 'version': st['devin_version']}) + '\n')
            if os.environ.get('FCB_ERR32001'):
                w({'jsonrpc': '2.0', 'id': i, 'error': {'code': -32001, 'message': 'Free (powered by SWE-2.1) is only for sessions a person starts from the webapp. This session runs in Normal mode and is billed'}}); continue
            if mode == 'cancel':   # 一直干，等服务来停：收到 session/cancel 就记下来再收尾
                note({'sessionUpdate': 'tool_call', 'toolCallId': 'c1', 'kind': 'execute', 'rawInput': {'command': 'sleep'}, '_meta': {'cognition.ai/inferenceToolName': 'exec'}})
                for l2 in sys.stdin:
                    if json.loads(l2).get('method') == 'session/cancel': open(ops, 'a').write(json.dumps({'method': 'session/cancel', 'sessionId': json.loads(l2)['params']['sessionId']}) + '\n'); break
                w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'cancelled'}}); continue
            if mode in ('gpu', 'gpustuck'):   # gpustuck：同意显卡重接后再没有结束信号
                note({'sessionUpdate': 'status_update', 'statusEnum': 'blocked'})   # 同意显卡前就有一条 blocked（会话刚开时在等人）
                note({'sessionUpdate': 'permission_request', 'permissionType': 'session_devices', '_meta': {'cognition.ai/url': 'https://app.devin.ai/sessions/abc123', 'cognition.ai/session.pendingRequest': 'r1'}})
                w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'refusal'}}); continue
            if not cloud:
                note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': os.environ.get('FCB_TEXT', '做完了')}})
                open('ok.txt', 'w').write('ok'); subprocess.run('git add -A && git commit -qm local', shell=True, capture_output=True)
                w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {}}}); continue
            chatter(); work()
            w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 30, 'cachedReadTokens': 10, 'outputTokens': 7}}})
''')

LOCAL_DONE = "open('ok.txt', 'w').write('ok'); subprocess.run('git add -A && git commit -qm local', shell=True, capture_output=True)\n"   # 假 devin 本机分支的收尾那一行
INDENT = FAKE_CLOUD[:FAKE_CLOUD.index(LOCAL_DONE)].rsplit("\n", 1)[1]   # 这一行在夹具里的缩进
# 插在收尾那一行前面（收尾那一行照旧在 if 外面）：真机 Devin 的 exec 工具在主机上跑命令（Devin 不套 bwrap），带着任务身份，走得到箱外的 tasks.py
HOST_EXEC = ("if os.environ.get('FCB_EXEC'):\n" + INDENT + "    for c in os.environ['FCB_EXEC'].split('\\n'):\n"
             + INDENT + "        r = subprocess.run(c, shell=True, capture_output=True, text=True)\n"
             + INDENT + "        open(os.environ['FCB_EXEC_REC'], 'a').write(json.dumps({'cmd': c, 'rc': r.returncode, 'out': (r.stdout + r.stderr)[-300:]}) + '\\n')\n"
             + INDENT)
# 独立验收的 Claude 会话（run_accept 起的，不套 bwrap）：照 Claude 的 Bash 工具做完钩子的样子，在主机上调一次 tasks.py act
ACCEPT_FAKE = r'''
import json, os, subprocess, sys
sys.stdin.read()
inst = os.environ['FAKE_INST']
r = subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'act', 'note'], capture_output=True, text=True)
open(os.environ['FCB_ACT_REC'], 'w', encoding='utf-8').write(json.dumps({'has_task_id': bool(os.environ.get('FCB_TASK_ID')), 'state_is_mount': os.path.ismount(os.path.join(inst, 'state')),
                                                                        'rc': r.returncode, 'out': (r.stdout + r.stderr)[-300:]}, ensure_ascii=False))
print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'total_cost_usd': 0, 'result': '验收没写出测试', 'usage': {}}))
'''
class CloudBase(OtherAgentBase):
    NAME, FAKE, MODEL = 'devin', FAKE_CLOUD, 'swe-2-1-max'

    def setUp(self):
        super().setUp()
        self.cconf = {'on': True, 'repos': ['acme/widgets'], 'version': 'devin-swe21-max'}
        self.conf = {'bin': str(self.bin), 'model': 'swe-2-1-max', 'repos': [str(self.e.repo)], 'max_min': 5, 'cloud': self.cconf}
        self.t.T['agents'] = {'devin': self.conf}
        self.t.github_slug = lambda repo: 'acme/widgets'   # 测试仓库的 origin 是本地的裸仓库，认成 GitHub 上的 acme/widgets
        os.environ['FCB_CLOUD_ORIGIN'] = str(self.e.base / 'proj.git')
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_CLOUD_ORIGIN', 'FCB_DEFAULT_VERSION', 'FCB_DEFAULT_PLATFORM', 'FCB_STICKY_VERSION', 'FCB_OVERAGE', 'FCB_ERR32001')])
        os.environ.pop('FCB_CHECK', None)

    def ops(self):
        f = Path(str(self.rec) + '.ops')
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def prompts(self): return [o for o in self.ops() if o['method'] == 'session/prompt']

    def tdir(self, t): return Path(self.e.inst) / 'state' / 'tasks' / str(t['id'])

    def kinds(self, t, kind): return [e for e in self.t.events(t['id']) if e['kind'] == kind]


class DevinCloudTest(CloudBase):
    def test_cloud_run_pulls_branch_back_and_verifies(self):
        """云端做完：分支拉回本机沙箱复验（验证命令本机再跑）、服务推分支；每次显式设三个选项；工作目录是空目录、不带实例守则；日志里没有发起人的姓名邮箱。"""
        t = self.go(thing='云端活')
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'devin', 'pass'), self.t.events(t['id']))
        self.assertEqual(t['dcloud']['slug'], 'acme/widgets'); self.assertIsNone(t.get('dcloud_why') or None)
        self.assertTrue((Path(t['worktree']) / 'ok.txt').exists(), '云端推的分支拉回了本机的工作树')
        self.assertTrue(self.published(t))
        c = self.calls()[0]
        self.assertIn('--cloud', c['argv']); self.assertTrue(c['cloud'])
        self.assertEqual(c['rules'].strip(), '', '实例守则不写进云端会话能读到的配置')
        self.assertTrue(c['cwd'].endswith('devin-cloud-cwd') and not os.listdir(c['cwd']), '云端会话的工作目录是空的')
        sets = {(o['configId'], o['value']) for o in self.ops() if o['method'] == 'session/set_config_option'}
        self.assertEqual(sets, {('devin_version', 'devin-swe21-max'), ('repos', 'acme/widgets')}, '版本每次都显式设；平台默认就是 linux 不用设；仓库设成这一个')
        self.assertIn('云端任务', self.prompts()[0]['text']); self.assertIn('origin/main', self.prompts()[0]['text'])
        self.assertNotIn('handback', self.prompts()[0]['text'], '云端没有 tasks.py，不教它交回命令')
        self.assertTrue(any('云端会话' in e['text'] for e in self.kinds(t, 'progress')), '任务事件里记了是云端')
        self.assertIn('云端会话', self.kinds(t, 'done')[-1]['text'])
        self.assertEqual(t['cloud_usage'], {'acu': 1.5, 'overage': 0.0})
        for f in self.tdir(t).rglob('*'):
            if f.is_file():
                txt = f.read_text(errors='replace')
                for s in PII: self.assertNotIn(s, txt, f'{f.name} 里有发起人的 {s}')
        self.assertIn('INFO user', (self.tdir(t) / 'devin-stderr.log').read_text(), 'Devin 的日志照存（只是去掉了姓名邮箱）')

    def test_version_is_set_explicitly_even_when_default_matches(self):
        """Devin 后台的默认智能体会变：就算会话开出来的 devin_version 已经是要的，也显式设一次，不靠默认。"""
        os.environ['FCB_DEFAULT_VERSION'] = 'devin-swe21-max'
        t = self.go(thing='默认一样')
        self.assertEqual(t['agent_out'], 'pass', self.t.events(t['id']))
        self.assertIn(('devin_version', 'devin-swe21-max'), [(o['configId'], o['value']) for o in self.ops() if o['method'] == 'session/set_config_option'])

    def test_review_task_uses_review_agent_posts_through_action_and_never_publishes(self):
        """评审任务（9.2）：本机跑 Devin 的只读评审智能体（--agent-type review）；交回的正文由服务用登记过的动作贴出去；不推分支、不建合并请求。"""
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True); out = self.e.work / 'gh.txt'
        (d / 'pr-review.json').write_text(json.dumps({'script': f'printf "%s|%s|" "$ACT_REPO" "$ACT_PR" > {out}; cat "$ACT_FILE" >> {out}', 'danger': '',
                                                      'params': {'repo': r'[\w.-]+/[\w.-]+', 'pr': '[0-9]{1,7}', 'file': r'/[\w./ -]{1,300}\.md'}}))
        os.environ['FCB_TEXT'] = '结论：没发现问题\n查了：边界、权限'; os.environ['FCB_MODE'] = 'ok'
        self.addCleanup(lambda: os.environ.pop('FCB_TEXT', None))
        x = self.e.task(agent='devin', agent_first='devin', model='swe-2-1-max', role='评审', thing='评审', agent_back={'model': 'sonnet', 'effort': 'high'},
                        review={'slug': 'acme/widgets', 'number': 7, 'head': 'a' * 40, 'from': '', 'key': 'acme/widgets#7', 'title': 't'})
        self.t.run(x['id']); t = self.t.load(x['id'])
        self.assertEqual((t['status'], t['agent']), ('done', 'devin'), self.t.events(x['id']))
        a = self.calls()[0]['argv']; self.assertEqual(a[a.index('--agent-type') + 1], 'review')
        self.assertTrue(out.read_text().startswith('acme/widgets|7|结论：没发现问题\n查了：边界、权限'), out.read_text())
        self.assertFalse(self.published(t), '评审任务不推分支'); self.assertNotIn('合并请求', self.kinds(t, 'done')[-1]['text'].split('评审意见')[0])

    def test_review_task_with_only_sandbox_scope_is_not_frozen_and_posts_after_owner_approval(self):
        """评审任务没有成员：Devin 开工时服务只为搭沙箱写一份空范围。它不被当成升级前的旧权限范围冻结（#129 复审）：
        任务记录带服务写的 scope_kind 和 box_scope，动作名单是空的；服务代贴评审意见不被这份空范围拦，登记成危险类时照常提权限请求，主人允许后贴；
        智能体自己经发件箱提的动作照旧被拒。"""
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True); out = self.e.work / 'gh.txt'
        (d / 'pr-review.json').write_text(json.dumps({'script': f'printf "%s|%s|" "$ACT_REPO" "$ACT_PR" > {out}; cat "$ACT_FILE" >> {out}', 'danger': '对外',
                                                      'params': {'repo': r'[\w.-]+/[\w.-]+', 'pr': '[0-9]{1,7}', 'file': r'/[\w./ -]{1,300}\.md'}}))
        os.environ['FCB_TEXT'] = '结论：没问题'; os.environ['FCB_MODE'] = 'ok'
        self.addCleanup(lambda: os.environ.pop('FCB_TEXT', None))
        x = self.e.task(agent='devin', agent_first='devin', model='swe-2-1-max', role='评审', thing='评审-危险动作', agent_back={'model': 'sonnet', 'effort': 'high'},
                        review={'slug': 'acme/widgets', 'number': 8, 'head': 'b' * 40, 'from': '', 'key': 'acme/widgets#8', 'title': 't'})
        self.t.run(x['id']); t = self.t.load(x['id'])
        self.assertEqual(t['status'], 'done', self.t.events(x['id']))
        self.assertEqual((t.get('scope_kind'), t.get('box_scope'), t.get('scope_legacy')), ('task', True, None), '沙箱的空范围由服务当场写明种类，不当成旧范围冻结')
        self.assertEqual(Path(t['scope']).name, 'scope.json'); self.assertFalse((self.tdir(t) / 'scope-legacy.json').exists())
        es = self.t.members.effective_scope(self.t._me(), t)
        self.assertEqual((es['restricted'], es['actions'], es['devices'], es['box_only']), (True, [], None, True), '只为搭沙箱的空范围：动作名单是空的，设备不带范围')
        self.assertFalse(out.exists(), '危险动作等主人定，没有直接贴')
        reqs = [r for r in self.t._mod('perms').load(self.t._me())['reqs'] if r['exec']['type'] == 'act']
        self.assertEqual(len(reqs), 1, '照常提了动作的权限请求'); pid = reqs[0]['id']
        self.assertIn(f'权限请求 {pid}', self.kinds(t, 'done')[-1].get('note') or '', '交回里写明在等主人定')
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):   # 智能体自己经发件箱提的动作：这种任务照旧按空范围拒
            self.t._outbox_do(t, {'op': 'act', 'name': 'pr-review', 'params': {'repo': 'acme/widgets', 'pr': '8', 'file': str(self.tdir(t) / 'review-comment.md')}})
        self.assertIn('允许一次', self.e.b.perm_command(self.e.ev(f'/allow {pid}'), f'/allow {pid}', True))
        self.assertTrue(out.exists(), '主人允许后贴出去了'); self.assertTrue(out.read_text().startswith('acme/widgets|8|结论：没问题'), out.read_text())

    def test_pre_upgrade_review_task_posts_through_approval_entry(self):
        """升级前派的没有成员的评审任务：开工时只带了沙箱空范围，任务记录没有 scope_kind（origin/main 的形状）。升级后不当成旧权限范围冻结，
        交回时代贴评审意见照 origin/main 走审批入口：登记成危险类就提权限请求，主人允许后贴出去（原先冻结成空名单后被“不在范围里”拦掉）。"""
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True); out = self.e.work / 'gh.txt'
        (d / 'pr-review.json').write_text(json.dumps({'script': f'printf "%s|%s|" "$ACT_REPO" "$ACT_PR" > {out}; cat "$ACT_FILE" >> {out}', 'danger': '对外',
                                                      'params': {'repo': r'[\w.-]+/[\w.-]+', 'pr': '[0-9]{1,7}', 'file': r'/[\w./ -]{1,300}\.md'}}))
        x = self.e.task(agent='devin', agent_first='devin', model='swe-2-1-max', role='评审', thing='升级前派的评审', agent_back={'model': 'sonnet', 'effort': 'high'},
                        review={'slug': 'acme/widgets', 'number': 9, 'head': 'c' * 40, 'from': '', 'key': 'acme/widgets#9', 'title': 't'})
        sp = self.tdir(x) / 'scope.json'; sp.write_text(json.dumps(self.t.BOX_SCOPE), encoding='utf-8')
        self.t.update(x['id'], scope=str(sp))   # origin/main 开工后留下的形状：只有 scope，没有 scope_kind、box_scope
        self.t.migrate()   # 服务启动时的那一步
        t = self.t.load(x['id'])
        self.assertEqual((t.get('scope_kind'), t.get('box_scope'), t.get('scope_legacy'), Path(t['scope']).name), ('task', True, None, 'scope.json'), '标记成沙箱空范围，没有冻结')
        self.assertFalse((self.tdir(t) / 'scope-legacy.json').exists())
        said = self.t._mod('review').post(self.t._me(), t, '结论：没发现问题')
        self.assertIn('权限请求 p', said); self.assertNotIn('没贴到', said)
        self.assertFalse(out.exists(), '危险动作等主人定，没有直接贴')
        reqs = [r for r in self.t._mod('perms').load(self.t._me())['reqs'] if r['exec']['type'] == 'act']
        self.assertEqual(len(reqs), 1, '照常提了动作的权限请求')
        self.e.b.perm_command(self.e.ev(f'/allow {reqs[0]["id"]}'), f'/allow {reqs[0]["id"]}', True)
        self.assertTrue(out.exists(), '主人允许后贴出去了'); self.assertTrue(out.read_text().startswith('acme/widgets|9|结论：没发现问题'), out.read_text())

    def test_fired_review_runs_on_pr_head_with_forced_tools_and_stays_on_devin(self):
        """9.4 第 1 条走一遍真入口：评审成员（Devin）收到合并请求事件，服务起的任务带强制的只读范围，工作区在合并请求的头上、评审智能体、不换成 Claude、不上云；
        意见由登记的动作发出，任务不推分支。"""
        tk, me, g = self.t, self.t._me(), lambda cwd, *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()
        self.cconf['repos'] = ['acme/widgets']   # 名单里列了也不上：评审任务本机跑
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = tk.members.command(me, 'member', dict(do='add', name='评审员', repo=str(self.e.repo), template='评审', agent='devin', intro='评合并请求', objective='只找真问题'), ctx); self.assertTrue(ok, msg)
        bare = self.e.base / 'proj.git'; g(self.e.base, 'clone', '-q', str(bare), 'prwork'); d = self.e.base / 'prwork'
        (d / 'new.txt').write_text('new'); g(d, 'add', '-A'); g(d, 'commit', '-qm', 'pr'); sha = g(d, 'rev-parse', 'HEAD'); g(d, 'push', '-q', 'origin', f'{sha}:refs/heads/tmp-pr')
        g(bare, 'update-ref', 'refs/pull/7/head', sha)
        payload = {'action': 'opened', 'number': 7, 'repository': {'full_name': 'acme/widgets'}, 'pull_request': {'number': 7, 'title': 't', 'user': {'login': 'dev1', 'type': 'User'}, 'head': {'sha': sha}, 'base': {'ref': 'main'}}}
        m = tk.members.get(me, '评审员')
        t = tk._mod('review').start(tk, m, tk._mod('review').pick(tk, m, 'pull_request', payload)[0], {'channel': 'feishu', 'chat_id': '', 'chat_type': 'p2p', 'message_id': '', 'key': ''}, 'wh:1')
        self.assertTrue(t, 'start 起了任务'); self.assertEqual(json.loads(Path(t['scope']).read_text())['tools'], ['Read', 'Grep', 'Glob'])
        os.environ['FCB_MODE'] = 'ok'; os.environ['FCB_TEXT'] = '没发现问题'; self.addCleanup(lambda: os.environ.pop('FCB_TEXT', None))
        stop = threading.Event()
        def drain():
            while not stop.wait(0.2): tk.outbox_drain(t['id'])
        th = threading.Thread(target=drain, daemon=True); th.start()
        tk.update(t['id'], status='running', _force=True)   # 调度器拉起时的状态
        try: tk.run(t['id'])
        finally: stop.set(); th.join()
        t = tk.load(t['id'])
        self.assertEqual((t['status'], t['agent']), ('done', 'devin'), tk.events(t['id'])); self.assertFalse(t.get('dcloud'), '没上云')
        a = self.calls()[0]['argv']; self.assertEqual(a[a.index('--agent-type') + 1], 'review'); self.assertNotIn('--cloud', a)
        self.assertTrue(subprocess.run(['git', '-C', t['worktree'], 'merge-base', '--is-ancestor', sha, 'HEAD']).returncode == 0, '工作区在合并请求的头上')
        self.assertFalse(self.published(t), '评审任务不推分支')

    def test_owner_notice_reaches_owner_dm_not_the_task_origin_chat(self):
        """要主人亲自办的通知（申请显卡要点同意、用到按需额度）：不管任务派自哪个聊天，直接私聊主人；不带 owner 的 notice 才跟着任务原来的聊天走。"""
        t = self.e.task(status='done', chat='oc_g', chat_type='group')
        self.t.event(t['id'], 'notice', 'GPU-LINK https://app.devin.ai/s/1 点同意', owner=True)
        self.e.tick()
        sent = [(json.loads(a), x) for k, a, x in self.e.sent if k == 'lark' and '+messages-send' in json.loads(a) and 'GPU-LINK' in x]
        self.assertEqual(len(sent), 1, self.e.sent)
        self.assertIn(self.e.b.OWNER_OPEN_ID, sent[0][0]); self.assertNotIn('oc_g', ' '.join(sent[0][0]), '没发到任务原来的群里')
        self.e.tick(); self.assertEqual(len([x for k, a, x in self.e.sent if 'GPU-LINK' in str(x)]), 1, '只发一次')

    def test_member_show_and_profile_tell_cloud(self):
        tk = self.t; me = tk._me()
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = tk.members.command(me, 'member', dict(do='add', name='Dee', repo=str(self.e.repo), agent='devin', line='云', intro='测试成员', objective='做事', cloud='on', **{'cloud-platform': 'macos'}), ctx)
        self.assertTrue(ok, msg)
        self.assertIn('云端：开；platform macos', tk.members.show(me, tk.members.get(me, 'Dee')))
        pf = tk.members.profile(me, 'Dee'); self.assertIn('云端机器上跑（macos）', pf); self.assertNotIn('Devin', pf); self.assertNotIn('Claude', pf)

    def test_profile_tells_cloud_when_only_the_global_switch_is_on(self):
        """9.4 第 5 条：云端靠总开关 tasks.agents.devin.cloud.on 打开（成员没写 cloud）时，档案和 member show 一样写明在云端跑、在哪个平台；
        成员自己写了 cloud.on 以它为准；任务本机跑的（评审成员、带范围的成员）和关着的不写。"""
        tk = self.t; me = tk._me()
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        for name, extra in (('Dee', {}), ('Eve', {'template': '评审'})):
            ok, msg = tk.members.command(me, 'member', dict(do='add', name=name, repo=str(self.e.repo), agent='devin', line='云-' + name, intro='测试成员', objective='做事', **extra), ctx); self.assertTrue(ok, msg)
        self.assertIsNone(tk.members.get(me, 'Dee').get('cloud'), '成员没写 cloud')
        self.cconf['platform'] = 'windows'
        pf = tk.members.profile(me, 'Dee'); self.assertIn('云端机器上跑（windows）', pf)
        self.assertIn('云端：开（实例总开关', tk.members.show(me, tk.members.get(me, 'Dee'))); self.assertIn('platform windows', tk.members.show(me, tk.members.get(me, 'Dee')))
        self.assertNotIn('云端机器上跑', tk.members.profile(me, 'Eve'), '评审成员的任务本机跑')
        self.cconf['on'] = False; self.assertNotIn('云端机器上跑', tk.members.profile(me, 'Dee')); self.cconf['on'] = True
        self.cconf['repos'] = ['acme/other']; self.assertNotIn('云端机器上跑', tk.members.profile(me, 'Dee'), '仓库不在主人列的名单里：任务本机跑，不写云端'); self.cconf['repos'] = ['acme/widgets']
        priv0 = tk.CFG.get('private'); self.addCleanup(tk.CFG.__setitem__, 'private', priv0); tk.CFG['private'] = {'paths': [str(self.e.repo)]}
        self.assertNotIn('云端机器上跑', tk.members.profile(me, 'Dee'), '私密路径里的仓库不上云'); tk.CFG['private'] = priv0
        ok, msg = tk.members.command(me, 'member', dict(do='set', name='Dee', cloud='off'), ctx); self.assertTrue(ok, msg)
        self.assertNotIn('云端机器上跑', tk.members.profile(me, 'Dee'), '成员自己写了关，以成员为准')
        TB.edit_member(tk, 'Dee', cloud=TB.DROP, perms={'tools': ['Read'], 'read': [], 'to': '主控'})
        self.assertNotIn('云端机器上跑', tk.members.profile(me, 'Dee'), '带范围的成员的任务不上云')

    def test_killed_client_still_scrubs_stderr(self):
        """服务掐掉小客户端（工具调用超限、超时、取消）时，Devin 日志照样去掉发起人的姓名邮箱：姓名先出现在 stderr 里、后来才在事件里认得也一样。"""
        self.conf['max_requests'] = 0
        t = self.go(thing='被掐')
        self.assertEqual(t['agent'], 'claude', self.t.events(t['id'])); self.assertIn('工具调用超过', t['agent_why'])
        for f in self.tdir(t).rglob('*'):
            if f.is_file():
                txt = f.read_text(errors='replace')
                for s in PII: self.assertNotIn(s, txt, f'{f.name} 里有发起人的 {s}')
        self.assertIn('INFO user', (self.tdir(t) / 'devin-stderr.log').read_text())

    def test_service_stop_sends_session_cancel_first(self):
        """云端会话关了终端也不停、照样计额度：服务停这一轮（这里是工具调用超限）时，小客户端先给 Devin 发 session/cancel 再退出。"""
        self.conf['max_requests'] = 0
        t = self.go('cancel', thing='要停')
        self.assertEqual(t['agent'], 'claude', self.t.events(t['id']))
        self.assertEqual([o for o in self.ops() if o['method'] == 'session/cancel'], [{'method': 'session/cancel', 'sessionId': 'devin-c1'}])

    def test_stderr_scrub_needs_scrub(self):
        """cloud_scrub 的单元：嵌套里的 sender、email 字段整个删，文字里的邮箱、已知姓名换掉；ASCII 姓名按词界，不误伤别的词。"""
        ag = self.t.agents
        names = set(); ag.cloud_names({'a': [{'_meta': {'x': {'initial_user_message': {'sender': {'name': 'Zhang Wei', 'email': 'a@b.co'}}}}}]}, names)
        self.assertEqual(names, {'Zhang Wei'})
        out = ag.cloud_scrub({'ev': 'text', 'text': 'Hi Zhang Wei, a@b.co; Zhang Weiss ok', 'x': [{'sender': {'name': 'Zhang Wei'}, 'keep': 1}]}, names)
        self.assertEqual(out, {'ev': 'text', 'text': 'Hi ***, ***; Zhang Weiss ok', 'x': [{'keep': 1}]})

    def test_not_on_list_or_off_runs_local(self):
        """没开、仓库不在主人列的名单里、带范围的任务、定时运行：一律本机跑，假 devin 看不到 --cloud；原因记在任务里。"""
        cases = [({'on': False}, ''), ({'repos': ['acme/other']}, '名单')]
        for patch, why in cases:
            with self.subTest(patch=patch):
                self.cconf.update(patch)
                t = self.go(thing='本机活' + str(patch))
                self.assertEqual((t['status'], t['agent_out'], t['dcloud']), ('done', 'pass', None), self.t.events(t['id']))
                self.assertIn(why, t.get('dcloud_why') or '')
                self.assertNotIn('--cloud', self.calls()[-1]['argv']); self.assertFalse(self.calls()[-1]['cloud'])
            self.cconf.update({'on': True, 'repos': ['acme/widgets']})
        plan = lambda **kw: self.t.dcloud_plan(dict(self.e.task(agent='devin', agent_first='devin', role='开发', model='swe-2-1-max', thing='判', **kw)))[1]
        self.assertIn('带范围', plan(scope='/x/scope.json')); self.assertIn('带范围', plan(schedule='s1'))
        self.assertIn('实例目录', plan(repo=str(self.e.inst)))
        self.assertIn('独立验收', plan(accept='验收单'))
        subprocess.run(['git', '-C', str(self.e.repo), 'branch', 'only-local'], check=True)
        self.assertIn('只在本机', plan(base_branch='only-local'), '开工基准没推上去：云端看不到，不上云')
        self.assertEqual(plan(), '', '什么都满足就上云（原因空）')

    def test_private_path_repo_never_goes_to_cloud_even_when_listed(self):
        """9.4 第 2 条：仓库路径在 private.paths 里（或是它的子目录、被私密正则匹配）的任务不上云，仓库列在名单里、云端开着也一样；原因记在任务里。"""
        priv0 = self.t.CFG.get('private')
        self.addCleanup(self.t.CFG.__setitem__, 'private', priv0)
        t0 = self.go(thing='先上云')
        self.assertEqual(t0['dcloud']['slug'], 'acme/widgets', '没列私密路径时照常上云（对照）')
        for name, paths in (('仓库本身', [str(self.e.repo)]), ('上级目录', [str(self.e.repo.parent)]), ('正则', [r'/proj\b'])):
            with self.subTest(name):
                self.t.CFG['private'] = {'paths': paths}
                t = self.go(thing='私密仓库' + name)
                self.assertEqual((t['status'], t['agent'], t['dcloud']), ('done', 'devin', None), self.t.events(t['id']))
                self.assertIn('私密路径', t.get('dcloud_why') or ''); self.assertNotIn('--cloud', self.calls()[-1]['argv']); self.assertFalse(self.calls()[-1]['cloud'])
        self.t.CFG['private'] = {'paths': [str(self.e.repo.parent / 'elsewhere')]}
        self.assertEqual(self.t.dcloud_plan(dict(self.e.task(agent='devin', agent_first='devin', role='开发', model='swe-2-1-max', thing='判')))[1], '', '别处的私密路径不碍事')

    def test_member_switch_and_allowlist_only_narrows(self):
        """成员的 cloud.on 决定开不开；能上云的仓库以配置里主人列的为准，成员写的只能收窄；成员自己不能改。"""
        tk = self.t; me = tk._me()
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        cmd = lambda **kw: tk.members.command(me, 'member', dict(kw), ctx)
        self.cconf['on'] = False
        ok, msg = cmd(do='add', name='Dee', repo=str(self.e.repo), agent='devin', line='云', intro='测试成员', objective='做事', cloud='on', **{'cloud-platform': 'windows', 'cloud-repos': 'acme/widgets,evil/x'})
        self.assertTrue(ok, msg)
        self.assertEqual(tk.members.get(me, 'Dee')['cloud'], {'on': True, 'platform': 'windows', 'repos': ['acme/widgets', 'evil/x']})
        t = self.e.task(agent='devin', agent_first='devin', role='开发', model='swe-2-1-max', member='Dee', thing='云')
        c, why = tk.dcloud_plan(t)
        self.assertEqual((c['platform'], c['repos'], why), ('windows', ['acme/widgets'], ''), '成员开了就上；evil/x 不在主人的名单里，没用')
        self.cconf['repos'] = []
        self.assertIn('名单', tk.dcloud_plan(t)[1], '主人名单空了：成员写了也不上')
        for kw, bad in (({'cloud-version': 'devin-swe21-lightning-high'}, '极速'), ({'cloud-version': 'devin-free-for-teams'}, '免费'), ({'cloud-platform': 'beos'}, '平台'), ({'cloud-repos': 'nonsense'}, 'owner/name')):
            ok, msg = cmd(do='set', name='Dee', **kw); self.assertFalse(ok); self.assertIn(bad, msg)
        c2, err = tk.members._cloud_of(tk, {'cloud': 'off'}, 'devin', {'caller': 'Dee'}); self.assertEqual((c2, err), (None, '云端会话只由主人开：成员不能给自己或下级设 cloud'))
        ok, msg = cmd(do='add', name='Cla', repo=str(self.e.repo), agent='claude', line='X', intro='i', objective='o', cloud='on'); self.assertFalse(ok); self.assertIn('Devin', msg)

    def test_lightning_free_and_unlisted_versions_refused_before_prompt_and_handed_over_to_claude(self):
        """极速档、免费档、不在配置名单里的档（成员自己写的也算）：不起 devin、不发提示，换 Claude 做完；原因写在任务里。
        成员没有已批的项目外权限，它的任务照交接链走；有权限范围的成员任务才不跨智能体（test_members.HandOverTest）。"""
        for ver, extra, why in (('devin-swe21-lightning-max', {'versions': ['devin-swe21-lightning-max']}, '极速'), ('devin-free-for-teams', {'versions': ['devin-free-for-teams']}, '免费'),
                                ('devin-2-5', {}, '名单')):
            with self.subTest(ver=ver):
                self.cconf.update(version=ver, **extra) if ver != 'devin-2-5' else self.cconf.update(version='devin-swe21-max', versions=['devin-swe21-max'])
                tid = self.e.task(agent='devin', agent_first='devin', role='开发', model='swe-2-1-max', verify='test -f ok.txt', agent_back={'model': 'sonnet', 'effort': 'high'}, thing='档' + ver)['id']
                if ver == 'devin-2-5':   # 成员想用的档不在名单里
                    self.t.update(tid, member='Dee'); self.t.members.save(self.t, dict(self.t.members.load(self.t), members={'Dee': {'name': 'Dee', 'status': 'active', 'agent': 'devin', 'repo': str(self.e.repo), 'project': 'proj', 'parent': '主人', 'cloud': {'on': True, 'version': 'devin-2-5'}}}))
                n0 = len(self.calls())
                self.t.run(tid)
                t = self.t.load(tid)
                self.assertEqual((t['status'], t['agent']), ('done', 'claude'), self.t.events(tid)); self.assertIn(why, t['agent_why'])
                if ver == 'devin-2-5': self.assertIn(ver, t['agent_why'], '判的是成员自己写的档')
                self.assertEqual(len(self.calls()), n0, 'devin 一次都没起'); self.assertEqual(self.prompts(), [], '提示一次都没发')
            self.cconf.pop('versions', None)

    def test_option_mismatch_after_open_means_no_prompt(self):
        """开会话后核对：设了以后实际的 devin_version 不对、平台不对、仓库不对，都不发提示（防花钱）；极速、免费档就算选项里有也不发。"""
        os.environ['FCB_STICKY_VERSION'] = '1'   # 假 devin 不理 devin_version 的设置，一直是默认的 devin-2-5
        t = self.go(thing='设不上')
        self.assertEqual(t['agent'], 'claude', self.t.events(t['id'])); self.assertIn('要的云端档是 devin-swe21-max，实际是 devin-2-5', t['agent_why'])
        self.assertEqual(self.prompts(), [])
        ag = self.t.agents; want = {'platform': 'linux', 'version': 'devin-swe21-max', 'repos': ['acme/widgets']}
        got = {'platform': 'linux', 'devin_version': 'devin-swe21-max', 'repos': 'acme/widgets', 'versions': ['devin-swe21-max']}
        self.assertEqual(ag.cloud_check(want, got), '')
        self.assertIn('平台', ag.cloud_check(want, dict(got, platform='windows')))
        self.assertIn('仓库', ag.cloud_check(want, dict(got, repos=['acme/widgets', 'acme/other']))); self.assertIn('仓库', ag.cloud_check(want, dict(got, repos='')))
        self.assertIn('极速', ag.cloud_check(want, dict(got, devin_version='devin-swe21-lightning-max')))
        self.assertIn('免费', ag.cloud_check(dict(want, version='devin-free-for-teams'), got))
        self.assertIn('不在', ag.cloud_check(want, dict(got, versions=['devin-2-5'])))

    def test_official_free_refusal_is_not_worked_around(self):
        """官方对云端免费模式回 -32001：不绕、不重试，这一轮算没跑成，换 Claude。"""
        os.environ['FCB_ERR32001'] = '1'
        t = self.go(thing='官方拒')
        self.assertEqual(t['agent'], 'claude', self.t.events(t['id'])); self.assertIn('is billed', t['agent_why'])
        self.assertEqual(len(self.prompts()), 1, '只发了一次提示，没有换个说法再试')

    def test_branch_missing_means_hand_over(self):
        """云端说做完了却没有推出任务分支：拉不回来，不算做完，换 Claude。"""
        t = self.go('nobranch', thing='没推分支')
        self.assertEqual(t['agent'], 'claude', self.t.events(t['id'])); self.assertIn('云端没有把分支', t['agent_why'])

    def test_gpu_request_tells_owner_and_reattaches(self):
        """云端任务要显卡：任务书先让它申请；申请出 permission_request，服务把会话链接发给主人点同意；同意后这次提示以 refusal 结束，
        服务用 session/load 重接，旧的 blocked（重放的历史）不算结束，等到重接后的 blocked 才收；结果照常拉回复验。"""
        self.cconf['gpu'] = True
        t = self.go('gpu', thing='显卡')
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'devin', 'pass'), self.t.events(t['id']))
        self.assertIn('request_gpu', self.prompts()[0]['text'])
        ns = self.kinds(t, 'notice')
        self.assertEqual(len(ns), 1); self.assertTrue(ns[0]['owner']); self.assertIn('https://app.devin.ai/sessions/abc123', ns[0]['text']); self.assertIn('同意', ns[0]['text'])
        self.assertEqual([c['method'] for c in self.calls()], ['session/new', 'session/load'], '同意后用 session/load 重接同一个会话')
        self.assertEqual(self.calls()[1]['sid'], 'devin-c1')
        self.assertEqual(len(self.prompts()), 1, '重接不再发提示')
        self.assertTrue((Path(t['worktree']) / 'ok.txt').exists())

    def test_reattach_timeout_sends_session_cancel_before_giving_up(self):
        """9.4 第 7 条：显卡同意后重接，等到超时还没看到结束的信号（blocked）：云端会话照样在跑、照样计额度，退出前先给 Devin 发 session/cancel，再报错。
        等待时间由环境变量 YB_DEVIN_REATTACH_S 调短（默认 30 分钟）。"""
        os.environ['YB_DEVIN_REATTACH_S'] = '2'; self.addCleanup(os.environ.pop, 'YB_DEVIN_REATTACH_S', None)
        self.cconf['gpu'] = True
        t = self.go('gpustuck', thing='显卡等不到')
        self.assertEqual([c['method'] for c in self.calls()], ['session/new', 'session/load'], '重接了一次')
        cancels = [o for o in self.ops() if o['method'] == 'session/cancel']
        self.assertEqual(cancels, [{'method': 'session/cancel', 'sessionId': 'devin-c1'}], '只发一次 session/cancel，会话号对')
        self.assertTrue(any('没等到结束的信号' in str(e) for e in self.t.events(t['id'])) or '没等到结束的信号' in (t.get('agent_why') or ''), (t.get('agent_why'), self.t.events(t['id'])))
        self.assertNotEqual(t.get('agent_out'), 'pass')

    def test_gpu_prompt_only_when_configured_and_refusal_without_gpu_is_trouble(self):
        """没开 gpu 不让它申请；不是显卡同意造成的 refusal 照旧算没正常结束。"""
        t = self.go(thing='无显卡')
        self.assertNotIn('request_gpu', self.prompts()[0]['text'])
        st = self.t.agents.DevinStream('m', '/x', 9, cloud={'platform': 'linux', 'version': 'v', 'repos': ['a/b']})
        st.feed({'ev': 'init', 'sid': 's', 'cloud': {'platform': 'linux', 'devin_version': 'v', 'repos': ['a/b'], 'versions': ['v']}})
        self.assertEqual(st.trouble, ''); st.feed({'ev': 'result', 'stop': 'refusal'}); self.assertIn('没正常结束', st.trouble)
        st = self.t.agents.DevinStream('swe-2-1-max', '/x', 9)
        st.feed({'ev': 'init', 'sid': 's', 'model': 'swe-2-1-medium', 'thought_level': 'max', 'speed': 'standard', 'models': ['swe-2-1-medium']}); st.feed({'ev': 'result', 'stop': 'blocked'})
        self.assertIn('没正常结束', st.trouble, '本机的 blocked 不是结束信号')

    def test_overage_warns_owner_and_usage_is_latest_not_summed(self):
        """事件里的 acuAmount、overageDollars 是累计值：记最新的；按需额度大于 0 时提醒主人一次。"""
        os.environ['FCB_OVERAGE'] = '2.5'
        t = self.go(thing='超额')
        self.assertEqual(t['cloud_usage'], {'acu': 1.5, 'overage': 2.5})
        ns = self.kinds(t, 'notice'); self.assertEqual(len(ns), 1); self.assertTrue(ns[0]['owner']); self.assertIn('2.50', ns[0]['text'])
        self.resume(t['id']) if hasattr(self, 'resume') else None
        self.assertIn('云端会话', self.t.agents.Devin(self.conf).usage(self.t._me())['note'] if self.bin.exists() else '云端会话')


assert FAKE_CLOUD.count(LOCAL_DONE) == 1, '假 devin 本机分支的收尾那一行找不到，夹具变了'


class CloudRepoRemoteTest(unittest.TestCase):
    """两家云端认哪些远端写法（Claude 例程能不能上、克隆地址；Devin 云端会话能不能上）：网络的几种写法都认成 GitHub；
    本地路径的仓库云端拿不到，不认（目录叫 …/github.com/<o>/<r> 的替身、file:// 写法都一样）。"""

    NETWORK = [('ssh://', 'ssh://git@github.com/acme/widgets.git'), ('大写 host', 'HTTPS://GITHUB.COM/acme/widgets.git'),
               ('带用户名', 'https://u:tok@github.com/acme/widgets.git'), ('带端口', 'https://github.com:443/acme/widgets.git')]
    LOCAL = [('本地替身', '{mirror}'), ('file://', 'file://{mirror}')]

    def setUp(self):
        def patch(c): c['tasks'].setdefault('agents', {})['devin'] = {'model': 'swe-2-1-max', 'repos': ['*'], 'cloud': {'on': True, 'repos': ['acme/widgets']}}
        self.e = A.Inst(self, patch); self.t = self.e.t
        self.t.CLOUD['environment_id'] = 'env_test'

    def repo(self, url):
        """一个本地仓库，远端写成 url，主干分支的远端引用已经在（不开网络也定得出开工基准）。"""
        p = self.e.base / ('remote-' + uuid.uuid4().hex[:8]); p.mkdir()
        def git(*a): return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=p, capture_output=True, text=True, check=True).stdout.strip()
        git('init', '-q', '-b', 'main'); (p / 'a.txt').write_text('x'); git('add', '.'); git('commit', '-qm', 'init')
        git('remote', 'add', 'origin', url); git('update-ref', 'refs/remotes/origin/main', git('rev-parse', 'HEAD'))
        return p

    def devin_task(self, repo): return dict(self.e.task(agent='devin', agent_first='devin', role='开发', model='swe-2-1-max', thing='判', repo=str(repo)))

    def test_network_remote_forms_go_to_both_clouds(self):
        for name, url in self.NETWORK:
            with self.subTest(name):
                repo = self.repo(url)
                self.assertEqual((self.t.cloud_ok(str(repo), True), self.t.cloud_clone_url(str(repo))), (None, 'https://github.com/acme/widgets'), 'Claude 云端')
                cfg, why = self.t.dcloud_plan(self.devin_task(repo))
                self.assertEqual((why, cfg and cfg['slug']), ('', 'acme/widgets'), 'Devin 云端')

    def test_local_path_repo_does_not_go_to_either_cloud(self):
        mirror = self.e.base / 'mirror' / 'github.com' / 'acme' / 'widgets'
        for name, url in self.LOCAL:
            with self.subTest(name):
                repo = self.repo(url.format(mirror=mirror))
                self.assertEqual((self.t.cloud_ok(str(repo), True), self.t.cloud_clone_url(str(repo))), ('云端只能拉 GitHub 仓库', ''), 'Claude 云端')
                self.assertEqual(self.t.dcloud_plan(self.devin_task(repo)), (None, '云端只能拉 GitHub 仓库'), 'Devin 云端')

    def test_old_task_brief_keeps_the_github_host_when_the_remote_is_not_recognized(self):
        """升级前记下的 dcloud 字典只有 slug（那时只可能是 GitHub）：仓库现在的远端认不出平台、目录已经不在，任务书照旧写 github.com/<slug>。"""
        mirror = self.e.base / 'mirror' / 'github.com' / 'acme' / 'widgets'
        old = {'id': 2, 'title': 'T', 'brief': 'B', 'branch': 'bot/2',
               'dcloud': {'platform': 'linux', 'version': 'v', 'repos': ['acme/widgets'], 'gpu': False, 'slug': 'acme/widgets', 'base': 'main'}}
        for name, repo in (('远端是本地替身', str(self.repo(str(mirror)))), ('目录已不在', str(self.e.base / '已不存在的仓库'))):
            with self.subTest(name):
                self.assertEqual(next(x for x in self.t.dcloud_prompt(dict(old, repo=repo), '').splitlines() if x.startswith('仓库')),
                                 '仓库：github.com/acme/widgets（云端自己克隆，这台机器上没有本机的任何文件，也没有 tasks.py 这类命令）')


class BoxedHostCliTest(CloudBase):
    """Devin 不进 bwrap：它的 exec 跑的命令、独立验收起的 Claude 会话都在主机上带着任务身份跑，走得到箱外的 tasks.py act。
    没有成员的任务只带开工时写的沙箱空范围（box_scope）：动作照 origin/main 按空范围拒（#129 第四轮审查）。"""
    FAKE = FAKE_CLOUD.replace(LOCAL_DONE, HOST_EXEC + LOCAL_DONE)

    def setUp(self):
        super().setUp()
        self.cconf['on'] = False   # 本机 Devin，不上云
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True)
        self.ran = self.e.work / 'ran.txt'
        (d / 'note.json').write_text(json.dumps({'script': f'echo NOTE >> {self.ran}', 'danger': ''}), encoding='utf-8')
        (d / 'post.json').write_text(json.dumps({'script': f'echo POST >> {self.ran}', 'danger': '对外'}), encoding='utf-8')

    def task(self, **kw):
        kw.setdefault('agent_back', {'model': 'sonnet', 'effort': 'high'})
        return self.e.task(agent='devin', agent_first='devin', model='swe-2-1-max', role='开发', verify='test -f ok.txt', **kw)

    def test_devin_exec_on_host_is_refused_like_origin_main(self):
        """无成员的 Devin 任务，exec 在主机上调 tasks.py act（不危险、危险，主人派、同事派）：都照 origin/main 按空范围拒，不执行、不提权限请求。"""
        rec = self.e.base / 'exec-rec.jsonl'
        os.environ['FCB_EXEC_REC'] = str(rec); self.addCleanup(os.environ.pop, 'FCB_EXEC_REC', None)
        self.addCleanup(os.environ.pop, 'FCB_EXEC', None)
        for owner, action in ((True, 'note'), (True, 'post'), (False, 'note')):
            with self.subTest(owner=owner, action=action):
                rec.write_text('', encoding='utf-8'); os.environ['FCB_EXEC'] = f'python3 {self.e.inst}/tasks.py act {action}'
                had = {r['id'] for r in self.t._mod('perms').load(self.t._me())['reqs']}
                x = self.task(thing=f'箱外命令行-{owner}-{action}', owner=owner)
                self.t.run(x['id']); t = self.t.load(x['id'])
                self.assertEqual((t['status'], t['agent'], t.get('box_scope')), ('done', 'devin', True), self.t.events(x['id']))
                rows = [json.loads(l) for l in rec.read_text(encoding='utf-8').splitlines()]
                self.assertEqual([(r['rc'], r['out'].strip()) for r in rows], [(1, f'动作 {action} 不在这个成员或定时任务的权限范围里')], rows)
                self.assertFalse(self.ran.exists(), '被拒的动作不该真的办了')
                self.assertEqual([r['id'] for r in self.t._mod('perms').load(self.t._me())['reqs'] if r['id'] not in had], [], '不提权限请求')

    def test_acceptance_session_on_host_is_refused_like_origin_main(self):
        """带独立验收的无成员 Devin 任务：run_accept 起的验收 Claude 会话不套 bwrap，带着任务身份在主机上跑。它调 tasks.py act 照 origin/main 拒。"""
        rec = self.e.base / 'act-rec.jsonl'
        os.environ['FCB_ACT_REC'] = str(rec); self.addCleanup(os.environ.pop, 'FCB_ACT_REC', None)
        (self.e.bin / 'claude').write_text(f'#!{sys.executable}\n' + ACCEPT_FAKE); (self.e.bin / 'claude').chmod(0o755)
        x = self.task(thing='带独立验收', accept=True)
        self.t.run(x['id']); t = self.t.load(x['id'])
        self.assertEqual((t['status'], t['agent'], t['agent_out']), ('done', 'devin', 'pass'), '验收会话是在 Devin 还带着任务的时候起的：' + str(self.t.events(x['id'])))
        self.assertTrue(rec.exists(), '独立验收的会话没起来')
        row = json.loads(rec.read_text(encoding='utf-8'))
        self.assertEqual((row['has_task_id'], row['state_is_mount']), (True, False), row)   # 在主机上（state 不是挂载点），带着任务身份
        self.assertEqual((row['rc'], row['out'].strip()), (1, '动作 note 不在这个成员或定时任务的权限范围里'), row)
        self.assertFalse(self.ran.exists(), '被拒的动作不该真的办了')


if __name__ == '__main__':
    unittest.main()
