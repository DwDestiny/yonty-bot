"""定时任务的开关、改法和结局（3.29，#89 #92 #97 #98 #91）：同名不再另建、改用 --replace；主控和项目经理按建它的那条链能开关；
恢复和批准清零失败计数；没跑起来和做错分开记；范围里没有 Bash 也能交回；/schedule 单发回用法。

Input:  test_accept_flow.Inst 的临时实例；test_ops_cmds.Harness（假 Claude 在一轮里真的跑 tasks.py 命令）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json, os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A
import test_ops_cmds as OC


def fields(repo, **kw):
    f = {'仓库': str(repo), '时间表': '每 30 分钟', '名字': '看日志', '标题': '看一遍日志', '任务书': '读日志，有异常就报', '范围-工具': 'Read Grep'}
    f.update(kw); return f


def owner_dm(e):
    ev = e.ev('建个定时任务')
    return {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'chat_id': ev['chat_id'], 'chat_type': 'p2p', 'key': e.b.session_key(ev)}}


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.s, self.tk = self.e.b.sch, self.e.t._me()

    def make(self, **kw):
        made = []
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **kw), owner_dm(self.e), made)
        return ok, msg, (made[-1] if made else None)

    def test_same_name_refused_replace_keeps_ref(self):
        """同一个项目里同名的不另建，回执指 --replace；替换后编号、跑过的次数不变，内容换新，失败计数清零。"""
        ok, _, sc = self.make()
        self.assertTrue(ok); ref = sc['ref']
        sc['runs'], sc['fails'], sc['status'] = 5, 2, 'paused'; self.s.save(sc)
        ok, msg, _ = self.make(时间表='cron 0 9 * * *')
        self.assertFalse(ok); self.assertIn('--replace ' + ref, msg)
        self.assertEqual(len(self.s.all_()), 1)
        ok, msg, new = self.make(时间表='cron 0 9 * * *', 任务书='新的任务书', 替换=ref)
        self.assertTrue(ok, msg); self.assertIn('改好了', msg)
        self.assertEqual(len(self.s.all_()), 1)
        cur = self.s.by_ref(ref)
        self.assertEqual((cur['id'], cur['runs'], cur['fails'], cur['status'], cur['brief'], cur['spec']['kind']), (sc['id'], 5, 0, 'active', '新的任务书', 'cron'))

    def test_stopped_name_can_be_reused(self):
        """停掉的不占名字：再建同名的是新编号。"""
        ok, _, sc = self.make()
        self.s.command(self.tk, 'stop', sc['ref'], True)
        ok, msg, new = self.make()
        self.assertTrue(ok, msg); self.assertNotEqual(new['ref'], sc['ref'])

    def test_verify_none_is_no_command(self):
        """#92：验证写“无”就是没有验证命令，跟派活一样。"""
        for v in ('无', '没有', '-'):
            ok, msg, sc = self.make(名字='n' + v, 验证=v)
            self.assertTrue(ok, msg); self.assertEqual(sc['verify'], '')
        ok, _, sc = self.make(名字='真验证', 验证='test -s out.txt')
        self.assertEqual(sc['verify'], 'test -s out.txt')

    def test_old_record_with_none_verify_runs_without_command(self):
        """3.29 以前建的定时任务记录里存着“无”：开跑时同样当没有验证命令。"""
        _, _, sc = self.make()
        sc = self.s.by_ref(sc['ref']); sc['verify'] = '无'; self.s.save(sc)
        self.s.fire(self.tk, sc)
        t = [x for x in self.e.t.all_tasks() if x.get('schedule') == sc['ref']][-1]
        self.assertEqual(t.get('verify', ''), '')

    def test_resume_and_approve_reset_counts(self):
        """#98：暂停后恢复、批准，失败计数从头算；不清零的话失败一次就又停。"""
        _, _, sc = self.make()
        for verb in ('resume', 'approve'):
            sc = self.s.by_ref(sc['ref']); sc.update(status='paused', fails=4, infra=3, missing=2); self.s.save(sc)
            ok, msg = self.s.command(self.tk, verb, sc['ref'], True)
            self.assertTrue(ok, msg)
            cur = self.s.by_ref(sc['ref'])
            self.assertEqual((cur['status'], cur['fails'], cur['infra'], cur['missing']), ('active', 0, 0, 0), verb)

    def test_old_records_still_work(self):
        """3.29 以前存下的记录没有 infra 计数：照样能跑完、恢复、查重。"""
        _, _, sc = self.make()
        sc = self.s.by_ref(sc['ref']); sc.pop('infra'); sc['status'] = 'paused'; self.s.save(sc)
        self.assertIsNone(self.run_end(sc, 'failed', infra=True))
        ok, msg = self.s.command(self.tk, 'resume', sc['ref'], True); self.assertTrue(ok, msg)
        ok, msg, _ = self.make(); self.assertFalse(ok); self.assertIn(sc['ref'], msg)

    def test_replace_by_colleague_needs_approval_again(self):
        """改的人记成这次改的人：同事那边改不了主人建的；主人建的被链上不带主人身份的一轮改了，又得等主人批。"""
        _, _, sc = self.make()
        mate = {'owner': False, 'private': True, 'name': '同事甲', 'origin': {'channel': 'feishu', 'chat_id': 'oc_m', 'chat_type': 'p2p', 'key': 'p2p:oc_mate'}}
        ok, msg = self.s.create(self.tk, fields(self.e.repo, 替换=sc['ref'], 任务书='改了'), mate)
        self.assertFalse(ok); self.assertEqual(self.s.by_ref(sc['ref'])['brief'], '读日志，有异常就报')
        chain = dict(owner_dm(self.e), owner=False)
        ok, msg = self.s.create(self.tk, fields(self.e.repo, 替换=sc['ref']), chain)
        cur = self.s.by_ref(sc['ref'])
        self.assertEqual((cur['status'], cur['creator']['owner']), ('proposed', False), msg)
        self.assertIn('主人本人', self.s.can_ctl(cur, {'key': chain['origin']['key']}, 'approve'))

    def test_stopped_cannot_reopen(self):
        _, _, sc = self.make()
        self.s.command(self.tk, 'stop', sc['ref'], True)
        ok, msg = self.s.command(self.tk, 'resume', sc['ref'], True)
        self.assertFalse(ok); self.assertEqual(self.s.by_ref(sc['ref'])['status'], 'stopped')

    def run_end(self, sc, status, infra=False, text=''):
        t = {'id': 1, 'project': sc['project'], 'num': 9, 'schedule': sc['ref'], 'status': status, 'agent_out': 'infra' if infra else None}
        return self.s.after_run(self.tk, t, text)

    def test_infra_counted_apart(self):
        """没跑起来（agent_out=infra）不算失败；连着 3 次没跑起来才停，提醒里写原因和恢复的命令。"""
        _, _, sc = self.make()
        self.assertIsNone(self.run_end(sc, 'failed', infra=True))
        self.assertIsNone(self.run_end(sc, 'failed', infra=True))
        cur = self.s.by_ref(sc['ref']); self.assertEqual((cur['fails'], cur['infra'], cur['status']), (0, 2, 'active'))
        alert = self.run_end(sc, 'failed', infra=True, text='结论：BLOCKED（定时任务的验证命令要在沙箱里跑，可沙箱没搭成）')
        self.assertIn('没跑起来 3 次', alert); self.assertIn('沙箱没搭成', alert); self.assertIn('tasks.py sched --do resume', alert)
        self.assertEqual(self.s.by_ref(sc['ref'])['status'], 'paused')

    def test_real_failures_pause_with_reason(self):
        _, _, sc = self.make()
        self.run_end(sc, 'failed'); self.run_end(sc, 'done')
        self.assertEqual(self.s.by_ref(sc['ref'])['fails'], 0, '做成一次就清零')
        self.run_end(sc, 'failed'); self.run_end(sc, 'failed')
        alert = self.run_end(sc, 'failed', text='结论：BLOCKED（任务没交回结局，退回一次还是没交）\n\n后面的话')
        self.assertIn('连着失败 3 次', alert); self.assertIn('任务没交回结局', alert)


