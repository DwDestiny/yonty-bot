"""工作流正文的唯一读取入口，以及私密路径的判断、行末 heredoc 正文的判法。

Input:  实例目录、config.json 的 private.paths 和 credential_paths、正则驱动的护栏配置、工作流设置里写的原始值
Output: 私密路径规则和配置正则校验结果；工作流正文和逐级打开确认过的路径，或不能用的原因；按实例语言选出的说明书路径 doc_path（英文版在各目录的 en/ 下）；dir_fd 安全打开、原子写和安全删除助手
Pos:    members.py、team.py、tasks_box.py、tasks_run.py、scripts/scaffold.py、hooks/private_guard.py、skillhub.py、pack.py 共用；后一组 dir_fd 助手也给 Hub/state/exclude/链接的安全写入用。
        cut_heredocs 是各护栏判 Bash 命令行时剥 heredoc 正文的唯一一份判法：hooks/ 经 hook_failclosed.heredoc_free 用，agents.py 的 agy 配置目录护栏也用
        发往公开仓库的文字里有没有实例的私人信息只有一份判法（post_private_hits）：hooks/git_guard.py 和 tasks_finish.create_mr 共用
        工作流正文只能经 read_body/read_secure 读：逐级 os.open 且不跟软链接，正文和校验用同一个文件句柄
        判断包括软链接/硬链接和私密/凭据/系统目录；Claude 后台子任务输出/工具结果归属同一会话工作目录的判定也在这里（结构化读和 Bash 共用）；dir_fd 助手是逐级确认父目录的打开、原子写和安全删除
"""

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


def real_or_literal(p):
    """解软链；没权限解的（/proc/<别人的进程>/cwd 抛 PermissionError）按字面绝对路径判：判私密路径的几处用它，不让护栏整条崩掉。
    读工作流正文那条（read_secure）不用它：那里解不开就该拒。"""
    try: return os.path.realpath(p)
    except OSError: return os.path.normpath(os.path.abspath(p))


def home_forms(home, name):
    """家目录下一个名字要比的写法（casefold）：本来的路径；它自己是软链时（dotfiles 常把 ~/.claude 整个链到别处）再加真实落点，
    不然路径一 realpath 就认不出来了。落点是家目录本身或它的上级时不加，免得把整个家目录算进去。"""
    d = os.path.join(home, *name.split("/")); real = real_or_literal(d)
    if real == d or home == real or home.startswith(real.rstrip(os.sep) + os.sep): return (d.casefold(),)
    return (d.casefold(), real.casefold())


def claude_readable(path, home=None):
    """真实路径是不是 ~/.claude 下给智能体读的说明。path 要先 realpath（技能目录里软链到登录态的，落点在外面，不算）。"""
    home = real_or_literal(home or os.path.expanduser("~"))
    p = os.path.normpath(str(path or "")).casefold()
    return any(p == d or p.startswith(d + os.sep) for b in home_forms(home, ".claude") for d in (os.path.join(b, *n.split("/")) for n in CLAUDE_READABLE))


def gemini_readable(path, home=None):
    """真实路径是不是 ~/.gemini 下只读放行的技能/说明：GEMINI.md、skills/**、antigravity-cli/skills/**、
    antigravity-cli/builtin/**。路径按 realpath 校验必须在白名单根下（软链逃出根或指到登录凭据的都不算），
    写入/删除/编辑不走这个豁免。"""
    home = real_or_literal(home or os.path.expanduser("~"))
    real = real_or_literal(str(path or ""))
    q = os.path.normpath(real).casefold()
    for b in home_forms(home, ".gemini"):
        for n in GEMINI_READABLE:
            d = os.path.join(b, *n.split("/")).casefold()
            if n == "GEMINI.md":
                if q == d: return True
            elif q == d or q.startswith(d + os.sep): return True
    return False


def cred_hit(path, home=None, read=False):
    """一个真实路径是不是落在 home 下的凭据目录/文件里（清单：CREDENTIAL_HOME_NAMES）。整段路径按大小写不敏感比，名字后面必须是结尾或分隔符
    （.claude.json 是单独一个清单项，不靠 ~/.claude 盖住）。read=True 是只读的判法：CLAUDE_READABLE 和 GEMINI_READABLE 里的说明不算；
    path 要先 realpath（gemini_readable 自己再 realpath 校验一次白名单根）。各护栏共用这一份判法。"""
    home = real_or_literal(home or os.path.expanduser("~"))
    p = os.path.normpath(str(path or "")).casefold()
    if read and claude_readable(path, home): return ""
    if read and gemini_readable(path, home): return ""
    for n in CREDENTIAL_HOME_NAMES:
        if any(p == d or p.startswith(d + os.sep) for d in home_forms(home, n)): return n
    return ""


def is_credential_path(path, home=None, read=False):
    """路径是不是凭据目录/文件（cred_hit 的布尔写法，只读白名单同 cred_hit）。"""
    return bool(cred_hit(path, home, read=read))


def claude_project_slug(cwd):
    """Claude 给一个工作目录的 projects 下的名字：真实路径里的非字母数字全换成横线。tasks_box.transcript_dir 用同一个写法。"""
    return re.sub(r"[^A-Za-z0-9]", "-", real_or_literal(os.path.expanduser(str(cwd or ""))))


def _claude_under(p, root):
    return bool(root) and (p == root or p.startswith(root.rstrip(os.sep) + os.sep))


def _claude_projects_root(home):
    return real_or_literal(os.path.join(home, ".claude", "projects"))


def _claude_transcript_project(transcript, home):
    """从 Claude 钩子输入的 transcript_path 认它属于 projects 下哪个工作目录名字。主会话是 <名>/<会话>.jsonl；
    子任务自己的记录是 <名>/<会话>/subagents|tool-results/<文件>.jsonl，两种都认到同一个会话目录。形状不对返回空串。"""
    s = os.path.expanduser(str(transcript or ""))
    if not s or not os.path.isabs(s) or not s.endswith(".jsonl"): return ""
    root, p = _claude_projects_root(home), real_or_literal(s)
    if not _claude_under(p, root): return ""
    parts = os.path.relpath(p, root).split(os.sep)
    if len(parts) == 2 and parts[1].endswith(".jsonl") and parts[1] != ".jsonl": return os.path.join(root, parts[0])
    if len(parts) == 4 and parts[2] in ("subagents", "tool-results") and parts[3].endswith(".jsonl") and parts[3] != ".jsonl":
        return os.path.join(root, parts[0])
    return ""


import functools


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


def claude_hook_project(hook, home=None):
    """这次 Claude 形状的钩子输入属于 ~/.claude/projects 下哪个工作目录名字。优先 transcript_path；没有它时用 session_id + cwd
    按 Claude 的目录名拼，只有这个会话目录真实存在才算推出来。推不出返回空串（调用方按不放行处理）。"""
    if not isinstance(hook, dict): return ""
    home = real_or_literal(home or os.path.expanduser("~"))
    transcript = hook.get("transcript_path")
    return _claude_hook_project_cached(home, transcript if isinstance(transcript, str) else "",
                                       str(hook.get("session_id") or ""), str(hook.get("cwd") or ""))


def claude_hook_session(hook, home=None):
    """这次 Claude 钩子输入自己的会话号。优先从 transcript_path 的形状取（主会话和子任务记录都认）；没有它再用 session_id，只收单层目录名。"""
    if not isinstance(hook, dict): return ""
    home = real_or_literal(home or os.path.expanduser("~"))
    transcript = hook.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        s = os.path.expanduser(transcript)
        root, p = _claude_projects_root(home), real_or_literal(s)
        if s.endswith(".jsonl") and os.path.isabs(s) and _claude_under(p, root):
            parts = os.path.relpath(p, root).split(os.sep)
            if len(parts) == 2 and parts[1].endswith(".jsonl"): return parts[1][:-len(".jsonl")]
            if len(parts) == 4 and parts[2] in ("subagents", "tool-results"): return parts[1]
    sid = str(hook.get("session_id") or "")
    return "" if not sid or sid in (".", "..") or os.sep in sid or "\0" in sid else sid


def claude_output_in_project(q, project):
    """q 已经是真实落点、project 已经认好时：是不是 project/<任意会话>/subagents 或 tool-results 里的东西。形状判断只有这一份。"""
    if not project: return False
    q = os.path.normpath(str(q or ""))
    root = real_or_literal(project)
    if not _claude_under(q, root): return False
    parts = os.path.relpath(q, root).split(os.sep)
    return len(parts) >= 2 and bool(parts[0]) and parts[0] not in (".", "..") and parts[1] in ("subagents", "tool-results")


def claude_output_resolved(q, hook, home=None):
    """q 已经是真实落点时的判定主体；claude_output_path 负责把未解软链的输入落成 q。Bash/结构化读在 scope_guard 里都走这里，不另写一份。"""
    home = real_or_literal(home or os.path.expanduser("~"))
    return claude_output_in_project(q, claude_hook_project(hook, home))


def claude_output_path(path, hook, home=None):
    """真实落点是不是这次会话所在工作目录的 Claude 后台子任务输出/工具结果：projects/<同一个名>/<任意会话>/subagents 或 tool-results 里。
    同目录下的旧会话算同一个任务工作树的记录；会话目录自己、主会话 jsonl、别的项目、经软链绕到别处的落点都不算。path 可以是未解软链的输入，这里取真实落点。"""
    return claude_output_resolved(real_or_literal(os.path.expanduser(str(path or ""))), hook, home)


def claude_output_shell_redacted(cmd, hook, home=None):
    """把 Bash 命令文字里完整写出来的、自己的 Claude 子任务输出路径换成记号，供 private_hit 比私密路径规则。
    先 cd 进自己这次会话目录（或它的 subagents/、tool-results/）再读相对路径时，cd 目标也换成记号；后面的相对路径由 scope_guard 按真实落点判。
    只处理 shlex 能整齐拆开、路径独立成词的简单写法；拆不开、带输出重定向前缀、靠变量/拼接/通配写出的不换（只会多拦）。
    输出形状判定仍然只有 claude_output_path 一份。"""
    home = real_or_literal(home or os.path.expanduser("~"))
    text = str(cmd or "")
    base = real_or_literal(str((hook or {}).get("cwd") or os.getcwd()))
    project, session = claude_hook_project(hook, home), claude_hook_session(hook, home)
    session_dir = os.path.join(project, session) if project and session else ""
    if not project: return text   # 认不出这次调用属于哪个工作目录就没有可放行的 output；长命令不为这份空名单逐个词解路径
    if ".claude" not in text and "claude-" not in text: return text   # 要用记号盖住的只有命令文字里直接写出的配置目录/Claude 临时 output；相对路径本身不会触发私密路径文字
    lex = shlex.shlex(text, posix=True)
    lex.whitespace_split, lex.commenters = True, ""
    try: words = list(lex)
    except ValueError: return text

    def resolved(w, base):
        cand = str(w or "")
        if cand.startswith(("$HOME/", "${HOME}/")): cand = os.path.join(home, cand.split("/", 1)[1])
        else: cand = os.path.expanduser(cand)
        if not os.path.isabs(cand): cand = os.path.join(base, cand)
        return real_or_literal(cand)

    own_cd_dirs = {session_dir, os.path.join(session_dir, "subagents"), os.path.join(session_dir, "tool-results")} if session_dir else set()
    cd_words, cd_base = set(), base
    for wi, w in enumerate(words[:-1]):
        if w != "cd": continue
        j = wi + 1
        while j < len(words) and words[j] in ("-L", "-P", "--"): j += 1
        if j >= len(words): continue
        q = resolved(words[j], cd_base)
        if q in own_cd_dirs: cd_words.add(words[j])
        if os.path.isdir(q): cd_base = q

    out = text
    redir_out = re.compile(r"^\d*(?:>>?|&>|>&)$")
    for wi, w in sorted(enumerate(words), key=lambda x: len(x[1]), reverse=True):
        if not w or re.match(r"^\d*(?:>>?|&>|>&)", w): continue   # 连写的输出重定向目标不换：写仍按私密路径拦
        if wi and redir_out.match(words[wi - 1]): continue   # 分成两个词的也一样
        if w not in cd_words and ".claude" not in w and "claude-" not in w: continue   # 别的相对路径/软链名字本来就不会触发私密路径文字，不用逐个 realpath
        q = resolved(w, base)
        if w not in cd_words and not claude_output_path(q, hook, home): continue
        pat = re.compile("(^|[\\s\"'])" + re.escape(w) + "(?=$|[\\s\"'])")
        out = pat.sub(r"\1<claude-output>", out)
    return out

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import errno, importlib.util, json, os, re, secrets, shlex, stat, unicodedata

MAX_BYTES = 256 * 1024   # 工作流正文最多读多少；超过按不能用处理

# 程序运行要读的公共系统文件（不是用户资料）：shell 边界钩子和白名单沙箱只用这一份。
RUNTIME_PUBLIC = ("/bin/sh", "/bin/bash", "/etc/hosts", "/etc/resolv.conf", "/etc/nsswitch.conf", "/etc/localtime", "/etc/ssl/certs", "/etc/ca-certificates")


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


class WorkflowError(Exception):
    """自定义工作流不能用。str(e) 是给主人看的原因。code 是机器原因码：判断走它，不认翻译后的文字。"""

    def __init__(self, msg, code=""):
        super().__init__(msg)
        self.code = code


class ShapeError(ValueError):
    """projects.json 或配置里的 workflow 不是字符串/null。"""


def X(p): return os.path.expanduser(str(p or ""))


def under(p, ds):
    """p 是不是某个目录本身或在它下面。ds 里写文件时，文件本身也算。"""
    return any(p == d or p.startswith(d.rstrip(os.sep) + os.sep) for d in ds)


_I18N = None


