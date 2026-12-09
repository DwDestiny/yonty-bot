"""任务树 MR1（数据结构、因果链建根、标题校验、迁移）验收：只按 contract.frozen.md §4.1“公开入口记号”和 §4.3 MR1 第 1–20 句写，不看实现。

Input:  test_accept_flow.Inst 的临时实例，开了假 IM（channels.fake.enabled=true）：主人的话只从 E12 进，主人收到了什么看假 IM 的 outbox；
        主控的台词（T2）经套接字交进这一轮的收件格、命令在这一轮里真的跑（照 test_ops_cmds.Harness）；成员在自己的任务里交的命令（T1、T3、T4）
        是带 FCB_TASK_ID 的 tasks.py 子进程；要字段就读 state/tasks/<内部号>/task.json 和同目录的 inbox.jsonl
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写，写的时候在主干上 17 条全红、0 绿；不联网，不连 IM，不起任何智能体

覆盖和不覆盖（都在各条的文件头句子后面点着）：
- 写了：句 1–13、15–18。句 2 只断了 dispatch 这一个入口（定时、触发器、评审三个入口没造场景）；句 11 没写授权材料补标那半句；句 12 的 [来龙去脉] 等 MR4。
- 没写：句 14（CI）、句 19、20（规矩快照要另配常驻提示词、守则节和工作流，T9 要起云端）。
- 第一条提示（T8）这里用实例自己的 first_prompt 取同一段文字，没起假 agy。
"""
import ast
import importlib.util
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_acc_noclaude_chat as NC  # noqa: E402
import bases as TB  # noqa: E402
from bases import OWNER  # noqa: E402
from test_team import block  # noqa: E402

CHAT = 'oc_p'   # 主人在假 IM 里的私聊
LEAD = '负责人'
S1 = '把登录改成手机号'          # 主人的原话
TITLE = '补 PRD 第 1、2 节'       # 派活方给的一句话目标
GOAL = '登录改成手机号'
NEW = '把官网做成英文'
SOURCES = {'command', 'goal', 'plan', 'schedule', 'trigger', 'review', 'legacy'}


def bash(cmd): return {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': cmd}}]}}
def norm(s): return ' '.join(str(s or '').split())


def last_json(r):
    """一条 tasks.py 命令的回执（标准输出最后一行）；不是 JSON 就把原话带回来。"""
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError): return {'ok': None, 'raw': (r.stdout + r.stderr).strip()[-300:]}


def untitled_sites():
    """app/ 的 Python 源码里传 untitled=True 的地方：[(文件, 最里层的函数名)]。"""
    out = []
    for p in TB.app_python_sources():
        tree = ast.parse(p.read_text(encoding='utf-8'))
        fns = [f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == 'untitled' and isinstance(node.value, ast.Constant) and node.value.value is True:
                inner = [f for f in fns if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)]
                out.append((p.name, min(inner, key=lambda f: f.lineno).name if inner else ''))
    return out


