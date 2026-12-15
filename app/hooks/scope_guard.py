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
        云厂商的也在内，大小写不敏感）硬拦；Grep/Glob 的根是家目录或它的上级时拒；Bash 只能尽力拦——会读文件内容的命令和清单路径
        （~、$HOME、绝对路径、相对路径、软链落点）同时出现在一条命令里就拒。没带范围的任务和成员不进沙箱，这一层就是它们唯一的凭据边界。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import fnmatch, glob, json, os, re, shlex, sys, unicodedata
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
    if cp: return os.path.realpath(os.path.dirname(os.path.abspath(cp)))
    return os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def realpath(p, cwd):
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(str(p or ""))))


def under(p, root):
    root = os.path.realpath(os.path.expanduser(str(root or "")))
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
    if not out and tool in ("Read", "Grep", "Glob", "LS", "NotebookRead"): out.append(os.path.realpath(cwd))
    return out


_CRED_FALLBACK = (".claude", ".claude.json", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                  ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                  ".azure", ".aliyun", ".tccli", ".huaweicloud", ".google", ".boto", ".config/gcloud", ".oci", ".terraform.d")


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


def _cred_home():
    return os.path.realpath(os.path.expanduser("~"))


def _home_forms(home, name):
    """同 wfpath.home_forms（钩子沙箱里可能读不到那份）：本来的路径，自己是软链时再加真实落点；落点是家目录或它的上级时不加。"""
    d = os.path.join(home, name); real = os.path.realpath(d)
    if real == d or under(home, real): return (d.casefold(),)
    return (d.casefold(), real.casefold())


def in_cred_dir(p, home=None, read=False):
    """路径是不是落在 home 下的凭据目录/文件里。整段路径大小写不敏感（家目录在不分大小写的文件系统上时 ~/.SSH 就是 ~/.ssh）；
    名字后面必须是结尾或分隔符（.claude.json 是单独一个清单项，不靠 ~/.claude 盖住）。read=True 是只读：~/.claude 下的技能这类说明不算。p 要先 realpath。"""
    home = home or _cred_home()
    q = os.path.normpath(str(p or "")).casefold()
    if read and any(q == d or q.startswith(d + os.sep) for b in _home_forms(home, ".claude") for d in (os.path.join(b, x) for x in _claude_readable_names())): return False
    return any(q == d or q.startswith(d + os.sep) for x in _cred_home_names() for d in _home_forms(home, x))


def private_shape(p, cfg, inst, read=False):
    """实例通用护栏的私密路径形状：环境/凭据/实例状态。所有 harness 的结构化读写同判；read=True 时 ~/.claude 下的技能这类说明不算。"""
    base = os.path.basename(p)
    home = os.path.realpath(os.path.expanduser("~"))
    if base == ".env" or base.startswith(".env."): return True
    fixed = [os.path.join(home, ".config", "we" + "com"), os.path.join(home, ".config", "yonty-bot")]
    fixed += [os.path.expanduser(x) for x in cfg.get("credential_paths") or [] if isinstance(x, str)]
    if any(under(p, x) for x in fixed): return True
    if in_cred_dir(p, home, read): return True
    if p == os.path.join(inst, "config.json") or under(p, os.path.join(inst, "state")) or under(p, os.path.join(inst, "logs")): return True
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
    "grep", "egrep", "fgrep", "rg", "ag", "ack",
))
CRED_CODE_FLAGS = {"python": "-c", "python3": "-c", "perl": "-e", "ruby": "-e", "node": "-e", "php": "-r", "lua": "-e"}   # 解释器只认带代码参数的
CRED_DEST_LAST = frozenset(("cp", "mv", "ln", "tee"))   # 最后一个操作数是写进去的目标，不是读
CRED_SEARCH = frozenset(("grep", "egrep", "fgrep", "rg", "ag", "ack"))   # 第一个操作数（或 -e 后面）是搜索词，不是路径
CRED_SCRIPT = frozenset(("sed", "awk"))   # 第一个操作数（或 sed 的 -e 后面）是脚本，里面也能读文件（r、getline）
CRED_TAKES = {"-e": "code", "--regexp": "code", "--expression": "code", "-f": "path", "--file": "path", "-F": "path",
              "-K": "path", "--config": "path", "--exclude-from": "path", "--include": "path", "--exclude": "path"}


