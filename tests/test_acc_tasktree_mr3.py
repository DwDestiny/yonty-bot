"""任务树 MR3（问进度拦截；归属信号；移动和作废）验收：只按 contract.frozen.md §4.1“公开入口记号”、§4.5 MR3 第 1–26 句、§7 和文末主幕僚裁定写，不看实现。

Input:  test_accept_flow.Inst 的临时实例，开了假 IM（channels.fake.enabled=true）：主人的话只从 E12 进，主人收到了什么看假 IM 的 outbox；
        主控的台词（T2）经套接字交进这一轮的收件格、命令在这一轮里真的跑（照 test_ops_cmds.Harness）；成员在自己的任务里交的命令（T1、T3）
        是带 FCB_TASK_ID 的 tasks.py 子进程；要字段就读 state/tasks/<内部号>/task.json、inbox.jsonl 和 events.jsonl
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写；不联网，不连 IM，不起任何智能体

覆盖和不覆盖（都在各条的文件头句子后面点着）：
- 写了：句 2–21、23、25、26 的主要部分；句 22 的 project_forward 关断；“单纯问进度”的反例按 MR3 开工前裁定 1 另放一张表。
- 裁定 1 收窄了“纯进度”：句 24 里带“好的 / 嗯 / 在吗”这类多余内容的例子不按旧稿当纯进度；服务替答的正例用主干封闭短句表里的说法。
  句 1 的“我看到任务里说完成了？”也不按旧稿放宽成纯进度，覆盖在混合说法反例表旁的问法边界里。
- 没写：场景回放那一幕（“MR3 起改主人看得到的行为要在 test_scenario_day.py 加一幕”是实现侧的交付要求，本文件不替代它）。
"""
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_acc_noclaude_chat as NC  # noqa: E402
from bases import OWNER  # noqa: E402
from test_accept_flow import MATE  # noqa: E402

CHAT = 'oc_p'
LEAD = '负责人'
S1 = '把登录改成手机号'
S2 = '重写价格表'
TITLE = '补 PRD 第 1、2 节'
TITLE2 = '整理英文官网'
ADD = '验证码改用阿里云'
REPORT = '结论：验证码方案已定\n\n正文第一段'

# MR3 开工前裁定 1 的反例：句子里还有追加指令、要东西、问历史、问原因，哪怕前半句是在问进度，也整句送成员。
# 前两句是主人在线上真实问过的话（#213），其余按同一说话方式补；验收只认行为，不认“看起来像问句”。
MIXED_OWNER_LINES = [
    '现在做到哪了？顺便把结果发我一份',
    '之前我们聊了什么',
    '你上次跟我说到哪了',
    '完成了？那把文案也改了',
    '完成了？顺便把验证码改成阿里云',
    '怎么样了？官网也做成英文',
    '进度如何，顺便把验证码改成阿里云',
    '好了吗？好了就把文案改一下',
    '怎么样了？没问题的话把官网也做成英文',
    '为什么这么改？',
    '你用了什么方案？',
    '这个方案为什么这么定，是因为之前改过吗',
    '做完了吗？做完就把分支合并了',
    '进展怎么样，另外别忘了更新文档',
]

PURE_PROGRESS_LINES = ['现在做到哪了？', '进展如何？', '做完了吗', 'is it done?', 'status?']


def bash(cmd): return {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': cmd}}]}}


def last_json(r):
    """一条 tasks.py 命令的回执（标准输出最后一行）；不是 JSON 就把原话带回来。"""
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError): return {'ok': None, 'raw': (r.stdout + r.stderr).strip()[-300:]}


