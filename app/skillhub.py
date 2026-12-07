#!/usr/bin/env python3
"""SkillHub：登记、哈希、状态、挂载、完整性核对。

Input:  tk（调用方加载的 tasks 模块）、skillhub 操作请求、实例目录和项目工作树
Output: skillhub/<名字>/ 下唯一真身；state/skillhub.json 的登记和挂载状态；工作树里的 .claude/skills/<名字> 软链接和精确 exclude；提示里的已挂载清单
Pos:    tasks.py 按文件路径加载。登记从来源根 fd 一趟复制：每个对象打开后先 fstat 校验，再从同一个 fd 读内容；
        Hub、state、exclude 和链接的写入都逐级打开父目录并用 dir_fd 操作，不跟软链接
"""
import errno, fcntl, hashlib, importlib.util, json, logging, os, re, stat, subprocess, threading, time

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
MAX_FILE = 256 * 1024
MAX_FILES = 200
MAX_DEPTH = 16
PREPARE_TIMEOUT = 30.0
LINK_DIR = os.path.join(".claude", "skills")
log = logging.getLogger("skillhub")


def _app_mod(name):
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location("skillhub_" + name + "_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


wfpath = _app_mod("wfpath")
i18n = _app_mod("i18n")
agents = _app_mod("agents")


def hub(tk): return os.path.join(tk.ROOT, "skillhub")
def state_path(tk): return os.path.join(tk.ROOT, "state", "skillhub.json")
def lock_path(tk): return os.path.join(tk.ROOT, "state", ".skillhub.lock")


def empty(): return {"seq": 0, "skills": {}, "mounts": {}, "alerts": {}, "alerting": {}, "pending": {}}


def load_diag(tk):
    """读 SkillHub 状态，并把“读不到/读坏”告诉调用方；形状不对的键按缺失处理。"""
    try:
        fd = wfpath.open_file_fd(state_path(tk), os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            data = b""
            while True:
                b = os.read(fd, 65536)
                if not b: break
                data += b
        finally: os.close(fd)
        d = json.loads(data.decode("utf-8"))
    except FileNotFoundError:
        d, err = {}, ""
    except (OSError, ValueError) as e:
        d, err = {}, str(e)
    else:
        err = ""
    if not isinstance(d, dict):
        d, err = {}, err or "state is not a JSON object"
    out = empty()
    for k in out:
        if isinstance(d.get(k), type(out[k])): out[k] = d[k]
    return out, err


def load(tk):
    return load_diag(tk)[0]


def save(tk, d):
    wfpath.write_atomic(state_path(tk), json.dumps(d, ensure_ascii=False, indent=1), create_parent=True)


class LockTimeout(TimeoutError):
    """SkillHub 锁在调用方给的时间内没拿到。"""


class PrepareTimeout(TimeoutError):
    """任务工作树的 SkillHub 准备超过总时限。"""


class _Deadline:
    def __init__(self, seconds): self.end = time.monotonic() + float(seconds)
    def remaining(self): return self.end - time.monotonic()
    def check(self):
        if self.remaining() <= 0: raise PrepareTimeout(f"SkillHub preparation exceeded {PREPARE_TIMEOUT:.0f} seconds")


class _SecureLock:
    """skillhub 状态锁：锁文件自己的父路径也逐级确认，不在软链接目录里另建一把锁。timeout 不是 None 时非阻塞轮询到超时。"""

    def __init__(self, path, timeout=None): self.path, self.f, self.timeout = path, None, timeout

    def __enter__(self):
        fd = wfpath.open_file_fd(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, create_parent=True)
        self.f = os.fdopen(fd, "a", encoding="utf-8")
        if self.timeout is None:
            fcntl.flock(self.f, fcntl.LOCK_EX)
            return self
        end = time.monotonic() + max(0.0, float(self.timeout))
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN):
                    self.f.close(); self.f = None; raise
                left = end - time.monotonic()
                if left <= 0:
                    self.f.close(); self.f = None
                    raise LockTimeout(f"SkillHub lock was not acquired within {self.timeout:.1f} seconds") from None
                time.sleep(min(0.05, left))

    def __exit__(self, *a):
        try:
            if self.f: fcntl.flock(self.f, fcntl.LOCK_UN)
        finally:
            if self.f: self.f.close()


def json_text(x):
    """进 JSON 回执或日志的错误文字：非 UTF-8 代理字符换成可编码的替代符，保证回执始终是合法 JSON。"""
    return str(x).encode("utf-8", "replace").decode("utf-8")


def shown_path(x):
    """给错误文字用的路径：正常 UTF-8 原样，代理字符写成反斜杠转义。"""
    return str(x).encode("utf-8", "backslashreplace").decode("utf-8")


def fail(error, **kw):
    return dict({"ok": False, "error": json_text(error)}, **kw)


def valid_name(name): return bool(NAME_RE.fullmatch(str(name or "")))


def clean_prompt_text(x):
    """进提示的不可信文本：沿用智能体显示清洗去控制/双向/零宽字符，再压成一行、截 120 字。"""
    s = agents._clean(str(x or ""), 2000)
    return re.sub(r"\s+", " ", s).strip()[:120]


class _SourceForbid:
    """SkillHub 来源的禁区：wfpath 的凭据/私密/系统目录，加整个实例目录；每级都按 (st_dev, st_ino) 认。"""

    def __init__(self, tk):
        self.tk, self.inner = tk, wfpath._Forbid(tk.ROOT, tk.CFG)
        self.ids = dict(self.inner.ids)
        self.root = os.path.realpath(tk.ROOT)
        try: st = os.stat(self.root)
        except OSError: return
        self.ids[(st.st_dev, st.st_ino)] = "inside the instance directory"

    def string(self, p):
        q = os.path.normpath(p)
        if wfpath.under(q, [self.root]): return "inside the instance directory"
        return self.inner.string(q)

    def fd_check(self, fd, where):
        try: st = os.fstat(fd)
        except OSError as e: raise wfpath.WorkflowError(f"cannot confirm skill source identity at {where}: {e.strerror or type(e).__name__}") from None
        why = self.ids.get((st.st_dev, st.st_ino), "")
        if why: raise wfpath.WorkflowError(f"skill source {where} is forbidden: {why}")


def open_source(tk, src):
    raw = str(src or "").strip()
    if not raw: raise ValueError("--from is empty")
    if "\0" in raw: raise ValueError("source path contains NUL")
    p = os.path.abspath(os.path.expanduser(raw))
    fb = _SourceForbid(tk)
    fd, shown = wfpath._open_secure(p, True, f"source is missing: {p}", fb)
    return fd, shown, fb


def source_error(tk, src):
    try:
        fd, _, _ = open_source(tk, src)
        os.close(fd)
        return ""
    except (OSError, ValueError, wfpath.WorkflowError) as e:
        return str(e)


def _same_node(a, b): return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _sig(st): return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _close(fd):
    if fd is not None: os.close(fd)


def _write_all(fd, data):
    off = 0
    while off < len(data):
        n = os.write(fd, data[off:])
        if n <= 0: raise OSError("short write")
        off += n


def _depth(rel):
    return len(rel.split(os.sep)) if rel else 0


def _read_tree(rootfd, dstfd=None, forbid=None, deadline=None):
    """Validate and fingerprint an open tree in one pass. If dstfd is given, copy bytes from the same source fds while reading them.
    显式栈遍历，不用递归：超过 MAX_DEPTH 层按不合规失败，深度再大也不会先把解释器栈用光。"""
    entries, capture, count = {}, [b""], 0

    def check_time():
        if deadline: deadline.check()

    def open_frame(sfd, dfd, rel):
        check_time()
        try: sig0 = _sig(os.fstat(sfd))
        except OSError as e: raise ValueError(f"cannot stat source directory {shown_path(rel or '.')}: {e.strerror or type(e).__name__}") from None
        try: rows = list(os.scandir(sfd))
        except OSError as e: raise ValueError(f"cannot read directory {shown_path(rel or '.')}: {e.strerror or type(e).__name__}") from None
        return {"sfd": sfd, "dfd": dfd, "rel": rel, "sig0": sig0, "rows": rows, "i": 0}

    def close_frame(fr):
        if not fr["rel"]: return   # 根 fd 是调用方的
        _close(fr["dfd"]); _close(fr["sfd"])

    stack = []
    try:
        stack.append(open_frame(rootfd, dstfd, ""))
        while stack:
            check_time()
            fr = stack[-1]
            if fr["i"] >= len(fr["rows"]):
                try: sig1 = _sig(os.fstat(fr["sfd"]))
                except OSError as e: raise ValueError(f"cannot stat source directory {shown_path(fr['rel'] or '.')}: {e.strerror or type(e).__name__}") from None
                if sig1 != fr["sig0"]: raise ValueError(f"source directory changed while copying: {shown_path(fr['rel'] or '.')}")
                close_frame(fr)
                stack.pop()
                continue
            x = fr["rows"][fr["i"]]; fr["i"] += 1
            name = x.name
            r = os.path.join(fr["rel"], name) if fr["rel"] else name
            try: name.encode("utf-8")
            except UnicodeEncodeError: raise ValueError("non-UTF-8 file name: " + shown_path(r)) from None
            try: st = os.stat(name, dir_fd=fr["sfd"], follow_symlinks=False)
            except OSError as e: raise ValueError(f"source changed while copying {shown_path(r)}: {e.strerror or type(e).__name__}") from None
            if stat.S_ISLNK(st.st_mode): raise ValueError(f"symlink not allowed: {shown_path(r)}")
            if stat.S_ISDIR(st.st_mode):
                if _depth(r) > MAX_DEPTH: raise ValueError(f"directory tree over {MAX_DEPTH} levels: {shown_path(r)}")
                cfd = None
                ndfd = None
                try:
                    try: cfd = os.open(name, wfpath.dir_open_flags(), dir_fd=fr["sfd"])
                    except OSError as e: raise ValueError(f"cannot open source directory {shown_path(r)} safely: {e.strerror or type(e).__name__}") from None
                    cst = os.fstat(cfd)
                    if not stat.S_ISDIR(cst.st_mode) or not _same_node(st, cst): raise ValueError(f"source directory changed while opening: {shown_path(r)}")
                    if forbid: forbid.fd_check(cfd, r)
                    mode = stat.S_IMODE(cst.st_mode)
                    if fr["dfd"] is not None:
                        try: os.mkdir(name, mode, dir_fd=fr["dfd"])
                        except OSError as e: raise ValueError(f"cannot create destination directory {shown_path(r)}: {e.strerror or type(e).__name__}") from None
                        ndfd = os.open(name, wfpath.dir_open_flags(), dir_fd=fr["dfd"])
                        mode = stat.S_IMODE(os.fstat(ndfd).st_mode)
                    entries[r] = {"dir": True, "mode": mode}
                    stack.append(open_frame(cfd, ndfd, r))
                    cfd = ndfd = None   # 所有权交给 frame
                finally:
                    _close(ndfd); _close(cfd)
            elif stat.S_ISREG(st.st_mode):
                if count >= MAX_FILES: raise ValueError(f"more than {MAX_FILES} files")
                ffd = None
                outfd = None
                try:
                    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
                    try: ffd = os.open(name, flags, dir_fd=fr["sfd"])
                    except OSError as e: raise ValueError(f"cannot open source file {shown_path(r)} safely: {e.strerror or type(e).__name__}") from None
                    fst = os.fstat(ffd)
                    if not stat.S_ISREG(fst.st_mode) or not _same_node(st, fst): raise ValueError(f"source file changed while opening: {shown_path(r)}")
                    if fst.st_nlink != 1: raise ValueError(f"hard-linked file: {shown_path(r)}")
                    if fst.st_size > MAX_FILE: raise ValueError(f"file over 256KB: {shown_path(r)}")
                    if forbid: forbid.fd_check(ffd, r)
                    sigf = _sig(fst)
                    if fr["dfd"] is not None:
                        oflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                        try: outfd = os.open(name, oflags, stat.S_IMODE(fst.st_mode), dir_fd=fr["dfd"])
                        except OSError as e: raise ValueError(f"cannot create destination file {shown_path(r)}: {e.strerror or type(e).__name__}") from None
                    h, total = hashlib.sha256(), 0
                    while True:
                        check_time()
                        try: b = os.read(ffd, 65536)
                        except OSError as e: raise ValueError(f"cannot read source file {shown_path(r)}: {e.strerror or type(e).__name__}") from None
                        if not b: break
                        total += len(b)
                        if total > MAX_FILE: raise ValueError(f"file over 256KB while reading: {shown_path(r)}")
                        h.update(b)
                        if r == "SKILL.md" and len(capture[0]) < 8192: capture[0] += b[:8192 - len(capture[0])]
                        if outfd is not None: _write_all(outfd, b)
                    fst2 = os.fstat(ffd)
                    if _sig(fst2) != sigf or total != fst.st_size: raise ValueError(f"source file changed while reading: {shown_path(r)}")
                    mode = stat.S_IMODE(os.fstat(outfd).st_mode) if outfd is not None else stat.S_IMODE(fst.st_mode)
                    entries[r] = {"sha256": h.hexdigest(), "size": total, "mode": mode}
                    count += 1
                finally:
                    _close(outfd); _close(ffd)
            else:
                raise ValueError(f"not a regular file or directory: {shown_path(r)}")
    except Exception:
        for fr in reversed(stack): close_frame(fr)
        raise
    if "SKILL.md" not in entries: raise ValueError("SKILL.md is missing")
    return entries, capture[0]

def scan(root, deadline=None):
    """Validate and fingerprint a skill directory. The root path is opened once; every descendant is opened by dir_fd."""
    fd = wfpath.open_dir_fd(root)
    try: return _read_tree(fd, deadline=deadline)[0]
    finally: os.close(fd)


def digest(entries):
    h = hashlib.sha256()
    for rel in sorted(entries):
        e = entries[rel]
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0")
        h.update((f"dir\0{e['mode']:o}\0" if e.get("dir") else f"file\0{e['mode']:o}\0{e['size']}\0{e['sha256']}\0").encode())
    return h.hexdigest()


def summary_text(text):
    lines = str(text or "").splitlines()

    def description(line):
        s = line.strip()
        if not s.lower().startswith("description:"): return ""
        return s.split(":", 1)[1].strip().strip("'\"")

    start = 0
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:80], 1):
            if line.strip() == "---": start = i + 1; break
            val = description(line)
            if val: return val
    for line in lines[start:80]:
        s = line.strip()
        if not s: continue
        val = description(line)
        return val or s
    return ""


