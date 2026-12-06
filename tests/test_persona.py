"""常驻提示词（#103）：项目经理、角色、项目各一份，服务开会话时主动注入，智能体改不了。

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


def rules_of(cmd):
    with open(cmd[cmd.index('--append-system-prompt-file') + 1], encoding='utf-8') as f: return f.read()


class Persona(TT.Base):
    def test_task_gets_role_and_project_prompt(self):
        T = self.t
        self.assertTrue(T.persona_set('角色 宣发', '你是宣发经理，写稿先列三个钩子。', '主人')[0])
        self.assertTrue(T.persona_set('项目 proj', '这个项目面向开发者。', '主人')[0])
        t = self.e.task(role='宣发', project='proj')
        text = rules_of(T.session_cmd(T.load(t['id'])))
        self.assertIn('你是宣发经理', text); self.assertIn('面向开发者', text)
        self.assertLess(text.index('你是宣发经理'), text.index('面向开发者'))
        self.assertEqual(T.session_cmd(T.load(t['id'])), T.session_cmd(T.load(t['id'])))   # 同样内容同一个文件：缓存前缀稳定
        T.persona_set('项目 proj', '', '主人')
        other = self.e.task(role='开发')
        got = T.session_cmd(T.load(other['id']))[T.session_cmd(T.load(other['id'])).index('--append-system-prompt-file') + 1]
        self.assertEqual(got, T.rules_for_task(T.load(other['id'])))   # 5.0：任务会话带准则那一份，没有常驻提示词也一样
        self.assertNotEqual(got, T.rules_for())   # 不是聊天版（总览加守则全文）

    def test_lead_turn_gets_project_prompt_not_controller(self):
        """5.0：主负责人的任务带项目的常驻提示词，主控聊天不带；没有“项目经理”这一类常驻提示词了。"""
        self.assertFalse(self.t.persona_set('项目经理', '项目经理先看看板再回话。', '主人')[0])
        self.t.persona_set('项目 proj', '这个项目面向开发者。', '主人')
        self.layers(['[转交] proj 做'], []); self.say('开工')
        lead = self.e.wake_lead()
        chat = [s['cmd'] for s in self.e.streams if 'FCB_LAYER' not in s['env']][-1]
        self.assertIn('面向开发者', rules_of(self.t.session_cmd(self.t.load(lead['id']))))
        self.assertNotIn('面向开发者', rules_of(chat))

    def test_bad_targets_and_delete(self):
        for bad in ('角色 ../x', '项目', '别的 x', '项目 a/b'):
            self.assertFalse(self.t.persona_set(bad, 'x', '主人')[0], bad)
        self.t.persona_set('角色 宣发', 'x', '主人')
        self.assertIn('角色 宣发', self.b.service_command(self.e.ev('/persona')))
        self.assertIn('只有', self.b.service_command(dict(self.e.ev('/persona'), sender_id=A.MATE)))
        self.t.persona_set('角色 宣发', '', '主人')
        self.assertIn('还没有', self.b.service_command(self.e.ev('/persona')))


if __name__ == '__main__':
    unittest.main()
