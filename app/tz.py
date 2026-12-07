#!/usr/bin/env python3
"""实例时区的唯一入口：配置优先，其次运行机器的系统时区，最后 UTC。

Input:  配置字典（timezone）、环境变量 TZ、/etc/localtime；/etc/localtime 按指向 zoneinfo 的软链接识别，复制出来的文件按内容和 tzdata 比对
Output: IANA 时区名、tzinfo、按实例时区换算/格式化/解析的时间、给主人看的时区名
Pos:    app/ 里所有需要实例时区的代码都走这里；别处不直接 ZoneInfo、不写死 Asia/Shanghai、不用固定 +8 时区
"""
import hashlib, importlib.util, os, time, zoneinfo
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = os.path.dirname(os.path.abspath(__file__))
LOCALTIME = "/etc/localtime"
TZPATH = getattr(zoneinfo, "TZPATH", ("/usr/share/zoneinfo", "/usr/lib/zoneinfo", "/usr/share/lib/zoneinfo", "/etc/zoneinfo"))
UTC = "UTC"
_BEIJING = "Asia/Shanghai"


def _load_i18n():
    name = "fcb_tz_i18n_" + hashlib.sha256(ROOT.encode()).hexdigest()[:12]
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "i18n.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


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


_LOCALTIME_CACHE = {}


def _localtime_copy_name(path, data):
    """/etc/localtime 是复制出来的文件时，按内容在系统 tzdata 里找同名文件；找不到返回空串。"""
    try: st = os.stat(path)
    except OSError: return ""
    key = (os.path.realpath(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    if key in _LOCALTIME_CACHE: return _LOCALTIME_CACHE[key]
    digest = hashlib.sha256(data).digest()
    found = ""
    for base in TZPATH:
        if not os.path.isdir(base): continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in ("posix", "right")]   # 这两份是同 zone 的变体，名字不是给用户/配置用的规范名
            for fn in files:
                rel = os.path.relpath(os.path.join(root, fn), base)
                name = _clean_name(rel)
                if not name or not valid_name(name): continue
                p = os.path.join(root, fn)
                try:
                    if os.path.getsize(p) != len(data): continue
                    with open(p, "rb") as f: same = hashlib.sha256(f.read()).digest() == digest
                except OSError: continue
                if same: found = name; break
            if found: break
        if found: break
    _LOCALTIME_CACHE[key] = found
    return found


def _localtime_name(path):
    try: target = os.path.realpath(path)
    except OSError: return ""
    name = _clean_name(target)
    if name: return name
    try:
        with open(path, "rb") as f: data = f.read()
    except OSError: return ""
    return _localtime_copy_name(path, data) if data else ""


def system_source(env=None, localtime_path=None):
    """运行机器的系统时区名和是不是兜底：(名字, True 表示 TZ 和 /etc/localtime 都没取到、退回 UTC)。"""
    env = os.environ if env is None else env
    localtime_path = LOCALTIME if localtime_path is None else localtime_path
    for candidate in (_clean_name(env.get("TZ", "")), _localtime_name(localtime_path)):
        if candidate and valid_name(candidate): return candidate, False
    return UTC, True


def system_name(env=None, localtime_path=None):
    """运行机器的系统时区名：先看 TZ，再看 /etc/localtime；都取不到用 UTC。"""
    return system_source(env=env, localtime_path=localtime_path)[0]


def config_name(cfg):
    v = (cfg or {}).get("timezone")
    return v.strip() if isinstance(v, str) else ""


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


def label(cfg, lang="zh"):
    """回执里的时区名：Asia/Shanghai 写“北京时间”（英文 Beijing time），其他写 IANA 名。"""
    n = name(cfg)
    return i18n.tr(lang, "timezone.beijing") if n == _BEIJING else i18n.tr(lang, "timezone.other", name=n)


__all__ = ["LOCALTIME", "UTC", "system_source", "system_name", "config_name", "name", "valid_name", "zone", "at", "now", "strftime", "parse_naive", "label"]