class Base(NC.Base):
    """没装 Claude 那份验收的底座（临时实例、假 agy）加假 IM。造场景用夹具和实例自己的任务模块；断言只经 E3、E12、T1–T6 和任务记录。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}

    def setUp(self):
        super().setUp()
        self.fake = self.b.channels.get("fake")
        self.outs = []

    def receive(self, text, mid=None, **kw):
        """从假 IM 发一句（E12）。默认是主人在私聊发；测同事时显式传 sender。"""
        kw.setdefault('sender', OWNER); kw.setdefault('chat', CHAT); kw.setdefault('chat_type', 'p2p')
        if mid: kw['message_id'] = mid
        msg = self.fake.receive(text, **kw); self.e.drain()
        return msg

    def ask(self, text, **kw):
        """发一句（E12），返回这以后假 IM 里 bot 发出的话（“在想”不算）。"""
        n = len(self.fake.outbox())
        self.receive(text, **kw)
        return '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n:] if r.get('op') not in ('thinking_on', 'thinking_off'))

    def script(self, turns):
        """主控每一轮的台词：[(回复, [(参数, 标准输入)…])]，命令在这一轮里真的跑（E3）。turns 是清单，后面还能往上添；返回它。"""
        srv = self.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith('linux') else None, srv.close()))
        self.addCleanup(self.b.ungrant, os.getpid()); self.b.BOX_WAIT = 0.5
        def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None):
            self.e.streams.append({'cmd': list(cmd), 'prompt': prompt})
            text = self.e.do_marks(self.e.respond(prompt, env, cmd), env)
            return {'result': text, 'session_id': 's-acc', 'usage': {}, 'total_cost_usd': 0}, text, 0, ''
        def respond(prompt, env, cmd):
            text, calls = (turns.pop(0) if turns else ('[不回]', []))[:2]
            tok = env.get('FCB_BOX')
            if calls:
                self.b.grant(os.getpid(), {'key': 'x', 'box': tok})
                self.b.box_expect(tok, bash(' && '.join('python3 tasks.py ' + ' '.join(shlex.quote(x) for x in a) for a, _ in calls)))
                for a, s in calls:
                    self.outs.append(subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *a], input=s, capture_output=True, text=True,
                                                    env=self.e.clean_env(), timeout=60))
                self.b.ungrant(os.getpid())
            return text
        self.e.respond = respond
        self.b.stream_claude = stream
        return turns

    def records(self):
        """实例里每条任务记录（state/tasks/<内部号>/task.json），按内部号。"""
        return {int(p.parent.name): json.loads(p.read_text(encoding='utf-8'))
                for p in sorted((self.e.inst / 'state' / 'tasks').glob('*/task.json'))}

    def inbox(self, tid):
        p = self.e.inst / 'state' / 'tasks' / str(tid) / 'inbox.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def roots(self): return [t for t in self.records().values() if t.get('kind') == '需求']
    def kids(self, rid): return [t for t in self.records().values() if (t.get('tree') or {}).get('parent') == rid]

    def one_root(self):
        rs = self.roots()
        self.assertEqual(len(rs), 1, f'要正好建成一件需求根（kind=需求）：{rs!r}')
        return rs[0]

    def as_task(self, tid, *args, input=''):
        """成员在自己的任务里交一条命令（T1、T3）。返回 CompletedProcess。"""
        self.b.grant(os.getpid(), {'task': tid})
        try:
            return subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *args], input=input, capture_output=True, text=True,
                                  env=self.e.clean_env(FCB_TASK_ID=tid), cwd=str(self.e.inst), timeout=60)
        finally: self.b.ungrant(os.getpid())

    def handoff_root(self, mid='om_need1', text=S1, title=TITLE, extra=(), memo=''):
        """主控交 handoff --to 负责人（T2），主人那句从假 IM 进。返回 (根, 根下的第一件工作节点)。"""
        self.script([('好', [(['handoff', '--to', LEAD, *extra, '--title', title], memo)])])
        self.receive(text, mid=mid)
        root = self.one_root(); kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'根下要正好有一件工作节点：{kids!r}')
        return root, kids[0]

    def handoff_pair(self):
        """两件已经存在的并行需求：都经 handoff --need new 建，返回 [(根, 第一件工作节点)]。"""
        turns = self.script([])
        turns.append(('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE], '')]))
        self.receive(S1, mid='om_pair1')
        turns.append(('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE2], '')]))
        self.receive(S2, mid='om_pair2')
        rs = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(rs), 2, f'要正好有两件根：{rs!r}')
        return [(r, self.kids(r['id'])[0]) for r in rs]

    def child(self, parent, title='子任务', status='approved', member=LEAD, **kw):
        """挂在 parent 下的一个任务节点（造树用）。"""
        return self.e.task(title=title, status=status, member=member, thing=kw.pop('thing', f'成员-{member}'), tree={'parent': parent['id']}, **kw)

    def finish(self, task, report=REPORT, at=None):
        """把一个节点造成已结束，并留下一份完成报告。返回结束后的记录。"""
        when = at or time.time()
        self.t.update(task['id'], status='done', finished=when, updated=when, _force=True, _touch=False)
        self.t.event(task['id'], 'done', report, body=report)
        return self.records()[task['id']]

    def start(self, task):
        self.t.update(task['id'], status='running', turn=(task.get('turn') or 0) or 1, launched=time.time(), _force=True)
        return self.records()[task['id']]

    def waiting(self, task, question='用阿里云还是腾讯云？'):
        self.t.update(task['id'], status='waiting', _force=True)
        self.t.event(task['id'], 'question', question, body=question)
        return self.records()[task['id']]

    def origins(self, root):
        return ((self.records()[root['id']].get('need') or {}).get('origin') or [])

    def origin_row(self, root, text):
        return [x for x in self.origins(root) if x.get('text') == text]

    def ref(self, task):
        return self.t.ref(self.records()[task['id']])

    def assert_no_progress_intercept(self, out):
        """主人这句话不该被服务用一段进度回答截走。未来“记到哪件根”的回执不含这些进度回答的标记。"""
        self.assertNotRegex(out, r'进展记录|最近进展|现在进行中|现在排队|已经完成', out)

    def append_origin(self, root, text, idem):
        """造场景：根上已经归属了一条主人原话。"""
        src = {'channel': 'fake', 'chat_id': CHAT, 'message_id': idem}
        self.t.append_need_origin(self.records()[root['id']], text, src, idem)
        return self.origin_row(root, text)[-1]


class MixedOwnerWordsTest(Base):
    """MR3 开工前裁定 1：混合说法不截、不拆、不吞。【E12、E3、T3】"""

    def test_mixed_progress_history_reason_and_instruction_lines_reach_the_inbox_whole(self):
        """至少 10 句主人的真实混合说法：问进度+追加指令、问历史、问原因；每一句都不被服务截走，整句逐字进收件箱。"""
        root, node = self.handoff_root()
        node = self.start(node)
        nstreams = len(self.e.streams)
        for i, words in enumerate(MIXED_OWNER_LINES):
            with self.subTest(words=words):
                before = len(self.inbox(node['id']))
                out = self.ask(f'{LEAD}：{words}', mid=f'om_mix{i}')
                rows = [x for x in self.inbox(node['id'])[before:] if x.get('text') == words]
                self.assertEqual(len(rows), 1, f'整句要逐字进收件箱：{self.inbox(node["id"])!r}；主人看到：{out!r}')
                self.assertTrue(rows[0].get('owner'), '主人的话带主人身份')
                self.assert_no_progress_intercept(out)
        self.assertEqual(len(self.e.streams), nstreams, '直达成员的话不起主控的模型')
        texts = [x.get('text') for x in self.inbox(node['id'])]
        for words in MIXED_OWNER_LINES: self.assertIn(words, texts)

    def test_the_seen_it_done_wording_is_not_a_pure_progress_question(self):
        """裁定 1 对照：句 1 旧例“我看到任务里说完成了？”带额外内容，不按纯进度替答，整句送成员。"""
        root, node = self.handoff_root()
        node = self.start(node)
        words = '我看到任务里说完成了？'
        out = self.ask(f'{LEAD}：{words}', mid='om_seen_done')
        self.assertIn(words, [x.get('text') for x in self.inbox(node['id'])], out)
        self.assert_no_progress_intercept(out)


class PureProgressAnswerTest(Base):
    """句 2、5、6：纯进度由服务照任务树答。【E12、E3、T3】"""

    def test_task_ref_progress_answer_is_the_tree_shape_without_inbox_or_model(self):
        """句 5：主人发 短名#N 怎么样了：主控的模型没被起；没有收件箱多东西；回答以根目标开头、一行一个节点、末尾是最近报告结论。"""
        root, node = self.handoff_root()
        node = self.finish(node)
        before_tasks = len(self.records()); before_inbox = len(self.inbox(node['id'])); nstreams = len(self.e.streams)
        out = self.ask(f'{self.ref(node)} 怎么样了', mid='om_progress_ref')
        self.assertEqual(len(self.records()), before_tasks, '问进度不建任务')
        self.assertEqual(len(self.inbox(node['id'])), before_inbox, '问进度不进收件箱')
        self.assertEqual(len(self.e.streams), nstreams, '主控的模型没被起')
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        self.assertTrue(lines, '主人要收到一段进度回答')
        self.assertIn(TITLE, lines[0], f'回答以根目标开头：{lines!r}')
        self.assertEqual(len([l for l in lines if self.ref(node) in l]), 1, f'一行一个节点：{lines!r}')
        self.assertIn('结论：验证码方案已定', lines[-1], f'末尾是最近一份报告结论：{lines!r}')

    def test_project_progress_answer_has_one_line_for_each_open_root(self):
        """句 6：同样的问句点到恰好一个项目：服务答这个项目在办的每件根各一行。"""
        pair = self.handoff_pair()
        for _root, node in pair: self.finish(node)
        proj = pair[0][0].get('project') or 'proj'
        nstreams = len(self.e.streams); before_inboxes = {t['id']: len(self.inbox(t['id'])) for t in self.records().values()}
        out = self.ask(f'{proj} 怎么样了', mid='om_progress_project')
        self.assertEqual(len(self.e.streams), nstreams, '主控的模型没被起')
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        for root, _node in pair:
            hit = [l for l in lines if self.ref(root) in l or (root.get('title') or '') in l]
            self.assertEqual(len(hit), 1, f'{self.ref(root)} 这件根正好一行：{lines!r}')
        for tid, n in before_inboxes.items(): self.assertEqual(len(self.inbox(tid)), n, '没有任何收件箱多东西')

    def test_closed_table_progress_lines_never_create_tasks_or_inbox_rows(self):
        """裁定 1：封闭纯进度短句表里的说法才算纯进度；任务数不变、收件箱不多东西、主控不起。"""
        root, node = self.handoff_root()
        node = self.finish(node)
        for i, words in enumerate(PURE_PROGRESS_LINES):
            with self.subTest(words=words):
                before_tasks = len(self.records()); before_inbox = len(self.inbox(node['id'])); nstreams = len(self.e.streams)
                out = self.ask(f'{self.ref(node)} {words}', mid=f'om_pure{i}')
                self.assertEqual(len(self.records()), before_tasks, out)
                self.assertEqual(len(self.inbox(node['id'])), before_inbox, out)
                self.assertEqual(len(self.e.streams), nstreams, out)
                self.assertTrue(out.strip(), '服务要直接答一句进度')

    def test_controller_handoff_of_a_pure_question_is_answered_not_created(self):
        """句 2：主控交 handoff，主人这句本身是纯进度：不建根、不建任务，主人收到进度回答。"""
        root, node = self.handoff_root()
        self.finish(node)
        self.script([('好', [(['handoff', '--to', LEAD, '--title', '再补登录'], '')])])
        before = len(self.records())
        out = self.ask('现在做到哪了？', mid='om_pure_handoff')
        self.assertEqual(len(self.records()), before, f'纯进度不能经 handoff 再建任务：{out!r}；{self.records()!r}')
        self.assertTrue(re.search(r'进展|进度|状态|完成|排队|进行', out), '主人收到那句进度回答：' + out)
        self.assertFalse(any(x.get('text') == '现在做到哪了？' for t in self.records().values() for x in self.inbox(t['id'])), '问句不进任何收件箱')


class WaitingTaskTest(Base):
    """句 7：正在等答复时不拦。【E12、T3】"""

    def test_a_possible_answer_goes_to_the_waiting_task_and_requeues_it(self):
        """句 7：话点到的任务正在等答复，主人发 用阿里云吗：不拦，进收件箱，任务回到排队。"""
        root, node = self.handoff_root()
        node = self.waiting(self.start(node))
        out = self.ask(f'{self.ref(node)} 用阿里云吗', mid='om_possible_answer')
        rows = [x for x in self.inbox(node['id']) if x.get('text') == '用阿里云吗']
        self.assertEqual(len(rows), 1, f'可能的答案要进那个任务的收件箱：{self.inbox(node["id"])!r}；{out!r}')
        self.assertEqual(self.records()[node['id']].get('status'), 'approved', '任务回到排队')
        self.assert_no_progress_intercept(out)