def summary_of(root):
    try:
        fd = wfpath.open_dir_fd(root)
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
            ffd = os.open("SKILL.md", flags, dir_fd=fd)
            try:
                data = b""
                while len(data) < 8192:
                    b = os.read(ffd, 8192 - len(data))
                    if not b: break
                    data += b
            finally: os.close(ffd)
        finally: os.close(fd)
    except (OSError, ValueError): return ""
    return summary_text(data.decode("utf-8", "replace"))


def _stat_at(fd, name):
    try: return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError: return None


def _remove_at(fd, name):
    try: wfpath.remove_tree_at(fd, name)
    except FileNotFoundError: pass


def _self_heal_locked(tk):
    """在锁内清理中断登记：pending 里的 staging/backup 回滚或删除；没登记的 Hub 项和临时项删除。返回错误文字，正常是空串。"""
    hd = hub(tk)
    if not os.path.lexists(hd): return ""
    try: hfd = wfpath.open_dir_fd(hd)
    except (OSError, ValueError) as e: return str(e)
    try:
        st = load(tk)
        names = {x.name for x in os.scandir(hfd)}
        changed = False
        pending = st.get("pending") if isinstance(st.get("pending"), dict) else {}
        for name, p in list(pending.items()):
            if valid_name(name) and isinstance(p, dict):
                tmp = os.path.basename(str(p.get("tmp") or ""))
                backup = os.path.basename(str(p.get("backup") or ""))
                had_target = bool(p.get("had_target"))
                if backup and backup in names:
                    if name in names:
                        _remove_at(hfd, name); names.discard(name)
                    os.rename(backup, name, src_dir_fd=hfd, dst_dir_fd=hfd)
                    names.discard(backup); names.add(name)
                elif not had_target and name in names:
                    _remove_at(hfd, name); names.discard(name)
                if tmp and tmp in names:
                    _remove_at(hfd, tmp); names.discard(tmp)
            st["pending"].pop(name, None); changed = True
        for x in sorted(names):
            if x not in st["skills"]:
                _remove_at(hfd, x); changed = True
        if changed: save(tk, st)
        return ""
    except (OSError, ValueError) as e:
        return str(e)
    finally:
        os.close(hfd)


