"""沙箱准备、工作区/分支检查与清理入口。

Input:  仓库配置、范围文件和升级环境
Output: 沙箱范围、git 配置检查和升级辅助函数
Pos:    tasks.py 的沙箱辅助部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

tk: object   # tasks.py 加载本模块前放进来

__all__ = ['agent_unbox', 'BOX_SCOPE', 'BOX_SPEC', 'is_box_spec', '_legacy_freeze_refused', 'CRED', 'CLAUDE_STATE', 'WALK_MAX', 'GIT_SAFE',
    'GIT_NET_SAFE', 'GIT_CONFIG_EXEC_RULES', '_GIT_CFG_SPACE', '_GitConfigBad', '_git_config_word', '_git_config_header', '_git_config_value',
    '_git_config_entries', 'git_config_key_execs', '_gitdir_paths', 'git_config_exec_problems', 'HEAVY_LOCK', 'GATE_HIST', '_upgrade_scope_env',
    'upgrade_in_sandbox']


def agent_unbox(t):
    """沙箱里的 clone 换成主仓库的正常工作树。在 clone 上跑 git 只在沙箱里跑；本来就是普通工作树时只在原地把 wip 存好。成功返回空。"""
    check = getattr(tk, "is_persistent_chat_worktree", None)
    if (check(t) if callable(check) else os.path.basename(str((t or {}).get("worktree") or "")).startswith("chat-")): return ""   # 常驻成员的持久共享工作区：换家留原共享目录，不拆不搬
    wt, repo = t["worktree"], t["repo"]
    if t.get("session_started") and not t.get("clone"):
        return tk._handover_wip_commit(t, lambda *a: tk.git(wt, *a))
    if t.get("session_started"):
        box = tk.sandbox(t)
        if not box: return tk.box_why(t)
        err = tk._handover_wip_commit(t, lambda *a: tk.clone_git(t, *a, result=True), in_clone=True)
        if err: return err
        why = tk.clone_fetch(t)
        if why: return why
    if not tk.fsio.rmdir_tree_under(wt, tk.TASK_ROOT, "task clone"):   # 沙箱里的独立 clone 是仓库根，rmdir_under 不删：只删 TASK_ROOT 的下一级
        return tk.tr("tasks.unbox_rm_failed")
    tk.git(repo, "worktree", "prune")
    if tk.git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + t["branch"]).returncode:
        tk.git(repo, "branch", t["branch"], t.get("base_sha") or t.get("base") or "HEAD")
    r = tk.git(repo, "worktree", "add", "--quiet", wt, t["branch"])
    return r.stderr.strip()[-200:] if r.returncode else ""

BOX_SCOPE = {"read": [], "actions": [], "devices": []}   # 升级前没有权限范围的 Devin、agy 任务开工时只为搭沙箱写的空范围：不是权限范围，只是长得像

BOX_SPEC = {"box_only": True, "read": [], "actions": [], "devices": []}   # 现在没有权限范围的非成员任务开工时只为搭沙箱写的（tasks_run._run）：显式写明 box_only

def is_box_spec(sc):
    """一份范围文件是不是只为搭沙箱写的（BoxSpec，不是权限范围）：精确的旧空范围，或者新写法（box_only 为真、没有工具名单、三个名单都空）。
    形状差一点都不算：多一个字段、名单里多一项都按权限范围判，失败关闭。"""
    if not isinstance(sc, dict): return False
    return sc == dict(tk.BOX_SCOPE) or (sc.get("box_only") is True and "tools" not in sc and "caps" not in sc
                                     and all(sc.get(k) == [] for k in ("read", "actions", "devices")))

def _legacy_freeze_refused(t, why):
    """旧范围冻结被拒：记进决策日志，/why 看得到是哪个任务、为什么（why 是文案键 scope.legacy.* 的后半段）。"""
    tk.decide(tk.plabel("decision", "legacy_scope_refused"), task=tk.ref(t), scope=t.get("scope"), why=tk.tr("scope.legacy." + why))

# ---------- 沙箱（方案 6.6）：定时运行、它的验证命令、探针共用一套。用户级单元的 ProtectHome 之类不生效，实测见 docs/boundary.md ----------
CRED = tuple("~/" + x for x in tk.wfpath.CREDENTIAL_HOME_NAMES)   # 唯一清单在 wfpath（secfix E），各护栏共用

CLAUDE_STATE = ("todos", "shell-snapshots", "statsig", "session-env", "debug", "file-history", "plans", "paste-cache", "ide", "telemetry")

WALK_MAX = int(tk.T.get("walk_max") or 1000000)

# 定时运行的工作树是独立的 clone --shared，它的 .git 归沙箱里的人写：配置能藏要执行的命令（fsmonitor、filter、sshCommand），
# objects、refs 能换成指向别的仓库的软链接。所以沙箱外一条 git 都不对它跑：看改动在沙箱里看；把分支拉回主仓库时，
# 对面的 upload-pack 也在沙箱里跑，它读得到什么、执行什么都出不了沙箱。fetch 本身再关掉 fsmonitor、钩子和 file 以外的协议。
GIT_SAFE = ["-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null", "-c", "core.sshCommand=false",
            "-c", "protocol.allow=never", "-c", "protocol.file.allow=always"]

# 服务替任务取项目外仓库时网络访问必须开着：留 GIT_SAFE 里挡仓库配置执行的几条，去掉断网的两条
# 不跟 HTTP 跳转：授权认的是地址，仓库挪走以后跳到哪个组织不归这次授权管（挪过的要用新地址重新取）
GIT_NET_SAFE = ["-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always", "-c", "http.followRedirects=false"]

# 仓库 config 预检（secfix A）：git 会从本地配置里取外部程序、include 别的配置，或被 protocol.ext.allow=always 放进 ext:: 传输。
# 危险键只按这一张表认（正则全文匹配、键先 casefold；第二列是非空时要求的值），不把配置值写进回报。git 的键名散在各子命令文档里，
# 漏一个就成“成员能借 git 起程序”的口子，所以拿不准的键留着。这张表只用来查带限定 shell 的任务（tasks_run.git_config_gate_applies）：
# 有整个 Bash 的任务本来什么程序都能跑，husky、git-lfs 这些普通仓库常带的配置不因它拒开工。
# uploadpack.*、receive.* 里会起程序的只有 uploadpack.packObjectsHook（git 2.56.1 的 git help -c 逐项对过）：receive.denyCurrentBranch、
# receive.updateInstead、receive.fsck.*、uploadpack.allow* 这些只是开关和名单，不起程序，不再整个命名空间列入。
# core.hooksPath 留着：任务环境虽用 GIT_CONFIG_* 把它压到实例的钩子目录，但实例的 fcb-forward 会按仓库自己配的 hooksPath 把钩子转回工作树
# 里的目录（.githooks，成员写得进去），所以对带限定 shell 的成员它还是一道能起程序的口子。
GIT_CONFIG_EXEC_RULES = tuple((re.compile(x), want) for x, want in (
    (r"alias\..*", ""),
    (r"include\..*", ""),
    (r"includeif\..*\.path", ""),
    (r"pager\..*", ""),
    (r"core\.(?:pager|editor|askpass|sshcommand|sshvariant|fsmonitor|hookspath|gitproxy)", ""),
    (r"interactive\.difffilter", ""),
    (r"sequence\.editor", ""),
    (r"web\.browser", ""),
    (r"credential(?:\..*)?\.helper", ""),
    (r"diff\.external", ""),
    (r"diff(?:\..*)?\.(?:command|textconv)", ""),
    (r"merge(?:\..*)?\.driver", ""),
    (r"filter(?:\..*)?\.(?:process|clean|smudge|command)", ""),
    (r"tar(?:\..*)?\.command", ""),
    (r"browser\..*\.cmd", ""),
    (r"(?:difftool|mergetool)\..*\.cmd", ""),
    (r"remote\..*\.(?:uploadpack|receivepack)", ""),
    (r"gpg(?:\..*)?\.program", ""),
    (r"uploadpack\.packobjectshook", ""),
    (r"protocol\.ext\.allow", "always"),
))

_GIT_CFG_SPACE = " \t\v\f\r\n"

class _GitConfigBad(Exception):
    """config 文本里有 git 自己也读不了（bad config）的行，或者这里认不出的写法。at 是出事字符的下标：拿不准，不往下猜。"""

    def __init__(self, at):
        super().__init__(at); self.at = at

def _git_config_word(s, i, extra=""):
    """节名、键名里连着的合法字符（ASCII 字母数字，外加 extra），到第一个不合法的字符为止；返回 (小写后的名字, 下一个下标)。"""
    j = i
    while j < len(s) and ((s[j].isascii() and s[j].isalnum()) or s[j] in extra): j += 1
    return s[i:j].lower(), j

def _git_config_header(s, i):
    """读了 [ 以后的节头，按 git 的 get_base_var：名字到 ] 或空白为止（字母数字、_、.），空白后必须是 "子节" 再接 ]；
    子节里的反斜杠转义下一个字符（git 2.56.1 实测 \" 和 \\ 都收）。返回点分的节名和 ] 之后的下标。"""
    n = len(s)
    name, i = tk._git_config_word(s, i, "_.")
    if i >= n: raise tk._GitConfigBad(i)
    c = s[i]; i += 1
    if c == "]":
        if not name: raise tk._GitConfigBad(i)
        return name, i
    if c not in tk._GIT_CFG_SPACE: raise tk._GitConfigBad(i)
    while c in tk._GIT_CFG_SPACE:
        if c == "\n" or i >= n: raise tk._GitConfigBad(i)
        c = s[i]; i += 1
    if c != '"': raise tk._GitConfigBad(i)
    sub = []
    while True:
        if i >= n: raise tk._GitConfigBad(i)
        c = s[i]; i += 1
        if c == '"': break
        if c == "\\": c = s[i] if i < len(s) else "\n"; i += 1
        if c == "\n": raise tk._GitConfigBad(i)
        sub.append(c)
    if i >= n or s[i] != "]": raise tk._GitConfigBad(i)
    return name + "." + "".join(sub), i + 1

