"""3.0 的组织规矩：主控唯一对话、项目经理按方案派活（这里多是 3.19 以前登记的老方案：拆小并行、收口；一个负责人的版本见 test_one_lead.py）、回执、看板、停工、内部标记不外露、额度写剩余。

Input:  test_accept_flow 的临时实例（Claude、systemd、lark-cli 都是假的），team.strict 打开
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

    def setUp(self):
        self.e = A.Inst(self, lambda c: c.__setitem__('team', {'strict': True}))
        self.e.open_gate()   # 5.0：派活闸门按项目开，默认不设；这里测的是闸门，显式打开
        self.b, self.t = self.e.b, self.e.t
        if self.LEGACY: legacy(self.b, self)
        self.seed = self.e.task(status='done')   # 有 proj 这个项目
        self.t.update(self.seed['id'], posted=99)

    def layers(self, ctrl, pm):
        """ctrl：主控聊天依次要回的话，用完回 [不回]。pm：主负责人（成员）在自己的任务里依次交的话（老写法的标记，由 legacy_marks 翻成命令，
        经 task_cmd 当场办）；一轮话在主控把活交给它、它的任务跑起来之后办。"""
        c = list(ctrl)
        self.e.lead_script[:] = list(pm)
        self.e.respond = lambda prompt, env, cmd: (c.pop(0) if c else '[不回]')

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        return ev

    def new(self):
        return [t for t in self.t.all_tasks() if t['id'] != self.seed['id'] and not t.get('chat')]   # 负责人被叫起来的对话轮（chat）不算派出去的活

    def by(self, title): return [t for t in self.new() if t['title'] == title][-1]
    def said(self): return '\n'.join(c for a, _, c in self.e.sent if a == 'reply')
    def pm_prompts(self):
        """主负责人收件箱里收到的话（5.0：没有项目经理会话，交给负责人的原话和留言都写进它任务的收件箱）。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        return [x['text'] for t in self.t.all_tasks() if m and t.get('member') == m['name'] for x in self.t.inbox_items(t['id'])]


class ReplayTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def test_morning(self):
        """主人一句话 → 主控转交（多行备注）→ 项目经理先方案后派工 → 多个任务 → 主控转述。主人私聊里没有项目经理直接说话。"""
        all_ = PLAN + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '乙', 'src/b') + block(self.e.repo, '丙', 'src/c', '甲') + block(self.e.repo, '收口', deps='甲、乙、丙', closing=True)
        self.layers(['好，转了。\n[转交] proj\n目标：三个问题\n边界：不碰后端', 'CTRL-方案定了，四个任务'],
                    ['PM-方案在这。\n' + all_ + '[看板] 已派\n[交接]\n现状：HAND-1'])
        self.say('这些优先安排开工吧')
        p = self.pm_prompts()[0]
        self.assertIn('边界：不碰后端', p); self.assertIn('这些优先安排开工吧', p)
        self.assertEqual([t['title'] for t in self.new()], ['甲', '乙', '丙', '收口'])
        for t in self.new(): self.assertNotIn('[派活]', t['brief']); self.assertNotIn('HAND-1', t['brief'])
        out = self.said()
        self.assertIn('CTRL-方案定了', out)
        for w in ('PM-方案在这', '【proj】', '[看板]', '[交接]', 'HAND-1', '[方案]', '[转交]'): self.assertNotIn(w, out)
        self.assertIn('HAND-1', self.b.team.last_handoff('proj:proj:p2p:oc_p'))
        self.assertTrue(any('PM-方案在这' in s['prompt'] for s in self.e.streams if 'FCB_LAYER' not in s['env']), '主控要收到项目经理的话')
        # 下一句话仍进主控，不被项目经理接走
        n = len(self.pm_prompts()); self.layers(['CTRL-在'], []); self.say('不是先定方案吗')
        self.assertEqual(len(self.pm_prompts()), n); self.assertIn('CTRL-在', self.said())
        self.layers(['CTRL-前缀也进主控'], []); self.say('proj：进度呢')   # 写项目名也先到主控
        self.assertEqual(len(self.pm_prompts()), n); self.assertIn('CTRL-前缀也进主控', self.said())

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
        self.assertEqual(len([p for p in self.pm_prompts() if '做甲' in p]), 1)

    def test_bad_handover_is_not_silent(self):
        self.layers(['LIE-转了\n[转交] nosuch 做', '没转成：没有这个项目'], [])
        self.say('开工')
        self.assertNotIn('LIE', self.said()); self.assertIn('没转成', self.said())
        self.assertTrue(any('[服务回执]' in s['prompt'] and 'nosuch' in s['prompt'] for s in self.e.streams))

    def test_two_handovers(self):
        other = self.e.work / 'other'; A.git_repo(other, self.e.base / 'other.git'); self.e.seed_lead(other, '负责人乙')
        self.layers(['[转交] proj 甲事\n[转交] ' + str(other) + ' 乙事'], ['收到', '收到'])
        self.say('开工')
        ps = '\n====\n'.join(self.pm_prompts()); self.assertIn('甲事', ps); self.assertIn('乙事', ps); self.assertIn('项目 other', ps)

    def test_pm_needs_plan_title_files(self):
        for body, why in ((block(self.e.repo, '甲', 'src/a'), '没有登记过方案'), (PLAN + block(self.e.repo, '丁', 'src/a'), '不在方案'),
                          (PLAN + block(self.e.repo, '甲'), '没写“文件'), (PLAN + block(self.e.repo, '甲', '.'), '整个仓库')):
            self.e.streams.clear(); self.layers(['[转交] proj 做'], [body, '没派成'])
            self.say('开工')
            self.assertEqual(self.new(), [], why)
            self.assertTrue(any('[服务回执]' in p and why in p for p in self.pm_prompts()), why)

    def test_partial_success_kept_not_repeated(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '乙'), '改好了\n' + block(self.e.repo, '乙', 'src/b')])
        self.say('开工')
        self.assertEqual([t['title'] for t in self.new()], ['甲', '乙'])

    def test_third_review_needs_owner(self):
        """评审一个方案最多两轮：取消的、失败的不算；第三轮退回，写了主人同意才放行。"""
        pl = "[方案] 整改\n版本: 1.0\n任务:\n- 评一 | |\n- 评二 | |\n- 评三 | |\n- 评四 | |\n"
        rv = lambda x: block(self.e.repo, x).replace('角色: 开发', '角色: 评审')
        self.layers(['[转交] proj 做'], [pl + rv('评一') + rv('评二') + rv('评三'), '[不回]'])
        self.say('开工')
        self.assertEqual([t['title'] for t in self.new()], ['评一', '评二'])
        self.assertTrue(any('[服务回执]' in p and '评审过 2 轮' in p for p in self.pm_prompts()))
        self.t.update(self.by('评一')['id'], _force=True, status='failed')
        self.layers(['[转交] proj 做'], [rv('评三')]); self.say('开工')
        self.assertEqual(self.by('评三')['title'], '评三')
        ok = rv('评四').replace('角色: 评审', '角色: 评审\n再审: 主人同意')
        self.layers(['[转交] proj 做'], [rv('评四'), ok]); self.say('开工')
        self.assertEqual([t['title'] for t in self.new()], ['评一', '评二', '评三', '评四'])

    def test_redo_of_failed_task_keeps_written_model(self):
        b = block(self.e.repo, '甲', 'src/a').replace('角色: 开发', '角色: 开发\n模型: opus')
        self.layers(['[转交] proj 做'], [PLAN + b]); self.say('开工'); t = self.by('甲'); self.assertEqual(t['model'], 'sonnet')
        self.t.update(t['id'], _force=True, status='failed')
        self.layers(['[转交] proj 做'], [b]); self.say('重做'); self.assertEqual(self.by('甲')['model'], 'opus')

    def test_coworker_still_needs_approval(self):
        self.layers([block(self.e.repo, '甲', 'src/a')], [])
        self.say('帮我改', sender=A.MATE, chat='oc_mate')
        self.assertEqual([t['status'] for t in self.new()], ['pending'])


    def test_fixed_block_in_report_turn_is_dispatched(self):
        """回报那一轮有幂等键：第一块成、第二块没成，改好的那块照样派出去。"""
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        t = self.by('甲'); self.t.update(t['id'], status='done'); self.t.event(t['id'], 'done', '结论：PASS')
        self.layers([], [block(self.e.repo, '丙', 'src/c') + block(self.e.repo, '乙'), block(self.e.repo, '乙', 'src/b')]); self.e.tick()
        self.assertEqual(sorted(x['title'] for x in self.new()), sorted(['甲', '丙', '乙']))

    def test_rewrite_does_not_repeat_handover(self):
        self.layers(['[转交] proj 甲事\n[转交] nosuch 乙事', '[转交] proj 甲事再写一遍'], ['收到'])
        self.say('开工')
        self.assertEqual(len([p for p in self.pm_prompts() if '[主控转交]' in p]), 1)

    def test_coworker_plan_task_asks_owner(self):
        ev = self.e.ev('做', sender=A.MATE, chat='oc_g', ctype='group') if 'ctype' in A.Inst.ev.__code__.co_varnames else dict(self.e.ev('做', sender=A.MATE, chat='oc_g'), chat_type='group')
        self.b.team.save_plan('proj', '整改', '任务:\n- 甲 | src/a |\n')
        out = self.b.task_directive(dict(ev, pm='proj'), block(self.e.repo, '甲', 'src/a'))
        self.assertEqual(self.by('甲')['status'], 'pending'); self.assertIn('权限请求', out)

    def test_interim_pm_result_is_not_lost(self):
        self.b.run_claude = self.fake_run
        self.b.handle(dict(self.e.ev('做'), pm='proj', pm_key='proj:proj:p2p:oc_p', no_route=True))
        self.assertEqual([t['title'] for t in self.new()], ['甲'])

    def fake_run(self, key, s, prompt, *a, on_extra=None, **k):
        if on_extra: on_extra('先登记方案、派甲。')   # 中间那次 result 的话照发
        return legacy_marks.lines(self.b, PLAN + block(self.e.repo, '甲', 'src/a') + '\n[不回]', True)

class LostDispatchTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    """2026-11-24：主控命令行留言叫起项目经理，它写的三条 [派活] 被悄悄丢掉，“已派”却投给了主控，流程停了一小时没人知道。"""
    def send(self, pm, ctrl=()):
        self.layers(list(ctrl), pm)
        self.t.dl.submit(self.t, {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': False, 'hop': 1}, '项目经理 proj', '留言', '合好了，接着派', extra={'via': 'cli'})
        for _ in range(3):
            st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()

    def test_dispatch_returned_and_nothing_lands(self):
        self.send([PLAN + block(self.e.repo, '甲', 'src/a') + '[/派活]\n[投递 主控 节点]\nALREADY-派了\n[/投递]\n[看板] 已派甲', '[投递 主控 问题]\nNEED-要派甲'])
        self.assertEqual(self.new(), [])
        self.assertTrue(any('[服务回执]' in p and '[派活]' in p for p in self.pm_prompts()))
        txt = json.dumps(self.t.dl.load(self.t), ensure_ascii=False)
        self.assertNotIn('ALREADY', txt); self.assertIn('NEED-要派甲', txt)
        self.assertNotIn('已派甲', json.dumps(self.b.team.load(), ensure_ascii=False))

    def test_stubborn_pm_controller_told(self):
        x = PLAN + block(self.e.repo, '甲', 'src/a') + '[/派活]\n[投递 主控 节点]\nALREADY-派了'
        self.send([x, x, x])
        txt = json.dumps(self.t.dl.load(self.t), ensure_ascii=False)
        self.assertEqual(self.new(), []); self.assertNotIn('ALREADY', txt); self.assertIn('没有派出去', txt)

    def test_hop_limit_tells_ctrl_not_owner(self):
        """3.32（#109）起：超跳的留言不再把写给项目经理的原话转给主人；回执告诉主控没送到，由它在回复里自己跟主人说。"""
        out = self.t.dl.submit(self.t, {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': False, 'hop': 3}, '项目经理 proj', '留言', 'STAGED')
        r = self.t.dl.load(self.t)[-1]; self.assertEqual(r['to']['to'], '记录'); self.assertIn('没送到', out); self.assertIn('用你自己的话', out)
        self.b.delivery_tick(); self.e.drain(); self.assertNotIn('STAGED', self.e.out())

    def test_stall_told_once(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工')
        t = self.by('甲'); self.t.update(t['id'], _force=True, status='done')
        posts = []; self.b.owner_post = lambda c, text, key=None, tries=0: (posts.append(text), ('feishu', True))[1]
        self.b.STALL_AFTER_S = -1; self.b.stall_tick(); self.assertEqual(posts, [])
        s = self.b.stall_seen['proj']; self.b.stall_seen['proj'] = (s[0], s[1] - 300)
        self.b.stall_tick(); self.b.stall_tick()
        self.assertEqual(len(posts), 1); self.assertIn('乙', posts[0]); self.assertNotIn('甲', posts[0].split('没派')[1].split('）')[0])
        self.t.update(t['id'], _force=True, status='running'); self.b.save(self.b.STALL_FILE, {}); self.b.stall_tick(); self.assertNotIn('proj', self.b.stall_seen)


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

    def test_receipt_asks_rewrite(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a', brief='照着做'), PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工')
        self.assertEqual([t['title'] for t in self.new()], ['甲']); self.assertTrue(any('[服务回执]' in p and '任务书缺' in p for p in self.pm_prompts()))


class FollowPlanTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    """主人 2026-11-24 同意：主控办完项目经理请办的事，项目经理按主人交代过的方案接着派。三个条件：主人私聊交代、方案已登记、任务在方案里列明。"""
    P2 = '[方案] 发版\n版本: 1.1\n另开: 测试用\n任务:\n- 打包 | src/p |\n- 发 stable | src/s |\n[/方案]\n'
    def start(self, ctrl, pm, plan=None):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        t = self.by('甲'); self.t.update(t['id'], status='done'); self.t.event(t['id'], 'done', '结论：PASS')
        self.layers(ctrl, [(self.P2 if plan is None else plan) + '[投递 主控 节点]\n请合并'] + pm)
        self.e.tick()
        for _ in range(4):
            st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()

    def titles(self): return [t['title'] for t in self.new()]
    def rel(self, title, extra=''):
        return block(self.e.repo, title, 'src/p').replace('方案: 整改', '方案: 发版').replace('角色: 开发', '角色: 开发' + extra)

    def test_continues_without_owner_word(self):
        self.start(['[转交] proj\n合好了 abc'], [self.rel('打包') + '[/派活]\n[看板] 已派打包'])
        self.assertEqual(self.titles(), ['甲', '打包']); x = self.by('打包')
        self.assertEqual(x['status'] in ('approved', 'running'), True); self.assertTrue(x['requester']['owner'])
        turn = [s for s in self.e.streams if '合好了 abc' in s['prompt']][-1]
        self.assertEqual(turn['env']['FCB_OWNER'], '0')                                    # 那一轮本身不带主人权限

    def test_unlisted_stable_budget_review_refused(self):
        for title, extra, why in (('丁', '', '不在方案'), ('发 stable', '', '正式发布'), ('打包', '\n预算: 50', '预算'), ('打包', '\n再审: 主人同意', '--review-again')):
            with self.subTest(title + extra):
                self.setUp()
                self.start(['[转交] proj\n合好了'], [self.rel(title, extra), '[投递 主控 问题]\n要点头'])
                self.assertEqual(self.titles(), ['甲'])
                self.assertTrue(any('[服务回执]' in p and why in p for p in self.pm_prompts()), why)

    def test_adhoc_job_registered_and_dispatched_in_follow_turn(self):
        """#77：主人交代的链条里，主控转回来要加一件临时小活：项目经理当轮登记“临时”方案并派出去，不再来回打转。"""
        adhoc = '[方案] 推 IndexNow\n版本: 临时\n任务:\n- 推送 | src/p |\n[/方案]\n'
        b = self.rel('推送').replace('方案: 发版', '方案: 推 IndexNow')
        self.start(['[转交] proj\n再推一下 IndexNow'], [adhoc + b])
        self.assertEqual(self.titles(), ['甲', '推送'], [p[-600:] for p in self.pm_prompts() if '[服务回执]' in p])
        self.assertFalse(any('[服务回执]' in p for p in self.pm_prompts()))

    def test_adhoc_refused_dispatch_lands_nothing(self):
        """#77 改法的边界：临时方案先登记，但派活被退回时，这次新登记的临时方案和看板都不落地；重写时重交同名方案不报错。"""
        adhoc = '[方案] 推 IndexNow\n版本: 临时\n任务:\n- 推送 | src/p |\n[/方案]\n'
        b = self.rel('推送', '\n预算: 50').replace('方案: 发版', '方案: 推 IndexNow')
        self.start(['[转交] proj\n再推一下 IndexNow'], [adhoc + b + '[/派活]\n[看板] BOARD-MARK'] * 3)
        self.assertEqual(self.titles(), ['甲'])
        p = self.b.team.plan_of('proj', '推 IndexNow')
        self.assertTrue(p is None or p.get('dropped'), p)
        self.assertNotIn('BOARD-MARK', json.dumps(self.b.team.load().get('notes') or {}, ensure_ascii=False))
        rec = [p for p in self.pm_prompts() if '[服务回执]' in p]
        self.assertTrue(rec and all('预算' in p for p in rec), rec)                              # 退回的是预算，不是“方案已有”之类
        self.assertFalse(any('临时活' in p for p in rec), rec)

    def test_plan_registered_in_follow_turn_does_not_count(self):
        self.start(['[转交] proj\n合好了'], [self.P2 + self.rel('打包'), self.P2 + '[投递 主控 问题]\n要点头'], plan='')
        self.assertEqual(self.titles(), ['甲'])
        self.assertEqual(self.b.team.vouched('proj', '发版'), [])

    def test_tonight_replay(self):
        """2026-11-24 那一晚：回报轮登记下一阶段、请主控合并；主控转回来，接着派；再请主控部署，再转回来，全程主人没说话。"""
        pl = '[方案] 预发\n版本: 1.2\n另开: 测试\n任务:\n- 打包 | src/p |\n- 实测 | src/q | 打包\n[/方案]\n'
        rel = lambda x: self.rel(x).replace('方案: 发版', '方案: 预发').replace('src/p', 'src/p' if x == '打包' else 'src/q')
        self.start(['[转交] proj：合好了', '[转交] proj 部署好了'], [rel('打包') + '[/派活]\n[投递 主控 节点]\n请部署', rel('实测')], plan=pl)
        for _ in range(4):
            st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()
        self.assertEqual(self.titles(), ['甲', '打包', '实测'])

    def test_dispatch_in_owner_turn_vouches_plan(self):
        self.b.team.save_plan('proj', '旧方案', '任务:\n- 戊 | src/e |\n- 己 | src/f |\n'); self.assertEqual(self.b.team.vouched('proj', '旧方案'), [])
        self.layers(['[转交] proj 继续'], [block(self.e.repo, '戊', 'src/e').replace('方案: 整改', '方案: 旧方案')]); self.say('继续')
        self.assertEqual(self.b.team.vouched('proj', '旧方案'), ['戊', '己'])

    def test_owner_chain_handover_keeps_owner_identity(self):
        """项目经理对主人原话的答复由主控转述：那一轮的 [转交] 照旧走主人身份的路。"""
        self.layers(['[转交] proj 做', '[转交] proj 接着'], ['有个问题要说', '收到'])
        self.say('开工')
        self.assertEqual([s['env']['FCB_OWNER'] for s in self.e.streams if s['env'].get('FCB_LAYER') == 'pm' and '[主控转交] 备注：接着' in s['prompt']], ['1'])

    def test_stray_handover_is_returned(self):
        t = self.e.task(owner=False, status='running'); self.layers(['[转交] proj 去办', 'CTRL-不转了'], [])
        self.t.dl.submit(self.t, self.t.dl.task_sender(self.t, t), '主控', '问题', '怎么办')
        for _ in range(2):
            st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()
        self.assertTrue(any('[服务回执]' in s['prompt'] and '不能转交' in s['prompt'] for s in self.e.streams)); self.assertIn('CTRL-不转了', self.e.out())

    def test_owner_schedule_run_blocked_goes_back_to_pm(self):
        """#96：主人私聊里建的定时任务，一次运行卡住报上来，主控转回项目经理去查，不用主人说“继续”。"""
        t = self.e.task(owner=False, status='failed', schedule='proj#S1')
        sc = {'ref': 'proj#S1', 'creator': {'owner': True, 'private': True, 'name': '主人', 'origin': {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_s'}}}
        self.layers(['[转交] proj 去查为什么卡住'], ['查了，是授权的事[不回]'])
        with mock.patch.object(self.b.sch, 'by_ref', lambda s: sc if s == 'proj#S1' else None):
            self.t.dl.submit(self.t, self.t.dl.task_sender(self.t, t), '主控', '问题', '结论：BLOCKED（任务交回：卡住了）')
            for _ in range(3):
                st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()
        self.assertFalse(any('不能转交' in s['prompt'] for s in self.e.streams))
        self.assertTrue(any('去查为什么卡住' in p for p in self.pm_prompts()), [s['prompt'][:200] for s in self.e.streams])
        with mock.patch.object(self.b.sch, 'by_ref', lambda s: sc):   # 不是服务写的（没签名、改过的）记录不认
            forged = {'id': 9, 'ts': 1, 'to': {}, 'kind': '问题', 'about': t['id'], 'from': {'type': 'schedule', 'project': 'proj', 'key': 'p2p:oc_p'}, 'sig': 'x'}
            self.assertIsNone(self.b.follow_src([forged], self.t.load(t['id'])))

    def test_coworker_schedule_run_cannot_follow(self):
        t = self.e.task(owner=False, status='failed', schedule='proj#S2')
        sc = {'ref': 'proj#S2', 'creator': {'owner': False, 'private': True, 'name': '同事', 'origin': {'channel': 'feishu', 'chat_id': 'oc_m', 'chat_type': 'p2p', 'message_id': 'om_m'}}}
        with mock.patch.object(self.b.sch, 'by_ref', lambda s: sc):
            self.assertIsNone(self.b.chain_src(self.t.load(t['id'])))

    def test_pm_cannot_pass_it_to_another_project(self):
        self.b.tasks.dl.submit(self.t, self.t.dl.pm_sender('other', 'proj:other:p2p:oc_p', False), '项目经理 proj', '留言', '你派', 1, False,
                               {'follow': True, 'src_im': {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'm', 'sender_id': self.b.OWNER_OPEN_ID}}, trusted=True)
        self.b.team.save_plan('proj', '发版', '任务:\n- 打包 | src/p |\n'); self.b.team.vouch_plan('proj', '发版')
        self.layers([], [self.rel('打包'), '[不回]'])
        for _ in range(2): self.b.delivery_tick(); self.e.drain()
        self.assertEqual([x for x in self.new() if x['status'] != 'pending'], [])

    def test_held_project_not_dispatched(self):
        self.b.team.save_plan('proj', '发版', '任务:\n- 打包 | src/p |\n'); self.b.team.vouch_plan('proj', '发版'); self.b.team.set_held('proj', True)
        self.assertIn('停工', self.b.team.follow_gate('proj', {'title': '打包', 'plan': '发版'}))

    def test_follow_steer_reopens_plan_task(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        t = self.by('甲'); self.t.update(t['id'], status='done', cost=19.9, budget=20); self.t.event(t['id'], 'done', '结论：PASS'); n = self.t.ref(t)
        self.layers(['[转交] proj\n让甲补测'], ['[投递 主控 节点]\n请安排补测\n[/投递]', f'[任务指令] {n} 补测 rewind'])
        self.e.tick()
        for _ in range(4):
            st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()
        t = self.by('甲'); self.assertIn(t['status'], ('approved', 'running')); self.assertEqual(t['budget'], 20)   # 不续预算
        box = open(os.path.join(self.t.tdir(t['id']), 'inbox.jsonl')).read()
        self.assertEqual(box.count('补测 rewind'), 1); self.assertIn('"owner": false', box)

    def follow(self, text, **kv):
        if '甲' not in self.titles():
            self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.jid = self.by('甲')['id']
        if self.t.load(self.jid)['status'] == 'approved': self.t.update(self.jid, status='running')
        self.t.update(self.jid, **dict({'status': 'done'}, **kv)); t = self.t.load(self.jid)
        errs, made = [], []
        ev = {'pm': 'proj', 'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'hop': 2, 'follow': True}
        self.b.follow_cmds(ev, text.replace('N', self.t.ref(t)), errs, made, 'k'); return self.t.load(self.jid), errs

    def test_follow_steer_limits(self):
        for text, kv, why in (('[任务指令] N 预算加到 50', {}, '预算'), ('[任务指令] N 放开验收测试', {}, '验收'), ('[任务指令] N 再测', {'checkpoint': True}, '检查点'),
                              ('[任务指令] N 再测', {'title': '发 stable'}, '正式发布'), ('[任务指令] N 合并好了\n发版: 照 docs/releasing.md 走完\n原因: 下一步', {'lead': True}, '发版'), ('[任务指令] N 再测', {'plan': ''}, '方案任务'), ('[任务指令] N 再测', {'project': 'other'}, '方案任务'),
                              ('[任务指令] N 再测', {'origin': {'channel': 'feishu', 'chat_id': 'oc_g', 'chat_type': 'group', 'message_id': 'm'}}, '方案任务')):
            with self.subTest(text + why):
                self.setUp(); t, errs = self.follow(text, **kv)
                self.assertTrue(errs and why in errs[0], errs); self.assertEqual(t['status'], 'done')
        self.setUp(); self.follow(''); self.t.update(self.jid, status='approved'); self.t.update(self.jid, status='running'); t, errs = self.follow('[任务指令] N 再测', status='waiting'); self.assertIn('等答复', errs[0])
        self.setUp(); self.follow(''); self.b.team.set_held('proj', True); t, errs = self.follow('[任务指令] N 再测'); self.assertIn('停工', errs[0])
        self.setUp(); t, errs = self.follow('[任务指令] N 合并好了，推 stable\n原因: 下一步', lead=True)   # 正文提发版不算（3.24 起只认 --release）：照转，负责人不凭正文发版
        self.assertEqual(errs, [])
        self.setUp(); t, errs = self.follow('[任务指令] N 合并好了，补一条回归测试\n原因: 下一步', lead=True)   # 主人没说话的这一轮，负责人的发版指令不转（3.19.5），别的照转
        self.assertEqual(errs, []); self.assertIn(t['status'], ('approved', 'running'))
        self.setUp(); t, errs = self.follow('[任务指令] N 合并好了，照发版规矩打 v2.0.0 标签、发 Release\n原因: 下一步')   # 老方案的任务照老规矩（3.19.6）
        self.assertEqual(errs, []); self.assertIn(t['status'], ('approved', 'running'))
        self.setUp(); t, errs = self.follow('[任务指令] N 补 2.0.0 的发版说明，先不要打 v2.0.0 标签和发 Release\n原因: 下一步', lead=True)   # 只提到发版的照转（3.19.7）
        self.assertEqual(errs, []); self.assertIn(t['status'], ('approved', 'running'))

    def test_release_asks(self):
        """认发版的指令：有“发版:”那一行的、明说发版动作的认；只提到发版说明、打标签功能、正式环境，或者说先不要发的不认（3.19.7）。"""
        yes = ('发版: 只发 beta', '  发版：照 docs/releasing.md 走完', '合并以后打 v2.2.0 标签、发 Release', '合并好了，推 stable', '没问题就发 beta', '发到 stable',
               'gh release create v3.21.0', 'git push origin v3.21.0', '打标签 v3.21.0', '建 Release', '推到生产', 'npm publish', '评审过了不用改，发 beta')
        no = ('补 3.21.0 的发版说明', '版本号写 3.18.0（本次发版号）', '起草 3.18.0 的 Release 说明', '评审必修 1：标签文字溢出', '正式静帧到了',
              '正式环境的用户不受影响', '等 3.18.0 发版以后再改', '客户打标签写成功那条', '只起草：不打标签、不发 Release', '不合并，不打 tag',
              '先不要打 v3.21.0 标签和发 Release', '还没发 beta', '开发版插件怎么装', 'CHANGELOG 写错了 v3.2.0 标签的 app/bridge.py', '对照标签 v3.2.0 的代码')
        self.assertEqual([x for x in yes if not self.b.team.asks_release(x)], [])
        self.assertEqual([x for x in no if self.b.team.asks_release(x)], [])

    def test_follow_steer_idempotent(self):
        self.follow('[任务指令] N 再测'); t, errs = self.follow('[任务指令] N 再测')
        self.assertEqual(errs, []); self.assertEqual(open(os.path.join(self.t.tdir(t['id']), 'inbox.jsonl')).read().count('再测'), 1)

    def test_sync_details(self):
        self.assertEqual(self.t.hook_env(True, True, 'c')['TZ'], 'Asia/Shanghai')
        self.follow(''); self.t.update(self.jid, status='approved', turn=0)
        open(os.path.join(self.t.tdir(self.jid), 'events.jsonl'), 'w').close()
        self.assertEqual(self.b.ftask_span(self.t.load(self.jid)), (0, 0)); self.assertIn('还没开工', self.b.ftask_meta([self.t.load(self.jid)])['desc'])

    def test_quiet_task_reserves_half(self):
        R = self.t.res; c = R.conf({}); G = R.GB; run = [{'id': 1, 'mem_est': 4 * G}]
        t = {'id': 2, 'mem_est': 3 * G}; snap = {'total': 16 * G, 'avail': R.floor({'total': 16 * G}, c) + 6 * G, 'mem_some': 0}
        self.assertFalse(R.admit(t, snap, run, [], c, [])[0]); self.assertTrue(R.admit(t, snap, run, [], c, [], lambda r: 0, {1})[0])
        with mock.patch.object(self.t, 'cpu_ns', lambda t: 5):
            self.assertFalse(self.t.quiet({'id': 9, 'turn': 1}, 1000)); self.assertFalse(self.t.quiet({'id': 9, 'turn': 1}, 1300)); self.assertTrue(self.t.quiet({'id': 9, 'turn': 1}, 1601))

    def test_other_marks_not_run(self):
        self.start(['[转交] proj\n合好了'], [f'[取消任务] {self.t.ref(self.seed)} 试试', '[不回]'])
        self.assertTrue(any('[服务回执]' in p and '[取消任务]' in p for p in self.pm_prompts()))

    def test_command_line_and_forged_records_do_not_follow(self):
        src = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_x', 'sender_id': self.b.OWNER_OPEN_ID}
        self.start([], []); n = len(self.new()); key = self.t.dl.KEY
        self.t.dl.KEY = None   # 命令行进程里没有签名的钥匙
        try: self.t.dl.submit(self.t, {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': True, 'hop': 1}, '项目经理 proj', '留言', '伪造', extra={'follow': True, 'src_im': src}, trusted=True)
        finally: self.t.dl.KEY = key
        self.layers([], [self.rel('打包'), '[不回]'])
        for _ in range(3):
            st = self.t.dl.limits(self.t); st['merge'] = {}; self.t.dl.limits_save(self.t, st); self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([t for t in self.new() if t['status'] != 'pending']), n)

    def test_tampered_record_loses_signature(self):
        self.b.tasks.dl.submit(self.t, {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': False, 'hop': 1}, '项目经理 proj', '留言', 'x', 1, False, {'follow': True, 'src_im': {'sender_id': 'a'}}, trusted=True)
        r = self.b.tasks.dl.load(self.t)[-1]; self.assertTrue(self.b.tasks.dl.follows(r))
        self.assertFalse(self.b.tasks.dl.follows(dict(r, src_im={'sender_id': 'b'}))); self.assertFalse(self.b.tasks.dl.follows({k: v for k, v in r.items() if k != 'sig'}))

    def test_coworker_chain_cannot_follow(self):
        self.assertIsNone(self.b.follow_src([{'id': 1, 'ts': 1, 'to': {}, 'kind': '节点', 'follow': True, 'from': {'type': 'pm', 'owner': True, 'key': 'proj:proj:p2p:oc_p'}, 'sig': 'x'}], None))
        self.assertFalse(self.b.follow_ok({'channel': 'feishu', 'sender_id': A.MATE, 'chat_type': 'p2p', 'message_id': 'm'}))
        self.assertFalse(self.b.follow_ok({'channel': 'feishu', 'sender_id': self.b.OWNER_OPEN_ID, 'chat_type': 'group', 'message_id': 'm'}))


class HoldTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def start(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a') + block(self.e.repo, '丙', 'src/c', '甲')])
        self.say('开工'); self.e.tick()

    def test_stop_and_resume(self):
        self.start()
        self.layers(['停了\n[停] proj'], []); self.say('乱七八糟，你先停')
        self.assertEqual(self.by('甲')['status'], 'waiting'); self.assertIn('停了', self.said())
        self.t.update(self.by('丙')['id'], deps=[]); self.e.tick()
        self.assertEqual(self.by('丙')['status'], 'approved', '停工期间不开新的')
        self.say('/resume proj')
        self.assertEqual(self.by('甲')['status'], 'approved'); self.assertTrue(self.t.inbox_items(self.by('甲')['id']))
        self.e.tick(); self.assertEqual(self.by('甲')['status'], 'running')

    def test_bare_stop_word(self):
        """主人只说一个“停”：不经过主控，程序直接停；同事说、没在干活时说，照常聊天。"""
        self.start(); n = len(self.e.streams); self.say('先停！')
        self.assertEqual((self.by('甲')['status'], len(self.e.streams)), ('waiting', n)); self.assertIn('停了', self.said())

    def test_stop_word_in_sentence_is_chat(self):
        self.start(); self.layers(['好'], []); self.say('停车场那个页面改一下')
        self.assertEqual(self.by('甲')['status'], 'running')

    def test_pm_cannot_hold(self):
        ev = dict(self.e.ev('x'), pm='proj')
        self.assertIn('没执行', self.b.hold_marks(ev, '[停] proj')); self.assertFalse(self.b.team.held('proj'))

    def test_coworker_cannot_stop(self):
        self.start(); self.layers(['[停] proj'], []); self.say('停', sender=A.MATE, chat='oc_mate')
        self.assertEqual(self.by('甲')['status'], 'running')


class BoardTest(Base):
    LEGACY = True   # 老方案：几个开发任务并行、收口
    def test_board_follows_state_and_only_when_changed(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        self.layers(['A', 'B', 'C'], [])
        self.say('进度'); self.say('进度2')
        ps = [s['prompt'] for s in self.e.streams if 'FCB_LAYER' not in s['env']]
        self.assertIn('进行中 甲', ps[-2]); self.assertIn('还没派：乙、丙、收口', ps[-2]); self.assertNotIn('[看板] 服务', ps[-1])
        self.assertNotIn('proj', (lambda p: p.split('消息原文')[-1])(self.mate()))

    def mate(self):
        self.say('嗨', sender=A.MATE, chat='oc_mate'); return self.e.streams[-1]['prompt']

    def test_small_task_done_is_absorbed(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        t = self.by('甲'); self.t.update(t['id'], status='done'); self.t.event(t['id'], 'done', '结论：PASS')
        n = len(self.e.sent); self.layers([], ['看过了']); self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertEqual([x[2] for x in self.e.sent[n:] if x[0] == 'reply'], [f"{self.t.ref(t)} 完成：甲（整改 1/1）"])   # 只有服务自己同步的那一行，没走模型
        self.assertEqual(self.t.load(t['id'])['posted'], len(self.t.events(t['id'])))

    def test_pm_dispatch_from_report(self):
        self.layers(['[转交] proj 做'], [PLAN + block(self.e.repo, '甲', 'src/a')]); self.say('开工'); self.e.tick()
        t = self.by('甲'); self.t.update(t['id'], status='done'); self.t.event(t['id'], 'done', '结论：PASS')
        self.layers([], ['过\n' + block(self.e.repo, '乙', 'src/b') + block(self.e.repo, '丙', 'src/c', '甲')]); self.e.tick()
        self.assertEqual([x['title'] for x in self.new()], ['甲', '乙', '丙'])

    def test_pm_owner_request_goes_through_controller(self):
        self.layers(['[转交] proj 做', 'CTRL-要你定一件事'], ['[投递 主人 方向]\nPM-ASK 要不要做'])
        self.say('开工')
        self.assertIn('CTRL-要你定一件事', self.said()); self.assertNotIn('PM-ASK', self.e.out())


class VisibleTest(Base):
    def test_silent_variants(self):
        v = self.b.team.visible
        for x in ('[不回]', ' [不回] \n', '[不回]。', '[不回]\n[看板] x', '[处理掉] 小改'): self.assertEqual(v(x), '', x)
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
        for d, w in ((30, '不到 1 分钟后刷新'), (3600, '1 小时后刷新'), (6480, '1 小时 48 分后刷新'), (180000, '2 天 2 小时后刷新')):
            self.assertIn('剩 21%，' + w, f(q(now + d), now))
        self.assertIn('已经刷新', f(q(now - 5), now)); self.assertEqual(f({}, now), '')
        self.assertNotIn('前的数据', f(q(now + 60), now)); self.assertIn('1 小时前的数据', f(q(now + 60, now - 3600), now))


if __name__ == '__main__':
    unittest.main()
