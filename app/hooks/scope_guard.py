#!/usr/bin/env python3
"""PreToolUse 钩子：定时任务和带权限的成员的一次运行按中立能力判定。

Input:  Claude Code 形状的 PreToolUse JSON（stdin）；环境变量 FCB_SCHEDULE、FCB_SCOPE（范围文件）、YB_HARNESS
Output: 违规时 exit 2，stderr 写原因；否则 exit 0（给搜索带上排除时 exit 0，stdout 写 PreToolUse 的 updatedInput）
Pos:    实例钩子，claude-settings.json 的 PreToolUse（matcher "*"）引用。原生工具名先归一成 permcaps 原子能力，再按
        TaskScope 能力、角色能力 deny、实例通用护栏同一条次序判定；映射表外的名字按未知工具拒绝。Claude 默认成员保持原行为。
        带范围的权限另有写边界（#199）：结构化写只许写工作目录和项目仓库，项目外的路径在这一层就拦，不靠沙箱兜底。
        带限定的 shell 是防误操作的前缀限制，不是安全边界（git 起程序的路子靠看命令文字堵不全，边界是沙箱，见 docs/boundary.md 4.1）：
        Bash(git:*) 白名单（secfix A，除此之外的 git 子命令和仓库别名一律拒）：add am apply blame branch cat-file
        check-attr check-ignore check-ref-format cherry-pick checkout checkout-index clean commit commit-tree config
        count-objects describe diff diff-index diff-tree fetch format-patch fsck grep log ls-files ls-remote ls-tree
        merge merge-base merge-file merge-tree mv pull push range-diff read-tree rebase reflog remote reset restore
        rev-list rev-parse revert rm shortlog show show-ref stash status symbolic-ref tag update-index verify-commit
        verify-tag write-tree for-each-ref。init/clone 不放（成员在现成工作树里干活，要别的仓库走 tasks.py fetch）；
        remote 只放裸 remote、-v/--verbose、show、get-url；config 只放 --get、--list、-l。
        任何 -c、带大写 O 的短选项（grep 的 -O<pager>，含 -nO 合并写法）、ext:: 地址都拒；会换外部程序、外部配置、gitdir 或工作树的长选项
        按一张危险表拒，git 认唯一前缀，所以 --xxx 只要（长度≥2）是表里某个危险选项的前缀也拒，只写一个字母的缩写一律拒。
        参数里没加引号的 * ? [ 拒（shell 展开能拼出 .git/）；-C 只许指向本任务工作树里。rebase 的 -x/--exec（含 -x 粘连写法）和 -i/--interactive 拒。
        grep/diff --no-index 的文件操作数、--output 和 checkout-index --prefix 的落点也限在本任务工作树里；git --no-pager、git -P、git for-each-ref、git -h 这些只读形式放行。
        带限定的 shell 只认剥掉安全 heredoc 后的一条简单命令：第一个词精确相等，不带换行、;、&&、||、管道、
        重定向、后台符、命令替换；# 只在词首是注释，引号里的字符按文字（secfix C）。
        凭据护栏（secfix E，主人 2026-12-14 定）：Read/Grep/Glob/Write/Edit 任何轮次碰家目录下的凭据目录（清单 wfpath.CREDENTIAL_HOME_NAMES，
        云厂商的也在内，大小写不敏感）硬拦；Grep/Glob 的根是家目录或它的上级时拒。Bash 分两层：先走主线的粗规则 shell_reads_credentials；
        说没碰凭据时再用按命令顺序跟踪当前目录、变量、通配、软链、代码字面路径的新分析器查主线漏的（含标准输入本身就是程序的 heredoc、
        curl/install/sqlite3/ssh-keygen -y 这些间接读法）；粗规则说碰了凭据时默认拦，内嵌解释器代码和 awk 程序里的凭据路径不按纯文字放
        （python -c 没有 import/__import__/exec/eval/compile、~ 真的展不开是唯一例外），其余每一处也都要被新分析器认出来并归进 CRED_EXCEPTIONS 才放行，
        认不出或真读照拦。自己会话目录的 subagents/、tool-results/ 只读放行，
        写入和原地改写照拦。超长命令（4 万字以上）只走第一层粗规则；带读边界时超长或解析失败按失败关闭，不因拆不清放行读边界。
        对话轮（FCB_CHAT=1）的结构化写仓护栏：五家 harness 的默认范围和带范围成员都只许写工作树 _tmp/，其余 exit 2（不提示 grant --read）。
        服务通道 reply 进 CTRL_OPS；act、merge 进 SERVICE_OPS：两者都禁 heredoc，act 另禁 --file/--spec/--register（ACT_BAD_FLAGS），
        仍走完全部边界检查才带 SERVICE_MARK 放行。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import fnmatch, functools, json, os, re, shlex, sys, time, unicodedata, types, uuid
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

WRITE = ("Edit", "Write", "MultiEdit", "NotebookEdit")
ALWAYS = ("TodoWrite", "ToolSearch")
data = json.load(sys.stdin)
tool = data.get("tool_name", "")
native_tool = str(data.get("yb_native_tool") or tool)

SENTENCE_END = ("。", "！", "？", ".", "!", "?")
ZH_END = SENTENCE_END[:3]

def sentence_gap(msg):
    """写完的一句和下一句之间的间隔，看前一句的句末标点：中文的句号、叹号、问号后面不加空格，英文的后面加一个
    （空格写死在下一句开头的话，中文实例是“…读边界里。 被拦了不要绕路。”）。private_guard 的 block 是同一条规则。"""
    return "" if msg.endswith(ZH_END) else " "

def block(msg):
    """拦截原因接一句“被拦了不要绕路”。词表里的原因多数自己不带句末标点（scope.read_boundary 这些）：按实例语言补一个再接，
    不然英文实例是“…approved read boundary If you're blocked…”，两句粘在一起；两句之间留多少空看句末标点（sentence_gap）。"""
    msg = msg.rstrip()
    msg = msg if msg.endswith(SENTENCE_END) else msg + T('。')
    sys.stderr.write(msg + sentence_gap(msg) + T('被拦了不要绕路。\n')); sys.exit(2)