def _git_config_value(s, i):
    """= 以后的值，按 git 的 parse_value：引号外的首尾空白去掉、引号外的 # ; 起注释到行尾；引号里和引号外都认反斜杠转义
    （\\n \\t \\b \\\\ \\"，行尾的续行把两行接起来），引号成对去掉；引号里换行、认不得的转义是 bad config。
    返回 (值, 下一个下标)。只用于判危险形状，不展示。"""
    n, out, quote, comment, trim = len(s), [], False, False, 0
    while True:
        eof = i >= n
        c = "\n" if eof else s[i]
        if not eof: i += 1
        if c == "\n":
            if quote: raise tk._GitConfigBad(i)
            if trim: del out[trim:]
            return "".join(out), i
        if comment: continue
        if not quote and c in tk._GIT_CFG_SPACE:
            if not trim: trim = len(out)
            if out: out.append(c)
            continue
        if not quote and c in "#;":
            comment = True; continue
        trim = 0
        if c == '"':
            quote = not quote; continue
        if c == "\\":
            if i >= n: c = "\n"
            else: c = s[i]; i += 1
            if c == "\n": continue
            c = {"n": "\n", "t": "\t", "b": "\b"}.get(c, c if c in '\\\"' else None)
            if c is None: raise tk._GitConfigBad(i)
        out.append(c)

