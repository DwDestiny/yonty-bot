#!/usr/bin/env python3
"""服务异常诊断：按日期和类型归类 logs/bridge.log（含轮转文件）里的 ERROR/CRITICAL 和 Traceback。

Input:  实例目录下的 logs/bridge.log*、VERSION/yonty-bot.json（当前版本）；tk 是 tasks.py 放进来的原模块全局名字
Output: diag_errors_text(days=7, detail=None, versions=False) 的诊断文字：每类一行、只写有的日期，最多 15 类，--versions 才列全部版本和启动时间，--detail 才给最近一条原文（脱敏）
Pos:    tasks.py 拆出来的诊断块（tasks_diag.py）。只读日志，不改状态；全局名字都经 tk. 现取
"""

import gzip, os, re

tk: object   # tasks.py 加载本模块前放进来

__all__ = ["diag_errors_text"]

_GAP_S = 86400   # 夜里几小时没人说话是常态，不提；整天没有一行日志才像是丢了
_MAX_DAY = 60
_MAX_CLASSES = 15
_DETAIL_LINES = 200
_LEVEL_RE = re.compile(r"(DEBUG|INFO|WARNING|ERROR|CRITICAL)\b\s?(.*)$")
_FRAME_RE = re.compile(r'^\s*File "([^"]+)", line \d+, in ([^\s]+)')
_ETYPE_RE = re.compile(r"^([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*)(?::.*)?$")
_RELEASES_RE = re.compile(r"(?:^|/)releases/[^/]+/")
_STDLIB_RE = re.compile(r"/lib(?:64)?/python\d+(?:\.\d+)?/")


def _line_parts(line):
    """一行日志的 (时间戳, 级别, 正文)；不是带时间戳的日志头返回 None。"""
    s = line.rstrip("\r\n")
    if len(s) < 20 or s[4:5] != "-" or s[7:8] != "-" or s[10:11] != " " or s[13:14] != ":" or s[16:17] != ":":
        return None
    if not (s[0:4].isdigit() and s[5:7].isdigit() and s[8:10].isdigit() and s[11:13].isdigit() and s[14:16].isdigit() and s[17:19].isdigit()):
        return None
    ts = s[:19]
    rest = s[19:]
    if rest[:1] in (",", "."):
        i = 1
        while i < len(rest) and rest[i].isdigit(): i += 1
        rest = rest[i:]
    rest = rest.lstrip()
    m = _LEVEL_RE.match(rest)
    if m: return ts, m.group(1), m.group(2)
    return ts, "", rest


def _open_lines(path):
    """打开一个日志文件（.gz 也认）按行读。返回 (句柄, 错误说明)；打不开时句柄 None。"""
    try:
        if str(path).endswith(".gz"):
            return gzip.open(path, "rt", encoding="utf-8", errors="replace"), ""
        return open(path, encoding="utf-8", errors="replace"), ""
    except OSError as e:
        return None, str(e) or type(e).__name__


def _line_ts(line):
    """一行日志的时间戳（YYYY-MM-DD HH:MM:SS）；没有合法时间戳返回 ""。"""
    if len(line) < 19 or line[4:5] != "-" or line[7:8] != "-" or line[10:11] != " " or line[13:14] != ":" or line[16:17] != ":":
        return ""
    if not (line[0:4].isdigit() and line[5:7].isdigit() and line[8:10].isdigit() and line[11:13].isdigit() and line[14:16].isdigit() and line[17:19].isdigit()):
        return ""
    return line[:19]


def _reverse_has_older(path, cutoff):
    """从文件尾部往前找，是否有时间戳早于 cutoff 的日志行。返回 (有没有, 错误说明)。"""
    if str(path).endswith(".gz"):
        f, err = _open_lines(path)
        if f is None: return False, err
        found = False
        try:
            with f:
                for line in f:   # gz 按行流着读，不整份解压进内存
                    ts = _line_ts(line)
                    if ts and ts < cutoff: found = True; break
        except (OSError, EOFError) as e:
            return False, str(e) or type(e).__name__
        return found, ""
    found, err = False, ""
    try:
        with open(path, "rb") as f:
            pos = os.path.getsize(path)
            rem = b""
            while pos > 0:
                n = min(65536, pos)
                pos -= n
                f.seek(pos)
                data = f.read(n) + rem
                segs = data.split(b"\n")
                rem = segs[0]
                for raw in reversed(segs[1:]):
                    ts = _line_ts(raw.decode("utf-8", errors="replace"))
                    if ts and ts < cutoff: found = True; break
                if found: break
        if not found:
            ts = _line_ts(rem.decode("utf-8", errors="replace"))
            if ts and ts < cutoff: found = True
    except OSError as e:
        err = str(e) or type(e).__name__
    return found, err


