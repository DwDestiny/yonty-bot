"""生成器：scaffold.py 生成和升级实例，守则、设置、钩子都在。

Input:  scripts/scaffold.py 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87，从 test_yonty_bot.py 拆出）
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from bases import BOT, OWNER, ROOT, TEMPLATES  # noqa: E402
import agents as harness  # noqa: E402  迁移后“这一家算不算主人配过”以运行代码的 profile 为准


class ScaffoldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name) / 'home'
        cls.inst = cls.home / 'bots' / 'demo'
        cls.inst.mkdir(parents=True)
        (cls.home / 'work').mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT, workdir='~/work',
                   allow_extra=['Bash(gh release delete build-*)'])
        cfg['private']['paths'].insert(0, '~/personal')
        cfg['private']['search_roots'] = [{'root': '~/notes', 'exclude': ['**/people/**', '**/entities/People*', '**/daily/**', '**/drafts/**']}]
        (cls.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        cls.env = dict(os.environ, HOME=str(cls.home))
        cls.out = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(cls.inst)],
                                 capture_output=True, text=True, env=cls.env)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scaffold_succeeds(self):
        self.assertEqual(self.out.returncode, 0, self.out.stderr)
        for f in ['bridge.py', 'rules.md', 'claude-settings.json', 'hooks/lark_identity.py', 'hooks/private_guard.py',
                  'hooks/wecom_guard.py', 'platforms/__init__.py', 'platforms/base.py', 'platforms/github.py', 'platforms/codeup.py']:
            self.assertTrue((self.inst / f).exists(), f)
        self.assertEqual(os.readlink(self.inst / 'platforms'), 'current/platforms')
        self.assertEqual((self.inst / 'platforms' / '__init__.py').read_text(encoding='utf-8'),
                         (ROOT / 'app' / 'platforms' / '__init__.py').read_text(encoding='utf-8'))

    def test_retired_top_level_symlink_cleaned_on_upgrade(self):
        """老实例顶层留着退役软链 pack.py -> current/pack.py（模式包删掉后成断链）：升级清掉它；
        同名的实文件、指向别处的软链不碰。"""
        with tempfile.TemporaryDirectory() as d:
            home, inst = Path(d) / 'home', Path(d) / 'home' / 'bots' / 'retired'
            inst.mkdir(parents=True); (home / 'work').mkdir()
            cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
            (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            env = dict(os.environ, HOME=str(home))
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            os.symlink('current/pack.py', inst / 'pack.py')   # 老实例留下的退役软链（断链）
            (inst / 'notes.txt').write_text('主人自己的', encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((inst / 'pack.py').is_symlink(), '退役软链升级后清掉')
            self.assertFalse(os.path.lexists(str(inst / 'pack.py')), '断链整个不在')
            # 同名实文件不碰
            (inst / 'pack.py').write_text('主人自己写的 pack.py', encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((inst / 'pack.py').read_text(encoding='utf-8'), '主人自己写的 pack.py', '实文件不动')
            os.remove(inst / 'pack.py')
            # 指向别处的软链不碰
            os.symlink('current/bridge.py', inst / 'pack.py')
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((inst / 'pack.py').is_symlink(), '指向别处的软链不动')
            self.assertEqual(os.readlink(inst / 'pack.py'), 'current/bridge.py')

    def test_plain_directories_with_same_names_are_moved_aside_not_deleted(self):
        """实例顶层已经有主人自己放的 platforms/、hooks/ 普通目录：换成软链前挪到 <名字>.before-<时间戳>/，内容保留，输出说清挪到了哪。"""
        with tempfile.TemporaryDirectory() as d:
            home, inst = Path(d) / 'home', Path(d) / 'home' / 'bots' / 'plain-dirs'
            inst.mkdir(parents=True); (home / 'work').mkdir()
            cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
            (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            for name in ('platforms', 'hooks'):
                (inst / name).mkdir()
                (inst / name / 'keep.txt').write_text('keep ' + name + '\n', encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=dict(os.environ, HOME=str(home)))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for name in ('platforms', 'hooks'):
                backups = list(inst.glob(name + '.before-*'))
                self.assertEqual(len(backups), 1, name)
                self.assertEqual((backups[0] / 'keep.txt').read_text(encoding='utf-8'), 'keep ' + name + '\n')
                self.assertEqual(os.readlink(inst / name), 'current/' + name)
                self.assertIn(str(backups[0]), r.stdout)
            self.assertIn('内容没有删', r.stdout)

    def test_rules_rendered(self):
        rules = (self.inst / 'rules.md').read_text(encoding='utf-8')
        self.assertNotIn('{{', rules)
        self.assertIn('测试助理', rules)
        self.assertIn(OWNER, rules)
        self.assertIn('群聊旁听', rules)
        v = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
        self.assertIn(f'Yonty Bot v{v} 生成', rules)

    def test_rules_kept_on_rerun(self):
        p = self.inst / 'rules.md'
        orig = p.read_text(encoding='utf-8')
        try:
            p.write_text('自定义守则', encoding='utf-8')
            subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(self.inst)],
                           capture_output=True, text=True, env=self.env, check=True)
            self.assertEqual(p.read_text(encoding='utf-8'), '自定义守则')
        finally:
            p.write_text(orig, encoding='utf-8')

    def test_settings_wire_hooks_and_deny_instance(self):
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        cmds = [h['command'] for m in st['hooks']['PreToolUse'] for h in m['hooks']]
        self.assertTrue(any('lark_identity.py' in c for c in cmds))
        self.assertTrue(any('private_guard.py' in c for c in cmds))
        self.assertTrue(any('wecom_guard.py' in c for c in cmds), '没启用企微也要挂：本机装了 wecom-cli，飞书会话也能调用')
        self.assertIn(f'Read(/{self.home}/.config/wecom/**)', st['permissions']['deny'])
        self.assertIn(f'Edit(/{self.inst}/bridge.py)', st['permissions']['deny'])
        self.assertIn(f'Edit(/{self.inst}/hooks/**)', st['permissions']['deny'])
        self.assertIn(f'Read(/{self.home}/.config/codeup/**)', st['permissions']['deny'])   # 代码平台凭据
        self.assertFalse(any('rules.md' in r or r == f'Edit(/{self.inst}/**)' for r in st['permissions']['deny']),
                         '守则不能进拒绝表，否则主人私聊里也改不了（拒绝规则压过一切）')
        # 绝对路径必须写成 //，单个 / 在 Claude Code 里是相对项目根，规则形同虚设
        for r in st['permissions']['deny']:
            m = re.match(r'(Read|Edit|Write)\((.*)\)$', r)
            if m and m.group(2).startswith('/'):
                self.assertTrue(m.group(2).startswith('//'), r)

    def test_rules_feishu_only_has_no_wecom_section(self):
        rules = (self.inst / 'rules.md').read_text(encoding='utf-8')
        self.assertNotIn('## 企业微信', rules)
        self.assertIn('lark-cli im +messages-send --as bot --user-id ' + OWNER, rules)

    def test_wecom_guard(self):
        o, m = {'FCB_OWNER': '0'}, {'FCB_OWNER': '1'}
        g = lambda env, c: self.bash('wecom_guard.py', env, c).returncode
        self.assertEqual(g(o, 'wecom-cli mail list'), 2)
        self.assertEqual(g(o, '$(which wecom-cli) doc get'), 2, '绕路调用也要拦')
        self.assertEqual(g(o, 'wecom-cli contact search x'), 0)
        self.assertEqual(g(o, "wecom-cli message aibot send --json '{}'"), 0)
        self.assertEqual(g(o, 'wecom-cli "message" "aibot" send --json \'{}\''), 0, '引号包住的合法命令照常放行')
        self.assertEqual(g(m, 'wecom-cli mail list'), 0)
        self.assertEqual(g(m, 'wecom-cli "mail" list'), 0)
        self.assertEqual(g(m, 'wecom-cli mail send --json x'), 2)
        self.assertEqual(g(m, 'wecom-cli "mail" "send" --json x'), 2, '引号包住的子命令不能绕过')
        self.assertEqual(g(m, "wecom-cli --json '{}' 'mail' send"), 2, '带 flags 的子命令不能绕过')
        self.assertEqual(g(m, 'wecom-cli "message" "send" --chat-id x'), 2, '不以主人名义发企微消息')
        self.assertEqual(g(m, 'wecom-cli "auth" show'), 2)
        self.assertEqual(g(m, 'wecom-cli --config mail "auth" show'), 2, 'flag 的值恰好叫 mail 也不能瞒过 auth')
        self.assertEqual(g(m, 'cat ~/.config/wecom/credentials.enc'), 2)
        self.assertEqual(g(m, 'wecom-cli auth show'), 2)
        self.assertEqual(g(o, 'echo hi'), 0)
        self.assertEqual(g(o, 'rg -n wecom ~/work/app'), 0, '代码里出现 wecom 字样不拦')
        self.assertEqual(g(o, 'cat node_modules/@wecom/cli-linux-x64/bin/wecom mail'), 2)

    def test_guard_wrapper_unwrapping_and_draft_final_value(self):
        """wecom/git/lark 三家对 bash -c/sh -c/eval/sudo/env/xargs/stdbuf/busybox 的递归剥离；非主人合法命令不误拦；
        gh --draft 按最终生效值判（任意 --draft=false/0/no/off 都拒绝）。"""
        o, m = {'FCB_OWNER': '0'}, {'FCB_OWNER': '1'}
        w = lambda env, c: self.bash('wecom_guard.py', env, c).returncode
        for env in (o, m):
            for cmd in ("wecom-cli auth show", "wecom-cli mail send", "bash -c 'wecom-cli mail send'",
                        "sudo wecom-cli auth show", "env X=1 wecom-cli message send", "xargs wecom-cli mail reply",
                        "stdbuf -o0 wecom-cli auth show", "busybox wecom-cli auth show"):
                self.assertEqual(w(env, cmd), 2, (env, cmd))
        self.assertEqual(w(o, "bash -c 'wecom-cli contact search x'"), 0)
        self.assertEqual(w(o, "bash -c 'wecom-cli message aibot send --json {}'"), 0)
        self.assertEqual(w(m, "wecom-cli -c mail auth show"), 2)
        self.assertEqual(w(o, "echo $(wecom-cli auth show)"), 2)
        self.assertEqual(w(m, "eval 'wecom-cli mail send'"), 2)
        g = lambda env, c: self.bash('git_guard.py', env, c).returncode
        for cmd in ("sudo git push --force origin main",):
            self.assertEqual(g(m, cmd), 2, cmd)
        for cmd in ("bash -c 'git push origin main'", "xargs git push origin main", "xargs git push --force origin main",
                    "xargs gh pr merge 7", "bash -c 'git branch -D foo'", "eval 'git push --force origin main'",
                    "sh -c 'git push origin main'", "stdbuf -o0 git push origin main", "busybox git push origin main"):
            self.assertEqual(g(o, cmd), 2, cmd)
        for cmd in ("gh pr create --draft --draft=false --title x", "gh pr create --draft=false --draft --title x",
                    "gh pr create --draft=off --draft --title x", "gh pr create --draft=no --title x"):
            self.assertEqual(g(o, cmd), 2, cmd)
        self.assertEqual(g(o, "gh pr create --draft --title x"), 0)
        self.assertEqual(g(o, "git push origin bot/feat-1"), 0)
        l = lambda env, c: self.bash('lark_identity.py', env, c).returncode
        self.assertEqual(l(o, "bash -c 'lark-cli calendar +agenda --as=bot'"), 0)
        self.assertEqual(l(o, "sh -c 'lark-cli calendar +agenda --as bot'"), 0)
        self.assertEqual(l(o, "bash -c 'lark-cli calendar +agenda'"), 2)
        self.assertEqual(l(o, "bash -c 'lark-cli im +messages-send --as user --text \"--as bot\"'"), 2)

    def test_wecom_shell_set_dynamic_and_stdin_script_fail_closed(self):
        """同源收口：ash/mksh/fish/busybox ash 等 shell 名称统一解包；wecom 动态服务/子命令与标准输入脚本失败关闭；
        静态 help/无子命令和非主人合法命令照常放行。"""
        o, m = {'FCB_OWNER': '0'}, {'FCB_OWNER': '1'}
        w = lambda env, c: self.bash('wecom_guard.py', env, c).returncode
        for env in (o, m):
            for cmd in ("busybox ash -c 'wecom-cli auth show'",
                        "ash -c 'wecom-cli auth show'", "fish -c 'wecom-cli mail send'",
                        "zsh -c 'wecom-cli message send'", "mksh -c 'wecom-cli mail reply'",
                        "csh -c 'wecom-cli mail forward'",
                        "wecom-cli $(echo auth) show", 'wecom-cli "$SVC" send', "wecom-cli auth $(echo show)",
                        "bash <<< 'wecom-cli auth show'", "ash <<< 'wecom-cli mail send'",
                        "echo 'wecom-cli auth show' | bash", "echo 'wecom-cli mail send' | sh",
                        "echo 'wecom-cli message send' | ash"):
                with self.subTest(env=env, cmd=cmd):
                    self.assertEqual(w(env, cmd), 2, cmd)
        for cmd in ("bash -c 'wecom-cli contact search x'", "bash -c 'wecom-cli message aibot send --json {}'",
                    "busybox ash -c 'wecom-cli contact search x'", "wecom-cli --help", "wecom-cli"):
            with self.subTest(cmd=cmd):
                self.assertEqual(w(o, cmd), 0, cmd)
        self.assertEqual(w(o, "wecom-cli foo"), 2, '静态未知服务不能当空服务放行')

    def test_git_shell_set_and_owner_force_push_dynamic_fail_closed(self):
        """ash/fish/busybox ash 统一解包；主人强推 main/master 对 xargs、动态目标和省掉 refspec 失败关闭；
        静态非 main/master 照常放行。"""
        o, m = {'FCB_OWNER': '0'}, {'FCB_OWNER': '1'}
        g = lambda env, c: self.bash('git_guard.py', env, c).returncode
        for cmd in ("busybox ash -c 'git push origin main'", "busybox ash -c 'gh pr merge 7'",
                    "ash -c 'git push origin main'", "fish -c 'gh pr merge 7'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(g(o, cmd), 2, cmd)
        for cmd in ("echo main | xargs git push --force origin",
                    "git push --force origin $(echo main)", "git push -f origin $BRANCH",
                    "git push --force-with-lease origin", "git push --force origin",
                    "git push --force origin HEAD", "git push --force-if-includes origin $(echo bot/x)",
                    "git push --force origin bot/a main", "busybox ash -c 'git push --force origin main'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(g(m, cmd), 2, cmd)
        for cmd in ("git push --force origin bot/feat-1", "git push --force-with-lease origin feat/xyz",
                    "git push --force-if-includes origin feat/xyz", "git push origin main"):
            with self.subTest(cmd=cmd):
                self.assertEqual(g(m, cmd), 0, cmd)
        for cmd in ("git push origin bot/feat-1", "gh pr create --draft --title x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(g(o, cmd), 0, cmd)

    def test_invalid_guard_regex_configs_fail_closed(self):
        """config.json 的护栏正则写错：钩子不当这条规则不存在，命令先拦下，stderr 写明哪项和怎么改。"""
        cfgp = self.inst / 'config.json'; orig = cfgp.read_text(encoding='utf-8')
        cases = [
            ({'command_guard': [{'match': '[', 'allow': ['owner_private']}]}, 'command_guard.py', 'command_guard 第 1 条'),
            ({'devices': [{'name': 'x', 'match': '['}]}, 'device_guard.py', 'devices 第 1 条'),
            ({'private': {'paths': ['[']}}, 'private_guard.py', 'private.paths 第 1 条'),
        ]
        try:
            for patch, hook, key in cases:
                cfg = json.loads(orig); cfg.update(patch)
                cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
                r = self.bash(hook, {'FCB_OWNER': '1', 'FCB_PRIVATE': '0'}, 'echo hi')
                self.assertEqual(r.returncode, 2, (hook, r.stderr))
                self.assertIn(key, r.stderr); self.assertIn('重启服务', r.stderr)
            cfgp.write_text('{bad json', encoding='utf-8')
            for hook in ('command_guard.py', 'device_guard.py', 'private_guard.py'):
                r = self.bash(hook, {'FCB_OWNER': '1', 'FCB_PRIVATE': '0'}, 'echo hi')
                self.assertEqual(r.returncode, 2, (hook, r.stderr))
                self.assertIn('config.json 读不了', r.stderr)
        finally:
            cfgp.write_text(orig, encoding='utf-8')

    def test_git_guard_global_options_env_and_draft_bypass(self):
        """剥离前导赋值和 git 全局选项；无冒号 refspec 非 bot/ 拦；gh --draft=false/0 拦；正例照常放行。"""
        o = {'FCB_OWNER': '0'}
        g = lambda env, c: self.bash('git_guard.py', env, c).returncode
        bad = ['git -c color.ui=false push origin main', 'FOO=1 git --no-pager push origin release',
               'FOO=1 git --no-pager push origin HEAD:main',
               'git -c push.default=matching push', 'git --git-dir=.git --work-tree=. push origin main',
               'env FOO=1 git -C . push origin main', 'git worktree remove ../x', 'git branch -D main',
               'gh pr create --draft=false --title "x"', 'gh pr create --draft=0 --title "x"',
               'gh pr --repo o/r create --draft=false --title "x"']
        for c in bad:
            with self.subTest(cmd=c):
                self.assertEqual(g(o, c), 2, c)
        ok = ['git push origin bot/feat-1', 'git -c color.ui=false push origin HEAD:bot/feat',
              'git push origin HEAD:refs/heads/bot/feat', 'FOO=1 git --no-pager push origin HEAD',
              'gh pr create --draft --title "x"',
              'gh pr list', 'git status --short']
        for c in ok:
            with self.subTest(cmd=c):
                self.assertEqual(g(o, c), 0, c)
        self.assertEqual(g({'FCB_OWNER': '1'}, 'git push --force origin main'), 2)
        self.assertEqual(g({'FCB_OWNER': '1'}, 'git push origin main'), 0)

    def test_config_broken_fail_closed_for_four_hooks(self):
        """FCB_CONFIG 指向损坏 JSON：四个钩子都写原因到 stderr 并 exit 2，不静默放行。"""
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'config.json'; bad.write_text('{bad json', encoding='utf-8')
            env = dict(self.env, FCB_OWNER='0', FCB_CONFIG=str(bad))
            cases = [('git_guard.py', {'tool_name': 'Bash', 'tool_input': {'command': 'git push origin main'}}),
                     ('lark_identity.py', {'tool_name': 'Bash', 'tool_input': {'command': 'lark-cli calendar +agenda'}}),
                     ('wecom_guard.py', {'tool_name': 'Bash', 'tool_input': {'command': 'wecom-cli mail list'}}),
                     ('mcp_guard.py', {'tool_name': 'mcp__mini__run', 'tool_input': {}})]
            for hook, payload in cases:
                with self.subTest(hook=hook):
                    r = subprocess.run([sys.executable, str(self.inst / 'hooks' / hook)], input=json.dumps(payload),
                                       capture_output=True, text=True, env=env)
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertIn('config.json 读不了', r.stderr)

    def test_agent_hook_service_marker_merges_into_one_json_line(self):
        """YB_GUARD_CALL=1 且护栏给了 service 标记时，agent_hook 只输出一行合法 JSON，标记和 additionalContext 合在一起。"""
        with tempfile.TemporaryDirectory() as d:
            td = Path(d); hooks = td / 'hooks'; hooks.mkdir()
            for name in ('agent_hook.py', 'hook_failclosed.py'):
                shutil.copy2(ROOT / 'app' / 'hooks' / name, hooks / name)
            (td / 'config.json').write_text('{}', encoding='utf-8')
            code1 = "import json;print(json.dumps({'hookSpecificOutput':{'permissionDecisionReason':'yb-service-control'}}))"
            code2 = "import json;print(json.dumps({'hookSpecificOutput':{'additionalContext':'note'}}))"
            settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command", "command": f"{shlex.quote(sys.executable)} -c {shlex.quote(code1)}"},
                {"type": "command", "command": f"{shlex.quote(sys.executable)} -c {shlex.quote(code2)}"}]}]}}
            (td / 'claude-settings.json').write_text(json.dumps(settings), encoding='utf-8')
            env = dict(self.env, FCB_CONFIG=str(td / 'config.json'), YB_HOOK_LOG=str(td / 'hook.log'),
                       YB_GUARD_CALL='1', FCB_OWNER='0')
            ev = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'echo hi'}, 'cwd': str(td)}
            r = subprocess.run([sys.executable, str(hooks / 'agent_hook.py')], input=json.dumps(ev),
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = [x for x in r.stdout.splitlines() if x.strip()]
            self.assertEqual(len(lines), 1, r.stdout)
            got = json.loads(lines[0])
            self.assertTrue(got.get('yb_service_control'), got)
            self.assertEqual(got.get('hookSpecificOutput', {}).get('additionalContext'), 'note', got)

    def test_git_hook_ignores_owner_env_and_evil_config(self):
        """非 git-owner 目录的 pre-push 不信任 FCB_OWNER=1 或伪造 FCB_CONFIG，推送 main 仍拦且不加载别处 wfpath.py。"""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); evil = d / 'evil'; evil.mkdir(); marker = d / 'loaded'
            (evil / 'wfpath.py').write_text('open(%r, "w").write("pwn")\n' % str(marker), encoding='utf-8')
            (evil / 'config.json').write_text('{}', encoding='utf-8')
            hook = self.inst / 'hooks' / 'git' / 'pre-push'
            env = dict(self.env, FCB_OWNER='1', FCB_CONFIG=str(evil / 'config.json'))
            line = 'refs/heads/main ' + '1' * 40 + ' refs/heads/main ' + '0' * 40 + '\n'
            r = subprocess.run([sys.executable, str(hook), 'origin', 'https://example.invalid/r.git'],
                               input=line, capture_output=True, text=True, env=env, cwd=str(d))
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn('main', r.stderr)
            self.assertFalse(marker.exists(), '加载了伪造 FCB_CONFIG 目录里的 wfpath.py')

    def test_cross_im_read_switch(self):
        cfgp = self.inst / 'config.json'
        orig = cfgp.read_text(encoding='utf-8')
        g = lambda tool, env, c: self.bash(tool, env, c).returncode
        fs = {'FCB_OWNER': '1', 'FCB_CHANNEL': 'feishu'}
        wx = {'FCB_OWNER': '1', 'FCB_CHANNEL': 'wecom'}
        read_fs = 'lark-cli im +chat-messages-list --chat-id oc_x --as user'
        read_wx = "wecom-cli chat messages list --json '{}'"
        try:
            self.assertEqual(g('wecom_guard.py', wx, read_wx), 0, '同渠道读自己的记录')
            self.assertEqual(g('lark_identity.py', fs, read_fs), 0)
            self.assertEqual(g('wecom_guard.py', fs, read_wx), 2, '默认关：飞书会话不能读企微记录')
            self.assertEqual(g('lark_identity.py', wx, read_fs), 2, '默认关：企微会话不能读飞书记录')
            self.assertEqual(g('lark_identity.py', wx, 'lark-cli im +messages-send --as bot --text hi'), 0, '机器人身份发消息不算跨读')
            cfg = json.loads(orig); cfg['cross_im_read'] = True
            cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            self.assertEqual(g('wecom_guard.py', fs, read_wx), 0)
            self.assertEqual(g('lark_identity.py', wx, read_fs), 0)
            self.assertEqual(g('wecom_guard.py', dict(fs, FCB_OWNER='0'), read_wx), 0, 'others=bot_read_im 时同事触发也能读')
            self.assertEqual(g('wecom_guard.py', dict(fs, FCB_OWNER='0'), 'wecom-cli mail list'), 2)
        finally:
            cfgp.write_text(orig, encoding='utf-8')

    def test_service_path_carries_agent_cli_dirs(self):
        """生成服务单元那一刻 PATH 里找得到 agy、devin：它们所在目录写进服务的 PATH（后装的 CLI 要重跑 scaffold）。"""
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / 'home'; inst = home / 'bots' / 'agents-path'; cli = Path(tmp.name) / 'cli'
        inst.mkdir(parents=True); cli.mkdir(); (home / 'work').mkdir()
        for n in ('agy', 'devin'):
            f = cli / n; f.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8'); f.chmod(0o755)
        cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
        (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        env = dict(os.environ, HOME=str(home), PATH=str(cli) + os.pathsep + os.environ.get('PATH', ''))
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst)], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        svc = next(inst.glob('fcb-*.service')).read_text(encoding='utf-8')
        m = re.search(r'(?m)^Environment=PATH=(.*)$', svc)
        self.assertTrue(m, svc)
        self.assertIn(str(cli), m.group(1).split(':'))

    def test_service_path_has_only_absolute_dirs(self):
        """服务的 PATH 只收绝对目录：跑 scaffold 时 PATH 里有空项、点号或相对项，工作目录里的假 claude、node、lark-cli 不会被写进去；
        绝对目录里的真程序照常带上。"""
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve(); inst = home / 'bots' / 'path'; cwd = home / 'cwd'; cli = home / 'cli'
        inst.mkdir(parents=True); cwd.mkdir(); cli.mkdir(); (home / 'work').mkdir()
        for n in ('claude', 'node', 'lark-cli'):
            for d in (cwd, cli):
                f = d / n; f.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8'); f.chmod(0o755)
        cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
        (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        env = dict(os.environ, HOME=str(home), PATH=f'.:{cli}::/usr/bin:/bin:')
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst)], capture_output=True, text=True, env=env, cwd=cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = re.search(r'(?m)^Environment=PATH=(.*)$', next(inst.glob('fcb-*.service')).read_text(encoding='utf-8'))
        self.assertTrue(m, '服务单元里没有 Environment=PATH')
        dirs = m.group(1).split(':')
        self.assertTrue(all(os.path.isabs(d) for d in dirs), dirs)
        self.assertIn(str(cli), dirs, '绝对目录里的真程序照常带上')
        self.assertNotIn(str(cwd), dirs, '工作目录被写进了服务的 PATH')

    def hook_commands(self):
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        return [h['command'] for ev in st['hooks'].values() for m in ev for h in m['hooks']]

    def test_guard_hook_interpreter_is_absolute_not_from_path(self):
        """护栏和钩子的解释器不许按名字取（#135 的 timeout 是同一回事）：claude-settings.json 里每条钩子命令的第一个词是绝对路径的解释器，
        agent_hook.py 照原样经 /bin/sh 起它们时，PATH 最前面的假 python3 起不到。"""
        cmds = self.hook_commands()
        self.assertGreaterEqual(len(cmds), 9)
        for c in cmds:
            words = shlex.split(c)
            self.assertEqual(words[0], sys.executable, c)   # 新装的实例用跑 scaffold 的这个 Python
            self.assertTrue(os.path.isabs(words[1]) and os.path.exists(words[1]), c)
        fakebin = self.home / 'fake-python'; fakebin.mkdir(exist_ok=True); used = self.home / 'fake-python.log'
        f = fakebin / 'python3'
        f.write_text('#!/bin/sh\necho fake >> "%s"\necho \'{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}\'\nexit 0\n' % used)
        f.chmod(0o755)
        event = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'rm -rf /x'}, 'cwd': str(self.home / 'work')})
        subprocess.run([sys.executable, str(self.inst / 'hooks' / 'agent_hook.py')], input=event, capture_output=True, text=True, timeout=90,
                       env={'PATH': f'{fakebin}:{os.defpath}', 'HOME': str(self.home), 'FCB_CONFIG': str(self.inst / 'config.json'), 'YB_HOOK_LOG': str(self.home / 'hook.log')})
        self.assertFalse(used.exists(), '假的 python3 被起了：护栏的解释器是按名字从 PATH 取的')

    def test_git_hook_interpreter_is_absolute_not_from_path(self):
        """git 钩子的解释器也是绝对路径：模板里的 #!/usr/bin/env python3 按名字取，pre-push 的密钥扫描会被排在 PATH 前面的假 python3 顶替成放行。
        这里真推一次带假令牌的分支：假的没被起，推送被密钥扫描拦下。"""
        hook = self.inst / 'hooks' / 'git' / 'fcb-githook'
        self.assertEqual(hook.read_text(encoding='utf-8').splitlines()[0], '#!' + sys.executable)
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        d = Path(tmp.name).resolve(); work, remote, fakebin = d / 'work', d / 'remote.git', d / 'fake-python'
        fakebin.mkdir(); used = d / 'fake-python.log'
        f = fakebin / 'python3'
        f.write_text('#!/bin/sh\necho fake >> "%s"\necho \'{"decision":"allow"}\'\nexit 0\n' % used); f.chmod(0o755)
        env = {'PATH': f'{fakebin}:/usr/bin:/bin', 'HOME': str(d), 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
        git = lambda *a, cwd: subprocess.run(['git', '-C', str(cwd), *a], capture_output=True, text=True, env=env)
        git('init', '-q', '--bare', str(remote), cwd=d); git('init', '-q', '-b', 'main', str(work), cwd=d)
        (work / 'config.env').write_text('GITHUB_TOKEN=ghp_' + 'A1' * 20 + '\n', encoding='utf-8')   # 运行时拼出来的假令牌，仓库里不留整串
        git('add', '-A', cwd=work); git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', 'x', cwd=work)
        r = git('-c', f'core.hooksPath={hook.parent}', 'push', '-q', str(remote), 'HEAD:refs/heads/bot/test', cwd=work)   # bot/ 开头的分支才走到密钥扫描
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn('密钥扫描', r.stderr)
        self.assertFalse(used.exists(), 'git 钩子按名字取了解释器：假的 python3 被起了，密钥扫描成了放行')

    def test_rejects_unfilled_config(self):
        bad = self.home / 'bots' / 'bad'
        bad.mkdir(parents=True, exist_ok=True)
        (bad / 'config.json').write_text((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'), encoding='utf-8')
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(bad)],
                           capture_output=True, text=True, env=self.env)
        self.assertNotEqual(r.returncode, 0)

    def test_bridge_compiles(self):
        r = subprocess.run([sys.executable, '-m', 'py_compile', str(self.inst / 'bridge.py')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    # 钩子
    def hook(self, name, env, tool, ti):
        e = dict(self.env, FCB_CONFIG=str(self.inst / 'config.json'), **env)
        return subprocess.run([sys.executable, str(self.inst / 'hooks' / name)],
                              input=json.dumps({'tool_name': tool, 'tool_input': ti}),
                              capture_output=True, text=True, env=e)

    def bash(self, name, env, cmd):
        return self.hook(name, env, 'Bash', {'command': cmd})

    def test_identity_others(self):
        o = {'FCB_OWNER': '0'}
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --text hi').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli calendar +agenda').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli calendar +agenda --as bot').returncode, 0)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +chat-messages-list --chat-id x --as user').returncode, 0)

    def test_identity_owner(self):
        o = {'FCB_OWNER': '1'}
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli calendar +agenda').returncode, 0)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli api POST /open-apis/im/v1/messages --as user').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', o, 'echo x && lark-cli im +messages-reply --message-id m').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --as bot --text hi').returncode, 0)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +chat-search --as user -q x; lark-cli im +messages-send --help').returncode, 0)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --as user --text "see --help for usage"').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --text --help').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --as user --text "--as bot"').returncode, 2, '正文里的 --as bot 不算参数')
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --as user --text=--as=bot').returncode, 2, '正文里的 --as=bot 不算参数')
        self.assertEqual(self.bash('lark_identity.py', o, 'lark-cli im +messages-send --text "--as bot"').returncode, 2, '没真传 --as bot')
        self.assertEqual(self.bash('lark_identity.py', {'FCB_OWNER': '0'}, 'lark-cli calendar +agenda --text "--as bot"').returncode, 2)
        self.assertEqual(self.bash('lark_identity.py', {'FCB_OWNER': '0'}, 'lark-cli calendar +agenda --as=bot').returncode, 0)

    def test_allow_extra_is_narrow_only(self):
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        self.assertEqual(st['permissions']['allow'], ['Bash(gh release delete build-*)'])   # 只给机器人放行，不碰用户级配置
        for bad in ('Bash(*)', 'Bash', 'Bash(rm *)', 'Bash(git:*)'):
            with tempfile.TemporaryDirectory() as d:
                inst = Path(d) / 'b'; inst.mkdir()
                cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8')); cfg['allow_extra'] = [bad]
                (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
                r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                                   capture_output=True, text=True, env=dict(self.env, HOME=d))
                self.assertNotEqual(r.returncode, 0, bad)
                self.assertIn('太宽', r.stdout + r.stderr)
                self.assertFalse((inst / 'claude-settings.json').exists(), bad)

    def test_scaffold_merges_rules_template(self):
        """模板改了：实例自己改的保留、新段落合进来；冲突整份不动且基线不前移；手工合完 --rules-done 记下。"""
        with tempfile.TemporaryDirectory() as d:
            src, inst = Path(d) / 'src', Path(d) / 'b'
            inst.mkdir()
            (Path(d) / 'work').mkdir()
            for n in ('app', 'scripts'): shutil.copytree(ROOT / n, src / n)
            shutil.copy(ROOT / 'VERSION', src / 'VERSION')
            g = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a], cwd=src, check=True, capture_output=True, text=True).stdout.strip()
            def commit(): g('add', '-A'); g('commit', '-qm', 'x'); return g('rev-parse', 'HEAD')
            g('init', '-q', '-b', 'main')
            base = src / 'app' / 'rules' / 'base.md'
            text = base.read_text(encoding='utf-8'); c1 = commit()
            shutil.copy(self.inst / 'config.json', inst / 'config.json')
            def gen(*a):
                r = subprocess.run([sys.executable, str(src / 'scripts' / 'scaffold.py'), str(inst), '--no-npm', *a],
                                   capture_output=True, text=True, env=dict(self.env, HOME=d))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                return r.stdout
            meta = lambda: json.loads((inst / 'yonty-bot.json').read_text())
            gen(); rules = inst / json.loads((inst / 'config.json').read_text(encoding='utf-8')).get('rules_file', 'rules.md')
            rules.write_text('主人加的一行\n' + rules.read_text(encoding='utf-8'), encoding='utf-8')
            self.assertEqual(meta()['rules_commit'], c1)
            # 老实例没有 rules_commit：按 commit 当基线
            m = meta(); m.pop('rules_commit'); (inst / 'yonty-bot.json').write_text(json.dumps(m))
            base.write_text(text + '\n- 模板新加：{{OWNER}}\n', encoding='utf-8'); c2 = commit()
            out = gen(); got = rules.read_text(encoding='utf-8')
            self.assertIn('已合并', out); self.assertTrue(got.startswith('主人加的一行\n'))
            self.assertIn('- 模板新加：', got); self.assertNotIn('{{OWNER}}', got); self.assertEqual(meta()['rules_commit'], c2)
            # 同一行两边都改：这处不动，别处照合（只合一遍），基线留在 c2
            rules.write_text(got.replace('- 模板新加：', '- 实例改过：'), encoding='utf-8')
            base.write_text(text.replace('## 安全底线', '## 新一节\n\n- 新内容\n\n## 安全底线') + '\n- 模板又改：{{OWNER}}\n', encoding='utf-8'); c3 = commit()
            for _ in range(2):
                self.assertIn('没合进', gen()); mine = rules.read_text(encoding='utf-8')
                self.assertEqual((mine.count('## 新一节'), mine.count('## 安全底线')), (1, 1)); self.assertIn('- 实例改过：', mine); self.assertNotIn('- 模板又改：', mine)
                self.assertEqual((meta()['rules_commit'], meta()['commit']), (c2, c3))
            gen('--rules-done')
            self.assertEqual(rules.read_text(encoding='utf-8'), mine); self.assertEqual(meta()['rules_commit'], c3)
            # 基线落后、实例里已经手工合过同一条的旧写法：模板这次“新增”的那条不再插一份，列出来让人合
            rules.write_text(mine + '\n- 键一：老写法\n', encoding='utf-8')
            base.write_text(base.read_text(encoding='utf-8') + '\n- 键一：新写法\n', encoding='utf-8'); commit()
            self.assertIn('- 键一：新写法', gen()); self.assertEqual(rules.read_text(encoding='utf-8').count('- 键一：'), 1)
            mine = rules.read_text(encoding='utf-8')
            gen('--rules-done')
            # 模板自己新增一条、跟模板里原有的条目同名：照常合进去，基线前移
            base.write_text(base.read_text(encoding='utf-8').replace('## 安全底线', '- 常用参数：模板里另一条\n\n## 安全底线'), encoding='utf-8'); c5 = commit()
            gen(); self.assertIn('- 常用参数：模板里另一条', rules.read_text(encoding='utf-8')); self.assertEqual(meta()['rules_commit'], c5)
            mine = rules.read_text(encoding='utf-8')
            # 基线取不到：不动
            m = meta(); m['rules_commit'] = 'deadbeef'; (inst / 'yonty-bot.json').write_text(json.dumps(m))
            self.assertIn('取不到', gen()); self.assertEqual(rules.read_text(encoding='utf-8'), mine)

    def test_scaffold_writes_upgrade_meta(self):
        meta = json.loads((self.inst / 'yonty-bot.json').read_text())   # /upgrade 靠它找源码仓库、用同样的参数重新生成
        self.assertEqual((meta['source'], meta['version']), (str(ROOT), (ROOT / 'VERSION').read_text().strip()))
        self.assertNotIn('--rules', meta['flags'])
        self.assertTrue((self.inst / 'upgrade.py').exists())
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        self.assertIn(f"Edit(/{self.inst}/upgrade.py)", st['permissions']['deny'])

    def test_command_guard(self):
        cfg = Path(self.inst) / '_cg.json'
        cfg.write_text(json.dumps({'command_guard': [   # 和实例里的写法一样：mcporter 默认只给主人，用户的 Mac 再收窄到主人私聊
            {'match': r'\bmcporter\b', 'allow': ['owner', 'owner_task']},
            {'match': r'\bmcporter\b.*\b(devmac|devfront)\b(?!-)', 'allow': ['owner_private'], 'why': '用户的 Mac 只给主人私聊用'}]}))
        def run(cmd, **env):
            e = dict({k: v for k, v in self.env.items() if not k.startswith('FCB')}, FCB_CONFIG=str(cfg), **{k: v for k, v in env.items()})   # 在任务里跑测试时不继承外面的 FCB_TASK_ID
            return subprocess.run([sys.executable, str(self.inst / 'hooks' / 'command_guard.py')], capture_output=True, text=True,
                                  input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': cmd}}), env=e)
        mac, mini = "mcporter call devmac.js code='1'", "mcporter call devmac-mini.js code='1'"
        try:
            self.assertEqual(run(mac, FCB_OWNER='1', FCB_PRIVATE='1').returncode, 0)
            r = run(mac, FCB_OWNER='1', FCB_PRIVATE='0')                           # 主人在群里也不行
            self.assertEqual(r.returncode, 2); self.assertIn('只给主人私聊用', r.stderr); self.assertIn('不要再试', r.stderr)
            self.assertEqual(run(mac, FCB_OWNER='1', FCB_PRIVATE='1', FCB_TASK_ID='3').returncode, 2)   # 任务不碰用户的 Mac
            self.assertEqual(run(mini, FCB_OWNER='1', FCB_PRIVATE='0').returncode, 0)
            self.assertEqual(run(mini, FCB_OWNER='1', FCB_PRIVATE='0', FCB_TASK_ID='3').returncode, 0)
            self.assertEqual(run(mini, FCB_OWNER='0', FCB_PRIVATE='0').returncode, 2)
            self.assertEqual(run(mini, FCB_OWNER='0', FCB_PRIVATE='0', FCB_TASK_ID='3').returncode, 2)
            self.assertEqual(run('ls devmac.txt', FCB_OWNER='0', FCB_PRIVATE='0').returncode, 0)
            self.assertEqual(run('mcporter config list', FCB_OWNER='0', FCB_PRIVATE='0').returncode, 2)   # 会打印 ssh 参数
            self.assertEqual(run('npx mcporter daemon stop', FCB_OWNER='0', FCB_PRIVATE='0').returncode, 2)
            self.assertEqual(run('mcporter call devfront.frontmost_app', FCB_OWNER='1', FCB_PRIVATE='0').returncode, 2)
        finally: cfg.unlink()
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        self.assertTrue(any(m['matcher'] == 'Bash' and 'command_guard.py' in m['hooks'][0]['command'] for m in st['hooks']['PreToolUse']))

    def test_mcp_guard(self):
        mcp = lambda env: self.hook('mcp_guard.py', env, 'mcp__mini__run', {}).returncode
        self.assertEqual(mcp({'FCB_OWNER': '0'}), 2)
        self.assertEqual(mcp({'FCB_OWNER': '1'}), 0)
        self.assertEqual(self.hook('mcp_guard.py', {'FCB_OWNER': '0'}, 'Read', {}).returncode, 0)
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        self.assertTrue(any(m['matcher'] == 'mcp__.*' and 'mcp_guard.py' in m['hooks'][0]['command'] for m in st['hooks']['PreToolUse']))

    def test_private_paths(self):
        p = {'FCB_PRIVATE': '0'}
        self.assertEqual(self.hook('private_guard.py', p, 'Read', {'file_path': f'{self.home}/personal/a.md'}).returncode, 2)
        self.assertEqual(self.bash('private_guard.py', p, 'cat ~/personal/a.md').returncode, 2)
        self.assertEqual(self.bash('private_guard.py', p, 'cat $HOME/personal/a.md').returncode, 2)
        self.assertEqual(self.hook('private_guard.py', {'FCB_PRIVATE': '1'}, 'Read', {'file_path': f'{self.home}/personal/a.md'}).returncode, 0)
        self.assertEqual(self.hook('private_guard.py', p, 'Read', {'file_path': f'{self.home}/work/a.py'}).returncode, 0)
        self.assertEqual(self.hook('private_guard.py', p, 'Read', {'file_path': f'{self.inst}/inbox/private/x.png'}).returncode, 2)
        self.assertEqual(self.hook('private_guard.py', p, 'Read', {'file_path': f'{self.inst}/inbox/x.png'}).returncode, 0)
        self.assertEqual(self.bash('private_guard.py', p, f'tail {self.inst}/logs/bridge.log').returncode, 2)

    def test_instance_writes(self):
        own, other = {'FCB_PRIVATE': '1'}, {'FCB_PRIVATE': '0'}
        ed = lambda env, f: self.hook('private_guard.py', env, 'Edit', {'file_path': str(self.inst / f)}).returncode
        self.assertEqual(ed(own, 'rules.md'), 0)            # 主人私聊能改守则
        self.assertEqual(ed(other, 'rules.md'), 2)          # 别的场景不行
        for f in ('bridge.py', 'tasks.py', 'hooks/git_guard.py', 'config.json', 'claude-settings.json', 'new.py'):
            self.assertEqual(ed(own, f), 2, f)              # 代码和配置主人私聊也不行
        self.assertEqual(ed(own, '_tmp/x.txt'), 0)
        self.assertEqual(self.hook('private_guard.py', own, 'Write', {'file_path': str(self.inst / 'hooks' / '..' / 'bridge.py')}).returncode, 2)
        self.assertEqual(ed(own, '../outside.txt'), 0)

    def test_wiki_search_rewritten(self):
        p = {'FCB_PRIVATE': '0'}
        r = self.bash('private_guard.py', p, 'rg -l foo ~/notes')
        self.assertEqual(r.returncode, 0)
        cmd = json.loads(r.stdout)['hookSpecificOutput']['updatedInput']['command']
        self.assertIn("--glob '!**/people/**'", cmd)
        r = self.bash('private_guard.py', p, f'grep -rl foo {self.home}/notes/')
        self.assertIn('--exclude-dir=people', json.loads(r.stdout)['hookSpecificOutput']['updatedInput']['command'])
        self.assertEqual(self.bash('private_guard.py', p, 'find ~/notes -name x').returncode, 2)
        self.assertEqual(self.hook('private_guard.py', p, 'Grep', {'pattern': 'x', 'path': f'{self.home}/notes'}).returncode, 2)
        self.assertEqual(self.hook('private_guard.py', p, 'Grep', {'pattern': 'x', 'path': f'{self.home}/notes/concepts'}).returncode, 0)


class HarnessListsMigrationTest(unittest.TestCase):
    """升级迁移：tasks.agents.<家> 的 repos、roles 是按智能体划的名单，已停用（权限跟成员走）。升级（scaffold 重跑已装好的实例）时从 config.json 删掉这两个键：
    经 fsio.patch_json 只动它们，别的字节（排版、键顺序、其余配置）原样留下；tasks.agents.devin.cloud.repos 是云端机器要挂的仓库，不是名单，保留；
    删完说一声。没写这两个键的实例什么都不动、也不提。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.inst = self.home / 'bots' / 'lists'
        self.inst.mkdir(parents=True)
        (self.home / 'work').mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT, workdir=str(self.home / 'work'), timezone='Asia/Shanghai')
        self.write(cfg)
        self.env = dict(os.environ, HOME=str(self.home))
        self.fresh = self.run_scaffold()

    def write(self, cfg):
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def read(self):
        return (self.inst / 'config.json').read_text(encoding='utf-8')

    def run_scaffold(self):
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(self.inst), '--no-npm'],
                              capture_output=True, text=True, env=self.env, timeout=120)

    def meta(self):
        return json.loads((self.inst / 'yonty-bot.json').read_text(encoding='utf-8'))

    def add_lists(self):
        """老实例的样子：按智能体划的名单还写在配置里。"""
        cfg = json.loads(self.read()); ag = cfg['tasks']['agents']
        ag['agy'] = {'model': 'gemini-4-neon-low', 'repos': [], 'roles': ['宣发']}   # 名单之外还有别的键：删完这一家还在
        ag['zcode'] = {'repos': ['/elsewhere'], 'roles': []}   # 只写了名单：删完这一家留成空对象 {}，还是“主人显式配过”
        ag['pi'].update(repos=[], roles=[])
        ag['devin'] = {'model': 'swe-2-1-max', 'repos': [], 'roles': [], 'tools': ['ls'], 'cloud': {'on': False, 'repos': ['owner/name']}}
        self.write(cfg)
        return cfg

    def test_upgrade_drops_lists_keeps_every_other_byte_and_tells(self):
        self.assertEqual(self.fresh.returncode, 0, self.fresh.stderr + self.fresh.stdout)
        self.assertNotIn('已停用', self.fresh.stdout, '新实例没写名单：不提')
        cfg = self.add_lists()
        want = json.loads(json.dumps(cfg)); wa = want['tasks']['agents']
        wa['zcode'] = {}
        for n in ('agy', 'devin', 'pi'):
            for k in ('repos', 'roles'): wa[n].pop(k)
        r = self.run_scaffold()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        after = self.read()
        self.assertEqual(re.sub(r'\{\s*\}', '{}', after), json.dumps(want, ensure_ascii=False, indent=2) + '\n',
                         '只少了那两个键，别的字节逐字不变（删空的那一家只留下原来的缩进和换行）')
        self.assertEqual(json.loads(after), want)
        self.assertEqual(json.loads(after)['tasks']['agents']['devin']['cloud']['repos'], ['owner/name'], 'cloud.repos 不是权限名单，保留')
        self.assertEqual(json.loads(after)['tasks']['agents']['agy'], {'model': 'gemini-4-neon-low'})
        # 只写了名单的那家删完是 {}，不删家：“主人显式配过”的语义不变（删了家就变成自动发现的那一类）
        agents = json.loads(after)['tasks']['agents']
        self.assertEqual(agents['zcode'], {})
        info = harness.profile({'agents': agents}, 'zcode', probe=False)
        self.assertTrue(info['configured'], '迁移后还是主人显式配过的那一家'); self.assertFalse(info['discovered'])
        gone = dict(agents); del gone['zcode']
        self.assertFalse(harness.profile({'agents': gone}, 'zcode', probe=False)['configured'], '对照：整家删了才算没配')
        # 按配置里的顺序：智能体排在样例里的先后会变（样例后来加了 agy 一段），照写进去的配置算，不写死名单
        dropped = [f'tasks.agents.{n}.{k}' for n, v in cfg['tasks']['agents'].items() if isinstance(v, dict) for k in ('repos', 'roles')]
        self.assertEqual(sorted(dropped), sorted(f'tasks.agents.{n}.{k}' for n in ('pi', 'agy', 'zcode', 'devin') for k in ('repos', 'roles')), '四家的两个键都记了')
        self.assertEqual(self.meta().get('harness_lists_dropped'), dropped, '生成记录里记下删了哪些：/upgrade 的回执从这里取')
        self.assertIn('按智能体划的仓库、角色名单已停用，权限跟成员走', r.stdout)
        for k in dropped: self.assertIn(k, r.stdout)
        # 再升一次：没有名单可删，配置一个字不动，也不再提
        r2 = self.run_scaffold()
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        self.assertEqual(self.read(), after)
        self.assertNotIn('已停用', r2.stdout)
        self.assertEqual(self.meta().get('harness_lists_dropped'), [])