class Base(NC.Base):
    """没装 Claude 那份验收的底座（临时实例、假 agy）加假 IM。造场景用夹具和实例自己的任务模块；断言只经 E2、E3、E12、T1–T5 和任务记录。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}

    def setUp(self):
        super().setUp()
        self.fake = self.b.channels.get("fake")
        self.outs = []

    def receive(self, text, mid=None, **kw):
        """主人从假 IM 发一句（E12）。"""
        kw.setdefault('sender', OWNER); kw.setdefault('chat', CHAT); kw.setdefault('chat_type', 'p2p')
        if mid: kw['message_id'] = mid
        msg = self.fake.receive(text, **kw); self.e.drain()
        return msg

    def ask(self, text):
        """主人发一句（E12），返回这以后假 IM 里 bot 发出的话（“在想”不算）。"""
        n = len(self.fake.outbox())
        self.receive(text)
        return '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n:] if r.get('op') not in ('thinking_on', 'thinking_off'))

    def script(self, turns):
        """主控每一轮的台词：[(回复, [(参数, 标准输入)…])]，命令在这一轮里真的跑（E3）。turns 是清单，后面还能往上添。"""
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
        self.b.stream_claude = stream   # 主控这一轮在进程内办（Inst.start 装的那个假流，NC.Base 把它换成了真读流）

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

    def as_task(self, tid, *args):
        """成员在自己的任务里交一条命令（T1、T3、T4）。返回 CompletedProcess。"""
        self.b.grant(os.getpid(), {'task': tid})   # 服务在线时按来访进程的父进程登记认任务；环境变量只是任务环境的一部分，不算身份
        try: return self.e.cli(*args, FCB_TASK_ID=tid)
        finally: self.b.ungrant(os.getpid())

    def handoff_root(self, mid='om_need1', text=S1, title=TITLE, extra=()):
        """主控交 handoff --to 负责人（T2），主人那句从假 IM 进。返回 (根, 根下的第一件工作节点)。"""
        self.script([('好', [(['handoff', '--to', LEAD, *extra, '--title', title], '')])])
        self.receive(text, mid=mid)
        root = self.one_root(); kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'根下要正好有一件工作节点：{kids!r}')
        return root, kids[0]

    def rows_starting(self, text, ref):
        """text 里以这个编号开头（后面不再跟数字）的行。"""
        return [l for l in text.splitlines() if re.match(re.escape(ref) + r'(?!\d)', l)]


class HandoffTest(Base):
    """句 3、4：主控 handoff 建根。【E3、E12、T2、T3】"""

    def test_handoff_with_title_builds_a_need_root_and_the_first_work_node(self):
        """句 3：一件根（需求节点、开着、标题就是那句、没有成员和会话）加根下给 X 的第一件工作节点；原话逐字、带消息号；X 收到的仍是原话。"""
        root, node = self.handoff_root()
        self.assertEqual(root.get('status'), 'open')
        self.assertEqual((root.get('title'), root.get('title_source')), (TITLE, 'command'))
        self.assertFalse(root.get('member') or root.get('session_id') or root.get('branch') or root.get('worktree'), f'根没有成员、没有会话：{root!r}')
        self.assertEqual(root.get('tree'), {'root': root['id'], 'parent': None, 'depth': 0})
        first = (root.get('need') or {}).get('origin') or [{}]
        self.assertEqual((first[0].get('n'), first[0].get('text')), (1, S1), 'need.origin[0] 和主人那条消息一字不差')
        self.assertEqual({k: (first[0].get('src') or {}).get(k) for k in ('channel', 'chat_id', 'message_id')},
                         {'channel': 'fake', 'chat_id': CHAT, 'message_id': 'om_need1'}, 'src 的消息号等于那条消息的')
        self.assertEqual((node.get('status'), node.get('title'), node.get('member'), node.get('chat')), ('approved', TITLE, LEAD, True))
        self.assertEqual(node.get('tree'), {'root': root['id'], 'parent': root['id'], 'depth': 1})
        owner_words = [x for x in self.inbox(node['id']) if x.get('owner') and x.get('text') == S1]
        self.assertEqual(len(owner_words), 1, f'X 收到的指令正文是主人原话：{self.inbox(node["id"])!r}')
        self.assertEqual(owner_words[0].get('src'), f'{self.t.ref(root)} o1', '收件箱条目的 src 写 短名#R o1')
        self.t.update(node['id'], status='running', turn=1)
        r = self.as_task(node['id'], 'tree', self.t.ref(root))
        self.assertEqual(r.returncode, 0, 'tasks.py tree 要办得成：' + (r.stdout + r.stderr)[-300:])
        lines = [l for l in r.stdout.splitlines() if l.strip() and not l.startswith('{')]
        for t in (root, node):   # 一行一个节点
            self.assertEqual(len([l for l in lines if self.t.ref(t) in l]), 1, r.stdout)

    def test_handoff_without_title_or_with_a_bad_title_is_refused_and_builds_nothing(self):
        """句 4：不写 --title、问号结尾、超过 40 字、等于主人原话、含 #数字、以“我看到”起头、带换行：回执 ok=false、写明哪一条；没有建成根，X 的收件箱没有多东西。"""
        cases = [(['handoff', '--to', LEAD], '不写 --title'), (['handoff', '--to', LEAD, '--title', TITLE + '？'], '问号结尾'),
                 (['handoff', '--to', LEAD, '--title', '补' * 41], '超过 40 字'), (['handoff', '--to', LEAD, '--title', S1], '等于主人原话'),
                 (['handoff', '--to', LEAD, '--title', '补合并请求 #12'], '含 #数字'), (['handoff', '--to', LEAD, '--title', '我看到登录页还是邮箱'], '以“我看到”起头'),
                 (['handoff', '--to', LEAD, '--title', '补 PRD\n第 2 节'], '带换行')]
        plan = [('好', [(a, '')]) for a, _ in cases]
        self.script(plan)
        for i, (a, why) in enumerate(cases):
            with self.subTest(case=why):
                n = len(self.records())
                self.receive(S1, mid=f'om_bad{i}')
                rc = last_json(self.outs[i])
                self.assertIs(rc.get('ok'), False, f'{why}：命令回执要 ok=false：{rc!r}')
                self.assertTrue(str(rc.get('err') or rc.get('error') or rc.get('raw') or '').strip(), f'{why}：回执要写明哪一条没过：{rc!r}')
                self.assertEqual(len(self.records()), n, f'{why}：没有建成根')
                self.assertEqual([x for t in self.records().values() for x in self.inbox(t['id']) if x.get('text') == S1], [], f'{why}：X 的收件箱没有多东西')
        plan.append(('好', [(['handoff', '--to', LEAD, '--title', TITLE], '')]))   # 先建成一件根
        self.receive(S1, mid='om_good')
        root = self.one_root(); n = len(self.records())
        plan.append(('好', [(['handoff', '--to', LEAD, '--need', self.t.ref(root), '--title', '另一件事'], '')]))
        self.receive('再补一句', mid='om_need_title')
        self.assertIs(last_json(self.outs[-1]).get('ok'), False, '--need 短名#R 时带了 --title 同样拒收')
        self.assertEqual(len(self.records()), n, '拒收了就不多任务')


