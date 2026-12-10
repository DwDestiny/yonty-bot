"""工作流可以换（3.22）：主负责人怎么干活的正文和检查来自 team.workflow 指的 skill，不写用内置的“版本负责人”。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。内置工作流本身的规矩见 test_one_lead、test_team
"""
import ctypes, json, os, shutil, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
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
        self.assertIn('send --to 主人', p); self.assertNotIn('send --to 主控', p)   # 5.0：主负责人的话直达主人
        self.assertIn('已派出 N 件，等你定 M 件事', p); self.assertIn('不把“建议开任务”当结论交回', p)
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
        shutil.rmtree(self.skill)   # 设置时路径有效，装好以后被挪走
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

    def test_project_skill_gets_the_same_edit_protection(self):
        mine = os.path.join(self.e.work, 'project-wf'); os.makedirs(mine)
        f = os.path.join(mine, 'SKILL.md')
        with open(f, 'w', encoding='utf-8') as fh: fh.write(MINI)
        d = self.t.members.pload(self.t._me()); d['proj']['workflow'] = mine; self.t.members.psave(self.t._me(), d)
        self.assertEqual((self.hook(f, False), self.hook(f, True)), (2, 2))   # 钩子按 projects.json 现读

        r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), str(self.e.inst), '--no-npm'], capture_output=True, text=True, env=self.e.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(self.e.inst, 'claude-settings.json')) as fh: deny = json.load(fh)['permissions']['deny']
        self.assertIn(f'Edit(/{mine}/**)', deny)   # 权限拒绝表也护住项目自己设的路径

    def test_scaffold_missing_skill_is_generated_with_note(self):
        cf = os.path.join(self.e.inst, 'config.json')
        with open(cf, encoding='utf-8') as f: cfg = json.load(f)
        cfg['team']['workflow'] = '/nonexistent/workflow-skill'
        with open(cf, 'w', encoding='utf-8') as f: json.dump(cfg, f, ensure_ascii=False)
        r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), str(self.e.inst), '--no-npm'], capture_output=True, text=True, env=self.e.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.e.inst, 'claude-settings.json')))
        self.assertIn('team.workflow 读不了，按读不了处理', r.stdout)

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


class TeamDefault(Flow):
    """team.workflow 是项目没单独设时的缺省：项目没设照它开闸门，项目写“无”明确关掉。"""
    WF = '{skill}'

    def project_wf(self, mark):
        d = self.t.members.pload(self.t._me())
        if mark is None: d['proj'].pop('workflow', None)
        else: d['proj']['workflow'] = mark
        self.t.members.psave(self.t._me(), d)

    def test_project_unset_uses_team_default(self):
        self.project_wf(None)
        p = self.first_pm_prompt()
        self.assertIn('## 工作流：极简', p); self.assertIn('MINI-WORKFLOW-BODY', p)
        self.assertIsNotNone(self.b.team.gate_conf(self.t, 'proj', self.b.TEAM))

    def test_project_off_overrides_team_default(self):
        self.project_wf('无')
        p = self.first_pm_prompt()
        self.assertNotIn('## 工作流', p)
        self.assertIsNone(self.b.team.gate_conf(self.t, 'proj', self.b.TEAM))

    def test_project_builtin_overrides_team_custom(self):
        self.project_wf('内置')
        p = self.first_pm_prompt()
        self.assertIn('## 工作流：版本负责人', p); self.assertNotIn('MINI-WORKFLOW-BODY', p)


class UnsafePath(unittest.TestCase):
    def test_runtime_does_not_follow_a_symlinked_workflow(self):
        e = A.Inst(self)
        target = os.path.join(e.work, 'target.md')
        with open(target, 'w', encoding='utf-8') as f: f.write('SECRET-WORKFLOW')
        link = os.path.join(e.work, 'linked.md'); os.symlink(target, link)
        w = e.b.team.workflow({'workflow': link}, inst=str(e.inst), cfg=e.b.CFG)
        self.assertEqual(w['body'], '')
        self.assertIn('软链接', w.get('error', ''))


