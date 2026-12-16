#!/usr/bin/env python3
"""实例时区的唯一入口：配置优先，其次运行机器的系统时区，最后 UTC。

Input:  配置字典（timezone）、环境变量 TZ、/etc/localtime；/etc/localtime 按指向 zoneinfo 的软链接识别，复制出来的文件按内容和 tzdata 比对
Output: IANA 时区名、tzinfo、按实例时区换算/格式化/解析的时间、给主人看的时区名
Pos:    app/ 里所有需要实例时区的代码都走这里；别处不直接 ZoneInfo、不写死 Asia/Shanghai、不用固定 +8 时区
"""
import calendar, hashlib, importlib.util, os, re, sys, time, zoneinfo
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = os.path.dirname(os.path.abspath(__file__))
LOCALTIME = "/etc/localtime"
TZPATH = getattr(zoneinfo, "TZPATH", ("/usr/share/zoneinfo", "/usr/lib/zoneinfo", "/usr/share/lib/zoneinfo", "/etc/zoneinfo"))
UTC = "UTC"
_BEIJING = "Asia/Shanghai"
_ZERO_LINKS = {"Etc/UTC", "Etc/UCT", "Etc/Universal", "Etc/Zulu", "UTC", "UCT", "Universal", "Zulu",
               "Etc/GMT", "Etc/GMT0", "Etc/GMT+0", "Etc/GMT-0", "GMT", "GMT0", "GMT+0", "GMT-0"}
_FIXED_RE = re.compile(r"^Etc/GMT([+-])(\d{1,2})$")
_POS_NAME = r"(?:<[A-Za-z0-9+\-]{3,}>|[A-Za-z]{3,})"
_POS_OFF = r"[+-]?\d{1,3}(?::\d{1,2})?(?::\d{1,2})?"
_POS_RE = re.compile(r"^(" + _POS_NAME + ")(" + _POS_OFF + r")(.*)$")
_POS_REST_RE = re.compile(r"^(" + _POS_NAME + r")?(" + _POS_OFF + r")?(?:,(.*))?$")
_POS_RULE_RE = re.compile(r"^(M\d{1,2}\.\d{1,2}\.[0-6]|J\d{1,3}|\d{1,3})(?:/(" + _POS_OFF + r"))?$")


def _load_i18n():
    """同目录 i18n.py。词表按自己所在目录认实例（读 config.json）：同一个真实文件（设备号+inode）、同一文件状态、在同一个真实目录下，在进程里只执行一次；不同实例各一份；实例换语言仍由调用方逐 key 现取。"""
    path = os.path.join(ROOT, "i18n.py")
    st = os.stat(path)
    key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


i18n = _load_i18n()


def _clean_name(value):
    """TZ 或 localtime 链接里的写法整理成 IANA 名字；认不出的返回空串，由调用方继续往下退。"""
    s = str(value or "").strip()
    if s.startswith(":"): s = s[1:]
    if "zoneinfo/" in s: s = s.split("zoneinfo/", 1)[1]
    parts = s.split("/")
    if not s or s.startswith("/") or s.endswith("/") or any(not p or p == ".." for p in parts): return ""
    return s


def valid_name(name):
    """这个名字本机的 tzdata 能不能加载。"""
    try: ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError): return False
    return True


def system_tzdata_error():
    """本机时区数据不能用的原因；能用返回空串。"""
    try:
        ZoneInfo(UTC)
    except Exception as e:
        return str(e) or type(e).__name__
    return ""


def _zone_file(name):
    """IANA 名字在本机 tzdata 里的文件。"""
    if not name or name.startswith("/") or ".." in name.split("/"): return ""
    for base in TZPATH:
        p = os.path.join(base, name)
        if os.path.isfile(p): return p
    return ""


_CANON_NAMES_CACHE = None
_CONTENT_CANON_CACHE = {}
_NAME_CANON_CACHE = {}


