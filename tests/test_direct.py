"""直达通道（5.0）：主人的话原样交给成员，成员的话原样回到主人，主控只收抄送。

Input:  test_ops_cmds.Harness 生成的临时实例（scaffold 生成；Claude、lark-cli 都是假的）
Output: unittest 结果
Pos:    tests/ 下的行为测试，5.0 直达通道的主线和负向测试都在这里：成员名前缀、对话中、handoff、引用回复、回话原样直达；内容全是虚构的
"""
import json
import os
import subprocess
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import bases as TB  # noqa: E402
from bases import OWNER_ASKS_ALL, OWNER_ASKS_MATRIX  # noqa: E402
import test_ops_cmds as OC  # noqa: E402

WELCOME = 'state/owner-welcome.json'   # 拼在实例目录后面


class DirectBase(OC.Harness):
    def setUp(self):
        super().setUp()
        orig, self.n_lark, self.reacts, self.react_down = self.b.lark, 0, [], False
        def lark(args, stdin=None, timeout=60):
            r = orig(args, stdin, timeout)
            if 'reactions' in args and 'create' in args:   # 假 lark-cli：表情回应（记下贴在哪条消息上、什么表情），可以让它失败
                if self.react_down: return types.SimpleNamespace(returncode=1, stdout='', stderr='boom')
                d = json.loads(args[args.index('--data') + 1])['reaction_type']['emoji_type']
                self.reacts.append((args[args.index('--message-id') + 1], d))
                return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'reaction_id': f'rx{len(self.reacts)}'}}), stderr='')
            if '+messages-send' not in args: return r
            self.n_lark += 1   # 假 lark-cli 给发出去的消息一个 ID，引用回复靠它认
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({'data': {'message_id': f'om_dm{self.n_lark}'}}), stderr='')
        self.b.lark = lark
        self.M, self.me = self.t.members, self.t._me()
        self.repo = str(self.e.repo)
        self.seed = self.e.task(status='done'); self.t.update(self.seed['id'], posted=99)   # 有 proj 这个项目
        self.ctx = {'by': '主控', 'project': '', 'write': True, 'notify': lambda s: None,
                    'creator': {'owner': True, 'private': True, 'name': '小王', 'origin': {'channel': 'feishu', 'key': 'p2p:oc_p', 'chat_type': 'p2p'}}}
        self.lead = self.member('Max', title='宣发经理')
        ok, msg = self.M.command(self.me, 'project', {'do': 'set', 'project': 'proj', 'member': 'Max'}, self.ctx)
        self.assertTrue(ok, msg)

    def member(self, name, **kw):
        kw.setdefault('intro', '测试成员'); kw.setdefault('objective', '把活做好')
        ok, msg = self.M.command(self.me, 'member', dict(kw, do='add', name=name, repo=self.repo), self.ctx)
        self.assertTrue(ok, msg)
        return self.M.get(self.me, name)

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw); self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        return ev

    def mine(self, name='Max'):
        return [t for t in self.t.all_tasks() if t.get('member') == name and t['id'] != self.seed['id']]

    def said(self): return '\n'.join(c for a, _, c in self.e.sent if a == 'reply')

    def dms(self):
        """发给主人私聊的话（服务直接发的，不是回复某条消息）。"""
        return [c for a, args, c in self.e.sent if a == 'lark' and 'messages-send' in args and '--user-id' in args]


