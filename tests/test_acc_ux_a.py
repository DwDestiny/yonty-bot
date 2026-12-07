"""体验批 A（约定 ux-a）的盲验收：一件事只有一个批准入口（有了 pN，给谁看的批准指引都只写 /allow pN，同事那边只说“已请主人批准”）；
批了以后 /perms 里不再有那条待批，两条命令各批一次也只执行一次；服务替主人改了花费上限，当次回执写明从多少调到多少、怎么定成别的数（中英都有）；
主人没说“继续”只是问进度的，不改上限。

Input:  test_accept_flow.Inst 的临时实例；test_ops_cmds.Harness（同事那一轮里假主控真的跑 tasks.py 子进程）；主人、同事都从 dispatch 进；
        约定 5：真实花费不可观测，假智能体换成按 FAKE_STATE/spend.json 里的假花费记录汇报的那一个；执行次数数假智能体自己的开工记录 call-*.json
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写、只走公开入口（私聊里说话、/perms、/task、/schedules），断言不读实例的状态文件；内容全是虚构的
"""
import json, os, re, sys, threading, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from test_accept_flow import MATE  # noqa: E402

REF = r"[A-Za-z0-9_-]+#S?\d+"   # 任务编号 短名#N、定时任务编号 短名#SN
NUM = r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])"
PID = re.compile(r"权限请求\s*(p\d+)")
# /allow、/deny pN 以外的批准、拒绝入口：老的 /approve、/reject，定时任务自己的 /schedule approve（含给智能体用的 tasks.py sched --do approve）。
OTHER_ENTRY = re.compile(r"/(?:approve|reject)\b|/schedule\s+approve\b|sched\s+--do\s+approve\b", re.I)
# 只有主人能发的命令。同事那边的回执里不该有（不替主人指定命令）。
OWNER_CMD = re.compile(r"/(?:allow|always|deny|approve|reject)\b|/schedule\s+\S*approve|tasks\.py\s+sched\b", re.I)
# 一处文字在教人怎么批（“批准：…”“要小王批：…”）。
GUIDE = re.compile(r"批[^：:\n]{0,8}[：:]|approve[^：:\n]{0,16}[：:]", re.I)
# 一条请求已经定过了的说法（对已经定过的请求再 /allow，服务本来就这么回）。
DECIDED = re.compile(r"不用再办|已经批|已批|已允许|已经允许|已批准|已经批准|已经定")
# 花费上限在文字里的叫法（中文、英文各一组）；紧跟着的数就是上限。
ZH_KEY, EN_KEY = r"检查点|上限|预算", r"(?<![A-Za-z])(?:budget|cap|limit|ceiling)(?![A-Za-z])"
KEY = ZH_KEY + "|" + EN_KEY
# 严格：叫法后面直接就是数（/task 里“花费 20，检查点 10 美元当量”那一行用它，“到检查点（已用 20…”那种不算）。
CAP_NUM = re.compile("(?:" + KEY + r")\s*[:：]?\s*\$?\s*(" + NUM + ")", re.I)
# 宽松：叫法和数之间可以隔几个字（“预算加到 30”“budget to 30”），找命令里的数用它。
CMD_NUM = re.compile("(?:" + KEY + r")[^\d\n。；;，,]{0,6}?\$?\s*(" + NUM + ")", re.I)
CAP_WORD = re.compile(KEY, re.I)   # 一处文字有没有提到花费上限
COST_WORD = re.compile(r"花费|已花|已用|用了|(?<![A-Za-z])(?:spend|spent|cost|used)(?![A-Za-z])", re.I)
# 一句到此为止的标点。命令到这些为止；再往后的“从 10 调到 30”是在说变化，不是命令。
STOP = "。；;！!？?"
TAIL_STOP = STOP + "\n，,、`“”\"'「」（）()【】"
OTHER = 77.5   # 约定 3 的“别的数”

