"""撤回即中止和 /cancel（3.28.0）。

Input:  test_accept_flow.Inst 的临时实例；stream_claude 用真的，claude 换成一个按提示词睡觉的假子进程
Output: unittest 结果
Pos:    bridge.recall、cancel_cmd、handle 的中止收尾、run_claude 的收件格作废；不调真模型，内容全是虚构的
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

FAKE = r'''import json, os, subprocess, sys, time
prompt = sys.stdin.read()
if "SLOW" in prompt:
    c = subprocess.Popen(["sleep", "300"]); open(os.environ["CHILD_PID"], "w").write(str(c.pid))
    time.sleep(300)
print(json.dumps({"type": "result", "result": "好的", "is_error": False, "session_id": "s1", "usage": {}, "total_cost_usd": 0}), flush=True)
'''


class CancelTest(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self); self.b = self.e.b
        d = Path(self.e.base); (d / 'fake.py').write_text(FAKE); self.pidf = d / 'child.pid'
        os.environ['CHILD_PID'] = str(self.pidf); self.addCleanup(os.environ.pop, 'CHILD_PID', None)
        self.b.base_cmd = lambda stream=False, layer=None: [sys.executable, str(d / 'fake.py')]
        self.runs = []
        real = self.e.real_stream

        def stream(cmd, prompt, env, on_extra=None):
            self.runs.append(prompt)
            box = env.get('FCB_BOX')
            if box and 'SLOW' in prompt:   # 这一轮已经用命令交了一块，落盘的那份也在
                self.b.BOXES[box]['blocks'].append({'op': 'quiet'})
                os.makedirs(self.b.BOX_DIR, exist_ok=True)
                self.b.save(self.b._box_file(self.idem), {'blocks': [{'op': 'quiet'}]})
            return real(cmd, prompt, env, on_extra)
        self.b.stream_claude = stream
        self.idem = None
        self.addCleanup(self.stop_active)

    def stop_active(self):
        for a in list(self.b.ACTIVE.values()):
            p = a.get('p')
            if p and p.poll() is None:
                self.b.kill_tree(p.pid)
                p.wait()

    def say(self, text, **kw):
        ev = self.e.ev(text, **kw)
        if 'SLOW' in text: self.idem = ev['message_id']
        self.b.dispatch(ev); return ev

    def wait(self, cond, sec=15):
        end = time.time() + sec
        while time.time() < end and not cond(): time.sleep(0.05)
        self.assertTrue(cond())

    def replies(self): return [x[2] for x in self.e.sent if x[0] == 'reply']

    def child_dead(self):
        pid = int(self.pidf.read_text())
        try: os.kill(pid, 0)
        except ProcessLookupError: return True
        return False

    def test_cancel_running_turn(self):
        ev = self.say('SLOW 一')
        self.wait(lambda: ev['message_id'] in self.b.ACTIVE and self.b.ACTIVE[ev['message_id']]['p'] and self.pidf.exists())
        t0 = time.time(); self.say('/cancel')
        self.assertEqual(self.replies(), ['停了'])
        self.wait(lambda: ev['message_id'] not in self.b.ACTIVE); self.assertLess(time.time() - t0, 5)
        self.assertEqual(self.replies(), ['停了'])                       # 被中止的这轮没回复
        self.wait(self.child_dead)                                      # 连子进程一起杀
        self.assertEqual(self.b.BOXES, {}); self.assertFalse(os.path.exists(self.b._box_file(ev['message_id'])))   # 收件格作废，落盘的也删
        self.assertEqual(len(self.runs), 1)                             # 没补跑
        self.wait(lambda: f"p2p:oc_p|{ev['message_id']}" not in self.b.pending)   # 记成处理完
        self.say('你好'); self.wait(lambda: '好的' in self.replies())    # 下一条照常跑

    def test_cancel_nothing_running(self):
        self.say('/cancel'); self.assertEqual(self.replies(), ['没有在跑的'])

    def test_suanle_without_running_is_normal_message(self):
        self.say('算了'); self.wait(lambda: '好的' in self.replies())   # 当普通消息跑，不被吞
        self.assertNotIn('没有在跑的', self.replies())

    def test_suanle_cancels_running(self):
        ev = self.say('SLOW 六'); self.wait(lambda: self.pidf.exists())
        self.say('算了'); self.wait(lambda: ev['message_id'] not in self.b.ACTIVE)
        self.assertEqual(self.replies(), ['停了'])

    def test_recall_without_type_ignored(self):
        ev = self.say('SLOW 七'); self.wait(lambda: self.pidf.exists())
        self.b.recall(ev['message_id'], ''); self.assertIn(ev['message_id'], self.b.ACTIVE)
        self.b.recall(ev['message_id'], 'message_owner'); self.wait(lambda: ev['message_id'] not in self.b.ACTIVE)

    def test_cancel_during_redo_does_not_poison_next_turn(self):
        """补发时重跑被撤回：Cancelled 不冲出 handle，ACTIVE、TL 都清；下一条（压缩）照常跑。"""
        ev = self.e.ev('你好'); mid = ev['message_id']
        def deliver(ev_, key, result, in_thread, sent, redo=None):
            self.b.ACTIVE[mid]['cancel'] = True; raise self.b.Cancelled()
        orig = self.b.deliver; self.b.deliver = deliver
        self.b.dispatch(ev); self.wait(lambda: mid not in self.b.ACTIVE); self.e.drain()
        self.assertEqual(self.replies(), []); self.assertIsNone(getattr(self.b.TL, 'act', None))
        self.assertNotIn(f"p2p:oc_p|{mid}", self.b.pending)
        self.b.deliver = orig; self.runs.clear()
        self.say('下一条'); self.wait(lambda: '好的' in self.replies())   # 同一个 worker 的下一轮没被误杀

    def test_wecom_said_no_extra_reply(self):
        ev = self.e.ev('x', channel='wecom'); self.e.sent.clear()
        self.b.turn_cancelled_end(ev, None, '中止', True)
        self.assertEqual([x for x in self.e.sent if x[0] == 'wecom'], [])
        self.b.turn_cancelled_end(ev, None, '中止', False)
        self.assertEqual(len([x for x in self.e.sent if x[0] == 'wecom']), 1)

    def test_cancel_only_own_turn(self):
        ev = self.say('SLOW 甲', sender=A.OWNER)
        self.wait(lambda: self.pidf.exists())
        self.say('/cancel', sender=A.MATE, chat='oc_p')              # 别人的 /cancel 不动这一轮
        self.assertEqual(self.replies(), ['没有在跑的']); self.assertIn(ev['message_id'], self.b.ACTIVE)
        self.say('/cancel'); self.wait(lambda: ev['message_id'] not in self.b.ACTIVE)

    def test_recall_running(self):
        ev = self.say('SLOW 二')
        self.wait(lambda: self.pidf.exists())
        self.b.recall(ev['message_id'], 'message_owner')
        self.wait(lambda: ev['message_id'] not in self.b.ACTIVE); self.wait(self.child_dead)
        self.assertEqual(self.replies(), []); self.assertEqual(self.b.BOXES, {})
        self.assertFalse(os.path.exists(self.b._box_file(ev['message_id']))); self.assertEqual(len(self.runs), 1)
        self.b.recall(ev['message_id'], 'message_owner')                # 重复撤回：不报错
        self.say('你好'); self.wait(lambda: '好的' in self.replies())

    def test_recall_queued(self):
        first = self.say('SLOW 三')
        self.wait(lambda: self.pidf.exists())
        second = self.say('排在后面的')
        self.assertIn(f"p2p:oc_p|{second['message_id']}", self.b.pending)
        self.b.recall(second['message_id'], 'message_owner')
        self.assertNotIn(f"p2p:oc_p|{second['message_id']}", self.b.pending)   # pending.json 里没了
        self.b.recall(first['message_id'], 'message_owner')
        self.wait(lambda: not self.b.pending)
        self.e.drain()
        self.assertEqual(len(self.runs), 1); self.assertEqual(self.replies(), [])   # 排队的没跑

    def test_recall_before_message_and_not_owner(self):
        self.b.recall('om_early', 'message_owner')                      # 撤回比消息先到
        ev = self.e.ev('你好'); ev['message_id'] = 'om_early'; self.b.dispatch(ev); self.e.drain()
        self.assertEqual(self.runs, [])
        ev2 = self.say('SLOW 四'); self.wait(lambda: self.pidf.exists())
        self.b.recall(ev2['message_id'], 'group_owner')                 # 不是本人撤的：不动
        self.assertIn(ev2['message_id'], self.b.ACTIVE)
        self.b.recall(ev2['message_id'], 'message_owner'); self.wait(lambda: ev2['message_id'] not in self.b.ACTIVE)

    def test_background_tasks_untouched(self):
        t = self.e.task(status='running')
        ev = self.say('SLOW 五'); self.wait(lambda: self.pidf.exists())
        self.say('/cancel'); self.wait(lambda: ev['message_id'] not in self.b.ACTIVE)
        self.assertEqual(self.e.t.load(t['id'])['status'], 'running')


if __name__ == '__main__': unittest.main()
