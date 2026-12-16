#!/usr/bin/env python3
"""定时运行的发件箱：沙箱里的请求（投递、动作、设备租约、收件箱回执）写进来，服务在箱外按任务范围校验后执行，再写回执。

Input:  state/tasks/<id>/outbox.jsonl（箱里唯一可写的状态文件，每行一个请求，带随机的 rid）
Output: request() 给箱里用：写一行，等服务的回执（outbox.ack.jsonl，箱里只读），等不到返回 None；post()、wait_for() 给分几段发的请求用（都写完再一起等）；
        head_rid() 给服务用：超长被丢的那一行，行首取得到请求号才回“太长”；
        tail()、acked()、ack() 给服务用：按字节偏移读新行（偏移存在箱里写不到的 outbox.off），不截断、不加锁，箱里卡不住服务
Pos:    tasks.py（命令行、outbox_drain）和 devices.py（设备租约）按文件路径加载。归属只看是哪个任务的发件箱，不信行里的字段
"""
import sys
import importlib.util, json, os, re, time, uuid


_I18N = None

def _i18n():
    """同目录的 i18n.py 按路径加载（本模块按文件路径加载，不能假定 tasks 已放进 sys.modules）；每个请求都重新执行太贵，加载过一次放着。"""
    global _I18N
    if _I18N is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
        st = os.stat(path)
        key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _I18N = m
    return _I18N


def _tr(key, **kw):
    m = _i18n()
    try: lang = m.language()
    except (OSError, ValueError): lang = "zh"   # 沙箱里读不到实例配置时退回中文，不许崩
    return m.tr(lang, key, **kw)

LINE_MAX, READ_MAX = 64 * 1024, 512 * 1024   # 一行、一拍最多读多少
TRANSPORT_FIELDS = frozenset(("rid", "ts", "wait"))   # 发件箱协议自己加的信封字段：去重、回执和慢动作计时用，不是命令正文的字段


def payload(r):
    """一条请求里交给命令执行器的正文：剥掉发件箱协议自己加的信封字段。服务仍可用 transport(r) 取信封做去重和幂等。"""
    return {k: v for k, v in (r or {}).items() if k not in TRANSPORT_FIELDS}


def transport(r):
    """一条请求的信封字段（rid、慢动作计时）。箱里写进来的同名字段也按协议字段处理，永远不落进命令正文。"""
    return {k: r[k] for k in TRANSPORT_FIELDS if k in (r or {})}


def in_box(root):
    """在定时运行的沙箱里：state 是盖上去的挂载点，tasks 下只放回了本任务一个目录。返回任务号或 None。"""
    st = os.path.join(root, "state")
    if not os.path.ismount(st): return None
    try: ids = [d for d in os.listdir(os.path.join(st, "tasks")) if d.isdigit()]
    except OSError: return None
    return int(ids[0]) if len(ids) == 1 else None


