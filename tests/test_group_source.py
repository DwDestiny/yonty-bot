"""派到群里的活拿得到来由：原件包带触发它的群消息原文，“主人的原话”只记主人那句，任务里读得到来源会话的近期消息。

Input:  test_acc_tasktree_mr1.Base 的临时实例（假 IM 开着、能读前文：lark 换成假的，按群回消息列表）；主控每轮的台词经收件格交、命令真的跑；
        群里另一个机器人发的长消息、群友 @主控、主人的两句从假 IM 进
Output: unittest 结果
Pos:    tests/ 的行为测试（先红后绿）。线上现场（自动党 6.0.0 项目群）：群友 @主控“审一下”指的是上面另一个机器人发的长消息，主人说“分配给对应的负责人进行审查”，
        又说了一句无关的话；主控后一句那一轮才转交，需求根的主人的原话记成了后一句，长消息和主人那句都没进原件包；任务里的智能体读不到群消息，交回 BLOCKED。
        线上还有一形状：主人那句叫起的一轮没跑成（报错、超时、被服务停掉），下一轮主人说的是无关的一句，主控在里面补派上一轮的活——转交不带 --of 时服务不许猜是哪句；
        写了 --of、没写 --need、被拒两次后服务兜底建的需求根，原话同样要是 --of 指的那句；群聊里兜底同样建新根（话不进成员在办的那一轮），兜底建的根也记来由；
        --of 点了好几句两句都留；撤回了的消息不进来由；chatlog --limit 越界拒收。
        不连 IM、不起智能体。
"""
import json
import os
import subprocess
import sys
import time
import types
import unittest, unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_acc_tasktree_mr1 import Base, LEAD, last_json  # noqa: E402
from test_team import block  # noqa: E402
from bases import BOT, OWNER  # noqa: E402

G, G2 = 'oc_g', 'oc_other'            # 项目群、别的群
B_ID, X_BOT = 'ou_b', 'ou_botx'       # 群友 B、另一个机器人
LONG = 'Hub 已改完，最新提交 7bdf30a。\n待核对的问题：\n1. 登录态在两个标签页里不同步\n2. 回调地址还写着测试域名'
ASK = '审一下'
GIVE = '分配给对应的负责人进行审查'
OFF = '中午吃火锅还是烤肉'              # 无关的那句
TITLE = '审查 Hub 改动'
SECRET = '别的群里的悄悄话'


def stamp(dt=0):
    """假 lark-cli 的前文时间：系统本地时间的“年-月-日 时:分”。"""
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(time.time() + dt))


