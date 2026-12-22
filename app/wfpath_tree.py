"""wfpath 拆出的路径与目录树部件：凭据/可读目录判定、路径禁区、逐级安全打开。

Input:  wf（wfpath.py 加载时放进的全局名字代理，用到门面/别的部件的名字时现取）；实例目录、config、路径
Output: 凭据/可读判定、TreeForbid/_Forbid、fd 级安全打开/读取和校验函数；wfpath.py 按 __all__ 绑回门面
Pos:    wfpath.py 拆出来的一块。只放代码不放状态：门面常量和别的部件函数都经 wf.X 现取，本文件不 import wfpath
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, unicodedata
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

wf: object   # wfpath.py 加载本模块前放进来，用到时现取
__all__ = ['real_or_literal', 'home_forms', 'claude_readable', 'gemini_readable', 'owner_transcript_readable', 'cred_hit', 'is_credential_path', 'claude_project_slug', 'safe_display', 'X', 'under', '_i18n', 'cfg_lang', 'tr_cfg', 'doc_path', 'forbidden', 'TreeForbid', '_Forbid', 'fd_path', 'workflow_forbidden', 'zone_why', 'missing_why', '_shown', '_platform_error', '_dirfd_error', 'same_node', 'node_sig', 'open_child', 'check_regular_file', 'read_regular_fd', 'parent_fd', 'rel_parts', '_lstat_at', '_mkdir_if_absent', '_open_refused', 'parent_rel', 'check_target', '_fchmod_in', 'fchmod_at', 'fchmod_under', 'mkdir_at', 'write_atomic_under', 'open_secure_path', 'open_secure_dir', '_open_secure', 'SecureWorkflow', 'read_secure', 'read_body', 'module_dir', 'validate_detail', 'validate']

def real_or_literal(p):
    """解软链；没权限解的（/proc/<别人的进程>/cwd 抛 PermissionError）按字面绝对路径判：判私密路径的几处用它，不让护栏整条崩掉。
    读工作流正文那条（read_secure）不用它：那里解不开就该拒。"""
    try: return os.path.realpath(p)
    except OSError: return os.path.normpath(os.path.abspath(p))

def home_forms(home, name):
    """家目录下一个名字要比的写法（casefold）：本来的路径；它自己是软链时（dotfiles 常把 ~/.claude 整个链到别处）再加真实落点，
    不然路径一 realpath 就认不出来了。落点是家目录本身或它的上级时不加，免得把整个家目录算进去。"""
    d = os.path.join(home, *name.split("/")); real = wf.real_or_literal(d)
    if real == d or home == real or home.startswith(real.rstrip(os.sep) + os.sep): return (d.casefold(),)
    return (d.casefold(), real.casefold())

def claude_readable(path, home=None):
    """真实路径是不是 ~/.claude 下给智能体读的说明。path 要先 realpath（技能目录里软链到登录态的，落点在外面，不算）。"""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    p = os.path.normpath(str(path or "")).casefold()
    return any(p == d or p.startswith(d + os.sep) for b in wf.home_forms(home, ".claude") for d in (os.path.join(b, *n.split("/")) for n in wf.CLAUDE_READABLE))

def gemini_readable(path, home=None):
    """真实路径是不是 ~/.gemini 下只读放行的技能/说明：GEMINI.md、skills/**、antigravity-cli/skills/**、
    antigravity-cli/builtin/**。路径按 realpath 校验必须在白名单根下（软链逃出根或指到登录凭据的都不算），
    写入/删除/编辑不走这个豁免。"""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    real = wf.real_or_literal(str(path or ""))
    q = os.path.normpath(real).casefold()
    for b in wf.home_forms(home, ".gemini"):
        for n in wf.GEMINI_READABLE:
            d = os.path.join(b, *n.split("/")).casefold()
            if n == "GEMINI.md":
                if q == d: return True
            elif q == d or q.startswith(d + os.sep): return True
    return False

def owner_transcript_readable(path, home=None):
    """真实路径是不是主人私聊主控可以只读的会话记录：~/.gemini/antigravity-cli/brain 下的
    transcript.jsonl / transcript_full.jsonl 和供 find、glob、listdir 扫描的那几层目录；
    ~/.claude/projects 下会话的 .jsonl 和同样几层目录。登录凭据、steps、.user_uploaded、含 .. 的写法、
    指向凭据或逃出白名单根的软链一律不算（path 先解软链再按形状比）。"""
    raw = str(path or "")
    if not raw or "\0" in raw or any(x == ".." for x in re.split(r"[/\\]", raw)): return False
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    if raw == "~": raw = home
    elif raw.startswith("~/"): raw = os.path.join(home, raw[2:])
    real = os.path.normpath(wf.real_or_literal(raw if os.path.isabs(raw) else os.path.join(os.getcwd(), raw)))
    q = real.casefold()
    bad = ("antigravity-oauth-token", ".credentials.json", "settings.json", "settings.local.json", "history.jsonl",
           "daemon", "conversations", "steps", ".user_uploaded", ".ssh")
    if any(x.casefold() in bad for x in q.split(os.sep)): return False
    isdir, exists = os.path.isdir(real), os.path.exists(real)
    seg = lambda x: bool(x) and x not in (".", "..") and "\0" not in x
    dir_ok = lambda: isdir or not exists
    for b in wf.home_forms(home, ".gemini"):
        r = os.path.join(b, "antigravity-cli", "brain")
        if q == r: return dir_ok()
        if not q.startswith(r + os.sep): continue
        a = q[len(r) + 1:].split(os.sep)
        if not seg(a[0]): continue
        if len(a) == 1: return dir_ok()
        if a[1:] in ([".system_generated"], [".system_generated", "logs"]): return dir_ok()
        if (len(a) == 4 and a[1] == ".system_generated" and a[2] == "logs"
                and a[3] in ("transcript.jsonl", "transcript_full.jsonl")): return not isdir
    for b in wf.home_forms(home, ".claude"):
        r = os.path.join(b, "projects")
        if q == r: return dir_ok()
        if not q.startswith(r + os.sep): continue
        a = q[len(r) + 1:].split(os.sep)
        if not seg(a[0]) or not all(seg(x) for x in a[1:]): continue
        if len(a) == 1: return dir_ok()
        if len(a) == 2: return (a[1].endswith(".jsonl") and not isdir) or dir_ok()
        if len(a) == 3 and a[2] == "subagents": return dir_ok()
        if len(a) == 4 and a[2] == "subagents" and a[3].endswith(".jsonl"): return not isdir
    return False

def cred_hit(path, home=None, read=False):
    """一个真实路径是不是落在 home 下的凭据目录/文件里（清单：CREDENTIAL_HOME_NAMES）。整段路径按大小写不敏感比，名字后面必须是结尾或分隔符
    （.claude.json 是单独一个清单项，不靠 ~/.claude 盖住）。read=True 是只读的判法：CLAUDE_READABLE 和 GEMINI_READABLE 里的说明不算；
    path 要先 realpath（gemini_readable 自己再 realpath 校验一次白名单根）。各护栏共用这一份判法。"""
    home = wf.real_or_literal(home or os.path.expanduser("~"))
    p = os.path.normpath(str(path or "")).casefold()
    if read and wf.claude_readable(path, home): return ""
    if read and wf.gemini_readable(path, home): return ""
    for n in wf.CREDENTIAL_HOME_NAMES:
        if any(p == d or p.startswith(d + os.sep) for d in wf.home_forms(home, n)): return n
    return ""

def is_credential_path(path, home=None, read=False):
    """路径是不是凭据目录/文件（cred_hit 的布尔写法，只读白名单同 cred_hit）。"""
    return bool(wf.cred_hit(path, home, read=read))

def claude_project_slug(cwd):
    """Claude 给一个工作目录的 projects 下的名字：真实路径里的非字母数字全换成横线。tasks_box.transcript_dir 用同一个写法。"""
    return re.sub(r"[^A-Za-z0-9]", "-", wf.real_or_literal(os.path.expanduser(str(cwd or ""))))

def safe_display(x, limit=240):
    """进回执或错误文字的不可信显示值：孤代理、控制字符、双向/零宽格式符都写成 ASCII 转义，输入先截到 limit 个字符。"""
    s = x.decode("utf-8", "surrogateescape") if isinstance(x, bytes) else str(x)
    if len(s) > limit: s = s[:limit] + "…"
    out = []
    for ch in s:
        o = ord(ch)
        if 0xD800 <= o <= 0xDFFF or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp"):
            if o <= 0xFF: out.append(f"\\x{o:02x}")
            elif o <= 0xFFFF: out.append(f"\\u{o:04x}")
            else: out.append(f"\\U{o:08x}")
        else:
            out.append(ch)
    return "".join(out)

def X(p): return os.path.expanduser(str(p or ""))

def under(p, ds):
    """p 是不是某个目录本身或在它下面。ds 里写文件时，文件本身也算。"""
    return any(p == d or p.startswith(d.rstrip(os.sep) + os.sep) for d in ds)

def _i18n():
    """同目录 i18n.py 按路径加载：一个服务进程里可能有几份实例，按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录进 sys.modules 共享，各拿各实例的那一份、同一份只执行一次。"""
    global _I18N
    if wf._I18N is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
        st = os.stat(path)
        key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(wf.real_or_literal(path)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        wf._I18N = m
    return wf._I18N

def cfg_lang(cfg):
    """错误文案用的实例语言。language 本身写错时，安全判断不受影响，只按中文报错。"""
    lang = (cfg or {}).get("language", "zh") if isinstance(cfg, dict) else "zh"
    return lang if lang in ("zh", "en") else "zh"

def tr_cfg(key, cfg=None, **params):
    return wf._i18n().tr(wf.cfg_lang(cfg) if cfg is not None else "zh", key, **params)

def doc_path(d, name, cfg=None):
    """智能体读的说明书按实例语言选（只在这里选）：英文实例先读 d/en/name（英文版的文件名和中文原件相同），没有退回中文原件 d/name；
    中文实例只读 d/name，一个字节不变。只算路径，在不在、读不读由调用方看。"""
    en = os.path.join(d, "en", name)
    return en if wf.cfg_lang(cfg) == "en" and os.path.isfile(en) else os.path.join(d, name)

def forbidden(p, inst, cfg):
    """逐级打开确认过的工作流落在哪里不能用：实例运行态和配置、私密路径、凭据路径、系统目录。返回原因，能用是空串。"""
    ri = os.path.realpath(inst)
    local = [os.path.join(ri, d) for d in ("state", "logs", "inbox")]
    if wf.under(p, local) or p == os.path.realpath(os.path.join(ri, "config.json")): return T('在实例的运行态或配置里')
    if wf.is_private(p, wf.private_rules(cfg)): return T('在配置的私密路径里')
    if wf.credential_hit(p, cfg): return T('在凭据路径里')
    if p == os.sep or wf.under(p, wf.SYSTEM_DIRS): return T('在系统目录里')
    return ""

class TreeForbid:
    """目录制品（SkillHub 来源）的禁区：wfpath 的凭据/私密/系统目录，加实例目录及其上级；家目录本身也不许当制品根。
    判断只认打开后的 fd：每一级都必须拿到真实路径（fd_path：读 /proc/self/fd 并和 inode 核对，拿不到一律拒绝），最后一级按 (st_dev, st_ino) 和真实路径判；
    调用方写什么样拼法都不参与判断。
    路径不存在时另走 missing_why：按规范化后的路径前缀和已打开的最近一级祖先目录的真实身份判，在禁区的先报禁区，不报不存在。"""

    def __init__(self, inst, cfg):
        self.inst, self.cfg = inst, cfg or {}
        self.inner = wf._Forbid(inst, cfg)
        self.ids = dict(self.inner.ids)
        self.zones = dict(self.inner.zones)
        self.root = os.path.realpath(inst)
        self.home = os.path.realpath(os.path.expanduser("~"))
        chain, q = [], self.root
        while q and q != os.sep and q not in chain:
            chain.append(q)
            parent = os.path.dirname(q)
            if parent == q: break
            q = parent
        self.instance_chain = chain
        spots = [(p, "inside or above the instance directory") for p in chain] + [(self.home, "home directory")]
        for p, why in spots:
            try: st = os.stat(p)
            except (OSError, ValueError): continue
            self.ids[(st.st_dev, st.st_ino)] = why
            if p == self.root: self.zones[(st.st_dev, st.st_ino)] = why   # 整个子树都在禁区里的只有实例目录自己；它的上级和家目录只是不许当制品根

    def path_why(self, p):
        q = os.path.normpath(str(p or ""))
        if q in self.instance_chain or wf.under(q, [self.root]): return "inside or above the instance directory"
        if q == self.home: return "home directory"
        return self.inner.path_why(q)

    def zone_path_why(self, canon):
        if wf.under(canon, [self.root]): return "inside or above the instance directory"
        return self.inner.zone_path_why(canon)

    def forbidden_error(self, where, why):
        return wf.WorkflowError(f"directory source {wf.safe_display(where)} is forbidden: {why}")

    def cannot_confirm(self, where, detail):
        return wf.WorkflowError(f"cannot confirm directory source identity at {wf.safe_display(where)}: {detail}")

    def fd_check(self, fd, where, final=True):
        """报错优先级：最后一级先按 (st_dev, st_ino) 查禁区的身份表，判得出在禁区里就先报禁区原因（绑定挂载、大小写别名这类同一个实体换了个名字，
        真实路径看不出来，靠它认）；判不出才要求真实路径（fd_path 里连 inode 一起核对），拿不到就报确认不了身份。
        非最后一级只核对真实路径，不判禁区：家目录、实例目录的上级是逐级打开必经的，路过不算；<实例>/../x 这类先经过实例目录再上去的写法，最后的落点说了算。"""
        try: st = os.fstat(fd)
        except OSError as e: raise self.cannot_confirm(where, e.strerror or type(e).__name__) from None
        if final:
            why = self.ids.get((st.st_dev, st.st_ino), "")
            if why: raise self.forbidden_error(where, why)
        canon = wf.fd_path(fd, where, self)   # 每一级都要拿到真实路径，没有“读不到就当没有”的分支
        if not final: return
        why = self.path_why(canon)
        if why: raise self.forbidden_error(where, why)

class _Forbid:
    """工作流禁区身份判断：只认打开后的 fd。/proc/self/fd 的真实路径查路径规则；(st_dev, st_ino) 查绑定挂载、大小写别名这类同一实体。"""

    def __init__(self, inst, cfg):
        self.inst, self.cfg = inst, cfg or {}
        self.ids, self.zones = {}, {}
        for p, why in self._entries():
            try: st = os.stat(p)
            except (OSError, ValueError): continue
            self.ids[(st.st_dev, st.st_ino)] = why
            if p != os.sep: self.zones[(st.st_dev, st.st_ino)] = why   # 根目录只不许当最终落点，它下面还有能用的目录，不算整个子树都在禁区里

    def _entries(self):
        yield os.sep, T('在系统目录里')
        for p in wf.SYSTEM_DIRS: yield p, T('在系统目录里')
        for raw in (self.cfg or {}).get("credential_paths") or []:
            q = wf.X(raw).rstrip(os.sep)
            if q and os.path.isabs(q): yield os.path.realpath(q), T('在凭据路径里')
        for p in wf.private_rules(self.cfg)[0]: yield p, T('在配置的私密路径里')
        ri = os.path.realpath(self.inst)
        for d in ("state", "logs", "inbox"): yield os.path.join(ri, d), T('在实例的运行态或配置里')
        yield os.path.realpath(os.path.join(ri, "config.json")), T('在实例的运行态或配置里')

    def path_why(self, p):
        return wf.forbidden(p, self.inst, self.cfg)

    def zone_path_why(self, canon):
        return "" if canon == os.sep else self.path_why(canon)

    def forbidden_error(self, where, why):
        return wf.workflow_forbidden(where, why)

    def cannot_confirm(self, where, detail):
        return wf.WorkflowError(T('读不到工作流：{0} 没法确认文件身份（{1}）', wf.safe_display(where), detail))

    def fd_check(self, fd, where, final=True):
        """逐级都查。报错优先级：先按 (st_dev, st_ino) 查禁区的身份表，判得出在禁区里就先报禁区原因；判不出才要求真实路径
        （fd_path 里连 inode 一起核对），拿不到就报确认不了身份；拿到了再按它查路径规则。"""
        try: st = os.fstat(fd)
        except OSError as e: raise self.cannot_confirm(where, e.strerror or type(e).__name__) from None
        why = self.ids.get((st.st_dev, st.st_ino), "")
        if why: raise self.forbidden_error(where, why)
        why = self.path_why(wf.fd_path(fd, where, self))
        if why: raise self.forbidden_error(where, why)

def fd_path(fd, where, fb):
    """按 fd 取它已经打开的对象的真实路径（读 /proc/self/fd），再回头核对这个路径现在指的就是这个句柄的对象。
    拿不到、对象已被删除、路径和句柄对不上，一律抛 WorkflowError（fb.cannot_confirm）：没有“读不到就当没有”的分支。
    /proc 的内容只当线索：进程能把自己的 /proc 换掉，所以要和 fstat 的 (st_dev, st_ino) 对得上才用。"""
    def no(detail): raise fb.cannot_confirm(where, detail)
    try: p = os.readlink(os.path.join("/proc/self/fd", str(int(fd))))
    except (OSError, ValueError) as e: no(f"real path unavailable ({e.strerror or type(e).__name__})")
    p = os.path.normpath(p)
    if not p.startswith(os.sep): no("real path is not absolute")
    try: st_p = os.stat(p)   # 读的过程中被删掉的对象：/proc 给的路径带“ (deleted)”，stat 不到，照样拒；名字里真带这串的活文件能 stat 到并对得上
    except OSError as e: no(f"real path no longer resolves ({e.strerror or type(e).__name__})")
    try: st_fd = os.fstat(fd)
    except OSError as e: no(f"cannot stat the open handle ({e.strerror or type(e).__name__})")
    if not wf.same_node(st_fd, st_p): no("real path and file identity disagree")
    return p

def workflow_forbidden(where, why):
    """禁区错误的统一文案：fd 真实身份判断的各层共用，避免同一句话散成多份。"""
    return wf.WorkflowError(T('工作流路径 {0} {1}，不能用', wf.safe_display(where), why))

def zone_why(fb, fd, where):
    """已经打开的目录 fd 本身是不是整个子树都在禁区里的地方（系统目录、凭据路径、私密路径、实例运行态；SkillHub 另加实例目录自己）。
    先按 (st_dev, st_ino) 查禁区的身份表，再按它的真实路径查；身份和真实路径拿不到一律拒绝。返回原因；不在禁区是空串。"""
    try: st = os.fstat(fd)
    except OSError as e: raise fb.cannot_confirm(where, e.strerror or type(e).__name__) from None
    why = fb.zones.get((st.st_dev, st.st_ino), "")
    if why: return why
    return fb.zone_path_why(wf.fd_path(fd, where, fb))

def missing_why(fb, parentfd, cand, whole, where):
    """某一级打不开是因为不存在：这个落点在不在禁区里。fb 是禁区判官（_Forbid 或 TreeForbid）。
    先按规范化后的路径前缀判整条路径（whole）和打不开的那一级（cand），再看已经打开的最近一级祖先目录（parentfd）的真实身份。
    返回原因；都不在禁区是空串，调用方才报不存在。"""
    for q in (whole, cand):
        if q and (why := fb.path_why(os.path.normpath(q))): return why
    return wf.zone_why(fb, parentfd, where)

def _shown(stack, part=""):
    xs = stack + ([part] if part else [])
    return os.sep + os.sep.join(xs) if xs else os.sep

def _platform_error():
    miss = [n for n in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK") if not hasattr(os, n)]
    if miss: return T('这个平台读不了自定义工作流，原因：没有 ') + T('、').join(miss) + T('，不能安全打开；不会退回不安全读法')
    return ""

def _dirfd_error():
    return wf.WorkflowError(T('这个平台读不了自定义工作流，原因：os.open 不支持 dir_fd，不能逐级安全打开；不会退回不安全读法'))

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
    flags = wf.dir_open_flags() if stat.S_ISDIR(st0.st_mode) else os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    try: fd = os.open(name, flags, dir_fd=parentfd)
    except OSError as e: raise ValueError(f"cannot open {where} safely: {e.strerror or type(e).__name__}") from None
    try:
        st = os.fstat(fd)
        if not wf.same_node(st0, st): raise ValueError(f"source changed while opening: {where}")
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
    if len(data) != st.st_size or (check_change and wf.node_sig(st2) != wf.node_sig(st)): raise ValueError(f"source file changed while reading: {where}")
    return data

def parent_fd(path, create=False):
    """逐级安全打开 path 的父目录。返回（父目录 fd, 最后一段名字）；调用方负责关 fd。"""
    raw = os.fspath(path)
    if "\0" in raw: raise ValueError("path contains NUL")
    p = os.path.normpath(os.path.abspath(raw))
    parent, name = os.path.split(p)
    if not name or name in (".", ".."): raise ValueError(f"path has no final file component: {p}")
    return wf.open_dir_fd(parent or os.sep, create=create), name

def rel_parts(rel):
    """相对路径拆成各级；空段和 . 丢掉，.. 和 NUL 不要（助手只在根下面走，不出去）。"""
    raw = os.fspath(rel)
    if "\0" in raw: raise ValueError("path contains NUL")
    if os.path.isabs(raw): raise ValueError("path must be relative to its root: " + raw)
    parts = [x for x in raw.replace(os.sep, "/").split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts): raise ValueError("path must stay below its root: " + raw)
    return parts

def _lstat_at(fd, name):
    """fd 下这一项的 lstat；没有这一项返回 None（存在性看目录清单，stat 自己出错照常抛）。"""
    if name not in os.listdir(fd): return None
    return os.stat(name, dir_fd=fd, follow_symlinks=False)

def _mkdir_if_absent(fd, name, mode):
    """fd 下建一级目录；已经有了（别人刚建出来）就接着用它，返回 False 的只有建完又看不见的。"""
    try: os.mkdir(name, mode, dir_fd=fd)
    except FileExistsError: return os.path.isdir(name, dir_fd=fd) and not os.path.islink(name, dir_fd=fd)
    return True

def _open_refused(fd, name, shown, e):
    """逐级打开时 os.open 报错：按这一项现在的样子说清是软链还是不是目录（都不是就把系统的原因原样带上）。"""
    try: st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError: return wf.WriteRefused("missing", shown, e.strerror or type(e).__name__)
    if stat.S_ISLNK(st.st_mode): return wf.WriteRefused("symlink", shown, os.readlink(name, dir_fd=fd))
    return wf.WriteRefused("notdir" if not stat.S_ISDIR(st.st_mode) or e.errno == errno.ENOTDIR else "missing", shown, e.strerror or type(e).__name__)

def parent_rel(root_fd, rel, create=False):
    """root_fd 下 rel 的父目录逐级打开。返回（父目录 fd, 最后一段名字, 这个文件的展示路径）；调用方负责关 fd。"""
    parts = wf.rel_parts(rel)
    if not parts: raise ValueError("path has no final component")
    fd, _ = wf.open_rel(root_fd, "/".join(parts[:-1]), create=create)
    try: return fd, parts[-1], "/".join(parts)
    except BaseException: os.close(fd); raise

def check_target(pfd, name, where):
    """要改写或改权限的现有文件：软链、硬链接（st_nlink > 1，别的名字可能在实例外）、目录/管道/设备都拒。返回它的 stat；不存在返回 None。"""
    st = wf._lstat_at(pfd, name)
    if st is None: return None
    if stat.S_ISLNK(st.st_mode): raise wf.WriteRefused("symlink", where, os.readlink(name, dir_fd=pfd))
    if not stat.S_ISREG(st.st_mode): raise wf.WriteRefused("notfile", where)
    if st.st_nlink != 1: raise wf.WriteRefused("hardlink", where, f"st_nlink={st.st_nlink}")
    return st

def _fchmod_in(pfd, name, shown, mode):
    """在已经逐级确认过的父目录里改一个文件的权限：O_NOFOLLOW 打开，在句柄上 fchmod。软链、硬链接（会连实例外同一个 inode 一起改）、非普通文件都拒。"""
    wf.check_target(pfd, name, shown)
    fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0), dir_fd=pfd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode): raise wf.WriteRefused("notfile", shown)
        if st.st_nlink != 1: raise wf.WriteRefused("hardlink", shown, f"st_nlink={st.st_nlink}")
        os.fchmod(fd, mode)
    finally: os.close(fd)

def fchmod_at(root_fd, rel, mode):
    """改 root_fd 下一个现有普通文件的权限：逐级打开父目录，O_NOFOLLOW 打开文件，在句柄上 fchmod；不跟着任何软链走。"""
    pfd, name, shown = wf.parent_rel(root_fd, rel)
    try: return wf._fchmod_in(pfd, name, shown, mode)
    finally: os.close(pfd)

def fchmod_under(root, path, mode):
    """fchmod_at 的绝对路径写法：path 在 root 下面时从 root 的句柄逐级打开，否则从 / 逐级打开。"""
    path, root = os.path.abspath(os.fspath(path)), os.path.abspath(os.fspath(root))
    if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
        rfd = wf.root_fd_of(root)
        try: return wf.fchmod_at(rfd, os.path.relpath(path, root), mode)
        finally: os.close(rfd)
    pfd, name = wf.parent_fd(path)
    try: return wf._fchmod_in(pfd, name, path, mode)
    finally: os.close(pfd)

def mkdir_at(root_fd, rel, mode=0o755):
    """root_fd 下逐级建目录：已有的必须是目录、不是软链。返回展示路径。"""
    fd, shown = wf.open_rel(root_fd, rel, create=True, mode=mode)
    os.close(fd); return shown

def write_atomic_under(root, path, text, mode=None):
    """write_atomic_at 的绝对路径写法：path 在 root 下面时从 root 的句柄逐级打开（root 自己可能是经软链写到的，不算），否则从 / 逐级打开。"""
    path, root = os.path.abspath(os.fspath(path)), os.path.abspath(os.fspath(root))
    if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
        wf._state_check(path, text)
        rfd = wf.root_fd_of(root)
        try: return wf.write_atomic_at(rfd, os.path.relpath(path, root), text, mode=mode, create_parent=True, _checked=True)
        finally: os.close(rfd)
    return wf.write_atomic(path, text, create_parent=True, mode=mode)

def open_secure_path(raw, inst, cfg, missing, final_dir, forbid=None, workflow_style=False):
    """工作流/SkillHub 入口的唯一判法：从根目录逐级安全打开，用打开后的 fd 真实身份判禁区；哪一级不存在，按规范化后的路径前缀和最近一级已打开祖先的真实身份判。
    相对路径按实例目录拼；调用方传绝对路径时原样用。返回（最后一级句柄, 逐级确认过的路径, 禁区判官）。"""
    fb = forbid or wf._Forbid(inst, cfg or {})
    p = wf._absolute(str(raw or ""), inst)
    if not p: raise wf.WorkflowError(missing)
    fd, shown = wf._open_secure(p, final_dir, missing, fb)
    return fd, shown, fb

def open_secure_dir(raw, inst, cfg, missing, forbid=None):
    """目录制品入口：open_secure_path 的 final_dir=True 形式。"""
    return wf.open_secure_path(raw, inst, cfg, missing, True, forbid)

def _open_secure(path, final_dir, missing, forbid=None):
    """从根目录起逐级 open，每一级都 O_NOFOLLOW；每一级句柄再按文件身份查禁区。返回（句柄, 逐级确认过的路径）。调用方负责关句柄。
    哪一级不存在：在禁区的先报禁区原因，只有不在禁区的才报不存在。"""
    if bad_platform := wf._platform_error(): raise wf.WorkflowError(bad_platform)
    flags0 = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    try: fd = os.open(os.sep, flags0 | os.O_DIRECTORY)
    except OSError as e: raise wf.WorkflowError(T('读不到工作流：根目录打不开（{0}）', e.strerror or type(e).__name__)) from None
    stack, parts = [], path.split(os.sep)[1:]
    parts = [x for x in parts if x not in ("", ".")]
    whole = os.path.normpath(wf._shown(parts))   # 整条路径的规范写法。从清过的各级拼，不直接 normpath 原写法：那样开头的双斜杠会留着，前缀规则认不出 //etc/… 这类拼法
    try:
        if not parts and forbid: forbid.fd_check(fd, os.sep, final=True)
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            flags = flags0 | os.O_NOFOLLOW
            if not last or final_dir: flags |= os.O_DIRECTORY
            else: flags |= os.O_NONBLOCK   # FIFO 打开不挂住；普通文件不受影响，fstat 后非普通文件立即拒绝
            nxt = wf._open_one(fd, part, flags, stack, missing, forbid, whole)
            newstack = (stack[:-1] if stack else []) if part == ".." else stack + [part]
            try:
                if forbid: forbid.fd_check(nxt, wf._shown(newstack), final=last)
            except Exception:
                os.close(nxt); raise
            os.close(fd); fd = nxt; stack = newstack
        return fd, wf._shown(stack)
    except Exception as e:
        os.close(fd)
        if isinstance(e, wf.WorkflowError) and e.code == "symlink":   # 机器原因码：翻译后的文字不当机器值用
            try: rp = os.path.realpath(path)
            except (OSError, ValueError): rp = ""
            if rp: raise wf.WorkflowError(str(e) + T('。这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：{0}', rp), code="symlink-advised") from None
        raise

class SecureWorkflow:
    """一次安全读取的结果：body 来自 fd；setting_path/content_path 是逐级打开确认过的路径，不做 realpath。"""

    def __init__(self, body, setting_path, content_path):
        self.body, self.setting_path, self.content_path = body, setting_path, content_path

def read_secure(v, inst, cfg=None):
    """读取一个自定义工作流。任何一级软链接、硬链接、禁区、非普通文件、超大或读不了都抛 WorkflowError；非字符串形状抛 ShapeError。"""
    text = wf.workflow_text(v)
    if "\0" in text: raise wf.WorkflowError(T('这个平台读不了自定义工作流，原因：路径里有 NUL 字节；不会退回不安全读法'))
    raw = wf._absolute(text, inst)
    if not raw: raise wf.WorkflowError(T('读不到工作流：没写路径'))
    fb = wf._Forbid(inst, cfg or {})
    missing = T('读不到工作流：路径 {0} 不存在', raw)
    is_md = raw.rstrip(os.sep).endswith(".md")
    try:
        fd, setting_path, fb = wf.open_secure_path(raw, inst, cfg or {}, missing, not is_md, fb, workflow_style=True)
    except wf.WorkflowError as e:
        if is_md or getattr(e, "code", "") != "notdir": raise   # 机器原因码：非目录才退回按目录再试
        fd, setting_path, fb = wf.open_secure_path(raw, inst, cfg or {}, missing, False, fb, workflow_style=True)
    try:
        if is_md:
            content_path = setting_path
        else:
            if not stat.S_ISDIR(os.fstat(fd).st_mode): raise wf.WorkflowError(T('读不到工作流：{0} 不是工作流目录或 .md 文件', setting_path))
            missing_skill = T('读不到工作流：工作流文件 {0} 不存在', os.path.join(setting_path, 'SKILL.md'))
            nxt = wf._open_one(fd, "SKILL.md", os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | os.O_NOFOLLOW | os.O_NONBLOCK, setting_path.split(os.sep)[1:], missing_skill, None)
            content_path = os.path.join(setting_path, "SKILL.md")
            try: fb.fd_check(nxt, content_path)
            except Exception:
                os.close(nxt); raise
            os.close(fd); fd = nxt
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode): raise wf.WorkflowError(T('读不到工作流：{0} 不是文件', content_path))
        if st.st_nlink != 1: raise wf.WorkflowError(T('读不到工作流：{0} 有硬链接（st_nlink={1}），不能用：同一内容可能有别的入口', content_path, st.st_nlink))
        if st.st_size > wf.MAX_BYTES: raise wf.WorkflowError(T('读不到工作流：{0} 超过 {1}KB', content_path, wf.MAX_BYTES // 1024))
        data = b""
        while len(data) <= wf.MAX_BYTES:
            try: chunk = os.read(fd, wf.MAX_BYTES + 1 - len(data))
            except OSError as e: raise wf.WorkflowError(T('读不到工作流：工作流文件 {0} 读不了（{1}）', content_path, e.strerror or type(e).__name__)) from None
            if not chunk: break
            data += chunk
        if len(data) > wf.MAX_BYTES: raise wf.WorkflowError(T('读不到工作流：{0} 超过 {1}KB', content_path, wf.MAX_BYTES // 1024))
        try: body = data.decode("utf-8")
        except UnicodeDecodeError: raise wf.WorkflowError(T('读不到工作流：工作流文件 {0} 读不了（UnicodeDecodeError）', content_path)) from None
        return wf.SecureWorkflow(body, setting_path, content_path)
    finally:
        os.close(fd)

def read_body(v, inst, cfg=None):
    """全仓库唯一的工作流正文入口：原始配置值 + 实例目录 → 正文；不能用时抛 WorkflowError。"""
    return wf.read_secure(v, inst, cfg).body

def module_dir(file):
    """已安装模块自己的真实目录：只用来找随代码一起装的内置工作流，不用于用户配置的路径。"""
    return os.path.dirname(os.path.realpath(file))

def validate_detail(v, inst, cfg):
    """保存和安装时的同源校验。返回（逐级确认过的设置路径，错误文字，机器原因码）；错误为空就是能用。"""
    try: return wf.read_secure(v, inst, cfg).setting_path, "", ""
    except wf.ShapeError as e: return "", str(e), "shape"
    except (wf.WorkflowError, ValueError) as e: return os.path.normpath(wf._absolute(v, inst)), str(e), getattr(e, "code", "")

def validate(v, inst, cfg):
    """保存和安装时的同源校验。返回（逐级确认过的设置路径，错误文字）；错误为空就是能用。"""
    p, err, _code = wf.validate_detail(v, inst, cfg)
    return p, err