# 假智能体（约定 5）：真实花费不可观测，它按 FAKE_STATE/spend.json 里的假花费记录汇报这一轮的会话累计花费（usd）；
# checkpoint 为真就汇报“被花费上限截停”，不交回结局，不然交回 done。每被叫起来一次写一份开工记录 call-<任务号>-<随机串>.json
# （不用进程号：定时运行在沙箱里是新开的进程号空间，每次的号都一样，会盖掉上一次的）。
SPEND_CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, uuid
prompt = sys.stdin.read()
state, inst = os.environ['FAKE_STATE'], os.environ['FAKE_INST']
os.makedirs(state, exist_ok=True)
spec = json.load(open(os.path.join(state, 'spend.json'), encoding='utf-8'))
rec = os.path.join(state, 'call-%s-%s.json' % (os.environ.get('FCB_TASK_ID', 'x'), uuid.uuid4().hex[:12]))
json.dump({'task': os.environ.get('FCB_TASK_ID'), 'schedule': os.environ.get('FCB_SCHEDULE'), 'prompt': prompt},
          open(rec + '.tmp', 'w', encoding='utf-8'))
os.rename(rec + '.tmp', rec)
if spec.get('checkpoint'):
    result = {'type': 'result', 'subtype': 'error_max_budget_usd', 'result': '干了一半', 'is_error': True, 'total_cost_usd': spec['usd'], 'session_id': 'sess-ux-a'}
else:
    subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'handback', '--verdict', 'done'], input='做完了', capture_output=True, text=True)
    result = {'type': 'result', 'result': '做完了', 'is_error': False, 'total_cost_usd': spec['usd'], 'session_id': 'sess-ux-a'}
