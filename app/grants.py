#!/usr/bin/env python3
"""申请读权限（#70，docs/archive/plan-protocol.md 第 4 节）：智能体读一个路径被拦，申请；主人批准后，这段时间里申请人按页读这些路径。
会话本身的权限不放开，也不绕开 Claude Code 自己的分类器。服务每次只读一页，每次重新核申请人、路径真实位置、有效期和 never() 名单，并记不含内容的审计。
一页经命令行打印成 JSON 一行：回执的壳、开头、下一页的命令和正文一起算进预算（READ_CAP 字节，字符数只会更少），不会被智能体的命令输出上限切掉。

Input:  tk 是调用方加载的 tasks 模块；sender 由 bridge 按来访进程认（主控那一轮，或任务），不带主人身份
Output: state/grants.json（编号 gN：待批、批了、没批、过期、收回）；初次交付存 state/grants/gN.txt；读取审计在 state/grants/audit.jsonl（过了 AUDIT_MAX 只留后面一半）
Pos:    tasks.py grant 经套接字到 bridge.grant_now → request()；主人 /approve gN → approve()；聊天会话下一轮开头 take() 取走初次交付，任务进收件箱；tasks.py grant --do read → read_command()
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import hashlib, hmac, json, os, re, secrets, select, shlex, signal, stat, subprocess, threading, time
from datetime import datetime, timezone

def _load_wfpath():
    """同目录 wfpath.py。安全路径助手无实例状态：按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享，同一实例只执行一次。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wfpath.py")
    st = os.stat(path)
    key = "yb_wfpath_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


wfpath = _load_wfpath()


MAX_PATHS, MAX_FILES = 10, 200
READ_CAP, DIRECT_CAP, LIST_DEF, LINES_DEF = 24_000, 24_000, 50, 200   # 字节 / 条 / 行；一页给智能体的量按命令输出装得下算
MIN_BODY = 2_000   # 回执的壳和开头（路径、下一页的命令）再长，正文也给留这么多，不然一页也读不动
TTL_DEF, TTL_MAX = 120, 1440   # 分钟：多久内批有效；批了以后同样长的时间内能分页读
NEVER_HOME = tuple(wfpath.CREDENTIAL_HOME_NAMES)   # 唯一清单在 wfpath（secfix E）
CLAUDE_OK = ("projects",)   # ~/.claude 下会话记录能申请，技能这类说明（wfpath.CLAUDE_READABLE）也能；登录态、设置一律不给
NEVER_SYS = ("/proc", "/sys", "/dev", "/run", "/boot", "/etc/shadow", "/etc/gshadow", "/etc/sudoers", "/etc/ssl/private")
SECRET_NAME = re.compile(r"(^\.env(\..*)?$|\.pem$|\.key$|\.p12$|\.kdbx$|^id_(rsa|ed25519|ecdsa|dsa)|credential|token|secret|_history$|^\.?history$|^\.viminfo$|^\.lesshst$)", re.I)


def _sp(tk): return os.path.join(tk.ROOT, "state", "grants.json")
def _dir(tk): return os.path.join(tk.ROOT, "state", "grants")
def _auditp(tk): return os.path.join(_dir(tk), "audit.jsonl")


def _load(tk):
    try:
        with open(_sp(tk), encoding="utf-8") as f: return json.load(f)
    except Exception: return []


def _save(tk, xs):
    keep = [x for x in xs if x["status"] in ("pending", "approved")] + [x for x in xs if x["status"] not in ("pending", "approved")][-300:]
    tk.fsio.write_json(_sp(tk), sorted(keep, key=lambda x: x["ts"]))


def _under(p, d): return p == d or p.startswith(d.rstrip(os.sep) + os.sep)


def never(tk, p):
    """这个路径永远不能申请：返回原因，能申请返回空串。p 要先 realpath（软链接、.. 都解开）。"""
    home = os.path.realpath(os.path.expanduser("~"))
    if _under(p, os.path.realpath(tk.ROOT)): return tk.tr("grant.never_reason.instance")
    if any(_under(p, d) for d in NEVER_SYS): return tk.tr("grant.never_reason.system")
    cl = os.path.join(home, ".claude")
    transcript_ok = wfpath.owner_transcript_readable(p, home)
    claude_ok = any(_under(p, os.path.join(cl, d)) for d in CLAUDE_OK) or wfpath.claude_readable(p, home)
    if wfpath.cred_hit(p, home) and not claude_ok and not transcript_ok: return tk.tr("grant.never_reason.credentials")   # 清单按大小写不敏感比（wfpath.cred_hit）；projects 是会话记录例外
    if _under(p, cl) and not claude_ok: return tk.tr("grant.never_reason.claude")
    creds = list(tk.CFG.get("credential_paths") or []) + [getattr(tk, "CODEUP_TOKEN", "")]
    if any(c and _under(p, os.path.realpath(os.path.expanduser(c))) for c in creds): return tk.tr("grant.never_reason.codeup")
    if SECRET_NAME.search(os.path.basename(p)): return tk.tr("grant.never_reason.secret_name")
    return ""


def roots(tk):
    """名单里的目录和文件（真实路径）：申请的目录不能把它们包在里面。"""
    home = os.path.realpath(os.path.expanduser("~"))
    cl = os.path.join(home, ".claude")
    rs = [os.path.realpath(tk.ROOT)] + list(NEVER_SYS) + [os.path.join(home, d) for d in NEVER_HOME]
    rs += [os.path.join(cl, n) for n in (os.listdir(cl) if os.path.isdir(cl) else []) if n not in CLAUDE_OK and not wfpath.claude_readable(os.path.join(cl, n), home)]
    rs += [os.path.realpath(os.path.expanduser(c)) for c in list(tk.CFG.get("credential_paths") or []) + [getattr(tk, "CODEUP_TOKEN", "")] if c]
    return rs


def actor_label(tk, s):
    """内部仍叫“主控”的主体写给这个语言的界面看；成员名、任务编号原样。"""
    return tk.plabel("layer", "ctrl") if s == tk.plabel("layer", "ctrl", "zh") else s


def _who(tk, x):
    return tk.tr("grant.who_task", ref=x["to"]["label"]) if x["to"].get("task") else actor_label(tk, x["to"]["label"])


