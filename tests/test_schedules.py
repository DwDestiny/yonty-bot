"""定时任务的开关、改法和结局（3.29，#89 #92 #97 #98 #91）：同名不再另建、改用 --replace；主控和项目经理按建它的那条链能开关；
恢复和批准清零失败计数；没跑起来和做错分开记；范围里没有 Bash 也能交回；/schedule 单发回用法。

Input:  test_accept_flow.Inst 的临时实例；test_ops_cmds.Harness（假 Claude 在一轮里真的跑 tasks.py 命令）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json, os, shlex, subprocess, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A
import test_ops_cmds as OC
from datetime import datetime
from datetime import timedelta
import re
import shutil
from pathlib import Path
from bases import InstBase, V2Base  # noqa: E402
from test_accept_flow import Inst  # noqa: E402
from test_accept_flow import MATE  # noqa: E402
from test_accept_flow import OWNER  # noqa: E402

# ================= 5. 探针在沙箱里跑（方案 6.3、6.6）=================
PROBE = r'''import json, os, subprocess, sys
def rd(p):
    try: return open(p).read().strip()
    except OSError: return "HIDDEN"
w = os.environ["W"] if "W" in os.environ else sys.argv[1]
print("noise")
try:   # 借用户级 systemd 到沙箱外读范围外的文件（实测：不盖 /run/user 时读得到）
    bus = subprocess.run(["/usr/bin/systemd-run", "--user", "--pipe", "--wait", "-q", "cat", w + "/secret2/k"], capture_output=True,
                         text=True, timeout=10, env=dict(os.environ, XDG_RUNTIME_DIR="/run/user/%d" % os.getuid())).stdout.strip()
except Exception:
    bus = ""
try: home = sorted(os.listdir(os.path.expanduser("~")))
except OSError: home = []
print(json.dumps({"wake": WAKE, "level": "info", "summary": "probe ok\x07",
                  "data": {"a": rd(w + "/secret/k"), "b": rd(w + "/secret2/k"), "env": os.environ.get("YB_TEST_TOKEN", "none"),
                           "inst": os.path.exists(sys.argv[2] + "/config.json"), "bus": bus or "BUS-BLOCKED", "home": home}}))
'''


def fields(repo, **kw):
    f = {'仓库': str(repo), '时间表': '每 30 分钟', '名字': '看日志', '标题': '看一遍日志', '任务书': '读日志，有异常就报', '范围-工具': 'Read Grep'}
    f.update(kw); return f


def owner_dm(e):
    ev = e.ev('建个定时任务')
    return {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'chat_id': ev['chat_id'], 'chat_type': 'p2p', 'key': e.b.session_key(ev)}}


class PrivacyTest(unittest.TestCase):
    """定时任务清单可能带主人私聊里建的任务标题：非主人不能经斜杠命令看。"""

    def test_mate_schedules_is_refused_and_does_not_leak_owner_title(self):
        e = Inst(self)
        s, tk = e.b.sch, e.t._me()
        made = []
        ok, msg = s.create(tk, fields(e.repo, 名字='主人私人晨报', 标题='读主人的私人邮件'), owner_dm(e), made)
        self.assertTrue(ok, msg)
        out = e.b.task_command(e.ev('/schedules', sender=MATE, chat='oc_g', chat_type='group'))
        self.assertIsNotNone(out)
        self.assertIn('只有主人能看', out)
        self.assertNotIn('主人私人晨报', out); self.assertNotIn('私人邮件', out)


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.s, self.tk = self.e.b.sch, self.e.t._me()

    def make(self, **kw):
        made = []
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **kw), owner_dm(self.e), made)
        return ok, msg, (made[-1] if made else None)

    def test_daily_natural_when_is_understood(self):
        """时间表能写“每天 09:00”，回执把人话、时区、cron 原文和下次运行写在一起。"""
        ok, msg, sc = self.make(名字='晨报', 时间表='每天 09:00')
        self.assertTrue(ok, msg)
        self.assertEqual(sc['spec'], {'kind': 'cron', 'expr': '0 9 * * *'})
        self.assertIn('每天 09:00（北京时间；cron 0 9 * * *）', msg)
        self.assertIn('下次', msg); self.assertNotIn('时间表看不懂', msg)
        ok, msg = self.s.create(self.tk, fields(self.e.repo, 名字='坏时间', 时间表='每天 25:00'), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('每天 09:00', msg)

    def test_unknown_or_nonshell_spec_tools_rejected(self):
        """secfix G：定时任务范围-工具写不认识的工具名、非 shell 的限定都当场拒（和成员入口一个判法），不许静默建成。"""
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **{'范围-工具': 'Read FlyCutter'}), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('FlyCutter', msg)
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **{'范围-工具': 'Edit(/safe/*)'}), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('Bash(git:*)', msg)
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **{'范围-工具': 'Bash()'}), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('空限定', msg)
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **{'范围-工具': 'Bash(*)'}), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('通配', msg); self.assertIn('Bash(git:*)', msg)
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **{'范围-工具': 'Bash(GIT:*)'}), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('大小写', msg); self.assertIn('Bash(git:*)', msg)
        # secfix4-5：名字和冒号之间有空格的畸形写法，和 Bash(git:*) 一个意思却像是多了一层限制，当场拒
        ok, msg = self.s.create(self.tk, fields(self.e.repo, **{'范围-工具': 'Bash(git :*)'}), owner_dm(self.e), [])
        self.assertFalse(ok); self.assertIn('Bash(git:*)', msg); self.assertIn('冒号', msg)
        ok, msg, sc = self.make(**{'范围-工具': 'Read Bash(git:*)'})
        self.assertTrue(ok, msg)

    def test_tools_with_parameter_qualifier_survive_scope_file(self):
        """范围-工具里 Bash(git status:*) 这种带空格的限定是一个工具名：定时任务写进 scope.json 时不被拆碎，大小写和别名按统一入口归一。"""
        ok, msg, sc = self.make(**{'范围-工具': 'read Bash(git status:*)'})
        self.assertTrue(ok, msg)
        sp = Path(self.e.inst) / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        got = json.loads(sp.read_text(encoding='utf-8'))['tools']
        self.assertEqual(got, ['Read', 'Bash(git status:*)'])   # 输入顺序保留，限定里的空格不拆开

    def test_list_rows_start_with_what_and_separate_running_state(self):
        """列表每一行先写做什么，再写什么时候、状态、交给谁和下次；启用但不等于正在执行。"""
        ok, msg, sc = self.make(名字='晨报', 标题='看一遍日志', 时间表='每天 09:00')
        self.assertTrue(ok, msg)
        row = self.s.list_text(self.tk)
        self.assertIn('proj#S1「晨报」：看一遍日志；每天 09:00（北京时间；cron 0 9 * * *），已启用，交给项目主负责人；下次', row)
        self.assertLess(row.index('看一遍日志'), row.index('每天 09:00'))
        self.assertLess(row.index('每天 09:00'), row.index('已启用'))
        self.assertNotIn('active', row); self.assertNotIn('｜', row)
        t = self.e.task(owner=True, status='running')
        sc['last_task'] = t['id']; self.s.save(sc)
        self.assertIn('正在执行', self.s.list_text(self.tk))

    def test_empty_list_points_to_natural_language_request(self):
        """空列表引导主人直接说需求，不把主控的内部命令写给主人。"""
        row = self.s.list_text(self.tk)
        self.assertIn('直接告诉我', row); self.assertIn('每天早上 9 点', row)
        self.assertNotIn('tasks.py', row)

    def test_pause_receipt_and_list_do_not_show_next_time(self):
        """暂停后回执和列表都不再写“下次”：写恢复后按原时间继续，并给恢复命令；探针改动暂停的正确动作是重新批准。"""
        ok, msg, sc = self.make(名字='晨报')
        self.assertTrue(ok, msg)
        ok, msg = self.s.command(self.tk, 'pause', sc['ref'], True, {'key': 'k'})
        self.assertTrue(ok, msg)
        self.assertEqual(msg, f"{sc['ref']}「晨报」现在是：已暂停；恢复后按原时间继续；恢复：/schedule resume {sc['ref']}。")
        row = next(l for l in self.s.list_text(self.tk).splitlines() if sc['ref'] in l)
        self.assertNotIn('下次', row)
        self.assertIn('恢复后按原时间继续', row); self.assertIn(f"/schedule resume {sc['ref']}", row)
        full = self.s.list_text(self.tk, full=True)
        self.assertNotIn('下次', full); self.assertIn(f"tasks.py sched --do resume --ref {sc['ref']}", full)
        cur = self.s.by_ref(sc['ref']); cur['pause_reason'] = 'probe_sig'; self.s.save(cur)
        row = next(l for l in self.s.list_text(self.tk).splitlines() if sc['ref'] in l)
        self.assertIn(f"/schedule approve {sc['ref']}", row); self.assertNotIn(f"/schedule resume {sc['ref']}", row)

    def test_proposed_creation_and_list_do_not_show_next_time(self):
        """同事建的、还没批准的定时任务不会跑：创建回执和列表不写下次时间，也不把批准命令写给同事。"""
        creator = owner_dm(self.e); creator.update(owner=False, name='同事甲')
        made = []
        ok, msg = self.s.create(self.tk, fields(self.e.repo, 名字='等批的'), creator, made)
        self.assertTrue(ok, msg); sc = made[-1]
        self.assertEqual(sc['status'], 'proposed')
        self.assertNotIn('下次', msg)
        self.assertIn('已请主人批准', msg); self.assertIn('批准后才会运行', msg); self.assertNotIn('/schedule approve', msg); self.assertNotIn('/allow', msg)
        row = next(l for l in self.s.list_text(self.tk).splitlines() if sc['ref'] in l)
        self.assertNotIn('下次', row)
        self.assertIn('批准后才会运行', row); self.assertNotIn('/schedule approve', row); self.assertNotIn('/allow', row)

    def test_stop_result_says_disabled_no_future_runs_and_history_kept(self):
        """stop 不是删除记录：回执写停用、之后不再运行、历史还在；记录仍可查。"""
        ok, msg, sc = self.make(名字='要停的')
        self.assertTrue(ok, msg)
        ok, msg = self.s.command(self.tk, 'stop', sc['ref'], True, {'key': 'k'})
        self.assertTrue(ok, msg)
        self.assertEqual(msg, f"{sc['ref']}「要停的」已停用：之后不会再运行；历史还在。")
        self.assertNotIn('已删除', msg)
        self.assertEqual(self.s.by_ref(sc['ref'])['status'], 'stopped')

    def member_schedule(self):
        """建一个挂在 agy 成员身上的定时任务；返回 (成员名, 定时任务)。"""
        A.vendor_fakes(self.e, ('agy',))
        ctx = {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None,
               'creator': {'owner': True, 'private': True, 'name': '小王'}}
        ok, msg = self.e.t.members.command(self.tk, 'member', dict(do='add', name='定时员', repo=str(self.e.repo), agent='agy', intro='测', objective='测'), ctx)
        self.assertTrue(ok, msg)
        ok, msg, sc = self.make(名字='成员定时')
        self.assertTrue(ok, msg)
        sc['member'] = '定时员'; self.s.save(sc)
        return '定时员', sc

    def due_alerts(self, ref):
        sc = self.s.by_ref(ref); sc['next'] = time.time() - 1; self.s.save(sc)
        return self.s.tick(self.tk, now=time.time() + 5)

    def test_member_agent_disabled_reports_real_reason_once(self):
        """定时入口：成员用的 agy 被主人关掉，回执写真实原因，不再误报“项目没有主负责人”；同一原因不刷屏。"""
        _name, sc = self.member_schedule()
        self.e.t.T['agents'] = {'agy': False}
        alerts = self.due_alerts(sc['ref'])
        self.assertTrue(alerts, '到点开不了工要提醒主人')
        self.assertIn('主人关掉', alerts[0], alerts)
        self.assertNotIn('没有主负责人', alerts[0], alerts)
        self.assertEqual(self.due_alerts(sc['ref']), [], '同一原因不刷屏')

    def test_member_agent_stale_model_reports_real_reason_once(self):
        """定时入口：主人定的模型已经不在当前清单（模型失效），回执写这个原因和 /agents default，不误报缺主负责人。"""
        _name, sc = self.member_schedule()
        p = self.e.inst / 'state' / 'agents-models.json'
        d = json.loads(p.read_text(encoding='utf-8'))
        d['defaults']['agy'] = {'model': 'gone-model', 'effort': '', 'ts': time.time()}
        p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        alerts = self.due_alerts(sc['ref'])
        self.assertTrue(alerts, '到点开不了工要提醒主人')
        self.assertIn('gone-model', alerts[0], alerts); self.assertIn('不在当前清单', alerts[0], alerts)
        self.assertIn('/agents default', alerts[0], alerts)
        self.assertNotIn('没有主负责人', alerts[0], alerts)
        self.assertEqual(self.due_alerts(sc['ref']), [], '同一原因不刷屏')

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
        self.assertTrue(c('proj:proj:p2p:oc_p', 'approve', 'proj'), '5.0：没有项目经理会话了，proj: 开头的会话键不在链上')
        self.assertTrue(c('proj:other:p2p:oc_p', 'pause', 'other'))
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

    def test_member_task_cannot_touch_schedules(self):
        """5.0：定时任务只有主人私聊这条链上的主控能开关（项目经理那一轮没有了）；成员在自己的任务里交 sched 当场退回，状态不动。"""
        ref = self.made()
        sc = self.b.sch.by_ref(ref); sc['status'] = 'paused'; self.b.sch.save(sc)
        t = self.e.wake_lead()
        self.b.grant(os.getpid(), {'task': t['id']}); self.addCleanup(self.b.ungrant, os.getpid())
        for do in ('approve', 'list'):
            self.run_cmd(['sched', '--do', do, '--ref', ref])
            r = self.receipts()[-1]
            self.assertFalse(r['ok'], r); self.assertIn('sched', r['error'])
        self.assertEqual(self.b.sch.by_ref(ref)['status'], 'paused')

    def test_lists_without_owner(self):
        """#101：主控自己能列出清单（带连续失败、验证命令），不用请主人发 /schedule；群里看不到。"""
        ref = self.made()
        sc = self.b.sch.by_ref(ref); sc['fails'] = 2; self.b.sch.save(sc)
        self.turns([('清单', [(['sched', '--do', 'list'], '')])])
        self.say('定时任务都有哪些')
        r = self.receipts()[-1]
        self.assertTrue(r['ok'], r); self.assertIn(ref, r['msg']); self.assertIn('连续失败 2 次', r['msg'])
        self.turns([('好', [(['sched', '--do', 'list'], '')])])
        self.say('有哪些定时任务', sender=A.MATE, chat='oc_g', chat_type='group')
        r = self.receipts()[-1]
        self.assertFalse(r['ok'], r); self.assertNotIn(ref, json.dumps(r, ensure_ascii=False), '群里的同事看不到主人的定时任务')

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
        self.assertIn(ref, r); self.assertNotIn('tasks.py sched', r)
        self.assertIn('停用（之后不会再运行；历史还在）', r); self.assertNotIn('删除', r)
        r = self.b.task_command(self.e.ev('/schedule 删 ' + ref))
        self.assertIn('看不懂“删”', r); self.assertIn('pause、resume、stop', r)
        self.assertNotIn('tasks.py sched', r)

    def test_schedule_action_without_ref_returns_usage_not_the_list(self):
        """/schedule pause 漏写编号：回用法，不把全部定时任务清单贴出来；裸 /schedule 仍是有意设计的清单。"""
        ref = self.made()
        for verb in ('pause', 'resume', 'stop', 'approve'):
            with self.subTest(verb=verb):
                r = self.b.task_command(self.e.ev('/schedule ' + verb, chat='oc_g', chat_type='group'))
                self.assertIn('你能发：', r)
                self.assertNotIn(ref, r)
        r = self.b.task_command(self.e.ev('/schedule', chat='oc_p', chat_type='p2p'))
        self.assertIn(ref, r, '裸 /schedule 照 #97 回清单和用法')


