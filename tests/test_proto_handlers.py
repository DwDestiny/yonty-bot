"""YCP v1 bot.* 方法层行为测试：快照、状态、成员、聊天、审批、渠道和智能体发现。

Input:  test_accept_flow.Inst 临时实例（纯 app 渠道、假 Claude/假命令）、app/proto_handlers.py、app/bridge_perms.py
Output: unittest 结果
Pos:    tests/ 下的行为测试（#385）。不连 IM、不调真 Claude；覆盖 11 个 bot.* 的正反例、幂等窗、历史截断压缩、
        结构化审批经真实 bridge_perms.perm_decide_structured 与 PROTO 广播、渠道配置零明文回显。
"""
import json, os, stat, sys, threading, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from app import proto_handlers as PH  # noqa: E402
from app import proto_wire as PW  # noqa: E402


def app_only(cfg):
    cfg['channels'].setdefault('app', {})
    cfg['channels']['app'].update({'enabled': True, 'owner_id': 'app_owner_test'})
    cfg['channels']['wecom']['enabled'] = False
    cfg['channels']['feishu']['enabled'] = False


class ProtoHandlersTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self, cfg_patch=app_only, lead=True)
        self.e.b.FEISHU_ON = False
        self.b, self.t = self.e.b, self.e.t
        self.h = PH.ProtoHandlers(self.b, PW.EventHub())

    def expect_error(self, code, method, params, data_code=None):
        with self.assertRaises(PW.YcpError) as cm:
            self.h.dispatch(method, params, threading.Event())
        self.assertEqual(code, cm.exception.code, cm.exception)
        if data_code:
            self.assertEqual(data_code, cm.exception.data_code, cm.exception)
        return cm.exception

    def lead_key(self):
        return next(k for k, m in self.t.members.rows(self.t._me(), sort=True)
                    if m.get('status') == 'active' and (m.get('project') or '') == 'proj')

    def test_snapshot_status_members_and_discover_policy_blocked(self):
        events = []
        class Hub:
            def snapshot_anchor(self):
                events.append('anchor')
                return 'boot-test', 77
        self.h.hub = Hub()
        for name in ('status', 'channels_list', 'members_list', 'approvals_list'):
            orig = getattr(self.h, name)
            def wrapped(params=None, cancel_event=None, _name=name, _orig=orig):
                events.append(_name)
                return _orig(params, cancel_event)
            setattr(self.h, name, wrapped)
        snap = self.h.dispatch('bot.snapshot', {}, threading.Event())
        self.assertEqual(('boot-test', 77), (snap['bootId'], snap['seq']))
        self.assertEqual('anchor', events[0])
        self.assertTrue({'status', 'channels_list', 'members_list', 'approvals_list'} <= set(events[1:]), events)
        for key in ('status', 'channels', 'coordinator', 'members', 'pendingApprovals', 'resources'):
            self.assertIn(key, snap)

        self.e.task(status='running')
        st = self.h.dispatch('bot.status', {}, threading.Event())
        self.assertTrue(st['instanceId'] and '/' not in st['instanceId'] and '\\' not in st['instanceId'])
        self.assertEqual(os.path.basename(self.e.inst), st['instanceId'])
        self.assertTrue(st['version'])
        self.assertTrue(any(c['name'] == 'app' for c in st['channels']))
        self.assertGreaterEqual(st['memberCount'], 1)
        self.assertGreaterEqual(st['activeTaskCount'], 1)
        self.assertIsInstance(st['resources'], dict)
        self.assertNotIn(str(self.e.inst), json.dumps(st, ensure_ascii=False))

        lead = self.lead_key()
        P = self.t._mod('perms')
        P.ask(self.t._me(), '改配置', 't', [], {'type': 'noop', 'ref': 'x', 'spec': {'v': 1}},
              subject=lead, can_always=False)
        listing = self.h.dispatch('bot.members.list', {'project': 'proj'}, threading.Event())
        self.assertIn('coordinator', listing)
        self.assertIn('members', listing)
        item = next(x for x in listing['members'] if x['id'] == lead)
        for key in ('id', 'displayName', 'role', 'project', 'line', 'harness', 'model', 'status', 'pendingCount'):
            self.assertIn(key, item)
        self.assertEqual(1, item['pendingCount'])
        self.assertEqual([], self.h.dispatch('bot.members.list', {'project': 'missing-project'}, threading.Event())['members'])

        with mock.patch.dict(os.environ, {'YCP_BLOCKED_HARNESSES': 'claude'}):
            disc = self.h.dispatch('bot.agents.discover', {'refresh': False}, threading.Event())
        items = {x['id']: x for x in disc['agents']}
        self.assertIn('claude', items)
        row = items['claude']
        self.assertEqual(('blocked', 'policy_blocked', 'blocked', False),
                         (row['status'], row['blockReason'], row['loginState'], row['available']))
        self.assertEqual([], row['models'])
        for key in ('id', 'displayName', 'harness', 'harnessId', 'model', 'loginState', 'available', 'status', 'models'):
            self.assertIn(key, row)
        with mock.patch.dict(os.environ, {'YCP_BLOCKED_HARNESSES': 'claude'}):
            refreshed = self.h.dispatch('bot.agents.discover', {'refresh': True}, threading.Event())
        self.assertTrue(refreshed['agents'])
        self.assertEqual('blocked', {x['id']: x for x in refreshed['agents']}['claude']['loginState'])

    def test_chat_send_idempotency_conflict_blocked_and_cancel(self):
        sent, idem_at_dispatch = [], []
        def fake_dispatch(ev):
            sent.append(dict(ev))
            p = os.path.join(self.e.inst, 'state', 'proto-idem.json')
            if os.path.exists(p):
                with open(p, encoding='utf-8') as f: idem_at_dispatch.append(json.load(f))
            else: idem_at_dispatch.append(None)
            return 'queued'
        self.b.dispatch = fake_dispatch
        ext = {'source': 'app', 'turnId': 'x1', 'chatId': 'c1', 'botTaskId': 'b' * 250, 'evil': 'drop'}
        res = self.h.dispatch('bot.chat.send', {'target': 'coordinator', 'text': 'hello-idem',
                                                'clientMsgId': 'c1', 'externalRef': ext}, threading.Event())
        self.assertTrue(res['accepted'])
        self.assertEqual('coordinator', res['routedTo'])
        self.assertTrue(res['turnId'].startswith('turn_'))
        self.assertEqual(1, len(sent))
        ev = sent[0]
        self.assertEqual(res['turnId'], ev['message_id'])
        self.assertEqual(('app', 'user', 'p2p'), (ev['channel'], ev['sender_type'], ev['chat_type']))
        self.assertEqual('coordinator', ev['proto_target'])
        self.assertNotIn('proto_member', ev)
        self.assertEqual({'source', 'turnId', 'chatId', 'botTaskId'}, set(ev['external_ref']))
        self.assertEqual(200, len(ev['external_ref']['botTaskId']))
        self.assertEqual(ev['external_ref'], self.h.external_ref_of(res['turnId']))
        self.assertIsNone(idem_at_dispatch[0], '幂等窗必须在 dispatch 确认接收后才落盘')
        idem_path = os.path.join(self.e.inst, 'state', 'proto-idem.json')
        with open(idem_path, encoding='utf-8') as f: idem = json.load(f)['c1']
        self.assertEqual({'client_msg_id', 'digest', 'result', 'ts', 'target', 'routed_to'}, set(idem))
        self.assertNotIn('text', idem)
        with open(os.path.join(self.e.inst, 'state', 'proto-idem.json'), encoding='utf-8') as f:
            raw_idem = f.read()
        self.assertNotIn('hello-idem', raw_idem)

        again = self.h.dispatch('bot.chat.send', {'target': 'coordinator', 'text': 'hello-idem',
                                                  'clientMsgId': 'c1', 'externalRef': ext}, threading.Event())
        self.assertEqual(res, again)
        self.assertEqual(1, len(sent), '同键同参重放不再派发')
        hist = self.h.dispatch('bot.chat.history', {'target': 'coordinator'}, threading.Event())
        self.assertEqual(1, len(hist['messages']))
        self.assertEqual(('user', 'hello-idem', res['turnId']),
                         (hist['messages'][0]['role'], hist['messages'][0]['text'], hist['messages'][0]['turnId']))

        exc = self.expect_error(-32003, 'bot.chat.send', {'target': 'coordinator', 'text': 'different',
                                                          'clientMsgId': 'c1'}, 'CONFLICT')
        self.assertEqual('CONFLICT', exc.data_code)
        self.assertEqual(1, len(sent))

        self.expect_error(-32602, 'bot.chat.send', {'text': 'x', 'clientMsgId': 'c'})
        self.expect_error(-32602, 'bot.chat.send', {'target': 'nonsense', 'text': 'x', 'clientMsgId': 'c'})
        self.expect_error(-32602, 'bot.chat.send', {'target': 'coordinator', 'text': ' ', 'clientMsgId': 'c'})
        self.expect_error(-32602, 'bot.chat.send', {'target': 'coordinator', 'text': 'x', 'clientMsgId': ''})
        self.expect_error(-32002, 'bot.chat.send', {'target': 'member:nobody', 'text': 'x', 'clientMsgId': 'c'}, 'NOT_FOUND')
        self.expect_error(-32002, 'bot.chat.send', {'target': 'project:nothing', 'text': 'x', 'clientMsgId': 'c'}, 'NOT_FOUND')

        with mock.patch.dict(os.environ, {'YCP_BLOCKED_HARNESSES': 'claude'}):
            exc = self.expect_error(-32004, 'bot.chat.send', {'target': 'coordinator', 'text': 'blocked',
                                                              'clientMsgId': 'c-blocked'}, 'POLICY_BLOCKED')
        self.assertEqual({'code': 'POLICY_BLOCKED', 'policy': 'blocked_harness', 'exitCode': 126, 'harness': 'claude'},
                         exc.data)
        self.assertEqual(1, len(sent), '被策略拦下不派发也不占幂等窗')

        lead = self.lead_key()
        r2 = self.h.dispatch('bot.chat.send', {'target': 'member:' + lead, 'text': 'to member',
                                               'clientMsgId': 'c2'}, threading.Event())
        self.assertEqual('member:' + lead, r2['routedTo'])
        self.assertEqual(lead, sent[-1]['proto_member'])
        self.assertNotIn('proto_target', sent[-1])
        r3 = self.h.dispatch('bot.chat.send', {'target': 'project:proj', 'text': 'to project',
                                               'clientMsgId': 'c3'}, threading.Event())
        self.assertEqual('project:proj', r3['routedTo'])
        self.assertEqual(lead, sent[-1]['proto_member'])
        self.assertEqual(('member', lead), self.b.route(sent[1]), '真实 route 把 member:<id> 直达成员')
        self.assertEqual(('member', lead), self.b.route(sent[2]), '真实 route 把 project:<id> 直达项目负责人')
        self.assertIsNone(self.b.route(sent[0]), '真实 route 把 coordinator 交主控')
        self.h.dispatch('bot.chat.send', {'target': 'member:' + lead, 'text': '/help','clientMsgId': 'c-slash'}, threading.Event())
        self.assertIsNone(self.b.route(sent[-1]), '斜杠命令不被 proto_member 劫持')

        with open(idem_path, encoding='utf-8') as f: idem_before = json.load(f)
        self.b.dispatch = lambda ev: 'skipped:busy'
        self.expect_error(-32000, 'bot.chat.send', {'target': 'coordinator', 'text': 'retry-me',
                                                    'clientMsgId': 'c-skip'}, 'DISPATCH_FAILED')
        with open(idem_path, encoding='utf-8') as f: self.assertNotIn('c-skip', json.load(f))
        def boom(ev): raise RuntimeError('bridge down')
        self.b.dispatch = boom
        self.expect_error(-32000, 'bot.chat.send', {'target': 'coordinator', 'text': 'retry-me',
                                                    'clientMsgId': 'c-boom'}, 'DISPATCH_FAILED')
        with open(idem_path, encoding='utf-8') as f: self.assertEqual(idem_before, json.load(f))
        hist_bad = self.h.dispatch('bot.chat.history', {'target': 'coordinator'}, threading.Event())['messages']
        self.assertEqual(['hello-idem'], [m['text'] for m in hist_bad], '失败不写误导的已接受历史')
        retried = []
        def ok_dispatch(ev):
            retried.append(dict(ev)); return 'queued'
        self.b.dispatch = ok_dispatch
        for cid in ('c-skip', 'c-boom'):
            rr = self.h.dispatch('bot.chat.send', {'target': 'coordinator', 'text': 'retry-me', 'clientMsgId': cid}, threading.Event())
            self.assertTrue(rr['accepted'])
        self.assertEqual(2, len(retried), '失败后同一 clientMsgId 重试成功')
        with open(idem_path, encoding='utf-8') as f: saved_idem = json.load(f)
        self.assertIn('c-skip', saved_idem); self.assertIn('c-boom', saved_idem)

        ann = {'chat': 'proto', 'sender': 'x', 'cancel': False, 'p': None}
        self.b.pending['app:p2p:proto|turn_q'] = {'key': 'app:p2p:proto', 'ev': {'message_id': 'turn_q'},
                                                   'at': time.time(), 'tries': 0, 'started': False}
        self.b.ACTIVE['turn_a'] = ann
        calls, locks = [], []
        def fake_cancel(a):
            calls.append(a); locks.append(self.b.lock.locked())
        self.b.cancel_turn = fake_cancel
        self.assertEqual({'cancelled': True}, self.h.dispatch('bot.chat.cancel', {'turnId': 'turn_q'}, threading.Event()))
        self.assertNotIn('app:p2p:proto|turn_q', self.b.pending)
        self.assertIn('turn_q', self.b.RECALLED)
        self.assertEqual({'cancelled': True}, self.h.dispatch('bot.chat.cancel', {'turnId': 'turn_a'}, threading.Event()))
        self.assertEqual([ann], calls)
        self.assertEqual([False], locks, 'cancel_turn 必须在 br.lock 之外调用')
        self.assertIn('turn_a', self.b.RECALLED)
        self.assertEqual({'cancelled': False}, self.h.dispatch('bot.chat.cancel', {'turnId': 'turn_none'}, threading.Event()))
        self.expect_error(-32602, 'bot.chat.cancel', {'turnId': ''})

    def test_chat_history_pagination_truncation_compaction_and_cursor_expired(self):
        for i in range(1, 6):
            self.h.append_history('coordinator', 'user', 'm%d' % i, turn_id='t%d' % i, msg_seq=1,
                                  message_id='t%d' % i, external_ref={'source': 'app', 'turnId': 't%d' % i})
        page = self.h.dispatch('bot.chat.history', {'target': 'coordinator', 'limit': 2}, threading.Event())
        self.assertEqual(['m4', 'm5'], [m['text'] for m in page['messages']])
        self.assertEqual([4, 5], [m['hid'] for m in page['messages']])
        self.assertEqual(4, page['nextCursor'])
        self.assertTrue(page['hasMore'])
        page2 = self.h.dispatch('bot.chat.history', {'target': 'coordinator', 'limit': 2, 'cursor': page['nextCursor']}, threading.Event())
        self.assertEqual(['m2', 'm3'], [m['text'] for m in page2['messages']])
        self.assertEqual(2, page2['nextCursor'])
        page3 = self.h.dispatch('bot.chat.history', {'target': 'coordinator', 'limit': 2, 'cursor': page2['nextCursor']}, threading.Event())
        self.assertEqual(['m1'], [m['text'] for m in page3['messages']])
        self.assertIsNone(page3['nextCursor'])
        self.assertFalse(page3['hasMore'])
        for bad in (0, 201, '2', True, -1):
            self.expect_error(-32602, 'bot.chat.history', {'target': 'coordinator', 'limit': bad})

        long_rec = self.h.append_history('coordinator', 'assistant', 'a' * (65536 + 100), turn_id='long', msg_seq=2)
        self.assertTrue(long_rec['truncated'])
        self.assertLessEqual(len(long_rec['text'].encode('utf-8')), 65536)
        hist = self.h.dispatch('bot.chat.history', {'target': 'coordinator', 'limit': 200}, threading.Event())
        long_item = next(m for m in hist['messages'] if m['turnId'] == 'long')
        self.assertTrue(long_item['truncated'])
        self.assertLessEqual(len(long_item['text'].encode('utf-8')), 65536)
        ref_fields = set(self.t.members.REF_FIELDS)
        path = os.path.join(self.e.inst, 'state', 'proto-history.jsonl')
        with open(path, encoding='utf-8') as f: path_lines = f.readlines()
        for line in path_lines:
            rec = json.loads(line)
            self.assertFalse(ref_fields & set(rec))
            if isinstance(rec.get('externalRef'), dict):
                self.assertFalse(ref_fields & set(rec['externalRef']))

        for i in range(100):
            self.h.append_history('coordinator', 'user', 'b' * 65000, turn_id='big%d' % i)
            if self.h._earliest_hid > 1:
                break
        self.assertGreater(self.h._earliest_hid, 1, '超过 4MiB 应触发原子压缩')
        self.assertLessEqual(os.path.getsize(path), 2 * 1024 * 1024)
        with open(path, encoding='utf-8') as f: lines = [l for l in f if l.strip()]
        self.assertLessEqual(len(lines), 2000)
        self.assertLessEqual(len(self.h._history_hot), 500)
        self.assertLessEqual(self.h._hot_bytes, 4 * 1024 * 1024)
        old_cursor = self.h._earliest_hid - 1
        exc = self.expect_error(-32002, 'bot.chat.history', {'target': 'coordinator', 'cursor': old_cursor}, 'NOT_FOUND')
        self.assertEqual({'code': 'NOT_FOUND', 'resourceType': 'cursor', 'expired': True}, exc.data)

    def test_approvals_structured_decide_and_channels_configure_zero_echo(self):
        class Proto:
            def __init__(self):
                self.requested, self.resolved, self.channel_events = [], [], []
            def emit_approval_requested(self, approval):
                self.requested.append(dict(approval))
            def emit_approval_resolved(self, approval):
                self.resolved.append(dict(approval))
            def publish(self, event_type, data):
                self.channel_events.append((event_type, dict(data)))
        proto = Proto()
        self.b.PROTO = proto
        self.addCleanup(setattr, self.b, 'PROTO', None)
        self.assertTrue(callable(getattr(self.b, 'approval_public', None)), '唯一 approval_public 在 bridge_perms 并绑回 bridge')
        pub_calls = []
        real_pub = self.b.approval_public
        def pub_spy(x):
            pub_calls.append((x or {}).get('id')); return real_pub(x)
        self.b.approval_public = pub_spy
        self.addCleanup(setattr, self.b, 'approval_public', real_pub)
        card_calls = []
        orig_card = self.b.perm_card_done
        self.b.perm_card_done = lambda x, line: (card_calls.append((x.get('id'), line)), orig_card(x, line))[1]
        orig_execs = self.b.perm_execs
        self.b.perm_execs = lambda: {'noop': lambda tk_, x_, yes_, why_: 'ok'}
        self.addCleanup(setattr, self.b, 'perm_execs', orig_execs)
        self.addCleanup(setattr, self.b, 'perm_card_done', orig_card)

        P = self.t._mod('perms')
        tk = self.t._me()
        def ask(ref):
            st, pid = P.ask(tk, '改配置', 'title ' + ref, [], {'type': 'noop', 'ref': ref, 'spec': {'v': ref}},
                            subject='主控', can_always=True)
            self.assertEqual('pending', st)
            return pid
        p1, p2, p3 = ask('r1'), ask('r2'), ask('r3')
        pending = self.h.dispatch('bot.approvals.list', {}, threading.Event())['approvals']
        self.assertTrue(any(x['id'] == p1 for x in pending))
        self.assertIn(p1, pub_calls, 'proto_handlers 复用 bridge_perms.approval_public')
        self.assertTrue(all('nonce' not in x for x in pending))
        self.assertTrue(all(x.get('decision') is None for x in pending if x['status'] == 'pending'))

        r1 = self.h.dispatch('bot.approvals.decide', {'approvalId': p1, 'decision': 'allow_once'}, threading.Event())
        self.assertTrue(r1['ok'])
        self.assertEqual(('allowed', 'allow_once'), (r1['approval']['status'], r1['approval']['decision']))
        r2 = self.h.dispatch('bot.approvals.decide', {'approvalId': p2, 'decision': 'allow_always'}, threading.Event())
        self.assertEqual(('allowed', 'allow_always'), (r2['approval']['status'], r2['approval']['decision']))
        r3 = self.h.dispatch('bot.approvals.decide', {'approvalId': p3, 'decision': 'deny'}, threading.Event())
        self.assertEqual(('denied', 'deny'), (r3['approval']['status'], r3['approval']['decision']))
        self.assertEqual([p1, p2, p3], [x[0] for x in card_calls], 'IM 卡片更新走 perm_card_done')
        self.assertTrue({'allow_once', 'allow_always', 'deny'} <= {x.get('decision') for x in proto.resolved})
        self.assertTrue(all('nonce' not in x for x in proto.resolved))
        self.expect_error(-32003, 'bot.approvals.decide', {'approvalId': p1, 'decision': 'deny'}, 'CONFLICT')
        self.expect_error(-32002, 'bot.approvals.decide', {'approvalId': 'p999', 'decision': 'deny'}, 'NOT_FOUND')
        self.expect_error(-32602, 'bot.approvals.decide', {'approvalId': p1, 'decision': 'maybe'})
        all_rows = self.h.dispatch('bot.approvals.list', {'status': 'all'}, threading.Event())['approvals']
        self.assertTrue(all('nonce' not in x for x in all_rows))
        self.assertIn('allow_once', {x.get('decision') for x in all_rows})

        p_exp = ask('r-exp')
        with P._lock(tk):
            d = P.load(tk)
            for x in d['reqs']:
                if x['id'] == p_exp:
                    x['ts'] -= x['ttl'] + 10
            P.save(tk, d)
        self.b.perm_tick()
        self.assertTrue(any(x['id'] == p_exp and x['status'] == 'expired' for x in proto.resolved))
        late = self.h.dispatch('bot.approvals.decide', {'approvalId': p_exp, 'decision': 'allow_once'}, threading.Event())
        self.assertTrue(late['ok'])
        self.assertEqual(('allowed', 'allow_once'), (late['approval']['status'], late['approval']['decision']))

        p_req = ask('r-req')
        xreq = self.b.tasks._mod('perms').get(tk, p_req)
        self.assertTrue(self.b.perm_send(xreq))
        self.assertTrue(self.b.perm_send(xreq))
        self.assertEqual(1, sum(1 for x in proto.requested if x.get('id') == p_req), '请求广播去重')
        cur = self.b.tasks._mod('perms').get(tk, p_req)
        self.assertTrue(cur.get('notified'), '无 IM 客户端时 PROTO 存活仍算已通知')
        p_fail = ask('r-fail')
        xfail = P.get(tk, p_fail)
        class BrokenProto:
            def emit_approval_requested(self, approval): raise RuntimeError('broadcast down')
        saved_proto = self.b.PROTO
        self.b.PROTO = BrokenProto()
        try:
            self.assertFalse(self.b.perm_send(xfail))
        finally:
            self.b.PROTO = saved_proto
        self.assertFalse(P.get(tk, p_fail).get('notified'), '_proto_call 失败时不能误标 notified')

        app_obj = self.b.channels.get('app')
        before_objs = dict(self.b.channels._OBJECTS)
        cfg_path = os.path.join(self.e.inst, 'config.json')
        plain = 'TOP-SECRET-PLAIN-123'
        res = self.h.dispatch('bot.channels.configure', {'channel': 'app',
                                                         'patch': {'stream_reply': False, 'app_secret': plain}}, threading.Event())
        self.assertTrue(res['ok'])
        self.assertIn('app_secret', res['secretsConfigured'])
        self.assertTrue(res['fingerprints']['app_secret'].startswith('sha256:'))
        self.assertNotIn(plain, json.dumps(res, ensure_ascii=False))
        self.assertNotIn(plain, json.dumps(proto.channel_events, ensure_ascii=False))
        self.assertIs(app_obj, self.b.channels._OBJECTS.get('app'), '已构造渠道对象原地保留')
        self.assertFalse(app_obj.cfg.get('stream_reply'))
        with open(cfg_path, encoding='utf-8') as f: saved_cfg = json.load(f)
        self.assertFalse(saved_cfg['channels']['app']['stream_reply'])
        self.assertNotIn('app_secret', saved_cfg['channels']['app'])
        meta = self.t.psecrets.meta(tk, '_channel_app')
        self.assertIn('app_secret', meta)
        self.assertEqual(res['fingerprints']['app_secret'], meta['app_secret']['fp'])
        self.assertTrue(meta['app_secret']['fp'].startswith('sha256:'))
        self.assertIn(('bot.channel.status_changed', {'channel': 'app'}),
                      [(ev, {'channel': p['channel']}) for ev, p in proto.channel_events])
        with open(cfg_path, encoding='utf-8') as f: cfg_before_bad = f.read()
        meta_before_bad = self.t.psecrets.meta(tk, '_channel_app')
        self.expect_error(-32602, 'bot.channels.configure', {'channel': 'app',
                                                             'patch': {'stream_reply': True, 'app_secret': '   '}})
        with open(cfg_path, encoding='utf-8') as f: self.assertEqual(cfg_before_bad, f.read(), '坏密钥不得半截改写 config.json')
        self.assertFalse(app_obj.cfg.get('stream_reply'))
        self.assertIs(False, self.b.CHANNELS['app'].get('stream_reply'))
        self.assertEqual(meta_before_bad, self.t.psecrets.meta(tk, '_channel_app'))

        fe_secret = 'FEISHU-SECRET-999'
        fres = self.h.dispatch('bot.channels.configure', {'channel': 'feishu',
                                                          'patch': {'app_id': 'cli_test', 'credentials': 'state/feishu-credentials.json',
                                                                    'app_secret': fe_secret}}, threading.Event())
        self.assertTrue(fres['ok'])
        self.assertNotIn(fe_secret, json.dumps(fres, ensure_ascii=False))
        self.assertNotIn(fe_secret, json.dumps(proto.channel_events, ensure_ascii=False))
        fe_path = os.path.join(self.e.inst, 'state', 'feishu-credentials.json')
        self.assertTrue(os.path.isfile(fe_path))
        self.assertEqual(0o600, stat.S_IMODE(os.stat(fe_path).st_mode))
        with open(fe_path, encoding='utf-8') as f: self.assertEqual(fe_secret, json.load(f)['app_secret'])
        with open(fe_path, 'rb') as f: fe_before_bad = f.read()
        with open(cfg_path, encoding='utf-8') as f: cfg_before_fe_bad = f.read()
        self.expect_error(-32602, 'bot.channels.configure', {'channel': 'feishu',
                                                             'patch': {'stream_reply': False, 'app_secret': '   '}})
        with open(fe_path, 'rb') as f: self.assertEqual(fe_before_bad, f.read(), '飞书坏密钥不得先写凭据文件')
        with open(cfg_path, encoding='utf-8') as f: self.assertEqual(cfg_before_fe_bad, f.read())
        self.assertNotIn('feishu', self.b.channels._OBJECTS, '未构造渠道不因 configure 被缓存')
        self.expect_error(-32602, 'bot.channels.configure', {'channel': 'feishu', 'patch': {'credentials': '../x.json'}})
        self.expect_error(-32602, 'bot.channels.configure', {'channel': 'app', 'patch': {'unknown_key': 1}})
        self.expect_error(-32002, 'bot.channels.configure', {'channel': 'no-such', 'patch': {}}, 'NOT_FOUND')
        listed = self.h.dispatch('bot.channels.list', {}, threading.Event())
        blob = json.dumps(listed, ensure_ascii=False)
        self.assertNotIn(plain, blob)
        self.assertNotIn(fe_secret, blob)
        self.assertTrue(any(c['name'] == 'app' for c in listed['channels']))
        with open(cfg_path, encoding='utf-8') as f: cfg_before_writer = f.read()
        app_obj._write_credentials = lambda cfg, secrets: (_ for _ in ()).throw(ValueError('cannot write credentials'))
        self.addCleanup(lambda: app_obj.__dict__.pop('_write_credentials', None))
        self.expect_error(-32602, 'bot.channels.configure', {'channel': 'app',
                                                             'patch': {'stream_reply': True, 'app_secret': 'new-secret-value'}})
        with open(cfg_path, encoding='utf-8') as f: self.assertEqual(cfg_before_writer, f.read(), '写凭据失败不得改 config.json')
        self.assertFalse(app_obj.cfg.get('stream_reply'))
        self.assertEqual(plain, self.t.psecrets.get_secret(tk, '_channel_app', 'app_secret'), 'writer 失败后旧密钥要还原')

        with open(fe_path, 'rb') as f: fe_root_open_before = f.read()
        with open(cfg_path, 'rb') as f: cfg_root_open_before = f.read()
        priv_root = os.path.join(self.e.inst, 'state', 'project-secrets')
        os.chmod(priv_root, 0o755)
        try:
            exc = self.expect_error(-32000, 'bot.channels.configure', {
                'channel': 'feishu', 'patch': {'app_id': 'cli_root_open', 'credentials': 'state/feishu-credentials.json',
                                               'app_secret': 'secret-root-open'}})
            self.assertEqual('INTERNAL_ERROR', exc.data_code)
        finally:
            os.chmod(priv_root, 0o700)
        with open(fe_path, 'rb') as f: self.assertEqual(fe_root_open_before, f.read(), 'root_too_open 不得先写凭据文件')
        with open(cfg_path, 'rb') as f: self.assertEqual(cfg_root_open_before, f.read(), 'root_too_open 不得改 config.json')
        self.assertEqual(fe_secret, self.t.psecrets.get_secret(tk, '_channel_feishu', 'app_secret'))

        fe_obj = self.b.channels.get('feishu')
        self.addCleanup(lambda: self.b.channels._OBJECTS.pop('feishu', None))
        orig_writer = fe_obj._write_credentials
        got_calls = []
        def flaky_writer(cfg, secrets):
            got_calls.append(dict(secrets))
            if len(got_calls) == 1: return orig_writer(cfg, secrets)
            raise ValueError('cannot write credentials after rotating')
        with open(fe_path, 'rb') as f: fe_writer_before = f.read()
        with open(cfg_path, 'rb') as f: cfg_writer_before = f.read()
        fe_meta_writer_before = self.t.psecrets.meta(tk, '_channel_feishu')
        with mock.patch.object(fe_obj, '_write_credentials', flaky_writer):
            exc = self.expect_error(-32602, 'bot.channels.configure', {
                'channel': 'feishu', 'patch': {'app_id': 'cli_writer_fail', 'stream_reply': False,
                                               'credentials': 'state/feishu-credentials.json',
                                               'app_secret': 'ROTATED-SECRET-2', 'encrypt_key': 'NEW-ENC-KEY'}})
            self.assertEqual('INVALID_PARAMS', exc.data_code)
        self.assertEqual(2, len(got_calls), 'apply_configure 落盘一次，闭环 writer 再幂等落盘时抛错')
        self.assertEqual(fe_secret, self.t.psecrets.get_secret(tk, '_channel_feishu', 'app_secret'))
        self.assertIsNone(self.t.psecrets.get_secret(tk, '_channel_feishu', 'encrypt_key'))
        fe_meta_writer_after = self.t.psecrets.meta(tk, '_channel_feishu')
        self.assertEqual(fe_meta_writer_before, fe_meta_writer_after, '整表还原：与调用前逐字段一致，无 prev/指纹残留')
        self.assertNotIn('prev', fe_meta_writer_after['app_secret'])
        self.assertNotIn('encrypt_key', fe_meta_writer_after)
        with open(fe_path, 'rb') as f: self.assertEqual(fe_writer_before, f.read(), 'writer 失败后凭据文件要还原')
        with open(cfg_path, 'rb') as f: self.assertEqual(cfg_writer_before, f.read(), 'writer 失败后 config.json 不变')

        with open(fe_path, 'rb') as f: fe_patch_before = f.read()
        with open(cfg_path, 'rb') as f: cfg_patch_before = f.read()
        fe_meta_patch_before = self.t.psecrets.meta(tk, '_channel_feishu')
        def boom_patch_json(*args, **kwargs): raise OSError('disk full')
        with mock.patch.object(self.t.fsio, 'patch_json', boom_patch_json):
            exc = self.expect_error(-32000, 'bot.channels.configure', {
                'channel': 'feishu', 'patch': {'app_id': 'cli_patch_fail', 'stream_reply': True,
                                               'credentials': 'state/feishu-credentials.json',
                                               'app_secret': 'ROTATED-SECRET-3', 'verification_token': 'NEW-VERIFY'}})
            self.assertEqual('INTERNAL_ERROR', exc.data_code)
        self.assertEqual(fe_secret, self.t.psecrets.get_secret(tk, '_channel_feishu', 'app_secret'))
        self.assertIsNone(self.t.psecrets.get_secret(tk, '_channel_feishu', 'verification_token'))
        fe_meta_patch_after = self.t.psecrets.meta(tk, '_channel_feishu')
        self.assertEqual(fe_meta_patch_before, fe_meta_patch_after, '整表还原：与调用前逐字段一致，无 prev/指纹残留')
        self.assertNotIn('prev', fe_meta_patch_after['app_secret'])
        self.assertNotIn('verification_token', fe_meta_patch_after)
        with open(fe_path, 'rb') as f: self.assertEqual(fe_patch_before, f.read(), 'patch_json 失败后凭据文件要还原')
        with open(cfg_path, 'rb') as f: self.assertEqual(cfg_patch_before, f.read(), 'patch_json 失败后 config.json 不变')


    def test_external_ref_rejects_nonfinite_and_configure_hides_host_path(self):
        import math
        self.assertEqual({}, PH.sanitize_external_ref({"source": float("nan")}))
        self.assertEqual({}, PH.sanitize_external_ref({"source": float("inf")}))
        self.assertEqual({}, PH.sanitize_external_ref({"source": float("-inf")}))
        self.assertEqual({}, PH.sanitize_external_ref({"turnId": 10 ** 400}))
        out = PH.sanitize_external_ref({"source": "abc", "turnId": 5, "botTaskId": True, "chatId": 1.5})
        self.assertEqual({"source": "abc", "turnId": 5, "botTaskId": True, "chatId": 1.5}, out)
        self.assertEqual({"turnId": "x"}, PH.sanitize_external_ref({"source": float("nan"), "turnId": "x"}))

        fsio = self.h._fsio()
        orig = fsio.patch_json
        def boom(*a, **k):
            raise PermissionError(13, "Permission denied", "/secret/path/config.json.tmp")
        fsio.patch_json = boom
        self.addCleanup(setattr, fsio, "patch_json", orig)
        with self.assertRaises(PW.YcpError) as cm:
            self.h.dispatch("bot.channels.configure", {"channel": "app", "patch": {"enabled": True}}, threading.Event())
        self.assertEqual(-32000, cm.exception.code)
        self.assertIn("channel configure write failed: Permission denied", str(cm.exception))
        self.assertNotIn("/secret/path", str(cm.exception))
        self.assertNotIn("config.json.tmp", str(cm.exception))



if __name__ == '__main__':
    unittest.main()
