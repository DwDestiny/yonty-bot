"""工作流可以换（3.22）：项目经理的接口在 roles/项目经理.md，怎么干活的正文和检查来自 team.workflow 指的 skill，不写用内置的“版本负责人”。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的），team.strict 打开
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。内置工作流本身的规矩见 test_one_lead、test_team
"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A
import test_team as TT
from test_team import block

MINI = "---\nname: 极简\ndescription: 一个任务做完\n---\n\n派一个负责人做完就行，评审看一遍。MINI-WORKFLOW-BODY\n"
NOVER = "[方案] 改按钮\n就改一个按钮\n任务:\n- 改按钮 | src/a |\n[/方案]\n"


def bare(repo, title, files='src/a', plan='改按钮'):
    """没有“已核实、边界、验收、交回”几段的派活。"""
    return f"[派活]\n仓库: {repo}\n" + (f"方案: {plan}\n" if plan else '') + f"标题: {title}\n" + (f"文件: {files}\n" if files else '') + "角色: 开发\n验证: true\n任务书:\n改一下\n[/派活]\n"


class Flow(TT.Base):
    WF = None   # None：不写 team.workflow；字符串：写成这个

    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.skill = os.path.join(d.name, 'mine')
        os.makedirs(self.skill)
        with open(os.path.join(self.skill, 'SKILL.md'), 'w', encoding='utf-8') as f: f.write(MINI)
        wf = self.WF.replace('{skill}', self.skill) if self.WF else None
        self.e = A.Inst(self, lambda c: c.__setitem__('team', {'strict': True, **({'workflow': wf} if wf else {})}))
        self.b, self.t = self.e.b, self.e.t
        self.seed = self.e.task(status='done'); self.t.update(self.seed['id'], posted=99)

    def pm(self, *replies):
        self.e.streams.clear(); self.layers(['[转交] proj 做'], list(replies)); self.say('开工')
        return '\n'.join(p for p in self.pm_prompts() if '[服务回执]' in p)

    def first_pm_prompt(self):
        self.pm('[不回]'); return self.pm_prompts()[0]


class Builtin(Flow):
    def test_builtin_body_follows_the_interface(self):
        p = self.first_pm_prompt()
        self.assertIn('## 工作流：版本负责人', p); self.assertIn('接到新活，按顺序做', p)
        self.assertLess(p.index('方案写法'), p.index('## 工作流：版本负责人'))   # 接口在前，工作流在后
        self.assertNotIn('MINI-WORKFLOW-BODY', p)

    def test_builtin_checks_still_on(self):
        self.assertIn('没写版本', self.pm(NOVER))
        r = self.pm(NOVER.replace('就改一个按钮', '版本: 1.0\n就改一个按钮') + bare(self.e.repo, '改按钮'))
        self.assertIn('任务书缺', r)

    def test_release_carries_the_builtin(self):
        f = os.path.join(self.e.inst, 'workflows', '版本负责人', 'SKILL.md')
        self.assertTrue(os.path.isfile(f)); self.assertIn('releases', os.path.realpath(f))


class Custom(Flow):
    WF = '{skill}'

    def test_own_body_replaces_the_builtin(self):
        p = self.first_pm_prompt()
        self.assertIn('## 工作流：极简', p); self.assertIn('MINI-WORKFLOW-BODY', p)
        self.assertNotIn('接到新活，按顺序做', p)
        self.assertIn('方案写法', p)   # 接口照旧带着

    def test_builtin_checks_off(self):
        self.assertEqual(self.pm(NOVER + bare(self.e.repo, '改按钮')), '')   # 没写版本、任务书没那几段，都放行
        self.assertEqual(self.by('改按钮')['status'] in ('approved', 'running', 'pending', 'waiting', 'done'), True)

    def test_bot_checks_stay(self):
        self.assertIn('不在方案', self.pm(NOVER + bare(self.e.repo, '改别的')))
        self.assertIn('没写“文件:”', self.pm(NOVER.replace('改按钮', '改按钮二') + bare(self.e.repo, '改按钮二', files='', plan='改按钮二')))
        self.assertIn('没写“方案:”', self.pm(bare(self.e.repo, '改按钮', plan='')))

    def test_bot_sessions_cannot_edit_it(self):
        with open(os.path.join(self.e.inst, 'claude-settings.json')) as f: deny = json.load(f)['permissions']['deny']
        self.assertIn(f'Edit(/{self.skill}/**)', deny)   # 绝对路径按 Claude Code 的写法是 //开头


class Missing(Flow):
    WF = '/nonexistent/workflow-skill'

    def test_says_it_is_missing_and_keeps_working(self):
        p = self.first_pm_prompt()
        self.assertIn('读不到工作流', p); self.assertNotIn('接到新活，按顺序做', p)
        self.assertEqual(self.pm(NOVER + bare(self.e.repo, '改按钮')), '')


class OldRole(Flow):
    """3.22 以前主人改过的项目经理.md 没有“工作流: 另读”：照原样用，不再接内置工作流，内置的检查照开。"""

    def setUp(self):
        super().setUp()
        f = os.path.join(self.e.inst, 'roles', '项目经理.md')
        with open(f, 'w', encoding='utf-8') as fh: fh.write('---\n名称: 项目经理\n---\n我自己的整套规矩 OLD-ROLE\n')

    def test_old_role_used_as_is(self):
        p = self.first_pm_prompt()
        self.assertIn('OLD-ROLE', p); self.assertNotIn('## 工作流：', p)
        self.assertIn('没写版本', self.pm(NOVER))


if __name__ == '__main__':
    unittest.main()
