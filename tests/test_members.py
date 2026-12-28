"""成员、线、触发器、权限、token 策略和产品说明（4.0）。

Input:  test_accept_flow 的临时实例（scaffold 生成；Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from bases import OWNER  # noqa: E402
import bases as TB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class Base(unittest.TestCase):
    LANG = None   # 子类写成 'en' 就生成英文实例

    @property
    def notes(self):
        """4.1：成员项目外权限走权限请求，发给主人的是请求的文字版。"""
        P = self.me._mod('perms')
        return [P.text_of(self.me, x) for x in P.load(self.me)['reqs'] if x['exec']['type'] == 'member']

    def setUp(self):
        def patch(c):
            c['tasks'].setdefault('agents', {})['agy'] = {'model': 'gemini-4-neon-medium', 'repos': ['*']}
            c['webhook'] = {'sources': {'gh': {'kind': 'hmac', 'secret': 's' * 32}}}
            if self.LANG: c['language'] = self.LANG
        self.e = A.Inst(self, patch)
        A.vendor_fakes(self.e)   # member add 要 agy/devin 真的可用：夹具装假程序、种好默认模型
        self.b, self.t = self.e.b, self.e.t
        self.M = self.t.members
        self.me = self.t._me()
        self.repo = str(self.e.repo)
        self.e.task(status='done')   # 有 proj 这个项目
        self.shared = str(self.e.work / 'shared'); os.makedirs(self.shared)
        self.t.T['sibling_warm_min'] = 55
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}

    def cmd(self, op, ctx=None, **req):
        return self.M.command(self.me, op, req, ctx or self.ctx)

    def add(self, name='Max', **kw):
        kw.setdefault('intro', '测试成员'); kw.setdefault('objective', '把活做好')
        ok, msg = self.cmd('member', do='add', name=name, repo=self.repo, **kw)
        self.assertTrue(ok, msg)
        return self.M.get(self.me, name)

    def legacy(self, name, sc, member='', status='running'):
        """造一个升级前形状的任务（origin/main 的形状）：范围是共享文件，任务记录没有 scope_kind、scope_member。返回 (任务, 源范围路径)。"""
        sp = self.e.work / f'legacy-{name}.json'; sp.write_text(json.dumps(sc), encoding='utf-8')
        t = self.e.task(member=member, thing='旧-' + name, status=status, owner=False, scope=str(sp),
                        requester={'channel': 'feishu', 'id': 'trigger', 'name': name, 'owner': False})
        tp = Path(self.t.tdir(t['id'])) / 'task.json'
        obj = json.loads(tp.read_text(encoding='utf-8')); obj.pop('scope_kind', None); obj.pop('scope_member', None); obj['scope'] = str(sp)
        tp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
        return self.t.load(t['id']), sp

    def decisions(self, kind):
        p = Path(self.e.inst) / 'state' / 'decisions.jsonl'
        return [d for d in (json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()) if d.get('kind') == kind]

    def pending_member_pid(self, member):
        """这个成员的项目外权限申请对应的权限请求编号（还在等主人定的最后一个）。"""
        return [x['id'] for x in self.me._mod('perms').load(self.me)['reqs'] if x['exec']['type'] == 'member' and x.get('subject') == member][-1]


class MemberTest(Base):
    def test_coordinator_template_is_gone(self):
        """5.0：协调模板跟着项目经理会话取消，新建退回；老实例里已有的由迁移处理。"""
        ok, msg = self.cmd('member', do='add', name='经理', repo=self.repo, intro='测试成员', objective='把活做好', template='协调')
        self.assertFalse(ok); self.assertIn('取消', msg); self.assertNotIn('项目经理', msg)
        self.assertIsNone(self.M.get(self.me, '经理'))

    def test_add_list_show_retire(self):
        m = self.add('Max', template='调研', line='X运营', kind='常驻')
        self.assertEqual((m['template'], m['role'], m['line'], m['session'], m['project']), ('调研', '产品', 'X运营', '接着', 'proj'))
        self.assertIn('Max', self.cmd('member', do='list')[1])
        self.assertIn('常驻线', self.cmd('line', do='list')[1])
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y')
        self.assertFalse(ok); self.assertIn('已经有叫 Max', msg)
        self.assertFalse(self.cmd('member', do='add', name='有 空格', repo=self.repo, intro='x', objective='y')[0])
        self.assertFalse(self.cmd('member', do='add', name='Z', repo=self.repo, template='乱写', intro='x', objective='y')[0])
        self.assertFalse(self.cmd('member', do='add', name='Z', repo=self.repo, agent='zcode', intro='x', objective='y')[0])   # 实例没配 zcode
        self.assertIn('X运营', self.cmd('member', do='show', name='Max')[1])
        ok, msg = self.cmd('member', do='retire', name='Max', why='不要了')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, 'Max')['status'], 'retired')
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y')
        self.assertTrue(ok, msg)   # #134：退场的成员不占名字。它的键还占着，新成员的键是 Max-2、名字是 Max
        self.assertEqual((TB.member(self.t, 'Max')['name'], TB.member(self.t, 'Max')['status']), ('Max-2', 'active'))
        self.assertEqual(self.M.resolve(self.me, 'Max'), 'Max-2')

    def test_member_tools_nonshell_spec_rejected(self):
        """secfix D：非 shell 的 Tool(spec)（Read(/safe/*)）和空限定 Bash() 都执行不了，建成员当场拒，不许静默放宽成整个工具。"""
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y', tools='Read(/safe/*)')
        self.assertFalse(ok, msg)
        self.assertIn('Bash(git:*)', msg)
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y', tools='Bash()')
        self.assertFalse(ok, msg)
        self.assertIn('空限定', msg)
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y', tools='Bash(*)')
        self.assertFalse(ok, msg)
        self.assertIn('通配', msg); self.assertIn('Bash(git:*)', msg)
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y', tools='Bash(GIT:*)')
        self.assertFalse(ok, msg)
        self.assertIn('大小写', msg); self.assertIn('Bash(git:*)', msg)
        ok, msg = self.cmd('member', do='add', name='Max2', repo=self.repo, intro='x', objective='y', tools='Read Bash(git:*)')
        self.assertTrue(ok, msg)

    def test_member_tools_malformed_shell_spec_rejected(self):
        """secfix4-5：Bash(git :*)（名字和冒号之间有空格等畸形写法）建成员当场拒。钩子按空白切词再比前缀，它和 Bash(git:*) 一个意思，
        留在档案里等于把整个 git 都给了出去（-c、clone 都拦不住）。"""
        for bad in ('Bash(git :*)', 'Bash(git  status:*)'):
            with self.subTest(tool=bad):
                ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, intro='x', objective='y', tools=bad)
                self.assertFalse(ok, msg)
                self.assertIn('Bash(git:*)', msg); self.assertIn('冒号', msg)
        self.assertFalse(self.M.resolve(self.me, 'Max'), '拒了就不留成员')

    def test_members_card_warns_about_legacy_invalid_scope_tools(self):
        """升级前档案里已经存下的无效限定不再生效，/members 的文字版和卡片提示都提醒主人改。"""
        m = self.add('Max', tools='Read Bash(git:*)')
        with self.M.editing(self.me) as (ms, _d):
            ms[m['name']]['perms']['tools'] = ['Read(/safe/*)', 'Bash()']
        key = self.M.resolve(self.me, 'Max')
        m = self.M.get(self.me, key)
        self.assertEqual(self.M.invalid_scope_tools(self.me, m), ['Read(/safe/*)', 'Bash()'])
        facts = self.b.member_facts(self.me, m, {})
        self.assertIn('范围-工具', facts['hint'])
        self.assertIn('Read(/safe/*)', facts['hint'])
        self.assertIn('范围-工具', facts['hint_card'])
        self.assertIn('Bash()', facts['hint_card'])

    def test_only_owner_chain_writes_and_lead_only_own_project(self):
        ro = dict(self.ctx, write=False)
        ok, msg = self.cmd('member', ro, do='add', name='Max', repo=self.repo, intro='x', objective='y')
        self.assertFalse(ok); self.assertIn('主人私聊', msg)
        self.assertTrue(self.cmd('member', ro, do='list')[0])   # 看可以
        other = dict(self.ctx, project='别的项目', by='别的项目 的负责人')
        self.assertIn('只能建自己项目', self.cmd('member', other, do='add', name='Max', repo=self.repo, intro='x', objective='y')[1])

    def test_line_failure_and_perm_sections_are_separate_sentences(self):
        """回执分段：线没开成这句自己结束，“权限：”不粘在它尾巴上。"""
        self.add('Max', line='X运营')
        ok, msg = self.cmd('member', do='add', name='Min', repo=self.repo, intro='x', objective='y', line='X运营', mcp='gmail', why='要读邮件')
        self.assertTrue(ok, msg)
        self.assertIn('线没开成：', msg)
        seg, _, _rest = msg.partition('权限：')
        self.assertTrue(seg.rstrip().endswith('。'), f'线没开成这句要自己成句：{seg!r}')

    def test_retire_refuses_while_busy(self):
        self.add('Max', line='L1')
        self.e.task(member='Max', thing='L1', status='running')
        ok, msg = self.cmd('member', do='retire', name='Max')
        self.assertFalse(ok); self.assertIn('没收的任务', msg)

    def test_feishu_app_binding_is_owner_only_unique_visible_and_reversible(self):
        """R7：成员档案绑一个飞书应用；/members 看得到。只有主人这条链能改，一个在岗成员不能抢别人绑着的应用，写 无 解绑。"""
        apps = self.t.CFG['channels']['feishu'].setdefault('apps', [])
        apps.append({'name': 'ops', 'credentials': 'state/feishu-ops.json', 'bot_open_id': 'ou_bot_ops'})
        m = self.add('Max', line='L成员')
        ok, msg = self.cmd('member', do='set', name='Max', **{'feishu-app': 'ops'})
        self.assertTrue(ok, msg)
        self.assertEqual('ops', self.M.get(self.me, 'Max').get('feishu_app'))
        self.assertIn('飞书机器人 ops', self.cmd('member', do='list')[1])
        other = self.add('Nina', parent='Max')
        ok, msg = self.cmd('member', do='set', name='Nina', feishu_app='ops')
        self.assertFalse(ok); self.assertIn('已经绑给 Max', msg)
        ok, msg = self.cmd('member', do='set', name='Nina', feishu_app='nosuch')
        self.assertFalse(ok); self.assertIn('没有飞书应用 nosuch', msg)
        ok, msg = self.cmd('member', do='set', name='Nina', feishu_app='main')
        self.assertFalse(ok); self.assertIn('主应用', msg); self.assertIn('不能绑给成员', msg)
        ok, msg = self.cmd('member', do='add', name='MainBot', repo=self.repo, intro='测试成员', objective='把活做好', feishu_app='main')
        self.assertFalse(ok); self.assertIn('不能绑给成员', msg)
        self.assertIsNone(self.M.get(self.me, 'MainBot'))
        sub = dict(self.ctx, caller='Max')
        ok, msg = self.cmd('member', sub, do='set', name='Nina', feishu_app='main')
        self.assertFalse(ok); self.assertIn('只能主人改', msg)
        ok, msg = self.cmd('member', do='set', name='Max', feishu_app='无')
        self.assertTrue(ok, msg)
        self.assertEqual('', self.M.get(self.me, 'Max').get('feishu_app'))


class OnboardingCommandTest(Base):
    def test_projects_init_creates_member_and_project_lead(self):
        """/projects init：一步建成员并指定主负责人；重复发不再建第二个。"""
        repo = self.e.work / 'other'
        A.git_repo(repo, self.e.base / 'other.git')
        r = self.b.service_command(self.e.ev(f'/projects init {repo} Nova'))
        self.assertIn('主负责人 Nova 建好了', r); self.assertIn('下一步', r)
        self.assertEqual((self.M.lead_of(self.me, 'other') or {}).get('name'), 'Nova')
        self.assertEqual((self.M.get(self.me, 'Nova') or {}).get('repo'), str(repo))
        again = self.b.service_command(self.e.ev(f'/projects init {repo} Nova'))
        self.assertIn('已经有主负责人 Nova', again)
        self.assertEqual(len([m for m in self.M.live(self.me) if m['project'] == 'other']), 1)

    def test_projects_init_is_owner_private_only(self):
        repo = self.e.work / 'other2'
        A.git_repo(repo, self.e.base / 'other2.git')
        self.assertIn('只有', self.b.service_command(self.e.ev(f'/projects init {repo}', sender='ou_mate')))
        self.assertIn('私聊', self.b.service_command(self.e.ev(f'/projects init {repo}', chat='oc_g', chat_type='group')))
        self.assertIsNone(self.M.lead_of(self.me, 'other2'))

    def test_projects_init_auto_name_skips_member_alias(self):
        """不写成员名：名字表第一个已经被别名占着时，/projects init 取下一个，不把被占的名字当显式名传下去。"""
        table = self.M._table_names(self.me)
        self.add('Max')
        ok, msg = self.M.alias_add(self.me, 'Max', table[0], by='小王')
        self.assertTrue(ok, msg)
        repo = self.e.work / 'aliasinit'
        A.git_repo(repo, self.e.base / 'aliasinit.git')
        r = self.b.service_command(self.e.ev(f'/projects init {repo}'))
        self.assertIn('主负责人 ' + table[1] + ' 建好了', r)
        self.assertEqual((self.M.lead_of(self.me, 'aliasinit') or {}).get('name'), table[1])


    def test_projects_init_quotes_control_chars_and_atomic_write(self):
        """审查回归：路径按 shell 引号解析；换行/控制字符回用法错误；projects.json 写不了时不留半个成员。"""
        repo = self.e.work / 'space repo'; A.git_repo(repo, self.e.base / 'space.git')
        r = self.b.service_command(self.e.ev(f'/projects init "{repo}" Nova2'))
        self.assertIn('主负责人 Nova2 建好了', r); self.assertEqual((self.M.get(self.me, 'Nova2') or {}).get('project'), 'space-repo')
        nl = self.e.work / 'line\nfeed'
        r = self.b.service_command(self.e.ev("/projects init '" + str(nl) + "' Neo"))
        self.assertIn('用法：', r); self.assertIsNone(self.M.get(self.me, 'Neo'))
        bad = self.e.work / 'notgit'; bad.mkdir(exist_ok=True)
        r = self.b.service_command(self.e.ev(f'/projects init {bad} X'))
        self.assertIn('仓库不对', r); self.assertIsNone(self.M.get(self.me, 'X'))
        half = self.e.work / 'half'; A.git_repo(half, self.e.base / 'half.git')
        pp = self.e.inst / 'state' / 'projects.json'
        if pp.exists(): pp.unlink()
        pp.mkdir()
        r = self.b.service_command(self.e.ev(f'/projects init {half} Half'))
        self.assertIn('指定主负责人没成功', r); self.assertIn('没有建成员', r)
        self.assertIsNone(self.M.get(self.me, 'Half')); self.assertIsNone(self.M.lead_of(self.me, 'half'))

    def test_projects_init_member_defaults_match_controller_created_lead(self):
        """/projects init 建出的成员，权限、范围、智能体、模型、会话和上级与主控用 member+project 两步建的一致。"""
        natural = self.e.work / 'natural'; A.git_repo(natural, self.e.base / 'natural.git')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('member', do='add', name='Natural', repo=str(natural), intro='natural 的主负责人', objective='把这个项目的活拆好、派好、验收到位')
        self.assertTrue(ok, msg)
        ok, msg = self.cmd('project', do='set', project='natural', member='Natural')
        self.assertTrue(ok, msg)
        mine = self.e.work / 'bymenu'; A.git_repo(mine, self.e.base / 'bymenu.git')
        r = self.b.service_command(self.e.ev(f'/projects init {mine} MenuMade'))
        self.assertIn('主负责人 MenuMade 建好了', r)
        a, b = self.M.get(self.me, 'Natural'), self.M.get(self.me, 'MenuMade')
        keys = ('template', 'role', 'agent', 'model', 'effort', 'perms', 'parent', 'session', 'token')
        self.assertEqual({k: a.get(k) for k in keys}, {k: b.get(k) for k in keys})
        self.assertEqual((b.get('project'), (self.M.lead_of(self.me, 'bymenu') or {}).get('name')), ('bymenu', 'MenuMade'))

    def test_projects_init_and_help_are_english_in_english_instance(self):
        """英文实例：/projects init 的原因、默认成员名和 /help 不夹中文。"""
        e = A.Inst(self, cfg_patch=lambda c: c.update(language='en'), lead=False)
        repo = e.work / 'engrepo'; A.git_repo(repo, e.base / 'engrepo.git')
        cjk = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
        r1 = e.b.service_command(e.ev(f'/projects init {e.work / "missing"} Max'))
        r2 = e.b.service_command(e.ev(f'/projects init {repo} bad/name'))
        r3 = e.b.service_command(e.ev(f'/projects init {repo}'))
        help_text = e.b.help_text(e.ev('/help'), True) + '\n' + e.b.help_text(e.ev('/help'), True, 'all')
        self.assertIn('not a git repository', r1); self.assertIn('member names must be', r2)
        self.assertIn('Max is now the project lead for engrepo', r3)   # 不写成员名：从英文名字表里取第一个没被占用的，回执写明
        self.assertIn('from its built-in name list', r3)
        self.assertEqual(e.t.members.resolve(e.t._me(), 'Max'), 'Max')
        for text in (r1, r2, r3, help_text): self.assertIsNone(cjk.search(text), text[:500])


class EmptyStateTest(unittest.TestCase):
    def test_empty_states_give_the_next_step(self):
        """没有成员、项目、任务、定时任务和团队记录时，回执都带一句下一步。"""
        e = A.Inst(self, lead=False)
        for text in (e.b.members_text(), e.b.projects_text()):
            self.assertIn('下一步', text); self.assertIn('/projects init', text)
        self.assertIn('下一步', e.b.tasks_text([]))
        st = e.b.status_text(e.ev('/status'))
        self.assertIn('下一步', st); self.assertIn('/projects init', st)
        team = e.b.team_view()
        self.assertIn('下一步', team); self.assertIn('先派一件事', team)


class LineTest(Base):
    def test_dispatch_line_goes_to_member_and_unknown_line_rejected(self):
        self.add('Max', agent='devin', model='swe-2-1-max', effort='medium', line='X运营')
        f, err = self.M.dispatch_fields(self.me, {'line': 'X运营'}, self.repo)
        self.assertEqual(err, '')
        self.assertEqual((f['thing'], f['member'], f['agent'], f['agent_model'], f['effort']), ('X运营', 'Max', 'devin', 'swe-2-1-max', 'medium'))
        f, err = self.M.dispatch_fields(self.me, {'line': '没这条'}, self.repo)
        self.assertIsNone(f); self.assertIn('没有“没这条”这条线', err); self.assertIn('X运营', err)
        f, err = self.M.dispatch_fields(self.me, {'thing': 'X运营'}, self.repo)   # 老写法的名字正好是线：照交
        self.assertEqual(f['member'], 'Max')
        self.assertEqual(self.M.dispatch_fields(self.me, {'thing': '随便一件事'}, self.repo), ({}, ''))   # 不是线：照老规矩
        ok, msg = self.cmd('line', do='close', name='X运营', repo=self.repo, why='做完了')
        self.assertTrue(ok, msg); self.assertIn('Max 跟着退场', msg)
        f, err = self.M.dispatch_fields(self.me, {'line': 'X运营'}, self.repo)
        self.assertIn('已经收了', err)

    def test_dispatch_one_with_line(self):
        self.add('Max', line='文档', model='opus', effort='high')
        d = self.t.directive_of({'title': '补一节', 'repo': self.repo, 'text': '把安装一节补上', 'verify': '无', 'line': '文档'})
        out = self.b.dispatch_one(self.e.ev('x'), d)
        t = [x for x in self.t.all_tasks() if x['title'] == '补一节'][-1]
        self.assertEqual((t['member'], t['thing'], t['model'], t['effort']), ('Max', '文档', 'opus', 'high'))
        self.assertIn('交给 Max', out)
        d = self.t.directive_of({'title': '乱派', 'repo': self.repo, 'text': 'x', 'verify': '无', 'line': '不存在'})
        self.assertIn('派活没成', str(self.b.dispatch_one(self.e.ev('x'), d)))   # 失败是 FailText 结果对象：取 str() 判内容
        self.assertFalse([x for x in self.t.all_tasks() if x['title'] == '乱派'])
        d = self.t.directive_of({'title': '老写法', 'repo': self.repo, 'text': 'x', 'verify': '无', 'thing': '杂事'})
        self.assertIn('--thing 是老写法', str(self.b.dispatch_one(self.e.ev('x'), d)))

    def test_dispatch_block_carries_this_rounds_attachments(self):
        """[派活] 块建的任务也记下这一轮消息带的附件（开工时拷进工作树）；主人私聊里的附件不给同事发起的。"""
        self.add('Max', line='文档', model='opus', effort='high')
        d = self.t.directive_of({'title': '补两节', 'repo': self.repo, 'text': '把安装两节补上', 'verify': '无', 'line': '文档'})
        pub = self.e.inst / 'inbox' / '群里的.png'; pub.parent.mkdir(parents=True, exist_ok=True); pub.write_bytes(b'PUB')
        self.b.dispatch_one(dict(self.e.ev('x'), files=[str(pub)]), d)
        t = [x for x in self.t.all_tasks() if x['title'] == '补两节'][-1]
        self.assertEqual([str(pub)], t.get('attachments'))
        sec = self.e.inst / 'inbox' / 'private' / '私密的.png'; sec.parent.mkdir(parents=True, exist_ok=True); sec.write_bytes(b'SEC')
        d2 = self.t.directive_of({'title': '补三节', 'repo': self.repo, 'text': '把安装三节补上', 'verify': '无', 'line': '文档'})
        self.b.dispatch_one(dict(self.e.ev('x', sender='ou_mate'), owner=False, files=[str(sec)]), d2)
        t2 = [x for x in self.t.all_tasks() if x['title'] == '补三节'][-1]
        self.assertEqual([], t2.get('attachments') or [], '同事发起的任务不带主人私聊里的附件')

    def test_member_dispatch_inherits_the_parents_attachments(self):
        """负责人再 [派活]：子任务沿用上级任务记的附件（开工时拷进自己的工作树、写进提示）；上级不是主人私聊发起的，主人私聊里的附件不沿下去。"""
        self.add('Max', line='文档', model='opus', effort='high')
        pub = self.e.inst / 'inbox' / '群里的.png'; pub.parent.mkdir(parents=True, exist_ok=True); pub.write_bytes(b'PUB')
        d = self.t.directive_of({'title': '总活', 'repo': self.repo, 'text': '把安装两节补上', 'verify': '无', 'line': '文档'})
        self.b.dispatch_one(dict(self.e.ev('x'), files=[str(pub)]), d)
        parent = [x for x in self.t.all_tasks() if x['title'] == '总活'][-1]
        self.assertEqual([str(pub)], parent.get('attachments'))
        d2 = self.t.directive_of({'title': '子活', 'repo': self.repo, 'text': '写第一节', 'verify': '无', 'line': '文档'})
        out = self.b.dispatch_one(self.b.member_ev(self.M.get(self.me, 'Max'), parent), d2)   # 成员派活：服务合成的消息，by_task 指向它自己做着的任务
        child = next((x for x in self.t.all_tasks() if x['title'] == '子活'), None)
        self.assertIsNotNone(child, out)
        self.assertEqual([str(pub)], child.get('attachments'), '子任务带上上级记的附件')
        o = parent['origin']; sec = str(self.e.inst / 'inbox' / 'private' / '私密的.png')
        self.assertEqual([str(pub), sec], self.t.attach_inherit(dict(parent, attachments=[str(pub), sec]), dict(parent, attachments=[])) if parent['requester'].get('owner') else [str(pub)])
        self.assertEqual([], self.t.attach_inherit({'attachments': [sec], 'requester': {'owner': False}, 'origin': o}, {'origin': o}), '上级不是主人私聊发起的：私聊附件不沿下去')
        self.assertEqual([], self.t.attach_inherit(dict(parent), {'origin': dict(o, chat_id='oc_other')}), '下级任务的来源会话跟上级不是同一个：不沿')

    def test_one_member_one_line(self):
        self.add('Max', line='A')
        ok, msg = self.cmd('line', do='open', name='B', member='Max')
        self.assertFalse(ok); self.assertIn('只管一条线', msg)
        self.add('Amy')
        ok, msg = self.cmd('line', do='open', name='A', member='Amy')
        self.assertFalse(ok); self.assertIn('已经由 Max 负责', msg)


class PermTest(Base):
    def test_project_default_and_outside_needs_owner(self):
        inside = str(self.e.repo / 'docs')
        m = self.add('Max', read=inside)
        self.assertEqual(self.notes, [])   # 项目里的不用批
        self.assertIn(os.path.realpath(inside), self.M.effective(self.me, m)['read'])
        out = self.shared
        ok, msg = self.cmd('member', do='set', name='Max', read=out, why='要看对照材料')
        self.assertTrue(ok, msg); self.assertIn('权限请求', msg)
        self.assertEqual(len(self.notes), 1); self.assertIn('/allow p1', self.notes[0]); self.assertIn('m1', self.notes[0]); self.assertIn('要看对照材料', self.notes[0])
        self.assertNotIn(os.path.realpath(out), self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'])   # 没批之前不给
        self.assertIn('批了', self.M.approve(self.me, 'm1'))
        self.assertIn(os.path.realpath(out), self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'])
        self.assertIn('已经批过', self.M.approve(self.me, 'm1'))

    def test_switch_to_vendor_agent_keeps_approval(self):
        """P1b MR5 句 1：Claude 下批的项目外读，成员换到 agy 后有效读路径逐项相同，不用重新批；回执照旧提示内容发给哪家。"""
        out = self.shared
        self.add('Max', read=out)
        self.M.approve(self.me, 'm1')
        before = self.M.effective(self.me, self.M.get(self.me, 'Max'))['read']
        self.assertTrue(before)
        ok, msg = self.cmd('member', do='set', name='Max', agent='agy')
        self.assertTrue(ok, msg)
        self.assertNotIn('要重新批', msg); self.assertIn('照旧有效', msg); self.assertIn('Google', msg)
        m = self.M.get(self.me, 'Max')
        self.assertEqual(self.M.effective(self.me, m)['read'], before)
        self.assertEqual(self.M.approved(self.me, m).get('agent'), 'claude', '批准记录里的 agent 只是当时的审计，留着')
        self.assertEqual(len([x for x in self.M.load(self.me)['approvals'] if x['status'] == 'approved']), 1, '没有新的待批')

    def test_switch_back_to_claude_keeps_approval_too(self):
        """P1b MR5 句 2：反向从 agy 换回 Claude 也一样，没有“换 Claude 不失效、换别家失效”的不对称。"""
        out = self.shared
        self.add('Rex', read=out, agent='agy')
        self.M.approve(self.me, 'm1')
        on_agy = self.M.effective(self.me, self.M.get(self.me, 'Rex'))['read']
        self.assertTrue(on_agy)
        ok, msg = self.cmd('member', do='set', name='Rex', agent='claude')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'Rex'))['read'], on_agy)
        ok, msg = self.cmd('member', do='set', name='Rex', agent='devin')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'Rex'))['read'], on_agy)
        self.assertEqual(self.M.pending_ids(self.me), [], '同一份读没有重新审批')

    def test_pending_request_survives_member_agent_switch(self):
        """P1b MR5 句 7：申请以后成员换了智能体，待批的申请不作废；批准写入的是成员权限，不带 harness 条件。"""
        out = self.shared
        self.add('Max', read=out)
        self.assertEqual(self.M.pending_ids(self.me), ['m1'])
        ok, msg = self.cmd('member', do='set', name='Max', agent='agy')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.pending_ids(self.me), ['m1'], '换了智能体，申请还在')
        msg = self.M.approve(self.me, 'm1')
        self.assertIn('批了', msg)
        m = self.M.get(self.me, 'Max')
        self.assertEqual(self.M.effective(self.me, m)['read'], [os.path.realpath(out)])
        self.assertNotIn('harness', self.M.approved(self.me, m)); self.assertNotIn('condition', self.M.approved(self.me, m))

    def test_revoked_permission_tightens_live_now_and_fixed_next_task(self):
        """P1b MR5 句 8（旧语义逐字不变）：主人收回后，正在跑任务的 live 动作/设备下一次调用就收紧；读这种 fixed 的下一个任务才生效。"""
        act = LiveScopeTest.act.__get__(self)
        act('x-post'); act('x-other')
        self.add('Max', read=self.shared, actions='x-post x-other', tools='Read Bash')
        self.b.perm_decide('p1', 'once')
        t = self.e.task(member='Max', thing='x')
        frozen = json.loads(Path(t['scope']).read_text())['read']
        self.assertIn('跑完了', LiveScopeTest.outbox_act(self, t, 'x-post'))
        ok, msg = self.cmd('member', do='set', name='Max', actions='x-other', tools='Read')
        self.assertTrue(ok, msg)
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            LiveScopeTest.outbox_act(self, t, 'x-post')   # 正在跑的任务下一次调用就收紧
        self.assertIn('跑完了', LiveScopeTest.outbox_act(self, t, 'x-other'), '没收回的照用')
        self.assertIn('下一个任务', msg, '改了的 fixed 说明从下一个任务起算')
        self.assertEqual(json.loads(Path(t['scope']).read_text())['read'], frozen, '正在跑的这一轮读范围不动')
        self.assertIn(os.path.realpath(self.shared), self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'])

    def test_approved_parent_delegates_without_approval(self):
        out = self.shared
        self.add('Boss', read=out); self.M.approve(self.me, 'm1')
        n = len(self.notes)
        self.add('Kid', parent='Boss', read=os.path.join(out, 'sub'))
        self.assertEqual(len(self.notes), n)   # 盖得住：免批下放
        self.assertTrue(self.M.effective(self.me, self.M.get(self.me, 'Kid'))['read'])
        os.makedirs(self.e.work / 'other')
        self.add('Kid2', parent='Boss', read=str(self.e.work / 'other'))
        self.assertEqual(len(self.notes), n + 1)   # 超出上级的：再批

    def test_tool_names_are_normalized_before_member_record_is_written(self):
        """权限工具名写进档案前走统一入口：大小写和 shell 别名归一；带空格的 Bash(...) 限定是一个工具名；认不出的整条拒。"""
        m = self.add('Max', tools='read write bash')
        self.assertEqual(m['perms']['tools'], ['Read', 'Write', 'Bash'])
        q = self.add('Qual', tools='Read Bash(git status:*)')
        self.assertEqual(q['perms']['tools'], ['Read', 'Bash(git status:*)'])
        ok, msg = self.cmd('member', do='set', name='Max', tools='write bash')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, 'Max')['perms']['tools'], ['Write', 'Bash'])
        ok, msg = self.cmd('member', do='add', name='Bad', repo=self.repo, intro='测试成员', objective='把活做好', tools='Read NoSuchTool')
        self.assertFalse(ok)
        for word in ('NoSuchTool', 'Read', 'Bash'):
            self.assertIn(word, msg)
        self.assertIsNone(self.M.get(self.me, 'Bad'))

    def test_explicit_empty_tools_is_refused_on_add(self):
        """member add 显式传 --tools "" 当场拒：空串不是“零工具白名单”，不限工具就不带这个参数；set 里空串仍是清空这一类。"""
        for raw in ('', '   '):
            with self.subTest(raw=raw):
                ok, msg = self.cmd('member', do='add', name='Empty', repo=self.repo, intro='测试成员', objective='把活做好', tools=raw)
                self.assertFalse(ok, msg)
                self.assertIn('不限工具就别带 --tools', msg); self.assertIn('要限就写上允许的工具', msg)
                self.assertIsNone(self.M.get(self.me, 'Empty'))
        m = self.add('Plain')
        self.assertIsNone(m.get('perms'), '不带 --tools 才是不限工具（不带成员级范围）')
        self.add('Max', tools='Read Bash')
        ok, msg = self.cmd('member', do='set', name='Max', tools='', why='不用工具')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.get(self.me, 'Max')['perms']['tools'], [], 'set 里的空串仍是清空这一类')

    def test_legacy_member_tools_stay_strict_on_read_without_rewriting_disk(self):
        """升级前档案里的非规范工具名：读出来、派活范围都按原样严格翻译（拿不准就不给）；不写 tools 的改范围不把旧写法顺手改写落盘。"""
        self.add('Old', tools='Read Bash')
        mp = Path(self.e.inst) / 'state' / 'members.json'
        d = json.loads(mp.read_text(encoding='utf-8'))
        raw_tools = ['read', 'bash', 'Bash(git status:*)', 'run_command', 'Read2']
        d['members']['Old']['perms']['tools'] = list(raw_tools)
        mp.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        m = self.M.get(self.me, 'Old')
        self.assertEqual(m['perms']['tools'], raw_tools)
        self.assertEqual(self.M.effective(self.me, m)['tools'], raw_tools)
        sc = json.loads(Path(self.M.scope_file(self.me, m)).read_text(encoding='utf-8'))
        self.assertEqual(sc['tools'], raw_tools)
        self.assertEqual(sc['caps'], ['shell.exec'], '只有精确的 Bash(...) 基名能翻出 shell；小写和别名不翻')
        ok, msg = self.cmd('member', do='set', name='Old', actions='无')
        self.assertTrue(ok, msg)
        disk = json.loads(mp.read_text(encoding='utf-8'))['members']['Old']['perms']['tools']
        self.assertEqual(disk, raw_tools, '没改 tools 时旧写法不主动落盘改写')

    def test_outside_perm_request_short_writes_read_paths(self):
        """项目外权限请求发给主人的文字里，读范围统一走短写：不露机器内的绝对路径，还看得出是哪个目录。"""
        self.add('Max', read=self.shared)
        note = self.notes[-1]
        raw = os.path.realpath(self.shared)
        short = self.me.present.short_path(raw)
        self.assertNotEqual(short, raw, '夹具：这个路径在实例里要能短写')
        self.assertNotIn(raw, note)
        self.assertIn(short, note)
        self.assertIn('shared', short, '短写还看得出读的是哪个目录')

    def test_never_give_instance_dir(self):
        ok, msg = self.cmd('member', do='add', name='Max', repo=self.repo, read=str(self.e.inst), intro='x', objective='y')
        self.assertTrue(ok)
        self.assertIn('机器人自己的目录', msg)
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'Max'))['read'], [])

    def test_scoped_member_runs_with_scope_from_any_entry(self):
        out = self.shared
        self.add('Max', read=out, tools='Read Grep Glob Edit Write Bash')
        t = self.e.task(member='Max', thing='x')
        sc = json.loads(Path(t['scope']).read_text())
        self.assertEqual(sc['read'], [])   # 没批的不进范围文件
        self.M.approve(self.me, 'm1')
        t = self.e.task(member='Max', thing='x')
        sc = json.loads(Path(t['scope']).read_text())
        self.assertEqual((sc['read'], sc['member']), ([os.path.realpath(out)], 'Max'))
        self.assertEqual(self.t.run_env(t).get('FCB_SCOPE'), t['scope'])   # 聊天派的活也按成员范围拦工具
        plain = self.e.task(title='普通')
        self.assertFalse(plain.get('scope')); self.assertNotIn('FCB_SCOPE', self.t.run_env(plain))   # 不是成员的照旧


class EmptyToolsAddEnTest(Base):
    LANG = 'en'

    def test_explicit_empty_tools_receipt_is_english(self):
        ok, msg = self.cmd('member', do='add', name='Empty', repo=self.repo, intro='test member', objective='do the work', tools='')
        self.assertFalse(ok, msg)
        self.assertIn('--tools', msg); self.assertIn('allowed tools', msg)
        self.assertNotRegex(msg, r'[\u4e00-\u9fff]')


class AcpScopedShellTest(Base):
    def test_agy_acp_scoped_shell_refused_at_creation_and_at_scope_change(self):
        """agy 走 ACP 时带范围（读边界）又有 shell 的成员：ACP 改不了 shell 参数，钩子改写做不了，硬边界保证不了——
        建成员和改范围当场拒并说清，不等到派活才失败；去掉 Bash 或换 stream-json 就能建。"""
        self.t.T['agents']['agy'].update(transport='acp')
        try:
            ok, msg = self.cmd('member', do='add', name='Sh1', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', read=self.shared, tools='Read Bash')
            self.assertFalse(ok, '带读边界又有 shell 的 agy ACP 成员不该建成')
            self.assertIn('ACP', msg); self.assertIn('shell', msg)
            ok, msg = self.cmd('member', do='add', name='Sh2', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', read=self.shared, tools='Read')
            self.assertTrue(ok, msg)   # 没有 shell：读边界靠钩子核，能建
            ok, msg = self.cmd('member', do='set', name='Sh2', tools='Read Bash', why='要跑命令')
            self.assertFalse(ok, '改范围加上 shell 也该当场拒')
            ok, msg = self.cmd('member', do='set', name='Sh2', tools='Read Write', why='要改文件')
            self.assertTrue(ok, msg)   # 不涉 shell 的改范围不受影响
        finally: self.t.T['agents']['agy'].pop('transport', None)
        ok, msg = self.cmd('member', do='add', name='Sh3', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', read=self.shared, tools='Read Bash')
        self.assertTrue(ok, msg)   # stream-json：钩子能改写，能建

    def test_agy_acp_variant_shell_spelling_hits_acp_refusal_after_normalization(self):
        """变体写法先归一成 shell 再进 ACP 判断：ACP 下回的是 ACP 这两条出路，不是等到派活才把名字丢掉。"""
        self.t.T['agents']['agy'].update(transport='acp')
        try:
            ok, msg = self.cmd('member', do='add', name='ShV', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', read=self.shared, tools='Read run_command')
            self.assertFalse(ok, msg)
            for word in ('ACP', 'shell', 'Bash', 'stream-json'):
                self.assertIn(word, msg)
        finally: self.t.T['agents']['agy'].pop('transport', None)


QUAL = 'Read Write Bash(git:*)'


class ShellQualifierTest(Base):
    """带限定的 shell（fixqual）：范围-工具写 Bash(git:*) 时，能执行的家照存、派活后真按前缀拦（ShellQualifierGuardTest）；
    不能执行的家建成员和改范围当场拒，已存档案派活当没给 shell、不放宽成整个 Bash。"""

    def no_exec(self, name='agy'):
        """把一家当成不能执行带限定的 shell（能力表的 shell_qualifier 关掉）。"""
        cls = self.t.agents.AGENTS[name]
        self._saved = (cls, cls.__dict__.get('caps'))
        cls.caps = dict(cls.caps, shell_qualifier=False)
        self.addCleanup(self.restore)

    def restore(self):
        cls, caps = self._saved
        if caps is None: delattr(cls, 'caps')
        else: cls.caps = caps

    def stored(self, name):
        return (self.M.get(self.me, name).get('perms') or {}).get('tools')

    def test_family_that_cannot_execute_refuses_on_add_and_set(self):
        self.no_exec()
        ok, msg = self.cmd('member', do='add', name='Q1', agent='agy', repo=self.repo, intro='测试成员', objective='把活做好', tools=QUAL)
        self.assertFalse(ok, msg)
        for word in ('agy 不支持只给部分命令', '要么给整个 Bash，要么不给'): self.assertIn(word, msg)
        self.assertIsNone(self.M.get(self.me, 'Q1'), '被拒了就不该留下半个成员')
        self.add('Q2', agent='agy', tools='Read Write')
        ok, msg = self.cmd('member', do='set', name='Q2', tools=QUAL, why='只跑 git')
        self.assertFalse(ok, msg); self.assertIn('要么给整个 Bash，要么不给', msg)
        self.assertEqual(self.stored('Q2'), ['Read', 'Write'], '被拒了范围不动')
        self.add('Q3', agent='agy', tools='Read Write Bash')   # 整个 Bash 照常能建：拒的只是带限定的写法
        self.assertEqual(self.stored('Q3'), ['Read', 'Write', 'Bash'])

    def test_family_that_executes_keeps_the_qualified_spelling(self):
        """能执行的家（claude 原生；agy 走 stream-json 靠钩子）：限定原样存，范围文件里能力和对照名单都带着它。"""
        for i, agent in enumerate(('claude', 'agy')):
            with self.subTest(agent=agent):
                self.add(f'Keep{i}', agent=agent, tools=QUAL)
                self.assertEqual(self.stored(f'Keep{i}'), ['Read', 'Write', 'Bash(git:*)'])
                sc = json.loads(Path(self.M.scope_file(self.me, self.M.get(self.me, f'Keep{i}'))).read_text(encoding='utf-8'))
                self.assertIn('shell.exec', sc['caps']); self.assertIn('Bash(git:*)', sc['tools'])

    def test_stored_qualified_shell_on_a_family_that_cannot_execute_is_not_widened(self):
        """已存档案里写了 Bash(git:*)、这家不能执行：派活用的范围文件当没给 shell——能力里没有 shell.exec、对照名单里不留限定，
        钩子对 git status 和 ls -la 都不放行，记下被去掉的限定（回报里要说一句）；决策日志记一笔。"""
        self.add('Old', agent='agy', tools=QUAL)
        whole = self.add('Whole', agent='agy', tools='Read Write Bash Bash(git:*)')   # 本来就给了整个 Bash 的照旧整个 shell，不算“当没给 shell”
        self.no_exec()
        p = self.M.scope_file(self.me, self.M.get(self.me, 'Old'))
        sc = json.loads(Path(p).read_text(encoding='utf-8'))
        self.assertNotIn('shell.exec', sc['caps']); self.assertNotIn('Bash(git:*)', sc['tools'])
        self.assertEqual(sc['shell_qualified_dropped'], {'agent': 'agy', 'rules': ['git:*']})
        for cmd in ('git status', 'ls -la'):
            r = self.e.hook('scope_guard.py', 'Bash', {'command': cmd}, FCB_SCOPE=p, YB_HARNESS='agy')
            self.assertEqual(r.returncode, 2, cmd + '\n' + r.stderr)
            self.assertIn('没有 Bash', r.stderr)   # 当没给 shell：回的是“范围里没有 Bash”，不是按前缀拦，更不是放行
        self.assertTrue(self.decisions('带限定的 shell 当没给 shell'), '决策日志里要有这一笔')
        sc = json.loads(Path(self.M.scope_file(self.me, whole)).read_text(encoding='utf-8'))
        self.assertIn('shell.exec', sc['caps']); self.assertNotIn('shell_qualified_dropped', sc)


class ShellQualifierTestEn(Base):
    """英文实例：当场拒的回执和“当没给 shell”的那一句都是英文，不带汉字。"""
    LANG = 'en'

    def test_refusal_and_dropped_note_are_english(self):
        cls = self.t.agents.AGENTS['agy']; self._saved_caps = cls.caps
        self.addCleanup(setattr, cls, 'caps', cls.caps)
        cls.caps = dict(cls.caps, shell_qualifier=False)
        self.add('En', agent='agy', tools='Read Write')
        ok, msg = self.cmd('member', do='set', name='En', tools=QUAL, why='git only')
        self.assertFalse(ok, msg)
        for word in ('agy does not support', 'whole Bash'): self.assertIn(word, msg)
        self.assertNotRegex(msg, r'[\u4e00-\u9fff]')
        cls.caps = self._saved_caps   # 先按能执行建成员（已存档案），再当成不能执行
        self.add('Old', agent='agy', tools=QUAL)
        cls.caps = dict(cls.caps, shell_qualifier=False)
        sc = json.loads(Path(self.M.scope_file(self.me, self.M.get(self.me, 'Old'))).read_text(encoding='utf-8'))
        note = self.M.shell_qualifier_dropped(self.me, sc)
        self.assertIn('no shell', note); self.assertNotRegex(note, r'[\u4e00-\u9fff]')


class ShellQualifierGuardTest(Base):
    """范围里只有带限定的 shell：五家在实例护栏同一个判法——整条命令拆出来的每一段都得是限定的命令，否则拦下，
    原话点明哪条限定、哪一段越界、是实例钩子按命令前缀拦的。"""

    def guard(self, tools, cmd, harness=''):
        sp = self.e.base / 'qual-scope.json'
        sp.write_text(json.dumps({'scope_version': 2, 'caps_catalog': 'v1', 'freeze_id': 'qual', 'profile': 'scoped', 'member': 'Q', 'member_name': 'Q',
                                  'repo': self.repo, 'read': [], 'mcp': [], 'caps': ['fs.read.file', 'fs.write.file', 'shell.exec'], 'tools': tools}), encoding='utf-8')
        env = {'FCB_SCOPE': str(sp)} if not harness else {'FCB_SCOPE': str(sp), 'YB_HARNESS': harness}
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'scope_guard.py')], input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': cmd}}),
                              capture_output=True, text=True, env=self.e.clean_env(**env))

    def test_only_the_qualified_commands_run_whatever_the_family(self):
        """只给 git：一条简单命令的 git 放行，ls -la、git 后面接别的命令、管道、替换、sh -c 里的别的命令都拦——五家同判（非 Claude 的四家钩子照旧拦得住）。
        主幕僚在 secfix A/B/C 定过：带限定的 shell 只放一条简单命令，第一个词正好是 git——`;`、`&&`、管道把几条 git 连起来、赋值前缀、
        经 sudo/xargs 倒手、-C 指到工作树外的，哪怕每一段都是 git 也拒（这些行以前按“每一段都得是限定的命令”写在放行一边）。"""
        for harness in ('', 'agy', 'zcode', 'devin', 'pi'):
            with self.subTest(harness=harness):
                # 行末带引号结束标记的 heredoc 正文不算命令（secfix C 定的例外）：多行提交说明照常
                for cmd in ('git status', 'git commit -m "fix: thing"', 'git status # ls -la', 'git -C . status', "git log --grep='a|b'",
                            "git commit -F - <<'EOF2'\ntitle\nbody\nEOF2", "git commit -F - <<'EOF2'\ntitle && ls -la\nEOF2"):
                    r = self.guard(['Read', 'Bash(git:*)'], cmd, harness)
                    self.assertEqual(r.returncode, 0, f'{cmd!r}\n{r.stderr}')
                for cmd in ('ls -la', 'git status && ls -la', 'git -C /tmp/x diff && git log', 'FOO=1 git status', 'git checkout main; git pull',
                            'git log | git name-rev', 'sudo -u bot git status', 'xargs git status', 'git -C /tmp/x diff', 'git -c core.pager=x log', 'git grep -nOtouch x', 'git add .g*', 'git status; rm -rf /', 'git status | sh', 'git log $(ls -la)', 'sh -c "ls -la"', 'echo hi',
                            'cd /tmp && git status', 'git status\nls -la', 'git `status`', 'gitk', '! git status',
                            r'find . -name x -exec ls \; -exec git log \;', r'find . -name x -exec git log \; -exec git status \;', 'git log 2>&1 | git shortlog'):
                    r = self.guard(['Read', 'Bash(git:*)'], cmd, harness)
                    self.assertEqual(r.returncode, 2, f'{cmd!r} 没被拦')
                    self.assertIn('Bash(git:*)', r.stderr)

    def test_block_reason_names_the_hook_the_rule_and_the_offending_segment(self):
        """拦截原话点明是实例钩子按哪条限定拦的、越界的词是哪个；不是一条简单命令的（`&&` 接别的命令）点明“只放一条简单命令”。"""
        for harness in ('', 'agy'):
            r = self.guard(['Read', 'Bash(git:*)'], 'git status && ls -la', harness)
            for word in ('钩子', 'Bash(git:*)', '简单命令'): self.assertIn(word, r.stderr)
        r = self.guard(['Read', 'Bash(git:*)'], 'ls -la')   # 简单命令但不在限定里：原话点明越界的词
        for word in ('实例钩子', 'Bash(git:*)', 'ls'): self.assertIn(word, r.stderr)

    def test_multi_word_and_exact_qualifiers(self):
        for tools, ok, bad in ((['Bash(git status:*)'], 'git status --short', 'git log'), (['Bash(git status)'], 'git status', 'git status --short'),
                               (['Bash(git:*)', 'Bash(make:*)'], 'make', 'ls'), (['Bash(git *)'], '', 'git status')):
            with self.subTest(tools=tools):
                if ok: self.assertEqual(self.guard(tools, ok).returncode, 0, ok)
                self.assertEqual(self.guard(tools, bad).returncode, 2, bad)   # 判不了的限定（通配）不猜：什么 shell 都不放

    def test_whole_shell_and_channel_commands_are_untouched(self):
        """名单里有整个 Bash 的照旧；跟服务说话的通道命令范围里没 shell 也照常能跑。"""
        self.assertEqual(self.guard(['Read', 'Bash', 'Bash(git:*)'], 'ls -la').returncode, 0)
        self.assertEqual(self.guard(['Read', 'Bash(git:*)'], f"python3 {self.e.inst / 'tasks.py'} history").returncode, 0)
        self.assertEqual(self.guard(['Read', 'Bash(git:*)'], 'ls -la').stdout.strip(), '', '放行时什么都不输出')


class LiveScopeTest(Base):
    """议题 #129：动作和设备由服务每次调用时现读成员当前的有效范围；读、MCP、工具仍是任务启动时固定的快照。"""

    def act(self, name, script='echo LIVE', **spec):
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True)
        (d / f'{name}.json').write_text(json.dumps({'script': script, **spec}), encoding='utf-8')

    def outbox_act(self, t, name):
        return self.t._outbox_do(self.t.load(t['id']), {'op': 'act', 'name': name, 'params': {}})

    def test_action_approval_and_revoke_apply_to_running_task(self):
        self.act('x-post'); self.act('x-other')
        self.add('Max', actions='x-post x-other', tools='Read Bash')
        t = self.e.task(member='Max', thing='x')
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.outbox_act(t, 'x-post')
        msg = self.b.perm_decide('p1', 'once')
        self.assertIn('批了 m1', msg)
        self.assertIn('跑完了', self.outbox_act(t, 'x-post'), '批准后正在跑的任务下一次调用就能用')
        ok, msg = self.cmd('member', do='set', name='Max', actions='x-other')
        self.assertTrue(ok, msg)
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.outbox_act(t, 'x-post')
        self.assertIn('跑完了', self.outbox_act(t, 'x-other'), '留下的动作不受影响')
        self.assertEqual(self.t.load(t['id']).get('profile'), t.get('profile'), '权限变化不改任务建立时冻结的档案')

    def test_live_scope_is_per_member(self):
        self.act('x-post')
        self.add('Max', actions='x-post', tools='Read Bash')
        self.add('Kid', actions='x-post', tools='Read Bash')
        mt = self.e.task(member='Max', thing='x'); kt = self.e.task(member='Kid', thing='x')
        self.M.approve(self.me, 'm1')
        self.assertIn('跑完了', self.outbox_act(mt, 'x-post'))
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.outbox_act(kt, 'x-post')

    def test_pending_member_action_hint_and_no_duplicate_request(self):
        self.act('x-post')
        self.add('Max', actions='x-post', tools='Read Bash')
        t = self.e.task(member='Max', thing='x')
        before = len(self.me._mod('perms').load(self.me)['reqs'])
        with self.assertRaisesRegex(ValueError, '已在等主人批准，批下来后直接重试'):
            self.outbox_act(t, 'x-post')
        after = len(self.me._mod('perms').load(self.me)['reqs'])
        self.assertEqual((before, after), (1, 1), '已有待批的成员权限请求时不重复申请')

    def test_fixed_scope_snapshot_and_receipt_names_running_tasks(self):
        self.add('Max', read=self.shared, mcp='x1', actions='x-post', tools='Read Bash')
        t = self.e.task(member='Max', thing='x')
        frozen = json.loads(Path(self.t.load(t['id'])['scope']).read_text())
        msg = self.M.approve(self.me, 'm1')
        self.assertIn('从这个成员的下一个任务起生效', msg)
        self.assertIn(self.t.ref(t), msg)
        ok, msg = self.cmd('member', do='set', name='Max', tools='Read')
        self.assertTrue(ok, msg)
        t2 = self.e.task(member='Max', thing='x')
        now = json.loads(Path(self.t.load(t['id'])['scope']).read_text())
        self.assertEqual((now.get('read'), now.get('mcp'), now.get('tools')), (frozen.get('read'), frozen.get('mcp'), frozen.get('tools')),
                         '读目录、MCP、工具名单仍按任务启动时的快照')
        self.assertNotIn('actions', now, '动作不写进启动快照，服务每次现读成员当前范围')
        sc2 = json.loads(Path(self.t.load(t2['id'])['scope']).read_text())
        self.assertEqual((sc2.get('read'), sc2.get('mcp'), sc2.get('tools')), ([os.path.realpath(self.shared)], ['x1'], ['Read']))
        self.assertEqual(now.get('tools'), frozen.get('tools'))
        msg = self.M.approve(self.me, 'm1')
        self.assertIn('已经批过', msg)

    def test_device_approval_and_revoke_apply_to_running_task(self):
        self.add('Max', devices='testbox otherbox', tools='Read Bash')
        t = self.e.task(member='Max', thing='x')
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.t._outbox_do(self.t.load(t['id']), {'op': 'lease', 'device': 'testbox'})
        self.M.approve(self.me, 'm1')
        self.assertEqual(self.t._outbox_do(self.t.load(t['id']), {'op': 'lease', 'device': 'testbox'}), '租约给了')
        ok, msg = self.cmd('member', do='set', name='Max', devices='otherbox')
        self.assertTrue(ok, msg)
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.t._outbox_do(self.t.load(t['id']), {'op': 'lease', 'device': 'testbox'})

    def test_forced_review_scope_does_not_open_live_actions(self):
        self.act('x-post')
        self.add('Max', actions='x-post', tools='Read Bash')
        self.M.approve(self.me, 'm1')
        m = self.M.get(self.me, 'Max')
        sp = self.M.scope_file(self.me, m, tools=['Read', 'Grep', 'Glob'], tag='forced')
        t = self.e.task(member='Max', thing='x', scope=sp)
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.outbox_act(t, 'x-post')


    def test_legacy_tasks_without_scope_kind_freeze_as_task_scope_on_upgrade(self):
        """升级前没有 scope_kind 的在跑任务：第一次判定时把当时那份范围复制进任务目录，补成 task；主人后来加权限不放大。"""
        self.act('x-post')
        for kind in ('member', 'trigger', 'schedule', 'review'):
            with self.subTest(kind=kind):
                name = 'L' + kind
                self.add(name, actions='x-post', tools='Read Bash')
                sc = {'read': [], 'tools': ['Read', 'Bash'], 'mcp': [], 'devices': [], 'actions': [], 'to': '主控', 'member': name}
                if kind == 'schedule': sc['schedule'] = 'proj#S991'
                sp = self.e.work / f'legacy-{kind}.json'; sp.write_text(json.dumps(sc), encoding='utf-8')
                req = {'channel': 'feishu', 'id': 'schedule' if kind == 'schedule' else 'trigger', 'name': kind, 'owner': False}
                kw = {'schedule': 'proj#S991'} if kind == 'schedule' else {}
                if kind == 'review': kw['review'] = {'pr': 1}
                t = self.e.task(member=name, thing='旧-' + kind, status='running', owner=False, requester=req, scope=str(sp), **kw)
                tp = Path(self.t.tdir(t['id'])) / 'task.json'
                obj = json.loads(tp.read_text(encoding='utf-8'))
                obj.pop('scope_kind', None); obj.pop('scope_member', None); obj['scope'] = str(sp)   # origin/main 的形状：共享范围文件，任务记录没有范围种类
                tp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
                    self.outbox_act(t, 'x-post')
                mig = self.t.load(t['id'])
                self.assertEqual((mig.get('scope_kind'), mig.get('scope_member')), ('task', name))
                self.assertEqual(Path(mig['scope']).name, 'scope-legacy.json')
                aid = [a for a in self.M.load(self.me)['approvals'] if a.get('status') == 'pending' and a.get('member') == name][-1]['id']
                self.assertIn('批了', self.M.approve(self.me, aid))
                sc['actions'] = ['x-post']; sp.write_text(json.dumps(sc), encoding='utf-8')   # 旧共享文件后来被重写，也不能影响已冻结的这一轮
                with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
                    self.outbox_act(t, 'x-post')


    def test_legacy_frozen_scope_keeps_existing_actions_but_revocation_tightens(self):
        """旧任务冻结的是升级时已有的快照：当时已批的动作仍可用；成员后来被收回，交集马上收紧。"""
        self.act('x-post')
        self.add('Keep', actions='x-post', tools='Read Bash')
        aid = [a for a in self.M.load(self.me)['approvals'] if a.get('status') == 'pending' and a.get('member') == 'Keep'][-1]['id']
        self.M.approve(self.me, aid)
        sc = {'read': [], 'tools': ['Read', 'Bash'], 'mcp': [], 'devices': [], 'actions': ['x-post'], 'to': '主控', 'member': 'Keep'}
        sp = self.e.work / 'legacy-keep.json'; sp.write_text(json.dumps(sc), encoding='utf-8')
        t = self.e.task(member='Keep', thing='旧-保留', status='running', owner=False, requester={'channel': 'feishu', 'id': 'trigger', 'name': '触发', 'owner': False}, scope=str(sp))
        tp = Path(self.t.tdir(t['id'])) / 'task.json'
        obj = json.loads(tp.read_text(encoding='utf-8'))
        obj.pop('scope_kind', None); obj.pop('scope_member', None); obj['scope'] = str(sp)
        tp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
        self.assertIn('跑完了', self.outbox_act(t, 'x-post'))
        mp = Path(self.e.inst) / 'state' / 'members.json'
        d = json.loads(mp.read_text(encoding='utf-8'))
        d['members']['Keep']['perms']['actions'] = []
        mp.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '不在.*权限范围'):
            self.outbox_act(t, 'x-post')


    def test_legacy_freeze_trusts_only_its_own_file_and_reads_source_without_symlinks(self):
        """旧范围冻结只信服务自己独占建的那份：任务目录里预先放好的 scope-legacy.json（软链接、普通文件）内容和源对不上就拒绝，不信任、原样不动；
        源范围本身是软链接也拒绝。三种情形下动作都不执行，任务记录没动，决策日志里记下原因。"""
        self.act('x-post', script='echo POSTED >> posted.txt')
        self.add('Keep', actions='x-post', tools='Read Bash')
        self.M.approve(self.me, [a for a in self.M.load(self.me)['approvals'] if a.get('status') == 'pending' and a.get('member') == 'Keep'][-1]['id'])   # 成员已批 x-post：能放大权限的只有预先放的那份
        narrow = {'read': [], 'tools': ['Read', 'Bash'], 'mcp': [], 'devices': [], 'actions': [], 'to': '主控', 'member': 'Keep'}
        wide = self.e.work / 'wide.json'; wide.write_text(json.dumps(dict(narrow, actions=['x-post'])), encoding='utf-8')
        for kind in ('symlink', 'file', 'source-symlink'):
            with self.subTest(kind=kind):
                t, sp = self.legacy(kind, narrow, member='Keep')
                dst = Path(self.t.tdir(t['id'])) / 'scope-legacy.json'
                if kind == 'symlink': os.symlink(wide, dst)
                elif kind == 'file': dst.write_text(wide.read_text(encoding='utf-8'))
                else: os.unlink(sp); os.symlink(wide, sp)
                with self.assertRaisesRegex(ValueError, '判不了'): self.outbox_act(t, 'x-post')
                after = self.t.load(t['id'])
                self.assertEqual((after.get('scope_kind'), after.get('scope_legacy'), after['scope']), (None, None, str(sp)), '没有冻结，任务记录没动')
                if kind == 'symlink': self.assertTrue(dst.is_symlink(), '预先放的软链接原样不动')
                if kind == 'file': self.assertEqual(dst.read_text(), wide.read_text(), '预先放的文件原样不动：没被覆盖，也没被采用')
        self.assertFalse((self.e.inst / 'posted.txt').exists(), '被拒绝的调用不该真的办了')
        refused = self.decisions('旧范围冻结拒绝')
        self.assertEqual(len(refused), 3, refused)
        self.assertEqual([d['why'] for d in refused], [self.t.tr('scope.legacy.mismatch')] * 2 + [self.t.tr('scope.legacy.source')])
        self.assertTrue(all(d.get('task') and d.get('scope') for d in refused), refused)


    def test_legacy_freeze_creates_its_own_file_and_reuses_only_identical_leftover(self):
        """正常冻结：冻结文件是服务独占新建的普通文件，内容和源一字不差，任务记成 task、scope_legacy。
        上次冻结写完文件、没来得及改任务记录时留下的那份（内容和源一字不差）：复用，不重写；连着硬链接的（内容一样）不信任，拒绝。"""
        self.add('Max', tools='Read Bash')
        sc = {'read': [], 'tools': ['Read', 'Bash'], 'mcp': [], 'devices': [], 'actions': [], 'to': '主控', 'member': 'Max'}
        t, sp = self.legacy('clean', sc, member='Max')
        es = self.M.effective_scope(self.me, self.t.load(t['id']))
        dst = Path(self.t.tdir(t['id'])) / 'scope-legacy.json'
        self.assertEqual((es['scope_kind'], es['member']), ('task', 'Max'))
        self.assertFalse(dst.is_symlink()); self.assertEqual(os.lstat(dst).st_nlink, 1)
        self.assertEqual(dst.read_bytes(), sp.read_bytes(), '冻结文件和源一字不差')
        frozen = self.t.load(t['id'])
        self.assertEqual((frozen['scope_kind'], frozen['scope_legacy'], frozen['scope']), ('task', True, str(dst)))
        self.assertEqual(self.decisions('旧范围冻结拒绝'), [])
        t2, sp2 = self.legacy('leftover', sc, member='Max')
        dst2 = Path(self.t.tdir(t2['id'])) / 'scope-legacy.json'; dst2.write_bytes(sp2.read_bytes()); before = dst2.stat()
        self.assertEqual(self.M.effective_scope(self.me, self.t.load(t2['id']))['scope_kind'], 'task')
        after = dst2.stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns), '一字不差的 leftover 复用，没有重写')
        self.assertEqual(self.t.load(t2['id'])['scope'], str(dst2))
        self.assertEqual(self.decisions('旧范围冻结拒绝'), [])
        t3, sp3 = self.legacy('hardlink', sc, member='Max')
        os.link(sp3, Path(self.t.tdir(t3['id'])) / 'scope-legacy.json')
        with self.assertRaisesRegex(ValueError, '判不了'): self.M.effective_scope(self.me, self.t.load(t3['id']))
        self.assertEqual(len(self.decisions('旧范围冻结拒绝')), 1)


    def test_frozen_legacy_task_is_named_in_approval_receipt_and_refusals_say_why(self):
        """升级时冻结了旧范围的在跑任务拿不到新批的权限：批准回执点名列出这些任务，说清这一轮用不上、等这一轮跑完或重派以后才生效；
        任务里再调用被拒时（动作、设备）也这样说，不再提示“批下来后直接重试”。早做完的任务和升级后新派的任务不点名，新派的照常能用。"""
        self.act('x-post', script='echo POSTED >> posted.txt')
        self.add('Old', actions='x-post', devices='testbox', tools='Read Bash')
        sc = {'read': [], 'tools': ['Read', 'Bash'], 'mcp': [], 'devices': [], 'actions': [], 'to': '主控', 'member': 'Old'}
        running, _ = self.legacy('running', sc, member='Old')
        idle, _ = self.legacy('idle', sc, member='Old', status='done')
        plain = self.e.task(member='Old', thing='升级后新派的', status='running')
        pid = self.pending_member_pid('Old')
        why = ('升级前', '冻结', '这一轮跑完', '重派')
        with self.assertRaises(ValueError) as cm: self.outbox_act(running, 'x-post')
        said = str(cm.exception)
        for w in why: self.assertIn(w, said)
        self.assertIn(pid, said, '还在等批的申请编号照旧点出来'); self.assertNotIn('重试', said, '批下来这一轮也用不上，不让它照老提示重试')
        with self.assertRaises(ValueError) as cm: self.t._outbox_do(self.t.load(running['id']), {'op': 'lease', 'device': 'testbox'})
        said = str(cm.exception)
        for w in ('不在',) + why: self.assertIn(w, said)
        aid = [a for a in self.M.load(self.me)['approvals'] if a.get('status') == 'pending' and a.get('member') == 'Old'][-1]['id']
        receipt = self.M.approve(self.me, aid)
        for w in ('批了',) + why: self.assertIn(w, receipt)
        self.assertTrue(re.search(re.escape(self.t.ref(running)) + r'(?!\d)', receipt), receipt)
        for t in (idle, plain): self.assertFalse(re.search(re.escape(self.t.ref(t)) + r'(?!\d)', receipt), f'{self.t.ref(t)} 不是冻结的旧任务，不该点名：{receipt}')
        self.assertFalse((self.e.inst / 'posted.txt').exists(), '批下来了，旧任务这一轮还是用不上')
        with self.assertRaises(ValueError) as cm: self.outbox_act(running, 'x-post')
        said = str(cm.exception)
        for w in why: self.assertIn(w, said)
        self.assertNotIn('重试', said); self.assertNotIn(pid, said, '申请已经批了，不再说它在等批')
        with self.assertRaises(ValueError) as cm: self.t._outbox_do(self.t.load(running['id']), {'op': 'lease', 'device': 'testbox'})
        for w in ('不在', '升级前', '重派'): self.assertIn(w, str(cm.exception))
        self.assertFalse((self.e.inst / 'posted.txt').exists())
        self.assertIn('跑完了', self.outbox_act(plain, 'x-post'), '对照：升级后新派的任务批下来就能用')
        self.assertEqual((self.e.inst / 'posted.txt').read_text(encoding='utf-8').splitlines(), ['POSTED'])


class EnglishLegacyReceiptTest(Base):
    """英文实例：升级冻结的说明（拒绝文字、批准回执）和等批提示都是英文。"""
    LANG = 'en'

    def outbox_act(self, t, name):
        return self.t._outbox_do(self.t.load(t['id']), {'op': 'act', 'name': name, 'params': {}})

    def test_frozen_legacy_receipts_and_waiting_hint_are_english(self):
        d = Path(self.e.inst) / 'actions'; d.mkdir(exist_ok=True)
        (d / 'x-post.json').write_text(json.dumps({'script': 'echo LIVE'}), encoding='utf-8')
        self.add('Old', actions='x-post', tools='Read Bash')
        running, _ = self.legacy('running', {'read': [], 'tools': ['Read'], 'mcp': [], 'devices': [], 'actions': [], 'to': '主控', 'member': 'Old'}, member='Old')
        pid = self.pending_member_pid('Old')
        with self.assertRaises(ValueError) as cm: self.outbox_act(running, 'x-post')
        said = str(cm.exception)
        self.assertTrue(said.startswith('action x-post is outside the permission scope of this member or scheduled task;'), said)
        for w in ('before the upgrade', 'frozen', 'dispatched again', pid): self.assertIn(w, said)
        self.assertNotIn('重试', said); self.assertNotIn('升级', said)
        aid = [a for a in self.M.load(self.me)['approvals'] if a.get('status') == 'pending' and a.get('member') == 'Old'][-1]['id']
        receipt = self.M.approve(self.me, aid)
        self.assertTrue(receipt.startswith('Approved '), receipt)
        for w in ('before the upgrade', 'frozen', 'dispatched again', self.t.ref(running)): self.assertIn(w, receipt)
        with self.assertRaises(ValueError) as cm: self.outbox_act(running, 'x-post')
        self.assertIn('before the upgrade', str(cm.exception)); self.assertNotIn(pid, str(cm.exception))
        self.add('New', actions='x-post', tools='Read Bash')
        live = self.e.task(member='New', thing='new-style', status='running')
        with self.assertRaises(ValueError) as cm: self.outbox_act(live, 'x-post')
        said = str(cm.exception)
        self.assertIn(f'retry directly after approval ({self.pending_member_pid("New")})', said); self.assertNotIn('upgrade', said)


class EnglishReceiptPunctuationTest(Base):
    """真机第三轮：英文实例建成员的回执两句粘连（“session: continue.Permissions: …”：中文句号后面不加空格，英文照搬）、
    失败回执的服务注右括号是全角。英文实例下这些回执里没有全角标点，句子之间有空格。"""
    LANG = 'en'

    @staticmethod
    def fullwidth(text):
        return sorted({c for c in text if unicodedata.east_asian_width(c) in ('W', 'F') and not ('\u4e00' <= c <= '\u9fff')})

    def glued(self, text):
        return re.findall(r'[.!?][A-Z]', text)   # 句末标点后面直接跟大写字母：两句粘在一起了

    def test_member_receipts_and_denied_note_have_english_punctuation(self):
        ok, msg = self.cmd('member', do='add', name='Min', repo=self.repo, intro='x', objective='y', line='X-line', mcp='gmail', why='to read mail')
        self.assertTrue(ok, msg)
        for piece in (msg, self.cmd('member', do='add', name='Auto', repo=self.repo, intro='x', objective='y', mcp='gmail', why='w')[1],
                      self.cmd('member', do='add', name='Min2', repo=self.repo, intro='x', objective='y', line='Taken', mcp='gmail', why='w')[1]):
            self.assertEqual(self.fullwidth(piece), [], piece); self.assertEqual(self.glued(piece), [], piece)
        self.assertIn('. Permissions: ', msg); self.assertIn('. Now owns the resident line ', msg)
        for note in (self.t.denied_note(set(), {'Bash', 'Edit'}), self.t.denied_note({'Read'}, {'Edit'})):
            self.assertEqual(self.fullwidth(note), [], note); self.assertEqual(self.glued(note), [], note)
        self.assertEqual(self.t.denied_note(set(), {'Bash', 'Edit'}), '\n\n(some operations were blocked by permissions: Bash, Edit)')
        self.assertTrue(self.t.denied_note({'Read'}, {'Edit'}).endswith('(some operations were blocked by permissions: Edit)'))

    def test_line_kind_is_shown_in_the_instance_language(self):
        """线的类型存盘是中文系统词（版本、常驻），给人看时按实例语言查协议词表：以前英文实例的建成员回执是“Now owns the 常驻 line”。
        建成员回执、开线回执、线清单三处都译；存盘的值不变。"""
        for kind, shown in (('常驻', 'resident'), ('版本', 'versioned')):
            ok, msg = self.cmd('member', do='add', name='K' + shown[1:4], repo=self.repo, intro='x', objective='y', line='L-' + shown, kind=kind)
            self.assertTrue(ok, msg)
            self.assertIn(f'Now owns the {shown} line', msg); self.assertNotIn(kind, msg)
            self.assertEqual(self.M.line_get(self.me, self.repo, 'L-' + shown)['line']['kind'], kind, '存盘仍是中文系统词')
        ok, msg = self.cmd('line', do='open', name='Solo', repo=self.repo, kind='版本')
        self.assertTrue(ok, msg); self.assertIn('Opened the versioned line', msg); self.assertNotIn('版本', msg)
        listed = self.cmd('line', do='list')[1]
        for want in ('resident line', 'versioned line'): self.assertIn(want, listed)
        self.assertEqual([], [w for w in ('常驻', '版本') if w in listed], listed)


class HandOverTest(Base):
    """P1b MR5：权限跟成员走，换智能体不清权限。带权限范围的成员任务照样换家，交接时在任务锁里按成员重新冻结同一份范围。"""
    OLD_WORDING = ('不跨智能体', '重新走权限批准', '按它现在这家批的', '按成员的智能体', 'PERM_AGENT_BOUND')

    def scoped_ann(self, status='failed', name='Ann', **kw):
        self.add(name, agent='agy', line='L', tools='Read', **kw)
        return self.e.task(member=name, thing='L', agent='agy', agent_first='agy', model='gemini-4-neon-medium', status=status)

    def read(self, t): return json.loads(Path(t['scope']).read_text())

    def test_scoped_member_task_hands_over_and_refreezes_the_same_scope(self):
        """句 4：交接后 scope 是非空的新路径、文件在；冻结号变了，profile/caps/read/mcp 和交接前逐项相同；live 动作按成员当前有效范围重算。"""
        LiveScopeTest.act.__get__(self)('x-post')
        t = self.scoped_ann(actions='x-post')
        before, before_t = self.read(t), t
        self.b.perm_decide('p1', 'once')   # 冻结以后才批下来的动作：交接后的 live 按成员现在的有效范围算
        prompt = self.t.hand_over(t['id'], '模型请求超了', '', '')
        t = self.t.load(t['id'])
        self.assertTrue(prompt)
        self.assertNotEqual(t.get('agent'), 'agy', '换了家')
        self.assertTrue(t.get('scope'), 'scope 不是空串')
        self.assertNotEqual(t['scope'], before_t['scope'], '不是旧文件路径复用')
        self.assertTrue(os.path.isfile(t['scope']), '新文件存在')
        after = self.read(t)
        self.assertNotEqual(after['freeze_id'], before['freeze_id'])
        self.assertEqual(t.get('scope_freeze'), after['freeze_id'])
        for k in ('profile', 'caps', 'read', 'mcp', 'caps_catalog', 'scope_version', 'member', 'repo', 'scope_kind'):
            self.assertEqual(after.get(k), before.get(k), k)
        want_harness = t.get('agent') if t.get('agent') != 'claude' else None
        self.assertEqual(after.get('harness'), want_harness, '新文件记的是换过去的那家')
        live = self.M.effective_scope(self.me, t)
        self.assertEqual(live['actions'], self.M.effective(self.me, self.M.get(self.me, 'Ann'))['actions'])
        self.assertEqual(live['actions'], ['x-post'], '交接后才批的动作按成员当前有效范围带上了')
        self.assertEqual(live['read'], before['read'])
        self.assertEqual(self.M.effective_scope(self.me, dict(t, scope=before_t['scope']))['actions'], ['x-post'], 'live 只看成员现在，不看哪份快照')

    def test_plain_worktree_handover_prompt_says_where_uncommitted_wip_is(self):
        """旧负责人本来就在普通工作树：不换 clone，也把没提交的改动存成 wip 提交并在交接里写清位置。"""
        cls, boxed = self.t.agents.AGENTS['agy'], self.t.agents.AGENTS['agy'].boxed
        cls.boxed = False   # 这条只测普通工作树交接：临时把这家当成不进沙箱的智能体，结束就还原
        try:
            t = self.scoped_ann()
            self.t.update(t['id'], scope='', scope_kind='', box_scope=False)   # 带权限就会用独立 clone；这条要普通工作树，先清空任务自己的范围快照
            self.t.update(t['id'], _force=True, base=self.t.make_worktree(self.t.load(t['id'])), session_started=True)
            t = self.t.load(t['id'])
            self.assertFalse(t.get('clone'))
            (Path(t['worktree']) / 'wip.txt').write_text('还没提交\n', encoding='utf-8')
            prompt = self.t.hand_over(t['id'], '模型请求超了', '', '')
        finally:
            cls.boxed = boxed
        t = self.t.load(t['id'])
        self.assertIn('wip 提交', prompt); self.assertIn(t['branch'], prompt)
        self.assertRegex(prompt, r'wip 提交 [0-9a-f]{7,}')
        self.assertFalse(t.get('clone'))
        self.assertEqual((Path(t['worktree']) / 'wip.txt').read_text(encoding='utf-8'), '还没提交\n')

    def test_handover_wip_hash_is_kept_on_the_task_record_and_shown_by_task(self):
        """换人前存下的 wip 提交短哈希写进任务记录，主人发 /task 短名#N 看得到旧改动在任务分支的哪个提交里，不只写给新负责人的交接。"""
        t = self.scoped_ann()
        self.t.update(t['id'], _force=True, base=self.t.make_worktree(t), session_started=True)
        (Path(self.t.load(t['id'])['worktree']) / 'wip.txt').write_text('还没提交\n', encoding='utf-8')
        self.t.hand_over(t['id'], '模型请求超了', '', '')
        t = self.t.load(t['id'])
        wip = t.get('handover_wip') or ''
        self.assertRegex(wip, r'^[0-9a-f]{7,}$')
        detail = self.b.task_detail(t, True)
        self.assertIn(wip, detail); self.assertIn(t['branch'], detail)

    def test_handover_failure_reason_does_not_double_punctuation(self):
        """交接前的 wip 提交被仓库钩子拒绝：给主人的换人失败原因是一句完整人话，不拼出“再试一次。。”。"""
        cls, boxed = self.t.agents.AGENTS['agy'], self.t.agents.AGENTS['agy'].boxed
        cls.boxed = False
        hook = Path(self.e.repo) / '.git' / 'hooks' / 'pre-commit'
        hook.write_text('#!/bin/sh\necho "pre-commit 拒绝" >&2\nexit 1\n', encoding='utf-8')
        hook.chmod(0o755)
        try:
            t = self.scoped_ann()
            self.t.update(t['id'], scope='', scope_kind='', box_scope=False)
            self.t.update(t['id'], _force=True, base=self.t.make_worktree(self.t.load(t['id'])), session_started=True)
            t = self.t.load(t['id'])
            (Path(t['worktree']) / 'wip.txt').write_text('还没提交\n', encoding='utf-8')
            with self.assertRaises(RuntimeError) as cm: self.t.hand_over(t['id'], '模型请求超了', '', '')
        finally:
            cls.boxed = boxed
            hook.unlink(missing_ok=True)
        msg = str(cm.exception)
        self.assertNotIn('。。', msg)
        self.assertIn('再试一次。模型请求超了', msg)

    def test_handover_prompt_says_where_uncommitted_wip_is(self):
        """旧负责人在独立 clone 里还有没提交的改动：换人会先存成 wip 提交，给新负责人的交接写清它在任务分支的哪个提交里。"""
        t = self.scoped_ann()
        self.t.update(t['id'], _force=True, base=self.t.make_worktree(t), session_started=True)
        t = self.t.load(t['id'])
        (Path(t['worktree']) / 'wip.txt').write_text('还没提交\n', encoding='utf-8')
        prompt = self.t.hand_over(t['id'], '模型请求超了', '', '')
        t = self.t.load(t['id'])
        self.assertIn('wip 提交', prompt); self.assertIn(t['branch'], prompt)
        self.assertRegex(prompt, r'wip 提交 [0-9a-f]{7,}')
        self.assertFalse(t.get('clone'))
        self.assertEqual((Path(t['worktree']) / 'wip.txt').read_text(encoding='utf-8'), '还没提交\n', 'wip 提交里的改动跟着新工作树走')

    def test_default_member_task_hands_over_with_a_default_scope(self):
        """默认成员的默认范围也照换不误：交接后仍带一份默认范围（不是空串），能力面不变。"""
        self.add('Bo', line='L')
        t = self.e.task(member='Bo', thing='L', agent='agy', model='gemini-4-neon-medium', status='failed')
        self.assertEqual(t.get('scope_profile'), 'default')
        self.t.hand_over(t['id'], '模型请求超了', '', '')
        t = self.t.load(t['id'])
        self.assertTrue(t.get('scope')); sc = self.read(t)
        self.assertEqual((sc.get('profile'), sc.get('caps')), ('default', '*'))
        self.assertEqual(t.get('scope_profile'), 'default')

    def test_handover_keeps_the_existing_checkpoint(self):
        """换智能体接手不再按同类中位数重估：已有的检查点不抬高、不压低。"""
        self.add('NoLine', agent='agy')
        t = self.e.task(member='NoLine', thing='一次性', agent='agy', model='gemini-4-neon-medium', status='failed', budget=37, budget_why='测试')
        self.t.hand_over(t['id'], '模型请求超了', '', '')
        x = self.t.load(t['id'])
        self.assertEqual((x['budget'], x['budget_why']), (37, '测试'))

    def test_handover_freeze_failure_leaves_task_untouched_and_says_why(self):
        """句 5：冻结失败时任务不开工、scope 不被清空，失败原因写明是范围冻结失败。"""
        t = self.scoped_ann()
        Path(t['scope']).write_text('{broken', encoding='utf-8')
        with self.assertRaises(RuntimeError) as cm:
            self.t.hand_over(t['id'], '模型请求超了', '', '')
        self.assertIn('重新冻结权限范围失败', str(cm.exception))
        x = self.t.load(t['id'])
        self.assertEqual((x['agent'], x['scope'], x['status']), (t['agent'], t['scope'], 'failed'))
        self.assertIn('交接时冻结范围失败', Path(self.t.DECISIONS).read_text(encoding='utf-8'), '决策日志记下原因')

    def test_handover_freeze_failure_goes_back_as_failed_with_the_reason(self):
        """带范围的 agy 成员沙箱没搭成、范围又冻结不了：不换家开工，按失败收、写明原因，上级看得到。"""
        t = self.scoped_ann(status='running')
        Path(t['scope']).write_text('{broken', encoding='utf-8')
        self.t.sandbox = lambda x: None
        self.t.run(t['id'])
        x = self.t.load(t['id'])
        self.assertEqual((x['status'], x.get('agent')), ('failed', 'agy'))
        self.assertEqual(x['scope'], t['scope'], 'scope 没被清空，也没换')
        last = self.t.events(x['id'])[-1]['text']
        self.assertIn('重新冻结权限范围失败', last)

    def test_owner_retier_crosses_harness_and_keeps_the_frozen_scope(self):
        """句 1、4 的 /model 这条：主人点名换家，带权限范围的成员任务照样换；范围按成员重新冻结，fixed 不变。"""
        t = self.scoped_ann()
        before = self.read(t)
        out = self.t.retier(t['id'], '主人', '主人用 /model 换的', agent='claude')
        self.assertEqual(out, '', out)
        x = self.t.load(t['id'])
        self.assertEqual((x.get('agent') or 'claude'), 'claude')
        self.assertTrue(x['scope']); self.assertNotEqual(x['scope'], t['scope'])
        after = self.read(x)
        self.assertNotEqual(after['freeze_id'], before['freeze_id'])
        for k in ('profile', 'caps', 'read', 'mcp'): self.assertEqual(after.get(k), before.get(k), k)
        self.assertNotIn('harness', after)

    def test_switch_refusals_carry_only_the_eight_reason_codes(self):
        """句 3：交接、超时重跑、/model 被拒时，原因码只属于这 8 个；旧理由和旧文案不再出现。"""
        t = self.scoped_ann()   # 派活时点名的（任务上记着 agent_auto=False）：系统不许换
        self.t.update(t['id'], agent_auto=False)
        with self.assertRaises(RuntimeError) as cm:
            self.t.hand_over(t['id'], '模型请求超了', '', '')
        texts = [str(cm.exception)]
        x = self.t.load(t['id'])
        self.assertEqual(x['switch_refusal']['code'], 'EXPLICIT_AGENT')
        self.assertEqual(x['agent'], 'agy'); self.assertEqual(x['scope'], t['scope'])
        t2 = self.scoped_ann(name='Ari')
        self.t.update(t2['id'], agent_auto=False)
        texts.append(self.t.retier(t2['id'], '主人', '主人用 /model 换的', agent='nonsense-agent'))
        self.assertIn(self.t.load(t2['id'])['switch_refusal']['code'], self.t.SWITCH_REASONS)
        t3 = self.scoped_ann(name='Amy')
        texts.append(self.t.retier(t3['id'], '主人', '主人用 /model 换的', agent='claude'))
        self.assertEqual(texts[-1], '', '点名换家只受“这家是点名的”管，带范围不再是理由')
        for text in texts:
            for w in self.OLD_WORDING: self.assertNotIn(w, text)
        self.assertEqual(len(self.t.SWITCH_REASONS), 8)

    def test_switch_reason_codes_come_from_real_situations(self):
        """句 3：8 个原因码不是只在枚举里摆着，各在它对应的情形下发出（agents.switch_unfit），拒绝的话里带着原因码。"""
        ag, me = self.t.agents, self.me
        def scoped(name, tools, agent='devin', **kw):
            self.add(name, agent='agy', line='L', tools=tools)
            kw.setdefault('status', 'failed')
            return self.e.task(member=name, thing='L-' + name, agent='agy', agent_first='agy', model='gemini-4-neon-medium', **kw)
        read = scoped('Cap', 'Read LS')   # 范围里有 fs.search.list：Devin 没有列目录的原生工具
        self.assertEqual(ag.switch_unfit(me, 'devin', read)[0], 'CAPABILITY_MISSING'); self.assertIn('fs.search.list', ag.switch_unfit(me, 'devin', read)[1])
        self.assertEqual(ag.switch_unfit(me, 'agy', read), ('', ''), '同一家有这个工具：能换')
        cloud = scoped('Cld', 'Read'); self.t.update(cloud['id'], exec='cloud', forced=True)
        self.assertEqual(ag.switch_unfit(me, 'devin', self.t.load(cloud['id']))[0], 'CLOUD_SCOPE_UNSUPPORTED')
        chat = scoped('Chat', 'Read', status='waiting'); self.t.update(chat['id'], chat=True, forced=True)
        self.assertEqual(ag.switch_unfit(me, 'devin', self.t.load(chat['id'])), ('', ''), '能续接会话的照换')
        old = dict(ag.AGENTS['devin'].caps); ag.AGENTS['devin'].caps = dict(old, resume=False)
        try:
            code, why = ag.switch_unfit(me, 'devin', self.t.load(chat['id']))
            self.assertEqual(code, 'RESUME_UNSUPPORTED')
            out = self.t.switch_refused(self.t.load(chat['id']), code, why, 'devin')
            self.assertIn('RESUME_UNSUPPORTED', out); self.assertEqual(self.t.load(chat['id'])['switch_refusal']['code'], 'RESUME_UNSUPPORTED')
        finally: ag.AGENTS['devin'].caps = old
        shell = scoped('Shl', 'Read Bash')   # 带读边界、又要跑 shell；不带搜索能力，免得先撞上 CAPABILITY_MISSING
        for target in ('agy', 'devin'):   # MR6 起这两家的 shell 命令由钩子改写进 bwrap（agy 按 stream-json）：带读边界又能守 shell 边界，能接
            with self.subTest(boundary_shell=target):
                self.assertEqual(ag.switch_unfit(me, target, shell), ('', ''), '改写进箱的家接得住带读边界的 shell')
        read_only = scoped('Shn', 'Read')   # 有读边界、没有 shell：shell 边界不拦
        for target in ('agy', 'devin'):
            with self.subTest(boundary_no_shell=target):
                self.assertEqual(ag.switch_unfit(me, target, read_only), ('', ''))
        sc = json.loads(Path(shell['scope']).read_text())   # 旧范围形状：有 shell、没有读边界（没有 v2 头，read 也是空），不拦
        for k in ('scope_version', 'caps_catalog', 'profile', 'caps', 'freeze_id', 'enforce_read'): sc.pop(k, None)
        Path(shell['scope']).write_text(json.dumps(sc, ensure_ascii=False), encoding='utf-8')
        for target in ('agy', 'devin'):
            with self.subTest(no_boundary_shell=target):
                self.assertEqual(ag.switch_unfit(me, target, self.t.load(shell['id'])), ('', ''))
        acp = {'transport': 'acp'}   # agy 配 ACP：答不了 shell 改写，只能看 stream-json 启动面预检（夹具的假 agy 的 --help 没有那些参数）
        for name, want in (('claude', ''), ('agy', ''), ('devin', ''), ('pi', ''), ('zcode', ''),
                           ('agy', 'SHELL_BOUNDARY_UNSUPPORTED')):
            with self.subTest(shell_boundary_harness=name, conf=acp if want else {}):
                self.assertEqual(bool(ag.shell_boundary_ok(ag.AGENTS[name], acp if want else {})), bool(want), name)
        acped = scoped('Acp', 'Read Bash')
        self.t.T['agents']['agy'].update(transport='acp')
        try:
            code, why = ag.switch_unfit(me, 'agy', self.t.load(acped['id']))
            self.assertEqual(code, 'SHELL_BOUNDARY_UNSUPPORTED', 'agy 配 ACP 且预检不过，带读边界又要跑 shell 的活换不过去')
            out = self.t.switch_refused(self.t.load(acped['id']), code, why, 'agy')
            self.assertIn('SHELL_BOUNDARY_UNSUPPORTED', out); self.assertEqual(self.t.load(acped['id'])['switch_refusal']['code'], 'SHELL_BOUNDARY_UNSUPPORTED')
        finally: self.t.T['agents']['agy'].pop('transport', None)
        self.assertEqual(ag.switch_unfit(me, 'nobody', shell)[0], 'AGENT_NOT_INSTALLED', '没登记的家：没装')

    def test_scoped_member_that_hands_back_failed_is_swapped(self):
        """带权限的成员按失败交回：跟别的任务一样走换智能体接手（权限跟成员走），原样换 Claude。"""
        t = self.scoped_ann(status='running')
        can, how = self.t.swap_plan(t, True)
        self.assertTrue(can); self.assertEqual(how, self.t.hand_over)


class TokenTest(Base):
    def head(self, t, ctx, ago):
        p = self.t._sib_path(t, '.json'); s = self.t.sibling(t)
        s.update(project=self.t.sibling_key(t)[0], thing=t.get('thing'), heads={t.get('model') or '': {'head': t['session_id'], 'ctx': ctx, 'last_used': time.time() - ago, 'total': 0, 'task': t['id']}})
        self.t._sib_write(p, s)

    def test_member_policy_resumes_small_cold_session(self):
        self.t.T['sibling_warm_min'] = 55
        self.add('Max', line='L')
        a = self.e.task(member='Max', thing='L', status='done')
        self.t.update(a['id'], status='done')
        self.head(a, 40000, 3 * 3600)
        b = self.e.task(member='Max', thing='L', status='approved')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), a['session_id'])   # 冷了但上下文小：成员接着
        self.head(a, 90000, 3 * 3600)
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 冷了、上下文大：带档案新开
        self.head(a, 90000, 60)
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), a['session_id'])   # 热的：接着
        self.cmd('member', do='set', name='Max', token='max_ctx=50000')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 成员自己的上限
        self.cmd('member', do='set', name='Max', session='新开', token='max_ctx=150000')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')
        o = self.e.task(thing='L2', status='done'); self.t.update(o['id'], status='done'); self.head(o, 40000, 3 * 3600)
        self.assertEqual(self.t.sibling_fork(self.t.load(self.e.task(thing='L2', status='approved')['id'])), '')   # 不是成员：凉了就新开（原来的规矩）

    def test_claude_env_only_for_members(self):
        self.add('Max', line='L', token='compact_window=200000 cache_ttl=1h')
        t = self.e.task(member='Max', thing='L')
        env = self.t.advisor_env(t)
        self.assertEqual((env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'], env['CLAUDE_CODE_PROMPT_CACHE_TTL']), ('200000', '1h'))
        self.assertNotIn('CLAUDE_CODE_AUTO_COMPACT_WINDOW', self.t.advisor_env(self.e.task(title='普通')))
        self.assertFalse(self.cmd('member', do='set', name='Max', token='compact_window=5000')[0])   # 低于 Claude 的下限
        self.assertFalse(self.cmd('member', do='set', name='Max', token='乱写=1')[0])

    def test_agy_continues_same_conversation(self):
        self.add('Ann', agent='agy', line='写稿')
        wt = str(self.e.work / 'wt-agy')
        a = self.e.task(member='Ann', thing='写稿', agent='agy', model='gemini-4-neon-medium', status='done')
        self.t.update(a['id'], status='done', session_id='conv-1', worktree=wt)
        self.head(self.t.load(a['id']), 0, 5 * 3600)
        b = self.e.task(member='Ann', thing='写稿', agent='agy', model='gemini-4-neon-medium', status='approved')
        self.t.update(b['id'], worktree=wt)
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'conv-1')   # 同一工作树照旧续会话
        cmd, _ = self.t.agents.Agy({'model': 'gemini-4-neon-medium'})._cmd('gemini-4-neon-medium', '', 'conv-1'), None
        self.assertIn('--conversation', cmd)
        self.t.update(a['id'], status='failed')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 上一个没收完：不接半截的对话

    def test_agy_acp_resume_only_in_same_worktree(self):
        """agy 换工作树不续旧会话（stream-json 和 ACP 都一样：续的是服务端会话，cwd 换不了；真机第三轮 proj#9 也实测 stream-json 绑原目录）。
        换工作树新开，档案里记一笔（去重）；同一工作树照续。"""
        for i, transport in enumerate(('stream-json', 'acp')):
            with self.subTest(transport=transport):
                self.t.T['agents']['agy']['transport'] = transport
                try:
                    name, thing = f'Ann{i}', f'写稿{i}'
                    self.add(name, agent='agy', line=thing)
                    wt_a, wt_b, wt_c = (str(self.e.work / f'wt-{transport}-{x}') for x in 'abc')
                    a = self.e.task(member=name, thing=thing, agent='agy', model='gemini-4-neon-medium', status='done')
                    self.t.update(a['id'], status='done', session_id='conv-1', worktree=wt_a)
                    self.head(self.t.load(a['id']), 0, 5 * 3600)
                    b = self.e.task(member=name, thing=thing, agent='agy', model='gemini-4-neon-medium', status='approved')
                    self.t.update(b['id'], worktree=wt_b)
                    self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '', '换工作树：两种传输都不续会话')
                    notes = self.t._sib_path(self.t.load(b['id']), '.md')
                    text = Path(notes).read_text(encoding='utf-8')
                    expected = 'agy 走 ACP 续会话不能换工作目录' if transport == 'acp' else 'agy 续会话不能换工作目录'
                    self.assertIn(expected, text, f'{transport} 的档案笔记用对应文案')
                    if transport == 'stream-json': self.assertNotIn('走 ACP', text, 'stream-json 文案不误称仅 ACP')
                    self.assertIn('yb-acp-cwd-note:v1', text, '档案里要记一笔为什么新开')
                    self.assertEqual(text.count('yb-acp-cwd-note:v1'), 1, '去重按固定机器标记，不按翻译后的句子')
                    self.t.update(b['id'], worktree=wt_c)
                    self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')   # 又换工作树也不续
                    self.assertEqual(Path(notes).read_text(encoding='utf-8').count('yb-acp-cwd-note:v1'), 1, '同一个原因只记一次')
                    self.t.update(b['id'], worktree=wt_a)
                    self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'conv-1')   # 同一工作树照续
                finally: self.t.T['agents']['agy'].pop('transport', None)

    def test_devin_member_continues_same_session(self):
        """5.0 S6：Devin 成员跟 agy 一样接着同一段会话（session/load）：隔了很久、上下文不小也接着，成员选“新开”或上一个没收完就不接。"""
        self.add('Dee', agent='devin', line='修缮')
        a = self.e.task(member='Dee', thing='修缮', agent='devin', model='swe-2-1-max', status='done')
        self.t.update(a['id'], status='done', session_id='sid-9')
        self.head(self.t.load(a['id']), 900000, 30 * 3600)
        b = self.e.task(member='Dee', thing='修缮', agent='devin', model='swe-2-1-max', status='approved')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), 'sid-9')
        cmd = self.t.agents.Devin({'model': 'swe-2-1-max'})._cmd('/x/devin/config.json', 'swe-2-1-max', 'sid-9', '/x/devin-stderr.log')
        self.assertEqual(cmd[cmd.index('--session') + 1], 'sid-9')
        self.cmd('member', do='set', name='Dee', session='新开')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '')
        self.cmd('member', do='set', name='Dee', session='接着'); self.t.update(a['id'], status='failed')
        self.assertEqual(self.t.sibling_fork(self.t.load(b['id'])), '', '上一个没收完：不接半截的对话')

    def test_reset_chat_head_for_bucket_covers_member_without_line(self):
        """没有 line 的常驻成员：owner-p2p 对话头同样被 heads_due 扫到，并按桶翻篇删除、记下翻篇时间，空桶不碰。"""
        m = self.add('Max')
        self.assertFalse(m.get('line'))
        thing = self.M.thing_of(m)
        x = self.e.task(member='Max', thing=thing, status='done', model='sonnet', owner=True)
        x = self.t.update(x['id'], chat=True, session_id='s-chat')
        self.t.sibling_save(x, 123, '现状：聊完了')
        ref = self.t._member_sib_ref(m)
        s = self.t.sibling(ref)
        self.assertEqual(s['chat_heads']['owner-p2p']['sonnet']['head'], 's-chat')
        s['chat_heads']['owner-p2p']['sonnet'].update(last_used=time.time() - 52 * 60, ctx=120000)
        self.t._sib_write(self.t._sib_path(ref, '.json'), s)
        self.assertEqual(self.M.heads_due(self.me), [x['id']], '没有 line 的成员 owner-p2p 对话头也该趁热压缩')
        self.assertTrue(self.t.reset_chat_head_for_bucket('owner-p2p'))
        s2 = self.t.sibling(ref)
        self.assertNotIn('owner-p2p', s2.get('chat_heads') or {})
        self.assertGreater(s2.get('chat_reset_at', {}).get('owner-p2p') or 0, 0)
        self.assertGreater(self.t.chat_reset_at(m, 'owner-p2p'), 0)
        self.assertFalse(self.t.reset_chat_head_for_bucket(''))
        self.assertFalse(self.t.reset_chat_head('Max', ''))
        self.assertEqual(self.t.chat_reset_at(m, ''), 0)

    def test_head_loc_sibling_head_bucket_isolation_empty_fail_closed_drop_and_compact(self):
        """_head_loc 对话头/工作头按桶分槽，空桶失败关闭；sibling_drop 精确删槽只按需清顶层，compact 按槽更新。"""
        self.add('Max', line='L')
        thing = 'L'
        def mk(is_chat=False, thing=thing, **kw):
            sid = kw.pop('session_id', None)
            x = self.e.task(**dict({'member': 'Max', 'thing': thing, 'status': 'done', 'model': 'sonnet'}, **kw))
            upd = dict({'chat': True} if is_chat else {}, **({'session_id': sid} if sid is not None else {}))
            if upd: x = self.t.update(x['id'], **upd)
            return self.t.load(x['id'])
        c_own = mk(True, owner=True, session_id='own')
        self.assertEqual(self.t._head_loc(c_own), ('chat', 'owner-p2p', 'sonnet'))
        self.t.sibling_save(c_own, 10, '现状：own')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertEqual(s['chat_heads']['owner-p2p']['sonnet']['head'], 'own')
        self.assertNotEqual(s.get('head'), 'own', '对话头不更新顶层')
        c_grp = mk(True, owner=True, chat='oc_g', chat_type='group', session_id='grp')
        bucket = self.t.chat_bucket_of(c_grp)
        self.assertEqual(self.t._head_loc(c_grp), ('chat', bucket, 'sonnet'))
        self.t.sibling_save(c_grp, 50000, '现状：grp')
        self.assertEqual(self.t.sibling_head(c_own)['head'], 'own')
        self.assertEqual(self.t.sibling_head(c_grp)['head'], 'grp')
        self.assertNotEqual(s.get('head'), 'grp', '群对话头也不更新顶层')
        empty = mk(True, owner=False, chat='oc_e', chat_type='group', session_id='empty')
        self.t.update(empty['id'], _force=True, _touch=False, origin={'channel': 'feishu', 'chat_type': 'group'})
        empty = self.t.load(empty['id'])
        self.assertEqual(self.t.chat_bucket_of(empty), '')
        self.assertIsNone(self.t._head_loc(empty))
        self.assertEqual(self.t.sibling_head(empty), {})
        before = json.loads(json.dumps(self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))))
        self.t.sibling_save(empty, 50, '现状：空桶笔记')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertEqual(s.get('chat_heads'), before.get('chat_heads'), '空桶不写对话头')
        self.assertEqual(s.get('heads'), before.get('heads'))
        self.assertFalse(self.t.sibling_head_compact(empty, True))
        self.t.sibling_drop_head(empty, 'sonnet')
        w = self.e.task(thing='plain', status='done', model='opus')
        w = self.t.update(w['id'], session_id='w')
        self.assertEqual(self.t._head_loc(w), ('work', '', 'opus'))
        self.t.sibling_save(w, 11, '现状：w')
        sw = self.t.sibling({'repo': self.repo, 'thing': 'plain'})
        self.assertEqual(sw['heads']['opus']['head'], 'w')
        self.assertEqual((sw['head'], sw['model']), ('w', 'opus'))
        w_own = mk(False, owner=True, model='opus', session_id='wown')
        self.assertEqual(self.t._head_loc(w_own), ('work', 'owner-p2p', 'opus'))
        self.t.sibling_save(w_own, 12, '现状：wown')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertEqual((s['heads']['opus']['head'], s['head']), ('wown', 'wown'))
        w_grp = mk(False, owner=True, chat='oc_g', chat_type='group', model='sonnet', session_id='wgrp')
        gb = self.t.chat_bucket_of(w_grp)
        self.assertEqual(self.t._head_loc(w_grp), ('work', gb, f'sonnet@{gb}'))
        self.t.sibling_save(w_grp, 13, '现状：wgrp')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertEqual(s['heads'][f'sonnet@{gb}']['head'], 'wgrp')
        self.assertEqual(s['head'], 'wown', '其他工作桶不动顶层')
        w_sys = self.e.task(schedule='proj#S1', thing='sys', status='done', model='sonnet', owner=False)
        w_sys = self.t.update(w_sys['id'], session_id='wsys')
        self.assertEqual(self.t._head_loc(w_sys), ('work', 'sys', 'sonnet@sys'))
        self.t.sibling_save(w_sys, 14, '现状：wsys')
        ssys = self.t.sibling({'repo': self.repo, 'thing': 'sys'})
        self.assertEqual(ssys['heads']['sonnet@sys']['head'], 'wsys')
        self.assertNotIn('head', ssys)
        # compact：对话头按槽更新、不动顶层；工作头 owner-p2p 同步更新顶层
        self.assertTrue(self.t.sibling_head_compact(c_grp, True))
        self.assertEqual(self.t.sibling_head(c_grp)['ctx'], 30000)
        self.assertLess(time.time() - self.t.sibling_head(c_grp)['last_used'], 5)
        self.assertNotEqual(s.get('head'), 'grp')
        w_c = mk(False, owner=True, model='haiku', session_id='wc')
        self.t.sibling_save(w_c, 80000, '现状：wc')
        self.assertTrue(self.t.sibling_head_compact(w_c, True))
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertEqual((s['heads']['haiku']['ctx'], s['ctx']), (30000, 30000))
        self.assertFalse(self.t.sibling_head_compact(dict(w_c, session_id='nope'), True))
        # drop：对话头不动顶层；owner-p2p 工作头匹配才清顶层
        self.t.sibling_drop(c_own, 'sonnet')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertNotIn('sonnet', s['chat_heads'].get('owner-p2p') or {})
        self.assertIn('sonnet', s['chat_heads'].get(bucket) or {})
        self.assertEqual(s['head'], 'wc', '删对话头不动顶层')
        self.t.sibling_drop(w_own, 'opus')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertNotIn('opus', s.get('heads') or {})
        self.assertEqual(s.get('head'), 'wc', '删其他槽不动不匹配顶层')
        self.t.sibling_drop(w_c, 'haiku')
        s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, 'Max')))
        self.assertNotIn('haiku', s.get('heads') or {})
        self.assertEqual(s.get('head'), '', '匹配的 owner-p2p 工作头删除时清顶层')

    def test_warm_compact_picks_idle_big_head(self):
        self.add('Max', line='L')
        a = self.e.task(member='Max', thing='L', status='done'); self.t.update(a['id'], status='done', session_started=True)
        self.head(self.t.load(a['id']), 120000, 52 * 60)
        self.assertEqual(self.M.heads_due(self.me), [a['id']])
        self.head(self.t.load(a['id']), 30000, 52 * 60)
        self.assertEqual(self.M.heads_due(self.me), [])   # 上下文小，凉了也接得上，不用压
        self.head(self.t.load(a['id']), 120000, 20 * 60)
        self.assertEqual(self.M.heads_due(self.me), [])   # 离过期还早
        self.head(self.t.load(a['id']), 120000, 52 * 60)
        self.M.after_compact(self.me, self.t.load(a['id']), True)
        h = self.t.sibling(self.t.load(a['id']))['heads']['sonnet']
        self.assertEqual(h['ctx'], 30000); self.assertLess(time.time() - h['last_used'], 5)
        self.assertEqual(self.M.heads_due(self.me), [])   # 这段空闲压过了


class TriggerTest(Base):
    def test_schedule_trigger_runs_as_member(self):
        self.add('Max', line='运营', model='opus')
        ok, msg = self.cmd('trigger', do='add', member='Max', when='每天 09:00', session='新开', text='看一眼数据，有异常发主控')
        self.assertTrue(ok, msg)
        sc = [x for x in self.t._mod('scheduler').all_() if x.get('member') == 'Max'][-1]
        self.assertEqual((sc['status'], sc['session']), ('active', '新开'))
        self.assertIsNotNone(self.M.get(self.me, 'Max')['perms'])   # 挂了触发器：从此带范围跑
        t = self.t._mod('scheduler').fire(self.me, sc)
        self.assertEqual((t['member'], t['thing'], t['schedule'], t['model'], t['fresh']), ('Max', '运营', sc['ref'], 'opus', True))
        self.assertEqual(json.loads(Path(t['scope']).read_text())['schedule'], sc['ref'])
        self.assertIn('交给Max执行', msg); self.assertIn('每次新开一个会话', msg)
        self.assertIn('权限不超出Max已有范围', msg); self.assertNotIn('会话新开', msg); self.assertNotIn('权限照成员', msg)
        listed = self.cmd('trigger', do='list')[1]
        self.assertIn(sc['ref'], listed)
        self.assertIn('每天 09:00（北京时间；cron 0 9 * * *）交给Max，已启用，下次', listed)
        self.assertNotIn('→', listed); self.assertNotIn('active', listed)
        self.assertFalse(self.cmd('member', do='retire', name='Max')[0])   # 这次运行还没收
        self.t.update(t['id'], status='cancelled')
        self.assertTrue(self.cmd('member', do='retire', name='Max')[0])
        self.assertEqual(self.t._mod('scheduler').by_ref(sc['ref'])['status'], 'stopped')   # 退场：触发器一起停

    def test_webhook_trigger_creates_member_run_once(self):
        self.add('Max', line='运营')
        self.assertIn('没有来源', self.cmd('trigger', do='add', member='Max', source='nope')[1])
        ok, msg = self.cmd('trigger', do='add', member='Max', source='gh', match='@me', session='接着', text='有人提到就回')
        self.assertTrue(ok, msg)
        self.assertIn('当 gh 的事件含“@me”时，交给Max做“有人提到就回”', msg)
        self.assertIn('沿用Max之前的经验', msg); self.assertNotIn('（含', msg)
        w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == 'Max'][-1]
        info = {'delivery': 'd-1'}
        self.b.watch_fire(w, 'gh', info, b'{"text": "hi @me"}')
        self.b.watch_fire(w, 'gh', info, b'{"text": "hi @me"}')   # 同一次投递只建一次
        ts = [x for x in self.t.all_tasks() if x.get('member') == 'Max']
        self.assertEqual(len(ts), 1)
        self.assertEqual((ts[0]['thing'], ts[0].get('fresh')), ('运营', False))
        self.assertIn('有人提到就回', ts[0]['brief'])
        listed = self.cmd('trigger', do='list')[1]
        self.assertIn('当 gh 的事件含“@me”时，交给Max做“有人提到就回”', listed)
        self.assertIn('沿用Max之前的经验', listed); self.assertNotIn('→', listed)

    def member_ctx(self, name='Max'):
        return {'by': name, 'project': 'proj', 'write': True, 'caller': name, 'notify': lambda s: None,
                'creator': {'owner': False, 'private': False, 'name': name,
                            'origin': {'channel': 'feishu', 'chat_id': 'oc_mate', 'chat_type': 'p2p', 'key': 'p2p:oc_mate'}}}

    def action_chain(self, t):
        return self.t._mod('actions').who(self.me, {'task': t['id']})[1]

    def test_member_created_webhook_trigger_records_creator_and_is_not_owner_chain(self):
        """成员自己挂的 webhook 触发器记创建者；触发出来的任务里的动作按同事链要批，不再一律按主人链免批。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('trigger', self.member_ctx(), do='add', member='Max', source='gh', match='@me', session='接着', text='有人提到就回')
        self.assertTrue(ok, msg)
        w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == 'Max'][-1]
        self.assertEqual((w.get('creator') or {}).get('owner'), False, w)
        self.assertEqual((w.get('creator') or {}).get('member'), 'Max', w)
        self.b.watch_fire(w, 'gh', {'delivery': 'd-member'}, b'{"text":"hi @me"}')
        t = [x for x in self.t.all_tasks() if x.get('member') == 'Max'][-1]
        self.assertFalse(self.action_chain(t), '成员创建的 webhook 触发器不能算主人链')

    def test_owner_created_and_legacy_webhook_triggers_keep_owner_chain(self):
        """主人挂的 webhook 触发器照旧是主人链；没有创建者和触发器编号的老任务也照旧，不突然停掉。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('trigger', do='add', member='Max', source='gh', match='@me', session='接着', text='有人提到就回')
        self.assertTrue(ok, msg)
        w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == 'Max'][-1]
        self.assertEqual((w.get('creator') or {}).get('owner'), True, w)
        self.b.watch_fire(w, 'gh', {'delivery': 'd-owner'}, b'{"text":"hi @me"}')
        t = [x for x in self.t.all_tasks() if x.get('member') == 'Max'][-1]
        self.assertTrue(self.action_chain(t))
        legacy = self.e.task(member='Max', thing='成员-Max', owner=False, requester={'channel': 'feishu', 'id': 'trigger', 'name': '触发器（Max）', 'owner': False})
        self.assertTrue(self.action_chain(legacy), '认不出创建者的老触发任务照旧')

    def test_no_project_lead_means_triggers_do_not_start_runs(self):
        """9.4 第 4 条（不变量 6）：挂了成员的定时任务、外部事件（还有评审）起的任务也要项目有主负责人；没有就不开工，记决策，不算触发过；
        定时任务提醒主人一次，外部事件 1 小时内只提醒主人一次。有了主负责人再来就开工。"""
        self.add('Max', line='运营')
        self.assertTrue(self.cmd('trigger', do='add', member='Max', when='每 30 分钟', session='新开', text='看数据')[0])
        self.assertTrue(self.cmd('trigger', do='add', member='Max', source='gh', match='@me', session='接着', text='有人提到就回')[0])
        sc = [x for x in self.t._mod('scheduler').all_() if x.get('member') == 'Max'][-1]
        w = [x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x.get('member') == 'Max'][-1]
        lead = self.M.lead_of(self.me, 'proj')['name']
        saved = self.M.pload(self.me); self.M.psave(self.me, {})   # 项目没有主负责人了
        self.assertIsNone(self.M.lead_of(self.me, 'proj'))
        n = len([x for x in self.t.all_tasks() if x.get('member') == 'Max'])
        alerts = []
        self.assertIs(self.t._mod('scheduler')._run(self.t, sc, time.time(), alerts), False)
        self.assertTrue(alerts and '主负责人' in alerts[0], alerts)
        r = self.M.fire(self.me, self.M.get(self.me, 'Max'), 't', 'b')
        self.assertFalse(r, '成员的触发器直接调也一样'); self.assertIn('主负责人', getattr(r, 'why', ''))
        for i in (1, 2):
            self.b.watch_fire(w, 'gh', {'delivery': f'd-nl{i}'}, b'{"text": "hi @me"}')
        self.assertEqual(len([x for x in self.t.all_tasks() if x.get('member') == 'Max']), n, '没开工')
        self.assertEqual([x for x in self.t._mod('webhook').watches(str(self.e.inst)) if x['id'] == w['id']][0].get('fired', 0), 0, '没开工就不算触发过')
        self.assertEqual(len([s for k, a, s in self.e.sent if '还没有主负责人' in str(s)]), 1, '两次事件只提醒主人一次')
        decs = [json.loads(l) for l in (Path(self.e.inst) / 'state' / 'decisions.jsonl').read_text().splitlines() if l.strip()]
        self.assertTrue([d for d in decs if d.get('kind') == '触发器没开工' and d.get('member') == 'Max'])
        self.M.psave(self.me, saved); self.assertEqual(self.M.lead_of(self.me, 'proj')['name'], lead)
        self.b.watch_fire(w, 'gh', {'delivery': 'd-ok'}, b'{"text": "hi @me"}')
        self.assertEqual(len([x for x in self.t.all_tasks() if x.get('member') == 'Max']), n + 1, '有了主负责人就开工')

    def test_old_coordinator_trigger_goes_to_lead_inbox(self):
        """老实例里留下的“协调”成员身上的触发器：5.0 改投项目主负责人成员（写进它的收件箱，署触发器、不带主人身份），不再有项目经理会话。"""
        self.add('经理')
        TB.edit_member(self.t, '经理', template='协调')   # 老数据：新建已不允许这个模板
        self.assertIsNone(self.M.fire_coord(self.me, self.M.get(self.me, '经理'), '每天早上看一遍看板', 'proj#S9'))
        lead = self.M.lead_of(self.me, 'proj')['name']
        items = [x for t in self.t.all_tasks() if t.get('member') == lead for x in self.t.inbox_items(t['id'])]
        got = [x for x in items if '看板' in x['text']]
        self.assertEqual(len(got), 1, items); self.assertFalse(got[0]['owner']); self.assertTrue(got[0]['who'].startswith('触发器 proj#S9'))
        self.assertEqual([r for r in self.t.dl.load(self.me) if r['to'].get('to') == '项目经理'], [])

    def test_keyed_schedule_trigger_upsert(self):
        """触发器稳定键：同成员同键不建第二份，内容变了按键更新；主人停掉的也只更内容、状态不动，别的成员同键互不相干。"""
        self.add('Max', line='运营'); self.add('Min', line='运营')
        def add(member='Max', key='pack.v1:daily', when='每 30 分钟', session='新开', text='看一眼数据'):
            ctx = dict(self.ctx)
            ok, msg = self.cmd('trigger', ctx, do='add', member=member, when=when, session=session, key=key, text=text)
            return ok, msg, ctx.get('_receipt', {})
        ok, msg, r1 = add(); self.assertTrue(ok, msg); self.assertEqual((r1.get('changed'), bool(r1.get('ref'))), ('created', True))
        n = len(self.t._mod('scheduler').all_())
        ok, msg, r2 = add(); self.assertTrue(ok, msg); self.assertEqual((r2.get('ref'), r2.get('changed')), (r1['ref'], 'none'))
        self.assertEqual(len(self.t._mod('scheduler').all_()), n, '同内容没有建第二份')
        sch = self.t._mod('scheduler'); sc = sch.by_ref(r1['ref']); sch.patch(self.me, sc['id'], runs=3, fails=2, infra=1, skips=4, missing=1, last_run=123.0)
        ok, msg, r3 = add(when='每 45 分钟', session='接着', text='看新的数据')
        self.assertTrue(ok, msg); self.assertEqual((r3.get('ref'), r3.get('changed')), (r1['ref'], 'updated'))
        sc = sch.by_ref(r1['ref']); dump = json.dumps(sc, ensure_ascii=False)
        self.assertEqual((sc['runs'], sc['fails'], sc['infra'], sc['skips'], sc['missing'], sc['last_run']), (3, 2, 1, 4, 1, 123.0), '按键更新运行态和失败计数都保留'); self.assertIn('看新的数据', dump); self.assertIn('45', dump); self.assertEqual(sc['session'], '接着')
        self.assertTrue(self.cmd('trigger', do='stop', ref=r1['ref'])[0])
        ok, msg, r4 = add(when='每 45 分钟', session='接着', text='看新的数据')
        self.assertTrue(ok, msg); self.assertEqual((r4.get('changed'), r4.get('status')), ('none', 'stopped'))
        self.assertEqual(sch.by_ref(r1['ref'])['status'], 'stopped')
        self.assertEqual(sch.by_ref(r1['ref']).get('stopped_by'), '主人')
        ok, msg, r5 = add(when='每 45 分钟', session='接着', text='停着时改内容')
        self.assertTrue(ok, msg); self.assertEqual((r5.get('changed'), r5.get('status')), ('updated', 'stopped'))
        sc = sch.by_ref(r1['ref']); self.assertEqual((sc['status'], sc.get('stopped_by'), sc['brief']), ('stopped', '主人', '停着时改内容'))
        ok, msg, other = add(member='Min', when='每 30 分钟', session='新开', text='看一眼数据')
        self.assertTrue(ok, msg); self.assertEqual(other.get('changed'), 'created'); self.assertNotEqual(other.get('ref'), r1['ref'])
        self.assertIn('pack.v1:daily', self.cmd('trigger', do='list')[1])
        bad = len(self.t._mod('scheduler').all_())
        for key in ('', '有 空格', 'a/b', 'x' * 65):
            ok, msg, meta = add(key=key)
            self.assertFalse(ok, (key, msg)); self.assertFalse(meta); self.assertIn('1–64', msg)
        self.assertEqual(len(self.t._mod('scheduler').all_()), bad)

    def test_keyed_source_trigger_upsert(self):
        """外部事件触发器同一把键也只占一条；更新保留触发次数；主人停掉的也只更内容、状态不动。"""
        self.add('Max', line='运营')
        def add(key='pack.v1:mention', match='@me', text='有人提到就回'):
            ctx = dict(self.ctx)
            ok, msg = self.cmd('trigger', ctx, do='add', member='Max', source='gh', match=match, session='接着', key=key, text=text)
            return ok, msg, ctx.get('_receipt', {})
        ok, msg, r1 = add(); self.assertTrue(ok, msg); self.assertEqual(r1.get('changed'), 'created')
        wh = self.t._mod('webhook')
        one = lambda: [x for x in wh.watches(str(self.e.inst)) if x.get('key') == 'pack.v1:mention']
        self.assertEqual(len(one()), 1)
        w = one()[0]; self.b.watch_fire(w, 'gh', {'delivery': 'd-key'}, b'{"text": "hi @me"}')
        fired = one()[0].get('fired', 0); self.assertGreaterEqual(fired, 1)
        ok, msg, r2 = add(); self.assertEqual((r2.get('ref'), r2.get('changed')), (r1['ref'], 'none'))
        ok, msg, r3 = add(match='@you', text='新的说明')
        self.assertEqual((r3.get('ref'), r3.get('changed')), (r1['ref'], 'updated'))
        w = one()[0]; self.assertEqual((w['fired'], w['match'], w['note']), (fired, '@you', '新的说明'))
        self.assertTrue(self.cmd('trigger', do='stop', ref=r1['ref'])[0])
        ok, msg, r4 = add(match='@you', text='新的说明')
        self.assertTrue(ok, msg); self.assertEqual((r4.get('changed'), r4.get('status')), ('none', 'stopped'))
        self.assertEqual(one()[0]['status'], 'stopped')
        self.assertEqual(one()[0].get('stopped_by'), '主人')
        ok, msg, r5 = add(match='@all', text='停着时改内容')
        self.assertTrue(ok, msg); self.assertEqual((r5.get('changed'), r5.get('status')), ('updated', 'stopped'))
        self.assertEqual((one()[0]['status'], one()[0].get('stopped_by'), one()[0]['match']), ('stopped', '主人', '@all'))
        self.assertIn('pack.v1:mention', self.cmd('trigger', do='list')[1])


    def test_keyed_paused_states_stay_paused(self):
        """探针失效暂停、连续失败暂停时同键 add 只改内容：回执带 paused，状态和暂停原因不动。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.pause', text='x')
        self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
        for reason, want in (('probe_sig', '/schedule approve'), ('fails', '/schedule resume')):
            sc = sch.by_ref(ref)
            sch.patch(self.me, sc['id'], status='paused', pause_reason=reason, paused_by='系统')
            c2 = dict(self.ctx)
            ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.pause', text='x2' if reason == 'fails' else 'x')
            self.assertTrue(ok, (reason, msg)); self.assertEqual((c2['_receipt'].get('changed'), c2['_receipt'].get('status')), ('none', 'paused'))
            c3 = dict(self.ctx)
            ok, msg = self.cmd('trigger', c3, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.pause', text='x2' if reason == 'probe_sig' else 'x3')
            self.assertTrue(ok, (reason, msg)); self.assertEqual((c3['_receipt'].get('changed'), c3['_receipt'].get('status')), ('updated', 'paused'))
            want_text = 'x2' if reason == 'probe_sig' else 'x3'
            sc = sch.by_ref(ref); self.assertEqual((sc['status'], sc.get('pause_reason'), sc['brief']), ('paused', reason, want_text))
            self.assertNotIn('下次', msg); self.assertIn('恢复后按原时间继续', msg); self.assertIn(want, msg)

    def test_keyed_sensitive_update_waits_for_owner_and_keeps_old_live(self):
        """verify 属于要主人点头的部分：更新先存候选，旧内容继续生效；批准后整份换上且运行态保留。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler'); P = self.t._mod('perms')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.sec', text='旧任务')
        self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
        sc = sch.by_ref(ref); sch.patch(self.me, sc['id'], runs=4, fails=2)
        c2 = dict(self.ctx, caller='Max')
        ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.sec', text='新任务', verify='echo ok')
        self.assertTrue(ok, msg); self.assertIn('权限请求', msg)
        cur = sch.by_ref(ref)
        self.assertEqual(cur['brief'], '旧任务', '批下来之前旧内容继续生效')
        self.assertTrue(cur.get('pending_update'), '候选内容先存在待批更新里')
        pid = cur['pending_update']['perm']
        self.assertEqual(len([x for x in P.load(self.me)['reqs'] if x['exec']['type'] == 'schedupd']), 1)
        out = self.b.perm_decide(pid, 'once')
        self.assertIn('更新', out, out)
        cur = sch.by_ref(ref)
        self.assertEqual((cur['brief'], cur['verify'], cur['runs'], cur['fails'], cur['status']), ('新任务', 'echo ok', 4, 2, 'active'))
        self.assertFalse(cur.get('pending_update'))
        self.assertFalse((cur.get('creator') or {}).get('owner'), '成员链提交的待批更新，批准后也不能借主人身份')

    def schedule_scope(self, sc, candidate=False):
        if candidate:
            scope = sc['pending_update']['candidate'].get('scope')
            if isinstance(scope, dict): return scope
        path = sc.get('scope') if isinstance(sc.get('scope'), str) else ''
        path = path or os.path.join(self.t._mod('scheduler').DIR, str(sc['id']), 'scope.json')
        return json.loads(Path(path).read_text(encoding='utf-8'))

    def fire_scope_refresh(self, ref):
        """模拟一次开火：scheduler 在开工那一刻按成员当下有效权限现算范围写回 scope.json。"""
        sch = self.t._mod('scheduler')
        sc = sch.by_ref(ref)
        sch.refresh_at_fire(self.me, sc)
        return self.schedule_scope(sch.by_ref(ref))

    def add_keyed_schedule(self, member='Max', key='recipe.scope', verify=''):
        sch = self.t._mod('scheduler')
        ctx = dict(self.ctx)
        kw = dict(do='add', member=member, when='每 30 分钟', session='新开', key=key, text='看一遍')
        if verify: kw['verify'] = verify
        ok, msg = self.cmd('trigger', ctx, **kw)
        self.assertTrue(ok, msg)
        return sch.by_ref(ctx['_receipt']['ref'])

    def approve_next_member_perm(self):
        aid = self.M.pending_ids(self.me)[-1]
        out = self.M.approve(self.me, aid)
        self.assertIn('批了', out)
        return aid

    def test_owner_approval_recomputes_schedule_trigger_scope(self):
        """主人后来批 MCP：这个成员名下在用的定时触发器范围当场重算；别的成员的触发器不动。"""
        self.add('Max', line='运营'); self.add('Min', line='运营')
        sc = self.add_keyed_schedule('Max', 'recipe.max')
        other = self.add_keyed_schedule('Min', 'recipe.min')
        self.assertEqual(self.schedule_scope(sc).get('mcp'), [])
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail', why='要读邮件')
        self.assertTrue(ok, msg)
        self.approve_next_member_perm()
        self.assertEqual(self.schedule_scope(sc).get('mcp'), [], '批准本身不改 scope.json：范围在每次开火那一刻现算')
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), ['gmail'], '批准后下一次触发带上')
        self.assertEqual(self.fire_scope_refresh(other['ref']).get('mcp'), [], '别的成员的触发器不变')

    def test_parent_delegation_recomputes_schedule_trigger_scope(self):
        """上级已获批的范围直接下放给下级时，也同样重算下级名下在用的定时触发器。"""
        self.add('Parent', line='运营')
        ok, msg = self.cmd('member', do='set', name='Parent', mcp='gmail', why='上级先获批')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        self.add('Kid', parent='Parent', line='运营')
        sc = self.add_keyed_schedule('Kid', 'recipe.kid')
        self.assertEqual(self.schedule_scope(sc).get('mcp'), [])
        ok, msg = self.cmd('member', do='set', name='Kid', mcp='gmail', why='下级也要读邮件')
        self.assertTrue(ok, msg); self.assertIn('下放', msg)
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), ['gmail'], '下放后下一次触发带上')

    def test_approval_recomputes_pending_keyed_update_scope_too(self):
        """带键定时更新还在等主人批时，候选内容里的范围也跟着换：后批的更新不把旧的空范围写回去。"""
        self.add('Max', line='运营')
        sc = self.add_keyed_schedule('Max', 'recipe.pending')
        ctx = dict(self.ctx, caller='Max')
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='recipe.pending', text='新任务', verify='echo ok')
        self.assertTrue(ok, msg)
        cur = self.t._mod('scheduler').by_ref(sc['ref'])
        self.assertTrue(cur.get('pending_update'), '夹具：候选更新还没等批')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail', why='要读邮件')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        cur = self.t._mod('scheduler').by_ref(sc['ref'])
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), ['gmail'], '开火那一刻按成员当下有效权限现算')
        self.assertEqual(self.schedule_scope(cur, candidate=True).get('mcp'), [], '候选里写的是登记时的快照，开火现算不看它')

    def test_approval_of_outside_read_path_recomputes_schedule_trigger_scope(self):
        """项目外的读权限后来才批也一样：重算后范围里多出这条路径，别的项和投递目标还是触发器原来定下的。"""
        self.add('Max', line='运营')
        sc = self.add_keyed_schedule('Max', 'recipe.read')
        before = self.schedule_scope(sc)
        self.assertNotIn(os.path.realpath(self.shared), before.get('read'))
        ok, msg = self.cmd('member', do='set', name='Max', read=self.shared, why='要看对照材料')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        after = self.fire_scope_refresh(sc['ref'])
        self.assertIn(os.path.realpath(self.shared), after.get('read'))
        self.assertEqual(after.get('to'), before.get('to'), '投递目标不是权限，不跟着变')
        self.assertEqual({k: v for k, v in after.items() if k != 'read'}, {k: v for k, v in before.items() if k != 'read'})

    def test_scope_refresh_keeps_pending_candidates_own_recipient(self):
        """待批的候选更新自己定了别的投递目标时，重算只换它的权限，目标照候选自己定的留。"""
        self.add('Max', line='运营'); self.add('Min', line='运营')
        sc = self.add_keyed_schedule('Max', 'recipe.candto')
        sch = self.t._mod('scheduler')
        cur = sch.by_ref(sc['ref'])
        cand = json.loads(json.dumps(cur, ensure_ascii=False))
        cand['to'] = self.t.members.ref_text(self.me, 'Min')
        cand['scope'] = dict(self.schedule_scope(cur), to=cand['to'])
        cur['pending_update'] = {'spec': {}, 'candidate': cand, 'by': 'Max', 'at': 0, 'perm': '', 'fp': '', 'gen': 0, 'fields': ['verify']}
        sch.save(cur)
        self.assertNotEqual(cand['to'], cur.get('to'), '夹具：候选的投递目标要和在用的那条不同')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail', why='要读邮件')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        cur = sch.by_ref(sc['ref'])
        self.assertEqual(self.schedule_scope(cur, candidate=True).get('to'), cand['to'], '候选整个不被批准动作碰')
        after = self.fire_scope_refresh(sc['ref'])
        self.assertEqual(after.get('mcp'), ['gmail'])
        self.assertEqual(after.get('to'), sc.get('to'), '开火现算不动投递目标：它不是权限')

    def test_keyed_update_perm_text_short_writes_read_paths(self):
        """keyed 定时更新审批的读范围同样走短写：发给主人的审批文字不露机器内的绝对路径。"""
        self.add('Max', read=self.shared, line='运营')
        self.M.approve(self.me, 'm1')
        sch, P = self.t._mod('scheduler'), self.t._mod('perms')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.sec', text='旧任务')
        self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
        c2 = dict(self.ctx, caller='Max')
        ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.sec', text='新任务', verify='echo ok')
        self.assertTrue(ok, msg)
        cur = sch.by_ref(ref); x = P.get(self.me, cur['pending_update']['perm'])
        text = P.text_of(self.me, x)
        raw = os.path.realpath(self.shared)
        short = self.me.present.short_path(raw)
        self.assertNotEqual(short, raw, '夹具：这个路径在实例里要能短写')
        self.assertIn(short, text)
        self.assertNotIn(raw, text)

    def test_fire_time_scope_shrinks_when_member_perms_narrow(self):
        """成员收窄权限（已获批的范围里直接返回，不走批准）后：下一次触发开工那一刻现算，旧范围里的项不再带上。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail x', why='先要两个')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        sc = self.add_keyed_schedule('Max', 'recipe.narrow')
        self.assertEqual(sorted(self.fire_scope_refresh(sc['ref']).get('mcp')), ['gmail', 'x'], '夹具：两个都带')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail', why='收窄成只要 gmail')
        self.assertTrue(ok, msg)
        after = self.fire_scope_refresh(sc['ref'])
        self.assertEqual(after.get('mcp'), ['gmail'], '收窄后下一次触发没有 x 了')

    def owner_msg(self, text):
        """主人发消息的入口：斜杠命令经 perm_command 进服务。"""
        return self.b.perm_command(self.e.ev(text, sender=OWNER), text, True)

    def test_owner_revokes_approved_member_perm_via_perms_message(self):
        """主人发消息入口走全程：/allow 批给成员的 MCP 在 /perms 里看得见、/perms revoke 认得它，收回后下一次定时真没有；别的成员不受影响。"""
        self.add('Max', line='运营'); self.add('Min', line='运营')
        sc = self.add_keyed_schedule('Max', 'recipe.rvown')
        other = self.add_keyed_schedule('Min', 'recipe.rvoth')
        for name in ('Max', 'Min'):
            ok, msg = self.cmd('member', do='set', name=name, mcp='gmail', why='要读邮件')
            self.assertTrue(ok, msg)
        for name in ('Max', 'Min'):
            pid = self.pending_member_pid(name)
            self.owner_msg(f'/allow {pid}')
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), ['gmail'], '夹具：批准后下一次触发带上')
        listing = self.owner_msg('/perms')
        self.assertIn('Max', listing); self.assertIn('gmail', listing)
        self.assertIn('撤了', self.owner_msg('/perms revoke Max 1'))
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), [], '收回后下一次触发真没有')
        self.assertEqual(self.fire_scope_refresh(other['ref']).get('mcp'), ['gmail'], '别的成员不受影响')
        self.assertEqual(self.M.approved_items(self.me, 'Max'), [], '成员档案里这项已批也收掉了')

    def test_perm_lists_say_only_what_is_effective_now_and_flag_wanted_but_unapproved(self):
        """/perms 和成员档案（member show）跟有效权限一个口径。
        批过 gmail、x 以后成员把范围改小到只剩 gmail：有效权限里没有 x 了，/perms 不再列 x（编号跟着变，第 1 条就是 gmail），档案里“已获批的项目外”也没有 x。
        /perms revoke 收掉 gmail：档案里仍记着它想要 gmail，但写明是“想要、没批”（不生效），不混进已获批；/perms 里也没有了。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail x', why='要读邮件')
        self.assertTrue(ok, msg)
        self.owner_msg(f"/allow {self.pending_member_pid('Max')}")
        line = lambda: [x for x in self.cmd('member', do='show', name='Max')[1].split('\n') if x.startswith('权限：')][0]
        self.assertIn('第 1 条：项目外权限 范围-MCP：gmail', self.owner_msg('/perms')); self.assertIn('第 2 条：项目外权限 范围-MCP：x', self.owner_msg('/perms'))
        self.assertIn('已获批的项目外：gmail、x', line()); self.assertNotIn('没批', line(), '都批了：不说没批')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'Max'))['mcp'], ['gmail'])
        listing = self.owner_msg('/perms')
        self.assertIn('第 1 条：项目外权限 范围-MCP：gmail', listing); self.assertNotIn('gmail、x', listing); self.assertNotIn('MCP：x', listing, '范围改小以后，批过但不再生效的 x 不列')
        self.assertIn('已获批的项目外：gmail', line()); self.assertRegex(line(), r'已获批的项目外：gmail$')
        self.assertIn('撤了', self.owner_msg('/perms revoke Max 1'))   # 编号跟列表一致：第 1 条就是 gmail
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'Max'))['mcp'], [], '收回了')
        after = line()
        self.assertIn('gmail', after, '档案里仍记着它想要 gmail')
        self.assertIn('没批', after, '写明是没批')
        self.assertNotRegex(after, r'已获批的项目外：[^；]*gmail', '不混进已获批')
        self.assertEqual(self.owner_msg('/perms').count('gmail'), 0, '/perms 里没有了')
        self.assertNotIn('第 1 条：项目外权限 范围-MCP：x', self.owner_msg('/perms revoke Max 2'), 'x 批过但不再要：没有它的编号可撤')

    def test_owner_chain_clears_member_perm_kind_with_clear_word(self):
        """主控（主人私聊链）member --do set --mcp 无 把这一类清空：不再回“没写要改什么”，下一次定时真没有。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail', why='要读邮件')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        sc = self.add_keyed_schedule('Max', 'recipe.clr')
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), ['gmail'], '夹具')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='无', why='不用读了')
        self.assertTrue(ok, msg); self.assertNotIn('没写要改什么', msg)
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), [], '清空后下一次触发真没有')

    def test_member_self_set_only_narrows(self):
        """普通成员自己只能当场收窄：收窄成子集可以；加宽只变成一条发给主人的申请，批之前范围不变；动别的字段、改投递目标都拒绝。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail x', why='先要两个')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        c2 = dict(self.ctx, caller='Max')
        ok, msg = self.cmd('member', c2, do='set', name='Max', mcp='gmail', why='收窄')
        self.assertTrue(ok, msg)
        ok, msg = self.cmd('member', c2, do='set', name='Max', mcp='gmail y', why='加宽')
        self.assertTrue(ok, msg); self.assertIn('申请', msg)
        self.assertEqual(self.M.get(self.me, 'Max')['perms']['mcp'], ['gmail'], '主人批之前不加宽')
        self.assertFalse(self.cmd('member', c2, do='set', name='Max', intro='换介绍')[0])
        self.assertFalse(self.cmd('member', c2, do='set', name='Max', mcp='gmail', to='Min')[0])

    def test_fire_time_scope_empty_when_member_perms_revoked(self):
        """成员权限整项撤掉：下一次触发开工那一刻现算，MCP 一个都不带。"""
        self.add('Max', line='运营')
        ok, msg = self.cmd('member', do='set', name='Max', mcp='gmail', why='要读邮件')
        self.assertTrue(ok, msg); self.approve_next_member_perm()
        sc = self.add_keyed_schedule('Max', 'recipe.revoke')
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), ['gmail'], '夹具')
        m = self.M.get(self.me, 'Max')
        self.M.patch(self.me, 'Max', perms=dict(m.get('perms') or {}, mcp=[]))
        self.assertEqual(self.fire_scope_refresh(sc['ref']).get('mcp'), [], '撤销整项后下一次触发没有')

    def test_fire_time_scope_never_exceeds_current_effective(self):
        """scope.json 里被写进了超出成员当下有效权限的项（旧范围残留、手改）：开火现算不放宽，一律按当下有效权限重写。"""
        self.add('Max', line='运营')
        sc = self.add_keyed_schedule('Max', 'recipe.nowiden')
        sch = self.t._mod('scheduler')
        path = os.path.join(sch.DIR, str(sc['id']), 'scope.json')
        stale = self.schedule_scope(sc)
        stale['mcp'] = ['gmail', 'x']   # 成员从没批过 x：残留或手改都不能生效
        Path(path).write_text(json.dumps(stale, ensure_ascii=False), encoding='utf-8')
        after = self.fire_scope_refresh(sc['ref'])
        self.assertEqual(after.get('mcp'), [], '越出当下有效权限的一律不放宽')

    def test_stop_paused_trigger_is_idempotent_and_keeps_pause(self):
        """暂停着的触发器再 stop 回 ok，但状态、暂停原因和暂停信息不被覆写成停用。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.stop-pause', text='x')
        self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
        sc = sch.by_ref(ref); sch.patch(self.me, sc['id'], status='paused', pause_reason='probe_sig', paused_by='系统', paused_at=123.0)
        before = dict(sch.by_ref(ref))
        ok, msg = self.cmd('trigger', do='stop', ref=ref)
        self.assertTrue(ok, msg)
        cur = sch.by_ref(ref)
        self.assertEqual((cur['status'], cur.get('pause_reason'), cur.get('paused_by'), cur.get('paused_at')), ('paused', 'probe_sig', '系统', 123.0))
        self.assertFalse(cur.get('stopped_by'), '暂停不能被覆写成停用')

    def test_keyed_sensitive_apply_preserves_stop_and_pause(self):
        """待批期间停掉或暂停：批准后候选只换内容，当前启停状态、原因和停止信息逐字段保留。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler')
        for key, state in (('pack.stop-apply', 'stopped'), ('pack.pause-apply', 'paused')):
            ctx = dict(self.ctx)
            ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key=key, text='旧任务')
            self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
            c2 = dict(self.ctx)
            ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key=key, text='新任务', verify='echo ok')
            self.assertTrue(ok, msg); pid = sch.by_ref(ref)['pending_update']['perm']
            sc = sch.by_ref(ref)
            if state == 'stopped': sch.patch(self.me, sc['id'], status='stopped', stopped_by='主人', stopped_why='trigger --do stop', stopped_at=123.0)
            else: sch.patch(self.me, sc['id'], status='paused', paused_by='系统', pause_reason='probe_sig', paused_at=123.0)
            before = {k: sch.by_ref(ref).get(k) for k in sch.STATE_KEYS}
            out = self.b.perm_decide(pid, 'once')
            self.assertIn('更新', out, out)
            cur = sch.by_ref(ref)
            self.assertEqual(cur['brief'], '新任务')
            self.assertEqual({k: cur.get(k) for k in sch.STATE_KEYS}, before)

    def test_keyed_unicode_same_content_approves_last_raw(self):
        """NFD/NFC 规范化后是同一份内容：复用同一条请求并能批准；落盘用最后交来的原文。"""
        self.add('Max', line='运营')
        sch, P = self.t._mod('scheduler'), self.t._mod('perms')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.unicode', text='任务')
        self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
        nfd, nfc = 'printf é', 'printf é'
        self.assertNotEqual(nfd, nfc); self.assertEqual(unicodedata.normalize('NFC', nfd), nfc)
        c1 = dict(self.ctx)
        ok, msg = self.cmd('trigger', c1, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.unicode', text='任务', verify=nfd)
        self.assertTrue(ok, msg); pid = sch.by_ref(ref)['pending_update']['perm']
        c2 = dict(self.ctx)
        ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.unicode', text='任务', verify=nfc)
        self.assertTrue(ok, msg)
        cur = sch.by_ref(ref); self.assertEqual((cur['pending_update']['perm'], cur['pending_update']['spec']['verify']), (pid, nfc))
        with P._lock(self.me):   # 批准时按规范化指纹找候选：候选和请求原文即使一 NFC 一 NFD，也是一份内容
            d = P.load(self.me); x = next(y for y in d['reqs'] if y['id'] == pid)
            x['exec']['spec']['key_spec']['verify'] = nfd
            P.save(self.me, d)
        out = self.b.perm_decide(pid, 'once')
        self.assertIn('更新', out, out)
        self.assertEqual(sch.by_ref(ref)['verify'], nfc)
        self.assertEqual((P.get(self.me, pid) or {}).get('status'), 'allowed')

    def test_keyed_generation_upgrade_missing_fields_are_zero(self):
        """旧版本状态里没有代次字段：请求和触发器都按 0 读；批准后能执行，下一次内容变化从 1 继续。"""
        self.add('Max', line='运营')
        sch, P = self.t._mod('scheduler'), self.t._mod('perms')
        ctx = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.upgrade', text='旧任务')
        self.assertTrue(ok, msg); ref = ctx['_receipt']['ref']
        c2 = dict(self.ctx)
        ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.upgrade', text='新任务', verify='echo one')
        self.assertTrue(ok, msg); pid = sch.by_ref(ref)['pending_update']['perm']
        sc = sch.by_ref(ref)
        sp = Path(sch._p(sc['id']))
        data = json.loads(sp.read_text())
        data.pop('generation', None); (data.get('pending_update') or {}).pop('gen', None)
        sp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        with P._lock(self.me):
            d = P.load(self.me); x = next(y for y in d['reqs'] if y['id'] == pid); x.pop('gen', None); P.save(self.me, d)
        keyed_state = Path(self.e.inst) / 'state' / 'keyed.json'
        if keyed_state.exists(): keyed_state.unlink()
        out = self.b.perm_decide(pid, 'once')
        self.assertIn('更新', out, out)
        cur = sch.by_ref(ref)
        self.assertEqual((cur['verify'], cur.get('generation', 0)), ('echo one', 0))
        c3 = dict(self.ctx)
        ok, msg = self.cmd('trigger', c3, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.upgrade', text='再新任务', verify='echo two')
        self.assertTrue(ok, msg)
        cur = sch.by_ref(ref); self.assertEqual((cur.get('generation'), (cur.get('pending_update') or {}).get('gen')), (1, 1))


    def test_keyed_candidate_perm_critical_section_serializes_resubmits(self):
        """受控交错：第一个同键更新还停在权限签发里时，第二个同键更新进不了这个临界区；能进来就说明候选和请求被拆开了。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler'); P = self.me._mod('perms')
        ctx0 = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx0, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.serial', text='旧任务')
        self.assertTrue(ok, msg); ref = ctx0['_receipt']['ref']
        orig_ask, orig_mod = P.ask_keyed, self.me._mod
        entered = {'A': threading.Event(), 'B': threading.Event()}; release = {'A': threading.Event(), 'B': threading.Event()}
        def wrapped(tk, *args, **kw):
            ex = args[3] if len(args) > 3 else kw.get('exec_', {})
            ver = (((ex.get('spec') or {}).get('key_spec') or {}).get('verify') or '')
            tag = 'A' if ver == 'echo A' else 'B' if ver == 'echo B' else ''
            if tag:
                entered[tag].set(); self.assertTrue(release[tag].wait(10), 'test coordination timeout')
            return orig_ask(tk, *args, **kw)
        results = {}
        def submit(tag, text, verify):
            c = dict(self.ctx)
            results[tag] = self.cmd('trigger', c, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.serial', text=text, verify=verify)
        P.ask_keyed = wrapped
        self.me._mod = lambda name: P if name == 'perms' else orig_mod(name)
        ta = tb = None
        try:
            ta = threading.Thread(target=submit, args=('A', '候选A', 'echo A')); ta.start()
            self.assertTrue(entered['A'].wait(5), 'A did not reach permission creation')
            tb = threading.Thread(target=submit, args=('B', '候选B', 'echo B')); tb.start()
            self.assertFalse(entered['B'].wait(0.3), 'B entered while A still held the candidate/perm critical section')
            release['A'].set(); ta.join(5)
            self.assertTrue(entered['B'].wait(5), 'B did not enter after A finished')
            release['B'].set(); tb.join(5)
        finally:
            release['A'].set(); release['B'].set()
            if ta: ta.join(5)
            if tb: tb.join(5)
            self.me._mod = orig_mod; P.ask_keyed = orig_ask
        self.assertTrue(results['A'][0], results); self.assertTrue(results['B'][0], results)
        cur = sch.by_ref(ref); pu = cur.get('pending_update') or {}
        self.assertEqual(((pu.get('candidate') or {}).get('brief'), (pu.get('spec') or {}).get('verify')), ('候选B', 'echo B'))
        self.assertTrue(pu.get('perm') and pu.get('fp'), pu)

    def test_keyed_candidate_and_perm_commit_before_approval_can_interleave(self):
        """受控交错：权限单一签发就立刻批准，也必须等候选和请求在同一个临界区落盘完；不会出现“已允许但什么都没生效”。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler'); P = self.me._mod('perms')
        ctx0 = dict(self.ctx)
        ok, msg = self.cmd('trigger', ctx0, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.atomic', text='旧任务')
        self.assertTrue(ok, msg); ref = ctx0['_receipt']['ref']
        orig_ask, orig_mod = P.ask_keyed, self.me._mod
        ran_before_release, approve_result, approve_done = [], [], threading.Event()
        def wrapped(tk, *args, **kw):
            out = orig_ask(tk, *args, **kw)
            pid = out[1]
            def approve():
                approve_result.append(self.b.perm_decide(pid, 'once')); approve_done.set()
            th = threading.Thread(target=approve)
            th.start(); time.sleep(0.2)
            ran_before_release.append(approve_done.is_set())
            wrapped.approver = th
            return out
        P.ask_keyed = wrapped
        self.me._mod = lambda name: P if name == 'perms' else orig_mod(name)
        try:
            c2 = dict(self.ctx)
            ok, msg = self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.atomic', text='新任务', verify='echo ok')
            self.assertTrue(ok, msg)
        finally:
            self.me._mod = orig_mod; P.ask_keyed = orig_ask
        wrapped.approver.join(5)
        self.assertEqual(ran_before_release, [False], '批准在候选落盘前就完成了：候选和请求被拆回了两个临界区')
        self.assertTrue(approve_done.is_set())
        self.assertIn('更新', approve_result[0], approve_result)
        cur = sch.by_ref(ref)
        self.assertEqual((cur['brief'], cur['verify'], bool(cur.get('pending_update'))), ('新任务', 'echo ok', False))
        pid = approve_result and approve_result[0].split()[0]
        if pid: self.assertEqual((P.get(self.me, pid) or {}).get('status'), 'allowed')

    def test_keyed_candidate_fingerprint_mismatch_is_superseded_not_allowed(self):
        """候选内容和请求指纹对不上（旧数据或异常交错留下的状态）：批准回“已被新内容取代”，请求不标 allowed、内容不执行。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler'); P = self.t._mod('perms')
        ctx = dict(self.ctx)
        self.assertTrue(self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.mismatch', text='旧任务')[0])
        ref = ctx['_receipt']['ref']
        c2 = dict(self.ctx)
        self.assertTrue(self.cmd('trigger', c2, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.mismatch', text='新任务', verify='echo ok')[0])
        cur = sch.by_ref(ref); pid = cur['pending_update']['perm']
        pu = dict(cur['pending_update']); pu['fp'] = '0' * 64
        sch.patch(self.me, cur['id'], pending_update=pu)
        out = self.b.perm_decide(pid, 'once')
        self.assertIn('已被新内容取代', out)
        self.assertEqual((P.get(self.me, pid) or {}).get('status'), 'superseded')
        self.assertEqual(sch.by_ref(ref)['brief'], '旧任务')

    def test_keyed_sensitive_update_supersedes_old_pending(self):
        """同一键待批内容再变：旧权限单作废，旧编号不能再执行；新单批准后生效。"""
        self.add('Max', line='运营')
        sch = self.t._mod('scheduler'); P = self.t._mod('perms')
        ctx = dict(self.ctx)
        self.assertTrue(self.cmd('trigger', ctx, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.sup', text='旧任务')[0])
        ref = ctx['_receipt']['ref']
        for text, verify in (('候选一', 'echo one'), ('候选二', 'echo two')):
            c = dict(self.ctx)
            ok, msg = self.cmd('trigger', c, do='add', member='Max', when='每 30 分钟', session='新开', key='pack.sup', text=text, verify=verify)
            self.assertTrue(ok, msg)
        cur = sch.by_ref(ref); p2 = cur['pending_update']['perm']; p1 = 'p1'
        old = P.get(self.me, p1)
        self.assertEqual(old['status'], 'superseded')
        out = self.b.perm_decide(p1, 'once')
        self.assertIn('已被新内容取代', out)
        self.assertEqual(sch.by_ref(ref)['brief'], '旧任务')
        out = self.b.perm_decide(p2, 'once')
        cur = sch.by_ref(ref)
        self.assertEqual((cur['brief'], cur['verify']), ('候选二', 'echo two'))



class DocsTest(Base):
    def test_docs_topics_and_commands(self):
        out = self.M.docs(self.me)
        for x in ('成员', '线', '触发器', '权限', 'token', 'dispatch', 'member'): self.assertIn(x, out)
        self.assertIn('--line', self.M.docs(self.me, 'dispatch'))
        self.assertIn('一次只负责一条线', self.M.docs(self.me, '成员'))
        self.assertIn('没有', self.M.docs(self.me, '乱写'))
        r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'docs', '权限'], capture_output=True, text=True, env=self.e.clean_env())
        self.assertIn('主人批', r.stdout)

    def test_overview_is_short_and_first(self):
        ov = (ROOT / 'app' / 'docs-agent' / '总览.md').read_text(encoding='utf-8')
        self.assertLess(len(ov.encode('utf-8')), 4096)   # 每个会话都带：控制在一屏
        text = Path(self.t.rules_for()).read_text(encoding='utf-8')
        self.assertTrue(text.startswith('# 系统准则'))   # S9：准则在最前，总览紧跟其后
        self.assertIn(ov.strip(), text)
        self.assertLess(text.index('# 系统准则'), text.index(ov.rstrip()[:40]))
        self.assertLess(text.index(ov.rstrip()[:40]), text.index('## 消息格式'))

    def test_docs_mention_only_real_commands_and_flags(self):
        """说明里写到的 tasks.py 命令和参数，操作表里必须有：改了命令忘了改说明，这里就失败。"""
        ops = self.t.ops.OPS
        bad = []
        for f in (p for p in TB.repo_files('app/docs-agent') if p.parent in (ROOT / 'app' / 'docs-agent', ROOT / 'app' / 'docs-agent' / 'en') and p.suffix == '.md'):   # 中文原件和 en/ 里的英文版都查
            for m in re.finditer(r"tasks\.py ([a-z-]+)((?:\s+--[a-z-]+(?:\s+(?!--)[^\s\x60]+)?)*)", f.read_text(encoding='utf-8')):
                op = m.group(1)
                if op in ('docs', 'help', 'inbox', 'act', 'mr'): continue   # act、mr 由服务单独办（不在操作表里），参数是它们自己的
                if op not in ops: bad.append(f'{f.name}: {op}'); continue
                for flag in re.findall(r"--([a-z-]+)", m.group(2)):
                    if flag not in ops[op]['args'] and flag != 'text': bad.append(f'{f.name}: {op} --{flag}')
            for m in re.finditer(r"\x60(member|line|trigger|dispatch) --do ([a-z]+)", f.read_text(encoding='utf-8')):
                if m.group(2) not in ops[m.group(1)]['args']['do'].get('choices', ()): bad.append(f'{f.name}: {m.group(0)}')
        self.assertEqual(bad, [])

    def test_docs_send_target_and_kind_use_real_vocabulary(self):
        """说明里 tasks.py send 的 --to/--kind 只能写词表认得的字面量：写错英文或用了别的词，这里就失败。"""
        delivery = self.t._mod('delivery')
        placeholder = {'目标', '类别', '分类', '成员名', '短名', 'Max'}
        seen = {'to': [], 'kind': []}
        bad = []
        for f in (p for p in TB.repo_files('app/docs-agent') if p.suffix == '.md'):
            text = f.read_text(encoding='utf-8')
            for m in re.finditer(r"\b(?:tasks\.py\s+)?send\b((?:\s+--[a-z-]+(?:\s+(?!--)[^\s\x60]+)?)*)", text):
                for flag, val in re.findall(r"--(to|kind)\s+([^\s\x60]+)", m.group(1)):
                    val = val.rstrip('.,;:)）')
                    if not val or val.startswith(('<', '=')) or '#' in val or val in placeholder: continue
                    seen[flag].append(val)
                    canon = delivery._canon_target(val) if flag == 'to' else delivery._canon_cat(val)
                    if not canon: bad.append(f'{f.name}: --{flag} {val}')
        self.assertGreaterEqual(len(set(seen['to'])), 4, seen['to'])
        self.assertGreaterEqual(len(set(seen['kind'])), 2, seen['kind'])
        self.assertEqual(bad, [])

    def test_docs_agent_reply_and_chat_write_guard_6_12(self):
        """6.12.0 口径：中英智能体参考都写明 tasks.py reply 统一对人发话、模型最后回复与 handback 归内部审计、对话轮 FCB_CHAT=1 写仓护栏。"""
        for lead, ctrl in (('项目负责人参考.md', '主控.md'), ('en/项目负责人参考.md', 'en/主控.md')):
            for name in (lead, ctrl):
                text = (ROOT / 'app' / 'docs-agent' / name).read_text(encoding='utf-8')
                self.assertIn('tasks.py reply', text, name)
            text = (ROOT / 'app' / 'docs-agent' / lead).read_text(encoding='utf-8')
            for phrase in ('FCB_CHAT=1', '_tmp/', 'handback'):
                self.assertIn(phrase, text, lead)


class MigrateTest(Base):
    def test_running_schedules_become_members_once(self):
        sch = self.t._mod('scheduler')
        out = self.shared
        ok, msg = sch.create(self.me, {'仓库': self.repo, '时间表': '每 30 分钟', '名字': '日报', '任务书': '写日报', '范围-读': out},
                             {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p'}})
        self.assertTrue(ok, msg)
        sc = sch.all_()[-1]
        did = self.M.migrate(self.me)
        self.assertEqual(len(did), 1)
        m = next(x for x in self.M.live(self.me) if x.get('legacy_schedule') == sc['ref'])
        self.assertEqual((m['line'], m['session']), (f"定时-{sc['ref']}", '接着'))   # 接着原来那件事，会话照原来的规矩
        self.assertEqual(self.M.effective(self.me, m)['read'], [os.path.realpath(out)])   # 原来的范围照旧有效
        self.assertEqual(self.M.migrate(self.me), [])
        t = sch.fire(self.me, sch.by_ref(sc['ref']))
        self.assertEqual(t['thing'], f"定时-{sc['ref']}")
        self.assertNotIn('member', sch.by_ref(sc['ref']))   # 原来的定时记录不改：回滚到旧版本照样读

    def test_migrated_member_owns_its_old_schedule(self):
        """升级变来的成员：清单里看得到原来的定时任务；原来的运行没收不能退场；退场时原来的定时任务一起停。"""
        sch = self.t._mod('scheduler')
        ok, msg = sch.create(self.me, {'仓库': self.repo, '时间表': '每 30 分钟', '名字': '日报', '任务书': '写日报'},
                             {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p'}})
        self.assertTrue(ok, msg)
        sc = sch.all_()[-1]
        self.M.migrate(self.me)
        m = next(x for x in self.M.live(self.me) if x.get('legacy_schedule') == sc['ref'])
        lst = self.cmd('trigger', do='list')[1]
        shown = self.M.display(m)   # 升级时按定时任务建的成员：键还是定时编号（proj-S1），名字从名字表里取；清单、命令里写的都是名字
        self.assertNotEqual(shown, m['name'])
        self.assertIn(sc['ref'], lst); self.assertIn(shown, lst); self.assertNotIn(m['name'], lst); self.assertIn('沿用' + shown + '之前的经验', lst)
        run = sch.fire(self.me, sch.by_ref(sc['ref']))
        ok, msg = self.cmd('member', do='retire', name=shown)
        self.assertFalse(ok); self.assertIn(self.t.ref(run), msg)
        self.t.update(run['id'], status='cancelled')
        self.assertTrue(self.cmd('member', do='retire', name=shown)[0])
        self.assertEqual(sch.by_ref(sc['ref'])['status'], 'stopped')

    def test_only_unfinished_lead_plans_get_lines(self):
        a = self.e.task(plan='在做', lead=True, thing='在做', status='running')
        b = self.e.task(plan='做完', lead=True, thing='做完', status='done'); self.t.update(b['id'], status='done')
        (self.e.inst / 'state' / 'team3.json').write_text(json.dumps({'plans': {'proj': {'在做': {'lead': a['title']}, '做完': {'lead': b['title']}}}}))
        did = self.M.migrate(self.me)
        self.assertEqual([x for x in did if '版本线' in x], ['版本线 proj/在做'])


class MemberSandboxTest(Base):
    """带权限的成员，聊天派的活也在服务的沙箱里、用独立 clone 跑：只读得到项目、工作树和获批的路径；同一个成员上一次的会话记录读得到（接着用）。"""

    def setUp(self):
        super().setUp()
        h = self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(h)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (h / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (h / '.claude.json').write_text('{}')
        (Path(self.shared) / 'k').write_text('SHARED-OK')
        os.makedirs(self.e.work / 'other'); (self.e.work / 'other' / 'k').write_text('OTHER-LEAK')
        self.add('Max', line='L', read=self.shared, tools='Read Bash')
        self.M.approve(self.me, 'm1')

    def mk(self):
        x = self.e.task(member='Max', thing='L')
        self.t.make_worktree(x)
        return self.t.load(x['id'])

    def box(self, t, cmd):
        a = self.t.sandbox(t)
        self.assertTrue(a, self.t.box_why(t))
        return subprocess.run(a + ['sh', '-c', cmd], cwd=t['worktree'], capture_output=True, text=True, timeout=60, env=self.t.run_env(t))

    def test_member_task_boxed_with_clone(self):
        t = self.mk()
        self.assertTrue(t.get('clone'), '带范围的成员任务用独立 clone，沙箱里主仓库的 .git 只读')
        r = self.box(t, f"cat {self.shared}/k; cat {self.e.work}/other/k; cat {self.e.repo}/a.txt; echo hi > n.txt && git add n.txt && git -c user.name=t -c user.email=t@t commit -qm n && echo COMMIT-OK || echo COMMIT-RC=$? >&2")
        self.assertIn('SHARED-OK', r.stdout); self.assertNotIn('OTHER-LEAK', r.stdout)
        self.assertIn('COMMIT-OK', r.stdout, r.stderr)
        own = Path(self.t.transcript_dir(t['worktree'])); own.mkdir(parents=True, exist_ok=True)
        (own / 's1.jsonl').write_text('MAX-SESSION')
        self.t.update(t['id'], _force=True, status='done')
        nxt = self.mk()
        self.assertIn('MAX-SESSION', self.box(nxt, f'cat {own}/s1.jsonl').stdout, '同一个成员上一次的会话读得到')


class AuthorityTest(OC.Harness):
    """写操作的边界按真入口验：命令在一轮里经身份套接字交给服务，ctx 由服务按这一轮是谁的会话来定。"""

    def add(self, name, extra=()):
        return [(['member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', '测试成员', '--objective', '把活做好', *extra], '')]

    def test_owner_dm_controller_writes(self):
        self.turns([('建了', self.add('Max'))])
        self.say('建个成员')
        r = self.receipts()[-1]
        self.assertTrue(r['ok'], r); self.assertTrue(self.t.members.get(self.t._me(), 'Max'))

    def test_group_turns_cannot_write(self):
        for sender in (A.MATE, A.OWNER):   # 同事在群里、主人在群里：都不是主人私聊这条链
            self.turns([('好', self.add('Grp') + [(['trigger', '--do', 'add', '--member', 'Grp', '--when', '每 30 分钟'], 'x')])])
            self.say('建个成员', sender=sender, chat='oc_g', chat_type='group')
            rs = self.receipts()[-2:]
            self.assertFalse(any(r['ok'] for r in rs), rs); self.assertIn('主人私聊', rs[0]['error'])
        self.assertIsNone(self.t.members.get(self.t._me(), 'Grp'))
        for sender in (A.MATE, A.OWNER):   # 和自己发 /members 一个口径：只给主人，只在私聊
            self.turns([('看', [(['member', '--do', 'list'], '')])])
            self.say('有哪些成员', sender=sender, chat='oc_g', chat_type='group')
            self.assertFalse(self.receipts()[-1]['ok'])
        self.turns([('看', [(['member', '--do', 'list'], '')])])
        self.say('有哪些成员')
        self.assertTrue(self.receipts()[-1]['ok'])   # 主人私聊里照旧能看

    def test_unknown_caller_cannot_write(self):
        """5.0：认不出是哪一轮的进程（不是聊天一轮、也不是成员的任务）不能建成员；成员的任务能建下级见 test_member_team。"""
        r = self.run_cmd(['member', '--do', 'add', '--name', 'Self', '--repo', str(self.e.repo), '--read', '/etc'])
        rec = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertFalse(rec['ok']); self.assertIn('成员的任务里用', rec['error'])
        r = self.run_cmd(['trigger', '--do', 'add', '--member', 'Self', '--when', '每 30 分钟'], 'x')
        self.assertFalse(json.loads(r.stdout.strip().splitlines()[-1])['ok'])

    def test_every_now_op_gets_a_slot(self):
        """当场办的命令要在这一轮的 Bash 里数得到，不然服务一律退回“没办”（4.0 前 persona、watch 就是这样用不了）。"""
        for op in self.t.ops.NOW:
            self.assertEqual(len(self.b.DO_CMD.findall(f'cd x && python3 tasks.py {op} --do list')), 1, op)
        self.turns([('好', [(['persona', '--target', '项目 proj'], '说话简短')])])
        self.say('这个项目以后说话简短点')
        self.assertTrue(self.receipts()[-1]['ok'], self.receipts()[-1])

    def test_approve_only_owner(self):
        M, me = self.t.members, self.t._me()
        os.makedirs(self.e.work / 'shared')
        ok, msg = M.command(me, 'member', {'do': 'add', 'name': 'Max', 'repo': str(self.e.repo), 'read': str(self.e.work / 'shared'), 'intro': 'x', 'objective': 'y'},
                            {'by': '主控', 'project': '', 'write': True, 'notify': lambda t: None})
        self.assertTrue(ok, msg)
        out = self.b.task_command(self.e.ev('/approve m1', sender=A.MATE, chat='oc_g', chat_type='group'))
        self.assertFalse(M.effective(me, M.get(me, 'Max'))['read'], out)
        self.b.task_command(self.e.ev('/approve m1'))
        self.assertTrue(M.effective(me, M.get(me, 'Max'))['read'])


OC_HANDOFF = ('转了', [(['handoff', '--project', 'proj', '--title', '建成员'], '建成员')])


class ScopeGuardTest(Base):
    def test_enforce_read_for_vendor_agents(self):
        sp = self.e.base / 'scope.json'
        sp.write_text(json.dumps({'read': [self.shared], 'tools': ['Read'], 'repo': self.repo, 'enforce_read': True}))
        hook = self.e.inst / 'hooks' / 'scope_guard.py'
        def run(path):
            data = {'tool_name': 'Read', 'tool_input': {'file_path': path}, 'cwd': self.repo}
            return subprocess.run([sys.executable, str(hook)], input=json.dumps(data), capture_output=True, text=True,
                                  env=dict(self.e.clean_env(), FCB_SCOPE=str(sp))).returncode
        self.assertEqual(run(str(self.e.repo / 'a.txt')), 0)
        self.assertEqual(run(str(Path(self.shared) / 'x.md')), 0)
        self.assertEqual(run(str(self.e.work / 'other.md')), 2)
        self.assertEqual(run('../secret/x'), 2)

    def test_enforce_read_covers_search_tools_whatever_the_argument_is_called(self):
        """别家 Agent 的搜索工具参数名不一样：像路径的值都按读范围核，Glob 的模式也算；Grep 的搜索词以 / 开头不算路径。"""
        sp = self.e.base / 'scope.json'
        sp.write_text(json.dumps({'read': [], 'tools': ['Grep', 'Glob'], 'repo': self.repo, 'enforce_read': True}))
        hook = self.e.inst / 'hooks' / 'scope_guard.py'
        def run(tool, **ti):
            return subprocess.run([sys.executable, str(hook)], input=json.dumps({'tool_name': tool, 'tool_input': ti, 'cwd': self.repo}), capture_output=True, text=True,
                                  env=dict(self.e.clean_env(), FCB_SCOPE=str(sp))).returncode
        out = str(self.e.work / 'other')
        self.assertEqual(run('Grep', pattern='/api/v1', directory=self.repo), 0)
        self.assertEqual(run('Glob', pattern='**/*.py'), 0)
        self.assertEqual(run('Glob', pattern=self.repo + '/**/*.py'), 0)
        for bad in (dict(pattern='x', directory=out), dict(pattern='x', search_path='~/.ssh'), dict(pattern='x', path=out), dict(pattern='x', glob='../../*')):
            with self.subTest(bad): self.assertEqual(run('Grep', **bad), 2)
        for bad in (dict(pattern=out + '/**/*'), dict(pattern='../**/*.md'), dict(pattern='*', base_dir='/etc')):
            with self.subTest(bad): self.assertEqual(run('Glob', **bad), 2)


class HistoryTest(Base):
    """线上热修：成员换了智能体以后，新会话看不到它以前的对话。tasks.py history 让成员看自己名下的任务：列表（编号、标题、当时用的智能体、起止、结局），
    单件的主人原话、它交给主人的回复、交接记录、交回总结。服务从任务记录里取（不放开 private_guard）；只看得到自己名下的；有界、截断写明；--last 校验。"""

    def setUp(self):
        super().setUp()
        self.m = self.add('Bo')   # 不带线、不是主负责人：在岗成员都能看自己的
        self.key = self.m['name']
        self.other = self.add('Zed', template='调研', line='X运营', kind='常驻')
        self.t0 = 1796000000.0
        self.a = self.e.task(member=self.key, thing='旧活', title='旧活一', status='done')
        self.t2 = self.e.task(member=self.key, thing='新活', title='新活二', status='running')
        self.c = self.e.task(member=self.other['name'], thing='别人的', title='别人的活', status='done')
        self.d = self.e.task(title='没挂成员的活', status='done')
        self.agy, self.claude = (self.t.agents.AGENTS[n].label for n in ('agy', 'claude'))
        for i, x in enumerate((self.a, self.t2, self.c, self.d)):
            st = self.t0 + i * 3600
            self.t.update(x['id'], _force=True, created=st, started=st + 60, finished=st + 600 if x['status'] == 'done' else None)
        self.t.update(self.a['id'], _force=True, agent='agy', tried_agents=['agy'])
        self.t.update(self.t2['id'], _force=True, agent='', tried_agents=['agy', 'claude'], handover={'from': 'agy', 'to': 'claude', 'at': self.t0 + 100, 'why': '沙箱没搭成'})

    def test_list_shows_only_own_tasks_newest_first(self):
        r = self.t.history_wire(self.me, self.key, {})
        self.assertNotIn('err', r, r)
        rows = r['ok'].split('\n')
        self.assertEqual(len(rows), 3, r)
        self.assertIn('最近 2 件', rows[0]); self.assertIn(self.t.TASKS_CMD + ' history --task 短名#N', rows[0])
        self.assertIn(f'- {self.t.ref(self.t2)}｜新活二｜{self.claude}（这件先后用过：{self.agy}、{self.claude}）｜', rows[1]); self.assertIn('还没结束', rows[1])
        self.assertIn(self.t.LABEL['running'], rows[1])
        self.assertIn(f'- {self.t.ref(self.a)}｜旧活一｜{self.agy}｜', rows[2]); self.assertIn(' → ', rows[2]); self.assertIn(self.t.LABEL['done'], rows[2])
        for gone in ('别人的活', '没挂成员的活', self.t.ref(self.c), self.t.ref(self.d)): self.assertNotIn(gone, r['ok'])
        one = self.t.history_wire(self.me, self.key, {'last': '1'})['ok'].split('\n')
        self.assertEqual((len(one), '最近 1 件' in one[0], self.t.ref(self.a) in one[1]), (2, True, False))
        for bad in ('0', '51', 'abc', '-1', '2.5'):
            self.assertEqual(self.t.history_wire(self.me, self.key, {'last': bad}), {'err': '--last 要写 1 到 50 的整数'})
        self.add('Nia')
        self.assertEqual(self.t.history_wire(self.me, self.M.get(self.me, 'Nia')['name'], {}), {'ok': '你名下还没有任务。'})

    def test_detail_shows_owner_words_replies_handovers_and_summary(self):
        tid = self.a['id']
        self.t.inbox_add(tid, '小王', True, 'OWNER-WORDS-1'); self.t.inbox_add(tid, '主控', False, 'CONTROLLER-NOT-OWNER')
        self.t.inbox_add(tid, '小王（替主人转）', True, 'FORWARDED-NOT-PERSONAL'); self.t.inbox_add(tid, '小王', True, 'OWNER-LONG-' + '长' * 900)
        self.t.event(tid, 'progress', 'PROGRESS-1'); self.t.event(tid, 'done', 'REPLY-TURN-1', body='REPLY-TURN-1')
        self.t.event(tid, 'done', 'SUMMARY-LAST\n\n（服务补的话）', body='SUMMARY-LAST', note='\n\n（服务补的话）')
        self.t.update(tid, _force=True, handover={'from': 'agy', 'to': 'claude', 'at': self.t0 + 100, 'why': '沙箱没搭成'}, tried_agents=['agy', 'claude'], agent='')
        p = Path(self.t._sib_path(self.a, '.md')); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"## {self.t.ref(self.c)} 别人的活（12-01）\nNOTES-OTHER\n\n## {self.t.ref(self.a)} 旧活一（12-02）\nNOTES-OWN\n", encoding='utf-8')
        r = self.t.history_wire(self.me, self.key, {'task': self.t.ref(self.a)})
        self.assertNotIn('err', r, r)
        s = r['ok']
        self.assertTrue(s.startswith(f'{self.t.ref(self.a)} 旧活一｜{self.claude}（这件先后用过：{self.agy}、{self.claude}）｜'), s)
        for want in ('主人原话：', '- i1（', '，主人本人）：OWNER-WORDS-1', '它交给主人的回复', 'PROGRESS-1', 'REPLY-TURN-1', '交接记录：',
                     f'从 {self.agy} 换到 {self.claude}：沙箱没搭成', 'NOTES-OWN', '交回总结', 'SUMMARY-LAST\n\n（服务补的话）', '后面截掉 311 字'):
            self.assertIn(want, s)
        for gone in ('CONTROLLER-NOT-OWNER', 'NOTES-OTHER', '别人的活'): self.assertNotIn(gone, s)
        self.assertNotIn('，主人本人）：FORWARDED-NOT-PERSONAL', s)   # 替主人转的：是主人的话，但不标“主人本人”
        self.assertLess(len(s), 8000)

    def test_detail_refuses_other_members_tasks_and_ambiguous_refs(self):
        self.assertEqual(self.t.history_wire(self.me, self.key, {'task': self.t.ref(self.c)}),
                         {'err': f'{self.t.ref(self.c)} 不是你名下的任务：tasks.py history 只看得到自己名下的任务。'})
        self.assertEqual(self.t.history_wire(self.me, self.key, {'task': self.t.ref(self.d)})['err'][:4], f'{self.t.ref(self.d)}'[:4])
        self.assertIn('不是你名下的任务', self.t.history_wire(self.me, self.key, {'task': 'nope#7'})['err'])
        self.t.update(self.t2['id'], _force=True, status='done', finished=self.t0 + 5000)
        self.t.update(self.a['id'], _force=True, legacy=1); self.t.update(self.t2['id'], _force=True, legacy=1)
        r = self.t.history_wire(self.me, self.key, {'task': '#1'})
        self.assertEqual(r, {'err': f'有好几件对得上：{self.t.ref(self.t2)}、{self.t.ref(self.a)}。带上短名写成 短名#N。'})

    def test_member_task_command_path_and_help(self):
        """在岗成员在自己的任务里交 history：经 task_cmd 当场办，不用带团队；操作表、help、docs 里都有。"""
        run = self.e.task(member=self.key, thing='旧活', title='在跑的活', status='running')
        r = self.b.task_cmd({'task': run['id'], 'type': 'task'}, 'history', {})
        self.assertNotIn('err', r, r); self.assertIn('最近 3 件', r['ok'])
        self.assertEqual(self.b.task_cmd({'task': run['id'], 'type': 'task'}, 'history', {'task': self.t.ref(self.c)}),
                         {'err': f'{self.t.ref(self.c)} 不是你名下的任务：tasks.py history 只看得到自己名下的任务。'})
        self.assertIn('history', self.b.task_cmd.__globals__['TASK_CMDS']); self.assertIn('history', self.t.MEMBER_OPS)
        self.assertEqual(self.t.ops.OPS['history']['who'], ('task',))
        self.assertEqual(self.t.ops.usage('history'), 'python3 tasks.py history [--task "…"] [--last "…"]')
        self.assertIn('history', self.t.ops.help_text()); self.assertIn('自己名下的任务', self.t.members.docs(self.t._me(), 'history'))

    def test_need_root_is_never_counted_as_the_members_work(self):
        """rebase 到任务树以后：需求根只存需求、不进运行队列。记录上带了成员（哪怕是硬写上去的）也不列、--task 也不给，换智能体的交接也不拿它充数；
        根下成员自己干过的工作节点照列、照给。"""
        root = self.t.create_need_root(self.repo, '重写价格表', '把价格表重写一遍', {'message_id': 'om_t'})
        kid = self.t.create(title='做价格表', repo=self.repo, brief='b', status='approved', member=self.key, requester=root['requester'], origin=root['origin'],
                            tree={'parent': root['id']})
        self.assertTrue(self.t.is_need_root(self.t.load(root['id']))); self.assertFalse(self.t.is_need_root(kid))
        self.t.update(root['id'], _force=True, member=self.key)
        r = self.t.history_wire(self.me, self.key, {})
        self.assertNotIn('err', r, r)
        self.assertIn('最近 3 件', r['ok']); self.assertIn(self.t.ref(kid), r['ok'])
        for gone in (self.t.ref(root), '重写价格表'): self.assertNotIn(gone, r['ok'])
        self.assertEqual(self.t.history_wire(self.me, self.key, {'task': self.t.ref(root)}),
                         {'err': f'{self.t.ref(root)} 不是你名下的任务：tasks.py history 只看得到自己名下的任务。'})
        detail = self.t.history_wire(self.me, self.key, {'task': self.t.ref(kid)})
        self.assertNotIn('err', detail, detail); self.assertIn('做价格表', detail['ok'])
        self.assertTrue(self.M.agent_switch_note(self.me, self.M.get(self.me, self.key), 'agy'))
        note = '\n'.join(x['text'] for x in self.M.mail_unread(self.me, self.key))
        for want in (self.t.ref(kid), self.t.ref(self.a), self.t.ref(self.t2)): self.assertIn(want, note)
        self.assertNotIn(self.t.ref(root), note)


