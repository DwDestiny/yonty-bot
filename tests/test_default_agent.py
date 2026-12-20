"""缺省智能体解析、能力登记和“写死 Claude”棘轮。

Input:  test_agent_choice.ChoiceBase 的临时实例；假 claude/agy/devin 在受控 PATH 里，清单缓存直接写好
Output: unittest 结果
Pos:    tests/ 下的行为测试；覆盖 default_for 的解析顺序、能力门槛、项目范围、降级和只读命令，以及 /agents use 的拒绝路径
"""
import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_agent_choice as AC  # noqa: E402
from bases import repo_files  # noqa: E402

CAPS = {'oneshot', 'structured_output', 'resume', 'compact', 'budget', 'cloud_control', 'terminal_handoff', 'quota', 'no_tools'}


class DefaultAgentCase(AC.ChoiceBase):
    def setUp(self):
        super().setUp()
        # 这个夹具的 PATH 只允许指向临时实例里的假 claude；绝不能吃进本机真的 claude。
        got = shutil.which('claude') or ''
        self.assertTrue(got.startswith(str(self.e.bin)), f'测试 PATH 混进了真的 claude：{got}')

    def set_tasks(self, **kv):
        p = self.e.inst / 'config.json'
        cfg = json.loads(p.read_text(encoding='utf-8'))
        cfg['tasks'].update(kv)
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.t.T.update(kv)

    def direct(self, purpose='task_run', repo=None):
        return self.t.agents.default_for(self.t._me(), purpose, repo)

    def hide_claude(self):
        os.rename(self.e.bin / 'claude', self.e.bin / 'claude-away')
        self.assertIsNone(shutil.which('claude'), '假 claude 拿走后，PATH 里不应再出现任何 claude')

    def owner_default(self):
        try: return json.loads(self.catpath().read_text(encoding='utf-8')).get('default_agent')
        except (OSError, ValueError): return None

    def cmd(self, text, sender=None):
        ev = self.e.ev(text) if sender is None else self.e.ev(text, sender=sender)
        return self.e.b.service_command(ev)


class CapabilityRegistrationTest(DefaultAgentCase):
    def test_list_caps_match_adapter_declarations(self):
        rows = self.avail()
        want = {
            'claude': dict.fromkeys(CAPS, True),
            # agy 走 stream-json：官方参数 --json-schema 让最终结果带 structured_output（2026-12-17 本机实测 agy 1.5.32）；ACP 传输没有这个参数，见下一条
            'agy': {'oneshot': True, 'structured_output': True, 'resume': True, 'compact': False, 'budget': False, 'cloud_control': False, 'terminal_handoff': False, 'quota': False, 'no_tools': True},
            'devin': {'oneshot': True, 'structured_output': False, 'resume': True, 'compact': False, 'budget': False, 'cloud_control': True, 'terminal_handoff': False, 'quota': False, 'no_tools': True},
            'pi': {'oneshot': True, 'structured_output': False, 'resume': True, 'compact': False, 'budget': False, 'cloud_control': False, 'terminal_handoff': False, 'quota': False, 'no_tools': False},
            'zcode': {'oneshot': True, 'structured_output': False, 'resume': True, 'compact': False, 'budget': False, 'cloud_control': False, 'terminal_handoff': False, 'quota': False, 'no_tools': False},
        }
        for name, caps in want.items():
            self.assertEqual(rows[name]['caps'], caps, name)

    def test_agy_on_acp_transport_lists_no_structured_output(self):
        """agy 按传输分两张能力表：没写传输和写了 stream-json 的有 structured_output，写了 acp 的没有（agy acp 子命令不认 --json-schema）。"""
        Agy = self.t.agents.Agy
        caps_of = self.t.agents.caps_of
        self.assertTrue(caps_of(Agy)['structured_output']); self.assertTrue(caps_of(Agy, {'transport': 'stream-json'})['structured_output'])
        acp = caps_of(Agy, {'transport': 'acp'})
        self.assertEqual({k for k in CAPS if acp[k] != caps_of(Agy)[k]}, {'structured_output'}, '两种传输只差这一项')
        self.set_agents({'agy': {'bin': str(self.dir / 'agy'), 'model': 'gemini-4-neon-high', 'transport': 'acp'}})
        caps = self.avail()['agy']['caps']
        self.assertEqual((caps['structured_output'], caps['no_tools']), (False, True), caps)