def _cred_rx(home, names):
    """命令文字里凭据路径的写法：~/名字、~别的用户/名字、$HOME/名字、${HOME}/名字、家目录的绝对路径/名字。文字先 casefold 再搜，
    名字后面是结尾或分隔符。"""
    # ~/.claude 下给智能体读的说明不算；后面带 .. 的照样算（会绕回登录态）
    docs = r"(?!(?<=\.claude)/(?:" + "|".join(re.escape(n.casefold()) for n in _claude_readable_names()) + r")(?![\w.-])(?![^\s'\"]*\.\.))"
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
    return in_cred_dir(os.path.realpath(os.path.join(cwd, s)), home, read=True)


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
    try: segments = _cred_segments(text)
    except ValueError: return bool(rx.search(text.casefold()))   # 切不开：失败关闭
    cwd_in = in_cred_dir(os.path.realpath(cwd), home, read=True)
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


PATH_RULE_CAPS = {
    "fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list",
    "fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook",
}


def _scan_dollar_sub(s, start):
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
        if c == "(": depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0: return s[start + 2:j], j + 1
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
    while w and w[0] in ("then", "do", "else", "elif", "if", "while", "until"): w = w[1:]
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
    elif cmd in ("sh", "bash", "dash", "zsh", "ksh"):
        k = _shell_c_command_index(words)
        if k is not None and k < len(words): nested.append(words[k])
    elif cmd == "eval" and len(words) > 1:
        raw = " ".join(words[1:])
        nested.append(raw)
        grouped = " ".join(shlex.quote(x) if any(c.isspace() for c in x) else x for x in words[1:])
        if grouped != raw: nested.append(grouped)
        idx.append(1)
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


def _command_variants(part):
    """一个 shell 片段的候选命令头：原样、去掉复合命令保留字、去掉赋值前缀、去掉会再起命令的外壳。"""
    variants, nested = _command_word_variants(part)
    out = []
    for words in variants:
        text = " ".join(words).strip()
        if text and text not in out: out.append(text)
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


def _head_matches(words, parts, prefix):
    """一段命令的词列是不是这条限定：命令词等于限定的第一个词（带路径的只看最后一截），多词限定后面几个词也得对上；整条相等的限定不许再多词。"""
    if not words or not (words[0] == parts[0] or words[0].endswith("/" + parts[0])): return False
    if words[1:len(parts)] != parts[1:]: return False
    return prefix or len(words) == len(parts)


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
    root = os.path.realpath(cwd)
    cur = root
    for i, w in enumerate(words):
        if w != "-C": continue
        if i + 1 >= len(words): return False
        cur = os.path.realpath(os.path.join(cur, os.path.expanduser(words[i + 1])))
        if not under(cur, root): return False
    return True


def _git_effective_cwd(words, cwd):
    """git 全局 -C 依次换过去的落点。白名单已经核过每个 -C 都在本任务工作树里，这里只算相对路径该按哪个目录解。"""
    root = os.path.realpath(cwd or "")
    cur, i = root, 1
    while i < len(words):
        w = words[i]
        if w == "-C" and i + 1 < len(words):
            cur = os.path.realpath(os.path.join(cur, os.path.expanduser(words[i + 1]))); i += 2; continue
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
    return under(os.path.realpath(p), root)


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
    if raw is not None and raw == cmd and re.search(r"<<-?[\'\"]?[A-Za-z_]", raw): return "?", "heredoc"
    pc = _pc()
    state = pc.shell_scope_rules(sc.get("tools")) if pc else {"whole": False, "qualified": []}
    if state["whole"] or not state["qualified"]: return "", ""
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
    variants = {expanded, os.path.realpath(expanded)}
    if expanded.endswith(os.sep + "**"):
        variants.add(expanded[:-3].rstrip(os.sep) or os.sep)
        variants.add(os.path.realpath(expanded[:-3].rstrip(os.sep) or os.sep))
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
        out.append(os.path.realpath(core.rstrip(os.sep) or os.sep))
    return sorted(set(out)), wild


