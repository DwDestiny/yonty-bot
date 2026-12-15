"""任务树 MR2（重做、换人；收件箱四类）验收：只按 contract.frozen.md §4.1“公开入口记号”、§4.4 MR2 第 1–19 句、§7 和文末主幕僚裁定写，不看实现。

Input:  test_accept_flow.Inst 的临时实例，开了假 IM（channels.fake.enabled=true）：主人的话只从 E12 进，主人收到了什么看假 IM 的 outbox；
        主控的台词（T2）经套接字交进这一轮的收件格、命令在这一轮里真的跑（照 test_ops_cmds.Harness）；成员在自己的任务里交的命令（T1、T3、T6）
        是带 FCB_TASK_ID 的 tasks.py 子进程；要字段就读 state/tasks/<内部号>/task.json、inbox.jsonl 和 inbox.state.json
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写；不联网，不连 IM，不起任何智能体

覆盖和不覆盖（都在各条的文件头句子后面点着）：
- 写了：句 1–3、5–16、19 的本地收件箱部分。句 7 的第一条提示照 MR1 的办法用实例自己的 first_prompt 取同一段文字，没起假 agy。
- 没写：句 4、18（约定写明由 tests/test_upward_relay.py、tests/test_tasks.py 等既有 CI 用例压住）；句 17（“折叠成一行”在约定里没有可断定的行格式）；
  句 19 的 need.txt、云端包和 /task move（MR2 时尚无这些入口；这里扫下一个任务目录里若已有这些文件也不许带材料）。
"""
import ast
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
import test_accept_flow as A  # noqa: E402
import test_acc_noclaude_chat as NC  # noqa: E402
import bases as TB  # noqa: E402
from bases import OWNER  # noqa: E402

CHAT = 'oc_p'
LEAD = '负责人'
SUB = '小乙'
OUTSIDE = '外人'
S1 = '把登录改成手机号'
TITLE = '补 PRD 第 1、2 节'
ADD = '顺便把文案也改了'
INSTRUCT = '按方案二办'
RECOVERY = '复工了，接着干'
SECRET = 'SECRET-MATERIAL-7f3a 这段授权内容不能扩散'
NEED_CLS = '需求'
INSTRUCTION_CLS = '指令'
RECOVERY_CLS = '恢复'
MATERIAL_CLS = '材料'


def bash(cmd): return {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': cmd}}]}}


def last_json(r):
    """一条 tasks.py 命令的回执（标准输出最后一行）；不是 JSON 就把原话带回来。"""
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError): return {'ok': None, 'raw': (r.stdout + r.stderr).strip()[-300:]}


def cls_sites():
    """app/ 源码里 inbox_add 的 cls 写处：需求/指令一类，恢复/材料一类。返回 (前者, 后者)。"""
    need, service = [], []
    for p in TB.app_python_sources():
        tree = ast.parse(p.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call): continue
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
            if name != 'inbox_add': continue
            for kw in node.keywords:
                if kw.arg != 'cls': continue
                src = ast.unparse(kw.value)
                if 'NEED_CLS' in src or 'INSTRUCTION_CLS' in src: need.append((p.name, node.lineno, src))
                if 'RECOVERY_CLS' in src or 'MATERIAL_CLS' in src: service.append((p.name, node.lineno, src))
    return need, service


