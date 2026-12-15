"""acc-agyhang3 短复验回放：公开仓库发帖“看不清正文就不放”的误伤和漏拦。

主幕僚 2026-12-15 裁定：只认字面文字、定界符加引号且直接喂给 gh 的 heredoc、这条命令开始前就在的普通正文文件；
其余一律拒并提示两步走。bash -c、eval 包着整条 gh 的不追。这是防手滑，不是安全边界。
本文件只写验收中实际走到的红样本：允许 cd 的两步走在 home 写法下误拦；显式 GET 的 gh api 读命令误拦；
同一条命令里 gh 自己用重定向改写正文文件漏拦；私有仓库在 git worktree 里不带 -R 时误拦。

Input:  test_accept_flow 的临时实例；git_guard 钩子边界
Output: unittest 结果；当前实现下应按设计意图红出具体场景
Pos:    验收人补写的回放样本，不改产品代码；边界说明见 docs/boundary.md
"""
import json
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from test_public_post_guard import CLEAN, COLLEAGUE, GROUP, OWNER  # noqa: E402


class PublicPostRecheckTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        cfg = self.e.inst / 'config.json'
        d = json.loads(cfg.read_text(encoding='utf-8'))
        d['owner_name'] = OWNER
        cfg.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        (self.e.inst / 'state').mkdir(exist_ok=True)
        (self.e.inst / 'state' / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')

    def hook(self, command, cwd):
        env = self.e.clean_env(FCB_OWNER='1')
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd)}, ensure_ascii=False)
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'git_guard.py')], input=inp, capture_output=True, text=True,
                              env=env, cwd=str(cwd), timeout=30)

    def visibility(self, value):
        (self.e.inst / 'state' / 'gh-visibility.json').write_text(json.dumps(value), encoding='utf-8')

    def test_cd_home_in_the_second_step_is_not_part_of_the_post_body(self):
        """两步走的第二步允许 cd：cd 到的目录（哪怕写成 ~/…）不是发出去的正文，不能按私人路径误拦。"""
        repo = self.e.home / 'work' / 'repo'
        repo.mkdir(parents=True, exist_ok=True)
        (repo / 'body.md').write_text(CLEAN + '\n', encoding='utf-8')
        cmd = 'cd ~/work/repo && gh issue create -R acme/widgets --title t --body-file body.md'
        r = self.hook(cmd, self.e.work)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_explicit_get_api_with_shell_variables_is_a_read_command(self):
        """gh api 显式 GET 是读命令：endpoint 或查询值里的 shell 变量不是发帖正文，不该按“看不清正文”拦。"""
        for cmd in ('gh api repos/acme/widgets/issues/$N -X GET',
                    'gh api repos/acme/widgets/issues/$N --method GET',
                    'gh api repos/acme/widgets/issues/$N -XGET',
                    'gh api repos/acme/widgets/issues -X GET -f since="$SINCE"'):
            with self.subTest(cmd=cmd):
                r = self.hook(cmd, self.e.work)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_gh_output_redirect_rewriting_the_body_file_is_unclear(self):
        """正文文件即使在命令开始前存在，同一条命令里又被 gh 的输出重定向改写，发出去的就不是钩子在磁盘上看到的那份：应拒。"""
        repo = self.e.work / 'repo'
        repo.mkdir(parents=True, exist_ok=True)
        (repo / 'body.md').write_text(CLEAN + '\n', encoding='utf-8')
        post = 'gh issue create -R acme/widgets --title t --body-file body.md'
        for cmd in ('gh issue view 1 -R acme/widgets --json body -q .body > body.md && ' + post,
                    'gh api repos/acme/widgets/issues/1 --jq .body > body.md && ' + post,
                    'gh issue view 1 -R acme/widgets --json body -q .body >> body.md && ' + post):
            with self.subTest(cmd=cmd):
                r = self.hook(cmd, repo)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn('看不清', r.stderr, r.stderr)
                self.assertIn('先单独一条命令把正文写进文件', r.stderr, r.stderr)

    def test_stale_private_visibility_cache_counts_as_unknown(self):
        """可见性缓存按服务侧约定只留 6 小时：过期的 private 不能继续把仓库当私有，否则仓库后来转公开后发帖完全不拦。"""
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': 1}})
        cmd = 'gh issue create -R acme/widgets --title t --body "$(cat body.md)"'
        r = self.hook(cmd, self.e.work)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('看不清', r.stderr, r.stderr)

    def test_private_repo_is_honored_inside_a_git_worktree_without_repo_flag(self):
        """任务的实际工作树里 .git 是文件：沿 gitdir/commondir 仍能找到主仓库 config；缓存已记 private 时不带 -R 也不该按公开拦。"""
        base = self.e.work / 'worktree-case'
        main = base / 'main'
        gitdir = main / '.git'
        wtgit = gitdir / 'worktrees' / 'wt'
        wt = base / 'wt'
        wtgit.mkdir(parents=True, exist_ok=True)
        wt.mkdir(parents=True, exist_ok=True)
        (gitdir / 'config').write_text('[remote "origin"]\n\turl = git@github.com:acme/widgets.git\n', encoding='utf-8')
        (wtgit / 'commondir').write_text('../..\n', encoding='utf-8')
        (wt / '.git').write_text('gitdir: ' + str(wtgit) + '\n', encoding='utf-8')
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': time.time()}})
        cmd = 'gh issue create --title t --body ' + json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False)
        r = self.hook(cmd, wt)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