def search_hits_locked(cap, ti, cwd, cfg):
    """这次搜索或列目录会不会露出锁住的目录里的东西：搜索根（或搜索根的上级）盖住了被锁的目录，或者规则带通配定不出目录。
    返回 (盖住的锁住目录, 是不是带通配定不出)。"""
    dirs, wild = locked_dirs(cap, cfg)
    roots = event_paths(ti, cwd) or [os.path.realpath(cwd)]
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
    """这份范围要不要 shell 读边界（P1b MR6）：非 Claude、不是定时运行、带读边界并且给了 shell.exec。默认范围、只为搭沙箱的范围、形状不对的不要。"""
    if not harness or sched or sc.get("profile") == "default" or sc.get("caps") == "*": return False
    try: caps = set(scope_caps(sc))
    except ValueError: return True   # 范围的能力读不出：按要边界算（失败关闭），下面的能力白名单同样什么都不放
    return "shell.exec" in caps and bool(sc.get("profile") == "scoped" or sc.get("enforce_read") or sc.get("read"))


def ok(reason=""):
    """放行。带上了排除的，把改过的参数交回给智能体（PreToolUse 的 updatedInput）；带不了又必须带的在前面已经拦了。
    reason 非空是给适配器的标记（服务通道命令），只在要 shell 读边界的范围下写，别的范围照旧什么都不输出。"""
    if UPDATED: sys.stdout.write(json.dumps({"hookSpecificOutput": UPDATED[-1]}, ensure_ascii=False))
    elif reason: sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecisionReason": reason}}))
    sys.exit(0)


def read_boundary_ok(p, sc, cwd, cfg):
    """读边界：工作目录、项目仓库、已批准的项目外读、实例级额外工作根（add_dirs），和登记的公共运行文件。私密、凭据、实例状态在前面已经拒了。"""
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or []) + [os.path.realpath(x) for x in RUNTIME_PUBLIC]
    return any(under(p, x) for x in roots if isinstance(x, str) and x)


def write_boundary_ok(p, sc, cwd):
    """写边界：工作目录和项目仓库以内。已批的范围-读只给读；实例目录、工作流文件在 instance_policy 里已经拒了。"""
    roots = [cwd, sc.get("repo") or ""]
    return any(under(p, x) for x in roots if isinstance(x, str) and x)


def read_boundary_deny(p, sc):
    """读边界拦下的原因。成员的任务（不是定时运行）把那条申请命令直接写进拒绝的话里，成员名、路径都填好：权限不够要主动申请，不该直接卡住。
    凭据、实例目录这类申请不了的在 instance_policy 里已经先拒了，走不到这里。认得出是哪件任务（FCB_TASK_ID）时再把路径记进本任务的发件箱：
    箱里只有它写得进服务；这一轮成员没自己申请就按卡住交回时，服务照记录替它申请（members.perm_auto_widen）。"""
    if sched or not sc.get("member"): return tr("scope.read_boundary")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py、outbox.py 在它上一层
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


def instance_policy():
    """实例通用路径策略。 Claude 的默认/普通任务由原生 permissions 覆盖；这里不重判，保持钩子层零变化。其余范围和 harness 先过这一层。
    凭据护栏（secfix E）排在最前，任何轮次都判（主人私聊、没带范围的任务和成员、定时运行、带范围的成员都一样）：没带范围的本来就不进沙箱，
    这里就是它们唯一的凭据边界。"""
    if cap in ("fs.search.content", "fs.search.path") and search_covers_home(paths): block(tr("scope.search_home"))
    if tool == "Bash" and shell_reads_credentials(str(judge.get("command") or ""), cwd): block(tr("scope.cred_bash"))
    if not paths: return
    read = cap in ("fs.read.file", "fs.search.content", "fs.search.path") or tool in ("Read", "Grep", "Glob", "LS")
    if any(private_shape(p, cfg, inst, read) for p in paths): block(tr("scope.instance_path"))
    if not read and any(in_cred_dir(p) for p in literal_paths(cwd)): block(tr("scope.instance_path"))   # 技能常是软链：落点在外面，写的还是智能体以后照做的说明
    if cap in WRITE_CAPS or tool in WRITE:
        if fetch_ext_hit(cwd): block(tr("scope.fetch_ext_write"))
        if any(under(p, inst) for p in paths): block(tr("scope.instance_write"))
        if any(any(under(p, w) for w in workflow_roots(cfg, inst)) for p in paths): block(tr("scope.workflow_write"))


