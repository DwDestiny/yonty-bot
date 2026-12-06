"""/model 的文字：不再出现“默认模型”，列出能选的智能体和思考档，agy 写具体模型名，主控换回默认时明说换回了 Claude。

Input:  test_team 的临时实例（Claude、lark-cli 都是假的），虚构的 agy 配置
Output: unittest 结果
Pos:    tests/ 下的行为测试（验收用），内容全是虚构的
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_team as TT  # noqa: E402

FAKE_MODEL = 'Fake Model 9 Test'


class ModelLabel(TT.Base):
    def cmd(self, text, **kw):
        return self.b.service_command(dict(self.e.ev(text), **kw))

    def with_agy(self):
        self.t.T.setdefault('agents', {})['agy'] = {'model': FAKE_MODEL, 'bin': '/bin/true'}
        self.addCleanup(lambda: self.t.T['agents'].pop('agy', None))

    def test_bare_model_has_no_default_model_wording(self):
        self.assertNotIn('默认模型', self.cmd('/model'))

    def test_bare_model_splits_ready_and_unconfigured_agents(self):
        self.with_agy()
        out = self.cmd('/model')
        low = out.lower()
        marks = [m for m in ('没配置', '未配置') if m in out]
        self.assertTrue(marks, '要有“还没配置”这一组：' + out)
        cut = out.index(marks[0])
        ready, rest = low[:cut], low[cut:]
        self.assertIn('claude', ready); self.assertIn('agy', ready, '配了的 agy 属于已经能用的一组：' + out)
        self.assertIn('zcode', rest, '没配的 zcode 属于还没配置的一组：' + out)
        self.assertNotIn('zcode', ready)

    def test_bare_model_lists_all_effort_levels(self):
        out = self.cmd('/model')
        for level in ('low', 'medium', 'high', 'xhigh', 'max'):
            self.assertIn(level, out)

    def test_ctrl_agy_shows_concrete_model_name(self):
        self.with_agy()
        out = self.cmd('/model 主控 agy')
        self.assertIn(FAKE_MODEL, out)
        self.assertNotIn('默认模型', out)

    def test_ctrl_agy_then_bare_model_shows_concrete_name(self):
        self.with_agy()
        self.cmd('/model 主控 agy')
        out = self.cmd('/model')
        self.assertIn(FAKE_MODEL, out)
        self.assertNotIn('默认模型', out)

    def test_ctrl_back_to_default_says_agent_back_to_claude(self):
        self.with_agy()
        self.cmd('/model 主控 agy')
        out = self.cmd('/model 主控 默认')
        self.assertIn('Claude', out, '主控从 agy 换回默认，回执要明说换回了 Claude：' + out)
        self.assertIn('换回', out)
        self.assertNotIn('默认模型', out)

    def test_no_receipt_says_default_model(self):
        self.with_agy()
        outs = [self.cmd(t) for t in (
            '/model', '/model 主控 opus xhigh', '/model 主控 默认', '/model 主控 agy',
            '/model 主控 agy 默认', '/model 主控 默认', '/model 主控 opus', '/model 主控 快一点!', '/model 项目经理 sonnet')]
        outs.append(self.cmd('/model 主控 opus', sender_id=A.MATE))
        for o in outs:
            self.assertNotIn('默认模型', o)


if __name__ == '__main__':
    unittest.main()
