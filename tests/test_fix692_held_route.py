"""停工任务的路由（#692）：成员名下的任务停工后，叫名字直达、/talk、handoff、--need 派发、对需求根再说话都跳过它另起活跃任务；
只有显式点名（短名#N、句中点名、[任务指令]、引用回复）才写进停工任务的收件箱，这时不改它的状态，并且一定发可见文字提醒发 /resume 复工。

Input:  test_direct.DirectBase 生成的临时实例（项目 proj 的主负责人 Max，假 Claude、假 lark）；停工一律经真实写口 pause_one_task
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。撤掉对应的产品判断每条都会变红（证据见交回报告）
"""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_direct_back as DB  # noqa: E402


class Base(DB.Base):
    def hold(self, t):
        """用真实写口把 t 停工，返回最新快照。running 的先转 waiting 再停；approved、waiting 的在原状态上置 held。"""
        before = self.t.load(t['id'])['status']
        code, cur = self.t.pause_one_task(self.t.load(t['id']), True)
        want = 'waiting' if before == 'running' else before
        self.assertEqual((code, cur['status'], cur.get('held'), cur.get('held_from')), ('paused', want, True, before), (code, cur['status'], cur.get('held')))
        return self.t.load(t['id'])

    def round(self, status='running'):
        """主人叫名字直达起一轮（真实路径），再置成要的状态。"""
        self.say('Max：做个页面 HELD-ROUND')
        t = self.mine('Max')[-1]
        self.t.update(t['id'], status=status, _force=True)
        return self.t.load(t['id'])

    def bare(self, status='running', title='改登录页'):
        """成员名下一件不带需求根的活（不经直达，直接建）。"""
        x = self.e.task(member='Max', thing='成员-Max', status='running', title=title)
        self.t.update(x['id'], status=status, _force=True)
        return self.t.load(x['id'])

    def deliver(self, text, **kw):
        """主人在私聊里对 Max 说一句：返回 (状态, 任务, 回执, meta)。"""
        meta = {}
        st, t, msg = self.M.deliver(self.me, 'Max', text, self.b.member_info(self.e.ev(text)), meta=meta, **kw)
        return st, t, msg, meta

    def hand(self, text, **rec):
        errs = []
        out = self.b.handover(self.e.ev(text), self.b.team.rec_line(dict({'op': 'handoff'}, **rec)), errs)
        return out, errs

    def inbox(self, t): return [x['text'] for x in self.t.inbox_items(t['id'])]
    def replies(self): return [c for a, _, c in self.e.sent if a == 'reply']
    def state(self, t): cur = self.t.load(t['id']); return cur['status'], cur.get('held')


