"""守则分层（5.0 S1）：主控聊天带总览加实例守则全文，成员和任务带准则加共享节加档案加常驻提示词加 skill 清单；
Agent 专有的几句只给对应的 Agent；agy 规则文件超过 24KB 拒绝开工。
守则只留每轮必守的和每条一句的命令索引，要查的参数进 docs-agent；守则的开头和第一节不动、硬规矩的节紧随其后；默认实例每家智能体的规则文件都在上限以内（棘轮）；
拼法和字节核对只有 rules_size 一处；实例换了语言守则跟着走（没改过的留底后按新语言重写：只比正文，抬头的版本号和日期行不比；正文跟模板对不上的不动、/status 中性提示，中英两个方向）；开工前的核对只有 tasks.rules_fit 一个函数，入口登记在 AGENT_ENTRIES（结构测试：新入口不登记就红，条数钉住；
核对和开工读同一份开工输入 task_rules_input，每个登记入口都真的调了它的核对函数；换不换家只问 tasks.may_switch_agent）。

Input:  test_accept_flow 的临时实例（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import repo_files  # noqa: E402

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

    def test_voice_anchor_extracted_and_capped(self):
        """规则文本的单行 voice-anchor 注释：提取内容、内容去掉首尾空白、最长 160 字符，跨行和空的不算。"""
        rs = self.t.rules_size
        self.assertEqual(rs.voice_anchor('<!-- voice-anchor: 嘴硬心软 -->\n## A\n'), '嘴硬心软')
        self.assertEqual(rs.voice_anchor('  <!--voice-anchor： 挤一下  -->  \n'), '挤一下')
        self.assertEqual(rs.voice_anchor('<!-- voice-anchor: x -->\n<!-- voice-anchor: y -->\n'), 'x')
        self.assertEqual(rs.voice_anchor('<!-- voice-anchor: -->\n'), '')
        self.assertEqual(rs.voice_anchor('<!-- voice-anchor:\n跨行\n-->\n'), '')
        self.assertEqual(rs.voice_anchor('前言 <!-- voice-anchor: 不算 -->\n'), '')
        self.assertEqual(rs.voice_anchor('没有锚点'), '')
        self.assertEqual(rs.voice_anchor('<!-- voice-anchor: ' + 'x' * 300 + ' -->\n'), 'x' * 160)
        self.assertEqual(rs.VOICE_ANCHOR_MAX, 160)

    def test_voice_anchor_placed_after_charter_before_overview_and_rules(self):
        """join_chat 把人设锚点置顶到准则之后、总览和长硬规则之前，原文里不重复；没有锚点时行为和原来逐字一样。"""
        rs = self.t.rules_size
        rules = '<!-- voice-anchor: 嘴硬心软 -->\n## A\n\nbody\n'
        text = rs.join_chat('C', 'O', rules)
        self.assertEqual(text.count('嘴硬心软'), 1)
        self.assertTrue(text.startswith('C\n\n<!-- voice-anchor: 嘴硬心软 -->\n\nO\n\n## A'), text)
        self.assertTrue(rs.join_chat('', 'O', rules).startswith('<!-- voice-anchor: 嘴硬心软 -->\n\nO\n\n## A'))
        self.assertEqual(rs.join_chat('C', 'O', '## A\n\nbody\n'), 'C\n\nO\n\n## A\n\nbody\n')
        long = rs.join_chat('C', '', '<!-- voice-anchor: ' + 'x' * 300 + ' -->\n## A\n\nb\n')
        self.assertIn('x' * 160, long); self.assertNotIn('x' * 161, long)
        # 主控系统提示里：准则 → 锚点 → 总览 → 守则（硬规矩仍在前面）
        f = Path(self.t.RULES)
        f.write_text(read(f) + '\n<!-- voice-anchor: 嘴硬心软先给结论 -->\n', encoding='utf-8')
        chat = self.t.chat_text()
        marks = ['# 系统准则', '<!-- voice-anchor: 嘴硬心软先给结论 -->', '# Yonty Bot 产品说明', '## 安全底线']
        idx = [chat.index(m) for m in marks]
        self.assertEqual(idx, sorted(idx), idx)
        self.assertEqual(chat.count('嘴硬心软先给结论'), 1)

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
        self.assertLess(w.index('“主人加的大节”'), w.index('“办事的命令”'), '大的节排前面')
        self.assertIn('/model 主控 claude', w)
        f.write_text('## 小\n\n短\n', encoding='utf-8'); self.assertEqual(self.t.rules_overrun(), '')

    def test_same_task_same_file(self):
        self.assertEqual(self.t.rules_for_task(self.job), self.t.rules_for_task(self.job))
        cmd = self.t.session_cmd(self.t.load(self.job['id']))
        self.assertEqual(cmd[cmd.index('--append-system-prompt-file') + 1], self.t.rules_for_task(self.job))


class RulesFollowLanguage(unittest.TestCase):
    """实例换了语言，守则跟着走，重启服务后生效。检查和改写只在服务启动时做一次（tasks.rules_follow_lang，bridge.py 加载时调）：文件还是另一种语言的模板原样（主人没改过，只比正文，
    抬头的版本号和日期行不比）就留底成 rules.md.<原语言>、再按当前语言的模板重写；之后每轮读守则只经 tasks.rules_text 读文件，不渲染模板来比对。
    正文跟模板对不上的（主人改过，或是旧版模板的正文）一个字不动，/status 读启动时算好的那句中性提示；文件不在就按当前语言的模板补一份。中英两个方向都测。"""
    HEADS = {'zh': ('## 你是主控', '## 怎么回', '## 安全底线'), 'en': ('## You are the coordinator', '## How to reply', '## Safety baseline')}
    HINTS = {'en': r"The rules do not match the current language's template \(you may have edited them, or they come from an older template\), so they were not switched: for the English version, delete rules\.md and restart",   # /status 里换语言的那句提示：中性说法，按实例语言
             'zh': r'守则和当前语言的模板对不上（可能你改过，或是旧版模板），没自动换：要中文版删掉 rules\.md 后重启'}

    def open(self, lang):
        """装成 lang 语言的实例（scaffold 按当时的语言渲染 rules.md），服务已经在跑。"""
        self.e = A.Inst(self, cfg_patch=(lambda c: c.update(language=lang)) if lang != 'zh' else None)
        self.b, self.t = self.e.b, self.e.t
        self.rules = self.e.inst / 'rules.md'

    def switch(self, lang):
        """改实例语言后服务重启：config.json 的局部改动只走 patch_json，bridge、tasks 重新加载。"""
        self.t.fsio.patch_json(str(self.e.inst / 'config.json'), {'language': lang})
        self.e.start(); self.b, self.t = self.e.b, self.e.t
        self.assertEqual(self.t.LANG, lang)

    def assert_lang(self, text, lang):
        for h in self.HEADS[lang]: self.assertIn(h, text, h)
        for h in self.HEADS['en' if lang == 'zh' else 'zh']: self.assertNotIn(h, text, h)

    def round_trip(self, was, now):
        """没改过守则的实例从 was 切到 now 再切回来：重启后主控的系统提示、成员那一份的共享节、盘上的文件都是新语言，原件留底；切回来跟原来逐字一样。"""
        self.open(was); before = self.rules.read_text(encoding='utf-8'); self.assert_lang(before, was)
        self.switch(now)
        chat = self.t.chat_text()   # 重启后主控的系统提示
        task = self.t.task_text('proj', '')   # 成员和任务带的共享节也换了语言
        self.assertIn('## ' + ('安全底线' if now == 'zh' else 'Safety baseline'), task); self.assertNotIn('## ' + ('安全底线' if was == 'zh' else 'Safety baseline'), task)
        self.assert_lang(chat, now)
        after = self.rules.read_text(encoding='utf-8')
        self.assert_lang(after, now)
        self.assertEqual((self.e.inst / f'rules.md.{was}').read_text(encoding='utf-8'), before)   # 留底，文件名带原语言
        self.assertFalse((self.e.inst / f'rules.md.{now}').exists())
        self.assertRegex(after, r"Yonty Bot v\d+\.\d+\.\d+[^\n]*" + re.search(r"\d{4}-\d{2}-\d{2}", before).group(0))   # 换语言不是重新生成：抬头还是原来的版本号和日期
        self.assertNotIn('守则还是', self.b.status_text(self.e.ev('/status')))   # 已经换了，/status 不用再提示
        self.switch(was)
        self.assert_lang(self.t.chat_text(), was); self.assertEqual(self.rules.read_text(encoding='utf-8'), before)
        self.assertEqual((self.e.inst / f'rules.md.{now}').read_text(encoding='utf-8'), after)

    def test_zh_to_en_unmodified_rules_follow_and_the_original_is_kept(self): self.round_trip('zh', 'en')

    def test_en_to_zh_unmodified_rules_follow_and_the_original_is_kept(self): self.round_trip('en', 'zh')

    def edited(self, was, now, hint):
        """主人改过的守则切语言后不动、不留底，/status 说一声；照提示删掉 rules.md 重启，补回来的是新语言。"""
        self.open(was)
        mine = self.rules.read_text(encoding='utf-8') + '\n## 主人自己写的一节\n\n- 这一条是我加的。\n'
        self.rules.write_text(mine, encoding='utf-8')
        self.switch(now)
        self.assert_lang(self.t.chat_text(), was); self.assertIn('这一条是我加的。', self.t.chat_text())   # 照原样用
        self.assertEqual(self.rules.read_text(encoding='utf-8'), mine)   # 一个字不动
        self.assertEqual(sorted(p.name for p in self.e.inst.glob('rules.md.*')), [])
        self.assertRegex(self.b.status_text(self.e.ev('/status')), hint)
        self.rules.unlink(); self.switch(now)   # 照 /status 的提示做：删掉后重启
        self.assert_lang(self.t.chat_text(), now); self.assert_lang(self.rules.read_text(encoding='utf-8'), now)
        self.assertNotRegex(self.b.status_text(self.e.ev('/status')), hint)

    def test_owner_edited_zh_rules_stay_and_status_tells_how_to_get_english(self):
        self.edited('zh', 'en', self.HINTS['en'])

    def test_owner_edited_en_rules_stay_and_status_tells_how_to_get_chinese(self):
        self.edited('en', 'zh', self.HINTS['zh'])

    def test_old_header_line_does_not_count_as_edited(self):
        """抬头的版本号和日期行跟模板对不上（升级后那一行各实例自己变，不参与合并）、正文没动：照样认出没改过，留底后换语言，/status 不提示。"""
        self.open('zh')
        lines = self.rules.read_text(encoding='utf-8').split("\n"); self.assertIn('Yonty Bot v', lines[2])
        lines[2] = '> 由 Yonty Bot v5.0.1 生成 · 2026-11-19'; old = "\n".join(lines)   # 旧版模板的抬头：还没有人设、表达两个标签
        self.rules.write_text(old, encoding='utf-8'); self.switch('en')
        self.assert_lang(self.t.chat_text(), 'en'); self.assert_lang(self.rules.read_text(encoding='utf-8'), 'en')
        self.assertEqual((self.e.inst / 'rules.md.zh').read_text(encoding='utf-8'), old)
        self.assertEqual(self.t.rules_lang_hint(), '')   # 已经换了，/status 不用再提示

    def test_old_template_body_stays_and_status_is_neutral(self):
        """正文跟模板不一样（旧版模板的正文，升级时没合上）：算对不上，不换、不留底；/status 用中性的说法，不说“你改过”。"""
        self.open('zh'); mine = self.rules.read_text(encoding='utf-8')
        self.assertEqual(mine.count('## 怎么回\n'), 1)
        mine = mine.replace('## 怎么回\n', '## 怎么回\n\n- 旧版模板里才有的一行。\n')
        self.rules.write_text(mine, encoding='utf-8'); self.switch('en')
        self.assert_lang(self.t.chat_text(), 'zh'); self.assertIn('旧版模板里才有的一行', self.t.chat_text())
        self.assertEqual(self.rules.read_text(encoding='utf-8'), mine)
        self.assertEqual(sorted(p.name for p in self.e.inst.glob('rules.md.*')), [])
        self.assertRegex(self.b.status_text(self.e.ev('/status')), self.HINTS['en'])   # 中性的说法：不说“你改过”

    def test_missing_rules_file_is_written_in_the_current_language(self):
        self.open('zh'); self.rules.unlink()
        self.switch('en')
        self.assert_lang(self.t.chat_text(), 'en'); self.assert_lang(self.rules.read_text(encoding='utf-8'), 'en')
        self.assertEqual(sorted(p.name for p in self.e.inst.glob('rules.md.*')), [])   # 原来就没有文件，没有东西可留底

    def test_rules_follow_the_language_only_when_the_service_restarts(self):
        """只在服务启动时查一次：服务跑着的时候盘上换成了另一种语言的模板原样，每轮照盘上的用、文件不动；重启才留底、按当前的语言重写。"""
        self.open('zh')
        v, d = self.t.rules_size.rules_head(self.rules.read_text(encoding='utf-8'))
        other = self.t.rules_size.rendered(self.t.CFG, self.t.ROOT, v, d, 'en')
        self.rules.write_text(other, encoding='utf-8')
        self.assert_lang(self.t.chat_text(), 'en'); self.assertEqual(self.rules.read_text(encoding='utf-8'), other)   # 没重启：照盘上的用，不动文件
        self.assertEqual(sorted(p.name for p in self.e.inst.glob('rules.md.*')), [])
        self.switch('zh')   # 重启（语言没再改）
        self.assert_lang(self.t.chat_text(), 'zh'); self.assert_lang(self.rules.read_text(encoding='utf-8'), 'zh')
        self.assertEqual((self.e.inst / 'rules.md.en').read_text(encoding='utf-8'), other)

    def test_each_turn_only_reads_the_file_and_status_reads_the_startup_result(self):
        """每轮读守则只读文件：不渲染另一种语言的模板来比对（主控聊天、成员那一份、/status 的大小核对都是）；/status 的提示读启动时算好的结果，不在 /status 时重渲染。"""
        self.open('zh')
        seen = []
        for name in ('stale_lang', 'rendered', 'render_rules', 'rules_lang'):
            setattr(self.t.rules_size, name, lambda *a, _n=name, **k: seen.append(_n) or "")
        self.assertIn('## 怎么回', self.t.chat_text()); self.assertIn('## 安全底线', self.t.task_text('proj', ''))
        out = self.b.status_text(self.e.ev('/status'))
        self.assertNotIn('守则还是', out); self.assertNotIn('没查成', out)
        self.assertEqual(self.t.rules_lang_hint(), '')
        self.assertEqual(seen, [], '每轮读守则和 /status 都不该渲染模板')


class RenderSnapshot(unittest.TestCase):
    """守则模板渲染的结果和改前快照逐字一致：中英两种语言 × 飞书开／企微开／都开三种配置，共六份（tests/fixtures/rules_render_snapshot.json）。
    快照是 render_rules 还在 rules_size 里按渠道名字面量拼的时候（提交 4d80394）用没改的代码渲染出来的原文；之后渲染改成问渠道登记表
    （哪些渠道开着、显示名、消息头、私信写法、只它有的一节），scaffold 写 rules.md 和服务换语言换守则用的都是它，写出来的守则不许有一个字不同。"""

    def test_render_matches_the_snapshot_taken_before_the_change(self):
        spec = importlib.util.spec_from_file_location("yb_rules_snapshot", ROOT / 'app' / 'rules_size.py')
        rs = importlib.util.module_from_spec(spec); spec.loader.exec_module(rs)
        snap = json.loads((ROOT / 'tests' / 'fixtures' / 'rules_render_snapshot.json').read_text(encoding='utf-8'))
        self.assertEqual(6, len(snap['cases']))
        for key, want in snap['cases'].items():
            lang, tag = key.split('-')
            with self.subTest(key):
                cfg = snap['configs'][tag]
                got = rs.render_rules(lambda n: rs.tpl_text(n, lang) or '', cfg, '/snap/instance', '9.9.9', '2000-01-02', lang)
                self.assertEqual(want, got)
                self.assertEqual(want, rs.rendered(cfg, '/snap/instance', '9.9.9', '2000-01-02', lang))   # 服务换语言时走的那一层，渲染出来是同一份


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

    def test_scope_box_note_for_all_harnesses_with_scoped_member(self):
        """五家（Claude、agy、Devin、Pi、ZCode）带范围成员：开工提示说明项目外路径在沙箱里看不到或会被拦，
        扩读范围按 member --do set 申请（不用 tasks.py grant）；同时按成员/边界类型分开写清 tasks.py grant 只做一次性代读、
        不改范围，无范围成员和非成员任务只给 grant 那条；英文用英文文案。"""
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = self.t.members.command(self.t._me(), 'member',
                                         {'do': 'add', 'name': 'Scoped', 'repo': str(self.e.repo), 'intro': 'x', 'objective': 'y', 'tools': 'Read Bash'}, ctx)
        self.assertTrue(ok, msg)
        scoped = self.t.load(self.e.task(member='Scoped', thing='带范围')['id'])
        self.assertTrue(self.t.member_perm_scope(scoped))
        zh = self.t.tr('tasks.scope_box_note')
        zh_scope, zh_grant = self.t.tr('tasks.blocked_read_scope'), self.t.tr('tasks.blocked_read_grant')
        self.assertIn('tasks.py member --do set', zh); self.assertIn('没有这个文件', zh); self.assertIn('不用 `tasks.py grant`', zh)
        self.assertIn('一次性代读', zh_scope); self.assertIn('不改成员读范围', zh_scope); self.assertIn('tasks.py member --do set', zh_scope)
        self.assertIn('一次性代读', zh_grant); self.assertIn('不改范围', zh_grant); self.assertNotIn('tasks.py member --do set', zh_grant)
        for h in ('claude', 'agy', 'devin', 'pi', 'zcode'):
            with self.subTest(harness=h):
                txt = self.t.first_prompt(dict(scoped, agent=h, agent_first=h), 'origin/main')
                self.assertIn(zh, txt); self.assertIn(zh_scope, txt); self.assertNotIn(zh_grant, txt)
                self.assertNotIn('照回执用 `tasks.py grant` 申请', txt)
        plain = self.t.load(self.e.task(member='负责人', thing='无范围')['id'])
        self.assertFalse(self.t.member_perm_scope(plain))
        for h in ('claude', 'agy', 'devin', 'pi', 'zcode'):
            with self.subTest(harness=h, no_scope=True):
                txt = self.t.first_prompt(dict(plain, agent=h, agent_first=h), 'origin/main')
                self.assertNotIn(zh, txt); self.assertNotIn(zh_scope, txt); self.assertIn(zh_grant, txt)
        loose = self.t.load(self.e.task(thing='非成员')['id'])
        txt = self.t.first_prompt(dict(loose, agent='agy', agent_first='agy'), 'origin/main')
        self.assertNotIn(zh, txt); self.assertNotIn(zh_scope, txt); self.assertIn(zh_grant, txt)
        old = self.t.LANG
        self.t.LANG = 'en'
        try:
            en = self.t.tr('tasks.scope_box_note')
            en_scope, en_grant = self.t.tr('tasks.blocked_read_scope'), self.t.tr('tasks.blocked_read_grant')
            self.assertIn('tasks.py member --do set', en); self.assertIn('next round', en); self.assertIn('rather than `tasks.py grant`', en)
            self.assertNotRegex(en, r'[\u4e00-\u9fff]')
            self.assertIn('one-time read', en_scope); self.assertIn("does not change a member's read scope", en_scope)
            self.assertIn('tasks.py member --do set', en_scope); self.assertNotRegex(en_scope, r'[\u4e00-\u9fff]')
            self.assertIn('one-time read', en_grant); self.assertIn('no scope change', en_grant)
            self.assertNotIn('tasks.py member --do set', en_grant); self.assertNotRegex(en_grant, r'[\u4e00-\u9fff]')
            for h in ('claude', 'agy', 'devin', 'pi', 'zcode'):
                with self.subTest(harness=h, lang='en'):
                    txt = self.t.first_prompt(dict(scoped, agent=h, agent_first=h), 'origin/main')
                    self.assertIn(en, txt); self.assertIn(en_scope, txt); self.assertNotIn(en_grant, txt)
            with self.subTest(lang='en', no_scope=True):
                txt = self.t.first_prompt(dict(plain, agent='agy', agent_first='agy'), 'origin/main')
                self.assertIn(en_grant, txt); self.assertNotIn(en_scope, txt)
        finally:
            self.t.LANG = old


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


class SizeRatchet(unittest.TestCase):
    """棘轮：默认实例（scaffold 生成、没改守则）里，每家已登记智能体的规则文件都在上限以内，硬规矩在上限以内、排在别的节前面。
    上限是 rules_size.TEMPLATE_MAX（agy 硬上限留 2KB 给主人自己加的常驻提示词）；要往守则里加每轮必守的内容，先挪走同量的细节。"""
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t
        self.rs, self.ag = self.t.rules_size, self.t.agents

    def sizes(self):
        """每家智能体拿到主控的规则文件时各是多少字节 {名字: 字节}（各算各的文件头）。"""
        text = read(self.t.rules_for())
        return {n: self.rs.size(text, cls) for n, cls in self.ag.AGENTS.items()}

    def test_every_registered_agent_is_inside_the_limit(self):
        ag, sizes = self.ag, self.sizes()
        self.assertEqual(sorted(sizes), sorted(ag.AGENTS), '新登记一家智能体，这里就多核对一家')
        for n, size in sizes.items():
            self.assertLessEqual(size, self.rs.TEMPLATE_MAX, f'{n}：默认实例的规则文件 {size} 字节，超过 {self.rs.TEMPLATE_MAX}')
            if lim := self.rs.limit_of(ag.AGENTS[n]): self.assertLess(size, lim, f'{n}：{size} 字节，到硬上限 {lim} 了')
        self.assertEqual(self.rs.TEMPLATE_MAX, ag.AGY_RULES_MAX - self.rs.RESERVE)   # agy 的硬上限 24KB，给主人自己加的留 2KB
        self.assertEqual(sizes['agy'], sizes['claude'] + len(ag.AGY_RULES_HEAD.encode()))   # 同一份文件，agy 多一个文件头
        self.assertEqual(ag.Agy.rules_max, ag.AGY_RULES_MAX); self.assertEqual(ag.Agy.rules_head, ag.AGY_RULES_HEAD)
        for n, cls in ag.AGENTS.items():   # 别家没测到按字节截断：不声明上限，不拦
            if n != 'agy': self.assertIsNone(self.rs.limit_of(cls), n)

    def test_both_channels_on_still_inside_the_limit(self):
        """企微也开：守则多一节“群聊旁听（企微）”，仍然在上限以内。"""
        p = self.e.inst / 'config.json'; cfg = json.loads(p.read_text(encoding='utf-8'))
        cfg['channels']['wecom'] = {'enabled': True, 'owner_userid': 'wangxiao'}
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(self.e.inst), '--rules', '--no-npm'],
                           capture_output=True, text=True, env=self.e.env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('企微', read(self.t.RULES))
        for n, size in self.sizes().items(): self.assertLessEqual(size, self.rs.TEMPLATE_MAX, f'{n}：{size} 字节')

    def test_hard_rules_come_first_and_sit_inside_the_limit(self):
        """守则的开头和第一节（身份）留在原位，硬规矩的节紧随其后，办法、风格这些排在后面；守则的开头原样接在总览后面（老验收也这样认）。"""
        text, rules = read(self.t.rules_for()), read(self.t.RULES)
        heads = [t for t, _ in self.rs.split_rules(rules) if t]
        self.assertTrue({'安全底线', '红线：私下的东西不外露'} <= set(heads), heads)
        at = {h: text.index('\n## ' + h + '\n') for h in heads}
        shown = sorted(heads, key=at.get)
        want = heads[:1] + [h for h in heads[1:] if self.rs.is_hard(h)] + [h for h in heads[1:] if not self.rs.is_hard(h)]
        self.assertEqual(shown, want, '第一节不动，硬规矩紧随其后，其余节的先后不变')
        hard = [at[h] for h in want[1:] if self.rs.is_hard(h)]; soft = [at[h] for h in want if not self.rs.is_hard(h)]
        self.assertTrue(hard and len(soft) >= 2, '默认守则里既有硬规矩也有别的节')
        self.assertLess(max(hard), min(soft[1:]), '硬规矩排在办法、风格这些前面')
        self.assertIn(rules.strip()[:200], text, '守则的开头要原样连着出现在拼好的提示里')
        self.assertTrue(self.rs.hard_within(text, self.ag.Agy))
        self.assertLessEqual(self.rs.hard_tail(text, self.ag.Agy), self.rs.TEMPLATE_MAX)

    def test_owner_notes_push_the_file_past_the_target_not_the_hard_rules(self):
        """主人往守则里加了一大段办法类的笔记，文件超过默认实例的目标、还没到 agy 的硬上限：照常开工，硬规矩仍在前 22KB 里。
        不分层（守则原样的顺序）时，硬规矩就被挤到 22KB 外面。"""
        f = Path(self.t.RULES); base = read(f)
        size0 = self.sizes()['agy']
        need = self.rs.TEMPLATE_MAX + 1024 - size0   # 落在 23KB 上下：过了目标，离硬上限还有约 1KB
        line = '- 很长的一条\n'   # 一行 18 字节
        f.write_text(base.replace('## 分发', '## 主人加的办法笔记\n\n' + line * (need // len(line.encode())) + '\n## 分发'), encoding='utf-8')
        text = read(self.t.rules_for()); size = self.rs.size(text, self.ag.Agy)
        self.assertGreater(size, self.rs.TEMPLATE_MAX); self.assertLess(size, self.ag.AGY_RULES_MAX, size)
        self.assertEqual(self.t.rules_fit('agy'), '', '没到硬上限：照常开工')
        self.assertLessEqual(self.rs.hard_tail(text, self.ag.Agy), self.rs.TEMPLATE_MAX, '硬规矩在前 22KB 里')
        raw = self.rs.join_chat(self.t.charter(), self.t.overview(), '').rstrip() + '\n\n' + read(f).rstrip() + '\n'   # 同样几段，守则不排硬规矩在前
        self.assertEqual(self.rs.size(raw, self.ag.Agy), size)
        self.assertGreater(self.rs.hard_tail(raw, self.ag.Agy), self.rs.TEMPLATE_MAX, '不分层时“安全底线”在 22KB 外面')

    def test_command_index_stays_short_and_the_table_is_on_demand(self):
        """分层：守则里留“命令索引”（每条命令一句：是什么、什么时候用）和每轮必守的规矩（跑命令不写进回复、回执怎么认、叫停就停）；
        要查的参数（那张查表：每条命令的完整写法和参数）在 tasks.py docs 主控 里按需读。"""
        every, doc = read(self.t.rules_for()), self.t.members.docs(self.t._me(), '主控')
        for w in ('| 要办的事 | 命令 |', '| 一次交好几条 |', '--do 处置\\|改验证\\|取消任务'):
            self.assertNotIn(w, every, '查表不该每轮都带：' + w); self.assertIn(w, doc, '按需读的那一篇里要有：' + w)
        index = every[every.index('命令索引'):every.index('- 撤方案')]
        for w in ('tasks.py handoff', 'tasks.py instruct', 'tasks.py task', 'tasks.py schedule', 'tasks.py dispatch', 'tasks.py batch'):   # 老验收认的六条，索引里各一句
            self.assertIn(w, index, '命令索引缺：' + w)
        self.assertEqual(index.count('\n- '), 8, '每条命令一句'); self.assertLessEqual(len(index.encode()), 1200, '命令索引要短：只许减')
        for w in ('## 办事的命令', '每条命令当场回一行 JSON', 'tasks.py docs 主控', 'tasks.py stop', 'tasks.py resume', '只有你自己跑的命令算数'):
            self.assertIn(w, every, '每轮必守的规矩还在守则里：' + w)


class SingleEntry(unittest.TestCase):
    """拼法和字节核对只有 rules_size 一处：换智能体、每轮开工、启动体检、适配器写盘前都问它；别处不自己比字节。"""
    def setUp(self):
        self.e = A.Inst(self); self.t = self.e.t
        self.rs, self.ag = self.t.rules_size, self.t.agents

    def test_split_and_hard_first_keep_every_line(self):
        rs = self.rs
        for r in ('', 'x', '## A\n\na', 'a\n\n## A\n\nx\n', '# T\n\n## 安全底线\n\n- a\n\n## B\n\nb\n', '## 红线：不外露\n- r\n## 安全底线\n- s\n'):
            self.assertEqual(''.join(t for _, t in rs.split_rules(r)), r, r)
        base = read(ROOT / 'app' / 'rules' / 'base.md'); out = rs.hard_first(base)
        self.assertEqual(sorted(l for l in out.split('\n') if l.strip()), sorted(l for l in base.split('\n') if l.strip()), '一行不少、一行不多')
        titles = [t for t, _ in rs.split_rules(out) if t]
        self.assertEqual(titles[:2], ['你是主控', '安全底线'], '第一节留在原位，硬规矩紧随其后；开头那几句仍在最前')   # 模板的第一节是“你是主控”，人设是渲染时才接进开头的
        self.assertTrue(out.index('## 安全底线') < out.index('## 消息格式'))
        self.assertTrue(out.startswith(base[:base.index('## 你是主控')]), '开头那几句原样在最前')
        self.assertEqual(rs.hard_first(out), out, '已经排好就原样返回')
        self.assertEqual(rs.hard_first('## A\n\na\n'), '## A\n\na\n')
        self.assertEqual((rs.is_hard('安全底线'), rs.is_hard('隐私和安全'), rs.is_hard('红线：私下的东西不外露'), rs.is_hard('怎么办事')), (True, True, True, False))

    def test_check_says_how_big_and_what_to_trim(self):
        rs, cls = self.rs, self.ag.Agy
        text, rules = read(self.t.rules_for()), read(self.t.RULES)
        self.assertEqual(rs.check(text, rules, cls), '')
        self.assertEqual(rs.check(text, rules, self.ag.Claude), '')   # 没有上限的那家：多大都不拦
        pad = '\n## 主人加的大节\n\n' + '- 很长的一条\n' * 1500
        why = rs.check(rs.join_chat(self.t.charter(), self.t.overview(), rules + pad), rules + pad, cls)
        for w in ('规则文件', '字节', '超过 agy 的', '24KB', '24576 字节', '不开工', '“主人加的大节”', '准则、总览、常驻提示词和文件头共', 'tasks.py docs 主控'):
            self.assertIn(w, why, w)
        self.assertLess(why.index('“主人加的大节”'), why.index('“办事的命令”'), '最大的节排前面')
        self.assertTrue(why.endswith('。'), why)
        self.assertNotIn('/model', why, '换哪家由调用方按当时谁能用接上，这里只说为什么、精简哪里')
        self.assertEqual(rs.size(text, cls), len(self.ag.AGY_RULES_HEAD.encode()) + len(text.encode()))
        with self.assertRaises(ValueError): rs.check(text, rules, None, limit=100)
        self.assertEqual(rs.overrun('x', 'x', 24 * 1024), '')   # 老的写法：直接给上限，按 agy 说

    def test_member_version_is_checked_too(self):
        """成员和任务那一份装不下时说的是它自己的构成就（共享节、档案、常驻提示词），不是主控的。"""
        f = Path(self.t.RULES); f.write_text(read(f) + '- 很长的一条\n' * 1500, encoding='utf-8')   # 接在“安全底线”（共享节）后面
        why = self.t.rules_fit('agy', {'member': self.t.members.lead_of(self.t._me(), 'proj')['name']})
        self.assertIn('超过 agy 的', why); self.assertIn('rules.shared', why); self.assertNotIn('tasks.py docs 主控 里有）', why)
        self.assertEqual(self.t.rules_fit('devin', {'member': 'x'}), '')

    def test_adapter_refuses_to_write_through_the_same_check(self):
        """agy 适配器写盘前那一道也是它：超限不写钩子和守则，说的是同一段话。"""
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d) / 'ws'; ws.mkdir(); rf = Path(d) / 'rules.md'
            rf.write_text(self.t.chat_text() + '- 很长的一条\n' * 1500, encoding='utf-8')
            ag = self.ag.Agy({'model': 'gemini-4-neon'})
            why = ag._write_ws(self.t._me(), str(ws), str(rf), str(Path(d) / 'm' / 'agents.json'))
            self.assertEqual(why, self.rs.check(read(rf), '', self.ag.Agy))
            self.assertFalse((ws / '.agents').exists())

    def test_no_module_compares_the_byte_limit_on_its_own(self):
        """静态守着：上限和文件头的常量只在适配层，比字节的只在 rules_size；tasks、bridge、members 只调 rules_fit / check。"""
        for p in app_top_py():
            src = p.read_text(encoding='utf-8')
            if not (p.name.startswith('agents') and p.name.endswith('.py')): self.assertNotRegex(src, r'AGY_RULES_(MAX|HEAD)', p.name)
            if not ((p.name.startswith('agents') and p.name.endswith('.py')) or p.name == 'rules_size.py'): self.assertNotRegex(src, r'rules_max|rules_head', p.name)


# ---------- 入口登记：换智能体、用某家开工的地方都调同一个核对函数 ----------
# (文件, 函数) → 它靠哪个函数做核对。tasks.rules_fit(agent, 开工时实际用的那一份数据) 是唯一的核对函数；
# 写成别的名字的，那个函数自己也得在这张表里，最后也靠 rules_fit。
# 加了会换智能体或用某家开工的新函数：先让它调 tasks.rules_fit，再在这里登记一行；不登记，下面的结构测试就红。
AGENT_ENTRIES = {
    ("bridge_commands.py", "model_command"): "rules_refusal",     # /model 主控 X、/model 主控 默认
    ("bridge_commands.py", "rules_refusal"): "rules_fit",         # 主控聊天那一份
    ("bridge_commands.py", "dispatch_one"): "task_agent_unfit",   # 派活点名或选出别家：建好任务、挂上成员以后的那条记录
    ("tasks_env.py", "task_agent_unfit"): "rules_fit",
    ("bridge_watch.py", "agents_command"): "rules_refusal",       # /agents use X
    ("bridge_watch.py", "startup_check"): "rules_fit",            # 启动体检：在用的主控、在岗成员
    ("bridge_turns.py", "run_agent_once"): "rules_fit",           # 主控每一轮开工
    ("bridge_turns.py", "zero_agent_turn"): "zero_turn",           # 复盘、旁听的零工具单轮：开工、核对都在 agents.zero_turn 里（#163 起两边共用）
    ("agents.py", "zero_turn"): "rules_fit",                       # 零工具单轮开工前核对（同一份主控聊天的规则文件）
    ("tasks_lifecycle.py", "create"): "launch_refusal",                      # 建任务：定下来的智能体装不下规则文件就不建（别的入口的兜底；派活、触发器进来之前已经问过）
    ("tasks_env.py", "launch_refusal"): "rules_fit",                   # 建任务之前的核对：读的就是交给 create 的那份字段
    ("tasks_tree_ops.py", "redo_node"): "create",                           # 重做、开了工的换人：按重做建新节点，用的智能体是 create 定的，核对也在 create
    ("members_set.py", "set_model_owner"): "_rules_refusal",         # /model 成员名 智能体 模型
    ("members_add.py", "add"): "_rules_refusal",                     # member add --agent
    ("members_set.py", "set_"): "_rules_refusal",                    # member set --agent
    ("members_profile.py", "_rules_refusal"): "rules_fit",
    ("members_cli.py", "fire"): "rules_fit",                         # 触发器、定时、webhook、直达对话、PR 评审：建任务用的就是核对的那份字段，装不下就不建
    ("members_cli.py", "agent_block"): "rules_fit",
    ("scheduler.py", "fire"): "task_agent_unfit",                # 老定时任务直接建一条任务的那条
    ("tasks_run.py", "retier"): "switch_unfit",                  # /model 短名#N agy、task --do 换模型：带着范围换家，原因码在 agents.switch_unfit
    ("agents_avail.py", "switch_unfit"): "unfit",                      # 换家的能力原因（P1b MR5 的原因码）：边界照旧问 unfit，再看范围、shell 边界、续接
    ("tasks_quota.py", "to_agent"): "movable",                   # 额度不够挪给别家
    ("agents_avail.py", "movable"): "switch_unfit",                  # 额度挪这条的能力边界和 /model、失败交接同一条判定（P1b MR5）
    ("agents_routing.py", "pick"): "unfit",                              # 派活时选智能体
    ("agents_avail.py", "unfit"): "rules_fit",
    ("agents_agy_cls.py", "agy__write_ws"): "check",                     # 开工前最后一道：写真文件之前核对就是要写的那份（rules_size.check）
}
# 写了智能体、但不用核对的地方，写明为什么（结构测试认得这些位置；新位置不写进任何一张表就红）。
# 扫描器按规矩不点的：换成 Claude 的（hand_over、task_agent_unfit 里那一句）不算“用别家开工”；只查缺省智能体是谁的（agents.default_for）不开工，
# 它的结果在 run_agent_once、agents_command、startup_check 三处开工前都会核对。
AGENT_ENTRIES_EXEMPT = {
    ("tasks_tree_core.py", "create_need_root"): "需求根不是工作节点，没有成员、会话和智能体，也不开工；它只是建根时经 tasks.create 落库，工作节点自己的开工核对在 members.fire、tasks.create",
    ("tasks_tree_ops.py", "redo_root"): "重做的也是需求根，同 create_need_root：没有成员、会话和智能体，不开工，只是经 tasks.create 落库",
    ("tasks_lifecycle.py", "_agent_choice"): "只给要建的任务定用哪家（成员绑定的那家、点名的那家、按缺省链挑的一家），自己不开工；建任务的核对在 tasks.create（launch_refusal），没开工就换了人的任务开工前经 tasks_run._run、适配器开工那一道照常核对",
    ("agents.py", "default_task_choice"): "只给没指定智能体的任务按缺省链挑一家，不改已有任务的智能体；挑出来的那家装不下规则文件时系统选的许换，开工前 task_agent_unfit、交接链 hand_over 都经 may_switch_agent",
    ("members_widen.py", "_merge"): "批权限时原样带上成员现有的智能体，不选新的",
    ("members_profile.py", "_member_fields"): "只按成员档案拼派活的字段；派活在 dispatch_one 建好任务以后核对",
    ("members_mailbox.py", "lead_member"): "版本负责人是建完任务才挂上的，派活在 dispatch_one 建好任务以后核对；这个成员以后开工经 members.fire 核对",
    ("agent_updates.py", "_command"): "/agents use 只经 bridge_watch.agents_command 进来，核对在那里（command 先核版本记录读不读得出，再交给 _command）",
    ("bridge_turns.py", "ctrl_effective"): "只算这一轮该用谁；开工的核对在 run_agent_once",
    ("tasks_run.py", "parse_tier"): "只解析 /model 的参数",
}


def _writes_agent(n):
    """一个语法节点是不是在“写智能体”：建任务（带标题或整包字段）、给什么写 agent 字段（换成 Claude 的不算）、
    设主控的运行时、设缺省智能体、写成带名字和智能体的成员或任务记录。模块级（表、常量）不算，只有函数里的才算。"""
    if isinstance(n, ast.Call):
        fn, kws = n.func, [k.arg for k in n.keywords]
        name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else '')
        if name == 'create' and ('title' in kws or None in kws): return True                         # tasks.create(...)
        if name == 'update' and 'agent' in kws:
            v = n.keywords[kws.index('agent')].value
            if not (isinstance(v, ast.Constant) and v.value == 'claude'): return True
        if name in ('set_runtime', 'set_owner_default'): return True
    if isinstance(n, ast.Dict):
        keys = [k.value for k in n.keys if isinstance(k, ast.Constant)]
        if 'agent' in keys and 'name' in keys and not (isinstance(n.values[keys.index('agent')], ast.Constant) and n.values[keys.index('agent')].value == 'claude'): return True
    if isinstance(n, ast.Assign):
        return any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == 'agent'
                   and not (isinstance(n.value, ast.Constant) and n.value.value == 'claude') for t in n.targets)
    return False


def app_top_py(root=None):
    """app 顶层自己的 .py：真仓库只取 git 管的文件；root 是合成夹具时才按目录遍历。"""
    if root is None: return [p for p in repo_files('app') if p.parent == ROOT / 'app' and p.suffix == '.py']
    return sorted(root.glob('*.py'))


def scan_agent_sites(root=None):
    """app/*.py（或给的目录）：{(文件, 函数): 函数节点}（类里的记成 类.方法，嵌套函数归最外层）和 {(文件, 函数): [写智能体的行号…]}。"""
    funcs, sites = {}, {}
    for p in app_top_py(root):
        tree = ast.parse(p.read_text(encoding='utf-8'), str(p))
        def visit(node, cls, top):
            for ch in ast.iter_child_nodes(node):
                if isinstance(ch, ast.ClassDef): visit(ch, ch.name, top)
                elif isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    key = top or (p.name, f"{cls}.{ch.name}" if cls else ch.name)   # 嵌套函数归最外层那个
                    funcs.setdefault(key, ch); visit(ch, None, key)
                else:
                    if top and _writes_agent(ch): sites.setdefault(top, []).append(ch.lineno)
                    visit(ch, cls, top)
        visit(tree, None, None)
    return funcs, sites


def callees(fn):
    """函数里（含嵌套函数）调用了哪些名字：按属性名或函数名。"""
    out = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute):
                base = f.value.attr if isinstance(f.value, ast.Attribute) else (f.value.id if isinstance(f.value, ast.Name) else '')
                out.add(f.attr); out.add(f"{base}.{f.attr}")
            elif isinstance(f, ast.Name): out.add(f.id)
    return out


class AgentEntries(unittest.TestCase):
    """单一入口（结构测试）：所有“换智能体”或“用某家开工”的地方都调 tasks.rules_fit(agent, 开工时实际用的那一份数据)。
    入口在 AGENT_ENTRIES 里逐个登记，每个都得真的调它的核对函数；app/ 里新出现一个写智能体的函数，不登记（或在豁免表里写明为什么）就红。"""

    def test_every_registered_entry_really_calls_its_checker(self):
        funcs, _ = scan_agent_sites()
        for (f, fn), checker in sorted(AGENT_ENTRIES.items()):
            with self.subTest(entry=f"{f}::{fn}"):
                self.assertIn((f, fn), funcs, f'{f}::{fn} 不在了：改名或挪走了，登记要跟着改')
                self.assertIn(checker, callees(funcs[(f, fn)]), f'{f}::{fn} 没调 {checker}')
                if checker == 'check': self.assertEqual((f, fn), ("agents_agy_cls.py", "agy__write_ws"), '直接核字节只许开工前最后一道')
                elif checker != 'rules_fit': self.assertIn(checker, [k[1] for k in AGENT_ENTRIES], f'{checker} 自己也得登记，最后靠 rules_fit')
        self.assertEqual(AGENT_ENTRIES[("tasks_env.py", "task_agent_unfit")], "rules_fit")

    def test_new_agent_writing_site_is_red_until_registered(self):
        _, sites = scan_agent_sites()
        unregistered = sorted(k for k in sites if k not in AGENT_ENTRIES and k not in AGENT_ENTRIES_EXEMPT)
        self.assertEqual(unregistered, [], '这些函数会换智能体或用某家开工，没在 AGENT_ENTRIES 里登记：'
                         + "、".join(f"{f}::{fn}（第 {'、'.join(map(str, sorted(set(sites[(f, fn)]))))} 行）" for f, fn in unregistered)
                         + '。让它调 tasks.rules_fit(agent, 开工时实际用的那一份数据)，再把 (文件, 函数) 加进 AGENT_ENTRIES；确实不用核对的写进 AGENT_ENTRIES_EXEMPT 并写明为什么。')
        stale = sorted(k for k in AGENT_ENTRIES_EXEMPT if k not in sites)   # 豁免的都是写智能体的位置；登记的还有只核对、不写的（核对函数、包了一层的入口）
        self.assertEqual(stale, [], '豁免表里登记着、却已经不写智能体了：' + "、".join(f"{f}::{fn}" for f, fn in stale) + '。删掉这一行，别让豁免表变旧。')
        self.assertEqual(len(sites), len(set(sites)))

    def test_registry_count_is_pinned(self):
        """登记表的条数钉住：报告、文档里写的数跟这里对得上（复审时作者报 21 条、实际 20 条）。"""
        self.assertEqual(len(AGENT_ENTRIES), 26, '入口登记表的条数变了：改了这里就同步改报告和文档里写的数')
        self.assertEqual(len(set(AGENT_ENTRIES)), len(AGENT_ENTRIES))

    def test_check_and_start_read_one_launch_input(self):
        """核对和开工读的是同一个“开工输入”。任务那一份的正文只许两处拼：tasks.rules_fit（开工前核对）和 tasks._task_rules（开工写文件），
        两处都只收 tasks.task_rules_input(t) 的结果；开工（rules_for_task）只收任务记录本身，没有一项项传 project、role、member 的拼法。"""
        funcs, _ = scan_agent_sites()
        def call_name(fn):
            if isinstance(fn, ast.Name): return fn.id
            return fn.attr if isinstance(fn, ast.Attribute) else ''
        built = [((f, fn), n) for (f, fn), node in funcs.items() for n in ast.walk(node)
                 if isinstance(n, ast.Call) and call_name(n.func) == 'task_text']
        self.assertEqual(sorted(k for k, _ in built), [("tasks_env.py", "_task_rules"), ("tasks_env.py", "rules_fit")], '任务那一份的正文只许这两处拼：核对一处、开工一处')
        for where, n in built:
            self.assertEqual((len(n.args), len(n.keywords)), (1, 0), f'{where}：只收 task_rules_input(t) 的结果')
            a = n.args[0]
            self.assertIsInstance(a, ast.Starred, f'{where}：原样展开 task_rules_input(t) 的结果')
            self.assertIsInstance(a.value, ast.Call)
            self.assertEqual((call_name(a.value.func), len(a.value.args), len(a.value.keywords)), ('task_rules_input', 1, 0), f'{where}：开工输入只从 task_rules_input 取')
        starts = [n for node in funcs.values() for n in ast.walk(node)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'rules_for_task']
        self.assertTrue(starts, '开工处（各适配器、任务命令、沙箱）都经 rules_for_task')
        for n in starts: self.assertEqual((len(n.args), len(n.keywords)), (1, 0), '开工只收任务记录本身，不一项项传')
        for n in [n for node in funcs.values() for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'rules_for']:
            role = [k for k in n.keywords if k.arg == 'role']
            ok = (not n.args and not n.keywords) or (not n.args and len(n.keywords) == 1 and len(role) == 1
                                                     and isinstance(role[0].value, ast.Constant) and role[0].value.value == '主控')
            self.assertTrue(ok, '主控聊天那一份只许 rules_for() 或 rules_for(role="主控")；不给按项拼任务的数据（kind="task" 的旧写法也不许再用）')

    def test_switching_agents_asks_one_function(self):
        """换不换家只问 tasks.may_switch_agent：开工前换人接手（task_agent_unfit）和跑到一半换人（hand_over）都得先问它，谁也不自己定。"""
        funcs, _ = scan_agent_sites()
        for rel, name in (('tasks_env.py', 'task_agent_unfit'), ('tasks_tree_ops.py', 'hand_over')):
            calls = set()
            for n in ast.walk(funcs[(rel, name)]):
                if not isinstance(n, ast.Call): continue
                if isinstance(n.func, ast.Name): calls.add(n.func.id)
                elif isinstance(n.func, ast.Attribute): calls.add(n.func.attr)
            self.assertIn('may_switch_agent', calls, f'{rel}::{name} 换智能体之前没问 may_switch_agent')
        self.assertIn(('tasks_env.py', 'may_switch_agent'), funcs)

    def test_rules_fit_is_called_with_the_data_itself(self):
        """app/ 里调核对只许 tasks.rules_fit(agent)（主控聊天）或 tasks.rules_fit(agent, 那份数据)：不一个个传 project、role、member，免得漏掉哪一样。"""
        bad = []
        for p in app_top_py():
            for n in ast.walk(ast.parse(p.read_text(encoding='utf-8'), str(p))):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'rules_fit':
                    if n.keywords or not 1 <= len(n.args) <= 2: bad.append(f"{p.name} 第 {n.lineno} 行")
        self.assertEqual(bad, [], 'rules_fit 只认 (agent) 或 (agent, 数据)：' + "、".join(bad))

    def test_scanner_catches_a_new_entry_and_ignores_noise(self):
        """扫描器自测：模块级的表、换成 Claude 的不算；整包字段建任务、给字段写智能体、嵌套函数里的都算，嵌套的归最外层函数。"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'x.py').write_text("TABLE = {'name': 'x', 'agent': 'a'}\n"                                  # 模块级的表：不算
                                          "def claude_only():\n    tk.update(1, agent='claude')\n"                      # 换成 Claude：不算
                                          "def by_fields(**kw):\n    tk.create(**kw)\n"                                 # 整包字段建任务：算
                                          "def assigns():\n    ch = {}\n    ch['agent'] = ag\n"                       # 给字段写智能体：算
                                          "def nested():\n    def inner():\n        tk.set_runtime('ctrl', agent='agy')\n", encoding='utf-8')   # 嵌套函数里的，归最外层
            funcs, sites = scan_agent_sites(Path(d))
        self.assertEqual(sorted(sites), [("x.py", "assigns"), ("x.py", "by_fields"), ("x.py", "nested")])
        self.assertEqual(sorted(k[1] for k in funcs), ['assigns', 'by_fields', 'claude_only', 'nested'])   # 嵌套的 inner 不单算
        self.assertEqual(callees(funcs[("x.py", "nested")]) & {"set_runtime"}, {"set_runtime"})   # 嵌套里的调用也算这个函数的


if __name__ == '__main__':
    unittest.main()