def receipt_text(tk, gid, ttl, to, perm):
    dest = tk.tr("grant.dest.inbox" if to.get("task") else "grant.dest.chat")
    return tk.tr("grant.request_receipt", perm=perm, ttl=ttl, cmd=tk.TASKS_CMD, id=gid, dest=dest)


def request(tk, sender, req, to, where):
    """记一条申请。to：{"task": 编号, "label"} 或 {"key": 会话键, "label", "sender": 投递用的发送方}；where：内容会交到哪儿（给主人看）。
    不合规抛 ValueError（不记）。返回 (编号, 发给主人的全文, 给申请方的回执)：由调用方直接私聊主人，不走投递（投递给主人的会截短、会进摘要）。"""
    try: paths = shlex.split(str(req.get("read") or ""))
    except ValueError as e: raise ValueError(tk.tr("grant.err.read_syntax", error=e))
    if not paths: raise ValueError(tk.tr("grant.err.read_required"))
    if len(paths) > MAX_PATHS: raise ValueError(tk.tr("grant.err.too_many_paths", n=MAX_PATHS))
    why = str(req.get("why") or "").strip()
    if not why: raise ValueError(tk.tr("grant.err.why_required"))
    try: ttl = int(req.get("ttl") or TTL_DEF)
    except ValueError: raise ValueError(tk.tr("grant.err.ttl_minutes"))
    if not 1 <= ttl <= TTL_MAX: raise ValueError(tk.tr("grant.err.ttl_range", n=TTL_MAX))
    real, lines = [], []
    for p in paths:
        x = os.path.expanduser(p)
        if not os.path.isabs(x): raise ValueError(tk.tr("grant.err.path_absolute_request", path=p))
        rp = os.path.realpath(x)
        why_not = never(tk, os.path.normpath(x)) or never(tk, rp)
        if why_not: raise ValueError(tk.tr("grant.err.cannot_request", path=p, why=why_not))
        if not os.path.exists(rp): raise ValueError(tk.tr("grant.err.path_missing", path=p))
        st = os.stat(rp)
        size = tk.tr("grant.bytes", n=st.st_size) if stat.S_ISREG(st.st_mode) else tk.tr("grant.dir") if stat.S_ISDIR(st.st_mode) else None
        if not size: raise ValueError(tk.tr("grant.err.not_file_dir", path=p))
        inner = [r for r in roots(tk) if r != rp and _under(r, rp)]
        if stat.S_ISDIR(st.st_mode) and inner: raise ValueError(tk.tr("grant.err.contains_never", path=p, inner=inner[0]))
        real.append(rp); lines.append(tk.tr("grant.file_item", path=tk.present.short_path(rp), size=size) + (tk.tr("grant.request_wrote_as", path=tk.present.short_path(p)) if rp != os.path.normpath(x) else ""))
    with tk._Lock(_sp(tk) + ".lock"):
        xs = _load(tk)
        n = tk.fsio.bump(_sp(tk)[:-5] + ".seq.json", "g", [int(x["id"][1:]) for x in xs])
        gid = f"g{n}"
        xs.append({"id": gid, "paths": real, "why": why, "ttl": ttl, "by": sender.get("ref"), "to": to, "status": "pending", "ts": time.time()})
        _save(tk, xs)
    requester = actor_label(tk, sender.get('label') or sender.get('ref'))
    text = (tk.tr("grant.card_head", id=gid, ttl=ttl, approve=tk.present.approval_cmd('approve', gid), reject=tk.present.approval_cmd('reject', gid), requester=requester) + "\n" + "\n".join(lines)
            + tk.tr("grant.card_detail", why=why, where=where, reject=tk.present.approval_cmd('reject', gid))
            + tk.tr("grant.full_paths") + "\n" + "\n".join(f"- {p}" for p in real))
    tk.decide(T('读权限申请'), id=gid, by=sender.get("ref"), why=why, text="；".join(real)[:300])
    return gid, text, receipt_text(tk, gid, ttl, to, tk.tr("grant.id_clause", id=gid))


def unsent(tk, gid):
    """申请没发到主人那里：作废，免得之后被人用编号批。"""
    with tk._Lock(_sp(tk) + ".lock"):
        xs = _load(tk)
        for x in xs:
            if x["id"] == gid and x["status"] == "pending": x["status"] = "unsent"
        _save(tk, xs)


def _open_read(path):
    """读文件内容只开真实文件本身：检查后又被换成软链接时，open 当场失败，不跟到新目标。"""
    return os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)), "rb")


def _binary(path):
    """是不是真二进制。稀疏文件的大段 NUL 空洞不算内容；非零样本能按 UTF-8 读、控制字符很少就按文本稀疏文件对待。"""
    try:
        with _open_read(path) as f: data = f.read(256 * 1024)
    except OSError: return True
    if b"\0" not in data: return False
    if data.count(0) * 2 < len(data): return True
    nz = data.replace(b"\0", b"")
    if not nz: return False
    try: text = nz.decode("utf-8")
    except UnicodeDecodeError: return True
    bad = sum(1 for ch in text if ord(ch) < 32 and ch not in "\r\n\t")
    return bool(bad)


def _iter_files(tk, paths):
    """批准路径下的普通文件（不跟软链接，逐个查 never）。产出 (路径, stat)；拿不了的跳过。"""
    for root in paths:
        if os.path.islink(root) or os.path.realpath(root) != root or never(tk, root): continue
        if os.path.isfile(root):
            yield root, os.stat(root)
        elif os.path.isdir(root):
            for d, ds, fs in os.walk(root, followlinks=False):
                ds[:] = sorted(x for x in ds if not os.path.islink(os.path.join(d, x)) and not never(tk, os.path.join(d, x)))
                for name in sorted(fs):
                    p = os.path.join(d, name)
                    if os.path.islink(p) or never(tk, os.path.realpath(p)): continue
                    st = os.stat(p)
                    if stat.S_ISREG(st.st_mode): yield p, st


def _usage(tk, gid):
    return tk.tr("grant.usage", cmd=tk.TASKS_CMD, id=gid)


