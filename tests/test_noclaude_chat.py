"""没装 Claude 时的主控聊天、旁听、压缩和复盘降级：干净 PATH 四种夹具。

Input:  test_team/test_agy_chat 的临时实例和假 agy/Pi/Devin；PATH 只有夹具 bin 和系统底座，绝不混进真 claude
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；覆盖 PR-B 的接口约定，不联网、不跑真智能体
"""
import json
import os
import shutil
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_team as TT  # noqa: E402
from test_agy_chat import FAKE_AGY  # noqa: E402
from test_agents import FAKE_PI, FAKE_DEVIN, PI_MODEL, DEVIN_MODEL  # noqa: E402


class CleanPath:
    def hide_claude(self):
        os.rename(self.e.bin / 'claude', self.e.bin / 'claude-away')
        self.assertIsNone(shutil.which('claude'), '干净 PATH 夹具里绝不能混进真的 claude')

    def assert_clean_path(self):
        got = shutil.which('claude')
        self.assertTrue(got is None or str(self.e.bin) in got, f'PATH 混进了真 claude：{got}')


class AgyOnlyChatTest(CleanPath, TT.Base):
    def setUp(self):
        super().setUp()
        fake = self.e.home / 'fake-agy'; fake.write_text(FAKE_AGY); fake.chmod(0o755)
        self.log = self.e.home / 'agy.log'
        os.environ['FAKE_AGY_LOG'] = str(self.log); self.addCleanup(lambda: os.environ.pop('FAKE_AGY_LOG', None))
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'm1', 'bin': str(fake)}
        self.b.stream_claude = self.e.real_stream
        self.hide_claude()

    def calls(self): return [x for x in self.all() if 'argv' in x]
    def all(self): return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
    def cmd(self, text): return self.b.service_command(self.e.ev(text))

    def test_default_ctrl_chat_starts_and_resumes_on_agy(self):
        self.assert_clean_path()
        self.assertIn('Antigravity', self.cmd('/model').splitlines()[0])
        self.say('你好')
        self.assertIn('AGY-REPLY FIRST', self.said())
        first = self.calls()[-1]['argv']
        self.assertNotIn('--conversation', first)
        self.say('第二句')
        self.assertIn('AGY-REPLY SECOND', self.said())
        second = self.calls()[-1]['argv']
        self.assertIn('--conversation', second, '第二条继续同一会话')
        self.assertEqual(second[second.index('--conversation') + 1], self.b.sessions['p2p:oc_p']['id'])

    def test_reset_default_receipt_names_real_default_and_refuses_claude_model(self):
        out = self.cmd('/model 主控 默认')
        self.assertIn('智能体换回 Antigravity（agy）', out)
        self.assertNotIn('换回 Claude', out)
        out = self.cmd('/model 主控 claude')
        self.assertIn('没装', out)
        self.assertNotIn('下一轮生效', out, '没装的 Claude 当场拒掉，不存成下一次必失败的指定')
        self.t.set_runtime('ctrl', '小王', '测试遗留指定', agent='claude', model='', effort='')   # 原来是 Claude、后来卸载：这一轮降级说明也不能露内部错误
        self.say('你好')
        out = self.said()
        self.assertIn('启动不了', out)
        self.assertIn('/model 主控 agy', out)
        self.assertNotIn('/model 主控 claude', out)
        for bad in ('FileNotFoundError', 'Errno', 'Traceback', 'No such file'):
            self.assertNotIn(bad, out)

    def test_compact_is_skipped_and_status_says_why(self):
        key = 'p2p:oc_p'
        s = self.b.get_session(key)
        now = time.time()
        s.update(started=True, agent='agy', id='conv-x', ctx=200000, last=now - 51 * 60)
        before = len(self.e.enq)
        self.b.compact_sweep(now)
        self.assertEqual(len(self.e.enq), before, 'agy 没有 compact 能力：到点直接跳过，不入队')
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('不支持会话压缩', st)
        self.assertIn('自动跳过', st)

    def test_ambient_auto_off_without_structured_output(self):
        self.b.AMB['enabled'] = True
        out = self.b.ambient_cmd('oc_g', '/listen on')
        self.assertIn('支持结构化输出', out)
        self.assertNotIn('oc_g', self.b.ambient_chats())
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('旁听：已自动关闭', st)

    def test_retro_analysis_uses_default_retro_agent(self):
        got = self.b.retro_ask('只回答 OK', 'opus')
        self.assertIn('AGY-REPLY FIRST', got)
        self.assertTrue(self.calls(), '复盘分析真的交给了 agy，而不是 Claude')


