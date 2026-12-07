"""工作流正文的唯一读取入口，以及私密路径的判断。

Input:  实例目录、config.json 的 private.paths 和 credential_paths、工作流设置里写的原始值
Output: 私密路径规则；工作流正文和逐级打开确认过的路径，或不能用的原因；dir_fd 安全打开、原子写和安全删除助手
Pos:    members.py、team.py、tasks_box.py、scripts/scaffold.py、hooks/private_guard.py、skillhub.py、pack.py 共用；后一组 dir_fd 助手也给 Hub/state/exclude/链接的安全写入用。
        工作流正文只能经 read_body/read_secure 读：逐级 os.open 且不跟软链接，正文和校验用同一个文件句柄
"""
import errno, os, re, secrets, shlex, stat

MAX_BYTES = 256 * 1024   # 工作流正文最多读多少；超过按不能用处理


class WorkflowError(Exception):
    """自定义工作流不能用。str(e) 是给主人看的原因。"""


class ShapeError(ValueError):
    """projects.json 或配置里的 workflow 不是字符串/null。"""


def X(p): return os.path.expanduser(str(p or ""))


def under(p, ds):
    """p 是不是某个目录本身或在它下面。ds 里写文件时，文件本身也算。"""
    return any(p == d or p.startswith(d.rstrip(os.sep) + os.sep) for d in ds)


def private_rules(cfg):
    """config.json 的 private.paths 拆成（字面路径的真实路径，正则）。字面路径按存在的算，正则照样编进去（字面路径当正则也匹配自己）。"""
    pats = [X(p) for p in ((cfg or {}).get("private") or {}).get("paths") or []]
    rx = []
    for p in pats:
        try: rx.append(re.compile(p))
        except re.error: pass
    lits = [os.path.realpath(p) for p in pats if p.startswith("/") and os.path.lexists(p)]
    return lits, rx


def is_private(p, rules):
    """这个真实路径是不是私密的：在字面私密路径下面，或者被私密正则匹配上。"""
    lits, rx = rules
    return under(p, lits) or any(x.search(p) or x.search(p + "/") for x in rx)


def link_hops(p, hops=40):
    """软链接一环一环指到哪：每一环写的路径、真正走到的路径，最后一个是真实路径。绕圈的、断的走到哪算哪。"""
    out, end = [], os.path.realpath(p)
    while len(out) < hops:
        try: to = os.path.join(os.path.dirname(p), os.readlink(p)).rstrip("/") or "/"
        except OSError: break
        d, name = os.path.split(to)
        p = os.path.realpath(to) if name in ("", ".", "..") else os.path.join(os.path.realpath(d), name)
        out += [os.path.normpath(to), p]
    return [h for h in dict.fromkeys(out) if h != end] + [end]


def named_private(p, rules):
    """按写法（不解析软链接）看是不是私密的：自己和每一级上级里有软链接时，链接的名字、链上每一环也算。"""
    p = os.path.normpath(os.path.abspath(p))
    if is_private(os.path.realpath(p), rules) or any(x.search(p) or x.search(p + "/") for x in rules[1]): return True
    parts = p.split(os.sep)
    for i in range(2, len(parts) + 1):
        q = os.sep.join(parts[:i])
        if os.path.islink(q) and any(is_private(h, rules) for h in link_hops(q)): return True
    return False


def credential_hit(p, cfg):
    """真实路径 p 是不是落在 config.json 的 credential_paths 里。相对写法按 git_guard 的字符串命中兜底。"""
    for raw in (cfg or {}).get("credential_paths") or []:
        q = X(raw).rstrip(os.sep)
        if not q: continue
        if os.path.isabs(q):
            if under(p, [os.path.realpath(q)]): return True
        elif q in p: return True
    return False


def workflow_text(v):
    """workflow 配置值的唯一形状归一：缺失/null 是空串；只接受字符串。其余都按形状不对。"""
    if v is None: return ""
    if isinstance(v, str): return v.strip()
    raise ShapeError(f"workflow 只能写字符串或 null，现在是 {type(v).__name__}")


def projects_error(projects):
    """projects.json 的 workflow 形状问题；没有问题是空串。损坏以外的形状不对也按失败关闭处理。"""
    if not isinstance(projects, dict): return "最外层不是对象"
    for name, e in projects.items():
        if not isinstance(e, dict): return f"项目 {name} 不是对象"
        if "workflow" in e:
            try: workflow_text(e.get("workflow"))
            except ShapeError as x: return f"项目 {name} 的 {x}"
    return ""


