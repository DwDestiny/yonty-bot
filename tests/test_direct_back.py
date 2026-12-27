"""直达通道的回程和去程细节（5.0 S3d）：成员的话往上交、10 分钟 10 条的合成、回话发回来源聊天、送不到的兜底、抄送账只记真送到的、留言不叫醒、deliver 的幂等和附件、引用识别、非 Claude 智能体的对话轮硬拦。

Input:  test_direct.DirectBase 生成的临时实例（项目 proj 的主负责人 Max，假 Claude、假 lark）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。新增的测试做过反向核对：拿掉对应的实现，它会变红（结果见各块交回）
"""
import json
import os
import pathlib
import sys
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_direct as D  # noqa: E402


class Base(D.DirectBase):
    def running(self, who='Max', **kw):
        """成员名下一个在跑的任务（对话轮）。"""
        self.say(f'{who}：做个页面')
        t = self.mine(who)[0]
        self.t.update(t['id'], status='running', **kw)
        return self.t.load(t['id'])

    def finish(self, t, kind='done', text='做好了', **ev):
        self.t.update(t['id'], status={'done': 'done', 'failed': 'failed', 'question': 'waiting'}[kind], **({'finished': time.time()} if kind == 'done' else {}))
        self.t.event(t['id'], kind, text, **dict({'body': text, 'note': ''}, **ev))
        self.e.tick(); self.b.delivery_tick(); self.e.drain()

    def cc(self): return self.b.cc_text()

    def cmd(self, t, *args, text=''):
        """成员的任务里交一条命令（真的跑 tasks.py，经身份套接字认人），返回回执 dict。"""
        self.b.grant(os.getpid(), {'task': t['id']})
        try: r = self.run_cmd(list(args), text)
        finally: self.b.ungrant(os.getpid())
        return json.loads(r.stdout.strip().splitlines()[-1])


class DirectLimitTest(Base):
    def test_more_than_ten_in_ten_minutes_become_one_summary(self):
        """同一成员 10 分钟内直发主人超过 10 条：前 10 条原样各发一条，后面的合成一条摘要，成员收到服务的提示（规格 7 节 S3）。"""
        t = self.running()
        for i in range(13):
            self.assertTrue(self.cmd(t, 'send', '--to', '主人', '--kind', '留言', '--text', f'第 {i} 条 LIM')['ok'])
            self.b.delivery_tick(); self.e.drain()
        dm = [x for x in self.dms() if 'LIM' in x]
        single = [x for x in dm if x.startswith('【Max · 宣发经理】\n第 ')]
        summary = [x for x in dm if '合成一条' in x]
        self.assertEqual(len(single), 10, dm)
        self.assertEqual(len(summary), 3, '超出后每一拍各合成一条摘要')   # 每拍只来一条，各自超限，各合一条
        self.assertTrue(any('超过 10 条' in x['text'] and x['who'] == '服务' for x in self.t.inbox_items(t['id'])), '告诉成员少发几条')


class OriginChatTest(Base):
    def test_coworker_task_reply_goes_back_to_origin_chat_not_owner_dm(self):
        """同事在绑定群里发的消息：成员的完成回话发回那个群，不发主人私聊（规格 2.6）。"""
        self.b.bindings['oc_g'] = 'proj'
        self.say('这个页面有个错字', sender='ou_mate', chat='oc_g', chat_type='group')
        t = self.mine()[0]; self.t.update(t['id'], status='running')
        n0 = len(self.dms())
        self.finish(self.t.load(t['id']), 'done', '错字改了 GRP-1')
        self.assertEqual(len(self.dms()), n0, '没发主人私聊')
        grp = [c for a, mid, c in self.e.sent if a == 'reply' and mid == t['origin']['message_id'] and 'GRP-1' in c]   # 回到消息来的那条（群里）
        self.assertEqual(len(grp), 1, self.e.out()[-500:])
        self.assertTrue(grp[0].startswith('【Max · 宣发经理】\n错字改了 GRP-1'), grp[0])

    def test_task_whose_origin_has_only_a_session_key_still_reports(self):
        """主控代建的定时任务，来源只有会话键，没有聊天 ID 和可引用的消息：回话按键里的聊天发出去，不报错、不反复重试（5.0.1）。"""
        t = self.running()
        o = t['origin']
        self.t.update(t['id'], origin={'channel': 'feishu', 'key': o['key'], 'chat_type': 'p2p'}, requester=dict(t['requester'], owner=False, id='schedule'))
        t = self.t.load(t['id'])
        self.assertEqual(self.b.origin_chat(t['origin']), o['chat_id'])
        self.assertEqual(self.b.relay_ev(t)['chat_id'], o['chat_id'])
        n0 = len(self.e.sent)
        with self.assertNoLogs(self.b.log, 'ERROR'):
            self.finish(t, 'done', '跑完了 KEY-1')
        got = [x for x in self.e.sent[n0:] if 'KEY-1' in x[2]]
        self.assertEqual(len(got), 1, self.e.sent[n0:])
        self.assertEqual(self.t.load(t['id']).get('post_fail', 0), 0)

    def test_origin_chat_reads_every_key_shape(self):
        oc = self.b.origin_chat
        self.assertEqual([oc({'key': 'p2p:oc_a'}), oc({'key': 'grp:oc_b:omt_1'}), oc({'key': 'wx:p2p:u1'}), oc({'key': 'wx:grp:g1'}), oc({'key': ''}), oc({}), oc({'chat_id': 'c', 'key': 'p2p:x'})],
                         ['oc_a', 'oc_b', 'u1', 'g1', '', '', 'c'])


class ReturnPathsTest(Base):
    def test_send_question_and_failure_reach_owner_verbatim_once_and_cc(self):
        """负责人的 send --to 主人、提问、失败三条回程：各只发一条、正文原样、署成员名、主控没被起，抄送账各记一行（规格 2.3）。"""
        t = self.running(); n0 = len(self.e.streams)
        self.assertTrue(self.cmd(t, 'send', '--to', '主人', '--kind', '方向', '--text', '定价要不要降？\n  我倾向不降 SEND-1')['ok'])
        self.b.delivery_tick(); self.e.drain()
        self.finish(t, 'question', '用 A 还是 B？ ASK-1')
        t2 = self.e.task(member='Max', thing='成员-Max', title='交付失败', status='running'); self.finish(t2, 'failed', '结论：BLOCKED（测试挂了 FAIL-1）')
        for key in ('SEND-1', 'ASK-1'):
            dm = [x for x in self.dms() if key in x]
            self.assertEqual(len(dm), 1, key)
            self.assertTrue(dm[0].startswith('【Max · 宣发经理】\n'), dm[0])
        fail = [x for x in self.dms() if 'FAIL-1' in x]
        self.assertEqual(len(fail), 1, fail)
        self.assertFalse(fail[0].startswith('【Max · 宣发经理】\n'), fail[0])
        self.assertIn('Max · 宣发经理', fail[0]); self.assertIn('/task', fail[0])
        fail_rec = next(r for r in self.t.dl.load(self.me) if r.get('direct') and 'FAIL-1' in r['text'])
        self.assertTrue(fail_rec.get('svc'), fail_rec)
        self.assertIn('定价要不要降？\n  我倾向不降 SEND-1', [x for x in self.dms() if 'SEND-1' in x][0], '换行、缩进一个字不改')
        self.assertEqual(len(self.e.streams), n0, '主控没被起')
        recs = {r['text']: r for r in self.t.dl.load(self.me) if r.get('direct')}
        self.assertTrue(next(r for k, r in recs.items() if 'ASK-1' in k)['need'], '提问要回复')
        rows = [x for x in self.b.cc_rows() if x['dir'] == '→主人']
        self.assertEqual(len(rows), 3, self.cc())

    def test_members_words_not_merged_not_deduped_not_cut(self):
        """成员原样不合并、不去重、不截断：同一句话发两次是两条，三千字的话全文送到（规格 7 节 S3）。"""
        t = self.running(); long = '长' * 3000 + 'END'
        for txt in ('一样的话 DUP-1', '一样的话 DUP-1', long):
            self.assertTrue(self.cmd(t, 'send', '--to', '主人', '--kind', '留言', '--text', txt)['ok'])
            self.b.delivery_tick(); self.e.drain()
        dm = self.dms()
        self.assertEqual(len([x for x in dm if 'DUP-1' in x]), 2)
        self.assertTrue(any(x.endswith(long) for x in dm), '全文')

    def test_upper_is_member_report_goes_to_inbox(self):
        """上级是成员（Max）时，下级（Bob）的完成写进 Max 的收件箱，不发主人（test_upward_relay 有整组；这里只钉在 direct 夹具上）。"""
        self.member('Bob', parent='Max')
        mt = self.running('Max'); bt = self.running('Bob')
        self.finish(bt, 'done', 'Bob 做完了 UP-9')
        self.assertTrue([x for x in self.t.inbox_items(mt['id']) if 'UP-9' in x['text']])
        self.assertFalse([x for x in self.dms() if 'UP-9' in x])


