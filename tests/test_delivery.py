"""投递：会话那一轮处理完才算已送、失败退回重送、限频和合并、跳数上限、投递轮的身份。

Input:  test_accept_flow.Inst 生成的临时实例
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#87）
"""
import contextlib
import io
import json
import socket
import subprocess
import sys
import os
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
from bases import V2Base  # noqa: E402
from test_accept_flow import Inst  # noqa: E402


class DeliveryPersistTest(unittest.TestCase):
    """第 9 项：发给主控的投递，会话那一轮处理完才标“已送”；交给会话后服务重启，下一拍重新送。"""

    def test_restart_before_turn_redelivers(self):
        e = Inst(self); t = e.task()
        r = e.cli('send', '--to', '主控', '--kind', '留言', '--text', 'PERSIST-重启前的投递', FCB_TASK_ID=t['id'], FCB_OWNER=1)
        self.assertEqual(r.returncode, 0, r.stderr)
        tk, dl = e.t._me(), e.t.dl
        e.b.enqueue = lambda key, ev: None   # 交给会话的内存队列后进程就没了
        e.b.delivery_tick()
        rec = [x for x in dl.load(tk) if 'PERSIST' in x['text']][0]
        self.assertEqual(rec['status'], 'handing', '没处理完不能标已送')
        e.start()   # 服务重启：内存里的队列和在途记录都没了
        st = dl.limits(tk); st['merge'] = {}; dl.limits_save(tk, st)   # 去掉合并等待，直接看下一拍
        e.b.delivery_tick(); e.drain()
        self.assertTrue([k for k, ev in e.enq if 'PERSIST' in ev], '重启后重新交给会话')
        self.assertEqual(dl.find(tk, rec['id'])['status'], 'sent')


class DeliveryRetryTest(unittest.TestCase):
    """第 7、8 项：Claude 那一轮失败（没结果、is_error 带报错文字）时投递退回重送，最多 3 次；重送不重复派活。"""

    def setUp(self):
        self.e = Inst(self); self.tk, self.dl = self.e.t._me(), self.e.t.dl

    def send(self, tag, kind='留言'):
        t = self.e.task()
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主控', kind, tag)
        return [x for x in self.dl.load(self.tk) if x['text'] == tag][0], t

    def tickd(self):
        st = self.dl.limits(self.tk); st['merge'] = {}; self.dl.limits_save(self.tk, st)
        self.e.b.delivery_tick(); self.e.drain()

    def test_failed_turn_goes_back_to_new(self):
        for shape in ('none', '529'):
            def stream(cmd, prompt, env, on_extra=None, shape=shape):
                if shape == 'none': return None, '', 1, 'boom'
                return {'is_error': True, 'result': 'API Error: 529 Overloaded', 'session_id': 's', 'usage': {}}, 'API Error: 529', 0, ''
            self.e.b.stream_claude = stream
            rec, _ = self.send(f'FAIL-{shape}')
            self.tickd()
            r = self.dl.find(self.tk, rec['id'])
            self.assertEqual((r['status'], r.get('retried')), ('new', 1), shape)
            self.assertFalse([x for x in self.e.sent if '529' in x[2]], '报错文字不能当回复发出去')
            for _ in range(3): self.tickd()
            r = self.dl.find(self.tk, rec['id'])
            self.assertEqual((r['status'], r.get('retried')), ('dropped', 4), shape)

    def test_redelivery_does_not_hand_over_twice(self):
        """5.0：投递轮里主控只能 handoff（这一轮没有主人的消息，只送留言）：派活之后、标已送之前出错，重送的那一轮不再给负责人留一次言。"""
        e = self.e
        def respond(prompt, env, cmd):
            tok = env.get("FCB_BOX")
            e.b.grant(os.getpid(), {"key": env.get("FCB_SESSION_KEY", ""), "box": tok})
            e.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
                "command": "python3 tasks.py reply"}}]}})
            ok, msg = e.b.box_reply(os.getpid(), "已经转给负责人了。")
            self.assertTrue(ok, msg)
            e.b.ungrant(os.getpid())
            return "转给负责人。\n[转交] proj\nIDEM-这个问题交给你看"
        e.respond = respond
        self.send('IDEM-问题', kind='问题')
        lead = e.t.members.lead_of(e.t._me(), 'proj')['name']
        notes = lambda: [i['text'] for x in e.t.all_tasks() if x.get('member') == lead for i in e.t.inbox_items(x['id']) if i['kind'] == '留言' and i['who'] == '主控']
        orig = e.b.task_say
        def crash(*a, **k): raise RuntimeError('转交之后、标已送之前出错')
        e.b.task_say = crash
        self.tickd()
        self.assertEqual(notes(), ['IDEM-这个问题交给你看'])
        e.b.task_say = orig
        self.tickd()
        self.assertEqual(notes(), ['IDEM-这个问题交给你看'], '重送的那一轮不再留一次言')
        self.assertFalse([i for x in e.t.all_tasks() if x.get('member') == lead for i in e.t.inbox_items(x['id']) if i['kind'] == '指令' and i['owner']], '留言不带主人身份')


# ================= 2. 防刷屏真的生效（方案 7.5）=================
class RateLimitTest(V2Base):
    def send(self, t, to, kind, text):
        r = self.e.cli('send', '--to', to, '--kind', kind, '--text', text, FCB_TASK_ID=t['id'])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def posts(self, marker):
        return [c for a, b, c in self.e.sent if marker in c]

    def test_progress_gap_holds_latest_and_caps(self):
        """进展两条之间至少 10 分钟：没到时间的留最新一条到点再发、旧的只进记录；一个任务最多 5 条。"""
        t = self.task(chat='oc_g', chat_type='group')
        for x in ('PG-1', 'PG-2', 'PG-3'): self.e.t.event(t['id'], 'progress', x)
        self.e.tick()
        self.assertEqual(len(self.posts('PG-1')), 1)
        self.assertFalse(self.posts('PG-2')); self.assertFalse(self.posts('PG-3'))
        st = self.e.t.dl.limits(self.tk)
        st['progress'][f"task:{t['id']}"]['last'] -= 700
        self.e.t.dl.limits_save(self.tk, st)
        self.e.tick()
        self.assertEqual(len(self.posts('PG-3')), 1); self.assertFalse(self.posts('PG-2'))
        self.assertIn('进展合并', self.kinds())
        st = self.e.t.dl.limits(self.tk)
        st['progress'][f"task:{t['id']}"].update(n=5, last=0)
        self.e.t.dl.limits_save(self.tk, st)
        self.e.t.event(t['id'], 'progress', 'PG-6')
        self.e.tick()
        self.assertFalse(self.posts('PG-6'))
        self.assertTrue([d for d in self.e.decisions() if d['kind'] == '进展限频' and '5 条' in d.get('why', '')])

    def test_owner_dm_cap_digest_and_queue(self):
        """落到主人私聊的每 10 分钟最多 4 条：超出的不用回复的进摘要、过了时间合成一条发；要回复的接着排队。"""
        ts = [self.task(title=f't{i}') for i in range(6)]
        for i, t in enumerate(ts[:5]): self.send(t, '派活人', '节点', f'NODE-{i}')
        self.e.tick()
        self.assertEqual(sum(len(self.posts(f'NODE-{i}')) for i in range(5)), 4)
        self.assertEqual([r['status'] for r in self.recs()].count('digest'), 1)
        self.send(ts[5], '主人', '授权', 'AUTH-排着')
        self.e.tick()
        self.assertFalse(self.posts('AUTH-排着'))
        self.assertIn('限额排队', self.kinds())
        self.limits(owner=[time.time() - 700] * 4)
        self.e.tick()
        dig = [c for a, b, c in self.e.sent if a == 'lark' and '攒了 1 条' in c]
        self.assertEqual(len(dig), 1)
        self.assertEqual(len(self.posts('AUTH-排着')), 1)

    def test_same_sender_same_target_merged_into_one_turn(self):
        """同一发送方发给同一目标的，离上次送不到 2 分钟就等着，到点合成一轮处理。"""
        t = self.task()
        self.send(t, '主控', '节点', 'M-1')
        self.e.tick()
        self.send(t, '主控', '节点', 'M-2'); self.send(t, '主控', '节点', 'M-3')
        n = len(self.e.streams)
        self.e.tick()
        self.assertEqual(len(self.e.streams), n, '2 分钟内不该再跑一轮')
        st = self.e.t.dl.limits(self.tk)
        st['merge'] = {k: v - 200 for k, v in st['merge'].items()}
        self.e.t.dl.limits_save(self.tk, st)
        self.e.tick()
        new = self.e.streams[n:]
        self.assertEqual(len(new), 1)
        self.assertIn('M-2', new[0]['prompt']); self.assertIn('M-3', new[0]['prompt'])
        self.assertIn('合并', self.kinds())


