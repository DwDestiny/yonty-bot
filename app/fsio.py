#!/usr/bin/env python3
"""读写状态文件：不跟着预先摆好的软链接走。写是随机临时名加 O_EXCL|O_NOFOLLOW 再换上去；独占新建和读也带着 O_NOFOLLOW。

Input:  目标路径和内容
Output: write() 原子换掉目标文件（mode 是新文件的权限，默认跟 open 一样，只给本用户读写的传 0o600）；patch_json() 只改 JSON 里点名的键，原排版和权限留下；append() 往后加一行；bump() 只增不减的编号；opened() 打开来写（锁文件之类）；create() 独占新建一个文件，路径上已经有东西就报错、不覆盖；create_atomic() 独占新建且并发方看不到空文件（写满临时名再 link，盐这类一次生成的文件用）；rotate_file() 顺次轮转有界日志且不覆盖旧轮转文件；read() 读一个普通文件的内容，是软链接就报错；sha256_file() 给文件内容指纹。路径最后一段是软链接就报错；
        rmdir_under() 删目录（只删严格在该功能自己的根目录下的：目标、根目录都取真实路径再比，绝对路径和真实路径里带 .git、目标是仓库根、工作树根、裸仓库根、家目录的都拒绝、记一条日志、不删；
        目标路径中间任何一级是软链接都拒绝（即使仍指向根内）；目标自己是软链接时只删链接、不跟进去）；
        rmdir_owned() 只多放行“服务自己建的一次性工作区”：建的时候 mark_owned 在它顶上写了归属标记，带着标记的仓库根才删（探针工作区里服务自己 git init 过），
        没有标记的仓库根照旧拒，标记在却读不了（权限、读错）也不删、日志里跟“没标记”分开说，rmdir_under 对仓库根的拒删一点没松；
        rmdir_tree_under() 删任务的工作区（git 工作树、独立 clone，也是仓库根）：只删专属父目录的下一级，路径里有 .git 的、要删的再往下一级的照旧拒
Pos:    tasks、delivery、scheduler、devices、actions、bridge、upgrade 和钩子写状态都走这里；按文件路径加载。
        实例状态的原子写只有这一个入口（要逐级确认父目录的用 wfpath.write_atomic；大文件流式写用 atomic_writer）：自己拼临时名、自己 os.replace 的写法由 tests/test_state_atomic_ratchet.py 拦
        自动更新批删版本目录只经 rmdir_under（agent_updates.py、updates.py），探针工作区经 rmdir_owned，任务工作区经 rmdir_tree_under；删普通文件经 remove_under；
        app/ 里剩下的直接递归删除（升级单元、换入日志回滚、skillhub 按目录句柄删）确实不能走这里，逐处登记在 tests/test_agent_updates.py 的删目录棘轮里
"""
import copy, errno, functools, hashlib, importlib.util, json, math, os, secrets, stat, sys, threading, types


class _Delete:
    def __deepcopy__(self, memo): return self


DELETE = _Delete()   # patch_json 的 updates 里用它当值：删掉这个键（回滚用；JSON 本身没有“删除”这个值）

TMP_TAIL = ".tmp"   # write() 临时名的结尾，只在这里定；别的模块要认出自己写了一半的临时文件（setupjournal.clear_tmp）从这里取，不另写一遍

_MOD = []


def check_state(path, text, appended=False):
    """state/ 下的 json、jsonl 落盘前核成员引用字段（members.check_state，按“文件 → 字段表”查，容器里面递归）。
    这里是实例状态唯一的写入口（write、append、create 都先过它；wfpath.write_atomic 也调它），所以核在这一个口上：
    一个个保存函数去接总会漏。text 是要写的文字；write_json 直接给要写的对象，省得再解析一遍。
    不是 state/ 下的、不是 json 的照写；要写进 state 的 json、jsonl 内容不是 JSON 的拒写（核不了就不写，不照写一份坏的）。
    拒写抛 ValueError，盘上不变。
    appended：追加一行（jsonl）——这一行一定是新写的，不用读盘上原来那份（大文件逐行追加时不至于每行都读全文）。"""
    p = str(path).replace(os.sep, "/")
    if not p.endswith((".json", ".jsonl")) or "/state/" not in p and not p.startswith("state/"): return
    if not _MOD:
        src = os.path.join(os.path.dirname(os.path.realpath(__file__)), "members.py")   # members.py 不 import 这里，按路径加载
        spec = importlib.util.spec_from_file_location("yb_members_fsio", src)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); _MOD.append(mod)
    root = p[:p.find("/state/")] if "/state/" in p else "."
    tk = types.SimpleNamespace(ROOT=root)
    if isinstance(text, (str, bytes)):
        try:
            body = text.decode("utf-8") if isinstance(text, bytes) else text
            obj = [json.loads(x) for x in body.splitlines() if x.strip()] if p.endswith(".jsonl") else json.loads(body)
        except ValueError as e: raise ValueError(_MOD[0].state_not_json(tk, path, e)) from e
    else: obj = text
    _MOD[0].check_state(tk, path, obj, appended)