class Base(NC.Base):
    """没装 Claude 那份验收的底座（临时实例、假 agy）加假 IM。造场景用夹具和实例自己的任务模块；断言只经 E3、E12、T1、T3、T6 和任务记录。"""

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
        self.b.stream_claude = stream

    def records(self):
        """实例里每条任务记录（state/tasks/<内部号>/task.json），按内部号。"""
        return {int(p.parent.name): json.loads(p.read_text(encoding='utf-8'))
                for p in sorted((self.e.inst / 'state' / 'tasks').glob('*/task.json'))}

    def inbox(self, tid):
        p = self.e.inst / 'state' / 'tasks' / str(tid) / 'inbox.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def inbox_state(self, tid):
        p = self.e.inst / 'state' / 'tasks' / str(tid) / 'inbox.state.json'
        try: return json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError): return {}

    def roots(self): return [t for t in self.records().values() if t.get('kind') == '需求']
    def kids(self, rid): return [t for t in self.records().values() if (t.get('tree') or {}).get('parent') == rid]

    def one_root(self):
        rs = self.roots()
        self.assertEqual(len(rs), 1, f'要正好建成一件需求根（kind=需求）：{rs!r}')
        return rs[0]

    def as_task(self, tid, *args, input=''):
        """成员在自己的任务里交一条命令（T1、T3、T6）。返回 CompletedProcess。"""
        self.b.grant(os.getpid(), {'task': tid})   # 服务在线时按来访进程的父进程登记认任务；环境变量只是任务环境的一部分，不算身份
        try:
            return subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), *args], input=input, capture_output=True, text=True,
                                  env=self.e.clean_env(FCB_TASK_ID=tid), cwd=str(self.e.inst), timeout=60)
        finally: self.b.ungrant(os.getpid())

    def handoff_root(self, mid='om_need1', text=S1, title=TITLE, extra=()):
        """主控交 handoff --to 负责人（T2），主人那句从假 IM 进。返回 (根, 根下的第一件工作节点)。"""
        self.script([('好', [(['handoff', '--to', LEAD, *extra, '--title', title], '')])])
        self.receive(text, mid=mid)
        root = self.one_root(); kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'根下要正好有一件工作节点：{kids!r}')
        return root, kids[0]

    def add_member(self, name, parent=None, repo=None):
        """造一个成员；parent 写上级成员名。成员加进这个仓库所在的项目。"""
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        kw = dict(do='add', name=name, repo=str(repo or self.e.repo), intro='验收用的成员', objective='把活做好')
        if parent: kw['parent'] = parent
        ok, msg = self.t.members.command(self.t._me(), 'member', kw, ctx)
        self.assertTrue(ok, msg)
        return name

    def child(self, parent, title='子任务', status='approved', member=LEAD, **kw):
        """挂在 parent 下的一个任务节点（造树用）。"""
        return self.e.task(title=title, status=status, member=member, thing=kw.pop('thing', f'成员-{member}'), tree={'parent': parent['id']}, **kw)

    def finish(self, task, report='结论：旧报告结论\n\n报告摘录开头\n正文'):
        """把一个节点造成已结束，并留下一份完成报告。返回结束后的记录。"""
        self.t.update(task['id'], status='done', finished=time.time(), _force=True)
        self.t.event(task['id'], 'done', report)
        return self.records()[task['id']]

    def start(self, task):
        self.t.update(task['id'], status='running', turn=(task.get('turn') or 0) or 1, launched=time.time(), _force=True)
        return self.records()[task['id']]

    def viewer(self):
        """树外一件在跑的任务，用它交只读的 need/tree（T3）。"""
        return self.start(self.e.task(title='看树的人', member=LEAD, thing='成员-负责人', status='approved'))

    def need_text(self, as_tid, ref):
        r = self.as_task(as_tid, 'need', ref)
        rc = last_json(r)
        self.assertEqual((r.returncode, rc.get('ok')), (0, True), 'tasks.py need 要办得成：' + (r.stdout + r.stderr)[-500:])
        return rc.get('msg') or ''

    def tree_text(self, as_tid, ref):
        r = self.as_task(as_tid, 'tree', ref)
        rc = last_json(r)
        self.assertEqual((r.returncode, rc.get('ok')), (0, True), 'tasks.py tree 要办得成：' + (r.stdout + r.stderr)[-500:])
        return '\n'.join(l for l in r.stdout.splitlines() if l.strip() and not l.startswith('{'))

    def grant_material(self, tid, name='material.txt', content=SECRET):
        """任务用 tasks.py grant 申请，主人批了；返回收件箱里那条材料。"""
        path = self.e.work / 'secret' / name
        path.write_text(content + '\n', encoding='utf-8')
        r = self.as_task(tid, 'grant', '--read', str(path), '--why', '验收要看这份材料')
        rc = last_json(r)
        self.assertTrue(rc.get('ok'), f'tasks.py grant 要先收得下：{rc!r}；{(r.stdout + r.stderr)[-300:]}')
        self.ask('/approve g1')
        rows = [x for x in self.inbox(tid) if content in x.get('text', '') or x.get('text', '').startswith('[读权限')]
        self.assertEqual(len(rows), 1, f'批了以后材料要进这个任务的收件箱：{self.inbox(tid)!r}')
        return rows[0]

    def redo(self, task):
        return self.ask(f'/task redo {self.t.ref(task)}')

    def redone_nodes(self, old):
        return [t for t in self.records().values() if t.get('redo_of') == old['id']]

    def command_order_fixture(self):
        root, node = self.handoff_root()
        self.t.inbox_take(node['id'])   # 在跑那一轮开工时会取走第一条；后面只看我门新放的
        return root, self.start(node)