def _git_config_entries(text):
    """手工读 git config，交出 (点分键, 值)。读法和 git 2.56.1 一致（实测对过）：空白和注释分隔；[ 开节，节头后面可以直接跟键
    （[filter "x"] process = …、节头和键同一行）；键从字母起、后面是字母数字和 -；值按 _git_config_value。
    以前按行用正则认：节头带转义、节头和键同一行、续行、引号里的转义这些 git 认的写法整行跳过，后面的键就记到上一节名下，漏报（secfix4-4）。
    现在遇到 git 会报 bad config 的行，或者这里认不出的写法，抛 ValueError（行号）：不往下猜，调用方拒开工。"""
    s = str(text or "").replace("\r\n", "\n")
    if s.startswith("\ufeff"): s = s[1:]
    n, i, section = len(s), 0, ""
    try:
        while i < n:
            c = s[i]; i += 1
            if c in tk._GIT_CFG_SPACE: continue
            if c in "#;":
                j = s.find("\n", i); i = n if j < 0 else j + 1; continue
            if c == "[":
                section, i = tk._git_config_header(s, i); continue
            if not (c.isascii() and c.isalpha()): raise tk._GitConfigBad(i - 1)
            key, i = tk._git_config_word(s, i - 1, "-")
            while i < n and s[i] in " \t": i += 1
            if i >= n or s[i] == "\n": value, i = "", i   # 没有值的键
            elif s[i] == "=": value, i = tk._git_config_value(s, i + 1)
            else: raise tk._GitConfigBad(i)
            yield (section + "." if section else "") + key, value   # 第一节之前的键 git 也收（键里没有节名，危险表不会命中）
    except tk._GitConfigBad as e:
        raise ValueError(s.count("\n", 0, e.at) + 1) from None

def git_config_key_execs(key, value):
    """一个 git config 键会不会让 git 起外部程序、读额外配置或走 ext:: 传输。键和值的大小写都不信；键的唯一来源是上面的表。"""
    k, v = str(key or "").casefold(), str(value or "").casefold()
    if any(rx.fullmatch(k) and (not want or v.strip() == want) for rx, want in tk.GIT_CONFIG_EXEC_RULES): return True
    if k.startswith("submodule.") and k.endswith(".update") and v.lstrip().startswith("!"): return True
    return "ext::" in v

