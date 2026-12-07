#!/usr/bin/env python3
"""SkillHub：登记、哈希、状态、挂载、完整性核对。

Input:  tk（调用方加载的 tasks 模块）、skillhub 操作请求、实例目录和项目工作树
Output: skillhub/<名字>/ 下唯一真身；state/skillhub.json 的登记和挂载状态；工作树里的 .claude/skills/<名字> 软链接和精确 exclude；提示里的已挂载清单
Pos:    tasks.py 按文件路径加载。登记复制到 Hub 下的临时目录，校验后 os.rename 落位；写状态拿文件锁、原子写
"""
import hashlib, importlib.util, json, os, re, shutil, stat, subprocess, time

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
MAX_FILE = 256 * 1024
MAX_FILES = 200
LINK_DIR = os.path.join(".claude", "skills")


def _app_mod(name):
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location("skillhub_" + name + "_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


wfpath = _app_mod("wfpath")
i18n = _app_mod("i18n")


def hub(tk): return os.path.join(tk.ROOT, "skillhub")
def state_path(tk): return os.path.join(tk.ROOT, "state", "skillhub.json")
def lock_path(tk): return os.path.join(tk.ROOT, "state", ".skillhub.lock")


def empty(): return {"seq": 0, "skills": {}, "mounts": {}, "alerts": {}}


def load(tk):
    try:
        with open(state_path(tk), encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): d = {}
    if not isinstance(d, dict): d = {}
    out = empty()
    for k in out:
        if isinstance(d.get(k), type(out[k])): out[k] = d[k]
    return out


def save(tk, d):
    os.makedirs(os.path.dirname(state_path(tk)), exist_ok=True)
    tk.fsio.write_json(state_path(tk), d, 1)


def fail(error, **kw):
    return dict({"ok": False, "error": str(error)}, **kw)


def valid_name(name): return bool(NAME_RE.fullmatch(str(name or "")))


def scan(root):
    """Validate and fingerprint a skill directory. Return {relative path: {sha256,size,mode}} or raise ValueError."""
    if not os.path.isdir(root) or os.path.islink(root): raise ValueError("skill root is not a real directory")
    entries = {}
    nfiles = [0]

    def add_file(path, rel, st):
        if nfiles[0] >= MAX_FILES: raise ValueError(f"more than {MAX_FILES} files")
        if st.st_nlink != 1: raise ValueError(f"hard-linked file: {rel}")
        if st.st_size > MAX_FILE: raise ValueError(f"file over 256KB: {rel}")
        h = hashlib.sha256()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0))
        try:
            st2 = os.fstat(fd)
            if not stat.S_ISREG(st2.st_mode) or st2.st_nlink != 1 or st2.st_size > MAX_FILE: raise ValueError(f"unsafe file: {rel}")
            while True:
                b = os.read(fd, 65536)
                if not b: break
                h.update(b)
        finally: os.close(fd)
        entries[rel] = {"sha256": h.hexdigest(), "size": st2.st_size, "mode": stat.S_IMODE(st2.st_mode)}
        nfiles[0] += 1

    def walk(path, rel):
        try: rows = list(os.scandir(path))
        except OSError as e: raise ValueError(f"cannot read directory {rel or '.'}: {e.strerror or type(e).__name__}") from None
        for x in rows:
            r = os.path.join(rel, x.name) if rel else x.name
            try: st = x.stat(follow_symlinks=False)
            except OSError as e: raise ValueError(f"cannot stat {r}: {e.strerror or type(e).__name__}") from None
            if stat.S_ISLNK(st.st_mode): raise ValueError(f"symlink not allowed: {r}")
            if stat.S_ISDIR(st.st_mode):
                entries[r] = {"dir": True, "mode": stat.S_IMODE(st.st_mode)}
                walk(os.path.join(path, x.name), r)
            elif stat.S_ISREG(st.st_mode): add_file(os.path.join(path, x.name), r, st)
            else: raise ValueError(f"not a regular file or directory: {r}")

    walk(root, "")
    if "SKILL.md" not in entries: raise ValueError("SKILL.md is missing")
    return entries