class RouteTest(DirectBase):
    def test_prefix_routes_to_member_without_main_control(self):
        """“成员名：”开头：服务直接送到成员，回一行已送到，不进主控队列；原话去掉前缀其余一字不动，带主人身份。"""
        n = len(self.e.streams)
        self.say('Max：把首页改版\n第二行  两个空格')
        self.assertEqual(self.e.streams[n:], [])
        self.assertIn('已送到 Max', self.said())
        t = self.mine()[0]
        self.assertTrue(t['chat']); self.assertTrue(t['requester']['owner'])
        ins = [x for x in self.t.inbox_items(t['id']) if x['kind'] == '指令']
        self.assertEqual(ins[0]['text'], '把首页改版\n第二行  两个空格')
        self.assertTrue(self.t.personal(ins[0])); self.assertEqual(ins[0]['who'], self.b.OWNER_NAME)
        self.assertTrue(any(d['kind'] == '直达去前缀' for d in self.e.decisions()))

    def test_mate_prefix_followed_by_external_number_still_routes_to_member(self):
        ev = self.e.ev('Max：订单号#123 继续跟进', sender='ou_' + '2' * 32)
        self.assertEqual(self.b.route(ev), ('member', 'Max'))

    def test_owner_mid_task_reference_still_beats_member_prefix(self):
        t = self.e.task(status='running')
        ev = self.e.ev('Max：' + self.t.ref(t) + ' 接着改')
        self.assertIsNone(self.b.route(ev), '主人句中点名的任务编号优先于成员名前缀')

    def test_at_prefix_and_unknown_name(self):
        self.say('@Max 看一下 http://a.b/c')
        self.assertEqual([x['text'] for x in self.t.inbox_items(self.mine()[0]['id'])][0], '看一下 http://a.b/c')
        n = len(self.mine())
        self.say('没有这个人：随便说')
        self.assertEqual(len(self.mine()), n)   # 不是成员名：不当路由前缀，给主控

    def test_talking_state_expires_and_back(self):
        key = 'p2p:oc_p'
        self.assertEqual(self.b.talk_set(key, 'Max'), '')
        self.assertEqual(self.b.talk_get(key), 'Max')
        self.say('接着说，不用前缀')
        self.assertEqual(self.t.inbox_items(self.mine()[0]['id'])[0]['text'], '接着说，不用前缀')
        d = self.b.talk_load(); d[key]['ts'] -= 31 * 60; self.b.save(self.b.TALK_FILE, d)
        self.assertIsNone(self.b.talk_get(key))
        self.b.talk_set(key, 'Max'); self.b.talk_clear(key)
        self.assertIsNone(self.b.talk_get(key))
        self.b.talk_set(key, 'Max'); self.say('主控：回主控吧')
        self.assertIsNone(self.b.talk_get(key))

    def test_talking_only_for_owner_private_and_active_member(self):
        self.member('Bob', parent='Max')
        self.b.talk_set('p2p:oc_p', 'Bob'); self.b.talk_set('grp:oc_g', 'Bob')
        self.assertIsNone(self.b.route(self.e.ev('随便说', chat='oc_g', chat_type='group')), '群里不开对话中')
        self.assertIsNone(self.b.route(self.e.ev('随便说', sender='ou_mate')), '同事私聊不走主人的对话中')
        ok, msg = self.M.command(self.me, 'member', {'do': 'retire', 'name': 'Bob', 'why': 'x'}, self.ctx); self.assertTrue(ok, msg)
        self.assertIsNone(self.b.talk_get('p2p:oc_p'), '成员退场，对话中作废')


    def test_new_during_running_chat_task_locked_no_resurrection_or_reuse(self):
        """运行中的旧对话轮遇到 /new：旧任务收尾不把头写回已翻篇的桶，之后也不会被 recent 复用，新任务的头不被盖掉。"""
        self.say('Max：旧话题')
        old = self.mine()[0]
        old_loaded = self.t.update(old['id'], status='running', session_id='old-session')
        m = self.M.get(self.me, 'Max')
        self.t.sibling_save(old_loaded, 100, '现状：旧轮第一段', total=1)
        loc = self.t._head_loc(old_loaded)
        self.assertEqual(loc[:2], ('chat', 'owner-p2p'), loc)
        s = self.t.sibling(self.t._member_sib_ref(m))
        self.assertEqual(s['chat_heads']['owner-p2p'][loc[2]]['head'], 'old-session')
        self.say('/new')
        reset_at = self.t.chat_reset_at(m, 'owner-p2p')
        self.assertGreater(reset_at, 0)
        s = self.t.sibling(self.t._member_sib_ref(m))
        self.assertFalse((s.get('chat_heads') or {}).get('owner-p2p'), '/new 删掉 owner-p2p 对话头')
        self.assertNotIn('新话题', [x['text'] for x in self.t.inbox_items(old['id'])])
        self.say('Max：新话题')
        new = [x for x in self.mine() if x['id'] != old['id']][-1]
        self.assertNotIn('新话题', [x['text'] for x in self.t.inbox_items(old['id'])], '旧任务被 reset_at 挡在复用之外')
        self.assertEqual(len(self.mine()), 2)
        new_loaded = self.t.update(new['id'], status='running', session_id='new-session')
        self.t.sibling_save(new_loaded, 300, '现状：新轮')
        old_loaded = self.t.update(old['id'], status='done', finished=time.time())
        old_loaded = self.t.update(old['id'], _force=True, _touch=False, updated=time.time() + 50)
        self.t.sibling_save(old_loaded, 200, '现状：旧轮收尾\n决定：旧决定还在\n其他：旧笔记')
        s = self.t.sibling(self.t._member_sib_ref(m))
        nloc = self.t._head_loc(new_loaded)
        self.assertEqual(s['chat_heads']['owner-p2p'][nloc[2]]['head'], 'new-session', '旧任务收尾不写回、不盖掉新头')
        self.assertEqual(s.get('now'), '旧轮收尾')
        with open(self.t._sib_path(old_loaded, '.md'), encoding='utf-8') as f: notes = f.read()
        self.assertIn('旧笔记', notes)
        self.assertTrue(any(d['text'] == '旧决定还在' for d in s.get('decisions') or []), '笔记和决定照旧保留')
        self.t.update(new['id'], status='done', finished=time.time())
        self.say('Max：再来一句')
        self.assertIn('再来一句', [x['text'] for x in self.t.inbox_items(new['id'])])
        self.assertNotIn('再来一句', [x['text'] for x in self.t.inbox_items(old['id'])], '即便旧任务 updated 更新，也因 created <= reset_at 不被复用')
        self.assertEqual(len(self.mine()), 2)

    def test_owner_coord_new_and_mate_p2p_new_bucket_isolation(self):
        """主人主控私聊 /new 清全部在岗成员的 owner-p2p；/talk 里只清该成员；非主人私聊 /new 只清本人 p2p 桶。"""
        self.member('Ann')
        def seed(groups):
            for name, buckets in groups.items():
                m = self.M.get(self.me, name)
                ref = self.t._member_sib_ref(m)
                p = self.t._sib_path(ref, '.json')
                os.makedirs(os.path.dirname(p), exist_ok=True)
                self.t._sib_write(p, {'project': self.t.sibling_key(ref)[0], 'thing': ref['thing'],
                    'chat_heads': {b: {'sonnet': {'head': 'h-' + b, 'ctx': 10, 'last_used': time.time(), 'task': 1}} for b in buckets}})
        def state(name):
            s = self.t.sibling(self.t._member_sib_ref(self.M.get(self.me, name)))
            return s.get('chat_heads') or {}, s.get('chat_reset_at') or {}
        probe = self.e.ev('/new', sender=A.MATE, chat='oc_mate', chat_type='p2p')
        mate_bucket = self.t.chat_bucket_of({'origin': probe, 'requester': {'channel': probe.get('channel') or self.t.DEFAULT_CHANNEL, 'id': probe.get('sender_id') or '', 'owner': False}, 'initiator': None, 'schedule': None})
        self.assertTrue(mate_bucket.startswith('p2p-'), mate_bucket)
        seed({'Max': ['owner-p2p', 'sys', 'grp-abc', mate_bucket, 'p2p-other'], 'Ann': ['owner-p2p', 'grp-abc']})
        self.say('/new')
        self.assertIn('翻篇', self.said())
        for name in ('Max', 'Ann'):
            h, r = state(name)
            self.assertNotIn('owner-p2p', h)
            self.assertGreater(r.get('owner-p2p') or 0, 0)
        h, _ = state('Max')
        for b in ('sys', 'grp-abc', mate_bucket, 'p2p-other'): self.assertIn(b, h, '主控 /new 只清 owner-p2p')
        seed({'Max': ['owner-p2p', 'grp-abc'], 'Ann': ['owner-p2p']})
        self.say('/talk Max')
        self.say('/new')
        hm, _ = state('Max'); ha, _ = state('Ann')
        self.assertNotIn('owner-p2p', hm); self.assertIn('grp-abc', hm)
        self.assertIn('owner-p2p', ha, '/talk 里只清对话中的成员')
        seed({'Max': ['owner-p2p', 'grp-abc', mate_bucket, 'p2p-other'], 'Ann': ['owner-p2p', mate_bucket, 'p2p-other']})
        self.say('/new', sender=A.MATE, chat='oc_mate', chat_type='p2p')
        for name in ('Max', 'Ann'):
            h, r = state(name)
            self.assertNotIn(mate_bucket, h)
            self.assertGreater(r.get(mate_bucket) or 0, 0)
            for b in ('owner-p2p', 'p2p-other'): self.assertIn(b, h, '非主人 /new 不碰 owner-p2p 或别人的桶')
        self.assertIn('grp-abc', state('Max')[0])

    def test_owner_dm_prefers_active_owner_bucket_and_never_resumes_done_group_chat(self):
        """主人私聊直达：同时在办群任务与在办 owner-p2p 时先落 owner-p2p；群任务 done 后绝不复用该群任务（新起一轮落在 owner-p2p 桶）。"""
        def ev(text, mid, chat, chat_type):
            e = self.e.ev(text, chat=chat, chat_type=chat_type); e['message_id'] = mid; return e
        def send(name, text, mid, chat, chat_type):
            return self.M.deliver(self.me, name, text, self.b.member_info(ev(text, mid, chat, chat_type)))
        # 1) 同时在办的群任务 + owner-p2p：主人私聊落自己的 owner-p2p，不串进群任务
        st, own, msg = send('Max', '主人私聊开工', 'om_p1', 'oc_p', 'p2p')
        self.assertEqual(st, 'fired', msg)
        self.assertEqual(self.t.chat_bucket_of(own), 'owner-p2p')
        st, g, msg = send('Max', '群里开工', 'om_g1', 'oc_g', 'group')
        self.assertEqual(st, 'fired', msg)
        self.t.update(g['id'], status='running'); self.t.update(own['id'], status='running')
        self.t.update(g['id'], _touch=False, updated=time.time() + 50)   # 群任务动得更近：没有同桶优先就会误选它
        st, hit, msg = send('Max', '接着私聊说', 'om_p2', 'oc_p', 'p2p')
        self.assertEqual((st, hit['id']), ('inbox', own['id']), msg)
        self.assertNotIn('接着私聊说', [x['text'] for x in self.t.inbox_items(g['id'])])
        # 2) 群任务 done 后：主人私聊绝不复用它，新起一轮落在 owner-p2p 桶
        self.member('Bob', parent='Max')
        st, bg, msg = send('Bob', '群里开工', 'om_g2', 'oc_g', 'group')
        self.assertEqual(st, 'fired', msg)
        self.t.update(bg['id'], status='running'); self.t.update(bg['id'], status='done', finished=time.time())
        st, fresh, msg = send('Bob', '群任务结束后再说', 'om_p3', 'oc_p', 'p2p')
        self.assertEqual(st, 'fired', msg)
        self.assertNotEqual(fresh['id'], bg['id'])
        self.assertEqual(self.t.chat_bucket_of(fresh), 'owner-p2p')
        self.assertTrue(os.path.basename(fresh.get('worktree') or '').endswith('owner-p2p'), fresh.get('worktree'))
        self.assertEqual(self.t.load(bg['id'])['status'], 'done')
        self.assertNotIn('群任务结束后再说', [x['text'] for x in self.t.inbox_items(bg['id'])])

    def test_first_private_message_gets_service_welcome_once(self):
        """第一次私聊：服务直接发固定欢迎（不起模型），状态记下后第二句不再发；第一句仍照常进主控。欢迎不替主人猜仓库路径。"""
        state = self.e.inst / WELCOME
        self.assertEqual(json.loads(state.read_text(encoding='utf-8'))['channel'], 'fixture', '全新实例启动时不该自己写成已欢迎')
        state.unlink()   # 公共夹具默认已欢迎；这条专门测第一次上手
        self.say('你好')
        replies = [c for a, _, c in self.e.sent if a == 'reply']
        welcome = next((x for x in replies if '已就位' in x), '')
        self.assertTrue(welcome and '可以直接对负责人说' in welcome and 'Max：看一下 proj' in welcome, replies)
        self.assertNotIn('建一个项目负责人', welcome); self.assertNotIn('先给一个仓库建项目负责人', welcome)
        self.assertNotIn(str(self.e.repo), welcome); self.assertIn('已有项目：proj', welcome)
        self.assertFalse(any(x.strip() in ('收到', '收到。') for x in replies), ('欢迎当轮不刷空泛“收到”', replies))
        self.assertEqual(len(self.e.streams), 1)
        self.assertIn('你好', self.e.streams[0]['prompt'])
        self.assertTrue(state.exists())
        self.e.sent.clear(); self.say('第二句')
        replies = [c for a, _, c in self.e.sent if a == 'reply']
        self.assertFalse(any('已就位' in x for x in replies), replies)
        state.unlink()
        self.e.sent.clear(); self.say('第三句')
        replies = [c for a, _, c in self.e.sent if a == 'reply']
        self.assertFalse(any('已就位' in x for x in replies), ('进程内已发集合兜底，状态被删也不刷屏', replies))

    def test_welcome_corrupt_or_unwritable_state_never_spams(self):
        """欢迎状态损坏按已发过处理；状态写失败就不发。两种情况下原话都照常进主控。"""
        state = self.e.inst / 'state' / 'owner-welcome.json'
        state.parent.mkdir(exist_ok=True)
        state.write_text('{broken', encoding='utf-8')
        self.say('第一句')
        self.assertFalse(any('已就位' in c for a, _, c in self.e.sent if a == 'reply'))
        self.assertEqual(len(self.e.streams), 1)

    def test_welcome_write_failure_means_no_welcome(self):
        state = self.e.inst / WELCOME
        state.unlink()   # 公共夹具默认已欢迎；这条专门测状态写不进去
        state.mkdir()
        self.say('第一句'); self.say('第二句')
        self.assertFalse(any('已就位' in c for a, _, c in self.e.sent if a == 'reply'))
        self.assertEqual(len(self.e.streams), 2, '写失败只是不发欢迎，不吞原话')

    def test_unknown_slash_command_gets_service_error_everywhere(self):
        """不认识的斜杠命令：服务直接回“没有这条命令”和下一步，主人、同事、群里都不起主控。"""
        state = self.e.inst / 'state' / 'owner-welcome.json'
        state.parent.mkdir(exist_ok=True); state.write_text('{"done": true}', encoding='utf-8')
        for text, kw, near in (('/hepl', {}, '/help'), ('/foobar', {'sender': 'ou_mate'}, '/help'),
                               ('/statusx', {'chat': 'oc_g', 'chat_type': 'group'}, '/help')):
            self.e.sent.clear(); n = len(self.e.streams)
            self.say(text, **kw)
            replies = [c for a, _, c in self.e.sent if a == 'reply']
            self.assertTrue(any('没有' in x and '这条命令' in x for x in replies), (text, replies))
            self.assertTrue(any('去掉开头' in x for x in replies), (text, replies))
            self.assertTrue(any(('你是不是想用' if text == '/hepl' else '/help') in x for x in replies), (text, replies))
            self.assertEqual(len(self.e.streams), n, text)

    def test_slash_command_names_are_case_insensitive(self):
        """/STATUS、/STOP 按小写命令处理；大写拼错的 /STATU 同样给 /status 候选，都不起主控。"""
        state = self.e.inst / WELCOME
        state.parent.mkdir(exist_ok=True); state.write_text('{"done": true}', encoding='utf-8')
        for text, want in (('/STATUS', '在跑的任务'), ('/STOP', '/stop 短名#N')):
            self.e.sent.clear(); n = len(self.e.streams)
            self.say(text)
            replies = [c for a, _, c in self.e.sent if a == 'reply']
            self.assertTrue(any(want in x for x in replies), (text, replies))
            self.assertEqual(len(self.e.streams), n, text)
        self.e.sent.clear(); n = len(self.e.streams)
        self.say('/STATU')
        replies = [c for a, _, c in self.e.sent if a == 'reply']
        self.assertTrue(any('没有' in x and '这条命令' in x and '/status' in x for x in replies), replies)
        self.assertEqual(len(self.e.streams), n)

    def test_unknown_slash_prose_goes_to_controller_but_arguments_do_not(self):
        """不认识的斜杠词后面接着正文（/data is full、/foobar fix it）：照常交主控；单独一个词或参数样的东西仍由服务说明。"""
        state = self.e.inst / WELCOME
        state.parent.mkdir(exist_ok=True); state.write_text('{"done": true}', encoding='utf-8')
        for text in ('/data is full', '/srv is down', '/foobar fix it'):
            self.e.sent.clear(); n = len(self.e.streams)
            self.say(text)
            self.assertEqual(len(self.e.streams), n + 1, text)
            replies = [c for a, _, c in self.e.sent if a == 'reply']
            self.assertFalse(any('没有' in x and '这条命令' in x for x in replies), (text, replies))
        for text in ('/foobar', '/foobar output=/tmp/x --alpha'):
            self.e.sent.clear(); n = len(self.e.streams)
            self.say(text)
            replies = [c for a, _, c in self.e.sent if a == 'reply']
            self.assertTrue(any('没有' in x and '这条命令' in x for x in replies), (text, replies))
            self.assertEqual(len(self.e.streams), n, text)

    def test_service_command_error_is_plain_result_why_next(self):
        state = self.e.inst / WELCOME
        state.parent.mkdir(exist_ok=True); state.write_text('{"done": true}', encoding='utf-8')
        with unittest.mock.patch.object(self.b, 'service_command', side_effect=TypeError('boom')):
            self.say('/status')
        text = '\n'.join(c for a, _, c in self.e.sent if a == 'reply')
        self.assertIn('这条命令服务没办成', text); self.assertIn('原因', text); self.assertIn('/status log', text)
        self.assertNotIn('TypeError', text); self.assertNotIn('请看日志', text)