def _rows(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f: lines = f.read().split("\n")   # 只按换行切：文字里的 U+2028 之类也会被 splitlines() 切开
    except OSError: return []
    out = []
    for l in lines:
        try: r = json.loads(l)
        except ValueError: continue
        if isinstance(r, dict): out.append(r)
    return out


def acked(tdir, rid):
    return next((r for r in _rows(os.path.join(tdir, "outbox.ack.jsonl")) if rid and r.get("rid") == rid), None)


def handled(tdir):
    """办过的（有回执）和认领了的（动作还在跑）请求编号。"""
    out = {r.get("rid") for r in _rows(os.path.join(tdir, "outbox.ack.jsonl"))}
    try:
        with open(os.path.join(tdir, "outbox.claim"), encoding="utf-8") as f: out |= set(f.read().split())
    except OSError: pass
    return out


def post(tdir, req, wait=30):
    """箱里用：只写一条请求，返回请求号，不等回执（分几段发的请求用：都写完再一起等，见 wait_for）。"""
    rid = uuid.uuid4().hex
    fd = os.open(os.path.join(tdir, "outbox.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    try: os.write(fd, ("\n" + json.dumps({"rid": rid, **{k: v for k, v in req.items() if k != "rid"}, **({"ts": time.time(), "wait": wait} if req.get("op") == "act" else {})}, ensure_ascii=False) + "\n").encode())   # 先换行：前面就算有半行垃圾也不粘在一起；请求号放行首：这一行太长被服务丢掉时，服务从行首取得到它（head_rid），回一条“太长”
    finally: os.close(fd)
    return rid

def wait_for(tdir, rid, until):
    """箱里用：等到 until 这个时刻（time.time() 的秒数）为止，等 rid 的回执。返回回执 {"ok", "msg"}，没等到返回 None（没记下，不能当成功）。"""
    while True:
        a = acked(tdir, rid)
        if a: return a
        if time.time() >= until: return None
        time.sleep(0.3)

def request(tdir, req, wait=30):
    """箱里用：写一条请求，等服务的回执。返回回执 {"ok", "msg"}，没等到返回 None（没记下，不能当成功）。"""
    return wait_for(tdir, post(tdir, req, wait), time.time() + wait)

def head_rid(path, start):
    """发件箱里从字节偏移 start 起的那一行太长、要被丢掉时，从行首安全取请求号：只认开头就是 {"rid": "<32 位十六进制>", 的行（请求号是箱里协议自己写的，
    不是任务给的内容），取不到返回 None。服务拿到它才回“太长”的回执，箱里不至于干等。"""
    try: fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError: return None
    with os.fdopen(fd, "rb") as f:
        f.seek(start); head = f.read(96).lstrip(b"\r\n")   # 前面隔开的空行不算这一行的内容
    m = re.match(rb'\{"rid": "([0-9a-f]{32})",', head)
    return m.group(1).decode("ascii") if m else None


def tail(path, off):
    """从字节偏移 off 往后读完整的行：返回 ([(行, 这一行之后的偏移)], 新偏移)。半行留到下一拍；超长的行跳过。"""
    try: fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError: return [], off
    with os.fdopen(fd, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size < off: off = 0   # 被改短了：从头读，处理过的按 rid 认得出来
        f.seek(off); buf = f.read(READ_MAX)
    out, pos = [], 0
    while True:
        i = buf.find(b"\n", pos)
        if i < 0: break
        line, pos = buf[pos:i], i + 1
        if line.strip(): out.append((line if len(line) <= LINE_MAX else None, off + pos))
    if not out and pos == 0 and len(buf) >= LINE_MAX: return [(None, off + len(buf))], off + len(buf)   # 一直不换行：整块跳过
    return out, off + pos


def parse(line):
    """一行请求。坏 JSON、不是对象、字段类型不对，抛 ValueError。"""
    if line is None: raise ValueError(_tr("outbox.parse.line_too_long"))
    try: r = json.loads(line.decode("utf-8"))
    except (ValueError, RecursionError): raise ValueError(_tr("outbox.parse.not_json"))
    if not isinstance(r, dict): raise ValueError(_tr("outbox.parse.not_object"))
    for k in ("op", "to", "kind", "text", "name", "device", "rid", "undo"):
        if k in r and not isinstance(r[k], str): raise ValueError(_tr("outbox.parse.field_string", field=k))
    if r.get("rid") and not re.fullmatch(r"[0-9a-f]{32}", r["rid"]): raise ValueError(_tr("outbox.parse.rid_bad"))
    if r.get("reply") not in (None, True, False): raise ValueError(_tr("outbox.parse.reply_bool"))
    if "params" in r and not (isinstance(r["params"], dict) and all(isinstance(x, str) for kv in r["params"].items() for x in kv)): raise ValueError(_tr("outbox.parse.params_strmap"))
    if "n" in r and not (isinstance(r["n"], int) and not isinstance(r["n"], bool)): raise ValueError(_tr("outbox.parse.n_int"))
    return r