# ================= 3. 跳数（方案 7.5 第 5 条）=================
class HopTest(V2Base):
    def send(self, t, to, kind, text, **env):
        r = self.e.cli('send', '--to', to, '--kind', kind, '--text', text, FCB_TASK_ID=t['id'], **env) if t else \
            self.e.cli('send', '--to', to, '--kind', kind, '--text', text, **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_hop_increments_and_blocks_over_max(self):
        """每次投递跳数加一，收件的任务从这一跳接着数；第 4 跳超过上限 3，拦下交给主控并说明原因。"""
        a, b, c, d, e5 = (self.task(title=f'h{i}') for i in range(5))
        ref = self.e.t.ref
        self.send(a, ref(b), '留言', 'H1'); self.send(b, ref(c), '留言', 'H2'); self.send(c, ref(d), '留言', 'H3')
        self.assertEqual([r['hop'] for r in self.recs()], [1, 2, 3])
        self.assertEqual(self.e.t.load(d['id'])['hop'], 3)
        out = self.send(d, ref(e5), '留言', 'H4')
        self.assertIn('第 4 跳', out); self.assertIn('上限 3', out)
        last = self.recs()[-1]
        self.assertEqual(last['to']['to'], '主控')
        self.assertTrue([x for x in self.e.decisions() if x['kind'] == '改投' and '第 4 跳' in x['why']])
        self.assertNotIn('H4', (self.e.inst / 'state' / 'tasks' / str(e5['id']) / 'inbox.jsonl').read_text(encoding='utf-8')
                         if (self.e.inst / 'state' / 'tasks' / str(e5['id']) / 'inbox.jsonl').exists() else '')

    def test_delivery_turn_carries_hop_and_session_send_continues(self):
        """主控那一轮的环境里有 FCB_HOP；它在这一轮里再发的投递记成下一跳。"""
        t = self.task()
        self.send(t, '主控', '节点', 'HOP-节点')
        self.e.tick()
        turn = [s for s in self.e.streams if 'HOP-节点' in s['prompt']]
        self.assertEqual(turn[-1]['env'].get('FCB_HOP'), '1')
        self.send(None, self.e.t.ref(t), '留言', '回你', FCB_HOP=1, FCB_SESSION_KEY='p2p:oc_p')
        self.assertEqual(self.recs()[-1]['hop'], 2)
        self.assertEqual(self.e.t.load(t['id'])['hop'], 2)

    def test_person_resets_hop(self):
        """人亲自对任务发话，任务的跳数归零。"""
        t = self.task(hop=3)
        self.e.b.task_follow(self.e.ev('接着干'), self.e.t.load(t['id']), '接着干')
        self.assertEqual(self.e.t.load(t['id'])['hop'], 0)

    def test_ping_pong_stops_at_controller(self):
        """同一对智能体 10 分钟内来回 3 次以后，第 4 次停下交给主控。"""
        a, b = self.task(title='pa'), self.task(title='pb')
        ref = self.e.t.ref
        for i, (x, y) in enumerate([(a, b), (b, a), (a, b)]):
            self.e.t.update(x['id'], hop=0)
            self.send(x, ref(y), '留言', f'PP{i}')
        self.e.t.update(b['id'], hop=0)
        out = self.send(b, ref(a), '留言', 'PP3')
        self.assertIn('来回 3 次', out)
        self.assertEqual(self.recs()[-1]['to']['to'], '主控')


# ================= 评审后补的：几条容易漏的路 =================
class DeliveryTurnTest(V2Base):
    def test_controller_turn_identity_from_record_not_session(self):
        """群里主人刚说过话，同事派的任务的投递轮照样按同事的身份跑（FCB_OWNER=0）。"""
        s = self.e.b.get_session('grp:oc_g'); s['env'] = [True, False, 'oc_g', 'feishu']
        t = self.task(owner=False, chat='oc_g', chat_type='group')
        self.send(t, '主控', '节点', 'ID-节点')
        self.e.tick()
        turn = [x for x in self.e.streams if 'ID-节点' in x['prompt']]
        self.assertEqual(turn[-1]['env'].get('FCB_OWNER'), '0')

    def send(self, t, to, kind, text, **env):
        r = self.e.cli('send', '--to', to, '--kind', kind, '--text', text, FCB_TASK_ID=t['id'], **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def inbox(self, t):
        p = self.e.inst / 'state' / 'tasks' / str(t['id']) / 'inbox.jsonl'
        return p.read_text(encoding='utf-8') if p.exists() else ''

    def test_wecom_owner_private_delivery_turn_marks_private(self):
        """企业微信主人私聊键是 wx:p2p:，投递轮照样算私聊：FCB_OWNER、FCB_PRIVATE 都是 1。"""
        self.e.b.FEISHU_ON = False
        self.e.b.WECOM = dict(self.e.b.WECOM, enabled=True, owner_userid='boss')
        origin = {'channel': 'wecom', 'chat_id': 'boss', 'chat_type': 'p2p', 'message_id': 'm1', 'key': 'wx:p2p:boss'}
        requester = {'channel': 'wecom', 'id': 'boss', 'name': '小王', 'owner': True}
        t = self.task(owner=True, origin=origin, requester=requester)
        sender = self.e.t.dl.task_sender(self.tk, self.e.t.load(t['id']))
        self.e.t.dl.submit(self.tk, sender, '主控', '节点', 'WXPRIV-节点')
        self.e.tick()
        turn = [x for x in self.e.streams if 'WXPRIV-节点' in x['prompt']]
        self.assertTrue(turn, '投递轮要真的叫起来')
        self.assertEqual((turn[-1]['env'].get('FCB_OWNER'), turn[-1]['env'].get('FCB_PRIVATE')), ('1', '1'))

    def test_controller_turn_at_hop_limit_does_not_forward(self):
        """投递轮到了跳数上限：主控回复里的 [任务指令] 不再转给任务（不然任务、成员、主控能一直绕圈）。"""
        t = self.task(hop=2)
        ref = self.e.t.ref(t)
        self.e.respond = lambda p, env, c: f'[任务指令] {ref} 再改一版'
        self.send(t, '主控', '节点', 'LOOP-节点')
        self.e.tick()
        self.assertIn('超跳不转', self.kinds())
        self.assertNotIn('再改一版', self.inbox(t))
        dm = '\n'.join(str(x) for x in self.e.sent if '服务按上限停下' in str(x))   # #77：服务写的摘要，不叫主人回“继续”
        self.assertIn(f'给 {ref} 的指令', dm); self.assertNotIn('继续', dm)

    def test_controller_turn_forward_is_a_note_and_counts_hop(self):
        """跳数没到上限：主控转的追加话进任务收件箱，是留言（署主控、不带主人身份、不占自动追加的次数），任务的跳数接着数。"""
        t = self.task()
        ref = self.e.t.ref(t)
        self.e.respond = lambda p, env, c: f'[任务指令] {ref} 补个测试'
        self.send(t, '主控', '节点', 'FWD-节点')
        self.e.tick()
        x = self.e.t.load(t['id'])
        self.assertIn('补个测试', self.inbox(t))
        self.assertEqual(x.get('auto_follow', 0), 0); self.assertEqual(x['hop'], 2)
        it = self.e.t.inbox_items(t['id'])[-1]
        self.assertEqual((it['kind'], it['who'], it['text']), ('留言', '主控', '补个测试')); self.assertFalse(it['owner'])

    def test_same_failure_twice_not_deduped(self):
        """同一句结论的两次失败，成员的话原样直达主人，两条都发，不被 30 分钟去重吞掉、也不合并（主控一条也没收到）。"""
        t = self.task(status='failed', member='负责人', thing='成员-负责人')
        self.e.t.event(t['id'], 'failed', '结论：BLOCKED（测试挂了）')
        self.e.tick()
        self.e.t.event(t['id'], 'failed', '结论：BLOCKED（测试挂了）')
        self.e.tick()
        self.assertEqual(len([r for r in self.recs() if r.get('direct') and '测试挂了' in r['text']]), 2)
        self.assertEqual([r for r in self.recs() if r['to']['to'] == '主控'], [])

    def test_ctrl_over_hop_to_task_not_dumped_on_owner(self):
        """#109：主控给任务的留言超了跳数：写给任务的原话不转给主人；回执告诉主控没送到、要它自己跟主人说。"""
        me = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': False, 'hop': 3}
        r = self.e.t.dl.submit(self.tk, me, self.e.t.ref(self.e.task()), '留言', 'CTRL-ONLY 授权好了，排期能做了')
        self.assertIn('收不到', r); self.assertIn('用你自己的话', r); self.assertNotIn('已交给', r)
        self.assertEqual(self.recs()[-1]['to']['to'], '记录')
        self.e.tick()
        self.assertNotIn('CTRL-ONLY', self.e.out())

    def test_ctrl_over_hop_replay_owner_hears_ctrl_words(self):
        """#109 那一晚的形状：任务在第 3 跳往主控交节点，主控那一轮给任务留言被拦；主人收到的是主控自己的话，不是给任务的原话。"""
        t = self.task(hop=2)
        ref = self.e.t.ref(t)   # 节点是这个任务交上来的，主控回头给的留言也是写给它
        got = []
        def respond(prompt, env, cmd):
            if 'NODE-补跑' not in prompt: return '收到'
            me = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': env['FCB_SESSION_KEY'], 'owner': False, 'hop': int(env['FCB_HOP'])}
            got.append(self.e.b.send_now(me, {'to': ref, 'kind': '留言', 'text': 'CTRL-ONLY 主人已经授权过了'}))
            tok = env.get('FCB_BOX')
            self.e.b.grant(os.getpid(), {'key': env.get('FCB_SESSION_KEY', ''), 'box': tok})
            self.e.b.box_expect(tok, {'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {
                'command': 'python3 tasks.py reply'}}]}})
            ok, msg = self.e.b.box_reply(os.getpid(), 'OWNER-SAYS 补跑交了；它这次没叫起来，要接着排期就回我一句。')
            self.assertTrue(ok, msg)
            self.e.b.ungrant(os.getpid())
            return ''
        self.e.respond = respond
        self.send(t, '主控', '节点', 'NODE-补跑已经交了')
        self.e.tick()
        self.assertTrue(got and '收不到' in str(got[0]), got)
        out = self.e.out()
        self.assertIn('OWNER-SAYS', out)
        self.assertNotIn('CTRL-ONLY', out)

    def test_over_hop_to_people_not_rerouted(self):
        """超过跳数上限只拦往智能体去的；找主人要授权照送主人。"""
        t = self.task(hop=3)
        out = self.send(t, '主人', '授权', 'AUTH-超跳也要送')
        self.assertNotIn('拦下', out)
        self.assertEqual(self.recs()[-1]['to']['to'], '主人')

    def test_need_reply_not_merged_and_answer_resets_hop(self):
        """要回复的每条单独发，各自能被引用回复；人回复后发送方任务的跳数归零。"""
        t = self.task(hop=2)
        self.send(t, '派活人', '动作', 'ACT-一'); self.send(t, '派活人', '动作', 'ACT-二')
        self.e.tick()
        msgs = [c for a, b, c in self.e.sent if 'ACT-' in c]
        self.assertEqual(len(msgs), 2, msgs)
        ev = self.e.ev('好，做吧'); ev['parent_id'] = self.e.out_ids[msgs[1]]
        self.e.b.dispatch(ev); self.e.drain()
        self.assertEqual(self.e.t.load(t['id'])['hop'], 0)


