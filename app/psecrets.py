#!/usr/bin/env python3
"""项目密钥的单文件存储（#313）：每个项目一份 secrets.json，读不出就失败关闭，不回退主人的主机令牌。

Input:  tk（tasks 模块，函数第一个参数传 _me()）、项目短名、密钥名、密钥值
Output: set_secret / get_secret / token_row / meta / names / remove_secret 读写 state/project-secrets/<短名>/secrets.json（文件 0600、目录 0700）；
        salt / fingerprint 加盐指纹（state/secret-salt，只有 set 和 fingerprint 碰盐，读密钥和取仓库路径不碰）；
        resolve_codeup_token(tk, project, cfg=None, platform=None, uid=None) 项目令牌的唯一真源：按归属短名读项目密钥，坏了抛 SecretStoreError、绝不回退主机令牌，没配才回退平台主机令牌；
        merge 并项目时的密钥并集（目标赢，源同名留作 <源>/<名>，重跑不重复）、clear_origin 拆项目后摘掉目标里的出处、forget 撤项目时删目录、health 给 /status 的体检
Pos:    tasks 按路径加载（tasks.psecrets）。写盘只经 fsio.write / fsio.create_atomic，读只经 fsio.read，删只删自己根目录下认识的那几个名字（目录删不掉抛 SecretStoreError，不假装删了）。
        所有读写、建目录、删目录、体检在碰 _dir() 前先核根目录 project-secrets/（_root_bad / _check_root）：是软链接、不是目录、组/其他权限或特殊位、属主不对、读不出都失败关闭，
        绝不穿过软链接或宽权限根目录去读写、删除实例外的文件；根目录不存在由 _check_root 返回 False，只有 _ensure_dir 新建时创建（并复核并发建出的根目录）。
        health 先看根目录 project-secrets/ 自己：不在是没配过；是软链接、不是目录、权限过宽、属主不对、读不出都报一条 (project-secrets, 原因和修法)。
        路径上没有东西（没配过、刚被并项目或撤项目的进程删了）由 _lstat 给出 None；别的读错（没权限、路上不是目录）一律抛，不当成没配。
        失败关闭都抛 SecretStoreError，绝不当成“没配”：corrupt（JSON 坏）、shape（格式不对）、too_open（文件权限宽）、dir_too_open（目录权限宽）、
        symlink / dir_symlink（软链接）、owner / dir_owner（属主不对）、unreadable（读不出）；根目录另有 root_symlink、root_not_dir、root_too_open、root_owner、root_unreadable；
        盐另有 salt、salt_too_open、salt_owner、salt_symlink。
        按项目查的入口（set、get、meta、names、remove）都先把短名归到当前归属（resolve_project）；merge、forget 是搬迁和清理，名字照给的原样用。
"""
import contextlib, errno, hashlib, json, os, re, secrets, stat, time

FP_RE = re.compile(r"^sha256:[0-9a-f]{12}$")
FILE = "secrets.json"   # 每个项目目录下的文件名；它的随机临时名是 <文件名>.<十六进制>.tmp（fsio.write 起的）
ROOT_NAME = "project-secrets"
SALT_NAME = "secret-salt"


class SecretStoreError(Exception):
    """密钥库读不了、不信。code 是 psecret.<code> 的文案键，project、path 给日志和测试用；消息已经是给人看的中英文，带着修法。"""
    def __init__(self, code, msg, project="", path=""):
        super().__init__(msg)
        self.code, self.project, self.path = code, project, path


def _safe_proj(name): return isinstance(name, str) and bool(name) and name not in (".", "..") and not re.search(r"[/\\\0]", name)


def _safe_key(name): return isinstance(name, str) and 0 < len(name) <= 100 and "\0" not in name and name.strip() == name and not name.startswith("/")


def _good_row(row):
    """一条密钥记录的形状：value 是非空白的字符串，fp 是加盐指纹。缺一个、坏一个都不当“没配”。"""
    if not isinstance(row, dict): return False
    v, fp = row.get("value"), row.get("fp")
    return isinstance(v, str) and bool(v.strip()) and isinstance(fp, str) and bool(FP_RE.match(fp))


def _meta(row): return {k: v for k, v in row.items() if k != "value"}


