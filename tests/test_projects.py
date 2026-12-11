"""项目主负责人、成员档案和 5.0 升级迁移（5.0 S2）。

Input:  test_accept_flow 的临时实例（scaffold 生成；Claude、systemd、lark-cli 都是假的）；默认带一个主负责人“负责人”，lead=False 的不带
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path

ROOT_APP = Path(__file__).resolve().parents[1] / 'app'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_schedules as S  # noqa: E402


class Base(unittest.TestCase):
    lead = True

    def setUp(self):
        self.e = A.Inst(self, lead=self.lead)
        self.b, self.t = self.e.b, self.e.t
        self.M, self.me, self.repo = self.t.members, self.t._me(), str(self.e.repo)
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}

    def cmd(self, op, ctx=None, **req):
        return self.M.command(self.me, op, req, ctx or self.ctx)

    def add(self, name, **kw):
        kw.setdefault('intro', '测试成员'); kw.setdefault('objective', '把活做好')
        ok, msg = self.cmd('member', do='add', name=name, repo=self.repo, **kw)
        self.assertTrue(ok, msg)
        return self.M.get(self.me, name)

    def projects(self):
        return json.loads((self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8'))


class ProfileFieldsTest(Base):
    def test_add_needs_intro_and_objective(self):
        for kw, word in (({'objective': '目标'}, '--intro'), ({'intro': '介绍'}, '--objective')):
            ok, msg = self.cmd('member', do='add', name='Z', repo=self.repo, **kw)
            self.assertFalse(ok); self.assertIn(word, msg)
        self.assertIsNone(self.M.get(self.me, 'Z'))
        m = self.add('Amy', intro='', about='旧参数写的介绍', title='宣发', persona='爱用短句')   # --about 是 --intro 的别名
        self.assertEqual((m['intro'], m['goal'], m['title'], m['persona']), ('旧参数写的介绍', '把活做好', '宣发', '爱用短句'))
        # 线的目标（--goal）和成员的行为目标（--objective）是两回事
        m = self.add('Bob', line='文档', goal='把文档补全', objective='文档不过时')
        self.assertEqual(m['goal'], '文档不过时')
        self.assertEqual(self.M.line_get(self.me, self.repo, '文档')['goal'], '把文档补全')

    def test_set_fields_and_show(self):
        self.add('Amy')
        ok, msg = self.cmd('member', do='set', name='Amy', intro='新介绍', objective='新目标', title='编辑', persona='严谨')
        self.assertTrue(ok, msg)
        m = self.M.get(self.me, 'Amy')
        self.assertEqual((m['intro'], m['goal'], m['title'], m['persona']), ('新介绍', '新目标', '编辑', '严谨'))
        out = self.cmd('member', do='show', name='Amy')[1]
        for w in ('新介绍', '新目标', '编辑', '严谨', '上级 负责人'):
            self.assertIn(w, out)

    def test_profile_renders_and_is_stored_on_task(self):
        self.add('Amy', title='编辑', persona='爱用短句', intro='管稿子', objective='稿子没有机器味')
        self.add('Kid', parent='Amy')
        p = self.M.profile(self.me, 'Amy')
        for w in ('Amy', '编辑', '管稿子', '爱用短句', '稿子没有机器味', '上级：负责人', '下级：Kid'):
            self.assertIn(w, p)
        self.assertLess(len(p.encode()), 1300)
        for w in ('Claude', 'sonnet', 'opus', '说话风格'):
            self.assertNotIn(w, p)
        t = self.e.task(member='Amy', thing='成员-Amy', status='approved')
        self.assertEqual(t['profile'], p)
        self.add('Kid2', parent='Amy')   # 之后下级变了，这个任务的档案不变
        self.assertEqual(self.t.load(t['id'])['profile'], p)
        sys_prompt = Path(self.t.rules_for_task(self.t.load(t['id']))).read_text(encoding='utf-8')   # 成员任务的系统提示带着这份档案
        self.assertIn(p, sys_prompt); self.assertNotIn('Kid2', sys_prompt)

    def test_listing_marks_goal_todo(self):
        self.add('Amy')
        self.M.set_(self.me, {'name': 'Amy', 'objective': self.M.GOAL_TODO}, self.ctx)
        self.assertIn('目标待补', self.cmd('member', do='list')[1])


class ParentTest(Base):
    def test_default_parent_is_lead_and_owner_only_for_lead(self):
        self.assertEqual(self.M.get(self.me, '负责人')['parent'], '主人')
        self.assertEqual(self.add('Amy')['parent'], '负责人')
        ok, msg = self.cmd('member', do='add', name='Z', repo=self.repo, intro='x', objective='y', parent='主人')
        self.assertFalse(ok); self.assertIn('已经有主负责人', msg)
        ok, msg = self.cmd('member', do='add', name='Z', repo=self.repo, intro='x', objective='y', parent='没有这人')
        self.assertFalse(ok); self.assertIn('没有在岗的上级', msg)
        self.assertEqual(self.add('Kid', parent='Amy')['parent'], 'Amy')

    def test_no_lead_first_member_under_owner(self):
        e = A.Inst(self, lead=False)
        M, me = e.t.members, e.t._me()
        ok, msg = M.command(me, 'member', dict(do='add', name='Amy', repo=str(e.repo), intro='x', objective='y'), self.ctx)
        self.assertTrue(ok, msg); self.assertEqual(M.get(me, 'Amy')['parent'], '主人')
        self.assertIsNone(M.lead_of(me, 'proj'))   # 不会自动成主负责人：只靠 project set

    def test_legacy_parents_read_as_lead(self):
        m = self.add('Amy')
        for old in ('主控', '项目经理', ''):
            TB.edit_member(self.t, 'Amy', parent=old)
            self.assertEqual(self.M.parent_of(self.me, self.M.get(self.me, 'Amy')), '负责人', old)
        TB.edit_member(self.t, '负责人', parent='主控')
        self.assertEqual(self.M.parent_of(self.me, self.M.get(self.me, '负责人')), '主人')   # 主负责人自己没有上级成员

    def test_set_parent_rejects_cycle_and_lead_under_member(self):
        self.add('Amy'); self.add('Kid', parent='Amy')
        ok, msg = self.cmd('member', do='set', name='Amy', parent='Kid')
        self.assertFalse(ok); self.assertIn('下级', msg)
        ok, msg = self.cmd('member', do='set', name='负责人', parent='Amy')
        self.assertFalse(ok)
        self.assertTrue(self.cmd('member', do='set', name='Kid', parent='负责人')[0])


class ProjectCmdTest(Base):
    def test_set_list_show_and_moves_children(self):
        self.add('Amy'); self.add('Kid', parent='Amy'); self.add('Bob')
        self.assertIn('主负责人 负责人', self.cmd('project', do='list')[1])
        ok, msg = self.cmd('project', do='set', project='proj', member='Amy')
        self.assertTrue(ok, msg); self.assertIn('原来是 负责人', msg)
        self.assertEqual(self.projects()['proj']['lead'], 'Amy')
        get = lambda n: self.M.get(self.me, n)['parent']
        self.assertEqual((get('Amy'), get('负责人'), get('Bob'), get('Kid')), ('主人', 'Amy', 'Amy', 'Amy'))   # 旧负责人和它的下级一并转到新负责人下
        show = self.cmd('project', do='show', project='proj')[1]
        self.assertIn('主负责人 Amy', show); self.assertIn('Kid', show)

    def test_multirepo_shape_reads_and_list_show(self):
        """读侧骨架：projects.json 新形状 repos 列表和旧形状 repo 单值都能读；list/show 把一个项目的多个仓库都显示出来。"""
        second = self.e.work / 'shop-admin'
        d = self.projects()
        d['proj']['repos'] = [str(self.repo), str(second)]
        self.M.psave(self.me, d)
        self.assertEqual(self.M.repos_of_project(self.me, 'proj'), [str(self.repo), str(second)])
        self.assertEqual(self.M.repo_of_project(self.me, 'proj'), str(self.repo))   # 兼容旧读者：单仓库入口仍取主仓库
        for do in ('list', 'show'):
            out = self.cmd('project', do=do, project='proj')[1]
            self.assertIn(self.M.path_text(self.me, str(self.repo)), out); self.assertIn(self.M.path_text(self.me, str(second)), out)

        d['proj'].pop('repos')
        self.M.psave(self.me, d)
        self.assertEqual(self.M.repos_of_project(self.me, 'proj'), [str(self.repo)])
        self.assertIn(self.M.path_text(self.me, str(self.repo)), self.cmd('project', do='show', project='proj')[1])

    def test_multirepo_secondary_repo_resolves_to_project_and_lead(self):
        """挂在同一个项目下的第二个仓库，读的时候不再推成 shop-admin 自己的项目：编号候选和负责人查找都归到主项目。"""
        second = self.e.work / 'shop-admin'
        A.git_repo(second, self.e.base / 'shop-admin.git')
        d = self.projects()
        d['proj']['repos'] = [str(self.repo), str(second)]
        self.M.psave(self.me, d)
        self.assertEqual(self.M.proj_of(self.me, str(second)), 'proj')
        self.assertEqual(self.M.lead_of(self.me, '', str(second))['name'], '负责人')
        self.assertTrue(any(x.get('project') == 'proj' and x.get('repo') == str(second) for x in self.M.registered(self.me)))
        old = [{'project': 'shop-admin', 'repo': str(second)}]
        self.assertEqual(self.t.project_of(str(second), self.M.registered(self.me) + old), 'proj')   # 显式归属比这个仓库旧任务的短名优先

    def test_multirepo_repos_shape_is_checked(self):
        """repos 是仓库字符串列表：不是列表、空项按形状不对失败关闭。重复不再失败关闭（5.6 定稿）：
        条目内重复归属解析去重，跨项目重复按规矩赢并报告，projects_file_error 都不拦。"""
        good = self.projects()
        for bad_repos in ('not-a-list', ['']):
            d = json.loads(json.dumps(good, ensure_ascii=False))
            d['proj']['repos'] = bad_repos
            self.M.psave(self.me, d)
            self.assertIn('形状不对', self.M.projects_file_error(self.me), bad_repos)
        d = json.loads(json.dumps(good, ensure_ascii=False))
        d['proj']['repos'] = [str(self.repo), str(self.repo)]   # 条目内重复：不失败关闭，归属去重
        self.M.psave(self.me, d)
        self.assertEqual(self.M.projects_file_error(self.me), '')
        self.assertEqual(self.M.container_of_repo(self.me, str(self.repo)), 'proj')
        d = json.loads(json.dumps(good, ensure_ascii=False))
        d['proj']['repos'] = [str(self.repo)]
        d['other'] = {'repo': str(self.repo)}   # 跨项目重复：不失败关闭，写了 repos 的 proj 赢，报一行
        self.M.psave(self.me, d)
        self.assertEqual(self.M.projects_file_error(self.me), '')
        self.assertEqual(self.M.container_of_repo(self.me, str(self.repo)), 'proj')
        self.assertTrue(self.M.projects_conflicts(self.me))
        self.M.psave(self.me, good)
        self.assertEqual(self.M.projects_file_error(self.me), '')

    def test_set_only_on_owner_chain_and_checks_member(self):
        self.add('Amy')
        ok, msg = self.cmd('project', dict(self.ctx, write=False), do='set', project='proj', member='Amy')
        self.assertFalse(ok); self.assertIn('主人私聊', msg)
        self.assertTrue(self.cmd('project', dict(self.ctx, write=False), do='list')[0])   # 看可以
        self.assertFalse(self.cmd('project', do='set', project='proj', member='没人')[0])
        self.assertFalse(self.cmd('project', do='set', project='没有的项目', member='Amy')[0])
        self.assertFalse(self.cmd('project', dict(self.ctx, project='别的'), do='set', project='proj', member='Amy')[0])
        self.assertEqual(self.projects()['proj']['lead'], '负责人')

    def test_retire_lead_refused_until_replaced(self):
        self.add('Amy')
        ok, msg = self.cmd('member', do='retire', name='负责人')
        self.assertFalse(ok); self.assertIn('主负责人', msg)
        self.cmd('project', do='set', project='proj', member='Amy')
        self.assertTrue(self.cmd('member', do='retire', name='负责人')[0])

    def test_lead_gate(self):
        e = A.Inst(self, lead=False)
        me = e.t._me()
        self.assertIn('先让', e.t.members.lead_gate(me, str(e.repo)))
        e.seed_lead()
        self.assertEqual(e.t.members.lead_gate(me, str(e.repo)), '')

    def test_workflow_path_is_checked_before_saving(self):
        before = dict(self.projects().get('proj') or {})
        ok, msg = self.cmd('project', do='set', project='proj', workflow='/nonexistent/workflow-skill')
        self.assertFalse(ok); self.assertIn('不存在', msg); self.assertIn('没改', msg)
        self.assertEqual(self.projects().get('proj'), before)

        d = self.e.work / 'looks.md'; d.mkdir()
        ok, msg = self.cmd('project', do='set', project='proj', workflow=str(d))
        self.assertFalse(ok); self.assertIn('不是文件', msg)
        self.assertEqual(self.projects().get('proj'), before)

        f = self.e.work / 'bad.md'; f.write_bytes(b'\xff\xfe\x00')
        ok, msg = self.cmd('project', do='set', project='proj', workflow=str(f))
        self.assertFalse(ok); self.assertIn('读不了', msg)
        self.assertEqual(self.projects().get('proj'), before)

    def test_workflow_off_is_explicit_and_default_clears_override(self):
        skill = self.e.work / 'wf'; skill.mkdir(); (skill / 'SKILL.md').write_text('---\nname: 自己的\n---\n\n照自己的做\n', encoding='utf-8')
        ok, msg = self.cmd('project', do='set', project='proj', workflow=str(skill))
        self.assertTrue(ok, msg); self.assertEqual(self.projects()['proj']['workflow'], str(skill))
        ok, msg = self.cmd('project', do='set', project='proj', workflow='无')
        self.assertTrue(ok, msg); self.assertEqual(self.projects()['proj']['workflow'], '无')   # 明确不要闸门，不等于没设
        ok, msg = self.cmd('project', do='set', project='proj', workflow='默认')
        self.assertTrue(ok, msg); self.assertNotIn('workflow', self.projects()['proj'])   # 回到 team.workflow 缺省

    def wfdir(self, path):
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').write_text('---\nname: x\n---\n\nbody\n', encoding='utf-8')
        return path

    def test_workflow_relative_path_is_saved_as_absolute_realpath(self):
        wf = self.wfdir(self.e.inst / 'wfrel')
        ok, msg = self.cmd('project', do='set', project='proj', workflow='wfrel/../wfrel')
        self.assertTrue(ok, msg)
        self.assertEqual(self.projects()['proj']['workflow'], os.path.realpath(wf))   # 不随服务或钩子的 cwd 变

    def test_workflow_save_resolves_outer_symlink_but_still_rejects_inner_symlink(self):
        real = self.e.work / 'real.md'; real.write_text('body', encoding='utf-8')
        link = self.e.work / 'link.md'; link.symlink_to(real)
        ok, msg = self.cmd('project', do='set', project='proj', workflow=str(link))
        self.assertTrue(ok, msg)
        self.assertEqual(self.projects()['proj']['workflow'], os.path.realpath(real))
        self.assertIn('已按真实路径保存：' + os.path.realpath(real), msg)

        target = self.wfdir(self.e.work / 'wf-target')
        parent_link = self.e.work / 'wf-parent-link'; parent_link.symlink_to(target, target_is_directory=True)
        ok, msg = self.cmd('project', do='set', project='proj', workflow=str(parent_link))
        self.assertTrue(ok, msg)
        self.assertEqual(self.projects()['proj']['workflow'], os.path.realpath(target))
        self.assertIn('已按真实路径保存：' + os.path.realpath(target), msg)

        dangling_dir = self.e.work / 'wf-skill-link'; dangling_dir.mkdir()
        (dangling_dir / 'SKILL.md').symlink_to(real)
        ok, msg = self.cmd('project', do='set', project='proj', workflow=str(dangling_dir))
        self.assertFalse(ok); self.assertIn('软链接', msg)

    def test_workflow_rejects_private_credentials_instance_state_and_system_dirs(self):

        for path, word in (
            (self.wfdir(self.e.work / 'secret' / 'wf'), '私密'),
            (self.wfdir(self.e.inst / 'state' / 'wf'), '运行态'),
            (self.wfdir(self.e.inst / 'logs' / 'wf'), '运行态'),
            (self.wfdir(self.e.inst / 'inbox' / 'wf'), '运行态'),
        ):
            ok, msg = self.cmd('project', do='set', project='proj', workflow=str(path))
            self.assertFalse(ok, str(path)); self.assertIn(word, msg)
        for path, word in ((str(self.e.inst / 'config.json'), '配置'), ('~/.config/codeup/wf', '凭据'), ('/etc/wf', '系统目录')):
            ok, msg = self.cmd('project', do='set', project='proj', workflow=path)
            self.assertFalse(ok, path); self.assertIn(word, msg)

    def test_workflow_rejects_private_regex_paths(self):
        e = A.Inst(self, cfg_patch=lambda c: c['private']['paths'].append(r'/\.private(/|\b)'))
        wf = e.work / '.private' / 'wf'; wf.mkdir(parents=True); (wf / 'SKILL.md').write_text('body', encoding='utf-8')
        ctx = dict(self.ctx)
        ok, msg = e.t.members.command(e.t._me(), 'project', {'do': 'set', 'project': 'proj', 'workflow': str(wf)}, ctx)
        self.assertFalse(ok); self.assertIn('私密', msg)


class SameNameRepoTest(Base):
    def test_two_dirs_with_one_name_keep_their_own_leads(self):
        other = self.e.work / 'sub' / 'proj'
        other.parent.mkdir(); A.git_repo(other, self.e.base / 'proj2.git')
        self.assertEqual(self.M.proj_of(self.me, str(other)), 'proj-2')   # 两个仓库都还没有任务，登记过的短名也算占用
        self.assertIn('proj-2', self.M.lead_gate(self.me, str(other)))   # 第二个仓库没有负责人，不开工（不借第一个的）
        ok, msg = self.cmd('member', do='add', name='Bee', repo=str(other), intro='二号仓库的人', objective='做好')
        self.assertTrue(ok, msg)
        ok, msg = self.cmd('project', do='set', project=str(other), member='Bee')
        self.assertTrue(ok, msg)
        p = self.projects()
        self.assertEqual((p['proj']['lead'], p['proj-2']['lead']), ('负责人', 'Bee'))   # 第二次 set 没有覆盖第一个
        self.assertEqual(self.M.lead_of(self.me, 'proj', self.repo)['name'], '负责人')
        self.assertEqual(self.M.lead_of(self.me, 'proj-2', str(other))['name'], 'Bee')
        self.assertEqual(self.M.lead_gate(self.me, str(other)), '')
        t = self.t.create(title='x', repo=str(other), brief='b', status='approved')   # 任务里写下的短名也一致
        self.assertEqual(t['project'], 'proj-2')


class MultiLineTest(Base):
    def test_lead_owns_many_lines_others_one(self):
        lead = '负责人'
        for ln in ('A', 'B'):
            ok, msg = self.cmd('line', do='open', name=ln, member=lead)
            self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, lead)['line'], 'A')   # 第一条记作主线，后面的不覆盖
        self.assertEqual(self.M.owned_lines(self.me, self.M.get(self.me, lead)), ['A', 'B'])
        self.add('Amy', line='C')
        ok, msg = self.cmd('line', do='open', name='D', member='Amy')
        self.assertFalse(ok); self.assertIn('只管一条线', msg)

    def test_assign_and_close(self):
        lead = '负责人'
        self.cmd('line', do='open', name='A', member=lead)
        self.add('Amy'); self.add('Bob')
        ok, msg = self.cmd('line', do='assign', name='A', member='Amy')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.line_member(self.me, self.repo, 'A')['name'], 'Amy')
        self.assertEqual(self.M.get(self.me, 'Amy')['line'], 'A')
        ok, msg = self.cmd('line', do='assign', name='A', member='Bob')   # 转给 Bob：Amy 不再管这条线
        self.assertTrue(ok); self.assertEqual(self.M.get(self.me, 'Amy')['line'], '')
        self.cmd('line', do='open', name='B', member='Amy')
        ok, msg = self.cmd('line', do='assign', name='A', member='Amy')   # Amy 又有一条线了
        self.assertFalse(ok); self.assertIn('只管一条线', msg)
        self.assertTrue(self.cmd('line', do='assign', name='A', member=lead)[0])   # 主负责人可以拿回来
        ok, msg = self.cmd('line', do='close', name='A', repo=self.repo)
        self.assertTrue(ok); self.assertIn('不退场', msg)
        self.assertEqual(self.M.get(self.me, lead)['status'], 'active')
        ok, msg = self.cmd('line', do='close', name='B', repo=self.repo)
        self.assertIn('Amy 跟着退场', msg)


class DispatchTest(Base):
    def d(self, title='小活', **kw):
        return self.t.directive_of(dict({'title': title, 'repo': self.repo, 'text': '做一下', 'verify': '无'}, **kw))

    def made(self, title):
        return [x for x in self.t.all_tasks() if x['title'] == title][-1]

    def test_no_lead_no_dispatch(self):
        e = A.Inst(self, lead=False)
        out = e.b.dispatch_one(e.ev('x'), e.t.directive_of({'title': '小活', 'repo': str(e.repo), 'text': '做', 'verify': '无'}))
        self.assertIn('派活没成', out); self.assertIn('你先指定负责人', out); self.assertNotIn('小王', out)   # 主人自己发的派活回给主人：对主人说“你”，不说主人的名字
        self.assertEqual(e.t.all_tasks(), [])   # 没开工，也没留下临时成员
        self.assertEqual(e.t.members.load(e.t._me())['members'], {})
        e.seed_lead()
        self.assertIn('排上了', e.b.dispatch_one(e.ev('x'), e.t.directive_of({'title': '小活', 'repo': str(e.repo), 'text': '做', 'verify': '无'})))

    def test_plain_dispatch_makes_temp_member_under_lead(self):
        out = self.b.dispatch_one(self.e.ev('x'), self.d('小活一'))
        t = self.made('小活一')
        m = self.M.get(self.me, t['member'])
        self.assertEqual(t['member'], '临时-proj-1'); self.assertEqual(t['thing'], '成员-临时-proj-1')
        self.assertTrue(m['temp']); self.assertEqual((m['parent'], m['project'], m['session']), ('负责人', 'proj', '新开'))
        self.assertIn('临时成员 临时-proj-1', out); self.assertIn('负责人', out)
        self.assertIn('临时-proj-1', t['profile']); self.assertIn('上级：负责人', t['profile'])   # 档案在建任务时存下
        self.b.dispatch_one(self.e.ev('x'), self.d('小活二'))
        self.assertEqual(self.made('小活二')['member'], '临时-proj-2')
        self.assertEqual(self.M.load(self.me)['seq'], 0)   # 不占权限请求的编号

    def test_long_project_name_keeps_temp_name_short(self):
        e = A.Inst(self, lead=False)
        long_repo = e.work / 'a-very-long-project-name-here'; A.git_repo(long_repo, e.base / 'l.git'); e.seed_lead(long_repo, '长负责人')
        e.b.dispatch_one(e.ev('x'), e.t.directive_of({'title': '活', 'repo': str(long_repo), 'text': '做', 'verify': '无'}))
        name = [x for x in e.t.all_tasks() if x['title'] == '活'][-1]['member']
        self.assertLessEqual(len(name), 20); self.assertTrue(name.startswith('临时-a-very')); self.assertTrue(self.M.NAME.fullmatch(name))

    def test_dispatch_to_named_member_and_checks(self):
        self.add('Amy'); self.add('Kid', parent='Amy', line='K线')
        self.b.dispatch_one(self.e.ev('x'), self.d('给Amy', member='Amy'))
        t = self.made('给Amy')
        self.assertEqual((t['member'], t['thing']), ('Amy', '成员-Amy'))
        for kw, word in (({'member': '没这人'}, '没有在岗的成员'), ({'member': 'Amy', 'line': 'K线'}, 'line --do assign')):
            out = self.b.dispatch_one(self.e.ev('x'), self.d('乱派', **kw))
            self.assertIn('派活没成', out); self.assertIn(word, out)
        self.assertFalse([x for x in self.t.all_tasks() if x['title'] == '乱派'])
        self.b.dispatch_one(self.e.ev('x'), self.d('给K线', member='Kid', line='K线'))   # 线和成员对得上就行
        self.assertEqual(self.made('给K线')['member'], 'Kid')
        self.b.dispatch_one(self.e.ev('x'), self.d('只写线', line='K线'))
        self.assertEqual(self.made('只写线')['member'], 'Kid')

    def test_member_of_other_project_refused(self):
        other = self.e.work / 'other'; A.git_repo(other, self.e.base / 'other.git'); self.e.seed_lead(other, '乙负责人')
        out = self.b.dispatch_one(self.e.ev('x'), self.d('串了项目', member='乙负责人'))
        self.assertIn('不是 proj 的', out)

    def test_line_without_live_member_goes_to_lead(self):
        self.cmd('line', do='open', name='无人线', repo=self.repo)
        self.b.dispatch_one(self.e.ev('x'), self.d('线没人', line='无人线'))
        t = self.made('线没人'); self.assertEqual((t['member'], t['thing']), ('负责人', '无人线'))

    def test_old_thing_and_plan_tasks_keep_old_path(self):
        out = self.b.dispatch_one(self.e.ev('x'), self.d('老写法', thing='杂事'))
        self.assertIn('--thing 是老写法', out); self.assertFalse(self.made('老写法').get('member'))

    def test_sweep_temp_members(self):
        self.b.dispatch_one(self.e.ev('x'), self.d('一次活'))
        t = self.made('一次活'); n = t['member']
        now = time.time()
        self.assertEqual(self.M.sweep_temp(self.me, now + 3600), [])   # 任务还在排队：不退
        self.t.update(t['id'], _force=True, status='done')
        self.assertEqual(self.M.sweep_temp(self.me, now + 60), [])      # 刚做完：给返工留 10 分钟
        self.assertEqual(self.M.sweep_temp(self.me, time.time() + 700), [n])
        self.assertEqual(self.M.get(self.me, n)['status'], 'retired')
        self.assertEqual(self.M.sweep_temp(self.me, time.time() + 700), [])
        self.M.sweep_temp(self.me, time.time() + 31 * 86400)             # 退场满 30 天的档案清掉
        self.assertIsNone(self.M.get(self.me, n))
        self.assertTrue(self.M.get(self.me, '负责人'))                    # 不是临时成员的不动

    def test_directive_of_reads_member(self):
        self.assertEqual(self.d('x', member='Amy')['member'], 'Amy')

    def test_handover_to_project_without_lead_not_forwarded(self):
        e = A.Inst(self, lead=False)
        e.t.update(e.task(status='done')['id'], posted=99)
        n = []
        e.respond = lambda p, env, cmd: (n.append(1), '[转交] proj 做甲' if len(n) == 1 else '没转成')[1]
        e.b.dispatch(e.ev('开工')); e.drain()
        self.assertTrue(any('[服务回执]' in s['prompt'] and '先让小王指定负责人' in s['prompt'] for s in e.streams))
        e.seed_lead(); e.streams.clear()
        e.respond = lambda p, env, cmd: '[转交] proj 做甲'
        e.b.dispatch(e.ev('开工')); e.drain()
        self.assertFalse(any('先让小王指定负责人' in s['prompt'] for s in e.streams))   # 有了主负责人，转交办成
        lead = [x for x in e.t.all_tasks() if x.get('member') == '负责人']
        self.assertTrue(lead and any('开工' in m['text'] for m in e.t.inbox_items(lead[0]['id'])))   # 原话直达主负责人


def old_member(name, repo, parent='主控', **kw):
    """4.x 写下的成员记录：没有介绍和目标，上级是主控或项目经理。"""
    m = {'name': name, 'template': '执行', 'role': '开发', 'agent': 'claude', 'model': '', 'effort': '', 'repo': repo, 'project': 'proj', 'line': '', 'parent': parent,
         'perms': None, 'session': '接着', 'token': {}, 'status': 'active', 'created': 1.0, 'by': '主控', 'about': ''}
    m.update(kw)
    return m


class Migrate5Test(Base):
    lead = False

    def put(self, *ms, **extra):
        d = self.M.load(self.me)
        for m in ms: d['members'][m['name']] = m
        d.update(extra)
        self.M.save(self.me, d)

    def state(self, name): return self.e.inst / 'state' / name

    def test_two_candidates_make_a_new_lead_and_everyone_moves_under_it(self):
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控', line='线甲', about='管甲线'), old_member('乙', self.repo, '项目经理'),
                 old_member('定时-x', self.repo, '主控', legacy_schedule='proj#S1', about='4.0 升级时建的'),
                 old_member('老协调', self.repo, '主控', template='协调'))
        did = self.M.migrate5(self.me)
        self.assertTrue(did)
        get = lambda n: self.M.get(self.me, n)
        self.assertEqual(self.projects()['proj']['lead'], 'proj负责人')
        lead = get('proj负责人')
        self.assertEqual((lead['parent'], lead['title'], lead['agent'], lead['status']), ('主人', '项目负责人', 'claude', 'active'))
        self.assertEqual([get(n)['parent'] for n in ('甲', '乙', '定时-x', '老协调')], ['proj负责人'] * 4)
        self.assertEqual((get('甲')['intro'], get('乙')['intro'], get('甲')['goal']), ('管甲线', 'proj 项目的成员', '（待补）'))   # 没有 about 也没有线的：写“项目的成员”
        self.assertEqual(get('定时-x')['intro'], '4.0 升级时建的')
        self.assertTrue(self.M.lead_of(self.me, 'proj'))
        self.assertIn('目标待补', self.cmd('member', do='list')[1])

    def test_exactly_one_candidate_is_promoted(self):
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控', line='线甲'), old_member('乙', self.repo, '项目经理'), old_member('丙', self.repo, '主控', legacy_schedule='proj#S2'))
        TB.edit_member(self.t, '乙', parent='主人')   # 乙已经是别人的上级位置：不算候选
        self.M.migrate5(self.me)
        self.assertEqual(self.projects()['proj']['lead'], '甲')
        get = lambda n: self.M.get(self.me, n)
        self.assertEqual((get('甲')['parent'], get('甲')['title'], get('甲')['line'], get('甲')['intro']), ('主人', '项目负责人', '线甲', '负责线甲'))   # 它原来的线不丢
        self.assertEqual((get('乙')['parent'], get('丙')['parent']), ('甲', '甲'))
        self.assertNotIn('proj负责人', self.M.load(self.me)['members'])

    def test_members_the_service_made_for_one_plan_are_not_promoted(self):
        """4.0 替某个版本的方案自动建的负责人（by 是“服务…”）只管那条线：不算候选。剩下主人或主控建的那一个就是主负责人；一个都不剩就新建。"""
        self.e.task(status='done')
        self.put(old_member('版本甲负责人', self.repo, '项目经理', line='版本甲'), old_member('经理', self.repo, '主控', line='运营'))
        TB.edit_member(self.t, '版本甲负责人', by='服务（方案的负责人）'); TB.edit_member(self.t, '经理', by='主控')
        self.M.migrate5(self.me)
        self.assertEqual(self.projects()['proj']['lead'], '经理')
        self.assertEqual(self.M.get(self.me, '版本甲负责人')['parent'], '经理')
        d = self.M.load(self.me); d.pop('migrated5'); self.M.save(self.me, d)   # 重跑迁移；成员的字段经 bases 的小工具改
        TB.edit_member(self.t, '经理', status='retired'); TB.edit_member(self.t, '版本甲负责人', parent='项目经理')
        self.M.psave(self.me, {})
        self.M.migrate5(self.me)
        self.assertEqual(self.projects()['proj']['lead'], 'proj负责人')

    def test_migration_waits_until_the_upgrade_has_settled(self):
        """升级单元还在看新服务起不起得来（起不来就换回旧版本，而这一跳的旧升级脚本不会还原状态）：这时不迁移；升级坐稳以后每分钟的那一下补上。"""
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控', line='线甲'))
        b = self.e.b
        before = dict(TB.member(self.t, '甲'))
        b.save(b.UPGRADE_FILE, {'status': 'restarting', 'updated': time.time(), 'from': '4.2.3', 'to': '5.0.0'})
        b.migrate_start(); b.upgrade_tick()
        d = self.M.load(self.me)
        self.assertEqual(TB.member(self.t, '甲'), before, '观察期里成员一个字不动（上级还是“主控”）'); self.assertNotIn('migrated5', d)
        self.assertFalse(self.state('projects.json').exists()); self.assertFalse((self.e.inst / 'state' / 'backup-5.0').exists())
        b.save(b.UPGRADE_FILE, {'status': 'done', 'updated': time.time(), 'from': '4.2.3', 'to': '5.0.0', 'reported': True})
        b.upgrade_tick()
        self.assertEqual(self.projects()['proj']['lead'], '甲')
        self.assertTrue(self.M.load(self.me).get('migrated5'))
        b.save(b.UPGRADE_FILE, {})
        d = self.M.load(self.me); d.pop('migrated5'); self.M.save(self.me, d)
        b.migrate_start()
        self.assertTrue(self.M.load(self.me).get('migrated5'), '平时起来（没有在升级）：当场迁移')

    def test_open_plans_keep_the_gate_on_others_get_none(self):
        """5.0 默认不设派活闸门：升级时还有没做完的方案的项目照旧开着内置的，别的项目不写。"""
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控', line='线甲'))
        self.assertEqual(self.e.b.team.save_plan('proj', '老版本', '版本: 2.2.0\n任务:\n- 主 | src |', self.me), '')
        self.M.migrate5(self.me)
        self.assertEqual(self.projects()['proj'].get('workflow'), '内置')
        d = self.projects(); d['proj'].pop('workflow'); self.M.psave(self.me, d)
        self.e.b.team.drop_plan(self.me, 'proj', '老版本', '不做了', '测试')
        d = self.M.load(self.me); d.pop('migrated5'); self.M.save(self.me, d)
        self.M.migrate5(self.me)
        self.assertNotIn('workflow', self.projects()['proj'])   # 方案撤了：没有没做完的，不开闸门

    def test_backup_idempotent_and_resumable(self):
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控'), old_member('乙', self.repo, '主控'))
        (self.e.inst / 'state' / 'sessions.json').write_text(json.dumps({'proj:proj:p2p:oc_p': {'id': 's1'}, 'p2p:oc_p': {'id': 's2'}}), encoding='utf-8')
        before = self.state('members.json').read_text(encoding='utf-8')
        self.M.migrate5(self.me)
        bd = self.state('backup-5.0')
        self.assertEqual((bd / 'members.json').read_text(encoding='utf-8'), before)   # 原件
        self.assertTrue((bd / 'sessions.json').exists())
        self.assertEqual(self.M.migrate5(self.me), [])   # 做过不再做
        after = self.state('members.json').read_text(encoding='utf-8')
        # 做到一半被杀：标记没写上，再跑一遍得到同一个结果，备份还是最早的原件
        d = self.M.load(self.me); d.pop('migrated5'); self.M.save(self.me, d)
        self.M.migrate5(self.me)
        self.assertEqual((bd / 'members.json').read_text(encoding='utf-8'), before)
        names = sorted(self.M.load(self.me)['members'])
        self.assertEqual(names, sorted(['甲', '乙', 'proj负责人']))
        self.assertEqual(self.projects()['proj']['lead'], 'proj负责人')
        self.assertEqual(json.loads(self.state('sessions.json').read_text(encoding='utf-8')).keys(), {'proj:proj:p2p:oc_p', 'p2p:oc_p'})   # 会话不在这里丢，由取消项目经理会话那一块处理

    def test_resume_after_projects_written_before_members(self):
        """projects.json 先写、成员后改：中间被杀，再跑不会因为候选变了又建一个负责人。"""
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控'))
        self.M.psave(self.me, {'proj': {'lead': '甲', 'repo': self.repo}})   # 上次写到这里
        self.M.migrate5(self.me)
        self.assertEqual(self.projects()['proj']['lead'], '甲')
        self.assertEqual(self.M.get(self.me, '甲')['parent'], '主人')
        self.assertEqual(sorted(self.M.load(self.me)['members']), ['甲'])

    def test_pm_board_and_handoff_go_to_lead_profile(self):
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控'))
        (self.e.inst / 'state' / 'team3.json').write_text(json.dumps({'notes': {'proj': '发版卡在评审'}, 'handoff': {'proj:proj:p2p:oc_p': '待办：等 CI'}}), encoding='utf-8')
        self.M.migrate5(self.me)
        p = self.M.profile(self.me, '甲')
        self.assertIn('发版卡在评审', p); self.assertIn('等 CI', p)

    def test_in_flight_tasks_get_a_member(self):
        self.put(old_member('甲', self.repo, '主控'), old_member('定时-x', self.repo, '主控', legacy_schedule='proj#S1'))
        run = self.e.task(status='running'); done = self.e.task(status='done'); sc = self.e.task(status='approved', schedule='proj#S1')
        self.M.migrate5(self.me)
        ld = self.M.lead_of(self.me, 'proj')['name']
        load = lambda t: self.t.load(t['id'])
        self.assertEqual(load(run)['member'], ld)
        self.assertEqual(load(sc)['member'], '定时-x')   # 老定时归升级时按它建的成员
        self.assertFalse(load(done).get('member'))       # 做完的不动
        self.assertEqual(load(run)['updated'], run['updated'])   # 补成员不算动过

    def test_coord_member_triggers_move_to_lead_and_it_retires(self):
        self.e.task(status='done')
        sch = self.e.b.sch
        made = []
        ok, msg = sch.create(self.t._me(), S.fields(self.e.repo), S.owner_dm(self.e), made)
        self.assertTrue(ok, msg)
        sc = made[-1]
        wh = self.t._mod('webhook'); w = wh.add(self.t.ROOT, 'proj', 'github', 0, '', '看看', '测试', member='协调员', session='接着')
        self.put(old_member('甲', self.repo, '主控'), old_member('协调员', self.repo, '主控', template='协调', role='项目经理'))
        sch.patch(self.t._me(), sc['id'], member='协调员')
        did = self.M.migrate5(self.me)
        self.assertTrue(any('协调员' in x for x in did), did)
        self.assertEqual(self.M.lead_of(self.me, 'proj')['name'], '甲')   # 协调成员不是候选：项目里只有甲
        self.assertEqual(sch.by_ref(sc['ref'])['member'], '甲')
        self.assertEqual([x['member'] for x in wh.watches(self.t.ROOT) if x['ref'] == w['ref']], ['甲'])
        self.assertEqual(self.M.get(self.me, '协调员')['status'], 'retired')
        self.assertEqual(self.M.migrate5(self.me), [])

    def test_project_without_repo_is_skipped(self):
        (self.e.inst / 'state' / 'sessions.json').write_text(json.dumps({'proj:ghost:p2p:oc_p': {'id': 's1'}}), encoding='utf-8')
        self.M.migrate5(self.me)   # 只有会话、没有仓库的项目拿不到仓库：不建负责人，也不报错
        self.assertNotIn('ghost', self.projects())

    def test_existing_lead_is_kept(self):
        self.e.seed_lead()
        self.put(old_member('丁', self.repo, '主控'))
        self.M.migrate5(self.me)
        self.assertEqual(self.projects()['proj']['lead'], '负责人')
        self.assertEqual(self.M.get(self.me, '丁')['parent'], '负责人')

    def test_rollback_restores_backup_only_across_5_0(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('up_t', ROOT_APP / 'upgrade.py'); up = importlib.util.module_from_spec(spec); spec.loader.exec_module(up)
        st = self.e.inst / 'state'; up.STATE = str(st)
        self.e.task(status='done')
        self.put(old_member('甲', self.repo, '主控'))
        before = (st / 'members.json').read_text(encoding='utf-8')
        self.M.migrate5(self.me)
        self.assertNotEqual((st / 'members.json').read_text(encoding='utf-8'), before)
        self.assertEqual(up.restore_state('4.2.3', '4.3.0'), [])   # 没跨 5.0：不碰
        self.assertEqual(up.restore_state('5.0.0', '5.1.0'), [])
        self.assertTrue((st / 'backup-5.0').is_dir())
        self.assertIn('members.json', up.restore_state('4.2.3', '5.0.0'))
        self.assertEqual((st / 'members.json').read_text(encoding='utf-8'), before)   # 放回了原件
        self.assertFalse((st / 'backup-5.0').exists()); self.assertFalse((st / 'projects.json').exists())
        self.assertEqual(up.restore_state('4.2.3', '5.0.0'), [])   # 备份用掉了，不会再还原一次


class DocsTest(Base):
    def test_project_page_reachable_and_skill_list_small(self):
        self.assertIn('没有就不开工', self.M.docs(self.me, '项目'))   # 实例里读得到（scaffold 整个复制 docs-agent）
        self.assertIn('项目', self.M.docs(self.me, ''))
        self.assertLessEqual(len(self.t.skill_list().encode()), 600)
        self.assertIn('- 项目：', self.t.skill_list())


class ScheduleOwnerTest(unittest.TestCase):
    """每个任务都属于一个成员：没挂成员的老定时，跑出来的任务归它升级时建的成员，没有就归项目主负责人。"""
    setUp, make = S.Lifecycle.setUp, S.Lifecycle.make

    def run_of(self, ref):
        return [x for x in self.e.t.all_tasks() if x.get('schedule') == ref][-1]

    def test_unowned_schedule_run_goes_to_lead(self):
        _, _, sc = self.make()
        self.s.fire(self.tk, self.s.by_ref(sc['ref']))
        t = self.run_of(sc['ref'])
        self.assertEqual((t['member'], t['thing']), ('负责人', f"定时-{sc['ref']}"))   # 会话还是接着“定时-编号”那件事
        self.assertIn('负责人', t['profile'])

    def test_no_lead_schedule_does_not_fire_until_lead_set(self):
        _, _, sc = self.make()
        pj = self.e.inst / 'state' / 'projects.json'
        saved = pj.read_text(encoding='utf-8'); pj.unlink()   # 项目没有主负责人
        alerts, rec = [], self.s.by_ref(sc['ref'])   # 同一条记录连着跑两拍（tick 里 skips 记在记录上）
        self.assertFalse(self.s._run(self.tk, rec, time.time(), alerts))
        self.assertEqual([x for x in self.e.t.all_tasks() if x.get('schedule') == sc['ref']], [])   # 没开工，也没起无成员的任务
        self.assertEqual(len(alerts), 1); self.assertIn('主负责人', alerts[0])
        self.assertFalse(self.s._run(self.tk, rec, time.time(), alerts))
        self.assertEqual(len(alerts), 1)   # 提醒只一次
        pj.write_text(saved, encoding='utf-8')
        self.assertTrue(self.s._run(self.tk, rec, time.time(), alerts))
        self.assertEqual(self.run_of(sc['ref'])['member'], '负责人')

    def test_legacy_member_owns_its_schedule_runs(self):
        _, _, sc = self.make()
        M = self.e.t.members
        d = M.load(self.tk)
        d['members']['定时-老'] = old_member('定时-老', str(self.e.repo), '主控', legacy_schedule=sc['ref'])
        M.save(self.tk, d)
        self.s.fire(self.tk, self.s.by_ref(sc['ref']))
        self.assertEqual(self.run_of(sc['ref'])['member'], '定时-老')


class ProjectTurnTest(OC.Harness):
    """project 命令按真入口验：命令在一轮里经身份套接字交给服务，写操作只在主人私聊这条链上办。"""

    def test_owner_dm_sets_lead_and_group_cannot(self):
        add = (['member', '--do', 'add', '--name', 'Amy', '--repo', str(self.e.repo), '--intro', '写稿的', '--objective', '稿子没机器味'], '')
        self.turns([('好', [add, (['project', '--do', 'set', '--project', 'proj', '--member', 'Amy'], '')])])
        self.say('让 Amy 当负责人')
        rs = self.receipts()[-2:]
        self.assertTrue(all(r['ok'] for r in rs), rs)
        self.assertEqual(self.t.members.lead_of(self.t._me(), 'proj')['name'], 'Amy')
        self.turns([('看', [(['project', '--do', 'set', '--project', 'proj', '--member', '负责人'], ''), (['project', '--do', 'list'], '')])])
        self.say('换回去', sender=A.MATE, chat='oc_g', chat_type='group')
        rs = self.receipts()[-2:]
        self.assertFalse(rs[0]['ok']); self.assertIn('主人私聊', rs[0]['error'])
        self.assertTrue(rs[1]['ok'])   # 看可以
        self.assertEqual(self.t.members.lead_of(self.t._me(), 'proj')['name'], 'Amy')

    def test_svc_without_owner_private_audience_is_refused_before_business_validation(self):
        req = {'do': 'set', 'project': 'no-such-project', 'member': '负责人'}
        before = json.loads((self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8'))
        for aud in ('', '小王群聊'):
            with self.subTest(aud=aud):
                tok = self.b.box_open('p2p:mate-not-owner', 'project-svc-' + (aud or 'empty'), svc=True, aud=aud)
                self.b.grant(os.getpid(), {'box': tok})
                try:
                    self.b.box_expect(tok, {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'python3 tasks.py project --do set'}}]}})
                    r = self.b.box_now(os.getpid(), 'project', dict(req))
                finally:
                    self.b.ungrant(os.getpid())
                self.assertIn('err', r, r)
                self.assertIn('主人私聊', r['err'], r)
                self.assertNotIn('没有项目', r['err'], r)
        after = json.loads((self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8'))
        self.assertEqual(after, before)

    def test_forged_history_and_audience_without_service_proof_are_not_write_proof(self):
        self.e.task(owner=True, chat='mate-not-owner')
        key = 'p2p:mate-not-owner'
        self.assertFalse(self.b.owner_chain_write(key, False, ''))
        self.assertFalse(self.b.owner_chain_write(key, False, self.b.OWNER_NAME + '私聊'))
        self.assertFalse(self.b.owner_chain_write(key, True, ''))
        self.assertTrue(self.b.owner_chain_write(key, True, self.b.OWNER_NAME + '私聊'))

    def test_assign_line_via_commands(self):
        add = lambda n: (['member', '--do', 'add', '--name', n, '--repo', str(self.e.repo), '--intro', '干活的', '--objective', '做好'], '')
        self.turns([('好', [add('Amy'), (['line', '--do', 'open', '--name', 'A', '--member', '负责人'], ''), (['line', '--do', 'assign', '--name', 'A', '--member', 'Amy'], ''),
                            (['line', '--do', 'list'], '')])])
        self.say('线 A 交给 Amy')
        rs = self.receipts()[-4:]
        self.assertTrue(all(r['ok'] for r in rs), rs)
        self.assertEqual(self.t.members.line_member(self.t._me(), str(self.e.repo), 'A')['name'], 'Amy')

    def test_task_cannot_call_project(self):
        r = self.b.box_now(0, 'project', {'do': 'set', 'project': 'proj', 'member': '负责人'})   # 认不出是聊天里的哪一轮（任务、定时运行）
        self.assertIn('指定主负责人', r['err'])
        self.assertEqual(self.t.members.lead_of(self.t._me(), 'proj')['name'], '负责人')


if __name__ == '__main__':
    unittest.main()


class MultiRepoContainerTest(Base):
    """5.6 多仓库读侧：shop 的 repos 挂两个仓库、aliases 有 shop-admin；盘上有老任务 shop-admin# 在跑。
    归属是算出来的，任务记录里的 project 和编号永不改写。"""

    def merge(self):
        """把 shop-admin 并进 shop：projects.json 重写为 shop 一条（repos 两个仓库、aliases 有 shop-admin），shop-admin 的条目直接删掉。"""
        second = self.e.work / 'shop-admin'
        d = {'shop': {'lead': '负责人', 'repo': str(self.repo), 'repos': [str(self.repo), str(second)], 'aliases': ['shop-admin']}}
        self.M.psave(self.me, d)
        return second

    def test_container_resolution_and_active_projects(self):
        second = self.merge()
        M, tk = self.M, self.me
        self.assertEqual(M.active_projects(tk), ['shop'])   # 没有墓碑没有 status：有条目的就是活的
        self.assertEqual(M.container_of_repo(tk, str(second)), 'shop')
        self.assertEqual(M.container_of_name(tk, 'shop-admin'), 'shop')   # 旧短名按别名归
        t = {'repo': str(second), 'project': 'shop-admin'}
        self.assertEqual(M.container_of_task(tk, t), 'shop')   # 先按仓库
        self.assertEqual(M.container_of_task(tk, {'repo': '/nowhere', 'project': 'shop-admin'}), 'shop')   # 仓库没登记再按别名
        self.assertEqual(M.container_of_task(tk, {'repo': '/nowhere', 'project': 'other'}), 'other')   # 都没有是它自己

    def test_repo_conflict_no_fail_closed_and_reported(self):
        """同一个仓库写在两条里不失败关闭：写了 repos 的那条赢，冲突报一行；都写了 repos 的文件里排前面的赢。"""
        second = self.merge()
        d = self.M.psave, None
        p = json.loads((self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8'))
        p['other'] = {'repo': str(second)}   # 只有 repo 镜像的输给写了 repos 的
        self.M.psave(self.me, p)
        self.assertEqual(self.M.container_of_repo(self.me, str(second)), 'shop')
        self.assertTrue(any('shop' in x and 'other' in x for x in self.M.projects_conflicts(self.me)))
        self.assertEqual(self.M.projects_file_error(self.me), '')   # 不失败关闭
        p2 = {'a1': {'lead': '负责人', 'repos': [str(second)]}, 'a2': {'lead': '负责人', 'repos': [str(second), str(self.repo)]}}
        self.M.psave(self.me, p2)
        self.assertEqual(self.M.container_of_repo(self.me, str(second)), 'a1')   # 都写了 repos：排前面的赢

    def conflict_entries(self, explicit_first):
        """同一个仓库由一条 repos 和一条只有 repo 的旧条目抢； explicit_first 控制文件顺序。返回仓库路径。"""
        second = self.e.work / 'contested'
        A.git_repo(second, self.e.base / 'contested.git')
        strong = ('shop', {'lead': '负责人', 'repo': str(second), 'repos': [str(second)]})
        weak = ('mirror', {'lead': '负责人', 'repo': str(second)})
        self.M.psave(self.me, dict((strong, weak) if explicit_first else (weak, strong)))
        return str(second)

    def test_repo_conflict_explicit_first_numbering_follows_ownership_table(self):
        """写了 repos 的排在前面时：归属、编号、新任务 project 都是它。"""
        repo = self.conflict_entries(True)
        self.assertEqual(self.M.container_of_repo(self.me, repo), 'shop')
        self.assertEqual(self.M.proj_of(self.me, repo), 'shop')
        self.assertEqual(self.e.task(repo=repo, title='冲突新活')['project'], 'shop')

    def test_repo_conflict_explicit_last_numbering_still_follows_ownership_table(self):
        """只有 repo 的旧条目排在前面、写了 repos 的排在后面时：编号和派活核对不许按文件顺序走错，仍是写了 repos 的赢。"""
        repo = self.conflict_entries(False)
        self.assertEqual(self.M.container_of_repo(self.me, repo), 'shop')
        self.assertEqual(self.M.proj_of(self.me, repo), 'shop')
        self.assertEqual(self.e.task(repo=repo, title='冲突新活')['project'], 'shop')

    def test_stop_container_holds_aliased_tasks(self):
        """主人 /stop shop：仓库归 shop 的老任务 shop-admin#N 真的变成 waiting 加 held；/stop 写旧短名 shop-admin 也停得住。"""
        second = self.e.work / 'shop-admin'
        t = self.e.task(project='shop-admin', repo=str(second), num=7)   # 合并前在跑的老任务
        self.merge()
        self.t.update(t['id'], status='running', _force=True)
        self.b.hold_project('shop', True)
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('held')), ('waiting', True))   # 断言任务状态，不只断言回执
        self.b.hold_project('shop', False)
        self.t.update(t['id'], status='running', _force=True)
        self.b.hold_project('shop-admin', True)   # 旧短名也停得住（先归到容器再停）
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('held')), ('waiting', True))
        st = json.loads((self.e.inst / 'state' / 'team3.json').read_text(encoding='utf-8'))
        self.assertIn('shop', st.get('held') or {})   # 停工记的是容器名

    def test_report_finds_container_lead(self):
        """shop-admin 成员的回报找 shop 的负责人：parent_of 经 lead_of 的别名解析归到容器的主负责人。"""
        second = self.merge()
        self.cmd('project', do='set', project='shop', member='负责人')   # 条目已写，换个真负责人名字挂上（幂等）
        m = self.add('Amy')
        d = json.loads((self.e.inst / 'state' / 'members.json').read_text(encoding='utf-8'))
        for k, v in d['members'].items():
            if v.get('name') == 'Amy': v['project'], v['repo'] = 'shop-admin', str(second)
        (self.e.inst / 'state' / 'members.json').write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        m = self.M.get(self.me, 'Amy')
        lead = self.M.lead_of(self.me, 'shop-admin')
        self.assertIsNotNone(lead, '旧短名按别名归到 shop，找得到主负责人')
        self.assertEqual(self.M.parent_of(self.me, m), lead['name'])   # 回报的上级是容器（shop）的负责人

    def test_board_groups_under_container(self):
        """看板展示按归属归组：shop-admin 的活归在 shop 下，不出现 shop-admin 的分组。"""
        second = self.e.work / 'shop-admin'
        self.e.task(project='shop-admin', repo=str(second), num=7, title='老活')
        self.merge()
        b = self.b.team.board(self.t)
        self.assertIn('shop', b)
        self.assertNotIn('shop-admin：', b)   # 分组行没有旧短名（任务编号的 ref 里 shop-admin#7 照旧出现，永不改写）
        self.assertIn('shop-admin#', b)   # 编号永不改写，ref 照旧带旧短名

    def test_task_ref_lookup_and_numbering(self):
        """/task shop-admin#7 照原编号查得到（记录不改写）；新活在 shop-admin 的仓库派出来编号是 shop#N。"""
        second = self.e.work / 'shop-admin'
        A.git_repo(second, self.e.base / 'shop-admin.git')
        t = self.e.task(project='shop-admin', repo=str(second))   # 合并前的老任务：编号永远不改写
        self.assertTrue(self.t.ref(t).startswith('shop-admin#'), self.t.ref(t))
        ref_before = self.t.ref(t)
        self.merge()
        self.assertEqual(self.t.ref(self.t.load(t['id'])), ref_before)   # 合并不改写编号
        self.assertEqual(self.M.proj_of(self.me, str(second)), 'shop')   # 编号短名照条目（写了 repos）
        n2 = self.e.task(project=None, repo=str(second), title='新活')
        self.assertEqual(n2['project'], 'shop')
        self.assertTrue(str(self.t.ref(n2)).startswith('shop#'))

    def legacy_entry_shape(self, alias=False):
        """条目 proj、目录 dirrepo、任务历史 legacy、配置别名 shop 分开的老实例形状。返回 (仓库, 老任务)。"""
        repo = self.e.work / 'dirrepo'
        A.git_repo(repo, self.e.base / 'dirrepo.git')
        old = self.e.task(repo=str(repo), title='老任务')
        self.t.update(old['id'], project='legacy', num=2, status='running', _force=True)
        self.M.psave(self.me, {'proj': {'lead': '负责人', 'repo': str(repo)}})   # 旧形状：只有 repo，没有 repos
        if alias: self.t.ALIASES[os.path.realpath(str(repo))] = 'shop'
        return str(repo), self.t.load(old['id'])

    def test_single_repo_instance_unchanged(self):
        """单仓库老实例（没有 repos）：条目名不盖任务历史；origin/main 上核过的期望是 legacy#3、看板归 legacy、/stop legacy 停两件。"""
        repo, old = self.legacy_entry_shape()
        new = self.e.task(repo=repo, title='新任务')
        self.assertEqual((new['project'], new['num'], self.t.ref(new)), ('legacy', 3, 'legacy#3'))
        board = self.b.team.board(self.t)
        self.assertIn('legacy：', board)
        self.assertNotIn('proj：', board)
        self.b.hold_project('legacy', True)
        got = [(t['status'], t.get('held')) for t in self.t.all_tasks() if t.get('repo') == repo]
        self.assertEqual(got, [('waiting', True), ('waiting', True)])
        self.b.hold_project('legacy', False)

    def test_single_repo_instance_config_alias_still_wins(self):
        """同一老实例配了 tasks.project_alias：origin/main 上核过的期望是别名优先，新活 shop#1，条目 proj 不盖它。"""
        repo, old = self.legacy_entry_shape(alias=True)
        new = self.e.task(repo=repo, title='别名新任务')
        self.assertEqual((new['project'], new['num'], self.t.ref(new)), ('shop', 1, 'shop#1'))

