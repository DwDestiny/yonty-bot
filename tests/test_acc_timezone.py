"""时区跟系统的验收测试：实例时区只有一个来源——配置里写了 timezone 就用它，没写就跟运行机器的系统时区（TZ 环境变量、/etc/localtime），
都取不到用 UTC，不再缺省成 Asia/Shanghai；回执、定时任务的下次运行和实际触发、任务细节里的钟点、交给智能体的 TZ 环境变量都按同一个时区，
回执里说时区（Asia/Shanghai 写“北京时间”，en 写 Beijing time，其他写时区名，中英都有）；scaffold 新建实例时把探测到的系统时区写进配置、
告诉用户用的是哪个时区和怎么改；已有实例写了 timezone 的不动，没写的升级时补 Asia/Shanghai，定时任务钟点不变；上一版本读本版写的配置照常工作（只加不改）。

对接口的假设（约定没写死、这里按常理定的）：
1. 系统时区的两个来源里 TZ 环境变量优先于 /etc/localtime（系统的惯例；约定只列了这个顺序）。
2. /etc/localtime 的假样子是指向系统时区文件的软链，/etc/timezone 写着同一个名字。进程内那份只盖得住 Python 按路径读它的探测
   （open、stat、lstat、readlink；exists、islink、realpath、Path 都经它们）；走 libc 的（time.localtime、time.tzname）在进程内换不了，
   只有 scaffold 那条测得到——它在 bwrap 的私有挂载里，libc 看到的也是假的。
3. “定时任务实际开运行”看的是夹具里换掉的 tasks.launch：服务到点为定时任务开一次运行、放出去时调它。
4. “交给智能体的 TZ”看主控聊天那一轮的环境。任务运行本来就刻意不设 TZ，这里不要求。
5. 回执里的钟点按单独的 HH:MM 认；“告诉用户怎么改”按输出里提到 timezone 这个配置键认。
6. “已有实例”是 scaffold 生成过一次的目录。配置里没写 timezone 的老实例照“生成过一次、再把这一项拿掉”的样子造，升级就是再跑一遍 scaffold；
   它升级前一直按北京时间跑（补充第 7 条说的），所以“钟点不变”按北京时间的钟点认。

Input:  test_accept_flow.Inst 的临时实例。这台“机器”的系统时区是模拟的：TZ 环境变量直接设进进程环境（实例起子进程的环境也从这里抄）；
        /etc/localtime、/etc/timezone 用假的——服务进程内读这两个路径时换成假的，scaffold 是子进程，放进 bwrap 的私有挂载里看到假的
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，只按约定写、只走公开入口（主人的消息和斜杠命令、服务每拍的定时入口、scaffold 命令行）；
        只看主人收到的回执文字、定时任务实际开运行的时刻、交给智能体的环境、实例的 config.json，不读 state/ 里的东西。不联网，内容全是虚构的
"""
import builtins, errno, io, json, os, re, shutil, stat, subprocess, sys, tempfile, time, unittest, uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from bases import ROOT, ProductThreadsCase  # noqa: E402
from test_accept_flow import Inst  # noqa: E402

LOCALTIME, TIMEZONE_FILE = '/etc/localtime', '/etc/timezone'
ZONEINFO_DIR = '/usr/share/zoneinfo'   # 系统的时区文件；Python 的 ZoneInfo 也从这里读
SH, TOKYO, NY, UTC = 'Asia/Shanghai', 'Asia/Tokyo', 'America/New_York', 'UTC'
CLOCK = re.compile(r'(?<![\d:\-/])(\d{1,2}:\d\d)(?![\d:])')   # 单独的钟点 HH:MM；日期时间、日志里带秒的不算
EVERY = 1800   # A.SCHED 的时间表是“每 30 分钟”：下次运行是建好的那一刻加这么多秒


def zone_file(zone): return os.path.join(ZONEINFO_DIR, zone)

