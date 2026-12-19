"""常驻提示词（#103）：角色、项目各一份（5.0 起没有项目经理这一类），服务开会话时主动注入，智能体改不了。

Input:  test_team 的临时实例（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_team as TT  # noqa: E402


def rules_of(cmd):
    with open(cmd[cmd.index('--append-system-prompt-file') + 1], encoding='utf-8') as f: return f.read()


def read_text(path):
    with open(path, encoding='utf-8') as f: return f.read()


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
        chat = [s['cmd'] for s in self.e.streams][-1]
        self.assertIn('面向开发者', rules_of(self.t.session_cmd(self.t.load(lead['id']))))
        self.assertNotIn('面向开发者', rules_of(chat))

    def test_controller_gets_its_own_role_persona_and_tasks_do_not(self):
        """实例 prompts/角色/主控.md 对主控生效（base_cmd 和 rules_fit 用同一份）；没有这个文件时零回归，项目负责人任务不混入主控角色。"""
        T = self.t
        before = rules_of(self.b.base_cmd())
        self.assertNotIn('主控专属口令', before)
        self.assertEqual(T.rules_fit('agy'), '')
        self.assertTrue(T.persona_set('角色 主控', '主控专属口令：嘴硬心软，先给结论。', '主人')[0])
        after = rules_of(self.b.base_cmd())
        self.assertIn('主控专属口令', after)
        with open(T.rules_for(role='主控'), encoding='utf-8') as f: self.assertEqual(after, f.read())   # 发出去的和主控角色那一份一致
        with open(T.rules_for(), encoding='utf-8') as f: self.assertNotIn('主控专属口令', f.read())   # 没指定角色的默认聊天版不混入
        self.t.persona_set('项目 proj', '这个项目面向开发者。', '主人')
        self.layers(['[转交] proj 做'], []); self.say('开工')
        lead = self.e.wake_lead()
        lead_text = rules_of(self.t.session_cmd(self.t.load(lead['id'])))
        self.assertIn('面向开发者', lead_text); self.assertNotIn('主控专属口令', lead_text)
        T.persona_set('角色 主控', '', '主人')
        self.assertEqual(rules_of(self.b.base_cmd()), before)   # 没有该文件时和原来一模一样

    def test_rules_fit_checks_the_controller_role_prompt_too(self):
        """rules_fit 校验的文本和主控实际发的是同一份：主控角色提示词把规则文件顶过 agy 上限时会被拦住，删掉后恢复。"""
        T = self.t
        self.assertEqual(T.rules_fit('agy'), '')
        self.assertTrue(T.persona_set('角色 主控', '- 很长的一条\n' * 3000, '主人')[0])
        why = T.rules_fit('agy')
        self.assertIn('规则文件', why); self.assertIn('超过 agy', why); self.assertIn('字节', why)
        self.assertEqual(T.rules_fit('claude'), '')   # 没有字节上限的那家照常开工
        T.persona_set('角色 主控', '', '主人')
        self.assertEqual(T.rules_fit('agy'), '')

    def test_controller_zero_turn_reads_same_role_prompt(self):
        """zero_turn 传给适配器的是 rules_for(role="主控")（和 rules_fit 核对的是同一份），没有主控角色提示词时回到默认聊天版。"""
        T = self.t
        seen = []
        class Fake:
            name, label, caps = 'fake', 'Fake', {'no_tools': True}
            def __init__(self, conf): self.conf = conf
            def zero_chat(self, tk, ws, prompt, model, effort, rules_file, hook_log, schema=None):
                seen.append(read_text(rules_file))
                return None, '', 'captured'
        real_profile, old = T.agents.profile, T.agents.AGENTS.get('fake')
        self.addCleanup(setattr, T.agents, 'profile', real_profile)
        self.addCleanup(lambda: T.agents.AGENTS.pop('fake', None) if old is None else T.agents.AGENTS.__setitem__('fake', old))
        T.agents.AGENTS['fake'] = Fake
        T.agents.profile = lambda *a, **k: {'usable': True, 'conf': {}}
        self.assertTrue(T.persona_set('角色 主控', '主控零工具口令：先给结论。', '主人')[0])
        with self.assertRaises(RuntimeError) as cm:
            T.agents.zero_turn(T, {'agent': 'fake', 'model': 'm', 'effort': ''}, '判断')
        self.assertEqual(str(cm.exception), 'captured')
        self.assertEqual(seen[-1], read_text(T.rules_for(role='主控')))
        self.assertIn('主控零工具口令', seen[-1])
        self.assertNotIn('主控零工具口令', read_text(T.rules_for()))
        T.persona_set('角色 主控', '', '主人')
        with self.assertRaises(RuntimeError) as cm2:
            T.agents.zero_turn(T, {'agent': 'fake', 'model': 'm', 'effort': ''}, '判断')
        self.assertEqual(str(cm2.exception), 'captured')
        self.assertEqual(seen[-1], read_text(T.rules_for()), '没有主控角色提示词：和原来同一份')

    def test_bridge_keep_sig_includes_controller_role_prompt(self):
        """修改 prompts/角色/主控.md 令常驻进程指纹变化（冷起换新提示），删掉后恢复原指纹。"""
        T, b = self.t, self.b
        real_snap = T.res.snapshot
        T.res.snapshot = lambda root=None: {'avail': 8 * 1024 ** 3}
        self.addCleanup(setattr, T.res, 'snapshot', real_snap)
        spec = lambda: b.keep_spec('p2p:oc_p', True, True, 'sid', ['claude'], {})
        before = spec()
        self.assertIsNotNone(before, '测试环境应允许常驻进程')
        self.assertTrue(T.persona_set('角色 主控', '指纹第一版。', '主人')[0])
        first = spec(); self.assertNotEqual(first['sig'], before['sig'])
        self.assertTrue(T.persona_set('角色 主控', '指纹第二版。', '主人')[0])
        second = spec(); self.assertNotEqual(second['sig'], first['sig'])
        T.persona_set('角色 主控', '', '主人')
        self.assertEqual(spec()['sig'], before['sig'], '删掉主控角色提示词后和原来一致')

    def test_scaffold_rules_oversize_includes_controller_role_prompt(self):
        """scaffold 的超限检查把 prompts/角色/主控.md 算进主控系统提示（和 rules_size.chat_text(..., role="主控") 同一份拼装），删除后恢复不超限。"""
        T = self.t
        inst = str(self.e.inst)
        (self.e.inst / 'state').mkdir(exist_ok=True)
        T.set_runtime('ctrl', '主人', '测试', agent='agy')
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts', 'scaffold.py')
        run = lambda: subprocess.run([sys.executable, script, inst, '--no-npm'], capture_output=True, text=True, env=self.e.env, timeout=120)
        r = run(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((self.e.inst / 'yonty-bot.json').read_text(encoding='utf-8'))['rules_oversize'], '')
        self.assertTrue(T.persona_set('角色 主控', '- 主控角色很长的条目\n' * 1200, '主人')[0])
        r = run(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        over = json.loads((self.e.inst / 'yonty-bot.json').read_text(encoding='utf-8'))['rules_oversize']
        self.assertIn('超过 agy', over)
        self.assertEqual(over, T.rules_size.overrun(T.chat_text(role='主控'), T.rules_text(), agent=T.agents.Agy, lang=T.LANG))
        T.persona_set('角色 主控', '', '主人')
        r = run(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((self.e.inst / 'yonty-bot.json').read_text(encoding='utf-8'))['rules_oversize'], '')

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