p = lambda o: print(json.dumps(o, ensure_ascii=False), flush=True)
p({'type': 'system', 'subtype': 'init'})
p(result)
'''


class See:
    """谁看到了什么：只收发出去的文字，不读实例的状态文件。"""

    def dms(self, n0=0):
        """第 n0 条之后私聊主人发出去的文字。"""
        out = []
        for kind, a, c in self.e.sent[n0:]:
            if kind != 'lark': continue
            args = json.loads(a)
            if '+messages-send' not in args: continue
            to = next((args[args.index(k) + 1] for k in ('--user-id', '--chat-id') if k in args), '')
            if to in (A.OWNER, 'oc_p'): out.append(args[args.index('--text') + 1] if '--text' in args else (c or ''))
        return '\n'.join(out)

    def said_to(self, ev):
        """回这条消息的话（发在它那个聊天里）。"""
        return '\n'.join(c or '' for kind, mid, c in self.e.sent if kind == 'reply' and mid == ev['message_id'])

    def owner(self, text):
        """主人在私聊里说一句。返回 (这条消息, 这之后主人看得到的：回这条消息的，加私聊主人发来的)。"""
        n0 = len(self.e.sent)
        ev = self.e.ev(text)
        self.b.dispatch(ev); self.e.drain()
        return ev, self.said_to(ev) + '\n' + self.dms(n0)

    def ask_id(self, text, what):
        """私聊主人的一条权限请求（【权限请求 pN · …】）的编号。"""
        m = PID.search(text)
        self.assertTrue(m, f'夹具：主人私聊里没找到{what}的权限请求编号：{text}')
        return m.group(1)

    def asked(self):
        """“已请主人批准”；主人有自己的称呼时写成那个称呼。"""
        return re.compile(r"已请(?:主人|%s)批准" % re.escape(self.b.OWNER_NAME))

    def waiting(self, perms, pid):
        """/perms 的清单里，这条请求是不是还在等人定。"""
        return any(re.match(r"\s*[-·*]\s*" + re.escape(pid) + r"(?!\d)", line) for line in perms.splitlines())

    def row(self, cmd, mark):
        """主人发 cmd（/schedules、/tasks）以后，输出里带 mark 的那一行。"""
        _, text = self.owner(cmd)
        rows = [line for line in text.splitlines() if mark in line]
        self.assertEqual(len(rows), 1, f'夹具：{cmd} 的输出里应当正好有一行带“{mark}”：{text}')
        return rows[0]


class Runs:
    """真跑到假智能体，数它被叫起来的次数。"""

    def use_spend_claude(self):
        (self.e.bin / 'claude').write_text(SPEND_CLAUDE, encoding='utf-8'); (self.e.bin / 'claude').chmod(0o755)

    def spend(self, usd, checkpoint=False):
        """假花费记录：假智能体被叫起来时汇报的会话累计花费。"""
        self.e.fake_state.mkdir(exist_ok=True)
        (self.e.fake_state / 'spend.json').write_text(json.dumps({'usd': usd, 'checkpoint': checkpoint}), encoding='utf-8')

    def starts(self, schedule=None):
        """假智能体被叫起来的记录：每起来一次一份。给了定时任务编号就只数它的运行。"""
        fs = self.e.fake_state
        recs = [json.loads(p.read_text(encoding='utf-8')) for p in fs.glob('call-*.json')] if fs.exists() else []
        return [x for x in recs if schedule is None or x.get('schedule') == schedule]

    def live(self):
        """夹具的 launch 只把任务标成在跑。换成真跑：照真 launch 那样记下开工时间，另起线程跑到假智能体。"""
        def launch(tid):
            self.t.update(tid, status='running', turn=(self.t.load(tid).get('turn') or 0) + 1, launched=time.time(),
                          started=self.t.load(tid).get('started') or time.time())
            threading.Thread(target=self.t.run, args=(tid,), daemon=True).start()
            return True
        self.t.launch = launch

    def settle(self, timeout=90):
        """等排队的任务跑完：一拍一拍催，到没有在跑、排队的任务为止。任务记录只用来等，不用来断言。"""
        end = time.time() + timeout
        while True:
            self.e.tick()
            busy = [x['title'] for x in self.t.all_tasks() if x['status'] in self.t.ACTIVE]
            if not busy or time.time() > end: break
            time.sleep(0.2)
        self.assertEqual(busy, [], f'等了 {timeout} 秒还有任务没跑完')


# ============ 约定 1、2：同事建的定时任务、同事派的活 ============
class Ux(See, Runs, OC.Harness):
    """底座：同事在私聊里跟主控说，主控在这一轮里真的跑 tasks.py 子进程。本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.e.open_gate(workflow='')   # 实例默认不设派活闸门；这里测的是权限请求，不是闸门
        self.use_spend_claude()

    def schedule_by_coworker(self):
        """同事在私聊里让主控建一个每 30 分钟的定时任务「日报」。返回 (同事看到的回执, 权限请求编号, 定时任务编号)。"""
        args = ['schedule', '--repo', str(self.e.repo), '--name', '日报', '--when', '每 30 分钟', '--tools', 'Read Grep', '--to', '主人']
        self.turns([('好。', [(args, '读日志，有异常就报')])])
        ev = self.say('帮我建个每 30 分钟的日报', sender=MATE, chat='oc_m', chat_type='p2p')
        dm = self.dms()
        pid = self.ask_id(dm, '这个定时任务的')
        row = self.row('/schedules', '「日报」')
        m = re.search("(" + REF + ")「日报」", row)
        self.assertTrue(m, f'夹具：/schedules 里找不到「日报」的编号：{row}')
        return self.said_to(ev), pid, m.group(1)

    def task_by_coworker(self):
        """同事在私聊里让主控派一个长任务「甲」。返回 (同事看到的回执, 权限请求编号, 任务编号)。"""
        args = ['dispatch', '--title', '甲', '--repo', str(self.e.repo), '--verify', 'true']
        self.turns([('好。', [(args, '把 README 改好')])])
        ev = self.say('帮我把甲做了', sender=MATE, chat='oc_m', chat_type='p2p')
        dm = self.dms()
        pid = self.ask_id(dm, '这个任务的')
        m = re.search(REF, dm)
        self.assertTrue(m, f'夹具：权限请求里找不到任务编号：{dm}')
        return self.said_to(ev), pid, m.group(0)


class OneEntry(Ux):
    """约定 1：一件事只有一个批准入口。"""

    def test_owner_is_shown_only_allow_for_coworker_schedule(self):
        """同事建的定时任务有了 pN：私聊里的权限请求、/perms、/schedules 里它那一行，都不写 /allow pN 以外的批准、拒绝入口。"""
        _, pid, _ = self.schedule_by_coworker()
        dm, perms, row = self.dms(), self.owner('/perms')[1], self.row('/schedules', '「日报」')
        with self.subTest(哪里='私聊里的权限请求'):
            self.assertIn(f'/allow {pid}', f'权限请求要告诉主人回 /allow {pid}：{dm}')
            self.assertNotRegex(dm, OTHER_ENTRY, f'这件事已经有 {pid}，给主人看的批准指引只能写 /allow {pid}：{dm}')
        with self.subTest(哪里='/perms'):
            self.assertTrue(self.waiting(perms, pid), f'夹具：这条请求应当还在 /perms 里等人定：{perms}')
            self.assertNotRegex(perms, OTHER_ENTRY, f'这件事已经有 {pid}，/perms 里不该再写别的批准入口：{perms}')
        with self.subTest(哪里='/schedules 里它那一行'):
            self.assertNotRegex(row, OTHER_ENTRY, f'这件事已经有 {pid}，/schedules 里不该再写别的批准入口：{row}')
            if GUIDE.search(row): self.assertIn(f'/allow {pid}', row, f'/schedules 里教主人怎么批，只能写 /allow {pid}')

    def test_coworker_schedule_receipt_says_owner_was_asked(self):
        """同事建的定时任务：同事那边看到的回执写“已请主人批准”，不替主人指定命令。"""
        said, _, _ = self.schedule_by_coworker()
        self.assertRegex(said, self.asked(), f'同事那边的回执要写“已请主人批准”：{said}')
        self.assertNotRegex(said, OWNER_CMD, f'同事那边的回执不替主人指定命令：{said}')

    def test_owner_is_shown_only_allow_for_coworker_task(self):
        """同事派的活有了 pN：私聊里的权限请求、/perms、/tasks、这个任务的 /task，都不写 /allow pN 以外的批准、拒绝入口。"""
        _, pid, ref = self.task_by_coworker()
        dm, perms = self.dms(), self.owner('/perms')[1]
        view, tasks = self.owner(f'/task {ref}')[1], self.owner('/tasks')[1]
        with self.subTest(哪里='私聊里的权限请求'):
            self.assertIn(f'/allow {pid}', f'权限请求要告诉主人回 /allow {pid}：{dm}')
            self.assertNotRegex(dm, OTHER_ENTRY, f'这件事已经有 {pid}，给主人看的批准指引只能写 /allow {pid}：{dm}')
        with self.subTest(哪里='/perms'):
            self.assertTrue(self.waiting(perms, pid), f'夹具：这条请求应当还在 /perms 里等人定：{perms}')
            self.assertNotRegex(perms, OTHER_ENTRY, f'这件事已经有 {pid}，/perms 里不该再写别的批准入口：{perms}')
        with self.subTest(哪里='/tasks'):
            self.assertNotRegex(tasks, OTHER_ENTRY, f'这件事已经有 {pid}，/tasks 里不该再写别的批准入口：{tasks}')
        with self.subTest(哪里=f'/task {ref}'):
            self.assertNotRegex(view, OTHER_ENTRY, f'这件事已经有 {pid}，/task 里不该再写别的批准入口：{view}')
            if GUIDE.search(view): self.assertIn(f'/allow {pid}', view, f'/task 里教主人怎么批，只能写 /allow {pid}')

    def test_coworker_task_receipt_says_owner_was_asked(self):
        """同事派的活：同事那边看到的回执写“已请主人批准”，不替主人指定命令。"""
        said, _, _ = self.task_by_coworker()
        self.assertRegex(said, self.asked(), f'同事那边的回执要写“已请主人批准”：{said}')
        self.assertNotRegex(said, OWNER_CMD, f'同事那边的回执不替主人指定命令：{said}')


class Decided(Ux):
    """约定 2：批了以后 /perms 里不再有那条待批；两条命令各批一次也只执行一次。"""

    def due(self, later=0):
        """到了这个定时任务该跑的时间（把钟拨过去，不真等半小时），等服务把这次运行跑完。"""
        self.b.sch.tick(self.t._me(), now=time.time() + 1900 + later)
        self.settle()

    def ran(self, ref, times):
        """/schedules 里写的执行次数、假智能体实际的开工次数都是 times。"""
        m = re.search(r"跑过\s*(\d+)\s*次", self.row('/schedules', ref))
        self.assertTrue(m, f'夹具：/schedules 里 {ref} 那一行没写跑过几次')
        self.assertEqual((int(m.group(1)), len(self.starts(ref))), (times, times),
                         f'到点 {times} 次，{ref} 应当正好执行 {times} 次（前一个数是 /schedules 里写的，后一个是假智能体被叫起来的次数）')

    def not_waiting(self, pid, after):
        perms = self.owner('/perms')[1]
        self.assertFalse(self.waiting(perms, pid), f'{after}以后，/perms 里不该再有等你定的 {pid}：{perms}')

    def test_schedule_approve_closes_request_and_later_allow_is_not_another_decision(self):
        """/schedule approve 批了同事建的定时任务，等于定了它的 pN：/perms 里不再有这条待批；之后再 /allow 同一条，回执说的是已经定过，不是再允许一次；到点只跑一次。"""
        _, pid, ref = self.schedule_by_coworker()
        self.live(); self.spend(usd=0.5)
        self.owner(f'/schedule approve {ref}')
        self.not_waiting(pid, f'/schedule approve {ref}')
        said = self.owner(f'/allow {pid}')[1]
        self.assertRegex(said, DECIDED, f'{pid} 已经被 /schedule approve 定过了，再 /allow 的回执该说已经定过：{said}')
        self.not_waiting(pid, f'再 /allow {pid}')
        self.due(); self.ran(ref, 1)
        self.due(1810); self.ran(ref, 2)

    def test_allow_closes_request_and_later_schedule_approve_still_runs_once(self):
        """/allow 批了同事建的定时任务：/perms 里不再有这条待批；之后再 /schedule approve 同一个，不会变成第二次批准；到点只跑一次。"""
        _, pid, ref = self.schedule_by_coworker()
        self.live(); self.spend(usd=0.5)
        self.owner(f'/allow {pid}')
        self.not_waiting(pid, f'/allow {pid}')
        self.owner(f'/schedule approve {ref}')
        self.not_waiting(pid, f'再 /schedule approve {ref}')
        self.due(); self.ran(ref, 1)
        self.due(1810); self.ran(ref, 2)

    def test_task_approved_by_both_commands_runs_once(self):
        """同事派的活：/approve 批了以后 /perms 里不再有那条待批；之后再 /allow 同一条，回执说的是已经定过；活只干一次。"""
        _, pid, ref = self.task_by_coworker()
        self.live(); self.spend(usd=0.5)
        self.owner(f'/approve {ref}')
        self.not_waiting(pid, f'/approve {ref}')
        said = self.owner(f'/allow {pid}')[1]
        self.assertRegex(said, DECIDED, f'{pid} 已经被 /approve 定过了，再 /allow 的回执该说已经定过：{said}')
        self.settle()
        self.assertEqual(len(self.starts()), 1, f'两条命令各批了一次，{ref} 应当只干一次（假智能体被叫起来的次数）')
        self.owner(f'{ref} 再看一眼 README')   # 对照：主人再追加一次，才再干一次
        self.settle()
        self.assertEqual(len(self.starts()), 2, '主人追加一次以后才再干一次')


# ============ 约定 3、4：花费上限 ============
class Budget(See, Runs, TB.ProductThreadsCase):
    """底座：一个临时实例，假智能体换成按假花费记录汇报的那一个。WORD 是这种语言里把花费上限叫什么。本身没有测试。"""
    LANG = 'zh'
    CONTINUE = ('继续',)   # 让停在检查点的任务接着干，主人怎么说
    WORD = re.compile(r"上限|检查点|预算")

    def setUp(self):
        super().setUp()
        self.e = A.Inst(self, cfg_patch=lambda c: c.update(language=self.LANG)); self.b, self.t = self.e.b, self.e.t
        self.use_spend_claude()

    def go(self, t):
        """让这个任务真跑一轮，跑完让服务把它的话发出去。"""
        th = threading.Thread(target=self.t.run, args=(t['id'],)); th.start(); th.join(90)
        self.assertFalse(th.is_alive(), '任务这一轮 90 秒还没跑完')
        self.e.tick()

    def cap(self, ref):
        """/task 里写着的花费上限：同时写到花费和上限的那一行里，上限后面那个数（“花费 20，检查点 10 美元当量”）。
        任务自己问的、报的进展那几行不算，它们里面也会提到检查点。"""
        _, text = self.owner(f'/task {ref}')
        lines = [line for line in text.splitlines() if COST_WORD.search(line) and CAP_WORD.search(line)
                 and not (re.match(r"\s*(?:问的是|最近进展|计划)", line) or re.match(r"\s*(?:asked|question|progress|plan)\b", line, re.I))]
        for line in lines:
            m = CAP_NUM.search(line)
            if m: return float(m.group(1))
        for line in lines:   # 上限的叫法后面没有直接跟数（“Spent 20 of 30 budget”）：花费后面那个是花费，行里另一个数就是上限
            cost = re.search("(?:" + COST_WORD.pattern + r")\s*[:：]?\s*\$?\s*(" + NUM + ")", line, re.I)
            rest = [x.group() for x in re.finditer(NUM, line) if not cost or x.group() != cost.group(1)]
            if cost and rest: return float(rest[0])
        self.fail(f'夹具：/task {ref} 里找不到花费上限：{text}')

    def stopped_at_checkpoint(self):
        """主人派的一个任务（上限 10）真跑了一轮，假智能体汇报花了 20 美元当量：停在检查点。返回它的编号。"""
        self.spend(usd=20, checkpoint=True)
        t = self.e.task(owner=True, budget=10, budget_why='测试', started=time.time())
        self.go(t)
        ref = self.t.ref(self.t.load(t['id']))
        self.assertEqual(self.cap(ref), 10, f'夹具：停在检查点时 /task {ref} 里看得到原来的上限 10')
        return ref

    def finished_nearly_full(self):
        """主人派的一个任务（上限 10）做完了，假智能体汇报花了 9 美元当量。返回它的编号。"""
        self.spend(usd=9)
        t = self.e.task(owner=True, budget=10, budget_why='测试', started=time.time())
        self.go(t)
        return self.t.ref(self.t.load(t['id']))

    def moved(self, said, old, new):
        """文字里把 old、new 两个数挨着写了出来，中间只隔一小段不带数字、不换行的话
        （“从 10 调到 30”“from 10 to 30”“10 → 30”；先后不限，“30（原 10）”也算）。"""
        nums = list(re.finditer(NUM, said))
        for a, b in zip(nums, nums[1:]):
            gap = said[a.end():b.start()]
            if {float(a.group()), float(b.group())} == {float(old), float(new)} and len(gap) <= 24 and '\n' not in gap: return True
        return False

    def sendable(self, said, ref):
        """回执里给的“定成别的数”的命令，主人照着发真能定成别的数：从任务编号起、到句末的那一段里带着上限和数，把数换成 OTHER 发出去，/task 里的上限就成了 OTHER。
        “从 10 调到 30”是在说变化，不是命令，跳过。"""
        for m in re.finditer(re.escape(ref) + "([^" + STOP + r"\n]*)", said):
            seg, hit = m.group(1), CMD_NUM.search(m.group(1))
            if not hit or re.search(r"从|由|from|→|->", seg[:hit.start(1)], re.I): continue
            keep = hit.end(1) + len(re.split("[" + TAIL_STOP + "]", seg[hit.end(1):])[0])
            self.owner((ref + seg[:hit.start(1)] + str(OTHER) + seg[hit.end(1):keep]).strip('`“”"\'「」 ：:'))
            if self.cap(ref) == OTHER: return True
        return False

    def receipt_is_complete(self, said, ref, old):
        """约定 3 对当次回执的要求：说的是上限；写明从 old 调到多少（多少就是现在 /task 里的上限）；给的命令照着发真能定成别的数。"""
        new = self.cap(ref)
        self.assertNotEqual(new, old, f'服务没有替主人改花费上限（还是 {old}），这个场景没搭起来')
        with self.subTest(看='说的是花费上限'):
            self.assertTrue(self.WORD.search(said), f'回执里要用这种语言说到花费上限：{said}')
        with self.subTest(看='从多少调到多少'):
            self.assertTrue(self.moved(said, old, new), f'回执里要写明从 {old:g} 调到 {new:g}：{said}')
        with self.subTest(看='怎么定成别的数'):
            self.assertTrue(self.sendable(said, ref), f'回执里要给一条主人照着发就能把上限定成别的数的命令'
                                                     f'（把命令里的数换成 {OTHER:g} 发出去，/task 里的上限要是 {OTHER:g}）：{said}')


class BudgetZh(Budget):
    """中文实例。"""

    def test_saying_continue_after_checkpoint_tells_the_new_cap(self):
        """停在检查点后主人回“继续”：服务替主人调了上限，这一次的回执写明从多少调到多少、怎么定成别的数（命令照着发真能定成）。"""
        ref = self.stopped_at_checkpoint()
        old = self.cap(ref)
        _, said = self.owner(f'{ref} 继续')
        self.receipt_is_complete(said, ref, old)

    def test_appending_requirement_tells_the_new_cap(self):
        """做完的任务又来新要求、原来的上限快用完：服务续了一段，这一次的回执写明从多少调到多少、怎么定成别的数（命令照着发真能定成）。"""
        ref = self.finished_nearly_full()
        old = self.cap(ref)
        _, said = self.owner(f'{ref} 再把 README 补一下')
        self.receipt_is_complete(said, ref, old)

    def test_asking_progress_does_not_touch_the_cap(self):
        """停在检查点时主人没说“继续”，只是问进度，或者明说先别继续：花费上限不变。"""
        ref = self.stopped_at_checkpoint()
        old = self.cap(ref)
        for word in (f'{ref} 现在做到哪了？', f'{ref} 先别继续，我想想'):
            with self.subTest(主人说的话=word):
                self.owner(word)
                self.assertEqual(self.cap(ref), old, f'主人没说“继续”，花费上限不该动：{word}')


class BudgetEn(Budget):
    """英文实例：同样的回执要有英文。英文实例里“继续”怎么说，约定没定：先试 continue，不认再试“继续”。"""
    LANG = 'en'
    CONTINUE = ('continue', '继续')
    WORD = re.compile(EN_KEY, re.I)   # 英文把花费上限叫什么

    def test_saying_continue_after_checkpoint_tells_the_new_cap_in_english(self):
        """停在检查点后主人让它接着干：英文实例的回执写明从多少调到多少、怎么定成别的数（命令照着发真能定成）。"""
        ref = self.stopped_at_checkpoint()
        old = self.cap(ref)
        said = ''
        for word in self.CONTINUE:
            _, said = self.owner(f'{ref} {word}')
            if self.cap(ref) != old: break
        self.assertNotEqual(self.cap(ref), old, f'英文实例里，{self.CONTINUE} 都没让停在检查点的任务接着干')
        self.receipt_is_complete(said, ref, old)

    def test_appending_requirement_tells_the_new_cap_in_english(self):
        """做完的任务又来新要求、原来的上限快用完：英文实例的回执写明从多少调到多少、怎么定成别的数（命令照着发真能定成）。"""
        ref = self.finished_nearly_full()
        old = self.cap(ref)
        _, said = self.owner(f'{ref} also update the README')
        self.receipt_is_complete(said, ref, old)


if __name__ == '__main__':
    unittest.main()