def shell_has_bad_control(cmd):
    """shell 命令里有没有 NUL 或别的控制字符：换行和制表符是 shell 本身的空白，其余 Cc 一律不当成能安全表达的输入。"""
    return any(unicodedata.category(ch) == "Cc" and ch not in ("\n", "\t") for ch in str(cmd or ""))

def _upgrade_text_words(text):
    return [w for w in re.split(r"[\s'\"`\\;&|(){}<>\[\],=]+", str(text or "")) if w]

def _upgrade_text_hit(cmd, segments=()):
    """整条命令文字里有没有同时出现以 tasks.py 结尾的词和 upgrade 词。
    只看词形，不执行；引号、-c 字符串、heredoc 正文都在同一份命令文字里扫。能拆开时连 shell 拼起来的词也扫。"""
    words = _upgrade_text_words(cmd)
    for ws in segments or ():
        for w in ws: words.extend(_upgrade_text_words(w))
    return any(w.endswith("tasks.py") for w in words) and "upgrade" in words

def tasks_upgrade_command(cmd):
    """命令里有没有直接调 tasks.py upgrade。按词判断：只有命令位置是 python/python3、参数里连着 tasks.py upgrade 才拦；
    引号里整段提到这句话只是 echo、commit、grep 的参数，不是命令。切不开、命令名由变量或命令替换拼出时，
    只有整条命令文字里同时出现以 tasks.py 结尾的词和 upgrade 词，才按可能升级拒绝。返回 direct/unknown/空串，调用方按原因给提示。"""
    text = str(cmd or "")
    if "tasks" not in text and "upgrade" not in text and "python" not in text: return ""   # 超长无关命令快筛
    try: segments = shell_word_segments(cmd)
    except ValueError: return "unknown" if _upgrade_text_hit(cmd) else ""
    unknown = False
    for words in segments:
        if not words: continue
        if "\0" in words[0] or "$" in words[0]:
            unknown = True
            continue
        if os.path.basename(words[0]) not in ("python", "python3"): continue
        for i, w in enumerate(words[1:-1], 1):
            if os.path.basename(w) == "tasks.py" and words[i + 1] == "upgrade": return "direct"
    return "unknown" if unknown and _upgrade_text_hit(cmd, segments) else ""

