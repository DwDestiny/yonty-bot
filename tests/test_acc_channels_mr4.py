"""渠道层 MR4（提问模型、卡片收进渠道层）验收：只按 contract.frozen.md §4“验收用的公开入口”和 MR4 第 1–9 条写，不看实现。

Input:  test_accept_flow.Inst 的临时实例。开了假 IM 的（channels.fake.enabled=true）从 E12 收发，按钮点击走 E9；飞书、企微“与迁移前相同”的外发
        看假传输录下的 lark-cli 参数、stdin 和网关指令。期望值是 2026-12-08 在主干（MR1 合并后，ca8ec35）上先录下的
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试；先于实现写，写的时候在主干上 7 条红（都是假 IM 上该发卡片的）、15 条绿；不联网，不连 IM，不起任何智能体
"""
import json
import logging
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_acc_noclaude_chat as NC  # noqa: E402
import bases as TB  # noqa: E402
from bases import OWNER  # noqa: E402

MATE = A.MATE
CHAT = 'oc_p'   # 主人在假 IM 里的私聊
# “与迁移前相同”的期望：主干上（MR1 合并后）录下的外发，逐字。
MEMBERS_TEXT = ('成员：要直接跟某位成员说，发 “成员名：内容”，或 `/talk 成员名`。\n项目 proj：\n'
                '· 负责人：测试用的项目负责人。项目 proj，主负责人；现在：空闲；名字还是服务起的占位名，可以用 `/member rename` 起个名字')
PROJECTS_TEXT = '项目：\n· proj：主负责人 负责人；成员 1 个；仓库 <工作目录>/proj；在跑 0 个'
PERM_TEXT = ('【权限请求 {pid} · 改配置】同事想改配置\n'
             '回 /allow {pid} 允许一次，/always {pid} 总是允许（主控以后同类的不再问），/deny {pid} 拒绝。1 天内没回自动拒绝并挂起，之后还能补批。\n要不要批\n第二行')
WECOM_PERM_TEXT = ('【权限请求 {pid} · 改配置】同事想改配置\n'
                   '回 /allow {pid} 允许一次，/deny {pid} 拒绝。1 天内没回自动拒绝并挂起，之后还能补批。\n要不要批')
# 权限卡片上的三个按钮：名字、样式、对应的选择。按钮值是 {"perm", "c", "n"}，和迁移前一样。
BUTTONS = (('允许一次', 'primary', 'once'), ('总是允许', 'default', 'always'), ('拒绝', 'danger', 'deny'))
CHOICE_OF = dict((name, choice) for name, _, choice in BUTTONS)


class Tail(logging.Handler):
    """跟着听实例的日志：记下 (级别, 内容)。一个测试进程里 logging.basicConfig 只配一次，实例目录下的日志文件只有头一个实例写得到，所以直接听 logger。"""
    def __init__(self):
        super().__init__(level=logging.INFO)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelname, record.getMessage()))


def listen(test, b):
    """让测试能看实例的日志：test.tail.rows 是 [(级别, 内容)]。"""
    test.tail = Tail(); b.log.addHandler(test.tail); test.addCleanup(b.log.removeHandler, test.tail)


def ignored(test, n=0):
    """第 n 条日志起，记下没办的点击、没认的菜单键的日志行。句子只要求记日志，不限级别。"""
    return [m for _, m in test.tail.rows[n:] if 'ignored' in m.lower()]


def buttons(card):
    """卡片里的按钮：[(名字, 样式, 按钮值)]，按出现的先后。"""
    out = []
    def walk(node):
        if isinstance(node, dict):
            if node.get('tag') == 'button':
                out.append((node['text']['content'], node['type'], node['behaviors'][0]['value']))
            for v in node.values(): walk(v)
        elif isinstance(node, list):
            for v in node: walk(v)
    walk(card)
    return out


def record_updatable_agent(inst):
    """造场景：实例自己的版本记录里 agy 有新版（state/agents-versions.json），/agents 才有“更新”可点。"""
    now = time.time()
    (inst.inst / 'state' / 'agents-versions.json').write_text(json.dumps(
        {'agents': {'agy': {'installed': '1.0.0', 'latest': '2.0.0', 'checked': now}}, 'last': now}), encoding='utf-8')