class OrderTest(Base):
    """句 1：同一轮命令严格按书写顺序。【E3、T2】"""

    def test_cancel_written_before_handoff_lands_first(self):
        """句 1：主控先写取消、再写转交：取消先落地，转交的话没有进被取消任务的收件箱。"""
        root, node = self.command_order_fixture()
        memo = '重开：权限已补齐，接着做'
        self.script([('好', [(['task', '--do', '取消任务', '--task', self.t.ref(node), '--arg', '权限补齐，取消旧排队任务并重开'], ''),
                             (['handoff', '--to', LEAD, '--need', self.t.ref(root)], memo)])])
        self.receive('权限补齐了，接着做', mid='om_order1')
        self.assertEqual(self.records()[node['id']].get('status'), 'cancelled')
        self.assertNotIn(memo, '\n'.join(x.get('text', '') for x in self.inbox(node['id'])), '转交的话没有进被取消任务的收件箱')
        self.assertTrue(any(t['id'] != node['id'] and (memo in '\n'.join(x.get('text', '') for x in self.inbox(t['id'])) or memo in (t.get('brief') or ''))
                            for t in self.records().values()), '转交的话照书写顺序落到取消之后的去处')


class CancelNeedTest(Base):
    """句 2：取消时没取的主人话逐字读得到、标去向。【E12、T3】"""

    def test_cancelled_tasks_unread_owner_words_are_in_need_with_where_they_went(self):
        """句 2：在跑时主人发 短名#N 顺便把文案也改了，紧接着取消：need 里那句逐字读得到、标着转去哪一件；取消回执写去向。"""
        root, node = self.command_order_fixture()
        self.receive(f'{self.t.ref(node)} {ADD}', mid='om_add1')
        before = set(self.records())
        out = self.ask(f'/task cancel {self.t.ref(node)}')
        new = [t for i, t in self.records().items() if i not in before]
        self.assertEqual(len(new), 1, f'没取的主人话要转到一个去处：{out!r}；{self.records()!r}')
        target = new[0]
        self.assertIn(self.t.ref(target), out, '取消回执写清转到哪一件')
        viewer = self.viewer()
        text = self.need_text(viewer['id'], self.t.ref(node))
        self.assertIn(ADD, text, '那句主人原话逐字读得到')
        at = text.find(ADD)
        self.assertIn(self.t.ref(target), text[at:at + 240], '那句旁边标着转去了哪一件')
        self.assertTrue(re.search(r'转(?:到|去|走)', text[at:at + 240]), text)


class InboxClassesTest(Base):
    """句 3、5：收件箱四类；cls 写处静态登记。【T1、T3、静态】"""

    def test_owner_words_upper_instruct_recovery_and_material_have_their_own_classes(self):
        """句 3：主人直达 cls=需求、上级 instruct cls=指令，进 adds 或 need.origin；恢复、材料只在收件箱，need 里没有后两类的任何一句。"""
        root, node = self.command_order_fixture()
        child = self.start(self.child(node, title='改文案'))
        self.receive(f'{self.t.ref(child)} {ADD}', mid='om_cls_need')
        owner_rows = [x for x in self.inbox(child['id']) if x.get('text') == ADD]
        self.assertEqual(len(owner_rows), 1, self.inbox(child['id']))
        self.assertEqual(owner_rows[0].get('cls'), NEED_CLS, '主人直达的话 cls=需求')
        chain = json.dumps((self.records()[child['id']].get('adds') or []) + [(self.records()[root['id']].get('need') or {}).get('origin') or []], ensure_ascii=False)
        self.assertIn(ADD, chain, '主人直达的话在 adds 或 need.origin 里')

        r = self.as_task(node['id'], 'instruct', '--task', self.t.ref(child), input=INSTRUCT)
        self.assertTrue(last_json(r).get('ok'), '上级 instruct 要办得成：' + (r.stdout + r.stderr)[-400:])
        ins_rows = [x for x in self.inbox(child['id']) if x.get('text') == INSTRUCT]
        self.assertEqual(len(ins_rows), 1, self.inbox(child['id']))
        self.assertEqual(ins_rows[0].get('cls'), INSTRUCTION_CLS, '上级 instruct cls=指令')
        self.assertIn(INSTRUCT, json.dumps(self.records()[child['id']].get('adds') or [], ensure_ascii=False), '上级指令进 adds')

        self.t.inbox_add(child['id'], '服务', True, RECOVERY, upper=True, cls=RECOVERY_CLS)
        mat = self.grant_material(child['id'])
        self.assertEqual(mat.get('cls'), MATERIAL_CLS, '读取申请批了的内容 cls=材料')
        rows = self.inbox(child['id'])
        rec_row = next((x for x in rows if RECOVERY in x.get('text', '')), {})
        self.assertEqual(rec_row.get('cls'), RECOVERY_CLS, '恢复类 cls=恢复')
        adds_text = json.dumps(self.records()[child['id']].get('adds') or [], ensure_ascii=False)
        self.assertNotIn(RECOVERY, adds_text, '恢复类不进需求链')
        self.assertNotIn('[读权限', adds_text, '授权材料不进需求链')
        text = self.need_text(node['id'], self.t.ref(child))
        self.assertNotIn(RECOVERY, text, 'tasks.py need 里没有恢复类')
        self.assertNotIn('[读权限', text, 'tasks.py need 里没有授权材料')
        self.assertNotIn(SECRET, text)

    def test_inbox_add_cls_call_sites_are_exactly_the_registered_ones(self):
        """句 5：传 cls 是需求/指令的调用处正好 9 处；传恢复/材料的正好 7 处（#284 取码批准结果、成员加宽申请批准结果各加 1 处，主幕僚 12-14、12-15 登记），多一处、少一处都红。"""
        need, service = cls_sites()
        self.assertEqual(len(need), 9, f'cls 是需求/指令的 inbox_add 调用处要正好 9 处：{need!r}')
        self.assertEqual(len(service), 7, f'cls 是恢复/材料的 inbox_add 调用处要正好 7 处：{service!r}')