def _canonical_names():
    """zone1970.tab（没有就 zone.tab）里的规范时区名；同名内容时只从这些名字里挑。"""
    global _CANON_NAMES_CACHE
    if _CANON_NAMES_CACHE is not None: return _CANON_NAMES_CACHE
    names = []
    for base in TZPATH:
        for tab in ("zone1970.tab", "zone.tab"):
            p = os.path.join(base, tab)
            try:
                with open(p, encoding="utf-8") as f: lines = f.readlines()
            except FileNotFoundError: continue
            for line in lines:
                if line.startswith("#"): continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 3 and parts[2] and valid_name(parts[2]): names.append(parts[2])
            if names: break
        if names: break
    _CANON_NAMES_CACHE = tuple(dict.fromkeys(names))
    return _CANON_NAMES_CACHE


def _read_file(path, limit=None):
    try:
        with open(path, "rb") as f: return f.read() if limit is None else f.read(limit)
    except FileNotFoundError: return b""


def _canonical_by_content(data):
    """一份 tzdata 文件内容对应的规范名。UTC 单独认成 UTC；表里没有可对照的名字时返回空串。"""
    if not data: return ""
    digest = hashlib.sha256(data).digest()
    if digest in _CONTENT_CANON_CACHE: return _CONTENT_CANON_CACHE[digest]
    found = ""
    for z in ("UTC", "Etc/UTC"):
        p = _zone_file(z)
        if p and _read_file(p) == data: found = UTC; break
    if not found:
        for name in _canonical_names():
            p = _zone_file(name)
            if p and os.path.getsize(p) == len(data) and _read_file(p) == data:
                found = name; break
    _CONTENT_CANON_CACHE[digest] = found
    return found


def canonical_name(name):
    """别名换成 zone1970.tab 的规范名；本来就是规范名、固定偏移的 Etc/GMT±N 或认不出的名字不动。"""
    n = _clean_name(name)
    if not n: return ""
    if n in _ZERO_LINKS: return UTC
    if _FIXED_RE.match(n): return n
    if n in _NAME_CANON_CACHE: return _NAME_CANON_CACHE[n]
    if not valid_name(n): return n
    if n in _canonical_names(): out = n
    else:
        p = _zone_file(n)
        out = _canonical_by_content(_read_file(p)) or n if p else n
    _NAME_CANON_CACHE[n] = out
    return out


def _hms_seconds(text):
    """POSIX 的 [+-]hh[:mm[:ss]] 按字面正负号换成秒。"""
    m = re.fullmatch(r"([+-]?)(\d{1,3})(?::(\d{1,2}))?(?::(\d{1,2}))?", text or "")
    if not m: return None
    sign = -1 if m.group(1) == "-" else 1
    return sign * (int(m.group(2)) * 3600 + int(m.group(3) or 0) * 60 + int(m.group(4) or 0))


def _rule_date(rule, year):
    """POSIX 的 M/J/n 规则换成这一年的日期；规则不合法返回 None。"""
    if rule.startswith("M"):
        m = re.fullmatch(r"M(\d{1,2})\.(\d)\.([0-6])", rule)
        if not m: return None
        month, week, dow = map(int, m.groups())
        if not 1 <= month <= 12 or not 1 <= week <= 5: return None
        target = (dow + 6) % 7   # POSIX 的 0 是周日；Python 的 weekday 周日是 6
        if week == 5:
            last_day = calendar.monthrange(year, month)[1]
            last = date(year, month, last_day)
            return last - timedelta(days=(last.weekday() - target) % 7)
        first = date(year, month, 1)
        day = 1 + (target - first.weekday()) % 7 + (week - 1) * 7
        try: return date(year, month, day)
        except ValueError: return None
    if rule.startswith("J"):
        n = int(rule[1:] or 0)
        if not 1 <= n <= 365: return None
        d = date(year, 1, 1) + timedelta(days=n - 1)
        if calendar.isleap(year) and n >= 60: d += timedelta(days=1)
        return d
    n = int(rule or 0)
    if not 0 <= n <= 365: return None
    return date(year, 1, 1) + timedelta(days=n)


def _rule_utc(rule, year, before_offset):
    """一条 DST 转换规则在某一年的 UTC 时刻；转换前的本地偏移是 before_offset。"""
    m = _POS_RULE_RE.fullmatch(rule or "")
    if not m: return None
    day = _rule_date(m.group(1), year)
    secs = _hms_seconds(m.group(2) or "2")
    if day is None or secs is None: return None
    local = calendar.timegm((day.year, day.month, day.day, 0, 0, 0, 0, 0, 0)) + secs
    return local - before_offset