def _absolute(v, inst):
    """相对路径按实例目录拼成绝对路径。这里不 normpath、不 realpath：.. 由逐级打开时按内核语义走。"""
    p = X(v).strip()
    if not p: return ""
    return p if os.path.isabs(p) else os.path.join(str(inst), p)


def absolute(v, inst):
    """设置写法的绝对路径（相对路径按实例目录拼）。只用于保护范围的判断；读正文不用它直接打开。"""
    return os.path.normpath(_absolute(v, inst))


def content_file(p):
    """工作流正文文件：写目录读里面的 SKILL.md，写 .md 读它自己。"""
    return p if p.endswith(".md") else os.path.join(p, "SKILL.md")


def resolved_path(v, inst):
    """这个写法解析掉所有软链接后的真实路径。只给主人保存配置和写改法用；运行时读正文不走它。"""
    try: return os.path.realpath(_absolute(v, inst))
    except (OSError, ValueError): return ""


def symlink_remedy(v, inst):
    """软链接错误的固定改法：让主人确认落点后改用真实路径。"""
    rp = resolved_path(v, inst)
    return f"这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：{rp}" if rp else ""


def project_set_command(project, path):
    """给主人看的完整 project set 命令。"""
    return "tasks.py project --do set --project " + shlex.quote(str(project)) + " --workflow " + shlex.quote(str(path))