class ResolutionOrderTest(DefaultAgentCase):
    def test_config_owner_order_and_degraded_fallback(self):
        d = self.direct()
        self.assertEqual((d['ok'], d['agent'], d['source'], d['degraded'], d['skipped']), (True, 'claude', 'order', False, []))

        self.set_tasks(default_agent='zcode')   # zcode 没配：配置的这家不满足，继续按顺序找并标 degraded
        d = self.direct()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('claude', 'order', True))
        self.assertTrue(d['why'], d)
        self.assertEqual(d['skipped'][0]['name'], 'zcode')
        self.assertEqual(d['skipped'][0]['status'], 'not_configured')

        self.set_tasks(default_agent='')
        ok, msg = self.t.agents.set_owner_default(self.t._me(), 'devin')
        self.assertTrue(ok, msg)
        d = self.direct()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('devin', 'owner', False))

        self.set_tasks(default_agent='agy')
        d = self.direct()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('agy', 'config', False))

        self.set_tasks(default_agent='zcode')
        d = self.direct()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('devin', 'owner', True))
        self.assertTrue(d['why'], d)
        self.assertEqual(d['skipped'][0]['name'], 'zcode')
        self.assertEqual(d['skipped'][0]['status'], 'not_configured')

        self.set_tasks(default_agent='')
        self.set_agents({'devin': False})   # 主人定完后这家被关掉：继续按顺序找，并标 degraded
        d = self.direct()
        self.assertEqual((d['agent'], d['source'], d['degraded']), ('claude', 'order', True))
        self.assertTrue(d['why'], d)
        self.assertEqual((d['skipped'][0]['name'], d['skipped'][0]['status']), ('devin', 'disabled'))

    def test_agents_order_completion_and_bad_names(self):
        self.assertEqual(self.t.agents.agents_order(self.t._me()), ['claude', 'agy', 'devin', 'pi', 'zcode'])
        self.set_tasks(agents_order=['devin', 'bad-name', 'pi'])
        self.assertEqual(self.t.agents.agents_order(self.t._me()), ['devin', 'pi', 'claude', 'agy', 'zcode'])
        warnings = '\n'.join(self.t.agents.config_warnings(self.t._me()))
        self.assertIn('tasks.agents_order', warnings); self.assertIn('bad-name', warnings)
        self.set_tasks(agents_order='devin')
        warnings = '\n'.join(self.t.agents.config_warnings(self.t._me()))
        self.assertIn('tasks.agents_order', warnings)
        self.set_tasks(agents_order=[], default_agent='bad-agent')
        warnings = '\n'.join(self.t.agents.config_warnings(self.t._me()))
        self.assertIn('tasks.default_agent', warnings); self.assertIn('bad-agent', warnings)

    def test_default_line_explains_source_commands_and_degradation_in_both_languages(self):
        line = self.t.agents.default_line(self.t._me())
        self.assertIn('按顺序自动选的第一家可用', line)
        self.assertIn('/agents use 名字', line); self.assertIn('/agents use auto', line); self.assertIn('tasks.agents_order', line)
        en = self.t.agents.default_line(self.t._me(), lang='en')
        self.assertIn('chosen automatically in order', en); self.assertIn('Pin this one: /agents use claude', en); self.assertIn('/agents use name', en); self.assertIn('restore automatic choice', en)

        ok, msg = self.t.agents.set_owner_default(self.t._me(), 'devin')
        self.assertTrue(ok, msg)
        line = self.t.agents.default_line(self.t._me())
        self.assertIn('来源：主人用 /agents use 固定', line)
        self.assertIn('恢复自动：/agents use auto', line)

        self.set_tasks(default_agent='zcode')
        line = self.t.agents.default_line(self.t._me())
        self.assertIn('config.json 里定的是 ZCode（zcode）', line)
        self.assertIn('因为 ZCode（zcode） 不能用（', line)
        self.assertNotIn('不能用（）', line)
        self.assertIn('这次用 Devin（devin）', line)
        self.assertIn('改 config.json 的 tasks.default_agent', line); self.assertIn('删掉这一项', line)
        self.assertNotIn('Pin this one:', line); self.assertNotIn('固定这家：', line)
        en = self.t.agents.default_line(self.t._me(), lang='en')
        self.assertIn('config.json sets ZCode (zcode)', en); self.assertIn('this time Devin (devin) is used', en)
        self.assertIn('editing tasks.default_agent in config.json', en); self.assertIn('remove that entry', en)
        self.set_tasks(default_agent='agy')
        self.assertIn('来源：config.json 的 tasks.default_agent 固定', self.t.agents.default_line(self.t._me()))


    def test_preferred_bad_messages_do_not_repeat_suffix_in_zh_or_en(self):
        """主人定的/配置定的不能拼成“主人定的定的”“owner-chosen-chosen”；中英文都查，default_line 照旧显示来源。"""
        self.set_tasks(default_agent='zcode')
        d = self.direct()
        self.assertIn('配置定的 zcode 不能用', d['why'])
        self.assertNotIn('定的定的', d['why'])
        self.set_tasks(default_agent='')
        ok, msg = self.t.agents.set_owner_default(self.t._me(), 'devin')
        self.assertTrue(ok, msg)
        self.set_agents({'devin': False})
        d = self.direct()
        self.assertIn('主人定的 devin 不能用', d['why'])
        self.assertNotIn('定的定的', d['why'])
        tr = self.t.agents.tr
        en_cfg = tr('agents.default_preferred_bad_config', lang='en', source=tr('agents.source_config', lang='en'), name='zcode', why='not configured')
        en_owner = tr('agents.default_preferred_bad_owner', lang='en', source=tr('agents.source_owner', lang='en'), name='devin', why='disabled')
        self.assertIn('the config-chosen zcode cannot be used', en_cfg)
        self.assertIn('the owner-chosen devin cannot be used', en_owner)
        self.assertNotIn('chosen-chosen', en_cfg + en_owner)
        en_line = self.t.agents.default_line(self.t._me(), lang='en')
        self.assertIn('Default agent:', en_line); self.assertNotIn('chosen-chosen', en_line)
        zh_line = self.t.agents.default_line(self.t._me())
        self.assertIn('缺省智能体：', zh_line); self.assertNotIn('定的定的', zh_line)