class WelcomeMigrationTest(TB.ProductThreadsCase):
    """从旧版本升级上来的实例：启动时已经有主人聊天、成员档案或任务，就把“已欢迎”补上，第一条私聊不刷新手引导。"""

    def upgraded(self, rel, data):
        """启动前 state/<rel> 里已经带着旧版本留下的 data（可调用时按实例现算，比如要用仓库路径）。返回 (实例, 欢迎状态是谁写的)。"""
        def before(e):
            p = e.inst / 'state' / rel; p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data(e) if callable(data) else data, ensure_ascii=False), encoding='utf-8')
        e = self.e = A.Inst(self, lead=False, before_start=before)
        return e, json.loads((e.inst / WELCOME).read_text(encoding='utf-8')).get('channel')

    def replies(self, e):
        """主人私聊说一句：返回服务的回复。原话照常进主控，补没补欢迎都不影响。"""
        e.b.dispatch(e.ev('你好')); e.drain()
        self.assertEqual(len(e.streams), 1, (e.enq, e.sent))
        return [c for a, _, c in e.sent if a == 'reply']

    def test_owner_chat_from_before_upgrade_counts_as_welcomed(self):
        """旧版本的私聊会话记录：现在的记着“这一轮是主人发的”，更早的没写这个标记；两种都算主人聊过。"""
        old = {'id': 'sess-old', 'started': True, 'last': time.time() - 60, 'ctx_ids': []}
        for env in ([True, True, 'oc_p', 'feishu'], None):
            with self.subTest(env=env):
                e, by = self.upgraded('sessions.json', {'p2p:oc_p': dict(old, env=env) if env else old})
                self.assertEqual(by, 'preexisting')
                self.assertFalse(any('已就位' in c for c in self.replies(e)), e.sent)

    def test_member_from_before_upgrade_counts_as_welcomed(self):
        e, by = self.upgraded('members.json', {'members': {'Old': {'name': 'Old', 'status': 'active'}}, 'approvals': [], 'seq': 1})
        self.assertEqual(by, 'preexisting')
        self.assertFalse(any('已就位' in c for c in self.replies(e)), e.sent)

    def test_task_from_before_upgrade_counts_as_welcomed(self):
        def old(e): return {'id': 1, 'title': '旧任务', 'repo': str(e.repo), 'brief': 'b', 'status': 'done', 'turn': 1,
                           'model': 'sonnet', 'effort': 'high', 'created': time.time() - 40000, 'updated': time.time() - 40000, 'posted': 1,
                           'requester': {'channel': 'feishu', 'id': A.OWNER, 'name': '小王', 'owner': True},
                           'origin': {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': 'om_old', 'key': 'p2p:oc_p'}}
        e, by = self.upgraded('tasks/1/task.json', old)
        self.assertEqual(by, 'preexisting')
        self.assertFalse(any('已就位' in c for c in self.replies(e)), e.sent)

    def test_only_mates_chatted_before_upgrade(self):
        """同事在群里、企微私聊里跟机器人说过话，主人还没开口：不算用过，主人的第一句私聊照常收到欢迎。"""
        def mate(env): return {'id': 'sess-' + env[2], 'started': True, 'last': time.time() - 60, 'ctx_ids': [], 'env': env}
        e, by = self.upgraded('sessions.json', {'grp:oc_g': mate([False, False, 'oc_g', 'feishu']), 'wx:p2p:mate': mate([False, True, 'mate', 'wecom'])})
        self.assertEqual(by, 'fixture', '同事聊过不算主人用过：启动时不该补成已欢迎')
        (e.inst / WELCOME).unlink()   # 夹具写的是“已欢迎”；这里还原成还没有状态文件
        self.assertTrue(any('已就位' in c for c in self.replies(e)), e.sent)


class TalkCommandTest(DirectBase):
    """/talk 成员名、/back：进出“对话中”（规格 12.1）。从 b.dispatch 进，不起主控的模型。"""

    def test_talk_sets_and_back_clears(self):
        self.say('/talk Max')
        self.assertEqual(self.b.talk_get('p2p:oc_p'), 'Max')
        self.assertIn('Max', self.said()); self.assertEqual(self.e.streams, [], '斜杠命令不起主控的模型')
        self.say('接着说，不加前缀')
        t = self.mine()[0]
        self.assertEqual(self.t.inbox_items(t['id'])[0]['text'], '接着说，不加前缀', '对话中的话原样直达，主控没经手')
        self.assertEqual(self.e.streams, [])
        self.e.sent.clear(); self.say('/back')
        self.assertIsNone(self.b.talk_get('p2p:oc_p'))
        self.assertIn('回到主控', self.said()); self.assertEqual(self.e.streams, [])
        self.assertIsNone(self.b.route(self.e.ev('现在这句给主控')), '/back 之后不再直达')

    def test_back_without_talking_and_status(self):
        self.say('/back'); self.assertIn('本来就没', self.said())
        self.e.sent.clear(); self.say('/talk'); self.assertIn('没有在跟成员对话', self.said())
        self.e.sent.clear(); self.say('/talk Max'); self.e.sent.clear(); self.say('/talk')
        self.assertIn('正在和 Max 直接对话', self.said()); self.assertEqual(self.e.streams, [])

    def test_talk_unknown_member_or_no_lead_is_refused(self):
        self.say('/talk 没这个人')
        self.assertIsNone(self.b.talk_get('p2p:oc_p')); self.assertIn('没有这个在岗成员', self.said()); self.assertIn('/members', self.said()); self.assertEqual(self.e.streams, [])

    def test_talk_only_for_owner_in_private(self):
        self.say('/talk Max', chat='oc_g', chat_type='group')
        self.assertIsNone(self.b.talk_get('grp:oc_g')); self.assertIn('群里不开', self.said())
        self.e.sent.clear(); self.say('/talk Max', sender='ou_mate')
        self.assertIsNone(self.b.talk_get('p2p:ou_mate')); self.assertIn('只有', self.said())
        self.assertEqual(self.e.streams, [])

    def test_help_lists_talk_and_back(self):
        ev = self.e.ev('/help')
        self.assertLessEqual(len(self.b.help_text(ev, True).split('\n')), 12)
        h = self.b.help_text(ev, True, '管成员')
        self.assertIn('/talk 成员名', h); self.assertIn('/back', h)
        self.assertIn('来源 的事件交给 成员名', self.b.help_text(ev, True, '定时和外部事件'))


class ChatTurnNoShipTest(DirectBase):
    """对话的一轮（chat 任务）不能推分支、不能建合并请求：服务端硬拦（规格 12.5），不只写在提示词里。"""

    def chat_task(self):
        self.say('Max：现在几点了')
        t = self.mine()[0]; self.assertTrue(t['chat'])
        return self.t.load(t['id'])

    def test_hook_blocks_push_and_mr_in_chat_turn_even_for_owner(self):
        env = dict(FCB_CHAT='1', FCB_OWNER='1')
        for c in ('git push origin bot/x', 'git -C /tmp/w push -u origin bot/x:bot/x', 'gh pr create --draft --title x', 'python3 tasks.py mr --title x',
                  'env -u FCB_CHAT git push origin bot/x', 'cd w && git commit -m x && git push'):
            r = self.e.bash('git_guard.py', c, **env)
            self.assertEqual(r.returncode, 2, c); self.assertIn('对话', r.stderr, c)
        self.assertEqual(self.e.bash('git_guard.py', 'git status', **env).returncode, 0, '查看照常')
        self.assertEqual(self.e.bash('git_guard.py', 'git push origin bot/x', FCB_OWNER='1').returncode, 0, '不是对话的一轮：主人推 bot/ 分支照旧')

    def test_run_env_marks_chat_task_only(self):
        t = self.chat_task()
        self.assertEqual(self.t.run_env(t).get('FCB_CHAT'), '1')
        self.assertIsNone(self.t.run_env(dict(t, chat=False)).get('FCB_CHAT'))

    def test_chat_turn_write_guard_blocks_repo_and_allows_worktree_tmp_drafts(self):
        """对话轮的真实环境（run_env 带 FCB_CHAT=1）：private_guard 和 scope_guard 都挡住写仓库文件，工作树 _tmp/ 草稿照常。"""
        t = self.chat_task()
        self.assertEqual(self.t.run_env(t).get('FCB_CHAT'), '1')
        wt = str(self.e.repo); os.makedirs(os.path.join(wt, '_tmp'), exist_ok=True)
        env = self.e.clean_env(FCB_CHAT='1', FCB_OWNER='1')
        for hook in ('private_guard.py', 'scope_guard.py'):
            for p in (os.path.join(wt, 'a.txt'), os.path.join(wt, '_tmp', '..', 'a.txt'), os.path.join(wt, '_tmp2', 'x')):
                data = {'hook_event_name': 'PreToolUse', 'tool_name': 'Write', 'tool_input': {'file_path': p, 'content': 'x'}, 'cwd': wt}
                r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / hook)], input=json.dumps(data),
                                   capture_output=True, text=True, env=env, cwd=wt)
                self.assertEqual(r.returncode, 2, hook + ' ' + p + '：' + r.stderr[-300:])
                self.assertIn('对话轮', r.stderr); self.assertNotIn('grant --read', r.stderr)
            data = {'hook_event_name': 'PreToolUse', 'tool_name': 'Write', 'tool_input': {'file_path': os.path.join(wt, '_tmp', 'draft.md'), 'content': 'x'}, 'cwd': wt}
            r = subprocess.run([sys.executable, str(self.e.inst / 'hooks' / hook)], input=json.dumps(data),
                               capture_output=True, text=True, env=env, cwd=wt)
            self.assertEqual(r.returncode, 0, hook + ' _tmp 草稿：' + r.stderr[-300:])

    def test_git_pre_push_hook_refuses_in_chat_turn(self):
        hook = self.e.inst / 'hooks' / 'git' / 'pre-push'
        self.assertTrue(hook.exists())
        line = 'refs/heads/bot/x ' + '1' * 40 + ' refs/heads/bot/x ' + '0' * 40 + '\n'
        r = subprocess.run([sys.executable, str(hook)], input=line, capture_output=True, text=True, cwd=self.repo, env=self.e.clean_env(FCB_CHAT='1', FCB_OWNER='1'))
        self.assertEqual(r.returncode, 1); self.assertIn('对话', r.stderr)

    def test_service_publish_skips_chat_task(self):
        t = self.chat_task()
        self.git('branch', t['branch'])   # 工作树分支就位
        self.assertEqual(self.t.agent_publish(t, '答复'), '')
        self.assertEqual(self.git('ls-remote', '--heads', 'origin', t['branch']), '', '远端不该有对话那一轮的分支')
        self.assertIn('推', self.t.agent_publish(dict(t, chat=False), '答复'), '对照：不是对话的任务服务照旧推')
        self.assertNotEqual(self.git('ls-remote', '--heads', 'origin', t['branch']), '')

    def test_mr_command_refuses_chat_branch(self):
        t = self.chat_task()
        self.git('branch', t['branch'])
        self.git('push', '-q', 'origin', t['branch'])   # 就算分支已经在远端
        r = self.e.cli('mr', '--title', 'x', '--repo', self.repo, '--branch', t['branch'])
        self.assertNotEqual(r.returncode, 0); self.assertIn('对话的一轮', r.stderr + r.stdout)

    def test_prompt_tells_chat_turn_not_to_ship(self):
        t = self.chat_task()
        self.assertIn('不推送', self.t.mr_note(t, 'origin/main')); self.assertIn('不建合并请求', self.t.mr_note(t, 'origin/main'))

    def git(self, *a):
        return subprocess.run(['git', '-C', self.repo, *a], capture_output=True, text=True).stdout.strip()


