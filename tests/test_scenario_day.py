"""场景回放测试（“自动党的一天”）：从主人视角把真实用法一条条走一遍。每条是一段完整对话 + 后台节拍 + 任务真跑，断言主人在 IM 里看到的内容。

Input: test_ops_cmds.Harness 的临时实例（scaffold 生成；主控的台词经套接字交命令、命令在这一轮里真的跑）；智能体是假 Claude（任务真跑：开工、交回）；
        IM 边界是 npm 安装形态的假 lark-cli、假 wecom-cli（test_accept_flow.NPM_LARK、NPM_WECOM）：服务真的按 PATH 去起它，主人看到什么从它的调用记录里读；沙箱是真 bwrap
Output: unittest 结果
Pos: tests/ 下的行为测试，发版门槛。近 4 天 8 次发版、测试全绿、上线接连出事，根因是验收只对约定、夹具形状和线上不一样（假 lark-cli 是固定目录脚本，
        真的是 npm 软链进 node_modules）、没有端到端场景。这里的每条开头写它来自哪次线上事故或哪个真实用法；只走公开入口（主人的消息、后台节拍、
        任务进程里的命令），断言主人看得到的话和任务工作树里的东西，不看实现。哪条在主干上是红的，就是真 bug：照实留着红，不改实现。
        本机没有 bwrap 也不跳过（CI 的机器都装了 bwrap，见 docs/ci.md）：沙箱那条会直接失败。
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
from bases import OWNER  # noqa: E402

_FAKE_HB = "if mode != 'no-handback' and not hit_cap:   # 3.23：结局用 tasks.py handback 交；被上限截停时真 CLI 不会交\n    subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'handback', '--verdict', 'done'], input=text, capture_output=True, text=True)"
_FAKE_REPLY = "if os.environ.get('FCB_CHAT') == '1' and not hit_cap:\n    subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'reply'], input=text, capture_output=True, text=True)\nelif mode != 'no-handback' and not hit_cap:\n    subprocess.run([sys.executable, os.path.join(inst, 'tasks.py'), 'handback', '--verdict', 'done'], input=text, capture_output=True, text=True)"
assert _FAKE_HB in A.FAKE_CLAUDE
CHAT_FAKE = A.FAKE_CLAUDE.replace(_FAKE_HB, _FAKE_REPLY, 1)

def dispatch(repo, title, brief, role='开发'):
    """项目主负责人拆活时交的 [派活] 块（照 docs/usage.md、验证 skill 里的写法）。"""
    return f"[派活]\n仓库: {repo}\n标题: {title}\n角色: {role}\n验证: true\n任务书:\n{brief}\n[/派活]"

LEAD = '负责人'
DM = 'oc_p'   # 主人和机器人的私聊


def real_im(test, e):
    """把夹具换掉的传输换回 bridge_channels 里的真函数：服务发消息、取前文、贴表情，真的去起 PATH 里的 lark-cli。"""
    g = next(getattr(e.b, n) for n in ('_lark_post', 'delivered_mark', 'react') if hasattr(e.b, n)).__globals__
    e.b.reply, e.b.lark, e.b.wecom_send = g['reply'], g['lark'], g['wecom_send']


class Im:
    """主人这一侧看 IM：lark-cli 的调用记录里，回给主人那条消息的、发给主人私聊的。"""

    def set_env(self, k, v):
        old = os.environ.get(k); os.environ[k] = v
        self.addCleanup(lambda: os.environ.__setitem__(k, old) if old is not None else os.environ.pop(k, None))

    def lark_calls(self):
        f = self.e.logs['lark_cli']
        return [json.loads(l) for l in f.read_text(encoding='utf-8').splitlines() if l.strip()] if f.exists() else []

    @staticmethod
    def text_of(c):
        a = c['argv']
        if '--markdown' in a and a[a.index('--markdown') + 1] == '-': return c.get('stdin') or ''
        for k in ('--text', '--content'):
            if k in a: return a[a.index(k) + 1]
        return ''

    def to_owner(self, c):
        a = c['argv']
        if '+messages-reply' in a: return a[a.index('--message-id') + 1] in self.owner_msgs
        if '+messages-send' not in a: return False
        if '--user-id' in a: return a[a.index('--user-id') + 1] == OWNER
        return '--chat-id' in a and a[a.index('--chat-id') + 1] == DM

    def owner_saw(self):
        """主人在私聊里看到的话，按发出去的先后。"""
        return [self.text_of(c) for c in self.lark_calls() if self.to_owner(c)]

    def saw(self, mark, since=0):
        return [x for x in self.owner_saw()[since:] if mark in x]

    def inbox_texts(self):
        return [i['text'] for t in self.t.all_tasks() for i in self.t.inbox_items(t['id'])]

    def claude_prompts(self):
        """假 Claude 每次被叫起来时收到的提示，按先后。任务真跑是起子进程，它的记录在 fake-state 的 call*.json 里；
        e.streams 只记主控、负责人对话轮那类进程内的模型调用，任务的第一条提示不在其中。"""
        return [json.loads(p.read_text(encoding='utf-8'))['prompt'] for p in sorted(self.e.fake_state.glob('call*.json'), key=lambda p: int(p.stem[4:]))]

    def beat(self, n=2):
        """后台节拍：任务收尾、放行、投递。"""
        for _ in range(n):
            self.b.task_tick(); self.e.drain(); self.b.delivery_tick(); self.e.drain()

    def lead_rounds(self):
        return [t for t in self.t.all_tasks() if t.get('member') == LEAD and t.get('chat')]

    def table(self):
        return '\n'.join(f"{self.t.ref(x)} {x['status']} member={x.get('member')} chat={bool(x.get('chat'))} title={x.get('title')!r}"
                         + ''.join(f"\n    i{i['n']} {i['kind']} {i['text'][:60]!r}" for i in self.t.inbox_items(x['id']))
                         for x in sorted(self.t.all_tasks(), key=lambda x: x['id'])) + '\n主人看到：' + json.dumps(self.owner_saw(), ensure_ascii=False)

    def script_reply(self, tid, text):
        """给这一件任务的假成员排回话：它交回时说的就是这句。"""
        self.e.fake_state.mkdir(parents=True, exist_ok=True)
        (self.e.fake_state / f'reply-{tid}.txt').write_text(text, encoding='utf-8')

    def run_task(self, t):
        """任务真跑一轮（假成员开工、交回）。返回跑完的记录。"""
        cur = self.t.load(t['id'])
        if cur['status'] != 'running': self.t.update(t['id'], status='running', turn=(cur.get('turn') or 0) + 1)
        self.b.grant(os.getpid(), {'task': t['id']})   # 真 launch 会把任务单元的身份登记给服务；夹具的 launch 是假的，这里替它登记
        try: self.t.run(t['id'])
        finally: self.b.ungrant(os.getpid())
        return self.t.load(t['id'])

    def say(self, text, **kw):
        """主人在私聊发一句（走真的分发入口）；返回这条消息。"""
        ev = self.e.ev(text, **kw); self.owner_msgs.add(ev['message_id'])
        self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        return ev


class Day(Im, OC.Harness):   # Im 排在前面：老底座自己的 say 不盖掉这边记主人消息的 say
    """一天的场景的底座：临时实例 + 真 IM 传输（npm 形态的假 lark-cli）。本身没有测试。"""

    def setUp(self):
        super().setUp()
        (self.e.bin / 'claude').write_text(CHAT_FAKE)   # 对话轮按新规矩用 tasks.py reply 交回复
        real_im(self, self.e)
        self.set_env('FAKE_LARK_IDS', '1')
        self.owner_msgs = set()
        self.M, self.me = self.t.members, self.t._me()
        self.e.meminfo(64, 60)   # 资源够：派出去的活当拍就开工
        d = self.t.members.pload(self.me)   # 老底座一上来就开了派活闸门；真实用法是默认不设，负责人直接 [派活]
        if d.get('proj'): d['proj'].pop('workflow', None); self.t.members.psave(self.me, d)
        # 约束自检：PATH 里能找到的 claude 只有夹具的假程序；lark-cli 是软链
        self.assertEqual(os.path.realpath(shutil.which('claude')), os.path.realpath(self.e.bin / 'claude'))
        self.assertTrue(os.path.islink(shutil.which('lark-cli')), '假 lark-cli 要是 npm 形态的软链')
        self.assertTrue(os.path.islink(shutil.which('wecom-cli')), '假 wecom-cli 也要是 npm 形态的软链')

    def reply_to_bot(self, mid, text):
        """主人引用机器人发的某条消息回一句。"""
        ev = dict(self.e.ev(text), parent_id=mid); self.owner_msgs.add(ev['message_id'])
        self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        return ev

    def lead_speaks(self, text):
        """项目主负责人在自己的对话轮里交一段话（[派活] 块），命令当场办。没有在跑的对话轮就先起一轮。"""
        t = self.e.lead_task() or self.e.wake_lead()
        return self.e.as_lead(text)

# ================= 一、私聊派活 → 负责人拆活 → 子任务跑完 → 回报 =================
class PrivateDispatchDay(Day):
    def test_owner_asks_in_private_lead_splits_sub_finishes_and_owner_gets_the_report(self):
        """来自：主线（docs/usage.md、验证 skill 的“私聊派活到任务回报”）。2026-12-09 review-mh-2 就是在这条线上重演附件的；
        验证 skill 的功能地图也写着“负责人原话直达主人最后一程在夹具里走不全”。这里走全：主人私聊说一句 → 主控交给负责人（原话逐字到）→
        负责人拆活、它那一轮真跑完回主人 → 子任务真跑完 → 子任务的完成进负责人收件箱（不直接发主人）、叫醒负责人 → 负责人再真跑一轮，它的话直达主人。"""
        words = '帮我把使用说明写一页'
        self.turns([('好，交给负责人。', [(['handoff', '--to', LEAD, '--title', '写使用说明'], '')])])
        self.say(words)
        self.assertEqual(self.owner_saw(), ['好，交给负责人。'], self.owner_saw())
        n0 = len(self.owner_saw())
        rounds = self.lead_rounds()
        self.assertEqual(len(rounds), 1, self.table())
        own = [x for t in rounds for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual([x['text'] for x in own], [words], '主人原话逐字交给负责人')
        lead = rounds[0]
        head, outs = self.lead_speaks(dispatch(self.e.repo, '写使用说明', '写一页使用说明，验证用 true 跑过就算成。'))
        self.assertTrue(outs and all('ok' in o for o in outs), outs)
        self.script_reply(lead['id'], '好，已经安排下去写。')
        self.assertEqual(self.run_task(lead)['status'], 'done', self.t.events(lead['id']))
        self.beat(3)
        sub = [t for t in self.t.all_tasks() if t.get('title') == '写使用说明' and t.get('member') and t['member'] != LEAD]   # 需求根不挂成员，不算
        self.assertEqual(len(sub), 1, self.table())
        sub = sub[0]
        self.assertEqual(sub['status'], 'running', '派出去的活后台开工' + self.table())
        self.assertTrue(any(x.startswith(f'【{LEAD}】\n') and '好，已经安排下去写。' in x for x in self.owner_saw()[n0:]), self.owner_saw()[n0:])
        self.script_reply(sub['id'], '使用说明写好了：docs/usage-page.md')
        self.assertEqual(self.run_task(sub)['status'], 'done', self.t.events(sub['id']))
        self.beat(3)
        report = [x for t in self.lead_rounds() for x in self.t.inbox_items(t['id']) if '使用说明写好了' in x['text']]
        self.assertTrue(report, '子任务的完成要进负责人的收件箱' + self.table())
        self.assertFalse(report[0].get('owner'), '下级的汇报不带主人身份')
        self.assertFalse(any('结论：PASS' in x for x in self.owner_saw()[n0:]), '下级的完成先交负责人，不直接发主人：' + json.dumps(self.owner_saw()[n0:], ensure_ascii=False))
        woke = [t for t in self.lead_rounds() if t['status'] == 'running']
        self.assertTrue(woke, '汇报要叫醒负责人' + self.table())
        self.script_reply(woke[-1]['id'], '使用说明写好了，在 docs/usage-page.md。')
        self.assertEqual(self.run_task(woke[-1])['status'], 'done', self.t.events(woke[-1]['id']))
        self.beat(3)
        seen = self.owner_saw()[n0:]
        mine = [x for x in seen if x.startswith(f'【{LEAD}】\n') and '使用说明写好了，在 docs/usage-page.md。' in x]
        self.assertEqual(len(mine), 1, '负责人的话原样到主人，只发一次：' + json.dumps(seen, ensure_ascii=False))
        for t in (lead, sub): self.assertTrue(any(f'{self.t.ref(t)} 开工' in x for x in seen), f'主人看得到 {self.t.ref(t)} 开工：' + json.dumps(seen, ensure_ascii=False))
        self.assertFalse(any(words in x for x in seen), '主人的原话不当成回报发回主人')


class DispatchRewriteDay(Day):
    def test_false_dispatch_claim_still_carries_why_nothing_was_sent(self):
        """来自：tclose-acc3 的线上回放下沉（主控说 “Already dispatched, I will tell you the result.”，主人看不到没派出去的原因）。
        主人私聊派活 → 主控越权直接 [派活] 被服务退回 → 重写只说已经派了、会告诉结果 → 主人收到的同一条后面仍带“派活没成”和主人能做的事。"""
        cmd = (['dispatch', '--repo', str(self.e.repo), '--title', '写使用说明', '--verify', 'true'], '写一页使用说明')
        self.turns([('好，我来安排。', [cmd]), ('Already dispatched, I will tell you the result.', [])])
        n0 = len(self.owner_saw())
        before = len(self.t.all_tasks())
        self.say('帮我写一页使用说明')
        seen = self.owner_saw()[n0:]
        self.assertEqual(len(seen), 1, json.dumps(seen, ensure_ascii=False))
        self.assertIn('Already dispatched, I will tell you the result.', seen[0])
        self.assertIn('派活没成', seen[0], seen[0])
        self.assertIn('还没有派出去', seen[0], seen[0])
        self.assertIn('直接说交给谁或哪个项目', seen[0], '主人要知道下一步能做什么：' + seen[0])
        self.assertEqual(len(self.t.all_tasks()), before, '越权直接派活不能真的建任务：' + self.table())


# ================= 二、/talk 某负责人 =================
class TalkDay(Day):
    def test_talk_lead_then_words_go_straight_to_it_and_back_returns_to_controller(self):
        """来自：真实用法（docs/members.md、验证 skill 的“成员直达（/talk）”）。主人私聊 /talk 负责人 → 服务回“已进入直接对话” →
        主人接下来说的话逐字进负责人的收件箱、带主人身份、不起主控的模型 → /back 回到主控。"""
        self.assertEqual(self.b.talk_get('p2p:' + DM), None)
        self.say('/talk ' + LEAD)
        self.assertEqual(self.b.talk_get('p2p:' + DM), LEAD)
        enter = self.owner_saw()
        self.assertTrue(any(LEAD in x and '直接' in x and '/back' in x for x in enter), enter)
        n0 = len(self.e.streams)
        self.say('你手头都有什么活\n第二行  两个空格')
        t = self.e.lead_task() or [x for x in self.lead_rounds()][-1]
        own = [x for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual([x['text'] for x in own], ['你手头都有什么活\n第二行  两个空格'], '原话一个字不动')
        self.assertTrue(self.t.personal(own[0]), '带主人身份')
        self.assertEqual(len(self.e.streams), n0, '对话中的话不起主控的模型')
        self.script_reply(t['id'], '手头就一件：写使用说明。')
        self.run_task(t); self.beat(3)
        self.assertTrue(any(x.startswith(f'【{LEAD}') and '手头就一件：写使用说明。' in x for x in self.owner_saw()), self.owner_saw())
        self.say('/back')
        self.assertIsNone(self.b.talk_get('p2p:' + DM))
        self.assertTrue(any('回到主控' in x for x in self.owner_saw()), self.owner_saw())


# ================= 三、成员换智能体后问“之前我们聊了什么” =================
class AgentSwitchHistoryDay(TB.ProductThreadsCase, Im):
    def setUp(self):
        super().setUp()

        def patch(c): c['tasks'].setdefault('agents', {})['agy'] = {'model': 'gemini-4-neon-medium', 'repos': ['*']}
        self.e = A.Inst(self, patch); self.b, self.t = self.e.b, self.e.t
        A.vendor_fakes(self.e)
        real_im(self, self.e); self.set_env('FAKE_LARK_IDS', '1'); self.owner_msgs = set()
        self.M, self.me = self.t.members, self.t._me()
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        ok, msg = self.M.command(self.me, 'member', {'do': 'add', 'name': 'X负责人', 'repo': str(self.e.repo), 'agent': 'agy', 'intro': 'x', 'objective': 'y'}, self.ctx)
        self.assertTrue(ok, msg)

    def test_after_switching_agent_the_member_can_look_up_what_the_owner_said_before(self):
        """来自：2026-12-09 线上热修 fix/member-history（#210，review-mh/repro_online_switch_history.py）：成员原来用 agy，主人跟它说过一件任务；
        主人把它换成 Claude，新会话看不到以前的对话。现在换的时候服务写一条交接，成员在自己的新任务里跑 tasks.py history 查得到主人原话和它当时交的回复。
        主人的话都从 IM 入口进（“成员名：”开头直达）。主人真按“之前我们聊了什么”这样问的那一幕在第十组（OwnerAsksHistoryDay）。"""
        self.say('X负责人：OWNER-ORIGINAL：跟进当前项目进展')
        old = [t for t in self.t.all_tasks() if t.get('member') == 'X负责人'][0]
        self.assertEqual(old.get('agent'), 'agy', old)
        own = [x for x in self.t.inbox_items(old['id']) if x['kind'] == '指令']
        self.assertEqual([x['text'] for x in own], ['OWNER-ORIGINAL：跟进当前项目进展'])
        self.assertTrue(self.t.personal(own[0]), '主人的话记成主人本人')
        self.t.update(old['id'], _force=True, status='done', finished=time.time())   # 造场景：那件是换智能体以前就做完的（假 agy 不能真跑）
        self.t.event(old['id'], 'done', 'OWNER-REPLY：已经核对完', body='OWNER-REPLY：已经核对完')
        ok, msg = self.M.command(self.me, 'member', {'do': 'set', 'name': 'X负责人', 'agent': 'claude'}, self.ctx)
        self.assertTrue(ok, msg)
        mail = self.M.mail_unread(self.me, 'X负责人')
        self.assertEqual(len(mail), 1, [x['text'] for x in mail])
        agy, claude = (self.t.agents.AGENTS[n].label for n in ('agy', 'claude'))
        self.assertIn(f'起从 {agy} 换成 {claude}', mail[0]['text'])
        self.assertIn(f'换之前的对话用 tasks.py history 查。你最近的任务：{self.t.ref(old)}', mail[0]['text'])
        self.say('X负责人：OWNER-SECOND：把上次核对的结果整理一份给我')
        live = [t for t in self.t.all_tasks() if t.get('member') == 'X负责人' and t['status'] in ('approved', 'running')]
        self.assertEqual(len(live), 1, live)
        new = self.t.load(live[0]['id'])   # 半小时内接着用同一轮（docs/members.md），换的智能体下一次开工生效
        self.t.update(new['id'], status='running', turn=1)
        # 成员在自己的新任务里真的跑 tasks.py history（跟智能体在任务进程里跑的是同一条命令）：经服务的身份套接字，按任务记录认人再办
        srv = self.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith('linux') else None, srv.close()))
        self.b.grant(os.getpid(), {'task': new['id']})
        try:
            r = subprocess.run([sys.executable, str(self.e.inst / 'tasks.py'), 'history', '--task', self.t.ref(old)],
                               capture_output=True, text=True, env=self.e.clean_env(FCB_TASK_ID=str(new['id'])), cwd=str(self.e.inst), timeout=60)
        finally: self.b.ungrant(os.getpid())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('OWNER-ORIGINAL：跟进当前项目进展', r.stdout, r.stdout); self.assertIn('主人本人', r.stdout)
        self.assertIn('OWNER-REPLY：已经核对完', r.stdout, r.stdout)
        self.assertIn(agy, r.stdout, '写明那件当时用的是哪家')

    def test_member_without_bash_can_still_run_history(self):
        """来自：2026-12-09 review-mh/repro_history_scope_guard.py（对抗审查打回）：成员的权限范围里没有 Bash，交接却让它跑 tasks.py history，
        scope_guard 把这条跟服务说话的命令也拦了。"""
        sp = self.e.work / 'scope.json'
        sp.write_text(json.dumps({'read': [], 'tools': ['Read'], 'repo': str(self.e.repo), 'member': 'X负责人', 'member_name': 'X负责人'}), encoding='utf-8')
        env = self.e.clean_env(FCB_SCOPE=str(sp))

        def guard(op):
            cmd = f'python3 {self.e.inst}/tasks.py {op}'
            r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'scope_guard.py')], input=json.dumps(
                {'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.e.repo)}), capture_output=True, text=True, env=env, cwd=str(self.e.repo))
            return r.returncode, r.stderr.strip().split('\n')[0] if r.stderr.strip() else ''
        base = guard('handback --help')
        self.assertEqual(base[0], 0, base)
        hist = guard('history')
        self.assertEqual(hist[0], 0, f'范围里没有 Bash 的成员也跑得了 history：{hist}')


# ================= 三之二、给成员批的权限，换了智能体还在（P1b MR5） =================
class PermsFollowMemberDay(Day):
    """成员一开始用 Claude；agy 是假程序。"""

    def setUp(self):
        super().setUp()
        A.vendor_fakes(self.e)
        self.shared = self.e.work / 'shared-material'; self.shared.mkdir()
        (self.shared / 'notes.md').write_text('对照材料\n', encoding='utf-8')
        self.M, self.me = self.t.members, self.t._me()

    def scoped_tasks(self):
        return [x for x in self.t.all_tasks() if x.get('member') == 'X负责人' and x.get('scope') and x.get('scope_kind') == 'member']

    def say_cmd(self, args, stdin=''):
        """主控在自己的对话轮里交一条命令（tasks.py）：按主控这轮的任务认身份，命令真的跑。"""
        lead = self.e.lead_task() or self.e.wake_lead()
        self.b.grant(os.getpid(), {'task': lead['id']})
        try: r = self.run_cmd(args, stdin)
        finally: self.b.ungrant(os.getpid())
        return r.stdout + r.stderr

    def op(self, args, stdin=''):
        """主控交上来的一条命令（tasks.py），在主控的对话轮里真的跑；返回 (最后一行的 JSON, 全部输出)。"""
        out = self.say_cmd(args, stdin)
        lines = [x for x in out.splitlines() if x.strip()]
        try: return (json.loads(lines[-1]) if lines else {}), out
        except ValueError: return {}, out

    def shown_reads(self):
        """主控替主人问“X负责人 现在能读哪些”（member --do show）时，读范围那一行里有没有这个目录。"""
        out = self.say_cmd(['member', '--do', 'show', '--name', 'X负责人'])
        return [ln for ln in out.splitlines() if '已获批的项目外' in ln and str(self.shared) in ln]

    def test_owner_approves_a_read_once_and_it_stays_after_switching_agents(self):
        """来自：2026-12-10 主幕僚裁定（P1b MR5 开工前第 2 条）。主人给成员批过一次项目外的读；后来把成员换成别的智能体、又换回来，
        以前批的权限还在，不用再批一次，主人也没有再被问；升级好了的回执明说“已批项目外权限现在跨 harness 有效”，并列出这个成员。
        主人本人说的话都从私聊入口进（批准、换智能体）；成员权限的申请、查看是主控替主人交的命令。"""
        rec, out = self.op(['member', '--do', 'add', '--name', 'X负责人', '--repo', str(self.e.repo), '--intro', '测', '--objective', '测'])
        self.assertTrue(rec.get('ok'), out)
        rec, out = self.op(['member', '--do', 'set', '--name', 'X负责人', '--read', str(self.shared), '--why', '要读对照材料'])
        self.assertTrue(rec.get('ok'), out)
        want = [os.path.realpath(str(self.shared))]
        self.assertFalse(self.M.effective(self.me, self.M.get(self.me, 'X负责人'))['read'], '批之前成员读不到这个目录')
        self.assertEqual(self.shown_reads(), [])
        n0 = len(self.owner_saw())
        self.say('/approve m1')
        self.assertTrue([x for x in self.owner_saw()[n0:] if '批了' in x], self.owner_saw()[n0:])
        self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'X负责人'))['read'], want)
        self.assertTrue(self.shown_reads(), '批了以后 show 里看得到')

        agy = self.t.agents.AGENTS['agy'].label
        for agent, model in ((agy, 'gemini-4-neon-medium'), ('claude', self.t.MODELS[0])):   # 标签里有空格（Claude Code）：命令里写智能体的名字
            n1 = len(self.owner_saw())
            self.say(f'/model X负责人 {agent} {model}')
            said = self.owner_saw()[n1:]
            self.assertTrue([x for x in said if '定下了' in x], said)
            self.assertFalse([x for x in said if '要重新批' in x], '换智能体不再让主人重新批：' + json.dumps(said, ensure_ascii=False))
            self.assertEqual(self.M.effective(self.me, self.M.get(self.me, 'X负责人'))['read'], want, '换了智能体，已批的读路径逐项相同')
            self.assertTrue(self.shown_reads(), 'show 里照旧看得到')
        self.assertEqual(self.M.pending_ids(self.me), [], '没有为同一份读再发一次审批')
        asked = [x for x in self.owner_saw() if 'p2' in x or '重新批' in x]
        self.assertEqual(asked, [], '换了两次智能体，主人没有被再问一次：' + json.dumps(asked, ensure_ascii=False))

        asked = self.say('/upgrade')
        self.b.save(self.b.UPGRADE_FILE, {
            "status": "done", "from": "5.3.0", "to": "5.4.0", "commit": "abc1234",
            "origin": {"channel": "feishu", "chat_id": DM, "chat_type": "p2p", "message_id": asked['message_id'], "sender_id": OWNER},
            "requested": time.time(), "updated": time.time(),
        })
        n2 = len(self.owner_saw())
        for _ in range(4): self.b.upgrade_tick(); self.e.drain(); self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len(self.saw('升级好了：从 5.3.0 升到 5.4.0', n2)), 1, self.owner_saw()[n2:])
        self.assertEqual(len(self.saw('已批项目外权限现在跨 harness 有效', n2)), 1, self.owner_saw()[n2:])
        self.assertEqual(len([x for x in self.saw('已批项目外权限现在跨 harness 有效', n2) if 'X负责人' in x]), 1, self.owner_saw()[n2:])


# ================= 四、引用回复某成员的话 =================
class QuoteReplyDay(Day):
    def test_quoting_a_members_message_sends_the_words_back_to_that_member(self):
        """来自：主线（docs/usage.md 的“引用回复”；2026-12-09 review-mh-2 的审查就是从“主人引用回复成员的话”这一程进的）。
        主人私聊一句话 → 成员回话原样到主人 → 主人引用那条消息回一句 → 原话逐字回到同一个成员、带主人身份、不进主控。"""
        words = '把首页的价格表重写一遍，\n  要有三档。别动登录页。'
        self.turns([('已经交给负责人。', [(['handoff', '--to', LEAD, '--title', '重写价格表'], '')])])
        self.say(words)
        t = [x for x in self.lead_rounds() if any(i['text'] == words for i in self.t.inbox_items(x['id']))][-1]
        self.script_reply(t['id'], '价格表改好了 [收到 i1]\n分支 x')
        self.run_task(t); self.beat(3)
        sent = self.saw('价格表改好了')
        self.assertEqual(len(sent), 1, self.owner_saw())
        self.assertTrue(sent[0].startswith(f'【{LEAD}'), sent[0])
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct') and '价格表改好了' in r['text']][0]
        mid = [k for k, v in self.b.posted.items() if v == rec['id']][0]
        n0 = len(self.e.streams)
        self.reply_to_bot(mid, '可以，三档里中间那档推荐')
        back = [x for x in self.t.inbox_items(t['id']) if x['text'] == '可以，三档里中间那档推荐']
        self.assertEqual(len(back), 1, '引用回复逐字送回这个成员' + self.table())
        self.assertTrue(self.t.personal(back[0]), '带主人身份')
        self.assertEqual(len(self.e.streams), n0, '引用回复不进主控')
        self.assertFalse(self.saw('已送到'), '送进在跑的任务只加表情回应，不回文字')
        reacts = [c for c in self.lark_calls() if 'reactions' in c['argv'] and 'create' in c['argv']]
        self.assertTrue(reacts and reacts[-1]['argv'][reacts[-1]['argv'].index('--message-id') + 1] in self.owner_msgs, reacts)


# ================= 五、回复一条带附件的消息并 @ 机器人 =================
class GroupAttachmentDay(Day):
    def world(self, name='需求说明.pdf', key='file_k1', body=b'SPEC-' + bytes(range(256)) * 40):
        """假 IM 的“世界”：群里有一条同事甲发的文件消息。"""
        w = self.e.base / 'im-world'; (w / 'files').mkdir(parents=True)
        (w / 'files' / key).write_bytes(body)
        (w / 'messages.json').write_text(json.dumps([{'message_id': 'om_file', 'message_type': 'file', 'sender': {'name': '同事甲', 'sender_type': 'user', 'id': A.MATE},
                                                      'content': json.dumps({'file_key': key, 'file_name': name}, ensure_ascii=False),
                                                      'create_time': time.strftime('%Y-%m-%d %H:%M')}], ensure_ascii=False), encoding='utf-8')
        self.set_env('FAKE_LARK_WORLD', str(w))
        return body

    def mate_replies_with_mention(self, text='审一下'):
        ev = self.e.ev(text, sender='ou_' + '2' * 32, chat='oc_g', chat_type='group')
        ev.update(message_type='text', parent_id='om_file', reply_to='om_file')
        self.b.dispatch(ev); self.e.drain()
        return ev

    def test_mate_replies_to_a_file_message_and_mentions_the_bot_file_reaches_the_task_worktree(self):
        """来自：2026-12-09 review-mh-2/repro_member_dispatch_loses_attachment.py、repro_attach_git_add.py（对抗审查打回）。群里同事甲发一份文件，
        同事乙回复那条消息并 @ 机器人 → 主控转给项目主负责人 → 负责人拆出子任务：附件要进子任务的工作树，第一条提示写明路径，git add . 不会带上它。"""
        body = self.world()
        self.turns([('好，交给负责人。', [(['handoff', '--to', LEAD, '--title', '审需求'], '')])])
        self.mate_replies_with_mention()
        rounds = self.lead_rounds()
        self.assertTrue(rounds, self.table())
        head, outs = self.lead_speaks(dispatch(self.e.repo, '审需求', '照附件审，验证用 true 跑过就算成。'))
        self.assertTrue(outs and all('ok' in o for o in outs), outs)
        sub = [t for t in self.t.all_tasks() if t.get('title') == '审需求' and t.get('pending_member')]   # 等批时只预约临时成员，批准后才建
        self.assertEqual(len(sub), 1, self.table())
        # 主幕僚 12-14 裁定：群里同事发起的子任务先等主人批，主人 /allow 后照原链路跑
        self.assertEqual(sub[0]['status'], 'pending', self.table()); self.assertTrue(sub[0].get('perm'), self.table())
        out = self.b.perm_command(self.e.ev('/allow ' + sub[0]['perm']), '/allow ' + sub[0]['perm'], True)
        self.assertIn('排上了', out)
        sub[0] = self.t.load(sub[0]['id'])
        self.script_reply(sub[0]['id'], '审完了：第二节的接口和实现对不上。')
        self.assertEqual(self.run_task(sub[0])['status'], 'done', self.t.events(sub[0]['id']))
        got = sorted((Path(sub[0]['worktree']) / '_tmp' / '附件').iterdir())   # 文件名前带上消息 ID（docs/channels：3 天后随 inbox 一起清）
        self.assertEqual([p.name for p in got], ['om_file-0-需求说明.pdf'], f'附件要进子任务的工作树' + self.table())
        dst = got[0]
        self.assertEqual(dst.read_bytes(), body)
        prompt = json.loads((self.e.fake_state / 'call0.json').read_text())['prompt']
        self.assertIn(str(dst), prompt, '第一条提示写明路径')
        wt = sub[0]['worktree']
        self.assertEqual(subprocess.run(['git', '-C', wt, 'add', '.'], capture_output=True).returncode, 0)
        staged = [x for x in subprocess.run(['git', '-C', wt, 'diff', '--cached', '--name-only', '-z'], capture_output=True).stdout.split(b'\0') if x]
        self.assertEqual([x for x in staged if '_tmp/附件/'.encode() in x], [], 'git add . 不带上附件')


# ================= 六、任务里调用 npm 形态的 lark-cli =================
class NpmLarkInSandboxDay(Day):
    def test_a_sandboxed_task_can_run_the_npm_installed_lark_cli(self):
        """来自：2026-12-09 线上热修“沙箱里 npm 程序能用”（#210）和 review-mh/repro_pkg_scoped_root_escape.py。任务在沙箱里跑 lark-cli
        （npm 全局装的：PATH 里是软链，真身在 node_modules 的包里）：沙箱要把包根放回，程序读得到自己旁边的 package.json；
        同一个 @范围 下的别的包不放进来。"""
        home = self.e.home
        old = os.environ.get('HOME'); os.environ['HOME'] = str(home)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old else os.environ.pop('HOME', None))
        (home / '.claude' / 'projects').mkdir(parents=True, exist_ok=True); (home / '.claude.json').write_text('{}')
        d = self.e.inst / 'state' / 'schedules' / '1'; d.mkdir(parents=True)
        scope = d / 'scope.json'; scope.write_text(json.dumps({'read': [], 'tools': ['Bash'], 'actions': []}))
        x = self.e.task(owner=False, schedule='proj#S1', scope=str(scope), thing='定时-proj#S1')
        self.t.update(x['id'], base=self.t.make_worktree(x), turn=1); run = self.t.load(x['id'])
        pkg = home / '.local' / 'lib' / 'node_modules' / '@larksuite' / 'cli'
        sib = pkg.parent / 'other-tool'; sib.mkdir(parents=True)
        (sib / 'secret.txt').write_text('SIBLING-PACKAGE-SECRET', encoding='utf-8')
        args = self.t.sandbox(run)
        self.assertTrue(args, self.t.box_why(run))
        binds = [(args[i + 1], args[i + 2]) for i, y in enumerate(args[:-2]) if y in ('--ro-bind', '--bind')]
        self.assertIn((str(pkg), str(pkg)), binds, '包根整个只读放回')
        self.assertFalse([b for b in binds if b[0] == str(pkg.parent)], '整个 @范围 不挂')
        env = self.t.run_env(run)
        boxlog = self.e.fake_state / 'lark_cli.box.log'   # 假 lark-cli 的记录要写在箱里写得进的地方（fake-state 是沙箱的可写目录）
        self.assertIn(str(home / '.local' / 'bin'), env.get('PATH', '').split(os.pathsep), '任务环境里 npm 的 bin 目录在 PATH 上')
        cmd = ('command -v lark-cli; lark-cli --version; '
               f'lark-cli im +messages-send --as bot --user-id {OWNER} --markdown -; cat {sib}/secret.txt 2>&1 | head -1; echo END')
        r = subprocess.run(args + ['sh', '-c', cmd], input='LARK-IN-BOX', capture_output=True, text=True, timeout=60,
                           cwd=run['worktree'], env=dict(env, FAKE_LOG_lark_cli=str(boxlog)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(str(home / '.local' / 'bin' / 'lark-cli'), r.stdout, r.stdout)
        self.assertIn('"message_id"', r.stdout, '箱里的 lark-cli 真的发了一条：' + r.stdout)
        self.assertNotIn('SIBLING-PACKAGE-SECRET', r.stdout); self.assertIn('END', r.stdout)
        sends = [c for c in [json.loads(l) for l in boxlog.read_text(encoding='utf-8').splitlines() if l.strip()] if '+messages-send' in c['argv']]
        self.assertTrue(sends, '这次调用记在 lark-cli 的记录里')
        self.assertEqual((sends[-1]['stdin'], sends[-1]['version']), ('LARK-IN-BOX', '0.0.0-fake'), '正文带过去了；程序读到了包根的 package.json')


# ================= 七、取消一个排队任务，后写的指令照序执行 =================
class CancelQueuedDay(Day):
    def queued(self, title, items=()):
        """成员名下一个排队等额度的对话轮（主人更早一句话起的）：造好后它的来源消息记成主人发过的。"""
        x, ref = self.queued_chat(title, items)
        self.owner_msgs.add(x['origin']['message_id'])
        return x, ref

    def all_texts(self):
        return self.inbox_texts() + [t.get('brief') or '' for t in self.t.all_tasks()]

    def test_cancel_then_handoff_written_in_one_round_land_in_that_order(self):
        """来自：2026-12-09 线上热修 fix/cancel-inbox（5.3.1），review-fixci/repro_titled.py 的 S1、S2。成员的任务在排队，主控同一轮交“取消”和
        “转交”：两种书写顺序都不丢指令，取消前没读的主人话看得到去向，主人收到的回执写清转到哪。"""
        for order in ('cancel-first', 'handoff-first'):
            with self.subTest(顺序=order):
                self.e.sent.clear()
                x, ref = self.queued(f'排队等额度 {order}', (('更早直达的指令A', True, '需求'),))
                cancel = (['task', '--do', '取消任务', '--task', ref, '--arg', '权限补齐了，取消旧的重开'], '')
                hand = (['handoff', '--project', 'proj', '--title', f'补齐权限后续做 {order}'], f'重开：权限已补齐，接着做 {order}')
                self.turns([('好', [cancel, hand] if order == 'cancel-first' else [hand, cancel])])
                n0 = len(self.owner_saw())
                self.say(f'权限补齐了，接着做 {order}')
                self.assertEqual(self.t.load(x['id'])['status'], 'cancelled', self.table())
                texts = self.all_texts()
                self.assertTrue(any('更早直达的指令A' in s for s in texts), '取消前没读的主人话没丢')
                self.assertTrue(any(f'重开：权限已补齐，接着做 {order}' in s for s in texts), '转交的话没丢')
                self.assertTrue(any('已转到' in s for s in self.owner_saw()[n0:]), '主人收到的回执写清转到哪：' + json.dumps(self.owner_saw()[n0:], ensure_ascii=False))

    def test_handoff_cancel_handoff_keeps_the_second_memo(self):
        """来自：review-fixci/repro_titled.py 的 S4（审查当时记为“基线一样，是原有行为”）：转交 → 取消 → 同一个人的转交再写一次，
        第二段留言不该被去重吞掉。"""
        x, ref = self.queued('等着取消')
        to = self.t.members.display(self.t.members.lead_of(self.me, 'proj'))
        self.turns([('好', [(['handoff', '--to', to, '--title', '接着办留言'], '第一段留言'),
                             (['task', '--do', '取消任务', '--task', ref, '--arg', '重开'], ''),
                             (['handoff', '--to', to, '--title', '接着办留言'], '第二段留言')])])
        self.say('看到任务说完成了？重开')
        texts = self.all_texts()
        for memo in ('第一段留言', '第二段留言'):
            self.assertTrue(any(memo in s for s in texts), f'{memo} 丢了' + self.table())

    def test_instruct_cancel_instruct_the_owner_sees_the_refusal(self):
        """来自：review-fixci/repro_titled.py 的 S3：指令 → 取消 → 再指令同一件：主人看得到第三句没处送。"""
        x, ref = self.queued('等着取消')
        self.turns([('好', [(['instruct', '--task', ref], '取消前补一句'),
                             (['task', '--do', '取消任务', '--task', ref, '--arg', '重开'], ''),
                             (['instruct', '--task', ref], '取消后又补一句')])])
        n0 = len(self.owner_saw())
        self.say('先补一句，取消，再补一句')
        self.assertEqual(self.t.load(x['id'])['status'], 'cancelled')
        self.assertTrue(any('取消' in s or '重新提' in s for s in self.owner_saw()[n0:]), self.owner_saw()[n0:])


# ================= 八、失败回执的服务注：隐私拦的和权限拦的分开写 =================
class DenialNoteDay(TB.ProductThreadsCase, Im):
    def setUp(self):
        super().setUp()
        self.e = A.Inst(self, cfg_patch=lambda c: c['private'].update(search_roots=[{'root': '~/notes', 'exclude': ['**/private/**']}]))
        (self.e.bin / 'claude').write_text(CHAT_FAKE)   # 对话轮按新规矩用 tasks.py reply 交回复
        self.b, self.t = self.e.b, self.e.t
        srv = self.b.ident_start()
        self.addCleanup(srv.close)
        self.addCleanup(self.b.ungrant, os.getpid())
        real_im(self, self.e); self.set_env('FAKE_LARK_IDS', '1'); self.owner_msgs = set()
        self.me = self.t._me()
        (self.e.home / 'notes').mkdir(parents=True, exist_ok=True)

    def hook(self, tool, ti, **env):
        return subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'private_guard.py')], input=json.dumps({'tool_name': tool, 'tool_input': ti}),
                              capture_output=True, text=True, env=self.e.clean_env(FCB_PRIVATE='0', **env))

    def note_for(self, tool, ti, **env):
        """服务给失败回执补的服务注：隐私钩子拦的、权限范围拦的分开写。"""
        e = self.e.clean_env(FCB_PRIVATE='0', **env)
        items = [{'tool_name': tool, 'tool_input': ti}]
        priv = set(self.t.private_denied({'worktree': str(self.e.work)}, e, items))
        return self.t.denied_note(priv, {'Bash'} - priv)

    def test_privacy_block_and_permission_block_are_told_apart_in_the_failed_receipt(self):
        """来自：2026-12-09 review-mh/repro_private_note_root_end.py（对抗审查打回）：find ~/notes（搜索根目录正好写在命令末尾）被隐私钩子拦了，
        失败回执的服务注却写成“被权限拦下了”，主人照着权限范围去查、查不到。"""
        r = self.hook('Bash', {'command': 'find ~/notes'})
        self.assertEqual((r.returncode, '私密资料' in r.stderr), (2, True), r.stderr)
        note = self.note_for('Bash', {'command': 'find ~/notes'})
        self.assertIn('隐私规则拦下', note, note); self.assertIn('Bash', note)
        self.assertNotIn('权限拦下', note)
        self.assertIn(self.note_for('Bash', {'command': 'find ~/notes'}).strip(), self.t.tr('tasks.denied_private', tools='Bash'))
        scope = self.e.work / 'scope.json'
        scope.write_text(json.dumps({'read': [], 'tools': ['Read']}))
        denied = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / 'scope_guard.py')], input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'echo hi'}}),
                                capture_output=True, text=True, env=self.e.clean_env(FCB_SCOPE=str(scope)))
        self.assertEqual(denied.returncode, 2, denied.stderr)
        self.assertNotIn('私密资料', denied.stderr, '范围里没有 Bash：是权限范围拦的，不是隐私钩子')
        self.assertEqual(self.note_for('Bash', {'command': 'echo hi'}, FCB_SCOPE=str(scope)), '\n\n（有些操作被权限拦下了：Bash）')
        both = self.note_for('Read', {'file_path': '~/notes/private/a.md'})
        self.assertNotIn('隐私规则拦下', both)

    def test_the_receipt_the_owner_gets_names_who_blocked_the_tool_call(self):
        """同一条线走全程：主人在私聊让负责人查一件事，负责人的任务真跑，这一轮有个工具调用被拦；对话轮对人只发干净 reply，
        隐私规则拦的和权限范围拦的分开写进内部审计（/task info 看得到），不混进给人私聊的正文。"""
        self.e.task(status='done')   # 有 proj 这个项目
        for k, (call, want, gone) in enumerate((({'tool_name': 'Bash', 'tool_input': {'command': 'find ~/notes'}}, '隐私规则拦下', '权限拦下'),
                                                ({'tool_name': 'Bash', 'tool_input': {'command': 'echo hi'}}, '被权限拦下了：Bash', '隐私规则拦下'))):
            with self.subTest(被拦的=call['tool_input']['command']):
                self.say(f'{LEAD}：把第 {k + 1} 件事查一遍')
                live = [t for t in self.lead_rounds() if t['status'] in ('approved', 'running')]
                self.assertEqual(len(live), 1, self.table())
                t = live[0]
                self.e.fake_state.mkdir(parents=True, exist_ok=True)
                (self.e.fake_state / f'deny-{t["id"]}.json').write_text(json.dumps([call]), encoding='utf-8')
                self.script_reply(t['id'], f'第 {k + 1} 件事查不了。')
                n0 = len(self.owner_saw())
                self.assertEqual(self.run_task(t)['status'], 'done', self.t.events(t['id']))
                self.beat(3)
                seen = self.owner_saw()[n0:]
                self.assertTrue(any(x.startswith(f'【{LEAD}】') and f'第 {k + 1} 件事查不了。' in x for x in seen), seen)
                ev = self.t.events(t['id'])[-1]
                note = (ev.get('note') or '') + '\n' + (ev.get('text') or '')
                self.assertIn(want, note, f'内部审计要写“{want}”：' + json.dumps(ev, ensure_ascii=False))
                self.assertNotIn(gone, note)
                self.assertFalse(any(want in x for x in seen), '服务注不混进给人私聊的正文：' + json.dumps(seen, ensure_ascii=False))


# ================= 九、升级进度只报一次 =================
class UpgradeOnceDay(Day):
    def unit_says(self, status, **kw):
        """升级单元写 state/upgrade.json（起点是主人私聊里的那句话）。"""
        s = dict(self.b.load(self.b.UPGRADE_FILE, {}) or {}, status=status, updated=time.time(),
                 origin={'channel': 'feishu', 'chat_id': DM, 'message_id': self.asked['message_id'], 'sender_id': OWNER}, requested=time.time(), **kw)
        self.b.save(self.b.UPGRADE_FILE, s)

    def test_owner_is_told_once_per_stage_how_the_upgrade_is_going(self):
        """来自：真实用法 /upgrade（docs/guide.md 的升级）；review-upgrade-flaky、review-fixci 之后的几次发版都靠它。主人发 /upgrade，升级单元分几步写进度，
        后台每拍都去看：同一个阶段不管跑多少拍，主人只收到一条。"""
        self.asked = self.say('/upgrade')
        self.unit_says('running', unit='u1', **{'from': '1.0.0', 'to': '1.1.0'})
        for _ in range(4): self.b.upgrade_tick(); self.e.drain()
        self.assertFalse([x for x in self.owner_saw() if '升级' in x or '重启' in x][1:], '还在跑：不重复报' + json.dumps(self.owner_saw(), ensure_ascii=False))
        n0 = len(self.owner_saw())
        self.unit_says('announce', announced=False)
        for _ in range(4): self.b.upgrade_tick(); self.e.drain()
        self.assertEqual(len(self.saw('测试过了，从 1.0.0 升到 1.1.0，马上重启', n0)), 1, self.owner_saw()[n0:])
        n1 = len(self.owner_saw())
        self.unit_says('restarting')
        for _ in range(4): self.b.upgrade_tick(); self.e.drain()
        self.assertEqual(self.owner_saw()[n1:], [], '重启中：不再报')
        self.unit_says('done', commit='abc1234', reported=False)
        for _ in range(4): self.b.upgrade_tick(); self.e.drain()
        self.assertEqual(len(self.saw('升级好了：从 1.0.0 升到 1.1.0', n1)), 1, self.owner_saw()[n1:])


# ================= 十、主人问“之前我们聊了什么”（线上 #403） =================
class OwnerAsksHistoryDay(Day):
    def test_asking_about_their_past_conversation_reaches_the_lead_and_only_progress_is_answered_by_the_service(self):
        """来自：2026-12-09 线上 #403。主人对负责人连说三句原话：“读取我和agy的沟通记录”“之前我们聊了什么”“你上次跟我说到哪了”。
        后两句是问句，原来被 members._owner_intent_intercept 判成“只是问”，服务自己回一句“现在排队中。还没有新的进展记录”，负责人收不到、也没法答。
        现在：三句逐字进负责人的收件箱、带主人身份，服务不替它答，负责人交的回话到主人；主人只问进度（“现在做到哪了？”）照旧由服务回，不进收件箱。"""
        words = ('读取我和agy的沟通记录', '之前我们聊了什么', '你上次跟我说到哪了')
        n0 = len(self.owner_saw())
        for w in words: self.say(f'{LEAD}：{w}')
        own = [(x['text'], self.t.personal(x)) for t in self.lead_rounds() for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual(own, [(w, True) for w in words], self.table())
        self.assertFalse([x for x in self.owner_saw()[n0:] if '进展记录' in x], '服务不替负责人答：' + json.dumps(self.owner_saw()[n0:], ensure_ascii=False))
        t = self.lead_rounds()[-1]
        self.script_reply(t['id'], '上次你说要跟进当前项目进展，我已经核对完了。')
        self.assertEqual(self.run_task(t)['status'], 'done', self.t.events(t['id']))
        self.beat(3)
        self.assertTrue(any(x.startswith(f'【{LEAD}') and '上次你说要跟进当前项目进展，我已经核对完了。' in x for x in self.owner_saw()[n0:]), self.owner_saw()[n0:])
        n1 = len(self.owner_saw())
        self.say(f'{LEAD}：现在做到哪了？')
        self.assertTrue(any(f'{self.t.ref(t)} 现在' in x for x in self.owner_saw()[n1:]), '只问进度：服务回一句进度：' + json.dumps(self.owner_saw()[n1:], ensure_ascii=False))
        self.assertFalse([x for t in self.lead_rounds() for x in self.t.inbox_items(t['id']) if x['text'] == '现在做到哪了？'], '问进度不进收件箱')

    def test_asking_progress_with_an_extra_instruction_reaches_the_lead_whole(self):
        """来自：2026-12-09 Devin 对上面一幕的审查。主人说“现在做到哪了？顺便把结果发我一份”：原来前半句是进度问法，服务自己回一句进度，
        后半句“顺便把结果发我一份”没进负责人的收件箱。现在整句逐字进负责人的收件箱、带主人身份，服务不替它答；只问进度的“现在做到哪了？”照旧由服务回。"""
        words = '现在做到哪了？顺便把结果发我一份'
        self.say(f'{LEAD}：{words}')
        own = [(x['text'], self.t.personal(x)) for t in self.lead_rounds() for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual(own, [(words, True)], self.table())
        self.assertFalse([x for x in self.owner_saw() if '进展记录' in x], '服务不替负责人答：' + json.dumps(self.owner_saw(), ensure_ascii=False))
        t = self.lead_rounds()[-1]; n1 = len(self.owner_saw())
        self.say(f'{LEAD}：现在做到哪了？')
        self.assertTrue(any(f'{self.t.ref(t)} 现在' in x for x in self.owner_saw()[n1:]), '只问进度：服务回一句进度：' + json.dumps(self.owner_saw()[n1:], ensure_ascii=False))
        self.assertFalse([x for x in self.t.inbox_items(t['id']) if x['text'] == '现在做到哪了？'], '问进度不进收件箱')

# ================= 十一、主人接着对负责人说、问进度、记错了要挪（任务树 MR3） =================
class NeedAttributionDay(Day):
    def _two_requests(self):
        """主人对负责人连说两句：第一句成一件需求和它下面的一轮，第二句记到同一件需求上。返回 (需求根, 负责人的那一轮)。"""
        self.say(f'{LEAD}：把登录改成手机号')
        t = self.lead_rounds()[-1]; root = self.t.root_task(t)
        n0 = len(self.owner_saw())
        self.say(f'{LEAD}：验证码改用阿里云的')
        return root, t, n0

    def test_a_second_request_to_the_lead_is_recorded_on_the_need_and_progress_is_answered_from_the_tree(self):
        """来自：任务树约定 2.8 的 G 行、2.9（MR3）。主人先说“负责人：把登录改成手机号”，接着说“负责人：验证码改用阿里云的”：
        话直接交给负责人，就是记到它当前所在的那件需求：原话进这件需求、回执末尾写“记到 短名#R o2”，主控没被起。
        再问“负责人：现在做到哪了？”：服务照任务树答（先说这一件的状态，再列它所在的需求和树，末尾是最近一份报告的结论），不建任务、不进收件箱。"""
        root, t, n0 = self._two_requests()
        root = self.t.load(root['id'])
        self.assertEqual([x['text'] for x in root['need']['origin']], ['把登录改成手机号', '验证码改用阿里云的'], self.table())
        self.assertTrue(any(f"记到 {self.t.ref(root)} o2" in x for x in self.owner_saw()[n0:]), '回执末尾写记到了哪：' + json.dumps(self.owner_saw()[n0:], ensure_ascii=False))
        own = [x['text'] for x in self.t.inbox_items(t['id']) if x['kind'] == '指令' and self.t.personal(x)]
        self.assertEqual(own, ['把登录改成手机号', '验证码改用阿里云的'], self.table())
        tasks, inboxes, n1 = len(self.t.all_tasks()), self.inbox_texts(), len(self.owner_saw())
        self.say(f'{LEAD}：现在做到哪了？')
        got = self.owner_saw()[n1:]
        self.assertTrue(any(x.startswith(f'{self.t.ref(t)} 现在') and self.t.ref(root) in x and '最近' in x for x in got), '照任务树答：' + json.dumps(got, ensure_ascii=False))
        self.assertEqual(len(self.t.all_tasks()), tasks, '问进度不建任务')
        self.assertEqual(self.inbox_texts(), inboxes, '问进度不进收件箱')
        self.assertEqual(self.t.load(t['id'])['status'], t['status'], '没有叫醒它')

    def test_a_line_recorded_on_the_wrong_need_is_moved_and_both_sides_keep_the_record(self):
        """来自：任务树约定 2.8“挂错了怎么改”（MR3）。主人说的第二句其实是另一件事：`/task move 短名#R o2 new` 把它分出去成一件新需求——
        原处标“已转到”、新需求里标“移自”，文字两边都在；原来在办的那一轮收一条署名服务的“别按它办”，没有被打断。
        再 `/task void 新需求 o1`：那条标“已作废”，原文还留着，`/tree` 里看得到。"""
        root, t, n0 = self._two_requests()
        out = self.say(f'/task move {self.t.ref(root)} o2 new')
        self.assertTrue(any('新需求' in x for x in self.owner_saw()[n0:]), self.owner_saw()[n0:])
        roots = [x for x in self.t.all_tasks() if x.get('kind') == '需求']
        self.assertEqual(len(roots), 2, self.table())
        old, new = self.t.load(root['id']), [x for x in roots if x['id'] != root['id']][0]
        self.assertEqual(old['need']['origin'][1]['text'], '验证码改用阿里云的'); self.assertEqual(old['need']['origin'][1]['moved_to'], f"{self.t.ref(new)} o1")
        self.assertEqual(new['need']['origin'][0]['text'], '验证码改用阿里云的'); self.assertEqual(new['need']['origin'][0]['moved_from'], f"{self.t.ref(old)} o2")
        self.assertTrue(any(x['kind'] == '留言' and '别按它办' in x['text'] for x in self.t.inbox_items(t['id'])), self.table())
        self.assertEqual(self.t.load(t['id'])['status'], t['status'], '原来那一轮没有被叫醒、没有被打断')
        n1 = len(self.owner_saw())
        self.say(f'/task void {self.t.ref(new)} o1')
        self.assertTrue(any('已作废' in x for x in self.owner_saw()[n1:]), self.owner_saw()[n1:])
        self.say(f'/tree {self.t.ref(new)}')
        shown = [x for x in self.owner_saw()[n1:] if '主人原话' in x]
        self.assertTrue(shown and '验证码改用阿里云的（已作废' in shown[-1] and '移自' in shown[-1], json.dumps(self.owner_saw()[n1:], ensure_ascii=False))

# ================= 十二、主人原话很长、追加很多、任务重做以后，干活的成员第一条提示里看得到主人首条原话（任务树 MR4） =================
class LongWordsRedoDay(Day):
    def block(self, prompt):
        """第一条提示里的 [来龙去脉] 块：从标记起，到第一个空行或下一行“仓库：”止。"""
        i = prompt.find('[来龙去脉]')
        self.assertGreaterEqual(i, 0, '第一条提示里要有这一块：' + prompt[:600])
        ends = [j for j in (prompt.find('\n\n', i), prompt.find('\n仓库：', i)) if j > i]
        return prompt[i:min(ends)] if ends else prompt[i:]

    def test_after_many_appends_and_a_redo_the_worker_sees_the_owners_first_words_in_its_first_prompt(self):
        """来自：任务树约定 2.6、2.7 和主幕僚裁定（MR4 审查后 2）。审查发现：原话很长、沿途追加很多、任务重做以后，第一条提示里的 [来龙去脉]
        让追加和报告先占预算，主人首条原话只剩前几十个字。这里走主人看得到的全过程：主人对负责人说一句很长的需求、又对着这件活追加很多句；
        负责人派一件活、做完；主人 /task redo。重做出来的那件真开工：第一条提示里主人首条原话一字不少、排在重做报告前面，报告后面写明全文在哪，
        整块不超过 2000 字；全文在它任务目录的 need.txt 里。"""
        first = '把登录改成手机号，' + '验证码走阿里云、旧的账号密码入口都去掉，' * 12
        self.turns([('好，交给负责人。', [(['handoff', '--to', LEAD, '--title', '登录改用手机号'], '')])])
        self.say(first)
        lead = next(t for t in self.lead_rounds() if (t.get('tree') or {}).get('root'))   # 这次转交出来的那一轮（在需求根下）
        adds = [f'追加第{i + 1}句：错误提示全部用中文，' + '丁' * 40 for i in range(8)]
        for x in adds: self.say(f'{self.t.ref(lead)} {x}')
        more = [f'注册页也要用手机号，第{i + 1}次补充。' for i in range(4)]
        for x in more: self.say(f'{LEAD}：{x}')
        root = self.t.root_task(lead)
        self.assertEqual([o['text'] for o in root['need']['origin']], [first] + more, '前提：首条和后补的 4 句记在这件需求上：' + self.table())
        self.assertEqual([a['text'] for a in self.t.load(lead['id']).get('adds') or []], adds, '前提：对着这件活追加的 8 句记在它那一轮的沿途追加里：' + self.table())
        _head, outs = self.lead_speaks(dispatch(self.e.repo, '改验证码', '把验证码接上，旧的账号密码入口都去掉。'))
        self.assertTrue(outs and all('ok' in o for o in outs), outs)
        self.script_reply(lead['id'], '好，已经安排下去了。')
        self.assertEqual(self.run_task(lead)['status'], 'done', self.t.events(lead['id']))
        self.beat(3)
        sub = [t for t in self.t.all_tasks() if t.get('title') == '改验证码' and t.get('member') and t['member'] != LEAD]   # 需求根不挂成员，不算
        self.assertEqual(len(sub), 1, self.table())
        sub = self.t.load(sub[0]['id'])
        self.assertEqual(sub['status'], 'running', '派出去的活后台开工' + self.table())
        self.script_reply(sub['id'], '验证码接好了，旧入口去掉了。')
        self.assertEqual(self.run_task(sub)['status'], 'done', self.t.events(sub['id']))
        self.beat(3)
        for woke in [x for x in self.lead_rounds() if x['status'] == 'running']:   # 下级的完成叫醒负责人：让它收完，腾出名额
            self.script_reply(woke['id'], '收到。')
            self.assertEqual(self.run_task(woke)['status'], 'done', self.t.events(woke['id']))
        self.say(f'/task redo {self.t.ref(sub)}')
        made = [t for t in self.t.all_tasks() if t.get('redo_of') == sub['id']]
        self.assertEqual(len(made), 1, self.table())
        made = self.t.load(made[0]['id'])
        self.beat(3)
        self.assertEqual(self.t.load(made['id'])['status'], 'running', '重做出来的那件要真开工：' + self.table())
        self.script_reply(made['id'], '重做完了，这次全接上了。')
        self.assertEqual(self.run_task(self.t.load(made['id']))['status'], 'done', self.t.events(made['id']))
        calls = self.claude_prompts()
        prompts = [s for s in calls if f'[长任务 {self.t.ref(made)}]' in s[:200]]
        self.assertEqual(len(prompts), 1, '假 Claude 要收到这一件的第一条提示：' + json.dumps([s[:80] for s in calls], ensure_ascii=False))
        head = self.block(prompts[0])
        self.assertIn(first, head, '主人首条原话一字不少：' + head[:900])
        self.assertLess(head.index(first), head.index('重做自 '), '首条排在重做报告前面')
        self.assertIn('重做自 ' + self.t.ref(sub), head)
        self.assertTrue(head.rstrip().endswith('全文在 tasks.py need 的末尾'), '重做那一行后面写明全文在哪：' + head[-200:])
        self.assertLessEqual(len(head), 2000, '整块不超过 2000 字')
        body = (self.e.inst / 'state' / 'tasks' / str(made['id']) / 'need.txt').read_text(encoding='utf-8')
        for x in [first] + more + adds: self.assertIn(x, body, 'need.txt 里全文都在：' + x[:12])

# ================= 十三、下级的定时日报完成 → 回报交给闲着的负责人 → 负责人起一轮 =================
class ScheduledReportDay(Day):
    def test_subordinate_daily_report_reaches_the_idle_lead_whose_round_runs_and_returns_to_the_owner(self):
        """来自：2026-12-10 线上事故（两个项目里的 4 个任务）。下级成员的定时日报跑完，回报交给闲着的项目负责人，负责人就起一轮：
        这一轮的来源只记了渠道、没有聊天，一开跑就 KeyError 'chat_type'，服务再发失败通知又 KeyError，重试 20 次后丢弃，主人只看到“失败：'chat_type'”。
        这里走全：定时日报真跑完 → 回报叫醒闲着的负责人、起一轮（来源是成员交来的话，回报去处是主人私聊）→ 这一轮正常跑完 → 它的话交到主人私聊。"""
        ctx = {'by': '主人', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {'owner': True, 'private': True, 'name': '小王'}}
        ok, msg = self.M.command(self.me, 'member', dict(do='add', name='日报员', repo=str(self.e.repo), intro='每天报一次进展', objective='写日报'), ctx)
        self.assertTrue(ok, msg)
        made = []
        ev = self.e.ev('建个定时任务')
        ok, msg = self.b.sch.create(self.me, {'仓库': str(self.e.repo), '时间表': '每天 18:00', '名字': '日报', '标题': '写日报', '任务书': '把今天的进展写成日报', '范围-工具': 'Read Grep'},
                                    {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'chat_id': ev['chat_id'], 'chat_type': 'p2p', 'key': self.b.session_key(ev)}}, made)
        self.assertTrue(ok, msg)
        sc = made[-1]; sc['member'] = '日报员'; self.b.sch.save(sc)
        sc = self.b.sch.by_ref(sc['ref']); sc['next'] = time.time() - 1; self.b.sch.save(sc)
        self.b.sch.tick(self.me, now=time.time() + 5)
        daily = [t for t in self.t.all_tasks() if t.get('member') == '日报员']
        self.assertEqual(len(daily), 1, self.table())
        daily = self.t.load(daily[0]['id'])
        self.script_reply(daily['id'], '日报：今天改了三处，都验过了。')
        self.assertEqual(self.run_task(daily)['status'], 'done', self.t.events(daily['id']))
        self.assertEqual(len(self.lead_rounds()), 0, '负责人这时闲着')
        n0 = len(self.owner_saw())
        self.beat(3)
        rounds = self.lead_rounds()
        self.assertEqual(len(rounds), 1, '下级的完成交给闲着的负责人，起一轮' + self.table())
        woke = self.t.load(rounds[0]['id'])
        self.assertTrue(any('今天改了三处' in x['text'] for x in self.t.inbox_items(woke['id'])), self.table())
        self.assertNotEqual(woke['status'], 'failed', '这一轮不能一开跑就失败：' + json.dumps(self.t.events(woke['id']), ensure_ascii=False) + self.table())
        self.script_reply(woke['id'], '日报收到了：今天的三处改动都验过了，明天接着做剩下的。')
        self.assertEqual(self.run_task(woke)['status'], 'done', json.dumps(self.t.events(woke['id']), ensure_ascii=False) + self.table())
        self.beat(3)
        seen = self.owner_saw()[n0:]
        self.assertTrue(any(x.startswith(f'【{LEAD}】\n') and '明天接着做剩下的' in x for x in seen), '负责人的话交到主人私聊：' + json.dumps(seen, ensure_ascii=False) + self.table())
        self.assertFalse(any("'chat_type'" in x for x in seen), json.dumps(seen, ensure_ascii=False))


# ================= 十三、负责人任务不按单任务预算截停 =================
class LeadBudgetDay(Day):
    def cost_file(self, tid, usd):
        """给这一件任务的假智能体排累计花费；它排到或超过命令行上限时会像真 CLI 一样截停。"""
        self.e.fake_state.mkdir(parents=True, exist_ok=True)
        (self.e.fake_state / f'cost-{tid}.txt').write_text(str(usd), encoding='utf-8')

    def call_of(self, tid):
        hits = []
        for f in self.e.fake_state.glob('call*.json'):
            c = json.loads(f.read_text(encoding='utf-8'))
            if c.get('env', {}).get('FCB_TASK_ID') == str(tid): hits.append(c)
        self.assertTrue(hits, f'夹具：没有 {tid} 的开工记录')
        return hits[-1]

    def test_lead_task_spends_past_the_old_one_dollar_estimate_and_member_tasks_keep_the_default_checkpoint(self):
        """来自：2026-12-10 主人原话“我们之前就说了，预算这个东西是不是在负责人这个层级不应该设置或者设置的直接宽泛一些？”；
        现场是 scrm 负责人接“SCRM 复工：旧问题核对 + 三个大缺口”，服务按同类中位数给了 1 美元，负责人交回 BLOCKED。
        回放：同类旧活仍便宜、负责人这一轮花到 1 美元以上；它不能带 --max-budget-usd、不能进检查点；普通成员任务没明写预算时检查点仍是默认的 20。"""
        quote = '我们之前就说了，预算这个东西是不是在负责人这个层级不应该设置或者设置的直接宽泛一些？'
        words = quote + '\nSCRM 复工：旧问题核对 + 三个大缺口'
        for i in range(2): self.e.task(title=f'便宜的同类旧活{i}', status='done', cost=0.6, model='sonnet', role='开发')
        title = 'SCRM 复工：旧问题核对 + 三个大缺口'
        self.turns([('好，交给负责人。', [(['handoff', '--to', LEAD, '--title', title], '')])])
        self.say(words)
        rounds = self.lead_rounds()
        self.assertEqual(len(rounds), 1, self.table())
        lead = self.t.load(rounds[0]['id'])
        self.assertFalse(lead.get('budget')); self.assertFalse(lead.get('checkpoint'))
        head, outs = self.lead_speaks(dispatch(self.e.repo, '核对旧问题', '核对旧问题清单，验证用 true 跑过就算成。'))
        self.assertTrue(outs and all('ok' in o for o in outs), outs)
        self.script_reply(lead['id'], '已派出 1 件，等你定 0 件事。')
        self.cost_file(lead['id'], 1.2)
        n0 = len(self.owner_saw())
        done = self.run_task(lead)
        self.assertEqual(done['status'], 'done', self.t.events(lead['id']))
        self.assertGreater(done.get('cost') or 0, 1)
        self.assertFalse(done.get('checkpoint'))
        argv = self.call_of(lead['id'])['argv']
        self.assertNotIn('--max-budget-usd', argv)
        self.beat(3)
        seen = self.owner_saw()[n0:]
        self.assertTrue(any('已派出 1 件，等你定 0 件事。' in x for x in seen), json.dumps(seen, ensure_ascii=False))
        self.assertFalse(any('BLOCKED' in x or '到检查点' in x for x in seen), json.dumps(seen, ensure_ascii=False))
        sub = [t for t in self.t.all_tasks() if t.get('title') == '核对旧问题' and t.get('member') and t['member'] != LEAD]
        self.assertEqual(len(sub), 1, self.table())
        sub = self.t.load(sub[0]['id'])
        self.assertEqual(sub.get('budget'), float(self.t.T['budget_default']))
        self.assertIn('默认检查点', sub.get('budget_why') or '')
        if sub['status'] in ('approved', 'running'):
            sub = self.run_task(sub)
            self.assertEqual(sub['status'], 'done', self.t.events(sub['id']))
            a = self.call_of(sub['id'])['argv']
            self.assertIn('--max-budget-usd', a)
            self.assertEqual(a[a.index('--max-budget-usd') + 1], f"{float(self.t.T['budget_default']):.2f}")


if __name__ == '__main__':
    unittest.main()