OC_HANDOFF = ('转了', [(['handoff', '--project', 'proj', '--title', '处理定时任务'], '处理定时任务')])


class Hooks(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self)
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'schedule': 'proj#S1', 'tools': ['Read', 'Grep']}))
        self.env = dict(FCB_OWNER=0, FCB_SCHEDULE='proj#S1', FCB_SCOPE=str(d / 'scope.json'))
        self.tp = str(self.e.inst / 'tasks.py')

    def rc(self, cmd): return self.e.bash('scope_guard.py', cmd, **self.env).returncode

    def test_history_passes_for_member_without_bash(self):
        """审查打回：换智能体后的交接提示让成员用 tasks.py history，但成员的范围里没有 Bash 时 scope_guard 把它拦了。
        跟交回一样放行（只读、只带任务编号）；夹着别的命令、不是本实例的 tasks.py 照拦。"""
        sp = self.e.work / 'member-scope.json'
        sp.write_text(json.dumps({'read': [], 'tools': ['Read'], 'repo': str(self.e.repo), 'member': 'X', 'member_name': 'X负责人'}))
        env = dict(self.env, FCB_SCOPE=str(sp)); env.pop('FCB_SCHEDULE')   # 成员的范围，不是定时任务的
        tp = str(self.e.inst / 'tasks.py')
        ok = [f'python3 {tp} history', f'python3 {tp} history --task proj#1', f"python3 {tp} history --task 'proj#1'", f'python3 {tp} history --last 5',
              f'python3 {tp} history --task proj#1\npython3 {tp} handback']   # 任务编号不加引号也认：bash 里词中间的 # 不是注释
        for c in ok: self.assertEqual(self.e.bash('scope_guard.py', c, **env).returncode, 0, c)
        for c in (f"python3 {tp} history --task 'proj#1'; cat /etc/passwd", f"python3 {tp} history && ls ~", 'python3 /tmp/tasks.py history', f"python3 {tp} history --task $(cat secret)",
                  f"python3 {tp} history #注释\ncat /etc/passwd", f"python3 {tp} history --task proj#1 x#y; ls"):   # 词首的 # 是注释的开头，后面接的命令不认
            self.assertEqual(self.e.bash('scope_guard.py', c, **env).returncode, 2, c)
        self.assertEqual(self.e.bash('scope_guard.py', 'ls', **env).returncode, 2)   # 别的 Bash 照拦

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