class RedoTest(Base):
    """句 6、7、10、15：重做工作节点。【E3、E12、T6、T8】"""

    def test_redo_copies_the_node_shape_supersedes_the_replaced_one_and_uses_no_model(self):
        """句 6、15：重做出来的新节点树位置、标题、任务书、验证、角色、成员都和旧的一样；旧节点只多 superseded_by；从命令到排上没有多起模型。"""
        root, node = self.command_order_fixture()
        node = self.finish(node)
        before = dict(self.records()[node['id']]); nstreams = len(self.e.streams)
        self.redo(node)
        new = self.redone_nodes(node)
        self.assertEqual(len(new), 1, f'要正好重做一个新节点：{self.records()!r}')
        new = new[0]
        for k in ('title', 'brief', 'verify', 'role', 'member'):
            self.assertEqual(new.get(k), before.get(k), k)
        self.assertEqual(new.get('tree'), before.get('tree'))
        self.assertEqual(new.get('status'), 'approved', '新节点是排队')
        old = self.records()[node['id']]
        self.assertEqual(old.get('superseded_by'), new['id'])
        comparable_old = {k: v for k, v in old.items() if k not in ('superseded_by', 'updated')}
        comparable_before = {k: v for k, v in before.items() if k != 'updated'}
        self.assertEqual(comparable_old, comparable_before, '旧节点别的没变')
        self.assertEqual(len(self.e.streams), nstreams, '重做不经过模型')

    def test_redo_first_prompt_carries_live_adds_and_the_prior_report_but_not_service_or_material_rows(self):
        """句 7：第一条提示带旧节点没作废、没转走的 adds（逐字）、“重做自 短名#N”、上一份报告的结论行和不超过 600 字摘录；不带恢复类、材料类。"""
        root, node = self.command_order_fixture()
        keep, voided, moved = '追加：错误提示改成中文', '作废：别动按钮', '转走：这句去别的任务'
        adds = [
            {'n': 1, 'text': keep, 'cls': NEED_CLS, 'owner': True},
            {'n': 2, 'text': voided, 'cls': NEED_CLS, 'owner': True, 'void': {'by': '主人', 'at': time.time()}},
            {'n': 3, 'text': moved, 'cls': NEED_CLS, 'owner': True, 'moved_to': 99999},
        ]
        self.t.update(node['id'], adds=adds)
        self.t.inbox_add(node['id'], '服务', True, RECOVERY, upper=True, cls=RECOVERY_CLS)
        self.t.inbox_add(node['id'], '服务', False, '[读权限 g9] ' + SECRET, cls=MATERIAL_CLS)
        report = '结论：旧报告结论\n\n报告摘录开头 ' + ('长' * 700) + ' 报告末尾不应全带'
        node = self.finish(node, report)
        self.redo(node)
        new = self.redone_nodes(node)
        self.assertEqual(len(new), 1, f'要正好重做一个新节点：{self.records()!r}')
        prompt = self.t.first_prompt(self.t.load(new[0]['id']), 'origin/main')
        self.assertIn(keep, prompt)
        self.assertNotIn(voided, prompt)
        self.assertNotIn(moved, prompt)
        self.assertIn('重做自 ' + self.t.ref(node), prompt)
        self.assertIn('结论：旧报告结论', prompt)
        self.assertIn('报告摘录开头', prompt)
        self.assertNotIn('报告末尾不应全带', prompt, '上一份报告只带不超过 600 字的摘录')
        self.assertNotIn(RECOVERY, prompt)
        self.assertNotIn(SECRET, prompt)

    def test_redo_is_refused_while_a_live_child_is_under_the_old_node(self):
        """句 10：旧节点下还有活着的子任务：重做被拒，回执说先收掉它们。"""
        root, node = self.command_order_fixture()
        node = self.finish(node)
        child = self.child(node, title='还在做的子任务', status='approved')
        out = self.redo(node)
        self.assertIn('先收', out, out)
        self.assertEqual(self.redone_nodes(node), [], '拒了就没有新节点')
        self.assertNotIn('superseded_by', self.records()[node['id']])