def _rot_files(logdir):
    """日志文件，新的在前：[bridge.log, bridge.log.1, bridge.log.2, ...]，也收 .gz 和其他数字/时间后缀；读不了的也列出来由调用处报。"""
    try: names = os.listdir(logdir)
    except OSError as e: return [], str(e) or type(e).__name__
    cand = []
    for name in names:
        if name == "bridge.log":
            cand.append((0, 0, name))
        elif name.startswith("bridge.log."):
            suf = name[len("bridge.log."):]
            if suf.endswith(".gz"): suf = suf[:-3]
            if suf.isdigit(): cand.append((1, int(suf), name))
            else: cand.append((2, 0, name))
    cand.sort(key=lambda x: (x[0], x[1], -len(x[2])))
    out = [os.path.join(logdir, x[2]) for x in cand]
    # 数字轮转缺号（如只有 .1 和 .3）算中间断了，调用方会报出来
    nums = sorted(x[1] for x in cand if x[0] == 1)
    gap = ""
    if nums:
        for i in range(1, max(nums) + 1):
            if i not in nums: gap = str(i); break
    return out, gap


def _first_last_ts(files):
    """所有可读日志文件最早一行和最新一行的时间：返回 (first, last, notes)。大文件只读头尾，不整份进内存。"""
    first = last = ""
    notes = []
    for path in files:
        if str(path).endswith(".gz"):
            f, err = _open_lines(path)
            if f is None:
                notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
                continue
            try:
                with f:
                    for line in f:   # gz 按行流着读，只记最早和最晚的时间戳
                        ts = _line_ts(line)
                        if ts:
                            if not first or ts < first: first = ts
                            if not last or ts > last: last = ts
            except (OSError, EOFError):
                notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
            continue
        f, err = _open_lines(path)
        if f is None:
            notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
            continue
        try:
            for line in f:
                part = _line_parts(line)
                if part and part[0]:
                    if not first or part[0] < first: first = part[0]
                    break
        finally:
            f.close()
        found, lerr = _last_ts_plain(path)
        if lerr:
            notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
        elif found and (not last or found > last):
            last = found
    return first, last, notes


def _last_ts_plain(path):
    """普通文本日志最后一条带时间戳的行的时间；大文件从尾部往前读块。返回 (时间, 错误说明)。"""
    data, err = b"", ""
    try:
        with open(path, "rb") as f:
            pos = os.path.getsize(path)
            while pos > 0:
                n = min(65536, pos)
                pos -= n
                f.seek(pos)
                data = f.read(n) + data
                segs = data.split(b"\n")
                data = segs[0]
                for raw in reversed(segs[1:]):
                    ts = _line_ts(raw.decode("utf-8", errors="replace"))
                    if ts: return ts, ""
        return _line_ts(data.decode("utf-8", errors="replace")), ""
    except OSError as e:
        err = str(e) or type(e).__name__
    return "", err


def _version():
    """当前版本：实例的 yonty-bot.json，缺了看 VERSION 文件。"""
    raw = tk._file_text(os.path.join(tk.ROOT, "yonty-bot.json"))
    m = re.search(r'"version"\s*:\s*"([^"]+)"', raw or "")
    if m: return m.group(1)
    raw = tk._file_text(os.path.join(tk.ROOT, "VERSION")).strip()
    if raw: return raw
    return tk._file_text(os.path.join(os.path.dirname(tk.ROOT), "VERSION")).strip()


_PRODUCT_CACHE = {}


def _path_variants(path):
    """路径本身和解析软链后的真实路径（两种写法都认）。相对/伪路径原样。"""
    p = str(path or "").replace("\\", "/")
    if not p: return ()
    if p.startswith("<"): return (p,)
    try: rp = os.path.realpath(p).replace("\\", "/")
    except OSError: rp = p
    return (p, rp) if rp != p else (p,)