SYSTEM_DIRS = tuple(os.path.realpath(p) for p in ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/run", "/sbin", "/sys", "/usr", "/var", "/System") if os.path.lexists(p))


def forbidden(p, inst, cfg):
    """逐级打开确认过的工作流落在哪里不能用：实例运行态和配置、私密路径、凭据路径、系统目录。返回原因，能用是空串。"""
    ri = os.path.realpath(inst)
    local = [os.path.join(ri, d) for d in ("state", "logs", "inbox")]
    if under(p, local) or p == os.path.realpath(os.path.join(ri, "config.json")): return "在实例的运行态或配置里"
    if is_private(p, private_rules(cfg)): return "在配置的私密路径里"
    if credential_hit(p, cfg): return "在凭据路径里"
    if p == os.sep or under(p, SYSTEM_DIRS): return "在系统目录里"
    return ""


class TreeForbid:
    """目录制品（SkillHub 来源、模式包）的禁区：wfpath 的凭据/私密/系统目录，加整个实例目录；家目录本身也不许当制品根。
    字符串判断之外，再按 (st_dev, st_ino) 认同一个实体，防大小写不敏感文件系统和绑定挂载换名字绕开。"""

    def __init__(self, inst, cfg):
        self.inst, self.cfg = inst, cfg or {}
        self.inner = _Forbid(inst, cfg)
        self.ids = dict(self.inner.ids)
        self.root = os.path.realpath(inst)
        self.home = os.path.realpath(os.path.expanduser("~"))
        for p, why in ((self.root, "inside the instance directory"), (self.home, "home directory")):
            try: st = os.stat(p)
            except (OSError, ValueError): continue
            self.ids[(st.st_dev, st.st_ino)] = why

    def string(self, p):
        q = os.path.normpath(str(p or ""))
        if under(q, [self.root]): return "inside the instance directory"
        if q == self.home: return "home directory"
        return self.inner.string(q)

    def fd_check(self, fd, where):
        try: st = os.fstat(fd)
        except OSError as e: raise WorkflowError(f"cannot confirm directory source identity at {where}: {e.strerror or type(e).__name__}") from None
        why = self.ids.get((st.st_dev, st.st_ino), "")
        # 家目录本身不许当制品根，但家目录下面的普通项目目录可以用；逐级打开会经过 /home/<user>，
        # 所以这一档只在当前落点就是最终落点时生效。最终的相对写法已在 open_secure_dir 先按字符串判过。
        if why == "home directory" and os.path.normpath(str(where)) != os.path.normpath(getattr(self, "final", "")): why = ""
        if why: raise WorkflowError(f"directory source {where} is forbidden: {why}")


class _Forbid:
    """禁区身份索引：字符串判断之外，再按 (st_dev, st_ino) 认同一个实体，防大小写不敏感文件系统和绑定挂载换名字绕开。"""

    def __init__(self, inst, cfg):
        self.inst, self.cfg = inst, cfg or {}
        self.ids = {}
        for p, why in self._entries():
            try: st = os.stat(p)
            except (OSError, ValueError): continue
            self.ids[(st.st_dev, st.st_ino)] = why

    def _entries(self):
        for p in SYSTEM_DIRS: yield p, "在系统目录里"
        for raw in (self.cfg or {}).get("credential_paths") or []:
            q = X(raw).rstrip(os.sep)
            if q and os.path.isabs(q): yield os.path.realpath(q), "在凭据路径里"
        for p in private_rules(self.cfg)[0]: yield p, "在配置的私密路径里"
        ri = os.path.realpath(self.inst)
        for d in ("state", "logs", "inbox"): yield os.path.join(ri, d), "在实例的运行态或配置里"
        yield os.path.realpath(os.path.join(ri, "config.json")), "在实例的运行态或配置里"

    def string(self, p):
        return forbidden(p, self.inst, self.cfg)

    def fd_check(self, fd, where):
        try: st = os.fstat(fd)
        except OSError as e: raise WorkflowError(f"读不到工作流：{where} 没法确认文件身份（{e.strerror or type(e).__name__}）") from None
        why = self.ids.get((st.st_dev, st.st_ino), "")
        if why: raise workflow_forbidden(where, why)


def workflow_forbidden(where, why):
    """禁区错误的统一文案：入口字符串判断和 inode 复核共用，避免同一句话散成多份。"""
    return WorkflowError(f"工作流路径 {where} {why}，不能用")


def _shown(stack, part=""):
    xs = stack + ([part] if part else [])
    return os.sep + os.sep.join(xs) if xs else os.sep


def _platform_error():
    miss = [n for n in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK") if not hasattr(os, n)]
    if miss: return "这个平台读不了自定义工作流，原因：没有 " + "、".join(miss) + "，不能安全打开；不会退回不安全读法"
    return ""


def _dirfd_error():
    return WorkflowError("这个平台读不了自定义工作流，原因：os.open 不支持 dir_fd，不能逐级安全打开；不会退回不安全读法")


def dir_open_flags():
    """打开目录的安全旗标：只打开目录本身，最后一级也不跟软链接。"""
    return os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def same_node(a, b):
    """两个 stat 是不是同一个文件系统对象。"""
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def node_sig(st):
    """读取前后核对同一对象有没有变过的签名。inode 不变但内容原地改写时，大小或时间戳会变。"""
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def open_child(parentfd, name, st0=None, want="", where="", forbid=None):
    """打开 parentfd 下的一个子项并核对还是 stat 看到的同一个对象。want 可写 dir/file；软链接不打开，调用方负责关返回的 fd。"""
    where = where or str(name)
    if st0 is None:
        try: st0 = os.stat(name, dir_fd=parentfd, follow_symlinks=False)
        except OSError as e: raise ValueError(f"cannot stat {where}: {e.strerror or type(e).__name__}") from None
    if stat.S_ISLNK(st0.st_mode): raise ValueError(f"symlink not allowed: {where}")
    if want == "dir" and not stat.S_ISDIR(st0.st_mode): raise ValueError(f"not a directory: {where}")
    if want == "file" and not stat.S_ISREG(st0.st_mode): raise ValueError(f"not a regular file: {where}")
    flags = dir_open_flags() if stat.S_ISDIR(st0.st_mode) else os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    try: fd = os.open(name, flags, dir_fd=parentfd)
    except OSError as e: raise ValueError(f"cannot open {where} safely: {e.strerror or type(e).__name__}") from None
    try:
        st = os.fstat(fd)
        if not same_node(st0, st): raise ValueError(f"source changed while opening: {where}")
        if forbid: forbid.fd_check(fd, where)
        return fd, st
    except Exception:
        os.close(fd)
        raise


def check_regular_file(st, max_bytes, where):
    """目录制品里的普通文件约束：非普通文件、硬链接、超大都拒绝。"""
    if not stat.S_ISREG(st.st_mode): raise ValueError(f"not a regular file: {where}")
    if st.st_nlink != 1: raise ValueError(f"hard-linked file: {where}")
    if st.st_size > max_bytes: raise ValueError(f"file over {max_bytes // 1024}KB: {where}")


def read_regular_fd(fd, st, max_bytes, where, deadline=None, check_change=True):
    """从已经安全打开的 fd 读完整普通文件。读完后用同一个 fd 再 fstat；check_change 为真时对象元数据变了也拒绝。"""
    data = b""
    while len(data) <= max_bytes:
        if deadline: deadline.check()
        try: x = os.read(fd, min(65536, max_bytes + 1 - len(data)))
        except OSError as e: raise ValueError(f"cannot read source file {where}: {e.strerror or type(e).__name__}") from None
        if not x: break
        data += x
    if len(data) > max_bytes: raise ValueError(f"file over {max_bytes // 1024}KB while reading: {where}")
    try: st2 = os.fstat(fd)
    except OSError as e: raise ValueError(f"cannot stat source file after reading {where}: {e.strerror or type(e).__name__}") from None
    if len(data) != st.st_size or (check_change and node_sig(st2) != node_sig(st)): raise ValueError(f"source file changed while reading: {where}")
    return data


def open_dir_fd(path, create=False, mode=0o755):
    """逐级打开一个绝对目录路径并返回最后一级的 fd。任何一级是软链接都拒绝；create=True 时缺一级建一级。"""
    raw = os.fspath(path)
    if "\0" in raw: raise ValueError("path contains NUL")
    p = os.path.normpath(os.path.abspath(raw))
    flags = dir_open_flags()
    try: fd = os.open(os.sep, flags)
    except OSError as e: raise ValueError(f"cannot open root directory securely: {e.strerror or type(e).__name__}") from None
    stack = []
    try:
        for part in [x for x in p.split(os.sep) if x]:
            shown = os.sep + os.sep.join(stack + [part])
            try: nxt = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create: raise ValueError(f"path component is missing: {shown}") from None
                try: os.mkdir(part, mode, dir_fd=fd)
                except FileExistsError: pass
                try: nxt = os.open(part, flags, dir_fd=fd)
                except OSError as e: raise ValueError(f"cannot open newly created directory {shown} securely: {e.strerror or type(e).__name__}") from None
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR): raise ValueError(f"path component is a symlink or not a directory: {shown}") from None
                raise ValueError(f"cannot open path component {shown}: {e.strerror or type(e).__name__}") from None
            os.close(fd); fd = nxt; stack.append(part)
        return fd
    except Exception:
        os.close(fd); raise


def parent_fd(path, create=False):
    """逐级安全打开 path 的父目录。返回（父目录 fd, 最后一段名字）；调用方负责关 fd。"""
    raw = os.fspath(path)
    if "\0" in raw: raise ValueError("path contains NUL")
    p = os.path.normpath(os.path.abspath(raw))
    parent, name = os.path.split(p)
    if not name or name in (".", ".."): raise ValueError(f"path has no final file component: {p}")
    return open_dir_fd(parent or os.sep, create=create), name


def open_file_fd(path, flags, mode=0o666, create_parent=False):
    """在逐级确认过的父目录里 openat 一个文件。调用方负责关返回的 fd。"""
    pfd, name = parent_fd(path, create=create_parent)
    try: return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), mode, dir_fd=pfd)
    finally: os.close(pfd)