def _i18n():
    """同目录 i18n.py 按路径加载：一个服务进程里可能有几份实例，按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录进 sys.modules 共享，各拿各实例的那一份、同一份只执行一次。"""
    global _I18N
    if _I18N is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
        st = os.stat(path)
        key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(real_or_literal(path)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _I18N = m
    return _I18N


def cfg_lang(cfg):
    """错误文案用的实例语言。language 本身写错时，安全判断不受影响，只按中文报错。"""
    lang = (cfg or {}).get("language", "zh") if isinstance(cfg, dict) else "zh"
    return lang if lang in ("zh", "en") else "zh"


def tr_cfg(key, cfg=None, **params):
    return _i18n().tr(cfg_lang(cfg) if cfg is not None else "zh", key, **params)


def doc_path(d, name, cfg=None):
    """智能体读的说明书按实例语言选（只在这里选）：英文实例先读 d/en/name（英文版的文件名和中文原件相同），没有退回中文原件 d/name；
    中文实例只读 d/name，一个字节不变。只算路径，在不在、读不读由调用方看。"""
    en = os.path.join(d, "en", name)
    return en if cfg_lang(cfg) == "en" and os.path.isfile(en) else os.path.join(d, name)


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


def private_rules(cfg):
    """config.json 的 private.paths 拆成（字面路径的真实路径，正则）。字面路径按存在的算，正则照样编进去（字面路径当正则也匹配自己）。
    正则写错抛 ValueError：私密路径是安全边界，不能编不过就当这条不存在。"""
    priv = (cfg or {}).get("private", {}) if isinstance(cfg, dict) else {}
    raw = priv.get("paths", []) if isinstance(priv, dict) else []
    lang = cfg_lang(cfg)
    if not isinstance(priv, dict) or not isinstance(raw, list): raise ValueError(_i18n().tr(lang, "cfgregex.shape.private_list"))
    for i, p in enumerate(raw, 1):
        if not isinstance(p, str): raise ValueError(_i18n().tr(lang, "cfgregex.shape.private_item", index=i))
    pats = [X(p) for p in raw]
    rx = [_rx_compile(f"private.paths[{i}]", p, lang) for i, p in enumerate(pats, 1)]
    lits = [real_or_literal(p) for p in pats if p.startswith("/") and os.path.lexists(p)]
    return lits, rx


def is_private(p, rules):
    """这个真实路径是不是私密的：在字面私密路径下面，或者被私密正则匹配上。"""
    lits, rx = rules
    return under(p, lits) or any(x.search(p) or x.search(p + "/") for x in rx)


def link_hops(p, hops=40):
    """软链接一环一环指到哪：每一环写的路径、真正走到的路径，最后一个是真实路径。绕圈的、断的走到哪算哪。"""
    out, end = [], real_or_literal(p)
    while len(out) < hops:
        try: to = os.path.join(os.path.dirname(p), os.readlink(p)).rstrip("/") or "/"
        except OSError: break
        d, name = os.path.split(to)
        p = real_or_literal(to) if name in ("", ".", "..") else os.path.join(real_or_literal(d), name)
        out += [os.path.normpath(to), p]
    return [h for h in dict.fromkeys(out) if h != end] + [end]


def named_private(p, rules):
    """按写法（不解析软链接）看是不是私密的：自己和每一级上级里有软链接时，链接的名字、链上每一环也算。"""
    p = os.path.normpath(os.path.abspath(p))
    if is_private(real_or_literal(p), rules) or any(x.search(p) or x.search(p + "/") for x in rules[1]): return True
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
            if under(p, [real_or_literal(q)]): return True
        elif q in p: return True
    return False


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


def forbidden(p, inst, cfg):
    """逐级打开确认过的工作流落在哪里不能用：实例运行态和配置、私密路径、凭据路径、系统目录。返回原因，能用是空串。"""
    ri = os.path.realpath(inst)
    local = [os.path.join(ri, d) for d in ("state", "logs", "inbox")]
    if under(p, local) or p == os.path.realpath(os.path.join(ri, "config.json")): return T('在实例的运行态或配置里')
    if is_private(p, private_rules(cfg)): return T('在配置的私密路径里')
    if credential_hit(p, cfg): return T('在凭据路径里')
    if p == os.sep or under(p, SYSTEM_DIRS): return T('在系统目录里')
    return ""


class TreeForbid:
    """目录制品（SkillHub 来源）的禁区：wfpath 的凭据/私密/系统目录，加实例目录及其上级；家目录本身也不许当制品根。
    判断只认打开后的 fd：每一级都必须拿到真实路径（fd_path：读 /proc/self/fd 并和 inode 核对，拿不到一律拒绝），最后一级按 (st_dev, st_ino) 和真实路径判；
    调用方写什么样拼法都不参与判断。
    路径不存在时另走 missing_why：按规范化后的路径前缀和已打开的最近一级祖先目录的真实身份判，在禁区的先报禁区，不报不存在。"""

    def __init__(self, inst, cfg):
        self.inst, self.cfg = inst, cfg or {}
        self.inner = _Forbid(inst, cfg)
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
        if q in self.instance_chain or under(q, [self.root]): return "inside or above the instance directory"
        if q == self.home: return "home directory"
        return self.inner.path_why(q)

    def zone_path_why(self, canon):
        if under(canon, [self.root]): return "inside or above the instance directory"
        return self.inner.zone_path_why(canon)

    def forbidden_error(self, where, why):
        return WorkflowError(f"directory source {safe_display(where)} is forbidden: {why}")

    def cannot_confirm(self, where, detail):
        return WorkflowError(f"cannot confirm directory source identity at {safe_display(where)}: {detail}")

    def fd_check(self, fd, where, final=True):
        """报错优先级：最后一级先按 (st_dev, st_ino) 查禁区的身份表，判得出在禁区里就先报禁区原因（绑定挂载、大小写别名这类同一个实体换了个名字，
        真实路径看不出来，靠它认）；判不出才要求真实路径（fd_path 里连 inode 一起核对），拿不到就报确认不了身份。
        非最后一级只核对真实路径，不判禁区：家目录、实例目录的上级是逐级打开必经的，路过不算；<实例>/../x 这类先经过实例目录再上去的写法，最后的落点说了算。"""
        try: st = os.fstat(fd)
        except OSError as e: raise self.cannot_confirm(where, e.strerror or type(e).__name__) from None
        if final:
            why = self.ids.get((st.st_dev, st.st_ino), "")
            if why: raise self.forbidden_error(where, why)
        canon = fd_path(fd, where, self)   # 每一级都要拿到真实路径，没有“读不到就当没有”的分支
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
        for p in SYSTEM_DIRS: yield p, T('在系统目录里')
        for raw in (self.cfg or {}).get("credential_paths") or []:
            q = X(raw).rstrip(os.sep)
            if q and os.path.isabs(q): yield os.path.realpath(q), T('在凭据路径里')
        for p in private_rules(self.cfg)[0]: yield p, T('在配置的私密路径里')
        ri = os.path.realpath(self.inst)
        for d in ("state", "logs", "inbox"): yield os.path.join(ri, d), T('在实例的运行态或配置里')
        yield os.path.realpath(os.path.join(ri, "config.json")), T('在实例的运行态或配置里')

    def path_why(self, p):
        return forbidden(p, self.inst, self.cfg)

    def zone_path_why(self, canon):
        return "" if canon == os.sep else self.path_why(canon)

    def forbidden_error(self, where, why):
        return workflow_forbidden(where, why)

    def cannot_confirm(self, where, detail):
        return WorkflowError(T('读不到工作流：{0} 没法确认文件身份（{1}）', safe_display(where), detail))

    def fd_check(self, fd, where, final=True):
        """逐级都查。报错优先级：先按 (st_dev, st_ino) 查禁区的身份表，判得出在禁区里就先报禁区原因；判不出才要求真实路径
        （fd_path 里连 inode 一起核对），拿不到就报确认不了身份；拿到了再按它查路径规则。"""
        try: st = os.fstat(fd)
        except OSError as e: raise self.cannot_confirm(where, e.strerror or type(e).__name__) from None
        why = self.ids.get((st.st_dev, st.st_ino), "")
        if why: raise self.forbidden_error(where, why)
        why = self.path_why(fd_path(fd, where, self))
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
    if not same_node(st_fd, st_p): no("real path and file identity disagree")
    return p

def workflow_forbidden(where, why):
    """禁区错误的统一文案：fd 真实身份判断的各层共用，避免同一句话散成多份。"""
    return WorkflowError(T('工作流路径 {0} {1}，不能用', safe_display(where), why))


def zone_why(fb, fd, where):
    """已经打开的目录 fd 本身是不是整个子树都在禁区里的地方（系统目录、凭据路径、私密路径、实例运行态；SkillHub 另加实例目录自己）。
    先按 (st_dev, st_ino) 查禁区的身份表，再按它的真实路径查；身份和真实路径拿不到一律拒绝。返回原因；不在禁区是空串。"""
    try: st = os.fstat(fd)
    except OSError as e: raise fb.cannot_confirm(where, e.strerror or type(e).__name__) from None
    why = fb.zones.get((st.st_dev, st.st_ino), "")
    if why: return why
    return fb.zone_path_why(fd_path(fd, where, fb))


def missing_why(fb, parentfd, cand, whole, where):
    """某一级打不开是因为不存在：这个落点在不在禁区里。fb 是禁区判官（_Forbid 或 TreeForbid）。
    先按规范化后的路径前缀判整条路径（whole）和打不开的那一级（cand），再看已经打开的最近一级祖先目录（parentfd）的真实身份。
    返回原因；都不在禁区是空串，调用方才报不存在。"""
    for q in (whole, cand):
        if q and (why := fb.path_why(os.path.normpath(q))): return why
    return zone_why(fb, parentfd, where)


def _shown(stack, part=""):
    xs = stack + ([part] if part else [])
    return os.sep + os.sep.join(xs) if xs else os.sep


def _platform_error():
    miss = [n for n in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK") if not hasattr(os, n)]
    if miss: return T('这个平台读不了自定义工作流，原因：没有 ') + T('、').join(miss) + T('，不能安全打开；不会退回不安全读法')
    return ""


def _dirfd_error():
    return WorkflowError(T('这个平台读不了自定义工作流，原因：os.open 不支持 dir_fd，不能逐级安全打开；不会退回不安全读法'))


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
    except OSError: return WriteRefused("missing", shown, e.strerror or type(e).__name__)
    if stat.S_ISLNK(st.st_mode): return WriteRefused("symlink", shown, os.readlink(name, dir_fd=fd))
    return WriteRefused("notdir" if not stat.S_ISDIR(st.st_mode) or e.errno == errno.ENOTDIR else "missing", shown, e.strerror or type(e).__name__)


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


def parent_rel(root_fd, rel, create=False):
    """root_fd 下 rel 的父目录逐级打开。返回（父目录 fd, 最后一段名字, 这个文件的展示路径）；调用方负责关 fd。"""
    parts = rel_parts(rel)
    if not parts: raise ValueError("path has no final component")
    fd, _ = open_rel(root_fd, "/".join(parts[:-1]), create=create)
    try: return fd, parts[-1], "/".join(parts)
    except BaseException: os.close(fd); raise


def check_target(pfd, name, where):
    """要改写或改权限的现有文件：软链、硬链接（st_nlink > 1，别的名字可能在实例外）、目录/管道/设备都拒。返回它的 stat；不存在返回 None。"""
    st = _lstat_at(pfd, name)
    if st is None: return None
    if stat.S_ISLNK(st.st_mode): raise WriteRefused("symlink", where, os.readlink(name, dir_fd=pfd))
    if not stat.S_ISREG(st.st_mode): raise WriteRefused("notfile", where)
    if st.st_nlink != 1: raise WriteRefused("hardlink", where, f"st_nlink={st.st_nlink}")
    return st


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


def _fchmod_in(pfd, name, shown, mode):
    """在已经逐级确认过的父目录里改一个文件的权限：O_NOFOLLOW 打开，在句柄上 fchmod。软链、硬链接（会连实例外同一个 inode 一起改）、非普通文件都拒。"""
    check_target(pfd, name, shown)
    fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0), dir_fd=pfd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode): raise WriteRefused("notfile", shown)
        if st.st_nlink != 1: raise WriteRefused("hardlink", shown, f"st_nlink={st.st_nlink}")
        os.fchmod(fd, mode)
    finally: os.close(fd)


def fchmod_at(root_fd, rel, mode):
    """改 root_fd 下一个现有普通文件的权限：逐级打开父目录，O_NOFOLLOW 打开文件，在句柄上 fchmod；不跟着任何软链走。"""
    pfd, name, shown = parent_rel(root_fd, rel)
    try: return _fchmod_in(pfd, name, shown, mode)
    finally: os.close(pfd)


def fchmod_under(root, path, mode):
    """fchmod_at 的绝对路径写法：path 在 root 下面时从 root 的句柄逐级打开，否则从 / 逐级打开。"""
    path, root = os.path.abspath(os.fspath(path)), os.path.abspath(os.fspath(root))
    if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
        rfd = root_fd_of(root)
        try: return fchmod_at(rfd, os.path.relpath(path, root), mode)
        finally: os.close(rfd)
    pfd, name = parent_fd(path)
    try: return _fchmod_in(pfd, name, path, mode)
    finally: os.close(pfd)


def mkdir_at(root_fd, rel, mode=0o755):
    """root_fd 下逐级建目录：已有的必须是目录、不是软链。返回展示路径。"""
    fd, shown = open_rel(root_fd, rel, create=True, mode=mode)
    os.close(fd); return shown


def root_fd_of(path):
    """一个绝对目录的句柄，当逐级助手的根（实例根、暂存目录的持有目录）。只打开它自己，不跟最后一级的软链。"""
    return os.open(os.path.abspath(os.fspath(path)), dir_open_flags())


def write_atomic_under(root, path, text, mode=None):
    """write_atomic_at 的绝对路径写法：path 在 root 下面时从 root 的句柄逐级打开（root 自己可能是经软链写到的，不算），否则从 / 逐级打开。"""
    path, root = os.path.abspath(os.fspath(path)), os.path.abspath(os.fspath(root))
    if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
        _state_check(path, text)
        rfd = root_fd_of(root)
        try: return write_atomic_at(rfd, os.path.relpath(path, root), text, mode=mode, create_parent=True, _checked=True)
        finally: os.close(rfd)
    return write_atomic(path, text, create_parent=True, mode=mode)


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


def open_secure_path(raw, inst, cfg, missing, final_dir, forbid=None, workflow_style=False):
    """工作流/SkillHub 入口的唯一判法：从根目录逐级安全打开，用打开后的 fd 真实身份判禁区；哪一级不存在，按规范化后的路径前缀和最近一级已打开祖先的真实身份判。
    相对路径按实例目录拼；调用方传绝对路径时原样用。返回（最后一级句柄, 逐级确认过的路径, 禁区判官）。"""
    fb = forbid or _Forbid(inst, cfg or {})
    p = _absolute(str(raw or ""), inst)
    if not p: raise WorkflowError(missing)
    fd, shown = _open_secure(p, final_dir, missing, fb)
    return fd, shown, fb


def open_secure_dir(raw, inst, cfg, missing, forbid=None):
    """目录制品入口：open_secure_path 的 final_dir=True 形式。"""
    return open_secure_path(raw, inst, cfg, missing, True, forbid)


def _open_secure(path, final_dir, missing, forbid=None):
    """从根目录起逐级 open，每一级都 O_NOFOLLOW；每一级句柄再按文件身份查禁区。返回（句柄, 逐级确认过的路径）。调用方负责关句柄。
    哪一级不存在：在禁区的先报禁区原因，只有不在禁区的才报不存在。"""
    if bad_platform := _platform_error(): raise WorkflowError(bad_platform)
    flags0 = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    try: fd = os.open(os.sep, flags0 | os.O_DIRECTORY)
    except OSError as e: raise WorkflowError(T('读不到工作流：根目录打不开（{0}）', e.strerror or type(e).__name__)) from None
    stack, parts = [], path.split(os.sep)[1:]
    parts = [x for x in parts if x not in ("", ".")]
    whole = os.path.normpath(_shown(parts))   # 整条路径的规范写法。从清过的各级拼，不直接 normpath 原写法：那样开头的双斜杠会留着，前缀规则认不出 //etc/… 这类拼法
    try:
        if not parts and forbid: forbid.fd_check(fd, os.sep, final=True)
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            flags = flags0 | os.O_NOFOLLOW
            if not last or final_dir: flags |= os.O_DIRECTORY
            else: flags |= os.O_NONBLOCK   # FIFO 打开不挂住；普通文件不受影响，fstat 后非普通文件立即拒绝
            nxt = _open_one(fd, part, flags, stack, missing, forbid, whole)
            newstack = (stack[:-1] if stack else []) if part == ".." else stack + [part]
            try:
                if forbid: forbid.fd_check(nxt, _shown(newstack), final=last)
            except Exception:
                os.close(nxt); raise
            os.close(fd); fd = nxt; stack = newstack
        return fd, _shown(stack)
    except Exception as e:
        os.close(fd)
        if isinstance(e, WorkflowError) and e.code == "symlink":   # 机器原因码：翻译后的文字不当机器值用
            try: rp = os.path.realpath(path)
            except (OSError, ValueError): rp = ""
            if rp: raise WorkflowError(str(e) + T('。这条路径经过软链接。确认它指向的是你要的文件后，改成真实路径：{0}', rp), code="symlink-advised") from None
        raise


class SecureWorkflow:
    """一次安全读取的结果：body 来自 fd；setting_path/content_path 是逐级打开确认过的路径，不做 realpath。"""

    def __init__(self, body, setting_path, content_path):
        self.body, self.setting_path, self.content_path = body, setting_path, content_path