def have_zones(*zones):
    """这台机器的时区数据里有没有这几个时区：Python 的 ZoneInfo 和系统的时区文件都要有。"""
    for z in zones:
        try: ZoneInfo(z); os.stat(zone_file(z))
        except (ZoneInfoNotFoundError, OSError): return False
    return True

def label(zone, lang):
    """时区在回执里的说法：Asia/Shanghai 写“北京时间”（en：Beijing time），其他写时区名。"""
    return ('北京时间' if lang == 'zh' else 'Beijing time') if zone == SH else zone

def clocks(a, b, zone):
    """a 到 b 这段时间（两头各往外扩一分钟）按 zone 的钟点可能写成的 HH:MM。"""
    z = ZoneInfo(zone)
    return {datetime.fromtimestamp(t, z).strftime('%H:%M') for t in (a - 60, a, (a + b) / 2, b, b + 60)}

def bwrap_works():
    """这台机器上 bwrap 起不用得起私有挂载（没装、容器里不让起都算不能）。"""
    exe = shutil.which('bwrap')
    if not exe: return False
    try: return subprocess.run([exe, '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--', '/bin/true'],
                               capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError): return False


class FakeEtc:
    """进程内的假 /etc/localtime、/etc/timezone：Python 里读这两个路径的几种办法（open、os.open、os.stat、os.lstat、os.readlink；
    exists、islink、realpath、Path 都经它们）都换成假的，别的路径原样。libc 自己读真的那份（time.localtime 那一路），这里换不了。
    zone 是时区名：/etc/localtime 当成指向系统时区文件的软链（Debian、Ubuntu 的样子），/etc/timezone 写着同一个名字；None 是两个都没有。"""

    def __init__(self, zone):
        self.zone, self.link, self.note = zone, zone is not None, None
        self.swap = {}
        if zone is not None:
            fd, self.note = tempfile.mkstemp(prefix='acc-tz-timezone-'); os.close(fd)
            with open(self.note, 'w', encoding='utf-8') as f: f.write(zone + '\n')
            self.swap = {LOCALTIME: zone_file(zone), TIMEZONE_FILE: self.note}

    def _real(self, path, writing=False):
        """path 换成哪个真路径；不是这两个就原样返回。"""
        try: p = os.fsdecode(os.fspath(path))
        except TypeError: return path
        if p not in (LOCALTIME, TIMEZONE_FILE): return path
        if p not in self.swap: raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), p)
        if writing: raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), p)   # 谁也不许往这儿写：换过去写的是真的系统时区文件
        return self.swap[p]

    def _open(self, orig):
        def open(file, mode='r', *a, **k): return orig(self._real(file, writing=any(c in mode for c in 'wax+')), mode, *a, **k)
        return open

    def _through(self, orig):
        def call(path, *a, **k): return orig(self._real(path), *a, **k)
        return call

    def _lstat(self, orig):
        def lstat(path, *a, **k):
            st = orig(self._real(path), *a, **k)
            if self.link and os.fsdecode(os.fspath(path)) == LOCALTIME:
                st = os.stat_result((stat.S_IFLNK | 0o777,) + tuple(st)[:10][1:])   # 它是软链本身，不是指过去的文件
            return st
        return lstat

    def _stat(self, orig):
        def call(path, *a, **k):
            real = self._real(path); st = orig(real, *a, **k)
            if real is not path and self.link and os.fsdecode(os.fspath(path)) == LOCALTIME and k.get('follow_symlinks') is False:
                st = os.stat_result((stat.S_IFLNK | 0o777,) + tuple(st)[:10][1:])   # 说明了不跟软链的，报软链自己
            return st
        return call

    def _readlink(self, orig):
        def readlink(path, *a, **k):
            real = self._real(path)   # “没有这个文件”的话在这里抛
            if real is path: return orig(path, *a, **k)
            if os.fsdecode(os.fspath(path)) != LOCALTIME: raise OSError(errno.EINVAL, os.strerror(errno.EINVAL), os.fsdecode(os.fspath(path)))   # /etc/timezone 是普通文件
            return real
        return readlink

    def __enter__(self):
        self.old = [(builtins, 'open', builtins.open), (io, 'open', io.open), (os, 'open', os.open), (os, 'stat', os.stat),
                    (os, 'lstat', os.lstat), (os, 'readlink', os.readlink)]
        builtins.open = io.open = self._open(builtins.open)
        os.open = self._through(os.open)
        os.stat, os.lstat, os.readlink = self._stat(os.stat), self._lstat(os.lstat), self._readlink(os.readlink)
        return self

    def __exit__(self, *exc):
        for mod, name, orig in reversed(self.old): setattr(mod, name, orig)
        if self.note: os.unlink(self.note)


