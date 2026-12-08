"""渠道层 MR1：登记表、中立模型、假 IM、假传输和实例打包。不连 IM、不调真 Claude。

Input:  scripts/scaffold.py 生成的临时实例（test_accept_flow.Inst）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；P3 后续合并请求继续把渠道行为的测试写进这个文件
"""
import json
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
from bases import OWNER, TEMPLATES, app_python_sources, scaffold_code  # noqa: E402
import test_accept_flow as A  # noqa: E402


def fake_on(cfg):
    cfg['channels']['fake'] = {'enabled': True, 'owner_id': OWNER}


class ChannelsTest(unittest.TestCase):
    def inst(self, patch=None):
        return Inst(self, cfg_patch=patch)

    def test_registry_lookup_key_and_owner_defaults(self):
        e = self.inst(fake_on)
        ch = e.b.channels
        self.assertEqual(('feishu', 'wecom', 'fake'), tuple(ch.get(n).name for n in ('feishu', 'wecom', 'fake')))
        with self.assertRaises(KeyError): ch.get('telegram')
        self.assertIs(ch.of({'channel': 'wecom'}), ch.get('wecom'))
        self.assertIs(ch.of({}), ch.get('feishu'))
        self.assertIs(ch.by_key('wx:p2p:x'), ch.get('wecom'))
        self.assertIs(ch.by_key('fake:p2p:x'), ch.get('fake'))
        self.assertIs(ch.by_key('p2p:x'), ch.get('feishu'))
        self.assertEqual('feishu', ch.owner_default())
        self.assertEqual('feishu', ch.owner_channel('wecom'))
        e.b.FEISHU_ON = False
        self.assertEqual('wecom', ch.owner_default())
        self.assertIsNone(ch.owner_channel('feishu'), '两个渠道的主人都没配时返回 None')
        self.assertEqual(['feishu', 'fake'], [x.name for x in ch.enabled()])

    def test_neutral_models_are_plain_dicts_with_field_checks(self):
        e = self.inst()
        base = e.b.channels.get('fake').__class__.__mro__[1].__module__
        mod = sys.modules[base]
        msg = {'channel': 'fake', 'message_id': 'm', 'chat_id': 'c', 'chat_type': 'p2p', 'sender_id': 'u',
               'sender_type': 'user', 'content': 'x', 'create_time': '1', 'message_type': 'text'}
        self.assertEqual([], mod.message_missing(msg))
        self.assertEqual(['content'], mod.message_missing({k: v for k, v in msg.items() if k != 'content'}))
        q = {'id': 'q1', 'kind': '', 'title': 't', 'body': [], 'tone': 'info', 'options': [], 'hint': ''}
        self.assertEqual([], mod.question_missing(q))
        self.assertIsInstance(msg, dict); self.assertIsInstance(q, dict)

    def test_capability_tables_match_the_frozen_contract(self):
        e = self.inst(fake_on)
        f, w, fake = (e.b.channels.get(n).caps for n in ('feishu', 'wecom', 'fake'))
        self.assertTrue((f.cards, f.card_update, f.reactions, f.history, f.quote_by_id, f.topics, f.fold))
        self.assertEqual(('reaction', '', 'open_id'), (f.typing, f.key_prefix, f.id_kind))
        self.assertEqual((False, False, False, False, False, False, False),
                         (w.cards, w.card_update, w.reactions, w.history, w.quote_by_id, w.topics, w.fold))
        self.assertEqual(('stream', 'wx:', 'userid'), (w.typing, w.key_prefix, w.id_kind))
        self.assertTrue(w.addressed_only and w.async_send)
        self.assertEqual(('reaction', 'fake:', 'user'), (fake.typing, fake.key_prefix, fake.id_kind))

    def test_fake_receive_enters_the_same_turn_pipeline_and_outbox_is_neutral(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        msg = fake.receive('你好', chat='fake_p')
        e.drain()
        self.assertEqual(1, len(e.streams), '消息进了和飞书一样的一轮')
        self.assertIn('你好', e.streams[0]['prompt'])
        rows = fake.outbox()
        self.assertEqual(1, len(rows))
        row = rows[0]
        for k in ('channel', 'op', 'to', 'text', 'key'): self.assertIn(k, row)
        self.assertEqual(('fake', 'reply', 'fake_p', '收到'), (row['channel'], row['op'], row['to'], row['text']))
        self.assertEqual(msg['message_id'], row['in_reply_to'])

    def test_fake_receive_and_click_require_the_channel_to_be_enabled(self):
        e = self.inst()
        fake = e.b.channels.get('fake')
        with self.assertRaises(RuntimeError): fake.receive('你好')
        with self.assertRaises(RuntimeError): fake.click('fake_card')
        e.drain()
        self.assertEqual([], e.streams)

    def test_fake_owner_is_only_the_configured_fake_owner_id(self):
        e = self.inst(lambda cfg: cfg['channels'].__setitem__('fake', {'enabled': True}))
        fake = e.b.channels.get('fake')
        self.assertEqual('', fake.owner_id)
        msg = fake.receive('你好', sender=OWNER, chat='fake_owner_check')
        self.assertFalse(e.b.is_owner(msg), 'fake 没配 owner_id 时，撞上 owner_open_id 也不是主人')
        e.drain()
        fake.cfg['owner_id'] = 'fake_owner'
        mine = fake.receive('你好', sender='fake_owner', chat='fake_owner_check')
        self.assertTrue(e.b.is_owner(mine))
        e.drain()
        default = fake.receive('你好', chat='fake_owner_check')
        self.assertEqual('fake_user', default['sender_id'])
        self.assertFalse(e.b.is_owner(default), '缺省发送人不能是主人')
        e.drain()

    def real_senders(self, b):
        """把测试夹具换掉的 host 传输换回 bridge_channels 里的真函数：开了假 IM 时，真函数自己也必须先转进假传输。"""
        g = next(getattr(b, n) for n in ('_lark_post', 'delivered_mark', 'react') if hasattr(b, n)).__globals__
        b.reply, b.lark, b.wecom_send = g['reply'], g['lark'], g['wecom_send']

    def real_calls(self, e, name='lark_cli'):
        f = e.logs[name]
        return [x for x in f.read_text(encoding='utf-8').splitlines() if x.strip()] if f.exists() else []

    def fake_task(self, e, **kw):
        origin = {'channel': 'fake', 'chat_id': 'fake_p', 'chat_type': 'p2p', 'message_id': 'fake_src', 'key': 'fake:p2p:fake_p'}
        requester = {'channel': 'fake', 'id': OWNER, 'name': '小王', 'owner': True}
        return e.task(owner=True, chat='fake_p', chat_type='p2p', origin=origin, requester=requester, **kw)

    def test_fake_instance_isolates_the_whole_process_even_when_bridge_senders_are_real(self):
        e = self.inst(fake_on)
        b, fake = e.b, e.b.channels.get('fake')
        self.real_senders(b)
        self.assertTrue(b.is_owner({'channel': 'fake', 'sender_id': OWNER}), 'fake 主人身份从进程装好起就认，不等第一条消息')
        fake.receive('你好', sender=OWNER, chat='fake_p')
        e.drain()
        self.assertEqual([], self.real_calls(e), '假 IM 实例一轮一次也不能起 PATH 里的 lark-cli')
        self.assertEqual([], self.real_calls(e, 'wecom_cli'), '真企微网关一次也不能起')
        self.assertTrue(any(row['op'] == 'reply' and row['text'] == '收到' for row in fake.outbox()))
        self.assertTrue(any('收到' in json.dumps(row, ensure_ascii=False) for row in fake.transport.sent), '同一发送也进假传输录音')

        before = len(fake.outbox())
        b._lark_post(['im', '+messages-send', '--as', 'bot', '--user-id', OWNER, '--markdown', '-'], 'DIRECT-OWNER')
        b.wecom_send({'op': 'send', 'chatid': 'boss', 'content': 'DIRECT-WECOM', 'ref': 'k'})
        rows = fake.outbox()[before:]
        self.assertIn('DIRECT-OWNER', json.dumps(rows, ensure_ascii=False), 'tick/看门狗常走的底层飞书发送也折进 outbox')
        self.assertIn('DIRECT-WECOM', json.dumps(rows, ensure_ascii=False), '底层企微发送也折进 outbox')
        self.assertEqual([], self.real_calls(e), 'fake 事件之外、别的线程调同一个传输也不许碰真 lark-cli')

        b.dispatch(e.ev('真渠道不该进来', sender=OWNER, chat='oc_real', channel='feishu'))
        e.drain()
        self.assertEqual(1, len(e.streams), '假 IM 实例只收假 IM；真渠道事件直接丢掉')
        self.assertIn('假 IM 实例', b.status_text({'chat_type': 'p2p', 'sender_id': OWNER, 'channel': 'fake'}))

    def test_fake_watchdog_logs_alerts_without_real_lark_cli(self):
        e = self.inst(fake_on)
        run = lambda: subprocess.run([sys.executable, str(e.inst / 'scheduler.py'), 'watchdog'], capture_output=True, text=True,
                                     env=e.clean_env(), cwd=str(e.inst), stdin=subprocess.DEVNULL, timeout=30)
        st_p = e.inst / 'state' / 'watchdog.json'

        down = run()
        self.assertEqual(down.returncode, 0, down.stderr)
        self.assertIn('假 IM 实例', down.stdout + down.stderr, '告警只写日志，并写明没发给真 IM')
        self.assertIn('没心跳', down.stdout + down.stderr)
        self.assertEqual([], self.real_calls(e), '假 IM 实例的独立看门狗一次也不能起真 lark-cli')
        self.assertTrue(json.loads(st_p.read_text(encoding='utf-8'))['alerted'], '没心跳的告警状态要记下，恢复时才说恢复')

        e.b.tasks.fsio.write(str(e.inst / 'state' / 'heartbeat'), str(int(time.time())))
        up = run()
        self.assertEqual(up.returncode, 0, up.stderr)
        self.assertIn('恢复了', up.stdout + up.stderr)
        self.assertEqual([], self.real_calls(e), '恢复提醒也不许起真 lark-cli')
        self.assertFalse(json.loads(st_p.read_text(encoding='utf-8'))['alerted'])

    def test_fake_missing_registry_refuses_service_and_fails_closed(self):
        def missing(e):
            (e.inst / 'channels').unlink()

        e = Inst(self, cfg_patch=fake_on, before_start=missing, lead=False)
        self.assertIn('channels.fake', e.b.CHANNELS_PROBLEM)
        self.assertIn('不退回真渠道', e.b.CHANNELS_PROBLEM)
        self.real_senders(e.b)
        out = e.b.reply({'channel': 'feishu', 'message_id': 'om_half', 'chat_id': 'oc_p'}, 'HALF-OPEN', False)
        self.assertFalse(out, '半开的假实例回复要失败关闭，不能走真飞书')
        self.assertIsNone(e.b.owner_channel('feishu'), '半开的假实例连主人的渠道也不能选真渠道')
        self.assertEqual([], self.real_calls(e), '半开的假实例一次也不能起真 lark-cli')

        r = subprocess.run([sys.executable, str(e.inst / 'bridge.py')], capture_output=True, text=True,
                           env=e.clean_env(), cwd=str(e.inst), stdin=subprocess.DEVNULL, timeout=10)
        self.assertNotEqual(r.returncode, 0, '真实服务入口要拒绝启动')
        self.assertIn('channels.fake', r.stderr)
        self.assertIn('服务不启动', r.stderr)
        self.assertIn('不退回真渠道', r.stderr)
        self.assertEqual([], self.real_calls(e), '拒绝启动前也不许碰真 lark-cli')

    def test_fake_broken_registry_is_reported_and_never_falls_back(self):
        def broken(e):
            (e.inst / 'channels' / 'fake.py').write_text('def broken(:\n', encoding='utf-8')

        e = Inst(self, cfg_patch=fake_on, before_start=broken, lead=False)
        self.assertIn('导入失败', e.b.CHANNELS_PROBLEM)
        self.assertIn('不退回真渠道', e.b.CHANNELS_PROBLEM)
        self.real_senders(e.b)
        self.assertFalse(e.b.reply({'channel': 'feishu', 'message_id': 'om_half', 'chat_id': 'oc_p'}, 'HALF-OPEN', False))
        self.assertEqual([], self.real_calls(e), '登记表导入失败也不许碰真 lark-cli')

    def test_fake_instance_task_report_delivery_and_schedule_stay_in_outbox(self):
        e = self.inst(fake_on)
        b, t, fake = e.b, e.t, e.b.channels.get('fake')
        self.real_senders(b)
        b.RELAY_ON = False
        try:
            x = self.fake_task(e, status='done')
            t.event(x['id'], 'done', 'REPORT-MARK')
            b.task_tick()
            self.assertIn('REPORT-MARK', json.dumps(fake.outbox(), ensure_ascii=False), '任务回报只进假 IM outbox')

            tk, dl = t._me(), t.dl
            dl.submit(tk, dl.task_sender(tk, t.load(x['id'])), '聊天', '进展', 'DELIVERY-MARK')
            st = dl.limits(tk); st['merge'] = {}; dl.limits_save(tk, st)
            b.delivery_tick()
            self.assertIn('DELIVERY-MARK', json.dumps(fake.outbox(), ensure_ascii=False), '投递只进假 IM outbox')

            sd = e.inst / 'state' / 'schedules'; sd.mkdir(parents=True, exist_ok=True)
            (sd / '1.json').write_text(json.dumps({'id': 1, 'ref': 'proj#S1', 'project': 'proj', 'name': '看日志', 'title': '看日志',
                                                   'when': '每 30 分钟', 'spec': {'kind': 'every', 'sec': 1800}, 'status': 'active', 'fails': 2},
                                                  ensure_ascii=False), encoding='utf-8')
            y = self.fake_task(e, status='failed', schedule='proj#S1', title='定时运行')
            t.event(y['id'], 'failed', '结论：没做成（SCHEDULE-MARK）')
            b.task_tick()
            rows = json.dumps(fake.outbox(), ensure_ascii=False)
            self.assertIn('SCHEDULE-MARK', rows, '定时任务看门狗的提醒只进假 IM outbox')
            self.assertEqual([], self.real_calls(e), '三类后台外发一次也不能起真 lark-cli')
            self.assertEqual([], self.real_calls(e, 'wecom_cli'), '三类后台外发一次也不能起真网关')
        finally:
            b.RELAY_ON = True

    def test_fake_click_goes_through_card_handle_and_non_owner_cannot_decide(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        tk, P = e.t._me(), e.t._mod('perms')
        st, pid = P.ask(tk, '改配置', '标题', [], {'type': 'hook', 'ref': 'r1', 'spec': {'x': 1}}, subject='测试', can_always=False)
        self.assertEqual('pending', st)
        seen = []
        orig = e.b.card_handle
        def handle(ev):
            seen.append(dict(ev)); return orig(ev)
        e.b.card_handle = handle
        fake.click('om_card', {'perm': pid, 'c': 'once', 'n': 'nonce'}, by=A.MATE)
        self.assertEqual(1, len(seen), 'click 走 card_handle 同一条路')
        self.assertEqual({'operator_id': A.MATE, 'message_id': 'om_card'}, {k: seen[0][k] for k in ('operator_id', 'message_id')})
        self.assertEqual('pending', P.get(tk, pid)['status'], '不是主人点的权限按钮不生效')

    def test_fake_owner_click_uses_fake_owner_id_not_owner_open_id(self):
        e = self.inst(lambda cfg: cfg['channels'].__setitem__('fake', {'enabled': True, 'owner_id': 'fake_owner'}))
        fake = e.b.channels.get('fake')
        tk, P = e.t._me(), e.t._mod('perms')
        t = e.task(status='pending', title='办证书')
        st, pid = P.ask(tk, '授权', '同事想派个活', [], {'type': 'task', 'ref': str(t['id'])}, subject='测试', can_always=False)
        self.assertEqual('pending', st)
        import time, types
        e.b.lark = lambda args, stdin=None, timeout=60: types.SimpleNamespace(
            returncode=0, stdout=json.dumps({'data': {'message_id': 'om_card1', 'chat_mode': 'p2p'}}), stderr='')
        e.b.CARD_READY['at'] = time.time(); self.addCleanup(e.b.CARD_READY.update, at=0)
        e.b.perm_tick()
        x = P.get(tk, pid)
        button = {'perm': pid, 'c': 'once', 'n': x['nonce']}
        fake.click('om_card', button, by=OWNER)
        self.assertEqual('pending', P.get(tk, pid)['status'], '飞书主人 ID 在假 IM 里不是主人')
        fake.click('om_card', button, by='fake_owner')
        self.assertEqual('allowed', P.get(tk, pid)['status'], '配置进来的 fake owner_id 才是主人')

    def test_fake_failure_injection_and_native_outbox(self):
        e = self.inst(fake_on)
        fake = e.b.channels.get('fake')
        fake.fail_next = True
        self.assertFalse(fake.send('c1', 'x', key='k1'))
        self.assertFalse(fake.send('c1', 'x', key='k1'), 'fail_next 没手动复位前每次发送都失败')
        fake.fail_next = False
        mid = fake.send('c1', 'x', key='k1')
        self.assertIsInstance(mid, str)
        row = fake.outbox()[-1]
        self.assertEqual(('send', 'c1', 'x', 'k1'), (row['op'], row['to'], row['text'], row['key']))
        q = {'id': 'q1', 'kind': 'cmd', 'title': 't', 'body': ['b'], 'tone': 'info',
             'options': [{'label': 'one', 'value': {'cmd': '/help'}, 'kind': 'default'}], 'hint': 'h'}
        got = []
        orig = e.b.card_handle
        e.b.card_handle = lambda ev: got.append(json.loads(ev['action_value']))
        try:
            ans = fake.ask(q, {'chat_id': 'c1'})
            self.assertEqual('card', ans['how'])
            fake.click(ans['mid'], 1)
            self.assertEqual([{'cmd': '/help'}], got)
        finally:
            e.b.card_handle = orig

    def test_testing_transport_records_the_legacy_tuple_shapes(self):
        e = self.inst()
        mod = e.b.channels.get('fake').__class__
        testing = __import__(e.b.channels.__name__ + '.testing', fromlist=['Transport'])
        tr = testing.Transport().install(e.b)
        mid = e.b.reply({'message_id': 'm1'}, '文字', False, key='k')
        e.b.wecom_send({'op': 'send', 'chatid': 'c', 'content': 'x'})
        e.b.lark(['im', '+messages-send'], stdin='body')
        self.assertEqual('om_out1', mid)
        self.assertEqual(('reply', 'm1', '文字'), tr.sent[0])
        self.assertEqual('wecom', tr.sent[1][0]); self.assertEqual('lark', tr.sent[2][0])
        self.assertEqual('body', tr.sent[2][2])

    def test_scaffold_copies_channels_and_locks_them_in_instance_settings(self):
        e = self.inst()
        self.assertTrue((e.inst / 'channels' / '__init__.py').is_file())
        self.assertTrue((e.inst / 'channels' / 'fake.py').is_file())
        settings = json.loads((e.inst / 'claude-settings.json').read_text(encoding='utf-8'))
        deny = settings['permissions']['deny']
        self.assertIn(f'Edit(/{e.inst}/channels/**)', deny)

    def test_scaffold_code_manifest_contains_only_files(self):
        for f in scaffold_code():
            self.assertTrue((TEMPLATES / f).is_file(), f'CODE 清单里放了目录，老夹具逐个 read_text 会炸：{f}')


if __name__ == '__main__':
    unittest.main()