class PurposeCapabilityTest(DefaultAgentCase):
    def test_every_purpose_skips_a_candidate_missing_the_needed_capability(self):
        self.hide_claude()
        agy, devin = self.t.agents.Agy, self.t.agents.Devin
        original_agy, original_devin = dict(agy.caps), dict(devin.caps)

        def set_caps(agy_false, devin_true):
            agy.caps = dict(original_agy, **{agy_false: False})
            devin.caps = dict(original_devin, **{devin_true: True})

        cases = [
            ('member_chat', ('resume',)), ('accept', ('structured_output', 'no_tools')), ('ambient', ('structured_output', 'no_tools')),
            ('compact', ('compact',)), ('retro', ('oneshot', 'no_tools')), ('decide', ('no_tools',)),
            ('cloud_launch', ('cloud_control',)), ('terminal_handoff', ('terminal_handoff',)),
        ]
        try:
            for purpose, needs in cases:
                cap = needs[0]
                with self.subTest(purpose=purpose):
                    set_caps(cap, cap)
                    agy.caps = dict(agy.caps, **{x: False for x in needs})
                    devin.caps = dict(devin.caps, **{x: True for x in needs})
                    d = self.direct(purpose)
                    self.assertTrue(d['ok'], d)
                    self.assertEqual(d['agent'], 'devin')
                    row = next(x for x in d['skipped'] if x['name'] == 'agy')
                    self.assertEqual(row['status'], 'no_capability', d)
            for purpose in ('ctrl_chat', 'task_run'):
                agy.caps, devin.caps = dict(original_agy), dict(original_devin)
                d = self.direct(purpose)
                self.assertEqual((d['ok'], d['agent']), (True, 'agy'), purpose)
                self.assertNotIn('no_capability', [x['status'] for x in d['skipped']], purpose)
        finally:
            agy.caps, devin.caps = original_agy, original_devin

    def test_unknown_purpose_is_an_error(self):
        d = self.direct('made-up-purpose')
        self.assertEqual((d['ok'], d['purpose'], d['skipped']), (False, 'made-up-purpose', []))
        self.assertIn('made-up-purpose', d['error'])