def private_etc(zone, base):
    """bwrap 的参数：根目录只读、只有 base（测试的临时目录）可写，/etc 换成私有一份——/etc/localtime 指向 zone 的时区文件
    （Debian、Ubuntu 的样子），/etc/timezone 写着同一个名字；zone 是 None 就两个都没有（精简的容器那样）。
    返回 (bwrap 的参数, 写着 /etc/timezone 内容的临时文件, 它的文件描述符)：描述符要交给子进程，用完关掉、文件删掉。"""
    args = ['bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--bind', str(base), str(base), '--tmpfs', '/etc']
    for name in sorted(os.listdir('/etc')):
        if name in ('localtime', 'timezone'): continue
        src = os.path.join('/etc', name)
        args += ['--symlink', os.readlink(src), '/etc/' + name] if os.path.islink(src) else ['--ro-bind', src, '/etc/' + name]
    note, fd = None, None
    if zone is not None:
        args += ['--symlink', zone_file(zone), LOCALTIME]
        note = os.path.join(base, 'acc-tz-timezone-' + uuid.uuid4().hex[:8])
        with open(note, 'w', encoding='utf-8') as f: f.write(zone + '\n')
        fd = os.open(note, os.O_RDONLY)
        args += ['--file', str(fd), TIMEZONE_FILE]
    return args, note, fd