class DirectTest(Base):
    """句 5、7：主人按名字直达建根；根下写目标。【E12、T3、T5、T1、T4】"""

    def direct_root(self, mid='om_direct1'):
        self.install('agy'); self.ready('agy')
        self.receive(f'{LEAD}：{S1}', mid=mid)
        root = self.one_root(); kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'根下要正好有一轮对话：{kids!r}')
        return root, kids[0]

    def test_direct_words_to_a_member_on_no_root_build_an_untitled_root(self):
        """句 5：根的 title 是空字符串、开着、没有成员；它下面的对话轮排队、title 也是空、tree.parent 是根；原话逐字带消息号；/tasks 写“还没写目标”。"""
        root, node = self.direct_root()
        self.assertEqual((root.get('status'), root.get('title')), ('open', ''))
        self.assertFalse(root.get('member'), f'根没有成员：{root!r}')
        self.assertEqual((root['need']['origin'][0]['text'], root['need']['origin'][0]['src']['message_id']), (S1, 'om_direct1'))
        self.assertEqual((node.get('status'), node.get('title'), node.get('chat'), node.get('kind')), ('approved', '', True, None))
        self.assertEqual((node.get('tree') or {}).get('parent'), root['id'])
        out = self.ask('/tasks')
        self.assertIn('还没写目标', out, out)
        self.assertNotIn(S1[:20], out, '/tasks 里不含原话前 20 字')

    def test_goal_is_required_before_dispatch_under_an_untitled_root(self):
        """句 7：根还没写目标时 dispatch 被拒、回执教它先写目标；need --do goal 以后再派就成，根的 title 变成那句，title_source 是 goal。"""
        root, node = self.direct_root()
        _, outs = self.e.as_lead(block(self.e.repo, '补登录页', plan=''))
        self.assertTrue(outs and not outs[0].get('ok') and str(outs[0].get('err') or '').strip(), f'没写目标的根下 dispatch 要被拒并说明：{outs!r}')
        r = self.as_task(node['id'], 'need', '--do', 'goal', '--text', GOAL)
        self.assertEqual((r.returncode, last_json(r).get('ok')), (0, True), 'need --do goal 要办得成：' + (r.stdout + r.stderr)[-300:])
        root = self.records()[root['id']]
        self.assertEqual((root.get('title'), root.get('title_source')), (GOAL, 'goal'))
        _, outs = self.e.as_lead(block(self.e.repo, '补登录页', plan=''))
        self.assertTrue(outs and outs[0].get('ok'), f'写了目标以后再派要成：{outs!r}')
        new = [t for t in self.records().values() if t.get('title') == '补登录页']
        self.assertEqual(len(new), 1, new)
        self.assertEqual(new[0].get('tree'), {'root': root['id'], 'parent': node['id'], 'depth': (node.get('tree') or {}).get('depth', 0) + 1})


