"""体验批 D 的盲验收：钱、执行配置、审批风险和升级结果说清楚。

约定 5 条：派活回执、开工通知、/task info 里，服务实际用的模型或思考档和请求的不同时，同屏写全请求值、实际值、原因和固定命令；
没有历史记录时，/task info 和审批快照里的检查点在同一段写清金额、含义和改法；
审批文字、权限请求、同事派活快照里的路径用短写，首屏不露机器内的绝对路径，私密路径不露真实名字；
/allow 执行失败的回执是“结果 + 为什么 + 下一步”，不带异常类名，再批不会重复执行；
/upgrade 没成的回执写清现在跑的版本、回没回滚、下一步做什么，两种回滚状态的下一步不同。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 IM，不连任何真服务）；/task info、/allow、/perms、/upgrade 和同事私聊里的话
        都走 bridge.dispatch，派活走主负责人在它那一轮里交的 [派活]；权限执行器、systemd-run 和升级单元是假的
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写、不看实现；断言写意思，不抠整句措辞；内容全是虚构的

假设的入口：
1. “派活回执”是服务回给派活那一方的文字（主负责人交了 [派活] 以后拿到的）；主人看的是私聊里的 /task info。两处各自同屏。
   约定里的第三处“开工通知”这里没有覆盖：主负责人派出去的活，开工通知不发到主人私聊，这个测试造不出主人看得到的那一张。
2. 固定命令认两种写法：`/model 短名#N … 模型 思考档`，或派活块里“模型: X（主人指定）”的写法；原因不能只剩“由服务定”一句。
3. 机器内的绝对路径：夹具的工作目录、仓库、实例目录都是这台机器上的真实绝对路径（真实实例里就是约定举的那种家目录下的路径）。
   “短写”不限定文字，只要求首屏不出现这些绝对路径、还说得出是哪个目录或仓库。
4. “折叠详情”的分节标记同批 C；标记以前按首屏算。
5. Python 异常类名：测试里现造一个（DiskLockedError），外加“大写开头、以 Error/Exception 结尾”的词。
"""
import json
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases  # noqa: E402
from test_accept_flow import Inst, MATE, OWNER, git_repo  # noqa: E402

HS = r'[^\S\n]'   # 同一行的空白
TOKEN = r'[^\s`，。：；;、（）()【】\[\]|｜]+'   # 命令里的一个词
EFFORT = r'low|medium|high|xhigh|max'
PIN = r'/model' + HS + r'+%s(?=' + HS + r')(?:' + HS + r'+%s)*?' + HS + r'+(?P<model>' + TOKEN + r')' + HS + r'+(?P<effort>' + EFFORT + r')(?![A-Za-z0-9])'
DETAIL_PATTERNS = [
    re.compile(r"<details\b", re.I),
    re.compile(r"\[details\]", re.I),
    re.compile(r"(?:^|\n)\s*[▸▾▼>【\[（(·-]*\s*(?:折叠详情|详情|细节|详细|完整路径|内部算术|计算过程)\s*[】\]）)]*\s*[:：]"),
    re.compile(r"(?:^|\n)\s*details\s*[:：]", re.I),
]
EXC_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:Error|Exception|Warning)\b(?![a-z])")   # Python 异常类名
GENERIC_REASON = re.compile(r"由服务定|服务定|decided by the service", re.I)
REASON = re.compile(r"验证|升档|上限|封顶|最高|不支持|接不了|装不下|云端|本机|verify|escalat|cap(?:ped)?|maximum|because|since", re.I)
NO_HISTORY = re.compile(r"没有历史|没有同类|还没有[^\n]{0,12}记录|先用默认|默认值|no (?:history|past)|default", re.I)
RESULT_WORDS = re.compile(r"没办成|没执行|没做成|办不了|失败|没办|not (?:done|executed|run)|failed", re.I)
WHY_WORDS = re.compile(r"因为|由于|原因|出错|异常|故障|because|since|failed to", re.I)
STILL_OPEN = re.compile(r"还能|仍|可以再|继续等|还在等|等你|再批|again|still", re.I)
ROLLED = re.compile(r"回滚|回到|rolled back|restored|back to", re.I)
NOT_ROLLED = re.compile(r"没回滚|不需要回滚|没动|不受影响|照常|仍在跑|还在跑|继续跑|没换|not (?:been )?(?:rolled back|touched|changed)|still running|unchanged", re.I)
COMMAND = re.compile(r"`[^`\n]+`|(?<![\w/])/[a-z][\w-]*", re.I)   # 回执里能照着发或照着跑的命令
SCHED = ("好，我来建。\n\n[定时]\n名字: 看日志\n仓库: {repo}\n标题: 每 30 分钟看一遍日志\n时间表: 每 30 分钟\n范围-读: {read}\n"
         "范围-工具: Read Grep\n发给: 主控\n任务书:\n读范围里的日志。")