def _load_module(name, path):
    """执行实例根目录的辅助模块（permcaps/i18n/wfpath）：进程内有 _YB_LOAD_CODE 时复用编译缓存，仍在全新命名空间执行。"""
    loader = globals().get("_YB_LOAD_CODE")
    if loader is not None:
        m = types.ModuleType(name)
        m.__file__ = path
        exec(loader(path), m.__dict__)
        return m
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

_PC = []

def _pc():
    """实例根目录的能力词表（permcaps.py）：按文件路径取一次。读不到返回 None，调用方按最窄处理。"""
    if not _PC:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，词表在它上一层
        try: _PC.append(_load_module("fcb_permcaps_scope_guard", os.path.join(root, "permcaps.py")))
        except Exception: _PC.append(None)
    return _PC[0]

_I18N = []

def _i18n():
    """实例根目录的 i18n.py 按文件路径取一次；读不到返回 None，调用方按失败关闭处理。"""
    if not _I18N:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try: _I18N.append(_load_module("fcb_i18n_scope_guard", os.path.join(root, "i18n.py")))
        except Exception: _I18N.append(None)
    return _I18N[0]

_WFPATH = []

def _wfpath():
    """实例根目录的 wfpath.py 按文件路径取一次；读不到返回 None，公共运行时名单按空处理（失败关闭）。"""
    if not _WFPATH:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try: _WFPATH.append(_load_module("fcb_wfpath_scope_guard", os.path.join(root, "wfpath.py")))
        except Exception: _WFPATH.append(None)
    return _WFPATH[0]

# 可递归解包的 shell 名称唯一清单（同 wfpath.SHELL_NAMES）：ash/mksh/fish/csh/tcsh 等一样按 shell 解包；
# busybox 剥离后的 applet 按真正的命令再判，未知 shell 带 -c 按脚本保守解包。
_W = _wfpath()
SHELL_NAMES = getattr(_W, "SHELL_NAMES", None) or frozenset(("sh", "bash", "dash", "ash", "zsh", "ksh", "mksh", "csh", "tcsh", "fish", "rbash"))
_NON_SHELL_C = frozenset(("git", "gh", "wecom-cli", "lark-cli", "grep", "egrep", "fgrep", "rg", "sed", "awk",
                          "gawk", "mawk", "jq", "perl", "ruby", "node", "php", "ssh", "scp", "rsync", "curl", "wget",
                          "tar", "zip", "unzip", "find", "xargs", "make", "cmake", "date", "sort", "cut", "tr", "wc",
                          "diff", "patch", "nix", "column", "pr"))

def tr(key, **kw):
    """钩子里的拦截原因。实例语言读不到时按中文；词表缺失是护栏故障，交给失败关闭外壳。"""
    m = _i18n()
    if m is None: raise RuntimeError("i18n catalog is unreadable")
    lang = "zh"
    cp = os.environ.get("FCB_CONFIG") or ""
    if cp and os.path.isfile(cp):
        try:
            with open(cp, encoding="utf-8") as f: lang = json.load(f).get("language", "zh")
        except Exception:
            lang = "zh"
    return m.tr(lang if lang in ("zh", "en") else "zh", key, **kw)

_CRED_FALLBACK = (".claude", ".claude.json", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                  ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                  ".azure", ".aliyun", ".tccli", ".huaweicloud", ".google", ".boto", ".config/gcloud", ".oci", ".terraform.d",
                  ".gemini", ".local/share/devin", ".codex", ".pi")

_CLAUDE_READABLE_FALLBACK = ("skills", "commands", "agents", "plugins/cache", "plugins/marketplaces", "claude.md")

_GEMINI_READABLE_FALLBACK = ("GEMINI.md", "skills", "antigravity-cli/skills", "antigravity-cli/builtin")

def workflow_roots(cfg, inst):
    """实例和各项目配置的工作流 skill 根。相对路径按实例目录解释；内置/特殊名字不产生文件根。"""
    vals = [(cfg.get("team") or {}).get("workflow")]
    pj = os.path.join(inst, "state", "projects.json")
    if os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as f: projects = json.load(f)
        except Exception as e:
            raise ValueError("projects.json is unreadable") from e
        if isinstance(projects, dict): vals += [(v or {}).get("workflow") for v in projects.values() if isinstance(v, dict)]
    out = []
    for v in vals:
        if not isinstance(v, str) or not v.strip() or v.strip() in tr("scope.workflow_specials").split("|"): continue
        w = os.path.expanduser(v.strip())
        if not os.path.isabs(w): w = os.path.join(inst, w)
        w = w.rstrip(os.sep) or os.sep
        out.append(os.path.dirname(w) if w.endswith(".md") else w)
    return out
