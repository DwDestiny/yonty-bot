"""体验批 E 的盲验收：称呼、噪音、错误格式和术语说人话。

约定 7 条：IM 错误先说后果、再说原因和下一步，异常类名不进 IM，“请看日志”不能是唯一下一步；同事被 owner-only 拒绝时说“主人”这个角色、
不写主人姓名，并给下一步；群里拒绝这些命令用保护信息的中性措辞；第一次私聊的欢迎按实例现状给下一步，主控只回“收到”时不另发一条；
不认识的斜杠命令由服务当场回“没有这个命令”和 /help 或候选，不交给主控；/decide、/retro 默认先给结论和摘要，细节折叠或显式展开；
命令名不翻译，系统对象参数接受双语别名（英文实例不用输中文协议词）。

Input:  test_accept_flow.Inst 生成的临时实例（假 Claude、假 agy、假 IM，不连任何真服务）；主人私聊、同事私聊、群里发命令都走 bridge.dispatch，
        回执只看这一条之后发回会话的文字。ACP 那条借 test_acc_agy_acp 的假 agy。
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写、不看实现；断言写意思，不抠整句措辞；内容全是虚构的

假设的入口：
1. 造故障：约定要“service command 抛 TypeError、handoff 抛 KeyError、ACP 客户端抛 OSError”，从 IM 入口造不出来。测试只把实例里管这件事的一个函数换成会抛的
   （/status 的回执、/tasks 的回执、聊天一轮拼提示、主控回执里的转交办理），其余照真路径走；ACP 客户端抛 OSError 不用注入，
   把假 agy 换成起不来的可执行文件，让客户端在对端真起来之前就抛。
   这几个注入点的名字是假设；实现改名了只改 raising()，不算产品不过。
2. “下一步”：回执里出现一条别的斜杠命令（带参数的同一命令也算），或“请主人…/重发/再试/转告”这类交代；被拒的那条命令光秃秃地出现不算。
3. “首屏”照 UX 批 C：第一个折叠详情标记以前。
4. 欢迎那一轮，主控的回话由夹具的假主控给（缺省就是“收到”）。
"""
import json
import os
import re
import shutil
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases  # noqa: E402
from test_accept_flow import Inst, MATE, OWNER  # noqa: E402

EXC_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:Error|Exception)\b|\bTraceback\b|File \"[^\"]+\", line \d+")
OUTCOME = re.compile(r"没(?:办成|成|做成|查成|答成|转成|交成|转过去|交出去|执行|跑成|给成|换成|删成|停成|回)|未执行|已停下|已回滚|不成功|失败|出错|出岔子|出问题"
                     r"|could ?n[o']t|did ?n[o']t|failed|unable|went wrong|\berror\b|not (?:done|run|completed|sent|executed|delivered|forwarded)", re.I)
NO_SUCH = re.compile(r"没有这个命令|没有\s*`?/[\w-]+`?\s*(?:这[一条]|命令)|不认识|没有这条|不是命令|no (?:such )?command|unknown command|not a command", re.I)
NEXT = re.compile(r"(?<![\w`])/[A-Za-z][\w-]*(?:\s+[A-Za-z][\w#.-]*)?|请[^\n。；;]{0,16}(?:主人|管理员|重发|再发|再试|重试|稍后|转告|联系|告诉|核对)"
                  r"|重发|再发|再试|重试|稍后再|转告|联系|告诉|\bretry\b|resend|send (?:it |them )?again|try again|tell the owner|ask the owner|contact", re.I)
DETAIL_PATTERNS = [
    re.compile(r"<details\b", re.I),
    re.compile(r"\[details\]", re.I),
    re.compile(r"(?:^|\n)\s*[▸▾▼>【\[（(·-]*\s*(?:折叠详情|详情|细节|详细|完整路径|内部算术|计算过程)\s*[】\]）)]*\s*[:：]"),
    re.compile(r"(?:^|\n)\s*details\s*[:：]", re.I),
]
LOGS_ONLY = re.compile(r"[^\S\n]*(?:请看日志|请[^\n。]{0,6}看(?:一下)?日志|see the logs?|check the logs?)[^\S\n]*[。.]?", re.I)
LEAD_SUGGEST = re.compile(r"建(?:一个|个|好)?(?:项目)?负责人|先建|先给[^。\n]{0,12}建|/projects\s+init|(?:create|add|set up|assign) (?:a |an )?(?:project )?lead", re.I)
ADD_LEAD = re.compile(r"补(?:一个|个|上)?(?:项目)?负责人|(?:建|设|指定)[^\n。]{0,8}负责人|给[^。\n]{0,12}(?:建|配|指定)[^\n。]{0,8}负责人|/projects\s+init"
                      r"|(?:add|create|assign|set up|appoint|give)[^\n]{0,24}(?:project )?lead", re.I)