def _fixed_name_for_offset(seconds):
    """UTC 偏移秒数能写成哪个固定偏移的 IANA 名字；只有整小时的 Etc/GMT±N 有规范文件。"""
    seconds = int(seconds)
    if seconds == 0: return UTC
    if seconds % 3600: return ""
    hours = seconds // 3600
    if not 1 <= abs(hours) <= 14: return ""
    name = "Etc/GMT" + ("-" if hours > 0 else "+") + str(abs(hours))   # Etc/GMT 的正负号和 UTC 偏移相反
    return name if valid_name(name) else ""


def _posix_name(value, now_ts=None):
    """TZ 是 POSIX 规则串时，按当前偏移认成对应的固定偏移 IANA 名；认不出返回空串。"""
    s = str(value or "").strip()
    if s.startswith(":"): s = s[1:]
    m = _POS_RE.fullmatch(s)
    if not m: return ""
    rest = _POS_REST_RE.fullmatch(m.group(3) or "")
    if not rest: return ""
    std_posix = _hms_seconds(m.group(2))
    if std_posix is None: return ""
    std_off = -std_posix   # POSIX 写的是“本地时间加多少到 UTC”，和 UTC 偏移相反
    dst_name, dst_posix, rules = rest.group(1), rest.group(2), rest.group(3)
    offset = std_off
    if dst_name:
        dst_posix = _hms_seconds(dst_posix) if dst_posix else None
        dst_off = -dst_posix if dst_posix is not None else std_off + 3600
        if rules:
            parts = rules.split(",")
            if len(parts) != 2: return ""
            year = datetime.fromtimestamp(now_ts or time.time(), ZoneInfo(UTC)).year
            start = _rule_utc(parts[0], year, std_off)
            end = _rule_utc(parts[1], year, dst_off)
            if start is None or end is None: return ""
            at = now_ts or time.time()
            in_dst = start <= at < end if start < end else at >= start or at < end
            offset = dst_off if in_dst else std_off
    return _fixed_name_for_offset(offset)


def _tz_env_name(value):
    """TZ 环境变量这一项目前认成哪个名字。空串按 POSIX 是 UTC；规范名和别名按 tzdata，规则串按当前偏移。"""
    raw = str(value or "")
    if raw != raw.strip(): return UTC   # libc 不去两端空白：这种 TZ 不是合法设置，机器自己按 UTC 走
    cleaned = _clean_name(raw)
    if cleaned and valid_name(cleaned): return canonical_name(cleaned)
    if not raw.strip(): return UTC
    return _posix_name(raw)


_LOCALTIME_CACHE = {}


