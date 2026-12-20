"""点名智能体不换家、权限跟成员走、原子交接的结构性和并发测试。
Input: test_acc_noclaude_task.NoClaudeTask 的干净 PATH 夹具；仓库源码 AST
Output: unittest 结果
Pos: app/agents.py、app/tasks.py、app/tasks_run.py、app/tasks_quota.py、app/members.py 的回归测试
"""
import ast, json, os, threading, time, unittest
from pathlib import Path
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_acc_noclaude_task as acc  # noqa: E402
from test_acc_noclaude_task import AGY_MODEL, DEVIN_MODEL  # noqa: E402
import test_ops_cmds_b as OB  # noqa: E402
from bases import repo_files  # noqa: E402


def last_rec(r, case):
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception: raise AssertionError('回执不是 JSON：' + r.stdout + r.stderr)


class ExplicitAgentMatrixTest(acc.NoClaudeTask):
    """入口 ×（点名可用 / 点名不可用 / 没指定）：点名不可用只拒绝，不落到缺省链。"""

    def setUp(self):
        super().setUp()
        self.environment('agy', 'devin')

    def dispatch_rec(self, title, agent='__missing__'):
        lead = self.lead()
        extra = () if agent == '__missing__' else ('--agent', agent)
        self.plan_n += 1
        body = f"先定底座\n任务:\n- {title} | src |\n- 评审 | | {title}\n"
        args, stdin = OB.plan(name='矩阵' + title, ver='1.0.' + str(self.plan_n), body=body, extra=('--another', '矩阵测试'))
        self.b.grant(os.getpid(), {'task': lead['id']})
        try:
            rec = last_rec(self.run_cmd(args, stdin), title)
            if not rec.get('ok'): return rec
            args, stdin = OB.dispatch(self.e.repo, title=title, plan_='矩阵' + title, extra=extra)
            r = self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())
        return last_rec(r, title)

    def test_entry_matrix(self):
        self.lead()
        cases = []
        # tasks.py dispatch 新建任务的 --agent，以及派活兜底：没指定才走缺省链。
        for state, agent in (('可用', 'agy'), ('不可用', 'claude'), ('没指定', '__missing__')):
            with self.subTest('tasks.py dispatch', state=state):
                before_n = len(self.t.all_tasks())
                rec = self.dispatch_rec({'可用': '甲', '不可用': '乙', '没指定': '丙'}[state], agent)
                if state == '不可用':
                    self.assertFalse(rec['ok'], rec)
                    self.assertIn('点名要', rec.get('error', '')); self.assertIn('现在可用于这个项目', rec.get('error', ''))
                    self.assertEqual(len(self.t.all_tasks()), before_n, '点名不可用却生成了任务（可能沿缺省链改投别家）')
                else:
                    self.assertTrue(rec['ok'], rec)
                    tid = int(rec['msg'].split('proj#', 1)[1].split()[0]) if 'proj#' in rec.get('msg', '') else None
                    t = self.t.load(tid)
                    self.assertEqual(t.get('agent') or 'claude', 'agy')
                    if state == '可用': self.assertEqual(t.get('agent_req'), 'agy')
                    else: self.assertFalse(t.get('agent_req'))
                cases.append((state, rec))

        # 主人的 /model <任务> <智能体>。
        base = self.e.task(status='failed', model='sonnet', effort='high', verify='true', role='开发')
        ref = self.t.ref(self.t.load(base['id']))
        rows = [('可用', 'devin', True), ('不可用', 'claude', False), ('没指定', '', False)]
        for state, agent, want_ok in rows:
            with self.subTest('/model 任务', state=state):
                before = self.t.load(base['id']).get('agent') or 'claude'
                out = self.cmd(f'/model {ref}' + (f' {agent}' if agent else ''))
                after = self.t.load(base['id']).get('agent') or 'claude'
                if state == '可用':
                    self.assertEqual(after, 'devin', out)
                elif state == '不可用':
                    self.assertIn('点名要', out); self.assertIn('现在可用于这个项目', out); self.assertEqual(after, before)
                else:
                    self.assertEqual(after, before)

        # 成员档案里写的 agent。
        ctx = {'by': '测试', 'project': ''}
        for state, agent, _want in rows:
            with self.subTest('成员档案', state=state):
                req = {'name': '档' + state, 'repo': str(self.e.repo), 'intro': '测试成员', 'objective': '把活做好'}
                if agent: req['agent'] = agent
                ok, msg = self.t.members.add(self.t._me(), req, ctx)
                if state == '不可用':
                    self.assertFalse(ok, msg); self.assertIn('点名要', msg)
                else:
                    self.assertTrue(ok, msg)
                    m = self.t.members.get(self.t._me(), '档' + state)
                    self.assertEqual(bool(m.get('agent_req')), state == '可用')

        # 定时任务和触发器走成员 fire：可用就开，点名不可用（含存量档案）拒开，没指定走缺省链。
        for state in ('可用', '不可用', '没指定'):
            with self.subTest('定时任务和触发器', state=state):
                name = '档' + ('可用' if state == '可用' else '没指定')
                m = dict(self.t.members.get(self.t._me(), name))
                if state == '不可用':
                    m.update(name='触不可用', agent='claude', agent_req='claude')
                m['name'] = '触' + state
                r = self.t.members.fire(self.t._me(), m, state + '触发', '做')
                if state == '不可用':
                    self.assertFalse(bool(r), getattr(r, 'why', ''))
                    self.assertIn('点名要', getattr(r, 'why', ''))
                else:
                    self.assertTrue(bool(r), getattr(r, 'why', r))
                    if state == '可用': self.assertEqual(r.get('agent'), 'devin')
                    else:
                        self.assertIn(r.get('agent'), ('agy', 'devin'))
                        self.assertFalse(r.get('agent_req'))

        # PR/验收配置里的 agent：写配置这一层就拒不可用的点名；默认是不点名。
        for state, agent, _want in rows:
            with self.subTest('评审验收配置', state=state):
                ok, msg = self.t.members.set_switches(self.t._me(), 'proj', {'accept_agent': agent or '默认'}, '测试')
                if state == '不可用':
                    self.assertFalse(ok, msg); self.assertIn('点名要', msg)
                else:
                    self.assertTrue(ok, msg)
                    if state == '可用': self.assertEqual(self.t.members.pref_agent(self.t._me(), 'proj', 'accept_agent'), 'devin')
                    else: self.assertNotIn('accept_agent', self.t.members.pload(self.t._me()).get('proj') or {})