# ---------- 拆出的模块（arch67-guard）：只放代码，经 sg 现取本模块的全局名字；搬走的名字在这里绑回本模块，别处照旧用 scope_guard.名字 ----------
class _Owner:
    """拆出去的模块经它读写本模块的全局名字。测试和热替换改的是本模块的名字，拆出去的代码每次现取，看到的是同一份。"""
    def __init__(self, g): object.__setattr__(self, "_g", g)
    def __getattr__(self, k):
        try: return self._g[k]
        except KeyError: raise AttributeError(k) from None
    def __setattr__(self, k, v): self._g[k] = v

def _part(name):
    """加载同级部件：优先经 agent_hook 注入的 _YB_LOAD_CODE 取进程内编译缓存；没有回调时按路径加载。"""
    here = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(here, name + ".py")
    if not os.path.isfile(p):
        cand = os.path.join(os.path.dirname(os.path.realpath(__file__)), name + ".py")
        if os.path.isfile(cand): p = cand
    sg = _Owner(globals())
    loader = globals().get("_YB_LOAD_CODE")
    if loader is not None:
        m = types.ModuleType(name)
        m.__file__ = p
        m.sg = sg
        exec(loader(p), m.__dict__)
        return m
    spec = importlib.util.spec_from_file_location(f"{name}_" + uuid.uuid4().hex[:8], p)
    m = importlib.util.module_from_spec(spec)
    m.__file__ = p
    m.sg = sg
    spec.loader.exec_module(m)
    return m

def _bind(m):
    for n in m.__all__: globals()[n] = getattr(m, n)

_bind(_part("scope_guard_cred"))
_bind(_part("scope_guard_paths"))
_bind(_part("scope_guard_cred_scan"))
_bind(_part("scope_guard_lex"))
_bind(_part("scope_guard_readers"))
_bind(_part("scope_guard_classify"))
_bind(_part("scope_guard_git"))
_bind(_part("scope_guard_eval"))


sched, path = os.environ.get("FCB_SCHEDULE"), os.environ.get("FCB_SCOPE")
sc = {}
if sched or path:
    try:
        with open(path) as f: sc = json.load(f)
    except Exception:
        block(T('定时任务的范围文件读不了，这一轮什么工具都不放。'))

pc = _pc()
harness = scope_harness(sc)
cap = event_capability(harness)
ti = data.get("tool_input") or {}
# 行末 heredoc 的正文（<<EOF … EOF）是交给程序的标准输入，不是命令：判命令的几处先剥掉正文，只判命令本身（判法和别的护栏共用一份 wfpath.cut_heredocs）。
# 认通道命令（control_cmd）照旧用原命令。
judge = dict(ti, command=_hook_failclosed.heredoc_free(ti["command"])) if tool == "Bash" and isinstance(ti.get("command"), str) else ti
cwd = data.get("cwd") or os.getcwd()
cfg = config()
inst = instance_root(cfg)
paths = event_paths(ti, cwd)

WRITE_CAPS = {"fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook"}

def shell_read_boundary_on():
    """带范围成员（含定时运行）的 shell 读边界要不要在钩子层判（P1b MR6）：给了 shell.exec，并且是带读边界的成员或定时运行；
    靠钩子把 shell 改写进 bwrap 的家（agy、Devin，带 YB_SHELL_BOX）不在这里提前按文本整拦，交给改写层挡。"""
    if not (cap == "shell.exec" and not os.environ.get("YB_SHELL_BOX")): return False
    if sched: return True
    return bool(sc.get("member") and (sc.get("enforce_read") or sc.get("profile") == "scoped"))

