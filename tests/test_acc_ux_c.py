"""体验批 C 的盲验收：任务视图和详情说人话。

约定 5 条：/tasks 把交付任务和成员对话轮分开，对话轮单列“在对话的成员”（谁、和谁、多久前），不说“在干”；
/task 找不到时说清找的是哪个写法、列最近 5 个相近任务并给 /tasks 这个下一步；未开工的任务不显示分支名那一行；
终端接手在主人私聊里只给一条真能在 bash 里跑的接手命令（可带真实路径，session id 只为续接出现）；同事和群里不给命令，只说主人能在私聊里拿；
/why 先一句结论，再给能做的事，内部算术放进折叠详情，去掉重复词。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 IM，不连任何真服务）；主人私聊、同事私聊、群里发 /tasks、/task、/why 都走 bridge.dispatch；
        终端接手的解析入口走实例里的 tasks.py 子进程
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写、不看实现；断言写意思，不抠整句措辞；内容全是虚构的

假设的入口：
1. 终端接手的服务解析入口按约定里的例子假定为 `python3 <实例>/tasks.py attach 短名#N`：只读解析；在机器人会话里调用、
   服务核过是主人私聊时退出码 0，输出里给得出工作树和会话信息；它不启动 claude，不改任务状态。同事会话（即使自设
   FCB_OWNER/FCB_PRIVATE）、群里、脱离会话的终端调用都返回非 0，不输出路径和 session id。
2. IM 里的“折叠详情”不限定实现写法：`<details>`、`【详情】`、`详情：`、“完整路径”、“内部算术”这类分节标记后面的内容按折叠部分算；
   折叠部分以前的内容按首屏算。
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases  # noqa: E402
from test_accept_flow import Inst, MATE, OWNER  # noqa: E402

TIME_AGO = re.compile(r"刚刚|刚才|不到\s*1\s*分钟|\d+\s*分钟(?:前)?|\d+\s*小时(?:前)?|\d+\s*天(?:前)?|just\s+now|minute|hour|day|ago", re.I)
BRANCH_LINE = re.compile(r"^\s*(?:分支|branch)\b", re.I)
HANDOFF_HEAD = re.compile(r"^\s*(?:终端接手|terminal handoff)\s*[:：]", re.I)
DETAIL_PATTERNS = [
    re.compile(r"<details\b", re.I),
    re.compile(r"\[details\]", re.I),
    re.compile(r"(?:^|\n)\s*[▸▾▼>【\[（(·-]*\s*(?:折叠详情|详情|细节|详细|完整路径|内部算术|计算过程)\s*[】\]）)]*\s*[:：]"),
    re.compile(r"(?:^|\n)\s*details\s*[:：]", re.I),
]
ARITHMETIC = re.compile(r"可用\s*\d|预计剩|底线\s*\d|还会涨\s*\d|本拍已放行|memoryhigh|memorymax|\b\d+(?:\.\d+)?\s+[×*/+-]\s+\d+(?:\.\d+)?\b", re.I)


def main_part(text):
    """首屏部分：第一个折叠详情标记以前。"""
    cut = len(text)
    for pat in DETAIL_PATTERNS:
        m = pat.search(text)
        if m: cut = min(cut, m.start())
    return text[:cut]


def first_line(text):
    return next((l.strip() for l in text.splitlines() if l.strip()), "")


def handoff_part(text):
    """终端接手那一小段：标题行和后面两行（命令写在哪一行都行）。"""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if HANDOFF_HEAD.search(line): return "\n".join(lines[i:i + 3])
    return ""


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

    def delivery(self, title, owner=False, chat='oc_g', chat_type='group', **kw):
        """一件交付任务；默认从群里的同事视角造，方便群里和同事私聊看。"""
        return self.e.task(owner=owner, title=title, chat=chat, chat_type=chat_type, **kw)

    def conversation(self, owner=False, chat='oc_g', chat_type='group', minutes=5, title='问登录页报错'):
        """一轮成员对话：负责人正在和发消息的人说话。返回任务记录（只用来造场景和取编号）。"""
        x = self.e.task(owner=owner, title=title, chat=chat, chat_type=chat_type, status='running',
                        started=time.time() - minutes * 60, launched=time.time(), member='负责人', thing='主线')
        self.t.update(x['id'], _force=True, chat=x['origin']['key'])
        return self.t.load(x['id'])

    def ref(self, t):
        return self.t.ref(t)

    def lines_with(self, text, needle):
        return [l for l in text.splitlines() if needle in l]


class TasksAndTaskView(Base):
    """约定 1、2、3：/tasks 和 /task 怎么说。"""

    def test_group_tasks_separates_delivery_and_member_conversations(self):
        """群里 /tasks：交付任务在上；成员对话轮单列“在对话的成员”，写谁、和谁、多久前，不说“在干”。"""
        job = self.delivery('修登录页', status='running', started=time.time() - 300, launched=time.time(), thing='交付一件事')
        chat = self.conversation()
        out = self.say('/tasks', sender=MATE, chat='oc_g', chat_type='group')

        self.assertIn('交付任务', out, f'/tasks 要有交付任务这一区：\n{out}')
        m = re.search(r"在对话的成员", out)
        self.assertTrue(m, f'成员对话轮要单列一组“在对话的成员”：\n{out}')
        self.assertLess(out.index('交付任务'), m.start(), f'交付任务要在成员对话这一组上面：\n{out}')

        job_ref, chat_ref = self.ref(job), self.ref(chat)
        self.assertLess(out.index(job_ref), m.start(), f'交付任务 {job_ref} 要列在上面的交付任务区：\n{out}')
        chat_section = out[m.start():]
        rows = self.lines_with(chat_section, chat_ref)
        self.assertEqual(len(rows), 1, f'这轮成员对话 {chat_ref} 要在“在对话的成员”里出现一次：\n{out}')
        row = rows[0]
        with self.subTest(看='谁'):
            self.assertIn('负责人', row, f'成员对话这一行要写谁在对话：\n{row}')
        with self.subTest(看='和谁'):
            self.assertIn('同事甲', row, f'成员对话这一行要写和谁对话：\n{row}')
        with self.subTest(看='多久前'):
            self.assertRegex(row, TIME_AGO, f'成员对话这一行要写多久前：\n{row}')
        with self.subTest(看='不说在干'):
            self.assertNotIn('在干', row, f'成员对话轮不说“在干”：\n{row}')
            self.assertNotIn('在干', chat_section, f'“在对话的成员”这一组不说“在干”：\n{chat_section}')
        self.assertNotRegex(row, r'bot/', f'成员对话这一行不显示交付任务的分支：\n{row}')

    def test_task_view_of_member_conversation_says_it_is_not_delivery(self):
        """同事私聊 /task 看一轮成员对话：标明这是对话，不是交付任务。"""
        chat = self.conversation(chat='oc_m', chat_type='p2p')
        out = self.say(f'/task {self.ref(chat)}', sender=MATE, chat='oc_m', chat_type='p2p')
        head = '\n'.join(out.splitlines()[:2])
        self.assertIn('成员对话', head, f'/task 开头要写明这是成员对话：\n{out}')
        self.assertIn('不是交付任务', head, f'/task 开头要写明这不是交付任务：\n{out}')

    def test_task_not_found_lists_five_similar_tasks_and_next_step(self):
        """同事私聊 /task 找不到：说清找的是哪个写法，列最近 5 个相近任务（短名#N 和一句标题），并给 /tasks 看全部。"""
        titles = ['修登录页按钮', '修登录页样式', '修登录页报错', '补登录页测试', '改登录页文案', '收尾登录页']
        made = [self.delivery(t, chat='oc_m', chat_type='p2p', status='approved', turn=0, thing=f'登录页{i}') for i, t in enumerate(titles)]
        typed = 'proj#99'
        out = self.say(f'/task {typed}', sender=MATE, chat='oc_m', chat_type='p2p')

        self.assertIn(typed, out, f'找不到时要说清找的是哪个写法：\n{out}')
        self.assertRegex(out, r'找不到|没找到|没有这个任务|not found', f'要明说没找到：\n{out}')
        self.assertIn('/tasks', out, f'要告诉对方下一步可以发 /tasks 看全部：\n{out}')

        refs = []
        for m in re.finditer(r"proj#(\d+)", out):
            r = 'proj#' + m.group(1)
            if r != typed and r not in refs: refs.append(r)
        self.assertEqual(len(refs), 5, f'要列最近 5 个相近任务；少了帮不上忙，多了刷屏：\n{out}')
        by_ref = {self.ref(t): t['title'] for t in made}
        for r in refs:
            rows = self.lines_with(out, r)
            self.assertTrue(any(by_ref.get(r, '') in line for line in rows), f'相近任务 {r} 要带一句标题：\n{out}')

    def test_unstarted_task_hides_branch_line_until_it_starts(self):
        """未开工的任务不显示分支名那一行，也不把“还没开工”当分支名；开工后才显示分支。"""
        t = self.delivery('没开工的交付', owner=True, chat='oc_p', chat_type='p2p', status='approved', turn=0)
        ref = self.ref(t)
        for cmd in (f'/task {ref}', f'/task info {ref}'):
            with self.subTest(cmd=cmd):
                out = self.say(cmd)
                rows = [l for l in out.splitlines() if BRANCH_LINE.search(l)]
                self.assertEqual(rows, [], f'没开工时不该有分支名那一行：\n{out}')
                self.assertNotRegex(out, r'分支[^\n]*(?:还没开工|not started|unstarted)', f'“还没开工”不能当分支名：\n{out}')

        self.t.update(t['id'], status='running', started=time.time(), launched=time.time(), session_started=True)
        out = self.say(f'/task {ref}')
        rows = [l for l in out.splitlines() if BRANCH_LINE.search(l)]
        self.assertTrue(any(t['branch'] in l for l in rows), f'开工后要显示真正的分支名：\n{out}')


