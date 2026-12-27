"""工作流正文的唯一读取入口，以及私密路径的判断、行末 heredoc 正文的判法。

Input:  实例目录、config.json 的 private.paths 和 credential_paths、正则驱动的护栏配置、工作流设置里写的原始值
Output: 私密路径规则和配置正则校验结果；工作流正文和逐级打开确认过的路径，或不能用的原因；按实例语言选出的说明书路径 doc_path（英文版在各目录的 en/ 下）；dir_fd 安全打开、原子写和安全删除助手；chat_write_allowed（对话轮结构化写只许工作树 _tmp/ 的判法）
Pos:    members.py、team.py、tasks_box.py、tasks_run.py、scripts/scaffold.py、hooks/private_guard.py、skillhub.py、pack.py 共用；后一组 dir_fd 助手也给 Hub/state/exclude/链接的安全写入用。
        cut_heredocs 是各护栏判 Bash 命令行时剥 heredoc 正文的唯一一份判法：hooks/ 经 hook_failclosed.heredoc_free 用，agents.py 的 agy 配置目录护栏也用
        发往公开仓库的文字里有没有实例的私人信息只有一份判法（post_private_hits）：hooks/git_guard.py 和 tasks_finish.create_mr 共用
        工作流正文只能经 read_body/read_secure 读：逐级 os.open 且不跟软链接，正文和校验用同一个文件句柄
        判断包括软链接/硬链接和私密/凭据/系统目录；Claude 后台子任务输出/工具结果归属同一会话工作目录的判定也在这里（结构化读和 Bash 共用）；dir_fd 助手是逐级确认父目录的打开、原子写和安全删除
        本文件是门面：保留凭据/可读清单、W/T 原语和安全写删助手；实现拆在 8 个 wfpath_*.py 部件，按 __all__ 绑回，别处照旧用 wfpath.名字
"""

import errno, functools, importlib.util, json, os, re, secrets, shlex, stat, sys, types, unicodedata, uuid

# 凭据类目录/文件的唯一一份清单（secfix E）：home 下的名字，不带 ~/，可以带一级子目录（.config/gcloud）。tasks.CRED、grants.NEVER_HOME、
# 各护栏的私密路径判定都从这份取；加新的只改这里。平台自己的凭据路径（credential_paths 配置）在这份之外另加。
# 云厂商的目录也在内（主人 2026-12-14 定）；名字按大小写不敏感比（家目录在不分大小写的文件系统上时，~/.SSH 就是 ~/.ssh）。
CREDENTIAL_HOME_NAMES = (".claude", ".claude.json", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                         ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                         ".azure", ".aliyun", ".tccli", ".huaweicloud", ".google", ".boto", ".config/gcloud", ".oci", ".terraform.d",
                         ".gemini", ".local/share/devin", ".codex", ".pi")

# ~/.claude 里只有这几处是给智能体读的说明（技能、命令、子智能体、插件带的说明、总则），不是凭据：读放行，写照旧算凭据目录。
# 登录态、设置、会话记录、历史都不在内；加新的只改这里，钩子里的兜底跟着改（测试卡着）。
CLAUDE_READABLE = ("skills", "commands", "agents", "plugins/cache", "plugins/marketplaces", "claude.md")

# ~/.gemini 下只读放行的技能/说明：GEMINI.md 只认这个文件本身，目录项只认下面这些根的子树。登录凭据、
# antigravity-cli/antigravity-oauth-token、antigravity-cli/brain（agents.py 的 _agy_own_spill 另放当前会话 steps）都不在内。
GEMINI_READABLE = ("GEMINI.md", "skills", "antigravity-cli/skills", "antigravity-cli/builtin")

@functools.lru_cache(maxsize=32)
def _claude_hook_project_cached(home, transcript, sid, cwd):
    """同一个钩子进程里会话归属只认一次：长命令逐个路径判定时不为每个路径反复 realpath/isdir 同一份 transcript。"""
    if transcript:
        return _claude_transcript_project(transcript, home)
    if not sid or not cwd or sid in (".", "..") or os.sep in sid or "\0" in sid: return ""
    project = os.path.join(_claude_projects_root(home), claude_project_slug(cwd))
    session = os.path.join(project, sid)
    if real_or_literal(session) != os.path.normpath(session) or not os.path.isdir(session): return ""
    return project

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

MAX_BYTES = 256 * 1024   # 工作流正文最多读多少；超过按不能用处理