def _root(tk): return os.path.join(tk.ROOT, "state", ROOT_NAME)
def _dir(tk, proj): return os.path.join(_root(tk), proj)
def _file(tk, proj): return os.path.join(_dir(tk, proj), FILE)
def _salt_path(tk): return os.path.join(tk.ROOT, "state", SALT_NAME)


def _unreadable(tk, proj, path, e):
    raise SecretStoreError("unreadable", tk.tr("psecret.unreadable", project=proj, path=path, err=str(e) or type(e).__name__), proj, path)


def _corrupt(tk, proj, path, e):
    raise SecretStoreError("corrupt", tk.tr("psecret.corrupt", project=proj, path=path, err=str(e) or type(e).__name__), proj, path)


def _salt_bad(tk, p, code="salt"):
    """盐读不出、是空的（salt）。project 留空；权限、属主的文案参数给全，tr 不缺参数。"""
    raise SecretStoreError(code, tk.tr("psecret." + code, project="", path=p, uid=os.getuid(), gid=os.getgid(), mode="", err=""), "", p)


def _lstat(path):
    """os.lstat 的结果，不跟软链接。路径上没有东西就是 None（没配过，或刚被并项目、撤项目的进程删了）；
    别的读错（没权限、路上哪一级不是目录）照常抛 OSError，不当成没配。"""
    st = None
    try: st = os.lstat(path)
    except OSError as e:
        if not isinstance(e, FileNotFoundError): raise
    return st


def _root_bad(tk, uid=None):
    """根目录 project-secrets/ 自己的毛病：(文案键, 给人看的原因和修法)；不在、健康返回 None。
    依次看软链接、不是目录、组/其他权限或特殊位（0o7077；0000 不算宽，留给读操作报读不出）、属主不符。
    读不出（不是“没有”）照常抛 OSError，由调用方报。不带任何密钥值。"""
    st = _lstat(_root(tk))
    if st is None: return None
    want = os.getuid() if uid is None else uid
    mode = stat.S_IMODE(st.st_mode)
    if stat.S_ISLNK(st.st_mode): code = "root_symlink"
    elif not stat.S_ISDIR(st.st_mode): code = "root_not_dir"
    elif mode & 0o7077: code = "root_too_open"
    elif st.st_uid != want: code = "root_owner"
    else: return None
    return code, tk.tr("psecret." + code, project="", path=_root(tk), mode=format(mode, "04o"), uid=want, gid=os.getgid(), err="")


def _root_unreadable(tk, uid, e):
    """根目录自己读不出：所有项目失败关闭，报 root_unreadable，带修法（chown/chmod）。"""
    want = os.getuid() if uid is None else uid
    p = _root(tk)
    raise SecretStoreError("root_unreadable", tk.tr("psecret.root_unreadable", project="", path=p, mode="", uid=want, gid=os.getgid(), err=str(e) or type(e).__name__), "", p)


def _check_root(tk, uid=None):
    """核根目录 project-secrets/：有毛病抛 SecretStoreError（root_symlink / root_not_dir / root_too_open / root_owner / root_unreadable），
    不存在返回 False，存在且健康可读可进入返回 True。所有碰项目目录的入口先过这里。"""
    root = _root(tk)
    try:
        bad = _root_bad(tk, uid=uid)
        if bad: raise SecretStoreError(bad[0], bad[1], "", root)
        st = _lstat(root)
    except OSError as e:
        _root_unreadable(tk, uid, e)
    if st is None: return False
    if not os.access(root, os.R_OK | os.X_OK):
        _root_unreadable(tk, uid, PermissionError(errno.EACCES, os.strerror(errno.EACCES), root))
    return True


def _root_taken(tk, proj, path, e, uid=None):
    """路径上说“不是目录”（根目录被普通文件占住了，哪个项目都会这样）：根目录自己的毛病照它报（code 是根目录的毛病，path 是根目录），
    不叫人去修项目的目录；根目录自己也读不出照 root_unreadable 报；没查出毛病照原样报 unreadable。"""
    try: bad = _root_bad(tk, uid=uid)
    except OSError as e2: _root_unreadable(tk, uid, e2)
    if bad: raise SecretStoreError(bad[0], bad[1], "", _root(tk)) from e
    _unreadable(tk, proj, path, e)


