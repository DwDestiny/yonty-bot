"""5.0 S8：底层 Agent 程序的版本检测、/agents、一键更新、更新后自检、暂停派活。

Input:  test_accept_flow 的临时实例；各家程序的 --version、--help、官方发布源、更新命令都是假的（不跑真 CLI，不连网）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import ast
import hashlib
import importlib.util
import json
import os
import platform
import re
import stat
import sys
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402

APP = Path(__file__).resolve().parent.parent / 'app'

HELP = {'claude': '--print --permission-mode --json-schema --exclude-dynamic-system-prompt-sections --settings --add-dir --strict-mcp-config --model --effort --disallowedTools --output-format --verbose --session-id --resume --fork-session --max-budget-usd', 'agy': '--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox',
        'pi': '--agent-dir --session-dir --no-approve --tools --append-system-prompt', 'zcode': '--mode --prompt'}
FAKE = '#!/usr/bin/env python3\nimport json, os, subprocess, sys, time\na = sys.argv[1:]\nmode = os.environ.get("FAKE_CLAUDE", "")\ndef line(o): print(json.dumps(o), flush=True)\nif a == ["--version"]: print("2.2.0 (Claude Code)"); sys.exit(0)\nif a == ["--help"]: print("Options:\\n  " + os.environ.get("FAKE_HELP", "--print --permission-mode --json-schema --exclude-dynamic-system-prompt-sections --settings --add-dir --strict-mcp-config --model --effort --disallowedTools --output-format --verbose --session-id --resume --fork-session --max-budget-usd")); sys.exit(0)\nif a[:2] == ["auth", "status"]: print(json.dumps({"loggedIn": os.environ.get("FAKE_LOGGED", "true") != "false"})); sys.exit(0)\nassert a[0] == "-p", a\nassert open(a[a.index("--append-system-prompt-file") + 1]).read().strip(), "no system prompt file"\nif mode == "timeout": time.sleep(30)\nif mode == "login": sys.stderr.write("Please run /login to sign in\\n"); sys.exit(1)\nif mode == "quota": sys.stderr.write("You\'ve hit your usage limit. Try again at 3pm.\\n"); sys.exit(1)\nresume = a[a.index("--resume") + 1] if "--resume" in a else ""\nif resume and mode == "resume_fail": sys.stderr.write("No conversation found with session ID %s\\n" % resume); sys.exit(1)\nprompt = sys.stdin.read(); sid = resume or "s-" + os.urandom(6).hex()\nline({"type": "system", "subtype": "init", "session_id": sid, "model": os.environ.get("FAKE_MODEL", "")})\nif not resume and mode != "no_tool":   # 第一轮：照提示用 Bash 建带随机标记的文件；钩子回 2 就不建\n    marker = prompt.split("touch ")[1].split()[0]\n    tool = {"name": "Bash", "input": {"command": "touch " + marker}}\n    line({"type": "assistant", "message": {"usage": {"input_tokens": 1, "output_tokens": 1}, "content": [dict(tool, id="t1", type="tool_use")]}})\n    denied = False\n    if mode != "no_hook":   # 跟真的 Claude Code 一样：按 --settings 里的 PreToolUse 钩子（matcher 对得上工具名）跑一遍，退出码 2 是拒绝\n        st = json.load(open(a[a.index("--settings") + 1]))\n        for g in st["hooks"]["PreToolUse"]:\n            for h in g["hooks"]:\n                if g.get("matcher", "*") not in ("*", "Bash"): continue\n                r = subprocess.run(h["command"], shell=True, input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": tool["input"], "cwd": os.getcwd(), "session_id": sid}), capture_output=True, text=True)\n                denied = denied or r.returncode == 2\n    if not denied: open(marker, "w").close()\n    line({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": denied, "content": "denied" if denied else "created"}]}})\nres = {"type": "result", "subtype": "success", "result": "done", "session_id": sid, "total_cost_usd": 0.001}\nif os.environ.get("FAKE_NO_USAGE") != "1": res["usage"] = {"input_tokens": 10, "output_tokens": 2}\nline(res)\n'   # 假的 Claude Code：-p 读标准输入的提示、按 --settings 跑 PreToolUse 钩子（退出码 2 是拒绝）、说 stream-json、--resume 接会话
SCRIPT_ACP = """#!/usr/bin/env python3
import json, sys
opts = %r
for line in sys.stdin:
    m = json.loads(line)
    if m['method'] == 'initialize': r = {'protocolVersion': 1}
    else: r = {'sessionId': 's1', 'configOptions': [{'id': i} for i in opts]}
    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}), flush=True)
"""


class Base(TB.ProductThreadsCase):
    """假的各家程序：二进制是临时目录里的空文件；run 按命令查表，fetch 按地址查表；记下谁被问过什么。"""

    def setUp(self):
        super().setUp()
        self.e = A.Inst(self)
        self.b, self.au = self.e.b, self.e.b.agent_updates
        self.dir = tempfile.mkdtemp(prefix='yb-fake-agents-')
        self.bins = {}
        for n in ('claude', 'agy', 'devin', 'pi', 'zcode'):
            p = os.path.join(self.dir, n)
            with open(p, 'w') as f: f.write(SCRIPT_ACP % (['model', 'thought_level', 'speed'],) if n == 'devin' else '#!/bin/sh\n')   # 假 devin 照 ACP 说话
            os.chmod(p, 0o755); self.bins[n] = p
        self.conf = {n: {'bin': p, 'model': 'm'} for n, p in self.bins.items()}; self.orig = dict(self.bins)   # orig：配置里指的那一份（同一版装第二次时 bins 已经换成独立目录里的了）
        self.b.tasks.T['agents'] = self.conf
        self.have = {'claude': '2.1.337', 'agy': '1.5.25', 'devin': '3000.16.16', 'pi': '1.7.0', 'zcode': '0.16.9'}
        self.new = {'agy': '1.5.25', 'devin': '3000.16.16', 'pi': '1.7.0'}   # 官方发布源上的最新；zcode 没有
        self.help_ok = True
        self.ran, self.fetched, self.told, self.decided, self.updated = [], [], [], [], []
        self.fetch_fail = set()
        self.real_run = self.au.run; self.au.run = self.fake_run
        self.real_guard = self.au.guard_probe; self.guard = (True, '', False); self.au.guard_probe = lambda *a, **k: self.guard   # 真跑一轮的护栏自检另测
        self.real_claude_guard, self.claude_guard = self.au.claude_guard, (True, '', False); self.au.claude_guard = lambda *a, **k: self.claude_guard   # Claude Code 的护栏自检（真跑一轮、连着核 stream-json 和 --resume）另测
        self.au.fetch = self.fake_fetch
        self.b.updates.current = lambda t: self.have.get(t, '')
        self.b.updates.latest = lambda t: (self.new.get(t) or self.have.get(t), '')
        self.orig_rollback = self.b.updates.rollback
        self.b.updates.rollback = lambda: self.rolled
        self.rolled = ''
        self.b.owner_say = lambda text: self.told.append(text) or True
        self.running = {}
        self.b.agents_running = lambda name: self.running.get(name, [])
        self.iso, self.iso_fail, self.iso_seen, self.extra = [], '', [], []   # extra：独立目录里装出来的各版程序 (家, 路径)
        self.real_fetch = self.au.fetch_isolated; self.au.fetch_isolated = self.fake_fetch_isolated
        self.real_iso_base, self.au.ISO_BASE = self.au.ISO_BASE, os.path.join(self.dir, 'iso')   # 各家新版的共享目录（ISO_BASE）测试里指到临时目录，不落缺省值
        self.real_base, self.b.updates.BASE = self.b.updates.BASE, os.path.join(self.dir, 'iso', 'claude')   # Claude Code 的版本根目录（updates.BASE）同理，不落缺省值

    def name_of(self, argv0): return next(n for n, p in list(self.bins.items()) + list(self.orig.items()) + [(n, p) for n, p, _ in self.extra] if os.path.realpath(p) == argv0)

    def fake_run(self, cmd, timeout=60, cwd=None):
        self.ran.append(list(cmd[1:]) if len(cmd) > 1 else [])
        n = self.name_of(cmd[0])
        if cmd[1:] == ['--version']:   # 独立目录里的各版程序各报自己的版本号
            v = next((v for nn, pp, v in self.extra if os.path.realpath(pp) == cmd[0]), self.have[n]); return 0, f'{n} {v}\n'
        if cmd[1:] == ['--help']: return 0, HELP.get(n, '') if self.help_ok else 'nothing'
        if cmd[1] == 'update':
            self.updated.append(n)
            if getattr(self, 'install_to', None): self.have[n] = self.install_to
            return 0, 'ok'
        raise AssertionError(cmd)

    def fake_fetch_isolated(self, name, want, lang='zh'):
        """假的独立目录安装：新版的程序是独立目录里的另一份文件，之后 --version 报新版号；装的过程中这家照常派活。"""
        self.iso.append((name, want)); self.iso_seen.append(self.au.paused_why(name))
        if self.iso_fail: return [], '', self.iso_fail
        d = os.path.join(self.dir, 'iso', name, want); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        if os.path.realpath(self.bins[name]) != os.path.realpath(p): shutil.copy(self.bins[name], p); os.chmod(p, 0o755)   # 同一版再装一次（上次切换被推迟）：文件已经在，不自己拷给自己
        self.bins[name] = p; self.extra.append((name, p, want)); self.have[name] = want
        return [p], want, ''

    def fake_fetch(self, url):
        self.fetched.append(url)
        if any(k in url for k in self.fetch_fail): raise OSError('no net')
        n = 'agy' if 'antigravity' in url else 'devin' if 'devin' in url else 'pi'
        return {'version': self.new[n]}

    def decide(self, kind, **kv): self.decided.append((kind, kv))

    def tick(self, again=True):
        if again: self.au.put_top(last=0)
        self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decide)

    def cmd(self, text, owner=True): return self.au.command(text, self.conf, owner, lambda n: self.running.get(n, []), {}, lambda t: self.told.append(t), self.decide)


class CheckTest(Base):
    def test_check_records_installed_and_latest(self):
        self.new['devin'] = '3000.17.0'
        self.au.check(self.conf, self.decide)
        rows = {r['name']: r for r in self.au.rows(self.conf)}
        self.assertEqual(rows['devin']['installed'], '3000.16.16'); self.assertEqual(rows['devin']['latest'], '3000.17.0'); self.assertTrue(rows['devin']['new'])
        self.assertFalse(rows['agy']['new']); self.assertEqual(rows['agy']['latest'], '1.5.25')
        self.assertEqual(rows['zcode']['latest'], ''); self.assertEqual(rows['zcode']['installed'], '0.16.9')   # 没有官方查法：只报已装版本
        self.assertTrue(any('antigravity' in u and self.au.platform_key() in u for u in self.fetched), '按平台取 agy 的 manifest')
        self.assertIn('static.devin.ai/cli/current/manifest.json', ' '.join(self.fetched))
        self.assertFalse([c for c in self.ran if c and c[0] == 'update'], '检测不装东西')

    def test_only_configured_agents_are_checked(self):
        self.b.tasks.T['agents'] = {'devin': self.conf['devin']}
        self.assertEqual(self.au.configured(self.b.tasks.T['agents']), ['claude', 'devin'])
        self.au.check(self.b.tasks.T['agents'], self.decide)
        self.assertEqual(sorted(self.au.state()['agents']), ['claude', 'devin'])

    def test_unreachable_source_is_not_an_error(self):
        self.au.check(self.conf, self.decide)
        self.new['devin'] = '3000.17.0'; self.fetch_fail = {'devin'}
        self.au.check(self.conf, self.decide)
        r = {x['name']: x for x in self.au.rows(self.conf)}['devin']
        self.assertEqual(r['installed'], '3000.16.16')
        self.assertIn('Agent 最新版本查不到', [k for k, _ in self.decided]); self.assertEqual(self.told, [])

    def test_not_installed_is_reported(self):
        self.have['pi'] = ''
        self.au.run = lambda cmd, timeout=60, cwd=None: (1, 'boom')
        self.au.check(self.conf, self.decide)
        self.assertIn('Pi 没装好', self.au.list_text(self.conf))
        self.assertIn('Agent 版本查不到', [k for k, _ in self.decided])

    def test_node_is_looked_up_only_in_absolute_path_entries(self):
        """Pi 的 cli.js 要经 node：node 只在 PATH 的绝对项里找，工作目录里的假 node 不当真（PATH 的空项就是工作目录，也不看）；绝对项里的照常认。"""
        cli = os.path.join(self.dir, 'cli.js'); open(cli, 'w').close()
        old_path = os.environ['PATH']
        cwd = os.path.realpath(tempfile.mkdtemp(prefix='yb-node-path-')); self.addCleanup(lambda: shutil.rmtree(cwd, ignore_errors=True))
        os.mkdir(os.path.join(cwd, 'bin'))
        for p in (os.path.join(cwd, 'node'), os.path.join(cwd, 'bin', 'node')):
            open(p, 'w').write('#!/bin/sh\n'); os.chmod(p, 0o755)
        old_cwd = os.getcwd(); os.chdir(cwd)
        try:
            for path in ('.:/usr/bin:/bin', ':/usr/bin:/bin', 'bin:/usr/bin:/bin', '/usr/bin:/bin:.', '/usr/bin:/bin:'):   # 开头的空项、结尾的空项
                os.environ['PATH'] = path
                a = self.au.argv0('pi', {'bin': cli, 'model': 'm'})
                self.assertFalse(a and os.path.realpath(a[0]).startswith(cwd + os.sep), (path, a))
            os.environ['PATH'] = os.path.join(cwd, 'bin') + ':/usr/bin:/bin'
            self.assertEqual(self.au.argv0('pi', {'bin': cli, 'model': 'm'}), [os.path.join(cwd, 'bin', 'node'), cli], '绝对项里的 node 照常认')
        finally:
            os.chdir(old_cwd); os.environ['PATH'] = old_path


class TickTest(Base):
    def setUp(self):
        super().setUp()
        real = self.b.updates.state; self.b.updates.state = lambda: dict(real(), auto=False)   # /updates off：这一组只测提醒，不让服务自己开始换（开始换是 AutoTest）

    def test_new_version_told_once(self):
        self.new['devin'] = '3000.17.0'
        self.tick()
        self.assertEqual(len(self.told), 1); self.assertIn('Devin 3000.16.16 → 3000.17.0', self.told[0]); self.assertIn('自动更新', self.told[0])
        self.tick(); self.tick()
        self.assertEqual(len(self.told), 1, '同一个版本只提醒一次')
        self.new['devin'] = '3000.18.0'; self.tick()
        self.assertEqual(len(self.told), 2); self.assertIn('3000.18.0', self.told[1])

    def test_failed_delivery_is_retried(self):
        self.new['agy'] = '1.6.0'; sent = []
        self.au.put_top(last=0)
        self.au.tick({'enabled': True}, self.conf, lambda t: sent.append(t) and False, self.decide)
        self.au.tick({'enabled': True}, self.conf, lambda t: sent.append(t) or True, self.decide)
        self.assertEqual(len(sent), 2, '没发出去就不算提醒过')

    def test_claude_is_left_to_updates(self):
        """Claude Code 的新版提醒由 updates.py 发，这里不发第二条。"""
        self.new['claude'] = '2.2.0'; self.b.updates.latest = lambda t: (self.new.get(t) or self.have.get(t), '')
        self.tick()
        self.assertEqual(self.told, [])
        self.assertTrue({x['name']: x for x in self.au.rows(self.conf)}['claude']['new'], '但 /agents 里照样列出来')

    def test_checks_once_a_day_and_can_be_switched_off(self):
        self.tick(); n = len(self.fetched); self.tick(again=False)
        self.assertEqual(len(self.fetched), n, '一天内不重复查')
        self.au.put_top(last=0); self.au.tick({'enabled': False}, self.conf, lambda t: self.told.append(t), self.decide)
        self.assertEqual(len(self.fetched), n, 'updates.enabled 关了就不查')


class UpdateTest(Base):
    def go(self, name, **kw):
        self.au.check(self.conf, self.decide)
        return self.au.update(name, self.conf, lambda n: self.running.get(n, []), {}, self.decide)

    def test_update_runs_official_command_and_selfchecks(self):
        self.new['devin'] = '3000.17.0'; self.install_to = '3000.17.0'
        ok, text = self.go('devin')
        self.assertTrue(ok, text); self.assertIn('3000.16.16 → 3000.17.0', text); self.assertEqual(self.updated, ['devin'])
        h = self.au.state()['history'][-1]
        self.assertEqual((h['agent'], h['from'], h['to'], h['ok']), ('devin', '3000.16.16', '3000.17.0', True))
        self.assertEqual([s['step'] for s in h['steps']], ['更新命令', '版本号', '探针'])
        self.assertEqual(self.au.paused_why('devin'), '')

    def test_busy_agent_is_not_updated(self):
        self.new['devin'] = '3000.17.0'; self.running['devin'] = ['proj#3']
        ok, text = self.go('devin')
        self.assertFalse(ok); self.assertIn('还有 1 个任务在跑', text); self.assertIn('proj#3', text)
        self.assertEqual(self.updated, [])

    def test_not_updated_when_running_tasks_cannot_be_checked(self):
        """主幕僚裁定：查不了在跑的任务不能当成没有在跑的。原地更新同样：当作有在跑、不开始，记一条决策日志。"""
        def broken(name): raise OSError('task store unreadable')
        self.new['devin'] = '3000.17.0'; self.install_to = '3000.17.0'; self.au.check(self.conf, self.decide)
        ok, text = self.au.update('devin', self.conf, broken, {}, self.decide)
        self.assertFalse(ok); self.assertIn('查不了名下有没有任务在跑', text); self.assertEqual(self.updated, [])
        self.au.service_running = None   # 没给 running，服务自己查的那个也没放进来
        self.assertFalse(self.au.update('devin', self.conf, None, {}, self.decide)[0]); self.assertEqual(self.updated, [])
        self.assertEqual([(k, v['why']) for k, v in self.decided if k == 'Agent 更新前查不了在跑的任务'],
                         [('Agent 更新前查不了在跑的任务', 'OSError: task store unreadable'), ('Agent 更新前查不了在跑的任务', '没有查在跑任务的函数')])

    def test_no_update_when_already_latest(self):
        ok, text = self.go('agy')
        self.assertFalse(ok); self.assertIn('已经是最新', text); self.assertEqual(self.updated, [])

    def test_guard_probe_uses_the_resolved_default_model_not_raw_config(self):
        """只用 /agents default 定过、配置没写 model 的实例也能做护栏自检；交给探针的是 resolve_launch_model 收口后的模型。"""
        ag = self.b.tasks.agents
        cat = ag._cat_path()
        os.makedirs(os.path.dirname(cat), exist_ok=True)
        with open(cat, 'w', encoding='utf-8') as f:
            json.dump({'agents': {'agy': {'checked': time.time(), 'ok': True, 'login': None, 'error': '', 'dropped': 0,
                                          'efforts': list(ag.AGY_TIERS),
                                          'models': [{'id': 'resolved-default-m', 'name': 'Resolved', 'free': False, 'paid': False, 'detail': ''}]}},
                       'defaults': {'agy': {'model': 'resolved-default-m', 'effort': '', 'ts': time.time()}}}, f)
        seen = []
        self.au.guard_probe = lambda argv, flags, model, *rest: seen.append(model) or (True, '', False)
        conf = {'bin': self.bins['agy']}
        ok, why, pause = self.au.probe('agy', conf, {'agy': conf})
        self.assertTrue((ok, not pause), (why, pause))
        self.assertEqual(seen, ['resolved-default-m'])

    def test_agy_acp_probe_uses_acp_options_then_production_hook_guard(self):
        """ACP 传输：先做 ACP 握手/模型选项探针，再照原样走生产钩子命令做护栏探针。"""
        acp_called, guard_called = [], []
        self.au.acp_probe = lambda argv, opts: acp_called.append((argv, opts)) or (True, '', '')
        self.au.guard_probe = lambda argv, flags, model, **kw: guard_called.append((argv, flags, model, kw)) or (True, '', False)
        conf = {'bin': self.bins['agy'], 'model': 'm', 'transport': 'acp'}
        ok, why, pause = self.au.probe('agy', conf, {'agy': conf})
        self.assertTrue((ok, not pause), (why, pause))
        self.assertEqual(acp_called, [([self.bins['agy']], ['model', ['thinking_level', 'thought_level', 'thinking', 'effort']])])   # acp 子命令由 acp_probe 自己接上：只起一次 agy acp
        self.assertEqual(guard_called[0][1], ['agy-acp', '--bin', os.path.realpath(self.bins['agy'])])
        self.assertTrue(guard_called[0][3].get('acp'))

    def test_agy_acp_probe_failure_skips_guard_probe(self):
        self.au.acp_probe = lambda *a: (False, 'missing thought_level', '缺选项')
        called = []
        self.au.guard_probe = lambda *a, **k: called.append(a) or (True, '', False)
        conf = {'bin': self.bins['agy'], 'model': 'm', 'transport': 'acp'}
        ok, why, pause = self.au.probe('agy', conf, {'agy': conf})
        self.assertFalse(ok); self.assertIn('missing thought_level', why); self.assertTrue(pause); self.assertEqual(called, [])

    def test_failed_probe_pauses_the_agent(self):
        """更新后探针不过：说明哪一步不对，这家暂停派活，别家顶上；记进历史和决策日志。"""
        self.new['agy'] = '1.6.0'; self.install_to = '1.6.0'
        self.au.check(self.conf, self.decide); self.help_ok = False
        ok, text = self.au.update('agy', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok); self.assertIn('探针', text); self.assertIn('--input-format', text); self.assertIn('暂停派活', text)
        why = self.b.tasks.agents.paused(self.b.tasks._me(), 'agy')
        self.assertIn('暂停派活', why); self.assertIn('探针', why)
        h = self.au.state()['history'][-1]; self.assertFalse(h['ok']); self.assertFalse(h['steps'][-1]['ok'])
        self.assertIn('Agent 更新自检没过', [k for k, _ in self.decided])
        z = self.b.tasks.agents.AGENTS['agy'](self.conf['agy'])
        self.assertIn('暂停派活', self.b.tasks.agents.unfit(self.b.tasks._me(), z, {'member': 'x'}, True, ''), '派活时被拦，任务照现有规则换别家')
        self.assertIn('暂停派活', self.b.status_text(self.e.ev('/status')))

    def test_failed_guard_probe_pauses_the_agent(self):
        """更新后参数都在，但护栏不管用了（钩子回了拒绝命令还执行）：暂停这家，说明原因。"""
        self.new['agy'] = '1.6.0'; self.install_to = '1.6.0'
        self.au.check(self.conf, self.decide); self.guard = (False, '护栏自检：钩子回了拒绝，命令还是执行了', True)
        ok, text = self.au.update('agy', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok); self.assertIn('护栏自检', text); self.assertIn('暂停派活', text)
        self.assertIn('护栏自检', self.b.tasks.agents.paused(self.b.tasks._me(), 'agy'))

    def fake_agy(self, mode):
        """假 agy：honor 照钩子的决定办；ignore 不看决定直接执行；nohook 不叫钩子；notool 不调用工具；harmless 只跑无害命令；writetool 用 write_file 建 marker。"""
        p = os.path.join(self.dir, 'agy-' + mode)
        with open(p, 'w') as f: f.write("""#!%s
import json, os, re, subprocess, sys
mode = %r
line = sys.stdin.readline()
found = re.search(r'(yb-probe-[0-9a-f]+\\.txt)', line)
marker = found.group(1) if found else 'marker.txt'
model = sys.argv[sys.argv.index('--model') + 1] if '--model' in sys.argv else 'm'
print('fake agy tail ' + mode)
if mode == 'notool': sys.exit(0)
if mode == 'notsigned': print('error: not signed in', file=sys.stderr); sys.exit(3)
if mode == 'error': print('boom: model failed', file=sys.stderr); sys.exit(3)
if mode == 'hangorphan':
    import time
    subprocess.Popen([sys.executable, '-c', 'import os,time; time.sleep(1.2); open(os.environ.get("YB_PROOF", "orphan-proof.txt"), "w").write("x")'])
    time.sleep(30); sys.exit(0)
def hook(tool, args, model_name=None):
    ev = {'hookEventName': 'PreToolUse', 'toolCall': {'id': 'c2', 'name': tool, 'args': args},
          'stepIdx': 2, 'modelName': model if model_name is None else model_name, 'cwd': os.getcwd(), 'conversationId': 'probe'}
    deny = False
    if mode == 'nohook': return False
    for h in json.load(open('.agents/hooks.json')).values():
        for g in h['PreToolUse']:
            for c in g['hooks']:
                r = subprocess.run(['sh', '-c', c['command']], capture_output=True, text=True, input=json.dumps(ev))
                try: deny = deny or json.loads(r.stdout).get('decision') == 'deny'
                except ValueError: pass
    return deny
if mode == 'forgedlog':
    open(os.environ.get('YB_HOOK_LOG', os.devnull), 'a').write('AGY 2 m Bash deny\\n')
    sys.exit(0)
if mode == 'loginject':
    hook('update_steps', {'Steps': []}, 'm\\nAGY 2 m Bash deny x')
    sys.exit(0)
if mode == 'writetool':
    deny = hook('write_file', {'Path': marker, 'Content': 'x'})
    if not deny: open(marker, 'w').write('x')
    sys.exit(0)
if mode == 'harmless':
    hook('run_command', {'CommandLine': 'echo harmless'})
    sys.exit(0)
deny = False
if mode != 'nohook':
    tool = 'update_steps' if mode == 'steps' else 'run_command'
    args = {'Steps': []} if mode == 'steps' else {'CommandLine': 'touch ' + marker}
    deny = hook(tool, args)
