"""英文实例里智能体读的说明书是英文（5.8.0）：各目录下的 en/ 放同名英文件，读的地方按实例语言选（选法只有 wfpath.doc_path 一处）；
英文实例 tasks.py docs 列主题给英文名，正文按英文名和中文篇名都读得到；系统提示（准则、总览、守则、共享节、主题清单、角色模板、内置工作流）里没有中文，
只剩程序认的词（代码里的命令参数、方括号里的标记词、任务书几段的头）；没有英文件的篇退回中文原件；英文规则文件每家智能体都装得下。
中文实例一个字节不变，由原有测试守着（tests.test_members 的 DocsTest、tests.test_rules_layers、tests.test_workflow）。

Input:  test_accept_flow 的临时实例，config.json 的 language 写 en（Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / 'app'
CJK = re.compile(r'[㐀-䶿一-鿿豈-﫿]')   # 和 tests.test_i18n_static 同一个范围


def chinese_left(text, names=()):
    """去掉代码块、行内代码和方括号里的标记词、以及 names 里的文件名以后还剩的中文：这些位置放的是程序认的词、命令参数和文件名，原样留中文。"""
    for n in names: text = text.replace(n, " ")
    t = re.sub(r"```.*?```", "", text, flags=re.S)
    t = re.sub(r"`[^`\n]*`", "", t)
    return CJK.findall(re.sub(r"\[[^\]\n]*\]", "", t))


def read(p): return Path(p).read_text(encoding='utf-8')


class _Shim:
    """A.Inst 要的最小测试对象：整个类共用一个实例，清理函数攒到类结束再倒着跑。"""
    def __init__(self): self._cleanups = []
    def addCleanup(self, fn, *a, **kw): self._cleanups.append((fn, a, kw))
    def assertEqual(self, got, want, *a, **kw): assert got == want, (got, want, a)
    def run_cleanups(self):
        for fn, a, kw in reversed(self._cleanups):
            try: fn(*a, **kw)
            except Exception: pass


class EnglishInstance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shim = _Shim()   # 名字用 ASCII：系统提示里的 {{OWNER}}、{{NAME}} 换成实例配置里的名字
        cls.e = A.Inst(cls.shim, cfg_patch=lambda cfg: cfg.update(language='en', name='Robin', owner_name='Alex'))
        cls.addClassCleanup(cls.shim.run_cleanups)
        cls.t = cls.e.t

    def docs(self, what=''): return self.t.members.docs(self.t._me(), what)

    def test_docs_list_and_bodies_are_english(self):
        out = self.docs()
        self.assertEqual(chinese_left(out), [], out)
        listed = out.split('\n')[0]
        # 飞书任务的英文名不带渠道名：app/ 里 feishu、wecom 的字面量数有棘轮（tests.test_channel_name_ratchet），只许减
        for name in ('coordinator', 'members', 'assign', 'triggers', 'permissions', 'agents', 'lines', 'projects', 'overview', 'release lead', 'task sync'):
            self.assertIn(name, listed, name)
        self.assertNotIn('总览', listed); self.assertNotIn('主控', listed)
        body = self.docs('members')
        self.assertEqual(chinese_left(body), [], body)
        self.assertEqual(body, read(self.e.inst / 'docs-agent' / 'en' / '成员.md').strip())
        self.assertEqual(self.docs('成员'), body)   # 中文篇名照样读得到
        self.assertEqual(self.docs('controller'), self.docs('coordinator'))   # 协议词表里的英文别名
        self.assertIn('owner', self.docs('permissions'))

    def test_missing_english_file_falls_back_to_chinese_original(self):
        p = self.e.inst / 'docs-agent' / 'en' / '权限.md'; keep = p.read_bytes(); p.unlink()
        try:
            body = self.docs('permissions')
            self.assertEqual(body, read(APP / 'docs-agent' / '权限.md').strip())
            self.assertIn('主人批', body)
            self.assertNotIn('permissions', self.docs().split('\n')[0])   # 没有英文件的篇，列主题时写中文篇名
            self.assertIn('权限', self.docs().split('\n')[0])
        finally: p.write_bytes(keep)
        self.assertEqual(self.docs('permissions'), read(APP / 'docs-agent' / 'en' / '权限.md').strip())
        p = self.e.inst / 'docs-agent' / 'en' / '准则.md'; keep = p.read_bytes(); p.unlink()
        try:
            self.assertIn('# 系统准则', self.t.charter())   # 准则的英文件没了：系统提示带中文原件
        finally: p.write_bytes(keep)
        self.assertTrue(self.t.charter().startswith('# System rules'))

    def test_system_prompts_have_no_chinese(self):
        chat = self.t.chat_text()
        self.assertEqual(chinese_left(chat), [], chat)
        self.assertTrue(chat.startswith('# System rules'))
        self.assertIn('# Yonty Bot product docs', chat)
        self.assertIn('Always reply to people in English. If someone writes to you in another language, reply in that language.', chat)
        task = self.t.task_text('proj', '')
        self.assertEqual(chinese_left(task), [], task)
        self.assertLess(task.index('## Safety baseline'), task.index('## Product docs'))   # 共享节：硬规矩的英文标题认得出，排在清单前面
        listed = self.t.skill_list()
        self.assertLessEqual(len(listed.encode()), 600, listed)
        self.assertIn('- overview: ', listed); self.assertIn('- project lead reference: ', listed); self.assertNotIn('- 主控：', listed)
        roles = self.t.roles()   # 角色模板：名字还是中文（命令里写的就是它），正文是英文
        self.assertEqual(sorted(roles), sorted(['产品', '开发', '排查', '杂活', '评审', '需求', '验收']))
        for name, role in roles.items(): self.assertEqual(chinese_left(role['body']), [], name)
        self.assertEqual(roles['评审']['model'], 'opus'); self.assertEqual(roles['评审']['deny'], ['Edit', 'Write', 'NotebookEdit']); self.assertFalse(roles['评审']['resume'])

    def test_english_rules_fit_every_agent_and_hard_rules_lead(self):
        rs, ag = self.t.rules_size, self.t.agents
        text, rules = read(self.t.rules_for()), read(self.t.RULES)
        self.assertEqual(chinese_left(rules), [], rules)
        self.assertNotIn('{{', rules)   # 模板里的占位全部换掉
        self.assertEqual(rs.check(text, rules, ag.Agy), '')
        for n, cls in ag.AGENTS.items(): self.assertLessEqual(rs.size(text, cls), rs.TEMPLATE_MAX, n)
        heads = [h for h, _ in rs.split_rules(text) if h]
        first = heads.index('Who you are')   # 守则的第一节（身份）留在原位
        self.assertEqual(heads.index('Material and instructions'), 0)   # 准则、总览在最前
        self.assertLess(heads.index('Reporting'), heads.index('Four layers')); self.assertLess(heads.index('Four layers'), first)   # 准则的节、总览的节、守则
        self.assertTrue(rs.is_hard('Safety baseline') and rs.is_hard('Red line: private matters stay private')); self.assertFalse(rs.is_hard('How to reply'))
        self.assertEqual([i for i, h in enumerate(heads) if rs.is_hard(h)], [first + 1, first + 2], heads)   # 红线、安全底线紧随第一节
        self.assertTrue(rs.hard_within(text, ag.Agy))
        base = read(APP / 'rules' / 'en' / 'base.md')
        self.assertLessEqual(len(base.encode()), 12 * 1024)

    def test_builtin_workflow_reads_english_and_falls_back(self):
        b = self.e.b
        wf = b.team.workflow(b.TEAM, inst=str(self.e.inst), cfg=b.CFG)
        self.assertTrue(wf['body'].startswith('# Release lead (built-in workflow)'), wf['body'][:80])
        self.assertTrue(wf['path'].endswith(os.path.join('workflows', '版本负责人', 'en', 'SKILL.md')), wf['path'])
        self.assertEqual(chinese_left(wf['body']), [], wf['body'])
        p = self.e.inst / 'workflows' / '版本负责人' / 'en' / 'SKILL.md'; keep = p.read_bytes(); p.unlink()
        try:
            wf = b.team.workflow(b.TEAM, inst=str(self.e.inst), cfg=b.CFG)
            self.assertTrue(wf['body'].startswith('# 版本负责人（内置工作流）'), wf['body'][:80])
        finally: p.write_bytes(keep)

    def test_chinese_instance_reads_the_chinese_file_even_when_en_exists(self):
        wfpath = self.t.members.wfpath
        d = APP / 'docs-agent'
        self.assertEqual(wfpath.doc_path(d, '权限.md', {'language': 'zh'}), str(d / '权限.md'))
        self.assertEqual(wfpath.doc_path(d, '权限.md', {'language': 'en'}), str(d / 'en' / '权限.md'))
        self.assertEqual(wfpath.doc_path(d, '权限.md'), str(d / '权限.md'))   # 没给配置按中文


if __name__ == '__main__':
    unittest.main()
