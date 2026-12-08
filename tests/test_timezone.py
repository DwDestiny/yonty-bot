"""实例时区：唯一入口、系统探测顺序、scaffold 写入，以及写死时区的棘轮。

Input:  app/tz.py、scripts/scaffold.py、app/ 下代码和配置源码
Output: unittest 结果
Pos:    tests/ 下按功能放的测试。假 /etc/localtime 用指向 zoneinfo 路径的软链接模拟；scaffold 的系统时区用 TZ 环境变量模拟。
        棘轮看不见的写法（知道但不再追）：datetime.utcnow；from time import ... 后的裸 gmtime/strftime/mktime/asctime/ctime；fromtimestamp(ts, None)；
        dateutil/pytz/backports.zoneinfo 等第三方时区入口；time.altzone 手工换算；无时区时间减 epoch 得秒数；把 +08:00/+0800 拼进字符串再解析；
        条件分支或海象赋值里的别名；getattr(time/calendar, "...")；跨函数的别名；getattr 的对象或方法名不是字面量；运行时拼出来的方法名
"""
import importlib.util
import io
import json
import os
import re
import ast
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402
from bases import repo_files  # noqa: E402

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

    def test_parse_system_naive_rejects_bad_machine_input(self):
        """机器输入的时间串缺了或坏了就抛错：不能当成 epoch 0 混进消息排序。"""
        for bad in ('', 'not-a-time', '2026-02-30 10:00'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.tz.parse_system_naive(bad, '%Y-%m-%d %H:%M')


class ScaffoldTimezoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / 'home'; self.home.mkdir()
        self.inst = self.home / 'bots' / 'tzcase'

    def run_scaffold(self, tz=None, inst=None, script=None, env_extra=None):
        env = dict(os.environ, HOME=str(self.home))
        if tz is None: env.pop('TZ', None)
        else: env['TZ'] = tz
        env.update(env_extra or {})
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
        meta = json.loads((self.inst / 'yonty-bot.json').read_text(encoding='utf-8'))
        self.assertIs(meta.get('timezone_follows_system'), True)
        self.assertIn('时区：Europe/Berlin', r.stdout)
        self.assertIn('config.json 的 timezone', r.stdout)
        self.assertIn('重启服务', r.stdout)

    def test_scaffold_keeps_explicit_timezone(self):
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 'Asia/Shanghai')
        self.assertNotIn('时区：Europe/Berlin（按这台机器的系统时区写入）', r.stdout)

    def remove_timezone_marker(self):
        """把生成记录里的“跟系统时区”标记拿掉：标记落地前生成的实例的样子。"""
        meta_p = self.inst / 'yonty-bot.json'
        meta = json.loads(meta_p.read_text(encoding='utf-8'))
        meta.pop('timezone_follows_system', None)
        meta_p.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')

    def prepare_old_instance(self):
        """先装出一个实例，再拿掉生成记录里的时区标记、把 timezone 从配置里拿掉：升级前老实例的样子。"""
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.remove_timezone_marker()
        cfg = self.read_cfg(); del cfg['timezone']
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')

    def assert_upgrade_fills_beijing(self):
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 'Asia/Shanghai')
        self.assertIn('补了 Asia/Shanghai', r.stdout)
        self.assertIn('定时任务钟点不变', r.stdout)
        self.assertIn('Europe/Berlin', r.stdout)

    def test_existing_instance_upgrade_fills_beijing_timezone(self):
        """没有“跟系统时区”标记的实例升级时没写 timezone：补 Asia/Shanghai，留住升级前按北京时间跑的钟点。"""
        self.prepare_old_instance()
        self.assert_upgrade_fills_beijing()

    def test_meta_without_marker_is_an_old_instance_even_at_current_version(self):
        """生成记录的 version 仍是当前版本、但没有明确标记，也按老实例：同样补 Asia/Shanghai。"""
        self.prepare_old_instance()
        meta = json.loads((self.inst / 'yonty-bot.json').read_text(encoding='utf-8'))
        self.assertEqual(meta.get('version'), (ROOT / 'VERSION').read_text().strip())
        self.assert_upgrade_fills_beijing()

    def test_system_timezone_instance_owner_cleared_timezone_is_left_alone(self):
        """带标记的实例，主人把 timezone 清空跟系统：升级不再补回 Asia/Shanghai。"""
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = self.read_cfg(); cfg['timezone'] = ''
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        before = (self.inst / 'config.json').read_bytes()
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.inst / 'config.json').read_bytes(), before)
        self.assertNotIn('补了 Asia/Shanghai', r.stdout)

    def test_system_timezone_instance_owner_removed_timezone_is_left_alone(self):
        """带标记的实例，主人把 timezone 整项删掉跟系统：升级也不补回 Asia/Shanghai。"""
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = self.read_cfg(); del cfg['timezone']
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        before = (self.inst / 'config.json').read_bytes()
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.inst / 'config.json').read_bytes(), before)
        self.assertNotIn('补了 Asia/Shanghai', r.stdout)

    def test_unmarked_empty_timezone_is_filled_as_beijing(self):
        """没有标记的老实例 timezone 是空串：上一版空串就是北京时间，升级补 Asia/Shanghai，不改成跟系统。"""
        configured(self.inst, timezone='Asia/Shanghai')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.remove_timezone_marker()
        cfg = self.read_cfg(); cfg['timezone'] = ''
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        r = self.run_scaffold('Europe/Berlin')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_cfg().get('timezone'), 'Asia/Shanghai')
        self.assertIn('补了 Asia/Shanghai', r.stdout)
        self.assertIn('上一版没写或写空都按北京时间', r.stdout)
        self.assertIn('定时任务钟点不变', r.stdout)
        meta = json.loads((self.inst / 'yonty-bot.json').read_text(encoding='utf-8'))
        self.assertIs(meta.get('timezone_follows_system'), True)

    def test_timezone_write_failure_fails_before_current_switch(self):
        """升级要补 timezone 却写不进 config.json：scaffold 在切 current 前失败，版本、生成记录和钟点要用的配置都留在原样。"""
        self.prepare_old_instance()
        cfg_p = self.inst / 'config.json'
        cfg_p.chmod(0o444)
        self.addCleanup(lambda: cfg_p.exists() and cfg_p.chmod(0o644))
        current = os.readlink(self.inst / 'current')
        releases = sorted(os.listdir(self.inst / 'releases'))
        meta = (self.inst / 'yonty-bot.json').read_bytes()
        r = self.run_scaffold('Europe/Berlin')
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('没写成', r.stderr)
        self.assertIn('current 没换', r.stderr)
        self.assertEqual(os.readlink(self.inst / 'current'), current)
        self.assertEqual(sorted(os.listdir(self.inst / 'releases')), releases)
        self.assertEqual((self.inst / 'yonty-bot.json').read_bytes(), meta)
        self.assertNotIn('timezone', self.read_cfg())

    def run_scaffold_editing_at_git_gate(self, edit):
        """在 scaffold 开头读过 config.json、还没写 timezone 时卡住（第一次 git 调用前），先执行 edit，再放行。"""
        self.prepare_old_instance()
        git = shutil.which('git')
        if not git: self.skipTest('没有 git')
        bindir = self.base / 'git-gate'; bindir.mkdir()
        marker, go = self.base / 'git-called', self.base / 'git-go'
        script = bindir / 'git'
        script.write_text('#!/bin/sh\n'
                          f'printf x >> {shlex.quote(str(marker))}\n'
                          f'while [ ! -f {shlex.quote(str(go))} ]; do sleep 0.01; done\n'
                          f'exec {shlex.quote(git)} "$@"\n', encoding='utf-8')
        script.chmod(0o755)
        env = dict(os.environ, HOME=str(self.home), TZ='Europe/Berlin', PATH=str(bindir) + os.pathsep + os.environ.get('PATH', ''))
        proc = subprocess.Popen([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(self.inst), '--no-npm'],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            deadline = time.time() + 15
            while not marker.exists():
                if proc.poll() is not None: self.fail('scaffold 在第一次 git 调用前退出了')
                if time.time() > deadline: self.fail('scaffold 没有走到写 timezone 前的 git 调用')
                time.sleep(0.01)
            edit()
            go.touch()
            out, err = proc.communicate(timeout=60)
        finally:
            go.touch()
            if proc.poll() is None:
                proc.kill(); proc.wait()
        self.assertEqual(proc.returncode, 0, out + err)
        return out, err

    def write_cfg(self, cfg):
        (self.inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')

    def test_timezone_write_rereads_config_before_patching(self):
        """scaffold 开头读过 config.json 后，另一个写入方在写 timezone 前保存了别的改动：写前重读、只补 timezone，对方的改动和补写的时区都在。"""
        def edit():
            cfg = self.read_cfg()
            cfg['owner_note'] = '另一个进程保存的改动'
            self.write_cfg(cfg)
        self.run_scaffold_editing_at_git_gate(edit)
        cfg = self.read_cfg()
        self.assertEqual(cfg.get('timezone'), 'Asia/Shanghai')
        self.assertEqual(cfg.get('owner_note'), '另一个进程保存的改动')

    def test_owner_timezone_saved_before_the_write_is_not_overwritten(self):
        """主人在 scaffold 写 timezone 前存了自己的时区：写前重读时发现已经写了，升级不盖掉、也不再说补了 Asia/Shanghai。"""
        def edit():
            cfg = self.read_cfg()
            cfg['timezone'] = 'Asia/Tokyo'
            self.write_cfg(cfg)
        out, err = self.run_scaffold_editing_at_git_gate(edit)
        self.assertEqual(self.read_cfg().get('timezone'), 'Asia/Tokyo')
        self.assertNotIn('补了 Asia/Shanghai', out + err)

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



def _strcat(node):
    """AST 上能静态算出的字符串拼接；算不出返回 None。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str): return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _strcat(node.left), _strcat(node.right)
        if a is not None and b is not None: return a + b
    return None


def _num(node):
    """AST 上能静态算出的数字表达式（只认加减乘和正负号）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool): return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _num(node.operand)
        return v if v is None or isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
        a, b = _num(node.left), _num(node.right)
        if a is None or b is None: return None
        return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b
    return None


def _base_name(node):
    while isinstance(node, ast.Attribute): node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def scan_timezone_ratchet(src, rel):
    """扫一份 app/ 源码里绕过 tz.py 写时间的写法。返回带位置的清单；rel 只用于输出和登记。"""
    tree = ast.parse(src)
    zi_names, zi_mods = {'ZoneInfo'}, {'zoneinfo'}
    timezone_names, timedelta_names = {'timezone'}, {'timedelta'}
    dt_names, date_names, dt_mods = {'datetime'}, {'date'}, {'datetime'}
    time_mods, calendar_mods, localtime_names = {'time'}, {'calendar'}, set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == 'zoneinfo': zi_mods.add(a.asname or a.name)
                if a.name == 'datetime': dt_mods.add(a.asname or a.name)
                if a.name == 'time': time_mods.add(a.asname or a.name)
                if a.name == 'calendar': calendar_mods.add(a.asname or a.name)
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if n.module == 'zoneinfo' and a.name == 'ZoneInfo': zi_names.add(a.asname or a.name)
                if n.module == 'datetime' and a.name == 'timezone': timezone_names.add(a.asname or a.name)
                if n.module == 'datetime' and a.name == 'timedelta': timedelta_names.add(a.asname or a.name)
                if n.module == 'datetime' and a.name == 'datetime': dt_names.add(a.asname or a.name)
                if n.module == 'datetime' and a.name == 'date': date_names.add(a.asname or a.name)
                if n.module == 'time' and a.name == 'localtime': localtime_names.add(a.asname or a.name)

    consts = {}
    for n in ast.walk(tree):   # 具名常量也按值看，OFF = 8 * 3600、H8: int = 8 * 3600 都挡不住
        target = None
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name): target = n.targets[0].id
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name): target = n.target.id
        if target:
            v = _num(n.value)
            if v is not None: consts[target] = v

    def num(node):
        if isinstance(node, ast.Name): return consts.get(node.id)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool): return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = num(node.operand)
            return v if v is None or isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
            a, b = num(node.left), num(node.right)
            if a is None or b is None: return None
            return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b
        return None

    def cls_kind(node):
        if isinstance(node, ast.Name):
            if node.id in dt_names: return 'datetime'
            if node.id in date_names: return 'date'
        if isinstance(node, ast.Attribute) and _base_name(node.value) in dt_mods and node.attr in ('datetime', 'date'):
            return node.attr
        return ''

    def dt_call(node, method):
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method and cls_kind(node.func.value) == 'datetime'

    aliases = {}

    def method_of(obj, attr):
        """obj.attr 在时区这件事上是什么；只认能静态看出的 datetime/time/zoneinfo 入口。"""
        if attr == 'ZoneInfo' and (isinstance(obj, ast.Name) and obj.id in zi_names or _base_name(obj) in zi_mods): return 'ZoneInfo'
        if attr == 'localtime' and _base_name(obj) in time_mods: return 'time.localtime'
        if cls_kind(obj) == 'datetime' and attr in ('now', 'today', 'fromtimestamp', 'utcfromtimestamp', 'strptime', 'fromisoformat', 'combine'):
            return 'datetime.' + attr
        return ''

    def expr_tag(node, depth=0):
        """一个表达式是不是某个时间入口本身（Z = ZoneInfo、lt = time.localtime、now = datetime.now、getattr(...)）。"""
        if depth > 4: return ''
        if isinstance(node, ast.Name):
            if node.id in zi_names: return 'ZoneInfo'
            if node.id in localtime_names: return 'time.localtime'
            if node.id in aliases: return aliases[node.id]
        if isinstance(node, ast.Attribute): return method_of(node.value, node.attr)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr' and len(node.args) >= 2:
            if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str): return method_of(node.args[0], node.args[1].value)
        return ''

    for n in ast.walk(tree):   # 先赋值再调用的别名；跨函数、条件赋值和 getattr 的变量名是看不见的写法
        target = None
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name): target = n.targets[0].id
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name): target = n.target.id
        if target:
            tag = expr_tag(n.value)
            if tag: aliases[target] = tag

    def timezone_cls(node):
        if isinstance(node, ast.Name) and node.id in timezone_names: return True
        return isinstance(node, ast.Attribute) and node.attr == 'timezone' and (_base_name(node.value) in dt_mods or cls_kind(node.value) == 'datetime')

    fixed_tz_aliases = {}

    def timezone_ctor(node):
        """node 是不是 timezone(...) 这个构造调用本身。"""
        if not isinstance(node, ast.Call): return False
        f = node.func
        return (isinstance(f, ast.Name) and f.id in timezone_names) or (isinstance(f, ast.Attribute) and f.attr == 'timezone' and _base_name(f.value) in dt_mods)

    def timedelta_total(node):
        """timedelta(...) 在 AST 上能算出的总秒数；算不出返回 None。"""
        if not isinstance(node, ast.Call): return None
        f = node.func
        if not ((isinstance(f, ast.Name) and f.id in timedelta_names) or (isinstance(f, ast.Attribute) and f.attr == 'timedelta' and _base_name(f.value) in dt_mods)): return None
        vals = {'weeks': 604800, 'days': 86400, 'hours': 3600, 'minutes': 60, 'seconds': 1, 'milliseconds': 0.001, 'microseconds': 0.000001}
        total, count = 0, 0
        for k in node.keywords:
            v = num(k.value)
            if k.arg in vals and v is not None: total += v * vals[k.arg]; count += 1
        return total if count else None

    def fixed_tz(node):
        """node 是不是能静态看出的固定时区；返回 utc / fixed，认不出返回空串。"""
        if isinstance(node, ast.Name) and node.id in fixed_tz_aliases: return fixed_tz_aliases[node.id]
        if isinstance(node, ast.Attribute) and node.attr in ('utc', 'UTC') and timezone_cls(node.value): return 'utc'
        if timezone_ctor(node):
            offset = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == 'offset'), None)
            if offset is not None and timedelta_total(offset) is not None: return 'fixed'
        return ''

    for n in ast.walk(tree):   # UTC = datetime.timezone.utc、BJ = timezone(timedelta(hours=8)) 之后再当参数用；别名本身不是调用，单看用出处认不出
        target = None
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name): target = n.targets[0].id
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name): target = n.target.id
        if target:
            tag = fixed_tz(n.value)
            if tag: fixed_tz_aliases[target] = tag

    def tzinfo_in_replace(call):
        """datetime.replace(...) 里有没有给出非 None 的 tzinfo。"""
        for k in call.keywords:
            if k.arg == 'tzinfo': return not (isinstance(k.value, ast.Constant) and k.value.value is None)
        return len(call.args) >= 8 and not (isinstance(call.args[7], ast.Constant) and call.args[7].value is None)

    def naive_timestamp_source(node):
        """x.timestamp() 的 x 是不是从无时区的 strptime/fromisoformat/combine 一路过来；replace(tzinfo=...) 洗掉的不算。"""
        chain = []
        cur = node
        while isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
            chain.append(cur)
            cur = cur.func.value
        if not chain: return ''
        first = chain[-1]
        if not (isinstance(first.func, ast.Attribute) and cls_kind(first.func.value) == 'datetime'): return ''
        if first.func.attr not in ('strptime', 'fromisoformat', 'combine'): return ''
        if any(x.func.attr == 'replace' and tzinfo_in_replace(x) for x in chain[:-1]): return ''
        return first.func.attr

    bad, seen = [], set()
    def note(node, kind):
        key = (node.lineno, kind)
        if key in seen: return
        seen.add(key)
        line = src.splitlines()[node.lineno - 1].strip() if node.lineno <= len(src.splitlines()) else ''
        bad.append((rel, node.lineno, kind, line))

    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and n.value == 'Asia/Shanghai': note(n, '写死 Asia/Shanghai')
        if isinstance(n, ast.BinOp):
            if _strcat(n) == 'Asia/Shanghai': note(n, '拼出 Asia/Shanghai')
            if isinstance(n.op, (ast.Add, ast.Sub)):
                lr = [num(n.left), num(n.right)]
                if 28800 in lr and not all(x is not None for x in lr): note(n, '手工加 8 小时')
        if not isinstance(n, ast.Call): continue
        f = n.func
        tag = expr_tag(f)
        if tag == 'ZoneInfo' or isinstance(f, ast.Name) and f.id in zi_names or isinstance(f, ast.Attribute) and f.attr == 'ZoneInfo': note(n, '直接用 ZoneInfo')
        if (isinstance(f, ast.Name) and f.id in timezone_names) or (isinstance(f, ast.Attribute) and f.attr == 'timezone' and _base_name(f.value) in dt_mods):
            note(n, '直接用固定 timezone')
        is_td = (isinstance(f, ast.Name) and f.id in timedelta_names) or (isinstance(f, ast.Attribute) and f.attr == 'timedelta' and _base_name(f.value) in dt_mods)
        if is_td:
            vals = {'weeks': 604800, 'days': 86400, 'hours': 3600, 'minutes': 60, 'seconds': 1, 'milliseconds': 0.001, 'microseconds': 0.000001}
            total, count = 0, 0
            for k in n.keywords:
                v = num(k.value)
                if k.arg in vals and v is not None: total += v * vals[k.arg]; count += 1
            if count and total == 28800:
                note(n, 'timedelta 固定 8 小时')
                if any(k.arg == 'hours' and num(k.value) == 8 for k in n.keywords): note(n, 'timedelta(hours=8)')
        if tag == 'time.localtime' or isinstance(f, ast.Attribute) and f.attr == 'localtime' and _base_name(f.value) in time_mods or isinstance(f, ast.Name) and f.id in localtime_names:
            note(n, 'time.localtime')
        if isinstance(f, ast.Attribute) and _base_name(f.value) in time_mods:
            if f.attr in ('ctime', 'gmtime', 'asctime'): note(n, 'time.' + f.attr + ' 按固定 UTC 或系统本地时间')
            if f.attr == 'ctime': note(n, 'time.ctime 按系统本地时间')
            if f.attr == 'strftime' and len(n.args) <= 1: note(n, 'time.strftime 缺省用系统本地时间')
            if f.attr == 'mktime': note(n, 'time.mktime 按系统本地时间')
        if isinstance(f, ast.Attribute) and f.attr == 'timegm' and _base_name(f.value) in calendar_mods: note(n, 'calendar.timegm 把无时区时间按 UTC 算')

        ck, method = '', ''
        if tag.startswith('datetime.'): ck, method = 'datetime', tag.split('.', 1)[1]
        elif isinstance(f, ast.Attribute): ck, method = cls_kind(f.value), f.attr
        if ck or method:
            if ck == 'datetime' and method == 'now':
                tzvals = list(n.args[:1]) + [k.value for k in n.keywords if k.arg == 'tz']
                tz_positional_none = len(n.args) == 1 and isinstance(n.args[0], ast.Constant) and n.args[0].value is None
                tz_keyword_none = any(k.arg == 'tz' and isinstance(k.value, ast.Constant) and k.value.value is None for k in n.keywords)
                naive = (not n.args and not n.keywords) or (tz_positional_none and not n.keywords) or (not n.args and tz_keyword_none)
                if naive: note(n, 'datetime.now() 不带时区')
                else:
                    fixed = {fixed_tz(x) for x in tzvals}
                    if 'utc' in fixed: note(n, 'datetime.now 固定 UTC')
                    elif 'fixed' in fixed: note(n, 'datetime.now 固定时区')
            if method == 'today' and ck in ('datetime', 'date'): note(n, ck + '.today() 按系统本地日')
            if method == 'fromtimestamp':
                tzvals = list(n.args[1:2]) + [k.value for k in n.keywords if k.arg == 'tz']
                if ck == 'date' or ck == 'datetime' and not tzvals: note(n, method + ' 按系统本地时间')
                elif ck == 'datetime':
                    fixed = {fixed_tz(x) for x in tzvals}
                    if 'utc' in fixed: note(n, 'fromtimestamp 固定 UTC')
                    elif 'fixed' in fixed: note(n, 'fromtimestamp 固定时区')
            if method == 'astimezone':
                tzvals = list(n.args[:1]) + [k.value for k in n.keywords if k.arg == 'tz']
                fixed = {fixed_tz(x) for x in tzvals}
                if 'utc' in fixed: note(n, 'astimezone 固定 UTC')
                elif 'fixed' in fixed: note(n, 'astimezone 固定时区')
            if ck == 'datetime' and method == 'utcfromtimestamp': note(n, 'datetime.utcfromtimestamp 返回无时区时间')
            if method == 'timestamp':
                source = naive_timestamp_source(f.value) if isinstance(f, ast.Attribute) else ''
                if source: note(n, '无时区 ' + source + ' 再 timestamp 按系统本地时间')
    return bad