def _is_product(path):
    """这个栈帧的文件是不是本产品代码：按路径认，在实例目录或 releases/<版本>/ 下才算（软链按真实路径认）。"""
    p = str(path or "").replace("\\", "/")
    hit = _PRODUCT_CACHE.get(p)
    if hit is not None: return hit
    roots = []
    for root in (tk.ROOT,):
        for r in _path_variants(root):
            r = r.rstrip("/")
            if r and r not in roots: roots.append(r)
    ok = False
    for cand in _path_variants(p):
        for r in roots:
            if cand == r or cand.startswith(r + "/"): ok = True; break
        if ok or _RELEASES_RE.search(cand): ok = True; break
    _PRODUCT_CACHE[p] = ok
    return ok


def _is_sys_path(path):
    """标准库或 site-packages 里的文件（用来在认不出产品帧时跳过它们）。"""
    p = str(path or "").replace("\\", "/").lower()
    return "/site-packages/" in p or "/dist-packages/" in p or bool(_STDLIB_RE.search(p))


def _loc_name(path):
    """归类位置里显示的文件名；包的 __init__.py 带上一级目录（channels/__init__.py）。"""
    p = str(path or "").replace("\\", "/").rstrip("/")
    base = p.rsplit("/", 1)[-1]
    if base == "__init__.py":
        parts = p.split("/")
        if len(parts) >= 2 and parts[-2]: return parts[-2] + "/" + base
    return base


def _trace_key(block):
    """一个 ERROR/CRITICAL 记录块的归类键：有 traceback 用 异常类型 @ 本产品最后一个位置；没有按日志文字抹平。"""
    lines = [x.rstrip("\r\n") for x in block]
    first = _line_parts(lines[0]) if lines else None
    msg = first[2] if first else (lines[0] if lines else "")
    has_tb = any("Traceback (most recent call last):" in x for x in lines)
    if not has_tb:
        return _norm_text(msg), False
    loc = ""
    fallback = ""
    last = ""
    etype = ""
    for line in lines:
        fm = _FRAME_RE.match(line)
        if fm:
            path, func = fm.group(1), fm.group(2)
            last = _loc_name(path) + ":" + func
            if _is_product(path): loc = last
            elif not _is_sys_path(path): fallback = last
            continue
        if not line or line[0].isspace(): continue
        if line.startswith("Traceback (") or line.startswith("During handling ") or line.startswith("The above exception"): continue
        em = _ETYPE_RE.match(line)
        if em: etype = em.group(1)
    if not etype: etype = "Traceback"
    loc = loc or fallback or last or "?:?"
    return etype + " @ " + loc, True


_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?")
# 哈希、UUID 的边界只看英文字母数字下划线（和下面两条同一口径）：\b 把汉字也算单词字符，“负责人是abc12345已处理”就认不出，字母留在归类键里、换了个哈希就分成两类
_UUID_RE = re.compile(r"(?<![A-Za-z0-9_])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Za-z0-9_])")
_HASH_RE = re.compile(r"(?<![A-Za-z0-9_])0x[0-9a-fA-F]+(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])[0-9a-fA-F]{8,}(?![A-Za-z0-9_])")
_SESSION_RE = re.compile(r"(?<![A-Za-z0-9_])(?:wx:|fake:)?(?:p2p|grp|amb|proj):[^\s'\"，。；;,)）\]\}]+")
_ID_RE = re.compile(r"(?<![A-Za-z0-9_])(?:ou|oc|om|on)_[A-Za-z0-9][A-Za-z0-9_\-]*")
_DIGITS_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")
_COLON_RE = re.compile(r"[:：]")
_SCRUB = []


def _scrub_mod():
    """本实例的 scrub 模块只按路径加载一次（每个错误都重新加载太慢）。"""
    if not _SCRUB:
        _SCRUB.append(tk._mod("scrub"))
    return _SCRUB[0]