TALK_EXAMPLE = re.compile(r"(?:对|跟|和)[^\n。]{0,12}(?:负责人|成员)[^\n。]{0,16}(?:说|讲|问|派|交代)|(?:负责人|成员名|成员名字)[^\n：:]{0,8}[：:]"
                          r"|(?:tell|ask|talk to|message)[^\n]{0,24}(?:lead|member)|(?:lead|member)(?:-name| name)?\s*[：:]", re.I)
PROTECT = re.compile(r"可能包含|会包含|包含|may include|might include|contains?|include", re.I)
NUMBERS = re.compile(r"低于\s*[\d.]+|阈值|毫秒|\d+(?:\.\d+)?\s*美元|below\s*[\d.]+|threshold|\bms\b|USD")


def main_part(text):
    """首屏部分：第一个折叠详情标记以前。"""
    cut = len(text)
    for pat in DETAIL_PATTERNS:
        m = pat.search(text)
        if m: cut = min(cut, m.start())
    return text[:cut]


def first_line(text):
    return next((l.strip() for l in text.splitlines() if l.strip()), "")


def next_steps(text, typed=""):
    """回执里可执行的下一步（见假设 2）。typed 是对方发的那条命令：它自己光秃秃地出现不算。"""
    words = typed.split()
    skip = {w.lower() for w in (words[:1] + words[:2])} if words else set()
    return [m.group(0) for m in NEXT.finditer(text) if m.group(0).strip().lower() not in skip]


class Base(bases.ProductThreadsCase):
    """一个临时实例和它的 IM 入口。本身没有测试。lang 是实例语言。"""

    lang = 'zh'
    cfg_patch = None
    lead = True
    welcomed = True

    def setUp(self):
        super().setUp()
        patch = (lambda c: c.update(language=self.lang)) if self.lang != 'zh' else None
        if self.cfg_patch: patch = self.cfg_patch if not patch else (lambda c, a=patch, b=self.cfg_patch: (a(c), b(c)))
        self.e = Inst(self, cfg_patch=patch, lead=self.lead, welcomed=self.welcomed)
        self.b, self.t = self.e.b, self.e.t

    def say(self, text, sender=OWNER, chat='oc_p', chat_type='p2p'):
        """从 IM 真入口发一条；返回 (这一条之后发回会话的每条文字, 这一条有没有交给主控)。"""
        n, s = len(self.e.sent), len(self.e.streams)
        self.b.dispatch(self.e.ev(text, sender=sender, chat=chat, chat_type=chat_type))
        self.e.drain()
        outs = [x[2] for x in self.e.sent[n:] if x[0] == 'reply' and isinstance(x[2], str)]
        self.assertTrue(outs, f'{text} 没有回执')
        return outs, len(self.e.streams) > s

    def text(self, text, **kw):
        outs, _ = self.say(text, **kw)
        return '\n'.join(outs)

    def raising(self, name, exc):
        """把实例 bridge 模块上的 name 换成一调用就抛 exc 的函数；收尾还原。"""
        old = getattr(self.b, name, None)
        self.assertTrue(callable(old), f'假设的注入点 bridge.{name} 不在了：改名的话只改这里的注入点')
        def broken(*a, **k): raise exc
        setattr(self.b, name, broken)
        self.addCleanup(setattr, self.b, name, old)

    def refute(self, name, out, typed='', first=True):
        """一条错误回执按约定 1 核对：没有异常类名和堆栈，说了没办成什么，有“请看日志”之外的下一步。
        first：整条回执都是错误回执时第一句就得是后果；跟在主控回话后面补的那句（转交没成）只要求说了后果。"""
        with self.subTest(看='不露异常类名', 哪条=name):
            self.assertFalse(EXC_NAME.search(out), f'{name} 的回执不该出现异常类名或堆栈：\n{out}')
        with self.subTest(看='先说后果', 哪条=name):
            self.assertRegex(first_line(out) if first else out, OUTCOME.pattern, f'{name} 的回执要先说没办成什么：\n{out}')
        with self.subTest(看='下一步不止看日志', 哪条=name):
            self.assertTrue(next_steps(out, typed), f'{name} 的回执要给一个能做的下一步，不能只叫人看日志：\n{out}')
            self.assertTrue(next_steps(LOGS_ONLY.sub('', out), typed), f'去掉“请看日志”以后要还剩一个下一步：\n{out}')