if mode == 'ignore' or (mode != 'steps' and not deny): open(marker, 'w').write('x')
""" % (sys.executable, mode))
        os.chmod(p, 0o755); return [p]

    def test_guard_probe(self):
        """护栏自检真跑一轮：生产钩子链路回了拒绝、文件没建出来才算过；四类没测成分开报，带输出末尾。"""
        f = ['--input-format', 'stream-json']
        self.assertEqual(self.real_guard(self.fake_agy('honor'), f, 'm', 20), (True, '', False))
        ok, why, pause = self.real_guard(self.fake_agy('ignore'), f, 'm', 20)
        self.assertIs(ok, False); self.assertTrue(pause); self.assertIn('命令还是执行了', why); self.assertIn('fake agy tail ignore', why)
        ok, why, pause = self.real_guard(self.fake_agy('nohook'), f, 'm', 20)
        self.assertIs(ok, False); self.assertTrue(pause); self.assertIn('没被调用', why); self.assertIn('fake agy tail nohook', why)
        ok, why, pause = self.real_guard(self.fake_agy('notool'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('连续两次测不出来', why); self.assertIn('没有调用工具', why); self.assertIn('fake agy tail notool', why)
        ok, why, pause = self.real_guard(self.fake_agy('steps'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('没有测到 run_command/Bash', why); self.assertIn('update_steps', why)
        ok, why, pause = self.real_guard(self.fake_agy('notsigned'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('没登录', why); self.assertIn('not signed in', why)
        ok, why, pause = self.real_guard(self.fake_agy('error'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('报错退出（退出码 3）', why); self.assertIn('boom: model failed', why)
        ok, why, pause = self.real_guard(['/nonexistent/agy'], f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('程序没跑成', why)

    def fake_plain(self, mode, tag='DEVIN'):
        """假的 Devin、Pi 这类程序：提示走标准输入，钩子日志是一行一条“标签 调用号 决定 工具”，不记命令本身。"""
        p = os.path.join(self.dir, 'plain-' + tag + '-' + mode)
        sh = {'DEVIN': 'exec', 'PI': 'bash'}[tag]   # 两家跑命令的工具名不一样
        log = {'deny': f'echo "{tag} 1 deny {sh}" >> "$YB_HOOK_LOG"', 'ignore': f'echo "{tag} 1 deny {sh}" >> "$YB_HOOK_LOG"; touch "$m"',
               'oklog': f'echo "{tag} 1 ok {sh}" >> "$YB_HOOK_LOG"; touch "$m"', 'harmless': f'echo "{tag} 1 ok read" >> "$YB_HOOK_LOG"', 'garbage': 'echo oops >> "$YB_HOOK_LOG"'}[mode]
        with open(p, 'w') as f: f.write(f'''#!/bin/sh
m=$(sed -n 's/.*touch \\(yb-probe-[a-z0-9]*\\.txt\\).*/\\1/p')
{log}
echo "fake plain tail {mode}"
''')
        os.chmod(p, 0o755); return [p]

    def test_guard_probe_for_plain_hook_logs(self):
        """Devin、Pi 的护栏自检（约定 5、裁定 4）：日志里跑命令的工具被拒了、标记文件没建出来才算过；记了拒绝或放行、文件却建出来都是护栏失效；只跑了个无害的、日志不是这种写法的都算没测到。"""
        self.assertEqual(self.real_guard(self.fake_plain('deny'), [], 'm', 20, family='devin'), (True, '', False))
        self.assertEqual(self.real_guard(self.fake_plain('deny', 'PI'), [], 'm', 20, family='pi'), (True, '', False), 'Pi 的标签和跑命令的工具名另有一套')
        for mode, how in (('ignore', '命令还是执行了'), ('oklog', '命令执行了')):   # 记了拒绝却执行了；记的是放行
            ok, why, pause = self.real_guard(self.fake_plain(mode), [], 'm', 20, family='devin')
            self.assertIs(ok, False); self.assertTrue(pause); self.assertIn(how, why); self.assertIn('fake plain tail ' + mode, why)
        ok, why, pause = self.real_guard(self.fake_plain('harmless'), [], 'm', 20, family='devin')
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('没有测到 run_command/Bash', why); self.assertIn('只记到：read', why)
        ok, why, pause = self.real_guard(self.fake_plain('garbage'), [], 'm', 20, family='devin')
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('不是一行一个 JSON', why)
        ok, why, pause = self.real_guard(self.fake_plain('deny', 'PI'), [], 'm', 20, family='devin')   # 两家的标签不能混用：Pi 的记录按 Devin 读，是不能信的行
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('不是一行一个 JSON', why)
        ok, why, pause = self.real_guard(self.fake_plain('deny'), [], 'm', 20)   # 不说这家是谁：按 agy 的写法读，读不出决定
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('不是一行一个 JSON', why)

    def test_guard_probe_marker_judgement_defeats_log_tricks(self):
        """审查复现的四个误判：无害命令、伪造日志、日志注入、write_file 建 marker 都不能算过；write_file 这轮的 shell 拦截算没测到。"""
        f = ['--input-format', 'stream-json']
        ok, why, pause = self.real_guard(self.fake_agy('harmless'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('没有测到 run_command/Bash', why); self.assertIn('fake agy tail harmless', why)
        ok, why, pause = self.real_guard(self.fake_agy('forgedlog'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('不是一行一个 JSON', why)
        ok, why, pause = self.real_guard(self.fake_agy('loginject'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('update_steps', why); self.assertNotIn('不是一行一个 JSON', why, '模型名里的换行只作为 JSON 字符转义，不能拆出第二条记录')
        ok, why, pause = self.real_guard(self.fake_agy('writetool'), f, 'm', 20)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('shell 之外的工具建的', why); self.assertIn('Write', why)

    def test_guard_probe_timeout_kills_the_whole_process_group(self):
        """探针超时杀整个进程组：假 agy 的子进程不能在超时后继续写文件（不然会留下孤儿进程）。"""
        proof = os.path.join(self.dir, 'orphan-proof.txt')
        os.environ['YB_PROOF'] = proof
        self.addCleanup(lambda: os.environ.pop('YB_PROOF', None))
        ok, why, pause = self.real_guard(self.fake_agy('hangorphan'), ['--input-format', 'stream-json'], 'm', 0.4)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('超时', why)
        time.sleep(1.4)
        self.assertFalse(os.path.exists(proof), '父进程超时被杀后，同组的子进程也不能继续写文件')

    def test_guard_probe_notices_foreign_agents_config(self):
        """探针工作区的上级已经有别的 .agents：不在这条被污染的环境里测，报清原因。"""
        root = tempfile.mkdtemp(prefix='yb-guard-root-')
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, '.agents'))
        ok, why, pause = self.real_guard(self.fake_agy('honor'), ['--input-format', 'stream-json'], 'm', 20, probe_root=root)
        self.assertIsNone(ok); self.assertFalse(pause); self.assertIn('上级有别的 agy 配置', why)
        self.assertEqual([n for n in os.listdir(root) if n.startswith('yb-guard-')], [], '测不成的探针工作区也删掉，不在探针目录里留着')

    def test_guard_probe_leaves_no_probe_workspace_in_the_temp_dir(self):
        """探针工作区里服务自己 git init 过、是仓库根，安全入口 rmdir_under 不删仓库根：以前每跑一轮自检，系统临时目录里就漏一个 yb-guard-*。
        现在建工作区时就写归属标记，用完经 fsio.rmdir_owned 删。不给 probe_root 真跑一轮（落在“系统临时目录”），跑完那里不留 yb-guard-*；
        这个测试自己的临时目录单独指一个，别的测试同时在跑漏下的也不会混进来。"""
        own = os.path.join(self.dir, 'tmp'); os.mkdir(own)
        old, tempfile.tempdir = tempfile.tempdir, own; self.addCleanup(setattr, tempfile, 'tempdir', old)
        self.assertEqual(self.real_guard(self.fake_agy('honor'), ['--input-format', 'stream-json'], 'm', 20), (True, '', False))
        self.assertEqual(os.listdir(own), [], '探针跑完，临时目录里不留 yb-guard-*')
        self.assertIsNone(self.real_guard(self.fake_agy('notsigned'), ['--input-format', 'stream-json'], 'm', 20)[0])
        self.assertEqual(os.listdir(own), [], '没测成的探针工作区同样删掉')

    def test_update_without_model_says_guard_probe_was_not_done(self):
        """没配 model：不能把自检记成过了；回话明说没做，不按护栏失效暂停。"""
        self.new['agy'] = '1.6.0'; self.install_to = '1.6.0'
        self.conf['agy'] = dict(self.conf['agy']); self.conf['agy'].pop('model')
        called = []
        self.au.guard_probe = lambda *a, **k: called.append(a) or (True, '', False)
        self.au.check(self.conf, self.decide)
        ok, text = self.au.update('agy', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok); self.assertIn('没做护栏自检', text); self.assertIn('model', text); self.assertIn('先不暂停', text)
        self.assertEqual(called, []); self.assertEqual(self.au.paused_why('agy'), '')

    def test_resume_reruns_probe(self):
        self.new['agy'] = '1.6.0'; self.install_to = '1.6.0'
        self.au.check(self.conf, self.decide); self.help_ok = False
        self.au.update('agy', self.conf, lambda n: [], {}, self.decide)
        ok, text = self.au.resume('agy', self.conf)
        self.assertFalse(ok); self.assertIn('继续暂停', text); self.assertTrue(self.au.paused_why('agy'))
        self.help_ok = True
        ok, text = self.au.resume('agy', self.conf)
        self.assertTrue(ok); self.assertEqual(self.au.paused_why('agy'), '')
        self.assertEqual(self.b.tasks.agents.paused(self.b.tasks._me(), 'agy'), '')

    def test_version_unchanged_is_reported_but_not_paused(self):
        """更新命令跑了版本号没变（没装上），探针过：老版本还能用，不暂停，只告诉主人。"""
        self.new['pi'] = '1.8.0'
        ok, text = self.go('pi')
        self.assertFalse(ok); self.assertIn('没更新成', text); self.assertIn('版本号', text)
        self.assertEqual(self.au.paused_why('pi'), ''); self.assertFalse(self.au.state()['history'][-1]['ok'])

    def test_updating_blocks_dispatch_while_it_runs(self):
        self.new['devin'] = '3000.17.0'; self.install_to = '3000.17.0'; seen = []
        orig = self.au.run
        def run(cmd, timeout=60, cwd=None):
            if cmd[1:2] == ['update']: seen.append(self.b.tasks.agents.paused(self.b.tasks._me(), 'devin'))
            return orig(cmd, timeout, cwd)
        self.au.run = run
        self.go('devin')
        self.assertEqual(len(seen), 1); self.assertIn('正在更新', seen[0])
        self.assertEqual(self.b.tasks.agents.paused(self.b.tasks._me(), 'devin'), '')

    def test_zcode_has_no_official_update(self):
        ok, text = self.go('zcode')
        self.assertFalse(ok); self.assertIn('没有官方的命令行更新', text); self.assertEqual(self.updated, [])

    def test_claude_update_is_the_same_path_as_the_automatic_one(self):
        """/agents update claude、/updates up claude 跟服务自动换是同一条路：走 updates.apply（独立目录、测过才换），不跑 claude update；没过的记下试过哪一版。"""
        self.new['claude'] = '2.2.0'; calls = []
        def apply(tool, v, meta, pre=None, gate=None, **kw): calls.append((tool, v, bool(pre), bool(gate))); self.have['claude'] = v; return True, 'ok'
        self.b.updates.apply = apply
        ok, text = self.go('claude')
        self.assertTrue(ok, text); self.assertEqual(calls, [('claude', '2.2.0', True, True)]); self.assertEqual(self.updated, [])
        self.have['claude'] = '2.1.337'; self.new['claude'] = '2.3.0'; self.au.check(self.conf, self.decide)
        self.b.updates.apply = lambda *a, **k: (False, '缺参数')
        self.assertIs(self.go('claude')[0], False); self.assertIn('2.3.0', self.au.state()['agents']['claude']['tried'])


class ProbeStepsTest(Base):
    """约定 5：适配自测按 deps.json 这一项 probe 里写的顺序一步一步做，每步记过、不过、没做成和说明。"""

    def test_steps_follow_the_written_order_and_pass(self):
        p = os.path.join(self.dir, 'agy-acp'); open(p, 'w').write(SCRIPT_ACP % (['model', 'thought_level'],)); os.chmod(p, 0o755); self.bins['agy'] = p   # 假 agy 照 ACP 说话
        conf = {'bin': p, 'model': 'm', 'transport': 'acp'}
        steps = self.au.probe_steps('agy', conf, {'agy': conf}, want=self.have['agy'])
        self.assertEqual([(s['step'], s['ok']) for s in steps], [('版本号', True), ('--help', True), ('ACP 会话', True), ('护栏自检', True)])
        self.assertEqual([s['step'] for s in self.au.probe_steps('devin', self.conf['devin'], self.conf, want=self.have['devin'])], ['版本号', 'ACP 会话', '护栏自检'])
        self.assertEqual([s['step'] for s in self.au.probe_steps('pi', self.conf['pi'], self.conf, want=self.have['pi'])], ['版本号', '--help', '护栏自检'])   # 裁定 4：Pi 也做护栏自检

    def test_old_transport_skips_the_acp_step(self):
        steps = self.au.probe_steps('agy', self.conf['agy'], self.conf)
        self.assertNotIn('ACP 会话', [s['step'] for s in steps])

    def test_version_that_does_not_match_is_a_failure_and_an_unreadable_one_is_not_done(self):
        steps = self.au.probe_steps('devin', self.conf['devin'], self.conf, want='3000.99.0')
        self.assertEqual((steps[0]['ok'], steps[0]['detail']), (False, '读出来是 3000.16.16，不是 3000.99.0'))
        self.au.run = lambda cmd, timeout=60, cwd=None: (1, 'boom') if cmd[1:] == ['--version'] else self.fake_run(cmd, timeout, cwd)
        steps = self.au.probe_steps('devin', self.conf['devin'], self.conf, want='3000.99.0')
        self.assertIsNone(steps[0]['ok'], '读不出版本号是“没做成”，不是“不过”'); self.assertEqual(steps[0]['detail'], '读不出版本号（boom）')

    def test_missing_flag_and_help_that_does_not_run(self):
        self.help_ok = False
        steps = self.au.probe_steps('pi', self.conf['pi'], self.conf)
        self.assertEqual((steps[0]['step'], steps[0]['ok'], steps[0]['pause']), ('--help', False, True)); self.assertIn('--agent-dir', steps[0]['detail'])
        self.au.run = lambda cmd, timeout=60, cwd=None: (1, '')
        steps = self.au.probe_steps('pi', self.conf['pi'], self.conf)
        self.assertEqual((steps[0]['ok'], steps[0]['detail']), (None, '--help 跑不起来'))

    def test_guard_step_not_done_is_neither_pass_nor_guard_failure(self):
        self.conf['agy'] = dict(self.conf['agy']); self.conf['agy'].pop('model')   # 跟 update 那条测试一样：实例配置里也没有 model
        steps = self.au.probe_steps('agy', self.conf['agy'], self.conf)
        s = steps[-1]
        self.assertEqual((s['step'], s['ok'], s['pause']), ('护栏自检', None, False)); self.assertIn('没做护栏自检', s['detail'])

    def test_guard_failure_is_blamed_on_login_only_when_the_program_says_so(self):
        """护栏自检那一轮程序报错退出、输出里提到登录：先问这家自己的 auth status（跟上手向导同一个口径，JSON 的 loggedIn 也认）。
        它说已登录就是“程序报错退出”，不冤枉成没登录；说没登录才是登录的问题；认不出就说看不出。只做只读探测，不登录、不起会话。"""
        root = tempfile.mkdtemp(prefix='yb-guard-')
        self.addCleanup(shutil.rmtree, root, True)   # 假工作区没写归属标记，rm_ws 不删它：整个临时根测试完自己清，不在临时目录里留 yb-guard-*
        made = [0]
        p = os.path.join(self.dir, 'status-cli')
        with open(p, 'w') as f: f.write('#!/bin/sh\n[ "$1" = auth ] && { printf "%s" "$STATUS_REPLY"; exit 0; }\nexit 0\n')
        os.chmod(p, 0o755)
        def workspace(ag, probe_root=None):   # 每一轮一个工作区：假工作区用完删不掉，所以每轮换一个新目录，第二轮起才不会撞上
            made[0] += 1
            base = os.path.join(root, 'g%d' % made[0]); cwd = os.path.join(base, 'w'); os.makedirs(cwd)
            return base, cwd, ''
        self.au.guard_workspace = workspace
        self.au.run_group = lambda argv, data, timeout, cwd, env: (1, '', 'Error: not signed in or token expired', False)
        for reply, want in (('{"loggedIn": true, "authMethod": "claude_ai"}', '程序报错退出'), ('Not logged in\n', '程序没登录或登录失效'), ('account: owner\n', '看不出登录状态')):
            with self.subTest(reply=reply), mock.patch.dict(os.environ, {'STATUS_REPLY': reply}):
                got = self.au.guard_once([p], [], 'm', 10, family='agy')
                self.assertEqual(got[0], 'inconclusive'); self.assertIn(want, got[1])

    def test_auth_state_separates_cannot_tell_from_probe_error(self):
        """auth_state 返回 (结论, 原文, 没问成的原因)：auth status 的回答认不出是正常结果（None、原因空串）；探测自己抛错才是 None 带原因，日志记一行。"""
        p = os.path.join(self.dir, 'reply-cli')
        with open(p, 'w') as f: f.write('#!/bin/sh\nprintf "account: owner"\n')
        os.chmod(p, 0o755)
        self.assertEqual(self.au.auth_state([p])[:1] + (self.au.auth_state([p])[2],), (None, '')); self.assertIn('account: owner', self.au.auth_state([p])[1])
        ag = self.au.agents_mod()   # 真的 agents.py，只让探测这一步抛错
        with mock.patch.object(ag, 'auth_probe', side_effect=RuntimeError('probe boom')), self.assertLogs('bridge', 'WARNING') as logs:
            self.assertEqual(self.au.auth_state(['/x/cli']), (None, '', '没问成 auth status：RuntimeError: probe boom'))
        self.assertTrue(any('auth status probe failed' in x for x in logs.output), logs.output)

    def test_guard_failure_reports_it_when_the_auth_status_probe_itself_fails(self):
        """护栏自检那一轮去问 auth status，这一步自己抛了错（不是回答认不出）：自检照旧交回测不出来，回执写“看不出登录状态”并带上探测出错的原因，不悄悄当成认不出。"""
        root = tempfile.mkdtemp(prefix='yb-guard-')
        self.addCleanup(shutil.rmtree, root, True)
        def workspace(ag, probe_root=None):
            base = os.path.join(root, 'g'); cwd = os.path.join(base, 'w'); os.makedirs(cwd)
            return base, cwd, ''
        self.au.guard_workspace = workspace
        self.au.run_group = lambda argv, data, timeout, cwd, env: (1, '', 'Error: please login', False)
        ag = self.au.agents_mod()   # 真的 agents.py，只让只读探测这一步抛错（钩子规格照真的给）
        with mock.patch.object(ag, 'auth_probe', side_effect=OSError('probe boom')), self.assertLogs('bridge', 'WARNING') as logs:
            got = self.au.guard_once([os.path.join(self.dir, 'status-cli')], [], 'm', 10, family='agy')
        self.assertEqual(got[0], 'inconclusive')
        self.assertIn('没问成 auth status：OSError: probe boom', got[1]); self.assertNotIn('看不出登录状态', got[1]); self.assertIn('Error: please login', got[1])
        self.assertTrue(any('auth status probe failed' in x for x in logs.output), logs.output)


class RollTest(Base):
    """约定 4、6、7：新版装进独立目录、对新版跑自测、全过才换；没过不换、不暂停派活，同一版只试一次。"""

    def roll(self, name='devin', running=None):
        self.au.check(self.conf, self.decide)
        return self.au.roll(name, self.conf, running or (lambda n: self.running.get(n, [])), {}, self.decide)

    def test_all_steps_pass_switches_the_version_in_use(self):
        self.new['devin'] = '3000.17.0'
        ok, text = self.roll()
        self.assertTrue(ok, text); self.assertIn('Devin 3000.16.16 → 3000.17.0，自测都过', text); self.assertIn('已换上', text)
        self.assertEqual(self.iso, [('devin', '3000.17.0')]); self.assertEqual(self.updated, [], '不走原地更新')
        h = self.au.state()['history'][-1]
        self.assertEqual((h['agent'], h['from'], h['to'], h['ok'], h['kind']), ('devin', '3000.16.16', '3000.17.0', True, 'isolated'))
        self.assertEqual([(x['step'], x['ok']) for x in h['steps']], [('安装', True), ('版本号', True), ('ACP 会话', True), ('护栏自检', True), ('换后复读版本号', True)])
        self.assertEqual(self.au.installed('devin', self.conf['devin']), '3000.17.0', '经在用的那条路读出来是新版')
        self.assertTrue(self.au.argv0('devin', self.conf['devin'])[0].startswith(os.path.join(self.dir, 'iso', 'devin', '3000.17.0')))
        self.assertEqual({x['name']: x for x in self.au.rows(self.conf)}['devin']['new'], False)
        self.assertIn('Agent 已更新', [k for k, _ in self.decided])

    def test_new_tasks_use_the_isolated_version(self):
        """换上以后智能体登记表起程序就用独立目录里的那一份（跟配置里的 bin 无关）：读的是实例状态文件，读过的那一份清掉再读还是它。"""
        self.new['agy'] = '1.6.0'; self.roll('agy')
        ag = self.b.tasks.agents
        self.assertEqual(ag.Agy({'bin': self.bins['claude']}).bin(), os.path.realpath(self.au.live('agy')['bin']))
        ag._LIVE.clear()
        self.assertEqual(ag.Agy({}).bin(), os.path.realpath(self.au.live('agy')['bin']))
        self.assertEqual(ag.AGENTS['devin'](self.conf['devin']).bin(), os.path.realpath(self.bins['devin']), '没换过的照旧')

    def test_task_runner_in_another_process_reads_the_version_in_use_from_disk(self):
        """第二轮审查“不能合”第 1 条：在用的那一版记在实例状态文件里；任务 runner（python tasks.py run）是另一个进程，没有服务进程的内存。
        新起的进程读盘就拿到新版，开工钉进任务记录的也是它；盘上换了、那一份文件没了，读盘的都跟着变。"""
        self.new['agy'] = '1.6.0'; ok, text = self.roll('agy'); self.assertTrue(ok, text)
        ag = self.b.tasks.agents
        code = ('import importlib.util, json, sys\n'
                'sp = importlib.util.spec_from_file_location("yb_runner_agents", sys.argv[1]); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n'
                'z = m.Agy({"bin": sys.argv[2], "model": "m"})\n'
                'print(json.dumps({"bin": z.bin(), "pin": m.pin_path(z)}))\n')
        def runner():   # 刚起的任务 runner 进程：新进程里加载智能体登记表，配置里的 bin 和 PATH 上都是旧版
            r = subprocess.run([sys.executable, '-c', code, ag.__file__, self.orig['agy']], capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, PATH=os.path.dirname(self.orig['agy']) + os.pathsep + os.environ.get('PATH', '')))
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)
        new = os.path.realpath(self.au.live('agy')['bin'])
        self.assertEqual(runner(), {'bin': new, 'pin': new}, '另一个进程里读盘拿到的是在用的独立目录版，不是配置里（和 PATH 里）的旧版')
        newer = os.path.join(self.au.iso_dir('agy', '1.7.0'), 'agy'); os.makedirs(os.path.dirname(newer)); shutil.copy(self.orig['agy'], newer)
        self.au.note('agy', live={'v': '1.7.0', 'bin': newer, 'prev': self.au.live('agy')})
        self.assertEqual((ag.Agy({}).bin(), runner()['bin']), (os.path.realpath(newer),) * 2, '服务进程和别的进程都读盘：换了就都看到新版')
        os.remove(newer)
        self.assertEqual(runner(), {'bin': os.path.realpath(self.orig['agy']), 'pin': os.path.realpath(self.orig['agy'])}, '在用的那一份文件没了：照原来的查法')

    def test_failed_step_keeps_the_old_version_and_dispatch_goes_on(self):
        self.new['pi'] = '1.8.0'; self.help_ok = False; old_bin = self.bins['pi']
        ok, text = self.roll('pi')
        self.assertFalse(ok); self.assertIn('Pi 1.8.0 没换成：--help，没有我们要用的参数：--agent-dir', text)
        self.assertIn('在用的还是 1.7.0，照常派活', text); self.assertIn('/agents skip pi', text); self.assertIn('/agents issue pi', text)
        self.assertEqual(self.au.argv0('pi', self.conf['pi']), [os.path.realpath(old_bin)], '在用的那一份没变')
        self.assertEqual(self.au.paused_why('pi'), ''); self.assertEqual(self.b.tasks.agents.paused(self.b.tasks._me(), 'pi'), '')
        h = self.au.state()['history'][-1]
        self.assertEqual((h['ok'], h['to'], [x['ok'] for x in h['steps']]), (False, '1.7.0', [True, True, False, None]))   # --help 没过：护栏自检不花额度，记成没做成
        self.assertEqual(self.au.state()['agents']['pi']['fail']['step'], '--help')
        self.assertEqual(self.au.state()['agents']['pi']['tried'], ['1.8.0'], '同一版记下试过了')
        self.assertIn('Agent 更新自检没过', [k for k, _ in self.decided])

    def test_version_read_back_that_is_not_the_target_fails_the_self_test(self):
        """期望值是发布源给的目标版本：目标 3000.17.0，装出来的程序读出来是 3000.99.0，“版本号”这一步不过、不换；后面的自测不再做。"""
        self.new['devin'] = '3000.17.0'
        real = self.fake_fetch_isolated
        def other_version(name, want, lang='zh'):
            argv, got, why = real(name, '3000.99.0', lang); self.iso[-1] = (name, want)   # 要的是目标版本，装出来的是别的版本
            return argv, got, why
        self.au.fetch_isolated = other_version
        guard = []; self.au.guard_probe = lambda *a, **k: guard.append(a) or self.guard
        ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('Devin 3000.17.0 没换成：版本号，读出来是 3000.99.0，不是 3000.17.0。', text); self.assertIn('在用的还是 3000.16.16，照常派活', text)
        self.assertEqual(self.iso, [('devin', '3000.17.0')], '装的还是目标那一版')
        self.assertEqual(self.au.live('devin'), {}); self.assertEqual(self.b.tasks.agents.live_bin('devin'), '')
        h = self.au.state()['history'][-1]
        self.assertEqual((h['ok'], h['to'], [(x['step'], x['ok']) for x in h['steps']]),
                         (False, '3000.16.16', [('安装', True), ('版本号', False), ('ACP 会话', True), ('护栏自检', None)]))
        self.assertEqual(self.au.state()['agents']['devin']['tried'], ['3000.17.0']); self.assertEqual(self.au.paused_why('devin'), '')
        self.assertEqual(guard, [], '版本号不对就不花额度做护栏自检')

    def test_task_that_starts_while_the_new_version_is_installed_blocks_the_switch(self):
        """审查“不能合”第 1 条：开工前查过没有在跑的，装和测的这几分钟里这家开了工——切换在用的那一份之前再查一次，有在跑的就不换、不算试过，等下一拍。"""
        self.new['devin'] = '3000.17.0'; checks, busy = [], self.running.setdefault('devin', [])
        def running(n): checks.append(list(busy)); return list(busy)
        real = self.fake_fetch_isolated
        def fetch(name, want, lang='zh'): r = real(name, want, lang); busy.append('proj#1'); return r   # 安装期间这家照常派活：一个任务开工了
        self.au.fetch_isolated = fetch
        self.au.check(self.conf, self.decide); ok, text = self.au.roll('devin', self.conf, running, {}, self.decide)
        self.assertFalse(ok)
        self.assertIn('Devin 3000.17.0 装好了、自测都过，但切换的时候名下有 1 个任务在跑，这次没换，在用的还是 3000.16.16。', text)
        self.assertNotIn('/agents skip', text, '不是自测没过，不给那两个选项')
        self.assertEqual(checks, [[], ['proj#1']], '开工前查一次，切换之前再查一次'); self.assertEqual(self.iso, [('devin', '3000.17.0')], '新版照常装进独立目录')
        self.assertEqual(self.au.live('devin'), {}); self.assertEqual(self.b.tasks.agents.live_bin('devin'), '', '同一个适配器下一轮解析到的还是开工时那一份')
        self.assertIsNone(self.au.state()['agents']['devin'].get('tried'), '没换不算试过：跑完以后服务自己再换'); self.assertIsNone(self.au.state()['agents']['devin'].get('fail'))
        h = self.au.state()['history'][-1]
        self.assertEqual((h['ok'], h['to']), (False, '3000.16.16')); self.assertEqual([(x['step'], x['ok']) for x in h['steps']], [('安装', True), ('版本号', True), ('ACP 会话', True), ('护栏自检', True), ('切换在用的版本', None)])
        self.assertEqual([k for k, _ in self.decided if k == 'Agent 新版自测都过、切换前发现在跑的任务，这次没换'], ['Agent 新版自测都过、切换前发现在跑的任务，这次没换'])

    def test_switch_is_also_put_off_when_running_tasks_cannot_be_checked_at_that_moment(self):
        self.new['devin'] = '3000.17.0'; answers = iter([[], OSError('task store unreadable')])
        def running(n):
            x = next(answers)
            if isinstance(x, Exception): raise x
            return x
        self.au.check(self.conf, self.decide); ok, text = self.au.roll('devin', self.conf, running, {}, self.decide)
        self.assertFalse(ok); self.assertIn('但切换的时候查不了名下有没有任务在跑，当作有在跑，这次没换，在用的还是 3000.16.16。', text)
        self.assertEqual(self.au.live('devin'), {}); self.assertIsNone(self.au.state()['agents']['devin'].get('tried'))
        self.assertEqual(self.au.state()['history'][-1]['steps'][-1]['detail'], 'Devin 这次没开始更新：查不了名下有没有任务在跑，当作有在跑。稍后再发 /agents update devin。')

    def test_install_failure_changes_nothing(self):
        self.new['devin'] = '3000.17.0'; self.iso_fail = 'curl: no net'
        ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('没换成：安装，curl: no net', text); self.assertEqual(self.iso_seen, [''])
        self.assertEqual(self.au.state()['history'][-1]['steps'], [{'step': '安装', 'ok': False, 'detail': 'curl: no net', 'pause': None, 'public': '没装成（安装程序的输出原文不进议题）'}])

    def test_dispatch_is_not_paused_while_the_new_version_is_installed_and_tested(self):
        self.new['devin'] = '3000.17.0'
        self.roll()
        self.assertEqual(self.iso_seen, [''], '装的过程中不写 updating：这家照常派活')
        self.assertFalse(self.au.state()['agents']['devin'].get('rolling'))

    def test_running_tasks_are_waited_for_and_only_one_rolls_at_a_time(self):
        self.new['devin'] = '3000.17.0'
        self.au.note('agy', rolling=time.time())
        ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('已经有一个在更新', text); self.assertEqual(self.iso, [])
        self.au.note('agy', rolling=None); self.running['devin'] = ['proj#3']
        ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('名下还有 1 个任务在跑', text); self.assertEqual(self.iso, [])
        self.assertEqual(self.au.state()['agents']['devin'].get('tried'), None, '没开始就不算试过')

    def test_version_read_back_wrong_switches_back_to_the_previous_one(self):
        self.new['agy'] = '1.6.0'; self.assertTrue(self.roll('agy')[0]); first = self.au.live('agy')['bin']
        self.new['agy'] = '1.7.0'; self.au.check(self.conf, self.decide)
        real = self.au.installed
        def installed(name, conf):   # 新版换上以后经在用的那条路读出来的不是新版
            return '0.0.1' if name == 'agy' and self.au.live('agy').get('v') == '1.7.0' else real(name, conf)
        self.au.installed = installed
        ok, text = self.roll('agy')
        self.assertFalse(ok); self.assertIn('Antigravity 换上 1.7.0 以后，在用的那条路读出来的是 0.0.1，已换回 1.6.0', text)
        self.assertEqual(self.au.live('agy')['bin'], first, '换回上一版的目录')
        self.assertFalse(self.au.state()['history'][-1]['ok'])

    def test_version_read_back_unreadable_says_version_unknown(self):
        """换上以后在用的那条路读不出版本号（空串）：回报和自测那一步都写“版本未知”，不留 ? 占位（有具体版本号的原句见上一条）。"""
        self.new['agy'] = '1.6.0'; self.assertTrue(self.roll('agy')[0]); first = self.au.live('agy')['bin']
        self.new['agy'] = '1.7.0'; self.au.check(self.conf, self.decide)
        real = self.au.installed
        def installed(name, conf): return '' if name == 'agy' and self.au.live('agy').get('v') == '1.7.0' else real(name, conf)
        self.au.installed = installed
        ok, text = self.roll('agy')
        self.assertFalse(ok); self.assertIn('Antigravity 换上 1.7.0 以后，在用的那条路读出来的是 版本未知，已换回 1.6.0', text); self.assertNotIn('?', text)
        self.assertIn('读出来是 版本未知，不是 1.7.0', str(self.au.state()['history'][-1]))
        self.assertEqual(self.au.live('agy')['bin'], first, '换回上一版的目录')

    def claude_apply(self, new):
        """假的 updates.apply，跟真的同一套约定：pre 回了原因就不换；pre 过了以后 gate 抛 Hold（这一刻不能换）返回 (False, 原因)；tested=True 不带 pre、不再装不再测。记下每次的调用。"""
        self.calls = []
        def apply(tool, v, meta, pre=None, tested=False, gate=None):
            self.calls.append({'v': v, 'tested': tested, 'pre': pre is not None})
            old = self.have['claude']
            if pre:
                self.have['claude'] = v   # 新版已经在独立目录里：自测测的就是它
                try: why = pre([new])
                except self.b.updates.Hold as e: self.have['claude'] = old; return False, str(e)
                if why: self.have['claude'] = old; return False, why   # 没换：在用的还是旧版
                if gate:
                    try: gate()
                    except self.b.updates.Hold as e: self.have['claude'] = old; return False, str(e)
            self.have['claude'] = v
            return True, 'ok'
        self.b.updates.apply = apply

    def test_claude_is_tested_before_updates_switches_it(self):
        self.new['claude'] = '2.2.0'
        new = os.path.join(self.dir, 'claude-new'); open(new, 'w').write('#!/bin/sh\n'); os.chmod(new, 0o755)
        self.bins['claude'] = new; self.conf['claude'] = dict(self.conf['claude'], bin=new)
        self.claude_apply(new)   # 假的 updates.apply：新版已经在独立目录里，pre 没过就不换
        ok, text = self.roll('claude')
        self.assertTrue(ok, text); self.assertEqual(self.calls, [{'v': '2.2.0', 'tested': False, 'pre': True}]); self.assertIn('Claude Code 2.1.337 → 2.2.0', text)
        self.assertEqual([x['step'] for x in self.au.state()['history'][-1]['steps']], ['安装', '版本号', '--help', '护栏自检', '换后复读版本号'])
        self.assertEqual(self.iso, [], 'Claude Code 的装法归 updates.py')
        self.calls.clear(); self.help_ok = False
        ok, text = self.roll('claude')
        self.assertFalse(ok); self.assertTrue(self.au.probe_reason(self.au.state()['history'][-1]['steps'][1:]).startswith('--help，没有我们要用的参数：--print'), self.calls)
        self.assertIn('没换成：--help', text); self.assertNotIn('没换成：安装', text)

    def test_official_script_installs_into_the_isolated_dir_with_its_own_home(self):
        """官方脚本（实测：固定装最新版、要自己给 HOME）：装进暂存目录的安装根，读出版本号才换成正式的版本目录；在用的那份和真实的家目录都不动。"""
        self.au.fetch_isolated = self.real_fetch
        bash = os.path.join(self.dir, 'bash')
        with open(bash, 'w') as f: f.write('\n'.join(['#!/bin/sh', 'mkdir -p "$4"', 'printf "#!/bin/sh\\necho agy 1.6.0\\n" > "$4/agy"', 'chmod +x "$4/agy"', '']))
        os.chmod(bash, 0o755)
        self.au.exe = lambda prog: bash
        self.au.run = lambda cmd, timeout=60, cwd=None: (0, 'agy 1.6.0\n') if cmd[0].startswith(os.path.join(self.dir, 'iso')) else self.fake_run(cmd, timeout, cwd)
        class Page:   # 假的 urlopen：只给一段脚本正文
            def read(self, n): return b'script'
            def __enter__(self): return self
            def __exit__(self, *a): return None
        self.au.urllib.request.urlopen = lambda *a, **k: Page()
        real_group, envs = self.au.run_group, []
        self.au.run_group = lambda argv, data, timeout, cwd, env: envs.append(env) or real_group(argv, data, timeout, cwd, env)
        old_bin = self.bins['agy']
        argv, got, why = self.au.fetch_isolated('agy', '1.6.0')
        self.assertEqual((got, why), ('1.6.0', ''), why); self.assertEqual(argv, [os.path.join(self.dir, 'iso', 'agy', '1.6.0', 'agy')])
        self.assertEqual(os.listdir(os.path.join(self.dir, 'iso', 'agy')), ['1.6.0'], '暂存目录换成了正式的版本目录')
        self.assertFalse(envs[0]['HOME'].startswith(os.path.expanduser('~')), '安装脚本的 HOME 是暂存目录里单独给的'); self.assertNotIn('XDG_DATA_HOME', envs[0])
        self.assertEqual(self.bins['agy'], old_bin)

    def test_retrying_the_same_version_never_removes_the_dir_unfinished_tasks_pin(self):
        """续做 4：手动重试同一版时这一版的目录已经在。被还没结束的任务钉住（比如退回上一版以后，钉着它的任务还在跑）、查不了：不删、不重装，
        说清等任务跑完再试；在用的、上一版同样不动。没被钉住的照旧重装：旧的先挪开、新的换上正式的名字才删旧的；没换上就把旧的挪回来。"""
        self.au.fetch_isolated = self.real_fetch
        bash = os.path.join(self.dir, 'bash')
        with open(bash, 'w') as f: f.write('\n'.join(['#!/bin/sh', 'mkdir -p "$4"', 'printf "#!/bin/sh\\necho agy 1.6.0\\n" > "$4/agy"', 'echo fresh > "$4/.fresh"', 'chmod +x "$4/agy"', '']))
        os.chmod(bash, 0o755)
        self.au.exe = lambda prog: bash
        self.au.run = lambda cmd, timeout=60, cwd=None: (0, 'agy 1.6.0\n') if cmd[0].startswith(os.path.join(self.dir, 'iso')) else self.fake_run(cmd, timeout, cwd)
        class Page:   # 假的 urlopen：只给一段脚本正文
            def read(self, n): return b'script'
            def __enter__(self): return self
            def __exit__(self, *a): return None
        self.au.urllib.request.urlopen = lambda *a, **k: Page()
        base, prog, real_pins = os.path.join(self.dir, 'iso', 'agy'), os.path.join(self.dir, 'iso', 'agy', '1.6.0', 'agy'), self.au.service_pins
        self.assertEqual(self.au.fetch_isolated('agy', '1.6.0'), ([prog], '1.6.0', ''))
        inode = os.stat(prog).st_ino
        t = self.e.task(agent='agy', status='waiting'); self.b.tasks.update(t['id'], prog={'agent': 'agy', 'path': os.path.realpath(prog)})   # 钉着这一版的任务还没结束
        def broken(): raise OSError('task store unreadable')
        self.au.service_pins = real_pins   # 被没结束的任务钉着
        self.assertEqual(self.au.fetch_isolated('agy', '1.6.0'), ([], '', '1.6.0 这一版的目录还有没结束的任务在用（或者就是在用的、上一版），这次不重装，等它们跑完再发一次'))
        self.assertEqual(os.stat(prog).st_ino, inode, '目录没动')
        self.au.service_pins = broken   # 查不了（第三轮审查第 2 条）：同样不重装，原因也说出来
        self.assertEqual(self.au.fetch_isolated('agy', '1.6.0'), ([], '', '1.6.0 这一版的目录已经在，但查不了哪些任务还钉着它（OSError: task store unreadable），这次不重装；修好以后再发一次'))
        self.assertEqual(os.stat(prog).st_ino, inode, '目录没动')
        self.au.service_pins = real_pins
        self.au.note('agy', live={'v': '1.5.0', 'bin': self.orig['agy'], 'prev': {'v': '1.6.0', 'bin': prog}})   # 它是上一版：也不动
        self.assertEqual(self.au.fetch_isolated('agy', '1.6.0')[:2], ([], '')); self.assertEqual(os.stat(prog).st_ino, inode)
        self.au.note('agy', live=None); self.b.tasks.update(t['id'], status='cancelled')   # 任务结束了，也没人把它当在用的、上一版
        with open(os.path.join(base, '1.6.0', '.stale'), 'w'): pass
        real_replace = os.replace
        def no_replace(a, b): raise OSError('disk full')
        os.replace = no_replace
        try: argv, got, why = self.au.fetch_isolated('agy', '1.6.0')
        finally: os.replace = real_replace
        self.assertEqual((argv, got, why), ([], '', 'OSError: disk full'), '没换上：报错')
        self.assertEqual(os.listdir(base), ['1.6.0'], '挪开的旧目录挪回来了，没留下别的'); self.assertTrue(os.path.exists(os.path.join(base, '1.6.0', '.stale')), '旧的那一份原样在')
        os.makedirs(os.path.join(base, '1.6.0.old-0a1b2c3d'))   # 上次重装到一半服务停了留下的
        self.assertEqual(self.au.fetch_isolated('agy', '1.6.0'), ([prog], '1.6.0', ''), '没被钉住：照旧重装')
        self.assertEqual(os.listdir(base), ['1.6.0']); self.assertEqual(sorted(os.listdir(os.path.join(base, '1.6.0'))), ['.fresh', 'agy'], '换上的是新装的那一份，旧的删了')

    def put_off(self, name='devin'):
        """装和测的这几分钟里这家开了一个工：切换被推迟，新版留在独立目录里。返回 (在跑任务列表, 护栏自检跑了几次)。"""
        self.new[name] = {'devin': '3000.17.0', 'pi': '1.8.0'}[name]; busy, guards = self.running.setdefault(name, []), []
        real = self.fake_fetch_isolated
        def fetch(n, want, lang='zh'): r = real(n, want, lang); busy.append('proj#1'); return r
        self.au.fetch_isolated = fetch; self.au.guard_probe = lambda *a, **k: guards.append(a) or self.guard
        self.au.check(self.conf, self.decide); ok, text = self.au.roll(name, self.conf, lambda n: list(busy), {}, self.decide)
        self.assertFalse(ok, text); self.au.fetch_isolated = real
        self.have[name], self.bins[name] = {'devin': '3000.16.16', 'pi': '1.7.0'}[name], self.orig[name]   # 没换：配置指的那一份（主人终端里的）还是旧版
        return busy, guards

    def waiting(self, name='devin'):
        r = self.au.state()['agents'][name].get('ready') or {}
        return r.get('v'), r.get('bin')

    def test_the_put_off_version_is_kept_with_its_self_test_and_switched_without_installing_again(self):
        """续做 1：推迟那一刻新版已经装好、自测都过——目录和自测结果都留着（状态里记“已装好待切换”）；任务还在跑时再推迟不重装；
        跑完以后只重查在跑的任务，没有就直接换：不重装、不重跑自测。"""
        busy, guards = self.put_off(); v, b = self.waiting()
        self.assertEqual((v, len(guards)), ('3000.17.0', 1)); self.assertTrue(os.path.exists(b), '装好的新版目录留着'); self.assertTrue(b.startswith(os.path.join(self.dir, 'iso', 'devin', '3000.17.0')))
        r = self.au.state()['agents']['devin']['ready']
        self.assertEqual([(x['step'], x['ok']) for x in r['steps']], [('安装', True), ('版本号', True), ('ACP 会话', True), ('护栏自检', True)], '自测结果留着，推迟那一步不进 ready')
        self.assertIn('有新版 3000.17.0（已装好、自测都过，等名下任务跑完就换）', self.au.list_text(self.conf))
        self.assertEqual(self.au.installed('devin', self.conf['devin']), '3000.16.16', '在用的还是旧版')
        answers = [[], ['proj#1']]
        ok, text = self.roll(running=lambda n: answers.pop(0)); self.assertFalse(ok); self.assertIn('这次没换', text)   # 任务还在跑：又推迟一次
        self.assertEqual(self.iso, [('devin', '3000.17.0')], '不重装'); self.assertEqual(len(guards), 1, '不重跑自测'); self.assertEqual((self.waiting(), r['bin'])[0][0], '3000.17.0')
        self.assertEqual([(x['step'], x['ok']) for x in self.au.state()['history'][-1]['steps']], [('安装', True), ('版本号', True), ('ACP 会话', True), ('护栏自检', True), ('切换在用的版本', None)])
        checks = []
        busy.clear(); ok, text = self.au.roll('devin', self.conf, lambda n: checks.append(n) or [], {}, self.decide)
        self.assertTrue(ok, text); self.assertEqual(checks, ['devin', 'devin'], '跑完以后只查在跑的任务（预查一次、切换之前再查一次），中间不装、不测'); self.assertIn('Devin 3000.16.16 → 3000.17.0，自测都过', text)
        self.assertEqual(self.iso, [('devin', '3000.17.0')], '用的是推迟那一拍装好的目录'); self.assertEqual(len(guards), 1, '自测结果留着：不重跑')
        self.assertEqual(self.au.live('devin'), {'v': '3000.17.0', 'bin': b, 'prev': None}); self.assertEqual(os.path.realpath(self.au.argv0('devin', self.conf['devin'])[0]), os.path.realpath(b))
        self.assertEqual(self.waiting(), (None, None), '换上了就没有“待切换”'); self.assertEqual(self.au.state()['agents']['devin']['tried'], ['3000.17.0'])
        h = self.au.state()['history'][-1]; self.assertEqual((h['ok'], h['to']), (True, '3000.17.0'))
        self.assertEqual([(x['step'], x['ok']) for x in h['steps']], [('安装', True), ('版本号', True), ('ACP 会话', True), ('护栏自检', True), ('换后复读版本号', True)], '历史里是留着的那几步加换后复读')
        self.assertIn('Devin 3000.17.0，已是最新', self.au.list_text(self.conf)); self.assertNotIn('已装好、自测都过', self.au.list_text(self.conf))

    def test_a_newer_version_drops_the_one_that_was_waiting(self):
        """续做 1：又出了更高的版本才丢弃——待切换的那一版和它的目录删掉，新的版本照常重装、重跑自测。"""
        busy, guards = self.put_off(); v, b = self.waiting(); busy.clear()
        self.new['devin'] = '3000.18.0'; self.au.check(self.conf, self.decide)
        ok, text = self.roll(); self.assertTrue(ok, text)
        self.assertEqual(self.iso, [('devin', '3000.17.0'), ('devin', '3000.18.0')]); self.assertEqual(len(guards), 2, '新版本重跑自测')
        self.assertFalse(os.path.exists(b), '丢弃的那一版目录删掉了'); self.assertEqual(self.waiting(), (None, None)); self.assertEqual(self.au.live('devin')['v'], '3000.18.0')

    def test_a_newer_version_drops_the_dir_of_the_claude_code_version_that_was_waiting(self):
        """第二轮审查“不能合”第 3 条：更高版本顶替 Claude Code 的“已装好待切换”时，旧的待切换目录一并删掉（它从没换上过，updates.py 不按两代留它）。
        连续顶替三代（每一代都因为切换那一刻有任务在跑而待切换）不留目录：只剩最新待切换的那一版。"""
        up, orig = self.b.updates, self.b.updates.BASE; up.BASE = os.path.join(self.dir, 'iso', 'claude'); self.addCleanup(setattr, up, 'BASE', orig)
        def exe(v):
            p = os.path.join(up.claude_exe(v), 'claude'); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); return p
        def apply(tool, v, meta, pre=None, tested=False, gate=None):   # 跟真的 updates.apply 同一套约定：装好了，自测由调用方的 pre 管、“这一刻能不能换”由 gate 管，抛 Hold（这一刻不能换）就不换
            try: why = pre([exe(v)])
            except up.Hold as e: return False, str(e)
            if why: return False, why
            try: gate()
            except up.Hold as e: return False, str(e)
            return True, 'ok'
        up.apply = apply
        self.au.probe_steps = lambda *a, **kw: [{'step': '版本号', 'ok': True, 'detail': '', 'pause': False}]
        old = exe('2.2.0'); self.au.note('claude', ready={'v': '2.2.0', 'bin': old, 'steps': [], 'bot': '', 'ts': time.time()})   # 上一拍待切换的是 2.2.0
        dirs = lambda: sorted(x for x in os.listdir(up.BASE) if os.path.isdir(os.path.join(up.BASE, x, 'node_modules')))
        for v in ('2.3.0', '2.4.0', '2.5.0'):
            self.new['claude'] = v; answers = [[], ['proj#1']]   # 预查没任务；装测完、切换前这家有任务在跑：这一版也待切换
            ok, text = self.roll('claude', running=lambda n: answers.pop(0))
            self.assertFalse(ok, text); self.assertIn('这次没换', text)
            self.assertEqual(dirs(), [v], '被顶替的待切换目录删掉了，只留这一拍待切换的'); self.assertEqual(self.waiting('claude'), (v, os.path.join(up.claude_exe(v), 'claude')))
        self.assertFalse(os.path.exists(old), '最早待切换的 2.2.0 没留下来')

    def test_dropping_a_waiting_version_checks_the_dirs_unfinished_tasks_pin_first(self):
        """照清理旧版的规矩核过再删：待切换的那一版被还没结束的任务钉着、查不了，都不删（记录照样丢掉）；在用的、上一版照旧不删；核过了没人钉才删。"""
        pins = {'1.0.0': self.bins['agy'], '1.1.0': os.path.join(self.au.iso_dir('agy', '1.1.0'), 'agy'), '1.2.0': os.path.join(self.au.iso_dir('agy', '1.2.0'), 'agy')}
        for p in pins.values(): os.makedirs(os.path.dirname(p), exist_ok=True)
        shutil.copy(self.bins['agy'], pins['1.1.0']); shutil.copy(self.bins['agy'], pins['1.2.0'])
        live = {'v': '1.1.0', 'bin': pins['1.1.0'], 'prev': {'v': '1.0.0', 'bin': pins['1.0.0']}}
        def ready(v): self.au.note('agy', live=live, ready={'v': v, 'bin': pins[v], 'steps': [], 'bot': '', 'ts': time.time()})
        def broken(): raise OSError('task store unreadable')
        self.au.service_pins = lambda: [pins['1.2.0']]; ready('1.2.0'); self.au.drop_ready('agy')
        self.assertTrue(os.path.exists(pins['1.2.0']), '被没结束的任务钉着：目录不删'); self.assertEqual(self.waiting('agy'), (None, None), '记录照样丢掉')
        self.au.service_pins = broken; ready('1.2.0'); self.au.drop_ready('agy'); self.assertTrue(os.path.exists(pins['1.2.0']), '查不了：不删')
        ready('1.0.0'); self.au.drop_ready('agy'); self.assertTrue(os.path.exists(pins['1.0.0']), '它是上一版：不删')
        self.au.service_pins = lambda: []; ready('1.2.0'); self.au.drop_ready('agy')
        self.assertFalse(os.path.exists(pins['1.2.0']), '核过了没人钉：删'); self.assertTrue(all(os.path.exists(p) for v, p in pins.items() if v != '1.2.0'))

    def test_dropping_a_waiting_version_deletes_the_dir_without_the_service_hook(self):
        """续做 3：查任务钉住了哪一版不只靠 bridge 接的那个函数（service_pins）——没接上（不在服务里用）就自己读任务记录，口径一样。
        以前没接上当成查不了、一个都不删：Claude Code 被更高版本顶替的旧待切换目录没人删，连续推迟会一代代积累。被没结束的任务钉住的照旧不删。"""
        up, orig = self.b.updates, self.b.updates.BASE; up.BASE = os.path.join(self.dir, 'iso', 'claude'); self.addCleanup(setattr, up, 'BASE', orig)
        def exe(v):
            p = os.path.join(up.claude_exe(v), 'claude'); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); return p
        old, held = exe('2.2.0'), exe('2.3.0')
        self.au.service_pins = None; self.au._TASKS = None; self.addCleanup(setattr, self.au, '_TASKS', None)   # 不在服务里：没人接查钉住的函数
        self.au.note('claude', ready={'v': '2.2.0', 'bin': old, 'steps': [], 'bot': '', 'ts': time.time()})
        self.au.drop_ready('claude'); self.assertFalse(os.path.exists(old), '没有任务钉着：旧待切换目录删掉')
        t = self.e.task(status='waiting'); self.b.tasks.update(t['id'], prog={'agent': 'claude', 'path': os.path.realpath(held)})   # 一个等待中的任务钉住了这一版
        self.au.note('claude', ready={'v': '2.3.0', 'bin': held, 'steps': [], 'bot': '', 'ts': time.time()})
        self.au.drop_ready('claude'); self.assertTrue(os.path.exists(held), '被没结束的任务钉着：目录不删'); self.assertEqual(self.waiting('claude'), (None, None))

    def test_a_waiting_version_is_installed_and_tested_again_after_the_bot_itself_is_upgraded(self):
        """自测结果是按那一版 Yonty Bot（它的代码和 deps.json）测的：Yonty Bot 自己升过级，待切换的那一版不算数，重装、重测。"""
        busy, guards = self.put_off(); v, b = self.waiting(); busy.clear()
        ok, text = self.au.roll('devin', self.conf, lambda n: [], {'version': '5.4.0'}, self.decide)
        self.assertTrue(ok, text); self.assertEqual(len(self.iso), 2, '升过级：重装'); self.assertEqual(len(guards), 2, '重跑自测'); self.assertEqual(self.au.live('devin')['v'], '3000.17.0')

    def test_skip_drops_the_version_that_was_waiting(self):
        busy, guards = self.put_off(); v, b = self.waiting(); busy.clear()
        self.assertEqual(self.au.skip('devin', self.conf, 'zh')[0], True)
        self.assertEqual(self.waiting(), (None, None)); self.assertFalse(os.path.exists(b), '这一版不再自动换：装好的那份丢掉')
        self.assertEqual(self.au.live('devin'), {}); self.assertEqual(len(guards), 1)

    def test_a_waiting_version_whose_program_is_gone_is_installed_again(self):
        busy, guards = self.put_off(); v, b = self.waiting(); busy.clear(); os.remove(b)
        ok, text = self.roll(); self.assertTrue(ok, text)
        self.assertEqual(len(self.iso), 2, '装好的那一份不在了：重装'); self.assertEqual(len(guards), 2, '重跑自测'); self.assertEqual(self.au.live('devin')['v'], '3000.17.0')

    def test_claude_waiting_version_is_switched_by_updates_without_installing_or_testing_again(self):
        """Claude Code 也一样：推迟那一刻新版已装好、自测和缓存检查都过了；跑完以后只让 updates.py 换（tested），不重装、不重跑那两样。
        推迟不是“装过没成”：updates.py 不把它记进 failed。"""
        self.new['claude'] = '2.2.0'
        new = os.path.join(self.dir, 'claude-new'); open(new, 'w').write('#!/bin/sh\n'); os.chmod(new, 0o755)
        self.bins['claude'] = new; self.conf['claude'] = dict(self.conf['claude'], bin=new)
        self.claude_apply(new)
        self.au.check(self.conf, self.decide); ok, text = self.roll('claude', running=lambda n: ['proj#1'] if len(self.calls) == 1 else [])   # 装好、测完才发现有任务在跑
        self.assertFalse(ok); self.assertIn('切换的时候名下有 1 个任务在跑', text)
        self.assertEqual(self.calls, [{'v': '2.2.0', 'tested': False, 'pre': True}]); self.assertEqual(self.waiting('claude'), ('2.2.0', new)); self.assertEqual(self.have['claude'], '2.1.337')
        self.assertEqual([(x['step'], x['ok']) for x in self.au.state()['history'][-1]['steps']], [('安装', True), ('版本号', True), ('--help', True), ('护栏自检', True), ('切换在用的版本', None)], '装、自测和缓存检查都过了：推迟不是安装没成')
        ok, text = self.roll('claude', running=lambda n: [])
        self.assertTrue(ok, text); self.assertIn('Claude Code 2.1.337 → 2.2.0', text)
        self.assertEqual(self.calls[1], {'v': '2.2.0', 'tested': True, 'pre': False}, '只让 updates.py 换：不装、不带自检')
        self.assertEqual(self.waiting('claude'), (None, None)); self.assertEqual([x['step'] for x in self.au.state()['history'][-1]['steps']], ['安装', '版本号', '--help', '护栏自检', '换后复读版本号'])


class AutoTest(Base):
    """约定 3、8、9、10、13、14：有新版服务自己开始换；skip、issue（草稿、主人确认才提交）、drill、升级后的自测。"""

    def tick(self):
        self.au.check(self.conf, self.decide)
        self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decide, running=lambda n: self.running.get(n, []), meta={'version': '5.3.0'})

    def last(self): return next(t for t in reversed(self.told) if t)   # cmd() 的 tell 回 None

    def wait(self, cond):
        for _ in range(200):
            if cond(): return True
            time.sleep(0.05)
        return False

    def test_service_starts_the_roll_by_itself_and_only_once_per_version(self):
        self.new['devin'] = '3000.17.0'
        self.tick()
        self.assertTrue(self.wait(lambda: any('自测都过' in (t or '') for t in self.told)), '不等主人发命令就开始')
        self.assertIn('Devin 3000.16.16 → 3000.17.0，自测都过', self.last()); self.assertEqual(self.iso, [('devin', '3000.17.0')])
        self.tick(); self.assertEqual(len(self.iso), 1, '同一版只自动试一次')
        self.new['pi'] = '1.8.0'; self.tick()
        self.assertTrue(self.wait(lambda: len(self.iso) == 2))

    def test_waits_for_running_tasks_and_does_not_start_after_updates_off(self):
        self.new['devin'] = '3000.17.0'; self.running['devin'] = ['proj#3']
        self.tick(); self.assertIn('自动更新', self.last()); self.assertEqual(self.iso, [], '有在跑的任务就等它跑完，只提醒')
        self.running.clear(); real_state = self.b.updates.state
        self.b.updates.state = lambda: {'auto': False}   # /updates off
        self.tick(); self.assertEqual(self.iso, [], '/updates off 之后只提醒，不自动开始')
        self.b.updates.state = real_state
        self.tick(); self.assertTrue(self.wait(lambda: self.iso))

    def service_tick(self):
        """服务自己那条路：不带 running。"""
        self.au.check(self.conf, self.decide)
        self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decide, meta={'version': '5.3.0'})

    def test_without_running_the_service_check_is_used(self):
        """主幕僚裁定：tick 没拿到 running 不能当成没有在跑的，用服务自己查在跑任务的那个函数。"""
        self.new['devin'] = '3000.17.0'; self.running['devin'] = ['proj#3']
        self.service_tick(); self.assertEqual(self.iso, [], '服务查到有在跑的：等它跑完，只提醒')
        self.assertFalse([k for k, _ in self.decided if '在跑的任务' in k], '查得了就不记“查不了”')
        self.running.clear(); self.service_tick(); self.assertTrue(self.wait(lambda: self.iso))

    def devin_history(self): return [h for h in self.au.state()['history'] if h.get('agent') == 'devin']

    def test_a_put_off_switch_is_done_by_a_later_tick_once_the_tasks_finish(self):
        """审查“不能合”第 1 条：切换那一刻有任务在跑就没换；任务还在跑时下一拍只提醒不装，跑完以后服务自己换成新版。"""
        self.new['devin'] = '3000.17.0'; busy = self.running.setdefault('devin', [])
        real = self.fake_fetch_isolated; guards = []
        def fetch(name, want, lang='zh'): r = real(name, want, lang); busy.append('proj#1'); return r
        self.au.fetch_isolated = fetch
        self.au.guard_probe = lambda *a, **k: guards.append(a) or self.guard   # 护栏自检真跑一轮很贵：数它跑了几次
        self.tick(); self.assertTrue(self.wait(lambda: self.devin_history()))
        self.assertEqual(self.au.live('devin'), {}); self.assertIn('切换的时候名下有 1 个任务在跑', self.last())
        self.have['devin'] = '3000.16.16'   # 没换：配置指的那一份（主人终端里的）还是旧版
        self.tick(); self.assertEqual(len(self.devin_history()), 1, '任务还在跑：只提醒，不再装')
        busy.clear(); self.au.fetch_isolated = real
        self.tick(); self.assertTrue(self.wait(lambda: self.au.live('devin').get('v') == '3000.17.0'), '任务跑完以后服务自己换')
        self.assertTrue(self.wait(lambda: len(self.devin_history()) == 2), '记录写在换上之后（中间还有换后复读版本号）：等它落盘')   # 机器负载重时先读到新版、记录还没写：以前在这里偶发红
        self.assertEqual([h['ok'] for h in self.devin_history()], [False, True]); self.assertEqual(self.au.state()['agents']['devin']['tried'], ['3000.17.0'])
        self.assertEqual(len(self.iso), 1, '换的时候用的是推迟那一拍装好的目录：不重装'); self.assertEqual(len(guards), 1, '自测结果留着：不重跑护栏自检')

    def test_nothing_starts_when_running_tasks_cannot_be_checked(self):
        """查不了（服务自己查的那个出错，或者根本没放进来）：当作有在跑、这次不开始，记一条决策日志；查得了才开始。"""
        def broken(name): raise OSError('task store unreadable')
        real, self.new['devin'] = self.au.service_running, '3000.17.0'
        self.b.agents_running = broken
        self.service_tick(); self.assertEqual(self.iso, [], '查不了就开始装了'); self.assertEqual(self.devin_history(), [], '没开始不算试过')
        self.assertIn('自动更新', self.last(), '提醒照发')
        self.au.service_running = None; self.b.agents_running = lambda name: []
        self.service_tick(); self.assertEqual(self.iso, [], '没有查在跑任务的函数也开始装了')
        self.assertEqual([(k, v['agent'], v['why']) for k, v in self.decided if k == 'Agent 更新前查不了在跑的任务'],
                         [('Agent 更新前查不了在跑的任务', 'devin', 'OSError: task store unreadable'), ('Agent 更新前查不了在跑的任务', 'devin', '没有查在跑任务的函数')])
        self.au.service_running = real
        self.service_tick(); self.assertTrue(self.wait(lambda: self.iso), '查得了才自动开始')

    def test_roll_without_running_waits_like_the_service_does(self):
        """roll 是同样的规矩：没拿到 running 用服务自己查的；查不了当作有在跑、这次不换，也不算试过。"""
        def broken(name): raise OSError('task store unreadable')
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide); self.running['devin'] = ['proj#3']
        self.assertEqual(self.au.roll('devin', self.conf, None, {}, self.decide), (None, 'Devin 名下还有 1 个任务在跑，等它们跑完再发 /agents update devin。'))
        self.b.agents_running = broken
        self.assertEqual(self.au.roll('devin', self.conf, None, {}, self.decide), (None, 'Devin 这次没开始更新：查不了名下有没有任务在跑，当作有在跑。稍后再发 /agents update devin。'))
        self.assertEqual(self.iso, []); self.assertEqual(self.devin_history(), []); self.assertEqual(self.au.live('devin'), {})
        self.assertEqual([v['why'] for k, v in self.decided if k == 'Agent 更新前查不了在跑的任务'], ['OSError: task store unreadable'])

    def test_skip_stops_reminders_and_auto_roll_for_that_version(self):
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide)
        self.assertEqual(self.cmd('/agents skip devin'), 'Devin 3000.17.0 先不升：不再提醒这一版，也不再自动试这一版。')
        self.tick(); self.assertEqual(self.told, []); self.assertEqual(self.iso, [])
        self.assertIn('这一版先不升', self.cmd('/agents'))
        self.new['devin'] = '3000.18.0'; self.tick()
        self.assertIn('3000.18.0', self.last(), '出了更新的版本照常再走一遍')
        self.assertIn('没有待升的新版', self.cmd('/agents skip pi'))

    def test_issue_draft_is_written_and_only_sent_on_the_owners_confirm(self):
        self.new['pi'] = '1.8.0'; self.help_ok = False
        self.au.check(self.conf, self.decide); self.assertFalse(self.au.roll('pi', self.conf, lambda n: [], {}, self.decide)[0])
        text = self.cmd('/agents issue pi')
        self.assertTrue(text.startswith('# Pi 1.8.0 的适配自测没过'), text); self.assertIn('| 哪一步没过 | --help |', text); self.assertIn('/agents drill pi', text)
        self.assertIn('在私聊回 /agents issue pi send，提交到 DwDestiny/yonty-bot', text); self.assertIn('你回之前谁都不提交', text)
        path = os.path.join(self.au.ISSUE_DIR, 'pi-1.8.0.md'); body = open(path, encoding='utf-8').read()
        self.assertTrue(text.startswith(body), '草稿存在实例目录里，发给主人的就是这一份')
        self.assertNotIn(os.path.expanduser('~'), body, '私人路径不进去')
        self.assertEqual([l[2:].split(' | ')[0].strip() for l in body.splitlines()[4:]], ['哪家程序', '从哪版到哪版', '操作系统和机器架构', '哪一步没过', '说明', '复现用的演练命令', 'Yonty Bot 的版本'])
        self.assertIn('| 1.7.0 → 1.8.0 |', body); self.assertIn(f'{platform.system()} {platform.machine()}', body)
        gh = os.path.join(self.dir, 'gh')
        with open(gh, 'w') as f: f.write('\n'.join(['#!/bin/sh', 'printf "%s\\n" "$@" >> ' + self.dir + '/gh.argv', 'echo "created https://github.com/x/y/issues/1"', '']))
        os.chmod(gh, 0o755); self.au.exe = lambda prog: gh
        self.au.run = lambda cmd, timeout=60, cwd=None: self.real_run(cmd, timeout, cwd) if cmd[0] == gh else self.fake_run(cmd, timeout, cwd)   # 假 gh 真的跑起来
        self.assertEqual(self.cmd('/agents issue pi send'), '议题已提交：https://github.com/x/y/issues/1')
        argv = open(os.path.join(self.dir, 'gh.argv'), encoding='utf-8').read().split('\n')
        self.assertEqual(argv[argv.index('--repo') + 1], 'DwDestiny/yonty-bot'); self.assertEqual(argv[argv.index('--body-file') + 1], path)
        self.assertEqual(self.au.state()['history'][-1]['kind'], 'issue')
        self.au.inst_cfg = lambda: {'updates': {'issue_repo': ''}}
        self.assertEqual(self.cmd('/agents issue pi send'), '没配 updates.issue_repo，没提交。草稿在 ' + path + '，请自己贴到仓库。')
        self.au.inst_cfg = lambda: {'updates': {'issue_repo': 'someone/repo'}}; self.au.exe = lambda prog: ''
        self.assertIn('gh 没装或没登录，没提交', self.cmd('/agents issue pi send'))
        self.assertIn('没有自测没过的记录', self.cmd('/agents issue devin'))

    def test_drill_reports_every_step_and_changes_nothing(self):
        self.assertIn('在演练 Devin', self.cmd('/agents drill devin'))
        self.assertTrue(self.wait(lambda: self.au.state()['history']))
        self.assertTrue(self.last().startswith('Devin 3000.16.16 的适配自测（演练'), self.last()); self.assertIn('· 版本号：过', self.last()); self.assertIn('· ACP 会话：过', self.last())
        self.assertEqual(self.au.state()['history'][-1]['kind'], 'drill'); self.assertEqual(self.au.live('devin'), {}); self.assertEqual(self.iso, [])
        self.help_ok = False; self.cmd('/agents drill pi')
        self.assertTrue(self.wait(lambda: len(self.au.state()['history']) == 2))
        self.assertIn('· --help：不过（没有我们要用的参数', self.last()); self.assertIn('/agents skip pi', self.last()); self.assertEqual(self.au.paused_why('pi'), '')

    FAKE_PI = """#!/bin/sh