def write(path, text, mode=0o666, _checked=False):
    """写到同目录的随机临时名，再换上去。目标是软链接时换掉的是链接本身，不写它指的文件。调用方先建好上级目录。
    state/ 下的 json、jsonl 落盘前先过 check_state（write_json 已经核过的传 _checked）。
    传了 mode（密钥这类只给本用户的）：落盘权限就是它，不受 umask 影响；默认的 0o666 照旧按 umask 收。"""
    if not _checked: check_state(path, text)
    tmp = f"{path}.{secrets.token_hex(8)}{TMP_TAIL}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    try:
        if mode != 0o666: os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def write_json(path, obj, indent=None):
    p = str(path).replace(os.sep, "/")
    if p.endswith((".json", ".jsonl")) and ("/state/" in p or p.startswith("state/")): check_state(path, obj)   # 直接给内容，不用再解析一遍
    write(path, json.dumps(obj, ensure_ascii=False, indent=indent), _checked=True)


class atomic_writer:
    """大文件的原子写句柄：调用方往同目录随机临时名里流式写，正常收尾才换到目标；异常删掉没写完的临时名。"""

    def __init__(self, path, binary=True, mode=0o666):
        self.path, self.binary, self.mode = os.fspath(path), binary, mode
        self.tmp, self.f = "", None

    def __enter__(self):
        self.tmp = f"{self.path}.{secrets.token_hex(8)}{TMP_TAIL}"
        fd = os.open(self.tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, self.mode)
        self.f = os.fdopen(fd, "wb" if self.binary else "w", **({} if self.binary else {"encoding": "utf-8"}))
        return self.f

    def _cleanup(self):
        try: os.unlink(self.tmp)
        except OSError as e:
            if not isinstance(e, FileNotFoundError):   # FileNotFoundError：已经没了就是收尾到位
                import logging
                logging.getLogger("bridge").warning("atomic_writer cleanup failed: %s (%s)", self.tmp, type(e).__name__)

    def __exit__(self, typ, value, tb):
        close_err = None
        try: self.f.close()
        except BaseException as e: close_err = e   # 缓冲的数据可能到 close 才落盘：这也是写失败，不能换到目标，也不能留临时文件
        if typ is None and close_err is None:
            try: os.replace(self.tmp, self.path)
            except BaseException:
                self._cleanup()
                raise
        else:
            self._cleanup()
            if close_err is not None:
                if typ is None: raise close_err
                import logging
                logging.getLogger("bridge").warning("atomic_writer close failed while handling another error: %s (%s)", self.tmp, type(close_err).__name__)
        return False

    # 两阶段写法（压缩这类“先写大文件、核完条件才换入”的）：with 块外自己掌握换入时机。close_pending 落盘关句柄但不换；
    # 核实完 commit() 原子换到目标，放弃就 rollback() 删掉临时名。close 失败的语义和 with 用法一样：丢临时名并抛。
    def close_pending(self):
        """缓冲落盘并关掉句柄，但不换到目标。close 失败时删掉临时名并抛错（和 with 用法同规矩）。"""
        if self.f is None: return
        err = None
        try: self.f.close()
        except BaseException as e: err = e
        self.f = None
        if err is not None:
            self._cleanup()
            self.tmp = ""
            raise err

    def commit(self):
        """close_pending 之后把临时名原子换到目标；换入失败删掉临时名再抛。"""
        self.close_pending()
        if not self.tmp: raise ValueError("atomic_writer: nothing to commit")
        err = None
        try: os.replace(self.tmp, self.path)
        except BaseException as e: err = e
        if err is not None:
            self._cleanup()
            self.tmp = ""
            raise err
        self.tmp = ""

    def rollback(self):
        """放弃这份还没换入的临时文件：关句柄、删临时名，什么都不换。放弃多半发生在另一个错误收尾中，
        close 的二次失败不能再抛出去盖住原错，记警告（文件反正要删，这份失败不影响结果）。"""
        if self.f is not None:
            err = None
            try: self.f.close()
            except BaseException as e: err = e
            self.f = None
            if err is not None:
                import logging
                logging.getLogger("bridge").warning("atomic_writer rollback close failed: %s (%s)", self.tmp, type(err).__name__)
        self._cleanup()
        self.tmp = ""