# 程序运行要读的公共系统文件（不是用户资料）：shell 边界钩子和白名单沙箱只用这一份。
RUNTIME_PUBLIC = ("/bin/sh", "/bin/bash", "/etc/hosts", "/etc/resolv.conf", "/etc/nsswitch.conf", "/etc/localtime", "/etc/ssl/certs", "/etc/ca-certificates")

class WorkflowError(Exception):
    """自定义工作流不能用。str(e) 是给主人看的原因。code 是机器原因码：判断走它，不认翻译后的文字。"""

    def __init__(self, msg, code=""):
        super().__init__(msg)
        self.code = code

class ShapeError(ValueError):
    """projects.json 或配置里的 workflow 不是字符串/null。"""

_I18N = None

def _rx_compile(key, pat, lang="zh"):
    """编译配置里的正则；写错抛带改法的 ValueError，任何地方都不悄悄跳过。"""
    try: return re.compile(pat)
    except Exception as e:
        raise ValueError(tr_cfg("cfgregex.compile", {"language": lang}, cfgkey=regex_problem_key({"key": key}, lang), error=e)) from None

def regex_problems(cfg):
    """config.json 里由正则驱动的护栏配置，逐项编译检查。返回结构化问题；空列表是没有写错的。
    这里只认会决定安全边界的几项：private.paths、command_guard[].match、devices[].match、irreversible。
    feature/effect 是稳定机器键，给人看的文字统一在 regex_problem_lines 里按实例语言生成。"""
    out = []

    def add(key, pat, err, feature, effect):
        out.append({"key": key, "pattern": safe_display(pat, 120), "error": str(err), "feature": feature, "effect": effect})

    def check(key, pat, feature, effect):
        try: re.compile(str(pat))
        except Exception as e: add(key, pat, e, feature, effect)

    def shape(key, shape_key, feature, effect):
        out.append({"key": key, "pattern": "", "shape": shape_key, "error": shape_key, "feature": feature, "effect": effect})

    missing = object()
    priv = (cfg or {}).get("private", {}) if isinstance(cfg, dict) else {}
    pv = [] if not isinstance(priv, dict) or "paths" not in priv else priv.get("paths", [])
    if not isinstance(priv, dict) or not isinstance(pv, list): shape("private.paths", "string_list", "private_paths", "private_closed")
    else:
        for i, pat in enumerate(pv, 1):
            key = f"private.paths[{i}]"
            if not isinstance(pat, str): shape(key, "string", "private_paths", "private_closed")
            else: check(key, X(pat), "private_paths", "private_closed")
    cg = (cfg or {}).get("command_guard", missing) if isinstance(cfg, dict) else missing
    cg = [] if cg is missing else cg
    if not isinstance(cg, list): shape("command_guard", "rule_list", "command_guard", "command_closed")
    else:
        for i, row in enumerate(cg, 1):
            key = f"command_guard[{i}]"
            if not isinstance(row, dict) or not isinstance(row.get("match"), str): shape(key, "command_rule", "command_guard", "command_closed")
            else: check(key + ".match", row.get("match") or "(?!)", "command_guard", "command_closed")
    ds = (cfg or {}).get("devices", missing) if isinstance(cfg, dict) else missing
    ds = [] if ds is missing else ds
    if not isinstance(ds, list): shape("devices", "device_list", "devices", "devices_closed")
    else:
        for i, row in enumerate(ds, 1):
            key = f"devices[{i}]"
            if not isinstance(row, dict) or not isinstance(row.get("match"), str): shape(key, "device_rule", "devices", "devices_closed")
            else: check(key + ".match", row.get("match"), "devices", "devices_closed")
    irr = (cfg or {}).get("irreversible", missing) if isinstance(cfg, dict) else missing
    irr = [] if irr is missing else irr
    if not isinstance(irr, list): shape("irreversible", "regex_list", "irreversible", "irreversible_closed")
    else:
        for i, pat in enumerate(irr, 1):
            key = f"irreversible[{i}]"
            if not isinstance(pat, str): shape(key, "regex_string", "irreversible", "irreversible_closed")
            else: check(key, pat, "irreversible", "irreversible_closed")
    return out

def regex_problem_key(p, lang="zh"):
    """结构化问题的配置键，按界面语言写成主人看得懂的第几条。"""
    key = str(p.get("key") or "")
    m = re.fullmatch(r"(private\.paths|command_guard|devices|irreversible)\[(\d+)\](\.match)?", key)
    if not m: return key
    names = {"private.paths": "private.paths", "command_guard": "command_guard", "devices": "devices", "irreversible": "irreversible"}
    base = names[m.group(1)]
    return _i18n().tr(lang, "cfgregex.key_entry", base=base, index=m.group(2)) + (" match" if m.group(3) else "")

