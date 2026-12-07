"""换主控、任务的智能体、模型、思考档：主人用 /model，主控用 tasks.py task --do 换模型。
换智能体的每个入口（/model 主控、/agents use、/model 成员、member add/set、/model 任务）先核对这家装不装得下规则文件，装不下就不换。

Input:  test_team 的临时实例（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_team as TT  # noqa: E402


def flag(cmd, name):
    return cmd[cmd.index(name) + 1] if name in cmd else None


class ModelSwitch(TT.Base):
    def cmd(self, text, **kw):
        return self.b.service_command(dict(self.e.ev(text), **kw))

    def test_ctrl_model_applies_next_turn(self):
        self.assertIn('主控：Claude Code · 模型和思考档跟随 Claude Code 自己的设置', self.cmd('/model'))
        self.assertIn('下一轮生效', self.cmd('/model 主控 opus xhigh'))
        self.assertNotIn('项目经理', self.cmd('/model'), '5.0：没有项目经理这一层，成员的模型在成员档案里')
        self.assertIn('没有 项目经理', self.cmd('/model 项目经理 sonnet'))
        self.layers(['[转交] proj 做'], []); self.say('开工')
        chat = [s['cmd'] for s in self.e.streams]
        self.assertEqual((flag(chat[-1], '--model'), flag(chat[-1], '--effort')), ('opus', 'xhigh'))
        self.cmd('/model 主控 默认'); self.say('再来')
        chat = [s['cmd'] for s in self.e.streams]
        self.assertIsNone(flag(chat[-1], '--model'))

    def only_agy(self):
        old = self.t.T.get('agents')
        self.t.T['agents'] = {'agy': {'bin': '/bin/true', 'model': 'gemini-test', 'effort': 'low', 'repos': [str(self.e.repo)]}}
        self.addCleanup(lambda: self.t.T.__setitem__('agents', old))

    def test_status_has_no_default_wording(self):
        out = self.cmd('/model')
        self.assertNotIn('默认模型', out)
        self.assertEqual(out.splitlines()[0], '主控：Claude Code · 模型和思考档跟随 Claude Code 自己的设置')
        self.assertEqual(out.count('模型和思考档跟随 Claude Code 自己的设置'), 1, '同一句话不重复两遍')

    def test_status_shows_seen_claude_model(self):
        self.t.note_agent_model('claude', 'claude-seen-test-9')
        out = self.cmd('/model')
        self.assertEqual(out.splitlines()[0], '主控：Claude Code · claude-seen-test-9（Claude Code 自己的设置）')

    def test_status_lists_choices(self):
        self.only_agy()
        out = self.cmd('/model')
        self.assertIn('能选的智能体：', out)
        self.assertIn('可用：', out)
        self.assertIn('Claude Code（claude', out)
        self.assertIn('Antigravity（agy，配置模型 gemini-test）', out)
        self.assertIn('还没配置：', out)
        for x in ('ZCode（zcode）', 'Pi（pi）', 'Devin（devin）'): self.assertIn(x, out)
        self.assertIn('Claude 模型别名：haiku、sonnet、opus', out)
        self.assertIn('思考档：low、medium、high、xhigh、max', out)

    def test_receipt_uses_configured_agent_model_and_effort(self):
        self.only_agy()
        self.assertIn('主控换成 Antigravity · gemini-test · 思考 low', self.cmd('/model 主控 agy'))
        self.assertEqual(self.t.runtime('ctrl')['effort'], 'low')
        t = self.e.task(status='failed', model='', effort='', verify='true', role='开发', session_started=True)
        self.t.update(t['id'], _force=True, model='', effort='')   # 角色模板会先补一档；这里测的是任务没显式指定时的回落
        out = self.cmd(f"/model {self.t.ref(self.t.load(t['id']))} agy")
        self.assertIn('Antigravity · gemini-test · 思考 low', out)
        self.assertEqual(self.t.load(t['id'])['effort'], 'low')

    def test_reset_says_agent_switches_back_to_claude(self):
        self.only_agy()
        self.cmd('/model 主控 agy')
        out = self.cmd('/model 主控 默认')
        self.assertIn('智能体换回 Claude', out)
        self.assertIn('Claude Code · 模型和思考档跟随 Claude Code 自己的设置', out)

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


class SwitchFit(TT.Base):
    """换智能体的每个入口（/model 主控、/agents use、/model 成员、member add/set、/model 任务）都当场核对这家装不装得下规则文件：
    装不下就不换，回执说清为什么、怎么办，原来的照旧；回执说了“换成了”，下一轮就得真能开工。字节只在 rules_size 算。"""
    def cmd(self, text, **kw): return self.b.service_command(dict(self.e.ev(text), **kw))

    def ready_agy(self):
        """agy 可用：夹具的假程序，种好默认模型。"""
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'gemini-4-neon-medium', 'repos': ['*']}
        A.vendor_fakes(self.e, names=('agy',))
        self.addCleanup(self.t.T['agents'].pop, 'agy', None)

    def pad_chat(self, lines=1500):
        """主人往守则末尾加一大节（不在共享节里）：主控给 agy 的那一份超过 24KB，成员那一份不受影响。返回原守则。"""
        f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        f.write_text(base + '\n## 主人自己加的\n\n' + '- 很长的一条\n' * lines, encoding='utf-8'); return base

    def pad_shared(self, lines=1500):
        """主人往“安全底线”（共享节）里加了一大段：成员和任务那一份超过 24KB。返回原守则。"""
        f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        f.write_text(base + '- 很长的一条\n' * lines, encoding='utf-8'); return base

    def lead(self): return self.t.members.lead_of(self.t._me(), 'proj')['name']

    def test_model_ctrl_refused_until_rules_are_trimmed(self):
        self.ready_agy(); base = self.pad_chat()
        self.assertGreater(self.t.rules_size.size(self.t.chat_text(), self.t.agents.Agy), 24 * 1024)
        out = self.cmd('/model 主控 agy')
        for w in ('先不换', '装不下主控的规则文件', '下一轮也开不了工', '超过 agy 的', '24KB', '“主人自己加的”', 'tasks.py docs 主控', 'Claude Code', '主控照旧'):
            self.assertIn(w, out, w)
        self.assertNotIn('换成', out); self.assertNotIn('下一轮生效', out)
        self.assertEqual(self.t.runtime('ctrl')['agent'], '', '原来的主控照旧')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        self.assertIn('下一轮生效', self.cmd('/model 主控 agy'), '精简好以后就能换')
        self.assertEqual(self.t.runtime('ctrl')['agent'], 'agy')

    def test_model_ctrl_reset_refused_when_default_agent_does_not_fit(self):
        self.ready_agy()
        self.assertIn('缺省智能体定为', self.cmd('/agents use agy'))
        self.cmd('/model 主控 claude')
        base = self.pad_chat()
        out = self.cmd('/model 主控 默认')
        self.assertEqual(self.t.runtime('ctrl')['agent'], 'claude', '显式指定的那家照旧，没换成缺省的 agy')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        out = self.cmd('/model 主控 默认')
        self.assertIn('智能体换回 Antigravity', out); self.assertIn('下一轮生效', out); self.assertEqual(self.t.runtime('ctrl')['agent'], '', '精简好以后就换回缺省的 agy')

    def test_agents_use_refused_when_rules_do_not_fit(self):
        self.ready_agy()
        self.assertIn('缺省智能体定为', self.cmd('/agents use claude'))
        base = self.pad_chat()
        out = self.cmd('/agents use agy')
        self.assertIn('先不换', out); self.assertIn('缺省智能体不改成 Antigravity', out); self.assertIn('新会话也开不了工', out); self.assertIn('缺省智能体照旧', out)
        self.assertEqual(self.t.agents.owner_default_agent(), 'claude')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        self.assertIn('缺省智能体定为', self.cmd('/agents use agy'))
        self.assertEqual(self.t.agents.owner_default_agent(), 'agy')

    def test_status_warns_when_the_default_controller_does_not_fit(self):
        """没显式指定、按缺省那家当主控的：装不下时 /status 也先说（各节多大、怎么办），对主人说“你”。"""
        self.ready_agy()
        self.assertIn('缺省智能体定为', self.cmd('/agents use agy'))
        base = self.pad_chat()
        out = self.cmd('/status')
        self.assertIn('注意：', out); self.assertIn('超过 agy 的', out); self.assertIn('你发 /model 主控 claude', out)
        self.assertNotIn(f'{self.b.OWNER_NAME}发', out)
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        self.assertNotIn('超过 agy 的', self.cmd('/status'))

    def test_model_member_refused_until_shared_rules_are_trimmed(self):
        self.ready_agy(); lead = self.lead()
        base = self.pad_shared()
        self.assertIn('超过 agy 的', self.t.rules_fit('agy', kind='task', member=lead))
        out = self.cmd(f'/model {lead} agy gemini-4-neon-medium')
        self.assertIn('先不换', out); self.assertIn(f'装不下 {lead} 的规则文件', out); self.assertIn('rules.shared', out)
        self.assertNotIn('定下了', out)
        self.assertEqual(self.t.members.get(self.t._me(), lead)['agent'], 'claude', '成员照旧')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        self.assertIn('定下了', self.cmd(f'/model {lead} agy gemini-4-neon-medium'))
        self.assertEqual(self.t.members.get(self.t._me(), lead)['agent'], 'agy')

    def test_member_add_and_set_refused(self):
        self.ready_agy(); lead = self.lead()
        ctx = {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王'}}
        base = self.pad_shared()
        ok, msg = self.t.members.command(self.t._me(), 'member', {'do': 'set', 'name': lead, 'agent': 'agy'}, ctx)
        self.assertFalse(ok); self.assertIn('先不换', msg); self.assertIn('装不下', msg)
        self.assertEqual(self.t.members.get(self.t._me(), lead)['agent'], 'claude')
        ok, msg = self.t.members.command(self.t._me(), 'member', {'do': 'add', 'name': '新人', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测试', 'objective': '做好'}, ctx)
        self.assertFalse(ok); self.assertIn('先不换', msg); self.assertIn('装不下 新人 的规则文件', msg)
        self.assertIsNone(self.t.members.get(self.t._me(), '新人'), '没建成半个成员')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        ok, msg = self.t.members.command(self.t._me(), 'member', {'do': 'set', 'name': lead, 'agent': 'agy'}, ctx)
        self.assertTrue(ok, msg); self.assertEqual(self.t.members.get(self.t._me(), lead)['agent'], 'agy')

    def test_task_switch_refused_and_dispatch_boundary_sees_it(self):
        self.ready_agy()
        t = self.e.task(status='failed', model='', effort='', verify='true', role='开发', session_started=True)
        self.t.update(t['id'], _force=True, model='', effort='')
        ref = self.t.ref(self.t.load(t['id']))
        self.assertEqual(self.t.rules_fit('agy', kind='task', project='proj', role='开发'), '', '没加之前能换')
        base = self.pad_shared()
        out = self.cmd(f'/model {ref} agy')
        self.assertIn('不能换给 agy', out); self.assertIn('超过 agy 的', out); self.assertNotIn('下一轮生效', out)
        self.assertEqual(self.t.load(t['id']).get('agent') or '', '', '任务照旧')
        z = self.t.agents.Agy(self.t.agents.profile(self.t._me(), 'agy', probe=False).get('conf') or {})
        self.assertIn('超过 agy 的', self.t.agents.unfit(self.t._me(), z, {'project': 'proj', 'repo': str(self.e.repo), 'role': '开发', 'verify': 'true'}, True, ''), '派活时也在这里拦')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        self.assertEqual(self.t.agents.unfit(self.t._me(), z, {'project': 'proj', 'repo': str(self.e.repo), 'role': '开发', 'verify': 'true'}, True, ''), '')
        self.assertIn('下一轮生效', self.cmd(f'/model {ref} agy'))

    def test_owner_is_you_in_these_receipts(self):
        """对主人说话用“你”，不用主人的名字。"""
        self.ready_agy(); base = self.pad_chat()
        out = self.cmd('/model 主控 agy') + self.cmd('/agents use agy')
        self.assertIn('主控照旧，没动', out); self.assertIn('缺省智能体照旧，没动', out)
        self.assertNotIn(f'{self.b.OWNER_NAME}发 ', out); self.assertNotIn(f'找{self.b.OWNER_NAME}', out)
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        task = self.e.task(status='pending', title='要批的活')
        detail = self.b.task_command(self.e.ev(f'/task {self.t.ref(task)}'))
        self.assertIn('要你批：', detail); self.assertIn('等你批', detail); self.assertNotIn(f'要{self.b.OWNER_NAME}批', detail); self.assertNotIn(f'等{self.b.OWNER_NAME}批', detail)
        self.assertIn('等你批', self.cmd('/status')); self.assertNotIn(f'要{self.b.OWNER_NAME}批', self.cmd('/status'))


if __name__ == '__main__':
    unittest.main()


class HowTo(TT.Base):
    """/model 主控 X（成员也一样）当场核对这家能不能用：不能用就不换，回执说清为什么、怎么办（约定 2）。
    “怎么办”只有 agents.how_to 一个来源：没装给装法（deps.json 按各家登记的 install），没登录给主人自己在终端里跑的登录命令（适配器类上的 login_cmd）；
    /model、/agents、/status、每轮开工、启动体检、派活、给成员换，说的都是它。"""
    def cmd(self, text, **kw): return self.b.service_command(dict(self.e.ev(text), **kw))

    def devin_not_logged_in(self):
        """devin 装了但没登录：清单缓存里记着 login False（真机是 devin auth status 不以 Logged in 开头）。"""
        fake = self.e.bin / 'devin'; fake.write_text('#!/bin/sh\nexit 0\n'); fake.chmod(0o755)
        p = Path(self.t.agents._cat_path()); p.parent.mkdir(exist_ok=True)
        d = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {"agents": {}, "defaults": {}}
        d.setdefault('agents', {})['devin'] = {"checked": time.time(), "supported": True, "program": str(fake), "ok": False, "login": False, "models": [], "efforts": [], "error": ""}
        p.write_text(json.dumps(d), encoding='utf-8')
        self.addCleanup(lambda: fake.unlink(missing_ok=True))

    def zcode_configured_but_missing(self):
        """配置里写了 zcode，程序却不在：/agents、/status 的“没装好”那一行是给这种的。"""
        self.t.T['agents'] = {'zcode': {'cmd': ['/nonexistent/zcode'], 'model': 'glm-x'}}
        self.addCleanup(lambda: self.t.T.__setitem__('agents', {}))
        self.b.agent_updates.note('zcode', installed='', latest=None, checked=time.time(), source='x', why='没装好或查不到版本号')

    def test_not_installed_receipt_tells_how_to_install(self):
        A, out = self.t.agents, self.cmd('/model 主控 agy')
        for w in ('没装', '先不换', '装法', A._deps_install('agy'), '/agents refresh'): self.assertIn(w, out, w)
        self.assertIn(A.how_to('agy', 'not_installed'), out)
        for w in ('换成', '下一轮生效'): self.assertNotIn(w, out, w)
        self.assertEqual(self.t.runtime('ctrl')['agent'], '')

    def test_not_logged_in_receipt_tells_the_login_command(self):
        self.devin_not_logged_in()
        A, out = self.t.agents, self.cmd('/model 主控 devin')
        for w in ('没登录', '先不换', '终端', f"`{A.Devin.login_cmd}`", '/agents refresh'): self.assertIn(w, out, w)
        self.assertEqual(A.Devin.login_cmd, 'devin auth login')
        self.assertNotIn('换成', out); self.assertEqual(self.t.runtime('ctrl')['agent'], '')

    def test_registry_covers_every_agent_and_is_not_hardcoded_in_texts(self):
        """每家都登记：装法在 deps.json，登录命令在适配器类（没有的写 None，回执退到“在终端里登录它”）；词表里不写死任何一家的装法和登录命令。"""
        A, texts = self.t.agents, json.dumps(self.t.i18n.TEXT, ensure_ascii=False)
        for n, cls in A.AGENTS.items():
            self.assertTrue(hasattr(cls, 'login_cmd'), f'{n} 没登记 login_cmd')
            self.assertIn(A._deps_install(n), A.how_to(n, 'not_installed'), n); self.assertIn('/agents refresh', A.how_to(n, 'not_installed'))
            self.assertIn('/agents refresh', A.how_to(n, 'not_logged_in'), n)
            if cls.login_cmd: self.assertIn(f"`{cls.login_cmd}`", A.how_to(n, 'not_logged_in'), n)
            if cls.login_cmd and ' ' in cls.login_cmd: self.assertFalse(cls.login_cmd in texts, f'{n} 的登录命令写死在词表里了')   # 只带空格的命令才查：光一个“claude”词表里到处是
            if A._deps_install(n).startswith(('http', 'npm ')): self.assertFalse(A._deps_install(n) in texts, f'{n} 的装法写死在词表里了')
        self.assertEqual(A.how_to('devin', 'paused'), ''); self.assertEqual(A.how_to('claude', 'ok'), '')
        self.assertIn('/agents refresh', A.how_to('agy', 'unusable'))

    def test_every_receipt_draws_the_same_how_to(self):
        A, how = self.t.agents, None
        lead = self.t.members.lead_of(self.t._me(), 'proj')['name']
        ctx = {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王'}}
        how = A.how_to('agy', 'not_installed')
        self.assertTrue(how)
        outs = {
            '/model 主控 agy': self.cmd('/model 主控 agy'),
            '/agents use agy': self.cmd('/agents use agy'),
            '/agents models agy': self.cmd('/agents models agy'),
            '/agents default agy 模型': self.cmd('/agents default agy gemini-4-neon-high'),
            '/model 成员': self.cmd(f'/model {lead} agy gemini-4-neon-high'),
            'member add': self.t.members.command(self.t._me(), 'member', {'do': 'add', 'name': '新人', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测试', 'objective': '做好'}, ctx)[1],
            '派活': A.unfit(self.t._me(), A.Agy({}), {'project': 'proj', 'repo': str(self.e.repo), 'role': '开发', 'verify': 'true'}, True, ''),
            '每轮开工': self.b.run_agent_once({'agent': 'agy'}, 'k', {}, 'hi', True, True, 'c', False, None, 0, None),
        }
        self.zcode_configured_but_missing()
        outs['/agents'] = self.cmd('/agents'); outs['/status'] = self.cmd('/status')
        how_z = A.how_to('zcode', 'not_installed')
        for where, out in outs.items():
            with self.subTest(where=where):
                self.assertIn(how_z if where in ('/agents', '/status') else how, out, f'{where} 的回执没用同一个来源')
        self.assertIn('先不换', outs['/model 主控 agy']); self.assertIn('没保存', outs['/agents use agy'])
        for w in ('定下了', '换成', '下一轮生效'): self.assertNotIn(w, outs['/model 成员'], w)
        self.assertIn('主控设成了 agy，可它现在不能用：没装', outs['每轮开工'])

    def test_startup_check_tells_the_owner_why_and_how_once(self):
        self.devin_not_logged_in()
        self.t.set_runtime('ctrl', '主人', '测试', agent='devin')
        said = []; self.b.owner_say = lambda text: said.append(text) or True
        self.b.startup_check()
        self.assertEqual(len(said), 1, said)
        for w in ('启动体检', '主控设成了 Devin', '没登录', f"`{self.t.agents.Devin.login_cmd}`", '/agents refresh'): self.assertIn(w, said[0], w)
        self.assertNotIn(f'{self.b.OWNER_NAME}发', said[0])
        self.b.startup_check(); self.assertEqual(len(said), 1, '同一句话不重复发')
        self.assertEqual(self.t.runtime('ctrl')['agent'], 'devin', '不悄悄换智能体')
        self.t.set_runtime('ctrl', '主人', '测试', agent='claude'); said.clear(); self.b.startup_check(); self.assertEqual(said, [], '能用就不说')