def _localtime_copy_name(path, data):
    """/etc/localtime 是复制出来的文件时，按内容在系统 tzdata 里找规范名；找不到返回空串。"""
    try: st = os.stat(path)
    except FileNotFoundError: return ""
    key = (os.path.realpath(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    if key in _LOCALTIME_CACHE: return _LOCALTIME_CACHE[key]
    found = _canonical_by_content(data)
    _LOCALTIME_CACHE[key] = found
    return found


def _localtime_name(path):
    target = os.path.realpath(path)
    name = canonical_name(_clean_name(target))
    if name and valid_name(name): return name
    try:
        with open(path, "rb") as f: data = f.read()
    except FileNotFoundError: return ""
    return _localtime_copy_name(path, data) if data else ""


def system_source(env=None, localtime_path=None):
    """运行机器的系统时区名和是不是兜底：(名字, True 表示 TZ 和 /etc/localtime 都没取到、退回 UTC)。"""
    env = os.environ if env is None else env
    localtime_path = LOCALTIME if localtime_path is None else localtime_path
    if "TZ" in env:
        candidate = _tz_env_name(env.get("TZ", ""))
        if candidate and valid_name(candidate): return candidate, False
    candidate = _localtime_name(localtime_path)
    if candidate and valid_name(candidate): return candidate, False
    return UTC, True


def system_name(env=None, localtime_path=None):
    """运行机器的系统时区名：先看 TZ，再看 /etc/localtime；都取不到用 UTC。"""
    return system_source(env=env, localtime_path=localtime_path)[0]


def config_name(cfg):
    v = (cfg or {}).get("timezone")
    if not isinstance(v, str): return ""
    n = v.strip()
    return canonical_name(n) if n and valid_name(n) else n


def name(cfg=None, env=None, localtime_path=None):
    """实例时区名。配置里写了就按配置（合法性由 scaffold 检查）；没写才探测系统。"""
    return config_name(cfg) or system_name(env=env, localtime_path=localtime_path)


def zone(cfg=None, env=None, localtime_path=None):
    """实例时区的 tzinfo。配置写错时在这里抛出 ZoneInfo 的错误，不静默换成别的时区。"""
    return ZoneInfo(name(cfg, env=env, localtime_path=localtime_path))


def at(ts, cfg=None):
    """Unix 时间戳换成实例时区的 datetime。"""
    return datetime.fromtimestamp(float(ts), zone(cfg))


def now(cfg=None):
    """实例时区里的现在。"""
    return datetime.now(zone(cfg))


def strftime(fmt, cfg=None, ts=None):
    """按实例时区格式化一个时刻；ts 缺省是现在。"""
    return at(time.time() if ts is None else ts, cfg).strftime(fmt)


def parse_naive(text, fmt, cfg=None):
    """没有时区的用户时间按实例时区解释，返回 Unix 时间戳。"""
    return datetime.strptime(text, fmt).replace(tzinfo=zone(cfg)).timestamp()


def parse_system_naive(text, fmt):
    """外部命令已经按运行机器的系统本地时间格式化好的无时区字符串，解析回 epoch 秒。
    只给机器输入用；给人看的时间、定时和实例内生成的时间一律用 parse_naive/epoch/format。"""
    return datetime.strptime(text, fmt).timestamp()


def parse_system_naive_candidates(text, fmt):
    """按运行机器的系统本地时间解析无时区字符串，返回所有可能的 epoch 秒（升序去重）。
    夏令时回拨的那一小时同一个钟面时间有两种解释，两处都给出；别的时刻只有一个。"""
    naive = datetime.strptime(text, fmt)
    z = zone(None)
    try:
        out = sorted({naive.replace(tzinfo=z, fold=0).timestamp(),
                      naive.replace(tzinfo=z, fold=1).timestamp()})
    except (OverflowError, OSError, ValueError):
        return (parse_system_naive(text, fmt),)
    return tuple(out)


def strftime_system(fmt, ts):
    """按运行机器的系统本地时间格式化一个时刻：只给仿外部命令（lark-cli）机器输入的形状用，
    解析那头的 parse_system_naive 也按系统本地时间，两边才合得上。给人看的一律用 strftime。"""
    return time.strftime(fmt, time.localtime(ts))


def _fixed_label(n):
    """固定偏移时区写给主人看的偏移；Etc/GMT 的正负号和 UTC 偏移相反。"""
    m = _FIXED_RE.match(n or "")
    if not m: return ""
    hours = int(m.group(2)) * (1 if m.group(1) == "-" else -1)
    if hours == 0: return "UTC+00:00"
    return "UTC" + ("+" if hours > 0 else "-") + f"{abs(hours):02d}:00"


def label(cfg, lang="zh"):
    """回执里的时区名：Asia/Shanghai 写“北京时间”（英文 Beijing time），POSIX 规则串落成的固定偏移写 UTC±HH:MM，其他写 IANA 名。"""
    n = name(cfg)
    if n == _BEIJING: return i18n.tr(lang, "timezone.beijing")
    return _fixed_label(n) or i18n.tr(lang, "timezone.other", name=n)


__all__ = ["LOCALTIME", "UTC", "system_source", "system_name", "config_name", "canonical_name", "name", "valid_name", "system_tzdata_error", "zone", "at", "now", "strftime", "parse_naive", "parse_system_naive", "parse_system_naive_candidates", "strftime_system", "label"]