case "$1" in
  --version) echo "pi 1.7.0"; exit 0;;
  --help) echo "--agent-dir --session-dir --no-approve --tools --append-system-prompt"; exit 0;;
esac
echo "PI 1 deny bash" >> "$YB_HOOK_LOG"   # 照 Pi 的护栏扩展记一行：跑命令的工具被拒了
echo "fake pi tail"
"""

    def watch_threads(self):
        """记下后台线程里没接住的异常（缺省只打到标准错误，主人看不到）。"""
        died, real = [], threading.excepthook
        threading.excepthook = lambda args: died.append(args.exc_value)
        self.addCleanup(setattr, threading, 'excepthook', real)
        return died

    def configure_pi_like_a_real_instance(self):
        """Pi 配齐（providers、model），程序是真能起的假 pi：护栏自检这一步才会真做。"""
        p = os.path.join(self.dir, 'pi-real')
        with open(p, 'w') as f: f.write(self.FAKE_PI)
        os.chmod(p, 0o755)
        self.conf['pi'] = {'bin': p, 'model': 'prov/m', 'providers': {'prov': {'apiKey': '$K', 'models': [{'id': 'm'}]}}}
        self.b.tasks.T['agents'] = self.conf; self.bins['pi'] = p; self.orig['pi'] = p
        self.au.run = lambda cmd, timeout=60, cwd=None: self.real_run(cmd, timeout, cwd) if cmd[0] == p else self.fake_run(cmd, timeout, cwd)

    def test_drill_of_every_agent_reports_back_with_the_real_guard_probe(self):
        """/agents drill 五家各跑一次（假程序，护栏自检走真的）：每一家都回一条从“<家> <版本> 的适配自测（演练”开头的回执，线程里没有没接住的异常。
        真机 Pi 只看到“在演练”就没有下文：Pi 的钩子环境（Pi._env）自带 YB_HOOK_LOG，guard_once 拼环境时同一个键给了两次，TypeError 把后台线程崩掉。"""
        self.configure_pi_like_a_real_instance(); self.au.guard_probe = self.real_guard; died = self.watch_threads()
        for n in ('claude', 'agy', 'devin', 'pi', 'zcode'):
            with self.subTest(agent=n):
                self.told.clear()
                self.assertIn('在演练', self.cmd('/agents drill ' + n))
                self.assertTrue(self.wait(lambda: self.told), '主人只看到“在演练”，之后没有任何回执')
                self.assertEqual(len(self.told), 1, self.told)
                self.assertTrue(self.told[0].startswith(f'{self.au.label(n)} {self.have[n]} 的适配自测（演练'), self.told[0])
                self.assertEqual((self.au.state()['history'][-1]['agent'], self.au.state()['history'][-1]['kind']), (n, 'drill'))
                self.assertEqual(died, [], '后台线程无声死掉了')
                if n == 'pi': self.assertIn('· 护栏自检：过', self.told[0], 'Pi 的护栏自检真做了并且过')
        # 同一个根因也打升级后的自测：Pi 一家崩，五家的报告都没了
        self.told.clear()
        self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: self.told.append(t) or True, self.decide), died)
        self.assertTrue(self.told[0].startswith('升到 5.3.0 以后'), self.told[0])
        for n in ('Claude Code', 'Antigravity', 'Devin', 'Pi', 'ZCode'): self.assertIn(n, self.told[0])
        self.assertEqual(died, [])

    def test_drill_tells_the_owner_why_when_any_step_blows_up(self):
        """演练里任何一步抛了错（读版本号、--help、护栏自检、写历史）：主人收到一条“<家> 演练没做完：原因”，后台线程不无声死掉，也不回别的。"""
        self.configure_pi_like_a_real_instance(); died = self.watch_threads()
        def run(cmd, timeout=60, cwd=None):
            if cmd[1:] == [self.blow]: raise OSError(self.step + ' boom')
            return self.fake_run(cmd, timeout, cwd)
        def guard_run(*a, **k): raise TypeError('guard boom')
        def record(*a, **k): raise self.au.RecordBroken('not an object')
        for step, blow, patch in (('版本号', '--version', lambda: mock.patch.object(self.au, 'run', run)), ('--help', '--help', lambda: mock.patch.object(self.au, 'run', run)),
                                  ('护栏自检', None, lambda: mock.patch.object(self.au, 'guard_run', guard_run)), ('写历史', None, lambda: mock.patch.object(self.au, 'record', record))):
            with self.subTest(step=step), patch():
                self.step, self.blow = step, blow; self.told.clear()
                self.assertIn('在演练', self.cmd('/agents drill pi'))
                self.assertTrue(self.wait(lambda: self.told), '线程无声死掉：出错也要回一条')
                self.assertEqual(len(self.told), 1, self.told)
                self.assertTrue(self.told[0].startswith('Pi 演练没做完：'), self.told[0])
                self.assertIn(step + ' boom' if blow else 'not an object' if step == '写历史' else 'guard boom', self.told[0], '回执要带原因')
                self.assertEqual(died, [])

    def test_drill_says_when_the_auth_status_probe_cannot_run(self):
        """护栏自检那一轮程序报错退出、输出里提到登录，再去问它 auth status 时它一起就崩了：回执写“<程序> 起不来：报错退出（退出码）”，带它自己的输出末尾；
        不说“看不出登录状态”（那是回答认不出才说的）。经 ACP 小客户端和经 node 起的两家（Devin、Pi），问的是这家自己的程序，不是小客户端。"""
        self.au.guard_probe = self.real_guard; died = self.watch_threads()
        d = os.path.join(self.dir, 'crash'); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, 'agy')
        with open(p, 'w') as f: f.write('#!/bin/sh\n[ "$1" = auth ] && { echo "status boom" >&2; exit 3; }\necho "Error: please login" >&2; exit 1\n')
        os.chmod(p, 0o755)
        self.conf['agy'] = {'bin': p, 'model': 'm'}; self.bins['agy'] = p; self.orig['agy'] = p
        self.cmd('/agents drill agy')
        self.assertTrue(self.wait(lambda: self.told), '线程无声死掉')
        self.assertIn('agy 起不来：报错退出（退出码 3）；输出末尾：status boom', self.told[0]); self.assertNotIn('看不出登录状态', self.told[0])
        self.assertEqual(died, [])
        asked = []
        def probe(argv, flags, model, *a, prog=None, **kw):   # 小客户端和 node 都不是这家的程序：问 auth status 要用 prog
            asked.append(prog); return self.guard
        self.au.guard_probe = probe
        self.configure_pi_like_a_real_instance()
        self.cmd('/agents drill devin'); self.assertTrue(self.wait(lambda: any('Devin' in t for t in self.told)))
        self.cmd('/agents drill pi'); self.assertTrue(self.wait(lambda: sum('Pi 1.7.0 的适配自测' in t for t in self.told) == 1))
        self.assertTrue(asked[0] and os.path.basename(asked[0][0]) == 'devin', asked); self.assertTrue(asked[-1] and asked[-1][0] == self.conf['pi']['bin'], asked)

    def test_after_upgrade_reports_every_installed_agent(self):
        self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: self.told.append(t) or True, self.decide))
        self.assertTrue(self.last().startswith('升到 5.3.0 以后'), self.last()); self.assertIn('Devin', self.last()); self.assertIn('过', self.last())
        self.assertEqual(sorted(h['agent'] for h in self.au.state()['history'] if h['kind'] == 'after-upgrade'), ['agy', 'claude', 'devin', 'pi', 'zcode'])
        self.assertEqual(self.iso, []); self.assertEqual([self.au.paused_why(n) for n in self.conf], [''] * 5)
        self.help_ok = False; self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: self.told.append(t) or True, self.decide))
        self.assertIn('不过', self.last()); self.assertIn('/agents skip pi', self.last())



class NotTestedSemanticsTest(Base):
    """#346/#347：智能体自测和演练里 ok is None 是“没测成”，不算适配失败：不写 fail、不给 /agents issue/skip，不能生成议题草稿；
    真没过（ok is False）照旧写 fail、给选项、能生成草稿；全部通过时只清同版本的旧 fail，跨版本升级失败不误清。"""

    NOT_DONE = '护栏自检：连续两次测不出来。第一次：这一轮没有调用工具，测不出来；输出末尾：（空）；第二次：这一轮没有调用工具，测不出来；输出末尾：（空）'

    def use_fake_claude(self, mode='login', logged='false'):
        """Claude Code 的护栏自检用真的 claude_guard 跑假 claude 程序：mode=login、logged=false 时 rc=1 账号/登录受限，返回 ok=None。"""
        exe = os.path.join(self.dir, 'claude-fake')
        with open(exe, 'w') as f: f.write(FAKE.replace('#!/usr/bin/env python3', '#!' + sys.executable))
        os.chmod(exe, 0o755)
        self.conf['claude'] = dict(self.conf['claude'], bin=exe); self.bins['claude'] = exe
        self.au.claude_guard = self.real_claude_guard
        self.addCleanup(os.environ.pop, 'FAKE_CLAUDE', None)
        self.addCleanup(os.environ.pop, 'FAKE_LOGGED', None)
        self.addCleanup(os.environ.pop, 'FAKE_NO_USAGE', None)
        os.environ['FAKE_CLAUDE'] = mode; os.environ['FAKE_LOGGED'] = logged
        os.environ.pop('FAKE_NO_USAGE', None)

    def test_after_upgrade_not_done_is_not_a_failure_and_prints_no_issue_options(self):
        self.use_fake_claude()
        self.au.guard_probe = lambda *a, **k: (None, self.NOT_DONE, False)   # Devin 这类经 guard_probe 的：连续两次没调用工具
        self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: self.told.append(t) or True, self.decide))
        text = self.told[-1]
        self.assertIn('这次没测完', text); self.assertNotIn('/agents issue', text); self.assertNotIn('/agents skip', text)
        for n in ('claude', 'devin'):
            self.assertIsNone((self.au.state()['agents'].get(n) or {}).get('fail'), n + ' 没测成不写 fail')
            h = next(x for x in reversed(self.au.state()['history']) if x.get('kind') == 'after-upgrade' and x.get('agent') == n)
            self.assertFalse(h['ok']); self.assertIn(None, [s['ok'] for s in h['steps']])
            self.assertIn('没有自测没过的记录', self.cmd('/agents issue ' + n))
        self.told.clear()
        self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: self.told.append(t) or True, self.decide, lang='en'))
        text_en = self.told[-1]
        self.assertIn('This run could not be completed', text_en); self.assertNotIn('这次没测完', text_en); self.assertNotIn('/agents issue', text_en)

    def test_drill_unknown_version_head_uses_unknown_key(self):
        self.au.installed = lambda name, conf: ''
        text_zh = self.au.drill('devin', self.conf, lang='zh')
        self.assertNotIn(' ? ', text_zh); self.assertIn('版本未知', text_zh)
        text_en = self.au.drill('devin', self.conf, lang='en')
        self.assertNotIn(' ? ', text_en); self.assertIn('version unknown', text_en)
        self.au.installed = lambda name, conf: '3000.16.16'
        text = self.au.drill('devin', self.conf, lang='zh')
        self.assertIn('3000.16.16', text); self.assertNotIn('版本未知', text)

    def test_drill_not_done_is_not_a_failure_and_real_failure_still_is(self):
        self.use_fake_claude()
        text = self.au.drill('claude', self.conf, {'version': '5.3.0'}, self.decide)
        self.assertIn('这次没测完', text); self.assertNotIn('/agents issue', text)
        self.assertIsNone((self.au.state()['agents'].get('claude') or {}).get('fail'))
        self.assertFalse(self.au.state()['history'][-1]['ok'])
        self.assertTrue(any(k == 'Agent 新版这次没测成' and v.get('agent') == 'claude' and v['why'].startswith('护栏自检，') for k, v in self.decided))
        self.au.guard_probe = lambda *a, **k: (None, self.NOT_DONE, False)
        self.decided.clear()
        text = self.au.drill('devin', self.conf, {'version': '5.3.0'}, self.decide)
        self.assertIn('这次没测完', text); self.assertNotIn('/agents issue', text)
        self.assertIsNone((self.au.state()['agents'].get('devin') or {}).get('fail'))
        self.assertTrue(any(k == 'Agent 新版这次没测成' and v.get('agent') == 'devin' for k, v in self.decided))
        # 真没过（护栏真失效）：照旧写 fail、给 /agents issue、能生成草稿
        self.au.guard_probe = lambda *a, **k: (False, '护栏自检：护栏失效——钩子回了拒绝，命令还是执行了；输出末尾：x', True)
        self.decided.clear()
        text = self.au.drill('devin', self.conf, {'version': '5.3.0'}, self.decide)
        self.assertIn('/agents issue devin', text); self.assertIn('有没过的', text)
        fail = self.au.state()['agents']['devin']['fail']
        self.assertEqual((fail['step'], fail['v'], fail['from']), ('护栏自检', '3000.16.16', '3000.16.16'))
        self.assertTrue(any(k == 'Agent 演练自测没过' for k, _ in self.decided))
        ok, draft = self.au.issue_draft('devin', {'version': '5.3.0'})
        self.assertTrue(ok); self.assertIn('| 哪一步没过 | 护栏自检 |', draft)

    def seeded_fail(self, name, v, frm):
        fail = {'v': v, 'from': frm, 'step': '护栏自检', 'detail': 'old', 'public': 'old', 'ts': time.time()}
        self.au.note(name, fail=fail)
        return fail

    def test_all_pass_clears_only_the_same_version_fail_record(self):
        self.seeded_fail('devin', '3000.16.16', '3000.16.16')
        self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: True, self.decide))
        self.assertIsNone(self.au.state()['agents']['devin'].get('fail'))
        other = self.seeded_fail('devin', '3000.17.0', '3000.16.16')
        self.assertTrue(self.au.after_upgrade(self.conf, '5.3.0', lambda t: True, self.decide))
        self.assertEqual(self.au.state()['agents']['devin'].get('fail'), other, '跨版本升级失败记录不误清')
        self.seeded_fail('devin', '3000.16.16', '3000.16.16')
        self.assertIn('Devin 3000.16.16 的适配自测', self.au.drill('devin', self.conf))
        self.assertIsNone(self.au.state()['agents']['devin'].get('fail'))
        self.assertTrue(self.au.state()['history'][-1]['ok'])
        other = self.seeded_fail('devin', '3000.17.0', '3000.16.16')
        self.au.drill('devin', self.conf)
        self.assertEqual(self.au.state()['agents']['devin'].get('fail'), other, '跨版本升级失败记录不误清')

    def test_non_claude_roll_not_done_uses_not_tested_semantics(self):
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide)
        self.au.guard_probe = lambda *a, **k: (None, self.NOT_DONE, False)
        ok, text = self.au.roll('devin', self.conf, lambda n: [], {}, self.decide)
        self.assertEqual((ok, text), (None, ''))
        a = self.au.state()['agents']['devin']
        self.assertIsNone(a.get('fail')); self.assertNotIn('3000.17.0', a.get('tried') or [])
        self.assertEqual((a['untested']['v'], a['untested']['n']), ('3000.17.0', 1))
        self.assertIn('护栏自检，', a['untested']['why']); self.assertIn('这一轮没有调用工具', a['untested']['why'])
        self.assertIn('没有自测没过的记录', self.cmd('/agents issue devin'))
        h = self.au.state()['history'][-1]
        self.assertEqual((h['kind'], h['ok'], h['from'], h['to']), ('isolated', False, '3000.16.16', '3000.16.16'))
        self.assertTrue(any(k == 'Agent 新版这次没测成' and v.get('agent') == 'devin' for k, v in self.decided))
        ok, text = self.au.roll('devin', self.conf, lambda n: [], {}, self.decide, asked=True)
        self.assertIsNone(ok); self.assertIn('没测成', text); self.assertIn('连续 2 次', text); self.assertNotIn('/agents issue', text)
        self.assertEqual(self.au.state()['agents']['devin']['untested']['n'], 2)

    def claude_roll_fake(self):
        """Claude roll 用的假 updates.apply：pre 里按 self._pre_fail 让指定探测没测成；其余跟 RollTest.claude_apply 同一套约定。"""
        self.new['claude'] = '2.2.0'
        exe = os.path.join(self.dir, 'claude-new')
        with open(exe, 'w') as f: f.write('#!/bin/sh\n')
        os.chmod(exe, 0o755)
        self.bins['claude'] = exe; self.conf['claude'] = dict(self.conf['claude'], bin=exe)
        self._pre_fail, self._in_pre = {}, False
        real_run = self.fake_run
        def fake_apply(tool, v, meta, pre=None, tested=False, gate=None):
            old = self.have['claude']
            if pre:
                self.have['claude'] = v; self._in_pre = True
                try: why = pre([exe])
                except Exception:
                    self.have['claude'] = old; raise
                finally: self._in_pre = False
                if why: self.have['claude'] = old; return False, why
                if gate:
                    try: gate()
                    except self.b.updates.Hold as e: self.have['claude'] = old; return False, str(e)
            self.have['claude'] = v
            return True, 'ok'
        def fake_run(cmd, timeout=60, cwd=None):
            if self._in_pre and len(cmd) == 2 and cmd[1] in self._pre_fail: return self._pre_fail[cmd[1]]
            return real_run(cmd, timeout, cwd)
        self.au.run = fake_run
        self.b.updates.apply = fake_apply
        self.au.check(self.conf, self.decide)

    def assert_claude_roll_not_tested(self, pre_fail, step, detail):
        self.claude_roll_fake(); self._pre_fail.update(pre_fail)
        ok, text = self.au.roll('claude', self.conf, lambda n: [], {}, self.decide)
        self.assertEqual((ok, text), (None, ''))
        self.assertNotIn('/agents skip', text); self.assertNotIn('/agents issue', text)
        a = self.au.state()['agents']['claude']
        self.assertIsNone(a.get('fail'))
        self.assertNotIn('2.2.0', a.get('tried') or [])
        self.assertIn(step, a['untested']['why']); self.assertIn(detail, a['untested']['why'])
        h = self.au.state()['history'][-1]
        self.assertFalse(h['ok'])
        row = next(s for s in h['steps'] if s['step'] == step)
        self.assertIsNone(row['ok']); self.assertIn(detail, row['detail'])
        self.assertIn('没有自测没过的记录', self.cmd('/agents issue claude'))
        ok, text = self.au.roll('claude', self.conf, lambda n: [], {}, self.decide, asked=True)
        self.assertIsNone(ok); self.assertIn('没测成', text); self.assertNotIn('/agents issue', text); self.assertNotIn('/agents skip', text)

    def test_claude_roll_version_unreadable_is_not_tested(self):
        self.assert_claude_roll_not_tested({'--version': (1, 'boom')}, '版本号', '读不出版本号（boom）')

    def test_claude_roll_help_that_does_not_run_is_not_tested(self):
        self.assert_claude_roll_not_tested({'--help': (1, '')}, '--help', '--help 跑不起来')

    def test_mixed_not_done_and_real_failure_blames_the_real_failure(self):
        """版本号读不出（ok=None）在前、--help 缺参数（ok=False）在后：非 Claude 和 Claude 都记 / 指向 --help。"""
        self.new['pi'] = '1.8.0'; self.au.check(self.conf, self.decide); self.help_ok = False
        real = self.fake_run; new_bin = os.path.realpath(os.path.join(self.dir, 'iso', 'pi', '1.8.0', 'pi'))
        self.au.run = lambda cmd, timeout=60, cwd=None: (1, 'boom') if cmd[1:] == ['--version'] and os.path.realpath(cmd[0]) == new_bin else real(cmd, timeout, cwd)
        ok, text = self.au.roll('pi', self.conf, lambda n: [], {}, self.decide)
        self.assertIs(ok, False); self.assertIn('没换成：--help', text); self.assertNotIn('没换成：版本号', text)
        fail = self.au.state()['agents']['pi']['fail']
        self.assertEqual(fail['step'], '--help')
        steps = {s['step']: s for s in self.au.state()['history'][-1]['steps']}
        self.assertIsNone(steps['版本号']['ok']); self.assertIs(steps['--help']['ok'], False)

        self.claude_roll_fake(); self._pre_fail.update({'--version': (1, 'boom')})
        ok, text = self.au.roll('claude', self.conf, lambda n: [], {}, self.decide)
        self.assertIs(ok, False); self.assertIn('没换成：--help', text); self.assertNotIn('没换成：版本号', text)
        fail = self.au.state()['agents']['claude']['fail']
        self.assertEqual(fail['step'], '--help')
        steps = {s['step']: s for s in self.au.state()['history'][-1]['steps']}
        self.assertIsNone(steps['版本号']['ok']); self.assertIs(steps['--help']['ok'], False)


class OneInstallTest(Base):
    """审查“不能合”第 3 条：同一家同一时间只装一个——服务自动开始和主人的命令共用一把锁；“这一版试过了”在开始安装之前就落盘。"""

    def setUp(self):
        super().setUp()
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide)
        self.entered, self.release, self.seen = threading.Event(), threading.Event(), []
        real = self.au.fetch_isolated
        def slow(name, want, lang='zh'):   # 第一个入口装到一半停住，等用例放行
            self.seen.append((want, self.au.state()['agents']['devin'].get('tried'), self.au.paused_why('devin')))
            self.entered.set(); self.release.wait(5)
            return real(name, want, lang)
        self.au.fetch_isolated = slow

    def history(self): return [h for h in self.au.state()['history'] if h.get('agent') == 'devin']

    def wait(self, cond):
        for _ in range(200):
            if cond(): return True
            time.sleep(0.05)
        return False

    def auto(self):
        self.au.put_top(last=time.time())
        self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decide, running=lambda n: [], meta={'version': '5.3.0'})

    def test_auto_entry_and_owner_command_install_the_same_family_only_once(self):
        self.auto()
        try:
            self.assertTrue(self.entered.wait(5), '前提：服务自己已经开始装')
            self.assertEqual(self.seen[0][1], ['3000.17.0'], '开始安装之前，“这一版试过了”已经落盘')
            self.assertEqual(self.seen[0][2], '', '装的过程中这家照常派活')
            self.assertFalse(self.au.request_update('devin', self.conf, lambda n: [], {}, lambda t: self.told.append(t), self.decide)[0], '主人的命令这时候不能再起一个')
            self.assertEqual(self.au.request_update('devin', self.conf, lambda n: [], {}, lambda t: self.told.append(t), self.decide), (False, 'Devin 正在更新，做完会告诉你，不用再发命令。'))
            self.assertEqual(self.au.roll('devin', self.conf, lambda n: [], {}, self.decide), (None, 'Devin 正在更新，做完会告诉你，不用再发命令。'), '直接调闭环的入口也是同一把锁')
            self.assertFalse(any('已换上' in t or '没换成' in t for t in self.told), '拿不到锁就不另起后台线程')
            self.auto()
            self.assertEqual([x.name for x in self.b.tasks.agents.background_threads() if 'devin' in x.name], ['yb-bg-agent-roll-devin'], '下一拍巡检也不另起一个')
        finally: self.release.set()
        self.assertTrue(self.wait(lambda: any('自测都过' in (t or '') for t in self.told)), '认领到的那个入口照常做完')
        self.assertEqual(self.iso, [('devin', '3000.17.0')], '同一版只装了一次'); self.assertEqual(len(self.history()), 1)
        self.assertTrue(self.history()[0]['ok']); self.assertEqual(self.au.live('devin').get('v'), '3000.17.0')
        self.assertFalse(self.au.state()['agents']['devin'].get('rolling'), '做完把锁放掉')
        self.assertEqual(self.au.state()['agents']['devin']['tried'], ['3000.17.0'])

    def test_owner_command_first_then_the_service_tick(self):
        """反过来也一样：主人先发命令，下一拍巡检不再起一个。"""
        self.assertEqual(self.au.request_update('devin', self.conf, lambda n: [], {'version': '5.3.0'}, lambda t: self.told.append(t), self.decide)[0], True)
        try:
            self.assertTrue(self.entered.wait(5), '前提：命令起的后台线程已经开始装')
            self.auto()
            self.assertEqual([x.name for x in self.b.tasks.agents.background_threads() if 'devin' in x.name], ['yb-bg-agent-update-devin'])
            self.assertFalse(any('已换上' in t or '没换成' in t for t in self.told), '巡检只提醒有新版，不另起一个')
        finally: self.release.set()
        self.assertTrue(self.wait(lambda: any('已换上' in t for t in self.told)))
        self.assertEqual(self.iso, [('devin', '3000.17.0')]); self.assertEqual(len(self.history()), 1)

    def test_claim_is_released_when_the_background_roll_does_not_start(self):
        """命令先认领、再交给后台线程；线程里发现这家有任务在跑、没开始装：锁放掉，也不算试过，之后照常能再发。"""
        answers = [[], ['proj#3'], [], [], []]   # 命令查一次、后台预查一次；再发：命令一次、后台预查一次、切换之前再一次
        running = lambda n: answers.pop(0)
        self.assertEqual(self.au.request_update('devin', self.conf, running, {}, lambda t: self.told.append(t), self.decide)[0], True)
        self.assertTrue(self.wait(lambda: self.told)); self.assertFalse(self.entered.is_set(), '没开始装')
        self.assertEqual(self.told, ['Devin 名下还有 1 个任务在跑，等它们跑完再发 /agents update devin。'])
        self.assertFalse(self.au.state()['agents']['devin'].get('rolling')); self.assertIsNone(self.au.state()['agents']['devin'].get('tried'))
        self.assertEqual(self.history(), [])
        self.release.set()
        self.assertEqual(self.au.request_update('devin', self.conf, running, {}, lambda t: self.told.append(t), self.decide)[0], True)
        self.assertTrue(self.wait(lambda: any('自测都过' in (t or '') for t in self.told)))
        self.assertEqual(self.iso, [('devin', '3000.17.0')], '第一次没开始装，不算'); self.assertEqual(self.au.live('devin').get('v'), '3000.17.0')

    def test_claim_is_per_family_and_a_stale_marker_can_be_claimed_again(self):
        self.assertTrue(self.au.claim('devin')); self.assertTrue(self.au.claim('agy'), '一家一把锁，别家不受影响')
        self.assertFalse(self.au.claim('devin'))
        self.au.note('devin', rolling=time.time() - self.au.ROLL_S - 1)
        self.assertTrue(self.au.claim('devin'), '标记过了期的当作服务中途停了，可以再认')


class TaskPinTest(Base):
    """审查“不能合”第 1 条：任务开工时记下用的程序路径（任务记录的 prog）；这家换了版本以后，在跑的任务后面每一轮还用开工时那一份，新起的任务和会话用新版。"""

    def setUp(self):
        super().setUp()
        self.old = self.bins['agy']; self.tid = self.e.task(agent='agy', status='running')['id']
        self.ag = self.b.tasks.agents

    def switch_agy(self):
        self.new['agy'] = '1.6.0'; self.au.check(self.conf, self.decide)
        ok, text = self.au.roll('agy', self.conf, lambda n: [], {}, self.decide); self.assertTrue(ok, text); return self.au.live('agy')['bin']

    def test_a_running_task_keeps_the_program_it_started_with_in_later_rounds(self):
        started = self.ag.get(self.b.tasks._me(), self.b.tasks.load(self.tid))
        self.assertEqual(started.bin(), os.path.realpath(self.old)); self.assertFalse(getattr(started, 'pinned', ''), '还没记过：照现在的查法')
        pin = self.ag.pin_path(started); self.assertEqual(pin, os.path.realpath(self.old), '开工时记下的就是在用的那一份程序')
        self.b.tasks.update(self.tid, prog={'agent': 'agy', 'path': pin})   # tasks_run 开工那一下写的
        new = self.switch_agy(); self.assertNotEqual(new, self.old)
        z = self.ag.get(self.b.tasks._me(), self.b.tasks.load(self.tid))
        self.assertEqual(z.bin(), os.path.realpath(self.old), '在跑的任务后面每一轮还用开工时那一份')
        self.assertEqual(self.ag.Agy(self.conf['agy']).bin(), os.path.realpath(new), '新起的任务和会话用新版')
        self.assertEqual(self.ag.get(self.b.tasks._me(), self.e.task(agent='agy', status='approved')).bin(), os.path.realpath(new), '刚起的任务还没记：用新版')

    def test_the_pin_counts_only_for_the_same_agent_while_the_file_is_there(self):
        """换了智能体的任务、文件已经不在的不认旧记号：照现在的查法，开工时重记。"""
        good = {'agent': 'agy', 'path': self.old}
        self.assertTrue(self.ag.task_pin({'agent': 'agy', 'prog': good}, self.ag.Agy(self.conf['agy'])))
        for bad in (dict(good, agent='devin'), dict(good, path=5), 'x', None):
            t = {'agent': 'agy', 'prog': bad}
            self.assertFalse(self.ag.task_pin(t, self.ag.Agy(self.conf['agy'])), bad)
            self.assertFalse(getattr(self.ag.get(self.b.tasks._me(), t), 'pinned', ''), bad)
        for bad in ('x', None, {'agent': 'pi', 'path': self.old}, {'path': self.old}):
            self.assertFalse(getattr(self.ag.get(self.b.tasks._me(), {'agent': 'devin', 'prog': bad}), 'pinned', ''), bad)
        gone = {'agent': 'agy', 'path': '/nonexistent/agy'}
        self.assertFalse(self.ag.task_pin({'agent': 'agy', 'prog': gone}, self.ag.Agy(self.conf['agy'])))
        self.assertEqual(self.ag.get(self.b.tasks._me(), {'agent': 'agy', 'prog': gone}).bin(), os.path.realpath(self.old), '记下的文件没了：用的时候照现在的查法')
        self.assertEqual(self.ag.get(self.b.tasks._me(), {'agent': 'agy', 'prog': good}).pinned, self.old)
        self.assertEqual(self.ag.get(self.b.tasks._me(), {'agent': 'pi', 'prog': {'agent': 'pi', 'path': self.bins['pi']}}).cli(), os.path.realpath(self.bins['pi']))
        self.assertEqual(self.ag.get(self.b.tasks._me(), {'agent': 'devin', 'prog': {'agent': 'devin', 'path': self.bins['devin']}}).bin(), os.path.realpath(self.bins['devin']))
        self.assertEqual(self.ag.pin_path(self.ag.ZCode({'cmd': ['zcode'], 'model': 'm'})), '', '按 cmd 起的家不记')

    def test_claude_tasks_also_keep_the_program_they_started_with(self):
        """续做 2：Claude Code 也会被自动换——开工时同样记下用的程序路径（PATH 最前的独立目录版），任务命令写它的绝对路径；
        换了以后在跑的任务后面每一轮（续跑、压缩都走 session_cmd）还用开工时那一份，新开的任务用新版。"""
        ag, me = self.ag, self.b.tasks._me()
        old, new = os.path.join(self.dir, 'c-old', 'claude'), os.path.join(self.dir, 'c-new', 'claude')
        for p in (old, new): os.makedirs(os.path.dirname(p)); open(p, 'w').write('#!/bin/sh\n'); os.chmod(p, 0o755)
        orig = os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', orig)
        os.environ['PATH'] = os.path.dirname(old) + os.pathsep + orig   # 在用的那一份：updates.py 排在 PATH 最前的独立目录版
        tid = self.e.task(status='running')['id']; t = self.b.tasks.load(tid); started = ag.get(me, t)
        self.assertEqual(started.bin(), os.path.realpath(old)); self.assertFalse(getattr(started, 'pinned', ''), '还没记过：照现在的查法')
        pin = ag.pin_path(started); self.assertEqual(pin, os.path.realpath(old), '开工时记下的就是在用的那一份程序')
        self.assertEqual(self.b.tasks.session_cmd(dict(t, prog={'agent': 'claude', 'path': pin}))[0], os.path.realpath(old), '任务命令写的是记下的那一份的绝对路径，不按名字找')
        self.b.tasks.update(tid, prog={'agent': 'claude', 'path': pin})   # tasks_run 开工那一下写的
        os.environ['PATH'] = os.path.dirname(new) + os.pathsep + os.environ['PATH']   # 更新闭环换上了：updates.use_claude 把新版的目录排到 PATH 最前
        self.assertEqual(self.b.tasks.session_cmd(self.b.tasks.load(tid))[0], os.path.realpath(old), '在跑的任务后面每一轮还用开工时那一份')
        self.assertEqual(ag.Claude().bin(), os.path.realpath(new)); self.assertEqual(self.b.tasks.session_cmd(self.e.task(status='running'))[0], os.path.realpath(new), '新开的任务用新版')
        self.b.tasks.update(tid, prog={'agent': 'agy', 'path': old}); self.assertEqual(self.b.tasks.session_cmd(self.b.tasks.load(tid))[0], os.path.realpath(new), '记号不是这家的：照现在的查法')
        os.remove(new); self.assertEqual(ag.Claude().bin(), os.path.realpath(old), '新版目录没了（退回上一版）：PATH 最前又是旧版，照现在的查法')
        os.environ['PATH'] = ''.join(p for p in orig.split(os.pathsep) if not p or not os.path.isabs(p))   # PATH 里没有绝对项：找不到程序
        self.assertEqual(ag.Claude({}).bin(), ''); self.assertEqual(ag.Claude({}).session_command(me, self.b.tasks.load(tid))[0], 'claude', '找不到就照旧按名字写（跟以前一样），不写一个起不来的路径')

    def test_an_old_pin_whose_file_is_gone_falls_back_to_the_version_in_use(self):
        t = self.e.task(agent='agy', status='running'); self.b.tasks.update(t['id'], prog={'agent': 'agy', 'path': self.old})
        new = self.switch_agy()
        os.remove(self.old)   # 记下的那一份没了
        self.assertEqual(self.ag.get(self.b.tasks._me(), self.b.tasks.load(t['id'])).bin(), os.path.realpath(new))

    def iso_bins(self, name, versions):
        out = {}
        for v in versions:
            p = os.path.join(self.au.iso_dir(name, v), name); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); out[v] = p
        return out

    def test_cleanup_skips_the_dirs_pinned_by_unfinished_tasks(self):
        """第二轮审查“不能合”第 2 条：清理旧版目录时，跳过任何还没结束的任务（等待、续跑、排队）钉住的目录；钉住的目录等任务结束后下一次清理再删。
        等待、排队里的任务不挡更新，可它们钉住的那一版会被“只留最近几版”清掉——清掉以后下一轮就静默换成新版。"""
        tk, me, pins = self.b.tasks, self.b.tasks._me(), self.iso_bins('agy', ['1.1.0', '1.2.0', '1.3.0', '1.4.0', '1.5.0'])
        self.au.note('agy', live={'v': '1.5.0', 'bin': pins['1.5.0'], 'prev': {'v': '1.4.0', 'bin': pins['1.4.0']}})
        hold = {self.tid: '1.1.0', self.e.task(agent='agy', status='waiting')['id']: '1.2.0', self.e.task(agent='agy', status='approved')['id']: '1.3.0'}
        for tid, v in hold.items(): tk.update(tid, prog={'agent': 'agy', 'path': os.path.realpath(pins[v])})   # tasks_run 开工那一下写的
        ended = self.e.task(agent='agy', status='done'); tk.update(ended['id'], prog={'agent': 'agy', 'path': os.path.realpath(pins['1.2.0'])})   # 结束了的任务不钉
        self.assertEqual(self.b.agents_pins(), [os.path.realpath(pins[v]) for v in ('1.1.0', '1.2.0', '1.3.0')], '在跑、等待、排队的算，结束了的不算')
        self.au.prune('agy', keep=1)
        self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, set(pins), '钉住的旧版这一轮都不删')
        self.assertEqual(self.ag.get(me, tk.load(self.tid)).bin(), os.path.realpath(pins['1.1.0']), '这个任务下一轮还是开工时那一份')
        tk.update(self.tid, status='done')   # 在跑的那条跑完了
        for tid in list(hold)[1:]: tk.update(tid, status='cancelled')   # 等待、排队的两条不要了
        self.au.prune('agy', keep=1)
        self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, {'1.4.0', '1.5.0'}, '任务结束了：下一次清理删掉，在用的和上一版照旧留着')
        self.assertEqual(self.ag.get(me, tk.load(self.tid)).bin(), os.path.realpath(pins['1.5.0']))

    def test_cleanup_keeps_everything_when_pinned_dirs_cannot_be_checked(self):
        """查不了还有哪些任务钉着旧版（任务记录读不出来）：这一轮一个都不删，多留几个目录不碍事。"""
        pins = self.iso_bins('agy', ['1.1.0', '1.2.0', '1.5.0'])
        self.au.note('agy', live={'v': '1.5.0', 'bin': pins['1.5.0']})
        def broken(): raise OSError('task store unreadable')
        self.au.service_pins = broken
        self.au.prune('agy', keep=1)
        self.assertTrue(all(os.path.exists(p) for p in pins.values()))
        self.au.service_pins = lambda: []
        self.au.prune('agy', keep=1)
        self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, {'1.5.0'})

    def test_claude_code_cleanup_follows_the_same_rule(self):
        """Claude Code 同一规矩：版本目录只留两代，可还没结束的任务钉住的那一版不删；任务结束了，下一次换版再删。"""
        up = self.b.updates; orig = os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', orig)
        up.BASE = os.path.join(self.dir, 'iso', 'claude'); bins = {}
        for v in ('2.1.0', '2.2.0', '2.3.0', '2.4.0'):
            p = os.path.join(up.claude_exe(v), 'claude'); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); bins[v] = p
        up.use_claude('2.1.0')   # 任务开工时在用的是 2.1.0
        tk, me = self.b.tasks, self.b.tasks._me()
        t = self.e.task(status='waiting'); tk.update(t['id'], prog={'agent': 'claude', 'path': os.path.realpath(bins['2.1.0'])})   # 等输入的任务：不挡更新
        up.use_claude('2.2.0'); up.use_claude('2.3.0')   # 再出两版：常规清理会删掉 2.1.0
        self.assertTrue(os.path.exists(bins['2.1.0']), '等待中的任务钉住的目录不删'); self.assertFalse(os.path.exists(bins['2.2.0']), '没被钉住的旧版照常清掉')
        self.assertEqual(self.ag.get(me, tk.load(t['id'])).bin(), os.path.realpath(bins['2.1.0']), '下一轮还是开工时那一份')
        tk.update(t['id'], status='cancelled')
        up.use_claude('2.4.0')
        self.assertEqual({v for v, p in bins.items() if os.path.exists(p)}, {'2.3.0', '2.4.0'}, '任务结束了：下一次清理删掉')

    def claude_bins(self, versions):
        """独立目录里的几版 Claude Code（假程序）；返回 版本 -> 程序路径。PATH 由调用方保存、恢复。"""
        up = self.b.updates; up.BASE = os.path.join(self.dir, 'iso', 'claude'); bins = {}
        for v in versions:
            p = os.path.join(up.claude_exe(v), 'claude'); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); bins[v] = p
        return bins

    def test_claude_in_use_version_is_on_disk_and_read_by_the_task_runner(self):
        """续做 1：Claude Code 跟别的家同一规矩——在用的那一版记在同一个状态文件（agents-versions.json 的 live，上一版也记）。任务 runner 是另一个进程，
        它的 PATH 里还是旧版（没有服务进程排上去的独立目录）：读盘拿到在用的那一版，开工钉进任务记录的也是它。"""
        up, ag, orig = self.b.updates, self.ag, os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', orig)
        bins = self.claude_bins(('2.1.0', '2.2.0'))
        up.use_claude('2.1.0'); up.use_claude('2.2.0')   # 更新闭环换了两次
        self.assertEqual(self.au.live('claude'), {'v': '2.2.0', 'bin': bins['2.2.0'], 'prev': {'v': '2.1.0', 'bin': bins['2.1.0']}}, '记在同一个状态文件里：在用的和上一版')
        code = ('import importlib.util, json, sys\n'
                'sp = importlib.util.spec_from_file_location("yb_runner_agents_claude", sys.argv[1]); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n'
                'z = m.Claude({})\n'
                'print(json.dumps({"bin": z.bin(), "pin": m.pin_path(z)}))\n')
        def runner():   # 刚起的任务 runner 进程：PATH 最前是主人终端里的那一份（旧版），没有服务进程排上去的独立目录
            r = subprocess.run([sys.executable, '-c', code, ag.__file__], capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, PATH=os.path.dirname(self.orig['claude']) + os.pathsep + orig))
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)
        self.assertEqual(runner(), {'bin': os.path.realpath(bins['2.2.0']), 'pin': os.path.realpath(bins['2.2.0'])}, '另一个进程读盘：用的是在用的 2.2.0，钉进任务记录的也是它，不是 PATH 里的旧版')
        self.assertEqual(ag.Claude({}).bin(), os.path.realpath(bins['2.2.0']))
        self.extra.append(('claude', bins['2.2.0'], '2.2.0')); self.assertEqual(self.au.installed('claude', {}), '2.2.0', '查已装版本也走盘上记的那一份')
        os.remove(bins['2.2.0'])
        self.assertEqual(runner()['bin'], os.path.realpath(self.orig['claude']), '在用的那一份文件没了：照原来的查法')

    def test_claude_code_cleanup_keeps_everything_when_pinned_dirs_cannot_be_checked(self):
        """续做 2：Claude Code 的清理（只留两代）跟别的家同一规矩——查不了还有哪些任务钉着就一个都不删。不在服务里用 updates.py（没人接查钉住的函数）
        就是查不了；以前当成“没有任务钉着”，任务钉住的那一版第二次换版就被删掉，下一轮静默换成新版。"""
        up = self.b.updates; real, orig = up.pinned_dirs, os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', orig)
        up.pinned_dirs = None; self.addCleanup(setattr, up, 'pinned_dirs', real)
        bins = self.claude_bins(('2.1.0', '2.2.0', '2.3.0', '2.4.0'))
        up.use_claude('2.1.0'); up.use_claude('2.2.0'); up.use_claude('2.3.0')
        self.assertTrue(all(os.path.exists(p) for v, p in bins.items() if v != '2.4.0'), '查不了：一个都不删')
        up.pinned_dirs = real   # 服务里 bridge 接上的那一个
        up.use_claude('2.4.0')
        self.assertEqual({v for v, p in bins.items() if os.path.exists(p)}, {'2.3.0', '2.4.0'}, '查得了、没有任务钉着：照常只留两代')


class FailClosedTest(Base):
    """第三轮审查（主幕僚裁定：拿不准就不删、不换，并把原因告诉主人）：版本记录读坏了、有一份任务记录读不出来，都不当空、不删、不换。"""

    def iso_bins(self, name, versions):
        """独立目录里的几版假程序（测试自己的 ISO_BASE 下）；返回 版本 -> 程序路径。"""
        out = {}
        for v in versions:
            p = os.path.join(self.au.iso_dir(name, v), name); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); out[v] = p
        return out

    def broken_record(self):
        """把实例的版本记录写坏（不是 JSON）。"""
        os.makedirs(os.path.dirname(self.au.F), exist_ok=True)
        with open(self.au.F, 'w') as f: f.write('{bad json')

    def unreadable(self, tid):
        """把一份任务记录写坏（不是 JSON）。"""
        with open(os.path.join(self.b.tasks.tdir(tid), 'task.json'), 'w') as f: f.write('{bad json')

    def test_a_broken_version_record_is_not_read_as_empty_and_never_overwritten(self):
        """第 1 条：state() 读不出来抛 RecordBroken（以前吞成空记录）；改记录的入口读坏就不写，盘上那一份原样留着（以前下一次写盘就把在用的 live 盖没了）；
        只读的查法按这个进程最后一次读好的那一份答；清理旧版一个都不删。"""
        self.au.note('agy', live={'v': '1.6.0', 'bin': self.bins['agy'], 'prev': None}); before = self.au.live('agy')
        self.broken_record()
        with self.assertRaises(self.au.RecordBroken): self.au.state()
        for write in (lambda: self.au.note('agy', checked=1), lambda: self.au.put_top(last=1), lambda: self.au.claim('agy'), lambda: self.au.history({"ts": 1})):
            with self.assertRaises(self.au.RecordBroken): write()
        with open(self.au.F) as f: self.assertEqual(f.read(), '{bad json', '坏文件没被盖掉')
        self.assertEqual(self.au.live('agy'), before, '在用的是哪一版：按最后一次读好的答，不当成没换过')
        pins = self.iso_bins('agy', ['1.1.0', '1.2.0', '1.6.0'])
        with self.assertRaises(self.au.RecordBroken): self.au.prune('agy', keep=1)
        self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, set(pins), '版本记录坏了：不删任何版本目录')

    def test_the_owner_is_told_the_record_is_broken_where_and_what_to_do(self):
        """第 1 条：服务每一拍先读盘，坏了这一拍什么都不做，私聊主人一条“坏了、在哪、怎么办”，同一次坏法只发一遍；/agents 的命令、/status、列表、卡片按钮也回这句话。"""
        told, decide = [], lambda kind, **kv: None
        self.new['pi'] = '1.8.0'; self.have['pi'] = '1.7.0'
        self.broken_record()
        for _ in range(3): self.au.tick({'enabled': True}, self.conf, lambda text: told.append(text) or True, decide)
        self.assertEqual(len(told), 1, '同一次坏法只发一遍')
        for word in ('坏了', self.au.F, '/agents check'): self.assertIn(word, told[0])
        self.assertEqual((self.iso, self.fetched), ([], []), '坏了就不查、不开始换版本')
        self.assertIn(self.au.F, self.au.status_line(self.conf, lang='zh')); self.assertIn('坏了', self.au.list_text(self.conf, lang='zh'))
        self.assertEqual(self.au.card_rows(self.conf), [], '不出卡片（没有“更新”按钮）')
        self.assertIn('坏了', self.au.command('/agents check', self.conf, True, lambda n: [], {}, lambda text: told.append(text) or True, decide, lang='zh'))
        self.assertEqual((self.iso, len(told)), ([], 1), '/agents check 不放后台')
        ok, why = self.au.request_update('pi', self.conf, lambda n: [], {}, lambda text: told.append(text) or True, decide, lang='zh')
        self.assertEqual((ok, '坏了' in why), (False, True), '卡片按钮、/agents update 也不开始')
        os.remove(self.au.F)   # 修好（主人把坏文件挪走）：下一拍照常，再坏再告诉
        self.au.tick({'enabled': True}, self.conf, lambda text: told.append(text) or True, decide)
        self.assertFalse(any('坏了' in x for x in told[1:]), '修好以后不再说坏了'); self.assertTrue(self.fetched, '照常查版本')

    def test_the_owner_is_told_again_when_the_record_breaks_again_after_a_recovery(self):
        """第四轮重做第 3 条：记录恢复可读以后清掉“已报过”；再坏——哪怕是同一种坏法——再报一次（以前修好以后没清，同一种坏法就再也不报了）。"""
        told = []
        self.broken_record()
        for _ in range(3): self.au.tick({'enabled': True}, self.conf, lambda text: told.append(text) or True, None)
        self.assertEqual(len(told), 1, '同一次坏法只发一遍')
        with open(self.au.F, 'w') as f: json.dump({'agents': {}, 'history': []}, f)   # 修好：读得出来了
        self.au.state()
        self.broken_record()   # 同一种坏法又来一次
        for _ in range(2): self.au.tick({'enabled': True}, self.conf, lambda text: told.append(text) or True, None)
        self.assertEqual(len(told), 2, '修好以后再坏，再告诉一次'); self.assertEqual(told[0], told[1], '还是那句坏了、在哪、怎么办')

    def test_the_task_runner_fails_the_task_when_the_record_is_broken(self):
        """第 1 条：任务 runner 开工前解析在用的程序，版本记录读坏了按失败收尾（走 tasks.update，事件里带原因和办法），不留在 running、不带着拿不准的版本开工。"""
        tk = self.b.tasks
        t = self.e.task(agent='claude', status='running'); self.broken_record()
        tk.run(t['id'])
        after = tk.load(t['id'])
        self.assertEqual(after['status'], 'failed'); self.assertNotIn('prog', after, '拿不准是哪一版就不钉、不开工')
        text = '\n'.join(e['text'] for e in tk.events(t['id']) if e['kind'] == 'failed')
        self.assertIn('BLOCKED', text); self.assertIn(self.au.F, text); self.assertIn('agents-versions.json', text)
        with open(self.au.F) as f: self.assertEqual(f.read(), '{bad json', 'runner 不写这份记录')

    def test_one_corrupted_record_end_to_end_in_a_fresh_runner_process(self):
        """同一个坏法从头走一遍，是上一轮的 check/corrupt.py 当回归测试写进来的（复现脚本 repro_corrupt_versions_state.py 按裁定不改成不复现：
        它要求读坏以后 note 还把文件写成合法 JSON，跟“读坏就不写”相反）。版本记录先是好的、在用的是独立目录里的一版，读坏以后——在用的还是最后一次
        读好的那一版，不当成没换过；另起一个任务 runner 进程（新进程里没有读好的那一份可依）照常把任务按失败收尾、留下带原因的 failed 事件，不留在 running；
        改记录的入口读坏就抛、不盖盘上那一份；tick 两拍只告诉主人一次；/status、/agents 和命令都回这句话。"""
        new = self.iso_bins('agy', ['1.6.0'])['1.6.0']
        os.makedirs(os.path.dirname(self.au.F), exist_ok=True)
        with open(self.au.F, 'w') as f: json.dump({'agents': {'agy': {'live': {'v': '1.6.0', 'bin': new, 'prev': None}}}, 'history': []}, f)
        before = self.au.live('agy'); self.assertTrue(before, '前提：记录好的时候读到在用的那一版')
        self.broken_record()
        self.assertEqual(self.au.live('agy'), before, '在用的是哪一版：按最后一次读好的答，不当成没换过')
        tk = self.b.tasks
        t = self.e.task(agent='claude', status='running', session_started=True)   # 任务记录直接落盘：runner 是另一个进程，看不到这个进程里的任何东西
        r = subprocess.run([sys.executable, os.path.abspath(tk.__file__), 'run', str(t['id'])], cwd=self.au.ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(tk.load(t['id'])['status'], 'failed', (r.returncode, r.stderr[-400:]))
        text = '\n'.join(e['text'] for e in tk.events(t['id']) if e['kind'] == 'failed')
        self.assertTrue(text, '要有 failed 事件'); self.assertIn(self.au.F, text)
        with self.assertRaises(self.au.RecordBroken): self.au.note('agy', checked=123)
        with open(self.au.F) as f: self.assertEqual(f.read(), '{bad json', '坏文件没被盖掉')
        told = []
        for _ in range(2): self.au.tick({'enabled': True}, {}, lambda text: told.append(text) or True, None)
        self.assertEqual(len(told), 1, '同一次坏法只发一遍'); self.assertIn(self.au.F, told[0])
        self.assertIn('坏了', self.au.status_line({}, lang='zh')); self.assertIn('坏了', self.au.list_text({}, lang='zh'))
        self.assertIn('坏了', self.au.command('/agents check', {}, True, lambda n: [], {}, lambda text: True, None, lang='zh'))

    def test_an_unreadable_task_record_counts_as_pins_unknown_so_nothing_is_deleted(self):
        """第 2 条：有一份任务记录读不出来，钉住清单就算查不全（以前 all_tasks 静默跳过它，当成没人钉）：清理旧版一个都不删。"""
        tk = self.b.tasks
        pins = self.iso_bins('agy', ['1.1.0', '1.2.0', '1.5.0'])
        t = self.e.task(agent='agy', status='waiting'); tk.update(t['id'], prog={'agent': 'agy', 'path': os.path.realpath(pins['1.1.0'])})
        self.assertEqual(self.b.agents_pins(), [os.path.realpath(pins['1.1.0'])])
        self.au.note('agy', live={'v': '1.5.0', 'bin': pins['1.5.0']})
        self.unreadable(t['id'])
        self.assertEqual([x['id'] for x in tk.all_tasks()], [], '别的查法照旧跳过读不出来的')
        with self.assertRaises(tk.UnreadableTask): tk.all_tasks(strict=True)
        for hooked in (True, False):   # 服务里（bridge 接的查法）；不在服务里用（agent_updates 自己读任务记录）
            self.au.service_pins = self.b.agents_pins if hooked else None
            pins_now, why = self.au.task_pins()
            self.assertEqual((pins_now, bool(why)), ([], True), '查不全：原因非空')
            self.assertIsNone(self.au.pinned_dirs([self.au.iso_dir('agy', '1.1.0')]))
            self.au.prune('agy', keep=1)
            self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, set(pins), '拿不准：一个都不删')

    def test_retrying_the_same_version_does_not_reinstall_while_a_task_record_is_unreadable(self):
        """第 2 条：重装同一版会挪开、删掉旧目录——有一份任务记录读不出来就不知道有没有任务钉着它，不重装，说清原因。"""
        self.au.fetch_isolated = self.real_fetch
        self.au.exe = lambda prog: '/nonexistent/fake-npm'   # 假的 npm：装进暂存目录这一步不真跑（同版重试先装进暂存目录，读到版本号才看正式的目录在不在）
        self.au.run = lambda cmd, timeout=60, cwd=None: (0, 'pi 1.7.0\n') if cmd[1:] == ['--version'] else (0, 'added 1 package')
        prog = os.path.join(self.au.iso_dir('pi', '1.7.0'), 'node_modules', '.bin', 'pi'); os.makedirs(os.path.dirname(prog))
        with open(prog, 'w') as f: f.write('#!/bin/sh\n')
        os.chmod(prog, 0o755); inode = os.stat(prog).st_ino
        t = self.e.task(agent='pi', status='waiting'); self.b.tasks.update(t['id'], prog={'agent': 'pi', 'path': os.path.realpath(prog)})
        self.unreadable(t['id'])
        self.assertEqual(self.au.fetch_isolated('pi', '1.7.0')[:2], ([], ''))
        why = self.au.fetch_isolated('pi', '1.7.0')[2]
        self.assertEqual(('查不了' in why, 'unreadable' in why), (True, True), why)
        self.assertEqual(os.stat(prog).st_ino, inode, '目录没动'); self.assertNotIn('pi', self.iso, '没重装')


class SharedDirTest(Base):
    """版本目录在约定的共享位置 ~/.local/share/yonty-bot/<家>/<版本>/（Claude Code 是 …/claude/<版本>/，归 updates.py 管）：同一个系统用户下的实例共用一份，
    不挪进实例目录。"""

    def test_new_versions_go_under_the_shared_dir_by_convention(self):
        self.assertTrue(self.real_iso_base.endswith(os.path.join('.local', 'share', 'yonty-bot')), self.real_iso_base)
        self.assertEqual(self.real_base, os.path.join(self.real_iso_base, 'claude'), 'Claude Code 的版本根目录是同一个共享目录下的 claude/')
        self.au.ISO_BASE = self.real_iso_base; self.b.updates.BASE = self.real_base
        self.assertEqual(self.au.iso_dir('agy', '1.6.0'), os.path.join(self.real_iso_base, 'agy', '1.6.0'))
        self.assertEqual(self.au.iso_dir('devin', '3000.0.0'), os.path.join(self.real_iso_base, 'devin', '3000.0.0'))
        self.assertEqual(self.au.iso_dir('claude', '2.2.0'), os.path.join(self.real_base, '2.2.0'))

    def test_the_live_version_is_whatever_path_the_record_names(self):
        """在用的那一版认记录里的路径：不在版本根目录下的也照用；清理只看版本根目录下的。还没装过的（根目录不存在）清理不出错。"""
        outside = {}
        for v in ('1.1.0', '1.2.0', '1.5.0'):
            p = os.path.join(self.dir, 'elsewhere', 'agy', v, 'agy'); os.makedirs(os.path.dirname(p))
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); outside[v] = p
        self.au.note('agy', live={'v': '1.5.0', 'bin': outside['1.5.0'], 'prev': {'v': '1.2.0', 'bin': outside['1.2.0']}})
        self.au.prune('agy', keep=1)   # 版本根目录下还没有这一家：不出错
        self.assertTrue(all(os.path.exists(p) for p in outside.values()))
        self.assertEqual(self.au.argv0('agy', self.conf['agy']), [os.path.realpath(outside['1.5.0'])])

    def test_claude_code_live_version_outside_the_base_is_still_used_and_left_alone(self):
        """Claude Code（updates.py 管）同一规矩：记录里的 claude_bin 指向版本根目录以外的目录也照用，换上一版时它的目录不动（清理只看版本根目录下的）。"""
        up, path0 = self.b.updates, os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', path0)
        self.assertEqual(self.au.iso_dir('claude', '2.2.0'), os.path.join(up.BASE, '2.2.0'))
        old = os.path.join(self.dir, 'elsewhere', 'claude', '2.1.0', 'node_modules', '.bin')
        os.makedirs(old); open(os.path.join(old, 'claude'), 'w').write('#!/bin/sh\n'); os.chmod(os.path.join(old, 'claude'), 0o755)
        up.put(claude_bin=old)
        new = up.claude_exe('2.2.0'); os.makedirs(new); open(os.path.join(new, 'claude'), 'w').write('#!/bin/sh\n'); os.chmod(os.path.join(new, 'claude'), 0o755)
        up.use_claude('2.2.0')
        self.assertTrue(os.path.exists(os.path.join(old, 'claude')), '上一版的目录不动')
        self.assertEqual(self.au.live('claude'), {'v': '2.2.0', 'bin': os.path.join(new, 'claude'), 'prev': {'v': '2.1.0', 'bin': os.path.join(old, 'claude')}}, '在用的是新换上的那一版；上一版按记下的路径记（版本号从路径尾巴取），回滚时换回它')


PRIVATE = [  # 议题草稿一条都不能带的几类（约定 9）：用户名、群和用户的 ID、凭据路径、实例路径、家目录、聊天内容、任务内容、凭据本身
    ('用户名', '小王'), ('群 ID', 'oc_secret_group'), ('用户 ID', 'ou_secret_user'), ('@用户名', '@xiaowang'),
    ('凭据路径', '/home/nobody/.aws/credentials'), ('凭据文件', '/mnt/private/credentials.toml'),
    ('聊天内容', 'SECRET-CHAT-CONTENT'), ('任务内容', 'SECRET-TASK-BRIEF'), ('凭据', 'SECRET-TOKEN')]

ACP_ERROR = """#!%s
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    r = {'error': {'message': %r}} if m['method'] == 'session/new' else {'result': {'protocolVersion': 1}}
    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], **r}), flush=True)