def instance_policy():
    """实例通用路径策略。 Claude 的默认/普通任务由原生 permissions 覆盖；这里不重判，保持钩子层零变化。其余范围和 harness 先过这一层。
    凭据护栏（secfix E）排在最前，任何轮次都判（主人私聊、没带范围的任务和成员、定时运行、带范围的成员都一样）：没带范围的本来就不进沙箱，
    这里就是它们唯一的凭据边界。返回这次 Bash 命令的解析结果（读边界后面复用同一份读路径）。"""
    shell_hits = {}
    if cap in ("fs.search.content", "fs.search.path") and search_covers_home(paths): block(tr("scope.search_home"))
    if tool == "Bash":
        read_ok = None
        if shell_read_boundary_on():
            read_ok = _shell_read_ignored(sc, cwd, cfg, inst)   # 最终会被忽略的路径不占 256 个 read_paths 名额，和拒绝时同一份判法
        shell_hits = _shell_read_path_hits(str(judge.get("command") or ""), cwd, instance_config=os.path.join(inst, "config.json"), read_ok=read_ok, instance_root=inst,
                                           cfg=cfg, private_owner=os.environ.get("FCB_PRIVATE") == "1")
        if shell_hits["credentials"]: block(tr("scope.cred_bash"))
        if shell_hits["instance_config"] or shell_hits.get("instance_path") or shell_hits.get("claude_output_write"): block(tr("scope.instance_path"))
    write_event = cap in WRITE_CAPS or tool in WRITE
    if not paths and not (os.environ.get("FCB_CHAT") == "1" and write_event): return shell_hits
    read = cap in ("fs.read.file", "fs.search.content", "fs.search.path") or tool in ("Read", "Grep", "Glob", "LS")
    if any(private_shape(p, cfg, inst, read) for p in paths): block(tr("scope.instance_path"))
    if read and any(_instance_private_literal(p, inst) for p in literal_paths(cwd)): block(tr("scope.instance_path"))   # 实例里的私密名字是指向实例外的软链：paths 已解开软链，按原样路径拦
    if not read and any(in_cred_dir(p) for p in literal_paths(cwd)): block(tr("scope.instance_path"))   # 技能常是软链：落点在外面，写的还是智能体以后照做的说明
    if cap in WRITE_CAPS or tool in WRITE:
        if fetch_ext_hit(cwd): block(tr("scope.fetch_ext_write"))
        private_owner = os.environ.get("FCB_PRIVATE") == "1"
        for p in paths:
            if under(p, inst) and not _instance_write_allowed(p, inst, cfg, private_owner): block(tr("scope.instance_write"))
        if any(any(under(p, w) for w in workflow_roots(cfg, inst)) for p in paths): block(tr("scope.workflow_write"))
        if os.environ.get("FCB_CHAT") == "1":
            wf, wt = _wfpath(), sc.get("worktree") or cwd
            bad = next((p for p in paths if wf is None or not wf.chat_write_allowed(p, wt)), None)
            if not paths or bad is not None:
                block(tr("scope.chat_write_blocked", path=("" if bad is None else "".join(c if c.isprintable() else "?" for c in bad))[:200]))
    return shell_hits

# NUL 和控制字符先拒：钩子里的 shell 词法用 NUL 当内部哨兵，别的控制字符也不能保证拆开后和执行器看到的是同一条命令。
if tool == "Bash" and shell_has_bad_control((data.get("tool_input") or {}).get("command", "")):
    block(tr("scope.shell_control_chars"))

upgrade_command_shape = tasks_upgrade_command(judge.get("command", "")) if tool == "Bash" else ""
if upgrade_command_shape:
    block(tr("upgrade.cli_sandbox" if upgrade_command_shape == "direct" else "upgrade.cli_shape_unknown"))

# 实例策略和 deny_extra 是实例级硬边界：不依赖成员有没有范围，也不等默认范围放行。
shell_hits = instance_policy()
if cap and extra_denied(cap, judge, cwd, cfg, failclosed=bool(harness), strict_shell=bool(harness)): block(tr("scope.deny_extra"))

# 锁住的目录不能从上级目录露出来（P1b MR5 跟进项，只管非 Claude）：搜索、列目录的根盖住了被 deny_extra 锁住的目录时，能带排除就带上，带不了就拒。
# 没有范围的非成员任务也照判：deny_extra 是实例级的硬边界。Claude 在钩子层保持主干行为。
if harness and cap in SEARCH_CAPS:
    locked, wild = search_hits_locked(cap, ti, cwd, cfg)
    if locked or wild:
        upd = search_exclusion(harness, native_tool, ti, locked) if locked else None
        if upd is None:   # 带不了排除，或者规则带通配定不出锁的是哪个目录（失败关闭）：拒，并说清是哪些目录、哪条规则
            block(tr("scope.search_locked", dirs="、".join(locked) or "、".join(str(x) for x in cfg.get("deny_extra") or [])))
        UPDATED.append({"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": upd,
                        "permissionDecisionReason": tr("scope.search_excluded", dirs="、".join(locked))})