def _stat(tk, proj, path, uid=None):
    """项目的密钥目录、密钥文件的 _lstat：读不出（不是“没有”）报 unreadable。路上不是目录是根目录被普通文件占住了：报根目录。"""
    try: return _lstat(path)
    except OSError as e:
        if isinstance(e, NotADirectoryError): _root_taken(tk, proj, path, e, uid=uid)
        _unreadable(tk, proj, path, e)


def _expect(tk, st, kind, proj, path, tight=False, uid=None):
    """失败关闭的核对，只看 lstat 的结果，不跟软链接。kind："" 是密钥文件，"dir" 是项目目录，"salt" 是盐，文案键是 psecret.<kind 前缀.><名>。
    tight（文件和盐）：group、other 的任何位、setuid/setgid/sticky、任何执行位都算宽，0400 这种更严的照常放行（读不出来由 fsio.read 报 unreadable）；
    目录：必须是目录且正好 0700。uid 不给就是运行服务的用户。"""
    want = os.getuid() if uid is None else uid
    mode = stat.S_IMODE(st.st_mode)
    pre = kind + "_" if kind else ""

    def fail(name):
        raise SecretStoreError(pre + name, tk.tr("psecret." + pre + name, project=proj, path=path, mode=format(mode, "04o"), uid=want, gid=os.getgid(), err=""), proj, path)

    if stat.S_ISLNK(st.st_mode): fail("symlink")
    if tight:
        if mode & 0o7077 or mode & 0o111: fail("too_open")
    elif not stat.S_ISDIR(st.st_mode): fail("not_dir")   # 目录的位置上是个普通文件：说的是“不是目录”，不叫人 chmod 700
    elif mode != 0o700: fail("too_open")
    if st.st_uid != want: fail("owner")


def _check_dir(tk, proj, uid=None):
    """先核根目录（坏了抛 SecretStoreError，不在返回 False）；项目目录在就核它（软链接、过宽、属主不对都失败关闭），返回 True；不在返回 False；读不出抛 unreadable。"""
    if not _check_root(tk, uid=uid): return False
    d = _dir(tk, proj)
    st = _stat(tk, proj, d, uid=uid)
    if st is None: return False
    _expect(tk, st, "dir", proj, d, False, uid)
    return True


def _read(tk, proj, uid=None):
    """读一个项目的密钥表。没配过（目录不在，或目录在、文件不在）返回 None；目录在就先核目录，再核文件、读内容、核形状，坏了抛 SecretStoreError。"""
    if not _safe_proj(proj): return None
    if not _check_dir(tk, proj, uid): return None
    p = _file(tk, proj)
    st = _stat(tk, proj, p, uid=uid)
    if st is None: return None
    _expect(tk, st, "", proj, p, True, uid)
    try: text = tk.fsio.read(p).decode("utf-8")
    except OSError as e: _unreadable(tk, proj, p, e)
    except ValueError as e: _corrupt(tk, proj, p, e)
    try: data = json.loads(text)
    except ValueError as e: _corrupt(tk, proj, p, e)
    rows = data.get("secrets") if isinstance(data, dict) else None
    if not isinstance(data, dict) or isinstance(data.get("version"), bool) or data.get("version") != 1 or not isinstance(rows, dict):
        raise SecretStoreError("shape", tk.tr("psecret.shape", project=proj, path=p, err=""), proj, p)
    for k, v in rows.items():
        if not _safe_key(k) or not _good_row(v):
            raise SecretStoreError("shape", tk.tr("psecret.shape", project=proj, path=p, err=""), proj, p)
    return data


def _mkdir(path):
    """建一个目录，建完把权限定成 0700（umask 可能收掉位）。返回 "created"；路径上已经有东西了（别的进程刚建好，或是坏文件、软链接）返回 "exists"，不动它。"""
    try: os.mkdir(path, 0o700)
    except FileExistsError: return "exists"
    os.chmod(path, 0o700)
    return "created"