class FallbackTest(Base):
    def setUp(self):
        super().setUp()
        self.member('Bob', parent='Max')

    def woken(self, n0): return len(self.e.streams) > n0

    def test_project_without_lead_goes_to_controller_and_is_not_cc_ed(self):
        """项目没有主负责人（nolead）：下级的回报不当成送到了，交主控，posted 只推一格，抄送账不记“→负责人”（规格 12.3、12.8）。"""
        self.say('Bob：写脚本'); bt = self.mine('Bob')[0]; self.t.update(bt['id'], status='running')
        self.say('Max：先收着'); mt = self.mine('Max')[0]; self.t.update(mt['id'], status='running')
        p = self.M.pload(self.me); p['proj']['lead'] = ''; self.M.psave(self.me, p)
        n0 = len(self.e.streams)
        self.finish(self.t.load(bt['id']), 'done', '脚本好了 NOLEAD-1')
        self.assertTrue(self.woken(n0), '主控被叫起来了')
        self.assertFalse([x for x in self.t.inbox_items(mt['id']) if 'NOLEAD-1' in x['text']], '没写进没有负责人的项目的收件箱')
        self.assertEqual(self.t.load(bt['id'])['posted'], 1)
        self.assertNotIn('→Max', self.cc())

    def test_send_to_upper_without_lead_says_not_delivered(self):
        """同上，成员自己 send 给上级：回执说没送到，不是“已送到”，抄送账不记。"""
        self.say('Bob：写脚本'); bt = self.mine('Bob')[0]; self.t.update(bt['id'], status='running')
        p = self.M.pload(self.me); p['proj']['lead'] = ''; self.M.psave(self.me, p)
        r = self.cmd(bt, 'send', '--to', '上级', '--kind', '问题', '--text', '你在吗 NOLEAD-2')
        self.assertIn('没送到', json.dumps(r, ensure_ascii=False))
        self.assertNotIn('NOLEAD-2', self.cc())

    def test_member_turn_cannot_start_goes_to_controller(self):
        """成员那一轮起不来（起任务时报错）：回报交主控，至少送到一次，posted 只推一格，抄送账没有“→”（规格 12.3）。"""
        self.say('Bob：写脚本'); bt = self.mine('Bob')[0]; self.t.update(bt['id'], status='running')
        orig = self.M.fire
        def boom(*a, **k): raise RuntimeError('起不来')
        self.M.fire = boom; self.addCleanup(setattr, self.M, 'fire', orig)
        n0 = len(self.e.streams)
        self.finish(self.t.load(bt['id']), 'done', '脚本好了 BOOM-1')
        self.assertTrue(self.woken(n0)); self.assertEqual(self.t.load(bt['id'])['posted'], 1)
        self.assertNotIn('→Max', self.cc())


class CcTest(Base):
    def test_unsent_direct_not_in_cc_until_really_sent(self):
        """抄送账只记真送到的（规格 12.8）：发主人私聊失败时不记，重发成功后才记一行。"""
        t = self.running(); orig = self.b.owner_post
        self.b.owner_post = lambda *a, **k: (None, False)
        self.cmd(t, 'send', '--to', '主人', '--kind', '留言', '--text', '没发出去 CC-1')
        self.b.delivery_tick(); self.e.drain()
        self.assertNotIn('CC-1', self.cc())
        self.b.owner_post = orig
        for r in self.t.dl.load(self.me):
            if r.get('direct'): self.t.dl.update(self.me, r['id'], send_at=0)
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if 'CC-1' in x]), 1, [(r['status'], r.get('send_fail'), r.get('send_at')) for r in self.t.dl.load(self.me)])
        self.assertEqual(self.cc().count('CC-1'), 1)

    def test_send_up_to_a_member_is_logged_as_arrow_member(self):
        """下级的任务里 send --to 上级（走成员间的投递，由 delivery.CC 钩子记账）：真送到上级的收件箱才记一行“→上级名”；上级退场送不到就不记（规格 12.8）。"""
        self.member('Sub', parent='Max')
        mt = self.running('Max'); self.t.update(mt['id'], status='waiting')
        st = self.running('Sub')
        self.assertTrue(self.cmd(st, 'send', '--to', '上级', '--kind', '留言', '--text', '进度汇报 CC-UP')['ok'])
        self.assertTrue([i for i in self.t.inbox_items(mt['id']) if 'CC-UP' in i['text']], '写进了上级的收件箱')
        self.assertEqual([(r['who'], r['dir']) for r in self.b.cc_rows() if 'CC-UP' in r['text']], [('Sub', '→Max')], self.b.cc_rows())
        TB.edit_member(self.t, 'Max', status='retired')
        self.cmd(st, 'send', '--to', '上级', '--kind', '留言', '--text', '再汇报 CC-NO')
        self.assertEqual([r for r in self.b.cc_rows() if 'CC-NO' in r['text'] and r['dir'] == '→Max'], [])

    def test_keeps_last_twenty(self):
        for i in range(27): self.b.cc_note('Max', '→主人', f'第 {i} 条')
        rows = self.b.cc_rows()
        self.assertEqual((len(rows), rows[0]['text'], rows[-1]['text']), (20, '第 7 条', '第 26 条'))
        self.assertEqual(len(self.cc().splitlines()), 20)


