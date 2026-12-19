"""3.1：消息短清楚、代码按版本放（任务在跑也能升级）、升级每一步被杀都能接上、重启后消息接着办。

Input:  test_accept_flow 的临时实例（Claude、systemd 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import hashlib, importlib.util, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, unittest, uuid
from unittest import mock
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import scaffold_manifest, wait_until  # noqa: E402
import test_accept_flow as A


def load_up(inst):
    spec = importlib.util.spec_from_file_location('up_' + uuid.uuid4().hex[:6], inst / 'upgrade.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


TRACE = '''
import hashlib, json, os
inst, log = os.environ.get("YB_TRACE_INST"), os.environ.get("YB_TRACE_LOG")
watch = json.loads(os.environ.get("YB_TRACE_WATCH", "[]"))
if inst and log:
    cur = os.path.join(inst, "current")
    def snap():
        out = {"current": os.readlink(cur) if os.path.islink(cur) else None, "paths": {}}
        for name in watch:
            p = os.path.join(inst, name)
            d = {"lexists": os.path.lexists(p), "islink": os.path.islink(p)}
            if d["islink"]: d["link"] = os.readlink(p)
            elif os.path.isfile(p):
                with open(p, "rb") as f: d["sha256"] = hashlib.sha256(f.read()).hexdigest()
            out["paths"][name] = d
        return out
    def rec(ev):
        with open(log, "a", encoding="utf-8") as f: f.write(json.dumps(ev, ensure_ascii=False) + "\\n")
    _symlink, _replace, _rename, _remove = os.symlink, os.replace, os.rename, os.remove
    def symlink(src, dst, *a, **k):
        r = _symlink(src, dst, *a, **k); rec({"op": "symlink", "src": src, "dst": dst}); return r
    def replace(src, dst, *a, **k):
        r = _replace(src, dst, *a, **k)
        ev = {"op": "replace", "src": src, "dst": dst}
        if dst == cur: ev["snapshot"] = snap()
        rec(ev); return r
    def rename(src, dst, *a, **k):
        r = _rename(src, dst, *a, **k); rec({"op": "rename", "src": src, "dst": dst}); return r
    def remove(path, *a, **k):
        r = _remove(path, *a, **k); rec({"op": "remove", "path": path}); return r
    os.symlink, os.replace, os.rename, os.remove = symlink, replace, rename, remove
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b, self.t, self.inst = self.e.b, self.e.t, self.e.inst
        self.addCleanup(self.join_bg)

    def join_bg(self):
        """收尾先等升级起的后台线程结束，再删临时实例：升到 done 以后 bridge_watch 起一个线程对各家 Agent 程序跑适配自测，
        它晚一步才 import 模块、往正在删的版本目录里写字节码，临时实例就删不掉（Directory not empty）。"""
        self.assertEqual(self.b.tasks.agents.join_background(30), [], '升级后的后台线程没结束')

    def scaffold(self):
        r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), str(self.inst), '--no-npm'], capture_output=True, text=True, env=self.e.env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def scaffold_traced(self, watch):
        """跑一次 scaffold，临时 sitecustomize 包住 os.symlink/os.replace/os.rename/os.remove：记下顶层改动，
        并在 os.replace 把 current 换到新 release 的那一刻给 watch 里的顶层路径拍快照（含文件内容 sha256）。"""
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / 'events.jsonl'
            (Path(td) / 'sitecustomize.py').write_text(TRACE, encoding='utf-8')
            env = dict(self.e.env)
            env['PYTHONPATH'] = td + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
            env.update(YB_TRACE_INST=str(self.inst), YB_TRACE_LOG=str(log), YB_TRACE_WATCH=json.dumps(list(watch)))
            r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), str(self.inst), '--no-npm'],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return [json.loads(x) for x in log.read_text(encoding='utf-8').splitlines()]


class ReleaseTest(Base):
    def test_layout_and_stable_paths(self):
        """换版本只换 current；实例路径不变（提示词、缓存前缀不动），代码目录机器人改不了。"""
        i = self.inst
        first, before = os.readlink(i / 'current'), self.b.tasks.first_prompt(self.e.task(), 'origin/main')
        settings = (i / 'claude-settings.json').read_text()
        self.assertEqual(self.b.ROOT, str(i)); self.assertEqual(os.readlink(i / 'bridge.py'), 'current/bridge.py')
        for _ in range(4): self.scaffold()
        self.assertNotEqual(os.readlink(i / 'current'), first)
        self.assertEqual((i / 'claude-settings.json').read_text(), settings, '换版本不改设置，缓存前缀不变')
        self.assertNotIn('releases/', before); self.assertNotIn('current/', before)
        self.assertEqual(len(list((i / 'releases').iterdir())), 3)
        self.assertIn(os.path.basename(os.readlink(i / 'current')), os.listdir(i / 'releases'))
        for p in ('releases/**', 'current', 'bridge.py', 'hooks/**'): self.assertIn(f'Edit(/{i}/{p})', settings)

    def test_old_layout_is_converted(self):
        import shutil
        i = self.inst
        for f in ('bridge.py', 'tasks.py'):
            s = (i / f).read_text(); (i / f).unlink(); (i / f).write_text(s)
        s = i / 'hooks'; real = os.path.realpath(s); s.unlink(); shutil.copytree(real, s, symlinks=True); os.rename(i / 'releases', i.parent / 'old-releases-away'); (i / 'current').unlink()
        s = (A.ROOT / 'app' / 'upgrade.py').read_text(); (i / 'upgrade.py').unlink(); (i / 'upgrade.py').write_text(s)
        self.assertTrue(load_up(i).must_wait(str(A.ROOT), '3.1.0'), '还没有 releases：要等任务跑完')
        self.scaffold()
        self.assertTrue((i / 'hooks').is_symlink()); self.assertTrue((i / 'bridge.py').is_symlink())
        up = load_up(i)
        wb = json.loads((A.ROOT / 'UPGRADE.json').read_text())['wait_below']   # 有了 releases：只有低于 wait_below 的要等
        self.assertFalse(up.must_wait(str(A.ROOT), wb)); self.assertTrue(up.must_wait(str(A.ROOT), '3.0.0'))

    def test_prune_never_removes_prev_and_guards_are_new_at_once(self):
        h = self.inst / 'hooks' / 'git_guard.py'; a = os.path.realpath(h)
        self.scaffold()
        self.assertNotEqual(os.path.realpath(h), a, '钩子立即用新版'); self.assertTrue(os.path.exists(a), '上一版还在，可以退回')

    def test_new_code_link_created_before_current_swap(self):
        """已有 current 的实例升级新增顶层软链：切 current 的那一刻新增软链已建好；已有实文件在切换前不被误动。"""
        i = self.inst; new, real_file = 'bridge_relay.py', 'bridge_keep.py'
        self.assertTrue((i / new).is_symlink())
        (i / new).unlink()   # 模拟老实例还没有这一版新增的 CODE 顶层软链
        content = '主人放在顶层的实文件，切 current 前不许动\n'
        (i / real_file).unlink(); (i / real_file).write_text(content, encoding='utf-8')
        old_current = os.readlink(i / 'current')
        events = self.scaffold_traced([new, real_file])
        swaps = [n for n, e in enumerate(events) if e['op'] == 'replace' and e['dst'] == str(i / 'current')]
        self.assertEqual(len(swaps), 1, events)
        swap_at = swaps[0]; snap = events[swap_at]['snapshot']
        self.assertNotEqual(snap['current'], old_current); self.assertTrue(snap['current'].startswith('releases/'), snap)
        self.assertEqual((snap['paths'][new]['lexists'], snap['paths'][new]['islink'], snap['paths'][new].get('link')),
                         (True, True, f'current/{new}'), '切 current 时新增顶层软链还不存在／没指对，存在 ImportError 窗口')
        self.assertEqual((snap['paths'][real_file]['islink'], snap['paths'][real_file].get('sha256')),
                         (False, hashlib.sha256(content.encode()).hexdigest()), '已有实文件在切 current 前被误覆盖')
        new_links = [n for n, e in enumerate(events) if e['op'] == 'symlink' and e['dst'] == str(i / new)]
        self.assertTrue(new_links and new_links[0] < swap_at, '新增顶层软链不是切 current 前直接建的')
        self.assertTrue(os.path.islink(i / new) and os.readlink(i / new) == f'current/{new}')
        self.assertTrue(os.path.islink(i / real_file) and os.readlink(i / real_file) == f'current/{real_file}', '切完 current 后剩余不合目标的项要补齐')

    def test_legacy_layout_creates_current_before_replacing_files(self):
        """没有 current 的旧真文件布局：先建 current 指向新 release，再把旧真文件逐个原子换成指向 current/<f> 的软链。"""
        i = self.inst
        links = scaffold_manifest().INSTANCE_LINKS
        old_hashes = {}
        for f in links:   # 把顶层全部还原成旧布局：真文件／真目录，没有 current
            p = i / f; real = os.path.realpath(p)
            if os.path.isdir(real):
                p.unlink(); shutil.copytree(real, p, symlinks=True)
            else:
                old_hashes[f] = hashlib.sha256(p.read_bytes()).hexdigest()
                p.unlink(); shutil.copy2(real, p)
        os.rename(i / 'releases', i.parent / 'old-releases-away'); (i / 'current').unlink()
        events = self.scaffold_traced(links)
        swaps = [n for n, e in enumerate(events) if e['op'] == 'replace' and e['dst'] == str(i / 'current')]
        self.assertEqual(len(swaps), 1, events)
        swap_at = swaps[0]; snap = events[swap_at]['snapshot']
        self.assertTrue(snap['current'].startswith('releases/') and (i / snap['current']).is_dir(), snap)
        for f in links:
            self.assertFalse(snap['paths'][f]['islink'], f'建 current 时 {f} 应还是旧真文件／真目录')
            self.assertEqual(snap['paths'][f]['lexists'], True)
            if f in old_hashes: self.assertEqual(snap['paths'][f].get('sha256'), old_hashes[f], f'建 current 前 {f} 被替换了')
        top = {str(i / f) for f in links}
        touched = [n for n, e in enumerate(events) if e['op'] in ('replace', 'rename', 'remove') and (e.get('dst') or e.get('path')) in top]
        self.assertTrue(touched and min(touched) > swap_at, '旧真文件在 current 建好之前就被动了')
        for f in links:
            p = i / f
            self.assertTrue(os.path.islink(p) and os.readlink(p) == f'current/{f}', f)
            self.assertTrue(os.path.exists(p), f)
        up = load_up(i)
        self.assertFalse(up.must_wait(str(A.ROOT), json.loads((A.ROOT / 'UPGRADE.json').read_text())['wait_below']))


class SwitchTest(Base):
    def setUp(self):
        super().setUp()
        self.up = load_up(self.inst); self.restarts, self.health = [], []
        self.up.restart = lambda s: self.restarts.append(os.readlink(self.inst / 'current'))
        self.up.healthy = lambda *a, **k: self.health.pop(0) if self.health else True
        self.meta = json.loads((self.inst / 'yonty-bot.json').read_text()); self.prev = os.readlink(self.inst / 'current')
        self.f = Path(self.b.UPGRADE_FILE); self.f.parent.mkdir(exist_ok=True)

    def state(self, **kw):
        s = dict(status='announce', token='t', announced=True, prev=self.prev, old='a', new='a', **{'from': '1', 'to': '2'}); s.update(kw)
        self.f.write_text(json.dumps(s)); return s

    def test_ok(self):
        self.up.backup(); self.up.switch(self.state(), self.meta)
        self.assertEqual(json.loads(self.f.read_text())['status'], 'done'); self.assertNotEqual(self.restarts, [self.prev])

    def test_unhealthy_goes_back_by_entry(self):
        self.up.backup(); self.health[:] = [False, True]; self.up.switch(self.state(), self.meta)
        self.assertEqual(json.loads(self.f.read_text())['status'], 'rolled_back'); self.assertEqual(os.readlink(self.inst / 'current'), self.prev)
        self.assertEqual(len(self.restarts), 2); self.assertEqual(self.restarts[1], self.prev)

    def test_killed_at_each_step_resumes(self):
        class Kill(BaseException): pass
        for where in ('restart', 'healthy', 'put'):
            self.up.backup(); self.state(); self.restarts.clear()
            keep = {n: getattr(self.up, n) for n in ('restart', 'healthy', 'put')}
            def boom(*a, **k): raise Kill()
            if where == 'put':
                def boom(*a, **k):
                    if k.get('status') == 'done': raise Kill()
                    return keep['put'](*a, **k)
            setattr(self.up, where, boom)
            with self.assertRaises(Kill): self.up.switch(json.loads(self.f.read_text()), self.meta)
            setattr(self.up, where, keep[where])
            self.assertIn(json.loads(self.f.read_text())['status'], ('announce', 'restarting'))
            self.up.switch(json.loads(self.f.read_text()), self.meta)
            self.assertEqual(json.loads(self.f.read_text())['status'], 'done', where)
            self.assertTrue((self.inst / 'bridge.py').exists())

    def test_killed_while_rolling_back(self):
        self.up.backup(); self.up.switch(self.state(status='rolling_back', detail='坏了'), self.meta)
        s = json.loads(self.f.read_text()); self.assertEqual((s['status'], s['detail']), ('rolled_back', '坏了'))
        self.assertEqual(self.restarts, [self.prev])

    def test_dead_unit_does_not_block_forever(self):
        self.b.unit_alive = lambda u: False
        self.state(status='restarting', unit='x', updated=time.time() - 600, origin={'channel': 'feishu', 'chat_id': 'o', 'message_id': 'om_x'})
        self.assertTrue(json.loads(self.f.read_text())['status'] == 'restarting'); self.b.upgrade_tick()
        self.assertFalse(self.b.upgrading()); self.assertIn('升级没成', self.e.sent[-1][2]); self.assertIn('当前服务仍是', self.e.sent[-1][2]); self.assertIn('下一步', self.e.sent[-1][2])

    def test_launch_only_pauses_while_switching(self):
        for st, kw, want in (('running', {}, False), ('running', {'waiting': True}, True), ('announce', {}, True), ('restarting', {}, True), ('done', {}, False)):
            self.state(status=st, updated=time.time(), **kw); self.assertEqual(bool(self.b.upgrading()), want, st)

    def progress_notes(self):
        return [x[2] for x in self.e.sent if x[0] == 'reply' and x[1] == 'om_up' and x[2].startswith('升级')]

    def write_progress(self, **kw):
        Path(self.b.UPGRADE_PROGRESS_FILE).write_text(json.dumps(kw))

    def test_progress_report_is_throttled_to_latest_once_a_minute(self):
        self.state(status='running', stage='跑测试', progress='1/4', updated=time.time(), requested=time.time(), origin={'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up'})
        self.b.upgrade_tick()
        notes = self.progress_notes(); self.assertEqual(len(notes), 1); self.assertIn('跑测试 1/4', notes[0])
        s = json.loads(self.f.read_text()); self.assertEqual((s['stage'], s['progress']), ('跑测试', '1/4'))
        s['progress'] = '2/4'; self.f.write_text(json.dumps(s)); self.b.upgrade_tick()
        self.assertEqual(len(self.progress_notes()), 1, '一分钟内的第二次进度先合并，不逐条刷屏')
        self.write_progress(progress_sig='跑测试|2/4', progress_at=time.time() - 61, progress_pending=True, progress_sent=time.time() - 61); self.b.upgrade_tick()
        notes = self.progress_notes(); self.assertEqual(len(notes), 2); self.assertIn('跑测试 2/4', notes[-1])

    def test_progress_report_write_cannot_cover_upgrade_unit_announce(self):
        """确定性交错：服务写进度回报键的那一刻，升级单元恰好写入 announce；分文件后 announce/old/new/prev 必须原样留下。"""
        now = time.time()
        self.state(status='running', stage='备份', progress='', updated=now, requested=now - 120,
                   origin={'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up'})
        self.write_progress(progress_sig='备份|', progress_at=now - 120, progress_pending=True, progress_sent=now - 61)
        orig_save = self.b.save
        def interleave(path, obj):
            if path == self.b.UPGRADE_PROGRESS_FILE:
                cur = json.loads(self.f.read_text())
                cur.update(status='announce', old='old-sha', new='new-sha', prev='prev-release')
                orig_save(self.f, cur)
            return orig_save(path, obj)
        with mock.patch.object(self.b, 'save', side_effect=interleave):
            self.b.upgrade_tick()
        got = json.loads(self.f.read_text())
        self.assertEqual((got['status'], got['old'], got['new'], got['prev']), ('announce', 'old-sha', 'new-sha', 'prev-release'), got)
        self.assertNotIn('progress_sig', got)
        self.assertIn('progress_sig', json.loads(Path(self.b.UPGRADE_PROGRESS_FILE).read_text()))

    def test_same_stage_five_minutes_without_progress_says_what_it_waits_for(self):
        now = time.time()
        self.state(status='running', stage='跑测试', progress='12/40', updated=now, requested=now - 400,
                   origin={'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up'})
        self.write_progress(progress_sig='跑测试|12/40', progress_at=now - 301, progress_pending=False, progress_sent=now - 301, progress_wait_sent=0)
        self.b.upgrade_tick()
        notes = self.progress_notes(); self.assertEqual(len(notes), 1)
        self.assertIn('跑测试 12/40', notes[0]); self.assertIn('超过 5 分钟没有新进展', notes[0]); self.assertIn('正在等这一步完成', notes[0])


class LocalUpgradeCommandTest(Base):
    """本机命令行升级入口：属主能经服务通道起同一个升级单元；越权、沙箱和重复请求都拒。"""

    def setUp(self):
        """服务侧的进程证据隔离成普通登录会话：测试机本身是不是跑在 systemd 单元（含升级单元）里，不影响这批行为测试。
        命令行子进程的环境由 Inst.clean_env 固定清掉外层 FCB_*；要验任务环境的用例显式传，和本机外部环境无关。"""
        super().setUp()
        host_cg = '0::/user.slice/user-1000.slice/session-4242.scope\n'
        patcher = mock.patch.object(self.t, '_cgroup', return_value=host_cg)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start_ident(self):
        srv = self.b.ident_start()
        self.addCleanup(srv.close)

    def upgrade_state(self):
        f = Path(self.b.UPGRADE_FILE)
        return json.loads(f.read_text()) if f.exists() else {}

    def test_owner_can_start_upgrade_and_result_goes_to_owner_dm_with_source(self):
        self.start_ident()
        r = self.e.cli('upgrade')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('本机命令行升级', r.stdout); self.assertIn('开始升级', r.stdout)
        up = self.upgrade_state()
        self.assertEqual((up['status'], up['source']), ('queued', 'cli'))
        self.assertTrue(up.get('token')); self.assertTrue(up.get('unit'))
        self.assertEqual((up['origin'].get('chat_type'), up['origin'].get('message_id')), ('p2p', ''))
        log = (self.e.base / 'systemd_run.log').read_text()
        self.assertIn('upgrade.py', log); self.assertIn('FCB_UPGRADE_TOKEN=' + up['token'], log)
        up.update(stage='跑测试', progress='1/4', updated=time.time())
        Path(self.b.UPGRADE_FILE).write_text(json.dumps(up, ensure_ascii=False))
        self.b.upgrade_tick()
        rows = [(json.loads(x[1]), x[2]) for x in self.e.sent if x[0] == 'lark']
        dm = [x for x in rows if '--user-id' in x[0] and x[0][x[0].index('--user-id') + 1] == A.OWNER]
        self.assertTrue(any('本机命令行升级' in x[1] and '升级中：跑测试 1/4' in x[1] for x in dm), dm)
        up = self.upgrade_state(); up.update(status='done', **{'from': '1.0.0', 'to': '1.0.1'}, commit='abc123')
        Path(self.b.UPGRADE_FILE).write_text(json.dumps(up, ensure_ascii=False))
        self.b.upgrade_tick()
        rows = [(json.loads(x[1]), x[2]) for x in self.e.sent if x[0] == 'lark']
        dm = [x for x in rows if '--user-id' in x[0] and x[0][x[0].index('--user-id') + 1] == A.OWNER]
        self.assertTrue(dm, rows)
        self.assertIn('本机命令行升级', dm[-1][1]); self.assertIn('升级好了：从 1.0.0 升到 1.0.1', dm[-1][1])

    def test_client_that_exits_before_receipt_is_refused(self):
        """回归：自定义客户端连上、发完 upgrade 立刻退出并被收尸；即使证据全落空，也不能起升级单元。"""
        self.start_ident()
        launched, done = [], []
        orig_local = self.b.upgrade_local
        def local(pid, me, probe=None, conn=None):
            try: return orig_local(pid, me, probe=probe, conn=conn)
            finally: done.append(pid)
        client = (
            "import os, socket, sys\n"
            "c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
            "c.connect(sys.argv[1])\n"
            "c.sendall(b'{\"op\": \"upgrade\"}\\n')\n"
            "os._exit(0)\n"
        )
        with mock.patch.object(self.b, 'upgrade_local', side_effect=local), \
             mock.patch.object(self.b, 'upgrade_launch', side_effect=lambda ev, source: (launched.append((ev, source)) or (True, '开始升级'))):
            r = subprocess.run([sys.executable, '-c', client, self.t.SOCK], capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            wait_until(self, lambda: done, timeout=5, msg='身份套接字没有处理发完即退的客户端')
        self.assertEqual(launched, [])
        self.assertEqual(self.upgrade_state(), {})

    def test_client_that_closes_socket_but_stays_alive_is_refused(self):
        """进程还活着但提前关掉连接也不能办：它可以在 close 前多塞字节，不能靠偷看第一个字节把 EOF 盖住。"""
        self.start_ident()
        launched, done = [], []
        orig_local = self.b.upgrade_local
        def local(pid, me, probe=None, conn=None):
            try: return orig_local(pid, me, probe=probe, conn=conn)
            finally: done.append(pid)
        client = (
            "import json, socket, sys\n"
            "d = {'op': 'upgrade', 'pad': ''}\n"
            "base = json.dumps(d).encode()\n"
            "d['pad'] = 'x' * (65535 - len(base))\n"
            "line = (json.dumps(d) + '\\n').encode()\n"
            "assert len(line) == 65536\n"
            "c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
            "c.connect(sys.argv[1])\n"
            "c.sendall(line + b'Z')\n"
            "c.close()\n"
            "sys.stdin.read()\n"
        )
        with mock.patch.object(self.b, 'upgrade_local', side_effect=local), \
             mock.patch.object(self.b, 'upgrade_launch', side_effect=lambda ev, source: (launched.append((ev, source)) or (True, '开始升级'))):
            p = subprocess.Popen([sys.executable, '-c', client, self.t.SOCK], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                wait_until(self, lambda: done, timeout=5, msg='身份套接字没有处理提前关连接的客户端')
            finally:
                if p.stdin and not p.stdin.closed: p.stdin.close()
                p.wait(timeout=5)
                err = p.stderr.read() if p.stderr else ''
                for f in (p.stdout, p.stderr):
                    if f and not f.closed: f.close()
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual(launched, [])
        self.assertEqual(self.upgrade_state(), {})

    def test_connection_check_error_is_refused_with_reason(self):
        """连接核对本身出错也失败关闭，但回执必须带核对失败的原因，不能只剩一句认不出身份。"""
        left, right = socket.socketpair()
        try:
            left.close()
            out = self.b.upgrade_local(os.getpid(), None, conn=left)
        finally:
            right.close()
        err = out.get('err', '')
        self.assertIn('服务认不出这个命令行进程', err)
        self.assertIn('连接核对失败', err)
        self.assertIn('ValueError', err)
        self.assertEqual(self.upgrade_state(), {})

    def test_slow_unit_show_in_one_connection_does_not_block_next_connection(self):
        """回归：用户级 systemd 卡住时，任务单元的一条连接只占住它自己的线程；accept 不当场等 systemctl，后面的连接照常进线程。"""
        self.start_ident()
        unit = f'{self.t.SLUG}-task-1-7.service'
        path = '/user.slice/user-1000.slice/user@1000.service/' + unit
        cg = '0::' + path
        entered, release = threading.Event(), threading.Event()
        calls, lock = [], threading.Lock()

        def slow_show(name):
            with lock:
                calls.append(name)
                first = len(calls) == 1
            if first:
                entered.set()
                release.wait(5)
            return {}

        def ask(out):
            out.append(self.t.ask_bridge({'op': 'whoami'}, timeout=5))

        first, second = [], []
        with mock.patch.object(self.t, '_cgroup', return_value=cg), mock.patch.object(self.t, 'unit_show', side_effect=slow_show):
            t1 = threading.Thread(target=ask, args=(first,), daemon=True)
            t1.start()
            self.assertTrue(entered.wait(3), '第一条连接没有走到 unit_show')
            t2 = threading.Thread(target=ask, args=(second,), daemon=True)
            t2.start()
            try:
                t2.join(2.5)
                self.assertFalse(t2.is_alive(), '第一条连接等 systemctl 时，第二条连接没能进自己的线程办完')
                self.assertTrue(second and isinstance(second[0], dict), second)
            finally:
                release.set()
                t1.join(5)
                t2.join(5)
        self.assertTrue(first and isinstance(first[0], dict), first)
        self.assertGreaterEqual(len(calls), 2)

    def test_service_unit_fallback_uses_unit_name_service_is_running_under(self):
        """service_name 装完后改过：正在跑的服务单元名从服务进程自己的 cgroup 取，cgroup 兜底仍认得出。"""
        path = '/user.slice/user-1000.slice/user@1000.service/installed-name.service'
        cg = '0::' + path
        with mock.patch.object(self.t, 'SLUG', 'renamed-name'), mock.patch.object(self.t, '_cgroup', return_value=cg):
            self.assertIn('installed-name', self.b.upgrade_service_slugs())
            self.assertTrue(self.b.upgrade_cgroup_in_instance(cg))
            self.assertFalse(self.b.upgrade_cgroup_in_instance('0::/user.slice/user-1000.slice/user@1000.service/installed-name2.service'))
            out = self.b.upgrade_local(os.getpid(), None)
        self.assertIn('沙箱不能升级服务', out.get('err', '')); self.assertEqual(self.upgrade_state(), {})

    def test_chat_turn_leftover_process_in_instance_cgroup_is_refused(self):
        """复现 A：聊天一轮留下的后台进程即使已经 ungrant、box_of 认不出，cgroup 还在本实例服务单元里，照样拒。"""
        cg = '0::/user.slice/user-1000.slice/user@1000.service/' + self.t.SLUG + '.service'
        with mock.patch.object(self.t, '_cgroup', return_value=cg):
            out = self.b.upgrade_local(os.getpid(), None)
        self.assertIn('沙箱不能升级服务', out.get('err', '')); self.assertEqual(self.upgrade_state(), {})

    def test_task_unit_process_that_fails_mainpid_check_is_refused(self):
        """复现 B：进程在本实例任务单元的 cgroup 里，但 MainPID 不在祖先链上导致认不出是谁；认不出也拒。"""
        t = self.e.task(turn=7, invocation='inv-7')
        unit = f'{self.t.SLUG}-task-{t["id"]}-7.service'
        path = '/user.slice/user-1000.slice/user@1000.service/' + unit
        cg = '0::' + path
        shown = {'MainPID': '999999', 'InvocationID': 'inv-7', 'ControlGroup': path}
        with mock.patch.object(self.t, '_cgroup', return_value=cg), mock.patch.object(self.t, 'unit_show', return_value=shown):
            hit, sender = self.t.unit_sender(os.getpid())
            self.assertEqual((hit, sender), (True, None))
            out = self.b.upgrade_local(os.getpid(), sender)
        self.assertIn('沙箱不能升级服务', out.get('err', '')); self.assertEqual(self.upgrade_state(), {})

    def test_recognized_bot_session_is_refused_even_without_task_identity(self):
        out = self.b.upgrade_local(os.getpid(), {'type': 'ctrl', 'key': 'grp:oc_g'})
        self.assertIn('沙箱不能升级服务', out.get('err', '')); self.assertEqual(self.upgrade_state(), {})

    def test_second_upgrade_while_running_is_refused(self):
        self.start_ident()
        first = self.e.cli('upgrade')
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.e.cli('upgrade')
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('已经在升级了', second.stderr)

    def test_non_owner_unix_user_is_refused_before_service_request(self):
        with mock.patch('os.getuid', return_value=os.getuid() + 1):
            with self.assertRaises(SystemExit) as cm: self.t.upgrade_cli([])
        self.assertIn('只有实例属主 Unix 用户', str(cm.exception))
        self.assertEqual(self.upgrade_state(), {})

    def test_stray_scope_environment_outside_instance_state_does_not_block_host_upgrade(self):
        """回归：终端里继承来的 FCB_SCOPE 指向别处的文件或不存在，不算这个实例的成员/任务范围；属主终端照样能发起升级。"""
        self.start_ident()
        stray = self.e.base / 'not-in-instance-state' / 'scope.json'
        stray.parent.mkdir()
        stray.write_text('{}', encoding='utf-8')
        for value in (str(stray), str(self.e.base / 'missing-scope.json')):
            with self.subTest(scope=value):
                r = self.e.cli('upgrade', FCB_SCOPE=value)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('开始升级', r.stdout)
                up = self.upgrade_state()
                self.assertEqual(up.get('status'), 'queued')
                up['status'] = 'done'   # 同一个实例里验第二个写法：上一次已结束，不挡下一次
                Path(self.b.UPGRADE_FILE).write_text(json.dumps(up, ensure_ascii=False))

    def test_instance_scope_environment_is_still_refused(self):
        """真指到本实例 state 里的范围文件时仍按成员/任务环境拒：不能因为路径形状校验把这条边界放松。"""
        self.start_ident()
        scope = self.inst / 'state' / 'scope-probe' / 'scope.json'
        scope.parent.mkdir(parents=True)
        scope.write_text('{"tools": []}', encoding='utf-8')
        r = self.e.cli('upgrade', FCB_SCOPE=str(scope))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('沙箱不能升级服务', r.stderr)
        self.assertEqual(self.upgrade_state(), {})

    def test_upgrade_unit_cgroup_is_not_fallback_service_slug(self):
        """升级单元是临时单元，不能当成“服务正在跑的单元名”喂进实例判定；否则外层升级单元会把测试或别的实例误认进自己的 cgroup。"""
        cg = '0::/user.slice/user-1000.slice/user@1000.service/other-upgrade-123.service\n'
        with mock.patch.object(self.t, '_cgroup', return_value=cg):
            slugs = self.b.upgrade_service_slugs()
        self.assertNotIn('other-upgrade-123', slugs)

    def test_upgrade_unit_cgroup_is_not_a_task_unit_but_stays_instance_side(self):
        """升级单元不是成员/任务单元：unit_sender 不认它；它仍是本实例服务一侧的 cgroup，本机升级入口按失败关闭拒。"""
        cg = '0::/user.slice/user-1000.slice/user@1000.service/' + self.t.SLUG + '-upgrade-123.service\n'
        with mock.patch.object(self.t, '_cgroup', return_value=cg):
            hit, sender = self.t.unit_sender(os.getpid())
            self.assertEqual((hit, sender), (False, None))
            self.assertTrue(self.b.upgrade_cgroup_in_instance(cg))
            out = self.b.upgrade_local(os.getpid(), None)
        self.assertIn('沙箱不能升级服务', out.get('err', ''))
        self.assertEqual(self.upgrade_state(), {})

    def test_sandbox_is_refused_by_cli_hook_and_service_channel(self):
        with mock.patch.object(self.t, 'box_task', return_value={'id': 1, 'scope': {}}):
            with self.assertRaises(SystemExit) as cm: self.t.upgrade_cli([])
        self.assertIn('沙箱不能升级服务', str(cm.exception))
        r = self.e.bash('scope_guard.py', f'python3 {self.inst}/tasks.py upgrade')
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('沙箱不能升级服务', r.stderr)
        out = self.b.upgrade_local(os.getpid(), {'type': 'task'})
        self.assertIn('沙箱不能升级服务', out.get('err', ''))
        self.assertEqual(self.upgrade_state(), {})

    def test_upgrade_hook_matches_command_words_not_quoted_text(self):
        """护栏按词认升级命令：引号里整段提到它只是参数；命令替换、sh/bash -c、递归外壳照样拦。命令名认不出或切不开时，只有文字里同时有 tasks.py 结尾词和 upgrade 词才拦。"""
        allow = [
            'echo "python3 tasks.py upgrade"',
            'git commit -m "docs: 写明 python3 tasks.py upgrade"',
            "grep -n 'tasks.py upgrade' docs/*.md",
            'echo a#b; echo "python3 tasks.py upgrade"',
            'PY=python3; $PY -m pytest -q',
            '"$CC" -o a a.c',
            '$(which python3) foo.py',
            'echo $HOME',
            '"$EDITOR" notes.md',
            "python3 -c 'print(1)",
        ]
        block = [
            'python3 tasks.py upgrade',
            'echo a#b; python3 tasks.py upgrade',
            '# 只是注释\npython3 tasks.py upgrade',
            'echo ok # 只是注释\npython3 tasks.py upgrade',
            "bash -c 'python3 tasks.py upgrade'",
            "bash -lc 'python3 tasks.py upgrade'",
            "bash -o pipefail -lc 'python3 tasks.py upgrade'",
            'echo $(python3 tasks.py upgrade)',
            'sh -c "cd x && python3 tasks.py upgrade"',
            "nohup bash -c 'python3 tasks.py upgrade' &",
            "timeout 5 bash -c 'python3 tasks.py upgrade'",
            "time bash -c 'python3 tasks.py upgrade'",
            "env bash -c 'python3 tasks.py upgrade'",
            "env -i bash -c 'python3 tasks.py upgrade'",
            "sudo bash -c 'python3 tasks.py upgrade'",
            "sudo -u ubuntu bash -c 'python3 tasks.py upgrade'",
            "xargs bash -c 'python3 tasks.py upgrade'",
            "ls | xargs bash -c 'python3 tasks.py upgrade'",
            "nohup sh -c 'python3 tasks.py upgrade' &",
            "timeout 10 sh -c 'cd x && python3 tasks.py upgrade'",
            "eval bash -c 'python3 tasks.py upgrade'",
            'nohup eval python3 tasks.py upgrade &',
            'env eval python3 tasks.py upgrade',
            'nohup nohup python3 tasks.py upgrade &',
            'setsid python3 tasks.py upgrade',
            'nice -n 5 python3 tasks.py upgrade',
            'ionice -c 2 -n 4 python3 tasks.py upgrade',
            'stdbuf -oL python3 tasks.py upgrade',
            'chrt -f 10 python3 tasks.py upgrade',
            'chrt -d -T 100 -P 200 -D 300 10 python3 tasks.py upgrade',
            'taskset -c 0 python3 tasks.py upgrade',
            "env -S 'python3 tasks.py upgrade'",
            'env - python3 tasks.py upgrade',
            'env FOO=bar python3 tasks.py upgrade',
            "xargs -i bash -c 'python3 tasks.py upgrade'",
            'systemd-run -u x python3 tasks.py upgrade',
            'exec python3 tasks.py upgrade',
            'command python3 tasks.py upgrade',
            'builtin eval python3 tasks.py upgrade',
            r'find . -maxdepth 0 -exec python3 tasks.py upgrade \;',
            r'find . -maxdepth 0 -execdir python3 tasks.py upgrade \;',
            'ssh localhost python3 tasks.py upgrade',
            'systemd-run --user python3 tasks.py upgrade',
            'systemd-run --scope python3 tasks.py upgrade',
            'PYTHON=python3; $PYTHON tasks.py upgrade',
            '$(which python3) tasks.py upgrade',
            '"$PY" /x/tasks.py upgrade',
            "$SH <<'EOF'\nrun tasks.py upgrade\nEOF",
            "python3 tasks.py upgrade '",
            'echo `echo \\`python3 tasks.py upgrade\\``',
        ]
        for cmd in allow:
            with self.subTest(cmd=cmd, want='allow'):
                r = self.e.bash('scope_guard.py', cmd)
                self.assertEqual(r.returncode, 0, r.stderr)
        for cmd in block:
            with self.subTest(cmd=cmd, want='block'):
                r = self.e.bash('scope_guard.py', cmd)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn('沙箱不能升级服务', r.stderr)
        r = self.e.bash('scope_guard.py', 'PYTHON=python3; $PYTHON tasks.py upgrade')
        self.assertIn('命令名由变量', r.stderr)


class UpgradeRetryTest(Base):
    """升级跑测试：第一遍红的文件单独重跑；重跑绿就继续，两遍都红才失败。"""

    def make_case(self, body, ci=None, omit_smoke=(), hook=None):
        base = self.e.base / 'upgrade-case'; src, origin = base / 'src', base / 'origin.git'
        A.git_repo(src, origin)
        g = lambda *a, cwd=src: subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
        old = g('rev-parse', 'HEAD')
        marker = base / 'runs.txt'
        up = load_up(self.inst)
        def w(path, text):
            p = src / path; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
        w('VERSION', '1.1.0\n'); w('UPGRADE.json', '{}\n'); w('app/deps.json', '[]\n')
        for smoke in up.SMOKE_TESTS:
            if smoke not in omit_smoke: w('tests/' + smoke, 'import unittest\nclass T(unittest.TestCase):\n    def test_x(self): pass\n')
        w('scripts/scaffold.py',
          'import os, sys\nsrc = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n'
          'open(os.path.join(sys.argv[1], "gen.txt"), "w").write(open(os.path.join(src, "VERSION")).read())\n')
        w('tests/test_flaky.py', 'import unittest\nfrom pathlib import Path\n'
          f'm = Path({str(marker)!r})\nn = int(m.read_text() or "0") + 1 if m.exists() else 1\nm.write_text(str(n))\n'
          'class T(unittest.TestCase):\n    def test_x(self):\n' + body + '\n')
        g('add', '-A'); g('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'target'); g('push', '-q', 'origin', 'main')
        restarts = []
        if ci is not None: up.ci_state = lambda *a: dict(ci)
        up.restart = lambda slug: restarts.append(slug)
        up.healthy = lambda *a, **k: True
        up.task_units = lambda slug: []
        meta = json.loads((self.inst / 'yonty-bot.json').read_text())
        meta.update(source=str(src), version='1.0.0', commit=old, service='svc', flags=[])
        (self.inst / 'yonty-bot.json').write_text(json.dumps(meta))
        f = Path(self.b.UPGRADE_FILE); f.parent.mkdir(exist_ok=True)
        origin = {'channel': 'feishu', 'chat_id': 'oc_u', 'message_id': 'om_up'}
        f.write_text(json.dumps({'status': 'queued', 'token': 'tk', 'announced': True, 'origin': origin}))
        if hook: hook(up)
        os.environ['FCB_UPGRADE_TOKEN'] = 'tk'
        try: up.main()
        finally: os.environ.pop('FCB_UPGRADE_TOKEN')
        return json.loads(f.read_text()), marker, restarts

    def test_first_red_second_green_continues_and_names_the_file(self):
        s, marker, restarts = self.make_case('        if n == 1: self.fail("FIRST")')
        self.assertEqual((s['status'], s.get('flaky_tests')), ('done', ['test_flaky.py']), s)
        self.assertEqual(marker.read_text(), '2'); self.assertEqual(restarts, ['svc'])
        self.b.upgrade_tick()
        said = [x[2] for x in self.e.sent if x[0] == 'reply' and x[1] == 'om_up']
        self.assertTrue(any('test_flaky.py' in x and '单独重跑通过' in x for x in said), said)

    def test_twice_red_fails_with_both_tails(self):
        s, marker, restarts = self.make_case('        self.fail("FIRST" if n == 1 else "SECOND")')
        self.assertEqual(s['status'], 'failed', s)
        self.assertIn('test_flaky.py', s['detail']); self.assertIn('第一遍输出尾部', s['detail']); self.assertIn('第二遍输出尾部', s['detail'])
        self.assertIn('AssertionError: FIRST', s['detail']); self.assertIn('AssertionError: SECOND', s['detail'])
        self.assertEqual(marker.read_text(), '2'); self.assertEqual(restarts, [])

    def test_ci_green_runs_only_smoke(self):
        s, marker, restarts = self.make_case('        pass', ci={'state': 'green', 'detail': '1 check runs', 'source': 'ci'})
        self.assertEqual((s['status'], s['test_mode'], s['ci_state']), ('done', 'smoke', 'green'), s)
        self.assertEqual(set(s['test_files']), set(load_up(self.inst).SMOKE_TESTS)); self.assertNotIn('test_flaky.py', s['test_files'])
        self.assertFalse(marker.exists(), 'CI 全绿时不再跑本机全量里的 test_flaky.py')
        self.assertEqual(restarts, ['svc'])

    def test_ci_red_refuses_upgrade(self):
        s, marker, restarts = self.make_case('        pass', ci={'state': 'red', 'detail': 'check-run ci failure', 'source': 'ci'})
        self.assertEqual((s['status'], s['ci_state']), ('failed', 'red'), s)
        self.assertIn('CI 没有全绿', s['detail']); self.assertIn('check-run ci failure', s['detail'])
        self.assertFalse(marker.exists()); self.assertEqual(restarts, [])

    def test_ci_green_but_smoke_file_missing_falls_back_to_full_local_tests(self):
        seen = {}
        def hook(up):
            orig = up.run_tests
            def wrap(src, files=None, progress=None):
                seen['initial'] = up.load(up.F, {}).get('progress')
                def pg(done, total):
                    progress(done, total)
                    seen.setdefault('callbacks', []).append(up.load(up.F, {}).get('progress'))
                return orig(src, files, progress=pg)
            up.run_tests = wrap
        s, marker, restarts = self.make_case('        pass', ci={'state': 'green', 'detail': 'ci-ok success', 'source': 'ci'}, omit_smoke=('test_deps.py',), hook=hook)
        self.assertEqual((s['status'], s['test_mode'], s['ci_state']), ('done', 'full', 'green'), s)
        self.assertEqual(s.get('smoke_missing'), ['test_deps.py'])
        self.assertIn('test_flaky.py', s['test_files']); self.assertEqual(marker.read_text(), '1'); self.assertEqual(restarts, ['svc'])
        self.assertIn('冒烟名单缺 test_deps.py', seen.get('initial') or '', seen)
        self.assertTrue(any('退回本机全量' in x and '/' in x for x in seen.get('callbacks') or []), seen)

    def test_ci_unknown_falls_back_to_full_local_tests(self):
        s, marker, restarts = self.make_case('        pass', ci={'state': 'unknown', 'detail': 'offline', 'source': 'none'})
        self.assertEqual((s['status'], s['test_mode'], s['ci_state']), ('done', 'full', 'unknown'), s)
        self.assertIn('test_flaky.py', s['test_files']); self.assertEqual(marker.read_text(), '1'); self.assertEqual(restarts, ['svc'])

    def test_ci_check_name_comes_from_instance_config(self):
        """升级单元把 updates.ci_check 传给平台适配器；没写时平台用默认 ci-ok。"""
        up = load_up(self.inst)
        cfg = json.loads((self.inst / 'config.json').read_text())
        cfg.setdefault('updates', {})['ci_check'] = 'main-green'
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False))
        seen = {}
        class P:
            def commit_ci(self, ref, sha, version='', fetch=None, required_check='ci-ok'):
                seen['required_check'] = required_check
                return {'state': 'unknown', 'detail': 'test', 'source': 'none'}
        class Registry:
            def network_ref(self, src): return type('Ref', (), {'platform': 'fake'})()
            def get(self, name): return P()
        up._platforms = lambda: Registry()
        got = up.ci_state(str(self.e.base), 'a' * 40, '1.2.0')
        self.assertEqual(got['state'], 'unknown'); self.assertEqual(seen.get('required_check'), 'main-green')

    def test_run_tests_reports_progress_per_file(self):
        up = load_up(self.inst); base = self.e.base / 'progress-case'; (base / 'tests').mkdir(parents=True)
        for name in ('test_a.py', 'test_b.py'): (base / 'tests' / name).write_text('import unittest\nclass T(unittest.TestCase):\n    def test_x(self): pass\n')
        seen = []
        r = up.run_tests(str(base), progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(r.returncode, 0); self.assertEqual(seen, [(1, 2), (2, 2)])


class ResumeTest(Base):
    def test_message_survives_restart(self):
        ev = self.e.ev('帮我看看')
        self.b.pend_put('p2p:oc_p', ev); self.b.pend_mark('p2p:oc_p', ev)
        self.e.start(); b = self.e.b
        b.pend_resume(); self.e.drain()
        self.assertEqual(len(self.e.streams), 1); self.assertIn('服务刚重启', self.e.streams[0]['prompt']); self.assertIn('帮我看看', self.e.streams[0]['prompt'])
        self.assertEqual(b.load(b.PEND_FILE, None), {})

    def test_not_started_has_no_note_and_twice_gives_up(self):
        ev = self.e.ev('一'); self.b.pend_put('p2p:oc_p', ev)
        ev2 = self.e.ev('二'); self.b.pend_put('p2p:oc_p', ev2)
        for _ in range(2): self.b.pend_mark('p2p:oc_p', ev2)
        self.e.start(); self.e.b.pend_resume(); self.e.drain()
        self.assertEqual(len(self.e.streams), 1); self.assertNotIn('服务刚重启', self.e.streams[0]['prompt'])
        self.assertTrue([s for s in self.e.sent if '重新发一下' in s[2]])

    def test_normal_turn_leaves_nothing(self):
        self.b.dispatch(self.e.ev('你好')); self.e.drain()
        wait_until(self, lambda: self.b.load(self.b.PEND_FILE, None) == {})
        self.assertEqual(self.b.load(self.b.PEND_FILE, None), {})


class TextTest(Base):
    def cmd(self, s, **kw):
        ev = self.e.ev(s, **kw); r = self.b.service_command(ev)
        return r if r is not None else self.b.task_command(ev)

    def test_status_first_line_and_no_logs(self):
        t = self.e.task(status='waiting', title='改 登录页'); (self.inst / 'logs' / 'bridge.log').write_text(time.strftime('%Y-%m-%d %H:%M:%S') + ',1 ERROR SECRET-TRACE\n')
        out = self.cmd('/status')
        self.assertTrue(out.startswith('要你处理 1 件')); self.assertIn(self.t.ref(t), out); self.assertNotIn('SECRET-TRACE', out); self.assertIn('报错 1 条', out)
        self.assertIn('SECRET-TRACE', self.cmd('/status log'))
        self.assertIn('私聊', self.cmd('/status', chat='oc_g', chat_type='group'))

    def test_tasks_short(self):
        a = self.e.task(title='很长' * 40); self.e.task(status='waiting', title='等我'); self.e.task(status='done', title='旧的', num=9)
        out = self.cmd('/tasks').splitlines()
        self.assertTrue(out[0].startswith('在干 1 个，等人处理 1 个')); self.assertLess(max(map(len, out)), 60)
        self.assertEqual(sum('最近结束' in l for l in out), 1)
        self.assertNotIn(a['repo'], '\n'.join(out))

    def test_task_default_hides_internals(self):
        t = self.e.task(verify='make SECRET-VERIFY', title='x'); r = self.t.ref(t)
        out = self.cmd(f'/task {r}')
        for w in ('SECRET-VERIFY', t['worktree'], 'claude --resume'): self.assertNotIn(w, out)
        self.assertIn('SECRET-VERIFY', self.cmd(f'/task info {r}'))
        self.assertNotIn('SECRET-VERIFY', self.cmd('/tasks'))

    def test_info_keeps_access_rules(self):
        t = self.e.task(); out = self.cmd(f'/task info {self.t.ref(t)}', sender=A.MATE, chat='oc_g', chat_type='group')
        self.assertNotIn(t['repo'], out or '')

    def test_help_grouped(self):
        out = self.cmd('/help'); self.assertIn('看进度', out); self.assertLess(max(map(len, out.splitlines())), 48)
        self.assertNotIn('/upgrade', self.cmd('/help', sender=A.MATE, chat='oc_g', chat_type='group'))

    def test_done_notice_short(self):
        t = self.e.task(); s = self.b.task_event_text(t, {'kind': 'done', 'text': '做完了'})
        self.assertNotIn('claude --resume', s); self.assertTrue(s.splitlines()[0].endswith('完成：x'))


if __name__ == '__main__': unittest.main()