def _ensure_dir(tk, proj, uid=None):
    """项目目录不在就建一个 0700 的；已经在了（别的进程刚建，或调用方先 _read 核过）就只核一遍，不改它的权限、不跟软链接。
    先核根目录 project-secrets/，坏了抛不建；根目录不在就先建一个 0700 的（_mkdir 建完定权限，umask 收不掉位；全新实例在 umask 0o777 下不会建出 0000 的根目录），
    并发的进程抢先建了（_mkdir 返回 exists）再核一遍，确认不是软链接、不是坏目录、权限属主都对才往里面建子目录。
    核的时候发现又没了（撤项目的进程刚删了）：这次不写，报出来。"""
    d = _dir(tk, proj)
    root = _root(tk)
    if not _check_root(tk, uid=uid):
        os.makedirs(os.path.dirname(root), mode=0o700, exist_ok=True)
        if _mkdir(root) == "exists" and not _check_root(tk, uid=uid):
            _root_unreadable(tk, uid, FileNotFoundError(errno.ENOENT, "project secrets root directory vanished"))
    if _mkdir(d) == "created": return
    if not _check_dir(tk, proj, uid): _unreadable(tk, proj, d, FileNotFoundError(errno.ENOENT, "project secret directory vanished"))


def _lock(tk):
    """写路径持 projects.json 的跨进程锁（members._plock）；members 不在（单独加载的测试）就没有锁。"""
    m = getattr(tk, "members", None)
    if m is not None and getattr(m, "_plock", None) and getattr(tk, "_Lock", None): return m._plock(tk)
    return contextlib.nullcontext()


def _dump(rows): return json.dumps({"version": 1, "secrets": rows}, ensure_ascii=False, indent=1, sort_keys=True)


def _write(tk, proj, rows, uid=None):
    if not _check_root(tk, uid=uid): _root_unreadable(tk, uid, FileNotFoundError(errno.ENOENT, "project secrets root directory vanished"))
    tk.fsio.write(_file(tk, proj), _dump(rows), 0o600)


def resolve_project(tk, proj):
    """项目短名（含被并掉的旧短名）归到当前归属的短名：问 members.container_of_name。members 不在、问不出来、归出来的名字不能当目录名，都保留原名。"""
    if not _safe_proj(proj): return proj
    try: c = getattr(tk, "members").container_of_name(tk, proj)
    except Exception: return proj
    return c if _safe_proj(c) else proj


def _create_salt(tk, p):
    """盐不在就独占新建一份（fsio.create_atomic：写满临时名再 link，别的进程要么看不到、要么看到写满的）。调用方先建好上级目录。
    返回 "created"；并发的另一个进程抢先建好了（FileExistsError）返回 "exists"，这不是失败：调用方去读它那份。"""
    try: tk.fsio.create_atomic(p, secrets.token_hex(32), 0o600)
    except FileExistsError: return "exists"
    return "created"


def salt(tk, uid=None):
    """密钥盐（state/secret-salt，0600）。不在就独占新建；在就先核（软链接、过宽、带执行位、属主不对都抛），再读；
    内容短于 32 个字符、读不出都抛 salt，提示主人删掉重建。"""
    p = _salt_path(tk)
    try: st = _lstat(p)
    except OSError: _salt_bad(tk, p)
    if st is None:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _create_salt(tk, p)
        st = _lstat(p)
        if st is None: _salt_bad(tk, p)   # 刚建好就没了（主人照着提示把盐删了）：这次不接着建，下次用时重建
    _expect(tk, st, "salt", "", p, True, uid)
    try: s = tk.fsio.read(p).decode("utf-8").strip()
    except (OSError, ValueError): _salt_bad(tk, p)
    if len(s) < 32: _salt_bad(tk, p)
    return s


def fingerprint(tk, value, uid=None):
    """密钥值的加盐指纹（显示用）：sha256(盐 + \\0 + 值) 的前 12 位，同值在不同实例上不一样。"""
    return "sha256:" + hashlib.sha256((salt(tk, uid=uid) + "\0" + value).encode("utf-8")).hexdigest()[:12]