def read_all(tk, paths, gid=""):
    """批准时的初次交付：合计小就照旧附内容；大就只给清单和分页读法，不把几十万字塞给下一轮。"""
    if any(os.path.islink(root) or os.path.realpath(root) != root for root in paths):
        return tk.tr("grant.first_symlink") + "\n" + _usage(tk, gid)
    files, more = [], False
    for p, st in _iter_files(tk, paths):
        if len(files) >= MAX_FILES: more = True; break
        files.append((p, st))
    total = sum(st.st_size for p0, st in files if not _binary(p0))
    if files and not more and total <= DIRECT_CAP:
        parts = []
        for p, st in files:
            if _binary(p): continue
            try:
                with _open_read(p) as f: body = f.read().decode("utf-8", "replace")
            except OSError as e:
                body = tk.tr("grant.read_error", error=e.strerror or type(e).__name__)
            parts.append(tk.tr("grant.file_block", path=p, size=tk.tr("grant.bytes", n=st.st_size)) + "\n" + body)
        if parts: return "\n".join(parts)
    lines = [_usage(tk, gid), tk.tr("grant.first_list")]
    for p, st in files[:20]: lines.append(tk.tr("grant.file_item", path=p, size=tk.tr("grant.bytes", n=st.st_size)))
    if len(files) > 20 or more: lines.append(tk.tr("grant.more_files"))
    return "\n".join(lines)


def approve(tk, gid, yes=True, now=None, late=False, why=""):
    """主人批或不批。返回 (给主人的话, 申请记录或 None)；批了的内容已经存好、任务的已进收件箱，聊天会话的等 take()。
    late：权限请求超时自动拒绝以后主人补批（4.1）：这条记成 expired 的照样能批，不看 ttl。"""
    now = now or time.time()
    with tk._Lock(_sp(tk) + ".lock"):
        xs = _load(tk)
        x = next((x for x in xs if x["id"] == gid), None)
        if not x: return tk.tr("grant.no_request", id=gid), None
        if late and yes and x["status"] in ("expired", "rejected") and x.get("timeout"): x.update(status="pending", ts=now, taken=False, taken_idem=None)   # 超时自动拒绝的，主人补批：内容要重新交
        if x["status"] != "pending":
            state = tk.tr("grant.status." + x["status"]) if x["status"] in ("approved", "given", "rejected", "expired", "revoked") else x["status"]
            return tk.tr("grant.already", id=gid, state=state), None
        if now - x["ts"] > x["ttl"] * 60 and why != "超时自动拒绝":
            x["status"] = "expired"; _save(tk, xs)
            return tk.tr("grant.request_expired", id=gid, ttl=x["ttl"]), None
        x["status"] = "approved" if yes else "rejected"
        x["at"] = now
        if yes:
            x["until"] = now + x["ttl"] * 60
            x["wake_secret"] = secrets.token_hex(32)   # 叫醒投递的持久校验钥匙：服务重启后用它认出自己发的那一条；一次叫醒用完就作废
            x.pop("wake_used", None)
        if why == "超时自动拒绝": x["timeout"] = True
        _save(tk, xs)
    tk.decide(T('读权限审批'), id=gid, approved=yes, by=x["by"])
    if not yes:
        body = (tk.tr("grant.reject_timeout_body", id=gid, why=x['why']) if why == "超时自动拒绝"
                else tk.tr("grant.rejected_body", id=gid, why=x['why']))
        if x["to"].get("task"): tk.inbox_add(x["to"]["task"], tk.OWNER_NAME, False, body, kind="留言")
        else: _put(tk, x, body)
        return tk.tr("grant.rejected_owner", id=gid, who=_who(tk, x)), x
    head = tk.tr("grant.initial_head", id=gid, why=x["why"])
    body = head + read_all(tk, x["paths"], gid)
    who = f"task:{x['to']['task']}" if x["to"].get("task") else x["to"].get("key") or x.get("by") or "?"
    awhy = _audit(tk, x, who, ",".join(x["paths"]), "ok", mode="initial", bytes=len(body.encode("utf-8")))
    if awhy: body = head + tk.tr("grant.audit_error", error=awhy)
    _put(tk, x, body)
    if x["to"].get("task"): tk.inbox_add(x["to"]["task"], tk.OWNER_NAME, False, body, kind="指令", cls=tk.MATERIAL_CLS)
    return tk.tr("grant.approved_owner", id=gid, who=_who(tk, x), n=len(body)), x


def revoke(tk, gid, by=""):
    """主人收回已经批准的读取授权：授权本身作废，接下来每一页都读不到。返回给主人的话。"""
    with tk._Lock(_sp(tk) + ".lock"):
        xs = _load(tk)
        x = next((x for x in xs if x["id"] == gid), None)
        if not x or x["status"] not in ("approved", "given"): return tk.tr("grant.revoke_none", id=gid)
        x.update(status="revoked", revoked_at=time.time(), revoked_by=by)
        _save(tk, xs)
    tk.decide(T('读权限收回'), id=gid, by=by)
    return tk.tr("grant.revoke_done", id=gid)


def _put(tk, x, body):
    os.makedirs(_dir(tk), mode=0o700, exist_ok=True)
    p = os.path.join(_dir(tk), x["id"] + ".txt")
    tk.fsio.write(p, body)
    os.chmod(p, 0o600)


def take(tk, key, idem=None):
    """聊天会话这一轮开头：取走批了的材料（和不批的通知），拼在提示前面。没有返回空串。
    idem：这一轮的幂等键。这一轮没跑成、同一个键重跑时再给一次；别的轮次不再给。"""
    with tk._Lock(_sp(tk) + ".lock"):
        xs = _load(tk)
        hit = [x for x in xs if x["status"] in ("approved", "rejected", "given") and x["to"].get("key") == key
               and (not x.get("taken") or (idem and x.get("taken_idem") == idem))]
        if not hit: return ""
        out = []
        for x in hit:
            try:
                with open(os.path.join(_dir(tk), x["id"] + ".txt"), encoding="utf-8") as f: out.append(f.read())
            except OSError: out.append(tk.tr("grant.content_missing", id=x["id"]))
            x["taken"], x["taken_idem"] = time.time(), idem
            if x["status"] == "approved": x["status"] = "given"
        _save(tk, xs)
    return "\n\n".join(out) + "\n\n"


# ---------- 批准后的分页读取 ----------

_LINE_COUNTS = {}

