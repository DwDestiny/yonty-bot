"""换主控、项目经理、任务的智能体、模型、思考档：主人用 /model，主控用 tasks.py task --do 换模型。

Input:  test_team 的临时实例（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_team as TT  # noqa: E402


def flag(cmd, name):
    return cmd[cmd.index(name) + 1] if name in cmd else None


class ModelSwitch(TT.Base):
    def cmd(self, text, **kw):
        return self.b.service_command(dict(self.e.ev(text), **kw))

    def test_ctrl_and_pm_model_apply_next_turn(self):
        self.assertIn('主控：claude · 默认模型', self.cmd('/model'))
        self.assertIn('下一轮生效', self.cmd('/model 主控 opus xhigh'))
        self.assertIn('下一轮生效', self.cmd('/model 项目经理 sonnet'))
        self.layers(['[转交] proj 做'], ['[不回]']); self.say('开工')
        chat = [s['cmd'] for s in self.e.streams if 'FCB_LAYER' not in s['env']]
        pm = [s['cmd'] for s in self.e.streams if s['env'].get('FCB_LAYER') == 'pm']
        self.assertEqual((flag(chat[-1], '--model'), flag(chat[-1], '--effort')), ('opus', 'xhigh'))
        self.assertEqual((flag(pm[-1], '--model'), flag(pm[-1], '--effort')), ('sonnet', None))
        self.cmd('/model 主控 默认'); self.say('再来')
        chat = [s['cmd'] for s in self.e.streams if 'FCB_LAYER' not in s['env']]
        self.assertIsNone(flag(chat[-1], '--model'))

    def test_only_owner_and_bad_words(self):
        self.assertIn('只有', self.cmd('/model 主控 opus', sender_id=A.MATE))
        self.assertEqual(self.t.runtime('ctrl')['model'], '')
        self.assertIn('看不懂', self.cmd('/model 主控 快一点!'))
        self.assertIn('还不能做主控的对话轮', self.cmd('/model 主控 zcode'))

    def test_task_model_and_agent_switch(self):
        t = self.e.task(status='failed', model='sonnet', effort='high', session_started=True)
        ref = self.t.ref(self.t.load(t['id']))
        self.assertIn('下一轮生效', self.cmd(f'/model {ref} opus xhigh'))
        x = self.t.load(t['id']); self.assertEqual((x['model'], x['effort'], x['session_started']), ('opus', 'xhigh', True))
        self.assertEqual(flag(self.t.session_cmd(x), '--model'), 'opus')
        self.assertIn('没配 zcode', self.cmd(f'/model {ref} zcode'))
        self.t.update(t['id'], _force=True, status='running')
        self.assertIn('正在跑', self.t.retier(t['id'], '主控', 'x', agent='zcode'))
        self.assertEqual(self.t.retier(t['id'], '主控', 'x', effort='max'), '')
        self.assertEqual(self.t.load(t['id'])['effort'], 'max')

    def test_usage_lists_each_agent(self):
        """/usage（#95）：Claude 读快照，配了的别家各自查；查不到的写原因，不报错。"""
        fake = self.e.home / 'fake-agy'
        fake.write_text('#!/bin/sh\nprintf "Gemini Pro\\tWeekly Limit\\t40%%\\t2030-01-01T00:00:00Z\\n"\n'); fake.chmod(0o755)
        self.t.T.setdefault('agents', {}).update(agy={'model': 'm', 'bin': str(fake)}, zcode={'cmd': ['/bin/true']})
        self.addCleanup(lambda: [self.t.T['agents'].pop(k, None) for k in ('agy', 'zcode')])
        out = self.cmd('/usage')
        self.assertIn('Claude Code：', out); self.assertIn('Antigravity：Gemini Pro 7 天 剩 40%', out); self.assertIn('ZCode：ZCode 没有查剩余额度的命令', out)
        self.assertIn('只有', self.cmd('/usage', sender_id=A.MATE))

    def test_switch_respects_agent_boundary(self):
        """换智能体也按派活时的边界查：定时运行不交给不进沙箱的 agy，谁点名都不行。"""
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'm', 'repos': [str(self.e.repo)], 'bin': '/bin/true'}
        self.addCleanup(lambda: self.t.T['agents'].pop('agy', None))
        t = self.e.task(status='failed', schedule='proj#S1', verify='true')
        self.assertIn('定时运行不接', self.t.retier(t['id'], '主人', 'x', agent='agy'))
        self.assertEqual(self.t.load(t['id']).get('agent') or '', '')
        u = self.e.task(status='failed', verify='true', role='开发')
        self.assertNotIn('定时运行', self.t.retier(u['id'], '主人', 'x', agent='agy'))


if __name__ == '__main__':
    unittest.main()