class RedoRootTest(Base):
    """句 8、9：重做需求根；旧根转发。【E12、T6、T3】"""

    def test_redoing_a_root_moves_the_whole_ended_subtree_to_the_new_root(self):
        """句 8：新根继承 need.origin、need.rules、origin_missing、goal_by 和 rules-snap.json；三个已结束子节点改挂新根，状态和 updated 没变；两个 tree 视图分开。"""
        root, node = self.command_order_fixture()
        children = [node, self.child(root, title='子任务甲'), self.child(root, title='子任务乙')]
        for x in children: self.finish(x)
        viewer = self.viewer()
        before = self.records()
        snap_path = self.e.inst / 'state' / 'tasks' / str(root['id']) / 'rules-snap.json'
        self.assertTrue(snap_path.exists(), '前提：旧根有提出时的 rules-snap.json')
        snap = snap_path.read_bytes()
        need_before = {k: (before[root['id']].get('need') or {}).get(k) for k in ('origin', 'rules', 'origin_missing', 'goal_by')}
        self.redo(root)
        new_roots = [t for t in self.roots() if t['id'] != root['id'] and t.get('redo_of') == root['id']]
        self.assertEqual(len(new_roots), 1, f'要正好重做一个新根：{self.records()!r}')
        new_root = new_roots[0]
        self.assertEqual(new_root.get('status'), 'open')
        need_after = {k: (self.records()[new_root['id']].get('need') or {}).get(k) for k in ('origin', 'rules', 'origin_missing', 'goal_by')}
        self.assertEqual(need_after, need_before)
        new_snap_path = self.e.inst / 'state' / 'tasks' / str(new_root['id']) / 'rules-snap.json'
        self.assertEqual(new_snap_path.read_bytes() if new_snap_path.exists() else b'', snap, 'rules-snap.json 逐字相同')
        for x in children:
            old, now = before[x['id']], self.records()[x['id']]
            self.assertEqual((now.get('tree') or {}).get('root'), new_root['id'], f'{x["title"]} 的 tree.root 改指新根')
            if (old.get('tree') or {}).get('parent') == root['id']:
                self.assertEqual((now.get('tree') or {}).get('parent'), new_root['id'], f'{x["title"]} 的 tree.parent 改指新根')
            self.assertEqual((now.get('status'), now.get('updated')), (old.get('status'), old.get('updated')), '子节点状态和 updated 没变')
        whole = self.tree_text(viewer['id'], self.t.ref(self.records()[new_root['id']]))
        for x in [self.records()[new_root['id']]] + [self.records()[x['id']] for x in children]:
            self.assertEqual(len([l for l in whole.splitlines() if self.t.ref(x) in l]), 1, whole)
        old_tree = self.tree_text(viewer['id'], self.t.ref(self.records()[root['id']]))
        lines = [l for l in old_tree.splitlines() if l.strip()]
        self.assertEqual(len(lines), 1, old_tree)
        self.assertIn(self.t.ref(self.records()[root['id']]), lines[0])

    def test_words_to_a_superseded_root_go_to_the_new_root_and_the_receipt_says_so(self):
        """句 9：对被顶替的旧根发 短名#R 内容：原话进新根的 need.origin（标 moved_from），回执写“已由 短名#R′ 顶替”。"""
        root, node = self.command_order_fixture()
        self.finish(node)
        self.redo(root)
        new_roots = [t for t in self.roots() if t['id'] != root['id'] and t.get('redo_of') == root['id']]
        self.assertEqual(len(new_roots), 1, '先办成重做根')
        new_root = new_roots[0]
        words = '再补一条给新根'
        out = self.ask(f'{self.t.ref(self.records()[root["id"]])} {words}')
        origins = (self.records()[new_root['id']].get('need') or {}).get('origin') or []
        hit = [x for x in origins if x.get('text') == words]
        self.assertEqual(len(hit), 1, f'原话进了新根：{origins!r}')
        self.assertTrue(hit[0].get('moved_from'), f'这条标 moved_from：{hit[0]!r}')
        self.assertIn('已由', out); self.assertIn(self.t.ref(self.records()[new_root['id']]), out); self.assertIn('顶替', out)