def word(s):
    """整词匹配（high 不匹配 xhigh）。"""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(s) + r"(?![A-Za-z0-9])")


def pins(text, obj):
    """回执里固定 obj（一件活的编号）的模型和思考档的命令。返回 [(模型, 思考档)]。"""
    return [(m.group("model"), m.group("effort")) for m in re.finditer(PIN % (obj, TOKEN), text)]


def main_part(text):
    """首屏部分：第一个折叠详情标记以前。"""
    cut = len(text)
    for pat in DETAIL_PATTERNS:
        m = pat.search(text)
        if m: cut = min(cut, m.start())
    return text[:cut]


def money_re(v):
    """金额的写法：20 和 20.0 都认，不认 200。"""
    whole = f"{float(v):.1f}".split(".")[0]
    return re.compile(r"(?<![\d.])(?:" + re.escape(f"{float(v):.1f}") + r"|" + re.escape(whole) + r")(?![\d.])")


def change_re(ref):
    """改检查点的可复制话术：短名#N 预算加到 X（X 是数字或占位的 N）。"""
    return re.compile(re.escape(ref) + r"[^\n]{0,16}预算加到\s*(?:\d|[XxNn])|预算加到\s*(?:\d|[XxNn])[^\n]{0,16}" + re.escape(ref)
                      + r"|/task budget|budget (?:to|up to)", re.I)


def steps(text):
    """回执里像“下一步”的句子：带一条能照着发或照着跑的命令。"""
    return tuple(s.strip() for s in re.split(r"[\n。；;]", text) if COMMAND.search(s))


