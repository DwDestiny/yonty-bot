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
        不写成主人（小王）；正文里自称“我是小王”也不算。"""
        self.script([('收到，请主人定。', []), ('好，这就安排。', [self.handoff()]),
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
        rows = [d for d in self.e.decisions() if d.get('kind') == '回执退回' and '这句还没定属于哪件需求' in str(d.get('why') or '')]
        self.assertTrue(rows, '决策记录里要有被拒的回执')
        for d in rows:
            self.assertIn('小B这句还没定属于哪件需求', d['why'])
            self.assertIn('不要把事推回给小B', d['why'])
            self.assertNotIn('小王', d['why'])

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
        line = self.b.group_handed_line([{'member': '负责人', 'names': ['负责人'], 'ref': self.t.ref(node), 'status_text': self.b._handed_status_text(node) if hasattr(self.b, '_handed_status_text') else ''}])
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
