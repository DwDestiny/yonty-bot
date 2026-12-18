"""成员往下带团队（5.0 S4）：成员的任务里能建下级、开线、派活、下指令，端到端走真入口（任务进程经身份套接字交命令，服务按任务记录认人）。

Input:  test_ops_cmds.Harness（临时实例，假 Claude；项目 proj 有主负责人“负责人”；要 agy 可用时用 test_accept_flow.vendor_fakes 装假程序，不看本机装没装）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。范围、护栏、免批、闸门开关、触发器身份都在这里
"""
import shlex
import json, os, subprocess, sys, threading, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
import test_ops_cmds as OC  # noqa: E402

LEAD = '负责人'


class Base(OC.Harness):
    """一个在跑的成员任务（默认是主负责人的），命令从它的“进程”交：测试进程登记成这个任务的 runner，子进程沿父进程认到它。"""

    def setUp(self):
        super().setUp()
        self.e.open_gate(workflow='')   # Harness 的底座把闸门打开了（测项目经理那套）；这里测默认：项目没设 workflow 就没有闸门
        self.M = self.t.members
        self.me = self.t._me()
        self.cur = None
        self.run_as(LEAD)

    def run_as(self, name, **kw):
        if self.cur: self.b.ungrant(os.getpid())
        x = self.e.task(member=name, thing=kw.pop('thing', f'成员-{name}'), status='running', **kw)
        self.cur = x['id']
        self.b.grant(os.getpid(), {'task': x['id']})
        self.addCleanup(self.b.ungrant, os.getpid())
        return x

    def go(self, *args, text=''):
        """交一条命令，返回回执 dict。"""
        r = self.run_cmd(list(args), text)
        lines = r.stdout.strip().splitlines()
        self.assertTrue(lines, r.stderr)
        return json.loads(lines[-1])

    def sub(self, name='小乙', *extra, ok=True):
        rec = self.go('member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', '测试下级', '--objective', '把活做好', *extra)
        if ok: self.assertTrue(rec['ok'], rec)
        return rec

    def mem(self, name): return self.M.get(self.me, name)

    def dispatch(self, title='小活', *extra, text='任务书：把 README 改一句\n已核实：无', ok=True):
        rec = self.go('dispatch', '--title', title, '--repo', str(self.e.repo), '--verify', '无', *extra, text=text)
        if ok: self.assertTrue(rec['ok'], rec)
        return rec

    def made(self, title): return [t for t in self.t.all_tasks() if t['title'] == title][-1]


class BuildTeam(Base):
    def test_lead_builds_sub_opens_line_dispatches_and_instructs(self):
        """主负责人的任务：建下级（上级自动是自己）、给它开线、派活（主人发起的链免批）、下指令。"""
        self.sub('小乙', '--line', '文档')
        m = self.mem('小乙')
        self.assertEqual((m['parent'], m['line'], m['project']), (LEAD, '文档', 'proj'))
        rec = self.go('line', '--do', 'open', '--name', '周报', '--member', '小乙', '--kind', '版本')
        self.assertFalse(rec['ok'], rec); self.assertIn('只管一条线', rec['error'])   # 下级仍是一人一线
        self.dispatch('补文档', '--line', '文档')
        x = self.made('补文档')
        self.assertEqual((x['status'], x['member'], x['thing']), ('approved', '小乙', '文档'))
        self.assertFalse(x['requester'].get('owner')); self.assertEqual(x['requester']['member'], LEAD)
        self.assertEqual(x['dispatched_by']['member'], LEAD)
        self.assertEqual(self.me and self.t._mod('perms').load(self.me)['reqs'], [], '成员派的活不发同事请求')
        rec = self.go('instruct', '--task', self.t.ref(x), '--reason', '做错', text='标题改成英文')
        self.assertTrue(rec['ok'], rec)
        it = self.t.inbox_items(x['id'])[-1]
        self.assertEqual(it['who'], LEAD)
        self.assertIn('owner', it); self.assertFalse(it['owner']); self.assertTrue(it.get('upper'))
        self.assertFalse(self.t.personal(it), '成员写的话不是主人亲手发的')
        self.assertTrue(self.t.personal(dict(it, owner=True, upper=False)), '对照：同一条换成主人身份才算')
        rec = self.go('instruct', '--task', self.t.ref(x), text='继续')
        rec = self.go('instruct', '--task', self.t.ref(x), text='继续')   # 同样的话说两次：都转，不当成重送
        self.assertEqual(len(self.t.inbox_items(x['id'])), 3)
        self.assertIn('原因: 做错', self.t.format_one(it))

    def test_instruct_on_done_task_counts_a_redo(self):
        """叫回去重做做完的任务：和主控转的指令一样记返工次数；写了“原因: 需求变”这类不算没做好。"""
        self.sub('小乙', '--line', '文档')
        x = self.e.task(member='小乙', thing='文档', status='done')
        self.assertTrue(self.go('instruct', '--task', self.t.ref(x), text='结论不对，重做')['ok'])
        y = self.t.load(x['id']); self.assertEqual((y['status'], y.get('redone')), ('approved', 1))
        self.t.update(x['id'], status='done', _force=True)
        self.assertTrue(self.go('instruct', '--task', self.t.ref(x), '--reason', '需求变', text='换个方向')['ok'])
        self.assertEqual(self.t.load(x['id']).get('redone'), 1, '需求变了不算做得不好')

    def test_dispatch_without_line_makes_temp_member_under_caller(self):
        self.sub('小乙', '--line', '文档')
        self.run_as('小乙')
        self.dispatch('小乙的小活')   # 小乙有线：能派；不写线、成员，临时成员挂在它名下
        x = self.made('小乙的小活')
        tm = self.mem(x['member'])
        self.assertTrue(tm['temp']); self.assertEqual(tm['parent'], '小乙')

    def test_member_without_line_cannot_lead(self):
        self.sub('小乙')   # 没线
        self.run_as('小乙')
        for args in (('member', '--do', 'add', '--name', 'X', '--repo', str(self.e.repo), '--intro', 'a', '--objective', 'b'), ('line', '--do', 'open', '--name', 'L', '--member', '小乙'),
                     ('trigger', '--do', 'add', '--member', '小乙', '--when', '每 30 分钟')):
            rec = self.go(*args, text='x')
            self.assertFalse(rec['ok'], args); self.assertIn('不是项目', rec['error'])
        rec = self.dispatch('越权', ok=False)
        self.assertFalse(rec['ok']); self.assertFalse([t for t in self.t.all_tasks() if t['title'] == '越权'])
        self.assertTrue(self.go('member', '--do', 'list')['ok'])   # 看可以
        self.assertTrue(self.go('project', '--do', 'show', '--project', 'proj')['ok'])

    def test_plain_member_can_apply_to_widen_own_scope(self):
        """验收红测试（acc-permask）：没线、不能带团队的普通成员也该能按主人约定给自己申请加宽；收窄当场落，增量只进审批。"""
        self.sub('小乙', '--tools', 'Read')
        self.run_as('小乙')
        rec = self.go('member', '--do', 'set', '--name', '小乙', '--tools', 'Read Bash', '--why', '要跑测试')
        self.assertTrue(rec['ok'], rec)
        self.assertIn('已向主人申请', rec['msg'])
        self.assertNotIn('Bash', self.mem('小乙')['perms']['tools'])
        P = self.t._mod('perms')
        xs = [x for x in P.load(self.me)['reqs'] if (x.get('exec') or {}).get('type') == 'member']
        self.assertEqual(len(xs), 1, xs)
        self.assertEqual((xs[0]['exec']['spec']['want'] or {}).get('tools'), ['Bash'])

    def test_outbox_selfwiden_request_ignores_transport_rid(self):
        """验收红测试（acc-permask）：真实沙箱里 tasks.py 的发件箱请求一定带 rid；传输字段不能被当成成员要改的档案字段。"""
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': LEAD, 'tools': 'Read Grep'}, {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None})
        self.assertTrue(ok, msg)
        t = self.t.load(self.cur)
        got = self.t._outbox_do(t, {'op': 'member', 'do': 'set', 'name': LEAD, 'tools': 'Read Grep Bash', 'why': '要跑测试', 'rid': 'a' * 32})
        self.assertIn('已向主人申请', got)
        P = self.t._mod('perms')
        xs = [x for x in P.load(self.me)['reqs'] if (x.get('exec') or {}).get('type') == 'member']
        self.assertEqual(len(xs), 1, xs)
        self.assertEqual((xs[0]['exec']['spec']['want'] or {}).get('tools'), ['Bash'])

    def test_plain_task_without_member_is_refused(self):
        self.b.ungrant(os.getpid()); x = self.e.task(status='running', thing='杂事'); self.cur = x['id']
        self.b.grant(os.getpid(), {'task': x['id']})
        rec = self.go('member', '--do', 'add', '--name', 'Z', '--repo', str(self.e.repo), '--intro', 'a', '--objective', 'b')
        self.assertFalse(rec['ok']); self.assertIn('不属于在岗的成员', rec['error'])

    def test_project_set_never_from_a_task(self):
        rec = self.go('project', '--do', 'set', '--project', 'proj', '--member', LEAD)
        self.assertFalse(rec['ok']); self.assertIn('主人私聊', rec['error'])
        rec = self.go('project', '--do', 'set', '--project', 'proj', '--workflow', '内置')
        self.assertFalse(rec['ok']); self.assertFalse(self.M.pload(self.me).get('proj', {}).get('workflow'))