class Authority(unittest.TestCase):
    """谁能开关（主人 2026-12-03 定：常设授权给）：按定时任务记录里建它的那个聊天认链。"""
    def setUp(self):
        self.e = A.Inst(self); self.s = self.e.b.sch
        self.sc = {'ref': 'proj#S1', 'project': 'proj', 'creator': {'owner': True, 'origin': {'key': 'p2p:oc_p'}}}

    def test_chain(self):
        c = lambda key, verb='pause', project='', sc=None: self.s.can_ctl(sc or self.sc, {'key': key, 'project': project}, verb)
        self.assertEqual(c('p2p:oc_p'), '', '主控（主人私聊这条链）')
        self.assertEqual(c('proj:proj:p2p:oc_p', 'approve', 'proj'), '', '本项目的项目经理能批主人建的')
        self.assertIn('不是 other', c('proj:other:p2p:oc_p', 'pause', 'other'))
        self.assertTrue(c('grp:oc_g'), '群里不行')
        self.assertTrue(c('p2p:oc_mate'), '同事私聊不行')
        self.assertTrue(c(''), '认不出会话的不行')
        self.assertEqual(self.s.can_ctl(self.sc, {'owner_live': True, 'key': 'grp:oc_g'}, 'approve'), '', '主人当面都行')
        mate = {'ref': 'proj#S2', 'project': 'proj', 'creator': {'owner': False, 'origin': {'key': 'p2p:oc_mate'}}}
        self.assertEqual(c('p2p:oc_mate', 'pause', sc=mate), '', '同事能停自己建的')
        self.assertIn('主人本人', c('p2p:oc_mate', 'approve', sc=mate))