def digest(entries):
    h = hashlib.sha256()
    for rel in sorted(entries):
        e = entries[rel]
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0")
        h.update((f"dir\0{e['mode']:o}\0" if e.get("dir") else f"file\0{e['mode']:o}\0{e['size']}\0{e['sha256']}\0").encode())
    return h.hexdigest()


def copy_tree(src, dst):
    """Copy a validated tree without following symlinks; validation is repeated while copying."""
    os.mkdir(dst)
    def cp(srcdir, dstdir, rel):
        for x in os.scandir(srcdir):
            r = os.path.join(rel, x.name) if rel else x.name
            st = x.stat(follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode) or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)): raise ValueError(f"unsafe entry: {r}")
            to = os.path.join(dstdir, x.name)
            if stat.S_ISDIR(st.st_mode):
                os.mkdir(to, stat.S_IMODE(st.st_mode))
                cp(os.path.join(srcdir, x.name), to, r)
                continue
            if st.st_nlink != 1 or st.st_size > MAX_FILE: raise ValueError(f"unsafe file: {r}")
            fd = os.open(os.path.join(srcdir, x.name), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                st2 = os.fstat(fd)
                if not stat.S_ISREG(st2.st_mode) or st2.st_nlink != 1 or st2.st_size > MAX_FILE: raise ValueError(f"unsafe file: {r}")
                outfd = os.open(to, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, stat.S_IMODE(st2.st_mode))
                try:
                    while True:
                        b = os.read(fd, 65536)
                        if not b: break
                        off = 0
                        while off < len(b): off += os.write(outfd, b[off:])
                finally: os.close(outfd)
            finally: os.close(fd)
    cp(src, dst, "")


def summary_of(root):
    try:
        with open(os.path.join(root, "SKILL.md"), encoding="utf-8", errors="replace") as f: lines = f.read(8192).splitlines()
    except OSError: return ""

    def description(line):
        s = line.strip()
        if not s.lower().startswith("description:"): return ""
        return s.split(":", 1)[1].strip().strip("'\"")[:120]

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
        return val or s[:120]
    return ""


def source_error(tk, src):
    raw = str(src or "").strip()
    if not raw: return "--from is empty"
    p = os.path.abspath(os.path.expanduser(raw))
    if os.path.islink(p): return "source path is a symlink"
    rp = os.path.realpath(p)
    if not os.path.isdir(rp): return "source is not a directory"
    root = os.path.realpath(tk.ROOT)
    if wfpath.under(rp, [root]): return "source is inside the instance directory"
    why = wfpath.forbidden(rp, tk.ROOT, tk.CFG)
    if why: return "source is forbidden: " + why
    return ""


def register(tk, name, src, replace=False):
    name = str(name or "")
    if not valid_name(name): return fail("invalid skill name")
    with tk._Lock(lock_path(tk)):
        err = source_error(tk, src)
        if err: return fail(err)
        real = os.path.realpath(os.path.abspath(os.path.expanduser(str(src))))
        hd = hub(tk); os.makedirs(hd, exist_ok=True)
        token = f".{name}.{os.getpid()}.{time.time_ns()}"
        staging, backup, target = os.path.join(hd, token + ".tmp"), os.path.join(hd, token + ".old"), os.path.join(hd, name)
        try:
            scan(real)
            copy_tree(real, staging)
            entries = scan(staging)
            sha = digest(entries)
            files = sum(1 for x in entries.values() if not x.get("dir"))
            st = load(tk)
            cur = st["skills"].get(name)
            _hub_entries, hub_sha, hub_err = current(target)
            intact = bool(cur and not hub_err and hub_sha == cur.get("sha256"))
            if cur and cur.get("sha256") == sha and intact:
                shutil.rmtree(staging)
                return {"ok": True, "name": name, "changed": "none", "sha256": sha, "files": files}
            if cur and not replace and cur.get("sha256") != sha:
                shutil.rmtree(staging)
                return fail("a different skill with this name is already registered; use --replace", name=name, sha256=cur.get("sha256", ""), files=int(cur.get("files") or 0))
            if not cur and os.path.lexists(target):
                shutil.rmtree(staging)
                return fail("an unregistered directory already exists in the Hub")
            try:
                if os.path.lexists(target): os.rename(target, backup)
                os.rename(staging, target)
            except Exception:
                if os.path.lexists(backup) and not os.path.lexists(target): os.rename(backup, target)
                raise
            shutil.rmtree(backup, ignore_errors=True)
            st["seq"] = int(st.get("seq") or 0) + 1
            st["skills"][name] = {"sha256": sha, "files": files, "entries": entries, "summary": summary_of(target), "registered": time.time()}
            st["alerts"].pop(name, None)
            save(tk, st)
            return {"ok": True, "name": name, "changed": "updated" if cur else "created", "sha256": sha, "files": files}
        except (OSError, ValueError, shutil.Error) as e:
            shutil.rmtree(staging, ignore_errors=True); shutil.rmtree(backup, ignore_errors=True)
            return fail(str(e))


def current(root):
    try:
        es = scan(root)
        return es, digest(es), ""
    except ValueError as e:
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
                     "summary": str(rec.get("summary") or "")[:120], "mounts": [x for x in mounts if x], "intact": intact})
    return {"ok": True, "skills": rows}


