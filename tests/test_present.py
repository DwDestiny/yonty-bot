"""回执展示地基：状态词、实例时区时间、时长、路径短写、折叠，以及内部状态值外露棘轮。

Input:  app/present.py、app/i18n.py、app/**/*.py
Output: unittest 结果
Pos:    tests/ 下按功能放的测试。present 的函数是给人看的回执用；内部状态值本身不变
"""
import importlib.util
import os
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402
spec = importlib.util.spec_from_file_location('present_test', ROOT / 'app' / 'present.py')
present = importlib.util.module_from_spec(spec); spec.loader.exec_module(present)
Z = ZoneInfo('Asia/Shanghai')


def ts(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=Z).timestamp()


class PresentTest(unittest.TestCase):
    def test_status_word_table(self):
        rows = [
            ('task', 'pending', '等批准', 'waiting for approval'), ('task', 'done', '完成', 'completed'),
            ('schedule', 'active', '已启用', 'enabled'), ('schedule', 'proposed', '等批准', 'waiting for approval'),
            ('schedule', 'stopped', '已停用', 'disabled'),
            ('trigger', 'paused', '已暂停', 'paused'), ('member', 'retired', '已退场', 'retired'),
            ('perm', 'expired', '已超时', 'expired'), ('source', 'active', '在收', 'listening'),
            ('agent', 'no_model', '未定模型', 'no model selected'), ('upgrade', 'queued', '排队准备', 'queued'),
        ]
        for kind, status, zh, en in rows:
            with self.subTest(kind=kind, status=status):
                self.assertEqual(present.status_word(kind, status, 'zh'), zh)
                self.assertEqual(present.status_word(kind, status, 'en'), en)
        self.assertEqual(present.status_word('task', 'future-state', 'zh'), '状态未知')

    def test_fmt_time_table(self):
        orig_cfg = present._cfg
        self.addCleanup(setattr, present, '_cfg', orig_cfg)
        present._cfg = lambda: {'timezone': 'Asia/Shanghai', 'language': 'zh'}   # 用例显式固定实例时区，不随运行机器变
        now = ts(2026, 12, 7, 14, 0)
        rows = [
            (now - 20, '刚刚'), (now - 180, '3 分钟前'),
            (ts(2026, 12, 7, 9, 5), '今天 09:05'), (ts(2026, 12, 7, 15, 5), '今天 15:05'),
            (ts(2026, 12, 8, 9, 0), '明天 09:00'), (ts(2026, 12, 6, 9, 0), '昨天 09:00'),
            (ts(2026, 12, 9, 9, 0), '12-09 09:00'), (ts(2027, 1, 2, 9, 0), '2027-01-02 09:00'),
        ]
        for value, want in rows:
            with self.subTest(value=value): self.assertEqual(present.fmt_time(value, 'zh', now=now), want)
        self.assertEqual(present.fmt_time(None, 'zh', now=now), '无')
        self.assertEqual(present.fmt_time(ts(2026, 12, 8, 9, 0), 'en', now=now), 'tomorrow at 09:00')
        edge = ts(2026, 12, 8, 0, 30)   # 北京时间已跨天，UTC 还是当天 16:30
        utc_now = datetime(2026, 12, 7, 15, 0, tzinfo=ZoneInfo('UTC')).timestamp()
        present._cfg = lambda: {'timezone': 'UTC', 'language': 'zh'}
        self.assertEqual(present.fmt_time(edge, 'zh', now=utc_now), '今天 16:30')

    def test_fmt_duration_table(self):
        rows = [
            (30, '不到 1 分钟'), (12 * 60, '12 分钟'), (3600, '1 小时'), (90 * 60, '1 小时 30 分钟'),
            (6480, '1 小时 48 分钟'), (1439 * 60, '约 24 小时'), (180000, '2 天 2 小时'),
        ]
        for sec, want in rows:
            with self.subTest(sec=sec): self.assertEqual(present.fmt_duration(sec, 'zh'), want)
        self.assertEqual(present.fmt_duration(90 * 60, 'en'), '1 hour 30 minutes')

    def test_short_path_table(self):
        home = os.path.realpath(os.path.expanduser('~'))
        app = os.path.realpath(ROOT / 'app')
        old_cfg = present._cfg
        present._cfg = lambda: {'workdir': '~/work', 'tasks': {'root': '~/work/.bot-tasks'}, 'service_name': 'fcb-app', 'language': 'zh'}
        self.addCleanup(setattr, present, '_cfg', old_cfg)
        other_user = 'someone-else' if os.path.basename(home) != 'someone-else' else 'other-user'
        rows = [
            (os.path.join(app, 'state', 'x.json'), '<实例>/state/x.json'),
            (os.path.join(home, 'work', '.bot-tasks', 'fcb-app', '2'), '<任务工作树>/2'),
            (os.path.join(home, 'work', 'proj'), '<工作目录>/proj'),
            (os.path.join(home, 'other', 'x'), '~/other/x'),
            (os.path.join('/home', other_user, 'Documents', 'clients'), '<其他用户目录>/Documents/clients'),
            (os.path.join('/home', other_user), '<其他用户目录>'),
            ('relative/path/x', 'relative/path/x'), ('/etc/passwd', '/etc/passwd'),
        ]
        for path, want in rows:
            with self.subTest(path=path): self.assertEqual(present.short_path(path), want)

    def test_fold_table(self):
        rows = [
            ((['a', 'b'], 2, ''), ['a', 'b']),
            ((['a', 'b', 'c'], 2, ''), ['a', 'b', '…还有 1 行']),
            ((['a', 'b', 'c'], 2, '/task info proj#1'), ['a', 'b', '…还有 1 行，/task info proj#1 看全部']),
            (('a\nb\nc', 1, ''), ['a', '…还有 2 行']),
        ]
        for args, want in rows:
            with self.subTest(args=args): self.assertEqual(present.fold(*args), want)
        old_cfg = present._cfg
        present._cfg = lambda: {'language': 'en'}
        self.addCleanup(setattr, present, '_cfg', old_cfg)
        self.assertEqual(present.fold(['a', 'b', 'c'], 2), ['a', 'b', '… 1 more line'])


class RawStatusRatchet(unittest.TestCase):
    """给主人看的中文回执里，内部 status 值不能原样拼进去；现在这个数是 0，只许保持或继续减。"""

    BASELINE = 0
    CJK = re.compile(r'[\u3400-\u9fff]')
    RAW = re.compile(r"\{\s*\w+\[['\"]status['\"]\]\s*\}")
    FALLBACK = re.compile(r"\{[^{}]*\.get\([^)]+\)\s+or\s+\w+\[['\"]status['\"]\][^{}]*\}")

    def hits(self):
        out = []
        for p in (x for x in repo_files('app') if x.parent == ROOT / 'app' and x.suffix == '.py'):
            for n, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
                if self.CJK.search(line) and (self.RAW.search(line) or self.FALLBACK.search(line)):
                    out.append(f'{p.relative_to(ROOT)}:{n}: {line.strip()}')
        return out

    def test_no_raw_internal_status_in_chinese_receipts(self):
        hits = self.hits()
        self.assertLessEqual(len(hits), self.BASELINE, '\n'.join(hits))


if __name__ == '__main__':
    unittest.main()
