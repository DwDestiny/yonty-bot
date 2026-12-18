"""发起人认定与可见性唯一入口 app/actor.py：五处散落口径收口后的行为。

Input:  bases.InstBase 的临时实例（scaffold 生成；Claude、lark-cli 都是假的），内容全是虚构的
Output: unittest 结果
Pos:    tests/ 下的行为测试。对应 actor61 的五处：①“总是允许”键按编号；②次要飞书应用认主人带应用；③菜单卡片和 /tasks 一个口径；
        ④看得到的子任务管得了、主人专属不放宽；⑤合并请求隐私扫描和可见性缓存的两份过期时间。钩子零导入 actor 也在这里
"""
import ast
import json
import os
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
from bases import OWNER  # noqa: E402

MATE = 'ou_' + '2' * 32
OTHER = 'ou_' + '3' * 32
HUMAN = {'type': 'human', 'channel': 'feishu', 'id': MATE, 'name': '同事甲', 'owner': False, 'chat_type': 'group', 'chat_id': 'oc_g'}


class ActorBase(TB.InstBase):
    def setUp(self):
        super().setUp()
        self.b = self.e.b
        self.act = self.b.actor

    def reqs(self):
        return self.t._mod('perms').load(self.t._me())['reqs']

    def buttons(self, card):
        return [v for n in TB_CARD(card) if isinstance(n, dict) and 'value' in n for v in [n['value']]]


def TB_CARD(node):
    if isinstance(node, dict):
        yield node
        for v in node.values(): yield from TB_CARD(v)
    elif isinstance(node, list):
        for x in node: yield from TB_CARD(x)


