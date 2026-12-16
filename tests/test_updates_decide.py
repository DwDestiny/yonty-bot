"""3.2：查更新、装更新（假的源），决策点影子模式；自动更新批 B：Yonty Bot 自己的新版提醒和补丁版自动升（约定 1–3）。

Input:  test_accept_flow 的临时实例；更新源、npm、决策后端都是假的
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json, os, shutil, subprocess, sys, threading, time, unittest, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A
import test_updates_pure as P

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

    def test_fixture_seeds_updates_state_so_first_tick_does_not_check_sources(self):
        """夹具把 updates.json 也种成刚查过：服务的第一拍更新节拍不查官方源（要查的测试自己把 last 拨回 0）。"""
        calls = []
        def latest(tool): calls.append(tool); return (self.new[tool], '')
        self.u.latest = latest
        self.b.agent_updates.tick = lambda *a, **k: None
        th = self.b.updates_kick(); self.assertIsNotNone(th); th.join(20); self.assertFalse(th.is_alive())
        self.assertEqual(calls, [])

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
        for bad in ('--cache-check', ''):   # 整套单元测试不跑了（下面 test_claude_check_never_runs_the_unit_tests）；缓存检查不过就不换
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

    def test_legacy_pack_state_keys_are_dropped_on_next_write(self):
        """老实例 state/updates.json 里残留的 packs、packs_last 不影响读取；下一次写更新状态时顺手去掉，别的键不动。"""
        self.u.fsio.write_json(self.u.F, {'packs': {'sf': {'latest': '0.1.0'}}, 'packs_last': 1, 'info': {'yonty-bot': {'current': '1.0.0'}}}, 1)
        self.u.put(last=0)
        got = self.u.state()
        self.assertNotIn('packs', got); self.assertNotIn('packs_last', got)
        self.assertEqual(got['info'], {'yonty-bot': {'current': '1.0.0'}})
        self.assertEqual(got['last'], 0)

    def test_owner_private_only_and_locked(self):
        c = lambda **k: self.b.service_command(self.e.ev('/updates', **k))
        self.assertIn('只有', c(sender=A.MATE)); self.assertIn('私聊', c(chat='oc_g', chat_type='group')); self.assertIn('还没查过', c())
        deny = json.loads((self.e.inst / 'claude-settings.json').read_text())['permissions']['deny']
        for p in ('updates.py', 'decide.py', 'state/**'): self.assertIn(f'Edit(/{self.e.inst}/{p})', deny)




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