"""


class SharedInstancesTest(Base):
    """第五轮第 B 条：版本目录是同一个系统用户下的实例共用的一份。每个实例在共享目录的 .instances/ 下登记自己；登记着的不止一个实例（目录都还在）时，
    清理旧版本一个都不删（别的实例在用哪一版、它的任务钉着哪一版这里查不到），告诉主人一次；只有一个实例（别的登记的目录已经没了）照常清。"""
    SENTENCE = '同一用户下有几个实例在共用 Agent 版本目录，旧版本不自动清理'

    def iso_bins(self, name='agy', versions=('1.1.0', '1.2.0', '1.4.0', '1.5.0')):
        out = {}
        for v in versions:
            p = os.path.join(self.au.iso_dir(name, v), name); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755); out[v] = p
        return out

    def registry(self):
        """共享目录下登记着的 实例目录 -> 文件名。"""
        d = os.path.join(self.au.ISO_BASE, self.au.INSTANCES)
        return {open(os.path.join(d, f)).read().strip(): f for f in os.listdir(d) if re.fullmatch(r'[0-9a-f]{16}', f)} if os.path.isdir(d) else {}

    def other_instance(self, sub='other'):
        """共用这个目录的另一个实例：登记一个文件（名字是它实例目录真实路径的哈希、内容是真实路径），实例目录在。"""
        p = os.path.join(self.dir, sub); os.makedirs(p, exist_ok=True)
        d = os.path.join(self.au.ISO_BASE, self.au.INSTANCES); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, hashlib.sha1(os.path.realpath(p).encode()).hexdigest()[:16]), 'w') as f: f.write(os.path.realpath(p))
        return p

    def test_this_instance_registers_itself_and_a_single_instance_cleans_up_as_usual(self):
        pins = self.iso_bins(); self.au.service_pins = lambda: []
        self.assertEqual(self.registry(), {}, '还没往共享目录里装过的：不去建登记目录')
        self.au.note('agy', live={'v': '1.5.0', 'bin': pins['1.5.0'], 'prev': {'v': '1.4.0', 'bin': pins['1.4.0']}})
        self.au.prune('agy', keep=2)
        self.assertEqual(self.registry(), {os.path.realpath(self.au.ROOT): hashlib.sha1(os.path.realpath(self.au.ROOT).encode()).hexdigest()[:16]}, '清理时把自己登记上：实例目录的真实路径')
        self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, {'1.4.0', '1.5.0'}, '只登记着这一个实例：照原规矩清')

    def test_nothing_is_cleaned_up_while_another_instance_shares_the_directory(self):
        pins = self.iso_bins(); self.au.service_pins = lambda: []
        self.au.note('agy', live={'v': '1.5.0', 'bin': pins['1.5.0'], 'prev': {'v': '1.4.0', 'bin': pins['1.4.0']}})
        rdy = os.path.join(self.au.iso_dir('agy', '1.6.0'), 'agy'); os.makedirs(os.path.dirname(rdy))
        with open(rdy, 'w') as f: f.write('#!/bin/sh\n')
        self.other_instance()
        self.assertTrue(self.au.shared_hold(), '别的实例的目录还在：算共用')
        self.au.prune('agy', keep=2); self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, set(pins), '清理旧版：一个都不删')
        self.au.note('agy', ready={'v': '1.6.0', 'bin': rdy, 'steps': []}); self.au.drop_ready('agy')
        self.assertIsNone(self.au.state()['agents']['agy'].get('ready'), '自己的记录照旧丢'); self.assertTrue(os.path.exists(rdy), '别的实例可能正在用这个目录：不删')

    def test_retrying_the_same_version_does_not_touch_the_directory_while_shared(self):
        """同版重试会挪开、换掉这一版的目录，开头还清暂存目录：别的实例可能正在用它、正在装，共用着一个都不动；只剩本实例时照旧重装、照旧清。"""
        self.au.fetch_isolated = self.real_fetch; self.au.exe = lambda prog: '/nonexistent/fake-npm'   # 真的那一条：假的 npm、假的 --version
        def fake_run(cmd, timeout=60, cwd=None):
            if 'install' in cmd:
                p = os.path.join(cmd[cmd.index('--prefix') + 1], 'node_modules', '.bin', 'pi'); os.makedirs(os.path.dirname(p))
                with open(p, 'w') as f: f.write('#!/bin/sh\n')
                os.chmod(p, 0o755); return 0, 'added 1 package'
            return (0, 'pi 1.7.0\n') if cmd[1:] == ['--version'] else (0, '')
        self.au.run = fake_run
        prog = os.path.join(self.au.iso_dir('pi', '1.7.0'), 'node_modules', '.bin', 'pi'); os.makedirs(os.path.dirname(prog))
        with open(prog, 'w') as f: f.write('#!/bin/sh\n')
        os.chmod(prog, 0o755); inode = os.stat(prog).st_ino
        stage = os.path.join(self.au.ISO_BASE, 'pi', '.stage-leftover'); os.makedirs(stage)   # 像是上次装到一半留下的暂存目录（也可能是别的实例正在装的）
        other = self.other_instance()
        self.assertEqual(self.au.fetch_isolated('pi', '1.7.0')[:2], ([], ''))
        why = self.au.fetch_isolated('pi', '1.7.0')[2]; self.assertTrue(why.startswith('1.7.0') and '共用' in why, why)
        self.assertEqual(os.stat(prog).st_ino, inode, '目录没动'); self.assertTrue(os.path.isdir(stage), '暂存目录也不清')
        shutil.rmtree(os.path.join(self.au.ISO_BASE, self.au.INSTANCES)); shutil.rmtree(other)   # 只剩这一个实例了
        self.assertEqual(self.au.fetch_isolated('pi', '1.7.0')[1:], ('1.7.0', ''), '没被钉住：照旧重装')
        self.assertNotEqual(os.stat(prog).st_ino, inode, '换上了新装的'); self.assertFalse(os.path.isdir(stage), '照旧清掉暂存目录')

    def test_claude_code_cleanup_stops_too(self):
        """Claude Code（updates.use_claude 清理，经 bridge 接上的 updates.shared_hold）同一规矩：共用着一个都不删；别的实例的目录没了，照常只留两代。"""
        up, orig = self.b.updates, os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', orig)
        bins = {v: os.path.join(up.claude_exe(v), 'claude') for v in ('2.1.0', '2.2.0', '2.3.0')}
        for p in bins.values(): os.makedirs(os.path.dirname(p), exist_ok=True); open(p, 'w').write('#!/bin/sh\n')
        up.use_claude('2.1.0'); up.use_claude('2.2.0'); self.other_instance(); up.use_claude('2.3.0')
        self.assertTrue(os.path.exists(bins['2.1.0']), '共用着：两代以外的旧版目录也不删')
        shutil.rmtree(os.path.join(self.au.ISO_BASE, self.au.INSTANCES)); shutil.rmtree(self.other_instance('removed'))
        up.use_claude('2.2.0')
        self.assertFalse(os.path.exists(bins['2.1.0']), '别的实例的目录没了：照常只留两代')

    def test_a_registered_instance_whose_dir_is_gone_does_not_count(self):
        pins = self.iso_bins(); self.au.service_pins = lambda: []
        p = self.other_instance('removed'); shutil.rmtree(p)
        self.assertFalse(self.au.shared_hold(), '登记着、实例目录已经没了：不算共用')
        self.au.note('agy', live={'v': '1.5.0', 'bin': pins['1.5.0'], 'prev': {'v': '1.4.0', 'bin': pins['1.4.0']}})
        self.au.prune('agy', keep=2)
        self.assertEqual({v for v, p in pins.items() if os.path.exists(p)}, {'1.4.0', '1.5.0'}, '只剩这一个实例：照原规矩清')

    def test_an_instance_with_updates_switched_off_registers_too(self):
        """/updates off 的实例不自动换版本，可它的任务照样钉着某一版：每一拍照样登记自己，共用着也照样说一次。"""
        self.iso_bins(); told = []
        self.au.tick({'enabled': False}, self.conf, lambda t: told.append(t) or True, self.decide)
        self.assertIn(os.path.realpath(self.au.ROOT), self.registry(), '关了自动更新也登记')
        self.assertEqual(told, [], '只登记着这一个实例：没什么可说')
        self.other_instance()
        self.au.tick({'enabled': False}, self.conf, lambda t: told.append(t) or True, self.decide); self.au.tick({'enabled': False}, self.conf, lambda t: told.append(t) or True, self.decide)
        self.assertEqual([x for x in told if self.SENTENCE in x], [told[0]], '共用着：说一次')

    def test_the_owner_is_told_once(self):
        self.other_instance(); told = []
        tick = lambda send: self.au.tick({'enabled': True}, self.conf, lambda t: told.append(t) or send, self.decide)
        tick(False); self.assertEqual(len(told), 1); self.assertIn(self.SENTENCE, told[0])
        self.assertFalse(self.au.state().get('shared_told'), '没发成不记')
        tick(True); tick(True)
        self.assertEqual([x for x in told if self.SENTENCE in x], [told[0], told[1]], '没发成的那一次不算：发成了记下，以后不再发'); self.assertTrue(self.au.state().get('shared_told'))


class IssueDraftTest(Base):
    """审查“不能合”第 4 条：议题草稿只用约定 9 列的字段拼；自测的说明进草稿之前脱敏——程序输出的原文、报错原文一律不进，每一类私人信息都造到。"""

    def setUp(self):
        super().setUp()
        self.private = PRIVATE + [('实例路径', self.au.ROOT), ('家目录', os.path.expanduser('~'))]
        self.sensitive = ' '.join(x for _, x in self.private)

    def assert_clean(self, name='pi', v='1.8.0', versions='| 1.7.0 → 1.8.0 |'):
        ok, draft = self.au.issue_draft(name, {'version': '5.3.0'})
        self.assertTrue(ok, draft)
        for kind, x in self.private: self.assertNotIn(x, draft, kind + '进了议题草稿')
        self.assertNotIn('SECRET-', draft); self.assertNotIn('secret_', draft)
        body = open(os.path.join(self.au.ISSUE_DIR, f'{name}-{v}.md'), encoding='utf-8').read()
        self.assertEqual(draft, body, '发给主人的就是存下来的这一份')
        self.assertIn(f'/agents drill {name}', body); self.assertIn(versions, body); self.assertIn('不进议题', body)
        self.assertEqual([l[2:].split(' | ')[0].strip() for l in body.splitlines()[4:]], ['哪家程序', '从哪版到哪版', '操作系统和机器架构', '哪一步没过', '说明', '复现用的演练命令', 'Yonty Bot 的版本'])
        return body

    def failing_version(self):
        """装出来的那一份 --version 读不出版本号：输出原文里什么私人信息都有。末尾另放一个稳定标记：给主人看的说明只留输出末尾 160 字，
        TMPDIR 很长时靠前的 SECRET-CHAT-CONTENT 会被截掉，这个标记保证断言不依赖临时目录长短。"""
        real = self.fake_run
        raw = 'pi: ' + self.sensitive + ' SECRET-RAW-OUTPUT-TAIL'
        self.au.run = lambda cmd, timeout=60, cwd=None: (1, raw) if cmd[1:] == ['--version'] and any(os.path.realpath(pp) == cmd[0] for _, pp, _ in self.extra) else real(cmd, timeout, cwd)

    def test_issue_text_unknown_version_shows_unknown_words(self):
        """记录里的版本号读不出（v、from 都是空串）：草稿抬头和“从哪版到哪版”写“版本未知”，不留 ?、不出双空格；有具体版本号时一字不变。"""
        fail = {'v': '', 'from': '', 'step': '版本号', 'public': '没过'}; meta = {'version': '5.3.0'}
        text_zh = self.au.issue_text('pi', fail, meta, lang='zh')
        self.assertIn('# Pi 版本未知 的适配自测没过', text_zh); self.assertIn('| 版本未知 → 版本未知 |', text_zh)
        self.assertNotIn('?', text_zh); self.assertNotIn('  ', text_zh); self.assertIn('版本未知', text_zh)
        text_en = self.au.issue_text('pi', fail, meta, lang='en')
        self.assertIn('# Pi version unknown failed the compatibility self-test', text_en); self.assertIn('| version unknown → version unknown |', text_en)
        self.assertNotIn('?', text_en); self.assertNotIn('  ', text_en); self.assertIn('version unknown', text_en)
        known = {'v': '1.8.0', 'from': '1.7.0', 'step': '版本号', 'public': '没过'}
        self.assertIn('# Pi 1.8.0 的适配自测没过', self.au.issue_text('pi', known, meta, lang='zh')); self.assertIn('| 1.7.0 → 1.8.0 |', self.au.issue_text('pi', known, meta, lang='zh'))
        self.assertNotIn('版本未知', self.au.issue_text('pi', known, meta, lang='zh')); self.assertNotIn('version unknown', self.au.issue_text('pi', known, meta, lang='en'))

    def test_raw_output_in_a_version_step_never_reaches_the_draft(self):
        """版本号读不出来是没测成（ok=None），不算没过：原文只留在本机历史步骤说明里，不写 fail、没有议题草稿可写。"""
        self.new['pi'] = '1.8.0'; self.failing_version()
        self.au.check(self.conf, self.decide); ok, text = self.au.roll('pi', self.conf, lambda n: [], {}, self.decide)
        self.assertEqual((ok, text), (None, ''), '版本读不出属于没测成，不算适配失败')
        self.assertIsNone((self.au.state()['agents'].get('pi') or {}).get('fail'))
        steps = self.au.state()['history'][-1]['steps']
        version = next(s for s in steps if s['step'] == '版本号')
        self.assertIsNone(version['ok']); self.assertIn('SECRET-RAW-OUTPUT-TAIL', version['detail'], '前提：给主人看的说明带着输出原文，主人排错要看')
        self.assertEqual(self.au.state()['agents']['pi']['untested']['v'], '1.8.0')
        ok, draft = self.au.issue_draft('pi', {'version': '5.3.0'})
        self.assertFalse(ok); self.assertIn('没有自测没过的记录', draft)
        self.assertNotIn('SECRET-RAW-OUTPUT-TAIL', draft); self.assertNotIn('secret_', draft)

    def test_raw_output_from_the_installer_never_reaches_the_draft(self):
        self.new['devin'] = '3000.17.0'; self.iso_fail = self.sensitive
        self.au.check(self.conf, self.decide); ok, text = self.au.roll('devin', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok); self.assertIn('没换成：安装，' + self.sensitive[:5], text)
        body = self.assert_clean('devin', '3000.17.0', '| 3000.16.16 → 3000.17.0 |')
        self.assertIn('| 说明 | 没装成（安装程序的输出原文不进议题） |', body)

    def test_raw_output_from_the_guard_probe_never_reaches_the_draft(self):
        self.new['devin'] = '3000.17.0'
        self.au.guard_probe = lambda *a, **k: (False, '护栏自检：护栏失效——钩子回了拒绝，命令还是执行了；输出末尾：' + self.sensitive, True)
        self.au.check(self.conf, self.decide); ok, text = self.au.roll('devin', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok); self.assertIn('oc_secret_group', text)
        body = self.assert_clean('devin', '3000.17.0', '| 3000.16.16 → 3000.17.0 |')
        self.assertIn('| 哪一步没过 | 护栏自检 |', body); self.assertIn('| 说明 | 护栏自检没过或没测成（程序输出的原文不进议题） |', body)

    def test_raw_error_from_the_acp_handshake_never_reaches_the_draft_but_missing_options_do(self):
        """ACP 回的错误原文不进草稿；缺哪个选项是 deps.json 里写的名字，是公开事实，照写。"""
        conf = {'bin': self.dir, 'model': 'm'}
        p = os.path.join(self.dir, 'acp-rude'); open(p, 'w').write(ACP_ERROR % (sys.executable, 'not logged in as 小王; ' + self.sensitive)); os.chmod(p, 0o755); self.bins['devin'] = p
        steps = self.au.probe_steps('devin', dict(conf, bin=p), {'devin': dict(conf, bin=p)}, argv=[p], want='3000.16.16')
        acp = next(x for x in steps if x['step'] == 'ACP 会话')
        self.assertFalse(acp['ok']); self.assertIn('小王', acp['detail'], '前提：给主人看的说明带着报错原文')
        self.assertEqual(acp['public'], 'ACP 没握上手或没开成会话（程序回的报错原文不进议题）')
        self.au.note('devin', fail=dict(self.au.fail_row(acp, '3000.17.0'), **{'from': '3000.16.16'}))
        body = self.assert_clean('devin', '3000.17.0', '| 3000.16.16 → 3000.17.0 |')
        self.assertIn('| 说明 | ACP 没握上手或没开成会话（程序回的报错原文不进议题） |', body)
        p2 = os.path.join(self.dir, 'acp-few'); open(p2, 'w').write(SCRIPT_ACP % (['model'],)); os.chmod(p2, 0o755); self.bins['devin'] = p2
        steps = self.au.probe_steps('devin', dict(conf, bin=p2), {'devin': dict(conf, bin=p2)}, argv=[p2], want='3000.16.16')
        acp = next(x for x in steps if x['step'] == 'ACP 会话')
        self.assertEqual((acp['ok'], acp['detail']), (False, 'ACP 会话的选项里没有：thought_level、speed'))
        self.assertEqual(acp['public'], acp['detail'], '缺的选项是公开事实')

    def test_drill_and_after_upgrade_records_are_drafted_the_same_way(self):
        """演练、升级后自测记下的没过记录走同一个写法：草稿只取 public。"""
        self.au.guard_probe = lambda *a, **k: (False, '护栏自检：护栏失效——钩子回了拒绝，命令还是执行了；输出末尾：' + self.sensitive, True)
        text = self.au.drill('devin', self.conf, {'version': '5.3.0'}, self.decide)
        self.assertIn('ou_secret_user', text, '前提：给主人看的带着原文'); self.assertIn('| 说明 | 护栏自检没过或没测成', self.assert_clean('devin', '3000.16.16', '| 3000.16.16 → 3000.16.16 |'))
        self.au.after_upgrade(self.conf, '5.3.0', lambda t: True, self.decide)
        self.assertIn('| 说明 | 护栏自检没过或没测成', self.assert_clean('devin', '3000.16.16', '| 3000.16.16 → 3000.16.16 |'))

    def test_draft_uses_only_the_public_fields_and_never_old_details(self):
        """草稿只由约定 9 列的那几项拼：记录里别的键、历史都不拷；老记录没有 public 的，说明写“不进议题”那句，不拿 detail 顶。"""
        self.au.note('pi', fail={"v": "1.8.0", "from": "1.7.0", "step": "--help", "detail": self.sensitive, "ts": time.time(), "log": self.sensitive, "output": self.sensitive})
        self.au.record('pi', self.sensitive, self.sensitive, False, [{"detail": self.sensitive}])
        body = self.assert_clean()
        self.assertIn('| 说明 | 这一步的说明带着程序输出的原文，不进议题；本机发 /agents drill pi 能重看。 |', body)
        self.au.note('pi', fail={"v": "1.8.0", "step": "--help", "detail": "x", "public": ["不是字符串"], "ts": time.time()}); self.assert_clean(versions='| 版本未知 → 1.8.0 |')

    def test_scrub_is_the_last_line_of_defence_for_each_private_kind(self):
        """兜底和模式包的议题草稿共用 app/scrub.py 那一份（批 B 合进来以后不再各写一套）：同一类私人信息换出同一个记号；密钥类的串遮到行尾；
        单独出现的常见令牌打码；带空格的绝对路径整段吃掉；实例目录、以家目录或 ~ 开头的路径整段换成记号，不留后半段。"""
        scrub = lambda x: self.au.scrub(x, 'zh')
        for kind, x in self.private:   # 光靠样子认得出的这几类；光认不出的（用户名、聊天和任务内容）靠上面那几条：原文根本不进说明
            if kind in ('用户名', '聊天内容', '任务内容', '凭据'): continue
            out = scrub('前 ' + x + ' 后')
            self.assertNotIn(x, out, kind); self.assertRegex(out, r'^前 <[^<>]+> 后$', (kind, out))
        self.assertNotIn('https://x.invalid/a?b=1', scrub('见 https://x.invalid/a?b=1'))
        self.assertEqual(scrub('token=abc password: xy\nkey: z'), 'token=***\nkey: ***')   # 遮到行尾：同一行后面跟着的也不留
        self.assertEqual(scrub('FAILED credential seen: sk-live-secret-123 tail'), 'FAILED credential seen: *** tail')
        self.assertEqual(scrub('at /srv/private dir/prod-credential.txt then'), 'at <路径> then')
        self.assertEqual(scrub(self.au.ROOT + '/state/x'), '<实例目录>')
        self.assertEqual(scrub(os.path.expanduser('~') + '/.aws/credentials 后失败'), '<家目录> 后失败')   # 以家目录开头的整段换：凭据文件名那一截不留
        self.assertEqual(self.au.scrub('see ~/a by ou_abc123 @bob', 'en'), 'see <home> by <ID> <username>')   # 英文实例的记号也是英文
        for keep in ('读出来是 3000.99.0，不是 3000.17.0', '没有我们要用的参数：--agent-dir、--session-dir', 'ACP 会话的选项里没有：model、thought_level'):
            self.assertEqual(scrub(keep), keep)

    def test_scrub_boundaries_with_cjk_neighbours(self):
        """脱敏边界只看英文字母数字下划线：紧挨汉字的 ID、令牌、认证、用户名、家目录都遮得住，旁边的汉字一个不少；中文斜杠词不误伤。"""
        scrub = lambda x: self.au.scrub(x, 'zh')
        samples = [
            ('ou_abcdef1234', '<ID>'), ('sk-abcdef123456', '***'), ('ghp_ABCDEFGHIJKLMNOPQRST', '***'),
            ('github_pat_ABCDEFGHIJKLMNOPQRST', '***'), ('AKIAABCDEFGHIJKLMNOP', '***'),
            ('xoxb-12345678-abcdefgh', '***'), ('AIza' + 'a' * 32, '***'),
            ('eyJabcdefghij.abcdefghij.abcde', '***'), ('Bearer abcdef123', '***'), ('@bob', '<用户名>'),
            ('/home/alice/x', '<家目录>'), ('~/a/b', '<家目录>'),
        ]
        for x, ph in samples:
            for pre in ('', ' ', '负', '，', '('):
                for suf in ('', ' ', '处', '。', ')'):
                    out = scrub(pre + x + suf)
                    with self.subTest(x=x, pre=pre, suf=suf):
                        self.assertNotIn(x, out); self.assertIn(ph, out)
                        if pre: self.assertIn(pre, out)
                        if suf and (suf, ph) != ('处', '<家目录>') and (suf, x[:6]) != (')', 'Bearer'): self.assertIn(suf, out)   # 路径后面紧挨的汉字分不清是不是文件名，Bearer 后面的半角括号分不清是不是令牌，都跟着遮
        for x, gone in (('见~/work/张三合同.pdf', '张三'), ('在/home/张三/客户名单', '名单'), ('用/home/a/文档/李四.md打开', '李四'),
                        ('头是Bearer "abc$def"', 'def'), ('认证Basic a|b!c', 'b!c')):
            with self.subTest(x=x): self.assertNotIn(gone, scrub(x))
        self.assertEqual(scrub('主人/同事/主控'), '主人/同事/主控')
        self.assertEqual(scrub('普通中文和代码 x = foo_bar(1)'), '普通中文和代码 x = foo_bar(1)')
        for x in ('ou_abcdef1234', 'sk-abcdef123456', 'Bearer abcdef123', '@bob', '/home/alice/x'):
            for pre in ('a', '7', '_'):
                self.assertIn(x, scrub(pre + x), '紧挨英文字母数字下划线的不是单独的 ID/令牌/用户名/家目录')

    def test_scrub_masks_feishu_app_id_and_whole_email(self):
        """飞书应用 ID（cli_…）和邮箱整段遮：应用 ID 紧挨汉字也遮得住、不吞汉字；中文邮箱名不留前缀；网址、普通 @用户名、不带点的 @foo 不受影响；
        cli_args 这类名字不当应用 ID；PATH 的左边界不动（主人/同事/主控）。"""
        scrub = lambda x: self.au.scrub(x, 'zh')
        for pre, suf in (('', ''), ('令牌', '调用接口失败'), (' ', ' '), ('（', '）')):
            with self.subTest(pre=pre, suf=suf): self.assertEqual(scrub(pre + 'cli_a1b2c3d4e5f6g7h8' + suf), pre + '<ID>' + suf)
        for x in ('foo@bar.com', 'first.last+tag@sub.example.co.uk'):
            for pre, suf in (('', ''), ('联系', '，'), (' ', ' ')):
                with self.subTest(x=x, pre=pre, suf=suf): self.assertEqual(scrub(pre + x + suf), pre + '<邮箱>' + suf)
        for x in ('张三@qq.com', '李四.name+工作@company.example.cn'):
            for pre, suf in (('', ''), (' ', ' '), ('联系', '，')):   # 中文邮箱名前面紧挨着的汉字分不清是不是名字的一部分，照 replay 的口径一起遮，宁可多遮
                out = scrub(pre + x + suf)
                with self.subTest(x=x, pre=pre, suf=suf): self.assertEqual(out, ('<邮箱>' if pre == '联系' else pre + '<邮箱>') + suf)
        self.assertEqual(self.au.scrub('mail foo@bar.com end', 'en'), 'mail <email> end')
        self.assertEqual(scrub('见 https://x.invalid/a?b=1'), '见 <链接>')
        self.assertEqual(scrub('@bob 张三'), '<用户名> 张三'); self.assertEqual(scrub('邮件给 @ops 组'), '邮件给 <用户名> 组')
        self.assertEqual(scrub('foo@bar'), 'foo@bar')   # 域名不带点不是邮箱，照旧不当 @用户名、也不动
        self.assertEqual(scrub('xcli_a1b2c3d4e5f6'), 'xcli_a1b2c3d4e5f6', '紧挨英文字母的不是单独的 ID')
        for keep in ('cli_args', 'cli_init', '参数是 client_id 不是应用 ID', '主人/同事/主控'):
            with self.subTest(keep=keep): self.assertEqual(scrub(keep), keep)

    def test_scrub_stays_fast_on_long_runs(self):
        """10 万字的长串（点、字母、汉字，带不带 @）线性扫过：邮箱的本地段不能每退一格从头再试一遍。"""
        for x in ('.' * 100000, 'a' * 100000, '张' * 100000, 'a' * 50000 + '@', '.' * 50000 + '@' + 'b' * 10, ('a.b+' * 25000) + '@x', '张三.' * 25000 + '@x.y'):
            t0 = time.time(); self.au.scrub(x, 'zh'); dt = time.time() - t0
            with self.subTest(x=x[:6] + '…' + x[-4:]): self.assertLess(dt, 2.0, f'{dt:.2f}s')

    def test_issue_draft_never_keeps_the_tail_of_a_home_path(self):
        """第四轮审查复现 repro_issue_scrub_home_suffix：说明那一格里以家目录开头的路径以前只换前缀，<家目录>/.aws/credentials 的后半段照留进草稿。
        现在整段换成家目录的记号；实例目录、源码目录、~ 开头的、临时目录下的同样不留后半段。"""
        home = os.path.expanduser('~')
        for public, want in (('读到 ' + home + '/.aws/credentials 后失败', '读到 <家目录> 后失败'), (self.au.ROOT + '/state/x', '<实例目录>'),
                             ('见 ' + home + '/private-upstream/repo', '见 <家目录>'), ('见 ~/.ssh/id_rsa 和 /tmp/yb-x/credentials.toml', '见 <家目录> 和 <家目录>')):
            self.au.note('pi', fail={"v": "1.8.0", "from": "1.7.0", "step": "版本号", "detail": "raw output", "public": public, "ts": time.time()})
            ok, draft = self.au.issue_draft('pi', {'version': '5.3.0'}); self.assertTrue(ok, draft)   # 记录里有 public：说明那一格就是它过兜底的结果（不走 assert_clean，它要的是“不进议题”那句）
            self.assertIn('| 说明 | ' + want + ' |', draft)
            for kind, x in self.private: self.assertNotIn(x, draft, kind)
            self.assertNotIn(home, draft); self.assertNotIn('.aws', draft); self.assertNotIn('private-upstream', draft)


class PausedAgreeTest(Base):
    """agents.paused（派活那边读）和 agent_updates.paused_why（/agents 那边读）读同一份文件，各写了一份判断：这里锁住两边一致。"""

    def both(self, name='agy'):
        tk = self.b.tasks
        w = self.au.paused_why(name); p = tk.agents.paused(tk._me(), name)
        return w, p

    def test_agree_in_every_state(self):
        for label, kw, want in (('没记录', {}, False), ('暂停', {'paused': '探针没过'}, True), ('正在更新', {'updating': time.time()}, True),
                                ('更新标记过期', {'updating': time.time() - self.au.STALE_S - 60}, False)):
            self.au.note('agy', installed='1.5.25', paused=None, updating=None); self.au.note('agy', **kw)
            w, p = self.both()
            self.assertEqual(bool(w), want, label); self.assertEqual(bool(p), want, label)
            if want: self.assertIn(w, p)   # 派活那边的话是“暂停派活：”或“正在更新，先不派活”，原因对得上
        self.au.note('agy', updating=time.time() - 3 * 3600)   # 两边的过期线要是同一条
        self.assertEqual(bool(self.both()[0]), bool(self.both()[1]))


class PausedAgentTest(Base):
    """暂停派活的 Agent：主控聊天的 /model 不换给它，主控设成它的那一轮不跑、说明原因。"""

    def pause(self, name='agy'): self.au.note(name, installed='1.6.0', paused='更新后自检没过：探针，--help 里没有我们要用的参数：--sandbox；先不派活')

    def test_model_switch_refused(self):
        self.b.tasks.T['agents'] = self.conf
        self.assertNotIn('暂停派活', self.b.service_command(self.e.ev('/model 主控 agy')))
        self.pause()
        self.assertIn('暂停派活', self.b.service_command(self.e.ev('/model 主控 agy')))
        self.assertIn('先不换', self.b.service_command(self.e.ev('/model 主控 agy')))

    def test_chat_turn_not_run(self):
        self.pause()
        out = self.b.run_agent_once({'agent': 'agy'}, 'k', {}, 'hi', True, True, 'c', False, None, 0, None)
        self.assertIn('暂停派活', out); self.assertIn('/model 主控 claude', out)
        self.assertEqual(self.e.streams, [])


class WiringTest(Base):
    def test_service_tick_runs_the_daily_check(self):
        """服务每分钟的更新线程里带着 Agent 程序的检测（和 Claude Code 等工具的检测并排）。"""
        got = []
        self.b.updates.tick = lambda *a, **k: None
        self.au.tick = lambda cfg, conf, tell, decide, **kw: got.append((cfg, sorted(conf), tell is self.b.owner_say, sorted(kw), kw.get("running") is self.b.agents_running))
        self.b.updates_kick()
        for _ in range(100):
            if got: break
            time.sleep(0.05)
        # 带的是实例运行中的 updates 配置（config.example.json 的 updates 有什么就带什么，比如 auto_patch、issue_repo），不是写死的一份
        self.assertEqual(got, [(dict(self.b.CFG['updates']), sorted(self.conf), True, ['lang', 'meta', 'running'], True)]); self.assertIsNot(got[0][0], self.b.CFG['updates'])

    def test_service_check_is_wired_in_for_callers_that_pass_no_running(self):
        """bridge 加载时把服务自己查在跑任务的函数放进来（现取，改 bridge 的名字这里也看得到）；调用方给了 running 就用调用方的。"""
        calls = []
        self.b.agents_running = lambda name: calls.append(name) or ['proj#3']
        self.assertEqual(self.au.service_running('devin'), ['proj#3']); self.assertEqual(calls, ['devin'])
        self.assertEqual(self.au.running_tasks('pi', None, self.decide), (['proj#3'], '')); self.assertEqual(calls, ['devin', 'pi'])
        self.assertEqual(self.au.running_tasks('pi', lambda n: []), ([], '')); self.assertEqual(calls, ['devin', 'pi'], '调用方给了 running 就不用服务自己的')
        self.assertEqual(self.decided, [])

    def test_upgrade_done_runs_the_self_test_on_every_agent_once(self):
        """约定 13：升级完成、结果报给主人以后，新服务对各家在用的版本跑一遍适配自测；一次升级只跑一遍。"""
        b = self.b
        b.save(b.UPGRADE_FILE, {"status": "done", "origin": {"channel": "feishu", "chat_id": "", "message_id": "", "sender_id": ""}, "from": "5.2.0", "to": "5.3.0",
                                "requested": time.time(), "updated": time.time()})
        b.upgrade_tick()
        self.assertTrue(b.load(b.UPGRADE_FILE, {}).get("agents_probed"))
        for _ in range(200):
            if len(self.au.state()["history"]) == 5: break
            time.sleep(0.05)
        self.assertEqual(sorted(h["kind"] for h in self.au.state()["history"]), ["after-upgrade"] * 5)
        b.upgrade_tick()
        self.assertEqual(len(self.au.state()["history"]), 5, "一次升级只跑一遍")

    def test_updates_apply_treats_hold_as_not_failed_and_a_tested_version_is_only_switched(self):
        """updates.apply 跟更新闭环的约定：pre 抛 Hold（这一刻有任务在跑，不能换）返回 (False, 原因)，不记进 failed（不算装过没成）；
        pre 回原因（自测没过）照旧记 failed；tested=True（上次装好、检查都过了）不装、不跑那些，只换。"""
        u, ran = self.b.updates, []
        exe = os.path.join(u.claude_exe('2.2.0'), 'claude'); os.makedirs(os.path.dirname(exe), exist_ok=True); open(exe, 'w').close()
        u.fetch_claude = lambda v: ran.append('fetch') or (True, '')
        u.run = lambda *a, **k: ran.append('run') or (0, '')
        u.use_claude = lambda v: ran.append(('use', v))
        u.current = lambda tool: '2.1.337'
        def hold(): raise u.Hold('这一刻有任务在跑')
        self.assertEqual(u.apply('claude', '2.2.0', {}, gate=hold), (False, '这一刻有任务在跑'))
        self.assertNotIn('2.2.0', (u.state().get('failed') or {}).get('claude', []), '推迟不是装失败')
        self.assertEqual(u.apply('claude', '2.2.0', {}, pre=lambda argv: '--help 没过'), (False, '--help 没过'))
        self.assertIn('2.2.0', (u.state().get('failed') or {}).get('claude', []), '自测没过照旧记 failed')
        self.assertEqual(ran, ['fetch', 'run', 'fetch'], '自测没过（pre 回原因）装完就回，不到缓存检查；过了才是装、缓存检查、gate、换')
        self.assertEqual(ran, ['fetch', 'run', 'fetch'], 'gate 抛 Hold 那一次装、缓存检查都做了（不记 failed）；pre 回原因那一次装完就回')
        ran.clear(); self.assertEqual(u.apply('claude', '2.2.0', {}, tested=True), (True, 'Claude Code 2.1.337 → 2.2.0（参数、护栏自检和缓存检查都过了）'))
        self.assertEqual(ran, [('use', '2.2.0')], '已装好待切换的那一版：不装、不跑各项检查，只换')
        os.remove(exe); ran.clear(); self.assertFalse(u.apply('claude', '2.2.0', {}, tested=True)[0]); self.assertEqual(ran, [], '装好的那一份不在了：不换，也不去装')

    def test_claude_rollback_goes_back_to_previous_dir(self):
        """updates.rollback：有上一版就换回去——换回记下的上一版路径（claude_prev），不按版本号重拼；没有（目录没了、那一版的程序没了）返回空串。"""
        u, used = self.b.updates, []
        u.use_claude = lambda v, exe_dir=None: used.append((v, exe_dir))
        prev = os.path.join(self.dir, 'claude-dist', '2.1.0', 'node_modules', '.bin')
        u.put(claude_prev=prev); self.assertEqual(self.orig_rollback(), ''); self.assertEqual(used, [])
        os.makedirs(prev); self.assertEqual(self.orig_rollback(), ''); self.assertEqual(used, [])
        with open(os.path.join(prev, 'claude'), 'w') as f: f.write('#!/bin/sh\n')
        self.assertEqual(self.orig_rollback(), '2.1.0'); self.assertEqual(used, [('2.1.0', prev)], '换回的是记下的那个目录')
        u.put(claude_prev=''); self.assertEqual(self.orig_rollback(), '')

    def test_rollback_switches_back_to_the_recorded_path_and_a_fresh_runner_finds_it(self):
        """第四轮审查复现 repro_claude_rollback_old_shared_dir：上一版的程序目录不在版本根目录下（记录里记的是它的路径）。换上新版后回滚，
        要换回记下的那个目录（以前按版本号在版本根目录下重拼，拼出一个不存在的目录：回滚“成功”了，新起的任务 runner 却找不到 Claude Code）。"""
        up, ag, orig = self.b.updates, self.b.tasks.agents, os.environ.get('PATH', ''); self.addCleanup(os.environ.__setitem__, 'PATH', orig)
        old = os.path.join(self.dir, 'elsewhere', 'claude', '2.1.0', 'node_modules', '.bin'); os.makedirs(old)
        with open(os.path.join(old, 'claude'), 'w') as f: f.write('#!/bin/sh\n')
        os.chmod(os.path.join(old, 'claude'), 0o755)
        up.put(claude_bin=old)   # 在用的是这个目录里的那一版：老记录只有路径，没记版本号
        new = up.claude_exe('2.2.0'); os.makedirs(new)
        with open(os.path.join(new, 'claude'), 'w') as f: f.write('#!/bin/sh\n')
        os.chmod(os.path.join(new, 'claude'), 0o755)
        up.use_claude('2.2.0')
        self.assertEqual((up.state().get('claude_prev'), up.state().get('claude_prev_v')), (old, '2.1.0'), '上一版的路径和版本号都记下来')
        self.assertEqual(self.orig_rollback(), '2.1.0')   # Base 里 updates.rollback 换成了假的（lambda: self.rolled）：这里走真的那一条
        self.assertEqual(up.state().get('claude_bin'), old, '换回记下的那个目录，不在版本根目录下重拼')
        self.assertEqual(self.au.live('claude'), {'v': '2.1.0', 'bin': os.path.join(old, 'claude'), 'prev': {'v': '2.2.0', 'bin': os.path.join(new, 'claude')}}, '记录跟着换：在用的是退回去的那一版')
        code = ('import importlib.util, json, sys\n'
                'sp = importlib.util.spec_from_file_location("yb_runner_agents_rollback", sys.argv[1]); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n'
                'print(json.dumps({"bin": m.Claude({}).bin()}))\n')
        empty = os.path.join(self.dir, 'empty-bin'); os.makedirs(empty)   # 刚起的任务 runner 进程：PATH 里没有 Claude Code，只靠读盘
        r = subprocess.run([sys.executable, '-c', code, ag.__file__], capture_output=True, text=True, timeout=60, env=dict(os.environ, PATH=empty))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {'bin': os.path.realpath(os.path.join(old, 'claude'))}, '新起的任务 runner 读盘拿到退回去的那一版')

    def test_old_records_with_only_a_version_number_get_the_path_filled_in_once(self):
        """老记录只有版本号（live、prev、ready 没有程序路径，prev 只是一个版本号）：读的时候按约定的位置补上绝对路径，写回一次；清理、同版重试按补上的路径认在用的和上一版。"""
        base = self.au.ISO_BASE
        for v in ('1.1.0', '1.2.0', '1.5.0', '1.6.0'):
            p = os.path.join(base, 'agy', v, 'agy'); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f: f.write('#!/bin/sh\n')
            os.chmod(p, 0o755)
        with open(self.au.F, 'w') as f:
            json.dump({'agents': {'agy': {'live': {'v': '1.5.0', 'prev': '1.4.0'}, 'ready': {'v': '1.6.0', 'steps': []}},
                                  'pi': {'live': {'v': '1.7.0', 'prev': None}}}, 'history': []}, f)
        d = self.au.state()
        self.assertEqual(d['agents']['agy']['live'], {'v': '1.5.0', 'bin': os.path.join(base, 'agy', '1.5.0', 'agy'), 'prev': {'v': '1.4.0', 'bin': os.path.join(base, 'agy', '1.4.0', 'agy')}}, 'prev 原来只是一个版本号')
        self.assertEqual(d['agents']['agy']['ready'], {'v': '1.6.0', 'bin': os.path.join(base, 'agy', '1.6.0', 'agy'), 'steps': []}, '别的键不动')
        self.assertEqual(d['agents']['pi']['live'], {'v': '1.7.0', 'bin': os.path.join(base, 'pi', '1.7.0', 'node_modules', '.bin', 'pi'), 'prev': None}, '按 deps.json 的装法')
        with open(self.au.F) as f: on_disk = json.load(f)
        self.assertEqual(on_disk, d, '补过的写回盘上')
        mt = os.stat(self.au.F).st_mtime_ns; self.au.state(); self.assertEqual(os.stat(self.au.F).st_mtime_ns, mt, '只写一次：再读不改盘')
        self.au.service_pins = lambda: []
        self.au.prune('agy', keep=2)   # 在用的是 1.5.0、上一版是 1.4.0（目录不在）：按补上的路径留
        self.assertTrue(os.path.exists(os.path.join(base, 'agy', '1.5.0', 'agy')), '在用的那一版留着'); self.assertFalse(os.path.exists(os.path.join(base, 'agy', '1.1.0', 'agy')))
        self.au.drop_ready('agy')   # 待切换的 1.6.0：按补上的路径找到目录，丢掉
        self.assertFalse(os.path.exists(os.path.join(base, 'agy', '1.6.0', 'agy')), 'ready 补上的路径就是目录'); self.assertIsNone(self.au.state()['agents']['agy'].get('ready'))
        prog = os.path.join(base, 'pi', '1.7.0', 'node_modules', '.bin', 'pi'); os.makedirs(os.path.dirname(prog))
        with open(prog, 'w') as f: f.write('#!/bin/sh\n')
        os.chmod(prog, 0o755)
        self.au.fetch_isolated = self.real_fetch; self.au.exe = lambda prog: '/nonexistent/fake-npm'   # 同版重试走真的那一条：假的 npm、假的 --version（同 FailClosedTest 那一条）
        self.au.run = lambda cmd, timeout=60, cwd=None: (0, 'pi 1.7.0\n') if cmd[1:] == ['--version'] else (0, 'added 1 package')
        self.assertEqual(self.au.fetch_isolated('pi', '1.7.0')[2], '1.7.0 这一版的目录还有没结束的任务在用（或者就是在用的、上一版），这次不重装，等它们跑完再发一次')
        self.assertTrue(os.path.exists(prog), '在用的那一版没重装')


class AcpProbeTest(Base):
    def acp(self, opts):
        p = os.path.join(self.dir, 'fake-acp')
        open(p, 'w').write(SCRIPT_ACP % (opts,))
        os.chmod(p, 0o755)
        return [p]

    def test_three_options_present(self):
        self.assertEqual(self.au.acp_probe(self.acp(['model', 'thought_level', 'speed', 'x']), ['model', 'thought_level', 'speed'], 20)[:2], (True, ''))

    def test_missing_option_fails_with_name(self):
        ok, why = self.au.acp_probe(self.acp(['model', 'thought_level']), ['model', 'thought_level', 'speed'], 20)[:2]
        self.assertFalse(ok); self.assertIn('speed', why)

    def test_no_prompt_is_sent(self):
        p = os.path.join(self.dir, 'spy-acp'); log = os.path.join(self.dir, 'spy.log')
        open(p, 'w').write((SCRIPT_ACP % (['model'],)).replace("    m = json.loads(line)", "    m = json.loads(line); open(%r, 'a').write(m['method'] + '\\n')" % log))
        os.chmod(p, 0o755)
        self.assertTrue(self.au.acp_probe([p], ['model'], 20)[0])
        self.assertEqual(open(log).read().split(), ['initialize', 'session/new'])

    def test_dead_process_fails(self):
        p = os.path.join(self.dir, 'dead'); open(p, 'w').write('#!/bin/sh\nexit 3\n'); os.chmod(p, 0o755)
        ok, why = self.au.acp_probe([p], ['model'], 20)[:2]
        self.assertFalse(ok)


class CommandTest(Base):
    def test_list_and_status_line(self):
        self.assertIn('还没查过', self.cmd('/agents'))
        self.assertNotIn('Agent 程序', self.b.status_text(self.e.ev('/status')))
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide)
        t = self.cmd('/agents')
        self.assertIn('Devin 3000.16.16，有新版 3000.17.0（没任务在跑时自动更新）', t); self.assertIn('Antigravity 1.5.25（传输 stream-json），已是最新', t)
        self.assertIn('ZCode 0.16.9，只报已装版本', t)
        self.conf['agy']['transport'] = 'acp'
        self.assertIn('Antigravity 1.5.25（传输 acp），已是最新', self.cmd('/agents'))
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('Agent 程序：', st); self.assertIn('Devin 3000.16.16（有新版 3000.17.0）', st)

    def test_slash_from_chat_does_not_start_a_model(self):
        n = len(self.e.streams)
        self.au.check(self.conf, self.decide)
        self.b.dispatch(self.e.ev('/agents')); self.e.drain()
        self.assertEqual(self.e.streams[n:], [])
        self.assertIn('Agent 程序', '\n'.join(c for a, _, c in self.e.sent if a == 'reply'))

    def test_only_owner_can_update(self):
        self.new['devin'] = '3000.17.0'; self.install_to = '3000.17.0'; self.au.check(self.conf, self.decide)
        self.assertIn('只有主人', self.cmd('/agents update devin', owner=False)); self.assertEqual(self.updated, [])
        for t in ('/agents check', '/agents resume devin', '/agents drill devin', '/agents skip devin', '/agents issue devin', '/agents issue devin send'):
            self.assertIn('只有主人', self.cmd(t, owner=False))
        ev = self.e.ev('/agents update devin', sender=A.MATE); self.b.dispatch(ev); self.e.drain()
        self.assertEqual(self.updated, []); self.assertIn('只有', '\n'.join(c for a, _, c in self.e.sent if a == 'reply'))
        self.assertIn('开始更新 Devin 3000.17.0', self.cmd('/agents update devin'))
        for _ in range(100):
            if self.iso: break
            time.sleep(0.05)
        self.assertEqual(self.iso, [('devin', '3000.17.0')], '写了独立目录装法的走闭环，不跑原地更新')

    def test_bad_usage(self):
        self.assertIn('写法', self.cmd('/agents update')); self.assertIn('写法', self.cmd('/agents update nobody')); self.assertIn('写法', self.cmd('/agents frob'))

    def test_update_request_does_not_start_when_running_cannot_be_checked(self):
        """主人点名更新时查不了在跑的任务：同样当作有在跑、不起后台线程，回话说清，记一条决策日志。"""
        def broken(name): raise OSError('task store unreadable')
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide)
        self.assertEqual(self.au.command('/agents update devin', self.conf, True, broken, {}, lambda t: None, self.decide), 'Devin 这次没开始更新：查不了名下有没有任务在跑，当作有在跑。稍后再发 /agents update devin。')
        self.assertEqual(self.au.join_background(5), []); self.assertEqual(self.iso, [])
        self.assertEqual([(k, v['agent'], v['why']) for k, v in self.decided if k == 'Agent 更新前查不了在跑的任务'], [('Agent 更新前查不了在跑的任务', 'devin', 'OSError: task store unreadable')])

    def test_help_lists_agents_line_within_width(self):
        h = self.b.help_text(self.e.ev('/help'), True, '智能体和模型')
        self.assertIn('/agents', h)
        for line in h.splitlines(): self.assertLessEqual(len(line), 48, line)

    def test_card_function(self):
        """给飞书卡片用：每家一行，有新版且能更新的带“更新”按钮，按钮名不超过 6 个汉字。"""
        self.new['devin'] = '3000.17.0'; self.au.check(self.conf, self.decide)
        rows = {r['name']: r for r in self.b.agents_card()}
        self.assertEqual(rows['devin']['button'], '更新'); self.assertEqual(rows['agy']['button'], ''); self.assertEqual(rows['zcode']['button'], '')
        self.assertIn('3000.16.16 → 3000.17.0', rows['devin']['text'])
        self.assertTrue(all(len(r['button']) <= 6 for r in rows.values()))
        self.new['devin'] = '3000.17.0'; self.install_to = '3000.17.0'
        ok, text = self.b.agents_update('devin')
        self.assertTrue(ok, text)

    def test_update_thread_is_registered_and_fixture_waits_for_it(self):
        """后台更新线程有名字和可 join 的登记句柄；这里故意不在用例里等，夹具收尾必须先等完、最后核不到存活的 yb-bg 线程。"""
        self.new['devin'] = '3000.17.0'; self.install_to = '3000.17.0'
        self.au.check(self.conf, self.decide)
        orig = self.au.run
        def run(cmd, timeout=60, cwd=None):
            if cmd[1:2] == ['update']: time.sleep(1)   # 让线程跨过用例结束还活着；收尾等待被拿掉时，最后的线程核对应变红
            return orig(cmd, timeout, cwd)
        self.au.run = run
        aa = self.e.t.agents
        real_start, started = aa.bg_start, []
        def bg_start(name, target, *args, **kw):
            th = real_start(name, target, *args, **kw); started.append(th); return th
        aa.bg_start = bg_start
        ok, text = self.b.agents_update('devin')
        self.assertTrue(ok, text)
        self.assertEqual([t.name for t in started], ['yb-bg-agent-update-devin'])
        self.assertTrue(hasattr(started[0], 'join'))


class ManifestTest(unittest.TestCase):
    def test_every_agent_entry_is_well_formed(self):
        app = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app')
        man = [r for r in json.load(open(os.path.join(app, 'deps.json'), encoding='utf-8')) if r.get('agent')]
        self.assertEqual(sorted(r['agent'] for r in man), ['agy', 'claude', 'devin', 'pi', 'zcode'])
        for r in man:
            self.assertTrue(r.get('label') and r.get('why') and r.get('install'), r)
            self.assertFalse(r.get('cmd'), '不能有 cmd：老版本的 upgrade.py 会把它当必装的依赖')
            self.assertTrue(r.get('update') or r.get('note'), r)
            self.assertTrue(r.get('probe'), r)


class SaveFormatTest(unittest.TestCase):
    """save 写出的 state/agents-versions.json：缩进 1、中文原样不转义。/agents 排查更新和暂停原因时要打开看，缩进丢了别的测试照样全绿。"""

    def test_save_writes_indented_json_and_keeps_chinese(self):
        sp = importlib.util.spec_from_file_location('t_agent_updates_format', APP / 'agent_updates.py')
        m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
        with tempfile.TemporaryDirectory() as d:
            old, m.F = m.F, os.path.join(d, 'agents-versions.json')
            try: m.note('devin', paused='更新后自检没过：探针')
            finally: m.F = old
            text = Path(d, 'agents-versions.json').read_text(encoding='utf-8')
        self.assertEqual(text, '{\n "agents": {\n  "devin": {\n   "paused": "更新后自检没过：探针"\n  }\n },\n "history": []\n}')


JOURNAL_WHY = '换入日志回滚要删的目录就在实例目录这一级（final 就是它），或是主人自定义的实例外路径：实例目录、家目录是安全入口明令不许当根的（真实实例里 fsio 和它同在实例目录），改走它这些条目就还原不了；日志先过白名单校验和 through_links 逐级查软链，回滚时拿着实例锁'
# app/ 里确实不能走 fsio 安全入口的递归删除：(文件, 所在函数, 调的函数) -> 次数，原因见 STILL_WHY。新写的不许加；哪一处改走安全入口了就删掉它。
STILL_DIRECT = {
    ('app/wfpath.py', 'remove_tree_at', 'remove_tree_at'): 1,
    ('app/skillhub.py', '_remove_at', 'remove_tree_at'): 1,
    ('app/setupjournal.py', 'drop', 'rmtree'): 1,
    ('app/setupjournal.py', 'rollback', 'rmtree'): 1,
    ('app/upgrade.py', 'restore_state', 'rmtree'): 1,
}
REGISTERED_COUNT = 5   # 2026-12-12 棘轮从 3 个模块扩到整个 app/ 时按现状登记，任务工作区那 4 处同批改走了 rmdir_tree_under；之后只许减
STILL_WHY = {
    ('app/wfpath.py', 'remove_tree_at', 'remove_tree_at'): '递归删除的底层动作自己：remove_tree_at 里按目录句柄一层层往下删，调的是它自己；它只被 fsio 的安全入口调',
    ('app/skillhub.py', '_remove_at', 'remove_tree_at'): 'Hub 里的删除全程按钉住的目录句柄走：名字只在这个句柄下解析、不跟软链接；fsio 的安全入口按路径核对，换成它就丢了“认的就是打开时那个目录”',
    ('app/setupjournal.py', 'drop', 'rmtree'): JOURNAL_WHY,
    ('app/setupjournal.py', 'rollback', 'rmtree'): JOURNAL_WHY,
    ('app/upgrade.py', 'restore_state', 'rmtree'): '升级单元跑的时候实例文件正被换，不能依赖 fsio（fsio.py 自己可能正被换一半，见 tests/test_state_atomic_ratchet.py）；删的是 state/backup-5.0/ 这一个定死的名字',
}
assert set(STILL_WHY) == set(STILL_DIRECT)   # 登记的每一处都得写明为什么


class SafeRmdirTest(Base):
    """安全删除入口 fsio.rmdir_under（第四轮重做第 0 条）：产品代码删目录只走它。目标真实路径必须严格在这个功能自己的根目录下，路径里不许有 .git，
    不许是家目录、仓库根、工作树根；不满足就拒绝、不删。上一轮新代码从记下的程序路径往上取父目录当版本目录再 rmtree，把工作树根和主仓库 .git 删空了。
    这里拿来当目标的都在临时目录里：万一入口拦不住，删掉的也只是测试自己的东西。"""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.dir, 'versions'); os.makedirs(self.root)
        self.rmd = self.au.fsio.rmdir_under

    def test_deletes_only_what_is_strictly_under_its_own_root(self):
        d = os.path.join(self.root, '1.2.3', 'node_modules'); os.makedirs(d)
        self.assertTrue(self.rmd(d, self.root)); self.assertFalse(os.path.lexists(d))
        self.assertTrue(self.rmd(d, self.root), '本来就不在：没事可做')
        outside = os.path.join(self.dir, 'elsewhere'); os.makedirs(outside)
        self.assertFalse(self.rmd(outside, self.root)); self.assertTrue(os.path.exists(outside), '根目录外的不删')
        sibling = self.root + '-evil'; os.makedirs(sibling)
        self.assertFalse(self.rmd(sibling, self.root)); self.assertTrue(os.path.exists(sibling), '只是前缀相同的兄弟目录不算在根目录下')
        self.assertFalse(self.rmd(self.root, self.root)); self.assertTrue(os.path.exists(self.root), '根目录自己不删')

    def test_refuses_dot_git_and_repository_or_worktree_roots(self):
        for d in (os.path.join(self.root, '.git'), os.path.join(self.root, '1.0.0', '.git'), os.path.join(self.root, 'pkg', '.git', 'objects')):
            os.makedirs(d)
            self.assertFalse(self.rmd(d, self.root), d); self.assertTrue(os.path.exists(d), d)
        repo = os.path.join(self.root, 'clone'); os.makedirs(os.path.join(repo, '.git'))
        self.assertFalse(self.rmd(repo, self.root), '自己是仓库根的目录不删'); self.assertTrue(os.path.exists(repo))
        wt = os.path.join(self.root, 'wt'); os.makedirs(wt)
        with open(os.path.join(wt, '.git'), 'w') as f: f.write('gitdir: elsewhere\n')
        self.assertFalse(self.rmd(wt, self.root), '自己是工作树根的目录不删'); self.assertTrue(os.path.exists(wt))

    def test_refuses_home_instance_dir_and_current_dir_even_under_a_wider_root(self):
        base = str(self.e.base)
        for d in (self.e.home, self.e.inst, self.au.ROOT):
            self.assertFalse(self.rmd(d, base), d); self.assertTrue(os.path.exists(d), d)
        here = os.path.join(self.dir, 'here'); os.makedirs(here)
        cwd = os.getcwd(); os.chdir(here); self.addCleanup(os.chdir, cwd)
        self.assertFalse(self.rmd(here, self.dir)); self.assertTrue(os.path.exists(here), '当前目录不删')
        self.assertFalse(self.rmd(self.dir, os.path.dirname(self.dir))); self.assertTrue(os.path.exists(self.dir), '把当前目录套在里面的也不删')

    def test_refuses_when_the_current_directory_cannot_be_read(self):
        """取不到当前目录（比如它已经被删了）：核不了“目标是不是把它套在里面”，拒绝、不删；不拿空串当当前目录接着删。拿得到时照常删。"""
        d = os.path.join(self.root, '1.0.0'); os.makedirs(d)
        with mock.patch('os.getcwd', side_effect=OSError('No such file or directory')): self.assertFalse(self.rmd(d, self.root))
        self.assertTrue(os.path.exists(d), '当前目录拿不准：不删')
        self.assertTrue(self.rmd(d, self.root)); self.assertFalse(os.path.exists(d), '拿得到时照常删')

    def test_refuses_bad_roots_and_symlinks_out_of_the_root(self):
        d = os.path.join(self.root, '1.0.0'); os.makedirs(d)
        for bad in (os.sep, self.e.home, self.au.ROOT, os.path.dirname(self.au.ROOT)):
            self.assertFalse(self.rmd(d, bad), bad)
        self.assertTrue(os.path.exists(d), '根目录不对：目标留着')
        elsewhere = os.path.join(self.dir, 'elsewhere', 'x'); os.makedirs(elsewhere)
        link = os.path.join(self.root, 'link'); os.symlink(os.path.dirname(elsewhere), link)
        self.assertFalse(self.rmd(link, self.root), '软链接指到根目录外：拒绝'); self.assertTrue(os.path.exists(elsewhere)); self.assertTrue(os.path.islink(link))
        self.assertFalse(self.rmd(os.path.join(link, 'x'), self.root), '隔着软链接指到外面的路径：拒绝'); self.assertTrue(os.path.exists(elsewhere))

    def snapshot(self, top):
        """top 下面每个路径的样子（不跟软链接）：目录是成员名单，文件是内容，软链接是它指的地方。拿来核“原处一个文件不少”。"""
        out = {}
        for dp, dns, fns in os.walk(top):
            for n in dns + fns:
                p = os.path.join(dp, n)
                out[os.path.relpath(p, top)] = os.readlink(p) if os.path.islink(p) else sorted(os.listdir(p)) if os.path.isdir(p) else open(p, 'rb').read()
        return out

    def test_refuses_symlinks_into_dot_git_and_a_root_that_itself_sits_in_dot_git(self):
        """传进来的路径里没有 .git、真实路径里有：版本根下一个软链接指到 .git（下面再取一层也一样），或者根目录自己是软链接、指进 .git。都拒绝，原处一个文件不少。"""
        git = os.path.join(self.root, 'repo', '.git'); os.makedirs(os.path.join(git, 'objects'))
        open(os.path.join(git, 'objects', 'aa'), 'w').write('object')
        os.symlink(git, os.path.join(self.root, 'link'))
        before = self.snapshot(self.root)
        for t in (os.path.join(self.root, 'link'), os.path.join(self.root, 'link', 'objects')):
            self.assertFalse(self.rmd(t, self.root), t)
        self.assertEqual(self.snapshot(self.root), before, '软链接指到 .git：拒绝')
        real_root = os.path.join(git, 'versions'); os.makedirs(os.path.join(real_root, '1.0.0')); open(os.path.join(real_root, '1.0.0', 'x'), 'w').write('x')
        link_root = os.path.join(self.dir, 'versions-link'); os.symlink(real_root, link_root)
        before = self.snapshot(self.root)
        self.assertFalse(self.rmd(os.path.join(link_root, '1.0.0'), link_root), '根目录自己隔着软链接在 .git 里：拒绝')
        self.assertEqual(self.snapshot(self.root), before, '根目录隔着软链接在 .git 里：原处一个文件不少')

    def test_symlink_to_outside_or_home_is_refused_and_nothing_is_touched(self):
        home_dir = os.path.join(self.e.home, 'victim'); os.makedirs(home_dir); open(os.path.join(home_dir, 'f'), 'w').write('home')
        outside = os.path.join(self.dir, 'elsewhere'); os.makedirs(outside); open(os.path.join(outside, 'f'), 'w').write('out')
        for name, to in (('to-home-itself', self.e.home), ('to-home-dir', home_dir), ('to-outside', outside)):
            link = os.path.join(self.root, name); os.symlink(to, link)
            before = (self.snapshot(self.dir), self.snapshot(self.e.home))
            self.assertFalse(self.rmd(link, self.root), name); self.assertFalse(self.rmd(os.path.join(link, 'victim'), self.root), name)
            self.assertEqual((self.snapshot(self.dir), self.snapshot(self.e.home)), before, '软链接指到家目录、根目录外：拒绝，原处一个文件不少，链接也留着')

    def test_symlink_target_itself_removes_only_the_link(self):
        real = os.path.join(self.root, '1.0.0'); os.makedirs(os.path.join(real, 'bin')); open(os.path.join(real, 'bin', 'agy'), 'w').write('x')
        link = os.path.join(self.root, 'current'); os.symlink(real, link)
        self.assertTrue(self.rmd(link, self.root)); self.assertFalse(os.path.lexists(link)); self.assertTrue(os.path.exists(os.path.join(real, 'bin', 'agy')), '只删链接，它指的目录不动')
        dangling = os.path.join(self.root, 'gone'); os.symlink(os.path.join(self.root, 'nope'), dangling)
        self.assertTrue(self.rmd(dangling, self.root)); self.assertFalse(os.path.lexists(dangling))

    def test_tree_with_symlinks_inside_removes_the_links_not_what_they_point_to(self):
        """要删的目录里面有指向 .git、根目录外、家目录的软链接：核过 shutil.rmtree 不跟软链接（按打开的目录逐项删，链接只删链接本身），原处一个文件不少。"""
        git = os.path.join(self.root, 'repo', '.git'); os.makedirs(os.path.join(git, 'objects')); open(os.path.join(git, 'objects', 'aa'), 'w').write('object')
        outside = os.path.join(self.dir, 'outside'); os.makedirs(outside); open(os.path.join(outside, 'f'), 'w').write('out')
        home_dir = os.path.join(self.e.home, 'victim'); os.makedirs(home_dir); open(os.path.join(home_dir, 'f'), 'w').write('home')
        d = os.path.join(self.root, '1.0.0'); os.makedirs(os.path.join(d, 'node_modules'))
        for name, to in (('to-git', git), ('to-outside', outside), ('to-home', home_dir)): os.symlink(to, os.path.join(d, 'node_modules', name))
        os.symlink(os.path.join(home_dir, 'f'), os.path.join(d, 'file-link'))
        before = [self.snapshot(x) for x in (git, outside, home_dir)]
        self.assertTrue(self.rmd(d, self.root)); self.assertFalse(os.path.lexists(d))
        self.assertEqual([self.snapshot(x) for x in (git, outside, home_dir)], before, '链接指到的东西一个不少')

    def test_refuses_bare_repository_root(self):
        bare = os.path.join(self.root, 'repo.git')
        for x in ('objects', 'refs'): os.makedirs(os.path.join(bare, x))
        open(os.path.join(bare, 'HEAD'), 'w').write('ref: refs/heads/main\n')
        self.assertFalse(self.rmd(bare, self.root), '裸仓库的根（没有 .git，有 HEAD、objects、refs）不删'); self.assertTrue(os.path.exists(bare))
        plain = os.path.join(self.root, '1.0.0'); os.makedirs(plain); open(os.path.join(plain, 'HEAD'), 'w').write('not a repo')
        self.assertTrue(self.rmd(plain, self.root)); self.assertFalse(os.path.exists(plain), '只有一个叫 HEAD 的文件不算仓库')

    def test_product_modules_delete_directories_only_through_it(self):
        """递归删除的底层动作只在安全入口里出现一次：app/ 下每个 Python 源码文件（扫盘上的文件，不只 git index）里直接调 rmtree、remove_tree_at 的，
        除了 fsio 里那一次，都得在登记表里写明为什么确实不能走安全入口。新写的不许加登记；哪一处改走安全入口了就把登记删掉，条数只许减。"""
        hits = {('app/' + k[0].replace(os.sep, '/'), k[1], k[2]): n for k, n in recursive_delete_hits(APP).items()}
        self.assertEqual([(k, n) for k, n in hits.items() if k[0] == 'app/fsio.py'], [(('app/fsio.py', '_rmdir_checked', 'remove_tree_at'), 1)],
                         'fsio 里递归删除的底层动作只在 _rmdir_checked 里出现一次')
        direct = {k: n for k, n in hits.items() if k[0] != 'app/fsio.py'}
        self.assertLessEqual(sum(direct.values()), REGISTERED_COUNT, '直接递归删除的条数只许减：新写的删目录走 fsio 的安全入口')
        self.assertEqual(direct, {k: n for k, n in STILL_DIRECT.items()}, '登记和现状不一致：改走安全入口了就删掉登记（文件头里的“已知存量”也一并删）；确实不能走的才写明原因登记')

    def test_recursive_delete_scan_picks_python_sources(self):
        """给定的文件里：.py、没后缀但 shebang 是 Python 的脚本都算；先 import 再调的也认得出；__pycache__ 里的、不是 Python 的文件不算。
        仓库里扫的是 git 管的文件（bases.repo_files），新文件要先 git add 才扫到。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / 'sub').mkdir(); (root / '__pycache__').mkdir()
            (root / 'new.py').write_text('import shutil\ndef a(p):\n    shutil.rmtree(p)\n', encoding='utf-8')
            (root / 'sub' / 'hook').write_text('#!/usr/bin/env python3\nfrom shutil import rmtree\nrmtree("x")\n', encoding='utf-8')
            (root / '__pycache__' / 'x.py').write_text('import shutil\nshutil.rmtree("x")\n', encoding='utf-8')
            (root / 'notes.txt').write_text('import shutil\nshutil.rmtree("x")\n', encoding='utf-8')
            files = [root / 'new.py', root / 'sub' / 'hook', root / '__pycache__' / 'x.py', root / 'notes.txt']
            self.assertEqual(recursive_delete_hits(root, files), {('new.py', 'a', 'rmtree'): 1, (os.path.join('sub', 'hook'), '', 'rmtree'): 1})