def set_secret(tk, proj, name, value, purpose="", by="owner", uid=None, note=None):
    """存一条密钥：目录 0700、文件 0600。目录或文件已经在了先核（坏文件、软链接、过宽的不覆盖）。轮换时旧的指纹追加进 prev，迁入条目的 from、orig 留着。
    返回的元信息剥掉了 value。短名、密钥名、值不合法抛 ValueError。note 是命令行 --note 的同义入口（存进 purpose）。"""
    if note is not None: purpose = note
    if not _safe_proj(proj) or not _safe_key(name) or not (isinstance(value, str) and value.strip()):
        raise ValueError(tk.tr("psecret.bad_input"))
    rp = resolve_project(tk, proj)
    _check_root(tk, uid=uid)   # 根目录坏了先报根目录（root_symlink / root_too_open / root_owner 等），不先碰盐也不写盘
    fp = fingerprint(tk, value, uid=uid)
    with _lock(tk):
        rows = dict((_read(tk, rp, uid=uid) or {}).get("secrets") or {})
        old = rows.get(name) if isinstance(rows.get(name), dict) else {}
        row = {k: old[k] for k in ("from", "orig") if k in old}
        prev = [x for x in (old.get("prev") or []) if isinstance(x, str)] if isinstance(old.get("prev"), list) else []
        if old.get("fp") and old["fp"] != fp and old["fp"] not in prev: prev.append(old["fp"])
        row.update(value=value, purpose=purpose if purpose else (old.get("purpose") if isinstance(old.get("purpose"), str) else ""), fp=fp, len=len(value),
                   updated_at=int(time.time()), by=by)
        if prev: row["prev"] = prev
        rows[name] = row
        _ensure_dir(tk, rp, uid)
        _write(tk, rp, rows, uid=uid)
    out = _meta(row)
    out["name"] = name
    return out


def token_row(tk, proj, name, uid=None):
    """一条密钥的整条记录（含 value），只给服务办事的代码用：没有返回 None，文件坏了照抛。"""
    rows = (_read(tk, resolve_project(tk, proj), uid=uid) or {}).get("secrets") or {}
    return dict(rows[name]) if isinstance(rows.get(name), dict) else None


def get_secret(tk, proj, name, uid=None):
    """一条密钥的值：没配返回 None；读不出、坏了抛 SecretStoreError，绝不静默当成没配。"""
    row = token_row(tk, proj, name, uid=uid)
    return row["value"] if row else None


def _host_platform(tk, platform):
    """取主机令牌的平台对象：调用方给了就用它（字符串按登记表查），没给用 Codeup（tk.platforms 或旁边的 platforms 包）。"""
    if isinstance(platform, str):
        ps = getattr(tk, "platforms", None)
        platform = ps.get(platform) if ps is not None else None
    if platform is not None: return platform
    ps = getattr(tk, "platforms", None)
    if ps is None:
        loader = getattr(tk, "_pkg", None)
        ps = loader("platforms") if callable(loader) else None
    if ps is not None: return ps.get("codeup")
    from platforms.codeup import CodeupPlatform
    return CodeupPlatform()


def resolve_codeup_token(tk, project, cfg=None, platform=None, uid=None):
    """取仓库、建/查合并请求用哪个令牌的唯一真源：项目自己配的赢，项目没配才回退平台的主机令牌。
    project 先归到当前归属短名（resolve_project）；短名非法时不查项目文件，直接回退主机令牌。
    项目密钥文件损坏、权限过宽、属主不符、软链接、形状错、读不出：SecretStoreError 直接抛，绝不回退主机令牌，绝不打平台令牌的主机文件。
    返回 (值, 来源 "project" / "host" / "none", 归属短名)；主机令牌为空时值是空串。只用 _read 和平台的 git_token，绝不创建或读取盐文件。"""
    rp = resolve_project(tk, project)
    plat = _host_platform(tk, platform)
    key = getattr(plat, "secret_name", "") or "codeup_token"
    if _safe_proj(rp):
        data = _read(tk, rp, uid=uid)
        rows = (data or {}).get("secrets") if isinstance(data, dict) else None
        if isinstance(rows, dict) and key in rows:
            return rows[key]["value"], "project", rp
    host = plat.git_token(cfg)
    return (host, "host", rp) if host else ("", "none", rp)