class OriginKeyTest(V2Base):
    """投递用的会话键（dl.origin_key）：任务的 origin 里没记会话键的老记录，按渠道登记表的前缀拼（假 IM fake:、企微 wx:），不抛。"""

    def test_origin_without_key_gets_its_channel_prefix(self):
        dl, tk = self.e.t.dl, self.tk
        for channel, chat_type, chat, want in (('fake', 'p2p', 'u_1', 'fake:p2p:u_1'), ('fake', 'group', 'g_1', 'fake:grp:g_1'),
                                               ('wecom', 'p2p', 'boss', 'wx:p2p:boss'), ('wecom', 'group', 'g_2', 'wx:grp:g_2'),
                                               ('feishu', 'p2p', 'ou_1', 'p2p:ou_1'), ('feishu', 'group', 'oc_g', 'grp:oc_g'),
                                               ('', 'p2p', 'ou_2', 'p2p:ou_2')):
            with self.subTest(channel=channel, chat_type=chat_type):
                origin = {'channel': channel, 'chat_id': chat, 'chat_type': chat_type, 'message_id': 'm1'}   # 老记录：没记 key
                t = self.task(owner=True, origin=origin, requester={'channel': channel or 'feishu', 'id': chat, 'name': '小王', 'owner': True})
                rec = self.e.t.load(t['id'])
                self.assertFalse((rec.get('origin') or {}).get('key'), '夹具要真的没记会话键')
                self.assertEqual(dl.origin_key(rec, tk), want)

    def test_origin_with_key_is_returned_as_recorded(self):
        """记了会话键的照原样给回，不再自己拼。"""
        dl, tk = self.e.t.dl, self.tk
        t = self.task(owner=True, origin={'channel': 'wecom', 'chat_id': 'boss', 'chat_type': 'p2p', 'message_id': 'm1', 'key': 'wx:p2p:boss'},
                      requester={'channel': 'wecom', 'id': 'boss', 'name': '小王', 'owner': True})
        self.assertEqual(dl.origin_key(self.e.t.load(t['id']), tk), 'wx:p2p:boss')
        self.assertEqual(dl.origin_key({'origin': {'channel': 'fake', 'chat_id': 'g_7', 'chat_type': 'group', 'message_id': '', 'key': 'fake:grp:g_7'}}, tk), 'fake:grp:g_7')