class AgentSwitchNoteTest(Base):
    """线上热修：成员换智能体以后，新会话看不到它以前的对话。换的时候服务给这个成员的留言箱写一条交接（几点起从哪家换成哪家、
    换之前的对话用 tasks.py history 查、最近几件任务的编号），下一次开工的提示带上，带过一次就清；没换不写。"""

    def test_switch_writes_handover_note_that_next_start_carries(self):
        m = self.add('Max', template='调研', line='X运营', kind='常驻')
        a = self.e.task(member=m['name'], thing='旧活', title='旧活一', status='done')
        self.t.update(a['id'], _force=True, agent='agy', tried_agents=['agy'])
        agy, claude = (self.t.agents.AGENTS[n].label for n in ('agy', 'claude'))
        unread = lambda: self.M.mail_unread(self.me, m['name'])
        self.assertEqual(unread(), [])
        ok, msg = self.cmd('member', do='set', name='Max', agent='claude')
        self.assertTrue(ok, msg); self.assertEqual(unread(), [])   # 本来就是 Claude：没换，不写
        ok, msg = self.cmd('member', do='set', name='Max', agent='agy')
        self.assertTrue(ok, msg)
        n = unread(); self.assertEqual(len(n), 1)
        self.assertIn(f'起从 {claude} 换成 {agy}；换之前的对话用 tasks.py history 查。你最近的任务：{self.t.ref(a)}', n[0]['text'])
        ok, msg = self.cmd('member', do='set', name='Max', model='x')   # 只改模型：不写
        self.assertFalse(ok); self.assertEqual(len(unread()), 1)
        ok, msg = self.M.set_model_owner(self.me, 'Max', 'claude', 'opus')   # 主人的 /model 换回 Claude：也写
        self.assertTrue(ok, msg)
        self.assertEqual(len(unread()), 2); self.assertIn(f'起从 {agy} 换成 {claude}；', unread()[1]['text'])
        self.assertIn(self.t.ref(a), unread()[1]['text'])
        run = self.e.task(member=m['name'], thing='旧活', title='新活', status='running')
        seen = []
        prompt = self.t.mail_prompt(run, seen)   # 开工提示里带上，带过的编号记下
        self.assertEqual(prompt.count('换之前的对话用 tasks.py history 查'), 2); self.assertEqual(prompt.count('[留言箱]'), 1)
        self.assertEqual(sorted(seen), sorted(x['n'] for x in unread()))
        self.t.mail_seen(run, seen); self.assertEqual(unread(), [])   # 这一轮出了结果：标已读，下次开工不再带
        self.assertEqual(self.t.mail_prompt(run, []), '')

    def test_member_with_no_tasks_gets_note_without_refs(self):
        m = self.add('Bo')
        ok, msg = self.cmd('member', do='set', name='Bo', agent='agy')
        self.assertTrue(ok, msg)
        self.assertTrue(unread := self.M.mail_unread(self.me, m['name']))
        self.assertTrue(unread[0]['text'].endswith('你最近的任务：（还没有）'), unread[0]['text'])

    def test_racing_switches_write_one_note(self):
        """审查打回：两个 member set --agent 同时到，都先读到旧智能体再先后落盘，同一次换写过两条交接。
        换之前是哪家以锁里读到的为准：只有真改掉的那一个写，另一个人家已经是这家了，不写。"""
        m = self.add('Max', template='调研', line='X运营', kind='常驻')
        orig, gate, hits = self.M.patch_agent, threading.Barrier(2), []
        def synced(tk, key, **fields):
            if fields.get('agent') == 'agy': gate.wait(10)   # 只同步时序：两个请求都读完了档案才落盘
            return orig(tk, key, **fields)
        self.M.patch_agent = synced
        try:
            out = []
            def worker():
                try: out.append(self.cmd('member', do='set', name='Max', agent='agy'))
                except Exception as x: out.append(('exception', type(x).__name__))
            ts = [threading.Thread(target=worker) for _ in range(2)]
            for x in ts: x.start()
            for x in ts: x.join(30)
        finally:
            self.M.patch_agent = orig
        self.assertEqual([x[0] for x in out], [True, True], out)
        self.assertEqual(self.M.get(self.me, 'Max').get('agent'), 'agy')
        unread = self.M.mail_unread(self.me, m['name'])
        self.assertEqual(len(unread), 1, [x['text'] for x in unread])
        self.assertIn('换成 ' + self.t.agents.AGENTS['agy'].label, unread[0]['text'])
        ok, msg = self.cmd('member', do='set', name='Max', agent='claude'); self.assertTrue(ok, msg)
        self.assertEqual(len(self.M.mail_unread(self.me, m['name'])), 2, '真再换一次：另写一条')