class DevinOnlyChatTest(CleanPath, TT.Base):
    def setUp(self):
        super().setUp()
        d = self.e.home / 'fake-bin'; d.mkdir(exist_ok=True)
        for n, src in (('pi', FAKE_PI), ('devin', FAKE_DEVIN)):
            f = d / n; f.write_text(f'#!{sys.executable}\n' + src); f.chmod(0o755)
        self.rec = {n: self.e.home / f'{n}.jsonl' for n in ('pi', 'devin')}
        os.environ.update(FCB_PI_REC=str(self.rec['pi']), FCB_DEVIN_REC=str(self.rec['devin']))
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ('FCB_PI_REC', 'FCB_DEVIN_REC', 'FCB_MODE')])
        self.pi_conf = {'bin': str(d / 'pi'), 'model': PI_MODEL, 'providers': {'og': {'baseUrl': 'http://127.0.0.1:9'}}}
        self.t.T.setdefault('agents', {}).update(devin={'bin': str(d / 'devin'), 'model': DEVIN_MODEL})   # devin-only：pi 的假程序在，但没配好，不算可用
        self.b.stream_claude = self.e.real_stream
        self.hide_claude()

    def calls(self, n): return [json.loads(x) for x in self.rec[n].read_text().splitlines()] if self.rec[n].exists() else []
    def cmd(self, text): return self.b.service_command(self.e.ev(text))

    def test_default_ctrl_chat_uses_devin_and_switch_hint_never_names_claude(self):
        self.assert_clean_path()
        self.say('你好')
        self.assertIn('DEVIN-REPLY CTRL', self.said())
        os.environ['FCB_MODE'] = 'nohook'
        self.say('再来')
        out = self.said()
        self.assertIn('护栏钩子', out)
        self.assertNotIn('/model 主控 claude', out)
        self.assertTrue('/model 主控 pi' in out or '/agents' in out, out)

    def test_ambient_auto_off_without_structured_output(self):
        self.b.AMB['enabled'] = True
        out = self.b.ambient_cmd('oc_g', '/listen on')
        self.assertIn('支持结构化输出', out)
        self.assertNotIn('oc_g', self.b.ambient_chats())
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('旁听：已自动关闭', st)

    def test_retro_analysis_uses_default_retro_agent(self):
        got = self.b.retro_ask('只回答 OK', 'opus')
        self.assertIn('DEVIN-REPLY CTRL', got)
        self.assertTrue(self.calls('devin'), '复盘分析真的交给了 Devin，而不是 Claude')

    def test_agents_use_only_affects_new_sessions_and_model_still_wins(self):
        self.t.T['agents']['pi'] = self.pi_conf   # 这一条专门造“Devin 和 Pi 都可用”：核对主人改缺省只影响新会话
        self.say('第一句')
        self.assertIn('DEVIN-REPLY CTRL', self.said())
        out = self.cmd('/agents use pi')
        self.assertIn('缺省智能体定为 Pi', out)
        self.say('第二句')
        self.assertEqual([c['method'] for c in self.calls('devin')], ['session/new', 'session/load'], '旧会话继续原来的 Devin')
        self.say('新会话', chat='oc_new')
        self.assertTrue(self.calls('pi'), '新会话改用 /agents use 定下的 Pi')
        self.assertIn('下一轮生效', self.cmd('/model 主控 devin'))
        before = len(self.calls('devin'))
        self.say('显式指定', chat='oc_explicit')
        self.assertGreater(len(self.calls('devin')), before, '/model 主控 显式指定的优先于 /agents use')


