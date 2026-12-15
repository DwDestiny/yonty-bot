"""验收回放：换进新副本的最后一步失败时，不能报失败却已经换成新副本、丢掉旧副本。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：换进去那一步的任何一步失败都要全部还原；
        结果只能是“成功且副本和标记都是新的”，或“失败且副本和标记都是旧的”。
"""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fetchrepo import FetchAlwaysBase, git  # noqa: E402


class FetchAlwaysSwapFinishFailureReplayTest(FetchAlwaysBase):
    """最后打开新副本做只读收尾时失败（例如 EMFILE/竞态）：旧副本和旧标记也必须还在。"""

    def test_open_failure_at_the_last_swap_step_rolls_back_to_the_old_copy(self):
        bare = self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        ext = Path(task['worktree']) / '_ext'
        dest, mark = ext / 'lib', ext / '.lib.yonty-fetch.json'
        old_text = (dest / 'a.txt').read_text(encoding='utf-8')
        old_mark = mark.read_text(encoding='utf-8')
        old_mark_inode = os.stat(mark).st_ino
        self.assertEqual(old_text, 'main\n', '预备条件：第一次已经取到旧副本')

        work = self.e.base / 'remote-edit'
        git('clone', '-q', str(bare), str(work))
        git('-C', str(work), 'config', 'user.email', 't@t')
        git('-C', str(work), 'config', 'user.name', 't')
        (work / 'a.txt').write_text('new-remote\n', encoding='utf-8')
        git('-C', str(work), 'add', '.')
        git('-C', str(work), 'commit', '-qm', 'new')
        git('-C', str(work), 'push', '-q', 'origin', 'main')

        real_open = os.open
        opens = []
        def flaky_open(path, flags, *args, **kw):
            # 第一次打开 lib 是挪开旧副本前补写权限；第二次才是换入后打开新副本收尾。只让第二次失败。
            if path == 'lib' and kw.get('dir_fd') is not None and flags & os.O_DIRECTORY:
                opens.append(path)
                if len(opens) == 2:
                    raise OSError(23, 'injected open failure at swap finish')
            return real_open(path, flags, *args, **kw)

        with mock.patch.object(os, 'open', flaky_open):
            try:
                out = self.task_fetch(task, 'https://github.com/other/lib.git')
            except Exception as e:
                out = {'err': str(e)}   # 真服务的发件箱会把异常收成 err；这里同步调用先接住，继续核副作用

        self.assertEqual(len(opens), 2, '预备条件：故障要真的注在换入后那次打开上')
        got_text = (dest / 'a.txt').read_text(encoding='utf-8') if (dest / 'a.txt').exists() else ''
        got_mark = mark.read_text(encoding='utf-8') if mark.is_file() else ''
        if 'err' in out:
            self.assertEqual(got_text, old_text, f'失败时旧副本要原样还在，不能已是新副本或丢失：{out!r}')
            self.assertEqual(got_mark, old_mark, f'失败时旧标记也要原样还在：{out!r}')
            self.assertEqual(os.stat(mark).st_ino if mark.is_file() else 0, old_mark_inode, '失败时要还是原来那个标记，不是新标记或丢失')
        else:
            self.assertIn('ok', out, out)
            self.assertEqual(got_text, 'new-remote\n', '回报成功时写进正文的和取到的要是同一份新副本')
            try: data = json.loads(got_mark)
            except Exception: data = {}
            self.assertEqual(data.get('version'), 1, '成功时新副本要带有效标记')
        self.assertFalse(list((self.e.inst / 'state' / 'fetch-stage').glob('*')), '暂存目录要清干净')


if __name__ == '__main__':
    unittest.main()
