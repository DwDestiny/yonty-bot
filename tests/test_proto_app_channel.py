"""原生 app 渠道：登记、纯 app 冷启动兜底、精确增量、非流式回话和多态脱敏配置。不连 IM、不起真智能体。

Input:  test_accept_flow.Inst 生成的临时实例（channels.app 打开、飞书/企微关掉）
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#385）：登记表和认主在 RegistryTest，增量与静默轮在 StreamTest，
        非流式 final、假 IM 放行 local_proto、public_config/apply_configure 在DeliveryAndConfigTest
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

APP = 'app'
APP_OWNER = 'app_owner_test'


def app_only(cfg):
    """只让 app 渠道起作用：飞书、企微都关掉，纯 app 实例（scaffold 也认 channels.app 了，不需要留飞书那行）。"""
    cfg['channels'].setdefault(APP, {})
    cfg['channels'][APP].update({'enabled': True, 'owner_id': APP_OWNER})
    cfg['channels']['wecom']['enabled'] = False
    cfg['channels']['feishu']['enabled'] = False


def text_of(events, kind):
    return [e for e in events if e.get('type') == kind]


class ProtoAppChannelTest(unittest.TestCase):
    def inst(self, patch=app_only):
        e = A.Inst(self, cfg_patch=patch, lead=False)
        e.b.FEISHU_ON = False   # 纯 app 实例：飞书配置也关着，运行态的开关再显式关一次
        return e

    def test_registry_loops_owner_channel_and_actor_ids(self):
        e = self.inst()
        ch = e.b.channels
        self.assertIn(APP, ch.CHANNELS)
        self.assertEqual(APP, ch.get(APP).name)
        self.assertEqual('app_owner_ids', ch.EXTRA_OWNER_IDS[APP].__name__)
        self.assertEqual(APP, ch.by_key('app:p2p:x').name)
        self.assertEqual(APP, ch.key_parts('app:p2p:x')[0])
        self.assertEqual(APP, ch.owner_default())
        self.assertEqual(APP, ch.owner_channel('feishu'))
        self.assertEqual(APP, ch.owner_channel('app'))
        loops = ch.loops()
        self.assertTrue(loops, '纯 app 渠道要有一个常驻循环通过启动检查')
        self.assertEqual(['app_loop'], [f.__name__ for f in loops])
        stop = threading.Event()
        stop.set()
        self.assertIsNone(loops[0](stop), '停止事件已置位时立即退出')
        ids = ch.extra_owner_ids(e.inst, e.b.CFG, e.b.actor)
        self.assertIn(APP_OWNER, ids)
        self.assertIn(APP_OWNER, e.b.actor.owner_ids_of(e.b.CFG, ids), 'app 渠道的主人编号要能认主')

        # app 关掉、飞书也关掉时，存量两渠道的行为一点不变
        e.b.FEISHU_ON = True
        self.assertEqual('feishu', ch.owner_default())
        self.assertEqual('feishu', ch.owner_channel('wecom'))
        e.b.FEISHU_ON = False
        e.b.CHANNELS[APP]['enabled'] = False
        self.assertEqual('wecom', ch.owner_default())
        self.assertIsNone(ch.owner_channel('feishu'))
        self.assertNotIn(APP, [x.name for x in ch.enabled()], 'app 没打开时不进启用清单')

    def test_stream_append_replace_clear_and_silent_turn(self):
        e = self.inst()
        ch = e.b.channels.get(APP)
        events, hist = [], []
        ch.bind_emitter(events.append)
        ch.bind_history(hist.append)
        ev = {'channel': APP, 'message_id': 'om_app_in', 'chat_id': 'app_chat', 'turn_id': 'turn-1'}

        s = ch.stream_reply(ev)
        self.assertEqual(1, s.msg_seq)
        s.push('你好')
        s.push('你好，世界')
        appends = text_of(events, 'bot.message.delta')
        self.assertEqual(['append', 'append'], [x['mode'] for x in appends])
        self.assertEqual('你好，世界', ''.join(x.get('delta', '') for x in appends), '前缀增长只发新增的部分')
        s.push('换个说法')
        self.assertEqual('replace', events[-1]['mode'])
        self.assertEqual('换个说法', events[-1]['text'], '改写整段替换，不叠字')
        self.assertNotIn('delta', events[-1])
        mid = s.finish('换个说法')
        self.assertEqual(s.message_id, mid)
        self.assertEqual('bot.message.final', events[-1]['type'])
        self.assertEqual('换个说法', events[-1]['text'])
        self.assertEqual('换个说法', hist[-1]['text'])
        self.assertTrue(s.final_complete and s.closed)
        self.assertEqual(2, ch.stream_reply(ev).msg_seq, '同一个 turnId 再开流递增 msgSeq')

        # 已经推过再中止：发清屏增量 + aborted final
        s2 = ch.stream_reply({'channel': APP, 'message_id': 'om_2', 'turn_id': 'turn-2'})
        s2.push('半截话')
        n = len(events)
        self.assertTrue(s2.abort())
        self.assertEqual(2, len(events) - n)
        self.assertEqual(('bot.message.delta', 'replace', ''), (events[n]['type'], events[n]['mode'], events[n]['text']))
        self.assertEqual(('bot.message.final', '', True), (events[n + 1]['type'], events[n + 1]['text'], events[n + 1]['aborted']))

        # 6.8.0 静默轮：没推过就零发射；推过再静默要清屏
        silent = e.b.team.SILENT
        self.assertTrue(silent.match('[不回]'))
        n = len(events)
        s3 = ch.stream_reply({'channel': APP, 'message_id': 'om_3', 'turn_id': 'turn-3'})
        s3.push('[不回]')
        s3.finish('[不回]')
        self.assertEqual(n, len(events), '真正的静默机轮零事件')
        self.assertTrue(s3.closed)
        n = len(events)
        s4 = ch.stream_reply({'channel': APP, 'message_id': 'om_4', 'turn_id': 'turn-4'})
        s4.push('写到一半被撤')
        n = len(events)
        s4.finish('[不回]')
        self.assertEqual('replace', events[n]['mode'])
        self.assertEqual('', events[n]['text'])
        self.assertEqual(True, events[n + 1]['aborted'])

        # 从未 push 就直接 abort：静默关闭
        n = len(events)
        s5 = ch.stream_reply({'channel': APP, 'message_id': 'om_5', 'turn_id': 'turn-5'})
        self.assertTrue(s5.abort())
        self.assertEqual(n, len(events))

    def test_non_stream_reply_fake_passthrough_and_sanitized_configure(self):
        e = self.inst()
        ch = e.b.channels.get(APP)
        events, hist = [], []
        ch.bind_emitter(events.append)
        ch.bind_history(hist.append)

        mid = ch.reply({'channel': APP, 'message_id': 'om_reply', 'chat_id': 'app_chat'}, '收到')
        self.assertEqual('bot.message.final', events[-1]['type'])
        self.assertEqual('收到', events[-1]['text'])
        self.assertEqual(mid, events[-1]['messageId'])
        self.assertEqual('收到', hist[-1]['text'])
        sent = ch.send('app_chat', '往会话发')
        self.assertEqual('bot.message.final', events[-1]['type'])
        self.assertTrue(sent)
        self.assertEqual('往会话发', events[-1]['text'])
        self.assertTrue(ch.send_user('app_user', '私聊一句'))
        self.assertEqual({'how': 'card', 'mid': 'app_perm_q1', 'channel': APP},
                         ch.ask({'id': 'q1'}, {'owner': True}))
        self.assertTrue(ch.resolve({'id': 'q1'}, 'app_perm_q1', '已办'))

        # 假 IM 的进程隔离不截流本地协议：app 的回话走 app 自己的 final，不进假 outbox
        fake = e.b.channels.get('fake')
        fake.cfg['enabled'] = True
        fake.clear()
        fake.install_process()
        n = len(events)
        out = e.b.reply({'channel': APP, 'message_id': 'om_passthrough', 'chat_id': 'app_chat'}, '直达客户端')
        self.assertIsNot(False, out)
        self.assertEqual([], fake.outbox(), 'local_proto 的消息不该被假 IM 截流')
        self.assertEqual('直达客户端', text_of(events[n:], 'bot.message.final')[-1]['text'])

        # 四个渠道的 public_config 都不漏密钥、凭据路径；wecom 不把主人编号给出去
        for name in ('feishu', 'wecom', 'fake', APP):
            c = e.b.channels.get(name)
            c.cfg.update({'app_secret': 'SEKRET-A', 'api_token': 'SEKRET-B', 'credentials': 'state/secret.json'})
            pub = c.public_config()
            blob = json.dumps(pub, ensure_ascii=False)
            for bad in ('SEKRET-A', 'SEKRET-B', 'state/secret.json', 'secret.json'):
                self.assertNotIn(bad, blob, '%s 的 public_config 漏了 %s' % (name, bad))
            for key in pub:
                self.assertFalse(any(w in key.lower() for w in ('secret', 'token', 'password', 'api_key', 'credentials')),
                                 '%s 的 public_config 给了密钥键 %s' % (name, key))
        self.assertNotIn('owner_userid', e.b.channels.get('wecom').public_config())
        self.assertTrue(e.b.channels.get('wecom').public_config()['ownerConfigured'])

        # apply_configure：非对象、secrets 不是对象、绝对路径、~、盘符、.. 穿越都拦
        for name in ('feishu', 'wecom', 'fake', APP):
            c = e.b.channels.get(name)
            for bad in ('/etc/passwd', '~/.ssh/id_rsa', 'C:\\secret.json', '../x.json', 'state/../../x.json', '..\\..\\x'):
                with self.assertRaises(ValueError, msg='%s 不该放行 %s' % (name, bad)):
                    c.apply_configure({'credentials': bad})
            with self.assertRaises(ValueError):
                c.apply_configure(['not', 'a', 'dict'])
            with self.assertRaises(ValueError):
                c.apply_configure({'secrets': 'not-a-dict'})
            cfg, secrets, restart = c.apply_configure({'enabled': True})
            self.assertEqual({'enabled': True}, cfg)
            self.assertEqual({}, secrets)
            self.assertIsInstance(restart, bool)

        # 飞书：密钥同步落盘到凭据文件（0600），老文件里的别的键留下，密钥不进 config_patch
        fe = e.b.channels.get('feishu')
        path = os.path.join(e.inst, 'state', 'feishu-credentials.json')
        e.b.tasks.fsio.write(path, json.dumps({'app_id': 'cli_old', 'domain': 'feishu.cn', 'app_secret': 'old',
                                               'legacy_field': 'keep'}), mode=0o600)
        cfg, secrets, restart = fe.apply_configure({'app_id': 'cli_new', 'app_secret': 'new-secret',
                                                   'credentials': 'state/feishu-credentials.json'})
        self.assertNotIn('app_secret', cfg)
        self.assertEqual('new-secret', secrets['app_secret'])
        self.assertTrue(restart)
        saved = json.loads(e.b.tasks.fsio.read(path))
        self.assertEqual('cli_new', saved['app_id'])
        self.assertEqual('new-secret', saved['app_secret'])
        self.assertEqual('keep', saved['legacy_field'], '老格式里的别的键要留下')
        self.assertEqual(0o600, stat.S_IMODE(os.stat(path).st_mode))

        # 自定义相对凭据路径：路径键进 config_patch（不进 secret_kv），凭据写到自定义文件且内容不含路径键
        custom_rel = os.path.join('state', 'custom-feishu.json')
        custom_path = os.path.join(e.inst, custom_rel)
        self.assertFalse(os.path.exists(custom_path))
        cfg, secrets, restart = fe.apply_configure({'credentials': custom_rel, 'app_id': 'cli_x', 'app_secret': 'sec_x'})
        self.assertEqual(custom_rel, cfg.get('credentials'), 'credentials 是路径配置，不是密钥值')
        self.assertEqual('cli_x', cfg.get('app_id'))
        self.assertNotIn('credentials', secrets)
        self.assertNotIn('credentials_file', secrets)
        self.assertEqual('sec_x', secrets['app_secret'])
        self.assertTrue(restart)
        self.assertTrue(os.path.isfile(custom_path), '凭据要按补丁点名的自定义相对路径落盘')
        saved_custom = json.loads(e.b.tasks.fsio.read(custom_path))
        self.assertEqual('cli_x', saved_custom.get('app_id'))
        self.assertEqual('sec_x', saved_custom.get('app_secret'))
        self.assertNotIn('credentials', saved_custom)
        self.assertNotIn('credentials_file', saved_custom)
        self.assertNotIn(custom_rel, json.dumps(saved_custom, ensure_ascii=False))
        default_saved = json.loads(e.b.tasks.fsio.read(path))
        self.assertEqual('new-secret', default_saved.get('app_secret'), '自定义路径不覆盖默认凭据文件')
        self.assertNotIn('credentials', default_saved, '路径串不能混进默认凭据文件')
        for bad in ('/etc/passwd', '~/.ssh/id_rsa', '../x.json'):
            with self.assertRaises(ValueError):
                fe.apply_configure({'credentials': bad, 'app_secret': 'bad'})

        with self.assertRaises(ValueError):
            fe.apply_configure({'unknown_key': 1})

    @staticmethod
    def _scaffold(root, chans):
        """按给定的 channels 段跑一遍 scaffold.py（不装 npm）：返回 (完成结果, 实例目录)。"""
        home = os.path.join(root, 'home')
        inst, work = os.path.join(home, 'bots', 'demo'), os.path.join(home, 'work')
        os.makedirs(inst); os.makedirs(work)
        cfg = json.loads((A.APP / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='test-assistant', owner_name='owner', workdir=work)
        cfg['channels'].update(chans)
        with open(os.path.join(inst, 'config.json'), 'w', encoding='utf-8') as f: json.dump(cfg, f, ensure_ascii=False)
        r = subprocess.run([sys.executable, str(A.ROOT / 'scripts' / 'scaffold.py'), inst, '--no-npm'],
                           capture_output=True, text=True, env=dict(os.environ, HOME=home))
        return r, inst

    def test_disabled_app_owner_unbound_send_scaffold_and_channel_label(self):
        """F4/F2/F3/F5：关着的 app 不认 app_owner、没绑发布器不假装送出、纯 app 实例能生成、app 有渠道标签不 KeyError。"""
        e = self.inst()
        reg = e.b.channels

        # F4：channels.app 关着、或配置里根本没有这一段，都不贡献编号；开了才用 owner_id 或缺省 app_owner
        off = json.loads(json.dumps(e.b.CFG))
        off['channels'][APP]['enabled'] = False
        off['channels'][APP].pop('owner_id', None)
        self.assertEqual([], reg.app_owner_ids(e.inst, off, e.b.actor), '关着的 app 一个编号都不给')
        self.assertEqual([], reg.extra_owner_ids(e.inst, off, e.b.actor), '关着的 app 不往主人编号里加东西')
        self.assertNotIn('app_owner', e.b.actor.owner_ids_of(off, reg.extra_owner_ids(e.inst, off, e.b.actor)),
                         'app 没开时不能把缺省 app_owner 当成主人')
        gone = json.loads(json.dumps(off)); gone['channels'].pop(APP)
        self.assertEqual([], reg.app_owner_ids(e.inst, gone, e.b.actor), '配置里没有 channels.app 也给空')
        self.assertNotIn('app_owner', e.b.actor.owner_ids_of(gone, reg.extra_owner_ids(e.inst, gone, e.b.actor)))
        on = json.loads(json.dumps(off)); on['channels'][APP] = {'enabled': True}
        self.assertEqual(['app_owner'], reg.app_owner_ids(e.inst, on, e.b.actor), '开了、没配 owner_id 才用缺省')
        self.assertIn('app_owner', reg.extra_owner_ids(e.inst, on, e.b.actor))
        self.assertIn('app_owner', e.b.actor.owner_ids_of(on, reg.extra_owner_ids(e.inst, on, e.b.actor)))

        # F2：没绑发布器（没有 proto 客户端在线）只进内存缓冲，单向投递返回 False、权限提问按契约返回 failed 字典，不报假消息号
        c = reg.get(APP)
        self.assertIsNone(c.stream_reply({'channel': APP, 'message_id': 'om_off_stream', 'turn_id': 'turn-off-stream'}),
                          '未绑发布器时 stream_reply 返回 None，让上层退回 reply()')
        with self.assertLogs('bridge', level='WARNING') as caught:
            self.assertIs(False, c.reply({'channel': APP, 'message_id': 'om_off', 'turn_id': 'turn-off'}, '没人收'))
            self.assertIs(False, c.send('app_chat', '往会话发'))
            self.assertIs(False, c.send_user('app_user', '私聊一句'))
            ans = c.ask({'id': 'q_off'}, {'owner': True})
        self.assertEqual({'how': 'failed', 'mid': None, 'channel': APP}, ans,
                         'Channel.ask 的契约是字典，未绑发布器时返回 failed')
        self.assertEqual('failed', ans.get('how'), 'bridge_perms 按 ans.get("how") 判失败，返回 False 会抛 AttributeError')
        self.assertEqual(4, len(caught.output), '三次单向投递加一次权限提问各打一条告警：%r' % caught.output)
        self.assertTrue(all('not delivered' in m for m in caught.output), caught.output)
        self.assertEqual(3, len(c.events), '没绑发布器时仍记进内部缓冲')
        # 直接构造的流：未绑发布器时 finish 也绝不返回 messageId，要告警并返回 False
        proto = __import__(e.b.channels.__name__ + '.proto_app', fromlist=['AppReplyStream'])
        before = len(c.events)
        with self.assertLogs('bridge', level='WARNING') as caught_finish:
            rs = proto.AppReplyStream(c, {'channel': APP, 'message_id': 'om_direct', 'turn_id': 'turn-direct'})
            self.assertIs(False, rs.finish('直接构造的流收尾'), '未绑发布器时 finish 返回 False，不返回 messageId')
        self.assertEqual(1, len(caught_finish.output), caught_finish.output)
        self.assertIn('not delivered', caught_finish.output[0])
        self.assertTrue(rs.closed)
        self.assertEqual(before, len(c.events), '未绑发布器时 finish 不补发事件')
        # owner_post 不把未绑定 AppChannel 判为已送达
        owner_channel = e.b.channels.owner_default()
        self.assertEqual(APP, owner_channel)
        with self.assertLogs('bridge', level='WARNING') as caught:
            ch, res = e.b.owner_post(owner_channel, '主人你好', key='k-unbound')
        self.assertEqual(APP, ch)
        self.assertIs(False, res, '未绑定发布器时 owner_post 结果必须是 False，不算已送达')
        self.assertTrue(caught.output and 'not delivered' in caught.output[-1], caught.output)
        events = []
        c.bind_emitter(events.append)
        mid = c.reply({'channel': APP, 'message_id': 'om_on', 'turn_id': 'turn-on'}, '有人收')
        self.assertTrue(mid, '绑了发布器才有真消息号')
        self.assertEqual(mid, events[-1]['messageId'])
        self.assertTrue(c.send('app_chat', '往会话发'))
        self.assertTrue(c.send_user('app_user', '私聊一句'))
        self.assertEqual(3, len(events))

        # F3：stream_reply=false 开关生效，退回整条 reply()
        had_switch = 'stream_reply' in c.cfg
        old_switch = c.cfg.get('stream_reply')
        c.cfg['stream_reply'] = False
        try:
            self.assertIsNone(c.stream_reply({'channel': APP, 'message_id': 'om_off_switch', 'turn_id': 'turn-on'}),
                              'stream_reply=false 时 stream_reply() 返回 None，让上层走整条 reply()')
            self.assertEqual(3, len(events), '关掉流式不该发任何协议事件')
        finally:
            if had_switch: c.cfg['stream_reply'] = old_switch
            else: c.cfg.pop('stream_reply', None)

        # F3：只开 channels.app（关飞书、关企微）也能生成实例；三家全关仍报“至少启用一个渠道”
        with tempfile.TemporaryDirectory() as d:
            r, inst = self._scaffold(os.path.join(d, 'app-only'),
                                     {'feishu': {'enabled': False}, 'wecom': {'enabled': False}, 'app': {'enabled': True}})
            self.assertEqual(0, r.returncode, r.stdout + r.stderr)
            for f in ('bridge.py', 'tasks.py', 'rules.md'):
                self.assertTrue(os.path.exists(os.path.join(inst, f)), f)
            with open(os.path.join(inst, 'rules.md'), encoding='utf-8') as f: rules = f.read()
            self.assertIn('App', rules, '纯 app 实例的守则要写出这个渠道')
            r2, inst2 = self._scaffold(os.path.join(d, 'all-off'),
                                       {'feishu': {'enabled': False}, 'wecom': {'enabled': False}, 'app': {'enabled': False}})
            self.assertNotEqual(0, r2.returncode)
            self.assertIn('至少启用一个渠道', r2.stdout + r2.stderr)
            self.assertFalse(os.path.exists(os.path.join(inst2, 'bridge.py')), '报错了就不生成实例')

        # F5：app 渠道有给人看的名字；没登记的新渠道退回渠道名，不 KeyError
        self.assertEqual('App', e.b.CHANNEL_LABEL['app'])
        for name in reg.CHANNELS:
            self.assertTrue(e.b.CHANNEL_LABEL.get(name, name), '登记了的渠道 %s 要能出个名字' % name)
        self.assertEqual('wecom-future', e.b.CHANNEL_LABEL.get('wecom-future', 'wecom-future'))


if __name__ == '__main__':
    unittest.main()