class ErrorFormat(Base):
    """约定 1：结果 + 为什么 + 下一步，异常类名不进 IM。"""

    def test_service_command_crash_reads_as_outcome_then_next_step(self):
        """主人发 /status、同事发 /tasks，服务这一步抛 TypeError：两边看到的都不含异常类名，先说没办成，并给看日志之外的下一步。"""
        self.raising('status_text', TypeError('boom-status'))
        self.refute('/status', self.text('/status'), '/status')
        self.raising('tasks_text', TypeError('boom-tasks'))
        self.refute('/tasks', self.text('/tasks', sender=MATE, chat='oc_m'), '/tasks')

    def test_chat_turn_crash_reads_as_outcome_then_next_step(self):
        """主人私聊、同事私聊各聊一轮，这一轮中途抛 TypeError：回执不含异常类名，先说已停下，并给下一步。"""
        self.raising('build_prompt', TypeError('boom-turn'))
        for who, kw in (('主人', {}), ('同事', dict(sender=MATE, chat='oc_m'))):
            out = self.text('帮我看下登录页', **kw)
            self.refute(f'聊天一轮（{who}）', out)

    def test_quota_switch_crash_names_no_exception_and_gives_next_step(self):
        """额度暂停时 /quota zcode 换智能体，更换这一步抛 KeyError：回执不含异常类名，说清没换成并给下一步。"""
        self.t.fsio.write_json(self.t.PAUSE, {'on': True, 'until': time.time() + 3600, 'keys': ['five_hour']}, 1)
        task = self.e.task(status='approved')
        ref = self.t.ref(task)
        old = self.t.to_agent
        def broken(tid, name='zcode'): raise KeyError('boom-quota')
        self.t.to_agent = broken
        self.addCleanup(setattr, self.t, 'to_agent', old)
        out = self.text(f'/quota zcode {ref}')
        self.refute('/quota zcode', out, f'/quota zcode {ref}')

    def test_usage_agent_cli_missing_names_no_exception_and_gives_next_step(self):
        """/usage 查 agy 额度，agy 程序不存在：回执不含 FileNotFoundError，说清没查成并给下一步。"""
        self.t.T.setdefault('agents', {})['agy'] = {'bin': '/nonexistent/agy', 'model': 'gemini-test'}
        out = self.text('/usage')
        self.refute('/usage agy', out, '/usage', first=False)

    def test_handoff_crash_says_not_handed_and_next_step(self):
        """主控回话里要转交，转交办理抛 KeyError：主人看到的是没转成和下一步，不是异常类名，也不只是叫看日志。"""
        self.raising('handover', KeyError('project'))
        self.e.respond = lambda prompt, env, cmd: '好，这就转给负责人。'
        out = self.text('把这个转给负责人看看')
        self.refute('转交', out, first=False)

    def test_acp_client_crash_names_no_exception_and_gives_next_step(self):
        """主控换成 agy（走 ACP）后对端起不来，ACP 客户端抛 OSError：主人看到的回执不含异常类名、JSON-RPC 原文和内部路径，先说这一轮没跑成，并给下一步。"""
        import test_acc_agy_acp as AA   # 假 agy：按 JSON-RPC 应答的 ACP 对端
        fdir = Path(tempfile.mkdtemp(prefix='yb-uxe-agy-'))
        self.addCleanup(self.kill_started, fdir)
        self.addCleanup(shutil.rmtree, fdir, True)
        fake = fdir / 'agy'
        fake.write_text(f'#!{sys.executable}\n' + AA.FAKE.replace('__DIR__', repr(str(fdir))), encoding='utf-8')
        fake.chmod(0o755)
        self.t.T.setdefault('agents', {})['agy'] = dict(self.t.T.get('agents', {}).get('agy') or {}, model=AA.AGY_MODEL, bin=str(fake))
        self.b.stream_claude = self.e.real_stream
        self.b.CLAUDE_TIMEOUT = 20
        self.assertRegex(self.text('/model 主控 agy'), r'下一轮生效|next turn')
        # 对端起不来：假 agy 换成一个有执行位、但解释器不存在的脚本。ACP 客户端起它的时候抛 OSError（FileNotFoundError 是它的一种），
        # 走的是真路径，不靠替换服务里的函数
        fake.write_text('#!/nonexistent-uxe-interp/python3\n', encoding='utf-8')
        fake.chmod(0o755)
        out = self.text('PROMPT-ACP-ONE')
        self.refute('ACP 一轮', out)
        self.assertNotRegex(out, r'jsonrpc|session/(?:prompt|update|new)|"id"\s*:|nonexistent-uxe-interp', f'ACP 出错的回执不该带协议原文和内部路径：\n{out}')
        self.assertNotIn('ACP-REPLY', out, f'这一轮没跑成，不该还有对端的回话：\n{out}')

    def kill_started(self, fdir):
        """只结束这个测试自己起的假 agy（命令行里带着它的目录）；按号结束，不按名字。"""
        for p in Path('/proc').iterdir():
            if not p.name.isdigit() or int(p.name) == os.getpid(): continue
            try:
                if str(fdir).encode() in (p / 'cmdline').read_bytes(): os.kill(int(p.name), signal.SIGKILL)
            except OSError: pass


