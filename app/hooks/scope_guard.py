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
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import fnmatch, functools, json, os, re, shlex, sys, time, unicodedata
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

def _real(p):
    """解软链的唯一入口。/proc/<别人的进程>/cwd 这类软链没权限解（PermissionError）：钩子解不开，命令本身也读不过去，
    按字面路径判，不让整条判定崩掉、把命令按“护栏没跑成”拦下。"""
    try: return os.path.realpath(p)
    except OSError: return os.path.normpath(os.path.abspath(p))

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

def is_box_spec(sc):
    """只为搭沙箱写的范围（BoxSpec）：精确的旧空范围，或者新写法（box_only 为真、没有工具名单、三个名单都空）。形状差一点都不算，下面照权限范围判。"""
    if not isinstance(sc, dict): return False
    return sc == {"read": [], "actions": [], "devices": []} or (sc.get("box_only") is True and "tools" not in sc and "caps" not in sc
                                                               and all(sc.get(k) == [] for k in ("read", "actions", "devices")))

_PC = []

def _pc():
    """实例根目录的能力词表（permcaps.py）：按文件路径取一次。读不到返回 None，调用方按最窄处理。"""
    if not _PC:
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，词表在它上一层
        try:
            spec = importlib.util.spec_from_file_location("fcb_permcaps_scope_guard", os.path.join(root, "permcaps.py"))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _PC.append(m)
        except Exception: _PC.append(None)
    return _PC[0]

_I18N = []

def _i18n():
    """实例根目录的 i18n.py 按文件路径取一次；读不到返回 None，调用方按失败关闭处理。"""
    if not _I18N:
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            spec = importlib.util.spec_from_file_location("fcb_i18n_scope_guard", os.path.join(root, "i18n.py"))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _I18N.append(m)
        except Exception: _I18N.append(None)
    return _I18N[0]

_WFPATH = []

def _wfpath():
    """实例根目录的 wfpath.py 按文件路径取一次；读不到返回 None，公共运行时名单按空处理（失败关闭）。"""
    if not _WFPATH:
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            spec = importlib.util.spec_from_file_location("fcb_wfpath_scope_guard", os.path.join(root, "wfpath.py"))
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _WFPATH.append(m)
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

def is_default_scope(sc):
    """默认成员的范围：v2 头写全（版本 2、词表版本在册、冻结号），profile 是 default、caps 是 *，不带读边界和工具名单。"""
    if not isinstance(sc, dict) or sc.get("profile") != "default" or sc.get("caps") != "*" or sc.get("read") or sc.get("tools") or sc.get("enforce_read"): return False
    pc = _pc()
    if not pc or sc.get("scope_version") != 2 or sc.get("caps_catalog") not in pc.CAPS_CATALOGS: return False
    return isinstance(sc.get("freeze_id"), str) and bool(sc["freeze_id"])

def scope_harness(sc):
    """这一次调用属于哪家非 Claude harness。优先认服务开工时写进环境的 YB_HARNESS；直接喂钩子的范围文件用冻结时写下的 harness。"""
    pc = _pc()
    h = str(os.environ.get("YB_HARNESS") or sc.get("harness") or "").strip().lower()
    return h if pc and h in pc.HARNESS_NAMES and h != "claude" else ""

def scope_caps(sc):
    """范围文件给出的原子能力。v2 直接按冻结词表展开；旧 tools 严格翻译，大小写和别名不归一；翻译不了按空处理（失败关闭）。
    手写 scope 里 caps 与 tools 并存时，tools 里升级前留下的无效限定（Read(/x)、Bash()）照旧不认：它对应的能力没有别的有效写法给过，就从 caps 里也扣掉。"""
    pc = _pc()
    if not pc: return []
    if sc.get("profile") == "default" and not is_default_scope(sc): return []
    if "caps" in sc:
        if sc.get("caps") == "*": return []   # 形状不对的 * 不当全量能力放；默认范围在前面已经单独放行
        caps = pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    elif "tools" in sc:
        caps = pc.translate_legacy_tools([] if sc.get("tools") is None else sc.get("tools"))
        if sc.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")   # 旧范围里已批的具体 MCP 名单不能因能力化变窄
    else:
        return []
    blocked = pc.legacy_spec_blocked_caps(sc.get("tools") or [])
    return [c for c in caps if c not in blocked]

def event_capability(harness):
    """这次事件的中立能力。适配器已经标出的以它为准；否则先查原生名，再接受这家有原生等价物的 Claude 形状。"""
    pc = _pc()
    if not pc: return ""
    marked = str(data.get("yb_capability") or "")
    if marked: return marked
    h = harness or "claude"
    if tool.startswith("mcp__"): return "mcp.use"
    return pc.event_capability(h, native_tool)

def is_internal(cap):
    pc = _pc()
    return pc and cap == pc.INTERNAL_PLAN and tool in pc.INTERNAL_PLAN_TOOLS

def internal_shape_ok():
    """command_status 只查询既有命令：不能借参数表塞进一条新命令。"""
    if tool != "command_status": return True
    ti = data.get("tool_input") or {}
    allowed = {"command_id", "id", "job_id", "pid", "run_id", "wait", "timeout"}
    return isinstance(ti, dict) and all(k in allowed for k in ti)

def config():
    path = os.environ.get("FCB_CONFIG")
    if not path: return {}
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception:
        block(tr("scope.instance_config_unreadable"))

def instance_root(cfg):
    cp = os.environ.get("FCB_CONFIG")
    if cp: return _real(os.path.dirname(os.path.abspath(cp)))
    return _real(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def realpath(p, cwd):
    return _real(os.path.join(cwd, os.path.expanduser(str(p or ""))))

def under(p, root):
    root = _real(os.path.expanduser(str(root or "")))
    return bool(root) and (p == root or p.startswith(root.rstrip(os.sep) + os.sep))

def event_paths(ti, cwd):
    """结构化文件/搜索事件涉及的路径。写类只取目标路径；搜索类凡是像路径的参数都核。
    Glob/find_file_by_name 的 pattern/query 本身也能带目录：取通配符之前那一段按路径核；Grep 的搜索词不是路径。"""
    out = []

    def add(v):
        x = re.split(r"[*?\[{]", str(v), 1)[0]
        if x.startswith(("/", "~")) or ".." in x.split("/"): out.append(realpath(x, cwd))

    for k in ("file_path", "path", "notebook_path"):
        if isinstance(ti.get(k), str) and ti.get(k): out.append(realpath(ti[k], cwd))
    if tool in ("Grep", "Glob", "LS"):
        content_keys = {"pattern", "regex", "query"} if tool == "Grep" else set()
        for k, v in ti.items():
            if k in content_keys or k in ("file_path", "path", "notebook_path") or not isinstance(v, str): continue
            add(v)
    if not out and tool in ("Read", "Grep", "Glob", "LS", "NotebookRead"): out.append(_real(cwd))
    return out

_CRED_FALLBACK = (".claude", ".claude.json", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                  ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                  ".azure", ".aliyun", ".tccli", ".huaweicloud", ".google", ".boto", ".config/gcloud", ".oci", ".terraform.d",
                  ".gemini", ".local/share/devin", ".codex", ".pi")

def _cred_home_names():
    """home 下凭据类名字的唯一清单（secfix E）：wfpath.CREDENTIAL_HOME_NAMES，tasks.CRED、grants.NEVER_HOME 同一份。
    钩子沙箱里 wfpath 读不到时用内嵌兜底（和清单同步，只许多不许少）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "CREDENTIAL_HOME_NAMES", None) or _CRED_FALLBACK)

_CLAUDE_READABLE_FALLBACK = ("skills", "commands", "agents", "plugins/cache", "plugins/marketplaces", "claude.md")

def _claude_readable_names():
    """~/.claude 下给智能体读的说明：唯一清单是 wfpath.CLAUDE_READABLE，读不到时用内嵌兜底。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "CLAUDE_READABLE", None) or _CLAUDE_READABLE_FALLBACK)

_GEMINI_READABLE_FALLBACK = ("GEMINI.md", "skills", "antigravity-cli/skills", "antigravity-cli/builtin")

