"""换主控、任务的智能体、模型、思考档：主人用 /model，主控用 tasks.py task --do 换模型。
换智能体的每个入口（/model 主控、/agents use、/model 成员、member add/set、/model 任务）先核对这家装不装得下规则文件，装不下就不换。
核对用的就是开工时实际要用的那一份数据（成员档案、项目的常驻提示词）：派活、触发器、启动体检也一样（ExactInput）；
建成员、改成员核对的是改完以后的那份档案，装不下或算不出就整条拒绝，每个登记入口核对的那份跟开工读的那份逐项相等；
换不换家只问 tasks.may_switch_agent：点名的、成员档案定的智能体接不了这件活就不建任务，系统自己选的才换，升级前没写来源的任务按系统选的算；建任务算不出成员档案就拒绝；
派活没成撤掉这次新建的临时成员；老定时任务建任务前也核对；建完才挂上版本负责人的那一种不换别家、回执说清。

Input:  test_team 的临时实例（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import re
import sys
import tempfile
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
        self.assertIn('主控：Claude Code · 模型和思考档未固定，由 Claude Code 当场决定 · 固定：/model 主控 opus xhigh', self.cmd('/model'))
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

    def test_controller_alias_is_accepted(self):
        self.assertIn('下一轮生效', self.cmd('/model controller opus high'))
        cur = self.t.runtime('ctrl')
        self.assertEqual((cur['model'], cur['effort']), ('opus', 'high'))

    def test_status_has_no_default_wording(self):
        out = self.cmd('/model')
        self.assertNotIn('默认模型', out)
        self.assertEqual(out.splitlines()[0], '主控：Claude Code · 模型和思考档未固定，由 Claude Code 当场决定 · 固定：/model 主控 opus xhigh')
        self.assertEqual(out.count('模型和思考档未固定，由 Claude Code 当场决定'), 1, '同一句话不重复两遍')

    def test_status_shows_seen_claude_model(self):
        self.t.note_agent_model('claude', 'claude-seen-test-9')
        out = self.cmd('/model')
        self.assertEqual(out.splitlines()[0], '主控：Claude Code · claude-seen-test-9 · 思考档未固定，由 Claude Code 当场决定 · 固定：/model 主控 claude-seen-test-9 xhigh')

    def test_status_with_only_claude_effort_still_marks_model_unfixed(self):
        d = self.e.home / '.claude'; d.mkdir(exist_ok=True)
        (d / 'settings.json').write_text('{"effort":"high"}', encoding='utf-8')
        out = self.cmd('/model')
        self.assertEqual(out.splitlines()[0], '主控：Claude Code · 思考 high · 模型未固定，由 Claude Code 当场决定 · 固定：/model 主控 opus high')


    def test_status_reads_claude_settings_model_and_effort(self):
        d = self.e.home / '.claude'; d.mkdir(exist_ok=True)
        (d / 'settings.json').write_text('{"model":"claude-config-test-9","effort":"high"}', encoding='utf-8')
        self.assertEqual(self.cmd('/model').splitlines()[0], '主控：Claude Code · claude-config-test-9 · 思考 high')

    def test_status_reads_model_reported_by_claude_version(self):
        f = self.e.bin / 'claude'
        f.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo \'{"model":"claude-version-test-9","effort":"high"}\'; exit 0; fi\nexit 1\n')
        f.chmod(0o755)
        out = self.cmd('/model').splitlines()[0]
        self.assertIn('claude-version-test-9', out)
        self.assertIn('思考 high', out)
        self.assertNotIn('跟随', out)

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
        self.assertIn('Claude Code · 模型和思考档未固定，由 Claude Code 当场决定 · 固定：/model 主控 opus xhigh', out)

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
        self.assertIn('超过 agy 的', self.t.rules_fit('agy', {'member': lead}))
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
        self.assertFalse(ok); self.assertIn('先不建', msg); self.assertIn('装不下 新人 建成以后的规则文件', msg); self.assertIn('没建成，什么都没留', msg)
        self.assertIsNone(self.t.members.get(self.t._me(), '新人'), '没建成半个成员')
        Path(self.t.RULES).write_text(base, encoding='utf-8')
        ok, msg = self.t.members.command(self.t._me(), 'member', {'do': 'set', 'name': lead, 'agent': 'agy'}, ctx)
        self.assertTrue(ok, msg); self.assertEqual(self.t.members.get(self.t._me(), lead)['agent'], 'agy')

    def test_task_switch_refused_and_dispatch_boundary_sees_it(self):
        self.ready_agy()
        t = self.e.task(status='failed', model='', effort='', verify='true', role='开发', session_started=True)
        self.t.update(t['id'], _force=True, model='', effort='')
        ref = self.t.ref(self.t.load(t['id']))
        self.assertEqual(self.t.rules_fit('agy', {'project': 'proj', 'role': '开发'}), '', '没加之前能换')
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


def _devin_not_logged_in(test):
    """devin 装了但没登录：清单缓存里记着 login False（真机是 devin auth status 不以 Logged in 开头）。"""
    fake = test.e.bin / 'devin'; fake.write_text('#!/bin/sh\nexit 0\n'); fake.chmod(0o755)
    p = Path(test.t.agents._cat_path()); p.parent.mkdir(exist_ok=True)
    d = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {"agents": {}, "defaults": {}}
    d.setdefault('agents', {})['devin'] = {"checked": time.time(), "supported": True, "program": str(fake), "ok": False, "login": False, "models": [], "efforts": [], "error": ""}
    p.write_text(json.dumps(d), encoding='utf-8')
    test.addCleanup(lambda: fake.unlink(missing_ok=True))


class HowTo(TT.Base):
    """/model 主控 X（成员也一样）当场核对这家能不能用：不能用就不换，回执说清为什么、怎么办（约定 2）。
    “怎么办”只有 agents.how_to 一个来源：没装给装法（deps.json 按各家登记的 install），没登录给主人自己在终端里跑的登录命令（适配器类上的 login_cmd）；
    /model、/agents、/status、每轮开工、启动体检、派活、给成员换，说的都是它。"""
    def cmd(self, text, **kw): return self.b.service_command(dict(self.e.ev(text), **kw))

    def devin_not_logged_in(self): _devin_not_logged_in(self)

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

    def test_broken_deps_manifest_is_reported_not_hidden(self):
        """deps.json 读不到、坏了：不悄悄当成没登记退到通用装法。回执写明是哪份清单、什么错，通用装法和 /agents refresh 照给，也不冒充这家的装法。"""
        A, real = self.t.agents, self.t.agents.__file__
        specific = A._deps_install('agy')
        self.assertTrue(specific)
        self.addCleanup(setattr, A, '__file__', real)
        with tempfile.TemporaryDirectory() as td:
            A.__file__ = os.path.join(td, 'agents.py')   # deps.json 跟着模块所在目录找：指到没有它的目录就是读不到
            for junk, err in ((None, 'FileNotFoundError'), ('{bad', 'JSONDecodeError')):
                if junk is not None: Path(td, 'deps.json').write_text(junk, encoding='utf-8')
                with self.subTest(err=err):
                    out = A.how_to('agy', 'not_installed')
                    for w in ('app/deps.json', err, 'docs/setup.md', '/agents refresh'): self.assertIn(w, out, w)
                    if err == 'JSONDecodeError': self.assertRegex(out, r'line 1 column [12]')
                    self.assertNotIn(specific, out)
                    self.assertFalse(out.rstrip().endswith(('。', '.', '！', '!')), '返回的话不带句尾标点，由接它的人补')
        self.assertEqual(A.how_to('agy', 'paused'), '')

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


class ExactInput(TT.Base):
    """开工前核对用的就是开工时实际要用的那一份数据（Devin 审查）：成员档案、项目的常驻提示词都在核对里；
    派活、触发器、直达对话、换智能体、启动体检走的是同一个核对函数 tasks.rules_fit(agent, 数据)。"""
    LINE = '- 共享的一条\n'   # 18 字节

    def cmd(self, text, **kw): return self.b.service_command(dict(self.e.ev(text), **kw))

    def ready_agy(self):
        """agy 可用：夹具的假程序，种好默认模型。"""
        self.t.T.setdefault('agents', {})['agy'] = {'model': 'gemini-4-neon-medium', 'repos': ['*']}
        A.vendor_fakes(self.e, names=('agy',))
        self.addCleanup(self.t.T['agents'].pop, 'agy', None)

    def ctx(self):
        return {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王'}}

    def lead(self): return self.t.members.lead_of(self.t._me(), 'proj')['name']

    def agy(self): return self.t.agents.Agy(self.t.agents.profile(self.t._me(), 'agy', probe=False).get('conf') or {})

    def test_harness_lists_do_not_gate_member_switch_or_named_dispatch(self):
        """权限跟成员走，不按智能体划：配置里 agy 的 repos 是空名单、roles 只许宣发（老实例留下的写法），主人照样把负责人换成 agy、
        照样建 agy 的成员、照样派点名 agy 的活（仓库不在名单里、角色不在 roles 里都一样）。接不了的原因里只说能力，不说“试点”“可用范围”。"""
        self.ready_agy(); self.t.T['agents']['agy'].update(repos=[], roles=['宣发'])
        lead = self.lead(); ctx = self.ctx(); tk = self.t._me()
        out = self.cmd(f'/model {lead} agy gemini-4-neon-medium')
        self.assertIn('定下了', out); self.assertEqual(self.t.members.get(tk, lead)['agent'], 'agy')
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '新人', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测试', 'objective': '做好'}, ctx)
        self.assertTrue(ok, msg); self.assertEqual(tk.members.get(tk, '新人')['agent'], 'agy')
        d = self.t.directive_of({'title': '名单外的活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'agent': 'agy', 'role': '宣发'})
        out = self.b.dispatch_one(self.e.ev('派'), d)
        made = [x for x in self.t.all_tasks() if x['title'] == '名单外的活']
        self.assertEqual([(x.get('agent'), x.get('agent_first')) for x in made], [('agy', 'agy')], out)
        for text in (out, msg): self.assertNotIn('试点', text); self.assertNotIn('可用范围', text)
        # 接不了的原因只说能力：点名的这家没装好，就是“没装”，不是名单的事
        self.t.T['agents']['agy'] = {'repos': [str(self.e.repo)], 'model': 'gemini-4-neon-medium', 'bin': str(self.e.base / 'no-such-agy')}
        name, why = tk.agents.explicit_agent_error(tk, 'agy', str(self.e.repo))
        self.assertEqual(name, ''); self.assertTrue(why.strip())
        for w in ('试点', '可用范围', '名单'): self.assertNotIn(w, why)
        d = self.t.directive_of({'title': '派不成的活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'agent': 'agy'})
        out = self.b.dispatch_one(self.e.ev('派'), d)
        self.assertIn('派活没成', str(out))
        for w in ('试点', '可用范围'): self.assertNotIn(w, str(out))   # 失败是结果对象：str() 判内容

    def plain(self):   # 没有成员档案的一份派活字段：项目、角色、仓库、验证都有
        return {'project': 'proj', 'repo': str(self.e.repo), 'role': '开发', 'verify': 'true'}

    def pad_shared_under_limit(self, fits, over):
        """往共享节“安全底线”补字节，补到带上 fits 这份成员档案刚好还装得下 agy 的上限、换成分量更大的 over 就超（fits 给空串就是不带档案）。
        核对要是看错了档案（漏了新档案、拿了旧的），就会放行。"""
        f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        rs, L = self.t.rules_size, self.t.agents.AGY_RULES_MAX
        def size(n, prof):
            f.write_text(base + '\n## 安全底线\n\n' + self.LINE * n, encoding='utf-8')
            return rs.size(self.t.task_text('proj', '开发', prof), self.t.agents.Agy)
        self.assertGreater(len(over.encode()), len(fits.encode()), '夹具：over 得比 fits 大才分得出核对看的是哪份')
        n = 0
        while size(n + 1, fits) <= L: n += 1
        self.assertLessEqual(size(n, fits), L); self.assertGreater(size(n, over), L, '夹具：换成 over 这份就超')
        self.addCleanup(lambda: f.write_text(base, encoding='utf-8'))

    def long_project_prompt(self):
        d = self.e.inst / 'prompts' / '项目'; d.mkdir(parents=True, exist_ok=True)
        (d / 'proj.md').write_text('# 项目的长期要求\n' + '- 很长的一条\n' * 1500, encoding='utf-8')

    def test_member_profile_alone_is_enough_to_refuse_the_switch(self):
        """成员自己的设定很长：不带成员档案装得下，带上就超。给这个成员的任务换 agy 当场拒——核对看的就是带成员档案的那份
        （存活变异：unfit 不看成员档案）。"""
        self.ready_agy(); lead, tk = self.lead(), self.t._me()
        ok, msg = self.t.members.command(tk, 'member', {'do': 'set', 'name': lead, 'persona': '己' * 500}, self.ctx()); self.assertTrue(ok, msg)
        self.pad_shared_under_limit('', self.t.members.profile(tk, lead))
        z = self.agy()
        self.assertEqual(self.t.agents.unfit(tk, z, self.plain(), True, ''), '', '夹具：没有成员档案时装得下')
        t = self.t.load(self.e.task(member=lead, thing=f'成员-{lead}', status='failed', verify='true', session_started=True)['id'])
        self.assertIn('超过 agy 的', self.t.rules_fit('agy', t))
        self.assertIn('超过 agy 的', self.t.agents.unfit(tk, z, t, True, ''), '核对要带上成员档案（开工真用的那份）')
        out = self.cmd(f"/model {self.t.ref(t)} agy")
        self.assertIn('不能换给 agy', out); self.assertIn('超过 agy 的', out); self.assertNotIn('下一轮生效', out)
        self.assertEqual(self.t.load(t['id']).get('agent') or '', '', '任务照旧')

    def test_create_refuses_when_the_profile_cannot_be_rendered(self):
        """建任务时算不出成员档案：拒绝建任务并说清，不存空档案（存了的话开工时会现渲染，成员一改设定，同一任务的开场提示就变了；第三轮复审）。
        正常建成的任务存的是建成时那份档案：之后成员改设定，同一任务的开工输入不变。"""
        self.ready_agy(); tk = self.t._me(); lead = self.lead(); real = tk.members.profile; fail = []
        tk.members.profile = lambda tk_, m: 1 / 0 if fail else real(tk_, m); self.addCleanup(setattr, tk.members, 'profile', real)
        kw = dict(title='冻住', repo=str(self.e.repo), brief='做', verify='true', role='开发', thing='线', member=lead, agent='agy', model='gemini-4-neon-medium', effort='high',
                  requester={'channel': 'feishu', 'id': 'u', 'name': '主人', 'owner': True}, origin={'channel': 'feishu'})
        n0 = len(self.t.all_tasks()); fail.append(1)
        with self.assertRaises(ValueError) as cm: tk.create(**kw)
        for w in ('先不建任务', lead, 'ZeroDivisionError'): self.assertIn(w, str(cm.exception))
        self.assertEqual(len(self.t.all_tasks()), n0, '没建任务')
        fail.clear(); t = tk.create(**kw); self.assertTrue(t.get('profile'), '存的是建成时那份档案')
        before = tk.task_rules_input(dict(t))
        ok, msg = tk.members.command(tk, 'member', {'do': 'set', 'name': lead, 'persona': '新设定' * 200}, self.ctx()); self.assertTrue(ok, msg)
        self.assertEqual(tk.task_rules_input(dict(tk.load(t['id']))), before, '成员改了设定，同一任务的开工输入不变')

    def test_dispatch_named_agent_is_refused_not_switched(self):
        """派活点名 agy、活交给临时成员：开工前那道边界核对拿不到临时成员的档案（少算几百字节）照样放行；建任务之前按交给 create 的那份字段
        （临时成员的档案已经在里面）再核对。装不下：点名的智能体是定下来的，不换别家、不建任务，回执说清原因和精简办法
        （第三轮复审主幕僚裁定：以前建成任务再改成 Claude，可成员的权限是按 agy 批的）。"""
        self.ready_agy(); tk = self.t._me()
        mf, err = self.t.members.dispatch_fields(tk, {'title': 'x', 'brief': 'x', 'verify': 'true'}, str(self.e.repo), plan=False)
        self.assertEqual((mf or {}).get('_how'), 'temp', (mf, err))
        self.pad_shared_under_limit('', self.t.members.profile(tk, mf['member']))
        d = self.t.directive_of({'title': '小活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'agent': 'agy'})
        self.assertEqual(self.t.agents.unfit(tk, self.agy(), dict(d, repo=str(self.e.repo)), True, ''), '', '夹具：开工前那道核对没有临时成员的档案，放行了')
        out = self.b.dispatch_one(self.e.ev('派'), d)
        self.assertEqual([x for x in self.t.all_tasks() if x['title'] == '小活'], [], '不建任务：建了也开不了工，又不许换别家')
        for w in ('派活没成', '不换别家接手', 'Antigravity', '超过 agy 的', '精简 rules.shared'): self.assertIn(w, str(out), w)
        self.assertNotIn('改用', str(out)); self.assertNotIn('排上了', str(out))

    def test_system_chosen_agent_is_switched_and_says_so(self):
        """智能体是系统自己选的（任务上记着 agent_auto）：装不下才换成内置的那家接手，换完模型按服务定的档走（auto_model，不能丢）、记一笔决策；
        定下来的那家（成员的任务）同一个函数问下来是不许换。换不换家只问 tasks.may_switch_agent。"""
        self.ready_agy(); tk = self.t._me()
        base = {'title': '自己选的', 'repo': str(self.e.repo), 'brief': '做', 'verify': 'true', 'role': '开发', 'agent': 'agy', 'model': 'gemini-4-neon-medium', 'effort': 'high',
                'auto_model': False, 'agent_back': {'model': 'sonnet', 'effort': 'low'}, 'requester': {'channel': 'feishu', 'id': 'u', 'name': '主人', 'owner': True}}
        self.pad_shared_under_limit('', tk.members.profile(tk, tk.members.lead_of(tk, 'proj')))
        t = tk.create(**base, thing='线', profile='很' * 900, agent_auto=True)   # 系统选的这家带着一份档案：装不下
        why, switched = tk.task_agent_unfit(tk.load(t['id']))
        got = tk.load(t['id'])
        self.assertTrue(switched, why); self.assertIn('超过 agy 的', why)
        self.assertEqual((got.get('agent') or '', got.get('model'), got.get('effort')), ('', 'sonnet', 'low'), '换成内置的那家，回到上一档的模型')
        self.assertTrue(got.get('auto_model'), '换过去以后模型、思考档归服务定（返工升档），不再按点名时定的')
        self.assertEqual([d['kind'] for d in self.e.decisions()][-1], '换智能体接手')
        self.assertEqual(tk.may_switch_agent(dict(base, agent_auto=True)), '', '系统自己选的：许换'); self.assertIn('点名的', tk.may_switch_agent(dict(base, agent_auto=False)), '写着是点名的：不许换')
        self.assertEqual(tk.may_switch_agent(dict(base)), '', '没写来源的老任务：按系统选的算')
        n0 = len(self.t.all_tasks())
        with self.assertRaises(ValueError) as cm: tk.create(**base, thing='线', member=self.lead(), agent_auto=False)   # 直接建任务也先问：装不下就不建
        for w in ('不换别家接手', '超过 agy 的'): self.assertIn(w, str(cm.exception))
        self.assertEqual(len(self.t.all_tasks()), n0, '没建任务')

    def test_member_agent_recorded_in_its_profile_is_a_preference_too(self):
        """建成员时写了 --agent agy（档案上记着 agent_req）、没有已批权限范围：这家也只是偏好。派活块只写交给它，它装不下规则文件时
        照样建任务、换到别家，回执写明；没人在派活块里点名，就不算点名。"""
        self.ready_agy(); tk = self.t._me(); ctx = self.ctx()
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '目标', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测'}, ctx); self.assertTrue(ok, msg)
        self.assertEqual(tk.members.get(tk, '目标').get('agent_req'), 'agy', '夹具：档案上记着 agent_req')
        self.pad_shared_under_limit('', tk.members.profile(tk, tk.members.get(tk, '目标')))
        d = self.t.directive_of({'title': '复审', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'member': '目标'})
        out = self.b.dispatch_one(self.e.ev('派'), d)
        made = [x for x in self.t.all_tasks() if x['title'] == '复审']
        self.assertEqual(len(made), 1, out)
        self.assertEqual((made[0].get('member'), made[0].get('agent') or '', made[0].get('agent_first'), made[0].get('agent_req')), ('目标', '', 'agy', ''), '建在成员名下、换到内置那家')
        for w in ('Antigravity 接不了', '超过 agy 的', '精简', '改用 Claude Code'): self.assertIn(w, out, w)
        self.assertNotIn('派活没成', out)

    def test_legacy_tasks_without_provenance_count_as_system_chosen(self):
        """升级场景：升级前建的任务记录上没有 agent_auto。按“没写来源 = 系统选的”算，交接、换人接手不拦；
        除非智能体其实是有人定下来的——主人给这家定过模型（任务属于带已批权限范围的成员，P1b MR5 起不再是理由：权限跟成员走）。"""
        self.ready_agy(); tk = self.t._me(); ctx = self.ctx()
        kw = dict(title='老的', repo=str(self.e.repo), brief='做', verify='true', thing='线', agent='agy', model='gemini-4-neon-medium', effort='high',
                  requester={'channel': 'feishu', 'id': 'u', 'name': '主人', 'owner': True}, origin={'channel': 'feishu'})
        old = tk.create(**kw)
        self.assertNotIn('agent_auto', old, '夹具：升级前的记录没写来源')
        self.assertEqual(tk.may_switch_agent(old), '', '没写来源：按系统选的算，许换')
        shared = self.e.work / 'shared'; shared.mkdir(exist_ok=True)
        octx = dict(ctx, creator={'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}})
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '有权', 'repo': str(self.e.repo), 'intro': '测', 'objective': '测', 'read': str(shared), 'tools': 'Read Bash'}, octx); self.assertTrue(ok, msg)
        pend = [x for x in tk.members.load(tk)['approvals'] if x.get('member') == '有权' and x.get('status') == 'pending']
        self.assertTrue(pend, '夹具：项目外权限要主人批'); tk.members.approve(tk, pend[-1]['id'], True)
        self.assertTrue(tk.members.scoped(tk.members.get(tk, '有权')) and tk.members.get(tk, '有权').get('approved'), '夹具：这个成员带已批的权限范围')
        scoped = tk.create(**dict(kw, title='带权限的成员', member='有权'))
        self.assertEqual(tk.may_switch_agent(scoped), '', '带已批的权限范围不再是换家的理由（P1b MR5）：权限跟成员走')
        self.assertEqual(tk.may_switch_agent(scoped, 'devin'), '', '点名换去哪一家也照换')
        for w in ('已批的项目外权限', '不能跨智能体', '重新走权限批准', '不跨智能体'):
            self.assertNotIn(w, tk.may_switch_agent(scoped) + tk.may_switch_agent(scoped, 'devin'), w)   # 旧理由不再出现
        self.assertEqual(tk.may_switch_agent(scoped, 'agy'), '', '还是同一家：只换会话，不算换家')
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '档案', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测'}, ctx); self.assertTrue(ok, msg)
        self.assertEqual(tk.may_switch_agent(tk.create(**dict(kw, title='成员档案写着别家', member='档案'))), '', '成员档案带出来的不算为这件任务点的：没有已批的项目外权限就照交接链走（#163）')
        self.assertIn('不换别家接手', tk.may_switch_agent(dict(old, agent_model_owner=True)), '主人给这家定过模型：不许换')

    def test_dispatch_refusal_removes_the_temp_member_it_created(self):
        """派活没成（被拒、建任务出错）：这次 dispatch_fields 新建的临时成员撤掉，成员表跟派活前一致；派活前就有的临时成员不动。"""
        self.ready_agy(); tk = self.t._me()
        d = self.t.directive_of({'title': '小活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'agent': 'agy'})
        self.t.members.dispatch_fields(tk, dict(d, brief='x', verify='true'), str(self.e.repo), plan=False)
        keep = tk.members.load(tk)['members']; self.assertTrue(any(m.get('temp') for m in keep.values()), '夹具：派活前已有一个临时成员，它不能被撤')
        self.long_project_prompt()   # 点名的 agy 装不下：开工前那道核对就拒了，这时临时成员已经建好
        out = self.b.dispatch_one(self.e.ev('派'), d)
        self.assertIn('派活没成', str(out)); self.assertEqual(tk.members.load(tk)['members'], keep, '被拒以后成员表跟派活前一致')
        self.assertEqual([x for x in self.t.all_tasks() if x['title'] == '小活'], [], '没建任务')
        (self.e.inst / 'prompts' / '项目' / 'proj.md').unlink()
        real = tk.members.profile
        tk.members.profile = lambda tk_, m: 1 / 0 if isinstance(m, str) and m not in keep else real(tk_, m); self.addCleanup(setattr, tk.members, 'profile', real)
        with self.assertRaises((ValueError, ZeroDivisionError)): self.b.dispatch_one(self.e.ev('派'), d)   # 建任务时算不出新成员的档案：抛错，临时成员同样撤掉
        self.assertEqual(tk.members.load(tk)['members'], keep, '建任务出错同理')

    def test_member_profile_agent_is_a_preference_when_rules_do_not_fit(self):
        """没有已批权限范围的成员，档案里写的智能体只算偏好（第四轮复审）：它装不下规则文件时，派活和触发器照 may_switch_agent 的许换分支把这件活
        放到别家做，回执写明换了谁、为什么，任务上记下偏好和原因。只有派活时点名的才拒绝（带已批范围 P1b MR5 起不再是理由）。"""
        self.ready_agy(); tk = self.t._me(); ctx = self.ctx()
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '目标', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测'}, ctx); self.assertTrue(ok, msg)
        d = tk.members.load(tk); d['members']['目标'].pop('agent_req', None); tk.members.save(tk, d)   # 升级前已有的档案只有 agent，没有后来才补的 agent_req
        M = tk.members; m = M.get(tk, '目标')
        self.assertEqual(M.bound_agent_req(tk, m), '', '档案里只写了 agent、没有已批范围：不合成点名')
        self.assertEqual(M.bound_agent_req(tk, dict(m, agent_req='agy')), 'agy', '建成员、改成员时有人写下的 agent_req 才算档案里点名的')
        self.assertEqual(M.bound_agent_req(tk, dict(m, perms={}, agent_req='', approved={'read': ['/x']})), '', '带已批范围的成员也不再算点名（P1b MR5）：权限跟成员走，它这一家只是偏好')
        self.assertEqual(M.bound_agent_req(tk, dict(m, agent_req='agy')), 'agy')
        self.long_project_prompt()
        out = self.b.dispatch_one(self.e.ev('派'), self.t.directive_of({'title': '偏好活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'member': '目标'}))
        made = [x for x in self.t.all_tasks() if x['title'] == '偏好活']
        self.assertEqual(len(made), 1, out)
        t = made[0]
        self.assertEqual((t.get('member'), t.get('agent') or '', t.get('agent_first')), ('目标', '', 'agy'), '任务建在成员名下、换到内置那家，记下它偏好的是哪家')
        self.assertIn('超过 agy 的', t.get('agent_why') or '')
        for w in ('Antigravity 接不了', '超过 agy 的', '改用 Claude Code'): self.assertIn(w, out, w)
        self.assertNotIn('派活没成', out)
        self.assertEqual([x['kind'] for x in self.e.decisions()][-1], '换智能体接手', '/why 看得到为什么换家')
        r = tk.members.fire(tk, tk.members.get(tk, '目标'), '触发活', '做', {'channel': 'feishu', 'chat_type': 'p2p'}, schedule='proj#S9')
        self.assertTrue(isinstance(r, dict) and r.get('id'), '触发器也建了任务，不是 FireRefusal')
        self.assertEqual(((r.get('agent') or ''), r.get('agent_first'), '超过 agy 的' in (r.get('agent_why') or '')), ('', 'agy', True))
        self.assertEqual(len([x for x in self.t.all_tasks() if x.get('schedule') == 'proj#S9']), 1)
        out = self.b.dispatch_one(self.e.ev('派'), self.t.directive_of({'title': '点名的活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'member': '目标', 'agent': 'agy'}))
        self.assertIn('派活没成', str(out)); self.assertIn('点名要 Antigravity', str(out), '派活块自己点名了：还是拒绝')
        self.assertEqual([x for x in self.t.all_tasks() if x['title'] == '点名的活'], [])

    def test_member_with_approved_permissions_follows_the_member_when_dispatched(self):
        """带已批项目外权限的成员（P1b MR5）：它偏好的那家装不下时，派活和触发器跟别的成员一样换别家做，已批的读范围原样带着走，
        不用重新批；只有派活块自己点名的才拒绝。"""
        self.ready_agy(); tk = self.t._me()
        shared = self.e.work / 'shared'; shared.mkdir(exist_ok=True)
        octx = dict(self.ctx(), creator={'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}})
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '有权', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测', 'read': str(shared), 'tools': 'Read Bash'}, octx); self.assertTrue(ok, msg)
        pend = [x for x in tk.members.load(tk)['approvals'] if x.get('member') == '有权' and x.get('status') == 'pending']; tk.members.approve(tk, pend[-1]['id'], True)
        want = tk.members.effective(tk, tk.members.get(tk, '有权'))['read']
        self.long_project_prompt()
        out = self.b.dispatch_one(self.e.ev('派'), self.t.directive_of({'title': '带权的活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'member': '有权'}))
        made = [x for x in self.t.all_tasks() if x['title'] == '带权的活']
        self.assertEqual(len(made), 1, out)
        sc = json.loads(Path(made[0]['scope']).read_text())
        self.assertEqual(sc['read'], want, '已批的项目外读逐项相同，不用重新批')
        self.assertNotIn('派活没成', out); self.assertNotIn('已批的项目外权限', out)
        r = tk.members.fire(tk, tk.members.get(tk, '有权'), '带权的触发', '做', {'channel': 'feishu', 'chat_type': 'p2p'})
        self.assertTrue(isinstance(r, dict) and r.get('id'), '触发器也建了任务')
        self.assertEqual(json.loads(Path(r['scope']).read_text())['read'], want)
        out = self.b.dispatch_one(self.e.ev('派'), self.t.directive_of({'title': '点名的活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'member': '有权', 'agent': 'agy'}))
        self.assertIn('派活没成', str(out)); self.assertEqual([x for x in self.t.all_tasks() if x['title'] == '点名的活'], [], '派活块自己点名了：还是拒绝')
        self.assertEqual(tk.members.pending_ids(tk), [], '没有为同一份读重新审批')

    def test_legacy_schedule_whose_rules_do_not_fit_is_not_started(self):
        """老定时任务（没挂在成员身上，归项目主负责人）走 scheduler.fire：定时记录上定的智能体装不下规则文件时不建任务，记“触发器没开工”决策，
        回 FireRefusal 带原因，_run 按它提醒主人（跟挂了成员的定时任务同一条告知路径）。没写智能体的老记录照旧：建任务，内置那家跑。"""
        self.ready_agy(); tk = self.t._me(); sched = self.t._mod('scheduler')
        sc = {'id': 77, 'ref': 'proj#S7', 'name': '老定时', 'title': '看数据', 'brief': '看数据', 'when': '每天', 'to': '', 'repo': str(self.e.repo), 'role': '开发', 'verify': 'true',
              'spec': {'min': 0, 'max': 0, 'kind': 'fixed'}, 'creator': {'origin': {'channel': 'feishu'}}, 'project': 'proj', 'agent': 'agy'}
        for i in (77, 78):   # 建定时任务时服务必写的范围文件
            sp = self.e.inst / 'state' / 'schedules' / str(i) / 'scope.json'; sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps({'schedule': sc['ref'], 'read': [str(self.e.repo)], 'tools': ['Read']}), encoding='utf-8')
        self.pad_shared_under_limit('', tk.members.profile(tk, self.lead()))
        r = sched.fire(tk, sc)
        self.assertEqual(type(r).__name__, 'FireRefusal', r); self.assertIn('超过 agy 的', r.why); self.assertIn('精简', r.why)
        self.assertEqual([x for x in self.t.all_tasks() if x.get('schedule') == 'proj#S7'], [], '不建任务')
        d = [x for x in self.e.decisions() if x['kind'] == '触发器没开工']
        self.assertEqual((d[-1]['member'], '超过 agy 的' in d[-1]['why']), (self.lead(), True), d[-1:])
        real = sched._load1; sched._load1 = lambda i: {'status': 'active'}; self.addCleanup(setattr, sched, '_load1', real)
        alerts = []
        self.assertIs(sched._run(tk, sc, 0.0, alerts), False)
        self.assertTrue(alerts and '不能开工' in alerts[0] and '超过 agy 的' in alerts[0], alerts)   # 定时任务原有的告知方式：到点了提醒主人，带真实原因
        t = sched.fire(tk, dict(sc, ref='proj#S8', id=78, agent=None))
        self.assertTrue(t.get('id'), '没写智能体的老记录照旧建任务'); self.assertEqual(t.get('agent') or '', '', '内置那家跑')

    def test_lead_attached_after_create_that_outgrows_the_rules_is_not_switched(self):
        """建完任务才挂上版本负责人的那一种：建任务之前（还没有成员档案）装得下，挂上负责人以后档案把它顶过上限。任务已经建了：
        定下来的智能体不换别家，任务照旧带着它，回执带“精简好以后再派”，记一笔决策。"""
        self.ready_agy(); tk = self.t._me(); repo = str(self.e.repo)
        will_be = {'name': '版本A负责人', 'template': '执行', 'role': '开发', 'agent': 'agy', 'repo': repo, 'project': 'proj', 'line': '版本A', 'parent': self.lead(), 'status': 'active',
                   'intro': '方案的负责人', 'goal': '把这个版本做完、验过、合并', 'persona': '', 'title': '版本负责人', 'perms': None}
        self.pad_shared_under_limit('', tk.members.profile(tk, will_be))   # 不带档案装得下、带上负责人量级的档案就超
        real = self.t.create; self.t.create = lambda **f: real(**dict(f, lead=True)); self.addCleanup(setattr, self.t, 'create', real)   # 方案里负责人的任务：建完才挂负责人
        out = self.b.dispatch_one(self.e.ev('派'), self.t.directive_of({'title': '小活', 'repo': repo, 'text': '做一下', 'verify': 'true', 'agent': 'agy', 'thing': '版本A'}))
        t = [x for x in self.t.all_tasks() if x['title'] == '小活'][-1]
        self.assertTrue(t.get('lead') and t.get('member'), out)
        self.assertEqual(((t.get('agent') or ''), t.get('agent_auto')), ('agy', False), '任务照旧带着点名的智能体，没换别家')
        for w in ('Antigravity 接不了', '没换别家', '精简好以后再派'): self.assertIn(w, out, w)
        self.assertNotIn('改用', out)
        self.assertIn('超过 agy 的', tk.load(t['id']).get('agent_why') or '', '原因记在任务上')

    def test_dispatch_project_prompt_is_part_of_the_check(self):
        """项目的常驻提示词也太长时同样：开工前那道核对（agents.pick）就拦下了。点名的智能体接不了：不建任务、不换别家，回执说清原因和精简办法
        （以前建成任务留给 Claude，回执带一句说明）。智能体来自成员档案（派活块里没写）的也是同一条路。"""
        self.ready_agy()
        self.long_project_prompt()
        d = self.t.directive_of({'title': '小活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'agent': 'agy'})
        out = self.b.dispatch_one(self.e.ev('派'), d)
        self.assertEqual([x for x in self.t.all_tasks() if x['title'] == '小活'], [], '不建任务')
        for w in ('派活没成', 'Antigravity', '常驻提示词', '精简'): self.assertIn(w, str(out), w)
        self.assertNotIn('改用', str(out))

    def test_trigger_falls_back_when_the_preferred_agent_cannot_hold_the_rules(self):
        """定时、外部事件、直达对话都经 members.fire 建任务：成员档案里写的智能体装不下规则文件时，任务照建、换到别家（第四轮复审：
        档案里写的只是偏好），任务上记下偏好和原因、记一笔决策；直达对话的回执写明换了谁、为什么。带已批权限范围的才拒（另两条测试）。"""
        self.ready_agy(); tk = self.t._me()
        ok, msg = self.t.members.command(tk, 'member', {'do': 'add', 'name': '定时员', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测'}, self.ctx()); self.assertTrue(ok, msg)
        self.long_project_prompt()
        m = self.t.members.get(tk, '定时员')
        ev = self.e.ev('定时员：做一下'); ev['owner'] = True
        st, task, msg = self.t.members.deliver(tk, '定时员', '做一下', ev, kind='指令')
        self.assertEqual(st, 'fired', msg); self.assertIn('Antigravity 接不了', msg); self.assertIn('改用 Claude Code', msg)
        r = self.t.members.fire(tk, m, '定时活', '做', {'channel': 'feishu', 'chat_type': 'p2p'}, schedule='proj#S2')
        self.assertTrue(isinstance(r, dict) and r.get('id'), '建了任务，不是 FireRefusal')
        self.assertEqual(((r.get('agent') or ''), r.get('agent_first')), ('', 'agy')); self.assertIn('超过 agy 的', r.get('agent_why') or ''); self.assertIn('常驻提示词', r['agent_why'])
        self.assertEqual(tk.rules_fit(r.get('agent') or '', r), '', '换过去的那家装得下')
        self.assertEqual([d['kind'] for d in self.e.decisions()][-1], '换智能体接手', '/why 看得到为什么换家')

    def test_schedule_with_an_approved_scope_is_refused_and_webhook_falls_back(self):
        """定时任务带着主人批过的工具范围：成员偏好的那家装不下规则文件就不开工，提醒主人时带真实原因（规则文件太大），
        不再一律说成“没有主负责人”，也不再带“权限按哪家批”的说法（P1b MR5：带范围不再是拒的理由，拒是因为规则装不下）。外部事件没有范围：换了别家照常开工，不用提醒。"""
        self.ready_agy(); tk = self.t._me()
        ok, msg = self.t.members.command(tk, 'member', {'do': 'add', 'name': '定时员', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测'}, self.ctx()); self.assertTrue(ok, msg)
        self.long_project_prompt()
        sch = self.t._mod('scheduler')
        ev = self.e.ev('建个定时任务'); creator = {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'chat_id': ev['chat_id'], 'chat_type': 'p2p', 'key': self.b.session_key(ev)}}
        made = []; ok, msg = sch.create(tk, {'仓库': str(self.e.repo), '时间表': '每 30 分钟', '名字': '看日志', '标题': '看一遍日志', '任务书': '读日志', '范围-工具': 'Read Grep'}, creator, made)
        self.assertTrue(ok, msg)
        sc = made[-1]; sc['member'] = '定时员'; sch.save(sc); sc['next'] = time.time() - 1; sch.save(sc)
        alerts = sch.tick(tk, now=time.time() + 5)
        self.assertEqual(len(alerts), 1, alerts)
        self.assertIn('定时任务 proj#S1 到点了，但不能开工：', alerts[0]); self.assertNotIn('已批的项目外权限', alerts[0]); self.assertIn('超过 agy 的', alerts[0]); self.assertNotIn('主负责人', alerts[0])
        self.assertEqual([x for x in self.t.all_tasks() if x.get('schedule') == 'proj#S1'], [], '没建任务')
        self.b.WATCH_NOLEAD.clear()
        self.b.watch_fire({'member': '定时员', 'ref': 'proj#W1', 'id': 424242, 'origin': {'channel': 'feishu', 'chat_type': 'p2p'}}, 'gh', {'delivery': 'd-1'}, b'{"text": "hi"}')
        started = [x for x in self.t.all_tasks() if x.get('member') == '定时员' and not x.get('schedule')]
        self.assertEqual(len(started), 1, '外部事件没有范围：偏好的那家装不下，换了别家照常开工')
        self.assertEqual((started[0].get('agent') or '', started[0].get('agent_first')), ('', 'agy'))
        self.assertEqual([s for k, a, s in self.e.sent if '盯着的工作 proj#W1' in str(s)], [], '开工了就不用提醒主人')

    def test_schedule_alert_addresses_the_owner_as_you(self):
        """项目没有主负责人时定时到点的告警发给主人：对主人说“你”，不说主人的名字，给主人能发的命令。"""
        e = A.Inst(self, lead=False); t = e.t; tk = t._me(); sch = e.b.sch
        ok, msg = t.members.command(tk, 'member', {'do': 'add', 'name': '定时员', 'repo': str(e.repo), 'intro': '测', 'objective': '测'}, self.ctx()); self.assertTrue(ok, msg)
        ev = e.ev('建个定时任务'); creator = {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'chat_id': ev['chat_id'], 'chat_type': 'p2p', 'key': e.b.session_key(ev)}}
        made = []; ok, msg = sch.create(tk, {'仓库': str(e.repo), '时间表': '每 30 分钟', '名字': '看日志', '标题': '看一遍日志', '任务书': '读日志', '范围-工具': 'Read Grep'}, creator, made)
        self.assertTrue(ok, msg)
        sc = made[-1]; sc['member'] = '定时员'; sch.save(sc); sc['next'] = time.time() - 1; sch.save(sc)
        alerts = sch.tick(tk, now=time.time() + 5)
        self.assertEqual(len(alerts), 1, alerts)
        self.assertIn('你先指定负责人', alerts[0]); self.assertIn('/projects init', alerts[0]); self.assertNotIn('小王', alerts[0]); self.assertNotIn('tasks.py project', alerts[0])
        m = t.members.get(tk, '定时员')
        own = dict(e.ev('定时员：做一下'), owner=True); mate = e.ev('定时员：做一下', sender=A.MATE); mate['owner'] = False
        self.assertIn('你先指定负责人', t.members.deliver(tk, '定时员', '做一下', own)[2])
        self.assertIn('先让小王指定负责人', t.members.deliver(tk, '定时员', '做一下', mate)[2])   # 同事那儿：点名让主人来定
        self.assertIn('先让小王指定负责人', t.members.fire(tk, m, 't', 'b').why)              # 说给智能体听的：点名让主人来定

    def test_startup_check_reports_members_too(self):
        """启动体检不只看主控：在岗成员用的那家规则文件装不下、或者现在不能用，也说一行（存活变异：启动体检跳过全部成员）。"""
        self.ready_agy(); tk = self.t._me()
        ok, msg = self.t.members.command(tk, 'member', {'do': 'add', 'name': '定时员', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测'}, self.ctx()); self.assertTrue(ok, msg)
        ok, msg = self.t.members.command(tk, 'member', {'do': 'add', 'name': '收件的', 'repo': str(self.e.repo), 'agent': 'devin', 'model': 'swe-2-1-max', 'intro': '测', 'objective': '测'}, self.ctx())
        if ok: _devin_not_logged_in(self)
        self.long_project_prompt()
        said = []; self.b.owner_say = lambda text: said.append(text) or True
        self.b.startup_check()
        self.assertEqual(len(said), 1, said)
        for w in ('成员 定时员 用的是 Antigravity，它的任务开不了工', '超过 agy 的'): self.assertIn(w, said[0], w)
        if ok: self.assertIn('成员 收件的 用的是 Devin，可它现在不能用：Devin 装了但没登录', said[0])
        self.assertNotIn('小王', re.sub(r'[“"「]([^”"」\n]*)[”"」][：:]?\s*(\d[\d,]*)\s*字节', '', said[0]))   # 各节字节数里引号包着的节名是守则原文，不算称呼主人

    def test_each_entry_checks_the_same_input_it_starts_with(self):
        """每个登记入口核对时读的那份“开工输入”（task_rules_input 的结果：项目、角色、成员档案），就是它开工时读的那份，逐项相等：
        建成员、同一条命令改智能体和设定、主人给成员定模型、派活点名 agy（临时成员）、给任务换智能体、触发器建任务。
        复审抓到的缺口就是这类：建成员时新档案按空算、改设定时用旧档案核对，回执说好了，第一轮开工才超限。"""
        self.ready_agy(); tk = self.t._me(); ctx = self.ctx()
        log, phase = [], [""]
        real = self.t.task_rules_input
        def rec(t): out = real(t); log.append((phase[0], out)); return out
        self.t.task_rules_input = rec   # rules_fit（核对）和 rules_for_task（开工）都是运行时按这个名字取：两边读到的都记下来
        def checked(): return [x for ph, x in log if ph == "check"][-1]
        def start(task):
            phase[0] = "start"; self.t.rules_for_task(task); phase[0] = ""
            return log[-1][1]
        def member(req):
            phase[0] = "check"; r = tk.members.command(tk, 'member', req, ctx); phase[0] = ""
            self.assertTrue(r[0], r[1]); return checked()
        def fires(name):
            phase[0] = "check"; t = tk.members.fire(tk, tk.members.get(tk, name), '做', '做', {'channel': 'feishu', 'chat_type': 'p2p'}); phase[0] = ""
            self.assertTrue(t, getattr(t, 'why', t)); return checked(), t
        cases = {
            'member add': ('甲', member({'do': 'add', 'name': '甲', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测', 'persona': '甲的设定'})),
            'member set 同一条命令改智能体和设定': (self.lead(), member({'do': 'set', 'name': self.lead(), 'agent': 'agy', 'persona': '新设定', 'intro': '新介绍'})),
        }
        phase[0] = "check"; ok, msg = tk.members.set_model_owner(tk, '甲', 'agy', 'gemini-4-neon-medium'); phase[0] = ""
        self.assertTrue(ok, msg); cases['主人给成员定模型（/model 成员名）'] = ('甲', checked())
        for what, (name, at_entry) in cases.items():
            with self.subTest(entry=what):
                at_fire, task = fires(name)
                self.assertNotIn('agent_auto', task, f'{what}：成员档案带出来的不算为这件任务点的（#163：没有已批权限的成员任务照交接链走）')
                self.assertEqual((at_entry, at_fire), (at_fire, start(task)), f'{what}：核对时读的那份和开工时读的不是同一份')
                self.assertEqual(Path(self.t.rules_for_task(task)).read_text(encoding='utf-8'), self.t.task_text(*at_entry))
        with self.subTest(entry='派活点名 agy（临时成员）'):
            phase[0] = "check"; out = self.b.dispatch_one(self.e.ev('派'), self.t.directive_of({'title': '小活', 'repo': str(self.e.repo), 'text': '做一下', 'verify': 'true', 'agent': 'agy'})); phase[0] = ""
            task = [x for x in self.t.all_tasks() if x['title'] == '小活'][-1]
            self.assertEqual(task.get('agent'), 'agy', out); self.assertEqual(checked(), start(task))
        with self.subTest(entry='给任务换智能体（/model 短名#N agy）'):
            x = self.t.load(self.e.task(status='failed', verify='true', session_started=True)['id'])
            phase[0] = "check"; self.assertEqual(self.t.retier(x['id'], '主人', '测试', agent='agy'), ''); phase[0] = ""
            self.assertIs(self.t.load(x['id']).get('agent_auto'), False, '换过智能体的任务写着来源：有人点的')
            self.assertEqual(checked(), start(self.t.load(x['id'])))

    def test_member_add_and_set_check_the_profile_they_will_have(self):
        """建成员、同一条命令改智能体和设定：核对用的是改完以后的那份档案。装不下就整条拒绝、什么都不留（复审第二轮：
        以前新成员的档案按空算、改设定时用旧档案核对，回执说好了，第一轮开工才超限）。"""
        self.ready_agy(); tk = self.t._me(); ctx = self.ctx(); f = Path(self.t.RULES); base = f.read_text(encoding='utf-8')
        cand = {'name': '新人', 'template': '执行', 'role': '开发', 'agent': 'agy', 'repo': str(self.e.repo), 'project': 'proj', 'line': '', 'parent': self.lead(),
                'intro': '测', 'goal': '测', 'persona': '己' * 500, 'title': ''}
        self.pad_shared_under_limit('', tk.members.profile(tk, cand))   # 不带这份新档案刚好装得下、带上就超：核对要是漏了新档案就会放行
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '新人', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测', 'persona': '己' * 500}, ctx)
        self.assertFalse(ok, msg); self.assertIn('先不建：Antigravity 装不下 新人 建成以后的规则文件', msg); self.assertIn('超过 agy 的', msg); self.assertIn('没建成', msg)
        self.assertIsNone(tk.members.get(tk, '新人'), '装不下就什么都不留')
        f.write_text(base, encoding='utf-8')
        lead = tk.members.get(tk, self.lead())
        self.pad_shared_under_limit(tk.members.profile(tk, lead), tk.members.profile(tk, dict(lead, persona='新' * 500)))   # 旧档案装得下、新档案就超：核对要是拿了旧档案就会放行
        ok, msg = tk.members.command(tk, 'member', {'do': 'set', 'name': self.lead(), 'agent': 'agy', 'persona': '新' * 500}, ctx)
        self.assertFalse(ok, msg); self.assertIn('先不换', msg); self.assertIn('超过 agy 的', msg)
        saved = tk.members.get(tk, self.lead())
        self.assertEqual((saved.get('agent'), saved.get('persona')), (lead.get('agent'), lead.get('persona')), '整条拒绝：智能体和设定都没改')
        self.assertEqual(tk.rules_fit('agy', tk.members.rules_input(tk, saved)), '', '存盘的那份（没改）装得下')
        self.assertIn('超过 agy 的', tk.rules_fit('agy', tk.members.rules_input(tk, dict(saved, agent='agy', persona='新' * 500))), '改完后的那份装不下')

    def test_member_entries_refuse_when_the_size_cannot_be_computed(self):
        """算不出改完后的规则文件有多大（渲染成员档案出错）：建成员、改成员、给成员定模型同样拒绝并说清，不按“装得下”放过去——
        回了“建好了 / 改好了 / 定下了”的，下一轮就得真能开工。"""
        self.ready_agy(); tk = self.t._me(); ctx = self.ctx(); real = tk.members.profile
        tk.members.profile = lambda tk_, m: real(tk_, m) if not (isinstance(m, dict) and m.get('persona') == '坏') else 1 / 0; self.addCleanup(setattr, tk.members, 'profile', real)
        ok, msg = tk.members.command(tk, 'member', {'do': 'add', 'name': '新人', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': '测', 'objective': '测', 'persona': '坏'}, ctx)
        self.assertFalse(ok, msg)
        for w in ('先不建', '算不出 新人 建成以后的规则文件有多大', 'ZeroDivisionError', '核对不了 Antigravity', '没建成，什么都没留'): self.assertIn(w, msg, w)
        self.assertIsNone(tk.members.get(tk, '新人'), '没建成')
        lead = self.lead(); before = tk.members.get(tk, lead)
        ok, msg = tk.members.command(tk, 'member', {'do': 'set', 'name': lead, 'agent': 'agy', 'persona': '坏'}, ctx)
        self.assertFalse(ok, msg)
        for w in ('先不换', f'算不出 {lead} 改完以后的规则文件有多大', 'ZeroDivisionError', f'{lead} 照旧，没动'): self.assertIn(w, msg, w)
        self.assertEqual(tk.members.get(tk, lead), before, '整条拒绝：什么都没改')
        ok, msg = tk.members.command(tk, 'member', {'do': 'set', 'name': lead, 'persona': '坏'}, ctx); self.assertTrue(ok, msg)   # 内置的那家没有上限，不核对，照常改
        ok, msg = tk.members.set_model_owner(tk, lead, 'agy', 'gemini-4-neon-medium')
        self.assertFalse(ok, msg)
        for w in ('先不换', '算不出', 'ZeroDivisionError', '照旧'): self.assertIn(w, msg, w)
        self.assertEqual(tk.members.get(tk, lead).get('agent'), before.get('agent'), '智能体没换')