def _norm_text(msg):
    """没有 Traceback 的日志文字：编号、哈希、时间、群号和用户号、会话键抹平成稳定归类键；冒号后的外部报错原文只留前 60 个字。"""
    s = str(msg or "")
    s = _TIME_RE.sub("<time>", s)
    s = _UUID_RE.sub("<hash>", s)
    s = _HASH_RE.sub("<hash>", s)
    # 会话键整段换成一个占位：同一个错误换了群、用户或项目仍归成一类（在 scrub 和数字抹平之前做）
    session_ph = tk.i18n.tr(tk.LANG, "diag.errors.session_ph")
    s = _SESSION_RE.sub(lambda _m: session_ph, s)
    # 群号、用户号这类整个抹掉（在 scrub 和数字抹平之前做，不能只抹里面的数字）
    id_ph = tk.i18n.tr(tk.LANG, "scrub.id_ph")
    s = _ID_RE.sub(lambda _m: id_ph, s)
    scrub = _scrub_mod()
    s = scrub.scrub(s, tk.LANG, instance=tk.ROOT, home=os.path.expanduser("~"))
    for lang in ("zh", "en"):
        s = s.replace(tk.i18n.tr(lang, "scrub.home_ph"), "~")
    s = _DIGITS_RE.sub("<n>", s)
    s = _WS_RE.sub(" ", s).strip()
    s = s.replace("|", "/")
    m = _COLON_RE.search(s)
    if m:
        head, rest = s[:m.end()], s[m.end():]
        body = rest.strip()
        if len(body) > 60:
            lead = rest[:len(rest) - len(rest.lstrip())]
            s = head + lead + body[:60] + tk.tr("diag.errors.ellipsis")
    return s[:180] or "<empty>"


# 路径边界只看英文字母数字下划线：\w 把汉字也算进去，路径紧挨汉字时认不出还会把汉字吞掉
_WB = r"A-Za-z0-9_.\-~@+%"   # 边界用；路径里的一段照旧认中文用户名
_HOME_PREFIX_RE = re.compile(r"(?<![" + _WB + r"/])(?:(?:/home|/Users)/[\w.\-~@+%]+|/root|/tmp/[\w.\-~@+%]+|/tmp)(?![" + _WB + r"])")
_EDGE_POS_RE = re.compile(r"(?<![" + _WB + r"/])")
_REL_SLASH_RE = re.compile(r"(?<=/)releases/[^/\s\"'<>]+(?=/)")
_REL_BARE_RE = re.compile(r"(?<![" + _WB + r"/])releases/[^/\s\"'<>]+(?=/)")
_PLACEHOLDER_END = r"(?![" + _WB + r"])"


def _replace_prefix(text, prefix, ph):
    """把一段路径前缀换成记号，后面的相对路径和文件名留着；前缀后面必须不是路径段里的字符。"""
    p = str(prefix or "").replace("\\", "/").rstrip("/")
    if not p: return text
    return re.sub(r"(?<![" + _WB + r"])" + re.escape(p) + _PLACEHOLDER_END, lambda _m: ph, text)


def _replace_product_prefix(text, ph):
    """每行从第一个路径边界起，到 releases/<版本> 为止换成记号。逐行往前找，不用一条带 .*? 的正则：那样一行 5 万字的 a=a=a= 每个位置都要扫到行尾，要好几秒。"""
    out = []
    for line in text.split("\n"):
        p, parts, slash = 0, [], True   # slash：后面还可能有“/releases/…”，找过一次没有就不再找
        while line.find("releases/", p) >= 0:
            i = _EDGE_POS_RE.search(line, p)
            if not i: break
            i = i.start(); m = _REL_SLASH_RE.search(line, i + 1) if slash else None
            if not m:
                slash = False
                m = _REL_BARE_RE.search(line, i)
                if not m: break
                i = m.start()
            parts += [line[p:i], ph]; p = m.end()
        out.append("".join(parts) + line[p:])
    return "\n".join(out)