def _gemini_readable_names():
    """~/.gemini 下只读放行的技能/说明：唯一清单是 wfpath.GEMINI_READABLE，读不到时用内嵌兜底。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    return tuple(getattr(w, "GEMINI_READABLE", None) or _GEMINI_READABLE_FALLBACK)

@functools.lru_cache(maxsize=16)
def _gemini_readable_roots(home):
    files, dirs = [], []
    for b in _home_forms(home, ".gemini"):
        for n in _gemini_readable_names():
            d = os.path.normpath(os.path.join(b, *n.split("/"))).casefold()
            (files if n == "GEMINI.md" else dirs).append((d, n == "GEMINI.md"))
    return tuple(files), tuple(dirs)

def _gemini_readable_path(p, home):
    """真实路径 p（调用方已解软链，这里再 realpath 一次防直接传入未解路径）是不是 ~/.gemini 的只读技能/说明白名单。"""
    q = os.path.normpath(_real(str(p or ""))).casefold()
    files, dirs = _gemini_readable_roots(home)
    if any(q == d for d, _exact in files): return True
    return any(q == d or q.startswith(d + os.sep) for d, _exact in dirs)

def _own_agy_spill(p, home):
    """这次工具调用自己的 agy 会话落盘工具输出（agents.py 的 _agy_own_spill 同形）：只读工具、会话号干净、
    真实路径在 ~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps/ 下且不是 steps 目录本身；别的方式拒。"""
    if tool not in ("Read", "NotebookRead"): return False
    sid = str((data or {}).get("session_id") or "")
    if not sid or sid in (".", "..") or any(c and c in sid for c in (os.sep, os.altsep, "\0")): return False
    gem = _real(os.path.join(home, ".gemini"))
    steps = os.path.join(gem, "antigravity-cli", "brain", sid, ".system_generated", "steps")
    q = _real(str(p or ""))
    return bool(steps and q != steps and under(q, steps) and _real(steps) == steps)

def _cred_home():
    return _real(os.path.expanduser("~"))

def _home_forms(home, name):
    """同 wfpath.home_forms（钩子沙箱里可能读不到那份）：本来的路径，自己是软链时再加真实落点；落点是家目录或它的上级时不加。"""
    d = os.path.join(home, name); real = _real(d)
    if real == d or under(home, real): return (d.casefold(),)
    return (d.casefold(), real.casefold())

@functools.lru_cache(maxsize=16)
def _cred_prefixes(home):
    """一次钩子进程里的凭据前缀：home_forms 只在进进程时解一次，长命令的每个路径词不再反复 realpath 同一份清单。"""
    readable = tuple(os.path.join(b, x) for x in _claude_readable_names() for b in _home_forms(home, ".claude"))
    protected = tuple(d for x in _cred_home_names() for d in _home_forms(home, x))
    hq = os.path.normpath(home).casefold().rstrip(os.sep) + os.sep
    external = tuple(d for d in protected if not (d == hq.rstrip(os.sep) or d.startswith(hq)))
    return readable, protected, external

_OWN_CLAUDE_PROJECTS = {}

def _own_claude_project(w, home):
    """这次钩子进程（一份 stdin）认出的 Claude projects 工作目录；长命令逐个路径判定时不为每个词重认。"""
    if home not in _OWN_CLAUDE_PROJECTS:
        if len(_OWN_CLAUDE_PROJECTS) > 8: _OWN_CLAUDE_PROJECTS.clear()
        _OWN_CLAUDE_PROJECTS[home] = w.claude_hook_project(data, home)
    return _OWN_CLAUDE_PROJECTS[home]

def _own_claude_output(p, home):
    """这次会话自己的 Claude 后台子任务输出/工具结果。形状判定只有 wfpath 一份：结构化读和 Bash 都走它；
    wfpath 读不到时按不是处理（只会多拦）。"""
    w = _wfpath()
    return bool(w and w.claude_output_in_project(p, _own_claude_project(w, home)))

def _own_claude_session_dir(p, home):
    """这次会话自己的会话目录本身，或它的 subagents/、tool-results/。只用于“当前目录不是自己就读了什么”的判断；
    目录里的每个相对路径仍按真实落点另判。"""
    w = _wfpath()
    if not w: return False
    project, session = _own_claude_project(w, home), w.claude_hook_session(data, home)
    if not project or not session: return False
    root = os.path.normpath(os.path.join(_real(project), session)).casefold()
    q = os.path.normpath(str(p or "")).casefold()
    return q in (root, root + os.sep + "subagents", root + os.sep + "tool-results")

def in_cred_dir(p, home=None, read=False):
    """路径是不是落在 home 下的凭据目录/文件里。整段路径大小写不敏感（家目录在不分大小写的文件系统上时 ~/.SSH 就是 ~/.ssh）；
    名字后面必须是结尾或分隔符（.claude.json 是单独一个清单项，不靠 ~/.claude 盖住）。read=True 是只读：~/.claude 下的技能这类说明、
    这次会话所在工作目录自己的后台子任务输出/工具结果不算。p 要先 realpath。"""
    home = home or _cred_home()
    q = os.path.normpath(str(p or "")).casefold()
    readable, protected, external = _cred_prefixes(home)
    hq = os.path.normpath(home).casefold().rstrip(os.sep) + os.sep
    if read and any(q == d or q.startswith(d + os.sep) for d in readable): return False
    if read and _gemini_readable_path(p, home): return False
    if read and _own_claude_output(p, home): return False
    if read and _own_agy_spill(p, home): return False
    if not q.startswith(hq):
        return any(q == d or q.startswith(d + os.sep) for d in external)
    return any(q == d or q.startswith(d + os.sep) for d in protected)

def _in_gemini_dir(p, home):
    """路径是不是落在 ~/.gemini（只读说明/技能和凭据目录）：读按白名单放行，写也拦。"""
    q = os.path.normpath(_real(str(p or ""))).casefold()
    return any(q == d or q.startswith(d.rstrip(os.sep) + os.sep) for d in _home_forms(home, ".gemini"))

def _instance_private(p, inst, read=False):
    """实例里不给读的路径形状：配置、状态、日志、项目密钥、钩子，以及 releases/、current 下的代码脚本。
    read=True 时 releases/<版本>/docs-agent、releases/<版本>/workflows 是给智能体读的产品说明和内置工作流（实例根下的同名软链指向这里），不算私密。
    实例根目录本身和 chat-ws/、守则.md、roles/、prompts/ 这类文档/运行工作区不在这里算私密；写边界照旧由 instance_policy 的 WRITE_CAPS 按 under(p, inst) 拦。"""
    if not inst: return False
    root = _real(inst)
    q = _real(str(p or ""))
    if not q or not under(q, root): return False
    base = os.path.basename(q)
    if base == ".env" or base.startswith(".env."): return True
    for name in ("config.json", "state", "logs", "project-secrets", "hooks"):
        if under(q, os.path.join(root, name)): return True
    rel_root = _real(os.path.join(root, "releases"))
    cur_root = _real(os.path.join(root, "current"))
    for base, offset in ((rel_root, 1), (cur_root, 0)):
        if not under(q, base): continue
        if not read: return True
        rel = os.path.relpath(q, base)
        segs = [] if rel == "." else rel.split(os.sep)
        if len(segs) > offset and segs[offset] in ("docs-agent", "workflows"): return False
        return True
    return False

def _instance_private_literal(p, inst):
    """按词面路径判（不解软链）是不是落在实例的私密名字下。实例目录下的 .env、config.json、state、logs、project-secrets、hooks
    是指向实例外的软链时，_instance_private 按解开的落点判就不在实例里了；读它等于读实例外，照实例边界拦。releases/current 不在这里：
    实例根下的同名软链本来就指向实例里，脚本豁免照旧按真实路径判。"""
    if not inst: return False
    q = os.path.normpath(os.path.abspath(str(p or "")))
    inside = lambda x: x == q or q.startswith(x.rstrip(os.sep) + os.sep)   # 只比词面前缀：名字本身是指向实例外的软链时 under 会把它解开
    for root in {os.path.abspath(inst), _real(inst)}:
        if inside(root): break
    else: return False
    base = os.path.basename(q)
    if base == ".env" or base.startswith(".env."): return True
    return any(inside(os.path.join(root, n)) for n in ("config.json", "state", "logs", "project-secrets", "hooks"))

def _instance_release_script(p, inst):
    """真实路径是不是在实例的 releases/ 或 current/ 下（解释器第一个脚本位置只豁免这里的脚本，不豁免配置、状态、凭据这些实例敏感路径）。"""
    if not inst: return False
    q = _real(str(p or ""))
    root = _real(inst)
    return any(under(q, base) for base in (os.path.join(root, "releases"), os.path.join(root, "current")))

def private_shape(p, cfg, inst, read=False):
    """实例通用护栏的私密路径形状：环境/凭据/实例里真正不给读的配置、状态、日志、密钥、钩子和 releases/current 代码（见 _instance_private）。
    所有 harness 的结构化读写同判；read=True 时 ~/.claude 下的技能这类说明和实例 releases 里的 docs-agent/workflows 不算。"""
    base = os.path.basename(p)
    home = _real(os.path.expanduser("~"))
    if base == ".env" or base.startswith(".env."): return True
    fixed = [os.path.join(home, ".config", "we" + "com"), os.path.join(home, ".config", "yonty-bot")]
    fixed += [os.path.expanduser(x) for x in cfg.get("credential_paths") or [] if isinstance(x, str)]
    if any(under(p, x) for x in fixed): return True
    if in_cred_dir(p, home, read): return True
    if _instance_private(p, inst, read): return True
    return False

def search_covers_home(paths):
    """搜索/找文件的根盖住了家目录：根本身是家目录或它的上级（/、/home）。家目录下有凭据目录，从上面搜会把里面的内容搜出来。"""
    home = _cred_home()
    return any(under(home, p) for p in paths)

# Bash 读凭据（secfix E，尽力拦）：钩子只看得到命令文字，写脚本再跑、cd 以后用相对路径、变量拼出来的路径这些拦不住，能拦的是常见读法——
# 会读文件内容的程序和清单里的凭据路径同时出现在一条命令里。每一段都看（管道、分号、命令替换、sh -c/eval、sudo/env/xargs/find -exec 套着的）。
CRED_READERS = frozenset((
    "cat", "tac", "nl", "less", "more", "head", "tail", "bat", "strings", "od", "hexdump", "xxd", "hd", "base64", "base32",
    "uuencode", "uudecode", "cp", "mv", "ln", "dd", "split", "tee", "cut", "paste", "tr", "sort", "uniq", "rev", "fold", "fmt",
    "expand", "shuf", "wc", "diff", "cmp", "comm", "md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum", "iconv",
    "tar", "zip", "unzip", "gzip", "gunzip", "zcat", "bzip2", "xz", "7z", "7za", "rar", "scp", "rsync", "sftp", "curl", "wget",
    "jq", "yq", "xsltproc", "xmlstarlet", "openssl", "gpg", "sops", "vi", "vim", "nvim", "nano", "emacs", "ex", "view",
    "read", "mapfile", "readarray", "python", "python3", "perl", "ruby", "node", "php", "lua", "awk", "sed",
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "pr", "column", "unexpand", "sdiff", "ed", "tsort",
))
CRED_CODE_FLAGS = {"python": "-c", "python3": "-c", "perl": "-e", "ruby": "-e", "node": "-e", "php": "-r", "lua": "-e", "osascript": "-e"}   # 解释器只认带代码参数的
CRED_DEST_LAST = frozenset(("cp", "mv", "ln", "tee", "install"))   # 最后一个操作数是写进去的目标，不是读
CRED_SEARCH = frozenset(("grep", "egrep", "fgrep", "rg", "ag", "ack"))   # 第一个操作数（或 -e 后面）是搜索词，不是路径
CRED_SCRIPT = frozenset(("sed", "awk"))   # 第一个操作数（或 sed 的 -e 后面）是脚本，里面也能读文件（r、getline）
CRED_TAKES = {"-e": "code", "--regexp": "code", "--expression": "code", "-f": "path", "--file": "path", "-F": "path",
              "-K": "path", "--config": "path", "--exclude-from": "path", "--include": "path", "--exclude": "path"}

def _cred_rx(home, names):
    """命令文字里凭据路径的写法：~/名字、~别的用户/名字、$HOME/名字、${HOME}/名字、家目录的绝对路径/名字。文字先 casefold 再搜，
    名字后面是结尾或分隔符。"""
    # ~/.claude、~/.gemini 下给智能体读的说明不算；后面带 .. 的照样算（会绕回登录态）
    docs = r"(?!(?<=\.claude)/(?:" + "|".join(re.escape(n.casefold()) for n in _claude_readable_names()) + r")(?![\w.-])(?![^\s'\"]*\.\.))"
    gm = "|".join(re.escape(n.casefold()) for n in _gemini_readable_names() if n != "GEMINI.md")
    docs += r"(?!(?<=\.gemini)/(?:(?:" + gm + r")(?![\w.-])|gemini\.md(?![\w./-]))(?![^\s'\"]*\.\.))"
    tok = r"(?:~[\w.-]*|\$HOME|\$\{HOME\}|" + re.escape(home.casefold()) + r")/(?:" + "|".join(re.escape(n.casefold()) for n in names) + r")(?![\w.-])" + docs
    return re.compile(r"(?<![\w.~/\\-])" + tok)

def _cred_path_word(w, cwd, home, rx):
    """一个命令词按路径算是不是落在凭据目录里：--选项=路径、if=路径、变量赋值取等号后面；~、$HOME、${HOME} 展开，相对路径按 cwd 算，软链和 .. 解开；
    后面接变量的只看变量前面那截（~/.ssh/$KEY 的目录部分已经定了）；别的变量、命令替换算不出，不算。"""
    s = str(w or "")
    if "\0" in s: return False
    s = s.replace("${HOME}", home).replace("$HOME", home)
    pre = re.split(r"[$`]", s, 1)[0]
    if pre != s: s = pre if pre.endswith("/") else ""
    if "=" in s and not s.startswith(("~", "/")): s = s.split("=", 1)[1]
    if not s: return False
    if rx.match(s.casefold()): return True   # ~别的用户/.ssh：不在本用户的家目录下，也是凭据
    if not (s.startswith(("~", "/", "./", "../")) or "/" in s): return False
    if s.startswith("~"):
        if not s.startswith("~/"): return False   # ~别的用户/…：清单里的路径上面已经判了，其余的落点算不出
        s = os.path.join(home, s[2:].lstrip("/"))   # 留着开头的 / 会被 join 当成绝对路径，家目录就丢了
    return in_cred_dir(_realpath_cached(os.path.join(cwd, s)), home, read=True)

def _proc_sub_as_cmdsub(s):
    """把引号外面的 <(、>( 写成 $(：接着 _extract_substitutions 就会把里面那条命令抽出来递归判（进程替换）。引号里的照旧是文字。"""
    out, q, i = [], "", 0
    while i < len(s):
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < len(s): out.append(s[i:i + 2]); i += 2; continue
            if c == q: q = ""
        elif c in "'\"": q = c
        elif c in "<>" and s.startswith(c + "(", i): out.append("$("); i += 2; continue
        out.append(c); i += 1
    return "".join(out)

def _cred_segments(cmd, segs=None, depth=0):
    """凭据护栏用的分段：一条命令按分隔符切成词列（每段命令词在首位），命令替换、sh -c/eval 里另起的命令递归切。
    用 _lex_shell 的词法，按 bash 语义：# 只在词首是注释，词中间的不算、注释到行尾为止（shlex 会把词中间的 # 当注释，后面几行整段不判）。"""
    if segs is None: segs = []
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, subs = _extract_substitutions(_proc_sub_as_cmdsub(str(cmd or "").replace("${HOME}", _cred_home()).replace("$HOME", _cred_home())))
    _lex_shell(masked, segs)
    for text in subs: _cred_segments(text, segs, depth + 1)
    return segs

_CLAUDE_PRIVATE = (".credentials.json", "settings.json", "settings.local.json", "history.jsonl")   # ~/.claude 里这几个文件还没建出来也算不给读的；别的看真有没有

def _climbs_to_credentials(text, cwd, home):
    """从 ~/.claude 的说明目录（技能这些）用 .. 绕回登录态、设置、会话记录。
    不猜 shell 和代码怎么走，只按先后记下命令里提到的、落在 ~/.claude 里的目录（当前目录也算一个），每个带 .. 的词都从这些目录各算一次落点：
    落到 ~/.claude 本身，或者里面真有的、不给读的东西，就拦。只提到技能里的文件不算进过目录，所以“跑技能脚本、参数是 ../projects/x”照样能用。
    登录态文件名跟 .claude 一起出现，不用 .. 也拦。把 .claude 这个名字拆开、编码拼出来的认不出，照旧是尽力拦的范围。"""
    if ".claude" not in str(text).casefold(): return False
    croot = os.path.join(home, ".claude")
    roots = {croot, os.path.realpath(croot)}
    docs = {n.split("/")[0].casefold() for n in _claude_readable_names()}
    plain = re.sub(r"['\"\\]", "", text.replace("${HOME}", home).replace("$HOME", home))
    words = [w for w in re.split(r"[\s`();|&<>=,+\[\]{}]+", plain) if w]
    says_home = any(w in ("~", home) or w.endswith(("expanduser", "homedir", "Path.home", "environ")) for w in words)

    def rel(p):
        """落在 ~/.claude 里的相对路径（本身是空串），不在里面是 None。"""
        p = os.path.normpath(p)
        for r in roots:
            if p == r: return ""
            if p.startswith(r + os.sep): return p[len(r) + 1:]
        return None

    def private(p):
        r = rel(p)
        if r is None: return False
        head = r.split(os.sep)[0]
        if not head: return True
        if head.casefold() in docs: return False
        if re.search(r"[*?\[]", r): return any(fnmatch.fnmatchcase(n, head.casefold()) for n in _CLAUDE_PRIVATE) or bool(glob.glob(os.path.normpath(p)))
        return head.casefold() in _CLAUDE_PRIVATE or any(os.path.lexists(os.path.join(x, head)) for x in roots)

    bases = []

    def enter(p):
        for q in (os.path.normpath(p), os.path.realpath(p)):
            if q not in bases and len(bases) < 64 and rel(q) is not None and not os.path.isfile(q): bases.append(q)

    enter(cwd)
    seen = bool(bases)
    for w in words:
        if w == "~" or w.startswith("~/"): w = os.path.join(home, w[2:].lstrip("/"))
        parts = w.split("/")
        low = [p.casefold() for p in parts]
        here = os.path.join(cwd, w)
        if ".claude" in low:
            seen = True
            if not os.path.lexists(here) or says_home: enter(os.path.join(croot, *[p for p in parts[low.index(".claude") + 1:] if p != ".."]))   # 代码里拼的：'~' + '/.claude/skills'
        if seen and ".credentials.json" in low: return True
        tails = {w, "/".join(parts[parts.index(".."):])} if ".." in parts else {w}   # x/../y：x 可能是刚建的软链、变量，从 .. 起再算一次
        if ".." in parts and any(private(os.path.join(b, t)) for b in [cwd, *bases] for t in tails): return True
        for b in list(bases):
            for t in tails:
                if not os.path.isabs(t) and os.path.isdir(os.path.join(b, t)): enter(os.path.join(b, t))
        if "/" in w or os.path.islink(here): enter(here)
        if bases: seen = True
    return False

def shell_reads_credentials(cmd, cwd):
    """Bash 命令是不是在读凭据（尽力拦）。cmd 是剥掉 heredoc 正文后的命令文字。读文件的程序和清单里的凭据路径各在一段里出现就算
    （cd ~/.ssh && cat id_rsa、done < ~/.ssh/id_rsa 这类分两段写的也在内）。切不开的时候，文字里出现凭据路径就按读处理（失败关闭）。
    当前目录本身在凭据目录里时（上一步 cd 进去的），有读文件的命令就算读。"""
    home, names = _cred_home(), _cred_home_names()
    rx, text = _cred_rx(home, names), str(cmd or "")
    cwd_in = in_cred_dir(os.path.realpath(cwd), home, read=True)
    folded = text.casefold()
    # 命令文字里没有任何路径写法、家目录/转义，也不提凭据目录名（且当前目录不在凭据里）：不可能读到凭据，跳过逐段解析
    if (not cwd_in and "/" not in text and "~" not in text and "\\" not in text
            and not any(str(n).casefold() in folded for n in names)):
        return False
    try: segments = _cred_segments(text)
    except ValueError: return bool(rx.search(folded))   # 切不开：失败关闭
    state = {"reader": False, "hit": False}

    def path_word(w, loose=False):
        """loose：这段不是读文件的程序，只是带着路径（cd、赋值、变量）；带空格的词是文字，不算路径。"""
        if loose and re.search(r"\s", w): return False
        if _cred_path_word(w, cwd, home, rx): state["hit"] = True

    def walk(seg, depth=0):
        if depth > 12: raise ValueError("command launchers are nested too deeply")
        seg = _strip_control(list(seg))
        i = _skip_assignments(seg)
        for w in seg[:i]: path_word(w, loose=True)
        seg = seg[i:]
        if not seg or "\0" in seg[0]: return
        if "/" in seg[0] and rx.search(seg[0].casefold()): state["hit"] = True   # 命令词里带着凭据路径（T=~/.ssh/x 赋值、/home/u/.ssh/evil.sh）
        cmdword = os.path.basename(seg[0]).casefold()
        interp = CRED_CODE_FLAGS.get(cmdword)
        reader = cmdword in CRED_READERS and not (interp and interp not in seg[1:])
        if seg[0].casefold() in ("source", ".") or cmdword == "source": reader = True   # source/. 会把文件当 shell 读进来
        if cmdword == "git":
            gi = _git_subcommand_index(seg)
            if gi is not None and seg[gi] in ("grep", "diff") and "--no-index" in seg[gi + 1:]: reader = True   # --no-index 让 git 直接读仓库外文件
        state["reader"] = state["reader"] or reader
        args = seg[1:]
        take, first = "", True
        last = next((k for k in range(len(args) - 1, -1, -1) if not args[k].startswith("-")), -1)
        for k, w in enumerate(args):
            if reader and interp: state["hit"] = state["hit"] or bool(rx.search(w.casefold()))
            if take:
                kind, take = take, ""
                if kind == "code": state["hit"] = state["hit"] or (cmdword in CRED_SCRIPT and bool(rx.search(w.casefold())))
                else: path_word(w, loose=not reader)
                continue
            if w in CRED_TAKES: take = CRED_TAKES[w]; continue
            if w.startswith("-"): path_word(w, loose=not reader); continue
            if first and cmdword in CRED_SEARCH | CRED_SCRIPT:
                first = False
                if cmdword in CRED_SCRIPT: state["hit"] = state["hit"] or bool(rx.search(w.casefold()))
                continue
            first = False
            if cmdword in CRED_DEST_LAST and k == last: continue
            path_word(w, loose=not reader)
        idx, nested = _launcher_inner(seg)
        for k in idx:
            if seg[k:]: walk(seg[k:], depth + 1)
        for t in nested:
            for s2 in _cred_segments(t): walk(s2, depth + 1)

    try:
        for seg in segments: walk(seg)
    except ValueError: return bool(rx.search(text.casefold()))   # 外壳套得太深：和切不开一样，文字里有凭据路径才拦
    return state["reader"] and (state["hit"] or cwd_in or _climbs_to_credentials(text, cwd, home))

_CRED_LIMIT = 64   # 不确定的分支最多保留多少个可能的当前目录；一个变量最多保留多少个可能的值
_CRED_WORD_LIMIT = 64   # 一个词展开出来的组合上限：两个不确定变量也不乘出组合爆炸
_LIT_DOLLAR = "\x01"   # 单引号/反斜杠里的字面 $
_LIT_TILDE = "\x02"   # 引号/反斜杠保护住的字面 ~

# 凭据路径例外表：粗规则说碰了凭据时，命令里每一处凭据路径都要被新分析器认出来并归进下面某一类，才放行。
CRED_EXCEPTIONS = {
    "login_option": "login only: ssh/scp/sftp -i/-F/-o (programs launched by ProxyCommand are judged as nested commands), ssh key in rsync -e/--rsh",
    "name_only": "name and metadata only: ls/stat/du/readlink/test/[ -e -f ]/find listing; non-reading cd/assignment",
    "protected_tilde": "~ protected by quotes or backslash and never re-expanded by shell or expanduser",
    "own_session": "this session's subagents/ and tool-results/, read-only",
    "outside_credentials": "resolved with real cwd outside credentials (including readable ~/.claude docs)",
    "plain_text": "commit message, text-sink heredoc body, echo/printf",
}


def _cred_exc(hits, kind):
    if kind not in CRED_EXCEPTIONS: raise ValueError("unknown credential exception " + kind)
    hits["exc"].add(kind)


def _shell_path_text(w, home):
    s = str(w or "")
    if "\0" in s: return ""
    s = s.replace("${HOME}", home).replace("$HOME", home)
    pre = re.split(r"[$`]", s, maxsplit=1)[0]
    if pre != s: s = pre if pre.endswith("/") else ""
    if "=" in s and not s.startswith(("~", "/")): s = s.split("=", 1)[1]
    return s
def _apply_virtual_links(p, links):
    out = str(p or "")
    for _ in range(8):
        best = ""
        for link, targets in (links or {}).items():
            if not targets: continue
            base = link.rstrip(os.sep) or os.sep
            if (out == base or out.startswith(base.rstrip(os.sep) + os.sep)) and len(base) > len(best): best = base
        if not best: return out
        target = (links.get(best) or [""])[0]
        if not os.path.isabs(target): target = os.path.join(os.path.dirname(best), target)
        out = target + out[len(best):]
    return out
@functools.lru_cache(maxsize=32768)
def _realpath_cached(p): return _real(p)
@functools.lru_cache(maxsize=8192)
def _isdir_cached(p): return os.path.isdir(p)
@functools.lru_cache(maxsize=32768)
def _lexists_cached(p): return os.path.lexists(p)
def _realpath_shell(p):
    parent, leaf = os.path.split(p)
    if leaf and leaf not in (".", ".."):
        q = os.path.join(_realpath_cached(parent), leaf)
        if not _lexists_cached(q): return q
    return _realpath_cached(p)
def _resolve_shell_path(s, cwd, home, need_sep=True, links=None):
    if not s: return ""
    if need_sep and not (s.startswith(("~", "/", "./", "../")) or "/" in s): return ""
    if s == "~": s = home
    elif s.startswith("~"):
        if not s.startswith("~/"): return ""   # ~别的用户/…：落点算不出
        s = os.path.join(home, s[2:].lstrip("/"))   # 留着开头的 / 会被 join 当成绝对路径，家目录就丢了
    p = os.path.join(cwd, s)
    if links: p = _apply_virtual_links(p, links)
    return _realpath_shell(p)
def _shell_tokens(text, home):
    s = str(text or "")
    out, cur, cur_nested, started, i = [], [], [], False, 0
    def endword():
        nonlocal cur, cur_nested, started
        if started: out.append(("word", "".join(cur), list(cur_nested)))
        cur, cur_nested, started = [], [], False
    def emit(kind, val):
        endword(); out.append((kind, val, []))
    while i < len(s):
        c = s[i]
        if c in " \t\r": endword(); i += 1; continue
        if c == "\n": emit("op", ";"); i += 1; continue
        if c == "#" and not started:
            endword(); j = s.find("\n", i + 1); i = len(s) if j < 0 else j; continue
        if not started and c.isdigit():
            j = i
            while j < len(s) and s[j].isdigit(): j += 1
            if j < len(s) and s[j] in "<>":
                op = next((o for o in ("&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<") if s.startswith(o, j)), "")
                if op: emit("redir", s[i:j] + op); i = j + len(op); continue
        if c in ";&|":
            endword()
            op = next((o for o in ("&>>", "&>", "&&", "||", ";;", "|&") if s.startswith(o, i)), c)
            emit("redir" if op in ("&>", "&>>") else "op", op); i += len(op)
            continue
        if c in "()": emit("op", c); i += 1; continue
        if c in "{}" and not started and (i + 1 == len(s) or s[i + 1] in " \t\r\n;&|"): emit("op", c); i += 1; continue
        if c in "<>":
            if i + 1 < len(s) and s[i + 1] == "(":
                r = _scan_dollar_sub(s, i)
                if not r: raise ValueError("unclosed process substitution")
                inner, i = r; cur.append("\0"); cur_nested.append(inner); started = True; continue
            endword()
            op = next((o for o in ("<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<") if s.startswith(o, i)), c)
            emit("redir", op); i += len(op); continue
        if c == "\\":
            if i + 1 >= len(s): raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            cur.append(_LIT_DOLLAR if s[i + 1] == "$" else _LIT_TILDE if s[i + 1] == "~" else s[i + 1]); started = True; i += 2; continue
        if c == "~" and i + 1 < len(s) and s[i + 1] in "\\'\"":
            cur.append(_LIT_TILDE); started = True; i += 1; continue
        if c == '"' or (c == "$" and i + 1 < len(s) and s[i + 1] == '"'):
            if c == "$": i += 1
            i += 1; buf = []
            while i < len(s):
                ch = s[i]
                if ch == '"': i += 1; break
                if ch == "\\" and i + 1 < len(s):
                    nxt = s[i + 1]
                    if nxt == "\n": i += 2; continue
                    if nxt in '\\"$`':
                        buf.append(_LIT_DOLLAR if nxt == "$" else nxt); i += 2; continue
                    buf.append(ch); i += 1; continue
                if ch == "$" and s.startswith("$((", i):
                    r = _scan_arith(s, i)
                    if not r: raise ValueError("unclosed arithmetic expansion")
                    inner, i = r; buf.append("\0")
                    _masked, subs = _extract_substitutions(inner)
                    cur_nested.extend(subs); continue
                if ch == "$" and i + 1 < len(s) and s[i + 1] == "(":
                    r = _scan_dollar_sub(s, i)
                    if not r: raise ValueError("unclosed command substitution")
                    inner, i = r; buf.append("\0"); cur_nested.append(inner); continue
                if ch == "`":
                    r = _scan_backtick(s, i)
                    if not r: buf.append("`"); i += 1; continue   # 双引号正则里未配对的字面反引号（bash 本身也跑不起来）：按文字，不把整条命令拆炸
                    inner, i = r; buf.append("\0"); cur_nested.append(inner.replace("\\`", "`")); continue
                buf.append(_LIT_TILDE if ch == "~" else ch); i += 1
            else: raise ValueError("unclosed quote")
            cur.append("".join(buf)); started = True; continue
        if c == "'" or (c == "$" and i + 1 < len(s) and s[i + 1] == "'"):
            ansi, qpos = c == "$", i + 1 if c == "$" else i
            r = _scan_quote(s, qpos)
            if not r: raise ValueError("unclosed quote")
            raw, cooked, end, qsub = r
            if ansi: cooked = _ansi_cooked(raw)
            cooked = cooked.replace("$", _LIT_DOLLAR)
            cur.append(cooked.replace("~", _LIT_TILDE)); started = True; i = end; continue
        if c == "$" and s.startswith("$((", i):
            r = _scan_arith(s, i)
            if not r: raise ValueError("unclosed arithmetic expansion")
            inner, i = r; cur.append("\0")
            _masked, subs = _extract_substitutions(inner)
            cur_nested.extend(subs); started = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            r = _scan_dollar_sub(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; cur.append("\0"); cur_nested.append(inner); started = True; continue
        if c == "`":
            r = _scan_backtick(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; cur.append("\0"); cur_nested.append(inner.replace("\\`", "`")); started = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "{":
            r = _scan_parameter(s, i)
            if not r: raise ValueError("unclosed parameter expansion")
            inner, i = r
            cur.append("${" + inner + "}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", inner) else "\0")
            started = True
            _masked, subs = _extract_substitutions(inner)
            cur_nested.extend(subs); continue
        cur.append(c); started = True; i += 1
    endword()
    return out
def _parse_shell_items(tokens, pos=0, closer=""):
    items, words, redirs, pending = [], [], [], ""
    def flush():
        nonlocal words, redirs, pending
        if words or redirs:
            items.append(("cmd", {"words": list(words), "redirs": list(redirs)}))
        words, redirs, pending = [], [], ""
    while pos < len(tokens):
        kind, val, nested = tokens[pos]
        if kind == "word":
            if pending: redirs.append((pending, val, nested)); pending = ""
            else: words.append((val, nested))
            pos += 1; continue
        if kind == "redir": pending = val; pos += 1; continue
        if val in ("(", "{"):
            flush()
            child, pos = _parse_shell_items(tokens, pos + 1, ")" if val == "(" else "}")
            items.append(("group", "subshell" if val == "(" else "brace", child)); continue
        if val in (")", "}"):
            if val == closer:
                flush(); return items, pos + 1
            flush(); items.append(("op", ";")); pos += 1; continue   # case 的模式括号这类：保守地只当分隔
        flush(); items.append(("op", val)); pos += 1
    flush()
    return items, pos
def _cwd_norm(p): return os.path.normpath(os.path.abspath(os.path.expanduser(str(p or os.getcwd()))))
def _uniq_paths(paths, limit=_CRED_LIMIT):
    out = []
    for p in paths:
        if p and p not in out and len(out) < limit: out.append(p)
    return out
def _cwd_state(cwd): return {"cwds": [_cwd_norm(cwd)], "prevs": [], "stack": [], "vars": {}, "links": {}}
def _state_copy(st):
    return {"cwds": list(st["cwds"]), "prevs": list(st["prevs"]), "stack": [list(x) for x in st["stack"]],
            "vars": dict(st.get("vars") or {}), "links": {k: tuple(v) for k, v in (st.get("links") or {}).items()}}
def _uniq_values(values, limit=_CRED_LIMIT):
    out = []
    for x in values:
        if x not in out and len(out) < limit: out.append(x)
    return out
def _state_merge(dst, src):
    dst["cwds"] = _uniq_paths(dst["cwds"] + src["cwds"])
    dst["prevs"] = _uniq_paths(dst["prevs"] + src["prevs"])
    if len(dst["stack"]) < len(src["stack"]): dst["stack"] = dst["stack"] + [list(x) for x in src["stack"][len(dst["stack"]):]]
    for name, vals in (src.get("vars") or {}).items():
        dst["vars"][name] = tuple(_uniq_values(list((dst.get("vars") or {}).get(name) or ()) + list(vals)))
    for link, targets in (src.get("links") or {}).items():
        dst["links"][link] = tuple(_uniq_values(list((dst.get("links") or {}).get(link) or ()) + list(targets)))
def _state_replace(dst, src):
    dst["cwds"], dst["prevs"], dst["stack"] = list(src["cwds"]), list(src["prevs"]), [list(x) for x in src["stack"]]
    dst["vars"] = dict(src.get("vars") or {})
    dst["links"] = {k: tuple(v) for k, v in (src.get("links") or {}).items()}
def _literal_unknown(w): return not w or "\0" in w or "$" in w or "`" in w or bool(re.search(r"[*?\[]", w))
def _expand_shell_word(w, st, home, limit=_CRED_WORD_LIMIT):
    s = str(w or "")
    if "\0" in s or "`" in s: return None
    if "$" not in s and _LIT_DOLLAR not in s: return [s]
    parts, lit, i = [], [], 0
    def flush():
        if lit: parts.append(("lit", "".join(lit))); lit.clear()
    while i < len(s):
        c = s[i]
        if c == _LIT_DOLLAR: lit.append(_LIT_DOLLAR); i += 1; continue
        if c != "$": lit.append(c); i += 1; continue
        m = re.match(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", s[i:]) or re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)", s[i:])
        if not m: return None
        flush(); parts.append(("var", m.group(1))); i += len(m.group(0))
    flush()
    out = [""]
    for kind, val in parts:
        if kind == "lit":
            out = [x + val for x in out]
            continue
        if val == "HOME": vals = (home,)
        elif val == "PWD": vals = tuple(st.get("cwds") or ()) or None
        else: vals = (st.get("vars") or {}).get(val)
        if vals is None: return None
        vals = list(vals) or [""]
        new = []
        for prefix in out:
            for v in vals:
                if len(new) >= limit: break
                new.append(prefix + v)
            if len(new) >= limit: break
        out = new
    return _uniq_values(out, limit)
def _shell_program_text(text): return str(text or "").replace(_LIT_DOLLAR, "$").replace(_LIT_TILDE, "~")
def _tilde_join(s, base, home):
    if s == "~": s = home
    elif s.startswith("~"):
        if not s.startswith("~/"): return ""
        s = os.path.join(home, s[2:].lstrip("/"))
    return os.path.normpath(s if os.path.isabs(s) else os.path.join(base, s))
_GLOB_SCAN_ENTRIES = 2000   # 一次通配展开最多看多少个目录项
_GLOB_SCAN_SECONDS = 0.5   # 一次通配展开最多花多少秒；到顶就按已经看到的判
_BRACE_LIMIT = 64
def _brace_once(s):
    start, depth, comma = -1, 0, False
    for i, c in enumerate(s):
        if c == "{":
            if depth == 0 and start < 0: start = i
            depth += 1
        elif c == "}" and depth:
            depth -= 1
            if depth == 0 and start >= 0:
                if not comma: return None
                body, parts, cur, nd = s[start + 1:i], [], [], 0
                for ch in body:
                    if ch == "{": nd += 1
                    elif ch == "}" and nd: nd -= 1
                    if ch == "," and nd == 0: parts.append("".join(cur)); cur = []
                    else: cur.append(ch)
                parts.append("".join(cur))
                return s[:start], parts, s[i + 1:]
        elif c == "," and depth == 1: comma = True
    return None
def _path_patternish(s):
    x = str(s or "")
    return bool(re.search(r"[*?\[]", x) or ("{" in x and _brace_once(x)))
def _brace_expand(s, limit=_BRACE_LIMIT):
    out = [str(s or "")]
    for _round in range(8):
        new, grew = [], False
        for x in out:
            one = _brace_once(x)
            if one is None:
                if x not in new: new.append(x)
                continue
            pre, choices, post = one
            for c in choices:
                y = pre + c + post
                if y not in new and len(new) < limit: new.append(y)
            grew = True
            if len(new) >= limit: break
        out = new[:limit]
        if not grew or len(out) >= limit: break
    return out
def _shell_glob_segment(pat, name):
    pat, name = str(pat or ""), str(name or "")
    if name.startswith(".") and not pat.startswith("."): return False
    return fnmatch.fnmatchcase(name.casefold(), pat.casefold())
def _glob_segments(p): return [x for x in os.path.normpath(str(p or "")).split(os.sep) if x]
def _glob_pattern_covers(pat, prefix):
    ps, ts = _glob_segments(pat), _glob_segments(prefix)
    if not ts or len(ps) < len(ts): return False
    return all(_shell_glob_segment(ps[i], ts[i]) for i in range(len(ts)))
def _glob_literal_under(pat, prefix):
    ps, ts = _glob_segments(pat), _glob_segments(prefix)
    return len(ps) >= len(ts) and all(not re.search(r"[*?\[]", ps[i]) and ps[i].casefold() == ts[i].casefold() for i in range(len(ts)))
def _glob_direct_hits(pat, home, target=""):
    readable, protected, _external = _cred_prefixes(home)
    hits = {"credentials": False, "instance_config": False}
    for prefix in protected:
        if not _glob_pattern_covers(pat, prefix): continue
        if any(_glob_literal_under(pat, r) for r in readable): continue   # ~/.claude/skills 这类说明目录本身可读；软链落点靠下面有限展开
        hits["credentials"] = True
        break
    if target and _glob_pattern_covers(pat, target): hits["instance_config"] = True
    return hits
class _GlobBudget:
    def __init__(self, entries=_GLOB_SCAN_ENTRIES, seconds=_GLOB_SCAN_SECONDS):
        self.left, self.deadline, self.stopped = entries, time.monotonic() + seconds, False
    def names(self, base):
        if self.stopped: return []
        out = []
        try:
            with os.scandir(base) as it:
                for ent in it:
                    if self.left <= 0 or time.monotonic() >= self.deadline:
                        self.stopped = True; break
                    self.left -= 1
                    out.append(ent.name)
        except OSError:
            return out   # 目录没权限/边扫边没：按已经看到的判，和 glob 一样不把一个目录的错误炸整条
        return out
def _finite_glob(pat, budget):
    if not pat or not os.path.isabs(pat): return []
    cur = [os.sep]
    for seg in [x for x in os.path.normpath(pat).split(os.sep) if x]:
        if re.search(r"[*?\[]", seg):
            nxt = []
            for base in cur:
                for name in budget.names(base):
                    if _shell_glob_segment(seg, name): nxt.append(os.path.join(base, name))
                if budget.stopped: break
            cur = nxt
        else:
            cur = [os.path.join(base, seg) for base in cur]
        if not cur: break
    return cur
def _glob_word_scan(val, cwds, home, limit=_CRED_LIMIT, target=""):
    val = str(val or "")
    hits = {"credentials": False, "instance_config": False}
    if not _path_patternish(val): return [val], hits
    pats = []
    for base in cwds:
        for alt in _brace_expand(val):
            pat = _tilde_join(alt, base, home)
            if pat and pat not in pats: pats.append(pat)
    for pat in pats:
        direct = _glob_direct_hits(pat, home, target)
        hits["credentials"] = hits["credentials"] or direct["credentials"]
        hits["instance_config"] = hits["instance_config"] or direct["instance_config"]
    budget, normal, interesting = _GlobBudget(), [], []
    for pat in pats:
        for x in _finite_glob(pat, budget):
            if x not in normal and len(normal) < limit: normal.append(x)
            p = _realpath_shell(x)
            hit_cred = in_cred_dir(p, home, read=True)
            hit_conf = bool(target and p == target)
            if hit_cred or hit_conf:
                hits["credentials"] = hits["credentials"] or hit_cred
                hits["instance_config"] = hits["instance_config"] or hit_conf
                if x not in interesting: interesting.append(x)
        if budget.stopped: break
    out = [val]
    for x in interesting + normal:
        if x not in out and len(out) < limit: out.append(x)
    return out, hits
def _glob_word_values(val, cwds, home, limit=_CRED_LIMIT): return _glob_word_scan(val, cwds, home, limit)[0]
_ASSIGN_FULL = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\+?)=(.*)$", re.S)
def _store_var(st, name, vals, append=False, certain=True):
    if vals is None:
        if certain: (st.get("vars") or {}).pop(name, None)
        return
    vals = list(vals)
    if append:
        old = list((st.get("vars") or {}).get(name) or [""])
        merged = []
        for a in old:
            for b in vals:
                if len(merged) >= _CRED_LIMIT: break
                merged.append(a + b)
            if len(merged) >= _CRED_LIMIT: break
        vals = merged
    if certain or name not in (st.get("vars") or {}):
        st["vars"][name] = tuple(_uniq_values(vals))
    else:
        st["vars"][name] = tuple(_uniq_values(list(st["vars"].get(name) or ()) + vals))
def _apply_assignment_word(st, w, home, certain=True):
    m = _ASSIGN_FULL.match(str(w or ""))
    if not m: return False
    vals = _expand_shell_word(m.group(3), st, home, _CRED_LIMIT)
    _store_var(st, m.group(1), vals, append=bool(m.group(2)), certain=certain)
    return True
def _apply_for_loop(st, words, home):
    if len(words) < 2 or words[0] != "for" or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", words[1] or ""): return False
    if len(words) < 3 or words[2] != "in": return True   # for x; do 用位置参数，静态算不出
    vals = []
    for raw in words[3:]:
        expanded = _expand_shell_word(raw, st, home, _CRED_LIMIT)
        if expanded is None: continue
        for val in expanded:
            vals.extend(_glob_word_values(val, st.get("cwds") or [], home))
            if len(vals) >= _CRED_LIMIT: break
        if len(vals) >= _CRED_LIMIT: break
    if vals: _store_var(st, words[1], _uniq_values(vals), certain=False)
    return True
def _cwd_literal(w, base, home):
    if _literal_unknown(w): return ""
    s = _shell_path_text(w, home)
    if not s or _literal_unknown(s): return ""
    if s == "~": s = home
    elif s.startswith("~"):
        if not s.startswith("~/"): return ""
        s = os.path.join(home, s[2:].lstrip("/"))
    return os.path.normpath(s if os.path.isabs(s) else os.path.join(base, s))
def _cwd_targets(word, bases, home, st=None):
    values = _expand_shell_word(word, st or {"vars": {}}, home, _CRED_LIMIT) if st is not None else [word]
    if values is None: return []
    return _uniq_paths([x for value in values for base in bases for x in [_cwd_literal(value, base, home)] if x])
def _merge_cwds(bases, new): return _uniq_paths(list(bases) + list(new))
def _apply_cd(st, args, home, certain=True, builtin="cd"):
    args = list(args)
    while args and args[0] in ("-L", "-P", "--"): args = args[1:]
    old = list(st["cwds"])
    if builtin == "popd":
        if not st["stack"]: return False
        targets = list(st["stack"].pop())
    elif builtin == "pushd" and not args:
        return False   # 无参数 pushd 是交换栈顶，静态形状不按它猜
    elif not args:
        targets = [home]
    elif args[0] == "-":
        targets = list(st["prevs"])
        if not targets: return False
    else:
        targets = _cwd_targets(args[0], old, home, st)
        if not targets: return False
    valid = all(_isdir_cached(t) for t in targets)
    st["prevs"] = old
    if certain and valid: st["cwds"] = _uniq_paths(targets)
    else: st["cwds"] = _merge_cwds(old, targets)
    if builtin == "pushd": st["stack"].append(old)
    return True
def _command_local_cwds(words, bases, home, st=None):
    if not words: return list(bases)
    cmd = os.path.basename(words[0]).casefold()
    out = list(bases)
    def move(word):
        nonlocal out
        targets = _cwd_targets(word, out, home, st)
        if targets: out = targets if all(_isdir_cached(t) for t in targets) else _merge_cwds(out, targets)
    if cmd == "git":
        i = 1
        takes = ("--git-dir", "--work-tree", "--namespace", "--exec-path", "-c")
        while i < len(words):
            x = words[i]
            if x == "-C" and i + 1 < len(words): move(words[i + 1]); i += 2; continue
            if x.startswith("-C") and len(x) > 2: move(x[2:]); i += 1; continue
            if x in takes: i += 2; continue
            if x.startswith("-") and x != "-": i += 1; continue
            break
    elif cmd == "make":
        for i, x in enumerate(words[1:], 1):
            if x == "-C" and i + 1 < len(words): move(words[i + 1])
            elif x.startswith("-C") and len(x) > 2: move(x[2:])
            elif x.startswith("--directory="): move(x.split("=", 1)[1])
            elif x == "--directory" and i + 1 < len(words): move(words[i + 1])
    elif cmd == "tar":
        for i, x in enumerate(words[1:], 1):
            if x == "-C" and i + 1 < len(words): move(words[i + 1])
            elif x.startswith("--directory="): move(x.split("=", 1)[1])
            elif x == "--directory" and i + 1 < len(words): move(words[i + 1])
    elif cmd == "env":
        end = _option_end(words, takes=("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0"), assignments=True, dash_option=True)
        for i, x in enumerate(words[1:end], 1):
            if x in ("-C", "--chdir") and i + 1 < len(words): move(words[i + 1])
            elif x.startswith("--chdir="): move(x.split("=", 1)[1])
            elif x.startswith("-C") and len(x) > 2: move(x[2:])
    return _uniq_paths(out)
_CHAT_WS_PROTECTED = frozenset((".agents", ".gemini", ".devin", ".pi", ".zcode", ".claude",
                                "hooks", "state", "logs", "project-secrets", "releases", "current",
                                "config.json", "claude-settings.json"))

def _chat_ws_protected(ri, p):
    """<inst>/chat-ws/ 是 agy 会话的工作区：普通工作文件放行，智能体配置/钩子隐藏目录和实例受保护名字仍拦。"""
    root = os.path.join(ri, "chat-ws")
    if p == root: return True
    if not p.startswith(root + os.sep): return False
    for part in p[len(root) + 1:].split(os.sep):
        if part in _CHAT_WS_PROTECTED or part == ".env" or part.startswith(".env."): return True
    return False

def _instance_core_protected(ri, p):
    for name in ("hooks", "state", "logs", "project-secrets", "releases", "current"):
        d = os.path.join(ri, name)
        if p == d or p.startswith(d + os.sep): return True
    for name in ("config.json", "claude-settings.json"):
        if p == os.path.join(ri, name): return True
    b = os.path.basename(p)
    if b == ".env" or b.startswith(".env."): return True
    return _chat_ws_protected(ri, p)


def _protected_write_hit(hits, p):
    """Bash 写/删/改落到实例受保护路径或工作流 skill 根：实例目录除 _tmp、主人私聊守则、工作区、chat-ws/ 普通工作文件外的路径
    （含 hooks/、claude-settings.json、config.json、state/）一律拦；工作流 skill 根一律拦。"""
    inst = hits.get("_instance_root") or ""
    if not inst or not p: return
    cfg = hits.get("_cfg")
    cfg = cfg if isinstance(cfg, dict) else {}
    ri = _real(inst)
    if p == ri or p.startswith(ri.rstrip(os.sep) + os.sep):
        scratch_dir = os.path.join(ri, "_tmp")
        if p == scratch_dir or p.startswith(scratch_dir + os.sep): return
        chat_dir = os.path.join(ri, "chat-ws")
        if p.startswith(chat_dir + os.sep) and not _chat_ws_protected(ri, p): return
        rules = cfg.get("rules_file", "rules.md")
        if not isinstance(rules, str) or not rules.strip(): rules = "rules.md"
        rp = os.path.expanduser(rules)
        if not os.path.isabs(rp): rp = os.path.join(ri, rp)
        if hits.get("_private_owner") and p == _real(rp): return
        wd = cfg.get("workdir")
        if isinstance(wd, str) and wd.strip():
            wp = os.path.expanduser(wd)
            if not os.path.isabs(wp): wp = os.path.join(ri, wp)
            wp = _real(wp)
            # 工作区必须在实例目录里面且目标不是实例受保护路径；等于实例根或是实例根的上级祖先（workdir=/tmp）不能豁免
            if (wp != ri and wp.startswith(ri.rstrip(os.sep) + os.sep) and (p == wp or p.startswith(wp + os.sep))
                    and not _instance_core_protected(ri, p)): return
        hits["instance_path"] = True
        return
    try: roots = workflow_roots(cfg, inst)
    except Exception:
        hits["instance_path"] = True
        roots = (os.sep,)
    if any(under(p, r) for r in roots): hits["instance_path"] = True

def _mark_resolved(hits, p, home, target, read=True, collect=True, instance_ok=False, boundary_only=False):
    # 读落点落在凭据里才拦；写只拦实例受保护路径（_protected_write_hit）、自己这次 Claude 会话的输出（只读放行）和
    # ~/.gemini（它的技能/说明只读白名单，写也拦）；别的凭据目录写的和主线一样放行（写 ~/.claude/skills、~/.ssh、~/.config 不是读凭据）。
    if read:
        _ok = hits.get("read_ok")
        inst = hits.get("_instance_root") or ""
        private_inst = bool(inst) and _instance_private(p, inst, read=True)
        if boundary_only:
            # ls/find/tree 列目录只收路径给带范围成员和定时任务判读边界，不触发凭据/实例配置/实例边界拦截。
            # 实例私密路径不看 read_ok 过滤，交给 shell_read_boundary_deny 首行按实例边界拒（绝不给申请命令）。
            if collect and (private_inst or not (_ok and _ok(p))):
                rp = hits.setdefault("read_paths", set())
                if p not in rp:
                    if len(rp) >= 256: hits["read_failed"] = True
                    else: rp.add(p)
            return
        if private_inst:
            if not (instance_ok and _instance_release_script(p, inst)): hits["instance_path"] = True
        else:
            if collect and not (_ok and _ok(p)):
                rp = hits.setdefault("read_paths", set())
                if p not in rp:
                    if len(rp) >= 256: hits["read_failed"] = True
                    else: rp.add(p)
        if in_cred_dir(p, home, read=True): hits["credentials"] = True
    else:
        _protected_write_hit(hits, p)
        if _in_gemini_dir(p, home): hits["credentials"] = True
        if _own_claude_output(p, home): hits["claude_output_write"] = True
    if target and p == target: hits["instance_config"] = True
def _mark_path_word(hits, w, cwds, home, target, rx, st=None, read=True, collect=True, instance_ok=False, boundary_only=False):
    values = _expand_shell_word(w, st, home) if st is not None else [str(w or "")]
    if values is None:
        if hits.get("classify") and ("\0" in str(w) or re.search(r"\$(?:[A-Za-z_{]|'[A-Za-z_{])", str(w))): hits["unclassified"] = True
        values = [str(w or "")]   # 算不出变量时退回原来的保守写法：只看变量前面已经定下来的目录部分
    seen = set()
    for value in values:
        expanded_values = [value]
        if _path_patternish(value):
            expanded_values, glob_hits = _glob_word_scan(value, cwds, home, target=target)
            if not boundary_only:
                if read and glob_hits["credentials"]: hits["credentials"] = True
                if glob_hits["instance_config"]: hits["instance_config"] = True
        for expanded in expanded_values:
            s = _shell_path_text(expanded, home)
            if not s or s == "-": continue
            text_hit = bool(rx.match(s.casefold()))
            own_output = False
            for base in cwds:
                key = (s, base)
                if key in seen: continue
                seen.add(key)
                p = _resolve_shell_path(s, base, home, need_sep=False, links=(st or {}).get("links"))
                if p:
                    own_output = own_output or _own_claude_output(p, home)
                    _mark_resolved(hits, p, home, target, read=read, collect=collect, instance_ok=instance_ok, boundary_only=boundary_only)
                # 实例里的私密名字是指向实例外的软链时，上面按解开的落点判就漏了：按词面再判一遍，不给脚本豁免。
                if read and not boundary_only and _instance_private_literal(os.path.join(base, _literal_home(s, home)), hits.get("_instance_root")):
                    hits["instance_path"] = True
            if read and text_hit and not own_output and not boundary_only: hits["credentials"] = True
def _literal_home(s, home):
    """路径文字里的 ~ 换成家目录，其余照词面（不解软链）。"""
    if s == "~": return home
    return os.path.join(home, s[2:].lstrip("/")) if s.startswith("~/") else s
def _in_claude_projects(p, home):
    root = _real(os.path.join(home, ".claude", "projects"))
    q = _real(str(p or ""))
    return bool(root) and (q == root or q.startswith(root.rstrip(os.sep) + os.sep))
def _mark_write_path_word(hits, w, cwds, home, st=None, follow_links=True):
    values = _expand_shell_word(w, st, home) if st is not None else [str(w or "")]
    if values is None: values = [str(w or "")]
    for value in values:
        for expanded in _glob_word_values(value, cwds, home) if _path_patternish(value) else [value]:
            s = _shell_path_text(expanded, home)
            if not s or s == "-": continue
            for base in cwds:
                p = _resolve_shell_path(s, base, home, need_sep=False, links=(st or {}).get("links") if follow_links else None)
                if p: _protected_write_hit(hits, p)
                if p and _in_gemini_dir(p, home): hits["credentials"] = True
                if p and _own_claude_output(p, home): hits["claude_output_write"] = True
def _write_option_value(cmdword, args, i):
    w = str(args[i] or "")
    if cmdword in ("cp", "mv", "ln", "install"):
        if w in ("-t", "--target-directory") and i + 1 < len(args): return args[i + 1]
        if w.startswith("--target-directory="): return w.split("=", 1)[1]
    return ""
def _positional_write_words(cmdword, args):
    vals, end, skip = [], False, False
    takes = ("-S", "--suffix", "-b", "--backup")
    for i, w in enumerate(args):
        if skip: skip = False; continue
        x = str(w or "")
        if not end and x == "--": end = True; continue
        if not end and x in takes: skip = True; continue
        if not end and any(x.startswith(o + "=") for o in takes if o.startswith("--")): continue
        if not end and x.startswith("-") and x != "-": continue
        vals.append((i, x))
    if cmdword in ("cp", "mv", "ln", "scp", "rsync", "install"):
        return [vals[-1][1]] if vals else []
    if cmdword == "tee": return [x for _i, x in vals]
    return []
def _mark_command_write_targets(hits, cmdword, args, cwds, home, st=None):
    if cmdword == "dd":
        for w in args:
            if str(w).startswith("of="): _mark_write_path_word(hits, str(w).split("=", 1)[1], cwds, home, st)
        return
    follow = cmdword != "ln"
    for i, w in enumerate(args):
        v = _write_option_value(cmdword, args, i)
        if v: _mark_write_path_word(hits, v, cwds, home, st, follow_links=follow)
    for w in _positional_write_words(cmdword, args): _mark_write_path_word(hits, w, cwds, home, st, follow_links=follow)
def _mark_literal_path(hits, s, cwds, home, target, rx, read=True):
    s = str(s or "")
    if not s or "\0" in s or len(s) > 4096: return
    for base in cwds:
        p = _realpath_shell(s if os.path.isabs(s) else os.path.join(base, s))
        _mark_resolved(hits, p, home, target, read=read)
        if not read and os.path.isabs(s) and in_cred_dir(p, home, read=True): hits["credentials"] = True
def _pattern_option(cmdword, w):
    return ((cmdword in CRED_SEARCH and w in ("-e", "--regexp", "--expression"))
            or (cmdword in CRED_SCRIPT and w in ("-e", "--expression")))
def _script_reads_credential(script, cwds, home, target, rx, hits, st=None):
    """sed、awk 的脚本里有没有写凭据路径。引号里的 ~ 脚本自己不展开，替换文字里提到不算；写在 r、R、w、W 后面当文件名的照算（跟主线一样拦）。"""
    known = dict((st or {}).get("vars") or {}, HOME=(home,))
    texts = [str(script)]
    for m in list(dict.fromkeys(re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", str(script)))):   # 双引号里的变量由 shell 先换掉，换成它可能的每个值各看一遍
        if known.get(m): texts = [re.sub(r"\$(?:\{%s\}|%s(?![A-Za-z0-9_]))" % (m, m), lambda _m, v=v: str(v), t) for t in texts for v in list(known[m])[:8]][:64]
    return any([_script_text_reads(t, cwds, home, target, rx, hits, st) for t in texts])
def _script_text_reads(script, cwds, home, target, rx, hits, st):
    if rx.search(str(script).casefold()): return True
    text = _shell_program_text(script)
    if st is not None:
        for m in re.finditer(r"(?:^|[\s;{}\d$/!])e[ \t]+([^\n]+)", text): _analyze_shell_text(m.group(1), _state_copy(st), home, target, rx, hits, 6)   # sed 的 e：后面那一行交给 sh 执行
        for m in re.finditer(r"s([^\w\s\\])(?:\\.|(?!\1).)*\1((?:\\.|(?!\1).)*)\1[gpiIm\d]*e", text, re.S):   # s///e：换出来的那一行交给 sh 执行
            _analyze_shell_text(re.sub(r"\\(.)", r"\1", m.group(2)), _state_copy(st), home, target, rx, hits, 6)
    for m in re.finditer(r"(?:^|[\s;{}\d$/!])[rR]\s*(\.{1,2}/[^\s;}]+)", text): _mark_literal_path(hits, m.group(1), cwds, home, target, rx)   # 相对路径按当前目录算落点
    return bool(re.search(r"(?:^|[\s;{}\d$/!])[rRwW]\s*~", text) and rx.search(text.casefold()))
def _scan_listing_args(hits, cmdword, args, cwds, home, target, rx, st=None):
    """ls/find/tree 只列目录也读路径：跳过选项旗标，只把路径参数纳入读目标；忽略规则照旧走 _shell_read_ignored。"""
    args = [str(x or "") for x in args]
    if cmdword == "find":
        i = 0
        while i < len(args) and args[i] in ("-H", "-L", "-P"): i += 1
        while i < len(args):
            if args[i] == "-D" and i + 1 < len(args): i += 2; continue
            if args[i].startswith("-O"): i += 1; continue
            break
        if i < len(args) and args[i] == "--": i += 1
        roots = []
        while i < len(args) and args[i] not in ("!", "(", ")", ",") and not args[i].startswith("-"):
            roots.append(args[i]); i += 1
        for w in roots or ["."]: _mark_path_word(hits, w, cwds, home, target, rx, st, boundary_only=True)
        return
    # 只列目录按读路径收进读边界，不触发凭据/实例拦截。ls 的 --color/--hyperlink/--classify 参数值可选（--color=auto 是一个词，
    # 单独写时下一个词是路径不是选项值），绝不能吞下一词；这里只留必带独立参数的选项。
    takes = {"ls": ("-I", "-w", "-T", "--ignore", "--block-size", "--format", "--time-style", "--sort", "--quoting-style", "--hide", "--indicator-style", "--tabsize", "--width"),
             "tree": ("-L", "-P", "-I", "-o", "-H", "-T", "--filelimit", "--timefmt", "--charset", "--sort", "--filesfrom")}[cmdword]
    i, end = 0, False
    while i < len(args):
        x = args[i]
        if not end and x == "--": end = True; i += 1; continue
        if not end and x in takes: i += 2; continue
        if not end and x.startswith("-") and x != "-": i += 1; continue
        _mark_path_word(hits, x, cwds, home, target, rx, st, boundary_only=True); i += 1

def _scan_reader_args(hits, cmdword, args, cwds, home, target, rx, st=None, read=True):
    interp = CRED_CODE_FLAGS.get(cmdword)
    script_pending = bool(interp) and not any(any(w == f or (f.startswith("-") and w.startswith(f) and len(w) > len(f)) for f in _code_flags(cmdword)) for w in args)
    if cmdword == "make":
        takes = ("-f", "--file", "--makefile")
        for i, w in enumerate(args):
            if w in takes and i + 1 < len(args): _mark_path_word(hits, args[i + 1], cwds, home, target, rx, st, read=read)
            elif any(w.startswith(x + "=") for x in takes if x.startswith("--")): _mark_path_word(hits, w, cwds, home, target, rx, st, read=read)
        return
    take, first, pattern_option, end_options = "", True, False, False
    last = next((k for k in range(len(args) - 1, -1, -1) if not args[k].startswith("-")), -1)
    for k, w in enumerate(args):
        if w == "--" and not end_options:
            end_options = True; continue
        if not end_options and cmdword in ("scp", "sftp"):
            if w in ("-i", "-F", "-o"): take = "skip"; continue
            if len(w) > 2 and w[:2] in ("-i", "-F", "-o"): continue
        if not end_options and cmdword == "rsync":
            if w in ("-e", "--rsh"): take = "skip"; continue
            if w.startswith("--rsh="): continue
        if take:
            kind, take = take, ""
            if kind == "path": _mark_path_word(hits, w, cwds, home, target, rx, st, read=read)
            elif kind == "code" and cmdword in CRED_SCRIPT and _script_reads_credential(w, cwds, home, target, rx, hits, st): hits["credentials"] = True
            if kind == "code" and pattern_option: first = False
            pattern_option = False
            continue
        if interp and not end_options and (w in _code_flags(cmdword) or (w.startswith(interp) and len(w) > len(interp) and k == 0)):
            script_pending = False; take = "code"; continue
        if cmdword in ("tar", "make") and w in ("-C", "--directory", "--chdir"): take = "skip"; continue
        if cmdword in CRED_SEARCH and w == "-F": continue
        if w in CRED_TAKES:
            if interp and w == interp: take = "code"; continue
            take = CRED_TAKES[w]; pattern_option = _pattern_option(cmdword, w); continue
        if w.startswith("-"):
            if "=" in w:
                base = w.split("=", 1)[0]
                if _pattern_option(cmdword, base): first = False
                if CRED_TAKES.get(base) != "code": _mark_path_word(hits, w, cwds, home, target, rx, st, read=read)
            continue
        if first and cmdword in CRED_SEARCH | CRED_SCRIPT:
            first = False
            if cmdword in CRED_SCRIPT and _script_reads_credential(w, cwds, home, target, rx, hits, st): hits["credentials"] = True
            continue
        first = False
        if cmdword in CRED_DEST_LAST and k == last: continue
        _mark_path_word(hits, w, cwds, home, target, rx, st, read=read, instance_ok=script_pending)
        if script_pending: script_pending = False

def _curl_payload_file(value, form=False):
    """curl 的数据参数里真正按文件读的那一段：-d/-F 的 @文件、-F 的 name=@文件；--data-raw/--form-string 不在这里。"""
    s = str(value or "")
    body = s.split("=", 1)[1] if form and "=" in s else s
    if body.startswith(("@", "<")): return body[1:]
    if not form and "@" in s and not s.startswith("@"): return s.rsplit("@", 1)[1]   # --data-urlencode name@文件
    return ""

def _scan_curl_file_reads(hits, args, cwds, home, target, rx, st=None):
    """curl 把本地文件内容带上网络的几种写法：-F f=@文件、-d/--data-binary @文件、file:// 地址。"""
    file_flags = ("-d", "--data", "--data-ascii", "--data-binary", "--data-urlencode", "-F", "--form")
    i, end = 0, False
    while i < len(args):
        w = str(args[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        val, form, consumed = "", False, False
        if not end:
            for opt in file_flags:
                if w == opt and i + 1 < len(args): val, form, consumed = str(args[i + 1] or ""), opt in ("-F", "--form"), True; break
                if opt.startswith("--") and w.startswith(opt + "="): val, form = w.split("=", 1)[1], opt == "--form"; break
                if opt in ("-d", "-F") and w.startswith(opt) and len(w) > len(opt): val, form = w[len(opt):], opt == "-F"; break
        if val:
            path = _curl_payload_file(val, form)
            if path: _mark_path_word(hits, path, cwds, home, target, rx, st)
            i += 2 if consumed else 1
            continue
        if (end or not w.startswith("-")) and w.startswith("file://"):
            _mark_path_word(hits, w[len("file://"):], cwds, home, target, rx, st)
        i += 1

def _scan_sqlite_db(hits, args, cwds, home, target, rx, st=None):
    """sqlite3 的第一个位置参数是数据库文件；后面的 .dump/SQL 是命令文本，不按路径算。"""
    takes, end, skip = ("-init", "-cmd", "-nullvalue", "-separator", "-newline"), False, False
    for w in args:
        w = str(w or "")
        if skip: skip = False; continue
        if not end and w == "--": end = True; continue
        if not end and w in takes: skip = True; continue
        if not end and w.startswith("-") and w != "-": continue
        _mark_path_word(hits, w, cwds, home, target, rx, st)
        return

def _scan_ssh_keygen_reads(hits, args, cwds, home, target, rx, st=None):
    """ssh-keygen -y 要读出私钥再算公钥；-l 只看指纹，不算把私钥内容读出来。"""
    if "-y" not in [str(x or "") for x in args]: return
    for i, w in enumerate(args):
        w = str(w or "")
        if w == "-f" and i + 1 < len(args): _mark_path_word(hits, args[i + 1], cwds, home, target, rx, st)
        elif w.startswith("-f") and len(w) > 2: _mark_path_word(hits, w[2:], cwds, home, target, rx, st)

_LOGIN_PROGRAM = re.compile(r"^\s*(?:ProxyCommand|LocalCommand|KnownHostsCommand)\s*(?:=|\s)\s*(.+)$", re.I | re.S)
def _login_programs(cmdword, args):
    out = []
    if cmdword not in ("ssh", "scp", "sftp", "rsync"): return out
    for i, w in enumerate(args):
        w, nxt = str(w or ""), str(args[i + 1] or "") if i + 1 < len(args) else ""
        if cmdword == "rsync":
            if w in ("-e", "--rsh") or re.fullmatch(r"-[A-Za-z]+e", w): out.append(nxt)   # -ae 'ssh …' 这种合写也算
            elif w.startswith("--rsh="): out.append(w.split("=", 1)[1])
            elif w.startswith("-e"): out.append(w[2:])
            continue
        val = nxt if w == "-o" else w[2:] if w.startswith("-o") else ""
        m = _LOGIN_PROGRAM.match(val)
        if m: out.append(m.group(1))
    return [x for x in out if x.strip()]
def _py_func_name(node):
    import ast
    if isinstance(node, ast.Name): return node.id
    if isinstance(node, ast.Attribute):
        base = _py_func_name(node.value)
        return (base + "." if base else "") + node.attr
    return ""
def _py_str_value(node, home):
    import ast
    if isinstance(node, ast.Constant) and isinstance(node.value, str): return node.value
    if isinstance(node, ast.JoinedStr):
        parts = [_py_str_value(x, home) for x in node.values]
        return "".join(parts) if all(x is not None for x in parts) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        a, b = _py_str_value(node.left, home), _py_str_value(node.right, home)
        if a is None or b is None: return None
        return os.path.join(a, b) if isinstance(node.op, ast.Div) else a + b
    if isinstance(node, ast.Call):
        name = _py_func_name(node.func)
        vals = [_py_str_value(x, home) for x in node.args]
        if name in ("Path", "PurePath", "pathlib.Path", "pathlib.PurePath") and vals: return vals[0]
        if name.endswith("expanduser"):
            x = vals[0] if vals and vals[0] is not None else None
            if x is None and isinstance(node.func, ast.Attribute): x = _py_str_value(node.func.value, home)
            if x is None: return None
            if x == "~": return home
            if x.startswith("~/"): return os.path.join(home, x[2:].lstrip("/"))
            return x
        if name.endswith("join") and vals and all(x is not None for x in vals): return os.path.join(*vals)
        if name.endswith("Path.home") or name == "Path.home": return home
    if isinstance(node, ast.Subscript):
        base = _py_func_name(node.value)
        key = _py_str_value(node.slice, home)
        if base == "os.environ" and key == "HOME": return home
    return None
def _chdir_cwds(cwds, word, home):
    targets = _cwd_targets(word, cwds, home)
    if not targets: return list(cwds)
    return targets if all(_isdir_cached(t) for t in targets) else _merge_cwds(cwds, targets)
def _analyze_python_code(hits, code, cwds, home, target, rx):
    import ast
    local = list(cwds)
    try: tree = ast.parse(str(code or ""))
    except (SyntaxError, ValueError) as e:
        raise ValueError("python -c code is not parseable") from e   # 切不开时交给外层失败关闭；跑不起来的代码不拿半套正则猜
    fs_names = {"open", "Path", "listdir", "scandir", "walk", "copyfile", "copy", "copy2", "move", "read_text", "read_bytes"}
    write_names = {"write_text", "write_bytes", "unlink", "remove", "removedirs", "rename", "replace", "touch", "mkdir", "makedirs", "rmdir",
                   "rmtree", "chmod", "chown", "lchmod", "lchown"}
    class Visit(ast.NodeVisitor):
        def visit_Call(self, node):
            nonlocal local
            name = _py_func_name(node.func)
            base = name.rsplit(".", 1)[-1]
            vals = [_py_str_value(x, home) for x in node.args]
            owner = _py_str_value(node.func.value, home) if isinstance(node.func, ast.Attribute) else None
            write = base in write_names
            if base == "open" and len(vals) > 1 and vals[1] and any(ch in vals[1] for ch in "wax+"): write = True
            if name.endswith("os.chdir") or base == "chdir":
                if vals and vals[0] is not None: local = _chdir_cwds(local, vals[0], home)
            elif base in ("rename", "replace", "move"):
                for v in vals[:2]:
                    if v is not None: _mark_literal_path(hits, v, local, home, target, rx, read=False)
            elif base in ("symlink", "link"):
                if len(vals) > 1 and vals[1] is not None: _mark_literal_path(hits, vals[1], local, home, target, rx, read=False)
            elif base in ("copy", "copy2", "copyfile", "copyfileobj"):
                if vals and vals[0] is not None: _mark_literal_path(hits, vals[0], local, home, target, rx, read=True)
                if len(vals) > 1 and vals[1] is not None: _mark_literal_path(hits, vals[1], local, home, target, rx, read=False)
            elif base in fs_names or base in write_names:
                path = owner if owner is not None and base in ("read_text", "read_bytes", "write_text", "write_bytes", "unlink", "remove", "rename", "replace", "touch", "mkdir", "makedirs", "rmdir", "removedirs") else (vals[0] if vals else None)
                if path is not None: _mark_literal_path(hits, path, local, home, target, rx, read=not write)
            self.generic_visit(node)
    Visit().visit(tree)
def _js_string(x):
    x = str(x or "")
    if len(x) < 2 or x[0] not in ("'", '"') or x[-1] != x[0]: return ""
    body, out, i = x[1:-1], [], 0
    simple = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
    while i < len(body):
        c = body[i]
        if c != "\\": out.append(c); i += 1; continue
        if i + 1 >= len(body): break
        n = body[i + 1]
        if n in simple: out.append(simple[n]); i += 2; continue
        width, base = (2, 16) if n == "x" else ((4, 16) if n == "u" else (0, 0))
        digits = body[i + 2:i + 2 + width] if width else ""
        if width and len(digits) == width and re.fullmatch(r"[0-9A-Fa-f]{%d}" % width, digits):
            out.append(chr(int(digits, base))); i += 2 + width; continue
        out.append(n); i += 2
    return "".join(out)
def _js_split_plus(expr):
    """只按括号/引号外的 + 拆开一个简单 JS 字符串表达式。"""
    out, cur, depth, quote, esc = [], [], 0, "", False
    for c in str(expr or ""):
        if esc: cur.append(c); esc = False; continue
        if c == "\\" and quote != "'": cur.append(c); esc = True; continue
        if quote:
            cur.append(c)
            if c == quote: quote = ""
            continue
        if c in ("'", '"', "`"): quote = c; cur.append(c); continue
        if c in "([{": depth += 1; cur.append(c); continue
        if c in ")]}": depth = max(0, depth - 1); cur.append(c); continue
        if c == "+" and depth == 0:
            out.append("".join(cur)); cur = []; continue
        cur.append(c)
    out.append("".join(cur))
    return out

def _js_expr_value(expr, home):
    """凭据护栏认得的一小段 JS 字符串表达式：字面量相加，外加 os.homedir()/process.env.HOME。"""
    vals = []
    for part in _js_split_plus(expr):
        x = str(part or "").strip()
        while x.startswith("(") and x.endswith(")") and len(x) > 1: x = x[1:-1].strip()
        if len(x) >= 2 and x[0] in ("'", '"') and x[-1] == x[0]:
            vals.append(_js_string(x)); continue
        if re.fullmatch(r"(?:require\(\s*['\"]os['\"]\s*\)\s*\.\s*)?homedir\s*\(\s*\)", x): vals.append(home); continue
        if re.fullmatch(r"(?:require\(\s*['\"]os['\"]\s*\)\s*\.\s*)?os\s*\.\s*homedir\s*\(\s*\)", x): vals.append(home); continue
        if x == "process.env.HOME": vals.append(home); continue
        return None
    return "".join(vals)

def _js_first_args(text, names):
    """扫出指定 JS 函数调用的第一个参数表达式（不做完整 JS 语法分析，括号、引号内逗号不算）。"""
    pat = re.compile(r"\b(" + "|".join(re.escape(x) for x in names) + r")\s*\(", re.S)
    for m in pat.finditer(str(text or "")):
        i, depth, quote, esc, buf = m.end(), 1, "", False, []
        while i < len(text) and depth:
            c = text[i]
            if esc: buf.append(c); esc = False; i += 1; continue
            if c == "\\" and quote != "'": buf.append(c); esc = True; i += 1; continue
            if quote:
                buf.append(c)
                if c == quote: quote = ""
                i += 1; continue
            if c in ("'", '"', "`"): quote = c; buf.append(c); i += 1; continue
            if c in "([{": depth += 1; buf.append(c); i += 1; continue
            if c in ")]}":
                depth -= 1
                if not depth: break
                buf.append(c); i += 1; continue
            if c == "," and depth == 1: break
            buf.append(c); i += 1
        yield m.group(1), "".join(buf)

def _analyze_node_code(hits, code, cwds, home, target, rx):
    local = list(cwds)
    names = ("process.chdir", "chdir", "readFileSync", "openSync", "createReadStream", "readdirSync")
    for func, expr in _js_first_args(str(code or ""), names):
        val = _js_expr_value(expr, home)
        if val is None: continue
        if func.endswith("chdir"): local = _chdir_cwds(local, val, home)
        else: _mark_literal_path(hits, val, local, home, target, rx)
def _analyze_generic_code(hits, code, cwds, home, target, rx):
    text = str(code or "")
    local = list(cwds)
    for m in re.finditer(r"\bchdir\s*\(\s*(['\"])(.*?)\1", text, re.S): local = _chdir_cwds(local, m.group(2), home)
    for m in re.finditer(r"(?:open|read|readfile)\s*\(?\s*(['\"])(\.{1,2}/[^'\"]+|/[^'\"]+|~/[^'\"]+|config\.json)\1", text, re.S | re.I):
        _mark_literal_path(hits, m.group(2), local, home, target, rx)
def _analyze_interpreter_code(hits, cmdword, args, cwds, home, target, rx, st=None):
    flags = _code_flags(cmdword)
    for i, w in enumerate(args):
        if w in flags and i + 1 < len(args): raw_code = args[i + 1]
        elif cut := next((f for f in flags if w.startswith(f) and len(w) > len(f)), ""): raw_code = w[len(cut):]
        else: continue
        vals = _expand_shell_word(raw_code, st, home) if st is not None else [raw_code]
        for raw in (vals or [raw_code]):
            code = _shell_program_text(raw)
            if cmdword in ("python", "python3"): _analyze_python_code(hits, code, cwds, home, target, rx)
            elif cmdword == "node": _analyze_node_code(hits, code, cwds, home, target, rx)
            else: _analyze_generic_code(hits, code, cwds, home, target, rx)
def _analyze_embedded_code(hits, cmdword, args, cwds, home, target, rx, st=None):
    """解释器带着内嵌代码、粗规则却没把它当读文件的程序：代码粘在开关后面（perl -e'…'、node -p"…"、python3 -c"…"），
    或者是不读文件的 osascript -e。粗规则只认开关和代码分成两个词的写法，这里补上：代码里出现凭据路径照内嵌代码拦，再按解释器分析一遍字面路径。"""
    flags = _code_flags(cmdword)
    for i in sorted(_interp_code_indexes(cmdword, args)):
        w = str(args[i] or "") if i < len(args) else ""
        attached = next((f for f in flags if w.startswith(f) and len(w) > len(f)), "")
        raw_code = w[len(attached):] if attached else w
        vals = _expand_shell_word(raw_code, st, home) if st is not None else [raw_code]
        for raw in (vals or [raw_code]):
            code = _shell_program_text(raw)
            # 引号里的 $HOME shell 不展开，代码自己（osascript 起的 sh、expandvars）会展开：搜文字前先换成家目录，和 sighting 同一个写法
            text_hit = rx.search(code.replace("${HOME}", home).replace("$HOME", home).casefold())
            if text_hit: hits["credentials"] = True
            if cmdword in ("python", "python3"): _analyze_python_code(hits, code, cwds, home, target, rx)
            elif cmdword == "node": _analyze_node_code(hits, code, cwds, home, target, rx)
            else: _analyze_generic_code(hits, code, cwds, home, target, rx)

_HEREDOC_OP = re.compile(r"(?<!<)<<(?!<)(-?)\s*(?:(['\"])([^'\"\n]+)\2|(\\?)([A-Za-z_][\w.-]*))")   # 结束标记：整体加引号的、前面一个反斜杠的、裸词

def _stdin_heredocs(text):
    """行末 heredoc 的（操作符前后的命令文字, 正文, 有没有结束标记, 正文和结束标记占的行, 正文是不是原样不展开）。wfpath.cut_heredocs 对拿标准输入当程序跑的命令
    会留下原文，这里只把这种正文取出来另判。一行可以有几个 heredoc，正文按顺序接在后面。"""
    lines = str(text or "").split("\n")
    i = 0
    while i < len(lines):
        ops = list(_HEREDOC_OP.finditer(lines[i])) if "<<" in lines[i] else []
        at = i + 1
        for m in ops:
            j, mark = at, m.group(3) or m.group(5)
            while j < len(lines) and (lines[j].lstrip("\t") if m.group(1) else lines[j]) != mark: j += 1
            closed = j < len(lines)   # 没写结束标记：bash 照样把到结尾的正文交给程序
            yield (lines[i][:m.start()], lines[i][m.end():]), "\n".join(lines[at:j]), closed, range(at, j + 1), bool(m.group(2) or m.group(4))
            if not closed: break
            at = j + 1
        i = at

def _stdin_program_kinds(before, after):
    """heredoc 的正文交给谁当程序跑：操作符所在的那条命令，和它后面用管道接着的几条（cat <<E | python3 -）。返回 shell、python、node、perl、ruby 里的几种。
    if/for/{ 这些保留字、赋值前缀、sudo/env/timeout 这些外壳用 _part_heads 剥掉。"""
    def segments(s):
        lx = shlex.shlex(_HEREDOC_OP.sub(" ", s), posix=True, punctuation_chars=True); lx.whitespace_split = True; lx.commenters = ""
        try: toks = list(lx)
        except ValueError as e: raise ValueError("heredoc command line is not lexable") from e   # 切不开交给外层失败关闭，不吞成“不是程序”
        out, skip = [("", [])], False
        for t in toks:
            if t and set(t) <= set("();<>|&"):
                if "<" in t or ">" in t:   # 重定向：连同后面的目标、前面的描述符一起去掉
                    skip = True
                    if out[-1][1] and out[-1][1][-1].isdigit(): out[-1][1].pop()
                else: out.append((t, [])); skip = False
                continue
            if skip: skip = False; continue
            if not out[-1][1] and t in ("{", "!"): continue
            out[-1][1].append(t)
        return out
    parts = [segments(before)[-1][1]]
    tail = segments(after)
    parts[0] = parts[0] + tail[0][1]
    for op, words in tail[1:]:
        if op not in ("|", "|&"): break
        parts.append(words)
    heads = []
    for p in parts: _part_heads(p, 0, heads)
    return {k for k in (_stdin_program_kind(w) for w, _clean in heads) if k}

def _subst_close(s, tick):
    """s 里收尾命令替换的那个 ) 或反引号在哪（引号里的、括号嵌套里的不算）；这一行没收尾返回 None。"""
    q, depth, i = "", 0, 0
    while i < len(s):
        c = s[i]
        if c == "\\" and q != "'": i += 2; continue
        if q:
            if c == q: q = ""
        elif c in "'\"": q = c
        elif tick:
            if c == "`": return i
        elif c == "(": depth += 1
        elif c == ")":
            if not depth: return i
            depth -= 1
        i += 1
    return None

def _subst_heredoc_line(before, after):
    """操作符所在行切不开时，<< 是不是开在还没收尾的命令替换里（--body "$(cat <<'EOF' … EOF)"、--body "`cat <<'EOF' … EOF`"）：
    外层引号要等正文之后才闭合。从右往左找一个到 << 都没收尾的 $( 或反引号，返回 (替换里 << 之前、之后到收尾为止的两段)；不在开着的命令替换里返回 None。"""
    for m in reversed(list(re.finditer(r"\$\(|`", before))):
        head, tick = before[m.end():], m.group() == "`"
        if _subst_close(head, tick) is not None: continue   # 这个替换在 << 之前就收尾了，<< 不在它里面
        k = _subst_close(after, tick)
        return head, after if k is None else after[:k]
    return None

def _stdin_program_kinds_checked(before, after):
    """_stdin_program_kinds 的受检版：返回 (程序种类, 原因)，不抛错也不吞错。操作符所在行切不开时先把操作符后面词首 # 的注释去掉再切
    （cat > f <<'EOF' # today's log），再看 << 是不是开在命令替换里，是就只按替换里那一段认程序。都切不开返回 (set(), 原因)，调用方按失败关闭办。"""
    strip = getattr(_wfpath(), "_without_shell_comment", None)
    cands, err = [], "heredoc command line is not lexable"
    if strip and strip(after, word=True) != after: cands.append((before, strip(after, word=True)))
    inner = _subst_heredoc_line(before, after)
    if inner: cands.append(inner)
    for b, a in [(before, after)] + cands:
        try: return _stdin_program_kinds(b, a), ""
        except ValueError as e: err = str(e)
    return set(), err

def _stdin_program_kind(words):
    """一条命令（词列）是不是把标准输入当程序跑：shell（没给 -c 也没给脚本）或 python/node/perl/ruby（没给脚本/给了 -）。"""
    cmd, args = os.path.basename(words[0]).casefold(), words[1:]
    if cmd in SHELL_NAMES: return "shell" if _shell_c_command_index(words) is None else ""
    if cmd in ("source", "."): return "shell" if args[:1] == ["/dev/stdin"] else ""
    if cmd not in ("node", "perl", "ruby") and not re.fullmatch(r"python[\d.]*", cmd): return ""
    if any(x.startswith(f) for f in _code_flags("python3" if cmd.startswith("python") else cmd) for x in args): return ""
    if "-" in args or "/dev/stdin" in args or not any(not x.startswith("-") for x in args): return "python" if cmd.startswith("python") else cmd
    return ""

def _judge_stdin_program(hits, kind, body, st, home, target, rx, depth):
    """交给 kind 这种程序执行的一段文字：shell 按命令判，Python 按字符串的意思判，别的解释器提到凭据路径就算。"""
    if kind == "shell": return _analyze_shell_text(body, _state_copy(st), home, target, rx, hits, depth + 1)
    named = rx.search(body.replace("${HOME}", home).replace("$HOME", home).casefold())
    cwds = st.get("cwds") or []
    if kind == "python":
        if _py_body_names_credential(body, st, home, target, rx, depth): hits["credentials"] = True
        elif named: hits["sightings"] += 1; _cred_exc(hits, "plain_text")
        return _analyze_python_code(hits, body, cwds, home, target, rx)
    if named: hits["credentials"] = True
    (_analyze_node_code if kind == "node" else _analyze_generic_code)(hits, body, cwds, home, target, rx)

def _py_body_names_credential(body, st, home, target, rx, depth):
    """Python 正文里有没有一个字符串就是凭据路径，或是会去读它的命令。注释不算。
    一行英文的字符串（路径、命令、拼路径的一截）、以路径开头的中文文件名，提到就算；多行的或带中文的是写进文档的说明文字，当 shell 命令再判一遍，真会读才算；
    整段切不开的逐行看：提到凭据路径的那一行是不是读文件的命令开头。语法不对的抛给外层失败关闭。"""
    import ast
    try: tree = ast.parse(str(body or ""))
    except (SyntaxError, ValueError) as e: raise ValueError("python stdin code is not parseable") from e
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))): continue
        s = node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else node.value
        s = s.replace("${HOME}", home).replace("$HOME", home).strip()
        if not rx.search(s.casefold()): continue
        if "\n" not in s and (s.isascii() or (not re.search(r"\s", s) and s[:1] in "~/.")): return True   # 带中文又没空格的：路径开头的是中文文件名，别的是说明文字
        sub = {"credentials": False, "instance_config": False, "claude_output_write": False, "classify": False, "sightings": 0, "unclassified": False, "exc": set()}
        try: _analyze_shell_text(s, _state_copy(st), home, target, rx, sub, depth + 1)
        except ValueError: sub["credentials"] = any(rx.search(x.casefold()) and _line_starts_with_reader(x) for x in s.split("\n"))
        if sub["credentials"]: return True
    return False

def _line_starts_with_reader(line):
    m = re.match(r"\s*(?:\$ |sudo )?\s*([\w./-]+)", line)
    return bool(m) and os.path.basename(m.group(1)).casefold() in CRED_READERS

def _scan_stdin_heredocs(hits, text, st, home, target, rx, depth=0):
    """标准输入本身就是程序的 heredoc：解释器正文里出现凭据路径照内嵌代码拦；shell 正文按 shell 再判。
    写文件、提交说明这类收文字的 heredoc 已经在进这里前剥掉正文，不会被这条扫到。
    返回去掉 Python 正文的命令文字：正文在这里按 Python 判完了，再当 shell 切会被说明文字里的一个撇号切坏。"""
    judged = set()
    sink = getattr(_wfpath(), "_text_sink", None)
    for line, body, closed, at, literal in _stdin_heredocs(text):
        named = rx.search(body.replace("${HOME}", home).replace("$HOME", home).casefold())
        if not closed and not named: continue   # 引号里的 << 也会走到这里，没提凭据路径的不用判
        kinds, err = _stdin_program_kinds_checked(*line)
        prose = closed and bool(sink and sink(*line) and (literal or not re.search(r"[$`]", body)))
        if err and not prose and _subst_heredoc_line(*line): raise ValueError(err)   # 开在命令替换里却认不出正文交给谁：交回外层失败关闭。<< 开在没闭合的引号里的不是真 heredoc，交给后面 shell 词法
        for kind in kinds: _judge_stdin_program(hits, kind, body, st, home, target, rx, depth)
        if kinds == {"python"}: judged.update(at)
        elif not kinds and prose:   # 同一条命令里另一个 heredoc 是程序时，写进文件、提交说明的这个没被 cut_heredocs 剥掉
            judged.update(at)
            if named: hits["sightings"] += 1; _cred_exc(hits, "plain_text")
    return "\n".join(x for i, x in enumerate(str(text or "").split("\n")) if i not in judged) if judged else text
def _plain_words(raws, st, home):
    out = []
    for raw in raws:
        vals = _expand_shell_word(raw, st, home, 1)
        out.append(vals[0] if vals else str(raw or "").replace(_LIT_DOLLAR, "$"))
    return out
def _direct_reader(words):
    if not words: return False
    cmdword = os.path.basename(words[0]).casefold()
    interp = CRED_CODE_FLAGS.get(cmdword)
    if (cmdword in CRED_READERS or cmdword == "make") and not (interp and not any(f in words[1:] for f in _code_flags(cmdword))): return True
    if words[0].casefold() in ("source", ".") or cmdword == "source": return True
    if cmdword == "git":
        gi = _git_subcommand_index(words)
        if gi is not None and words[gi] in ("grep", "diff") and "--no-index" in words[gi + 1:]: return True
    return False
def _words_may_read(words, depth=0):
    if depth > 5 or not words: return False
    if _direct_reader(words): return True
    idx, nested = _launcher_inner(words)
    for k in idx:
        if _words_may_read(words[k:], depth + 1): return True
    for text in nested:
        items, _pos = _parse_shell_items(_shell_tokens(text, os.path.expanduser("~")))
        for item in items:
            if item[0] != "cmd": continue
            inner = [w for w, _n in item[1].get("words") or []]
            inner = _strip_control(inner)
            inner = inner[_skip_assignments(inner):]
            if _words_may_read(inner, depth + 1): return True
    return False
def _find_root_words(words, raws):
    i = 1
    while i < len(words) and words[i] in ("-H", "-L", "-P"): i += 1
    roots = []
    while i < len(words):
        x = words[i]
        if x in ("!", "(", ")", ",") or x.startswith("-"): break
        roots.append(raws[i] if i < len(raws) else x)
        i += 1
    return roots or ["."]
def _find_exec_reads(words): return any(x in ("-exec", "-execdir", "-ok") and _words_may_read(words[i + 1:]) for i, x in enumerate(words[1:], 1))
def _shell_script_index(words):
    """sh/bash 的词列里脚本文件的位置：没有 -c 时第一个非选项参数（跳过 -o/-O/--rcfile 这类带参数的选项）。"""
    i, takes, end = 1, {"-o", "-O", "+o", "+O", "--rcfile", "--init-file"}, False
    while i < len(words):
        w = str(words[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        if not end and w in takes: i += 2; continue
        if not end and w.startswith("-") and w != "-": i += 1; continue
        return i
    return None
def _python_script_index(cmdword, words):
    """python 等解释器的脚本文件位置：没有 -c/-m/-e 这类内嵌代码开关时第一个非选项参数（跳过 -W/-X 这类带参数的选项）。"""
    interp = CRED_CODE_FLAGS.get(cmdword)
    if not interp: return None
    flags = _code_flags(cmdword)
    if any(any(w == f or (f.startswith("-") and w.startswith(f) and len(w) > len(f)) for f in flags) for w in words[1:]): return None
    i, takes, end = 1, {"-W", "-X", "--check-hash-based-pycs", interp}, False
    while i < len(words):
        w = str(words[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        if not end and w in takes:
            if w == interp: return None
            i += 2; continue
        if not end and w.startswith("-") and w != "-": i += 1; continue
        return i
    return None
def _xargs_command_index(words):
    takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s",
             "--arg-file", "--delimiter", "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
    return _option_end(words, takes=takes)
def _producer_path_words(word_rows, st, home):
    raws = [w for w, _n in word_rows or []]
    words = _plain_words(raws, st, home)
    if not words: return []
    cmd = os.path.basename(words[0]).casefold()
    if cmd == "find": return _find_root_words(words, raws)
    if cmd in ("echo", "printf"):
        i = 1
        if cmd == "echo":
            while i < len(words) and re.fullmatch(r"-[neE]+", words[i] or ""): i += 1
        elif i < len(words) and words[i] == "--": i += 1
        return raws[i:]
    if cmd == "ls":
        takes = ("-I", "-w", "-T", "--ignore", "--block-size", "--format", "--time-style", "--sort", "--quoting-style", "--hide", "--indicator-style", "--tabsize", "--width")
        out, i = [], 1
        while i < len(words):
            x = words[i]
            if x == "--":
                out.extend(raws[i + 1:]); break
            if x in takes: i += 2; continue
            if x.startswith("-") and x != "-": i += 1; continue
            out.append(raws[i]); i += 1
        return out
    return []
_PIPE_PASS = frozenset(("sort", "uniq", "head", "tail", "tr", "cut", "sed", "awk", "grep", "egrep", "fgrep", "rg"))
def _pipe_output_source(word_rows, inherited, st, home):
    raws = [w for w, _n in word_rows or []]
    for _ in range(8):   # 剥掉前面的保留字、赋值和 timeout、env 这些外壳，剩下真正往管道里写的那条命令
        bare = _strip_control(raws); bare = bare[_skip_assignments(bare):]
        if bare: bare = bare[(_launcher_inner(_plain_words(bare, st, home))[0] or [0])[0]:]
        if len(bare) == len(raws): break
        raws = bare
    if not raws: return None
    word_rows = word_rows[len(word_rows) - len(raws):]
    first = _expand_shell_word(raws[0], st, home, 1)
    cmd = os.path.basename((first[0] if first else str(raws[0] or "")).casefold())
    if cmd not in ("find", "echo", "printf", "ls") and cmd not in _PIPE_PASS: return None
    if cmd in ("find", "echo", "printf", "ls") and _producer_path_words(word_rows, st, home): return word_rows
    return inherited if inherited is not None and cmd in _PIPE_PASS else None
def _piped_text(word_rows, st, home):
    """管道前面的 echo/printf 打出来的文字（\\n 算换行）；别的命令的输出算不出来，返回空。"""
    head = _plain_words([w for w, _n in (word_rows or [])[:1]], st, home)
    if not head or os.path.basename(head[0]).casefold() not in ("echo", "printf"): return ""
    return " ".join(_shell_program_text(x) for x in _producer_path_words(word_rows, st, home)).replace("\\n", "\n")
def _track_ln_links(st, words, raws, home):
    if len(words) < 3: return
    sym, positional, end = False, [], False
    for wi, x in enumerate(words[1:], 1):
        if not end and x == "--": end = True; continue
        if not end and x.startswith("--"):
            sym = sym or x == "--symbolic"; continue
        if not end and x.startswith("-") and x != "-":
            sym = sym or "s" in x[1:]
            continue
        positional.append((wi, x))
    if not sym or len(positional) != 2: return
    ti, di = positional[0][0], positional[1][0]
    targets = _expand_shell_word(raws[ti], st, home, 8) or []
    dests = _expand_shell_word(raws[di], st, home, 8) or []
    made = 0
    for base in st.get("cwds") or []:
        for dv in dests:
            link = _tilde_join(dv, base, home)
            if not link: continue
            for tv in targets:
                if len(tv) > 4096 or len(link) > 4096: continue
                if tv == "~": tv = home
                elif tv.startswith("~/"): tv = os.path.join(home, tv[2:].lstrip("/"))
                cur = list(st["links"].get(link) or [])
                if tv not in cur and len(cur) < 8:
                    cur.append(tv); st["links"][link] = tuple(cur); made += 1
                if made >= _CRED_LIMIT: return
def _claude_readable_path(p, home):
    readable, _protected, _external = _cred_prefixes(home)
    q = os.path.normpath(str(p or "")).casefold()
    return any(q == d or q.startswith(d + os.sep) for d in readable) or _gemini_readable_path(p, home)
def _inplace_mutation(cmdword, args):
    if cmdword not in ("sed", "perl"): return False
    for w in args:
        w = str(w or "")
        if w == "--": break
        if w == "--in-place" or w.startswith("--in-place="): return True
        if w.startswith("-") and len(w) > 1 and not w.startswith("--") and ("i" in w[1:]): return True
    return False
def _login_option_indexes(cmdword, args):
    out = set()
    if cmdword not in ("ssh", "scp", "sftp", "rsync"): return out
    i = 0
    while i < len(args):
        w = str(args[i] or "")
        if cmdword == "rsync":
            if w in ("-e", "--rsh"):
                if i + 1 < len(args): out.add(i + 1)
                i += 2; continue
            if w.startswith("--rsh=") or w.startswith("-e") or re.fullmatch(r"-[A-Za-z]+e", w):
                out.add(i); i += 1; continue
        else:
            if w in ("-i", "-F", "-o"):
                if i + 1 < len(args): out.add(i + 1)
                i += 2; continue
            if len(w) > 2 and w[:2] in ("-i", "-F", "-o"):
                out.add(i); i += 1; continue
        i += 1
    return out
def _awk_code_indexes(args):
    """awk 的内嵌程序下标：第一个位置参数，或 -e/--program 的值；-f 指明程序文件时位置参数不是程序。"""
    out, i, end, file_prog, program_seen = set(), 0, False, False, False
    while i < len(args):
        w = str(args[i] or "")
        if not end and w == "--": end = True; i += 1; continue
        if not end and w in ("-e", "--program"):
            if i + 1 < len(args): out.add(i + 1); program_seen = True
            i += 2; continue
        if not end and ((w.startswith("-e") and len(w) > 2) or w.startswith("--program=")):
            out.add(i); program_seen = True; i += 1; continue
        if not end and w in ("-f", "--file"):
            file_prog = True; i += 2; continue
        if not end and ((w.startswith("-f") and len(w) > 2) or w.startswith("--file=")):
            file_prog = True; i += 1; continue
        if not end and w in ("-F", "-v", "--field-separator", "--assign"):
            i += 2; continue
        if not end and w.startswith("-") and w != "-":
            i += 1; continue
        if not program_seen and not file_prog:
            out.add(i); program_seen = True
        i += 1
    return out

def _code_flags(cmdword):
    """解释器带内嵌代码的开关：CRED_CODE_FLAGS 那一个，加上同一个意思的别的写法（node 的 -p 求值后打印，也带着代码）。"""
    flag = CRED_CODE_FLAGS.get(cmdword)
    return ((flag,) if flag else ()) + {"node": ("-pe", "-p", "--eval", "--print"), "perl": ("-E", "-ne", "-pe", "-lne", "-lpe", "-nle", "-ple", "-ane", "-lane", "-nE"), "ruby": ("-ne", "-pe", "-lne"), "php": ("--run",)}.get(cmdword, ())
def _interp_code_indexes(cmdword, args):
    out = set()
    for flag in _code_flags(cmdword):
        for i, w in enumerate(args):
            w = str(w or "")
            if w == flag and i + 1 < len(args): out.add(i + 1); i += 2; continue
            if w.startswith(flag) and len(w) > len(flag): out.add(i)
    if cmdword in ("awk", "gawk", "mawk", "nawk"): out.update(_awk_code_indexes(args))
    return out

def _command_has_embedded_program(cmdword, words, raws):
    """这条命令是不是带着一段会被再解释的内嵌程序：解释器 -c/-e/-r、awk 程序、sh/bash -c。"""
    if _interp_code_indexes(cmdword, raws[1:]): return True
    return cmdword in SHELL_NAMES and _shell_c_command_index(words) is not None

def _classify_command(hits, cmdword, raws_all, arg_start, local, home, st, rx, target, reader, metadata, mutating, login_args, interp_code, redirs=(), embedded=False):
    login_args = {i + arg_start + 1 for i in login_args}
    interp_code = {i + arg_start + 1 for i in interp_code}
    git_text, git_nav = set(), set()
    if cmdword == "git":
        j = arg_start + 1
        while j < len(raws_all):
            w = str(raws_all[j] or "")
            if w in ("-C", "--git-dir", "--work-tree"):
                if j + 1 < len(raws_all): git_nav.add(j + 1)
                j += 2; continue
            if w == "-c": j += 2; continue
            if w.startswith("-"): j += 1; continue
            break
        sub = next((k for k in range(arg_start + 1, len(raws_all)) if not str(raws_all[k]).startswith("-")), None)
        if sub is not None and str(raws_all[sub]) in ("commit", "tag", "notes"):
            j = sub + 1
            while j < len(raws_all):
                w = str(raws_all[j] or "")
                if w in ("-m", "--message"):
                    if j + 1 < len(raws_all): git_text.add(j + 1)
                    j += 2; continue
                if w.startswith("--message="): git_text.add(j)
                j += 1
    def sighting(value):
        if "\0" in value: return None
        if value.startswith("-") and "=" not in value: return None
        probe = value.replace(_LIT_TILDE, "~").replace(_LIT_DOLLAR, "$")
        probe = probe.replace("${HOME}", home).replace("$HOME", home)
        text_hit = bool(rx.search(probe.casefold()))
        prot_tilde = _LIT_TILDE in value
        s = _shell_path_text(value, home)
        pathish = s.startswith(("~", "/", "./", "../", "\\")) or "/" in s or "=" in value
        if i == arg_start and not pathish: return None
        paths = []
        if s and s != "-" and (pathish or reader or mutating or cmdword in ("cd", "pushd", "popd", "touch", "mkdir")):
            for base in local:
                p = _resolve_shell_path(s, base, home, need_sep=False, links=st.get("links"))
                if p and p not in paths: paths.append(p)
        protected = any(in_cred_dir(p, home, read=False) for p in paths)
        real_cred = any(in_cred_dir(p, home, read=True) for p in paths)
        own_out = any(_own_claude_output(p, home) for p in paths)
        own_dir = any(_own_claude_session_dir(p, home) for p in paths)
        readable = any(_claude_readable_path(p, home) for p in paths)
        if not (text_hit or prot_tilde or protected or own_out or own_dir): return None
        return {"text_hit": text_hit, "prot_tilde": prot_tilde, "protected": protected, "real_cred": real_cred,
                "own_out": own_out, "own_dir": own_dir, "readable": readable}
    def classify(i, value, mode):
        info = sighting(value)
        if info is None: return
        hits["sightings"] += 1
        writing = mode == "write" or mutating
        if i < arg_start:
            if reader or embedded: hits["credentials"] = True
            else: _cred_exc(hits, "protected_tilde" if info["prot_tilde"] else "name_only")
            return
        if i in interp_code:
            hits["credentials"] = True   # 内嵌代码里出现凭据路径一律算读，和主线一样
            return
        if info["own_out"]:
            if writing: hits["claude_output_write"] = True; hits["credentials"] = True
            else: _cred_exc(hits, "own_session")
            return
        if info["own_dir"]:
            if writing: hits["claude_output_write"] = True; hits["credentials"] = True
            elif not reader and mode != "write": _cred_exc(hits, "own_session")
            else: hits["credentials"] = True
            return
        if info["prot_tilde"] and not info["real_cred"] and not writing:
            _cred_exc(hits, "protected_tilde"); return
        if i in login_args:
            _cred_exc(hits, "login_option"); return
        if metadata: _cred_exc(hits, "name_only"); return
        if info["real_cred"]:
            if reader or writing or mode in ("read", "write") or i == arg_start:
                hits["credentials"] = True
            elif i in git_text:
                _cred_exc(hits, "plain_text")
            elif i in git_nav:
                _cred_exc(hits, "name_only")
            elif cmdword in ("cd", "pushd", "popd"):
                _cred_exc(hits, "name_only")
            elif cmdword in ("echo", "printf"):
                _cred_exc(hits, "plain_text")
            else:
                hits["unclassified"] = True
            return
        if info["protected"] or info["readable"]:
            if writing: hits["credentials"] = True
            else: _cred_exc(hits, "outside_credentials" if reader else "name_only")
            return
        if reader:
            _cred_exc(hits, "plain_text" if cmdword in ("echo", "printf", "git") else "outside_credentials")
            return
        _cred_exc(hits, "plain_text" if cmdword in ("echo", "printf", "git") else "name_only")
    for i, raw in enumerate(raws_all):
        vals = _expand_shell_word(raw, st, home) if st is not None else [raw]
        if vals is None:
            vals = [str(raw or "")]
            if i > arg_start and reader and ("\0" in str(raw) or re.search(r"\$(?:[A-Za-z_{]|'[A-Za-z_{])", str(raw))): hits["unclassified"] = True
        mode = "cmd" if i == arg_start else "arg"
        for val in vals: classify(i, val, mode)
    for op, w, _nested in redirs:
        vals = _expand_shell_word(w, st, home) or [str(w or "")]
        mode = "read" if (str(op).startswith("<") and ">" not in str(op)) else "write"
        for val in vals: classify(len(raws_all) + 1, val, mode)
def _analyze_simple(cmd, st, home, target, rx, hits, uncertain=False, depth=0, pipe_from=None):
    word_rows = list(cmd.get("words") or [])
    raws = _strip_control([w for w, _n in word_rows])
    n = _skip_assignments(raws)
    persistent = n == len(raws)
    saved, missing = {}, []
    if n:
        if not persistent:
            for w in raws[:n]:
                m = _ASSIGN_FULL.match(w)
                if m and m.group(1) not in saved:
                    if m.group(1) in st["vars"]: saved[m.group(1)] = st["vars"][m.group(1)]
                    else: missing.append(m.group(1))
        for w in raws[:n]: _apply_assignment_word(st, w, home, certain=not uncertain)
    try:
        return _analyze_simple_core(cmd, st, home, target, rx, hits, uncertain, depth, pipe_from)
    finally:
        if n and not persistent:
            st["vars"].update(saved)
            for name in missing: st["vars"].pop(name, None)
def _analyze_simple_core(cmd, st, home, target, rx, hits, uncertain=False, depth=0, pipe_from=None):
    if depth > 12: raise ValueError("command launchers are nested too deeply")
    word_rows = list(cmd.get("words") or [])
    for _w, nested in word_rows:
        for body in nested:
            child = _state_copy(st)
            _analyze_shell_text(body, child, home, target, rx, hits, depth + 1)
    all_raws = _strip_control([w for w, _n in word_rows])
    arg_start = _skip_assignments(all_raws)
    raws = all_raws[arg_start:]
    if not raws or "\0" in raws[0]:
        for op, w, _nested in cmd.get("redirs") or []:
            op = str(op)
            if op.endswith(">&") or op.endswith("<&"):
                if re.fullmatch(r"\d+|-", str(w or "")): continue
            if "<" in op: _mark_path_word(hits, w, st["cwds"], home, target, rx, st, read=op in ("<", "<>"))
            if ">" in op or op == "<>" or op.endswith("&>"): _mark_path_word(hits, w, st["cwds"], home, target, rx, st, read=False)
        return False
    words = _plain_words(raws, st, home)
    cmdword = os.path.basename(words[0]).casefold() if words else ""
    local = _command_local_cwds(raws, st["cwds"], home, st)
    mutating_plain = cmdword in ("rm", "truncate", "rmdir", "unlink", "shred", "mv", "chmod", "chown", "chgrp")
    in_place = _inplace_mutation(cmdword, raws[1:])
    embedded_program = _command_has_embedded_program(cmdword, words, raws)
    if hits.get("classify"):
        reader0 = _direct_reader(words)
        metadata0 = cmdword in ("ls", "stat", "du", "readlink", "test", "[") or (cmdword == "find" and not _find_exec_reads(words))
        _classify_command(hits, cmdword, all_raws, arg_start, local, home, st, rx, target, reader0, metadata0,
                          mutating_plain or in_place or cmdword in ("touch", "mkdir"), _login_option_indexes(cmdword, raws[1:]).copy(),
                          _interp_code_indexes(cmdword, raws[1:]).copy(), cmd.get("redirs") or (), embedded_program)
    if words and words[0] == "for": return _apply_for_loop(st, raws, home)
    if words[0] in ("cd", "pushd", "popd"):
        return _apply_cd(st, raws[1:], home, certain=not uncertain, builtin=words[0])
    if cmdword in ("export", "readonly", "declare", "local", "typeset"):
        for w in raws[1:]:
            if _ASSIGN_FULL.match(str(w or "")): _apply_assignment_word(st, w, home, certain=not uncertain)
    if cmdword == "unset":
        if not uncertain:
            for w in raws[1:]:
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(w or "")): st["vars"].pop(w, None)
    interp = CRED_CODE_FLAGS.get(cmdword)
    reader = _direct_reader(words)
    write_only = mutating_plain or in_place
    if arg_start and (reader or embedded_program):
        for w in all_raws[:arg_start]: _mark_path_word(hits, w, local, home, target, rx, st, collect=False)   # 赋值前缀不是读目标
    if reader and not write_only and any(in_cred_dir(_realpath_cached(c), home, read=True) and not _own_claude_session_dir(_realpath_cached(c), home) for c in local): hits["credentials"] = True
    if cmdword == "find" and _find_exec_reads(words):
        for root in _find_root_words(words, raws): _mark_path_word(hits, root, local, home, target, rx, st)
    if cmdword == "find" and any(str(x) == "-delete" for x in words[1:]):
        for root in _find_root_words(words, raws): _mark_path_word(hits, root, local, home, target, rx, st, read=False)
    if cmdword in SHELL_NAMES and _shell_c_command_index(words) is None:
        si = _shell_script_index(words)
        if si is not None and si < len(raws): _mark_path_word(hits, raws[si], local, home, target, rx, st, collect=False, instance_ok=True)   # 被执行的脚本只判拦、不收进 read_paths
    if cmdword in CRED_CODE_FLAGS:
        si = _python_script_index(cmdword, words)
        if si is not None and si < len(raws): _mark_path_word(hits, raws[si], local, home, target, rx, st, collect=False, instance_ok=True)   # 被执行的脚本只判拦、不收进 read_paths
    if cmdword == "xargs" and pipe_from is not None:
        xi = _xargs_command_index(words)
        if xi < len(words) and _words_may_read(words[xi:]):
            sources = _producer_path_words(pipe_from, st, home)
            for source in sources: _mark_path_word(hits, source, local, home, target, rx, st)
            ph = ""
            for j in range(1, min(xi, len(raws))):
                w = str(raws[j] or "")
                if w == "-I" and j + 1 < min(xi, len(raws)): ph = str(raws[j + 1] or ""); break
                if w.startswith("-I") and len(w) > 2: ph = w[2:]; break
            if ph and any(ph in str(x) for x in raws[xi:]):
                for source in sources[:8]:
                    val = _shell_program_text(source)
                    replaced = [str(x).replace(ph, val) for x in raws[xi:]]
                    child = _state_copy(st)
                    _analyze_simple({"words": [(x, []) for x in replaced], "redirs": []}, child, home, target, rx, hits, True, depth + 1)
    here = [(op, w, x) for op, w, x in cmd.get("redirs") or [] if op == "<<<"]
    if "-" in words[1:] and _stdin_program_kind(words):   # python3 - 路径：程序从标准输入来，后面的参数多半是它要读的文件
        for w in raws[words.index("-", 1) + 1:]: _mark_path_word(hits, w, local, home, target, rx, st)
    if (pipe_from is not None or here) and (kind := _stdin_program_kind(words)):   # echo/printf 打出来的、<<< 给的文字交给 sh、python3 - 执行
        fed = "\n".join([_shell_program_text(w) for _op, w, _x in here] or [_piped_text(pipe_from, st, home)])
        if fed: _judge_stdin_program(hits, kind, fed, st, home, target, rx, depth)
    if cmdword == "ln": _track_ln_links(st, words, raws, home)
    if reader and not (cmdword == "mv"):
        scan_cmd, scan_args = cmdword, raws[1:]
        if cmdword == "git":
            gi = _git_subcommand_index(words)
            if gi is not None:
                scan_cmd, scan_args = words[gi], raws[gi + 1:]
        _scan_reader_args(hits, scan_cmd, scan_args, local, home, target, rx, st, read=not in_place)
    if cmdword == "curl": _scan_curl_file_reads(hits, raws[1:], local, home, target, rx, st)
    elif cmdword == "install": _scan_reader_args(hits, cmdword, raws[1:], local, home, target, rx, st)
    elif cmdword == "sqlite3": _scan_sqlite_db(hits, raws[1:], local, home, target, rx, st)
    elif cmdword == "ssh-keygen": _scan_ssh_keygen_reads(hits, raws[1:], local, home, target, rx, st)
    elif cmdword in ("ls", "find", "tree"): _scan_listing_args(hits, cmdword, raws[1:], local, home, target, rx, st)
    if mutating_plain:
        for w in raws[1:]:
            if str(w or "").startswith("-"): continue
            _mark_path_word(hits, w, local, home, target, rx, st, read=False)
    if cmdword in ("cp", "mv", "ln", "scp", "rsync", "install", "tee", "dd"):
        _mark_command_write_targets(hits, cmdword, raws[1:], local, home, st)
    if cmdword in ("touch", "mkdir"):
        for w in raws[1:]:
            if not str(w or "").startswith("-"): _mark_write_path_word(hits, w, local, home, st)
    for op, w, _nested in cmd.get("redirs") or []:
        op = str(op)
        if op.endswith(">&") or op.endswith("<&"):
            if re.fullmatch(r"\d+|-", str(w or "")): continue
        if "<" in op: _mark_path_word(hits, w, local, home, target, rx, st)
        if ">" in op: _mark_write_path_word(hits, w, local, home, st)
    code_idx = _interp_code_indexes(cmdword, raws[1:])
    if reader and interp: _analyze_interpreter_code(hits, cmdword, raws[1:], local, home, target, rx, st)
    elif code_idx and interp: _analyze_embedded_code(hits, cmdword, raws[1:], local, home, target, rx, st)
    if cmdword == "eval" and len(raws) > 1:
        program = " ".join(_plain_words(raws[1:], st, home))
        _analyze_shell_text(_shell_program_text(program), st, home, target, rx, hits, depth + 1, uncertain=uncertain)
        return False
    if cmdword in ("command", "builtin"):
        idx, _nested = _launcher_inner(words)
        if idx:
            return _analyze_simple({"words": [(x, []) for x in raws[idx[0]:]], "redirs": here}, st, home, target, rx, hits, uncertain, depth + 1, pipe_from=pipe_from)
    idx, nested = _launcher_inner(words)
    nested = list(nested) + _login_programs(cmdword, words[1:])
    for k in idx:
        child = _state_copy(st)
        if cmdword == "env": child["cwds"] = list(local)
        _analyze_simple({"words": [(x, []) for x in raws[k:]], "redirs": here}, child, home, target, rx, hits, True, depth + 1, pipe_from=pipe_from)
    for text in nested:
        child = _state_copy(st)
        if cmdword == "env": child["cwds"] = list(local)
        _analyze_shell_text(_shell_program_text(text), child, home, target, rx, hits, depth + 1)
    return False
def _control_kind(word):
    if word in ("if", "while", "until", "for", "select", "case"): return {"if": "fi", "while": "done", "until": "done", "for": "done", "select": "done", "case": "esac"}[word]
    return ""
def _analyze_block(items, st, home, target, rx, hits, uncertain=False, depth=0):
    if depth > 12: raise ValueError("shell groups are nested too deeply")
    lastop, control, function_pending, pipe_source = "", [], False, None
    for pos, item in enumerate(items):
        if item[0] == "op":
            lastop = item[1]
            if lastop not in ("|", "|&"): pipe_source = None
            continue
        nextop = items[pos + 1][1] if pos + 1 < len(items) and items[pos + 1][0] == "op" else ""
        pipeline = lastop in ("|", "|&") or nextop in ("|", "|&")
        background = nextop == "&"
        if item[0] == "group" and item[1] == "subshell":
            child = _state_copy(st)
            _analyze_block(item[2], child, home, target, rx, hits, uncertain or bool(control), depth + 1)
            pipe_source = None
            continue
        if item[0] == "group":
            u = uncertain or bool(control) or function_pending or pipeline or background
            child = _state_copy(st)
            _analyze_block(item[2], child, home, target, rx, hits, u, depth + 1)
            if not pipeline:
                if u: _state_merge(st, child)
                else: _state_replace(st, child)
            function_pending = False
            pipe_source = None
            continue
        words = [w for w, _n in item[1].get("words") or []]
        if (len(words) == 1 and pos + 2 < len(items) and items[pos + 1][0] == "group" and items[pos + 1][1] == "subshell"
                and not items[pos + 1][2] and items[pos + 2][0] == "group" and items[pos + 2][1] == "brace"):
            function_pending = True   # POSIX 的 f() { … }：括号不是子 shell，函数体里的 cd 按不确定算
        first = next((x for x in words if x not in ("then", "do", "else", "elif")), "")
        starts_control = first in ("if", "while", "until", "for", "select", "case")
        u = uncertain or bool(control) or starts_control or function_pending or lastop == "||" or background
        source = pipe_source if lastop in ("|", "|&") else None
        if pipeline or u:
            child = _state_copy(st)
            _analyze_simple(item[1], child, home, target, rx, hits, u, depth, pipe_from=source)
            if not pipeline:
                if u: _state_merge(st, child)
                else: _state_replace(st, child)
        else:
            _analyze_simple(item[1], st, home, target, rx, hits, u, depth, pipe_from=source)   # 确定的直线顺序不必为每条简单命令复制一份变量表
        pipe_source = _pipe_output_source(item[1].get("words") or [], source, st, home)
        head = first or (words[0] if words else "")
        kind = _control_kind(head)
        if kind: control.append(kind)
        if head in ("fi", "done", "esac"):
            for j in range(len(control) - 1, -1, -1):
                if control[j] == head: del control[j]; break
        function_pending = function_pending or head == "function"
def _heredoc_free_safe(text):
    """判 shell 文字前剥 heredoc 正文：先走全仓统一 heredoc_free（写文件、提交说明、tasks.py 这些收文字的）；
    它不剥的（如 $(cat <<'EOF' … EOF) 里交给 cat 的正文），对确认不是把标准输入当程序跑、且正文不会展开命令（引号结束标记或正文无 $/反引号）的
    heredoc 也把正文行拿掉，避免正文里的引号/反引号把 shell 词法拆炸。交给 shell/python 等程序跑的 heredoc 照旧留在文字里判。"""
    s = _hook_failclosed.heredoc_free(text)
    if "<<" not in s: return s
    lines = s.split("\n")
    drop, cut = set(), {}
    for line, body, closed, at, literal in _stdin_heredocs(s):
        if not closed: continue
        kinds, err = _stdin_program_kinds_checked(*line)
        if err or kinds: continue   # 切不开、或正文是交给程序跑的：不剥，照旧留在文字里判
        if not literal and any(ch in body for ch in "$`"): continue
        drop.update(at)
        op = at.start - 1   # 开在命令替换里的连操作符一起去掉：正文没了还留着 <<EOF，后面的 shell 词法会把它认成没收尾的替换
        if _subst_heredoc_line(*line) and lines[op].startswith(line[0]) and lines[op].endswith(line[1]) and _HEREDOC_OP.fullmatch(lines[op][len(line[0]):len(lines[op]) - len(line[1])]): cut[op] = line[0] + line[1]
    for i, t in cut.items(): lines[i] = t
    return "\n".join(x for i, x in enumerate(lines) if i not in drop) if drop else s
def _analyze_shell_text(text, st, home, target, rx, hits, depth=0, uncertain=False):
    if depth > 12: raise ValueError("shell text is nested too deeply")
    # 递归解析 $(...) 里的 inner 时也先剥 heredoc 正文：外层 heredoc_free 只剥顶层，$(cat <<'EOF' ... EOF) 的 Markdown 正文
    # 里未配对的引号/反引号会当 shell 词法拆炸。
    text = _heredoc_free_safe(text)
    tokens = _shell_tokens(text, home)
    items, _pos = _parse_shell_items(tokens)
    _analyze_block(items, st, home, target, rx, hits, uncertain, depth)
def _text_instance_private(text, inst, target):
    """超长/解析失败兜底用的文字扫描：命令里明确出现实例 config.json（或 .env）或私密子目录/代码路径才算实例边界；
    只提到实例根下的普通路径（例如 python3 <inst>/tasks.py、docs-agent、守则.md）不算，避免长 tasks.py 命令误报。返回 (instance_config, instance_path)。"""
    if not inst: return False, False
    t, root = str(text or ""), _real(inst).rstrip(os.sep)
    conf = bool(target and target in t)
    hit = conf
    fixed = ("config.json", "state", "logs", "project-secrets", "hooks")
    pos = 0
    while root:
        k = t.find(root, pos)
        if k < 0: break
        pos = k + len(root)
        if pos >= len(t) or t[pos] != os.sep: continue
        m = re.match(r"[^\s'\"`;|&<>()]+", t[pos + 1:])
        tail = m.group(0) if m else ""
        first, rest = (tail.split(os.sep, 1) + [""])[:2]
        if first in fixed or first == ".env" or first.startswith(".env."):
            hit = True
        elif first in ("releases", "current"):
            parts = rest.split(os.sep) if rest else []
            if first == "releases": parts = parts[1:] if parts else []
            if not parts or parts[0] not in ("docs-agent", "workflows"): hit = True
    return conf, hit
def _shell_read_path_hits(cmd, cwd, instance_config="", read_ok=None, instance_root="", cfg=None, private_owner=False):
    home, names = _cred_home(), _cred_home_names()
    rx, text = _cred_rx(home, names), str(cmd or "")
    target = _real(instance_config) if instance_config else ""
    inst = _real(instance_root) if instance_root else (os.path.dirname(target) if target else "")
    coarse = shell_reads_credentials(text, cwd)
    def failclosed():
        ic, ip = _text_instance_private(text, inst, target)
        return {"credentials": bool(coarse or rx.search(text.casefold())),
                "instance_config": ic, "instance_path": ip,
                "claude_output_write": False, "read_paths": [], "read_failed": True}
    if len(text) > 40000:
        ic, ip = _text_instance_private(text, inst, target)
        return {"credentials": bool(coarse), "instance_config": ic,
                "instance_path": ip, "claude_output_write": False, "read_paths": [], "read_failed": True}
    hits = {"credentials": False, "instance_config": False, "instance_path": False, "claude_output_write": False,
            "classify": bool(coarse), "sightings": 0, "unclassified": False, "exc": set(), "read_paths": set(),
            "read_failed": False, "_instance_root": inst, "_cfg": cfg if isinstance(cfg, dict) else {},
            "_private_owner": bool(private_owner)}
    if read_ok is not None: hits["read_ok"] = read_ok
    try:
        st = _cwd_state(cwd)
        _analyze_shell_text(_scan_stdin_heredocs(hits, text, st, home, target, rx), st, home, target, rx, hits)
    except (ValueError, RecursionError): return failclosed()
    cred = hits["credentials"] or (hits["unclassified"] or hits["sightings"] == 0) if coarse else hits["credentials"]
    return {"credentials": bool(cred), "instance_config": hits["instance_config"],
            "instance_path": bool(hits.get("instance_path")), "claude_output_write": hits["claude_output_write"],
            "read_paths": sorted(hits.get("read_paths") or ()), "read_failed": bool(hits.get("read_failed"))}
PATH_RULE_CAPS = {
    "fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list",
    "fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook",
}

def _scan_arith(s, start):
    """扫算术展开 $(( … ))：从 start 处的 $(( 开始，返回 (内部表达式, 结束下标)；括号配不平返回 None。
    算术表达式里的普通括号按层数配对，结尾是第 0 层上的 ))，不把其中的 (( 当子命令解析。"""
    depth, j = 0, start + 3
    while j < len(s):
        c = s[j]
        if c == "\\": j += 2; continue
        if c == "(": depth += 1; j += 1; continue
        if c == ")":
            if depth == 0:
                if j + 1 < len(s) and s[j + 1] == ")": return s[start + 3:j], j + 2
                return None
            depth -= 1; j += 1; continue
        j += 1
    return None

def _skip_heredoc_body(s, j):
    """j 指向 << 操作符：跳过整段 heredoc 正文（行首到结束标记行尾），返回结束标记之后的扫描位置；没有结束标记返回 None。"""
    m = _HEREDOC_OP.match(s, j)
    if not m: return None
    dash, term = m.group(1), m.group(3) or m.group(5)
    nl = s.find("\n", m.end())
    if nl < 0: return None
    k = nl + 1
    while k <= len(s):
        e = s.find("\n", k)
        line = s[k:] if e < 0 else s[k:e]
        if (line.lstrip("\t") if dash else line) == term: return len(s) if e < 0 else e + 1
        if e < 0: return None
        k = e + 1
    return None
def _scan_dollar_sub(s, start):
    depth, quote, esc, j = 1, "", False, start + 2
    while j < len(s):
        c = s[j]
        if esc:
            esc = False; j += 1; continue
        if c == "\\" and quote != "'":
            esc = True; j += 1; continue
        if quote:
            if c == quote: quote = ""
            j += 1; continue
        if c in ("'", '"'):
            quote = c; j += 1; continue
        if s.startswith("$((", j):
            r = _scan_arith(s, j)
            if not r: return None
            _inner, j = r; continue
        if s.startswith("<<", j) and not s.startswith("<<<", j):
            nxt = _skip_heredoc_body(s, j)
            if nxt is None: return None
            j = nxt; continue
        if c == "(": depth += 1; j += 1; continue
        if c == ")":
            depth -= 1
            if depth == 0: return s[start + 2:j], j + 1
            j += 1; continue
        j += 1
    return None

def _scan_backtick(s, start):
    esc = False
    for j in range(start + 1, len(s)):
        c = s[j]
        if esc:
            esc = False; continue
        if c == "\\":
            esc = True; continue
        if c == "`": return s[start + 1:j], j + 1
    return None

def _extract_substitutions(cmd):
    """命令替换先抽出来递归判；外层原位留一个普通词。单引号里的替换不执行，双引号里的照常执行。"""
    s, out, buf, quote, esc, n, i = str(cmd or ""), [], [], "", False, 0, 0
    while i < len(s):
        c = s[i]
        if esc:
            buf.append(c); esc = False; i += 1; continue
        if c == "\\" and quote != "'":
            buf.append(c); esc = True; i += 1; continue
        if quote:
            if c == quote:
                quote = ""; buf.append(c); i += 1; continue
            active = quote == '"' and ((c == "$" and i + 1 < len(s) and s[i + 1] == "(") or c == "`")
            if not active:
                buf.append(c); i += 1; continue
        elif c in ("'", '"'):
            quote = c; buf.append(c); i += 1; continue
        elif not ((c == "$" and i + 1 < len(s) and s[i + 1] == "(") or c == "`"):
            buf.append(c); i += 1; continue
        r = _scan_dollar_sub(s, i) if c == "$" else _scan_backtick(s, i)
        if not r: raise ValueError("unclosed command substitution")
        inner, i = r
        if c == "`": inner = inner.replace("\\`", "`")
        n += 1; out.append(inner); buf.append("\0YB_SUB_" + str(n) + "\0")
    return "".join(buf), out

def _scan_quote(s, start):
    """扫一对引号，返回 (原文, 去掉引号和转义后的文本, 结束下标, 双引号里有没有命令替换)。"""
    q, raw, cooked, subst, j = s[start], [], [], False, start + 1
    while j < len(s):
        c = s[j]
        if c == q: return "".join(raw), "".join(cooked), j + 1, subst
        if q == '"' and c == "\\" and j + 1 < len(s) and s[j + 1] in '\\"$`\n':
            raw.append(c); raw.append(s[j + 1])
            if s[j + 1] != "\n": cooked.append(s[j + 1])
            j += 2; continue
        if q == '"' and (c == "`" or (c == "$" and j + 1 < len(s) and s[j + 1] == "(")): subst = True
        raw.append(c); cooked.append(c); j += 1
    return None

def _ansi_cooked(raw):
    """bash 的 $'...' 里常见的反斜杠转义。只用于判断命令词，不执行任何内容。"""
    out, i = [], 0
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
              "\\": "\\", "'": "'", '"': '"', "?": "?"}
    while i < len(raw):
        if raw[i] != "\\" or i + 1 >= len(raw):
            out.append(raw[i]); i += 1; continue
        c = raw[i + 1]; i += 2
        if c in simple: out.append(simple[c]); continue
        if c in ("x", "u", "U"):
            n = {"x": 2, "u": 4, "U": 8}[c]
            digits = raw[i:i + n]
            take = 0
            while take < len(digits) and digits[take] in "0123456789abcdefABCDEF": take += 1
            if take:
                out.append(chr(int(digits[:take], 16))); i += take
            continue
        if c in "01234567":
            digits = c + raw[i:i + 2]
            take = 1
            while take < 3 and take < len(digits) and digits[take] in "01234567": take += 1
            out.append(chr(int(digits[:take], 8))); i += take - 1; continue
        if c == "c" and i < len(raw):
            out.append(chr(ord(raw[i].upper()) & 0x1f)); i += 1; continue
        out.append(c)
    return "".join(out)

def _scan_parameter(s, start):
    """${...} 的内容。这里只为继续往里找命令替换，不按 shell 求值。"""
    depth, quote, esc = 1, "", False
    for j in range(start + 2, len(s)):
        c = s[j]
        if esc:
            esc = False; continue
        if c == "\\" and quote != "'":
            esc = True; continue
        if quote:
            if c == quote: quote = ""
            continue
        if c in ("'", '"'):
            quote = c; continue
        if c == "{": depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0: return s[start + 2:j], j + 1
    return None

def _lex_shell(cmd, segs=None, split_redirs=True, quoted=None):
    """把一条 shell 文本拆成词。返回 (本层词, 分隔符, 引号/替换里的文本, 有没有命令替换)；只取词形，不执行。
    segs 给了列表时，另外按分隔符（换行、; & |、括号、词首的 # 注释）把词分段追加进去。split_redirs 为真时重定向也分段
    （每段第一个词可能是重定向后的路径，凭据护栏用）；为假时重定向符留在本段词里，命令护卫按执行顺序判。
    quoted 给了列表时，每个词另交一条等长的标记（引号里、反斜杠转义来的字符是 q，裸的是 .）：shell 还会不会展开这个词要看它。"""
    s, words, ops, nested, cur, qcur, i = str(cmd or ""), [], [], [], [], [], 0
    started, substitution = False, False
    mark = [0]   # segs 用：当前段在 words 里的起点

    def put(ch, from_quote):
        cur.append(ch); qcur.append("q" if from_quote else ".")

    def endword():
        nonlocal cur, qcur, started
        if started:
            words.append("".join(cur))
            if quoted is not None: quoted.append("".join(qcur))
        cur, qcur, started = [], [], False

    def endseg():
        endword()
        if segs is not None and len(words) > mark[0]: segs.append(words[mark[0]:])
        mark[0] = len(words)

    while i < len(s):
        c = s[i]
        if c in " \t\r": endword(); i += 1; continue
        if c == "\n": endseg(); ops.append(";"); i += 1; continue
        if c == "#" and not started:
            endseg(); j = s.find("\n", i + 1); i = len(s) if j < 0 else j; continue
        if c in ";&|(){}":
            endseg(); ops.append(c); i += 1; continue
        if c in "<>":
            process_sub = i + 1 < len(s) and s[i + 1] == "("
            if split_redirs: endseg()
            else:
                endword()
                if not process_sub: put(c, False); started = True
            ops.append(c)
            if process_sub:
                r = _scan_dollar_sub(s, i)   # <(...) / >(...) 和 $(...) 的括号形状相同
                if not r: raise ValueError("unclosed process substitution")
                inner, i = r; nested.append(inner); substitution = True; continue
            i += 1; continue
        if c == "\\":
            if i + 1 >= len(s): raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            put(s[i + 1], True); started = True; i += 2; continue
        if c in ("'", '"') or (c == "$" and i + 1 < len(s) and s[i + 1] in ("'", '"')):
            ansi, qpos = c == "$" and s[i + 1] == "'", i + 1 if c == "$" else i
            r = _scan_quote(s, qpos)
            if not r: raise ValueError("unclosed quote")
            raw, cooked, end, qsub = r
            if ansi:
                cooked = _ansi_cooked(raw); nested.append(cooked)
            nested.append(raw)
            for ch in cooked: put(ch, True)
            started = True; substitution = substitution or qsub; i = end; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            r = _scan_dollar_sub(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; nested.append(inner); put("\0", True); started = True; substitution = True; continue
        if c == "`":
            r = _scan_backtick(s, i)
            if not r: raise ValueError("unclosed command substitution")
            inner, i = r; nested.append(inner); put("\0", True); started = True; substitution = True; continue
        if c == "$" and i + 1 < len(s) and s[i + 1] == "{":
            r = _scan_parameter(s, i)
            if not r: raise ValueError("unclosed parameter expansion")
            inner, i = r; nested.append(inner); put("\0", True); started = True; substitution = True; continue
        put(c, False); started = True; i += 1
    endseg()
    return words, ops, nested, substitution

def shell_words_recursive(cmd, depth=0):
    """整层命令的词；引号里的内容按 shell 文本再拆一遍，替换里的命令也递归拆。"""
    if depth > 8: raise ValueError("shell quoting is nested too deeply")
    words, ops, nested, substitution = _lex_shell(cmd)
    out = list(words)
    for text in nested:
        if text: out.extend(shell_words_recursive(text, depth + 1)[0])
    return out, ops, substitution

def simple_echo_or_printf(cmd):
    """整条命令是不是只有 echo/printf 和它的重定向：没有管道、分号、子命令或替换。切不开时报错，由调用方按命中处理。"""
    words, ops, _nested, substitution = _lex_shell(cmd)
    if substitution or any(c not in "<>" for c in ops): return False
    return bool(words) and words[0] in ("echo", "printf")

def _prefix_parts(prefix):
    try: return shlex.split(prefix)
    except ValueError: return [x for x in prefix.split() if x]

def _command_word_is(word, prefix):
    return bool(prefix) and (word == prefix or word.endswith("/" + prefix))

def strict_shell_rule_match(spec, cmd):
    """非 Claude harness 的 shell 前缀规则：整条命令拆词后任何位置命中都算；简单 echo/printf 是唯一例外。"""
    if not spec.endswith(":*"): return shell_rule_match(spec, cmd)
    prefix = spec[:-2]
    try:
        simple = simple_echo_or_printf(cmd)
        words, _ops, _substitution = shell_words_recursive(cmd)
    except ValueError: return True   # 切不开时 shell 拒绝规则按命中处理：失败关闭
    if simple: return False
    parts = _prefix_parts(prefix)
    if not parts: return False
    if len(parts) == 1: return any(_command_word_is(x, parts[0]) for x in words)
    n = len(parts)
    return any(_command_word_is(words[i], parts[0]) and words[i + 1:i + n] == parts[1:] for i in range(0, len(words) - n + 1))

_ASSIGN_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")

def _skip_assignments(words):
    i = 0
    while i < len(words) and _ASSIGN_WORD.match(words[i] or ""): i += 1
    return i

def _strip_control(words):
    w = list(words)
    while w and w[0] in ("then", "do", "else", "elif", "if", "while", "until", "!"): w = w[1:]
    return w

def _shell_c_command_index(words):
    """sh/bash 词列里由 -c 指出的命令串下标。短选项可以连写（-lc、-xc）；
    -o/-O 后面是它的参数，那个参数里的 c 不是命令开关。遇到第一个非选项或 -- 就不是 shell 自己的选项区了。"""
    i, long_takes = 1, {"--init-file", "--rcfile"}
    while i < len(words):
        x = words[i]
        if x == "--" or not x.startswith("-") or x == "-": return None
        if x in long_takes: i += 2; continue
        if x.startswith("--"): i += 1; continue
        cluster = x[1:]
        j = 0
        while j < len(cluster):
            ch = cluster[j]
            if ch == "c": return i + 1
            if ch in ("o", "O"):
                if j + 1 == len(cluster): i += 1   # 参数在下一个词
                break   # 余下的是 -o/-O 的参数，不是选项
            j += 1
        i += 1
    return None

def _option_end(words, takes=(), assignments=False, dash_option=False):
    """外壳程序选项区的结束下标。takes 是带一个值的选项；短选项的值连写时只占当前词。认不全的选项按不占下一个词处理。"""
    i = 1
    while i < len(words):
        x = words[i]
        if x == "--": return i + 1
        if x == "-" and dash_option: i += 1; continue
        if x.startswith("--"):
            if "=" in x: i += 1; continue
            i += 2 if x in takes else 1
            continue
        if x.startswith("-") and x != "-":
            if x in takes: i += 2; continue
            if len(x) > 2:
                hit = next((j for j, ch in enumerate(x[1:]) if "-" + ch in takes), None)
                if hit is not None:
                    i += 2 if hit + 1 == len(x) - 1 else 1
                    continue
            i += 1; continue
        if assignments and _ASSIGN_WORD.match(x): i += 1; continue
        break
    return i

def _launcher_inner(words):
    """会另外起一条命令的常用外壳和前置程序。返回候选下标和要递归拆的命令串；调用方递归剥到剥不动为止。"""
    if not words: return [], []
    cmd, idx, nested = os.path.basename(words[0]), [], []

    def add(i):
        if 0 <= i < len(words) and i not in idx: idx.append(i)

    if cmd in ("nohup", "command", "builtin", "setsid"):
        add(_option_end(words))
    elif cmd == "exec":
        add(_option_end(words, takes=("-a",)))
    elif cmd == "time":
        add(_option_end(words, takes=("-o", "-f", "--output", "--format")))
    elif cmd == "nice":
        add(_option_end(words, takes=("-n", "--adjustment")))
    elif cmd == "ionice":
        add(_option_end(words, takes=("-c", "-n", "-p", "-P", "-u", "--class", "--classdata", "--pid", "--pgid", "--uid")))
    elif cmd == "stdbuf":
        add(_option_end(words, takes=("-i", "-o", "-e", "--input", "--output", "--error")))
    elif cmd == "timeout":
        i = _option_end(words, takes=("-k", "--kill-after", "-s", "--signal"))
        if i < len(words): i += 1
        add(i)
    elif cmd == "chrt":
        i = _option_end(words, takes=("-T", "-P", "-D", "--sched-runtime", "--sched-period", "--sched-deadline"))
        if i < len(words): i += 1
        add(i)
    elif cmd == "taskset":
        i, cpu_list = 1, False
        while i < len(words):
            x = words[i]
            if x == "--": i += 1; break
            if x in ("-c", "--cpu-list"):
                cpu_list = True; i += 2; continue
            if (x.startswith("-c") and len(x) > 2) or x.startswith("--cpu-list="):
                cpu_list = True; i += 1; continue
            if x.startswith("-") and x != "-": i += 1; continue
            break
        if i < len(words) and not cpu_list: i += 1
        add(i)
    elif cmd == "sudo":
        takes = ("-u", "-g", "-h", "-p", "-C", "-T", "-R", "-D", "-U", "-c", "-r", "-t",
                 "--user", "--group", "--host", "--prompt", "--close-from", "--login-timeout", "--command-timeout",
                 "--chdir", "--chroot", "--login-class", "--role", "--type")
        add(_option_end(words, takes=takes, assignments=True))
    elif cmd == "xargs":
        takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s",
                 "--arg-file", "--delimiter", "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
        add(_option_end(words, takes=takes))
    elif cmd == "env":
        takes = ("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0")
        add(_option_end(words, takes=takes, assignments=True, dash_option=True))
        for i, x in enumerate(words[1:], 1):
            if x in ("-S", "--split-string") and i + 1 < len(words): nested.append(words[i + 1])
            elif x.startswith("-S") and len(x) > 2: nested.append(x[2:])
            elif x.startswith("--split-string="): nested.append(x.split("=", 1)[1])
    elif cmd == "systemd-run":
        takes = ("-H", "-M", "-u", "-p", "-E", "--host", "--machine", "--unit", "--property", "--description", "--slice", "--service-type",
                 "--uid", "--gid", "--nice", "--working-directory", "--setenv", "--path-property", "--socket-property", "--expand-environment",
                 "--timer-property", "--on-active", "--on-boot", "--on-startup", "--on-unit-active", "--on-unit-inactive", "--on-calendar", "--watchdog")
        add(_option_end(words, takes=takes))
    elif cmd == "find":
        for i, x in enumerate(words[1:], 1):
            if x in ("-exec", "-execdir"): add(i + 1)
    elif cmd == "ssh":
        takes = ("-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-R", "-S", "-W", "-w")
        i = _option_end(words, takes=takes)
        if i < len(words):
            add(i + 1)
            if i + 1 < len(words): nested.append(" ".join(words[i + 1:]))
    elif cmd == "busybox":
        add(1)
    elif cmd in SHELL_NAMES:
        k = _shell_c_command_index(words)
        if k is not None and k < len(words): nested.append(words[k])
    elif cmd == "eval" and len(words) > 1:
        raw = " ".join(words[1:])
        nested.append(raw)
        grouped = " ".join(shlex.quote(x) if any(c.isspace() for c in x) else x for x in words[1:])
        if grouped != raw: nested.append(grouped)
        idx.append(1)
    elif cmd not in _NON_SHELL_C:
        k = _shell_c_command_index(words)
        if k is not None and k < len(words): nested.append(words[k])
    return idx, nested

def _command_word_variants(part):
    """一个 shell 片段的候选命令词列：原样、去掉复合命令保留字、去掉赋值前缀、递归去掉会再起命令的外壳。
    词列不再拼回去：引号包住的一个参数仍是一个词，句子里提到命令文字不会变成命令位置。"""
    out, nested, seen = [], [], set()

    def add(words):
        key = tuple(words)
        if words and key not in seen:
            seen.add(key); out.append(list(words)); return True
        return False

    def launchers(words, depth=0):
        if depth > 12: raise ValueError("command launchers are nested too deeply")
        idx, inner = _launcher_inner(words)
        nested.extend(inner)
        for k in idx:
            rest = words[k:]
            if add(rest): launchers(rest, depth + 1)

    if not part: return out, nested
    add(part)
    w = _strip_control(part)
    if w != part: add(w)
    launchers(w)
    i = _skip_assignments(w)
    if i:
        add(w[i:]); launchers(w[i:])
    return out, nested

def _command_line_parts(cmd):
    """shell 文本本层按真正的命令分隔切成词列：用 _lex_shell 的同一份词法，# 只在词首是注释，重定向不冒充新命令。"""
    parts = []
    _lex_shell(cmd, parts, split_redirs=False)
    return parts

def shell_word_segments(cmd, depth=0):
    """shell 命令拆成候选命令词列。命令替换、sh -c 和 eval 的字面参数递归拆；切不开时报错，由调用方按命中处理。"""
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, substitutions = _extract_substitutions(_proc_sub_as_cmdsub(cmd))
    parts = _command_line_parts(masked)
    out, seen = [], set()

    def add(words):
        key = tuple(words)
        if words and key not in seen:
            seen.add(key); out.append(words)

    for part in parts:
        variants, nested = _command_word_variants(part)
        for words in variants: add(words)
        for text in nested + substitutions:
            for x in shell_word_segments(text, depth + 1): add(x)
        substitutions = []
    return out

def shell_segments(cmd, depth=0):
    """shell 命令拆成候选命令头。命令替换、sh -c 和 eval 的字面参数递归拆；切不开时报错，由调用方按命中处理。"""
    out = []
    for words in shell_word_segments(cmd, depth):
        text = " ".join(words).strip()
        if text and text not in out: out.append(text)
    return out

def _part_heads(part, depth, out, laundered=False):
    """一段命令里真正执行的命令词列，追加进 out：去掉保留字和赋值前缀，会再起命令的外壳程序（sudo、env、xargs、find -exec 这些）换成它们起的
    那几条（一段里带起几条就列几条），递归到剥不动为止；sh -c、eval 的字面参数按命令再拆。
    每条是 (词列, 干净)：剥掉过赋值前缀、经外壳程序倒手、命令词带路径分隔（evilbin/git、/opt/x/git）都算不干净——
    带限定的 shell 只认干净的：这些写法下"git"两个字保证不了跑的是真 git（secfix A/B）。"""
    if depth > 12: raise ValueError("command launchers are nested too deeply")
    w = _strip_control(list(part))
    skipped = _skip_assignments(w)
    if skipped: laundered = True
    w = w[skipped:]
    if not w: return
    idx, nested = _launcher_inner(w)
    if not idx: out.append((w, not laundered and "/" not in w[0] and os.sep not in w[0]))
    for k in idx:
        if w[k:]: _part_heads(w[k:], depth + 1, out, laundered=True)
    for text in nested:
        for hw in shell_command_heads(text, depth + 1):
            out.append((hw[0], True))   # 命令替换里跑什么取决于替换结果，按不干净算
    return

def shell_command_heads(cmd, depth=0):
    """一条 shell 命令里每一段真正执行的命令的词列（整条命令按 ;、&&、管道、换行分段，每段见 _part_heads）。
    命令替换里的命令递归拆；切不开抛 ValueError，由调用方按不放行处理。给带限定的 shell 用：每一段都得落在限定里。"""
    if depth > 8: raise ValueError("command substitution is nested too deeply")
    masked, substitutions = _extract_substitutions(_proc_sub_as_cmdsub(cmd))
    parts = _command_line_parts(masked)
    out = []
    for part in parts:
        _part_heads(part, depth, out)
    for text in substitutions:
        out.extend(shell_command_heads(text, depth + 1))
    return out

def _spec_parts(spec):
    """一条 shell 限定钩子能判时的词列：前缀:* 去掉结尾的 :*，整条命令原样；别的通配写法判不了，返回空。"""
    core = spec[:-2] if spec.endswith(":*") else spec
    if not core.strip() or any(c in core for c in "*?[]"): return []
    return core.split()

def simple_shell_words(cmd, heredoc_tail=False, quoted=None):
    """剥掉安全 heredoc 后是不是正好一条简单命令。换行、分隔符、管道、重定向、后台符、命令/参数替换、切不开都不是；
    # 只在词首由 _lex_shell 按注释剥掉。heredoc 剥掉正文会留下结束换行，只有这一种尾巴不算第二条命令。
    返回 (词列, 切不开的原因)。不是简单命令时词列是 None；原因空串表示只是形状不符，非空表示词法本身拿不准。"""
    if heredoc_tail:
        cmd = cmd.rstrip(" \t\r\n")   # cut_heredocs 留下的结束标记换行；不剥掉会把唯一合法 heredoc 也误拒
    elif "\n" in cmd or "\r" in cmd:
        return None, ""
    else:
        cmd = cmd.rstrip(" \t")   # 行尾空格不影响这是不是同一条命令；换行不是空格，不能放宽
    if "\n" in cmd or "\r" in cmd: return None, ""
    if quoted is not None: quoted.clear()
    try: words, ops, _nested, substitution = _lex_shell(cmd, quoted=quoted)
    except ValueError as e: return None, str(e) or type(e).__name__
    if substitution or ops or not words: return None, ""
    if any("\0" in w for w in words): return None, ""
    return words, ""

# Bash(git:*) 的白名单（secfix A）。名单本身同时写在文件头；改一边必须同步另一边。
GIT_SUBCOMMANDS = frozenset((
    "add", "am", "apply", "blame", "branch", "cat-file", "check-attr", "check-ignore", "check-ref-format",
    "cherry-pick", "checkout", "checkout-index", "clean", "commit", "commit-tree", "config", "count-objects",
    "describe", "diff", "diff-index", "diff-tree", "fetch", "format-patch", "fsck", "grep", "log",
    "ls-files", "ls-remote", "ls-tree", "merge", "merge-base", "merge-file", "merge-tree", "mv", "pull", "push",
    "range-diff", "read-tree", "rebase", "reflog", "remote", "reset", "restore", "rev-list", "rev-parse", "revert",
    "rm", "shortlog", "show", "show-ref", "stash", "status", "symbolic-ref", "tag", "update-index", "verify-commit",
    "verify-tag", "write-tree", "for-each-ref",
))
GIT_SAFE_GLOBAL_FLAGS = frozenset((
    "--no-pager", "--paginate", "-P", "--no-replace-objects", "--literal-pathspecs", "--glob-pathspecs",
    "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-advice",
))
# 危险长选项的一张表（不带前导 --；secfix A）：这些选项能换成外部程序、外部配置、gitdir/工作树或模板。
# git 的长选项认唯一前缀，所以判定不是精确比：--xxx（= 前的名字，长度≥2）是这里任何一个选项的前缀就拒（secfix4：
# --ex= 就是 --exec）；只写一个字母的“长选项”（push --e=、ls-remote --u=，真 git 2.56.1 上都起程序）没有正当写法，一律拒。
# 这张表和下面的几条只是防误操作：git 起外部程序的路子很多，靠看命令文字堵不全，安全边界是沙箱（docs/boundary.md）。
GIT_FORBIDDEN_LONG = frozenset((
    "upload-pack", "receive-pack", "exec", "exec-path", "open-files-in-pager", "template", "separate-git-dir",
    "config", "config-env", "extcmd", "git-dir", "work-tree", "namespace",
))
GIT_REBASE_FORBIDDEN_LONG = frozenset(("exec", "interactive"))
GIT_CONFIG_READ_FLAGS = frozenset(("--local", "--global", "--system", "--worktree", "--no-includes", "--includes", "--null", "-z", "--name-only", "--show-origin", "--show-scope"))

def _git_long_name(w):
    """一个长选项 = 前的名字（不带前导 --，小写）；不是长选项返回空串。"""
    s = str(w or "")
    if not s.startswith("--") or s == "--": return ""
    return s[2:].split("=", 1)[0].casefold()

def _git_long_prefix_hit(w, names):
    """这个长选项（或它的唯一缩写）是不是表里某项。git 认唯一前缀：缩写 2 个字母起按前缀比，只写 1 个字母的一律算命中。"""
    name = _git_long_name(w)
    return len(name) == 1 or (len(name) >= 2 and any(x.startswith(name) for x in names))

def _git_forbidden_word(w):
    """git 命令行里明确能换成外部程序、外部配置、gitdir/工作树或外部传输的写法。短横选项大小写敏感；长选项连同唯一缩写一起拒。
    短选项合并里带大写 O 的拒：git grep 的 -O[<pager>] 会开分页器，-nOtouch 这样的合并写法以前只认 -O 打头的。"""
    s = str(w)
    lw = s.casefold()
    if "ext::" in lw: return True
    if s.startswith("-c") and not s.startswith("--"): return True   # 全局 -c，也保守拒掉子命令的 -c 连用写法
    if s.startswith("-") and not s.startswith("--") and s != "-" and "O" in s[1:]: return True
    return _git_long_prefix_hit(s, GIT_FORBIDDEN_LONG)

def _git_rebase_bad_word(w):
    """rebase 会交互或执行命令的写法：-x/--exec（含 -xcmd、--exec=cmd）和 -i/--interactive。长选项缩写和危险表同一个判法；
    短选项可以连写，遇到第一个带值的选项（-C/-S/-r/-s/-X）后余下的是它的值，不再按选项字母看。"""
    s = str(w or "")
    if s.startswith("-") and not s.startswith("--") and s != "-":
        for ch in s[1:]:
            if ch in ("i", "x"): return True
            if ch in ("C", "S", "r", "s", "X"): break
    return _git_long_prefix_hit(s, GIT_REBASE_FORBIDDEN_LONG)

def _git_subcommand_index(words):
    """git 全局安全选项后的子命令下标。只认少数无值选项和 -C <目录>；--git-dir/--work-tree/-c/别的写法一概不认。"""
    i = 1
    while i < len(words):
        w = words[i]
        if w == "-C":
            if i + 1 >= len(words): return None
            i += 2
        elif w in GIT_SAFE_GLOBAL_FLAGS:
            i += 1
        elif w.startswith("-"):
            return None
        else:
            break
    return i if i < len(words) else None

def _git_config_readonly(args):
    """git config 只放查询：--get 键 [值模式]，--list/-l。写操作、--file/--blob/--add/--unset 和所有没点名的选项都不放。"""
    mode, positional = "", []
    for w in args:
        if w in ("--get", "--list", "-l"):
            if mode: return False
            mode = w
        elif w in GIT_CONFIG_READ_FLAGS:
            continue
        elif w.startswith("-"):
            return False
        else:
            positional.append(w)
    if mode == "--get": return len(positional) in (1, 2)
    if mode in ("--list", "-l"): return not positional
    return False

def _git_remote_readonly(args):
    """git remote 只放只读形态：裸 remote、-v/--verbose、show [-n] <名>、get-url <名>。"""
    if not args or args in (["-v"], ["--verbose"]): return True
    op = args[0]
    if op == "get-url": return len(args) == 2 and not args[1].startswith("-")
    if op != "show": return False
    positional = []
    for w in args[1:]:
        if w == "-n": continue
        if w.startswith("-"): return False
        positional.append(w)
    return bool(positional)

def _git_expands_word(word, flags):
    """git 的这个参数 shell 还会展开：没加引号的 * ? [ （通配符，.g* 就拼得出 .git/，词里却没有 .git 字样）。
    引号里、反斜杠转义来的字符按文字算（flags 是 simple_shell_words 交的逐字符标记）。花括号展开不用在这里管：
    花括号本身就不是一条简单命令，前面已经拒了。"""
    return any(f != "q" and ch in "*?[" for ch, f in zip(str(word or ""), flags or ""))

def _git_c_dirs_inside(words, cwd):
    """git -C 的每个目录都落在本任务工作树（这次调用的 cwd）里：按 git 的做法一个个换过去再解析，软链和 .. 解开以后比。
    没给 cwd 算不在；路径解不开（家目录都定不了的 ~）让错照常抛出去，交给失败关闭外壳整条拦。"""
    if not cwd: return False
    root = _real(cwd)
    cur = root
    for i, w in enumerate(words):
        if w != "-C": continue
        if i + 1 >= len(words): return False
        cur = _real(os.path.join(cur, os.path.expanduser(words[i + 1])))
        if not under(cur, root): return False
    return True

def _git_effective_cwd(words, cwd):
    """git 全局 -C 依次换过去的落点。白名单已经核过每个 -C 都在本任务工作树里，这里只算相对路径该按哪个目录解。"""
    root = _real(cwd or "")
    cur, i = root, 1
    while i < len(words):
        w = words[i]
        if w == "-C" and i + 1 < len(words):
            cur = _real(os.path.join(cur, os.path.expanduser(words[i + 1]))); i += 2; continue
        if w in GIT_SAFE_GLOBAL_FLAGS: i += 1; continue
        break
    return cur

def _git_shell_var(s):
    return bool(re.search(r"\$(?:[A-Za-z_][\w]*|\{[^}]+\})", str(s or "")))

def _git_word_inside(w, root):
    """一个要写/读文件的路径参数解开以后是不是落在 root 里。- 是 stdin/stdout；变量展开算不出，按外面拒。"""
    s = str(w or "")
    if not s or s == "-": return True
    if _git_shell_var(s): return False
    p = os.path.expanduser(s)
    if not os.path.isabs(p): p = os.path.join(root, p)
    return under(_real(p), root)

def _git_option_writes_inside(args, root, names):
    """--output=/--prefix= 这类写文件的选项落点在工作树里。等号和分开写两种都认；没写值、变量展开按越界拒。"""
    for i, w in enumerate(args):
        val = None
        for name in names:
            if w.startswith(name + "="): val = w.split("=", 1)[1]
            elif w == name and i + 1 < len(args): val = args[i + 1]
        if val is not None and not _git_word_inside(val, root): return False
    return True

def _git_noindex_paths_inside(args, root):
    """git grep/diff --no-index 的位置参数都在工作树里。第一个词多半是搜索词：按普通相对路径解也在树里，不误拦；
    选项的分离值一并按路径核（-f/--file 这种本来就会读文件），看不懂的变量按越界拒。"""
    if "--no-index" not in args: return True
    for w in args:
        if w in ("--", "--no-index"): continue
        if w.startswith("--"):
            if "=" in w:
                v = w.split("=", 1)[1]
                if (_git_shell_var(v) or v.startswith(("/", "~", ".", ".."))) and not _git_word_inside(v, root): return False
            continue
        if w.startswith("-") and w != "-": continue
        if not _git_word_inside(w, root): return False
    return True

def git_whitelist_ok(words, quoted=None, cwd=None):
    """一条简单命令是不是白名单内的 git。第一个词必须正好是 git；未知子命令、仓库别名和所有 git 自带但没点名的子命令都拒。
    参数里没加引号的通配符拒；-C 只许指向本任务工作树里（要给 cwd）。"""
    if len(words) < 2 or words[0] != "git" or any(_git_forbidden_word(w) for w in words): return False
    if any(_git_expands_word(w, q) for w, q in zip(words, quoted or [])): return False
    if words[1:] == ["-h"]: return True   # git 自己的短用法：只读，不开分页器
    idx = _git_subcommand_index(words)
    if idx is None or not _git_c_dirs_inside(words, cwd): return False
    sub, args = words[idx], words[idx + 1:]
    if sub not in GIT_SUBCOMMANDS: return False
    if sub == "config": return _git_config_readonly(args)
    if sub == "remote": return _git_remote_readonly(args)
    if sub == "rebase" and any(_git_rebase_bad_word(w) for w in args): return False
    gcwd = _git_effective_cwd(words, cwd)
    if sub in ("grep", "diff") and not _git_noindex_paths_inside(args, gcwd): return False
    if not _git_option_writes_inside(args, gcwd, ("--output",)): return False
    if sub == "checkout-index" and not _git_option_writes_inside(args, gcwd, ("--prefix",)): return False
    return True

def shell_qualifier_miss(sc, cmd, raw=None, cwd=None):
    """范围-工具只给了带限定的 shell（Bash(git:*)，没有不带限定的 Bash）时，返回 (第一个不匹配的词, 切不开的原因)；匹配两个都空。
    名单里有整个 Bash、或者没有限定时不用核。限定里判不了的写法（空限定、通配）不猜；命令不是一条简单命令也不猜：整条不放（第一个返回 ?）。
    cmd 是剥掉 heredoc 正文后的（wfpath.cut_heredocs，和别的护栏同一份）；剥不动（没有结束标记、bash 会展开、多行引号）按判不清整条不放。"""
    pc = _pc()
    state = pc.shell_scope_rules(sc.get("tools")) if pc else {"whole": False, "qualified": []}
    if state["whole"] or not state["qualified"]: return "", ""
    if raw is not None and raw == cmd and re.search(r"<<-?[\'\"]?[A-Za-z_]", raw): return "?", "heredoc"
    rules = [(spec, _spec_parts(spec)) for spec in state["qualified"]]
    judgeable = [(spec, parts) for spec, parts in rules if parts]
    if not judgeable: return "?", ""
    quoted = []
    words, lex_error = simple_shell_words(cmd, heredoc_tail=raw is not None and raw != cmd, quoted=quoted)
    if words is None: return "?", lex_error
    for spec, parts in judgeable:
        prefix = spec.endswith(":*")
        if not (words[0] == parts[0] and words[1:len(parts)] == parts[1:] and (prefix or len(words) == len(parts))): continue
        # 第一个词是 git 的前缀限定都还得过白名单（升级前档案里可能留着 Bash(git :*) 这种写法，它按前缀等于整个 git）
        if parts[0] == "git" and prefix and not git_whitelist_ok(words, quoted=quoted, cwd=cwd): continue
        return "", ""
    return words[0], ""

# .git 元数据边界（secfix A）：带范围成员不能用结构化写工具或 Bash 命令行直接碰任何 .git 目录/文件本体和下面内容。
_GIT_META_RE = re.compile(r'''(?:^|[\s/\\"'`=:,(){}<>])\.git(?:/|$|[\s"'`),;\\])''')

def path_has_git_component(path):
    """路径里有没有正好叫 .git 的一级（realpath 后判；.gitignore/.gitattributes 不算）。"""
    parts = os.path.normpath(str(path or "")).split(os.sep)
    return ".git" in parts

def _git_message_word_indexes(words):
    """git commit/tag/merge/stash 的 -m/--message 参数是提交说明文字，不是路径；里面的 .git 字样不算碰元数据。"""
    if not words or words[0] != "git": return set()
    idx = _git_subcommand_index(words)
    if idx is None or words[idx] not in ("commit", "tag", "merge", "stash"): return set()
    skip = set()
    for i, w in enumerate(words):
        if w in ("-m", "--message") and i + 1 < len(words): skip.add(i + 1)
        elif w.startswith("--message=") or (w.startswith("-m") and len(w) > 2): skip.add(i)
    return skip

def shell_touches_git_metadata(cmd, depth=0):
    """shell 命令拆开后的词里有没有指向 .git 的路径/片段。提交说明是文字；命令替换、sh -c/eval 里的命令递归拆。
    词法拆不开但文字里看着像，按碰到处理（失败关闭）。"""
    try: segments = shell_word_segments(str(cmd or ""), depth)
    except ValueError: return bool(_GIT_META_RE.search(str(cmd or "")))
    for words in segments:
        skip = _git_message_word_indexes(words)
        if any(_GIT_META_RE.search(w) for i, w in enumerate(words) if i not in skip): return True
    return False

def shell_rule_match(spec, cmd):
    """shell 规则逐段判：复合命令里任何一段命中都算命中；切不开按命中处理（拒绝规则失败关闭）。"""
    import fnmatch
    try: segments = shell_segments(cmd)
    except ValueError: return True   # 切不开时 shell 拒绝规则按命中处理：失败关闭
    if spec.endswith(":*"):
        prefix = spec[:-2]
        return any(x.startswith(prefix) for x in segments)
    if "*" in spec: return any(fnmatch.fnmatchcase(x, spec) for x in segments)
    return any(x == spec for x in segments)

def rule_spec_judgable(cap, spec):
    """这条带参数的规则能不能在中立事件上判。路径类能力的 fnmatch 和 shell 前缀能判；domain 这类没有中立目标语义的规则判不了。"""
    if not spec: return True
    if cap == "shell.exec": return True
    return cap in PATH_RULE_CAPS

def rule_match(rule, cap, ti, cwd, strict_shell=False):
    """Narrow Claude-settings rule matcher used for instance deny_extra: Tool or Tool(spec). Path specs use fnmatch; non-Claude shell prefixes apply to every shell word."""
    pc = _pc()
    if not pc: return False
    rcaps, spec = pc.permission_rule_caps(rule)
    if cap not in rcaps: return False
    if not spec: return True
    import fnmatch
    if cap == "shell.exec":
        if not strict_shell: return False   # Claude 的 Bash 规则由原生 permissions 判，钩子层保持主干行为
        cmd = str((ti or {}).get("command") or (ti or {}).get("CommandLine") or "")
        return strict_shell_rule_match(spec, cmd)
    paths = event_paths(ti or {}, cwd)
    expanded = os.path.expanduser(spec)
    if expanded.startswith("//"): expanded = expanded[1:]
    variants = {expanded, _real(expanded)}
    if expanded.endswith(os.sep + "**"):
        variants.add(expanded[:-3].rstrip(os.sep) or os.sep)
        variants.add(_real(expanded[:-3].rstrip(os.sep) or os.sep))
    return any(fnmatch.fnmatchcase(p, x) or p == x for p in paths for x in variants)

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

def extra_denied(cap, ti, cwd, cfg, failclosed=True, strict_shell=False):
    """实例 deny_extra。规则和本次能力无关才跳过；非 Claude harness 有关但判不了时整个能力拒，Claude 的这类规则交给原生权限判。"""
    pc = _pc()
    if not pc: return True
    for rule in cfg.get("deny_extra") or []:
        if not isinstance(rule, str): continue
        rcaps, spec = pc.permission_rule_caps(rule)
        if cap not in rcaps: continue
        if cap == "shell.exec" and not strict_shell: continue   # Claude 的 Bash deny 已由原生 permissions 判；这里不加新口径
        if not rule_spec_judgable(cap, spec):
            if failclosed: return True
            continue
        if rule_match(rule, cap, ti, cwd, strict_shell=strict_shell): return True
    return False

SEARCH_CAPS = ("fs.search.content", "fs.search.path", "fs.search.list")
# 非 Claude 搜索类工具的排除参数：带得了的写参数名（钩子给这次调用带上锁住的目录）；None 是带不了，只能拒。
# 依据是真机工具定义（tests/fixtures/p1b_mr2）：Devin grep 只有 case_insensitive/context_lines/glob_pattern/max_results/output_mode/path/pattern，
# find_file_by_name 只有 path/pattern；agy 的 grep_search/find_by_name/list_dir 只有名字、没登记到输入定义，按带不了算。没登记的一律按带不了。
# Devin grep 的 glob_pattern 是排除参数：写 !**/目录名/** 就不搜这个目录（“MR5 开工前”裁定 1：能带排除就带，不整拒）。
SEARCH_EXCLUDE_KEY = {
    ("devin", "grep"): "glob_pattern", ("devin", "find_file_by_name"): None,
    ("agy", "grep_search"): None, ("agy", "find_by_name"): None, ("agy", "list_dir"): None,
    ("zcode", "Grep"): None, ("zcode", "Glob"): None,
}

def locked_dirs(cap, cfg):
    """实例 deny_extra 里被这次搜索类能力盖到的“锁住的目录”：Read(目录) 或 Read(目录/**) 这种写死一个目录的规则，返回真实路径；
    带通配的规则（**/.private/**）定不出是哪个目录，返回None，调用方按整个搜索都可能在锁住的目录里处理。"""
    pc = _pc()
    out, wild = [], False
    for rule in cfg.get("deny_extra") or []:
        if not isinstance(rule, str): continue
        rcaps, spec = pc.permission_rule_caps(rule)
        if cap not in rcaps or not spec: continue
        d = os.path.expanduser(spec)
        if d.startswith("//"): d = d[1:]
        core = d[:-3] if d.endswith(os.sep + "**") else d   # 结尾的 /** 是“这个目录往下都锁”，不算定不出目录的通配
        if any(c in core for c in "*?["):
            wild = True   # 别处带通配，定不出锁的是哪个目录：按失败关闭，交给调用方整个拒
            continue
        out.append(_real(core.rstrip(os.sep) or os.sep))
    return sorted(set(out)), wild

def search_hits_locked(cap, ti, cwd, cfg):
    """这次搜索或列目录会不会露出锁住的目录里的东西：搜索根（或搜索根的上级）盖住了被锁的目录，或者规则带通配定不出目录。
    返回 (盖住的锁住目录, 是不是带通配定不出)。"""
    dirs, wild = locked_dirs(cap, cfg)
    roots = event_paths(ti, cwd) or [_real(cwd)]
    return [d for d in dirs if any(under(d, r) for r in roots)], wild

def search_exclusion(harness, native_tool, ti, locked):
    """给这次搜索带上排除（能带就带）：这家这个工具有排除参数时返回改好的 tool_input，带不了返回 None。
    调用方已经写了这个参数（自己挑了要搜哪些文件）时排除和它并不成一条：按带不了算，交给调用方拒。"""
    key = SEARCH_EXCLUDE_KEY.get((harness, native_tool))
    if not key or not locked: return None
    upd = dict(ti or {})
    if str(upd.get(key) or "").strip(): return None
    names = [os.path.basename(d.rstrip(os.sep) or os.sep) for d in locked]
    if any(not n or any(c in n for c in "*?[!") for n in names): return None   # 目录名里带通配符，排除写不准：不猜
    upd[key] = " ".join("!**/" + n + "/**" for n in dict.fromkeys(names))
    return upd

UPDATED = []   # 带上排除后改过的参数：记在这里，最后放行时一起交回（中间的能力白名单、读边界照旧按原来的根判完）

SERVICE_MARK = "yb-service-control"   # 放行时交给适配器的标记：这条命令是本实例的服务通道。agy、Devin 的适配器据此不把它改写进沙箱（P1b MR6）

# ReadSpec 的 runtime_public（P1b MR6）：启动智能体和操作系统要用的公共运行文件，显式逐项列，不写整棵 /。
# 结构化读检查放行它们，和沙箱同判：沙箱里这些本来就读得到，shell 能读、结构化工具却读不到就不是同一条边界。
# 两个 shell 解释器是服务自己点名要起的那两个（改写箱的 -- /bin/bash 或 /bin/sh、假 shell 和最小命令都经它们跑），按真实路径比：
# /bin 是 /usr/bin 的软链时，/bin/sh、/usr/bin/sh、dash 落到同一个真实路径。
RUNTIME_PUBLIC = tuple(getattr(_wfpath(), "RUNTIME_PUBLIC", ()))

def needs_shell_box():
    """这份调用要不要 shell 读边界（P1b MR6）：Claude 不要；服务写了 YB_SHELL_BOX 就要（跟 agents.shell_boundary_required 单一真源一致，
    定时任务同样带这个箱）；否则按范围判：非 Claude、不是默认范围、带读边界并且给了 shell.exec。只为搭沙箱的范围、形状不对的不要。"""
    if not harness: return False
    if str(os.environ.get("YB_SHELL_BOX") or "").strip(): return True
    if sc.get("profile") == "default" or sc.get("caps") == "*": return False
    try: caps = set(scope_caps(sc))
    except ValueError: return True   # 范围的能力读不出：按要边界算（失败关闭），下面的能力白名单同样什么都不放
    return "shell.exec" in caps and bool(sc.get("profile") == "scoped" or sc.get("enforce_read") or sc.get("read"))

def ok(reason=""):
    """放行。带上了排除的，把改过的参数交回给智能体（PreToolUse 的 updatedInput）；带不了又必须带的在前面已经拦了。
    reason 非空是给适配器的标记（服务通道命令），只在要 shell 读边界的范围下写，别的范围照旧什么都不输出。"""
    if UPDATED: sys.stdout.write(json.dumps({"hookSpecificOutput": UPDATED[-1]}, ensure_ascii=False))
    elif reason: sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecisionReason": reason}}))
    sys.exit(0)

_SYSTEM_DIRS_FALLBACK = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/run", "/sbin", "/sys", "/usr", "/var", "/System")

def _system_dirs():
    """沙箱里本来就有的系统目录（唯一清单 wfpath.SYSTEM_DIRS；钩子沙箱里 wfpath 读不到时用内嵌兜底）。"""
    w = _wfpath()
    return tuple(getattr(w, "SYSTEM_DIRS", None) or _SYSTEM_DIRS_FALLBACK)

def _shell_read_ignored(sc, cwd, cfg, inst):
    """带范围成员的 shell 读边界最终会忽略的路径（不拒）：系统目录、凭据、私密路径、已批准读范围、箱内自有 /tmp，
    以及箱外宿主上不存在的路径。采集 read_paths 和 shell_read_boundary_deny 拒的时候共用这一份：这些路径不能占 256 个
    名额把真正越界的路径挤掉（否则 256 个 /tmp 或不存在的路径就能让后面的项目外路径静默放行）。"""
    home = _cred_home()
    sysdirs = _system_dirs()
    in_box = os.environ.get("YB_IN_BOX") == "1"
    tmp = _real("/tmp")
    w = _wfpath()
    priv_rules = w.private_rules(cfg) if w is not None else None
    def ignored(p):
        if not p or p == os.sep: return True
        if any(under(p, d) for d in sysdirs): return True
        if in_cred_dir(p, home, read=True): return True
        if private_shape(p, cfg, inst, read=True): return True
        if inst and under(p, inst) and not _instance_private(p, inst, read=True): return True   # 实例里的合法可读文档/运行工作区
        if priv_rules is not None and (w.is_private(p, priv_rules) or w.named_private(p, priv_rules)): return True
        if read_boundary_ok(p, sc, cwd, cfg): return True
        if in_box:
            if under(p, tmp): return True
        elif not os.path.exists(p): return True
        return False
    return ignored

def shell_read_boundary_deny(shell_hits, sc, cwd, cfg, inst):
    """带范围成员的 shell 命令：读的路径在宿主上真存在、不在它看得到的范围里（工作树、仓库、已批准读范围、add_dirs、
    公共运行文件）也不在系统目录里，当场按 Read 同一口径拒绝并给出申请命令。只判解析器认出的读目标（写目标、说明文字、
    提交说明、安全 heredoc 正文不在里面）；宿主上不存在的路径放行让命令自己报没有这个文件（bwrap 箱内看不到宿主项目外
    文件，带 YB_IN_BOX=1 时不再按存在与否跳过，直接给出申请命令；箱内自己的 /tmp 不拦）；凭据、私密路径照旧由前面的
    凭据/私密护栏拒，跳过去，不给申请命令也不透露它存不存在。忽略哪些路径只有 _shell_read_ignored 一份判法。
    解析失败（超长、嵌套过深）或有效读路径超过 256 个时 read_failed 为真：已经采集到的越界路径照旧逐个拒并给申请命令；
    没有命中具体路径也按失败关闭拒绝，说明读边界拆不清请拆短命令。"""
    shell_hits = shell_hits if isinstance(shell_hits, dict) else {}
    read_paths = shell_hits.get("read_paths") or ()
    if not read_paths and not shell_hits.get("read_failed"): return
    ignored = _shell_read_ignored(sc, cwd, cfg, inst)
    for p in read_paths:
        if private_shape(p, cfg, inst, read=True): block(tr("scope.instance_path"))
        if ignored(p): continue
        block(read_boundary_deny(p, sc))
    if shell_hits.get("read_failed"): block(tr("scope.read_boundary_unclear"))

def read_boundary_ok(p, sc, cwd, cfg):
    """读边界：工作目录、项目仓库、已批准的项目外读、实例级额外工作根（add_dirs）、登记的公共运行文件、实例里的合法可读文档/工作区，
    以及这次会话自己的 Claude 后台子任务输出/工具结果。私密、凭据、实例状态在前面已经拒了。"""
    if _own_claude_output(p, _cred_home()): return True
    inst = instance_root(cfg) if cfg else ""
    if inst and under(p, inst) and not _instance_private(p, inst, read=True): return True
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or []) + [_real(x) for x in RUNTIME_PUBLIC]
    return any(under(p, x) for x in roots if isinstance(x, str) and x)

def write_boundary_ok(p, sc, cwd):
    """写边界：工作目录和项目仓库以内。已批的范围-读只给读；实例目录、工作流文件在 instance_policy 里已经拒了。"""
    roots = [cwd, sc.get("repo") or ""]
    return any(under(p, x) for x in roots if isinstance(x, str) and x)

def read_boundary_deny(p, sc):
    """读边界拦下的原因。有成员归属的任务（含挂在成员上的定时运行）把那条申请命令直接写进拒绝的话里，成员名、路径都填好：
    权限不够要主动申请，不该直接卡住。独立/无归属（或挂在无权限成员上）的定时运行不给不存在的 member 命令，但同样把路径记进发件箱，
    等交回卡住时服务按记录替它走 schedread 审批。凭据、实例目录这类申请不了的在 instance_policy 里已经先拒了，走不到这里。
    认得出是哪件任务（FCB_TASK_ID）时再把路径记进本任务的发件箱：箱里只有它写得进服务。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py、outbox.py 在它上一层
    if not sc.get("member"):
        if sched: deny_record(root, p)
        return tr("scope.read_boundary")
    failed = deny_record(root, p)
    # 每个要照抄进 shell 的词都过 shlex.quote：实例目录、成员名带空格时命令才拆得对。--read 是“空格分开的多个路径”：被拦的路径带空白、引号时要 quote 两层
    # （里层给 --read 的名单，走 permcaps.join_paths；外层给 shell），普通路径原样不变。--why 的占位不 quote（中文实例是 --why 理由），英文的 <reason> 词表里自带引号
    pc = _pc()
    cmd = " ".join(["python3", shlex.quote(os.path.join(root, "tasks.py")), "member", "--do", "set", "--name", shlex.quote(str(sc["member"])), "--read",
                    shlex.quote(pc.join_paths([p]) if pc else p), "--why", tr("scope.apply_why")])
    return tr("scope.read_boundary_apply", path="".join(c if c.isprintable() else "?" for c in p)[:200], cmd=cmd) + (tr("scope.deny_record_failed", why=failed) if failed else "")

def deny_record(root, p):
    """把被读边界拦下的路径记进本任务的发件箱（op 是 guard_denied，服务记到任务记录的 guard_denied 上）。记不成不影响拦截：返回原因，
    拒绝的话里带上它（成员看得到服务不会替它申请，自己申请这条路还在）。不在任务里跑、或这件任务没有发件箱时返回空串。"""
    tid = os.environ.get("FCB_TASK_ID") or ""
    if not tid.isdigit(): return ""
    d = os.path.join(root, "state", "tasks", tid)
    if not os.path.isfile(os.path.join(d, "outbox.jsonl")): return ""
    try:
        spec = importlib.util.spec_from_file_location("fcb_outbox_scope_guard", os.path.join(root, "outbox.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        m.request(d, {"op": "guard_denied", "path": p}, 0)
        return ""
    except Exception as e:
        return f"{type(e).__name__}: {e}"[:200]

def fetch_ext_hit(cwd):
    """这次写是不是落在任务工作树的 _ext/ 服务只读副本里。原始路径按词面归一再判：_ext 被换成软链接也不能绕过去。"""
    root = os.path.normpath(os.path.join(os.path.abspath(cwd or os.getcwd()), "_ext"))
    vals = []
    for k in ("file_path", "path", "notebook_path"):
        v = ti.get(k)
        if isinstance(v, str) and v: vals.append(v)
    for v in vals:
        p = os.path.normpath(os.path.abspath(os.path.join(cwd, os.path.expanduser(v))))
        if p == root or p.startswith(root.rstrip(os.sep) + os.sep): return True
    return any(under(p, root) for p in paths)

def literal_paths(cwd):
    """这次事件写的原样路径（只展开 ~ 和 ..，不解软链），外加只解上级目录软链的写法。"""
    out = []
    for v in [ti.get(k) for k in ("file_path", "path", "notebook_path")] + [data.get("yb_raw_path")]:   # 后一个是适配层带来的原样路径（Devin、Pi 交来的 file_path 已经解过软链）
        if not isinstance(v, str) or not v: continue
        p = os.path.normpath(os.path.join(os.path.abspath(cwd or os.getcwd()), os.path.expanduser(v)))
        home = os.path.expanduser("~")
        out += [p] + ([os.path.join(_cred_home(), os.path.relpath(p, home))] if under(p, home) else [])
    return out

def request_scope_ok(sc, cwd, cfg):
    """Devin request_scope 是一次性边界申请：按目标路径的读/写边界现判，不留下永久放行。"""
    ti = data.get("tool_input") or {}
    paths = event_paths(ti, cwd)
    if not paths: return False
    if tool in WRITE: return all(write_boundary_ok(p, sc, cwd) for p in paths)
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or [])
    return all(any(under(p, x) for x in roots if isinstance(x, str) and x) for p in paths)

def review_scope(sc):
    caps = set(scope_caps(sc))
    legacy = sc.get("tools")
    if isinstance(legacy, list) and set(legacy) == {"Read", "Grep", "Glob"}: return True
    return bool(caps) and caps == {"fs.read.file", "fs.search.content", "fs.search.path"}

def default_native_allowed(sc):
    """默认范围下，非 Claude harness 只放映射表内、caps * 覆盖的能力；表外名字拒。Claude 默认成员不在这里收窄。"""
    pc, harness = _pc(), scope_harness(sc)
    if not pc or not harness: return True
    cap = event_capability(harness)
    if cap == pc.INTERNAL_PLAN: return is_internal(cap)
    if not cap: return False
    caps = pc.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    return cap in caps and pc.mapping_state(harness, cap) == "tools"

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

def _instance_write_allowed(p, inst, cfg, private_owner=False):
    """结构化写实例目录里放行的：_tmp/（所有身份）、chat-ws/ 普通工作文件、主人私聊的守则文件、项目工作区（workdir 在实例内时）。"""
    if not inst: return False
    ri, q = _real(inst), _real(str(p or ""))
    scratch_dir = os.path.join(ri, "_tmp")
    if q == scratch_dir or q.startswith(scratch_dir + os.sep): return True
    chat_dir = os.path.join(ri, "chat-ws")
    if q.startswith(chat_dir + os.sep) and not _chat_ws_protected(ri, q): return True
    if private_owner:
        rules = cfg.get("rules_file", "rules.md") if isinstance(cfg, dict) else "rules.md"
        if not isinstance(rules, str) or not rules.strip(): rules = "rules.md"
        rp = os.path.expanduser(rules)
        if not os.path.isabs(rp): rp = os.path.join(ri, rp)
        if q == _real(rp): return True
    wd = cfg.get("workdir") if isinstance(cfg, dict) else None
    if isinstance(wd, str) and wd.strip():
        wp = os.path.expanduser(wd)
        if not os.path.isabs(wp): wp = os.path.join(ri, wp)
        wp = _real(wp)
        if (wp != ri and wp.startswith(ri.rstrip(os.sep) + os.sep) and (q == wp or q.startswith(wp + os.sep))
                and not _instance_core_protected(ri, q)): return True
    return False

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
    if not paths: return shell_hits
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
CTRL_OPS = ("handback", "progress", "ask", "handover", "send", "inbox", "history", "help")
# 纯服务通道的其余子命令（T01b）：带范围又给了 Bash 的 agy/Devin 成员或定时任务跑这些只在箱外读本实例服务数据，
# 通过全部能力/凭据/边界检查后带 SERVICE_MARK 放行、不送进 --tmpfs 的 bwrap。明确排除 upgrade、run、mr、attach、trigger、act、do、diag、res。
SERVICE_OPS = ("member", "grant", "secret", "fetch", "need", "tree", "chatlog", "docs", "board", "line",
               "project", "dispatch", "instruct", "plan", "task", "skillhub", "agents", "schedule", "watch")
SERVICE_FILE_FLAGS = ("--from-file", "--body-file", "--secret-file")   # 箱外不认：绝不读任意本地文件
# 不加引号的词：第一个字符不能是 #，后面可以带（任务编号写成 短名#N；bash 里词中间的 # 不是注释，词首的才是，所以词首的照旧不认）
WORD = r"""(?:'[^'\n]*'|"[^"$`\\\n]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#](?:[^\s'"$`\\;&|<>(){}*?\[\]!]|#)*)"""
HEAD = re.compile(r"\s*(?:cd\s+(" + WORD + r")\s*&&\s*)?python3\s+(" + WORD + r")\s+(" + "|".join(CTRL_OPS) + r")((?:\s+" + WORD + r")*)"
                  r"(?:\s*<<(-?)\s*(['\"])(\w+)\6)?\s*")
SERVICE_HEAD = re.compile(r"\s*(?:cd\s+(" + WORD + r")\s*&&\s*)?python3\s+(" + WORD + r")\s+(" + "|".join(SERVICE_OPS) + r")((?:\s+" + WORD + r")*)"
                        r"(?:\s*<<(-?)\s*(['\"])(\w+)\6)?\s*")

def _unq(w): return w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w

def _one(line, cwd, head=HEAD):
    """一行是不是一条本实例 tasks.py 的通道命令（head 是通道名单那一份逐行全匹配正则）。
    是就返回 (heredoc 结束标记或 "", 是不是 <<-, 这行之后 shell 所在的目录, 参数原文)，不是返回 None。"""
    m = head.fullmatch(line)
    if not m: return None
    here = os.path.dirname(os.path.dirname(_real(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py 在它上一层
    base = os.path.join(cwd, os.path.expanduser(_unq(m.group(1)))) if m.group(1) else cwd   # cd 之后的行在新目录里跑
    p = os.path.expanduser(_unq(m.group(2)))
    if os.path.basename(p) != "tasks.py" or _real(os.path.join(base, p)) != _real(os.path.join(here, "tasks.py")): return None
    return m.group(7) or "", bool(m.group(5)), base, m.group(4) or ""

def _only_lines(cmd, cwd, head, bad_flags=()):
    """整条 Bash 只由 head 认的命令组成（可以几条连着写，各带各的 heredoc）；参数词命中 bad_flags 开头的一律不认。"""
    lines, i, n, cwd = (cmd or "").split("\n"), 0, 0, cwd or os.getcwd()
    while i < len(lines):
        if not lines[i].strip(): i += 1; continue
        r = _one(lines[i], cwd, head)
        if r is None: return False
        term, dash, cwd, args = r
        if bad_flags and any(_unq(w).startswith(bad_flags) for w in re.findall(WORD, args)): return False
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
    严禁 ; && || | 重定向、命令替换、$VAR、通配符；参数里带 --from-file/--body-file/--secret-file 的一律不认，箱外命令绝不读任意本地文件。"""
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