class InitiatorApproval(OC.Harness):
    """发起人随链走：群友经主控转交，负责人再派出的活先请主人批；主人自己发起的同一路径照旧免批。"""

    def setUp(self):
        super().setUp()
        self.e.open_gate(workflow='')   # 这条链测发起人批准，不测方案闸门

    @staticmethod
    def job(repo, title='群活'):
        return (f"[派活]\n仓库: {repo}\n标题: {title}\n角色: 开发\n验证: true\n资源: 0.1G\n任务书:\n做\n"
                "已核实: 看过代码\n边界: 空、失败照旧\n验收: true\n交回: 输出\n[/派活]\n")

    def chain(self, sender=A.MATE, words='帮我改一下登录页', title='群活'):
        """群里的 sender @ 主控，主控转交负责人；先清空群里的回话，再让负责人交 [派活]。返回 (原消息, 派出的任务)。"""
        self.layers(['[转交] proj 做'], [])
        ev = self.say(words, sender=sender, chat='oc_g', chat_type='group')
        self.e.sent.clear()
        self.e.lead_script[:] = [self.job(self.e.repo, title)]
        self.wake_lead(); self.e.lead_step(); self.e.tick()
        return ev, self.by(title)

    def group_replies(self, ev):
        return [c for a, mid, c in self.e.sent if a == 'reply' and mid == ev['message_id']]

    def fill_lead_slot(self, name='占座'):
        """负责人名下先有一个在岗下级：max_subs 收成 1 后，这个名额就是满的。"""
        self.t.T.setdefault('members', {})['max_subs'] = 1
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True}}
        ok, msg = self.t.members.command(self.t._me(), 'member', {'do': 'add', 'name': name, 'repo': str(self.e.repo), 'parent': LEAD,
                                                                  'intro': '占着负责人下级名额', 'objective': '测试排队'}, ctx)
        self.assertTrue(ok, msg)
        return name

    def temp_rows(self):
        return [(n, m) for n, m in self.t.members.rows(self.t._me()) if m.get('temp')]

    def root_rows(self):
        return [x for t in self.t.all_tasks() if self.t.is_need_root(t) for x in ((t.get('need') or {}).get('origin') or [])]

    def test_one_group_message_leading_to_two_jobs_gets_one_ack(self):
        """一条群消息引出两件待批的活（负责人一轮派两件），群里也只回一句“已请主人批准”（验收 acc-authz 抓到回了两句）。"""
        self.layers(['[转交] proj 做'], [])
        ev = self.say('帮我改登录页和注册页', sender=A.MATE, chat='oc_g', chat_type='group')
        self.e.sent.clear()
        self.e.lead_script[:] = [self.job(self.e.repo, '群活一') + self.job(self.e.repo, '群活二')]
        self.wake_lead(); self.e.lead_step(); self.e.tick()
        self.assertEqual(self.by('群活一')['status'], 'pending')
        self.assertEqual(self.by('群活二')['status'], 'pending')
        self.assertEqual(self.group_replies(ev), ['已请主人批准'])

    def test_group_mate_chain_waits_for_owner_and_group_gets_only_short_ack(self):
        ev, x = self.chain()
        self.assertEqual(x['status'], 'pending')
        ini = x.get('initiator') or {}
        self.assertEqual((ini.get('type'), ini.get('id'), ini.get('owner'), ini.get('chat_type'), ini.get('chat_id')),
                         ('human', A.MATE, False, 'group', 'oc_g'))
        self.assertTrue(any((r.get('initiator') or {}).get('id') == A.MATE and not (r.get('initiator') or {}).get('owner') for r in self.root_rows()),
                        '需求根的原话一条要记下服务认定的发起人')
        parent = self.t.load((x.get('dispatched_by') or {}).get('task') or 0) or {}
        self.assertEqual((parent.get('initiator') or {}).get('id'), A.MATE, '转交起来的负责人这一轮要带着发起人')
        self.assertTrue(any(i.get('initiator', {}).get('id') == A.MATE for i in self.t.inbox_items(parent['id'])),
                        '转交进负责人收件箱的那一条要记下发起人')
        self.assertEqual(self.group_replies(ev), ['已请主人批准'], '等批时群里只回一句，不带任务明细')
        self.assertTrue(x.get('perm'), '走现有的权限请求')
        req = next(r for r in self.t._mod('perms').load(self.t._me())['reqs'] if r['id'] == x['perm'])
        self.assertEqual(req['key'], '同事:feishu:' + A.MATE, '批准/常设授权按原始发起人认，不按写命令的成员')
        self.assertIn('同事甲', req['by'])

    def test_owner_allow_starts_it_and_group_gets_the_result(self):
        ev, x = self.chain()
        out = self.b.perm_command(self.e.ev('/allow ' + x['perm']), '/allow ' + x['perm'], True)
        self.assertIn('排上了', out)
        self.e.tick()
        self.assertEqual(self.t.load(x['id'])['status'], 'running')
        self.assertTrue(any('批了' in c and self.t.ref(x) in c for c in self.group_replies(ev)), self.group_replies(ev))

    def test_owner_deny_closes_it_and_group_gets_the_result(self):
        ev, x = self.chain()
        out = self.b.perm_command(self.e.ev('/deny ' + x['perm']), '/deny ' + x['perm'], True)
        self.assertIn('不做了', out)
        self.assertEqual(self.t.load(x['id'])['status'], 'rejected')
        self.assertTrue(any('没批' in c and self.t.ref(x) in c for c in self.group_replies(ev)), self.group_replies(ev))

    def test_pending_jobs_do_not_use_lead_subordinate_slots(self):
        """群友派的活还在等主人批时不建临时成员：负责人下级名额满了也不挡它进入待批。"""
        self.fill_lead_slot()
        ev, x = self.chain(title='等批不占名额')
        self.assertEqual(x['status'], 'pending')
        self.assertFalse(x.get('member'), '批准前不落临时成员')
        self.assertTrue(x.get('pending_member'), '先把要建的临时成员名字记在任务上')
        self.assertEqual(len(self.t.members.children(self.t._me(), LEAD)), 1, '待批的活不算负责人的在岗下级')
        self.assertEqual(self.temp_rows(), [])
        req = next(r for r in self.t._mod('perms').load(self.t._me())['reqs'] if r['id'] == x['perm'])
        ask = self.t._mod('perms').text_of(self.t._me(), req)
        self.assertIn('批准后建', ask)
        self.assertNotIn('档案不在了', ask)

    def test_late_approve_attaches_reserved_temp_member_without_orphan(self):
        """超时挂起后主人补批：任务应当直接带上预约的临时成员排上，不能回“任务已经结束、不再补建”又留下空闲临时成员。"""
        self.t.T['approval_hours'] = 0.001
        ev, x = self.chain(title='超时补批')
        P = self.t._mod('perms')
        me = self.t._me()
        with P._lock(me):
            d = P.load(me)
            for y in d['reqs']:
                if y['id'] == x['perm']:
                    y['ts'] = 0
            P.save(me, d)
        self.b.perm_tick()
        self.assertEqual(self.t.load(x['id'])['status'], 'expired')
        out = self.b.perm_command(self.e.ev('/allow ' + x['perm']), '/allow ' + x['perm'], True)
        y = self.t.load(x['id'])
        self.assertNotIn('任务已经结束', out, '补批还能办，不该说任务已经结束、不再补建')
        self.assertNotIn('等成员空位', out, '名额空着，补批后应直接排上，不该转去排队等成员空位')
        self.assertEqual(y['status'], 'approved')
        self.assertTrue(y.get('member'), '补批后临时成员要挂到任务上，不能任务 member 空着而成员表里多出一个空闲临时成员')
        active = [n for n, m in self.temp_rows() if m.get('status') == 'active']
        self.assertEqual(active, [y['member']], '临时成员应正好是任务上的那一个')

    def test_member_built_while_task_is_cancelled_is_retired(self):
        """补建成员的当口任务被取消：刚建出来的人没有活，当场退场。"""
        ev, x = self.chain(title='当口取消')
        real = self.t.members.materialize_temp
        def build_then_cancel(tk, spec, title=''):
            got = real(tk, spec, title)
            self.t.update(x['id'], status='cancelled')
            return got
        self.t.members.materialize_temp = build_then_cancel
        self.addCleanup(setattr, self.t.members, 'materialize_temp', real)
        _t, ok, why = self.t.materialize_pending_member(self.t.load(x['id']))
        self.assertFalse(ok); self.assertIn('已经结束', why)
        self.assertEqual([n for n, m in self.temp_rows() if m.get('status') == 'active'], [])

    def test_approval_waits_for_member_slot_and_materializes_when_free(self):
        """主人批准时名额仍满：活不丢，转成排队等成员空位；空位出来后补建临时成员再开工。"""
        blocker = self.fill_lead_slot()
        ev, x = self.chain(title='批准等额')
        out = self.b.perm_command(self.e.ev('/allow ' + x['perm']), '/allow ' + x['perm'], True)
        self.assertIn('等成员空位', out)
        y = self.t.load(x['id'])
        self.assertEqual((y['status'], y.get('member'), y.get('wait_why')), ('approved', None, 'member_slot'))
        self.assertTrue(any('等成员空位' in c for c in self.group_replies(ev)), self.group_replies(ev))
        TB.edit_member(self.t, blocker, status='retired', retired=1)
        self.e.tick()
        y = self.t.load(x['id'])
        self.assertTrue(y.get('member'), y)
        self.assertEqual(y.get('wait_why'), '')
        self.assertEqual(len([1 for n, m in self.temp_rows() if m.get('status') == 'active']), 1)
        self.assertEqual(self.t.members.get(self.t._me(), y['member'])['parent'], LEAD)
        z = self.t.member_caught_up(self.t.load(x['id']))
        self.assertTrue(z.get('profile'), '补建成员后开工前要能渲染成员档案')
        self.assertTrue(z.get('scope'), '补建成员后开工前要冻结成员范围')

    def test_real_full_dispatch_failure_reaches_initiator_owner_and_lead(self):
        """主人这条链免批、名额真满：当场没派出去要回到原会话，原因和下一步说清；主人私聊和负责人回执也看得到。"""
        self.fill_lead_slot()
        self.layers(['[转交] proj 做'], [])
        ev = self.say('我直接派：帮我改登录页', sender=A.OWNER, chat='oc_g', chat_type='group')
        self.e.sent.clear()
        self.e.lead_script[:] = [self.job(self.e.repo, '真满派不出')]
        self.wake_lead(); self.e.lead_step(); self.e.tick()
        self.assertFalse([t for t in self.new() if t['title'] == '真满派不出'])
        seen = '\n'.join(self.group_replies(ev) + [c for a, _, c in self.e.sent if a == 'reply'])
        self.assertIn('派活没成', seen)
        self.assertIn('下级', seen)
        self.assertIn('先让用不上的退场', seen)
        self.assertTrue(any('派活没成' in x for x in self.lead_prompts()), self.lead_prompts())
        owner_seen = '\n'.join(c for a, _, c in self.e.sent if a in ('reply', 'lark'))
        self.assertIn('派活没成', owner_seen)

    def test_legacy_pending_temp_member_approves_without_duplicate(self):
        """升级前已经在等批、临时成员已建好的老任务：批准还用原来这个成员，不重复建人；拒绝也不重建。"""
        lead = self.t.members.lead_of(self.t._me(), 'proj')
        tm1 = self.t.members.temp_member(self.t._me(), str(self.e.repo), 'proj', lead, {'title': '老待批一'})
        tm2 = self.t.members.temp_member(self.t._me(), str(self.e.repo), 'proj', lead, {'title': '老待批二'})
        old1 = self.e.task(title='老待批一', status='pending', member=tm1['name'], thing='成员-' + tm1['name'])
        old2 = self.e.task(title='老待批二', status='pending', member=tm2['name'], thing='成员-' + tm2['name'])
        before = {n for n, m in self.temp_rows()}
        st1, p1 = self.b.perm_task_ask(self.t.load(old1['id']), '同事甲（群里）', '老任务')
        st2, p2 = self.b.perm_task_ask(self.t.load(old2['id']), '同事甲（群里）', '老任务')
        self.assertEqual((st1, st2), ('pending', 'pending'))
        self.assertIn('排上了', self.b.perm_command(self.e.ev('/allow ' + p1), '/allow ' + p1, True))
        self.assertIn('不做了', self.b.perm_command(self.e.ev('/deny ' + p2), '/deny ' + p2, True))
        self.assertEqual({n for n, m in self.temp_rows()}, before, '批准/拒绝老待批任务都不重复建临时成员')
        self.assertEqual(self.t.load(old1['id'])['member'], tm1['name'])
        self.assertEqual(self.t.load(old1['id'])['status'], 'approved')
        self.assertEqual(self.t.load(old2['id'])['status'], 'rejected')
        self.assertEqual(self.t.members.get(self.t._me(), tm2['name'])['status'], 'retired', '没开工就被拒的临时成员不留着占名额')
        self.t.update(old1['id'], status='cancelled')
        self.assertEqual(self.t.members.get(self.t._me(), tm1['name'])['status'], 'retired', '没开工就被取消的临时成员不留着占名额')

    def test_private_mate_named_direct_dispatch_waits_for_owner(self):
        """6.0 复验：同事私聊里叫成员名字直达；负责人接着派出的活，发起人是这个同事，不是主人。"""
        self.say('负责人：帮我加一个导出 PDF', sender=A.MATE, chat='oc_mate', chat_type='p2p')
        m = self.t.members.lead_of(self.t._me(), 'proj')
        rounds = [x for x in self.t.all_tasks() if m and x.get('member') == m['name'] and x.get('chat')]
        self.assertTrue(rounds, '叫名字直达要先起负责人这一轮，不能掉回主控或 synthetic 主人轮')
        ini = self.t.task_initiator(rounds[-1])
        self.assertEqual((ini.get('type'), ini.get('id'), ini.get('owner')), ('human', A.MATE, False))
        ins = self.t.inbox_items(rounds[-1]['id'])
        self.assertEqual(ins[0]['text'], '帮我加一个导出 PDF')
        self.assertEqual((ins[0].get('initiator') or {}).get('id'), A.MATE)

        self.e.sent.clear()
        self.e.lead_script[:] = [self.job(self.e.repo, '导出 PDF')]
        self.e.wake_lead(); self.e.lead_step(); self.e.tick()
        x = self.by('导出 PDF')
        self.assertEqual(x['status'], 'pending', x)
        ini = self.t.task_initiator(x)
        self.assertEqual((ini.get('type'), ini.get('id'), ini.get('owner')), ('human', A.MATE, False))
        self.assertIn('已请主人批准', '\n'.join(c for a, _, c in self.e.sent if a == 'reply'))

    def test_owner_started_same_chain_is_exempt(self):
        ev, x = self.chain(sender=A.OWNER, words='我来派：帮我改一下登录页')
        self.assertEqual(self.t.load(x['id'])['status'], 'running')
        self.assertFalse(x.get('perm'), '主人自己发起的（群里也一样）不走权限请求')
        self.assertEqual((x.get('initiator') or {}).get('owner'), True)
        self.assertEqual(self.group_replies(ev), [], '不等批，群里没有“已请主人批准”')

    def test_mate_words_start_a_new_round_when_owner_round_is_running(self):
        """主人先开的负责人那一轮还在跑时，同事的直达话不进这一轮：另起一轮，发起人是同事。"""
        owner_round = self.e.task(member=LEAD, thing='成员-' + LEAD, status='running')
        ev = self.e.ev('群友接着说第二件事', sender=A.MATE, chat='oc_mate', chat_type='p2p')
        info = self.b.member_info(ev)
        st, new_round, msg = self.t.members.deliver(self.t, LEAD, ev['content'], info, idem='hand-new-round', handoff=True, goal_title='整理同事请求')
        self.assertEqual(st, 'fired', msg)
        self.assertIsNotNone(new_round, msg); self.assertNotEqual(new_round['id'], owner_round['id'])
        self.assertEqual((new_round.get('initiator') or {}).get('id'), A.MATE)
        self.assertFalse([x for x in self.t.inbox_items(owner_round['id']) if (x.get('initiator') or {}).get('id') == A.MATE])
        self.assertEqual((self.t.inbox_items(new_round['id'])[0].get('initiator') or {}).get('id'), A.MATE)

    def test_handoff_title_check_accounts_for_the_speakers_round(self):
        """主控转交前校验标题时按说话人能进哪一轮算：同事进不了主人那一轮，就是要新起一轮，标题照样必填。"""
        self.e.task(member=LEAD, thing='成员-' + LEAD, status='running')
        mate_ini = self.t.human_initiator(channel='feishu', id=A.MATE, name='同事甲', owner=False, chat_type='p2p', chat_id='oc_mate')
        owner_ini = self.t.human_initiator(channel='feishu', id=A.OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p')
        rec = {'op': 'handoff', 'to': LEAD}
        err = self.b.rec_check(dict(rec), '同事说要办一件事', mate_ini)
        self.assertIn('--title 一句话目标', err)
        self.assertEqual(self.b.rec_check(dict(rec), '主人说要办一件事', owner_ini), '', '主人能进自己的在跑轮：不新起根时才不必填标题')
        mate_round = self.e.task(member=LEAD, thing='成员-' + LEAD, status='running', owner=False, chat='oc_mate', initiator=mate_ini)
        self.assertEqual(self.b.rec_check(dict(rec), '同事又说一件事', mate_ini), '', '同事自己起过的那一轮在跑：接着它转也不必填标题')

    def test_owner_can_interject_without_taking_over_a_mate_round(self):
        """主人可以插话进同事起的那一轮，但那一轮的发起人不变：之后派出的活仍先请主人批。"""
        mate_ev = self.e.ev('同事先起一轮', sender=A.MATE, chat='oc_mate', chat_type='p2p')
        st, mate_round, msg = self.t.members.deliver(self.t, LEAD, mate_ev['content'], self.b.member_info(mate_ev), idem='mate-round')
        self.assertEqual(st, 'fired', msg)
        owner_ev = self.e.ev('主人插一句')
        st, hit, msg = self.t.members.deliver(self.t, LEAD, owner_ev['content'], self.b.member_info(owner_ev), idem='owner-interject')
        self.assertEqual(st, 'inbox', msg); self.assertEqual(hit['id'], mate_round['id'])
        self.assertEqual((self.t.load(mate_round['id']).get('initiator') or {}).get('id'), A.MATE)
        ini = self.t.task_initiator(self.t.load(mate_round['id']))
        self.assertEqual((ini.get('type'), ini.get('id'), ini.get('owner')), ('human', A.MATE, False))
        m = self.t.members.of_task(self.t._me(), mate_round)
        d = self.t.directive_of({'title': '插话后派出的活', 'repo': str(self.e.repo), 'text': '任务书：做', 'verify': '无'})
        out = self.b.dispatch_one(self.b.member_ev(m, self.t.load(mate_round['id'])), d)
        x = next((t for t in self.t.all_tasks() if t['title'] == '插话后派出的活'), None)
        self.assertIsNotNone(x, out)
        self.assertEqual(x['status'], 'pending', '主人插话不把同事起的那一轮洗成主人发起')
        self.assertEqual((x.get('initiator') or {}).get('id'), A.MATE)

    def test_legacy_mate_words_inside_owner_started_round_still_need_approval(self):
        """升级前已经混排的主人轮（同事的话已经在收件箱里）：之后派出的活仍按非主人影响从严报批。"""
        _ev0, first = self.chain(sender=A.OWNER, words='主人先说第一件事', title='主人先活')
        parent = self.t.load((first.get('dispatched_by') or {}).get('task') or 0)
        self.t.update(parent['id'], status='running', turn=1, _force=True)   # 夹具每办完一轮就标 done；这里把这一轮留在台上，演升级前留下的混排
        ev = self.e.ev('群友接着塞第二件事', sender=A.MATE, chat='oc_g', chat_type='group')
        ini = self.b.member_info(ev).get('initiator')
        self.t.inbox_add(parent['id'], '同事甲', False, ev['content'], idem='hand-mixed', initiator=ini)
        self.assertTrue(any((i.get('initiator') or {}).get('id') == A.MATE for i in self.t.inbox_items(parent['id'])), '混排的那条话要带发起人')
        m = self.t.members.of_task(self.t._me(), parent)
        d = self.t.directive_of({'title': '混排活', 'repo': str(self.e.repo), 'text': '任务书：做', 'verify': '无'})
        out = self.b.dispatch_one(self.b.member_ev(m, self.t.load(parent['id'])), d)
        x = next((t for t in self.t.all_tasks() if t['title'] == '混排活'), None)
        self.assertIsNotNone(x, out)
        self.assertEqual(x['status'], 'pending', '同一轮里有群友的话，不能还按主人发起免批')
        self.assertEqual((x.get('initiator') or {}).get('id'), A.MATE)

    def test_explicit_need_root_cannot_launder_a_group_mate_chain(self):
        """非主人链的负责人明写 --need 挂到主人建的需求根：发起人仍按转交链，不能借根免批。"""
        ev, x = self.chain()
        self.assertEqual(x['status'], 'pending')
        parent = self.t.load((x.get('dispatched_by') or {}).get('task') or 0)
        root = self.t.create_need_root(str(self.e.repo), '主人需求', '主人自己要做', initiator=self.t.human_initiator(channel='feishu', id=A.OWNER, name='小王', owner=True, chat_type='group', chat_id='oc_g'))
        m = self.t.members.of_task(self.t._me(), parent)
        d = self.t.directive_of({'title': '挂根活', 'repo': str(self.e.repo), 'text': '任务书：做', 'verify': '无', 'need': self.t.ref(root)})
        out = self.b.dispatch_one(self.b.member_ev(m, parent), d)
        y = next((t for t in self.t.all_tasks() if t['title'] == '挂根活'), None)
        self.assertIsNotNone(y, out)
        self.assertEqual(y['status'], 'pending', '不能借主人需求根把群友发起的链洗成免批')
        self.assertEqual((y.get('initiator') or {}).get('id'), A.MATE)

    def test_schedule_and_webhook_initiators_keep_existing_approval(self):
        """定时/外部事件叫醒的成员再派活：发起人是 schedule/webhook，不因这条规则改成等主人批。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        cases = [
            ('schedule', {'channel': 'feishu', 'id': 'schedule', 'name': '定时任务 proj#S1', 'owner': False}, {'schedule': 'proj#S1'}),
            ('webhook', {'channel': 'feishu', 'id': 'trigger', 'name': '触发器（负责人）', 'owner': False}, {}),
        ]
        for kind, requester, extra in cases:
            with self.subTest(kind=kind):
                title = kind + '拆出的活'
                parent = self.e.task(owner=False, member=LEAD, thing='成员-' + LEAD, status='running', requester=requester, **extra)
                d = self.t.directive_of({'title': title, 'repo': str(self.e.repo), 'text': '任务书：做', 'verify': '无'})
                out = self.b.dispatch_one(self.b.member_ev(m, parent), d)
                x = next((t for t in self.t.all_tasks() if t['title'] == title), None)
                self.assertIsNotNone(x, out)
                self.assertEqual(x['status'], 'approved')
                self.assertFalse(x.get('perm'))
                self.assertEqual((x.get('initiator') or {}).get('type'), kind)

    def test_agent_cannot_forge_initiator_in_dispatch_request(self):
        parent = self.e.task(member=LEAD, thing='成员-' + LEAD, status='running')
        rec = self.b.task_cmd({'task': parent['id'], 'type': 'task'}, 'dispatch',
                              {'title': '伪造', 'repo': str(self.e.repo), 'verify': '无', 'text': '任务书：做', 'initiator': {'type': 'human', 'owner': True}})
        self.assertFalse(rec.get('ok'))
        self.assertIn('不认识这些字段', rec.get('err') or rec.get('error') or '')


class Scope(Base):
    def test_only_own_subtree_can_be_changed(self):
        self.sub('甲', '--line', 'A'); self.sub('乙', '--line', 'B')
        self.run_as('甲')
        self.sub('甲下', '--line', 'A1')
        rec = self.go('member', '--do', 'set', '--name', '乙', '--model', 'opus')
        self.assertFalse(rec['ok']); self.assertIn('不是你的下级', rec['error'])   # 同级
        rec = self.go('member', '--do', 'set', '--name', LEAD, '--model', 'opus')
        self.assertFalse(rec['ok']); self.assertIn('不是你的下级', rec['error'])   # 上级，包括主负责人
        rec = self.go('member', '--do', 'set', '--name', '甲', '--model', 'opus')
        self.assertFalse(rec['ok'])   # 自己也不行：不能自己放大自己
        rec = self.go('member', '--do', 'retire', '--name', LEAD)
        self.assertFalse(rec['ok']); self.assertEqual(self.mem(LEAD)['status'], 'active')
        self.assertFalse(self.go('member', '--do', 'retire', '--name', '乙')['ok'])
        self.assertTrue(self.go('member', '--do', 'set', '--name', '甲下', '--title', '小组长')['ok'])
        self.assertTrue(self.go('member', '--do', 'retire', '--name', '甲下')['ok'])
        rec = self.go('line', '--do', 'close', '--name', 'B', '--repo', str(self.e.repo))
        self.assertFalse(rec['ok']); self.assertIn('不在你的团队里', rec['error'])

    def test_set_parent_must_stay_in_own_team(self):
        self.sub('甲', '--line', 'A'); self.sub('乙', '--line', 'B')
        self.run_as('甲'); self.sub('甲下')
        rec = self.go('member', '--do', 'set', '--name', '甲下', '--parent', '乙')
        self.assertFalse(rec['ok']); self.assertIn('不在你的团队里', rec['error'])
        self.assertEqual(self.mem('甲下')['parent'], '甲')

    def test_dispatch_and_instruct_only_inside_own_team(self):
        self.sub('甲', '--line', 'A'); self.sub('乙', '--line', 'B')
        self.run_as('甲')
        rec = self.dispatch('串门', '--line', 'B', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('不在你的团队里', rec['error'])
        rec = self.dispatch('串门2', '--member', '乙', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('不是你的下级', rec['error'])
        rec = self.dispatch('串门3', '--member', LEAD, ok=False)
        self.assertFalse(rec['ok'])
        other = self.e.task(member='乙', thing='B', status='running')
        rec = self.go('instruct', '--task', self.t.ref(other), text='听我的')
        self.assertFalse(rec['ok']); self.assertEqual(self.t.inbox_items(other['id']), [])

    def test_line_without_member_falls_to_lead_only_for_lead(self):
        self.go('line', '--do', 'open', '--name', '空线', '--kind', '常驻')   # 主负责人能开没人管的线
        self.sub('甲', '--line', 'A')
        self.run_as('甲')
        rec = self.go('line', '--do', 'open', '--name', '另一条')
        self.assertFalse(rec['ok']); self.assertIn('--member', rec['error'])
        rec = self.dispatch('空线的活', '--line', '空线', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('不在你的团队里', rec['error'])


class Limits(Base):
    def test_tools_never_exceed_the_callers(self):
        rec = self.go('member', '--do', 'set', '--name', LEAD, '--tools', 'Read Grep')   # 从任务里收窄自己：当场生效，不用主人批
        self.assertTrue(rec['ok'], rec); self.assertEqual(sorted(self.mem(LEAD)['perms']['tools']), ['Grep', 'Read'])
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': LEAD, 'tools': 'Read Grep'}, {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None})
        self.assertTrue(ok, msg)
        rec = self.sub('甲', '--tools', 'Read Bash', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('不能超过', rec['error'])
        self.assertIsNone(self.mem('甲'))
        self.sub('乙')   # 不写工具：带范围，只拿到负责人有的那部分
        self.assertEqual(sorted(self.mem('乙')['perms']['tools']), ['Grep', 'Read'])

    def test_outside_permissions_still_go_to_owner(self):
        shared = str(self.e.work / 'shared'); os.makedirs(shared)
        self.sub('甲', '--read', shared, '--why', '要读共享目录')
        P = self.t._mod('perms')
        self.assertTrue([x for x in P.load(self.me)['reqs'] if x['exec']['type'] == 'member'], '超出项目的权限发给主人')

    def test_depth_children_and_total_caps(self):
        self.t.T['members'] = {'max_depth': 3, 'max_subs': 2, 'max_total': 40}
        self.sub('甲', '--line', 'A'); self.sub('乙')
        rec = self.sub('丙', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('下级已经 2 个', rec['error'])
        self.run_as('甲'); self.sub('甲下', '--line', 'A1')
        self.run_as('甲下')   # 第 3 层
        rec = self.sub('甲下下', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('最多 3 层', rec['error'])
        self.t.T['members'] = {'max_total': len(self.M.live(self.me))}
        self.run_as(LEAD)
        rec = self.go('member', '--do', 'retire', '--name', '乙')
        self.assertTrue(rec['ok'], rec)
        self.t.T['members'] = {'max_total': len(self.M.live(self.me))}
        rec = self.sub('新来的', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('在岗的成员已经', rec['error'])

    def test_moving_a_member_counts_its_whole_subtree(self):
        """主负责人把带着下级的成员挪到深处：连同下级一起算层数，不能挤过上限。"""
        self.t.T['members'] = {'max_depth': 3, 'max_subs': 8, 'max_total': 40}
        self.sub('甲', '--line', 'A'); self.sub('乙', '--line', 'B'); self.sub('丙', '--line', 'C')
        self.run_as('乙'); self.sub('乙下')   # 乙下在第 3 层
        self.run_as('丙'); self.sub('丙下')
        self.run_as('甲'); self.sub('甲下')
        ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None}
        # 丙（带一个下级）挪到甲（第 2 层）名下：丙自己到第 3 层，它的下级到第 4 层，超过 3 层
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': '丙', 'parent': '甲'}, ctx)
        self.assertFalse(ok); self.assertIn('最多 3 层', msg); self.assertEqual(self.mem('丙')['parent'], LEAD)
        # 对照：没有下级的成员挪到第 2 层的甲名下，层数够
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': '乙下', 'parent': '甲'}, ctx)
        self.assertTrue(ok, msg); self.assertEqual(self.mem('乙下')['parent'], '甲')
        # 实例满员时挪动不新增人，不该被总数拦
        self.t.T['members'] = {'max_depth': 5, 'max_subs': 8, 'max_total': len(self.M.live(self.me))}
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': '乙下', 'parent': '丙'}, ctx)
        self.assertTrue(ok, msg); self.assertEqual(self.mem('乙下')['parent'], '丙')

    def test_temp_member_counts_toward_caps(self):
        self.t.T['members'] = {'max_subs': 1}
        self.dispatch('临时一')
        rec = self.dispatch('临时二', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('不建临时成员', rec['error'])


class SelfWiden(Base):
    """成员自己在任务里申请加宽权限：服务自动向主人发权限请求，等批不交回 BLOCKED。"""

    def setUp(self):
        super().setUp()
        self.e.meminfo(64, 60)
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': LEAD, 'tools': 'Read Grep'}, {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None})
        self.assertTrue(ok, msg)
        self.t.update(self.cur, status='done', _force=True)   # 先收窄再派这件：测的是开工时已经带范围的成员任务
        self.run_as(LEAD)
        bw = self.e.bin / 'bwrap'   # 带范围的 Claude 任务必须进 bwrap；测试机的假箱不隔离，只按产品参数里最后的 --remount-ro 找到真命令照跑
        bw.write_text('#!/usr/bin/env python3\nimport json, os, sys\na = sys.argv[1:]\ni = max((n for n, x in enumerate(a) if x == "--remount-ro"), default=-1)\ncmd = a[i + 2:] if i >= 0 else (a[a.index("--") + 1:] if "--" in a else [])\nos.makedirs(os.environ.get("FAKE_STATE", "/tmp"), exist_ok=True)\nopen(os.path.join(os.environ.get("FAKE_STATE", "/tmp"), "bwrap-cmd.jsonl"), "a").write(json.dumps(cmd) + "\\n")\nif not cmd: sys.exit(96)\nos.execvp(cmd[0], cmd)\n', encoding='utf-8')
        bw.chmod(0o755)

    def fake_widen_round(self):
        """假智能体这一轮两次写同一份加宽（查防重复），然后照旧交回 done。"""
        body = ('import subprocess, traceback\n'
                'os.makedirs(os.environ["FAKE_STATE"], exist_ok=True)\n'
                'prompt = sys.stdin.read()\n'
                'try:\n'
                '    out = []\n'
                '    for n in range(2):\n'
                '        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.environ["FCB_CONFIG"]), "tasks.py"), "member", "--do", "set", "--name", "负责人", "--tools", "Read Grep Bash", "--why", "要跑测试"], capture_output=True, text=True)\n'
                '        out.append(r.stdout + r.stderr)\n'
                '    open(os.path.join(os.environ["FAKE_STATE"], "member-widen.out"), "w", encoding="utf-8").write("\\n".join(out))\n'
                '    subprocess.run([sys.executable, os.path.join(os.path.dirname(os.environ["FCB_CONFIG"]), "tasks.py"), "handback", "--verdict", "done"], input="做完了", text=True, capture_output=True)\n'
                'except Exception:\n'
                '    open(os.path.join(os.environ["FAKE_STATE"], "member-widen.err"), "w", encoding="utf-8").write(traceback.format_exc())\n'
                'print(json.dumps({"type": "result", "result": "做完了", "is_error": False, "total_cost_usd": 0.1}), flush=True)\n')
        f = self.e.bin / 'claude'
        f.write_text('#!/usr/bin/env python3\nimport json, sys, os\n' + body, encoding='utf-8')
        f.chmod(0o755)

    def widen_pid(self):
        P = self.t._mod('perms')
        xs = [x for x in P.load(self.me)['reqs'] if (x.get('exec') or {}).get('type') == 'member']
        self.assertEqual(len(xs), 1, xs)
        return xs[0]

    def test_owner_approval_applies_only_requested_additions_and_resumes(self):
        self.fake_widen_round()
        self.t.run(self.cur)
        t = self.t.load(self.cur)
        self.assertEqual(t['status'], 'waiting', self.t.events(self.cur))
        self.assertTrue(t.get('hold'), '等批准期间要有可看的挂起原因')
        x = self.widen_pid()
        pid = x['id']
        card = x['title'] + '\n' + '\n'.join(x.get('lines') or [])
        self.assertIn(LEAD, card); self.assertIn(self.t.ref(t), card); self.assertIn('Bash', card); self.assertIn('要跑测试', card)
        out = (self.e.fake_state / 'member-widen.out').read_text(encoding='utf-8')
        self.assertIn('已向主人申请', out); self.assertIn(pid, out)
        self.assertNotIn('Bash', self.mem(LEAD)['perms']['tools'], '没批之前不能真加权限')
        sc = json.loads(__import__('pathlib').Path(t['scope']).read_text(encoding='utf-8'))
        self.assertNotIn('shell.exec', sc.get('caps') or [], '没批之前冻结范围不能放大')
        msg = self.b.perm_decide(pid, 'once')
        self.assertIn('批', msg)
        m = self.mem(LEAD)
        self.assertIn('Bash', m['perms']['tools']); self.assertIn('Read', m['perms']['tools']); self.assertIn('Grep', m['perms']['tools'])
        t = self.t.load(self.cur)
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        sc = json.loads(__import__('pathlib').Path(t['scope']).read_text(encoding='utf-8'))
        self.assertIn('Bash', sc.get('tools') or []); self.assertIn('shell.exec', sc.get('caps') or [])
        notes = [i['text'] for i in self.t.inbox_items(self.cur) if '主人已批' in i['text']]
        self.assertTrue(notes and 'Bash' in notes[-1], self.t.inbox_items(self.cur))
        self.e.tick()
        self.assertIn(self.cur, self.e.launched, '批准后下一轮要排出去接着跑')

    def test_owner_denial_returns_task_with_reason(self):
        self.fake_widen_round()
        self.t.run(self.cur)
        x = self.widen_pid()
        msg = self.b.perm_decide(x['id'], 'deny')
        self.assertIn('没批', msg)
        t = self.t.load(self.cur)
        self.assertEqual(t['status'], 'failed')
        ev = self.t.events(self.cur)[-1]
        self.assertEqual(ev['kind'], 'failed'); self.assertIn(x['id'], ev['text']); self.assertIn('拒绝', ev['text'])
        self.assertNotIn('Bash', self.mem(LEAD)['perms']['tools'])

    def test_timeout_returns_task_with_reason(self):
        self.fake_widen_round()
        self.t.run(self.cur)
        x = self.widen_pid()
        P = self.t._mod('perms')
        with P._lock(self.me):
            d = P.load(self.me)
            for y in d['reqs']:
                if y['id'] == x['id']: y['ts'] = 0
            P.save(self.me, d)
        self.b.perm_tick()
        t = self.t.load(self.cur)
        self.assertEqual(t['status'], 'failed')
        ev = self.t.events(self.cur)[-1]
        self.assertIn(x['id'], ev['text']); self.assertIn('超时', ev['text'])
        self.assertNotIn('Bash', self.mem(LEAD)['perms']['tools'])

    def outside(self):
        """项目外、跟凭据和实例目录都不沾的一个文件。"""
        p = self.e.home / 'outside-lib' / 'notes.md'
        p.parent.mkdir(parents=True, exist_ok=True); p.write_text('x\n', encoding='utf-8')
        return p

    def fake_blocked_round(self, outside, guard=True):
        """假智能体这一轮不自己申请：先让真护栏拦一次读项目外的路径（跟沙箱里一样带 FCB_TASK_ID、FCB_SCOPE），然后照旧按卡住交回。
        guard=False：正文照样说读不到，但没真被护栏拒过。"""
        body = ('import subprocess, traceback\n'
                'os.makedirs(os.environ["FAKE_STATE"], exist_ok=True)\n'
                'sys.stdin.read()\n'
                'try:\n'
                '    root = os.path.dirname(os.environ["FCB_CONFIG"])\n'
                '    if ' + repr(bool(guard)) + ':\n'
                '        r = subprocess.run([sys.executable, os.path.join(root, "hooks", "scope_guard.py")], input=json.dumps({"tool_name": "Read", "tool_input": {"file_path": ' + repr(str(outside)) + '}, "cwd": os.getcwd()}), capture_output=True, text=True)\n'
                '        open(os.path.join(os.environ["FAKE_STATE"], "guard.out"), "w", encoding="utf-8").write(str(r.returncode) + "\\n" + r.stderr)\n'
                '    subprocess.run([sys.executable, os.path.join(root, "tasks.py"), "handback", "--verdict", "blocked"], input="读不到 " + ' + repr(str(outside)) + ', text=True, capture_output=True)\n'
                'except Exception:\n'
                '    open(os.path.join(os.environ["FAKE_STATE"], "member-widen.err"), "w", encoding="utf-8").write(traceback.format_exc())\n'
                'print(json.dumps({"type": "result", "result": "读不到那个文件", "is_error": False, "total_cost_usd": 0.1}), flush=True)\n')
        f = self.e.bin / 'claude'
        f.write_text('#!/usr/bin/env python3\nimport json, sys, os\n' + body, encoding='utf-8')
        f.chmod(0o755)

    def member_reqs(self):
        P = self.t._mod('perms')
        return [x for x in P.load(self.me)['reqs'] if (x.get('exec') or {}).get('type') == 'member']

    def test_blocked_after_guard_denial_gets_auto_request_and_waits(self):
        """兜底：成员没自己申请就按卡住交回，而这一轮护栏记下它读项目外路径被读边界拦过——服务照记录替它发申请，任务挂起等批；
        拒了带原因交回；同一件任务只自动替它申请一次。"""
        out = self.outside()
        self.fake_blocked_round(out)
        self.t.run(self.cur)
        t = self.t.load(self.cur)
        self.assertEqual(t['status'], 'waiting', self.t.events(self.cur))
        self.assertTrue(t.get('hold') and t.get('perm_auto'))
        guard = (self.e.fake_state / 'guard.out').read_text(encoding='utf-8')
        self.assertTrue(guard.startswith('2\n'), guard)
        self.assertIn('member --do set --name', guard); self.assertIn('--read ' + shlex.quote(str(out)) + ' --why', guard)   # 护栏拒绝的话里直接给出申请命令
        x = self.widen_pid()
        card = x['title'] + '\n' + '\n'.join(x.get('lines') or [])
        self.assertIn('outside-lib/notes.md', card); self.assertIn(str(self.t.ref(t)), card); self.assertIn('服务', card)
        self.assertNotIn(str(out), self.mem(LEAD)['perms']['read'], '没批之前不能真加权限')
        self.b.perm_decide(x['id'], 'deny')
        self.assertEqual(self.t.load(self.cur)['status'], 'failed')
        self.assertIn(x['id'], self.t.events(self.cur)[-1]['text'])
        self.t.update(self.cur, status='running', _force=True)
        self.t.run(self.cur)   # 又被拦、又没申请、又交回卡住：不再自动替它申请
        self.assertEqual(self.t.load(self.cur)['status'], 'failed', self.t.events(self.cur))
        self.assertEqual(len(self.member_reqs()), 1)

    def test_blocked_without_guard_denial_is_not_auto_requested(self):
        """只按结构化记录判：正文里写读不到项目外路径、但护栏没拒过的卡住，照旧交回，服务不替它申请。"""
        self.fake_blocked_round(self.outside(), guard=False)
        self.t.run(self.cur)
        self.assertEqual(self.t.load(self.cur)['status'], 'failed')
        self.assertEqual(self.member_reqs(), [])

    def test_auto_request_leaves_out_paths_that_cannot_be_applied_for(self):
        """服务这一层再核一遍：实例目录这类申请不了的路径不进替它发的申请，能申请的照常申请。"""
        out = self.outside()
        for p in (self.e.inst / 'config.json', out):
            self.t._outbox_do(self.t.load(self.cur), {'op': 'guard_denied', 'path': str(p)})
        self.assertTrue(self.M.perm_auto_widen(self.me, self.cur, {'verdict': 'blocked'}))
        card = self.widen_pid()
        text = card['title'] + '\n' + '\n'.join(card.get('lines') or [])
        self.assertIn('outside-lib/notes.md', text); self.assertNotIn('config.json', text)
        self.assertEqual(self.t.load(self.cur)['status'], 'waiting')

    def test_non_owner_task_request_goes_only_to_owner_and_keeps_initiator_boundary(self):
        """非主人发起的活（同事在群里派的）：加宽申请照样只发给主人；批了只加申请项、这件活接着排队，发起人边界不变。"""
        self.b.ungrant(os.getpid())
        x = self.e.task(owner=False, chat='oc_g', chat_type='group', member=LEAD, thing='同事派的活')
        self.cur = x['id']; self.b.grant(os.getpid(), {'task': x['id']})
        keep = {k: x.get(k) for k in ('requester', 'origin', 'initiator')}
        self.assertFalse(keep['requester']['owner']); self.assertEqual(keep['origin']['chat_id'], 'oc_g')
        self.e.sent.clear()
        self.fake_widen_round()
        self.t.run(self.cur)
        x = self.widen_pid()
        self.assertEqual(x['to'], {'task': self.cur})
        self.b.perm_tick()
        dump = lambda s: json.dumps(s, ensure_ascii=False, default=str)
        cards = [dump(s) for s in self.e.sent if '申请给自己的权限加宽' in dump(s)]
        self.assertTrue(cards, [dump(s)[:200] for s in self.e.sent])
        for c in cards:   # 只进主人私聊：不进发起的那个群，也不发给同事
            self.assertIn(A.OWNER, c); self.assertNotIn('oc_g', c); self.assertNotIn(A.MATE, c)
        self.assertIn('批', self.b.perm_decide(x['id'], 'once'))
        t = self.t.load(self.cur)
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn('Bash', self.mem(LEAD)['perms']['tools'])
        self.assertEqual({k: t.get(k) for k in keep}, keep, '批了不改变这件活的发起人边界')
        self.assertFalse(self.t.personal(dict(t['requester'], owner=False)), '发起人边界没变：结果照旧不算主人亲手发的')


class OutboxSelfWiden(Base):
    """真 bwrap 发件箱里的成员自助加宽：tasks.py 在箱内写 outbox，服务在箱外处理后写 ack；不直接调 members.command。"""

    def setUp(self):
        super().setUp()
        self.t.T['outbox_wait_s'] = 5
        (self.e.home / '.claude' / 'projects').mkdir(parents=True, exist_ok=True)
        (self.e.home / '.claude.json').write_text('{}', encoding='utf-8')

    def plain(self, name='小乙', **kw):
        self.sub(name, '--tools', 'Read')
        self.run_as(name, **kw)
        return self.t.load(self.cur)

    def box_ready(self):
        t = self.t.load(self.cur)
        if not os.path.isdir(t.get('worktree') or ''):
            self.t.update(t['id'], base=self.t.make_worktree(t))
            t = self.t.load(self.cur)
        return t

    def box_go(self, *args):
        """在真 bwrap 里跑一条 tasks.py 命令，同时由服务线程 drain 本任务 outbox；返回 (回执, 子进程)。"""
        t = self.box_ready()
        box = self.t.sandbox(t)
        self.assertTrue(box, self.t.box_why(t))
        stop, errors = threading.Event(), []

        def drain():
            while not stop.wait(0.05):
                try: self.t.outbox_drain(t['id'])
                except Exception as e: errors.append(e); return

        th = threading.Thread(target=drain, daemon=True)
        th.start()
        try:
            p = subprocess.run(box + [sys.executable, str(self.e.inst / 'tasks.py'), *args], cwd=t['worktree'], input='',
                               capture_output=True, text=True, timeout=30, env=self.t.run_env(t))
        finally:
            stop.set(); th.join()
        self.assertFalse(errors, errors)
        lines = p.stdout.strip().splitlines()
        self.assertTrue(lines, p.stderr)
        return json.loads(lines[-1]), p

    def member_reqs(self):
        P = self.t._mod('perms')
        return [x for x in P.load(self.me)['reqs'] if (x.get('exec') or {}).get('type') == 'member']

    def one_req(self):
        xs = self.member_reqs()
        self.assertEqual(len(xs), 1, xs)
        return xs[0]

    def apply_read_bash(self, name='小乙'):
        return self.box_go('member', '--do', 'set', '--name', name, '--tools', 'Read Bash', '--why', '要跑测试')

    def close_wait(self):
        self.assertTrue(self.M.perm_wait_close(self.me, self.cur))
        return self.t.load(self.cur)

    def scope_tools(self):
        return (json.loads(Path(self.t.load(self.cur)['scope']).read_text(encoding='utf-8')).get('tools') or [])

    def jsonl(self, name):
        return [json.loads(s) for s in Path(self.t.tdir(self.cur), name).read_text(encoding='utf-8').splitlines() if s]

    def test_real_outbox_apply_approve_resumes(self):
        """申请→批准→续跑真走一遍：箱内请求带 rid，ack 回执办成；收尾挂起，批准后只加申请项并重新排队。"""
        self.plain()
        rec, p = self.apply_read_bash()
        self.assertTrue(rec['ok'], (rec, p.stderr))
        x = self.one_req()
        self.assertIn(x['id'], rec['msg'])
        rows, acks = self.jsonl('outbox.jsonl'), self.jsonl('outbox.ack.jsonl')
        self.assertTrue(rows and rows[-1].get('rid'), rows)
        self.assertEqual((acks[-1].get('rid'), acks[-1].get('ok')), (rows[-1]['rid'], True), acks)
        self.assertNotIn('Bash', self.mem('小乙')['perms']['tools'])
        t = self.close_wait()
        self.assertEqual(t['status'], 'waiting'); self.assertTrue(t.get('hold'))
        msg = self.b.perm_decide(x['id'], 'once')
        self.assertIn('批', msg)
        self.assertIn('Bash', self.mem('小乙')['perms']['tools'])
        t = self.t.load(self.cur)
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn('Bash', self.scope_tools())
        self.e.tick()
        self.assertIn(self.cur, self.e.launched, '批准后下一轮要排出去接着跑')

    def test_real_outbox_repeat_application_keeps_one_card(self):
        """同一件任务重复申请同一份加宽：两次命令都回同一个待批号，只有一张权限卡。"""
        self.plain()
        first, _ = self.apply_read_bash()
        second, _ = self.apply_read_bash()
        self.assertTrue(first['ok'], first); self.assertTrue(second['ok'], second)
        x = self.one_req()
        self.assertIn(x['id'], first['msg']); self.assertIn(x['id'], second['msg'])
        rows = (self.t.load(self.cur).get('perm_wait') or [])
        self.assertEqual(len(rows), 1, rows)

    def test_real_outbox_reject_closes_with_reason(self):
        """挂起后主人拒绝：任务带权限号和拒绝原因交回，申请项不落进成员范围。"""
        self.plain()
        rec, _ = self.apply_read_bash()
        self.assertTrue(rec['ok'], rec)
        x = self.one_req()
        self.close_wait()
        msg = self.b.perm_decide(x['id'], 'deny')
        self.assertIn('没批', msg)
        t = self.t.load(self.cur)
        self.assertEqual(t['status'], 'failed')
        ev = self.t.events(self.cur)[-1]
        self.assertEqual(ev['kind'], 'failed'); self.assertIn(x['id'], ev['text']); self.assertIn('拒绝', ev['text'])
        self.assertNotIn('Bash', self.mem('小乙')['perms']['tools'])

    def test_real_outbox_approval_while_running_settles_at_round_end(self):
        """任务还在跑时主人就批了：不硬停这一轮；收尾时按已批结算、放大本任务冻结范围并重新排队。"""
        self.plain()
        rec, _ = self.apply_read_bash()
        self.assertTrue(rec['ok'], rec)
        x = self.one_req()
        self.assertIn('批', self.b.perm_decide(x['id'], 'once'))
        self.assertEqual(self.t.load(self.cur)['status'], 'running', '还在跑的这一轮不被批准硬停')
        self.assertIn('Bash', self.mem('小乙')['perms']['tools'])
        self.assertNotIn('Bash', self.scope_tools(), '冻结范围到收尾结算时才放大')
        t = self.close_wait()
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn('Bash', self.scope_tools())

    def test_real_outbox_denial_while_running_settles_at_round_end(self):
        """任务还在跑时主人就拒了：不硬停这一轮；收尾时按拒绝带原因交回。"""
        self.plain()
        rec, _ = self.apply_read_bash()
        self.assertTrue(rec['ok'], rec)
        x = self.one_req()
        self.assertIn('没批', self.b.perm_decide(x['id'], 'deny'))
        self.assertEqual(self.t.load(self.cur)['status'], 'running', '还在跑的这一轮不被拒绝硬停')
        t = self.close_wait()
        self.assertEqual(t['status'], 'failed')
        self.assertIn(x['id'], self.t.events(self.cur)[-1]['text'])

    def test_real_outbox_non_owner_task_goes_only_to_owner_and_keeps_initiator_boundary(self):
        """非主人发起的活经真发件箱申请：卡片只发主人；批准后任务续跑，requester/origin/initiator 边界不变。"""
        self.plain(owner=False, chat='oc_g', chat_type='group', thing='同事派的活')
        t0 = self.t.load(self.cur)
        keep = {k: t0.get(k) for k in ('requester', 'origin', 'initiator')}
        self.assertFalse(keep['requester']['owner']); self.assertEqual(keep['origin']['chat_id'], 'oc_g')
        self.e.sent.clear()
        rec, _ = self.apply_read_bash()
        self.assertTrue(rec['ok'], rec)
        x = self.one_req()
        self.close_wait()
        self.b.perm_tick()
        dump = lambda s: json.dumps(s, ensure_ascii=False, default=str)
        cards = [dump(s) for s in self.e.sent if '申请给自己的权限加宽' in dump(s)]
        self.assertTrue(cards, [dump(s)[:200] for s in self.e.sent])
        for c in cards:
            self.assertIn(A.OWNER, c); self.assertNotIn('oc_g', c); self.assertNotIn(A.MATE, c)
        self.assertIn('批', self.b.perm_decide(x['id'], 'once'))
        t = self.t.load(self.cur)
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertEqual({k: t.get(k) for k in keep}, keep, '批了不改变这件活的发起人边界')
        self.assertFalse(self.t.personal(dict(t['requester'], owner=False)), '发起人边界没变：结果照旧不算主人亲手发的')

    def test_real_outbox_other_member_commands_use_same_envelope_split(self):
        """同类核对：need/tree 和几条只读成员命令也走同一个发件箱入口；信封字段不进命令正文。"""
        self.plain()
        for args, want in ((('tree',), 'proj#'), (('need',), '原件包'), (('history',), '你名下的任务'),
                           (('member', '--do', 'list'), '小乙'), (('project', '--do', 'show', '--project', 'proj'), '主负责人')):
            rec, p = self.box_go(*args)
            self.assertTrue(rec['ok'], (args, rec, p.stderr))
            self.assertIn(want, rec.get('msg') or '', args)
        rec, p = self.box_go('skillhub', '--do', 'list')
        self.assertTrue(rec['ok'], (rec, p.stderr)); self.assertIn('skills', rec)

    def test_real_outbox_wrong_name_and_extra_fields_are_refused(self):
        """开口子只给“改自己、只带权限字段和理由”：拿别人的名字、夹带档案字段都从原门槛拒掉。"""
        self.plain()
        before = dict(self.mem('小乙'))
        wrong, _ = self.box_go('member', '--do', 'set', '--name', LEAD, '--tools', 'Read Bash', '--why', '要跑测试')
        extra, _ = self.box_go('member', '--do', 'set', '--name', '小乙', '--tools', 'Read Bash', '--why', '要跑测试', '--title', '换个头衔')
        for rec in (wrong, extra):
            self.assertFalse(rec['ok'], rec); self.assertIn('不是项目', rec['error'])
        self.assertEqual(self.mem('小乙'), before)
        self.assertEqual(self.member_reqs(), [])


class ScopedLead(Base):
    def setUp(self):
        super().setUp()
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': LEAD, 'tools': 'Read Grep'}, {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None})
        self.assertTrue(ok, msg)

    def test_temp_member_of_a_scoped_lead_is_scoped_too(self):
        self.dispatch('临时活')
        tm = self.mem(self.made('临时活')['member'])
        self.assertTrue(tm['temp']); self.assertIsNotNone(tm['perms'], '带范围的负责人建的临时成员也带范围')
        self.assertTrue(set(tm['perms']['tools']) <= {'Read', 'Grep'})

    def test_legacy_schedule_member_cannot_lead(self):
        self.sub('定时甲', '--line', 'A')
        TB.edit_member(self.t, '定时甲', legacy_schedule='proj#S1')
        self.run_as('定时甲')
        rec = self.go('member', '--do', 'add', '--name', 'X', '--repo', str(self.e.repo), '--intro', 'a', '--objective', 'b')
        self.assertFalse(rec['ok']); self.assertIn('不是项目', rec['error'])
        self.assertFalse(self.dispatch('越权', ok=False)['ok'])


class Dispatch(Base):
    def test_no_cloud_no_release_no_budget_no_forced(self):
        self.sub('甲', '--line', 'A')
        self.dispatch('本机活', '--line', 'A', '--cloud')
        self.assertFalse(self.made('本机活').get('exec'), '成员派的不上云端')
        for flag, val in (('--budget', '5'), ('--forced', None), ('--review-again', None), ('--now', None)):
            args = ('--line', 'A', flag) + ((val,) if val else ())
            rec = self.dispatch('被拒' + flag, *args, ok=False)
            self.assertFalse(rec['ok'], flag)
            if flag == '--review-again': self.assertIn('成员派活不能带', rec['error'])
        rec = self.dispatch('正式发布 stable', '--line', 'A', ok=False); self.assertFalse(rec['ok'])
        self.assertEqual([t['title'] for t in self.t.all_tasks() if t['title'].startswith('被拒')], [])

    def test_instruct_guards_checkpoint_release_and_waiting(self):
        """成员给下级任务的指令有三道守卫（规格 12.4、12.6）：停在检查点的不转（只有主人加预算才放行）；负责人任务要发版不转；在等答复的任务，上级的指令就是答复，叫醒它、署上级的名、不带主人身份。"""
        self.sub('小乙', '--line', '文档')
        ck = self.e.task(member='小乙', thing='文档', status='waiting', checkpoint=True)
        rec = self.go('instruct', '--task', self.t.ref(ck), text='接着做，不用管花了多少')
        self.assertFalse(rec['ok'], rec); self.assertIn('检查点', rec['error'])
        self.assertEqual(self.t.inbox_items(ck['id']), [], '没转')
        self.assertEqual((self.t.load(ck['id'])['status'], self.t.load(ck['id'])['checkpoint']), ('waiting', True), '还停在检查点')
        ld = self.e.task(member='小乙', thing='文档', status='waiting', lead=True)
        rec = self.go('instruct', '--task', self.t.ref(ld), '--release', '只发 beta', text='合并好了，发吧')
        self.assertFalse(rec['ok'], rec); self.assertIn('发版', rec['error'])
        self.assertEqual(self.t.inbox_items(ld['id']), []); self.assertEqual(self.t.load(ld['id'])['status'], 'waiting')
        wt = self.e.task(member='小乙', thing='文档', status='waiting')
        rec = self.go('instruct', '--task', self.t.ref(wt), text='用方案二 WAIT-ANS')
        self.assertTrue(rec['ok'], rec)
        it = self.t.inbox_items(wt['id'])[-1]
        self.assertEqual((it['kind'], it['who'], it['owner']), ('指令', LEAD, False)); self.assertFalse(self.t.personal(it))
        self.assertEqual(self.t.load(wt['id'])['status'], 'approved', '答复叫醒它')

    def test_instruct_cannot_release_budget_or_unlock(self):
        self.sub('甲', '--line', 'A'); self.dispatch('活', '--line', 'A')
        ref = self.t.ref(self.made('活'))
        for flag in (('--release', '只发 beta'), ('--budget', '30'), ('--unlock-accept',)):
            rec = self.go('instruct', '--task', ref, *flag, text='接着做')
            self.assertFalse(rec['ok'], flag)
        self.assertEqual(self.t.inbox_items(self.made('活')['id']), [])

    def test_other_project_refused_and_task_hold_does_not_block_dispatch(self):
        other = self.e.work / 'other'; self.e.work.joinpath('other').mkdir()
        os.system(f'cd {other} && git init -q && git -c user.name=t -c user.email=t@t commit -q --allow-empty -m i')
        rec = self.go('dispatch', '--title', '串项目', '--repo', str(other), '--verify', '无', text='x')
        self.assertFalse(rec['ok']); self.assertIn('不是 proj 这个项目的', rec['error'])
        held = self.e.task(project='proj', status='running', title='停住的那件')
        self.t.pause_one_task(held, True)
        rec = self.dispatch('别的活')
        self.assertTrue(rec['ok'], rec)

    def test_outbox_path_checks_fields_too(self):
        t = self.t.load(self.cur)
        with self.assertRaises(ValueError) as cm: self.t._outbox_do(t, {'op': 'board', 'text': '一句话', 'zzz': 'y', 'rid': 'q1'})
        self.assertIn('不认识这些字段', str(cm.exception))
        self.assertIn('更新了', self.t._outbox_do(t, {'op': 'board', 'text': '一句话', 'rid': 'q2'}))

    def test_real_outbox_file_drives_member_commands(self):
        """带范围的成员任务在沙箱里写发件箱：服务读文件、认人、办事、写回执；坏行和同一请求号不影响别的。"""
        d = self.t.tdir(self.cur)
        row = {'op': 'dispatch', 'title': '箱里派的', 'repo': str(self.e.repo), 'verify': '无', 'text': '做\n已核实：无', 'rid': 'e' * 32}
        rows = [{'op': 'member', 'do': 'add', 'name': '箱里建的', 'repo': str(self.e.repo), 'intro': '测试', 'objective': '做事', 'rid': 'f' * 32},
                {'op': 'member', 'do': 'add', 'name': '越界的', 'zzz': 1, 'rid': 'a' * 32},
                row, row, {'op': 'instruct', 'task': 'proj#99', 'text': '别人的', 'rid': 'b' * 32}]
        with open(os.path.join(d, 'outbox.jsonl'), 'ab') as f: f.write(b''.join(json.dumps(r, ensure_ascii=False).encode() + b'\n' for r in rows))
        self.t.outbox_drain(self.cur)
        with open(os.path.join(d, 'outbox.ack.jsonl')) as f: acks = [json.loads(x) for x in f.read().split('\n') if x]
        by = {a.get('rid'): a for a in acks}
        self.assertTrue(by['f' * 32].get('ok'), acks); self.assertEqual(self.mem('箱里建的')['parent'], LEAD)
        self.assertFalse(by['a' * 32]['ok']); self.assertIn('不认识这些字段', by['a' * 32]['msg']); self.assertIsNone(self.mem('越界的'))
        self.assertTrue(by['e' * 32].get('ok')); self.assertEqual(len([x for x in self.t.all_tasks() if x['title'] == '箱里派的']), 1, '同一请求号只办一次')
        self.assertEqual(self.made('箱里派的')['requester']['member'], LEAD)
        self.assertFalse(by['b' * 32].get('ok'))

    def test_retry_with_same_command_makes_a_second_task_but_outbox_rid_dedupes(self):
        t = self.t.load(self.cur)
        a = self.t._outbox_do(t, {'op': 'dispatch', 'title': 'O1', 'repo': str(self.e.repo), 'verify': '无', 'text': '做\n已核实：无', 'rid': 'r1'})
        b = self.t._outbox_do(t, {'op': 'dispatch', 'title': 'O1', 'repo': str(self.e.repo), 'verify': '无', 'text': '做\n已核实：无', 'rid': 'r1'})
        self.assertIn('排上了', a); self.assertIn('已经派过', b)
        self.assertEqual(len([x for x in self.t.all_tasks() if x['title'] == 'O1']), 1)

    def test_outbox_instruct_with_same_rid_is_idempotent(self):
        """信封剥出正文以后，instruct 仍拿得到请求号做崩溃重放幂等：同一 rid 只转一次。"""
        self.sub('小乙', '--line', '文档')
        x = self.e.task(member='小乙', thing='文档', status='waiting')
        row = {'op': 'instruct', 'task': self.t.ref(x), 'text': '接着做', 'rid': 'i' * 32}
        t = self.t.load(self.cur)
        a = self.t._outbox_do(t, dict(row))
        b = self.t._outbox_do(t, dict(row))
        self.assertIn('转给', a); self.assertIn('已经转给', b)
        self.assertEqual(len(self.t.inbox_items(x['id'])), 1)


class Gate(Base):
    def test_default_has_no_gate_and_workflow_turns_it_on(self):
        self.dispatch('没方案也能派')   # 默认不设闸门
        self.assertEqual(self.made('没方案也能派')['status'], 'approved')
        self.e.open_gate()
        rec = self.dispatch('要方案了', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('--plan', rec['error'])

    def test_no_gate_still_guards_money_and_release_for_member_dispatch(self):
        """没设闸门：成员派的活（不是主人亲口发的）不能自定预算、强行指定模型、再审、发正式版；主人亲口发的不受限（规格 12.7，不靠任何标志）。"""
        self.dispatch('小活')   # 对照：不碰这四样的照派
        for extra, title, word in ((('--budget', '5'), '预算活', '预算'), (('--review-again',), '再审活', '--review-again'),
                                   ((), '发布 1.0 正式版', '正式发布')):
            rec = self.dispatch(title, *extra, ok=False)
            self.assertFalse(rec['ok'], rec); self.assertIn(word, rec['error'], extra)
            self.assertFalse([t for t in self.t.all_tasks() if t['title'] == title], '被拒的派活不落地')
        d = lambda **kv: dict({'repo': str(self.e.repo), 'title': '小活', 'brief': '做', 'verify': '无', 'plan': ''}, **kv)
        owner = {'proj': 'proj', 'sender_id': self.b.OWNER_OPEN_ID}
        for kw in ({'budget': 5}, {'forced': True}, {'review_ok': True}, {'title': '发布 1.0 正式版'}):
            self.assertEqual(self.b.dispatch_block(owner, d(**kw)), '', f'对照：主人亲口发的不受限 {kw}')
            self.assertNotEqual(self.b.dispatch_block({'proj': 'proj', 'sender_id': 'member:' + LEAD}, d(**kw)), '', f'成员派的受限 {kw}')

    def test_gate_on_also_guards_money_and_release_for_member_dispatch(self):
        """设了闸门的项目：方案登记了、任务在列，成员派活照样不能自定预算和发正式版（闸门管方案，钱和发版管主人点头）。"""
        self.e.open_gate()
        rec = self.go('plan', '--name', '小改', '--version', '临时', text='定性：改一句\n任务:\n- 改一句 | README.md |')
        self.assertTrue(rec['ok'], rec)
        self.dispatch('改一句', '--plan', '小改', '--files', 'README.md')   # 对照：合规的照派
        rec = self.go('plan', '--name', '发版', '--version', '临时', text='定性：发版\n任务:\n- 发布 1.0 正式版 | README.md |')
        self.assertTrue(rec['ok'], rec)
        rec = self.dispatch('发布 1.0 正式版', '--plan', '发版', '--files', 'README.md', ok=False)
        self.assertFalse(rec['ok'], rec); self.assertIn('正式发布', rec['error'])
        self.go('plan', '--name', '小改二', '--version', '临时', text='定性：改一句\n任务:\n- 改二句 | README.md |')
        rec = self.dispatch('改二句', '--plan', '小改二', '--files', 'README.md', '--budget', '5', ok=False)
        self.assertFalse(rec['ok'], rec); self.assertIn('预算', rec['error'])
        # 派活命令的校验之外，dispatch_block 本身也守（同事、群里发起的派活不走成员的校验）：闸门放行的方案任务，不是主人亲口发的照样不能自定预算
        d = dict(repo=str(self.e.repo), title='改二句', brief='做\n已核实：无\n边界：无\n验收：无\n交回：无', verify='无', plan='小改二', files=['README.md'], deps=[], role='开发', model='', effort='')
        member, owner = {'proj': 'proj', 'sender_id': 'member:' + LEAD}, {'proj': 'proj', 'sender_id': self.b.OWNER_OPEN_ID}
        self.assertEqual(self.b.dispatch_block(member, dict(d)), '')
        self.assertIn('预算', self.b.dispatch_block(member, dict(d, budget=5)))
        self.assertEqual(self.b.dispatch_block(owner, dict(d, budget=5)), '', '对照：主人亲口发的不受限')

    def test_plan_registers_without_gate_and_dispatch_can_use_it(self):
        rec = self.go('plan', '--name', '小改', text='定性：改一句\n任务:\n- 改一句 | README.md |')
        self.assertTrue(rec['ok'], rec); self.assertIn('没设派活闸门', rec['msg'])
        self.assertTrue(self.b.team.plan_of('proj', '小改'))
        self.dispatch('改一句', '--plan', '小改', '--files', 'README.md')
        rec = self.dispatch('不存在的方案', '--plan', '没有', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('没有登记过方案', rec['error'])

    def test_board(self):
        self.assertTrue(self.go('board', '--text', '三个活在跑')['ok'])
        self.assertIn('三个活在跑', self.b.team.board(self.me, 'proj'))


class Trigger(Base):
    def test_trigger_identity_and_destination(self):
        self.sub('甲', '--line', 'A')
        rec = self.go('trigger', '--do', 'add', '--member', '甲', '--when', '每 30 分钟', '--to', '乙乙', text='每次看一眼')
        self.assertFalse(rec['ok']); self.assertIn('只能发给你自己或你的上级', rec['error'])
        rec = self.go('trigger', '--do', 'add', '--member', '甲', '--when', '每 30 分钟', '--to', LEAD, text='每次看一眼')
        self.assertTrue(rec['ok'], rec)
        sc = [x for x in self.M._sched(self.me) if x.get('member') == '甲'][-1]
        self.assertEqual(sc['status'], 'active')
        self.assertFalse(sc['creator'].get('owner')); self.assertEqual(sc['creator']['member'], LEAD)
        self.assertEqual(sc.get('to_member'), LEAD)
        self.run_as('甲')
        rec = self.go('trigger', '--do', 'stop', '--ref', sc['ref'])   # 甲是名下有线的成员，这条挂在它自己身上
        self.assertTrue(rec['ok'], rec)

    def test_subordinate_results_never_go_straight_to_owner(self):
        """下级的汇报只到上级：成员建下级、改下级时不能写 --to 主人，给下级挂的触发器也不能直接发给主人；主负责人自己的可以。"""
        rec = self.sub('甲', '--line', 'A', '--to', '主人', ok=False)
        self.assertFalse(rec['ok']); self.assertIn('只发给上级', rec['error']); self.assertIsNone(self.mem('甲'))
        self.sub('甲', '--line', 'A')
        rec = self.go('member', '--do', 'set', '--name', '甲', '--to', '主人')
        self.assertFalse(rec['ok']); self.assertIn('只发给上级', rec['error'])
        rec = self.go('trigger', '--do', 'add', '--member', '甲', '--when', '每 30 分钟', '--to', '主人', text='x')
        self.assertFalse(rec['ok']); self.assertIn('下级', rec['error'])
        TB.edit_member(self.t, '甲', perms=dict((TB.member(self.t, '甲') or {}).get('perms') or {'tools': ['Read']}, to='主人'))   # 老数据：下级的 to 已经是主人
        rec = self.go('trigger', '--do', 'add', '--member', '甲', '--when', '每 30 分钟', text='x')
        self.assertFalse(rec['ok']); self.assertIn('下级', rec['error'])
        rec = self.go('trigger', '--do', 'add', '--member', LEAD, '--when', '每 30 分钟', '--to', '主人', text='x')   # 对照：主负责人自己的结果可以发给主人
        self.assertTrue(rec['ok'], rec)

    def test_cannot_stop_trigger_outside_own_team(self):
        self.sub('甲', '--line', 'A'); self.sub('乙', '--line', 'B')
        self.go('trigger', '--do', 'add', '--member', '乙', '--when', '每 30 分钟', text='x')
        sc = [x for x in self.M._sched(self.me) if x.get('member') == '乙'][-1]
        self.run_as('甲')
        rec = self.go('trigger', '--do', 'stop', '--ref', sc['ref'])
        self.assertFalse(rec['ok']); self.assertIn('不在你的团队里', rec['error'])


class Switches(Base):
    ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None}

    def test_owner_chain_sets_project_switches_and_rejects_unavailable_accept_agent(self):
        """主人经主控设项目的开关。点名的验收智能体要可用才收；不可用的拒绝并说明原因，开关不动，不悄悄换成默认。"""
        before = self.M.pload(self.me)['proj']
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'workflow': '内置', 'accept-agent': 'agy'}, self.ctx)   # 这时 agy 不可用（夹具没装，也没定过模型）
        self.assertFalse(ok); self.assertRegex(msg, r'点名要 Antigravity，但 .+。现在可用于这个项目')   # 拒绝、说明原因、列出可用的
        self.assertEqual(self.M.pload(self.me)['proj'], before, '拒绝了就不改开关')
        A.vendor_fakes(self.e, ('agy',))   # 装上假 agy：点名可用了
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'workflow': '内置', 'accept-agent': 'agy'}, self.ctx)
        self.assertTrue(ok, msg)
        e = self.M.pload(self.me)['proj']
        self.assertEqual((e['workflow'], e['accept_agent'], e['lead']), ('内置', 'agy', LEAD))   # 主负责人不动
        self.assertEqual(self.M.pref_agent(self.me, 'proj', 'accept_agent'), 'agy')
        self.assertTrue(self.b.team.gate_conf(self.me, 'proj', self.b.TEAM))
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'workflow': '无', 'accept-agent': '默认'}, self.ctx)
        self.assertTrue(ok, msg)
        self.assertIsNone(self.b.team.gate_conf(self.me, 'proj', self.b.TEAM))
        self.assertEqual(self.M.pref_agent(self.me, 'proj', 'accept_agent'), 'claude')
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'accept-agent': '乱写'}, self.ctx)
        self.assertFalse(ok); self.assertIn('只能是', msg)

    def test_accept_agent_without_adapter_falls_back_to_claude_and_says_why(self):
        """点名的验收智能体可用、有 no_tools 但缺 structured_output（devin）：验收回退 Claude，任务事件里写明原因。"""
        A.vendor_fakes(self.e, ('devin',))   # 点名的验收智能体要可用，这个开关才设得下；夹具的 PATH 里没有真的 devin
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'accept-agent': 'devin'}, self.ctx)
        self.assertTrue(ok, msg)
        x = self.e.task(status='running', accept=True, member=LEAD, thing='成员-负责人')
        self.t.make_worktree(x)
        try: self.t.run_accept(x['id'])
        except Exception: pass   # 假 Claude 不会写验收测试，后面怎么收尾不是这里要看的
        ev = [e['text'] for e in self.t.events(x['id'])]
        self.assertTrue(any('验收用 devin' in s and '用 Claude' in s for s in ev), ev)

    def test_accept_agent_unavailable_fallback_does_not_claim_missing_structured_output(self):
        """agy 走 stream-json 有结构化输出能力、但实例里暂不可用时回退 Claude：事件按真实的不可用原因写，不误写成缺结构化输出。"""
        A.vendor_fakes(self.e, ('agy',))
        agents = self.t.T.setdefault('agents', {})
        had, saved = 'agy' in agents, agents.get('agy')
        def restore():
            if had: agents['agy'] = saved
            else: agents.pop('agy', None)
        self.addCleanup(restore)
        agents['agy'] = dict(saved or {}, transport='stream-json')
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'accept-agent': 'agy'}, self.ctx)
        self.assertTrue(ok, msg)
        (self.e.bin / 'agy').unlink()
        x = self.e.task(status='running', accept=True, member=LEAD, thing='成员-负责人')
        self.t.make_worktree(x)
        import unittest.mock as mock
        with mock.patch.object(self.t.agents, 'explicit_agent_error', return_value=('agy', '')):
            try: self.t.run_accept(x['id'])
            except Exception: pass
        ev = [e['text'] for e in self.t.events(x['id'])]
        self.assertTrue(any('验收用 agy' in s and '用 Claude' in s for s in ev), ev)
        self.assertFalse(any('缺结构化输出' in s for s in ev), ev)
        self.assertTrue(any('没装' in s or '不可用' in s for s in ev), ev)

    def test_accept_agent_agy_acp_falls_back_to_claude_while_stream_json_does_not(self):
        """agy 配成 ACP 时 caps_acp 缺 structured_output：验收回退 Claude 并记事件；默认 stream-json 有能力，直接走 agy 零工具单轮，不记回退。"""
        A.vendor_fakes(self.e, ('agy',))
        agents = self.t.T.setdefault('agents', {})
        had, saved = 'agy' in agents, agents.get('agy')
        def restore():
            if had: agents['agy'] = saved
            else: agents.pop('agy', None)
        self.addCleanup(restore)
        agents['agy'] = {'bin': str(self.e.bin / 'agy'), 'model': 'gemini-4-neon-medium', 'transport': 'acp'}
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'accept-agent': 'agy'}, self.ctx)
        self.assertTrue(ok, msg)
        x = self.e.task(status='running', accept=True, member=LEAD, thing='成员-负责人')
        self.t.make_worktree(x)
        try: self.t.run_accept(x['id'])
        except Exception: pass   # 假 Claude 不会写验收测试，后面怎么收尾不是这里要看的
        ev = [e['text'] for e in self.t.events(x['id'])]
        self.assertTrue(any('验收用 agy' in s and '用 Claude' in s for s in ev), ev)

        agents['agy'] = {'bin': str(self.e.bin / 'agy'), 'model': 'gemini-4-neon-medium', 'transport': 'stream-json'}   # 显式换回 stream-json
        judge = self.e.bin / 'agy'
        judge.write_text(f'#!{sys.executable}\n' + """import json, os, sys
sys.stdin.readline()
e = lambda **kw: print(json.dumps(kw), flush=True)
e(event='init', conversation_id='judge', init={'model': os.environ['YB_AGY_MODEL']})
out = {'summary': '只做了判断', 'command': ''}
a = sys.argv[1:]
schema = a[a.index('--json-schema') + 1] if '--json-schema' in a else None
res = {'conversation_id': 'judge', 'status': 'SUCCESS', 'response': json.dumps(out, ensure_ascii=False), 'usage': {}}
if schema: res.update(structured_output=out, json_schema=json.loads(schema))
e(event='result', result=res)
""")
        judge.chmod(0o755)
        y = self.e.task(status='running', accept=True, member=LEAD, thing='成员-负责人')
        self.t.make_worktree(y)
        n0 = len(list(self.e.fake_state.glob('call*.json')))
        self.t.run_accept(y['id'])
        ev = [e['text'] for e in self.t.events(y['id'])]
        self.assertFalse(any('用 Claude' in s for s in ev), ev)
        self.assertTrue(any('零工具单轮' in s and '只做了判断' in s for s in ev), ev)
        t = self.t.load(y['id'])
        self.assertEqual(t['accept_state'], 'not_done')
        self.assertIn('零工具', t['accept_not_done'])
        self.assertEqual(len(list(self.e.fake_state.glob('call*.json'))), n0, 'stream-json 下不回退 Claude')

    def test_unavailable_accept_agent_is_not_done_and_never_swapped_for_default(self):
        """开关设下以后点名的验收智能体不能用了：验收明确记为“未做”，写明点名要谁、为什么不可用；不悄悄换成默认。"""
        A.vendor_fakes(self.e, ('agy',))
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'accept-agent': 'agy'}, self.ctx)
        self.assertTrue(ok, msg)
        (self.e.bin / 'agy').unlink()   # 设下以后这家不能用了
        x = self.e.task(status='running', accept=True, member=LEAD, thing='成员-负责人')
        self.t.make_worktree(x)
        n0 = len(list(self.e.fake_state.glob('call*.json')))
        self.t.run_accept(x['id'])
        t = self.t.load(x['id'])
        self.assertEqual(t['accept_state'], 'not_done')
        self.assertRegex(t['accept_not_done'], r'点名要 Antigravity，但 .+。现在可用于这个项目')
        self.assertFalse(t.get('accept_failed'), '点名不可用是“未做”，不是验收会话失败')
        self.assertEqual(len(list(self.e.fake_state.glob('call*.json'))), n0, '没另起一家做验收')

    def test_accept_agent_help_says_what_actually_happens_in_both_languages(self):
        """project --accept-agent 的帮助（智能体和 tasks.py --help 看的就是它）要和现在的行为对得上，中英都写：
        没有 no_tools 的不派、不回落，记“未做”；不再说“非 Claude 的验收入口还没适配，会回退 Claude”。"""
        arg_line = lambda text: [l.strip() for l in text.splitlines() if l.strip().startswith('--accept-agent')]   # 用法行里也有这个参数名，只看解释它的那一行
        zh = arg_line(self.t.ops.help_text('project'))
        old = self.t.LANG; self.t.LANG = 'en'; self.addCleanup(lambda: setattr(self.t, 'LANG', old))
        en = arg_line(self.t.ops.help_text('project'))
        self.assertEqual((len(zh), len(en)), (1, 1))
        for word in ('没有 no_tools', '不派、也不换成别家', '验收记“未做”'): self.assertIn(word, zh[0])
        for word in ('without no_tools', 'never dispatched and nothing is substituted', 'recorded as not done'): self.assertIn(word, en[0])
        for line in zh + en:
            self.assertNotIn('还没适配', line); self.assertNotIn('not adapted', line)   # 旧说法：非 Claude 的验收入口还没适配，会回退 Claude
        self.assertFalse(any('\u4e00' <= c <= '\u9fff' for c in en[0]), f'英文实例的帮助不夹中文：{en[0]}')


class TaskCtl(Base):
    """上级成员处置下级的任务（规格 12.6）：task --do 取消任务|挂起|恢复，只对自己子树里成员的任务。"""

    def mk(self, member, **kw): return self.e.task(member=member, thing=f'成员-{member}', status=kw.pop('status', 'approved'), **kw)

    def test_lead_pauses_resumes_and_cancels_a_subs_task(self):
        self.sub('小乙', '--line', '文档')
        x = self.mk('小乙'); ref = self.t.ref(x)
        r = self.go('task', '--do', '挂起', '--task', ref, '--arg', '等设计稿'); self.assertTrue(r['ok'], r)
        self.assertEqual(self.t.load(x['id'])['hold']['why'], '等设计稿')
        r = self.go('task', '--do', '恢复', '--task', ref); self.assertTrue(r['ok'], r)
        self.assertFalse(self.t.load(x['id']).get('hold'))
        r = self.go('task', '--do', '恢复', '--task', ref); self.assertFalse(r['ok']); self.assertIn('没有挂着', r['error'])
        n0 = len(self.e.sent)
        r = self.go('task', '--do', '取消任务', '--task', ref, '--arg', '不做了'); self.assertTrue(r['ok'], r)
        self.assertEqual(self.t.load(x['id'])['status'], 'cancelled')
        self.assertFalse([c for a, b, c in self.e.sent[n0:] if '取消了' in str(c)], '不替下级给派活聊天发话')

    def test_scope_and_forbidden_verbs(self):
        self.sub('小乙', '--line', '文档'); self.sub('小丙')
        lead_task = self.cur
        sib = self.mk('小丙'); mine = self.mk('小乙'); orphan = self.e.task(thing='老任务', status='approved')
        # 不是子树里的：没有成员的任务不行
        r = self.go('task', '--do', '取消任务', '--task', self.t.ref(orphan), '--arg', 'x'); self.assertFalse(r['ok']); self.assertIn('不是你下级', r['error'])
        # 改验证、换模型、改依赖、处置不对成员开放，预算、验收更不行
        for do in ('改验证', '换模型', '改依赖', '处置'):
            r = self.go('task', '--do', do, '--task', self.t.ref(mine), '--arg', 'x', '--why', 'y'); self.assertFalse(r['ok'], do); self.assertIn('只能用', r['error'])
        self.assertEqual(self.t.load(mine['id'])['status'], 'approved')
        # 小乙有线，能带自己的下级，但只动自己子树
        self.run_as('小乙'); self.sub('小丁')
        under = self.mk('小丁')
        for who_task, why in ((sib, '同级'), ({'id': lead_task, **self.t.load(lead_task)}, '上级'), (self.t.load(self.cur), '自己')):
            r = self.go('task', '--do', '取消任务', '--task', self.t.ref(who_task), '--arg', 'x'); self.assertFalse(r['ok'], why); self.assertIn('不是你下级', r['error'])
        self.assertEqual(self.t.load(sib['id'])['status'], 'approved'); self.assertEqual(self.t.load(lead_task)['status'], 'running')
        r = self.go('task', '--do', '取消任务', '--task', self.t.ref(under), '--arg', '换思路'); self.assertTrue(r['ok'], r)
        self.assertEqual(self.t.load(under['id'])['status'], 'cancelled')
        # 没有线、不是负责人的成员（小丙）不能处置谁
        self.run_as('小丙')
        r = self.go('task', '--do', '挂起', '--task', self.t.ref(mine), '--arg', 'x'); self.assertFalse(r['ok']); self.assertIn('不能', r['error'])


if __name__ == '__main__':
    unittest.main()
