"""updates.ver、newer、patch：决定自动装还是先问主人的三个纯函数（#48）；updates.put 写出的 state/updates.json 是什么样。

Input:  app/ 下被测模块（按文件路径加载）；全是假数据，不连任何服务
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的
"""
import importlib.util, os, sys, tempfile, unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


U = load('updates')
U.inst_cfg = lambda: {}   # 纯函数测试没有实例 config.json；语言按默认中文


class VerTest(unittest.TestCase):
    def test_claude_banner(self): self.assertEqual(U.ver('claude 2.1.332 (Claude Code)'), '2.1.332')
    def test_prefix_and_suffix(self): self.assertEqual(U.ver('v1.2.3-beta'), '1.2.3')
    def test_empty_and_none(self):
        self.assertEqual(U.ver(''), '')
        self.assertEqual(U.ver(None), '')
    def test_no_version(self):
        self.assertEqual(U.ver('command not found'), '')
        self.assertEqual(U.ver('1.2'), '')
    def test_first_of_many(self): self.assertEqual(U.ver('1.0.0 -> 2.0.0'), '1.0.0')


class NewerTest(unittest.TestCase):
    def test_numeric_not_string_compare(self):
        self.assertTrue(U.newer('1.10.0', '1.9.0'))
        self.assertFalse(U.newer('1.9.0', '1.10.0'))
    def test_patch_major(self):
        self.assertTrue(U.newer('1.0.1', '1.0.0'))
        self.assertTrue(U.newer('2.0.0', '1.99.99'))
    def test_equal_is_not_newer(self): self.assertFalse(U.newer('1.0.0', '1.0.0'))
    def test_empty_side_is_false(self):
        self.assertFalse(U.newer('', '1.0.0'))
        self.assertFalse(U.newer('1.0.0', ''))
        self.assertFalse(U.newer('', ''))


class PatchTest(unittest.TestCase):
    def test_same_minor(self): self.assertTrue(U.patch('3.17.0', '3.17.4'))
    def test_other_minor(self): self.assertFalse(U.patch('3.17.0', '3.18.0'))
    def test_other_major(self): self.assertFalse(U.patch('3.17.0', '4.17.0'))
    def test_empty_is_false(self):
        self.assertFalse(U.patch('', '3.17.0'))
        self.assertFalse(U.patch('3.17.0', ''))


class PutFormatTest(unittest.TestCase):
    """put 写出的 state/updates.json：缩进 1、中文原样不转义。这个文件是排更新问题时要打开看的，缩进丢了别的测试照样全绿。"""

    def test_put_writes_indented_json_and_keeps_chinese(self):
        with tempfile.TemporaryDirectory() as d:
            old, U.F = U.F, os.path.join(d, 'updates.json')
            try: U.put(info={'工具': {'说明': '没查到'}})
            finally: U.F = old
            text = Path(d, 'updates.json').read_text(encoding='utf-8')
        self.assertEqual(text, '{\n "info": {\n  "工具": {\n   "说明": "没查到"\n  }\n }\n}')
        self.assertNotIn('\\u', text)


class RunTest(unittest.TestCase):
    def test_exception_class_name_goes_to_log_not_output(self):
        """子进程起不来、超时：输出只带人看得懂的原因不带 Python 异常类名，类名进日志。"""
        import subprocess
        real = subprocess.run
        for exc in (subprocess.TimeoutExpired(cmd=['x-tool'], timeout=600), OSError('No space left on device')):
            def boom(*a, **k): raise exc
            subprocess.run = boom
            try:
                with self.assertLogs('bridge', level='WARNING') as logs:
                    rc, out = U.run(['x-tool', '--version'])
            finally: subprocess.run = real
            self.assertEqual(rc, 1)
            self.assertNotIn(type(exc).__name__, out, f'输出不该带异常类名：{out}')
            self.assertNotRegex(out, r"\b[A-Z][A-Za-z0-9]*(?:Error|Exception|Warning)\b(?![a-z])")
            self.assertTrue(any(type(exc).__name__ in x for x in logs.output), '异常类名要进日志')

    def test_timeout_output_is_minutes_not_command_or_raw_error(self):
        """安装命令超时：回执只写带分钟数的人话；命令原文和英文原始报错只进日志。"""
        import subprocess
        cmd = ['npm', 'install', '-g', 'pkg@9.9.9']
        real = subprocess.run
        def boom(*a, **k): raise subprocess.TimeoutExpired(cmd=cmd, timeout=600)
        subprocess.run = boom
        try:
            with self.assertLogs('bridge', level='WARNING') as logs:
                rc, out = U.run(cmd, timeout=600)
        finally: subprocess.run = real
        self.assertEqual(rc, 1)
        self.assertIn('超过 10 分钟没完成', out)
        self.assertNotIn('npm', out)
        self.assertNotIn('install', out)
        self.assertNotIn('timed out', out.lower())
        joined = '\n'.join(logs.output)
        self.assertIn('npm', joined)
        self.assertIn('timed out after 600 seconds', joined)


if __name__ == '__main__': unittest.main()