def _gitdir_paths(repo):
    """仓库的 common gitdir、worktree gitdir 和形状问题。普通仓库、worktree 的 .git 文件、裸仓库三种形状都认；
    指针或 commondir 读不了、形状认不出时 problem 非空，调用方按危险处理，不按“没有配置”放行。"""
    repo = os.path.realpath(os.path.expanduser(str(repo or "")))
    dot = os.path.join(repo, ".git")
    if os.path.isdir(dot): gd = dot
    elif os.path.isfile(dot):
        try:
            with open(dot, encoding="utf-8", errors="replace") as f: first = f.read(4096).splitlines()[0].strip()
        except OSError as e:
            return "", "", tk.tr("tasks.git_config_gitdir_unreadable", path=dot, error=e.strerror or type(e).__name__)
        except IndexError:
            return "", "", tk.tr("tasks.git_config_gitdir_unknown", path=dot)
        if not first.startswith("gitdir:"): return "", "", tk.tr("tasks.git_config_gitdir_unknown", path=dot)
        gd = first.split(":", 1)[1].strip()
        if not os.path.isabs(gd): gd = os.path.join(repo, gd)
        gd = os.path.realpath(gd)
    elif os.path.isfile(os.path.join(repo, "HEAD")) and os.path.isfile(os.path.join(repo, "config")):
        gd = repo   # 裸仓库
    else:
        return "", "", tk.tr("tasks.git_config_gitdir_unknown", path=repo)
    common = gd
    commondir = os.path.join(gd, "commondir")
    if os.path.isfile(commondir):
        try:
            with open(commondir, encoding="utf-8", errors="replace") as f: rel = f.read(200).strip()
        except OSError as e:
            return common, gd, tk.tr("tasks.git_config_gitdir_unreadable", path=commondir, error=e.strerror or type(e).__name__)
        if not rel or "\x00" in rel or "\n" in rel or "\r" in rel:
            return common, gd, tk.tr("tasks.git_config_commondir_bad", path=commondir)
        common = os.path.realpath(rel if os.path.isabs(rel) else os.path.join(gd, rel))
    return common, gd, ""

def git_config_exec_problems(repo):
    """仓库 config 里会让 git 执行外部程序的键，返回给人看的“键（文件）”清单。形状、指针、该查的 config 拿不准都返回问题，调用方拒开工。"""
    common, gd, shape_problem = tk._gitdir_paths(repo)
    if shape_problem: return [shape_problem]
    files = {}
    if common: files[os.path.join(common, "config")] = True
    if gd: files.setdefault(os.path.join(gd, "config.worktree"), False)
    out = []
    for path, required in files.items():
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8", errors="replace") as f: text = f.read()
            except OSError as e:
                out.append(tk.tr("tasks.git_config_unreadable", path=path, error=e.strerror or type(e).__name__))
            else:
                try:
                    for key, value in tk._git_config_entries(text):
                        if tk.git_config_key_execs(key, value): out.append(f"{key}（{path}）")
                except ValueError as e:   # git 自己读不了的行、这里认不写的写法：后面的键算不算数拿不准，报出来
                    out.append(tk.tr("tasks.git_config_unreadable", path=path, error="line " + str(e)))
        elif required:
            out.append(tk.tr("tasks.git_config_missing", path=path))
    return list(dict.fromkeys(out))

# ---------- 验证闸门：命令不经 Claude 的工具调用，所以先用实例的 Bash 钩子预检一遍（不花 token） ----------


HEAVY_LOCK = os.path.join(tk.ROOT, "state", "heavy.lock")   # 全机同时只有一份重测试：闸门、升级、终端都取这一把

GATE_HIST = os.path.join(tk.STORE, "gate_hist.json")

def _upgrade_scope_env():
    """FCB_SCOPE 是不是本实例真在用的范围文件：只有指到实例 state 里的对象文件才算成员/任务环境。
    终端、CI 或测试外层继承来的同名变量常指向别处或已经不存在的文件，光有变量不能按沙箱拒；本实例里读不了的文件按失败关闭仍算。"""
    raw = os.environ.get("FCB_SCOPE") or ""
    if not raw: return False
    p = os.path.realpath(os.path.expanduser(raw))
    state = os.path.realpath(os.path.join(tk.ROOT, "state"))
    if not (p == state or p.startswith(state.rstrip(os.sep) + os.sep)) or not os.path.isfile(p): return False
    try:
        with open(p, encoding="utf-8") as f: return isinstance(json.load(f), dict)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError): return True

def upgrade_in_sandbox():
    """这条命令是不是从成员/任务里来：挂载沙箱、任务单元、任务环境三种任一命中都按沙箱拒。
    FCB_SCOPE 要指到本实例 state 里的范围文件，避免普通终端继承来的同名变量挡住属主。"""
    if tk.box_task() or tk._upgrade_scope_env(): return True
    hit, _sender = tk.unit_sender(os.getpid())
    if hit: return True
    tid = os.environ.get("FCB_TASK_ID") or ""
    t = tk.load(int(tid)) if tid.isdigit() else None
    return bool(t and t.get("status") == "running")