def _scrubbed_detail(lines):
    text = "\n".join(str(x).rstrip("\r\n") for x in lines)
    inst_ph = tk.i18n.tr(tk.LANG, "scrub.instance_ph")
    src_ph = tk.i18n.tr(tk.LANG, "scrub.source_ph")
    home_ph = tk.i18n.tr(tk.LANG, "scrub.home_ph")
    # 实例目录、家目录、产品源码目录只换前缀，后续相对路径和文件名留着（整条换成 ~ 就看不出是哪个文件）
    for root in (tk.ROOT, os.path.realpath(tk.ROOT)):
        text = _replace_prefix(text, root, inst_ph)
    text = _replace_product_prefix(text, src_ph)
    home = os.path.expanduser("~").replace("\\", "/").rstrip("/")
    if home and home != "/":
        text = _replace_prefix(text, home, home_ph)
    text = _HOME_PREFIX_RE.sub(lambda _m: home_ph, text)
    scrub = _scrub_mod()
    text = scrub.scrub(text, tk.LANG, instance=None, home=os.path.expanduser("~"))
    for lang in ("zh", "en"):
        text = text.replace(tk.i18n.tr(lang, "scrub.home_ph"), "~")
    return text


def _epoch_candidates(ts, cache):
    """日志时间戳（系统本地时间）所有可能的 epoch：平常一个，夏令时回拨那一小时两个；同一天没切换时按零点加秒数。"""
    key = "c" + ts
    v = cache.get(key)
    if v is not None: return v
    d = ts[:10]
    info = cache.get(d)
    if info is None:
        base = tk.tz.parse_system_naive(d + " 00:00:00", "%Y-%m-%d %H:%M:%S")
        same = tk.tz.parse_system_naive(d + " 23:59:59", "%Y-%m-%d %H:%M:%S") == base + 86399
        info = (base, same)
        cache[d] = info
    base, same = info
    hh, mm, ss = int(ts[11:13]), int(ts[14:16]), int(ts[17:19])
    if same and hh <= 23 and mm <= 59 and ss <= 59:
        v = (base + hh * 3600 + mm * 60 + ss,)
    else:
        v = tk.tz.parse_system_naive_candidates(ts, "%Y-%m-%d %H:%M:%S")
    cache[key] = v
    return v


def _date_list(start_ts, end_ts):
    out = []
    t = start_ts
    while t <= end_ts and len(out) < _MAX_DAY + 1:
        d = tk.tz.strftime_system("%Y-%m-%d", t)
        if not out or out[-1] != d: out.append(d)
        t += 86400
    return out


def _parse_args(days, detail):
    ds = str(days).strip()
    if not re.fullmatch(r"-?\d+", ds): return None, None, tk.tr("diag.errors.bad_days")
    days = int(ds)
    if days < 1 or days > _MAX_DAY: return None, None, tk.tr("diag.errors.bad_days")
    if detail is not None and str(detail) != "":
        dd = str(detail).strip()
        if not re.fullmatch(r"-?\d+", dd): return days, None, tk.tr("diag.errors.bad_detail")
        detail = int(dd)   # 0、负数、超过类数在归类后连同类数一起说清
    else: detail = None
    return days, detail, ""


def _startup_of(ts, level, msg):
    """一行日志是不是服务启动记录：是就返回 (时间, 版本)，不是返回 None。"""
    if level not in ("INFO", "WARNING") or "bridge started:" not in msg:
        return None
    sm = re.search(r"bridge started:.*?\bv([^\s()（）]+)", msg)   # 只取版本号本身：后面可能跟 builds 标签（含全角括号）或英文单复数
    return (ts, sm.group(1)) if sm else None


def _latest_startup_plain(path, now_s):
    """普通文本日志最后一次启动记录 (时间, 版本)；从尾部往前按块找。返回 (记录或 None, 错误说明)。"""
    data = b""
    try:
        with open(path, "rb") as f:
            pos = os.path.getsize(path)
            while pos > 0:
                n = min(65536, pos)
                pos -= n
                f.seek(pos)
                data = f.read(n) + data
                segs = data.split(b"\n")
                data = segs[0]
                for raw in reversed(segs[1:]):
                    line = raw.decode("utf-8", errors="replace")
                    if "bridge started:" not in line:
                        continue
                    part = _line_parts(line)
                    if not part or part[0] > now_s:
                        continue
                    st = _startup_of(part[0], part[1], part[2])
                    if st:
                        return st, ""
        line = data.decode("utf-8", errors="replace")
        if "bridge started:" in line:
            part = _line_parts(line)
            if part and part[0] <= now_s:
                st = _startup_of(part[0], part[1], part[2])
                if st:
                    return st, ""
        return None, ""
    except OSError as e:
        return None, str(e) or type(e).__name__