class GuardedAgentUpdateStructureTest(unittest.TestCase):
    """枚举任务 agent 的 update 赋值点：跨智能体的三处必须先过 may_switch_agent（换不换家的唯一入口，含权限范围那一条）。"""

    def test_all_task_agent_assignment_paths_are_guarded_or_initial_only(self):
        root = Path(__file__).resolve().parents[1] / 'app'
        hits = []
        for path in (p for p in repo_files('app') if p.parent == root and p.suffix == '.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            parents = {}
            for node in ast.walk(tree):
                for ch in ast.iter_child_nodes(node): parents[ch] = node
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call): continue
                task_update = False
                if isinstance(node.func, ast.Attribute) and node.func.attr in ('update', '_update_now') and isinstance(node.func.value, ast.Name) and node.func.value.id in ('tk', 'tasks'): task_update = True
                if isinstance(node.func, ast.Name) and node.func.id in ('update', '_update_now') and path.name == 'tasks.py': task_update = True
                if not task_update: continue
                has_agent = any(k.arg == 'agent' for k in node.keywords if k.arg)
                def star_fields(v):
                    return isinstance(v, ast.Name) and v.id == 'fields' or isinstance(v, ast.Subscript) and isinstance(v.value, ast.Name) and v.value.id == 'ch'
                dyn_initial = any(k.arg is None and star_fields(k.value) for k in node.keywords)
                if not (has_agent or dyn_initial): continue
                cur, fn = node, ''
                while cur in parents:
                    cur = parents[cur]
                    if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)): fn = cur.name; break
                if fn in ('hand_over', 'to_agent', 'retier', '_run', 'create', 'fire'): hits.append((path.name, fn, node.lineno))
        self.assertEqual({(f, fn) for f, fn, _ in hits},
                         {('tasks_tree_ops.py', 'hand_over'), ('tasks_quota.py', 'to_agent'), ('tasks_run.py', '_run'), ('tasks_lifecycle.py', 'create')},
                         '任务 agent 赋值点变了：先判断它是跨智能体还是初始解析，并更新这条结构测试；命中：' + repr(hits))
        for rel, fn in (('tasks_tree_ops.py', 'hand_over'), ('tasks_quota.py', 'to_agent')):
            src = (root / rel).read_text(encoding='utf-8')
            a = src.index('def ' + fn + '(')
            b = src.find('\ndef ', a + 1)
            body = src[a:b if b >= 0 else len(src)]
            guard = body.index('may_switch_agent')
            upd = body.index('agent=nxt' if rel == 'tasks_tree_ops.py' else 'agent=name')
            self.assertLess(guard, upd, f'{rel}:{fn} 里改任务 agent 前没有先过 may_switch_agent')
        rr = (root / 'tasks_run.py').read_text(encoding='utf-8')
        a = rr.index('def retier('); b = rr.find('\ndef ', a + 1); body = rr[a:b]
        self.assertIn('kv.update(agent=', body, 'retier 改 agent 的写法变了，结构测试要跟着重新枚举')
        self.assertLess(body.index('may_switch_agent'), body.index('kv.update(agent='), 'retier 写 agent 前没有先过 may_switch_agent')
        run_src = rr
        a = run_src.index('def _run(tid):')
        self.assertIn('if not t.get("agent"):', run_src[a:a + 900], '_run 里的缺省解析只能是空 agent 存量任务的初始解析')


