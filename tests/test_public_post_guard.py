"""主控替主人在公开仓库发帖（提 issue、发评论、建合并请求、写接口）时，正文不许带实例的私人信息：git_guard 钩子硬拦。

Input:  test_accept_flow 的临时实例；config.json 的 owner_name、state/private-names.json（服务记下的同事和群的名字）、
        state/gh-visibility.json（服务缓存的 gh repo view --json visibility 结果）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的；钩子只读缓存、不起子进程，判不出可见性按公开算
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

OWNER, COLLEAGUE, GROUP = '赵四海', '钱一二', '火星项目排期群'
CLEAN = '构建在 {platform} 上失败：见 {issue}，请主人看一下。'.format(platform='Linux', issue='#12')


class PublicPostGuardTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        self.cfg = self.e.inst / 'config.json'
        d = json.loads(self.cfg.read_text(encoding='utf-8'))
        d['owner_name'] = OWNER
        self.cfg.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        self.state = self.e.inst / 'state'
        self.names({'people': [COLLEAGUE, '主人', 'a'], 'groups': [GROUP]})   # “主人”和单字不算私人名字
        self.repo = self.e.work / 'repo'
        self.repo.mkdir(parents=True, exist_ok=True)

    def names(self, value): (self.state / 'private-names.json').write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    def visibility(self, value): (self.state / 'gh-visibility.json').write_text(json.dumps(value), encoding='utf-8')
    def hook(self, command, cwd=None):
        env = self.e.clean_env(FCB_OWNER='1')
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd or self.repo)})
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'git_guard.py')], input=inp, capture_output=True, text=True,
                              env=env, cwd=str(cwd or self.repo), timeout=30)

    def test_public_post_with_private_info_is_denied_and_placeholders_pass(self):
        base = 'gh issue create -R acme/widgets --title "构建失败" --body {body}'
        bad = [
            ('主人真名', CLEAN + ' 由 ' + OWNER + ' 提出'),
            ('同事真名', CLEAN + ' 报告人 ' + COLLEAGUE),
            ('群名', CLEAN + ' 出自 ' + GROUP),
            ('飞书 ID', CLEAN + ' 发信人 ou_8f2c1b4d6e90a7c1'),
            ('群 ID', CLEAN + ' oc_1a2b3c4d5e6f7a8b'),
            ('私人路径', CLEAN + ' 日志在 /home/ubuntu/work/notes/build.log'),
            ('私人路径', CLEAN + ' 日志在 ~/notes/build.log'),
        ]
        for what, body in bad:
            with self.subTest(what=what, body=body[:0]):
                r = self.hook(base.format(body=json.dumps(body, ensure_ascii=False)))
                self.assertEqual(r.returncode, 2, (what, r.stderr))
                self.assertIn(what, r.stderr, r.stderr)
                for secret in (OWNER, COLLEAGUE, GROUP, 'ou_8f2c', '/home/ubuntu'): self.assertNotIn(secret, r.stderr, '拦下的话不回显原话')
        for body in (CLEAN, '主人让同事在“一个群”里说的：见 #12。', '日志在 <家目录>/notes/build.log，发信人 <ID>。'):
            with self.subTest(body=body):
                r = self.hook(base.format(body=json.dumps(body, ensure_ascii=False)))
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_posting_command_is_checked_and_plain_reads_are_not(self):
        priv = json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False)
        for cmd in ('gh issue comment 12 --body ' + priv, 'gh pr create --title t --body ' + priv, 'gh pr comment 7 --body ' + priv,
                    'gh pr review 7 --comment --body ' + priv, 'gh issue edit 3 --body ' + priv,
                    'gh api repos/acme/widgets/issues -X POST -f title=t -f body=' + json.dumps(CLEAN + ' ' + GROUP, ensure_ascii=False),
                    'echo ok && gh issue create -R acme/widgets --title t --body ' + priv):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.hook(cmd).returncode, 2, self.hook(cmd).stderr)
        for cmd in ('gh issue view 12', 'gh pr view 7 --comments', 'gh api repos/acme/widgets/issues/12',
                    'gh repo view acme/widgets --json visibility', 'gh issue list --repo ' + OWNER + '/tools',
                    'git commit -m ' + priv, 'echo ' + priv):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.hook(cmd).returncode, 0, (cmd, self.hook(cmd).stderr))

    def test_body_file_content_is_checked_but_its_path_is_not_announced(self):
        f = self.e.work / 'notes' / 'body.md'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(CLEAN + '\n\n报告人 ' + COLLEAGUE + '\n', encoding='utf-8')
        r = self.hook('gh pr create -R acme/widgets --title t --body-file ' + str(f))
        self.assertEqual(r.returncode, 2, r.stderr); self.assertIn('同事', r.stderr)
        f.write_text(CLEAN + '\n', encoding='utf-8')
        r = self.hook('gh pr create -R acme/widgets --title t --body-file ' + str(f))
        self.assertEqual(r.returncode, 0, (r.stderr, '正文文件只看内容：路径本身不外发，不算私人路径'))

    def test_whole_command_is_checked_including_lines_after_the_first_and_heredoc_bodies(self):
        priv = CLEAN + ' 报告人 ' + COLLEAGUE
        for cmd in ('gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN, ensure_ascii=False) + '\n' + json.dumps(priv, ensure_ascii=False),
                    'gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN + '\n' + priv, ensure_ascii=False),
                    "gh issue create -R acme/widgets --title t --body-file - <<'EOF'\n" + priv + '\nEOF',
                    'gh pr comment 7 -R acme/widgets --body-file - <<EOF\n' + priv + '\nEOF\n'):
            with self.subTest(cmd=cmd[:60]):
                r = self.hook(cmd)
                self.assertEqual(r.returncode, 2, r.stderr); self.assertIn('同事', r.stderr)
        r = self.hook("gh issue create -R acme/widgets --title t --body-file - <<'EOF'\n" + CLEAN + '\nEOF')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_only_public_repos_are_checked_and_unknown_counts_as_public(self):
        cmd = 'gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN + ' ' + GROUP, ensure_ascii=False)
        self.assertEqual(self.hook(cmd).returncode, 2, '缓存里没有这个仓库：判不出按公开算')
        (self.state / 'gh-visibility.json').write_text('not json', encoding='utf-8')
        self.assertEqual(self.hook(cmd).returncode, 2, '缓存读不了：护栏按没跑成拦下')
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': 1}})
        self.assertEqual(self.hook(cmd).returncode, 0, '私有仓库不拦')
        self.visibility({'acme/widgets': {'visibility': 'internal', 'at': 1}})
        self.assertEqual(self.hook(cmd).returncode, 0, '企业内部仓库不拦')
        self.visibility({'acme/widgets': {'visibility': 'PUBLIC', 'at': 1}})
        self.assertEqual(self.hook(cmd).returncode, 2, '公开仓库拦')

    def test_repo_without_repo_flag_comes_from_the_git_remote(self):
        (self.repo / '.git').mkdir(exist_ok=True)
        (self.repo / '.git' / 'config').write_text('[remote "origin"]\n\turl = git@github.com:acme/widgets.git\n', encoding='utf-8')
        cmd = 'gh issue create --title t --body ' + json.dumps(CLEAN + ' ' + GROUP, ensure_ascii=False)
        self.assertEqual(self.hook(cmd).returncode, 2)
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': 1}})
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)


class VisibilityAndNamesTest(unittest.TestCase):
    """服务侧的两个写入：仓库可见性缓存（tasks.gh_visibility，经 _gh 查合并状态时顺带刷新）和真人、群的名字文件。钩子读的就是这两份。"""

    def setUp(self):
        self.e = A.Inst(self)
        self.t, self.b = self.e.t, self.e.b
        self.state = self.e.inst / 'state'

    def test_visibility_is_cached_and_private_repo_posts_are_not_checked(self):
        d = self.e.work / 'bin'
        d.mkdir(exist_ok=True)
        gh = d / 'gh'
        gh.write_text('#!' + sys.executable + '\nimport json\nprint(json.dumps({"visibility": "PRIVATE"}))\n', encoding='utf-8'); gh.chmod(0o755)
        old = os.environ['PATH']; os.environ['PATH'] = str(d) + os.pathsep + old; self.addCleanup(os.environ.__setitem__, 'PATH', old)
        self.assertEqual(self.t.gh_visibility('acme/widgets'), 'private')
        cache = json.loads((self.state / 'gh-visibility.json').read_text(encoding='utf-8'))
        self.assertEqual(cache['acme/widgets']['visibility'], 'private')
        gh.unlink()
        self.assertEqual(self.t.gh_visibility('acme/widgets'), 'private', '缓存还在：不再查')
        self.assertEqual(self.t.gh_visibility('../x'), ''); self.assertEqual(self.t.gh_visibility('no-such/repo'), '', '查不到返回空串，按公开算')
        env = self.e.clean_env(FCB_OWNER='1')
        inp = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN + ' 报告人 钱一二', ensure_ascii=False)}, 'cwd': str(self.e.work)})
        r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'git_guard.py')], input=inp, capture_output=True, text=True, env=env, cwd=str(self.e.work), timeout=30)
        self.assertEqual(r.returncode, 0, (r.stderr, '缓存里记着私有仓库：钩子不拦'))

    def test_names_are_remembered_once_for_the_guard(self):
        self.b.remember_private_name('groups', GROUP, GROUP, ' ')
        self.b.remember_private_name('people', COLLEAGUE)
        self.b.remember_private_name('people', COLLEAGUE)
        self.assertEqual(json.loads((self.state / 'private-names.json').read_text(encoding='utf-8')), {'people': [COLLEAGUE], 'groups': [GROUP]})


if __name__ == '__main__':
    unittest.main()