class ParallelNeedsTest(Base):
    """句 8、25：同一成员多件并行需求、第二件需求产生的那一刻。【E12、E3、T3】"""

    def test_direct_words_land_on_the_current_root_and_can_move_to_the_other_root(self):
        """句 8：X 名下 R1、R2 都在跑，主人 X：…记到 _chat_target 挑中的 R1，回执写“记到”；/task move 挪到 R2，两边都留记录。"""
        (r1, n1), (r2, n2) = self.handoff_pair()
        self.waiting(self.start(n1))   # 等答复的优先：让 _chat_target 确定挑 R1
        self.start(n2)
        nstreams = len(self.e.streams)
        out = self.ask(f'{LEAD}：{ADD}', mid='om_parallel_add')
        rows = [x for x in self.inbox(n1['id']) if x.get('text') == ADD]
        self.assertEqual(len(rows), 1, f'话照送进挑中的活节点：{self.inbox(n1["id"])!r}')
        hit = self.origin_row(r1, ADD)
        self.assertEqual(len(hit), 1, f'原话是 R1 的 need.origin 下一条：{self.origins(r1)!r}')
        self.assertEqual(hit[0].get('n'), 2)
        self.assertEqual(len(self.origins(r2)), 1, 'R2 的条数不变')
        self.assertIn('记到', out); self.assertIn(self.ref(r1) + ' o2', out)
        self.assertEqual(len(self.e.streams), nstreams, '主控的模型没被起')

        self.ask(f'/task move {self.ref(r1)} o2 {self.ref(r2)}', mid='om_move_parallel')
        r1row = self.origin_row(r1, ADD)[0]
        r2hit = self.origin_row(r2, ADD)
        self.assertTrue(r1row.get('moved_to'), f'R1 的 o2 标 moved_to：{r1row!r}')
        self.assertEqual(len(r2hit), 1, f'R2 多一条同文原话：{self.origins(r2)!r}')
        self.assertEqual(r2hit[0].get('idem'), r1row.get('idem'), 'idem 相同')
        self.assertTrue(r2hit[0].get('moved_from'), f'R2 那条标 moved_from：{r2hit[0]!r}')
        self.assertEqual(self.origin_row(r1, ADD)[0].get('text'), ADD, 'R1 的文字还在')

    def test_second_need_is_first_merged_into_the_current_root_then_moved_out_as_new(self):
        """句 25：X 只有 R1 且在跑，主人 X：把官网也做成英文先记到 R1；/task move … new 分出新根，原节点收“别按它办”留言。"""
        root, node = self.handoff_root()
        node = self.start(node)
        words = '把官网也做成英文'
        nstreams = len(self.e.streams)
        out = self.ask(f'{LEAD}：{words}', mid='om_second_need')
        hit = self.origin_row(root, words)
        self.assertEqual(len(hit), 1, f'这句是 R1 的 need.origin 下一条：{self.origins(root)!r}')
        self.assertEqual(hit[0].get('n'), 2)
        self.assertIn(words, [x.get('text') for x in self.inbox(node['id'])], '进 R1 那个在跑节点的收件箱')
        self.assertIn(self.ref(root) + ' o2', out)
        self.assertEqual(len(self.e.streams), nstreams, '主控的模型没被起')

        before = len(self.records())
        self.ask(f'/task move {self.ref(root)} o2 new', mid='om_move_new')
        roots = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(roots), 2, f'要建成一件新根：{self.records()!r}')
        new_root = roots[-1]
        self.assertEqual(new_root.get('title'), '', '移动分出的新根 title 空')
        moved = self.origin_row(new_root, words)
        self.assertEqual(len(moved), 1, f'新根有同一条原话：{self.origins(new_root)!r}')
        self.assertEqual(moved[0].get('idem'), hit[0].get('idem'))
        self.assertTrue(self.origin_row(root, words)[0].get('moved_to'), 'R1 那条标 moved_to')
        notes = [x for x in self.inbox(node['id']) if '别按它办' in x.get('text', '')]
        self.assertTrue(notes and not notes[-1].get('owner'), f'原节点收一条不带主人身份的服务留言：{self.inbox(node["id"])!r}')
        kids = [t for t in self.kids(new_root['id']) if not t.get('superseded_by')]
        self.assertEqual(len(kids), 1, f'新根下有一件排队的工作节点：{kids!r}')
        self.assertEqual(kids[0].get('status'), 'approved')
        self.assertGreater(len(self.records()), before)
        prompt = self.t.first_prompt(self.t.load(kids[0]['id']), 'origin/main')
        self.assertIn(words, prompt, '新根下的节点开工时第一条提示里有这句')