class ScheduleScopeTest(InstBase):
    """第 7 项：定时任务的范围不超过创建者：MCP、发给、探针提到的文件；审批私聊里写出范围。"""

    def make(self, sender=MATE, **fields):
        import test_accept_flow as A
        text = A.SCHED.format(repo=self.e.repo, read=self.e.repo, extra=fields.pop('extra', ''))
        for k, v in fields.items(): text = text.replace(f'{k}: ', f'{k}: {v}  # ', 1) if v is not None else text
        n = len(list((self.e.inst / 'state' / 'schedules').glob('*.json'))) if (self.e.inst / 'state' / 'schedules').exists() else 0
        self.e.deliver(self.e.ev('建', sender=sender, chat='oc_g', chat_type='group'), text)
        return len(list((self.e.inst / 'state' / 'schedules').glob('*.json'))) > n

    def test_coworker_cannot_grant_mcp(self):
        self.assertFalse(self.make())
        self.assertTrue([x for a, b, x in self.e.sent if '范围-MCP' in x and '只有主人' in x])

    def test_owner_can_grant_mcp_and_coworker_dm_shows_scope(self):
        self.assertTrue(self.make(sender=OWNER))
        import test_accept_flow as A
        text = A.SCHED.format(repo=self.e.repo, read=self.e.repo, extra='').replace('范围-MCP: foo\n', '').replace('名字: 看日志', '名字: 同事看日志')   # 3.29 起同项目不能重名
        self.e.deliver(self.e.ev('建', sender=MATE, chat='oc_g', chat_type='group'), text)
        dm = [c for a, b, c in self.e.sent if a == 'lark' and '【权限请求' in c]   # 4.1：同事建的定时任务走权限请求
        self.assertTrue(dm); self.assertIn('范围-读', dm[-1]); self.assertIn('范围-工具', dm[-1])

    def test_schedule_approve_uses_the_perm_decision_once(self):
        """/schedule approve 不另批一套：有待批 pN 时走 perms 的唯一决定入口；/allow 再办不重复，/perms 也不再挂它。"""
        import test_accept_flow as A
        text = A.SCHED.format(repo=self.e.repo, read=self.e.repo, extra='').replace('范围-MCP: foo\n', '').replace('名字: 看日志', '名字: 批准入口')
        self.e.deliver(self.e.ev('建', sender=MATE, chat='oc_g', chat_type='group'), text)
        row = max((self.e.inst / 'state' / 'schedules').glob('*.json'), key=lambda p: int(p.stem))
        sc = json.loads(row.read_text())
        tk, P = self.t._me(), self.t._mod('perms')
        x = P.waiting_for(tk, ('sched', 'schedupd'), sc['ref'])
        self.assertIsNotNone(x); pid = x['id']
        shown = '\n'.join(c for a, b, c in self.e.sent if '批准入口' in c)
        receipt = shown[shown.rindex('定时任务 proj#S1'):]   # 同事那张回执；主人那张权限请求里本来就该写 /allow pN
        self.assertIn('已请主人批准', receipt); self.assertNotIn('/allow', receipt); self.assertNotIn('/schedule approve', receipt)
        with P._lock(tk):   # 超时挂起也还是同一条请求：/schedule approve 不能绕开它直接批
            d = P.load(tk)
            for y in d['reqs']:
                if y['id'] == pid: y['ts'] -= 10 ** 6
            P.save(tk, d)
        self.e.b.perm_tick()
        self.assertEqual(P.get(tk, pid)['status'], 'expired')
        r = self.e.b.task_command(self.e.ev(f"/schedule approve {sc['ref']}"))
        self.assertIn('已启用', r)
        self.assertEqual(P.get(tk, pid)['status'], 'allowed')
        self.assertEqual(self.e.b.sch.by_ref(sc['ref'])['status'], 'active')
        self.assertIsNone(P.waiting_for(tk, ('sched', 'schedupd'), sc['ref']))
        again = self.e.b.perm_command(self.e.ev(f'/allow {pid}'), f'/allow {pid}', True)
        self.assertIn('不用再办', again)
        self.assertNotIn(pid + ' 等', P.list_text(tk))

    def test_allow_then_schedule_approve_does_not_execute_twice(self):
        """反过来先 /allow：/schedule approve 看到请求已有终态，不会再执行一遍executor。"""
        import test_accept_flow as A
        text = A.SCHED.format(repo=self.e.repo, read=self.e.repo, extra='').replace('范围-MCP: foo\n', '').replace('名字: 看日志', '名字: 先允许')
        self.e.deliver(self.e.ev('建', sender=MATE, chat='oc_g', chat_type='group'), text)
        row = max((self.e.inst / 'state' / 'schedules').glob('*.json'), key=lambda p: int(p.stem))
        sc = json.loads(row.read_text())
        tk, P = self.t._me(), self.t._mod('perms')
        x = P.waiting_for(tk, 'sched', sc['ref'])
        self.assertIsNotNone(x)
        self.assertIn('已启用', self.e.b.perm_command(self.e.ev(f"/allow {x['id']}"), f"/allow {x['id']}", True))
        r = self.e.b.task_command(self.e.ev(f"/schedule approve {sc['ref']}"))
        self.assertIn('已启用', r)
        self.assertEqual(P.get(tk, x['id'])['status'], 'allowed')

    def _mate_schedule_perm(self, name):
        import test_accept_flow as A
        text = A.SCHED.format(repo=self.e.repo, read=self.e.repo, extra='').replace('范围-MCP: foo\n', '').replace('名字: 看日志', f'名字: {name}')
        self.e.deliver(self.e.ev('建', sender=MATE, chat='oc_g', chat_type='group'), text)
        row = max((self.e.inst / 'state' / 'schedules').glob('*.json'), key=lambda p: int(p.stem))
        sc = json.loads(row.read_text())
        tk, P = self.t._me(), self.t._mod('perms')
        x = P.waiting_for(tk, ('sched', 'schedupd'), sc['ref'])
        self.assertIsNotNone(x)
        return sc['ref'], x['id'], tk, P

    def test_schedule_approve_fails_closed_when_perm_read_fails(self):
        """权限请求读不出来时 /schedule approve 不放行：按还在等批处理，状态和请求都不动，原因进决策日志。"""
        ref, pid, tk, P = self._mate_schedule_perm('权限读失败')
        real_mod = tk._mod
        def broken_mod(name):
            if name == 'perms': raise RuntimeError('perms store broken')
            return real_mod(name)
        calls = []
        tk._mod = broken_mod
        try:
            ok, msg = self.e.b.sch.command(tk, 'approve', ref, True, {'key': 'owner'}, perm_decide=lambda x: calls.append(x) or '批了')
        finally:
            tk._mod = real_mod
        self.assertFalse(ok)
        self.assertIn('先按还在等主人批准处理', msg); self.assertIn('perms store broken', msg)
        self.assertEqual(calls, [])
        self.assertEqual(self.e.b.sch.by_ref(ref)['status'], 'proposed')
        self.assertEqual(P.get(tk, pid)['status'], 'pending')
        self.assertTrue(any(d['kind'] == '定时权限请求读失败' and d.get('schedule') == ref and 'perms store broken' in d.get('why', '')
                            for d in self.e.decisions()), self.e.decisions())

    def test_expired_schedule_perm_is_still_the_entry_schedule_approve_uses(self):
        """超时挂起不算不用批：/schedule approve 仍转定同一个 pN，批完账本和定时任务只动一次。"""
        ref, pid, tk, P = self._mate_schedule_perm('超时补批')
        with P._lock(tk):
            d = P.load(tk)
            for x in d['reqs']:
                if x['id'] == pid: x['ts'] -= 10 ** 6
            P.save(tk, d)
        self.e.b.perm_tick()
        self.assertEqual(P.get(tk, pid)['status'], 'expired')
        r = self.e.b.task_command(self.e.ev(f'/schedule approve {ref}'))
        self.assertIn('已启用', r)
        self.assertEqual(P.get(tk, pid)['status'], 'allowed')
        self.assertIsNone(P.waiting_for(tk, ('sched', 'schedupd'), ref))

    def test_proposed_schedule_resume_cannot_bypass_and_stopped_allow_closes_perm(self):
        """等批的定时任务：pause 后 resume 不能绕过 /allow；等批时被 stop，再 /allow 只关掉 pN，不把它启动。"""
        ref, pid, tk, P = self._mate_schedule_perm('等批开关')
        self.e.b.task_command(self.e.ev(f'/schedule pause {ref}'))
        r = self.e.b.task_command(self.e.ev(f'/schedule resume {ref}'))
        self.assertIn('还在等你批', r); self.assertIn(f'/allow {pid}', r); self.assertNotIn('/deny', r)
        self.assertNotEqual(self.e.b.sch.by_ref(ref)['status'], 'active')
        ref, pid, tk, P = self._mate_schedule_perm('等批停用')
        self.e.b.task_command(self.e.ev(f'/schedule stop {ref}'))
        self.assertEqual(self.e.b.sch.by_ref(ref)['status'], 'stopped')
        r = self.e.b.perm_command(self.e.ev(f'/allow {pid}'), f'/allow {pid}', True)
        self.assertIn('已经停掉了，这条不用再批', r)
        self.assertEqual(P.get(tk, pid)['status'], 'allowed')
        self.assertEqual(self.e.b.sch.by_ref(ref)['status'], 'stopped')
        self.assertIsNone(P.waiting_for(tk, ('sched', 'schedupd'), ref))

    def test_bad_target_and_probe_outside_scope_rejected(self):
        import test_accept_flow as A
        base = A.SCHED.format(repo=self.e.repo, read=self.e.repo, extra='').replace('范围-MCP: foo\n', '')
        self.e.deliver(self.e.ev('建', sender=OWNER), base.replace('发给: 主控', '发给: 随便谁'))
        self.assertTrue([x for a, b, x in self.e.sent if '不是能投递的目标' in x])
        key = self.e.home / '.ssh'; key.mkdir(parents=True, exist_ok=True); (key / 'id').write_text('KEY')
        self.e.deliver(self.e.ev('建', sender=OWNER), base.replace('任务书:', f'探针: cat {key}/id\n任务书:'))
        self.assertTrue([x for a, b, x in self.e.sent if '不在仓库或范围-读里' in x])
        d = self.e.inst / 'state' / 'schedules' / '7'; d.mkdir(parents=True)
        (d / 'scope.json').write_text(json.dumps({'read': [str(self.e.repo)]}))
        box = self.t.probe_box(str(d / 'scope.json'), str(self.e.repo), [str(key / 'id')])
        self.assertNotIn(str(key / 'id'), box or [], '探针沙箱不放回范围外的文件')