class ShapeMatrix(unittest.TestCase):
    """旧数据形状归一：缺键、null、空串、空白串、“默认”都是未设；只有“无”关闸门；“内置”和“版本负责人”是内置；其余是路径。"""

    def test_project_shape_times_team_default(self):
        e = A.Inst(self)
        t, tm = e.t, e.b.team
        def mk(name):
            d = os.path.join(e.work, name); os.makedirs(d)
            with open(os.path.join(d, 'SKILL.md'), 'w', encoding='utf-8') as f: f.write(MINI)
            return os.path.realpath(d)
        team_skill, project_skill = mk('team-wf'), mk('project-wf')
        shapes = [('missing', None, 'follow'), ('null', None, 'follow'), ('empty', '', 'follow'), ('blank', ' \t ', 'follow'), ('default', '默认', 'follow'),
                  ('off', '无', 'off'), ('builtin-word', '内置', 'builtin'), ('builtin-name', '版本负责人', 'builtin'), ('custom', project_skill, 'project')]
        teams = [('empty', '', 'off'), ('builtin', '内置', 'builtin'), ('custom', team_skill, 'team')]
        for team_name, team_wf, team_out in teams:
            for shape_name, shape_wf, shape_out in shapes:
                with self.subTest(team=team_name, shape=shape_name):
                    d = t.members.pload(t._me())
                    if shape_name == 'missing': d['proj'].pop('workflow', None)
                    else: d['proj']['workflow'] = shape_wf
                    t.members.psave(t._me(), d)
                    c = dict(e.b.TEAM, workflow=team_wf)
                    g = tm.gate_conf(t, 'proj', c)
                    want = team_out if shape_out == 'follow' else shape_out
                    if want == 'off':
                        self.assertIsNone(g)
                        continue
                    self.assertIsNotNone(g)
                    w = tm.workflow(g, inst=str(e.inst), cfg=e.b.CFG)
                    self.assertNotIn('error', w)
                    if want == 'builtin':
                        self.assertTrue(w['builtin']); self.assertIn('版本负责人', w['body'])
                    else:
                        want_path = project_skill if want == 'project' else team_skill
                        self.assertFalse(w['builtin']); self.assertEqual(g['workflow'], want_path)
                        self.assertIn('MINI-WORKFLOW-BODY', w['body'])


class NoGateNoBody(unittest.TestCase):
    """项目没设 workflow、实例也没写 team.workflow：不设闸门，也不带工作流正文，负责人自己定怎么干。"""

    def test_default_project_has_no_workflow_section(self):
        e = A.Inst(self)
        m = e.t.members.lead_of(e.t._me(), 'proj')
        t = e.task(title='x', thing='x', member=m['name'], status='approved')
        self.assertNotIn('## 工作流', e.t.first_prompt(e.t.load(t['id']), 'origin/main'))