class UnassignedWordsTest(Base):
    """句 9、18、19：没有归属信号的话交主控；不办就服务兜底；不许推回给主人。【E12、E3、T3】"""

    def test_two_unassigned_handoffs_fall_back_to_a_new_root_and_the_receipt_teaches_move(self):
        """句 9：H 话，主控两次重写都没写 --need：服务按新根办；回执有“新需求”和 /task move，没有“请指明/请再发一遍”。"""
        root, node = self.handoff_root()
        turns = self.script([])
        for _ in range(2): turns.append(('我理解了', [(['handoff', '--to', LEAD, '--title', '补扫码登录'], '')]))
        words = '再补一个扫码登录'
        before = len(self.records())
        out = self.ask(words, mid='om_unassigned_fallback')
        new_roots = [r for r in self.roots() if r['id'] != root['id']]
        self.assertEqual(len(new_roots), 1, f'服务按新根办：{self.records()!r}；主人看到：{out!r}')
        hit = self.origin_row(new_roots[0], words)
        self.assertEqual(len(hit), 1, f'need.origin[0] 是主人这句：{self.origins(new_roots[0])!r}')
        self.assertTrue(any(words in x.get('text', '') for x in self.inbox(self.kids(new_roots[0]['id'])[0]['id'])), 'X 收到了它')
        self.assertIn('新需求', out); self.assertIn('/task move', out)
        self.assertNotIn('请指明', out); self.assertNotIn('请再发一遍', out)
        self.assertGreater(len(self.records()), before)

    def test_controller_prompt_has_service_line_and_owner_receipt_names_the_root(self):
        """句 18：H 那一轮主控提示末尾有一行以 [服务] 开头；办成以后主人回复末尾多一行“已交给 X，记到 短名#R oN”。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        turns = self.script([('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        nstreams = len(self.e.streams)
        out = self.ask(words, mid='om_unassigned_normal')
        self.assertGreater(len(self.e.streams), nstreams, 'H 话本来要起一轮主控')
        prompt = self.e.streams[nstreams]['prompt']
        tail = prompt[-1200:]
        service_lines = [l for l in tail.splitlines() if l.startswith('[服务]')]
        self.assertTrue(service_lines, f'主控提示末尾要有 [服务] 行：{tail!r}')
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        self.assertTrue(lines and '已交给' in lines[-1] and '记到' in lines[-1] and self.ref(root) in lines[-1], f'末尾多一行归属回执：{lines!r}')

    def test_pushback_to_owner_is_not_sent_and_the_controller_is_retried(self):
        """句 19：主控回复“请主人再发一遍/请指明是哪个任务”，这一轮带着待归属的话：回复不发出去，主控收到回执重写。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        turns = self.script([('请主人再发一遍，指明是哪个任务', []),
                             ('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        nstreams = len(self.e.streams)
        out = self.ask(words, mid='om_no_pushback')
        self.assertNotIn('请主人再发一遍', out)
        self.assertNotIn('请指明是哪个任务', out)
        self.assertGreaterEqual(len(self.e.streams), nstreams + 2, '主控要收到回执重写一次')
        self.assertTrue(self.origin_row(root, words), '重写办成后原话记到根上')


class MoveVoidUndoTest(Base):
    """句 13、14、15：移动、作废、撤回。【E12、E2、E3、T6、T3】"""

    def test_move_marks_both_sides_keeps_text_and_the_next_prompt_carries_it(self):
        """句 13：/task move R1 o2 R2：R1 标 moved_to，R2 多一条同 idem 标 moved_from；两边文字都在，R2 下次开工的原件包里有它。"""
        (r1, n1), (r2, n2) = self.handoff_pair()
        row = self.append_origin(r1, ADD, 'om_move_source')
        self.ask(f'/task move {self.ref(r1)} o2 {self.ref(r2)}', mid='om_move_cmd')
        left = self.origin_row(r1, ADD)[0]
        right = self.origin_row(r2, ADD)
        self.assertTrue(left.get('moved_to'), f'R1 的 o2 标 moved_to：{left!r}')
        self.assertEqual(left.get('text'), ADD, 'R1 的文字还在')
        self.assertEqual(len(right), 1, f'R2 多一条：{self.origins(r2)!r}')
        self.assertEqual((right[0].get('text'), right[0].get('idem')), (ADD, row.get('idem')), '文字和 idem 相同')
        self.assertTrue(right[0].get('moved_from'), f'R2 那条标 moved_from：{right[0]!r}')
        prompt = self.t.first_prompt(self.t.load(n2['id']), 'origin/main')
        self.assertIn(ADD, prompt, 'R2 下次开工的原件包里有它')

    def test_void_marks_the_entry_keeps_the_text_and_tree_view_says_void(self):
        """句 14：/task void R1 o2：o2 标 void、原文还在；全貌里列着“已作废”。"""
        root, node = self.handoff_root()
        row = self.append_origin(root, ADD, 'om_void_source')
        self.ask(f'/task void {self.ref(root)} o2', mid='om_void_cmd')
        hit = self.origin_row(root, ADD)[0]
        self.assertEqual(hit.get('text'), ADD, '原文还在')
        self.assertTrue(hit.get('void'), f'o2 标 void：{hit!r}')
        out = self.ask(f'/tree {self.ref(root)}', mid='om_tree_after_void')
        self.assertIn('已作废', out, out)

    def test_undo_voids_the_last_assigned_words_leaves_a_service_note_and_tells_the_owner(self):
        """句 15：/undo：最近一次归属的原话标 void；成员收一条署名服务、不带主人身份的“别按它办”留言；主人收到“改给主控了”。"""
        root, node = self.handoff_root()
        self.start(node)
        self.ask(f'{LEAD}：{ADD}', mid='om_undo_source')
        out = self.ask('/undo', mid='om_undo_cmd')
        hit = self.origin_row(root, ADD)
        self.assertEqual(len(hit), 1, f'前提：最近一次归属的原话在根上：{self.origins(root)!r}')
        self.assertTrue(hit[0].get('void'), f'那条标 void：{hit[0]!r}')
        notes = [x for x in self.inbox(node['id']) if '别按它办' in x.get('text', '')]
        self.assertTrue(notes, f'成员收到“别按它办”留言：{self.inbox(node["id"])!r}')
        self.assertFalse(notes[-1].get('owner'), '这条留言不带主人身份')
        self.assertIn('服务', notes[-1].get('who', ''), '署名服务')
        self.assertIn('改给主控了', out)


class CrossDayAndTalkTest(Base):
    """句 11、26：跨天补一句；/talk 对话中的归属。【E12、E3、T3】"""

    def test_cross_day_words_start_a_new_root_and_move_back_to_the_earlier_one(self):
        """句 11：R1 昨天就全结束，X 当前不在任何根上：X：…按新根办；/task move R2 o1 R1 后它成 R1 的下一条原话，R1 下起一轮，R2 那轮收留言。"""
        root, node = self.handoff_root()
        self.finish(node, at=time.time() - 31 * 60)
        words = '验证码用阿里云的'
        out = self.ask(f'{LEAD}：{words}', mid='om_cross_day')
        roots = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(roots), 2, f'当前不在任何根上，按新根办：{self.records()!r}')
        r2 = roots[-1]
        self.assertTrue(self.origin_row(r2, words), f'这句进了新根：{self.origins(r2)!r}')
        self.assertIn('记到', out); self.assertIn(self.ref(r2) + ' o1', out)

        self.ask(f'/task move {self.ref(r2)} o1 {self.ref(root)}', mid='om_move_back')
        hit = self.origin_row(root, words)
        self.assertEqual(len(hit), 1, f'这句成了 R1 的下一条原话：{self.origins(root)!r}')
        self.assertTrue(hit[0].get('moved_from'), hit[0])
        rounds = [t for t in self.kids(root['id']) if t['id'] != node['id'] and not t.get('superseded_by')]
        self.assertTrue(any(t.get('status') in ('approved', 'running') for t in rounds), f'R1 下起了一轮：{rounds!r}')
        r2nodes = self.kids(r2['id'])
        notes = [x for x in self.inbox(r2nodes[0]['id']) if '别按它办' in x.get('text', '')] if r2nodes else []
        self.assertTrue(notes, 'R2 那一轮收一条“别按它办”的留言')

    def test_talk_words_follow_the_current_root_resume_a_recent_round_and_new_root_after_31_minutes(self):
        """句 26：/talk X 里说的话一样记到 R1、直送；没有活节点但 30 分钟内刚做完就接着那一轮；31 分钟以后是新根。"""
        root, node = self.handoff_root()
        node = self.start(node)
        self.ask('/talk ' + LEAD, mid='om_talk_enter')
        first = '先补一个扫码登录'
        self.ask(first, mid='om_talk_first')
        self.assertIn(first, [x.get('text') for x in self.inbox(node['id'])])
        self.assertTrue(self.origin_row(root, first), '对话中一样记到 R1')

        node = self.finish(node)
        second = '再把错误提示改成中文'
        before_records = len(self.records())
        self.ask(second, mid='om_talk_second')
        self.assertIn(second, [x.get('text') for x in self.inbox(node['id'])], '30 分钟内刚做完：接着那一轮')
        self.assertEqual(len(self.records()), before_records, '30 分钟内不起新根、不起新任务')
        self.assertTrue(self.origin_row(root, second), '仍记到 R1')

        old = time.time() - 31 * 60
        self.t.update(node['id'], finished=old, updated=old, _force=True, _touch=False)
        third = '登录页再支持邮箱'
        self.ask(third, mid='om_talk_third')
        roots = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(roots), 2, f'31 分钟以后是新根：{self.records()!r}')
        self.assertTrue(self.origin_row(roots[-1], third), '第三句进新根')
        self.assertFalse(self.origin_row(root, third), '第三句不进 R1')


class NotesAndTreeViewTest(Base):
    """句 20、23：留言不认根；/tree 的全貌。【T3、T5】"""

    def test_handoff_memo_is_a_note_and_never_enters_need_origin_or_adds(self):
        """句 20 的协调留言部分：留言照现在的投递口走，need.origin、adds 都不变。"""
        memo = '背景：先看旧方案，别替主人转述'
        root, node = self.handoff_root(memo=memo)
        rows = [x for x in self.inbox(node['id']) if x.get('text') == memo]
        self.assertEqual(len(rows), 1, f'协调留言还是进了投递口：{self.inbox(node["id"])!r}')
        self.assertNotIn(memo, json.dumps(self.origins(root), ensure_ascii=False), 'need.origin 不变')
        self.assertNotIn(memo, json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False), 'adds 不变')

    def test_tree_view_lists_current_nodes_origin_marks_and_adds(self):
        """句 23：/tree 短名#R：整棵树一行一个当前节点；下面原话逐条（每条 200 字，作废和转走标出来）和追加。"""
        root, node = self.handoff_root()
        child = self.child(node, title='改验证码')
        long_words = '补充' + '很长' * 120
        self.append_origin(root, '作废：别动按钮', 'om_voided')
        self.append_origin(root, long_words, 'om_long')
        rows = self.origins(root)
        rows[1]['void'] = {'by': '主人', 'at': time.time(), 'why': '说错了'}
        rows[2]['moved_to'] = self.ref(root) + ' o9'
        need = dict(self.records()[root['id']].get('need') or {}); need['origin'] = rows
        self.t.update(root['id'], need=need)
        self.t.update(node['id'], adds=[{'n': 1, 'text': ADD, 'cls': '需求', 'owner': True}])
        out = self.ask(f'/tree {self.ref(root)}', mid='om_tree_view')
        for t in (self.records()[root['id']], self.records()[node['id']], self.records()[child['id']]):
            self.assertEqual(len([l for l in out.splitlines() if self.ref(t) in l]), 1, f'一行一个当前节点：{out!r}')
        self.assertIn('作废：别动按钮', out); self.assertIn('已作废', out)
        self.assertIn('已转', out, '转走的标出来')
        self.assertIn(ADD, out, '追加列出来')
        self.assertNotIn('很长' * 101, out, '每条原话只列 200 字')