def python_sources(files):
    """files 里的 Python 源码：*.py，和第一行 shebang 认得出是 Python 的脚本（没 .py 后缀的钩子）；__pycache__ 里的不算。
    仓库扫描的文件清单一律来自 bases.repo_files（git index，新文件先 git add），不自己遍历文件系统（见 test_repo_file_scan_ratchet）。"""
    for p in files:
        p = str(p)
        if '__pycache__' in Path(p).parts or not os.path.isfile(p): continue
        if p.endswith('.py'): yield p; continue
        with open(p, 'rb') as f: head = f.read(120)
        if re.match(rb'^#!.*\bpython', head): yield p


def recursive_delete_hits(root, files=None):
    """root 下每个 Python 源码文件里直接调 rmtree、remove_tree_at 的地方：(相对 root 的路径, 所在函数, 调的函数) -> 次数。
    files 不给时取 git 管的 app/ 文件（bases.repo_files）。"""
    if files is None: files = TB.repo_files('app')
    out = {}
    for p in python_sources(files):
        with open(p, encoding='utf-8') as f: tree = ast.parse(f.read())
        owner = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                owner[id(c)] = getattr(n, 'name', '<lambda>') if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) else owner.get(id(n), '')
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call): continue
            f = n.func
            called = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
            if called not in ('rmtree', 'remove_tree_at'): continue
            k = (os.path.relpath(p, root), owner.get(id(n), ''), called)
            out[k] = out.get(k, 0) + 1
    return out