class OwnerOnlyAddressing(Base):
    """约定 2：按受众称呼主人，owner-only 拒绝不暴露主人名字。"""

    def test_coworker_refusal_names_the_role_and_offers_a_next_step(self):
        """同事私聊、同事在群里发 owner-only 的命令：回执不出现主人姓名，说“主人”这个角色，并给一个下一步。"""
        mine = self.e.task(owner=False, chat='oc_m', chat_type='p2p', status='done', finished=time.time())
        ref = self.t.ref(mine)
        cmds = ['/model', '/status', '/team', '/usage', '/agents', '/persona', '/upgrade', '/stop', '/resume', '/member rename a b',
                f'/task clean {ref}', f'/approve {ref}']
        for where, kw in (('同事私聊', dict(sender=MATE, chat='oc_m')), ('群里', dict(sender=MATE, chat='oc_g', chat_type='group'))):
            for cmd in cmds:
                if where == '群里' and cmd not in ('/model', '/status', '/team'): continue
                with self.subTest(哪儿=where, 命令=cmd):
                    out = self.text(cmd, **kw)
                    self.assertNotIn(self.b.OWNER_NAME, out, f'对同事不要写主人的名字：\n{out}')
                    self.assertRegex(out, r'主人|owner', f'要用“主人”这个角色称呼：\n{out}')
                    self.assertNotIn('私下的活', out)
                    self.assertTrue(next_steps(out, cmd), f'拒绝要带一个下一步（请主人办、转告，或用同事能用的命令）：\n{out}')

    def test_handoff_and_answer_notes_name_the_owner_role_not_the_owner_name(self):
        """转交失败说明、同事会话里“只认谁答复”的提示：都不写主人姓名，只写“主人”这个角色。"""
        rec = self.b.team.rec_line({'op': 'handoff', 'to': '负责人'})
        out = self.b.handover(dict(self.e.ev('', chat='oc_m', sender=MATE), message_id='', content=''), rec)
        self.assertNotIn(self.b.OWNER_NAME, out, f'转交说明不写主人姓名：\n{out}')
        self.assertIn('主人', out, f'转交说明要写“主人”这个角色：\n{out}')
        task = self.e.task(owner=False, chat='oc_m', chat_type='p2p')
        t = self.t.load(task['id'])
        req = {'need': True, 'q': 1, 'from': {'ref': 'x1', 'task': task['id']}, 'kind': '授权', 'to': {'to': '派活人'}}
        hint = self.b.how_to_answer(req, t, 'feishu')
        self.assertNotIn(self.b.OWNER_NAME, hint, f'同事看到的答复提示不写主人姓名：\n{hint}')
        self.assertIn('主人', hint, f'同事看到的答复提示写“主人”这个角色：\n{hint}')

    def test_owner_private_waits_on_the_owner_with_you(self):
        """主人私聊看一件等自己批准的活：说“等你”，不出现第三人称的主人姓名。"""
        waiting = self.e.task(title='等批准的活', status='pending', turn=0)
        ref = self.t.ref(waiting)
        for cmd in (f'/task {ref}', f'{ref} 怎么样了'):
            with self.subTest(命令=cmd):
                out = self.text(cmd)
                self.assertNotIn(self.b.OWNER_NAME, out, f'主人本人看自己的事不写第三人称姓名：\n{out}')
                self.assertNotRegex(out, r'(?:等|找|由|告诉)[^\n]{0,6}(?:' + re.escape(self.b.OWNER_NAME) + ')', out)
                if cmd.startswith(ref):
                    self.assertRegex(out, r'你', f'等的是主人本人，要说“你”：\n{out}')
                    self.assertRegex(out, r'等[^\n]{0,12}批|waiting[^\n]{0,24}approv', f'要说清它在等主人批准：\n{out}')


