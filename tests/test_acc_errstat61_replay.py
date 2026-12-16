"""acc-errstat61 回放：服务异常归类命令在真实入口验收时红出的场景。

Input:  test_accept_flow 的临时实例；实例里的 bridge.log / bridge.log.N.gz
Output: unittest 结果；当前实现下按任务书口径应红出具体场景
Pos:    验收人补写的回放样本，不改产品代码；只写这轮走到的用户可见问题
"""
import gzip
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class DiagErrorsReplayTest(unittest.TestCase):
    """diag --errors / /status --errors：参数越界、隐私和 gz 轮转内存。"""

    def ts(self, ago=0):
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - ago))

    def write_log(self, e, lines):
        logdir = e.inst / 'logs'
        logdir.mkdir(exist_ok=True)
        for name in os.listdir(logdir):
            if name.startswith('bridge.log'):
                os.unlink(logdir / name)
        (logdir / 'bridge.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def test_out_of_range_days_are_rejected_not_clamped(self):
        """--days 0/61 是写错参数：要当场说清范围，不能静默改成 1/60 天还报 ok。"""
        e = A.Inst(self)
        self.write_log(e, [self.ts() + ' ERROR boundary sentinel 1'])
        for days in ('0', '61'):
            with self.subTest(days=days):
                out = e.t.diag_text('--errors --days ' + days)
                self.assertIn('--days 要写 1 到 60 的整数。', out)
                self.assertNotIn('服务异常 1 类', out)

    def test_default_and_detail_do_not_expose_people_or_original_message_text(self):
        """异常文字里的人名和用户消息原文不能进归类键，也不能在 --detail 里原样露出。"""
        e = A.Inst(self)
        person, original = '张小明', '别把这句私信原文发出去'
        self.write_log(e, [self.ts() + f' ERROR worker failed 用户 {person} 原话 {original} 编号 7'])
        default = e.t.diag_text('--errors --days 7')
        self.assertNotIn(person, default, '无 Traceback 的默认归类键也不能带人名')
        self.assertNotIn(original, default, '无 Traceback 的默认归类键也不能带消息原文')
        self.write_log(e, [
            self.ts() + f' ERROR worker failed 用户 {person} 原话 {original} 编号 7',
            'Traceback (most recent call last):',
            '  File "/opt/releases/6.0.0/tasks_finish.py", line 9, in refresh_visibility',
            f'RuntimeError: 用户 {person} 原话 {original} token sk-live-secret-123456 at /home/someone/private/x',
        ])
        detail = e.t.diag_text('--errors --detail 1')
        self.assertNotIn(person, detail, '--detail 不能原样露出人名')
        self.assertNotIn(original, detail, '--detail 不能原样露出消息原文')
        self.assertNotIn('sk-live-secret-123456', detail)
        self.assertNotIn('/home/someone', detail)

    def test_gz_rotated_log_is_read_without_materializing_whole_file(self):
        """gz 轮转文件也要按流读：60MB 解压文本不能让诊断进程涨到近百 MB。"""
        e = A.Inst(self)
        logdir = e.inst / 'logs'
        logdir.mkdir(exist_ok=True)
        for name in os.listdir(logdir):
            if name.startswith('bridge.log'):
                os.unlink(logdir / name)
        now = self.ts()
        line = now + ' INFO ' + 'x' * 150 + '\n'
        target = 60 * 1024 * 1024
        gz = logdir / 'bridge.log.1.gz'
        with gzip.open(gz, 'wt', encoding='utf-8') as f:
            written = 0
            while written < target:
                f.write(line)
                written += len(line)
            f.write(now + ' ERROR gz memory sentinel 1\n')
        out_file = str(e.work / 'diag-gz.out')
        child = (
            'import os,sys;'
            'fd=os.open(' + repr(out_file) + ',os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600);'
            'os.dup2(fd,1);os.dup2(fd,2);'
            'sys.path.insert(0,' + repr(str(e.inst)) + ');'
            'import tasks;print(tasks.diag_text("--errors"))'
        )
        pid = os.fork()
        if pid == 0:
            os.execv(sys.executable, [sys.executable, '-c', child])
        _, status, usage = os.wait4(pid, 0)
        self.assertEqual(status, 0)
        with open(out_file, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('gz memory sentinel', text)
        self.assertLess(usage.ru_maxrss / 1024, 64, '60MB gz 解压文本的诊断峰值内存应保持在几十 MB 内，当前实现把整份读进内存')


if __name__ == '__main__':
    unittest.main()