class TitleTest(Base):
    """句 6 后半、8、9、10：标题由派活方给。【E3、E12、T2、T4、T1】"""

    def test_handoff_to_a_member_with_roots_is_refused_without_need(self):
        """句 6 后半：X 名下有根，主控交 handoff 不写 --need：拒收，回执列出候选。"""
        plan = [('好', [(['handoff', '--to', LEAD, '--title', TITLE], '')]), ('好', [(['handoff', '--to', LEAD, '--title', '另一件事'], '')])]
        self.script(plan)
        self.receive(S1, mid='om_a')
        root = self.one_root(); n = len(self.records())
        self.receive('还有一件事', mid='om_b')
        rc = last_json(self.outs[-1])
        self.assertIs(rc.get('ok'), False, f'不写 --need 要拒收：{rc!r}')
        self.assertIn(self.t.ref(root), json.dumps(rc, ensure_ascii=False), f'回执列出候选：{rc!r}')
        self.assertEqual(len(self.records()), n, '拒收了就不多任务')

    def test_goal_that_fails_the_title_checks_is_refused_and_the_old_title_stays(self):
        """句 8：目标等于主人原话、是问句、超过 40 字、只有 1 个字、含 #数字：need --do goal 被拒，旧标题不变。"""
        root, node = self.handoff_root()
        self.t.update(node['id'], status='running', turn=1, launched=time.time())
        for bad in (S1, '登录改成手机号？', '登' * 41, '登', '补 #3 的登录'):
            with self.subTest(goal=bad):
                rc = last_json(self.as_task(node['id'], 'need', '--do', 'goal', '--text', bad))
                self.assertIs(rc.get('ok'), False, f'{bad!r} 要被拒：{rc!r}')
                self.assertEqual(self.records()[root['id']].get('title'), TITLE, '旧标题不变')

    def mixed(self):
        """handoff 建根、直达、成员派活各来一次，三种入口建出的任务都在实例里。"""
        self.install('agy'); self.ready('agy')
        self.handoff_root()
        self.receive(f'{LEAD}：验证码用阿里云的', mid='om_direct2')
        self.e.as_lead(block(self.e.repo, '补登录页', plan=''))

    def test_no_task_is_titled_with_the_owner_words_and_create_refuses_them(self):
        """句 9：任何入口建成的任务，title 不等于主人那条原话，也不是它的前 20 字；非空的都过了 check_title；create(title=主人原话) 抛错。"""
        self.mixed()
        check = getattr(self.t, 'check_title', None)
        self.assertTrue(callable(check), '约定 2.12：任务模块要有 tasks.check_title')
        for t in self.records().values():
            title = norm(t.get('title'))
            for words in (S1, '验证码用阿里云的'):
                self.assertNotEqual(title, norm(words), f'{self.t.ref(t)} 的标题不照抄原话：{title!r}')
                self.assertNotEqual(title, norm(words)[:20], f'{self.t.ref(t)} 的标题不是原话前 20 字：{title!r}')
            if title: check(t['title'])
        self.assertRaises(Exception, self.e.task, title=S1)

    def test_titles_come_from_a_dispatcher_and_are_never_made_up_by_the_service(self):
        """句 10：title 非空的任务 title_source 都在登记的集合里；没有“需求 短名#N”“和 X 的对话”“收件箱续办”。"""
        self.mixed()
        for t in self.records().values():
            title = str(t.get('title') or '')
            if title: self.assertIn(t.get('title_source'), SOURCES, f'{self.t.ref(t)} 的标题来源要在登记的集合里：{t.get("title_source")!r}')
            self.assertNotIn('收件箱续办', title)
            self.assertFalse(title.startswith('需求 '), title)
            self.assertFalse(title.startswith('和 ') and title.endswith('的对话'), title)