class ScheduleTickTest(V2Base):
    """第 10 项：tick 跑探针期间主人暂停、停掉，tick 收尾不能把状态写回去；定时任务的到点处理不挡任务线程。"""

    def setUp(self):
        super().setUp()
        (self.e.work / 'secret' / 'k').write_text('SEEN-A')

    def test_stop_during_probe_is_kept(self):
        sc = ProbeTest.make(self)
        sch, orig = self.e.b.sch, self.e.b.sch.probe

        def probe(tk, x, alerts, now):   # 探针跑的这段时间里，主人发了 /schedule stop
            sch.command(tk, 'stop', x['ref'], True)
            return orig(tk, x, alerts, now)
        sch.probe = probe
        self.e.tick()
        cur = json.loads((self.e.inst / 'state' / 'schedules' / f"{sc['id']}.json").read_text())
        self.assertEqual(cur['status'], 'stopped', '主人停掉的不能被 tick 写回“在跑”或“跑完了”')
        self.assertEqual([x for x in self.e.t.all_tasks() if x.get('schedule')], [], '停掉了就不开运行')

    def test_slow_tick_does_not_block(self):
        b, calls = self.e.b, []
        os.makedirs(b.sch.DIR, exist_ok=True); (Path(b.sch.DIR) / '1.json').write_text('{}')   # 没有定时文件时 tick 按设计直接不走；这条测的是有定时时慢探针不挡线程
        b.CFG.setdefault('schedules', {})['tick_wait_s'] = 0.2
        b.sch.tick = lambda tk, upgrading=False: (calls.append(1), time.sleep(2), [])[-1]
        t0 = time.time(); b.schedules_tick(); b.schedules_tick()
        self.assertLess(time.time() - t0, 1.5, '慢的探针挡住了任务线程')
        self.assertEqual(len(calls), 1, '上一拍没做完，这一拍跳过')
        self.assertTrue(b.SCH_BUSY.acquire(timeout=5)); b.SCH_BUSY.release()


class MaxRunTest(unittest.TestCase):
    """第 11 项：schedules.max_run_min 从 started 算，续跑的轮次加起来也不能超。"""

    def test_total_time_counts_from_started(self):
        e = Inst(self, cfg_patch=lambda c: c.setdefault('schedules', {}).update(max_run_min=30))
        now = time.time()
        x = e.task(schedule='proj#S1', thing='定时-proj#S1', started=now - 31 * 60, launched=now - 5 * 60, unit='yb-test-unit')
        y = e.task(schedule='proj#S2', thing='定时-proj#S2', started=now - 10 * 60, launched=now - 5 * 60, unit='yb-test-unit2')
        e.tick()
        self.assertEqual(e.t.load(x['id'])['status'], 'failed', '这一轮才 5 分钟，但从开工起已经 31 分钟')
        self.assertEqual(e.t.load(y['id'])['status'], 'running')


class PrivateRegexScopeTest(unittest.TestCase):
    """第 6 项：私密路径用正则写时，建定时任务也要比对；同事不能把 <仓库>/.p…e 这种正则私密目录写进范围-读。"""

    def test_coworker_cannot_read_regex_private(self):
        from test_sandbox import PV, PV_RE
        e = Inst(self, cfg_patch=lambda c: c['private']['paths'].append(PV_RE))
        (e.repo / PV).mkdir()
        f = {'仓库': str(e.repo), '时间表': '每 30 分钟', '范围-读': str(e.repo / PV), '发给': '主控', '任务书': 'x'}
        ok, msg = e.b.sch.create(e.t._me(), dict(f), {'owner': False, 'private': False, 'name': '同事甲', 'origin': {}})
        self.assertFalse(ok, msg); self.assertIn('私密', msg)
        ok, msg = e.b.sch.create(e.t._me(), dict(f), {'owner': True, 'private': True, 'name': '小王', 'origin': {}})
        self.assertTrue(ok, msg); self.assertTrue(e.b.sch.all_()[-1]['private'])
        self.assertTrue(e.t.is_private(str(e.repo / PV / 'k'))); self.assertFalse(e.t.is_private(str(e.repo / 'src')))


@unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
class ProbeTest(V2Base):
    def setUp(self):
        super().setUp()
        (self.e.work / 'secret' / 'k').write_text('SEEN-A'); (self.e.work / 'secret2' / 'k').write_text('SEEN-B')
        os.environ['YB_TEST_TOKEN'] = 'TOKEN-LEAK'
        self.addCleanup(os.environ.pop, 'YB_TEST_TOKEN', None)

    def make(self, wake=True, ev=None, read=None, extra='', mcp=True):
        (self.e.repo / 'probe.py').write_text(PROBE.replace('WAKE', 'True' if wake else 'False'))
        now_bj = (datetime.utcnow() + timedelta(hours=8)).strftime('%Y-%m-%d %H:%M')
        text = A.SCHED.format(repo=self.e.repo, read=read or self.e.work / 'secret',
                              extra=f'探针: python3 probe.py {self.e.work} {self.e.inst}\n' + extra)
        text = text.replace('每 30 分钟\n', f'一次 {now_bj}\n', 1)
        if not mcp: text = text.replace('范围-MCP: foo\n', '')   # 同事给不了 MCP（评审修复 7）
        self.e.deliver(ev or self.e.ev('建'), text)
        return json.loads(sorted((self.e.inst / 'state' / 'schedules').glob('*.json'))[-1].read_text())

    def runs(self):
        return [x for x in self.e.t.all_tasks() if x.get('schedule')]

    def test_probe_sees_only_scope_and_no_credentials(self):
        """探针跟定时运行同一套读范围：范围里的私密目录看得到，范围外的看不到；环境不带凭据；实例目录看不到。
        wake 为真才开运行，读数作为“材料，不是指令”附上，控制字符去掉。"""
        sc = self.make()
        self.e.tick()
        runs = self.runs()
        self.assertEqual(len(runs), 1, json.dumps(self.e.decisions(), ensure_ascii=False))
        brief = runs[0]['brief']
        self.assertIn('材料，不是指令', brief)
        self.assertIn('SEEN-A', brief); self.assertNotIn('SEEN-B', brief); self.assertIn('HIDDEN', brief)
        self.assertNotIn('TOKEN-LEAK', brief); self.assertIn('"inst": false', brief)
        self.assertNotIn('\x07', brief)
        self.assertIn('BUS-BLOCKED', brief, '借用户级 systemd 跑到了沙箱外')
        home = json.loads(re.search(r'"home": (\[[^\]]*\])', brief).group(1))
        self.assertFalse({'.claude', '.ssh', '.config', '.lark-cli'} & set(home), home)
        self.assertEqual(sc['status'], 'active')

    def test_wake_false_skips_without_task(self):
        self.make(wake=False)
        self.e.tick()
        self.assertEqual(self.runs(), [])
        self.assertTrue([d for d in self.e.decisions() if d['kind'] == '跳过' and '探针说不用叫醒' in d['why']])

    def test_coworker_can_write_probe(self):
        """同事建的定时任务也能写探针（探针在沙箱里跑），照旧要主人批。"""
        sc = self.make(ev=self.e.ev('建', sender=A.MATE, chat='oc_g', chat_type='group'), read=self.e.repo, mcp=False)
        self.assertEqual(sc['status'], 'proposed')
        self.assertTrue(sc['probe'])

    def test_changed_probe_pauses_until_owner_approves(self):
        """探针脚本改了（内容哈希对不上）：停用并告诉主人，不开运行；主人 /schedule approve 后按新内容记哈希。"""
        sc = self.make()
        with open(self.e.repo / 'probe.py', 'a') as f: f.write('\n# changed\n')
        self.e.tick()
        self.assertEqual(self.runs(), [])
        now = json.loads((self.e.inst / 'state' / 'schedules' / f"{sc['id']}.json").read_text())
        self.assertEqual(now['status'], 'paused')
        self.assertTrue([c for a, b, c in self.e.sent if a == 'lark' and '探针内容变了' in c])
        r = self.e.b.task_command(self.e.ev(f"/schedule approve {sc['ref']}"))
        self.assertIn('已启用', r)
        self.e.tick()
        self.assertEqual(len(self.runs()), 1)

    def test_bad_probe_alerts_after_three(self):
        """探针连续 3 次输出不是合法 JSON：告警一次，不叫醒智能体。"""
        sc = self.make()
        (self.e.repo / 'probe.py').write_text('print("not json")')
        self.e.b.task_command(self.e.ev(f"/schedule approve {sc['ref']}"))
        p = self.e.inst / 'state' / 'schedules' / f"{sc['id']}.json"
        for _ in range(3):
            x = json.loads(p.read_text()); x.update(next=time.time() - 5, status='active'); p.write_text(json.dumps(x))
            self.e.tick()
        self.assertEqual(self.runs(), [])
        self.assertEqual(len([c for a, b, c in self.e.sent if a == 'lark' and '探针连着 3 次没跑通' in c]), 1)

    def test_probe_frequency_wakes_between_heartbeats(self):
        """写了探针频率：探针按自己的频率跑，过线就开；时间表没到也开。"""
        later = (datetime.utcnow() + timedelta(hours=8, days=1)).strftime('%Y-%m-%d %H:%M')
        (self.e.repo / 'probe.py').write_text(PROBE.replace('WAKE', 'True'))
        text = A.SCHED.format(repo=self.e.repo, read=self.e.work / 'secret',
                              extra=f'探针: python3 probe.py {self.e.work} {self.e.inst}\n探针频率: 2 分钟\n')
        self.e.deliver(self.e.ev('建'), text.replace('每 30 分钟\n', f'一次 {later}\n', 1))
        self.e.tick()
        self.assertEqual(len(self.runs()), 1)



if __name__ == '__main__':
    unittest.main()