class RepoAndFailureTest(DefaultAgentCase):
    def test_repos_list_is_not_part_of_the_judgment(self):
        """权限跟成员走，智能体不按仓库划：agy 的 repos 是空名单，带项目查缺省时照样选它，skipped 里没有它。"""
        self.set_agents({'agy': {'bin': str(self.dir / 'agy'), 'model': 'gemini-4-neon-high', 'repos': []},
                         'devin': {'bin': str(self.dir / 'devin'), 'model': 'swe-2-1-max', 'repos': [str(self.e.repo)]}})
        self.set_tasks(agents_order=['agy', 'devin', 'claude', 'pi', 'zcode'])
        d = self.direct('task_run', 'proj')
        self.assertEqual((d['ok'], d['agent']), (True, 'agy'), d)
        self.assertEqual(d['skipped'], [], d)

    def test_all_unavailable_failure_lists_every_candidate(self):
        self.hide_claude()
        self.set_agents({'agy': False, 'devin': False})
        d = self.direct()
        self.assertFalse(d['ok'], d)
        self.assertEqual([x['name'] for x in d['skipped']], ['claude', 'agy', 'devin', 'pi', 'zcode'])
        self.assertEqual([x['status'] for x in d['skipped']], ['not_installed', 'disabled', 'disabled', 'not_configured', 'not_configured'])
        for name in ('claude', 'agy', 'devin', 'pi', 'zcode'): self.assertIn(name, d['error'])


class OwnerUseCommandTest(DefaultAgentCase):
    def test_owner_use_success_clear_and_rejections(self):
        self.assertIsNone(self.owner_default())
        out = self.cmd('/agents use nope')
        self.assertIn('没有这个 Agent', out); self.assertIsNone(self.owner_default())
        out = self.cmd('/agents use pi')
        self.assertIn('没保存', out); self.assertIsNone(self.owner_default())

        out = self.cmd('/agents use devin')
        self.assertIn('缺省智能体定为 Devin', out); self.assertEqual(self.owner_default(), 'devin')
        shown = self.cmd('/agents')
        self.assertIn('缺省智能体：Devin（devin）（主人定的）', shown.splitlines()[0], shown)

        out = self.cmd('/agents use auto')
        self.assertIn('清掉', out); self.assertIsNone(self.owner_default())

        self.set_tasks(default_agent='agy')
        out = self.cmd('/agents use devin')
        self.assertIn('tasks.default_agent', out); self.assertIsNone(self.owner_default())
        out = self.cmd('/agents use auto')
        self.assertIn('tasks.default_agent', out, '配置写了缺省时，auto 也不能绕过去改状态')
        self.set_tasks(default_agent='')

        out = self.cmd('/agents use devin', sender='ou_not_owner')
        self.assertIn('只有主人能用', out)
        self.assertIsNone(self.owner_default(), '不是主人本人发的斜杠命令不能定缺省智能体')
        out = self.cmd('/model controller default')
        self.assertIn('主控换成', out, 'controller/default 走同一套协议词别名')

    def test_owner_use_rejects_unavailable_without_overwriting_existing_choice(self):
        out = self.cmd('/agents use devin')
        self.assertIn('缺省智能体定为 Devin', out)
        out = self.cmd('/agents use agy-away')
        self.assertIn('没有这个 Agent', out)
        self.assertEqual(self.owner_default(), 'devin')