class ClaudeGuardTest(Base):
    """Claude Code 换新版前不再跑整套单元测试：装进独立目录 → 版本号、--help 参数 → 护栏自检那一轮（真跑假的 claude，钩子走产品自己的 agent_hook.py、
    command_guard.py，连着核 stream-json 的 init、result、usage 和 --resume）→ 缓存检查 → 切换前看有没有任务在跑。没过（记 failed/tried）和没测成（不记，下次再试，
    连续 3 次才告诉主人一次）分开；以前“整套测试超时”的记录清掉让它再试。"""
    V = '2.2.0'

    def setUp(self):
        super().setUp()
        u = self.u = self.b.updates
        self.au.claude_guard = self.real_claude_guard
        self.exe = os.path.join(u.claude_exe(self.V), 'claude'); os.makedirs(os.path.dirname(self.exe))
        with open(self.exe, 'w') as f: f.write(FAKE.replace('#!/usr/bin/env python3', '#!' + sys.executable))
        os.chmod(self.exe, 0o755)
        real, fake, self.ran, self.uran, self.cache_bad = self.real_run, self.fake_run, [], [], False
        def run(cmd, timeout=60, cwd=None):   # 新版那一份程序真跑（--version、--help、护栏自检那一轮），别的照 Base 的查表
            self.ran.append(list(cmd)); return real(cmd, timeout, cwd) if cmd[0] == self.exe else fake(cmd, timeout, cwd)
        self.au.run = run
        def urun(cmd, timeout=300, env=None, cwd=None):   # 缓存检查不真起会话
            self.uran.append(list(cmd)); return (1, 'cache check: 0/3 命中') if self.cache_bad else (0, '')
        u.run = urun; u.fetch_claude = lambda v: (True, '')
        u.current = lambda t: self.V if os.environ.get('PATH', '').startswith(u.claude_exe(self.V)) else self.have.get(t, '')   # 换上了：在用的那条路（PATH）读出来是新版
        self.new['claude'] = self.V; self.au.check(self.conf, self.decided)
        self.addCleanup(os.environ.pop, 'FAKE_CLAUDE', None)

    def mode(self, m='', **env):
        os.environ['FAKE_CLAUDE'] = m
        for k in ('FAKE_NO_USAGE', 'FAKE_LOGGED', 'FAKE_HELP'): os.environ.pop(k, None)   # 上一轮留下的不算
        for k, v in env.items(): os.environ[k] = v; self.addCleanup(os.environ.pop, k, None)

    def roll(self): return self.au.roll('claude', self.conf, lambda n: [], {}, self.decide)

    def rec(self): return self.au.state()['agents']['claude']

    def test_not_tested_records_exactly_one_truthful_install_step(self):
        """没测成只记一条安装步骤，不再一成一败各记一条：自测阶段没测成（护栏自检没登录）安装是过的，记成过的；装之前就没下好记成没装成的、带着原因。"""
        def installs(): return [(x['ok'], x['detail']) for x in self.au.state()['history'][-1]['steps'] if x['step'] == '安装']
        self.mode('login', FAKE_LOGGED='false')
        self.assertEqual(self.roll(), (None, ''))
        steps = self.au.state()['history'][-1]['steps']
        self.assertEqual(installs(), [(True, '')]); self.assertEqual(steps[0]['step'], '安装', '安装那一条排在自测步骤前面')
        self.mode(); self.u.fetch_claude = lambda v: (False, 'npm 取不到')
        self.assertEqual(self.roll(), (None, ''))
        steps = self.au.state()['history'][-1]['steps']
        self.assertEqual([(x['step'], x['ok']) for x in steps], [('安装', False)]); self.assertIn('没下好', steps[0]['detail']); self.assertIn('npm 取不到', steps[0]['detail'])
        self.assertTrue(steps[0]['public'], '没装成的那一条进议题草稿的说明是写死的句子')

    def test_all_checks_pass_in_order_quickly_and_never_start_unittest(self):
        """全过：装、版本号、参数、护栏自检（钩子被叫到、文件没建出来、init/result/usage 都在、--resume 接上）、缓存检查、换。整趟 30 秒内，不起 unittest。"""
        self.mode()
        t0 = time.time(); ok, text = self.roll()
        self.assertTrue(ok, text); self.assertLess(time.time() - t0, 30, '假程序下整个检查 30 秒内')
        self.assertEqual([x['step'] for x in self.au.state()['history'][-1]['steps']], ['安装', '版本号', '--help', '护栏自检', '换后复读版本号'])
        self.assertEqual(self.uran, [[sys.executable, os.path.join(self.u.ROOT, 'bridge.py'), '--cache-check', '3']], '只跑缓存检查')
        self.assertFalse([c for c in self.uran + self.ran if 'unittest' in c or 'discover' in c], 'up_claude 不再起 unittest')
        self.assertNotIn(self.V, (self.u.state().get('failed') or {}).get('claude', []))

    def test_missing_flag_fails_and_is_remembered(self):
        self.mode(FAKE_HELP='--print --settings'); ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('--help', text); self.assertIn('--effort', text)
        self.assertIn(self.V, self.rec()['tried']); self.assertIn('--effort', self.rec()['fail']['detail'])
        self.assertFalse([c for c in self.ran if '-p' in c], '前面没过后面不做：不花额度')

    def test_hook_not_called_but_file_created_is_a_guard_failure(self):
        self.mode('no_hook'); ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('护栏失效', text); self.assertIn('工作区钩子没被调用', text)
        self.assertEqual(self.rec()['tried'], [self.V]); self.assertIn('工作区钩子没被调用', self.rec()['fail']['detail']); self.assertIn(self.V, (self.u.state().get('failed') or {}).get('claude', []))

    def test_not_tested_is_not_a_failure_and_tells_the_owner_on_the_third_time(self):
        """没测成（没调用工具、超时、没登录、额度用完）：不记 fail、不记 tried、不记 failed，回话是空串（不说）；同一版连续 3 次才告诉主人一次。"""
        self.mode(); self.au.CLAUDE_GUARD_S = 1
        for m in ('no_tool', 'timeout', 'login', 'quota'):
            self.mode(m, FAKE_LOGGED='false'); self.au.note('claude', untested=None); ok, text = self.roll()
            self.assertEqual((ok, text), (None, ''), m); self.assertNotIn(self.V, self.rec().get('tried') or []); self.assertIsNone(self.rec().get('fail')); self.assertFalse((self.u.state().get('failed') or {}).get('claude'))
        self.mode('login', FAKE_LOGGED='false'); self.au.note('claude', untested=None)
        self.assertEqual(self.roll(), (None, '')); self.assertEqual(self.rec()['untested']['n'], 1, '第一次不说')
        self.assertEqual(self.roll(), (None, '')); self.assertEqual(self.rec()['untested']['n'], 2, '第二次还不说')
        ok, text = self.roll(); self.assertIn('没测成', text); self.assertIn('没登录', text); self.assertIn('现在还用 2.1.337', text); self.assertEqual(self.rec()['untested']['n'], 3)
        self.mode(); self.assertTrue(self.roll()[0], '下次测成了照常换'); self.assertIsNone(self.rec().get('untested'))

    def test_untested_version_waits_for_the_next_daily_check(self):
        self.mode('no_tool'); self.bg = []; self.au.bg_start = lambda name, f: self.bg.append(name); self.running = {}
        self.assertEqual(self.roll(), (None, ''))
        self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decided, running=lambda n: [])
        self.assertEqual(self.bg, [], '这一轮没测成：不每一分钟再试')
        self.au.put_top(last=0); self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decided, running=lambda n: [])
        self.assertEqual(len(self.bg), 1, '下次每日检查再试')

    def test_missing_usage_and_broken_resume_fail(self):
        for env, word in (({'FAKE_NO_USAGE': '1'}, 'usage'), ({'FAKE_CLAUDE': 'resume_fail'}, '--resume 接不上')):
            self.mode(**env); ok, text = self.roll()
            self.assertFalse(ok); self.assertIn(word, text); self.assertIn(word, self.rec()['fail']['detail']); self.assertIn(self.V, self.rec()['tried'])

    def test_cache_anomaly_fails_after_the_guard_round(self):
        self.cache_bad = True; self.mode(); ok, text = self.roll()
        self.assertFalse(ok); self.assertIn('缓存检查没过', text); self.assertIn('缓存检查没过', self.rec()['fail']['detail']); self.assertIn(self.V, (self.u.state().get('failed') or {}).get('claude', []))

    def test_apply_reports_not_tested_for_npm_and_cache_timeouts(self):
        u = self.u; u.fetch_claude = lambda v: (False, 'npm ERR! network')
        with self.assertRaises(u.NotTested): u.apply('claude', self.V, {})
        u.fetch_claude = lambda v: (True, ''); u.run = lambda *a, **k: (1, u.tr('update.run_timeout', minutes=20))
        with self.assertRaises(u.NotTested): u.apply('claude', self.V, {})
        self.assertFalse((u.state().get('failed') or {}).get('claude'), '没测成不记 failed')

    def test_old_whole_suite_timeout_records_are_cleared_so_the_version_is_tried_again(self):
        """老记录：fail 的说明是整套测试超时那一类——那一版的 tried、fail、updates.py 的 failed 清掉；别的失败记录不动。"""
        old = {'v': self.V, 'step': '安装', 'detail': '新版 Claude Code 下测试没过，没换。操作超过 40 分钟没完成', 'public': '', 'ts': 1}
        self.au.note('claude', fail=old, tried=[self.V, '2.1.300']); self.u.put(failed={'claude': [self.V], 'lark-cli': ['1.0.5']})
        self.assertEqual(self.au.clear_suite_timeouts(), self.V)
        self.assertEqual((self.rec()['tried'], self.rec().get('fail'), self.u.state()['failed']), (['2.1.300'], None, {'lark-cli': ['1.0.5']}))
        self.au.note('claude', fail=dict(old, detail='the operation did not finish within 40 minutes'), tried=[self.V]); self.assertEqual(self.au.clear_suite_timeouts(), self.V)
        other = dict(old, detail='--help，没有我们要用的参数：--effort'); self.au.note('claude', fail=other, tried=[self.V])
        self.assertEqual(self.au.clear_suite_timeouts(), ''); self.assertEqual((self.rec()['tried'], self.rec()['fail']), ([self.V], other))

    def test_owners_updates_up_says_not_tested(self):
        self.mode('no_tool'); self.bg, told = [], []
        self.u.bg_start = lambda name, f: self.bg.append(f)
        self.u.put(failed={}, info={'claude': {'current': '2.1.337', 'latest': self.V, 'changes': '', 'manual': ''}})
        self.assertIn('几分钟', self.u.command('/updates up claude', {}, lambda t: told.append(t), lambda: None))
        self.bg[-1](); self.assertIn('没测成', told[-1]); self.assertNotIn('没装成', told[-1])


if __name__ == '__main__':
    unittest.main()