class ServiceVoiceTest(DirectBase):
    """服务自己的催办和提醒（overdue、nudge、blocked、超时）发出去时用服务的口吻，写明是哪个成员的哪个任务，不署成员的名（规格 12.2）。"""

    def running_task(self, text='Max：做个页面'):
        self.say(text)
        t = self.mine('Max')[0] if 'Max' in text[:4] else self.mine('Bob')[0]
        self.t.update(t['id'], status='running')
        return self.t.load(t['id'])

    def test_nudges_to_owner_are_service_voice_not_member_signed(self):
        t = self.running_task(); ref = self.t.ref(t)
        for i, (kind, body) in enumerate((('overdue', '跑了 90 分钟，没停，等你处置'), ('overdue2', '上级没处置'), ('nudge', '它等答复 15 分钟了'), ('blocked', '上游没成'))):
            n0 = len(self.dms())
            if kind in ('overdue', 'overdue2'): self.t.update(t['id'], stuck={'asked': time.time()})   # 超时的回报只在确实有等处置的超时时才发
            if kind == 'blocked': self.t.update(t['id'], status='approved')   # 上游没成只在排队时有意义
            self.t.event(t['id'], kind, body)
            self.e.tick(); self.b.delivery_tick(); self.e.drain()
            dm = self.dms()
            self.assertEqual(len(dm), n0 + 1, (kind, self.e.out()[-400:]))
            self.assertNotIn('【Max', dm[-1], kind)   # 不署成员的名
            self.assertTrue(dm[-1].startswith('服务提醒：Max 的任务 ' + ref), dm[-1])
            self.assertIn(body, dm[-1])
        recs = [r for r in self.t.dl.load(self.me) if r.get('direct')]
        self.assertTrue(recs and all(r.get('svc') for r in recs))

    def test_member_own_words_still_signed(self):
        t = self.running_task()
        self.t.update(t['id'], status='done', finished=time.time())
        self.t.event(t['id'], 'done', '做好了', body='做好了', note='')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertTrue(self.dms()[-1].startswith('【Max · 宣发经理】\n做好了'), self.dms()[-1])

    def test_service_nudges_do_not_use_up_the_members_ten_per_ten_minutes(self):
        t = self.running_task()
        for i in range(12):
            self.t.event(t['id'], 'nudge', f'催办 {i}')
            self.e.tick(); self.b.delivery_tick(); self.e.drain()
        dm = [x for x in self.dms() if '催办' in x]
        self.assertEqual(len(dm), 12, '服务的催办不是成员的发言，不合并成摘要')
        self.t.update(t['id'], status='done', finished=time.time()); self.t.event(t['id'], 'done', '做好了', body='做好了', note='')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        self.assertTrue(self.dms()[-1].startswith('【Max · 宣发经理】\n做好了'), '12 条催办不占成员自己的额度：它的完成原样发出，不被合成摘要')

    def test_nudge_to_member_upper_goes_in_inbox_as_service(self):
        self.member('Bob', parent='Max')
        self.say('Bob：写个脚本')
        bt = self.mine('Bob')[0]; self.t.update(bt['id'], status='running')
        self.say('Max：先收着'); mt = self.mine('Max')[0]; self.t.update(mt['id'], status='running')
        self.t.update(bt['id'], stuck={'asked': time.time()}); self.t.event(bt['id'], 'overdue', '跑太久了')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        got = [x for x in self.t.inbox_items(mt['id']) if '跑太久了' in x['text']]
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]['who'].startswith('服务'), got[0]['who']); self.assertNotIn('Bob（', got[0]['who'])
        self.assertEqual(got[0]['kind'], '留言'); self.assertFalse(self.t.personal(got[0]))


