"""acc-errstat61 第五轮回放（r8-8b77c312）：服务异常归类里「最后一行日志距今超过一天」在夏令时回拨日的第二遍是否误报断档/静默。

Input: test_accept_flow.Inst 临时实例；只写日志行、走 diag_text('--errors') 真实入口
Output: unittest 结果；只写这轮在真实入口看到的问题，不改产品代码
Pos: 验收人补写的回放样本。前几轮（归类、谁能用、隐私、webhook 正文、超时补批、脱敏异常名、当时版本、英文单复数、普通日/拨快日断档、性能平常日与回拨日）
     在 _tmp/evidence/ 的探针里都核过对得上（见 verdict）；本文件只留这一条红出来的用户可见场景。
"""
import os
import sys
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402


class SilentFallBackReplayTest(unittest.TestCase):
    """最后一行日志在回拨日第二遍（01:59 EST），离现在真实只隔 23 小时 1 分（墙钟次日 01:00），不该说“之后一直没有新的”。"""

    def test_second_pass_last_line_23h_ago_is_not_silent(self):
        if not os.path.exists('/usr/share/zoneinfo/America/New_York'):
            self.skipTest('机器上没有纽约时区数据')
        e = A.Inst(self)
        old = os.environ.get('TZ')
        self.addCleanup(lambda: (os.environ.pop('TZ', None) if old is None else os.environ.__setitem__('TZ', old), time.tzset()))
        os.environ['TZ'] = 'America/New_York'
        time.tzset()
        d = e.inst / 'logs'
        d.mkdir(exist_ok=True)
        # 2026-11-01 回拨：01:00–01:59 出现两次。日志依次走到第一遍 01:59 末尾，翻回第二遍 01:30 写 ERROR；
        # 最后一行是第一遍的 01:59 吗？不是——文件顺序里最后一行（带时间戳的最大钟面）取服务“最后一行”：
        # 这里把最后一行取成第二遍：先写第一遍两行，再写第二遍 01:30、01:59，最后一行 01:59 是第二遍（EST）。
        lines = [
            '2026-11-01 00:30:00,000 INFO a',
            '2026-11-01 01:00:00,000 INFO firstpass',
            '2026-11-01 01:59:00,000 INFO firstlate',
            '2026-11-01 01:30:00,000 ERROR secondpass',
            '2026-11-01 01:59:00,000 INFO tidied',
        ]
        (d / 'bridge.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        now = time.mktime(time.strptime('2026-11-02 01:00:00', '%Y-%m-%d %H:%M:%S'))
        with unittest.mock.patch('time.time', return_value=now):
            out = e.t.diag_text('--errors --days 7')
        # 逐行时间戳连续（回拨双解释）不该报断档，探针里这一条是对的；红的是静默那句。
        self.assertNotIn('时间戳不连续', out, out)
        # 最后一行 01:59 第二遍（EST）到 11-02 01:00 真实 23 小时 1 分，未满一天，不该报“之后一直没有新的”。
        self.assertNotIn('之后一直没有新的', out,
                         '回拨日第二遍最后一行真实只隔 23 小时 1 分，却报了静默：\n%s' % out)


if __name__ == '__main__':
    unittest.main()
