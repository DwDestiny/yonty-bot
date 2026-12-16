"""主控替主人在公开仓库发帖（提 issue、发评论、建合并请求、写接口）时只认看得清正文的写法，看得清的正文不许带实例的私人信息：git_guard 钩子硬拦。

Input:  test_accept_flow 的临时实例；config.json 的 owner_name、state/private-names.json（服务记下的同事和群的名字）、
        state/gh-visibility.json（服务缓存的 gh repo view --json visibility 结果）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的；钩子只读缓存、不起子进程，判不出可见性按公开算。
        判法和词表在 wfpath.post_private_hits，tests/test_platforms.py 的 MrPublicPostGuardTest 验建合并请求那一条路（tasks.py mr）跟这里判得一样
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

OWNER, COLLEAGUE, GROUP = '赵四海', '钱一二', '火星项目排期群'
CLEAN = '构建在 {platform} 上失败：见 {issue}，请主人看一下。'.format(platform='Linux', issue='#12')
FEISHU, GROUP_ID = 'ou' + '_8f2c1b4d6e90a7c1', 'oc' + '_1a2b3c4d5e6f7a8b'   # 假 ID 和家目录的样子拼出来写（照 test_repo_docs 的办法），免得这个文件被仓库的真实 ID、实例数据扫描扫到
PRIVATE_LOG = '/home' + '/ubuntu/work/notes/build.log'
UNCLEAR, HOW = '看不清', '先单独一条命令把正文写进文件'   # 拒绝的话说清哪一点看不清、怎么分两步做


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
            ('飞书 ID', CLEAN + ' 发信人 ' + FEISHU),
            ('群 ID', CLEAN + ' ' + GROUP_ID),
            ('私人路径', CLEAN + ' 日志在 ' + PRIVATE_LOG),
            ('私人路径', CLEAN + ' 日志在 ~/notes/build.log'),
        ]
        for what, body in bad:
            with self.subTest(what=what, body=body[:0]):
                r = self.hook(base.format(body=json.dumps(body, ensure_ascii=False)))
                self.assertEqual(r.returncode, 2, (what, r.stderr))
                self.assertIn(what, r.stderr, r.stderr)
                for secret in (OWNER, COLLEAGUE, GROUP, FEISHU[:6], '/home' + '/ubuntu'): self.assertNotIn(secret, r.stderr, '拦下的话不回显原话')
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

    def assert_unclear(self, cmd):
        """看不清正文的写法：拒，说清哪一点看不清、怎么分两步做；不回显原话。"""
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 2, (cmd, r.stderr)); self.assertIn(UNCLEAR, r.stderr, r.stderr); self.assertIn(HOW, r.stderr, r.stderr)
        for secret in (OWNER, COLLEAGUE, GROUP, FEISHU, PRIVATE_LOG): self.assertNotIn(secret, r.stderr, '拦下的话不回显原话')

    def test_body_file_is_read_when_it_existed_before_and_only_cd_and_gh_accompany_it(self):
        """正文文件（--body-file、--input、-F 键=@文件）是这条命令开始前就在的普通文件才看得到：上一步单独一条命令把正文写进去，这一步只有 gh（可以有 cd）。
        同一条命令里除了 cd、gh 还有别的命令（cat > 生成、cp、ln、dd、rsync 转生成，哪怕只是 echo）又用了正文文件，一律拒，不去猜文件被改成了什么。"""
        d = self.e.work / 'notes'; d.mkdir(exist_ok=True)
        src, out = d / 'src.md', d / 'out.md'
        priv, clean = CLEAN + '\n\n报告人 ' + COLLEAGUE + '\n', CLEAN + '\n'
        S, O = str(src), str(out)
        issue, api = 'gh issue create -R acme/widgets --title t', 'gh api repos/acme/widgets/issues -X POST -f title=t'
        src.write_text(priv, encoding='utf-8')
        posts = (issue + ' --body-file ' + O, api + ' --input ' + O, api + ' -F body=@' + O, api + ' --field=body=@' + O,
                 'cd ' + str(d) + ' && ' + issue + ' --body-file out.md', issue + ' --body-file=' + O)
        for w in ("cat > " + O + " <<'EOF'\n" + priv + "EOF\n", 'cp ' + S + ' ' + O, 'echo done; printf ok > ' + O):   # 第一步：单独一条命令写正文文件，不带 gh 发帖
            with self.subTest(write=w[:30]): self.assertEqual(self.hook(w).returncode, 0, self.hook(w).stderr)
        out.write_text(priv, encoding='utf-8')   # 第一步跑完以后的样子
        for cmd in posts:   # 第二步：单独一条 gh … --body-file 文件，发出去的就是文件里的那份
            with self.subTest(cmd=cmd): r = self.hook(cmd); self.assertEqual(r.returncode, 2, (cmd, r.stderr)); self.assertIn('同事', r.stderr)
        out.write_text(clean, encoding='utf-8')
        for cmd in posts:   # 两步走得通：文件里干净就放行；路径本身不外发，不算
            with self.subTest(cmd=cmd): self.assertEqual(self.hook(cmd).returncode, 0, (cmd, self.hook(cmd).stderr))
        src.write_text(priv, encoding='utf-8')
        for cmd in ('cat ' + S + ' > ' + O + ' && ' + issue + ' --body-file ' + O, 'cat ' + S + ' >> ' + O + ' && ' + issue + ' --body-file ' + O,
                    'cp ' + S + ' ' + O + ' && ' + issue + ' --body-file ' + O, 'ln ' + S + ' ' + O + ' && ' + issue + ' --body-file ' + O,
                    'dd if=' + S + ' of=' + O + ' 2>/dev/null && ' + issue + ' --body-file ' + O, 'rsync ' + S + ' ' + O + ' && ' + issue + ' --body-file ' + O,
                    'echo ok; ' + issue + ' --body-file ' + O, issue + ' --body-file ' + O + ' | cat', issue + ' --body-file ' + O + ' && git status',
                    issue + ' --body-file no-such-file.md', issue + ' --body-file /dev/stdin', issue + ' --body-file /proc/self/fd/0',
                    issue + ' --body-file "$HOME/notes/out.md"', api + ' --input "$O"'):
            with self.subTest(cmd=cmd): self.assert_unclear(cmd)

    def test_body_from_stdin_counts_only_as_a_quoted_heredoc_fed_directly_to_gh(self):
        """正文从标准输入读（--body-file -、--input -、-F 键=@-）只认定界符加引号的 heredoc 直接交给 gh：正文在原文里，照旧扫私人信息。
        管道、< 文件、/dev/stdin、/dev/fd、进程替换、here-string、没加引号的 heredoc、干等着继承来的标准输入，都看不清，拒。"""
        d = self.e.work / 'notes'; d.mkdir(exist_ok=True)
        src = d / 'src.md'; src.write_text(CLEAN + '\n\n报告人 ' + COLLEAGUE + '\n', encoding='utf-8'); S = str(src)
        issue, api, priv = 'gh issue create -R acme/widgets --title t', 'gh api repos/acme/widgets/issues', CLEAN + ' 报告人 ' + COLLEAGUE
        for cmd in (issue + " --body-file - <<'EOF'\n" + priv + '\nEOF', api + " -X POST --input - <<'EOF'\n" + priv + '\nEOF',
                    "gh pr comment 7 -R acme/widgets -F body=@- <<'EOF'\n" + priv + '\nEOF'):
            with self.subTest(cmd=cmd): r = self.hook(cmd); self.assertEqual(r.returncode, 2, r.stderr); self.assertIn('同事', r.stderr)
        for cmd in (issue + " --body-file - <<'EOF'\n" + CLEAN + '\nEOF', issue + " --body-file - <<-'EOF'\n" + CLEAN + '\nEOF\n',
                    api + " --input - <<\"EOF\"\n" + CLEAN + '\nEOF'):
            with self.subTest(cmd=cmd): self.assertEqual(self.hook(cmd).returncode, 0, (cmd, self.hook(cmd).stderr))
        for cmd in ('cat ' + S + ' | ' + issue + ' --body-file -', issue + ' --body-file - < ' + S, 'cat ' + S + ' | ' + api + ' --input -',
                    api + ' --input - < ' + S, api + ' -F body=@- < ' + S, api + ' --input - <<< "$(cat ' + S + ')"', api + ' --input - <<< "clean"',
                    issue + ' --body-file -', 'cat ' + S + ' | ' + issue + ' --body-file /dev/stdin', 'cat ' + S + ' | ' + issue + ' --body-file /proc/self/fd/0',
                    issue + ' --body-file <(cat ' + S + ')', api + ' --input <(cat ' + S + ')', api + ' -F body=@<(cat ' + S + ')',
                    issue + " --body-file - <<EOF\n" + CLEAN + '\nEOF', 'echo x | ' + issue + ' --body "clean"', issue + ' --body "clean" < ' + S):
            with self.subTest(cmd=cmd): self.assert_unclear(cmd)

    def test_expansions_in_the_posting_command_are_denied(self):
        """gh 发帖命令里有命令替换、反引号、变量展开、进程替换，就看不清真正发出去的文字：拒，不去猜（base64、拆变量拼接同理，不再放行）。
        编号、分支名也一样，先单独查出来写成字面值；单引号里的 $ 是字面。"""
        import base64
        d = self.e.work / 'notes'; d.mkdir(exist_ok=True)
        src = d / 'src.md'; src.write_text(CLEAN + '\n\n报告人 ' + COLLEAGUE + '\n', encoding='utf-8'); S = str(src)
        b64 = d / 'body.b64'; b64.write_text(base64.b64encode((CLEAN + ' 报告人 ' + COLLEAGUE).encode('utf-8')).decode('ascii'), encoding='utf-8')
        issue, api = 'gh issue create -R acme/widgets --title t', 'gh api repos/acme/widgets/issues -X POST -f title=t'
        for cmd in (issue + ' --body "$(cat ' + S + ')"', issue + ' --body "$(< ' + S + ')"', issue + ' --body `cat ' + S + '`',
                    'X=钱一; Y=二; ' + issue + ' --body "$X$Y"', 'base64 -d ' + str(b64) + ' | ' + api + ' --input -',
                    'printf %s ' + base64.b64encode((CLEAN + ' 报告人 ' + COLLEAGUE).encode('utf-8')).decode('ascii')[:6] + ' | base64 -d > ' + str(d / 'b.md') + '; gh pr create -R acme/widgets --title t --body-file ' + str(d / 'b.md'),
                    issue + ' --title "$(git log -1 --pretty=%s)" --body "clean"', 'gh pr comment $(gh pr list --json number -q ".[0].number") --body "clean"',
                    issue + ' --body "costs $5"', issue + ' --body "it\'s ${HOME}"', api + ' -f body="$(cat ' + S + ')"', issue + ' --body-file ' + S + ' --fill-verbose',
                    'gh pr create -R acme/widgets --fill'):
            with self.subTest(cmd=cmd): self.assert_unclear(cmd)
        for cmd in (issue + " --body 'costs $5'", issue + ' --body "100$"', issue + ' --body "见 #12、a#b"', issue + ' -R acme/widgets --body "clean" 2>/dev/null',
                    issue + ' --body "clean" < /dev/null'):
            with self.subTest(cmd=cmd): self.assertEqual(self.hook(cmd).returncode, 0, (cmd, self.hook(cmd).stderr))

    def test_wrapping_the_whole_gh_in_a_shell_is_not_pursued(self):
        """bash -c、eval 包着整条 gh 的不追（主幕僚 12-15 裁定，文档写明）：gh 的参数是交给别的程序的文字，钩子不当发帖判。"""
        for cmd in ('eval "gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False) + '"',
                    "bash -c 'gh issue create -R acme/widgets --title t --body-file - <<\'EOF\'\n" + CLEAN + '\nEOF\nEOF\''):
            with self.subTest(cmd=cmd[:30]): self.assertEqual(self.hook(cmd).returncode, 0, self.hook(cmd).stderr)

    def test_everything_sent_is_checked_including_later_body_lines_and_heredoc_bodies(self):
        priv = CLEAN + ' 报告人 ' + COLLEAGUE
        sent_clean = 'gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN, ensure_ascii=False)
        self.assertEqual(self.hook(sent_clean + '\necho ' + json.dumps(priv, ensure_ascii=False)).returncode, 0, '下一行是另一条命令，不会发出去：只看发出去的字')
        for cmd in ('gh issue create -R acme/widgets --title t --body ' + json.dumps(CLEAN + '\n' + priv, ensure_ascii=False),
                    "gh issue create -R acme/widgets --title t --body-file - <<'EOF'\n" + priv + '\nEOF',
                    "gh pr comment 7 -R acme/widgets --body-file - <<\"EOF\"\n" + priv + '\nEOF\n'):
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
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': time.time()}})
        self.assertEqual(self.hook(cmd).returncode, 0, '私有仓库不拦')
        self.visibility({'acme/widgets': {'visibility': 'internal', 'at': time.time()}})
        self.assertEqual(self.hook(cmd).returncode, 0, '企业内部仓库不拦')
        self.visibility({'acme/widgets': {'visibility': 'PUBLIC', 'at': time.time()}})
        self.assertEqual(self.hook(cmd).returncode, 2, '公开仓库拦')
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': time.time()}})
        for c in ('cat notes.md | gh issue create -R acme/widgets --title t --body-file -', 'gh issue create -R acme/widgets --title t --body "$(cat notes.md)"'):
            with self.subTest(cmd=c): self.assertEqual(self.hook(c).returncode, 0, (c, '私有仓库：看不清正文的写法也不受影响', self.hook(c).stderr))

    def test_repo_without_repo_flag_comes_from_the_git_remote(self):
        (self.repo / '.git').mkdir(exist_ok=True)
        (self.repo / '.git' / 'config').write_text('[remote "origin"]\n\turl = git@github.com:acme/widgets.git\n', encoding='utf-8')
        cmd = 'gh issue create --title t --body ' + json.dumps(CLEAN + ' ' + GROUP, ensure_ascii=False)
        self.assertEqual(self.hook(cmd).returncode, 2)
        self.visibility({'acme/widgets': {'visibility': 'private', 'at': time.time()}})
        r = self.hook(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)


    def test_rewritten_body_files_and_flag_first_posts_are_refused(self):
        """2>&1 不是另一条命令；-R 写在 issue 前面照样认得是发帖；同一条命令里换掉正文文件的（重定向、gh pr checkout）拒。"""
        (self.repo / 'body.md').write_text(CLEAN + '\n', encoding='utf-8')
        post = 'gh issue create -R acme/widgets --title t --body-file body.md'
        for cmd in (post + ' 2>&1', post + ' > out.txt 2>/dev/null', 'gh issue list -R acme/widgets && ' + post, 'gh api repos/acme/widgets/issues/$N -X GET 2>&1 | head'):
            with self.subTest(cmd=cmd):
                r = self.hook(cmd); self.assertEqual(r.returncode, 0, r.stderr)
        for cmd in ('gh -R acme/widgets issue create --title t --body "$(cat body.md)"', 'gh pr checkout 3 && ' + post, 'gh issue view 1 >| body.md; ' + post,
                    'gh issue view 1 > "$F"; ' + post, 'gh api repos/acme/widgets/issues -f title=t -f body="加 -X GET $B"', 'gh api repos/acme/widgets/issues -X GET -X POST -f body="$B"'):
            with self.subTest(cmd=cmd):
                r = self.hook(cmd); self.assertEqual(r.returncode, 2, r.stderr); self.assertIn('看不清', r.stderr)

    def test_repo_named_in_api_path_or_link_wins_over_the_directory(self):
        """在私有仓库目录里往公开仓库写：接口路径、issue 链接里写明的仓库说了算；time -p、env、timeout -k 带选项照样认得出 gh。"""
        (self.repo / '.git').mkdir(exist_ok=True)
        (self.repo / '.git' / 'config').write_text('[remote "origin"]\n\turl = git@github.com:acme/private.git\n', encoding='utf-8')
        self.visibility({'acme/private': {'visibility': 'private', 'at': time.time()}})
        priv = json.dumps(CLEAN + ' 报告人 ' + COLLEAGUE, ensure_ascii=False)
        for cmd in ('gh api repos/acme/widgets/issues -f title=t -f body=' + priv, 'gh issue comment https://github.com/acme/widgets/issues/3 --body ' + priv,
                    'time -p gh issue create -R acme/widgets --title t --body ' + priv, 'env GH_PAGER=cat gh issue create -Racme/widgets --title t --body ' + priv,
                    'timeout -k 5 20 gh issue create --repo=acme/widgets --title t --body ' + priv):
            with self.subTest(cmd=cmd[:50]): self.assertEqual(self.hook(cmd).returncode, 2, cmd)
        for cmd in ('gh api repos/acme/private/issues -f title=t -f body=' + priv, 'gh issue comment 3 --body ' + priv):
            with self.subTest(cmd=cmd[:50]): r = self.hook(cmd); self.assertEqual(r.returncode, 0, r.stderr)

    def test_repo_comes_from_the_directory_the_command_cds_into(self):
        """cd 到哪个仓库就按哪个仓库判；私有仓库的子目录也认得；有 upstream 时 gh 发到 upstream，按它判。"""
        for name, url in (('priv', 'acme/private'), ('pub', 'acme/widgets')):
            d = self.e.work / name; (d / '.git').mkdir(parents=True); (d / 'sub').mkdir()
            (d / '.git' / 'config').write_text('[remote "origin"]\n\turl = git@github.com:' + url + '.git\n', encoding='utf-8')
        self.visibility({'acme/private': {'visibility': 'private', 'at': time.time()}})
        post = ' && gh issue create --title t --body ' + json.dumps(CLEAN + ' ' + GROUP, ensure_ascii=False)
        self.assertEqual(self.hook('cd ' + str(self.e.work / 'priv' / 'sub') + post).returncode, 0)
        self.assertEqual(self.hook('cd ' + str(self.e.work / 'pub') + post).returncode, 2)
        with open(self.e.work / 'priv' / '.git' / 'config', 'a', encoding='utf-8') as f: f.write('[remote "upstream"]\n\turl = git@github.com:acme/widgets.git\n')
        self.assertEqual(self.hook('cd ' + str(self.e.work / 'priv') + post).returncode, 2, '发到公开的 upstream')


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

    def test_task_start_refreshes_the_visibility_of_a_github_repo_only(self):
        d, asked = self.e.work / 'bin', self.e.work / 'asked'
        d.mkdir(exist_ok=True)
        gh = d / 'gh'
        gh.write_text('#!' + sys.executable + '\nimport json\nopen(' + repr(str(asked)) + ', "a").write("x")\nprint(json.dumps({"visibility": "PRIVATE"}))\n', encoding='utf-8'); gh.chmod(0o755)
        old = os.environ['PATH']; os.environ['PATH'] = str(d) + os.pathsep + old; self.addCleanup(os.environ.__setitem__, 'PATH', old)
        repo = self.e.work / 'r'
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'remote', 'add', 'origin', 'git@github.com:Acme/Widgets.git'], check=True)
        self.t.refresh_visibility(str(repo)); self.t.refresh_visibility(str(repo))
        subprocess.run(['git', '-C', str(repo), 'remote', 'set-url', 'origin', 'git@example.com:acme/other.git'], check=True)
        self.t.refresh_visibility(str(repo)); self.t.refresh_visibility(''); self.t.refresh_visibility('/no/such/dir')
        self.assertEqual(asked.read_text(), 'x', 'GitHub 仓库 6 小时内只查一次，别的平台、空的、不存在的不查')
        self.assertEqual(json.loads((self.state / 'gh-visibility.json').read_text(encoding='utf-8'))['acme/widgets']['visibility'], 'private')

    def test_names_are_remembered_once_for_the_guard(self):
        self.b.remember_private_name('groups', GROUP, GROUP, ' ')
        self.b.remember_private_name('people', COLLEAGUE)
        self.b.remember_private_name('people', COLLEAGUE)
        self.assertEqual(json.loads((self.state / 'private-names.json').read_text(encoding='utf-8')), {'people': [COLLEAGUE], 'groups': [GROUP]})

    def test_task_run_refreshes_visibility_in_background(self):
        """任务开工的 _run 确实会起线程刷新仓库可见性；假 gh 要在 Inst 改完 PATH 之后再排到最前。"""
        d, asked = self.e.work / 'bin', self.e.work / 'asked'
        d.mkdir(exist_ok=True)
        gh = d / 'gh'
        gh.write_text('#!' + sys.executable + '\nimport json\nopen(' + repr(str(asked)) + ', "a").write("x")\nprint(json.dumps({"visibility": "PRIVATE"}))\n', encoding='utf-8'); gh.chmod(0o755)
        old = os.environ['PATH']; os.environ['PATH'] = str(d) + os.pathsep + old; self.addCleanup(os.environ.__setitem__, 'PATH', old)
        subprocess.run(['git', '-C', str(self.e.repo), 'remote', 'add', 'mirror', 'https://github.com/acme/widget.git'], check=True)
        t = self.e.task(status='running')
        self.e.t.run(t['id'])
        end = time.time() + 5
        while time.time() < end and not asked.exists(): time.sleep(0.05)
        self.assertTrue(asked.exists(), '开工时后台线程要调用 refresh_visibility')
        self.assertEqual(json.loads((self.state / 'gh-visibility.json').read_text(encoding='utf-8'))['acme/widget']['visibility'], 'private')


class PrivateHitShapeTest(unittest.TestCase):
    """私人信息长什么样（wfpath.post_private_hits）：发帖、建合并请求、推提交说明三处共用。真 ID、真路径要认出来，函数名、通用目录、示例写法不算。"""

    def hit(self, text):
        spec = importlib.util.spec_from_file_location('yb_test_wfpath', Path(__file__).resolve().parents[1] / 'app' / 'wfpath.py')
        wfpath = importlib.util.module_from_spec(spec); spec.loader.exec_module(wfpath)
        return [c for _k, _a, _e, c in wfpath.post_private_hits(text, {}, {}, home="/srv/bot-home")]

    def test_real_ids_and_paths_are_recognised(self):
        hexs = "aa00dc762c6c0cc68fa6e207b55c8e75"
        for s in ("ou_" + hexs, "人是ou_" + hexs[:8] + "已处理", "om_x100b" + hexs[:12], "on_" + hexs, "oc_" + hexs, "~/work/a", "在~/work/a", "~/文档/a",
                  "/home/u1/x", "/home/u1", "/home/demo2/x", "/Users/me1/x", "/root/a", "/srv/bot-home/a", "~/.claude/projects/-home-u1-work-x/a.jsonl",
                  "~/.claude/.credentials.json", "~/.ssh/id_rsa", "（~/.aws/credentials）", "~/.SSH/id_ed25519", "~/.config/gh/hosts.yml", "~/.kube/config"):
            with self.subTest(s): self.assertTrue(self.hit(s), s)

    def test_identifiers_common_dirs_and_examples_are_not_private(self):
        for s in ("on_init", "on_message_receive", "on_step2", "om_spec", "~/.claude/settings.json", "~/.config/gh", "~/.ssh", "~/.local/share/yonty-bot/", "~/.bashrc", "以 ~/ 开头", "`~/`", "/home/、/Users/、/root/ 开头",
                  "~/<仓库>/a", "<家目录>/x", "/home/demo/x", "/Users/username/a", "a~/b"):
            with self.subTest(s): self.assertEqual(self.hit(s), [], s)


if __name__ == '__main__':
    unittest.main()