class HandoffNeedMatrixTest(Base):
    """句 10：handoff 的 --need/--title 参数矩阵。【E3、T2】"""

    def test_missing_need_with_member_roots_is_refused_with_candidates_and_the_turn_is_retried(self):
        """X 名下有根，handoff 不写 --need：回执拒收并列候选；第一版回复不发，重写后用 --need 办成。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        first = '第一版回复不能发给主人'
        turns = self.script([(first, [(['handoff', '--to', LEAD, '--title', '补扫码登录'], '')]),
                             ('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        before = len(self.records()); nstreams = len(self.e.streams)
        out = self.ask(words, mid='om_need_matrix_missing')
        self.assertGreaterEqual(len(self.e.streams), nstreams + 2, '拒收后这一轮要退回主控重写')
        rc = last_json(self.outs[-2]) if len(self.outs) >= 2 else last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'不写 --need 要拒收：{rc!r}')
        self.assertIn(self.ref(root), json.dumps(rc, ensure_ascii=False), f'回执列出候选：{rc!r}')
        self.assertNotIn(first, out)
        self.assertTrue(self.origin_row(root, words), f'重写办成后原话记到那件根：{self.origins(root)!r}')
        self.assertEqual(len(self.records()), before, '先拒后办不多建任务')

    def test_no_root_member_may_omit_need_and_a_new_root_is_created_with_title(self):
        """X 名下没有根：不写 --need 不拦；--title 必填，办成一个新根。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--title', TITLE], '')])])
        self.receive(S1, mid='om_need_matrix_no_root')
        root = self.one_root()
        self.assertEqual((root.get('title'), root.get('status')), (TITLE, 'open'))
        self.assertEqual((self.origins(root)[0] or {}).get('text'), S1)
        self.assertTrue(last_json(self.outs[-1]).get('ok'), '不写 --need 这一次要办成：' + (self.outs[-1].stdout + self.outs[-1].stderr)[-300:])

    def test_need_new_with_title_is_the_explicit_new_root_form(self):
        """--need new 带 --title：显式建新根，办成。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE], '')])])
        self.receive(S1, mid='om_need_matrix_new')
        root = self.one_root()
        self.assertEqual((root.get('title'), root.get('status')), (TITLE, 'open'))
        self.assertTrue(last_json(self.outs[-1]).get('ok'), '--need new 带 --title 要办成')

    def test_existing_need_with_title_is_refused(self):
        """--need 短名#R 又带 --title：拒收；不多任务，原话不进那根。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        self.script([('好', [(['handoff', '--to', LEAD, '--need', self.ref(root), '--title', '另起一个标题'], '')])])
        before = len(self.records())
        self.receive(words, mid='om_need_matrix_title_with_ref')
        rc = last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'--need 短名#R 带 --title 要拒收：{rc!r}')
        self.assertEqual(len(self.records()), before, '拒收不多任务')
        self.assertFalse(self.origin_row(root, words), '拒收的原话不进那根')

    def test_need_new_without_title_is_refused(self):
        """--need new 不带 --title：拒收；没有建成根。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--need', 'new'], '')])])
        self.receive(S1, mid='om_need_matrix_new_untitled')
        rc = last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'--need new 不带 --title 要拒收：{rc!r}')
        self.assertEqual(self.roots(), [], '拒收了就没有根')


class ExplicitSignalsTest(Base):
    """句 12：明确信号各落各的，落点形状也对。【E12、T1、T2、T3】"""

    def test_a_task_ref_in_the_middle_of_the_sentence_goes_to_that_node_and_its_adds(self):
        """句子里任何位置有 短名#N：整句进 N，N 不是根时原话存 N 的 adds（cls=需求）。"""
        root, node = self.handoff_root()
        node = self.start(node)
        words = f'请照这个办，{self.ref(node)} 验证码改用阿里云'
        nstreams = len(self.e.streams)
        self.ask(words, mid='om_signal_ref_middle')
        rows = [x for x in self.inbox(node['id']) if x.get('text') == words]
        self.assertEqual(len(rows), 1, f'整句逐字进 N 的收件箱：{self.inbox(node["id"])!r}')
        adds = [x for x in (self.records()[node['id']].get('adds') or []) if x.get('text') == words]
        self.assertEqual(len(adds), 1, f'原话存 N 的 adds：{self.records()[node["id"]].get("adds")!r}')
        self.assertEqual(adds[0].get('cls'), '需求')
        self.assertFalse(self.origin_row(root, words), '点到节点的原话不另存一份到根')
        self.assertEqual(len(self.e.streams), nstreams, '明确信号不进主控')

    def test_upper_instruct_goes_to_the_pointed_nodes_adds(self):
        """上级 instruct 短名#N：进 N 的 adds，cls=指令。"""
        root, node = self.handoff_root()
        child = self.start(self.child(node, title='改验证码'))
        r = self.as_task(node['id'], 'instruct', '--task', self.ref(child), input='按方案二办')
        self.assertTrue(last_json(r).get('ok'), '上级 instruct 要办得成：' + (r.stdout + r.stderr)[-300:])
        adds = [x for x in (self.records()[child['id']].get('adds') or []) if x.get('text') == '按方案二办']
        self.assertEqual(len(adds), 1, f'instruct 的原话进 adds：{self.records()[child["id"]].get("adds")!r}')
        self.assertEqual(adds[0].get('cls'), '指令')

    def test_handoff_need_existing_root_records_the_words_on_that_root(self):
        """handoff --need 短名#R1：H 话记到 R1 的 need.origin，不收 --title。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        self.script([('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        self.ask(words, mid='om_signal_handoff_need')
        self.assertTrue(last_json(self.outs[-1]).get('ok'), '--need 短名#R 不带 --title 要办成：' + (self.outs[-1].stdout + self.outs[-1].stderr)[-300:])
        hit = self.origin_row(root, words)
        self.assertEqual(len(hit), 1, f'原话记到 R1：{self.origins(root)!r}')
        self.assertEqual(hit[0].get('n'), 2)

    def test_words_without_signals_are_not_attributed_by_active_nodes_or_a_recent_round(self):
        """H 话：X 的活节点都在 R1 下、30 分钟内刚做完一轮都不是信号；主控不定就不许服务自己挑 R1。"""
        root, node = self.handoff_root()
        self.finish(node)
        words = '再补一个扫码登录'
        turns = self.script([('我理解了', [])])
        nstreams = len(self.e.streams)
        self.ask(words, mid='om_signal_h_not_inference')
        self.assertGreater(len(self.e.streams), nstreams, 'H 话要进主控')
        self.assertFalse(self.origin_row(root, words), '服务不许按活节点或最近一轮自己挑 R1')
        self.assertFalse(any(x.get('text') == words for x in self.inbox(node['id'])), '主控没定前不进那个节点的收件箱')


class QuestionCardsTest(Base):
    """句 16、17：提问卡片的拍板。【E12、T3】"""

    def post_question(self, task, question):
        """让一个成员任务进入等答复，并把提问送到主人。返回 (投递记录, 提问卡片的消息号)。断言经 E12/T3。"""
        self.t.update(task['id'], status='waiting', _force=True)
        self.t.event(task['id'], 'question', question, body=question)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        recs = [r for r in self.t.dl.load(self.t._me()) if r.get('direct') and (r.get('from') or {}).get('tid') == task['id'] and r.get('kind') == '问题']
        self.assertEqual(len(recs), 1, f'这个提问要登记成一条投递：{self.t.dl.load(self.t._me())!r}')
        asks = [r for r in self.fake.outbox() if r.get('op') == 'ask' and question in json.dumps(r.get('question') or {}, ensure_ascii=False)]
        self.assertEqual(len(asks), 1, f'主人看到的是一张提问卡片：{self.fake.outbox()!r}')
        mid = asks[-1]['message_id']
        self.assertEqual(self.b.posted.get(mid), recs[0]['id'], '引用这张卡片要能找回发出它的那条投递')
        return recs[0], mid

    def test_quote_reply_to_a_member_question_enters_adds_requeues_and_marks_it_answered(self):
        """句 16：主人引用回复一个成员的提问：原话进提问任务的 adds（cls=需求），任务回排队，提问标已答。"""
        root, node = self.handoff_root()
        node = self.start(node)
        rec, mid = self.post_question(node, '验证码用阿里云还是腾讯云？')
        answer = '用阿里云'
        nstreams = len(self.e.streams)
        out = self.ask(answer, mid='om_answer_question', parent_id=mid)
        adds = [x for x in (self.records()[node['id']].get('adds') or []) if x.get('text') == answer]
        self.assertEqual(len(adds), 1, f'原话进提问任务的 adds：{self.records()[node["id"]].get("adds")!r}；主人看到：{out!r}')
        self.assertEqual(adds[0].get('cls'), '需求')
        self.assertEqual(self.records()[node['id']].get('status'), 'approved', '任务从等答复回到排队')
        self.assertEqual((self.t.dl.find(self.t._me(), rec['id']) or {}).get('status'), 'answered', '那个提问标成已答')
        self.assertEqual(len(self.e.streams), nstreams, '拍板不进主控')

    def test_two_waiting_questions_under_one_root_are_listed_not_guessed(self):
        """句 17：根下有两个在等的：主人一句没引用的话不猜，收到列出两件（编号、问题开头）的答复。"""
        root, node = self.handoff_root()
        q1, q2 = '验证码用阿里云吗？', '登录页要不要保留账号密码？'
        self.post_question(self.start(node), q1)
        other = self.child(node, title='改登录页')
        self.post_question(self.start(other), q2)
        before = {x['id']: len(self.inbox(x['id'])) for x in (node, other)}
        out = self.ask(f'{LEAD}：都按第一种方案做', mid='om_two_waiting')
        for x in (node, other):
            self.assertEqual(len(self.inbox(x['id'])), before[x['id']], '两个在等的不许猜一个送')
            self.assertEqual(self.records()[x['id']].get('status'), 'waiting')
        for x, q in ((node, q1), (other, q2)):
            self.assertIn(self.ref(x), out, '列出编号：' + out)
            self.assertIn(q[:8], out, '列出问题开头：' + out)

    def test_owner_only_decisions_are_not_answered_by_attribution(self):
        """句 17 后半：在等的是授权、花钱、方向：不按归属落；照旧引用回复或 短名.qN。"""
        root, node = self.handoff_root()
        node = self.start(node)
        sender = self.t.dl.task_sender(self.t._me(), self.records()[node['id']])
        self.t.dl.submit(self.t._me(), sender, '主人', '授权', '可以放开线上配置吗？', trusted=True)
        rec = [r for r in self.t.dl.load(self.t._me()) if r.get('kind') == '授权' and (r.get('from') or {}).get('task') == node['id'] or (r.get('from') or {}).get('tid') == node['id']][-1]
        self.t.dl.update(self.t._me(), rec['id'], status='open', q=1)
        before = len(self.inbox(node['id']))
        out = self.ask(f'{LEAD}：可以，放开吧', mid='om_owner_cat_attribution')
        self.assertEqual(len(self.inbox(node['id'])), before, '授权不按归属落进任务')
        self.assertEqual((self.t.dl.find(self.t._me(), rec['id']) or {}).get('status'), 'open', '没按引用或编号答就还在等')
        self.assertTrue('引用' in out or '.q' in out, '要提示照旧引用回复或按 短名.qN 答：' + out)


class DeliveryAndReportTest(Base):
    """句 20 的投递、回报部分：留言不认根。【T3】"""

    def test_a_delivery_to_a_task_is_only_a_note_and_never_enters_need_origin_or_adds(self):
        """投递到任务的话照现在的投递口走进收件箱，need.origin、adds 都不变。"""
        root, node = self.handoff_root()
        node = self.start(node)
        words = '这个投递只是协调留言'
        sender = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'owner': False, 'hop': 0, 'key': 'p2p:' + OWNER}
        before_origin = json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True)
        before_adds = json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True)
        receipt = self.t.dl.submit(self.t._me(), sender, self.ref(node), '留言', words, trusted=True)
        rows = [x for x in self.inbox(node['id']) if x.get('text') == words]
        self.assertEqual(len(rows), 1, f'投递照现在的投递口走：{receipt!r}；{self.inbox(node["id"])!r}')
        self.assertEqual(rows[0].get('kind'), '留言')
        self.assertEqual(json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True), before_origin, 'need.origin 不变')
        self.assertEqual(json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True), before_adds, 'adds 不变')

    def test_a_members_report_is_delivered_but_never_enters_need_origin_or_adds(self):
        """成员回报送到主人；它不是需求也不是指令，need.origin、adds 都不变。"""
        root, node = self.handoff_root()
        node = self.start(node)
        before_origin = json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True)
        before_adds = json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True)
        self.finish(node, report=REPORT)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertIn(REPORT.splitlines()[0], '\n'.join(str(r.get('text')) for r in self.fake.outbox()), '回报要送到主人')
        self.assertEqual(json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True), before_origin, 'need.origin 不变')
        self.assertEqual(json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True), before_adds, 'adds 不变')


class NonOwnerAndProjectForwardTest(Base):
    """句 21、22：非主人、服务合成和 project_forward 开关。【E12、E3】"""

    def test_controller_prefixed_group_and_coworker_words_are_not_progress_intercepted_or_attributed(self):
        """主控： 开头、群里、同事的话：不做归属判定和问进度拦截，去向和迁移前相同。"""
        root, node = self.handoff_root()
        self.start(node)
        cases = [
            ('ctrl', '主控：现在做到哪了？', dict(sender=OWNER, chat=CHAT, chat_type='p2p')),
            ('group', f'{LEAD}：现在做到哪了？', dict(sender=OWNER, chat='oc_g', chat_type='group')),
            ('mate', f'{LEAD}：现在做到哪了？', dict(sender=MATE, chat='oc_mate', chat_type='p2p')),
        ]
        for name, words, kw in cases:
            with self.subTest(case=name):
                before_inbox = len(self.inbox(node['id'])); before_tasks = len(self.records()); nstreams = len(self.e.streams)
                nout = len(self.fake.outbox())
                self.script([('收到', [])])
                self.receive(words, mid='om_nonowner_' + name, **kw)
                out = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[nout:] if r.get('op') not in ('thinking_on', 'thinking_off'))
                self.assertNotRegex(out, r'进展记录|最近进展|现在进行中|现在排队|已经完成', '这几类话不许被服务问进度拦截')
                self.assertFalse(self.origin_row(root, words.replace(LEAD + '：', '')), '不做归属判定')
                self.assertEqual(len(self.records()), before_tasks, '不多建任务')
                if name == 'ctrl':
                    self.assertGreater(len(self.e.streams), nstreams, '主控： 开头照旧进主控')
                    self.assertEqual(len(self.inbox(node['id'])), before_inbox, '不进成员收件箱')
                elif name == 'group':
                    self.assertEqual(len(self.e.streams), nstreams, '群里的成员直达不当作主人归属信号叫醒主控以外的模型')
                else:
                    self.assertGreater(len(self.e.streams), nstreams, '同事私聊照旧进主控')

    def test_service_synthesized_rows_do_not_enter_need_origin_or_adds(self):
        """服务合成的消息：只按原来的留言/恢复去走，归属判定不把它们写进需求链。"""
        root, node = self.handoff_root()
        before_origin = json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True)
        before_adds = json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True)
        self.t.inbox_add(node['id'], '服务', False, '服务合成：额度恢复，接着干', kind='留言', cls='恢复')
        self.assertIn('服务合成', '\n'.join(x.get('text', '') for x in self.inbox(node['id'])))
        self.assertEqual(json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True), before_origin)
        self.assertEqual(json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True), before_adds)


class ProjectForwardOffTest(Base):
    """句 22：routing.project_forward.enabled=false。【E12、E3、T2】"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg.setdefault('routing', {}).setdefault('project_forward', {})['enabled'] = False

    def test_project_forwarding_is_off_but_progress_handoff_need_move_and_void_still_work(self):
        """project_forward 关了：项目名不自动转；问进度不建任务、handoff --need、/task move、/task void 照旧。"""
        root, node = self.handoff_root()
        node = self.finish(self.start(node))
        proj = root.get('project') or 'proj'
        before = len(self.records()); nstreams = len(self.e.streams)
        out = self.ask(f'{proj}：再补一个扫码登录', mid='om_pf_off_project')
        self.assertGreater(len(self.e.streams), nstreams, '项目自动转全关：项目名的话照旧进主控')
        self.assertFalse(self.origin_row(root, '再补一个扫码登录'), '项目名不再当归属信号')

        nstreams = len(self.e.streams); before = len(self.records())
        out = self.ask(f'{self.ref(node)} 现在做到哪了？', mid='om_pf_off_progress')
        self.assertEqual((len(self.records()), len(self.e.streams)), (before, nstreams), '问进度不建任务、不起主控')
        self.assertTrue(out.strip(), '问进度仍由服务答')

        words = '再补一个扫码登录'
        self.script([('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        self.ask(words, mid='om_pf_off_handoff_need')
        self.assertTrue(self.origin_row(root, words), 'handoff --need 照旧生效')

        row = self.append_origin(root, ADD, 'om_pf_off_move_src')
        r2 = self.e.task(title='另一件根', status='open', kind='需求', need={'origin': [], 'rules': [], 'origin_missing': False}, tree={'root': None, 'parent': None, 'depth': 0}, member=None)
        self.t.update(r2['id'], tree={'root': r2['id'], 'parent': None, 'depth': 0})
        self.ask(f'/task move {self.ref(root)} o{row["n"]} {self.ref(self.records()[r2["id"]])}', mid='om_pf_off_move')
        self.assertTrue(self.origin_row(root, ADD)[0].get('moved_to'), '/task move 照旧生效')
        self.assertTrue(self.origin_row(self.records()[r2['id']], ADD), '/task move 的目标根收到原话')
        self.ask(f'/task void {self.ref(root)} o{row["n"]}', mid='om_pf_off_void')
        self.assertTrue(self.origin_row(root, ADD)[0].get('void'), '/task void 照旧生效')


class HandoffNeedMatrixTest(Base):
    """句 10：handoff 的 --need/--title 参数矩阵。【E3、T2】"""

    def test_missing_need_with_member_roots_is_refused_with_candidates_and_the_turn_is_retried(self):
        """X 名下有根，handoff 不写 --need：回执拒收并列候选；第一版回复不发，重写后用 --need 办成。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        first = '第一版回复不能发给主人'
        turns = self.script([(first, [(['handoff', '--to', LEAD, '--title', '补扫码登录'], '')]),
                             ('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        before = len(self.records()); nstreams = len(self.e.streams)
        out = self.ask(words, mid='om_need_matrix_missing')
        self.assertGreaterEqual(len(self.e.streams), nstreams + 2, '拒收后这一轮要退回主控重写')
        rc = last_json(self.outs[-2]) if len(self.outs) >= 2 else last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'不写 --need 要拒收：{rc!r}')
        self.assertIn(self.ref(root), json.dumps(rc, ensure_ascii=False), f'回执列出候选：{rc!r}')
        self.assertNotIn(first, out)
        self.assertTrue(self.origin_row(root, words), f'重写办成后原话记到那件根：{self.origins(root)!r}')
        self.assertEqual(len(self.records()), before, '先拒后办不多建任务')

    def test_no_root_member_may_omit_need_and_a_new_root_is_created_with_title(self):
        """X 名下没有根：不写 --need 不拦；--title 必填，办成一个新根。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--title', TITLE], '')])])
        self.receive(S1, mid='om_need_matrix_no_root')
        root = self.one_root()
        self.assertEqual((root.get('title'), root.get('status')), (TITLE, 'open'))
        self.assertEqual((self.origins(root)[0] or {}).get('text'), S1)
        self.assertTrue(last_json(self.outs[-1]).get('ok'), '不写 --need 这一次要办成：' + (self.outs[-1].stdout + self.outs[-1].stderr)[-300:])

    def test_need_new_with_title_is_the_explicit_new_root_form(self):
        """--need new 带 --title：显式建新根，办成。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE], '')])])
        self.receive(S1, mid='om_need_matrix_new')
        root = self.one_root()
        self.assertEqual((root.get('title'), root.get('status')), (TITLE, 'open'))
        self.assertTrue(last_json(self.outs[-1]).get('ok'), '--need new 带 --title 要办成')

    def test_existing_need_with_title_is_refused(self):
        """--need 短名#R 又带 --title：拒收；不多任务，原话不进那根。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        self.script([('好', [(['handoff', '--to', LEAD, '--need', self.ref(root), '--title', '另起一个标题'], '')])])
        before = len(self.records())
        self.receive(words, mid='om_need_matrix_title_with_ref')
        rc = last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'--need 短名#R 带 --title 要拒收：{rc!r}')
        self.assertEqual(len(self.records()), before, '拒收不多任务')
        self.assertFalse(self.origin_row(root, words), '拒收的原话不进那根')

    def test_need_new_without_title_is_refused(self):
        """--need new 不带 --title：拒收；没有建成根。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--need', 'new'], '')])])
        self.receive(S1, mid='om_need_matrix_new_untitled')
        rc = last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'--need new 不带 --title 要拒收：{rc!r}')
        self.assertEqual(self.roots(), [], '拒收了就没有根')


class ExplicitSignalsTest(Base):
    """句 12：明确信号各落各的，落点形状也对。【E12、T1、T2、T3】"""

    def test_a_task_ref_in_the_middle_of_the_sentence_goes_to_that_node_and_its_adds(self):
        """句子里任何位置有 短名#N：整句进 N，N 不是根时原话存 N 的 adds（cls=需求）。"""
        root, node = self.handoff_root()
        node = self.start(node)
        words = f'请照这个办，{self.ref(node)} 验证码改用阿里云'
        nstreams = len(self.e.streams)
        self.ask(words, mid='om_signal_ref_middle')
        rows = [x for x in self.inbox(node['id']) if x.get('text') == words]
        self.assertEqual(len(rows), 1, f'整句逐字进 N 的收件箱：{self.inbox(node["id"])!r}')
        adds = [x for x in (self.records()[node['id']].get('adds') or []) if x.get('text') == words]
        self.assertEqual(len(adds), 1, f'原话存 N 的 adds：{self.records()[node["id"]].get("adds")!r}')
        self.assertEqual(adds[0].get('cls'), '需求')
        self.assertFalse(self.origin_row(root, words), '点到节点的原话不另存一份到根')
        self.assertEqual(len(self.e.streams), nstreams, '明确信号不进主控')

    def test_upper_instruct_goes_to_the_pointed_nodes_adds(self):
        """上级 instruct 短名#N：进 N 的 adds，cls=指令。"""
        root, node = self.handoff_root()
        child = self.start(self.child(node, title='改验证码'))
        r = self.as_task(node['id'], 'instruct', '--task', self.ref(child), input='按方案二办')
        self.assertTrue(last_json(r).get('ok'), '上级 instruct 要办得成：' + (r.stdout + r.stderr)[-300:])
        adds = [x for x in (self.records()[child['id']].get('adds') or []) if x.get('text') == '按方案二办']
        self.assertEqual(len(adds), 1, f'instruct 的原话进 adds：{self.records()[child["id"]].get("adds")!r}')
        self.assertEqual(adds[0].get('cls'), '指令')

    def test_handoff_need_existing_root_records_the_words_on_that_root(self):
        """handoff --need 短名#R1：H 话记到 R1 的 need.origin，不收 --title。"""
        root, node = self.handoff_root()
        words = '再补一个扫码登录'
        self.script([('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        self.ask(words, mid='om_signal_handoff_need')
        self.assertTrue(last_json(self.outs[-1]).get('ok'), '--need 短名#R 不带 --title 要办成：' + (self.outs[-1].stdout + self.outs[-1].stderr)[-300:])
        hit = self.origin_row(root, words)
        self.assertEqual(len(hit), 1, f'原话记到 R1：{self.origins(root)!r}')
        self.assertEqual(hit[0].get('n'), 2)

    def test_words_without_signals_are_not_attributed_by_active_nodes_or_a_recent_round(self):
        """H 话：X 的活节点都在 R1 下、30 分钟内刚做完一轮都不是信号；主控不定就不许服务自己挑 R1。"""
        root, node = self.handoff_root()
        self.finish(node)
        words = '再补一个扫码登录'
        turns = self.script([('我理解了', [])])
        nstreams = len(self.e.streams)
        self.ask(words, mid='om_signal_h_not_inference')
        self.assertGreater(len(self.e.streams), nstreams, 'H 话要进主控')
        self.assertFalse(self.origin_row(root, words), '服务不许按活节点或最近一轮自己挑 R1')
        self.assertFalse(any(x.get('text') == words for x in self.inbox(node['id'])), '主控没定前不进那个节点的收件箱')


class QuestionCardsTest(Base):
    """句 16、17：提问卡片的拍板。【E12、T3】"""

    def post_question(self, task, question):
        """让一个成员任务进入等答复，并把提问送到主人。返回 (投递记录, 提问卡片的消息号)。断言经 E12/T3。"""
        self.t.update(task['id'], status='waiting', _force=True)
        self.t.event(task['id'], 'question', question, body=question)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        recs = [r for r in self.t.dl.load(self.t._me()) if r.get('direct') and (r.get('from') or {}).get('tid') == task['id'] and r.get('kind') == '问题']
        self.assertEqual(len(recs), 1, f'这个提问要登记成一条投递：{self.t.dl.load(self.t._me())!r}')
        asks = [r for r in self.fake.outbox() if r.get('op') == 'ask' and question in json.dumps(r.get('question') or {}, ensure_ascii=False)]
        self.assertEqual(len(asks), 1, f'主人看到的是一张提问卡片：{self.fake.outbox()!r}')
        mid = asks[-1]['message_id']
        self.assertEqual(self.b.posted.get(mid), recs[0]['id'], '引用这张卡片要能找回发出它的那条投递')
        return recs[0], mid

    def test_quote_reply_to_a_member_question_enters_adds_requeues_and_marks_it_answered(self):
        """句 16：主人引用回复一个成员的提问：原话进提问任务的 adds（cls=需求），任务回排队，提问标已答。"""
        root, node = self.handoff_root()
        node = self.start(node)
        rec, mid = self.post_question(node, '验证码用阿里云还是腾讯云？')
        answer = '用阿里云'
        nstreams = len(self.e.streams)
        out = self.ask(answer, mid='om_answer_question', parent_id=mid)
        adds = [x for x in (self.records()[node['id']].get('adds') or []) if x.get('text') == answer]
        self.assertEqual(len(adds), 1, f'原话进提问任务的 adds：{self.records()[node["id"]].get("adds")!r}；主人看到：{out!r}')
        self.assertEqual(adds[0].get('cls'), '需求')
        self.assertEqual(self.records()[node['id']].get('status'), 'approved', '任务从等答复回到排队')
        self.assertEqual((self.t.dl.find(self.t._me(), rec['id']) or {}).get('status'), 'answered', '那个提问标成已答')
        self.assertEqual(len(self.e.streams), nstreams, '拍板不进主控')

    def test_two_waiting_questions_under_one_root_are_listed_not_guessed(self):
        """句 17：根下有两个在等的：主人一句没引用的话不猜，收到列出两件（编号、问题开头）的答复。"""
        root, node = self.handoff_root()
        q1, q2 = '验证码用阿里云吗？', '登录页要不要保留账号密码？'
        self.post_question(self.start(node), q1)
        other = self.child(node, title='改登录页')
        self.post_question(self.start(other), q2)
        before = {x['id']: len(self.inbox(x['id'])) for x in (node, other)}
        out = self.ask(f'{LEAD}：都按第一种方案做', mid='om_two_waiting')
        for x in (node, other):
            self.assertEqual(len(self.inbox(x['id'])), before[x['id']], '两个在等的不许猜一个送')
            self.assertEqual(self.records()[x['id']].get('status'), 'waiting')
        for x, q in ((node, q1), (other, q2)):
            self.assertIn(self.ref(x), out, '列出编号：' + out)
            self.assertIn(q[:8], out, '列出问题开头：' + out)

    def test_owner_only_decisions_are_not_answered_by_attribution(self):
        """句 17 后半：在等的是授权、花钱、方向：不按归属落；照旧引用回复或 短名.qN。"""
        root, node = self.handoff_root()
        node = self.start(node)
        sender = self.t.dl.task_sender(self.t._me(), self.records()[node['id']])
        self.t.dl.submit(self.t._me(), sender, '主人', '授权', '可以放开线上配置吗？', trusted=True)
        rec = [r for r in self.t.dl.load(self.t._me()) if r.get('kind') == '授权' and (r.get('from') or {}).get('task') == node['id'] or (r.get('from') or {}).get('tid') == node['id']][-1]
        self.t.dl.update(self.t._me(), rec['id'], status='open', q=1)
        before = len(self.inbox(node['id']))
        out = self.ask(f'{LEAD}：可以，放开吧', mid='om_owner_cat_attribution')
        self.assertEqual(len(self.inbox(node['id'])), before, '授权不按归属落进任务')
        self.assertEqual((self.t.dl.find(self.t._me(), rec['id']) or {}).get('status'), 'open', '没按引用或编号答就还在等')
        self.assertTrue('引用' in out or '.q' in out, '要提示照旧引用回复或按 短名.qN 答：' + out)


class DeliveryAndReportTest(Base):
    """句 20 的投递、回报部分：留言不认根。【T3】"""

    def test_a_delivery_to_a_task_is_only_a_note_and_never_enters_need_origin_or_adds(self):
        """投递到任务的话照现在的投递口走进收件箱，need.origin、adds 都不变。"""
        root, node = self.handoff_root()
        node = self.start(node)
        words = '这个投递只是协调留言'
        sender = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'owner': False, 'hop': 0, 'key': 'p2p:' + OWNER}
        before_origin = json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True)
        before_adds = json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True)
        receipt = self.t.dl.submit(self.t._me(), sender, self.ref(node), '留言', words, trusted=True)
        rows = [x for x in self.inbox(node['id']) if x.get('text') == words]
        self.assertEqual(len(rows), 1, f'投递照现在的投递口走：{receipt!r}；{self.inbox(node["id"])!r}')
        self.assertEqual(rows[0].get('kind'), '留言')
        self.assertEqual(json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True), before_origin, 'need.origin 不变')
        self.assertEqual(json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True), before_adds, 'adds 不变')

    def test_a_members_report_is_delivered_but_never_enters_need_origin_or_adds(self):
        """成员回报送到主人；它不是需求也不是指令，need.origin、adds 都不变。"""
        root, node = self.handoff_root()
        node = self.start(node)
        before_origin = json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True)
        before_adds = json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True)
        self.finish(node, report=REPORT)
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertIn(REPORT.splitlines()[0], '\n'.join(str(r.get('text')) for r in self.fake.outbox()), '回报要送到主人')
        self.assertEqual(json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True), before_origin, 'need.origin 不变')
        self.assertEqual(json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True), before_adds, 'adds 不变')