def regex_problem_error(p, lang="zh"):
    """形状错误按语言解释；编译错误保留 Python 的原始错误文字（正则细节不改写）。"""
    shape = str(p.get("shape") or "")
    if shape: return _i18n().tr(lang, "cfgregex.shape." + shape)
    return str(p.get("error") or "")

def regex_problem_line(p, lang="zh"):
    """一条配置正则错误的用户可见写法，带影响和改法。"""
    return _i18n().tr(lang, "cfgregex.line", cfgkey=regex_problem_key(p, lang), error=regex_problem_error(p, lang),
                      feature=_i18n().tr(lang, "cfgregex.feature." + str(p.get("feature") or "")),
                      effect=_i18n().tr(lang, "cfgregex.effect." + str(p.get("effect") or "")))

def regex_problem_fix(p, lang="zh"):
    """给 scaffold 的短改法，不重复写配置键。"""
    return _i18n().tr(lang, "cfgregex.fix", error=regex_problem_error(p, lang))

def regex_problem_lines(cfg, lang=None):
    """配置正则错误的用户可见写法，一条一行，带改法。"""
    lang = cfg_lang(cfg) if lang is None else lang
    return [regex_problem_line(p, lang) for p in regex_problems(cfg)]

def config_read_line(error, lang="zh"):
    """config.json 本身读不了时，钩子失败关闭的统一说法。"""
    return _i18n().tr(lang, "config.read_failed", error=safe_display(error, 160))

def workflow_text(v):
    """workflow 配置值的唯一形状归一：缺失/null 是空串；只接受字符串。其余都按形状不对。"""
    if v is None: return ""
    if isinstance(v, str): return v.strip()
    raise ShapeError(T('workflow 只能写字符串或 null，现在是 {0}', type(v).__name__))

def projects_error(projects, cfg=None):
    """projects.json 的 workflow 和仓库清单形状问题；没有问题是空串。损坏以外的形状不对也按失败关闭处理。
    repos 是 5.6 的多仓库读侧形状；不写时就是 5.5 的 repo 单仓库旧形状。repo 只是旧读者兼容镜像：
    有 repos 时新版本以 repos 为准。仓库重复出现不再失败关闭（5.6 起）：赢法在 members 的归属解析，冲突上报不静默。"""
    if not isinstance(projects, dict): return T('最外层不是对象')
    for name, e in projects.items():
        if not isinstance(e, dict): return T('项目 {0} 不是对象', name)
        if "workflow" in e:
            try: workflow_text(e.get("workflow"))
            except ShapeError as x: return T('项目 {0} 的 {1}', name, x)
        if "repo" in e and not isinstance(e.get("repo"), str):
            return tr_cfg("projects.shape.repo", cfg, project=name)
        rs = e.get("repos")
        if rs is not None:
            if not isinstance(rs, list) or not rs or any(not isinstance(x, str) or not x.strip() for x in rs):
                return tr_cfg("projects.shape.repos", cfg, project=name)
        al = e.get("aliases")
        if al is not None and (not isinstance(al, list) or any(not isinstance(x, str) or not x.strip() for x in al)):
            return tr_cfg("projects.shape.aliases", cfg, project=name)
    return ""   # 仓库重复出现不失败关闭：归属解析按“写了 repos 的赢、都写了排前面的赢”，冲突在日志和 /status 报一行（members.projects_conflicts）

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
    return T('这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：{0}', rp) if rp else ""

def project_set_command(project, path):
    """给主人看的完整 project set 命令。"""
    return "tasks.py project --do set --project " + shlex.quote(str(project)) + " --workflow " + shlex.quote(str(path))

SYSTEM_DIRS = tuple(os.path.realpath(p) for p in ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/run", "/sbin", "/sys", "/usr", "/var", "/System") if os.path.lexists(p))

def dir_open_flags():
    """打开目录的安全旗标：只打开目录本身，最后一级也不跟软链接。"""
    return os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)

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

def open_file_fd(path, flags, mode=0o666, create_parent=False):
    """在逐级确认过的父目录里 openat 一个文件。调用方负责关返回的 fd。"""
    pfd, name = parent_fd(path, create=create_parent)
    try: return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), mode, dir_fd=pfd)
    finally: os.close(pfd)

_FSIO = None

def _fsio():
    """同目录的 fsio.py，按路径加载（这里不 import 它）；每次写都重新执行一遍太贵，加载过一次放着。"""
    global _FSIO
    if _FSIO is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsio.py")
        st = os.stat(p)
        key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _FSIO = m
    return _FSIO