def write_atomic(path, text, create_parent=False):
    """在确认过的父目录里写随机临时文件并 renameat 落位；父路径任何一级软链接都拒绝。"""
    pfd, name = parent_fd(path, create=create_parent)
    token = f".{name}.{os.getpid()}.{secrets.token_hex(8)}.tmp"
    data = text if isinstance(text, bytes) else str(text).encode("utf-8")
    try:
        try:
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode): raise ValueError(f"final path is a symlink: {name}")
        except FileNotFoundError: pass
        fd = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), 0o666, dir_fd=pfd)
        try:
            off = 0
            while off < len(data): off += os.write(fd, data[off:])
            os.rename(token, name, src_dir_fd=pfd, dst_dir_fd=pfd)
        finally: os.close(fd)
    except Exception:
        try: os.unlink(token, dir_fd=pfd)
        except OSError: pass
        raise
    finally:
        os.close(pfd)


def remove_tree_at(parentfd, name):
    """删除 parentfd 下的 name，全程 dir_fd：目录递归进去，软链接和文件 unlinkat；不跟任何软链接走。"""
    try: st = os.stat(name, dir_fd=parentfd, follow_symlinks=False)
    except FileNotFoundError: return
    if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
        try: fd = os.open(name, dir_open_flags(), dir_fd=parentfd)
        except OSError:
            try: st2 = os.stat(name, dir_fd=parentfd, follow_symlinks=False)
            except FileNotFoundError: return
            if stat.S_ISLNK(st2.st_mode) or not stat.S_ISDIR(st2.st_mode):
                os.unlink(name, dir_fd=parentfd); return
            raise
        try:
            for x in list(os.scandir(fd)): remove_tree_at(fd, x.name)
        finally:
            os.close(fd)
        try: os.rmdir(name, dir_fd=parentfd)
        except OSError:
            try: st2 = os.stat(name, dir_fd=parentfd, follow_symlinks=False)
            except FileNotFoundError: return
            if stat.S_ISLNK(st2.st_mode): os.unlink(name, dir_fd=parentfd)
            else: raise
    else:
        os.unlink(name, dir_fd=parentfd)


