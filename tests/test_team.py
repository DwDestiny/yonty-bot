"""3.0 的组织规矩：主控唯一对话、主负责人按方案派活（这里多是 3.19 以前登记的老方案：拆小并行、收口；一个负责人的版本见 test_one_lead.py）、回执、看板、停工、内部标记不外露、额度写剩余。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import importlib.util, os, sys, time, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A
import legacy_marks


def block(repo, title, files='', deps='', closing=False, plan='整改', brief='做'):
    if brief == '做': brief = '做\n已核实: 读过代码\n边界: 空、失败照旧\n验收: true\n交回: 输出'
    return (f"[派活]\n仓库: {repo}\n方案: {plan}\n标题: {title}\n" + (f"文件: {files}\n" if files else '') + (f"依赖: {deps}\n" if deps else '')
            + ("收口: 是\n" if closing else '') + f"角色: 开发\n验证: true\n任务书:\n{brief}\n[/派活]\n")

PLAN = "[方案] 整改\n版本: 1.0\n先定底座\n任务:\n- 甲 | src/a |\n- 乙 | src/b |\n- 丙 | src/c | 甲\n- 收口 | | 甲、乙、丙\n[/方案]\n"


def legacy(b, test):
    """3.19 以前登记的老方案（几个开发任务并行、收口合到一起、评审依赖收口）还要照老规矩跑完：新登记的方案按老规矩记（不记 lead），
    其余照真的走。用它的测试测的是老方案；一个负责人的版本见 test_one_lead.py。"""
    T = b.team; real = T.save_plan
    def save(project, name, body, tk=None, c=None):
        n = name.strip(); was = T.plan_of(project, n)
        fresh = bool(n) and (not was or bool(was.get("dropped")))
        if fresh: T._change(lambda st: st.setdefault("plans", {}).setdefault(project, {}).__setitem__(n, {"items": [], "text": "", "at": time.time(), "version": ""}))
        e = real(project, name, body, tk, c)
        if e and fresh: T._change(lambda st: st["plans"][project].__setitem__(n, was) if was else st["plans"][project].pop(n, None))
        return e
    T.save_plan = save
    test.addCleanup(setattr, T, "save_plan", real)


class Base(unittest.TestCase):
    LEGACY = False   # True：这个类测的是 3.19 以前登记的老方案，见 legacy()
    CFG_PATCH = None   # 临时实例配置要额外改的类放这里（比如 language）

    def setUp(self):
        self.e = A.Inst(self, cfg_patch=self.CFG_PATCH)
        self.e.open_gate()   # 5.0：派活闸门按项目开，默认不设；这里测的是闸门，显式打开
        self.b, self.t = self.e.b, self.e.t
        self.wrap_lead()
        if self.LEGACY: legacy(self.b, self)
        self.seed = self.e.task(status='done')   # 有 proj 这个项目
        self.t.update(self.seed['id'], posted=99)

    def wrap_lead(self):
        """主负责人交的命令办不成，当场回错（5.0 没有“回执进收件箱”这一步）：记下来，lead_prompts 当“服务回执”给断言看。"""
        self.rcpts = []
        real_as_lead = self.e.as_lead
        def as_lead(text, project='proj'):
            head, outs = real_as_lead(text, project)
            self.rcpts.extend('[服务回执] ' + o['err'] for o in outs if isinstance(o, dict) and o.get('err'))
            return head, outs
        self.e.as_lead = as_lead

    def wake_lead(self):
        """主负责人没有在跑的对话轮时，起一轮并直接放出去（不经 task_tick：并行名额常被它派出去的活占着）；之后 as_lead 才办得了它这一轮交的话。
        它名下有在跑的方案任务时，直达的话进那个任务的收件箱、起不出新一轮，所以这里自己起。"""
        if self.e.lead_task(): return
        tk = self.t; m = tk.members.lead_of(tk._me(), 'proj')
        t = next((x for x in tk.all_tasks() if x.get('member') == m['name'] and x.get('chat') and x['status'] == 'approved'), None)
        if not t:
            origin = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_wake', 'key': 'p2p:oc_p'}
            t = tk.members.fire(tk, m, '（测试起的一轮）', '做', origin, extra={'requester': {'channel': 'feishu', 'id': A.OWNER, 'name': '小王', 'owner': True}, 'chat': True})
        tk.update(t['id'], status='running', turn=1, launched=time.time())

    def layers(self, ctrl, lead):
        """ctrl：主控聊天依次要回的话，用完回 [不回]。lead：主负责人（成员）在自己的任务里依次交的话（老写法的标记，由 legacy_marks 翻成命令，
        经 task_cmd 当场办）；一轮话在主控把活交给它、它的任务跑起来之后办。"""
        c = list(ctrl); self.rcpts.clear()   # 回执是这一轮的
        self.e.lead_script[:] = list(lead)
        if lead and not ctrl: self.wake_lead()   # 没有主人说话的一轮（服务叫起主负责人）：它的一轮直接跑起来，下一次 drain 办它的话
        self.e.respond = lambda prompt, env, cmd: (c.pop(0) if c else '[不回]')

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        if self.e.lead_script: self.wake_lead(); self.e.drain()   # 主控交给负责人的话：它那一轮跑起来，话才办得了
        return ev

    def new(self):
        return [t for t in self.t.all_tasks() if t['id'] != self.seed['id'] and not t.get('chat') and t.get('kind') != '需求']   # 对话轮和需求根都不是派出去的活

    def by(self, title): return [t for t in self.new() if t['title'] == title][-1]
    def said(self): return '\n'.join(c for a, _, c in self.e.sent if a == 'reply')
    def lead_prompts(self):
        """主负责人收件箱里收到的话（5.0：没有项目经理会话，交给负责人的原话和留言都写进它任务的收件箱）。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        return [x['text'] for t in self.t.all_tasks() if m and t.get('member') == m['name'] for x in self.t.inbox_items(t['id'])] + self.rcpts


class ReplayTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def test_parallel_deps_and_closing(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '乙', 'src/b') + block(self.e.repo, '丙', 'src/c', '甲') + block(self.e.repo, '收口', deps='甲、乙、丙', closing=True)])
        self.say('开工')
        self.e.tick()
        st = lambda: {t['title']: t['status'] for t in self.new()}
        self.assertEqual(st(), {'甲': 'running', '乙': 'running', '丙': 'approved', '收口': 'approved'})
        self.assertIn('等 ', self.by('丙')['wait_why'])
        for x in ('甲', '乙'): self.t.update(self.by(x)['id'], status='done', posted=9)
        self.e.tick(); self.assertEqual((st()['丙'], st()['收口']), ('running', 'approved'))
        self.assertIn('git merge --no-edit ' + self.by('甲')['branch'], self.t.first_prompt(self.by('丙'), 'origin/main'))
        self.t.update(self.by('丙')['id'], status='done', posted=9)
        self.e.tick(); self.assertEqual(st()['收口'], 'running')
        self.assertIn('只建这一个合并请求', self.t.first_prompt(self.by('收口'), 'origin/main'))
        self.assertIn('不建合并请求', self.t.first_prompt(self.by('甲'), 'origin/main'))

    def test_small_task_not_sized_by_full_build(self):
        sp = importlib.util.spec_from_file_location('r3', A.APP / 'resources.py'); r = importlib.util.module_from_spec(sp); sp.loader.exec_module(r)
        c = {'build_roles': ['开发'], 'default_build_gb': 4, 'default_light_gb': 1}
        hist = [{'id': 1, 'repo': 'x', 'role': '开发', 'mem_peak': 7 * r.GB}]
        t = {'id': 2, 'repo': 'x', 'role': '开发'}
        self.assertEqual(r.estimate(dict(t, plan='p'), hist, c)[0], 2 * r.GB)
        self.assertEqual(r.estimate(dict(t, plan='p', closing=True), hist, c)[0], 7 * r.GB)
        self.assertEqual(r.estimate(t, hist, c)[0], 7 * r.GB)

    def test_closing_waits_for_undeclared_and_review_after(self):
        pl = "[方案] 整改\n版本: 1.0\n任务:\n- 甲 | src/a |\n- 乙 | src/b |\n- 收口 | | 甲\n- 评审 | | 收口\n"
        rv = block(self.e.repo, '评审', deps='收口').replace('角色: 开发', '角色: 评审')
        self.layers(['[转交] proj 做'], [pl + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '乙', 'src/b') + block(self.e.repo, '收口', deps='甲', closing=True) + rv])
        self.say('开工'); self.e.tick()
        self.t.update(self.by('甲')['id'], status='done', posted=9); self.e.tick()
        self.assertEqual(self.by('收口')['status'], 'approved')
        self.t.update(self.by('乙')['id'], status='done', posted=9); self.e.tick()
        self.assertEqual((self.by('收口')['status'], self.by('评审')['status']), ('running', 'approved'))
        self.assertIn(self.by('乙')['branch'], self.t.first_prompt(self.by('收口'), 'origin/main'))

    def test_prompts_have_no_mr_instruction_for_small_tasks(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '收口', closing=True)])
        self.say('开工'); self.e.tick(); t = self.t.load(self.by('甲')['id'])
        self.assertNotIn('tasks.py mr', self.t.first_prompt(t, 'origin/main')); self.assertIn('tasks.py mr', self.t.first_prompt(self.by('收口'), 'origin/main'))
        e = {'kind': 'done', 'text': 'x'}
        self.assertNotIn('tasks.py mr', self.b.relay_prompt(t, e)); self.assertIn('tasks.py mr', self.b.relay_prompt(self.seed, e))

    def test_no_circular_wait(self):
        """甲依赖丙，丙依赖乙，乙跟甲改同一块：乙先开，不互相等。"""
        pl = "[方案] 整改\n版本: 1.0\n任务:\n- 甲 | src/a | 丙\n- 乙 | src/a |\n- 丙 | src/c | 乙\n"
        self.layers(['[转交] proj 做'], [pl + block(self.e.repo, '甲', 'src/a', '丙') + block(self.e.repo, '丙', 'src/c', '乙') + block(self.e.repo, '乙', 'src/a')])
        self.say('开工'); self.e.tick(); self.assertEqual(self.by('乙')['status'], 'running')

    def test_same_files_wait(self):
        pl = "[方案] 整改\n版本: 1.0\n任务:\n- 甲 | src/a |\n- 乙 | src/a/x.ts |\n"
        self.layers(['[转交] proj 做'], [pl + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '乙', 'src/a/x.ts')])
        self.say('开工'); self.e.tick()
        self.assertEqual((self.by('甲')['status'], self.by('乙')['status']), ('running', 'approved'))
        self.assertIn('同一块文件', self.by('乙')['wait_why'])
        self.t.update(self.by('甲')['id'], status='done', posted=9)
        self.assertIn(self.by('甲')['branch'], self.t.first_prompt(self.by('乙'), 'origin/main'))   # 等过的先合进来，不从旧底子开始


class GateTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def test_controller_cannot_dispatch(self):
        """主控自己派活：不建任务、那条回复不发出去，退回重写成转交。"""
        self.layers(['LIE-两条线今天就动\n' + block(self.e.repo, '甲', 'src/a'), '转给项目经理了\n[转交] proj 做甲'], ['收到'])
        self.say('开工')
        self.assertEqual(self.new(), []); self.assertNotIn('LIE', self.said()); self.assertIn('转给项目经理了', self.said())
        self.assertEqual(len([p for p in self.lead_prompts() if '做甲' in p]), 1)

    def test_bad_handover_is_not_silent(self):
        self.layers(['LIE-转了\n[转交] nosuch 做', '没转成：没有这个项目'], [])
        self.say('开工')
        self.assertNotIn('LIE', self.said()); self.assertIn('没转成', self.said())
        self.assertTrue(any('[服务回执]' in s['prompt'] and 'nosuch' in s['prompt'] for s in self.e.streams))

    def test_pm_needs_plan_title_files(self):
        for body, why in ((block(self.e.repo, '甲', 'src/a'), '没有登记过方案'), (PLAN + block(self.e.repo, '丁', 'src/a'), '不在方案'),
                          (PLAN + block(self.e.repo, '甲'), '没写“文件'), (PLAN + block(self.e.repo, '甲', '.'), '整个仓库')):
            self.e.streams.clear(); self.layers(['[转交] proj 做'], [body, '没派成'])
            self.say('开工')
            self.assertEqual(self.new(), [], why)
            self.assertTrue(any('[服务回执]' in p and why in p for p in self.lead_prompts()), why)

    def test_third_review_needs_owner(self):
        """评审一个方案最多两轮：取消的、失败的不算；第三轮退回，成员写“主人同意”也不算，提示让主人另行安排。"""
        pl = "[方案] 整改\n版本: 1.0\n任务:\n- 评一 | |\n- 评二 | |\n- 评三 | |\n- 评四 | |\n"
        rv = lambda x: block(self.e.repo, x).replace('角色: 开发', '角色: 评审')
        self.layers(['[转交] proj 做'], [pl + rv('评一') + rv('评二') + rv('评三'), '[不回]'])
        self.say('开工')
        self.assertEqual([t['title'] for t in self.new()], ['评一', '评二'])
        self.assertTrue(any('[服务回执]' in p and '评审过 2 轮' in p for p in self.lead_prompts()))
        self.t.update(self.by('评一')['id'], _force=True, status='failed')
        self.layers(['[转交] proj 做'], [rv('评三')]); self.say('开工')
        self.assertEqual(self.by('评三')['title'], '评三')
        ok = rv('评四').replace('角色: 评审', '角色: 评审\n再审: 主人同意')
        self.layers(['[转交] proj 做'], [rv('评四'), ok]); self.say('开工')   # 5.0：主负责人（成员）写“再审: 主人同意”也不算数，再审只有主人能定
        self.assertEqual([t['title'] for t in self.new()], ['评一', '评二', '评三'])
        hints = [p for p in self.rcpts if '评审过 2 轮' in p]
        self.assertTrue(hints and any('主人另行安排' in p for p in hints), self.rcpts)
        self.assertTrue(all('派活加 --review-again' not in p for p in hints), hints)

    def test_redo_of_failed_task_keeps_written_model(self):
        b = block(self.e.repo, '甲', 'src/a').replace('角色: 开发', '角色: 开发\n模型: opus')
        self.layers(['[转交] proj 做'], [PLAN + b]); self.say('开工'); t = self.by('甲'); self.assertEqual(t['model'], 'sonnet')
        self.t.update(t['id'], _force=True, status='failed')
        self.layers(['[转交] proj 做'], [b]); self.say('重做'); self.assertEqual(self.by('甲')['model'], 'opus')

    def test_coworker_still_needs_approval(self):
        self.layers([block(self.e.repo, '甲', 'src/a')], [])
        self.say('帮我改', sender=A.MATE, chat='oc_mate')
        self.assertEqual([t['status'] for t in self.new()], ['pending'])


    def test_coworker_plan_task_asks_owner(self):
        ev = self.e.ev('做', sender=A.MATE, chat='oc_g', ctype='group') if 'ctype' in A.Inst.ev.__code__.co_varnames else dict(self.e.ev('做', sender=A.MATE, chat='oc_g'), chat_type='group')
        self.b.team.save_plan('proj', '整改', '任务:\n- 甲 | src/a |\n')
        out = self.b.task_directive(dict(ev, proj='proj'), block(self.e.repo, '甲', 'src/a'))
        # 主幕僚 12-14 裁定：群里等批只回一句
        t = self.by('甲')
        self.assertEqual(t['status'], 'pending'); self.assertTrue(t.get('perm'))
        self.assertEqual(out, '已请主人批准')

    def fake_run(self, key, s, prompt, *a, on_extra=None, **k):
        if on_extra: on_extra('先登记方案、派甲。')   # 中间那次 result 的话照发
        return legacy_marks.lines(self.b, PLAN + block(self.e.repo, '甲', 'src/a') + '\n[不回]', True)