def create(path, data):
    """独占新建一个文件并写满：O_CREAT|O_EXCL|O_NOFOLLOW。路径上已经有东西（普通文件、软链接都算）就报 FileExistsError，不覆盖、不跟着写。
    写了一半出错，把自己刚建的那个没写完的删掉再报错，不留半截文件。"""
    if isinstance(data, str): check_state(path, data)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666)
    try:
        with os.fdopen(fd, "wb") as f: f.write(data if isinstance(data, bytes) else str(data).encode("utf-8"))
    except BaseException:
        try: os.unlink(path)
        except OSError: pass
        raise


def create_atomic(path, data, mode=0o600):
    """独占新建一个文件，别的进程要么看不到它、要么看到写满的那一份：先写满同目录的随机临时名（权限就是 mode，不受 umask 影响），
    再 os.link 到目标。目标路径上已经有东西（普通文件、软链接都算）就报 FileExistsError，不覆盖；并发的两个进程各写各的临时名，只有先 link 的那个成功，
    另一个收到 FileExistsError 去读已建成的那份。成败都清掉临时文件。调用方先建好上级目录。"""
    if isinstance(data, str): data = data.encode("utf-8")
    tmp = f"{path}.{secrets.token_hex(8)}{TMP_TAIL}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f: f.write(data)
        os.link(tmp, path)
    finally:
        try: os.unlink(tmp)
        except OSError as e:
            if not isinstance(e, FileNotFoundError):   # 已经没了就是收尾到位；别的删不掉只记一条日志，盖不住 link 的结果，也盖不住原来的错
                import logging
                logging.getLogger("bridge").warning("create_atomic cleanup failed: %s (%s)", tmp, type(e).__name__)


def read(path):
    """不跟软链接读一个普通文件的内容（字节）。路径最后一段是软链接，或者不是普通文件（目录、设备、管道），都报 OSError；管道不会把读取挂住。"""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode): raise OSError(errno.EINVAL, "not a regular file", path)
        with os.fdopen(fd, "rb", closefd=False) as f: return f.read()
    finally: os.close(fd)


def _jws(text, i):
    while i < len(text) and text[i] in " \t\r\n": i += 1
    return i


def _jstring(text, i):
    j = i + 1
    while j < len(text):
        if text[j] == "\\": j += 2
        elif text[j] == '"': return j + 1
        else: j += 1
    raise ValueError("JSON string is not closed")


def _jvalue(text, i):
    i = _jws(text, i)
    start = i
    if i >= len(text): raise ValueError("JSON value is missing")
    if text[i] == '"': return {"kind": "string", "start": start, "end": _jstring(text, i)}
    if text[i] == "{": return _jobject(text, i)
    if text[i] == "[":
        i += 1
        while True:
            i = _jws(text, i)
            if i < len(text) and text[i] == "]": return {"kind": "array", "start": start, "end": i + 1}
            v = _jvalue(text, i); i = _jws(text, v["end"])
            if i < len(text) and text[i] == ",": i += 1; continue
            if i < len(text) and text[i] == "]": return {"kind": "array", "start": start, "end": i + 1}
            raise ValueError("JSON array is not closed")
    j = i
    while j < len(text) and text[j] not in ",}] \t\r\n": j += 1
    if j == i: raise ValueError("JSON value is missing")
    return {"kind": "scalar", "start": start, "end": j}


def _jobject(text, i):
    start = i
    i += 1
    entries = []
    while True:
        i = _jws(text, i)
        if i < len(text) and text[i] == "}": return {"kind": "object", "start": start, "end": i + 1, "close": i, "entries": entries}
        ks = i
        if i >= len(text) or text[i] != '"': raise ValueError("JSON object key is missing")
        ke = _jstring(text, i)
        key = json.loads(text[ks:ke])
        i = _jws(text, ke)
        if i >= len(text) or text[i] != ":": raise ValueError("JSON object colon is missing")
        val = _jvalue(text, i + 1)
        entries.append({"key": key, "key_start": ks, "value": val})
        i = _jws(text, val["end"])
        if i < len(text) and text[i] == ",": i += 1; continue
        if i < len(text) and text[i] == "}": return {"kind": "object", "start": start, "end": i + 1, "close": i, "entries": entries}
        raise ValueError("JSON object is not closed")