class NameSpaceRouteTest(Base):
    """叫名字直达（fixalias），中英文实例同一张表：消息开头是成员的名字或别名（整词、大小写不敏感），后面跟空白、逗号或冒号再跟正文的，
    路由给这个成员；只有名字、名字粘在正文的词上、名字在句子中间的都不是前缀（路由结果 None：照旧给主控）。"""

    def setUp(self):
        super().setUp()
        self.add('Max'); ok, msg = self.M.alias_add(self.me, 'Max', 'Ning', by=OWNER); self.assertTrue(ok, msg)

    def test_name_or_alias_then_separator_routes_to_member(self):
        for text in (('Ning please check the progress', 'Max please check the progress', 'max PLEASE CHECK', 'MAX, check it', 'Max: check it', 'Ning\tcheck it',
                      'Max\u3000check it', 'Ning，check it') if self.LANG == 'en' else
                     ('Ning 帮我看下', 'Max 帮我看下', 'max　帮我看下', 'MAX，帮我看下', 'Max: 帮我看下', 'Ning，帮我看下')):
            with self.subTest(text=text): self.assertEqual(self.b.route(self.e.ev(text)), ('member', 'Max'), text)

    def test_bare_name_glued_word_or_mid_sentence_name_is_not_a_prefix(self):
        for text in (('Ning', 'Max:', 'Maxwell is coming tomorrow', 'ask Ning about it', 'Ningcheck it', '“Max check it” is how to send it') if self.LANG == 'en' else
                     ('Ning', 'Max：', 'Maxwell 来不来', '让 Ning 去看看', 'Ning帮我看下', '“Max 帮我看看”这句话怎么发')):
            with self.subTest(text=text): self.assertIsNone(self.b.route(self.e.ev(text)), text)
        self.assertIsNone(self.b.route(self.e.ev('Ning check it', sender='ou_mate')), '同事说的不算主人点名')

    def test_controller_turn_carries_roster_with_alias(self):
        n = len(self.e.streams); self.b.dispatch(self.e.ev('who is around')); self.e.drain()
        head, name, alias = ('[Members]', 'Max', 'Ning') if self.LANG == 'en' else ('[成员]', 'Max', 'Ning')
        self.assertGreater(len(self.e.streams), n); p = self.e.streams[-1]['prompt']
        self.assertIn(head, p); self.assertIn(name, p); self.assertIn(alias, p)


