"""工作流可以换（3.22）：主负责人怎么干活的正文和检查来自 team.workflow 指的 skill，不写用内置的“版本负责人”。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。内置工作流本身的规矩见 test_one_lead、test_team
"""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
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
        self.e = A.Inst(self, lambda c: c.__setitem__('team', ({'workflow': wf} if wf else {})))
        self.e.open_gate(workflow=wf or '内置')   # 5.0：闸门按项目开
        self.b, self.t = self.e.b, self.e.t; self.wrap_lead()
        self.seed = self.e.task(status='done'); self.t.update(self.seed['id'], posted=99)

    def lead(self, *replies):
        self.e.streams.clear(); self.layers(['[转交] proj 做'], list(replies)); self.say('开工')
        return '\n'.join(p for p in self.lead_prompts() if '[服务回执]' in p)

    def first_pm_prompt(self):
        """主负责人那个任务的开工提示（5.0：工作流正文跟着主负责人的任务走，不再有项目经理会话）。"""
        self.lead('[不回]'); m = self.t.members.lead_of(self.t._me(), 'proj')
        t = [x for x in self.t.all_tasks() if x.get('member') == m['name']][0]
        return self.t.first_prompt(self.t.load(t['id']), 'origin/main')


class Builtin(Flow):
    def test_builtin_body_follows_the_interface(self):
        p = self.first_pm_prompt()
        self.assertIn('## 工作流：版本负责人', p); self.assertIn('接到新活，按顺序做', p)
        self.assertLess(p.index('这是后台任务'), p.index('## 工作流：版本负责人'))   # 服务的话在前，工作流在后（接口在 docs-agent，tasks.py docs 读）
        self.assertNotIn('MINI-WORKFLOW-BODY', p)

    def test_builtin_checks_still_on(self):
        self.assertIn('没写版本', self.lead(NOVER))
        r = self.lead(NOVER.replace('就改一个按钮', '版本: 1.0\n就改一个按钮') + bare(self.e.repo, '改按钮'))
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
        self.assertIn('这是后台任务', p)   # 服务写给任务的话照旧带着

    def test_builtin_checks_off(self):
        self.assertEqual(self.lead(NOVER + bare(self.e.repo, '改按钮')), '')   # 没写版本、任务书没那几段，都放行
        self.assertEqual(self.by('改按钮')['status'] in ('approved', 'running', 'pending', 'waiting', 'done'), True)

    def test_bot_checks_stay(self):
        self.assertIn('不在方案', self.lead(NOVER + bare(self.e.repo, '改别的')))
        self.assertIn('没写“文件:”', self.lead(NOVER.replace('改按钮', '改按钮二') + bare(self.e.repo, '改按钮二', files='', plan='改按钮二')))
        self.assertIn('没写 --plan', self.lead(bare(self.e.repo, '改按钮', plan='')))

    def test_bot_sessions_cannot_edit_it(self):
        with open(os.path.join(self.e.inst, 'claude-settings.json')) as f: deny = json.load(f)['permissions']['deny']
        self.assertIn(f'Edit(/{self.skill}/**)', deny)   # 绝对路径按 Claude Code 的写法是 //开头


class Missing(Flow):
    """装好以后 skill 被挪走了：主负责人照样干活，说明里写明读不到。"""
    WF = '{skill}'

    def test_says_it_is_missing_and_keeps_working(self):
        self.e.open_gate(workflow='/nonexistent/workflow-skill')   # 5.0：工作流是项目的设置
        p = self.first_pm_prompt()
        self.assertIn('读不到工作流', p); self.assertNotIn('接到新活，按顺序做', p)
        self.assertEqual(self.lead(NOVER + bare(self.e.repo, '改按钮')), '')