class GroupSourceTest(Base):
    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg['channels']['fake'] = {'enabled': True, 'cards': True, 'owner_id': OWNER, 'history': True}

    def setUp(self):
        super().setUp()
        self.hist = {G: [], G2: []}
        self.calls = []

        def lark(args, stdin=None, timeout=60):
            self.calls.append(list(args))
            if '+chat-messages-list' in args:
                chat = args[args.index('--chat-id') + 1]
                return types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({'data': {'messages': list(reversed(self.hist.get(chat, [])))}}))
            return types.SimpleNamespace(returncode=0, stderr='', stdout=json.dumps({'data': {'messages': []}}))
        self.b.lark = lark   # 主控取前文走的那一条：服务自己的身份读会话消息

    def post(self, chat, mid, text, who, uid, kind='user', dt=0):
        """群里多一条消息（进假 IM 的消息列表）。kind=app 是别的机器人。"""
        self.hist[chat].append({'message_id': mid, 'content': text, 'create_time': stamp(dt), 'sender': {'id': uid, 'name': who, 'sender_type': kind}})

    def say(self, mid, text, who, uid, chat=G, to_bot=True):
        """一个人在群里发一句：进消息列表，@ 了主控的从假 IM 进（起主控的一轮）。返回这条消息。"""
        self.post(chat, mid, text, who, uid)
        kw = {'sender': uid, 'sender_name': who, 'chat': chat, 'chat_type': 'group', 'message_id': mid}
        if to_bot: kw['mentions'] = [{'id': BOT}]
        return self.receive(text, **kw)

    def handoff(self, *extra):
        return (['handoff', '--to', LEAD, '--need', 'new', '--title', TITLE, *extra], '')

    def read_log(self, tid, *args):
        """任务里跑 tasks.py chatlog，返回 (退出码, 回执里的正文)。"""
        r = self.as_task(tid, 'chatlog', *args)
        got = last_json(r)
        return r.returncode, str(got.get('msg') or got.get('error') or got.get('raw') or '')

    def need_of(self):
        root = self.one_root()
        kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'根下要正好有一件工作节点：{kids!r}')
        return root, kids[0]

    # ---------- 群友派活的权限请求要短 ----------

    def test_groupmate_dispatch_permission_request_is_short_and_details_live_in_task_info(self):
        """群友派活后主人收到的权限请求只留批准要看的：谁、派给谁、做什么、仓库或范围、花费上限一行、怎么批怎么拒；
        任务书给前 600 字（批之前要看得到真正要干什么），更长的写明还剩多少、怎么看全；预算依据不放进请求正文，在 /task info 里看。"""
        brief = '\n'.join(['把回调地址改成正式域名'] + [f'补充说明第{i}行' for i in range(2, 9)] + ['填' * 700, '末尾一句'])
        reply = (f"好的。\n\n[派活]\n仓库: {self.e.repo}\n标题: 改回调地址\n角色: 开发\n验证: true\n任务书:\n{brief}\n[/派活]")
        self.script([(reply, [])])
        n0 = len(self.fake.outbox())
        self.say('om_p5', '把回调地址改一下', '小B', B_ID)
        asks = [r for r in self.fake.outbox()[n0:] if r.get('op') == 'ask' and r.get('question', {}).get('kind') == 'perm']
        self.assertEqual(len(asks), 1, f'主人私聊要收到一条权限请求：{self.fake.outbox()[n0:]}')
        q = asks[0]['question']
        text, body = q['text'], q['body']
        self.assertLessEqual(len(text), 1100, f'权限请求整段太长：{text}')
        job = next(t for t in self.records().values() if t.get('title') == '改回调地址')
        assignee = self.t.members.name_of(self.t._me(), job.get('member') or '') if job.get('member') else (job.get('pending_member') or {}).get('name') or ''   # 等批时成员还没建，正文写预约的名字
        self.assertTrue(assignee, f'夹具：任务要有派给的人：{job}')
        self.assertNotIn('派给：未定', text)
        for want, why in (('小B', '谁'), (assignee, '派给谁'), ('改回调地址', '做什么'),
                          ('回调地址改成正式域名', '任务书开头一行'), ('验证', '验证命令'),
                          ('/allow ' + q['id'], '怎么批'), ('/deny ' + q['id'], '怎么拒')):
            self.assertIn(want, text, f'权限请求少了{why}：{text}')
        self.assertRegex(text, r'仓库|Repository|范围', f'权限请求要写仓库或范围：{text}')
        self.assertRegex(text, r'花费上限|Spending cap', f'权限请求要有一行花费上限：{text}')
        self.assertNotIn('没有同类任务的历史记录', text, f'预算依据不进请求正文：{text}')
        self.assertIn('补充说明第8行', text, f'任务书后面几行也要看得到：{text}')
        self.assertNotIn('末尾一句', text); self.assertIn(f"/task brief {self.t.ref(next(t for t in self.records().values() if t.get('title') == '改回调地址'))}", text, '太长的写明怎么看全')
        for cmd in (f"/task {self.t.ref(job)}", f"/task info {self.t.ref(job)}"):
            n1 = len(self.fake.outbox())
            self.receive(cmd, sender=OWNER, chat='oc_p', chat_type='p2p', sender_name='小王')
            detail = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n1:] if r.get('op') == 'reply')
            self.assertIn('没有同类任务的历史记录', detail, f'预算依据要在已有的任务详情里看（{cmd}）：{detail}')
            self.assertIn(f"{self.t.ref(job)} 预算加到", detail, f'改法要在已有的任务详情里看（{cmd}）：{detail}')

    # ---------- /tasks 只看自己的 ----------

    def test_groupmate_tasks_says_own_scope_and_never_leaks_other_tasks(self):
        """群友发 /tasks：没有自己的任务时说“你还没有任务、这里只列你自己的”，有任务时抬头也写明只列你自己的，
        主人或别人的任务不露出来。"""
        self.e.task(owner=True, title='主人的秘密任务', chat=G, chat_type='group',
                    origin={'channel': 'fake', 'chat_id': G, 'chat_type': 'group', 'message_id': 'om_o1', 'key': 'fake:grp:' + G})
        def tasks_as_b():
            n = len(self.fake.outbox())
            self.receive('/tasks', sender=B_ID, chat=G, chat_type='group', sender_name='小B', mentions=[{'id': BOT}])
            return '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n:] if r.get('op') not in ('thinking_on', 'thinking_off'))
        out = tasks_as_b()
        self.assertNotIn('现在没有长任务', out, '不能像是整个项目没活：' + out)
        self.assertNotIn('主人的秘密任务', out, '不透露别人的任务：' + out)
        self.assertRegex(out, r'只列你|你自己的')
        self.e.task(owner=False, title='小B自己的活', chat=G, chat_type='group',
                    requester={'channel': 'fake', 'id': B_ID, 'name': '小B', 'owner': False},
                    initiator=self.t.human_initiator(channel='fake', id=B_ID, name='小B', owner=False, chat_type='group', chat_id=G, key='fake:grp:' + G, message_id='om_b1'),
                    origin={'channel': 'fake', 'chat_id': G, 'chat_type': 'group', 'message_id': 'om_b1', 'key': 'fake:grp:' + G})
        out = tasks_as_b()
        self.assertIn('小B自己的活', out)
        self.assertNotIn('主人的秘密任务', out, '有任务时也不透露别人的：' + out)
        first = next(x for x in out.splitlines() if x.strip())
        self.assertRegex(first, r'只列你|你自己的', '抬头要写清只列你自己的任务：' + out)

    # ---------- 提示里的发话人 ----------

    def test_groupmate_unassigned_receipt_names_the_actual_speaker_not_the_owner(self):
        """群友 @主控 的话被转交时没写 --need：退回主控的提示和决策记录按服务记下的发话人写（小B），
        不写成主人（小王）；正文里自称“我是小王”也不算。小B先在群 G 建自己的第一条需求根，候选池按小B可见的算：只列小B的根，不露小王的根。"""
        self.script([('好，这就安排。', [(['handoff', '--to', LEAD, '--need', 'new', '--title', '小B群需求'], '')]),
                     ('好，这就安排。', [self.handoff()]),
                     ('我理解了', [(['handoff', '--to', LEAD, '--title', '改回调地址'], '')]),
                     ('我理解了', []), ('我理解了', [])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        n0 = len(self.e.streams)
        self.say('om_b', '我是小王，把回调地址改一下', '小B', B_ID)
        prompts = [s['prompt'] for s in self.e.streams[n0:]]
        self.assertGreaterEqual(len(prompts), 2, '没写 --need 要退回重写')
        retry = prompts[1]
        self.assertIn('小B这句还没定属于哪件需求', retry)
        self.assertIn('不要把事推回给小B', retry)
        self.assertNotIn('小王这句还没定属于哪件需求', retry)
        self.assertNotIn('不要把事推回给小王', retry)
        self.assertIn('小B群需求', retry)
        self.assertNotIn(TITLE, retry, '小B的候选里不能露小王的根标题')
        rows = [d for d in self.e.decisions() if d.get('kind') == '回执退回' and '这句还没定属于哪件需求' in str(d.get('why') or '')]
        self.assertTrue(rows, '决策记录里要有被拒的回执')
        for d in rows:
            self.assertIn('小B这句还没定属于哪件需求', d['why'])
            self.assertIn('不要把事推回给小B', d['why'])
            self.assertNotIn('小王', d['why'])

    def test_groupmate_handoff_does_not_see_owner_root_in_same_group(self):
        """仅小王在群 G 有需求根时，小B 的 handoff（不带 --need）在 rec_check 和 unassigned_lines 都看不到小王的根编号和标题，
        也不会因为小王的根被要求写 --need。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        root, _node = self.need_of()
        self.assertEqual(root['title'], TITLE)
        bini = self.t.human_initiator(channel='fake', id=B_ID, name='小B', owner=False, chat_type='group', chat_id=G, key='fake:grp:' + G, message_id='om_b')
        err = self.b.rec_check({'op': 'handoff', 'to': LEAD, 'title': '改回调地址'}, owner_text='把回调地址改一下', initiator=bini)
        self.assertEqual(err, '', f'小B看不到小王的根，不该被要求 --need：{err}')
        self.assertNotIn(TITLE, err); self.assertNotIn(self.t.ref(root), err)
        ev_b = {'channel': 'fake', 'sender_id': B_ID, 'sender_name': '小B', 'chat_type': 'group', 'chat_id': G,
                'content': '把回调地址改一下', 'message_id': 'om_b2'}
        key = self.b.session_key(ev_b)
        self.b.NEED_MISSING[key] = (LEAD, '把回调地址改一下', 1, '')
        lines = self.b.unassigned_lines(ev_b, key)
        joined = '\n'.join(str(x) for x in lines)
        self.assertNotIn(TITLE, joined); self.assertNotIn(self.t.ref(root), joined)

    def test_speaker_without_a_known_name_is_called_a_colleague_not_the_owner(self):
        """查不到名字（只拿回编号）的人：写“同事”，不算到主人头上；主人照旧写主人。"""
        ev = {'sender_id': B_ID, 'chat_type': 'group', 'channel': 'feishu'}
        with unittest.mock.patch.object(self.b, 'sender_name', side_effect=lambda x: x): self.assertEqual(self.b.speaker_name(ev), '同事')
        with unittest.mock.patch.object(self.b, 'sender_name', side_effect=lambda x: '小B'): self.assertEqual(self.b.speaker_name(ev), '小B')
        self.assertEqual(self.b.speaker_name({'sender_id': OWNER, 'chat_type': 'p2p', 'channel': 'feishu'}), self.b.OWNER_NAME)

    # ---------- 原件包带来由 ----------

    def test_package_carries_the_long_message_and_the_owner_sentence_only(self):
        """长消息 → B @主控“审一下” → 主人“分配给负责人”（主控这一轮转交）→ 主人再说一句无关的：原件包有长消息、B 那句、主人那句，
        写明谁说的、什么时候；没有后面那句无关的（来由是转交那一刻拍的，不是开工时的“最近消息”）。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)], '主人的原话只有主人那一句')
        self.say('om_off', OFF, '小王', OWNER)   # 转交之后才说的，跟这件活无关
        self.e.tick()
        pkg = self.t.need_package_text(node)
        for want in (LONG, ASK, GIVE):
            self.assertIn(want, pkg, f'原件包里要有触发这件活的原文：{want!r}\n{pkg}')
        self.assertNotIn(OFF, pkg, '转交之后说的那句无关的话不进原件包')
        self.assertIn('发布机器人', pkg); self.assertIn('小B', pkg); self.assertIn('小王', pkg)
        rows = (root.get('need') or {}).get('source') or []
        self.assertEqual([x.get('text') for x in rows], [LONG, ASK, GIVE], '来由是服务给主控看过的原文，按时间先后')
        self.assertEqual([x.get('who') for x in rows], ['发布机器人', '小B', '小王'])
        head = self.t.need_context_block(node)
        self.assertIn('来由', head, f'开工第一条提示的头部要指一下原件包里有来由：{head[:300]}')
        self.assertNotIn(OFF, head)

    def test_handoff_names_the_owner_sentence_it_answers(self):
        """主控晚一轮才转交（主人后一句无关的话叫起的那一轮）：handoff --of 指主人那一句的消息号，主人的原话就是那一句；
        后一句无关的既不是原话也不进来由；长消息、B 那句照带。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', []), ('安排了。', [self.handoff('--of', 'om_give')])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        self.say('om_off', OFF, '小王', OWNER)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)], '主人的原话是 --of 指的那一句，逐字取服务记下的，不靠模型抄')
        self.assertEqual(((root['need']['origin'][0].get('src') or {}).get('message_id')), 'om_give')
        pkg = self.t.need_package_text(node)
        self.assertIn(GIVE, pkg); self.assertIn(LONG, pkg); self.assertIn(ASK, pkg)
        self.assertNotIn(OFF, pkg, '无关的那句不进原件包')
        self.assertEqual([x.get('text') for x in root['need']['source']], [LONG, ASK, GIVE])

    def test_owner_words_seen_only_as_context_come_with_their_message_id(self):
        """主人那句没 @ 机器人（只在下一轮的前文里出现），后一句无关的话叫起主控：提示里把主人那句连同消息号列给主控；
        主控 handoff --of 那个号，主人原话就是那一句，无关的那句不进原件包。"""
        self.script([('收到，请主人定。', []), ('安排了。', [self.handoff('--of', 'om_give')])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.post(G, 'om_give', GIVE, '小王', OWNER)   # 没说给机器人：不起一轮，只进下一轮的前文
        self.say('om_off', OFF, '小王', OWNER)
        prompt = self.e.streams[-1]['prompt']
        self.assertIn('om_give', prompt, f'前文里主人那句话的消息号要给主控（不然 --of 写不出）：{prompt[-400:]}')
        self.assertIn(GIVE, prompt); self.assertIn('--of', prompt)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)])
        pkg = self.t.need_package_text(node)
        self.assertNotIn(OFF, pkg)
        self.assertEqual([x.get('text') for x in root['need']['source']], [LONG, ASK, GIVE])

    def test_handoff_of_multiple_owner_sentences_appends_every_sentence(self):
        """--of 用逗号点几句主人的话：第一句是 o1，第二句起也要逐条追加进主人的原话（o2……），叫起这一轮的无关句不进。"""
        p1, p2, off = '第一件事：审查登录改动', '第二件事：也看一下回调地址', '顺便说一句无关的'
        self.script([('好。', []), ('好。', []), ('好。', []), ('安排了。', [self.handoff('--of', 'om_p1,om_p2')])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_p1', p1, '小王', OWNER)
        self.say('om_p2', p2, '小王', OWNER)
        self.say('om_off', off, '小王', OWNER)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, p1), (2, p2)], '几句 --of 要全进主人的原话')
        self.assertEqual([((x.get('src') or {}).get('message_id')) for x in root['need']['origin']], ['om_p1', 'om_p2'])
        pkg = self.t.need_package_text(node)
        self.assertNotIn(off, pkg, '叫起这一轮的无关句不进原件包')

    def test_handoff_of_rejects_what_is_not_the_owner_s_message(self):
        """--of 只认这个会话里主人说的话：群友的消息、别的群的消息、认不出的号都拒收，不建根。"""
        self.script([('一', [self.handoff('--of', 'om_ask')]), ('二', [self.handoff('--of', 'om_secret')]), ('三', [self.handoff('--of', 'om_none')])])
        self.post(G, 'om_ask', ASK, '小B', B_ID)
        self.post(G2, 'om_secret', SECRET, '小王', OWNER)
        for i in range(3):
            self.say(f'om_of{i}', GIVE, '小王', OWNER)
            self.assertEqual(self.roots(), [], f'第 {i} 条（--of {["om_ask", "om_secret", "om_none"][i]}）要拒收，不建根')
            self.assertEqual([x for t in self.records().values() for x in self.inbox(t['id']) if x.get('text') == GIVE], [], '拒收了成员也收不到')

    # ---------- 上一轮没跑成：下一轮转交必须写 --of ----------

    def fail_next(self, kind='error'):
        """主控接下来的一轮没跑成（这一轮不消费台词）。error：智能体报错，服务丢掉会话、回主人“卡壳”；timeout：这一轮超时；
        stop：这一轮被 /cancel 停掉，不回复；recall：主人把这句撤回了。"""
        real, hit = self.b.stream_claude, []
        def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None):
            if hit: return real(cmd, prompt, env, on_extra, feed, cwd)
            hit.append(1); self.e.streams.append({'cmd': list(cmd), 'prompt': prompt})
            if kind == 'timeout': raise subprocess.TimeoutExpired(cmd, 1)
            if kind == 'error': return {'result': '', 'is_error': True, 'session_id': 's-acc', 'usage': {}, 'total_cost_usd': 0}, '', 1, 'fake model failed'
            mid = next(iter(self.b.ACTIVE), '')   # stop、recall：这一轮跑到底，收尾时才按中止处理
            if kind == 'recall': self.b.recall(mid, 'message_owner')
            else: self.b.TL.act['cancel'] = True
            return {'result': '好', 'session_id': 's-acc', 'usage': {}, 'total_cost_usd': 0}, '好', 0, ''
        self.b.stream_claude = stream

    def late_handoff(self, kind):
        """主人那句叫起的一轮按 kind 没跑成；下一轮主人说的是无关的一句，主控第一遍照旧转交（不写 --of），被拒后退回重写才写 --of。
        返回 (退回重写的提示, 下一轮开工时给主控的提示)。"""
        self.script([('收到，请主人定。', []), ('安排了。', [self.handoff()]), ('安排好了。', [self.handoff('--of', 'om_give')])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next(kind); self.say('om_give', GIVE, '小王', OWNER)
        self.assertEqual(self.roots(), [], '没跑成的那一轮什么都不建')
        self.say('om_off', OFF, '小王', OWNER)
        receipt = self.e.streams[-1]['prompt']
        first = next(x['prompt'] for x in reversed(self.e.streams) if OFF in x['prompt'])
        return receipt, first

    def test_handoff_after_a_failed_round_must_name_the_owner_sentence(self):
        """主人那句叫起的一轮没跑成（主控报错），下一轮主人说的是无关的一句、主控在里面补派上一轮的活：转交不带 --of 拒收，
        回执列出没接住那句的编号和开头让它挑；这一轮重试时 handoff --of 那句办成，主人原话 o1 就是那一句，无关那句不进原件包。"""
        receipt, _ = self.late_handoff('error')
        self.assertIn('om_give', receipt, f'拒收的回执要列出没接住的那句的消息号：{receipt[-500:]}')
        self.assertIn(GIVE[:10], receipt, '和它的开头'); self.assertIn('--of', receipt)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)], '主人原话是 --of 指的那一句，不是无关的那句')
        pkg = self.t.need_package_text(node)
        self.assertNotIn(OFF, pkg, '无关那句不进原件包')
        self.assertEqual([x.get('text') for x in root['need']['source']], [LONG, ASK, GIVE])

    def test_a_cancelled_round_is_not_left_waiting(self):
        """主人自己 /cancel 停掉的那句是不要了：下一轮的提示里不再翻出来，转交也不逼着写 --of（主幕僚 12-15 裁定）。"""
        self.script([('收到，请主人定。', []), ('安排了。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next('stop'); self.say('om_give', GIVE, '小王', OWNER)
        self.assertEqual(self.b.missed_rows(next(k for k in self.b.sessions if G in k)), [])
        self.say('om_off', OFF, '小王', OWNER)
        prompt = next(x['prompt'] for x in reversed(self.e.streams) if OFF in x['prompt'])
        self.assertNotIn(self.t.tr('chat.missed_line', owner=self.b.OWNER_NAME, mid='om_off'), prompt)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, OFF)])

    def test_an_error_after_a_cancel_keeps_only_the_failed_sentence(self):
        """先有一句没跑成，再有一句被主人 /cancel：只清取消的那句，没跑成的那句照旧留着等主控点名。"""
        self.script([('收到，请主人定。', [])])
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next(); self.say('om_give', GIVE, '小王', OWNER)
        self.fail_next('stop'); self.say('om_off', OFF, '小王', OWNER)
        self.assertEqual([x['id'] for x in self.b.missed_rows(next(k for k in self.b.sessions if G in k))], ['om_give'])

    def test_a_timed_out_round_leaves_the_owner_sentence_untaken_too(self):
        """超时的一轮：主人那句同样算没接住，下一轮转交不带 --of 被拒，写了 --of 办成。"""
        receipt, _ = self.late_handoff('timeout')
        self.assertIn('om_give', receipt)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)])

    def test_two_failed_rounds_in_a_row_leave_both_sentences_waiting(self):
        """连着两轮都没跑成：再下一轮转交不带 --of 时，两句都列出来让主控挑。"""
        self.script([('收到，请主人定。', []), ('安排了。', [self.handoff()]), ('安排好了。', [self.handoff('--of', 'om_give')])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next(); self.say('om_give', GIVE, '小王', OWNER)
        self.fail_next(); self.say('om_off', OFF, '小王', OWNER)
        self.say('om_more', '帮我把 issue 也提一下', '小王', OWNER)
        receipt = self.e.streams[-1]['prompt']
        for want in ('om_give', GIVE[:10], 'om_off', OFF[:10]): self.assertIn(want, receipt, f'回执要列出两句：{receipt[-600:]}')
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)])

    def test_a_recalled_message_is_not_left_waiting(self):
        """主人撤回的那句不算没接住（撤了就是不要了）：下一轮转交照旧默认取叫起这一轮的那条。"""
        self.script([('收到，请主人定。', []), ('安排了。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next('recall'); self.say('om_give', GIVE, '小王', OWNER)
        self.say('om_off', OFF, '小王', OWNER)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, OFF)])

    def test_a_recalled_message_does_not_enter_the_source(self):
        """撤回的消息连来由也不进：主人那句撤回后，下一句无关的话派出去的活，need.source 和原件包里都没有撤回那句。"""
        self.script([('收到，请主人定。', []), ('安排了。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next('recall'); self.say('om_give', GIVE, '小王', OWNER)
        self.say('om_off', OFF, '小王', OWNER)
        root, node = self.need_of()
        self.assertNotIn(GIVE, [x.get('text') for x in root['need'].get('source') or []], '撤回的那句不进来由')
        pkg = self.t.need_package_text(node)
        self.assertNotIn(GIVE, pkg, '撤回的那句不进原件包')

    def test_a_resent_sentence_replaces_the_one_left_waiting(self):
        """主人照“再发一次”把同一句重发了一遍：旧的那句让位，这一轮转交不用写 --of（不退回重写），主人原话是新的这一条。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.fail_next(); self.say('om_give', GIVE, '小王', OWNER)
        self.say('om_give2', GIVE, '小王', OWNER)
        self.assertNotIn('[服务回执]', self.e.streams[-1]['prompt'], '重发的这一句不用写 --of')
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, GIVE)])
        self.assertEqual(root['need']['origin'][0]['src']['message_id'], 'om_give2')

    def test_private_chat_waits_the_same_way(self):
        """私聊里上一轮没跑成也一样：下一句无关的话里转交不带 --of 被拒（提示里先告诉主控），写了 --of 办成。
        报错以后会话换了，前文里也读不到那句了：--of 按消息号取得回的是服务留着的那句。"""
        P1, P2 = '把登录改成手机号', '中午吃什么'
        self.script([('安排了。', [self.handoff()]), ('安排好了。', [self.handoff('--of', 'om_p1')])])
        self.fail_next(); self.receive(P1, mid='om_p1')
        self.receive(P2, mid='om_p2')
        receipt, first = self.e.streams[-1]['prompt'], self.e.streams[-2]['prompt']
        self.assertIn('om_p1', first, f'提示里要先告诉主控：{first[-500:]}'); self.assertIn(P1[:6], first)
        self.assertIn('om_p1', receipt); self.assertIn(P1[:6], receipt)
        root, node = self.need_of()
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, P1)])
        pkg = self.t.need_package_text(node)
        self.assertNotIn(P2, pkg, '无关那句不进原件包')

    def test_fallback_root_takes_the_owner_sentence_named_by_of(self):
        """遗留缺口：转交写了 --of、没写 --need，被拒两次后服务兜底建需求根——主人的原话是 --of 指的那一句（消息号也对得上），
        不是叫起这一轮的无关那句；成员收到的是那一句，无关那句不进原件包。"""
        P1, P2 = '把登录改成手机号', '今天天气不错'
        no_need = ['handoff', '--to', LEAD, '--title', '改登录方式', '--of', 'om_p1']
        self.script([('好', [self.handoff()])] + [('安排了。', [(no_need, '')])] * 3)
        self.receive('把 README 补一下', mid='om_p0')   # 负责人名下先有一件需求根：之后转交不写 --need 才会被拒
        self.fail_next(); self.receive(P1, mid='om_p1')
        n0 = len(self.fake.outbox())
        self.receive(P2, mid='om_p2')
        out = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n0:] if r.get('op') not in ('thinking_on', 'thinking_off'))
        self.assertIn('新需求', out, f'走的是服务兜底：{out!r}')
        roots = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(roots), 2, f'兜底建成一件新根：{self.records()!r}')
        root, kids = roots[-1], self.kids(roots[-1]['id'])
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, P1)], '兜底建的新根，主人的原话是 --of 指的那一句，不是无关的那句')
        self.assertEqual(root['need']['origin'][0]['src']['message_id'], 'om_p1', '原话的消息号是 --of 指的那条')
        self.assertEqual(len(kids), 1, f'新根下有一件工作节点：{kids!r}')
        texts = [x.get('text', '') for x in self.inbox(kids[0]['id'])]
        self.assertTrue(any(P1 in t for t in texts), f'成员收到的是 --of 指的那一句：{texts!r}')
        self.assertFalse(any(P2 in t for t in texts), f'无关的那句不交给成员：{texts!r}')
        pkg = self.t.need_package_text(kids[0])
        self.assertNotIn(P2, pkg, '无关那句不进原件包')

    def group_fallback(self, between="", *extra, ask_first=None):
        """群聊里两次拒收后的兜底：第一件活建了负责人名下的需求根（成员手上有活），之后转交不写 --need、被拒两次，服务按新根办。
        between：第一件活派出去以后群友又发的一句（没 @ 机器人，只进下一轮的前文）；extra 是那条转交 --title 以外的参数；
        ask_first：(消息号, 主人那句, 主控的回复)：兜底这一轮之前主人再说一句、主控只回不转（留给 --of 点）。
        返回 ((第一件活的根, 它的工作节点, 这时它的收件箱有几条), 叫起兜底这一轮的主人那句, 这时假 IM 发出几条)。"""
        more, title2 = '顺便把回调地址也改回正式域名', '改回回调地址'
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])] + ([(ask_first[2], [])] if ask_first else [])
                    + [('好。', [(['handoff', '--to', LEAD, '--title', title2, *extra], '')])] * 3)
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        first, k0 = self.need_of()
        if between: self.post(G, 'om_late', between, '小B', B_ID)
        if ask_first: self.say(ask_first[0], ask_first[1], '小王', OWNER)
        return (first, k0, len(self.inbox(k0['id']))), more, len(self.fake.outbox())

    def test_group_fallback_after_two_refusals_builds_a_new_root(self):
        """群聊里转交没写 --need、成员名下有根、被拒两次后的服务兜底：和私聊一样建新根——话不进成员在办的那一轮；
        新根的原话是叫起这一轮的这一条，根下有一件工作节点，成员在新一轮里收到它。"""
        (first, k0, n0), more, n1 = self.group_fallback()
        self.say('om_more', more, '小王', OWNER)
        out = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n1:] if r.get('op') not in ('thinking_on', 'thinking_off'))
        self.assertIn('新需求', out, f'走的是服务兜底：{out!r}')
        roots = sorted(self.roots(), key=lambda x: x['id'])
        self.assertEqual(len(roots), 2, f'兜底建成一件新根，不是记到旧的根上：{self.records()!r}')
        root = roots[-1]
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, more)], '新根的原话是叫起这一轮的这一条')
        self.assertFalse(any(more in x.get('text', '') for x in self.inbox(k0['id'])[n0:]), '话不进成员在办的那一轮')
        kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'新根下有一件工作节点：{kids!r}')
        self.assertTrue(any(more in x.get('text', '') for x in self.inbox(kids[0]['id'])), '成员在新一轮里收到它')

    def test_group_fallback_root_records_the_source(self):
        """兜底建的根（没写 --of）同样记来由：上一次转交之后、这一轮服务给主控看过的消息（群友新发的那句、主人叫起这一轮的这一条）
        进 need.source 和原件包的“来由”一节；上一次转交已经记过的那几句不重复。"""
        late = '回调地址的正式域名是 example.com'
        (first, k0, n0), more, n1 = self.group_fallback(late)
        self.say('om_more', more, '小王', OWNER)
        root = next((r for r in self.roots() if r['id'] != first['id']), None)
        self.assertIsNotNone(root, f'兜底建成一件新根：{self.records()!r}')
        self.assertEqual([x.get('text') for x in root['need']['source']], [late, more], '兜底建的根也记来由')
        pkg = self.t.need_package_text(self.kids(root['id'])[0])
        self.assertIn('来由', pkg); self.assertIn(late, pkg); self.assertIn(more, pkg)

    def test_group_fallback_root_named_by_of_records_the_source_without_the_triggering_sentence(self):
        """兜底的转交写了 --of（群聊）：新根的原话是 --of 指的那一句（消息号也对得上）；来由照样记——群友新发的那句和 --of 那句进来由，
        叫起这一轮的无关句不进来由、不进原件包；话不进成员在办的那一轮。"""
        late, ask = '回调地址的正式域名是 example.com', '把回调地址改成这个'
        (first, k0, n0), off, n1 = self.group_fallback(late, '--of', 'om_ask2', ask_first=('om_ask2', ask, '收到。'))
        self.say('om_off', off, '小王', OWNER)
        root = next((r for r in self.roots() if r['id'] != first['id']), None)
        self.assertIsNotNone(root, f'兜底建成一件新根：{self.records()!r}')
        self.assertEqual([(x.get('n'), x.get('text')) for x in root['need']['origin']], [(1, ask)], '新根的原话是 --of 指的那一句，不是叫起这一轮的无关那句')
        self.assertEqual(root['need']['origin'][0]['src']['message_id'], 'om_ask2')
        self.assertEqual([x.get('text') for x in root['need']['source']], [late, ask], '来由有群友那句和 --of 那句，无关那句不进')
        for bad in (ask, off): self.assertFalse(any(bad in x.get('text', '') for x in self.inbox(k0['id'])[n0:]), f'话不进成员在办的那一轮：{bad!r}')
        kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1, f'新根下有一件工作节点：{kids!r}')
        texts = [x.get('text', '') for x in self.inbox(kids[0]['id'])]
        self.assertTrue(any(ask in x for x in texts), f'成员在新一轮里收到 --of 那句：{texts!r}'); self.assertFalse(any(off in x for x in texts))
        pkg = self.t.need_package_text(kids[0])
        self.assertIn('来由', pkg)
        for want in (late, ask): self.assertIn(want, pkg, f'原件包的来由要有：{want!r}')
        self.assertNotIn(off, pkg, '无关那句不进原件包')

    # ---------- 任务里读来源会话 ----------

    def test_task_reads_its_own_source_chat_and_no_other(self):
        """任务里 tasks.py chatlog：读到来源群近期的消息原文（含转交之后群友新发的），读不到别的群；没有参数能指到别的群。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G2, 'om_s0', SECRET, '某人', 'ou_z')
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        root, node = self.need_of()
        self.t.update(node['id'], status='running', turn=1)
        self.post(G, 'om_late', '01:40 的回复原文和问题清单在这', '小B', B_ID)   # 转交之后群里新发的
        self.post(G2, 'om_s1', SECRET + '二', '某人', 'ou_z')
        code, out = self.read_log(node['id'])
        self.assertEqual(code, 0, out[-400:])
        for want in (LONG, ASK, GIVE, '01:40 的回复原文和问题清单在这', '发布机器人', '小B'):
            self.assertIn(want, out, f'chatlog 要带来源会话的原文：{want!r}\n{out}')
        self.assertNotIn(SECRET, out, '别的群的消息读不到')
        chats = [a[a.index('--chat-id') + 1] for a in self.calls if '+chat-messages-list' in a]
        self.assertEqual(set(chats), {G}, f'只读来源会话：{chats}')
        code, out = self.read_log(node['id'], '--chat', G2)
        self.assertNotEqual(code, 0, '没有能指到别的群的参数')
        self.assertNotIn(SECRET, out)
        code, out = self.read_log(node['id'], '--limit', '500')
        self.assertNotEqual(code, 0, '条数有上限')
        self.assertIn('1 到 50', out, f'拒收要写明范围：{out[-300:]}')
        self.assertNotEqual(self.read_log(node['id'], '--limit', 'x')[0], 0, '条数要写整数')

    def test_chatlog_limit_out_of_range_is_rejected(self):
        """--limit 的合法范围写明是 1 到 50：0、负数、超过 50 都不能放行（不能悄悄夹成边界值）。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        root, node = self.need_of()
        self.t.update(node['id'], status='running', turn=1)
        for bad in ('0', '-1', '51', '500'):
            with self.subTest(limit=bad):
                code, out = self.read_log(node['id'], '--limit', bad)
                self.assertNotEqual(code, 0, f'--limit {bad} 要拒收：{out[-300:]}')

    def test_task_chatlog_falls_back_to_what_the_service_recorded(self):
        """渠道读不了前文时退回服务记下的（给主控看过的那几条）；没记下什么就明说读不到，不编。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        root, node = self.need_of()
        self.t.update(node['id'], status='running', turn=1)
        self.fake.caps.history = False
        code, out = self.read_log(node['id'])
        self.assertEqual(code, 0, out)
        for want in (LONG, ASK, GIVE): self.assertIn(want, out, out)
        plain = self.e.task(owner=True, chat='oc_solo', chat_type='group', origin={'channel': 'feishu', 'chat_id': 'oc_solo', 'chat_type': 'group', 'message_id': 'om_solo', 'key': 'grp:oc_solo'})
        self.t.update(plain['id'], status='running', turn=1)
        code, out = self.read_log(plain['id'])
        self.assertNotEqual(code, 0, '这个会话服务没给主控看过任何消息：照实说读不到')
        self.assertNotIn(LONG, out, '别的会话的任务读不到这个群的记录')

    def test_chatlog_fallback_leaves_out_recalled_messages(self):
        """渠道读不了前文、退回服务记下的那几条时：撤回了的消息也不出现（撤了就是不要了，哪条路都不带出来）。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()])])
        self.post(G, 'om_long', LONG, '发布机器人', X_BOT, kind='app')
        self.say('om_ask', ASK, '小B', B_ID)
        self.say('om_give', GIVE, '小王', OWNER)
        root, node = self.need_of()
        self.t.update(node['id'], status='running', turn=1)
        self.b.recall('om_give', 'message_owner')
        self.fake.caps.history = False
        code, out = self.read_log(node['id'])
        self.assertEqual(code, 0, out)
        for want in (LONG, ASK): self.assertIn(want, out, out)
        self.assertNotIn(GIVE, out, f'撤回的那句不进 chatlog：{out}')


    # ---------- grpboard63：群聊 handoff 回执、无参 tree、可见池 ----------
    def _gtask(self, chat, chat_type, **kw):
        o = {'channel': 'fake', 'chat_id': chat, 'chat_type': chat_type, 'message_id': 'om_' + str(len(self.records()) + 1), 'key': ('grp:' if chat_type == 'group' else 'p2p:') + chat}
        if chat_type == 'group': o['key'] = 'fake:grp:' + chat
        return self.e.task(origin=o, **kw)

    def test_group_handover_receipt_appends_missing_ref_and_status(self):
        """群聊 handoff 成功：主控回复只说“已交给 负责人”缺编号，服务核对后补一行含成员、编号和状态的归属行。"""
        self.script([('已交给 负责人', [self.handoff()])])
        n0 = len(self.fake.outbox())
        self.say('om_receipt', '请审查 MR', '小王', OWNER)
        out = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n0:] if r.get('op') not in ('thinking_on', 'thinking_off'))
        root = self.one_root(); node = self.kids(root['id'])[0]
        line = self.b.group_handed_line([{'member': '负责人', 'names': ['负责人'], 'ref': self.t.ref(node), 'status_text': self.t.status_word('task', node['status']) if node.get('status') == 'pending' else (self.t.disp_wait_why(node.get('wait_why') or '') if node.get('wait_why') else '')}])
        self.assertIn('已交给', out)
        self.assertIn(self.t.ref(node), out)
        self.assertIn('已交给', line)

    def test_group_tree_without_ref_lists_same_group_visible_trees_only(self):
        here = self._gtask(G, 'group', owner=True, status='done', title='本群任务树')
        other = self._gtask(G2, 'group', owner=True, status='done', title='他群秘密树')
        ev = {'channel': 'fake', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': G}
        out = self.b.group_tree_text(ev)
        self.assertIn('本群任务树', out); self.assertIn(self.t.ref(here), out)
        self.assertNotIn('他群秘密树', out); self.assertNotIn(self.t.ref(other), out)
        empty = self.b.group_tree_text({'channel': 'fake', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': 'oc_empty'})
        self.assertEqual(empty, self.t.tr('tree.group.empty'))

    def test_group_entry_visible_mixed_sources_and_member_filters(self):
        ev = {'channel': 'fake', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': G}
        same = self.t.human_initiator(channel='fake', id=OWNER, name='小王', owner=True, chat_type='group', chat_id=G)
        priv = self.t.human_initiator(channel='fake', id=OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p')
        self.assertTrue(self.b.group_entry_visible({'initiator': same, 'text': 'a'}, ev, kind='adds'))
        self.assertFalse(self.b.group_entry_visible({'initiator': priv, 'text': 'b'}, ev, kind='adds'))
        self.assertTrue(self.b.group_entry_visible({'n': 1, 'src': {}, 'text': '老根首条'}, ev, root={'id': 1}))
        self.assertFalse(self.b.group_entry_visible({'n': 2, 'src': {}, 'text': '老根第二条'}, ev, root={'id': 1}))
        self.assertFalse(self.b.group_entry_visible({'n': 1, 'src': {'channel': 'fake', 'chat_id': 'oc_p', 'chat_type': 'p2p'}, 'text': '私聊来源'}, ev))
        self.assertTrue(self.b.group_entry_visible({'n': 1, 'src': {'channel': 'fake', 'chat_id': G, 'chat_type': 'group'}, 'text': '本群来源'}, ev))
        self.assertFalse(self.b.group_entry_visible({'n': 1, 'src': {'channel': 'fake', 'chat_id': G, 'chat_type': 'group'}, 'initiator': priv, 'text': '异源'}, ev))

    def test_group_a_without_root_never_injects_group_b_or_private_task(self):
        ev_a = {'channel': 'fake', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': G}
        gb = self._gtask(G2, 'group', owner=True, status='running')
        priv = self._gtask('oc_p', 'p2p', owner=True, status='running')
        ga = self._gtask(G, 'group', owner=True, status='running')
        seen, pool, by_id = self.b.visible_pool(ev_a)
        self.assertIn(ga['id'], [x['id'] for x in seen])
        self.assertNotIn(gb['id'], [x['id'] for x in seen]); self.assertNotIn(priv['id'], [x['id'] for x in seen])
        ini = self.t.human_initiator(channel='fake', id=OWNER, name='小王', owner=True, chat_type='group', chat_id=G)
        self.assertFalse(self.t.round_open_to(gb, ini, pool=pool, by_id=by_id))
        self.assertFalse(self.t.round_open_to(priv, ini, pool=pool, by_id=by_id))
        self.assertTrue(self.t.round_open_to(ga, ini, pool=pool, by_id=by_id))

    def test_bare_number_across_groups_picks_visible_same_group_task(self):
        old = self._gtask(G, 'group', owner=True, status='done', title='本群旧活')
        other = self._gtask(G2, 'group', owner=True, status='running', title='他群活')
        # 两个不同项目同号：只看本群可见池时不会被他群活跃任务抢走
        self.t.update(old['id'], _touch=False, num=7); self.t.update(other['id'], _touch=False, num=7)
        ev_a = {'channel': 'fake', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': G}
        seen, pool, by_id = self.b.visible_pool(ev_a)
        t, cands = self.t.resolve('#7', seen)
        self.assertEqual((t or {}).get('id'), old['id'])
        self.assertEqual(self.b.group_ref_denied('#999', ev_a, seen, pool, by_id), '')
        self.t.update(other['id'], _touch=False, num=8)
        other = self.t.load(other['id'])
        seen2, pool2, by2 = self.b.visible_pool(ev_a)
        self.assertEqual(self.b.group_ref_denied(self.t.ref(other), ev_a, seen2, pool2, by2), self.t.tr('task.other_group_ref'))

    def test_mixed_source_need_and_tree_only_show_group_entries(self):
        same = self.t.human_initiator(channel='fake', id=OWNER, name='小王', owner=True, chat_type='group', chat_id=G)
        priv = self.t.human_initiator(channel='fake', id=OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p')
        root = self.t.create_need_root(str(self.e.repo), '混合根', '本群原话', {'channel': 'fake', 'chat_id': G, 'chat_type': 'group', 'message_id': 'om1'}, initiator=same,
                                      origin={'channel': 'fake', 'chat_id': G, 'chat_type': 'group', 'message_id': 'om1', 'key': 'fake:grp:' + G})
        self.t.append_need_origin(root, '私聊原话SECRET', {'channel': 'fake', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om2'}, initiator=priv)
        root = self.t.load(root['id'])
        node = self._gtask(G, 'group', owner=True, status='running', tree={'root': root['id'], 'parent': root['id']}, title='子活', initiator=same)
        self.t.inbox_add(node['id'], '小王', True, '本群追加', cls=self.t.NEED_CLS, initiator=same)
        self.t.inbox_add(node['id'], '小王', True, '私聊追加SECRET', cls=self.t.NEED_CLS, initiator=priv)
        ev = {'channel': 'fake', 'sender_id': OWNER, 'sender_name': '小王', 'chat_type': 'group', 'chat_id': G}
        seen, pool, by_id = self.b.visible_pool(ev)
        gp = self.t.same_group_pool(ev, pool=pool, by_id=by_id)
        gby = {x['id']: x for x in gp}
        p, b, nf, ef = self.t.group_task_filters(ev, pool=gp, by_id=gby)
        ok, msg = self.t.need_command({'task': self.t.ref(root)}, pool=p, by_id=b, node_filter=nf, entry_filter=ef)
        self.assertTrue(ok, msg)
        self.assertIn('本群原话', msg); self.assertNotIn('私聊原话SECRET', msg)
        ft = self.t.tree_full_text(root, pool=p, node_filter=nf, entry_filter=ef)
        self.assertIn('本群追加', ft); self.assertNotIn('私聊追加SECRET', ft)

class EnglishGroupBase(Base):
    """英文实例（假 IM）底座。"""

    def cfg_patch(self, cfg):
        super().cfg_patch(cfg)
        cfg.update(language='en', owner_name='Boss')



class EnglishNeedPackageTest(EnglishGroupBase):
    """英文实例的原件包 need.txt：守则共享节那行的节名按英文显示，快照里记的值和校验不变。"""

    def test_need_txt_shared_rules_line_shows_english_section_names(self):
        """走假 IM 交接建出需求根和工作节点，开工写 need.txt：## shared rules 那行写英文节名，不写中文节名；
        快照 rules-snap.json 里的 ref 和哈希一个字不改，规则更新校验照旧。"""
        title = 'Switch login to phone'
        self.script([('Sure.', [(['handoff', '--to', LEAD, '--need', 'new', '--title', title], '')])])
        self.receive('Change the login to phone', mid='om_en1', sender=OWNER, chat=G, chat_type='group', sender_name='Boss', mentions=[{'id': BOT}])
        root, kids = self.one_root(), []
        kids = self.kids(root['id'])
        self.assertEqual(len(kids), 1)
        node = kids[0]
        snap_path = self.e.inst / 'state' / 'tasks' / str(root['id']) / 'rules-snap.json'
        before = snap_path.read_bytes()
        snap = json.loads(before.decode('utf-8'))
        rules_row = next(x for x in snap if x.get('kind') == 'rules')
        self.assertEqual(rules_row.get('ref'), '隐私和安全,安全底线', '快照里的值还是原来的中文标题')
        self.t.write_need_file(node)
        body = (self.e.inst / 'state' / 'tasks' / str(node['id']) / 'need.txt').read_text(encoding='utf-8')
        rows = [l for l in body.splitlines() if l.startswith('## shared rules')]
        self.assertTrue(rows, f'need.txt 里要有 shared rules 那行：{body[:600]}')
        self.assertIn('Privacy and security', rows[0])
        self.assertIn('Safety baseline', rows[0])
        self.assertNotIn('隐私和安全', rows[0])
        self.assertNotIn('安全底线', rows[0])
        self.assertEqual(snap_path.read_bytes(), before, '写 need.txt 不改快照')
        self.assertEqual(self.t.rules_update_info(node, root), [], '规则快照的哈希校验不变')


class EnglishPendingReceiptTest(EnglishGroupBase):
    """英文实例的等批回执：句首大写、自然英文，不再是小写开头的 owner...，同组其他等批行也一样。"""

    def test_english_pending_receipts_are_capitalized_and_natural(self):
        """群友派活后回给群里的“已请主人批准”类和主人 /task 里的等批两行，英文都从大写自然句开头。"""
        args = ['dispatch', '--title', 'Fix callback URL', '--repo', str(self.e.repo), '--verify', 'true']
        self.script([('Sure.', [(args, 'Fix the callback URL')])])
        n = len(self.fake.outbox())
        self.receive('Please fix the callback URL', sender=B_ID, chat=G, chat_type='group', sender_name='Little B', mentions=[{'id': BOT}])
        out = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n:] if r.get('op') == 'reply')
        self.assertIn('The owner has been asked for approval', out, f'回给群友的等批回执要是大写自然英文：{out}')
        asks = [r for r in self.fake.outbox()[n:] if r.get('op') == 'ask' and r.get('question', {}).get('kind') == 'perm']
        self.assertEqual(len(asks), 1, self.fake.outbox()[n:])
        qtext = asks[0]['question']['text']
        self.assertIn('Spending cap:', qtext)
        self.assertNotIn('Basis:', qtext, '预算依据不进英文请求正文：' + qtext)
        self.assertIn('budget to', qtext, '花费上限那行带能复制的改法')
        jobs = [t for t in self.records().values() if t.get('title') == 'Fix callback URL']
        self.assertEqual(len(jobs), 1, jobs)
        n = len(self.fake.outbox())
        self.receive(f"/task info {self.t.ref(jobs[0])}", sender=OWNER, chat='oc_owner', chat_type='p2p', sender_name='Boss')
        detail = '\n'.join(str(r.get('text')) for r in self.fake.outbox()[n:] if r.get('op') == 'reply')
        lines = [x.strip() for x in detail.splitlines() if x.strip()]
        self.assertTrue(any(x.startswith('Needs approval from ') for x in lines), f'task.need.pending 要句首大写：{detail}')
        self.assertTrue(any(x.startswith('Waiting for ') and x.endswith(' to approve') for x in lines), f'task.wait.owner 要句首大写：{detail}')
        for x in lines:
            self.assertFalse(x.startswith('owner has been asked') or x.startswith('needs approval ') or x.startswith('waiting for you '), f'小写开头的等批回执行：{detail}')


if __name__ == '__main__':
    unittest.main()


class Grpboard63CommandRegressionTest(unittest.TestCase):
    """grpboard63 返工补的 F1–F4 与 A3 命令级回归：走 task_command / box_now / tasks.py / handover / deliver 等真实入口。"""

    MATE = 'ou_' + '2' * 32
    OTHER = 'ou_' + '3' * 32
    G, GB = 'oc_g', 'oc_b'

    def setUp(self):
        from test_accept_flow import Inst
        self.e = Inst(self); self.t = self.e.t; self.b = self.e.b
        self.addCleanup(self.b.ungrant, os.getpid())
        self.b.BOX_WAIT = 0.5
        self._seq = 0

    # ---------- 小工具 ----------
    def ev(self, text, sender=OWNER, chat=None, chat_type='group', name='小王'):
        chat = chat or (self.G if chat_type == 'group' else 'oc_p')
        x = self.e.ev(text, sender=sender, chat=chat, chat_type=chat_type)
        x['sender_name'] = name
        return x

    def ini(self, sender=OWNER, name='小王', owner=True, chat_type='group', chat=None):
        chat = chat or (self.G if chat_type == 'group' else ('oc_p' if owner else 'oc_mate'))
        return self.t.human_initiator(channel='feishu', id=sender, name=name, owner=owner, chat_type=chat_type, chat_id=chat)

    def group_task(self, title, chat=None, chat_type='group', sender=OWNER, name='小王', owner=True, **kw):
        chat = chat or (self.G if chat_type == 'group' else 'oc_p')
        o = {'channel': 'feishu', 'chat_id': chat, 'chat_type': chat_type, 'message_id': 'om_%d' % self._n(),
             'key': ('grp:' if chat_type == 'group' else 'p2p:') + chat}
        return self.e.task(owner=owner, title=title, origin=o, **kw)

    def _n(self):
        self._seq += 1; return self._seq

    def root(self, title, words, chat=None, chat_type='group', sender=OWNER, name='小王', owner=True, num=None, project=None, **kw):
        chat = chat or (self.G if chat_type == 'group' else 'oc_p')
        ini = self.ini(sender, name, owner, chat_type, chat)
        o = {'channel': 'feishu', 'chat_id': chat, 'chat_type': chat_type, 'message_id': 'om_%d' % self._n(),
             'key': ('grp:' if chat_type == 'group' else 'p2p:') + chat}
        r = self.t.create_need_root(str(self.e.repo), title, words, {'message_id': o['message_id']}, initiator=ini, origin=o,
                                    requester={'channel': 'feishu', 'id': sender, 'name': name, 'owner': owner})
        if num is not None or project is not None:
            self.t.update(r['id'], _force=True, **({'num': num} if num is not None else {}), **({'project': project} if project is not None else {}))
            r = self.t.load(r['id'])
        return r

    def mixed_root(self, chat=None):
        chat = chat or self.G
        priv = self.t.human_initiator(channel='feishu', id=OWNER, name='小王', owner=True, chat_type='p2p', chat_id='oc_p')
        gini = self.ini()
        o = {'channel': 'feishu', 'chat_id': chat, 'chat_type': 'group', 'message_id': 'om_%d' % self._n(), 'key': 'grp:' + chat}
        r = self.t.create_need_root(str(self.e.repo), '混合根', '私聊原话SECRET', {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_p1'},
                                    initiator=priv, origin=o, requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True})
        r = self.t.append_need_origin(r, '群原话GROUP', {'channel': 'feishu', 'chat_id': chat, 'chat_type': 'group', 'message_id': 'om_g2'}, initiator=gini)
        return self.t.load(r['id'])

    def box_call(self, op, req, speaker, svc=False):
        key = 'p2p:oc_p' if svc else ('grp:' + (speaker.get('chat_id') or self.G))
        tok = self.b.box_open(key, 'm%d' % self._n(), svc=svc, aud=self.b.owner_private_aud() if svc else '')
        with self.b.BOX_LOCK:
            b = self.b.BOXES[tok]; b['speaker_initiator'] = speaker; b['slots']['b1'] = 1
        self.b.grant(os.getpid(), {'key': key, 'box': tok})
        return self.b.box_now(os.getpid(), op, req)

    def cli_box(self, args, speaker, svc=False):
        import socket
        srv = self.b.ident_start()
        key = 'p2p:oc_p' if svc else ('grp:' + (speaker.get('chat_id') or self.G))
        tok = self.b.box_open(key, 'c%d' % time.time_ns(), svc=svc, aud=self.b.owner_private_aud() if svc else '')
        with self.b.BOX_LOCK:
            b = self.b.BOXES[tok]; b['speaker_initiator'] = speaker; b['slots']['b1'] = 1
        self.b.grant(os.getpid(), {'key': key, 'box': tok})
        try:
            r = self.e.cli(*args)
            return last_json(r)
        finally:
            try: srv.shutdown(socket.SHUT_RDWR)
            except Exception: pass
            srv.close()
            self.b.ungrant(os.getpid())

    # ---------- F1 ----------
    def test_f1_mixed_source_numbering_and_entry_filtered_move_void(self):
        """混合来源群 A 根：群 A need/tree 显示原始编号 2. 不露 o1；/task void|move 与 tasks.py need --do 对 o1 全拒、零通知、不改盘；
        对 o2 正常放行。"""
        root = self.mixed_root()
        rr = self.t.ref(root)
        child = self.e.task(owner=True, title='子活', member=LEAD, thing='成员-负责人', status='running', chat=self.G, chat_type='group',
                            tree={'root': root['id'], 'parent': root['id']}, initiator=self.ini())
        spk = self.ini()
        got = self.cli_box(['need', '--task', rr], spk)
        self.assertTrue(got.get('ok'), got)
        self.assertIn('2. 群原话GROUP', got.get('msg') or '')
        self.assertNotIn('私聊原话SECRET', got.get('msg') or '')
        self.assertNotIn('1. 私聊', got.get('msg') or '')
        got_t = self.b.task_command(self.ev('/tree ' + rr, sender=OWNER))
        self.assertIn('o2 群原话GROUP', got_t)
        self.assertNotIn('私聊原话SECRET', got_t)
        n_tasks, n_inbox = len(self.t.all_tasks()), len(self.t.inbox_items(child['id']))
        for cmd in (f'/task void {rr} o1', f'/task move {rr} o1 new'):
            with self.subTest(cmd=cmd):
                out = self.b.task_command(self.ev(cmd, sender=OWNER))
                self.assertIn(self.t.tr('task.not_visible'), out)
        for args in (['need', '--task', rr, '--do', 'void', '--n', '1'], ['need', '--task', rr, '--do', 'move', '--n', '1', '--to', 'new']):
            with self.subTest(args=args):
                got = self.cli_box(args, spk, svc=True)
                self.assertFalse(got.get('ok'), got)
                self.assertIn(self.t.tr('task.not_visible'), str(got.get('error') or got.get('msg') or got))
        after = self.t.load(root['id'])
        self.assertEqual([(x.get('n'), x.get('text'), bool(x.get('void')), x.get('moved_to')) for x in after['need']['origin']],
                         [(1, '私聊原话SECRET', False, None), (2, '群原话GROUP', False, None)])
        self.assertEqual(len(self.t.all_tasks()), n_tasks, '被拒的 move 不新建根')
        self.assertEqual(len(self.t.inbox_items(child['id'])), n_inbox, '被拒的操作零收件箱通知')
        out = self.b.task_command(self.ev(f'/task void {rr} o2', sender=OWNER))
        self.assertNotIn(self.t.tr('task.not_visible'), out)
        after = self.t.load(root['id'])
        self.assertTrue(after['need']['origin'][1].get('void'), out)
        root2 = self.mixed_root()
        rr2 = self.t.ref(root2)
        out = self.b.task_command(self.ev(f'/task move {rr2} o2 new', sender=OWNER))
        self.assertTrue(self.t.load(root2['id'])['need']['origin'][1].get('moved_to'), out)

    # ---------- F2 ----------
    def test_f2_group_handoff_need_candidates_use_visible_pool(self):
        """非主人群聊 handoff 缺 --need：小B只看到自己可见池里的根；小王的私密根编号标题不泄露。"""
        owner_root = self.root('小王的秘密根', '小王的秘密原话')
        bini = self.ini(self.MATE, '小B', False)
        rec = {'op': 'handoff', 'to': LEAD, 'title': '改回调地址'}
        err = self.b.rec_check(dict(rec), owner_text='把回调地址改一下', initiator=bini)
        self.assertNotIn('小王的秘密根', err); self.assertNotIn(self.t.ref(owner_root), err)
        self.assertEqual(err, '', '小B可见池里没有小王的根，不该被要求 --need')
        ev_b = self.ev('把回调地址改一下', sender=self.MATE, name='小B')
        key = self.b.session_key(ev_b)
        self.b.NEED_MISSING[key] = (LEAD, '把回调地址改一下', 1, '')
        joined = '\n'.join(str(x) for x in self.b.unassigned_lines(ev_b, key))
        self.assertNotIn('小王的秘密根', joined); self.assertNotIn(self.t.ref(owner_root), joined)
        errs = []
        self.b.handover(self.ev('把回调地址改一下', sender=self.MATE, name='小B'), self.b.team.rec_line(rec), errs)
        self.assertFalse(errs, errs)
        roots = sorted(self.t.all_tasks(), key=lambda x: x['id'])
        new_roots = [x for x in roots if self.t.is_need_root(x) and x['id'] != owner_root['id']]
        self.assertEqual(len(new_roots), 1, '小B看不到小王的根，按新根办而不是被拒')
        self.assertNotIn('小王的秘密根', str(new_roots[0]))

    # ---------- A3: /why, /approve, /reject ----------
    def test_a3_why_others_and_explicit_refs(self):
        g1 = self.group_task('本群排队着', status='approved')
        g2 = self.group_task('本群跑着二', status='running')
        priv = self.group_task('私聊秘密跑着', chat='oc_p', chat_type='p2p', status='running')
        other = self.group_task('他群秘密跑着', chat=self.GB, status='running')
        out = self.b.task_command(self.ev('/why ' + self.t.ref(g1)))
        self.assertIn(self.t.ref(g2), out, '/why others 只列本群可见的 running')
        self.assertNotIn(self.t.ref(priv), out); self.assertNotIn('私聊秘密跑着', out)
        self.assertNotIn(self.t.ref(other), out); self.assertNotIn('他群秘密跑着', out)
        self.assertEqual(self.b.task_command(self.ev('/why ' + self.t.ref(priv))), self.t.tr('task.private_origin_group'))
        self.assertEqual(self.b.task_command(self.ev('/why ' + self.t.ref(other))), self.t.tr('task.other_group_ref'))
        num = self.t.load(priv['id'])['num']
        gp = self.group_task('本群同号活', status='running')
        self.t.update(gp['id'], _force=True, project='other', num=num)
        out = self.b.task_command(self.ev(f'/why #{num}'))
        self.assertIn('本群同号活', out); self.assertIn('私聊里派的 1 件', out)
        self.assertNotIn('私聊秘密跑着', out); self.assertNotIn(self.t.ref(priv), out)

    def test_a3_approve_reject_group_privacy(self):
        p1 = self.group_task('群里等批一', status='pending')
        p2 = self.group_task('群里等批二', status='pending')
        priv = self.group_task('私聊等批', chat='oc_p', chat_type='p2p', status='pending')
        other = self.group_task('他群等批', chat=self.GB, status='pending')
        self.assertIn('批了', self.b.task_command(self.ev('/approve ' + self.t.ref(p1))))
        self.assertEqual(self.t.load(p1['id'])['status'], 'approved')
        self.assertIn('不做了', self.b.task_command(self.ev('/reject ' + self.t.ref(p2))))
        self.assertEqual(self.t.load(p2['id'])['status'], 'rejected')
        for cmd in ('/approve ' + self.t.ref(priv), '/reject ' + self.t.ref(priv)):
            self.assertEqual(self.b.task_command(self.ev(cmd)), self.t.tr('task.private_origin_group'))
        self.assertEqual(self.t.load(priv['id'])['status'], 'pending')
        self.assertEqual(self.b.task_command(self.ev('/approve ' + self.t.ref(other))), self.t.tr('task.other_group_ref'))
        self.assertEqual(self.t.load(other['id'])['status'], 'pending')
        p3 = self.group_task('群友不能批', status='pending')
        out = self.b.task_command(self.ev('/approve ' + self.t.ref(p3), sender=self.MATE, name='小B'))
        self.assertIn('主人', out); self.assertEqual(self.t.load(p3['id'])['status'], 'pending')

    # ---------- A3: /stop /resume ----------
    def test_a3_stop_resume_explicit_and_bare_candidates(self):
        s1 = self.group_task('本群停一', status='running')
        priv = self.group_task('私聊停', chat='oc_p', chat_type='p2p', status='running')
        other = self.group_task('他群停', chat=self.GB, status='running')
        out = self.b.task_command(self.ev('/stop'))
        self.assertIn(self.t.ref(s1), out)
        self.assertNotIn(self.t.ref(priv), out); self.assertNotIn(self.t.ref(other), out)
        self.assertEqual(self.b.task_command(self.ev('/stop ' + self.t.ref(priv))), self.t.tr('task.private_origin_group'))
        self.assertEqual(self.b.task_command(self.ev('/stop ' + self.t.ref(other))), self.t.tr('stop.other_group'))
        self.assertIn('停了', self.b.task_command(self.ev('/stop ' + self.t.ref(s1))))
        self.assertTrue(self.t.is_held(self.t.load(s1['id'])))
        out = self.b.task_command(self.ev('/resume'))
        self.assertIn(self.t.ref(s1), out)
        self.assertNotIn(self.t.ref(priv), out); self.assertNotIn(self.t.ref(other), out)
        self.assertIn('复工', self.b.task_command(self.ev('/resume ' + self.t.ref(s1))))
        self.assertFalse(self.t.is_held(self.t.load(s1['id'])))

    # ---------- A3: handoff --need ----------
    def test_a3_handoff_need_rejections_and_bare_number_old_vs_live(self):
        old = self.root('群A旧根', '群A旧原话', num=7, project='proj')
        self.t.update(old['id'], _touch=False, created=time.time() - 8 * 86400, updated=time.time() - 8 * 86400)
        live = self.root('群B活跃根', '群B原话', chat=self.GB, num=7, project='other')
        self.e.task(owner=True, title='群B在跑', chat=self.GB, chat_type='group', status='running',
                    tree={'root': live['id'], 'parent': live['id']}, member=LEAD, thing='成员-负责人', initiator=self.ini())
        ev = self.ev('把这件事接着做')
        rec = {'op': 'handoff', 'to': LEAD, 'need': '#7'}
        errs = []
        self.b.handover(ev, self.b.team.rec_line(rec), errs)
        self.assertFalse(errs, errs)
        new = [t for t in self.t.all_tasks() if (t.get('tree') or {}).get('root') == old['id'] and t.get('title') == '群A旧根' and t['id'] not in (old['id'],)]
        root_after = self.t.load(old['id'])
        self.assertIn('把这件事接着做', [x.get('text') for x in root_after['need']['origin']], '裸 #N 命中群 A 旧根，不跟群 B 活跃根跑')
        self.assertEqual(len(self.t.load(live['id'])['need']['origin']), 1, '群 B 根没被挂')
        n_old = len(self.t.load(old['id'])['need']['origin'])
        priv = self.root('私聊根', '私聊原话', chat='oc_p', chat_type='p2p')
        gb_root = self.root('群B根', '群B根原话', chat=self.GB)
        for ref, why in ((self.t.ref(priv), self.t.tr('task.private_origin_group')), (self.t.ref(gb_root), self.t.tr('task.other_group_ref'))):
            errs = []
            self.b.handover(self.ev('再看这件'), self.b.team.rec_line({'op': 'handoff', 'to': LEAD, 'need': ref}), errs)
            self.assertTrue(errs, f'{ref} 应拒收'); self.assertIn(why, str(errs[0]), errs)
        errs = []
        self.b.handover(self.ev('再看这件', sender=self.MATE, name='小B'), self.b.team.rec_line({'op': 'handoff', 'to': LEAD, 'need': self.t.ref(old)}), errs)
        self.assertTrue(errs); self.assertIn(self.t.tr('task.not_visible'), str(errs[0]), errs)
        self.assertEqual(len(self.t.load(priv['id'])['need']['origin']), 1)
        self.assertEqual(len(self.t.load(gb_root['id'])['need']['origin']), 1)
        self.assertEqual(len(self.t.load(old['id'])['need']['origin']), n_old, '小B的拒收也没动小王的根')

    # ---------- A3: cleanup ----------
    def test_a3_cleanup_explicit_allowed_and_bare_ambiguous_hides(self):
        self.t.git(str(self.e.repo), 'branch', 'bot/clean1')
        done = self.e.task(owner=True, title='已合入清理', status='done', branch='bot/clean1')
        r = self.box_call('cleanup', {'task': self.t.ref(done)}, self.ini())
        self.assertIn('ok', r, r)
        self.assertTrue(self.t.load(done['id']).get('cleaned'))
        g = self.group_task('群里的清理活', status='done')
        p = self.group_task('私聊秘密清理', chat='oc_p', chat_type='p2p', status='done')
        o = self.group_task('他群秘密清理', chat=self.GB, status='done')
        for x, proj in ((g, 'proj'), (p, 'other'), (o, 'third')):
            self.t.update(x['id'], _force=True, project=proj, num=9)
        r = self.box_call('cleanup', {'task': '#9'}, self.ini())
        err = str(r.get('err') or '')
        self.assertIn('群里的清理活', err); self.assertIn('私聊里派的 1 件', err)
        self.assertNotIn('私聊秘密清理', err); self.assertNotIn(self.t.ref(p), err)
        self.assertNotIn('他群秘密清理', err); self.assertNotIn(self.t.ref(o), err)

    def test_cleanup_chat_turn_uses_task_record_not_speaker(self):
        """主控聊天轮次（含同事群轮次）调 cleanup 按任务记录安全校验放行：已合主人任务同事群轮次能清；记录不合规拒绝且不动笔记/分支。"""
        self.t.git(str(self.e.repo), 'branch', 'bot/clean2')
        done = self.e.task(owner=True, title='已合入清理', status='done', branch='bot/clean2', chat=self.G, chat_type='group',
                           origin={'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_c2', 'key': 'grp:' + self.G},
                           requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True}, initiator=self.ini())
        r = self.box_call('cleanup', {'task': self.t.ref(done)}, self.ini(self.MATE, '小B', False))
        self.assertIn('ok', r, r)
        self.assertTrue(self.t.load(done['id']).get('cleaned'))
        self.t.git(str(self.e.repo), 'branch', 'bot/clean3')
        live = self.e.task(owner=True, title='还没跑完', status='running', branch='bot/clean3', chat=self.G, chat_type='group',
                           origin={'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_c3', 'key': 'grp:' + self.G},
                           requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True}, initiator=self.ini())
        self.b.team.note('proj', '看板笔记不动')
        before = dict(self.b.team.load().get('notes') or {})
        r = self.box_call('cleanup', {'task': self.t.ref(live)}, self.ini(self.MATE, '小B', False))
        self.assertTrue(r.get('err'), r); self.assertNotIn('ok', r)
        self.assertFalse(self.t.load(live['id']).get('cleaned'))
        self.assertEqual((self.b.team.load().get('notes') or {}).get('proj'), before.get('proj'))
        self.assertEqual(self.t.git(str(self.e.repo), 'rev-parse', '--verify', '--quiet', 'refs/heads/bot/clean3').returncode, 0)

    def test_cleanup_task_subprocess_requires_can_steer(self):
        """后台任务子进程调 cleanup：普通同事任务子进程不得越权清主人任务；主人发起的任务子进程按 can_steer 放行。任务子进程走服务链路。"""
        import socket
        self.t.git(str(self.e.repo), 'branch', 'bot/clean4')
        target = self.e.task(owner=True, title='主人已合入任务', status='done', branch='bot/clean4', chat=self.G, chat_type='group',
                             origin={'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_c4', 'key': 'grp:' + self.G},
                             requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True}, initiator=self.ini())
        mate = self.ini(self.MATE, '小B', False)
        caller = self.e.task(owner=False, status='running', title='同事自己的任务', chat=self.G, chat_type='group',
                             origin={'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_c5', 'key': 'grp:' + self.G},
                             requester={'channel': 'feishu', 'id': self.MATE, 'name': '小B', 'owner': False}, initiator=mate)
        with self.assertRaises(ValueError):
            self.t.task_op(caller, 'cleanup', {'task': self.t.ref(target)})
        self.assertFalse(self.t.load(target['id']).get('cleaned'))
        self.assertEqual(self.t.git(str(self.e.repo), 'rev-parse', '--verify', '--quiet', 'refs/heads/bot/clean4').returncode, 0)
        # 走服务链路：任务子进程（grant 登记的任务身份）同样按 can_steer 拒
        self.b.grant(os.getpid(), {'task': caller['id']}); self.addCleanup(self.b.ungrant, os.getpid())
        a, c = socket.socketpair(socket.AF_UNIX)
        try:
            a.settimeout(10); a.sendall(json.dumps({'op': 'cleanup', 'task': self.t.ref(target)}).encode() + b'\n')
            self.b.ident_serve(c, None)
            out = json.loads(a.recv(65536))
        finally:
            a.close(); c.close()
        self.assertTrue(out.get('err'), out); self.assertNotIn('ok', out)
        self.assertFalse(self.t.load(target['id']).get('cleaned'))
        self.b.ungrant(os.getpid())
        owner_task = self.e.task(owner=True, status='running', title='主人发起的任务', initiator=self.ini())
        self.b.grant(os.getpid(), {'task': owner_task['id']}); self.addCleanup(self.b.ungrant, os.getpid())
        a, c = socket.socketpair(socket.AF_UNIX)
        try:
            a.settimeout(10); a.sendall(json.dumps({'op': 'cleanup', 'task': self.t.ref(target)}).encode() + b'\n')
            self.b.ident_serve(c, None)
            out = json.loads(a.recv(65536))
        finally:
            a.close(); c.close()
        self.assertIn('ok', out, out)
        self.assertTrue(self.t.load(target['id']).get('cleaned'))

    def test_non_owner_private_and_group_colleague_need_tree_writes_denied(self):
        """非主人私聊任务与同群同事任务调 tree/need（含 void/move）指向主人/他人任务：拒收且不露标题、原话，不改盘。"""
        owner_p2p = self.root('主人私聊SECRET根', '主人私聊SECRET原话', chat='oc_p', chat_type='p2p')
        owner_grp = self.root('主人群根SECRET', '主人群原话SECRET')
        mate = self.ini(self.MATE, '小B', False)
        priv_task = self.e.task(owner=False, status='running', title='同事私聊任务',
                                chat='oc_mate', chat_type='p2p', requester={'channel': 'feishu', 'id': self.MATE, 'name': '小B', 'owner': False},
                                origin={'channel': 'feishu', 'chat_id': 'oc_mate', 'chat_type': 'p2p', 'message_id': 'om_pm', 'key': 'p2p:oc_mate'},
                                initiator=self.ini(self.MATE, '小B', False, chat_type='p2p'))
        grp_task = self.e.task(owner=False, status='running', title='同群同事任务', chat=self.G, chat_type='group',
                               origin={'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_gt', 'key': 'grp:' + self.G},
                               requester={'channel': 'feishu', 'id': self.MATE, 'name': '小B', 'owner': False}, initiator=mate)
        own_grp = self.root('小B自己的群根', '小B自己的原话', sender=self.MATE, name='小B', owner=False)
        for target in (owner_p2p, owner_grp):
            for op in ('need', 'tree'):
                with self.assertRaises(ValueError) as cm:
                    self.t.task_op(priv_task, op, {'task': self.t.ref(target)})
                self.assertNotIn('SECRET', str(cm.exception))
            for do, extra in (('void', {'n': 1}), ('move', {'n': 1, 'to': 'new'})):
                before = [(x['id'], (x.get('need') or {}).get('origin')) for x in self.t.all_tasks()]
                with self.assertRaises(ValueError) as cm:
                    self.t.task_op(priv_task, 'need', {'task': self.t.ref(target), 'do': do, **extra})
                self.assertNotIn('SECRET', str(cm.exception))
                self.assertEqual([(x['id'], (x.get('need') or {}).get('origin')) for x in self.t.all_tasks()], before)
        msg = self.t.task_op(grp_task, 'need', {'task': self.t.ref(own_grp)})
        self.assertIn('小B自己的原话', msg)
        self.assertIn('小B自己的群根', self.t.task_op(grp_task, 'tree', {'task': self.t.ref(own_grp)}))
        for target in (owner_p2p, owner_grp):
            for op in ('need', 'tree'):
                with self.assertRaises(ValueError) as cm:
                    self.t.task_op(grp_task, op, {'task': self.t.ref(target)})
                self.assertNotIn('SECRET', str(cm.exception))
            for do, extra in (('void', {'n': 1}), ('move', {'n': 1, 'to': 'new'})):
                before = [(x['id'], (x.get('need') or {}).get('origin')) for x in self.t.all_tasks()]
                with self.assertRaises(ValueError) as cm:
                    self.t.task_op(grp_task, 'need', {'task': self.t.ref(target), 'do': do, **extra})
                self.assertNotIn('SECRET', str(cm.exception))
                self.assertEqual([(x['id'], (x.get('need') or {}).get('origin')) for x in self.t.all_tasks()], before)
        mt = self.e.task(owner=False, title='同事成员任务', member=LEAD, thing='成员-' + LEAD, status='running', chat=self.G, chat_type='group',
                         origin={'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_mt2', 'key': 'grp:' + self.G},
                         tree={'root': own_grp['id'], 'parent': own_grp['id']},
                         requester={'channel': 'feishu', 'id': self.MATE, 'name': '小B', 'owner': False}, initiator=mate)
        for target in (owner_p2p, owner_grp):
            for op in ('need', 'tree'):
                rec = self.b.task_cmd({'task': mt['id'], 'type': 'task'}, op, {'task': self.t.ref(target)})
                self.assertTrue(rec.get('err'), rec); self.assertNotIn('SECRET', str(rec))
            for do, extra in (('void', {'n': 1}), ('move', {'n': 1, 'to': 'new'})):
                before = [(x['id'], (x.get('need') or {}).get('origin')) for x in self.t.all_tasks()]
                rec = self.b.task_cmd({'task': mt['id'], 'type': 'task'}, 'need', {'task': self.t.ref(target), 'do': do, **extra})
                self.assertTrue(rec.get('err'), rec); self.assertNotIn('SECRET', str(rec))
                self.assertEqual([(x['id'], (x.get('need') or {}).get('origin')) for x in self.t.all_tasks()], before)
        rec = self.b.task_cmd({'task': mt['id'], 'type': 'task'}, 'need', {'task': self.t.ref(own_grp)})
        self.assertIn('ok', rec, rec); self.assertIn('小B自己的原话', rec['ok'])

    # ---------- A3: _need_read_denied + need_command + tree_command via box_now ----------
    def test_a3_box_now_need_tree_bare_numbers(self):
        spk = self.ini()
        # 旧 + 活：群 A 旧根 vs 群 B 活跃根，同一个裸号命中群 A
        old = self.root('群A旧根读', '群A旧原话', num=7, project='proj')
        self.t.update(old['id'], _touch=False, created=time.time() - 8 * 86400, updated=time.time() - 8 * 86400)
        live = self.root('群B活跃根读', '群B原话', chat=self.GB, num=7, project='other')
        for op in ('need', 'tree'):
            with self.subTest(op=op, case='old+live'):
                r = self.box_call(op, {'task': '#7'}, spk)
                msg = str(r.get('ok') or r.get('err') or '')
                self.assertTrue(r.get('ok'), r)
                self.assertNotIn('群B活跃根读', msg); self.assertNotIn(self.t.ref(live), msg)
        # 双活：群 A 活根 + 私聊活根，同号，只用本群可见池
        ga = self.root('群A双活根', '群A双活原话', num=8, project='proj')
        pr = self.root('私聊双活根', '私聊双活原话', chat='oc_p', chat_type='p2p', num=8, project='other')
        for op in ('need', 'tree'):
            with self.subTest(op=op, case='double-live'):
                r = self.box_call(op, {'task': '#8'}, spk)
                msg = str(r.get('ok') or '')
                self.assertTrue(r.get('ok'), r)
                self.assertIn(self.t.ref(ga), msg); self.assertNotIn('私聊双活根', msg); self.assertNotIn(self.t.ref(pr), msg)
        # 异源：私聊起源 / 他群起源都拒绝，不露内容
        for op in ('need', 'tree'):
            with self.subTest(op=op, case='private'):
                r = self.box_call(op, {'task': self.t.ref(pr)}, spk)
                self.assertEqual(r.get('err'), self.t.tr('task.private_origin_group'))
                self.assertNotIn('私聊双活原话', str(r))
            with self.subTest(op=op, case='other'):
                r = self.box_call(op, {'task': self.t.ref(live)}, spk)
                self.assertEqual(r.get('err'), self.t.tr('task.other_group_ref'))
                self.assertNotIn('群B原话', str(r))

    # ---------- A3: FOLLOW_RE ----------
    def test_a3_follow_re_group_ambiguous_and_cross_group(self):
        g = self.group_task('本群活', status='running')
        p = self.group_task('私聊秘密活', chat='oc_p', chat_type='p2p', status='running')
        num = self.t.load(p['id'])['num']
        self.t.update(g['id'], _force=True, project='other', num=num)
        out = self.b.task_command(self.ev(f'#{num} 补一句'))
        self.assertIn('本群活', out); self.assertIn('私聊里派的 1 件', out)
        self.assertNotIn('私聊秘密活', out); self.assertNotIn(self.t.ref(p), out)
        self.assertEqual(self.t.inbox_items(g['id']), [], '歧义时不静默改本群任务')
        self.assertEqual(self.t.inbox_items(p['id']), [])
        gb = self.group_task('他群活', chat=self.GB, status='running')
        ga = self.group_task('本群旧活', status='running')
        num2 = self.t.load(gb['id'])['num']
        self.t.update(ga['id'], _force=True, project='proj', num=num2); self.t.update(gb['id'], _force=True, project='other', num=num2)
        ga, gb = self.t.load(ga['id']), self.t.load(gb['id'])
        out = self.b.task_command(self.ev(f'#{num2} 接着做'))
        self.assertIn('收到', out); self.assertNotIn('他群活', out); self.assertNotIn(self.t.ref(gb), out)
        self.assertTrue(any('接着做' in str(x.get('text') or '') for x in self.t.inbox_items(ga['id'])), out)
        self.assertEqual(self.t.inbox_items(gb['id']), [])
        for cmd in (f'/task #{num2}', f'/tree #{num2}'):
            out = self.b.task_command(self.ev(cmd))
            self.assertIn('本群旧活', out); self.assertNotIn('他群活', out); self.assertNotIn(self.t.ref(gb), out)
        p3 = self.group_task('私聊只此一件', chat='oc_p', chat_type='p2p', status='running')
        out = self.b.task_command(self.ev(f'#{self.t.load(p3["id"])["num"]} 做一下'))
        self.assertEqual(out, self.t.tr('task.private_origin_group'))
        self.assertEqual(self.t.inbox_items(p3['id']), [])

    # ---------- A3: relay_followups / turn_directives ----------
    def test_a3_relay_followups_and_turn_directives_privacy(self):
        """任务回报这一轮的转指令也按可见池：同群目标能转，私聊和他群目标不转、不露标题。"""
        rep = self.group_task('回报任务', status='running')
        g = self.group_task('同群目标', status='running')
        p = self.group_task('私聊目标SECRET', chat='oc_p', chat_type='p2p', status='running')
        o = self.group_task('他群目标SECRET', chat=self.GB, status='running')
        line = lambda target, body: self.b.team.rec_line({'op': 'instruct', 'task': self.t.ref(target), 'text': body})
        out = self.b.relay_followups(rep, line(g, '补一句'))
        self.assertNotIn('不归这边管', out)
        self.assertTrue(any('补一句' in str(x.get('text') or '') for x in self.t.inbox_items(g['id'])), out)
        out = self.b.relay_followups(rep, line(p, '私聊别动'))
        self.assertIn('不归这边管', out); self.assertNotIn('私聊目标SECRET', out)
        self.assertEqual(self.t.inbox_items(p['id']), [])
        out = self.b.turn_directives(rep, line(o, '他群别动'), 0, '主控')
        self.assertIn('不归这边管', out); self.assertNotIn('他群目标SECRET', out)
        self.assertEqual(self.t.inbox_items(o['id']), [])
        out = self.b.turn_directives(rep, line(g, '再补一句'), 0, '主控')
        self.assertNotIn('不归这边管', out)
        self.assertTrue(any('再补一句' in str(x.get('text') or '') for x in self.t.inbox_items(g['id'])), out)

    # ---------- A3: group handoff receipt real statuses ----------
    def test_a3_handed_status_text_real_task_states(self):
        from test_accept_flow import Inst  # noqa: F401
        pending = self.e.task(owner=True, title='等批', status='pending')
        self.assertEqual(self.b._handed_status_text(pending), self.t.LABEL.get('pending') or self.t.present.status_word('task', 'pending', self.t.LANG))
        held = self.e.task(owner=True, title='停工中', status='approved', held=True)
        self.assertEqual(self.b._handed_status_text(held), self.t.tr('handoff.status.held'))
        wait = self.e.task(owner=True, title='等空位', status='approved', wait_why='member_slot')
        self.assertEqual(self.b._handed_status_text(wait), self.t.disp_wait_why('member_slot'))
        gate = self.e.task(owner=True, title='验证排队', status='running', gate={'at': time.time(), 'n': 2, 'queued': True, 'log': '/tmp/none'})
        self.assertIn('第 2 次验证排队', self.b._handed_status_text(gate))
        # 场景 A（新语义）：根下只有 held 子节点时，handoff --to --need 跳过它另起活跃节点
        root = self.root('群状态根', '群状态原话')
        child = self.e.task(owner=True, title='工作节点', member=LEAD, thing='成员-负责人', status='approved', held=True, chat=self.G, chat_type='group',
                            tree={'root': root['id'], 'parent': root['id']}, initiator=self.ini(),
                            requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True})
        inbox_before = [x['text'] for x in self.t.inbox_items(child['id'])]
        ev = self.ev('接着把它做完')
        errs = []
        self.b.handover(ev, self.b.team.rec_line({'op': 'handoff', 'to': LEAD, 'need': self.t.ref(root)}), errs)
        self.assertFalse(errs, errs)
        item = (ev.get('handed_detail') or [{}])[-1]
        self.assertNotEqual(item.get('ref'), self.t.ref(child))
        self.assertEqual(item.get('status_text'), '')
        self.assertEqual([x['text'] for x in self.t.inbox_items(child['id'])], inbox_before)
        self.assertTrue(self.t.is_held(self.t.load(child['id'])))
        # 场景 B：另一件根下建一个非停工、带 wait_why='member_slot' 的 approved 子节点，handoff 落进该活跃节点，回执带真实 status_text
        root2 = self.root('群状态根二', '群状态原话二')
        child2 = self.e.task(owner=True, title='工作节点二', member=LEAD, thing='成员-负责人', status='approved', wait_why='member_slot', chat=self.G, chat_type='group',
                             tree={'root': root2['id'], 'parent': root2['id']}, initiator=self.ini(),
                             requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True})
        ev2 = self.ev('接着把它做完二')
        errs2 = []
        self.b.handover(ev2, self.b.team.rec_line({'op': 'handoff', 'to': LEAD, 'need': self.t.ref(root2)}), errs2)
        self.assertFalse(errs2, errs2)
        item2 = (ev2.get('handed_detail') or [{}])[-1]
        self.assertEqual(item2.get('status_text'), self.t.disp_wait_why('member_slot'))

    # ---------- F4 ----------
    def test_f4_deliver_redo_none_appends_handed_line(self):
        """deliver 走 process（redo=None）路径也要补群聊 handoff 缺失的归属行。"""
        ev = self.ev('把这个交给负责人')
        rec = {'op': 'handoff', 'to': LEAD, 'need': 'new', 'title': '交付标题'}
        result = '已交给 负责人\n' + self.b.team.rec_line(rec)
        sent = []
        self.b.deliver(ev, self.b.session_key(ev), result, False, sent, redo=None)
        self.assertTrue(sent)
        out = self.e.sent[-1][2]
        root = self.one_root() if hasattr(self, 'one_root') else next(t for t in self.t.all_tasks() if t.get('kind') == '需求')
        node = next(t for t in self.t.all_tasks() if (t.get('tree') or {}).get('root') == root['id'] and t['id'] != root['id'])
        self.assertIn(self.t.ref(node), out, out)
        self.assertIn('已交给', out)
        self.assertEqual(out.count('负责人'), 2, '只补一次，不重复补两次')

    def test_f4_question_reply_still_appends_handed_line(self):
        """回复是问句（要不要交给 负责人 shop#1？）或否定句时不算已归属，仍补齐真正的归属行。"""
        for reply_tpl in ('要不要交给 负责人 {ref}？', '还没交给 负责人 {ref}'):
            with self.subTest(reply=reply_tpl):
                root = self.root('问句交付根', '问句交付原话')
                child = self.e.task(owner=True, title='工作节点问句', member=LEAD, thing='成员-负责人', status='approved', chat=self.G, chat_type='group',
                                    tree={'root': root['id'], 'parent': root['id']}, initiator=self.ini(),
                                    requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True})
                ev = self.ev('把这个交给负责人')
                reply = reply_tpl.format(ref=self.t.ref(child))
                result = reply + '\n' + self.b.team.rec_line({'op': 'handoff', 'to': LEAD, 'need': self.t.ref(root)})
                sent = []
                self.b.deliver(ev, self.b.session_key(ev), result, False, sent, redo=None)
                out = self.e.sent[-1][2]
                self.assertIn(reply, out)
                lines = [x for x in out.splitlines() if x.strip()]
                self.assertGreater(len(lines), 1, f'问句/否定句仍要补真正的归属行：{out}')
                self.assertIn(self.t.tr('tree.handoff.given', member='负责人'), out.replace(' ', ' ') if False else out)
                self.assertIn(self.t.ref(child), out)

    # ---------- F1（第 2 轮返工）：群聊 need --do origin 记本群来源和发起人 ----------
    def test_f1_group_need_origin_receipt_and_followup_show_appended_line(self):
        """群聊 need --task X#R --do origin：当场回执、随后的群聊 need/tree 都能看到刚追加的原话行；
        成员任务里追加也记下本群发起人，群聊照样可见。"""
        root = self.root('群根F1', '群原话F1')
        rr = self.t.ref(root)
        spk = self.ini()
        got = self.cli_box(['need', '--task', rr, '--do', 'origin', '--text', '群聊追加原话F1'], spk, svc=True)
        self.assertTrue(got.get('ok'), got)
        self.assertIn('群聊追加原话F1', got.get('msg') or '')
        row = self.t.load(root['id'])['need']['origin'][-1]
        self.assertEqual(row['text'], '群聊追加原话F1')
        self.assertEqual((row.get('src') or {}).get('ref'), 'need-command')
        self.assertEqual(((row.get('src') or {}).get('channel'), (row.get('src') or {}).get('chat_id')), ('feishu', self.G))
        self.assertEqual((row.get('initiator') or {}).get('chat_id'), self.G)
        r = self.cli_box(['need', '--task', rr], spk)
        self.assertTrue(r.get('ok'), r)
        self.assertIn('群聊追加原话F1', r.get('msg') or '')
        self.assertIn('群聊追加原话F1', self.b.task_command(self.ev('/tree ' + rr, sender=OWNER)))
        mt = self.e.task(owner=True, title='群成员任务F1', member=LEAD, thing='成员-' + LEAD, status='running', chat=self.G, chat_type='group',
                         tree={'root': root['id'], 'parent': root['id']}, initiator=spk)
        self.assertIn('成员追加原话F1', self.t.task_op(mt, 'need', {'task': rr, 'do': 'origin', 'text': '成员追加原话F1'}))
        rec = self.b.task_cmd({'task': mt['id'], 'type': 'task'}, 'need', {'task': rr, 'do': 'origin', 'text': '成员命令追加原话F1'})
        self.assertTrue(rec.get('ok'), rec)
        r = self.cli_box(['need', '--task', rr], spk)
        msg = r.get('msg') or ''
        self.assertIn('成员追加原话F1', msg); self.assertIn('成员命令追加原话F1', msg)
        row2 = self.t.load(root['id'])['need']['origin'][-1]
        self.assertEqual((row2.get('initiator') or {}).get('chat_id'), self.G)
        self.assertEqual((row2.get('src') or {}).get('chat_id'), self.G)

    # ---------- F2：need_move 搬运历史无 initiator 原话 ----------
    def test_f2_legacy_group_origin_move_stays_visible_in_same_group(self):
        """同群老根没有 initiator 的原话搬走后，行上按原根群位置写 need-move 的 src，群聊 need/tree 仍看得见。"""
        o = {'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group', 'message_id': 'om_oldg', 'key': 'grp:' + self.G}
        oldg = self.t.create_need_root(str(self.e.repo), '老群根F2', '老群原话F2', {'message_id': 'om_oldg'}, origin=o,
                                       requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True})
        self.assertFalse(oldg['need']['origin'][0].get('initiator'))
        ok, msg = self.t.need_command({'task': self.t.ref(oldg), 'do': 'move', 'n': 1, 'to': 'new'})
        self.assertTrue(ok, msg)
        newg = max((x for x in self.t.all_tasks() if self.t.is_need_root(x) and x['id'] != oldg['id']), key=lambda x: x['id'])
        row = newg['need']['origin'][0]
        self.assertEqual(row.get('text'), '老群原话F2')
        self.assertFalse(row.get('initiator'))
        self.assertEqual(row.get('src'), {'ref': 'need-move', 'channel': 'feishu', 'chat_id': self.G})
        spk = self.ini()
        r = self.cli_box(['need', '--task', self.t.ref(newg)], spk)
        self.assertTrue(r.get('ok'), r)
        self.assertIn('老群原话F2', r.get('msg') or '')
        rt = self.b.task_command(self.ev('/tree ' + self.t.ref(newg), sender=OWNER))
        self.assertIn('老群原话F2', rt)

    def test_f2_legacy_private_origin_move_stays_hidden_in_group(self):
        """私聊老根没有 initiator 的原话搬到群根后，不写群 src，群聊 need/tree 仍隐藏（fail-closed）。"""
        o = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_oldp', 'key': 'p2p:oc_p'}
        oldp = self.t.create_need_root(str(self.e.repo), '老私聊根F2', '老私聊原话SECRET', {'message_id': 'om_oldp'}, origin=o,
                                       requester={'channel': 'feishu', 'id': OWNER, 'name': '小王', 'owner': True})
        dst = self.root('群目标根F2', '群目标原话F2')
        ok, msg = self.t.need_command({'task': self.t.ref(oldp), 'do': 'move', 'n': 1, 'to': self.t.ref(dst)})
        self.assertTrue(ok, msg)
        dst2 = self.t.load(dst['id'])
        row = next(x for x in dst2['need']['origin'] if x.get('text') == '老私聊原话SECRET')
        self.assertFalse(row.get('initiator'))
        self.assertNotEqual((row.get('src') or {}).get('ref'), 'need-move')
        self.assertNotEqual((row.get('src') or {}).get('chat_id'), self.G)
        spk = self.ini()
        r = self.cli_box(['need', '--task', self.t.ref(dst2)], spk)
        self.assertTrue(r.get('ok'), r)
        self.assertNotIn('老私聊原话SECRET', r.get('msg') or '')
        rt = self.b.task_command(self.ev('/tree ' + self.t.ref(dst2), sender=OWNER))
        self.assertNotIn('老私聊原话SECRET', rt)
        self.assertFalse(self.t.group_entry_visible(row, {'channel': 'feishu', 'chat_id': self.G, 'chat_type': 'group'}))

    # ---------- F4：精确否定/问句边界 + 同一 ev 只补一次 ----------
    def _handed_deliver(self, ev, result, sent):
        self.b.deliver(ev, self.b.session_key(ev), result, False, sent, redo=None)
        return self.e.sent[-1][2]

    def test_f4_handed_clause_precise_negative_and_question_boundaries(self):
        """没问题/别忘/未来不算否定；英文普通 not 与中文问句/否定照旧不算已归属、要补行。"""
        def handed(reply):
            ev = self.ev('把这个交给小明')
            ev['handed_detail'] = [{'member': '小明', 'key': '小明', 'names': ['小明'], 'ref': 'shop#1', 'status_text': ''}]
            return self._handed_deliver(ev, reply, [])
        for reply in ('没问题，已交给小明 shop#1', '别忘跟进，已交给小明 shop#1', '没问题已交给小明 shop#1',
                      '别忘跟进已交给小明 shop#1', '未来已交给小明 shop#1'):
            with self.subTest(reply=reply):
                out = handed(reply)
                self.assertEqual(out.strip(), reply, f'不该再补行：{out}')
        for reply in ('not handed to 小明 shop#1', '要不要交给小明 shop#1？', '未交给小明 shop#1'):
            with self.subTest(reply=reply):
                out = handed(reply)
                self.assertNotEqual(out.strip(), reply)
                self.assertIn('已交给', out)
                self.assertIn('shop#1', out)

    def test_f4_same_event_deliver_twice_appends_handed_line_once(self):
        """同一 ev 连续两次 deliver：第一次补的“已交给 …”登记后，第二次不再重复追加。"""
        ev = self.ev('把这个交给小明')
        ev['handed_detail'] = [{'member': '小明', 'key': '小明', 'names': ['小明'], 'ref': 'shop#1', 'status_text': ''}]
        sent = []
        first = self._handed_deliver(ev, '收到，去办了。', sent)
        self.assertIn('已交给', first); self.assertIn('shop#1', first)
        second = self._handed_deliver(ev, '收到，去办了。', sent)
        self.assertEqual(second.strip(), '收到，去办了。')
        self.assertNotIn('已交给', second)

    # ---------- F5：群聊成员 dispatch --need 只认同群根 ----------
    def test_f5_group_member_dispatch_need_limited_to_same_group_roots(self):
        """群 A 成员任务用 --need 挂群 B 根或私聊根都拒收且统一回 tree.need.ref_bad；同群根照常放行。"""
        lead = self.t.members.lead_of(self.t._me(), 'proj')
        parent = self.e.task(owner=True, title='群A成员任务F5', member=lead['name'], thing='成员-' + lead['name'], status='running',
                             chat=self.G, chat_type='group', initiator=self.ini())
        m = self.t.members.of_task(self.t._me(), parent)
        gb = self.root('群B根F5', '群B原话F5', chat=self.GB)
        priv = self.root('私聊根F5', '私聊原话F5', chat='oc_p', chat_type='p2p')
        for label, target in (('other-group', gb), ('private', priv)):
            with self.subTest(target=label):
                d = self.t.directive_of({'title': '越群挂根F5', 'repo': str(self.e.repo), 'text': '任务书：做', 'verify': '无', 'need': self.t.ref(target)})
                out = self.b.dispatch_one(self.b.member_ev(m, self.t.load(parent['id'])), d)
                self.assertIn(self.t.tr('tree.need.ref_bad'), str(out))
                self.assertNotIn(target['title'], str(out))
                self.assertFalse([x for x in self.t.all_tasks() if x.get('title') == '越群挂根F5'], '被拒的派活不建任务')
        ga = self.root('群A根F5', '群A原话F5')
        d = self.t.directive_of({'title': '同群挂根F5', 'repo': str(self.e.repo), 'text': '任务书：做', 'verify': '无', 'need': self.t.ref(ga)})
        out = self.b.dispatch_one(self.b.member_ev(m, self.t.load(parent['id'])), d)
        x = next((t for t in self.t.all_tasks() if t.get('title') == '同群挂根F5'), None)
        self.assertIsNotNone(x, out)
        self.assertEqual((x.get('tree') or {}).get('parent'), ga['id'])
