#!/usr/bin/env python3
"""回执展示地基：状态词、实例时区时间、时长、路径短写、详情折叠。

Input:  内部状态值、Unix 时间戳、秒数、路径、行清单；同目录 config.json 的 timezone、language、tasks.root、workdir
Output: 给主人看的纯文本；批准、拒绝类命令的拼法。只读配置，不写文件，不改输入；内部状态值不变
Pos:    各模块共用的纯函数。人可见的状态词在 i18n.py 的 PROTOCOL_ALIASES，时间、时长和折叠写法在 i18n.py 的 TEXT；
        别处不另写一套。fold(lines, limit, more="") 返回行清单，超限时最后一行是统一的“还有 N 行”提示；
        /allow、/deny、/approve、/schedule approve 这类批准、拒绝命令只由 approval_cmd 拼
"""
import hashlib, importlib.util, json, os, re, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))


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


def _load_tz():
    """同目录 tz.py。时区模块按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(ROOT, "tz.py"))
    key = "yb_tz_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(ROOT, "tz.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(ROOT, "tz.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


tz = _load_tz()


def _cfg():
    try:
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError, RecursionError): return {}


def _lang(cfg):
    try: return i18n.language(cfg)
    except (OSError, ValueError): return "zh"



def status_word(kind, status, lang):
    """一类东西的内部状态 -> 这个语言里给主人看的词。认不出的状态不原样外露，统一写“状态未知”。"""
    try: return i18n.label("status_" + str(kind), str(status), lang)
    except KeyError: return i18n.tr(lang, "status.unknown")


def fmt_time(ts, lang, now=None, cfg=None):
    """一个时刻按实例时区写给主人看：过去一小时内写相对时间，其余写今天/明天/昨天或日期。"""
    if not ts: return i18n.tr(lang, "time.none")
    cfg, ts, now = (_cfg() if cfg is None else cfg), float(ts), time.time() if now is None else float(now)
    hm = "%H:%M"
    dt, nd = tz.at(ts, cfg), tz.at(now, cfg)
    delta = now - ts
    if 0 <= delta < 45: return i18n.tr(lang, "time.just_now")
    if 0 <= delta < 3600:
        n = max(1, int(round(delta / 60)))
        return i18n.tr(lang, "time.minute_ago" if n == 1 else "time.minutes_ago", n=n)
    day = (dt.date() - nd.date()).days
    if day == 0: return i18n.tr(lang, "time.today", hm=dt.strftime(hm))
    if day == 1: return i18n.tr(lang, "time.tomorrow", hm=dt.strftime(hm))
    if day == -1: return i18n.tr(lang, "time.yesterday", hm=dt.strftime(hm))
    return dt.strftime("%m-%d %H:%M" if dt.year == nd.year else "%Y-%m-%d %H:%M")


def _unit(lang, unit, n):
    plural = "" if n == 1 else "s"
    return i18n.tr(lang, "duration." + unit + plural, n=n)


def fmt_duration(seconds, lang):
    """一段时长写给主人看：最多两个单位。两小时以上按 5 分钟取整；取整过就写“约”。"""
    try: sec = max(0, float(seconds))
    except (TypeError, ValueError): sec = 0
    minutes, approx = int(sec // 60), False
    if minutes < 1: return i18n.tr(lang, "duration.under_minute")
    original = minutes
    if minutes >= 120:
        rounded = int(round(minutes / 5.0) * 5)
        approx, minutes = rounded != minutes, rounded
    if original < 1440 or minutes < 1440:
        d, h, m = 0, minutes // 60, minutes % 60
    else:
        d, h, m = minutes // 1440, minutes // 60 % 24, minutes % 60
    parts = []
    if d: parts.append(_unit(lang, "day", d))
    if h: parts.append(_unit(lang, "hour", h))
    if m and len(parts) < 2: parts.append(_unit(lang, "minute", m))
    text = " ".join(parts[:2])
    return i18n.tr(lang, "duration.about", text=text) if approx else text


def short_path(path):
    """实例目录、任务工作树、配置的工作目录和服务用户的家目录写成主人看得懂的短写；其他路径原样返回。"""
    raw = str(path or "")
    if not raw or not raw.startswith(("/", "~")): return raw
    cfg = _cfg(); lang = _lang(cfg)
    p = os.path.realpath(os.path.expanduser(raw))
    home = os.path.realpath(os.path.expanduser("~"))
    tasks_cfg = cfg.get("tasks") if isinstance(cfg.get("tasks"), dict) else {}
    slug = cfg.get("service_name") or "fcb-" + os.path.basename(ROOT)
    workdir = os.path.realpath(os.path.expanduser(cfg.get("workdir") or "~"))
    rows = [
        (os.path.realpath(os.path.expanduser(os.path.join(tasks_cfg.get("root") or "~/work/.bot-tasks", slug))), i18n.tr(lang, "path.worktree")),
        (os.path.realpath(ROOT), i18n.tr(lang, "path.instance")),
    ] + ([(workdir, i18n.tr(lang, "path.workdir"))] if workdir != home else [])
    rows = sorted(((r, label) for r, label in rows if r and r != os.sep), key=lambda x: len(x[0]), reverse=True)
    for root, label in rows:
        if p == root or p.startswith(root.rstrip(os.sep) + os.sep):
            rel = os.path.relpath(p, root)
            return f"<{label}>" if rel == "." else f"<{label}>/{rel}"
    if p == home: return "~"
    if p.startswith(home.rstrip(os.sep) + os.sep): return "~/" + os.path.relpath(p, home)
    m = re.match(r"^/home/[^/]+(?:/(.*))?$", p)
    if m:
        label = i18n.tr(lang, "path.other_home")
        return f"<{label}>" + (("/" + m.group(1)) if m.group(1) else "")
    return p


def fold(lines, limit, more=""):
    """长清单只留前 limit 行；超限时末尾加统一的“还有 N 行”。more 是看完整内容的命令（可省）。"""
    rows = str(lines).splitlines() if isinstance(lines, str) else [str(x) for x in lines]
    try: limit = max(0, int(limit))
    except (TypeError, ValueError): limit = len(rows)
    if len(rows) <= limit: return rows
    lang = _lang(_cfg())
    hidden = len(rows) - limit
    key = "fold.more_cmd" if more else "fold.more"
    return rows[:limit] + [i18n.tr(lang, key, n=hidden, cmd=more) if more else i18n.tr(lang, key, n=hidden)]


def approval_cmd(verb, ref="", agent=False):
    """批准、拒绝类命令的唯一拼法。给人看的文案要用它拼，不各自手写。"""
    if verb in ("allow", "always", "deny", "approve", "reject"):
        return "/" + verb + ((" " + str(ref)) if ref else "")
    if verb == "schedule-approve" and ref:
        return f"tasks.py sched --do approve --ref {ref}" if agent else f"/schedule approve {ref}"
    raise ValueError("unknown approval command")


__all__ = ["status_word", "fmt_time", "fmt_duration", "short_path", "fold", "approval_cmd"]
