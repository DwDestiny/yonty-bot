#!/usr/bin/env python3
"""SkillHub：登记、哈希、状态、挂载、完整性核对。

Input:  tk（调用方加载的 tasks 模块）、skillhub 操作请求、实例目录和项目工作树
Output: skillhub/<名字>/ 下唯一真身；state/skillhub.json 的登记和挂载状态；工作树里的 .claude/skills/<名字> 软链接和精确 exclude；提示里的已挂载清单
Pos:    tasks.py 按文件路径加载。登记从来源根 fd 一趟复制：每个对象打开后先 fstat 校验，再从同一个 fd 读内容；
        Hub、state、exclude 和链接的写入都逐级打开父目录并用 dir_fd 操作，不跟软链接
"""
import errno, fcntl, hashlib, importlib.util, json, logging, os, re, stat, subprocess, time

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
MAX_FILE = 256 * 1024
MAX_FILES = 200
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


def empty(): return {"seq": 0, "skills": {}, "mounts": {}, "alerts": {}, "pending": {}}


def load(tk):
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
    except (OSError, ValueError): d = {}
    if not isinstance(d, dict): d = {}
    out = empty()
    for k in out:
        if isinstance(d.get(k), type(out[k])): out[k] = d[k]
    return out


def save(tk, d):
    wfpath.write_atomic(state_path(tk), json.dumps(d, ensure_ascii=False, indent=1), create_parent=True)


class _SecureLock:
    """skillhub 状态锁：锁文件自己的父路径也逐级确认，不在软链接目录里另建一把锁。"""

    def __init__(self, path): self.path, self.f = path, None

    def __enter__(self):
        fd = wfpath.open_file_fd(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, create_parent=True)
        self.f = os.fdopen(fd, "a", encoding="utf-8")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        try: fcntl.flock(self.f, fcntl.LOCK_UN)
        finally: self.f.close()


def fail(error, **kw):
    return dict({"ok": False, "error": str(error)}, **kw)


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


def _read_tree(rootfd, dstfd=None, forbid=None):
    """Validate and fingerprint an open tree in one pass. If dstfd is given, copy bytes from the same source fds while reading them."""
    entries, capture, count = {}, [b""], 0

    def walk(sfd, dfd, rel):
        nonlocal count
        try: sig0 = _sig(os.fstat(sfd))
        except OSError as e: raise ValueError(f"cannot stat source directory {rel or '.'}: {e.strerror or type(e).__name__}") from None
        try: rows = list(os.scandir(sfd))
        except OSError as e: raise ValueError(f"cannot read directory {rel or '.'}: {e.strerror or type(e).__name__}") from None
        for x in rows:
            name = x.name
            r = os.path.join(rel, name) if rel else name
            try: st = os.stat(name, dir_fd=sfd, follow_symlinks=False)
            except OSError as e: raise ValueError(f"source changed while copying {r}: {e.strerror or type(e).__name__}") from None
            if stat.S_ISLNK(st.st_mode): raise ValueError(f"symlink not allowed: {r}")
            if stat.S_ISDIR(st.st_mode):
                cfd = None
                ndfd = None
                try:
                    try: cfd = os.open(name, wfpath.dir_open_flags(), dir_fd=sfd)
                    except OSError as e: raise ValueError(f"cannot open source directory {r} safely: {e.strerror or type(e).__name__}") from None
                    cst = os.fstat(cfd)
                    if not stat.S_ISDIR(cst.st_mode) or not _same_node(st, cst): raise ValueError(f"source directory changed while opening: {r}")
                    if forbid: forbid.fd_check(cfd, r)
                    mode = stat.S_IMODE(cst.st_mode)
                    if dfd is not None:
                        try: os.mkdir(name, mode, dir_fd=dfd)
                        except OSError as e: raise ValueError(f"cannot create destination directory {r}: {e.strerror or type(e).__name__}") from None
                        ndfd = os.open(name, wfpath.dir_open_flags(), dir_fd=dfd)
                        mode = stat.S_IMODE(os.fstat(ndfd).st_mode)
                    entries[r] = {"dir": True, "mode": mode}
                    walk(cfd, ndfd, r)
                finally:
                    _close(ndfd); _close(cfd)
            elif stat.S_ISREG(st.st_mode):
                if count >= MAX_FILES: raise ValueError(f"more than {MAX_FILES} files")
                ffd = None
                outfd = None
                try:
                    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
                    try: ffd = os.open(name, flags, dir_fd=sfd)
                    except OSError as e: raise ValueError(f"cannot open source file {r} safely: {e.strerror or type(e).__name__}") from None
                    fst = os.fstat(ffd)
                    if not stat.S_ISREG(fst.st_mode) or not _same_node(st, fst): raise ValueError(f"source file changed while opening: {r}")
                    if fst.st_nlink != 1: raise ValueError(f"hard-linked file: {r}")
                    if fst.st_size > MAX_FILE: raise ValueError(f"file over 256KB: {r}")
                    if forbid: forbid.fd_check(ffd, r)
                    sigf = _sig(fst)
                    if dfd is not None:
                        oflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                        try: outfd = os.open(name, oflags, stat.S_IMODE(fst.st_mode), dir_fd=dfd)
                        except OSError as e: raise ValueError(f"cannot create destination file {r}: {e.strerror or type(e).__name__}") from None
                    h, total = hashlib.sha256(), 0
                    while True:
                        try: b = os.read(ffd, 65536)
                        except OSError as e: raise ValueError(f"cannot read source file {r}: {e.strerror or type(e).__name__}") from None
                        if not b: break
                        total += len(b)
                        if total > MAX_FILE: raise ValueError(f"file over 256KB while reading: {r}")
                        h.update(b)
                        if r == "SKILL.md" and len(capture[0]) < 8192: capture[0] += b[:8192 - len(capture[0])]
                        if outfd is not None: _write_all(outfd, b)
                    fst2 = os.fstat(ffd)
                    if _sig(fst2) != sigf or total != fst.st_size: raise ValueError(f"source file changed while reading: {r}")
                    mode = stat.S_IMODE(os.fstat(outfd).st_mode) if outfd is not None else stat.S_IMODE(fst.st_mode)
                    entries[r] = {"sha256": h.hexdigest(), "size": total, "mode": mode}
                    count += 1
                finally:
                    _close(outfd); _close(ffd)
            else:
                raise ValueError(f"not a regular file or directory: {r}")
        sig1 = _sig(os.fstat(sfd))
        if sig1 != sig0: raise ValueError(f"source directory changed while copying: {rel or '.'}")

    walk(rootfd, dstfd, "")
    if "SKILL.md" not in entries: raise ValueError("SKILL.md is missing")
    return entries, capture[0]