class HeldRouteTest(Base):
    def test_direct_deliver_skips_held_task_and_fires_new_active_task(self):
        """成员名下只有停工的任务：话不写进它，另起一轮活跃任务。approved 直接停、running 先转 waiting 再停，两种真实停工态一样；
        停工任务的收件箱、状态、held 都不变；新起的那轮是活跃的，回执说的是“起了”，不报停工。"""
        for status, now in (('approved', 'approved'), ('running', 'waiting')):
            with self.subTest(status):
                seen0 = {x['id'] for x in self.mine('Max')}   # 上一种停工态留下的
                held = self.hold(self.round(status))
                start = len(self.mine('Max'))
                self.assertIsNone(self.M._chat_target(self.t, 'Max'), '停工的任务不再是“话写进哪个”的候选')
                box = self.inbox(held)
                st, new, msg, meta = self.deliver('再看一下定价页 SKIP-1')
                self.assertEqual(st, 'fired', msg); self.assertEqual(msg.count('起了'), 1, msg)
                self.assertEqual(self.t.ref(new), msg.split('起了')[1].split('）')[0].strip(), msg)
                self.assertFalse(self.t.is_held(new)); self.assertEqual(new['status'], 'approved')
                self.assertNotIn('held_target', meta)
                self.assertEqual([x['text'] for x in self.t.inbox_items(new['id']) if x['kind'] == '指令'], ['再看一下定价页 SKIP-1'])
                # 新起的这一轮也停了：从入口（叫名字前缀）再说一句，还是另起一轮，回文字“起了”、不贴表情
                self.hold(self.t.load(new['id']))
                held2 = self.t.load(new['id'])
                reacts, n0 = len(self.reacts), len(self.replies())
                self.say('Max：还有下载页 SKIP-2')
                got = self.replies()[n0:]
                self.assertEqual(len(got), 1, got); self.assertIn('起了', got[0]); self.assertNotIn('/resume', got[0])
                self.assertEqual(len(self.reacts), reacts, '起了新一轮回文字，不当成“送到了”贴表情')
                mine = self.mine('Max')
                self.assertEqual(len(mine), start + 2, '这一种停工态一共：两轮停工的、一轮新起的')
                fresh = next(x for x in mine if x['id'] not in seen0 | {held['id'], held2['id']})
                self.assertEqual((fresh['status'], self.t.is_held(fresh), self.t.ref(fresh) in got[0]), ('approved', False, True))
                self.assertEqual((self.inbox(held), self.inbox(held2)), (box, ['再看一下定价页 SKIP-1']), '两个停工任务的收件箱都没多出这句')
                self.assertEqual((self.state(held), held['held_from']), ((now, True), status if status == 'approved' else 'running'))
                self.assertEqual(self.state(held2), ('approved', True))
                # 清场：新起这轮当成半小时前做完的，下一种停工态仍从“名下只有停工任务”开始
                self.t.update(fresh['id'], status='done', _force=True, _touch=False, updated=time.time() - 31 * 60)

    def test_handoff_and_need_dispatch_skip_held_task(self):
        """handoff --to、--need 挂根派发、主人对需求根再说话：成员名下（根下）只剩停工任务时都另起活跃节点，不写进停工节点。"""
        def fresh_under(root, seen):
            """seen 里是原来就有的节点：除此之外正好多一件，它是活跃的、挂在这件根下。"""
            live = [x for x in self.mine('Max') if x['id'] not in seen]
            self.assertEqual(len(live), 1, [(self.t.ref(x), self.state(x)) for x in self.mine('Max')])
            nt = live[0]
            self.assertEqual((nt['status'], self.t.is_held(nt)), ('approved', False), '新起的是活跃节点，不是停工的')
            self.assertEqual((nt.get('tree') or {}).get('root'), root['id'], '挂在这件需求根下')
            return self.t.load(nt['id'])
        # (1) handoff --to Max：名下只有一件停工的活（不带根），没写 --need 就开新根
        held = self.hold(self.bare('running'))
        box = self.inbox(held)
        out, errs = self.hand('LOGIN-WORDS 看一下登录页 OK-1', to='Max', title='看登录页')
        self.assertEqual((out, errs), ('', []), errs)
        self.assertEqual(len(self.mine('Max')), 2, '没写进停工那件：另起了一件（%s）' % [(self.t.ref(x), self.state(x)) for x in self.mine('Max')])
        root = self.t.root_task(next(x for x in self.mine('Max') if x['id'] != held['id']))
        self.assertTrue(self.t.is_need_root(root), '开了新的需求根')
        nt1 = fresh_under(root, {held['id']})
        self.assertEqual(self.inbox(nt1)[-1:], ['LOGIN-WORDS 看一下登录页 OK-1'], '原话进了新节点')
        self.assertEqual(self.inbox(held), box, '停工那件的收件箱没变')
        self.hold(nt1)
        boxes = {x['id']: self.inbox(x) for x in self.mine('Max')}
        self.assertEqual(sorted(self.state(x) for x in self.mine('Max')), [(('approved', True)), (('waiting', True))], '根下（成员名下）只剩停工节点')
        # (2) deliver --need 根：根下没有活节点，不写进停工节点，在根下再起一轮
        st, nt2, msg, _ = self.deliver('FOOT-WORDS 顺手改一下页脚 OK-2', need=self.t.ref(root))
        self.assertEqual(st, 'fired', msg)
        nt2 = fresh_under(root, boxes)
        self.assertEqual(self.inbox(nt2)[-1:], ['FOOT-WORDS 顺手改一下页脚 OK-2'])
        self.assertEqual({x['id']: self.inbox(x) for x in self.mine('Max') if x['id'] in boxes}, boxes, '停工节点的收件箱没变')
        self.hold(nt2)
        boxes = {x['id']: self.inbox(x) for x in self.mine('Max')}
        # (3) handoff --to Max --need 根：同上
        out, errs = self.hand('HELP-WORDS 看一下帮助页 OK-3', to='Max', need=self.t.ref(root))
        self.assertEqual((out, errs), ('', []), errs)
        nt3 = fresh_under(root, boxes)
        self.assertEqual(self.inbox(nt3)[-1:], ['HELP-WORDS 看一下帮助页 OK-3'])
        self.assertEqual({x['id']: self.inbox(x) for x in self.mine('Max') if x['id'] in boxes}, boxes)
        self.hold(nt3)
        boxes = {x['id']: self.inbox(x) for x in self.mine('Max')}
        # (4) 主人对需求根再说话：根下只剩停工节点，另起一轮接着办
        r = self.b.task_follow(self.e.ev(self.t.ref(root) + ' 页脚再低一点 OK-4'), self.t.load(root['id']), '页脚再低一点 OK-4', 'held-root')
        self.assertIn('起了', r, r)
        nt4 = fresh_under(root, boxes)
        self.assertEqual(self.t.ref(nt4), r.split('起了')[1].strip().split(' ')[0], r)
        self.assertEqual(self.inbox(nt4)[-1:], ['页脚再低一点 OK-4'])
        self.assertEqual({x['id']: self.inbox(x) for x in self.mine('Max') if x['id'] in boxes}, boxes, '三个停工节点的收件箱都没变')
        self.assertEqual(sorted(self.t.is_held(x) for x in self.mine('Max')), [False, True, True, True, True], '四件停工的都还停着，只有新起的那轮是活的')

    def test_explicit_prefer_and_answer_held_task_warn_visibly_and_keep_status(self):
        held = self.hold(self.round('running'))
        ref = self.t.ref(held)
        # (a) 显式点名停工任务：话记进它的收件箱，状态不动，meta 记下这次写的是停工任务，回执提醒复工（中英文都不说“未开工”）
        st, t, msg, meta = self.deliver('按 A 方案做 HELD-A', task=held['id'])
        self.assertEqual((st, t['id']), ('inbox', held['id']))
        self.assertEqual((self.state(held), self.t.load(held['id'])['held_from']), (('waiting', True), 'running'))
        self.assertIs(meta.get('held_target'), True)
        self.assertIn(f'/resume {ref}', msg); self.assertIn('停工中', msg); self.assertNotIn('未开工', msg)
        self.assertIn(f'i{self.t.inbox_items(held["id"])[-1]["n"]}', msg)
        with mock.patch.object(self.t, 'LANG', 'en'):
            st, t, msg_en, meta = self.deliver('再改成蓝色 HELD-A2', task=held['id'])
        self.assertEqual(st, 'inbox'); self.assertIs(meta.get('held_target'), True)
        self.assertIn(f'/resume {ref}', msg_en); self.assertIn('paused', msg_en); self.assertNotIn('未开工', msg_en); self.assertNotIn('停工中', msg_en)
        self.assertEqual(self.inbox(held)[-2:], ['按 A 方案做 HELD-A', '再改成蓝色 HELD-A2'])
        self.assertEqual(self.state(held), ('waiting', True))
        # (b) 引用回复停工成员的话：表情加上了也要发文字，不退化成只贴表情
        live = self.round('running')
        self.assertTrue(self.cmd(live, 'send', '--to', '主人', '--kind', '留言', '--text', '首页初稿好了 HELD-SAY')['ok'])
        self.b.delivery_tick(); self.e.drain()
        rec = next(r for r in self.t.dl.load(self.me) if r.get('direct') and 'HELD-SAY' in r['text'])
        mid = next(k for k, v in self.b.posted.items() if v == rec['id'])
        held = self.hold(live); ref = self.t.ref(held)
        n0 = len(self.replies())
        ev = dict(self.e.ev('很好，再加一行 HELD-ANS'), parent_id=mid)
        self.assertEqual(self.b.route(ev), ('answer', rec['id']), '引用回复成员的话走 answer 入口')
        self.b.dispatch(ev); self.e.drain()
        got = self.replies()[n0:]
        self.assertEqual(len(got), 1, got); self.assertIn(f'/resume {ref}', got[0]); self.assertNotIn('未开工', got[0])
        self.assertIn((ev['message_id'], 'DONE'), self.reacts, '表情照加（说明是加成功了仍要发文字，不是加失败才回文字）')
        self.assertEqual(self.state(held), ('waiting', True)); self.assertEqual(self.inbox(held)[-1], '很好，再加一行 HELD-ANS')
        # member_turn 的同一条防线：话被显式写进停工任务（deliver 报 held_target）时，不只贴表情
        real = self.M.deliver
        def explicit(tk, name, text, ev, **kw): return real(tk, name, text, ev, task=held['id'], **kw)
        n0, reacts = len(self.replies()), len(self.reacts)
        with mock.patch.object(self.M, 'deliver', explicit):
            self.b.member_turn(dict(self.e.ev('Max：页脚也改一下 HELD-TURN'), message_id='om_held_turn'), 'Max')
        self.e.drain()
        got = self.replies()[n0:]
        self.assertEqual(len(got), 1, got); self.assertIn(f'/resume {ref}', got[0])
        self.assertEqual(len(self.reacts), reacts + 1, '表情照加'); self.assertEqual(self.reacts[-1], ('om_held_turn', 'DONE'))
        self.assertEqual(self.state(held), ('waiting', True)); self.assertEqual(self.inbox(held)[-1], '页脚也改一下 HELD-TURN')
        # (c) 引用回复任务的提问，任务停工中：答复记进收件箱，不排队接着跑，回执提醒复工
        x = self.e.task(status='running', title='改注册页')
        self.assertIn('已交给主控', self.t.dl.submit(self.me, self.t.dl.task_sender(self.me, x), '主控', '问题', '注册页要手机号吗 HELD-Q'))
        q = next(r for r in self.t.dl.load(self.me) if r['text'] == '注册页要手机号吗 HELD-Q')
        self.t.update(x['id'], status='waiting', _force=True)
        x = self.hold(x); xref = self.t.ref(x)
        self.b.post_note('om_held_q', q['id'])   # 那条提问发到主人私聊时的消息号（引用回复靠它认）
        ev = dict(self.e.ev('要，再加邮箱 HELD-REPLY'), parent_id='om_held_q')
        self.assertEqual(self.b.route(ev), ('answer', q['id']))
        n0 = len(self.replies())
        self.b.dispatch(ev); self.e.drain()
        got = self.replies()[n0:]
        self.assertEqual(len(got), 1, got); self.assertIn(f'/resume {xref}', got[0]); self.assertIn('停工中', got[0]); self.assertNotIn('交给', got[0])
        self.assertEqual(self.state(x), ('waiting', True)); self.assertIn('要，再加邮箱 HELD-REPLY', self.inbox(x)[-1])
        self.assertEqual(self.t.dl.find(self.me, q['id'])['status'], 'answered', '这条答复照旧算已回')

    def test_task_follow_explicit_held_task_warns_and_keeps_status(self):
        held = self.hold(self.round('running'))
        ref = self.t.ref(held)
        for words in ('可以了，按 A 方案做 HELD-OWN', '配色改成蓝色 HELD-MID'):
            with self.subTest(words):
                n0 = len(self.replies())
                self.say(f'{ref} {words}')
                got = self.replies()[n0:]
                self.assertEqual(len(got), 1, got)
                self.assertIn(f'/resume {ref}', got[0]); self.assertIn('停工中', got[0]); self.assertNotIn('接着干', got[0])
                self.assertEqual(self.state(held), ('waiting', True)); self.assertEqual(self.t.load(held['id'])['held_from'], 'running')
        self.assertEqual(self.inbox(held)[-2:], ['可以了，按 A 方案做 HELD-OWN', '配色改成蓝色 HELD-MID'], '话照旧记进停工任务的收件箱')
        self.assertEqual([x['who'] for x in self.t.inbox_items(held['id']) if 'HELD-OWN' in x['text']], [self.b.OWNER_NAME], '主人自己发的按主人记')
        # 主控 [任务指令]（主控替人转的留言）：返回普通文字，不被当成“话已送到”吞掉
        r = self.b.task_follow(self.e.ev('x'), self.t.load(held['id']), '配色用蓝色 HELD-NOTE', 'k-held', note=True)
        self.assertIsInstance(r, str); self.assertNotIsInstance(r, self.b.OkText)
        self.assertIn(f'/resume {ref}', r); self.assertIn('停工中', r)
        self.assertEqual([x['text'] for x in self.t.inbox_items(held['id']) if x.get('who') == '主控'], ['配色用蓝色 HELD-NOTE'], '留言署主控')
        self.assertEqual(self.state(held), ('waiting', True))
        # 端到端：主控回复里的 [任务指令] 转到停工任务，主人看到的回复里带着复工提醒
        self.e.respond = lambda prompt, env, cmd: f'好的，我转过去\n[任务指令] {ref} 按钮再大一点 HELD-E2E\n[/任务指令]'
        self.addCleanup(setattr, self.e, 'respond', self.e.respond)
        n0 = len(self.replies())
        self.say('让 Max 把按钮再大一点')
        got = self.replies()[n0:]
        self.assertEqual(len(got), 1, got); self.assertIn('好的，我转过去', got[0])
        self.assertIn(f'/resume {ref}', got[0]); self.assertIn('停工中', got[0])
        self.assertEqual(self.state(held), ('waiting', True)); self.assertEqual(self.inbox(held)[-1], '按钮再大一点 HELD-E2E')

    def test_owner_decisions_and_inbox_rescue_ignore_held_tasks(self):
        # (a) 一件真等答复 + 一件停工的等答复：不算“两件在等”，不拦主人的直达，话落到真等答复的那件并叫醒它
        a = self.e.task(member='Max', thing='成员-Max', status='running', title='做甲')
        b = self.e.task(member='Max', thing='别的事', status='running', title='做乙')
        for x, q in ((a, '用 A 吗'), (b, '用 B 吗')):
            self.t.update(x['id'], status='waiting', _force=True); self.t.event(x['id'], 'question', q)
        self.assertTrue(self.M._owner_decisions(self.t, 'Max', None), '两件都真在等答复：照旧拦下来让主人先选')
        held = self.hold(b)
        self.assertEqual(self.M._owner_decisions(self.t, 'Max', None), '', '停工的那件不算在等答复')
        st, t, msg, meta = self.deliver('按 A 方案做 DECIDE-WORDS')
        self.assertEqual((st, t['id']), ('inbox', a['id']), msg)
        self.assertIn('在做', msg); self.assertNotIn('/resume', msg); self.assertNotIn('held_target', meta)
        self.assertEqual(self.t.load(a['id'])['status'], 'approved', '真等答复的那件照旧被叫醒')
        self.assertEqual(self.state(held), ('waiting', True)); self.assertEqual(self.inbox(held), [], '话没落到停工的那件')
        for x in (a, b): self.t.update(x['id'], status='done', _force=True)   # 这两件收掉，下面从“成员名下没有活节点”开始
        # (b) 同根的活取消了：没读的指令不挪进同根停工的节点，在根下另起一轮接着办
        self.turns([('好', [(['handoff', '--to', 'Max', '--title', '处理首页'], '')])])
        self.say('HOME-WORDS 把首页改了 RESCUE-ROOT')
        first = self.mine('Max')[-1]; root = self.t.root_task(first)
        self.t.update(first['id'], status='done', _force=True)
        na, _ = self.t._fire_under_root(self.t.load(root['id']), '做登录页 RESCUE-A', 'Max'); na = self.t.load(na['id'])
        nb, _ = self.t._fire_under_root(self.t.load(root['id']), '做页脚 RESCUE-B', 'Max'); nb = self.t.load(nb['id'])
        na = self.hold(na); box = self.inbox(na)
        self.t.inbox_add(nb['id'], self.b.OWNER_NAME, True, '再改成蓝色 RESCUE-1', cls=self.t.NEED_CLS)
        self.t.update(nb['id'], status='cancelled', _force=True)
        moved, target, blocked = self.t.inbox_rescue(nb['id'])
        self.assertEqual((moved, blocked), (1, 0))
        self.assertIsNotNone(target); self.assertEqual(self.t.is_held(target), False, '没挪进停工的节点')
        self.assertEqual(target['id'] not in (na['id'], nb['id']), True, '根下另起了一轮')
        self.assertEqual((target.get('tree') or {}).get('root'), root['id'])
        self.assertEqual([x['text'] for x in self.t.inbox_items(target['id']) if 'RESCUE-1' in x['text']], ['再改成蓝色 RESCUE-1'])
        self.assertEqual((self.inbox(na), self.state(na)), (box, ('approved', True)), '停工节点的收件箱、状态都没变')

    def test_normal_active_chat_target_unchanged(self):
        """防误拦：成员有没停工的在办任务时，直达、/talk、叫名字、handoff、task_follow、answer 照旧写进它的收件箱、照旧推进，不另起任务、不报停工。"""
        self.say('/talk Max')
        self.say('先看一下首页 LIVE-1')
        t = self.mine('Max')[0]; ref = self.t.ref(t)
        self.assertIn('起了', self.replies()[-1]); self.assertNotIn('/resume', '\n'.join(self.replies()))
        n0 = len(self.replies())
        e2 = self.say('再看一下定价页 LIVE-2')   # 对话中（/talk）
        self.say('/back')
        e3 = self.say('Max：还有下载页 LIVE-3')   # 叫名字前缀
        self.assertEqual(self.replies()[n0:], ['回到主控了，Max 的对话结束。'], '送进在办任务只贴表情（/back 自己的那句除外）')
        self.assertEqual(self.reacts[-2:], [(e2['message_id'], 'DONE'), (e3['message_id'], 'DONE')])
        st, t2, msg, meta = self.deliver('顺手看一下页脚 LIVE-4')
        self.assertEqual((st, t2['id']), ('inbox', t['id'])); self.assertIn('在做', msg); self.assertNotIn('停工', msg); self.assertNotIn('held_target', meta)
        out, errs = self.hand('LIVE-5 看一下帮助页', to='Max', need=self.t.ref(self.t.root_task(self.t.load(t['id']))))
        self.assertEqual((out, errs), ('', []), errs)
        self.assertEqual(len(self.mine('Max')), 1, '一直只有这一轮，没另起任务')
        self.assertEqual(self.state(t), ('approved', None))
        self.assertEqual([x['text'] for x in self.t.inbox_items(t['id']) if x['kind'] == '指令'], ['先看一下首页 LIVE-1', '再看一下定价页 LIVE-2', '还有下载页 LIVE-3', '顺手看一下页脚 LIVE-4', 'LIVE-5 看一下帮助页'])
        self.assertNotIn('/resume', self.e.out(), '没有误报停工')
        # task_follow：没停工的等答复任务照旧排队接着跑，回 OkText
        self.t.update(t['id'], status='waiting', _force=True)
        r = self.b.task_follow(self.e.ev('x'), self.t.load(t['id']), '可以了，接着做 LIVE-6')
        self.assertIsInstance(r, self.b.OkText); self.assertIn('接着干', r); self.assertNotIn('/resume', r)
        self.assertEqual(self.state(t), ('approved', None)); self.assertEqual(self.inbox(t)[-1], '可以了，接着做 LIVE-6')
        # answer 的任务提问回复：没停工的等答复任务照旧叫醒
        x = self.e.task(status='running', title='改注册页')
        self.assertIn('已交给主控', self.t.dl.submit(self.me, self.t.dl.task_sender(self.me, x), '主控', '问题', '注册页要手机号吗 LIVE-Q'))
        q = next(r for r in self.t.dl.load(self.me) if r['text'] == '注册页要手机号吗 LIVE-Q')
        self.t.update(x['id'], status='waiting', _force=True)
        self.b.post_note('om_live_q', q['id'])
        n0 = len(self.replies())
        self.b.dispatch(dict(self.e.ev('要，再加邮箱 LIVE-REPLY'), parent_id='om_live_q')); self.e.drain()
        got = self.replies()[n0:]
        self.assertEqual(len(got), 1, got); self.assertIn('交给', got[0]); self.assertNotIn('/resume', got[0])
        self.assertEqual(self.t.load(x['id'])['status'], 'approved')


if __name__ == '__main__':
    unittest.main()