class CancelCascadeTest(Base):
    """句 11：取消级联。【T6、T3】"""

    def test_cancelling_a_task_cancels_live_children_and_lists_them_but_not_finished_ones(self):
        """句 11：取消一个有活着的子节点的任务：子节点一起变成已取消，回执列出它们；已经结束的子节点不动。"""
        root, node = self.command_order_fixture()
        live = self.child(node, title='活着的子任务', status='running')
        done = self.finish(self.child(node, title='已结束的子任务'))
        before_done = dict(self.records()[done['id']])
        out = self.ask(f'/task cancel {self.t.ref(node)}')
        self.assertEqual(self.records()[node['id']].get('status'), 'cancelled')
        self.assertEqual(self.records()[live['id']].get('status'), 'cancelled')
        self.assertIn(self.t.ref(live), out, '取消回执列出一起取消的子节点')
        after_done = self.records()[done['id']]
        self.assertEqual((after_done.get('status'), after_done.get('updated')), (before_done.get('status'), before_done.get('updated')), '已经结束的子节点不动')


class ReassignTest(Base):
    """句 12：换人。【T6、T3】"""

    def reassign(self, task, who=SUB):
        return self.ask(f'/task reassign {self.t.ref(task)} --to {who}')

    def test_unstarted_task_reassign_only_changes_member(self):
        """句 12 前半：没开工的任务 /task reassign --to Y：member 变成 Y，别的字段不变。"""
        self.add_member(SUB)
        root, node = self.handoff_root()
        before = dict(self.records()[node['id']])
        out = self.reassign(node)
        after = self.records()[node['id']]
        self.assertEqual(after.get('member'), SUB, out)
        self.assertEqual(set(after), set(before), '没多出别的字段')
        for k in before:
            if k not in ('member', 'updated'): self.assertEqual(after.get(k), before.get(k), k)

    def test_started_task_reassign_stops_the_replaced_node_and_starts_a_new_one_for_the_new_member(self):
        """句 12 后半：开了工的：旧节点停下，新节点给 Y，带的和重做一样。Y 不在岗、不是这个项目的：拒。"""
        self.add_member(SUB)
        root, node = self.command_order_fixture()
        keep = '换人前要带上的追加'
        self.t.update(node['id'], adds=[{'n': 1, 'text': keep, 'cls': NEED_CLS, 'owner': True}])
        node = self.records()[node['id']]
        out = self.reassign(node)
        old = self.records()[node['id']]
        self.assertNotEqual(old.get('status'), 'running', '旧节点停下')
        new = [t for t in self.records().values() if t.get('redo_of') == node['id'] and t.get('member') == SUB]
        self.assertEqual(len(new), 1, f'新节点给 Y：{out!r}；{self.records()!r}')
        for k in ('tree', 'title', 'brief', 'verify', 'role'):
            self.assertEqual(new[0].get(k), node.get(k), k)
        self.assertEqual(new[0].get('status'), 'approved')
        prompt = self.t.first_prompt(self.t.load(new[0]['id']), 'origin/main')
        self.assertIn(keep, prompt, '带的和第 7 句一样：没作废、没转走的追加逐字带进第一条提示')

    def test_reassign_to_a_retired_or_out_of_project_member_is_refused(self):
        """句 12 末尾：Y 不在岗、不是这个项目的：拒。先办成一次正常换人，免得命令还不存在时这条空转。"""
        self.add_member(SUB)
        self.add_member('退场乙'); TB.edit_member(self.t, '退场乙', status='retired')
        other_repo = self.e.work / 'other-proj'
        A.git_repo(other_repo, self.e.base / 'other-proj.git')
        self.add_member(OUTSIDE, repo=other_repo)
        root, node = self.handoff_root()
        self.reassign(node)
        self.assertEqual(self.records()[node['id']].get('member'), SUB, '前提：正常换人先办成')
        for who in ('退场乙', OUTSIDE):
            with self.subTest(who=who):
                out = self.reassign(node, who)
                self.assertEqual(self.records()[node['id']].get('member'), SUB, out)
                self.assertFalse(self.redone_nodes(node), out)


