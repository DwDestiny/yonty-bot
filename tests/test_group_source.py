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
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_acc_tasktree_mr1 import Base, LEAD, last_json  # noqa: E402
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


if __name__ == '__main__':
    unittest.main()
