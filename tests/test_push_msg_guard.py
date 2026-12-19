"""推送前钩子扫提交说明：hooks/git/fcb-githook 的 pre-push 在推往公开仓库的新提交（远端还没有的）的说明里找实例的私人信息，命中就不推。

Input:  临时实例（app/ 的代码文件、指向 app/platforms 的软链、config.json、state/ 下的名字文件和可见性缓存）；本地裸仓库当远端，
        远端地址写成 GitHub、云效的样子，ssh 换成一个只跟本地裸仓库打交道的假脚本（不联网）；PATH 最前面是记录调用、按环境变量作答的假 gh（不碰真 gh）
Output: unittest
Pos:    tests/ 下的行为测试，内容全是虚构的；真的 git push，钩子是实例里那一份。
        判法和词表在 wfpath.post_private_hits，tests/test_public_post_guard.py 验发帖、tests/test_platforms.py 的 MrPublicPostGuardTest 验建合并请求，这里验推送。
        沙箱里请服务扫的那条路靠环境变量 FCB_PUSH_SCAN_SERVICE 强制（测试里造不出挂载点），服务那头用真代码（tasks_finish.push_scan_wire）在测试进程里答。
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bases import repo_files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
HOOK = APP / 'hooks' / 'git' / 'fcb-githook'
OWNER, COLLEAGUE, GROUP = '韩五一', '曹六八', '木星值班群'   # 编的名字，照 test_platforms 的办法拼出来写，免得这个文件自己被实例数据扫描扫到
FEISHU, GROUP_ID = 'ou' + '_9a1b2c3d4e5f6a7b', 'oc' + '_7c6b5a4d3e2f1a0b'
PRIVATE_LOG = '/home' + '/someone/work/notes/build.log'
GITHUB = 'ssh://git@github.com/acme/widgets'   # 钩子看到的是这个地址：登记表认得出是 GitHub、仓库是 acme/widgets
CODEUP = 'ssh://git@codeup.aliyun.com/team/repo.git'
CLEAN = '修了 Linux 上的构建\n\n日志在 <家目录>/notes/build.log，发信人 <ID>。\n\nCo-Authored-By: ZCode <noreply@zhipuai.cn>\nCo-authored-by: Someone <12345+someone@users.noreply.github.com>\n'
FAKE_SSH = '#!/bin/sh\nexec git receive-pack "__BARE__"\n'
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["PM_GH_LOG"], "a", encoding="utf-8").write(json.dumps(sys.argv[1:]) + "\n")
sys.stdout.write(os.environ.get("PM_GH_OUT", '{"visibility":"public"}') + "\n")
sys.exit(int(os.environ.get("PM_GH_RC", "0")))
'''
NO_EDITOR = '#!/bin/sh\necho "EDITOR OPENED" >&2\nexit 7\n'   # 会开编辑器的做法一跑就红


class PushMsgGuard(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix='pmg-'); self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.home, self.inst, self.bin = (self.root / x for x in ('home', 'inst', 'bin')); self.state = self.inst / 'state'
        for d in (self.home, self.inst, self.bin, self.state, self.state / 'tasks', self.root / 'nohooks'): d.mkdir(parents=True)
        for f in repo_files('app'):   # 实例里的摆法：代码文件、texts/ 在实例目录下，platforms 是指向 app/platforms 的软链
            rel = f.relative_to(APP)
            if len(rel.parts) == 1 and f.suffix == '.py': shutil.copy(f, self.inst / rel)
            elif rel.parts[0] == 'texts': (self.inst / rel).parent.mkdir(parents=True, exist_ok=True); shutil.copy(f, self.inst / rel)
        os.symlink(APP / 'platforms', self.inst / 'platforms')
        (self.inst / 'hooks' / 'git').mkdir(parents=True); os.symlink(HOOK, self.inst / 'hooks' / 'git' / 'pre-push')   # 服务代推认实例的 hooks/git
        self.hooks = self.inst / 'hooks' / 'git'
        (self.inst / 'config.json').write_text(json.dumps({'service_name': 'pmg', 'owner_name': OWNER, 'workdir': str(self.root), 'tasks': {'root': str(self.root / 'bot-tasks')}}, ensure_ascii=False), encoding='utf-8')
        self.names({'people': [COLLEAGUE, '主人', 'a'], 'groups': [GROUP]})
        self.bare, self.repo = self.root / 'origin.git', self.root / 'repo'
        ssh = self.bin / 'ssh'; ssh.write_text(FAKE_SSH.replace('__BARE__', str(self.bare)), encoding='utf-8'); ssh.chmod(0o755)
        gh = self.bin / 'gh'; gh.write_text(FAKE_GH, encoding='utf-8'); gh.chmod(0o755)
        noed = self.bin / 'no-editor'; noed.write_text(NO_EDITOR, encoding='utf-8'); noed.chmod(0o755)
        self.gh_log = self.root / 'gh.log'
        keep = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'FCB_', 'PM_')) and k not in ('SSH_AUTH_SOCK', 'GIT_SSH')}
        self.env = dict(keep, HOME=str(self.home), PATH=f'{self.bin}:/usr/bin:/bin', FCB_CONFIG=str(self.inst / 'config.json'), FCB_OWNER='1', PM_GH_LOG=str(self.gh_log),
                        GIT_EDITOR=str(noed), GIT_TERMINAL_PROMPT='0')
        subprocess.run(['git', 'init', '-q', '--bare', str(self.bare)], check=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.repo)], check=True)
        for k, v in (('user.email', 't@t'), ('user.name', 't'), ('commit.gpgsign', 'false'), ('core.hooksPath', str(self.hooks)), ('core.sshCommand', str(ssh)),
                     ('remote.origin.url', GITHUB), ('remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*')):
            self.git('config', k, v)
        self.commit('a', 'base\n')
        self.git('-c', 'core.hooksPath=/dev/null', 'push', '-q', 'origin', 'main')   # 夹具初始推送不带钩子：非主人钩子本来就不许推 main

    # ---- 小工具 ----
    def git(self, *a, env=None, cwd=None):
        return subprocess.run(['git', '-C', str(cwd or self.repo), *a], env=env or self.env, capture_output=True, text=True, timeout=120)

    def commit(self, name, text, msg=CLEAN):
        (self.repo / name).write_text(text, encoding='utf-8'); self.git('add', '-f', name)
        r = self.git('commit', '-q', '--allow-empty', '-m', msg); self.assertEqual(r.returncode, 0, r.stderr)

    def push(self, *refs, env=None, url=None):
        if url: self.git('config', 'remote.origin.url', url)
        return self.git('push', '-q', 'origin', *refs, env=env)

    def remote_heads(self):
        return sorted(l.split('\t')[1] for l in self.git('ls-remote', '--heads', str(self.bare), env=self.env).stdout.splitlines() if '\t' in l)

    def names(self, value): (self.state / 'private-names.json').write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def visibility(self, value=None, at=None):
        """服务缓存的可见性；不给 value 是删掉缓存（查不到按公开算）。"""
        path = self.state / 'gh-visibility.json'
        if value is None: path.unlink(missing_ok=True); return
        path.write_text(json.dumps({'acme/widgets': {'visibility': value, 'at': at if at is not None else time.time()}}), encoding='utf-8')

    def gh_calls(self): return [json.loads(l) for l in self.gh_log.read_text(encoding='utf-8').splitlines()] if self.gh_log.exists() else []

    def blocked(self, r, *words):
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn('[push-msg-guard]\n提交说明扫描：', r.stderr)
        for w in words: self.assertIn(w, r.stderr)

    def ok(self, r): self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def tasks(self):
        """实例的 tasks.py 按路径加载（服务那头的真代码）。"""
        spec = importlib.util.spec_from_file_location('pmg_tasks_' + uuid.uuid4().hex[:8], self.inst / 'tasks.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

    # ---- 拦 ----
    def test_blocked_title_body_trailer_code_block_and_each_kind(self):
        cases = [('标题', f'{COLLEAGUE} 修了构建', '同事真名', '第 1 行'), ('正文', f'修了构建\n\n报告人 {OWNER}\n', '主人真名', '第 3 行'),
                 ('署名行', f'修了构建\n\nCo-Authored-By: {COLLEAGUE} <a@b.c>', '同事真名', '第 3 行'),
                 ('代码块', f'修了构建\n\n```python\nname = "{GROUP}"\n```\n', '群名', '第 4 行'), ('行内代码', f'修了构建，见 `{GROUP}`', '群名', '第 1 行'),
                 ('网址', f'修了构建，见 https://example.com/{GROUP}', '群名', '第 1 行'),
                 ('飞书 ID', f'修了构建，发信人 {FEISHU}', '飞书 ID', '第 1 行'), ('群 ID', f'修了构建，出自 {GROUP_ID}', '群 ID', '第 1 行'),
                 ('私人路径', f'修了构建，日志在 {PRIVATE_LOG}', '私人路径', '第 1 行'), ('家目录', '修了构建，日志在 ~/notes/build.log', '私人路径', '第 1 行')]
        for n, (where, msg, kind, line) in enumerate(cases):
            with self.subTest(where):
                self.git('checkout', '-q', '-B', f't{n}', 'origin/main'); self.commit(f'f{n}', where, msg)
                r = self.push(f't{n}:refs/heads/bot/t{n}')
                self.blocked(r, kind, line, '怎么改（不开编辑器，只改提交说明，不动文件）：\ngit commit --amend -F <新的说明文件>')
                self.assertNotIn(GROUP, r.stderr); self.assertNotIn(COLLEAGUE, r.stderr); self.assertNotIn(OWNER, r.stderr); self.assertNotIn(FEISHU, r.stderr)
                self.assertNotIn('EDIT' + 'OR OPENED', r.stderr)
        self.assertNotIn('refs/heads/bot/', ' '.join(self.remote_heads()))
        self.assertEqual([['repo', 'view', 'acme/widgets', '--json', 'visibility']] * 1, self.gh_calls()[-1:])   # 命中了才问，一次推送只问一次

    # ---- 放 ----
    def test_clean_passes_without_asking_visibility(self):
        self.commit('b', 'b\n'); t = time.time(); self.ok(self.push('HEAD:refs/heads/bot/clean'))
        self.assertIn('refs/heads/bot/clean', self.remote_heads()); self.assertLess(time.time() - t, 5); self.assertEqual([], self.gh_calls())

    def test_private_repo_is_not_blocked_and_fresh_cache_is_not_requeried(self):
        self.visibility('private'); self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}')
        self.ok(self.push('HEAD:refs/heads/bot/priv')); self.assertIn('refs/heads/bot/priv', self.remote_heads()); self.assertEqual([], self.gh_calls())
        self.visibility('internal'); self.commit('c', 'c\n', f'修了构建，报告人 {OWNER}'); self.ok(self.push('HEAD:refs/heads/bot/int'))

    def test_private_answered_live_when_cache_missing_or_stale(self):
        env = dict(self.env, PM_GH_OUT='{"visibility":"private"}')
        self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}'); self.ok(self.push('HEAD:refs/heads/bot/a', env=env)); self.assertEqual(1, len(self.gh_calls()))
        self.visibility('public', at=time.time() - 7 * 3600)   # 过期的缓存不算数
        self.commit('c', 'c\n', f'修了构建，报告人 {OWNER}'); self.ok(self.push('HEAD:refs/heads/bot/b', env=env))
        self.assertEqual(2, len(self.gh_calls())); self.assertFalse((self.state / 'gh-visibility.json').read_text(encoding='utf-8').count('private'))   # 钩子不写缓存
        self.commit('d', 'd\n'); self.ok(self.push('HEAD:refs/heads/bot/c', env=env)); self.assertEqual(2, len(self.gh_calls()))   # 没命中的推送不问

    def test_codeup_is_not_scanned(self):
        self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}'); self.ok(self.push('HEAD:refs/heads/bot/cp', url=CODEUP))
        self.assertIn('refs/heads/bot/cp', self.remote_heads()); self.assertEqual([], self.gh_calls())

    def test_commits_already_on_the_remote_are_not_rescanned(self):
        self.git('checkout', '-q', '-B', 'old', 'origin/main'); self.commit('o', 'o\n', f'旧提交 报告人 {OWNER}')
        self.ok(self.push('old:refs/heads/bot/old', env=dict(self.env, GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.hooksPath', GIT_CONFIG_VALUE_0=str(self.root / 'nohooks'))))   # 没带钩子推上去的旧事
        self.commit('p', 'p\n'); self.ok(self.push('HEAD:refs/heads/bot/old')); self.assertIn('refs/heads/bot/old', self.remote_heads())

    def test_unknown_visibility_blocks_and_says_so(self):
        self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}')
        for env in (dict(self.env, PM_GH_RC='1'), dict(self.env, PM_GH_OUT='{}'), dict(self.env, PM_GH_OUT='not json')):
            with self.subTest(env=[k for k in env if k.startswith('PM_GH')]):
                self.blocked(self.push('HEAD:refs/heads/bot/u', env=env), '主人真名', '可见性没查到', '按公开仓库算')
        self.assertNotIn('refs/heads/bot/u', self.remote_heads())

    def test_public_noreply_signature_passes(self):
        self.commit('b', 'b\n', CLEAN + f'Signed-off-by: Build Bot <{424242}+build-bot@users.noreply.github.com>\n')
        self.ok(self.push('HEAD:refs/heads/bot/nr')); self.assertEqual([], self.gh_calls())

    # ---- 没跑成按没推成 ----
    def test_hook_failure_blocks_the_push(self):
        (self.state / 'private-names.json').write_text('{坏了', encoding='utf-8'); self.commit('b', 'b\n')
        r = self.push('HEAD:refs/heads/bot/x'); self.assertNotEqual(r.returncode, 0, r.stderr); self.assertIn('提交说明扫描没跑成', r.stderr); self.assertIn('已拦下这次推送', r.stderr)
        self.assertNotIn('refs/heads/bot/x', self.remote_heads())

    # ---- 一次推多个分支；推标签、删分支不受影响 ----
    def test_many_branches_tags_and_deletes(self):
        self.git('checkout', '-q', '-B', 'x', 'origin/main'); self.commit('x', 'x\n', f'修了构建 {COLLEAGUE}')
        self.git('checkout', '-q', '-B', 'y', 'origin/main'); self.commit('y', 'y\n')
        self.blocked(self.push('x:refs/heads/bot/x', 'y:refs/heads/bot/y', 'main:refs/heads/bot/m'), '同事真名')
        self.assertEqual(['refs/heads/main'], self.remote_heads())   # 一条被拦，整次推送都不推
        self.git('checkout', '-q', 'x'); self.git('commit', '-q', '--amend', '-m', CLEAN)
        self.git('tag', 'v1', 'y'); self.git('tag', 'v0', 'origin/main')   # 标签指着新提交（干净的）和远端已有的旧提交：都照常
        self.ok(self.push('x:refs/heads/bot/x', 'y:refs/heads/bot/y', 'main:refs/heads/bot/m', 'refs/tags/v1', 'refs/tags/v0'))
        self.assertEqual(['refs/heads/bot/m', 'refs/heads/bot/x', 'refs/heads/bot/y', 'refs/heads/main'], self.remote_heads())
        self.ok(self.push(':refs/heads/bot/m', ':refs/heads/bot/y')); self.assertEqual(['refs/heads/bot/x', 'refs/heads/main'], self.remote_heads())

    # ---- 2500 个新提交 ----
    def test_2500_new_commits_in_two_seconds(self):
        # 2500 个提交的临时仓库关掉后台 gc --auto：否则 TemporaryDirectory 退出时可能还在写 commit-graphs，偶发 Directory not empty
        self.git('config', 'gc.auto', '0'); self.git('config', 'gc.auto', '0', cwd=self.bare)
        stream = ['blob\nmark :9000\ndata 5\nbase\n\n']
        for n in range(2500):   # 用 fast-import 一次建完 2500 个提交（树都一样），不带钩子、不起 2500 次 git commit
            stream.append(f'commit refs/heads/big\nmark :{n + 1}\nauthor t <t@t> {1700000000 + n} +0000\ncommitter t <t@t> {1700000000 + n} +0000\ndata <<EOF\n提交 {n}\nEOF\n'
                         + ('M 100644 :9000 a\n' if not n else f'from :{n}\n') + '\n')
        fi = subprocess.run(['git', '-C', str(self.repo), 'fast-import', '--quiet'], input=''.join(stream), env=self.env, capture_output=True, text=True)
        self.assertEqual(fi.returncode, 0, fi.stderr)
        t = time.time(); r = self.git('push', '-q', 'origin', 'big:refs/heads/bot/big'); took = time.time() - t
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertLess(took, 2.0, f'钩子跑了 {took:.2f} 秒')
        self.assertIn('提交说明扫描：这次推送的新提交超过 2000 个', r.stderr); self.assertIn('refs/heads/bot/big', self.remote_heads())

    # ---- 回执里的做法照抄能跑通：只改说明，文件内容没变 ----
    def test_recipe_in_the_receipt_really_works(self):
        self.git('checkout', '-q', '-B', 'fix', 'origin/main')
        self.commit('f1', '1\n', f'第一步 {COLLEAGUE} 做的'); self.commit('f2', '2\n'); self.commit('f3', '3\n', f'第三步 出自 {GROUP}')
        before_tree, before = self.git('rev-parse', 'HEAD^{tree}').stdout.strip(), self.git('log', '--format=%H', 'origin/main..HEAD').stdout.split()   # 从新到旧
        r = self.push('fix:refs/heads/bot/fix'); self.blocked(r, '群名', '同事真名')
        cmd = next(l for l in r.stderr.splitlines() if l.startswith('GIT_SEQUENCE_EDITOR='))
        self.assertEqual("-e 's/^pick %s/edit %s/' -e 's/^pick %s/edit %s/'" % (before[2][:7], before[2][:7], before[0][:7], before[0][:7]), cmd[cmd.index('-e '):cmd.index('" git rebase')])   # 从旧到新，只列命中的两个
        base = re.search(r'git rebase -i (\S+)$', cmd).group(1); self.assertEqual(self.git('rev-parse', base).stdout.strip(), self.git('rev-parse', 'origin/main').stdout.strip())
        shutil.copy(self.repo / 'f1', self.root / 'm1'); shutil.copy(self.repo / 'f3', self.root / 'm3')
        for name, text in (('m1', f'第一步 同事做的\n'), ('m3', '第三步 出自一个群\n')): (self.root / name).write_text(text, encoding='utf-8')
        rc = subprocess.run(cmd, shell=True, cwd=str(self.repo), env=self.env, capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
        steps = 0
        while (self.repo / '.git' / 'rebase-merge').exists() or (self.repo / '.git' / 'rebase-apply').exists():
            which = 'm1' if COLLEAGUE in self.git('log', '-1', '--format=%B').stdout else 'm3'
            self.assertEqual(self.git('commit', '-q', '--amend', '-F', str(self.root / which)).returncode, 0)
            self.assertEqual(self.git('rebase', '--continue').returncode, 0); steps += 1
            self.assertLess(steps, 5)
        self.assertEqual(2, steps); self.assertNotIn('EDITOR OPENED', rc.stderr)
        self.assertEqual(before_tree, self.git('rev-parse', 'HEAD^{tree}').stdout.strip())
        self.assertEqual(3, len(self.git('log', '--format=%H', 'origin/main..HEAD').stdout.split()))
        self.assertEqual(CLEAN, self.git('log', '-1', '--format=%B', 'HEAD~1').stdout.rstrip('\n') + '\n')   # 没要改的那个提交说明原样
        self.assertEqual('第一步 同事做的', self.git('log', '-1', '--format=%B', 'HEAD~2').stdout.strip())
        self.assertEqual('第三步 出自一个群', self.git('log', '-1', '--format=%B').stdout.strip())
        self.ok(self.push('fix:refs/heads/bot/fix')); self.assertIn('refs/heads/bot/fix', self.remote_heads())

    # ---- 沙箱路：请服务扫 ----
    def service(self, answer, refs='HEAD:refs/heads/bot/s', secs='20'):
        """钩子当自己在沙箱里（FCB_PUSH_SCAN_SERVICE）：写发件箱请服务扫。测试进程当服务：读到一行就写回执。
        answer 是字典就原样回；是字符串按办成了回；能调就用真代码（push_scan_wire）算；None 不回话。返回 (推送结果, 发件箱里的行)。"""
        tdir = self.state / 'tasks' / '7'; tdir.mkdir(exist_ok=True)
        for n in ('outbox.jsonl', 'outbox.ack.jsonl'): (tdir / n).write_text('', encoding='utf-8')
        done, seen = threading.Event(), []
        def serve():
            end = time.time() + 10
            while not done.is_set() and time.time() < end:
                rows = [json.loads(l) for l in (tdir / 'outbox.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
                if not rows: time.sleep(0.02); continue
                for row in rows:
                    ack = answer if isinstance(answer, dict) else {'ok': True, 'msg': answer(row) if callable(answer) else answer}
                    if answer is not None:
                        with open(tdir / 'outbox.ack.jsonl', 'a', encoding='utf-8') as f: f.write(json.dumps(dict(ack, rid=row['rid']), ensure_ascii=False) + '\n')
                    seen.append(row)
                return
        th = threading.Thread(target=serve); th.start()
        try: r = self.push(*refs.split(), env=dict(self.env, FCB_PUSH_SCAN_SERVICE=secs))
        finally: done.set()
        th.join(); return r, seen

    def wire(self):
        """服务那头的真代码：实例的 tasks 加载进来，环境照实例的（假 gh 在 PATH 最前）。"""
        with mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k in ('HOME', 'PATH', 'FCB_CONFIG', 'PM_GH_LOG')}):
            return self.tasks().push_scan_wire

    def test_service_path_hit_no_hit_error_and_silence(self):
        wire = self.wire(); self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}')
        r, seen = self.service(wire); self.blocked(r, '主人真名', '第 1 行')
        self.assertEqual(('push_scan', GITHUB, [[self.git('rev-parse', '--short=7', 'HEAD').stdout.strip(), f'修了构建，报告人 {OWNER}\n\n']]), (seen[0]['op'], seen[0]['url'], seen[0]['msgs']))
        self.assertNotIn('refs/heads/bot/s', self.remote_heads())
        self.git('commit', '-q', '--amend', '-m', CLEAN)
        r, seen = self.service(wire); self.ok(r); self.assertEqual(1, len(seen)); self.assertIn('refs/heads/bot/s', self.remote_heads())
        self.git('checkout', '-q', '-B', 's2', 'origin/main'); self.commit('c', 'c\n')
        r, _ = self.service({'ok': False, 'msg': '炸了'}, refs='s2:refs/heads/bot/s2'); self.failed(r, '服务没回话（炸了）')
        r, seen = self.service(None, refs='s2:refs/heads/bot/s2', secs='1')
        self.failed(r, '服务没回话（等了 1 秒没等到回执）'); self.assertEqual(1, len(seen)); self.assertNotIn('refs/heads/bot/s2', self.remote_heads())

    def test_service_path_too_big_and_private_cached(self):
        self.commit('big', 'big\n', 'x' * (70 * 1024))
        r, seen = self.service(self.wire()); self.failed(r, '太长，服务没法一段一段扫'); self.assertEqual([], seen)   # 一段都装不下：不写发件箱
        self.visibility('private'); self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}')
        r, seen = self.service(self.wire(), refs='HEAD:refs/heads/bot/p'); self.ok(r); self.assertEqual([], seen)   # 缓存记着私有：不问不等

    # ---- 服务代推被拦时交回的话 ----
    def test_service_publish_reports_why_without_touching_history(self):
        self.visibility('public'); self.git('checkout', '-q', '-B', 'bot/x', 'origin/main'); self.commit('b', 'b\n', f'修了构建，报告人 {OWNER}')
        before = self.git('rev-parse', 'HEAD').stdout.strip()
        with mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k in ('HOME', 'PATH', 'FCB_CONFIG', 'PM_GH_LOG', 'FCB_OWNER')}):
            out = self.tasks().agent_publish({'repo': str(self.repo), 'branch': 'bot/x'}, '')
        self.assertTrue(out.startswith('分支 bot/x 没推上去：这次要推的提交，说明里带了实例的私人信息，推送前钩子拦下了，提交历史没有改写，分支也没推。'), out)
        self.assertIn('提交说明扫描：这次要推往公开仓库的提交', out); self.assertIn('主人真名', out); self.assertNotIn(OWNER, out)
        self.assertEqual(before, self.git('rev-parse', 'HEAD').stdout.strip()); self.assertNotIn('refs/heads/bot/x', self.remote_heads())

    def failed(self, r, *words):
        """钩子自己没跑成、按没推成拦下：不带 [push-msg-guard] 那一行，只说清原因。"""
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr); self.assertNotIn('[push-msg-guard]', r.stderr)
        for w in words: self.assertIn(w, r.stderr)


if __name__ == '__main__':
    unittest.main()