class FakeBase(NC.Base):
    """没装 Claude 那份验收的底座（临时实例），只多开假 IM。造场景用夹具和实例自己的任务模块；断言只经 E1、E2、E9、E10、E12。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER}

    def setUp(self):
        super().setUp()
        self.fake = self.b.channels.get("fake")   # E1、E12
        self.tk, self.P = self.t._me(), self.t._mod('perms')
        listen(self, self.b)

    def receive(self, text, **kw):
        """主人从假 IM 发一句（E12）。"""
        kw.setdefault('sender', OWNER); kw.setdefault('chat', CHAT); kw.setdefault('chat_type', 'p2p')
        self.fake.receive(text, **kw); self.e.drain()

    def out(self, op=None, mid=None):
        """假 IM 里 bot 发出的话（E12 的 outbox），“在想”不算；可以只看某种操作、只看改哪条原消息的。"""
        return [r for r in self.fake.outbox() if r.get('op') not in ('thinking_on', 'thinking_off')
                and (op is None or r.get('op') == op) and (mid is None or r.get('message_id') == mid)]

    def cards_ready(self):
        """卡片可用（E9 的 b.cards_on() 为真）。夹具层照 test_perms.CardTest 的办法拨：收回调的进程起来了、发卡片拿得到消息 ID。"""
        self.b.lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(
            returncode=0, stdout=json.dumps({'data': {'message_id': 'om_card1', 'chat_mode': 'p2p'}}), stderr='')
        self.b.CARD_READY['at'] = time.time(); self.addCleanup(self.b.CARD_READY.update, at=0)
        self.assertTrue(self.b.cards_on(), '这场要卡片可用')

    def cards_off(self):
        """卡片不可用：假 IM 的能力表里关掉，收回调的进程也没起来（E9 的 b.cards_on() 为假）。"""
        self.fake.caps.cards = False
        self.b.CARD_READY['at'] = 0
        self.assertFalse(self.b.cards_on(), '这场要卡片不可用')

    def perm(self, **kw):
        """记一条从假 IM 来的权限请求：主体是主控，能“总是允许”，一秒就超时的另传 ttl_s。返回 (请求, 编号)。"""
        t = self.e.task(status='pending', title='办证书')
        kw.setdefault('subject', '主控'); kw.setdefault('can_always', True); kw.setdefault('channel', 'fake')
        st, pid = self.P.ask(self.tk, '改配置', '同事想改配置', kw.pop('lines', ['要不要批', '第二行']),
                             {'type': 'task', 'ref': str(t['id'])}, **kw)
        self.assertEqual(st, 'pending', '这场要一条等主人定的请求')
        return self.P.get(self.tk, pid), pid

    def sent_perm(self, **kw):
        """记一条请求并发给主人（E10 的 b.perm_send）。返回 (发完以后的请求, 编号)。"""
        x, pid = self.perm(**kw)
        self.assertTrue(self.b.perm_send(self.P.get(self.tk, pid)), '请求要发得出去')
        return self.P.get(self.tk, pid), pid

    def option(self, mid, label):
        """卡片上叫这个名字的选项是第几个（E12 的 click 收 1 起始的选项序号）。"""
        asks = [r for r in self.out('ask') if r['message_id'] == mid]
        self.assertEqual(len(asks), 1, f'这条原消息上要有一张提问卡片：{self.fake.outbox()!r}')
        hits = [i for i, o in enumerate(asks[0]['question']['options'], 1) if o.get('label') == label]
        self.assertEqual(len(hits), 1, f'卡片上要有一个“{label}”按钮：{asks[0]["question"]!r}')
        return hits[0]

    def texts_to(self, user):
        """发给某个人（按用户 ID）的文字：假 IM 的 outbox 里的，和假传输录下的 lark-cli 调用（按 --user-id 发）里的。"""
        out = [str(r['text']) for r in self.out() if r.get('user_id') == user]
        for kind, args_json, text in self.e.sent:
            args = json.loads(args_json) if kind == 'lark' else []
            if '+messages-send' in args and '--user-id' in args and args[args.index('--user-id') + 1] == user: out.append(text)
        return out

    def sends(self):
        """发出去了几条：假 IM 的 outbox 和假传输的录音一起数。"""
        return len(self.out()) + len(self.e.sent)


class QuestionTest(FakeBase):
    """MR4 第 1、2、3、9 条：权限请求在假 IM 上的卡片和文字版。【E10、E12】"""

    def test_same_question_is_a_card_when_cards_available_and_text_when_not(self):
        self.cards_ready()
        x, pid = self.sent_perm()
        self.assertEqual((x['status'], x['how']), ('pending', 'card'), '卡片可用时发卡片')
        asks = self.out('ask')
        self.assertEqual(len(asks), 1, '卡片可用时发的是一张提问卡片，不发文字版：' + repr(self.fake.outbox()))
        q = asks[0]['question']
        self.assertEqual((asks[0]['message_id'], q.get('kind'), q.get('id')), (x['mid'], 'perm', pid), '提问的编号就是请求的编号，发了卡片记下的就是这条消息')
        self.assertEqual([(o.get('label'), o.get('kind'), o.get('value')) for o in q['options']],
                         [(label, kind, {'perm': pid, 'c': c, 'n': x['nonce']}) for label, kind, c in BUTTONS], '带“允许一次 / 总是允许 / 拒绝”三个按钮，按钮值和迁移前一样')
        self.assertEqual([r for r in self.out() if r['op'] != 'ask'], [], '发了卡片就不另发文字版')
        self.cards_off()   # 同一条提问，卡片不可用了
        self.assertTrue(self.b.perm_send(self.P.get(self.tk, pid)), '卡片不可用时请求也要发得出去')
        x = self.P.get(self.tk, pid)
        self.assertEqual((x['status'], x['how']), ('pending', 'text'), '卡片不可用时发文字版')
        texts = [r['text'] for r in self.out() if r['op'] != 'ask']
        self.assertEqual(len(texts), 1, '文字版只发一条：' + repr(self.fake.outbox()))
        self.assertEqual(sorted(str(texts[0]).splitlines()), sorted(self.P.text_of(self.tk, x).splitlines()), '文字版的每一行都在今天的文字里找得到（perms.text_of）')
        self.assertEqual(texts[0], PERM_TEXT.format(pid=pid), '文字版和迁移前逐字相同')

    def test_text_version_is_sent_when_cards_are_off_from_the_start(self):
        self.cards_off()
        x, pid = self.sent_perm()
        self.assertEqual((x['status'], x['how']), ('pending', 'text'))
        self.assertEqual(self.out('ask'), [], '卡片不可用就不发卡片')
        rows = [r for r in self.out() if r.get('user_id') == OWNER or r.get('to') == OWNER]
        self.assertEqual([r['text'] for r in rows], [PERM_TEXT.format(pid=pid)], '主人收到一条文字版，就是 perms.text_of')

    def test_deciding_turns_the_card_into_a_result_line(self):
        self.cards_ready()
        for verb, status, word in (('allow', 'allowed', '允许一次'), ('deny', 'denied', '拒绝')):
            with self.subTest(verb=verb):
                n = len(self.out('ask'))   # outbox 是记录，前面的子例发的卡片还在：只数本子例发出的
                x, pid = self.sent_perm()
                mid = x['mid']
                self.receive(f'/{verb} {pid}')
                self.assertEqual(self.P.get(self.tk, pid)['status'], status, f'/{verb} 把请求定下来')
                done = self.out('resolve', mid)
                self.assertEqual(len(done), 1, f'{verb} 之后原卡片改成结果行：{self.fake.outbox()!r}')
                self.assertEqual((str(done[0]['text']).count('\n'), str(done[0]['text']).strip() != ''), (0, True), '结果是一行')
                self.assertIn(word, done[0]['text'])
                self.assertEqual(len(self.out('ask')), n + 1, '定了以后不另发一张卡片')

    def test_click_allow_makes_the_request_allowed_like_a_real_card(self):
        self.cards_ready()
        x, pid = self.sent_perm()
        mid = x['mid']
        self.fake.click(mid, self.option(mid, '允许一次'), by=OWNER)   # 主人点“允许一次”
        self.e.drain()
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'allowed', '点了“允许一次”权限请求变成 allowed')
        self.assertEqual(len(self.out('resolve', mid)), 1, '和真卡片的点击结果相同：原卡片改成结果行')
        self.assertTrue([t for t in self.texts_to(OWNER) if '允许一次' in t], '和真卡片的点击结果相同：主人收到办的结果：' + repr(self.fake.outbox()))

    def test_with_cards_off_the_request_goes_as_text_and_allow_still_decides_it(self):
        self.cards_off()
        x, pid = self.sent_perm()
        self.assertEqual(x['how'], 'text')
        self.receive(f'/allow {pid}')
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'allowed', '/allow pN 照样能定')
        self.assertTrue([r for r in self.out() if r['op'] != 'ask' and r.get('to') == CHAT and pid in str(r.get('text'))], '服务回一句定了的结果')

    def expire(self):
        """记一条一秒就超时的请求并发给主人，等它超时后拨一拍（E10 的 b.perm_tick）。返回 (请求, 编号)。"""
        x, pid = self.sent_perm(ttl_s=1)
        time.sleep(1.3)
        self.b.perm_tick()
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'expired', '拨一拍后超时的请求自动拒绝')
        return self.P.get(self.tk, pid), pid

    def test_timeout_of_a_card_updates_the_card(self):
        self.cards_ready()
        x, pid = self.expire()
        self.assertEqual(x['how'], 'card', '这场是卡片发的')
        done = self.out('resolve', x['mid'])
        self.assertEqual(len(done), 1, '卡片发的超时：改卡片：' + repr(self.fake.outbox()))
        self.assertIn('超时没人定，自动拒绝并挂起', done[0]['text']); self.assertIn('还能补批', done[0]['text'])
        self.assertEqual([r for r in self.out() if r['op'] != 'ask' and r.get('user_id') == OWNER], [], '卡片发的超时不另发文字')

    def test_timeout_of_a_text_sends_a_follow_up_and_leaves_the_original_alone(self):
        self.cards_off()
        x, pid = self.expire()
        self.assertEqual(x['how'], 'text', '这场是文字发的')
        self.assertEqual(self.out('resolve'), [], '文字发的超时：不动原消息')
        follow = [t for t in self.texts_to(OWNER) if t != self.P.text_of(self.tk, x)]
        self.assertEqual(len(follow), 1, '文字发的超时：另发一条补批提示：' + repr(self.fake.outbox()))
        self.assertIn('超时没人定，自动拒绝并挂起', follow[0]); self.assertIn('还能补批', follow[0]); self.assertIn(f'/allow {pid}', follow[0])

    def test_permission_clicks_that_fail_the_checks_are_ignored_and_logged(self):
        self.cards_ready()
        x, pid = self.sent_perm()
        mid = x['mid']
        once = {'perm': pid, 'c': 'once', 'n': x.get('nonce')}   # 权限按钮的值，和迁移前一样
        n = len(self.tail.rows)
        self.fake.click(mid, once, by=MATE)                                   # 不是主人本人点的
        self.fake.click(mid, {'perm': pid, 'c': 'once', 'n': 'wrong'}, by=OWNER)   # 随机码不对
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'pending', '核对不过的点击一律不办')
        self.assertEqual(self.out('resolve', mid), [])
        self.assertGreaterEqual(len(ignored(self, n)), 2, '核对不过的点击每次都记日志：' + repr(self.tail.rows[n:]))


class ButtonTest(FakeBase):
    """MR4 第 5 条：值是 {"cmd": …} 的按钮。【E9 → E2、E12】"""

    def test_cmd_button_only_whitelisted_and_acts_as_a_message_from_the_clicker(self):
        self.cards_ready()
        self.receive('/help')
        asks = self.out('ask')
        self.assertTrue(asks, '卡片可用时 /help 的“更多”是一张带命令按钮的提问卡片：' + repr(self.out()))
        mid, options = asks[-1]['message_id'], asks[-1]['question']['options']
        cmd = next(i for i, o in enumerate(options, 1) if isinstance(o.get('value'), dict) and o['value'].get('cmd'))
        seen, orig = [], self.b.dispatch
        self.b.dispatch = lambda ev: (seen.append(dict(ev)), orig(ev))[1]   # 只看合成的那条消息是不是走了这个公开入口
        self.addCleanup(setattr, self.b, 'dispatch', orig)
        n = len(self.out())
        self.fake.click(mid, {'cmd': 'rm -rf /'}, by=OWNER)
        self.assertEqual((seen, len(self.out()) - n), ([], 0), '白名单外的按钮不执行')
        click = self.fake.click(mid, cmd, by=OWNER)
        self.e.drain()
        self.assertEqual(len(seen), 1, '点一下等于那个人在那个私聊里发了一条消息')
        msg = seen[0]
        self.assertEqual((msg['channel'], msg['message_id'], msg['reply_chat']), ('fake', 'card-' + click['event_id'], CHAT), '合成消息的渠道是卡片所在的渠道、编号是 card-<event_id>、按 reply_chat 回话')
        self.assertEqual((msg['sender_id'], msg['chat_type'], msg['content']), (OWNER, 'p2p', options[cmd - 1]['value']['cmd']), '发的人、在哪个私聊、发的是哪条命令都取点击和按钮上的')
        self.assertTrue([r for r in self.out()[n:] if r['op'] != 'ask' and r.get('chat_id') == CHAT and r.get('text')], '回话发到 reply_chat 指的那个聊天：' + repr(self.out()[n:]))


class RosterTest(FakeBase):
    """MR4 第 6 条：/members、/projects 在假 IM 上发卡片还是文字。【E2、E12】"""

    def test_card_available_sends_cards_and_the_members_card_has_a_talk_button(self):
        self.cards_ready()
        self.receive('/members')
        asks = self.out('ask')
        self.assertEqual(len(asks), 1, '卡片可用时 /members 发卡片：' + repr(self.out()))
        self.assertEqual([(o.get('label'), o.get('value')) for o in asks[0]['question']['options']], [('对话', {'talk': '负责人'})], '成员卡片带“对话”按钮，按钮值就是成员名')
        self.assertEqual([r for r in self.out() if r['op'] != 'ask' and r.get('to') == CHAT], [], '发了卡片就不另发文字版')
        self.receive('/projects')
        self.assertEqual(len(self.out('ask')), 2, '卡片可用时 /projects 也发卡片：' + repr(self.out()))

    def test_card_unavailable_sends_the_text_recorded_before_migration(self):
        self.cards_off()
        self.receive('/members'); self.receive('/projects')
        self.assertEqual(self.out('ask'), [], '卡片不可用就不发卡片')
        self.assertEqual([r['text'] for r in self.out()], [MEMBERS_TEXT, PROJECTS_TEXT], '/members、/projects 的文字和迁移前逐字相同')


class AgentsCardTest(FakeBase):
    """MR4 第 7 条：/agents 在假 IM 上。【E2、E12】"""

    def test_update_card_is_sent_beside_the_text(self):
        self.cards_ready(); record_updatable_agent(self.e)
        self.receive('/agents')
        asks = self.out('ask')
        self.assertEqual(len(asks), 1, '有能更新的程序时另发一张卡片：' + repr(self.out()))
        self.assertEqual([(o.get('label'), o.get('value')) for o in asks[0]['question']['options']], [('更新', {'agent_update': 'agy'})], '卡片带“更新”按钮')
        texts = [r['text'] for r in self.out() if r['op'] != 'ask']
        self.assertEqual(len(texts), 1, '/agents 的文字照旧发'); self.assertIn('2.0.0', texts[0])

    def test_text_is_still_sent_when_the_card_cannot_go_out(self):
        self.cards_ready(); record_updatable_agent(self.e)
        fake, ask = self.fake, self.fake.ask
        def failing(q, to, key=None):   # 只让这一张卡片发不出去（假 IM 的失败注入）
            fake.fail_next = True
            try: return ask(q, to, key=key)
            finally: fake.fail_next = False
        fake.ask = failing
        self.receive('/agents')
        self.assertEqual(self.out('ask'), [], '卡片发不出去')
        texts = [r['text'] for r in self.out() if r['op'] != 'ask']
        self.assertEqual(len(texts), 1, '卡片发不出来不影响后面的文字：' + repr(self.out())); self.assertIn('2.0.0', texts[0])


class MenuTest(FakeBase):
    """MR4 第 8 条里不分渠道的部分：菜单。【E9】"""

    def menu(self, key, who=OWNER, eid=None):
        ev = {'event_key': key, 'operator_id': who}
        if eid: ev['event_id'] = eid
        self.b.menu_handle(ev); self.e.drain()

    def test_same_event_id_is_handled_once(self):
        self.cards_off()
        self.menu('members', eid='e-same')
        self.assertEqual(self.texts_to(OWNER), [MEMBERS_TEXT], '回的是同内容的文字')
        n = self.sends()
        self.menu('members', eid='e-same')
        self.assertEqual(self.sends() - n, 0, '同一个 event_id 只办一次')

    def test_unknown_event_key_is_logged_and_not_answered(self):
        self.cards_off()
        n, m = len(self.tail.rows), self.sends()
        self.menu('bogus', eid='e-unknown')
        self.assertEqual(self.sends() - m, 0, '不认识的 event_key 不回')
        self.assertTrue(ignored(self, n), '不认识的 event_key 记日志：' + repr(self.tail.rows[n:]))


class RealChannelTest(TB.ProductThreadsCase):
    """MR4 第 2、4、6、7、8 条里飞书、企微的部分：和迁移前相同。假传输录下 lark-cli 的参数和 stdin、网关收到的指令，对照主干上录下的期望。"""

    def setUp(self):
        super().setUp()
        # 一个成员名下最多 8 个下级、全实例最多 40 个在岗（tasks.members.max_subs、max_total）：放宽才造得出“成员超过 40 个”
        self.e = A.Inst(self, cfg_patch=lambda cfg: cfg['tasks'].update(members={'max_subs': 60, 'max_total': 60}))
        self.b, self.t = self.e.b, self.e.t
        self.tk, self.P = self.t._me(), self.t._mod('perms')
        self.calls = []
        def lark(args, stdin=None, timeout=60):
            self.calls.append((list(args), stdin or ''))
            ok = lambda d: types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': d}), stderr='')
            if args[:2] == ['im', 'chats']: return ok({'chat_mode': 'group' if json.loads(args[args.index('--params') + 1])['chat_id'] == 'oc_g' else 'p2p'})
            return ok({'message_id': 'om_card1'})
        self.lark = lark
        self.b.lark = lark
        self.b.CARD_READY['at'] = time.time(); self.addCleanup(self.b.CARD_READY.update, at=0)
        self.assertTrue(self.b.cards_on(), '这一场的开头卡片可用')
        listen(self, self.b)

    def posts(self):
        """发出去了的：lark-cli 的发送调用（查询私聊的不算）和假传输的录音。"""
        return ([c for c in self.calls if c[0][:2] != ['im', 'chats']], list(self.e.sent))

    def cards(self):
        """发出去的卡片：[(lark-cli 参数, 解析出来的卡片)]。"""
        return [(args, json.loads(args[args.index('--content') + 1])) for args, _ in self.calls if '+messages-send' in args and '--msg-type' in args]

    def updated_cards(self, n):
        """第 n 次 lark-cli 调用之后改过的卡片：[(lark-cli 参数, 解析出来的新卡片)]。"""
        return [(a, json.loads(json.loads(a[a.index('--data') + 1])['content'])) for a, _ in self.calls[n:] if a[:2] == ['api', 'PATCH']]

    def say(self, text):
        """主人在私聊发一句（E2）。返回服务回的几句话。"""
        n = len(self.e.sent)
        self.b.dispatch(self.e.ev(text)); self.e.drain()
        return [c for a, _, c in self.e.sent[n:] if a == 'reply']

    def say_one(self, text):
        """主人发一句（E2），服务只回一句；返回这句。"""
        replies = self.say(text)
        self.assertEqual(len(replies), 1, f'{text} 应当只回一句：{replies!r}')
        return replies[0]

    def break_card_sends(self):
        """之后的卡片发不出去（lark-cli 报错）；文字、查询照旧。"""
        def lark(args, stdin=None, timeout=60):
            if '--msg-type' not in args: return self.lark(args, stdin, timeout)
            return types.SimpleNamespace(returncode=1, stdout='', stderr='boom')
        self.b.lark = lark

    def perm(self, **kw):
        t = self.e.task(status='pending', title='办证书')
        st, pid = self.P.ask(self.tk, '改配置', '同事想改配置', kw.pop('lines', ['要不要批', '第二行']), {'type': 'task', 'ref': str(t['id'])}, **kw)
        self.assertEqual(st, 'pending')
        return self.P.get(self.tk, pid), pid

    def test_feishu_owner_gets_a_card_with_three_buttons_that_becomes_the_result_line(self):
        for how, choice, status, word, color in (('click', 'once', 'allowed', '允许一次', 'green'), ('deny', 'deny', 'denied', '拒绝', 'red')):
            with self.subTest(how=how):
                x, pid = self.perm(subject='主控', can_always=True)
                self.b.perm_send(x)
                x = self.P.get(self.tk, pid)
                self.assertEqual(x['how'], 'card', '飞书开着卡片时主人收到的是卡片')
                (args, card), = self.cards()[-1:]
                self.assertEqual(args, ['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--msg-type', 'interactive', '--content', args[-1]], '发到主人的私聊，卡片在 --content 里')
                self.assertEqual((card['schema'], card['header']['title']['content'], card['header']['subtitle']['content'], card['header']['template']),
                                 ('2.0', f'权限请求 {pid} · 改配置', '同事想改配置', 'orange'))
                self.assertEqual([e['content'] for e in card['body']['elements'] if e.get('tag') == 'markdown' and e['content'] != ' '][:1], ['要不要批\n第二行'], '正文就是请求的行')
                btns = buttons(card)
                self.assertEqual([(name, kind) for name, kind, _ in btns], [(name, kind) for name, kind, _ in BUTTONS], '带“允许一次 / 总是允许 / 拒绝”三个按钮')
                for name, _, v in btns: self.assertEqual(v, {'perm': pid, 'c': CHOICE_OF[name], 'n': x['nonce']}, '按钮值就是迁移前的 {"perm", "c", "n"}')
                n = len(self.calls)
                if how == 'click':   # 主人点“允许一次”：按钮值原样带回
                    self.b.card_handle({'event_id': 'e-click-' + pid, 'operator_id': OWNER, 'chat_id': CHAT, 'message_id': x['mid'], 'action_value': json.dumps(btns[0][2])})
                else:
                    self.b.perm_decide(pid, choice, self.b.OWNER_NAME)
                self.assertEqual(self.P.get(self.tk, pid)['status'], status)
                a, new = self.updated_cards(n)[0]
                self.assertEqual((a[:3], a[3:], a.index('--data')), (['api', 'PATCH', '/open-apis/im/v1/messages/om_card1'], ['--as', 'bot', '--data', a[-1]], 5), '改的是原卡片那张消息')
                self.assertEqual(buttons(new), [], '按钮去掉')
                md = [e['content'] for e in new['body']['elements'] if e.get('tag') == 'markdown']
                self.assertEqual(md[0], '要不要批\n第二行', '正文留着')
                self.assertTrue(md[1].startswith(f'**{word}（') and md[1].endswith('）**') and self.b.OWNER_NAME in md[1], f'多出来的一行是结果行：{md[1]!r}')
                self.assertEqual((new['header']['title'], new['header']['template']), (card['header']['title'], color))
        told = [s for a, s in self.calls if '--user-id' in a and a[a.index('--user-id') + 1] == OWNER and '--markdown' in a]
        self.assertTrue([s for s in told if '允许一次' in s], '点了卡片，主人也收到办的结果：' + repr(told))

    def test_wecom_owner_gets_text_and_nothing_more_once_decided(self):
        self.b.WECOM = dict(self.b.WECOM, enabled=True, owner_userid='boss')
        x, pid = self.perm(subject='', can_always=False, channel='wecom', lines=['要不要批'])
        self.b.perm_send(x)
        self.assertEqual(self.P.get(self.tk, pid)['how'], 'text', '企微收到文字')
        cmds = [json.loads(c[2]) for c in self.e.sent if c[0] == 'wecom']
        self.assertEqual(cmds, [{'op': 'send', 'chatid': 'boss', 'content': WECOM_PERM_TEXT.format(pid=pid), 'ref': f'perm-{pid}'}], '网关收到的指令和迁移前逐字节相同')
        n = len(self.e.sent)
        self.b.perm_decide(pid, 'deny', self.b.OWNER_NAME)
        self.assertEqual(self.P.get(self.tk, pid)['status'], 'denied')
        self.assertEqual([c for c in self.e.sent[n:] if c[0] == 'wecom'], [], '定了以后不另发')

    def test_talk_back_and_update_buttons_clicked_outside_a_private_chat_are_ignored(self):
        self.assertEqual(self.say('/members'), ['上面是名单。点“对话”进入直接对话；也可以发 `/talk 成员名`。'])
        (args, card), = self.cards()
        self.assertEqual([(n, v) for n, _, v in buttons(card)], [('对话', {'talk': '负责人'})], '成员卡片带“对话”按钮')
        n = len(self.tail.rows)
        before = self.posts()
        for i, v in enumerate(({'talk': '负责人'}, {'back': 1}, {'agent_update': 'agy'})):
            self.b.card_handle({'operator_id': OWNER, 'chat_id': 'oc_g', 'message_id': 'om_card1', 'event_id': f'e-outside-{i}', 'action_value': json.dumps(v)})
        after = self.posts()
        self.assertEqual((len(after[0]) - len(before[0]), len(after[1]) - len(before[1])), (0, 0), '不在私聊里点的“对话 / 回到主控 / 更新”按钮一律不办')
        self.assertGreaterEqual(len(ignored(self, n)), 3, '每次都记日志：' + repr(self.tail.rows[n:]))
        self.b.card_handle({'operator_id': OWNER, 'chat_id': CHAT, 'message_id': 'om_card1', 'event_id': 'e-inside', 'action_value': json.dumps({'talk': '负责人'})})
        self.assertTrue(len(self.posts()[0]) > len(after[0]), '同一个按钮主人在私聊里点是办的')

    def test_roster_falls_back_to_text_when_the_card_is_too_big_or_too_many(self):
        TB.edit_member(self.t, '负责人', intro='介' * 10000)   # 一份很长的介绍：拼出来的卡片过 25KB
        self.assertEqual(self.say('/members'), [self.b.members_text()], '卡片超 25KB 发文字，文字就是 members_text')
        TB.edit_member(self.t, '负责人', intro='测试用的项目负责人')
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        for i in range(41):
            ok, msg = self.t.members.command(self.tk, 'member', dict(do='add', name=f'同事{i}', repo=str(self.e.repo), intro='介绍', objective='把活安排下去'), ctx)
            self.assertTrue(ok, msg)
        self.assertEqual(len(self.t.members.live(self.tk)), 42, '这场有 42 个在岗成员')
        self.assertEqual(self.say('/members'), [self.b.members_text()], '成员超过 40 个发文字')
        self.assertEqual(self.cards(), [], '两种情况都没发卡片')

    def test_menu_sends_a_card_or_the_same_text_when_the_callback_process_is_down(self):
        self.b.menu_handle({'event_key': 'members', 'operator_id': OWNER, 'event_id': 'e-menu-1'})
        (args, card), = self.cards()
        self.assertEqual(args[:8], ['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--msg-type', 'interactive'], '卡片可用：卡片发给点菜单的人')
        self.assertEqual([(n, v) for n, _, v in buttons(card)], [('对话', {'talk': '负责人'})], '成员卡片带“对话”按钮')
        self.b.CARD_READY['at'] = 0
        self.assertFalse(self.b.cards_on(), '这场要收回调的进程没起来')
        n = len(self.calls)
        self.b.menu_handle({'event_key': 'members', 'operator_id': OWNER, 'event_id': 'e-menu-2'})
        self.assertEqual([c for c in self.calls[n:] if c[0][:2] != ['im', 'chats']], [(['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--markdown', '-'], MEMBERS_TEXT)],
                         '收回调的进程没起来：发同内容的文字，和迁移前逐字相同')

    def test_menu_for_a_non_owner_lists_only_the_tasks_dispatched_from_that_account(self):
        self.e.task(owner=False, title='同事派的活')
        self.e.task(owner=True, title='主人自己的活')
        n = len(self.calls)
        self.b.menu_handle({'event_key': 'members', 'operator_id': MATE, 'event_id': 'e-menu-3'})
        sent = [c for c in self.calls[n:] if c[0][:2] != ['im', 'chats']]
        self.assertEqual(len(sent), 1, '不是主人只回一张：' + repr(sent))
        args, stdin = sent[0]
        self.assertEqual(args[:6], ['im', '+messages-send', '--as', 'bot', '--user-id', MATE], '只发给点菜单的那个人')
        body = args[args.index('--content') + 1] if '--content' in args else stdin
        self.assertIn('同事派的活', body); self.assertNotIn('主人自己的活', body, '别人派的活不列给对方看')
        self.assertNotIn('测试用的项目负责人', body, '不是主人不给成员名单')

    def test_agents_update_card_is_sent_beside_the_text_even_when_it_cannot_go_out(self):
        record_updatable_agent(self.e)
        text = self.say_one('/agents')
        self.assertIn('2.0.0', text, text)
        (args, card), = self.cards()
        self.assertEqual(args[:8], ['im', '+messages-send', '--as', 'bot', '--chat-id', CHAT, '--msg-type', 'interactive'], '卡片发到主人发命令的那个私聊')
        self.assertEqual([(n, k, v) for n, k, v in buttons(card)], [('更新', 'primary', {'agent_update': 'agy'})], '带“更新”按钮')
        self.break_card_sends()
        again = self.say_one('/agents')
        self.assertIn('2.0.0', again, '卡片发不出来不影响后面的文字：' + repr(again))


if __name__ == '__main__':
    unittest.main()