def _content_cap(): return int(os.environ.get("YONTY_GRANT_READ_CAP") or READ_CAP)


def _line_count(path):
    st = os.stat(path)
    key = (path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    if key in _LINE_COUNTS: return _LINE_COUNTS[key]
    n, ended, size = 0, True, 0
    with _open_read(path) as f:
        buf = bytearray(1024 * 1024)
        while True:
            ln = f.readinto(buf)
            if not ln: break
            size += ln; n += buf.count(b"\n", 0, ln); ended = buf[ln - 1] == 10
    if size and not ended: n += 1
    if len(_LINE_COUNTS) > 200: _LINE_COUNTS.clear()
    _LINE_COUNTS[key] = n
    return n


def _parse_offset(v):
    s = str(v or "1").strip()
    if "." in s:
        a, b = s.split(".", 1); line, byte = int(a or 1), int(b or 0)
    else: line, byte = int(s), 0
    if line < 1 or byte < 0: raise ValueError("offset")
    return line, byte


def _limit(req, default):
    try: n = int(req.get("limit") or default)
    except (TypeError, ValueError): raise ValueError("limit")
    if n < 1: raise ValueError("limit")
    return min(n, 1000)


def _since_ts(v):
    s = str(v or "").strip()
    try:
        if s.endswith("Z"): s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()   # 没写时区的按 UTC：会话记录里的时间都是 UTC
    except ValueError:
        try: return float(v)
        except (TypeError, ValueError): raise ValueError("since")


def _timestamp_value(v):
    try: return _since_ts(v), ""
    except (ValueError, TypeError) as e: return None, str(e) or type(e).__name__


def _line_ts(line):
    m = re.search(rb'"timestamp"\s*:\s*"([^"]+)"', line)
    if not m: return 0
    ts, _why = _timestamp_value(m.group(1).decode("ascii", "ignore"))
    return ts or 0


def _json_row(line):
    try: return json.loads(line.decode("utf-8", "replace")), ""
    except (json.JSONDecodeError, UnicodeDecodeError) as e: return None, str(e) or type(e).__name__


def _view_line(tk, line):
    row, err = _json_row(line)
    if err or not isinstance(row, dict): return None
    typ = row.get("type") or (row.get("message") or {}).get("role") or ""
    if typ not in ("user", "assistant"): return None
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str): text = content
    else: text = "\n".join(str(x.get("text") or "") for x in content or [] if isinstance(x, dict) and x.get("type") == "text")
    text = text.strip()
    if not text: return None
    who = tk.tr("grant.view_user") if typ == "user" else tk.tr("grant.view_assistant")
    ts = str(row.get("timestamp") or "")
    return f"{who} {ts}: {text}"


def _line_spans(path):
    """按 (行号, 起点, 终点) 流式扫文件；再大的行也不整行进内存。"""
    n, pos, start = 1, 0, 0
    with _open_read(path) as f:
        buf = bytearray(1024 * 1024)
        while True:
            ln = f.readinto(buf)
            if not ln: break
            base = pos; pos += ln; off = 0
            while True:
                i = buf.find(b"\n", off, ln)
                if i < 0: break
                end = base + i + 1
                yield n, start, end
                n += 1; start = end; off = i + 1
    if pos > start: yield n, start, pos


def _read_span(f, start, end, pos=0, maxbytes=0):
    size = end - start - pos
    if size <= 0: return b""
    if maxbytes: size = min(size, maxbytes)
    f.seek(start + pos)
    return f.read(size)


GREP_TIMEOUT = 10.0   # 秒：从起子进程到扫完（或扫够这一页）为止的总时限
GREP_MEM_CAP = 256 * 1024 * 1024   # 匹配子进程的地址空间上限；2 MB 以内的短行会整行解码，留出解释器和管道余量
GREP_SCAN_MAX = 2   # 同时跑的匹配子进程上限，不让灾难性正则占出一串子进程和等待线程
GREP_WAIT = 2.0   # 秒：到上限时先等这么久，正常的匹配早跑完了；还没空位才退回
GREP_SCAN_SEM = threading.BoundedSemaphore(GREP_SCAN_MAX)


# 子进程只从已经打开、核对过范围的 fd 读，不按路径再开。stdout 的每一行只回一个命中行段 [行号, 起点, 终点]；
# 正文仍由服务按这些位置自己读。脚本只用标准库，并且先给自己设内存上限再编译正则。
_GREP_CHILD = r'''
import json, os, re, resource, sys
from datetime import datetime, timezone


def spans(fd):
    n, pos, start = 1, 0, 0
    size = 1024 * 1024
    while True:
        buf = os.pread(fd, size, pos)
        if not buf: break
        base = pos
        ln = len(buf)
        pos += ln
        off = 0
        while True:
            i = buf.find(b"\n", off)
            if i < 0: break
            end = base + i + 1
            yield n, start, end
            n += 1
            start = end
            off = i + 1
    if pos > start: yield n, start, pos


def read_span(fd, start, end, pos=0, maxbytes=0):
    size = end - start - pos
    if size <= 0: return b""
    if maxbytes: size = min(size, maxbytes)
    return os.pread(fd, size, start + pos)


def hit(fd, start, end, rx):
    size = end - start
    if size <= 2 * 1024 * 1024:
        return bool(rx.search(read_span(fd, start, end).decode("utf-8", "replace")))
    pos, carry = 0, b""
    while pos < size:
        chunk = read_span(fd, start, end, pos, 64 * 1024)
        if not chunk: break
        data = carry + chunk
        if rx.search(data.decode("utf-8", "replace")): return True
        carry = data[-4096:]
        pos += len(chunk)
    return False


def ts_value(v):
    try:
        if v.endswith("Z"): v = v[:-1] + "+00:00"
        d = datetime.fromisoformat(v)
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        try: return float(v)
        except (TypeError, ValueError): return 0


def line_ts(fd, start, end):
    head = os.pread(fd, min(4096, end - start), start)
    m = re.search(rb'"timestamp"\s*:\s*"([^"]+)"', head)
    return ts_value(m.group(1).decode("ascii", "ignore")) if m else 0


def main():
    mem = int(sys.argv[1] or 0) if len(sys.argv) > 1 else 0
    if mem: resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
    cfg = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try: rx = re.compile(str(cfg["pattern"]))
    except MemoryError:
        sys.stdout.write(json.dumps({"slow": "memory"}, separators=(",", ":")) + "\n")
        sys.stdout.flush()
        return 0
    except Exception as e:
        sys.stdout.write(json.dumps({"bad": str(e) or type(e).__name__}, separators=(",", ":")) + "\n")
        sys.stdout.flush()
        return 0
    if cfg.get("check_only"): return 0
    fd, first = int(cfg["fd"]), int(cfg.get("first") or 1)
    since = float(cfg.get("since") or 0)
    for n, start, end in spans(fd):
        if n < first: continue
        if since and line_ts(fd, start, end) < since: continue
        try: found = hit(fd, start, end, rx)
        except MemoryError:
            sys.stdout.write(json.dumps({"slow": "memory"}, separators=(",", ":")) + "\n")
            sys.stdout.flush()
            return 0
        if found:
            sys.stdout.write(json.dumps([n, start, end], separators=(",", ":")) + "\n")
            sys.stdout.flush()
    return 0


try: raise SystemExit(main())
except (MemoryError, OSError, ValueError, re.error): raise SystemExit(2)
'''