def _open_one(fd, part, flags, stack, missing, forbid=None):
    try: return os.open(part, flags, dir_fd=fd)
    except NotImplementedError: raise _dirfd_error() from None
    except OSError as e:
        where = _shown(stack, part)
        is_link = False
        try: is_link = stat.S_ISLNK(os.lstat(part, dir_fd=fd).st_mode)
        except (OSError, NotImplementedError): pass
        if e.errno == errno.ELOOP or is_link: raise WorkflowError(f"工作流路径经过软链接 {where}，不能用：软链接的落点可能换成私密或系统文件") from None
        if e.errno == errno.ENOENT:
            if forbid:
                cand = _shown(stack, part)
                why = forbid(cand)
                if why: raise WorkflowError(f"工作流路径 {cand} {why}，不能用") from None
            raise WorkflowError(missing) from None
        if e.errno == errno.ENOTDIR:
            if forbid:
                cand = _shown(stack, part)
                why = forbid(cand)
                if why: raise WorkflowError(f"工作流路径 {cand} {why}，不能用") from None
            raise WorkflowError(f"读不到工作流：{where} 的上一级不是目录") from None
        raise WorkflowError(f"读不到工作流：{where} 打不开（{e.strerror or type(e).__name__}）") from None


def open_secure_path(raw, inst, cfg, missing, final_dir, forbid=None, workflow_style=False):
    """工作流/SkillHub/模式包入口的唯一判法：先按字符串规则判落点（不遍历禁区），再从根目录逐级安全打开并按 inode 复核。
    相对路径按实例目录拼；调用方传绝对路径时原样用。返回（最后一级句柄, 逐级确认过的路径, 禁区判官）。"""
    fb = forbid or _Forbid(inst, cfg or {})
    p = _absolute(str(raw or ""), inst)
    if not p: raise WorkflowError(missing)
    cand = os.path.normpath(p)
    why = fb.string(cand)
    if why:
        if workflow_style: raise workflow_forbidden(cand, why)
        raise WorkflowError(f"directory source {cand} is forbidden: {why}")
    if hasattr(fb, "final"): fb.final = cand
    fd, shown = _open_secure(p, final_dir, missing, fb)
    return fd, shown, fb


def open_secure_dir(raw, inst, cfg, missing, forbid=None):
    """目录制品入口：open_secure_path 的 final_dir=True 形式。"""
    return open_secure_path(raw, inst, cfg, missing, True, forbid)


def _open_secure(path, final_dir, missing, forbid=None):
    """从根目录起逐级 open，每一级都 O_NOFOLLOW；每一级句柄再按文件身份查禁区。返回（句柄, 逐级确认过的路径）。调用方负责关句柄。"""
    if bad_platform := _platform_error(): raise WorkflowError(bad_platform)
    flags0 = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    try: fd = os.open(os.sep, flags0 | os.O_DIRECTORY)
    except OSError as e: raise WorkflowError(f"读不到工作流：根目录打不开（{e.strerror or type(e).__name__}）") from None
    stack, parts = [], path.split(os.sep)[1:]
    parts = [x for x in parts if x not in ("", ".")]
    try:
        if forbid: forbid.fd_check(fd, os.sep)
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            flags = flags0 | os.O_NOFOLLOW
            if not last or final_dir: flags |= os.O_DIRECTORY
            else: flags |= os.O_NONBLOCK   # FIFO 打开不挂住；普通文件不受影响，fstat 后非普通文件立即拒绝
            nxt = _open_one(fd, part, flags, stack, missing, forbid.string if forbid else None)
            newstack = (stack[:-1] if stack else []) if part == ".." else stack + [part]
            try:
                if forbid: forbid.fd_check(nxt, _shown(newstack))
            except Exception:
                os.close(nxt); raise
            os.close(fd); fd = nxt; stack = newstack
        return fd, _shown(stack)
    except Exception as e:
        os.close(fd)
        if isinstance(e, WorkflowError) and "经过软链接" in str(e) and "改成真实路径" not in str(e):
            try: rp = os.path.realpath(path)
            except (OSError, ValueError): rp = ""
            if rp: raise WorkflowError(str(e) + f"。这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：{rp}") from None
        raise


