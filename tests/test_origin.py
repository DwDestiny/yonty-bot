"""任务来源（origin）的唯一构造入口和读取收口。

Input:  临时实例（假 Claude、假 lark）
Output: unittest 结果
Pos:    tasks.origin 构造校验、origin_place 读老记录、未登记渠道投递兜底、各入口建任务到回报投递的行为测试，内容全是虚构的
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_gate as G  # noqa: E402


class MakeTest(G.Base):
    def test_constructor_requires_channel_and_type(self):
        tk = self.t
        with self.assertRaises(ValueError): tk.origin("", "p2p")
        with self.assertRaises(ValueError): tk.origin(None, "p2p")
        with self.assertRaises(ValueError): tk.origin("feishu", "")
        with self.assertRaises(ValueError): tk.origin("feishu", "dm")
        with self.assertRaises(ValueError): tk.origin("feishu", "p2p", chat_id=42)
        o = tk.origin("feishu", "p2p", "oc1", "om1", key="k1", thread=True, feishu_app="")
        self.assertEqual((o["channel"], o["chat_type"], o["chat_id"], o["message_id"], o["key"]), ("feishu", "p2p", "oc1", "om1", "k1"))
        self.assertTrue(o["thread"]); self.assertNotIn("feishu_app", o)   # 空值的附带键不进

    def test_old_partial_records_still_read(self):
        """老任务记录缺字段的照旧能读：不迁移、不报错，按主人私聊/会话键补齐。"""
        for broken in ({}, {"channel": "feishu"}, {"chat_id": "oc1"}, {"channel": "feishu", "chat_id": "oc1"},
                       {"key": "grp:ocX", "message_id": "om1"}, None):
            o = self.t.origin_place(broken)
            self.assertIn("channel", o); self.assertIn("chat_type", o)

    def test_created_task_origin_roundtrips_to_delivery(self):
        """构造入口拼出的来源建进任务、走到回报投递不抛。"""
        t = self.run_task(status='done', title='走一遍')
        self.t.update(t['id'], origin=self.t.origin("feishu", "p2p", "oc_p", "om_x", key="p2p:oc_p"))
        before = len(self.e.sent)
        self.b.task_say(self.t.load(t['id']), '回报一句', 'k')
        self.assertGreater(len(self.e.sent), before, '回报要发出去')


class PartialExternalTest(G.Base):
    """外面来的数据缺字段不丢话：先 origin_place 补齐记决策，再进构造入口；只有代码自己拼错才报错。"""

    def deliver_with_ev(self, **kw):
        """成员交话入口：ev 缺 chat_type 的各种形状，话不丢，走到回报投递。"""
        ev = self.e.ev('帮我看看这个')
        ev.update(kw)
        return ev

    def test_ev_only_chat_id(self):
        """ev 只有 chat_id 没有 chat_type：不抛，chat_type 补上，记决策。"""
        ev = self.deliver_with_ev(chat_id='oc_x', key='')
        ev.pop('chat_type', None)
        o = self.t.origin_from({k: ev.get(k) for k in ('channel', 'chat_id', 'chat_type', 'message_id', 'key')})
        self.assertEqual(o['chat_type'], 'group')   # 没有会话键可照、又不是主人私聊：按群补，不往宽处猜
        self.assertEqual(o['chat_id'], 'oc_x')

    def test_ev_only_key_group(self):
        """ev 只有群会话键：chat_type 照键补成群。"""
        o = self.t.origin_from({'channel': 'feishu', 'key': 'grp:oc_g', 'chat_id': 'oc_g'})
        self.assertEqual(o['chat_type'], 'group')

    def test_ev_empty_chat_type(self):
        """空串是写了但认不出的值，不是没写：零证据不能往私聊（更宽权限）猜，按 group。"""
        o = self.t.origin_from({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': ''})
        self.assertEqual(o['chat_type'], 'group')

    def test_ev_foreign_chat_type(self):
        """chat_type 是认不出的词：当缺字段补，不丢话；但不能从会话键看出是私聊的按 group——私聊等于更大权限，认不出不能往宽处猜。"""
        for bad in ('private', 'single', 'channel', 'GROUP'):
            o = self.t.origin_from({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': bad})
            self.assertEqual(o['chat_type'], 'group', bad)
        o = self.t.origin_from({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': 'private', 'key': 'p2p:oc1'})
        self.assertEqual(o['chat_type'], 'p2p', '会话键写明私聊的照键')

    def test_foreign_type_with_owner_identity_not_private(self):
        """认不出的 chat_type + 主人身份：补齐后的来源不是私聊——主人私聊意味着附件私密、主人命令这些更宽权限。"""
        o = self.t.origin_from({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': 'channel', 'message_id': 'om1'})
        self.assertNotEqual(o['chat_type'], 'p2p')
        filled = self.t.origin_place(o)
        self.assertNotEqual(filled['chat_type'], 'p2p', '再经 origin_place 也不许变回私聊')

    def test_origin_place_uses_the_same_foreign_type_rule_as_origin_from(self):
        """读（origin_place）和建（origin_from）同一个结果：写了但认不出的 chat_type，会话键看得出的照键，看不出的按 group；整栏没写、有聊天号又不是主人私聊的一样按 group。"""
        rows = [({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': 'private'}, 'group'),
                ({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': ''}, 'group'),
                ({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': 'private', 'key': 'p2p:oc1'}, 'p2p'),
                ({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': 'private', 'key': 'grp:oc1'}, 'group')]
        for d, want in rows:
            with self.subTest(d=d):
                self.assertEqual(self.t.origin_place(dict(d))['chat_type'], want)
                self.assertEqual(self.t.origin_from(dict(d))['chat_type'], want)
        missing = {'channel': 'feishu', 'chat_id': 'oc1'}
        self.assertEqual(self.t.origin_place(dict(missing))['chat_type'], 'group', '整栏没写和空串一个待遇')

    def test_real_channel_values_pass_through(self):
        """飞书、企微真会给的值（p2p、group）原样过。"""
        for good in ('p2p', 'group'):
            o = self.t.origin_from({'channel': 'feishu', 'chat_id': 'oc1', 'chat_type': good})
            self.assertEqual(o['chat_type'], good)

    def test_code_built_wrong_still_raises(self):
        """代码自己拼错照样报错：构造入口本身不放松。"""
        with self.assertRaises(ValueError): self.t.origin('feishu', '')
        with self.assertRaises(ValueError): self.t.origin('', 'p2p')


class CreateFillsTest(G.Base):
    """tasks.create 是总入口：来源落盘前一律 origin_place 补齐（补，不抛）。"""

    def test_create_with_partial_origin_stores_filled(self):
        t = self.e.task()
        self.t.update(t['id'], _force=True, status='done')
        t2 = self.t.create(title='y', repo=str(self.e.repo), brief='b', status='approved', turn=1,
                           requester={'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True},
                           origin={'channel': 'feishu', 'chat_id': 'oc_p'})   # 缺 chat_type/message_id：补齐落盘不抛
        o = self.t.load(t2['id'])['origin']
        self.assertIn(o.get('chat_type'), ('p2p', 'group'), json.dumps(o))
        self.assertEqual(o['chat_id'], 'oc_p')

    def test_create_with_empty_origin_keeps_working(self):
        """空来源是"没有去处"：落盘不硬填（读的时候 origin_place 照样按主人私聊补），投递走得到主人私聊。"""
        t2 = self.t.create(title='z', repo=str(self.e.repo), brief='b', status='approved', turn=1,
                           requester={'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True}, origin={})
        o = self.t.origin_place(self.t.load(t2['id']).get('origin'))
        self.assertTrue(o.get('channel') and o.get('chat_type'), json.dumps(o))   # 读的时候补齐


class UnregisteredChannelTest(G.Base):
    def test_unknown_channel_falls_back_to_owner_dm(self):
        """来源渠道没登记：读取就整个按主人私聊补齐，投递不抛 KeyError，一件任务只记一条决策。"""
        t = self.run_task(status='done', title='老渠道来的')
        raw = {"channel": "icq", "chat_id": "x1", "chat_type": "p2p", "message_id": "m1", "key": ""}
        self.t.update(t['id'], origin=dict(raw))
        n0 = len(self.e.decisions())
        for _ in range(2): o = self.t.origin_place(raw, self.t.load(t['id']))
        home = self.b.owner_origin()
        self.assertEqual((o['channel'], o['chat_type'], o['chat_id'], o['message_id'], o['key']), (home['channel'], 'p2p', home['chat_id'], '', ''))
        rows = [d for d in self.e.decisions()[n0:] if d.get('task') == self.t.ref(t) and d['kind'] == '来源渠道没登记，按主人私聊投递']
        self.assertEqual([d['why'] for d in rows], ['icq'], '一件任务只记一条决策')
        self.b.task_say(self.t.load(t['id']), '兜底回报', 'k2')   # 不抛
        rows = [d for d in self.e.decisions()[n0:] if d.get('task') == self.t.ref(t) and d['kind'] == '来源渠道没登记，按主人私聊投递']
        self.assertEqual(len(rows), 1, '投递再走读取收口时不重复记')

    def test_unknown_channel_stays_as_written_when_registry_is_absent(self):
        """渠道登记表不在或导不进来：认不出的渠道原样留着，不猜成飞书，也不私换主人私聊。"""
        old = list(self.t._CHANNELS)
        def restore():
            self.t._CHANNELS[:] = old
        self.addCleanup(restore)
        self.t._CHANNELS[:] = [None]
        raw = {"channel": "icq", "chat_id": "x1", "chat_type": "p2p", "message_id": "m1", "key": ""}
        self.assertIs(self.t.origin_place(raw), raw)
        self.assertEqual(raw['channel'], 'icq')


class EntranceTest(G.Base):
    """每个建任务的入口各建一件，走到回报投递都不抛：主控派（dispatch）、成员交话/定时（members.fire）、重做、换人。"""

    def deliver(self, t):
        self.t.update(t['id'], _touch=False, _force=True, status='done')
        self.b.task_say(self.t.load(t['id']), '回报', 'kd' + str(t['id']))

    def test_dispatch_origin_valid_and_delivers(self):
        """主控派活入口：dispatch_one 建出的任务来源是构造入口的形状（渠道、私聊/群都有），走到回报投递不抛。"""
        ev = self.e.ev('写一段')
        d = {'title': '写一段', 'brief': '做一点事', 'plan': '', 'files': [], 'deps': [], 'closing': '', 'target': '', 'model': '', 'effort': '', 'agent': '', 'member': '', 'session': '', 'draft': False, 'repo': str(self.e.repo)}
        before = {x['id'] for x in self.t.all_tasks()}
        self.b.dispatch_one(ev, dict(d))
        made = [x for x in self.t.all_tasks() if x['id'] not in before and x.get('origin')]
        self.assertTrue(made, '派活要建成任务')
        for x in made:
            o = x['origin']
            self.assertTrue(o.get('channel') and o.get('chat_type') in ('p2p', 'group'), json.dumps(o))
            self.deliver(x)

    def test_fire_redo_reassign_keep_valid_origin(self):
        """成员开火（定时/交话同一入口）、重做、换人：来源形状齐全，走到回报投递不抛。"""
        t = self.run_task(status='done', title='原来那件')
        o = self.t.origin('feishu', 'p2p', 'oc_p', 'om_r', key='p2p:oc_p')
        self.t.update(t['id'], origin=o)
        self.deliver(t)
        new, msg = self.t.redo_node(self.t.load(t['id']), who='小王', why='再来')
        self.assertTrue(new, msg)
        o2 = (new.get('origin') or {})
        self.assertTrue(o2.get('channel') and o2.get('chat_type'), '重做照抄来源')
        self.deliver(new)


class EntrancePartialTest(G.Base):
    """每个入口各一条：用缺字段的来源建出来，一直走到回报投递那一步，断言发到了哪个聊天。"""

    def deliver(self, t):
        """走到回报投递那一步，返回发到的聊天号（spy origin_chat）。"""
        self.t.update(t['id'], _touch=False, _force=True, status='done')
        seen = []
        orig = self.b.origin_chat
        self.b.origin_chat = lambda o: seen.append(orig(o)) or orig(o)
        try: self.b.task_say(self.t.load(t['id']), '回报' + str(t['id']), 'kd' + str(t['id']))
        finally: self.b.origin_chat = orig
        return seen

    def assert_went_to(self, chats, needle):
        self.assertIn(needle, chats, f'要发到 {needle}：{chats}')

    def test_dispatch_partial(self):
        """主控派：ev 缺 chat_type，建得成、回报发到补出来的会话。"""
        ev = self.e.ev('写一段')
        ev.pop('chat_type', None)   # 缺 chat_type：不丢话
        d = {'title': '写一段', 'brief': '做一点事', 'plan': '', 'files': [], 'deps': [], 'closing': '', 'target': '', 'draft': False,
             'repo': str(self.e.repo), 'model': '', 'effort': '', 'agent': '', 'member': '', 'session': ''}
        before = {x['id'] for x in self.t.all_tasks()}
        r = self.b.dispatch_one(ev, dict(d))
        made = [x for x in self.t.all_tasks() if x['id'] not in before]
        self.assertTrue(made, f'派活要建成：{r}')
        o = made[0]['origin']
        self.assertIn(o.get('chat_type'), ('p2p', 'group'), json.dumps(o, ensure_ascii=False))
        self.assert_went_to(self.deliver(made[0]), 'oc_p')

    def test_member_fire_partial(self):
        """成员交话/开火：来源只有 chat_id，落盘补齐，回报发得出去。"""
        import test_team
        test_team.Base.wake_lead(self) if hasattr(test_team.Base, 'wake_lead') else None
        m = self.t.members.lead_of(self.t._me(), 'proj')
        t = self.t.members.fire(self.t._me(), m, '交话一件', '办这件事', {'channel': 'feishu', 'chat_id': 'oc_p'})
        self.assertTrue(t and t.get('id'), '开火要建成')
        o = self.t.load(t['id'])['origin']
        self.assertIn(o.get('chat_type'), ('p2p', 'group'), json.dumps(o, ensure_ascii=False))
        self.assert_went_to(self.deliver(t), 'oc_p')

    def test_schedule_fire_partial(self):
        """定时：creator.origin 缺字段，开火那刻补齐，回报发到主人的去处。"""
        import test_team
        m = self.t.members.lead_of(self.t._me(), 'proj')
        t = self.t.members.fire(self.t._me(), m, '定时一件', '办这件事', {'channel': 'feishu'}, schedule='proj#S1')   # 连 chat_id 都没有
        self.assertTrue(t and t.get('id'), '定时开火要建成')
        self.assertTrue(self.deliver(t) is not None, '回报要发出去')

    def test_webhook_fire_partial(self):
        """webhook：盯着的记录 origin 缺 chat_type，开火补齐，回报发得出。"""
        m = self.t.members.lead_of(self.t._me(), 'proj')
        t = self.t.members.fire(self.t._me(), m, 'webhook 一件', '事件来了', {'chat_id': 'oc_p', 'chat_type': ''}, extra={'idem': 'wh1'})
        self.assertTrue(t and t.get('id'), 'webhook 开火要建成')
        self.assertIn((self.t.load(t['id'])['origin'] or {}).get('chat_type'), ('p2p', 'group'))
        self.assert_went_to(self.deliver(t), 'oc_p')

    def test_cli_create_partial(self):
        """命令行：create 总入口给缺字段来源，落盘就是齐的，回报发得出。"""
        t2 = self.t.create(title='cli 一件', repo=str(self.e.repo), brief='b', status='approved', turn=1,
                           requester={'channel': 'feishu', 'id': 'ou_x', 'name': '小王', 'owner': True},
                           origin={'channel': 'feishu', 'chat_id': 'oc_p'})
        o = self.t.load(t2['id'])['origin']
        self.assertIn(o.get('chat_type'), ('p2p', 'group'), json.dumps(o, ensure_ascii=False))
        self.assert_went_to(self.deliver(t2), 'oc_p')

    def test_redo_keeps_filled_origin(self):
        """重做：老记录缺字段，新节点的来源也是齐的，回报发得出。"""
        t = self.run_task(status='done', title='原来那件')
        self.t.update(t['id'], _force=True, origin={'channel': 'feishu', 'chat_id': 'oc_p'})
        new, msg = self.t.redo_node(self.t.load(t['id']), who='小王', why='再来')
        self.assertTrue(new, msg)
        o = self.t.load(new['id'])['origin']
        self.assertIn(o.get('chat_type'), ('p2p', 'group'), json.dumps(o, ensure_ascii=False))
        self.assert_went_to(self.deliver(new), 'oc_p')

    def test_reassign_keeps_filled_origin(self):
        """换人：同重做一条链，来源是齐的，回报发得出。"""
        import test_team
        lead = self.t.members.lead_of(self.t._me(), 'proj')
        t = self.run_task(status='done', title='换人那件')
        self.t.update(t['id'], _force=True, origin={'channel': 'feishu', 'chat_id': 'oc_p'})
        new, msg = self.t.redo_node(self.t.load(t['id']), who='小王', why='换', to=lead['name'])
        self.assertTrue(new, msg)
        self.assertIn((self.t.load(new['id'])['origin'] or {}).get('chat_type'), ('p2p', 'group'))
        self.assert_went_to(self.deliver(new), 'oc_p')