def write_atomic(path, text, create_parent=False, mode=None):
    """在确认过的父目录里写随机临时文件并 renameat 落位；父路径任何一级软链接都拒绝。
    state/ 下的 json、jsonl 落盘前先过 fsio.check_state（成员引用字段的核对，和 fsio.write 是同一个）。
    现有文件是软链、硬链接（st_nlink > 1）或非普通文件也拒（check_target）；mode 为 None 的新文件按 umask，和 open 一样。"""
    _state_check(path, text)
    try: pfd, name = parent_fd(path, create=create_parent)
    except ValueError as e: raise WriteRefused("symlink" if "symlink" in str(e) else "missing", str(path), str(e)) from None
    token = f".{name}.{os.getpid()}.{secrets.token_hex(8)}.tmp"
    data = text if isinstance(text, bytes) else str(text).encode("utf-8")
    try:
        check_target(pfd, name, str(path))
        fd = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), 0o666, dir_fd=pfd)
        try:
            if mode is not None: os.fchmod(fd, mode)
            off = 0
            while off < len(data): off += os.write(fd, data[off:])
            check_target(pfd, name, str(path))
            os.rename(token, name, src_dir_fd=pfd, dst_dir_fd=pfd)
        finally: os.close(fd)
    except Exception:
        try: os.unlink(token, dir_fd=pfd)
        except OSError: pass
        raise
    finally:
        os.close(pfd)

class WriteRefused(ValueError):
    """逐级写入助手拒绝了一次写入或改权限。kind：symlink（某一级是软链，where 是那一级、detail 是它指向哪里）、hardlink（现有文件有硬链接，
    detail 是 st_nlink）、notfile（那一级不是普通文件）、notdir（该是目录的那一级不是目录）、missing（父目录不存在且没让建）。
    给人看的文字由调用方按 kind 翻译，这里只有机器可读的原因。"""

    def __init__(self, kind, where, detail=""):
        super().__init__(f"{kind}: {where}" + (f" ({detail})" if detail else ""))
        self.kind, self.where, self.detail = kind, where, detail

def open_rel(root_fd, rel, create=False, mode=0o755):
    """从已经打开的 root_fd（实例根这类已经确认过的目录）逐级打开一个相对路径，返回（最后一级目录的 fd, 逐级的展示路径）。
    任何一级是软链都拒（WriteRefused("symlink")，说清是哪一级、指向哪里）；该是目录的一级不是目录也拒；create=True 时缺一级建一级。"""
    flags = dir_open_flags()
    fd, stack = os.dup(root_fd), []
    try:
        for part in rel_parts(rel):
            shown = "/".join(stack + [part])
            st = _lstat_at(fd, part)
            if st is None:
                if not create: raise WriteRefused("missing", shown)
                if not _mkdir_if_absent(fd, part, mode): raise WriteRefused("missing", shown)   # 建了却看不见（刚被删掉）：按不存在报
                st = _lstat_at(fd, part)
            if st is not None and stat.S_ISLNK(st.st_mode): raise WriteRefused("symlink", shown, os.readlink(part, dir_fd=fd))
            if st is not None and not stat.S_ISDIR(st.st_mode): raise WriteRefused("notdir", shown)
            try: nxt = os.open(part, flags, dir_fd=fd)
            except OSError as e:
                raise _open_refused(fd, part, shown, e) from None
            os.close(fd); fd = nxt; stack.append(part)
        return fd, "/".join(stack)
    except BaseException:
        os.close(fd); raise

def _state_check(path, text):
    """state/ 下的 json、jsonl 落盘前先过 fsio.check_state（成员引用字段的核对，和 fsio.write 是同一个）。"""
    if "/state/" in str(path).replace(os.sep, "/") and str(path).endswith((".json", ".jsonl")):
        _fsio().check_state(path, text if isinstance(text, (str, bytes)) else str(text))