def meta(tk, proj, uid=None):
    """这个项目每条密钥的元信息（没有 value）：{密钥名: 记录}。文件坏了照抛。"""
    rows = (_read(tk, resolve_project(tk, proj), uid=uid) or {}).get("secrets") or {}
    return {k: _meta(v) for k, v in sorted(rows.items())}


def names(tk, proj, uid=None): return sorted(meta(tk, proj, uid=uid))


def list_meta(tk, proj, uid=None):
    """项目密钥的元信息清单（按名字排序，每条带 name；note 是存下来的说明，零明文值）。"""
    return [dict(row, name=k, note=row.get("purpose", "")) for k, row in meta(tk, proj, uid=uid).items()]


def list_text(tk, proj, uid=None):
    """密钥清单给人看的文字：每条名字、指纹、更新时间、说明；空表说还没有项目密钥。"""
    rp = resolve_project(tk, proj)
    rows = list_meta(tk, rp, uid=uid)
    if not rows: return tk.tr("psecret.cli.list_empty", project=rp)
    return "\n".join(f"{r.get('name', '')} {r.get('fp', '')} {r.get('updated_at', '')} {r.get('note', '')}".rstrip() for r in rows)


def remove_secret(tk, proj, name, uid=None):
    """删一条密钥：有就原子写回、返回 True；没有返回 False（文件坏了照抛）。空目录留着，并项目、撤项目时才清。"""
    rp = resolve_project(tk, proj)
    with _lock(tk):
        rows = dict((_read(tk, rp, uid=uid) or {}).get("secrets") or {})
        if name not in rows: return False
        rows.pop(name)
        _write(tk, rp, rows, uid=uid)
    return True


def _already(trows, source, name, srow):
    """源这一条上次已经迁进目标了（目标写好了、源目录还没来得及删）。只认真正迁入过的条目，认的是出处、不是指纹
    （同值同名不是迁入的证据：两边各配各的也会同值，目标自己那条没有 from）。认两种：
    目标里任何一条记着 from=源、orig=名的（上一轮搬过来的，落在原名、<源>/<名>，或原名和 <源>/<名> 都被占了时的 <源>/<名>-N）；
    源这条自己就是多级并项目搬来的（带着 from、orig，如 z -> a -> b）：目标里有一条的 from、orig 跟它的一样（目标那条轮换过指纹也对得上）。
    目标原本没有 from 的原生条目，两种都碰不到。"""
    sof, soo = srow.get("from"), srow.get("orig")
    for k, r in trows.items():
        if not isinstance(r, dict): continue
        if r.get("from") == source and r.get("orig") == name: return True
        if sof and r.get("from") == sof and r.get("orig") == soo: return True
    return False


def _drop_dir(tk, proj, uid=None):
    """删一个项目的密钥目录：先核根目录，根目录不存在直接返回，根目录坏了照抛（绝不穿过软链接根目录删实例外文件）。
    目录自己是软链接就只删链接；路径上是个普通文件（坏文件）也删掉；是目录就只删 secrets.json 和它的随机临时名，再 rmdir
    （里面留了别的东西 rmdir 会失败）。已经不在了（撤项目的进程刚删过）就算删了。删不掉抛 SecretStoreError（drop_failed，带路径和原因），不假装删了。"""
    if not _check_root(tk, uid=uid): return
    d = _dir(tk, proj)
    try:
        st = _lstat(d)
        if st is None: return
        if not stat.S_ISDIR(st.st_mode): os.unlink(d); return
        for n in sorted(os.listdir(d)):
            if n == FILE or (n.startswith(FILE + ".") and n.endswith(tk.fsio.TMP_TAIL)): os.unlink(os.path.join(d, n))
        os.rmdir(d)
    except OSError as e:
        raise SecretStoreError("drop_failed", tk.tr("psecret.drop_failed", project=proj, path=d, err=str(e) or type(e).__name__, uid=os.getuid(), gid=os.getgid()), proj, d) from e


