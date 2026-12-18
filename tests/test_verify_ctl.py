"""verify-yonty-bot 的 ctl：start 暴露放假 claude 的目录；doctor 按 PATH 实际解析六个假命令；--agents real 的参数解析、配置写入和收尾逻辑；
real 模式解析不到真 claude 时 start 直接报错并把这个实例收掉（没装 Claude Code 的机器、没放回登录态的沙箱）；
ctl member 被产品层拒了时回执 ok 是 false（产品层不带 error 键的 ok=false 不被 HTTP 包装盖成 true）。
ctl hook-add 走主人私聊建监听的路径、hook-send 打真 HTTP（签对触发、签错被拒）；ctl task-cmd 以任务身份跑 tasks.py
（真身份套接字，停后套接字和进程不残留）；stop 在服务被强杀（kill -9）后按目录收干净、被 kill -STOP 卡住时
先 TERM 等 5 秒再 KILL、pid 被别的进程占了不误杀、再 stop 一次回人话；服务卡住时 task-cmd 在时限加 30 秒内回人话；
容器矩阵的包安装重试（假 apt-get：首次失败再来成功、三次失败照旧失败）。

Input:  .agents/skills/verify-yonty-bot/ctl 起的一次性临时实例；实例自己的假 claude
Output: unittest 结果
Pos:    tests/ 下按功能放的验证 skill 测试，不连真服务。--agents real 的用例只起实例、不收发消息，不调用真智能体：
        真模型一个回合都不跑（没有 say，就没有会话）；收尾逻辑用 sleep 假进程按 pid 验，不按名字杀。
        real 模式起得来的那条要 PATH 上有 claude（CI 放一个不连网的桩），没有就跳过；「解析不到就报错」的失败路径反过来，只在真没有 claude 的机器上跑。
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT  # noqa: E402

CTL = ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'ctl'
DOC = ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'features' / 'slash-commands.md'


def load_ctl():
    spec = importlib.util.spec_from_file_location('verify_ctl_mod', str(CTL), loader=importlib.machinery.SourceFileLoader('verify_ctl_mod', str(CTL)))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def proc_stat(pid):
    try:
        with open(f'/proc/{pid}/stat') as f:
            return f.read().rsplit(')', 1)[1].split()
    except (OSError, IndexError):
        return []


class VerifyCtlTest(unittest.TestCase):
    def ping(self, run):
        meta = json.loads((Path(run) / 'server.json').read_text(encoding='utf-8'))
        ready = json.loads((Path(run) / 'ready.json').read_text(encoding='utf-8'))
        body = json.dumps({'cmd': 'ping', 'args': {}}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{ready['port']}/cmd", data=body,
                                     headers={'Content-Type': 'application/json', 'X-Yonty-Token': meta['token']})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())

    def test_fake_commands_are_resolved_by_path_and_claude_dir_is_exposed(self):
        """六个假命令都必须能执行且真实路径在临时实例下；claude 去执行位后 doctor 红。文档用 fake_claude_dir。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run = start['run']
        try:
            self.assertTrue(start.get('fake_claude_dir'), 'start 输出要直接给假 claude 所在目录')
            d = self.ping(run)
            names = ('claude', 'lark-cli', 'wecom-cli', 'systemd-run', 'systemctl', 'journalctl')
            self.assertEqual({n: True for n in names}, {n: d['fake_commands'].get(n) for n in names})
            base = os.path.realpath(d['home'] + '/..') + os.sep
            for n in names:
                real = os.path.realpath(d['fake_command_paths'][n])
                self.assertTrue(real.startswith(base), (n, real, base))
            claude = Path(start['fake_claude_dir']) / 'claude'
            claude.chmod(0o644)
            d = self.ping(run)
            self.assertFalse(d['fake_commands']['claude'], 'shutil.which 认执行位，去掉后 claude 不能再算可用')
            self.assertTrue(all(d['fake_commands'][n] for n in names if n != 'claude'))
            r = subprocess.run([str(CTL), 'doctor', '--run', run], capture_output=True, text=True, timeout=30)
            self.assertEqual(1, r.returncode, '假 claude 不可执行时 doctor 要红：' + r.stdout)
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=30)
        doc = DOC.read_text(encoding='utf-8')
        self.assertIn("json.load(sys.stdin)['fake_claude_dir']", doc)
        self.assertIn('chmod a-x "$CLAUDE_DIR/claude"', doc)

    @unittest.skipUnless(shutil.which('claude'), 'PATH 上没有 claude：real 模式起不来，失败路径见 test_real_mode_without_claude_fails_start_and_cleans_up')
    def test_real_mode_writes_config_resolves_real_claude_and_cleans_up(self):
        """--agents real：不收发消息（不调用真智能体）。ping/start/stop 回执写明角色用了真智能体；config 落 disable_mcp 和
        tasks.default_agent=claude；假 claude 被删、真 claude 解析到实例外、lark-cli 仍是假的；script/lead 报错；stop 带 real_cleanup。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-real', '--agents', 'real'],
                           capture_output=True, text=True, timeout=90)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run = start['run']
        try:
            ag = start['agents']
            self.assertEqual('real', ag['mode'])
            self.assertEqual({'controller': 'real', 'lead': 'real', 'member': 'real'}, ag['roles'])
            inst = Path(start['instance'])
            cfg = json.loads((inst / 'config.json').read_text(encoding='utf-8'))
            self.assertTrue(cfg.get('disable_mcp'), 'real 模式默认关 MCP（真 CLI 会读用户级 MCP 配置，验证实例不连真服务）')
            self.assertEqual('claude', cfg['tasks'].get('default_agent'))
            d = self.ping(run)
            base = os.path.realpath(d['home'] + '/..') + os.sep
            claude = (d['agents'].get('resolved') or {}).get('claude') or ''
            self.assertTrue(claude, 'real 模式要在 PATH 上找到真 claude')
            self.assertFalse(os.path.realpath(claude).startswith(base), '真 claude 不许是实例里的假程序')
            self.assertTrue(d['fake_commands']['lark-cli'], 'IM 仍是假的：lark-cli 还是实例里的假程序')
            self.assertFalse(d['fake_commands']['claude'], '实例里的假 claude 要删掉')
            body = json.dumps({'cmd': 'script', 'args': {'text': 'x'}}).encode()
            meta = json.loads((Path(run) / 'server.json').read_text(encoding='utf-8'))
            ready = json.loads((Path(run) / 'ready.json').read_text(encoding='utf-8'))
            req = urllib.request.Request(f"http://127.0.0.1:{ready['port']}/cmd", data=body,
                                         headers={'Content-Type': 'application/json', 'X-Yonty-Token': meta['token']})
            with urllib.request.urlopen(req, timeout=10) as resp:
                out = json.loads(resp.read().decode())
            self.assertFalse(out.get('ok'), 'real 模式 script 要报错（真模型排不了回复）')
        finally:
            r = subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        stop = json.loads(r.stdout)
        self.assertEqual('real', (stop.get('agents') or {}).get('mode'), 'stop 回执要写明哪些角色用了真智能体')
        self.assertIn('real_cleanup', stop)
        self.assertEqual([], stop['real_cleanup']['cleanup']['left'], '没有真智能体子进程残留')
        self.assertTrue(stop['real_cleanup']['cleanup']['keepalive_closed'])

    def test_real_start_problem_mirrors_doctor_rule(self):
        """start 失败的判断和 doctor 的「主控用真智能体」同一条：真 claude 解析得到、且不在实例目录里才算能用。
        解析结果是空的报原因并列出缺哪几家；解析到实例里的假程序也报。"""
        ctl = load_ctl()
        base = '/tmp/yonty-verify-x'
        self.assertIn('claude', ctl.real_start_problem({'mode': 'real', 'resolved': {}}, base))
        self.assertEqual('claude、agy、devin、pi、zcode',
                         ctl.real_start_problem({'mode': 'real', 'resolved': {}}, base).split('没解析到的：')[1])
        self.assertIn('实例里的程序', ctl.real_start_problem({'resolved': {'claude': base + '/home/.local/bin/claude'}}, base),
                      '解析到的 claude 在实例目录下：那是夹具的假程序')
        self.assertEqual('', ctl.real_start_problem({'resolved': {'claude': '/usr/local/bin/claude'}}, base))
        self.assertEqual('', ctl.real_start_problem({'resolved': {'claude': '/usr/local/bin/claude', 'pi': None}}, base),
                         '成员级的别家没装不碍事：主控只认 claude')

    def test_real_mode_without_claude_fails_start_and_cleans_up(self):
        """PATH 上解析不到真 claude：start --agents real 回非 0、ok 是 false、写明缺哪几家，并且实例收干净
        （进程退出、实例目录和运行目录都删掉）——不留一个主控起不来的实例给下一句 say 报看不懂的失败。不调用真智能体。"""
        # 不跳过：临时 HOME + 只带 python3/git 的 PATH，造出一台确定的“没装智能体”的机器。
        # 开发机上 claude、devin、zcode 可能装在 ~/.local（或别的用户目录）并经 PATH 或默认安装位置解析到，不能靠本机装没装。
        with tempfile.TemporaryDirectory() as td:
            home, bindir = Path(td) / 'home', Path(td) / 'bin'
            home.mkdir(); bindir.mkdir()
            for name in ('python3', 'git'):
                src = shutil.which(name)
                self.assertTrue(src, f'隔离 PATH 需要系统里有 {name}')
                os.symlink(os.path.realpath(src), bindir / name)
            env = dict(os.environ, HOME=str(home), PATH=str(bindir))
            r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-noclaude', '--agents', 'real'],
                               capture_output=True, text=True, timeout=90, env=env)
        self.assertEqual(1, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        self.assertFalse(start.get('ok'))
        self.assertIn('claude', start.get('error', ''))
        self.assertEqual({}, start.get('resolved'), '解析不到任何一家时 resolved 是空的')
        run = start.get('run')
        self.assertTrue(run, '失败回执也要给运行目录，方便核对收尾')
        stop = start.get('stop') or {}
        self.assertTrue(stop.get('pid_exited'), stop)
        self.assertTrue(stop.get('instance_dir_deleted'), stop)
        self.assertTrue(stop.get('run_dir_deleted'), stop)
        self.assertTrue(stop.get('ok'), stop)
        self.assertFalse(os.path.exists(run), '失败后运行目录要删掉')

    def test_cleanup_real_agents_kills_by_pid_and_skips_reused_or_unowned(self):
        """收尾逻辑：GRANTS 里 pid+启动时间对得上的杀，对不上（复用）的跳过；任务兜底只认本进程直系子进程。全程按 pid，不按名字。"""
        ctl = load_ctl()
        victim = subprocess.Popen(['sleep', '60'])
        reused = subprocess.Popen(['sleep', '60'])
        self.addCleanup(lambda: victim.poll() is None and victim.kill())
        self.addCleanup(lambda: reused.poll() is None and reused.kill())
        st = proc_stat(victim.pid)
        self.assertTrue(st, 'victim 要在')
        victim_start = st[19]
        kills = []

        def fake_kill(pid, term_first=False):
            kills.append((pid, term_first))
            if pid == victim.pid:
                victim.kill()

        class B:
            GRANTS_LOCK = threading.Lock()
            GRANTS = {victim.pid: (victim_start, {'task': 1}), reused.pid: ('1', {'task': 2})}
            @staticmethod
            def keep_close_all(): pass
            kill_tree = staticmethod(fake_kill)

        class T:
            @staticmethod
            def _stat(pid): return proc_stat(pid)
            @staticmethod
            def all_tasks(): return [{'id': 9, 'pid': os.getppid(), 'status': 'running'}]

        class E:
            b = B()
            t = T()

        rep = ctl.cleanup_real_agents(E(), kill=fake_kill, wait_s=2)
        self.assertIn(victim.pid, [x['pid'] for x in rep['killed']])
        self.assertEqual((victim.pid, True), kills[0], 'term_first=True 先给根进程留收尾机会')
        self.assertIn(reused.pid, rep['skipped_pid_reused'], '启动时间对不上按 pid 复用跳过，不杀')
        self.assertIn(os.getppid(), rep['skipped_not_owned'], '任务记录里不是自己子进程的 pid 不碰')
        victim.wait(timeout=5)
        self.assertNotEqual(0, victim.poll() if victim.poll() is not None else 1, 'victim 要被收掉')
        self.assertIsNone(reused.poll(), 'reused 不许被杀')
        self.assertTrue(rep['keepalive_closed'])

    def test_restart_same_instance_new_pid_and_final_cleanup(self):
        """restart：同一运行目录、同一实例路径，旧 pid 退出、新 pid 应答；最后 stop 把实例和运行目录都收掉。假智能体，不调真模型。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-restart'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run, old_pid, instance = start['run'], start['pid'], start['instance']
        rr = subprocess.run([str(CTL), 'restart', '--run', run], capture_output=True, text=True, timeout=90)
        self.assertEqual(0, rr.returncode, rr.stderr + rr.stdout)
        restart = json.loads(rr.stdout)
        try:
            self.assertEqual(old_pid, restart['old_pid'])
            self.assertNotEqual(old_pid, restart['new_pid'])
            self.assertTrue(restart['pid_exited'])
            self.assertEqual(instance, restart['instance'])
            self.assertTrue(restart['same_instance'])
            self.assertEqual(run, restart['run'])
            meta = json.loads((Path(run) / 'server.json').read_text(encoding='utf-8'))
            self.assertEqual(restart['new_pid'], meta['pid'])
        finally:
            sr = subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, sr.returncode, sr.stderr + sr.stdout)
        stop = json.loads(sr.stdout)
        self.assertEqual(restart['new_pid'], stop['pid'])
        self.assertTrue(stop['pid_exited'])
        self.assertTrue(stop['instance_dir_deleted'])
        self.assertTrue(stop['run_dir_deleted'])
        self.assertFalse(os.path.exists(instance), '实例目录要随最后一次 stop 删除')
        self.assertFalse(os.path.exists(run), '运行目录要随最后一次 stop 删除')

    def test_member_refusal_keeps_product_ok_false(self):
        """ctl member 被产品层当场拒（名字已被在岗成员占着）：回执 ok 是 false、退出码非 0。产品层这条拒法只回 ok=false 加 msg、
        没有 error 键，HTTP 包装不许把它盖成外层 ok=true——证据里要能看出建成员其实被拒了。假智能体，不调真模型。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-member'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        run = json.loads(r.stdout)['run']
        try:
            r = subprocess.run([str(CTL), 'member', '--run', run, '--name', '负责人'], capture_output=True, text=True, timeout=60)
            self.assertEqual(1, r.returncode, '产品层拒了，退出码要非 0：' + r.stdout)
            out = json.loads(r.stdout)
            self.assertFalse(out.get('ok'), '产品层的 ok=false 不能被 HTTP 包装盖成 true：' + r.stdout)
            self.assertNotIn('error', out, '这条拒法没有 error 键：带 error 的那条路本来就红，要钉的是不带 error 的这条')
            self.assertIn('负责人', out.get('msg', ''), '回执要带上是谁占着名字')
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)

    def test_real_mode_help_documents_agents_and_timeout(self):
        """参数解析：start 有 --agents fake/real，say 有 --timeout，wait/restart 子命令在。"""
        for args, needles in ((['start', '--help'], ['--agents', '{fake,real}']),
                              (['say', '--help'], ['--timeout']),
                              (['wait', '--help'], ['--timeout', '--interval']),
                              (['ambient', '--help'], ['--run', '--timeout']),
                              (['restart', '--help'], ['--run', '--timeout'])):
            r = subprocess.run([str(CTL), *args], capture_output=True, text=True, timeout=15)
            self.assertEqual(0, r.returncode, r.stderr)
            for n in needles:
                self.assertIn(n, r.stdout, f'{args} 要有 {n}')

    def test_do_list_lists_feature_scenarios(self):
        """ctl --do=list 不启实例也能列出功能地图里可走的场景：文件名、标题和 ctl 操作数。"""
        r = subprocess.run([str(CTL), '--do=list'], capture_output=True, text=True, timeout=30)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        data = json.loads(r.stdout)
        self.assertTrue(data['ok'])
        rows = {x['file']: x for x in data['scenarios']}
        for name in ('slash-commands.md', 'webhook.md', 'event-recording.md'):
            self.assertIn(name, rows)
            self.assertGreater(rows[name]['ctl_commands'], 0, name)
            self.assertTrue((ROOT / '.agents' / 'skills' / 'verify-yonty-bot' / 'features' / name).exists())


    def test_start_prime_flag_config_off_state_and_bridge_started_log(self):
        """ctl start 默认关 prime 并在 config_off.prime_off 标出，--prime 按真实例缺省打开；起好后 logs/bridge.log 有真实启动行，
        tasks.py diag --errors 认得出 1 次启动。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-prime'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run, inst = start['run'], start['instance']
        try:
            d = self.ping(run)
            self.assertTrue(d['config_off'].get('prime_off'), '默认 ctl 关 prime，config_off 要显式标岀')
            st = json.loads(subprocess.run([str(CTL), 'state', '--run', run], capture_output=True, text=True, timeout=30).stdout)
            self.assertTrue(st.get('config_off', {}).get('prime_off'), 'state 也要带 config_off.prime_off')
            log = Path(inst) / 'logs' / 'bridge.log'
            self.assertTrue(log.is_file() and 'bridge started:' in log.read_text(encoding='utf-8'))
            diag = subprocess.run([sys.executable, str(Path(inst) / 'tasks.py'), 'diag', '--errors'], capture_output=True, text=True, timeout=30)
            self.assertEqual(0, diag.returncode, diag.stderr + diag.stdout)
            self.assertIn('1 次启动', diag.stdout)
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-prime-on', '--prime'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        try:
            self.assertTrue(start.get('prime'))
            d = self.ping(start['run'])
            self.assertFalse(d['config_off'].get('prime_off'), '--prime 时 prime 是开的')
        finally:
            subprocess.run([str(CTL), 'stop', '--run', start['run']], capture_output=True, text=True, timeout=60)

    def test_tick_runs_upgrade_tick_and_delivers_receipt(self):
        """ctl tick 补调 upgrade_tick：实例 state/upgrade.json 写好了终态，tick 就把升级回执投给主人。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-uptick'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run, inst = start['run'], start['instance']
        try:
            up = {'status': 'done', 'origin': {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p',
                                                'message_id': 'om_up', 'key': 'p2p:oc_p'},
                  'requested': time.time(), 'updated': time.time(), 'agents_probed': True,
                  'from': '6.0.0', 'to': '6.1.0', 'to_commit': 'aaaaaaa', 'new': 'aaaaaaa'}
            (Path(inst) / 'state' / 'upgrade.json').write_text(json.dumps(up), encoding='utf-8')
            t = subprocess.run([str(CTL), 'tick', '--run', run], capture_output=True, text=True, timeout=30)
            self.assertEqual(0, t.returncode, t.stderr + t.stdout)
            text = '\n'.join(str(m.get('text') or '') for m in json.loads(t.stdout).get('messages') or [])
            self.assertIn('升级好了：从 6.0.0 升到 6.1.0', text)
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)

    def test_group_say_keeps_group_origin_on_tasks(self):
        """群聊 ctl say --chat <群ID> --chat-type group 走成员直达派活后，任务的 origin 仍是 group + 对应 chat_id。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-group'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run, inst, repo = start['run'], start['instance'], start['repo']
        try:
            lead = f'[派活]\n仓库: {repo}\n标题: 写一页文档\n角色: 开发\n验证: true\n任务书:\n写一页文档。\n[/派活]'
            self.assertEqual(0, subprocess.run([str(CTL), 'lead', '--run', run, '--text', lead], capture_output=True, text=True, timeout=30).returncode)
            g = subprocess.run([str(CTL), 'say', '--run', run, '--chat', 'oc_group_x', '--chat-type', 'group', '负责人：做件事'],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(0, g.returncode, g.stderr + g.stdout)
            tasks = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((Path(inst) / 'state' / 'tasks').glob('*/task.json'))]
            made = [x for x in tasks if x.get('title') == '写一页文档']
            self.assertEqual(1, len(made), tasks)
            self.assertEqual(('group', 'oc_group_x'), (made[0]['origin']['chat_type'], made[0]['origin']['chat_id']))
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)

    def test_group_origin_kept_through_controller_handoff_and_lead_dispatch(self):
        """群聊经主控 [转交] 建的需求根/负责人轮，以及负责人 [派活] 派出的任务，origin 都保持 group + 群 chat_id，不变成 p2p:oc_p/om_wake。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-group-handoff'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run, inst, repo = start['run'], start['instance'], start['repo']
        try:
            self.assertEqual(0, subprocess.run([str(CTL), 'script', '--run', run, '--text', '[转交] proj 做'],
                                               capture_output=True, text=True, timeout=30).returncode)
            lead = f'[派活]\n仓库: {repo}\n标题: 群聊转交后的活\n角色: 开发\n验证: true\n任务书:\n做一件事。\n[/派活]'
            self.assertEqual(0, subprocess.run([str(CTL), 'lead', '--run', run, '--text', lead],
                                               capture_output=True, text=True, timeout=30).returncode)
            g = subprocess.run([str(CTL), 'say', '--run', run, '--chat', 'oc_group_handoff', '--chat-type', 'group', '开工'],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(0, g.returncode, g.stderr + g.stdout)
            tasks = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((Path(inst) / 'state' / 'tasks').glob('*/task.json'))]
            self.assertTrue(tasks, '群聊转交后应建出任务')
            made = [x for x in tasks if x.get('title') == '群聊转交后的活']
            self.assertEqual(1, len(made), tasks)
            for x in tasks:
                self.assertEqual(('group', 'oc_group_handoff'), (x['origin']['chat_type'], x['origin']['chat_id']),
                                 f"任务 {x.get('id')} {x.get('title')!r} 的来源丢了群聊：{x['origin']}")
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)

    def test_group_origin_survives_lead_wake_path_and_say_requires_chat_for_group(self):
        """群里发话后负责人排的 [派活] 经 ctl 自起一轮（没有现成负责人对话轮）时，来源跟着群消息而不是硬写 p2p:oc_p/om_wake；
        另外 ctl say --chat-type group 不写 --chat 要明确拒收，回执总是带实际使用的 chat 和 chat_type。"""
        r = subprocess.run([str(CTL), 'start', '--name', 'unittest-ctl-group-wake'], capture_output=True, text=True, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        run, inst, repo = start['run'], start['instance'], start['repo']
        try:
            bad = subprocess.run([str(CTL), 'say', '--run', run, '--chat-type', 'group', '大家好'],
                                 capture_output=True, text=True, timeout=30)
            self.assertNotEqual(0, bad.returncode, '群聊不传 --chat 要拒收：' + bad.stdout + bad.stderr)
            err = json.loads(bad.stdout)
            self.assertFalse(err['ok'])
            self.assertIn('--chat', err.get('error', '') + err.get('hint', ''), '拒收回执要写明传 --chat <群ID>')
            ok = subprocess.run([str(CTL), 'say', '--run', run, '--chat', 'oc_group_wake', '--chat-type', 'group', '开工'],
                                capture_output=True, text=True, timeout=60)
            self.assertEqual(0, ok.returncode, ok.stderr + ok.stdout)
            receipt = json.loads(ok.stdout)
            self.assertEqual(('oc_group_wake', 'group'), (receipt.get('chat'), receipt.get('chat_type')),
                             '回执总要带实际使用的 chat 和 chat_type')
            lead = f'[派活]\n仓库: {repo}\n标题: 群里叫醒后派的活\n角色: 开发\n验证: true\n任务书:\n做一件事。\n[/派活]'
            self.assertEqual(0, subprocess.run([str(CTL), 'lead', '--run', run, '--text', lead],
                                               capture_output=True, text=True, timeout=30).returncode)
            t = subprocess.run([str(CTL), 'tick', '--run', run], capture_output=True, text=True, timeout=30)
            self.assertEqual(0, t.returncode, t.stderr + t.stdout)
            tasks = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((Path(inst) / 'state' / 'tasks').glob('*/task.json'))]
            made = [x for x in tasks if x.get('title') == '群里叫醒后派的活']
            self.assertEqual(1, len(made), tasks)
            self.assertEqual(('group', 'oc_group_wake'), (made[0]['origin']['chat_type'], made[0]['origin']['chat_id']),
                             f"负责人自起一轮丢群来源：{made[0]['origin']}")
            self.assertNotEqual('om_wake', made[0]['origin'].get('message_id'), '来源消息号不应是写死的 om_wake')
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)


class CtlHookAndIdentityTest(unittest.TestCase):
    """ctl 的两个用户入口：A 外部事件监听和真 HTTP 投递（签对触发、签错不触发）；B 成员任务进程里的 tasks.py 走真身份套接字。"""

    def run_ctl(self, *args, timeout=90):
        r = subprocess.run([str(CTL), *args], capture_output=True, text=True, timeout=timeout)
        return r

    def start(self, name):
        r = self.run_ctl('start', '--name', name, timeout=60)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        return json.loads(r.stdout)

    def test_misplaced_or_unsupported_arguments_are_refused_with_the_right_form(self):
        """监听只收回环（不写端口也一样）；点号键不悄悄丢掉；task-cmd 的 --out 写到 -- 后面时说清写哪。"""
        for cfg, word in (('{"webhook.listen":"0.0.0.0:8787"}', '嵌套'), ('{"webhook":{"listen":"0.0.0.0"}}', '回环'),
                          ('{"webhook":{"listen":"0.0.0.0:8787"}}', '回环')):
            r = self.run_ctl('start', '--name', 'unittest-ctl-badcfg', '--cfg', cfg, timeout=60)
            self.assertNotEqual(0, r.returncode, cfg + r.stdout)
            self.assertIn(word, r.stdout + r.stderr, cfg)
            log = re.search(r'/[^\s"]+/unittest-ctl-badcfg-[^/\s"]+/server\.log', r.stdout + r.stderr)
            if log:   # 起到一半才退回的：运行目录留着看日志，实例目录要收掉
                run = Path(log.group(0)).parent
                base = json.loads((run / 'server.json').read_text(encoding='utf-8'))['base']
                self.assertFalse(os.path.lexists(base), '没起来的实例不能在系统临时目录里留东西')
                shutil.rmtree(run)
        r = self.run_ctl('task-cmd', '--run', 'x', '--task', 'proj#1', '--', 'handback', '--verdict', 'done', '--out', 'a.json')
        self.assertNotEqual(0, r.returncode)
        self.assertIn('-- 前面', r.stdout + r.stderr)

    def test_hook_add_and_send_real_http_only_accepts_good_signature_and_runs_work(self):
        """hook-add 走主人私聊权限请求 + /allow 起真监听（只听回环随机端口）；hook-send 真 HTTP：签错 401 不派活，签对 200 触发成员任务跑到 running。"""
        start = self.start('unittest-ctl-hook')
        run = start['run']
        try:
            r = self.run_ctl('hook-add', '--run', run, '--name', 'fwd', '--member', '负责人', '--match', 'hello')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            added = json.loads(r.stdout)
            self.assertTrue(added['ok'], added)
            self.assertEqual('p1', added['permission_request'])
            listen = added['listen']
            self.assertRegex(listen, r'^127\.0\.0\.1:\d+$', '只听回环地址')
            port = int(listen.rsplit(':', 1)[1])
            self.assertGreater(port, 0, '随机端口要真分到，不是 0')
            self.assertTrue(added['watch']['ok'], added)
            # /webhook 是服务直接答，列出这个来源和监听
            web = self.run_ctl('say', '--run', run, '/webhook')
            self.assertEqual(0, web.returncode, web.stderr + web.stdout)
            web_data = json.loads(web.stdout)
            self.assertEqual(0, web_data['model_calls_added'], '/webhook 由服务直接答')
            text = '\n'.join(str(m.get('text') or '') for m in web_data['messages'])
            self.assertIn('fwd', text)
            self.assertIn(listen, text)
            # 签错：401，不触发，任务列表空
            r = self.run_ctl('hook-send', '--run', run, '--name', 'fwd', '--body', '{"text":"hello world"}', '--bad-signature')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            bad = json.loads(r.stdout)
            self.assertEqual(401, bad['status'], bad)
            self.assertEqual('rejected', bad['body'])
            self.assertFalse(bad['signed'])
            self.assertEqual([], bad['fired'])
            self.assertEqual([], bad['new_tasks'])
            t0 = json.loads(self.run_ctl('tasks', '--run', run).stdout)['tasks']
            self.assertEqual([], t0, '签错的不能留下任务')
            # 签对：200，触发 proj#W1，成员任务建出来并且 tick 后 running
            r = self.run_ctl('hook-send', '--run', run, '--name', 'fwd', '--body', '{"text":"hello world"}')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            good = json.loads(r.stdout)
            self.assertEqual(200, good['status'], good)
            self.assertEqual('ok', good['body'])
            self.assertTrue(good['signed'])
            self.assertEqual(['proj#W1'], good['fired'])
            self.assertEqual(1, len(good['new_tasks']), good)
            nt = good['new_tasks'][0]
            self.assertEqual(('proj#1', 'running', '负责人'), (nt['ref'], nt['status'], nt['member']))
            t1 = json.loads(self.run_ctl('tasks', '--run', run).stdout)['tasks']
            self.assertEqual(['proj#1'], [x['ref'] for x in t1])
        finally:
            sr = self.run_ctl('stop', '--run', run)
        stop = json.loads(sr.stdout)
        self.assertEqual(0, sr.returncode, sr.stderr + sr.stdout)
        self.assertTrue(stop['ok'], stop)
        self.assertTrue(stop['pid_exited'] and stop['instance_dir_deleted'] and stop['run_dir_deleted'], stop)
        with self.assertRaises(OSError, msg='stop 后监听端口不能再连上'):
            s = socket.create_connection(('127.0.0.1', port), timeout=1)
            s.close()

    def test_hook_send_filtered_zero_is_not_ok(self):
        """带 --match 过滤的监听收到不匹配正文时 matched=0 且退回非零，不把空结果当验证通过。"""
        start = self.start('unittest-ctl-hook-match')
        run = start['run']
        try:
            r = self.run_ctl('hook-add', '--run', run, '--name', 'fwdm', '--member', '负责人', '--match', 'hello')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            r = self.run_ctl('hook-send', '--run', run, '--name', 'fwdm', '--body', '{"text":"unrelated"}')
            self.assertNotEqual(0, r.returncode, '过滤条件下 0 条命中不能报 OK：' + r.stdout)
            out = json.loads(r.stdout)
            self.assertFalse(out['ok'])
            self.assertEqual(0, out['matched'])
            self.assertEqual([], out['fired'])
        finally:
            subprocess.run([str(CTL), 'stop', '--run', run], capture_output=True, text=True, timeout=60)

    def test_hook_task_watch_delivers_external_event_to_task_inbox(self):
        """--task 给既有任务挂 watch：签错不写收件箱，签对把外部事件当留言投进任务收件箱（不新增任务、不带权限）。"""
        start = self.start('unittest-ctl-hook-task')
        run = start['run']
        try:
            r = self.run_ctl('fire', '--run', run, '--member', '负责人', '--title', 'probe', '--brief', '等外部事件')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            self.run_ctl('tick', '--run', run)
            r = self.run_ctl('hook-add', '--run', run, '--name', 'fwd2', '--task', 'proj#1', '--match', 'ping')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            added = json.loads(r.stdout)
            self.assertTrue(added['ok'], added)
            self.assertTrue(added['watch']['ok'], added)
            bad = json.loads(self.run_ctl('hook-send', '--run', run, '--name', 'fwd2', '--body', '{"text":"ping"}', '--bad-signature').stdout)
            self.assertEqual(401, bad['status'])
            self.assertEqual([], json.loads(self.run_ctl('tasks', '--run', run).stdout)['tasks'][0]['inbox'], '签错不写收件箱')
            good = json.loads(self.run_ctl('hook-send', '--run', run, '--name', 'fwd2', '--body', '{"text":"ping me"}').stdout)
            self.assertEqual(200, good['status'], good)
            self.assertIn('proj#W1', good['fired'])
            t = json.loads(self.run_ctl('tasks', '--run', run).stdout)['tasks'][0]
            self.assertEqual(1, len(t['inbox']), t)
            self.assertIn('外部事件', t['inbox'][0]['text'])
            self.assertIn('ping me', t['inbox'][0]['text'])
        finally:
            sr = self.run_ctl('stop', '--run', run)
        self.assertEqual(0, sr.returncode, sr.stderr + sr.stdout)

    def test_member_tasks_py_commands_use_real_identity_socket_and_stop_cleans_up(self):
        """ctl 实例起真身份套接字；task-cmd 以任务身份跑 tasks.py handback（交活）和 grant（申请权限）都连得上并生效；
        stop 后进程退出、套接字不残留、连不上。"""
        start = self.start('unittest-ctl-taskcmd')
        run, instance = start['run'], start['instance']
        sock = Path(instance) / 'state' / 'ident.sock'
        try:
            self.assertTrue(sock.exists(), 'ctl start 后身份套接字要在')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                c.settimeout(2)
                self.assertEqual(0, c.connect_ex(str(sock)), '身份套接字要真的能连')
            r = self.run_ctl('fire', '--run', run, '--member', '负责人', '--title', 'probe', '--brief', '在 notes.md 写一行 hello')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            # 交活
            r = self.run_ctl('task-cmd', '--run', run, '--task', 'proj#1', '--', 'handback', '--verdict', 'done', '--evidence', 'log.txt')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            hb = json.loads(r.stdout)
            self.assertTrue(hb['ok'], hb)
            self.assertEqual(0, hb['exit'])
            self.assertTrue(hb['receipt']['ok'], hb)
            self.assertEqual('handback', hb['receipt']['op'])
            self.assertIn('收下了', hb['receipt']['msg'])
            self.assertEqual('running', hb['task']['status'])
            # 申请权限
            note = Path(run) / 'notes.txt'
            note.write_text('hello', encoding='utf-8')
            r = self.run_ctl('task-cmd', '--run', run, '--task', 'proj#1', '--', 'grant', '--read', str(note), '--why', '写周报要看')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            gr = json.loads(r.stdout)
            self.assertTrue(gr['ok'], gr)
            self.assertEqual(0, gr['exit'])
            self.assertTrue(gr['receipt']['ok'], gr)
            self.assertIn('权限请求 p1', gr['receipt']['msg'])
            st = json.loads(self.run_ctl('state', '--run', run).stdout)
            self.assertTrue(any(x['id'] == 'p1' and x['kind'] == '读私密' and x['status'] == 'pending' for x in st['perms']), st['perms'])
        finally:
            sr = self.run_ctl('stop', '--run', run)
        stop = json.loads(sr.stdout)
        self.assertEqual(0, sr.returncode, sr.stderr + sr.stdout)
        self.assertTrue(stop['ok'], stop)
        self.assertTrue(stop['pid_exited'], '服务进程要退出')
        self.assertTrue(stop['instance_dir_deleted'], '实例目录要收干净')
        self.assertFalse(sock.exists(), '停了以后身份套接字不能残留')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            self.assertNotEqual(0, c.connect_ex(str(sock)), '停了以后身份套接字连不上')

    def test_stop_closes_identity_socket_without_private_bridge_helpers(self):
        """ctl stop 收身份套接字不许再调 bridge 的私有 _ident_home/_ident_close（没挂在 bridge 模块上会 AttributeError）：
        start 后经 task-cmd 用一次身份套接字，再 stop --keep，server.log 里没有 AttributeError/_ident_home，state/ident.sock 已清干净。"""
        start = self.start('unittest-ctl-ident-close')
        run, instance = start['run'], start['instance']
        sock = Path(instance) / 'state' / 'ident.sock'
        stopped = False
        try:
            self.assertTrue(sock.exists(), 'ctl start 后身份套接字要在')
            r = self.run_ctl('fire', '--run', run, '--member', '负责人', '--title', 'probe', '--brief', '在 notes.md 写一行 hello')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            r = self.run_ctl('task-cmd', '--run', run, '--task', 'proj#1', '--', 'handback', '--verdict', 'done', '--evidence', 'log.txt')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            self.assertTrue(json.loads(r.stdout)['ok'])
            sr = self.run_ctl('stop', '--run', run, '--keep')
            stopped = True
            self.assertEqual(0, sr.returncode, sr.stderr + sr.stdout)
            stop = json.loads(sr.stdout)
            self.assertTrue(stop['ok'], stop)
            self.assertFalse(sock.exists(), 'stop 后 state/ident.sock 要清干净')
            log = (Path(run) / 'server.log').read_text(encoding='utf-8', errors='replace')
            self.assertNotIn('AttributeError', log, 'server.log 里不该有 AttributeError：' + log[-2000:])
            self.assertNotIn('_ident_home', log, 'server.log 里不该再出现 _ident_home：' + log[-2000:])
        finally:
            if not stopped:
                self.run_ctl('stop', '--run', run, '--keep')
            shutil.rmtree(run, ignore_errors=True)


class CtlStopRecoveryTest(unittest.TestCase):
    """ctl stop 在实例被强杀/卡死/pid 被占时的收尾：按 pid 核对身份、卡死先 TERM 等 5 秒再 KILL、只删自己临时目录下
    yonty-verify- 的真目录、不误杀别人的进程；收干净退出码 0 并写明“服务已经不在，按目录收的”，再 stop 一次回人话。"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        root = Path(self.td.name)
        home, tmp = root / 'home', root / 'tmp'
        home.mkdir(); tmp.mkdir()
        self.home, self.tmp = home, tmp
        self.env = dict(os.environ, HOME=str(home), TMPDIR=str(tmp))

    def run_ctl(self, *args, timeout=60):
        return subprocess.run([str(CTL), *args], capture_output=True, text=True, timeout=timeout, env=self.env)

    def start(self, name):
        r = self.run_ctl('start', '--name', name)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        start = json.loads(r.stdout)
        self.addCleanup(self.finish, start)
        return start

    def finish(self, start):
        # 测试失败时也别留下自己起的进程或目录；收尾走 ctl stop（它自己核对 pid 身份，不误杀）。
        run, base = start.get('run'), start.get('base')
        if run and os.path.exists(run):
            self.run_ctl('stop', '--run', run, timeout=40)
            shutil.rmtree(run, ignore_errors=True)
        if base and os.path.isdir(base):
            shutil.rmtree(base, ignore_errors=True)

    def wait_gone(self, pid, seconds=5):
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                st = proc_stat(pid)
                if not st or st[0] == 'Z':
                    return True
            except Exception:
                return True
            time.sleep(0.05)
        return False

    def test_stop_after_kill_9_cleans_dirs_and_says_so(self):
        """ctl start 后 kill -9 服务进程，stop 按 server.json 的 pid 核对已经不在：收掉临时实例目录和运行目录，退出码 0，
        回执写明“服务已经不在，按目录收的”，ident.sock 随实例目录一起消失。"""
        start = self.start('unittest-stop-kill9')
        run, pid, base, inst = start['run'], start['pid'], start['base'], start['instance']
        sock = Path(inst) / 'state' / 'ident.sock'
        self.assertTrue(sock.exists())
        os.kill(pid, signal.SIGKILL)
        self.assertTrue(self.wait_gone(pid), 'kill -9 后服务进程应退出')
        r = self.run_ctl('stop', '--run', run, timeout=30)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        stop = json.loads(r.stdout)
        self.assertTrue(stop['ok'], stop)
        self.assertTrue(stop['pid_exited'])
        self.assertTrue(stop['instance_dir_deleted'])
        self.assertTrue(stop['run_dir_deleted'])
        self.assertIn('服务已经不在', stop.get('note', ''))
        self.assertIn('按目录收的', stop.get('note', ''))
        self.assertEqual([], stop.get('left'))
        self.assertFalse(os.path.exists(base))
        self.assertFalse(os.path.exists(inst))
        self.assertFalse(sock.exists())
        self.assertFalse(os.path.exists(run))

    def test_stop_after_sigstop_kills_hung_service_and_cleans_dirs(self):
        """kill -STOP 卡住服务（ping 超时）：stop 先 SIGTERM 等 5 秒再 SIGKILL，然后按目录收干净，退出码 0。"""
        start = self.start('unittest-stop-hung')
        run, pid, base, inst = start['run'], start['pid'], start['base'], start['instance']
        os.kill(pid, signal.SIGSTOP)
        t0 = time.time()
        r = self.run_ctl('stop', '--run', run, timeout=35)
        elapsed = time.time() - t0
        self.assertLess(elapsed, 30, '卡死时 stop 不能无限等：' + r.stderr + r.stdout)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        stop = json.loads(r.stdout)
        self.assertTrue(stop['ok'], stop)
        self.assertIn('服务已经不在', stop.get('note', ''))
        hung = stop.get('hung_service') or {}
        self.assertTrue(hung.get('term_sent'), hung)
        self.assertTrue(hung.get('kill_sent'), 'SIGTERM 等 5 秒后还在就要 SIGKILL：' + json.dumps(hung, ensure_ascii=False))
        self.assertTrue(stop['pid_exited'])
        self.assertTrue(stop['instance_dir_deleted'])
        self.assertTrue(stop['run_dir_deleted'])
        self.assertTrue(self.wait_gone(pid))
        self.assertFalse(os.path.exists(base))
        self.assertFalse(os.path.exists(inst))
        self.assertFalse(os.path.exists(run))

    def test_stop_does_not_kill_pid_occupied_by_other_process(self):
        """server.json 记的 pid 被别的进程占了（启动时间/命令行对不上）：当成已退出，绝不杀它，只按目录收并标明 pid 被占。"""
        start = self.start('unittest-stop-reused')
        run, pid, base = start['run'], start['pid'], start['base']
        os.kill(pid, signal.SIGKILL)
        self.assertTrue(self.wait_gone(pid))
        sleeper = subprocess.Popen(['sleep', '60'])
        self.addCleanup(lambda: (sleeper.poll() is None and sleeper.kill(), sleeper.wait()))
        meta_path = Path(run) / 'server.json'
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        meta['pid'] = sleeper.pid
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
        r = self.run_ctl('stop', '--run', run, timeout=30)
        self.assertEqual(0, r.returncode, r.stderr + r.stdout)
        stop = json.loads(r.stdout)
        self.assertTrue(stop['ok'], stop)
        self.assertIsNone(sleeper.poll(), 'pid 被别的进程占了，绝不杀别人的进程')
        self.assertTrue(stop.get('pid_reused'), stop)
        self.assertFalse(os.path.exists(base))
        self.assertFalse(os.path.exists(run))

    def test_stop_again_tells_human_already_stopped(self):
        """收干净后再 stop 一次：回 ok:false 加一句人话（已经收过尾、不用再 stop），不是 TimeoutError 也不是堆栈。"""
        start = self.start('unittest-stop-twice')
        run = start['run']
        first = self.run_ctl('stop', '--run', run, timeout=30)
        self.assertEqual(0, first.returncode, first.stderr + first.stdout)
        second = self.run_ctl('stop', '--run', run, timeout=30)
        self.assertEqual(1, second.returncode, second.stderr + second.stdout)
        out = json.loads(second.stdout)
        self.assertFalse(out['ok'])
        self.assertTrue(out.get('already_stopped'))
        self.assertIn('已经收过尾', out.get('error', ''))
        self.assertIn('不用再 stop', out.get('error', ''))
        self.assertNotIn('Traceback', second.stderr)

    def test_task_cmd_returns_human_within_deadline_when_service_hung(self):
        """服务卡住时 task-cmd 自己也要在 --timeout 加 30 秒内回一句人话（服务可能卡住、先用 stop 收掉），不只是 TimeoutError。"""
        start = self.start('unittest-taskcmd-hung')
        run, pid = start['run'], start['pid']
        fired = self.run_ctl('fire', '--run', run, '--member', '负责人', '--title', 'probe', '--brief', '卡住探针')
        self.assertEqual(0, fired.returncode, fired.stderr + fired.stdout)
        os.kill(pid, signal.SIGSTOP)
        t0 = time.time()
        r = self.run_ctl('task-cmd', '--run', run, '--task', 'proj#1', '--timeout', '0.5', '--', 'handback', '--verdict', 'done', timeout=40)
        elapsed = time.time() - t0
        self.assertLessEqual(elapsed, 30.5, '要在时限加 30 秒内回来：' + r.stderr + r.stdout)
        self.assertEqual(1, r.returncode, r.stderr + r.stdout)
        out = json.loads(r.stdout)
        self.assertFalse(out['ok'])
        self.assertIn('服务可能卡住', out.get('error', ''))
        self.assertIn('stop', out.get('hint', ''))
        self.assertNotIn('Traceback', r.stderr)


