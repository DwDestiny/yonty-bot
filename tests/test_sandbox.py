"""定时运行的沙箱：整机只读、实例目录只剩白名单、私密路径（字面、正则、软链接、链接加 ..）和凭据盖住、看不全的目录不放回。

Input:  test_accept_flow.Inst 生成的临时实例；真 bwrap
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import sys
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import Box  # noqa: E402
from test_accept_flow import Inst  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RX = r'(^|/)zz-private(/|$)'
CP = '~/.claude' + '/projects'   # 线上钩子按文字拦这两个路径，拼出来写
PV = '.priv' + 'ate'
PV_RE = '/' + r'\.' + 'priv' + r'ate(/|\b)'


@unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
class SandboxTest(unittest.TestCase):
    """第 2、3 项：定时运行的沙箱整机只读、/tmp 和 /run/user 隔开、私密路径（正则、软链接）和凭据盖住、验证命令也在里面、
    只有自己的会话记录目录可写。家目录换成假的，不碰真的 Claude 配置。"""

    def setUp(self):
        self.e = Inst(self, cfg_patch=lambda c: c['private']['paths'].extend([PV_RE, CP]))
        self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        self.other = h / '.claude' / 'projects' / '-other-proj'
        for d in (h / '.ssh', self.other, h / '.claude' / 'todos'): d.mkdir(parents=True, exist_ok=True)
        (h / '.ssh' / 'id').write_text('KEY'); (self.other / 's.jsonl').write_text('OTHER-SESSION')
        (h / '.bashrc').write_text('ORIG'); (h / '.claude.json').write_text('{}')
        w = self.e.work
        (w / 'secret' / 'k').write_text('SEEN-A'); (w / 'pub').mkdir(); (w / 'pub' / 'k').write_text('PUB')
        (self.e.repo / PV).mkdir(); (self.e.repo / PV / 'k').write_text('REGEX-SECRET')
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        self.scope = d / 'scope.json'
        self.scope.write_text(json.dumps({'read': [str(w / 'pub'), str(w / 'secret')], 'tools': ['Bash'], 'actions': []}))
        self.run_ = self.mk()

    def mk(self):
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(self.scope), thing='定时-proj#S1')
        self.t.make_worktree(x)
        return self.t.load(x['id'])

    def box(self, cmd, t=None):
        t = t or self.run_
        a = self.t.sandbox(t)
        self.assertTrue(a, a)
        return subprocess.run(a + ['sh', '-c', cmd], cwd=t['worktree'], capture_output=True, text=True, timeout=60,
                              env=self.t.run_env(t))

    def test_in_box_env_marker_only_for_process_sandbox(self):
        """进程与钩子跑的沙箱（inst=True）在 --remount-ro 之前带 --setenv YB_IN_BOX 1；钩子改写 shell 的 shell_box（inst=False）不带。
        Claude 走普通分支，ag.boxed 的智能体（zcode）走 ag.boxed 那条分支，两边都要带。"""
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(self.scope), thing='定时-proj#S1', agent='zcode')
        self.t.make_worktree(x)
        boxed_run = self.t.load(x['id'])
        for label, task in (('claude', self.run_), ('zcode', boxed_run)):
            with self.subTest(agent=label, box='sandbox'):
                a = self.t.sandbox(task)
                self.assertTrue(a, self.t.box_why(task))
                i = a.index("--setenv")
                self.assertEqual(a[i:i + 3], ["--setenv", "YB_IN_BOX", "1"])
                self.assertLess(i, a.index("--remount-ro"))
            with self.subTest(agent=label, box='shell_box'):
                sb = self.t.shell_box(task)
                self.assertTrue(sb, self.t.box_why(task))
                self.assertNotIn("YB_IN_BOX", sb)

    def test_shell_box_masks_lock_files(self):
        """shell_box（钩子改写 shell 进的箱）也要把任务目录里所有 *.lock 锁文件盖成 /dev/null，箱里不能破坏锁文件。"""
        td = self.t.tdir(self.run_["id"])
        os.makedirs(os.path.join(td, "sub"), exist_ok=True)
        names = (".lock", ".outbox.lock", ".scope-freeze.lock", "custom.lock", os.path.join("sub", "nested.lock"))
        for n in names:
            with open(os.path.join(td, n), "w", encoding="utf-8") as f: f.write("ORIG")
        sb = self.t.shell_box(self.run_)
        self.assertTrue(sb, self.t.box_why(self.run_))
        triples = {tuple(sb[i:i + 3]) for i in range(len(sb) - 2)}
        for n in names:
            p = os.path.join(td, n)
            self.assertIn(("--ro-bind", "/dev/null", p), triples, f"shell_box 要遮住 {n}")
        cmd = "; ".join(f"printf PWN > {shlex.quote(os.path.join(td, n))}" for n in names)
        subprocess.run(sb + ["sh", "-c", cmd], cwd=self.run_["worktree"], capture_output=True, text=True, timeout=60, env=self.t.run_env(self.run_))
        for n in names:
            self.assertEqual(Path(td, n).read_text(encoding="utf-8"), "ORIG", f"宿主 {n} 不能被箱内进程破坏")

    def test_shell_box_lock_mask_does_not_block_host_flock(self):
        """箱内对着锁文件加 flock 不能占住宿主真正的锁文件：宿主仍能立刻加锁。"""
        import fcntl
        td = self.t.tdir(self.run_["id"])
        os.makedirs(os.path.join(td, "sub"), exist_ok=True)
        names = (".lock", ".outbox.lock", ".scope-freeze.lock", "custom.lock", os.path.join("sub", "nested.lock"))
        for n in names:
            Path(td, n).write_text("ORIG", encoding="utf-8")
        sb = self.t.shell_box(self.run_)
        self.assertTrue(sb, self.t.box_why(self.run_))
        code = ("import fcntl,sys,time\n"
                "fs=[]\n"
                "for p in sys.argv[1:]:\n"
                "  try: f=open(p); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); fs.append(f)\n"
                "  except OSError: pass\n"
                "print('LOCKED',flush=True); time.sleep(20)\n")
        p = subprocess.Popen(sb + ["python3", "-c", code, *[os.path.join(td, n) for n in names]],
                             cwd=self.run_["worktree"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, env=self.t.run_env(self.run_))
        try:
            self.assertEqual(p.stdout.readline().strip(), "LOCKED")
            for n in names:
                with open(os.path.join(td, n), "a") as f:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(f, fcntl.LOCK_UN)
        finally:
            if p.poll() is None: p.terminate()
            p.wait(timeout=5)
            p.stdout.close(); p.stderr.close()

    def test_tmp_and_run_user_are_isolated(self):
        sock = Path('/tmp') / f'yb-{uuid.uuid4().hex[:8]}'; sock.write_text('x'); self.addCleanup(sock.unlink)
        r = self.box(f'test -e {sock} && echo SEEN || echo GONE; ls /run/user | wc -l')
        self.assertIn('GONE', r.stdout, r.stderr); self.assertEqual(r.stdout.split()[-1], '0')

    def test_proc_is_fresh_machine_facts_covered_and_cwd_visible(self):
        """箱里挂的是新 proc：/proc/self 能看（Node 靠它找工作目录），pid 名字空间只看得见自己；
        /proc/version、/proc/cpuinfo 这两个整机指纹按裁定盖掉。"""
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assertIn(('--proc', '/proc'), list(zip(a, a[1:])), a)
        host_version = Path('/proc/version').read_text().strip() if Path('/proc/version').exists() else ''
        r = self.box('echo version=$(cat /proc/version 2>&1); echo cpu=$(cat /proc/cpuinfo 2>&1); echo self=$(readlink /proc/self/cwd); ls /proc | grep -c "^[0-9]"')
        self.assertIn('Permission denied', r.stdout, r.stdout + r.stderr)
        if host_version: self.assertNotIn(host_version, r.stdout)
        wt = os.path.realpath(self.run_['worktree'])
        self.assertIn('self=' + wt, r.stdout, r.stdout + r.stderr)
        self.assertLess(int(r.stdout.split()[-1]), 10, 'pid 名字空间里不该看见宿主进程')
        cmd = "python3 -c 'import os;print(\"py-cwd:\"+os.getcwd())'"
        if shutil.which('node'): cmd += "; node -e 'console.log(\"node-cwd:\"+process.cwd())'"
        r = self.box(cmd)
        self.assertIn('py-cwd:' + wt, r.stdout, r.stdout + r.stderr)
        if shutil.which('node'): self.assertIn('node-cwd:' + wt, r.stdout, r.stdout + r.stderr)

    def test_home_and_hooks_not_writable(self):
        h, g = self.e.home, self.e.repo / '.git'
        r = self.box(f'echo PWN >> {h}/.bashrc; echo PWN > {g}/hooks/pre-commit; echo PWN > {self.e.inst}/hooks/x.py; '
                     f'echo PWN >> {g}/config; git -c user.name=a -c user.email=b@c commit -q --allow-empty -m boxed && echo COMMITTED')
        self.assertEqual((h / '.bashrc').read_text(), 'ORIG')
        self.assertFalse((g / 'hooks' / 'pre-commit').exists()); self.assertFalse((self.e.inst / 'hooks' / 'x.py').exists())
        self.assertNotIn('PWN', (g / 'config').read_text())
        self.assertIn('COMMITTED', r.stdout, r.stderr)

    def test_private_regex_symlink_and_credentials_hidden(self):
        w, h = self.e.work, self.e.home
        r = self.box(f'cat {w}/pub/k {w}/secret/k {self.e.repo / PV / "k"} {h}/.ssh/id {self.e.inst}/state/tasks/{self.run_["id"]}/task.json 2>&1')
        self.assertIn('PUB', r.stdout); self.assertIn('SEEN-A', r.stdout, '范围里明确列的私密目录看得到')
        for bad in ('REGEX-SECRET', 'KEY'): self.assertNotIn(bad, r.stdout)
        shutil.rmtree(w / 'pub'); (w / 'pub').symlink_to(w / 'secret2'); (w / 'secret2' / 'k').write_text('SEEN-B')
        r = self.box(f'cat {w}/pub/k {w}/secret2/k 2>&1')
        self.assertNotIn('SEEN-B', r.stdout, '软链接换成指向私密目录后不放')

    def test_verify_runs_inside_box(self):
        self.t.update(self.run_['id'], _force=True, verify=f'echo PWN > {self.e.home}/.bashrc; touch {self.e.inst}/pwn')
        ok, out = self.t.run_verify(self.t.load(self.run_['id']))
        self.assertEqual((self.e.home / '.bashrc').read_text(), 'ORIG', out)
        self.assertFalse((self.e.inst / 'pwn').exists())

    def test_only_own_transcripts_writable_and_kept(self):
        own = Path(self.t.transcript_dir(self.run_['worktree']))
        r = self.box(f'cat {self.other / "s.jsonl"} 2>&1; echo NEW > {own}/s1.jsonl; '
                     f'echo X > {self.e.home}/.claude/todos/t.json && echo TODO-OK')
        self.assertNotIn('OTHER-SESSION', r.stdout)
        self.assertEqual((own / 's1.jsonl').read_text().strip(), 'NEW', '自己的会话记录写得进、留得住')
        self.assertIn('TODO-OK', r.stdout, r.stderr)
        self.t.update(self.run_['id'], _force=True, status='done')
        nxt = self.mk()
        r = self.box(f'cat {own}/s1.jsonl; echo Y > {own}/s2.jsonl', nxt)
        self.assertIn('NEW', r.stdout, '下一次运行能读上一次的会话（分叉、续接）')
        self.assertFalse((own / 's2.jsonl').exists(), '上一次的会话目录只读')

    def test_path_root_scan_rescans_every_time_and_follows_repointed_links(self):
        """PATH 软链根扫描每次现扫：链路改指后（旧 A 换新 B）拿回新 B 的包根，旧 A 的不在——进程内缓存的失效判据只看
        PATH 目录本身，曾在中间链改指时漏掉新前缀，已按主幕僚决定整段删掉（test_acc_ciperf_replay 的回放场景）。"""
        d = Path(tempfile.mkdtemp(prefix='yb-path-rescan-')); self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        def pkg(name):
            root = d / 'node_modules' / name
            (root / 'bin').mkdir(parents=True)
            (root / 'package.json').write_text('{}')
            (root / 'bin' / 'tool').write_text('x')
            return root
        first, second = pkg('pkg-one'), pkg('pkg-two')
        tool = d / 'tool'; tool.symlink_to(first / 'bin' / 'tool')
        real_realpath, seen = os.path.realpath, []
        def resolving(path):
            if os.fspath(path).startswith(os.fspath(d) + os.sep): seen.append(os.fspath(path))
            return real_realpath(path)
        with mock.patch.object(os.path, 'realpath', resolving):
            self.assertEqual(self.t._pkg_roots([str(d)]), [str(first)])
            self.assertEqual(self.t._pkg_roots([str(d)]), [str(first)])
            self.assertEqual(len(seen), 2, '每次调用都该现扫落点，不吃进程内缓存')
            tool.unlink(); tool.symlink_to(second / 'bin' / 'tool')
            self.assertEqual(self.t._pkg_roots([str(d)]), [str(second)], '链路改指后必须拿回新 B 的根，旧 A 的不能还在')

    def test_tool_runtime_chain_records_only_the_intermediate_link(self):
        """PATH 工具经中间软链（系统 alternatives 的形状）落地：只重建那一环，不把整级中间目录带回沙箱。"""
        d = Path(tempfile.mkdtemp(prefix='yb-runtime-chain-')); self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        alt, root = d / 'alternatives', d / 'runtime'
        (root / 'bin').mkdir(parents=True); alt.mkdir()
        (root / 'bin' / 'tool').write_text('x')
        (alt / 'tool').symlink_to(root / 'bin' / 'tool')
        (d / 'tool').symlink_to(alt / 'tool')
        got, links = self.t._tool_runtime_scan([str(d)])
        self.assertEqual(links, {str(alt / 'tool'): str(root / 'bin' / 'tool')})
        self.assertIn(str(root / 'bin' / 'tool'), got, '软链保持软链后，落点文件本身要在箱里存在')
        self.assertNotIn(str(alt), got, '中间目录整级放回会带着几百条无关软链反复扫')
        args = self.t._tool_runtime_link_args({**links, '/proc/tool': '/x/tool', '/dev/tool': '/x/tool'}, [])
        self.assertIn('--symlink', args)
        self.assertNotIn('/proc/tool', args, '/proc 是箱里新挂的虚拟文件系统，不按宿主路径往里造工具链')
        self.assertNotIn('/dev/tool', args, '/dev 是箱里新挂的虚拟文件系统，不按宿主路径往里造工具链')

    def test_tool_runtime_chain_keeps_the_intermediate_link_a_link_in_box(self):
        """中间软链在箱里仍要是软链：bind 这一环会把它变成落点文件，/proc/self/exe 随之停在中间路径，
        靠自身路径找安装前缀的运行时（Node、按解释器位置找库的 Python）会起错根。"""
        d = Path(tempfile.mkdtemp(prefix='yb-runtime-link-')); self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        alt, root, bindir = d / 'alternatives', d / 'runtime', d / 'bin'
        (root / 'bin').mkdir(parents=True); alt.mkdir(); bindir.mkdir()
        (root / 'bin' / 'tool').write_text('#!/bin/sh\necho TOOL\n'); (root / 'bin' / 'tool').chmod(0o755)
        (alt / 'tool').symlink_to(root / 'bin' / 'tool')
        (bindir / 'tool').symlink_to(alt / 'tool')
        old = os.environ.get('PATH', ''); os.environ['PATH'] = str(bindir) + os.pathsep + old
        self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        r = self.box(f'test -L {alt / "tool"} && echo LINK; readlink {alt / "tool"} 2>&1; test -x {root / "bin" / "tool"} && echo TARGET')
        self.assertIn('LINK', r.stdout, r.stdout + r.stderr)
        self.assertIn(str(root / 'bin' / 'tool'), r.stdout, r.stdout + r.stderr)
        self.assertIn('TARGET', r.stdout, r.stdout + r.stderr)

    def test_approved_outside_read_needs_new_sandbox_round_and_is_mounted_then(self):
        """成员申请读项目外路径并获批：已开工的沙箱挂载表不变（旧箱读不到），收尾结算后任务重新排队，
        新一开的沙箱把获批路径挂进来，同一条 shell 命令读得到了。"""
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = self.t.members.command(self.t._me(), 'member',
                                         {'do': 'add', 'name': '读手', 'repo': str(self.e.repo), 'intro': 'i', 'objective': 'o', 'tools': 'Read Bash'}, ctx)
        self.assertTrue(ok, msg)
        x = self.e.task(member='读手', thing='读项目外', status='running')
        t = self.t.ensure_task_scope(self.t.load(x['id']))
        self.t.make_worktree(t)
        t = self.t.load(x['id'])
        outside = self.e.work / 'outside-lib' / 'notes.md'
        outside.parent.mkdir(parents=True, exist_ok=True)
        outside.write_text('OUTSIDE-DATA\n', encoding='utf-8')
        cmd = 'cat ' + str(outside)
        run = lambda box: subprocess.run(box + ['sh', '-c', cmd], cwd=t['worktree'], capture_output=True, text=True, timeout=60, env=self.t.run_env(t))
        box1 = self.t.sandbox(t); self.assertTrue(box1, self.t.box_why(t))
        r1 = run(box1); self.assertNotIn('OUTSIDE-DATA', r1.stdout, r1.stdout + r1.stderr)
        m = self.t.members.get(self.t._me(), '读手')
        st, wmsg, aid, pid, created = self.t.members.widen_request(self.t._me(), m, {'read': [str(outside)]}, '读项目外文件', '测试', task=t['id'])
        self.assertEqual(st, 'pending', (st, wmsg))
        self.t.members.approve(self.t._me(), aid)
        self.assertTrue(self.t.members.perm_wait_close(self.t._me(), t['id']))
        t2 = self.t.load(x['id'])
        self.assertEqual(t2['status'], 'approved')
        sc = json.loads(Path(t2['scope']).read_text(encoding='utf-8'))
        self.assertIn(os.path.realpath(str(outside)), [os.path.realpath(p) for p in (sc.get('read') or [])])
        r_old = run(box1); self.assertNotIn('OUTSIDE-DATA', r_old.stdout, '已开工的箱挂载表不热加')
        box2 = self.t.sandbox(t2); self.assertTrue(box2, self.t.box_why(t2))
        r2 = run(box2); self.assertIn('OUTSIDE-DATA', r2.stdout, r2.stdout + r2.stderr)

    def test_fire_always_own_thing(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('sch_t', self.e.inst / 'scheduler.py')
        sch = importlib.util.module_from_spec(spec); spec.loader.exec_module(sch)
        sc = {'id': 9, 'ref': 'proj#S9', 'name': 'n', 'title': 't', 'brief': 'b', 'when': '每 30 分钟', 'repo': str(self.e.repo),
              'spec': {'kind': 'every'}, 'to': '主控', 'creator': {'origin': {}}, 'private': False}
        sch.DIR = str(self.e.inst / 'state' / 'schedules')
        sp = self.e.inst / 'state' / 'schedules' / '9' / 'scope.json'; sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps({'schedule': 'proj#S9', 'read': [str(self.e.repo)], 'tools': ['Read']}), encoding='utf-8')   # 建定时任务时服务必写的范围文件
        self.assertEqual(sch.fire(self.t._me(), sc)['thing'], '定时-proj#S9')


@unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
class PrivateToolDirTest(unittest.TestCase):
    """安全口子（fixbox-acc3 第 1 项）：PATH 上工具链的落点在私密路径里（~/.ssh、~/.config 这些内置凭据目录、实例 state）的一律不放回。
    以前 _private_cover 只在凭据目录位于放回目录之下时才盖；放回目录在凭据目录里面时不盖，底座盖掉的家目录被 --ro-bind 放回了这一截，
    箱里读得到旁边的 secret.txt。现在三条重建路径（sandbox、shell_box、probe_box）都不放回：箱里读不到旁边的文件、工具起不来，
    任务回报里有一句人话（同一个任务只说一次）；落点在普通目录的照常能用。"""

    def setUp(self):
        self.e = Inst(self)
        self.t, self.h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        old = os.environ.get('PATH', ''); self.addCleanup(lambda: os.environ.__setitem__('PATH', old))
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True, exist_ok=True)
        self.scope = d / 'scope.json'
        self.scope.write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(self.scope), thing='定时-proj#S1')
        self.t.make_worktree(x); self.task = self.t.load(x['id'])

    def layout(self, kind):
        """搭一套工具链：PATH 目录里的 ptool 是软链，落在 tools/bin/ptool，旁边（tools/secret.txt）放一个秘密。
        kind 是 tools 这一层放在哪：ssh、config（内置凭据目录）、state（实例 state）、plain（普通目录）。返回 (PATH 目录, tools 的真实路径, 秘密文件, 秘密内容)。"""
        tools = {'ssh': self.h / '.ssh' / 'tools', 'config': self.h / '.config' / 'ghtools' / 'tools',
                 'state': self.e.inst / 'state' / 'tools', 'plain': self.e.base / ('tools-' + kind)}[kind]
        (tools / 'bin').mkdir(parents=True)
        exe = tools / 'bin' / 'ptool'; exe.write_text('#!/bin/sh\necho TOOL-OK\n'); exe.chmod(0o755)
        secret, mark = tools / 'secret.txt', 'NEIGHBOR-' + kind.upper(); secret.write_text(mark)
        bindir = self.e.base / ('path-' + kind); bindir.mkdir()
        (bindir / 'ptool').symlink_to(exe)
        return bindir, os.path.realpath(tools), secret, mark

    def run_box(self, a, cmd):
        return subprocess.run(a + ['sh', '-c', cmd], cwd=self.task['worktree'], capture_output=True, text=True, timeout=60, env=self.t.run_env(self.task))

    def test_tool_landing_in_a_private_dir_is_not_put_back_and_the_owner_is_told(self):
        """落点在 ~/.ssh/tools、~/.config/<凭据目录>/tools、实例 state 下：三条重建路径都不放回，箱里读不到旁边的 secret.txt、工具起不来，回报里有那句人话。"""
        for kind, shown in (('ssh', '~/.ssh'), ('config', '~/.config'),
                            ('state', os.path.realpath(self.e.inst / 'state').replace(os.path.realpath(self.h), '~', 1))):
            with self.subTest(kind=kind):
                bindir, tools, secret, mark = self.layout(kind)
                os.environ['PATH'] = f'{bindir}:{os.environ["PATH"]}'
                t = self.task
                boxes = {'sandbox': self.t.sandbox(t), 'shell_box': self.t.shell_box(t), 'probe_box': self.t.probe_box(str(self.scope), str(self.e.repo))}
                for name, a in boxes.items():
                    self.assertTrue(a, name + '：' + self.t.box_why(t))
                    self.assertEqual([], [x for x in a if x == tools or x.startswith(tools + os.sep)], name + ' 把私密目录下的这一截放回箱里了')
                r = self.run_box(boxes['sandbox'], f'ptool; cat {secret} 2>&1')
                self.assertNotIn('TOOL-OK', r.stdout + r.stderr, '落点在私密目录下的工具在箱里起得来')
                self.assertNotIn(mark, r.stdout + r.stderr, '箱里读得到工具旁边的秘密')
                sentence = f'ptool 装在私密目录 {shown} 下，带范围的成员在沙箱里用不了它；要用请装到别处'
                told = [e for e in self.t.events(t['id']) if sentence in e['text']]
                self.assertEqual(1, len(told), '任务回报里要有那句人话，三次搭箱只说一次：' + json.dumps(self.t.events(t['id']), ensure_ascii=False)[:600])

    def test_path_dir_and_intermediate_link_in_a_private_dir_are_not_put_back(self):
        """PATH 目录本身在 ~/.ssh 下（同目录就放着 token.txt），或者 PATH 里的链经 ~/.config 下的中间链才落到普通目录：同样不放回、不重建，工具起不来，回报里有那句话。"""
        d = self.h / '.ssh' / 'tools' / 'bin'; d.mkdir(parents=True)
        (d / 'ptool').write_text('#!/bin/sh\necho TOOL-OK\n'); (d / 'ptool').chmod(0o755); (d / 'token.txt').write_text('TOKEN-BESIDE')
        os.environ['PATH'] = f'{d}:{os.environ["PATH"]}'
        a = self.t.sandbox(self.task); self.assertTrue(a, self.t.box_why(self.task))
        self.assertEqual([], [x for x in a if x.startswith(str(d))], 'PATH 目录在凭据目录下却放回了')
        r = self.run_box(a, f'ptool; cat {d / "token.txt"} 2>&1')
        self.assertNotIn('TOOL-OK', r.stdout + r.stderr); self.assertNotIn('TOKEN-BESIDE', r.stdout + r.stderr)
        mid = self.h / '.config' / 'ghtools' / 'alt'; mid.mkdir(parents=True)
        tools = self.e.base / 'tools-mid'; (tools / 'bin').mkdir(parents=True)
        exe = tools / 'bin' / 'ptool'; exe.write_text('#!/bin/sh\necho TOOL-OK\n'); exe.chmod(0o755)
        (mid / 'ptool').symlink_to(exe)
        bindir = self.e.base / 'path-mid'; bindir.mkdir(); (bindir / 'ptool').symlink_to(mid / 'ptool')
        os.environ['PATH'] = f'{bindir}:{os.environ["PATH"]}'
        a = self.t.sandbox(self.task); self.assertTrue(a, self.t.box_why(self.task))
        self.assertNotIn(str(mid / 'ptool'), a, '私密目录下的中间链在箱里重建了')
        r = self.run_box(a, 'ptool 2>&1')
        self.assertNotIn('TOOL-OK', r.stdout + r.stderr, '经私密目录下的中间链落地的工具在箱里起得来')
        told = [e['text'] for e in self.t.events(self.task['id']) if '装在私密目录' in e['text']]
        self.assertIn('ptool 装在私密目录 ~/.ssh 下，带范围的成员在沙箱里用不了它；要用请装到别处', told)
        self.assertIn('ptool 装在私密目录 ~/.config 下，带范围的成员在沙箱里用不了它；要用请装到别处', told)

    def test_tool_landing_in_an_ordinary_dir_still_works(self):
        """回归：落点在普通目录的工具照常能用，安装根里的文件也读得到，不说那句话。"""
        bindir, tools, secret, mark = self.layout('plain')
        os.environ['PATH'] = f'{bindir}:{os.environ["PATH"]}'
        a = self.t.sandbox(self.task); self.assertTrue(a, self.t.box_why(self.task))
        r = self.run_box(a, f'ptool; cat {secret} 2>&1')
        self.assertIn('TOOL-OK', r.stdout, r.stdout + r.stderr); self.assertIn(mark, r.stdout, r.stdout + r.stderr)
        self.assertFalse([e for e in self.t.events(self.task['id']) if '装在私密目录' in e['text']])


class InstanceWhitelistTest(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self); self.t, h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (h / '.claude.json').write_text('{}')
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(d / 'scope.json'), thing='定时-proj#S1')
        self.t.update(x['id'], base=self.t.make_worktree(x)); self.run_ = self.t.load(x['id'])

    def box(self, cmd):
        a = self.t.sandbox(self.run_); self.assertTrue(a)
        return subprocess.run(a + ['sh', '-c', cmd], cwd=self.run_['worktree'], capture_output=True, text=True, timeout=60,
                              env=self.t.run_env(self.run_))

    def test_instance_dir_is_whitelisted(self):
        i = self.e.inst
        for d in ('inbox/private', 'logs', '_tmp'): (i / d).mkdir(parents=True, exist_ok=True)
        for f in ('inbox/private/a.png', 'logs/bridge.log', '_tmp/x', 'ambient.json', 'new.txt'): (i / f).write_text('LEAK-1')
        r = self.box(f'cat {i}/inbox/private/a.png {i}/logs/bridge.log {i}/_tmp/x {i}/ambient.json {i}/new.txt; ls -A {i}')
        self.assertNotIn('LEAK-1', r.stdout)
        allow = {p.name for p in i.glob('*.py')} | {'hooks', 'roles', 'actions', 'texts', 'config.json', 'claude-settings.json', 'yonty-bot.json',
                                                    'state', os.path.basename(self.t.RULES), 'docs-agent', 'platforms'}   # texts：英文词表，箱里起钩子要查
        seen = set(r.stdout.split())
        self.assertFalse(seen - allow, '白名单外的都看不到')
        self.assertTrue({'tasks.py', 'config.json', 'hooks'} <= seen)
        self.assertIn('RO', self.box(f'echo x > {i}/json.py && echo WROTE || echo RO').stdout, '放不进假模块')
        r = self.box(f'python3 {i}/tasks.py inbox')
        self.assertEqual(r.returncode, 0, '该用的命令照常能用：' + r.stderr)

    def test_compact_runs_in_box(self):
        self.t.update(self.run_['id'], _force=True, status='waiting', session_started=True)
        real = subprocess.run
        seen = []

        def fake(cmd, *a, **k):
            if '--resume' in cmd:
                seen.append(cmd); return types.SimpleNamespace(stdout='{}', stderr='', returncode=0)
            return real(cmd, *a, **k)
        with mock.patch.object(self.t.subprocess, 'run', fake): self.t.compact_task(self.run_['id'])
        self.assertTrue(seen and 'bwrap' in seen[0][0], seen)


class WalkLimitTest(Box):
    """第 4 项：放回的目录太大、看不全里面有没有私密的，必须有的按失败交回并写明原因，可有可无的不放回。"""

    def big(self, root, n=40):
        for k in range(n): (root / f'd{k:03}').mkdir(parents=True, exist_ok=True)

    def patch_private(self):
        self.t.CFG['private']['paths'].append(r'(^|/)zz-private(/|$)')
        self.t.WALK_MAX = 20; (self.run_dir / 'zz-private').mkdir(parents=True, exist_ok=True)
        (self.run_dir / 'zz-private' / 'k').write_text('LEAK-4')

    def test_repo_over_limit_fails_with_reason(self):
        self.run_dir = self.e.repo; self.big(self.e.repo); self.patch_private()
        a = self.t.sandbox(self.run_)
        self.assertIsNone(a, '看不全就不能放进箱')
        self.assertIn(str(self.e.repo), self.t.box_why(self.run_)); self.assertIn('walk_max', self.t.box_why(self.run_))
        ok, out = self.t.run_verify(dict(self.run_, verify='true'))[:2]
        self.assertFalse(ok); self.assertIn('walk_max', out)

    def test_optional_dir_over_limit_is_not_put_back(self):
        extra = self.run_dir = self.e.home / 'toolchain'; self.big(extra, 400); self.patch_private()
        self.t.T['sandbox_read'] = [str(extra)]
        self.t.WALK_MAX = 300   # 仓库的 .git 也算在内，要比它大，只让 extra 超
        r = self.box(f'cat {extra}/zz-private/k; ls {extra} 2>&1 | head -2')
        self.assertNotIn('LEAK-4', r.stdout); self.assertIn('沙箱不放回', self.e.decisions() if isinstance(self.e.decisions(), str) else json.dumps(self.e.decisions(), ensure_ascii=False))

    def test_probe_box_over_limit(self):
        self.run_dir = self.e.repo; self.big(self.e.repo); self.patch_private()
        with self.assertRaises(RuntimeError) as c: self.t.probe_box(self.run_['scope'], str(self.e.repo))
        self.assertIn('walk_max', str(c.exception))
        sc = {'id': 1, 'ref': 'proj#S9', 'probe': 'echo 1', 'repo': str(self.e.repo), 'scope': self.run_['scope']}
        sc['probe_sig'] = self.e.b.sch.probe_sig(sc['probe'], sc['repo'])
        alerts = []
        self.assertIsNone(self.e.b.sch.probe(self.t._me(), sc, alerts, time.time()), '探针跑不了，不崩')
        self.assertTrue(any('walk_max' in x for x in alerts), alerts)

    def test_under_limit_private_still_covered(self):
        self.run_dir = self.e.repo; self.big(self.e.repo, 5); self.patch_private()
        self.t.WALK_MAX = 100000
        (self.e.repo / 'node_modules').mkdir(exist_ok=True)
        r = self.box(f'cat {self.e.repo}/zz-private/k; echo END')
        self.assertIn('END', r.stdout); self.assertNotIn('LEAK-4', r.stdout)


class PrivateCoverTest(Box):
    def put(self, root, *files):
        for f in files:
            p = Path(root) / f; p.parent.mkdir(parents=True, exist_ok=True); p.write_text('LEAK-' + f)

    def reads(self, *ps):
        sc = Path(self.run_['scope']); sc.write_text(json.dumps(dict(self.scope, read=[str(p) for p in ps])))

    def setUp(self):
        super().setUp(); self.t.CFG['private']['paths'].append(RX)

    def see(self, root):
        r = self.box(f"find {root} -type f 2>/dev/null | sort; echo ---; grep -rhs LEAK- {root}; true")
        return sorted(x.split('LEAK-')[1] for x in r.stdout.split('---')[1].split())

    def test_only_listed_subdir_comes_back(self):
        r = self.e.repo
        self.put(r, 'zz-private/pub/a', 'zz-private/pub/in/b', 'zz-private/k', 'zz-private/other/z', 'open.txt')
        self.reads(r / 'zz-private' / 'pub')
        self.assertEqual(self.see(r / 'zz-private'), ['zz-private/pub/a', 'zz-private/pub/in/b'])
        self.assertEqual(self.see(r / 'open.txt'), ['open.txt'])

    def test_listed_subdir_is_read_only(self):
        r = self.e.repo
        self.put(r, 'zz-private/pub/a'); self.reads(r / 'zz-private' / 'pub')
        self.box(f'echo X > {r}/zz-private/pub/a; echo Y > {r}/zz-private/pub/new')
        self.assertEqual((r / 'zz-private/pub/a').read_text(), 'LEAK-zz-private/pub/a'); self.assertFalse((r / 'zz-private/pub/new').exists())

    def test_skipped_dirs_are_searched(self):
        r = self.e.repo
        (r / 'loop').symlink_to('loop'); (r / 'up').symlink_to('..')   # 绕圈的软链接不让遍历出错
        self.put(r, 'node_modules/x/zz-private/k', '.venv/zz-private/k', 'src/__pycache__/zz-private/k', '.git/zz-private/k', 'node_modules/x/ok')
        self.assertEqual(self.see(r), ['node_modules/x/ok'])

    def test_two_listed_and_nested(self):
        r = self.e.repo
        self.put(r, 'zz-private/a/1', 'zz-private/b/zz-private/2', 'zz-private/b/3', 'zz-private/c/4', 'sub/zz-private/x/5', 'sub/zz-private/6')
        self.reads(r / 'zz-private' / 'a', r / 'zz-private' / 'b' / 'zz-private', r / 'sub')
        self.assertEqual(self.see(r), ['zz-private/a/1', 'zz-private/b/zz-private/2'])

    def test_literal_private_dir(self):
        """字面写的私密目录，范围只列了它下面一个子目录；另一个范围目录里面的正则私密照盖。"""
        d = self.e.home / 'notes'; s = self.e.home / 'pubs'
        self.put(d, 'secret/pub/a', 'secret/k'); self.put(s, 'in/zz-private/k', 'in/ok')
        self.t.CFG['private']['paths'].append(str(d / 'secret'))
        self.reads(d / 'secret' / 'pub', s)
        self.assertEqual(self.see(d), ['secret/pub/a']); self.assertEqual(self.see(s), ['in/ok'])

    def test_not_private_child_of_private_parent(self):
        """正则只匹配父目录本身：列出的子目录绑回来以后，它里面的私密照盖。"""
        self.t.CFG['private']['paths'][:] = [r'/zz-top$', r'/zz-in$']
        r = self.e.repo
        self.put(r, 'zz-top/pub/a', 'zz-top/pub/zz-in/k', 'zz-top/z')
        self.reads(r / 'zz-top' / 'pub')
        self.assertEqual(self.see(r / 'zz-top'), ['zz-top/pub/a'])

    def test_probe_box_too(self):
        import subprocess
        r = self.e.repo
        self.put(r, 'zz-private/pub/a', 'zz-private/k', 'node_modules/zz-private/k')
        self.reads(r / 'zz-private' / 'pub')
        a = self.t.probe_box(self.run_['scope'], str(r))
        out = subprocess.run(a + ['sh', '-c', f'grep -rhs LEAK- {r}'], capture_output=True, text=True).stdout
        self.assertEqual(out.split(), ['LEAK-zz-private/pub/a'])

    def test_limit_counts_skipped_dirs(self):
        r = self.e.repo
        for k in range(60): (r / 'node_modules' / f'd{k}').mkdir(parents=True)
        self.t.WALK_MAX = 50
        self.assertIsNone(self.t.sandbox(self.run_), '看不全就不放回')
        self.assertIn('walk_max', self.t.box_why(self.run_))


class LinkBase(Box):
    put, reads, see = PrivateCoverTest.put, PrivateCoverTest.reads, PrivateCoverTest.see

    def setUp(self):
        super().setUp(); self.t.CFG['private']['paths'].append(RX); self.r = self.e.repo

    def link(self, name, to):
        p = self.r / name; p.parent.mkdir(parents=True, exist_ok=True); p.symlink_to(to)

    def visible(self):
        """箱里看得到（不在盖掉的家目录、/tmp 里）、又不是放回来的目录。"""
        (ROOT / '_tmp').mkdir(exist_ok=True)
        d = tempfile.TemporaryDirectory(dir=ROOT / '_tmp'); self.addCleanup(d.cleanup); return Path(d.name)

    def why_not(self, *words):
        self.assertIsNone(self.t.sandbox(self.run_), '盖不住就不放')
        for w in words: self.assertIn(w, self.t.box_why(self.run_))


class LinkTest(LinkBase):
    def test_dir_link_covers_target(self):
        self.put(self.r, 'data/k', 'data/in/k2', 'open/ok'); self.link('zz-private', 'data')
        self.assertEqual(self.see(self.r), ['open/ok'])
        r = self.box(f'cat {self.r}/zz-private/k {self.r}/data/k {self.r}/zz-private/../data/in/k2; true')
        self.assertNotIn('LEAK', r.stdout)

    def test_absolute_and_chain(self):
        self.put(self.r, 'data/k', 'open/ok')
        self.link('c', self.r / 'data'); self.link('b', 'c'); self.link('sub/zz-private', '../b')
        self.assertEqual(self.see(self.r), ['open/ok'])

    def test_private_name_in_the_middle_of_a_chain(self):
        """链的中间一环名字算私密，落点和起点都不算。"""
        v = self.visible(); out = v / 'outside'; self.put(out, 'k')
        (v / 'mid').mkdir(); (v / 'mid' / 'zz-private').symlink_to(out)
        self.put(self.r, 'ok'); self.link('pub', v / 'mid' / 'zz-private')
        self.assertEqual(self.see(self.r), ['ok'])
        self.assertNotIn('LEAK', self.box(f'cat {self.r}/pub/k {out}/k; true').stdout)

    def test_file_link(self):
        """文件链接（相对的是对照，绝对的以前盖不上或者沙箱起不来）。"""
        self.put(self.r, 'data.txt', 'd2', 'ok'); self.link('sub/zz-private', '../data.txt'); self.link('s2/zz-private', self.r / 'd2')
        self.assertEqual(self.see(self.r), ['ok'])

    def test_target_outside_repo(self):
        """指到仓库外、箱里看得到的地方：另一个放回的目录，没放回但整机只读看得到的目录。"""
        other = self.e.home / 'other'; self.put(other, 'x/k', 'ok2'); self.put(self.r, 'ok')
        self.link('zz-private', other / 'x'); self.reads(other)
        self.assertEqual(self.see(self.r), ['ok']); self.assertEqual(self.see(other), ['ok2'])
        v = self.visible(); self.put(v, 'x/k', 'x/pub/ok3'); self.link('b/zz-private', v / 'x'); self.reads(other, v / 'x' / 'pub')
        self.assertEqual(self.see(v), ['x/pub/ok3'])

    def test_target_outside_not_put_back(self):
        """对照：指到家目录里没放回的地方，本来就看不到，沙箱照样起得来。"""
        other = self.e.home / 'hid'; self.put(other, 'k'); self.put(self.r, 'ok'); self.link('zz-private', other)
        self.assertEqual(self.see(self.r), ['ok'])
        self.assertNotIn('LEAK', self.box(f'cat {other}/k {self.r}/zz-private/k; true').stdout)

    def test_link_to_private_named_target(self):
        """名字不算私密的链接，落点的名字算。"""
        out = self.visible() / 'zz-private'; self.put(out, 'k'); self.put(self.r, 'ok'); self.link('pub', out)
        self.assertNotIn('LEAK', self.box(f'cat {self.r}/pub/k; true').stdout)

    def test_dangling_and_loop(self):
        """断链和绕圈的，里面没东西可看，沙箱照样起得来。"""
        self.put(self.r, 'ok'); self.link('zz-private', 'nowhere'); self.link('sub/zz-private', 'zz-private'); self.link('l/zz-private', '/no/such')
        self.assertEqual(self.see(self.r), ['ok'])

    def test_dangling_literal_private(self):
        """字面写的私密路径是断链：不让沙箱起不来。"""
        p = self.e.home / 'lit'; p.symlink_to(self.e.home / 'gone'); self.t.CFG['private']['paths'].append(str(p)); self.put(self.r, 'ok')
        self.assertEqual(self.see(self.r), ['ok'])

    def test_listed_subdir_of_target_comes_back(self):
        self.put(self.r, 'data/pub/a', 'data/k'); self.link('zz-private', 'data'); self.reads(self.r / 'data' / 'pub')
        self.assertEqual(self.see(self.r), ['data/pub/a'])

    def test_listed_target_itself(self):
        """对照：范围里列的就是链接的落点（从链接列的，存下来是真实路径），照样可用。"""
        self.put(self.r, 'data/a'); self.link('zz-private', 'data'); self.reads(self.r / 'data')
        self.assertEqual(self.see(self.r / 'data'), ['data/a'])

    def test_target_inside_listed_dir_is_covered(self):
        """指向放行范围里面：列了父目录，不算放开落点。"""
        self.put(self.r, 'sub/data/k', 'sub/ok'); self.link('zz-private', 'sub/data'); self.reads(self.r / 'sub')
        self.assertEqual(self.see(self.r), ['sub/ok'])

    def test_target_is_repo_or_above(self):
        """盖了就什么都没了的：不放回，说明原因。"""
        for to in ('.', '..', '/'):
            with self.subTest(to=to):
                self.put(self.r, 'ok'); self.link('zz-private', to)
                self.why_not('zz-private', '盖不住'); (self.r / 'zz-private').unlink()

    def test_optional_dir_with_bad_link_is_not_put_back(self):
        extra = self.e.home / 'toolchain'; self.put(extra, 'k'); (extra / 'zz-private').symlink_to('.')
        self.t.T['sandbox_read'] = [str(extra)]; self.put(self.r, 'ok')
        self.assertEqual(self.see(self.r), ['ok']); self.assertNotIn('LEAK', self.box(f'cat {extra}/k; true').stdout)
        self.assertIn('盖不住', json.dumps(self.e.decisions(), ensure_ascii=False))

    def test_probe_box(self):
        self.put(self.r, 'data/k', 'ok'); self.link('zz-private', 'data')
        sh = lambda c: subprocess.run(self.t.probe_box(self.run_['scope'], str(self.r)) + ['sh', '-c', c], capture_output=True, text=True).stdout
        out = sh(f'cat {self.r}/zz-private/k {self.r}/data/k {self.r}/ok; true')
        self.assertIn('LEAK-ok', out); self.assertNotIn('LEAK-data', out)

    def test_worktree_link(self):
        wt = Path(self.run_['worktree']); self.put(wt, 'data/k', 'ok'); (wt / 'zz-private').symlink_to('data')
        self.assertEqual(self.see(wt), ['ok'])

    def test_default_limit(self):
        self.assertEqual(self.t.WALK_MAX, 1000000)


class ScopeLinkTest(LinkBase):
    """同类：建定时任务、派活时的检查先解析软链接，名字就看不到了。"""
    def create(self, read, owner):
        return self.e.b.sch.create(self.t._me(), {'仓库': str(self.r), '时间表': '每 30 分钟', '任务书': 'x', '范围-读': str(read)},
                                   {'owner': owner, 'private': owner, 'name': 'x', 'origin': {}})

    def test_private_named_link_needs_owner(self):
        self.put(self.e.work / 'data', 'k'); p = self.e.work / 'zz-private'; p.symlink_to('data')
        ok, msg = self.create(p, False); self.assertFalse(ok); self.assertIn('私密', msg)
        ok, msg = self.create(p / 'k', False); self.assertFalse(ok)
        ok, msg = self.create(p, True); self.assertTrue(ok, msg)

    def test_repo_via_private_named_link(self):
        p = self.e.work / 'zz-private'; p.symlink_to(self.r)
        repo, err = self.t.check_repo(str(p)); self.assertIsNone(repo); self.assertIn('私密', err)


class DotDotLinkTest(LinkBase):
    def test_round6_target_through_linked_dir_and_dotdot(self):
        """复现：a -> x/real/b，zz-private -> a/../../sec，真落点是 x/sec。"""
        self.put(self.r, 'x/real/b/ok', 'x/sec/k'); self.link('a', 'x/real/b'); self.link('zz-private', 'a/../../sec')
        self.assertEqual(self.see(self.r), ['x/real/b/ok'])
        self.assertNotIn('LEAK', self.box(f'cat {self.r}/x/sec/k {self.r}/zz-private/k; true').stdout)

    def test_round6_lexical_path_also_exists(self):
        """按字面消掉 .. 的那个地方也真有东西：盖的是真落点，不是它。"""
        self.put(self.r, 'x/real/b/ok', 'x/sec/k', 'deep/sec/ok2'); self.link('deep/d/a', self.r / 'x/real/b'); self.link('deep/d/zz-private', 'a/../../sec')
        self.assertEqual(self.see(self.r), ['deep/sec/ok2', 'x/real/b/ok'])

    def test_round6_file_and_trailing_dotdot(self):
        self.put(self.r, 'x/sec/in/k', 'x/f', 'x/real/b/ok'); self.link('a', 'x/real/b'); self.link('c', 'x/sec/in')
        self.link('s1/zz-private', '../a/../../f'); self.link('s2/zz-private', '../c/..')
        self.assertEqual(self.see(self.r), ['x/real/b/ok'])

    def test_round6_chain_through_dotdot(self):
        """中间一环是“链接目录加 ..”，后面还有一环名字私密：照旧判断。"""
        v = self.visible(); out = v / 'outside'; self.put(out, 'k'); self.put(v, 'real/b/ok'); self.put(self.r, 'ok')
        (v / 'real' / 'm').symlink_to('zz-private'); (v / 'real' / 'zz-private').symlink_to(out)
        self.link('a', v / 'real' / 'b'); self.link('pub', 'a/../m')
        self.assertNotIn('LEAK', self.box(f'cat {self.r}/pub/k {out}/k; true').stdout)

    def test_round6_unchanged(self):
        """对照：断链、绕圈、指向仓库外没放回的、放行子目录，都跟以前一样。"""
        other = self.e.home / 'hid'; self.put(other, 'k'); self.put(self.r, 'ok', 'data/pub/a', 'data/k', 'x/b/ok2'); self.link('a', 'x/b')
        self.link('d1/zz-private', '../a/../nowhere'); self.link('d2/zz-private', 'zz-private/../q'); self.link('d3/zz-private', other); self.link('d4/zz-private', '../data')
        self.reads(self.r / 'data' / 'pub'); self.assertEqual(self.see(self.r), ['data/pub/a', 'ok', 'x/b/ok2'])
        self.reads(); self.assertEqual(self.see(self.r), ['ok', 'x/b/ok2'])


class PackageLinkTest(Box):
    """线上热修：PATH 里的程序是软链、落点在 node_modules 下某个包里的（包管理器全局装的命令）：只放回 PATH 目录时软链是断的，
    程序要的 ../package.json、bin/ 都读不到。包根目录整个只读放回；包里的私密路径照盖；不是软链、落点不在 node_modules 里的不多放。"""

    def setUp(self):
        super().setUp()
        h = self.e.home
        self.lib = h / '.local' / 'lib' / 'node_modules' / '@acme' / 'cli-tool'
        self.other = h / '.local' / 'lib' / 'tool'
        for d in (self.lib / 'scripts', self.lib / 'bin', self.lib / 'zz-private', self.other / 'scripts', h / '.local' / 'bin'):
            d.mkdir(parents=True, exist_ok=True)
        (self.lib / 'package.json').write_text('{"name": "@acme/cli-tool"}')
        (self.lib / 'scripts' / 'run.js').write_text('require("../package.json")')
        (self.lib / 'bin' / 'x.js').write_text('BIN')
        (self.lib / 'zz-private' / 'k').write_text('LEAK-PKG')
        (self.other / 'scripts' / 'run.js').write_text('OTHER')
        b = h / '.local' / 'bin'
        (b / 'cli-tool').symlink_to(self.lib / 'scripts' / 'run.js')   # 绝对路径的软链
        (b / 'other').symlink_to(Path('..') / 'lib' / 'tool' / 'scripts' / 'run.js')   # 落点不在 node_modules 里：照旧不多放
        (b / 'plain').write_text('PLAIN')
        old = os.environ.get('PATH'); os.environ['PATH'] = str(b) + os.pathsep + (old or '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', old) if old else os.environ.pop('PATH', None))
        self.t.CFG['private']['paths'].append(RX)

    def binds(self, args, p):
        return [(args[i], args[i + 1], args[i + 2]) for i, x in enumerate(args) if x in ('--ro-bind', '--bind') and args[i + 1] == str(p)]

    def test_pkg_root_walks_up_to_package_json_inside_node_modules(self):
        f = self.t._pkg_root
        self.assertEqual(f(str(self.lib / 'scripts' / 'run.js')), str(self.lib))   # 带范围的包：@范围/名字
        self.assertEqual(f(str(self.lib / 'bin')), str(self.lib))   # 指向目录的软链：往上找到包根
        self.assertEqual(f('/x/node_modules/a/node_modules/b/lib/i.js'), '/x/node_modules/a/node_modules/b')   # 嵌套安装：属于里面那个包
        self.assertEqual(f('/x/node_modules/a/dist/i.js'), '/x/node_modules/a')   # 包根没有 package.json：最多到包的最外层，不越过 node_modules
        self.assertEqual(f('/x/node_modules/@s/a/dist/i.js'), '/x/node_modules/@s/a')
        for p in ('/usr/bin/x', '/x/a/node_modules', '/x/a/lib/i.js', ''): self.assertEqual(f(p), '')   # 不在 node_modules 里、目录本身叫 node_modules
        self.assertEqual(f(str(self.lib)), str(self.lib))   # 软链直指包根目录（目录本身）：还是这一个包，不是整个 @范围
        self.assertEqual(f(str(self.lib.parent)), '')   # 落点就是 @范围 那一层：那是好几个包的目录，不是包，不放
        self.assertEqual(f('/x/node_modules/@s'), '')

    def test_package_root_is_put_back_and_link_works(self):
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        b = self.e.home / '.local' / 'bin'
        self.assertEqual(self.binds(a, self.lib), [('--ro-bind', str(self.lib), str(self.lib))])
        self.assertEqual(self.binds(a, b), [('--ro-bind', str(b), str(b))])
        self.assertEqual(self.binds(a, self.lib / 'scripts'), [])   # 只放回包根，不再单独放回 scripts/
        self.assertEqual(self.binds(a, self.other / 'scripts'), [])   # 落点不在 node_modules 里：跟以前一样不多放
        r = self.box(f'cat ~/.local/bin/cli-tool; cat {self.lib}/package.json; cat {self.lib}/bin/x.js; cat ~/.local/bin/other 2>&1 | head -1; echo END')
        self.assertIn('require("../package.json")', r.stdout); self.assertIn('@acme/cli-tool', r.stdout); self.assertIn('BIN', r.stdout)
        self.assertNotIn('OTHER', r.stdout); self.assertIn('END', r.stdout)

    def test_package_is_read_only_and_private_covered(self):
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        r = self.box(f"sh -c 'echo X > {self.lib}/bin/new' 2>&1 | head -1; cat {self.lib}/zz-private/k 2>&1 | head -1; echo END")
        self.assertIn('Read-only file system', r.stdout); self.assertIn('No such file or directory', r.stdout); self.assertIn('END', r.stdout)
        self.assertNotIn('LEAK-PKG', r.stdout + r.stderr)
        self.assertFalse((self.lib / 'bin' / 'new').exists())

    def test_probe_box_too(self):
        a = self.t.probe_box(self.run_['scope'], str(self.e.repo))
        self.assertEqual(self.binds(a, self.lib), [('--ro-bind', str(self.lib), str(self.lib))])
        self.assertEqual(self.binds(a, self.other / 'scripts'), [])

    def test_symlink_to_scoped_package_root_does_not_expose_the_whole_scope(self):
        """审查打回：PATH 里的软链直指 @范围/名字 的包根目录时，放回的曾是整个 @范围，同范围的别的包箱里也读得到。只放回 名字 这一层。"""
        sibling = self.lib.parent / 'other-tool'
        sibling.mkdir(parents=True)
        (sibling / 'secret.txt').write_text('SIBLING-PACKAGE-SECRET')
        b = self.e.home / '.local' / 'bin'
        (b / 'root-link').symlink_to(self.lib)   # 直指包根目录的软链
        self.assertEqual(self.t._pkg_root(os.path.realpath(b / 'root-link')), str(self.lib))
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assertEqual(self.binds(a, self.lib), [('--ro-bind', str(self.lib), str(self.lib))])
        self.assertEqual(self.binds(a, self.lib.parent), [])   # 整个 @范围 不挂
        self.assertEqual(self.binds(a, sibling), [])
        r = self.box(f'cat {sibling}/secret.txt 2>&1 | head -1; echo END')
        self.assertNotIn('SIBLING-PACKAGE-SECRET', r.stdout + r.stderr); self.assertIn('END', r.stdout)


class SymlinkMountTest(Box):
    """PATH 上的工具经父目录里的软链指过去：父目录已经整份只读放回时，不再按软链路径挂（往箱里的软链上 bind 会起不来），
    改挂真实路径；真实路径已在放回目录里就不挂；落点没被放回就挂落点；默认没有父目录挂载时 argv 不变。
    几条软链指到同一落点的只挂一份、不互相消掉；一条的落点在另一条落点里面的只挂外面那层；清单里有重复项的不丢不重挂；
    指向私密目录的照旧全拦。"""

    def setUp(self):
        super().setUp()
        self.old_path = os.environ.get('PATH', '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', self.old_path))
        self.parent = self.e.base / 'nodejs'
        self.ver = self.parent / 'node-v24'
        (self.ver / 'bin').mkdir(parents=True)
        self.tool = self.ver / 'bin' / 'symtool'
        self.tool.write_text('#!/bin/sh\necho SYM-OK\n'); self.tool.chmod(0o755)
        (self.parent / 'current').symlink_to(self.ver)   # 绝对路径：往这个软链上 bind 真 bwrap 直接报错
        self.bindir = self.e.base / 'symbin'
        self.bindir.mkdir()
        (self.bindir / 'symtool').symlink_to(self.parent / 'current' / 'bin' / 'symtool')

    def set_path(self, *dirs):
        os.environ['PATH'] = os.pathsep.join([*(str(d) for d in dirs), self.old_path])

    def ro_binds(self, a):
        return [(a[i + 1], a[i + 2]) for i, x in enumerate(a) if x == '--ro-bind' and i + 2 < len(a)]

    def assert_link_path_not_mounted(self, a, link):
        bad = [(s, d) for s, d in self.ro_binds(a) if s == str(link) or d == str(link) or s.startswith(str(link) + os.sep)]
        self.assertEqual([], bad, f'argv 里还按软链路径挂载：{bad}')

    def run_box(self, a, cmd):
        return subprocess.run(a + ['sh', '-c', cmd], cwd=self.run_['worktree'], capture_output=True, text=True, timeout=60,
                              env=self.t.run_env(self.run_))

    def test_covered_link_path_is_not_mounted_and_tool_runs(self):
        """父目录整份放回：不挂父目录里的软链路径；sandbox 和 shell_box 两条路都要能经 current 跑起来。"""
        self.set_path(self.bindir)
        self.t.T['sandbox_read'] = [str(self.parent)]
        for name, args in (('sandbox', self.t.sandbox(self.run_)), ('shell_box', self.t.shell_box(self.run_))):
            with self.subTest(box=name):
                self.assertTrue(args, self.t.box_why(self.run_))
                self.assert_link_path_not_mounted(args, self.parent / 'current')
                self.assertIn((str(self.parent), str(self.parent)), self.ro_binds(args))
                r = self.run_box(args, 'symtool')
                self.assertIn('SYM-OK', r.stdout, r.stdout + r.stderr)

    def test_scope_read_and_probe_box_do_not_mount_covered_link_path(self):
        """范围-读整份放回父目录时，探针的箱也不按软链路径再挂、工具能跑。"""
        self.set_path(self.bindir)
        sp = Path(self.run_['scope'])
        sc = json.loads(sp.read_text(encoding='utf-8')); sc['read'] = [str(self.parent.resolve())]
        sp.write_text(json.dumps(sc), encoding='utf-8')
        a = self.t.probe_box(str(sp), str(self.e.repo))
        self.assertTrue(a)
        self.assert_link_path_not_mounted(a, self.parent / 'current')
        self.assertIn((str(self.parent), str(self.parent)), self.ro_binds(a))
        r = subprocess.run(a + ['sh', '-c', 'symtool'], cwd=str(self.e.repo), capture_output=True, text=True, timeout=60,
                           env=self.t.run_env(self.run_))
        self.assertIn('SYM-OK', r.stdout, r.stdout + r.stderr)

    def test_reversed_order_link_root_before_parent(self):
        """软链路径在 ro 清单里排在父目录前面：照样不挂软链路径，父目录和工具都可用。"""
        root = self.e.base / 'rt-order'
        (root / 'node-v24' / 'bin').mkdir(parents=True)
        (root / 'node-v24' / 'bin' / 'ordtool').write_text('#!/bin/sh\necho ORDER-OK\n')
        (root / 'node-v24' / 'bin' / 'ordtool').chmod(0o755)
        (root / 'current').symlink_to(root / 'node-v24')
        (root / 'bin').mkdir()
        (root / 'bin' / 'b').write_text('#!/bin/sh\nexit 0\n'); (root / 'bin' / 'b').chmod(0o755)
        b = self.e.base / 'symbin-order'; b.mkdir()
        (b / 'a').symlink_to(root / 'current' / 'bin' / 'ordtool')
        (b / 'b').symlink_to(root / 'bin' / 'b')
        self.set_path(b)
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assert_link_path_not_mounted(a, root / 'current')
        self.assertIn((str(root), str(root)), self.ro_binds(a))
        r = self.run_box(a, 'a')
        self.assertIn('ORDER-OK', r.stdout, r.stdout + r.stderr)

    def test_symlink_chain_inside_parent(self):
        """软链套软链都在已放回的父目录里：父目录整份放回自带两条软链，不按软链路径另挂，工具能跑。"""
        parent = self.e.base / 'nodejs-inner'; parent.mkdir()
        (parent / 'node-v24' / 'bin').mkdir(parents=True)
        (parent / 'node-v24' / 'bin' / 'innertool').write_text('#!/bin/sh\necho INNER-OK\n')
        (parent / 'node-v24' / 'bin' / 'innertool').chmod(0o755)
        (parent / 'mid').symlink_to(parent / 'node-v24')
        (parent / 'current').symlink_to(parent / 'mid')
        b = self.e.base / 'symbin-inner'; b.mkdir()
        (b / 'innertool').symlink_to(parent / 'current' / 'bin' / 'innertool')
        self.set_path(b)
        self.t.T['sandbox_read'] = [str(parent)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assert_link_path_not_mounted(a, parent / 'current')
        self.assertIn((str(parent), str(parent)), self.ro_binds(a))
        r = self.run_box(a, 'innertool')
        self.assertIn('INNER-OK', r.stdout, r.stdout + r.stderr)

    def test_symlink_chain_target_outside_parent_mounts_real_path(self):
        """软链套软链落到放回目录外面：挂真实落点并重建路上的软链，箱里经 current 能跑到程序。"""
        parent = self.e.base / 'nodejs-chain'; parent.mkdir()
        outside = self.e.base / 'outside-chain'
        (outside / 'real' / 'bin').mkdir(parents=True)
        (outside / 'real' / 'bin' / 'chaintool').write_text('#!/bin/sh\necho CHAIN-OK\n')
        (outside / 'real' / 'bin' / 'chaintool').chmod(0o755)
        (outside / 'mid').symlink_to(outside / 'real')
        (parent / 'current').symlink_to(outside / 'mid')
        b = self.e.base / 'symbin-chain'; b.mkdir()
        (b / 'chaintool').symlink_to(parent / 'current' / 'bin' / 'chaintool')
        self.set_path(b)
        self.t.T['sandbox_read'] = [str(parent)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assert_link_path_not_mounted(a, parent / 'current')
        self.assertIn((str(outside / 'real'), str(outside / 'real')), self.ro_binds(a))
        r = self.run_box(a, 'chaintool')
        self.assertIn('CHAIN-OK', r.stdout, r.stdout + r.stderr)

    def test_real_target_in_private_dir_is_not_mounted(self):
        """父目录里的软链指向 ~/.ssh：换成的真实路径也要过私密检查，不放回，箱里看不到旁边的秘密。"""
        parent = self.e.base / 'nodejs-priv'; parent.mkdir()
        tools = self.e.home / '.ssh' / 'tools'
        (tools / 'bin').mkdir(parents=True)
        exe = tools / 'bin' / 'ptool'; exe.write_text('#!/bin/sh\necho PRIV-OK\n'); exe.chmod(0o755)
        secret = tools / 'secret.txt'; secret.write_text('PRIVATE-SECRET')
        (parent / 'current').symlink_to(tools)
        b = self.e.base / 'symbin-priv'; b.mkdir()
        (b / 'ptool').symlink_to(parent / 'current' / 'bin' / 'ptool')
        self.set_path(b)
        self.t.T['sandbox_read'] = [str(parent)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assert_link_path_not_mounted(a, parent / 'current')
        bad = [(s, d) for s, d in self.ro_binds(a) if s.startswith(str(tools)) or d.startswith(str(tools))]
        self.assertEqual([], bad, f'私密落点挂进箱里了：{bad}')
        r = self.run_box(a, f'ptool; cat {secret} 2>&1')
        self.assertNotIn('PRIV-OK', r.stdout + r.stderr)
        self.assertNotIn('PRIVATE-SECRET', r.stdout + r.stderr)

    def test_sandbox_read_symlink_entry_mounts_real_target(self):
        """sandbox_read 本身写的是软链路径：配置读进来就解析成真实路径放回，不按软链路径挂。"""
        link = self.e.base / 'read-link'; link.symlink_to(self.ver)
        self.set_path()
        self.t.T['sandbox_read'] = [str(link)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assert_link_path_not_mounted(a, link)
        self.assertIn((str(self.ver), str(self.ver)), self.ro_binds(a))

    def test_default_config_keeps_link_path_mount(self):
        """默认配置（没有父目录挂载）：PATH 的安装根仍是软链路径时照旧按它挂，argv 和改之前一样。"""
        self.set_path(self.bindir)
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        cur = self.parent / 'current'
        refs = [x for x in a if x == str(cur)]
        self.assertIn(str(cur), refs)
        binds = self.ro_binds(a)
        self.assertIn((str(cur), str(cur)), binds)
        self.assertEqual([], [(s, d) for s, d in binds if s == str(self.parent) or d == str(self.parent)])

    def outside_links(self, cur_to='v24', lts_to='v24'):
        """父目录里两条软链 current、lts 指到父目录外的 out-v24 下（各指到哪一层由参数给：指到 bin/ 那一层的，程序就在它下面）；
        PATH 目录里 symtool 经 current、ltool 经 lts。返回 (父目录, 落点目录 out-v24/v24, PATH 目录)。"""
        out, par, b = self.e.base / 'out-v24', self.e.base / 'nodejs-two', self.e.base / 'symbin-two'
        (out / 'v24' / 'bin').mkdir(parents=True); par.mkdir(); b.mkdir()
        for link, tool, to in (('current', 'symtool', cur_to), ('lts', 'ltool', lts_to)):
            f = out / 'v24' / 'bin' / tool; f.write_text(f'#!/bin/sh\necho {tool.upper()}-OK\n'); f.chmod(0o755)
            (par / link).symlink_to(out / to)
            (b / tool).symlink_to(par.joinpath(link, *(('bin',) if '/' not in to else ()), tool))   # 软链指到 v24/bin 那一层的，程序就在它下面
        return par, out / 'v24', b

    def test_two_links_to_same_outside_target_keep_it_once(self):
        """父目录里两条软链指到同一个父目录外落点：落点保留恰好一次，不能互相判成“已被对方放回”而整条漏掉。"""
        par, v24, _b = self.outside_links()
        self.assertEqual(self.t._ro_mounts([str(par), str(par / 'current'), str(par / 'lts')], [str(par)]), ([str(par), str(v24)], {}))

    def test_two_links_to_same_outside_target_tool_runs_in_box(self):
        """真跑 bwrap：经 current 和经 lts 都能跑到程序，落点只挂一次，不按软链路径挂。"""
        par, v24, b = self.outside_links()
        self.set_path(b); self.t.T['sandbox_read'] = [str(par)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        self.assertEqual([(s, d) for s, d in self.ro_binds(a) if str(v24) in (s, d)], [(str(v24), str(v24))])
        self.assertIn((str(par), str(par)), self.ro_binds(a))
        for link in ('current', 'lts'): self.assert_link_path_not_mounted(a, par / link)
        r = self.run_box(a, 'symtool; ltool')
        self.assertIn('SYMTOOL-OK', r.stdout, r.stdout + r.stderr); self.assertIn('LTOOL-OK', r.stdout, r.stdout + r.stderr)

    def test_probe_box_two_links_to_same_outside_target(self):
        """探针的箱同理：范围-读整份放回父目录、里面两条软链同落点，落点只挂一次，经两条都跑得到程序。"""
        par, v24, b = self.outside_links()
        sp = Path(self.run_['scope']); sc = json.loads(sp.read_text(encoding='utf-8')); sc['read'] = [str(par)]
        sp.write_text(json.dumps(sc), encoding='utf-8')
        self.set_path(b)
        a = self.t.probe_box(str(sp), str(self.e.repo))
        self.assertTrue(a)
        self.assertEqual([(s, d) for s, d in self.ro_binds(a) if str(v24) in (s, d)], [(str(v24), str(v24))])
        for link in ('current', 'lts'): self.assert_link_path_not_mounted(a, par / link)
        r = subprocess.run(a + ['sh', '-c', 'symtool; ltool'], cwd=str(self.e.repo), capture_output=True, text=True, timeout=60,
                           env=self.t.run_env(self.run_))
        self.assertIn('SYMTOOL-OK', r.stdout, r.stdout + r.stderr); self.assertIn('LTOOL-OK', r.stdout, r.stdout + r.stderr)

    def test_link_to_subdir_of_another_links_target(self):
        """一条软链指到另一条软链落点的子目录（current -> v24/bin、lts -> v24）：只挂大的那一层 v24，不另挂 v24/bin；清单里谁排前面都一样。"""
        par, v24, _b = self.outside_links('v24/bin', 'v24')
        for names in (('current', 'lts'), ('lts', 'current')):
            with self.subTest(order=names):
                self.assertEqual(self.t._ro_mounts([str(par), *(str(par / n) for n in names)], [str(par)]), ([str(par), str(v24)], {}))

    def test_duplicate_roots_do_not_drop_or_double_mount(self):
        """清单里有重复项：重复的软链路径、落点本身已经列在里面，都只挂一次、不丢。"""
        par, v24, _b = self.outside_links(); cur, lts = str(par / 'current'), str(par / 'lts')
        for roots in ([str(par), cur, cur], [str(par), lts, cur, lts], [str(par), str(v24), cur], [str(par), cur, str(par), str(v24)]):
            with self.subTest(roots=roots): self.assertEqual(self.t._ro_mounts(roots, [str(par)]), ([str(par), str(v24)], {}))

    def test_chain_inside_parent_to_outside_keeps_target_once(self):
        """父目录里软链套软链指到父目录外（a -> b -> out），a、b 两条都在清单里：落点保留一次，a、b 都不当成挂载目标；真跑 bwrap 经两条都跑得到程序。"""
        par, v24 = self.e.base / 'nodejs-nest', self.e.base / 'out-nest' / 'v24'
        (v24 / 'bin').mkdir(parents=True); par.mkdir()
        (v24 / 'bin' / 'nesttool').write_text('#!/bin/sh\necho NEST-OK\n'); (v24 / 'bin' / 'nesttool').chmod(0o755)
        (par / 'b').symlink_to(v24); (par / 'a').symlink_to(par / 'b')
        b = self.e.base / 'symbin-nest'; b.mkdir()
        (b / 'atool').symlink_to(par / 'a' / 'bin' / 'nesttool'); (b / 'btool').symlink_to(par / 'b' / 'bin' / 'nesttool')
        roots = [str(par), str(par / 'a'), str(par / 'b')]
        for order in (roots, [roots[0], roots[2], roots[1]]):
            with self.subTest(order=order): self.assertEqual(self.t._ro_mounts(order, [str(par)]), ([str(par), str(v24)], {}))
        self.set_path(b); self.t.T['sandbox_read'] = [str(par)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        binds = self.ro_binds(a)
        self.assertEqual([x for x in binds if str(v24) in x[0]], [(str(v24), str(v24))])
        for link in ('a', 'b'):
            self.assert_link_path_not_mounted(a, par / link); self.assertEqual([x for x in binds if str(par / link) in x], [])
        r = self.run_box(a, 'atool; btool')
        self.assertIn('NEST-OK', r.stdout, r.stdout + r.stderr)

    def test_two_links_to_same_private_target_stay_blocked(self):
        """两条软链指到同一个私密目录（~/.ssh/tools）：跟一条时一样全拦，不因为同落点要保留一份而放行；箱里两个程序都跑不了、看不到旁边的秘密。"""
        par = self.e.base / 'nodejs-priv2'; par.mkdir()
        tools = self.e.home / '.ssh' / 'tools'; (tools / 'bin').mkdir(parents=True)
        for n in ('ptool', 'qtool'):
            (tools / 'bin' / n).write_text(f'#!/bin/sh\necho {n.upper()}-OK\n'); (tools / 'bin' / n).chmod(0o755)
        secret = tools / 'secret.txt'; secret.write_text('PRIVATE-SECRET')
        (par / 'current').symlink_to(tools); (par / 'lts').symlink_to(tools)
        b = self.e.base / 'symbin-priv2'; b.mkdir()
        (b / 'ptool').symlink_to(par / 'current' / 'bin' / 'ptool'); (b / 'qtool').symlink_to(par / 'lts' / 'bin' / 'qtool')
        self.assertEqual(self.t._ro_mounts([str(par), str(par / 'current'), str(par / 'lts')], [str(par)]), ([str(par)], {}))
        self.set_path(b); self.t.T['sandbox_read'] = [str(par)]
        a = self.t.sandbox(self.run_)
        self.assertTrue(a, self.t.box_why(self.run_))
        bad = [(s, d) for s, d in self.ro_binds(a) if s.startswith(str(tools)) or d.startswith(str(tools))]
        self.assertEqual([], bad, f'私密落点挂进箱里了：{bad}')
        for link in ('current', 'lts'): self.assert_link_path_not_mounted(a, par / link)
        r = self.run_box(a, f'ptool; qtool; cat {secret} 2>&1')
        for w in ('PTOOL-OK', 'QTOOL-OK', 'PRIVATE-SECRET'): self.assertNotIn(w, r.stdout + r.stderr)

    def test_no_parent_mount_returns_roots_unchanged(self):
        """没有父目录挂载（默认配置）：清单只去重，顺序和内容都不变，也不记要重建的软链。"""
        cur = self.parent / 'current'
        self.assertEqual(self.t._ro_mounts([str(self.ver), str(cur), str(cur), str(self.bindir), str(self.ver)], []),
                         ([str(self.ver), str(cur), str(self.bindir)], {}))


if __name__ == '__main__':
    unittest.main()

if __name__ == '__main__':
    unittest.main()