class NameSpaceRouteEnTest(NameSpaceRouteTest):
    """英文实例：一样过。"""

    LANG = 'en'


class ControllerPromptLanguageTest(Base):
    """主控聊天的系统提示按实例语言拼：英文实例的准则、总览读 docs-agent 的 en/ 版，守则是英文模板渲染的，里面没有中文守则的节。"""

    LANG = 'en'

    def test_english_controller_prompt_has_no_chinese_rules_section(self):
        text = self.t.chat_text()
        for head in ('## 你是主控', '## 消息格式', '## 怎么回', '## 办事的命令', '## 分发', '## 安全底线'):
            self.assertNotIn(head, text, head)
        self.assertIn('## You are the coordinator', text); self.assertIn('## Safety baseline', text)


if __name__ == '__main__':
    unittest.main()



class AliasTest(Base):
    """成员别名（#134 收尾）：主人显式加、删；别名跟名字一样认（resolve、直达）；撞名当场说清；退场失效；按键存。"""

    def test_add_alias_resolves_to_same_member_and_remove_stops(self):
        self.add('Max')
        ok, msg = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, msg)
        key = self.M.resolve(self.me, 'Max')
        self.assertEqual(self.M.resolve(self.me, '小马'), key, '别名跟名字一样认到同一个成员')
        self.assertEqual(self.M.by_name(self.me, '小马')['name'], key)
        self.assertIn('小马', self.M.get(self.me, key).get('aliases') or [])
        ok, msg = self.M.alias_remove(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, msg)
        self.assertIsNone(self.M.resolve(self.me, '小马'), '删掉以后别名不再认')
        self.assertNotIn('小马', self.M.get(self.me, key).get('aliases') or [])

    def test_roster_shows_aliases_so_the_controller_knows_who_the_owner_means(self):
        """主控的花名册（tasks.py member --do list 的回执）带上成员别名：主人叫别名时主控知道是谁；没有别名的不多写。
        认“声称转交”的成员名单也认别名（主控说“已转给 小马”算点名了 Max）。"""
        self.add('Max'); self.add('Lin')
        ok, msg = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, msg)
        ok, text = self.cmd('member', do='list')
        self.assertTrue(ok, text)
        # 花名册的写法跟实例语言（i18n 的 members.aliases_inline）：中文实例 Max（别名 小马），英文实例 Max (aliases: 小马)
        shown, bare = ('Max (aliases: 小马)', 'Lin (aliases:') if self.LANG == 'en' else ('Max（别名 小马）', 'Lin（别名')
        self.assertRegex(text, re.escape(shown), text)
        self.assertNotIn(bare, text)
        names = self.b.member_names()
        self.assertTrue({'Max', 'Lin', '小马'} <= set(names), names)

    def test_alias_follows_rename_because_stored_by_key(self):
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.M.rename(self.me, 'Max', 'Lin', by='小王')
        self.assertTrue(ok, msg)
        key = self.M.resolve(self.me, 'Lin')
        self.assertEqual(self.M.resolve(self.me, '小马'), key, '改名不动键，别名跟着走')

    def test_alias_collides_with_active_member_name(self):
        self.add('Max'); self.add('Lin')
        ok, msg = self.M.alias_add(self.me, 'Max', 'Lin', by='小王')
        self.assertFalse(ok, '跟在岗成员名字撞要拦')
        self.assertIn('Lin', msg)

    def test_alias_collides_with_other_alias(self):
        self.add('Max'); self.add('Lin')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.M.alias_add(self.me, 'Lin', '小马', by='小王')
        self.assertFalse(ok, '跟别的成员的别名撞要拦')
        self.assertIn('Max', msg, '说清楚跟谁撞')

    def test_alias_collides_with_project_name_and_project_alias(self):
        ok, msg = self.M.alias_add(self.me, self.add('Max')['name'], 'proj', by='小王')
        self.assertFalse(ok, '跟项目名撞要拦')
        self.assertIn('proj', msg)
        # 项目别名也撞：projects.json 条目带 aliases
        import json as J
        pp = self.e.inst / 'state' / 'projects.json'
        d = J.loads(pp.read_text(encoding='utf-8'))
        d['proj']['aliases'] = ['shop']
        pp.write_text(J.dumps(d, ensure_ascii=False), encoding='utf-8')
        ok, msg = self.M.alias_add(self.me, 'Max', 'shop', by='小王')
        self.assertFalse(ok, '跟项目别名撞要拦')
        self.assertIn('shop', msg)

    def test_alias_must_pass_name_rules(self):
        self.add('Max')
        ok, msg = self.M.alias_add(self.me, 'Max', '坏 名', by='小王')
        self.assertFalse(ok, '带空白的别名过不了名字规则')

    def test_rename_blocked_when_new_name_is_another_members_alias(self):
        self.add('Max'); self.add('Lin')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.M.rename(self.me, 'Lin', '小马', by='小王')
        self.assertFalse(ok, '新名字跟别人的别名撞要拦')
        self.assertIn('Max', msg, '说清楚跟谁撞')

    def test_alias_add_blocked_when_alias_is_another_members_key(self):
        self.add('Max')
        ok, msg = self.M.alias_add(self.me, self.add('Lin')['name'], 'Max', by='小王')
        self.assertFalse(ok, '别名不能是在岗成员的名字或键')

    def test_retired_members_alias_stops_resolving(self):
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.cmd('member', do='retire', name='Max', why='不要了')
        self.assertTrue(ok, msg)
        self.assertIsNone(self.M.resolve(self.me, '小马'), '退场以后别名一起失效')

    def test_alias_on_retired_member_has_alias_specific_receipt(self):
        """给已退场成员加别名：回执说“别名”，不借改名的说法。"""
        self.add('Max')
        ok, msg = self.cmd('member', do='retire', name='Max', why='不要了')
        self.assertTrue(ok, msg)
        ok, msg = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertFalse(ok)
        if self.LANG == 'en':
            self.assertIn('alias', msg.lower()); self.assertNotIn('renamed', msg.lower())
        else:
            self.assertIn('别名', msg); self.assertNotIn('改名', msg)

    def test_alias_same_member_twice_and_unknown_member(self):
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertFalse(ok, '同一个别名加两遍要说不行')
        ok, msg = self.M.alias_add(self.me, '没人', '小没', by='小王')
        self.assertFalse(ok, '成员不存在要说清')

    def test_owner_slash_command_adds_and_removes_alias(self):
        """主人私聊的斜杠命令：/member alias 成员名 别名 加，/member unalias 成员名 别名 删；名单里看得到。"""
        self.add('Max')
        from bases import OWNER as OW
        def say(text):
            n = len(self.e.sent)
            self.b.dispatch(self.e.ev(text, sender=OW, chat='oc_p', chat_type='p2p'))
            self.e.drain()
            return '\n'.join(str(c) for a, _, c in self.e.sent[n:] if a == 'reply')
        out = say('/member alias Max 小马')
        self.assertIn('小马', out)
        key = self.M.resolve(self.me, 'Max')
        self.assertEqual(self.M.resolve(self.me, '小马'), key)
        out = say('/members')
        self.assertIn('小马', out, '名单里列出别名')
        out = say('/member unalias Max 小马')
        self.assertIsNone(self.M.resolve(self.me, '小马'))

    def test_alias_slash_command_in_group_has_alias_specific_receipt(self):
        """/member alias、/member unalias 在群里发：回执说别名自己的规矩（主人私聊），不借改名的说法。"""
        self.add('Max')
        from bases import OWNER as OW
        def say(text):
            n = len(self.e.sent)
            self.b.dispatch(self.e.ev(text, sender=OW, chat='oc_g', chat_type='group'))
            self.e.drain()
            return '\n'.join(str(c) for a, _, c in self.e.sent[n:] if a == 'reply')
        for cmd in ('/member alias Max 小马', '/member unalias Max 小马'):
            out = say(cmd)
            if self.LANG == 'en':
                self.assertIn('alias', out.lower()); self.assertNotIn('rename', out.lower())
            else:
                self.assertIn('alias', out.lower()); self.assertNotIn('改名', out)
            self.assertIn('私聊' if self.LANG != 'en' else 'direct message', out)

    def test_member_slash_usage_lists_all_member_subcommands(self):
        """单发 /member、子命令拼错：用法把 /member 的三个子命令都列出来，不只说 rename。"""
        self.add('Max')
        from bases import OWNER as OW
        def say(text):
            n = len(self.e.sent)
            self.b.dispatch(self.e.ev(text, sender=OW, chat='oc_p', chat_type='p2p'))
            self.e.drain()
            return '\n'.join(str(c) for a, _, c in self.e.sent[n:] if a == 'reply')
        for text in ('/member', '/member alais', '/member alias'):
            out = say(text)
            for cmd in ('/member rename', '/member alias', '/member unalias'):
                self.assertIn(cmd, out, f'{text} 的用法要列 {cmd}')

    def test_talk_enter_and_back_use_real_name_when_called_by_alias(self):
        """用别名进 /talk：进入和 /back 的回执都写成员真名，前后一致。"""
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        from bases import OWNER as OW
        def say(text):
            n = len(self.e.sent)
            self.b.dispatch(self.e.ev(text, sender=OW, chat='oc_p', chat_type='p2p'))
            self.e.drain()
            return '\n'.join(str(c) for a, _, c in self.e.sent[n:] if a == 'reply')
        enter = say('/talk 小马')
        back = say('/back')
        self.assertIn('Max', enter, '进入对话的回执要写真名')
        self.assertIn('Max', back, '退出对话的回执要写真名')

    def test_alias_works_in_direct_talk_and_member_args(self):
        """别名在真链路上认：直达前缀（名字开头的话）、/talk、tasks.py 写成员名的地方，跟名字一样落到这个成员。"""
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        key = self.M.resolve(self.me, 'Max')
        # 直达前缀的路由判定跟 /talk、命令行成员参数同走 members.resolve 这一个入口：逐项核
        self.assertEqual(self.M.resolve(self.me, '小马'), key)
        self.assertEqual((self.M.by_name(self.me, '小马') or {}).get('name'), key, 'tasks.py 写成员名的地方走 by_name')
        self.assertEqual(self.M.locate(self.me, '小马'), key, '照写的一句话里的成员走 locate')
        # member --do 命令写成员名的地方（show 作代表）别名照认
        ok, msg = self.cmd('member', do='show', name='小马')
        self.assertTrue(ok, msg)
        self.assertTrue(msg.startswith('Max'), msg[:60])

    def test_task_commands_accept_alias_with_task_identity(self):
        """ops 层按任务记录认人：member --do show 写别名查得到；dispatch --member 写别名派到这个成员。"""
        lead = self.M.lead_of(self.me, 'proj')
        ok, _ = self.M.alias_add(self.me, lead['name'], '小责', by='小王')
        self.assertTrue(ok, _)
        run = self.e.task(member=lead['name'], thing=self.M.thing_of(lead), owner=False, status='running')
        me = {'task': run['id'], 'type': 'task'}
        r = self.b.task_cmd(me, 'member', {'do': 'show', 'name': '小责'})
        self.assertTrue(r.get('ok'), r)
        self.assertTrue(str(r['ok']).startswith(self.M.display(lead)), str(r['ok'])[:80])
        r = self.b.task_cmd(me, 'dispatch', {'title': '别名派活', 'member': '小责', 'verify': 'true', 'text': '做一件小事'})
        self.assertTrue(r.get('ok'), r)
        made = [t for t in self.t.all_tasks() if t.get('title') == '别名派活']
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0].get('member'), lead['name'], '按别名 dispatch 要认到别名所属的成员')

    def test_add_member_blocked_when_name_is_another_members_alias(self):
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.cmd('member', do='add', name='小马', repo=self.repo, intro='x', objective='y')
        self.assertFalse(ok, '新建成员的名字跟别人的别名撞也要拦：不然别名就认岔了')
        self.assertIn('Max', msg, '说清楚跟谁撞')

    def test_member_detail_lists_aliases(self):
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', '小马', by='小王')
        self.assertTrue(ok, _)
        ok, msg = self.cmd('member', do='show', name='Max')
        self.assertTrue(ok, msg)
        self.assertIn('小马', msg, '成员详情里列出别名')


