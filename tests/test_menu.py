"""飞书菜单和卡片（5.0 S5）：菜单事件 application.bot.menu_v6 回五张卡片、成员卡片的“对话”按钮、/members /projects /todo、
卡片按钮排版（规格 11：窄屏换行、按钮名不超过 6 个汉字）、合成事件按聊天 ID 回话。不连 IM、不调真 lark-cli（lark 是假的，记下参数）。

Input:  test_direct.DirectBase 生成的临时实例（scaffold 生成；Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import json
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_direct as D  # noqa: E402
import test_accept_flow as A  # noqa: E402
from bases import OWNER  # noqa: E402

MATE = A.MATE


def walk(node, in_set=False):
    """卡片里的所有节点：(节点, 是不是在 column_set 的 column 里)。"""
    if isinstance(node, dict):
        yield node, in_set
        for k, v in node.items():
            yield from walk(v, in_set or node.get('tag') == 'column_set' and k == 'columns')
    elif isinstance(node, list):
        for x in node: yield from walk(x, in_set)


class MenuBase(D.DirectBase):
    def setUp(self):
        super().setUp()
        self.calls, self.chat_modes = [], {'oc_p': 'p2p', 'oc_g': 'group'}
        def lark(args, stdin=None, timeout=60):
            self.calls.append((list(args), stdin or ''))
            ok = lambda d: types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': d}), stderr='')
            if args[:2] == ['im', 'chats']:
                return ok({'chat_mode': self.chat_modes.get(json.loads(args[args.index('--params') + 1])['chat_id'], 'group')})
            if '+messages-reply' in args and not args[args.index('--message-id') + 1].startswith('om_'):
                return types.SimpleNamespace(returncode=1, stdout='', stderr='invalid message id')   # 真飞书不认合成的消息 ID（card-xxx）
            return ok({'message_id': f'om_c{len(self.calls)}'})
        self.b.lark = lark
        self.kid = self.member('Kid', title='文案', intro='写稿', parent='Max')

    def cards_ready(self, on=True):
        self.b.CARD_READY['at'] = time.time() if on else 0
        self.addCleanup(self.b.CARD_READY.update, at=0)

    def sent_cards(self, flag='--user-id'):
        """发出去的卡片：[(收件参数, 卡片 dict)]。"""
        out = []
        for a, _ in self.calls:
            if '+messages-send' in a and '--msg-type' in a and a[a.index('--msg-type') + 1] == 'interactive':
                out.append((a[a.index('--user-id') + 1] if '--user-id' in a else a[a.index('--chat-id') + 1], json.loads(a[a.index('--content') + 1])))
        return out

    def sent_texts(self):
        return [(a, s) for a, s in self.calls if '+messages-send' in a and '--markdown' in a]

    def menu(self, key, who=OWNER, eid=None):
        self.b.menu_handle({'type': 'application.bot.menu_v6', 'event_key': key, 'operator_id': who, 'event_id': eid or f'e-{key}-{len(self.calls)}'})

    def click(self, v, who=OWNER, chat='oc_p', mid='om_card0'):
        self.b.card_handle({'operator_id': who, 'chat_id': chat, 'message_id': mid, 'event_id': f'k{len(self.calls)}', 'action_value': json.dumps(v)})

    def check_layout(self, card, need_buttons=True):
        """规格 11：每个按钮都在 column_set 的列里，column_set 的 flex_mode 不是 none（窄屏换行），一排不超过 3 个，按钮名不超过 6 个汉字。"""
        n = 0
        for node, in_set in walk(card):
            if node.get('tag') == 'column_set':
                self.assertIn(node.get('flex_mode'), ('flow', 'bisect', 'stretch', 'trisect'), 'flex_mode 缺省或 none 是窄屏上压窄列')
                self.assertLessEqual(len(node['columns']), 3)
            if node.get('tag') == 'button':
                n += 1
                self.assertTrue(in_set, '按钮不在分栏里')
                self.assertLessEqual(len(node['text']['content']), 6, node['text']['content'])
        if need_buttons: self.assertGreater(n, 0)
        return n

    def buttons(self, card):
        return [n['behaviors'][0]['value'] for n, _ in walk(card) if n.get('tag') == 'button']


class LayoutTest(MenuBase):
    """规格 11：所有带按钮的卡片都走 btn_rows。"""

    def test_btn_rows_is_the_only_way_to_lay_out_buttons(self):
        rows = self.b.btn_rows([self.b.card_btn(f'按钮{i}', {'i': i}) for i in range(7)])
        self.assertEqual([len(r['columns']) for r in rows], [3, 3, 1])
        self.assertTrue(all(r['flex_mode'] == 'flow' and r['tag'] == 'column_set' for r in rows))
        self.assertTrue(all(c['width'] == 'auto' for r in rows for c in r['columns']))

    def test_every_card_with_buttons_is_laid_out_by_it(self):
        self.cards_ready()
        st, pid = self.t._mod('perms').ask(self.t._me(), '改配置', 't', ['行'], {'type': 'hook', 'ref': 'deadbeef', 'spec': {}}, subject='主控', can_always=True)
        x = self.t._mod('perms').get(self.t._me(), pid)
        expired = dict(x, status='expired')
        cards = {'perm': self.b.perm_card(x), 'perm-expired': self.b.perm_card(expired, '超时'), 'more-owner': self.b.more_card(True), 'more-other': self.b.more_card(False),
                 'members': self.b.members_card(), 'projects': self.b.projects_card(), 'todo': self.b.todo_card(), 'tasks-owner': self.b.tasks_card(OWNER),
                 'tasks-other': self.b.tasks_card(MATE), 'talk': self.b.talk_card('Max', time.time() + 1800, '宣发经理')}
        for name, c in cards.items():
            with self.subTest(name): self.assertIsNotNone(c); self.check_layout(c)
        self.assertEqual(self.check_layout(cards['perm']), 3)   # 允许一次、总是允许、拒绝：三个按钮一排，窄屏自己换行
        done = self.b.perm_card(dict(x, status='allowed'), '允许了')
        self.assertEqual(self.check_layout(done, need_buttons=False), 0)

    def test_agents_card_update_button_only_for_owner_in_private(self):
        """规格第 10 节：有新版的那家带“更新”按钮；点了只认主人在私聊里点的，装哪家按名字交给 agents_update。"""
        rows = [{'name': 'devin', 'label': 'Devin', 'text': 'Devin 1.0 → 2.0', 'button': '更新'}, {'name': 'agy', 'label': 'agy', 'text': 'agy 1.5', 'button': ''}]
        seen, said = [], []
        with mock.patch.object(self.b, 'agents_card', lambda: rows), mock.patch.object(self.b, 'agents_update', lambda n: (seen.append(n), (True, f'开始更新 {n}'))[1]), \
             mock.patch.object(self.b, 'owner_post', lambda ch, msg, idem: said.append(msg)):
            c = self.b.agents_view_card()
            self.assertEqual(self.check_layout(c), 1)
            self.assertEqual([v for v in self.buttons(c)], [{'agent_update': 'devin'}])
            self.click({'agent_update': 'devin'}, who=MATE); self.click({'agent_update': 'devin'}, chat='oc_g')
            self.assertEqual(seen, [], '同事点的、群里点的都不办')
            self.click({'agent_update': 'devin'})
            self.assertEqual((seen, said), (['devin'], ['开始更新 devin']))
        with mock.patch.object(self.b, 'agents_card', lambda: [rows[1]]):
            self.assertIsNone(self.b.agents_view_card(), '没有哪家能更新：不发卡片')

    def test_more_card_only_has_fixed_reversible_commands(self):
        owner = self.buttons(self.b.more_card(True))
        cmds = {v['cmd'] for v in owner}
        self.assertTrue({'/todo', '/members', '/projects', '/tasks', '/status', '/help'} <= cmds)
        for bad in ('/stop', '/upgrade', '/resume', '/task', '/task clean', '/approve', '/model 1'):
            self.assertNotIn(bad, cmds)
        self.assertEqual({v['cmd'] for v in self.buttons(self.b.more_card(False))}, {'/tasks', '/help'}, '非主人只有 /tasks 和 /help')

    def test_button_not_in_whitelist_is_not_run(self):
        got = []; self.b.dispatch = got.append
        for c in ('/stop', '/upgrade', '/task clean proj#1', '/resume'): self.click({'cmd': c})
        self.assertEqual(got, [])
        self.click({'cmd': '/members'})
        self.assertEqual([g['content'] for g in got], ['/members'])
        self.assertEqual(got[0]['reply_chat'], 'oc_p', '合成的事件带聊天 ID，回话不靠假消息 ID')

    def test_help_groups_cover_the_command_registry(self):
        """PR1：/help 首屏按意图分组、不超过 12 行；组里能展开；登记表里的命令都在某一组。"""
        ev = self.e.ev('/help')
        h = self.b.help_text(ev, True)
        self.assertLessEqual(len(h.split('\n')), 12)
        for g in ('派活', '看进度', '管成员', '定时和外部事件', '权限', '智能体和模型', '系统'): self.assertIn(g, h)
        self.assertIn('/help 组名', h)
        detail = self.b.help_text(ev, True, '管成员')
        for c in ('/members [全部]', '/projects', '/talk 成员名', '/back', '/bind 项目短名'): self.assertIn(c, detail)
        auto = self.b.help_text(ev, True, '定时和外部事件')
        for c in ('/schedules', '/schedule pause|resume|stop 短名#SN', '来源 的事件交给 成员名'): self.assertIn(c, auto)
        self.assertNotIn('/schedule approve', auto)
        self.assertIn('/tasks', self.b.help_text(ev, True, 'progress'), '英文组名也认')
        mate = self.b.help_text(self.e.ev('/help', sender=MATE), False)
        self.assertTrue(mate.startswith('你能直接问代码和进度；改代码、跑任务会先请主人批准。\n下面这些是你能用的；别的命令只有主人能用。'))
        self.assertNotIn('/members', mate); self.assertNotIn('/upgrade', mate)
        commands, groups = self.b.help_registry()
        covered = {c for ids in groups.values() for c in ids}
        self.assertEqual(set(commands), covered, '命令登记表里的每条命令都要出现在某个组里')

    def test_help_examples_are_accepted_by_implementations(self):
        """/help 里登记的每个斜杠例子按具体参数发出去，得到的都不是“用法”错误。task 帮助写实现认可的 action-first 顺序。"""
        detail = self.b.help_text(self.e.ev('/help 看进度'), True, '看进度')
        self.assertIn('/task [info|diff|brief|cancel|clean] 短名#N', detail)
        self.assertNotIn('/task 短名#N [info|diff|brief|cancel|clean]', detail)
        examples = {
            'help': '/help', 'projects_init': f'/projects init {self.e.work / "missing"} HelpLead',
            'tasks': '/tasks', 'task': '/task proj#1', 'task_clean_archive': '/task clean proj#1 存档后清',
            'todo': '/todo', 'status': '/status', 'why': '/why proj#1', 'team': '/team', 'members': '/members', 'projects': '/projects',
            'member_rename': '/member rename Max Lin',
            'member_alias': '/member alias Max 小马',
            'talk': '/talk Max', 'back': '/back', 'bind': '/bind proj', 'unbind': '/unbind', 'listen': '/listen off',
            'schedules': '/schedules', 'schedule': '/schedule pause proj#S1', 'webhook': '/webhook', 'webhook_list': '/webhook',
            'perms': '/perms', 'perm_decide': '/allow p1', 'model': '/model', 'usage': '/usage', 'quota': '/quota', 'agents': '/agents',
            'cancel': '/cancel', 'new': '/new', 'stop': '/stop proj#1', 'resume': '/resume proj#1',
            'upgrade': '/upgrade', 'updates': '/updates', 'retro': '/retro', 'decide': '/decide', 'persona': '/persona',
        }
        commands, _groups = self.b.help_registry()
        slash_ids = [cid for cid in commands if tasks_example_usage(self.b, cid).startswith('/')]
        missing = [cid for cid in slash_ids if cid not in examples]
        self.assertEqual(missing, [], '帮助登记表里的斜杠命令都要有可发送例子')
        for cid, text in examples.items():
            with self.subTest(cid=cid, text=text):
                ev = self.e.ev(text)
                r = self.b.service_command(ev)
                if r is None: r = self.b.task_command(ev)
                if r is None: return   # /cancel、/new 这类在队列层处理；这里只验证不会产生“用法”错误
                self.assertNotRegex(r, r'^(用法|Usage)[:：]', r[:300])


def tasks_example_usage(b, cid):
    return b.help_usage(cid).split()[0]


class MenuEventTest(MenuBase):

    def test_webhook_slash_is_listed_in_help_all_for_owner(self):
        """registry-acc：/webhook 由服务直接答，/help all 里要能看到（主人私聊）；首屏不带。"""
        ev = self.e.ev('/help')
        allout = self.b.help_text(ev, True, 'all')
        self.assertIn('/webhook', allout)
        first = self.b.help_text(ev, True)
        self.assertNotIn('/webhook', first, '首屏不带 /webhook')
        mate = self.b.help_text(self.e.ev('/help', sender=MATE), False, 'all')
        self.assertNotIn('/webhook', mate, '同事看不到主人私聊命令')

    def test_webhook_lists_sources_as_owner_private_service_command(self):
        ev = self.e.ev('/webhook')
        out = self.b.service_command(ev)
        self.assertIn('还没有外部事件来源', out)
        self.assertIn('本机监听', out)
        mate = self.b.service_command(self.e.ev('/webhook', sender=MATE))
        self.assertIn('只有主人能看', mate)
        group = self.b.service_command(dict(ev, chat_type='group'))
        self.assertIn('移步私聊', group)

    def test_owner_gets_each_card_in_private_chat(self):
        self.cards_ready()
        self.e.task(title='写稿', member='Max', thing='主线', status='running')
        for k in ('members', 'projects', 'todo', 'tasks', 'more'): self.menu(k)
        cards = self.sent_cards()
        self.assertEqual(len(cards), 5); self.assertTrue(all(to == OWNER for to, _ in cards), '菜单事件没有聊天 ID，按 open_id 发')
        titles = [c['header']['title']['content'] for _, c in cards]
        self.assertEqual(titles, ['成员（3）', '项目（1）', '待办', '任务', '常用命令'])
        for _, c in cards: self.check_layout(c)
        members = json.dumps(cards[0][1], ensure_ascii=False)
        for s in ('Max', '宣发经理', '测试成员', 'Kid', '写稿', '项目 proj', '主负责人', '写稿'): self.assertIn(s, members)
        self.assertEqual([v for v in self.buttons(cards[0][1])], [{'talk': 'Kid'}, {'talk': 'Max'}, {'talk': '负责人'}], '每人一个对话按钮，按钮值只带名字')
        self.assertIn('Max', json.dumps(cards[1][1], ensure_ascii=False))
        self.assertEqual(self.sent_texts(), []); self.assertEqual(self.e.streams, [], '菜单不起模型')

    def test_same_event_is_handled_once_and_unknown_key_is_ignored(self):
        self.cards_ready()
        self.menu('members', eid='same'); self.menu('members', eid='same'); self.menu('nope'); self.menu('', eid='x')
        self.assertEqual(len(self.sent_cards()), 1); self.assertEqual(self.sent_texts(), [])

    def test_menu_tasks_reads_task_pool_once(self):
        """飞书菜单任务卡 O(N)：menu_tasks 只读一次全部任务，按可见池筛，不逐件重扫。"""
        self.cards_ready()
        for i in range(15):
            self.e.task(title=f'菜单活{i}', owner=False, chat='oc_m', member='Max', thing='主线')
        orig = self.t.all_tasks; calls = []
        def wrapped(*a, **k):
            calls.append(1); return orig(*a, **k)
        self.t.all_tasks = wrapped
        ch = self.b.channels.get('feishu')
        got = ch.menu_tasks(MATE)
        self.assertEqual(len(got), 15)
        self.assertEqual(len(calls), 1, '菜单卡只读一遍任务池')

    def test_stranger_only_gets_own_tasks(self):
        self.cards_ready()
        self.e.task(title='主人的秘密活', member='Max', thing='主线')
        self.e.task(title='同事的活', owner=False, chat='oc_m', member='Max', thing='主线')
        for k in ('members', 'projects', 'todo', 'tasks'): self.menu(k, who=MATE)
        cards = self.sent_cards()
        self.assertEqual(len(cards), 4); self.assertTrue(all(to == MATE and c['header']['title']['content'] == '任务' for to, c in cards))
        body = json.dumps(cards[0][1], ensure_ascii=False)
        self.assertIn('同事的活', body); self.assertNotIn('主人的秘密活', body)
        self.menu('more', who=MATE, eid='m2')
        self.assertEqual({v['cmd'] for v in self.buttons(self.sent_cards()[-1][1])}, {'/tasks', '/help'})

    def test_card_consumer_down_menu_sends_text(self):
        self.cards_ready(False)   # 卡片回调进程没起来：按钮按了没人收，发文字
        for k in ('members', 'projects', 'todo', 'tasks', 'more'): self.menu(k)
        self.assertEqual(self.sent_cards(), [])
        texts = self.sent_texts(); self.assertEqual(len(texts), 5)
        self.assertTrue(all('--user-id' in a and a[a.index('--user-id') + 1] == OWNER for a, _ in texts))
        self.assertIn('Max', texts[0][1]); self.assertIn('proj', texts[1][1]); self.assertIn('没有要你处理', texts[2][1]); self.assertIn('/members', texts[4][1])

    def test_too_many_members_falls_back_to_text(self):
        self.cards_ready()
        mk = lambda n, intro='介绍X': [{'name': f'N{i}', 'title': '', 'intro': intro, 'scope': 's', 'now': '闲着', 'goal_todo': False, 'project': 'proj'} for i in range(n)]
        fs = mk(13); self.b.members_facts = lambda: fs
        c = self.b.members_card()   # 十几个（一个项目一个主负责人，很快就过 12）：还是卡片，每人一行，按钮都在
        self.assertEqual(self.check_layout(c), 13)
        self.assertEqual([v['talk'] for v in self.buttons(c)], [f'N{i}' for i in range(13)])
        self.assertNotIn('介绍X', json.dumps(c, ensure_ascii=False)); self.assertIn('闲着', json.dumps(c, ensure_ascii=False))
        fs[3]['goal_todo'] = True
        self.assertIn('**N3** · 闲着 · 目标待补', json.dumps(self.b.members_card(), ensure_ascii=False), '一行模式也标出目标待补（升级说明让主人到成员名单里找它）')
        self.e.sent.clear(); self.say('/members 全部'); self.assertEqual(self.sent_cards(), []); self.assertIn('介绍X', self.said())
        fs = mk(12)
        self.assertIn('介绍X', json.dumps(self.b.members_card(), ensure_ascii=False), '12 个以内写全')
        fs = mk(41)
        self.assertIsNone(self.b.members_card())
        self.menu('members'); self.assertEqual(self.sent_cards(), []); self.assertIn('N40', self.sent_texts()[0][1])
        fs = mk(30, 'x')
        for f in fs: f['now'] = '长' * 400
        self.assertIsNone(self.b.members_card(), '拼出来太大（飞书卡片约 30KB 上限）：改发文字')

    def test_members_card_lists_aliases(self):
        """成员卡片里别名跟着列出来：紧凑行「 · 别名 X」，成员详情（全行）换行细写；渲染函数直接调。"""
        self.cards_ready()
        ok, _ = self.M.alias_add(self.me, 'Max', '小N', by='小王')
        self.assertTrue(ok, _)
        render = self.b.channels.get('feishu').members_card
        facts = self.b.members_facts()
        self.assertEqual(next(f for f in facts if f['name'] == 'Max').get('aliases'), ['小N'])
        self.assertIn('别名：小N', json.dumps(render(facts), ensure_ascii=False), '成员详情（全行）列出别名')
        base = dict(facts[0])
        fs = [dict(base, name=f'N{i}', aliases=['小N'] if i == 0 else []) for i in range(13)]
        self.assertIn('别名 小N', json.dumps(render(fs), ensure_ascii=False), '紧凑行列出别名')

    def test_todo_card_is_the_same_list_as_status(self):
        self.cards_ready()
        self.e.task(title='等你批的', status='pending')
        need = self.b.need_list()
        self.assertTrue(any('等你批的' in x for x in need))
        self.assertIn(self.b.need_text(need), self.b.status_text(self.e.ev('/status')))
        self.menu('todo')
        self.assertIn('等你批的', json.dumps(self.sent_cards()[0][1], ensure_ascii=False))


class ConsumerTest(MenuBase):
    """菜单和卡片回调各一个 lark-cli 进程、各一份就绪标记：一个退出不清另一个。"""

    def fake_popen(self, stopping, lines, cmds):
        class P:
            def __init__(s, cmd, **kw):
                cmds.append(cmd); stopping.set()   # 只跑一轮
                s.stdin = None; s.stdout = iter(lines); s.stderr = iter(['listening, ready\n'])
            def wait(s): return 0
        return P

    def run_loop(self, loop, ready_a, ready_b):
        stopping, cmds, seen = threading.Event(), [], []
        self.b.menu_handle = lambda ev: seen.append(('menu', dict(self.b.MENU_READY), dict(self.b.CARD_READY)))
        self.b.card_handle = lambda ev: seen.append(('card', dict(self.b.MENU_READY), dict(self.b.CARD_READY)))
        with mock.patch('subprocess.Popen', self.fake_popen(stopping, [json.dumps({'event_key': 'members'}) + '\n'], cmds)):
            loop(stopping)
        return cmds, seen

    def test_menu_consumer_has_its_own_ready_flag(self):
        self.b.CARD_READY['at'] = 123.0; self.addCleanup(self.b.CARD_READY.update, at=0); self.b.MENU_READY['at'] = 0
        cmds, seen = self.run_loop(self.b.menu_loop, None, None)
        self.assertEqual(cmds[0][:4], ['lark-cli', 'event', 'consume', 'application.bot.menu_v6'])
        self.assertEqual(seen[0][0], 'menu'); self.assertGreater(seen[0][1]['at'], 0, '菜单进程起来了，菜单的标记亮')
        self.assertEqual(self.b.MENU_READY['at'], 0, '菜单进程退出，菜单的标记清零')
        self.assertEqual(self.b.CARD_READY['at'], 123.0, '菜单进程退出不动卡片的标记')

    def test_card_consumer_exit_leaves_menu_flag_alone(self):
        self.b.MENU_READY['at'] = 456.0; self.addCleanup(self.b.MENU_READY.update, at=0); self.b.CARD_READY['at'] = 0; self.addCleanup(self.b.CARD_READY.update, at=0)
        cmds, seen = self.run_loop(self.b.card_loop, None, None)
        self.assertEqual(cmds[0][3], 'card.action.trigger'); self.assertEqual(seen[0][0], 'card')
        self.assertGreater(seen[0][2]['at'], 0); self.assertEqual(self.b.CARD_READY['at'], 0); self.assertEqual(self.b.MENU_READY['at'], 456.0)

    def test_buttons_do_not_depend_on_menu_consumer(self):
        self.b.MENU_READY['at'] = 0; self.cards_ready()
        self.assertTrue(self.b.cards_on(), '菜单进程没起来不影响卡片按钮能不能发')


class TalkButtonTest(MenuBase):
    def test_talk_button_sets_state_that_routing_reads_and_back_clears_it(self):
        self.cards_ready()
        self.click({'talk': 'Kid'})
        self.assertEqual(self.b.talk_get('p2p:oc_p'), 'Kid', '键和主人在这个私聊里发消息的会话键一样')
        to, card = self.sent_cards()[-1]
        self.assertEqual(to, 'oc_p'); self.assertEqual(card['header']['title']['content'], '对话中')
        body = json.dumps(card, ensure_ascii=False); self.assertIn('Kid', body); self.assertIn('前不说话会退出', body)
        self.assertEqual(self.buttons(card), [{'back': 1}]); self.check_layout(card)
        self.say('卡片设了对话中，这句直达')
        t = self.mine('Kid')[0]
        self.assertEqual(self.t.inbox_items(t['id'])[0]['text'], '卡片设了对话中，这句直达'); self.assertEqual(self.e.streams, [], '直达，主控没起')
        self.click({'back': 1}, mid='om_confirm')
        self.assertIsNone(self.b.talk_get('p2p:oc_p'))
        self.assertTrue([a for a, _ in self.calls if a[:2] == ['api', 'PATCH'] and 'om_confirm' in a[2]], '确认卡片改成已回到主控')
        self.assertIsNone(self.b.route(self.e.ev('现在这句给主控')))

    def test_only_owner_in_private_with_active_member(self):
        self.cards_ready()
        self.click({'talk': 'Kid'}, who=MATE); self.assertIsNone(self.b.talk_get('p2p:oc_p'))
        self.click({'talk': 'Kid'}, chat='oc_g'); self.assertIsNone(self.b.talk_get('grp:oc_g'))
        self.click({'talk': '没这个人'}); self.assertIsNone(self.b.talk_get('p2p:oc_p'))
        self.assertIn('没设成', ' '.join(s for _, s in self.sent_texts())); self.assertEqual(self.sent_cards(), [])

    def test_slash_members_card_has_talk_buttons_and_text_is_fallback(self):
        self.cards_ready()
        self.say('/members'); self.assertEqual(self.e.streams, [])
        self.assertEqual(self.buttons(self.sent_cards('--chat-id')[-1][1]), [{'talk': 'Kid'}, {'talk': 'Max'}, {'talk': '负责人'}])
        self.assertIn('上面是名单', self.said())
        self.cards_ready(False); self.e.sent.clear(); self.say('/members')
        self.assertIn('· Max「宣发经理」', self.said()); self.assertIn('Kid', self.said())
        self.e.sent.clear(); self.say('/projects'); self.assertIn('proj：主负责人 Max', self.said()); self.assertIn('在跑', self.said())
        self.assertEqual(self.e.streams, [])

    def test_display_commands_read_facts_once(self):
        self.cards_ready()
        for cmd, attr in (('/members', 'members_facts'), ('/projects', 'projects_facts')):
            with self.subTest(cmd=cmd):
                orig = getattr(self.b, attr)
                n = [0]
                def counted(orig=orig, n=n):
                    n[0] += 1
                    return orig()
                setattr(self.b, attr, counted)
                try: self.say(cmd)
                finally: setattr(self.b, attr, orig)
                self.assertEqual(1, n[0], cmd + ' 一次命令只取一遍 facts')

    def test_agents_command_reads_card_rows_once(self):
        self.cards_ready()
        rows = [{'name': 'agy', 'label': 'agy', 'text': 'agy 1.0 → 2.0', 'button': '更新'}]
        n = [0]
        def counted():
            n[0] += 1
            return rows
        orig = self.b.agents_card
        self.b.agents_card = counted
        try: self.say('/agents')
        finally: self.b.agents_card = orig
        self.assertEqual(1, n[0], '/agents 一次命令只算一遍 agents_card')
        self.assertEqual([{'agent_update': 'agy'}], self.buttons(self.sent_cards('--chat-id')[-1][1]))

    def test_roster_limit_is_forty(self):
        mk = lambda n: [{'name': f'N{i}', 'title': '', 'intro': 'x', 'scope': 's', 'now': '闲着', 'goal_todo': False, 'project': 'proj'} for i in range(n)]
        self.b.members_facts = lambda: mk(40); self.assertIsNotNone(self.b.members_card())
        self.b.members_facts = lambda: mk(41); self.assertIsNone(self.b.members_card())

    def test_slash_commands_are_owner_private_only(self):
        for c in ('/members', '/projects', '/todo'):
            self.e.sent.clear(); self.say(c, sender=MATE); self.assertIn('只有', self.said()); self.assertNotIn('Max', self.said())
            self.e.sent.clear(); self.say(c, chat='oc_g', chat_type='group'); self.assertIn('私聊', self.said())
        self.assertEqual(self.e.streams, [])
        self.e.sent.clear(); self.say('/todo'); self.assertIn('没有要你处理', self.said()); self.assertEqual(self.e.streams, [])


class RetryTest(MenuBase):
    def test_consumer_that_dies_at_once_is_retried_with_growing_gaps(self):
        waits, cmds = [], []
        class Stop:
            def __init__(s): s.n = 0
            def is_set(s): return s.n >= 4
            def wait(s, t): waits.append(t); s.n += 1
        class P:
            def __init__(s, cmd, **kw): cmds.append(cmd); s.stdin = None; s.stdout = iter([]); s.stderr = iter([])
            def wait(s): return 2
        with mock.patch('subprocess.Popen', P): self.b.event_loop(Stop(), 'application.bot.menu_v6', lambda ev: None, {'at': 0}, 'menu')
        self.assertEqual(waits, [30, 60, 120, 240]); self.assertEqual(len(cmds), 4)

    def run_dying(self, loop, err_lines, out_lines, rounds):
        """假 lark-cli：一起来就退，stderr 是 err_lines、stdout 是 out_lines；等够 rounds 次才停。返回 (起过几次, 每次等了几秒)。"""
        waits, cmds = [], []
        class Stop:
            def __init__(s): s.n = 0
            def is_set(s): return s.n >= rounds
            def wait(s, t): waits.append(t); s.n += 1
        class P:
            def __init__(s, cmd, **kw): cmds.append(cmd); s.stdin = None; s.stdout = iter(out_lines); s.stderr = iter(err_lines)
            def wait(s): return 1
        with mock.patch('subprocess.Popen', P): loop(Stop())
        return len(cmds), waits

    NOT_SUBSCRIBED = ['[Error] Request failed:\n', '  Status: failed_precondition\n', '  Message: event is not subscribed\n']

    def decisions(self, kind):
        with open(os.path.join(self.e.inst, 'state', 'decisions.jsonl'), encoding='utf-8') as f:
            return [json.loads(x) for x in f if x.strip() and json.loads(x).get('kind') == kind]

    def test_unsubscribed_menu_event_stops_retrying(self):
        """没在开发者后台订阅 application.bot.menu_v6：lark-cli 一启动就报 failed_precondition。菜单的接收进程不再重连，只记一条决策日志，
        /status 提示去订阅；不动卡片回调的标记。"""
        self.addCleanup(self.b.MENU_OFF.update, at=0)
        self.b.CARD_READY['at'] = 123.0; self.addCleanup(self.b.CARD_READY.update, at=0)
        cmds, waits = self.run_dying(self.b.menu_loop, self.NOT_SUBSCRIBED, [], 6)
        self.assertEqual((cmds, waits), (1, []), '只起了一次：没再等，也没再起')
        self.assertGreater(self.b.MENU_OFF['at'], 0); self.assertEqual(self.b.MENU_READY['at'], 0); self.assertEqual(self.b.CARD_READY['at'], 123.0)
        rows = self.decisions('menu_unsubscribed')
        self.assertEqual(len(rows), 1, '决策日志只记一条'); self.assertIn('failed_precondition', rows[0]['detail'])
        status = self.b.status_text(self.e.ev('/status'))
        self.assertIn('飞书菜单没订阅事件，见 docs/feishu-menu.md', status)
        self.b.MENU_OFF['at'] = 0
        self.assertNotIn('飞书菜单没订阅事件', self.b.status_text(self.e.ev('/status')), '没停就不提示')

    def test_unsubscribed_error_on_stdout_is_recognized_too(self):
        """lark-cli 把报错打到 stdout 也认：不再重连，也不把它当事件去处理。"""
        self.addCleanup(self.b.MENU_OFF.update, at=0)
        self.b.menu_handle = mock.Mock()
        cmds, waits = self.run_dying(self.b.menu_loop, [], ['Error: FAILED_PRECONDITION: event not subscribed\n'], 6)
        self.assertEqual((cmds, waits), (1, [])); self.assertGreater(self.b.MENU_OFF['at'], 0)
        self.b.menu_handle.assert_not_called()

    def test_card_consumer_keeps_retrying_on_the_same_error(self):
        """这次只改菜单：卡片回调的接收进程报同样的错，照旧隔一会儿重连，也不写菜单的标记。"""
        self.addCleanup(self.b.MENU_OFF.update, at=0)
        self.b.card_handle = lambda ev: None
        cmds, waits = self.run_dying(self.b.card_loop, self.NOT_SUBSCRIBED, [], 4)
        self.assertEqual((cmds, waits), (4, [30, 60, 120, 240])); self.assertEqual(self.b.MENU_OFF['at'], 0)
        self.assertNotIn('飞书菜单没订阅事件', self.b.status_text(self.e.ev('/status')))


class ReplyChatTest(MenuBase):
    def test_button_command_reply_goes_by_chat_id_not_fake_message_id(self):
        self.cards_ready()
        self.b.reply = self.b._part('bridge_channels').reply   # 真的 reply（夹具把它换成了记录器）
        self.click({'cmd': '/tasks'})
        self.e.drain()
        sends = [(a, s) for a, s in self.calls if '+messages-send' in a and '--markdown' in a]
        self.assertEqual(len(sends), 1, self.calls)
        self.assertEqual(sends[0][0][sends[0][0].index('--chat-id') + 1], 'oc_p')
        self.assertFalse([a for a, _ in self.calls if '+messages-reply' in a], '假消息 ID 走 +messages-reply 真飞书会拒')
        self.assertEqual(self.e.streams, [])

    def test_normal_reply_still_replies_to_the_message(self):
        reply = self.b._part('bridge_channels').reply
        reply({'channel': 'feishu', 'message_id': 'om_real1', 'chat_id': 'oc_p'}, '好', False)
        a = self.calls[-1][0]; self.assertIn('+messages-reply', a); self.assertEqual(a[a.index('--message-id') + 1], 'om_real1')


if __name__ == '__main__':
    unittest.main()