class SecureRead(unittest.TestCase):
    """工作流正文的安全读取：legacy 路径、保存后换根、硬链接和换文件竞争都走运行时同一个入口。"""

    def setUp(self):
        self.e = A.Inst(self)
        self.t, self.tm = self.e.t, self.e.b.team

    def write_wf(self, path, body='---\nname: x\n---\n\nBENIGN-WORKFLOW\n'):
        os.makedirs(path)
        with open(os.path.join(path, 'SKILL.md'), 'w', encoding='utf-8') as f: f.write(body)
        return path

    def read_project(self, wf):
        d = self.t.members.pload(self.t._me()); d['proj']['workflow'] = wf; self.t.members.psave(self.t._me(), d)
        g = self.tm.gate_conf(self.t, 'proj', self.e.b.TEAM)
        self.assertIsNotNone(g)
        return self.tm.workflow(g, inst=str(self.e.inst), cfg=self.e.b.CFG)

    def test_legacy_symlink_and_middle_symlink_are_rejected(self):
        target = self.write_wf(os.path.join(self.e.work, 'real-wf'), 'LEGACY-SYMLINK-BODY')
        link = os.path.join(self.e.work, 'legacy-link'); os.symlink(target, link, target_is_directory=True)
        w = self.read_project(link)
        self.assertEqual(w['body'], ''); self.assertIn('软链接', w.get('error', '')); self.assertNotIn('LEGACY-SYMLINK-BODY', w['body'])

        middle = os.path.join(self.e.work, 'middle-link')
        os.symlink(self.e.work, middle, target_is_directory=True)
        w = self.read_project(os.path.join(middle, 'real-wf'))
        self.assertEqual(w['body'], ''); self.assertIn('软链接', w.get('error', ''))

    def test_forbidden_workflow_spellings_are_judged_by_opened_identity(self):
        wf = self.write_wf(os.path.join(self.e.work, 'secret', 'wf-spelling'), 'SPELLING-CANARY')
        cases = ['/' + wf, '//' + wf, wf.replace('/wf-spelling', '/./wf-spelling', 1), wf + '/']
        parent, leaf = os.path.dirname(wf), os.path.basename(wf)
        cases.append(parent + '/../' + leaf)
        for path in cases:
            with self.subTest(path=path):
                w = self.read_project(path)
                self.assertEqual(w['body'], '', (path, w))
                self.assertNotIn('SPELLING-CANARY', w['body'])

    def test_missing_workflow_inside_a_forbidden_zone_reports_the_zone(self):
        """禁区里不存在的路径：不管存不存在，先报禁区原因，不报不存在；禁区外不存在才报不存在。"""
        cred = os.path.join(self.e.work, 'credstore')   # 配成凭据路径，目录本身不存在
        self.e.b.CFG['credential_paths'] = list(self.e.b.CFG.get('credential_paths') or []) + [cred]
        cases = [(os.path.join(self.e.inst, 'state', 'nope'), '运行态'), (os.path.join(self.e.work, 'secret', 'nope'), '私密'),
                 (os.path.join(cred, 'nope'), '凭据'), ('//' + cred.lstrip(os.sep) + os.sep + 'nope', '凭据'), (os.path.join(cred, 'nope.md'), '凭据'),
                 ('/etc/yb-nope-%d-%x' % (os.getpid(), id(self)), '系统目录')]
        for path, word in cases:
            with self.subTest(path=path):
                w = self.read_project(path)
                self.assertEqual(w['body'], '', w); self.assertIn(word, w.get('error', ''), w); self.assertNotIn('不存在', w['error'])
        w = self.read_project(os.path.join(self.e.work, 'nope'))
        self.assertEqual(w['body'], ''); self.assertIn('不存在', w.get('error', ''))

    def test_read_fails_closed_when_the_real_path_cannot_be_confirmed(self):
        """拿不到句柄的真实路径（/proc 被盖掉，或被换成指向无害目录的假链接）：能用的自定义工作流也读不了，明说确认不了身份，不悄悄只按 inode 放行。"""
        wf = self.write_wf(os.path.join(self.e.work, 'plain-wf'), 'PLAIN-WF-BODY')
        self.assertEqual(self.read_project(wf)['body'], 'PLAIN-WF-BODY')
        real = os.readlink
        def masked(p, *a, **k):
            if str(p).startswith("/proc/self/fd/"): raise FileNotFoundError("/proc 被盖掉了")
            return real(p, *a, **k)
        def spoofed(p, *a, **k):
            return str(self.e.work) if str(p).startswith("/proc/self/fd/") else real(p, *a, **k)
        for fake in (masked, spoofed):
            with self.subTest(fake=fake.__name__), mock.patch.object(os, "readlink", fake):
                w = self.read_project(wf)
                self.assertEqual(w['body'], '', w); self.assertIn('没法确认文件身份', w['error'], w)

    def test_real_path_of_an_unlinked_object_is_rejected_and_a_literal_deleted_name_is_not(self):
        """fd_path 回头核对真实路径：读的过程中被删掉的对象（/proc 给的路径带“ (deleted)”）拒；名字里真带这串的活文件照常用。"""
        w = self.t._mod('wfpath'); fb = w._Forbid(str(self.e.inst), self.e.b.CFG)
        gone = os.path.join(self.e.work, 'gone.md'); fd = os.open(gone, os.O_RDONLY | os.O_CREAT, 0o644); self.addCleanup(os.close, fd)
        os.unlink(gone)
        with self.assertRaises(w.WorkflowError) as cm: w.fd_path(fd, gone, fb)
        self.assertIn('没法确认文件身份', str(cm.exception))
        alive = os.path.join(self.e.work, 'x (deleted).md')
        with open(alive, 'w', encoding='utf-8') as f: f.write('LITERAL-NAME-BODY')
        fd2 = os.open(alive, os.O_RDONLY | os.O_NOFOLLOW); self.addCleanup(os.close, fd2)
        self.assertEqual(w.fd_path(fd2, alive, fb), alive)
        os.rename(alive, alive + '.moved')   # 对象挪了位置：真实路径跟着对象走，不是原来那个写法
        self.assertEqual(w.fd_path(fd2, alive, fb), alive + '.moved')

    def test_root_replaced_by_a_symlink_after_saving_is_rejected(self):
        f = os.path.join(self.e.work, 'one.md')
        with open(f, 'w', encoding='utf-8') as x: x.write('ORIGINAL')
        ok, msg = self.t.members.set_switches(self.t._me(), 'proj', {'workflow': f})
        self.assertTrue(ok, msg)
        saved = self.t.members.pload(self.t._me())['proj']['workflow']
        self.assertTrue(os.path.isabs(saved)); self.assertNotIn('..', saved)
        os.unlink(f)
        target = os.path.join(self.e.work, 'swapped.md')
        with open(target, 'w', encoding='utf-8') as x: x.write('POSTSAVE-ROOT-SYMLINK-CANARY')
        os.symlink(target, f)
        w = self.read_project(saved)
        self.assertEqual(w['body'], ''); self.assertIn('软链接', w.get('error', ''))

        wf = self.write_wf(os.path.join(self.e.work, 'dir-wf'), 'ORIGINAL-DIR')
        ok, msg = self.t.members.set_switches(self.t._me(), 'proj', {'workflow': wf})
        self.assertTrue(ok, msg)
        saved = self.t.members.pload(self.t._me())['proj']['workflow']
        os.rename(wf, wf + '.moved'); os.symlink(wf + '.moved', wf, target_is_directory=True)
        w = self.read_project(saved)
        self.assertEqual(w['body'], ''); self.assertIn('软链接', w.get('error', ''))

    def test_hardlinks_to_private_and_credential_files_are_rejected(self):
        secret = os.path.join(self.e.work, 'secret', 'private.md')
        with open(secret, 'w', encoding='utf-8') as x: x.write('PRIVATE-HARDLINK-CANARY')
        link = os.path.join(self.e.work, 'private-link.md'); os.link(secret, link)
        w = self.read_project(link)
        self.assertEqual(w['body'], ''); self.assertIn('硬链接', w.get('error', '')); self.assertNotIn('PRIVATE-HARDLINK-CANARY', w['body'])

        cred_dir = os.path.join(self.e.work, 'credstore'); os.makedirs(cred_dir)
        cred = os.path.join(cred_dir, 'cred.md')
        with open(cred, 'w', encoding='utf-8') as x: x.write('CRED-HARDLINK-CANARY')
        self.e.b.CFG['credential_paths'] = list(self.e.b.CFG.get('credential_paths') or []) + [cred_dir]
        link2 = os.path.join(self.e.work, 'cred-link.md'); os.link(cred, link2)
        w = self.read_project(link2)
        self.assertEqual(w['body'], ''); self.assertIn('硬链接', w.get('error', '')); self.assertNotIn('CRED-HARDLINK-CANARY', w['body'])

    def test_oversize_workflow_is_rejected(self):
        wf = self.write_wf(os.path.join(self.e.work, 'large-wf'), 'x' * (256 * 1024 + 1))
        w = self.read_project(wf)
        self.assertEqual(w['body'], ''); self.assertIn('超过 256KB', w.get('error', ''))

    @unittest.skipUnless(hasattr(ctypes.CDLL(None, use_errno=True), 'renameat2'), '需要 renameat2')
    def test_rename_exchange_race_never_reads_the_decoy(self):
        wf = self.write_wf(os.path.join(self.e.work, 'race-wf'))
        f = os.path.join(wf, 'SKILL.md'); stage = os.path.join(wf, '.stage')
        secret = os.path.join(self.e.work, 'secret', 'race-secret.md')
        with open(secret, 'w', encoding='utf-8') as x: x.write('PRIVATE-CANARY-RACE')
        os.symlink(secret, stage)
        libc = ctypes.CDLL(None, use_errno=True)
        stop = []
        def flip():
            while not stop:
                libc.renameat2(-100, os.fsencode(f), -100, os.fsencode(stage), 2)
        th = threading.Thread(target=flip, daemon=True); th.start()
        err = benign = 0
        try:
            for i in range(1200):
                w = self.read_project(wf)
                body = w.get('body') or ''
                self.assertNotIn('PRIVATE-CANARY-RACE', body)
                if w.get('error'): err += 1
                else: benign += 1
                if err and benign and i > 80: break
        finally:
            stop.append(1); th.join(2)
        self.assertTrue(err, '竞争里应当撞到软链接并被拒绝')
        self.assertTrue(benign, '竞争里应当仍读到本来的正文')


    def test_runtime_symlink_error_gives_realpath_and_project_set_command(self):
        target = self.write_wf(os.path.join(self.e.work, 'real-wf-fix'))
        link = os.path.join(self.e.work, 'legacy-link-fix'); os.symlink(target, link, target_is_directory=True)
        w = self.read_project(link)
        err = w.get('error', '')
        self.assertEqual(w['body'], '')
        self.assertIn('这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：' + os.path.realpath(target), err)
        self.assertIn('tasks.py project --do set --project proj --workflow ' + os.path.realpath(target), err)

    def test_team_symlink_error_gives_config_key_fix(self):
        target = self.write_wf(os.path.join(self.e.work, 'team-real-wf'))
        link = os.path.join(self.e.work, 'team-link'); os.symlink(target, link, target_is_directory=True)
        w = self.tm.workflow(dict(self.e.b.TEAM, workflow=link), inst=str(self.e.inst), cfg=self.e.b.CFG)
        self.assertEqual(w['body'], '')
        self.assertIn('改成真实路径：' + os.path.realpath(target), w.get('error', ''))
        self.assertIn('把 config.json 的 team.workflow 改成 ' + os.path.realpath(target), w.get('error', ''))

    def test_fifo_is_rejected_within_one_second_as_file_and_skill_file(self):
        wfmod = self.tm.wfpath
        code = (
            'import importlib.util,sys\n'
            'sp=importlib.util.spec_from_file_location("wf",sys.argv[1]); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n'
            'try: m.read_secure(sys.argv[2],sys.argv[3],{})\n'
            'except Exception as e: print(type(e).__name__+": "+str(e))\n'
        )
        for name in ('fifo.md', 'fifo-wf/SKILL.md'):
            with self.subTest(name=name):
                f = os.path.join(self.e.work, name)
                os.makedirs(os.path.dirname(f), exist_ok=True); os.mkfifo(f)
                setting = os.path.dirname(f) if name.endswith('SKILL.md') else f
                r = subprocess.run([sys.executable, '-c', code, wfmod.__file__, setting, str(self.e.inst)], capture_output=True, text=True, timeout=1)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('不是文件', r.stdout + r.stderr)

    def test_nul_and_missing_platform_capabilities_are_controlled_workflow_errors(self):
        wfmod = self.tm.wfpath
        with self.assertRaises(wfmod.WorkflowError) as cm:
            wfmod.read_secure('bad\0path', str(self.e.inst), {})
        self.assertIn('这个平台读不了自定义工作流', str(cm.exception)); self.assertIn('NUL', str(cm.exception))

        had = os.O_NOFOLLOW
        try:
            delattr(os, 'O_NOFOLLOW')
            with self.assertRaises(wfmod.WorkflowError) as cm:
                wfmod.read_secure('x.md', str(self.e.inst), {})
            self.assertIn('这个平台读不了自定义工作流', str(cm.exception)); self.assertIn('O_NOFOLLOW', str(cm.exception))
        finally:
            os.O_NOFOLLOW = had

        real_open = os.open
        def no_dirfd(part, flags, *args, **kwargs):
            if 'dir_fd' in kwargs: raise NotImplementedError('dir_fd')
            return real_open(part, flags, *args, **kwargs)
        with mock.patch.object(os, 'open', no_dirfd):
            with self.assertRaises(wfmod.WorkflowError) as cm:
                wfmod.read_secure('x.md', str(self.e.inst), {})
        self.assertIn('这个平台读不了自定义工作流', str(cm.exception)); self.assertIn('dir_fd', str(cm.exception))

    def test_casefold_same_identity_is_rejected_with_fake_open_and_fstat(self):
        root = self.write_wf(os.path.join(self.e.work, 'CaseRoot', 'wf'), 'CASEFOLD-PRIVATE-CANARY')
        private_root = os.path.dirname(root)
        lower = os.path.join(self.e.work, 'caseroot', 'wf')
        cfg = dict(self.e.b.CFG); cfg['private'] = {'paths': [private_root]}
        real_open, real_fstat = os.open, os.fstat
        fstat_calls = []
        attempts = []
        def ci_open(part, flags, *args, **kwargs):
            try: return real_open(part, flags, *args, **kwargs)
            except FileNotFoundError:
                fd = kwargs.get('dir_fd')
                if fd is None or not isinstance(part, str): raise
                try: parent = os.readlink('/proc/self/fd/%d' % fd)
                except OSError: raise
                entries = os.listdir(parent); attempts.append((part, parent, entries))
                for name in entries:
                    if name != part and name.casefold() == part.casefold():
                        return real_open(name, flags, *args, **kwargs)
                raise
        def fake_fstat(fd):
            st = real_fstat(fd); fstat_calls.append((st.st_dev, st.st_ino)); return st
        with mock.patch.object(os, 'open', ci_open), mock.patch.object(os, 'fstat', fake_fstat):
            with self.assertRaises(self.tm.wfpath.WorkflowError) as cm:
                self.tm.wfpath.read_secure(lower, str(self.e.inst), cfg)
        self.assertIn('私密', str(cm.exception), (str(cm.exception), attempts, lower, private_root)); self.assertNotIn('CASEFOLD-PRIVATE-CANARY', str(cm.exception))
        self.assertTrue(fstat_calls)

    def test_bind_mount_same_identity_is_rejected_with_fake_open_and_fstat(self):
        private_root = os.path.join(self.e.work, 'BindSecret')
        private_wf = self.write_wf(os.path.join(private_root, 'wf'), 'BIND-PRIVATE-CANARY')
        view_root = os.path.join(self.e.work, 'InnocentBind')
        view_wf = self.write_wf(os.path.join(view_root, 'wf'), 'BIND-BENIGN-DECOY')
        cfg = dict(self.e.b.CFG); cfg['private'] = {'paths': [private_root]}
        real_open, real_fstat = os.open, os.fstat
        mapping = {
            os.path.realpath(view_root): os.stat(private_root),
            os.path.realpath(view_wf): os.stat(private_wf),
            os.path.realpath(os.path.join(view_wf, 'SKILL.md')): os.stat(os.path.join(private_wf, 'SKILL.md')),
        }
        def fake_open(part, flags, *args, **kwargs):
            return real_open(part, flags, *args, **kwargs)   # 打开走 innocent 名字；fstat 模拟同一文件身份
        def fake_fstat(fd):
            try: path = os.path.realpath(os.readlink('/proc/self/fd/%d' % fd))
            except OSError: path = ''
            return mapping.get(path) or real_fstat(fd)
        with mock.patch.object(os, 'open', fake_open), mock.patch.object(os, 'fstat', fake_fstat):
            with self.assertRaises(self.tm.wfpath.WorkflowError) as cm:
                self.tm.wfpath.read_secure(view_wf, str(self.e.inst), cfg)
        self.assertIn('私密', str(cm.exception)); self.assertNotIn('BIND-BENIGN-DECOY', str(cm.exception))

    def test_status_and_owner_alert_show_workflow_problem_once(self):
        target = self.write_wf(os.path.join(self.e.work, 'visible-real-wf'))
        link = os.path.join(self.e.work, 'visible-link'); os.symlink(target, link, target_is_directory=True)
        d = self.t.members.pload(self.t._me()); d['proj']['workflow'] = link; self.t.members.psave(self.t._me(), d)
        lines = self.e.b.workflow_problem_lines()
        self.assertTrue(any('项目 proj 的工作流读不了' in x for x in lines), lines)
        self.assertTrue(any('tasks.py project --do set --project proj --workflow ' + os.path.realpath(target) in x for x in lines), lines)
        self.assertIn('项目 proj 的工作流读不了', self.e.b.status_text({}))

        posts = []
        old = self.e.b.owner_say
        self.e.b.owner_say = lambda text: posts.append(text) or True
        try:
            self.e.b.workflow_watch(force=True)
            self.e.b.workflow_watch(force=True)
        finally:
            self.e.b.owner_say = old
        self.assertEqual(len(posts), 1)
        self.assertIn('工作流读不了', posts[0]); self.assertIn('tasks.py project --do set --project proj', posts[0])