class AliasEnTest(AliasTest):
    """英文实例：别名机制一样过，回执是英文。"""
    LANG = 'en'

    def test_owner_slash_command_adds_and_removes_alias(self):
        super().test_owner_slash_command_adds_and_removes_alias()


class AliasRosterEnglishTest(Base):
    """花名册里别名的写法跟实例语言：英文实例写 Max (aliases: Pony)。"""
    LANG = 'en'

    def test_roster_alias_wording_follows_the_instance_language(self):
        self.add('Max')
        ok, _ = self.M.alias_add(self.me, 'Max', 'Pony', by='小王')
        self.assertTrue(ok, _)
        ok, text = self.cmd('member', do='list')
        self.assertTrue(ok, text)
        self.assertIn('Max (aliases: Pony)', text)
        self.assertNotIn('别名', text)


class EmptyNeedRootTest(Base):
    """en-real 真机问题：派活中途失败（fire 抛错，如档案渲染不出、范围装不下）不该留下 open 的空需求根——
    根下一件活都没建成，根开着就永远是一件没人干的空任务，负责人还以为这件事有人在跟。"""

    def test_fire_crash_does_not_leave_open_empty_need_root(self):
        self.add('Max')
        real_fire = self.M.fire
        def boom(*a, **kw):
            raise ValueError('装不下规则文件')
        self.M.fire = boom
        try:
            ev = {'message_id': 'm1', 'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'sender_id': 'u1',
                  'sender_name': '小王', 'owner': True, 'files': [], 'key': 'p2p:oc_p'}
            with self.assertRaises(ValueError):
                self.M.deliver(self.t, 'Max', '把报表做出来', ev)
        finally:
            self.M.fire = real_fire
        roots = [x for x in self.t.all_tasks() if self.t.is_need_root(x)]
        self.assertTrue(roots, '直达应该建过需求根')
        for r in roots:
            self.assertNotEqual('open', r.get('status'), 'fire 抛错、一件活都没建成，空需求根不该留在 open：' + str(r.get('id')))