if not sched and not path:
    ok()
if not sched and is_box_spec(sc):
    ok()

if is_internal(cap):
    if not internal_shape_ok(): block(tr("scope.command_status_shape"))
    ok()

# 服务通道命令在实例策略之后、能力白名单之前放行；形状差一点都不算。
# 跟服务说话的命令不算“工具”（#98）：交回、进展、提问、交接、投递是服务自己的通道，范围里没有 Bash 也要能交，
# 不然这一轮必然“没交回结局”判失败。只放一条单独的、本实例 tasks.py 的这几个子命令，标准输入只认引号包住结束标记的 heredoc（不展开），
# 不许接别的命令、管道、替换。定时运行本来就在沙箱里，放的也只是往发件箱写一行。
# history（看自己名下任务的历史）同样放行：只读，由服务从任务记录里取，命令里只带任务编号；换智能体后的交接提示让成员用它，范围里没有 Bash 也要能跑。
CTRL_OPS = ("handback", "progress", "ask", "handover", "send", "inbox", "history", "help", "reply")
# 纯服务通道的其余子命令（T01b）：带范围又给了 Bash 的 agy/Devin 成员或定时任务跑这些只在箱外读本实例服务数据，
# 通过全部能力/凭据/边界检查后带 SERVICE_MARK 放行、不送进 --tmpfs 的 bwrap。明确排除 upgrade、run、mr、attach、trigger、do、diag、res。
# act、merge 也在这里，但只放纯参数的单行调用：不许 heredoc；act 另不许 --file/--spec/--register（ACT_BAD_FLAGS），拼接和重定向照旧不放。
SERVICE_OPS = ("member", "grant", "secret", "fetch", "need", "tree", "chatlog", "docs", "board", "line",
               "project", "dispatch", "instruct", "plan", "task", "skillhub", "agents", "schedule", "watch", "act", "merge")
SERVICE_FILE_FLAGS = ("--from-file", "--body-file", "--secret-file")   # 箱外不认：绝不读任意本地文件
ACT_BAD_FLAGS = ("--file", "--spec", "--register")   # act 另禁：箱外不读任意本地文件/规格，也不注册
# 不加引号的词：第一个字符不能是 #，后面可以带（任务编号写成 短名#N；bash 里词中间的 # 不是注释，词首的才是，所以词首的照旧不认）
WORD = r"""(?:'[^'\n]*'|"[^"$`\\\n]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#](?:[^\s'"$`\\;&|<>(){}*?\[\]!]|#)*)"""
HEAD = re.compile(r"\s*(?:cd\s+(" + WORD + r")\s*&&\s*)?python3\s+(" + WORD + r")\s+(" + "|".join(CTRL_OPS) + r")((?:\s+" + WORD + r")*)"
                  r"(?:\s*<<(-?)\s*(['\"])(\w+)\6)?\s*")
SERVICE_HEAD = re.compile(r"\s*(?:cd\s+(" + WORD + r")\s*&&\s*)?python3\s+(" + WORD + r")\s+(" + "|".join(SERVICE_OPS) + r")((?:\s+" + WORD + r")*)"
                        r"(?:\s*<<(-?)\s*(['\"])(\w+)\6)?\s*")

def _unq(w): return w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w