@unittest.skipUnless(hasattr(time, 'tzset') and have_zones(SH, TOKYO, NY, UTC), '这台平台没有 time.tzset，或者时区数据里没有要用的时区')
class ZoneCase(ProductThreadsCase):
    """底座：先定这台“机器”的系统时区，再生成实例，再从主人看到的回执、定时任务开运行的时刻、智能体的环境核对时区。"""
    lang = 'zh'

    def setUp(self):
        super().setUp()
        self.note = ''   # 最近一条回执，断言失败时带上

    # ---- 夹具：造场景 ----
    def system_zone(self, tz_env=False, localtime=False):
        """这台机器的系统时区。tz_env：TZ 环境变量的值，None 是没设；localtime：/etc/localtime 指向的时区，None 是没有这个文件；
        不给（False）的不动。要在生成实例之前定：实例起子进程用的环境是生成时抄的。"""
        if tz_env is not False:
            saved = os.environ.get('TZ')
            def back():
                if saved is None: os.environ.pop('TZ', None)
                else: os.environ['TZ'] = saved
                time.tzset()
            self.addCleanup(back)
            if tz_env is None: os.environ.pop('TZ', None)
            else: os.environ['TZ'] = tz_env
            time.tzset()
        if localtime is not False:
            fake = FakeEtc(localtime); fake.__enter__(); self.addCleanup(fake.__exit__, None, None, None)

    def boot(self, config_zone, silent=False, before_start=None):
        """生成实例。config_zone：主人写在 config.json 里的 timezone，None 是没写这一项（样例配置里原本写着的也拿掉）。
        silent：服务启动时 config.json 里没有 timezone 这一项——scaffold 这一步写没写都不算（这里测的是服务运行时自己看系统时区）。"""
        def patch(c):
            c['language'] = self.lang
            if config_zone is None: c.pop('timezone', None)
            else: c['timezone'] = config_zone
        def strip(e):   # 生成之后、服务起来之前：配置里没有 timezone
            p = e.inst / 'config.json'; cfg = json.loads(p.read_text(encoding='utf-8')); cfg.pop('timezone', None)
            p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
            if before_start: before_start(e)
        self.e = Inst(self, cfg_patch=patch, before_start=strip if silent or before_start else None)
        self.b, self.t = self.e.b, self.e.t

    # ---- 夹具：主人能做的事 ----
    def said(self, text):
        """主人在私聊里发一句，返回服务回给这句的话。"""
        ev = self.e.ev(text); n = len(self.e.sent)
        self.b.dispatch(ev); self.e.drain()
        return '\n'.join(c for a, mid, c in self.e.sent[n:] if a == 'reply' and mid == ev['message_id'])

    def create(self, when='每 30 分钟', name='看日志'):
        """主控在回复里交一个 [定时] 块（主人私聊这条链），名字和标题都是 name。返回 (建的前后时刻, 回给主人的回执)。"""
        text = A.SCHED.format(repo=self.e.repo, read=self.e.work / 'secret', extra='')
        text = text.replace('时间表: 每 30 分钟', f'时间表: {when}').replace('名字: 看日志', f'名字: {name}').replace('标题: 每 30 分钟看一遍日志', f'标题: {name}')
        n, t0 = len(self.e.sent), time.time()
        self.e.deliver(self.e.ev('建个定时任务'), text)
        got = '\n'.join(c for a, _, c in self.e.sent[n:] if a == 'reply')
        self.note = got
        return (t0, time.time()), got

    def task_detail(self):
        """一个开了工的任务，主人发 /status 短名#N 看它的细节。返回 (回的话, 记下开工的时刻窗)。"""
        t = self.e.task(title='看钟点的活')
        t0 = time.time(); self.t.event(t['id'], 'start', '开工'); t1 = time.time()
        return self.said('/status ' + self.t.ref(t)), (t0, t1)

    def agent_tz(self):
        """主人在私聊里说一句，主控聊天这一轮交给智能体的环境里 TZ 的值（None 是没给）。"""
        seen = []
        self.e.respond = lambda prompt, env, cmd: seen.append(env.get('TZ')) or '收到'
        self.said('在吗')
        self.assertEqual(len(seen), 1, '主控聊天没有起模型的一轮')
        return seen[0]

    def fires_on_zone_clock(self, zone, other, once=False):
        """约定 2：定时任务按 zone 的钟点开运行。建一个时间表定在 zone 的钟面“约 6 分钟后”的定时任务（每天这个钟点，或就一次）：
        这个钟面按 zone 算是 T，按另一个时区 other 算是 T'。从早到晚在 T、T' 的前一秒和后一秒敲服务的定时入口（到点的那一下会让它开一次运行），
        到第一次开运行为止。按约定：T 后一秒那一下开，之前哪一下都不开。"""
        self.e.meminfo(64, 60)   # 放行不看这台机器当时的内存
        z, now = ZoneInfo(zone), time.time()
        for wait in (360, 3960, 7560):   # 定在 6 分钟后；碰上夏令时跳过去的钟点就往后挪一小时
            wall = datetime.fromtimestamp(now + wait, z).replace(second=0, microsecond=0)
            if 300 <= wall.timestamp() - now <= wait: break
        self.create(f'一次 {wall:%Y-%m-%d %H:%M}' if once else f'每天 {wall:%H:%M}', '准点')
        due, other_due = wall.timestamp(), wall.replace(tzinfo=ZoneInfo(other)).timestamp()
        self.assertNotEqual(due, other_due, '夹具：这两个时区此刻的偏移一样，分不出是按哪个算的')
        probes = {due - 1: '到点前 1 秒', due + 1: '到点后 1 秒', other_due - 1: f'按 {other} 的钟点刚要到', other_due + 1: f'按 {other} 的钟点刚过'}
        steps, seen = sorted((x, name) for x, name in probes.items() if x >= now), []
        for at, name in steps:
            n = len(self.e.launched)
            self.b.sch.tick(self.t._me(), now=at)
            for _ in range(3):
                self.e.tick()
                if len(self.e.launched) > n: break
            ran = len(self.e.launched) > n
            seen.append(f'{name}：{"开了" if ran else "没开"}')
            if ran: break
        want = [f'{name}：{"开了" if at == due + 1 else "没开"}' for at, name in steps if at <= due + 1]
        self.assertEqual(seen, want, f'定时任务没有按 {zone} 的钟点开运行\n{self.note}')

    # ---- 夹具：断言 ----
    def zone_words(self, text, zone, wrong):
        """这段话里说的是 zone 这个时区，没说成别的（wrong 里的时区，和不再缺省的 Asia/Shanghai）。"""
        self.assertIn(label(zone, self.lang), text)
        if zone != SH:
            self.assertNotIn(label(SH, self.lang), text); self.assertNotIn(SH, text)
        for w in set(wrong) - {zone}: self.assertNotIn(w, text)

    def clock_words(self, text, zone, wrong, window):
        """这段话里单独的钟点是 window 这段时间按 zone 的钟点，没有一个是按别的时区算的。"""
        got = set(CLOCK.findall(text))
        self.assertTrue(got & clocks(*window, zone), f'没有按 {zone} 的钟点（看到的是 {sorted(got)}）：{text}')
        for w in set(wrong) - {zone}:
            self.assertFalse(got & clocks(*window, w), f'混进了按 {w} 算的钟点：{text}')

    def everything_in(self, zone, *wrong):
        """这个实例的一切都按 zone。wrong：不该出现的时区（这台机器的系统时区、不再缺省的 Asia/Shanghai）；
        定时任务的钟面另按 wrong 的第一个时区对一遍：按它算的到点时刻不该开运行。"""
        wrong = tuple(w for w in dict.fromkeys(wrong) if w != zone)
        with self.subTest(看='定时任务实际开运行的时刻'):
            self.fires_on_zone_clock(zone, wrong[0])
        with self.subTest(看='建定时任务的回执'):
            window, text = self.create()
            self.zone_words(text, zone, wrong)
            self.clock_words(text, zone, wrong, (window[0] + EVERY, window[1] + EVERY))   # 每 30 分钟：下次是建好的那一刻加 30 分钟
        with self.subTest(看='/schedules 清单'):
            text = self.said('/schedules'); self.note = text
            self.zone_words(text, zone, wrong)
            row = next((x for x in text.splitlines() if '看日志' in x), '')   # 清单里“看日志”那一行
            self.assertTrue(row, text)
            self.clock_words(row, zone, wrong, (window[0] + EVERY, window[1] + EVERY))
        with self.subTest(看='交给智能体的 TZ 环境变量'):
            self.assertEqual(self.agent_tz(), zone)
        with self.subTest(看='/status 短名#N 的任务细节'):
            text, window = self.task_detail(); self.note = text
            self.clock_words(text, zone, wrong, window)


