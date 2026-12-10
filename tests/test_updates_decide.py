"""3.2：查更新、装更新（假的源），决策点影子模式；自动更新批 B：Yonty Bot 自己的新版提醒和补丁版自动升（约定 1–3）、模式包的上游（约定 4–6）。

Input:  test_accept_flow 的临时实例；更新源、npm、决策后端都是假的
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import hashlib, json, os, platform, shutil, subprocess, sys, threading, time, unittest, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A
import test_updates_pure as P

# 假 gh：真的起得来，整条 argv（头是它自己的绝对路径）一行一条记进同目录的 calls.jsonl；同目录下的标记文件决定它怎么答（logged-out 是没登录，fail-create 是建议题失败）。
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
d = os.path.dirname(os.path.realpath(__file__))
with open(os.path.join(d, "calls.jsonl"), "a", encoding="utf-8") as f: f.write(json.dumps(sys.argv, ensure_ascii=False) + "\n")
if sys.argv[1:3] == ["auth", "status"]: sys.exit(1 if os.path.exists(os.path.join(d, "logged-out")) else 0)
if os.path.exists(os.path.join(d, "fail-create")): print("gh: boom"); sys.exit(1)
print("created https://github.com/DwDestiny/yonty-bot/issues/7")
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self, self.cfg); self.b, self.u, self.d = self.e.b, self.e.b.updates, self.e.b.dm
        self.u.BASE = str(self.e.base / 'cc')   # Claude Code 的版本根目录测试里指到临时目录，不落缺省值
        self.told = []
        (self.e.inst / 'state').mkdir(exist_ok=True)

    def cfg(self, c): c['updates'] = {'enabled': True}


class UpdatesTest(Base):
    def setUp(self):
        super().setUp()
        self.have = {'lark-cli': '1.0.1', 'mcporter': '0.2.0', 'claude': '2.1.1', 'gh': '2.0.0'}
        self.new = dict(self.have); self.installs, self.breaks, self.ups = [], set(), []
        self.u.current = lambda t: self.have.get(t, '')
        self.u.latest = lambda t: (self.new[t], '')
        self.u.check_bot = lambda m: None
        def inst(pkg, v):
            t = [k for k, x in self.u.TOOLS.items() if x.get('npm') == pkg][0]
            self.installs.append((t, v))
            if (t, v) in self.breaks: self.have[t] = '0.0.0'; return 1, 'boom'
            self.have[t] = v; return 0, ''
        self.u.npm_install = inst; self.u.fetch_claude = lambda v: (False, '')
        self.u.run = lambda *a, **k: (0, '')
        self.idle = True

    def tick(self, again=True, cfg=None, quiet=None):
        if again: self.u.put(last=0)
        self.u.tick({'enabled': True, **(cfg or {})}, {}, lambda: self.idle, lambda t: self.told.append(t) or True, lambda: self.ups.append(1), quiet=quiet)

    def test_no_update(self):
        self.tick(); self.assertEqual((self.told, self.installs), ([], []))

    def test_patch_is_installed_and_reported(self):
        self.new['lark-cli'] = '1.0.5'; self.tick()
        self.assertEqual(self.installs, [('lark-cli', '1.0.5')]); self.assertEqual(len(self.told), 1); self.assertIn('1.0.1 → 1.0.5', self.told[0])
        self.tick(); self.assertEqual(len(self.installs), 1)

    def test_minor_and_claude_and_gh_ask_once(self):
        self.new.update({'mcporter': '0.3.0', 'claude': '2.1.2', 'gh': '2.0.1'}); self.tick(); self.tick()
        self.assertEqual(self.installs, []); self.assertEqual(len(self.told), 1)
        for n in ('mcporter', 'claude', 'gh'): self.assertIn(n, self.told[0])
        self.assertNotIn('/updates up gh', self.told[0])
        self.new['mcporter'] = '0.4.0'; self.tick(); self.assertEqual(len(self.told), 2)

    def test_claude_reminder_matches_the_automatic_roll(self):
        """Claude Code 也走自动换（agent_updates.roll）：提醒里那句怎么办跟别家写独立目录装法的家是同一句；/updates off 之后才要主人自己发命令。"""
        self.new['claude'] = '2.1.2'; self.tick()
        line = next(x for x in self.told[0].splitlines() if x.startswith('· claude '))
        self.assertIn('2.1.1 → 2.1.2', line); self.assertIn(self.b.agent_updates.tr('agents.tick.auto'), line); self.assertNotIn('/updates up claude', line)
        self.told.clear(); self.new['claude'] = '2.1.3'; self.u.command('/updates off', {}, lambda t: None, lambda: None)
        self.tick(); self.assertEqual(len(self.told), 1)
        line = next(x for x in self.told[0].splitlines() if x.startswith('· claude '))
        self.assertIn('发 /updates up claude 装', line); self.assertNotIn('自动更新', line)

    def test_check_failure_only_logged(self):
        def bad(t): raise OSError('断网')
        self.u.latest = bad; self.tick(); self.assertEqual((self.told, self.installs), ([], []))

    def test_failure_rolls_back_and_is_not_retried(self):
        self.new['lark-cli'] = '1.0.5'; self.breaks.add(('lark-cli', '1.0.5')); self.tick()
        self.assertEqual(self.have['lark-cli'], '1.0.1'); self.assertIn('已退回', self.told[0])
        self.tick(); self.assertEqual(len(self.installs), 2)
        self.new['lark-cli'] = '1.0.6'; self.tick(); self.assertEqual(self.have['lark-cli'], '1.0.6')

    def test_waits_while_busy(self):
        self.new['lark-cli'] = '1.0.5'; self.idle = False; self.tick(); self.assertEqual(self.installs, [])
        self.idle = True; self.tick(False); self.assertEqual(len(self.installs), 1)

    def test_idle_now_sees_tasks_and_chats(self):
        self.assertTrue(self.b.idle_now())
        t = self.e.task(); self.assertFalse(self.b.idle_now()); self.e.t.update(t['id'], status='done')
        self.b.inflight = 1; self.assertFalse(self.b.idle_now()); self.b.inflight = 0
        self.assertTrue(self.b.idle_now())

    def test_pin_and_off(self):
        self.new['lark-cli'] = '1.0.5'; self.tick
        self.u.command('/updates pin lark-cli', {}, None, None); self.tick(); self.assertEqual((self.installs, self.told), ([], []))
        self.u.command('/updates unpin lark-cli', {}, None, None); self.u.command('/updates off', {}, None, None); self.tick()
        self.assertEqual(self.installs, []); self.assertEqual(len(self.told), 1)
        self.u.command('/updates on', {}, None, None); self.tick(); self.assertEqual(len(self.installs), 1)

    # ---------- 自动更新批 B 第 2 条：updates.auto_patch，缺省关 ----------
    ON = {'auto_patch': True}

    def test_auto_patch_off_by_default_only_reminds(self):
        self.bot("3.2.1"); self.tick()   # 不写 auto_patch
        self.tick(); self.assertEqual((self.ups, len(self.told)), ([], 1))

    def test_auto_patch_upgrades_a_patch_once_and_tells(self):
        self.bot('3.2.1'); self.tick(cfg=self.ON); self.tick(cfg=self.ON)
        self.assertEqual(len(self.ups), 1, '同一版只自动试一次'); self.assertEqual(len(self.told), 1)   # 升完、回滚由 upgrade_tick 另行告诉主人
        self.assertTrue(self.told[0].startswith('Yonty Bot 3.2.0 → 3.2.1 是补丁版'), self.told[0])
        self.bot('3.2.2'); self.tick(cfg=self.ON); self.assertEqual(len(self.ups), 2, '出了更新的版本照常再走一遍')

    def test_auto_patch_waits_for_idle_even_when_no_wait_below(self):
        self.bot('3.2.1', wait=False); self.idle = False; self.tick(cfg=self.ON)
        self.assertEqual((self.ups, self.told), ([], []))
        self.idle = True; self.tick(cfg=self.ON); self.assertEqual(len(self.ups), 1)

    def test_auto_patch_outside_wait_below_ignores_tasks_but_needs_no_chat(self):
        """约定 2：不在 wait_below 要求等任务的范围时，有任务在跑也可以走 /upgrade（那条路自己处理在跑的任务），只要没有对话在用（quiet）。
        没给 quiet（老的调用方）还是等完全空闲。工具的自动装仍然只在完全空闲时。"""
        self.bot('3.2.1', wait=False); self.idle = False
        self.tick(cfg=self.ON, quiet=lambda: False); self.assertEqual((self.ups, self.installs), ([], []))
        self.tick(cfg=self.ON, quiet=lambda: True); self.assertEqual((self.ups, self.installs), ([1], []))
        self.u.put(failed={}); self.bot('3.2.2', wait=True); self.new['lark-cli'] = '1.0.5'; self.tick(cfg=self.ON, quiet=lambda: True)
        self.assertEqual((self.ups, self.installs), ([1], []), '在 wait_below 范围里：有任务在跑就不升')
        self.bot('3.2.3', wait=False); self.tick(cfg=self.ON, quiet=lambda: True)
        self.assertEqual((self.ups, self.installs), ([1, 1], []), '产品升了就回来；任务还在跑，工具不装')
        self.idle = True; self.tick(cfg=self.ON, quiet=lambda: True); self.assertEqual(self.installs, [('lark-cli', '1.0.5')])

    def test_quiet_now_ignores_tasks_but_sees_chats_and_upgrades(self):
        self.assertTrue(self.b.quiet_now())
        t = self.e.task(); self.assertTrue(self.b.quiet_now(), '任务在跑也算空闲（等不等任务由 /upgrade 那条路按 wait_below 决定）'); self.e.t.update(t['id'], status='done')
        self.b.inflight = 1; self.assertFalse(self.b.quiet_now()); self.b.inflight = 0
        self.b.pending = [1]; self.assertFalse(self.b.quiet_now()); self.b.pending = []
        self.b.save(self.b.UPGRADE_FILE, {"status": "running", "requested": time.time()}); self.assertFalse(self.b.quiet_now())
        self.b.save(self.b.UPGRADE_FILE, {"status": "done"}); self.assertTrue(self.b.quiet_now())

    def test_updates_kick_passes_the_decision_log_and_quiet(self):
        """服务的更新节拍把决策日志和 quiet 传进去：查不到的那一条进 state/decisions.jsonl。"""
        self.u.check_bot = lambda m: (_ for _ in ()).throw(RuntimeError('取不到源码仓库的更新：断网'))
        self.u.agent_updates = None; self.b.agent_updates.tick = lambda *a, **k: None
        with self.assertLogs('bridge', level='WARNING'):
            self.u.put(last=0); th = self.b.updates_kick(); th.join(20); self.assertFalse(th.is_alive())
        rows = [json.loads(x) for x in (self.e.inst / 'state' / 'decisions.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]
        self.assertEqual(rows[-1]['kind'], 'Yonty Bot 新版查不到', rows); self.assertIn('RuntimeError: 取不到源码仓库的更新', rows[-1]['why'])

    def test_updates_kick_state_change_beats_the_minute_throttle(self):
        """更新节拍一分钟一次是空闲降频；状态文件被改写（例如定时拨回 last）时不能被降频吞掉，要立刻补一拍。"""
        calls = []
        self.u.tick = lambda *a, **k: calls.append('u')
        self.b.agent_updates.tick = lambda *a, **k: None
        th = self.b.updates_kick(); self.assertIsNotNone(th); th.join(20); self.assertFalse(th.is_alive())
        self.assertEqual(calls, ['u'])
        self.assertIsNone(self.b.updates_kick(), '状态没变的一分钟内不白起线程')
        self.u.put(last=0)
        th = self.b.updates_kick(); self.assertIsNotNone(th, '状态变了不能等下一分钟'); th.join(20); self.assertFalse(th.is_alive())
        self.assertEqual(calls, ['u', 'u'])

    def test_updates_kick_does_not_hide_a_state_write_during_the_tick(self):
        """更新线程自己记账也不把状态差异吃掉：下一拍多补一次；这样 tick 期间外部拨回时间同样不会被盖掉。补过没再写就回到一分钟降频。"""
        calls = []
        def tick(*a, **k):
            calls.append('u')
            if len(calls) == 1: self.u.put(last=123)
        self.u.tick = tick
        self.b.agent_updates.tick = lambda *a, **k: None
        th = self.b.updates_kick(); self.assertIsNotNone(th); th.join(20); self.assertFalse(th.is_alive())
        th = self.b.updates_kick(); self.assertIsNotNone(th, 'tick 写下的状态变化不能吃掉'); th.join(20); self.assertFalse(th.is_alive())
        self.assertEqual(calls, ['u', 'u'])
        self.assertIsNone(self.b.updates_kick(), '补过以后状态没再变，不一直白起线程')

    def test_auto_patch_only_reminds_minor_manual_or_after_updates_off(self):
        self.bot('3.3.0'); self.tick(cfg=self.ON)                                        # 不是补丁版
        self.u.put(failed={}); self.bot('3.2.2', manual='先改配置'); self.tick(cfg=self.ON)   # 有人工步骤
        self.u.put(failed={}); self.bot('3.2.3'); self.u.put(auto=False); self.tick(cfg=self.ON)   # /updates off 之后不自动开始
        self.assertEqual(self.ups, []); self.assertEqual(len(self.told), 3)
        for text in self.told: self.assertIn('发 /upgrade 升', text)

    def test_auto_patch_wait_below_waits_for_tasks(self):
        """wait_below 要等任务而现在就在跑任务：不升、不提醒（到空闲时自己升），也不算试过。"""
        self.bot('3.2.1', wait=True); self.idle = False; self.tick(cfg=self.ON)
        self.assertEqual((self.ups, self.told), ([], []))
        self.idle = True; self.tick(cfg=self.ON); self.assertEqual(len(self.ups), 1)

    def test_auto_patch_launch_failure_is_told_and_not_retried(self):
        self.bot('3.2.1'); up = []
        def boom(): up.append(1); raise OSError('systemd-run 没了')
        with self.assertLogs('bridge', level='ERROR'):   # 错误照常往上抛（updates_kick 记日志），主人也被告诉
            with self.assertRaises(OSError): self.u.put(last=0); self.u.tick({'enabled': True, **self.ON}, {}, lambda: True, lambda t: self.told.append(t) or True, boom)
        self.u.put(last=0); self.u.tick({'enabled': True, **self.ON}, {}, lambda: True, lambda t: self.told.append(t) or True, boom)
        self.assertEqual(len(up), 1); self.assertIn('自动升级没启动成：OSError: systemd-run 没了', self.told[-1])
        self.assertIn('这一版不再自动试', self.told[-1])

    # ---------- 自动更新批 B 第 3 条：/status 里的一行 ----------
    def test_status_shows_new_version_only_for_owner_in_private(self):
        """/status 里“有新版”那一行只在主人私聊里出现；没有新版、停在现在的版本都不提。版本号不写死：这一行跟在跑的版本比（生成记录里的 version，
        scaffold 按仓库的 VERSION 写的），记下的最新版取它的补丁号加一，VERSION 升到哪一版都算新版。"""
        run = self.b.META['version']; a, b, c = map(int, run.split('.')); new = f'{a}.{b}.{c + 1}'
        st = lambda **k: self.b.status_text(self.e.ev('/status', **k))
        rec = lambda latest: {'yonty-bot': {'current': run, 'latest': latest, 'manual': '', 'wait': False, 'points': []}}
        self.u.put(info=rec(run))
        self.assertNotIn('有新版', st())   # 没有新版不显示
        self.u.put(info=rec(new))
        self.assertIn(f'有新版 {new}，发 /upgrade 升', st())
        self.assertNotIn(f'有新版 {new}', st(sender=A.MATE)); self.assertNotIn(f'有新版 {new}', st(chat_type='group'))
        self.u.command('/updates pin yonty-bot', {}, None, None); self.assertNotIn(f'有新版 {new}', st())   # 停在现在的版本就不提

    def test_status_compares_with_the_running_version(self):
        """记录还是升级前查的（current 5.1.9、latest 5.2.0），实例已经在跑 5.2.0：不算有新版。"""
        meta = dict(self.b.META)
        self.u.put(info={'yonty-bot': {'current': '5.1.9', 'latest': meta['version'], 'manual': '', 'wait': False, 'points': []}})
        self.assertEqual(self.u.status_line(meta), '')
        self.u.put(info={'yonty-bot': {'current': '5.1.9', 'latest': '99.0.0', 'manual': '', 'wait': False, 'points': []}})
        self.assertEqual(self.u.status_line(meta), '有新版 99.0.0，发 /upgrade 升')

    def bot(self, latest, manual='', wait=False):
        self.u.check_bot = lambda m: {'current': '3.2.0', 'latest': latest, 'changes': '', 'manual': manual, 'wait': wait, 'points': []}

    # ---------- 自动更新批 B 第 1 条：产品自身的新版提醒 ----------
    def source(self, notes):
        """一个源码仓库加它的远端：在用的那版是 5.2.0（或 meta 写的版本），远端已经是 5.3.1。"""
        d, bare = self.e.base / 'src', self.e.base / 'src.git'
        git = lambda *a, cwd=None: subprocess.run(['git', *a], cwd=cwd, capture_output=True, text=True, check=True)
        git('init', '-q', '--bare', str(bare)); git('init', '-q', '-b', 'main', str(d))
        (d / 'UPGRADE.json').write_text(json.dumps({'wait_below': '5.2.0', 'notes': notes}), encoding='utf-8')
        (d / 'CHANGELOG.md').write_text('# 更新日志\n\n## [5.2.0] - 2026-12-08\n\n### 新增\n- 旧的要点\n', encoding='utf-8')
        (d / 'VERSION').write_text('5.2.0\n', encoding='utf-8')
        git('add', '-A', cwd=d); git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', '5.2.0', cwd=d)
        git('remote', 'add', 'origin', str(bare), cwd=d); git('push', '-q', '-u', 'origin', 'main', cwd=d)
        old = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=d, capture_output=True, text=True).stdout.strip()
        (d / 'VERSION').write_text('5.3.1\n', encoding='utf-8')
        (d / 'CHANGELOG.md').write_text('# 更新日志\n\n## [5.3.1] - 2026-12-20 **升级会等任务跑完**\n\n### 新增\n- 要点一\n- 要点二\n- 要点三\n- 要点四\n\n### 修复\n- 修了一处\n'
                                    '\n## [5.3.0] - 2026-12-15 **需要人工步骤**\n\n### 变更\n- 上一版的要点\n\n## [5.2.0] - 2026-12-08\n\n### 新增\n- 旧的要点\n', encoding='utf-8')
        git('add', '-A', cwd=d); git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', '5.3.1', cwd=d)
        git('push', '-q', 'origin', 'main', cwd=d)
        return {'source': str(d), 'version': '5.2.0', 'commit': old}

    def test_check_bot_reads_version_upgrade_json_and_changelog(self):
        m = P.load('updates'); meta = self.source({'5.3.0': '先改配置'})
        x = m.check_bot(meta)
        self.assertEqual((x['current'], x['latest'], x['wait'], x['manual']), ('5.2.0', '5.3.1', False, '先改配置'))
        self.assertEqual(x['points'], ['要点一', '要点二', '要点三'])   # 只要这一版的前三条，不要别的版本那一节的
        meta['version'] = '5.1.0'; self.assertTrue(m.check_bot(meta)['wait'])   # 在用的低于 wait_below：升级要等任务

    def test_decision_log_that_fails_does_not_stop_the_check(self):
        self.u.check_bot = lambda m: (_ for _ in ()).throw(RuntimeError('断网'))
        with self.assertLogs('bridge', level='WARNING') as logs: self.u.check({'version': '5.2.0'}, lambda kind, **kw: (_ for _ in ()).throw(OSError('磁盘满')))
        self.assertEqual(len(logs.records), 2); self.assertIn('decision log upd.decide_bot failed', logs.records[1].getMessage())

    def test_check_bot_unreachable_keeps_last_result_logs_and_records_one_decision(self):
        """约定 1：查不到只记一条决策日志、保留上次的结果；不是主人面前的错误。"""
        self.u.check_bot = lambda m: {'current': '5.2.0', 'latest': '5.3.0', 'changes': '', 'manual': '', 'wait': False, 'points': ['旧的要点']}
        self.u.put(last=0); self.u.check({'version': '5.2.0'}); self.assertEqual(self.u.state()['info']['yonty-bot']['points'], ['旧的要点'])
        def bad(m): raise RuntimeError("取不到源码仓库的更新：断网")
        self.u.check_bot = bad; seen = []
        with self.assertLogs('bridge', level='WARNING') as logs: self.u.put(last=0); self.u.check({'version': '5.2.0'}, lambda kind, **kw: seen.append(dict(kind=kind, **kw)))
        self.assertEqual(len(logs.records), 1); self.assertIn('update check yonty-bot failed', logs.records[0].getMessage())
        self.assertEqual(self.u.state()['info']['yonty-bot']['latest'], '5.3.0')   # 上次的结果还在
        self.assertEqual((len(seen), seen[0]['kind'], seen[0]['tool']), (1, 'Yonty Bot 新版查不到', 'yonty-bot')); self.assertIn('RuntimeError: 取不到源码仓库的更新', seen[0]['why'])
        self.assertEqual(self.told, [])
        with self.assertLogs('bridge', level='WARNING'): self.u.check({'version': '5.2.0'})   # 没给 decide 的调用方照旧只记日志

    def test_disabled_means_no_check_at_all(self):
        self.u.check_bot = lambda m: self.fail('updates.enabled 关了就不查')
        self.u.put(last=0); self.u.tick({'enabled': False}, {}, lambda: True, lambda t: True, lambda: None)

    def test_bot_itself_is_told_once_with_points_wait_manual_and_how(self):
        self.u.check_bot = lambda m: {'current': '5.2.0', 'latest': '5.3.0', 'changes': '', 'manual': '先改配置', 'wait': True, 'points': ['要点一', '要点二']}
        self.tick(); self.tick()
        self.assertEqual((len(self.told), self.ups), (1, []), '缺省只提醒，不自己升')
        text = self.told[0]
        for w in ('5.2.0 → 5.3.0', '要点一', '要点二', '升级要等任务跑完', '有人工步骤：先改配置', '发 /upgrade 升'): self.assertIn(w, text)
        self.u.check_bot = lambda m: {'current': '5.2.0', 'latest': '5.3.1', 'changes': '', 'manual': '', 'wait': False, 'points': []}
        self.tick()
        self.assertEqual(len(self.told), 2); self.assertIn('升级不用等任务跑完，没有人工步骤。发 /upgrade 升', self.told[1])

    def test_bot_lines_follow_instance_language(self):
        x = {'current': '5.2.0', 'latest': '5.3.0', 'manual': '', 'wait': False, 'points': ['point one']}
        self.assertEqual(self.u.bot_lines(x, 'en'), ['· yonty-bot 5.2.0 → 5.3.0', '  · point one',
                                                    'The upgrade does not wait for running tasks; no manual steps. Send /upgrade to upgrade'])

    def test_changelog_points_only_that_section_and_shortened(self):
        ch = '# 更新日志\n\n## [1.2.3] - 2026-01-01\n\n### 新增\n- ' + '很长的要点' * 60 + '\n- 第二条\n- 第三条\n- 第四条\n\n## [1.2.2]\n- 旧版本的要点\n'
        pts = self.u.changelog_points(ch, '1.2.3')
        self.assertEqual((len(pts), pts[1:]), (3, ['第二条', '第三条'])); self.assertTrue(len(pts[0]) <= 161 and pts[0].endswith('…'), pts[0])
        self.assertEqual(self.u.changelog_points(ch, '1.2.2'), ['旧版本的要点'])
        self.assertEqual(self.u.changelog_points(ch, '9.9.9'), []); self.assertEqual(self.u.changelog_points('', '1.2.3'), [])
        self.assertEqual(self.u.changelog_points('## 1.2.3\n- 甲\n- 乙\n\n## 1.2.30\n- 别的版本\n', '1.2.3'), ['甲', '乙'])   # 节标题不带方括号也认；1.2.30 不是 1.2.3
        self.assertEqual(self.u.changelog_points('## [1.2.3] 2026-01-01\n- 甲\n', '1.2.3'), ['甲'])
        self.assertEqual(self.u.changelog_points('## [1.2.3]\n- 安装向导：一条命令装好。它按固定顺序走七步。还有第三句。\n', '1.2.3'),
                         ['安装向导：一条命令装好。它按固定顺序走七步。还有第三句。'])   # 不超过宽度就整条留着

    def test_interrupted_install_goes_back(self):
        self.have['lark-cli'] = '0.0.0'; self.u.put(doing={'tool': 'lark-cli', 'from': '1.0.1', 'to': '1.0.5'})
        self.assertIn('已退回', self.u.recover()); self.assertEqual(self.have['lark-cli'], '1.0.1'); self.assertEqual(self.u.recover(), '')

    def test_claude_switches_only_after_tests_and_cache_check(self):
        self.u.BASE = str(self.e.base / 'cc'); os.makedirs(self.u.claude_exe('2.1.2')); seen = []
        self.u.fetch_claude = lambda v: (True, '')
        for bad in ('unittest', '--cache-check', ''):
            seen.clear()
            def run(cmd, *a, **k): seen.append(cmd); return (1 if bad and bad in cmd else 0), ''
            self.u.run = run; self.u.put(failed={})
            ok, text = self.u.apply('claude', '2.1.2', {'source': str(A.ROOT)})
            self.assertEqual(ok, not bad, text); self.assertEqual(bool(self.u.state().get('claude_bin')), not bad)
        self.assertTrue(os.environ['PATH'].startswith(self.u.claude_exe('2.1.2')))

    def test_baseline_keeps_version(self):
        self.u.BASE = str(self.e.base / 'cc'); os.makedirs(self.u.claude_exe('2.1.1')); self.u.fetch_claude = lambda v: (True, '')
        self.tick(); self.assertEqual(self.u.state()['claude_bin'], self.u.claude_exe('2.1.1'))
        self.have['claude'] = '2.1.9'; self.tick(); self.assertEqual(self.u.state()['claude_bin'], self.u.claude_exe('2.1.1'))

    def test_owner_private_only_and_locked(self):
        c = lambda **k: self.b.service_command(self.e.ev('/updates', **k))
        self.assertIn('只有', c(sender=A.MATE)); self.assertIn('私聊', c(chat='oc_g', chat_type='group')); self.assertIn('还没查过', c())
        deny = json.loads((self.e.inst / 'claude-settings.json').read_text())['permissions']['deny']
        for p in ('updates.py', 'decide.py', 'state/**'): self.assertIn(f'Edit(/{self.e.inst}/{p})', deny)


class PackUpstreamTest(Base):
    """自动更新批 B 第 5 条：模式包的上游。源码仓库、上游地址、自检、gh 都是假的，不联网。"""
    UP = {"name": "pstack", "repo": "https://example.invalid/cursor/plugins", "dir": "pstack", "version": "0.15.51",
          "version_url": "https://up.example.invalid/pstack/package.json", "raw_url": "https://up.example.invalid/pstack/",
          "files": {"workflow/plan.md": "sha256:" + hashlib.sha256(b"plan v1").hexdigest()}}

    def setUp(self):
        super().setUp()
        self.src = self.e.base / 'src'; (self.src / 'app' / 'packs' / 'sf').mkdir(parents=True)
        self.meta = {'source': str(self.src), 'version': '5.2.0'}
        self.net = {self.UP["version_url"]: b'{"version": "0.15.51"}', self.UP["raw_url"] + "workflow/plan.md": b"plan v1"}
        self.fetched, self.ran, self.checks = [], [], []
        self.u.fetch_bytes = lambda url: self.fetched.append(url) or self.net[url]
        self.real_run, self.u.run = self.u.run, lambda cmd, *a, **k: self.ran.append(cmd) or (0, '')
        self.real_selfcheck, self.u.pack_selfcheck = self.u.pack_selfcheck, lambda src, facts=None: self.checks.append(src) or (True, '')
        # gh 只认注入的假的：临时目录里一个真的起得来的假 gh（绝对路径，参数记进 self.gh_log）。这个类里 gh_path 一律指向它，本机装没装 gh、
        # 登没登录（CI 上装了、还登录着）都不关测试的事，夹具的 bin/ 里没有 gh，不打桩的话 CI 上真找得到。真去找的 self.real_gh_path
        # 只有测找程序规矩的那一条用，PATH 由它自己给全
        fake = self.e.base / 'fake-gh'; fake.mkdir(); self.gh_log = fake / 'calls.jsonl'; self.gh_log.touch(); self.gh = fake / 'gh'
        self.gh.write_text(FAKE_GH, encoding='utf-8'); self.gh.chmod(0o755)
        self.real_gh_path, self.u.gh_path = self.u.gh_path, lambda: str(self.gh)
        self.tell = lambda t: self.told.append(t) or True
        self.write_pack()

    def write_pack(self, **edit):
        (self.src / 'app' / 'packs' / 'sf' / 'pack.json').write_text(json.dumps({
            "id": "sf", "i18n": {"zh-CN": {"name": "软件工厂"}, "en-US": {"name": "Software factory"}}, "upstream": dict(self.UP, **edit)}), encoding='utf-8')

    def gh_calls(self):
        """假 gh 被起过的参数，一次一条。"""
        return [json.loads(l) for l in self.gh_log.read_text(encoding='utf-8').splitlines()]

    def test_selfcheck_runs_the_pack_tests_in_the_source_tree(self):
        seen = []
        self.u.run = lambda cmd, *a, **k: seen.append((cmd, a)) or (0, '')
        (self.src / 'tests').mkdir()
        self.assertEqual(self.real_selfcheck(str(self.src)), (True, ''))
        self.assertEqual(seen[0][0][1:], ['--no-optional-locks', '-C', str(self.src), 'status', '--porcelain'], '跑之前先看源码树干不干净')
        cmd, (timeout, env, cwd) = seen[1]
        self.assertEqual(cmd[1:], ['-B', '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_pack.py', '-q'])   # -B：不往源码仓库里写 .pyc
        self.assertEqual((cwd, timeout), (str(self.src), 900)); self.assertIsInstance(env, dict)
        self.assertEqual((env['PYTHONDONTWRITEBYTECODE'], env['TMPDIR'].startswith(str(self.e.inst / 'state') + '/')), ('1', True))   # 临时文件放实例状态目录
        self.assertEqual(seen[2][0][1:], seen[0][0][1:], '跑完再核对一次'); self.assertEqual(list((self.e.inst / 'state').glob('selfcheck-*')), [], '用完就删')
        self.assertEqual(self.real_selfcheck(''), (False, '源码仓库里没有 tests/，自检没跑'))

    def git_tree(self, body):
        """一个真的 git 仓库当源码树：tests/test_pack.py 的内容由测试给。"""
        src = self.e.base / 'tree'; (src / 'tests').mkdir(parents=True)
        (src / 'tests' / 'test_pack.py').write_text(body, encoding='utf-8'); self.commit(src)
        return src

    def commit(self, src):
        for a in (('init', '-q'), ('add', '.'), ('-c', 'user.email=t@e.invalid', '-c', 'user.name=t', 'commit', '-qm', 'init')):
            self.assertEqual(subprocess.run(['git', '-C', str(src), *a], capture_output=True, text=True, timeout=60).returncode, 0)

    def test_selfcheck_writes_nothing_into_the_source_tree_and_a_dirty_tree_fails_it(self):
        """自检不往源码仓库里写：不写 .pyc，测试里的临时文件落进实例状态目录下跑完就删的目录；跑完核对源码树的 git status，不干净（跑之前就不干净的也算）
        或核对不了（不是 git 仓库）都当自检没过，说明里写清是哪些、是跑自检时出现的还是之前就有的。真的起 git 和 python，源码树是临时目录里的仓库。"""
        self.u.run = self.real_run
        src = self.git_tree("import unittest, tempfile\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertIn('selfcheck-', tempfile.gettempdir())\n")
        files = lambda: sorted(str(p.relative_to(src)) for p in src.rglob('*') if p.is_file())
        before = files()
        self.assertEqual(self.real_selfcheck(str(src)), (True, ''))
        self.assertEqual(files(), before, '源码树里没有多出 .pyc 或别的文件'); self.assertEqual(list((self.e.inst / 'state').glob('selfcheck-*')), [])
        (src / 'junk.txt').write_text('x', encoding='utf-8')
        ok, detail = self.real_selfcheck(str(src), facts := {})
        self.assertEqual((ok, '跑自检前就有的：?? junk.txt' in detail, '不干净' in detail), (False, True, True))
        self.assertEqual(facts, {'why': 'tree_dirty', 'rc': 0, 'ran': 1, 'failed': 0, 'new': 0, 'old': 1}, '记下的是结构化字段：哪一项没过、条数，不带文件名')
        (src / 'junk.txt').unlink(); shutil.rmtree(src); src = self.git_tree("import unittest\nclass T(unittest.TestCase):\n    def test_w(self):\n        open('written-by-test.txt', 'w').write('x')\n")
        ok, detail = self.real_selfcheck(str(src), facts := {})
        self.assertEqual((ok, '跑自检时出现的：?? written-by-test.txt' in detail), (False, True), detail)
        self.assertEqual(facts, {'why': 'tree_dirty', 'rc': 0, 'ran': 1, 'failed': 0, 'new': 1, 'old': 0})
        plain = self.e.base / 'plain'; (plain / 'tests').mkdir(parents=True); (plain / 'tests' / 'test_pack.py').write_text('import unittest\n', encoding='utf-8')
        ok, detail = self.real_selfcheck(str(plain), facts := {})
        self.assertEqual(facts, {'why': 'tree_unknown'})
        self.assertEqual((ok, detail.startswith('源码树的 git status 没跑成，核对不了干不干净，自检按没过算：')), (False, True), '不是 git 仓库，核对不了：按没过算')

    def test_selfcheck_failure_reasons_follow_instance_language(self):
        """自检没过的两句原因（源码树的 git status 没跑成、实例状态目录下建不了临时目录）是给主人看的：从词表取，跟着实例语言，不写死英文。"""
        src = self.src; (src / 'tests').mkdir()
        real = self.u.inst_cfg, self.u.run, self.u.scratch_dir
        def boom(): raise OSError('disk full')
        rows = (('zh', '源码树的 git status 没跑成，核对不了干不干净，自检按没过算：', '实例状态目录下建不了自检用的临时目录，自检没跑：disk full'),
                ('en', "The source tree's git status did not run, so whether it is clean cannot be checked; the self-check counts as failed: ",
                 'cannot create a scratch directory for the self-check under the instance state directory, so it did not run: disk full'))
        try:
            for lang_, tree, scratch in rows:
                self.u.inst_cfg = lambda lang_=lang_: {'language': lang_}
                self.u.run = lambda cmd, *a, **k: (128, 'fatal: not a git repository'); self.u.scratch_dir = real[2]
                ok, detail = self.real_selfcheck(str(src))
                self.assertEqual((ok, detail.startswith(tree), detail.endswith('fatal: not a git repository')), (False, True, True), detail)
                self.u.run = lambda cmd, *a, **k: (0, ''); self.u.scratch_dir = boom
                self.assertEqual(self.real_selfcheck(str(src)), (False, scratch))
        finally: self.u.inst_cfg, self.u.run, self.u.scratch_dir = real

    def tick(self, force=False, again=True):
        """每天查一次由 tick 决定（那一拍里跟产品自己的新版一起查）；这里直接查一遍。force 是主人发 /packs check：同一版再说一次。"""
        self.u.packs_tick(self.meta, self.tell, force=force)

    def test_new_upstream_selfcheck_ok_files_unchanged_follows_once(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'
        self.tick()
        self.assertEqual(self.checks, [str(self.src)])   # 先跑了这个包的自检
        rec = self.u.state()['packs']['sf']
        self.assertEqual((rec['followed'], rec['latest']), ('0.15.52', '0.15.52')); self.assertNotIn('fail', rec)
        self.assertEqual(self.told, ['软件工厂模式的上游 pstack 从 0.15.51 到 0.15.52，依据的文件没变，已跟上。']); told = list(self.told)
        self.tick(); self.assertEqual((self.checks, self.told), ([str(self.src)], told))   # 再查：记录已经跟上，没有比记下的新，不说也不再自检

    def test_changed_upstream_file_is_not_followed_and_offers_two_options(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.net[self.UP["raw_url"] + "workflow/plan.md"] = b"plan v2"
        self.tick()
        rec = self.u.state()['packs']['sf']
        self.assertNotIn('followed', rec)
        self.assertEqual({k: rec['fail'][k] for k in ('v', 'from', 'step', 'changed', 'unrecorded', 'missing')},
                         {'v': '0.15.52', 'from': '0.15.51', 'step': 'files', 'changed': ['workflow/plan.md'], 'unrecorded': [], 'missing': []})
        self.assertEqual(len(self.told), 1)
        for w in ('软件工厂模式的上游 pstack 从 0.15.51 到 0.15.52，没有跟：依据的上游文件有变化。', '· 变了：workflow/plan.md',
                  '· /packs skip sf：这一版先不跟，不再提醒', '· /packs issue sf：生成议题草稿'): self.assertIn(w, self.told[0])
        self.tick(); self.assertEqual(len(self.told), 1, '同一版只说一次'); self.assertEqual(rec['told'], '0.15.52')
        self.tick(force=True); self.assertEqual(len(self.told), 2, '/packs check 是主人自己要看')

    def test_unrecorded_hashes_never_count_as_unchanged(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'
        self.write_pack(files={"workflow/plan.md": "", "kit/a.md": ""}); self.fetched.clear()
        self.tick(); self.assertNotIn('followed', self.u.state()['packs']['sf'])
        self.assertIn('· 还没记哈希，核对不了：kit/a.md, workflow/plan.md', self.told[-1]); self.assertEqual(self.fetched, [self.UP["version_url"]])
        self.u.put(packs={}); self.write_pack(files={}); self.told.clear()   # 另一次：一个文件都没记
        self.tick(); self.assertNotIn('followed', self.u.state()['packs']['sf'])
        self.assertIn('· 依据的上游文件还没记（pack.json 的 upstream.files 是空的），核对不了', self.told[-1])

    def test_file_that_cannot_be_fetched_is_not_followed(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; del self.net[self.UP["raw_url"] + "workflow/plan.md"]
        with self.assertLogs('bridge', level='WARNING') as logs: self.tick()
        self.assertIn('pack upstream file workflow/plan.md not fetched', logs.records[0].getMessage())
        self.assertEqual(self.u.state()['packs']['sf']['fail']['missing'], ['workflow/plan.md']); self.assertIn('· 取不到：workflow/plan.md', self.told[0])

    def test_selfcheck_failure_is_not_followed_and_keeps_the_output(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.u.pack_selfcheck = lambda src, facts=None: (False, f'FAILED {self.e.home}/tests/test_x.py')
        self.tick()
        fail = self.u.state()['packs']['sf']['fail']
        self.assertEqual((fail['step'], fail['changed']), ('selfcheck', []))
        for w in ('这个包的自检没过（在源码仓库里跑 tests/test_pack.py）', f'FAILED {self.e.home}/tests/test_x.py'): self.assertIn(w, self.told[0])
        self.assertNotIn(self.UP["raw_url"] + "workflow/plan.md", self.fetched)   # 自检没过就不再核对文件

    def test_unreachable_upstream_only_logs_and_keeps_the_last_result(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.tick(); self.assertEqual(self.u.state()['packs']['sf']['followed'], '0.15.52')
        self.tick(); self.assertEqual(self.u.state()['packs']['sf']['followed'], '0.15.52')
        self.net.clear(); self.told.clear(); self.checks.clear()
        with self.assertLogs('bridge', level='WARNING') as logs: self.tick()
        self.assertEqual(len(logs.records), 1); self.assertIn('pack sf upstream check failed', logs.records[0].getMessage())
        self.assertEqual((self.told, self.checks, self.u.state()['packs']['sf']['followed']), ([], [], '0.15.52'))

    def test_upstream_version_is_only_json_with_x_y_z_and_other_responses_count_as_not_found(self):
        """version_url 只认不超大的 JSON、version 是 x.y.z。错误页里带着版本号、纯文本、带奇怪字符的版本号、超大的响应都当查不到：
        只记日志和决策日志，不写记录（followed 更不写），也不挡后面的真实新版。"""
        bad = [b'<html><body>temporary error, see release 99.0.0</body></html>', b'0.15.99', b'{"tag_name": "0.15.99"}', b'[{"version": "0.15.99"}]',
               b'{"version": "v0.15.99"}', b'{"version": "0.15.99; rm -rf /"}', b'{"version": "0.15.99-beta"}', b'{"version": "0.15.99\\u0000"}',
               b'{"version": 0.15.99}', b'{"version": "0.15.99", "pad": "' + b'x' * self.u.VERSION_MAX + b'"}']
        seen = []
        for body in bad:
            self.net[self.UP["version_url"]] = body
            with self.assertLogs('bridge', level='WARNING') as logs: self.u.packs_tick(self.meta, self.tell, decide=lambda kind, **kw: seen.append((kind, kw)))
            self.assertIn('pack sf upstream check failed', logs.output[0], body)
        self.assertEqual([(k, kw['pack']) for k, kw in seen], [('模式包上游查不到', 'sf')] * len(bad))
        self.assertTrue(any('超过' in kw['why'] for _, kw in seen) and all('x.y.z' in kw['why'] for _, kw in seen[:-1]))
        self.assertEqual((self.u.state().get('packs'), self.checks, self.told), ({}, [], []))   # 没跟上，也没跟主人说
        self.net[self.UP["version_url"]] = b'{"name": "pstack", "version": "0.15.52"}'; self.tick()
        self.assertEqual(self.u.state()['packs']['sf']['followed'], '0.15.52', '查得到真实的新版照常跟上')
        up = dict(self.UP, version_url="", version_file="pstack/VERSION", files={})   # 仓库里的版本文件：纯文本也行，但同样只认 x.y.z
        (self.src / 'app' / 'packs' / 'sf' / 'pack.json').write_text(json.dumps({"id": "sf", "upstream": up}), encoding='utf-8')
        for body in (b'<html>0.15.99</html>', b'0.15.99-beta'):
            self.net[self.UP["raw_url"] + "pstack/VERSION"] = body; seen.clear()
            with self.assertLogs('bridge', level='WARNING'): self.u.packs_tick(self.meta, self.tell, decide=lambda kind, **kw: seen.append(kw))
            self.assertIn('pstack/VERSION', seen[0]['why'])
        self.net[self.UP["raw_url"] + "pstack/VERSION"] = b'0.15.99\n'; self.tick()
        self.assertIn('到 0.15.99，没有跟', self.told[-1]); self.assertEqual(self.u.state()['packs']['sf']['fail']['v'], '0.15.99')

    def test_same_or_older_upstream_and_no_source_are_quiet(self):
        self.tick(force=True); self.assertEqual((self.told, self.checks), ([], []))
        self.net[self.UP["version_url"]] = b'{"version": "0.15.50"}'; self.tick(); self.assertEqual((self.told, self.checks), ([], []))
        self.u.packs_tick({}, self.tell, force=True); self.assertEqual(self.u.state().get('packs'), {'sf': {'latest': '0.15.50'}})   # 没有源码仓库：不查，记录不动

    def test_skip_quiets_that_version_and_a_newer_one_is_checked_again(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.net[self.UP["raw_url"] + "workflow/plan.md"] = b"plan v2"; self.tick()
        self.assertEqual(self.u.packs_command('/packs skip sf', self.meta, self.tell), '软件工厂模式的上游 0.15.52 这一版先不跟，不再提醒。')
        self.tick(); self.assertEqual(len(self.told), 1)
        self.net[self.UP["version_url"]] = b'{"version": "0.15.53"}'; self.tick()
        self.assertEqual(len(self.told), 2); self.assertIn('从 0.15.51 到 0.15.53，没有跟', self.told[1])

    def test_packs_lists_and_rejects_bad_writing(self):
        text = self.u.packs_command('/packs', self.meta, self.tell)
        self.assertEqual(text, '· 软件工厂模式：上游 pstack，跟着 0.15.51，上游最新 ?\n写法：/packs｜/packs check｜/packs skip 名字｜/packs issue 名字 [send]。名字：sf')
        for bad in ('/packs bogus', '/packs skip nope', '/packs skip sf extra', '/packs issue sf extra', '/packs check now'):
            self.assertEqual(self.u.packs_command(bad, self.meta, self.tell), text.splitlines()[-1])

    def test_packs_is_owner_private_only(self):
        c = lambda **k: self.b.service_command(self.e.ev('/packs', **k))
        self.assertIn('只有', c(sender=A.MATE)); self.assertIn('私聊', c(chat_type='group'))
        self.assertIn('跟着 0.15.51', c())
        self.assertIn('/packs', self.b.help_text(self.e.ev('/help'), True, 'system'))   # 进了“系统”那一组

    def test_packs_check_runs_now_and_tells(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'
        self.assertEqual(self.u.packs_command('/packs check', self.meta, self.tell), '在查，查完私聊你。')
        end = time.time() + 30
        while len(self.told) < 2 and time.time() < end: time.sleep(0.1)
        self.assertEqual(len(self.told), 2, self.told); self.assertIn('依据的文件没变，已跟上', self.told[0])
        self.assertTrue(self.told[1].startswith('查完了：\n· 软件工厂模式：上游 pstack，跟着 0.15.52，上游最新 0.15.52'), self.told[1])

    def test_daily_tick_checks_pack_upstreams_in_the_same_daily_beat(self):
        """模式包的上游跟产品自己的新版是同一拍：每天查一次的那一拍里一起查，一天之内的其它节拍不查；updates.enabled 关了都不查。"""
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.u.check_bot = lambda m: None; self.u.current = lambda t: ''
        self.u.put(last=time.time()); self.u.tick({'enabled': True}, self.meta, lambda: True, self.tell, lambda: None)
        self.assertEqual((self.checks, self.fetched), ([], []), '一天之内：不查')
        self.u.tick({'enabled': False}, self.meta, lambda: True, self.tell, lambda: None); self.assertEqual(self.fetched, [])
        self.u.put(last=0); self.u.tick({'enabled': True}, self.meta, lambda: True, self.tell, lambda: None)
        self.assertEqual(self.u.state()['packs']['sf']['followed'], '0.15.52'); self.assertEqual(self.fetched, [self.UP["version_url"], self.UP["raw_url"] + "workflow/plan.md"])

    def test_one_pack_that_cannot_be_checked_does_not_block_the_others_and_is_recorded(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'
        (self.src / 'app' / 'packs' / 'zt').mkdir(); (self.src / 'app' / 'packs' / 'zt' / 'pack.json').write_text(json.dumps({
            "id": "zt", "upstream": dict(self.UP, name="zeta", version_url="https://up.example.invalid/zeta.json")}), encoding='utf-8')
        seen = []
        with self.assertLogs('bridge', level='WARNING') as logs: self.u.packs_tick(self.meta, self.tell, decide=lambda kind, **kw: seen.append(dict(kind=kind, **kw)))
        self.assertIn('pack zt upstream check failed', logs.output[0])
        self.assertEqual([(r['kind'], r['pack']) for r in seen], [('模式包上游查不到', 'zt')]); self.assertEqual(self.u.tr('upd.decide_pack'), '模式包上游查不到')
        self.assertEqual(self.u.state()['packs']['sf']['followed'], '0.15.52', '别的包照常跟上')
        self.assertEqual(self.u.state()['packs'].get('zt', {}), {}, '查不到的包不留记录')
        self.assertEqual(len(self.told), 1); self.assertIn('已跟上', self.told[0])

    def test_other_manifest_spellings_and_a_local_repository_without_raw_url(self):
        """约定只要求记下仓库地址、目录、依据的版本、文件和哈希：键名和文件表的形状没写死。repository / directory、
        [{path, sha256}]、版本号从仓库里的 version_file 读；没写 raw_url 时按仓库地址加仓库相对路径，从打得开的本地仓库里读。"""
        repo = self.e.base / 'up'; (repo / 'pstack').mkdir(parents=True)
        (repo / 'pstack' / 'VERSION').write_text('0.15.53\n', encoding='utf-8'); (repo / 'pstack' / 'a.md').write_text('a 1\n', encoding='utf-8')
        h = lambda b: hashlib.sha256(b).hexdigest()
        up = {"repository": "file://" + str(repo), "directory": "pstack", "version": "0.15.52", "version_file": "pstack/VERSION",
              "files": [{"path": "pstack/a.md", "hash": h(b"a 1\n")}]}
        (self.src / 'app' / 'packs' / 'sf' / 'pack.json').write_text(json.dumps({"id": "sf", "upstream": up}), encoding='utf-8')
        self.net.clear(); self.tick()
        self.assertEqual((self.fetched, self.checks), ([], [str(self.src)]))   # 没走网络：从本地仓库读的
        self.assertEqual(self.u.state()['packs']['sf']['followed'], '0.15.53')
        self.assertEqual(self.told, ['sf模式的上游 pstack 从 0.15.52 到 0.15.53，依据的文件没变，已跟上。'])
        (repo / 'pstack' / 'a.md').write_text('a 2\n', encoding='utf-8'); (repo / 'pstack' / 'VERSION').write_text('0.15.54\n', encoding='utf-8')
        self.told.clear(); self.tick()
        self.assertNotIn('followed', self.u.state()['packs']['sf'].get('fail', {})) ; self.assertEqual(self.u.state()['packs']['sf']['fail']['changed'], ['pstack/a.md'])
        self.assertIn('· 变了：pstack/a.md', self.told[0])
        n = self.u.norm_upstream({"repo": "https://github.com/o/n.git", "files": {"k/a.md": "", "k/b.md": "md5:x"}, "dir": "k"})
        self.assertEqual((n["name"], n["files"]), ("k", {"k/a.md": "", "k/b.md": ""}), '认不出的哈希算还没记；没写名字先取上游目录')
        self.assertEqual(self.u.norm_upstream({"repo": "https://github.com/o/n.git", "files": {}})["name"], "n", '没有目录就取仓库名')
        self.assertEqual(self.u.norm_upstream({"repo": "https://example.invalid/r", "files": {"a.md": "sha256:" + h(b"x")}})["files"], {"a.md": "sha256:" + h(b"x")})

    def test_remote_repository_without_raw_url_says_it_cannot_read(self):
        up = dict(self.UP, version_url="", version_file="pstack/package.json", raw_url="")
        self.write_pack(**{k: v for k, v in up.items() if k != "name"})
        with self.assertLogs('bridge', level='WARNING') as logs: self.tick()
        self.assertIn('raw_url', logs.output[0]); self.assertEqual((self.told, self.u.state()['packs']), ([], {}))
        (self.src / 'app' / 'packs' / 'sf' / 'pack.json').write_text(json.dumps({"id": "sf", "upstream": dict(self.UP, version_url="", raw_url="")}), encoding='utf-8')
        with self.assertLogs('bridge', level='WARNING') as logs: self.tick()
        self.assertIn('no version_url or version_file in the manifest', logs.output[0])   # 没写版本号从哪查

    def test_unreadable_pack_json_uses_the_manifest_next_to_notice_and_fails_selfcheck(self):
        """pack.json 坏了：清单还在 NOTICE.md 旁（约定允许的另一种），上游照查；这个包的格式校验没过，不跟上，告诉主人是自检没过。"""
        (self.src / 'app' / 'packs' / 'sf' / 'NOTICE.md').write_text('改写自 pstack', encoding='utf-8')
        (self.src / 'app' / 'packs' / 'sf' / 'upstream.json').write_text(json.dumps({"upstream": self.UP}), encoding='utf-8')
        (self.src / 'app' / 'packs' / 'sf' / 'pack.json').write_text('{ broken json', encoding='utf-8')
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'
        with self.assertLogs('bridge', level='WARNING') as logs: self.tick()
        self.assertIn('pack sf manifest unreadable', logs.output[0])
        self.assertEqual((self.checks, self.fetched), ([], [self.UP["version_url"]]))   # 格式校验没过：不再跑包里的测试，也不核对文件
        rec = self.u.state()['packs']['sf']; self.assertNotIn('followed', rec); self.assertEqual((rec['fail']['step'], rec['fail']['v']), ('selfcheck', '0.15.52'))
        self.assertEqual(rec['fail']['facts'], {'why': 'manifest'}); self.assertIn('JSONDecodeError', rec['fail']['detail'], '原文只给主人看，草稿里不进')
        self.assertTrue(self.told[0].startswith('sf模式的上游 pstack 从 0.15.51 到 0.15.52，没有跟：这个包的自检没过（读这个包的 pack.json（格式校验））。' + chr(10) + 'JSONDecodeError'), self.told[0])
        self.assertNotIn('已跟上', self.told[0]); self.assertIn('· /packs skip sf：这一版先不跟，不再提醒', self.told[0])
        self.assertEqual(self.u.packs_command('/packs', self.meta, self.tell).splitlines()[0], '· sf模式：上游 pstack，跟着 0.15.51，上游最新 0.15.52（有新版没跟）')

    def test_issue_draft_is_stored_scrubbed_and_nothing_is_submitted(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.net[self.UP["raw_url"] + "workflow/plan.md"] = b"plan v2"; self.tick()
        self.assertEqual(self.u.pack_issue_draft('none', self.meta), 'none没有没跟上的记录，没东西可写。要现在查一遍发 /packs check。')
        n = len(self.told)
        r = self.u.packs_command('/packs issue sf', self.meta, self.tell)
        path = self.e.inst / 'state' / 'pack-update-issues' / 'sf-0.15.52.md'
        body = path.read_text(encoding='utf-8')
        self.assertEqual(self.told[n:], [body], '草稿私聊发给主人（批 A 第 9 条）')
        self.assertEqual(r, '议题草稿已私聊你，也存在实例目录里。\n看过没问题就在私聊回 /packs issue sf send，提交到 DwDestiny/yonty-bot；要改就自己贴。你回之前谁都不提交。')
        for w in ('# 软件工厂模式：上游 pstack 0.15.52 有变化，还没跟上', '| 哪个模式包 | 软件工厂模式（包 sf；上游仓库 https://example.invalid/cursor/plugins 的 pstack/ 目录） |',
                  '| 从哪版到哪版 | 0.15.51 → 0.15.52 |', '| 哪一步没过 | 核对依据的上游文件 |', '| 有变化的文件 | 变了：workflow/plan.md |',
                  '| 复现用的命令 | /packs check |', '| Yonty Bot 的版本 | 5.2.0 |', f'| 操作系统和机器架构 | {platform.system()} {platform.machine()} |'):
            self.assertIn(w, body)
        self.assertEqual(len(body.strip().splitlines()), 11)   # 标题、空行、表头、分隔行、八行：没有别的
        for private in (str(self.e.home), str(self.e.inst), A.OWNER, str(self.src)): self.assertNotIn(private, body)
        self.assertEqual(self.ran, [], '主人回 send 之前谁都不提交')

    def test_issue_draft_has_no_raw_selfcheck_output_only_fixed_sentences(self):
        """议题草稿的说明不放自检输出的原文（规矩同批 A）：真跑一次自检，测试的断言消息里放着没有固定形状的聊天内容、主人名字、任务内容——
        主人私聊里看得到原文，草稿里一个字都没有（连失败的测试名也不进）；说明那一格只有写死的句子和结构化字段（哪一项没过、退出码、跑了几个、几个没过）。
        记录里没有能用的结构化字段（老记录，或测试、复现脚本手拼的）、原因认不得、数字不是整数，都是“原文不进议题”那句；英文实例是英文。"""
        secret = 'SECRET-CHAT-CONTENT 小王 SECRET-TASK-BRIEF'
        self.u.run, self.u.pack_selfcheck = self.real_run, self.real_selfcheck   # 真跑自检：真的起 git 和 python
        src = self.git_tree("import unittest\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.fail('" + secret + "')\n")
        facts = {}
        ok, detail = self.real_selfcheck(str(src), facts)
        self.assertEqual((ok, secret in detail), (False, True), '主人看的说明带着原文')
        self.assertEqual(facts, {"why": "tests_failed", "rc": 1, "ran": 1, "failed": 1})
        self.meta['source'] = str(src); m = {"id": "sf", "upstream": self.u.norm_upstream(self.UP)}; rec = {}
        told = self.u.pack_follow('sf', m, rec, '0.15.51', '0.15.52', self.meta)
        self.assertIn(secret, told, '主人私聊里看得到原文')
        self.assertIn('这个包的自检没过（在源码仓库里跑 tests/test_pack.py）。', told)
        fail = rec['fail']
        self.assertEqual((fail['step'], fail['facts'], secret in fail['detail']), ('selfcheck', {"why": "tests_failed", "rc": 1, "ran": 1, "failed": 1}, True))
        body = self.u.pack_issue_text(m, fail, self.meta)
        self.assertIn('| 说明 | 在源码仓库里跑 tests/test_pack.py没过：退出码 1，跑了 1 个测试，1 个没过。自检输出的原文不进议题，本机发 /packs check 能重看。 |', body)
        self.assertEqual(len(body.strip().splitlines()), 11, '说明只有一行')
        for private in (secret, 'SECRET-', '小王', 'test_bad', 'AssertionError', str(src)): self.assertNotIn(private, body)
        ups, self.u.pack_upstreams = self.u.pack_upstreams, (lambda meta: {'sf': m})
        try: self.u.put(packs={'sf': rec}); self.u.pack_issue_draft('sf', self.meta)
        finally: self.u.pack_upstreams = ups
        self.assertEqual((self.e.inst / 'state' / 'pack-update-issues' / 'sf-0.15.52.md').read_text(encoding='utf-8'), body, '存下并私聊给主人的草稿就是这一份')
        hidden = '| 说明 | 这一步的说明带着自检输出的原文，不进议题；本机发 /packs check 能重看。 |'
        for bad in ({"v": "0.15.52", "from": "0.15.51", "step": "selfcheck", "detail": secret}, dict(fail, facts={"why": "made-up", "rc": secret}),
                    dict(fail, facts={"why": "tests_failed", "rc": secret, "ran": "1", "failed": 1}), dict(fail, facts="x"), dict(fail, facts=[1])):
            text = self.u.pack_issue_text(m, bad, self.meta)
            self.assertIn(hidden, text); self.assertNotIn(secret, text)
        step = '在源码仓库里跑 tests/test_pack.py没过：'
        for facts, want in (({"why": "tree_dirty", "new": 2, "old": 1, "rc": 0}, '跑完源码树的 git status 不干净：跑自检时出现 2 条，跑之前就有 1 条'),
                            ({"why": "tree_dirty", "new": 1, "old": 0, "rc": 1, "ran": 3, "failed": 2}, '跑完源码树的 git status 不干净：跑自检时出现 1 条，跑之前就有 0 条；退出码 1，跑了 3 个测试，2 个没过'),
                            ({"why": "tree_unknown"}, '源码树的 git status 没跑成，核对不了干不干净'), ({"why": "scratch_failed"}, '实例状态目录下建不了自检用的临时目录，自检没跑'),
                            ({"why": "nosrc"}, '源码仓库里没有 tests/，自检没跑')):
            self.assertIn('| 说明 | ' + step + want + '。自检输出的原文不进议题，本机发 /packs check 能重看。 |', self.u.pack_issue_text(m, dict(fail, facts=facts), self.meta), facts)
        self.assertIn('| 说明 | 读这个包的 pack.json（格式校验）没过：pack.json 读不出来或不是合法的 JSON。自检输出的原文不进议题，本机发 /packs check 能重看。 |',
                      self.u.pack_issue_text(m, dict(fail, facts={"why": "manifest"}), self.meta))
        real = self.u.inst_cfg
        try:
            self.u.inst_cfg = lambda: {'language': 'en'}
            self.assertEqual(next(l for l in self.u.pack_issue_text(m, fail, self.meta).splitlines() if l.startswith('| Detail |')),
                             '| Detail | running tests/test_pack.py in the source repository failed: exit code 1; tests run: 1, failed: 1. The raw self-check output is left out of the issue; run /packs check locally to see it. |')
            self.assertIn('| Detail | This step\'s explanation contains raw self-check output and is left out of the issue; run /packs check locally to see it. |', self.u.pack_issue_text(m, {"step": "selfcheck", "v": "0.15.52"}, self.meta))
        finally: self.u.inst_cfg = real

    def test_issue_draft_scrubs_whole_secret_values_and_every_absolute_path(self):
        """草稿的每一格都过脱敏兜底（写死的复现命令那一行除外）：包名、上游的名字、目录、有变化的文件、Yonty Bot 的版本里混进密钥或私人路径也换掉
        （自检输出的原文本来就不进草稿，见上一条）。上游仓库是公开的网址时照写（草稿本来就要写它），是本地仓库的路径就照脱敏；依据的上游文件的相对路径照写。"""
        secret = 'sk-live-secret-123'
        m = {"id": "sf", "i18n": {"zh-CN": {"name": "软件工厂"}}, "upstream": dict(self.UP, name="pstack /srv/private dir/up", dir="pstack " + secret)}
        fail = {"v": "0.15.52", "from": "0.15.51", "step": "files", "changed": ["kit/" + secret + ".md", "/srv/private dir/prod-credential.txt"], "unrecorded": [], "missing": ["ghp_" + 'a1b2c3d4e5' * 3]}
        body = self.u.pack_issue_text(m, fail, dict(self.meta, version="5.2.0 " + str(self.e.inst)))
        self.assertEqual(body, '\n'.join([
            '# 软件工厂模式：上游 pstack <路径> 0.15.52 有变化，还没跟上', '', '| 项 | --- |', '| 哪个模式包 | 软件工厂模式（包 sf；上游仓库 https://example.invalid/cursor/plugins 的 pstack ***/ 目录） |',
            '| 从哪版到哪版 | 0.15.51 → 0.15.52 |', f'| 操作系统和机器架构 | {platform.system()} {platform.machine()} |', '| 哪一步没过 | 核对依据的上游文件 |', '| 说明 |  |',
            '| 有变化的文件 | 变了：kit/***.md, <路径>; 取不到：*** |', '| 复现用的命令 | /packs check |', f'| Yonty Bot 的版本 | 5.2.0 <实例目录> |']))
        for private in (secret, 'prod-credential.txt', '/srv', 'private', 'ghp_', str(self.e.inst)): self.assertNotIn(private, body)
        local = {"id": "sf", "upstream": dict(self.UP, repo="file://" + str(self.e.base / 'up'))}
        self.assertIn('上游仓库 file://<家目录> 的 pstack/ 目录', self.u.pack_issue_text(local, fail, {}))   # 临时目录下的本地仓库：以 /tmp/ 开头的整段换成家目录的记号（不留后半段）

    def test_scrub_masks_standalone_tokens_and_eats_whole_paths(self):
        """脱敏兜底集中成 app/scrub.py（批 A 合并后两批共用）：单独出现的常见令牌（sk-…、ghp_…、github_pat_…、AKIA…、xox?-…、Google 的、JWT）和私钥块打码，
        "api_key": "…" 这种带引号的写法也遮到行尾；绝对路径整段吃掉：带空格、冒号、括号的不留后半段，两行里的两条路径不并成一条。
        依据的上游文件的相对路径照写；英文实例的记号也是英文；普通词（task-free、desk-based、太短的 sk-）不动。草稿的每一格都过它。"""
        sc = lambda text, source=None: self.u.scrub(text, source)
        for token in ('sk-live-secret-123', 'sk-ant-api03-abcdefghijklmnopqrstuvwxyz', 'ghp_' + 'a1b2c3d4e5' * 3, 'gho_' + 'b1c2d3e4f5' * 3, 'github_pat_' + 'x1y2z3' * 6,
                      'AKIAABCDEFGHIJKLMNOP', 'xoxb-123456789012-abcdefghijkl', 'AIza' + 'q' * 35, 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.eyJzaWciOiJhYmNkZWZnaGlr'):
            self.assertEqual(sc('FAILED credential seen: ' + token + ' tail'), 'FAILED credential seen: *** tail', token)
        self.assertEqual(sc('-----BEGIN RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----\nafter'), '***\nafter')
        self.assertEqual(sc('{"api_key": "abc", "n": 1}\nX-Token: q w'), '{"api_key": ***\nX-Token: ***')
        self.assertEqual(sc('task-free desk-based risk-taker sk-ab ghp_short AKza0123456789ABCDEF'), 'task-free desk-based risk-taker sk-ab ghp_short AKza0123456789ABCDEF')
        for p in ('/srv/private dir/prod-credential.txt', '/srv/colon:dir/prod-credential.txt', '/srv/paren(dir)/prod-credential.txt'):
            self.assertEqual(sc('FAILED ' + p + '\nnext line'), 'FAILED <路径>\nnext line', p)
        self.assertEqual(sc(f'FAILED /srv/x {self.e.base}/w/y z/w.md\nnext line'), 'FAILED <路径> <家目录>\nnext line')   # 临时目录下的那一截整段换成家目录的记号，不留后半段
        self.assertEqual(sc('a /srv/x b/c.py:12 d\n/srv/e/f'), 'a <路径>:12 d\n<路径>')
        for same in ('变了：workflow/plan.md, pstack/a.md', 'ou_x oc_y @x on_ab om_abc key value'):   # 写死的复现命令那一行不过脱敏
            self.assertEqual(sc(same), same)
        for text, want in ((f'see {self.src}/tests/test_pack.py', 'see <源码目录>'), (f'see {self.e.inst}/state/x', 'see <实例目录>'), (f'see {self.e.home}/w', 'see <家目录>'), ('see ~/proj/a/b.ts', 'see <家目录>')):
            self.assertEqual(sc(text, str(self.src)), want, text)   # 整段换成记号，不留后半段：实例目录、源码目录换成自己的记号，家目录、临时目录、~ 开头的换成家目录的记号
        self.assertEqual(sc('file:///srv/up 的 pstack/ 目录 by ou_abc123 @bob from https://x.invalid/a?u=1'), 'file://<路径> 的 pstack/ 目录 by <ID> <用户名> from <链接>')
        self.assertEqual(self.u.scrubber.scrub('see /srv/private dir/x.py in ~/a by ou_abc123 @bob from https://x.invalid', 'en'), 'see <path> in <home> by <ID> <username> from <URL>')
        m = {"id": "sf", "upstream": {"name": "pstack", "repo": "file:///srv/private dir/up", "dir": "pstack"}}
        fail = {"v": "0.15.52", "from": "0.15.51", "step": "files", "changed": ["kit/ghp_" + 'a1b2c3d4e5' * 3 + ".md", "/srv/private dir/prod-credential.txt"], "unrecorded": [], "missing": []}
        body = self.u.pack_issue_text(m, fail, {})
        self.assertIn('上游仓库 file://<路径> 的 pstack/ 目录', body); self.assertIn('| 有变化的文件 | 变了：kit/***.md, <路径> |', body)
        for private in ('ghp_', 'a1b2c3d4e5', 'prod-credential.txt', '/srv', 'private'): self.assertNotIn(private, body)
        home = os.path.expanduser('~')   # 第四轮审查复现 repro_issue_scrub_home_suffix：上游仓库在家目录下的私人目录里，以前只换前缀、private-upstream/repo 照留
        body = self.u.pack_issue_text({"id": "sf", "upstream": {"name": "pstack", "repo": "file://" + home + "/private-upstream/repo", "dir": "pstack"}}, fail, {})
        self.assertIn('上游仓库 file://<家目录> 的 pstack/ 目录', body)
        for private in ('private-upstream', home): self.assertNotIn(private, body)

    def test_issue_send_needs_a_draft_a_repo_and_gh(self):
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.net[self.UP["raw_url"] + "workflow/plan.md"] = b"plan v2"; self.tick()
        self.assertEqual(self.u.pack_issue_draft('sf', self.meta).splitlines()[-1], '看过没问题就在私聊回 /packs issue sf send，提交到 DwDestiny/yonty-bot；要改就自己贴。你回之前谁都不提交。')
        path = str(self.e.inst / 'state' / 'pack-update-issues' / 'sf-0.15.52.md')
        cfg_file = self.e.inst / 'config.json'; cfg = json.loads(cfg_file.read_text(encoding='utf-8'))
        cfg['updates']['issue_repo'] = ''; cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell), f'没配 updates.issue_repo，没提交。草稿在 {path}，请自己贴到仓库。')
        del cfg['updates']['issue_repo']; cfg_file.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell, cfg={'updates': {'issue_repo': ''}}), f'没配 updates.issue_repo，没提交。草稿在 {path}，请自己贴到仓库。',
                         '运行中的配置优先于磁盘上的')
        self.u.gh_path = lambda: ''   # 没装：这台机器装没装 gh 不关测试的事（CI 的机器上装了、还登录着），装没装只认这个桩
        for cfg in ({}, {'updates': {}}):
            self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell, cfg=cfg), f'本机的 gh 没装或没登录，没提交。草稿在 {path}，请自己贴到仓库。')
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell), f'本机的 gh 没装或没登录，没提交。草稿在 {path}，请自己贴到仓库。')
        self.u.gh_path = lambda: str(self.gh)   # 装了：注入的假 gh
        self.u.run = lambda cmd, *a, **k: self.ran.append(cmd) or ((1, 'not logged in') if 'auth' in cmd else (0, '')); self.ran.clear()
        self.assertIn('gh 没装或没登录', self.u.packs_command('/packs issue sf send', self.meta, self.tell))
        self.assertFalse(any('create' in c for c in self.ran), self.ran)   # 没草稿、没配仓库、没装、没登录：一次都没提交（只可能问过登录状态）
        self.u.run = lambda cmd, *a, **k: self.ran.append(cmd) or (0, ''); self.ran.clear()   # 运行中的配置没写这个键：本产品的仓库
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell, cfg={}), '议题已提交：DwDestiny/yonty-bot')
        self.assertEqual(self.ran, [[str(self.gh), 'auth', 'status'], [str(self.gh), 'issue', 'create', '--repo', 'DwDestiny/yonty-bot', '--title', '软件工厂模式：上游 pstack 0.15.52 有变化，还没跟上', '--body-file', path]],
                         '起的只有注入的假 gh（绝对路径）：先问登录状态，再建议题到 --repo 写的仓库')

    def test_issue_send_after_owner_reply_submits_with_gh(self):
        """主人回了 send 才提交：用的就是注入的假 gh（绝对路径，这里真的把它起起来），先问登录状态再建议题；没登录、gh 报错都不说提交了，也不记提交过。"""
        self.net[self.UP["version_url"]] = b'{"version": "0.15.52"}'; self.net[self.UP["raw_url"] + "workflow/plan.md"] = b"plan v2"; self.tick(); self.u.pack_issue_draft('sf', self.meta)
        path = str(self.e.inst / 'state' / 'pack-update-issues' / 'sf-0.15.52.md'); self.u.run = self.real_run
        gh, mark = str(self.gh), lambda name: self.gh.parent / name
        used = self.e.base / 'REAL-GH-USED'; decoy = self.e.bin / 'gh'   # 冒充本机装的、登录着的真 gh，放在夹具 PATH 的第一项上（CI 就是这样的机器）：被起过会留痕
        decoy.write_text('#!/bin/sh\ntouch ' + str(used) + '\n', encoding='utf-8'); decoy.chmod(0o755)
        self.assertEqual(self.gh_calls(), [], '主人回 send 之前一次都没起过 gh')
        mark('logged-out').touch()
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell), f'本机的 gh 没装或没登录，没提交。草稿在 {path}，请自己贴到仓库。')
        self.assertEqual(self.gh_calls(), [[gh, 'auth', 'status']], '没登录：只问过登录状态，没建议题')
        mark('logged-out').unlink(); mark('fail-create').touch()
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell), 'gh 没提交成：gh: boom')
        self.assertNotIn('submitted', self.u.state()['packs']['sf'], '没提交成不记提交过')
        mark('fail-create').unlink()
        self.assertEqual(self.u.packs_command('/packs issue sf send', self.meta, self.tell), '议题已提交：https://github.com/DwDestiny/yonty-bot/issues/7')
        self.assertEqual(self.gh_calls()[-2:], [[gh, 'auth', 'status'], [gh, 'issue', 'create', '--repo', 'DwDestiny/yonty-bot', '--title', '软件工厂模式：上游 pstack 0.15.52 有变化，还没跟上', '--body-file', path]])
        self.assertTrue(all(c[0] == gh for c in self.gh_calls()), '起过的 gh 只有注入的那一个')
        self.assertFalse(used.exists(), 'PATH 第一项上冒充的真 gh 一次都没被起过：这个类里找 gh 只认注入的桩')
        self.assertEqual(self.u.state()['packs']['sf']['submitted'], '0.15.52')

    def test_gh_path_follows_the_program_lookup_rule(self):
        """提交议题用的 gh 按 agents._exe 找（和智能体的程序同一个入口）：PATH 只认绝对项，取到的是真实路径，排在后面的真 gh 轮不到；
        找不到给空串，不退回按名字找。PATH 由测试给全，本机装没装 gh 不关测试的事：系统底座里装着 gh 的目录不带
        （CI 的 /usr/bin 里就有一个还登录着的），所以“找不到”那一格在装了 gh 的机器上也找不到。"""
        real = self.e.base / 'looks-real'; real.mkdir(); decoy = real / 'gh'   # 冒充真 gh：被起过会留下 USED
        decoy.write_text('#!/bin/sh\ntouch ' + str(real / 'USED') + '\n', encoding='utf-8'); decoy.chmod(0o755)
        base = os.pathsep.join(d for d in A.sys_path().split(os.pathsep) if not os.path.exists(os.path.join(d, 'gh')))   # 不带装着 gh 的目录的系统底座
        old = os.environ['PATH']
        try:
            for path, want in ((f'{self.gh.parent}:relative/dir::{real}:{base}', os.path.realpath(str(self.gh))),   # 假的排在前，真的排在后
                               (f'relative/dir::{real}:{base}', os.path.realpath(str(decoy))),                          # 只有相对项和空项的不算，绝对项里的第一个才算
                               (f'relative/dir::{base}', '')):
                os.environ['PATH'] = path; self.assertEqual(self.real_gh_path(), want, path)
        finally: os.environ['PATH'] = old
        self.assertFalse((real / 'USED').exists(), '只找路径，不起程序')


class DecideTest(Base):
    def cfg(self, c): c['decide'] = {'enabled': True, 'backend': 'fake', 'timeout': 1, 'points': {'ambient': 'shadow'}}; c['ambient']['enabled'] = True

    def setUp(self):
        super().setUp(); self.p, self.facts = 0.1, []
        def fake(point, facts, options, cfg):
            self.facts.append(facts)
            if isinstance(self.p, Exception): raise self.p
            return self.p, 100
        self.d.BACKENDS['fake'] = fake
        self.msgs = [{'message_id': 'om_a1', 'content': '服务器密码是 hunter2abc，谁知道怎么重启？', 'create_time': '2026-01-01 10:00', 'sender': {'id': 'ou_zz9', 'name': '某甲', 'sender_type': 'user'}}]
        self.e.respond = lambda *a: '[不回]'

    def flush(self): self.b.ambient_flush('oc_g', self.msgs)
    def mode(self, m): self.b.CFG['decide']['points']['ambient'] = m

    def test_default_backend_is_local_rules(self):
        seen = []
        old = self.d.BACKENDS['rules']
        self.d.BACKENDS['rules'] = lambda point, facts, options, cfg: (seen.append(facts), (0.9, 0))[1]
        try: r = self.d.decide('ambient', '这个怎么配？', ['叫醒', '不用'], {})
        finally: self.d.BACKENDS['rules'] = old
        self.assertEqual((r['option'], r['p'], r['error'], len(seen)), ('叫醒', 0.9, '', 1))
        cfg = json.loads((A.APP / 'config.example.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg['decide']['backend'], 'rules')
        self.assertNotIn('key_file', cfg['decide'])

    def test_shadow_input_is_identical(self):
        import re
        self.mode('off'); self.flush(); self.mode('shadow'); self.flush()
        self.p = RuntimeError('x'); self.flush()
        ps = [s['prompt'] for s in self.e.streams if '群聊旁听' in s['prompt']]
        self.assertEqual(len(ps), 3); self.assertEqual(len(set(ps)), 1)
        envs = [{k: v for k, v in s['env'].items()} for s in self.e.streams]; self.assertEqual(envs[0], envs[1])
        r = self.d.rows('ambient'); self.assertEqual([x['p'] for x in r], [0.1, None]); self.assertEqual(r[0]['actual'], False)

    def test_facts_are_stripped(self):
        self.flush(); f = self.facts[0]
        self.assertNotIn('hunter2abc', f); self.assertIn('某甲', f)
        self.assertEqual(self.d.clean('找 a@b.example 或 10.1.2.3，路径 /home/x/aaaaaaaaaaaaaaaaaaaa/bbbbbbbbbbbbbbbbbbbbbbb'), '找 a@b.example 或 10.1.2.3，路径 /home/x/aaaaaaaaaaaaaaaaaaaa/bbbbbbbbbbbbbbbbbbbbbbb')
        for s in ('sk-abcdefghijklmnop1234', 'ghp_abcdefghijklmnop1234', 'Bearer abc.def', 'https://u:p@h.example/x', 'token: zzz', 'AKIAABCDEFGHIJKLMNOP'):
            self.assertIn('[略]', self.d.clean(s))
        self.assertNotIn('hunter2abc', (self.e.inst / 'state' / 'decide' / 'ambient.jsonl').read_text())

    def test_question_uses_rules_section(self):
        seen = []
        self.d.BACKENDS['fake'] = lambda p, f, o, c: (seen.append(self.d.ask(p, c)['q']), (0.1, 1))[1]
        self.flush(); self.assertIn('群聊旁听', seen[0])

    def test_missing_key_falls_back_to_rules_and_logs_one_line(self):
        missing = str(self.e.base / 'no-such-key')
        fifo = str(self.e.base / 'fifo-key'); os.mkfifo(fifo)
        for backend, path in (('jev', missing), ('openai', str(self.e.base)), ('jev', fifo)):
            with self.assertLogs(self.d.log, level='WARNING') as cm:
                r = self.d.decide('ambient', '这个怎么配？', ['叫醒', '不用'], {'backend': backend, 'key_file': path})
            self.assertEqual((r['option'], r['p'], r['error']), ('叫醒', 0.9, ''))
            self.assertEqual(len(cm.output), 1)
            self.assertIn(f'backend {backend}', cm.output[0]); self.assertIn(path, cm.output[0]); self.assertIn('using rules', cm.output[0])

    def test_fallback_is_marked_in_records_and_counted_separately(self):
        """缺钥匙退回 rules 的判断：jsonl 里带 fallback 标记写明从哪个后端退回、为什么；/decide 单列“退回本机规则 N 次”，不算进正常判断。"""
        missing = str(self.e.base / 'no-such-key')
        self.b.CFG['decide'].update(backend='jev', key_file=missing)
        self.flush()
        rows = self.d.rows('ambient')
        self.assertTrue(rows, '影子模式要记录')
        for r in rows: self.assertEqual(r.get('fallback'), 'jev→rules: 没配钥匙', r)
        rep = self.b.service_command(self.e.ev('/decide'))
        self.assertIn('退回本机规则 1 次', rep)
        self.assertIn('判了 0 批', rep, '退回的不算正常判断')
        normal = [l for l in rep.splitlines() if '出错' in l]
        self.assertTrue(normal and '出错 0 次' in normal[0], '退回不算出错')

    def test_normal_judgment_has_no_fallback_and_counts(self):
        """后端正常判的：没有 fallback 标记，照数进“判了 N 批”，不出退回行。"""
        self.flush()
        rows = self.d.rows('ambient')
        self.assertTrue(rows); self.assertNotIn('fallback', rows[0])
        rep = self.d.report('ambient', {'mode': 'shadow'})
        self.assertIn('判了 1 批', rep); self.assertNotIn('退回本机规则', rep)

    def test_unwritten_backend_uses_jev_only_when_key_usable(self):
        """老实例兼容：没写 backend 时，jev 钥匙在且读得出照旧用 jev；不在、空文件、目录、key_file 写得不对，才用 rules。
        明写 rules（新实例模板）的，钥匙在也不用 jev。"""
        key = self.e.base / 'k'; key.write_text('fake-key-0123456789\n', encoding='utf-8')
        seen = []
        old_jev, old_rules = self.d.BACKENDS['jev'], self.d.BACKENDS['rules']
        self.d.BACKENDS['jev'] = lambda *a: (seen.append('jev'), (0.05, 7))[1]
        self.d.BACKENDS['rules'] = lambda *a: (seen.append('rules'), (0.4, 0))[1]
        self.addCleanup(lambda: self.d.BACKENDS.update({'jev': old_jev, 'rules': old_rules}))
        empty = self.e.base / 'empty'; empty.write_text('', encoding='utf-8')
        for name, cfg, want in (
            ('钥匙在', {'key_file': str(key), 'timeout': 1}, 'jev'),
            ('钥匙不在', {'key_file': str(self.e.base / 'no-such'), 'timeout': 1}, 'rules'),
            ('空文件', {'key_file': str(empty), 'timeout': 1}, 'rules'),
            ('路径是目录', {'key_file': str(self.e.base), 'timeout': 1}, 'rules'),
            ('key_file 写得不对', {'key_file': 123, 'timeout': 1}, 'rules'),
            ('没写 key_file、缺省位置也没有', {'timeout': 1}, 'rules'),
            ('钥匙在但明写 rules', {'backend': 'rules', 'key_file': str(key), 'timeout': 1}, 'rules'),
        ):
            with self.subTest(情形=name):
                seen.clear()
                r = self.d.decide('ambient', '今天食堂不错', ['叫醒', '不用'], dict(cfg))
                self.assertEqual(seen, [want], r)
                self.assertEqual(r['error'], '')

    def test_unwritten_backend_default_key_location(self):
        """没写 backend 也没写 key_file：缺省位置 ~/.config/yonty-bot/jev-api-key 的钥匙在，照样用 jev。"""
        d = self.e.home / '.config' / 'yonty-bot'; d.mkdir(parents=True)
        (d / 'jev-api-key').write_text('fake-key-0123456789\n', encoding='utf-8')
        seen = []
        old_jev = self.d.BACKENDS['jev']
        self.d.BACKENDS['jev'] = lambda *a: (seen.append('jev'), (0.05, 7))[1]
        self.addCleanup(lambda: self.d.BACKENDS.update({'jev': old_jev}))
        r = self.d.decide('ambient', '今天食堂不错', ['叫醒', '不用'], {'timeout': 1})
        self.assertEqual(seen, ['jev'], r)

    def test_bad_key_file_value_falls_back_without_crash(self):
        """key_file 写成数字、列表、含 NUL：当成没配好钥匙退回 rules，不抛异常；/status 说 key_file 写得不对。"""
        for bad in (123, ['a'], 'a\x00b'):
            with self.subTest(bad=repr(bad)):
                cfg = {'backend': 'jev', 'key_file': bad, 'timeout': 1}
                r = self.d.decide('ambient', '这个怎么配？', ['叫醒', '不用'], dict(cfg))
                self.assertEqual((r['option'], r['p'], r['error']), ('叫醒', 0.9, ''))
                self.assertEqual(r.get('fallback'), 'jev→rules: key_file 写得不对')
                self.assertEqual(self.d.key_missing(cfg).get('why'), 'bad_value')
        for bad in (123, ['x'], 'a\x00b'):
            with self.subTest(bad=repr(bad)):
                self.b.CFG['decide'].update(backend='jev', key_file=bad)
                try: st = self.b.status_text(self.e.ev('/status'))
                except Exception as ex: self.fail(f'/status 抛了 {type(ex).__name__}: {ex}')
                self.assertIn('key_file 写得不对', st)
                self.assertNotIn('没配钥匙', st)

    def test_secret_written_into_key_file_is_redacted_everywhere(self):
        """误把密钥本身写进 key_file：日志、key_missing 信息、/status 都不许带出原值，只留 [略]。"""
        secret = 'sk-live-abcdef0123456789abcdef0123456789'
        cfg = {'backend': 'jev', 'key_file': secret, 'timeout': 1}
        with self.assertLogs(self.d.log, level='WARNING') as cm:
            r = self.d.decide('ambient', '这个怎么配？', ['叫醒', '不用'], dict(cfg))
        self.assertEqual((r['option'], r['error']), ('叫醒', ''))
        self.assertTrue(cm.output, '退回要记一行日志')
        for line in cm.output: self.assertNotIn(secret, line, '日志不许带密钥原文')
        self.assertIn('[略]', cm.output[0])
        info = self.d.key_missing(cfg)
        self.assertIsNotNone(info); self.assertNotIn(secret, json.dumps(info, ensure_ascii=False)); self.assertIn('[略]', info['path'])
        self.b.CFG['decide'].update(backend='jev', key_file=secret)
        st = self.b.status_text(self.e.ev('/status'))
        self.assertNotIn(secret, st, '/status 不许带密钥原文'); self.assertIn('没配钥匙', st)

    def test_status_shows_missing_key_fallback_and_how_to_fix(self):
        path = str(self.e.base / 'missing-jev-key')
        self.assertNotIn('没配钥匙', self.b.status_text(self.e.ev('/status')))
        self.b.CFG['decide'].update(backend='jev', key_file=path)
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('判断后端 jev 没配钥匙，现在用本机规则', st)
        self.assertIn(path, st); self.assertIn('只写密钥一行', st)
        with open(path, 'w', encoding='utf-8') as f: f.write('key\n')
        self.assertNotIn('没配钥匙', self.b.status_text(self.e.ev('/status')))

    def test_haiku_without_claude_falls_back_and_status_names_program(self):
        old = os.environ.get('PATH'); os.environ['PATH'] = A.sys_path()
        try:
            with self.assertLogs(self.d.log, level='WARNING') as cm:
                r = self.d.decide('ambient', '这个怎么配？', ['叫醒', '不用'], {'backend': 'haiku', 'timeout': 1})
            self.assertEqual((r['option'], r['p'], r['error']), ('叫醒', 0.9, ''))
            self.assertEqual(len(cm.output), 1)
            self.assertIn('backend haiku', cm.output[0]); self.assertIn('Claude Code', cm.output[0]); self.assertIn('using rules', cm.output[0])
            self.b.CFG['decide'].update(backend='haiku')
            st = self.b.status_text(self.e.ev('/status'))
            self.assertIn('判断后端 haiku 没找到 Claude Code，现在用本机规则', st)
            self.assertNotIn('判断后端 haiku 没配钥匙', st)
        finally:
            if old is None: os.environ.pop('PATH', None)
            else: os.environ['PATH'] = old

    def test_errors_fall_back_and_remind_once(self):
        self.p = urllib.error.HTTPError('u', 402, 'x', {}, None); told = []
        for _ in range(3): r = self.d.decide('ambient', 'x', ['a', 'b'], {'backend': 'fake'}, told.append)
        self.assertIsNone(r['option']); self.assertEqual(len(told), 1); self.assertNotIn('HTTPError', told[0])

    def test_on_skips_low_and_samples(self):
        self.msgs = [dict(self.msgs[0], content='今天食堂不错')]
        self.mode('on'); self.d.random.random = lambda: 0.5
        try:
            self.flush(); self.assertEqual(len(self.e.streams), 0, '低于 0.19，攒着')
            self.p = 0.25; self.msgs = [dict(self.msgs[0], message_id='om_a2', content='后来的')]; self.flush()
            p = self.e.streams[-1]['prompt']; self.assertLess(p.index('om_a1'), p.index('om_a2')); self.assertEqual(self.b.amb_held, {})
            self.assertEqual(self.d.sample_rate('ambient'), 0.2); self.p = 0.05; self.d.random.random = lambda: 0.01; self.flush(); self.assertEqual(len(self.e.streams), 2, '抽中 5% 照常叫醒')
            self.assertTrue(self.d.rows('ambient')[-1]['sampled'])
            self.d.random.random = lambda: 0.5; self.mode('off'); self.flush(); self.assertEqual(len(self.e.streams), 3)
        finally: import importlib; importlib.reload(self.d.random)
        self.assertIn('没叫醒 1 批', self.d.report('ambient', {'mode': 'on'}))

    def test_named_always_wakes_and_errors_wake(self):
        self.mode('on')
        self.msgs = [dict(self.msgs[0], content=f'{self.b.NAME}今天没吭声')]; self.p = 0.01; self.flush(); self.assertEqual(len(self.e.streams), 1)
        self.msgs = [dict(self.msgs[0], content='随便说说')]; self.p = RuntimeError('x'); self.flush(); self.assertEqual(len(self.e.streams), 2)

    def test_drift_turns_skipping_off(self):
        r = {'p': 0.05, 'error': ''}; c = {'mode': 'on'}
        for i in range(20): self.d.record('ambient', p=0.05, actual=i < 3, sampled=True)
        self.assertTrue(self.d.below('ambient', r, c)); self.assertEqual(self.d.sample_rate('ambient'), 0.05)
        self.d.record('ambient', p=0.05, actual=True, sampled=True); self.d.record('ambient', p=0.05, actual=True, sampled=True)
        self.assertFalse(self.d.below('ambient', r, c)); self.assertIn('自动停用', self.d.report('ambient', c))

    def test_task_scores_pick_model(self):
        p = lambda r, c: (lambda x: (x['model'], x['effort'], x['auto_model']))(self.d.pick_task({'risk': r, 'cross': c, 'design': 0, 'mech': 0}))
        for r, c in ((.95, .95), (.4, .5), (.1, .95)): self.assertEqual(p(r, c), ('sonnet', 'medium', True))   # 分数只记录，不定档
        self.d._post = lambda u, b, k, t: {'answers': {q: {'noul': 0.95} for q in b['questions']}}
        self.d._key = lambda c: 'k'
        pm = {'model': 'sonnet', 'effort': 'high', 'auto_model': True}; d = {'title': 'x', 'brief': 'y'}; pts = self.b.CFG['decide']['points']
        self.b.CFG['decide']['backend'] = 'jev'
        pts['task'] = 'off'; self.assertEqual(self.b.task_judge(d, pm), pm)
        pts['task'] = 'shadow'; self.assertEqual(self.b.task_judge(d, pm)['model'], 'sonnet')
        pts['task'] = 'on'; r = self.b.task_judge(d, pm); self.assertEqual((r['model'], r['effort'], r['jev']['risk']), ('sonnet', 'medium', .95))
        def boom(*a): raise TimeoutError()
        self.d._post = boom; r = self.b.task_judge(d, pm); self.assertEqual((r['model'], r['auto_model'], r['jev']['error']), ('sonnet', True, 'TimeoutError'))
        self.d.record('task', task=1, model='sonnet', effort='high', risk=.5)
        out = self.d.report_task({1: {'id': 1, 'status': 'done', 'cost': 3, 'escalated': True, 'verify_fails': 2}}, {'mode': 'on'})
        self.assertIn('验证一次过 0 个，换 opus 1 个，平均 3.0', out)

    def test_decide_first_screen_is_plain_summary_and_detail_has_metrics(self):
        self.mode('shadow'); self.flush()
        out = self.b.service_command(self.e.ev('/decide'))
        self.assertIn('决策点实验', out); self.assertIn('只记录便宜模型会怎么判断', out); self.assertIn('/decide detail', out)
        self.assertNotIn('毫秒', out); self.assertNotIn('美元', out)
        detail = self.b.service_command(self.e.ev('/decide detail'))
        self.assertIn('判断花了', detail); self.assertIn('毫秒', detail)

    def test_key_not_in_session_env(self):
        self.flush(); self.assertFalse([k for s in self.e.streams for k in s['env'] if 'JEV' in k or 'KEY' in k.upper() and 'SESSION' not in k])

    def test_compact_covers_ambient_once(self):
        now = time.time(); m = self.e.t.compact_min()
        self.assertTrue(60000 < m < 120000)
        self.b.sessions['amb:oc_g'] = {'id': 's', 'started': True, 'ctx': m + 1, 'last': now - 51 * 60}
        got = []; self.b.enqueue = lambda k, ev: got.append((k, ev))
        self.b.compact_sweep(now); self.b.compact_sweep(now); self.assertEqual(len(got), 1)
        s = self.b.sessions['amb:oc_g']; s.pop('compacting'); s['compacted'] = now
        self.b.compact_sweep(now + 60); self.assertEqual(len(got), 1, '压过没人说话，不再压')


if __name__ == '__main__': unittest.main()