def self_heal(tk):
    """服务启动时跑一次的自愈。返回错误文字；调用方记日志，不让启动失败。"""
    with _SecureLock(lock_path(tk)):
        return _self_heal_locked(tk)


def register(tk, name, src, replace=False):
    name = str(name or "")
    if not valid_name(name): return fail("invalid skill name")
    try:
        with _SecureLock(lock_path(tk)):
            heal_err = _self_heal_locked(tk)
            if heal_err: return fail("SkillHub directory is unsafe: " + heal_err)
            srcfd = None
            hfd = None
            dstfd = None
            try:
                srcfd, _shown, fb = open_source(tk, src)
                hd = hub(tk)
                hfd = wfpath.open_dir_fd(hd, create=True)
                token = f".{name}.{os.getpid()}.{time.time_ns()}"
                staging, backup, target_name = token + ".tmp", token + ".old", name
                try:
                    os.mkdir(staging, 0o755, dir_fd=hfd)
                    dstfd = os.open(staging, wfpath.dir_open_flags(), dir_fd=hfd)
                    entries, skill_bytes = _read_tree(srcfd, dstfd, fb)
                    os.close(dstfd); dstfd = None
                except Exception:
                    try: _remove_at(hfd, staging)
                    except Exception: pass
                    raise
                sha = digest(entries)
                files = sum(1 for x in entries.values() if not x.get("dir"))
                st = load(tk)
                cur = st["skills"].get(name)
                target = os.path.join(hd, name)
                _hub_entries, hub_sha, hub_err = current(target)
                intact = bool(cur and not hub_err and hub_sha == cur.get("sha256"))
                target_exists = _stat_at(hfd, name) is not None
                if cur and cur.get("sha256") == sha and intact:
                    _remove_at(hfd, staging)
                    return {"ok": True, "name": name, "changed": "none", "sha256": sha, "files": files}
                if cur and not replace and cur.get("sha256") != sha:
                    _remove_at(hfd, staging)
                    return fail("a different skill with this name is already registered; use --replace", name=name, sha256=cur.get("sha256", ""), files=int(cur.get("files") or 0))
                if not cur and target_exists:
                    _remove_at(hfd, staging)
                    return fail("an unregistered directory already exists in the Hub")
                st["pending"][name] = {"tmp": staging, "backup": backup if target_exists else "", "had_target": target_exists,
                                       "sha256": sha, "files": files, "at": time.time()}
                save(tk, st)
                try:
                    if target_exists: os.rename(name, backup, src_dir_fd=hfd, dst_dir_fd=hfd)
                    os.rename(staging, name, src_dir_fd=hfd, dst_dir_fd=hfd)
                except OSError:
                    _self_heal_locked(tk)
                    raise
                st["seq"] = int(st.get("seq") or 0) + 1
                st["skills"][name] = {"sha256": sha, "files": files, "entries": entries,
                                      "summary": clean_prompt_text(summary_text(skill_bytes.decode("utf-8", "replace"))), "registered": time.time()}
                st["alerts"].pop(name, None)
                st["alerting"].pop(name, None)
                st["pending"].pop(name, None)
                save(tk, st)
                forget_integrity(target)
                if target_exists:
                    try: _remove_at(hfd, backup)
                    except OSError as e: log.warning("SkillHub backup cleanup failed for %s: %s", name, e)
                return {"ok": True, "name": name, "changed": "updated" if cur else "created", "sha256": sha, "files": files}
            except (OSError, ValueError, wfpath.WorkflowError) as e:
                try: _self_heal_locked(tk)
                except Exception: pass
                return fail(str(e))
            finally:
                _close(dstfd); _close(hfd); _close(srcfd)
    except (OSError, ValueError, wfpath.WorkflowError) as e:
        return fail(str(e))