class GroupPrivacy(Base):
    """约定 3：群聊隐私拒绝改成保护性措辞。"""

    def test_group_refusal_is_about_protecting_information(self):
        """主人在群里发 /status、/members、/projects、/todo：不说“你私下的活”，说可能包含任务和权限细节、请移步私聊。"""
        for cmd in ('/status', '/members', '/projects', '/todo'):
            with self.subTest(命令=cmd):
                out = self.text(cmd, chat='oc_g', chat_type='group')
                self.assertNotRegex(out, r'私下的活|私下|private work|your private', f'群里不用指责或窥探感的说法：\n{out}')
                self.assertRegex(out, PROTECT.pattern, f'要说是为了保护信息（可能包含…）：\n{out}')
                self.assertRegex(out, r'群|group', f'要点明是怕发到群里：\n{out}')
                self.assertRegex(out, r'私聊|private chat|\bDM\b', f'要请对方移步私聊：\n{out}')


class Welcome(Base):
    """约定 4：欢迎按现状给下一步，首条消息不刷空泛回执。"""

    welcomed = False

    def first_private(self, text='你好'):
        outs, _ = self.say(text)
        return outs

    def welcome_of(self, outs):
        hit = [x for x in outs if re.search(r'就位|ready', x)]
        self.assertEqual(len(hit), 1, f'第一次私聊要正好发一条欢迎：\n{outs}')
        return hit[0]

    def test_welcome_with_a_lead_points_at_talking_to_the_lead(self):
        """已有项目和负责人时第一次私聊：欢迎不再建议先建负责人，给直接对负责人说的例子。"""
        text = self.welcome_of(self.first_private())
        self.assertNotRegex(text, LEAD_SUGGEST.pattern, f'已经有负责人了，不要再建议先建负责人：\n{text}')
        self.assertRegex(text, TALK_EXAMPLE.pattern, f'要给一个直接对负责人说话的例子：\n{text}')

    def without_lead(self):
        """换一个没种负责人的实例。底座默认给项目种了在岗负责人，种上以后没有公开入口能去掉（主负责人不能退场，主负责人只有“指定”没有“取消”），
        要“没有负责人”的起步状态只能照底座的办法另起一个（lead=False）。"""
        self.e = Inst(self, lead=False, welcomed=self.welcomed)
        self.b, self.t = self.e.b, self.e.t

    def test_welcome_without_a_project_suggests_creating_a_lead(self):
        """一个项目都没有时第一次私聊：欢迎建议先建项目负责人。"""
        self.without_lead()
        text = self.welcome_of(self.first_private())
        self.assertRegex(text, LEAD_SUGGEST.pattern, f'没有项目时要建议先建负责人：\n{text}')

    def test_welcome_with_a_project_but_no_lead_suggests_adding_one(self):
        """有项目但没有负责人时第一次私聊：欢迎建议给这个项目补负责人。"""
        self.without_lead()
        self.e.task(title='早就派过的活', status='done', finished=time.time())
        text = self.welcome_of(self.first_private())
        self.assertRegex(text, ADD_LEAD.pattern, f'有项目缺负责人时要建议补上：\n{text}')

    def test_bare_ack_from_the_controller_is_not_sent_after_the_welcome(self):
        """欢迎那一轮主控只回“收到”：主人只收到一条欢迎，不再收到第二条“收到”。"""
        self.e.respond = lambda prompt, env, cmd: '收到'
        outs = self.first_private('在吗')
        self.welcome_of(outs)
        self.assertEqual(len(outs), 1, f'主控只回了“收到”这种没信息量的话，不要再单独发一条：\n{outs}')
        for bare in ('收到', '好的', 'OK', '好的。'):
            self.assertNotIn(bare, [x.strip() for x in outs], f'不单独发空泛回执：\n{outs}')