class LostDispatchTest(Base):
    """送不到的留言要告诉主控，不闷在记录里（3.32 起；原 2026-11-24 的事故：留言叫起的一轮写的 [派活] 被悄悄丢掉，“已派”却投给了主控）。"""
    LEGACY = True   # 老方案：几个开发任务并行、收口

    def test_hop_limit_tells_ctrl_not_owner(self):
        """3.32（#109）起：超跳的留言不再转给主人；回执告诉主控没送到，由它在回复里自己跟主人说。5.0：目标换成任务（主控本来就不能往成员写，见 test_direct）。"""
        out = self.t.dl.submit(self.t, {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': False, 'hop': 3}, self.t.ref(self.seed), '留言', 'STAGED')
        r = self.t.dl.load(self.t)[-1]; self.assertEqual(r['to']['to'], '记录'); self.assertIn('没送到', out); self.assertIn('用你自己的话', out)
        self.b.delivery_tick(); self.e.drain(); self.assertNotIn('STAGED', self.e.out())

    def test_stall_told_once(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工')
        t = self.by('甲'); self.t.update(t['id'], _force=True, status='done')
        posts = []; self.b.owner_post = lambda c, text, key=None, tries=0: (posts.append(text), ('feishu', True))[1]
        self.b.STALL_AFTER_S = -1; self.b.STALL_SCAN = 0; self.b.stall_tick(); self.assertEqual(posts, [])
        s = self.b.stall_seen['proj']; self.b.stall_seen['proj'] = (s[0], s[1] - 300)
        self.b.STALL_SCAN = 0; self.b.stall_tick(); self.b.STALL_SCAN = 0; self.b.stall_tick()
        self.assertEqual(len(posts), 1); self.assertIn('乙', posts[0]); self.assertNotIn('甲', posts[0].split('没派')[1].split('）')[0])
        self.t.update(t['id'], _force=True, status='running'); self.b.save(self.b.STALL_FILE, {}); self.b.STALL_SCAN = 0; self.b.stall_tick(); self.assertNotIn('proj', self.b.stall_seen)


class BriefTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    """2026-11-24 逐条看过的返工：约四成主要是任务书没核实、没列边界、没给验收办法。缺了就退回，不悄悄派出去。"""
    def test_missing_parts_refused(self):
        TM = self.b.team; d = {'title': '甲', 'plan': '整改', 'role': '开发', 'verify': 'true', 'files': ['src/a'], 'deps': []}
        TM.save_plan('proj', '整改', '任务:\n- 甲 | src/a |\n')
        g = lambda brief, **k: TM.gate(self.t, 'proj', dict(d, brief=brief, **k), TM.conf({}))
        full = '做\n**已核实**: a.py:3 会崩\n边界：空表照旧\n验收:\n1. 空表不报错\n2. 用 demo 账号点一遍\n交回: 输出'
        self.assertEqual(g(full), '')
        for h in TM.BRIEF_HEADS: self.assertIn('“' + h + '”', g(full.replace(h, '别的')))
        self.assertIn('缺“边界”', g(full.replace('空表照旧', ''))); self.assertIn('缺“交回”', g(full.replace('交回: 输出', '交回:')))
        self.assertEqual(g('只看', role='评审'), ''); self.assertNotIn('缺“', g('合', closing=True))
        self.assertEqual(TM.gate(self.t, 'proj', dict(d, brief='做'), TM.conf({'team': {'brief_check': False}})), '')

class LeadChainTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    """5.0：主负责人在自己的任务里按方案接着派，不再有“主控转回来、项目经理接着派”这一环（原 FollowPlanTest）。
    不是主人亲口发的派活（成员派的）不自定预算、不发正式版、不强行重派；方案和任务单照闸门管；主人没说话也能接着派。"""
    P2 = '[方案] 发版\n版本: 1.1\n另开: 测试用\n任务:\n- 打包 | src/p |\n- 发 stable | src/s |\n[/方案]\n'

    def start(self, plan=None, *rest):
        """甲派出去做完；主负责人再起一轮（主人没说话），登记下一阶段、接着派。返回这一轮的回执。"""
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        t = self.by('甲'); self.t.update(t['id'], status='done'); self.t.event(t['id'], 'done', '结论：PASS')
        self.rcpts.clear(); self.wake_lead()
        return self.e.as_lead((self.P2 if plan is None else plan) + ''.join(rest))

    def titles(self): return [t['title'] for t in self.new()]
    def rel(self, title, extra=''):
        return block(self.e.repo, title, 'src/p').replace('方案: 整改', '方案: 发版').replace('角色: 开发', '角色: 开发' + extra)

    def test_unlisted_stable_budget_review_refused(self):
        """原 test_unlisted_stable_budget_review_refused：不在任务单里的、正式发布、自定预算、强行再审，主负责人派不出去，回执讲清原因（没有主人的话垫着）。"""
        for title, extra, why in (('丁', '', '不在方案'), ('发 stable', '', '正式发布'), ('打包', '\n预算: 50', '预算'), ('打包', '\n再审: 主人同意', '--review-again')):
            with self.subTest(title + extra):
                self.setUp()
                self.start(None, self.rel(title, extra))
                self.assertEqual(self.titles(), ['甲'])
                self.assertTrue(any('[服务回执]' in p and why in p for p in self.lead_prompts()), why)

    def test_tonight_replay(self):
        """原 test_tonight_replay（2026-11-24 那一晚）：下一阶段登记、接着派、依赖的也派出去，全程主人没说话；5.0 不用绕主控。"""
        pl = '[方案] 预发\n版本: 1.2\n另开: 测试\n任务:\n- 打包 | src/p |\n- 实测 | src/q | 打包\n[/方案]\n'
        rel = lambda x: self.rel(x).replace('方案: 发版', '方案: 预发').replace('src/p', 'src/p' if x == '打包' else 'src/q')
        self.start(pl, rel('打包'), rel('实测'))
        self.assertEqual(self.titles(), ['甲', '打包', '实测']); self.assertEqual(self.rcpts, [])
        self.assertFalse(self.by('打包')['requester']['owner'])   # 成员派的，不带主人身份

    def test_held_task_does_not_block_project_dispatch(self):
        """项目级停工已取消：停着某个任务不会挡住项目里其他任务派活。"""
        self.start()
        first = self.by('甲'); self.t.pause_one_task(first, True)
        self.rcpts.clear(); self.wake_lead()
        self.e.as_lead(self.rel('打包'))
        self.assertEqual(self.titles(), ['甲', '打包'])
        self.assertFalse(any('停工' in x for x in self.rcpts))

    def test_release_asks(self):
        """认发版的指令：有“发版:”那一行的、明说发版动作的认；只提到发版说明、打标签功能、正式环境，或者说先不要发的不认（3.19.7）。"""
        yes = ('发版: 只发 beta', '  发版：照 docs/releasing.md 走完', '合并以后打 v2.2.0 标签、发 Release', '合并好了，推 stable', '没问题就发 beta', '发到 stable',
               'gh release create v3.21.0', 'git push origin v3.21.0', '打标签 v3.21.0', '建 Release', '推到生产', 'npm publish', '评审过了不用改，发 beta')
        no = ('补 3.21.0 的发版说明', '版本号写 3.18.0（本次发版号）', '起草 3.18.0 的 Release 说明', '评审必修 1：标签文字溢出', '正式静帧到了',
              '正式环境的用户不受影响', '等 3.18.0 发版以后再改', '客户打标签写成功那条', '只起草：不打标签、不发 Release', '不合并，不打 tag',
              '先不要打 v3.21.0 标签和发 Release', '还没发 beta', '开发版插件怎么装', 'CHANGELOG 写错了 v3.2.0 标签的 app/bridge.py', '对照标签 v3.2.0 的代码')
        self.assertEqual([x for x in yes if not self.b.team.asks_release(x)], [])
        self.assertEqual([x for x in no if self.b.team.asks_release(x)], [])

    def test_sync_details(self):
        self.assertEqual(self.t.hook_env(True, True, 'c')['TZ'], 'Asia/Shanghai')
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); jid = self.by('甲')['id']
        self.t.update(jid, status='approved', turn=0)
        open(os.path.join(self.t.tdir(jid), 'events.jsonl'), 'w').close()
        self.assertEqual(self.b.ftask_span(self.t.load(jid)), (0, 0)); self.assertIn('还没开工', self.b.ftask_meta([self.t.load(jid)])['desc'])

    def test_quiet_task_reserves_half(self):
        R = self.t.res; c = R.conf({}); G = R.GB; run = [{'id': 1, 'mem_est': 4 * G}]
        t = {'id': 2, 'mem_est': 3 * G}; snap = {'total': 16 * G, 'avail': R.floor({'total': 16 * G}, c) + 6 * G, 'mem_some': 0}
        self.assertFalse(R.admit(t, snap, run, [], c, [])[0]); self.assertTrue(R.admit(t, snap, run, [], c, [], lambda r: 0, {1})[0])
        with mock.patch.object(self.t, 'cpu_ns', lambda t: 5):
            self.assertFalse(self.t.quiet({'id': 9, 'turn': 1}, 1000)); self.assertFalse(self.t.quiet({'id': 9, 'turn': 1}, 1300)); self.assertTrue(self.t.quiet({'id': 9, 'turn': 1}, 1601))


class LeadCmdTest(Base):
    """原 test_team 里“主控转回来、项目经理接着派”那组测试的不变量，在 5.0 用主负责人成员的命令重新表达（闸门打开）。"""
    LEGACY = True

    def lead(self, *scripts):
        self.layers(['[转交] proj 做'], list(scripts)); self.say('开工')

    def test_partial_success_kept_not_repeated(self):
        """原 test_partial_success_kept_not_repeated：同一个标题再派一次被拒（已经派过），已派出去的不动、不重复。"""
        self.lead(PLAN + block(self.e.repo, '甲', 'src/a'))
        self.rcpts.clear(); self.wake_lead(); self.e.as_lead(block(self.e.repo, '甲', 'src/a'))
        self.assertEqual([t['title'] for t in self.new()], ['甲'])
        self.assertTrue(any('已经派过' in r for r in self.rcpts), self.rcpts)

    def test_instruct_same_rid_enters_the_inbox_once(self):
        """原 test_follow_steer_idempotent：同一个请求号的指令只进一次收件箱。"""
        self.lead(PLAN + block(self.e.repo, '甲', 'src/a')); self.e.tick(); a = self.by('甲'); self.wake_lead(); lt = self.e.lead_task()
        m = self.t.members.of_task(self.t._me(), lt)
        req = {'task': self.t.ref(a), 'text': '接着改'}
        r1 = self.b.member_instruct(m, lt, dict(req), rid='r1'); r2 = self.b.member_instruct(m, lt, dict(req), rid='r1')
        self.assertIn('ok', r1); self.assertIn('不重复', r2.get('ok', ''))
        self.assertEqual(len([x for x in self.t.inbox_items(a['id']) if x['text'] == '接着改']), 1)

    def test_non_owner_words_reach_the_lead_without_owner_identity(self):
        """原 test_coworker_chain_cannot_follow：同事（非主人）的话送到主负责人，条目不带主人身份；它的指令也发不了版、加不了预算。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        st, t, _ = self.t.members.deliver(self.t, m['name'], '帮我看看', {'sender_name': '同事甲', 'sender_id': A.MATE, 'owner': False, 'message_id': 'om_mate1', 'channel': 'feishu', 'chat_id': 'oc_g', 'chat_type': 'group'})
        items = self.t.inbox_items(t['id']); self.assertEqual([x['owner'] for x in items if x['text'] == '帮我看看'], [False])
        self.assertFalse(self.t.personal(self.t.load(t['id'])))   # 同事起的链：到不了主人权限
        self.t.update(t['id'], status='running', turn=1)
        a = self.e.task(title='乙', thing='乙', plan='x', member=m['name'], status='running')
        for k, v in (('release', '只发 beta'), ('budget', '30'), ('unlock-accept', True)):
            r = self.b.member_instruct(m, self.t.load(t['id']), {'task': self.t.ref(a), 'text': '做', k: v})
            self.assertIn('err', r, k)

    def test_handoff_same_message_goes_once(self):
        """原 test_rewrite_does_not_repeat_handover：同一条消息重送（重写、重启）只进一次收件箱。"""
        m = self.t.members.lead_of(self.t._me(), 'proj'); ev = {'sender_name': '小王', 'sender_id': A.OWNER, 'owner': True, 'message_id': 'om_dup1', 'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p'}
        s1, t1, _ = self.t.members.deliver(self.t, m['name'], '开工', ev)
        s2, t2, _ = self.t.members.deliver(self.t, m['name'], '开工', ev)
        self.assertEqual(s2, 'dup'); self.assertEqual(len([x for x in self.t.inbox_items(t1['id']) if x['text'] == '开工']), 1)

    def test_two_handoffs_in_one_turn_go_to_their_own_members(self):
        """原 test_two_handovers：主控一轮交了两条 handoff，各到各的成员：主人原话各带一份（带主人身份），各自的协调留言只给各自。"""
        first = self.t.members.lead_of(self.t._me(), 'proj')['name']
        ok, msg = self.t.members.command(self.t._me(), 'member', dict(do='add', name='乙', repo=str(self.e.repo), intro='测试成员', objective='把活做好'),
                                         {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}})
        self.assertTrue(ok, msg)
        ev = self.e.ev('两边都看一下')
        res = '好\n' + '\n'.join(self.b.team.rec_line({'op': 'handoff', 'to': n, 'title': '处理事项', 'text': f'给{n}的背景'}) for n in (first, '乙'))
        self.b.handover(ev, res)
        for n in (first, '乙'):
            ins = [x for t in self.t.all_tasks() if t.get('member') == n for x in self.t.inbox_items(t['id'])]
            self.assertEqual([(x['kind'], x['text'], x['owner']) for x in ins], [('指令', '两边都看一下', True), ('留言', f'给{n}的背景', False)], n)

    def test_missing_member_handoff_reason_does_not_double_final_punctuation(self):
        """转交对象不存在时，括号里的原因本身已是一句完整话：外层拼接不再补出“负责人。。”。"""
        ev = self.e.ev('小李：看一下登录')
        res = '好\n' + self.b.team.rec_line({'op': 'handoff', 'to': '小李', 'title': '处理事项'})
        out = self.b.handover(ev, res)
        self.assertIn('没有在岗的成员叫 小李', out)
        self.assertNotRegex(out, r'[。．.!！?？]\s*[。．.!！?？]\s*）')

    def test_handoff_internal_error_is_plain_result_why_next(self):
        first = self.t.members.lead_of(self.t._me(), 'proj')['name']
        ev = self.e.ev('请接手这件事')
        res = '好\n' + self.b.team.rec_line({'op': 'handoff', 'to': first, 'title': '处理事项', 'text': '背景'})
        with mock.patch.object(self.t.members, 'deliver', side_effect=KeyError('boom')):
            out = self.b.handover(ev, res)
        self.assertIn('转交没办成', out); self.assertIn('原因', out); self.assertIn('/status log', out)
        self.assertNotIn('KeyError', out); self.assertNotIn('请看日志', out)

    def test_small_task_done_goes_only_to_the_upper_member(self):
        """原 test_small_task_done_is_absorbed：下级（上级是成员）的任务做完，回报只进上级成员的收件箱，不发主人、不叫醒主控。"""
        self.wake_lead(); lt = self.e.lead_task()
        r = self.b.task_cmd({'task': lt['id'], 'type': 'task'}, 'member', {'do': 'add', 'name': '小乙', 'repo': str(self.e.repo), 'intro': '测试下级', 'objective': '把活做好'})
        self.assertIn('ok', r, r)
        t = self.e.task(title='小活', thing='小乙', member='小乙', status='running')
        self.t.update(t['id'], status='done', finished=time.time()); self.t.event(t['id'], 'done', '做完了', body='做完了', note='')
        n, ns = len(self.e.sent), len(self.e.streams)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertEqual(self.e.sent[n:], [], '主人没收到消息'); self.assertEqual(len(self.e.streams), ns, '主控没被叫起来')
        got = [x for x in self.t.inbox_items(lt['id']) if x['kind'] == '留言']
        self.assertEqual(len(got), 1); self.assertIn('小乙', got[0]['who']); self.assertIn('做完了', got[0]['text']); self.assertFalse(got[0]['owner'])
        self.assertEqual(self.t.load(t['id'])['posted'], len(self.t.events(t['id'])))


class HoldTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def start(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '丙', 'src/c', '甲')])
        self.say('开工'); self.e.tick()

    def test_stop_and_resume(self):
        self.start(); a = self.by('甲'); ref = self.t.ref(a)
        self.layers(['停了\n[停] ' + ref], []); self.say('把甲停一下')
        cur = self.t.load(a['id'])
        self.assertEqual((cur['status'], cur.get('held'), cur.get('held_from')), ('waiting', True, 'running'))
        self.assertIn('停了', self.said()); self.assertIn(ref, self.said())
        self.say('/resume ' + ref)
        cur = self.t.load(a['id'])
        self.assertEqual((cur['status'], cur.get('held')), ('approved', False))
        self.assertTrue(self.t.inbox_items(a['id']))
        self.e.tick(); self.assertEqual(self.by('甲')['status'], 'running')

    def test_bare_stop_word_is_chat(self):
        """主人只说一个“停”不再直接停工（项目级停工取消）：照常交给主控这一轮。"""
        self.start(); self.layers(['好'], []); self.say('先停！')
        self.assertEqual(self.by('甲')['status'], 'running'); self.assertIn('好', self.said())

    def test_stop_word_in_sentence_is_chat(self):
        self.start(); self.layers(['好'], []); self.say('停车场那个页面改一下')
        self.assertEqual(self.by('甲')['status'], 'running')

    def test_pm_cannot_hold(self):
        x = self.e.task(status='running', title='甲'); ref = self.t.ref(x)
        ev = dict(self.e.ev('x'), proj='proj')
        self.assertIn('没执行', self.b.hold_marks(ev, '[停] ' + ref)); self.assertFalse(self.t.is_held(self.t.load(x['id'])))

    def test_coworker_cannot_stop(self):
        self.start(); a = self.by('甲'); ref = self.t.ref(a)
        self.layers(['[停] ' + ref], []); self.say('停', sender=A.MATE, chat='oc_mate')
        self.assertEqual(self.by('甲')['status'], 'running')


class BoardTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def test_board_follows_state_and_only_when_changed(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        self.layers(['A', 'B', 'C'], [])
        self.say('进度'); self.say('进度2')
        ps = [s['prompt'] for s in self.e.streams]
        self.assertIn('进行中 甲', ps[-2]); self.assertIn('还没派：乙、丙、收口', ps[-2]); self.assertNotIn('[看板] 服务', ps[-1])
        self.assertNotIn('proj', (lambda p: p.split('消息原文')[-1])(self.mate()))

    def mate(self):
        self.say('嗨', sender=A.MATE, chat='oc_mate'); return self.e.streams[-1]['prompt']

class VisibleTest(Base):
    def test_silent_variants(self):
        v = self.b.team.visible
        for x in ('[不回]', ' [不回] \n', '[不回]。', '[不回]\n[看板] x'): self.assertEqual(v(x), '', x)
        self.assertEqual(v('[处理掉] 小改'), '[处理掉] 小改')   # 5.0：dismiss 命令已删，这个老标记不再认
        for x in ('守则里写的“[不回]”是内部标记', '用 `[不回]` 表示', '```\n[不回]\n```'): self.assertEqual(v(x), x)
        self.assertEqual(v('话\n[交接]\n现状：x'), '话')

    def test_silent_reply_not_sent(self):
        self.layers(['[不回]\n'], []); self.say('嗯'); self.assertEqual(self.said(), '')

    def test_wecom_silent_turn_is_closed(self):
        self.layers(['[不回]'], []); ev = self.e.ev('嗯', chat='u1', channel='wecom'); self.b.handle(ev)
        self.assertTrue(any(a == 'reply' and c for a, _, c in self.e.sent))



class KilledCostTest(Base):
    def test_cancelled_turn_is_charged_once(self):
        """停掉的那一轮没有 result：按最后一个 result 之后的用量估一笔，同一条消息多行只算一次，再停不重复记。"""
        import json
        t = self.e.task(status='running'); n = t['id']; self.t.update(n, cost=1.0, unit='', pid=0)
        msg = lambda i, rd: {'type': 'assistant', 'message': {'id': i, 'model': 'claude-sonnet-5-5', 'usage': {
            'input_tokens': 0, 'output_tokens': 0, 'cache_read_input_tokens': rd, 'cache_creation_input_tokens': 0}}}
        p = os.path.join(self.t.tdir(n), 'stream.log')
        with open(p, 'w') as f:
            for o in (msg('m1', 9_000_000), {'type': 'result'}, msg('m2', 1_000_000), msg('m2', 1_000_000)): f.write(json.dumps(o) + '\n')
        before = self.t.spent_today()
        self.say('/task cancel ' + self.t.ref(t))
        self.assertEqual(self.t.load(n)['status'], 'cancelled')
        self.assertAlmostEqual(self.t.load(n)['cost'], 1.1); self.assertAlmostEqual(self.t.spent_today() - before, 0.1)
        self.t.stop(self.t.load(n))
        self.assertAlmostEqual(self.t.load(n)['cost'], 1.1)


class QuotaTest(Base):
    def test_text(self):
        f, now = self.t.quota_text, 1_000_000
        q = lambda r, at=now: {'at': at, 'windows': {'five_hour': {'utilization': 0.79, 'resetsAt': r}}}
        for d, w in ((30, '不到 1 分钟后刷新'), (3600, '1 小时后刷新'), (6480, '1 小时 48 分钟后刷新'), (180000, '2 天 2 小时后刷新')):
            self.assertIn('剩 21%，' + w, f(q(now + d), now))
        self.assertIn('已经刷新', f(q(now - 5), now)); self.assertEqual(f({}, now), '')
        self.assertNotIn('前的数据', f(q(now + 60), now)); self.assertIn('1 小时前的数据', f(q(now + 60, now - 3600), now))


class ProjectSlotTest(unittest.TestCase):
    """等主人批的活不占名额：项目同时最多几个只数在跑的。等批（pending）、挂着的（带 hold）不数；批了变回排队，照常受上限管。"""

    def setUp(self):
        self.e = A.Inst(self)
        self.b, self.t = self.e.b, self.e.t

    def test_pending_and_held_do_not_take_project_slot(self):
        tk, tm = self.t._me(), self.b.team
        c = dict(tm.DEFAULTS, max_parallel=1)
        mk = lambda title, st, **kw: self.e.task(title=title, project='proj', plan='整改', thing='整改', status=st, **kw)   # 不写文件：同一块文件的互斥不是名额
        why = {'why': '等主人定权限请求 p1（读权限），超时已自动拒绝', 'who': '服务'}
        mk('挂着排队', 'approved', hold=why)
        mk('挂着等答复', 'waiting', hold=why)
        waits = [mk('等批' + str(i), 'pending', owner=False) for i in range(3)]
        q = mk('排队', 'approved')
        why_now = lambda x: tm.waits(tk, self.t.load(x['id']), c, self.t.all_tasks())
        self.assertEqual(why_now(q), '', '等批、挂着的都不占项目的名额')
        # 在跑的才占；批了的变回排队，照常等名额
        run = mk('在跑', 'running')
        self.assertIn('等名额', why_now(q))
        self.t.update(waits[0]['id'], status='approved')
        self.assertIn('等名额', why_now(waits[0]))
        self.t.update(run['id'], status='done')
        self.assertEqual(why_now(waits[0]), '')


class StopRegressionTest(Base):
    """#349 回归：项目级停工移除，停工/复工全部收口到任务级；旧项目停工逐项迁移且失败关闭。"""

    def mk(self, status='running', **kw):
        return self.e.task(title=kw.pop('title', '活'), status=status, **kw)

    def seed_held(self, **mapping):
        self.b.team._change(lambda st: st.setdefault('held', {}).update(mapping))

    def test_legacy_held_migrates_four_states_and_new_task_not_locked(self):
        stopped = []
        real_stop = self.t.stop; self.t.stop = lambda t: stopped.append(t['id']); self.addCleanup(setattr, self.t, 'stop', real_stop)
        rows = {s: self.mk(s, title='旧-' + s) for s in ('pending', 'approved', 'running', 'waiting')}
        self.seed_held(proj=100.0)
        moved = self.b.team.migrate_legacy_held(self.t._me())
        self.assertEqual(len(moved), 4)
        got = {s: (self.t.load(t['id'])['status'], self.t.load(t['id']).get('held'), self.t.load(t['id']).get('held_from')) for s, t in rows.items()}
        self.assertEqual(got['pending'], ('pending', True, 'pending'))
        self.assertEqual(got['approved'], ('approved', True, 'approved'))
        self.assertEqual(got['running'], ('waiting', True, 'running'))
        self.assertEqual(got['waiting'], ('waiting', True, 'waiting'))
        self.assertEqual(stopped, [rows['running']['id']])
        st = self.b.team.load()
        self.assertEqual(st['held']['proj'], 100.0, '磁盘旧 held 保留支持回滚')
        self.assertEqual(st['held_migrated']['proj'], 100.0)
        new = self.mk('approved', title='新派')
        why = self.b.team.waits(self.t, self.t.load(new['id']), self.b.TEAM, self.t.all_tasks())
        self.assertEqual(why, '', '迁移完成后新任务不被旧项目停工锁住')
        self.assertFalse(self.t.is_held(self.t.load(new['id'])))

    def test_matches_by_raw_project_or_container(self):
        real = self.t.members.container_of_task
        self.addCleanup(setattr, self.t.members, 'container_of_task', real)
        t = {'project': 'legacy'}
        self.t.members.container_of_task = lambda tk, x: 'shop'
        self.assertTrue(self.b.team.matches_legacy_held(self.t, t, {'legacy': 1}))
        self.assertTrue(self.b.team.matches_legacy_held(self.t, t, {'shop': 1}))
        self.assertFalse(self.b.team.matches_legacy_held(self.t, t, {'other': 1}))
        # 容器命中与 raw project 命中一起进入迁移
        self.seed_held(shop=10.0)
        x = self.mk('approved', title='容器里的活'); self.t.update(x['id'], _force=True, project='legacy')
        self.b.team.migrate_legacy_held(self.t._me())
        cur = self.t.load(x['id'])
        self.assertEqual((cur.get('held'), cur.get('held_from')), (True, 'approved'))

    def test_failed_migration_fails_closed_then_retry_is_idempotent(self):
        a = self.mk('running', title='先停'); b = self.mk('waiting', title='后停')
        self.seed_held(proj=50.0)
        self.t.stop = lambda t: None
        real = self.t.pause_one_task; seen = []
        def flaky(tk_task, on):
            seen.append(tk_task['id'])
            if len(seen) >= 2: raise RuntimeError('磁盘坏了')
            return real(tk_task, on)
        self.t.pause_one_task = flaky
        with self.assertRaises(RuntimeError): self.b.team.migrate_legacy_held(self.t._me())
        self.assertNotIn('proj', self.b.team.load().get('held_migrated') or {})
        self.assertEqual(self.t.load(a['id']).get('held_from'), 'running')
        self.assertNotEqual(self.t.load(b['id']).get('held'), True)
        new = self.mk('approved', title='迁移未完成的新活')
        self.assertIn('项目停工', self.b.team.waits(self.t, self.t.load(new['id']), self.b.TEAM, self.t.all_tasks()))
        self.assertIn('项目停工', self.b.team.waits(self.t, self.t.load(a['id']), self.b.TEAM, self.t.all_tasks()))
        self.t.pause_one_task = real
        moved = self.b.team.migrate_legacy_held(self.t._me())
        self.assertEqual(set(moved), {self.t.ref(b), self.t.ref(new)}, '已停的那件幂等跳过，只补迁后两件')
        self.assertEqual(self.t.load(a['id']).get('held_from'), 'running', '不覆写已停原 running 的 held_from')
        self.assertEqual(self.t.load(b['id']).get('held'), True)
        self.assertEqual(self.b.team.load()['held_migrated']['proj'], 50.0)
        fresh = self.mk('approved', title='迁移完成后的新活')
        self.assertEqual(self.b.team.waits(self.t, self.t.load(fresh['id']), self.b.TEAM, self.t.all_tasks()), '')

    def test_rollback_then_new_timestamp_migrates_again(self):
        old = self.mk('approved', title='老停着的'); self.seed_held(proj=100.0)
        self.b.team.migrate_legacy_held(self.t._me())
        self.assertEqual(self.t.load(old['id']).get('held_from'), 'approved')
        self.seed_held(proj=200.0)
        fresh = self.mk('running', title='回滚后再停的')
        moved = self.b.team.migrate_legacy_held(self.t._me())
        self.assertEqual(moved, [self.t.ref(fresh)])
        self.assertEqual(self.t.load(fresh['id']).get('held_from'), 'running')
        self.assertEqual(self.t.load(old['id']).get('held_from'), 'approved')
        st = self.b.team.load(); self.assertEqual(st['held']['proj'], 200.0); self.assertEqual(st['held_migrated']['proj'], 200.0)

    def test_cloud_running_refused_and_migration_skips_with_decision(self):
        cloud = self.mk('running', title='云端在跑', exec='cloud')
        code, after = self.t.pause_one_task(cloud, True)
        self.assertEqual(code, 'cloud_running'); self.assertEqual((after['status'], after.get('held')), ('running', None))
        self.seed_held(proj=77.0)
        self.b.team.migrate_legacy_held(self.t._me())
        cur = self.t.load(cloud['id'])
        self.assertEqual((cur['status'], cur.get('held')), ('running', None))
        self.assertTrue(any(d.get('kind') == '旧项目停工跳过云端任务' for d in self.e.decisions()))
        self.assertEqual(self.b.team.load()['held_migrated']['proj'], 77.0)

    def test_waiting_task_resume_stays_waiting_without_inbox(self):
        t = self.mk('waiting', title='等答复')
        code, cur = self.t.pause_one_task(t, True)
        self.assertEqual((code, cur['status'], cur.get('held_from')), ('paused', 'waiting', 'waiting'))
        code, cur = self.t.pause_one_task(cur, False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('resumed', 'waiting', False))
        self.assertEqual(self.t.inbox_items(t['id']), [], '原 waiting 复工不写恢复收件箱')

    def test_non_held_and_duplicate_resume_are_strict_noops(self):
        t = self.mk('approved', title='排队')
        code, cur = self.t.pause_one_task(t, False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('not_held', 'approved', None))
        self.assertEqual(self.t.inbox_items(t['id']), [])
        code, cur = self.t.pause_one_task(t, True)
        self.assertEqual((code, cur.get('held'), cur.get('held_from')), ('paused', True, 'approved'))
        code, cur = self.t.pause_one_task(cur, True)
        self.assertEqual((code, cur.get('held'), cur.get('held_from')), ('already_held', True, 'approved'))
        code, cur = self.t.pause_one_task(cur, False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('resumed', 'approved', False))
        n = len(self.t.inbox_items(t['id']))
        code, cur = self.t.pause_one_task(cur, False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('not_held', 'approved', False))
        self.assertEqual(len(self.t.inbox_items(t['id'])), n)
        # 停工期间被回复变成 approved：复工只清 held 保持当前状态，不写收件箱
        w = self.mk('waiting', title='等答复')
        self.t.pause_one_task(w, True)
        self.t.update(w['id'], status='approved', _from='waiting')
        code, cur = self.t.pause_one_task(self.t.load(w['id']), False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('resumed', 'approved', False))
        self.assertEqual(self.t.inbox_items(w['id']), [])

    def test_chat_task_resume_returns_approved_without_delivery_inbox(self):
        chat = self.mk('running', title='对话')
        self.t.update(chat['id'], _force=True, chat='p2p:oc_p')
        code, cur = self.t.pause_one_task(chat, True)
        self.assertEqual((code, cur['status'], cur.get('held_from')), ('paused', 'waiting', 'running'))
        code, cur = self.t.pause_one_task(cur, False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('resumed', 'approved', False))
        self.assertEqual(self.t.inbox_items(chat['id']), [], '对话轮复工不写交付恢复收件箱')
        job = self.mk('running', title='交付')
        self.t.pause_one_task(job, True)
        code, cur = self.t.pause_one_task(self.t.load(job['id']), False)
        self.assertEqual((code, cur['status'], cur.get('held')), ('resumed', 'approved', False))
        self.assertTrue(any(x.get('cls') == self.t.RECOVERY_CLS for x in self.t.inbox_items(job['id'])))

    def test_prewrite_guards_for_ended_schedule_and_need_root(self):
        for st in ('done', 'failed', 'lost', 'cancelled', 'closed'):
            t = self.mk(st, title='结束-' + st)
            code, cur = self.t.pause_one_task(t, True)
            self.assertEqual((code, cur.get('held')), ('ended', None), st)
            code, cur = self.t.pause_one_task(self.t.load(t['id']), False)
            self.assertEqual((code, cur['status'], cur.get('held')), ('ended', st, None), st)
        sch = self.mk('approved', title='定时', schedule='proj#S1')
        code, cur = self.t.pause_one_task(sch, True)
        self.assertEqual((code, cur.get('held')), ('schedule', None))
        root = self.t.create_need_root(str(self.e.repo), '需求根', '原话', {'message_id': 'om_root'})
        code, cur = self.t.pause_one_task(root, True)
        self.assertEqual((code, cur.get('held')), ('need_root', None))

    def test_terminal_task_with_stale_held_clears_held_and_returns_ended(self):
        """终态任务残留旧 held=True：pause_one_task(t, True) 先清 held 再回 ended，不再误返回 already_held。"""
        for st in ('done', 'cancelled', 'failed', 'lost', 'rejected', 'expired'):
            with self.subTest(status=st):
                t = self.mk(st, title='终态-' + st)
                self.t.update(t['id'], _force=True, held=True, held_from='running')
                code, cur = self.t.pause_one_task(t, True)
                self.assertEqual(code, 'ended')
                self.assertFalse(cur.get('held')); self.assertIsNone(cur.get('held_from'))
                loaded = self.t.load(t['id'])
                self.assertFalse(loaded.get('held')); self.assertIsNone(loaded.get('held_from'))
                self.assertEqual(loaded['status'], st)

    def test_positive_active_tasks_pause_resume_and_already_held(self):
        """未 held 的 pending/approved/waiting/running 正常置停；已 held 的进行中任务再停仍回 already_held，复工正常。"""
        for st in ('pending', 'approved', 'waiting'):
            with self.subTest(status=st):
                t = self.mk(st, title='停-' + st)
                code, cur = self.t.pause_one_task(t, True)
                self.assertEqual((code, cur.get('held')), ('paused', True))
                code, cur = self.t.pause_one_task(self.t.load(t['id']), True)
                self.assertEqual(code, 'already_held')
                code, cur = self.t.pause_one_task(self.t.load(t['id']), False)
                self.assertEqual((code, cur.get('held')), ('resumed', False))
        real_stop = self.t.stop; self.t.stop = lambda t: None
        self.addCleanup(setattr, self.t, 'stop', real_stop)
        r = self.mk('running', title='停在跑的')
        code, cur = self.t.pause_one_task(r, True)
        self.assertEqual((code, cur['status'], cur.get('held'), cur.get('held_from')), ('paused', 'waiting', True, 'running'))
        code, cur = self.t.pause_one_task(self.t.load(r['id']), True)
        self.assertEqual(code, 'already_held')


if __name__ == '__main__':
    unittest.main()