class NoAgentChatTest(CleanPath, TT.Base):
    def setUp(self):
        super().setUp()
        self.hide_claude()

    def test_fixed_reply_no_spawn_no_internal_error_and_status_explains(self):
        before = len(self.e.streams)
        self.say('你好')
        out = self.said()
        self.assertIn('还没有可用的智能体', out)
        self.assertIn('/agents', out)
        for bad in ('FileNotFoundError', 'Errno', 'Traceback', 'No such file'):
            self.assertNotIn(bad, out)
        self.assertEqual(len(self.e.streams), before, '一家都没有时不调模型、不重试刷屏')
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('没有可用的主控智能体', st)
        for bad in ('FileNotFoundError', 'Errno', 'Traceback', 'No such file'):
            self.assertNotIn(bad, st)
        listing = self.b.service_command(self.e.ev('/model'))
        usable = next((x for x in listing.splitlines() if x.startswith('可用：')), '')
        self.assertNotIn('Claude', usable, '没装 Claude 时 /model 不能把它列成可用')
        out = self.b.service_command(self.e.ev('/model 主控 默认'))
        self.assertIn('换回缺省', out)
        self.assertNotIn('Claude Code', out)
        self.assertNotIn('Errno', out)

    def test_ambient_refuses_to_enable_and_never_runs(self):
        self.b.AMB['enabled'] = True
        out = self.b.ambient_cmd('oc_g', '/listen on')
        self.assertIn('支持结构化输出', out)
        self.assertNotIn('oc_g', self.b.ambient_chats())
        called = []
        old = self.b.ambient_flush
        self.b.ambient_flush = lambda *a: called.append(a)
        log = self.e.inst / 'logs' / 'bridge.log'
        before = log.read_text(errors='replace') if log.exists() else ''
        try: self.b.ambient_poll_once()
        finally: self.b.ambient_flush = old
        self.assertEqual(called, [])
        after = log.read_text(errors='replace') if log.exists() else ''
        self.assertNotIn('ERROR', after[len(before):], '没有 structured_output 时每个周期不能刷错误日志')
        st = self.b.status_text(self.e.ev('/status'))
        self.assertIn('旁听：已自动关闭', st)

    def test_legacy_claude_session_does_not_compact_without_claude(self):
        key = 'p2p:oc_p'
        s = self.b.get_session(key)
        now = time.time()
        s.update(started=True, id='legacy-claude', ctx=200000, last=now - 51 * 60)   # 升级前的会话没写 agent：那时是 Claude
        before = len(self.e.enq)
        self.b.compact_sweep(now)
        self.assertEqual(len(self.e.enq), before, 'Claude 不在 PATH 里时，遗留 Claude 会话也不排压缩')
        s['compacting'] = now
        self.b.compact_chat(key)
        self.assertEqual(len(self.e.enq), before, '已经排进队列的也硬拦住，不碰不存在的 claude')

    def test_retro_is_data_only_with_explanation(self):
        self.t.event(self.seed['id'], 'done')
        out = self.b.retro_run(7)
        self.assertIn('最近 7 天结束', out)
        self.assertTrue(out.startswith('没有可用的智能体做分析，只看数据'), out)
        self.assertIn('/agents', out)


class FakeClaudeRegressionTest(CleanPath, TT.Base):
    def cmd(self, text): return self.b.service_command(self.e.ev(text))

    def test_default_ctrl_chat_and_reset_receipt_stay_claude_byte_behavior(self):
        self.assert_clean_path()
        first = self.cmd('/model').splitlines()[0]
        self.assertEqual(first, '主控：Claude Code · 模型和思考档跟随 Claude Code 自己的设置')
        self.say('你好')
        self.say('第二句')
        cmds = [x['cmd'] for x in self.e.streams if '你好' in x['prompt'] or '第二句' in x['prompt']]
        self.assertIn('--session-id', cmds[0])
        self.assertIn('--resume', cmds[1], '有 Claude 时第二条仍续接同一会话')
        out = self.cmd('/model 主控 默认')
        self.assertTrue(out.startswith('智能体换回 Claude。'), out)

    def test_ambient_stays_on_structured_output_agent_when_ctrl_is_explicit_other(self):
        self.t.set_runtime('ctrl', '小王', '测试显式指定', agent='agy', model='', effort='')
        cmds = []
        old = self.b.stream_claude
        self.b.stream_claude = lambda cmd, prompt, env, on_extra=None: (cmds.append(list(cmd)), ({'result': '{"speak": false}', 'session_id': 's'}, '{"speak": false}', 0, ''))[1]
        try:
            self.b.run_claude_once('amb:oc_g', self.b.get_session('amb:oc_g'), 'x', False, False, 'oc_g', quiet=True)
        finally:
            self.b.stream_claude = old
            self.t.set_runtime('ctrl', '小王', '测试收尾', agent='', model='', effort='')
        self.assertTrue(cmds and '--json-schema' in cmds[0], '旁听不受主控显式换家影响，仍按 structured_output 能力选')
        self.assertTrue(any(x.endswith('claude') or x == 'claude' for x in cmds[0][:1]), cmds[0])


if __name__ == '__main__':
    unittest.main()