def current(root, deadline=None):
    try:
        es = scan(root, deadline=deadline)
        return es, digest(es), ""
    except (OSError, ValueError) as e:
        return {}, "", str(e)


def tree_meta_signature(root, deadline=None):
    """一棵树的元数据签名：文件数，加每个对象的路径、类型、大小和 mtime_ns。只 stat，不读文件内容。"""
    try: rootfd = wfpath.open_dir_fd(root)
    except (OSError, ValueError) as e: raise ValueError(str(e)) from None
    meta, files = [], 0
    stack = [(rootfd, "", False)]   # (目录 fd, rel, fd 是否归这里关)；根 fd 在最后统一关
    try:
        while stack:
            if deadline: deadline.check()
            sfd, rel, owned = stack.pop()
            try:
                try: rows = list(os.scandir(sfd))
                except OSError as e: raise ValueError(f"cannot read directory {shown_path(rel or '.')}: {e.strerror or type(e).__name__}") from None
                for x in rows:
                    name = x.name
                    r = os.path.join(rel, name) if rel else name
                    try: st = os.stat(name, dir_fd=sfd, follow_symlinks=False)
                    except OSError as e: raise ValueError(f"cannot stat {shown_path(r)}: {e.strerror or type(e).__name__}") from None
                    if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                        if _depth(r) > MAX_DEPTH: raise ValueError(f"directory tree over {MAX_DEPTH} levels: {shown_path(r)}")
                        kind = "dir"
                        try: cfd = os.open(name, wfpath.dir_open_flags(), dir_fd=sfd)
                        except OSError as e: raise ValueError(f"cannot open directory {shown_path(r)}: {e.strerror or type(e).__name__}") from None
                        try:
                            cst = os.fstat(cfd)
                            if not stat.S_ISDIR(cst.st_mode) or not _same_node(st, cst): raise ValueError(f"directory changed while opening: {shown_path(r)}")
                        except Exception:
                            os.close(cfd); raise
                        stack.append((cfd, r, True))
                    elif stat.S_ISREG(st.st_mode):
                        kind = "file"; files += 1
                    else:
                        kind = "other"
                    meta.append((r, kind, int(st.st_size), int(st.st_mtime_ns)))
            finally:
                if owned: os.close(sfd)
    finally:
        while stack:
            fd, _rel, owned = stack.pop()
            if owned: os.close(fd)
        os.close(rootfd)
    h = hashlib.sha256()
    h.update(f"files\0{files}\0".encode())
    for rel, kind, size, mtime_ns in sorted(meta):
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0")
        h.update(f"{kind}\0{size}\0{mtime_ns}\0".encode())
    return files, h.hexdigest()