def project_repo(tk, project):
    if project not in tk.members.all_projects(tk): return None, ""
    ent = tk.members.pload(tk).get(project) or {}
    repo = ent.get("repo") or next((m.get("repo") for m in tk.members.load(tk)["members"].values() if m.get("project") == project and m.get("repo")), "")
    if not repo: repo = next((x.get("repo") for x in tk.all_tasks() if x.get("project") == project and x.get("repo")), "")
    return project, os.path.realpath(os.path.expanduser(repo)) if repo else ""


def write_exclude(root, name):
    line = os.path.join(LINK_DIR, name).replace(os.sep, "/")
    r = subprocess.run(["git", "-C", root, "rev-parse", "--git-path", "info/exclude"], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip(): return False
    p = r.stdout.strip()
    if not os.path.isabs(p): p = os.path.join(root, p)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try: data = os.read(fd, 1 << 20).decode("utf-8", "replace")
            finally: os.close(fd)
        except FileNotFoundError: data = ""
        if line in data.splitlines(): return True
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666)
        with os.fdopen(fd, "a", encoding="utf-8") as f: f.write(("\n" if data and not data.endswith("\n") else "") + line + "\n")
        return True
    except OSError:
        return False


def _dir_flags():
    return os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def _open_link_parent(root):
    fd = os.open(root, _dir_flags())
    try:
        for part in (".claude", "skills"):
            try: st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                os.mkdir(part, 0o755, dir_fd=fd)
                st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode): raise ValueError(part + " is a symlink")
            if not stat.S_ISDIR(st.st_mode): raise ValueError(part + " is not a directory")
            nxt = os.open(part, _dir_flags(), dir_fd=fd)
            os.close(fd); fd = nxt
        return fd
    except Exception:
        os.close(fd); raise


def link_status(root, name, target):
    try:
        if not os.path.isdir(root): return "skipped", "repository worktree is missing"
        fd = _open_link_parent(os.path.realpath(root))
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
        fd = _open_link_parent(os.path.realpath(root))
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


def mount(tk, name, project):
    name, project = str(name or ""), str(project or "")
    with tk._Lock(lock_path(tk)):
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
    if repo:
        write_exclude(repo, name)
        link, why = link_status(repo, name, os.path.join(hub(tk), name))
    return {"ok": True, "changed": "created" if created else "none", "name": name, "project": proj, "link": link, "link_why": why if link == "skipped" else ""}