class _GrepTimeout(Exception):
    """匹配子进程到总时限还没扫完（或还没扫够这一页）。"""


class _GrepFailed(Exception):
    """匹配子进程自己没跑成；不带文件内容，原因只给日志级排障用。"""


class _GrepBusy(Exception):
    """同时跑的匹配已经到上限；等了 GREP_WAIT 秒还没空位就退回，免得等待线程越积越多。"""


class _GrepBad(Exception):
    """匹配子进程编译正则失败；编译在服务进程外做，错误文本不带文件内容。"""


class _GrepScan:
    """一个文件的命中行段流。父进程只在 select 上等管道（不拿着 GIL 算正则）；收尾或超时把子进程所在的整个进程组杀掉。"""

    def __init__(self, tk, fd, pattern, first=1, since=0, timeout=None, check_only=False, deadline=None):
        self.tk, self.p, self.eof, self.buf = tk, None, False, b""
        self.deadline = deadline if deadline is not None else time.monotonic() + (GREP_TIMEOUT if timeout is None else float(timeout))
        try:
            self.p = tk.agents._spawn_group([sys.executable, "-I", "-c", _GREP_CHILD, str(GREP_MEM_CAP)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, pass_fds=(fd,))
            payload = json.dumps({"fd": fd, "pattern": pattern, "first": first, "since": since, "check_only": check_only}, ensure_ascii=False).encode("utf-8")
            self.p.stdin.write(payload)
            self.p.stdin.close()
        except Exception:
            self.close()
            raise

    def _die(self, exc):
        self.close()
        raise exc

    def _reap_after_eof(self):
        try: rc = self.p.wait(timeout=0.5)
        except subprocess.TimeoutExpired: self._die(_GrepFailed("grep helper did not exit"))
        if rc != 0: raise _GrepFailed("grep helper exited with %s" % rc)
        if self.buf: raise _GrepFailed("bad grep helper record")

    def _record(self):
        if self.eof: return None
        fd = self.p.stdout.fileno()
        while True:
            at = self.buf.find(b"\n")
            if at >= 0:
                line, self.buf = self.buf[:at], self.buf[at + 1:]
                try: row = json.loads(line.decode("ascii"))
                except (UnicodeDecodeError, ValueError): self._die(_GrepFailed("bad grep helper record"))
                if isinstance(row, list) and len(row) == 3 and all(isinstance(x, int) for x in row): return tuple(row)
                if isinstance(row, dict) and row.get("bad") is not None: self._die(_GrepBad(str(row.get("bad") or "bad regex")))
                if isinstance(row, dict) and row.get("slow") is not None: self._die(_GrepTimeout())
                self._die(_GrepFailed("bad grep helper record"))
            left = self.deadline - time.monotonic()
            if left <= 0: self._die(_GrepTimeout())
            ready, _w, _x = select.select([fd], [], [], left)
            if not ready: self._die(_GrepTimeout())
            try: chunk = os.read(fd, 65536)
            except OSError: self._die(_GrepFailed("grep helper pipe read failed"))
            if not chunk:
                self.eof = True
                self._reap_after_eof()
                return None
            self.buf += chunk

    def __iter__(self): return self

    def __next__(self):
        row = self._record()
        if row is None: raise StopIteration
        return row

    def close(self):
        p, self.p = self.p, None
        if p is None: return
        try:
            if p.poll() is None:
                self.tk.agents._kill_group(p.pid)   # 子进程 start_new_session 后进程组号就是 pid；回溯时连它拉起的后代一起杀
                p.wait(timeout=1)
        finally:
            for s in (p.stdin, p.stdout):
                if s and not s.closed: s.close()


def _span_of_line(path, wanted):
    """某一行的 (行号, 起点, 终点)；只有长行翻页续读要用。没有这一行返回 None。"""
    for n, start, end in _line_spans(path):
        if n == wanted: return n, start, end
        if n > wanted: break
    return None


def _grep_spans(scan, skip=0):
    """命中行段流：续读的那一行已经先看过；它本身也命中时不重复算一行。"""
    for row in scan:
        if row[0] == skip: continue
        yield row


def _check_grep(tk, fd, pattern, deadline):
    """先只编译一次：正则写错时即使这一页全是长行续读、根本不用再扫，也照旧报“正则看不懂”。编译仍在子进程里，时限和后面的扫描共用。"""
    if not GREP_SCAN_SEM.acquire(timeout=GREP_WAIT): raise _GrepBusy()
    scan = None
    try:
        scan = _GrepScan(tk, fd, pattern, check_only=True, deadline=deadline)
        for _row in scan: pass
    finally:
        if scan: scan.close()
        GREP_SCAN_SEM.release()


def _file_spans(tk, path, f, rx, grep, start_line, start_byte, since, deadline=None):
    """这一页要看的行段。不带 grep 照旧由本进程逐行数；带 grep 时行段来自匹配子进程，长行续读的一行照原样先看。"""
    if not rx:
        yield from _line_spans(path)
        return
    cont = _span_of_line(path, start_line) if start_byte else None
    if cont: yield cont
    if not GREP_SCAN_SEM.acquire(timeout=GREP_WAIT): raise _GrepBusy()
    scan = None
    try:
        scan = _GrepScan(tk, f.fileno(), grep, start_line, since, deadline=deadline)
        yield from _grep_spans(scan, cont[0] if cont else 0)
    finally:
        if scan: scan.close()
        GREP_SCAN_SEM.release()


def _json_cost(data):
    """bytes 片段放进 JSON 字符串（ensure_ascii=False）后大约占多少字节：控制字符会成 \\u00xx，引号和反斜杠要转义。"""
    cost = 0
    for b in data:
        if b in (34, 92) or b in (8, 9, 10, 12, 13): cost += 2
        elif b < 32: cost += 6
        else: cost += 1
    return cost


def _json_fit(data, budget):
    """data 的前多少个原始字节放进 JSON 后仍不超 budget。返回 (原始字节数, JSON 字节数)。"""
    cost = 0
    for i, b in enumerate(data):
        add = 2 if b in (34, 92) or b in (8, 9, 10, 12, 13) else 6 if b < 32 else 1
        if cost + add > budget: return i, cost
        cost += add
    return len(data), cost


def _utf8_prefix(raw, room):
    """最多 room 字节、不切断一个 UTF-8 字符；坏字节照常成替换符，不卡在原位。"""
    n = min(room, len(raw))
    while n:
        try: raw[:n].decode("utf-8"); return n
        except UnicodeDecodeError as e:
            if e.reason == "unexpected end of data" and e.end == len(raw[:n]): n = e.start
            else: return n
    return 0


def _wire(tk, msg):
    """命令行最后打印的整行（JSON 回执加换行）是多少字节：开头、下一页的命令都在里面。字符数不会比字节数多。"""
    return len(tk.ops.receipt(True, "grant", msg).encode("utf-8")) + 1


def _body_cap(tk, head):
    """一页的正文能占多少：预算减去回执的壳和按最长算的开头，整行输出不超过预算。"""
    return max(_content_cap() - _wire(tk, head + "\n\n"), MIN_BODY)


def _page_file(tk, path, req, cap=None):
    start_line, start_byte = _parse_offset(req.get("offset"))
    limit = _limit(req, LINES_DEF)
    since = _since_ts(req.get("since")) if req.get("since") else 0
    if since and not path.endswith(".jsonl"): raise ValueError("since")
    grep = str(req.get("grep") or "")
    view = bool(req.get("view"))
    rx = bool(grep)   # 编译也只发生在匹配子进程里：这里只记这一页要不要按命中行段走
    total, cap = _line_count(path), _content_cap() if cap is None else cap
    grep_deadline = time.monotonic() + GREP_TIMEOUT if rx else None
    chunks, used, rawbytes, first, last, lines_seen, nextspec, partial = [], 0, 0, 0, 0, 0, "", False
    with _open_read(path) as f:
        if rx: _check_grep(tk, f.fileno(), grep, grep_deadline)
        for n, start, end in _file_spans(tk, path, f, rx, grep, start_line, start_byte, since, grep_deadline):
            if n < start_line: continue
            rawlen = end - start
            if since:
                head = _read_span(f, start, end, 0, 4096)
                if _line_ts(head) < since: continue
            continuation = n == start_line and start_byte > 0
            prefix = b""
            if view:
                if rawlen > 4 * 1024 * 1024: continue
                shown = _view_line(tk, _read_span(f, start, end))
                if shown is None: continue
                source = shown.encode("utf-8")
                srclen = len(source)
                read_source = lambda pos=0, maxbytes=0: source[pos:pos + maxbytes] if maxbytes else source[pos:]
            else:
                srclen = rawlen
                if rx and not continuation: prefix = f"{n}: ".encode("utf-8")
                read_source = lambda pos=0, maxbytes=0: _read_span(f, start, end, pos, maxbytes)
            pos = start_byte if n == start_line else 0
            if pos > srclen: continue
            if lines_seen >= limit:
                nextspec = str(n); break
            room = cap - used
            prefix_cost = _json_cost(prefix)
            if room <= prefix_cost:
                nextspec = f"{n}.{pos}" if pos else str(n); break
            want = min(srclen - pos, room - prefix_cost)
            data = read_source(pos, want)
            fit, _cost0 = _json_fit(data, room - prefix_cost)
            cut = fit if pos + fit >= srclen else _utf8_prefix(data, fit)
            if cut <= 0:
                nextspec = f"{n}.{pos}"; break
            reached_end = pos + cut >= srclen
            text = (prefix + data[:cut]).decode("utf-8", "replace")
            if reached_end: text = text.rstrip("\r\n")
            chunks.append(text); used += prefix_cost + _json_cost(data[:cut]); rawbytes += cut
            first, last, lines_seen = first or n, n, lines_seen + 1
            npos = pos + cut
            if npos < srclen:
                nextspec = f"{n}.{npos}"; partial = True; break
            if n >= total: break
            if lines_seen >= limit or used >= cap:
                nextspec = str(n + 1); break
    if lines_seen and not nextspec and last < total: nextspec = str(last + 1)
    body = "\n".join(chunks)
    return {"total": total, "first": first, "last": last, "bytes": rawbytes, "body": body, "next": nextspec, "partial": partial,
            "mode": "view" if view else "grep" if rx else "read"}


def _cmd_next(tk, gid, path, req, offset):
    args = ["grant", "--do", "read", "--id", gid, "--offset", str(offset)]
    if path: args += ["--file", path]
    if req.get("limit"): args += ["--limit", str(req["limit"])]
    for k in ("grep", "since", "view"):
        if req.get(k): args += ["--" + k, str(req[k])]
    return tk.TASKS_CMD + " " + " ".join(shlex.quote(x) for x in args)


AUDIT_MAX = 512 * 1024   # 审计文件最大多少字节：过了只留后面一半（整行切），不让它无限长


def _audit(tk, x, who, path, result, **kw):
    """写一条不含内容的审计。返回空串是写上；写不上返回原因，成功的读取要按失败关闭处理。
    文件过了 AUDIT_MAX 就裁到后面一半：跟别的记录一样只留最近的，裁下来的老记录不另存。"""
    try:
        os.makedirs(_dir(tk), mode=0o700, exist_ok=True)
        row = {"ts": time.time(), "id": x.get("id"), "who": who, "file": path, "result": result, **kw}
        p = _auditp(tk)
        with tk._Lock(p + ".lock"):
            tk.fsio.append(p, json.dumps(row, ensure_ascii=False) + "\n")
            if os.path.getsize(p) > AUDIT_MAX:
                with open(p, "rb") as f: tail = f.read()[-AUDIT_MAX // 2:]
                tk.fsio.write(p, tail[tail.find(b"\n") + 1:].decode("utf-8", "replace"))
        return ""
    except (OSError, TypeError, ValueError) as e:
        return str(e) or type(e).__name__


def _active_grant(tk, gid):
    xs = _load(tk)
    x = next((x for x in xs if x["id"] == gid), None)
    if not x: return None, tk.tr("grant.no_such", id=gid) if gid else tk.tr("grant.no_such_none")
    if x["status"] == "revoked": return None, tk.tr("grant.revoked", id=gid)
    if x["status"] not in ("approved", "given"): return None, tk.tr("grant.not_approved", id=gid)
    until = float(x.get("until") or (x.get("at") or x.get("ts") or 0) + x.get("ttl", TTL_DEF) * 60)
    if time.time() > until:
        with tk._Lock(_sp(tk) + ".lock"):
            xs2 = _load(tk)
            y = next((y for y in xs2 if y["id"] == gid), None)
            if y and y["status"] in ("approved", "given"): y["status"] = "expired"; _save(tk, xs2)
        return None, tk.tr("grant.expired", id=gid)
    return x, ""


def _wake_body(r):
    """叫醒投递参与持久校验的字段：编号、时间、收发双方、正文和批准号。改一个字、抄成另一条投递，都对不上。"""
    return json.dumps([r.get("id"), r.get("ts"), r.get("from"), r.get("to"), r.get("kind"), r.get("text"), r.get("full"),
                       r.get("hop"), r.get("via"), r.get("grant")], ensure_ascii=False, sort_keys=True).encode()


def wake_seal(x, r):
    """服务发出批准叫醒时落在投递上的持久校验串。钥匙只在 grants.json 的申请记录里，不在投递里。"""
    secret = str(x.get("wake_secret") or "")
    return hmac.new(secret.encode(), _wake_body(r), hashlib.sha256).hexdigest() if secret else ""


def consume_wake(tk, gid, rid):
    """这一轮叫醒送成了：这份持久校验只用一次，同一条投递之后再被改回 new 也不能再读。"""
    with tk._Lock(_sp(tk) + ".lock"):
        xs = _load(tk)
        x = next((y for y in xs if y["id"] == gid), None)
        if x and not x.get("wake_used"): x["wake_used"] = int(rid or 0); _save(tk, xs)


def wake_of(tk, batch, key):
    """这一轮是不是本服务为某次读批准发的叫醒：只此一条、记着叫的是哪个批准、会话键和申请的一致。
    服务没重启时按投递签名认；重启后旧签名认不出，就按批准时留下的持久校验认那一条原样投递。合成一批、手改的、抄成新编号的、
    已经送成又改回 new 的、别的会话，一律不算。"""
    if len(batch) != 1: return ""
    r, gid = batch[0], str(batch[0].get("grant") or "")
    if r.get("via") != "grant" or not gid or r["from"].get("owner"): return ""
    x = next((y for y in _load(tk) if y["id"] == gid), None)
    if not x or not x["to"].get("key") or x["to"]["key"] != key or key != r["from"].get("key"): return ""
    if x.get("wake_used") == r.get("id"): return ""
    if tk.dl.signed(r): return gid
    seal = str(r.get("wake_seal") or "")
    return gid if seal and hmac.compare_digest(seal, wake_seal(x, r)) else ""


def _caller_ok(x, me, ctx):
    if x["to"].get("task"):
        return me and me.get("type") in ("task", "schedule") and int(me.get("task") or 0) == int(x["to"]["task"])
    if not ctx or ctx.get("kind") != "chat" or ctx.get("key") != x["to"].get("key"): return False
    if x["to"].get("owner_private"):   # 主人私聊批的编号：只给主人私聊里真人触发的那一轮，和服务为这次批准发的那条叫醒叫起来的那一轮（只读得动这一个编号）
        if not ctx.get("grant"): return bool(ctx.get("interactive", True) and ctx.get("svc"))
        return ctx["grant"] == x["id"]
    return True


def _canonical_file(tk, x, raw):
    p = os.path.expanduser(str(raw or ""))
    if not os.path.isabs(p): return None, tk.tr("grant.path_absolute")
    if ".." in p.split(os.sep): return None, tk.tr("grant.dotdot")
    norm = os.path.normpath(p)
    rp = os.path.realpath(norm)
    if rp != norm: return None, tk.tr("grant.symlink")
    if not any(_under(rp, root) for root in x["paths"]): return None, tk.tr("grant.outside")
    why = never(tk, norm) or never(tk, rp)
    if why: return None, tk.tr("grant.never", why=why)
    if not os.path.exists(rp): return None, tk.tr("grant.missing")
    try: kind = os.lstat(rp).st_mode
    except OSError: return None, tk.tr("grant.missing")
    if not (stat.S_ISREG(kind) or stat.S_ISDIR(kind)): return None, tk.tr("grant.not_regular")
    return rp, ""


def _entries(tk, roots):
    for root in roots:
        if os.path.islink(root) or os.path.realpath(root) != root or never(tk, root): continue
        if os.path.isfile(root):
            yield root, os.stat(root), False
        elif os.path.isdir(root):
            yield root, os.stat(root), True
            for d, ds, fs in os.walk(root, followlinks=False):
                ds[:] = sorted(x for x in ds if not os.path.islink(os.path.join(d, x)) and not never(tk, os.path.join(d, x)))
                for name in sorted(fs):
                    p = os.path.join(d, name)
                    if os.path.islink(p) or never(tk, os.path.realpath(p)): continue
                    st = os.lstat(p)
                    yield p, st, False


def _list_page(tk, gid, roots, req, cap=None):
    try: start, _ = _parse_offset(req.get("offset"))
    except ValueError: raise ValueError("bad")
    limit = _limit(req, LIST_DEF)
    since = _since_ts(req.get("since")) if req.get("since") else 0
    cap = _content_cap() if cap is None else cap
    rows, idx, shown, used, spent, nexti = [], 0, 0, 0, 0, 0
    it = _entries(tk, roots)
    for p, st, isdir in it:
        if since and st.st_mtime < since: continue
        idx += 1
        if idx < start: continue
        line = f"{p}\t{(tk.tr('grant.dir') if isdir else tk.tr('grant.bytes', n=st.st_size))}\t{tk.tz.strftime('%Y-%m-%d %H:%M:%S', tk.CFG, st.st_mtime)}"
        cost = _json_cost(line.encode("utf-8")) + 2   # 进 JSON 串以后的大小：制表符、引号要转义，换行成两个字符
        if shown >= limit or (spent + cost > cap and rows):
            nexti = idx; break
        rows.append(line); shown += 1; used += len(line.encode("utf-8")); spent += cost
    else:
        nexti = 0
    first = start if rows else 0
    last = start + shown - 1 if rows else 0
    return {"rows": rows, "first": first, "last": last, "next": str(nexti) if nexti else "", "bytes": used, "mode": "list"}


def _list_head_most(tk, gid, req, base):
    """清单那页的开头按最长算的样子（下一页的命令带着 --file 和别的参数）。"""
    return tk.tr("grant.list_head", id=gid, first=0, last=0, bytes=_content_cap()) + "\n" + tk.tr("grant.next_list", cmd=_cmd_next(tk, gid, base, req, "9" * 15))


def read_command(tk, me, req, ctx):
    """tasks.py grant --do read 的服务端：批准期内按页读，申请人、路径、有效期、never 名单每次重核。返回套接字回执 dict。"""
    gid = str(req.get("id") or "")
    x, err = _active_grant(tk, gid)
    who = (f"task:{me.get('task')}" if me and me.get("type") in ("task", "schedule") else (ctx or {}).get("key") or (me or {}).get("ref") or "?")
    if not x:
        y = next((y for y in _load(tk) if y["id"] == gid), None)
        if y: _audit(tk, y, who, str(req.get("file") or ""), y.get("status") or "denied")
        return {"err": err}
    if not _caller_ok(x, me, ctx):
        _audit(tk, x, who, str(req.get("file") or ""), "denied")
        return {"err": tk.tr("grant.denied")}
    try:
        if req.get("file"):
            path, err = _canonical_file(tk, x, req["file"])
            if not path:
                _audit(tk, x, who, str(req.get("file") or ""), "denied")
                return {"err": err}
            if os.path.isdir(path):
                page = _list_page(tk, gid, [path], req, _body_cap(tk, _list_head_most(tk, gid, req, str(req["file"]))))
            else:
                if _binary(path):
                    _audit(tk, x, who, path, "binary")
                    return {"err": tk.tr("grant.binary")}
                total = _line_count(path)
                most = tk.tr("grant.file_head", id=gid, path=path, first=total, last=total, total=total, bytes=_content_cap()) + "\n" + tk.tr("grant.no_content") + "\n" \
                    + tk.tr("grant.next", cmd=_cmd_next(tk, gid, path, req, f"{total + 1}.{2 ** 63}"))   # 开头最长时的样子：先给它留地方
                page = _page_file(tk, path, req, _body_cap(tk, most))
                head = tk.tr("grant.file_head", id=gid, path=path, first=page["first"], last=page["last"], total=page["total"], bytes=page["bytes"])
                if not page["body"]: head += "\n" + tk.tr("grant.no_content")
                if page["next"]: head += "\n" + tk.tr("grant.next", cmd=_cmd_next(tk, gid, path, req, page["next"]))
                awhy = _audit(tk, x, who, path, "ok", mode=page["mode"], offset=str(req.get("offset") or "1"), first=page["first"], last=page["last"], bytes=page["bytes"])
                if awhy: return {"err": tk.tr("grant.audit_error", error=awhy)}
                return {"ok": head + "\n\n" + page["body"]}
        else:
            bad = [r for r in x["paths"] if os.path.islink(r) or os.path.realpath(r) != r]
            if bad:
                _audit(tk, x, who, bad[0], "denied")
                return {"err": tk.tr("grant.symlink")}
            page = _list_page(tk, gid, x["paths"], req, _body_cap(tk, _list_head_most(tk, gid, req, "")))
        rows = page["rows"]
        head = tk.tr("grant.list_head", id=gid, first=page["first"], last=page["last"], bytes=page["bytes"])
        base = str(req.get("file") or "")
        if page["next"]:
            q = dict(req)
            if base: q["file"] = base
            head += "\n" + tk.tr("grant.next_list", cmd=_cmd_next(tk, gid, base, q, page["next"]))
        awhy = _audit(tk, x, who, base or ",".join(x["paths"]), "ok", mode="list", first=page["first"], last=page["last"], bytes=page["bytes"])
        if awhy: return {"err": tk.tr("grant.audit_error", error=awhy)}
        return {"ok": head + "\n\n" + "\n".join(rows)}
    except _GrepBad:
        _audit(tk, x, who, str(req.get("file") or ""), "bad")
        return {"err": tk.tr("grant.bad_grep")}
    except _GrepTimeout:
        _audit(tk, x, who, str(req.get("file") or ""), "timeout")
        return {"err": tk.tr("grant.grep_slow")}
    except _GrepBusy:
        _audit(tk, x, who, str(req.get("file") or ""), "busy")
        return {"err": tk.tr("grant.grep_busy")}
    except _GrepFailed as e:
        _audit(tk, x, who, str(req.get("file") or ""), "error")
        return {"err": tk.tr("grant.read_error", error=str(e) or type(e).__name__)}
    except ValueError as e:
        key = str(e)
        msg = {"bad": tk.tr("grant.bad_range"), "since": tk.tr("grant.since_jsonl"), "grep": tk.tr("grant.bad_grep")}.get(key, tk.tr("grant.bad_range"))
        _audit(tk, x, who, str(req.get("file") or ""), "bad")
        return {"err": msg}
    except OSError as e:
        _audit(tk, x, who, str(req.get("file") or ""), "error")
        return {"err": tk.tr("grant.read_error", error=e.strerror or type(e).__name__)}