_INTEGRITY_CACHE = {}
_INTEGRITY_LOCK = threading.Lock()


def forget_integrity(path):
    """登记、删除改写过 Hub 后，丢掉这个路径的完整性缓存。"""
    key0 = os.path.abspath(path)
    with _INTEGRITY_LOCK:
        for key in [k for k in _INTEGRITY_CACHE if k[0] == key0]: _INTEGRITY_CACHE.pop(key, None)


def skill_intact(tk, st, name, deadline=None):
    """Hub 内容是不是还等于登记哈希。元数据签名没变时用本进程缓存，不重读全部文件。"""
    rec = (st.get("skills") or {}).get(name) or {}
    path = os.path.join(hub(tk), name)
    try: sig = tree_meta_signature(path, deadline=deadline)
    except (OSError, ValueError) as e: return False, "", str(e)
    key = (os.path.abspath(path), str(rec.get("sha256") or ""))
    with _INTEGRITY_LOCK:
        hit = _INTEGRITY_CACHE.get(key)
        if hit and hit[0] == sig: return hit[1], hit[2], hit[3]
    es, sha, err = current(path, deadline=deadline)
    ok = bool(not err and sha == rec.get("sha256"))
    with _INTEGRITY_LOCK:
        if len(_INTEGRITY_CACHE) > 256: _INTEGRITY_CACHE.clear()
        _INTEGRITY_CACHE[key] = (sig, ok, sha, err)
    return ok, sha, err


def list_payload(tk):
    st = load(tk)
    rows = []
    for name in sorted(st["skills"]):
        rec = st["skills"][name]
        intact, _, _ = skill_intact(tk, st, name)
        mounts = sorted((m.get("project") or "") for m in st["mounts"].values() if m.get("name") == name)
        rows.append({"name": name, "sha256": rec.get("sha256", ""), "files": int(rec.get("files") or 0),
                     "summary": clean_prompt_text(rec.get("summary") or ""), "mounts": [x for x in mounts if x], "intact": intact})
    return {"ok": True, "skills": rows}


def project_repo(tk, project):
    if project not in tk.members.all_projects(tk): return None, ""
    ent = tk.members.pload(tk).get(project) or {}
    repo = ent.get("repo") or next((m.get("repo") for m in tk.members.load(tk)["members"].values() if m.get("project") == project and m.get("repo")), "")
    if not repo: repo = next((x.get("repo") for x in tk.all_tasks() if x.get("project") == project and x.get("repo")), "")
    return project, os.path.realpath(os.path.expanduser(repo)) if repo else ""


def _read_fd_cap(fd, cap):
    data = b""
    while len(data) <= cap:
        b = os.read(fd, min(65536, cap + 1 - len(data)))
        if not b: break
        data += b
    if len(data) > cap: raise ValueError(f"file over {cap} bytes")
    return data


def _git_timeout(deadline):
    if deadline is None: return 10.0
    return max(0.001, min(10.0, deadline.remaining()))


def write_exclude_result(root, name, deadline=None):
    """Append the exact link path to this worktree's git exclude. Return (ok, reason); any unsafe path or write failure is a failure."""
    if deadline: deadline.check()
    line = os.path.join(LINK_DIR, name).replace(os.sep, "/")
    try:
        r = subprocess.run(["git", "-C", root, "rev-parse", "--git-path", "info/exclude"], capture_output=True, text=True, timeout=_git_timeout(deadline))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "git rev-parse failed: " + type(e).__name__
    if r.returncode != 0 or not r.stdout.strip(): return False, "git rev-parse failed"
    p = r.stdout.strip()
    if not os.path.isabs(p): p = os.path.join(root, p)
    pfd = None
    fd = None
    try:
        if deadline: deadline.check()
        pfd, base = wfpath.parent_fd(p, create=True)
        flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(base, flags, 0o666, dir_fd=pfd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode): raise ValueError("git exclude is not a regular file")
        if st.st_nlink != 1: raise ValueError("git exclude has hard links")
        data = _read_fd_cap(fd, 1 << 20).decode("utf-8", "replace")
        if line in data.splitlines(): return True, ""
        add = ("\n" if data and not data.endswith("\n") else "") + line + "\n"
        _write_all(fd, add.encode("utf-8"))
        return True, ""
    except (OSError, ValueError) as e:
        return False, str(e)
    finally:
        _close(fd); _close(pfd)


def write_exclude(root, name):
    return write_exclude_result(root, name)[0]


def git_link_clean(root, name, deadline=None):
    if deadline: deadline.check()
    line = os.path.join(LINK_DIR, name).replace(os.sep, "/")
    try:
        r = subprocess.run(["git", "-C", root, "status", "--porcelain", "--", line], capture_output=True, text=True, timeout=_git_timeout(deadline))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__
    if r.returncode != 0: return False, (r.stderr or r.stdout or "git status failed").strip()[:200]
    return not r.stdout.strip(), r.stdout.strip()[:200]