class MemberCtlTest(Base):
    """句 13：上级成员在自己任务里的重做权限。【T1】"""

    def test_upper_member_can_redo_only_inside_its_own_subtree_and_cannot_reassign(self):
        """句 13：上级成员 task --do 重做：只能对自己子树里的任务；换人不行。"""
        self.add_member(SUB, parent=LEAD); self.add_member('小丙')
        root, node = self.command_order_fixture()
        mine = self.finish(self.child(node, '下级任务', member=SUB))
        ref = self.t.ref(mine)
        r = self.as_task(node['id'], 'task', '--do', '重做', '--task', ref)
        self.assertTrue(last_json(r).get('ok'), '上级重做下级任务要办成：' + (r.stdout + r.stderr)[-400:])
        self.assertEqual(len(self.redone_nodes(mine)), 1)
        outside = self.finish(self.e.task(title='别线任务', thing='老任务', status='done'))
        r2 = self.as_task(node['id'], 'task', '--do', '重做', '--task', self.t.ref(outside))
        self.assertFalse(last_json(r2).get('ok'), '子树外的要拒')
        self.assertEqual(self.redone_nodes(outside), [])
        r3 = self.as_task(node['id'], 'task', '--do', '换人', '--task', ref, '--arg', SUB)
        self.assertFalse(last_json(r3).get('ok'), '成员的任务里换人不行')

    def test_upper_member_can_cancel_only_inside_its_own_subtree(self):
        """句 13 的取消半边：上级成员在自己任务里 task --do 取消任务，子树里办成，子树外拒。"""
        self.add_member(SUB, parent=LEAD); self.add_member('小丙')
        root, node = self.command_order_fixture()
        mine = self.child(node, '下级要取消的任务', member=SUB, status='approved')
        r = self.as_task(node['id'], 'task', '--do', '取消任务', '--task', self.t.ref(mine), '--arg', '上级验收取消')
        self.assertTrue(last_json(r).get('ok'), '上级取消下级任务要办成：' + (r.stdout + r.stderr)[-400:])
        self.assertEqual(self.records()[mine['id']].get('status'), 'cancelled')
        outside = self.e.task(title='别线要取消的任务', thing='老任务', status='approved')
        r2 = self.as_task(node['id'], 'task', '--do', '取消任务', '--task', self.t.ref(outside), '--arg', '上级验收取消')
        self.assertFalse(last_json(r2).get('ok'), '子树外的要拒')
        self.assertEqual(self.records()[outside['id']].get('status'), 'approved')


class ColleagueTest(Base):
    """句 14：同事不能重做、换人。【T6】"""

    def test_colleague_redo_and_reassign_get_the_same_refusal_as_clean(self):
        """句 14：不是派活人也不是主人的同事发 /task redo；同事发 /task reassign：被拒，和今天 /task clean 的拒绝一样。"""
        root, node = self.command_order_fixture(); node = self.finish(node)
        clean = self.ask(f'/task clean {self.t.ref(node)}', sender=A.MATE)
        redo = self.ask(f'/task redo {self.t.ref(node)}', sender=A.MATE)
        reassign = self.ask(f'/task reassign {self.t.ref(node)} --to {LEAD}', sender=A.MATE)
        # 主幕僚 12-14 裁定：看不见的任务统一回没有这个任务；几种操作的拒绝原话一样这条不变
        self.assertIn('没有这个任务', clean)
        self.assertEqual((clean, clean), (redo, reassign))
        self.assertEqual(self.redone_nodes(node), [])
        self.assertEqual(self.records()[node['id']].get('member'), node.get('member'))