class Commands(OC.Harness):
    def made(self):
        made = []
        ok, msg = self.b.sch.create(self.t._me(), fields(self.e.repo), owner_dm(self.e), made)
        self.assertTrue(ok, msg); return made[-1]['ref']

    def test_controller_stops_in_owner_dm(self):
        ref = self.made()
        self.turns([('停了', [(['sched', '--do', 'stop', '--ref', ref, '--why', '重复了'], '')])])
        self.say('那个定时任务停掉吧')
        r = self.receipts()[-1]
        self.assertTrue(r['ok'], r); self.assertEqual(self.b.sch.by_ref(ref)['status'], 'stopped')

    def test_pm_pauses_and_approves_own_project(self):
        """项目经理那一轮（不带主人身份）也能停、能批本项目主人建的定时任务，不用请主人发 /schedule。"""
        ref = self.made()
        sc = self.b.sch.by_ref(ref); sc['status'] = 'paused'; self.b.sch.save(sc)
        self.turns([OC_HANDOFF], [('批了', [(['sched', '--do', 'approve', '--ref', ref], '')])])
        self.say('交给 proj')
        r = self.receipts()[-1]
        self.assertTrue(r['ok'], r); self.assertEqual(self.b.sch.by_ref(ref)['status'], 'active')

    def test_lists_without_owner(self):
        """#101：主控、项目经理自己能列出清单（带连续失败、验证命令），不用请主人发 /schedule；项目经理只看本项目的，群里看不到。"""
        ref = self.made()
        sc = self.b.sch.by_ref(ref); sc['fails'] = 2; self.b.sch.save(sc)
        self.turns([('清单', [(['sched', '--do', 'list'], '')])])
        self.say('定时任务都有哪些')
        r = self.receipts()[-1]
        self.assertTrue(r['ok'], r); self.assertIn(ref, r['msg']); self.assertIn('连续失败 2 次', r['msg'])
        self.turns([OC_HANDOFF], [('看了', [(['sched', '--do', 'list'], '')])])
        self.say('交给 proj')
        self.assertIn(ref, self.receipts()[-1]['msg'], '本项目的项目经理看得到')
        self.turns([('好', [(['sched', '--do', 'list'], '')])])
        self.say('有哪些定时任务', sender=A.MATE, chat='oc_g', chat_type='group')
        self.assertNotIn(ref, self.receipts()[-1]['msg'], '群里的同事看不到主人的定时任务')

    def test_verify_into_main_repo_refused(self):
        """#94：定时任务的验证写了主仓绝对路径，建的时候就退回。"""
        f = fields(self.e.repo); f['验证'] = f"test -s {self.e.repo}/out.md"
        ok, msg = self.b.sch.create(self.t._me(), f, owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('指向主仓目录', msg)

    def test_change_verify_into_main_repo_refused(self):
        t = self.e.task(owner=True, status='running', verify='true')
        why = self.b.ctl_verify(self.t.load(t['id']), f"test -s {self.e.repo}/out.md", '换', '项目经理', False)
        self.assertIn('指向主仓目录', why); self.assertEqual(self.t.load(t['id'])['verify'], 'true')

    def test_pause_without_ref_explains(self):
        self.made()
        self.turns([('好', [(['sched', '--do', 'pause'], '')])])
        self.say('停一下')
        r = self.receipts()[-1]
        self.assertFalse(r['ok'], r); self.assertIn('--do list', r['error'])

    def test_colleague_group_refused(self):
        ref = self.made()
        self.turns([('好', [(['sched', '--do', 'stop', '--ref', ref], '')])])
        self.say('停掉', sender=A.MATE, chat='oc_g', chat_type='group')
        r = self.receipts()[-1]
        self.assertFalse(r['ok'], r); self.assertEqual(self.b.sch.by_ref(ref)['status'], 'active')

    def test_bare_schedule_answers_with_usage(self):
        """#97：单发 /schedule 由服务回列表和用法，不交给主控。"""
        ref = self.made()
        r = self.b.task_command(self.e.ev('/schedule'))
        self.assertIn(ref, r); self.assertIn('tasks.py sched', r)
        r = self.b.task_command(self.e.ev('/schedule 删 ' + ref))
        self.assertIn('pause|resume|stop|approve', r)


OC_HANDOFF = ('转了', [(['handoff', '--project', 'proj'], '处理定时任务')])


class Hooks(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'schedule': 'proj#S1', 'tools': ['Read', 'Grep']}))
        self.env = dict(FCB_OWNER=0, FCB_SCHEDULE='proj#S1', FCB_SCOPE=str(d / 'scope.json'))
        self.tp = str(self.e.inst / 'tasks.py')

    def rc(self, cmd): return self.e.bash('scope_guard.py', cmd, **self.env).returncode

    def test_control_commands_pass_without_bash(self):
        """#98：范围里没有 Bash，交回、进展照样能交；别的 Bash 照拦。"""
        ok = [f"python3 {self.tp} handback --verdict blocked --evidence '没有新事件' <<'EOF'\n读不到事件，没起草\nEOF",
              f'python3 {self.tp} progress --text "扫完一半"',
              f"cd {self.e.inst} && python3 tasks.py handback --verdict done <<\"EOF\"\n做完了\n\nEOF\n",
              # cd 之后的行在新目录里跑：第二行的相对路径按实例目录算
              f"cd {self.e.inst} && python3 tasks.py progress --text 半程\npython3 tasks.py help",
              # 实测的写法：交回和交接写在同一次 Bash 里
              f"cd /tmp && python3 {self.tp} handback --verdict done --evidence \"闹钟任务，无代码改动\" <<'EOF'\n闹钟投递已输出。\nEOF\npython3 {self.tp} handover <<'EOF'\n现状：到点，投递段已输出。\nEOF"]
        for c in ok: self.assertEqual(self.rc(c), 0, c)
        bad = [f"python3 {self.tp} handback --verdict done; rm -rf ~",
               f"python3 {self.tp} handback --verdict done && cat ~/.ssh/id_rsa",
               f"python3 {self.tp} handback --verdict done <<EOF\n$(id)\nEOF",
               f"python3 {self.tp} handback --verdict done <<'EOF'\nx\nEOF\ncat /etc/passwd",
               f"python3 {self.tp} handback --verdict done <<'EOF'\nx 没有结束标记",
               # 结束标记前有空格，bash 不认它结束：后面整段都还在第一个 heredoc 里，真正结束在第 4 行，然后跑 cat
               f"python3 {self.tp} handback --verdict done <<'EOF'\n EOF\npython3 {self.tp} handover <<'X'\nEOF\ncat ~/.ssh/id_rsa\nX",
               # cd 之后的相对路径按新目录算：那里的 tasks.py 不是本实例的
               f"cd /tmp && python3 {self.tp} help\npython3 tasks.py help",
               f'python3 {self.tp} progress --text "$(cat secret)"',
               f"python3 {self.tp} handback --verdict done | tee x",
               "python3 /tmp/tasks.py handback --verdict done",
               f"python3 {self.tp} dispatch --repo x",
               "ls -la"]
        for c in bad: self.assertEqual(self.rc(c), 2, c)

    def test_credential_block_says_clone_works(self):
        """拦读凭据时说清楚：整条没跑，拉代码直接 git clone，凭据助手带令牌。"""
        r = self.e.bash('git_guard.py', 'git config --get-regexp credential; git credential fill')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git clone', r.stderr); self.assertIn('整条命令都没跑', r.stderr)
        self.assertEqual(self.e.bash('git_guard.py', 'git clone https://codeup.aliyun.com/org/g/repo.git x').returncode, 0)


if __name__ == '__main__':
    unittest.main()