class BusyTest(Base):
    """句 6：成员手上有活时来了新需求。【E3、E12、T3、T5】"""

    def test_new_need_for_a_busy_member_queues_under_a_new_root(self):
        """句 6：原话不进在跑任务的收件箱；建成需求根和根下排队的工作节点；根不开工；M 算排队、R 不算；X 空下来 M 开工，第一条提示里有原话。"""
        self.script([('好', [(['handoff', '--to', LEAD, '--need', 'new', '--title', NEW], '')])])
        old = self.e.task(status='running', title='老活', member=LEAD, thing='main')
        before = (self.inbox(old['id']), self.records()[old['id']].get('turn'))
        self.receive('官网也要有英文版', mid='om_new1')
        self.assertEqual((self.inbox(old['id']), self.records()[old['id']].get('turn')), before, '原话不进那个在跑任务的收件箱，它没有被叫醒')
        root = self.one_root()
        for _ in range(3): self.e.tick()
        root = self.records()[root['id']]
        self.assertEqual(root.get('status'), 'open', '跑过几拍根还是开着')
        self.assertNotIn(root['id'], self.e.launched, '任务循环没有给根开会话')
        self.assertFalse(root.get('session_id') or root.get('branch') or root.get('worktree'), f'根没有会话、分支、工作树：{root!r}')
        node, = self.kids(root['id'])
        self.assertEqual((node.get('status'), node.get('title'), node.get('member'), node.get('chat')), ('approved', NEW, LEAD, True))
        for cmd in ('/tasks', '/status', '/team'):
            self.assertEqual(self.rows_starting(self.ask(cmd), self.t.ref(root)), [], f'{cmd} 里 R 不算一件活')
        self.assertIn(self.t.ref(node), self.ask('/tasks'), 'M 算排队')
        self.t.update(old['id'], status='done')
        for _ in range(3): self.e.tick()
        self.assertEqual(self.records()[node['id']].get('status'), 'running', 'X 空下来 M 开工')
        self.assertIn('官网也要有英文版', self.t.first_prompt(self.t.load(node['id']), 'origin/main'), '第一条提示里的原话和主人发的逐字相同')


class RootTest(Base):
    """句 16–18：根的状态、根哪儿都不占、关根和重开。【E12、T5、T6】"""

    def test_root_is_only_open_or_closed_and_never_enters_work_states(self):
        """句 16：根的 status 只在 open、closed；update 到 approved、running 抛 InvalidTransition；closed 回 open 成功；工作节点到 open 抛错；/task 显示“开着”。"""
        root, node = self.handoff_root()
        self.assertIn(root.get('status'), ('open', 'closed'))
        self.assertTrue({'open', 'closed'} <= set(self.t.TASK_STATUSES), 'TASK_STATUSES 里有这两个')
        for bad in ('approved', 'running'):
            with self.subTest(status=bad): self.assertRaises(self.t.InvalidTransition, self.t.update, root['id'], status=bad)
        self.t.update(root['id'], status='closed'); self.assertEqual(self.records()[root['id']]['status'], 'closed')
        self.t.update(root['id'], status='open'); self.assertEqual(self.records()[root['id']]['status'], 'open')
        self.assertRaises(Exception, self.t.update, node['id'], status='open')
        out = self.ask(f'/task {self.t.ref(root)}')
        self.assertIn('开着', out); self.assertNotIn('状态未知', out)

    def test_root_is_started_nowhere_and_listed_as_no_work(self):
        """句 17：跑几拍，根没有会话、分支、工作树；/status、/tasks、看板（/team）里没有它。"""
        root, node = self.handoff_root()
        for _ in range(3): self.e.tick()
        root = self.records()[root['id']]
        self.assertEqual((root.get('status'), root['id'] in self.e.launched), ('open', False))
        self.assertFalse(root.get('session_id') or root.get('branch') or root.get('worktree'), f'根没有会话、分支、工作树：{root!r}')
        for cmd in ('/status', '/tasks', '/team'):
            self.assertEqual(self.rows_starting(self.ask(cmd), self.t.ref(root)), [], f'{cmd} 里没有根')
        self.assertTrue(self.rows_starting(self.ask('/tasks'), self.t.ref(node)), '根下的工作节点在 /tasks 里')

    def test_closing_a_root_cancels_its_work_and_speaking_to_it_reopens_it(self):
        """句 18：/task close 把根下的活节点都取消、根 closed，回执列出来；之后 短名#R 再加一句：根回 open，这句是下一条原话，根下起了一轮。"""
        root, node = self.handoff_root()
        R, N = self.t.ref(root), self.t.ref(node)
        out = self.ask(f'/task close {R}')
        self.assertEqual((self.records()[node['id']].get('status'), self.records()[root['id']].get('status')), ('cancelled', 'closed'), f'关根：{out!r}')
        self.assertIn(N, out, '回执列出来')
        self.ask(f'{R} 再加一句')
        root = self.records()[root['id']]
        self.assertEqual(root['status'], 'open', '根回到 open')
        self.assertEqual(root['need']['origin'][-1]['text'], '再加一句', '这句是它的下一条原话')
        self.assertEqual(len(self.kids(root['id'])), 2, '根下起了一轮')