def _latest_startup_any(files, now_s):
    """所有可读日志里最近一次启动 (时间, 版本)；找不到返回 (None, 错误说明)。日志文件按新的在前。"""
    first_err = ""
    for path in files:
        if str(path).endswith(".gz"):
            f, err = _open_lines(path)
            if f is None:
                first_err = first_err or tk.tr("diag.errors.note.unreadable", name=os.path.basename(path))
                continue
            starts = []
            err = ""
            try:
                with f:   # gz 按行流着读，记最后一条启动记录
                    for line in f:
                        if "bridge started:" not in line:
                            continue
                        part = _line_parts(line)
                        if not part or part[0] > now_s:
                            continue
                        got = _startup_of(part[0], part[1], part[2])
                        if got:
                            starts.append(got)
            except (OSError, EOFError) as e:
                err = str(e) or type(e).__name__
            if err:
                first_err = first_err or tk.tr("diag.errors.note.unreadable", name=os.path.basename(path))
                continue
            if starts:
                return starts[-1], ""
            continue
        st, err = _latest_startup_plain(path, now_s)
        if err:
            first_err = first_err or tk.tr("diag.errors.note.unreadable", name=os.path.basename(path))
            continue
        if st:
            return st, ""
    return None, first_err


def _short_dt(ts, cross_year):
    """日志时间戳按展示写法：平时只写到分钟，窗口跨年才带年份。"""
    return ts[:16] if cross_year else ts[5:16]


def _short_date(d, cross_year):
    return d if cross_year else d[5:]


def _display_key(row):
    """归类键换成给人看的写法。"""
    key = row["key"]
    if row.get("is_tb") and " @ " in key:
        etype, loc = key.split(" @ ", 1)
        if ":" in loc:
            f, fn = loc.rsplit(":", 1)
            return tk.tr("diag.errors.key_tb", etype=etype, file=f, func=fn)
    return key


def _dates_text(row, cross_year):
    """一类里出现的日期：只写有的日期，只有一个就只写日期；多个各带次数，超过 5 个只写最近 5 个，前面写另有几天。"""
    ds = sorted(row["counts"])
    if len(ds) == 1:
        return _short_date(ds[0], cross_year)
    parts = []
    if len(ds) > 5:
        parts.append(tk.tr("diag.errors.more_days", n=len(ds) - 5))
        ds = ds[-5:]
    parts += [tk.tr("diag.errors.date_item", d=_short_date(d, cross_year), n=row["counts"][d]) for d in ds]
    return tk.tr("diag.errors.dates_sep").join(parts)