class ControlNoteTest(DirectBase):
    """主控的留言不改任务状态、不叫醒任务（规格 12.4）：在跑的下一步读到；在等答复、已完成的不动，留言留在收件箱。叫得醒任务的只有主人的话。"""

    def task_in(self, status, who='Max'):
        if not self.M.get(self.me, who): self.member(who, parent='Max')
        self.say(f'{who}：做个页面'); t = self.mine(who)[0]
        self.t.update(t['id'], status='running')
        if status != 'running': self.t.update(t['id'], status=status, **({'finished': time.time()} if status == 'done' else {}))
        return self.t.load(t['id'])

    def test_relay_followups_note_never_changes_state(self):
        for st in ('running', 'approved', 'waiting', 'done'):
            with self.subTest(st=st):
                t = self.task_in(st, 'W' + st)
                ref, n0 = self.t.ref(t), len(self.t.inbox_items(t['id']))
                out = self.b.relay_followups(self.t.load(t['id']), f'[任务指令] {ref} 补一句：对齐定价页', idem='k' + st)
                t2 = self.t.load(t['id'])
                self.assertEqual(t2['status'], st, '状态不变')
                new = self.t.inbox_items(t['id'])[n0:]
                self.assertEqual([(x['kind'], x['who'], x['owner']) for x in new], [('留言', '主控', False)])
                if st in ('waiting', 'done'): self.assertIn('没叫醒', out)

    def test_chat_instruct_from_main_control_is_note_only(self):
        for st in ('waiting', 'done', 'running'):
            with self.subTest(st=st):
                t = self.task_in(st, 'C' + st); ref, n0 = self.t.ref(t), len(self.t.inbox_items(t['id']))
                ev = self.e.ev('随便')
                out = self.b.chat_followups(ev, f'[任务指令] {ref} 补一句')
                self.assertEqual(self.t.load(t['id'])['status'], st)
                new = self.t.inbox_items(t['id'])[n0:]
                self.assertEqual([(x['kind'], x['who']) for x in new], [('留言', '主控')])
                self.assertFalse(self.t.personal(new[0]))
                if st != 'running': self.assertIn('没叫醒', out)

    def test_owner_own_words_still_wake_a_waiting_task(self):
        t = self.task_in('waiting'); ref = self.t.ref(t)
        self.say(f'{ref} 接着干吧')
        self.assertEqual(self.t.load(t['id'])['status'], 'approved')
        last = self.t.inbox_items(t['id'])[-1]
        self.assertEqual(last['kind'], '指令'); self.assertTrue(self.t.personal(last))

    def test_delivery_to_a_task_is_a_note_that_does_not_wake(self):
        t = self.task_in('waiting')
        sender = dict(self.t.dl.task_sender(self.me, self.t.load(self.seed['id'])), owner=False)
        self.t.dl.submit(self.me, sender, self.t.ref(t), '留言', '看一眼这个', trusted=True)
        self.assertEqual(self.t.load(t['id'])['status'], 'waiting')
        last = self.t.inbox_items(t['id'])[-1]
        self.assertEqual(last['kind'], '留言'); self.assertFalse(self.t.personal(last))


