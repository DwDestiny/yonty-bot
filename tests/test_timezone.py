"""实例时区：唯一入口、系统探测顺序、scaffold 写入，以及写死时区的棘轮。

Input:  app/tz.py、scripts/scaffold.py、app/ 下代码和配置源码
Output: unittest 结果
Pos:    tests/ 下按功能放的测试。假 /etc/localtime 用指向 zoneinfo 路径的软链接模拟；scaffold 的系统时区用 TZ 环境变量模拟
"""
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402

APP = ROOT / 'app'
OWNER = 'ou_' + '0' * 32
BOT = 'ou_' + '1' * 32
ENTRY = 'app/tz.py'
ENTRY_HINT = '实例时区统一走 app/tz.py（name/zone/strftime/parse_naive/label）；不要在别处写死'


def load_tz():
    spec = importlib.util.spec_from_file_location('test_tz_entry', APP / 'tz.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def configured(inst, **kw):
    cfg = json.loads((APP / 'config.example.json').read_text(encoding='utf-8'))
    cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT, workdir=str(inst.parent / 'work'), **kw)
    (inst.parent / 'work').mkdir(parents=True, exist_ok=True)
    inst.mkdir(parents=True, exist_ok=True)
    (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
    return cfg


class EntryTest(unittest.TestCase):
    def setUp(self):
        self.tz = load_tz()
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        z = d / 'zoneinfo' / 'Europe'; z.mkdir(parents=True)
        real = Path('/usr/share/zoneinfo/Europe/Berlin')
        (z / 'Berlin').write_bytes(real.read_bytes() if real.exists() else b'fake-zone')
        self.localtime = d / 'localtime'
        self.localtime.symlink_to(z / 'Berlin')

    def test_config_wins_over_tz_env_and_localtime(self):
        """配置是最高优先级：入口忽略配置时这里先红。"""
        cfg = {'timezone': 'Asia/Shanghai'}
        env = {'TZ': 'America/New_York'}
        self.assertEqual(self.tz.name(cfg, env=env, localtime_path=str(self.localtime)), 'Asia/Shanghai')
        self.assertEqual(self.tz.zone(cfg).key, 'Asia/Shanghai')
        self.assertEqual(self.tz.label(cfg, 'zh'), '北京时间')
        self.assertEqual(self.tz.label(cfg, 'en'), 'Beijing time')

    def test_system_fallback_chain(self):
        """没写配置：TZ 环境变量优先；它取不到看 /etc/localtime；都取不到用 UTC。"""
        self.assertEqual(self.tz.name({}, env={'TZ': 'Asia/Shanghai'}, localtime_path=str(self.localtime)), 'Asia/Shanghai')
        self.assertEqual(self.tz.name({'timezone': '  '}, env={'TZ': 'Asia/Shanghai'}, localtime_path=str(self.localtime)), 'Asia/Shanghai')
        self.assertEqual(self.tz.name({}, env={'TZ': 'Not/AZone'}, localtime_path=str(self.localtime)), 'Europe/Berlin')
        self.assertEqual(self.tz.name({}, env={}, localtime_path=str(self.localtime)), 'Europe/Berlin')
        copied = Path(self.tmp.name) / 'localtime-copy'
        copied.write_bytes((Path('/usr/share/zoneinfo/Europe/Berlin').read_bytes() if Path('/usr/share/zoneinfo/Europe/Berlin').exists() else b''))
        if copied.stat().st_size: self.assertEqual(self.tz.name({}, env={}, localtime_path=str(copied)), 'Europe/Berlin')
        self.assertEqual(self.tz.name({}, env={}, localtime_path=str(Path(self.tmp.name) / 'missing')), 'UTC')

    def test_conversion_and_parse_use_configured_zone(self):
        cfg = {'timezone': 'Asia/Shanghai'}
        self.assertEqual(self.tz.strftime('%Y-%m-%d %H:%M', cfg, 0), '1970-01-01 08:00')
        self.assertEqual(self.tz.parse_naive('1970-01-01 08:00', '%Y-%m-%d %H:%M', cfg), 0)
        self.assertEqual(self.tz.strftime('%Y-%m-%d %H:%M', {'timezone': 'Europe/Berlin'}, 0), '1970-01-01 01:00')
        self.assertEqual(self.tz.label({'timezone': 'Europe/Berlin'}, 'zh'), 'Europe/Berlin')
        self.assertEqual(self.tz.label({'timezone': 'Europe/Berlin'}, 'en'), 'Europe/Berlin')


class ScaffoldTimezoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / 'home'; self.home.mkdir()
        self.inst = self.home / 'bots' / 'tzcase'

    def run_scaffold(self, tz=None, inst=None, script=None):
        env = dict(os.environ, HOME=str(self.home))
        if tz is None: env.pop('TZ', None)
        else: env['TZ'] = tz
        return subprocess.run([sys.executable, str(script or ROOT / 'scripts' / 'scaffold.py'), str(inst or self.inst), '--no-npm'],
                              capture_output=True, text=True, env=env, timeout=90)

    def extract_tree(self, commit, dest):
        """把某个提交里的 app、scripts、VERSION 取到临时目录，用来跑上一版的 scaffold。"""
        r = subprocess.run(['git', '-C', str(ROOT), 'archive', commit, 'app', 'scripts', 'VERSION'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 0, r.stderr.decode('utf-8', 'replace'))
        with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tf: tf.extractall(dest)

    def next_run(self, inst, cfg, after=1798765200):
        """实例目录里的 scheduler 算出的 cron 0 9 * * * 下次运行；after 定在 2027-01-01 08:40 UTC。"""
        spec = importlib.util.spec_from_file_location('test_tz_scheduler', inst / 'scheduler.py')
        sch = importlib.util.module_from_spec(spec); spec.loader.exec_module(sch)
        parsed = sch.parse_when('cron 0 9 * * *', cfg)
        self.assertTrue(parsed)
        return sch.next_time(parsed, after, cfg)

    def read_cfg(self):
        return json.loads((self.inst / 'config.json').read_text(encoding='utf-8'))

    def test_scaffold_writes_detected_timezone_and_tells_user(self):
        """新实例没写 timezone：生成时把 TZ 探测到的系统时区写进配置，并告诉用户怎么改。"""
        configured(self.inst)
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 'Europe/Berlin')
        self.assertIn('时区：Europe/Berlin', r.stdout)
        self.assertIn('config.json 的 timezone', r.stdout)
        self.assertIn('重启服务', r.stdout)

    def test_scaffold_keeps_explicit_timezone(self):
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 'Asia/Shanghai')
        self.assertNotIn('时区：Europe/Berlin（按这台机器的系统时区写入）', r.stdout)

    def test_existing_instance_upgrade_fills_beijing_timezone(self):
        """已有实例升级时没写 timezone：补 Asia/Shanghai，留住升级前按北京时间跑的钟点。"""
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = self.read_cfg(); del cfg['timezone']
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 'Asia/Shanghai')
        self.assertIn('补了 Asia/Shanghai', r.stdout)
        self.assertIn('定时任务钟点不变', r.stdout)
        self.assertIn('Europe/Berlin', r.stdout)

    def test_previous_version_upgrade_keeps_schedule_clock(self):
        """上一版实例升级到本版：同一个每天 09:00，升级前后算出的下次运行时刻一致。"""
        oldroot = self.base / 'old-tree'; oldroot.mkdir()
        self.extract_tree('3d7d100', oldroot)   # 时区改动进 main 前的上一版
        inst = self.home / 'bots' / 'oldcase'
        cfg = json.loads((oldroot / 'app' / 'config.example.json').read_text(encoding='utf-8'))
        cfg.update(name='测试助理', owner_name='小王', owner_open_id=OWNER, bot_open_id=BOT, workdir=str(self.base / 'old-work'))
        cfg.pop('timezone', None)
        (self.base / 'old-work').mkdir()
        inst.mkdir(parents=True)
        (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = self.run_scaffold(None, inst=inst, script=oldroot / 'scripts' / 'scaffold.py')
        self.assertEqual(r.returncode, 0, r.stderr)
        before_cfg = json.loads((inst / 'config.json').read_text(encoding='utf-8'))
        self.assertNotIn('timezone', before_cfg)
        before = self.next_run(inst, before_cfg)
        r = self.run_scaffold('Europe/Berlin', inst=inst)
        self.assertEqual(r.returncode, 0, r.stderr)
        after_cfg = json.loads((inst / 'config.json').read_text(encoding='utf-8'))
        after = self.next_run(inst, after_cfg)
        self.assertEqual(after_cfg.get('timezone'), 'Asia/Shanghai')
        self.assertEqual(after, before)
        self.assertEqual(datetime.fromtimestamp(before, timezone.utc).strftime('%Y-%m-%d %H:%M'), '2027-01-02 01:00')
        self.assertIn('定时任务钟点不变', r.stdout)

    def test_invalid_configured_timezone_is_rejected_before_install(self):
        configured(self.inst, timezone='Mars/Olympus')
        r = self.run_scaffold('Europe/Berlin')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('timezone', r.stderr)
        self.assertFalse((self.inst / 'yonty-bot.json').exists())

    def test_non_string_timezone_is_rejected_not_overwritten(self):
        """写错了类型也是“写了”：不能当成没写而静默替换成系统时区。"""
        configured(self.inst, timezone=8)
        r = self.run_scaffold('Europe/Berlin')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('timezone', r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 8)
        self.assertFalse((self.inst / 'yonty-bot.json').exists())


class InstanceTimezoneTest(unittest.TestCase):
    def test_non_beijing_instance_uses_one_timezone_everywhere(self):
        """实例级主链路：显示、定时计算和给智能体的 TZ 都吃同一个非北京配置。"""
        e = Inst(self, cfg_patch=lambda cfg: cfg.update(timezone='Europe/Berlin'))
        self.assertEqual(e.t.hook_env(True, True, 'c')['TZ'], 'Europe/Berlin')
        self.assertEqual(e.t.tzfmt('%Y-%m-%d %H', 0), '1970-01-01 01')
        spec = e.b.sch.parse_when('cron 0 9 * * *', e.t.CFG)
        after = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc).timestamp()
        nxt = e.b.sch.next_time(spec, after, e.t.CFG)
        self.assertEqual(datetime.fromtimestamp(nxt, timezone.utc).strftime('%H:%M'), '08:00')   # 冬天 Berlin 9:00 = UTC 8:00
        text = e.b.sch.when_text(e.t._me(), 'cron 0 9 * * *', spec)
        self.assertIn('Europe/Berlin', text)
        self.assertNotIn('北京时间', text)



class TimezoneRatchetTest(unittest.TestCase):
    def test_hardcoded_timezones_only_in_entry(self):
        """棘轮：ZoneInfo(、timezone(timedelta(、写死的 Asia/Shanghai 只许出现在 app/tz.py。"""
        pats = [(re.compile(r'\bZoneInfo\s*\('), 'ZoneInfo('),
                (re.compile(r'\btimezone\s*\(\s*timedelta\s*\('), 'timezone(timedelta('),
                (re.compile(r'["\']Asia/Shanghai["\']'), '"Asia/Shanghai"')]
        bad = []
        for f in sorted((ROOT / 'app').rglob('*')):
            rel = f.relative_to(ROOT).as_posix()
            if rel == ENTRY or not f.is_file(): continue
            try: lines = f.read_text(encoding='utf-8').splitlines()
            except UnicodeDecodeError: continue
            for n, line in enumerate(lines, 1):
                for pat, needle in pats:
                    if pat.search(line): bad.append(f'{rel}:{n}: {needle}；{ENTRY_HINT}')
        self.assertEqual([], bad)


if __name__ == '__main__':
    unittest.main()
