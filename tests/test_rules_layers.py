"""守则分层（5.0 S1）：主控聊天带总览加实例守则全文，成员和任务带准则加共享节加档案加常驻提示词加 skill 清单；
Agent 专有的几句只给对应的 Agent；agy 规则文件超过 24KB 拒绝开工。

Input:  test_accept_flow 的临时实例（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BANNED = ('说话风格', 'Claude', 'sonnet', 'opus', 'haiku', 'Bash', '子代理', 'advisor', '项目经理')   # 非主控会话的系统提示里不能有


def read(p): return Path(p).read_text(encoding='utf-8')


class Layers(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t
        self.job = self.e.task()

    def task_text(self, t=None): return read(self.t.rules_for_task(t or self.job))

    def decisions(self, kind):
        p = self.e.inst / 'state' / 'decisions.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if json.loads(l)['kind'] == kind] if p.exists() else []

    def test_chat_keeps_overview_and_full_rules_task_does_not(self):
        chat, task = read(self.t.rules_for()), self.task_text()
        self.assertTrue(chat.startswith('# 系统准则'), chat[:40])   # S9：主控聊天也带准则，放最前
        self.assertIn('# Yonty Bot 产品说明', chat); self.assertLess(chat.index('# 系统准则'), chat.index('# Yonty Bot 产品说明'))
        self.assertLess(chat.index('# Yonty Bot 产品说明'), chat.index('## 群聊旁听'))   # 准则 → 总览 → 守则
        self.assertIn('## 群聊旁听', chat); self.assertIn('## 怎么回', chat)
        self.assertTrue(task.startswith('# 系统准则'), task[:40])
        for x in ('# Yonty Bot 产品说明', '## 群聊旁听', '## 怎么回', '## 办事的命令'):
            self.assertNotIn(x, task)
        self.assertIn('## 安全底线', task)   # 实例守则里的共享节原样带
        self.assertIn('身份由钩子硬拦', task)
        self.assertNotEqual(self.t.rules_for_task(self.job), self.t.rules_for())

    def test_placeholders_replaced_and_no_agent_words(self):
        task = self.task_text()
        self.assertNotIn('{{', task); self.assertIn('小王', task); self.assertIn(str(self.e.inst) + '/tasks.py', task)
        for w in BANNED: self.assertNotIn(w, task, w)
        self.assertLess(len(task.encode()), 12 * 1024)
        self.assertEqual(self.decisions('守则超长'), [])

    def test_chat_and_ambient_use_chat_version(self):
        """没写 kind 的调用（主控聊天、旁听）还是老的拼法，不会误走任务版。"""
        for p in (self.t.rules_for(), self.t.rules_for(project='proj')):
            self.assertTrue(read(p).startswith('# 系统准则'))
            self.assertIn('# Yonty Bot 产品说明', read(p))
        self.assertLess(len(read(self.t.rules_for()).encode()), 24 * 1024, '主控守则瘦身后，agy 当主控也装得下')

    def test_chat_order_is_charter_overview_rules_persona(self):
        """chat_text 带常驻提示词时：准则 → 总览 → 守则 → 常驻提示词，常驻提示词排最后（超限时被截的先是它，不是准则）。"""
        self.t.persona_set('项目 proj', '这个项目面向开发者。', '主人')
        text = self.t.chat_text('proj')
        marks = ['# 系统准则', '# Yonty Bot 产品说明', '## 群聊旁听', '面向开发者']
        idx = [text.index(m) for m in marks]
        self.assertEqual(idx, sorted(idx), idx)
        self.assertTrue(text.index('## 安全底线') < idx[3])
        self.assertNotIn('面向开发者', self.t.chat_text())

    def test_shared_sections_follow_config_and_missing_is_recorded(self):
        self.t.CFG['rules'] = {'shared': ['怎么回']}
        task = self.task_text()
        self.assertIn('## 怎么回', task); self.assertNotIn('身份由钩子硬拦', task); self.assertNotIn('## 安全底线', task)
        self.t.CFG['rules'] = {'shared': ['没有这一节']}
        task = self.task_text()
        self.assertTrue(task.startswith('# 系统准则')); self.assertNotIn('## 怎么回', task); self.assertNotIn('## 安全底线', task)
        d = self.decisions('守则共享节'); self.assertEqual(len(d), 1, d); self.assertIn('没有这一节', d[0]['why'])
        self.task_text(); self.assertEqual(len(self.decisions('守则共享节')), 1, '同一份内容只记一次')
        self.t.CFG.pop('rules')
        self.assertIn('## 安全底线', self.task_text())   # 老实例没有这个键：用默认

    def test_shared_sections_extracted_at_run_time_from_instance_rules(self):
        f = Path(self.t.RULES); f.write_text(read(f) + '\n## 隐私和安全\n\n- 主人加的一条：不对外说客户名\n\n### 小节\n\n- 子节跟着走\n\n## 别的\n\n- 不带\n', encoding='utf-8')
        task = self.task_text()
        self.assertIn('不对外说客户名', task); self.assertIn('子节跟着走', task); self.assertNotIn('- 不带', task)
        self.assertLess(task.index('## 隐私和安全'), task.index('## 安全底线'))   # 按 rules.shared 里写的顺序

    def test_over_12kb_is_recorded_not_refused(self):
        f = Path(self.t.RULES); f.write_text(read(f) + '\n## 安全底线\n\n' + '- 很长的一条\n' * 1500, encoding='utf-8')
        task = self.task_text()
        self.assertGreater(len(task.encode()), 12 * 1024)
        d = self.decisions('守则超长'); self.assertEqual(len(d), 1, d)
        self.task_text(); self.assertEqual(len(self.decisions('守则超长')), 1)

    def test_persona_and_member_profile_go_in_task_version_only(self):
        self.t.persona_set('项目 proj', '这个项目面向开发者。', '主人')
        job = self.e.task(project='proj')
        self.assertIn('面向开发者', self.task_text(job)); self.assertNotIn('面向开发者', read(self.t.rules_for()))
        self.assertNotIn('一句话档案', self.task_text(job))   # 没有 members.profile 或没有成员：不带
        self.t.members.profile = lambda tk, name: f'## 成员档案\n\n一句话档案：{name}'
        self.assertNotIn('一句话档案', self.task_text(job))
        m = self.e.task(project='proj', member='Max', thing='成员-Max')
        text = self.task_text(m)
        self.assertIn('一句话档案：Max', text)
        self.assertLess(text.index('## 安全底线'), text.index('一句话档案')); self.assertLess(text.index('一句话档案'), text.index('面向开发者'))   # 顺序固定：共享节、档案、常驻提示词
        self.assertNotIn('一句话档案', read(self.t.rules_for()))

    def test_overrun_only_when_controller_is_agy_and_prompt_over_24kb(self):
        """主控是 agy 且聊天系统提示超过 agy 的字节上限：说出各节多大（/status 和升级说明用），不静默截断。别的情况是空串。"""
        self.assertEqual(self.t.rules_overrun(), '')
        f = Path(self.t.RULES); f.write_text(read(f) + '\n## 主人加的大节\n\n' + '- 很长的一条\n' * 1500, encoding='utf-8')
        self.assertEqual(self.t.rules_overrun(), '', '主控是 Claude（默认）：没有这个上限')
        self.t.set_runtime('ctrl', '主人', '测试', agent='claude'); self.assertEqual(self.t.rules_overrun(), '')
        self.t.set_runtime('ctrl', '主人', '测试', agent='agy')
        w = self.t.rules_overrun()
        self.assertIn('超过 agy', w); self.assertIn('“主人加的大节”', w); self.assertIn('字节', w)
        self.assertLess(w.index('“主人加的大节”'), w.index('“怎么回”'), '大的节排前面')
        self.assertIn('/model 主控 claude', w)
        f.write_text('## 小\n\n短\n', encoding='utf-8'); self.assertEqual(self.t.rules_overrun(), '')

    def test_same_task_same_file(self):
        self.assertEqual(self.t.rules_for_task(self.job), self.t.rules_for_task(self.job))
        cmd = self.t.session_cmd(self.t.load(self.job['id']))
        self.assertEqual(cmd[cmd.index('--append-system-prompt-file') + 1], self.t.rules_for_task(self.job))


class SkillList(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t

    def test_every_topic_has_a_short_one_liner_and_list_is_small(self):
        d = ROOT / 'app' / 'docs-agent'
        for f in sorted(d.glob('*.md')):
            if f.stem == '准则': continue
            one = self.t.docs_oneliner(str(f))
            self.assertTrue(one, f.name + ' 缺“> 一句话”'); self.assertLessEqual(len(one), 20, f.name)
        sl = self.t.skill_list()
        self.assertLessEqual(len(sl.encode()), 600, sl)
        for n in ('总览', '成员', '权限', '版本负责人'): self.assertIn('- ' + n + '：', sl)
        self.assertNotIn('准则', sl)
        self.assertIn('tasks.py docs', sl)

    def test_task_version_carries_the_list_and_docs_reads_the_body(self):
        text = read(self.t.rules_for_task(self.e.task()))
        self.assertIn(self.t.skill_list(), text)
        self.assertNotIn('准则', self.t.members.topics(self.t._me()))
        self.assertIn('四层', self.t.members.docs(self.t._me(), '总览'))
        self.assertIn('总览', self.t.members.docs(self.t._me()))


class AgentTips(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t

    def prompt(self, **kw):
        t = self.t.load(self.e.task(**kw)['id'])
        return self.t.first_prompt(t, 'origin/main')

    def test_tips_only_claude_has_them(self):
        ag = self.t.agents
        tips = ag.Claude().tips()
        self.assertEqual(len(tips), 3)
        self.assertTrue(any('待办工具' in x for x in tips)); self.assertTrue(any('haiku' in x for x in tips)); self.assertTrue(any('tasks.py grant' in x for x in tips))
        for cls in (ag.ZCode, ag.Agy, ag.Pi, ag.Devin): self.assertEqual(cls().tips(), [], cls.name)

    def test_first_prompt_has_claude_sentences_only_for_claude(self):
        c, a = self.prompt(), self.prompt(agent='agy', thing='另一件')
        for w in ('待办工具', '挑模型', 'Claude Code'): self.assertIn(w, c, w); self.assertNotIn(w, a, w)
        for p in (c, a):
            self.assertIn('tasks.py grant', p)   # 读被拦路径的申请是通用的
            self.assertNotIn('说话风格', p); self.assertNotIn('按守则', p); self.assertNotIn('Bash', p)
            self.assertIn('tasks.py progress', p); self.assertIn('只在重大节点', p)


class AgyLimit(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / 'ws'; self.ws.mkdir()
        self.ag = self.t.agents.Agy({'model': 'gemini-4-neon'})

    def write(self, rules):
        rf = Path(self.tmp.name) / 'rules.md'; rf.write_text(rules, encoding='utf-8')
        return self.ag._write_ws(self.t._me(), str(self.ws), str(rf), str(Path(self.tmp.name) / 'm' / 'agents.json'))

    def test_over_24kb_in_bytes_refuses_and_writes_nothing(self):
        big = '规' * 9000   # 9000 个字、27000 字节：按字数没超，按字节超了
        self.assertLess(len(big), 24 * 1024)
        why = self.write(big)
        self.assertIn('24KB', why); self.assertIn('不开工', why)
        self.assertFalse((self.ws / '.agents').exists(), '拒绝时钩子和守则都不写')

    def test_exactly_at_the_limit_is_fine(self):
        head = len(self.t.agents.AGY_RULES_HEAD.encode())
        self.assertEqual(self.write('a' * (24 * 1024 - head)), '')
        self.assertTrue((self.ws / '.agents' / 'rules' / 'yonty-bot.md').is_file())
        self.assertIn('24KB', self.write('a' * (24 * 1024 - head + 1)))

    def test_chat_path_also_refuses(self):
        rf = Path(self.tmp.name) / 'r.md'; rf.write_text('规' * 9000, encoding='utf-8')
        cmd, stdin, why = self.ag.chat(self.t._me(), str(self.ws), 'hi', '', '', '', str(rf), str(Path(self.tmp.name) / 'h' / 'hook.log'))
        self.assertIsNone(cmd); self.assertIn('24KB', why)


class TemplateSlim(unittest.TestCase):
    """生成出来的实例守则（scaffold 按模板写的）：主控的守则不带办法类内容。"""
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t

    def test_generated_controller_rules_have_no_method_content(self):
        base = read(self.t.RULES)
        for w in ('项目经理', '独立验收', '升 opus', '按版本走', 'zcode', '分工两层', 'sonnet', 'opus', '终端里用的那个 Claude'): self.assertNotIn(w, base, w)
        self.assertIn('## 分发', base)
        self.assertIn('tasks.py handoff', base)
        for w in ('--now', '--deps'): self.assertIn(w, read(ROOT / 'app' / 'docs-agent' / '派活.md'), w)   # S9：dispatch 的细参数在派活篇，守则只指路
        self.assertIn('tasks.py persona', base)   # 汇报频率这类偏好改常驻提示词，不再叫主控改守则


class ControllerRules(unittest.TestCase):
    """S9：主控守则瘦身后，里面写到的命令和指路都对得上。"""
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t
        self.base = read(ROOT / 'app' / 'rules' / 'base.md')

    def test_base_fits_9kb_template(self):
        self.assertLessEqual(len(self.base.encode()), 9 * 1024)

    def test_every_command_in_base_is_real_and_every_pointer_exists(self):
        ops, topics = self.t.ops.OPS, set(self.t.members.topics(self.t._me()))
        bad = []
        for m in re.finditer(r'tasks\.py ([a-z-]+)((?:\s+--[a-z-]+(?:\s+(?![-`])[^\s`、）]+)?)*)', self.base):
            op = m.group(1)
            if op in ('docs', 'help'): continue
            if op not in ops: bad.append(op); continue
            bad += [f'{op} --{f}' for f in re.findall(r'--([a-z-]+)', m.group(2)) if f not in ops[op]['args']]
        for m in re.finditer(r'tasks\.py docs ([^\s`，。、）；]+)', self.base):
            if m.group(1) not in topics and m.group(1) not in ops and m.group(1) not in ('主题', '命令名'): bad.append('docs ' + m.group(1))
        self.assertEqual(bad, [])
        self.assertIn('主控', topics); self.assertIn('派活', topics)

    def test_master_topic_is_readable_but_not_listed_for_members(self):
        self.assertIn('主控', self.t.members.docs(self.t._me()))   # tasks.py docs 的主题表里有
        self.assertIn('命令怎么写', self.t.members.docs(self.t._me(), '主控'))
        self.assertNotIn('- 主控：', self.t.skill_list())   # 成员和任务的清单有 600 字节的上限，主控的细则不占
        self.assertNotIn('{{', self.t.members.docs(self.t._me(), '主控'))

    def test_moved_rules_are_in_their_topics(self):
        """从守则里挪出去的内容在主题篇里都找得到（对照表见交回）。"""
        m = self.t.members
        for topic, words in {'主控': ('<<\'EOF\'', '--reason', 'tasks.py cleanup', 'tasks.py diag', 'tasks.py grant', '[任务回报]', 'PASS', 'BLOCKED', 'could not read Username', '/task cancel', 'tasks.py drop-plan'),
                             '派活': ('--now', '--deps', '验证命令是硬闸门', '预算是检查点', '等 CI'),
                             '触发器': ('tasks.py schedule', '--replace', '--probe-every', 'cron 0 9 * * *', 'tasks.py sched'),
                             '飞书任务': ('[飞书任务]',)}.items():
            doc = m.docs(self.t._me(), topic)
            for w in words: self.assertIn(w, doc, f'{topic} 篇缺 {w}')


class RoleWording(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t

    def test_role_text_in_non_claude_first_prompt_names_no_tool(self):
        for role in ('评审', '产品', '需求', '开发', '排查', '杂活', '验收'):
            t = self.t.load(self.e.task(agent='agy', role=role, thing='r-' + role)['id'])
            p = self.t.first_prompt(t, 'origin/main')
            self.assertIn('你的角色：' + role, p)
            for w in ('Edit、Write', 'Edit 工具'): self.assertNotIn(w, p, role + ' ' + w)

    def test_server_nudges_to_task_sessions_name_no_tool(self):
        """服务发给任务会话的提醒不点名 Bash：任务可能是 agy、Pi 跑的。"""
        self.assertNotIn('Bash', self.t.hb_nudge())
        self.assertNotIn('Bash', self.t.old_nudge(['结论', '交接']))

    def test_stored_profile_wins_over_rendering(self):
        """成员档案在任务建立时存进任务（S2），续跑、压缩用同一份；任务上有就不再现渲染。"""
        self.t.members.profile = lambda tk, name: '## 成员档案\n\n现渲染的'
        t = self.e.task(member='Max', thing='成员-Max', profile='## 成员档案\n\n任务上存的那份')
        text = read(self.t.rules_for_task(t))
        self.assertIn('任务上存的那份', text); self.assertNotIn('现渲染的', text)


if __name__ == '__main__':
    unittest.main()