TZ_ALLOW = {
    ('app/tasks_finish.py', 'time.localtime(time.time() - sec)'): 'bridge.log 的时间戳按系统本地时间写，recent_errors 是在日志行里挑最近一段，不是给主人看的实例时间',
}


def timezone_ratchet_bad():
    """app/ 里现在的违例清单；tasks_finish 那处日志时间登记过一次，其它都不许有。"""
    out, used = [], set()
    for f in (p for p in repo_files('app') if p.suffix == '.py'):
        rel = f.relative_to(ROOT).as_posix()
        if rel == ENTRY: continue
        try: src = f.read_text(encoding='utf-8')
        except UnicodeDecodeError: continue
        for rel, line, kind, text in scan_timezone_ratchet(src, rel):
            allow = next((k for k in TZ_ALLOW if k[0] == rel and k[1] in text), None)
            if allow: used.add(allow); continue
            out.append(f'{rel}:{line}: {kind}；{ENTRY_HINT}')
    missing = set(TZ_ALLOW) - used
    if missing: out.append('登记表里有已经不存在的旧位置，删掉：' + '、'.join(f'{a}:{b}' for a, b in sorted(missing)))
    return out


class TimezoneRatchetTest(unittest.TestCase):
    def test_hardcoded_timezones_only_in_entry(self):
        """棘轮：直接/别名用 ZoneInfo、固定 offset、写死或拼出 Asia/Shanghai、手工 +8、本地时间都只许在入口或登记处。"""
        bypass = (
            'from zoneinfo import ZoneInfo as ZI\n'
            'from datetime import timezone as _tz, timedelta as _td\n'
            'import time\n'
            'from datetime import datetime, date\n'
            'H8 = 8 * 3600\n'
            'def _alias(cfg): return ZI(cfg.get("tz") or "PRC")\n'
            'def _offset(): return _tz(offset=_td(hours=8))\n'
            'def _concat(): return ZI("Asia" + "/Shanghai")\n'
            'def _plus8(ts): return time.strftime("%m-%d %H:%M", time.gmtime(ts + 8 * 3600))\n'
            'def _now(): return datetime.now().strftime("%m-%d %H:%M")\n'
            'def _local(ts): return time.strftime("%m-%d %H:%M", time.localtime(ts))\n'
            'def _today(): return datetime.today()\n'
            'def _date_today(): return date.today()\n'
            'def _fromts(ts): return datetime.fromtimestamp(ts)\n'
            'def _timefuncs(ts, tup): return time.ctime(ts), time.strftime("%H:%M"), time.mktime(tup)\n'
            'def _strptime_ts(s): return datetime.strptime(s, "%Y-%m-%d").timestamp()\n'
            'def _named_plus8(ts): return time.strftime("%m-%d %H:%M", time.gmtime(ts + H8))\n'
            'def _now_none(): return datetime.now(tz=None)\n'
            'def _utcfrom(ts): return datetime.utcfromtimestamp(ts)\n'
            'def _minutes8(): return _td(minutes=480)\n'
        )
        entries = scan_timezone_ratchet(bypass, 'app/_synthetic.py')
        kinds = {k for _, _, k, _ in entries}
        for k in ('直接用 ZoneInfo', '直接用固定 timezone', 'timedelta(hours=8)', '拼出 Asia/Shanghai', '手工加 8 小时', 'time.localtime', 'datetime.now() 不带时区',
                  'datetime.today() 按系统本地日', 'date.today() 按系统本地日', 'fromtimestamp 按系统本地时间', 'time.ctime 按系统本地时间',
                  'time.strftime 缺省用系统本地时间', 'time.mktime 按系统本地时间', '无时区 strptime 再 timestamp 按系统本地时间',
                  'datetime.utcfromtimestamp 返回无时区时间', 'timedelta 固定 8 小时'):
            self.assertIn(k, kinds)
        kinds_on = lambda text: {k for _, _, k, line in entries if text in line}
        self.assertIn('手工加 8 小时', kinds_on('ts + H8'), '具名常量按值展开后也要认出手工加 8 小时')
        self.assertIn('datetime.now() 不带时区', kinds_on('datetime.now(tz=None)'))
        self.assertEqual([], timezone_ratchet_bad())



    def test_third_review_bypasses_are_caught(self):
        """第三轮复审试过的写法逐个配样本：每一行都要有至少一条命中。"""
        src = (
            'from datetime import datetime, date, timedelta, timezone\n'
            'from zoneinfo import ZoneInfo\n'
            'import time, calendar, tasks\n'
            'H8: int = 8 * 3600\n'
            'EIGHT: int = 8\n'
            'def m1(ts): return time.strftime("%m-%d %H:%M", time.gmtime(ts))\n'
            'def m2(ts): return datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%m-%d %H:%M")\n'
            'def m3(): return datetime.now(datetime.timezone.utc).strftime("%H:%M")\n'
            'def m4(): return calendar.timegm(time.strptime("2027-01-01 09:00", "%Y-%m-%d %H:%M"))\n'
            'def m5(s): return datetime.fromisoformat(s).timestamp()\n'
            'def m6(s): return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(microsecond=0).timestamp()\n'
            'def m7(d, t): return datetime.combine(d, t).timestamp()\n'
            'def m8(): return time.asctime()\n'
            'def m9(ts): return time.asctime(time.gmtime(ts))\n'
            'def m10(ts): return time.strftime("%m-%d %H:%M", time.gmtime(ts + H8))\n'
            'def m11(ts): return datetime.fromtimestamp(ts) + timedelta(hours=EIGHT)\n'
            'def m12(cfg): Z = ZoneInfo; return Z(cfg.get("tz"))\n'
            'def m13(ts): lt = time.localtime; return time.strftime("%m-%d %H:%M", lt(ts))\n'
            'def m14(): now = datetime.now; return now().strftime("%H:%M")\n'
            'def m15(ts): return getattr(datetime, "fromtimestamp")(ts).strftime("%H:%M")\n'
            'def m17(ts): return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()\n'
            'def m18(ts): return datetime.fromtimestamp(ts, timezone(timedelta(hours=8)))\n'
        )
        entries = scan_timezone_ratchet(src, 'app/_synthetic.py')
        lines = src.splitlines()
        cases = [x for x in lines if x.startswith('def m')]
        self.assertEqual(17, len(cases))
        for case in cases:
            with self.subTest(写法=case):
                lineno = lines.index(case) + 1
                self.assertTrue(any(n == lineno for _, n, _, _ in entries), case)

    def test_fixed_timezone_aliases_and_annotated_assignments_are_caught(self):
        """UTC 固定时区起别名再用，以及带类型标注的常量、别名：每一条都有只依赖对应判断的样本。"""
        src = (
            'from datetime import datetime, timezone, timedelta\n'
            'from zoneinfo import ZoneInfo\n'
            'UTC = datetime.timezone.utc\n'
            'UTC2 = timezone.utc\n'
            'BJ = timezone(timedelta(hours=8))\n'
            'H8A: int = 8 * 3600\n'
            'def a1(): return datetime.now(UTC)\n'
            'def a2(ts): return datetime.fromtimestamp(ts, UTC)\n'
            'def a3(ts): return datetime.fromtimestamp(ts, tz=UTC2)\n'
            'def a4(d): return d.astimezone(UTC)\n'
            'def a5(ts): return datetime.fromtimestamp(ts, BJ)\n'
            'def a6(ts): return ts + H8A\n'
            'def a7():\n'
            '    Z: type = ZoneInfo\n'
            '    return Z(cfg.get("tz"))\n'
        )
        entries = scan_timezone_ratchet(src, 'app/_synthetic.py')
        lines = src.splitlines()

        def lineno(text):
            found = [i + 1 for i, line in enumerate(lines) if text in line]
            self.assertEqual(1, len(found), text)
            return found[0]

        for text in ('datetime.now(UTC)', 'datetime.fromtimestamp(ts, UTC)', 'datetime.fromtimestamp(ts, tz=UTC2)', 'd.astimezone(UTC)',
                     'datetime.fromtimestamp(ts, BJ)', 'ts + H8A', 'return Z(cfg.get("tz"))'):
            with self.subTest(写法=text):
                self.assertTrue(any(n == lineno(text) for _, n, _, _ in entries), text)
        kinds = {k for _, _, k, _ in entries}
        self.assertIn('datetime.now 固定 UTC', kinds)
        self.assertIn('fromtimestamp 固定 UTC', kinds)
        self.assertIn('fromtimestamp 固定时区', kinds)
        self.assertIn('astimezone 固定 UTC', kinds)


