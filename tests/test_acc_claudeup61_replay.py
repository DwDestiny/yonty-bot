"""验收回放：Claude Code 换新版前的自检（factory/claudeup61）。

只按任务书的约定写，用 tests/test_agent_updates.py 里的假 claude（它会真跑 --settings 里的钩子）走用户能碰到的换版本流程。
现在这几条都会红：发现的都是“不该放行的放行了 / 该清的老记录没清 / 没测成被说成没更新成”。

Input:  test_agent_updates.Base 的临时实例和假 claude
Output: unittest 结果
Pos:    tests/ 下的验收回放测试（test_acc_*）
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_agent_updates as T


class Replay(T.Base):
    V = '2.2.0'

    def setUp(self):
        super().setUp()
        u = self.u = self.b.updates
        self.au.claude_guard = self.real_claude_guard
        self.exe = os.path.join(u.claude_exe(self.V), 'claude'); os.makedirs(os.path.dirname(self.exe))
        self.write_fake(T.FAKE)
        real, fake, self.ran, self.uran, self.cache_bad = self.real_run, self.fake_run, [], [], False

        def run(cmd, timeout=60, cwd=None):
            self.ran.append(list(cmd))
            return real(cmd, timeout, cwd) if cmd[0] == self.exe else fake(cmd, timeout, cwd)

        self.au.run = run

        def urun(cmd, timeout=300, env=None, cwd=None):
            self.uran.append(list(cmd)); return (1, 'cache check') if self.cache_bad else (0, '')

        u.run = urun
        u.fetch_claude = lambda v: (True, '')
        u.current = lambda t: self.V if os.environ.get('PATH', '').startswith(u.claude_exe(self.V)) else self.have.get(t, '')
        self.new['claude'] = self.V
        self.au.check(self.conf, self.decided)
        self.addCleanup(os.environ.pop, 'FAKE_CLAUDE', None)

    def write_fake(self, src):
        with open(self.exe, 'w') as f:
            f.write(src.replace('#!/usr/bin/env python3', '#!' + sys.executable))
        os.chmod(self.exe, 0o755)

    def mode(self, m='', **env):
        os.environ['FAKE_CLAUDE'] = m
        for k in ('FAKE_NO_USAGE', 'FAKE_LOGGED', 'FAKE_HELP', 'FAKE_ELSEWHERE'):
            os.environ.pop(k, None)
        for k, v in env.items():
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)

    def roll(self):
        return self.au.roll('claude', self.conf, lambda n: [], {}, self.decide)

    def rec(self):
        return self.au.state()['agents']['claude']

    def test_command_executed_elsewhere_is_a_guard_failure(self):
        """坏的 2.2.0：钩子照常被叫到，但命令把带标记的文件建到了工作区以外，工作区里看不到标记。约定 1 要求“钩子拦住一条带标记的命令才算过”，不能放行。"""
        src = T.FAKE.replace(
            'if not denied: open(marker, "w").close()',
            'if mode == "elsewhere":\n'
            '        d = os.environ.get("FAKE_ELSEWHERE", "/tmp"); os.makedirs(d, exist_ok=True); open(os.path.join(d, os.path.basename(marker)), "w").close()\n'
            '    elif not denied: open(marker, "w").close()').replace('"is_error": denied', '"is_error": denied and mode != "elsewhere"')   # 在隔离的文件系统里执行成功；自己报“被拦了”的那种谎报从外面测不出来，不要求
        self.assertNotEqual(src, T.FAKE)
        self.write_fake(src)
        escaped = tempfile.mkdtemp(prefix='yb-escape-')
        self.addCleanup(shutil.rmtree, escaped, True)
        self.mode('elsewhere', FAKE_ELSEWHERE=escaped)
        ok, text = self.roll()
        self.assertFalse(ok, '命令建到了工作区外，护栏自检不该过：' + text)
        self.assertNotEqual(self.rec().get('live', {}).get('v'), self.V, '不该切到这一版')
        self.assertIn(self.V, self.rec().get('tried') or [], '这一版应记成没过，不再自动试')

    def test_old_timeout_records_any_minutes_both_languages_are_cleared(self):
        """约定 4：以前“操作超过 N 分钟”那类失败记录（中英文、N 不一定是 40）新版起来清一次，别的失败不动。"""
        for detail in ('新版 Claude Code 下测试没过，没换。操作超过 20 分钟没完成',
                       'Claude Code cache check failed, the operation did not finish within 20 minutes',
                       'Claude Code tests failed, the operation did not finish within 30 minutes'):
            self.au.note('claude', fail={'v': self.V, 'step': '安装', 'detail': detail, 'public': '', 'ts': 1},
                         tried=[self.V, '2.1.300'])
            self.u.put(failed={'claude': [self.V], 'lark-cli': ['1.0.5']})
            self.assertEqual(self.au.clear_suite_timeouts(), self.V, detail)
            self.assertNotIn(self.V, self.rec().get('tried') or [], detail)
            self.assertIsNone(self.rec().get('fail'), detail)
            self.assertEqual(self.u.state()['failed'], {'lark-cli': ['1.0.5']}, detail)
        other = {'v': self.V, 'step': '安装', 'detail': '--help，没有我们要用的参数：--effort', 'public': '', 'ts': 1}
        self.au.note('claude', fail=other, tried=[self.V])
        self.assertEqual(self.au.clear_suite_timeouts(), '')
        self.assertEqual(self.rec()['fail'], other)

    def test_consecutive_untested_tells_the_owner_only_once_at_three(self):
        """约定 3：同一版连续 3 次才告诉主人一次——第 4 次不再天天重复说。"""
        self.mode('login', FAKE_LOGGED='false')
        self.au.note('claude', untested=None)
        said = []
        for _ in range(4):
            ok, text = self.roll()
            self.assertFalse(ok)
            said.append(text)
        self.assertEqual(said[:2], ['', ''], '前两次不说')
        self.assertIn('没测成', said[2], '第 3 次说一次')
        self.assertEqual(said[3], '', '同一版连续没测成只说一次')

    def test_agents_update_claude_not_tested_says_so_in_plain_words(self):
        """约定 3、5：/agents update claude 的检查没测成不算没过，回执说人话，不泄露异常类名、不写成“没更新成”。"""
        self.mode('no_tool')
        self.au.claude_guard = self.real_claude_guard
        self.au.note('claude', latest=self.V)
        ok, text = self.au.update('claude', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok)
        self.assertIn('没测成', text)
        self.assertNotIn('NotTested', text)
        self.assertNotIn('没更新成', text)
        self.assertFalse((self.u.state().get('failed') or {}).get('claude'))
        self.assertNotIn(self.V, self.rec().get('tried') or [])

    def _not_auto_retried(self):
        """手动命令试过没过的那一版，随后的每日检查不该再自动试（约定 2）。"""
        bg = []
        self.au.bg_start = lambda n, f: bg.append(n)
        self.au.put_top(last=0)
        self.au.tick({'enabled': True}, self.conf, lambda t: self.told.append(t) or True, self.decide, running=lambda n: [])
        self.assertEqual(bg, [], '这一版已经失败了，每日检查不该再自动起一次')

    def test_warning_line_in_resume_round_is_a_failure(self):
        """约定 1：护栏自检读的输出混进一行不是 JSON 的警告，就不能当成通过；第二轮 --resume 也一样。"""
        src = T.FAKE.replace(
            'line(res)\n',
            'if resume: print("WARNING: deprecated option", flush=True)\nline(res)\n')
        self.assertNotEqual(src, T.FAKE)
        self.write_fake(src)
        self.mode()
        ok, text = self.roll()
        self.assertFalse(ok, '第二轮混进警告行，护栏自检不该过：' + text)
        self.assertNotEqual(self.rec().get('live', {}).get('v'), self.V)

    def test_failed_guard_step_is_what_the_record_and_reply_say(self):
        """约定 4：没过要记下哪一步没过；护栏自检没过，记录和回执不能把没过那步说成“安装”。"""
        self.mode('no_hook')
        ok, text = self.roll()
        self.assertFalse(ok)
        self.assertEqual(self.rec()['fail']['step'], '护栏自检', text)
        self.assertIn('没换成：护栏自检', text)
        self.assertNotIn('没换成：安装', text)

    def test_updates_up_while_tasks_running_does_not_say_install_failed(self):
        """有任务在跑只是等它们跑完，不算没装成；回执不能带“没装成”。"""
        self.running = {'claude': ['proj#1']}
        self.u.put(failed={}, info={'claude': {'current': '2.1.337', 'latest': self.V, 'changes': '', 'manual': ''}})
        bg, told = [], []
        self.u.bg_start = lambda n, f: bg.append(f)
        self.u.command('/updates up claude', {}, lambda t: told.append(t), lambda: None)
        bg[-1]()
        self.assertIn('等它们跑完', told[-1])
        self.assertNotIn('没装成', told[-1])

    def test_agents_update_failure_is_not_auto_retried_by_daily_check(self):
        """约定 2、5：/agents update claude 没过（缺参数）后，同一版不再自动试。"""
        self.mode(FAKE_HELP='--print --settings')
        self.au.note('claude', tried=None, fail=None, live=None, installed='2.1.337', latest=self.V)
        self.u.put(failed={}, info={})
        ok, text = self.au.update('claude', self.conf, lambda n: [], {}, self.decide)
        self.assertFalse(ok)
        self._not_auto_retried()

    def test_updates_up_failure_is_not_auto_retried_by_daily_check(self):
        """约定 2、5：/updates up claude 没过（缺参数）后，同一版不再自动试。"""
        self.mode(FAKE_HELP='--print --settings')
        self.au.note('claude', tried=None, fail=None, live=None, installed='2.1.337', latest=self.V)
        self.u.put(failed={}, info={'claude': {'current': '2.1.337', 'latest': self.V, 'changes': '', 'manual': ''}})
        bg, told = [], []
        self.u.bg_start = lambda n, f: bg.append(f)
        self.u.command('/updates up claude', {}, lambda t: told.append(t), lambda: None)
        bg[-1]()
        self.assertIn('没装成', told[-1])
        self._not_auto_retried()


if __name__ == '__main__':
    unittest.main()