def unmount(tk, name, project):
    key = str(project or "") + "/" + str(name or "")
    with tk._Lock(lock_path(tk)):
        st = load(tk)
        existed = key in st["mounts"]
        if existed:
            st["mounts"].pop(key, None); st["seq"] = int(st.get("seq") or 0) + 1; save(tk, st)
    proj, repo = project_repo(tk, str(project or ""))
    if repo: remove_link(repo, str(name or ""), os.path.join(hub(tk), str(name or "")))
    return {"ok": True, "changed": "none" if not existed else "deleted", "name": str(name or ""), "project": str(project or "")}


def delete(tk, name):
    name = str(name or "")
    with tk._Lock(lock_path(tk)):
        st = load(tk)
        mounted = sorted(m.get("project") or "" for m in st["mounts"].values() if m.get("name") == name)
        if mounted: return fail("skill is still mounted", projects=mounted)
        if name not in st["skills"]:
            return {"ok": True, "changed": "none", "name": name}
        st["skills"].pop(name, None); st["alerts"].pop(name, None); st["seq"] = int(st.get("seq") or 0) + 1
        target = os.path.join(hub(tk), name)
        if os.path.islink(target) or os.path.isfile(target): os.unlink(target)
        elif os.path.isdir(target): shutil.rmtree(target)
        save(tk, st)
    return {"ok": True, "changed": "deleted", "name": name}


def _mark_alert(tk, name, sha):
    with tk._Lock(lock_path(tk)):
        st = load(tk)
        seen = st["alerts"].get(name)
        seen = seen if isinstance(seen, list) else ([seen] if seen else [])
        if sha in seen: return False
        st["alerts"][name] = seen + [sha]
        save(tk, st)
        return True


def prepare_worktree(tk, worktree, project):
    """Repair mounted links in one worktree. Return (rows for prompts, alerts to send), skipping corrupted skills."""
    st = load(tk)
    rows, alerts = [], []
    names = sorted((m.get("name") or "") for m in st["mounts"].values() if m.get("project") == project)
    for name in names:
        rec = st["skills"].get(name) or {}
        intact, sha, err = skill_intact(tk, st, name)
        if not intact:
            mark = sha or ("error:" + (err or "missing"))
            if _mark_alert(tk, name, mark): alerts.append({"name": name, "sha256": mark})
            continue
        write_exclude(worktree, name)
        link_status(worktree, name, os.path.join(hub(tk), name))
        rows.append({"name": name, "summary": str(rec.get("summary") or summary_of(os.path.join(hub(tk), name)))[:120],
                     "path": os.path.join(hub(tk), name, "SKILL.md")})
    return rows, alerts


def prompt_rows(tk, project):
    st = load(tk)
    rows = []
    for m in sorted(st["mounts"].values(), key=lambda x: x.get("name") or ""):
        if m.get("project") != project: continue
        name = m.get("name") or ""
        intact, _, _ = skill_intact(tk, st, name)
        if not intact: continue
        rec = st["skills"].get(name) or {}
        rows.append({"name": name, "summary": str(rec.get("summary") or "")[:120], "path": os.path.join(hub(tk), name, "SKILL.md")})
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
    if do in ("register", "mount", "unmount", "delete") and not valid_name(req.get("name")):
        out = fail("invalid skill name")
    elif do in ("mount", "unmount") and not str(req.get("project") or "").strip(): out = fail("--project is empty")
    elif do == "register" and not str(req.get("from") or "").strip(): out = fail("--from is empty")
    elif do == "register": out = register(tk, req.get("name"), req.get("from"), bool(req.get("replace")))
    elif do == "mount": out = mount(tk, req.get("name"), req.get("project"))
    elif do == "unmount": out = unmount(tk, req.get("name"), req.get("project"))
    else: out = delete(tk, req.get("name"))
    return json.dumps(out, ensure_ascii=False)
