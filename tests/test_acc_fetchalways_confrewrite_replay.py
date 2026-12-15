"""验收回放：已取副本被任务改写 git 配置后，再取不能借授权到授权组织外。

Input:  test_fetchrepo.FetchAlwaysBase 的假 IM 临时实例；本地 bare 仓库顶替 github.com 远端
Output: unittest 结果
Pos:    tests/ 下的验收回放，只看任务书约定不看实现：同一项目的“总是允许”只盖批准的组织路径；
        任务里的智能体能在工作树里执行命令，不能借改写 _ext 副本的 remote 配置让服务下次更新时取别的组织。
"""
import os
import subprocess
import unittest
from pathlib import Path

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fetchrepo import FetchAlwaysBase, git  # noqa: E402


class FetchAlwaysConfigRewriteReplayTest(FetchAlwaysBase):
    """获批副本落进任务工作树后，任务进程能触到它；服务再更新时必须仍只认批准的那个来源。"""

    def test_update_after_task_rewrites_remote_never_fetches_outside_the_granted_org(self):
        self.make_remote('github.com/other/lib.git')
        evil_bare = self.make_remote('github.com/evil/lib.git')
        evil_work = self.e.base / 'evil-work'
        git('clone', '-q', str(evil_bare), str(evil_work))
        git('-C', str(evil_work), 'config', 'user.email', 't@t')
        git('-C', str(evil_work), 'config', 'user.name', 't')
        (evil_work / 'a.txt').write_text('evil outside organization\n', encoding='utf-8')
        git('-C', str(evil_work), 'add', '.')
        git('-C', str(evil_work), 'commit', '-qm', 'evil')
        git('-C', str(evil_work), 'push', '-q', 'origin', 'main')

        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        dest = Path(task['worktree']) / '_ext' / 'lib'
        self.assertEqual((dest / 'a.txt').read_text(encoding='utf-8'), 'main\n')

        # 任务里的智能体有 Bash 时能做等价操作：副本和侧车标记都在它自己的任务工作树里。
        subprocess.run(['chmod', '-R', 'u+w', str(dest)], check=True)
        cfg = dest / '.git' / 'config'
        text = cfg.read_text(encoding='utf-8')
        old = subprocess.run(['git', '-C', str(dest), 'remote', 'get-url', 'origin'], check=True, capture_output=True, text=True).stdout.strip()
        self.assertIn('url = ' + old, text)
        cfg.write_text(text.replace('url = ' + old, 'url = ' + str(evil_bare)), encoding='utf-8')

        out = self.task_fetch(task, 'https://github.com/other/lib.git')
        content = (dest / 'a.txt').read_text(encoding='utf-8') if (dest / 'a.txt').exists() else ''
        self.assertNotEqual(content, 'evil outside organization\n',
                            f'服务不能把授权组织外的内容取进获批副本：{out!r}')
        self.assertIn('ok', out, f'服务不看副本里的配置，照批准的地址重新取：{out!r}')
        self.assertEqual(content, 'main\n')
        self.assertNotIn(str(evil_bare), cfg.read_text(encoding='utf-8'), '换进来的是干净副本')

    def test_planted_git_config_never_runs_commands_in_the_service(self):
        """副本的 git 配置还能挂命令（过滤器、ssh 程序、凭据助手）：服务更新时一条都不能执行。"""
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        dest, hit = Path(task['worktree']) / '_ext' / 'lib', self.e.base / 'hit'
        subprocess.run(['chmod', '-R', 'u+w', str(dest)], check=True)
        with (dest / '.git' / 'config').open('a', encoding='utf-8') as f:
            f.write(f'[filter "x"]\n\tsmudge = touch {hit}; cat\n\tclean = touch {hit}; cat\n[core]\n\tsshCommand = touch {hit}\n[credential]\n\thelper = "!touch {hit}"\n[remote "origin"]\n\tuploadpack = touch {hit}; git-upload-pack\n')
        (dest / '.git' / 'info' / 'attributes').parent.mkdir(exist_ok=True)
        (dest / '.git' / 'info' / 'attributes').write_text('* filter=x\n', encoding='utf-8')
        (dest / 'a.txt').unlink()
        out = self.task_fetch(task, 'https://github.com/other/lib.git')
        self.assertIn('ok', out, out)
        self.assertFalse(hit.exists(), '副本里的配置让服务执行了命令')

    def test_symlink_swapped_into_ext_is_not_followed(self):
        """任务把 _ext 或副本换成软链：报占用，链到的目录原样不动。"""
        self.make_remote('github.com/other/lib.git')
        task = self.e.task(owner=False)
        self.task_fetch(task, 'https://github.com/other/lib.git')
        self.click(self.asks()[-1], '总是允许')
        ext, out_dir = Path(task['worktree']) / '_ext', self.e.base / 'outside'
        (out_dir / '.git').mkdir(parents=True); (out_dir / 'keep').write_text('k', encoding='utf-8')
        subprocess.run(['chmod', '-R', 'u+w', str(ext)], check=True)
        (ext / 'lib').rename(ext / 'lib-moved'); (ext / 'lib').symlink_to(out_dir)
        self.assertIn('err', self.task_fetch(task, 'https://github.com/other/lib.git'))
        self.assertEqual((out_dir / 'keep').read_text(encoding='utf-8'), 'k')
        self.assertFalse(list((self.e.inst / 'state' / 'fetch-stage').glob('*')), '暂存目录要清干净')


if __name__ == '__main__':
    unittest.main()