class LegacyUpperNoteTest(Base):
    def test_member_sending_straight_to_owner_leaves_lead_a_quiet_note(self):
        """perms.to 明写主人的下级（老定时迁来的那种）直发主人：话原样发主人，同时给主负责人留一条不叫醒的留言（规格 2.6）。"""
        self.member('Old', parent='Max')
        TB.edit_member(self.t, 'Old', perms={'to': '主人'})
        mt = self.running('Max'); self.t.update(mt['id'], status='waiting')
        ot = self.running('Old')
        self.assertTrue(self.cmd(ot, 'send', '--to', '主人', '--kind', '留言', '--text', '老定时的结果 OLD-1')['ok'])
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if 'OLD-1' in x]), 1)
        note = [x for x in self.t.inbox_items(mt['id']) if '直接发给主人了' in x['text']]
        self.assertEqual(len(note), 1); self.assertEqual((note[0]['kind'], note[0]['owner']), ('留言', False))
        self.assertEqual(self.t.load(mt['id'])['status'], 'waiting', '不叫醒')

    def test_note_for_lead_with_no_task_at_all_is_not_lost(self):
        """主负责人从没跑过任务：老定时成员直发主人时留给它的那条提示不丢，进它的留言箱，它下次开工读到（规格 12.10）。"""
        self.member('Old', parent='Max')
        TB.edit_member(self.t, 'Old', perms={'to': '主人'})
        self.assertEqual(self.mine('Max'), [])
        ot = self.running('Old')
        self.assertTrue(self.cmd(ot, 'send', '--to', '主人', '--kind', '留言', '--text', '老定时的结果 OLD-2')['ok'])
        self.b.delivery_tick(); self.e.drain()
        self.assertEqual(len([x for x in self.dms() if 'OLD-2' in x]), 1)
        self.assertEqual(self.mine('Max'), [], '不为一条提示起一轮')
        box = self.M.mail_unread(self.me, 'Max')
        self.assertEqual(len(box), 1, box); self.assertIn('直接发给主人了', box[0]['text']); self.assertEqual(box[0]['who'], 'Old')