class DefaultCommandReceiptTest(DefaultAgentCase):
    def test_default_command_shape_readonly_and_byte_identical(self):
        before_state = self.state_bytes()
        before_config = (self.e.inst / 'config.json').read_bytes()
        r1, x1 = self.run_agents('--do', 'default')
        r2, x2 = self.run_agents('--do', 'default')
        self.assertEqual((r1.returncode, r1.stderr), (0, ''), r1.stdout + r1.stderr)
        self.assertEqual(r1.stdout, r2.stdout)
        self.assertEqual(x1, x2)
        self.assertEqual(set(x1), {'ok', 'purpose', 'agent', 'model', 'effort', 'source', 'degraded', 'why', 'skipped'})
        self.assertEqual((x1['ok'], x1['purpose'], x1['agent'], x1['source'], x1['degraded'], x1['why'], x1['skipped']),
                         (True, 'task_run', 'claude', 'order', False, '', []))
        self.assertEqual(self.state_bytes(), before_state)
        self.assertEqual((self.e.inst / 'config.json').read_bytes(), before_config)
        self.assertFalse((self.dir / 'calls.jsonl').exists(), 'default 查询不能执行假智能体程序')

    def test_default_command_accepts_purpose_and_repo(self):
        r, x = self.run_agents('--do', 'default', '--purpose', 'cloud_launch', '--repo', 'proj')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((x['ok'], x['purpose']), (True, 'cloud_launch'))
        r, x = self.run_agents('--do', 'default', '--purpose', 'bad-purpose')
        self.assertEqual((r.returncode, x['ok']), (1, False))
        self.assertEqual(x['purpose'], 'bad-purpose')


# 摸底报告第 1 节把写死位置归成 19 类；这里把一类里分处几行/几个调用点的拆成可逐字匹配的 33 个位置，
# 并把第 2 节点名的决策点 haiku 固定 Claude 一并登记。当前 24 处匹配（20 处写死名字，另 4 处 agent=""：语义上回落内置那家，单列在表尾），只许减少不许增加。
HARDCODED_CLAUDE_BASELINE = 24
HARDCODED_CLAUDE_POSITIONS = (
    ('接不了回落内置那家', 'app/tasks_env.py', 'tk.update(t["id"], agent="", '),   # 下面四行是 agent=""：语义上的兜底，跟写死名字一样只许减
    ('换回内置那家写空', 'app/tasks_run.py', 'kv.update(agent="" if new_ag == "claude" else new_ag'),
    ('模型命令默认写空', 'app/tasks_run.py', 'out = {"agent": "", "model": "", "effort": ""}'),
    ('缺省链没选成就写空', 'app/agents.py', 'ch.update(ok=False, error=rmodel.get("why") or ch.get("error") or "", agent="")'),
    ('缺省主控聊天命令', 'app/bridge_turns.py', 'return tasks.claude_args(rules)'),
    ('Claude 命令本身写死程序名', 'app/tasks_mcp.py', 'cmd = ["claude", "-p"'),
    ('Claude 被当系统依赖', 'app/deps.json', '"cmd": "claude"'),
    ('云端例程用本机 Claude 发起', 'app/tasks_cloud.py', '["claude", "-p"'),
    ('旁听一轮固定 Claude 入口', 'app/bridge_ambient.py', 'out = br.run_claude('),
    ('旁听缓存检查固定 base_cmd', 'app/bridge_ambient.py', 'br.cc_run(br.base_cmd()'),
    ('复盘辅助调用固定 base_cmd', 'app/bridge_watch.py', 'r = subprocess.run(br.base_cmd() + ["--session-id"'),
    ('聊天压缩固定 base_cmd', 'app/bridge_turns.py', 'r = subprocess.run(br.base_cmd() + br.chat_tier() + ["--resume"'),
    ('成员缺省 Claude', 'app/members_add.py', '(req.get("agent") or "claude").lower()'),
    ('临时成员缺省 Claude', 'app/members_add.py', '"agent": "claude", "model": "", "effort": "", "repo": mb._rp(repo)'),
    ('定时迁移成员缺省 Claude', 'app/members_add.py', '"agent": "claude", "model": sc.get("model") or ""'),
    ('项目主负责人迁移缺省 Claude', 'app/members_add.py', '"agent": "claude", "model": "", "effort": "", "repo": repo'),
    ('定时迁移授权范围缺省 Claude', 'app/members_add.py', '"agent": "claude", "by": T(\'4.0 升级：原定时任务的范围\')'),
    ('评审不写 agent 是 Claude', 'app/review.py', '不写 --agent 是 Claude'),
    ('额度保护只认 Claude', 'app/tasks_run.py', 'ag.name == "claude" and tk.quota_paused'),
    ('换回 Claude 文案', 'app/bridge_commands.py', '智能体换回 Claude'),
    ('服务 PATH 固定带 Claude 目录', 'scripts/scaffold.py', 'tool_dir("claude")'),
    ('实例写 Claude 设置文件', 'scripts/scaffold.py', '_st = os.path.join(INST, "claude-settings.json")'),
    ('服务名固定 Claude', 'scripts/scaffold.py', 'Description=Feishu Claude bot'),
    ('终端接手只写 Claude', 'app/tasks_cli.py', 'claude --resume'),
)