class HandoverRaceTest(acc.NoClaudeTask):
    """probe_race 思路收进仓库：两轮并发交接抢 20 轮，第二次只幂等返回。"""

    def test_concurrent_handover_is_atomic_and_idempotent(self):
        self.environment('agy', 'devin')
        start = time.monotonic()
        for round_ in range(20):
            with self.subTest(round=round_):
                t = self.e.task(agent='agy', agent_first='agy', model=AGY_MODEL, verify='true', role='开发',
                                tried_agents=['agy'], status='running', turn=1)
                out, err = [], []

                def go(i):
                    try: out.append((i, self.t.hand_over(t['id'], '并发交接', '', '', False)[:20]))
                    except Exception as e: err.append((i, type(e).__name__, str(e)[-160:]))

                a, b = threading.Thread(target=go, args=(1,)), threading.Thread(target=go, args=(2,))
                a.start(); b.start(); a.join(10); b.join(10)
                self.assertFalse(a.is_alive() or b.is_alive(), '交接卡在锁里')
                self.assertEqual(err, [])
                self.assertEqual(len(out), 2)
                x = self.t.load(t['id'])
                self.assertEqual(x.get('agent'), 'devin')
                self.assertEqual(x.get('tried_agents'), ['agy', 'devin'])
                self.assertEqual(x.get('status'), 'running')
        self.assertLess(time.monotonic() - start, 20, '20 轮并发交接超过墙钟 20 秒')


def _hide_acc_inherited(cls):
    """只要夹具，不把 NoClaudeTask 自带的验收用例在这个文件里再跑一遍。"""
    for n in dir(acc.NoClaudeTask):
        if n.startswith('test_') and n not in cls.__dict__: setattr(cls, n, None)
    return cls


ExplicitAgentMatrixTest = _hide_acc_inherited(ExplicitAgentMatrixTest)
HandoverRaceTest = _hide_acc_inherited(HandoverRaceTest)


if __name__ == '__main__':
    unittest.main()