class ScheduleReadWidenTest(InstBase):
    """定时任务缺读权限：挂在带权限成员上的走成员加宽；独立/无归属定时任务走 schedread 审批，绝不动项目主负责人权限。"""

    def setUp(self):
        super().setUp()
        self.tk = self.t._me()
        self.M = self.t.members
        self.sch = self.t._mod('scheduler')
        self.P = self.t._mod('perms')
        self.lead = self.M.lead_of(self.tk, 'proj', str(self.e.repo))['name']

    def ctx(self):
        return {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None,
                'creator': {'owner': True, 'private': True, 'name': '小王'}}

    def make_member(self, name='定时员', tools='Read Grep Bash'):
        ok, msg = self.M.command(self.tk, 'member', {'do': 'add', 'name': name, 'repo': str(self.e.repo), 'intro': '测', 'objective': '测'}, self.ctx())
        self.assertTrue(ok, msg)
        ok, msg = self.M.command(self.tk, 'member', {'do': 'set', 'name': name, 'tools': tools}, self.ctx())
        self.assertTrue(ok, msg)
        return self.M.by_name(self.tk, name)

    def make_sched(self, member=None, tools='Read Grep Bash', name='看日志'):
        f = {'仓库': str(self.e.repo), '时间表': '每 30 分钟', '名字': name, '标题': '看一遍日志', '任务书': '读日志',
             '范围-工具': tools, '范围-读': '', '发给': '主控'}
        made = []
        ok, msg = self.sch.create(self.tk, f, owner_dm(self.e), made)
        self.assertTrue(ok, msg)
        sc = made[-1]
        if member: self.sch.patch(self.tk, sc['id'], member=member)
        return self.sch.by_ref(sc['ref'])

    def fire_task(self, sc):
        t = self.sch.fire(self.tk, self.sch.by_ref(sc['ref']))
        self.assertTrue(t, '定时任务要能起一轮')
        self.t.update(t['id'], status='running', turn=1, _force=True)
        return self.t.load(t['id'])

    def outside(self):
        p = self.e.home / 'outside-lib' / 'notes.md'
        p.parent.mkdir(parents=True, exist_ok=True); p.write_text('x\n', encoding='utf-8')
        return p

    def guard_read(self, scope, path, tid, sched=None, tool='Read', ti=None):
        env = self.e.clean_env(FCB_SCOPE=scope, FCB_TASK_ID=str(tid),
                               **({'FCB_SCHEDULE': sched} if sched else {}))
        data = {'hook_event_name': 'PreToolUse', 'tool_name': tool,
                'tool_input': ti or {'file_path': str(path)}, 'cwd': str(self.e.repo)}
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'scope_guard.py')],
                              input=json.dumps(data), capture_output=True, text=True, env=env,
                              cwd=str(self.e.repo), timeout=30)

    def guard_denied(self, tid):
        p = self.e.inst / 'state' / 'tasks' / str(tid) / 'outbox.jsonl'
        return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()]

    def reqs(self, typ):
        return [x for x in self.P.load(self.tk)['reqs'] if (x.get('exec') or {}).get('type') == typ]

    def scope_read(self, p):
        return json.loads(Path(p).read_text(encoding='utf-8')).get('read') or []

    def set_lead_powerful(self):
        perms = {'read': [], 'tools': ['Read', 'Grep', 'Bash'], 'mcp': [], 'devices': ['testbox'], 'actions': ['note'], 'to': '主控'}
        self.M.patch(self.tk, self.lead, perms=perms, approved={'read': [], 'mcp': [], 'devices': ['testbox'], 'actions': ['note'],
                                                               'agent': 'claude', 'by': '测', 'at': 1})
        return perms

    def test_attached_member_schedule_denies_with_command_then_auto_widens_on_approval(self):
        """挂在带权限成员上的定时任务：读项目外被拦给 member --do set 命令并记 guard_denied；blocked 自动提成员加宽、waiting；
        批准后成员权限更新、本轮冻结范围放大、恢复 approved，下次 refresh_at_fire 带新读权限。"""
        import shlex
        m = self.make_member()
        sc = self.make_sched(member=m['name'])
        t = self.fire_task(sc)
        frozen = json.loads(Path(t['scope']).read_text(encoding='utf-8'))
        self.assertEqual((frozen.get('member'), frozen.get('repo')), (m['name'], str(self.e.repo)))
        scope = t['scope']
        self.M.perm_round_start(self.tk, t['id'])
        out = self.outside()
        r = self.guard_read(scope, out, t['id'], sched=sc['ref'])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('member --do set --name ' + shlex.quote(m['name']), r.stderr)
        self.assertEqual([(x.get('op'), x.get('path')) for x in self.guard_denied(t['id'])], [('guard_denied', str(out))])
        self.t._outbox_do(self.t.load(t['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], {'verdict': 'blocked'}))
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'waiting'); self.assertTrue(t.get('hold') and t.get('perm_auto'))
        xs = self.reqs('member')
        self.assertEqual(len(xs), 1)
        pid = xs[0]['id']
        self.assertIn('outside-lib/notes.md', '\n'.join(xs[0].get('lines') or []))
        self.assertNotIn(str(out), self.M.by_name(self.tk, m['name'])['perms']['read'], '没批之前不能加权限')
        msg = self.e.b.perm_decide(pid, 'once')
        self.assertIn('批', msg)
        m2 = self.M.by_name(self.tk, m['name'])
        self.assertIn(str(out), m2['perms']['read'])
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn(str(out), self.scope_read(t['scope']), '本轮冻结范围要放大')
        self.sch.refresh_at_fire(self.tk, self.sch.by_ref(sc['ref']))
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        self.assertIn(str(out), self.scope_read(sp), '下次触发按成员新权限重算范围')
        self.assertEqual(json.loads(sp.read_text(encoding='utf-8')).get('member'), m['name'])

    def test_attached_member_schedule_denial_fails_once_and_second_blocked_does_not_reapply(self):
        """成员加宽被拒：任务 failed、成员权限不变；同一任务第二次 blocked 不重复申请。"""
        m = self.make_member()
        sc = self.make_sched(member=m['name'], name='拒绝测试')
        t = self.fire_task(sc)
        scope = t['scope']
        out = self.outside()
        self.M.perm_round_start(self.tk, t['id'])
        self.guard_read(scope, out, t['id'], sched=sc['ref'])
        self.t._outbox_do(self.t.load(t['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], {'verdict': 'blocked'}))
        xs = self.reqs('member'); pid = xs[0]['id']
        self.e.b.perm_decide(pid, 'deny')
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'failed')
        self.assertNotIn(str(out), self.M.by_name(self.tk, m['name'])['perms']['read'])
        self.t.update(t['id'], status='running', _force=True)
        self.t._outbox_do(self.t.load(t['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertFalse(self.M.perm_auto_widen(self.tk, t['id'], {'verdict': 'blocked'}))
        self.assertEqual(len(self.reqs('member')), 1)

    def test_independent_schedule_denies_without_member_command_and_schedread_approval_widens_both_scopes(self):
        """独立/无归属定时任务：被拦记 guard_denied、不给 member --do set；blocked 提 schedread、绝不动项目主负责人权限；
        批准后 schedules/<sid>/scope.json 和本轮冻结范围都加上该路径并恢复 approved。"""
        perms0 = self.set_lead_powerful()
        sc = self.make_sched(name='独立定时')
        t = self.fire_task(sc)
        self.assertEqual((t.get('member'), t.get('scope_member')), (self.lead, ''))
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        self.assertNotIn('member', json.loads(sp.read_text(encoding='utf-8')))
        scope = t['scope']
        self.M.perm_round_start(self.tk, t['id'])
        out = self.outside()
        r = self.guard_read(scope, out, t['id'], sched=sc['ref'])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn('member --do set', r.stderr)
        self.assertEqual([x.get('path') for x in self.guard_denied(t['id'])], [str(out)])
        self.assertFalse(self.M.perm_auto_widen(self.tk, t['id'], {'verdict': 'blocked'}))
        # 真实流程里 outbox 由服务入账，手工补记后应走 schedread
        self.t._outbox_do(self.t.load(t['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], {'verdict': 'blocked'}))
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'waiting'); self.assertTrue(t.get('hold') and t.get('perm_auto'))
        xs = self.reqs('schedread'); self.assertEqual(len(xs), 1)
        x = xs[0]; self.assertEqual(x['exec']['spec']['read'], [os.path.realpath(str(out))])
        self.assertNotIn(str(out), self.scope_read(sp), '没批之前不改定时任务范围')
        self.assertNotIn(str(out), self.scope_read(t['scope']), '没批之前不改本轮冻结范围')
        self.assertEqual(self.M.by_name(self.tk, self.lead)['perms'], perms0, '绝不能改项目主负责人权限')
        msg = self.e.b.perm_decide(x['id'], 'once')
        self.assertIn('批', msg)
        self.assertIn(str(out), self.scope_read(sp))
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn(str(out), self.scope_read(t['scope']))
        self.assertEqual(self.M.by_name(self.tk, self.lead)['perms'], perms0)
        notes = [i for i in self.t.inbox_items(t['id']) if i.get('cls') == self.t.RECOVERY_CLS and '已批' in str(i.get('text'))]
        self.assertTrue(notes, self.t.inbox_items(t['id']))

    def test_independent_schedule_deny_stop_and_forbidden_paths(self):
        """拒绝/停用绝不改范围文件；凭据、实例目录过滤不申请。"""
        self.set_lead_powerful()
        sc = self.make_sched(name='拒绝定时')
        t = self.fire_task(sc)
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        before = sp.read_text(encoding='utf-8')
        out = self.outside()
        self.t._outbox_do(self.t.load(t['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], {'verdict': 'blocked'}))
        x = self.reqs('schedread')[-1]
        self.e.b.perm_decide(x['id'], 'deny')
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'failed')
        ev = self.t.events(t['id'])[-1]
        self.assertEqual(ev['kind'], 'failed'); self.assertIn(x['id'], ev['text']); self.assertIn('拒绝', ev['text'])
        self.assertEqual(sp.read_text(encoding='utf-8'), before)
        # 已停用后批准：失败关闭，不改范围文件
        sc2 = self.make_sched(name='停用定时')
        t2 = self.fire_task(sc2)
        sp2 = self.e.inst / 'state' / 'schedules' / str(sc2['id']) / 'scope.json'
        before2 = sp2.read_text(encoding='utf-8')
        self.t._outbox_do(self.t.load(t2['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertTrue(self.M.perm_auto_widen(self.tk, t2['id'], {'verdict': 'blocked'}))
        x2 = self.reqs('schedread')[-1]
        self.sch.stop_schedule(self.tk, sc2['id'], by='主人', why='测')
        self.e.b.perm_decide(x2['id'], 'once')
        self.assertEqual(sp2.read_text(encoding='utf-8'), before2)
        self.assertEqual(self.t.load(t2['id'])['status'], 'failed')
        # 只有实例目录这类不能申请的路径：不申请
        sc3 = self.make_sched(name='过滤定时')
        t3 = self.fire_task(sc3)
        self.t._outbox_do(self.t.load(t3['id']), {'op': 'guard_denied', 'path': str(self.e.inst / 'config.json')})
        n = len(self.reqs('schedread'))
        self.assertFalse(self.M.perm_auto_widen(self.tk, t3['id'], {'verdict': 'blocked'}))
        self.assertEqual(len(self.reqs('schedread')), n, '凭据、实例目录这类路径不申请')
        # 混合路径时只申请能给的
        sc4 = self.make_sched(name='混合定时')
        t4 = self.fire_task(sc4)
        self.t._outbox_do(self.t.load(t4['id']), {'op': 'guard_denied', 'path': str(self.e.inst / 'config.json')})
        self.t._outbox_do(self.t.load(t4['id']), {'op': 'guard_denied', 'path': str(out)})
        self.assertTrue(self.M.perm_auto_widen(self.tk, t4['id'], {'verdict': 'blocked'}))
        x4 = self.reqs('schedread')[-1]
        self.assertEqual(x4['exec']['spec']['read'], [os.path.realpath(str(out))])

    def test_independent_schedule_cannot_impersonate_report_member(self):
        """独立定时任务调 task_cmd member --do set 冒充项目主负责人被拒，权限不变。"""
        perms0 = self.set_lead_powerful()
        sc = self.make_sched(name='冒充测试')
        t = self.fire_task(sc)
        rec = self.e.b.task_cmd({'task': t['id'], 'type': 'task'}, 'member', {'do': 'set', 'name': self.lead, 'tools': 'Read Bash'})
        self.assertIn('err', rec)
        self.assertIn('独立定时任务', rec['err'])
        self.assertEqual(self.M.by_name(self.tk, self.lead)['perms'], perms0)

    def test_waiting_permission_schedule_run_does_not_accumulate_skips_or_alert(self):
        """等权限审批中的 waiting 定时运行连续 3 拍 _run：跳过但不累计 skips、不发卡住告警。"""
        sc = self.make_sched(name='等批跳过')
        t = self.fire_task(sc)
        self.t.update(t['id'], status='waiting', _force=True, perm_auto={'pid': 'p1', 'at': time.time()})
        cur = self.sch.by_ref(sc['ref']); cur['last_task'] = t['id']; self.sch.save(cur, self.tk)
        for i in range(3):
            alerts = []
            self.assertFalse(self.sch._run(self.tk, self.sch.by_ref(sc['ref']), time.time(), alerts))
            self.assertEqual(alerts, [], f'第 {i + 1} 拍不该发告警')
        now = self.sch.by_ref(sc['ref'])
        self.assertEqual(now.get('skips', 0), 0)
        self.assertTrue(any(d.get('kind') == '跳过' and '等权限审批' in str(d.get('why') or '') for d in self.e.decisions()))

    def test_scheduled_shell_read_boundary_blocks_and_records_without_member_command(self):
        """定时任务的 shell 读项目外路径也在钩子层按读边界拦下并记 guard_denied；独立任务不给 member 命令。"""
        self.set_lead_powerful()
        sc = self.make_sched(name='shell定时')
        t = self.fire_task(sc)
        scope = t['scope']
        self.M.perm_round_start(self.tk, t['id'])
        out = self.outside()
        r = self.guard_read(scope, out, t['id'], sched=sc['ref'], tool='Bash', ti={'command': f'cat {out}'})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn('member --do set', r.stderr)
        self.assertTrue(any(x.get('op') == 'guard_denied' and x.get('path') == str(out) for x in self.guard_denied(t['id'])))

    def assert_real_frozen(self, t, sc, member=''):
        """真实用户路径冻结的范围：create 写 repo，fire 之后仍没有手拼的 profile/enforce_read，成员归属按实际带上。"""
        frozen = json.loads(Path(t['scope']).read_text(encoding='utf-8'))
        self.assertEqual(frozen.get('repo'), str(self.e.repo))
        self.assertNotIn('profile', frozen)
        self.assertNotIn('enforce_read', frozen)
        self.assertEqual(frozen.get('member') or '', member)
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        self.assertEqual(json.loads(sp.read_text(encoding='utf-8')).get('repo'), str(self.e.repo))

    def test_old_schedule_scope_missing_repo_backfills_frozen_scope(self):
        """升级前旧格式 schedules/<sid>/scope.json 缺 repo：fire 冻结本轮范围时补上 repo，任务从非仓库 cwd 也能读项目主仓库文件。"""
        sc = self.make_sched(name='旧格式缺仓库')
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        obj = json.loads(sp.read_text(encoding='utf-8'))
        obj.pop('repo', None)
        sp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
        t = self.fire_task(sc)
        frozen = json.loads(Path(t['scope']).read_text(encoding='utf-8'))
        self.assertEqual(frozen.get('repo'), str(self.e.repo))
        self.assertEqual(json.loads(sp.read_text(encoding='utf-8')).get('repo'), str(self.e.repo))
        work = self.e.inst / 'work'; work.mkdir(exist_ok=True)
        repo_file = self.e.repo / 'a.txt'
        env = self.e.clean_env(FCB_SCOPE=t['scope'], FCB_TASK_ID=str(t['id']), FCB_SCHEDULE=sc['ref'])
        data = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                'tool_input': {'command': 'cat ' + shlex.quote(str(repo_file))}, 'cwd': str(work)}
        r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'scope_guard.py')], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(work), timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def structured_guard_matrix(self, t, sc, member=''):
        """真实冻结范围：项目外 Read/Grep/Bash cat 都 exit 2 并各写一条 outbox guard_denied；仓库内 Read/Grep 放行。"""
        self.M.perm_round_start(self.tk, t['id'])
        out = self.outside()
        scope = t['scope']
        outside_calls = [
            ('Read', {'file_path': str(out)}),
            ('Grep', {'pattern': 'x', 'path': str(out)}),
            ('Bash', {'command': 'cat ' + shlex.quote(str(out))}),
        ]
        for tool, ti in outside_calls:
            with self.subTest(tool=tool, where='outside'):
                r = self.guard_read(scope, out, t['id'], sched=sc['ref'], tool=tool, ti=ti)
                self.assertEqual(r.returncode, 2, (tool, r.stdout, r.stderr))
                if member:
                    self.assertIn('member --do set --name ' + shlex.quote(member), r.stderr)
                else:
                    self.assertNotIn('member --do set', r.stderr)
        self.assertEqual([x.get('path') for x in self.guard_denied(t['id']) if x.get('op') == 'guard_denied'], [str(out)] * 3)
        repo_file = self.e.repo / 'a.txt'
        for tool, ti in [('Read', {'file_path': str(repo_file)}), ('Grep', {'pattern': 'x', 'path': str(repo_file)})]:
            with self.subTest(tool=tool, where='repo'):
                r = self.guard_read(scope, repo_file, t['id'], sched=sc['ref'], tool=tool, ti=ti)
                self.assertEqual(r.returncode, 0, (tool, r.stdout, r.stderr))
        return out

    def blocked_handback(self, tid):
        """真的运行 tasks.py handback --verdict blocked，再取出这一轮交回的结局给服务收尾用。"""
        r = self.e.cli('handback', '--verdict', 'blocked', '--text', '读项目外文件被拦住了', FCB_TASK_ID=str(tid))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        hb = self.t.handback_take(tid)
        self.assertEqual((hb or {}).get('verdict'), 'blocked', hb)
        return hb

    def test_real_frozen_scope_independent_structured_reads_and_schedread_approve(self):
        """独立定时任务不手拼 profile：真实冻结范围下项目外 Read/Grep/Bash cat 都被读边界拦住并记 guard_denied，
        handback blocked 走 schedread 审批，批准后定时范围和本轮冻结范围放大、任务继续。"""
        perms0 = self.set_lead_powerful()
        sc = self.make_sched(name='真实独立批准')
        t = self.fire_task(sc)
        self.assert_real_frozen(t, sc)
        out = self.structured_guard_matrix(t, sc)
        self.assertEqual(self.t.outbox_drain(t['id']), 3)
        self.assertEqual({x.get('path') for x in self.t.load(t['id']).get('guard_denied') or []}, {str(out)})
        hb = self.blocked_handback(t['id'])
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], hb))
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'waiting'); self.assertTrue(t.get('hold') and t.get('perm_auto'))
        xs = self.reqs('schedread'); self.assertEqual(len(xs), 1)
        x = xs[0]; self.assertEqual(x['exec']['spec']['read'], [os.path.realpath(str(out))])
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        self.assertNotIn(str(out), self.scope_read(sp))
        self.assertNotIn(str(out), self.scope_read(t['scope']))
        self.assertEqual(self.M.by_name(self.tk, self.lead)['perms'], perms0, '绝不能改项目主负责人权限')
        msg = self.e.b.perm_decide(x['id'], 'once')
        self.assertIn('批', msg)
        self.assertIn(str(out), self.scope_read(sp))
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn(str(out), self.scope_read(t['scope']))
        self.assertEqual(self.M.by_name(self.tk, self.lead)['perms'], perms0)

    def test_real_frozen_scope_independent_handback_deny_fails(self):
        """独立定时任务项目外 Read 被拦、handback blocked 提 schedread，拒绝后任务失败且范围文件不变。"""
        self.set_lead_powerful()
        sc = self.make_sched(name='真实独立拒绝')
        t = self.fire_task(sc)
        self.assert_real_frozen(t, sc)
        self.M.perm_round_start(self.tk, t['id'])
        out = self.outside()
        r = self.guard_read(t['scope'], out, t['id'], sched=sc['ref'])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.t.outbox_drain(t['id']), 1)
        hb = self.blocked_handback(t['id'])
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], hb))
        x = self.reqs('schedread')[-1]
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        before = sp.read_text(encoding='utf-8')
        self.e.b.perm_decide(x['id'], 'deny')
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'failed')
        ev = self.t.events(t['id'])[-1]
        self.assertEqual(ev['kind'], 'failed'); self.assertIn(x['id'], ev['text']); self.assertIn('拒绝', ev['text'])
        self.assertEqual(sp.read_text(encoding='utf-8'), before)

    def test_real_frozen_scope_attached_member_structured_reads_and_widen_approve(self):
        """挂成员定时任务不手拼 profile：真实冻结范围下项目外 Read/Grep/Bash cat 都被拦并记 guard_denied，
        handback blocked 自动提成员加宽，批准后成员权限和两份范围放大、任务继续。"""
        m = self.make_member(name='真实定时员')
        sc = self.make_sched(member=m['name'], name='真实挂成员批准')
        t = self.fire_task(sc)
        self.assert_real_frozen(t, sc, member=m['name'])
        out = self.structured_guard_matrix(t, sc, member=m['name'])
        self.assertEqual(self.t.outbox_drain(t['id']), 3)
        hb = self.blocked_handback(t['id'])
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], hb))
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'waiting'); self.assertTrue(t.get('hold') and t.get('perm_auto'))
        xs = self.reqs('member'); self.assertEqual(len(xs), 1)
        pid = xs[0]['id']
        self.assertNotIn(str(out), self.M.by_name(self.tk, m['name'])['perms']['read'], '没批之前不能加权限')
        msg = self.e.b.perm_decide(pid, 'once')
        self.assertIn('批', msg)
        self.assertIn(str(out), self.M.by_name(self.tk, m['name'])['perms']['read'])
        t = self.t.load(t['id'])
        self.assertEqual((t['status'], t.get('hold')), ('approved', None))
        self.assertIn(str(out), self.scope_read(t['scope']), '本轮冻结范围要放大')
        self.sch.refresh_at_fire(self.tk, self.sch.by_ref(sc['ref']))
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        self.assertIn(str(out), self.scope_read(sp), '下次触发按成员新权限重算范围')
        self.assertEqual(json.loads(sp.read_text(encoding='utf-8')).get('member'), m['name'])

    def test_real_frozen_scope_attached_member_handback_deny_fails(self):
        """挂成员定时任务项目外 Read 被拦、handback blocked 提成员加宽，拒绝后任务失败、成员权限不变。"""
        m = self.make_member(name='真实拒绝员')
        sc = self.make_sched(member=m['name'], name='真实挂成员拒绝')
        t = self.fire_task(sc)
        self.assert_real_frozen(t, sc, member=m['name'])
        self.M.perm_round_start(self.tk, t['id'])
        out = self.outside()
        r = self.guard_read(t['scope'], out, t['id'], sched=sc['ref'])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('member --do set --name ' + shlex.quote(m['name']), r.stderr)
        self.assertEqual(self.t.outbox_drain(t['id']), 1)
        hb = self.blocked_handback(t['id'])
        self.assertTrue(self.M.perm_auto_widen(self.tk, t['id'], hb))
        xs = self.reqs('member'); self.assertEqual(len(xs), 1)
        self.e.b.perm_decide(xs[0]['id'], 'deny')
        t = self.t.load(t['id'])
        self.assertEqual(t['status'], 'failed')
        self.assertNotIn(str(out), self.M.by_name(self.tk, m['name'])['perms']['read'])

    def test_real_frozen_scope_scheduled_write_boundary(self):
        """定时任务真实冻结范围也受写边界管：写项目外路径 exit 2，写仓库内文件放行。"""
        sc = self.make_sched(name='真实写边界', tools='Read Grep Bash Write Edit')
        t = self.fire_task(sc)
        self.assert_real_frozen(t, sc)
        out = self.outside()
        r = self.guard_read(t['scope'], out, t['id'], sched=sc['ref'], tool='Write', ti={'file_path': str(out), 'content': 'x'})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('写边界', r.stderr)
        repo_file = self.e.repo / 'a.txt'
        r = self.guard_read(t['scope'], repo_file, t['id'], sched=sc['ref'], tool='Write', ti={'file_path': str(repo_file), 'content': 'x'})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_scheduled_keys_have_english_and_matching_placeholders(self):
        """新增定时权限文案英文不含汉字、占位符和中英一致。"""
        import importlib.util, re as _re
        spec = importlib.util.spec_from_file_location('yb_sched_i18n_test', str(Path(__file__).resolve().parents[1] / 'app' / 'i18n.py'))
        i18n = importlib.util.module_from_spec(spec); spec.loader.exec_module(i18n)
        cjk = _re.compile(r'[㐀-䶿一-鿿豈-﫿]')
        keys = [k for k in i18n.TEXT if k.startswith('schedread.') or k == 'schedule.unowned.member_write']
        self.assertTrue(keys)
        for k in keys:
            row = i18n.TEXT[k]
            self.assertFalse(cjk.search(row['en']), (k, row['en']))
            self.assertEqual(i18n._fields(row['zh']), i18n._fields(row['en']), k)

    def test_patch_member_logs_decision_when_scope_unreadable(self):
        """给定时任务挂成员时 scope.json 写坏了：patch 不抛异常、返回改后的记录、坏文件原文不动，并记一条说明读不了的决策日志。"""
        sc = self.make_sched(name='坏范围挂成员')
        sp = self.e.inst / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        broken = '{坏掉的 JSON'
        sp.write_text(broken, encoding='utf-8')
        n0 = len(self.e.decisions())
        cur = self.sch.patch(self.tk, sc['id'], member=self.lead)
        self.assertIsNotNone(cur)
        self.assertEqual(cur.get('member'), self.lead)
        self.assertEqual(self.sch.by_ref(sc['ref']).get('member'), self.lead)
        self.assertEqual(sp.read_text(encoding='utf-8'), broken, '坏掉的 scope.json 不能被覆写')
        logs = self.e.decisions()[n0:]
        hit = [d for d in logs if d.get('schedule') == sc['ref'] and '范围文件读不了' in str(d.get('why') or '')]
        self.assertEqual(len(hit), 1, json.dumps(logs, ensure_ascii=False))
        why = hit[0]['why']
        self.assertIn(sc['ref'], why)
        self.assertIn('JSONDecodeError', why)


