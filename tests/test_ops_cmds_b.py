"""办事走命令（docs/archive/plan-protocol.md 第 2 步 B、C 段，3.25）：方案、派活、定时、看板、交接、处理掉、不是我的、投递、诊断、清理。
命令经套接字交进这一轮的收件格（诊断、清理当场办），收尾时按字段办，不从文字里认。

Input:  test_ops_cmds.Harness 的临时实例；假 Claude 在一轮里真的跑 tasks.py 命令（子进程、走套接字）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json, os, subprocess, sys, time, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ops_cmds as OC
import test_accept_flow as A

BRIEF = "做\n已核实: 读过代码\n边界: 空、失败照旧\n验收: true\n交回: 输出"
PLAN_BODY = "先定底座\n任务:\n- 主 | src |\n- 评审 | | 主\n"


def plan(name='修', ver='2.2.0', body=PLAN_BODY, extra=()):
    return (['plan', '--name', name] + (['--version', ver] if ver else []) + list(extra), body)


def dispatch(repo, title='主', plan_='修', extra=(), brief=BRIEF):
    return (['dispatch', '--repo', str(repo), '--plan', plan_, '--title', title, '--files', 'src', '--role', '开发', '--verify', 'true', *extra], brief)


HANDOFF = ('转了', [(['handoff', '--project', 'proj', '--title', '处理事项'], '做')])


class LeadHarness(OC.Harness):
    """5.0：项目负责人是成员，在自己的任务里交命令（取代 4.x 的项目经理那一轮）。turns 的第二个参数是负责人这一轮依次交的 (话, [(参数, 标准输入)…])：
    主控那一轮交了 handoff 以后，负责人的一轮起来，命令从它的任务进程交（沿父进程认到它的任务，走套接字，同真任务一样）。"""
    def turns(self, ctrl, lead=()):
        super().turns(ctrl)
        e = self.e
        e.lead_script[:] = list(lead)
        def lead_step():
            while e.lead_script and e.lead_task():
                t = e.lead_task(); text, calls = (tuple(e.lead_script.pop(0)) + ([],))[:2]
                self.b.grant(os.getpid(), {'task': t['id']})
                try:
                    for a, s in calls: self.run_cmd(a, s)
                finally: self.b.ungrant(os.getpid())
                self.t.update(t['id'], status='done', posted=99); self.b.task_tick()
        e.lead_step = lead_step

    def waiting_lead(self):
        """登记方案、派负责人，负责人做到一半问要不要发版。"""
        self.e.meminfo(64, 60)
        self.turns([('转了', [(['handoff', '--project', 'proj', '--title', '处理事项'], '做')])], [(OC.PLAN, [plan(), dispatch(self.e.repo)])])
        self.say('开工'); self.e.tick()
        lead = [t for t in self.new() if t['title'] == '主'][-1]
        self.t.update(lead['id'], status='waiting'); self.t.event(lead['id'], 'question', '合并好了，要我发 2.2.0 吗？')
        self.outs.clear(); self.e.streams.clear()
        return lead, self.t.ref(lead)


class Fields(LeadHarness):
    def test_plan_and_dispatch_by_fields(self):
        """项目负责人在自己的任务里登记方案、派活，全用命令：版本、文件、验证、角色、画面都按参数。"""
        self.e.meminfo(64, 60)
        self.turns([HANDOFF], [('登记了', [plan(), dispatch(self.e.repo, extra=('--craft', '登录页的样子'))])])
        self.say('开工')
        self.assertTrue(all(r['ok'] for r in self.receipts()), self.receipts())
        p = self.b.team.plan_of('proj', '修')
        self.assertEqual((p['version'], p['items'], p['lead']), ('2.2.0', ['主', '评审'], '主'))
        t = self.by('主')
        self.assertEqual((t['files'], t['verify'], t['role'], t['plan'], t.get('craft'), t['brief']), (['src'], 'true', '开发', '修', '登录页的样子', BRIEF))

    def test_plan_field_line_in_body_bounced(self):
        """方案正文里单独写“版本:”：当场退回，叫它写成参数，不登记。"""
        self.turns([HANDOFF], [('好', [plan(ver='', body='版本: 9.9.9\n' + PLAN_BODY)])])
        self.say('开工')
        r = self.receipts()[-1]
        self.assertFalse(r['ok'], r); self.assertIn('--version', r['error'])
        self.assertIsNone(self.b.team.plan_of('proj', '修'))

    def test_plan_without_version_bounced_by_workflow(self):
        """没写 --version：内置工作流的检查照旧退回，回执指的是参数。"""
        self.turns([HANDOFF], [('登记了', [plan(ver='')]), ('[不回]', [])])
        self.say('开工')
        self.assertIsNone(self.b.team.plan_of('proj', '修'))
        self.assertTrue(any('--version' in r.get('error', '') for r in self.receipts()), self.receipts())   # 5.0：办不成当场回给负责人

    def test_brief_words_are_not_fields(self):
        """任务书里写着“模型: opus（主人指定）”“收口: 是”：只是任务书的字，不当参数。"""
        self.e.meminfo(64, 60)
        self.turns([HANDOFF], [('派了', [plan(), dispatch(self.e.repo, brief=BRIEF + '\n模型: opus（主人指定）\n收口: 是')])])
        self.say('开工')
        t = self.by('主')
        self.assertFalse(t.get('closing')); self.assertNotEqual(t['model'], 'opus'); self.assertIn('收口: 是', t['brief'])

    def test_batch_plan_and_dispatch(self):
        """batch 一次交方案和派活：JSON 里的字段跟参数同名。"""
        self.e.meminfo(64, 60)
        items = [{'op': 'plan', 'name': '修', 'version': '2.2.0', 'text': PLAN_BODY},
                 {'op': 'dispatch', 'repo': str(self.e.repo), 'plan': '修', 'title': '主', 'files': 'src', 'role': '开发', 'verify': 'true', 'text': BRIEF}]
        self.turns([HANDOFF], [('好', [(['batch'], json.dumps(items, ensure_ascii=False))])])
        self.say('开工')
        self.assertTrue(self.receipts()[-1]['ok'], self.receipts())
        self.assertEqual(self.by('主')['plan'], '修')

    def test_batch_stops_at_the_first_refusal_and_says_how_many_went(self):
        """5.0：负责人（成员）任务里的 batch 一条条办，遇到办不成的就停，回执写前面办了几条；--now 只有主人能用。"""
        self.e.meminfo(64, 60)
        items = [{'op': 'plan', 'name': '修', 'version': '2.2.0', 'text': PLAN_BODY},
                 {'op': 'dispatch', 'repo': str(self.e.repo), 'plan': '修', 'title': '主', 'files': 'src', 'role': '开发', 'verify': 'true', 'text': BRIEF, 'now': True}]
        self.turns([HANDOFF], [('好', [(['batch'], json.dumps(items, ensure_ascii=False))])])
        self.say('开工')
        r = self.receipts()[-1]; self.assertFalse(r['ok']); self.assertIn('前 1 条已办', r['error']); self.assertIn('--now', r['error'])
        self.assertTrue(self.b.team.plan_of('proj', '修')); self.assertEqual(self.new(), [])

    def test_batch_skillhub_refusal_is_a_top_level_error_and_stops_the_batch(self):
        """审查 7：任务里的 skillhub 写命令被拒不是一段成功的 wire，而是 batch 的顶层错误；后面的命令不再办。"""
        self.e.meminfo(64, 60)
        items = [{'op': 'plan', 'name': '先', 'version': '2.2.0', 'text': PLAN_BODY},
                 {'op': 'skillhub', 'do': 'delete', 'name': 'alpha'},
                 {'op': 'plan', 'name': '后', 'version': '2.2.0', 'text': PLAN_BODY}]
        self.turns([HANDOFF], [('好', [(['batch'], json.dumps(items, ensure_ascii=False))])])
        self.say('开工')
        r = self.receipts()[-1]
        self.assertFalse(r['ok'], r); self.assertIn('前 1 条已办', r['error']); self.assertIn('skillhub changes are only available', r['error'])
        self.assertTrue(self.b.team.plan_of('proj', '先')); self.assertFalse(self.b.team.plan_of('proj', '后'))

    def test_flag_takes_no_value(self):
        items = [{'op': 'dispatch', 'title': '主', 'text': BRIEF, 'cloud': '是'}]
        self.turns([HANDOFF], [('好', [(['batch'], json.dumps(items, ensure_ascii=False))])])
        self.say('开工')
        r = self.receipts()[-1]; self.assertFalse(r['ok']); self.assertIn('--cloud 不带值', r['error'])

    def test_board_and_handover(self):
        self.turns([HANDOFF], [('好', [(['board', '--text', '在修登录'], ''), (['handover'], '现状：方案登了\n待办：派负责人')])])
        self.say('开工')
        self.assertTrue(all(r['ok'] for r in self.receipts()), self.receipts())
        self.assertIn('在修登录', self.b.team.board(self.t._me(), 'proj'))   # 看板：本项目的
        lead = self.e.lead_task() or [x for x in self.t.all_tasks() if x.get('chat')][-1]
        self.assertIn('派负责人', self.t.handover_take(lead['id']))   # 交接交给服务收进这件事的档案

    def test_lead_ops_refused_for_controller(self):
        self.turns([('好', [(['board', '--text', 'x'], '')])])
        self.say('看看')
        r = self.receipts()[-1]; self.assertFalse(r['ok']); self.assertIn('只有项目负责人', r['error'])

    def test_schedule_by_fields(self):
        self.turns([('建了', [(['schedule', '--repo', str(self.e.repo), '--when', '每 30 分钟', '--name', '巡检'], '看一眼 CI')])])
        self.say('每半小时看一眼 CI')
        scs = self.b.sch.all_()
        self.assertEqual(len(scs), 1, self.receipts())
        self.assertEqual((scs[0]['name'], scs[0]['brief'], scs[0]['spec']['kind'], scs[0]['status']), ('巡检', '看一眼 CI', 'every', 'active'))

    def test_two_schedules_in_one_turn(self):
        cmds = [(['schedule', '--repo', str(self.e.repo), '--when', '每 30 分钟', '--name', n], '看') for n in ('甲', '乙')]
        self.turns([('建了', cmds)])
        self.say('建两个')
        self.assertEqual({s['name'] for s in self.b.sch.all_()}, {'甲', '乙'})


class Turns(LeadHarness):
    def test_lead_send_goes_straight_to_owner(self):
        """项目负责人（成员）在自己的任务里 send --to 主人：直接成一条给主人的投递（原来是项目经理那一轮收尾时按它的身份投给主控）。"""
        self.turns([HANDOFF], [('', [(['send', '--to', '主人', '--kind', '问题'], '要不要先修 A？')])])
        self.say('开工')
        got = [r for r in self.t.dl.load(self.t) if '先修 A' in r['text']]
        self.assertEqual(len(got), 1, self.t.dl.load(self.t)); self.assertEqual(got[0]['to'].get('to'), '主人')   # 5.0：负责人的上级是主人，问题直达主人

    def test_controller_send_is_immediate(self):
        t = self.e.task(status='running')
        self.turns([('好', [(['send', '--to', self.t.ref(t), '--kind', '留言'], '注意 A')])])
        self.say('提醒它一下')
        self.assertTrue(self.receipts()[-1]['ok'], self.receipts())
        self.assertIn('注意 A', json.dumps(self.t.inbox_items(t['id']), ensure_ascii=False))

    def test_diag_in_owner_dm(self):
        self.turns([('看了', [(['diag'], '')])])
        self.say('额度还剩多少')
        r = self.receipts()[-1]; self.assertTrue(r['ok'], r); self.assertIn('额度', r['msg'])

    def test_diag_refused_for_lead(self):
        self.turns([HANDOFF], [('', [(['diag'], '')])])
        self.say('开工')
        r = self.receipts()[-1]; self.assertFalse(r['ok'], r); self.assertIn('私聊', r['error'])

    def test_diag_refused_for_colleague(self):
        self.turns([('看了', [(['diag'], '')])])
        self.say('额度还剩多少', sender=A.MATE)
        r = self.receipts()[-1]; self.assertFalse(r['ok'], r)

    def test_task_handover_and_send(self):
        """任务的交接和投递走命令：交接收进档案，不从回复末尾认。"""
        t = self.e.task(status='running')
        self.assertIn('收下了', self.t.task_op(t, 'handover', {'text': '现状：做了一半'}))
        self.assertEqual(self.t.handover_take(t['id']), '现状：做了一半')
        self.assertEqual(self.t.handover_take(t['id']), '')
        with self.assertRaises(ValueError): self.t.task_op(t, 'send', {'to': '主控', 'kind': '问题', 'text': ''})


class Rerun(OC.Harness):
    def test_records_survive_rerun_and_run_once(self):
        """命令交的记录落盘：这一轮断了、同一个 idem 重跑时还在，执行一次；重跑完再来一次不重复办。"""
        tok = self.b.box_open('p2p:oc_p', 'om_rerun2')
        self.b.box_expect(tok, OC.bash('python3 tasks.py schedule'))
        self.b.grant(os.getpid(), {'key': 'p2p:oc_p', 'box': tok}); self.addCleanup(self.b.ungrant, os.getpid())
        rec = {'op': 'schedule', 'repo': str(self.e.repo), 'when': '每 30 分钟', 'name': '巡检', 'text': '看 CI'}
        self.assertTrue(self.b.box_rec(os.getpid(), [rec])[0])
        with self.b.BOX_LOCK: self.b.BOXES.pop(tok)   # 这一轮断了
        f = Path(self.b._box_file('om_rerun2')); self.assertTrue(f.exists())
        self.assertNotIn(self.b.team.REC_MARK, f.read_text(encoding='utf-8'), '落盘的是字段，不带这个进程的标签')
        self.e.respond = lambda p, env, cmd: '建好了'
        s = self.b.get_session('p2p:oc_p')
        for _ in range(2):
            out = self.b.run_claude('p2p:oc_p', s, 'x', True, True, 'oc_p', quiet=True, idem='om_rerun2')
            self.b.schedule_directive(dict(self.e.ev('x'), message_id='om_rerun2'), out)
        self.assertFalse(f.exists())
        self.assertEqual([x['name'] for x in self.b.sch.all_()], ['巡检'])

    def test_cats_match_delivery(self):
        """send --kind 的可选值就是投递认的类别。"""
        self.assertEqual(self.t.ops.OPS['send']['args']['kind']['choices'], self.t.dl.CATS)


def git(*a, cwd):
    return subprocess.run(['git', '-C', str(cwd), *a], capture_output=True, text=True, check=True).stdout.strip()


class Cleanup(OC.Harness):
    """#68：已合并任务的工作树和 bot/ 分支由服务按任务记录删，不看这一轮是谁。"""
    def setUp(self):
        super().setUp()
        self.bare = self.e.base / 'proj.git'

    def fake_gh(self, prs):
        p = self.e.bin / 'gh'
        p.write_text('#!/bin/sh\ncat <<\'EOF\'\n' + json.dumps(prs) + '\nEOF\n'); p.chmod(0o755)

    def on_github(self):
        """远端换成路径里带 github.com 的本地裸仓库：服务按 GitHub 查合并请求（gh 是假的）。"""
        gh = self.e.base / 'github.com' / 'acme' / 'proj.git'
        gh.parent.mkdir(parents=True); subprocess.run(['cp', '-r', str(self.bare), str(gh)], check=True)
        git('remote', 'set-url', 'origin', str(gh), cwd=self.e.repo); self.bare = gh

    def made(self, owner=True, merge='squash', status='done', extra_commit=False, wt=None, **kw):
        t = self.e.task(owner=owner, status='running', **kw)
        if wt: self.t.update(t['id'], worktree=str(wt)); t = self.t.load(t['id'])
        wt, br, repo = t['worktree'], t['branch'], self.e.repo
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        git('worktree', 'add', '-q', '-b', br, wt, cwd=repo)
        Path(wt, 'f.txt').write_text('x\n'); git('add', 'f.txt', cwd=wt); git('commit', '-qm', 'f', cwd=wt); git('push', '-q', 'origin', br, cwd=wt)
        tip = git('rev-parse', 'HEAD', cwd=wt)
        if merge == 'squash': git('merge', '--squash', br, cwd=repo); git('commit', '-qm', 'squash', cwd=repo)
        elif merge == 'merge': git('merge', '-q', '--no-ff', '-m', 'm', br, cwd=repo)
        if merge: git('push', '-q', 'origin', 'main', cwd=repo)
        if extra_commit: Path(wt, 'g.txt').write_text('y\n'); git('add', 'g.txt', cwd=wt); git('commit', '-qm', 'g', cwd=wt)
        if status != 'running': self.t.update(t['id'], status=status, finished=time.time())
        return self.t.load(t['id']), tip

    def clean(self, t, **kw):
        self.turns([('好', [(['cleanup', '--task', self.t.ref(t)], '')])])
        self.say('清一下', **kw)
        return self.receipts()[-1]

    def gone(self, t):
        br = t['branch']
        return (not os.path.isdir(t['worktree']),
                subprocess.run(['git', '-C', str(self.e.repo), 'rev-parse', '--verify', '--quiet', 'refs/heads/' + br], capture_output=True).returncode != 0,
                git('ls-remote', '--heads', str(self.bare), br, cwd=self.e.repo) == '')

    def test_squash_merged_cleaned_in_colleague_turn(self):
        """主人派的、squash 合进去的：同事群里那一轮（不带主人身份）调 cleanup 也能删干净。"""
        self.on_github()
        t, tip = self.made()
        self.fake_gh([{'number': 1, 'headRefOid': tip}])
        r = self.clean(t, sender=A.MATE, chat='oc_g', chat_type='group')
        self.assertTrue(r['ok'], r)
        self.assertEqual(self.gone(t), (True, True, True))
        self.assertTrue(self.t.load(t['id']).get('cleaned'))
        r2 = self.clean(t); self.assertTrue(r2['ok']); self.assertIn('已经清理过', r2['msg'])

    def test_merge_commit_needs_no_platform(self):
        t, _ = self.made(merge='merge')
        r = self.clean(t)
        self.assertTrue(r['ok'], r); self.assertEqual(self.gone(t), (True, True, True))

    def test_squash_without_merged_pr_cleaned_by_content(self):
        """squash 过、平台上查不到合并请求：分支的改动已经全在主干里（按内容认，#85），照样能删。"""
        self.on_github()
        t, _ = self.made()
        self.fake_gh([])
        r = self.clean(t)
        self.assertTrue(r['ok'], r); self.assertEqual(self.gone(t), (True, True, True))

    def test_local_master_squash_behind_cleaned(self):
        """#85：本地仓、主干叫 master、没有远端；squash 合并时分支已经落后于主干，也认得出合过。"""
        t, _ = self.made(merge='')
        repo, br = self.e.repo, t['branch']
        Path(repo, 'other.txt').write_text('主干上的别的改动\n'); git('add', 'other.txt', cwd=repo); git('commit', '-qm', 'other', cwd=repo)
        git('merge', '--squash', br, cwd=repo); git('commit', '-qm', 'squash', cwd=repo)
        git('remote', 'remove', 'origin', cwd=repo); git('branch', '-m', 'main', 'master', cwd=repo)
        self.assertEqual(self.t.default_branch(str(repo)), 'master')
        r = self.clean(t)
        self.assertTrue(r['ok'], r); self.assertEqual(self.gone(t)[:2], (True, True))

    def test_local_master_not_merged_kept(self):
        t, _ = self.made(merge='')
        repo = self.e.repo
        git('remote', 'remove', 'origin', cwd=repo); git('branch', '-m', 'main', 'master', cwd=repo)
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('master', r['error']); self.assertEqual(self.gone(t)[:2], (False, False))

    def test_commits_after_merge_kept(self):
        self.on_github()
        t, tip = self.made(extra_commit=True)
        self.fake_gh([{'number': 1, 'headRefOid': tip}])
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('又有新提交', r['error']); self.assertEqual(self.gone(t), (False, False, False))

    def test_not_merged_kept(self):
        t, _ = self.made(merge='')
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertEqual(self.gone(t), (False, False, False))

    def test_colleague_task_kept(self):
        t, _ = self.made(owner=False, merge='merge')
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('不是', r['error']); self.assertEqual(self.gone(t), (False, False, False))

    def test_running_task_kept(self):
        t, _ = self.made(merge='merge', status='running')
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertEqual(self.gone(t), (False, False, False))

    def test_dirty_worktree_kept(self):
        """有没提交的改动：工作区和分支都不删；回执给智能体列文件、说清怎么办（提交，或请主人存档后清），不带 git 原话（这个命令没有 --force）。"""
        t, _ = self.made(merge='merge')
        Path(t['worktree'], 'a.txt').write_text('改了没提交\n')
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertEqual(self.gone(t), (False, False, False))
        self.assertIn('a.txt', r['error']); self.assertIn('没提交', r['error'])
        self.assertIn('提交', r['error']); self.assertIn(f'/task clean {self.t.ref(t)} 存档后清', r['error'])
        self.assertNotIn('--force', r['error']); self.assertNotIn('fatal', r['error'])
        self.assertFalse(self.t.load(t['id']).get('cleaned'))

    def test_non_bot_branch_kept(self):
        t, _ = self.made(merge='merge')
        self.t.update(t['id'], branch='feature/x')
        r = self.clean(self.t.load(t['id']))
        self.assertFalse(r['ok'], r); self.assertIn('bot/', r['error']); self.assertTrue(os.path.isdir(t['worktree']))

    def test_worktree_outside_root_kept(self):
        t, _ = self.made(merge='merge', wt=self.e.base / 'elsewhere' / 'wt')
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('不在', r['error']); self.assertTrue(os.path.isdir(t['worktree']))

    def test_open_plan_kept(self):
        """负责人做完、评审还没开工：版本没收尾，返修、发版还要用这条分支。"""
        self.b.team.save_plan('proj', '修', '版本: 2.2.0\n任务:\n- 主 | src |\n- 评审 | | 主\n')
        t, _ = self.made(merge='merge', plan='修', title='主', thing='修')
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('还开着', r['error']); self.assertEqual(self.gone(t), (False, False, False))

    def test_live_task_on_branch_kept(self):
        t, _ = self.made(merge='merge')
        x = self.e.task(status='running', title='接着做'); self.t.update(x['id'], branch=t['branch'])   # 建任务时分支由服务起名，这里改成同一条
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('没完的任务', r['error']); self.assertEqual(self.gone(t), (False, False, False))

    def plain(self, r):
        """回执里不带 git 原话，也不带这次测试目录下的任何完整路径。"""
        out = r.get('error') or r.get('msg') or ''
        for raw in ('fatal', 'is not a working tree', str(self.e.base)): self.assertNotIn(raw, out)

    def test_cleaning_again_says_so_without_quoting_git(self):
        """清过了再清：回一句已经清理过了，别的工作区、分支都没动。"""
        t, _ = self.made(merge='merge')
        self.assertTrue(self.clean(t)['ok'])
        r = self.clean(t)
        self.assertTrue(r['ok'], r); self.assertIn('已经清理过', r['msg']); self.assertIn(self.t.ref(t), r['msg'])
        self.plain(r)

    def test_worktree_git_no_longer_knows_is_kept_and_git_is_not_quoted(self):
        """目录还在、git 已经不把它当工作树了（登记丢了）：不删，回执说人话、带任务的短名，不带 git 原话和完整路径。"""
        t, _ = self.made(merge='merge')
        away = t['worktree'] + '.away'
        os.rename(t['worktree'], away); git('worktree', 'prune', cwd=self.e.repo); os.rename(away, t['worktree'])
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('删不掉', r['error']); self.assertIn(self.t.ref(t), r['error'])
        self.plain(r); self.assertTrue(os.path.isdir(t['worktree']))
        self.assertEqual(self.gone(t), (False, False, False))

    def test_branch_checked_out_elsewhere_is_kept_and_git_is_not_quoted(self):
        """分支正被另一个工作区用着、git 不让删：分支不删，回执说人话，不带 git 原话和那个工作区的完整路径。"""
        t, _ = self.made(merge='merge')
        other = self.e.base / 'elsewhere' / 'other'; other.parent.mkdir(parents=True)
        git('worktree', 'remove', t['worktree'], cwd=self.e.repo); git('worktree', 'add', '-q', str(other), t['branch'], cwd=self.e.repo)
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('删不掉', r['error']); self.assertIn('正被另一个工作区用着', r['error'])
        self.assertNotIn('checked out', r['error']); self.plain(r)
        self.assertEqual(self.gone(t), (True, False, False))

    def test_remote_refusing_the_delete_is_not_quoted(self):
        """远端不收这次删除（钩子拒了）：远端分支还在，回执说人话，不回 git 和远端的原话（里面可能有带令牌的地址）。"""
        t, _ = self.made(merge='merge')
        hook = self.bare / 'hooks' / 'pre-receive'
        hook.write_text('#!/bin/sh\necho "rejecting ' + str(self.e.base) + '/x" >&2\nexit 1\n'); hook.chmod(0o755)
        r = self.clean(t)
        self.assertFalse(r['ok'], r); self.assertIn('远端分支', r['error']); self.assertIn('删不掉', r['error'])
        self.assertNotIn('rejecting', r['error']); self.plain(r)
        self.assertNotEqual(git('ls-remote', '--heads', str(self.bare), t['branch'], cwd=self.e.repo), '')

    def test_cleaned_task_cannot_resume(self):
        """清理过的任务再被叫起来：直接按失败收，不从旧起点重新切分支。"""
        t, _ = self.made(merge='merge')
        self.assertTrue(self.clean(t)['ok'])
        self.t.update(t['id'], status='approved'); self.t.update(t['id'], status='running')
        self.t.run(t['id'])
        self.assertEqual(self.t.load(t['id'])['status'], 'failed')
        self.assertFalse(os.path.isdir(t['worktree']))


if __name__ == '__main__':
    unittest.main()
