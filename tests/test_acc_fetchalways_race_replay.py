"""验收回放：取仓库途中把 _ext 换成软链，服务不能把侧车标记写到 _ext 外。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：边取边换不能让服务写到 _ext 外面；取失败暂存要清干净。
"""
import json
import os
import subprocess
import threading
import time
import unittest
from pathlib import Path

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fetchrepo import FetchAlwaysBase  # noqa: E402


class FetchAlwaysSwapDuringCloneReplayTest(FetchAlwaysBase):
    """任务里的智能体可以在发 fetch 前埋伏一个并发动作；服务克隆期间 _ext 被换成软链时也要失败关闭。"""

    def slow_mirror(self):
        # 真用户的仓库网络延时天然给竞态留窗口；这里让本地镜像的 clone 慢一点，稳定复现同一个窗口。
        self.fake_git.write_text(fr'''#!/usr/bin/env python3
import os, re, sys, time
REAL = {self.real_git!r}
ROOT = {str(self.mirror_root)!r}
args = []
for a in sys.argv[1:]:
    if a == 'https://github.com/other/lib.git': time.sleep(0.35)
    m = re.fullmatch(r"https://((?:github|codeup\.aliyun)\.com)/(.+?)(?:\.git)?/?", a)
    if m:
        p = os.path.join(ROOT, m.group(1), m.group(2) + '.git')
        if os.path.isdir(p): a = p
    args.append(a)
os.execv(REAL, [REAL] + args)
''', encoding='utf-8')
        self.fake_git.chmod(0o755)

    def swap_ext_while_cloning(self, task, landing):
        ext = Path(task['worktree']) / '_ext'
        moved = Path(task['worktree']) / '_ext-moved'
        def worker():
            try:
                time.sleep(0.08)
                subprocess.run(['chmod', '-R', 'u+w', str(ext)], check=False, capture_output=True)
                os.rename(ext, moved)
                landing.mkdir(exist_ok=True)
                ext.symlink_to(landing)
                worker.done = True
            except Exception as e:
                worker.error = e
        worker.done, worker.error = False, None
        th = threading.Thread(target=worker)
        th.start()
        th.worker = worker
        return th

    def test_ext_swapped_during_update_never_writes_marker_outside_ext(self):
        self.slow_mirror()
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        ext = Path(task['worktree']) / '_ext'
        self.assertTrue((ext / 'lib' / 'a.txt').exists(), '预备条件：第一次已经取到')

        landing = Path(task['worktree']) / 'landing'
        landing.mkdir()
        victim = landing / '.lib.yonty-fetch.json'
        victim.write_text('keep\n', encoding='utf-8')
        th = self.swap_ext_while_cloning(task, landing)
        try:
            try:
                out = self.task_fetch(task, 'https://github.com/other/lib.git')
            except Exception as e:
                out = {'err': str(e)}   # 真服务的发件箱会把同一异常收成 err；这里同步调用先接住，继续核副作用
        finally:
            th.join()
        self.assertIn('err', out, out)
        self.assertTrue(getattr(th.worker, 'done', False), f'预备条件：竞态替换要真的发生：{getattr(th.worker, "error", None)!r}')
        self.assertTrue(ext.is_symlink(), '预备条件：_ext 已经换成软链')
        self.assertTrue(victim.exists(), '_ext 外原有文件被服务的原子替换覆盖、随后又被收尾删掉：边取边换让服务写/删到了 _ext 外')
        self.assertEqual(victim.read_text(encoding='utf-8'), 'keep\n', '_ext 外原有文件的内容被服务改掉')
        self.assertFalse(list((self.e.inst / 'state' / 'fetch-stage').glob('*')), '暂存目录要清干净')


if __name__ == '__main__':
    unittest.main()