class MaterialCarryTest(Base):
    """句 16、19：授权材料不扩散。【E12、T1、T3】"""

    def test_redone_and_reassigned_nodes_do_not_copy_grant_material_and_can_apply_again(self):
        """句 16：重做、换人建的新节点收件箱没有旧节点那份授权材料，tasks.py grant 照常能重新申请。"""
        self.add_member(SUB)
        root, node = self.command_order_fixture()
        self.t.inbox_add(node['id'], '服务', False, '[读权限 g9] ' + SECRET, cls=MATERIAL_CLS)
        node = self.finish(node)
        self.redo(node)
        made = self.redone_nodes(node)
        self.assertEqual(len(made), 1, '先办成重做')
        for i, new in enumerate(made):
            self.assertNotIn(SECRET, '\n'.join(x.get('text', '') for x in self.inbox(new['id'])), '重做的新节点不带授权材料')
            self.start(new)
            path = self.e.work / 'secret' / f'again-{i}.txt'; path.write_text('重新申请的内容', encoding='utf-8')
            r = self.as_task(new['id'], 'grant', '--read', str(path), '--why', '新节点重新申请')
            self.assertTrue(last_json(r).get('ok'), f'tasks.py grant 照常能重新申请：{last_json(r)!r}')

        second = self.child(root, title='换人前带材料', member=LEAD, status='running')
        self.t.inbox_add(second['id'], '服务', False, '[读权限 g8] ' + SECRET, cls=MATERIAL_CLS)
        self.ask(f'/task reassign {self.t.ref(second)} --to {SUB}')
        moved = [t for t in self.records().values() if t.get('redo_of') == second['id'] and t.get('member') == SUB]
        self.assertEqual(len(moved), 1, '先办成换人')
        self.assertNotIn(SECRET, '\n'.join(x.get('text', '') for x in self.inbox(moved[0]['id'])), '换人建的新节点不带授权材料')
        self.start(moved[0])
        path = self.e.work / 'secret' / 'again-reassign.txt'; path.write_text('换人后重新申请的内容', encoding='utf-8')
        r = self.as_task(moved[0]['id'], 'grant', '--read', str(path), '--why', '换人后重新申请')
        self.assertTrue(last_json(r).get('ok'), f'换人后的新节点 tasks.py grant 照常能重新申请：{last_json(r)!r}')

    def test_cancel_transfers_owner_words_but_leaves_material_recovery_and_unclassified_rows(self):
        """句 19（本地收件箱部分）：取消时主人的话转走；授权材料标 left，回执写“1 条授权材料没转”；没标 cls 和恢复类也没转，回执写“2 条没转”；下一个任务没有材料的任何一段。"""
        root, node = self.command_order_fixture()
        mat = self.grant_material(node['id'])
        self.assertEqual(mat.get('cls'), MATERIAL_CLS, '前提：批准进收件箱的是 cls=材料')
        self.receive(f'{self.t.ref(node)} {ADD}', mid='om_add_cancel')
        self.t.inbox_add(node['id'], '主控', False, '升级前没标类别的老条目')
        self.t.inbox_add(node['id'], '服务', True, RECOVERY, upper=True, cls=RECOVERY_CLS)
        before = set(self.records())
        out = self.ask(f'/task cancel {self.t.ref(node)}')
        new = [t for i, t in self.records().items() if i not in before]
        moved_targets = [t for t in self.records().values() if t['id'] != node['id'] and any(x.get('text') == ADD for x in self.inbox(t['id']))]
        self.assertEqual(len(moved_targets), 1, f'主人的话转走了：{out!r}；{self.records()!r}')
        self.assertIn(self.t.ref(moved_targets[0]), out, '去向在取消回执里')
        self.assertIn('1 条授权材料没转', out)
        self.assertIn('2 条没转', out)
        old_rows = self.inbox(node['id'])
        self.assertTrue(any(SECRET in x.get('text', '') or x.get('text', '').startswith('[读权限') for x in old_rows), '材料留在原任务的收件箱里')
        material_n = next((x.get('n') for x in old_rows if SECRET in x.get('text', '') or x.get('text', '').startswith('[读权限')), None)
        st = self.inbox_state(node['id'])
        left = bool(st.get('left', {}).get(str(material_n))) or any(x.get('n') == material_n and x.get('left') for x in old_rows)
        self.assertTrue(left, f'材料那条标 left：raw={old_rows!r} state={st!r}')
        self.assertTrue(any(x.get('text') == '升级前没标类别的老条目' for x in old_rows), '没标 cls 的老条目没转')
        self.assertTrue(any(x.get('text') == RECOVERY for x in old_rows), '恢复类没转')
        target = moved_targets[0]
        target_inbox = '\n'.join(x.get('text', '') for x in self.inbox(target['id']))
        for piece in (SECRET[:18], SECRET[len(SECRET) // 2:len(SECRET) // 2 + 18], SECRET[-18:]):
            self.assertNotIn(piece, target_inbox, '下一个任务的收件箱没有材料的任何一段')
        d = self.e.inst / 'state' / 'tasks' / str(target['id'])
        for name in ('need.txt', 'cloud-body.json'):
            p = d / name
            if p.exists():
                body = p.read_text(encoding='utf-8', errors='replace')
                for piece in (SECRET[:18], SECRET[len(SECRET) // 2:len(SECRET) // 2 + 18], SECRET[-18:]):
                    self.assertNotIn(piece, body, f'{name} 没有材料的任何一段')


if __name__ == '__main__':
    unittest.main()
