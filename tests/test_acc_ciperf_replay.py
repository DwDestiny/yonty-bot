"""验收回放（ciperf-acc）：PATH 软链工具的链路后段改指后，同一个进程里再搭的沙箱要让新程序连它的安装前缀一起能用。

任务书「重点」：服务不重启，bin/foo -> 中间链 mid/foo -> 真程序 A 跑一次；mid/foo 改指真程序 B（PATH 目录本身不变）再跑一次；
再把 PATH 目录里的链改指 C。约定 1：中间经过的软链只放回这一环，不把整级中间目录带进箱。
ctl 的假模型不真执行命令，所以走服务跑验证命令的那条路（run_verify）：定时运行的验证命令和运行在同一个沙箱里。

Input:  test_accept_flow.Inst 生成的临时实例；真 bwrap
Output: unittest 结果
Pos:    tests/ 下的验收回放，可反复跑
"""
import json, os, shutil, sys, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402


@unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
class PathLinkTailRepointed(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self)
        self.t, self.h = self.e.t, self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        self.scope = d / 'scope.json'
        self.scope.write_text(json.dumps({'read': [str(self.e.work / 'secret')], 'tools': ['Bash'], 'actions': []}))
        x = self.x = self.e.base / 'x'
        for p in ('bin', 'etc/alternatives', 'usr/bin', 'opt/b/bin', 'opt/c/bin', 'usr/lib', 'opt/b/lib', 'opt/c/lib'): (x / p).mkdir(parents=True)
        for name, exe, lib in (('A', x / 'usr/bin/fooA', x / 'usr/lib/ver'), ('B', x / 'opt/b/bin/fooB', x / 'opt/b/lib/ver'),
                               ('C', x / 'opt/c/bin/fooC', x / 'opt/c/lib/ver')):
            exe.write_text('#!/bin/sh\necho "TOOL=' + name + '"\n[ -f "' + str(lib) + '" ] && echo "' + name + '-PREFIX-OK" || echo "' + name + '-PREFIX-MISSING"\n')
            exe.chmod(0o755); lib.write_text('1')
        (x / 'etc/alternatives/decoy').write_text('ALT-DECOY')
        os.symlink(x / 'usr/bin/fooA', x / 'etc/alternatives/foo')   # 中间链：alternatives 的形状
        os.symlink(x / 'etc/alternatives/foo', x / 'bin/foo')         # PATH 目录里的链
        os.environ['PATH'] = f"{x / 'bin'}:{os.environ['PATH']}"

    def box_out(self, cmd):
        r = self.e.task(owner=False, schedule='proj#S1', scope=str(self.scope), thing='定时-proj#S1')
        self.t.make_worktree(r)
        v = self.t.run_verify(self.t.load(r['id']), cmd + '; echo .')   # 末尾补一句必成的：ls 报缺路径的退出码不算验证没过
        self.assertEqual('ok', v.kind, v[1])   # 命令要真在箱里跑成：被护栏拦下、沙箱没搭成都不算
        return v[1]

    def test_tail_repointed_then_path_dir_link_repointed(self):
        x = self.x
        cmd = f'foo; ls -d {x}/usr {x}/opt/b {x}/opt/c 2>&1'
        out = self.box_out(cmd)
        self.assertIn('TOOL=A', out); self.assertIn('A-PREFIX-OK', out)
        mid = x / 'etc/alternatives/foo'; mid.unlink(); os.symlink(x / 'opt/b/bin/fooB', mid)   # 后段改指 B，PATH 目录本身不动
        out = self.box_out(cmd)
        self.assertIn('TOOL=B', out)
        self.assertIn(f'{x}/opt/b\n', out, '链路后段改指后，新程序所在的安装前缀没放回箱里，新程序只能跑到一半')
        self.assertNotIn(f'{x}/usr\n', out, '改指走了，旧程序的安装前缀还留在箱里')
        first = x / 'bin/foo'; first.unlink(); os.symlink(x / 'opt/c/bin/fooC', first)          # PATH 目录里的链改指 C
        out = self.box_out(cmd)
        self.assertIn('TOOL=C', out); self.assertIn('C-PREFIX-OK', out); self.assertNotIn(f'{x}/opt/b\n', out)

    def test_intermediate_dir_is_not_brought_in_whole(self):
        x = self.x
        out = self.box_out(f'ls {x}/etc/alternatives; cat {x}/etc/alternatives/decoy 2>&1')
        self.assertEqual(['foo'], out.splitlines()[0].split(), '中间目录整级放回了：同目录里别的文件在箱里看得到')
        self.assertNotIn('ALT-DECOY', out, '中间目录整级放回了：同目录里别的文件在箱里读得到')


if __name__ == '__main__':
    unittest.main()