def write_atomic_at(root_fd, rel, text, mode=None, create_parent=False, _checked=False):
    """在从 root_fd 逐级确认过的父目录里写随机临时文件并 renameat 落位；父路径任何一级软链都拒（WriteRefused，盘上不变）。
    现有文件是软链、硬链接或非普通文件也拒；mode 为 None 时沿用原文件的权限，原来没有就按 umask。
    state/ 下的 json、jsonl 落盘前先过 fsio.check_state（和 fsio.write 是同一个；按绝对路径核，write_atomic_under 已经核过的传 _checked）。"""
    if not _checked: _state_check(rel, text)
    data = text if isinstance(text, bytes) else str(text).encode("utf-8")
    pfd, name, shown = parent_rel(root_fd, rel, create=create_parent)
    token, made = f".{name}.{os.getpid()}.{secrets.token_hex(8)}.tmp", False
    try:
        st = check_target(pfd, name, shown)   # 现有文件是软链、硬链接：到这里就拒，临时文件还没建
        want = stat.S_IMODE(st.st_mode) if (mode is None and st is not None) else mode
        fd = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0), 0o666, dir_fd=pfd)
        made = True
        try:
            if want is not None: os.fchmod(fd, want)
            off = 0
            while off < len(data): off += os.write(fd, data[off:])
            check_target(pfd, name, shown)   # 写的过程中目标被换成软链或硬链接也不换上去
            os.rename(token, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            made = False
        finally: os.close(fd)
    except BaseException:
        if made: os.unlink(token, dir_fd=pfd)   # 清不掉就带着它的原因报出去：临时文件留在盘上比吞掉错误好认
        raise
    finally: os.close(pfd)

def root_fd_of(path):
    """一个绝对目录的句柄，当逐级助手的根（实例根、暂存目录的持有目录）。只打开它自己，不跟最后一级的软链。"""
    return os.open(os.path.abspath(os.fspath(path)), dir_open_flags())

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
            fst = os.fstat(fd)
            if (fst.st_mode & 0o700) != 0o700 and (fst.st_uid == os.geteuid() or os.geteuid() == 0):
                os.fchmod(fd, stat.S_IMODE(fst.st_mode) | 0o700)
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

def _open_one(fd, part, flags, stack, missing, forbid=None, whole=""):
    """在 fd 下打开一级。软链接一律拒绝；因为不存在打不开时先交禁区判官（missing_why），在禁区的报禁区原因，不在禁区的才报 missing。"""
    try: return os.open(part, flags, dir_fd=fd)
    except NotImplementedError: raise _dirfd_error() from None
    except OSError as e:
        where = _shown(stack, part)
        is_link = False
        try: is_link = stat.S_ISLNK(os.lstat(part, dir_fd=fd).st_mode)
        except (OSError, NotImplementedError): pass
        if e.errno == errno.ELOOP or is_link: raise WorkflowError(T('工作流路径经过软链接 {0}，不能用：软链接的落点可能换成私密或系统文件', where), code="symlink") from None
        if e.errno in (errno.ENOENT, errno.ENOTDIR):
            if forbid and (why := missing_why(forbid, fd, where, whole, where)): raise forbid.forbidden_error(whole or where, why) from None
            if e.errno == errno.ENOTDIR: raise WorkflowError(T('读不到工作流：{0} 的上一级不是目录', where), code="notdir") from None
            raise WorkflowError(missing) from None
        raise WorkflowError(T('读不到工作流：{0} 打不开（{1}）', where, e.strerror or type(e).__name__)) from None

# heredoc：<<EOF、<<-EOF、<<'EOF'、<<"EOF"。结束标记是不加引号或整体引号包住的一个词
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")

# 拿标准输入当程序跑的命令：它们的 heredoc 正文本身就是命令，不剥。shell、eval、xargs、parallel、ssh 出现在哪个词的位置都算
# （套在 env、timeout、find -exec 后面的、当参数给别的程序的都认不出标准输入最后给了谁，按会跑算：devcli sh、sudo -u bob bash、find -exec sh -c …）；
# 解释器只在没带脚本时算（python3 -、python3 -c …、node …：后面没有别的词，或者脚本的位置上写的是选项），带了脚本（python3 tasks.py …）时正文是交给脚本的数据
# 可递归解包的 shell 名称唯一清单：各护栏（wfpath 的写入扫描、scope_guard、wecom_guard、git_guard）都按这一份认；
# busybox 剥离后带出的 ash/sh 也在这里。未知 shell 带 -c 时调用方按保守解包或失败关闭处理。
SHELL_NAMES = frozenset(("sh", "bash", "dash", "ash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish", "rbash"))

_STDIN_SHELL = SHELL_NAMES | frozenset(("busybox", "eval", "xargs", "parallel", "ssh", "source"))

_STDIN_INTERP = re.compile(r"^(?:python[\d.]*|perl|ruby|node|php|lua|deno|bun|tclsh|wish|osascript|Rscript|awk|gawk|mawk|sed|make)$")

# 正文能当文字的只有这几种“收文字”的命令（白名单；不按“会跑标准输入的程序”列黑名单：$SH、别名、没列到的解释器都照判）：
# 本实例 tasks.py 的通道命令（交回、进展、留言）、git commit -F -（提交说明）、cat > 文件 / cat >> 文件 / tee 文件（写进文件，后面不接管道）。
_SEP = re.compile(r"\|\||&&|;|\|(?!\|)|(?<![>&])&(?!>)|[()]")   # >&1、&> 里的 & 是重定向，不是分隔符

_GIT_MSG = re.compile(r"git(?:[ \t]+-C[ \t]+\S+)?[ \t]+commit(?:[ \t]+-[-\w=]+)*[ \t]+-F[ \t]*-(?:[ \t]+-[-\w=]+)*")

_FILE_SINK = re.compile(r"cat[ \t]*>>?[ \t]*[^\s<>|&;$`]+|tee(?:[ \t]+-a)?(?:[ \t]+[^\s<>|&;$`-][^\s<>|&;$`]*)+")

# 间接执行（护栏统一失败关闭）：受保护工具名出现时，命令里只要有这几种结构之一就走不动了。
# 1) 可执行段的命令头是 $X/`…`/$(…) 这类展开（剥掉前置 KEY=VAL 和 env/sudo/xargs/stdbuf/busybox 等包装后）；
# 2) 定义了 shell 函数（name(){ / function name）同时整条命令提到受保护工具名；
# 3) 管道下游是不带 -c、从标准输入读脚本的 shell，上游段里出现受保护工具名；
# 4) 进程替换 `<(…)` 直接交给 shell / source / .（点命令）当脚本跑（解包后的命令头是它们）；
# 5) 执行 xargs（管道下游，或单段 xargs 经 <<< / < / -a/--arg-file 喂输入）按所执行目标语义分层判定：
#    A 动态命令头（含替换串或 $/`/__YBCMDSUB__）一律命中；B 壳解释器从 stdin 读脚本，或 -c 脚本/位置参数里带入替换串一律命中，
#    带 -c 的静态脚本不判动态命中、交上层照常递归扫描；C 直接运行受保护工具一律命中；D 常规非壳非受保护工具放行。
#    不再要求整条命令文本出现连续受保护词根（拆词根拼装也能认）。
# 判法只有这一份：wecom_guard、git_guard、lark_identity 三家都经 indirect_shell 调；
# mode="all" 判全部结构，"head" 只判变量命令头和 xargs（用于工具词根 + 动态命令头收口），"proc" 只判进程替换（用于词根 + 进程替换收口）；xargs 各模式都判。
_IND_OPS = ("<<<", "<<-", "&>>", "||", "|&", "&&", "<<", ">>", ">&", "<&", "<>", ">|", "&>", ";", "\n", "|", "&", "(", ")", "{", "}", "<", ">")

_IND_REDIRS = frozenset(("<<<", "<<-", "<<", "&>>", "&>", ">>", ">", "<", ">&", "<&", "<>", ">|"))

_IND_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

_IND_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_IND_CTRL = frozenset((";", "\n", "&", "&&", "||", "(", ")", "{", "}"))

_IND_XARGS_VALUE = frozenset(("-I", "-L", "-n", "-P", "-s", "-E", "-d", "-a"))

# GNU xargs 的可选值短选项：只认紧贴（-iSTR / -lN / -eEND），单独出现时绝不吃下一个独立词；-i 没带值时替换串默认 {}。
_IND_XARGS_OPT_VALUE = frozenset(("-i", "-l", "-e"))

# GNU xargs 完整长选项表：required=必带值，optional=可选值，flag=无值开关。长选项支持 GNU 无歧义前缀匹配。
_IND_XARGS_LONG = {
    "arg-file": "required", "delimiter": "required", "max-args": "required",
    "max-chars": "required", "max-procs": "required", "process-slot-var": "required",
    "replace": "optional", "eof": "optional", "max-lines": "optional",
    "exit": "flag", "interactive": "flag", "no-run-if-empty": "flag", "null": "flag",
    "open-tty": "flag", "show-limits": "flag", "verbose": "flag", "help": "flag", "version": "flag",
}

_IND_XARGS_SHELLS = SHELL_NAMES | frozenset(("eval", "source", "."))

_INL_EXEC_RE = re.compile(r"\b(?:system|popen|subprocess|exec\w*|spawn\w*|eval|child_process|backticks?|qx)\b|`", re.I)

# 内联代码解释器执行：解释器参数带 -c/-e/-E/-r 内联选项，或者从标准输入读代码（没有脚本文件参数、参数是 -）。
# 只认真正执行到解释器的命令位置，递归解包 shell -c、eval 和 env/sudo/xargs/busybox 等包装；普通命令参数里提到程序名只是文字。
_INL_INTERP = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|node|perl|ruby|php)$")