def _jmerge(old, updates):
    if isinstance(old, dict) and isinstance(updates, dict):
        out = dict(old)
        for k, v in updates.items():
            if v is DELETE: out.pop(k, None)
            else: out[k] = _jmerge(out.get(k), v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
        return out
    return copy.deepcopy(updates)


def _jsame(a, b):
    """JSON 值的严格相等：Python 里 True == 1，但配置里布尔和数字不是一回事。"""
    if type(a) is not type(b): return False
    if isinstance(a, dict): return set(a) == set(b) and all(_jsame(a[k], b[k]) for k in a)
    if isinstance(a, list): return len(a) == len(b) and all(_jsame(x, y) for x, y in zip(a, b))
    return a == b


def _jindent(text):
    widths = []
    for line in text.splitlines():
        n = len(line) - len(line.lstrip(" "))
        if n and line.strip(): widths.append(n)
    return functools.reduce(math.gcd, widths) if widths else 2


def _jrender(value, level, unit):
    text = json.dumps(value, ensure_ascii=False, indent=unit)
    if "\n" not in text: return text
    pad = (unit if isinstance(unit, str) else " " * unit) * level
    lines = text.split("\n")
    return lines[0] + "".join("\n" + pad + x for x in lines[1:])


def _jpatch_text(text, updates):
    """按位置改原文：替换只盖掉原值那一段；没有的成员插在对象开头，原来在第一个成员前的空白原样留下，成了新成员和旧成员之间的间隔。"""
    root = _jvalue(text, 0)
    if root.get("kind") != "object": raise ValueError("top-level JSON value must be an object")
    unit = _jindent(text)
    edits = []

    def delete_runs(node, indices):
        """要删的成员按连续段换成文本区间。删中间/末尾时连同前一个逗号删；删开头一段时连同后一个逗号删。"""
        entries = node["entries"]
        indices = sorted(set(indices))
        runs = []
        for i in indices:
            if not runs or i != runs[-1][-1] + 1: runs.append([i])
            else: runs[-1].append(i)
        for run in runs:
            first, last = entries[run[0]], entries[run[-1]]
            if run[0] > 0:
                pos = first["key_start"] - 1
                while pos > node["start"] and text[pos] in " \t\r\n": pos -= 1
                if text[pos] == ",": yield pos, last["value"]["end"]
            elif run[-1] == len(entries) - 1:
                yield first["key_start"], last["value"]["end"]
            else:
                end = last["value"]["end"]
                comma = _jws(text, end)
                if comma < len(text) and text[comma] == ",": end = _jws(text, comma + 1)
                else: end = comma
                yield first["key_start"], end

    def patch_obj(node, current, upd, depth):
        missing, deleting = [], []
        for key, val in upd.items():
            found = [i for i, m in enumerate(node["entries"]) if m["key"] == key]
            if val is DELETE:
                if found: deleting.append(found[-1])
                continue
            if not found:
                missing.append((key, val)); continue
            member, old = node["entries"][found[-1]], (current or {}).get(key)
            child = member["value"]
            if isinstance(val, dict) and isinstance(old, dict) and child.get("kind") == "object":
                patch_obj(child, old, val, depth + 1)
            elif not _jsame(old, val):
                edits.append((child["start"], child["end"], _jrender(val, depth + 1, unit)))
        for a, b in delete_runs(node, deleting): edits.append((a, b, ""))
        if not missing: return
        pad = (" " * unit if isinstance(unit, int) else unit) * (depth + 1)
        closepad = (" " * unit if isinstance(unit, int) else unit) * depth
        parts = [json.dumps(k, ensure_ascii=False) + ": " + _jrender(v, depth + 1, unit) for k, v in missing]
        first = node["entries"][0] if node["entries"] else None
        leading = text[node["start"] + 1:first["key_start"]] if first else text[node["start"] + 1:node["close"]]
        pretty = "\n" in leading or "\r" in leading
        if not first:
            body = ("{\n" + pad + (",\n" + pad).join(parts) + "\n" + closepad + "}") if pretty else ("{" + ", ".join(parts) + "}")
            edits.append((node["start"], node["end"], body)); return
        if pretty:
            nl = "\r\n" if "\r\n" in leading else "\n"
            line_start = leading.rfind("\n") + 1
            indent = leading[line_start:]
            if indent.strip(): indent = pad
            addition = nl + indent + ("," + nl + indent).join(parts) + ","
        else:
            addition = ",".join(parts) + ","
        pos = node["start"] + 1
        edits.append((pos, pos, addition))

    data = json.loads(text)
    patch_obj(root, data, updates, 0)
    out = text
    for a, b, chunk in sorted(edits, key=lambda x: x[0], reverse=True): out = out[:a] + chunk + out[b:]
    return out


class _PatchRace(Exception):
    """patch_json 读完后、换上前，目标文件内容变了。"""


_PATCH_EXPECT = threading.local()
_NO_EXPECT = object()


def _write_exact_mode(path, text, mode):
    """write() 的同类写法，但换上去之前把权限调成和原文件完全一样；patch_json 专用。
    patch_json 在本线程登记了读到的原文时，换上之前再核一次；不一致就不换，交给调用方按新内容重试。"""
    tmp = f"{path}.{secrets.token_hex(8)}{TMP_TAIL}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try: os.fchmod(fd, mode)
        except (AttributeError, OSError): os.chmod(tmp, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        expect = getattr(_PATCH_EXPECT, "value", _NO_EXPECT)
        if expect is not _NO_EXPECT:
            try:
                with open(path, "rb") as f: now = f.read()
            except FileNotFoundError: now = None
            if now != expect: raise _PatchRace(path)
        os.replace(tmp, path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def patch_json(path, updates):
    """只改 JSON 对象里 updates 点名的键，别的字节（缩进、空行、键顺序）原样留下。
    updates 里值是对象且原值也是对象时递归补；没写的键不碰；值是 DELETE 时删掉这个键。路径是软链接时写它指向的真文件，权限保持原样；文件不存在时按 0600 新建。
    每次调用都在写前重新读文件，调用方不要拿旧对象自己拼整份再写；读到换之间文件变了就按新内容重算重试。返回有没有真的写。"""
    if not isinstance(updates, dict): raise TypeError("patch_json updates must be a dict")
    path = os.fspath(path)
    real = os.path.realpath(path)
    for _attempt in range(5):
        try:
            st = os.stat(real)
            mode = stat.S_IMODE(st.st_mode)
            if mode & 0o222 == 0:
                raise PermissionError(errno.EACCES, "target file is read-only (no write permission bits); chmod it writable or point the symlink at a writable file", real)
            with open(real, "rb") as f: raw = f.read()
            text = raw.decode("utf-8")
            data = json.loads(text)
            if not isinstance(data, dict): raise ValueError("top-level JSON value must be an object")
            exists = True
        except FileNotFoundError:
            mode, text, data, exists, raw = 0o600, "", {}, False, None
        merged = _jmerge(data, updates)
        if _jsame(merged, data): return False
        out = (json.dumps(merged, ensure_ascii=False, indent=2) + "\n") if not exists else _jpatch_text(text, updates)
        if not _jsame(json.loads(out), merged): raise ValueError("patch_json internal mismatch")
        _PATCH_EXPECT.value = raw
        try:
            _write_exact_mode(real, out, mode)
        except _PatchRace:
            continue
        finally:
            _PATCH_EXPECT.value = _NO_EXPECT
        return True
    raise RuntimeError(f"patch_json target keeps changing while patching: {real}")


def bump(path, key, seen=()):
    """只增不减的编号：取 max(计数文件里的, seen) + 1，先写盘再用。计数文件没了、坏了就从 seen 接着。调用方拿着锁。"""
    try:
        with open(path, encoding="utf-8") as f: st = json.load(f)
    except (OSError, ValueError): st = None
    st = st if isinstance(st, dict) else {}
    try: n = int(st.get(key) or 0)
    except (ValueError, TypeError): n = 0   # 只有这个键坏了：别的键照旧留着，不归零
    st[key] = 1 + max([n, *seen])
    write_json(path, st)
    return st[key]


def opened(path, flags=os.O_WRONLY | os.O_CREAT | os.O_APPEND, mode="a"):
    return os.fdopen(os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666), mode, encoding="utf-8")


def append(path, text):
    check_state(path, text, appended=True)
    with opened(path) as f: f.write(text)


def rotate_file(path, keep):
    """把 path 顺次轮转成 path.1、path.2……，最多保留 keep 份轮转文件；不覆盖已有轮转文件。
    最后一份位置已经被占了就返回 False，调用方据此停止写入；这样有界日志不会悄悄丢旧内容。路径和换入都只在这里做。"""
    if type(keep) is not int or keep < 1: return False
    path = os.fspath(path)
    if os.path.lexists(path + "." + str(keep)): return False
    for i in range(keep - 1, 0, -1):
        src, dst = path + "." + str(i), path + "." + str(i + 1)
        if os.path.lexists(src): os.replace(src, dst)
    if os.path.lexists(path): os.replace(path, path + ".1")
    return True


def sha256_file(path):
    with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()


FORBIDDEN_RMDIR = ".git"   # 路径里带着这一段的目录不删：仓库的、工作树的（它是一个文件）、子模块的都算
BARE_REPO = ("HEAD", "objects", "refs")   # 裸仓库（名字多半是 xxx.git）下面直接有这三样、没有 .git：也当仓库根，不删
OWNED_MARKER = ".yb-owned-workspace"   # 服务自己建的一次性工作区的归属标记：建出来 mark_owned 写在它顶上，用完 rmdir_owned 只认带着它的
OWNED_TEXT = b"yonty-bot owned workspace\n"


def repo_root(path):
    """path 是 git 仓库或工作树的根：下面直接有 .git（目录是普通仓库，文件是工作树、子模块），或者自己是裸仓库（HEAD 文件 + objects、refs 目录）。"""
    if os.path.lexists(os.path.join(path, FORBIDDEN_RMDIR)): return True
    return os.path.isfile(os.path.join(path, BARE_REPO[0])) and all(os.path.isdir(os.path.join(path, x)) for x in BARE_REPO[1:])


def _refusal(what, reason, target, root="", why=""):
    """删除入口拒绝了一次：记一条服务日志，说清哪个入口、为什么、要删的是什么（给了根目录的说清它想在哪个根下删）。"""
    import logging
    logging.getLogger("bridge").warning("%s refused (%s): %s%s%s", what, reason, target, " under " + str(root) if root else "", " for " + why if why else "")


def _delete_checked(target, root, why, what, repo_roots=False):
    """rmdir_under、remove_under、rmdir_owned、rmdir_tree_under 共用的路径核：通过返回 (绝对目标, 真实目标, 绝对根, 真实根)，拒绝记日志返回 None。
    repo_roots=True 是删服务自己建的仓库根的两个入口（rmdir_owned、rmdir_tree_under）：“目标是仓库根、工作树根”这一条不在核里拒，由入口自己定放行条件
    （归属标记、专属父目录的下一级）；其余几条它们一条不少。"""
    def no(reason):
        _refusal(what, reason, target, root, why)
        return None
    if not isinstance(target, str) or not isinstance(root, str) or not target.strip() or not root.strip(): return no("empty path")
    try:
        a_t, a_r = os.path.abspath(target), os.path.abspath(root)
        r_t, r_r = os.path.realpath(a_t), os.path.realpath(a_r)
    except OSError as e: return no("path resolution failed (" + type(e).__name__ + ")")   # realpath 解析到一半路径被竞争删掉：核不准就不删
    if not a_t.startswith(a_r + os.sep) or not r_t.startswith(r_r + os.sep): return no("not strictly under its root")
    if any(x == FORBIDDEN_RMDIR for x in a_t.split(os.sep) + a_r.split(os.sep) + r_t.split(os.sep) + r_r.split(os.sep)): return no(".git in the path")
    try: cwd = os.getcwd()
    except OSError as e: return no("current directory unknown (" + type(e).__name__ + ")")   # 当前目录都拿不准：核不了“目标是不是把它套在里面”，不删
    app = os.path.dirname(os.path.abspath(__file__))
    for anchor in (os.sep, os.path.expanduser("~"), app, os.path.dirname(app), cwd):
        if not anchor: continue
        try: anchor = os.path.realpath(anchor)
        except OSError as e: return no("path resolution failed (" + type(e).__name__ + ")")
        if anchor == r_r: return no("root is a protected directory")
        if anchor == r_t or anchor.startswith(r_t + os.sep): return no("target is (or contains) a protected directory")
    if not repo_roots and (repo_root(a_t) or repo_root(r_t)): return no("target looks like a repository or worktree root")
    return a_t, r_t, a_r, r_r


def _delete_failed(what, target, err):
    """删除动作本身没做成：原因记进服务日志，返回值照旧告诉调用方没删。"""
    import logging
    logging.getLogger("bridge").warning("%s failed (%s): %s", what, type(err).__name__, target)
    return False


def _open_real_root_fd(real_root, wf):
    """从 / 逐级 openat 到 realpath 解出的根。realpath 是调用方给的信任起点；之后任何一级变成软链就拒，打开过的级由目录句柄钉住。"""
    fd = os.open(os.sep, wf.dir_open_flags())
    try:
        for part in [x for x in real_root.split(os.sep) if x]:
            nxt = os.open(part, wf.dir_open_flags(), dir_fd=fd)
            os.close(fd); fd = nxt
        return fd
    except BaseException:
        os.close(fd); raise


def _delete_parent_fds(wf, chk):
    """按核对时的真实根打开目录句柄，再逐级走到目标的父目录。返回（根 fd, 父目录 fd, 最后一段名字）；调用方负责关两个 fd。"""
    a_t, _r_t, a_r, r_r = chk
    rfd = _open_real_root_fd(r_r, wf)
    try:
        pfd, name, _shown = wf.parent_rel(rfd, os.path.relpath(a_t, a_r))
        return rfd, pfd, name
    except BaseException:
        os.close(rfd); raise


def rmdir_under(target, root, why=""):
    """删目录只走这一个入口：target 必须严格在这个功能自己的根目录 root 之下才删，不然拒绝、记一条日志，不删。
    target 和 root 都先取真实路径（realpath）再比：target 的绝对路径和真实路径都要在 root 的下面（root 自己是软链接、target 隔着软链接指到外面的都不算）；
    四条路径里都不许有 .git，target（绝对路径和真实路径）自己也不许是仓库根、工作树根、裸仓库的根；
    root 和 target 都不许是根目录、家目录、应用目录、应用目录的上一级（仓库根、工作树根、实例目录）、当前目录，target 也不许把它们套在里面——
    版本根目录的缺省值没换成临时目录的测试、从记下的程序路径往上取出来的目录，都在这里拦下。
    核对时的真实根用目录句柄钉住，删除全程 dir_fd/unlinkat；root 自己按调用方给的信任起点解开后钉住，
    目标路径的中间任何一级是软链接都拒绝（即使它仍指向根内），核对后 root 的上级或目标路径中间一级被换成软链也不会跟到根外。
    target 自己是软链接的：只删这一个链接，不跟进去删它指的东西。返回 True 是删了（本来就不在也算），False 是拒绝了。"""
    chk = _delete_checked(target, root, why, "rmdir_under")
    return _rmdir_checked(chk, "rmdir_under") if chk else False


def _rmdir_checked(chk, what, admit=None):
    """三个删目录入口共用的删除动作。chk 是 _delete_checked 核过的结果；admit 是入口自己的放行条件（拿着钉住的父目录句柄和目标的名字看，
    返回 False 表示这个入口不删，日志由它记），不给就是 rmdir_under（核里已经拒完）。"""
    a_t = chk[0]
    if not os.path.lexists(a_t): return True   # 本来就不在：没事可做
    wf = _wfpath()
    try:
        try: rfd, pfd, name = _delete_parent_fds(wf, chk)
        except wf.WriteRefused as e:
            if e.kind == "missing": return True
            raise
        try:
            try: st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
            except FileNotFoundError: return True
            if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                if admit is not None and not admit(wf, pfd, name, what): return False
                wf.remove_tree_at(pfd, name)
            elif stat.S_ISLNK(st.st_mode): os.unlink(name, dir_fd=pfd)
            else: return False
            return True
        finally:
            os.close(pfd); os.close(rfd)
    except (OSError, wf.WriteRefused) as e: return _delete_failed(what, a_t, e)


def mark_owned(d):
    """给服务自己建的一次性工作区写归属标记：建出来马上写，用完只经 rmdir_owned 删。"""
    write(os.path.join(os.fspath(d), OWNED_MARKER), OWNED_TEXT.decode("ascii"))


def _owned(wf, pfd, name, what):
    """rmdir_owned 的放行条件：目标顶上有服务写的归属标记。目标经钉住的父目录句柄打开（不跟软链接），标记只认普通文件、内容对得上。
    没有标记（没写过、写丢了）是拒；标记在却读不了（权限不够、盘读错）是没办成，不是“没标记”：两者在日志里分开说，都照旧不删。
    目标自己打不开、标记之外读错这些核不了的错误照旧抛给 _rmdir_checked 记成一次失败，不在这里吞。"""
    fd = os.open(name, wf.dir_open_flags(), dir_fd=pfd)
    try:
        with os.scandir(fd) as it: ent = next((e for e in it if e.name == OWNED_MARKER), None)
        if ent is None: why = "no ownership marker"
        elif not ent.is_file(follow_symlinks=False): why = "ownership marker is not a regular file"
        else:
            mfd = os.open(OWNED_MARKER, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), dir_fd=fd)
            try:
                try: why = "" if os.read(mfd, 256) == OWNED_TEXT else "ownership marker does not match"
                except OSError as e: why = "ownership marker unreadable (" + errno.errorcode.get(e.errno, type(e).__name__) + ")"
            finally: os.close(mfd)
    finally: os.close(fd)
    if why: _refusal(what, why, name)
    return not why


def rmdir_owned(target, root, why=""):
    """删服务自己建的一次性工作区（探针工作区）：建的时候 mark_owned 在它顶上写了归属标记，用完只经这里删。
    路径核跟 rmdir_under 同一份（严格在 root 之下、路径里没有 .git、root 和 target 都不是根目录、家目录、应用目录、当前目录，target 也不把它们套在里面，
    中间任何一级是软链接都拒绝），只多放行一条：目标自己是仓库根、工作树根的不在这里拒——探针工作区里服务自己 git init 过，本来就该是仓库根。
    放行看标记：从钉住的父目录句柄打开目标，顶上有归属标记（普通文件、内容对得上）才删；没有标记的仓库根照旧拒、记一条日志。
    rmdir_under 对仓库根的拒删一点没松：别处的仓库根、工作树根它还是不删。返回 True 是删了（本来就不在也算），False 是拒绝了。"""
    chk = _delete_checked(target, root, why, "rmdir_owned", repo_roots=True)
    return _rmdir_checked(chk, "rmdir_owned", _owned) if chk else False


def rmdir_tree_under(target, root, why=""):
    """删服务自己建的 git 工作树、独立 clone（任务的工作区）：它们自己是仓库根、工作树根，rmdir_under 不删，只经这里。
    root 是只放服务自己建的工作区的专属父目录，target 只能是它的下一级（绝对路径、真实路径都算）：路径核跟 rmdir_under 同一份，只少“目标是仓库根”这一条，
    别的目录当根、要删的再往下一级（工作区里面的子目录）、根目录外的一律拒，记一条日志；路径里有 .git 的照旧拒（.git 自己、子模块不在这里删）。
    返回 True 是删了（本来就不在也算），False 是拒绝了。"""
    chk = _delete_checked(target, root, why, "rmdir_tree_under", repo_roots=True)
    if not chk: return False
    a_t, r_t, a_r, r_r = chk
    if os.path.dirname(a_t) != a_r or os.path.dirname(r_t) != r_r:
        _refusal("rmdir_tree_under", "not a direct child of its root", target, root, why); return False
    return _rmdir_checked(chk, "rmdir_tree_under")


_WFPATH = None

def _wfpath():
    """同目录 wfpath 按路径加载：测试里一个进程有几个实例，不能靠 sys.modules 的名字缓存拿错实例；本模块一份实例一份，加载过一次放着。"""
    global _WFPATH
    if _WFPATH is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wfpath.py")
        st = os.stat(p)
        key = "yb_wfpath_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _WFPATH = m
    return _WFPATH


def remove_under(target, root, why=""):
    """删一个普通文件或软链接，路径核和 rmdir_under 同一份；目录不删（删目录用 rmdir_under）。返回 True 是删了或本来就不在。
    核对时的真实根用目录句柄钉住，逐级 openat 进父目录，最后 unlinkat 删目标本身；root 自己按调用方给的信任起点解开后钉住，
    目标路径的中间任何一级是软链接都拒绝（即使它仍指向根内），核对后中间一级被换成软链也不会跟到根外。"""
    chk = _delete_checked(target, root, why, "remove_under")
    if not chk: return False
    a_t = chk[0]
    if not os.path.lexists(a_t): return True
    wf = _wfpath()
    try:
        try: rfd, pfd, name = _delete_parent_fds(wf, chk)
        except wf.WriteRefused as e:
            if e.kind == "missing": return True
            raise
        try:
            try: st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
            except FileNotFoundError: return True
            if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode): return False
            os.unlink(name, dir_fd=pfd)
            return True
        finally:
            os.close(pfd); os.close(rfd)
    except (OSError, wf.WriteRefused) as e: return _delete_failed("remove_under", a_t, e)