class Base(bases.ProductThreadsCase):
    """一个临时实例和它的 IM 入口。本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.e = Inst(self)
        self.b, self.t = self.e.b, self.e.t

    def say(self, text, sender=OWNER, chat='oc_p', chat_type='p2p'):
        """从 IM 真入口发一条；返回这一条之后发回会话里的文字。"""
        n = len(self.e.sent)
        ev = self.e.ev(text, sender=sender, chat=chat, chat_type=chat_type)
        self.b.dispatch(ev)
        self.e.drain()
        out = [s[2] for s in self.e.sent[n:] if s[0] == 'reply' and isinstance(s[2], str)]
        self.assertTrue(out, f'{text} 没有回执')
        return '\n'.join(out)

    def ref(self, t):
        return self.t.ref(t)

    def owner_dms(self, sent):
        """这些投递里发给主人私聊的文字（经假的 lark-cli）。"""
        out = []
        for kind, args, stdin in sent:
            if kind != 'lark' or '+messages-send' not in json.loads(args): continue
            a, body = json.loads(args), stdin or ''
            if '--content' in a: body = a[a.index('--content') + 1]
            try:
                j = json.loads(body)
                if isinstance(j, dict): body = '\n'.join(str(v) for v in j.values() if isinstance(v, str))
            except ValueError: pass
            out.append(body)
        return '\n'.join(out)

    def coworker_says(self, reply):
        """同事在私聊里说一句，假的智能体在回复里交一个块。返回 (主人私聊收到的文字, 同事收到的回执)。"""
        n, old = len(self.e.sent), self.e.respond
        self.e.respond = lambda prompt, env, cmd: reply
        try:
            self.say('帮我办一下', sender=MATE, chat='oc_m', chat_type='p2p')
        finally:
            self.e.respond = old
        new = self.e.sent[n:]
        return self.owner_dms(new), '\n'.join(s[2] for s in new if s[0] == 'reply' and isinstance(s[2], str))


# ================= 一、实际执行配置说全 =================
class ExecConfig(Base):
    def dispatch(self, role, title, model, effort, verify=''):
        """主负责人在它那一轮里交 [派活]，写了模型和思考档。返回 (回执, 任务)。"""
        extra = f"模型: {model}\n思考: {effort}\n" + (f"验证: {verify}\n" if verify else '')
        out = self.e.dispatch_text(role, title, '开关' if verify else '', '', extra=extra)
        return out, self.e.by_title(title)

    def assert_full_story(self, where, text, job, req_model, req_effort):
        """一处文字里同屏四件事：请求值、实际值、为什么改、怎样固定成别的值。"""
        act, ref = self.t.load(job['id']), re.escape(self.ref(job))
        with self.subTest(面=where, 看='请求值'):
            self.assertIn(req_model, text, f'没写请求的模型：\n{text}')
            self.assertRegex(text, word(req_effort), f'没写请求的思考档：\n{text}')
        with self.subTest(面=where, 看='实际值'):
            self.assertIn(act['model'], text, f'没写实际用的模型：\n{text}')
            self.assertRegex(text, word(act['effort']), f'没写实际用的思考档：\n{text}')
        with self.subTest(面=where, 看='为什么改'):
            self.assertTrue(REASON.search(GENERIC_REASON.sub('', text)), f'原因不能只剩“由服务定”，要落到这件活上：\n{text}')
        with self.subTest(面=where, 看='怎么固定'):
            named = re.search(r"模型[:：]\s*" + re.escape(req_model) + r"[^\n]{0,12}主人指定", text)
            self.assertTrue((req_model, req_effort) in pins(text, ref) or (named and word(req_effort).search(text)),
                            f'要给一条能直接发的固定写法（/model {self.ref(job)} … {req_model} {req_effort}，或“主人指定”的写法）：\n{text}')

    def test_verified_local_job_written_opus_high_gets_requested_actual_reason_and_pin(self):
        """派一件带验证命令的本机开发活，写 opus high，服务实际用了别的档：派活回执、/task info 两处各自同屏写全请求值、实际值、原因和固定命令。"""
        out, job = self.dispatch('开发', '给开关加日志', 'opus', 'high', verify='true')
        self.assertEqual((self.t.load(job['id'])['model'], self.t.load(job['id'])['effort']), ('sonnet', 'medium'), '夹具：这件活实际用的档要和请求的不同')
        self.assert_full_story('派活回执', out, job, 'opus', 'high')
        self.assert_full_story('/task info', self.say(f"/task info {self.ref(job)}"), job, 'opus', 'high')

    def test_same_model_but_lower_effort_is_spelled_out(self):
        """模型没变、思考档被调低（写 sonnet xhigh，实际 sonnet high）：照样写出来，不能因为模型一样就不提。"""
        out, job = self.dispatch('产品', '写一段说明', 'sonnet', 'xhigh')
        self.assertEqual((self.t.load(job['id'])['model'], self.t.load(job['id'])['effort']), ('sonnet', 'high'), '夹具：模型不变、思考档要被调低')
        self.assert_full_story('派活回执', out, job, 'sonnet', 'xhigh')
        self.assert_full_story('/task info', self.say(f"/task info {self.ref(job)}"), job, 'sonnet', 'xhigh')


# ================= 二、检查点连起来说 =================
class Checkpoint(Base):
    def assert_checkpoint_sentence(self, where, text, budget, ref):
        """说“没有历史记录”的那一行自己要带上金额和改法；三样不拆成互不关联的两行。"""
        rows = [l for l in text.splitlines() if NO_HISTORY.search(l)]
        self.assertTrue(rows, f'{where} 要说明还没有同类任务的记录：\n{text}')
        with self.subTest(面=where, 看='金额'):
            self.assertRegex(text, money_re(budget), f'要写检查点的金额：\n{text}')
        for row in rows:
            with self.subTest(面=where, 看='金额和改法跟“没有历史记录”同一段'):
                self.assertRegex(row, money_re(budget), f'说没有历史记录时，同一行要带上默认金额：\n{row}')
                self.assertRegex(row, change_re(ref), f'说没有历史记录时，同一行要带上能复制的改法（{ref} 预算加到 X）：\n{row}')

    def test_task_info_without_history_shows_amount_meaning_and_how_to_change_together(self):
        """没有历史记录时建任务：主人私聊 /task info 里，默认金额、没有历史记录的含义、可复制的改预算话术在同一段。"""
        job = self.e.task(title='头一回做的活', status='running', started=time.time() - 60, launched=time.time())
        self.assertTrue(NO_HISTORY.search(job.get('budget_why') or ''), '夹具：这件活的检查点应当没有历史记录，用的默认值')
        self.assert_checkpoint_sentence('/task info', self.say(f"/task info {self.ref(job)}"), job['budget'], self.ref(job))

    def test_coworker_dispatch_approval_shows_amount_cap_and_how_to_change_together(self):
        """同事私聊派活，主人收到的审批快照：同一行写金额、批准后到这个数会停、可复制的改法；依据（没有历史记录等）只在 /task info 里（主幕僚 12-15 裁定：审批正文只留批准要看的）。"""
        owner, _ = self.coworker_says(f"我这么派。\n\n[派活]\n仓库: {self.e.repo}\n标题: 同事派的活\n角色: 开发\n任务书:\n照做")
        job = self.e.by_title('同事派的活')
        self.assertIn('同事派的活', owner, f'夹具：主人私聊要收到审批快照：\n{owner}')
        self.assertTrue(NO_HISTORY.search(job.get('budget_why') or ''), '夹具：这件活的检查点应当没有历史记录')
        row = next((l for l in owner.splitlines() if '花费上限' in l), '')
        self.assertRegex(row, money_re(job['budget']), owner); self.assertRegex(row, change_re(self.ref(job)), owner)
        self.assertNotRegex(owner, NO_HISTORY)
        self.assert_checkpoint_sentence('/task info', self.say(f"/task info {self.ref(job)}"), job['budget'], self.ref(job))
        with self.subTest(看='批准后会产生花钱上限'):
            self.assertRegex(owner, r"批准[^\n]{0,24}(?:上限|检查点|花钱|费用)|(?:上限|检查点)[^\n]{0,24}批准|once approved",
                             f'要说明批准后就会有花钱上限：\n{owner}')


# ================= 三、路径先短写 =================
class ShortPaths(Base):
    def test_schedule_approval_first_screen_has_no_machine_absolute_paths(self):
        """同事建定时任务，读范围里有机器内的绝对路径：主人审批文字的首屏不露绝对路径（详情段里可以有），还说得出读的是哪儿；同事的回执也不露。"""
        read = f"{self.e.work}/proj {self.e.repo}/docs"
        owner, mate = self.coworker_says(SCHED.format(repo=self.e.repo, read=read))
        self.assertRegex(owner, r"范围|scope", f'夹具：主人私聊要收到带范围的审批文字：\n{owner}')
        first = main_part(owner)
        with self.subTest(看='首屏不含绝对路径'):
            for p in (str(self.e.work), str(self.e.repo), str(self.e.inst)):
                self.assertNotIn(p, first, f'审批首屏不该出现机器内的绝对路径 {p}：\n{owner}')
                self.assertNotIn(p, mate, f'同事的回执不该出现机器内的绝对路径 {p}：\n{mate}')
        with self.subTest(看='还说得出读的是哪儿'):
            self.assertRegex(first, r"proj", f'短写要能看出读的是哪个目录：\n{owner}')

    def test_coworker_dispatch_snapshot_and_perms_have_no_machine_absolute_paths(self):
        """同事私聊派活：主人收到的审批快照和 /perms 首屏都不含仓库的绝对路径，只给短写。"""
        owner, mate = self.coworker_says(f"我这么派。\n\n[派活]\n仓库: {self.e.repo}\n标题: 同事派的活\n角色: 开发\n任务书:\n照做")
        self.assertIn('同事派的活', owner, f'夹具：主人私聊要收到审批快照：\n{owner}')
        for where, text in (('审批快照', main_part(owner)), ('/perms', main_part(self.say('/perms'))), ('同事的回执', mate)):
            with self.subTest(面=where):
                self.assertNotIn(str(self.e.repo), text, f'{where} 不该出现仓库的绝对路径：\n{text}')
                self.assertNotIn(str(self.e.work), text, f'{where} 不该出现工作目录的绝对路径：\n{text}')
        with self.subTest(面='审批快照', 看='还说得出是哪个仓库'):
            self.assertRegex(main_part(owner), r"proj", f'审批快照要能看出是哪个仓库：\n{owner}')

    def test_private_repo_still_shows_as_private_path(self):
        """私密目录里的仓库：主人私聊 /task info 的仓库一栏写“私密路径”，短写不把目录的绝对路径露出来。"""
        hidden = self.e.work / 'secret' / 'hidden'
        git_repo(hidden, self.e.base / 'hidden.git')
        job = self.e.task(title='私密仓库里的活', repo=str(hidden))
        out = self.say(f"/task info {self.ref(job)}")
        self.assertIn('私密路径', out, f'私密目录要写成“私密路径”：\n{out}')
        for path in (str(hidden), str(self.e.work / 'secret')):
            self.assertNotIn(path, out, f'不该露出私密目录的绝对路径：\n{out}')


# ================= 四、审批执行失败 =================
class ApprovalFailure(Base):
    def setUp(self):
        super().setUp()
        (self.e.inst / 'actions').mkdir(exist_ok=True)
        (self.e.inst / 'actions' / 'post.json').write_text(json.dumps(
            {'script': 'echo "POSTED $ACT_TEXT" >> posted.txt', 'params': {'text': r'[\s\S]{1,50}'}, 'category': '对外'}), encoding='utf-8')
        p = self.e.inst / 'state' / 'members.json'
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps({'members': {'Max': {'name': 'Max', 'status': 'active', 'agent': 'claude', 'project': '', 'repo': '', 'session': '接着',
                                                  'perms': {'actions': ['post']}, 'approved': {'actions': ['post'], 'agent': 'claude', 'by': '测试', 'at': 1}}},
                                 'approvals': [], 'seq': 0}, ensure_ascii=False), encoding='utf-8')
        tk = self.t._me()
        job = self.e.task(owner=True, member='Max', thing='主线')
        ok, msg = self.b.acts.request(tk, 'post', {'text': 'a'}, self.t.dl.task_sender(tk, job))
        m = re.search(r"p\d+", msg or '')
        self.assertIsNotNone(m, f'夹具：成员要交得出权限请求：{msg}')
        self.pid = m.group(0)

    def posted(self):
        f = self.e.inst / 'posted.txt'
        return f.read_text(encoding='utf-8').splitlines() if f.exists() else []

    def test_allow_when_executor_throws_gives_result_why_next_step_and_no_double_run(self):
        """执行器抛错：/allow pN 的回执不带异常类名，写明结果、为什么、pN 还能不能再批、下一步发什么；再批一次只执行一次。"""
        calls, real = [], self.b.perm_execs

        class DiskLockedError(Exception):
            pass

        def execs():
            d, run = real(), real()['act']
            def act(tk, x, yes, why):
                calls.append(1)
                if len(calls) == 1: raise DiskLockedError()   # 第一次：执行器抛错，什么都没办
                return run(tk, x, yes, why)
            d['act'] = act
            return d
        self.b.perm_execs = execs

        out = self.say(f"/allow {self.pid}")
        with self.subTest(看='不带异常类名'):
            self.assertNotIn('DiskLockedError', out, f'回执不该带 Python 异常类名：\n{out}')
            self.assertNotRegex(out, EXC_NAME, f'回执不该带 Python 异常类名：\n{out}')
        with self.subTest(看='结果'):
            self.assertRegex(out, RESULT_WORDS, f'要说清这件事办没办成：\n{out}')
        with self.subTest(看='为什么'):
            self.assertRegex(out, WHY_WORDS, f'要说清为什么没办成：\n{out}')
        with self.subTest(看='还能不能再批'):
            self.assertIn(self.pid, out, f'要点名是哪条请求：\n{out}')
            self.assertRegex(out, STILL_OPEN, f'要说清 {self.pid} 现在还能不能再批：\n{out}')
        with self.subTest(看='下一步发什么'):
            self.assertRegex(out, r"/(?:allow|always|deny)\s+" + self.pid + r"(?![0-9])", f'要给出下一步照着发的命令（/allow {self.pid}）：\n{out}')
        with self.subTest(看='异常细节进日志'):
            self.assertTrue(any('DiskLockedError' in json.dumps(d, ensure_ascii=False) for d in self.e.decisions()), '异常类名和细节要记进决策日志')
        with self.subTest(看='再批一次只执行一次'):
            self.say(f"/allow {self.pid}")
            self.assertEqual(self.posted(), ['POSTED a'], '修好以后再批一次，动作执行一次')
            self.say(f"/allow {self.pid}")
            self.assertEqual(self.posted(), ['POSTED a'], '重复批不重复执行')
            self.assertEqual(len(calls), 2, f'执行器只该在失败那次和再批那次被调用：{len(calls)}')


# ================= 五、升级回执 =================
class UpgradeOutcome(Base):
    def unit_state(self, detail, **kw):
        """升级单元写下的最终状态（state/upgrade.json），起点是主人私聊里的那句话；跑一拍，返回主人收到的回执。"""
        s = dict(origin={'channel': 'feishu', 'chat_id': 'oc_p', 'message_id': 'om_up', 'sender_id': OWNER},
                 requested=time.time(), updated=time.time(), detail=detail, **kw)
        self.b.save(self.b.UPGRADE_FILE, s)
        n = len(self.e.sent)
        self.b.upgrade_tick()
        self.e.drain()
        out = [x[2] for x in self.e.sent[n:] if x[0] == 'reply' and isinstance(x[2], str)]
        self.assertTrue(out, f'升级结束后要告诉主人结果：{detail!r}')
        return '\n'.join(out)

    def assert_owner_story(self, where, text, running, rolled):
        """一处升级回执：不带异常类名，写清现在跑的版本、回没回滚、下一步做什么。"""
        with self.subTest(面=where, 看='不带异常类名'):
            self.assertNotRegex(text, EXC_NAME, f'升级回执不该带 Python 异常类名：\n{text}')
        with self.subTest(面=where, 看='现在跑的是哪个版本'):
            self.assertIn(running, text, f'要写清现在还在跑的版本 {running}：\n{text}')
        with self.subTest(面=where, 看='回滚了没有'):
            self.assertRegex(text, ROLLED if rolled else NOT_ROLLED, f'要说清{"已经回滚" if rolled else "没有回滚、服务没动"}：\n{text}')
        with self.subTest(面=where, 看='下一步做什么'):
            self.assertTrue(steps(text), f'要给主人下一步具体能发的命令，不能只让人看日志、上机器看：\n{text}')

    def test_upgrade_unit_did_not_start(self):
        """主人私聊 /upgrade，升级单元没起来：回执不带异常类名，写明现在还在跑哪个版本、没回滚、下一步发什么。"""
        f = self.e.bin / 'systemd-run'
        f.write_text('#!/usr/bin/env python3\nimport sys\nsys.stderr.write("Failed to start transient service: RuntimeError: nope\\n"); sys.exit(1)\n', encoding='utf-8')
        f.chmod(0o755)
        running = self.b.META.get('version')
        self.assertTrue(running, '夹具：实例要记得自己现在的版本号')
        out = self.say('/upgrade')
        self.assertRegex(out, r"升级|upgrade", f'夹具：/upgrade 要有回执：\n{out}')
        self.assertNotIn(str(self.e.inst), out, f'回执不该露实例内部路径：\n{out}')
        self.assert_owner_story('单元没起来', out, running, rolled=False)

    def test_failed_and_rolled_back_reports_state_and_different_next_steps(self):
        """升级没成的三种收尾：单元报错、回到旧版且旧版可用、回到旧版但旧版也没起来。回执不带异常类名，写清现在的版本和回没回滚；
        后两种的下一步不能相同，都不能只让人上机器看。"""
        running = self.b.META.get('version')
        self.assertTrue(running, '夹具：实例要记得自己现在的版本号')
        failed = self.unit_state("KeyError: 'source'", status='failed', **{'from': running, 'to': '9.9.9'})
        back_ok = self.unit_state('新版本起不来，已回到原来的版本。\n' + '服务日志的一行\n' * 3, status='rolled_back', **{'from': running, 'to': '9.9.9'})
        back_down = self.unit_state('新版本起不来，已回到原来的版本。\n' + '服务日志的一行\n' * 3 + '\n旧版本也没确认起来，请上机器看。',
                                    status='rolled_back', **{'from': running, 'to': '9.9.9'})
        self.assert_owner_story('单元报错', failed, running, rolled=False)
        self.assert_owner_story('回到旧版、旧版可用', back_ok, running, rolled=True)
        self.assert_owner_story('回到旧版、旧版也没起来', back_down, running, rolled=True)
        with self.subTest(看='两种回滚状态的下一步不同'):
            self.assertNotEqual(steps(back_ok), steps(back_down), f'旧版可用和旧版也没起来，下一步不能相同：\n{back_ok}\n----\n{back_down}')


if __name__ == '__main__':
    unittest.main()