_INL_OPS = ("<<<", "<<-", "<<", "&>>", "&&", "||", "|&", "&>", "<>", ">&", "<&", ">>", ">|",
            ";", "\n", "|", "&", "(", ")", "{", "}", "<", ">")

_INL_REDIR = frozenset(("<<<", "<<-", "<<", "&>>", "&>", ">>", ">&", "<&", "<>", ">|", "<", ">"))

# 参数里的一个词：单引号串（里面可以换行）、双引号串，或不加引号的普通词。不加引号的词第一个字符不能是 #，后面可以带：任务编号写成 短名#N，
# bash 里词中间的 # 不是注释，词首的才是（跟 hooks/scope_guard.py 的通道命令同一个写法）
_CTRL_WORD = r"""(?:'[^']*'|"[^"$`\\]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#](?:[^\s'"$`\\;&|<>(){}*?\[\]!]|#)*)"""

# 一条通道命令的命令行：cd … && 可省；行末可以带一个 heredoc（<< 或 <<-，结束标记是不加引号或整体引号包住的一个词）
_CTRL_HEAD = re.compile(r"(?:cd[ \t]+(" + _CTRL_WORD + r")[ \t]*&&[ \t]*)?python3[ \t]+(" + _CTRL_WORD + r")[ \t]+(\S+)((?:[ \t]+" + _CTRL_WORD + r")*)"
                        r"(?:[ \t]*<<(-?)[ \t]*(['\"]?)(\w+)\6[ \t]*)?")

WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")   # 写入类工具（别家的写入进护栏前都归一成这几个名字）

PATH_KEYS = ("file_path", "path", "notebook_path")

_CHAT_WS_PROTECTED = frozenset((".agents", ".gemini", ".devin", ".pi", ".zcode", ".claude",
                                "hooks", "state", "logs", "project-secrets", "releases", "current",
                                "config.json", "claude-settings.json"))

def instance_write_forbidden(target, inst, cfg, private_owner=False):
    """真实路径 target 写进实例受保护范围的原因码："instance"（实例目录里除 _tmp、主人私聊守则、工作区、chat-ws/ 普通工作文件外的路径，
    含 hooks/、claude-settings.json、config.json、state/）、"workflow"（已登记的工作流 skill 根）；能写返回空串。"""
    if not inst or not target: return ""
    cfg = cfg if isinstance(cfg, dict) else {}
    ri = real_or_literal(inst)
    p = real_or_literal(target)
    if p == ri or p.startswith(ri.rstrip(os.sep) + os.sep):
        tmp = os.path.join(ri, "_tmp")
        if p == tmp or p.startswith(tmp + os.sep): return ""
        chat_dir = os.path.join(ri, "chat-ws")
        if p.startswith(chat_dir + os.sep) and not _chat_ws_protected(ri, p): return ""
        rules = cfg.get("rules_file", "rules.md")
        if not isinstance(rules, str) or not rules.strip(): rules = "rules.md"
        rp = os.path.expanduser(rules)
        if not os.path.isabs(rp): rp = os.path.join(ri, rp)
        if private_owner and p == real_or_literal(rp): return ""
        wd = cfg.get("workdir")
        if isinstance(wd, str) and wd.strip():
            wp = os.path.expanduser(wd)
            if not os.path.isabs(wp): wp = os.path.join(ri, wp)
            wp = real_or_literal(wp)
            # 工作区只有真在实例目录里面、且目标不是实例受保护路径时才放行；等于实例根或是实例根的上级祖先
            # （workdir=/tmp、实例=/tmp/x）都不能豁免受保护路径
            if (wp != ri and wp.startswith(ri.rstrip(os.sep) + os.sep) and (p == wp or p.startswith(wp + os.sep))
                    and not _instance_core_protected(ri, p)): return ""
        return "instance"
    for w in workflow_skill_roots(cfg, inst):
        rw = real_or_literal(w)
        if p == rw or p.startswith(rw.rstrip(os.sep) + os.sep): return "workflow"
    return ""

_PY_WRITE_ATTRS = frozenset(("write_text", "write_bytes", "unlink", "touch", "mkdir", "rmdir"))

_PY_WRITE_FUNCS = frozenset(("remove", "unlink", "rmdir", "mkdir", "makedirs", "removedirs", "truncate", "touch",
                             "rmtree", "chmod", "chown", "lchmod", "lchown"))

_NON_SHELL_C = frozenset(("git", "gh", "wecom-cli", "lark-cli", "grep", "egrep", "fgrep", "rg", "sed", "awk",
                          "gawk", "mawk", "jq", "perl", "ruby", "node", "php", "ssh", "scp", "rsync", "curl", "wget",
                          "tar", "zip", "unzip", "find", "xargs", "make", "cmake", "date", "sort", "cut", "tr", "wc",
                          "diff", "patch", "nix", "column", "pr"))