def scan(root):
    """Validate and fingerprint a skill directory. The root path is opened once; every descendant is opened by dir_fd."""
    fd = wfpath.open_dir_fd(root)
    try: return _read_tree(fd)[0]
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
                st["pending"].pop(name, None)
                save(tk, st)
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


def current(root):
    try:
        es = scan(root)
        return es, digest(es), ""
    except (OSError, ValueError) as e:
        return {}, "", str(e)


def skill_intact(tk, st, name):
    rec = (st.get("skills") or {}).get(name) or {}
    es, sha, err = current(os.path.join(hub(tk), name))
    return bool(not err and sha == rec.get("sha256")), sha, err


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


def write_exclude_result(root, name):
    """Append the exact link path to this worktree's git exclude. Return (ok, reason); any unsafe path or write failure is a failure."""
    line = os.path.join(LINK_DIR, name).replace(os.sep, "/")
    try:
        r = subprocess.run(["git", "-C", root, "rev-parse", "--git-path", "info/exclude"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "git rev-parse failed: " + type(e).__name__
    if r.returncode != 0 or not r.stdout.strip(): return False, "git rev-parse failed"
    p = r.stdout.strip()
    if not os.path.isabs(p): p = os.path.join(root, p)
    pfd = None
    fd = None
    try:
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


def git_link_clean(root, name):
    line = os.path.join(LINK_DIR, name).replace(os.sep, "/")
    try:
        r = subprocess.run(["git", "-C", root, "status", "--porcelain", "--", line], capture_output=True, text=True, timeout=10)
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


def link_status(root, name, target):
    try:
        if not os.path.isdir(root): return "skipped", "repository worktree is missing"
        fd = _open_link_parent(root)
    except (OSError, ValueError) as e:
        return "skipped", str(e)
    try:
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            os.symlink(target, name, dir_fd=fd)
            return "created", ""
        if stat.S_ISLNK(st.st_mode) and os.readlink(name, dir_fd=fd) == target: return "exists", ""
        return "skipped", "the skill path already exists and is not the Hub link"
    except OSError as e:
        return "skipped", e.strerror or type(e).__name__
    finally:
        os.close(fd)


def remove_link(root, name, target):
    try:
        fd = _open_link_parent(root, create=False)
    except (OSError, ValueError):
        return False
    try:
        try: st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError: return False
        if stat.S_ISLNK(st.st_mode) and os.readlink(name, dir_fd=fd) == target:
            os.unlink(name, dir_fd=fd); return True
        return False
    except OSError:
        return False
    finally:
        os.close(fd)


def ensure_link(root, name, target):
    """写 exclude、建链接、再核 git status。任何一步办不成都不会有“没有 exclude 的原生链接”留下来。"""
    ok, why = write_exclude_result(root, name)
    if not ok:
        log.warning("SkillHub exclude write failed for %s in %s: %s", name, root, why)
        remove_link(root, name, target)
        return "skipped", "cannot write git exclude: " + why
    link, why = link_status(root, name, target)
    if link == "created":
        clean, detail = git_link_clean(root, name)
        if not clean:
            remove_link(root, name, target)
            log.warning("SkillHub link for %s in %s left git status dirty: %s", name, root, detail)
            return "skipped", "git status is not clean for the skill link"
    return link, why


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
            if created:
                st["seq"] = int(st.get("seq") or 0) + 1
                st["mounts"][key] = {"project": proj, "name": name, "at": time.time()}
                save(tk, st)
            link, why = "skipped", "project repository is missing"
            if repo: link, why = ensure_link(repo, name, os.path.join(hub(tk), name))
            return {"ok": True, "changed": "created" if created else "none", "name": name, "project": proj, "link": link, "link_why": why if link == "skipped" else ""}
    except (OSError, ValueError) as e:
        return fail(str(e))


def unmount(tk, name, project):
    key = str(project or "") + "/" + str(name or "")
    try:
        with _SecureLock(lock_path(tk)):
            heal_err = _self_heal_locked(tk)
            if heal_err: return fail("SkillHub directory is unsafe: " + heal_err)
            st = load(tk)
            existed = key in st["mounts"]
            if existed:
                st["mounts"].pop(key, None); st["seq"] = int(st.get("seq") or 0) + 1; save(tk, st)
            proj, repo = project_repo(tk, str(project or ""))
            if repo: remove_link(repo, str(name or ""), os.path.join(hub(tk), str(name or "")))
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
            st["skills"].pop(name, None); st["alerts"].pop(name, None); st["seq"] = int(st.get("seq") or 0) + 1
            save(tk, st)
            try:
                hfd = wfpath.open_dir_fd(hub(tk))
                try: _remove_at(hfd, name)
                finally: os.close(hfd)
            except OSError as e:
                log.warning("SkillHub delete cleanup failed for %s: %s", name, e)
            return {"ok": True, "changed": "deleted", "name": name}
    except (OSError, ValueError) as e:
        return fail(str(e))


def _alert_seen(st, name):
    seen = st["alerts"].get(name)
    return seen if isinstance(seen, list) else ([seen] if seen else [])


def mark_alert(tk, name, sha):
    """告警已经写进投递通道后记账；记不上不假装已经告过，下一次还会再试。"""
    try:
        with _SecureLock(lock_path(tk)):
            st = load(tk)
            seen = _alert_seen(st, name)
            if sha in seen: return False
            st["alerts"][name] = seen + [sha]
            save(tk, st)
            return True
    except (OSError, ValueError) as e:
        log.warning("SkillHub alert mark failed for %s: %s", name, e)
        return False


def prepare_worktree(tk, worktree, project):
    """Repair mounted links in one worktree. Return (rows for prompts, alerts to send), skipping corrupted skills."""
    try:
        with _SecureLock(lock_path(tk)):
            heal_err = _self_heal_locked(tk)
            if heal_err:
                log.warning("SkillHub self-heal failed before task worktree preparation: %s", heal_err)
                return [], []
            st = load(tk)
            rows, alerts = [], []
            names = sorted((m.get("name") or "") for m in st["mounts"].values() if m.get("project") == project)
            for name in names:
                rec = st["skills"].get(name) or {}
                intact, sha, err = skill_intact(tk, st, name)
                if not intact:
                    mark = sha or ("error:" + (err or "missing"))
                    if mark not in _alert_seen(st, name): alerts.append({"name": name, "sha256": mark})
                    continue
                ensure_link(worktree, name, os.path.join(hub(tk), name))
                rows.append({"name": clean_prompt_text(name), "summary": clean_prompt_text(rec.get("summary") or summary_of(os.path.join(hub(tk), name))),
                             "path": os.path.join(hub(tk), name, "SKILL.md")})
            return rows, alerts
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