def _open_link_parent(root, create=True):
    fd = wfpath.open_dir_fd(os.path.abspath(os.fspath(root)))
    try:
        for part in (".claude", "skills"):
            try: nxt = os.open(part, wfpath.dir_open_flags(), dir_fd=fd)
            except FileNotFoundError:
                if not create: raise ValueError(part + " is missing") from None
                os.mkdir(part, 0o755, dir_fd=fd)
                try: nxt = os.open(part, wfpath.dir_open_flags(), dir_fd=fd)
                except OSError as e: raise ValueError(part + " cannot be opened securely: " + (e.strerror or type(e).__name__)) from None
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR): raise ValueError(part + " is a symlink or not a directory") from None
                raise ValueError(part + " cannot be opened: " + (e.strerror or type(e).__name__)) from None
            os.close(fd); fd = nxt
        return fd
    except Exception:
        os.close(fd); raise


def _link_parent_failure(e):
    """.claude/skills 自己是软链接或不是目录是合同写明的“跳过”；权限、I/O 和创建失败是操作失败。"""
    msg = str(e)
    return "skipped" if "is a symlink or not a directory" in msg else "failed", msg


def link_status_result(root, name, target):
    """建链接的详细结果：created/exists 是办成；skipped 是合同允许的占位；failed 是文件系统操作没办成。"""
    try:
        if not os.path.isdir(root): return {"status": "skipped", "why": "repository worktree is missing"}
        fd = _open_link_parent(root)
    except (OSError, ValueError) as e:
        status, why = _link_parent_failure(e)
        return {"status": status, "why": why}
    try:
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            try:
                os.symlink(target, name, dir_fd=fd)
                return {"status": "created", "why": ""}
            except OSError as e:
                return {"status": "failed", "why": "cannot create skill link: " + (e.strerror or type(e).__name__)}
        try:
            if stat.S_ISLNK(st.st_mode) and os.readlink(name, dir_fd=fd) == target: return {"status": "exists", "why": ""}
        except OSError as e:
            return {"status": "failed", "why": "cannot inspect skill link: " + (e.strerror or type(e).__name__)}
        return {"status": "skipped", "why": "the skill path already exists and is not the Hub link"}
    except OSError as e:
        return {"status": "failed", "why": e.strerror or type(e).__name__}
    finally:
        os.close(fd)


def link_status(root, name, target):
    r = link_status_result(root, name, target)
    return ("skipped" if r["status"] == "failed" else r["status"]), r["why"]


def remove_link_result(root, name, target):
    """删除“确实指向 Hub”的软链接。removed/foreign/absent 都说明没有 Hub 链接残留；error 是没法确认或没法删。"""
    try:
        if not os.path.isdir(root): return {"status": "absent", "why": "repository worktree is missing"}
        fd = _open_link_parent(root, create=False)
    except (OSError, ValueError) as e:
        msg = str(e)
        if " is missing" in msg or "path component is missing" in msg: return {"status": "absent", "why": ""}
        return {"status": "error", "why": msg}
    try:
        try: st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError: return {"status": "absent", "why": ""}
        try:
            if stat.S_ISLNK(st.st_mode) and os.readlink(name, dir_fd=fd) == target:
                try:
                    os.unlink(name, dir_fd=fd)
                    return {"status": "removed", "why": ""}
                except OSError as e:
                    return {"status": "error", "why": "cannot remove skill link: " + (e.strerror or type(e).__name__)}
        except OSError as e:
            return {"status": "error", "why": "cannot inspect skill link: " + (e.strerror or type(e).__name__)}
        return {"status": "foreign", "why": "the skill path is not the Hub link"}
    except OSError as e:
        return {"status": "error", "why": e.strerror or type(e).__name__}
    finally:
        os.close(fd)


def remove_link(root, name, target):
    return remove_link_result(root, name, target)["status"] == "removed"


def _cleanup_link_error(root, name, target):
    r = remove_link_result(root, name, target)
    return r["why"] if r["status"] == "error" else ""


def ensure_link_result(root, name, target, deadline=None):
    """写 exclude、建链接、再核 git status。failed 表示文件系统动作没办成；只有 skipped 是合同允许的占位跳过。"""
    if deadline: deadline.check()
    if deadline is None: ok, why = write_exclude_result(root, name)
    else: ok, why = write_exclude_result(root, name, deadline=deadline)
    if not ok:
        cleanup = _cleanup_link_error(root, name, target)
        msg = "cannot write git exclude: " + why
        if cleanup: msg += "; existing Hub link could not be removed: " + cleanup
        log.warning("SkillHub exclude write failed for %s in %s: %s", name, root, msg)
        return {"status": "failed", "why": msg, "residual": bool(cleanup)}
    if deadline: deadline.check()
    r = link_status_result(root, name, target)
    if r["status"] != "created": return r
    if deadline is None: clean, detail = git_link_clean(root, name)
    else: clean, detail = git_link_clean(root, name, deadline=deadline)
    if deadline: deadline.check()
    if not clean:
        cleanup = _cleanup_link_error(root, name, target)
        msg = "git status is not clean for the skill link"
        if detail: msg += ": " + detail
        if cleanup: msg += "; new Hub link could not be removed: " + cleanup
        log.warning("SkillHub link for %s in %s failed: %s", name, root, msg)
        return {"status": "failed", "why": msg, "residual": bool(cleanup)}
    return r


def ensure_link(root, name, target):
    r = ensure_link_result(root, name, target)
    return ("skipped" if r["status"] == "failed" else r["status"]), r["why"]

