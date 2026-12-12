"""测试实例收尾：会话工作线程先停，登记过的后台线程等完，临时实例目录最后才删。

Input:  test_accept_flow.Inst 的临时实例；不连 IM、不调真智能体
Output: unittest 结果
Pos:    N8 的行为钉：后台线程不能比实例目录活得久；扫描测试里绕开收尾直接 rmtree 实例目录的棘轮在 test_instance_cleanup_ratchet.py
"""
import sys, threading, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bases  # noqa: E402
import test_accept_flow as A  # noqa: E402


class InstanceCleanupTest(unittest.TestCase):
    def test_finish_instance_threads_stops_chat_worker(self):
        e = A.Inst(self)
        ev = e.ev('你好')
        e.b.dispatch(ev); e.drain()
        self.assertTrue(e.b.workers, '造出一个会话工作线程后再收尾')
        self.assertTrue(any(t.is_alive() and t.name.startswith('yb-bg-worker') for t in threading.enumerate()),
                        '会话工作线程要命名登记，收尾才认得出')
        bases.finish_instance_threads(self, e, timeout=5)
        self.assertEqual([], [t.name for t in threading.enumerate() if t.is_alive() and t.name.startswith('yb-bg-worker')])


    def test_finish_waits_registered_late_writer(self):
        """登记过的后台线程晚一点写状态：收尾先等完，实例目录要删的时候它不会再往里写。"""
        e = A.Inst(self)
        target = e.inst / 'state' / 'late-write.marker'
        def slow():
            time.sleep(0.2)
            target.write_text('done', encoding='utf-8')
        th = e.t.agents.bg_start('yb-bg-test-late-write', slow)
        bases.finish_instance_threads(self, e, timeout=5)
        self.assertFalse(th.is_alive())
        self.assertEqual(target.read_text(encoding='utf-8'), 'done')


    def test_timeout_reports_live_thread_name(self):
        e = A.Inst(self)
        th = e.t.agents.bg_start('yb-bg-test-timeout-report', lambda: time.sleep(0.6))
        with self.assertRaises(AssertionError) as caught:
            bases.finish_instance_threads(self, e, timeout=0.1)
        self.assertIn('yb-bg-test-timeout-report', str(caught.exception))
        th.join(2)


if __name__ == '__main__': unittest.main()
