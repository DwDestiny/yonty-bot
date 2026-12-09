"""底层智能体程序自动更新闭环的盲验收：只按 contract.md（agent-autoupdate，第 1–11、13、14 条和主幕僚裁定）写，不看实现。

约定和对应的测试：
1. 检测：每天只读地查已装版本和官方最新版，记 state/agents-versions.json；查不到保留上次结果；/agents check 只有主人能用（DetectionTest）。
2. 有新版私聊主人，同一版一次；没有官方查法的家不进闭环（DetectionTest）。
3. deps.json 写了独立目录装法、且这家没有任务在跑：服务自动开始；/agents update 走同一条路；忙时等；/updates off 只提醒（AutoUpdateTest）。
4. 新版装进自己的版本目录；装的时候在用的程序和主人终端里的程序不变，这家照常能派活（AutoUpdateTest）。
5. 装完按 probe 写明的步骤自测：版本号、help 参数、ACP initialize/session/new 和会话选项、生产路径的护栏自检；每步有结果和说明，任何一步不过或没做成都算没过（DrillProbeTest）。
6. 全过才换；换完再读版本，不是新版就退回上一版（AutoUpdateTest）。
7. 没过不换、不暂停；同一版只自动试一次，更新的版本照常再试（AutoUpdateTest）。
8. 没过私聊主人，带 /agents skip 家 和 /agents issue 家；skip 后这版不再提醒也不再自动试（FailureOptionsTest）。
9. 议题草稿存 state/agent-update-issues/家-版本.md 并发给主人；只写约定允许的公开事实，不写用户名、ID、凭据、私人路径、聊天和任务内容（IssueDraftTest）。
10. 主人在私聊回 /agents issue 家 send 才提交；没确认前提醒、定时、任务、智能体都不提交；没配仓库或 gh 不可用只留草稿（IssueSubmitTest）。
11. 没写独立目录装法的家不自动更新；/agents update 仍是原地更新、自检不过暂停派活（NoIsolatedUpdateTest）。
13. /upgrade 升完、新服务起来后，对每家装了的家跑适配自测并报告；只报告，不换、不暂停；没过给两个选项（PostUpgradeProbeTest）。
14. /agents drill 家 只有主人能用：对在用的版本自测，逐条报告，历史里标明演练，不装、不换、不改记录版本（DrillProbeTest）。

假设的入口（实现名字未知，按约定写最可能的，交主幕僚对）：
- 自动更新由 agent_updates.tick(cfg, agents_conf, tell, decide) 在例行检查后发现并启动；后台线程结束可用 agent_updates.join_background 等。
- 斜杠命令仍由 agent_updates.command(...) 和 bridge.service_command(ev) 进；running(name) 回这家在跑的任务名列表。
- deps.json 的 isolated 写法和安装命令不黑进测试：Pi 用 deps.json 里实现的官方 npm 装法，测试只把 npm、发布源和各家 CLI 换成假的。
- 议题提交用本机 gh；测试把假 gh 的绝对路径注入找程序的入口（PATH 末尾另放一个登了录的诱饵，碰到就红），任何机器上（CI 的 /usr/bin 里就有登了录的 gh）都碰不到真的。没看到 gh 时，实例配置 updates.issue_repo 决定要不要提交。
- 升级后的自测挂在新服务处理 state/upgrade.json 的最终回报那一下（bridge.upgrade_tick）。

Input:  test_accept_flow.Inst 的临时实例；PATH 里的 pi、npm、gh、devin、agy、zcode 和官方发布源都是假的；不联网，不跑真智能体
Output: unittest 结果
Pos:    tests/ 下的盲验收测试。断言只看状态文件、主人收到的回执、假程序日志和文件系统；不看实现源码
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402


PI_TEMPLATE = r'''#!/usr/bin/env python3
import json, os, sys, time
VER = '__VERSION__'
OLD = '__OLD__'
MODE = '__MODE__'
LOG = r'__PI_LOG__'
args = sys.argv[1:]
def rec():
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'bin': os.path.realpath(sys.argv[0]), 'argv': args, 'cwd': os.getcwd()}, ensure_ascii=False) + '\n')
rec()
seen = os.path.join(os.path.dirname(os.path.realpath(__file__)), '.pi-help-seen')
if '--version' in args:
    v = OLD if MODE == 'flip-after-help' and os.path.exists(seen) else VER
    print('pi ' + v)
    sys.exit(0)
if '--help' in args:
    if MODE == 'flip-after-help':
        open(seen, 'w').write('x')
    print('nothing' if MODE == 'bad-help' else '--agent-dir --session-dir --no-approve --tools --append-system-prompt')
    sys.exit(0)
if args[:1] == ['update'] or 'update' in args:
    print('in-place pi update should not be used for isolated updates')
    sys.exit(0)
print('pi ok')
'''

NPM_FAKE = r'''#!/usr/bin/env python3
import json, os, re, sys, time
D = __DATA__
args = sys.argv[1:]
def rd(name, default=''):
    p = os.path.join(D, name)
    return open(p, encoding='utf-8').read().strip() if os.path.exists(p) else default
def rec(**row):
    with open(os.path.join(D, 'npm.jsonl'), 'a', encoding='utf-8') as f:
        f.write(json.dumps(dict({'argv': args}, **row), ensure_ascii=False) + '\n')
rec()
if 'install' not in args:
    print('fake npm: only install is implemented')
    sys.exit(0)
mode = rd('npm-mode', 'ok')
if mode == 'fail':
    sys.stderr.write(rd('npm-fail-text', 'fake npm install failed') + '\n')
    sys.exit(3)
prefix = ''
for i, x in enumerate(args):
    if x == '--prefix' and i + 1 < len(args): prefix = args[i + 1]
    elif x.startswith('--prefix='): prefix = x.split('=', 1)[1]
if not prefix:
    rec(error='no-prefix')
    print('fake npm: no --prefix', file=sys.stderr)
    sys.exit(2)
if mode == 'slow':
    open(os.path.join(D, 'npm-started'), 'w').write('x')
    deadline = time.time() + 15
    while time.time() < deadline and not os.path.exists(os.path.join(D, 'npm-release')):
        time.sleep(0.05)
    if not os.path.exists(os.path.join(D, 'npm-release')):
        rec(error='slow-timeout')
        sys.exit(4)
spec = next((x for x in args if x.startswith('@')), '')
m = re.search(r'@(\d+\.\d+\.\d+)$', spec)
version = m.group(1) if m else rd('pi-new-version', '1.8.0')
old = rd('pi-old-version', '1.7.0')
pkg_mode = rd('pi-package-mode', 'good')
tpl = open(os.path.join(D, 'pi-template'), encoding='utf-8').read()
body = tpl.replace('__VERSION__', version).replace('__OLD__', old).replace('__MODE__', pkg_mode).replace('__PI_LOG__', os.path.join(D, 'pi-calls.jsonl'))
for sub in (('node_modules', '.bin'), ('bin',)):
    d = os.path.join(prefix, *sub)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, 'pi')
    open(p, 'w', encoding='utf-8').write(body)
    os.chmod(p, 0o755)
rec(installed=version, prefix=prefix)
print('added 1 package')
'''

GH_FAKE = r'''#!/usr/bin/env python3
import json, os, select, sys
D = __DATA__
args = sys.argv[1:]
stdin = sys.stdin.read() if not sys.stdin.isatty() and select.select([sys.stdin], [], [], 0)[0] else ''
row = {'argv': args, 'stdin': stdin}
if 'issue' in args and 'create' in args:
    body = ''
    for key in ('--body-file', '-F'):
        if key in args and args.index(key) + 1 < len(args):
            try: body = open(args[args.index(key) + 1], encoding='utf-8').read()
            except OSError: body = ''
    for key in ('--body', '-b'):
        if key in args and args.index(key) + 1 < len(args): body = args[args.index(key) + 1]
    row['body'] = body
    row['created'] = True
with open(os.path.join(D, 'gh.jsonl'), 'a', encoding='utf-8') as f:
    f.write(json.dumps(row, ensure_ascii=False) + '\n')
if args[:2] == ['auth', 'status']:
    print('Logged in to github.com')
    sys.exit(0)
if row.get('created'):
    print('https://example.invalid/issue/1')
    sys.exit(0)
sys.exit(0)
'''

AGY_TEMPLATE = r'''#!/usr/bin/env python3
import json, os, sys
D = __DATA__
args = sys.argv[1:]
def rd(name, default=''):
    p = os.path.join(D, name)
    return open(p, encoding='utf-8').read().strip() if os.path.exists(p) else default
with open(os.path.join(D, 'agy-calls.jsonl'), 'a', encoding='utf-8') as f:
    f.write(json.dumps({'argv': args, 'bin': os.path.realpath(sys.argv[0])}) + '\n')
if '--version' in args:
    print('agy ' + rd('agy-version', '1.5.25'))
    sys.exit(0)
if '--help' in args:
    print('nothing' if rd('agy-help', 'good') == 'bad' else '--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox')
    sys.exit(0)
if args[:1] == ['update']:
    open(os.path.join(D, 'agy-version'), 'w').write(rd('agy-new-version', '1.6.0'))
    print('updated')
    sys.exit(0)
if 'acp' in args:
    for line in sys.stdin:
        try: m = json.loads(line)
        except ValueError: continue
        with open(os.path.join(D, 'agy-calls.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'method': m.get('method'), 'id': m.get('id')}) + '\n')
        if m.get('method') == 'initialize': r = {'protocolVersion': 1}
        elif m.get('method') == 'session/new': r = {'sessionId': 's1', 'configOptions': [{'id': 'model'}, {'id': 'thought_level'}]}
        else: continue
        print(json.dumps({'jsonrpc': '2.0', 'id': m.get('id'), 'result': r}), flush=True)
    sys.exit(0)
print('agy ok')
'''

ZCODE_FAKE = '''#!/bin/sh\nif [ "$1" = "--version" ]; then echo zcode 0.16.9; else echo zcode ok; fi\n'''

DEVIN_ACP_FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
LOG = r'__DEVIN_LOG__'
args = sys.argv[1:]
def rec(**row):
    with open(LOG, 'a', encoding='utf-8') as f: f.write(json.dumps(row, ensure_ascii=False) + '\n')
rec(argv=args, bin=os.path.realpath(sys.argv[0]))
if '--version' in args: print('devin 3000.16.16'); sys.exit(0)
if '--help' in args: print('--model --thought_level --speed acp'); sys.exit(0)
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    rec(method=m.get('method'), id=m.get('id'))
    if m.get('method') == 'initialize': r = {'protocolVersion': 1}
    elif m.get('method') == 'session/new': r = {'sessionId': 's1', 'configOptions': [{'id': x} for x in ('model', 'thought_level', 'speed')]}
    else: continue
    print(json.dumps({'jsonrpc': '2.0', 'id': m.get('id'), 'result': r}), flush=True)
'''


class Base(TB.ProductThreadsCase):
    """每个用例一个临时实例：Pi 走 PATH 自动发现（bin 不写死，才能观察“服务用的那一份”有没有换）；外部边界全造假。"""

    def setUp(self):
        super().setUp()
        self.e = A.Inst(self)
        self.b, self.t, self.au = self.e.b, self.e.t, self.e.b.agent_updates
        self.data = Path(tempfile.mkdtemp(prefix='yb-acc-autoupd-'))
        self.addCleanup(lambda: shutil.rmtree(self.data, ignore_errors=True))
        (self.data / 'pi-template').write_text(PI_TEMPLATE, encoding='utf-8')
        self.make_pi(self.e.bin / 'pi', '1.7.0')
        self.make_npm()
        self.make_agy()
        (self.e.bin / 'zcode').write_text(ZCODE_FAKE, encoding='utf-8')
        (self.e.bin / 'zcode').chmod(0o755)
        self.make_devin()

        self.conf = {'pi': {'model': 'cheap/model-id', 'providers': {'cheap': {'baseUrl': 'http://127.0.0.1:9/v1', 'api': 'openai-completions', 'apiKey': '$CHEAP_API_KEY', 'models': [{'id': 'model-id', 'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}}]}}}}
        self.b.tasks.T['agents'] = self.conf
        self.latest = {'pi': '1.7.0', 'agy': '1.5.25', 'devin': '3000.16.16'}
        self.fetch_fail = set()
        self.fetched, self.told, self.decided, self.guard_calls = [], [], [], []
        self.running = {}
        self.au.fetch = self.fake_fetch
        self.b.updates.current = lambda tool: '2.1.337' if tool == 'claude' else ''
        self.b.updates.latest = lambda tool: ('2.1.337', '') if tool == 'claude' else ('', '')
        self.b.updates.rollback = lambda: ''
        self.guard_result = (True, '', False)
        self.au.guard_probe = self.fake_guard
        self.b.owner_say = self.tell
        self.meta = self.b.META

    def tell(self, text):
        self.told.append(text)
        return True

    def decide(self, kind, **kv):
        self.decided.append((kind, kv))

    def make_pi(self, path, version, mode='good', old='1.7.0'):
        body = PI_TEMPLATE.replace('__VERSION__', version).replace('__OLD__', old).replace('__MODE__', mode).replace('__PI_LOG__', str(self.data / 'pi-calls.jsonl') if hasattr(self, 'data') else '')
        Path(path).write_text(body, encoding='utf-8')
        os.chmod(path, 0o755)

    def make_npm(self):
        p = self.e.bin / 'npm'
        if p.exists() or p.is_symlink(): p.unlink()
        p.write_text(NPM_FAKE.replace('__DATA__', repr(str(self.data))), encoding='utf-8')
        p.chmod(0o755)

    def make_gh(self):
        p = self.e.bin / 'gh'
        p.write_text(GH_FAKE.replace('__DATA__', repr(str(self.data))), encoding='utf-8')
        p.chmod(0o755)
        return p

    def make_agy(self):
        p = self.e.bin / 'agy'
        p.write_text(AGY_TEMPLATE.replace('__DATA__', repr(str(self.data))), encoding='utf-8')
        p.chmod(0o755)

    def make_devin(self):
        p = self.e.bin / 'devin'
        p.write_text(DEVIN_ACP_FAKE.replace('__DEVIN_LOG__', str(self.data / 'devin-calls.jsonl')), encoding='utf-8')
        p.chmod(0o755)

    def fake_fetch(self, url):
        self.fetched.append(url)
        if any(x in url for x in self.fetch_fail): raise OSError('fake release source unreachable')
        if 'pi-coding-agent' in url: return {'version': self.latest['pi']}
        if 'antigravity' in url: return {'version': self.latest['agy']}
        if 'devin' in url: return {'version': self.latest['devin']}
        return {'version': '0.0.0'}

    def fake_guard(self, argv, flags, model, *args, **kw):
        self.guard_calls.append((list(argv), list(flags), model, kw))
        return self.guard_result

    def wait_bg(self, timeout=10):
        left = self.au.join_background(timeout)
        self.assertEqual([], left, '后台更新/检查线程该做完')

    def tick(self, enabled=True, wait=True):
        self.au.put_top(last=0)
        self.au.tick({'enabled': enabled}, self.conf, self.tell, self.decide)
        if wait: self.wait_bg()

    def cmd(self, text, owner=True, wait=True):
        out = self.au.command(text, self.conf, owner, lambda n: self.running.get(n, []), self.meta, self.tell, self.decide, tasks_conf=self.b.tasks.T)
        if wait: self.wait_bg()
        return out

    def service_cmd(self, text, sender=A.OWNER, chat_type='p2p', wait=True):
        out = self.b.service_command(self.e.ev(text, sender=sender, chat_type=chat_type, chat='oc_p' if chat_type == 'p2p' else 'oc_g'))
        if wait: self.wait_bg()
        return out

    def rows(self, name='pi'):
        return {r['name']: r for r in self.au.rows(self.conf)}.get(name, {})

    def hist(self, name='pi'):
        return [h for h in self.au.state().get('history', []) if h.get('agent') == name]

    def jsonl(self, name):
        p = self.data / name
        return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def npm_calls(self): return self.jsonl('npm.jsonl')
    def pi_calls(self): return self.jsonl('pi-calls.jsonl')
    def gh_calls(self): return self.jsonl('gh.jsonl')

    def npm_installs(self):
        return [r for r in self.npm_calls() if 'install' in r.get('argv', [])]

    def active_pi_version(self):
        return self.au.installed('pi', self.conf['pi'])

    def force_entries_without_isolated(self, name='agy'):
        """把这家 deps 项改成“只有原地 update、没有独立目录装法”：第 11 条管的就是这种输入。"""
        real = self.au.entries
        def entries():
            d = {k: dict(v) for k, v in real().items()}
            if name in d:
                d[name]['update'] = {'argv': ['update']}
                for key in list(d[name]):
                    if key not in ('agent', 'label', 'why', 'install', 'bin', 'latest', 'update', 'probe', 'note'):
                        d[name].pop(key, None)
            return d
        self.au.entries = entries

    def fail_pi_update(self, mode='bad-help', version='1.8.0'):
        self.latest['pi'] = version
        (self.data / 'pi-package-mode').write_text(mode, encoding='utf-8')
        self.tick()
        self.assertTrue(self.npm_installs(), '前提：这版确实开始装进独立目录')
        self.assertTrue(self.hist('pi'), '前提：这次尝试进了更新历史')

    def sensitive_failure_text(self):
        markers = [
            '小王', A.OWNER, A.MATE, 'oc_secret_group', str(self.e.work / 'secret'),
            'SECRET-TOKEN', 'SECRET-CHAT-CONTENT', 'SECRET-TASK-BRIEF', str(self.e.inst),
        ]
        return '装包失败：' + ' '.join(markers), markers


class DetectionTest(Base):
    def test_check_records_versions_without_installing_and_zcode_only_reports_installed(self):
        """1、2：检测只读并记录；ZCode 没有官方查法，只报已装版本，不进新版闭环。"""
        self.conf['zcode'] = {'bin': str(self.e.bin / 'zcode'), 'model': 'm'}
        self.latest['pi'] = '1.8.0'
        self.au.check(self.conf, self.decide)
        pi, z = self.rows('pi'), self.rows('zcode')
        self.assertEqual('1.7.0', pi['installed'])
        self.assertEqual('1.8.0', pi['latest'])
        self.assertTrue(pi['new'])
        self.assertEqual('0.16.9', z['installed'])
        self.assertEqual('', z['latest'])
        self.assertFalse(z['new'])
        self.assertFalse(self.npm_calls(), '检测不装东西')
        bad = [r['argv'] for r in self.pi_calls() if r['argv'] not in (['--version'], ['--help'])]
        self.assertEqual([], bad, '检测只跑 --version/--help 这类只读调用')

    def test_unreachable_source_keeps_last_result_and_only_logs_a_decision(self):
        """1：发布源查不到不是错误；上次结果留着，只记一条决策日志。"""
        self.latest['pi'] = '1.8.0'
        self.au.check(self.conf, self.decide)
        self.fetch_fail.add('pi-coding-agent')
        before = dict(self.rows('pi'))
        self.au.check(self.conf, self.decide)
        after = self.rows('pi')
        self.assertEqual(before['installed'], after['installed'])
        self.assertEqual(before['latest'], after['latest'])
        kinds = [k for k, _ in self.decided]
        self.assertIn('Agent 最新版本查不到', kinds)
        self.assertEqual([], self.told, '查不到不给主人报错')

    def test_tick_checks_at_most_once_a_day(self):
        """1：例行 tick 一天查一次；同一天再来不重复查，过了一天再查。"""
        self.latest['pi'] = '1.8.0'
        self.tick()
        n = len(self.fetched)
        self.assertTrue(n, '前提：第一次例行检查查过发布源')
        self.au.tick({'enabled': True}, self.conf, self.tell, self.decide)
        self.wait_bg()
        self.assertEqual(n, len(self.fetched), '同一天例行 tick 又查了一遍')
        self.au.put_top(last=time.time() - 25 * 3600)
        self.au.tick({'enabled': True}, self.conf, self.tell, self.decide)
        self.wait_bg()
        self.assertGreater(len(self.fetched), n, '过了一天要再查')

    def test_updates_disabled_means_no_check_and_agents_check_is_owner_only(self):
        """1：updates.enabled 关了不查；/agents check 现在查，只有主人能用。"""
        self.latest['pi'] = '1.8.0'
        self.tick(enabled=False)
        self.assertEqual([], self.fetched)
        out = self.service_cmd('/agents check', sender=A.MATE)
        self.assertIsNotNone(out)
        self.assertIn('只有', out)
        self.assertEqual([], self.fetched)
        out = self.service_cmd('/agents check', sender=A.OWNER)
        self.assertIsNotNone(out)
        self.assertTrue(self.fetched, '主人发 /agents check 要现在查')

    def test_new_version_message_once_and_zcode_not_in_closed_loop(self):
        """2：有新版私聊主人，同一版只一次，写清哪家从哪版到哪版；ZCode 不进这条闭环。"""
        self.force_entries_without_isolated('agy')
        self.conf = {'agy': {'bin': str(self.e.bin / 'agy'), 'model': 'm'}, 'zcode': {'bin': str(self.e.bin / 'zcode'), 'model': 'm'}}
        self.b.tasks.T['agents'] = self.conf
        self.latest['agy'] = '1.6.0'
        self.tick()
        hits = [x for x in self.told if '1.5.25' in x and '1.6.0' in x]
        self.assertEqual(1, len(hits), self.told)
        self.assertRegex(hits[0], r'Antigravity|agy')
        self.assertNotIn('ZCode', hits[0])
        self.tick()
        self.assertEqual(1, len([x for x in self.told if '1.5.25' in x and '1.6.0' in x]), '同一版不再提醒')


class AutoUpdateTest(Base):
    def test_new_isolated_version_starts_automatically_when_idle(self):
        """3、4、5、6：有新版且这家空闲，服务不等主人命令就开始；装进独立目录，自测全过才换。"""
        self.latest['pi'] = '1.8.0'
        self.tick()
        installs = self.npm_installs()
        self.assertTrue(installs, '自动更新没有开始装')
        self.assertTrue(any('1.8.0' in json.dumps(x, ensure_ascii=False) for x in installs), '装的是发布源上的新版')
        self.assertFalse([r for r in self.pi_calls() if 'update' in r['argv']], '独立目录装法不能走原地 update')
        self.assertEqual('1.8.0', self.active_pi_version(), '自测全过后服务用的应换成新版')
        home_dir = self.e.home / '.local' / 'share' / 'yonty-bot' / 'pi' / '1.8.0'
        self.assertTrue(home_dir.is_dir(), '新版装进自己的版本目录')
        direct = self.au.run([str(self.e.bin / 'pi'), '--version'])[1]
        self.assertIn('1.7.0', direct, '主人终端/PATH 里原来那一份不被改掉')
        self.assertTrue(self.guard_calls, '适配自测要跑护栏这一步')
        self.assertTrue(self.hist('pi') and self.hist('pi')[-1].get('ok'), '成功要记更新历史')
        steps = self.hist('pi')[-1].get('steps') or []
        self.assertGreaterEqual(len(steps), 3, '更新历史要按第 5 条逐步记自测')
        blobs = [json.dumps(x, ensure_ascii=False).lower() for x in steps]
        for pat in (r'version|版本', r'help|参数', r'guard|护栏'):
            self.assertTrue(any(re.search(pat, x) for x in blobs), '自测历史缺一步：' + pat)
        self.assertTrue(all(x.get('ok') is True or x.get('status') in ('pass', 'passed', 'ok', '过') for x in steps), '全过才换')
        self.assertTrue(any('1.7.0' in x and '1.8.0' in x for x in self.told), '主人要收到从哪版换到哪版')

    def test_running_task_defers_start_then_manual_update_uses_same_isolated_path(self):
        """3：这家有任务在跑时不开始、不中断；跑完后再来。主人 /agents update 走同一条隔离装法。"""
        self.latest['pi'] = '1.8.0'
        running = self.e.task(agent='pi', status='running')
        ref = self.e.t.ref(running)
        self.assertIn(ref, self.b.agents_running('pi'), '前提：服务自己看得到这家有任务在跑')
        self.tick()
        self.assertFalse(self.npm_installs(), '有任务在跑就开始装了')
        self.assertFalse(self.hist('pi'), '没开始就不该记“试过”')
        self.e.t.update(running['id'], status='done', finished=time.time())
        self.assertNotIn(ref, self.b.agents_running('pi'), '前提：任务跑完后服务看得到这家空下来了')
        out = self.service_cmd('/agents update pi')
        self.assertIsNotNone(out)
        self.assertTrue(self.npm_installs(), '主人命令也该走独立目录装法')
        self.assertFalse([r for r in self.pi_calls() if 'update' in r['argv']])

    def test_updates_off_only_reminds_and_does_not_auto_start(self):
        """3：/updates off 之后仍提醒，但不自动开始。"""
        self.latest['pi'] = '1.8.0'
        off = self.service_cmd('/updates off')
        self.assertIsNotNone(off)
        self.tick()
        self.assertFalse(self.npm_installs(), '/updates off 之后自动装开始了')
        self.assertTrue(any('1.8.0' in x for x in self.told), '只提醒主人')

    def test_installing_does_not_change_active_binary_or_pause_dispatch(self):
        """4：还在装时，在用的那一份不变，这家照常能派活（不是“正在更新”）。"""
        self.latest['pi'] = '1.8.0'
        (self.data / 'npm-mode').write_text('slow', encoding='utf-8')
        self.au.put_top(last=0)
        self.au.tick({'enabled': True}, self.conf, self.tell, self.decide)
        deadline = time.time() + 5
        while time.time() < deadline and not (self.data / 'npm-started').exists(): time.sleep(0.02)
        self.assertTrue((self.data / 'npm-started').exists(), '前提：安装已经开始')
        self.assertEqual('1.7.0', self.active_pi_version(), '装到一半不能换掉在用的')
        self.assertEqual('', self.au.paused_why('pi'), '独立安装期间这家照常派活')
        (self.data / 'npm-release').write_text('x', encoding='utf-8')
        self.wait_bg()
        self.assertEqual('1.8.0', self.active_pi_version())

    def test_failed_probe_does_not_switch_or_pause_and_names_failed_step(self):
        """5、7、8：自测不过就不换、不暂停；历史写明哪一步没过；私聊带 skip/issue 两个命令。"""
        self.fail_pi_update('bad-help', '1.8.0')
        self.assertEqual('1.7.0', self.active_pi_version(), '不过不能换')
        self.assertEqual('', self.au.paused_why('pi'), '不过不能暂停派活')
        h = self.hist('pi')[-1]
        self.assertFalse(h.get('ok'), '没过要记失败')
        steps = h.get('steps') or []
        self.assertTrue(steps, '历史要逐步记自测')
        bad = [s for s in steps if s.get('ok') is False or s.get('status') in ('fail', 'failed', 'inconclusive', '没过', '没做成')]
        self.assertTrue(bad, '历史里要看得出哪一步没过')
        self.assertTrue(any(s.get('detail') or s.get('why') or s.get('note') for s in bad), '失败的这一步要有说明')
        text = '\n'.join(self.told)
        self.assertTrue('pi' in text.lower() or 'Pi' in text, '私聊要写明哪家')
        self.assertIn('/agents skip pi', text)
        self.assertIn('/agents issue pi', text)
        self.assertIn('1.8.0', text)
        self.assertRegex(text, r'help|参数|--agent-dir', '私聊要写明哪一步没过')

    def test_same_version_auto_tried_once_and_next_version_tries_again(self):
        """7：同一版只自动试一次；出了更新的版本照常再走一遍。"""
        self.fail_pi_update('bad-help', '1.8.0')
        n = len(self.npm_installs())
        self.tick(); self.tick()
        self.assertEqual(n, len(self.npm_installs()), '同一版不能自动重试')
        (self.data / 'pi-package-mode').write_text('good', encoding='utf-8')
        self.latest['pi'] = '1.8.1'
        self.tick()
        self.assertGreater(len(self.npm_installs()), n, '更新的版本要重新自动走一遍')
        self.assertEqual('1.8.1', self.active_pi_version())

    def test_success_keeps_previous_version_directory(self):
        """6：换到再下一版后，上一版目录留着；在用的才是最新版。"""
        self.latest['pi'] = '1.8.0'
        self.tick()
        self.assertEqual('1.8.0', self.active_pi_version())
        self.latest['pi'] = '1.8.1'
        self.tick()
        self.assertEqual('1.8.1', self.active_pi_version())
        base = self.e.home / '.local' / 'share' / 'yonty-bot' / 'pi'
        self.assertTrue((base / '1.8.0').is_dir(), '上一版目录要留着')
        self.assertTrue((base / '1.8.1').is_dir())

    def test_post_switch_version_mismatch_rolls_back(self):
        """6：换上以后再读 --version 不是新版，就退回上一版并告诉主人。"""
        self.latest['pi'] = '1.8.0'
        (self.data / 'pi-package-mode').write_text('flip-after-help', encoding='utf-8')
        self.tick()
        self.assertTrue(self.npm_installs())
        self.assertEqual('1.7.0', self.active_pi_version(), '换上后读不回新版要退回旧版')
        text = '\n'.join(self.told)
        self.assertTrue('退' in text or '回' in text or 'rollback' in text.lower(), text)
        self.assertIn('1.8.0', text)


class FailureOptionsTest(Base):
    def test_skip_stops_reminder_and_auto_retry_for_that_version_only(self):
        """8：/agents skip 后，这一版不再提醒也不再自动试；下一版不受影响。"""
        self.fail_pi_update('bad-help', '1.8.0')
        out = self.service_cmd('/agents skip pi')
        self.assertIsNotNone(out)
        before = len(self.npm_installs())
        told_before = len(self.told)
        self.tick(); self.tick()
        self.assertEqual(before, len(self.npm_installs()), 'skip 后同一版又自动试了')
        self.assertFalse(any('1.8.0' in x for x in self.told[told_before:]), 'skip 后同一版又提醒了')
        (self.data / 'pi-package-mode').write_text('good', encoding='utf-8')
        self.latest['pi'] = '1.8.1'
        self.tick()
        self.assertGreater(len(self.npm_installs()), before, 'skip 只挡这一版，不能挡下一版')

    def test_skip_and_issue_are_owner_only(self):
        """8：两个选项都是命令，只有主人能用。"""
        self.fail_pi_update('bad-help', '1.8.0')
        for cmd in ('/agents skip pi', '/agents issue pi'):
            out = self.service_cmd(cmd, sender=A.MATE)
            self.assertIsNotNone(out)
            self.assertIn('只有', out)
        self.assertFalse((self.e.inst / 'state' / 'agent-update-issues' / 'pi-1.8.0.md').exists(), '同事不能生成议题草稿')


class IssueDraftTest(Base):
    def fail_with_sensitive_output(self):
        text, markers = self.sensitive_failure_text()
        (self.data / 'npm-mode').write_text('fail', encoding='utf-8')
        (self.data / 'npm-fail-text').write_text(text, encoding='utf-8')
        self.latest['pi'] = '1.8.0'
        self.tick()
        self.assertTrue(self.npm_installs(), '前提：自动更新尝试过')
        return markers

    def test_issue_draft_is_markdown_in_state_sent_to_owner_and_contains_only_public_facts(self):
        """8、9：议题草稿是实例目录里的 Markdown 并发给主人；只含允许的事实，不含私人信息。"""
        markers = self.fail_with_sensitive_output()
        out = self.service_cmd('/agents issue pi')
        self.assertIsNotNone(out)
        p = self.e.inst / 'state' / 'agent-update-issues' / 'pi-1.8.0.md'
        self.assertTrue(p.is_file(), '草稿没存进约定路径')
        body = p.read_text(encoding='utf-8')
        sent_to_owner = [out or ''] + self.told
        self.assertTrue(any(body in x or p.name in x for x in sent_to_owner), '草稿要私聊发给主人')
        for need in ('pi', '1.7.0', '1.8.0', '/agents drill pi'):
            self.assertIn(need, body)
        self.assertRegex(body, r'(?i)(linux|darwin|windows|操作系统)')
        self.assertRegex(body, r'(?i)(x86_64|amd64|aarch64|arm64)')
        bot_version = self.b.META.get('version')
        self.assertTrue(bot_version, '前提：实例生成记录里有 Yonty Bot 版本')
        self.assertIn(bot_version, body, '草稿要写 Yonty Bot 版本')
        for secret in markers:
            self.assertNotIn(secret, body, '议题草稿不能带私人信息')


class IssueConfigTest(Base):
    def test_issue_repo_defaults_to_the_product_repo_in_generated_instances(self):
        """主幕僚裁定 2：updates.issue_repo 缺省是 DwDestiny/yonty-bot，写在模板配置里；用户可改可清空。"""
        cfg = json.loads((self.e.inst / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual('DwDestiny/yonty-bot', (cfg.get('updates') or {}).get('issue_repo'))


class IssueSubmitTest(Base):
    def setUp(self):
        super().setUp()
        cfg = json.loads((self.e.inst / 'config.json').read_text(encoding='utf-8'))
        cfg.setdefault('updates', {})['issue_repo'] = 'DwDestiny/yonty-bot'
        (self.e.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        # gh 只认这个用例放假的那一份（绝对路径，注入找程序的入口），没放就是没装：CI 的 /usr/bin 里就装着登了录的 gh，按名字找会找到它。
        # PATH 末尾另放一个“登了录的 gh”当诱饵：谁按名字找到它，它会留下记录
        fake, real_exe = self.e.bin / 'gh', self.au.exe
        self.au.exe = lambda prog: (str(fake) if fake.is_file() else '') if prog == 'gh' else real_exe(prog)
        self.decoy = Path(tempfile.mkdtemp(prefix='yb-acc-gh-decoy-')); self.addCleanup(lambda: shutil.rmtree(self.decoy, ignore_errors=True))
        (self.decoy / 'gh').write_text('#!/bin/sh\ntouch "' + str(self.decoy / 'called') + '"\necho "Logged in to github.com"\n', encoding='utf-8')
        (self.decoy / 'gh').chmod(0o755)
        path = os.environ['PATH']; os.environ['PATH'] = path + os.pathsep + str(self.decoy); self.addCleanup(os.environ.__setitem__, 'PATH', path)

    def tearDown(self):
        self.assertFalse((self.decoy / 'called').exists(), '测试碰到了机器上的 gh：只能用注入绝对路径的假 gh')
        super().tearDown()

    def prepare_issue(self):
        self.fail_pi_update('bad-help', '1.8.0')
        self.make_gh()
        self.service_cmd('/agents issue pi')
        p = self.e.inst / 'state' / 'agent-update-issues' / 'pi-1.8.0.md'
        self.assertTrue(p.is_file(), '前提：草稿已生成')
        return p

    def test_issue_is_not_submitted_before_owner_confirmation(self):
        """10：主人没回 send 前，草稿生成、提醒和例行 tick 都不能提交。"""
        self.prepare_issue()
        self.assertFalse([x for x in self.gh_calls() if x.get('created')], '生成草稿本身不能提交')
        self.tick()
        self.assertFalse([x for x in self.gh_calls() if x.get('created')], '例行检查/提醒不能替主人提交')

    def test_issue_send_submits_after_owner_confirms_in_private(self):
        """10：只有主人在私聊回 /agents issue 家 send 才提交到配置的仓库。"""
        p = self.prepare_issue()
        out = self.service_cmd('/agents issue pi send', sender=A.MATE)
        self.assertIsNotNone(out)
        self.assertFalse([x for x in self.gh_calls() if x.get('created')], '同事不能确认提交')
        out = self.service_cmd('/agents issue pi send', chat_type='group')
        self.assertIsNotNone(out)
        self.assertFalse([x for x in self.gh_calls() if x.get('created')], '群里不能确认提交')
        self.service_cmd('/agents issue pi send')
        made = [x for x in self.gh_calls() if x.get('created')]
        self.assertEqual(1, len(made), self.gh_calls())
        argv = ' '.join(made[0]['argv'])
        self.assertIn('issue', argv)
        self.assertIn('create', argv)
        self.assertTrue('DwDestiny/yonty-bot' in argv or '-R' in made[0]['argv'] or '--repo' in made[0]['argv'], '要提交到 updates.issue_repo')
        body = made[0].get('body') or made[0].get('stdin') or ''
        self.assertIn('1.8.0', body, '提交给 gh 的正文要是草稿内容')

    def test_empty_issue_repo_only_leaves_the_draft(self):
        """10：updates.issue_repo 清空时不提交，告诉主人自己贴；草稿还在。"""
        self.fail_pi_update('bad-help', '1.8.0')
        self.make_gh()
        cfg = json.loads((self.e.inst / 'config.json').read_text(encoding='utf-8'))
        cfg['updates']['issue_repo'] = ''
        (self.e.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.service_cmd('/agents issue pi')
        out = self.service_cmd('/agents issue pi send')
        self.assertIsNotNone(out)
        p = self.e.inst / 'state' / 'agent-update-issues' / 'pi-1.8.0.md'
        self.assertTrue(p.is_file())
        self.assertFalse([x for x in self.gh_calls() if x.get('created')], '没配仓库不能提交')
        self.assertRegex('\n'.join(self.told) + (out or ''), r'自己贴|手动|没有配|未配置|不能提交|没法提交')

    def test_missing_gh_only_leaves_the_draft(self):
        """主幕僚裁定 2：gh 没装或没登录时也不提交，说清自己贴；草稿还在。"""
        self.fail_pi_update('bad-help', '1.8.0')
        self.service_cmd('/agents issue pi')
        out = self.service_cmd('/agents issue pi send')
        self.assertIsNotNone(out)
        p = self.e.inst / 'state' / 'agent-update-issues' / 'pi-1.8.0.md'
        self.assertTrue(p.is_file())
        self.assertFalse(self.gh_calls(), '本机没有 gh 可用时不能提交')
        self.assertRegex('\n'.join(self.told) + (out or ''), r'gh|自己贴|手动|不能提交|没法提交|没登录')


class NoIsolatedUpdateTest(Base):
    def test_no_isolated_method_only_reminds_and_manual_inplace_failure_pauses(self):
        """11：deps 没写独立目录装法：不自动更新；主人命令仍原地更新，自检不过暂停派活。"""
        self.force_entries_without_isolated('agy')
        self.conf = {'agy': {'bin': str(self.e.bin / 'agy'), 'model': 'm'}}
        self.b.tasks.T['agents'] = self.conf
        self.latest['agy'] = '1.6.0'
        self.tick()
        agy_updates = [r for r in self.jsonl('agy-calls.jsonl') if r.get('argv', [''])[0:1] == ['update']]
        self.assertFalse(agy_updates, '没写独立目录装法的家不能自动更新')
        self.assertTrue(any('1.6.0' in x for x in self.told), '只提醒')
        (self.data / 'agy-help').write_text('bad', encoding='utf-8')
        self.cmd('/agents update agy')
        agy_updates = [r for r in self.jsonl('agy-calls.jsonl') if r.get('argv', [''])[0:1] == ['update']]
        self.assertTrue(agy_updates, '主人发 /agents update 仍走原来的原地更新')
        self.assertTrue(self.au.paused_why('agy'), '原地更新自检不过要暂停这家派活')


class DrillProbeTest(Base):
    def test_drill_reports_each_step_records_drill_and_changes_nothing(self):
        """14、5：演练对在用的版本逐步自测并报告；不装、不换、不改记录里的版本，历史标明演练。"""
        self.au.check(self.conf, self.decide)
        before = self.active_pi_version()
        self.assertEqual('1.7.0', self.rows('pi').get('installed'), '前提：检测已经记下在用的版本')
        out = self.cmd('/agents drill pi')
        self.assertIsNotNone(out)
        text = '\n'.join([out or ''] + self.told)
        for pat in (r'版本|version', r'help|参数|--agent-dir', r'护栏|guard'):
            self.assertRegex(text, pat)
        rows = self.hist('pi')
        self.assertTrue(rows, '演练要进更新历史')
        h = rows[-1]
        self.assertTrue(h.get('drill') or h.get('kind') == 'drill' or h.get('type') == 'drill', '历史要标明这是演练')
        steps = h.get('steps') or []
        self.assertGreaterEqual(len(steps), 2, '演练要逐步记录，不是只记一个总结果')
        for s in steps:
            self.assertTrue(s.get('step') or s.get('name'), '每一步要有名字')
            self.assertTrue('ok' in s or 'status' in s, '每一步要有过/不过/没做成')
        self.assertEqual(before, self.active_pi_version(), '演练不能换版本')
        self.assertEqual(before, self.rows('pi').get('installed'), '演练不能改记录里的版本')
        self.assertFalse(self.npm_installs(), '演练不能装东西')

    def test_drill_is_owner_only(self):
        """14：/agents drill 家 只有主人能用。"""
        out = self.service_cmd('/agents drill pi', sender=A.MATE)
        self.assertIsNotNone(out)
        self.assertIn('只有', out)
        self.assertFalse(self.pi_calls(), '同事发演练不能跑探针')

    def test_agy_acp_probe_uses_acp_session_options_then_production_guard_client(self):
        """5：transport 写了 acp 的 agy 也先握 ACP、核对会话选项，再走服务自己的 agy-acp 做护栏自检。"""
        self.conf = {'agy': {'bin': str(self.e.bin / 'agy'), 'model': 'm', 'transport': 'acp'}}
        self.b.tasks.T['agents'] = self.conf
        ok, why, pause = self.au.probe('agy', self.conf['agy'], self.conf)
        self.assertTrue(ok, why)
        methods = [r.get('method') for r in self.jsonl('agy-calls.jsonl') if r.get('method')]
        self.assertEqual(['initialize', 'session/new'], methods[:2], methods)
        self.assertTrue(self.guard_calls, 'agy ACP 也要跑护栏自检')
        argv, flags, model, kw = self.guard_calls[-1]
        joined = ' '.join(argv + flags)
        self.assertIn('agy-acp', joined)
        self.assertTrue(kw.get('acp'), 'agy ACP 的护栏探针要按 ACP 输入走')

    def test_devin_probe_uses_acp_session_options_then_production_guard_client(self):
        """5：走 ACP 的家要先 initialize、session/new 并核对选项；护栏自检走服务自己的 devin-acp，不另造测试客户端。"""
        self.conf = {'devin': {'model': 'm'}}
        self.b.tasks.T['agents'] = self.conf
        ok, why, pause = self.au.probe('devin', self.conf['devin'], self.conf)
        self.assertTrue(ok, why)
        methods = [r.get('method') for r in self.jsonl('devin-calls.jsonl') if r.get('method')]
        self.assertEqual(['initialize', 'session/new'], methods[:2], methods)
        self.assertTrue(self.guard_calls, 'Devin 也要跑护栏自检')
        argv, flags, model, kw = self.guard_calls[-1]
        joined = ' '.join(argv + flags)
        self.assertIn('devin-acp', joined)
        self.assertNotIn('agy-acp', joined)


class PostUpgradeProbeTest(Base):
    def write_upgrade_done(self):
        up = {
            'status': 'done', 'from': '5.2.0', 'to': '5.3.0', 'commit': 'abc123', 'requested': time.time(), 'updated': time.time(),
            'origin': {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_upgrade_done', 'sender_id': A.OWNER},
        }
        self.b.save(self.b.UPGRADE_FILE, up)

    def replies(self):
        return [c for a, _, c in self.e.sent if a == 'reply']

    def test_upgrade_done_probes_installed_agents_reports_only_and_failure_offers_options(self):
        """13：新服务起来后对每家装了的家跑适配自测；只报告，不换、不暂停；没过给 skip/issue。"""
        (self.e.bin / 'pi').write_text(PI_TEMPLATE.replace('__VERSION__', '1.7.0').replace('__OLD__', '1.7.0').replace('__MODE__', 'bad-help').replace('__PI_LOG__', str(self.data / 'pi-calls.jsonl')), encoding='utf-8')
        (self.e.bin / 'pi').chmod(0o755)
        self.au.check(self.conf, self.decide)
        self.write_upgrade_done()
        self.b.upgrade_tick()
        probe_text = lambda: '\n'.join(self.replies() + self.told)
        TB.wait_until(self, lambda: '/agents skip pi' in probe_text() and '/agents issue pi' in probe_text(),
                      msg='升级后的适配自测报告没等到')
        text = probe_text()
        self.assertTrue('升级好' in text or '升级' in text, '前提：升级结果本身要报告')
        self.assertTrue('pi' in text.lower() or 'Pi' in text, '报告里要有这家')
        self.assertRegex(text, r'help|参数|护栏|版本|自测|适配')
        self.assertIn('/agents skip pi', text)
        self.assertIn('/agents issue pi', text)
        self.assertEqual('1.7.0', self.active_pi_version(), '升级后的自测不能换版本')
        self.assertEqual('', self.au.paused_why('pi'), '升级后的自测不能暂停派活')
        self.assertFalse(self.npm_installs(), '升级后的自测不能装东西')


if __name__ == '__main__':
    unittest.main()