class Guards(Flow):
    WF = '{skill}'

    def hook(self, path, private):
        env = dict(self.e.env, FCB_CONFIG=os.path.join(self.e.inst, 'config.json'), FCB_PRIVATE='1' if private else '0')
        inp = json.dumps({'tool_name': 'Edit', 'tool_input': {'file_path': path, 'old_string': 'a', 'new_string': 'b'}})
        return subprocess.run([sys.executable, os.path.join(self.e.inst, 'hooks', 'private_guard.py')], input=inp, capture_output=True, text=True, env=env).returncode

    def test_hook_blocks_edits_to_the_skill_even_in_owner_dm(self):
        f = os.path.join(self.skill, 'SKILL.md')
        self.assertEqual((self.hook(f, False), self.hook(f, True)), (2, 2))
        self.assertEqual(self.hook(os.path.join(self.e.work, 'proj', 'x.py'), False), 0)   # 别的文件不管

    def test_scaffold_refuses_a_missing_skill(self):
        cf = os.path.join(self.e.inst, 'config.json')
        with open(cf, encoding='utf-8') as f: cfg = json.load(f)
        cfg['team']['workflow'] = '/nonexistent/workflow-skill'
        with open(cf, 'w', encoding='utf-8') as f: json.dump(cfg, f, ensure_ascii=False)
        r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), str(self.e.inst), '--no-npm'], capture_output=True, text=True, env=self.e.env)
        self.assertNotEqual(r.returncode, 0); self.assertIn('team.workflow', r.stdout + r.stderr)

    def test_review_rounds_and_shipped_versions_not_checked(self):
        tm, c = self.b.team, self.b.TEAM
        self.assertEqual(self.lead("[方案] 推广\n版本: 1.0\n任务:\n- 文档 | docs |\n- 评审 | | 文档\n- 评审二 | | 文档\n- 评审三 | | 文档\n[/方案]\n"), '')
        two = [{'id': 90 + i, 'project': 'proj', 'plan': '推广', 'role': '评审', 'title': f'评审{i}', 'status': 'done'} for i in range(2)]
        tk = mock.Mock(all_tasks=lambda: two, resolve=lambda s, pool=None: (None, []), ACTIVE=self.t.ACTIVE)
        d = {'plan': '推广', 'title': '评审三', 'role': '评审', 'deps': []}
        self.assertEqual(tm.gate(tk, 'proj', dict(d), c), '')
        self.assertIn('评审过 2 轮', tm.gate(tk, 'proj', dict(d), dict(c, workflow='')))   # 换回内置的就拦
        with mock.patch.object(tm, 'shipped', lambda repo, v: '版本 1.0 已经发过'), mock.patch.object(tm, 'plan_open', lambda *a: True):
            dev = {'plan': '推广', 'title': '文档', 'role': '开发', 'files': ['docs'], 'verify': 'true', 'repo': str(self.e.repo), 'deps': []}
            self.assertEqual(tm.gate(tk, 'proj', dict(dev), c), '')
            self.assertIn('已经发过', tm.gate(tk, 'proj', dict(dev), dict(c, workflow='')))


class OnlyTheLead(Flow):
    """5.0：工作流正文只跟项目主负责人的任务走；下级和没挂成员的任务只听上级的任务书。取代 3.22 的“老项目经理.md 原样用”（角色文件和项目经理会话都没了）。"""

    def test_other_tasks_do_not_carry_it(self):
        self.assertNotIn('## 工作流', self.t.first_prompt(self.t.load(self.seed['id']), 'origin/main'))   # 没挂成员的任务
        sub = self.e.task(title='下级活', thing='下级', member='临时-x-1', status='approved')
        self.assertNotIn('## 工作流', self.t.first_prompt(self.t.load(sub['id']), 'origin/main'))        # 挂在别的成员名下的
        self.assertIn('## 工作流：版本负责人', self.first_pm_prompt())                                      # 主负责人的任务带

    def test_plan_task_the_lead_dispatched_does_not_carry_it(self):
        """主负责人派出去的方案任务（挂在它名下）只听任务书，不重复带一遍工作流正文。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        t = self.e.task(title='甲', thing='主线', plan='整改', member=m['name'], status='approved')
        self.assertNotIn('## 工作流', self.t.first_prompt(self.t.load(t['id']), 'origin/main'))


class NoGateNoBody(unittest.TestCase):
    """项目没设 workflow（默认）：不设闸门，也不带工作流正文，负责人自己定怎么干。"""

    def test_default_project_has_no_workflow_section(self):
        e = A.Inst(self)
        m = e.t.members.lead_of(e.t._me(), 'proj')
        t = e.task(title='x', thing='x', member=m['name'], status='approved')
        self.assertNotIn('## 工作流', e.t.first_prompt(e.t.load(t['id']), 'origin/main'))


if __name__ == '__main__':
    unittest.main()
