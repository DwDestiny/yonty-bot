"""acc-agyhang5 短复验回放：公开仓库发帖护栏这一轮新走到的漏拦。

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


class PublicPostRecheckRound5Test(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        cfg = self.e.inst / 'config.json'
        d = json.loads(cfg.read_text(encoding='utf-8'))
        d['owner_name'] = OWNER
        cfg.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        (self.e.inst / 'state').mkdir(exist_ok=True)
        (self.e.inst / 'state' / 'private-names.json').write_text(json.dumps({'people': [COLLEAGUE], 'groups': [GROUP]}, ensure_ascii=False), encoding='utf-8')
        self.repo = self.e.work / 'repo'
        (self.repo / '.git').mkdir(parents=True)
        (self.repo / '.git' / 'config').write_text('[remote "origin"]\n\turl = git@github.com:acme/private.git\n', encoding='utf-8')
        self.visibility({'acme/private': {'visibility': 'private', 'at': time.time()}})

    def hook(self, command, cwd=None):
        env = self.e.clean_env(FCB_OWNER='1')
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd or self.repo)}, ensure_ascii=False)
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'git_guard.py')], input=inp, capture_output=True, text=True,
                              env=env, cwd=str(cwd or self.repo), timeout=30)

    def visibility(self, value):
        (self.e.inst / 'state' / 'gh-visibility.json').write_text(json.dumps(value), encoding='utf-8')

    def test_concatenated_short_repo_flag_selects_the_target_repo(self):
        """gh 的短选项粘连写法 -Rowner/repo 也选目标仓库（app/hooks/irreversible_gate.py 已按这种写法认）：在私有仓库目录里发帖到公开仓库，仍要扫正文。"""
        cmd = 'gh issue create -Racme/widgets --title t --body ' + json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False)
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('同事', r.stderr, r.stderr)

    def test_plain_heredoc_tab_indented_line_is_not_the_shell_terminator(self):
        """<<'EOF'（不是 <<-）时，行首带 tab 的 EOF 不是 shell 的结束标记，后面的行仍是正文；不能只扫到伪终止行就放。"""
        body = CLEAN + '\n\tEOF\n' + CLEAN + ' 报告人 ' + COLLEAGUE + '\nEOF'
        cmd = "gh issue create -R acme/widgets --title t --body-file - <<'EOF'\n" + body
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('同事', r.stderr, r.stderr)

    def test_common_time_and_timeout_prefixes_still_run_gh_directly(self):
        """time、timeout 包在前面不是 bash -c/eval 那种“把命令文字交给别的程序”：gh 仍按原参数直接执行，正文仍要扫。"""
        post = 'gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False)
        for cmd in ('time ' + post, 'timeout 20 ' + post):
            with self.subTest(cmd=cmd.split()[0]):
                r = self.hook(cmd)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn('同事', r.stderr, r.stderr)

    def test_read_only_pr_diff_before_body_file_is_not_a_rewrite(self):
        """gh pr diff 是看合并请求，不换掉磁盘上的正文文件；两步走的第二步陪着这种只读 gh 不该按“还有别的命令”误拦。"""
        (self.repo / 'clean.md').write_text(CLEAN + '\n', encoding='utf-8')
        cmd = 'gh pr diff 1 -R acme/widgets && gh issue create -R acme/widgets --title t --body-file clean.md'
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_task_start_visibility_refresh_covers_the_upstream_gh_posts_to(self):
        """gh 没写 -R 时有 upstream 按 upstream 判；开工刷新只缓存 origin 的话，私有 upstream 仍会被钩子按公开误拦。"""
        with open(self.repo / '.git' / 'config', 'a', encoding='utf-8') as f:
            f.write('[remote "upstream"]\n\turl = git@github.com:acme/private-upstream.git\n')
        cache = self.e.inst / 'state' / 'gh-visibility.json'
        cache.unlink()
        bindir = self.e.work / 'ghbin'
        bindir.mkdir(exist_ok=True)
        gh = bindir / 'gh'
        gh.write_text('#!' + sys.executable + '\nimport json\nprint(json.dumps({"visibility": "PRIVATE"}))\n', encoding='utf-8')
        gh.chmod(0o755)
        old_path = os.environ['PATH']
        os.environ['PATH'] = str(bindir) + os.pathsep + old_path
        self.addCleanup(os.environ.__setitem__, 'PATH', old_path)
        self.e.t.refresh_visibility(str(self.repo))
        cmd = 'gh issue create --title t --body ' + json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False)
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