class PureTest(TB.ProductThreadsCase):
    """不建实例就能测的：键、主人编号汇总、主体归一。"""

    def test_always_key_uses_id_then_name_then_nothing(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
        import actor  # noqa: E402  仓库里的纯函数模块，不认实例
        self.assertEqual(actor.always_key({'channel': 'feishu', 'id': MATE, 'name': '同事甲'}), '同事:feishu:' + MATE)
        self.assertEqual(actor.always_key({'channel': 'feishu', 'id': MATE, 'name': '改了名'}), '同事:feishu:' + MATE, '改显示名键不变')
        self.assertEqual(actor.always_key({'channel': 'feishu', 'id': OTHER, 'name': '同事甲'}), '同事:feishu:' + OTHER, '同名不同人键不同')
        self.assertEqual(actor.always_key({'channel': 'feishu', 'name': '老记录'}), '同事:feishu:老记录', '老记录完全没编号才退回显示名')
        self.assertEqual(actor.always_key({'channel': 'feishu'}), '', '认不出人不发“总是允许”')
        self.assertEqual(actor.always_key(None), '')

    def test_owner_ids_of_collects_every_app(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
        import actor  # noqa: E402
        cfg = {'owner_open_id': 'ou_main', 'channels': {'feishu': {'apps': [{'name': 'main'}, {'name': 'ops', 'owner_open_id': 'ou_ops'}]},
                                                        'wecom': {'owner_id': 'wx_owner', 'apps': {'name': 'w2', 'owner_open_id': 'wx2'}}, 'bad': 'x'}}
        self.assertEqual(actor.owner_ids_of(cfg), {'ou_main', 'ou_ops', 'wx_owner', 'wx2'})
        self.assertEqual(actor.owner_ids_of(cfg, ['ou_cached', 'ou_ops', '']), {'ou_main', 'ou_ops', 'wx_owner', 'wx2', 'ou_cached'})
        self.assertEqual(actor.owner_ids_of({}, ['', 'x']), {'x'})
        self.assertEqual(actor.owner_ids_of(None), set())

    def test_actor_of_passes_feishu_app_through(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
        import actor  # noqa: E402
        seen = []
        def is_owner(ev):
            seen.append(dict(ev)); return ev.get('sender_id') == 'ou_ops' and ev.get('feishu_app') == 'ops'
        a = actor.actor_of({'channel': 'feishu', 'sender_id': 'ou_ops', 'sender_name': '主人', 'feishu_app': 'ops'}, is_owner_fn=is_owner)
        self.assertEqual(a, {'type': 'human', 'channel': 'feishu', 'id': 'ou_ops', 'owner': True, 'app': 'ops', 'name': '主人'})
        self.assertEqual(seen, [{'channel': 'feishu', 'sender_id': 'ou_ops', 'sender_name': '主人', 'feishu_app': 'ops'}], '整个事件原样交给问身份的函数，feishu_app 不丢')
        ch = types.SimpleNamespace(name='feishu', is_owner=lambda ev: ev.get('feishu_app') == 'ops')
        self.assertTrue(actor.actor_of({'sender_id': 'ou_x', 'feishu_app': 'ops'}, channel_of_fn=lambda _e: ch)['owner'], '没给函数就问渠道对象')
        self.assertFalse(actor.actor_of({'sender_id': 'ou_x', 'feishu_app': 'main'}, channel_of_fn=lambda _e: ch)['owner'])
        self.assertEqual(actor.actor_of({'channel': 'feishu', 'sender_id': 'ou_x'}, channel_of_fn=lambda _e: ch)['channel'], 'feishu')
        self.assertEqual(actor.actor_of(dict(HUMAN, feishu_app='ops')), {'type': 'human', 'channel': 'feishu', 'id': MATE, 'owner': False, 'app': 'ops', 'name': '同事甲'}, '已有的发起人记录照记录认')
        self.assertEqual(actor.actor_of({'type': 'schedule', 'name': 'schedule', 'ref': 's1'}), {'type': 'system', 'channel': '', 'id': '', 'owner': False, 'app': '', 'name': 'schedule', 'ref': 's1'})
        self.assertEqual(actor.actor_of('x'), {'type': 'human', 'channel': '', 'id': '', 'owner': False, 'app': '', 'name': ''})

    def test_actor_of_does_not_trust_owner_without_sender(self):
        """没有人可问（没给 is_owner_fn、没有渠道对象）时，没有 sender_id 的字典自称 owner 不算：type 不是发起人记录、又没有发消息的人，
        它的 owner 没人校验过。带 sender_id 的事件、有人可问的、合法的发起人记录照旧。"""
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
        import actor  # noqa: E402
        self.assertEqual(actor.actor_of({'type': 'weird', 'owner': True}), {'type': 'human', 'channel': '', 'id': '', 'owner': False, 'app': '', 'name': ''})
        self.assertFalse(actor.actor_of({'owner': True, 'channel': 'feishu'})['owner'], '连 type 都没有的也一样')
        self.assertFalse(actor.actor_of({'type': 'weird', 'owner': True, 'sender_id': None})['owner'], 'sender_id 不是字符串，等于没有')
        self.assertFalse(actor.actor_of({'type': 'weird', 'owner': True, 'sender_id': ''})['owner'], 'sender_id 是空串，等于没有')
        self.assertTrue(actor.actor_of({'type': 'weird', 'owner': True, 'sender_id': 'ou_x'})['owner'], '带 sender_id 的事件照旧认自己写的 owner')
        self.assertTrue(actor.actor_of({'type': 'weird', 'owner': False, 'sender_id': 'ou_x'}, is_owner_fn=lambda _e: True)['owner'], '有人可问就问它')
        self.assertTrue(actor.actor_of(dict(HUMAN, owner=True, type='weird'), is_owner_fn=lambda _e: True)['owner'])
        self.assertTrue(actor.actor_of(dict(HUMAN, owner=True))['owner'], '合法的发起人记录照记录认')


class AlwaysKeyTest(ActorBase):
    def test_schedule_and_task_ask_share_one_key_by_id(self):
        """①同一个同事：定时任务请求和长任务请求的“总是允许”键完全一样，按编号认人；改了显示名仍命中，别人同名不冒充。"""
        self.b.sch.command = mock.Mock(return_value=(True, ''))
        self.b.sch.scope_text = lambda sc, tk: '范围：无'
        origin = {'channel': 'feishu', 'chat_type': 'group', 'chat_id': 'oc_g', 'key': 'grp:oc_g'}
        creator = {'owner': False, 'private': False, 'name': '同事甲', 'id': MATE, 'channel': 'feishu', 'origin': origin}
        task = self.e.task(owner=False, status='pending', member='Max', thing='把活做好', title='甲派的活')
        self.assertEqual(self.b.perm_sched_ask({'ref': 's1', 'member': 'Max'}, creator, '建一个'), ('pending', 'p1'))
        self.assertEqual(self.b.perm_task_ask(task, '同事甲（群里）', '甲派的活'), ('pending', 'p2'))
        key = '同事:feishu:' + MATE
        self.assertEqual([r['key'] for r in self.reqs()], [key, key], '两处键一致，都是编号')
        self.b.perm_decide('p1', 'always')
        P = self.t._mod('perms')
        self.assertIsNotNone(P.rule_for(self.t._me(), 'Max', '同事请求', key), '长任务请求盖得到同一把键')
        self.assertIsNone(P.rule_for(self.t._me(), 'Max', '同事请求', '同事:feishu:' + OTHER), '同名的别人盖不到')
        self.assertEqual(self.b.perm_sched_ask({'ref': 's2', 'member': 'Max'}, dict(creator, name='改了名'), '再建一个'), ('auto', ''), '改显示名后仍命中')
        self.assertEqual(self.b.sch.command.call_args.args[:3], (self.t._me(), 'approve', 's2'))

    def test_unrecognized_requester_never_gets_always(self):
        """②认不出人的请求（键是空串）不带“总是允许”：定时任务和长任务两处都一样，不会存下一条谁都能套的空键规则。"""
        self.b.sch.command = mock.Mock(return_value=(True, ''))
        self.b.sch.scope_text = lambda sc, tk: '范围：无'
        creator = {'owner': False, 'private': False, 'name': '', 'id': '', 'channel': '', 'origin': {}}
        task = self.e.task(owner=False, status='pending', member='Max', thing='把活做好', title='认不出的人派的活')
        self.assertEqual(self.b.perm_sched_ask({'ref': 's1', 'member': 'Max'}, creator, '建一个')[0], 'pending')
        self.assertEqual(self.b.perm_task_ask(dict(task, requester={}, initiator=None), '', '认不出的人派的活')[0], 'pending')
        self.assertEqual([(r['key'], r['can_always']) for r in self.reqs()], [('', False), ('', False)])

    def test_schedule_without_member_is_always_allowable_by_project(self):
        """③[定时] 块建的定时任务不挂成员：主体归到所属项目，“总是允许”发得出去；主人 /always 之后同一个同事改了显示名再建，直接批准。
        （直接调 perm_sched_ask，sc 照 [定时] 路径建出来的形状：没有 member、有 project；没走 schedule_directive 全链。）"""
        self.b.sch.command = mock.Mock(return_value=(True, ''))
        self.b.sch.scope_text = lambda sc, tk: '范围：无'
        creator = {'owner': False, 'private': False, 'name': '同事甲', 'id': MATE, 'channel': 'feishu', 'origin': {}}
        self.assertEqual(self.b.perm_sched_ask({'ref': 's1', 'project': 'acc'}, creator, '建一个'), ('pending', 'p1'))
        self.assertEqual([(r['subject'], r['can_always']) for r in self.reqs()], [('项目:acc', True)], '没挂成员也带上“总是允许”')
        self.b.perm_decide('p1', 'always')
        self.assertEqual(self.b.perm_sched_ask({'ref': 's2', 'project': 'acc'}, dict(creator, name='改了名'), '再建一个'), ('auto', ''), '改显示名后仍命中')
        self.assertEqual(self.b.sch.command.call_args.args[:3], (self.t._me(), 'approve', 's2'))


class SecondaryAppOwnerTest(TB.ProductThreadsCase):
    def setUp(self):
        super().setUp()
        self.multiapp()
        self.act = self.b.actor

    def multiapp(self, with_cached=False):
        def patch(c):
            apps = [{'name': 'main', 'credentials': 'state/feishu-credentials.json'},
                    {'name': 'ops', 'credentials': 'state/feishu-ops.json', 'bot_open_id': 'ou_bot_ops', 'owner_open_id': 'ou_owner_ops'},
                    {'name': 'ops2', 'credentials': 'state/feishu-ops2.json', 'bot_open_id': 'ou_bot_ops2'}]
            c['channels']['feishu']['apps'] = apps
        self.e = TB.Inst(self, cfg_patch=patch)
        self.t = self.e.t
        self.b = self.e.b
        (self.e.inst / 'state' / 'feishu-ops.json').write_text(json.dumps({'app_id': 'cli_ops', 'app_secret': 'sec_ops'}), encoding='utf-8')
        if with_cached:
            now = time.time()
            (self.e.inst / 'state' / 'feishu-owner-open-ids.json').write_text(json.dumps({'apps': {
                'ops2': {'open_id': 'ou_owner_ops2', 'source_open_id': OWNER, 'at': now, 'fp': self.b.actor.feishu_owner_fp(self.b.CFG, '')},   # 真缓存每行带写时的配置指纹；ops2 没有凭据文件，有效 app_id 是空
                'old': {'open_id': 'ou_owner_old', 'source_open_id': OWNER, 'at': now - 8 * 86400},
                'swap': {'open_id': 'ou_owner_swap', 'source_open_id': 'ou_other_main', 'at': now}}}), encoding='utf-8')

    def test_requester_initiator_knows_owner_under_each_app(self):
        """②次要飞书应用下主人的 open_id（配置里的、缓存里查到的）都认得出是主人；主应用编号在别的应用下、别人、过期的都不认。"""
        self.multiapp(with_cached=True)
        def ini(sender):
            return self.t._requester_initiator({'requester': {'channel': 'feishu', 'id': sender, 'name': 'x', 'owner': False}, 'origin': {'channel': 'feishu'}})
        self.assertTrue(ini('ou_owner_ops')['owner'], '配置里 ops 这项的 owner_open_id')
        self.assertTrue(ini('ou_owner_ops2')['owner'], '缓存里查到的 ops2 下的编号')
        self.assertTrue(ini(OWNER)['owner'], '主应用的编号')
        self.assertFalse(ini('ou_owner_old')['owner'], '过期的缓存不算主人')
        self.assertFalse(ini('ou_owner_swap')['owner'], '主应用编号换过之后，旧缓存的行不算')
        self.assertEqual(ini(MATE)['owner'], False, '同事不被误认成主人')

    def test_owner_cache_degrades_and_follows_config(self):
        """①缓存写坏了、读不到、时间不是数都不崩，认不出按非主人走；改了主人配置、换了应用凭据，缓存立刻作废（不看文件没变）。"""
        self.multiapp(with_cached=True)
        cache = self.e.inst / 'state' / 'feishu-owner-open-ids.json'
        good = cache.read_text(encoding='utf-8')
        def ini(sender):
            return self.t._requester_initiator({'requester': {'channel': 'feishu', 'id': sender, 'name': 'x', 'owner': False}, 'origin': {'channel': 'feishu'}})
        self.assertTrue(ini('ou_owner_ops2')['owner'], '指纹对得上才算主人')
        self.t.CFG['owner_union_id'] = 'on_new'
        self.assertEqual(ini('ou_owner_ops2')['owner'], False, '缓存文件没动，改了 owner_union_id 也立刻不认')
        self.t.CFG['owner_union_id'] = ''
        self.assertTrue(ini('ou_owner_ops2')['owner'], '改回去又认（空串和没写是一回事）')
        del self.t.CFG['owner_union_id']
        cred = self.e.inst / 'state' / 'feishu-ops2.json'
        cred.write_text(json.dumps({'app_id': 'cli_other', 'app_secret': 'sec'}), encoding='utf-8')
        self.assertEqual(ini('ou_owner_ops2')['owner'], False, '凭据文件换了应用（app_id 变了）')
        cred.unlink()
        self.assertTrue(ini('ou_owner_ops2')['owner'], '凭据文件撤了，回到写缓存时的配置')
        row = json.loads(good)['apps']['ops2']
        for bad in ('{broken', '[]', json.dumps({'apps': {'ops2': dict(row, at='yesterday'), 'ops': dict(row, at=True)}})):
            cache.write_text(bad, encoding='utf-8')
            self.assertEqual(ini('ou_owner_ops2')['owner'], False, bad)
        self.assertTrue(ini(OWNER)['owner'], '主应用的编号不受缓存影响')
        cache.write_text(good, encoding='utf-8')
        cache.chmod(0)
        self.addCleanup(lambda: cache.chmod(0o644) if cache.exists() else None)
        self.assertEqual(ini('ou_owner_ops2')['owner'], False, '读不到')
        cache.chmod(0o644)
        self.assertTrue(ini('ou_owner_ops2')['owner'])

    def test_owner_cache_ttl_is_rechecked_on_memory_hit(self):
        """内存缓存命中时也按当下的时间重算 7 天：文件没动、同一个进程跑过 8 天，缓存里的编号不再当主人（不靠重读文件）；
        文件和配置没变期间一次都不重读缓存文件。"""
        self.multiapp(with_cached=True)
        def ini(sender):
            return self.t._requester_initiator({'requester': {'channel': 'feishu', 'id': sender, 'name': 'x', 'owner': False}, 'origin': {'channel': 'feishu'}})
        cache = self.e.inst / 'state' / 'feishu-owner-open-ids.json'
        opened, real_open, real_time = [], open, time.time
        def spy_open(p, *a, **k):
            if os.fspath(p) == str(cache): opened.append(p)
            return real_open(p, *a, **k)
        base = real_time()
        with mock.patch('builtins.open', spy_open):
            self.assertTrue(ini('ou_owner_ops2')['owner'], '第一次：读文件，认得出')
            self.assertTrue(ini('ou_owner_ops2')['owner'], '第二次：内存缓存命中')
            self.assertEqual(len(opened), 1, '文件没动，不重读')
            with mock.patch.object(time, 'time', lambda: base + 8 * 86400):
                self.assertEqual(ini('ou_owner_ops2')['owner'], False, '过了 8 天：文件没动、内存缓存命中，过期的编号不再当主人')
            self.assertTrue(ini('ou_owner_ops2')['owner'], '时间回来又认得出来：变的是过期判断，缓存没被清掉')
            self.assertEqual(len(opened), 1, '整个过程缓存文件只读过一次')

    def test_menu_card_and_help_carry_the_app(self):
        """②菜单：在次要应用下点菜单的主人按那个应用认；help_text 也带 feishu_app；非主人不误认。"""
        self.multiapp()
        ch = self.b.channels.get('feishu')
        self.assertIn('/todo', json.dumps(ch.tasks_card('ou_owner_ops', 'ops'), ensure_ascii=False), 'ops 下的主人有“待办”按钮')
        self.assertNotIn('/todo', json.dumps(ch.tasks_card(OWNER, 'ops'), ensure_ascii=False), '主应用编号在 ops 下不是主人')
        self.assertNotIn('/todo', json.dumps(ch.tasks_card('ou_owner_ops', ''), ensure_ascii=False), 'ops 的编号在主应用下不是主人')
        self.assertNotIn('/todo', json.dumps(ch.tasks_card(MATE, 'ops'), ensure_ascii=False), '同事不是主人')
        seen, orig = [], self.b.help_text
        def spy(ev, owner, *a):
            seen.append((dict(ev), owner)); return orig(ev, owner, *a)
        with mock.patch.object(self.b, 'help_text', spy):
            self.b.menu_handle({'type': 'application.bot.menu_v6', 'event_key': 'more', 'operator_id': 'ou_owner_ops', 'event_id': 'm1', 'feishu_app': 'ops'})
        self.assertEqual([(e['feishu_app'], o) for e, o in seen], [('ops', True)], 'help_text 收到点的那个应用，并按它认出主人')


class VisibilityTest(ActorBase):
    def relayed(self):
        """同事甲在需求根下起的一轮（requester 继承根的，是主人；initiator 是同事甲）和别人的活。"""
        root = self.e.task(owner=True, status='open', thing='把活做好', title='根')
        node = self.e.task(owner=True, status='running', member='Max', thing='把活做好', title='甲起的子活', initiator=dict(HUMAN), tree={'root': root['id'], 'parent': root['id']})
        other = self.e.task(owner=False, status='running', member='Max', thing='把活做好', title='别人的活', requester={'channel': 'feishu', 'id': OTHER, 'name': '同事乙', 'owner': False})
        return root, node, other

    def test_menu_card_and_tasks_command_show_the_same(self):
        """③菜单卡片和 /tasks 同一个口径：成员转手、拆派出去的子任务两边都看得到，别人的活两边都看不到。"""
        _, node, other = self.relayed()
        ev = self.e.ev('/tasks', sender=MATE)
        ch = self.b.channels.get('feishu')
        cmd = self.b.task_command(dict(ev))
        card = self.b.tasks_text(ch.menu_tasks(MATE))
        for out in (cmd, card):
            self.assertIn('甲起的子活', out)
            self.assertNotIn('别人的活', out)
        self.assertEqual([t['id'] for t in ch.menu_tasks(MATE)], [t['id'] for t in self.t.all_tasks() if self.b.can_see(t, ev)], '菜单卡片问的就是 /tasks 用的 can_see')
        self.assertEqual([t['title'] for t in ch.menu_tasks(OTHER)], ['别人的活'], '同事乙只看自己发起的')
        self.assertEqual(len(ch.menu_tasks(OWNER)), len(self.t.all_tasks()), '主人看全部')

    def test_initiator_sees_and_steers_relayed_subtask(self):
        """④看得到就管得了：原发起人对负责人拆派/转手的子任务 can_see、can_steer 都真；同群别人都假；主人专属的仍只认主人。"""
        _, node, other = self.relayed()
        mate, other_ev = self.e.ev('x', sender=MATE), self.e.ev('x', sender=OTHER)
        self.assertTrue(self.b.can_see(node, mate)); self.assertTrue(self.b.can_steer(node, mate), 'requester 是主人、发起人是同事甲：甲管得了')
        self.assertTrue(self.b.can_see(node, self.e.ev('x'))); self.assertTrue(self.b.can_steer(node, self.e.ev('x')))
        for other_t in (other,):
            self.assertFalse(self.b.can_see(other_t, mate)); self.assertFalse(self.b.can_steer(other_t, mate))
        self.assertFalse(self.b.can_see(node, other_ev)); self.assertFalse(self.b.can_steer(node, other_ev), '同群别人既看不到也管不了')
        out = self.b.task_follow(mate, self.t.load(node['id']), '补一句：标题改成暖色')
        self.assertNotIn('不是你派的', out)
        self.assertIn('补一句：标题改成暖色', [x['text'] for x in self.t.inbox_items(node['id'])], '补充指令写进了子任务的收件箱')
        self.assertEqual(self.b.task_follow(other_ev, self.t.load(node['id']), '我来插一句'), '没有这个任务。', '同群别人看不到，也就插不进话')
        self.assertIn('主人', self.b.task_approve(mate, True, self.t.ref(node)), '审批仍只认主人')
        self.assertEqual(self.t.load(node['id'])['status'], 'running')


class MrPrivacyTest(TB.ProductThreadsCase):
    def test_visibility_cache_hours_are_deliberately_different(self):
        """⑤可见性缓存：服务 6 小时刷新，钩子放宽到 24 小时（跑得久的一轮不误拦私有仓库）——两处注释都写明对方，数值上钩子的不短于服务的。"""
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app')
        sys.path.insert(0, root)
        guard = ast.parse((open(os.path.join(root, 'hooks', 'git_guard.py'), encoding='utf-8').read()))
        hook_s = [n.value for n in ast.walk(guard) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'VISIBILITY_S' for t in n.targets) ]
        finish = ast.parse(open(os.path.join(root, 'tasks_finish.py'), encoding='utf-8').read())
        svc_s = [n.value for n in ast.walk(finish) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'GH_VISIBILITY_S' for t in n.targets) ]
        self.assertEqual([ast.unparse(v) for v in svc_s], ['6 * 3600']); self.assertEqual([ast.unparse(v) for v in hook_s], ['24 * 3600'])

    def test_hooks_never_import_actor(self):
        """⑤钩子目录零导入 actor：钩子只读 FCB_* 环境变量，不依赖这个服务模块。"""
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app', 'hooks')
        bad = []
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                p = os.path.join(dirpath, f)
                if f.endswith('.py'):
                    tree = ast.parse(open(p, encoding='utf-8').read())
                    for n in ast.walk(tree):
                        if isinstance(n, ast.Import) and any(a.name == 'actor' or a.name.startswith('actor.') for a in n.names): bad.append(p)
                        if isinstance(n, ast.ImportFrom) and (n.module or '') == 'actor': bad.append(p)
                elif f.endswith(('.sh', '.mjs')) and 'actor.py' in open(p, encoding='utf-8', errors='replace').read(): bad.append(p)
        self.assertEqual(bad, [])


if __name__ == '__main__':
    unittest.main()


class GroupVisibilityTest(ActorBase):
    """grpboard63：群聊可见性统一口径，非主人私聊不越权，O(1) 索引不重扫全部任务。"""

    def test_p2p_non_owner_only_sees_own_tasks_and_group_owner_same_group_only(self):
        own = self.e.task(owner=False, status='running', initiator=self.t.human_initiator(channel='feishu', id=MATE, name='同事甲', owner=False, chat_type='p2p', chat_id='oc_m'), requester={'channel': 'feishu', 'id': MATE, 'name': '同事甲', 'owner': False})
        owner_t = self.e.task(owner=True, status='running')
        own_g = self.e.task(owner=False, status='running', chat='oc_g', chat_type='group', initiator=self.t.human_initiator(channel='feishu', id=MATE, name='同事甲', owner=False, chat_type='group', chat_id='oc_g'), requester={'channel': 'feishu', 'id': MATE, 'name': '同事甲', 'owner': False})
        p2p_mate = {'channel': 'feishu', 'sender_id': MATE, 'sender_name': '同事甲', 'chat_type': 'p2p', 'chat_id': 'oc_m'}
        self.assertTrue(self.b.can_see(own, p2p_mate)); self.assertTrue(self.b.can_steer(own, p2p_mate))
        self.assertFalse(self.b.can_see(owner_t, p2p_mate)); self.assertFalse(self.b.can_steer(owner_t, p2p_mate))
        self.assertTrue(self.b.can_see(own_g, p2p_mate), '自己的任务在私聊也能看到')
        g_owner = {'channel': 'feishu', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': 'oc_g'}
        colleague_g = self.e.task(owner=False, status='running', chat='oc_g', chat_type='group', initiator=self.t.human_initiator(channel='feishu', id=MATE, name='同事甲', owner=False, chat_type='group', chat_id='oc_g'), requester={'channel': 'feishu', 'id': MATE, 'name': '同事甲', 'owner': False})
        other_g = self.e.task(owner=True, status='running', chat='oc_b', chat_type='group')
        self.assertTrue(self.b.can_steer(colleague_g, g_owner), '群 A 主人能管同群同事任务')
        self.assertFalse(self.b.can_steer(other_g, g_owner), '群 A 主人不能管群 B 任务')
        self.assertTrue(self.b.can_steer(other_g, {'channel': 'feishu', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'p2p', 'chat_id': 'oc_p'}))
        self.assertEqual(self.b.group_entry_visible({'initiator': self.t.human_initiator(channel='feishu', id=MATE, name='同事甲', owner=False, chat_type='group', chat_id='oc_g')}, {'chat_type': 'group', 'channel': 'feishu', 'chat_id': 'oc_g'}, kind='adds'), True)
        self.assertFalse(self.b.group_entry_visible({'initiator': self.t.human_initiator(channel='feishu', id=MATE, name='同事甲', owner=False, chat_type='p2p', chat_id='oc_m')}, {'chat_type': 'group', 'channel': 'feishu', 'chat_id': 'oc_g'}, kind='adds'))

    def test_visible_pool_and_menu_do_not_rescan_all_tasks(self):
        for i in range(16):
            self.e.task(owner=False, status='running', title=f'活{i}', initiator=self.t.human_initiator(channel='feishu', id=MATE, name='同事甲', owner=False, chat_type='p2p', chat_id='oc_m'), requester={'channel': 'feishu', 'id': MATE, 'name': '同事甲', 'owner': False})
        orig = self.t.all_tasks; calls = []
        def wrapped(*a, **k):
            calls.append(1); return orig(*a, **k)
        self.t.all_tasks = wrapped
        ev = {'channel': 'feishu', 'sender_id': MATE, 'sender_name': '同事甲', 'chat_type': 'p2p', 'chat_id': 'oc_m'}
        seen, pool, by_id = self.b.visible_pool(ev)
        self.assertEqual(len(seen), 16)
        self.assertEqual(len(calls), 1, '单遍读全部任务建索引')
        self.assertEqual(set(by_id), {x['id'] for x in pool})

    def test_group_ref_denied_uses_seen_then_owner_full_pool(self):
        g = self.e.task(owner=True, status='done', chat='oc_g', chat_type='group')
        b = self.e.task(owner=True, status='running', chat='oc_b', chat_type='group')
        priv = self.e.task(owner=True, status='running')
        ev_g = {'channel': 'feishu', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': 'oc_g'}
        seen, pool, by_id = self.b.visible_pool(ev_g)
        self.assertEqual(self.b.group_ref_denied(self.t.ref(g), ev_g, seen, pool, by_id), '')
        self.assertEqual(self.b.group_ref_denied(self.t.ref(b), ev_g, seen, pool, by_id), self.t.tr('task.other_group_ref'))
        self.assertEqual(self.b.group_ref_denied(self.t.ref(priv), ev_g, seen, pool, by_id), self.t.tr('task.private_origin_group'))
        ev_m = {'channel': 'feishu', 'sender_id': MATE, 'sender_name': '同事甲', 'chat_type': 'group', 'chat_id': 'oc_g'}
        seen2, pool2, by2 = self.b.visible_pool(ev_m)
        self.assertEqual(self.b.group_ref_denied(self.t.ref(g), ev_m, seen2, pool2, by2), self.t.tr('task.not_visible'))