def merge(tk, source, target, crash=None, uid=None):
    """并项目：源的密钥并进目标，目标已有的同名键目标赢、源的改名留作 <源>/<名>（再撞加 -2、-3），迁入的条目记 from、orig。返回改名记录 ["shared->a/shared", …]。
    重跑幂等：目标写好之后、删源之前被杀（crash 测试钩就在这两步之间），重跑时目标里已经有这一条（_already）就跳过，不会再生成一条 a/k1。
    先原子写目标，再删源目录（删不掉抛 SecretStoreError，重跑不重复）；两边的文件坏了都照抛，一个字节不动。"""
    if not (_safe_proj(source) and _safe_proj(target)) or source == target: return []
    moved = []
    with _lock(tk):
        srows = (_read(tk, source, uid=uid) or {}).get("secrets") or {}
        trows = dict((_read(tk, target, uid=uid) or {}).get("secrets") or {})
        for name, row in sorted(srows.items()):
            if _already(trows, source, name, row): continue
            new = dict(row); new.setdefault("from", source); new.setdefault("orig", name)
            key = name
            if key in trows:
                key, i = f"{source}/{name}", 1
                while key in trows: i += 1; key = f"{source}/{name}-{i}"
                moved.append(f"{name}->{key}")
            if not _safe_key(key): raise ValueError(tk.tr("psecret.bad_input"))
            trows[key] = new
        if srows:
            _ensure_dir(tk, target, uid)
            _write(tk, target, trows, uid=uid)
        if crash: crash()
        _drop_dir(tk, source, uid=uid)
    return moved


def clear_origin(tk, project, source, uid=None):
    """拆项目之后收尾：目标里上一轮从 source 迁入的条目（from == source）摘掉 from、orig，从此算目标原生所有，返回摘掉的条数。
    不摘的话，旧短名拆出去成了新项目、再配同名密钥、再并回来时，merge 会把它当成“上一轮迁过的”跳掉，源目录还照删，新值就丢了。
    目标没配过（文件不在）返回 0；文件坏了照抛 SecretStoreError，一个字节不动。名字照给的原样用（跟 merge 一对）。"""
    if not (_safe_proj(project) and _safe_proj(source)): return 0
    with _lock(tk):
        rows = dict((_read(tk, project, uid=uid) or {}).get("secrets") or {})
        hit = [k for k, r in rows.items() if r.get("from") == source]
        for k in hit: rows[k] = {n: v for n, v in rows[k].items() if n not in ("from", "orig")}
        if hit: _write(tk, project, rows, uid=uid)
        return len(hit)


def forget(tk, *names, uid=None):
    """撤项目：删这个项目和它各个别名的密钥目录（名字照给的原样删，不归并归属）。先核根目录：不存在直接返回 []，坏了照抛，
    绝不穿过软链接根目录去碰实例外文件。文件坏的也照删，清单里记一条“文件坏了”。返回删掉的条目清单。"""
    if not _check_root(tk, uid=uid): return []
    gone = []
    for proj in dict.fromkeys(names):
        if not _safe_proj(proj) or not os.path.lexists(_dir(tk, proj)): continue
        try: gone += [f"{proj}/{k}" for k in sorted((_read(tk, proj, uid=uid) or {}).get("secrets") or {})]
        except SecretStoreError: gone.append(tk.tr("psecret.broken_row", project=proj))
        _drop_dir(tk, proj, uid=uid)
    return gone


def health(tk, uid=None):
    """/status 的体检：project-secrets/ 下每个项目（目录或软链接）各读一遍，返回坏项目的 [(短名, 给人看的原因和修法), …]。单个项目坏了不中断，健康的不报，不带任何密钥值。
    根目录自己坏了（软链接、不是目录、权限过宽、属主不对、读不出）所有项目都受影响，报一条 (project-secrets, 原因和修法)；根目录不在是没配过，健康。"""
    out = []
    try:
        bad = _root_bad(tk, uid=uid)
        if bad: return [(ROOT_NAME, bad[1])]
        items = sorted(os.listdir(_root(tk)))
    except FileNotFoundError: return out
    except OSError as e: return [(ROOT_NAME, tk.tr("psecret.root_unreadable", project="", path=_root(tk), mode="", uid=os.getuid() if uid is None else uid, gid=os.getgid(), err=str(e) or type(e).__name__))]
    for n in items:
        d = _dir(tk, n)
        if not (os.path.islink(d) or os.path.isdir(d)): continue
        try: _read(tk, n, uid=uid)
        except SecretStoreError as e: out.append((n, str(e)))
    return out
