"""scrubcjk61 验收回放：10 万字单行的正则最坏形状不能在脱敏入口卡住。

Input:  一条 shape 字符串为 100000 个点的渠道事件形状；同长度点串直接进云端 stderr 脱敏
Output: unittest 结果
Pos:    验收人补的红测试；只看约定（每个入口 2 秒内），不看实现
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from bases import repo_files  # noqa: E402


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

    def test_all_four_redactors_are_linear_on_repeated_shapes(self):
        """四个入口各喂一批 10 万字的重复串：每个入口整批 20 秒内（修好以后约 1 秒，没修的一条就要几分钟）。群聊消息会进 decide.clean，别人发一条就能卡住服务。"""
        shapes = ['.', '-', '+', 'a.', 'a-', 'a+', '1-', '+1', 'a=', 'key', '-----BEGIN ', 'sk-', 'a@', ' ', ':', '/a', 'x://']
        heads = ['', '/home', 'a@', 'key', 'x://a:b', 'eyJ']
        for name, call in (('replay', 'import replay as m; f = lambda s: m.sensitive_hits({"a": s})'), ('agents', 'import agents as m; f = lambda s: m.cloud_redact(s, {"Alice"})'),
                           ('decide', 'import decide as m; f = m.clean'), ('scrub', 'import scrub as m; f = lambda s: m.scrub(s, "zh", "/srv/i", "/srv/s", "/home/x")')):
            with self.subTest(name):
                code = 'import sys; sys.path.insert(0, "app"); ' + call + f'\nfor h in {heads!r}:\n  for x in {shapes!r}: f(h + x * (100000 // len(x)))'
                try: r = subprocess.run([sys.executable, '-c', code], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
                except subprocess.TimeoutExpired: self.fail(name + ' 遇到重复长串卡住了')
                self.assertEqual(r.returncode, 0, r.stderr[-500:])

    def test_unclosed_key_block_is_masked_to_the_end(self):
        code = 'import sys; sys.path.insert(0, "app"); import decide; print(decide.clean("看 " + "-----BEGIN " + "RSA PRIVATE KEY-----\\nMIIabc\\nxyz"))'
        r = subprocess.run([sys.executable, '-c', code], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
        self.assertEqual(r.stdout.strip(), '看 [略]', r.stderr[-500:])


class CjkLocalPartAndMentionReplayTest(unittest.TestCase):
    """比 origin/main 少遮的三处（约定 2：主线遮掉的内容新版也得遮掉）。只看约定，不看实现。"""

    def run_(self, code, *argv):
        r = subprocess.run([sys.executable, '-c', code, *argv], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        return r.stdout.strip()

    def test_cloud_stderr_hides_an_email_whose_local_part_is_chinese(self):
        """云端执行的 stderr 和 _meta 要发去远端：中文邮箱账户名（张三@qq.com 这类）也是邮箱，不能因为 @ 前面是汉字就整条留着。"""
        code = "import sys; sys.path.insert(0, 'app'); import agents; print(agents.cloud_redact(sys.argv[1]))"
        for text in ('联系张三@qq.com', '发起人：王芳@example.com（已处理）'):
            with self.subTest(text=text):
                out = self.run_(code, text)
                self.assertNotIn('qq.com', out)
                self.assertNotIn('example.com', out)

    def test_shape_export_scan_flags_an_email_whose_local_part_is_chinese(self):
        """事件形状导出前的那遍扫描：主线把 张三@qq.com 当邮箱报出来；新版报都不报，带真邮箱的形状就能导出去。"""
        code = "import sys, json; sys.path.insert(0, 'app'); import replay; print(json.dumps([k for _, k in replay.sensitive_hits({'a': sys.argv[1]})]))"
        for text in ('联系张三@qq.com', '发起人：王芳@example.com'):
            with self.subTest(text=text):
                self.assertIn('email', json.loads(self.run_(code, text)))

    def test_scrub_hides_a_chinese_name_after_at(self):
        """群里 @ 一个中文名字的人（前面是空格或标点）：主线换成 <用户名>，人名不进日志和议题草稿。"""
        code = "import sys; sys.path.insert(0, 'app'); import scrub; print(scrub.scrub(sys.argv[1], 'zh', '/srv/i', '/srv/s', '/home/x'))"
        for text, name in (('群里的 @张三 说今天上线', '张三'), ('（@李四 已处理）', '李四')):
            with self.subTest(text=text):
                self.assertNotIn(name, self.run_(code, text))


    def test_chinese_host_password_and_auth_value_stay_hidden(self):
        """网址里主机名是中文、Bearer/Basic 后面先是汉字：照样遮，主线遮得住的不放出来。"""
        code = "import sys; sys.path.insert(0, 'app'); import decide, scrub; f = {'d': decide.clean, 's': lambda s: scrub.scrub(s, 'zh', '/srv/i', '/srv/s', '/home/x')}[sys.argv[1]]; print(f(sys.argv[2]))"
        for which, text, gone in (('d', 'https://u:pw1x@例子.com/a', 'pw1x'), ('d', 'Bearer 令牌abc', '令牌abc'), ('s', 'Basic 口令abc', '口令abc'), ('s', '@李Tom 说', 'Tom')):
            with self.subTest(text=text): self.assertNotIn(gone, self.run_(code, which, text))

    def test_diag_detail_scrubs_a_long_repeated_line_within_two_seconds(self):
        """tasks.py diag --errors --detail 的原文脱敏：5 万字的 a=a=a=…（长报错里倾倒的键值对）要在 2 秒内出来。origin/main 上也一样慢，不是这次改出来的；
        但这个入口这一轮改过，约定 5 写的是每个入口 2 秒内。"""
        d = tempfile.mkdtemp(prefix='acc-scrubcjk61-diag-')
        self.addCleanup(shutil.rmtree, d, True)
        for name in sorted({p.relative_to(ROOT / 'app').parts[0] for p in repo_files('app')}):
            os.symlink(ROOT / 'app' / name, os.path.join(d, name))
        with open(os.path.join(d, 'config.json'), 'w', encoding='utf-8') as f:
            f.write('{}')
        code = "import sys; sys.path.insert(0, '.'); import tasks; tasks._part('tasks_diag')._scrubbed_detail(['a=' * 25000])"
        try:
            r = subprocess.run([sys.executable, '-c', code], cwd=d, capture_output=True, text=True, timeout=2)
        except subprocess.TimeoutExpired:
            self.fail('diag --errors --detail 的原文脱敏遇到 5 万字的 a=a=a= 2 秒内没跑完')
        self.assertEqual(r.returncode, 0, r.stderr[-500:])


if __name__ == '__main__':
    unittest.main()