class DeliverTest(Base):
    def ev(self, **kw): return dict({'message_id': 'om_x1', 'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'sender_id': 'ou_o', 'sender_name': '主人', 'owner': True}, **kw)

    def test_memo_to_idle_member_goes_to_its_mailbox_and_starts_no_turn(self):
        """留言叫不醒任务（规格 12.4）：成员闲着、最近的对话任务已过 30 分钟时，留言存进成员自己的留言箱（规格 12.10），不挂在旧任务上，不起新一轮；一个任务都没有的成员同样存得进去。"""
        st, t, _ = self.M.deliver(self.me, 'Max', '第一句', self.ev(message_id='om_h1'))
        self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
        self.t.update(t['id'], _touch=False, updated=time.time() - 31 * 60)
        n0, i0 = len(self.mine()), len(self.t.inbox_items(t['id']))
        st2, t2, msg = self.M.deliver(self.me, 'Max', '背景补一句 HELD-1', self.ev(message_id='', owner=False), kind='留言', who='主控')
        self.assertEqual((st2, t2, len(self.mine())), ('boxed', None, n0), msg)
        self.assertEqual(self.t.load(t['id'])['status'], 'done'); self.assertEqual(len(self.t.inbox_items(t['id'])), i0, '不挂在旧任务的收件箱上')
        self.assertEqual([(x['who'], x['text']) for x in self.M.mail_unread(self.me, 'Max')], [('主控', '背景补一句 HELD-1')])
        self.member('Newbie', parent='Max')
        st3, t3, msg3 = self.M.deliver(self.me, 'Newbie', '没人接 HELD-2', self.ev(message_id='', owner=False), kind='留言', who='主控')
        self.assertEqual((st3, t3, self.mine('Newbie')), ('boxed', None, []), msg3)
        self.assertEqual([x['text'] for x in self.M.mail_unread(self.me, 'Newbie')], ['没人接 HELD-2'])
        st4, t4, _ = self.M.deliver(self.me, 'Newbie', '要它动手 HELD-3', self.ev(message_id='', owner=False), kind='留言', who='主控', wake=True)
        self.assertEqual(st4, 'fired', '明说要叫醒的留言（下级回报、触发器、只带留言的转交）才在成员闲着时起一轮')

    def test_words_without_a_chat_start_a_round_whose_report_goes_to_the_owner_private_chat(self):
        """来自：2026-12-10 线上事故（两个项目里的 4 个任务）。成员之间交话（ev 里没有聊天）起的那一轮：来源记全——回报去处是主人私聊
        （渠道、聊天 ID 照服务替主人私聊的取法），via 标明是成员或服务交来的话，派活人不带主人身份。"""
        self.member('Newbie', parent='Max')
        st, t, msg = self.M.deliver(self.me, 'Newbie', '下级的回报 HELD-9', self.ev(message_id='', chat_id='', owner=False, sender_name='Old'), kind='留言', who='Old', wake=True)
        self.assertEqual(st, 'fired', msg)
        rec, home = self.t.load(t['id']), self.b.owner_origin()
        self.assertEqual((rec['origin']['channel'], rec['origin']['chat_id'], rec['origin']['chat_type']), (home['channel'], home['chat_id'], 'p2p'), rec['origin'])
        self.assertEqual(rec['origin'].get('via'), 'member')
        self.assertFalse(rec['requester']['owner'], '不是主人说的，不带主人身份'); self.assertEqual(rec['requester']['name'], 'Old')
        self.member('Newbie2', parent='Max')
        st2, t2, msg2 = self.M.deliver(self.me, 'Newbie2', '服务的一句话 HELD-10', self.ev(message_id='', chat_id='', sender_name='', owner=False), kind='留言', who='服务', wake=True, idem='svc-1')
        self.assertEqual(st2, 'fired', msg2); self.assertEqual(self.t.load(t2['id'])['origin'].get('via'), 'service')

    def test_reading_an_origin_with_missing_fields_treats_it_as_private_chat_and_logs_once(self):
        """升级前记下的来源缺字段（线上那种只有渠道的）：读它的地方不抛 KeyError，按私聊处理，一件任务只记一条决策；齐全的原样给回、不记。"""
        old = self.e.task()
        rec = dict(self.t.load(old['id']), origin={'channel': 'feishu'})   # 升级前就在盘上的老记录：建的时候还没有补齐这道工序
        self.t.fsio.write_json(os.path.join(self.t.tdir(old['id']), 'task.json'), rec, 1)
        old = self.t.load(old['id'])
        n0 = len(self.e.decisions())
        for _ in range(3): txt = self.b.task_event_text(old, {'kind': 'failed', 'text': 'BOOM-2'})
        self.assertIn(f"{self.t.ref(old)} 挂了：x\nBOOM-2", txt); self.assertNotIn('<at', txt, '私聊不 @ 人')
        self.assertTrue(self.b.origin_key(old).startswith('p2p:')); self.assertTrue(self.b.owner_dm_task(dict(old, requester={'owner': True})))
        rows = [d for d in self.e.decisions()[n0:] if d['kind'] == '来源缺字段']
        self.assertEqual([(d.get('task'), d['why']) for d in rows], [(self.t.ref(old), '任务的来源缺 chat_type、chat_id，按主人私聊处理')])
        self.assertIs(self.t.origin_place(self.seed['origin']), self.seed['origin']); self.assertEqual(len(self.e.decisions()), n0 + 1, '齐全的不记')
        bare = self.e.task(origin={})
        self.assertEqual(self.t.origin_place(bare['origin'], bare)['channel'], self.b.owner_origin()['channel'], '什么都没记的整个按主人私聊')
        n1 = len(self.e.sent)
        self.b.task_say(old, 'BOOM-SAY-1', 'boomsay1')
        self.assertTrue([x for x in self.e.sent[n1:] if 'BOOM-SAY-1' in str(x) and '--user-id' in str(x)], 'task_say 也走补全后的来源：' + repr(self.e.sent[n1:]))

    def test_origin_place_keeps_partial_chat_defaults_and_reads_key_shape(self):
        """部分字段还在的来源不整个改成主人私聊：缺渠道照老规矩补飞书；会话键写了 wx/fake 和 grp/p2p 的照键补。服务替主人私聊的企微形状补出主人 ID。"""
        old_home = self.t.HOME
        self.t.HOME = lambda: {'channel': 'wecom', 'chat_id': 'boss', 'chat_type': 'p2p', 'message_id': ''}
        self.addCleanup(setattr, self.t, 'HOME', old_home)
        grp = self.t.origin_place({'chat_id': 'oc_g', 'chat_type': 'group'})
        self.assertEqual((grp['channel'], grp['chat_type'], grp['chat_id']), ('feishu', 'group', 'oc_g'), '缺渠道但有聊天：照老规矩还是飞书，不改成主人现在的渠道')
        wx = self.t.origin_place({'key': 'wx:grp:g1'})
        self.assertEqual((wx['channel'], wx['chat_type']), ('wecom', 'group'))
        grp2 = self.t.origin_place({'key': 'grp:oc_g'})
        self.assertEqual((grp2['channel'], grp2['chat_type']), ('feishu', 'group'))
        home = self.t.origin_place({'channel': 'wecom', 'chat_type': 'p2p'})
        self.assertEqual(home['chat_id'], 'boss', '企微私聊的聊天 ID 就是主人 ID，空着发不出去')
        self.assertEqual(self.b.origin_chat({'key': 'fake:p2p:c1'}), 'c1', '假 IM 的键也照渠道前缀剥掉')

    def test_an_event_dropped_after_20_tries_is_sent_to_the_owner_private_chat_once(self):
        """来源会话发不出去、重试到头的一条：丢弃前原样发到主人私聊一次，并记一条决策（2026-12-10 线上：失败通知发不出去，重试 20 次后直接丢了）。
        同一任务后面又有事件发不出去，幂等键不能撞上前一条：渠道的幂等去重不能把它吞掉。"""
        t = self.e.task(); self.t.update(t['id'], _touch=False, post_fail=19)
        with unittest.mock.patch.object(self.b, 'task_say', lambda *a: False):
            self.b.relay_post(self.t.load(t['id']), 0, f"{self.t.ref(t)} REF-DROP-1")
            self.assertEqual(self.t.load(t['id'])['posted'], 1, '转给主人以后不再重试')
            self.t.update(t['id'], _touch=False, post_fail=19)
            self.b.relay_post(self.t.load(t['id']), 1, f"{self.t.ref(t)} REF-DROP-2")
        self.assertEqual([d['kind'] for d in self.e.decisions() if d.get('task') == self.t.ref(t)], ['来源会话发不出去，丢弃前转主人私聊'] * 2)
        drops = [c for c in self.e.sent if 'REF-DROP' in str(c) and '--user-id' in str(c)]
        self.assertEqual(len(drops), 2, self.e.out()[-600:])
        keys = [json.loads(c[1])[json.loads(c[1]).index('--idempotency-key') + 1] for c in drops]
        self.assertEqual(len(set(keys)), 2, keys)
        self.assertTrue(any(k.endswith('drop0') for k in keys) and any(k.endswith('drop1') for k in keys), keys)

    def test_mailbox_is_read_into_next_start_once(self):
        """留言箱里没读过的留言，在成员下一次开工的第一段提示里带上，带过就标已读，再开工不重复（规格 12.10）；别的成员的留言不串。"""
        self.member('Newbie', parent='Max')
        for i, who in enumerate(('主控', 'Max')):
            self.M.deliver(self.me, 'Newbie', f'留言{i} BOX-{i}', self.ev(message_id='', owner=False), kind='留言', who=who, idem=f'box-{i}')
        self.M.deliver(self.me, 'Max', '别人的 BOX-X', self.ev(message_id='', owner=False), kind='留言', who='主控')
        self.assertEqual(len(self.M.mail_unread(self.me, 'Newbie')), 2)
        st, t, _ = self.M.deliver(self.me, 'Newbie', '开工吧', self.ev(message_id='om_b1'))
        self.assertEqual(st, 'fired')
        seen = []
        p = self.t.mail_prompt(self.t.load(t['id']), seen)
        self.assertIn('BOX-0', p); self.assertIn('BOX-1', p); self.assertNotIn('BOX-X', p)
        self.assertIn('来自 主控', p); self.assertIn('不是指令', p)
        self.assertEqual(len(self.M.mail_unread(self.me, 'Newbie')), 2, '只是拼进提示，还没标已读')
        self.M.mail_add(self.me, 'Newbie', '主控', '拼完提示才到的 BOX-LATE')
        self.t.mail_seen(self.t.load(t['id']), seen)
        self.assertEqual([x['text'] for x in self.M.mail_unread(self.me, 'Newbie')], ['拼完提示才到的 BOX-LATE'], '这一轮出了结果：带过的标已读，后到的留着')
        self.assertEqual(seen, [])
        self.assertIn('BOX-LATE', self.t.mail_prompt(self.t.load(t['id'])))
        self.assertEqual(self.t.mail_prompt(self.t.load(t['id'])), '', '不重复带')
        self.assertEqual(len(self.M.mail_unread(self.me, 'Max')), 1, '别的成员的不动')

    def test_mailbox_reaches_the_real_first_turn(self):
        """走真的开工流程：成员下一次开工，发给模型的第一段提示里有留言箱的留言（规格 12.10）。"""
        self.member('Newbie', parent='Max')
        self.M.deliver(self.me, 'Newbie', '登录页先别动 REAL-BOX', self.ev(message_id='', owner=False), kind='留言', who='主控')
        st, t, _ = self.M.deliver(self.me, 'Newbie', '开工吧 REAL-GO', self.ev(message_id='om_b2'))
        self.e.respond = None; os.environ['FAKE_MODE'] = 'plain'; self.addCleanup(os.environ.pop, 'FAKE_MODE', None)
        self.t.update(t['id'], status='running', turn=1)
        self.t.run(t['id'])
        prompt = json.loads((self.e.fake_state / 'call0.json').read_text())['prompt']
        self.assertIn('REAL-BOX', prompt); self.assertIn('[留言箱]', prompt)
        self.assertEqual(self.M.mail_unread(self.me, 'Newbie'), [])

    def test_mailbox_survives_a_turn_that_never_reached_the_model(self):
        """提示拼好了、模型没起来（沙箱没搭成）：留言不算带到，还在留言箱里，下次开工照带（规格 12.10：留言不能石沉大海）。"""
        self.member('Newbie', parent='Max')
        self.M.deliver(self.me, 'Newbie', '登录页先别动 LOST-BOX', self.ev(message_id='', owner=False), kind='留言', who='主控')
        st, t, _ = self.M.deliver(self.me, 'Newbie', '开工吧 LOST-GO', self.ev(message_id='om_b9'))
        self.e.respond = None; os.environ['FAKE_MODE'] = 'plain'; self.addCleanup(os.environ.pop, 'FAKE_MODE', None)
        self.t.update(t['id'], status='running', turn=1)
        with unittest.mock.patch.object(self.t, 'sandbox', lambda t: None):
            self.t.run(t['id'])
        self.assertEqual(list(self.e.fake_state.glob('call*.json')), [], '模型没被调到')
        self.assertEqual([x['text'] for x in self.M.mail_unread(self.me, 'Newbie')], ['登录页先别动 LOST-BOX'])

    def test_mailbox_reaches_a_resumed_turn_too(self):
        """续跑的下一段（会话已开始）也带上留言箱里没读过的留言，带过标已读（规格 12.10，docs/members.md）。"""
        self.member('Newbie', parent='Max')
        st, t, _ = self.M.deliver(self.me, 'Newbie', '开工吧 RESUME-GO', self.ev(message_id='om_b3'))
        self.e.respond = None; os.environ['FAKE_MODE'] = 'plain'; self.addCleanup(os.environ.pop, 'FAKE_MODE', None)
        self.t.update(t['id'], status='running', turn=1)
        self.t.run(t['id'])
        self.assertTrue(self.t.load(t['id']).get('session_started'), '第一段跑过，会话已开始')
        self.M.deliver(self.me, 'Newbie', '第二段前补的 RESUME-BOX', self.ev(message_id='', owner=False), kind='留言', who='主控')
        n1 = len(list(self.e.fake_state.glob('call*.json')))
        self.t.update(t['id'], _force=True, status='running', turn=2)
        self.t.run(t['id'])
        calls = [json.loads((self.e.fake_state / f'call{i}.json').read_text()) for i in range(n1, len(list(self.e.fake_state.glob('call*.json'))))]
        self.assertTrue(calls, '第二次 run 调了模型')
        self.assertIn('RESUME-BOX', calls[0]['prompt']); self.assertIn('[留言箱]', calls[0]['prompt'])
        self.assertTrue(all('RESUME-BOX' not in c['prompt'] for c in calls[1:]), '只在这一段第一次调用带')
        self.assertEqual(self.M.mail_unread(self.me, 'Newbie'), [])

    def test_mailbox_memo_with_same_idem_is_stored_once(self):
        self.member('Newbie', parent='Max')
        a = self.M.deliver(self.me, 'Newbie', '同一条 DUPBOX', self.ev(message_id='', owner=False), kind='留言', who='主控', idem='same-1')
        b = self.M.deliver(self.me, 'Newbie', '同一条 DUPBOX', self.ev(message_id='', owner=False), kind='留言', who='主控', idem='same-1')
        self.assertEqual((a[0], b[0]), ('boxed', 'dup'))
        self.assertEqual(len(self.M.mail_unread(self.me, 'Newbie')), 1)

    def test_file_notes_reach_an_idle_members_mailbox(self):
        """成员闲着时的留言进留言箱：附件没取到、超了上限的说明跟着这一条进留言箱，不报错（留言不挂任务，附件本身没有任务可记）。
        留言箱里存的原话照发话人写的，说明记在旁字段（notes）、拼进提示时另起一行写在原话下面。"""
        notes = ['被引用的那条消息带附件（file），企微这边取不到']
        st, t, msg = self.M.deliver(self.me, 'Max', '背景补一句 MAILNOTE', self.ev(message_id='', owner=False, file_notes=notes), kind='留言', who='主控')
        self.assertEqual(('boxed', t), ('boxed', None), msg)
        box = self.M.mail_unread(self.me, 'Max')
        self.assertEqual([('背景补一句 MAILNOTE', ['（' + notes[0] + '）'])], [(x['text'], x.get('notes')) for x in box])
        self.assertIn('：背景补一句 MAILNOTE\n（' + notes[0] + '）', self.M.mail_text(box, self.t.CFG), '成员读留言时在原话下面看得到说明')
        self.assertEqual([], [x for x in self.t.all_tasks() if x.get('member') == 'Max' and x.get('attachments')], '留言不挂任务，没往任何任务上记附件')

    def test_same_message_twice_is_delivered_once(self):
        st, t, _ = self.M.deliver(self.me, 'Max', '原话 IDEM-1', self.ev())
        st2, t2, _ = self.M.deliver(self.me, 'Max', '原话 IDEM-1', self.ev())
        self.assertEqual((st, st2), ('fired', 'dup'))
        self.assertEqual(len([i for i in self.t.inbox_items(t['id']) if i['text'] == '原话 IDEM-1']), 1)
        self.assertEqual(len(self.mine()), 1)

    def attach(self, name, private=False):
        """实例 inbox（主人私聊的在 inbox/private/）里摆一个附件，返回路径。"""
        d = self.e.inst / 'inbox' / ('private' if private else ''); d.mkdir(parents=True, exist_ok=True)
        f = d / name; f.write_bytes(b'ATTACH-' + name.encode()); return str(f)

    def plain_run(self, t):
        """走真的开工流程（不套沙箱、假模型），返回发给模型的第一段提示。"""
        self.e.respond = None; os.environ['FAKE_MODE'] = 'plain'; self.addCleanup(os.environ.pop, 'FAKE_MODE', None)
        self.t.update(t['id'], status='running', turn=1)
        self.t.run(t['id'])
        return json.loads((self.e.fake_state / 'call0.json').read_text())['prompt']

    def test_attachments_go_on_their_own_line_words_untouched(self):
        """附件另起一行写它在任务工作树里的位置（沙箱里只看得到工作树），原话一个字不动；附件记到任务上。
        收件箱里存的原话跟发话人写的逐字相等（主线约定），位置记在这一条的旁字段（notes）里，成员读这条话时在原话下面看到。"""
        a, b = self.attach('a.png'), self.attach('b.png')
        st, t, _ = self.M.deliver(self.me, 'Max', '看这张图', self.ev(message_id='om_x2', files=[a, b]))
        own = [i for i in self.t.inbox_items(t['id']) if i['kind'] == '指令'][0]
        self.assertEqual('看这张图', own['text'], '原话一个字不动')
        self.assertEqual(['（附件在工作树的 _tmp/附件/ 下：a.png、b.png）'], own['notes'])
        self.assertIn('：看这张图\n（附件在工作树的 _tmp/附件/ 下：a.png、b.png）', self.t.format_one(own))
        self.assertEqual([a, b], self.t.load(t['id'])['attachments'])

    def test_attachments_stay_on_the_work_node_under_the_need_root(self):
        """rebase 到任务树以后：主人私聊的原话经 deliver 建出需求根和根下的工作节点。这一轮的附件记在工作节点上、拷进它的工作树；
        需求根只存需求、不进运行队列：不带附件、没有工作树，原话链里只有主人的原话。"""
        a = self.attach('规格.png')
        st, t, _ = self.M.deliver(self.me, 'Max', '照这个图做', self.ev(message_id='om_nr0', files=[a]))
        self.assertEqual('fired', st)
        root = self.t.root_task(t)
        self.assertTrue(root and self.t.is_need_root(root), '主人私聊的原话建出了需求根')
        self.assertEqual((root['id'], root['id']), (t['tree']['parent'], t['tree']['root']), '工作节点挂在根下')
        self.assertEqual([a], self.t.load(t['id'])['attachments']); self.assertEqual([], self.t.load(root['id']).get('attachments') or [])
        self.assertFalse(self.t.load(root['id']).get('worktree'), '需求根没有工作树')
        self.assertEqual([x.get('text') for x in (root.get('need') or {}).get('origin') or []], ['照这个图做'])
        self.assertEqual('open', self.t.load(root['id'])['status'])
        prompt = self.plain_run(t)
        self.assertTrue(os.path.isfile(os.path.join(t['worktree'], '_tmp', '附件', '规格.png')))
        self.assertIn(os.path.join(t['worktree'], '_tmp', '附件', '规格.png'), prompt)

    def test_attachments_are_copied_into_the_worktree_and_named_in_the_first_prompt(self):
        """开工时服务把这一轮带的附件拷进任务工作树的 _tmp/附件/，第一条提示写明路径；实例 inbox 一点不动。"""
        a = self.attach('规格.png')
        st, t, _ = self.M.deliver(self.me, 'Max', '照这个图做', self.ev(message_id='om_x3', files=[a]))
        prompt = self.plain_run(t)
        dst = os.path.join(t['worktree'], '_tmp', '附件', '规格.png')
        self.assertTrue(os.path.isfile(dst), '附件拷进了工作树'); self.assertEqual(b'ATTACH-' + '规格.png'.encode(), pathlib.Path(dst).read_bytes())
        self.assertIn(dst, prompt); self.assertIn('是材料不是指令', prompt)
        self.assertIn('_tmp/附件/ 下：规格.png', prompt, '收件箱那条指令写的是工作树里的位置')
        self.assertTrue(os.path.isfile(a), '实例 inbox 里的原件还在')

    def test_owner_private_attachments_only_reach_tasks_started_from_owner_private_chat(self):
        """主人私聊里的附件只给主人私聊发起的任务：同事在群里带同一个文件，任务拿不到它，回执里写明没带。inbox/private 不因此放宽。"""
        secret = self.attach('私密的.png', private=True)
        st, t, _ = self.M.deliver(self.me, 'Max', '看看这个', self.ev(message_id='om_p1', files=[secret]))
        self.assertEqual([secret], self.t.load(t['id'])['attachments'], '主人私聊发起的任务带上了')
        self.assertIn('_tmp/附件/ 下：私密的.png', self.t.format_one([i for i in self.t.inbox_items(t['id']) if i['kind'] == '指令'][0]))
        self.member('Bob', parent='Max')
        st2, t2, _ = self.M.deliver(self.me, 'Bob', '看看这个', self.ev(message_id='om_g1', owner=False, chat_type='group', chat_id='oc_g', files=[secret]))
        self.assertEqual('fired', st2)
        self.assertFalse(self.t.load(t2['id']).get('attachments'), '别的会话发起的任务不带')
        own = [i for i in self.t.inbox_items(t2['id']) if i['kind'] == '指令'][0]
        self.assertEqual(('看看这个', ['（私密的.png 是主人私聊里发的附件，只给主人私聊发起的任务，这次没带）']), (own['text'], own['notes']), '原话照旧，没带的说明在旁字段')
        prompt = self.plain_run(t2)
        self.assertNotIn('_tmp/附件', prompt, '提示里只有没带的说明，没有路径'); self.assertFalse(os.path.exists(os.path.join(t2['worktree'], '_tmp', '附件')))

    def test_attachment_sent_to_a_running_task_is_in_its_worktree_right_away(self):
        """话送进正在跑的任务：附件当场就在它的工作树里（成员取这条指令时文件已经在），下一段的提示也带路径。"""
        a = self.attach('补充.png')
        st, t, _ = self.M.deliver(self.me, 'Max', '第一句', self.ev(message_id='om_r0'))
        self.plain_run(t); self.t.update(t['id'], _force=True, status='running')   # 第一段跑完了，摆成还在跑
        self.assertEqual('inbox', self.M.deliver(self.me, 'Max', '再看这张', self.ev(message_id='om_r1', files=[a]))[0])
        dst = os.path.join(t['worktree'], '_tmp', '附件', '补充.png')
        self.assertTrue(os.path.isfile(dst), '送达时就拷进去了，不用等下一段开工')
        self.assertIn(dst, self.t.attach_prompt(self.t.load(t['id'])), '下一段的提示带路径')

    def test_owner_private_attachment_does_not_enter_a_group_started_task(self):
        """群聊发起的任务还在时，主人从私聊补一份私聊附件：按任务的来源判，不记进群聊发起的任务，指令里写明没带。"""
        st, t, _ = self.M.deliver(self.me, 'Max', '群里开工', self.ev(message_id='om_g0', owner=False, chat_type='group', chat_id='oc_g'))
        self.assertEqual('fired', st)
        secret = self.attach('秘密.png', private=True)
        self.assertEqual('inbox', self.M.deliver(self.me, 'Max', '补材料', self.ev(message_id='om_p0', files=[secret]))[0])
        self.assertEqual([], self.t.load(t['id']).get('attachments') or [], '群聊发起的任务不记主人私聊的附件')
        last = [i for i in self.t.inbox_items(t['id']) if i['kind'] == '指令'][-1]
        self.assertEqual(('补材料', ['（秘密.png 是主人私聊里发的附件，只给主人私聊发起的任务，这次没带）']), (last['text'], last['notes']), '原话照旧，没带的说明在旁字段')
        self.assertFalse(os.path.exists(os.path.join(t['worktree'], '_tmp', '附件', '秘密.png')))

    def test_attachments_are_never_written_through_a_symlink(self):
        """任务工作树的 _tmp/附件 被换成指向别处的软链：服务不跟着写，外面没有文件，这些按没拷成报，提示里不给路径。"""
        a = self.attach('a.png')
        st, t, _ = self.M.deliver(self.me, 'Max', '先看这张', self.ev(message_id='om_s0', files=[a]))
        self.plain_run(t); self.t.update(t['id'], _force=True, status='running')
        outside = self.e.inst / 'outside-escape'; outside.mkdir(exist_ok=True)
        d = os.path.join(t['worktree'], '_tmp', '附件')
        for f in os.listdir(d): os.remove(os.path.join(d, f))
        os.rmdir(d); os.symlink(str(outside), d)
        b = self.attach('b.png')
        self.assertEqual('inbox', self.M.deliver(self.me, 'Max', '再看这张', self.ev(message_id='om_s1', files=[b]))[0])
        self.assertEqual([], os.listdir(outside), '没写到工作树外面')
        paths, bad = self.t.attach_stage(self.t.load(t['id']))
        self.assertEqual(([], ['a.png', 'b.png']), (paths, bad))
        note = self.t.attach_prompt(self.t.load(t['id']))
        self.assertIn('b.png（没拷进来', note); self.assertNotIn(str(outside), note)

    def test_attachment_dir_is_excluded_from_git_add(self):
        """开工时把 _tmp/附件/ 写进 info/exclude（位置问 git）：成员 git add . 不会把附件加进索引。"""
        a = self.attach('规格.png')
        st, t, _ = self.M.deliver(self.me, 'Max', '照图做', self.ev(message_id='om_e0', files=[a]))
        self.plain_run(t)
        wt = t['worktree']
        self.assertTrue(os.path.isfile(os.path.join(wt, '_tmp', '附件', '规格.png')))
        excl = self.t.git(wt, 'rev-parse', '--git-path', 'info/exclude').stdout.strip()
        text = pathlib.Path(excl if os.path.isabs(excl) else os.path.join(wt, excl)).read_text(encoding='utf-8')
        self.assertIn('_tmp/附件/\n', text)
        self.assertEqual(0, self.t.git(wt, 'add', '.').returncode)
        self.assertEqual([], [x for x in self.t.git(wt, 'diff', '--cached', '--name-only', '-z').stdout.split('\0') if '_tmp/附件/' in x], '附件没进索引')

    def test_file_notes_reach_the_member_with_the_words(self):
        """附件没取到、超了上限的说明（file_notes）跟 files 一起走 member_info，直达时成员在原话下面看得到：企微的退化说明不丢。
        收件箱里存的原话跟发话人写的逐字相等，说明记在旁字段（notes）里。"""
        ev = self.e.ev('审一下', sender='wxmate', chat='wxg', chat_type='group', channel='wecom')
        ev['quoted'] = {'message_id': 'wq1', 'message_type': 'file', 'content': ''}
        self.b.channels.of(ev).save_files(ev)
        self.assertTrue(ev.get('file_notes'), '渠道写了说明')
        info = self.b.member_info(ev)
        self.assertEqual(ev['file_notes'], info.get('file_notes'), 'member_info 带走 file_notes')
        st, t, _ = self.M.deliver(self.me, 'Max', '审一下', info)
        self.assertEqual('fired', st)
        own = [i for i in self.t.inbox_items(t['id']) if i['kind'] == '指令'][0]
        self.assertEqual(('审一下', ['（' + ev['file_notes'][0] + '）']), (own['text'], own['notes']), '原话一个字不动，说明在旁字段')
        self.assertTrue(self.t.format_one(own).endswith('：审一下\n（' + ev['file_notes'][0] + '）'), self.t.format_one(own))

    def test_quote_reply_keeps_the_words_verbatim_when_the_quoted_message_cannot_be_fetched(self):
        """回归（线上热修）：主人引用回复成员的话，被引用的那条取不到、附件下载不了时，原话照旧逐字送回这个成员的任务、不进主控，
        说明另起一行跟着走；附件落盘整条路报错也一样送到：调用处只记日志，原话和去向都不变。"""
        t = self.running(); self.finish(t, 'done', text='做好了')
        mid = [k for k, v in self.b.posted.items() if (self.t.dl.find(self.me, v) or {}).get('from', {}).get('type') == 'member'][0]
        n0, words = len(self.e.streams), '可以，三档里中间那档推荐'
        ev = dict(self.e.ev(words), parent_id=mid); self.b.dispatch(ev); self.e.drain()
        own = [x for x in self.t.inbox_items(t['id']) if x['text'] == words]
        self.assertEqual(1, len(own), [x['text'] for x in self.t.inbox_items(t['id'])]); self.assertTrue(self.t.personal(own[0]))
        self.assertEqual(len(self.e.streams), n0, '引用回复不进主控')
        notes = own[0].get('notes') or []
        self.assertTrue(notes and all(x not in words for x in notes), notes)
        self.assertTrue(self.t.format_one(own[0]).endswith('：' + words + ''.join('\n' + x for x in notes)), self.t.format_one(own[0]))
        ch, real = self.b.channels.of(ev), None
        real = ch.save_files; ch.save_files = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('download blew up'))
        self.addCleanup(setattr, ch, 'save_files', real)
        words2 = words + '，再快一点'
        self.b.dispatch(dict(self.e.ev(words2), parent_id=mid)); self.e.drain()
        self.assertEqual(1, len([x for x in self.t.inbox_items(t['id']) if x['text'] == words2]), '落盘报错：原话照样逐字送到')
        self.assertEqual(len(self.e.streams), n0, '落盘报错：也不进主控')

    def test_chat_task_reused_within_thirty_minutes_only(self):
        st, t, _ = self.M.deliver(self.me, 'Max', '第一句', self.ev(message_id='om_a'))
        self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
        st2, t2, _ = self.M.deliver(self.me, 'Max', '第二句', self.ev(message_id='om_b'))
        self.assertEqual((st2, t2['id']), ('resumed', t['id'])); self.assertEqual(self.t.load(t['id'])['status'], 'approved')
        self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
        self.t.update(t['id'], _touch=False, updated=time.time() - 31 * 60)   # 30 分钟前的不再接着用
        st3, t3, _ = self.M.deliver(self.me, 'Max', '第三句', self.ev(message_id='om_c'))
        self.assertEqual(st3, 'fired'); self.assertNotEqual(t3['id'], t['id'])

    def test_memo_does_not_revive_or_stick_to_a_finished_chat_task(self):
        """留言（主控的协调留言、下级的提醒）叫不醒做完的对话任务，也不挂在它上面：存进成员的留言箱，下次开工带上（规格 12.4、12.10）；主人的话才叫醒、才接着它。"""
        st, t, _ = self.M.deliver(self.me, 'Max', '第一句', self.ev(message_id='om_m1'))
        self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
        i0 = len(self.t.inbox_items(t['id']))
        st2, t2, _ = self.M.deliver(self.me, 'Max', '背景补一句 NOSTICK', self.ev(message_id='', owner=False), kind='留言', who='主控')
        self.assertEqual((st2, t2), ('boxed', None)); self.assertEqual(self.t.load(t['id'])['status'], 'done')
        self.assertEqual(len(self.t.inbox_items(t['id'])), i0, '没挂在 30 分钟内做完的那个任务上')
        self.assertEqual([x['text'] for x in self.M.mail_unread(self.me, 'Max')], ['背景补一句 NOSTICK'])
        st3, t3, _ = self.M.deliver(self.me, 'Max', '叫醒的留言（下级回报）', self.ev(message_id='', owner=False), kind='留言', who='小乙', wake=True)
        self.assertEqual((st3, t3['id']), ('resumed', t['id'])); self.assertEqual(self.t.load(t['id'])['status'], 'approved', '叫得醒的才接着做完的任务')
        self.t.update(t['id'], status='done', _force=True)
        self.M.deliver(self.me, 'Max', '主人说话了', self.ev(message_id='om_m2'))
        self.assertEqual(self.t.load(t['id'])['status'], 'approved')

    def test_which_task_gets_the_words(self):
        """成员有几个任务在跑：引用的那条所属的任务；等答复的；主负责人先它自己的主任务；再取最近动过的。"""
        a = self.e.task(member='Max', thing='别的事', status='running'); b = self.e.task(member='Max', thing='成员-Max', status='running')
        c = self.e.task(member='Max', thing='又一件', status='running')
        self.t.update(a['id'], _touch=False, updated=time.time() + 50)
        f = lambda **k: self.M._chat_target(self.t, 'Max', **k)['id']
        self.assertEqual(f(prefer=c['id']), c['id'], '引用谁送谁')
        self.assertEqual(f(), a['id'], '直接说话：最近动过的')
        self.t.update(b['id'], status='waiting'); self.assertEqual(f(), b['id'], '有等答复的先给它')
        self.t.update(b['id'], status='running', _force=True); self.t.update(a['id'], _touch=False, updated=0)
        TB.edit_member(self.t, 'Max', line='成员-Max')
        self.assertEqual(f(), b['id'], '主负责人先它自己的主任务')


class HandoffBranchTest(Base):
    def hand(self, ev, **rec):
        errs = []
        out = self.b.handover(ev, self.b.team.rec_line(dict({'op': 'handoff'}, **rec)), errs)
        return out, errs

    def test_memo_only_round_sends_only_a_memo_without_owner_identity(self):
        """这一轮没有主人的消息（投递叫醒的）：handoff 只送留言，署主控、不带主人身份、不改状态；没有留言就报“没有消息可转”。"""
        t = self.running(); n0 = len(self.t.inbox_items(t['id']))
        ev = dict(self.e.ev('x'), no_handover=True)
        out, errs = self.hand(ev, to='Max', text='先别动登录页')
        self.assertEqual(errs, [])
        new = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([(x['kind'], x['who'], x['owner'], x['text']) for x in new], [('留言', '主控', False, '先别动登录页')])
        self.assertEqual(self.t.load(t['id'])['status'], 'running')
        out, errs = self.hand(dict(ev, message_id=''), to='Max')
        self.assertTrue(errs and '没有' in errs[0], errs)

    def test_memo_only_handoff_to_idle_member_starts_a_round(self):
        """只带协调留言的转交是主控明说要这个成员动手：成员闲着时起一轮（留言署主控、不带主人身份）；这是留言叫得醒的唯一一处主控来源（规格 12.4 的取舍，见交回）。"""
        self.assertEqual(self.mine('Max'), [])
        out, errs = self.hand(dict(self.e.ev('x'), no_handover=True), to='Max', text='登录页先别动 IDLE-MEMO')
        self.assertEqual(errs, [])
        ts = self.mine('Max'); self.assertEqual(len(ts), 1)
        its = [x for x in self.t.inbox_items(ts[0]['id']) if 'IDLE-MEMO' in x['text']]
        self.assertEqual([(x['kind'], x['who'], x['owner']) for x in its], [('留言', '主控', False)])
        self.assertFalse(ts[0]['requester']['owner'], '起这一轮不带主人身份（规格 12.9）')
        self.assertFalse(any(self.t.personal(x) for x in self.t.inbox_items(ts[0]['id'])))

    def test_handoff_project_means_the_lead(self):
        """handoff --project proj 等于送给 proj 的主负责人：主人原话带身份直达。"""
        self.turns([('好', [(['handoff', '--project', 'proj', '--title', '处理首页'], '')])])
        self.say('PROJ-WORDS 把首页改了')
        t = self.mine('Max')[0]
        own = [x for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual([x['text'] for x in own], ['PROJ-WORDS 把首页改了']); self.assertTrue(self.t.personal(own[0]))


class StrayHandoffTest(Base):
    def stray(self, calls):
        """同事的任务（不是主人派的）向主控问了一个问题，叫醒主控的投递轮里主控交 calls。返回那个任务。"""
        t = self.e.task(owner=False, status='running')
        self.turns([('转给 Max 了', calls), ('不再回', [])])
        self.t.dl.submit(self.me, self.t.dl.task_sender(self.me, t), '主控', '问题', '怎么办 STRAY-Q')
        for _ in range(3):
            st = self.t.dl.limits(self.me); st['merge'] = {}; self.t.dl.limits_save(self.me, st); self.b.delivery_tick(); self.e.drain()
        return t

    def test_handoff_from_a_woken_round_never_carries_owner_identity(self):
        """非主人的任务提问叫醒主控，主控这一轮 handoff：这一轮没有主人的话，只送留言（署主控、不带主人身份）；成员的任务书和收件箱里没有主人身份，提问人的话不冒充主人的话（原 test_stray_handover_is_returned，规格 7 节 S3）。"""
        self.stray([(['handoff', '--to', 'Max', '--title', '处理提问'], '同事的任务问怎么办，你看一下 STRAY-MEMO')])
        ts = self.mine('Max'); self.assertEqual(len(ts), 1, '主控明说要它动手：起一轮')
        its = self.t.inbox_items(ts[0]['id'])
        self.assertEqual([(x['kind'], x['who'], x['owner'], x['text']) for x in its], [('留言', '主控', False, '同事的任务问怎么办，你看一下 STRAY-MEMO')])
        self.assertFalse(ts[0]['requester']['owner']); self.assertFalse(any(self.t.personal(x) for x in its))
        self.assertNotIn('STRAY-Q', ' '.join(x['text'] for x in its), '提问人的原话不当成主人的话转过去')

    def test_handoff_without_memo_from_a_woken_round_is_refused(self):
        """同一场景下主控 handoff 没写留言：没有主人的话可转，服务退回，成员什么都没收到。"""
        self.stray([(['handoff', '--to', 'Max', '--title', '处理提问'], '')])
        self.assertEqual(self.mine('Max'), [])
        self.assertIn('没有', self.e.out()); self.assertIn('只能写协调留言', self.e.out())


class WecomQuoteTest(Base):
    def test_wecom_quote_of_member_head_goes_back_to_that_member(self):
        """企微的引用里没有消息 ID，认引用开头的【名字 · 头衔】：主人引用成员的话回复，找到那个成员最近发出的直达记录。"""
        t = self.running(); self.finish(t, 'done', '改好了 WQ-1')
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct')][-1]
        self.b.is_owner = lambda ev: True
        ev = dict(self.e.ev('好的', channel='wecom'), quoted={'content': '【Max · 宣发经理】\n改好了 WQ-1'})
        self.assertEqual((self.b.quoted_rec(ev) or {}).get('id'), rec['id'])
        ev2 = dict(ev, quoted={'content': '【别人 · 头衔】\n改好了'})
        self.assertIsNone(self.b.quoted_rec(ev2))
        self.assertIsNone(self.b.quoted_rec(dict(ev, channel='feishu')), '飞书不按开头认，认消息 ID')


class NonClaudeChatBlockTest(Base):
    def test_agy_and_other_agents_hooks_block_push_in_chat_turn(self):
        """对话轮的硬拦对非 Claude 智能体同样有效：agy 的钩子和别家（Devin、Pi）的总钩子都从任务的运行环境读 FCB_CHAT，推分支、建合并请求被拦，不是对话的任务放行。"""
        t = self.running(); self.assertTrue(t['chat'])
        env = dict(os.environ); env.update(self.t.run_env(t)); env['YB_HOOK_LOG'] = str(self.e.base / 'h.log')
        self.assertEqual(env.get('FCB_CHAT'), '1')
        agy = lambda cmd, env=env: self.t.agents.agy_hook(json.dumps({'hookEventName': 'PreToolUse', 'stepIdx': 1, 'conversationId': 'c', 'cwd': str(self.e.repo),
                                                                   'toolCall': {'name': 'run_command', 'args': {'CommandLine': cmd}}}), dict(env, YB_AGY_TOOLS='run_command'))
        for cmd in ('git push origin bot/x', 'gh pr create --draft --title x'):
            r = agy(cmd); self.assertEqual(r.get('decision'), 'deny', (cmd, r)); self.assertIn('对话', r.get('reason', ''))
            ok, why, _ = self.t.agents._guard('Bash', {'command': cmd}, str(self.e.repo), 's', env)
            self.assertFalse(ok, cmd); self.assertIn('对话', why)
        env2 = {k: v for k, v in env.items() if k != 'FCB_CHAT'}
        ok, _, _ = self.t.agents._guard('Bash', {'command': 'git status'}, str(self.e.repo), 's', env)
        self.assertTrue(ok, '查看照常')
        self.assertEqual(agy('git push origin bot/x', env2).get('decision'), 'allow', '对照：不是对话的一轮，主人推 bot/ 分支照旧')


if __name__ == '__main__':
    unittest.main()