class NonOwnerAndProjectForwardTest(Base):
    """句 21、22：非主人、服务合成和 project_forward 开关。【E12、E3】"""

    def test_controller_prefixed_group_and_coworker_words_are_not_progress_intercepted_or_attributed(self):
        """主控： 开头、群里、同事的话：不做归属判定和问进度拦截，去向和迁移前相同。"""
        root, node = self.handoff_root()
        self.start(node)
        cases = [
            ('ctrl', '主控：现在做到哪了？', dict(sender=OWNER, chat=CHAT, chat_type='p2p')),
            ('group', f'{LEAD}：现在做到哪了？', dict(sender=OWNER, chat='oc_g', chat_type='group')),
            ('mate', f'{LEAD}：现在做到哪了？', dict(sender=MATE, chat='oc_mate', chat_type='p2p')),
        ]
        for name, words, kw in cases:
            with self.subTest(case=name):
                before_inbox = len(self.inbox(node['id'])); before_tasks = len(self.records()); nstreams = len(self.e.streams)
                nout = len(self.fake.outbox())
                self.script([('收到', [])])
                self.receive(words, mid='om_nonowner_' + name, **kw)
                out = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[nout:] if r.get('op') not in ('thinking_on', 'thinking_off'))
                self.assertNotRegex(out, r'进展记录|最近进展|现在进行中|现在排队|已经完成', '这几类话不许被服务问进度拦截')
                self.assertFalse(self.origin_row(root, words.replace(LEAD + '：', '')), '不做归属判定')
                self.assertEqual(len(self.records()), before_tasks, '不多建任务')
                if name == 'ctrl':
                    self.assertGreater(len(self.e.streams), nstreams, '主控： 开头照旧进主控')
                    self.assertEqual(len(self.inbox(node['id'])), before_inbox, '不进成员收件箱')
                elif name == 'group':
                    self.assertEqual(len(self.e.streams), nstreams, '群里的成员直达不当作主人归属信号叫醒主控以外的模型')
                else:
                    self.assertGreater(len(self.e.streams), nstreams, '同事私聊照旧进主控')

    def test_service_synthesized_rows_do_not_enter_need_origin_or_adds(self):
        """服务合成的消息：只按原来的留言/恢复去走，归属判定不把它们写进需求链。"""
        root, node = self.handoff_root()
        before_origin = json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True)
        before_adds = json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True)
        self.t.inbox_add(node['id'], '服务', False, '服务合成：额度恢复，接着干', kind='留言', cls='恢复')
        self.assertIn('服务合成', '\n'.join(x.get('text', '') for x in self.inbox(node['id'])))
        self.assertEqual(json.dumps(self.origins(root), ensure_ascii=False, sort_keys=True), before_origin)
        self.assertEqual(json.dumps(self.records()[node['id']].get('adds') or [], ensure_ascii=False, sort_keys=True), before_adds)