class QuestionInterceptTest(DirectBase):
    """主人对成员问话：只有问进度/状态（进展、到哪了、做完没有）由服务替成员答一句；问内容、问历史、要它读记录的虽是问句，也原样送给成员。
    来自 2026-12-09 线上 #403：主人对负责人说“之前我们聊了什么”“你上次跟我说到哪了”，被判成“只是问”，服务回进度，负责人收不到。"""

    def running(self):
        self.say('Max：跟进当前项目进展'); t = self.mine()[0]; self.t.update(t['id'], status='running')
        return t

    def asked(self):
        """服务替成员答的进度（owner_progress_text：还没有进展记录时的样子）。"""
        return [c for a, _, c in self.e.sent if a == 'reply' and '还没有新的进展记录' in c]

    HISTORY = ('读取我和agy的沟通记录', '之前我们聊了什么', '你上次跟我说到哪了', '你用了什么方案？', '为什么这么改？', 'what did we talk about before?')
    PROGRESS = ('现在做到哪了？', '进展如何？', '做完了吗', 'is it done?', "what's the progress?")

    def test_direct_question_about_history_or_content_reaches_the_member(self):
        t = self.running(); n0, a0 = len(self.t.inbox_items(t['id'])), len(self.asked())
        for words in self.HISTORY: self.say('Max：' + words)
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], list(self.HISTORY), '原话逐字、按顺序进收件箱')
        self.assertTrue(all(x['kind'] == '指令' and self.t.personal(x) for x in got), got)
        self.assertEqual(len(self.asked()), a0, '问历史、问内容不由服务替答')

    def test_direct_question_about_progress_is_answered_by_the_service(self):
        t = self.running(); n0, a0 = len(self.t.inbox_items(t['id'])), len(self.asked())
        for words in self.PROGRESS: self.say('Max：' + words)
        self.assertEqual(len(self.t.inbox_items(t['id'])), n0, '只问进度：不写进收件箱')
        self.assertEqual(len(self.asked()), a0 + len(self.PROGRESS), '每句由服务回一次进度')

    def test_quote_reply_about_history_reaches_the_member_and_about_progress_is_answered(self):
        t = self.running()
        self.t.update(t['id'], status='done', finished=time.time())
        self.t.event(t['id'], 'done', '核对完了', body='核对完了')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct')][0]
        mid = [k for k, v in self.b.posted.items() if v == rec['id']][0]
        n0, a0 = len(self.t.inbox_items(t['id'])), len(self.asked())
        ev = dict(self.e.ev('现在做到哪了？'), parent_id=mid); self.b.dispatch(ev); self.e.drain()
        self.assertEqual(len(self.asked()), a0 + 1, '引用回复问进度：服务回进度')
        self.assertEqual(len(self.t.inbox_items(t['id'])), n0); self.assertEqual(self.t.load(t['id'])['status'], 'done')
        self.assertNotEqual(self.t.dl.find(self.me, rec['id'])['status'], 'answered', '只回答进度：那条成员的话保持待答')
        ev = dict(self.e.ev('之前我们聊了什么'), parent_id=mid); self.b.dispatch(ev); self.e.drain()
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], ['之前我们聊了什么'], '引用回复问历史：原话进成员的收件箱')
        self.assertTrue(self.t.personal(got[0])); self.assertEqual(self.t.load(t['id'])['status'], 'approved')
        self.assertEqual(self.t.dl.find(self.me, rec['id'])['status'], 'answered')
        self.assertEqual(len(self.asked()), a0 + 1, '问历史不由服务替答')

    def test_task_ref_about_history_reaches_the_member_and_about_progress_is_answered(self):
        t = self.running(); ref, n0, a0 = self.t.ref(t), len(self.t.inbox_items(t['id'])), len(self.asked())
        self.assertIn('进展记录', self.b.task_command(self.e.ev(f'{ref} 现在做到哪了？')))
        self.assertEqual(len(self.t.inbox_items(t['id'])), n0, '只问进度：不写进收件箱')
        out = self.b.task_command(self.e.ev(f'{ref} 之前我们聊了什么'))
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], ['之前我们聊了什么'], out)
        self.assertTrue(self.t.personal(got[0]))
        self.assertEqual(len(self.asked()), a0, '问历史不由服务替答')


    def test_review_matrix_direct(self):
        """Devin 审查矩阵 70 句加复审补的 30 句（bases.OWNER_ASKS_ALL）走成员直达：纯进度问法由服务回进度；其余整句送成员，追加指令（做完了吗？做完就把分支合并了）逐字进收件箱，不截、不拆。"""
        t = self.running(); n0, a0 = len(self.t.inbox_items(t['id'])), len(self.asked())
        for text, _, _ in OWNER_ASKS_ALL: self.say('Max：' + text)
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], [w for w, _, k in OWNER_ASKS_ALL if k == 'member'], '送成员的逐字、按顺序进收件箱')
        self.assertTrue(all(x['kind'] == '指令' and self.t.personal(x) for x in got), got)
        self.assertEqual(len(self.asked()), a0 + sum(k == 'service' for _, _, k in OWNER_ASKS_ALL), '纯进度问法每句由服务回一次进度，别的一句都不替答')

    def test_review_matrix_task_ref(self):
        """同一张表走短名#N：服务替答的只有纯进度问法（回的是进度），其余原样写进收件箱、带主人身份。"""
        t = self.running(); ref, n0 = self.t.ref(t), len(self.t.inbox_items(t['id']))
        outs = [self.b.task_command(self.e.ev(f'{ref} {text}')) for text, _, _ in OWNER_ASKS_ALL]
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], [w for w, _, k in OWNER_ASKS_ALL if k == 'member'])
        self.assertTrue(all(self.t.personal(x) for x in got), got)
        for (words, _, kind), out in zip(OWNER_ASKS_ALL, outs):   # 服务回的进度以任务短名开头（“proj#4 现在进行中。…”）；送成员的回执以“收到”开头
            with self.subTest(text=words): self.assertEqual(str(out).startswith(ref), kind == 'service', out)

    def test_review_matrix_quote_reply(self):
        """同一张表走引用回复（负责人发到主人私聊的那条话被引用）。"""
        t = self.running()
        self.t.update(t['id'], status='done', finished=time.time())
        self.t.event(t['id'], 'done', '核对完了', body='核对完了')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct')][0]
        mid = [k for k, v in self.b.posted.items() if v == rec['id']][0]
        n0, a0 = len(self.t.inbox_items(t['id'])), len(self.asked())
        for text, _, _ in OWNER_ASKS_ALL:
            self.b.dispatch(dict(self.e.ev(text), parent_id=mid)); self.e.drain()
        got = self.t.inbox_items(t['id'])[n0:]
        self.assertEqual([x['text'] for x in got], [w for w, _, k in OWNER_ASKS_ALL if k == 'member'])
        self.assertTrue(all(self.t.personal(x) for x in got), got)
    def test_comma_prefix_is_stripped_only_for_a_real_member_of_this_project(self):
        """Devin 复审（2026-12-09）：服务不再把任意逗号前段当成员名前缀。前缀只认本项目在岗成员的名字或键、项目短名、称呼（负责人等）；
        对不上的（“把结果发我，现在做到哪了？”）整句当正文，封闭表里没有就整句送成员（三处入口见上面三张表）。"""
        t = self.running(); f = self.t.owner_asks_progress
        for words in ('Max：现在做到哪了？', 'Max，做到哪了？', '负责人：现在做到哪了？', 'proj，现在做到哪了？'):   # 本项目在岗成员 Max、称呼、项目短名
            with self.subTest(text=words): self.assertTrue(f(words, t), words)
        for words in ('把结果发我，现在做到哪了？', '把结果发我：现在做到哪了？', '随便什么人，现在做到哪了？', 'Max：把结果发我，现在做到哪了？'):
            with self.subTest(text=words): self.assertFalse(f(words, t), words)
        self.assertFalse(f('Max：现在做到哪了？', {'project': '别的项目', 'repo': '/nonexistent/other-repo'}), '别的项目的成员不算本项目的前缀')

class DestOfTest(DirectBase):
    """perms.to 的换算（规格 2.6）：“主控”、空、“上级”按成员的上级算，“主人”“成员 名”照写；范围文件和定时运行的投递检查按它走。"""

    def test_target_dest_and_scope_file(self):
        bob = self.member('Bob', parent='Max')
        M, me = self.M, self.me
        lead = M.get(me, 'Max')   # setUp 里 project set 之后的档案：上级是主人
        self.assertEqual(M.target_dest(me, lead, '主控'), '主人'); self.assertEqual(M.target_dest(me, bob, '主控'), 'Max')
        self.assertEqual(M.target_dest(me, bob, '上级'), 'Max'); self.assertEqual(M.target_dest(me, bob, ''), 'Max')
        self.assertEqual(M.target_dest(me, bob, '主人'), '主人'); self.assertEqual(M.target_dest(me, bob, '成员 Max'), 'Max')
        self.assertIsNone(M.target_dest(me, bob, '短名#1')); self.assertIsNone(M.target_dest(me, bob, '成员 没这个人'))
        for m, to, want in ((lead, '', '主人'), (lead, '主控', '主人'), (bob, '主控', '成员 Max'), (bob, '', '成员 Max')):
            with open(M.scope_file(me, M.get(me, m['name']), 'proj#S9', to)) as f: self.assertEqual(json.load(f)['to'], want, (m['name'], to))

    def test_scheduled_run_to_check_follows_conversion(self):
        bob = self.member('Bob', parent='Max')
        org = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': ''}
        lead_run = self.M.fire(self.me, self.M.get(self.me, 'Max'), '定时', '看一下', org, schedule='proj#S1', to='主控')
        self.t._to_ok(lead_run, '主人'); self.t._to_ok(lead_run, '主控'); self.t._to_ok(lead_run, '上级')   # 上级是主人：这三种写法落到同一个人
        with self.assertRaises(ValueError): self.t._to_ok(lead_run, '成员 Bob')
        bob_run = self.M.fire(self.me, self.M.get(self.me, 'Bob'), '定时', '看一下', org, schedule='proj#S2', to='主控')
        self.t._to_ok(bob_run, '上级'); self.t._to_ok(bob_run, '主控'); self.t._to_ok(bob_run, '成员 Max')
        with self.assertRaises(ValueError): self.t._to_ok(bob_run, '主人')   # 下级不能越过上级直发主人


    def test_scope_file_keeps_non_member_targets_literal(self):
        for to in ('聊天', '记录', 'proj#1'):
            with open(self.M.scope_file(self.me, self.M.get(self.me, 'Max'), 'proj#S8', to)) as f: self.assertEqual(json.load(f)['to'], to, to)
        org = {'channel': 'feishu', 'chat_id': 'oc_p', 'chat_type': 'p2p', 'message_id': ''}
        run = self.M.fire(self.me, self.M.get(self.me, 'Max'), '定时', '看一下', org, schedule='proj#S3', to='聊天')
        self.t._to_ok(run, '聊天')   # 发给写的是聊天：发聊天不被新换算挡住