def _one(line, cwd, head=HEAD):
    """一行是不是一条本实例 tasks.py 的通道命令（head 是通道名单那一份逐行全匹配正则）。
    是就返回 (heredoc 结束标记或 "", 是不是 <<-, 这行之后 shell 所在的目录, 参数原文, 匹配到的子命令)，不是返回 None。
    act、merge 严禁 heredoc（term 非空直接不认）。"""
    m = head.fullmatch(line)
    if not m: return None
    op = m.group(3)
    term = m.group(7) or ""
    if op in ("act", "merge") and term: return None
    here = os.path.dirname(os.path.dirname(_real(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py 在它上一层
    base = os.path.join(cwd, os.path.expanduser(_unq(m.group(1)))) if m.group(1) else cwd   # cd 之后的行在新目录里跑
    p = os.path.expanduser(_unq(m.group(2)))
    if os.path.basename(p) != "tasks.py" or _real(os.path.join(base, p)) != _real(os.path.join(here, "tasks.py")): return None
    return term, bool(m.group(5)), base, m.group(4) or "", op

def _only_lines(cmd, cwd, head, bad_flags=()):
    """整条 Bash 只由 head 认的命令组成（可以几条连着写，各带各的 heredoc）；参数词命中 bad_flags 开头的一律不认。
    act 另加 ACT_BAD_FLAGS（--file/--spec/--register 及其 = 写法）。"""
    lines, i, n, cwd = (cmd or "").split("\n"), 0, 0, cwd or os.getcwd()
    while i < len(lines):
        if not lines[i].strip(): i += 1; continue
        r = _one(lines[i], cwd, head)
        if r is None: return False
        term, dash, cwd, args, op = r
        flags = bad_flags + (ACT_BAD_FLAGS if op == "act" else ())
        if flags and any(_unq(w).startswith(flags) for w in re.findall(WORD, args)): return False
        n, i = n + 1, i + 1
        if term:   # 跟 bash 一样：结束标记得独占一整行，只有 <<- 能在前面有制表符
            while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != term: i += 1
            if i == len(lines): return False   # 没有结束标记：后面的都会被当成标准输入以外的东西，不认
            i += 1
    return n > 0

def control_cmd(cmd, cwd):
    """整条 Bash 只由通道命令组成（可以几条连着写，各带各的 heredoc；实测模型常把交回和交接写在同一次里）。"""
    return _only_lines(cmd, cwd, HEAD)

def service_cmd(cmd, cwd):
    """整条 Bash 只由本实例 tasks.py 的纯服务通道子命令组成（可选 cd <WORD> &&、可选带引号结束标记的 heredoc，逐行全匹配）：
    严禁 ; && || | 重定向、命令替换、$VAR、通配符；参数里带 --from-file/--body-file/--secret-file 的一律不认，箱外命令绝不读任意本地文件。
    act、merge 都禁 heredoc；act 另禁 --file/--spec/--register（ACT_BAD_FLAGS）。"""
    return _only_lines(cmd, cwd, SERVICE_HEAD, SERVICE_FILE_FLAGS)

# 非 Claude 的四家：角色禁用的能力盖住这次调用，排在放行服务通道命令之前（#199）。角色禁用 shell 时五家一律连通道命令也拦：
# Claude Code 的原生 --disallowedTools 带着 Bash，整个工具发不出去；agy、Devin、Pi 的适配器进护栏之前就按角色拒；ZCode 在这里判。
# 内置角色都不禁 shell。表：ZCode 在 YB_ROLE_DENY，别家在各自的 YB_<家>_DENY；工具名、能力名、组名都认。
deny_src = os.environ.get("YB_ROLE_DENY") or os.environ.get(("YB_" + harness.upper() + "_DENY") if harness else "YB_ROLE_DENY") or ""
if harness and pc and cap and cap in pc._deny_capabilities(deny_src): block(tr("scope.role_deny", cap=cap))

if tool == "Bash" and control_cmd((data.get("tool_input") or {}).get("command", ""), data.get("cwd")):
    ok(SERVICE_MARK if needs_shell_box() else "")

if pc and cap == pc.SCOPE_EXPAND:
    if not request_scope_ok(sc, cwd, cfg): block(tr("scope.request_outside"))
    ok()

# Claude 的默认成员保持升级前行为：默认范围不做成员级工具白名单和读边界。
if not sched and is_default_scope(sc) and not harness:
    ok()

if not sched and is_default_scope(sc):
    if not default_native_allowed(sc): block(tr("scope.unmapped_default", harness=harness, tool=native_tool))
    ok()

if harness and cap:
    state = pc.mapping_state(harness, cap) if cap in pc.CAPS_V1 else "none"
    if state != "tools": block(tr("scope.not_wired", harness=harness, tool=native_tool))

if not cap:
    block(tr("scope.unknown_tool", tool=native_tool))

if review_scope(sc) and cap not in ("fs.read.file", "fs.search.content", "fs.search.path", "fs.search.list"):
    block(tr("scope.review_deny", cap=cap))

caps = set(scope_caps(sc))
if cap == "mcp.use":
    if "mcp.use" not in caps: block(tr("scope.mcp_deny"))
    ok()   # 具体服务器仍由 mcp_guard 按范围名单判定

if cap not in caps:
    who = T('定时任务 {0}', sc['schedule']) if sc.get("schedule") else T('成员 {0}', sc.get('member_name') or sc['member']) if sc.get("member") else T('这个任务')
    block(T('{0} 的权限范围里没有 {1}（范围-工具：{2}）。要加，请创建者改范围。交回、进展这类跟服务说话的命令照常能跑：python3 实例的 tasks.py handback …，几条这类命令可以连着写，但不能夹别的命令。', who, tool, ' '.join(sorted(caps)) or T('空')))

# 带范围成员的 shell 命令行不许直接碰 .git 元数据（heredoc 正文已经剥掉，通道命令在前面单独放行）。
# 这一层按词法尽力判；路径写法和 shell 花样认不全时不往宽放。git 命令自己内部读写 .git 不在这条命令行里出现，不受影响。
if cap == "shell.exec" and (sc.get("enforce_read") or sc.get("profile") == "scoped" or sched) and shell_touches_git_metadata(str(judge.get("command") or "")):
    block(tr("scope.git_metadata"))

# 带限定的 shell（Bash(git:*)）：范围-工具里只有带限定的 shell、没有整个 Bash 时，整条命令必须是落在限定里的一条简单命令。
# claude 原生认这条规则；agy、ZCode、Devin、Pi 自己不认——五家在实例护栏这一层同一个判法（各家的钩子入口都先过这里），
# 拦截原话点明是哪条限定、第一个越界的词。以前这里只判“有没有 shell 能力”，限定被当成整个 Bash 放行。
qualifier = shell_qualifier_miss(sc, str(judge.get("command") or ""), raw=str(ti.get("command") or ""), cwd=cwd) if cap == "shell.exec" else ("", "")
if qualifier[0]:
    _state = pc.shell_scope_rules(sc.get("tools")) if pc else {"qualified": []}
    _who = T('定时任务 {0}', sc['schedule']) if sc.get("schedule") else T('成员 {0}', sc.get('member_name') or sc['member']) if sc.get("member") else T('这个任务')
    _rules = " ".join("Bash(" + x + ")" for x in _state["qualified"])
    if qualifier[1]: block(tr("scope.shell_qualifier_unknown", who=_who, rules=_rules))
    block(tr("scope.shell_qualifier", who=_who, rules=_rules, head=qualifier[0]))

# 写边界（#199）：带范围的权限给了写，也只许写工作目录和项目仓库。以前这一层只判能力，项目外的路径（~/.bashrc 这类）钩子放行、靠沙箱兜底，
# agy、Devin 不进沙箱就真写成了。现在五家在钩子层同拦；有沙箱的照旧进沙箱，两层都在。
if paths and (sc.get("enforce_read") or sc.get("profile") == "scoped" or sched) and cap in WRITE_CAPS:
    for p in paths:
        if path_has_git_component(p): block(tr("scope.git_metadata"))
        if not write_boundary_ok(p, sc, cwd): block(tr("scope.write_boundary", path="".join(c if c.isprintable() else "?" for c in p)[:200]))

if paths and (sc.get("enforce_read") or sc.get("profile") == "scoped" or sched) and cap in ("fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list"):
    for p in paths:
        if not read_boundary_ok(p, sc, cwd, cfg): block(read_boundary_deny(p, sc))

# 带范围成员的 shell 读边界：读的路径在宿主上真存在（或进程在 bwrap 箱里，带 YB_IN_BOX=1，箱内看不到未挂载的宿主路径）、不在工作树和已批准读范围里、
# 也不是凭据/私密/系统目录，当场按 Read 同口径拒绝（给申请命令）。
# 靠钩子把 shell 改写进 bwrap 的家（agy、Devin，P1b MR6，进程带 YB_SHELL_BOX）不在这里按文本提前整拦，交给改写层的强边界挡；
# 带范围成员（五家）的开工提示 tasks.scope_box_note 已写明项目外路径看不到或会被拦、要读怎么申请。
if shell_read_boundary_on():
    shell_read_boundary_deny(shell_hits, sc, cwd, cfg, inst)

ok(SERVICE_MARK if tool == "Bash" and needs_shell_box() and service_cmd((data.get("tool_input") or {}).get("command", ""), data.get("cwd")) else "")