class TreeTest(Base):
    """句 1、2：树的样子。【T1、T3】"""

    def test_task_dispatched_inside_a_task_hangs_under_it_with_the_same_root(self):
        """句 1：tree.parent 是派它的任务，tree.root 是它的根，tree.depth 是父的加一；tasks.py tree 一行一个节点。"""
        _, outs = self.e.as_lead(block(self.e.repo, '补登录页', plan=''))
        self.assertTrue(outs and outs[0].get('ok'), f'负责人在它的任务里派一件要办成：{outs!r}')
        parent = self.e.lead_task()
        new, = [t for t in self.records().values() if t.get('title') == '补登录页']
        ptree = self.records()[parent['id']].get('tree') or {}   # 主幕僚裁定：约定句 1 “depth 是父的加一”，不写死 1
        self.assertEqual(new.get('tree'), {'root': ptree.get('root'), 'parent': parent['id'], 'depth': (ptree.get('depth') or 0) + 1})
        r = self.as_task(parent['id'], 'tree', self.t.ref(parent))
        self.assertEqual(r.returncode, 0, 'tasks.py tree 要办得成：' + (r.stdout + r.stderr)[-300:])
        lines = [l for l in r.stdout.splitlines() if l.strip() and not l.startswith('{')]
        for t in (parent, new):   # 一行一个节点
            self.assertEqual(len([l for l in lines if self.t.ref(t) in l]), 1, r.stdout)

    def test_tasks_not_dispatched_for_an_owner_need_are_their_own_single_node_tree(self):
        """句 2：成员派出去的活、不是为主人的需求建的任务：自己是根（parent 空、depth 0），没有需求节点，need.origin 是空的。"""
        self.e.as_lead(block(self.e.repo, '补登录页', plan=''))
        self.e.task(owner=False, title='同事的活')
        self.assertEqual(self.roots(), [], '没有 kind=需求的节点')
        # 主幕僚裁定：'补登录页' 是负责人在自己任务里派的，归句 1（挂在父任务下），不属于句 2；句 2 只看替同事派的
        for t in [x for x in self.records().values() if x.get('title') in ('同事的活',)]:
            with self.subTest(title=t['title']):
                self.assertEqual(t.get('tree'), {'root': t['id'], 'parent': None, 'depth': 0})
                self.assertEqual((t.get('need') or {}).get('origin', []), [])


