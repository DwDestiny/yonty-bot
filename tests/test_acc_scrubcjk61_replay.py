"""scrubcjk61 验收回放：10 万字单行的正则最坏形状不能在脱敏入口卡住。

Input:  一条 shape 字符串为 100000 个点的渠道事件形状；同长度点串直接进云端 stderr 脱敏
Output: unittest 结果
Pos:    验收人补的红测试；只看约定（每个入口 2 秒内），不看实现
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WorstShapePerformanceTest(unittest.TestCase):
    def run_two_seconds(self, cmd, what):
        try:
            return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=2)
        except subprocess.TimeoutExpired:
            self.fail(what + ' 10 万字单行 2 秒内没跑完')

    def test_event_shape_export_handles_a_line_of_dots_within_two_seconds(self):
        """导出前敏感扫描是用户真实入口：全点串没有邮箱也要线性扫过，不能逐字符从头匹配本地段。"""
        with tempfile.TemporaryDirectory(prefix='acc-scrubcjk61-') as d:
            src = os.path.join(d, 'shapes.jsonl')
            dst = os.path.join(d, 'out.jsonl')
            row = {'schema': 1, 'source': 'acc-perf', 'shape': {'message_type': 'text', 'x': '.' * 100000}}
            with open(src, 'w', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
            r = self.run_two_seconds([sys.executable, str(ROOT / 'scripts' / 'export_event_shapes.py'), src, '--output', dst], '事件形状导出')
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            self.assertTrue(os.path.exists(dst), '导出成功后目标文件要在')

    def test_cloud_stderr_redact_handles_a_line_of_dots_within_two_seconds(self):
        """云端 stderr 的邮箱脱敏也是同一类边界正则：全点串不能二次方卡住。"""
        code = "import sys; sys.path.insert(0, 'app'); import agents; agents.cloud_redact('.' * 100000, {'Alice'})"
        r = self.run_two_seconds([sys.executable, '-c', code], '云端 stderr 脱敏')
        self.assertEqual(r.returncode, 0, r.stderr[-500:])


if __name__ == '__main__':
    unittest.main()