def mount(tk, name, project):
    name, project = str(name or ""), str(project or "")
    try:
        with _SecureLock(lock_path(tk)):
            heal_err = _self_heal_locked(tk)
            if heal_err: return fail("SkillHub directory is unsafe: " + heal_err)
            st = load(tk)
            if name not in st["skills"]: return fail("skill is not registered")
            proj, repo = project_repo(tk, project)
            if not proj: return fail("project does not exist")
            intact, sha, err = skill_intact(tk, st, name)
            if not intact: return fail("skill integrity check failed")
            key = proj + "/" + name
            created = key not in st["mounts"]
            lr = {"status": "skipped", "why": "project repository is missing"}
            if repo: lr = ensure_link_result(repo, name, os.path.join(hub(tk), name))
            if lr["status"] == "failed":
                return fail("cannot prepare skill link: " + lr["why"], name=name, project=proj, link="failed")
            if created:
                st["seq"] = int(st.get("seq") or 0) + 1
                st["mounts"][key] = {"project": proj, "name": name, "at": time.time()}
                try:
                    save(tk, st)
                except (OSError, ValueError) as e:
                    cleanup = ""
                    if lr["status"] == "created": cleanup = _cleanup_link_error(repo, name, os.path.join(hub(tk), name))
                    msg = "cannot save mount state: " + str(e)
                    if cleanup: msg += "; new Hub link could not be rolled back: " + cleanup
                    return fail(msg, name=name, project=proj, link="failed")
            return {"ok": True, "changed": "created" if created else "none", "name": name, "project": proj,
                    "link": lr["status"], "link_why": lr["why"] if lr["status"] == "skipped" else ""}
    except (OSError, ValueError) as e:
        return fail(str(e))


def unmount(tk, name, project):
    key = str(project or "") + "/" + str(name or "")
    try:
        with _SecureLock(lock_path(tk)):
            heal_err = _self_heal_locked(tk)
            if heal_err: return fail("SkillHub directory is unsafe: " + heal_err)
            proj, repo = project_repo(tk, str(project or ""))
            if repo:
                rr = remove_link_result(repo, str(name or ""), os.path.join(hub(tk), str(name or "")))
                if rr["status"] == "error":
                    return fail("cannot remove skill link: " + rr["why"], name=str(name or ""), project=str(project or ""))
            st = load(tk)
            existed = key in st["mounts"]
            if existed:
                st["mounts"].pop(key, None); st["seq"] = int(st.get("seq") or 0) + 1; save(tk, st)
            return {"ok": True, "changed": "none" if not existed else "deleted", "name": str(name or ""), "project": str(project or "")}
    except (OSError, ValueError) as e:
        return fail(str(e))


def delete(tk, name):
    name = str(name or "")
    try:
        with _SecureLock(lock_path(tk)):
            heal_err = _self_heal_locked(tk)
            if heal_err: return fail("SkillHub directory is unsafe: " + heal_err)
            st = load(tk)
            mounted = sorted(m.get("project") or "" for m in st["mounts"].values() if m.get("name") == name)
            if mounted: return fail("skill is still mounted", projects=mounted)
            if name not in st["skills"]:
                return {"ok": True, "changed": "none", "name": name}
            target = os.path.join(hub(tk), name)
            if os.path.lexists(hub(tk)):
                try:
                    hfd = wfpath.open_dir_fd(hub(tk))
                    try: _remove_at(hfd, name)
                    finally: os.close(hfd)
                except (OSError, ValueError, RecursionError) as e:
                    log.warning("SkillHub delete failed for %s: %s", name, e)
                    return fail("cannot delete skill content: " + str(e), name=name)
            forget_integrity(target)
            st["skills"].pop(name, None); st["alerts"].pop(name, None); st["alerting"].pop(name, None); st["seq"] = int(st.get("seq") or 0) + 1
            save(tk, st)
            return {"ok": True, "changed": "deleted", "name": name}
    except (OSError, ValueError) as e:
        return fail(str(e))

def _alert_list(v):
    if isinstance(v, list): return [str(x) for x in v]
    return [str(v)] if v else []


def _alert_seen(st, name):
    return _alert_list(st["alerts"].get(name))


def _alert_pending(st, name):
    return _alert_list(st["alerting"].get(name))


def _claim_alert_locked(tk, st, name, sha):
    """在 SkillHub 锁内把一条告警标成“已进任务事件、正等发送”。真正发送成功后才由 mark_alert 记进 alerts。"""
    if sha in _alert_seen(st, name) or sha in _alert_pending(st, name): return False
    st["alerting"][name] = _alert_pending(st, name) + [sha]
    save(tk, st)
    return True


def mark_alert(tk, name, sha):
    """告警真正发给主人后记账；同时摘掉“等待发送”。记不上不假装已经告过，下一次还会再试。"""
    try:
        with _SecureLock(lock_path(tk)):
            st = load(tk)
            seen, pending = _alert_seen(st, name), _alert_pending(st, name)
            if sha in seen and sha not in pending: return False
            if sha not in seen: st["alerts"][name] = seen + [sha]
            if sha in pending: st["alerting"][name] = [x for x in pending if x != sha]
            save(tk, st)
            return sha not in seen
    except (OSError, ValueError) as e:
        log.warning("SkillHub alert mark failed for %s: %s", name, e)
        return False


def release_alert_pending(tk, name, sha):
    """这条告警事件已经丢掉（不是暂时没发出去）：摘掉等待标记，让下一次任务重新告警。"""
    try:
        with _SecureLock(lock_path(tk)):
            st = load(tk)
            pending = _alert_pending(st, name)
            if sha not in pending: return False
            st["alerting"][name] = [x for x in pending if x != sha]
            save(tk, st)
            return True
    except (OSError, ValueError) as e:
        log.warning("SkillHub alert pending release failed for %s: %s", name, e)
        return False


def _timeout_alert(project):
    return {"name": "_prepare", "sha256": "timeout:" + (project or "-"),
            "text": i18n.tr(lang(), "skillhub.timeout", project=project or "-", seconds=int(PREPARE_TIMEOUT))}


def _project_skill_names(st, project):
    return sorted({str(m.get("name") or "") for m in st["mounts"].values() if m.get("project") == project and m.get("name")})