class TerminalHandoff(Base):
    """约定 4：终端接手。"""

    def handoff_task(self, owner=True, chat='oc_p', chat_type='p2p', make=False):
        """一件已经开始、能接手的活。make 为真时连工作树也造出来。"""
        t = self.delivery('终端接手的活', owner=owner, chat=chat, chat_type=chat_type,
                          status='running', started=time.time() - 120, launched=time.time())
        up = {'session_started': True}
        if make: up['base'] = self.t.make_worktree(t)
        self.t.update(t['id'], **up)
        return self.t.load(t['id'])

    def start_ident(self):
        """开身份套接字：tasks.py attach 是不是在机器人会话里由服务核。"""
        srv = self.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith('linux') else None, srv.close()))

    def attach_in_robot_chat(self, ref, sender=OWNER, chat='oc_p', chat_type='p2p', **extra_env):
        """把 tasks.py attach 当成机器人这一轮里的 Bash 调用跑（假 Claude 真的起子进程）；返回子进程结果。"""
        got = []

        def respond(prompt, stream_env, cmd):
            tok = stream_env.get('FCB_BOX')
            self.assertTrue(tok, '机器人这一轮要有收件格标记，才像是在会话里调用')
            self.b.grant(os.getpid(), {'key': 'x', 'box': tok})
            self.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash',
                                                              'input': {'command': 'python3 tasks.py attach ' + ref}}]}})
            try:
                got.append(self.e.cli('attach', ref, **extra_env))
            finally:
                self.b.ungrant(os.getpid())
            return '看过'

        old = self.e.respond
        self.e.respond = respond
        try:
            self.say('给我接手命令', sender=sender, chat=chat, chat_type=chat_type)
        finally:
            self.e.respond = old
        self.assertEqual(len(got), 1, '机器人这一轮里应当真的调用一次 tasks.py attach')
        return got[0]

    def run_in_bash(self, cmd):
        """照字面在 bash 里跑接手命令；假 claude 记下当时的目录和参数，不交接任务状态。"""
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        env = self.e.clean_env(FAKE_STATE=state.name, FAKE_MODE='no-handback')
        r = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env, timeout=30)
        calls = sorted(Path(state.name).glob('call*.json'))
        call = json.loads(calls[0].read_text(encoding='utf-8')) if calls else {}
        return r, call

    def assert_handoff_command(self, out, t):
        """主人私聊里这一段只有一条可复制命令；这条命令真能进工作树、续上原会话。"""
        part = handoff_part(out)
        self.assertTrue(part, f'/task info 里要有终端接手这一段：\n{out}')
        cmds = re.findall(r'`([^`\n]+)`', part)
        self.assertEqual(len(cmds), 1, f'终端接手只给一条可复制的命令：\n{part}')
        cmd = cmds[0]
        with self.subTest(看='命令真能跑'):
            r, call = self.run_in_bash(cmd)
            self.assertEqual(r.returncode, 0, f'接手命令在 bash 里跑不该报错（假 claude 在 PATH 里）：\n{cmd}\n{r.stdout}{r.stderr}')
            self.assertNotRegex(r.stderr, r'syntax error|语法错误', f'接手命令不该有 shell 语法错：\n{cmd}\n{r.stderr}')
            self.assertTrue(call, f'接手命令要真的调到 claude：\n{cmd}\n{r.stdout}{r.stderr}')
            self.assertEqual(os.path.realpath(call.get('cwd') or ''), os.path.realpath(t['worktree']),
                             f'接手命令要进入任务工作树：\n{cmd}\n{call}')
            argv = call.get('argv') or []
            self.assertTrue(any(a == '--resume' or a.startswith('--resume=') for a in argv),
                            f'接手命令要续接原会话（--resume）：\n{cmd}\n{call}')
            self.assertTrue(any(t['session_id'] in a for a in argv),
                            f'主人私聊里的接手命令可以带原 session id，续接要靠它：\n{cmd}\n{call}')
        with self.subTest(看='不外露别的内部信息'):
            self.assertNotIn(str(self.e.inst), out, f'主人私聊可以给真实工作树路径，但不该露实例内部路径：\n{out}')
            self.assertNotRegex(out, r'\bFCB_[A-Z0-9_]+', f'IM 里不该露机器人内部环境变量：\n{out}')
            self.assertEqual(out.count(t['session_id']), cmd.count(t['session_id']),
                             f'session id 只该为这条接手命令出现，不该在别处再露一次：\n{out}')
        return cmd

    def assert_attach_refused(self, r, t):
        """attach 没给：非 0，路径和 session id 都不漏。"""
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, f'不是服务核过的主人私聊机器人会话，attach 不该给：\n{out}')
        self.assertNotIn(t['worktree'], out, f'attach 被拒时不该输出工作树路径：\n{out}')
        self.assertNotIn(str(self.e.inst), out, f'attach 被拒时不该输出实例路径：\n{out}')
        self.assertNotIn(t['session_id'], out, f'attach 被拒时不该输出 session id：\n{out}')

    def test_owner_private_task_info_has_one_runnable_command_and_attach_checks_the_robot_chat(self):
        """主人私聊 /task info：接手命令真能跑；tasks.py attach 只在服务核过的主人私聊机器人会话里给，同事、群、脱离会话的终端都拒。"""
        t = self.handoff_task(make=True)
        ref = self.ref(t)
        out = self.say(f'/task info {ref}')
        self.assert_handoff_command(out, t)

        self.start_ident()
        r = self.attach_in_robot_chat(ref)
        resolved = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, f'主人私聊机器人会话里的 tasks.py attach 要给接手命令：\n{resolved}')
        self.assertIn(t['worktree'], resolved, f'attach 要给得出工作树：\n{resolved}')
        self.assertIn(t['session_id'], resolved, f'attach 要给得出续接会话需要的信息：\n{resolved}')

        with self.subTest(看='同事会话自设主人环境也拒'):
            r = self.attach_in_robot_chat(ref, sender=MATE, chat='oc_m', FCB_OWNER='1', FCB_PRIVATE='1')
            self.assert_attach_refused(r, t)
        with self.subTest(看='群里机器人会话也拒'):
            r = self.attach_in_robot_chat(ref, sender=OWNER, chat='oc_g', chat_type='group')
            self.assert_attach_refused(r, t)
        for extra in ({}, {'FCB_OWNER': '1', 'FCB_PRIVATE': '1'}):
            with self.subTest(看='脱离会话的终端调用也拒', 环境=extra):
                self.assert_attach_refused(self.e.cli('attach', ref, **extra), t)

    def test_group_or_coworker_private_gets_no_handoff_command_or_secret(self):
        """同事私聊、群里（哪怕是主人在问）：不给接手命令，只说主人可以在私聊里拿；路径和 session id 都不出现。"""
        mate_task = self.handoff_task(owner=False, chat='oc_m', chat_type='p2p', make=True)
        outs = []
        outs.append(('同事私聊', mate_task, self.say(f'/task info {self.ref(mate_task)}', sender=MATE, chat='oc_m', chat_type='p2p')))

        group_task = self.handoff_task(owner=True, chat='oc_g', chat_type='group', make=True)
        outs.append(('群里主人问', group_task, self.say(f'/task info {self.ref(group_task)}', sender=OWNER, chat='oc_g', chat_type='group')))

        for where, t, out in outs:
            with self.subTest(看=where):
                part = handoff_part(out)
                self.assertTrue(part, f'{where}也要说明终端接手去哪里拿：\n{out}')
                self.assertIn('私聊', part, f'{where}只说主人可以在私聊里拿接手命令：\n{part}')
                self.assertRegex(part, r'小王|主人|你', f'{where}要点明是主人能拿，不给在场的人命令：\n{part}')
                self.assertRegex(part, r'拿|取|看|要|给', f'{where}要说清主人能在私聊里拿到：\n{part}')
                self.assertNotRegex(part, r'\bclaude\b|--resume|\battach\b|\bcd\s+',
                                    f'{where}不给任何终端接手命令：\n{part}')
                self.assertNotIn(t['worktree'], out, f'{where}不该出现工作树路径：\n{out}')
                self.assertNotIn(str(self.e.inst), out, f'{where}不该出现实例路径：\n{out}')
                self.assertNotIn(t['session_id'], out, f'{where}不该出现 session id：\n{out}')