def diag_errors_text(days=7, detail=None, versions=False):
    """按日期和类型归类服务日志里的异常。返回给人看的文字；日志缺失/读不了/时间戳不连续会明说。"""
    days, detail, bad = _parse_args(days, detail)
    if bad: return bad
    now = tk.time.time()
    start_ts = now - days * 86400
    now_s = tk.tz.strftime_system("%Y-%m-%d %H:%M:%S", now)
    start_s = tk.tz.strftime_system("%Y-%m-%d %H:%M:%S", start_ts)
    cross_year = start_s[:4] != now_s[:4]
    logdir = os.path.join(tk.ROOT, "logs")
    files, gap = _rot_files(logdir)
    notes = []
    if not files: notes.append(tk.tr("diag.errors.note.missing"))
    elif gap: notes.append(tk.tr("diag.errors.note.rotated_gap", n=gap))
    readable = []
    for path in files:
        f, err = _open_lines(path)
        if f is None:
            notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
            continue
        f.close(); readable.append(path)
    if not files or not readable:
        if detail is not None and detail < 1:
            return tk.tr("diag.errors.detail_missing", n=detail, classes=0)
        if files: notes.append(tk.tr("diag.errors.note.missing"))
        first = last = ""
    else:
        first, last, fnotes = _first_last_ts(readable)
        notes += fnotes
    # 从最新的日志往前找窗口起点：碰到早于窗口的日志行就停，不看更旧的轮转文件
    selected = []
    if first and first >= start_s:
        selected = list(readable)   # 最早一行都在窗口里，不用再逐份倒着找
    else:
        for path in readable:
            older, err = _reverse_has_older(path, start_s)
            if err: notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
            selected.append(path)
            if older: break
    selected.reverse()
    classes = {}
    startups = []
    pre_startups = []
    lines_seen = 0
    prev_ts = last_ts = None
    epoch_cache = {}
    broken = []
    cur = None
    started = False

    def flush():
        nonlocal cur
        if not cur: return
        ts, level, msg, block = cur
        if level in ("ERROR", "CRITICAL"):
            key, is_tb = _trace_key(block)
            row = classes.get(key)
            if row is None:
                row = {"key": key, "is_tb": is_tb, "counts": {}, "times": [], "first": ts, "last": ts, "last_ver": "", "last_block": list(block[:_DETAIL_LINES]), "last_ts": ts}
                classes[key] = row
            d = ts[:10]
            row["counts"][d] = row["counts"].get(d, 0) + 1
            if ts < row["first"]: row["first"] = ts
            if ts >= row["last"]:
                row["last"] = ts; row["last_block"] = list(block[:_DETAIL_LINES]); row["last_ts"] = ts
            row["times"].append(ts)
        cur = None

    for path in selected:
        f, err = _open_lines(path)
        if f is None:
            notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
            continue
        try:
            for line in f:
                part = _line_parts(line)
                if part:
                    ts, level, msg = part
                    if ts <= now_s and (last_ts is None or ts > last_ts): last_ts = ts   # 窗口以前的也算：整个窗口一行都没有时更要说
                    if ts < start_s or ts > now_s:
                        if ts < start_s:
                            st = _startup_of(ts, level, msg)
                            if st: pre_startups.append(st)
                        flush(); started = False; prev_ts = None; continue
                    started = True
                    lines_seen += 1
                    if prev_ts is not None:
                        prev_cands = _epoch_candidates(prev_ts, epoch_cache)
                        cur_cands = _epoch_candidates(ts, epoch_cache)
                        if not any(0 <= cur - prev <= _GAP_S for prev in prev_cands for cur in cur_cands):
                            broken.append((prev_ts, ts))
                    prev_ts = ts
                    flush()
                    cur = [ts, level, msg, [line]]
                    st = _startup_of(ts, level, msg)
                    if st:
                        startups.append(st)
                elif started:
                    lines_seen += 1
                    if cur is not None and len(cur[3]) < _DETAIL_LINES: cur[3].append(line)
            flush()
        except OSError as e:
            notes.append(tk.tr("diag.errors.note.unreadable", name=os.path.basename(path)))
        finally:
            f.close()
    for a, b in broken[:3]:
        notes.append(tk.tr("diag.errors.note.gap", a=a, b=b))
    # 最后一行到现在也算一段：服务停了就是这样。夏令时回拨那一小时有两种解释，取隔得最短的：确定满一天才说
    if last_ts and _epoch_candidates(now_s, epoch_cache)[0] - _epoch_candidates(last_ts, epoch_cache)[-1] > _GAP_S:
        notes.append(tk.tr("diag.errors.note.silent", last=_short_dt(last_ts, cross_year)))
    # 启动记录按时间先后
    startups.sort(key=lambda x: x[0])
    pre_startups.sort(key=lambda x: x[0])
    if startups:
        latest, startup_err = startups[-1], ""
        if not pre_startups:   # 窗口起点在某个轮转文件里，更早文件里可能还有上一版启动记录
            older_startup, older_err = _latest_startup_any(readable, start_s)
            if older_startup and older_startup[0] < start_s:
                pre_startups.append(older_startup)
            if older_err: notes.append(older_err)
    else:
        latest, startup_err = _latest_startup_any(readable, now_s)
        if startup_err:
            notes.append(startup_err)
    win_versions = len({v for _, v in startups})
    win_startups = len(startups)
    effective_startups = (pre_startups + startups) if startups else ([latest] if latest else [])
    effective_startups.sort(key=lambda x: x[0])
    rows = sorted(classes.values(), key=lambda r: (r["last"], r["counts"].get(r["last"][:10], 0), r["key"]), reverse=True)
    for row in rows:
        row["after"] = sum(1 for ts in row["times"] if ts >= latest[0]) if latest else 0
    # 这次启动以后又出现的排最前面；两组内部都保持最近出现的在前
    rows.sort(key=lambda r: 0 if r["after"] else 1)
    if detail is not None and detail < 1:
        return tk.tr("diag.errors.detail_missing", n=detail, classes=len(rows))
    total = sum(sum(r["counts"].values()) for r in rows)
    after_rows = [r for r in rows if r["after"]]
    after_total = sum(r["after"] for r in after_rows)
    out = []
    if not readable:
        out.append(tk.tr("diag.errors.summary_bad", days=days, notes=tk.tr("diag.errors.notes_sep").join(dict.fromkeys(notes))))
        out.append(tk.tr("diag.errors.unconfirmed"))
        return "\n".join(out)
    head = tk.tr("diag.errors.summary", days=days, classes=len(rows), total=total)
    head += tk.tr("diag.errors.counts", versions=win_versions, startups=win_startups)
    if latest is None:
        head += tk.tr("diag.errors.startup_unknown")
    elif after_rows:
        head += tk.tr("diag.errors.startup_new", time=_short_dt(latest[0], cross_year), ver=latest[1],
                      classes=len(after_rows), total=after_total)
    else:
        head += tk.tr("diag.errors.startup_none", time=_short_dt(latest[0], cross_year), ver=latest[1])
    out.append(head)
    now_short = _short_dt(now_s, cross_year)
    if notes:
        if first:
            out.append(tk.tr("diag.errors.line2_notes", now=now_short, lines=lines_seen,
                             first=_short_date(first[:10], cross_year), notes=tk.tr("diag.errors.notes_sep").join(dict.fromkeys(notes))))
        else:
            out.append(tk.tr("diag.errors.line2_empty", now=now_short, lines=lines_seen)
                       + tk.tr("diag.errors.notes", notes=tk.tr("diag.errors.notes_sep").join(dict.fromkeys(notes))))
    elif first:
        out.append(tk.tr("diag.errors.line2", now=now_short, lines=lines_seen, first=_short_date(first[:10], cross_year)))
    else:
        out.append(tk.tr("diag.errors.line2_empty", now=now_short, lines=lines_seen))
    if versions:
        if startups:
            ver_times = {}
            for ts, ver in startups:
                ver_times.setdefault(ver, []).append(ts)
            sep = tk.tr("diag.errors.versions_sep")
            vers_text = sep.join(
                tk.tr("diag.errors.version_item", v=v, times=sep.join(_short_dt(ts, cross_year) for ts in ts_list))
                for v, ts_list in sorted(ver_times.items(), key=lambda kv: kv[1][0]))
            out.append(tk.tr("diag.errors.versions_list_head", versions=vers_text))
        else:
            out.append(tk.tr("diag.errors.versions_list_head", versions=tk.tr("diag.errors.versions_none")))
    if not rows:
        out.append(tk.tr("diag.errors.none"))
    else:
        for i, row in enumerate(rows[:_MAX_CLASSES], 1):
            ver = ""
            for ts, v in effective_startups:
                if ts <= row["last"]: ver = v
            if not ver: ver = tk.tr("diag.errors.ver_unknown")
            after = tk.tr("diag.errors.after", n=row["after"]) if row["after"] else ""
            out.append(tk.tr("diag.errors.row", idx=i, what=_display_key(row), total=sum(row["counts"].values()),
                             dates=_dates_text(row, cross_year), after=after,
                             last=_short_dt(row["last"], cross_year), ver=ver))
        if len(rows) > _MAX_CLASSES:
            rest = rows[_MAX_CLASSES:]
            out.append(tk.tr("diag.errors.more", n=len(rest), m=sum(sum(r["counts"].values()) for r in rest)))
    if detail is not None:
        if detail > len(rows):
            out.append(tk.tr("diag.errors.detail_missing", n=detail, classes=len(rows)))
        else:
            row = rows[detail - 1]
            out.append(tk.tr("diag.errors.detail_head", what=_display_key(row), time=_short_dt(row["last"], cross_year)))
            out.append(_scrubbed_detail(row.get("last_block") or []))
    return "\n".join(out)