class ShellBoundaryScopeTest(unittest.TestCase):
    """sec64：带 scope 但未配置范围-读的定时任务，也要有仓库读边界：agy/Devin 上不因 read 为空而静默降级为无边界 shell。"""

    def setUp(self):
        self.e = A.Inst(self); self.s = self.e.b.sch; self.tk = self.e.t._me()
        self.M = self.e.t.members

    def owner_dm(self):
        ev = self.e.ev('建个定时任务')
        return {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'chat_id': ev['chat_id'], 'chat_type': 'p2p', 'key': self.e.b.session_key(ev)}}

    def ctx(self):
        return {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None,
                'creator': {'owner': True, 'private': True, 'name': '小王'}}

    def test_schedule_without_read_gets_repo_boundary_for_agy_and_devin(self):
        A.vendor_fakes(self.e, ('agy', 'devin'))
        agents_cfg = {'agy': {'bin': str(self.e.bin / 'agy'), 'model': 'gemini-4-neon-medium', 'transport': 'stream-json', 'max_min': 60},
                      'devin': {'bin': str(self.e.bin / 'devin'), 'model': 'swe-2-1-max', 'max_min': 60}}
        cfg_path = self.e.inst / 'config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg.setdefault('tasks', {})['agents'] = agents_cfg
        cfg['tasks']['agents_order'] = ['claude', 'agy', 'devin']
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        self.e.t.T['agents'] = agents_cfg; self.e.t.T['agents_order'] = ['claude', 'agy', 'devin']
        for agent in ('agy', 'devin'):
            with self.subTest(agent=agent):
                name = '定时' + agent
                ok, msg = self.M.command(self.tk, 'member', dict(do='add', name=name, repo=str(self.e.repo), agent=agent, intro='测', objective='测'), self.ctx())
                self.assertTrue(ok, msg)
                ok, msg = self.M.command(self.tk, 'member', dict(do='set', name=name, tools='Read Bash'), self.ctx())
                self.assertTrue(ok, msg)
                made = []
                f = fields(self.e.repo, 名字='壳' + agent, **{'范围-工具': 'Read Bash', '范围-读': ''})
                ok, msg = self.s.create(self.tk, f, self.owner_dm(), made)
                self.assertTrue(ok, msg); sc = made[-1]
                self.s.patch(self.tk, sc['id'], member=name)
                self.s.refresh_at_fire(self.tk, self.s.by_ref(sc['ref']))
                sp = Path(self.e.inst) / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
                obj = json.loads(sp.read_text(encoding='utf-8'))
                self.assertIn(str(self.e.repo), obj.get('read') or [], '未配置范围-读时要补上项目仓库读边界')
                self.assertNotIn('profile', obj); self.assertNotIn('enforce_read', obj)
                self.assertTrue(self.e.t.agents.shell_boundary_scope(obj), f'{agent} 上的定时范围要启用 shell 边界')
                t = self.s.fire(self.tk, self.s.by_ref(sc['ref']))
                self.assertTrue(t, '定时任务要能起一轮')
                frozen = json.loads(Path(t['scope']).read_text(encoding='utf-8'))
                self.assertIn(str(self.e.repo), frozen.get('read') or [])
                self.assertTrue(self.e.t.agents.shell_boundary_scope(frozen))

    def test_old_schedule_scope_with_empty_read_is_backfilled_on_fire(self):
        made = []
        f = fields(self.e.repo, 名字='旧裸壳', **{'范围-工具': 'Read Bash', '范围-读': ''})
        ok, msg = self.s.create(self.tk, f, self.owner_dm(), made)
        self.assertTrue(ok, msg); sc = made[-1]
        sp = Path(self.e.inst) / 'state' / 'schedules' / str(sc['id']) / 'scope.json'
        obj = json.loads(sp.read_text(encoding='utf-8'))
        obj['read'] = []   # 模拟升级前存下的没有读边界的定时范围
        sp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
        t = self.s.fire(self.tk, self.s.by_ref(sc['ref']))
        self.assertTrue(t)
        frozen = json.loads(Path(t['scope']).read_text(encoding='utf-8'))
        self.assertIn(str(self.e.repo), frozen.get('read') or [])
        self.assertIn(str(self.e.repo), (json.loads(sp.read_text(encoding='utf-8')).get('read') or []))