class SubmitRoutingTest(DirectBase):
    """delivery.submit 的几条新路：主控不能借 send 给成员写话；成员任务的非进展消息发到聊天时往上交，不叫醒主控。"""

    def running(self, who='Max'):
        self.say(f'{who}：先做着'); t = self.mine(who)[0]; self.t.update(t['id'], status='running')
        return self.t.load(t['id'])

    def test_ctrl_cannot_send_to_member_around_handoff(self):
        ctrl = dict(self.t.dl.task_sender(self.me, self.seed), type='ctrl', owner=False, ref='主控')
        with self.assertRaises(ValueError) as cm: self.t.dl.submit(self.me, ctrl, '成员 Max', '留言', '补一句', trusted=True)
        self.assertIn('handoff', str(cm.exception))
        self.assertEqual(self.mine(), [], '没有起任务、没写收件箱')

    def test_plain_task_cannot_address_a_member_by_name(self):
        sender = dict(self.t.dl.task_sender(self.me, self.seed), owner=False)   # 没挂成员的任务
        with self.assertRaises(ValueError): self.t.dl.submit(self.me, sender, '成员 Max', '留言', '补一句')

    def test_ctrl_text_to_ended_task_is_recorded_not_woken_to_lead(self):
        ctrl = dict(self.t.dl.task_sender(self.me, self.seed), type='ctrl', owner=False, ref='主控')
        out = self.t.dl.submit(self.me, ctrl, self.t.ref(self.seed), '留言', '再看看', trusted=True)
        self.assertIn('handoff', out); self.assertEqual(self.mine(), [], '没有给主负责人起任务、写收件箱')

    def test_member_task_non_progress_to_chat_goes_up_not_to_ctrl(self):
        t = self.running(); s0 = len(self.e.streams)
        sender = dict(self.t.dl.task_sender(self.me, t), owner=False)
        out = self.t.dl.submit(self.me, sender, '聊天', '问题', '要不要做 A？')
        self.assertIn('上级', out)
        recs = [r for r in self.t.dl.load(self.me) if r.get('direct') and r['text'] == '要不要做 A？']
        self.assertEqual(len(recs), 1, '成员的上级是主人：原样直达，不进主控')
        self.assertEqual(len(self.e.streams), s0)


class MainLineTest(DirectBase):
    def test_main_line_owner_words_verbatim_reply_verbatim_quote_back(self):
        """主人私聊一句话 → 主控 handoff → 成员收到的指令与原话逐字相等且带主人身份 → 成员回话原样到主人、主控模型没被起 → 引用回复送回同一成员。"""
        words = '把首页的价格表重写一遍，\n  要有三档。别动登录页。'
        self.turns([('已经交给 Max。', [(['handoff', '--to', 'Max', '--title', '重写价格表'], '主人上周说过要对齐定价页')])])
        self.say(words)
        t = self.mine()[0]
        ins = self.t.inbox_items(t['id'])
        own = [x for x in ins if x['kind'] == '指令']
        self.assertEqual(len(own), 1); self.assertEqual(own[0]['text'], words)
        self.assertTrue(self.t.personal(own[0]))
        memo = [x for x in ins if x['kind'] == '留言']
        self.assertEqual([x['text'] for x in memo], ['主人上周说过要对齐定价页']); self.assertFalse(memo[0]['owner']); self.assertEqual(memo[0]['who'], '主控')
        ctrl0 = len(self.e.streams)
        self.t.update(t['id'], status='running'); self.t.update(t['id'], status='done', finished=time.time())
        self.t.event(t['id'], 'done', '价格表改好了 [收到 i1]\n分支 x', body='价格表改好了 [收到 i1]\n分支 x', note='验证过了')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        dm = self.dms()
        self.assertEqual(len(dm), 1, (self.e.out()[-600:], [r['status'] for r in self.t.dl.load(self.me)]))
        self.assertTrue(dm[0].startswith('【Max · 宣发经理】\n价格表改好了'), dm[0])
        self.assertNotIn('[收到', dm[0]); self.assertIn('服务注：验证过了', dm[0])
        self.assertEqual(len(self.e.streams), ctrl0, '主控模型没被起')
        self.assertEqual(self.t.load(t['id'])['posted'], 1)
        rec = [r for r in self.t.dl.load(self.me) if r.get('direct')][0]
        self.assertEqual(rec['from']['type'], 'member'); self.assertNotIn('task', rec['from'])
        self.assertIn('Max', self.b.cc_text()); self.assertIn('→主人', self.b.cc_text())
        mid = [k for k, v in self.b.posted.items() if v == rec['id']][0]
        n0 = len(self.e.streams)
        ev = dict(self.e.ev('可以，三档里中间那档推荐'), parent_id=mid); self.b.dispatch(ev); self.e.drain()
        self.assertEqual(len(self.e.streams), n0, '引用回复不进主控')
        t2 = self.t.load(t['id'])
        back = [x for x in self.t.inbox_items(t['id']) if x['text'] == '可以，三档里中间那档推荐']
        self.assertEqual(len(back), 1); self.assertTrue(self.t.personal(back[0]))
        self.assertEqual(t2['status'], 'approved'); self.assertNotIn('已送到', self.said(), '送进在跑的任务只加表情回应，不回文字')
        self.assertEqual(self.reacts[-1][0], ev['message_id'])

    def test_main_control_words_never_carry_owner_identity(self):
        """主控写的话（协调留言）署名主控、不带主人身份；超过 300 字被拒收。"""
        self.turns([('好', [(['handoff', '--to', 'Max', '--title', '整理说明'], '说' * 301)])])
        self.say('随便一句')
        self.assertFalse(self.receipts()[-1]['ok']); self.assertIn('300', self.receipts()[-1]['error'])
        self.assertEqual(self.mine(), [])
        self.turns([('好', [(['handoff', '--to', 'Max', '--title', '处理原话'], '背景')])])
        self.say('再说一句')
        t = self.mine()[0]
        for x in self.t.inbox_items(t['id']):
            if x['kind'] == '留言': self.assertFalse(self.t.personal(x))

    def test_non_owner_group_message_goes_to_lead_without_owner_identity(self):
        self.b.bindings['oc_g'] = 'proj'
        self.say('这个页面有个错字', sender='ou_mate', chat='oc_g', chat_type='group')
        t = self.mine()[0]
        x = self.t.inbox_items(t['id'])[0]
        self.assertFalse(x['owner']); self.assertFalse(self.t.personal(x))
        self.assertEqual(t['origin']['chat_id'], 'oc_g')

    def test_completion_header_names_the_finished_work_not_the_relay_round(self):
        """下级真正做完的是带标题的工作任务；上级为转述它起的是没标题的对话轮。主人看到的完成抬头写工作任务，不写中转轮。"""
        self.member('Bob', parent='Max')
        work = self.e.task(member='Bob', thing='成员-Bob', title='修登录页报错', status='running')
        work_ref = self.t.ref(work)
        self.t.update(work['id'], status='done', finished=time.time())
        self.t.event(work['id'], 'done', '登录页报错修好了', body='登录页报错修好了')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        rounds = [x for x in self.mine('Max') if x.get('chat')]
        self.assertEqual(len(rounds), 1, self.e.out()[-500:])
        relay = rounds[0]
        got = [x for x in self.t.inbox_items(relay['id']) if '登录页报错修好了' in x['text']]
        self.assertEqual(len(got), 1, self.t.inbox_items(relay['id']))
        self.t.update(relay['id'], status='running')
        self.t.update(relay['id'], status='done', finished=time.time())
        self.t.event(relay['id'], 'done', '已复核并汇总', body='已复核并汇总')
        self.e.tick(); self.b.delivery_tick(); self.e.drain()
        dm = self.dms()
        self.assertTrue(dm, self.e.out()[-500:])
        self.assertIn(work_ref + ' ', dm[-1])
        self.assertIn('修登录页报错', dm[-1])
        self.assertNotIn(self.t.ref(relay) + ' ', dm[-1])
        head = self.b.task_event_text(self.t.load(relay['id']), {'kind': 'done', 'text': '已复核并汇总'})
        self.assertTrue(head.startswith(f"{work_ref} 完成：修登录页报错\n"), head)