def _prepare_locked(tk, worktree, project, deadline):
    """锁内准备。准备超时按“这次不带 skill”返回；告警在这里先挂等待发送，不发成功不进 alerts。"""
    rows, alerts, st = [], [], None
    try:
        deadline.check()
        heal_err = _self_heal_locked(tk)
        deadline.check()
        if heal_err:
            log.warning("SkillHub self-heal failed before task worktree preparation: %s", heal_err)
            return [], []
        st = load(tk)
        for name in _project_skill_names(st, project):
            deadline.check()
            rec = st["skills"].get(name) or {}
            intact, sha, err = skill_intact(tk, st, name, deadline=deadline)
            deadline.check()
            if not intact:
                mark = sha or ("error:" + (err or "missing"))
                if _claim_alert_locked(tk, st, name, mark): alerts.append({"name": name, "sha256": mark})
                continue
            lr = ensure_link_result(worktree, name, os.path.join(hub(tk), name), deadline=deadline)
            deadline.check()
            if lr["status"] == "failed": log.warning("SkillHub link repair failed for %s in %s: %s", name, worktree, lr["why"])
            rows.append({"name": clean_prompt_text(name), "summary": clean_prompt_text(rec.get("summary") or summary_of(os.path.join(hub(tk), name))),
                         "path": os.path.join(hub(tk), name, "SKILL.md")})
        return rows, alerts
    except PrepareTimeout:
        try:
            if st is None: st = load(tk)
            a = _timeout_alert(project)
            if _claim_alert_locked(tk, st, a["name"], a["sha256"]): alerts.append(a)
        except (OSError, ValueError) as e:
            log.warning("SkillHub timeout alert could not be recorded: %s", e)
        log.warning("SkillHub worktree preparation timed out for project %s; task continues without mounted skills", project)
        return [], alerts


def prepare_worktree(tk, worktree, project):
    """Repair mounted links in one worktree. Return (rows for prompts, alerts to send), skipping corrupted skills.
    项目没挂 skill 时只无锁读一次状态，不拿锁、不算哈希、不跑 git；有挂载时整个准备最多 PREPARE_TIMEOUT 秒。"""
    st0, err = load_diag(tk)
    if err: log.warning("SkillHub state unreadable before task worktree preparation; treating it as no mounts: %s", err)
    if not _project_skill_names(st0, project): return [], []
    deadline = _Deadline(PREPARE_TIMEOUT)
    try:
        with _SecureLock(lock_path(tk), timeout=max(0.001, deadline.remaining())):
            return _prepare_locked(tk, worktree, project, deadline)
    except LockTimeout as e:
        log.warning("SkillHub worktree preparation could not acquire the lock for project %s: %s; task continues without mounted skills", project, e)
        st, _ = load_diag(tk)
        a = _timeout_alert(project)
        if a["sha256"] in _alert_seen(st, a["name"]) or a["sha256"] in _alert_pending(st, a["name"]): return [], []
        return [], [a]
    except PrepareTimeout:
        log.warning("SkillHub worktree preparation timed out for project %s; task continues without mounted skills", project)
        return [], []
    except (OSError, ValueError) as e:
        log.warning("SkillHub worktree preparation failed closed: %s", e)
        return [], []

def prompt_rows(tk, project):
    try: st = load(tk)
    except (OSError, ValueError): return []
    rows = []
    for m in sorted(st["mounts"].values(), key=lambda x: x.get("name") or ""):
        if m.get("project") != project: continue
        name = m.get("name") or ""
        intact, _, _ = skill_intact(tk, st, name)
        if not intact: continue
        rec = st["skills"].get(name) or {}
        rows.append({"name": clean_prompt_text(name), "summary": clean_prompt_text(rec.get("summary") or ""), "path": os.path.join(hub(tk), name, "SKILL.md")})
    return rows


def lang():
    try: return i18n.language()
    except Exception: return "zh"


def prompt_section(tk, project):
    rows = prompt_rows(tk, project)
    if not rows: return ""
    body = "\n".join(i18n.tr(lang(), "skillhub.row", **r) for r in rows)
    return "\n" + i18n.tr(lang(), "skillhub.mounted", rows=body) + "\n"


def alert_text(name):
    return i18n.tr(lang(), "skillhub.alert", name=name)


def wire(tk, req, ctx):
    """Execute one skillhub operation. Mutations follow project --do set permission: ctx.write and no member caller."""
    do = str((req or {}).get("do") or "")
    if do == "list": return json.dumps(list_payload(tk), ensure_ascii=False)
    if do not in ("register", "mount", "unmount", "delete"): return json.dumps(fail("--do must be register, list, mount, unmount or delete"), ensure_ascii=False)
    if not (ctx or {}).get("write") or (ctx or {}).get("caller"):
        return json.dumps(fail("skillhub changes are only available on the owner's private controller chain"), ensure_ascii=False)
    try:
        if do in ("register", "mount", "unmount", "delete") and not valid_name(req.get("name")):
            out = fail("invalid skill name")
        elif do in ("mount", "unmount") and not str(req.get("project") or "").strip(): out = fail("--project is empty")
        elif do == "register" and not str(req.get("from") or "").strip(): out = fail("--from is empty")
        elif do == "register": out = register(tk, req.get("name"), req.get("from"), bool(req.get("replace")))
        elif do == "mount": out = mount(tk, req.get("name"), req.get("project"))
        elif do == "unmount": out = unmount(tk, req.get("name"), req.get("project"))
        else: out = delete(tk, req.get("name"))
    except (OSError, ValueError, wfpath.WorkflowError) as e:
        out = fail(str(e))
    return json.dumps(out, ensure_ascii=False)
