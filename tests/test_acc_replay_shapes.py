"""事件形状录制和导出的盲验收：录下的文件里不留真值的任何一段，导出不把服务处理方式不同的事件并掉。

约定（作者任务书 _tmp/factory/replay/brief.md）：打开录制后所有字符串值换掉，ID 换成假 ID，不存任何真值；导出按形状去重。
录的时候留着斜杠命令开头的命令词，是因为服务按它分流，所以去重后正文和每个命令词要各留一条。
Input:  app/replay.py 的脱敏函数、临时实例、scripts/export_event_shapes.py
Output: unittest 结果
Pos:    tests/ 下录制和导出的验收判据；不连 IM、不联网、不调真智能体
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_accept_flow import Inst  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / 'scripts' / 'export_event_shapes.py'


def load_replay():
    spec = importlib.util.spec_from_file_location('yb_acc_replay', ROOT / 'app' / 'replay.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RecordedValueTest(unittest.TestCase):
    def test_recorded_id_keeps_no_part_of_the_real_value(self):
        """企业自己定的 user_id 也是 ID：换成假值后，真值的任何一段都不该留在录制里。"""
        replay = load_replay()
        name, surname = 'zhang', 'minming'
        real_uid = name + '_' + surname
        shape = replay.sanitize_event({'sender': {'sender_id': {'open_id': 'ou_' + '7f3a9c2e' * 4, 'user_id': real_uid}, 'sender_type': 'user'}})
        got = shape['sender']['sender_id']['user_id']
        body = json.dumps(shape, ensure_ascii=False)
        self.assertIn('fake', got, 'ID 要换成假值')
        self.assertNotIn(name, body, '真 ID 下划线前的一段留在了录制里')
        self.assertNotIn(surname, body, '真 ID 的一段留在了录制里')


class ExportKeepsBehaviorsTest(unittest.TestCase):
    def test_export_keeps_plain_text_and_each_command(self):
        """私聊里正文、/help、/tasks 的结构一样，服务处理方式不一样：导出后三种要都在。"""
        def on(cfg): cfg['event_recording'] = {'enabled': True}
        inst = Inst(self, cfg_patch=on, lead=False)

        def gateway_event(n, text):
            message = {'message_id': 'om_' + 'sample' + str(n) * 8, 'chat_id': 'oc_' + 'chat' + str(n) * 7, 'chat_type': 'p2p', 'message_type': 'text',
                       'create_time': str(int(time.time() * 1000)), 'content': json.dumps({'text': text}, ensure_ascii=False)}
            return {'type': 'event', 'app': 'main', 'event_type': 'im.message.receive_v1',
                    'event': {'sender': {'sender_id': {'open_id': 'ou_' + 'owner' + str(n) * 6}, 'sender_type': 'user'}, 'message': message}}
        texts = ['/help', '帮我写一页文档', '/tasks']
        for n, text in enumerate(texts): inst.b.record_channel_event('feishu-gateway', gateway_event(n, text))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'out.jsonl'
            r = subprocess.run([sys.executable, str(EXPORT), str(inst.inst / 'state' / 'event-shapes.jsonl'), '--output', str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            rows = [json.loads(x) for x in out.read_text(encoding='utf-8').splitlines()]
        kept = [json.loads(x['shape']['event']['message']['content'])['text'] for x in rows]
        self.assertIn('/help', kept, kept)
        self.assertIn('/tasks', kept, kept)
        self.assertTrue(any(not t.startswith('/') for t in kept), '正文消息被当成重复丢掉了：%s' % kept)


if __name__ == '__main__':
    unittest.main()
