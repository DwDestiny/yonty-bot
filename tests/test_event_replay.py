"""真实渠道事件形状录制、导出和回放的行为测试。

Input:  临时实例、手工构造的原始渠道事件、tests/fixtures/channel_events.jsonl
Output: unittest 结果
Pos:    tests/ 下事件回放功能的判据；不连 IM、不联网、不调真智能体
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
FIXTURES = ROOT / 'tests' / 'fixtures' / 'channel_events.jsonl'
EXPORT = ROOT / 'scripts' / 'export_event_shapes.py'


def load_app(name):
    spec = importlib.util.spec_from_file_location('yb_test_' + name, APP / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ShapeTest(unittest.TestCase):
    def test_shape_replaces_values_but_keeps_structure_commands_and_references(self):
        replay = load_app('replay')
        oid = 'ou_' + '0123456789abcdef0123456789abcdef'
        raw = {'type': 'event', 'app': 'main', 'event_type': 'im.message.receive_v1', 'operator': oid, 'misc': 'OU_' + 'ABCDEF0123456789', 'event': {
            'sender': {'sender_id': {'open_id': oid}, 'sender_type': 'user', 'name': '张三'},
            'message': {'message_id': 'om_' + '0123456789abcdef0123456789abcdef', 'chat_id': 'oc_' + '0123456789abcdef0123456789abcdef',
                        'chat_type': 'group', 'message_type': 'text', 'create_time': '1790000000000',
                        'messageId': 'om_camel_case', 'content': json.dumps({'text': '/stop proj#3 顺便看 #12，别发 secret@example.com'}, ensure_ascii=False),
                        'mentions': [{'id': {'open_id': oid}, 'name': '机器人'}]}}}
        one = replay.sanitize_event(raw)
        two = replay.sanitize_event(raw)
        self.assertEqual(one, two, '同一个值每次要换成同一个假值')
        text = json.loads(one['event']['message']['content'])['text']
        self.assertTrue(text.startswith('/stop '), text)
        self.assertIn('proj#3', text)
        self.assertIn('#12', text)
        self.assertNotIn('secret@example.com', json.dumps(one, ensure_ascii=False))
        self.assertNotIn('张三', json.dumps(one, ensure_ascii=False))
        self.assertNotIn(oid, json.dumps(one, ensure_ascii=False))
        self.assertEqual(one['event']['message']['chat_type'], 'group')
        self.assertEqual(one['event']['message']['message_type'], 'text')
        self.assertEqual(len(one['event']['message']['mentions']), 1)
        self.assertNotEqual('om_camel_case', one['event']['message']['messageId'])
        self.assertIn('fake', one['event']['message']['messageId'])
        fake = one['event']['sender']['sender_id']['open_id']
        self.assertEqual(fake, one['event']['message']['mentions'][0]['id']['open_id'], '前后引用要对得上')
        self.assertEqual(fake, one['operator'], '同一个 ID 换个字段名也要换成同一个假值')
        self.assertNotRegex(fake, r'^ou_[0-9a-f]{12,}$')
        self.assertEqual(len(one['event']['sender']['name']), len('张三'))
        self.assertIn('fake', one['misc'])
        self.assertNotIn('ABCDEF0123456789', one['misc'])

    def test_custom_user_id_leaves_no_fragment_in_fake_id(self):
        replay = load_app('replay')
        one = replay.sanitize_event({'sender': {'sender_id': {'user_id': 'zhang_minming', 'open_id': 'ou_' + '0123456789abcdef'}}})
        got = one['sender']['sender_id']['user_id']
        body = json.dumps(one, ensure_ascii=False)
        self.assertIn('fake', got)
        self.assertNotIn('zhang', body)
        self.assertNotIn('minming', body)
        self.assertTrue(one['sender']['sender_id']['open_id'].startswith('ou_fake_'), '平台固定的 ID 命名空间仍留住，回放形状才像真事件')

    def test_action_value_user_keys_are_sanitized_but_service_keys_stay(self):
        replay = load_app('replay')
        raw = {'action': {'value': {'cmd': '/help', 'zhang_minming': '秘密', 'nested': {'employee_no': 'E1001'}, 'text': '动作值里的普通自定义键',
                                    'perm': 'p1', 'c': 'once', 'n': 'nonce', 'talk': '成员', 'back': 1, 'agent_update': 'devin'}}}
        one = replay.sanitize_event(raw)
        value = one['action']['value']
        body = json.dumps(one, ensure_ascii=False)
        for key in ('cmd', 'perm', 'c', 'n', 'talk', 'back', 'agent_update'):
            self.assertIn(key, value, '服务要认的按钮键名不能换')
        self.assertTrue(any(str(k).startswith('key_fake_') for k in value), value)
        self.assertNotIn('text', value, 'text 是消息内容协议键，不是按钮动作值协议键；在动作值里也是用户可控键')
        self.assertNotIn('zhang_minming', body)
        self.assertNotIn('zhang', body)
        self.assertNotIn('employee_no', body)
        self.assertNotIn('秘密', body)

    def test_user_json_keys_inside_message_text_are_sanitized_when_recording(self):
        replay = load_app('replay')
        secret_key = 'ou_' + '0123456789abcdef'
        inner = json.dumps({secret_key: 'x', 'employee_no': 'E1001', 'text': '正文'}, ensure_ascii=False)
        raw = {'message_type': 'text', 'content': json.dumps({'text': inner}, ensure_ascii=False)}
        one = replay.sanitize_event(raw)
        body = json.dumps(one, ensure_ascii=False)
        self.assertNotIn(secret_key, body)
        self.assertNotIn('employee_no', body)
        self.assertIn('key_fake_', body, '用户在正文里塞进去的 JSON 键也要在录制时就换假键，不能只靠导出拦截')
        text = json.loads(one['content'])['text']
        inner_shape = json.loads(text)
        self.assertIn('text', inner_shape, '平台和服务要读的 text 键不能因为脱敏丢掉')
        self.assertNotIn(secret_key, inner_shape)

        def on(cfg): cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        inst.b.record_channel_event('feishu-lark-message', raw)
        recorded = (inst.inst / 'state' / 'event-shapes.jsonl').read_text(encoding='utf-8')
        self.assertNotIn(secret_key, recorded)
        self.assertNotIn('employee_no', recorded)
        self.assertIn('key_fake_', recorded)

    def test_freshen_times_keeps_scalar_types(self):
        replay = load_app('replay')
        row = replay.freshen_times({'create_time': '0', 'update_time': 0, 'other': 0})
        self.assertIsInstance(row['create_time'], str)
        self.assertIsInstance(row['update_time'], int)
        self.assertEqual(0, row['other'])

    def test_sensitive_patterns_treat_cjk_as_boundary(self):
        """REAL_ID、EMAIL、INTL_PHONE 的边界只看英文字母数字下划线：紧挨汉字也认得，周围的文字不吞掉。"""
        replay = load_app('replay')
        for x, kind, pat in (('ou' + '_abcdef123456', 'id', replay.REAL_ID), ('a@b.example', 'email', replay.EMAIL),
                             ('+1 415-555-0132', 'phone', replay.INTL_PHONE)):
            for pre in ('', ' ', '负', '，', '('):
                for suf in ('', ' ', '处', '。', ')'):
                    text = pre + x + suf
                    with self.subTest(x=x, pre=pre, suf=suf):
                        self.assertIn(kind, [k for _, k in replay.sensitive_hits({'a': text})])
                        self.assertEqual(pat.sub('<M>', text), pre + '<M>' + suf)

    def test_sensitive_scanner_reports_real_ids_mail_phone_and_url(self):
        replay = load_app('replay')
        bad = {'a': 'ou_' + '0123456789abcdef', 'b': 'a@example.com', 'c': '13912345678', 'd': 'https://example.com/x', 'e': 'evt_' + '0123456789abcdef', 'f': '+1 415-555-0132', 'g': '0912345678', 'h': 'OU_' + 'ABCDEF0123456789'}
        hits = replay.sensitive_hits(bad)
        self.assertEqual({'id', 'email', 'phone', 'url'}, {x[1] for x in hits})
        self.assertEqual(8, len(hits))
        self.assertEqual([], replay.sensitive_hits({'a': 'ou_fake_gghij', 'b': 'xxxx', 'message_id': '', 'app': 'main'}))
        self.assertEqual(['id'], [x[1] for x in replay.sensitive_hits({'userid': 'zhangsan'})])


class RecordingTest(unittest.TestCase):
    def test_enable_switch_only_accepts_boolean_true(self):
        def off(cfg):
            cfg['event_recording'] = {'enabled': 'false'}
        inst = Inst(self, cfg_patch=off, lead=False)
        inst.b.record_channel_event('feishu-lark-message', {'message_id': 'om_x', 'content': 'xx'})
        self.assertFalse((inst.inst / 'state' / 'event-shapes.jsonl').exists(), '字符串 false 是真值，但不能当成打开隐私录制')

    def test_status_marks_event_shape_recording_in_chinese_and_english(self):
        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        self.assertIn('正在录事件形状', inst.b.status_text({}))

        def en(cfg):
            cfg['language'] = 'en'
            cfg['event_recording'] = {'enabled': True}
        inst_en = Inst(self, cfg_patch=en, lead=False)
        self.assertIn('event shape recording is on', inst_en.b.status_text({}).lower())

    def test_null_config_sections_fall_back_to_defaults(self):
        def nulls(cfg):
            for key in ('event_recording', 'ambient', 'context', 'routing', 'tasks'):
                cfg[key] = None
        inst = Inst(self, cfg_patch=nulls, lead=False)
        self.assertFalse(inst.b.event_recording_enabled(), 'event_recording: null 要按没写算，默认关')
        self.assertTrue(inst.b.AMB['enabled'], 'ambient: null 要按没写算，用默认值')
        self.assertTrue(inst.b.CTX['enabled'], 'context: null 要按没写算，用默认值')
        self.assertEqual(30, inst.b.ROUTING['talk_min'])
        self.assertTrue(inst.t.T['enabled'], 'tasks: null 要按没写算，用默认值')
        self.assertIn('在跑的任务', inst.b.status_text({}))

    def test_write_failure_stops_recording_logs_once_and_status_says_so(self):
        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        rec = inst.inst / 'state' / 'event-shapes.jsonl'
        rec.parent.mkdir(exist_ok=True)
        rec.mkdir()   # 录制路径被换成目录：追加写一定失败，但消息入口不能跟着倒
        with self.assertLogs('bridge', level='ERROR') as seen:
            for i in range(2):
                ev = inst.ev('写不进去也照收', chat='oc_g', chat_type='group')
                ev['mentions'] = []   # 群里没 @ 机器人：入口按普通一跳处理完，不在测试里另起聊天 worker
                ev.pop('channel', None)
                outcome = inst.b.feishu_lark_message_event(ev)
                self.assertNotEqual('error', outcome.get('status'), outcome)

        status = inst.b.status_text({})
        self.assertIn('录制写不进去，已停', status)
        self.assertNotIn('正在录事件形状；', status)
        lines = [x for x in seen.output if 'event shape recording write failed' in x]
        self.assertEqual(1, len(lines), '同一次写失败只记一次日志，且日志不带事件内容：%s' % lines)
        self.assertNotIn('写不进去也照收', chr(10).join(lines))

        def en(cfg):
            cfg['language'] = 'en'
            cfg['event_recording'] = {'enabled': True}
        inst_en = Inst(self, cfg_patch=en, lead=False)
        rec_en = inst_en.inst / 'state' / 'event-shapes.jsonl'
        rec_en.parent.mkdir(exist_ok=True)
        rec_en.mkdir()
        inst_en.b.record_channel_event('feishu-lark-message', {'message_id': 'om_x'})
        self.assertIn('recording cannot be written and is stopped', inst_en.b.status_text({}).lower())

    def test_size_limit_rotates_once_then_stops_and_status_says_so(self):
        def small(cfg):
            cfg['event_recording'] = {'enabled': True, 'max_bytes': 400, 'rotate_files': 1}
        inst = Inst(self, cfg_patch=small, lead=False)
        raw = lambda: {'message_id': 'om_x', 'chat_id': 'oc_x', 'chat_type': 'p2p', 'sender_id': 'ou_x',
                       'sender_type': 'user', 'content': 'x', 'message_type': 'text', 'create_time': '1'}
        for _ in range(8): inst.b.record_channel_event('feishu-lark-message', raw())
        active = inst.inst / 'state' / 'event-shapes.jsonl'
        backup = inst.inst / 'state' / 'event-shapes.jsonl.1'
        self.assertTrue(active.exists())
        self.assertTrue(backup.exists(), '到单文件上限后要顺次轮转，不直接覆盖')
        self.assertFalse((inst.inst / 'state' / 'event-shapes.jsonl.2').exists())
        self.assertLessEqual(active.stat().st_size, 400)
        self.assertLessEqual(backup.stat().st_size, 400)
        before = (active.stat().st_size, backup.stat().st_size)
        self.assertIsNone(inst.b.record_channel_event('feishu-lark-message', raw()), '活动文件和保留的轮转文件都满了以后停录')
        self.assertEqual(before, (active.stat().st_size, backup.stat().st_size))
        self.assertIn('事件形状录制已到大小上限', inst.b.status_text({}))
        self.assertIn('停录', inst.b.status_text({}))

        backup.unlink()   # 用户导出后手工清掉一份轮转文件，下一次录制应自动恢复，不用改配置
        self.assertIsNotNone(inst.b.record_channel_event('feishu-lark-message', raw()))
        self.assertNotIn('事件形状录制已到大小上限', inst.b.status_text({}))

    def test_recorded_row_and_export_mark_owner_and_bot_fake_ids(self):
        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        raw = {'type': 'event', 'app': 'main', 'event_type': 'im.message.receive_v1', 'event': {
            'sender': {'sender_id': {'open_id': inst.b.OWNER_OPEN_ID}, 'sender_type': 'user', 'name': '主人'},
            'message': {'message_id': 'om_real_message', 'chat_id': 'oc_real_group', 'chat_type': 'group', 'message_type': 'text',
                        'create_time': '1', 'content': json.dumps({'text': '@_user_1 看一下'}, ensure_ascii=False),
                        'mentions': [{'id': {'open_id': inst.b.BOT_OPEN_ID}, 'name': '机器人'}]}}}
        self.assertIsNotNone(inst.b.record_channel_event('feishu-gateway', raw))
        rows_in = [json.loads(x) for x in (inst.inst / 'state' / 'event-shapes.jsonl').read_text(encoding='utf-8').splitlines()]
        row = rows_in[-1]
        roles = row.get('roles') or {}
        self.assertTrue(roles.get('owner', '').startswith('ou_fake_'), roles)
        self.assertTrue(roles.get('bot', '').startswith('ou_fake_'), roles)
        self.assertNotIn(inst.b.OWNER_OPEN_ID, json.dumps(row, ensure_ascii=False))
        self.assertNotIn(inst.b.BOT_OPEN_ID, json.dumps(row, ensure_ascii=False))
        shape = row['shape']['event']
        self.assertEqual(roles['owner'], shape['sender']['sender_id']['open_id'])
        self.assertEqual(roles['bot'], shape['message']['mentions'][0]['id']['open_id'])

        replay = load_app('replay')
        rows, bad = replay.export_rows([str(inst.inst / 'state' / 'event-shapes.jsonl')])
        self.assertEqual([], bad)
        self.assertEqual(roles, rows[0].get('roles'), '导出行要标出哪个假 ID 是主人、哪个是机器人')

    def test_default_off_and_enabled_records_only_sanitized_shape(self):
        inst = Inst(self, lead=False)
        raw = {'message_id': 'om_realish', 'chat_id': 'oc_realish', 'chat_type': 'p2p', 'sender_id': 'ou_realish',
               'sender_type': 'user', 'content': '秘密原文', 'message_type': 'text', 'create_time': str(int(time.time() * 1000))}
        inst.b.record_channel_event('feishu-lark-message', raw)
        state = inst.inst / 'state' / 'event-shapes.jsonl'
        self.assertFalse(state.exists(), '默认关：一行也不录')

        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst2 = Inst(self, cfg_patch=on, lead=False)
        inst2.b.record_channel_event('feishu-lark-message', raw)
        rows = [json.loads(x) for x in state.read_text(encoding='utf-8').splitlines() if x.strip()] if state.exists() else []
        rows2 = [json.loads(x) for x in (inst2.inst / 'state' / 'event-shapes.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]
        self.assertEqual([], rows)
        self.assertEqual(1, len(rows2))
        row = rows2[0]
        self.assertEqual(row['source'], 'feishu-lark-message')
        body = json.dumps(row, ensure_ascii=False)
        self.assertNotIn('秘密原文', body)
        self.assertNotIn('om_realish', body)
        self.assertNotIn('ou_realish', body)
        self.assertEqual(row['shape']['chat_type'], 'p2p')
        self.assertEqual(row['shape']['message_type'], 'text')

    def test_recorded_shapes_export_through_script(self):
        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        base = {'chat_id': 'oc_realish', 'chat_type': 'p2p', 'sender_id': 'ou_realish', 'sender_type': 'user', 'message_type': 'text', 'create_time': str(int(time.time() * 1000))}
        inst.b.record_channel_event('feishu-lark-message', dict(base, message_id='om_realish1', content='秘密'))
        inst.b.record_channel_event('feishu-lark-message', dict(base, message_id='om_realish2', content='另一个更长的正文'))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = subprocess.run([sys.executable, str(EXPORT), str(inst.inst / 'state' / 'event-shapes.jsonl'), '--output', str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            rows = [json.loads(x) for x in out.read_text(encoding='utf-8').splitlines()]
            self.assertEqual(1, len(rows), '同结构不同正文和 ID 的去重成一条')
            body = json.dumps(rows, ensure_ascii=False)
            self.assertNotIn('秘密', body)
            self.assertNotIn('om_realish', body)

    def test_concurrent_entry_threads_append_whole_json_lines(self):
        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        raw = {'message_id': 'om_realish', 'chat_id': 'oc_realish', 'chat_type': 'p2p', 'sender_id': 'ou_realish',
               'sender_type': 'user', 'content': '秘密原文' * 2000, 'message_type': 'text', 'create_time': str(int(time.time() * 1000))}
        threads = [threading.Thread(target=inst.b.record_channel_event, args=('wecom', dict(raw, msgid='wx_' + str(i)))) for i in range(8)]
        for x in threads: x.start()
        for x in threads: x.join()
        lines = (inst.inst / 'state' / 'event-shapes.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(8, len(lines))
        for line in lines: self.assertEqual('wecom', json.loads(line)['source'])

    def test_real_entry_helpers_record_their_source_before_dispatch(self):
        def on(cfg):
            cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)
        inst.b.feishu_lark_message_event({'chat_id': 'oc_x', 'chat_type': 'p2p', 'sender_id': 'ou_x', 'sender_type': 'user', 'content': 'xx'})
        inst.b.wecom_message_event({'type': 'message', 'msgid': 'wx_x', 'chattype': 'single', 'userid': 'wx_u', 'text': '', 'msgtype': 'text'})
        inst.b.feishu_lark_kind_event({'operator': 'ou_x', 'action': {'value': {'cmd': '/help'}}}, 'card')
        inst.b.feishu_lark_kind_event({'operator': 'ou_x', 'event_key': 'secret-menu'}, 'menu')
        inst.b.feishu_lark_kind_event({'event': {'x': 'secret-task'}}, 'task')
        inst.b.feishu_gateway_receive({'type': 'event', 'app': 'main', 'event_type': 'unknown.shape', 'event': {'x': 'secret'}})
        rows = [json.loads(x) for x in (inst.inst / 'state' / 'event-shapes.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(['feishu-lark-message', 'wecom', 'feishu-lark-card', 'feishu-lark-menu', 'feishu-lark-task', 'feishu-gateway'], [x['source'] for x in rows])
        self.assertNotIn('secret', json.dumps(rows, ensure_ascii=False))
        self.assertNotIn('secret-menu', json.dumps(rows, ensure_ascii=False))


class ExportTest(unittest.TestCase):
    def run_export(self, rows, out):
        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / 'in.jsonl'
            inp.write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows), encoding='utf-8')
            return subprocess.run([sys.executable, str(EXPORT), str(inp), '--output', str(out)], capture_output=True, text=True)

    def test_export_dedupes_by_shape(self):
        shape = {'message_id': 'om_fake_a', 'content': 'xx', 'message_type': 'text'}
        rows = [{'schema': 1, 'source': 'feishu-lark-message', 'shape': shape}, {'schema': 1, 'source': 'feishu-lark-message', 'shape': dict(shape)}]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(1, len(out.read_text(encoding='utf-8').splitlines()))

    def test_export_accepts_checked_in_fixture_shapes(self):
        replay = load_app('replay')
        rows, bad = replay.export_rows(['tests/fixtures/channel_events.jsonl'])
        source_rows = [json.loads(x) for x in FIXTURES.read_text(encoding='utf-8').splitlines() if x.strip()]
        self.assertEqual([], bad)
        self.assertEqual(len({replay.canonical(x) for x in source_rows}), len(rows))

    def test_export_dedupes_same_shape_even_when_text_length_differs(self):
        rows = [
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'message_id': 'om_fake_a', 'content': 'xx', 'message_type': 'text'}},
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'message_id': 'om_fake_b', 'content': 'xxxxxxxx', 'message_type': 'text'}},
        ]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(1, len(out.read_text(encoding='utf-8').splitlines()), '正文和假 ID 的具体占位不该当成新形状')

    def test_export_shape_includes_sender_and_mention_roles(self):
        roles = {'owner': 'ou_fake_owner', 'bot': 'ou_fake_bot'}
        def row(sender, mention):
            return {'schema': 1, 'source': 'feishu-lark-message', 'roles': dict(roles),
                    'shape': {'chat_id': 'oc_fake_g', 'chat_type': 'group', 'sender_id': sender, 'sender_type': 'user',
                              'content': 'xxxx', 'message_type': 'text', 'create_time': '0',
                              'mentions': [{'id': mention, 'name': 'xx'}]}}
        rows = [
            row('ou_fake_owner', 'ou_fake_bot'),    # 主人 @ 机器人
            row('ou_fake_mate', 'ou_fake_bot'),     # 同事 @ 机器人：同一个机器人，发的人角色不同
            row('ou_fake_owner', 'ou_fake_mate'),   # 主人 @ 别人：同一个人发，@ 的对象角色不同
            row('ou_fake_bot', 'ou_fake_mate'),     # 机器人发言这个来源形状也按发送人角色分开
            row('ou_fake_other', 'ou_fake_bot'),    # 另一个“其他人”仍是同一种角色形状，不新增
        ]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(4, len(out.read_text(encoding='utf-8').splitlines()), '发送人角色和 @ 对象角色都要算进去重形状')

        def gateway_row(sender, mention):
            return {'schema': 1, 'source': 'feishu-gateway', 'roles': dict(roles),
                    'shape': {'type': 'event', 'app': 'main', 'event_type': 'im.message.receive_v1', 'event': {
                        'sender': {'sender_id': {'open_id': sender}, 'sender_type': 'user'},
                        'message': {'message_id': 'om_fake_m', 'chat_id': 'oc_fake_g', 'chat_type': 'group', 'message_type': 'text',
                                    'create_time': '0', 'content': json.dumps({'text': 'xxxx'}, ensure_ascii=False),
                                    'mentions': [{'id': {'open_id': mention}, 'name': 'xx'}]}}}}
        rows = [gateway_row('ou_fake_owner', 'ou_fake_bot'), gateway_row('ou_fake_mate', 'ou_fake_bot'), gateway_row('ou_fake_owner', 'ou_fake_mate')]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(3, len(out.read_text(encoding='utf-8').splitlines()), '网关原始形状的 sender_id/open_id 嵌套也要认出角色')

    def test_export_shape_includes_whether_text_is_a_command_and_which_one(self):
        rows = [
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'content': '/help', 'message_type': 'text'}},
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'content': '/HELP 现在', 'message_type': 'text'}},
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'content': '/tasks', 'message_type': 'text'}},
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'content': '/unknown', 'message_type': 'text'}},
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'content': '帮我写一页文档', 'message_type': 'text'}},
        ]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            kept = [json.loads(x)['shape']['content'] for x in out.read_text(encoding='utf-8').splitlines()]
            self.assertEqual(4, len(kept), '命令词和“是不是命令”都要算进形状；同一个命令大小写和参数不算新形状')
            self.assertIn('/help', kept)
            self.assertIn('/tasks', kept)
            self.assertIn('/unknown', kept)
            self.assertIn('帮我写一页文档', kept)

    def test_export_keeps_missing_string_and_present_string_as_different_shapes(self):
        rows = [
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'message_id': '', 'message_type': 'text'}},
            {'schema': 1, 'source': 'feishu-lark-message', 'shape': {'message_id': 'om_fake_a', 'message_type': 'text'}},
        ]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(2, len(out.read_text(encoding='utf-8').splitlines()), '空串缺字段和有 ID 不是同一个行为形状')

    def test_export_rejects_realistic_secret_shapes_without_writing(self):
        rows = [{'schema': 1, 'source': 'feishu-lark-message', 'shape': {'message_id': 'ou_' + '0123456789abcdef', 'x': 'a@example.com'}}]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('拒绝导出', r.stderr + r.stdout)
            self.assertFalse(out.exists())

    def test_export_scans_dictionary_keys_without_writing(self):
        rows = [{'schema': 1, 'source': 'feishu-lark-card', 'shape': {'action': {'value': {'ou_' + '0123456789abcdef': 'x'}}}}]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = self.run_export(rows, out)
            self.assertNotEqual(r.returncode, 0, '像真实 ID 的键也不能导出')
            self.assertIn('拒绝导出', r.stderr + r.stdout)
            self.assertFalse(out.exists())


def fixture_message_id(row):
    shape = row.get('shape') or {}
    if row.get('source') == 'wecom': return shape.get('msgid') or ''
    if row.get('source') == 'feishu-gateway': return ((shape.get('event') or {}).get('message') or {}).get('message_id') or ''
    return shape.get('message_id') or ''


class ReplayRolesTest(unittest.TestCase):
    def test_replay_maps_recorded_owner_and_bot_roles_before_matching_group_at(self):
        def ids(cfg):
            cfg['owner_open_id'] = 'ou_owner_fake'
            cfg['bot_open_id'] = 'ou_bot_fake'
        inst = Inst(self, cfg_patch=ids, lead=False)
        row = {'schema': 1, 'source': 'feishu-gateway',
               'roles': {'owner': 'ou_fake_recorded_owner', 'bot': 'ou_fake_recorded_bot'},
               'shape': {'type': 'event', 'app': 'main', 'event_type': 'im.message.receive_v1', 'event': {
                   'sender': {'sender_id': {'open_id': 'ou_fake_recorded_owner'}, 'sender_type': 'user', 'name': 'xx'},
                   'message': {'message_id': 'om_fake_roles', 'chat_id': 'oc_fake_group', 'chat_type': 'group', 'message_type': 'text',
                               'create_time': '0', 'content': json.dumps({'text': '@_user_1 xxxx'}, ensure_ascii=False),
                               'mentions': [{'id': {'open_id': 'ou_fake_recorded_bot'}, 'name': 'xx'}]}}}}
        replay = load_app('replay')
        without_roles = json.loads(json.dumps(row, ensure_ascii=False))
        without_roles.pop('roles')
        outcome = replay.replay_row(inst.b, without_roles)
        self.assertEqual('skipped', outcome.get('status'), outcome)
        self.assertEqual('not-addressed', outcome.get('reason'), outcome)

        outcome = replay.replay_row(inst.b, row)
        self.assertIn(outcome.get('status'), ('queued', 'answered', 'member'), outcome)


class FixtureReplayTest(unittest.TestCase):
    def test_every_fixture_enters_real_service_entry_without_error_or_silent_loss(self):
        self.assertTrue(FIXTURES.is_file(), '先手写一批 channel_events.jsonl fixtures 打底')
        rows = [json.loads(x) for x in FIXTURES.read_text(encoding='utf-8').splitlines() if x.strip()]
        self.assertGreaterEqual(len(rows), 6)
        def ids(cfg):
            cfg['owner_open_id'] = 'ou_owner_fake'
            cfg['bot_open_id'] = 'ou_bot_fake'
        inst = Inst(self, cfg_patch=ids)   # 缺 chat_type 的群消息让主控真的转交、主负责人真的派活，任务来源这条链也被回放压到
        inst.respond = lambda prompt, env, cmd: '[转交] proj 做' if 'om_fake_in1' in prompt else '收到'
        inst.lead_script.append('[派活]\n仓库: %s\n标题: 写一页文档\n角色: 开发\n验证: true\n任务书:\n写一页文档。\n[/派活]' % inst.repo)
        real_lark = inst.b.lark
        def fake_lark(args, stdin=None, timeout=60):
            if '+chats-get' in args or (args[:2] == ['im', 'chats'] and 'get' in args):
                return type('R', (), {'stdout': json.dumps({'data': {'chat_mode': 'p2p'}}), 'returncode': 0, 'stderr': ''})()
            return real_lark(args, stdin, timeout)
        inst.b.lark = fake_lark   # 菜单卡片只在私聊生效：假传输按私聊答，卡片点击才走得到真实命令分支
        replay = load_app('replay')
        outcomes = []
        for row in rows:
            with self.subTest(name=row.get('name'), source=row.get('source')):
                outcome = replay.replay_row(inst.b, row)
                outcomes.append((row.get('name'), outcome, fixture_message_id(row)))
                self.assertIsInstance(outcome, dict)
                self.assertNotEqual(outcome.get('status'), 'error', outcome)
                self.assertTrue(outcome.get('reason'), outcome)
        inst.drain()
        if inst.lead_script:
            inst.wake_lead()
            inst.drain()
        def acknowledged(mid):
            for typ, ref, text in inst.sent:
                if typ == 'reply' and ref == mid: return True
                if typ == 'lark' and mid and mid in ref and 'reactions' in ref: return True
                if typ == 'wecom' and mid and mid in text: return True
            return False
        for name, outcome, mid in outcomes:
            if outcome.get('status') in ('queued', 'answered', 'member', 'cancelled'):
                self.assertTrue(acknowledged(mid), (name, mid, outcome, inst.sent))   # 收下的至少要有表情/在想/回复之一
        card_replies = [x[1] for x in inst.sent if x[0] == 'reply']
        self.assertIn('card-evt_fake_click', card_replies, '卡片里的菜单命令要真的当成一条命令回出来')
        queued = [x for x in outcomes if x[1].get('status') == 'queued']
        self.assertTrue(queued, outcomes)
        self.assertTrue(any(x[1].get('status') == 'skipped' for x in outcomes), outcomes)
        self.assertGreaterEqual(len(inst.streams), len(queued), (outcomes, inst.streams))   # 卡片点击里的菜单命令会额外进一队
        log_path = inst.inst / 'logs' / 'bridge.log'
        log_text = log_path.read_text(encoding='utf-8') if log_path.exists() else ''
        self.assertNotIn('worker error', log_text)
        self.assertNotIn('Traceback', log_text)
        self.assertTrue(inst.sent, '收下的事件要有回复或服务直接答的话')
        self.assertTrue(any(not x.get('chat') for x in inst.t.all_tasks()), '转交链要真的派成一件后台活')


if __name__ == '__main__':
    unittest.main()