class UpgradeTest(Base):
    """句 11–13、15：迁移、升级等不等、空标题只有三处。【迁移：假实例状态 + 重启；静态】"""

    def legacy(self, tid):
        """把一条任务的记录改回升级前的样子：没有 tree、adds、need、kind，收件箱的行没有 cls。"""
        d = self.e.inst / 'state' / 'tasks' / str(tid)
        rec = json.loads((d / 'task.json').read_text(encoding='utf-8'))
        for k in ('tree', 'adds', 'need', 'kind'): rec.pop(k, None)
        (d / 'task.json').write_text(json.dumps(rec, ensure_ascii=False), encoding='utf-8')
        if (d / 'inbox.jsonl').exists():
            rows = [json.loads(l) for l in (d / 'inbox.jsonl').read_text(encoding='utf-8').splitlines()]
            for x in rows: x.pop('cls', None)
            (d / 'inbox.jsonl').write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows), encoding='utf-8')

    def restart(self):
        self.e.start(); self.b, self.t, self.tk = self.e.b, self.e.t, self.e.t._me(); self.fake = self.b.channels.get("fake")

    def test_legacy_tasks_get_tree_and_owner_adds_once_on_restart(self):
        """句 11、12：升级前建的任务（有 dispatched_by 的、没有的、在跑的各一个）起来以后都有 tree，状态和 updated 没变；主人那条指令逐字进 adds、编号不变；
        根上 origin_missing 是真、origin 是空列表；全貌里写着“升级前建的，没有主人的原始需求”；在跑的那条交回结果照常；再起来一次文件没有被重写。"""
        a = self.e.task(status='done', title='老活甲', dispatched_by={'member': 'old', 'task': 999})
        b = self.e.task(status='running', title='老活乙', turn=3)
        self.t.inbox_add(a['id'], '主人', True, '顺便把文案也改了')
        for x in (a, b): self.legacy(x['id'])
        path = lambda t: self.e.inst / 'state' / 'tasks' / str(t['id']) / 'task.json'
        before, mtime = self.records(), {t['id']: path(t).stat().st_mtime_ns for t in (a, b)}
        self.restart()
        after = self.records()
        for i, t in before.items():
            self.assertIn('tree', after[i], f'{t["title"]} 起来以后要有 tree')
            self.assertEqual((after[i]['status'], after[i].get('updated')), (t['status'], t.get('updated')), f'{t["title"]} 的状态和 updated 没变')
        self.assertEqual(after[a['id']]['tree']['parent'], None, '父任务已经不在：parent 是空')
        self.assertEqual([(x.get('n'), x.get('text')) for x in after[a['id']].get('adds', [])], [(1, '顺便把文案也改了')], '那条指令逐字在 adds 里、编号不变')
        self.assertIs(after[a['id']]['need']['origin_missing'], True)
        self.assertEqual(after[a['id']]['need']['origin'], [])
        out = self.ask(f'/task {self.t.ref(after[a["id"]])}')
        self.assertIn('升级前建的，没有主人的原始需求', out, out)
        self.t.update(b['id'], status='done'); self.t.event(b['id'], 'done', '做完了')
        mtime = {t['id']: path(t).stat().st_mtime_ns for t in (a, b)}   # 主幕僚裁定：交回结果本来就写文件，幂等从这之后算
        self.restart()
        self.assertEqual({i: path(self.records()[i]).stat().st_mtime_ns for i in mtime}, mtime, '再起来一次，文件没有被重写')

    def test_upgrade_waits_for_running_tasks_below_this_version(self):
        """句 13：UPGRADE.json 的 wait_below 等于 VERSION；upgrade.must_wait(源码目录, "5.3.0") 返回真。"""
        if json.loads((A.ROOT / 'UPGRADE.json').read_text(encoding='utf-8')).get('wait_below') != (A.ROOT / 'VERSION').read_text(encoding='utf-8').strip():
            self.skipTest('主幕僚裁定：约定 §3 第 13 条，wait_below 发版时由主幕僚改；发版合并请求里这条必须绿（发版时去掉这个跳过）')
        version = (A.ROOT / 'VERSION').read_text(encoding='utf-8').strip()
        self.assertEqual(json.loads((A.ROOT / 'UPGRADE.json').read_text(encoding='utf-8')).get('wait_below'), version)
        spec = importlib.util.spec_from_file_location('acc_tasktree_upgrade', A.APP / 'upgrade.py')
        mod = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, 'path', [str(A.APP), *sys.path]): spec.loader.exec_module(mod)
        with mock.patch.object(mod, 'current', lambda: version):   # 实例已经是本版：只看发布说明的 wait_below（实例还没有版本记录时 must_wait 恒为真，测不到东西）
            self.assertTrue(mod.must_wait(str(A.ROOT), '5.3.0'), '低于本版升级要等任务跑完')

    def test_empty_title_is_allowed_at_exactly_three_places(self):
        """句 15：直接调 tasks.create() 不带 title 抛错；全仓库传 untitled=True 的地方正好三处，其中一处在 inbox_rescue。"""
        self.assertRaises(Exception, self.t.create, repo=str(self.e.repo), brief='b')
        sites = untitled_sites()
        self.assertEqual(len(sites), 3, f'传 untitled=True 的调用处要正好三处：{sites!r}')
        self.assertEqual(len([s for s in sites if s[1] == 'inbox_rescue']), 1, f'其中一处在 inbox_rescue 的续办轮：{sites!r}')


if __name__ == '__main__':
    unittest.main()
