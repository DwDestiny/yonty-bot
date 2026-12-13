"""设备钩子：套壳、拆开、引号拼接、变量展开的写法照样拦；命令太长按拦处理；设备侧包装脚本拒绝 claude。

Input:  test_accept_flow.Inst 生成的临时实例（假设备名 devcli），用假输入跑钩子
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import sys
import os
import json
import subprocess
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import DeliveryBase, InstBase  # noqa: E402
from test_accept_flow import Inst  # noqa: E402

# 套在设备命令外面的写法，{} 换成设备命令
WRAPS = ('timeout 5 {}', 'nice -n 5 {}', 'stdbuf -oL {}', 'setsid {}', 'setsid -f timeout 3 {}', 'ssh host {}', "ssh host '{}'", 'env -u FOO {}',
         'sudo -u bob {}', 'echo $({})', 'echo `{}`', 'echo "$({})"', 'echo "a $(true; {}) b"', '/usr/local/bin/{}', 'timeout 5 /opt/x/{}',
         'f() {{ {}; }}; f', 'function f {{ {}; }}; f', 'case x in x) {};; esac', 'case x in (x) timeout 1 {};; esac', '(timeout 3 {})', 'cat <({})',
         'watch -n1 {}', 'flock x.lock {}', 'nohup timeout 5 {} &', "sh -c 'timeout 5 {}'", "bash -lc 'nice {}'", "echo '{}' | sh",
         "echo '{}' | timeout 9 bash", "alias d='{}'\nd", "X=1 timeout 5 {}", 'find . -maxdepth 0 -exec {} \\;', "GIT_PAGER='{}' git log",
         "git -c core.pager='{}' log", "eval 'timeout 5 {}'", "trap '{}' EXIT", 'ls; timeout 5 {}', 'true && nice {}', "rg --pre '{}' x .")
# 设备命令名本身拆开写
NAMES = ('"devcli"', "'devcli'", 'dev\\cli', "d''evcli", 'd"ev"cli', "$'\\x64evcli'", '$(printf dev)cli', '`echo dev`cli', 'dev$()cli', 'dev${{Z}}cli',
         'timeout 5 "devcli"', 'env -u A d""evcli', 'command -p devcli', 'exec -a x devcli', 'dev\\\ncli')


class DeviceRedlineTest(InstBase):
    """第 6 项：sh -c、变量展开、eval 包一层照样拦；MCP 路径查参数；设备侧包装脚本拒绝 claude。"""

    def g(self, cmd):
        return self.e.bash('device_guard.py', cmd, FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p').returncode

    def test_wrapped_and_expanded_forms_blocked(self):
        for cmd in ('sh -c "devcli run claude"', "bash -lc 'devcli run claude -p hi'", 'D=devcli; $D run claude',
                    'export D=devcli && ${D} run claude', 'eval "devcli run claude"', 'X=claude; devcli run $X',
                    '$(echo devcli) run claude'):
            self.assertEqual(self.g(cmd), 2, cmd)
        self.assertEqual(self.g('devcli list'), 0)
        self.assertEqual(self.g('grep claude notes.md'), 0, '不碰设备的命令照常')

    def test_heredoc_body_is_text_command_line_judged(self):
        """真机第四轮：成员用 heredoc 交回，正文里贴了两个代码块（三个反引号）和 $(…)、“运行 claude”这类文字，以前被设备钩子当成“命令替换、
        命令里有 claude”拦下（任务 failed/BLOCKED）。现在行末 heredoc 的正文当文字，只判命令本身（判法跟别的护栏共用一份 wfpath.cut_heredocs）：
        heredoc 之前那部分有设备命令和 claude、结束标记之后接的命令里有，照拦；正文交给 sh 这类拿标准输入当程序跑的命令的、不加引号的正文里带 $(…)
        （bash 会展开）、没有结束标记的，正文就是命令，照拦。"""
        tp, body = f'{self.e.inst}/tasks.py', '做完了。\n```bash\necho ok\n```\n\n```python\nprint(1)\n```\n没运行 claude，`claude -p` 只是说明；$(ls) 也是文字。'
        text = [f"python3 {tp} handback --task p#1 <<'EOF'\n{body}\nEOF", f"python3 {tp} handback --task p#1 <<-'EOF'\n\t{body}\n\tEOF",
                f"python3 {tp} handback --task p#1 <<EOF\n没运行 claude，也没跑 devcli\nEOF"]
        for cmd in text:
            with self.subTest(cmd=cmd): self.assertEqual(self.g(cmd), 0, 'heredoc 正文是文字，设备钩子不该拦')
        blocked = [f"devcli run claude <<'EOF'\n说明\nEOF", f"echo $(devcli run claude) <<'EOF'\nx\nEOF",   # 命令本身
                   f"python3 {tp} handback --task p#1 <<'EOF'\nx\nEOF\ndevcli run claude", f"python3 {tp} handback --task p#1 <<'EOF'\nx\nEOF && X=$(devcli run claude)",   # 结束标记之后接的命令
                   f"bash <<'EOF'\ndevcli run claude\nEOF", f"devcli sh <<'EOF'\nclaude -p hi\nEOF", f"devcli list <<'EOF'\n```claude```\n$(devcli run claude)\nEOF",   # 交给的不是收文字的命令：整段照判
                     # 正文交给拿标准输入当程序跑的命令
                   f"python3 {tp} handback --task p#1 <<EOF\n$(devcli run claude)\nEOF", f"python3 {tp} handback --task p#1 <<'EOF'\ndevcli run claude\nEOFX"]   # 不加引号的正文里有 $(…)：bash 会展开；没有结束标记
        for cmd in blocked:
            with self.subTest(cmd=cmd): self.assertEqual(self.g(cmd), 2, '命令本身、结束标记之后的命令里有设备命令和 claude 的要拦')

    def test_mcp_path_checked(self):
        import importlib.util
        cfg = json.loads((self.e.inst / 'config.json').read_text()); cfg['devices'][0]['mcp'] = 'devmcp'
        (self.e.inst / 'config.json').write_text(json.dumps(cfg))
        r = self.e.hook('mcp_guard.py', 'mcp__devmcp__run', {'command': 'open https://claude.ai'}, FCB_OWNER=1)
        self.assertEqual(r.returncode, 2, r.stderr); self.assertIn('红线', r.stderr)
        self.assertEqual(self.e.hook('mcp_guard.py', 'mcp__devmcp__run', {'command': 'ls'}, FCB_OWNER=1).returncode, 0)

    def test_device_side_wrapper(self):
        w = Path(__file__).resolve().parents[1] / 'scripts' / 'device-wrapper.sh'
        run = lambda c, argv0=None: subprocess.run([argv0 or str(w)], env={'SSH_ORIGINAL_COMMAND': c, 'PATH': '/usr/bin:/bin', 'HOME': str(self.e.base / 'devhome')},
                                                  capture_output=True, text=True)
        self.assertEqual(run('echo ok').stdout.strip(), 'ok')
        for c in ('claude -p hi', 'open https://claude.ai/login', 'D=claude; echo x | $D'):
            self.assertEqual(run(c).returncode, 126, c)
        link = self.e.base / 'shim' / 'claude'; link.parent.mkdir(); link.symlink_to(w)
        self.assertEqual(run('', str(link)).returncode, 126, 'PATH 最前面的 claude 链接直接拒绝')


class DeviceRedline2Test(unittest.TestCase):
    """第 3 项：claude-code、anthropic-ai 算命中；引号拼接、命令替换拦；包装脚本按最终的程序和参数查。"""

    def setUp(self):
        self.e = Inst(self)

    def g(self, cmd):
        return self.e.bash('device_guard.py', cmd, FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p').returncode

    def test_hook_blocks_package_and_split_forms(self):
        for cmd in ('devcli npx @anthropic-ai/claude-code -p hi', 'devcli node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js',
                    "devcli 'cl''aude' -p hi", 'devcli $(printf cla)ude -p hi', 'devcli c\\laude', 'devcli `printf cla`ude'):
            self.assertEqual(self.g(cmd), 2, cmd)
        self.assertEqual(self.g('devcli list'), 0)

    def test_normal_dynamic_commands_pass(self):
        e, out = self.e, []
        for cmd in ('X=3; devcli click $X', 'X=3 Y="4 5"; devcli click --x ${X} --y "$Y"', 'for i in 1 2 3; do devcli click $i; done',
                    'devcli shot "$HOME/a.png"', 'devcli shot shot-$(date +%Y%m%d-%H%M%S).png', 'T=$(date +%s); devcli shot $T.png',
                    'devcli type `date +%F`', "devcli run 'echo $HOME'", 'devcli ls; echo $?', 'devcli wait $((2 * 30))', "devcli grep 'foo$' x.txt",
                    'echo $(cat notes.txt) && devcli list', 'A=$(git rev-parse HEAD); echo $A; devcli list',
                    'set -e; X=3; devcli click $X', 'APP=Notes; if true; then devcli open $APP; fi'):
            e.t._me(); r = e.bash('device_guard.py', cmd, FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p')
            for f in (e.inst / 'state' / 'devices').glob('*.json'): f.unlink()   # 聊天一轮最多 10 次，别让次数影响
            if r.returncode: out.append((cmd, r.stderr))
        self.assertEqual(out, [])

    def test_undeterminable_commands_still_blocked(self):
        out = [c for c in (
            'devcli $(printf cla)ude', 'devcli `printf cla`ude', 'X=cla; devcli ${X}ude', 'X=ude; devcli cla$X; X=ok', 'X=cla; X+=ude; devcli $X',
            'A=cla B=ude; devcli $A$B', 'devcli cl${Z}aude', "X=zz; devcli 'cl${X}aude'", 'devcli cl${HOSTNAME}aude', 'devcli cl$(uuidgen)aude',
            'devcli cl$@aude', 'devcli $1', 'devcli ${x:-cla}ude', "devcli $'\\x63laude'", 'devcli cla\\\nude', 'devcli run "$CMD"', 'devcli run "$(cat x.sh)"',
            'devcli sh -c "$(printf x)"', 'read X < f; devcli $X', 'printf -v X %s%s cla ude; devcli $X', 'for X in *; do devcli run $X; done',
            'for X in cla; do devcli run ${X}ude; done', 'whoami() { printf cla; }; devcli $(whoami)ude', 'TZ=cla; devcli $(date +%Z)ude',
            'devcli $(date +cla)ude', 'source f; devcli $HOME', 'devcli run <(printf x)', 'D=devcli; $D run $(printf cla)ude; D=ls',
            'if true; then devcli npx @anthropic-ai/x; fi', 'for i in 1; do devcli cl""aude; done', 'N=@anth; devcli npx ${N}ropic-ai/x',
            'U=https://cla; devcli open ${U}ude.ai', 'X=ok; printf -v "X" cla; devcli ${X}ude', 'X=; : ${X:=cla}; devcli ${X}ude',
            'X=ok; X[0]=cla; devcli ${X}ude', 'X=ok; r""ead X < f; devcli $X', 'X=ok; . ./f; devcli $X', 'bash -c \'devcli $1ude\' _ cla') if self.g(c) != 2]
        self.assertEqual(out, [], '这些红线绕法必须仍然拦住')

    def wrapper(self, cmd, argv0=None, args=()):
        w = Path(__file__).resolve().parents[1] / 'scripts' / 'device-wrapper.sh'
        fake = self.e.base / 'devbin'; fake.mkdir(exist_ok=True)
        for n in ('node', 'npx'):
            (fake / n).write_text('#!/bin/sh\necho RAN-' + n + ' "$@"\n'); (fake / n).chmod(0o755)
        env = {'PATH': f'{fake}:/usr/bin:/bin', 'HOME': str(self.e.base / 'devhome')}
        if cmd is not None: env['SSH_ORIGINAL_COMMAND'] = cmd
        return subprocess.run([argv0 or str(w), *args], env=env, capture_output=True, text=True)

    def test_wrapper_checks_final_program(self):
        for c in ('npx @anthropic-ai/claude-code -p hi', 'node /x/@anthropic-ai/claude-code/cli.js', "cl''aude -p hi",
                  '$(printf cla)ude -p hi', 'n=$(printf no)de; $n $(printf /x/@anthr)opic-ai/x.js', 'X=$(printf npx); $X $(printf @anthr)opic-ai/x'):
            r = self.wrapper(c)
            self.assertEqual(r.returncode, 126, c + r.stdout + r.stderr)
            self.assertNotIn('RAN-', r.stdout, c)
        r = self.wrapper('node -e 1; echo ok')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn('RAN-node -e 1', r.stdout); self.assertIn('ok', r.stdout)


class DeviceWrapTest(unittest.TestCase):
    def setUp(self):
        self.e = Inst(self); self.a, self.b = self.e.task(title='a'), self.e.task(title='b')

    def g(self, cmd, **env): return self.e.bash('device_guard.py', cmd, **env)

    def forms(self, dev):
        return [w.format(dev) for w in WRAPS] + [f'{n.format()} {dev.split(" ", 1)[1]}' for n in NAMES]

    def test_redline_in_every_form(self):
        chat = dict(FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p')
        out = [c for c in self.forms('devcli run claude') for r in [self.g(c, **chat)] if r.returncode != 2 or '红线' not in r.stderr]
        self.assertEqual(out, [], '套着、拆开的写法，红线都要拦')

    def test_lease_in_every_form(self):
        self.assertEqual(self.g('devcli list', FCB_OWNER=1, FCB_TASK_ID=self.a['id']).returncode, 0)
        out = [c for c in self.forms('devcli list') for r in [self.g(c, FCB_OWNER=1, FCB_TASK_ID=self.b['id'])]
               if r.returncode != 2 or not ('占着' in r.stderr or '红线' in r.stderr)]
        self.assertEqual(out, [], '别的任务占着时，套着、拆开的写法都要拦')

    def test_identity_in_every_form(self):
        out = [c for c in self.forms('devcli list') if self.g(c, FCB_OWNER=0, FCB_PRIVATE=0, FCB_CHAT_ID='oc_x').returncode != 2]
        self.assertEqual(out, [], '同事触发的会话，套着、拆开的写法都不能用设备')

    def test_redline_text_elsewhere_in_command(self):
        chat = dict(FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p')
        out = [c for c in ('f() { devcli "$@"; }; f claude', "echo claude | devcli sh", 'echo cla | xargs -I{} devcli {}ude', 'devcli sh <<EOF\nclaude -p hi\nEOF',
                           'devcli sh <<< claude', 'for x in claude; do timeout 5 devcli $x; done', "printf 'run cl''aude' | xargs devcli",
                           'cmd=claude; f() { devcli $1; }; f $cmd') if self.g(c, **chat).returncode != 2]
        self.assertEqual(out, [])

    def test_ordinary_mentions_pass(self):
        out = [(c, r.stderr) for c in (
            'rg -n devcli ~/wiki', "grep -r 'devcli run claude' notes/", 'cat docs/devcli.md', 'ls -l /opt/devcli/', 'cd ~/work/devcli && ls',
            'echo "用 devcli list 看设备"', 'which devcli', 'command -v devcli', 'type devcli', "git commit -m 'devcli 的说明 claude'", 'git log --grep devcli',
            'gh pr create --title "devcli 修好了" --body claude', '# devcli run claude', 'find . -name devcli.md', "sed -n '1,20p' devcli.md", 'D=devcli',
            'head -5 devcli.txt | wc -l', 'test -f devcli.md && echo yes', 'mkdir -p x/devcli', 'python3 /x/devcli/tool.py', 'cat a.txt | grep devcli',
            'timeout 60 python3 -m unittest', 'f() { echo hi; }; f', 'case x in x) echo hi;; esac', 'bash build.sh', 'ssh host uptime', 'echo claude.ai')
            for r in [self.g(c, FCB_OWNER=0, FCB_PRIVATE=0, FCB_CHAT_ID='oc_x')] if r.returncode]
        self.assertEqual(out, [], '普通用途不拦')

    def test_wrapped_owner_use_still_works(self):
        chat, out = dict(FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p'), []
        for c in ('timeout 60 devcli list', 'nice devcli list', 'X=$(devcli list); echo "$X"', 'devcli list | head -5', 'devcli list > out.txt 2>&1',
                  'cd /x && timeout 5 devcli shot "$HOME/a.png"', 'if devcli list; then echo ok; fi', 'env -u FOO devcli list', '/usr/local/bin/devcli list',
                  'for i in 1 2; do timeout 5 devcli click $i; done'):
            r = self.g(c, **chat)
            for f in (self.e.inst / 'state' / 'devices').glob('*.json'): f.unlink()
            if r.returncode: out.append((c, r.stderr))
        self.assertEqual(out, [], '主人自己这么写照常能用')


class DeviceLengthTest(DeliveryBase):
    """第 8 项：命令太长、太绕，设备钩子按拦处理并说明原因，不拖到钩子超时被放行。"""

    def run_(self, cmd):
        t0 = time.time()
        r = self.e.bash('device_guard.py', cmd, FCB_OWNER=1, FCB_PRIVATE=1, FCB_CHAT_ID='oc_p')
        return r, time.time() - t0

    def test_long_command_is_blocked_fast(self):
        r, s = self.run_('echo $(a b) "x" ; ' * 22000 + 'devcli list')
        self.assertEqual(r.returncode, 2); self.assertIn('太长', r.stderr); self.assertLess(s, 5)

    def test_deeply_nested_command_is_blocked_fast(self):
        r, s = self.run_('$(' * 30 + 'echo a ' * 300 + ')' * 30)
        self.assertEqual(r.returncode, 2); self.assertIn('太绕', r.stderr); self.assertLess(s, 20)

    def test_normal_long_command_passes(self):
        """对照：几十 KB 的 heredoc 照常放行。"""
        r, s = self.run_("cat > f.txt <<'EOF'\n" + 'some text line here\n' * 2500 + 'EOF\n')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertLess(s, 10)


if __name__ == '__main__':
    unittest.main()