def read_secure(v, inst, cfg=None):
    """读取一个自定义工作流。任何一级软链接、硬链接、禁区、非普通文件、超大或读不了都抛 WorkflowError；非字符串形状抛 ShapeError。"""
    text = workflow_text(v)
    if "\0" in text: raise WorkflowError(T('这个平台读不了自定义工作流，原因：路径里有 NUL 字节；不会退回不安全读法'))
    raw = _absolute(text, inst)
    if not raw: raise WorkflowError(T('读不到工作流：没写路径'))
    fb = _Forbid(inst, cfg or {})
    missing = T('读不到工作流：路径 {0} 不存在', raw)
    is_md = raw.rstrip(os.sep).endswith(".md")
    try:
        fd, setting_path, fb = open_secure_path(raw, inst, cfg or {}, missing, not is_md, fb, workflow_style=True)
    except WorkflowError as e:
        if is_md or getattr(e, "code", "") != "notdir": raise   # 机器原因码：非目录才退回按目录再试
        fd, setting_path, fb = open_secure_path(raw, inst, cfg or {}, missing, False, fb, workflow_style=True)
    try:
        if is_md:
            content_path = setting_path
        else:
            if not stat.S_ISDIR(os.fstat(fd).st_mode): raise WorkflowError(T('读不到工作流：{0} 不是工作流目录或 .md 文件', setting_path))
            missing_skill = T('读不到工作流：工作流文件 {0} 不存在', os.path.join(setting_path, 'SKILL.md'))
            nxt = _open_one(fd, "SKILL.md", os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | os.O_NOFOLLOW | os.O_NONBLOCK, setting_path.split(os.sep)[1:], missing_skill, None)
            content_path = os.path.join(setting_path, "SKILL.md")
            try: fb.fd_check(nxt, content_path)
            except Exception:
                os.close(nxt); raise
            os.close(fd); fd = nxt
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode): raise WorkflowError(T('读不到工作流：{0} 不是文件', content_path))
        if st.st_nlink != 1: raise WorkflowError(T('读不到工作流：{0} 有硬链接（st_nlink={1}），不能用：同一内容可能有别的入口', content_path, st.st_nlink))
        if st.st_size > MAX_BYTES: raise WorkflowError(T('读不到工作流：{0} 超过 {1}KB', content_path, MAX_BYTES // 1024))
        data = b""
        while len(data) <= MAX_BYTES:
            try: chunk = os.read(fd, MAX_BYTES + 1 - len(data))
            except OSError as e: raise WorkflowError(T('读不到工作流：工作流文件 {0} 读不了（{1}）', content_path, e.strerror or type(e).__name__)) from None
            if not chunk: break
            data += chunk
        if len(data) > MAX_BYTES: raise WorkflowError(T('读不到工作流：{0} 超过 {1}KB', content_path, MAX_BYTES // 1024))
        try: body = data.decode("utf-8")
        except UnicodeDecodeError: raise WorkflowError(T('读不到工作流：工作流文件 {0} 读不了（UnicodeDecodeError）', content_path)) from None
        return SecureWorkflow(body, setting_path, content_path)
    finally:
        os.close(fd)


def read_body(v, inst, cfg=None):
    """全仓库唯一的工作流正文入口：原始配置值 + 实例目录 → 正文；不能用时抛 WorkflowError。"""
    return read_secure(v, inst, cfg).body


def module_dir(file):
    """已安装模块自己的真实目录：只用来找随代码一起装的内置工作流，不用于用户配置的路径。"""
    return os.path.dirname(os.path.realpath(file))


def validate_detail(v, inst, cfg):
    """保存和安装时的同源校验。返回（逐级确认过的设置路径，错误文字，机器原因码）；错误为空就是能用。"""
    try: return read_secure(v, inst, cfg).setting_path, "", ""
    except ShapeError as e: return "", str(e), "shape"
    except (WorkflowError, ValueError) as e: return os.path.normpath(_absolute(v, inst)), str(e), getattr(e, "code", "")


def validate(v, inst, cfg):
    """保存和安装时的同源校验。返回（逐级确认过的设置路径，错误文字）；错误为空就是能用。"""
    p, err, _code = validate_detail(v, inst, cfg)
    return p, err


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


def _stdin_runs_code(head):
    """剥掉正文之后的命令文字里，有没有拿标准输入当程序跑的命令（_STDIN_SHELL，没带脚本的 _STDIN_INTERP；点号只在命令位置上算 source）。
    切不开（引号没配对）按有算。"""
    try:
        lx = shlex.shlex(head, posix=True, punctuation_chars=True); lx.whitespace_split = True
        toks = list(lx)
    except ValueError: return True
    for k, t in enumerate(toks):
        n = os.path.basename(t)
        if n in _STDIN_SHELL or (n == "." and (k == 0 or set(toks[k - 1]) <= set("();&|<>"))) or (_STDIN_INTERP.match(n) and (k + 1 == len(toks) or toks[k + 1].startswith("-"))): return True
    return False


# 正文能当文字的只有这几种“收文字”的命令（白名单；不按“会跑标准输入的程序”列黑名单：$SH、别名、没列到的解释器都照判）：
# 本实例 tasks.py 的通道命令（交回、进展、留言）、git commit -F -（提交说明）、cat > 文件 / cat >> 文件 / tee 文件（写进文件，后面不接管道）。
_SEP = re.compile(r"\|\||&&|;|\|(?!\|)|(?<![>&])&(?!>)|[()]")   # >&1、&> 里的 & 是重定向，不是分隔符
_GIT_MSG = re.compile(r"git(?:[ \t]+-C[ \t]+\S+)?[ \t]+commit(?:[ \t]+-[-\w=]+)*[ \t]+-F[ \t]*-(?:[ \t]+-[-\w=]+)*")
_FILE_SINK = re.compile(r"cat[ \t]*>>?[ \t]*[^\s<>|&;$`]+|tee(?:[ \t]+-a)?(?:[ \t]+[^\s<>|&;$`-][^\s<>|&;$`]*)+")


def _shell_comment_at(line, word=False):
    """一行里第一个 shell 注释 # 的下标；没有返回 -1。# 只在词首算：引号、反引号、$(…) 里的不算，x#y 里的也不算。
    只扫一行，给 heredoc 操作符后面那截用；初始 word 为真表示这截紧接在一个词后面（空白之后出现的 # 仍是词首）。"""
    q, esc_ok, tick = "", True, False
    sub = arith = param = 0
    j = 0
    while j < len(line):
        c = line[j]
        if c == "\\" and esc_ok:
            if j + 1 < len(line): word = True
            j += 2; continue
        if q:
            if c == q: q, esc_ok = "", True
            j += 1; continue
        if c == "`":
            tick = not tick; word = True
            j += 1; continue
        if tick: j += 1; continue
        if arith:
            if line.startswith("))", j): arith -= 1; j += 2; continue
            j += 1; continue
        ansi = line.startswith("$'", j)
        if c in "'\"" or ansi:
            q = "'" if ansi else c; esc_ok = q != "'" or ansi
            word = True
            j += 2 if ansi else 1; continue
        if line.startswith("$((", j): arith += 1; word = True; j += 3; continue
        if line.startswith("((", j): arith += 1; word = True; j += 2; continue
        if line.startswith("${", j): param += 1; word = True; j += 2; continue
        if line.startswith("$(", j) or (c in "<>" and line.startswith(c + "(", j)): sub += 1; word = False; j += 2; continue   # 替换内部重新从命令位置起算词首
        if c == ")" and sub: sub -= 1; word = True; j += 1; continue   # 整个替换是外层命令的一个词
        if c == "}" and param: param -= 1; j += 1; continue
        if c in " \t\r": word = False
        elif c == "#" and not word: return j
        elif c in ";&|()<>": word = False
        else: word = True
        j += 1
    return -1


def _without_shell_comment(line, word=False):
    """去掉一行里词首 # 开始的注释。注释本身不执行，里面的管道、分号和 << 都不是 shell 语法。"""
    k = _shell_comment_at(line, word)
    return line[:k] if k >= 0 else line


def _text_sink(prefix, rest):
    """一个 heredoc 交给的命令（操作符所在的那一段：前面到上一个分隔符、后面到下一个分隔符）是不是收文字的命令。"""
    rest = _without_shell_comment(rest, word=True)   # rest 紧接结束标记那个词；空白后的 # 是注释，注释里的 |/;/<< 不算语法
    before, after = _SEP.split(prefix)[-1], _SEP.split(rest)[0]
    seg = re.sub(r"[ \t]+", " ", before + " " + after).strip()
    if _FILE_SINK.fullmatch(seg): return not re.match(r"[^|&;]*\|(?!\|)", rest)   # 写进文件，后面不接管道
    seg = re.sub(r"(?:^|\s)\d*(?:>>?|&>)&?\s*[^\s<>|&;$`]+", "", seg).strip()   # 通道命令、提交说明的输出重定向（>> /dev/null、2>&1）不改变正文交给谁
    piped = bool(re.match(r"[^|&;]*\|(?!\|)", rest))
    m = _CTRL_HEAD.fullmatch(seg)
    unq = lambda w: w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w
    if m and os.path.basename(unq(m.group(2))) == "tasks.py": return True
    if _GIT_MSG.fullmatch(seg): return True
    return bool(_FILE_SINK.fullmatch(seg)) and not piped


def cut_heredocs(s):
    """把一条命令文字切成 (要判的命令文字, 各个 heredoc 的正文)。只认引号外面的 << 和 <<-，结束标记是不加引号或整体引号包住的一个词；
    先按 bash 语义认注释（# 只在词首算，引号里的不算）：注释里的 << 不是操作符，注释本身从要判的命令文字里去掉，后面的行照常当命令判。
    标记那一行之后到独占一行的结束标记（只有 <<- 能在前面带制表符）是正文，从命令文字里拿掉，<<结束标记 换成一个空格——结束标记之后接的命令留在命令文字里照判。
    下面几种整段不切、原样返回 (原文, [])，调用方按切不开处理（正文照旧当命令判）：没有结束标记的；一行带两个以上 heredoc 的；
    结束标记没加引号而正文里有 $ 或反引号的（bash 会展开，$(cat 私密路径) 是真读）；操作符那一行到行尾还有没闭合的引号、反引号、${…、$((…，或者以反斜杠收尾的，
    以及操作符之后新开、到行尾还没闭合的 $(…)、<(…)、>(…) 的（bash 先把这些读完才轮到正文，中间的行是真的命令；操作符之前就开着的不管：
    echo $(cat <<'EOF' 这种正文紧接着来）；正文是交给拿标准输入当程序跑的命令的（_stdin_runs_code）。
    引号、反引号、${…、$((… 可以跨行：多行引号串里的 << 不是 heredoc。
    hooks/ 下看 Bash 命令行的护栏（hook_failclosed.heredoc_free）、隐私钩子认通道命令（control_cmd）和判路径规则（private_hit）、agents.py 的 agy 配置目录护栏
    都用这一份：正文是交给程序的话（交回、进展、提交说明），里面提到 claude、配置目录、私密路径不是在做它。"""
    s = str(s or "")
    if "<<" not in s and "#" not in s: return s, []   # 没有 heredoc 也没有注释：原样返回，不做逐字符扫描
    lines, out, bodies, i = s.split("\n"), [], [], 0
    q, esc_ok = "", True
    sub = tick = arith = param = 0   # 没闭合的 $(、<(、>(（命令替换、进程替换）；在反引号里；在 ((…)) 里；在 ${…} 里的层数
    while i < len(lines):
        line, buf, skip, j, cut, cont, sub0 = lines[i], [], i + 1, 0, 0, False, 0
        word = bool(q or tick or arith or param)   # 换行在外层和命令替换里都是分隔符；跨行的引号/参数/算术展开里仍是同一团语法
        while j < len(line):
            c = line[j]
            if c == "\\" and esc_ok:
                cont = j + 1 == len(line)
                if not cont: word = True
                buf.append(line[j:j + 2]); j += 2; continue
            if q:
                if c == q: q, esc_ok = "", True
                buf.append(c); j += 1; continue
            if c == "`":
                word = True
                tick = not tick; buf.append(c); j += 1; continue
            if tick: buf.append(c); j += 1; continue
            if arith:   # 算术展开到 )) 为止，里面的引号、反引号、<< 都不算
                if line.startswith("))", j): arith -= 1; buf.append("))"); j += 2; continue
                buf.append(c); j += 1; continue
            if c in " \t\r": word = False; buf.append(c); j += 1; continue
            if c == "#" and not word: break   # 词首的 # 到行尾都是注释：注释里的 << 不是 heredoc 操作符（命令替换里面的词法也按这个算）
            ansi = line.startswith("$'", j)
            if c in "'\"" or ansi:
                q = "'" if ansi else c; esc_ok = q != "'" or ansi   # 单引号里反斜杠不转义，$'…' 里转义
                word = True
                buf.append("$'" if ansi else c); j += 2 if ansi else 1; continue
            if line.startswith("$((", j): arith += 1; word = True; buf.append("$(("); j += 3; continue   # 算术展开：里面的 << 不是 heredoc
            if line.startswith("((", j): arith += 1; word = True; buf.append("(("); j += 2; continue
            if line.startswith("${", j): param += 1; word = True; buf.append("${"); j += 2; continue
            if line.startswith("$(", j) or (c in "<>" and line.startswith(c + "(", j)): sub += 1; word = False; buf.append(line[j:j + 2]); j += 2; continue   # 替换内部重新从命令位置起算词首
            if c == ")" and sub: sub -= 1; word = True; buf.append(c); j += 1; continue   # 整个替换是外层命令的一个词
            if c == "}" and param: param -= 1; buf.append(c); j += 1; continue
            if line.startswith("<<<", j): buf.append("<<<"); word = True; j += 3; continue   # here-string，不是 heredoc
            m = _HEREDOC.match(line, j) if line.startswith("<<", j) else None
            if m:
                if cut: return s, []
                sub0 = sub
                term, dash, k = m.group(2), line[j + 2] == "-", i + 1
                while k < len(lines) and (lines[k].lstrip("\t") if dash else lines[k]) != term: k += 1
                if k == len(lines) or (not m.group(1) and any(ch in l for l in lines[i + 1:k] for ch in "$`")): return s, []
                if not _text_sink("".join(buf), line[m.end():]): return s, []   # 交给的不是收文字的命令：整段照判
                bodies.append("\n".join(lines[i + 1:k])); skip = k + 1
                cut, j, word = cut + 1, m.end(), True; buf.append(" "); continue
            if c in ";&|()<>": word = False
            else: word = True
            buf.append(c); j += 1
        if cut and (q or tick or arith or param or cont or sub != sub0): return s, []
        out.append("".join(buf)); i = skip
    head = "\n".join(out)
    return (s, []) if bodies and _stdin_runs_code(head) else (head, bodies)


def _decode_ansi_c_body(body):
    """$'…' 里的 ANSI-C 转义解码（shell_probe_text / decode_ansi_c_quotes 共用这一份）。"""
    s, out, i, n = str(body or ""), [], 0, len(str(body or ""))
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
              "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            e = s[i + 1]
            if e in simple: out.append(simple[e]); i += 2; continue
            if e == "x":
                j = i + 2
                while j < n and j < i + 4 and s[j] in "0123456789abcdefABCDEF": j += 1
                if j > i + 2: out.append(chr(int(s[i + 2:j], 16))); i = j; continue
            if e in "uU":
                width = 4 if e == "u" else 8
                hexs = s[i + 2:i + 2 + width]
                if len(hexs) == width and all(ch in "0123456789abcdefABCDEF" for ch in hexs):
                    cp = int(hexs, 16)
                    if cp <= 0x10ffff: out.append(chr(cp)); i += 2 + width; continue
            if e in "01234567":
                j = i + 1
                while j < n and j < i + 4 and s[j] in "01234567": j += 1
                out.append(chr(int(s[i + 1:j], 8))); i = j; continue
            out.append(e); i += 2; continue
        out.append(s[i]); i += 1
    return "".join(out)


def decode_ansi_c_quotes(cmd):
    """把 Bash ANSI-C 引号 $'…'（只在引号外，与 Bash 语义一致）解码后替换成 shlex.quote(decoded)。
    单引号/双引号里的不算（双引号只跳过 \" / \\）；相邻拼接（$'\\x67'it → 'g'it）交给后续 shell 词法自然合成一个词；
    $' 未闭合原样保留，交后续词法按切不开失败关闭。"""
    s, out, i, n = str(cmd or ""), [], 0, len(str(cmd or ""))
    quote = ""
    while i < n:
        c = s[i]
        if quote == "'":
            out.append(c); i += 1
            if c == "'": quote = ""
            continue
        if quote == '"':
            if c == "\\" and i + 1 < n and s[i + 1] in ('"', "\\"):
                out.append(s[i:i + 2]); i += 2; continue
            out.append(c); i += 1
            if c == '"': quote = ""
            continue
        if c == "\\" and i + 1 < n:
            out.append(s[i:i + 2]); i += 2; continue
        if c in ("'", '"'):
            quote = c; out.append(c); i += 1; continue
        if c == "$" and i + 1 < n and s[i + 1] == "'":
            j = i + 2
            while j < n:
                if s[j] == "\\":
                    j += 2 if j + 1 < n else 1
                    continue
                if s[j] == "'": break
                j += 1
            if j >= n:
                out.append(s[i:]); break
            out.append(shlex.quote(_decode_ansi_c_body(s[i + 2:j])))
            i = j + 1; continue
        out.append(c); i += 1
    return "".join(out)


def shell_probe_text(cmd):
    """早退门的 shell 粗归一化：去掉引号拼接和反斜杠转义（保留被转义字符），解出 $'…' 的 ANSI-C 转义。
    只用来决定要不要完整扫（宁可多扫不早退），不代表真实执行语义；g''it / g\\it / x''args / w''ecom-cli 等都还原成连续词。"""
    s = str(cmd or "")
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n:
            if s[i + 1] == "\n": i += 2; continue
            if s[i + 1] == "\r" and i + 2 < n and s[i + 2] == "\n": i += 3; continue
            out.append(s[i + 1]); i += 2; continue
        if c == "$" and i + 1 < n and s[i + 1] == "'":
            j = i + 2
            while j < n:
                if s[j] == "\\":
                    j += 2 if j + 1 < n else 1
                    continue
                if s[j] == "'": break
                j += 1
            out.append(_decode_ansi_c_body(s[i + 2:j]))
            i = j + 1 if j < n else n
            continue
        if c in ("'", '"'): i += 1; continue
        out.append(c); i += 1
    return "".join(out)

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


def _ind_read_paren(s, start):
    """从 $( 之后的 start 起读到配对的 )；返回 (内部文字, 结束下标) 或 (None, start)。"""
    depth, q, i, n = 1, "", start, len(s)
    while i < n:
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n: i += 2; continue
            if c == q: q = ""
            i += 1; continue
        if c == "\\" and i + 1 < n: i += 2; continue
        if c in "'\"": q = c; i += 1; continue
        if c == "(": depth += 1; i += 1; continue
        if c == ")":
            depth -= 1
            if not depth: return s[start:i], i + 1
            i += 1; continue
        i += 1
    return None, start


def _ind_read_tick(s, start):
    """从反引号之后的 start 起读到结束反引号；返回 (内部文字, 结束下标) 或 (None, start)。"""
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n: i += 2; continue
        if c == "`": return s[start:i], i + 1
        i += 1
    return None, start


def _ind_scan(text):
    """把 shell 文字切成词/操作符（引号已去，$ 和反引号保留）并收出命令替换里的内层文字；切不开抛 ValueError。"""
    toks, subs, buf, started, i, n = [], [], [], False, 0, len(text)

    def flush():
        nonlocal buf, started
        if started or buf: toks.append(("w", "".join(buf)))
        buf, started = [], False

    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n:
                if text[i + 1] == "\n": i += 2; continue
                buf.append(text[i + 1]); started = True; i += 2; continue
            i += 1; continue
        if c == "'":
            j = text.find("'", i + 1)
            if j < 0: raise ValueError("unclosed quote")
            buf.append(text[i + 1:j]); started = True; i = j + 1; continue
        if c == '"':
            i += 1; started = True
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    if text[i + 1] == "\n": i += 2; continue
                    if text[i + 1] in '\\"$`': buf.append(text[i + 1]); i += 2; continue
                    buf.append("\\"); i += 1; continue
                if text[i] == "$" and i + 1 < n and text[i + 1] == "(":
                    inner, j = _ind_read_paren(text, i + 2)
                    if inner is None: raise ValueError("unclosed substitution")
                    subs.append(inner); buf.append(text[i:j]); i = j; continue
                if text[i] == "`":
                    inner, j = _ind_read_tick(text, i + 1)
                    if inner is None: raise ValueError("unclosed backtick")
                    subs.append(inner); buf.append(text[i:j]); i = j; continue
                buf.append(text[i]); i += 1
            if i >= n: raise ValueError("unclosed quote")
            i += 1; continue
        if c == "`":
            inner, j = _ind_read_tick(text, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); buf.append(text[i:j]); started = True; i = j; continue
        if c == "$" and i + 1 < n and text[i + 1] == "(":
            inner, j = _ind_read_paren(text, i + 2)
            if inner is None: raise ValueError("unclosed substitution")
            subs.append(inner); buf.append(text[i:j]); started = True; i = j; continue
        if c == "#" and not started:
            j = text.find("\n", i + 1)
            if j < 0: break
            i = j; continue
        if c in " \t\r":
            flush(); i += 1; continue
        if c in "{}" and (started or buf):
            buf.append(c); started = True; i += 1; continue   # 词中间的花括号是字面量（-I{}、${w}、{a,b}）
        if c == "{" and i + 1 < n and text[i + 1] == "}" and not (i and text[i - 1] == ")"):
            buf.append("{}"); started = True; i += 2; continue   # 独立占位符 {}；函数名后紧跟的 {} 留给 _ind_has_function
        op = next((x for x in _IND_OPS if text.startswith(x, i)), None)
        if op:
            if op in _IND_REDIRS and buf and all(ch.isdigit() for ch in "".join(buf)): buf, started = [], False
            flush(); toks.append(("o", op)); i += len(op); continue
        buf.append(c); started = True; i += 1
    flush()
    return toks, subs


def _ind_var_word_name(word):
    """词是不是正好是 $VAR / ${VAR} 形式，是则返回变量名。"""
    m = re.fullmatch(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})", str(word or ""))
    return (m.group(1) or m.group(2)) if m else None


def _ind_apply_assignments(words, env):
    """收集顺序段开头的简单字面赋值：只认 KEY=VAL 且值纯字面（不含 $/反引号/命令替换）；
    后续重新赋值更新，含展开或空值的清空；unset 也清。"""
    for w in words:
        s = str(w or "")
        if not _IND_ASSIGN.match(s): break
        name, val = s.split("=", 1)
        if val and "$" not in val and "`" not in val and "__YBCMDSUB__" not in val:
            env[name] = val
        else:
            env.pop(name, None)
    if words and os.path.basename(str(words[0] or "")) == "unset":
        for w in words[1:]:
            s = str(w or "")
            if s and not s.startswith("-") and _IND_IDENT.match(s):
                env.pop(s, None)


def _ind_strip(words, stop_xargs=False, env=None):
    """剥掉命令前导的 KEY=VAL 赋值和 env/sudo/xargs/stdbuf/busybox 等包装，返回真正执行的词列；stop_xargs 时停在 xargs 本身。
    env 是有字面值的变量表，命令头是 $VAR/${VAR} 且表里有值时先展开。"""
    w = list(words)
    for _ in range(16):
        while w and _IND_ASSIGN.match(str(w[0] or "")): w.pop(0)
        if not w: return w
        if env:
            vn = _ind_var_word_name(w[0])
            if vn is not None and vn in env: w[0] = env[vn]
        base = os.path.basename(str(w[0] or ""))
        if base == "xargs" and stop_xargs: return w
        if base == "sudo":
            rest, takes = w[1:], ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-r", "--role",
                                  "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot")
            while rest and rest[0].startswith("-") and rest[0] != "--":
                opt = rest.pop(0)
                if opt in takes and rest: rest.pop(0)
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "env":
            rest = w[1:]
            while rest:
                a = rest[0]
                if a == "--": rest = rest[1:]; break
                if a in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0"):
                    rest = rest[2:] if len(rest) > 1 else []; continue
                if a.startswith("-"): rest = rest[1:]; continue
                if _IND_ASSIGN.match(a): rest = rest[1:]; continue
                break
            w = rest; continue
        if base == "stdbuf":
            rest = w[1:]
            takes = ("-i", "-o", "-e", "--input", "--output", "--error")
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt == "--": break
                if opt in takes and rest: rest.pop(0)
            w = rest; continue
        if base == "xargs":
            parts = _ind_xargs_parts(w)
            w = parts[0] if parts else []
            continue
        if base == "busybox":
            w = w[1:]; continue
        if base == "time":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-f", "--format") and rest: rest.pop(0)
            w = rest; continue
        if base in ("command", "exec", "nohup", "setsid"):
            rest = w[1:]
            if base == "exec":
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt == "-a" and rest: rest.pop(0)
            else:
                while rest and rest[0].startswith("-") and rest[0] != "--": rest = rest[1:]
            if rest and rest[0] == "--": rest = rest[1:]
            w = rest; continue
        if base == "timeout":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-k", "-s", "--kill-after", "--signal") and rest: rest.pop(0)
            if rest: rest.pop(0)
            w = rest; continue
        if base == "nice":
            rest = w[1:]
            while rest and rest[0].startswith("-"):
                opt = rest.pop(0)
                if opt in ("-n", "--adjustment") and rest: rest.pop(0)
            w = rest; continue
        break
    return w


def _ind_proc_sub_shell(toks):
    """命令里的进程替换 `<(…)` 是不是直接交给了 shell / source / . 当脚本跑：从 <( 往前找同一条命令的命令头（剥掉赋值、包装）。"""
    for i in range(len(toks) - 1):
        if toks[i] != ("o", "<") or toks[i + 1] != ("o", "("): continue
        words = []
        for kind, val in reversed(toks[:i]):
            if kind == "o" and val in _IND_CTRL: break
            if kind == "o" and val in _IND_REDIRS: continue
            if kind == "w": words.append(val)
        words.reverse()
        argv = _ind_strip(words)
        if not argv: continue
        base = os.path.basename(argv[0])
        if base in SHELL_NAMES or base in ("source", "."): return True
    return False


def _ind_pipelines(toks):
    """按命令分隔符和管道切：返回 [[段, …], …]，每个元素是一条管道（段是 token 列表）。"""
    groups, group, seg = [], [], []

    def end_seg():
        nonlocal seg
        if seg: group.append(seg)
        seg = []

    def end_group():
        end_seg()
        if group: groups.append(list(group)); group.clear()

    for kind, val in toks:
        if kind == "o" and val in ("|", "|&"):
            end_seg(); continue
        if kind == "o" and val in _IND_CTRL:
            end_group(); continue
        seg.append((kind, val))
    end_group()
    return groups


def _ind_seg_words(seg):
    """一段命令的参数词（重定向符和目标不算参数）。"""
    words, skip = [], False
    for kind, val in seg:
        if kind == "o" and val in _IND_REDIRS:
            skip = True; continue
        if kind == "o": continue
        if skip: skip = False; continue
        words.append(val)
    return words


def _ind_seg_text(seg):
    """一段命令的全部词/操作符文字（含重定向目标），用来判上游段有没有提到受保护工具名。"""
    return " ".join(val for _kind, val in seg)


def _ind_has_function(toks):
    """有没有 shell 函数定义：name(){ … 或 function name（只在命令位置认，引号里的文字不是）。"""
    def at_cmd_start(i):
        if i == 0: return True
        kind, val = toks[i - 1]
        return kind == "o" and val in _IND_CTRL
    for i, (kind, val) in enumerate(toks):
        if kind != "w" or not at_cmd_start(i): continue
        if val == "function":
            if i + 1 < len(toks) and toks[i + 1][0] == "w" and _IND_IDENT.match(toks[i + 1][1]): return True
        if _IND_IDENT.match(val) and i + 3 < len(toks) and toks[i + 1] == ("o", "(") and toks[i + 2] == ("o", ")") and toks[i + 3] == ("o", "{"):
            return True
    return False


def _ind_script_parts(argv):
    """shell -c 的 (脚本文本, 脚本之后的位置参数) 或 eval 的 (参数文字, [])；不是这两种返回 None。"""
    if not argv: return None
    base = os.path.basename(argv[0])
    if base in SHELL_NAMES:
        i = 1
        while i < len(argv):
            x = argv[i]
            if x == "--": return (argv[i + 1], argv[i + 2:]) if i + 1 < len(argv) else None
            if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
            if x.startswith("-") and not x.startswith("--") and "c" in x[1:]:
                k = i + 1 + (1 if i + 1 < len(argv) and argv[i + 1] == "--" else 0)
                return (argv[k], argv[k + 1:]) if k < len(argv) else None
            if x.startswith("-") or x.startswith("+"): i += 1; continue
            return None
        return None
    if base == "eval" and len(argv) > 1: return " ".join(argv[1:]), []
    return None


def _ind_script(argv):
    """shell -c 的脚本或 eval 的参数；不是这两种返回 None。"""
    parts = _ind_script_parts(argv)
    return parts[0] if parts else None


def _ind_reads_stdin_shell(argv):
    """下游实际命令是不是不带 -c、没有脚本文件参数、从标准输入读脚本的 shell。"""
    if not argv or os.path.basename(argv[0]) not in SHELL_NAMES: return False
    i = 1
    while i < len(argv):
        x = argv[i]
        if x == "--": return i + 1 >= len(argv)
        if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if x.startswith("-") and not x.startswith("--") and "c" in x[1:]: return False
        if x.startswith("-") or x.startswith("+"): i += 1; continue
        return False
    return True


def _ind_mentions(protected, text):
    if callable(protected): return bool(protected(str(text or "")))
    pat = protected if hasattr(protected, "search") else re.compile(str(protected))
    return bool(pat.search(str(text or "")))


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


def _ind_xargs_parts(words, env=None):
    """执行 xargs 的段剥掉包装后返回 (要执行的子命令词列, 替换串)，否则 None。
    替换串取 -I <rep> / -I<rep> / -i<rep> / --replace[=rep] 及 GNU 无歧义缩写（如 --repl=Z），默认 {}；
    -i/--replace/-l/-e/--eof/--max-lines 的可选值只认紧贴或等号形式，单独出现时不吃下一个词；
    GNU 长选项按前缀唯一匹配：未知或歧义长选项放回 rest 头部并停止，交下游按选项没剥干净失败关闭。
    env 里的字面变量先展开命令头（X=xargs; $X ...）。"""
    w = _ind_strip(words, stop_xargs=True, env=env)
    if not w or os.path.basename(str(w[0] or "")) != "xargs": return None
    rest, rep = w[1:], "{}"
    while rest and str(rest[0]).startswith("-") and str(rest[0]) != "-":
        opt = str(rest.pop(0))
        if opt == "--": break
        if opt.startswith("--"):
            name, eq, val = opt[2:].partition("=")
            matches = [k for k in _IND_XARGS_LONG if k.startswith(name)] if name else []
            if len(matches) != 1:
                rest.insert(0, opt)
                break
            full = matches[0]
            kind = _IND_XARGS_LONG[full]
            if full == "replace":
                if eq:
                    if val: rep = val
                else:
                    rep = "{}"
            elif kind == "required":
                if not eq and rest: rest.pop(0)
            continue
        k = 1
        while k < len(opt):
            ch = "-" + opt[k]
            if ch in _IND_XARGS_VALUE or ch in _IND_XARGS_OPT_VALUE:
                optional = ch in _IND_XARGS_OPT_VALUE
                if k + 1 < len(opt): val, k = opt[k + 1:], len(opt)
                elif not optional and rest: val, k = str(rest.pop(0)), k + 1
                else: val, k = "", k + 1
                if ch in ("-I", "-i") and val: rep = val
                continue
            k += 1
    return rest, rep


_IND_XARGS_SHELLS = SHELL_NAMES | frozenset(("eval", "source", "."))


def _ind_xargs_head_protected(xargv, head, raw_head, protected):
    """xargs 剥完选项后的命令头是不是调用方关心的受保护工具（git/gh 等）。"""
    if _ind_mentions(protected, head) or _ind_mentions(protected, raw_head): return True
    if os.path.basename(head) == "gh":
        return _ind_mentions(protected, " ".join(str(x) for x in xargv))
    return False


def _ind_decode_backslash_escapes(text):
    """printf 格式串/echo -e 会解释的基本转义还原；不认识的序列保留反斜杠。"""
    s, out, i, n = str(text or ""), [], 0, len(str(text or ""))
    simple = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
              "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            c = s[i + 1]
            if c in simple: out.append(simple[c]); i += 2; continue
            if c == "x":
                j = i + 2
                while j < n and j < i + 4 and s[j] in "0123456789abcdefABCDEF": j += 1
                if j > i + 2: out.append(chr(int(s[i + 2:j], 16))); i = j; continue
            if c in "01234567":
                j = i + 1
                while j < n and j < i + 4 and s[j] in "01234567": j += 1
                out.append(chr(int(s[i + 1:j], 8))); i = j; continue
            out.append("\\"); i += 1; continue
        out.append(s[i]); i += 1
    return "".join(out)


def _ind_echo_output(args):
    """纯字面 echo 参数输出文本（含 -n/-e/-E）。"""
    args = [str(x) for x in args]
    decode, newline = False, True
    while args and re.fullmatch(r"-[neE]+", args[0] or ""):
        opt = args.pop(0)
        if "n" in opt[1:]: newline = False
        if "e" in opt[1:]: decode = True
    text = " ".join(args)
    if decode: text = _ind_decode_backslash_escapes(text)
    return text + ("\n" if newline else "")


def _ind_printf_output(parts):
    """纯字面 printf 参数输出文本：覆盖基本转义、%s/%b/%% 和格式串重复；不认识的格式按原文。"""
    parts = [str(x) for x in parts]
    if not parts: return None
    fmt = _ind_decode_backslash_escapes(parts[0])
    args = parts[1:]
    out, pos = [], 0

    def one_pass():
        nonlocal pos
        piece, conversions, i = [], 0, 0
        while i < len(fmt):
            if fmt[i] != "%": piece.append(fmt[i]); i += 1; continue
            if i + 1 < len(fmt) and fmt[i + 1] == "%": piece.append("%"); i += 2; continue
            j = i + 1
            while j < len(fmt) and fmt[j] in "-+ #0": j += 1
            while j < len(fmt) and fmt[j].isdigit(): j += 1
            if j < len(fmt) and fmt[j] == ".":
                j += 1
                while j < len(fmt) and fmt[j].isdigit(): j += 1
            if j >= len(fmt) or fmt[j] not in "bcdiouxXsq":
                piece.append(fmt[i]); i += 1; continue
            conv = fmt[j]; i = j + 1; conversions += 1
            val = args[pos] if pos < len(args) else ""
            if pos < len(args): pos += 1
            if conv == "b": val = _ind_decode_backslash_escapes(val)
            elif conv == "q": val = shlex.quote(val)
            piece.append(val)
        return "".join(piece), conversions

    while True:
        piece, conversions = one_pass()
        out.append(piece)
        if not conversions or pos >= len(args): break
    return "".join(out)


def _ind_xargs_literal_inputs(group, seg_idx):
    """尝试静态还原 xargs 的输入载荷列表；还原不了（文件/重定向/cat/find/命令替换等）返回 None 表示不透明。
    同段有 <<< 字面 here-string 就用它；否则上游紧邻段是纯字面 echo/printf 时按行还原输出。"""
    if seg_idx < 0 or seg_idx >= len(group): return None
    seg = group[seg_idx]
    seg_words = [str(x) for x in _ind_seg_words(seg)]
    for w in seg_words:   # -a/--arg-file 从文件读输入，不透明
        if w in ("-a", "--arg-file") or w.startswith("--arg-file=") or re.match(r"^-[^-]*a", w):
            return None
    for kind, val in seg:   # 同段输入重定向（<、<<、<<-、<>、<&）不透明
        if kind == "o" and val in ("<", "<<", "<<-", "<>", "<&"): return None
    for i, tok in enumerate(seg):
        if tok == ("o", "<<<"):
            if i + 1 < len(seg) and seg[i + 1][0] == "w":
                w = str(seg[i + 1][1] or "")
                if "$" not in w and "`" not in w and "__YBCMDSUB__" not in w: return [w]
            return None
    if seg_idx > 0:
        up = [str(x) for x in _ind_seg_words(group[seg_idx - 1])]
        if not up: return None
        cmd = os.path.basename(up[0] or "")
        if cmd not in ("echo", "printf"): return None
        args = up[1:]
        if any("$" in a or "`" in a or "__YBCMDSUB__" in a for a in args): return None
        out = _ind_echo_output(args) if cmd == "echo" else _ind_printf_output(args)
        if out is None: return None
        lines = out.split("\n")
        while lines and lines[-1] == "": lines.pop()
        return lines
    return None


def _ind_expand_script_with_lit(script, pos, rep, lit):
    """把 shell -c 脚本里的 rep 替换成 lit，并把 xargs 传给 $0/$1/$@ 的位置参数代入脚本。"""
    s = str(script or "")
    if rep: s = s.replace(rep, lit)
    pos2 = [str(p).replace(rep, lit) if rep else str(p) for p in pos]
    if pos2 and re.search(r"\$(?:[0-9]+|[@*]|\{[0-9]+\}|\{[@*]\})", s):
        def repl(m):
            key = m.group(0)
            if key in ("$@", "$*", "${@}", "${*}"): return " ".join(pos2)
            num = key[1:]
            if num.startswith("{") and num.endswith("}"): num = num[1:-1]
            if num.isdigit():
                idx = int(num)
                return pos2[idx] if idx < len(pos2) else ""
            return key
        s = re.sub(r"\$(?:[0-9]+|[@*]|\{[0-9]+\}|\{[@*]\})", repl, s)
    return s


def _ind_expanded_hits(expanded, protected, depth):
    """展开后的脚本/代码是否命中受保护目标，或自身含动态命令头/壳函数/内联解释器等间接执行。"""
    s = str(expanded or "")
    if _ind_mentions(protected, s) or _ind_mentions(protected, shell_probe_text(s)): return True
    if depth > 8: return True
    try:
        if _ind_scan_indirect(s, protected, depth + 1, "all", None, xargs_only=False): return True
    except (ValueError, RecursionError):
        return True
    return False


def _ind_xargs_opaque_script_hits(script, rep, protected):
    """输入不透明时按脚本内每段子命令的命令头判：命令头含替换串/展开、提到受保护目标、或嵌套壳/解释器带替换串都拦；
    全是固定无害工具（echo/wc/grep 等）且没提受保护目标则放行。"""
    s = str(script or "")
    if _ind_mentions(protected, s) or _ind_mentions(protected, shell_probe_text(s)): return True
    try:
        toks, _subs = _ind_scan(s)
    except (ValueError, RecursionError):
        return True
    for group in _ind_pipelines(toks):
        for seg in group:
            words = _ind_seg_words(seg)
            if not words: continue
            argv = _ind_strip(words)
            if not argv: continue
            head = str(argv[0] or "")
            if (rep and rep in head) or any(mark in head for mark in ("$", "`", "__YBCMDSUB__")):
                return True
            base = os.path.basename(head)
            if (base in _IND_XARGS_SHELLS or _INL_INTERP.match(base)) and rep and any(rep in str(w) for w in argv):
                return True
    return False


def _ind_interp_code(base, args):
    """解释器是否执行内联代码：返回 (kind, code, rest)。
    kind="inline" 带内联代码（code 是代码，rest 是脚本参数）；kind="stdin" 从标准输入读代码；None 是脚本文件/模块。"""
    args = [str(a or "") for a in args]
    if base.startswith("python"):
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--": return ("stdin", "", args[i + 1:]) if i + 1 >= len(args) else (None, "", [])
            if a == "-": return ("stdin", "", args[i + 1:])
            if a in ("-m", "--module") or a.startswith("-m"): return (None, "", [])
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                if letters[0] in "WXQ":
                    i += 1 if len(letters) > 1 else 2; continue
                for k, ch in enumerate(letters):
                    if ch == "c":
                        tail = letters[k + 1:]
                        if tail: return ("inline", tail, args[i + 1:])
                        if i + 1 < len(args): return ("inline", args[i + 1], args[i + 2:])
                        return ("inline", "", [])
                    if ch == "m": return (None, "", [])
                i += 1; continue
            return (None, "", [])
        return ("stdin", "", args)
    if base in ("node", "perl", "ruby"):
        val_short = {"node": ("r", "C"), "perl": ("I", "M", "m", "F"), "ruby": ("I", "r", "C", "F", "T")}[base]
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--": return ("stdin", "", args[i + 1:]) if i + 1 >= len(args) else (None, "", [])
            if a == "-": return ("stdin", "", args[i + 1:])
            if a.startswith("--"):
                if a in ("--eval", "--print"):
                    return ("inline", args[i + 1], args[i + 2:]) if i + 1 < len(args) else ("inline", "", [])
                if a.startswith("--eval="): return ("inline", a.split("=", 1)[1], args[i + 1:])
                if a.startswith("--print="): return ("inline", a.split("=", 1)[1], args[i + 1:])
                i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                consumed = False
                for k, ch in enumerate(letters):
                    if ch in ("e", "E"):
                        tail = letters[k + 1:]
                        if tail: return ("inline", tail, args[i + 1:])
                        if i + 1 < len(args): return ("inline", args[i + 1], args[i + 2:])
                        return ("inline", "", [])
                    if ch in val_short:
                        i += 2 if len(letters) == 1 else 1
                        consumed = True; break
                if consumed: continue
                i += 1; continue
            return (None, "", [])
        return ("stdin", "", args)
    if base == "php":
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--": return ("stdin", "", args[i + 1:]) if i + 1 >= len(args) else (None, "", [])
            if a == "-": return ("stdin", "", args[i + 1:])
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                if a.startswith("-r"):
                    tail = a[2:]
                    if tail: return ("inline", tail, args[i + 1:])
                    if i + 1 < len(args): return ("inline", args[i + 1], args[i + 2:])
                    return ("inline", "", [])
                if a in ("-c", "-d", "-z"): i += 2; continue
                if a.startswith(("-c", "-d", "-z")): i += 1; continue
                if a.startswith("-f") or a == "-l": return (None, "", [])
                i += 1; continue
            return (None, "", [])
        return ("stdin", "", args)
    return (None, "", [])


_INL_EXEC_RE = re.compile(r"\b(?:system|popen|subprocess|exec\w*|spawn\w*|eval|child_process|backticks?|qx)\b|`", re.I)


def _ind_xargs_expanded_cmd_hits(words, protected, depth):
    """Case A：xargs 直接命令头含替换串，按静态载荷展开后的命令是否命中受保护目标或壳/解释器间接执行。"""
    w = _ind_strip(words)
    if not w: return False
    head = str(w[0] or "")
    base = os.path.basename(head)
    if base in _IND_XARGS_SHELLS:
        if base in ("source", "."): return True
        sp = _ind_script_parts(w)
        if sp is None: return True
        script, _pos = sp
        return _ind_expanded_hits(script, protected, depth)
    if _INL_INTERP.match(base):
        kind, code, _rest = _ind_interp_code(base, [str(x) for x in w[1:]])
        if kind is None: return False
        if kind == "stdin": return True
        return _ind_expanded_hits(code, protected, depth)
    return _ind_xargs_head_protected(w, head, str(words[0] or ""), protected)


def _ind_xargs_hits(group, protected, env=None, depth=0):
    """命令里执行 xargs（管道下游，或单段 xargs 带 <<< / < / -a/--arg-file 输入）按目标语义分层判定：
    A 动态命令头含替换串：静态字面载荷展开后判 protected/壳/解释器，不透明失败关闭；
    B 壳解释器：静态载荷展开脚本后再判，不透明按子命令头/受保护目标/嵌套解释器判，固定无害工具放行；
    B2 内联解释器 python*/node/perl/ruby/php：静态载荷展开内联代码后再判，不透明且带替换串看代码是否提 protected 或含执行特征；
    C 直接运行受保护工具一律命中；D 常规非壳非受保护工具放行。
    不再要求整条命令文本出现连续受保护词根，拆词根拼装也能判；重定向目标与 -a/--arg-file 的路径不当命令头。"""
    if depth > 8: return True
    env = dict(env or {})
    for seg_idx, seg in enumerate(group):   # 每一段都扫：group[0] 也可能是单段 xargs（<<< / < / -a 喂输入）
        words = _ind_seg_words(seg)
        _ind_apply_assignments(words, env)
        parts = _ind_xargs_parts(words, env=env)
        if parts is None: continue
        xargv, rep = parts
        if not xargv: continue   # 空按 echo，不拦
        xa = _ind_strip(xargv, env=env)
        if not xa: continue
        head, raw_head = str(xa[0] or ""), str(xargv[0] or "")
        if raw_head.startswith("-"): return True   # 选项没剥干净：失败关闭
        # 命令头仍是未能静态展开的变量/命令替换：失败关闭
        if any(mark and (mark in head or mark in raw_head) for mark in ("$", "`", "__YBCMDSUB__")):
            return True
        base = os.path.basename(head)
        # A. 命令头含替换串：有静态字面载荷按每个 lit 展开后判；不透明凡含替换串失败关闭
        if rep and (rep in head or rep in raw_head):
            lits = _ind_xargs_literal_inputs(group, seg_idx)
            if lits is None: return True
            for lit in lits:
                lit = str(lit)
                ex = [str(w).replace(rep, lit) for w in xargv]
                if _ind_xargs_expanded_cmd_hits(ex, protected, depth): return True
            continue
        # B. 壳解释器
        if base in _IND_XARGS_SHELLS:
            if base in ("source", "."): return True   # 没有 -c 脚本，直接把标准输入的词当脚本/文件
            sp = _ind_script_parts(xa)
            if sp is None:
                lits = _ind_xargs_literal_inputs(group, seg_idx)
                if lits is None: return True   # 从 stdin 读脚本且输入不透明：失败关闭
                script_text = "\n".join(str(x) for x in lits)
                if _ind_expanded_hits(script_text, protected, depth): return True
                continue
            script, pos = sp
            uses_pos = bool(re.search(r"\$(?:[0-9]+|[@*]|\{[0-9]+\}|\{[@*]\})", str(script or "")))
            rep_in_script = bool(rep) and rep in str(script or "")
            rep_in_pos = bool(rep) and any(rep in str(p) for p in pos)
            if not (rep_in_script or (rep_in_pos and uses_pos)):
                continue   # 带 -c 的静态脚本不涉及替换串，交上层照常递归检查
            lits = _ind_xargs_literal_inputs(group, seg_idx)
            if lits is not None:
                for lit in lits:
                    expanded = _ind_expand_script_with_lit(script, pos, rep, str(lit))
                    if _ind_expanded_hits(expanded, protected, depth): return True
                continue
            if _ind_xargs_opaque_script_hits(script, rep, protected): return True
            continue
        # B2. 内联解释器（python*/node/perl/ruby/php）
        if _INL_INTERP.match(base):
            kind, code, rest = _ind_interp_code(base, [str(x) for x in xa[1:]])
            if kind == "stdin":
                lits = _ind_xargs_literal_inputs(group, seg_idx)
                if lits is None: return True
                text = "\n".join(str(x) for x in lits)
                if _ind_expanded_hits(text, protected, depth): return True
                continue
            if kind == "inline":
                code = str(code or "")
                rep_in_code = bool(rep) and rep in code
                rep_in_rest = bool(rep) and any(rep in str(p) for p in rest)
                if not (rep_in_code or rep_in_rest): continue
                lits = _ind_xargs_literal_inputs(group, seg_idx)
                if lits is not None:
                    for lit in lits:
                        lit = str(lit)
                        expanded_code = code.replace(rep, lit) if rep else code
                        expanded_rest = [str(p).replace(rep, lit) if rep else str(p) for p in rest]
                        expanded = expanded_code + ((" " + " ".join(expanded_rest)) if expanded_rest else "")
                        if _ind_expanded_hits(expanded, protected, depth): return True
                    continue
                if rep_in_code:
                    if (_ind_mentions(protected, code) or _ind_mentions(protected, shell_probe_text(code))
                            or _INL_EXEC_RE.search(code)):
                        return True
                elif _ind_mentions(protected, code) or _INL_EXEC_RE.search(code):
                    return True
                continue
            continue
        # C. 直接运行受保护工具
        if _ind_xargs_head_protected(xargv, head, raw_head, protected):
            return True
        # D. 常规非壳非受保护工具：放行
    return False

def _ind_unresolved_head_fallback(argv, seg_words):
    """xargs_only 下命令头仍是未展开变量/命令替换时：后面带 -I/-i/--replace 或目标含壳/解释器/替换串就失败关闭。"""
    if not argv: return False
    head = str(argv[0] or "")
    if not any(mark in head for mark in ("$", "`", "__YBCMDSUB__")): return False
    words = [str(x) for x in seg_words]
    args = words[1:]
    for a in args:
        if a in ("-I", "-i", "--replace") or a.startswith("-I") or a.startswith("-i") or a.startswith("--replace"):
            return True
        b = os.path.basename(a)
        if b in _IND_XARGS_SHELLS or _INL_INTERP.match(b): return True
        if "{}" in a or "__YBCMDSUB__" in a: return True
    return False


def _ind_scan_indirect(text, protected, depth, mode="all", skip_pipes=None, xargs_only=False):
    if depth > 8: return True
    toks, subs = _ind_scan(decode_ansi_c_quotes(text))
    for inner in subs:
        if _ind_scan_indirect(inner, protected, depth + 1, mode, skip_pipes, xargs_only): return True
    if not xargs_only:
        if mode == "all" and _ind_has_function(toks): return True
        if mode in ("all", "proc") and _ind_proc_sub_shell(toks): return True
    env = {}
    for group in _ind_pipelines(toks):
        group_env = dict(env)
        for seg in group:
            words = _ind_seg_words(seg)
            _ind_apply_assignments(words, env)
            raw_argv = _ind_strip(words)
            argv = _ind_strip(words, env=env)
            if not xargs_only and mode in ("all", "head") and raw_argv and ("$" in raw_argv[0] or "`" in raw_argv[0]): return True
            if xargs_only and _ind_unresolved_head_fallback(argv, words): return True
            script = _ind_script(argv)
            if script is not None and _ind_scan_indirect(script, protected, depth + 1, mode, skip_pipes, xargs_only): return True
        if _ind_xargs_hits(group, protected, group_env, depth): return True
        if not xargs_only and mode == "all" and len(group) >= 2:
            upstream, segs = "", []
            for idx, seg in enumerate(group):
                if idx and _ind_reads_stdin_shell(_ind_strip(_ind_seg_words(seg))):
                    if skip_pipes is not None:
                        if not skip_pipes(segs): return True   # skip_pipes 只对能静态精确还原的纯字面量上游放行，由调用方按展开后的脚本再判；其余失败关闭
                    elif _ind_mentions(protected, upstream): return True
                upstream += " " + _ind_seg_text(seg)
                segs.append(_ind_seg_words(seg))
    return False


def indirect_shell(cmd, protected, mode="all", skip_pipes=None):
    """整条命令提到受保护工具名，且含受保护名称对应的间接执行结构时返回 True。
    mode="all" 判全部结构（变量命令头、shell 函数包装、管道喂给 shell、进程替换喂给 shell/source/.、xargs）；
    mode="head" 只判变量/命令替换命令头和 xargs；mode="proc" 只判进程替换喂给 shell/source/.（xargs 照判）。
    skip_pipes 是可选判断函数：收到管道上游各段的词列（list[list[str]]），返回 True 表示这段管道上游可由调用方精确展开后再判，不当间接执行一刀切；返回 False 照旧按间接执行拦下。
    protected 可以是正则/编译好的模式/判断函数；命令切不开（引号、替换没闭合）按命中处理（失败关闭）。"""
    text = decode_ansi_c_quotes(cmd)
    has_protected = _ind_mentions(protected, text)
    # 拆词根拼装的 xargs 目标在原文/归一文本里可能没有连续受保护词根；归一后认到 xargs 就只走 xargs 语义扫描
    has_xargs = bool(re.search(r"\bxargs\b", shell_probe_text(text)))
    if not has_protected and not has_xargs: return False
    try: return _ind_scan_indirect(text, protected, 0, mode, skip_pipes, xargs_only=not has_protected)
    except (ValueError, RecursionError): return True


# 内联代码解释器执行：解释器参数带 -c/-e/-E/-r 内联选项，或者从标准输入读代码（没有脚本文件参数、参数是 -）。
# 只认真正执行到解释器的命令位置，递归解包 shell -c、eval 和 env/sudo/xargs/busybox 等包装；普通命令参数里提到程序名只是文字。
_INL_INTERP = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|node|perl|ruby|php)$")
_INL_OPS = ("<<<", "<<-", "<<", "&>>", "&&", "||", "|&", "&>", "<>", ">&", "<&", ">>", ">|",
            ";", "\n", "|", "&", "(", ")", "{", "}", "<", ">")
_INL_REDIR = frozenset(("<<<", "<<-", "<<", "&>>", "&>", ">>", ">&", "<&", "<>", ">|", "<", ">"))


def _inl_tokenize(text):
    """带 heredoc 正文剥离的 shell 词法：返回 (词/操作符列表, 命令替换里的内层文字)。heredoc 正文不扫，否则正文里一行 python3 -c 会误当命令。"""
    s = str(text or "")
    toks, subs, buf = [], [], []
    started, pending, heredoc_wait = False, [], None
    i, n = 0, len(s)

    def flush():
        nonlocal buf, started, heredoc_wait
        if started or buf:
            word = "".join(buf)
            toks.append(("w", word))
            if heredoc_wait is not None:
                pending.append((word, heredoc_wait == "<<-"))
                heredoc_wait = None
        buf, started = [], False

    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 < n:
                if s[i + 1] == "\n": i += 2; continue
                buf.append(s[i + 1]); started = True; i += 2; continue
            i += 1; continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0: raise ValueError("unclosed quote")
            buf.append(s[i + 1:j]); started = True; i = j + 1; continue
        if c == "$" and i + 1 < n and s[i + 1] == "'":
            j = i + 2
            while j < n:
                if s[j] == "\\": j += 2; continue
                if s[j] == "'": break
                j += 1
            if j >= n: raise ValueError("unclosed quote")
            buf.append(s[i + 2:j]); started = True; i = j + 1; continue
        if c == '"':
            i += 1; started = True
            while i < n and s[i] != '"':
                if s[i] == "\\" and i + 1 < n:
                    nxt = s[i + 1]
                    if nxt == "\n": i += 2; continue
                    if nxt in '\\"$`': buf.append(nxt); i += 2; continue
                    buf.append("\\"); i += 1; continue
                if s[i] == "$" and i + 1 < n and s[i + 1] == "(":
                    if i + 2 < n and s[i + 2] == "(":
                        depth, j = 2, i + 3
                        while j < n and depth:
                            depth += s[j] == "("; depth -= s[j] == ")"; j += 1
                        if depth: raise ValueError("unclosed arithmetic")
                        buf.append(s[i:j]); i = j; continue
                    inner, j = _ind_read_paren(s, i + 2)
                    if inner is None: raise ValueError("unclosed substitution")
                    subs.append(inner); buf.append("__INLSUB__"); i = j; continue
                if s[i] == "`":
                    inner, j = _ind_read_tick(s, i + 1)
                    if inner is None: raise ValueError("unclosed backtick")
                    subs.append(inner); buf.append("__INLSUB__"); i = j; continue
                buf.append(s[i]); i += 1
            if i >= n: raise ValueError("unclosed quote")
            i += 1; continue
        if c == "`":
            inner, j = _ind_read_tick(s, i + 1)
            if inner is None: raise ValueError("unclosed backtick")
            subs.append(inner); buf.append("__INLSUB__"); started = True; i = j; continue
        if c == "$" and i + 1 < n and s[i + 1] == "(":
            if i + 2 < n and s[i + 2] == "(":
                depth, j = 2, i + 3
                while j < n and depth:
                    depth += s[j] == "("; depth -= s[j] == ")"; j += 1
                if depth: raise ValueError("unclosed arithmetic")
                buf.append(s[i:j]); started = True; i = j; continue
            inner, j = _ind_read_paren(s, i + 2)
            if inner is None: raise ValueError("unclosed substitution")
            subs.append(inner); buf.append("__INLSUB__"); started = True; i = j; continue
        if c == "#" and not started:
            j = s.find("\n", i + 1)
            if j < 0: i = n; continue
            i = j; continue
        if c in " \t\r": flush(); i += 1; continue
        if c == "\n":
            flush(); toks.append(("o", "\n")); i += 1
            if pending:
                for term, strip_tabs in pending:
                    while i < n:
                        j = s.find("\n", i)
                        end = n if j < 0 else j
                        line = s[i:end]
                        i = end + 1 if j >= 0 else n
                        if (line.lstrip("\t") if strip_tabs else line) == term: break
                pending.clear()
            continue
        op = next((x for x in _INL_OPS if s.startswith(x, i)), None)
        if op:
            if op in _INL_REDIR and buf and all(ch.isdigit() for ch in "".join(buf)): buf, started = [], False
            flush(); toks.append(("o", op))
            if op in ("<<", "<<-"): heredoc_wait = op
            i += len(op); continue
        buf.append(c); started = True; i += 1
    flush()
    return toks, subs


def _inl_shell_c(words):
    """shell -c 后面的脚本文本；不是 -c 返回 None。"""
    i = 1
    while i < len(words):
        x = str(words[i] or "")
        if x == "--": return str(words[i + 1]) if i + 1 < len(words) else None
        if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if x.startswith("-") and not x.startswith("--") and "c" in x[1:]:
            k = i + 1 + (1 if i + 1 < len(words) and words[i + 1] == "--" else 0)
            return str(words[k]) if k < len(words) else None
        if x.startswith("-") or x.startswith("+"): i += 1; continue
        return None
    return None


def _inl_interp_inline(base, args):
    """解释器调用是不是内联代码：带内联选项，或没有脚本文件参数（含参数 - / 从标准输入读代码）。"""
    if base.startswith("python"):
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if a == "--": return False
            if a == "-": return True
            if a in ("-m", "--module") or a.startswith("-m"): return False
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                if letters[0] in "WXQ":
                    i += 1 if len(letters) > 1 else 2; continue
                for ch in letters:
                    if ch == "c": return True
                    if ch == "m": return False
                i += 1; continue
            return False
        return True
    if base in ("node", "perl", "ruby"):
        val_short = {"node": ("r", "C"), "perl": ("I", "M", "m", "F"), "ruby": ("I", "r", "C", "F", "T")}[base]
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if a == "--": return i + 1 >= len(args)
            if a == "-": return True
            if a.startswith("--"):
                if a in ("--eval", "--print") or a.startswith("--eval=") or a.startswith("--print="): return True
                i += 1; continue
            if a.startswith("-") and len(a) > 1:
                letters = a[1:]
                consumed = False
                for ch in letters:
                    if ch in ("e", "E"): return True
                    if ch in val_short:
                        if len(letters) == 1: i += 2
                        else: i += 1
                        consumed = True; break
                if consumed: continue
                i += 1; continue
            return False
        return True
    if base == "php":
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if a == "--": return i + 1 >= len(args)
            if a == "-": return True
            if a.startswith("--"): i += 1; continue
            if a.startswith("-") and len(a) > 1:
                if a.startswith("-r"): return True
                if a in ("-c", "-d", "-z"): i += 2; continue
                if a.startswith(("-c", "-d", "-z")): i += 1; continue
                if a.startswith("-f") or a == "-f" or a == "-l": return False
                i += 1; continue
            return False
        return True
    return False


def _inl_scan(text, depth=0):
    if depth > 8: return False
    try:
        toks, subs = _inl_tokenize(decode_ansi_c_quotes(text))
    except (ValueError, RecursionError):
        return True   # 切不开按内联处理（调用方只在提到受保护程序名时用）
    for inner in subs:
        if _inl_scan(inner, depth + 1): return True
    segments, words, skip = [], [], False
    for kind, val in toks:
        if kind == "o":
            if val in _INL_REDIR:
                skip = True
            else:
                if words: segments.append(words)
                words, skip = [], False
            continue
        if skip:
            skip = False; continue
        words.append(val)
    if words: segments.append(words)
    for words in segments:
        w = list(words)
        for _ in range(8):
            if not w: break
            w = _ind_strip(w)
            if not w: break
            if len(w) == 1 and " " in str(w[0]):
                try: parts = shlex.split(str(w[0]))
                except ValueError: return True
                if parts: w = parts; continue
            base = os.path.basename(str(w[0] or ""))
            if base in SHELL_NAMES:
                script = _inl_shell_c(w)
                if script is not None and _inl_scan(script, depth + 1): return True
                break
            if base == "eval":
                script = " ".join(str(x) for x in w[1:])
                if script and _inl_scan(script, depth + 1): return True
                break
            if _INL_INTERP.match(base):
                if _inl_interp_inline(base, [str(x) for x in w[1:]]): return True
                break
            break
    return False


def inline_code_execution(cmd):
    """整条命令里有没有真正执行内联代码的解释器（python/node/perl/ruby/php 带 -c/-e/-E/-r 或从标准输入读代码）。
    递归解包 shell -c、eval、env/sudo/xargs/busybox 等包装；普通命令参数里提到解释器不算。heredoc 正文先按语法剥掉再判。"""
    return _inl_scan(cmd, 0)


# 参数里的一个词：单引号串（里面可以换行）、双引号串，或不加引号的普通词。不加引号的词第一个字符不能是 #，后面可以带：任务编号写成 短名#N，
# bash 里词中间的 # 不是注释，词首的才是（跟 hooks/scope_guard.py 的通道命令同一个写法）
_CTRL_WORD = r"""(?:'[^']*'|"[^"$`\\]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#](?:[^\s'"$`\\;&|<>(){}*?\[\]!]|#)*)"""
# 一条通道命令的命令行：cd … && 可省；行末可以带一个 heredoc（<< 或 <<-，结束标记是不加引号或整体引号包住的一个词）
_CTRL_HEAD = re.compile(r"(?:cd[ \t]+(" + _CTRL_WORD + r")[ \t]*&&[ \t]*)?python3[ \t]+(" + _CTRL_WORD + r")[ \t]+(\S+)((?:[ \t]+" + _CTRL_WORD + r")*)"
                        r"(?:[ \t]*<<(-?)[ \t]*(['\"]?)(\w+)\6[ \t]*)?")


def _ctrl_line(line, ops, base, tasks_py):
    """一行是不是本实例 tasks.py 的一条通道命令。是就返回 (heredoc 的结束标记或 "", 是不是 <<-, 结束标记加没加引号, 这行之后 shell 所在的目录)，不是返回 None。"""
    m = _CTRL_HEAD.fullmatch(line)
    if not m or m.group(3) not in ops: return None
    unq = lambda w: w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w
    if m.group(1): base = os.path.join(base, os.path.expanduser(unq(m.group(1))))   # cd 之后的相对路径按新目录算
    p = os.path.expanduser(unq(m.group(2)))
    if os.path.basename(p) != "tasks.py" or os.path.realpath(os.path.join(base, p)) != os.path.realpath(tasks_py): return None
    return m.group(7) or "", bool(m.group(5)), m.group(6) or "", base


def control_cmd(ops, cmd, base, tasks_py):
    """cmd 是不是只由本实例 tasks.py 的通道命令组成（ops 是放行的子命令）：每条可以带前面的 cd … &&，cd 之后的相对路径按 base 算；
    参数都是普通单词（词首不是 #）或不含 $ ` \\ 的引号串，词之间只有空格和制表符，不许接别的命令、管道、替换、重定向。只有一条时引号串里可以换行。
    标准输入用 heredoc 交的也算（<<EOF、<<'EOF'、<<"EOF"、<<-）：结束标记之前是交给服务的正文，不是命令，也不是在读路径，里面的文字不判；
    结束标记得独占一行（只有 <<- 能在前面带制表符），后面要么没了、要么还是通道命令，别的都不算。结束标记没加引号时 bash 会展开正文里的 $ 和反引号
    （$(cat 私密路径) 是真读）：这种正文里一出现 $ 或反引号就不算通道命令，整条照旧按路径规则判。
    哪些 heredoc 的正文能当文字（上面这几条，加上“正文不是交给拿标准输入当程序跑的命令”）由 cut_heredocs 一份判：切得开的，切完只剩命令行，逐行认通道命令；
    切不开的，原文逐行认，带 heredoc 操作符的行不算。
    hooks/private_guard.py 放行、失败回执的服务注（tasks_run.private_denied）分清是谁拦的，两边共用这一份。tasks_py 是本实例 tasks.py 的路径。"""
    text = (cmd or "").strip()
    if "tasks.py" not in text: return False   # 通道命令一定带本实例 tasks.py 字面
    whole = _CTRL_HEAD.fullmatch(text) if text else None
    if whole and not whole.group(7): return _ctrl_line(text, ops, base, tasks_py) is not None   # 不带 heredoc 的一条：引号串里的换行是参数内容
    head, bodies = cut_heredocs(text)
    lines, i, n = head.split("\n"), 0, 0
    while i < len(lines):
        if not lines[i].strip(): i += 1; continue
        r = _ctrl_line(lines[i].strip() if bodies else lines[i], ops, base, tasks_py)   # 切过的行里 <<结束标记 换成了一个空格
        if r is None: return False   # 引号切不开、接了别的命令、重定向：都不算
        (term, dash, quoted, base), n, i = r, n + 1, i + 1
        if bodies:   # 正文已经切掉：命令行上不该再留 heredoc 操作符，留着的（认不出的写法）不算
            if term: return False
            continue
        if not term: continue
        body = []
        while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != term: body.append(lines[i]); i += 1
        if i == len(lines): return False   # 没有结束标记：不认
        i += 1
        if not quoted and any(c in l for l in body for c in "$`"): return False
    return n > 0


def _rx_hit(p, text):
    try: return bool(re.search(p, text))
    except re.error: return True   # 配置里的正则写错了：钩子见什么都拦，照拦下的算


WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")   # 写入类工具（别家的写入进护栏前都归一成这几个名字）
PATH_KEYS = ("file_path", "path", "notebook_path")


def workflow_skill_roots(cfg, inst):
    """实例和各项目配置的工作流 skill 根（写保护用）：相对路径按实例目录解释；内置/特殊名字不产生文件根。
    projects.json 在却读不了或形状不对时抛 ValueError，调用方按写保护失败关闭处理。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    vals = []
    team = cfg.get("team")
    if isinstance(team, dict): vals.append(team.get("workflow"))
    pj = os.path.join(str(inst or ""), "state", "projects.json")
    if inst and os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as f: projects = json.load(f)
        except Exception as e:
            raise ValueError("projects.json is unreadable") from e
        if not isinstance(projects, dict): raise ValueError("projects.json is not an object")
        for row in projects.values():
            if isinstance(row, dict): vals.append(row.get("workflow"))
    specials = _i18n().tr(cfg_lang(cfg), "scope.workflow_specials").split("|")
    out = []
    for v in vals:
        try: wf = workflow_text(v)
        except ShapeError as e: raise ValueError(str(e)) from e
        if not wf or wf in specials: continue
        w = os.path.expanduser(wf)
        if not os.path.isabs(w): w = os.path.join(str(inst), w)
        w = os.path.normpath(w)
        out.append(os.path.dirname(w) if w.endswith(".md") else w)
    return out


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
    """实例根下即使落在工作区里也绝不能当工作区放行的受保护路径：hooks/、state/、logs/、config.json、claude-settings.json、.env* 等。"""
    for name in ("hooks", "state", "logs", "project-secrets", "releases", "current"):
        d = os.path.join(ri, name)
        if p == d or p.startswith(d + os.sep): return True
    for name in ("config.json", "claude-settings.json"):
        if p == os.path.join(ri, name): return True
    b = os.path.basename(p)
    if b == ".env" or b.startswith(".env."): return True
    return _chat_ws_protected(ri, p)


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


def _py_static_value(node, home, cwd, local):
    import ast
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        v = node.value
        if v == "~": v = home
        elif v.startswith("~/"): v = os.path.join(home, v[2:].lstrip("/"))
        return v
    if isinstance(node, ast.JoinedStr):
        parts = []
        for x in node.values:
            if isinstance(x, ast.FormattedValue):
                v = _py_static_value(x.value, home, cwd, local)
                if v is None: return None
                parts.append(v)
            elif isinstance(x, ast.Constant) and isinstance(x.value, str): parts.append(x.value)
            else: return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        a = _py_static_value(node.left, home, cwd, local)
        b = _py_static_value(node.right, home, cwd, local)
        if a is None or b is None: return None
        return os.path.join(a, b) if isinstance(node.op, ast.Div) else a + b
    if isinstance(node, ast.Subscript):
        if isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name) and node.value.value.id == "os" and node.value.attr == "environ":
            key = _py_static_value(node.slice, home, cwd, local)
            if key == "HOME": return home
        return None
    if isinstance(node, ast.Call):
        f = node.func
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
        owner = getattr(f, "value", None)
        if name == "expanduser" and node.args:
            v = _py_static_value(node.args[0], home, cwd, local)
            if v is None and owner is not None: v = _py_static_value(owner, home, cwd, local)
            if v is None: return None
            if v == "~": return home
            if v.startswith("~/"): return os.path.join(home, v[2:].lstrip("/"))
            return v
        if name in ("Path", "PurePath") and node.args:
            return _py_static_value(node.args[0], home, cwd, local)
        if name == "home" and isinstance(owner, ast.Name) and owner.id == "Path":
            return home
        if name.endswith("home") and isinstance(owner, ast.Attribute) and owner.attr == "home":
            return home
        if name == "join" and node.args:
            vals = [_py_static_value(x, home, cwd, local) for x in node.args]
            if any(v is None for v in vals): return None
            return os.path.join(*vals)
        if name in ("str", "fspath") and node.args:
            return _py_static_value(node.args[0], home, cwd, local)
    return None


def _py_write_targets(code, cwd, home):
    """python -c 代码里会写/删/改的路径（字符串能静态定出来的）。语法不对抛 ValueError，调用方按拦下处理。"""
    import ast
    try: tree = ast.parse(str(code or ""))
    except (SyntaxError, ValueError) as e: raise ValueError("python -c code is not parseable") from e
    local = [cwd]
    out = []

    def resolve(v):
        if v is None: return None
        if not os.path.isabs(v):
            for base in local: out.append(real_or_literal(os.path.join(base, v)))
        else: out.append(real_or_literal(v))

    class V(ast.NodeVisitor):
        def visit_Call(self, node):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            owner = getattr(f, "value", None)
            args = [x for x in node.args]
            if name == "chdir" and args:
                v = _py_static_value(args[0], home, cwd, local)
                if v is not None:
                    local[:] = [real_or_literal(v if os.path.isabs(v) else os.path.join(local[0], v))]
            elif name == "open" and args:
                mode = _py_static_value(args[1], home, cwd, local) if len(args) > 1 else "r"
                if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
                    resolve(_py_static_value(args[0], home, cwd, local))
            elif name in _PY_WRITE_ATTRS and owner is not None and _py_static_value(owner, home, cwd, local) is not None:
                resolve(_py_static_value(owner, home, cwd, local))
            elif name in _PY_WRITE_FUNCS and args:
                resolve(_py_static_value(args[0], home, cwd, local))
            elif name in ("rename", "replace", "move") and len(args) >= 2:
                resolve(_py_static_value(args[0], home, cwd, local))
                resolve(_py_static_value(args[1], home, cwd, local))
            elif name in ("symlink", "link") and len(args) >= 2:
                resolve(_py_static_value(args[1], home, cwd, local))
            elif name in ("copy", "copy2", "copyfile", "copyfileobj") and len(args) >= 2:
                resolve(_py_static_value(args[1], home, cwd, local))
            self.generic_visit(node)

    V().visit(tree)
    return out


def _shell_tokens_for_writes(text):
    """写目标扫描用的 shell 词法：引号/转义按 POSIX 规则去掉，重定向连同前置数字合成一个词（>|、&>>、&>、2>、2>& 等），
    操作符和重定向分隔成词；引号没闭合或反斜杠没收尾抛 ValueError。"""
    s = str(text or "").replace("\r\n", "\n")
    toks, cur, started, i, n = [], [], False, 0, len(s)

    def flush():
        nonlocal cur, started
        if started:
            toks.append("".join(cur)); cur, started = [], False

    def quoted(q):
        nonlocal i
        i += 1
        while i < n:
            c = s[i]
            if c == q: i += 1; return
            if q == '"' and c == "\\" and i + 1 < n:
                nx = s[i + 1]
                if nx in '\\"$`': cur.append(nx); i += 2; continue
                if nx == "\n": i += 2; continue
                cur.append(c); i += 1; continue
            cur.append(c); i += 1
        raise ValueError("unclosed quote")

    OPS = ("&>>", "&>", ";;", "&&", "||", "|&", "<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<", "|", ";", "&", "(", ")")
    while i < n:
        c = s[i]
        if c in " \t\r": flush(); i += 1; continue
        if c == "\n": flush(); toks.append(";"); i += 1; continue
        if not started and c.isdigit():
            j = i
            while j < n and s[j].isdigit(): j += 1
            if j < n and s[j] in "<>":
                op = next((o for o in OPS if o[0] in "<>" and s.startswith(o, j)), "")
                if op:
                    toks.append(s[i:j] + op); i = j + len(op); continue
        if c in ";|&<>()":
            flush()
            op = next((o for o in OPS if s.startswith(o, i)), "")
            if not op: raise ValueError("unknown shell operator")
            toks.append(op); i += len(op); continue
        if c in ("'", '"'):
            started = True; quoted(c); continue
        if c == "\\":
            if i + 1 >= n: raise ValueError("dangling backslash")
            if s[i + 1] == "\n": i += 2; continue
            cur.append(s[i + 1]); started = True; i += 2; continue
        cur.append(c); started = True; i += 1
    flush()
    return toks


_NON_SHELL_C = frozenset(("git", "gh", "wecom-cli", "lark-cli", "grep", "egrep", "fgrep", "rg", "sed", "awk",
                          "gawk", "mawk", "jq", "perl", "ruby", "node", "php", "ssh", "scp", "rsync", "curl", "wget",
                          "tar", "zip", "unzip", "find", "xargs", "make", "cmake", "date", "sort", "cut", "tr", "wc",
                          "diff", "patch", "nix", "column", "pr"))


def _shell_c_script_arg(args):
    """shell 的词列（不含 shell 自己）里 -c 后面的脚本文本；没有 -c 返回 None。短选项可连写（-lc、-xc）。"""
    i = 0
    while i < len(args):
        a = str(args[i] or "")
        if a == "--": return str(args[i + 1]) if i + 1 < len(args) else None
        if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"): i += 2; continue
        if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
            k = i + 1 + (1 if i + 1 < len(args) and args[i + 1] == "--" else 0)
            return str(args[k]) if k < len(args) else None
        if a.startswith("-") or a.startswith("+"): i += 1; continue
        return None
    return None


def _strip_simple_wrappers(words):
    """剥掉前导赋值和会照原参数起后面命令的外壳（env -S 除外，那需要按脚本重解析）。"""
    w = [str(x) for x in words]
    for _ in range(10):
        while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]): w.pop(0)
        if not w: return w
        base = os.path.basename(w[0])
        if base == "sudo":
            rest, takes, i = w[1:], ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-r", "--role",
                                     "-t", "--type", "-U", "--other-user", "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot"), 0
            while i < len(rest) and rest[i].startswith("-") and rest[i] != "--":
                opt = rest[i]; i += 1
                if opt in takes and i < len(rest): i += 1
            if i < len(rest) and rest[i] == "--": i += 1
            w = rest[i:]; continue
        if base == "env":
            rest, i = w[1:], 0
            while i < len(rest):
                a = rest[i]
                if a == "--": i += 1; break
                if a.startswith("-"):
                    opt = a; i += 1
                    if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-a", "--argv0") and i < len(rest): i += 1
                    continue
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", a): i += 1; continue
                break
            w = rest[i:]; continue
        if base == "timeout":
            rest, i = w[1:], 0
            while i < len(rest) and rest[i].startswith("-"):
                opt = rest[i]; i += 1
                if opt in ("-k", "-s", "--kill-after", "--signal") and i < len(rest): i += 1
            if i < len(rest): i += 1
            w = rest[i:]; continue
        if base == "nice":
            rest, i = w[1:], 0
            while i < len(rest) and rest[i].startswith("-"):
                opt = rest[i]; i += 1
                if opt in ("-n", "--adjustment") and i < len(rest): i += 1
            w = rest[i:]; continue
        if base in ("time", "command", "exec", "nohup", "setsid", "stdbuf"):
            rest, i = w[1:], 0
            if base == "exec":
                while i < len(rest) and rest[i].startswith("-"):
                    opt = rest[i]; i += 1
                    if opt == "-a" and i < len(rest): i += 1
            elif base == "stdbuf":
                while i < len(rest) and rest[i].startswith("-"):
                    opt = rest[i]; i += 1
                    if opt in ("-i", "-o", "-e", "--input", "--output", "--error") and i < len(rest): i += 1
            elif base == "time":
                while i < len(rest) and rest[i].startswith("-"):
                    opt = rest[i]; i += 1
                    if opt in ("-f", "--format", "-o", "--output") and i < len(rest): i += 1
            else:
                while i < len(rest) and rest[i].startswith("-") and rest[i] != "--": i += 1
                if i < len(rest) and rest[i] == "--": i += 1
            w = rest[i:]; continue
        if base == "busybox":
            w = w[1:]; continue
        break
    return w


def _literal_producer_text(words):
    """管道前面 echo/printf 打出来的文字；别的命令的输出算不出来，返回空串。"""
    w = [str(x or "") for x in (words or [])]
    k = 0
    while k < len(w) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[k]): k += 1
    w = w[k:]
    if not w: return ""
    base, args = os.path.basename(w[0]), w[1:]
    if base == "echo":
        while args and re.fullmatch(r"-[neE]+", args[0]): args = args[1:]
        return " ".join(args)
    if base == "printf":
        if args and args[0] == "--": args = args[1:]
        return " ".join(args).replace("\\n", "\n")
    return ""


def _heredoc_rows(text):
    """扫出 text 里每个 heredoc 的行位置和正文：[(行下标, 操作符起, 操作符止, 那一行, 正文, 加没加引号, 结束标记行, 是不是 <<-)]。"""
    lines = str(text or "").split("\n")
    rows, i = [], 0
    while i < len(lines):
        line = lines[i]
        ms = list(_HEREDOC.finditer(line)) if "<<" in line else []
        if not ms:
            i += 1; continue
        at, progressed = i + 1, False
        for m in ms:
            dash = line[m.start():m.end()].startswith("<<-")
            term = m.group(2)
            j = at
            while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != term: j += 1
            if j >= len(lines): return rows
            rows.append((i, m.start(), m.end(), line, "\n".join(lines[at:j]), bool(m.group(1)), j, dash))
            at, progressed = j + 1, True
        i = at if progressed else i + 1
    return rows


def _write_tokens_segments(toks):
    """把写目标词法切出的词按分隔符/管道切成段（丢掉重定向标记本身，保留目标作为参数之外的东西）。"""
    SEP = (";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}")
    REDIR = re.compile(r"^(?:\d+)?(&>>|&>|>>|>\||<>|>&|<<<|<<-|<<|<&|>|<)$")
    segs, cur, i = [], [], 0
    while i < len(toks):
        t = toks[i]
        if t in SEP:
            if cur: segs.append(cur); cur = []
            i += 1; continue
        if REDIR.match(t):
            i += 2 if i + 1 < len(toks) and toks[i + 1] not in SEP else 1
            continue
        cur.append(t); i += 1
    if cur: segs.append(cur)
    return segs


def shell_write_targets(cmd, cwd, home=None, _depth=0):
    """Bash 命令文字里写到/删到/改到的文件目标（绝对真实路径列表，去重）。
    认重定向 > >> >| &> &>>、tee、cp/mv/ln/install、rm/chmod/chown/truncate/touch/mkdir/sed -i/perl -i、dd of=、python -c 的写入调用，
    支持前置变量赋值、env -S、timeout 等包装、cd 跟踪、引号与 $HOME/${HOME}/~ 展开；shell 集合含 ash/mksh/fish 等（wfpath.SHELL_NAMES），
    支持 bash <<<、echo ... | bash/sh/ash、bash/python3 - <<'EOF'（正文按内部程序再判）；未知 shell 带 -c 按脚本保守解包。
    切不开抛 ValueError（调用方按拦下处理）。"""
    if _depth > 16: raise ValueError("shell wrappers are nested too deeply")
    home = real_or_literal(home or os.path.expanduser("~"))
    raw = str(cmd or "")
    cwd0 = cwd or os.getcwd()
    extra = []

    # 正文是脚本的 heredoc（交给 shell/python 标准输入）：正文按内部程序再判，并从普通命令文字里拿掉，免得正文里的标点拆坏后面的词法
    lines = raw.split("\n")
    drop = set()
    for li, ms, me, head, body, quoted, term_li, dash in _heredoc_rows(raw):
        pre_segs = _write_tokens_segments(_shell_tokens_for_writes(head[:ms]) if head[:ms].strip() else [])
        owner = _strip_simple_wrappers(pre_segs[-1]) if pre_segs else []
        post_segs = _write_tokens_segments(_shell_tokens_for_writes(head[me:]) if head[me:].strip() else []) if "|" in head[me:] else []

        def script_targets(words):
            ww = _strip_simple_wrappers(words)
            if not ww: return None
            base, args = os.path.basename(ww[0]), [str(x) for x in ww[1:]]
            if re.fullmatch(r"python[\d.]*", base):
                if any(a in ("-c", "-m") or a.startswith("-c") or a.startswith("-m") for a in args): return None
                if any(not a.startswith("-") and a != "-" for a in args): return None
                return _py_write_targets(body, cwd0, home)
            if base in SHELL_NAMES:
                if _shell_c_script_arg(args) is not None: return None
                if any(not a.startswith("-") and a != "-" for a in args): return None
                return shell_write_targets(body, cwd0, home, _depth + 1)
            return None

        got = script_targets(owner)
        if got is None:
            for seg in post_segs:
                got = script_targets(seg)
                if got is not None: break
        if got is not None:
            extra.extend(got)
            lines[li] = lines[li][:ms] + " " + lines[li][me:]
            drop.update(range(li + 1, term_li + 1))
    clean = "\n".join(x for i, x in enumerate(lines) if i not in drop) if drop else raw

    text = cut_heredocs(clean)[0]
    toks = _shell_tokens_for_writes(text)
    segs, words, redirs, heres, pending = [], [], [], [], ""
    i, n = 0, len(toks)
    SEP = (";", "&&", "||", "|", "|&", "&", "(", ")", "{", "}")
    REDIR = re.compile(r"^(?:\d+)?(&>>|&>|>>|>\||<>|>&|<<<|<<-|<<|<&|>|<)$")

    def flush():
        nonlocal words, redirs, heres, pending
        if words or redirs or heres:
            segs.append((pending, words, redirs, heres))
        words, redirs, heres = [], [], []

    while i < n:
        t = toks[i]
        if t in SEP:
            flush(); pending = t; i += 1; continue
        m = REDIR.match(t)
        if m:
            op = m.group(1)
            i += 1
            if i >= n or toks[i] in SEP: continue
            target = toks[i]
            if op == "<<<": heres.append(target); i += 1; continue
            if op in ("<", "<<", "<<-"): i += 1; continue
            if op in ("<&", ">&") and (target.isdigit() or target == "-"): i += 1; continue
            if op in (">", ">>", ">|", "&>", "&>>", "<>", ">&"):
                redirs.append(target); i += 1; continue
            i += 1; continue
        words.append(t); i += 1
    flush()

    vars_, cwd_ = {"HOME": home}, cwd0
    out, seen = [], set()
    for p in extra:
        if p and p not in seen: seen.add(p); out.append(p)
    real_cache = {}

    def expand(raw, local_vars, base):
        s = str(raw or "")
        s = s.replace("${HOME}", home).replace("$HOME", home)
        def sub_var(m):
            k = m.group(1) or m.group(2)
            if k in local_vars: return str(local_vars[k])
            return m.group(0)
        s = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", sub_var, s)
        if s == "~": s = home
        elif s.startswith("~/"): s = os.path.join(home, s[2:].lstrip("/"))
        if not os.path.isabs(s): s = os.path.join(base, s)
        key = os.path.normpath(s)
        got = real_cache.get(key)
        if got is None:
            got = real_or_literal(key)
            if len(real_cache) < 4096: real_cache[key] = got
        return got

    def add(raw, local_vars, base=None):
        if raw is None: return
        raw = str(raw)
        if not raw or raw.startswith("-") and raw != "-": return
        p = expand(raw, local_vars, cwd_ if base is None else base)
        if p and p not in seen:
            seen.add(p); out.append(p)

    def flagged(args, value_opts):
        """(位置参数列表, 是否结束了选项)。"""
        vals, end = [], False
        i = 0
        while i < len(args):
            a = str(args[i] or "")
            if not end and a == "--": end = True; i += 1; continue
            if not end and a in value_opts:
                i += 2; continue
            if not end and a.startswith("--") and "=" in a: i += 1; continue
            if not end and a.startswith("-") and a != "-": i += 1; continue
            vals.append(a); i += 1
        return vals

    prev_words = []
    assign_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
    for sep_before, words0, redirs0, heres0 in segs:
        cur_prev, prev_words = prev_words, words0
        w = [str(x) for x in words0]
        k = 0
        while k < len(w) and assign_re.match(w[k]): k += 1
        if k == len(w):
            # 纯赋值段：直接记进 vars_，不复制已有变量表（长命令避免 O(n²)）
            for idx in range(k):
                name, val = w[idx].split("=", 1)
                vars_[name] = expand(val, vars_, cwd_) if val else ""
            for r in redirs0: add(r, vars_)
            continue
        local_vars = dict(vars_)
        for idx in range(k):
            name, val = w[idx].split("=", 1)
            local_vars[name] = expand(val, local_vars, cwd_) if val else ""
        w = w[k:]
        # 剥包装命令
        while w:
            base = os.path.basename(str(w[0]))
            if base == "env":
                rest = w[1:]
                split = None
                j = 0
                while j < len(rest):
                    a = str(rest[j] or "")
                    if a == "--": j += 1; break
                    if a in ("-S", "--split-string"):
                        split = str(rest[j + 1]) if j + 1 < len(rest) else ""
                        j += 2; continue
                    if a.startswith("--split-string="):
                        split = a.split("=", 1)[1]; j += 1; continue
                    if a.startswith("-S") and len(a) > 2:
                        split = a[2:]; j += 1; continue
                    if a.startswith("-"):
                        opt = a; j += 1
                        if opt in ("-u", "--unset", "-C", "--chdir", "-a", "--argv0") and j < len(rest): j += 1
                        continue
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", a): j += 1; continue
                    break
                if split is not None:
                    for p in shell_write_targets(split, cwd_, home, _depth + 1):
                        if p not in seen: seen.add(p); out.append(p)
                w = rest[j:]
                while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]):
                    name, val = w.pop(0).split("=", 1)
                    local_vars[name] = expand(val, local_vars, cwd_)
                continue
            if base in ("command", "exec", "nohup", "time", "setsid", "sudo"):
                w = w[1:]
                while w and w[0].startswith("-"):
                    opt = w.pop(0)
                    if base == "sudo" and opt in ("-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
                                                  "-C", "--close-from", "-r", "--role", "-t", "--type", "-U", "--other-user",
                                                  "-T", "--command-timeout", "-D", "--chdir", "-R", "--chroot") and w: w.pop(0)
                if base == "sudo" and w and w[0] == "--": w = w[1:]
                while w and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]):
                    name, val = w.pop(0).split("=", 1)
                    local_vars[name] = expand(val, local_vars, cwd_)
                continue
            if base == "timeout":
                rest = w[1:]
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-k", "-s", "--kill-after", "--signal") and rest: rest.pop(0)
                if rest: rest.pop(0)
                w = rest; continue
            if base == "nice":
                rest = w[1:]
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-n", "--adjustment") and rest: rest.pop(0)
                w = rest; continue
            if base == "stdbuf":
                rest = w[1:]
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-i", "-o", "-e", "--input", "--output", "--error") and rest: rest.pop(0)
                w = rest; continue
            if base == "busybox":
                w = w[1:]; continue
            if base == "xargs":
                rest = w[1:]
                takes = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter", "--eof", "--replace",
                         "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var")
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in takes and rest: rest.pop(0)
                w = rest; continue
            break
        # 重定向目标
        for r in redirs0: add(r, local_vars)
        if not w: continue
        cmd = os.path.basename(w[0])
        args = w[1:]
        if cmd == "find":
            if "-delete" in args:
                k = 0
                while k < len(args) and args[k] in ("-H", "-L", "-P"): k += 1
                roots = []
                while k < len(args):
                    x = str(args[k] or "")
                    if x in ("!", "(", ")", ",") or x.startswith("-"): break
                    roots.append(x); k += 1
                for r in roots or ["."]: add(r, local_vars)
            continue
        if cmd == "cd":
            target = next((a for a in args if not a.startswith("-")), None)
            if target:
                cwd_ = expand(target, local_vars, cwd_)
            continue
        if cmd in SHELL_NAMES:
            script = _shell_c_script_arg(args)
            if script is not None:
                for p in shell_write_targets(script, cwd_, home, _depth + 1):
                    if p not in seen: seen.add(p); out.append(p)
                continue
            scripts = list(heres0)
            if sep_before == "|":
                t = _literal_producer_text(cur_prev)
                if t: scripts.append(t)
            for sc in scripts:
                for p in shell_write_targets(sc, cwd_, home, _depth + 1):
                    if p not in seen: seen.add(p); out.append(p)
            continue
        if cmd == "eval" and args:
            for p in shell_write_targets(" ".join(args), cwd_, home, _depth + 1):
                if p not in seen: seen.add(p); out.append(p)
            continue
        if cmd == "tee":
            for a in flagged(args, ("--output-error", "-p", "--pread")):
                add(a, local_vars)
            continue
        if cmd in ("cp", "install"):
            tdir = []
            for j, a in enumerate(args):
                if a in ("-t", "--target-directory") and j + 1 < len(args): tdir.append(args[j + 1])
                elif a.startswith("--target-directory="): tdir.append(a.split("=", 1)[1])
            for d in tdir: add(d, local_vars)
            pos = flagged(args, ("-S", "--suffix", "-t", "--target-directory", "-m", "-o", "-g", "--mode", "--owner", "--group"))
            if pos: add(pos[-1], local_vars)
            continue
        if cmd in ("mv", "ln"):
            tdir = []
            for j, a in enumerate(args):
                if a in ("-t", "--target-directory") and j + 1 < len(args): tdir.append(args[j + 1])
                elif a.startswith("--target-directory="): tdir.append(a.split("=", 1)[1])
            for d in tdir: add(d, local_vars)
            pos = flagged(args, ("-S", "--suffix", "-t", "--target-directory", "-n", "-v"))
            if cmd == "mv":
                for a in pos: add(a, local_vars)
            elif pos: add(pos[-1], local_vars)
            continue
        if cmd == "dd":
            for a in args:
                if str(a).startswith("of="): add(str(a)[3:], local_vars)
            continue
        if cmd in ("sed", "perl"):
            inplace = False
            script_given = False
            skip_next = False
            pos = []
            for j, a in enumerate(args):
                a = str(a)
                if skip_next: skip_next = False; continue
                if a in ("-e", "--expression", "-f", "--file"):
                    script_given = script_given or a in ("-e", "--expression"); skip_next = True; continue
                if a.startswith("-") and not a.startswith("--") and "i" in a[1:]: inplace = True; continue
                if a == "--in-place" or a.startswith("--in-place="): inplace = True; continue
                if a.startswith("--"): continue
                if a.startswith("-"): continue
                pos.append(a)
            if inplace:
                if cmd == "sed" and not script_given and pos: pos = pos[1:]
                for a in pos: add(a, local_vars)
            continue
        if cmd in ("rm", "rmdir", "unlink", "shred", "truncate", "chmod", "chown", "chgrp", "touch", "mkdir"):
            vals = flagged(args, ("-n", "-s", "--size", "-m", "--mode", "-o", "--owner", "-g", "--group", "-d", "--date", "-r", "--reference"))
            if cmd in ("chmod", "chown", "chgrp") and vals: vals = vals[1:]
            for a in vals: add(a, local_vars)
            continue
        if re.fullmatch(r"python[\d.]*", cmd):
            has_code = False
            for j, a in enumerate(args):
                code = None
                if a == "-c" and j + 1 < len(args): code = args[j + 1]
                elif a.startswith("-c") and len(a) > 2: code = a[2:]
                if code is not None:
                    has_code = True
                    for p in _py_write_targets(code, cwd_, home):
                        if p not in seen: seen.add(p); out.append(p)
                    break
            if not has_code:
                scripts = list(heres0)
                if sep_before == "|":
                    t = _literal_producer_text(cur_prev)
                    if t: scripts.append(t)
                reads_stdin = "-" in args or not any(not x.startswith("-") for x in args)
                if reads_stdin:
                    for sc in scripts:
                        for p in _py_write_targets(sc, cwd_, home):
                            if p not in seen: seen.add(p); out.append(p)
            continue
        # 未知 shell 带 -c：按脚本保守解包（常见命令自己的 -c 另有含义，不按 shell 认）
        if cmd not in _NON_SHELL_C:
            script = _shell_c_script_arg(args)
            if script is not None:
                for p in shell_write_targets(script, cwd_, home, _depth + 1):
                    if p not in seen: seen.add(p); out.append(p)
    return out

_SHELL_BREAK = (";", "&&", "||", "|", "|&", "&", "(", ")")


def _claude_project_write_redacted(cmd, home):
    """Bash 里写到 ~/.claude/projects 下文件（rm/chmod/truncate/touch/mkdir/重定向写等）是写会话记录，不是读它：
    只把这条命令里属于写目标、又落在 ~/.claude/projects 的词换成中性记号，读命令、源文件和文字里提到的路径原样留着。
    只认 shlex 能拆开的普通写法；拆不开、看不懂的一律原样返回，照旧按文字拦。"""
    text = str(cmd or "")
    if not text or ".claude" not in text: return text
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|<>()")
        lex.whitespace_split = True; lex.commenters = ""
        toks = list(lex)
    except ValueError:
        return text
    root = os.path.normpath(os.path.join(os.path.expanduser(home), ".claude", "projects"))

    def is_proj(tok):
        s = str(tok or "").replace("${HOME}", home).replace("$HOME", home)
        if s == "~": s = home
        elif s.startswith("~/"): s = os.path.join(home, s[2:])
        if not os.path.isabs(s): return False
        s = os.path.normpath(s)
        return s == root or s.startswith(root + os.sep)

    def is_redir(tok):
        return bool(tok) and ">" in tok and all(c in "<>&" for c in tok) or bool(tok) and tok in ("<", ">", ">>", "<<", "<>", "<<<")

    segs, cur = [], []
    for t in toks:
        if t in _SHELL_BREAK:
            if cur: segs.append(cur); cur = []
        else:
            cur.append(t)
    if cur: segs.append(cur)
    changed = False
    out = []
    for seg in segs:
        redir_targets, ops = set(), set()
        for i, t in enumerate(seg):
            if is_redir(t):
                ops.add(i)
                if i + 1 < len(seg) and ">" in t and t != "<>": redir_targets.add(i + 1)
        words = [i for i in range(len(seg)) if i not in ops and i not in redir_targets]
        cmdword = seg[words[0]] if words else ""
        base = os.path.basename(cmdword)
        args = [i for i in words[1:]]
        targets = set(redir_targets)
        plain = {"rm", "rmdir", "unlink", "shred", "truncate", "chmod", "chown", "chgrp", "touch", "mkdir"}
        if base in plain:
            targets.update(i for i in args if not str(seg[i]).startswith("-"))
        elif base == "tee":
            targets.update(i for i in args if not str(seg[i]).startswith("-"))
        elif base in ("sed", "perl"):
            inplace = any((str(seg[i]) in ("--in-place", "--in-place=") or (str(seg[i]).startswith("--in-place=")) or
                           (str(seg[i]).startswith("-") and not str(seg[i]).startswith("--") and "i" in str(seg[i])[1:]))
                          for i in args)
            if inplace: targets.update(i for i in args if not str(seg[i]).startswith("-"))
        elif base in ("cp", "install", "mv", "ln"):
            positional = [i for i in args if not str(seg[i]).startswith("-")]
            if positional: targets.add(positional[-1])
        for i in targets:
            if is_proj(seg[i]): seg[i] = "<claude-projects-write>"; changed = True
        out.extend(seg)
    return " ".join(out) if changed else text


def private_hit(tool, ti, cfg, inst, home, scope_read=(), hook=None):
    """隐私钩子按路径规则的判定：hooks/private_guard.py 拦工具调用、失败回执的服务注（tasks_run.private_denied）分清是谁拦的，两边共用这一份判法
    （各写一套时服务这边漏过“搜索根目录正好写在命令末尾”，就把它误报成权限范围拦的）。返回：
    ("path", "") 入参里写到私密路径；("root", 那条搜索根目录) 对搜索根目录整个翻、整个搜；("rewrite", 改写后的命令) rg/grep 搜根目录，改成跳过私密目录后放行；
    ("", "") 不拦。cfg 是 config 的 private 段；inst 是实例目录（钩子取 FCB_CONFIG 的目录，不解析软链）；scope_read 是范围-读明确列的路径（真实路径，换成记号再比）。
    写入类工具（WRITE_TOOLS）只按写到哪判：正文（content、old_string 这些）是文字，里面写到私密路径不是在读它（成员写探测笔记时提到路径的字面量，以前被当成读拦了）；
    Bash 的命令行按文字判，行末 heredoc 的正文先剥掉（cut_heredocs，一份判法）：正文是交给程序的话，里面写到私密路径不是在读它；改写搜索命令时正文原样留着。"""
    X = lambda p: home + p[1:] if p.startswith("~") else p
    original = ti.get("command")   # Bash 的原命令：改写 rg/grep 时从它改，heredoc 的正文不丢
    if hook and tool not in WRITE_TOOLS:
        ti = dict(ti)
        base = str((hook or {}).get("cwd") or os.getcwd())
        for k in PATH_KEYS:
            v = ti.get(k)
            if not isinstance(v, str) or not v: continue
            x = os.path.expanduser(v)
            x = x if os.path.isabs(x) else os.path.join(base, x)
            if claude_output_path(x, hook, home): ti[k] = "<claude-output>"
        if tool == "Bash" and isinstance(original, str): ti["command"] = claude_output_shell_redacted(original, hook, home)
    raw = ti.get("command")
    if tool == "Bash" and isinstance(raw, str):
        head = cut_heredocs(raw)[0]
        ti = dict(ti, command=_claude_project_write_redacted(head, home))
    text = " ".join(str(v) for k, v in ti.items() if isinstance(v, (str, int)) and (tool not in WRITE_TOOLS or k in PATH_KEYS))
    for k in PATH_KEYS:   # 名字看不出来的软链接，落点也要看
        if isinstance(ti.get(k), str) and ti[k]: text += " " + os.path.realpath(os.path.expanduser(ti[k]))
    text = text.replace("${HOME}", home).replace("$HOME", home)
    text = re.sub(r"(?<![\w/])~(?=/|\s|$)", home, text)
    for r in scope_read: text = re.sub(re.escape(r) + r"(?=/|\s|$|['\"])", "<in-scope>", text)
    for pat in list(cfg.get("paths") or []) + ([os.path.join(inst, d) for d in ("state", "logs", "inbox/private")] if inst else []):
        p = X(pat)
        if p in text or _rx_hit(p, text): return "path", ""
    roots = cfg.get("search_roots") or []
    if tool == "Bash":
        cmd, new = str(ti.get("command") or ""), original if isinstance(original, str) else ""
        for sr in roots:
            root = X(sr["root"]).rstrip("/")
            whole = r"(" + re.escape(root) + r"|" + re.escape(sr["root"].rstrip("/")) + r")/?(?=[\s'\";&|)]|$)"
            cd_root = re.search(r"\bcd\s+(" + re.escape(root) + r"|" + re.escape(sr["root"].rstrip("/")) + r")/?(\s|&|;|$)", cmd)
            if not (re.search(whole, text) or cd_root): continue
            if re.search(r"\b(ag|ack|find|fd|tree|ls\s+-\w*R|cat\s+\*|xargs)\b", cmd): return "root", sr
            rg_ex = " ".join("--glob '!" + g + "'" for g in sr.get("exclude", []))
            new = re.sub(r"\brg(\s)", lambda m: "rg " + rg_ex + m.group(1), new)
            new = re.sub(r"\b(e?grep)(\s)", lambda m: m.group(1) + " " + " ".join(("--exclude-dir=" + g[:-3].split("/")[-1]) if g.endswith("/**") else ("--exclude='" + g.split("/")[-1] + "'") for g in sr.get("exclude", [])) + m.group(2), new)
        return ("rewrite", new) if new != cmd and new != raw else ("", "")
    if tool in ("Grep", "Glob"):
        path = X(str(ti.get("path", ""))).rstrip("/")
        for sr in roots:
            if path and path == X(sr["root"]).rstrip("/"): return "root", sr
    return "", ""


POST_ID = re.compile(r"(?<![A-Za-z0-9_])(?:(?:ou|om)_(?=[A-Za-z0-9_]*[0-9])[A-Za-z0-9_]{4,}|on_(?=[A-Za-z]*[0-9])[A-Za-z0-9]{16,})")   # 飞书用户 ID 的样子：都带数字；on_init、on_message 这类函数名不是，on_ 还要够长。边界只看英文字母数字：\b、\w 把汉字也算进去，“负责人是ou_x已处理”就认不出
POST_GROUP_ID = re.compile(r"(?<![A-Za-z0-9_])oc_[A-Za-z0-9_]{4,}")   # 飞书群 ID 的样子
# 点开头的目录里算私人路径的：凭据目录（CREDENTIAL_HOME_NAMES）里的具体文件，和带着项目路径的 ~/.claude/projects/。光说 ~/.ssh、~/.claude/settings.json 不算
POST_DOT_PRIVATE = r"(?i:claude/(?:projects/|\.credentials)|config/(?:gh|gcloud)/|(?:" + "|".join(re.escape(n[1:]) for n in CREDENTIAL_HOME_NAMES if not n.startswith((".claude", ".config"))) + r")/[A-Za-z0-9_.\-])"
POST_PATH_NEXT = r"(?![\s`'\"、，。；：）)<*…|]|$)"   # 家目录后面得真有名字：光写“以 ~/、/home/ 开头”是在讲规则，~/<仓库> 是示例
POST_DEMO_USER = r"(?!(?:demo|example|user|username)(?![A-Za-z0-9_.\-]))"   # /home/demo、/Users/username 是示例用户名
POST_HOME_USER = POST_DEMO_USER + r"(?:[\w.\-]+/(?!home/|Users/)|[A-Za-z0-9_\-]*(?:\.[A-Za-z0-9_\-]+)*)"   # /home/别人/x、/home/别人：用户名也算在家目录那一段里，换的时候一起换掉；句末的点不吃
POST_MAX_HITS = 20   # 一条规矩、一个名字在一篇文字里最多报几处


def post_private_hits(text, cfg, names, home=None, cap=POST_MAX_HITS):
    """发往公开仓库的文字里的私人信息，逐处给出 (类别, 起始下标, 结束下标, 机器码)，没有就不产出；类别按实例语言出，机器码固定
    （feishu_id、group_id、path、owner、person、group），程序里比较、当键只用机器码。
    hooks/git_guard.py（往公开仓库提 issue、发评论、建合并请求、写接口）和 tasks_finish.create_mr（tasks.py mr 建合并请求）共用这一份判法和词表：
    成员平时走的是后一条，各写一套时一边拦、一边放。
    判定的先后固定：飞书 ID、群 ID、私人路径（~ 和家目录、/home、/Users、/root 开头的路径，前面紧挨着英文字母、数字、_、<、>、.、- 的不算，紧挨汉字的算，
    ~/.claude、~/.local 这类点开头的目录每台机器都有，不算；凭据目录里的具体文件（~/.ssh/id_rsa）和 ~/.claude/projects/（目录名是项目路径）算；
    <家目录>/x 这类示例写法照旧放），再是名字——主人真名（实例配置的 owner_name）、同事真名、群名（名字文件的 people、groups：不到两个字的不算，
    “主人”“同事”“主控”这类通称不算）。每条规矩、每个名字把命中处按文字先后各报出来，最多 cap 处（缺省 POST_MAX_HITS）；只要一处的取第一处（git_guard 只报类别，不回显原话）。
    类别按实例语言出。cfg 是实例配置，names 是实例 state/private-names.json 读出来的对象，home 是家目录（缺省取当前用户的）；
    文件不在、读不了、坏了由调用方自己定（钩子按没跑成拦下，不当“没有”）。"""
    homes = [h for h in (home or os.path.expanduser("~"), "/home", "/Users", "/root") if h and os.path.isabs(h) and h != "/"]
    def found(text, pat):
        for k, m in enumerate(re.finditer(pat, text)):
            if cap and k == cap: return
            yield m.start(), m.end()
    for code, kind, pat in (("feishu_id", T('飞书 ID'), POST_ID), ("group_id", T('群 ID'), POST_GROUP_ID),
                            ("path", T('私人路径'), r"(?<![A-Za-z0-9_<>.\-])~/(?!\.(?!" + POST_DOT_PRIVATE + r")[A-Za-z])" + POST_PATH_NEXT + r"|(?<![A-Za-z0-9_<>.\-])(?:" + "|".join(re.escape(h) + "/" + POST_PATH_NEXT + (POST_HOME_USER if h in ("/home", "/Users") else "") for h in homes) + r")")):
        for at, end in found(text, pat): yield kind, at, end, code
    generic = {T('主人'), T('同事'), T('主控')}
    for code, kind, rows in (("owner", T('主人真名'), [cfg.get("owner_name")]), ("person", T('同事真名'), names.get("people") or []), ("group", T('群名'), names.get("groups") or [])):
        for n in rows:
            n = str(n or "").strip()
            if len(n) < 2 or n in generic: continue
            for at, end in found(text, r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])" if n.isascii() else re.escape(n)): yield kind, at, end, code


def post_private_clean(text, cfg, names, home=None):
    """把一篇文字里的私人信息按类别换成通用写法，返回换好的文字：主人真名→主人，同事真名→同事，群名→一个群，飞书 ID、群 ID→<ID>，
    私人路径的家目录部分（~、/home/x 这一段）→<家目录>，后面的相对路径留着。
    服务替成员自动建合并请求时用（tasks_finish.create_mr 的 auto）：标题和正文是服务从总结里拿来的，成员没机会改，命中不该变成“没建成”。
    替换和判定是同一份规则：换哪里全按 post_private_hits 给的起止位置，这里不另写正则；每一处都换（不受 POST_MAX_HITS 限制）。
    几处套在一起（名字里有名字）时并成一处，按起得最早、最长的那个换：“沈六七”里套着“六七”，换成一个词，不拼成两个。换完还命不命中由调用方再扫一遍定。"""
    spans = []
    for _kind, at, end, code in sorted(post_private_hits(text, cfg, names, home, cap=None), key=lambda h: (h[1], -h[2])):
        if spans and at < spans[-1][1]: spans[-1][1] = max(spans[-1][1], end)
        else: spans.append([at, end, code])
    out, pos = [], 0
    for at, end, code in spans: out += [text[pos:at], post_generic(code) + ("/" if code == "path" else "")]; pos = end
    return "".join(out) + text[pos:]


def post_generic(code):
    """某一类私人信息（post_private_hits 的机器码）换上去的通用写法，按实例语言出：给合并请求的标题、正文里的人看。"""
    if code == "owner": return T('主人')
    if code == "person": return T('同事')
    if code == "group": return T('一个群')
    if code == "path": return T('<家目录>')
    return "<ID>"


# ---- 推往公开仓库的提交说明（hooks/git/fcb-githook 的 pre-push 在 ref 层扫；沙箱里看不到名字文件，请服务扫：tasks_finish.push_scan_wire）----
PUSH_MSG_MARK = "[push-msg-guard]"   # pre-push 因提交说明拦下时 stderr 的第一行：服务代推（tasks.agent_publish）认它，把整句原因带回执
MSG_SCAN_CAP = 2000   # 一次推送最多扫多少个新提交的说明（最靠近分支头的那些）；超了只扫这些，钩子在 stderr 里说明
MSG_HITS_MAX = 20   # 拦下的话里最多列几处


def commit_msg_hits(msg, cfg, names, home=None):
    """一个提交说明里的私人信息：[(行号, 类别, 机器码)]，按行号排，行号按原说明算（第一行是标题，末尾的署名行也在内）。
    整段说明都交给 post_private_hits，跟合并请求正文同一个判法，不另外剥代码块、行内代码、网址：说明公开出去，代码块里的真名一样看得见。
    提交的作者、提交人不扫：那是用户自己的 git 身份。"""
    return sorted(set((msg.count("\n", 0, at) + 1, kind, code) for kind, at, _end, code in post_private_hits(msg or "", cfg, names, home, cap=None)), key=lambda h: h[0])


def commit_msg_why(rows, tip, base, limit=MSG_HITS_MAX, vis=""):
    """往公开仓库的推送被提交说明拦下时的话：哪个提交（短号）、第几行、哪一类、怎么改，命中的原话不回显。
    rows 是 [(短号, 行号, 类别)]（按提交从新到旧），tip 是这次推的分支头的短号，base 是改说明时 rebase 的起点（根提交就是 --root）。
    改法都不开编辑器（智能体用不了编辑器）：只有分支头要改就是 git commit --amend；有更早的要改，就把 rebase 的待办表编辑器换成 sed（把那几个提交的 pick 换成 edit），
    每停在一处就 amend 再 continue，命令照抄能跑。vis 是 "unknown" 时附一句：这个仓库的可见性没查到，按公开算的。
    命中的提交还没推上去，改完说明照常推，不用强推。"""
    shown = rows[:limit]
    listed = [T('提交 {0} 第 {1} 行：{2}', s, n, k) for s, n, k in shown]
    shas = list(dict.fromkeys(s for s, _n, _k in shown))
    if shas == [tip]: how = T('怎么改（不开编辑器，只改提交说明，不动文件）：\ngit commit --amend -F <新的说明文件>\n（只改标题可以写 -m "新标题"；要改的就是分支头 {0}，不用 rebase。）', tip)
    else:
        sed = " ".join("-e 's/^pick {0}/edit {0}/'".format(s) for s in shas[::-1])   # 从旧到新，分支头排在最后
        how = T('怎么改（不开编辑器，只改提交说明，不动文件）：\nGIT_SEQUENCE_EDITOR="sed -i {1}" git rebase -i {2}\n每停在一个要改的提交上：git commit --amend -F <那个提交的新说明文件>，再 git rebase --continue，直到 rebase 结束（分支头 {0} 停在最后）。', tip, sed, base)
    return (T('提交说明扫描：这次要推往公开仓库的提交，说明里带了实例的私人信息，没有推，分支和远端都没动：') + "\n"
            + "\n".join("- " + x for x in listed) + (T('\n（只列前 {0} 处，改完再推会接着报）', limit) if len(rows) > limit else "") + "\n"
            + how + T('主人写“主人”，同事写“同事”，群写“一个群”，ID 和私人路径不要带（代码块、行内代码、网址里也一样）。改完照常 git push，命中的提交还没推上去，不用强推。')
            + (T('\n这个仓库的可见性没查到（缓存里没有或者过期，现查 gh repo view 也没答上来），按公开仓库算。仓库确实是私有的话不用改说明，稍后再推；还拦请主人看一下 gh 的登录。') if vis == "unknown" else ""))


def commit_msg_capped(cap):
    """这次推送的新提交超过上限：只扫了最靠近分支头的那些，说明一句，推送照常。"""
    return T('提交说明扫描：这次推送的新提交超过 {0} 个，只扫了最靠近分支头的 {0} 个提交的说明，更早的没扫。', cap)


def commit_msg_failed(err):
    """钩子扫提交说明时自己出错了：跟密钥扫描一个做法，拦下这次推送、说清，不静默放过。"""
    return T('提交说明扫描没跑成（{0}），已拦下这次推送。修好扫描再推，不能靠评审放行。', err)


def commit_msg_service_silent(why):
    """沙箱里请服务扫提交说明，服务没回话或报错：按没推成拦下，不落到“看不见＝没有”上。"""
    return T('提交说明扫描：沙箱里看不到实例的同事、群名字文件，请服务扫这次要推的提交说明时服务没回话（{0}），没法确认里面没有私人信息，已拦下这次推送。稍后重推；还这样请主人看服务日志。', why)


def commit_msg_service_partial(limit, need):
    """这次要扫的提交说明装不进发件箱（一段最多 64KB，最多 32 段，上限不放宽）：扫不全就不推。"""
    return T('提交说明扫描：这次要推的提交说明太长，服务没法一段一段扫（最多 {0} 段，现在要 {1} 段），已拦下这次推送。请主人先看一眼说明里没有私人信息，再替这个分支推。', limit, need)


def commit_msg_names_unreadable(err):
    """服务替沙箱扫时名字文件读不了：不当“没有名字”，照拦。"""
    return T('提交说明扫描：实例的同事、群名字文件（state/private-names.json）读不了（{0}），没法确认这次要推的提交说明里没有私人信息，已拦下这次推送。请主人看一下这个文件。', err)