# NUL 和控制字符先拒：钩子里的 shell 词法用 NUL 当内部哨兵，别的控制字符也不能保证拆开后和执行器看到的是同一条命令。
if tool == "Bash" and shell_has_bad_control((data.get("tool_input") or {}).get("command", "")):
    block(tr("scope.shell_control_chars"))

upgrade_command_shape = tasks_upgrade_command(judge.get("command", "")) if tool == "Bash" else ""
if upgrade_command_shape:
    block(tr("upgrade.cli_sandbox" if upgrade_command_shape == "direct" else "upgrade.cli_shape_unknown"))

# 实例策略和 deny_extra 是实例级硬边界：不依赖成员有没有范围，也不等默认范围放行。
instance_policy()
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
# 不加引号的词：第一个字符不能是 #，后面可以带（任务编号写成 短名#N；bash 里词中间的 # 不是注释，词首的才是，所以词首的照旧不认）
WORD = r"""(?:'[^'\n]*'|"[^"$`\\\n]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#](?:[^\s'"$`\\;&|<>(){}*?\[\]!]|#)*)"""
HEAD = re.compile(r"\s*(?:cd\s+(" + WORD + r")\s*&&\s*)?python3\s+(" + WORD + r")\s+(" + "|".join(CTRL_OPS) + r")((?:\s+" + WORD + r")*)"
                  r"(?:\s*<<(-?)\s*(['\"])(\w+)\6)?\s*")


def _unq(w): return w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w


def _one(line, cwd):
    """一行是不是一条本实例 tasks.py 的通道命令。是就返回 (heredoc 结束标记或 "", 是不是 <<-, 这行之后 shell 所在的目录)，不是返回 None。"""
    m = HEAD.fullmatch(line)
    if not m: return None
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py 在它上一层
    base = os.path.join(cwd, os.path.expanduser(_unq(m.group(1)))) if m.group(1) else cwd   # cd 之后的行在新目录里跑
    p = os.path.expanduser(_unq(m.group(2)))
    if os.path.basename(p) != "tasks.py" or os.path.realpath(os.path.join(base, p)) != os.path.realpath(os.path.join(here, "tasks.py")): return None
    return m.group(7) or "", bool(m.group(5)), base


def control_cmd(cmd, cwd):
    """整条 Bash 只由通道命令组成（可以几条连着写，各带各的 heredoc；实测模型常把交回和交接写在同一次里）。"""
    lines, i, n, cwd = (cmd or "").split("\n"), 0, 0, cwd or os.getcwd()
    while i < len(lines):
        if not lines[i].strip(): i += 1; continue
        r = _one(lines[i], cwd)
        if r is None: return False
        (term, dash, cwd), n, i = r, n + 1, i + 1
        if term:   # 跟 bash 一样：结束标记得独占一整行，只有 <<- 能在前面有制表符
            while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != term: i += 1
            if i == len(lines): return False   # 没有结束标记：后面的都会被当成标准输入以外的东西，不认
            i += 1
    return n > 0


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
if cap == "shell.exec" and (sc.get("enforce_read") or sc.get("profile") == "scoped") and shell_touches_git_metadata(str(judge.get("command") or "")):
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
if paths and (sc.get("enforce_read") or sc.get("profile") == "scoped") and cap in WRITE_CAPS:
    for p in paths:
        if path_has_git_component(p): block(tr("scope.git_metadata"))
        if not write_boundary_ok(p, sc, cwd): block(tr("scope.write_boundary", path="".join(c if c.isprintable() else "?" for c in p)[:200]))

if paths and (sc.get("enforce_read") or sc.get("profile") == "scoped") and cap in ("fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list"):
    for p in paths:
        if not read_boundary_ok(p, sc, cwd, cfg): block(read_boundary_deny(p, sc))

ok()