class DeliverySignatureTest(unittest.TestCase):
    """sec64：投递载荷 MAC 覆盖身份/去向/正文，恒定时间校验；已送达的签名不能改回 new 再重放。"""

    def setUp(self):
        self.e = Inst(self); self.tk = self.e.t._me(); self.dl = self.e.t.dl

    def made(self, text='SIG-TEST'):
        t = self.e.task()
        self.dl.submit(self.tk, self.dl.task_sender(self.tk, t), '主控', '留言', text)
        return [r for r in self.dl.load(self.tk) if r['text'] == text][-1]

    def test_tampering_any_signed_field_is_rejected(self):
        r = self.made()
        self.assertTrue(self.dl.signed(r))
        for k, v in (('text', 'EDITED'), ('full', 'EDITED'), ('kind', '授权'), ('to', {'to': '主人'}),
                     ('from', dict(r['from'], id='attacker')), ('q', 999), ('need', True), ('hop', 9)):
            with self.subTest(field=k):
                self.assertFalse(self.dl.signed(dict(r, **{k: v})), f'改 {k} 后签名必须对不上')
        self.assertFalse(self.dl.signed({'sig': 'x'}))
        self.assertFalse(self.dl.signed(None))
        self.assertFalse(self.dl.vouched_owner({'from': {'owner': True}}), '畸形记录不能崩、也不能算主人')

    def test_numbered_request_is_signed_and_vouched_after_q_is_set(self):
        """带编号 q=1 的权限请求：q 在 MAC_FIELDS 里，必须等 q 定稿后再签名，编号投递才算 bridge 自己写的、能带主人身份。"""
        t = self.e.task(owner=True)
        sender = self.dl.task_sender(self.tk, t)
        self.assertTrue(sender['owner'])
        self.dl.submit(self.tk, sender, '主人', '授权', 'Q-签名请求', need_reply=True)
        rec = [r for r in self.dl.load(self.tk) if r['text'] == 'Q-签名请求'][-1]
        self.assertEqual(rec.get('q'), 1)
        self.assertTrue(self.dl.signed(rec), '带编号的请求签名必须有效')
        self.assertTrue(self.dl.vouched_owner(rec), '主人任务发的带编号权限请求必须算主人身份')
        self.assertFalse(self.dl.signed(dict(rec, q=2)), '改编号后签名必须失效')

    def test_delivered_signature_cannot_be_replayed(self):
        r = self.made('SIG-REPLAY')
        self.dl.update(self.tk, r['id'], status='sent')
        cur = self.dl.find(self.tk, r['id'])
        self.assertIn(r['sig'], self.dl.USED, '送达后签名要记进已用集合')
        self.assertFalse(self.dl.signed(cur), '送完的记录不能再当有效签名')
        recs = self.dl.load(self.tk)
        for x in recs:
            if x['id'] == r['id']: x['status'] = 'new'   # 手改 records.json 把状态改回 new
        self.dl.save(self.tk, recs)
        self.assertFalse(self.dl.signed(self.dl.find(self.tk, r['id'])), '改回 new 重放也不认')

    def test_terminal_statuses_cannot_be_replayed_as_new(self):
        """sent/answered/dropped/digest/expired 终态都让签名失效；answered 走真实的 dl.answered（不经过 update）。"""
        for status in ('sent', 'answered', 'dropped', 'digest', 'expired'):
            with self.subTest(status=status):
                r = self.made(f'SIG-TERM-{status}')
                self.assertTrue(self.dl.signed(r))
                if status == 'answered':
                    self.dl.update(self.tk, r['id'], status='open')
                    self.assertTrue(self.dl.signed(self.dl.find(self.tk, r['id'])), 'open 等回复期间签名仍有效')
                    self.assertNotIn(r['sig'], self.dl.USED, 'open 不应把签名记进 USED')
                    self.dl.answered(self.tk, r['id'])
                else:
                    self.dl.update(self.tk, r['id'], status=status)
                self.assertIn(r['sig'], self.dl.USED, status + ' 终态签名要记进已用集合')
                self.assertFalse(self.dl.signed(self.dl.find(self.tk, r['id'])), status + ' 终态签名必须失效')
                recs = self.dl.load(self.tk)
                for x in recs:
                    if x['id'] == r['id']: x['status'] = 'new'
                self.dl.save(self.tk, recs)
                self.assertEqual(self.dl.find(self.tk, r['id'])['status'], 'new')
                self.assertFalse(self.dl.signed(self.dl.find(self.tk, r['id'])), status + ' 改回 new 重放也不认')

    def tickd(self):
        st = self.dl.limits(self.tk); st['merge'] = {}; self.dl.limits_save(self.tk, st)
        self.e.b.delivery_tick(); self.e.drain()

    def test_open_numbered_question_keeps_owner_for_answer_and_handover(self):
        """带编号 q=1 提问变 open 后签名仍有效：主人答复并转交，负责人收到的指令保留 owner=True；answered 后改回 new 拒重放。"""
        import json, types
        self.e.b.lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': 'om_q1'}}), stderr='')
        self.e.task(status='done')
        self.e.respond = lambda p, env, cmd: '好，转了\n[转交] proj 备注：看下' if '回复了你的' in p else '收到'
        sender = {'type': 'ctrl', 'ref': '主控', 'label': '主控', 'key': 'p2p:oc_p', 'owner': False, 'hop': 0}
        self.dl.submit(self.tk, sender, '主人', '授权', 'Q-OPEN-1')
        self.tickd()
        rec = [x for x in self.dl.load(self.tk) if x['text'] == 'Q-OPEN-1'][-1]
        self.assertEqual((rec['q'], rec['status']), (1, 'open'))
        self.assertTrue(self.dl.signed(rec), 'open 等回复期间签名必须仍为 True')
        self.assertNotIn(rec['sig'], self.dl.USED, 'open 不应进 USED')
        posted = [k for k, v in self.e.b.posted.items() if v == rec['id']]
        self.assertEqual(len(posted), 1, '发出去的提问记了消息 ID')
        self.e.b.dispatch(dict(self.e.ev('交给 proj 去做 WORDS-9'), parent_id=posted[0]))
        self.e.drain(); self.tickd(); self.e.drain()
        lead = self.e.t.members.lead_of(self.e.t._me(), 'proj')
        items = [x for t in self.e.t.all_tasks() if t.get('member') == lead['name'] for x in self.e.t.inbox_items(t['id'])]
        words = [x for x in items if x['kind'] == '指令']
        self.assertEqual([(x['text'], x['owner']) for x in words], [('交给 proj 去做 WORDS-9', True)])
        self.assertTrue(self.e.t.personal(words[0]), '主人私聊答复转交的指令算私聊来的')
        self.assertEqual(self.dl.find(self.tk, rec['id'])['status'], 'answered')
        self.assertIn(rec['sig'], self.dl.USED, 'answered 后签名记进已用集合')
        recs = self.dl.load(self.tk)
        for x in recs:
            if x['id'] == rec['id']: x['status'] = 'new'
        self.dl.save(self.tk, recs)
        self.assertFalse(self.dl.signed(self.dl.find(self.tk, rec['id'])), 'answered 改回 new 也不能重放')