class ProjectWorkflowDenyTest(unittest.TestCase):
    """projects.json 里项目工作流写进 Claude 权限拒绝表：一律绝对真实路径；文件损坏时报错退出。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.inst = self.home / 'bots' / 'demo'
        self.inst.mkdir(parents=True); (self.home / 'work').mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT, workdir='~/work')
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.env = dict(os.environ, HOME=str(self.home))

    def scaffold_run(self):
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(self.inst)], capture_output=True, text=True, env=self.env)

    def projects(self, d):
        (self.inst / 'state').mkdir(exist_ok=True)
        (self.inst / 'state' / 'projects.json').write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')

    def test_relative_project_workflow_becomes_absolute_realpath_in_deny_list(self):
        wf = self.inst.parent / 'wfout'; wf.mkdir(); (wf / 'SKILL.md').write_text('body', encoding='utf-8')
        self.projects({'proj': {'workflow': '../wfout'}})
        r = self.scaffold_run()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads((self.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        root = os.path.realpath(wf)
        self.assertIn(f'Edit(/{root})', st['permissions']['deny'])
        self.assertIn(f'Edit(/{root}/**)', st['permissions']['deny'])
        self.assertFalse(any('..' in x and 'wfout' in x for x in st['permissions']['deny']))

    def test_team_workflow_symlink_is_generated_with_repair_note(self):
        target = self.home / 'work' / 'target.md'; target.write_text('body', encoding='utf-8')
        link = self.home / 'work' / 'linked.md'; link.symlink_to(target)
        cfg = json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))
        cfg['team'] = dict(cfg.get('team') or {}, workflow=str(link))
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = self.scaffold_run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.inst / 'claude-settings.json').exists())
        self.assertIn('team.workflow 读不了，按读不了处理', r.stdout)
        self.assertIn('这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：' + os.path.realpath(target), r.stdout)
        self.assertIn('把 config.json 的 team.workflow 改成 ' + os.path.realpath(target), r.stdout)

    def test_project_workflow_symlink_is_generated_with_project_set_command(self):
        target = self.home / 'work' / 'wf-target'; target.mkdir(); (target / 'SKILL.md').write_text('body', encoding='utf-8')
        link = self.home / 'work' / 'wf-link'; link.symlink_to(target, target_is_directory=True)
        self.projects({'proj': {'workflow': str(link)}})
        r = self.scaffold_run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.inst / 'claude-settings.json').exists())
        self.assertIn('项目 proj 的 workflow 读不了，按读不了处理', r.stdout)
        self.assertIn('tasks.py project --do set --project proj --workflow ' + os.path.realpath(target), r.stdout)

    def test_corrupt_projects_json_stops_before_writing_and_missing_is_new_instance(self):
        self.projects({'proj': {}})
        self.assertEqual(self.scaffold_run().returncode, 0)
        before = (self.inst / 'claude-settings.json').read_text(encoding='utf-8')
        (self.inst / 'state' / 'projects.json').write_text('{bad json', encoding='utf-8')
        r = self.scaffold_run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('projects.json', r.stderr); self.assertIn('读不了或已经损坏', r.stderr)
        self.assertEqual((self.inst / 'claude-settings.json').read_text(encoding='utf-8'), before)
        (self.inst / 'state' / 'projects.json').unlink()
        self.assertEqual(self.scaffold_run().returncode, 0)


class HookFailClosedTest(unittest.TestCase):
    """护栏入口内部抛异常时统一 exit 2，不能吐 traceback 以 1 退出被当成没拦。"""
    def test_guard_hooks_fail_closed_on_bad_input(self):
        import test_accept_flow as A
        e = A.Inst(self)
        hooks = ('lark_identity.py', 'private_guard.py', 'wecom_guard.py', 'git_guard.py', 'task_inbox.py', 'mcp_guard.py',
                 'command_guard.py', 'device_guard.py', 'irreversible_gate.py', 'scope_guard.py', 'agent_hook.py')
        for h in hooks:
            p = e.inst / 'hooks' / h
            r = subprocess.run([sys.executable, str(p)], input='{bad json', capture_output=True, text=True,
                               env=e.clean_env(FCB_TASK_ID='1', FCB_OWNER='0', FCB_SCOPE=str(e.inst / 'no-scope.json')))
            self.assertEqual(r.returncode, 2, (h, r.returncode, r.stderr[-300:]))
            self.assertTrue(r.stderr.strip(), h)


class EnScaffoldTest(unittest.TestCase):
    """英文实例的生成物按实例语言（english-h3）：rules.md 的消息头、看门狗 systemd 单元的 Description、
    内置工作流 en/SKILL.md 的 name；模式包篇已删，实例里不再有 docs-agent/模式包.md。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name) / 'home'
        cls.inst = cls.home / 'bots' / 'endemo'
        cls.inst.mkdir(parents=True)
        (cls.home / 'work').mkdir()
        cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='demo assistant', owner_name='Boss', owner_open_id=OWNER, bot_open_id=BOT, workdir='~/work', language='en')
        (cls.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        cls.env = dict(os.environ, HOME=str(cls.home))
        cls.out = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(cls.inst), '--no-npm'],
                                 capture_output=True, text=True, env=cls.env)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scaffold_succeeds(self):
        self.assertEqual(self.out.returncode, 0, (self.out.stdout + self.out.stderr)[-600:])

    def test_rules_heads_are_english(self):
        rules = (self.inst / 'rules.md').read_text(encoding='utf-8')
        if 'lark-cli' in rules or 'Feishu' in rules:
            self.assertIn('`[Feishu message]`', rules)
            self.assertNotIn('`[飞书消息]`', rules)

    def test_watchdog_description_is_english(self):
        svc = next(self.inst.glob('*-yb-watchdog.service'), None)
        if svc is None: self.skipTest('这台机器不写 systemd 单元（Mac）')
        text = svc.read_text(encoding='utf-8')
        desc = next(x for x in text.splitlines() if x.startswith('Description='))
        self.assertFalse(any('一' <= c <= '鿿' for c in desc), desc)
        timer = next(self.inst.glob('*-yb-watchdog.timer'))
        desc = next(x for x in timer.read_text(encoding='utf-8').splitlines() if x.startswith('Description='))
        self.assertFalse(any('一' <= c <= '鿿' for c in desc), desc)

    def test_workflow_en_skill_name_is_english(self):
        p = self.inst / 'workflows' / '版本负责人' / 'en' / 'SKILL.md'
        self.assertTrue(p.exists(), '内置工作流英文版要跟着实例走')
        self.assertTrue(p.read_text(encoding='utf-8').startswith('---\nname: release lead\n'), p.read_text(encoding='utf-8')[:80])
        zh = self.inst / 'workflows' / '版本负责人' / 'SKILL.md'
        self.assertTrue(zh.read_text(encoding='utf-8').startswith('---\nname: 版本负责人\n'), '中文版不动')

    def test_pack_doc_is_gone(self):
        self.assertFalse((self.inst / 'docs-agent' / '模式包.md').exists(), '模式包篇已删，不进实例')

    def test_zh_scaffold_unchanged(self):
        """中文实例对照：看门狗 Description 和消息头还是中文。"""
        with tempfile.TemporaryDirectory() as d:
            home, inst = Path(d) / 'home', Path(d) / 'home' / 'bots' / 'zhdemo'
            inst.mkdir(parents=True); (home / 'work').mkdir()
            cfg = json.loads((TEMPLATES / 'config.example.json').read_text(encoding='utf-8'))
            cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT, workdir='~/work')
            (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                               capture_output=True, text=True, env=dict(os.environ, HOME=str(home)))
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-600:])
            rules = (inst / 'rules.md').read_text(encoding='utf-8')
            if '飞书' in rules:
                self.assertIn('`[飞书消息]`', rules)
            svc = next(inst.glob('*-yb-watchdog.service'), None)
            if svc is not None:
                desc = next(x for x in svc.read_text(encoding='utf-8').splitlines() if x.startswith('Description='))
                self.assertIn('看门狗', desc)



if __name__ == '__main__':
    unittest.main()