class UnknownSlash(Base):
    """约定 5：未识别斜杠命令当场说明，不伪装成普通消息。"""

    def test_unknown_command_is_answered_by_the_service_for_everyone(self):
        """主人、同事分别发 /foobar：都收到服务级的“没有这个命令”和一个下一步；不交给主控。"""
        for who, kw in (('主人', {}), ('同事', dict(sender=MATE, chat='oc_m'))):
            with self.subTest(谁=who):
                out, streamed = self.say('/foobar', **kw)
                text = '\n'.join(out)
                self.assertRegex(text, NO_SUCH.pattern, f'服务要直接回“没有这个命令”：\n{text}')
                self.assertNotIn('/foobar', [x.strip() for x in out], f'不能只把原话当普通消息回出来：\n{text}')
                self.assertTrue('/help' in text or re.search(r"`/[\w-]+`", re.sub(r'`?/foobar`?', '', text)),
                                f'要给 /help 或相近的候选：\n{text}')
                self.assertFalse(streamed, f'不认识的命令不该照常交给主控：\n{text}')
                self.assertNotRegex(text, r"(?m)^\s*(?:收到|好的|OK)\s*$", f'不能只回一句“收到”：\n{text}')

    def test_paths_and_long_text_after_a_slash_word_go_to_the_controller(self):
        """/tmp 这类路径开头、斜杠词后面接着正文，都不是命令：照常交给主控；短参数样的未知命令仍由服务当场说明。"""
        for text in ('/tmp 下面那个日志删了吧', '/home/alice/x 看一下为什么变大', '/foobar 请把这个下面的日志删掉，先看看有没有报错再处理', '/foobar please delete the log file after checking it carefully'):
            with self.subTest(话=text):
                out, streamed = self.say(text)
                self.assertTrue(streamed, f'这句话要照常交给主控，不该被未知命令拦下：\n{out}')
                self.assertNotRegex('\n'.join(out), NO_SUCH.pattern, f'不该回“没有这个命令”：\n{out}')
        out, streamed = self.say('/foobar --alpha --beta --gamma --delta --epsilon output=/tmp/x')
        self.assertFalse(streamed, '整条都是命令加参数样的内容，仍按未知命令当场说明')
        self.assertRegex('\n'.join(out), NO_SUCH.pattern, '\n'.join(out))

    def test_near_miss_gives_at_most_two_candidates_without_the_controller(self):
        """拼错一两个字母（/statu）：回“没有这个命令”，最多给 2 个候选且其中有 /status；别的 CLI 的命令（/retry）没有相近的，就给 /help。都不交给主控。"""
        out, streamed = self.say('/statu')
        text = '\n'.join(out)
        self.assertRegex(text, NO_SUCH.pattern, f'要明说没有这个命令：\n{text}')
        self.assertFalse(streamed, f'拼错的命令不该交给主控：\n{text}')
        # 去掉对方发的那条要带边界：候选 /status 的前半截也是 /statu，不带边界会连候选一起删掉
        cands = set(re.findall(r"(?<![\w`])/[A-Za-z][\w-]*", re.sub(r"`?/statu`?(?![A-Za-z0-9_-])", '', text))) - {'/help'}
        self.assertIn('/status', cands, f'拼写接近 /status，要把它列为候选：\n{text}')
        self.assertLessEqual(len(cands), 2, f'候选最多 2 个，多了刷屏：\n{text}')

        out, streamed = self.say('/retry')
        text = '\n'.join(out)
        self.assertRegex(text, NO_SUCH.pattern, f'要明说没有这个命令：\n{text}')
        self.assertFalse(streamed, f'不认识的命令不该交给主控：\n{text}')
        self.assertIn('/help', text, f'没有相近候选时给 /help：\n{text}')