class CiContainerPkgRetryTest(unittest.TestCase):
    """scripts/ci/linux_matrix_container.sh：apt-get update+install 合起来重试最多 3 次，每次重 update、间隔 20 秒（测试用假 apt-get 和 0 秒等）。"""
    SCRIPT = ROOT / 'scripts' / 'ci' / 'linux_matrix_container.sh'

    def fake_tools(self, td, mode):
        bindir = Path(td) / 'bin'; bindir.mkdir()
        apt = bindir / 'apt-get'
        apt.write_text("""#!/bin/sh
echo "apt-get $*" >> "$FAKE_LOG"
if [ "$1" != "install" ]; then exit 0; fi
n=$(cat "$FAKE_ATTEMPT" 2>/dev/null || echo 0)
n=$((n + 1)); echo "$n" > "$FAKE_ATTEMPT"
if [ "$FAKE_MODE" = always_fail ]; then exit 1; fi
if [ "$FAKE_MODE" = fail_first ] && [ "$n" -eq 1 ]; then exit 1; fi
exit 0
""", encoding='utf-8')
        py = bindir / 'python3'
        py.write_text('#!/bin/sh\necho "python3 $*" >> "$FAKE_PY_LOG"\nexit 0\n', encoding='utf-8')
        for f in (apt, py): f.chmod(0o755)
        count_file = Path(td) / 'op-attempts'
        log = Path(td) / 'apt.log'
        pylog = Path(td) / 'py.log'
        env = dict(os.environ, PATH=f'{bindir}:{os.environ.get("PATH", "/usr/bin:/bin")}',
                   LM_STOCK_NODE='1', LM_PKG_RETRY_WAIT='0', FAKE_MODE=mode,
                   FAKE_ATTEMPT=str(count_file), FAKE_LOG=str(log), FAKE_PY_LOG=str(pylog))
        src, work = Path(td) / 'src', Path(td) / 'work'
        src.mkdir()
        r = subprocess.run(['/bin/sh', str(self.SCRIPT), str(src), str(work)],
                           capture_output=True, text=True, timeout=30, env=env)
        return r, log.read_text(encoding='utf-8').splitlines(), pylog

    def test_apt_retries_after_first_failure_and_reupdates(self):
        with tempfile.TemporaryDirectory() as td:
            r, lines, pylog = self.fake_tools(td, 'fail_first')
            self.assertEqual(0, r.returncode, r.stderr + r.stdout)
            updates = [l for l in lines if l.startswith('apt-get update')]
            installs = [l for l in lines if l.startswith('apt-get install')]
            self.assertEqual(2, len(updates), lines)
            self.assertEqual(2, len(installs), lines)
            self.assertEqual(['apt-get update -qq', 'apt-get install -y -qq', 'apt-get update -qq', 'apt-get install -y -qq'],
                             [l.rsplit(' python3', 1)[0] for l in lines], lines)
            self.assertTrue(any('重试' in (r.stderr + r.stdout) and 'retry' in (r.stderr + r.stdout) for _ in [0]),
                            '重试要在日志里说一声：' + r.stderr + r.stdout)
            self.assertTrue(pylog.exists() and 'linux_matrix.py' in pylog.read_text(), '装完要继续跑 linux_matrix.py')

    def test_apt_fails_after_three_attempts(self):
        with tempfile.TemporaryDirectory() as td:
            r, lines, pylog = self.fake_tools(td, 'always_fail')
            self.assertNotEqual(0, r.returncode, '三次都不行照旧失败：' + r.stdout + r.stderr)
            updates = [l for l in lines if l.startswith('apt-get update')]
            installs = [l for l in lines if l.startswith('apt-get install')]
            self.assertEqual(3, len(updates), lines)
            self.assertEqual(3, len(installs), lines)
            self.assertIn('failed after 3 attempts', r.stderr)
            self.assertFalse(pylog.exists(), '装不上就不往下跑')


if __name__ == '__main__':
    unittest.main()