class BadShapeClosed(unittest.TestCase):
    """非字符串 workflow：运行时、scaffold、private_guard 三处都按 projects.json 形状不对失败关闭。"""

    def test_non_string_shapes_are_closed_in_all_three_places(self):
        e = A.Inst(self)
        pj = os.path.join(e.inst, 'state', 'projects.json')
        original = Path(pj).read_text(encoding='utf-8')
        victim = os.path.join(e.work, 'victim.txt')
        shapes = [1, True, ['x'], {'x': 1}]
        try:
            for shape in shapes:
                with self.subTest(shape=shape):
                    d = json.loads(original); d['proj']['workflow'] = shape
                    Path(pj).write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')

                    g = e.b.team.gate_conf(e.t, 'proj', e.b.TEAM)
                    self.assertIsNotNone(g); self.assertIn('projects.json 形状不对', e.b.team.shape_error(g))
                    self.assertIn('projects.json 形状不对', e.b.team.gate(e.t, 'proj', {'title': 'x', 'plan': 'p'}, g))
                    err = e.b.team.register_plan(e.t, 'proj', '形状方案', '任务:\n- x', e.b.TEAM)
                    self.assertIn('projects.json 形状不对', err)

                    r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), str(e.inst), '--no-npm'], capture_output=True, text=True, env=e.env)
                    self.assertNotEqual(r.returncode, 0); self.assertIn('形状不对', r.stdout + r.stderr)

                    h = e.hook('private_guard.py', 'Edit', {'file_path': victim, 'old_string': 'a', 'new_string': 'b'})
                    self.assertEqual(h.returncode, 2); self.assertIn('形状不对', h.stderr)
        finally:
            Path(pj).write_text(original, encoding='utf-8')

    def test_corrupt_projects_json_is_closed_at_runtime(self):
        e = A.Inst(self)
        pj = Path(e.inst) / 'state' / 'projects.json'
        original = pj.read_text(encoding='utf-8')
        try:
            pj.write_text('{bad json', encoding='utf-8')
            g = e.b.team.gate_conf(e.t, 'proj', e.b.TEAM)
            self.assertIsNotNone(g); self.assertIn('projects.json 形状不对或损坏', e.b.team.shape_error(g))
            self.assertIn('projects.json 形状不对或损坏', e.b.team.gate(e.t, 'proj', {'title': 'x', 'plan': 'p'}, g))
        finally:
            pj.write_text(original, encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