class SystemZone(ZoneCase):
    def test_configured_zone_wins_over_system(self):
        """约定 1：配置里写了就用配置的，这台机器的系统时区（TZ 环境变量是纽约）不参与。"""
        self.system_zone(tz_env=NY)
        self.boot(TOKYO)
        self.everything_in(TOKYO, NY, SH)

    def test_follows_tz_env_when_config_is_silent(self):
        """约定 1：配置里没写就跟系统时区；系统时区来自 TZ 环境变量（东京），不再缺省成 Asia/Shanghai。"""
        self.system_zone(tz_env=TOKYO)
        self.boot(None)
        self.everything_in(TOKYO, SH)

    def test_tz_env_wins_over_localtime(self):
        """系统时区的两个来源都在：TZ 环境变量（东京）说了算，/etc/localtime（纽约）不用。"""
        self.system_zone(tz_env=TOKYO, localtime=NY)
        self.boot(None)
        self.everything_in(TOKYO, NY, SH)

    def test_follows_localtime_when_tz_unset(self):
        """约定 1：TZ 环境变量没设，系统时区看 /etc/localtime（指向纽约）。"""
        self.system_zone(tz_env=None, localtime=NY)
        self.boot(None, silent=True)
        self.everything_in(NY, SH)

    def test_utc_when_nothing_tells_the_zone(self):
        """约定 1：TZ 环境变量没设、/etc/localtime 也没有：用 UTC，不是 Asia/Shanghai。"""
        self.system_zone(tz_env=None, localtime=None)
        self.boot(None, silent=True)
        self.everything_in(UTC, SH)

    def test_system_shanghai_is_called_beijing_time(self):
        """约定 4：系统时区是 Asia/Shanghai（TZ 环境变量），回执里说“北京时间”。"""
        self.system_zone(tz_env=SH)
        self.boot(None)
        self.everything_in(SH, NY)

    def test_once_time_is_read_in_instance_zone(self):
        """约定 2：“一次 2026-12-07 18:05”这样的时间按实例时区算，不按机器的系统时区（纽约）。"""
        self.system_zone(tz_env=NY)
        self.boot(TOKYO)
        with self.subTest(看='一次性定时任务实际开运行的时刻'):
            self.fires_on_zone_clock(TOKYO, NY, once=True)

    def test_old_instance_follows_system_zone_at_runtime(self):
        """约定 3：老版本建的实例配置里没有 timezone：服务运行时自己看系统时区（生成实例那时 TZ 环境变量是纽约，服务起来时是东京）；
        用过之后 config.json 一个字没被改写（不迁移、不改写）。"""
        def switched(_e): self.system_zone(tz_env=TOKYO)   # 生成之后这台机器的系统时区换了
        self.system_zone(tz_env=NY)
        self.boot(None, silent=True, before_start=switched)
        before = (self.e.inst / 'config.json').read_bytes()
        self.everything_in(TOKYO, NY, SH)
        self.assertEqual((self.e.inst / 'config.json').read_bytes(), before, '服务不迁移、不改写已有实例的配置')

    def test_old_instance_keeps_beijing_clock_after_upgrade(self):
        """补充 7：老实例的配置里没写 timezone（升级前按北京时间跑）：升级时补写 Asia/Shanghai，定时任务的钟点不变——这台机器的系统时区是纽约，
        升级后定时任务还按北京时间的钟点开运行；config.json 除了多出 timezone=Asia/Shanghai 这一项，别的键和值都不动；
        升级输出里说补了哪个时区、钟点不变、要跟系统改成哪个、怎么改。"""
        def upgrade(e):   # 生成之后、服务起来之前：配置里没有 timezone，生成记录按没有“跟系统时区”标记的老实例改，再跑一遍 scaffold（升级）
            mp = e.inst / 'yonty-bot.json'; meta = json.loads(mp.read_text(encoding='utf-8')); meta.pop('timezone_follows_system', None)
            mp.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
            p = e.inst / 'config.json'; before = json.loads(p.read_text(encoding='utf-8'))
            r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(e.inst), '--no-npm'],
                               capture_output=True, text=True, env=e.env, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(json.loads(p.read_text(encoding='utf-8')), dict(before, timezone=SH), '只补 timezone=Asia/Shanghai，别的键和值不动')
            self.assertIn(SH, r.stdout + r.stderr); self.assertIn('钟点不变', r.stdout + r.stderr)
            self.assertIn(NY, r.stdout + r.stderr); self.assertIn('timezone', r.stdout + r.stderr)
        self.system_zone(tz_env=NY)
        self.boot(None, silent=True, before_start=upgrade)
        self.fires_on_zone_clock(SH, NY)

    def test_synced_task_description_uses_instance_zone(self):
        """约定 2、4：同步到飞书任务里的说明（时间一行、任务一行）按实例时区写，时区也说对。"""
        self.system_zone(tz_env=NY)
        self.boot(TOKYO)
        t = self.e.task(title='同步出去的活')
        t0 = time.time(); self.t.event(t['id'], 'start', '开工'); t1 = time.time()
        desc = self.b.ftask_meta([t])['desc']
        self.zone_words(desc, TOKYO, (NY, SH))
        stamps = set(re.findall(r'\d\d-\d\d \d\d:\d\d', desc))
        want = {datetime.fromtimestamp(x, ZoneInfo(TOKYO)).strftime('%m-%d %H:%M') for x in (t0, t1)}
        self.assertTrue(stamps, desc)
        self.assertTrue(stamps <= want, f'不是按 {TOKYO} 的钟点：{sorted(stamps)} 不是 {sorted(want)} 的子集\n{desc}')