class HardcodedClaudeRatchetTest(unittest.TestCase):
    def test_hardcoded_claude_positions_only_decrease(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        found = []
        for label, rel, pattern in HARDCODED_CLAUDE_POSITIONS:
            with open(os.path.join(root, rel), encoding='utf-8') as f: text = f.read()
            for _ in range(text.count(pattern)): found.append((label, rel, pattern))
        self.assertEqual(len(found), HARDCODED_CLAUDE_BASELINE,
                         '写死 Claude 当缺省/兜底的数量和登记值不一致：增加必须改走 agents.default_for；减少时把 HARDCODED_CLAUDE_BASELINE 调小一起提交')
        self.assertEqual(len({x[0] for x in found}), len(HARDCODED_CLAUDE_POSITIONS),
                         '这张登记表覆盖的具体位置现在都应该还在；少了说明可以收紧基线，别把这个断言改宽')

    def test_empty_agent_fallback_positions_are_registered(self):
        """agent="" 在任务记录上是“回落内置那家”的意思：这种写法 app/ 里每一处都要在 HARDCODED_CLAUDE_POSITIONS 里登记（只许减），
        新写一处没登记就红——文本棘轮只认写死的名字，认不出这种语义上的兜底。"""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        pat = re.compile(r"""agent\s*=\s*["']{2}|["']agent["']\s*:\s*["']{2}""")
        found = set()
        for p in repo_files('app'):
            if p.parent != Path(root) / 'app' or p.suffix != '.py': continue
            rel = p.name
            text = p.read_text(encoding='utf-8')
            for line in text.splitlines():
                if line.lstrip().startswith(('#', 'def ')): continue   # 注释和函数参数的缺省值（agent=""）不算
                for _ in pat.finditer(line): found.add('app/' + rel)
        registered = {rel for _, rel, _ in HARDCODED_CLAUDE_POSITIONS}
        self.assertEqual(sorted(found - registered), [], '这些文件里有 agent="" 的兜底写法，没在 HARDCODED_CLAUDE_POSITIONS 里登记')
        semantic = [1 for label, _, _ in HARDCODED_CLAUDE_POSITIONS if 'agent=""' in label or '空' in label]
        self.assertTrue(semantic, '语义兜底的位置要单独登记着')


if __name__ == '__main__':
    unittest.main()
