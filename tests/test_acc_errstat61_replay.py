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

    def test_detail_hides_tokens_and_home_paths(self):
        """--detail 会露异常原文：令牌和家目录里的用户名要遮掉。人名和消息文字不遮——这条命令只有主人在私聊里、或服务所在机器上能用，
        看的是自己实例的日志，遮了反而查不了问题（主幕僚 2026-12-16 定）。"""
        e = A.Inst(self)
        self.write_log(e, [self.ts() + ' ERROR worker failed 7', 'Traceback (most recent call last):',
                           '  File "/opt/releases/6.0.0/tasks_finish.py", line 9, in refresh_visibility',
                           'RuntimeError: token sk-live-secret-123456 at /home' + '/someone/private/x'])
        detail = e.t.diag_text('--errors --detail 1')
        self.assertIn('RuntimeError', detail)
        self.assertNotIn('sk-live-secret-123456', detail)
        self.assertNotIn('/home' + '/someone', detail)

    def test_gz_rotated_log_is_read_without_materializing_whole_file(self):
        """gz 轮转文件也要按流读：60MB 解压文本不能让诊断进程涨到近百 MB。"""
        e = A.Inst(self)
        logdir = e.inst / 'logs'
        logdir.mkdir(exist_ok=True)
        for name in os.listdir(logdir):
            if name.startswith('bridge.log'):
                os.unlink(logdir / name)
        out_file = str(e.work / 'diag-gz.out')
        child = (
            'import os,sys;'
            'fd=os.open(' + repr(out_file) + ',os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600);'
            'os.dup2(fd,1);os.dup2(fd,2);'
            'sys.path.insert(0,' + repr(str(e.inst)) + ');'
            'import tasks;print(tasks.diag_text("--errors"))'
        )

        def peak_mb():
            pid = os.fork()
            if pid == 0:
                os.execv(sys.executable, [sys.executable, '-c', child])
            _, status, usage = os.wait4(pid, 0)
            self.assertEqual(status, 0)
            with open(out_file, encoding='utf-8') as f:
                return usage.ru_maxrss / 1024, f.read()

        now = self.ts()
        (logdir / 'bridge.log').write_text(now + ' INFO small\n', encoding='utf-8')
        base, _text = peak_mb()   # 光加载程序就要几十 MB，各台机器不一样：比的是多用了多少
        line = now + ' INFO ' + 'x' * 150 + '\n'
        target = 60 * 1024 * 1024
        gz = logdir / 'bridge.log.1.gz'
        with gzip.open(gz, 'wt', encoding='utf-8') as f:
            written = 0
            while written < target:
                f.write(line)
                written += len(line)
            f.write(now + ' ERROR gz memory sentinel 1\n')
        peak, text = peak_mb()
        self.assertIn('gz memory sentinel', text)
        self.assertLess(peak - base, 16, '60MB gz 解压文本让诊断多用了 %.1f MB（日志几乎为空时 %.1f MB）：把整份读进内存了' % (peak - base, base))


if __name__ == '__main__':
    unittest.main()