class ReceiptTest(DirectBase):
    """直达的回执（规格 13.1）：送到了给那条消息加表情回应；只有起了新一轮、这条送过了、没送到才回文字。"""

    def test_running_task_gets_reaction_not_text(self):
        """成员有任务在跑：连着说几句，只有第一句（起了新一轮）回文字，后面的都是表情回应。"""
        e1 = self.say('Max：先看一下首页')
        self.assertIn('起了', self.said()); self.assertEqual(self.reacts, [])
        n_say = len([1 for a, _, c in self.e.sent if a == 'reply'])
        e2 = self.say('Max：再看一下定价页'); e3 = self.say('Max：还有下载页')
        self.assertEqual(len([1 for a, _, c in self.e.sent if a == 'reply']), n_say, '后两句没有文字回执')
        self.assertEqual(self.reacts, [(e2['message_id'], 'DONE'), (e3['message_id'], 'DONE')])
        t = self.mine()[0]
        self.assertEqual([x['text'] for x in self.t.inbox_items(t['id']) if x['kind'] == '指令'], ['先看一下首页', '再看一下定价页', '还有下载页'])

    def test_new_round_and_duplicate_reply_with_text(self):
        """起了新一轮回文字并告诉任务编号；同一条消息重复送回“这条送过了”，不再加表情。"""
        ev = self.say('Max：把首页改版')
        t = self.mine()[0]
        self.assertIn(self.t.ref(t), self.said()); self.assertEqual(self.reacts, [])
        n = len(self.mine()); k = len([1 for a, _, c in self.e.sent if a == 'reply'])
        self.b.member_turn(dict(ev), 'Max'); self.e.drain()   # 同一条消息再来一遍（dispatch 本身会先去重，这里直接进路由）
        self.assertEqual(len(self.mine()), n)
        self.assertIn('这条已经送到 Max', self.said()); self.assertEqual(self.reacts, [])
        self.assertGreater(len([1 for a, _, c in self.e.sent if a == 'reply']), k)

    def test_not_delivered_replies_text(self):
        """没送到（成员不在岗）：回文字、叫醒主控，不加表情回应。"""
        self.M.command(self.me, 'member', {'do': 'remove', 'name': 'Max'}, self.ctx)
        self.say('Max：在吗')
        self.assertEqual(self.reacts, [])

    def test_text_when_reaction_cannot_be_added(self):
        """渠道不支持表情回应（企微）、没有消息 ID、飞书那边加不上：都改回文字。"""
        self.say('Max：先开一轮')
        got = []
        self.b.reply = lambda ev, text, in_topic=False, key=None: got.append(text)
        for label, patch in (('wecom', {'channel': 'wecom'}), ('no_id', {'message_id': ''}), ('down', {})):
            self.react_down = label == 'down'; got.clear()
            self.b.member_turn(dict(self.e.ev(f'Max：第二句{label}'), **patch), 'Max'); self.e.drain()
            self.assertEqual(self.reacts, [], label)
            self.assertEqual(len(got), 1, label); self.assertIn('已送到 Max', got[0], label)
        self.react_down = False; got.clear()
        self.b.member_turn(self.e.ev('Max：这句能加表情'), 'Max'); self.e.drain()
        self.assertEqual(got, []); self.assertEqual(len(self.reacts), 1)


class NameSpacePrefixTest(DirectBase):
    """叫名字直达（fixalias）：主人私聊的消息开头是成员的名字或别名（整词、大小写不敏感），后面跟空白、逗号或冒号（中英文）再跟正文的，
    服务直接送给这个成员，和“成员名：”一样，不起主控。只有名字没有正文、名字粘在正文的词上（成员叫“小明”，“小明天来吗”）、名字在句子中间的都不算。"""

    def aliased(self):
        self.member('小明', title='测试'); ok, msg = self.M.alias_add(self.me, '小明', '宁宁', by='小王'); self.assertTrue(ok, msg)
        return '小明'

    def body_of(self, name):
        return [x['text'] for x in self.t.inbox_items(self.mine(name)[0]['id']) if x['kind'] == '指令']

    def test_alias_then_space_goes_straight_to_the_member(self):
        """真机：“宁宁 帮我看一下进度”两次都由主控自己答。现在：不进主控，原话去掉前缀一字不动进成员的收件箱，带主人身份。"""
        self.aliased(); n = len(self.e.streams)
        self.say('宁宁 帮我看一下进度')
        self.assertEqual(self.e.streams[n:], []); self.assertIn('已送到 小明', self.said())
        self.assertEqual(self.body_of('小明'), ['帮我看一下进度'])
        ins = self.t.inbox_items(self.mine('小明')[0]['id'])[0]
        self.assertTrue(self.t.personal(ins)); self.assertEqual(ins['who'], self.b.OWNER_NAME)
        self.assertTrue(any(d['kind'] == '直达去前缀' for d in self.e.decisions()))
        n = len(self.mine()); self.say('小明 帮我看看')
        self.assertEqual(len(self.mine()), n); self.assertEqual([x['text'] for x in self.t.inbox_items(self.mine('小明')[0]['id'])][-1], '帮我看看')

    def test_separator_can_be_space_comma_or_colon_in_either_width(self):
        for text, body in (('Max 帮我看下', '帮我看下'), ('max　帮我看下', '帮我看下'), ('MAX，帮我看下', '帮我看下'), ('max: 帮我看下', '帮我看下'),
                           ('Max, 帮我看下', '帮我看下'), ('Max：帮我看下', '帮我看下'), ('Max\n帮我看下\n第二行', '帮我看下\n第二行')):
            with self.subTest(text=text):
                self.assertEqual(self.b.member_prefix(self.e.ev(text)), ('Max', body, text[:len(text) - len(body)]), text)
                self.assertEqual(self.b.route(self.e.ev(text)), ('member', 'Max'), text)

    def test_bare_name_name_glued_to_a_word_or_name_mid_sentence_is_not_a_prefix(self):
        self.aliased(); n = len(self.e.streams)
        for text in ('宁宁', '宁宁：', '宁宁，', '宁宁帮我看一下进度', '小明天来吗', '小明明天来吗？', '帮我看看 宁宁 的进度', '宁宁的进度怎么样',
                     '让小明 去看看', '“小明 帮我看看”这句话怎么发'):
            with self.subTest(text=text): self.assertIsNone(self.b.member_prefix(self.e.ev(text)), text); self.assertIsNone(self.b.route(self.e.ev(text)), text)
        self.say('小明天来吗'); self.assertEqual(len(self.e.streams), n + 1, '名字粘在正文的词上：照旧给主控'); self.assertEqual(self.mine('小明'), [])

    def test_unknown_word_or_slash_command_is_not_a_prefix(self):
        for text in ('没有这个人 帮我看看', '/宁宁 帮我看看', '=小明 帮我看看'):
            with self.subTest(text=text): self.assertIsNone(self.b.member_prefix(self.e.ev(text)), text)

    def test_controller_turn_carries_roster_with_aliases(self):
        """主控每一轮的提示带成员花名册，名字后面是主人加的别名：主人说“让宁宁去”时主控知道宁宁是谁。名单变了才带。"""
        self.aliased(); self.say('现在都有谁')
        p1 = self.e.streams[-1]['prompt']; self.assertIn('[成员]', p1); self.assertIn('小明', p1); self.assertIn('宁宁', p1)
        self.say('再问一句'); self.assertNotIn('[成员]', self.e.streams[-1]['prompt'], '名单没变不重复带')
        self.member('Bob', parent='小明'); self.say('再来'); p3 = self.e.streams[-1]['prompt']
        self.assertIn('Bob', p3); self.assertIn('宁宁', p3)

    def test_controller_docs_say_named_messages_go_direct(self):
        zh = open(A.APP / 'docs-agent' / '主控.md', encoding='utf-8').read(); en = open(A.APP / 'docs-agent' / 'en' / '主控.md', encoding='utf-8').read()
        self.assertRegex(zh, r'开头[^。\n]*成员的名字或别名[^。\n]*直达')
        self.assertRegex(en, r'[Ss]tarts with[^.\n]*name or alias[^.\n]*direct')


if __name__ == '__main__':
    unittest.main()