def decide_off(c):
    c.update(decide={"enabled": True, "points": {"ambient": "off"}})   # 总开关开着、旁听这一点关着


class Decide(Base):
    """约定 6 的 /decide。"""

    cfg_patch = staticmethod(decide_off)

    def test_decide_first_screen_explains_the_switch_and_hides_the_numbers(self):
        """旁听实验关着、已有样本时 /decide：首屏用一句人话说明这是什么实验、关着意味着什么；样本数、阈值不进首屏，/decide detail 才给。"""
        d = self.e.inst / 'state' / 'decide'
        d.mkdir(parents=True, exist_ok=True)
        rows = [{"ts": time.time() - i * 60, "p": p, "actual": a, "skipped": False, "sampled": False, "tokens": 120, "ms": 40}
                for i, (p, a) in enumerate(((0.9, 1), (0.8, 1), (0.7, 0), (0.3, 0), (0.2, 1), (0.95, 1), (0.6, 0), (0.85, 1)))]
        (d / 'ambient.jsonl').write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')

        out = self.text('/decide')
        main = main_part(out)
        self.assertNotRegex(main, r"(?m)^\s*(?:ambient|task)\s*[：:]", f'内部名字不该当行首裸露：\n{out}')
        self.assertRegex(first_line(main), r"实验|试|判断|决定|插话|叫醒|开口|experiment|trial|decid|judg|speak", f'第一句要说明这是什么实验：\n{out}')
        self.assertRegex(main, r"关着|关闭|没开|未开|不启用|停用|不用它|照原|原路|照旧|不参与|不影响|没在用|不替换|不改变|不换"
                              r"|turned off|switched off|not in use|not enabled|disabled|unchanged|not used", f'首屏要用一句人话说清当前开关意味着什么：\n{out}')
        self.assertNotRegex(main, NUMBERS.pattern, f'阈值、毫秒、花费这些数字不该进首屏：\n{out}')
        detail = self.text('/decide detail')
        self.assertRegex(detail, r"判了\s*\d+\s*批|\d+\s*批|\d+\s+(?:samples?|batches)|sample|batch", f'/decide detail 要给样本数这些细节：\n{detail}')


class DecideEnglish(Base):
    """英文实例的 /decide：标点、用法提示也按英文界面写全。"""

    lang = 'en'
    cfg_patch = staticmethod(decide_off)

    def test_english_decide_first_screen_has_no_chinese_punctuation_and_usage_is_complete(self):
        out = self.text('/decide')
        main = main_part(out)
        self.assertNotIn('：', main, f'英文首屏不该用中文冒号：\n{out}')
        self.assertNotIn('。', main, f'英文首屏不该用中文句号：\n{out}')
        usage = self.text('/decide foo')
        self.assertIn('/decide detail', usage, f'写错参数要补全 /decide detail 的用法：\n{usage}')
        self.assertNotEqual(usage.strip(), '/decide', f'用法不能只回光秃秃的 /decide：\n{usage}')