class EnglishZone(ZoneCase):
    lang = 'en'

    def test_beijing_time(self):
        """约定 4：英文实例，配置写的是 Asia/Shanghai，说 Beijing time。"""
        self.system_zone(tz_env=NY)
        self.boot(SH)
        self.everything_in(SH, NY)

    def test_other_zone_keeps_its_name(self):
        """约定 4：英文实例，别的时区写时区名，不写 Beijing time。"""
        self.system_zone(tz_env=TOKYO)
        self.boot(None)
        self.everything_in(TOKYO, SH)


class ScaffoldZone(ProductThreadsCase):
    """scaffold：新建实例把探测到的系统时区写进配置并告诉用户；已有实例写了 timezone 的配置不动。"""
    def setUp(self):
        super().setUp()
        self.e = Inst(self, cfg_patch=lambda c: c.pop('timezone', None))
        cfg = json.loads((self.e.inst / 'config.json').read_text(encoding='utf-8')); cfg.pop('timezone', None)
        self.config = cfg   # 主人照样子写的一份配置，没写 timezone

    def fresh(self, config):
        """还没生成过的实例目录：只有主人写的 config.json。"""
        d = self.e.base / 'fresh' / uuid.uuid4().hex[:8]; d.mkdir(parents=True)
        (d / 'config.json').write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
        return d

    def scaffold(self, d, tz_env=None, localtime=False):
        """跑一遍 scaffold（新装、升级都走它）。tz_env：这台机器的 TZ 环境变量，None 是没设；localtime 给了就在 bwrap 的私有挂载里
        看到假的 /etc/localtime（None 是没有这个文件）。返回 (退出码, 输出)。"""
        env = dict(self.e.env)
        if tz_env is None: env.pop('TZ', None)
        else: env['TZ'] = tz_env
        cmd = [sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(d), '--no-npm']
        args, note, fd = private_etc(localtime, self.e.base) if localtime is not False else (None, None, None)
        try: r = subprocess.run((args or []) + cmd, capture_output=True, text=True, env=env, timeout=120, pass_fds=(fd,) if fd is not None else ())
        finally:
            if fd is not None: os.close(fd); os.unlink(note)
        return r.returncode, r.stdout + r.stderr

    def config_now(self, d): return json.loads((d / 'config.json').read_text(encoding='utf-8'))

    def test_new_instance_gets_detected_zone_and_is_told(self):
        """约定 3、5：新建实例把探测到的系统时区（TZ 环境变量）写进 config.json 的 timezone，别的键一个不动（上一版本读这份配置照常工作）；
        生成时告诉用户用的是哪个时区、怎么改（改 config.json 的 timezone）。"""
        d = self.fresh(self.config)
        rc, out = self.scaffold(d, tz_env=TOKYO)
        self.assertEqual(rc, 0, out)
        after = self.config_now(d)
        self.assertEqual(after.get('timezone'), TOKYO, out)
        for k, v in self.config.items(): self.assertEqual(after.get(k), v, f'只加不改：{k} 被动了')
        self.assertIn(TOKYO, out); self.assertIn('timezone', out)
        ZoneInfo(after['timezone'])   # 写进去的要是能用的时区名

    @unittest.skipUnless(shutil.which('bwrap'), '机器上没有 bwrap')
    def test_new_instance_detects_zone_from_localtime(self):
        """约定 1、3：TZ 环境变量没设，新建实例按 /etc/localtime 探测（指向纽约）；/etc/localtime 也没有就写 UTC。"""
        if not bwrap_works(): self.skipTest('这台机器上 bwrap 起不了私有挂载')
        for zone, want in ((NY, NY), (None, UTC)):
            with self.subTest(localtime=zone):
                d = self.fresh(self.config)
                rc, out = self.scaffold(d, tz_env=None, localtime=zone)
                if rc and out.lstrip().startswith('bwrap:'): self.skipTest(f'这台机器上 bwrap 挂不出私有的 /etc：{out.strip().splitlines()[0]}')
                self.assertEqual(rc, 0, out)
                self.assertEqual(self.config_now(d).get('timezone'), want, out)
                self.assertIn(want, out); self.assertIn('timezone', out)

    def test_written_timezone_is_left_alone(self):
        """约定 3：配置里写了 timezone（东京）的照旧：这台机器的系统时区是纽约也不改，新装一次、升级一次 config.json 都一个字节不动。"""
        d = self.fresh(dict(self.config, timezone=TOKYO))
        before = (d / 'config.json').read_bytes()
        for step in ('新装', '升级'):
            rc, out = self.scaffold(d, tz_env=NY)
            self.assertEqual(rc, 0, out)
            self.assertEqual((d / 'config.json').read_bytes(), before, step)