class ProjectForwardOffTest(Base):
    """句 22：routing.project_forward.enabled=false。【E12、E3、T2】"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg.setdefault('routing', {}).setdefault('project_forward', {})['enabled'] = False

    def test_project_forwarding_is_off_but_progress_handoff_need_move_and_void_still_work(self):
        """project_forward 关了：项目名不自动转；问进度不建任务、handoff --need、/task move、/task void 照旧。"""
        root, node = self.handoff_root()
        node = self.finish(self.start(node))
        proj = root.get('project') or 'proj'
        before = len(self.records()); nstreams = len(self.e.streams)
        out = self.ask(f'{proj}：再补一个扫码登录', mid='om_pf_off_project')
        self.assertGreater(len(self.e.streams), nstreams, '项目自动转全关：项目名的话照旧进主控')
        self.assertFalse(self.origin_row(root, '再补一个扫码登录'), '项目名不再当归属信号')

        nstreams = len(self.e.streams); before = len(self.records())
        out = self.ask(f'{self.ref(node)} 现在做到哪了？', mid='om_pf_off_progress')
        self.assertEqual((len(self.records()), len(self.e.streams)), (before, nstreams), '问进度不建任务、不起主控')
        self.assertTrue(out.strip(), '问进度仍由服务答')

        words = '再补一个扫码登录'
        self.script([('我理解你是要补扫码登录', [(['handoff', '--to', LEAD, '--need', self.ref(root)], '')])])
        self.ask(words, mid='om_pf_off_handoff_need')
        self.assertTrue(self.origin_row(root, words), 'handoff --need 照旧生效')

        row = self.append_origin(root, ADD, 'om_pf_off_move_src')
        r2 = self.e.task(title='另一件根', status='open', kind='需求', need={'origin': [], 'rules': [], 'origin_missing': False}, tree={'root': None, 'parent': None, 'depth': 0}, member=None)
        self.t.update(r2['id'], tree={'root': r2['id'], 'parent': None, 'depth': 0})
        self.ask(f'/task move {self.ref(root)} o{row["n"]} {self.ref(self.records()[r2["id"]])}', mid='om_pf_off_move')
        self.assertTrue(self.origin_row(root, ADD)[0].get('moved_to'), '/task move 照旧生效')
        self.assertTrue(self.origin_row(self.records()[r2['id']], ADD), '/task move 的目标根收到原话')
        self.ask(f'/task void {self.ref(root)} o{row["n"]}', mid='om_pf_off_void')
        self.assertTrue(self.origin_row(root, ADD)[0].get('void'), '/task void 照旧生效')


if __name__ == '__main__':
    unittest.main()