class WhyView(Base):
    """约定 5：/why 先说人能懂的结论。"""

    def test_why_starts_with_conclusion_then_actions_and_hides_arithmetic_in_details(self):
        """群里主人 /why 一个因内存排队的任务：先一句“在等什么、预计何时轮到”，再给能做的事；内部算术不在首屏，重复行去掉。"""
        running = self.delivery('占内存的活', status='running', started=time.time() - 600, launched=time.time(), thing='第一件事')
        queued = self.delivery('排队的活', status='approved', turn=0, thing='第二件事')
        self.e.meminfo(8, 6)   # 没有前面那件就够内存；它被前面那件占着才不够。服务真走一拍后，排队的任务会记下“等内存”的决策
        self.e.tick()
        running_ref, queued_ref = self.ref(running), self.ref(queued)
        self.assertEqual(self.t.load(queued['id']).get('wait_why'), '等内存', '夹具：这个任务应当因为内存不够排队')

        out = self.say(f'/why {queued_ref}', sender=OWNER, chat='oc_g', chat_type='group')
        first = first_line(out)
        with self.subTest(看='先一句结论'):
            self.assertRegex(first, r'内存|资源|memory|resource', f'第一句要直接说在等什么：\n{out}')
            self.assertRegex(first, r"预计|估计|大概|约|expected|likely|说不准|不确定|无法预计|can't tell", f'第一句要说预计何时轮到；时间不可知时要明说说不准：\n{out}')
            self.assertRegex(first, r'轮到|开工|开始|跑完|释放|够用|turn|start|finish|enough', f'“预计何时轮到”要落到什么时候能开工：\n{out}')
        with self.subTest(看='再给能做的事'):
            rest = '\n'.join(out.splitlines()[1:])
            self.assertRegex(rest, r'能做|可以|选项|怎么办|you can|options?', f'结论后面要列能做的事：\n{out}')
            self.assertRegex(rest, re.escape('/task cancel ' + running_ref) + r'|取消[^\n。；;]*`?' + re.escape(running_ref)
                             + r'|换[^\n。；;]*(?:智能体|云端)|云端|降低[^\n。；;]*(?:内存|估计)|取消[^\n。；;]*别的任务',
                             f'能做的事要落到这个排队原因上（例如取消占资源的 {running_ref}、换云端或降低估计）：\n{out}')
        with self.subTest(看='内部算术放折叠详情'):
            self.assertNotRegex(main_part(out), ARITHMETIC, f'内存和估计的内部算术不该出现在首屏：\n{out}')
        with self.subTest(看='去掉重复'):
            rows = [re.sub(r'\s+', ' ', l.strip()) for l in out.splitlines() if l.strip()]
            self.assertEqual(len(rows), len(set(rows)), f'同一句话不该重复出现：\n{out}')
            self.assertNotRegex(first, r'(等待|排队|等内存)([：:，,\s]+)\1', f'开头不该叠重复词：\n{out}')


if __name__ == '__main__':
    unittest.main()