class ExplicitDirectSendTest(unittest.TestCase):
    """msg611-core Wave 1 原语：显式直达记录带 turn/via 且受 MAC 保护；has_explicit_direct 按本轮和条件判定。"""

    def setUp(self):
        self.e = Inst(self); self.tk = self.e.t._me(); self.dl = self.e.t.dl; self.t = self.e.t
        self.lead = self.t.members.lead_of(self.tk, 'proj')['name']

    def work(self, turn=3, **kw):
        x = self.e.task(member=self.lead, thing='成员-' + self.lead, status='running')
        self.t.update(x['id'], turn=turn, **kw)
        return self.t.load(x['id'])

    def rec_for(self, text):
        return [r for r in self.dl.load(self.tk) if r.get('text') == text][-1]

    def test_direct_records_turn_and_via_and_mac_detects_tampering(self):
        t = self.work(turn=3)
        r = self.dl.direct(self.tk, t, '完成', 'DIRECT-TURN-VIA', via=self.dl.DIRECT_SEND_VIA)
        self.assertIsNotNone(r)
        rec = self.rec_for('DIRECT-TURN-VIA')
        self.assertEqual(rec['from']['turn'], 3)
        self.assertEqual(rec.get('via'), self.dl.DIRECT_SEND_VIA)
        self.assertNotIn('task', rec['from'])
        self.assertTrue(rec.get('direct'))
        self.assertTrue(self.dl._mac_ok(rec))
        self.assertFalse(self.dl._mac_ok(dict(rec, via='cli')))
        self.assertFalse(self.dl._mac_ok(dict(rec, **{'from': dict(rec['from'], turn=99)})))
        self.assertFalse(self.dl.signed(dict(rec, via='cli')))

    def test_has_explicit_direct_respects_via_turn_kind_handover_dropped_and_recs(self):
        tk, dl = self.tk, self.dl
        t = self.work(turn=4)
        sender = dl.task_sender(tk, t)
        out = dl.upper_gate(tk, sender, {'to': '上级'}, '完成', 'EXPLICIT-VIA-1', '负责人', 'idem-explicit-1')
        self.assertIsNotNone(out)
        rec = self.rec_for('EXPLICIT-VIA-1')
        self.assertEqual(rec.get('via'), dl.DIRECT_SEND_VIA)
        self.assertTrue(dl.has_explicit_direct(tk, t, kinds=('完成',)))
        # 篡改签名字段的伪造记录不得抑制完成回执
        self.assertFalse(dl.has_explicit_direct(tk, t, kinds=('完成',), recs=[dict(rec, sig='0' * 64)]))
        self.assertFalse(dl.has_explicit_direct(tk, t, kinds=('完成',), recs=[dict(rec, via='cli')]))
        self.assertFalse(dl.has_explicit_direct(tk, t, kinds=('完成',), recs=[dict(rec, **{'from': dict(rec['from'], turn=99)})]))
        self.assertFalse(dl.has_explicit_direct(tk, t, kinds=('完成',), recs=[dict(rec, text='改过')]))
        self.assertFalse(dl.has_explicit_direct(tk, t, kinds=('完成', '留言'), recs=[dict(rec, kind='留言')]))
        # via=""（ask 或自动 member_say 的写法）：direct 不写 via
        t2 = self.work(turn=1)
        dl.direct(tk, t2, '完成', 'NO-VIA-1')
        r2 = self.rec_for('NO-VIA-1')
        self.assertFalse(r2.get('via'))
        self.assertFalse(dl.has_explicit_direct(tk, t2, kinds=('完成',)))
        self.assertFalse(dl.has_explicit_direct(tk, t2, kinds=('完成',), recs=[r2]))
        # 中途留言/问题/节点（即使 via=direct_send）不算完成
        t3 = self.work(turn=1)
        for kind in ('留言', '问题', '节点'):
            dl.direct(tk, t3, kind, f'KIND-{kind}', via=dl.DIRECT_SEND_VIA)
            r = self.rec_for(f'KIND-{kind}')
            self.assertEqual(r.get('via'), dl.DIRECT_SEND_VIA)
            self.assertFalse(dl.has_explicit_direct(tk, t3, kinds=('完成',), recs=[r]))
        self.assertFalse(dl.has_explicit_direct(tk, t3, kinds=('完成',)))
        # 旧 turn 的记录不算本轮
        t4 = self.work(turn=2)
        dl.direct(tk, t4, '完成', 'OLD-TURN-1', via=dl.DIRECT_SEND_VIA)
        r4 = self.rec_for('OLD-TURN-1')
        self.assertEqual(r4['from']['turn'], 2)
        self.t.update(t4['id'], turn=3)
        t4 = self.t.load(t4['id'])
        self.assertFalse(dl.has_explicit_direct(tk, t4, kinds=('完成',)))
        self.assertFalse(dl.has_explicit_direct(tk, t4, kinds=('完成',), recs=[r4]))
        # status="dropped" 不算
        t5 = self.work(turn=1)
        dl.direct(tk, t5, '完成', 'DROPPED-1', via=dl.DIRECT_SEND_VIA)
        r5 = self.rec_for('DROPPED-1')
        dl.update(tk, r5['id'], status='dropped')
        r5 = self.rec_for('DROPPED-1')
        self.assertEqual(r5['status'], 'dropped')
        self.assertFalse(dl.has_explicit_direct(tk, t5, kinds=('完成',)))
        self.assertFalse(dl.has_explicit_direct(tk, t5, kinds=('完成',), recs=[r5]))
        # ts < handover.at 不算
        t6 = self.work(turn=1, handover={'from': 'agy', 'to': 'claude', 'at': time.time() + 1000, 'why': 'x'})
        dl.direct(tk, t6, '完成', 'BEFORE-HANDOVER-1', via=dl.DIRECT_SEND_VIA)
        r6 = self.rec_for('BEFORE-HANDOVER-1')
        self.assertLess(r6['ts'], t6['handover']['at'])
        self.assertFalse(dl.has_explicit_direct(tk, t6, kinds=('完成',)))
        self.assertFalse(dl.has_explicit_direct(tk, t6, kinds=('完成',), recs=[r6]))
        # 传已加载 recs 时不重复读盘且判定一致
        recs = dl.load(tk)
        orig = dl.load
        def boom(*_a, **_k):
            raise AssertionError('传了 recs 不应再读盘')
        dl.load = boom
        try:
            self.assertTrue(dl.has_explicit_direct(tk, t, kinds=('完成',), recs=recs))
            self.assertFalse(dl.has_explicit_direct(tk, t, kinds=('问题',), recs=recs))
            self.assertFalse(dl.has_explicit_direct(tk, t2, kinds=('完成',), recs=recs))
            self.assertFalse(dl.has_explicit_direct(tk, t4, kinds=('完成',), recs=recs))
        finally:
            dl.load = orig