class MultiRepoDispatchPermTest(Base):
    """成员派活（bridge_marks dispatch）：项目主负责人可以在自己项目的任何仓库派活；普通成员照旧只能在自己的仓库派。"""

    def merge(self):
        second = self.e.work / 'shop-admin'
        A.git_repo(second, self.e.base / 'shop-admin.git')
        d = {'shop': {'lead': '负责人', 'repo': str(self.repo), 'repos': [str(self.repo), str(second)], 'aliases': ['shop-admin']}}
        self.M.psave(self.me, d)
        md = json.loads((self.e.inst / 'state' / 'members.json').read_text(encoding='utf-8'))
        for v in md['members'].values():
            if v.get('name') == '负责人': v['project'] = 'shop'   # 合并命令（写侧，下一块）本来就把成员的组织归属改写到容器；读侧测试用对齐后的真实状态
        (self.e.inst / 'state' / 'members.json').write_text(json.dumps(md, ensure_ascii=False), encoding='utf-8')
        return str(second)

    def dispatch_block(self, repo, title='验证权限的活'):
        return f"我这么派。\n\n[派活]\n仓库: {repo}\n标题: {title}\n角色: 工匠\n任务书:\n照做"

    def test_lead_can_dispatch_in_any_repo_of_project(self):
        second = self.merge()
        self.e.wake_lead('shop')
        head, outs = self.e.as_lead(self.dispatch_block(second), project='shop')
        txt = '\n'.join(str(o.get('ok') or o.get('err') or '') for o in outs)
        self.assertNotIn('不是', txt, f"主负责人在项目的第二个仓库派活不该被拦：{txt}")
        self.assertIn('验证权限的活', '\n'.join(self.e.out()) + txt + str([x.get('title') for x in self.t.all_tasks()]))

    def test_plain_member_only_own_repo(self):
        """普通成员在项目的另一个仓库派活被拦：项目多仓库不等于成员能读写别的仓库（权限一处不放宽）。"""
        second = self.merge()
        self.add('Amy', line='文档')   # 普通成员（不是主负责人，名下有一条线才派得了活），仓库是自己的 self.repo
        origin = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_x', 'key': 'p2p:oc_p'}
        m = self.M.get(self.me, 'Amy')
        t = self.t.members.fire(self.t, m, '（测试）', '做', origin, extra={'requester': {'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True}, 'chat': True})
        self.t.update(t['id'], status='running', turn=1)
        import legacy_marks
        for repo, blocked in ((second, True), (str(self.repo), False)):
            head, recs = legacy_marks.translate(self.dispatch_block(repo, '权限验证' + ('被拦' if blocked else '照派')), True, self.b)
            outs = [self.b.task_cmd({'task': t['id'], 'type': 'task'}, r['op'], {k: v for k, v in r.items() if k != 'op'}) for r in recs]
            txt = '\n'.join(str(o.get('ok') or o.get('err') or '') for o in outs)
            if blocked: self.assertIn('自己的仓库', txt)
            else: self.assertNotIn('自己的仓库', txt)   # 自己的仓库照派（多仓库没有收紧普通成员原有的能力）

    def test_plain_member_registered_second_repo_can_dispatch(self):
        """第二个仓库只登记在成员档案里（projects.json 没写）：普通成员照主干能在自己的这个仓库派活，不多收紧。"""
        second = self.e.work / 'memberrepo'
        A.git_repo(second, self.e.base / 'memberrepo.git')
        ok, msg = self.cmd('member', do='add', name='Amy', repo=str(second), intro='测试成员', objective='把活做好', line='文档')
        self.assertTrue(ok, msg)
        TB.edit_member(self.t, 'Amy', project='proj')   # 老档案：组织上已经归 proj，仓库是 projects.json 没写的第二个
        origin = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_x', 'key': 'p2p:oc_p'}
        m = self.M.get(self.me, 'Amy')
        t = self.t.members.fire(self.t, m, '（测试）', '做', origin, extra={'requester': {'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True}, 'chat': True})
        self.assertTrue(t, getattr(t, 'why', ''))
        self.assertEqual((t['project'], t['repo']), ('proj', str(second)))
        self.t.update(t['id'], status='running', turn=1)
        import legacy_marks
        head, recs = legacy_marks.translate(self.dispatch_block(str(second), '档案仓库照派'), True, self.b)
        outs = [self.b.task_cmd({'task': t['id'], 'type': 'task'}, r['op'], {k: v for k, v in r.items() if k != 'op'}) for r in recs]
        txt = '\n'.join(str(o.get('ok') or o.get('err') or '') for o in outs)
        self.assertNotIn('自己的仓库', txt)
        self.assertNotIn('不是 proj 这个项目', txt)

class MultiRepoCacheAndCorruptTest(Base):
    """缓存防御和损坏失败关闭（5.6 返工第 3 条）。"""

    def test_cache_result_not_corruptible_by_caller(self):
        """缓存返回的东西调用方改不坏：改了拿到手的字典和清单，下一次读还是文件的真相。"""
        second = self.e.work / 'shop-admin'
        d = {'shop': {'lead': '负责人', 'repo': str(self.repo), 'repos': [str(self.repo), str(second)], 'aliases': ['shop-admin']}}
        self.M.psave(self.me, d)
        got = self.M.container_of_repo(self.me, str(second))
        self.assertEqual(got, 'shop')
        # 调用方改坏拿到手的东西：直接改缓存暴露面（借 container_of_task 走的内部缓存）
        d2 = self.M._projects_cached(self.me)[0]
        d2['shop']['repos'] = []
        d2['evil'] = {'repos': [str(second)]}
        self.assertEqual(self.M.container_of_repo(self.me, str(second)), 'shop', '调用方改坏拿到手的缓存不影响下一次解析')
        names = self.M.active_projects(self.me)
        names.append('evil')
        self.assertNotIn('evil', self.M.active_projects(self.me))

    def test_corrupt_projects_file_fails_closed(self):
        """projects.json 读不出来（损坏）照旧失败关闭：projects_file_error 报得出；归属解析不往宽处走——
        不认出的容器退回记录自己的 project，派活闸门照旧拦，不因为读不出就把别名的、容器的权限放宽。"""
        good = (self.e.inst / 'state' / 'projects.json').read_text(encoding='utf-8')
        (self.e.inst / 'state' / 'projects.json').write_text('{损坏的 json', encoding='utf-8')
        try:
            self.assertIn('损坏', self.M.projects_file_error(self.me))   # 损坏报得出（照旧失败关闭，不静默当空文件）
            t = {'repo': str(self.repo), 'project': 'shop-admin'}
            self.assertEqual(self.M.container_of_task(self.me, t), 'shop-admin')   # 退回记录自己，不往宽处猜容器
            self.assertEqual(self.M.container_of_repo(self.me, str(self.repo)), '')   # 读不出来不认归属，宁可退回窄处
            self.assertIs(self.M.project_held(self.me, 'proj'), False)   # 损坏时不崩、按没停工算（停工键和 projects.json 无关）
        finally:
            (self.e.inst / 'state' / 'projects.json').write_text(good, encoding='utf-8')
        self.assertEqual(self.M.projects_file_error(self.me), '')

