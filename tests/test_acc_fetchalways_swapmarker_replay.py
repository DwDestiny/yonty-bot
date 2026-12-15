"""验收回放：更新已取副本时，任务在换进去那一刻捣坏侧车标记，失败也必须留住旧的只读副本。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：边取边换不能让服务写/删到 _ext 外；
        取失败时旧的只读副本还在，暂存目录清干净。换进去那一刻的破坏不能只报占用却已经把新副本换进去。
"""
import json
import os
import threading
import time
import unittest
from pathlib import Path

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fetchrepo import FetchAlwaysBase, git  # noqa: E402


class FetchAlwaysSwapMarkerRaceReplayTest(FetchAlwaysBase):
    """克隆窗口里把有效侧车标记换成同名非空目录：服务可以失败，但失败时旧副本和旧标记都要原样留下。"""

    def slow_mirror(self):
        # 真实网络仓库天然有这个窗口；本地镜像让 clone 慢一点，稳定踩在“已经验过旧标记、还没换进去”的窗口。
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys, time
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
for a in sys.argv[1:]:
    if a == 'https://github.com/other/lib.git' and 'clone' in sys.argv[1:]: time.sleep(0.5)
    m = re.fullmatch(r"https://((?:github|codeup\.aliyun)\.com)/(.+?)(?:\.git)?/?", a)
    if m:
        p = os.path.join(ROOT, m.group(1), m.group(2) + '.git')
        if os.path.isdir(p): a = p
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)

    def test_marker_swapped_at_the_swap_moment_keeps_the_old_copy_on_failure(self):
        self.slow_mirror()
        bare = self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        ext = Path(task['worktree']) / '_ext'
        dest, mark = ext / 'lib', ext / '.lib.yonty-fetch.json'
        self.assertEqual((dest / 'a.txt').read_text(encoding='utf-8'), 'main\n', '预备条件：第一次已经取到旧内容')
        self.assertTrue(mark.is_file(), '预备条件：旧副本有有效侧车标记')

        work = self.e.base / 'remote-edit'
        git('clone', '-q', str(bare), str(work))
        git('-C', str(work), 'config', 'user.email', 't@t')
        git('-C', str(work), 'config', 'user.name', 't')
        (work / 'a.txt').write_text('new-remote\n', encoding='utf-8')
        git('-C', str(work), 'add', '.')
        git('-C', str(work), 'commit', '-qm', 'new')
        git('-C', str(work), 'push', '-q', 'origin', 'main')

        def attack():
            try:
                time.sleep(0.15)
                os.chmod(ext, 0o700)
                if mark.exists() or mark.is_symlink(): mark.rename(ext / 'marker-moved')
                mark.mkdir()
                (mark / 'x').write_text('x', encoding='utf-8')
                attack.done = True
            except Exception as e:
                attack.error = e
        attack.done, attack.error = False, None
        th = threading.Thread(target=attack)
        th.start()
        try:
            try:
                out = self.task_fetch(task, 'https://github.com/other/lib.git')
            except Exception as e:
                out = {'err': str(e)}   # 真服务的发件箱会把同一异常收成 err；这里同步调用先接住，继续核副作用
        finally:
            th.join()
        self.assertTrue(attack.done, f'预备条件：换进去那一刻的破坏要真的发生：{attack.error!r}')

        content = (dest / 'a.txt').read_text(encoding='utf-8') if (dest / 'a.txt').exists() else ''
        if 'err' in out:
            self.assertEqual(content, 'main\n', f'取失败时旧的只读副本要原样还在，不能已换成新副本：{out!r}')
            self.assertTrue(mark.is_file(), f'取失败时旧副本的侧车标记也要还在：{out!r}')
        else:
            self.assertIn('ok', out, out)
            self.assertEqual(content, 'new-remote\n', '回报成功时写进正文的和取到的要是同一份新副本')
            self.assertTrue(mark.is_file(), '回报成功时新副本要带自己的侧车标记')
            try:
                got = json.loads(mark.read_text(encoding='utf-8'))
            except Exception:
                got = {}
            self.assertEqual(got.get('version'), 1, '回报成功时侧车标记要有效')
        self.assertFalse(list((self.e.inst / 'state' / 'fetch-stage').glob('*')), '暂存目录要清干净')


if __name__ == '__main__':
    unittest.main()