class AckMarkStripTest(V2Base):
    """内部确认标记唯一真源：ACK_MARK_RE / strip_ack_marks 剥中英文、反引号包裹，折叠空行；direct 只在非 svc 时剥离。"""

    def setUp(self):
        super().setUp()
        self.t = self.e.t

    def test_strip_ack_marks_handles_backticks_case_newlines_and_direct_keeps_svc(self):
        dl, t, tk = self.t.dl, self.t, self.t._me()
        cases = [
            ("[收到 i1]\n正文", "正文"),
            ("前文 [存疑 i2 理由] 后文", "前文后文"),
            ("前文 `[收到 i1]` 后文", "前文后文"),
            ("前文 `[ACK i3]` 后文", "前文后文"),
            ("前文 [Doubt i4 reason]\n\n\n\n尾", "前文\n\n尾"),
            ("  `[收到 i1]`  ", ""),
            (None, ""),
        ]
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertEqual(dl.strip_ack_marks(raw), want)
        self.assertIs(self.e.b.human_event_action.__globals__['MARK_RE'], dl.ACK_MARK_RE)
        lead = self.t.members.lead_of(tk, 'proj')['name']
        task = self.e.task(member=lead, thing='成员-' + lead, title='剥离标记', status='running', turn=3)
        dl.direct(tk, task, '完成', '正文 MARK-1 `[收到 i1]`\n\n\n\n尾巴', via=dl.DIRECT_SEND_VIA)
        rec = [r for r in dl.load(tk) if r.get('text') == '正文 MARK-1\n\n尾巴'][-1]
        self.assertEqual(rec['text'], '正文 MARK-1\n\n尾巴')
        self.assertFalse(rec.get('svc'))
        self.assertTrue(dl._mac_ok(rec))
        dl.direct(tk, task, '完成', '服务回执 SVC-MARK `[收到 i1]`', svc=True)
        svc = [r for r in dl.load(tk) if r.get('svc') and 'SVC-MARK' in r.get('text', '')][-1]
        self.assertIn('`[收到 i1]`', svc['text'], '服务自己的回执不按成员正文剥离')