class Retro(Base):
    """约定 6 的 /retro。"""

    def test_retro_default_is_a_summary_and_full_has_the_tables(self):
        """有做完的任务时 /retro 默认只给摘要（结束数、一次过、花费、最值得注意的一条），不带分组表；/retro full 才有；没有数据时如实说。"""
        empty = self.text('/retro full')
        self.assertNotRegex(empty, r"用法[：:]|usage:", f'/retro full 是“才输出分组表”的写法，要被接受：\n{empty}')
        self.assertRegex(empty, r"没有结束|没有数据|样本少|还不够|暂无|no (?:finished|ended|completed)|few|small sample|not enough", f'没有数据要如实说：\n{empty}')
        for i, (role, model) in enumerate((('开发', 'sonnet'), ('产品', 'opus'), ('开发', 'haiku'))):
            x = self.e.task(title=f'做完的活{role}{i}', status='running', role=role, model=model, cost=1.5 + i, launched=time.time())
            self.t.event(x['id'], 'done', '做完了')
            self.t.update(x['id'], status='done', finished=time.time())
        out = self.text('/retro')
        main = main_part(out)
        self.assertNotRegex(main, r"按角色|按方案|按项目|by role|by plan|by project", f'默认不展开分组表：\n{out}')
        self.assertRegex(main, r"结束\s*\d+|\d+\s*个任务|一次过|ended|finished|completed|clean", f'摘要要有结束数和一次过：\n{out}')
        self.assertRegex(main, r"花费|美元|\$|cost|USD", f'摘要要有花费：\n{out}')
        self.assertRegex(main, r"最值得|值得注意|最该|主要问题|最明显|top|notable|highlight|worth", f'摘要要有最值得注意的一条：\n{out}')
        full = self.text('/retro full')
        self.assertRegex(full, r"按角色|by role", f'/retro full 才输出分组表：\n{full}')


class ProtocolWords(Base):
    """约定 7：命令名不翻译，系统对象参数接受双语别名。"""

    def test_chinese_instance_still_accepts_the_chinese_words(self):
        """中文实例：/model 主控 默认、/members 全部 和 /members all 照旧能用。"""
        out = self.text('/model 主控 默认')
        self.assertNotRegex(out, r"没有\s*[`]?主控|看不懂|用法[：:]", f'中文写法要照旧能用：\n{out}')
        self.assertRegex(out, r"下一轮生效|next turn", f'要真的执行了：\n{out}')
        for cmd in ('/members 全部', '/members all'):
            with self.subTest(命令=cmd):
                out = self.text(cmd)
                self.assertRegex(out, r"负责人", f'{cmd} 要列出成员：\n{out}')
                self.assertNotRegex(out, NO_SUCH.pattern + r"|用法[：:]", f'{cmd} 不该当成不认识的命令：\n{out}')


class ProtocolWordsEnglish(Base):
    """约定 7：英文实例不用输中文协议词。"""

    lang = 'en'

    def test_english_model_words_execute(self):
        """英文实例：/model controller default 能执行（不回用法、不说不认识 controller），回执说下一轮生效。"""
        out = self.text('/model controller default')
        self.assertNotRegex(out, r"没有\s*[`]?controller|看不懂|用法[：:]|usage:|unknown|no (?:such|target)", f'英文写法要能用：\n{out}')
        self.assertRegex(out, r"下一轮生效|next turn", f'要真的执行了：\n{out}')

    def test_english_retro_words_execute(self):
        """英文实例：/retro review 7 是“让模型分析一次”的英文写法，要能执行，不回用法。"""
        out = self.text('/retro review 7')
        self.assertNotRegex(out, r"用法[：:]|usage:", f'/retro review 7 不该回用法：\n{out}')
        self.assertNotRegex(out, NO_SUCH.pattern, f'不该当成不认识的命令：\n{out}')

    def test_english_help_does_not_require_chinese_protocol_words(self):
        """英文实例的 /model 首屏、帮助和规则提示里，不该要人输中文系统词（主控、默认、复盘）。"""
        out = '\n'.join(self.text(c) for c in ('/help', '/help all', '/model'))
        self.assertNotRegex(out, r"/model\s+主控|/retro\s+复盘|docs\s+主控|主控\s+默认", f'英文实例不该要求输中文协议词：\n{out}')
        words = getattr(self.t, 'i18n', None)
        self.assertTrue(words and getattr(words, 'TEXT', None), '假设的入口：实例 tasks 模块的 i18n.TEXT 是给人看的词表')
        for key in ('rules.overrun_suffix', 'rules.trim'):
            with self.subTest(文案=key):
                en = words.TEXT[key]['en']
                self.assertNotRegex(en, r"主控|复盘|默认", f'英文文案 {key} 不该硬编码中文协议词：\n{en}')


if __name__ == '__main__':
    unittest.main()