_SHELL_BREAK = (";", "&&", "||", "|", "|&", "&", "(", ")")

POST_ID = re.compile(r"(?<![A-Za-z0-9_])(?:(?:ou|om)_(?=[A-Za-z0-9_]*[0-9])[A-Za-z0-9_]{4,}|on_(?=[A-Za-z]*[0-9])[A-Za-z0-9]{16,})")   # 飞书用户 ID 的样子：都带数字；on_init、on_message 这类函数名不是，on_ 还要够长。边界只看英文字母数字：\b、\w 把汉字也算进去，“负责人是ou_x已处理”就认不出

POST_GROUP_ID = re.compile(r"(?<![A-Za-z0-9_])oc_[A-Za-z0-9_]{4,}")   # 飞书群 ID 的样子

# 点开头的目录里算私人路径的：凭据目录（CREDENTIAL_HOME_NAMES）里的具体文件，和带着项目路径的 ~/.claude/projects/。光说 ~/.ssh、~/.claude/settings.json 不算
POST_DOT_PRIVATE = r"(?i:claude/(?:projects/|\.credentials)|config/(?:gh|gcloud)/|(?:" + "|".join(re.escape(n[1:]) for n in CREDENTIAL_HOME_NAMES if not n.startswith((".claude", ".config"))) + r")/[A-Za-z0-9_.\-])"

POST_PATH_NEXT = r"(?![\s`'\"、，。；：）)<*…|]|$)"   # 家目录后面得真有名字：光写“以 ~/、/home/ 开头”是在讲规则，~/<仓库> 是示例

POST_DEMO_USER = r"(?!(?:demo|example|user|username)(?![A-Za-z0-9_.\-]))"   # /home/demo、/Users/username 是示例用户名

POST_HOME_USER = POST_DEMO_USER + r"(?:[\w.\-]+/(?!home/|Users/)|[A-Za-z0-9_\-]*(?:\.[A-Za-z0-9_\-]+)*)"   # /home/别人/x、/home/别人：用户名也算在家目录那一段里，换的时候一起换掉；句末的点不吃

POST_MAX_HITS = 20   # 一条规矩、一个名字在一篇文字里最多报几处

# ---- 推往公开仓库的提交说明（hooks/git/fcb-githook 的 pre-push 在 ref 层扫；沙箱里看不到名字文件，请服务扫：tasks_finish.push_scan_wire）----
PUSH_MSG_MARK = "[push-msg-guard]"   # pre-push 因提交说明拦下时 stderr 的第一行：服务代推（tasks.agent_publish）认它，把整句原因带回执

MSG_SCAN_CAP = 2000   # 一次推送最多扫多少个新提交的说明（最靠近分支头的那些）；超了只扫这些，钩子在 stderr 里说明

MSG_HITS_MAX = 20   # 拦下的话里最多列几处

# ---------- 拆出去的模块：只放代码，经 wf 现取本模块的全局名字；搬走的名字在这里绑回本模块，别处照旧用 wfpath.名字 ----------
class _Owner:
    """拆出去的模块经它读写本模块的全局名字。测试和热替换改的是本模块的名字，拆出去的代码每次现取，看到的是同一份。"""
    def __init__(self, g): object.__setattr__(self, "_g", g)
    def __getattr__(self, k):
        try: return self._g[k]
        except KeyError: raise AttributeError(k) from None
    def __setattr__(self, k, v): self._g[k] = v


def _part(name):
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    loader = globals().get("_YB_LOAD_CODE") or getattr(sys, "_yb_load_code", None)
    if callable(loader):
        m = types.ModuleType(f"{name}_" + uuid.uuid4().hex[:8]); m.__file__ = p; m.wf = _Owner(globals())
        exec(loader(p), m.__dict__); return m
    sp = importlib.util.spec_from_file_location(f"{name}_" + uuid.uuid4().hex[:8], p)
    m = importlib.util.module_from_spec(sp); m.wf = _Owner(globals()); sp.loader.exec_module(m); return m


def _bind(m):
    for n in m.__all__: globals()[n] = getattr(m, n)

_bind(_part("wfpath_tree"))
_bind(_part("wfpath_heredoc"))
_bind(_part("wfpath_ind_strip"))
_bind(_part("wfpath_ind_scan"))
_bind(_part("wfpath_ind_xargs"))
_bind(_part("wfpath_inline"))
_bind(_part("wfpath_writes"))
_bind(_part("wfpath_commit"))