class FakeEtcCheck(ProductThreadsCase):
    """夹具自检（不验约定）：进程内的假 /etc/localtime 真的盖得住。盖不住的话上面按 /etc/localtime 的那几条会报误导人的红，所以单列一条。"""

    def test_fake_etc_is_seen_through_python(self):
        """有假文件时按路径读出来是那个时区（软链、内容、/etc/timezone）；说没有就都不存在；不许往这两个路径写；收尾后回到真的。"""
        if not os.path.exists(LOCALTIME): self.skipTest('这台机器上没有真的 /etc/localtime，夹具自检没有可换的')
        real = (builtins.open, io.open, os.stat, os.lstat, os.readlink)
        with FakeEtc(NY):
            self.assertTrue(os.path.islink(LOCALTIME)); self.assertEqual(os.readlink(LOCALTIME), zone_file(NY))
            self.assertEqual(os.path.realpath(LOCALTIME), zone_file(NY)); self.assertEqual(Path(LOCALTIME).resolve(), Path(zone_file(NY)))
            self.assertTrue(stat.S_ISLNK(os.lstat(LOCALTIME).st_mode)); self.assertFalse(stat.S_ISLNK(os.stat(LOCALTIME).st_mode))
            with open(LOCALTIME, 'rb') as f: self.assertEqual(f.read()[:4], b'TZif')
            with open(TIMEZONE_FILE, 'rb') as f: self.assertEqual(f.read().strip(), NY.encode())
            with self.assertRaises(PermissionError): open(TIMEZONE_FILE, 'w')   # 这个假文件本身写得动：拦住的是夹具，拦在打开之前
            with open(TIMEZONE_FILE, 'rb') as f: self.assertEqual(f.read().strip(), NY.encode(), '写进去之前就拦下了，假文件没被截掉')
            with open(os.open(LOCALTIME, os.O_RDONLY), 'rb') as f: self.assertEqual(f.read()[:4], b'TZif')
        with FakeEtc(None):
            for p in (LOCALTIME, TIMEZONE_FILE):
                self.assertFalse(os.path.exists(p)); self.assertFalse(os.path.lexists(p))
                for read in (lambda: open(p, 'rb'), lambda: os.stat(p), lambda: os.open(p, os.O_RDONLY)):
                    with self.assertRaises(FileNotFoundError): read()
            with self.assertRaises(FileNotFoundError): os.readlink(LOCALTIME)
            self.assertEqual(os.path.realpath(LOCALTIME), LOCALTIME)
        self.assertEqual((builtins.open, io.open, os.stat, os.lstat, os.readlink), real, '收尾后换回原来的函数')
        self.assertTrue(os.path.exists(LOCALTIME), '收尾后 /etc/localtime 要回到真的')


if __name__ == '__main__':
    unittest.main()
