"""权限批下来后，正在跑的任务马上用得上（议题 #129）的验收测试：成员的动作范围批准、收回对在跑任务的下一次调用当场生效；
只影响这个成员；其它几类权限的回执和 docs/members.md 的生效时机表；被拒时的“已在等主人批准”提示。

Input:  test_ops_cmds.Harness 的临时实例；主人的写命令走真的一轮私聊（假主控在这一轮里跑 python3 tasks.py 子进程），
        /allow、/always、/deny 从 dispatch 进，卡片按钮从 card_handle 进；在跑的任务两种：
        （1）任务记录是 running、测试进程登记成它的 runner，命令走真的 tasks.py 子进程（箱外：身份套接字认人）；
        （2）tasks.run 真跑到假 Claude（成员任务在 bwrap 箱里，命令走发件箱），假 Claude 在一轮里按测试给的信号文件一步一步调 tasks.py
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按接口约定写、只走公开入口，内容全是虚构的；不联网，不跑真的智能体
"""
import json, os, re, sys, threading, time, types, unittest
from contextlib import contextmanager
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STEP_WAIT = 25    # 假智能体等下一步信号最多这么久（秒），等不到就收尾
CALL_WAIT = 45    # 测试等假智能体这一步的结果最多这么久

# 假 Claude：开工记一笔（提示、工作目录），然后按信号文件一步一步办：FAKE_STATE/acc-go-<任务号>-<第几步>.json 里是 tasks.py 的参数表，
# （第一项是 "!" 时后面是一条普通命令），办完把退出码和输出写进 acc-res-<任务号>-<第几步>.json；信号是 "end" 或等不到就交回 done 结束这一轮。整个过程是同一轮、同一个进程。
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, time
prompt = sys.stdin.read()
state, inst = os.environ['FAKE_STATE'], os.environ['FAKE_INST']
os.makedirs(state, exist_ok=True)
tid = os.environ.get('FCB_TASK_ID', 'x')
def put(name, obj):
    with open(os.path.join(state, name + '.tmp'), 'w', encoding='utf-8') as f: json.dump(obj, f, ensure_ascii=False)
    os.rename(os.path.join(state, name + '.tmp'), os.path.join(state, name))
put('acc-start-%s.json' % tid, {'prompt': prompt, 'cwd': os.getcwd(), 'pid': os.getpid()})
i = 0
while True:
    go = os.path.join(state, 'acc-go-%s-%d.json' % (tid, i)); t0 = time.time()
    while not os.path.exists(go) and time.time() - t0 < ''' + str(STEP_WAIT) + r''': time.sleep(0.05)
    if not os.path.exists(go): put('acc-timeout-%s.json' % tid, {'step': i}); break
    with open(go, encoding='utf-8') as f: argv = json.load(f)
    if argv == 'end': break
    cmd = argv[1:] if argv[0] == '!' else [sys.executable, os.path.join(inst, 'tasks.py'), *argv]   # '!' 开头：照原样跑一条普通命令（比如 cat）
    r = subprocess.run(cmd, capture_output=True, text=True)
    put('acc-res-%s-%d.json' % (tid, i), {'rc': r.returncode, 'out': r.stdout + r.stderr, 'pid': os.getpid()})
    i += 1
subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'handback', '--verdict', 'done'], input='做完了', capture_output=True, text=True)
p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
p({'type': 'system', 'subtype': 'init'})
p({'type': 'result', 'result': '做完了', 'is_error': False, 'total_cost_usd': 0.1, 'session_id': 'sess-acc'})
'''

# 约定第 5 条的提示：“已在等主人批准，批下来后直接重试”。主人的称呼实例里可以换，所以只认“等…批”和“重试”两处。
WAITING = re.compile(r'等.{0,8}批')
# 约定第 4 条的那句：“从这个成员的下一个任务起生效”。
NEXT_TASK = re.compile(r'下一?个任务.{0,3}生效')
# docs/members.md 那张表里两种写法。
DOC_NEXT = re.compile(r'下一?个任务|下个任务|新任务|新开的任务|下一?次开工')
DOC_LIVE = re.compile(r'立即|马上|立刻|当场|即时|实时|下一次调用')
# 否定的半句不算数：“做不到立即生效”“不用开新任务”“不能马上改挂载”。
DOC_NEG = re.compile(r'(做不到|不能|无法|不用|不必|不需要|没法|不会|不)[^，。；、|（）()\s]{0,10}')
CLASSES = {'动作': r'动作', '读目录': r'读|目录|路径', 'MCP': r'MCP', '设备': r'设备', '工具': r'工具'}


def doc_table():
    """docs/members.md 里那张“每一类权限什么时候生效”的表：五类都出现在同一张表里。返回 {类别: 这一行的文字}，找不到返回 {}。"""
    tables, cur = [], []
    for line in (ROOT / 'docs' / 'members.md').read_text(encoding='utf-8').splitlines() + ['']:
        if line.lstrip().startswith('|'): cur.append(line.strip())
        elif cur: tables.append(cur); cur = []
    for rows in tables:
        body = [r for r in rows[1:] if not re.fullmatch(r'[|\s:-]+', r)]
        out = {}
        for name, pat in CLASSES.items():
            first = [r for r in body if re.search(pat, r.strip('|').split('|')[0])]
            hit = first or [r for r in body if re.search(pat, r)]
            if hit: out[name] = hit[0]
        if len(out) == len(CLASSES) and all(doc_kind(r) for r in out.values()): return out
    return {}


def doc_kind(row):
    """这一行写的是哪种：'live'（对在跑的任务立即生效）、'next'（下一个任务起）、None（看不出或两种都写了）。"""
    cells = [DOC_NEG.sub('', c) for c in row.strip('|').split('|')[1:]] or [DOC_NEG.sub('', row)]
    for c in cells:   # 按单元格看：第一个说得清的单元格算数
        n, l = bool(DOC_NEXT.search(c)), bool(DOC_LIVE.search(c))
        if n != l: return 'next' if n else 'live'
    return None


class Live(OC.Harness):
    """底座：登记两个动作，建成员、批权限、造在跑的任务、从任务里调动作。本身没有测试。"""
    def setUp(self):
        super().setUp()
        self.e.open_gate(workflow='')
        (self.e.bin / 'claude').write_text(FAKE_CLAUDE); (self.e.bin / 'claude').chmod(0o755)
        d = self.e.inst / 'actions'; d.mkdir(exist_ok=True)
        # note：不危险；post：对外（危险）。过了范围这一道以后，主人派的任务里 note 直接办，post 要成员已获批才直接办。
        for name, danger in (('note', ''), ('post', '对外')):
            (d / f'{name}.json').write_text(json.dumps({'script': f'echo "{name.upper()} $ACT_TEXT" >> posted.txt', 'params': {'text': r'[\s\S]{1,50}'}, 'danger': danger, 'why': '验收用'}), encoding='utf-8')
        self.P = self.t._mod('perms'); self.me = self.t._me()
        self.shared = self.e.work / 'acc-shared'; self.shared.mkdir()
        self._runs = []

    # ---- 主人这边 ----
    def turn(self, *argvs):
        """主人私聊的一轮：假主控在这一轮里依次跑 python3 tasks.py …（真子进程）。返回每条的回执 dict。"""
        n0 = len(self.outs)
        self.turns([('好', [(list(a), '') for a in argvs])])
        self.say('办一下')
        got = self.outs[n0:]
        if len(got) != len(argvs): self.fail(f'这一轮应当跑 {len(argvs)} 条命令，实际跑了 {len(got)} 条')
        recs = []
        for r, a in zip(got, argvs):
            lines = [l for l in r.stdout.splitlines() if l.strip()]
            if not lines: self.fail(f'tasks.py {" ".join(a)} 没有回执：{r.stderr!r}')
            recs.append(json.loads(lines[-1]))
        return recs

    def owner(self, text, sender=A.OWNER):
        """主人私聊发一条斜杠命令（服务当场回）。返回这之后主人看得到的全部文字。"""
        n = len(self.e.sent)
        self.b.dispatch(self.e.ev(text, sender=sender)); self.e.drain()
        return self.seen(n)

    def seen(self, n0=0): return '\n'.join(f'{b or ""} {c or ""}' for a, b, c in self.e.sent[n0:])

    def pid_of(self, rec):
        m = re.search(r'权限请求\s*(p\d+)', rec.get('msg') or '')
        self.assertTrue(m, f'夹具：这条命令应当提出一条权限请求：{rec}')
        return m.group(1)

    def member(self, name, actions='', extra=(), intro=None, objective=None):
        """主人让主控建一个成员。写了 actions 就带着“要这些动作”的权限请求，返回请求编号（pN）；没写返回 None。"""
        args = ['member', '--do', 'add', '--name', name, '--repo', str(self.e.repo), '--intro', intro or f'人设-{name}-甲', '--objective', objective or f'目标-{name}-甲', '--tools', 'Read Bash', *extra]
        if actions: args += ['--actions', actions, '--why', '验收要用']
        rec = self.turn(args)[0]
        self.assertTrue(rec.get('ok'), f'夹具：建成员没成：{rec}')
        return self.pid_of(rec) if actions else None

    def approved_member(self, name, actions):
        """建成员并由主人 /allow 批掉它要的动作。"""
        pid = self.member(name, actions)
        self.assertIn('批了', self.owner(f'/allow {pid}'), '夹具：/allow 应当批掉成员的权限请求')
        return pid

    def want(self, name, *args):
        """主人让主控给已有的成员改权限（member set）。返回 (回执, 请求编号或 None)。"""
        rec = self.turn(['member', '--do', 'set', '--name', name, *args, '--why', '验收要用'])[0]
        self.assertTrue(rec.get('ok'), f'夹具：改成员没成：{rec}')
        m = re.search(r'权限请求\s*(p\d+)', rec.get('msg') or '')
        return rec, (m.group(1) if m else None)

    def pending(self): return [x['id'] for x in self.P.load(self.me)['reqs'] if x['status'] == 'pending']
    def all_reqs(self): return [x['id'] for x in self.P.load(self.me)['reqs']]

    # ---- 动作留下的痕迹 ----
    def posted(self):
        p = self.e.inst / 'posted.txt'
        return p.read_text(encoding='utf-8').splitlines() if p.exists() else []

    # ---- 在跑的任务（箱外：测试进程登记成它的 runner）----
    def running(self, name, thing=None):
        """这个成员一个正在跑的任务（主人派的）。"""
        self._k = getattr(self, '_k', 0) + 1
        return self.e.task(member=name, thing=thing or f'活-{name}-{self._k}', status='running')

    def act(self, task, action, text):
        """从这个任务的进程里调一次动作：python3 tasks.py act <动作> --text <文字>。返回 (退出码, 输出)。"""
        self.b.grant(os.getpid(), {'task': task['id']})
        try: r = self.run_cmd(['act', action, '--text', text])
        finally: self.b.ungrant(os.getpid())
        return r.returncode, r.stdout + r.stderr

    def assert_refused(self, got, line, why=''):
        rc, out = got
        self.assertNotEqual(rc, 0, f'{why}这次调用应当被拒：{out}')
        self.assertNotIn(line, self.posted(), f'{why}被拒的调用不该真的办了')
        return out

    def assert_done(self, got, line, why=''):
        rc, out = got
        self.assertIn(line, self.posted(), f'{why}这次调用应当直接办成（退出码 {rc}）：{out}')
        self.assertEqual(rc, 0, out)
        return out

    def frozen(self, task):
        """任务创建时冻结的档案内容（人设、目标等）和任务书。"""
        t = self.t.load(task['id'])
        return {k: t.get(k) for k in ('profile', 'brief', 'title', 'thing', 'member', 'model', 'effort')}

    # ---- 在跑的任务（真跑到假 Claude，同一轮里分步调命令）----
    @contextmanager
    def real(self, name):
        """起这个成员的一个任务并真跑到假 Claude；with 里用 step(…) 让它在这一轮里调命令。退出时放它收尾并等线程完。"""
        self._k = getattr(self, '_k', 0) + 1
        x = self.e.task(member=name, thing=f'真跑-{name}-{self._k}', verify='true')
        fs = self.e.fake_state; fs.mkdir(exist_ok=True)
        stop, n, tid = threading.Event(), [0], x['id']
        def drain():   # 服务的 outbox_tick：箱里的 tasks.py 命令写进发件箱，箱外办。只办请求，不是定时刷新
            while not stop.wait(0.05):
                try:
                    if self.t.load(tid).get('scope'): self.t.outbox_drain(tid)
                except Exception: pass
        def put(i, obj):
            (fs / f'acc-go-{tid}-{i}.json.tmp').write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
            os.rename(fs / f'acc-go-{tid}-{i}.json.tmp', fs / f'acc-go-{tid}-{i}.json')
        def step(*argv):
            i = n[0]; n[0] += 1; put(i, list(argv))
            res, t0 = fs / f'acc-res-{tid}-{i}.json', time.time()
            while not res.exists() and time.time() - t0 < CALL_WAIT: time.sleep(0.05)
            self.assertTrue(res.exists(), f'假智能体没在 {CALL_WAIT} 秒里办完这一步：{argv}；任务事件：{self.t.events(tid)}')
            r = json.loads(res.read_text(encoding='utf-8'))
            return r['rc'], r['out']
        th = threading.Thread(target=drain, daemon=True); rt = threading.Thread(target=lambda: self.t.run(tid), daemon=True)
        th.start(); rt.start()
        try:
            start, t0 = fs / f'acc-start-{tid}.json', time.time()
            while not start.exists() and time.time() - t0 < CALL_WAIT and rt.is_alive(): time.sleep(0.05)
            self.assertTrue(start.exists(), f'夹具：假智能体没跑起来：{self.t.events(tid)}')
            run = types.SimpleNamespace(task=x, id=tid, step=step, start=json.loads(start.read_text(encoding='utf-8')),
                                        act=lambda action, text: step('act', action, '--text', text))
            yield run
            self.assertFalse((fs / f'acc-timeout-{tid}.json').exists(), '假智能体中途等信号超时了，这一轮的结论不可信')
            self.assertTrue(rt.is_alive(), '整段都应当是同一轮：假智能体不该中途结束')
        finally:
            try: put(n[0], 'end')
            except OSError: pass
            rt.join(STEP_WAIT + 60); stop.set(); th.join(10)

    def boxed(self, run):
        """这个真跑的任务是不是经发件箱办的命令（箱内路径）。"""
        return os.path.exists(os.path.join(self.t.tdir(run.id), 'outbox.jsonl'))


# ============ 约定 1：批准之后，在跑的任务下一次调用就按新范围判 ============
class Approve(Live):
    def test_before_approval_running_task_is_refused(self):
        """批准之前调用仍被拒：请求还在等批，动作没办。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.assert_refused(self.act(t, 'note', 'a1'), 'NOTE a1')
        self.assertIn(pid, self.pending()); self.assertEqual(self.posted(), [])

    def test_allow_reaches_the_running_task_at_next_call(self):
        """/allow：同一个在跑的任务，批之前被拒，批之后下一次调用直接办成；不重开任务、不重启服务、中间不泵任何定时拍。"""
        pid = self.member('Max', 'note')
        t = self.running('Max'); before = self.frozen(t)
        self.assert_refused(self.act(t, 'note', 'a1'), 'NOTE a1', '批准之前：')
        self.assertIn('批了', self.owner(f'/allow {pid}'))
        self.assert_done(self.act(t, 'note', 'a2'), 'NOTE a2', '批准之后同一个任务：')
        self.assertEqual(self.t.load(t['id'])['status'], 'running', '还是那个在跑的任务')
        self.assertEqual(self.frozen(t), before, '任务创建时冻结的档案内容不变')

    def test_always_reaches_the_running_task_at_next_call(self):
        """/always：成员的权限请求用 /always 批也算批（服务按“允许”办），在跑的任务下一次调用就用得上。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.assert_refused(self.act(t, 'note', 'b1'), 'NOTE b1', '批准之前：')
        self.owner(f'/always {pid}')
        self.assertEqual(self.P.get(self.me, pid)['status'], 'allowed', '夹具：/always 应当把这条请求批掉')
        self.assert_done(self.act(t, 'note', 'b2'), 'NOTE b2', '批准之后同一个任务：')

    def test_card_click_reaches_the_running_task_at_next_call(self):
        """卡片：主人按卡片上的“允许”，在跑的任务下一次调用就用得上。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.assert_refused(self.act(t, 'note', 'c1'), 'NOTE c1', '批准之前：')
        calls = []
        def lark(args, stdin=None, timeout=60):
            calls.append(args)
            return types.SimpleNamespace(stdout=json.dumps({'data': {'message_id': 'om_card_acc', 'chat_mode': 'p2p'}}), stderr='', returncode=0)
        self.b.lark = lark
        self.b.CARD_READY['at'] = time.time(); self.addCleanup(self.b.CARD_READY.update, at=0)
        self.b.perm_tick()   # 发卡片；在批准之前
        cards = [json.loads(a[a.index('--content') + 1]) for a in calls if '--msg-type' in a and '--content' in a]
        vals = []
        def walk(v):
            if isinstance(v, dict):
                if v.get('perm') == pid and 'c' in v: vals.append(v)
                for x in v.values(): walk(x)
            elif isinstance(v, list):
                for x in v: walk(x)
            elif isinstance(v, str) and v.startswith('{'):
                try: walk(json.loads(v))
                except ValueError: pass
        walk(cards)
        once = [v for v in vals if v['c'] == 'once']
        self.assertTrue(once, f'夹具：卡片上应当有这条请求的“允许”按钮：{cards}')
        self.b.card_handle({'operator_id': A.OWNER, 'chat_id': 'oc_p', 'message_id': 'om_card_acc', 'event_id': 'ev_acc_1', 'action_value': json.dumps(once[0])})
        self.assertEqual(self.P.get(self.me, pid)['status'], 'allowed', '夹具：按卡片应当把这条请求批掉')
        self.assert_done(self.act(t, 'note', 'c2'), 'NOTE c2', '批准之后同一个任务：')

    def test_every_running_task_of_the_member_gets_it(self):
        """这个成员所有正在跑的任务都用得上，不只是一个。"""
        pid = self.member('Max', 'note')
        t1, t2 = self.running('Max'), self.running('Max')
        for t, x in ((t1, 'd1'), (t2, 'd2')): self.assert_refused(self.act(t, 'note', x), f'NOTE {x}', '批准之前：')
        self.owner(f'/allow {pid}')
        self.assert_done(self.act(t1, 'note', 'd3'), 'NOTE d3', '第一个在跑的任务：')
        self.assert_done(self.act(t2, 'note', 'd4'), 'NOTE d4', '第二个在跑的任务：')

    def test_dangerous_action_runs_directly_after_approval(self):
        """危险动作（对外）也一样：成员获批后，在跑的任务下一次调用直接办，不再另提一条权限请求。"""
        pid = self.member('Max', 'post')
        t = self.running('Max')
        self.assert_refused(self.act(t, 'post', 'e1'), 'POST e1', '批准之前：')
        self.owner(f'/allow {pid}')
        n = len(self.all_reqs())
        self.assert_done(self.act(t, 'post', 'e2'), 'POST e2', '批准之后同一个任务：')
        self.assertEqual(len(self.all_reqs()), n, '成员已获批的动作不用再问主人')

    def test_added_action_on_top_of_existing_scope(self):
        """已经有 note 的成员再加 post：在跑的任务原来的 note 一直能用，post 批之前被拒、批之后下一次就能用。"""
        self.approved_member('Max', 'note')
        t = self.running('Max')
        self.assert_done(self.act(t, 'note', 'f1'), 'NOTE f1', '夹具：开工时已获批的动作本来就能用。')
        rec, pid = self.want('Max', '--actions', 'note post')
        self.assertTrue(pid, f'夹具：加动作应当提一条权限请求：{rec}')
        self.assert_refused(self.act(t, 'post', 'f2'), 'POST f2', '批准之前：')
        self.assert_done(self.act(t, 'note', 'f3'), 'NOTE f3', '等批的时候，旧范围照常：')
        self.owner(f'/allow {pid}')
        self.assert_done(self.act(t, 'post', 'f4'), 'POST f4', '批准之后同一个任务：')

    def test_only_the_approved_action_opens(self):
        """批的是 note：在跑的任务调 post 仍被拒（按新范围判，不是放开全部）。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.owner(f'/allow {pid}')
        self.assert_refused(self.act(t, 'post', 'g1'), 'POST g1', '没批的动作：')

    def test_denied_request_changes_nothing(self):
        """主人拒绝：在跑的任务照旧被拒，新开的任务也被拒。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.owner(f'/deny {pid}')
        self.assertEqual(self.P.get(self.me, pid)['status'], 'denied', '夹具：/deny 应当拒掉这条请求')
        self.assert_refused(self.act(t, 'note', 'h1'), 'NOTE h1', '拒绝之后在跑的任务：')
        self.assert_refused(self.act(self.running('Max'), 'note', 'h2'), 'NOTE h2', '拒绝之后新开的任务：')

    def test_non_owner_cannot_approve(self):
        """不是主人发的 /allow 不算批准：在跑的任务照旧被拒。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.b.dispatch(self.e.ev(f'/allow {pid}', sender=A.MATE, chat='oc_m')); self.e.drain()
        self.assertIn(pid, self.pending())
        self.assert_refused(self.act(t, 'note', 'i1'), 'NOTE i1', '同事发的 /allow 之后：')

    def test_task_started_after_approval_can_act(self):
        """对照（现有行为）：批完以后新开的任务本来就办得成，说明这套夹具里范围是唯一一道闸。"""
        self.approved_member('Max', 'note post')
        t = self.running('Max')
        n = len(self.all_reqs())
        self.assert_done(self.act(t, 'note', 'j1'), 'NOTE j1'); self.assert_done(self.act(t, 'post', 'j2'), 'POST j2')
        self.assertEqual(len(self.all_reqs()), n)


# ============ 约定 2：收回之后，在跑的任务下一次调用被拒 ============
class Revoke(Live):
    def shrink(self, name='Max', keep='note'):
        rec, pid = self.want(name, '--actions', keep)
        self.assertIsNone(pid, f'夹具：把范围改小不用主人批：{rec}')
        return rec

    def test_revoked_action_is_refused_at_next_call(self):
        """主人把成员的动作从 note+post 改成只剩 note：在跑的任务下一次调 post 被拒，note 照常。"""
        self.approved_member('Max', 'note post')
        t = self.running('Max')
        self.assert_done(self.act(t, 'post', 'a1'), 'POST a1', '夹具：收回之前本来能用。')
        self.shrink()
        self.assert_refused(self.act(t, 'post', 'a2'), 'POST a2', '收回之后同一个任务：')
        self.assert_done(self.act(t, 'note', 'a3'), 'NOTE a3', '没收回的动作：')
        self.assertEqual(self.t.load(t['id'])['status'], 'running')

    def test_every_running_task_of_the_member_loses_it(self):
        self.approved_member('Max', 'note post')
        t1, t2 = self.running('Max'), self.running('Max')
        self.shrink()
        self.assert_refused(self.act(t1, 'post', 'b1'), 'POST b1', '第一个在跑的任务：')
        self.assert_refused(self.act(t2, 'post', 'b2'), 'POST b2', '第二个在跑的任务：')

    def test_approved_live_then_revoked_live(self):
        """同一个在跑的任务：先没有，批了有，收回又没有。"""
        self.approved_member('Max', 'note')
        t = self.running('Max')
        rec, pid = self.want('Max', '--actions', 'note post')
        self.owner(f'/allow {pid}')
        self.assert_done(self.act(t, 'post', 'c1'), 'POST c1', '批准之后：')
        self.shrink()
        self.assert_refused(self.act(t, 'post', 'c2'), 'POST c2', '收回之后：')

    def test_task_started_after_revoke_is_refused(self):
        """对照（现有行为）：收回以后新开的任务调被收回的动作被拒，说明“改小”这条命令确实收回了。"""
        self.approved_member('Max', 'note post')
        self.shrink()
        t = self.running('Max')
        self.assert_refused(self.act(t, 'post', 'd1'), 'POST d1', '收回之后新开的任务：')
        self.assert_done(self.act(t, 'note', 'd2'), 'NOTE d2')


# ============ 约定 3：只影响这个成员；冻结的档案内容不变 ============
class OnlyThisMember(Live):
    def test_other_members_running_task_gets_nothing(self):
        """批的是 Max：Kid 在跑的任务调同一个动作照旧被拒（Kid 自己的请求还在等批）。"""
        pm = self.member('Max', 'note'); pk = self.member('Kid', 'note')
        tm, tk_ = self.running('Max'), self.running('Kid')
        self.owner(f'/allow {pm}')
        self.assert_refused(self.act(tk_, 'note', 'a1'), 'NOTE a1', '别的成员在跑的任务：')
        self.assertIn(pk, self.pending(), 'Kid 的请求没被顺带批掉')
        self.assert_refused(self.act(self.running('Kid'), 'note', 'a2'), 'NOTE a2', '别的成员新开的任务：')

    def test_member_without_any_request_gets_nothing(self):
        """没申请过动作的成员（Kid）在跑的任务，不因为别人获批而能用。"""
        pm = self.member('Max', 'note'); self.member('Kid')
        tk_ = self.running('Kid')
        self.owner(f'/allow {pm}')
        self.assert_refused(self.act(tk_, 'note', 'b1'), 'NOTE b1', '别的成员在跑的任务：')

    def test_revoke_does_not_touch_other_members_running_task(self):
        """收回的是 Max 的 post：Kid 在跑的任务照常能用 post。"""
        self.approved_member('Max', 'note post'); self.approved_member('Kid', 'note post')
        tm, tk_ = self.running('Max'), self.running('Kid')
        rec, pid = self.want('Max', '--actions', 'note')
        self.assertIsNone(pid, rec)
        self.assert_done(self.act(tk_, 'post', 'c1'), 'POST c1', '别的成员在跑的任务：')
        self.assert_done(self.act(self.running('Kid'), 'post', 'c2'), 'POST c2', '别的成员新开的任务：')

    def test_plain_task_without_member_is_untouched(self):
        """不属于成员的普通任务：别的成员权限批准、收回前后，它调不危险的动作一直照原来的规矩直接办。"""
        plain = self.e.task(status='running', thing='杂事')
        self.assert_done(self.act(plain, 'note', 'd1'), 'NOTE d1', '夹具：主人派的普通任务，不危险的动作本来直接办。')
        self.approved_member('Max', 'note post'); self.running('Max')
        self.assert_done(self.act(plain, 'note', 'd2'), 'NOTE d2', '别人获批之后：')
        self.want('Max', '--actions', 'post')
        self.assert_done(self.act(plain, 'note', 'd3'), 'NOTE d3', '别人被收回之后：')

    def test_frozen_profile_stays_when_scope_changes(self):
        """权限批准、收回，加上主人改了成员的人设和目标：在跑的任务上创建时冻结的档案内容（人设、目标）和任务书原样不变。"""
        pid = self.member('Max', 'note', intro='人设-冻结前', objective='目标-冻结前')
        t = self.running('Max'); before = self.frozen(t)
        self.assertIn('人设-冻结前', before['profile'] or '', '夹具：任务创建时把成员的人设冻进了任务')
        self.assertIn('目标-冻结前', before['profile'] or '')
        self.owner(f'/allow {pid}')
        self.assertEqual(self.frozen(t), before, '批准之后')
        rec = self.turn(['member', '--do', 'set', '--name', 'Max', '--intro', '人设-改过了', '--objective', '目标-改过了'])[0]
        self.assertTrue(rec.get('ok'), rec)
        self.act(t, 'note', 'e1')
        self.assertEqual(self.frozen(t), before, '改了成员档案、又调过一次动作之后')
        self.want('Max', '--tools', 'Read')
        self.act(t, 'note', 'e2')
        self.assertEqual(self.frozen(t), before, '改小范围之后')
        self.assertIn('人设-改过了', self.t.load(self.running('Max')['id'])['profile'] or '', '对照：新开的任务用新的人设')


# ============ 约定 4：其它几类权限的回执，和 docs/members.md 的表 ============
class OtherKinds(Live):
    def table(self):
        tb = doc_table()
        self.assertTrue(tb, 'docs/members.md 里没找到“每一类权限对在跑的任务什么时候生效”的表（动作、读目录、MCP、设备、工具都要在同一张表里，每行写明立即生效还是下一个任务起生效）')
        return tb

    def kind(self, name):
        row = self.table()[name]; k = doc_kind(row)
        self.assertTrue(k, f'表里“{name}”这一行看不出是立即生效还是下一个任务起生效：{row}')
        return k

    def test_doc_table_lists_every_kind(self):
        """docs/members.md 有一张表，五类权限各写明属于哪种；动作这一类是立即生效。"""
        tb = self.table()
        for name in CLASSES: self.assertTrue(doc_kind(tb[name]), f'“{name}”这一行看不出是哪种：{tb[name]}')
        self.assertEqual(doc_kind(tb['动作']), 'live', f'动作对在跑的任务立即生效（约定 1）：{tb["动作"]}')

    # ---- 每一类权限在任务里“用不用得上”的探针：都是智能体那一侧看得到的（工具调用前的钩子放不放行、箱里读不读得到）----
    def hook_ok(self, hook, tool, ti, task):
        env = {k: v for k, v in self.t.run_env(self.t.load(task['id'])).items() if k.startswith('FCB') and k != 'FCB_CONFIG'}
        return self.e.hook(hook, tool, ti, **env).returncode == 0

    def probe(self, name, task):
        if name == '工具': return self.hook_ok('scope_guard.py', 'Grep', {'pattern': 'x'}, task)
        if name == 'MCP': return self.hook_ok('mcp_guard.py', 'mcp__acc-mcp__run', {}, task)
        return None   # 设备：主人派的成员任务里，设备钩子现在不按成员的范围拦，造不出“用不上→用得上”的探针，只核对回执

    SET = {'MCP': ['--mcp', 'acc-mcp'], '设备': ['--devices', 'testbox'], '工具': ['--tools', 'Read Bash Grep']}

    def change(self, name, args):
        """主人这边把这一类权限给 Max（要批的由主人 /allow 批掉）。返回主人看得到的回执文字。"""
        n0 = len(self.e.sent)
        rec, pid = self.want(name, *args)
        if pid:
            said = self.owner(f'/allow {pid}'); self.assertIn('批了', said, '夹具：这条请求应当被批掉')
            return said
        return (rec.get('msg') or '') + '\n' + self.seen(n0)

    def named(self, said, task): return bool(re.search(re.escape(self.t.ref(task)) + r'(?!\d)', said))

    def judge(self, name, said, mine, others, live):
        """按表核对回执：表里写“下一个任务起”的，回执必须明说并点名这个成员在跑的任务、不点别人的和早做完的；
        表里写立即生效的，回执不加这句，并且批之前就在跑的任务当场用得上（live() 为真）。"""
        kind = self.kind(name)
        if kind == 'next':
            self.assertRegex(said, NEXT_TASK, f'{name}：做不到立即生效的，回执必须明说“从这个成员的下一个任务起生效”')
            for t in mine: self.assertTrue(self.named(said, t), f'{name}：回执要点名在跑的任务 {self.t.ref(t)}：{said}')
            for t in others: self.assertFalse(self.named(said, t), f'{name}：不是这个成员在跑的任务，不该被点名（{self.t.ref(t)}）：{said}')
        else:
            self.assertNotRegex(said, NEXT_TASK, f'{name}：表里写的是立即生效，回执不加“下一个任务起生效”这句')
            if live: self.assertTrue(live(), f'{name}：表里写的是立即生效，那么批之前就在跑的任务现在就该用得上（行为同约定 1）')

    def check(self, name):
        self.member('Max'); self.member('Kid')
        t1, t2, other = self.running('Max'), self.running('Max'), self.running('Kid')
        idle = self.e.task(member='Max', thing='早做完的', status='done')
        can = self.probe(name, t1) is not None
        if can:
            for t in (t1, t2, other): self.assertFalse(self.probe(name, t), f'夹具：{name} 没给之前，在跑的任务用不上')
        said = self.change('Max', self.SET[name])
        if can: self.assertFalse(self.probe(name, other), f'{name}：别的成员在跑的任务不受影响')
        self.judge(name, said, [t1, t2], [other, idle], (lambda: self.probe(name, t1) and self.probe(name, t2)) if can else None)

    def check_new_task(self, name):
        """对照（现有行为）：给了以后新开的任务用得上，别的成员新开的任务用不上。说明探针和命令都成立。"""
        self.member('Max'); self.member('Kid')
        self.assertFalse(self.probe(name, self.running('Max')), f'夹具：{name} 没给之前用不上')
        self.change('Max', self.SET[name])
        self.assertTrue(self.probe(name, self.running('Max')), f'{name}：给了以后新开的任务用得上')
        self.assertFalse(self.probe(name, self.running('Kid')), f'{name}：别的成员新开的任务用不上')

    def test_mcp_receipt(self): self.check('MCP')
    def test_device_receipt(self): self.check('设备')
    def test_tools_receipt(self): self.check('工具')
    def test_mcp_new_task_gets_it(self): self.check_new_task('MCP')
    def test_tools_new_task_gets_it(self): self.check_new_task('工具')

    def cat(self, run): return run.step('!', 'cat', str(self.shared / 'k.txt'))

    def test_read_outside_project_receipt(self):
        """项目外读目录：Max 的任务正真跑着（在箱里），批之前读不到那个目录；批下来后按表核对回执（立即生效的话，这一轮里当场读得到）。"""
        (self.shared / 'k.txt').write_text('SHARED-ACC-OK\n', encoding='utf-8')
        self.member('Max'); self.member('Kid')
        other = self.running('Kid'); idle = self.e.task(member='Max', thing='早做完的', status='done')
        with self.real('Max') as run:
            self.assertNotIn('SHARED-ACC-OK', self.cat(run)[1], '夹具：没批之前，箱里读不到项目外的目录')
            said = self.change('Max', ['--read', str(self.shared)])
            self.judge('读目录', said, [run.task], [other, idle], lambda: 'SHARED-ACC-OK' in self.cat(run)[1])

    def test_read_outside_project_new_task_gets_it(self):
        """对照（现有行为）：批了以后新开的任务在箱里读得到那个目录。"""
        (self.shared / 'k.txt').write_text('SHARED-ACC-OK\n', encoding='utf-8')
        self.member('Max')
        self.change('Max', ['--read', str(self.shared)])
        with self.real('Max') as run:
            self.assertIn('SHARED-ACC-OK', self.cat(run)[1])

    def test_no_running_task_names_no_task(self):
        """成员没有任务在跑时：回执不点任何任务（“下一个任务起生效”这句带不带按表）。"""
        self.member('Max'); self.member('Kid')
        other = self.running('Kid'); idle = self.e.task(member='Max', thing='早做完的', status='done')
        rec, pid = self.want('Max', '--read', str(self.shared))
        self.assertTrue(pid, rec)
        said = self.owner(f'/allow {pid}')
        self.assertIn('批了', said)
        for t in (other, idle): self.assertFalse(re.search(re.escape(self.t.ref(t)) + r'(?!\d)', said), said)
        if self.kind('读目录') == 'next': self.assertRegex(said, NEXT_TASK)
        else: self.assertNotRegex(said, NEXT_TASK)

    def test_action_approval_receipt_has_no_next_task_line(self):
        """动作是立即生效的一类：批准的回执不说“下一个任务起生效”（现在也不说，守住）。"""
        pid = self.member('Max', 'note'); self.running('Max')
        said = self.owner(f'/allow {pid}')
        self.assertIn('批了', said); self.assertNotRegex(said, NEXT_TASK)


# ============ 约定 5：被拒时，已有请求在等批就提示“批下来后直接重试” ============
class WaitingHint(Live):
    def hinted(self, out): return bool(WAITING.search(out) and '重试' in out)

    def test_refusal_says_already_waiting_for_owner(self):
        """成员要 note 的请求在等主人批：在跑的任务调 note 被拒，报错里提示已在等批、批下来后直接重试；不产生新的请求。"""
        pid = self.member('Max', 'note')
        t = self.running('Max'); n = len(self.all_reqs())
        out = self.assert_refused(self.act(t, 'note', 'a1'), 'NOTE a1')
        self.assertTrue(self.hinted(out), f'报错里要提示“已在等主人批准，批下来后直接重试”：{out}')
        self.assertEqual(len(self.all_reqs()), n, '被拒的调用不该再提一条请求')
        self.assertEqual(self.pending(), [pid])

    def test_hint_then_retry_after_approval_works(self):
        """照提示做：等主人批了，原样重试就办成。"""
        pid = self.member('Max', 'post')
        t = self.running('Max')
        out = self.assert_refused(self.act(t, 'post', 'b1'), 'POST b1')
        self.assertTrue(self.hinted(out), out)
        self.owner(f'/allow {pid}')
        self.assert_done(self.act(t, 'post', 'b1'), 'POST b1', '批下来后原样重试：')

    def test_hint_for_added_action_on_existing_member(self):
        """已有范围的成员加动作（member set）在等批时，同样提示。"""
        self.approved_member('Max', 'note')
        t = self.running('Max')
        rec, pid = self.want('Max', '--actions', 'note post')
        self.assertTrue(pid, rec)
        out = self.assert_refused(self.act(t, 'post', 'c1'), 'POST c1')
        self.assertTrue(self.hinted(out), out)

    def test_no_hint_when_nothing_is_pending(self):
        """没有请求在等批：照旧只说不在范围里，不提“等批”“重试”。"""
        self.member('Max')
        out = self.assert_refused(self.act(self.running('Max'), 'note', 'd1'), 'NOTE d1')
        self.assertFalse(self.hinted(out), out)

    def test_no_hint_when_pending_request_is_for_another_action(self):
        """等批的是 post，调的是 note：不提示。"""
        self.member('Max', 'post')
        out = self.assert_refused(self.act(self.running('Max'), 'note', 'e1'), 'NOTE e1')
        self.assertFalse(self.hinted(out), out)

    def test_no_hint_when_pending_request_is_another_members(self):
        """等批的是 Kid 的 note：Max 在跑的任务调 note 不提示。"""
        self.member('Max'); self.member('Kid', 'note')
        out = self.assert_refused(self.act(self.running('Max'), 'note', 'f1'), 'NOTE f1')
        self.assertFalse(self.hinted(out), out)

    def test_no_hint_after_owner_denied(self):
        """主人已经拒了：不再说“等批”。"""
        pid = self.member('Max', 'note')
        t = self.running('Max')
        self.owner(f'/deny {pid}')
        out = self.assert_refused(self.act(t, 'note', 'g1'), 'NOTE g1')
        self.assertFalse(self.hinted(out), out)


# ============ 真跑的一轮：假智能体在同一轮里分两次调动作 ============
class RealTurn(Live):
    def test_fixture_runs_one_turn_in_the_box(self):
        """对照（现有行为）：夹具本身成立——成员任务真跑到假智能体，命令经发件箱办；开工时已获批的动作办得成，没批的被拒。"""
        self.approved_member('Max', 'note')
        with self.real('Max') as run:
            self.assert_done(run.act('note', 'a1'), 'NOTE a1')
            self.assert_refused(run.act('post', 'a2'), 'POST a2')
            self.assertTrue(self.boxed(run), '成员任务的命令应当走发件箱（箱内路径）')
        self.assertEqual(self.t.load(run.id)['status'], 'done', self.t.events(run.id))

    def test_allow_between_two_calls_of_one_turn(self):
        """同一轮里：第一次调用被拒 → 主人 /allow → 第二次调用办成。任务没重开，假智能体还是那个进程。"""
        pid = self.member('Max', 'note')
        with self.real('Max') as run:
            self.assert_refused(run.act('note', 'b1'), 'NOTE b1', '批准之前：')
            self.assertIn('批了', self.owner(f'/allow {pid}'))
            self.assert_done(run.act('note', 'b2'), 'NOTE b2', '批准之后同一轮的下一次调用：')
            self.assertEqual(self.t.load(run.id)['status'], 'running')
        self.assertEqual(self.t.load(run.id)['status'], 'done', self.t.events(run.id))

    def test_revoke_between_two_calls_of_one_turn(self):
        """同一轮里：第一次调用办成 → 主人把范围改小 → 第二次调用被拒。"""
        self.approved_member('Max', 'note post')
        with self.real('Max') as run:
            self.assert_done(run.act('post', 'c1'), 'POST c1', '夹具：收回之前本来能用。')
            rec, pid = self.want('Max', '--actions', 'note')
            self.assertIsNone(pid, rec)
            self.assert_refused(run.act('post', 'c2'), 'POST c2', '收回之后同一轮的下一次调用：')
            self.assert_done(run.act('note', 'c3'), 'NOTE c3', '没收回的动作：')

    def test_waiting_hint_reaches_the_agent(self):
        """假智能体看到的报错里带“已在等主人批准，批下来后直接重试”；照做重试办成。"""
        pid = self.member('Max', 'note')
        with self.real('Max') as run:
            out = self.assert_refused(run.act('note', 'd1'), 'NOTE d1')
            self.assertTrue(WAITING.search(out) and '重试' in out, f'智能体看到的报错要提示已在等批、批下来后直接重试：{out}')
            self.assertEqual(self.pending(), [pid], '不产生新的请求')
            self.owner(f'/allow {pid}')
            self.assert_done(run.act('note', 'd1'), 'NOTE d1', '批下来后原样重试：')

    def test_other_members_live_turn_is_untouched(self):
        """Kid 的任务正真跑着：批 Max 的动作，Kid 这一轮里调同一个动作照旧被拒。"""
        pm = self.member('Max', 'note'); self.member('Kid', 'note')
        with self.real('Kid') as run:
            self.assert_refused(run.act('note', 'e1'), 'NOTE e1')
            self.owner(f'/allow {pm}')
            self.assert_refused(run.act('note', 'e2'), 'NOTE e2', '别的成员获批之后：')


if __name__ == '__main__':
    unittest.main()