class ReplyChannelDeliveryTest(V2Base):
    """任务态 tasks.py reply：ident.sock、outbox（bridge 消费）两条在线路落 direct；离线明确拒收、不写死记录；空正文提前拒收。"""

    def setUp(self):
        super().setUp()
        self.t = self.e.t
        self.lead = self.t.members.lead_of(self.tk, 'proj')['name']

    def member_task(self, turn=2, **kw):
        kw.setdefault('member', self.lead)
        kw.setdefault('thing', '成员-' + self.lead)
        kw.setdefault('title', 'reply 任务')
        kw.setdefault('status', 'running')
        t = self.e.task(**kw)
        self.t.update(t['id'], turn=turn)
        return self.t.load(t['id'])

    def start_ident(self):
        srv = self.e.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith('linux') else None, srv.close()))
        self.addCleanup(self.e.b.ungrant, os.getpid())
        return srv

    def direct_recs(self, marker):
        return [r for r in self.t.dl.load(self.tk) if r.get('direct') and marker in r.get('text', '')]

    def test_reply_via_ident_sock_outbox_and_offline_all_land_direct(self):
        dl, tk, tmod = self.t.dl, self.tk, self.t
        # 1) ident.sock：真 CLI 子进程，bridge 认来访进程为任务
        self.start_ident()
        t1 = self.member_task(turn=3)
        self.e.b.grant(os.getpid(), {'task': t1['id']})
        r = self.e.cli('reply', '--text', '成员回复 IDENT-1 `[收到 i1]`')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(json.loads(r.stdout.strip().splitlines()[-1])['ok'])
        rec = self.direct_recs('IDENT-1')[-1]
        self.assertEqual(rec['text'], '成员回复 IDENT-1')
        self.assertEqual(rec.get('via'), dl.DIRECT_SEND_VIA)
        self.assertFalse(rec.get('svc'))
        self.assertEqual(rec['from'].get('member'), self.lead)
        self.assertEqual(rec['from'].get('turn'), 3)
        self.assertEqual(tmod.load(t1['id'])['reply_sent']['turn'], 3)

        # 2) outbox：bridge 进程（dl.KEY 有值）消费箱里的 reply 行
        t2 = self.member_task(turn=4)
        d2 = tmod.tdir(t2['id'])
        with open(os.path.join(d2, 'outbox.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'op': 'reply', 'text': '成员回复 OUTBOX-1 `[收到 i1]`', 'rid': 'a' * 32}, ensure_ascii=False) + '\n')
        self.assertTrue(tmod.outbox_has_pending_reply(t2['id']))
        self.assertEqual(tmod.outbox_drain(t2['id']), 1)
        rec2 = self.direct_recs('OUTBOX-1')[-1]
        self.assertEqual(rec2['text'], '成员回复 OUTBOX-1')
        self.assertEqual(rec2.get('via'), dl.DIRECT_SEND_VIA)
        self.assertFalse(rec2.get('svc'))
        self.assertEqual(rec2['from'].get('member'), self.lead)
        self.assertEqual(tmod.load(t2['id'])['reply_sent']['turn'], 4)

        # 3) 离线（bridge 不在、非沙箱、dl.KEY=None）：明确拒收，绝不写 to=上级 的死记录
        t3 = self.member_task(turn=5)
        before = len(tmod.dl.load(tk))
        old_key, orig_ask, orig_box = dl.KEY, tmod.ask_bridge, tmod.box_task
        dl.KEY = None
        tmod.ask_bridge = lambda req, timeout=30: None
        tmod.box_task = lambda: None
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = tmod.op_cli('reply', ['--text', '成员回复 OFFLINE-1 `[收到 i1]`'])
        finally:
            dl.KEY, tmod.ask_bridge, tmod.box_task = old_key, orig_ask, orig_box
        self.assertEqual(rc, 1, buf.getvalue())
        payload = json.loads(buf.getvalue().strip().splitlines()[-1])
        self.assertFalse(payload['ok'])
        self.assertIn('服务没在跑', payload.get('error', ''))
        self.assertEqual(len(tmod.dl.load(tk)), before, '离线 reply 绝不新增投递记录')
        self.assertFalse([r for r in tmod.dl.load(tk) if r.get('to') == {'to': '上级'}])
        self.assertFalse(self.direct_recs('OFFLINE-1'))
        self.assertFalse((tmod.load(t3['id']) or {}).get('reply_sent'))

    def lower_member(self, name='Bob'):
        ctx = {'by': '测试', 'project': '', 'write': True, 'notify': lambda s: None, 'creator': {}}
        ok, msg = self.t.members.command(self.tk, 'member', dict(do='add', name=name, repo=str(self.e.repo), intro='测试下级', objective='把活做好', parent=self.lead), ctx)
        self.assertTrue(ok, msg)
        return self.t.members.get(self.tk, name)

    def upper_task(self):
        x = self.e.task(member=self.lead, thing='成员-' + self.lead, title='上级任务', status='running')
        self.t.update(x['id'], turn=1)
        return self.t.load(x['id'])

    def finish_done(self, t, text):
        self.t.update(t['id'], status='done')
        self.t.event(t['id'], 'done', text, body=text, note='')
        self.e.tick(); self.e.b.delivery_tick(); self.e.drain()

    def test_reply_offline_real_cli_rejected_without_dead_record(self):
        t = self.member_task(turn=5)
        before = len(self.t.dl.load(self.tk))
        r = self.e.cli('reply', '--text', '离线回复 OFFLINE-CLI-1 `[收到 i1]`', FCB_TASK_ID=str(t['id']))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        payload = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertFalse(payload['ok'])
        self.assertIn('服务没在跑', payload.get('error', ''))
        self.assertEqual(len(self.t.dl.load(self.tk)), before)
        self.assertFalse([x for x in self.t.dl.load(self.tk) if x.get('to') == {'to': '上级'}])
        self.assertFalse((self.t.load(t['id']) or {}).get('reply_sent'))

    def test_reply_ident_no_member_rejected_without_dead_record(self):
        self.start_ident()
        t = self.e.task(title='无成员 reply 任务', status='running')
        self.t.update(t['id'], turn=2)
        self.assertFalse(self.t.load(t['id']).get('member'))
        self.e.b.grant(os.getpid(), {'task': t['id']})
        before = len(self.t.dl.load(self.tk))
        r = self.e.cli('reply', '--text', '无成员回复 NOMEMBER-1')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        payload = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertFalse(payload['ok'])
        self.assertIn('目标 上级 只有成员的任务能写', payload.get('error', ''))
        recs = self.t.dl.load(self.tk)
        self.assertEqual(len(recs), before, '无成员任务 reply 绝不新增投递记录')
        self.assertFalse([x for x in recs if x.get('to') == {'to': '上级'}])
        self.assertFalse((self.t.load(t['id']) or {}).get('reply_sent'))

    def test_reply_ident_retired_member_rejected_without_dead_record(self):
        self.start_ident()
        t = self.member_task(turn=2)
        TB.edit_member(self.t, self.lead, status='retired')
        self.e.b.grant(os.getpid(), {'task': t['id']})
        before = len(self.t.dl.load(self.tk))
        r = self.e.cli('reply', '--text', '退场成员回复 RETIREDMEMBER-1')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        payload = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertFalse(payload['ok'])
        self.assertIn('目标 上级 只有成员的任务能写', payload.get('error', ''))
        recs = self.t.dl.load(self.tk)
        self.assertEqual(len(recs), before, '退场成员任务 reply 绝不新增投递记录')
        self.assertFalse([x for x in recs if x.get('to') == {'to': '上级'}])
        self.assertFalse((self.t.load(t['id']) or {}).get('reply_sent'))

    def test_sandbox_reply_goes_to_outbox_until_bridge_consumes(self):
        dl, tmod = self.t.dl, self.t
        t = self.member_task(turn=6)
        d = tmod.tdir(t['id'])
        open(os.path.join(d, 'outbox.jsonl'), 'a', encoding='utf-8').close()
        old_key, old_wait = dl.KEY, tmod.T.get('outbox_wait_s')
        orig_ask, orig_box = tmod.ask_bridge, tmod.box_task
        dl.KEY = None
        tmod.T['outbox_wait_s'] = 0.05
        tmod.ask_bridge = lambda req, timeout=30: None
        tmod.box_task = lambda: tmod.load(t['id'])
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = tmod.op_cli('reply', ['--text', '沙箱回复 BOX-1 `[收到 i1]`'])
        finally:
            dl.KEY, tmod.ask_bridge, tmod.box_task = old_key, orig_ask, orig_box
            if old_wait is None: tmod.T.pop('outbox_wait_s', None)
            else: tmod.T['outbox_wait_s'] = old_wait
        self.assertEqual(rc, 1, buf.getvalue())   # 没等到服务回执：不算办成，但行已进发件箱
        with open(os.path.join(d, 'outbox.jsonl'), encoding='utf-8') as f: rows = [json.loads(x) for x in f if x.strip()]
        self.assertEqual([x['op'] for x in rows], ['reply'])
        self.assertFalse((tmod.load(t['id']) or {}).get('reply_sent'))
        self.assertFalse(self.direct_recs('BOX-1'))
        self.assertEqual(tmod.outbox_drain(t['id']), 1)
        rec = self.direct_recs('BOX-1')[-1]
        self.assertEqual(rec['text'], '沙箱回复 BOX-1')
        self.assertEqual(rec.get('via'), dl.DIRECT_SEND_VIA)
        self.assertEqual(tmod.load(t['id'])['reply_sent']['turn'], 6)

    def test_subordinate_reply_ident_and_outbox_active_upper_marks_reply_sent(self):
        tmod = self.t
        self.lower_member('Bob')
        ut = self.upper_task()
        self.start_ident()
        t1 = self.member_task(turn=3, member='Bob', thing='成员-Bob')
        self.e.b.grant(os.getpid(), {'task': t1['id']})
        r = self.e.cli('reply', '--text', '下级回复 SUB-IDENT-1 `[收到 i1]`')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(json.loads(r.stdout.strip().splitlines()[-1])['ok'])
        self.assertTrue([x for x in tmod.inbox_items(ut['id']) if 'SUB-IDENT-1' in x['text']], tmod.inbox_items(ut['id']))
        self.assertFalse(self.direct_recs('SUB-IDENT-1'))
        self.assertEqual(tmod.load(t1['id'])['reply_sent']['turn'], 3)
        t2 = self.member_task(turn=4, member='Bob', thing='成员-Bob', title='reply outbox')
        with open(os.path.join(tmod.tdir(t2['id']), 'outbox.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'op': 'reply', 'text': '下级回复 SUB-OUTBOX-1 `[收到 i1]`', 'rid': 'b' * 32}, ensure_ascii=False) + '\n')
        self.assertEqual(tmod.outbox_drain(t2['id']), 1)
        self.assertTrue([x for x in tmod.inbox_items(ut['id']) if 'SUB-OUTBOX-1' in x['text']], tmod.inbox_items(ut['id']))
        self.assertFalse(self.direct_recs('SUB-OUTBOX-1'))
        self.assertEqual(tmod.load(t2['id'])['reply_sent']['turn'], 4)
        self.finish_done(t1, '原始施工日志 SUB-DONE-1')
        self.assertFalse([x for x in tmod.inbox_items(ut['id']) if 'SUB-DONE-1' in x['text']], tmod.inbox_items(ut['id']))
        self.assertTrue([d for d in self.e.decisions() if d.get('kind') == tmod.plabel('decision', 'explicit_direct_skip') and d.get('task') == tmod.ref(t1)])

    def test_subordinate_reply_no_lead_does_not_mark_reply_sent_and_falls_back(self):
        tmod = self.t
        self.lower_member('Bob')
        ut = self.upper_task()
        p = tmod.members.pload(self.tk); p['proj']['lead'] = ''; tmod.members.psave(self.tk, p)
        self.start_ident()
        t1 = self.member_task(turn=7, member='Bob', thing='成员-Bob')
        self.e.b.grant(os.getpid(), {'task': t1['id']})
        r = self.e.cli('reply', '--text', '无负责人回复 NOLEAD-REPLY-1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('没送到', json.loads(r.stdout.strip().splitlines()[-1])['msg'])
        self.assertFalse((tmod.load(t1['id']) or {}).get('reply_sent'))
        self.assertFalse([x for x in tmod.inbox_items(ut['id']) if 'NOLEAD-REPLY-1' in x['text']])
        self.assertFalse(self.direct_recs('NOLEAD-REPLY-1'))
        n0 = len(self.e.streams)
        self.finish_done(t1, '原始施工日志 NOLEAD-DONE-1')
        self.assertGreater(len(self.e.streams), n0, '没送到：回退主控')
        self.assertTrue(any('NOLEAD-DONE-1' in s['prompt'] for s in self.e.streams[n0:]), self.e.streams[n0:])

    def test_subordinate_reply_retired_upper_does_not_mark_reply_sent_and_falls_back(self):
        tmod = self.t
        self.lower_member('Bob')
        ut = self.upper_task()
        t1 = self.member_task(turn=8, member='Bob', thing='成员-Bob')
        self.start_ident()
        TB.edit_member(self.t, self.lead, status='retired')
        orig = tmod.members.dest_of
        tmod.members.dest_of = lambda tk, m: self.lead   # 上级解析仍指向已退场的负责人
        self.addCleanup(setattr, tmod.members, 'dest_of', orig)
        self.e.b.grant(os.getpid(), {'task': t1['id']})
        r = self.e.cli('reply', '--text', '上级退场回复 RETIRED-REPLY-1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('没送到', json.loads(r.stdout.strip().splitlines()[-1])['msg'])
        self.assertFalse((tmod.load(t1['id']) or {}).get('reply_sent'))
        self.assertFalse([x for x in tmod.inbox_items(ut['id']) if 'RETIRED-REPLY-1' in x['text']])
        n0 = len(self.e.streams)
        self.finish_done(t1, '原始施工日志 RETIRED-DONE-1')
        self.assertGreater(len(self.e.streams), n0, '上级不在岗：回退主控')
        self.assertTrue(any('RETIRED-DONE-1' in s['prompt'] for s in self.e.streams[n0:]), self.e.streams[n0:])

    def test_reply_empty_text_rejected_before_any_transport(self):
        t1 = self.member_task(turn=1)
        # 离线（bridge 不在）
        r = self.e.cli('reply', '--text', '   ', FCB_TASK_ID=str(t1['id']))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('要说的话是空的：从标准输入交，或写 --text', r.stdout)
        self.assertFalse(self.direct_recs('EMPTY'))
        # ident.sock 在也先拒收
        self.start_ident()
        self.e.b.grant(os.getpid(), {'task': t1['id']})
        r2 = self.e.cli('reply', '--text', '', FCB_TASK_ID=str(t1['id']))
        self.assertEqual(r2.returncode, 1, r2.stdout + r2.stderr)
        self.assertIn('要说的话是空的：从标准输入交，或写 --text', r2.stdout)
        # 沙箱 outbox 路径也不写行
        d = self.t.tdir(t1['id'])
        outbox_file = os.path.join(d, 'outbox.jsonl')
        orig_ask, orig_box = self.t.ask_bridge, self.t.box_task
        self.t.ask_bridge = lambda req, timeout=30: None
        self.t.box_task = lambda: self.t.load(t1['id'])
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.t.op_cli('reply', ['--text', ' \t '])
        finally:
            self.t.ask_bridge, self.t.box_task = orig_ask, orig_box
        self.assertEqual(rc, 1, buf.getvalue())
        self.assertIn('要说的话是空的：从标准输入交，或写 --text', buf.getvalue())
        self.assertFalse(os.path.exists(outbox_file))


class OutboxReplyBoundaryTest(V2Base):
    """outbox_drain 严守 dl.KEY 边界：runner 停在待 bridge 消费的 reply/send 行前、不计 n、不动 off；bridge 消费落 direct。"""

    def setUp(self):
        super().setUp()
        self.t = self.e.t
        self.lead = self.t.members.lead_of(self.tk, 'proj')['name']

    def make_task(self, title):
        t = self.e.task(member=self.lead, thing='成员-' + self.lead, title=title, status='running')
        self.t.update(t['id'], turn=6)
        return self.t.load(t['id'])

    def write_rows(self, tid, rows):
        d = self.t.tdir(tid)
        with open(os.path.join(d, 'outbox.jsonl'), 'a', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        return d

    def test_runner_stops_before_reply_and_send_without_counting_or_advancing_off(self):
        for op, extra, marker in (
            ('reply', {'text': '箱里回复 KEY-REPLY-1 `[收到 i1]`'}, 'KEY-REPLY-1'),
            ('send', {'to': '上级', 'kind': '完成', 'text': '箱里完成 KEY-SEND-1'}, 'KEY-SEND-1'),
        ):
            with self.subTest(op=op):
                t = self.make_task('边界-' + op)
                d = self.write_rows(t['id'], [dict({'op': op, 'rid': ('a' if op == 'reply' else 'b') * 32}, **extra)])
                old_key = self.t.dl.KEY
                try:
                    self.t.dl.KEY = None   # runner 进程
                    self.assertTrue(self.t.outbox_has_pending_reply(t['id']))
                    self.assertEqual(self.t.outbox_drain(t['id']), 0)
                    self.assertEqual(self.t.outbox_drain(t['id']), 0, '重复调用也不自旋')
                    self.assertFalse(os.path.exists(os.path.join(d, 'outbox.off')))
                    self.assertFalse((self.t.load(t['id']) or {}).get('reply_sent'))
                    self.assertFalse([r for r in self.t.dl.load(self.tk) if r.get('direct') and marker in r.get('text', '')])
                finally:
                    self.t.dl.KEY = old_key
                self.assertEqual(self.t.outbox_drain(t['id']), 1)
                rec = [r for r in self.t.dl.load(self.tk) if r.get('direct') and marker in r.get('text', '')][-1]
                self.assertEqual(rec['text'], '箱里完成 KEY-SEND-1' if op == 'send' else '箱里回复 KEY-REPLY-1')
                self.assertEqual(rec.get('via'), self.t.dl.DIRECT_SEND_VIA)
                self.assertFalse(rec.get('svc'))
                self.assertEqual(rec['from'].get('member'), self.lead)
                if op == 'reply':
                    self.assertEqual(self.t.load(t['id'])['reply_sent']['turn'], 6)
                self.assertFalse(self.t.outbox_has_pending_reply(t['id']))

    def test_pending_probe_only_counts_unhandled_reply_and_done_send_and_skips_bad_lines(self):
        t = self.make_task('待办探测')
        d = self.t.tdir(t['id'])
        with open(os.path.join(d, 'outbox.jsonl'), 'a', encoding='utf-8') as f:
            f.write('{坏行\n')
            f.write(json.dumps({'op': 'send', 'to': '上级', 'kind': '留言', 'text': '只是留言', 'rid': 'b' * 32}, ensure_ascii=False) + '\n')
        self.assertFalse(self.t.outbox_has_pending_reply(t['id']))
        self.assertFalse(os.path.exists(os.path.join(d, 'outbox.off')))
        with open(os.path.join(d, 'outbox.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'op': 'send', 'to': '上级', 'kind': '完成', 'text': '完成类', 'rid': 'c' * 32}, ensure_ascii=False) + '\n')
        self.assertTrue(self.t.outbox_has_pending_reply(t['id']))
        self.assertFalse(os.path.exists(os.path.join(d, 'outbox.off')), '只读探测绝不改 outbox.off')
        self.assertTrue([x for x in self.e.decisions() if x.get('kind') == '发件箱坏行' and x.get('task') == t['id'] and x.get('why')])


if __name__ == '__main__':
    unittest.main()
