"""verify-yonty-bot 的 ctl：start 暴露放假 claude 的目录；doctor 按 PATH 实际解析六个假命令；--agents real 的参数解析、配置写入和收尾逻辑；
real 模式解析不到真 claude 时 start 直接报错并把这个实例收掉（没装 Claude Code 的机器、没放回登录态的沙箱）；
ctl member 被产品层拒了时回执 ok 是 false（产品层不带 error 键的 ok=false 不被 HTTP 包装盖成 true）。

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
import shutil
import subprocess
import sys
import tempfile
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


if __name__ == '__main__':
    unittest.main()