class SecureWorkflow:
    """一次安全读取的结果：body 来自 fd；setting_path/content_path 是逐级打开确认过的路径，不做 realpath。"""

    def __init__(self, body, setting_path, content_path):
        self.body, self.setting_path, self.content_path = body, setting_path, content_path


def read_secure(v, inst, cfg=None):
    """读取一个自定义工作流。任何一级软链接、硬链接、禁区、非普通文件、超大或读不了都抛 WorkflowError；非字符串形状抛 ShapeError。"""
    text = workflow_text(v)
    if "\0" in text: raise WorkflowError("这个平台读不了自定义工作流，原因：路径里有 NUL 字节；不会退回不安全读法")
    raw = _absolute(text, inst)
    if not raw: raise WorkflowError("读不到工作流：没写路径")
    fb = _Forbid(inst, cfg or {})
    missing = f"读不到工作流：路径 {raw} 不存在"
    is_md = raw.rstrip(os.sep).endswith(".md")
    fd, setting_path, fb = open_secure_path(raw, inst, cfg or {}, missing, not is_md, fb, workflow_style=True)
    try:
        if is_md:
            content_path = setting_path
        else:
            why0 = fb.string(setting_path)
            if why0: raise WorkflowError(f"工作流路径 {setting_path} {why0}，不能用")
            if not stat.S_ISDIR(os.fstat(fd).st_mode): raise WorkflowError(f"读不到工作流：{setting_path} 不是工作流目录或 .md 文件")
            missing_skill = f"读不到工作流：工作流文件 {os.path.join(setting_path, 'SKILL.md')} 不存在"
            nxt = _open_one(fd, "SKILL.md", os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | os.O_NOFOLLOW | os.O_NONBLOCK, setting_path.split(os.sep)[1:], missing_skill, fb.string)
            content_path = os.path.join(setting_path, "SKILL.md")
            try: fb.fd_check(nxt, content_path)
            except Exception:
                os.close(nxt); raise
            os.close(fd); fd = nxt
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode): raise WorkflowError(f"读不到工作流：{content_path} 不是文件")
        if st.st_nlink != 1: raise WorkflowError(f"读不到工作流：{content_path} 有硬链接（st_nlink={st.st_nlink}），不能用：同一内容可能有别的入口")
        if st.st_size > MAX_BYTES: raise WorkflowError(f"读不到工作流：{content_path} 超过 {MAX_BYTES // 1024}KB")
        why = fb.string(setting_path) or fb.string(content_path)
        if why: raise WorkflowError(f"工作流路径 {setting_path} {why}，不能用")
        data = b""
        while len(data) <= MAX_BYTES:
            try: chunk = os.read(fd, MAX_BYTES + 1 - len(data))
            except OSError as e: raise WorkflowError(f"读不到工作流：工作流文件 {content_path} 读不了（{e.strerror or type(e).__name__}）") from None
            if not chunk: break
            data += chunk
        if len(data) > MAX_BYTES: raise WorkflowError(f"读不到工作流：{content_path} 超过 {MAX_BYTES // 1024}KB")
        try: body = data.decode("utf-8")
        except UnicodeDecodeError: raise WorkflowError(f"读不到工作流：工作流文件 {content_path} 读不了（UnicodeDecodeError）") from None
        return SecureWorkflow(body, setting_path, content_path)
    finally:
        os.close(fd)


def read_body(v, inst, cfg=None):
    """全仓库唯一的工作流正文入口：原始配置值 + 实例目录 → 正文；不能用时抛 WorkflowError。"""
    return read_secure(v, inst, cfg).body


def module_dir(file):
    """已安装模块自己的真实目录：只用来找随代码一起装的内置工作流，不用于用户配置的路径。"""
    return os.path.dirname(os.path.realpath(file))


def validate(v, inst, cfg):
    """保存和安装时的同源校验。返回（逐级确认过的设置路径，错误文字）；错误为空就是能用。"""
    try: return read_secure(v, inst, cfg).setting_path, ""
    except ShapeError as e: return "", str(e)
    except WorkflowError as e: return os.path.normpath(_absolute(v, inst)), str(e)