class TokyoDisplayMutationTest(unittest.TestCase):
    def test_display_points_use_instance_timezone_on_utc_host(self):
        """表驱动：实例配 Asia/Tokyo、机器 TZ=UTC 时，7 个存活变异点都按东京钟点给人看/按天判断。"""
        old_tz = os.environ.get('TZ')
        os.environ['TZ'] = 'UTC'
        if hasattr(time, 'tzset'): time.tzset()

        def restore_tz():
            if old_tz is None: os.environ.pop('TZ', None)
            else: os.environ['TZ'] = old_tz
            if hasattr(time, 'tzset'): time.tzset()
        self.addCleanup(restore_tz)

        def cfg_patch(cfg):
            cfg.update(timezone='Asia/Tokyo')
            cfg['retro'] = {'enabled': True, 'weekday': 5, 'hour': 1, 'days': 7, 'min_tasks': 5}
        e = Inst(self, cfg_patch=cfg_patch)
        ts = 1798792800                      # 2027-01-01 08:40 UTC = 2027-01-01 17:40 Asia/Tokyo
        want, wrong = '01-01 17:40', '01-01 08:40'

        def quota_seed():
            e.t.quota_note({'status': 'rejected', 'rateLimitType': 'five_hour', 'resetsAt': ts})

        def updates_probe():
            e.b.updates.put(last=ts, info={'demo': {'current': '1.0.0', 'latest': '1.0.0'}})
            return e.b.updates.list_text()

        def agents_probe():
            e.b.agent_updates.save({'agents': {'claude': {'checked': ts, 'installed': '1.0.0', 'latest': '1.0.0'}}, 'history': [], 'last': ts})
            return e.b.agent_updates.list_text(e.t.T.get('agents'))

        def perm_probe():
            P = e.t._mod('perms')
            st, pid = P.ask(e.t._me(), '对外', '测试权限', ['测试一行'], {'type': 'gone', 'ref': 'x'}, subject='主控', can_always=False)
            self.assertEqual('pending', st)
            seen = []
            with mock.patch.object(e.b, 'perm_card_done', lambda x, line: seen.append(line)), mock.patch('time.time', return_value=ts):
                e.b.perm_decide(pid, 'once')
            self.assertTrue(seen, 'perm_decide 没把定卡片的时刻交出去')
            return seen[-1]

        def quota_probe():
            e.t.fsio.write_json(e.t.PAUSE, {'on': ['five_hour']}, 1)
            return e.b.quota_text({'until': ts, 'keys': ['five_hour'], 'used': 1, 'out': True}, ts - 100)

        def retro_probe():
            if os.path.exists(e.t.PAUSE): os.remove(e.t.PAUSE)
            e.b.retro_tick(now=1798819200)     # 2027-01-01 16:00 UTC；东京已是周六 01:00，UTC 还在周五
            return str(e.b.load(e.b.RETRO_LAST, {}).get('last'))

        cross = 1798819200   # 2027-01-01 16:00 UTC；东京已经是 2027-01-02 01:00，正好跨日

        def spend_probe():
            os.makedirs(e.t.STORE, exist_ok=True)
            with open(os.path.join(e.t.STORE, 'spend.jsonl'), 'w', encoding='utf-8') as f:
                f.write(json.dumps({'day': '2027-01-01', 'at': cross, 'task': 'old', 'usd': 5.0}) + '\n')
                f.write(json.dumps({'day': '2027-01-02', 'at': cross, 'task': 'new', 'usd': 2.0}) + '\n')
            with mock.patch('time.time', return_value=cross): return str(e.t.spent_today())

        def progress_probe():
            with mock.patch('time.time', return_value=cross):
                return e.t.dl.progress_key(e.t._me(), e.task(schedule='proj#S1'))

        rows = [
            ('留言箱时间', lambda: e.t.members.mail_text([{'who': '负责人', 'ts': ts, 'text': '看看'}], e.t.CFG), want, wrong),
            ('抄送账', lambda: (e.t.fsio.write(e.b.CC_FILE, json.dumps({'ts': ts, 'who': '成员甲', 'dir': '回主人', 'text': '账'}, ensure_ascii=False) + '\n'), e.b.cc_text())[1], '17:40', '08:40'),
            ('额度刷新', lambda: (quota_seed(), e.b.usage_text())[1], want, wrong),
            ('updates 上次查', updates_probe, want, wrong),
            ('agents 上次查', agents_probe, want, wrong),
            ('权限卡片', perm_probe, want, wrong),
            ('/quota 恢复', lambda: (quota_seed(), quota_probe())[1], want, wrong),
            ('retro_tick', retro_probe, '2027-01-02', '2027-01-01'),
            ('日花费的“今天”', spend_probe, '2.0', '5.0'),
            ('定时进度日键', progress_probe, 'sched:proj#S1:2027-01-02', 'sched:proj#S1:2027-01-01'),
        ]
        self.assertEqual(10, len(rows))
        for name, probe, good, bad in rows:
            with self.subTest(point=name):
                out = probe()
                self.assertIn(good, out, out)
                self.assertNotIn(bad, out, out)


if __name__ == '__main__':
    unittest.main()
