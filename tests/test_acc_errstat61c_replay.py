"""acc-errstat61c 回放：服务异常归类命令第二轮验收（r1-6550cf8b）在真实入口红出的两个场景。

Input:  test_accept_flow 的临时实例；实例里的 bridge.log
Output: unittest 结果；当前实现下按任务书口径应红出具体场景
Pos:    验收人补写的回放样本，不改产品代码；只写这轮走到的用户可见问题
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class DiagErrorsLocationReplayTest(unittest.TestCase):
    """diag --errors / /status --errors：归类位置要对得上产品代码，--detail 里产品帧要留文件名。"""

    def ts(self, ago=0):
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - ago))

    def write_log(self, e, lines):
        logdir = e.inst / 'logs'
        logdir.mkdir(exist_ok=True)
        for name in os.listdir(logdir):
            if name.startswith('bridge.log'):
                os.unlink(logdir / name)
        (logdir / 'bridge.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def test_stdlib_init_frame_is_not_product_code(self):
        """最后一个产品帧在 tasks_finish.py:_finish、再往外是标准库 json/__init__.py：归类位置应写产品那一帧。
        实例里有 channels/__init__.py，按文件名认产品代码会把标准库的 __init__.py 也当成自己的，
        位置写成“__init__.py 的 loads”，不同的产品函数出的错还会并成一类。"""
        e = A.Inst(self)
        self.write_log(e, [self.ts() + ' ERROR 中文异常', 'Traceback (most recent call last):',
                           '  File "/opt/releases/6.0.0/tasks_finish.py", line 271, in _finish',
                           '  File "/usr/lib/python3.12/json/__init__.py", line 293, in loads',
                           'ValueError: 解码失败：不是 JSON'])
        out = e.t.diag_text('--errors')
        self.assertIn('tasks_finish.py', out, '归类位置应落在产品代码 tasks_finish.py:_finish')
        self.assertNotIn('__init__.py', out, '标准库的 __init__.py 不是产品代码，不该当成归类位置')

    def test_detail_keeps_product_file_name_in_frames(self):
        """--detail 给的是查问题用的 traceback：产品帧的文件名要留着（只换掉家目录/实例目录前缀），
        不能整个路径换成 ~，否则几帧都是 File "~" 分不清是哪个文件。"""
        e = A.Inst(self)
        self.write_log(e, [self.ts() + ' ERROR 处理失败', 'Traceback (most recent call last):',
                           '  File "' + str(e.inst) + '/bridge_routing.py", line 30, in route',
                           '  File "' + str(e.inst) + '/tasks.py", line 500, in main',
                           "KeyError: 'chat'"])
        detail = e.t.diag_text('--errors --detail 1')
        self.assertIn('KeyError', detail)
        self.assertIn('bridge_routing.py', detail, '--detail 里产品帧要留文件名 bridge_routing.py')
        self.assertIn('tasks.py', detail, '--detail 里产品帧要留文件名 tasks.py')


if __name__ == '__main__':
    unittest.main()
