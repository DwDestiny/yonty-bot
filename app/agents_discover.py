"""本机 CLI 探测、登录解析、版本记录与模型清单缓存（门面 app/agents.py 的部件）。
Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。
"""
import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util
__all__ = ('RecordBroken', 'live_bin', '_pinned', '_bad_display_char', '_clean', '_tail', 'valid_model_id', 'safe_display', '_spawn_why', '_cannot_start_why', '_blocked_words', '_blocked_cfg', '_inst_config', 'blocked_harnesses', 'is_blocked_harness', '_pkg_dir_hit', '_blocked_entry', '_blocked_profile', '_cli_meta', '_cli', '_run_failed', '_norm_key', '_json_login', '_first_json', '_text_login', 'auth_verdict', 'auth_probe', '_parse_tab_models', '_parse_devin_models', '_cat_path', '_load_fsio', '_file_key', '_file_json', '_Entries', '_cat_load', '_cat_save', '_deps_path', '_deps_rows', '_deps_bin', '_deps_install', '_program', 'bg_track', 'bg_start', 'background_threads', 'join_background', '_entry_rows', '_probe_now', 'probe_thread_start', '_catalog_entry', '_model_token', '_effort_token', '_valid_effort', 'implicit_model_effort')
__const__ = ('VERSIONS', '_LIVE', 'MODEL_ID_RE', 'MD_LINK_RE', 'CLI_CAP', 'LOGIN_BOOL_KEYS', 'LOGIN_STATE_WORDS', 'LOGIN_NONE_WORDS', 'LOGIN_OUT_WORDS', 'CACHE_S', 'PROBE_TIMEOUT', '_CAT_LOCK', 'fsio', '_FILE_MEMO', '_PROBE_GATE', '_PROBE_THREADS', '_BG_LOCK', '_BG_THREADS', '_IMPLICIT_MODEL_CACHE', '_IMPLICIT_MODEL_TTL')

VERSIONS = os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "state", "agents-versions.json")   # 各家的版本记录，agent_updates.py 经 fsio 写（原子换上去）

_LIVE = {}   # 读过的那一份：VERSIONS 的 (inode, 修改时间, 大小) -> 各家在用的独立目录版程序 {家: 真实路径}。文件换了一次才重读

class RecordBroken(RuntimeError):
    """agents-versions.json 在、读不出来（不是 JSON、不是一个对象、读的时候出错）。不吞成“没换过”：吞了任务就按 PATH 里那一版开工，钉进任务记录的也不是在用的那一版。
    抛出这一种，任务 runner 按失败收尾（tasks_run.run），不留在 running。"""

def live_bin(name):
    """这家在用的独立目录版程序（VERSIONS 里这家记的 live.bin）：以盘上的为准，每次都核对文件换没换——任务 runner 是另一个进程，看不到服务进程的内存，换版后新开的任务读盘就拿到新版。
    没换过、那一份程序已经不在了返回空串（照原来的查法）。记录文件坏了抛 RecordBroken，不吞成“没换过”。"""
    if not os.path.exists(ag.VERSIONS): return ""
    st = os.stat(ag.VERSIONS)
    key = (st.st_ino, st.st_mtime_ns, st.st_size)
    if ag._LIVE.get("key") != key:
        try:
            with open(ag.VERSIONS, encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError) as e:
            ag._LIVE.clear(); raise ag.RecordBroken(f"{ag.VERSIONS}: {type(e).__name__}: {e}"[:300]) from e
        if not isinstance(d, dict): ag._LIVE.clear(); raise ag.RecordBroken(f"{ag.VERSIONS}: not an object"[:300])
        ag._LIVE.clear(); ag._LIVE["key"] = key
        ag._LIVE["bins"] = {n: os.path.realpath(x["live"]["bin"]) for n, x in (d.get("agents") or {}).items() if isinstance(x, dict) and isinstance(x.get("live"), dict) and isinstance(x["live"].get("bin"), str) and x["live"]["bin"]}
    b = ag._LIVE["bins"].get(name) or ""
    return b if b and os.path.exists(b) else ""

def _pinned(adapter):
    """任务开工时记下的那一份程序（任务记录的 prog，get 放进适配器的 pinned）：更新闭环换了版本，这个任务后面每一轮还用它。没记过、换了智能体、文件已经不在了，返回空串（照现在的查法）。"""
    p = getattr(adapter, "pinned", "")
    return p if p and os.path.exists(p) else ""

def _bad_display_char(c):
    """显示文本里不能留的字符：控制字符、双向控制字符和零宽字符。"""
    o = ord(c)
    return not (c == "\t" or (o >= 32 and not 127 <= o < 160)) or 0x202A <= o <= 0x202E or 0x2066 <= o <= 0x2069 or o in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF)

def _clean(s, line_cap=200):
    """回给 IM 之前的清洗：去掉控制字符（留换行和制表）、双向控制字符和零宽字符，过长的行截断。模型清单和错误输出都是外部程序的原文，不能不洗。"""
    out = []
    for line in (s or "").splitlines():
        line = "".join(c for c in line if not ag._bad_display_char(c))
        out.append(line if len(line) <= line_cap else line[:line_cap] + "…")
    return "\n".join(out)

def _tail(s, n=300):
    s = ag._clean((s or "").strip())
    return s[-n:]

MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,160}$")

MD_LINK_RE = re.compile(r"\[([^\]\n]{0,100})\]\([^)\n]{0,300}\)")

def valid_model_id(x):
    """模型标识只接受命令行参数里安全的一小串字符；别的行整个丢弃。"""
    return bool(isinstance(x, str) and ag.MODEL_ID_RE.fullmatch(x))

def safe_display(x, cap=80):
    """外部程序给的显示名进 IM 前洗净：去掉尖括号标签、@、markdown 链接和反引号，压成一行并限长。"""
    s = ag._clean(str(x or ""), 2000)   # 先洗完整字符串再限长：截断不能把标签或 markdown 链接切成半截留下来
    s = re.sub(r"<[^>\n]{0,200}>", " ", s)
    s = ag.MD_LINK_RE.sub(r"\1", s)
    s = re.sub(r"[`*_~@#\\\[\]<>]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:cap]

CLI_CAP = 4 * 1024 * 1024   # 模型清单的读取上限：真 devin 八百多行会超过 200KB

def _spawn_why(e):
    """起进程的 OSError 是哪一种，返回 (种类, 原文)：找不到程序（文件不在，或者 #! 里写的解释器不在——内核报的都是 ENOENT）、没有执行权限、别的（带上错的原文）。"""
    if isinstance(e, FileNotFoundError) or e.errno == errno.ENOENT: return "not_found", ""
    if isinstance(e, PermissionError) or e.errno in (errno.EACCES, errno.EPERM): return "no_exec", ""
    return "spawn", f"{type(e).__name__}: {e}"[:200]

def _cannot_start_why(no_start, cmd, lang=""):
    """"起不来"的原因那半句（接在“<程序> 起不来：”后面）：没在时限里回话、找不到程序、没有执行权限、本机策略禁用、起进程的别的错。"""
    kind, raw = no_start
    return ag.tr("agents.timeout", lang, secs=raw, cmd=cmd) if kind == "timeout" else raw if kind == "spawn" else ag.tr("agents.cannot_start." + kind, lang)

def _blocked_words(x):
    """禁用清单的一份：列表或逗号串都认（列表里的每项还可以再带逗号），去掉空白、转小写。别的形状当没写。"""
    items = x.split(",") if isinstance(x, str) else list(x) if isinstance(x, (list, tuple)) else []
    out = []
    for y in items:
        for z in (y.split(",") if isinstance(y, str) else []):
            z = z.strip().lower()
            if z: out.append(z)
    return out

def _inst_config():
    """调用方没给整份配置时补的那一份：当前实例的 config.json（FCB_CONFIG 优先，其次 agents.py 同目录），按文件状态缓存。读不到、坏了当没写（这里只回答“写了哪些禁用”，不替调用方判配置对不对），不崩也不起子进程。"""
    path = os.environ.get("FCB_CONFIG") or os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "config.json")
    def load():
        try:
            with open(path, encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError) as e: d = {"error": f"{type(e).__name__}: {e}"}
        return d
    d = ag._file_json(path, load, cache_fresh=True)
    return d if isinstance(d, dict) else {}

def _blocked_cfg(src):
    """src 里的禁用清单（agents.blocked / tasks.agents.blocked）：显式整份配置（模块带 CFG、字典含 tasks 或显式 blocked 键）按显式为准，否则补读实例 config.json 合并。"""
    mod = not isinstance(src, dict)
    top = (getattr(src, "CFG", None) or getattr(src, "T", None)) if mod else src
    if not isinstance(top, dict): top = {}
    tasks = top.get("tasks")
    nodes = [top, top.get("agents"), tasks.get("agents") if isinstance(tasks, dict) else None]
    explicit = (mod and hasattr(src, "CFG")) or (not mod and ("tasks" in top or any(isinstance(n, dict) and "blocked" in n for n in nodes)))
    if not explicit:
        d = ag._inst_config(); tasks = d.get("tasks") if isinstance(d, dict) else None
        nodes += [d, d.get("agents") if isinstance(d, dict) else None, tasks.get("agents") if isinstance(tasks, dict) else None]
    return [w for n in nodes if isinstance(n, dict) for w in ag._blocked_words(n.get("blocked"))]

def blocked_harnesses(src=None):
    """这台机器上禁用的 CLI 名单：YCP_BLOCKED_HARNESSES 环境变量 + 配置里的 agents.blocked / tasks.agents.blocked（都认列表或逗号串）。
    返回小写名字集合：原始词、经 ALIAS 规范化后的适配器名、deps.json 里这一家对应的程序名都收进来——配置里写 alias、写程序名都算数。
    只读环境变量和这几份配置，不起子进程，也不读 ~/.<cli> 目录。"""
    out = set()
    for w in ag._blocked_words(os.environ.get("YCP_BLOCKED_HARNESSES", "")) + ag._blocked_cfg(src):
        n = str(ag.ALIAS.get(w) or w).strip().lower()
        for x in (w, n, ag._deps_bin(n), ag._deps_bin(w)):
            if x: out.add(str(x).strip().lower())
    return out

_PKG_ENTRY = frozenset(("cli.js", "cli.mjs", "index.js", "main.js", "zcode.cjs"))   # 各家的通用脚本入口文件名
_PKG_MARKS = (("/@anthropic-ai/claude-code/", "claude"), ("/@earendil-works/pi-coding-agent/", "pi"), ("/@google/antigravity/", "agy"), ("/@antigravity/", "agy"), ("/zcode/", "zcode"))   # 规范名对齐 blocked_harnesses

def _pkg_dir_hit(rp, names):
    """realpath 是不是某一家 npm 包的通用脚本入口：包目录特征和通用入口文件名（或 /zcode/ 下的 .js/.cjs）都命中才算；独立命名的可执行文件（父目录里碰巧带 devin/zcode/antigravity）不按包目录特征拦。"""
    low, base = rp.lower().replace("\\", "/"), os.path.basename(rp.lower())
    return any(key in names and mark in low and (base in _PKG_ENTRY or (mark == "/zcode/" and base.endswith((".js", ".cjs"))))
               for mark, key in _PKG_MARKS)

def is_blocked_harness(name_or_path, src=None, conf=None):
    """这个名字/路径是不是被禁的本机 CLI：规范适配器名、原始名、deps.json 的程序名，以及名字、配置里的 bin、cmd 第一个词在软链自身文件名与 realpath 之后的文件名，逐个对；
    realpath 指向 npm 包的通用脚本入口时按包目录特征认（与规范名对齐）。只读环境变量和配置：绝不启动子进程，也绝不读 ~/.<cli> 目录。realpath 解析不出来时按原样的文件名对，不因此算没命中。"""
    names = ag.blocked_harnesses(src)
    if not names: return False
    conf = conf if isinstance(conf, dict) else {}
    cmd = conf.get("cmd")
    for c in (name_or_path, conf.get("bin"), cmd[0] if isinstance(cmd, list) and cmd else None):
        c = str(c or "").split("\x00")[0].strip()   # NUL 进不了路径：配置里写了也当截在那里，不拿它去 realpath
        if not c: continue
        if c.lower() in names: return True
        p = os.path.expanduser(c)
        try: rp = os.path.realpath(p)
        except OSError: rp = p
        for base in (os.path.basename(p), os.path.basename(rp)):   # 软链自身名（npm 装的 claude -> cli.js）和指向的真实文件名都要核
            if base and base.lower() in names: return True
        if ag._pkg_dir_hit(rp, names): return True
    return False

def _blocked_entry():
    """模型清单条目的“本机策略禁用”形状：supported、ok 都不成立，blocked 为真，模型和思考档都是空。"""
    return {"supported": False, "ok": False, "blocked": True, "blockReason": "policy_blocked", "models": [], "efforts": []}

def _blocked_profile(name, cls=None, raw=None):
    """本机策略禁用时 profile() 的完整返回：键和正常分支齐平（usable/ready 为假、状态 blocked、原因 policy_blocked、清单是禁用形状），但不找程序、不读清单、不碰 ~/.<cli>。"""
    cls = cls or ag.AGENTS.get(name)
    base = dict(raw) if isinstance(raw, dict) else {}
    return {"name": name, "label": getattr(cls, "label", name), "cls": cls, "conf": base, "raw": raw, "configured": isinstance(raw, dict),
            "disabled": False, "config_error": False, "discovered": False, "program": "", "installed": False, "ready": False, "usable": False,
            "status": "blocked", "blockReason": "policy_blocked", "why": ag.tr("agents.policy_blocked", name=name), "catalog": ag._blocked_entry(),
            "models": [], "efforts": [], "model": "", "effort": "", "default_bad": "", "model_source": "", "base_model": str(base.get("model") or ""),
            "config_locked": bool(base.get("model")), "missing": [], "paused": "", "catalog_stale": False, "requerying": False, "transport": ""}

def _cli_meta(argv, timeout=None, cap=None):
    """只读地跑一个智能体 CLI 子命令。返回 (退出码, stdout, stdout+stderr 的末尾, 是不是被 cap 截断, 起不来的原因)。
    第五项 None 是程序起来了、退出了；不是 None 就是根本没问到（起不来或超时），前三项只是凑数的，调用方要照第五项说“<程序> 起不来：原因”。
    输出落临时文件、最多读 cap 字节：程序失控狂吐不会撑爆内存；截断时丢掉最后一条不完整的行。超过 timeout 秒算用不了。"""
    if argv and ag.is_blocked_harness(argv[0]):   # 本机策略禁用：一个子进程都不起，原因照“起不来”那条路说
        return 1, "", ag.tr("agents.policy_blocked", name=os.path.basename(str(argv[0]))), False, ("policy_blocked", "")
    import tempfile
    timeout = timeout if timeout is not None else (getattr(ag, "PROBE_TIMEOUT", None) or 30)   # 读的时候现取，测试能换小
    cap = ag.CLI_CAP if cap is None else cap
    try:
        with tempfile.TemporaryFile() as outf, tempfile.TemporaryFile() as errf:
            try:
                p = ag._spawn_group(argv, stdout=outf, stderr=errf, stdin=subprocess.DEVNULL)
            except OSError as e:
                return 1, "", f"{type(e).__name__}: {e}", False, ag._spawn_why(e)
            try:
                rc = p.wait(timeout)
            except subprocess.TimeoutExpired:
                try: os.killpg(p.pid, 9)   # 进程组整个杀掉：子进程又拉起的孙子也不能活
                except (ProcessLookupError, PermissionError, OSError): pass
                p.wait()
                return 1, "", ag.tr("agents.timeout", secs=timeout, cmd=os.path.basename(str(argv[0] if argv else ""))), False, ("timeout", timeout)
            except subprocess.SubprocessError:
                return 1, "", ag.tr("agents.timeout", secs=timeout, cmd=os.path.basename(str(argv[0] if argv else ""))), False, ("timeout", timeout)
            outf.seek(0); errf.seek(0)
            raw = outf.read(cap + 1)
            truncated = len(raw) > cap
            out = raw[:cap].decode("utf-8", errors="replace")
            if truncated:
                cut = out.rfind("\n")
                out = out[:cut + 1] if cut >= 0 else ""   # 最后半条不是完整行：整条不解析，并在探测结果里标 truncated
            err = errf.read(64000).decode("utf-8", errors="replace")
        return rc, out, ag._tail((out or "") + (err or "")), truncated, None
    except OSError as e:
        return 1, "", f"{type(e).__name__}: {e}", False, None

def _cli(argv, timeout=None, cap=None):
    """兼容旧的调用和测试：只要前三项。探测清单用 _cli_meta，好把 truncated 和“起不来”写进结果。"""
    rc, out, tail, _truncated, _no_start = ag._cli_meta(argv, timeout, cap)
    return rc, out, tail

def _run_failed(argv, tail, no_start):
    """子命令没跑成时给主人看的一句：程序起不来就说“<程序> 起不来：原因”（起进程的错的原文主人看不懂），起来了但报错退出就给输出末尾。"""
    cmd = os.path.basename(str(argv[0] if argv else ""))
    return ag.tr("agents.cannot_start", cmd=cmd, why=ag._cannot_start_why(no_start, cmd)) if no_start else tail

LOGIN_BOOL_KEYS = ("loggedin", "signedin", "isloggedin", "issignedin", "authenticated", "isauthenticated")

LOGIN_STATE_WORDS = {"loggedin": True, "signedin": True, "authenticated": True, "notloggedin": False, "notsignedin": False, "notauthenticated": False, "unauthenticated": False, "unauthorized": False, "loggedout": False, "signedout": False, "loginrequired": False}

LOGIN_NONE_WORDS = ("none", "nologin", "notloggedin", "notsignedin", "loggedout", "signedout", "")   # authMethod 这类键的值：没登录

LOGIN_OUT_WORDS = ("not logged in", "not signed in", "logged out", "signed out", "not authenticated", "unauthenticated", "unauthorized", "login required", "please login", "please log in", "authentication")   # 文本里出现就是没登录或登录失效

def _norm_key(x):
    return re.sub(r"[\s_-]", "", str(x or "").lower())

def _json_login(obj, depth=0):
    """JSON 对象里的登录证据：先看这层的布尔键（Claude Code 的 loggedIn），再看状态词（status、state、authMethod 的值），都没有才进嵌套的对象里找。"""
    if not isinstance(obj, dict) or depth > 4: return None
    items = [(ag._norm_key(k), v) for k, v in obj.items()]
    for k, v in items:
        if k in ag.LOGIN_BOOL_KEYS and isinstance(v, bool): return v
    for k, v in items:
        if isinstance(v, str) and k in ("status", "state") and ag._norm_key(v) in ag.LOGIN_STATE_WORDS: return ag.LOGIN_STATE_WORDS[ag._norm_key(v)]
    for k, v in items:
        if isinstance(v, str) and k in ("authmethod", "authtype", "logintype") and ag._norm_key(v) in ag.LOGIN_NONE_WORDS: return False
    for _k, v in items:
        got = ag._json_login(v, depth + 1)
        if got is not None: return got
    return None

def _first_json(text):
    """输出里第一个 JSON 对象（数组取它的第一个对象）和它从哪个字开始：程序在 JSON 前面打了一行提示也认。找不到返回 (None, 0)。"""
    dec, pos = json.JSONDecoder(), 0
    for _ in range(50):
        spots = [x for x in (text.find("{", pos), text.find("[", pos)) if x >= 0]
        if not spots: return None, 0
        i = min(spots)
        try: obj, _end = dec.raw_decode(text, i)
        except ValueError: pos = i + 1   # 这个括号不是 JSON 的开头（提示文字里的括号）：往后找下一个括号。找遍了都没有就是认不出，调用方照实说“看不出”
        else:
            obj = next((x for x in obj if isinstance(x, dict)), None) if isinstance(obj, list) else obj
            return (obj, i) if isinstance(obj, dict) else (None, i)
    return None, 0

def _text_login(text):
    """文本兜底：首个非空行 Logged in / Signed in / Authenticated 才算登录（行首的勾、星号这类符号不算）；行首或全文里是没登录的说法才算没登录。"""
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    word = re.sub(r"^[^a-z]+", "", line.lower())
    if word.startswith(("not logged in", "not signed in", "logged out", "signed out", "not authenticated", "unauthenticated", "unauthorized", "login required", "please login", "please log in")): return False
    if word.startswith(("logged in", "signed in", "authenticated")): return True
    low = text.lower()
    if any(x in low for x in ag.LOGIN_OUT_WORDS): return False
    return None

def auth_verdict(rc, out, tail=""):
    """<程序> auth status 的输出判登录，五家共用这一个口径：返回 (True 已登录 / False 没登录 / None 看不出, 原文)。
    JSON 优先（Claude Code 给 {"loggedIn": true, ...}），文本兜底（devin 的首行 Logged in / Not logged in）。
    None 只表示看不出：这家没有这个只读命令，或者输出格式认不出——调用方要说“看不出登录状态”，不能说“没登录”；
    支持自动发现的（agy）拿模型清单佐证。退出码不单独当证据：以输出为准。"""
    text = ((out or "") + "\n" + (tail or "")).strip()
    obj, at = ag._first_json(text)
    if obj is not None:
        got = ag._json_login(obj)
        if got is not None: return got, text
        return ag._text_login(text[:at]), text   # JSON 里没有登录的证据：JSON 前面那几行文字再兜一次底
    return ag._text_login(text), text

def auth_probe(argv, timeout=8, lang=""):
    """跑一次 <程序> auth status 并判登录（auth_verdict），上手向导、Devin 的自动发现、护栏自检共用这一个口径。返回 (结论, 原文, 没问成的原因)。
    结论 True 已登录、False 没登录、None 看不出；程序起不来、报错退出、被信号结束都算没问成，原因写清是哪一种并带退出码和输出末尾，不能并成“看不出登录状态”。只读探测，不登录、不起会话。"""
    cmd = os.path.basename(str(argv[0] if argv else ""))
    if argv and ag.is_blocked_harness(argv[0]):   # 本机策略禁用：不起子进程，也不去碰它的登录态
        return None, "", ag.tr("agents.cannot_start", lang, cmd=cmd, why=ag._cannot_start_why(("policy_blocked", ""), cmd, lang))
    rc, out, tail, _truncated, no_start = ag._cli_meta(argv, timeout=timeout)
    if no_start: return None, tail, ag.tr("agents.cannot_start", lang, cmd=cmd, why=ag._cannot_start_why(no_start, cmd, lang))
    login, text = ag.auth_verdict(rc, out, tail)
    if login is None and rc:   # 没答成：退出码不是 0，输出里也没有登录不登录的说法
        why = ag.tr("agents.cannot_start.exit" if rc > 0 else "agents.cannot_start.signal", lang, rc=rc, sig=-rc)
        if ag._clean(tail): why += ag.tr("agents.output_tail", lang, tail=ag._tail(tail, 160))
        return None, text, ag.tr("agents.cannot_start", lang, cmd=cmd, why=why)
    return login, text, ""

def _parse_tab_models(out):
    rows, dropped = [], 0
    for line in (out or "").splitlines():
        mid, sep, label = line.strip().partition("\t")
        mid, label = mid.strip(), ag.safe_display(label)
        if sep and mid and not mid.lower().startswith("fetching"):
            if not ag.valid_model_id(mid): dropped += 1; continue
            rows.append({"id": mid, "name": label or mid, "free": False, "paid": False, "detail": ""})
    return rows, dropped

def _parse_devin_models(out):
    rows, dropped = [], 0
    for line in (out or "").splitlines():
        if "[" in line and ("]" not in line or line.rfind("[") > line.rfind("]")):
            dropped += 1; continue   # 截断或坏行把方括号切成半条：整行不可信
        m = re.match(r"^\s{2}(\S+)\s{2,}(.+?)\s*(?:\[([^\]]+)\])?\s*$", line)
        if not m or m.group(1).endswith(":"):
            continue
        detail = ag.safe_display((m.group(3) or "").strip())
        mid, label = m.group(1).strip(), ag.safe_display(m.group(2).strip())
        if not ag.valid_model_id(mid): dropped += 1; continue
        rows.append({"id": mid, "name": label or mid, "free": "Free" in detail, "paid": "$" in detail, "detail": detail})
    return rows, dropped

CACHE_S = 24 * 3600

PROBE_TIMEOUT = 30   # 列模型、查登录最多等多少秒，超时就当用不了

_CAT_LOCK = threading.RLock()

def _cat_path():
    return os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "state", "agents-models.json")

def _load_fsio():
    """仓库写文件的原子写法（app/fsio.py，跟 agents.py 同一个目录、一起进实例）；钩子测试把 agents.py 单独复制到临时目录时没有 fsio.py，用同一个原子写法的缩小版兜底。"""
    import importlib.util
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "fsio.py")
        st = os.stat(path)
        key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
        m = sys.modules.get(key)
        if m is None:
            sp = importlib.util.spec_from_file_location(key, path)
            m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); sys.modules[key] = m
        return m
    except (OSError, ImportError, AttributeError):
        class FallbackFSIO:
            @staticmethod
            def write_json(path, obj, indent=None):
                import secrets
                tmp = f"{path}.{secrets.token_hex(8)}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=indent)
                    os.replace(tmp, path)
                except BaseException:
                    try: os.unlink(tmp)
                    except OSError: pass
                    raise
        return FallbackFSIO

fsio = _load_fsio()

_FILE_MEMO = {}   # 路径 -> ((inode, 修改时间, ctime, 大小), 解析好的 JSON)。清单、deps.json 每轮巡检被读几十遍（线上清单 289KB）：文件没变就不再读、不再解析

def _file_key(path):
    try: st = os.stat(path)
    except OSError: return None
    return (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)

def _file_json(path, load, cache_fresh=False):
    """按文件状态缓存一份 JSON：键是 (inode, 修改时间, ctime, 大小)，变了才重新读、重新解析（load 读不出来返回 None，不缓存）。
    刚写过的文件默认不缓存（和 tasks.load 同一口径）；cache_fresh=True 只给安装清单用，服务自己写清单时会顺手清缓存，deps.json 随安装换。
    读不到、读坏了不缓存：调用方照旧每回重试。返回的是缓存里那一份，调用方只读、不改（要改先拷一份）。"""
    key = ag._file_key(path)
    if key is None: ag._FILE_MEMO.pop(path, None); return load()
    hit = ag._FILE_MEMO.get(path)
    if hit is not None and hit[0] == key: return hit[1]
    obj = load()
    if obj is None or (not cache_fresh and time.time() - key[1] / 1e9 <= 2): ag._FILE_MEMO.pop(path, None)
    else: ag._FILE_MEMO[path] = (key, obj)
    return obj

class _Entries(dict):
    """清单里 agents、defaults 两栏：取到的条目给一份浅拷贝，调用方原地改了也带不进缓存。"""
    def __getitem__(self, k): return dict(dict.__getitem__(self, k))
    def get(self, k, default=None):
        v = dict.get(self, k, default); return dict(v) if isinstance(v, dict) and default is not v else v
    def items(self): return [(k, dict(v) if isinstance(v, dict) else v) for k, v in dict.items(self)]

def _cat_load():
    """读清单文件。不是 JSON、形状不对（顶层不是字典、agents/defaults 不是字典）都按空的算：调用方就当没查过，重查。文件没变就用 _file_json 那份，每次给一份新的顶层字典，改顶层碰不到缓存。"""
    def load():
        try:
            with open(ag._cat_path(), encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError): d = {}
        if not isinstance(d, dict): d = {}
        for k in ("agents", "defaults"):
            if not isinstance(d.get(k), dict): d[k] = {}
        return d
    d = ag._file_json(ag._cat_path(), load, cache_fresh=True)
    return dict(d, **{k: ag._Entries(d[k]) for k in ("agents", "defaults") if isinstance(d.get(k), dict)})

def _cat_save(d):
    """原子写（随机临时名再换上去）：两个请求同时触发重查，最多互相覆盖，文件不会写坏。换上去的是新文件，下一次 _cat_load 按状态认出来重读。"""
    with ag._CAT_LOCK:
        os.makedirs(os.path.dirname(ag._cat_path()), exist_ok=True); ag.fsio.write_json(ag._cat_path(), d, indent=1)
        ag._FILE_MEMO.pop(ag._cat_path(), None)

def _deps_path(): return os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "deps.json")

def _deps_rows():
    """deps.json 解析好的一份，按文件状态缓存（每轮巡检里每件活都来问过程序名）；读不到、坏了返回 None。"""
    def load():
        try:
            with open(ag._deps_path(), encoding="utf-8") as f: return json.load(f)
        except (OSError, ValueError): return None
    return ag._file_json(ag._deps_path(), load, cache_fresh=True)

def _deps_bin(name):
    return next((r.get("bin") or name for r in ag._deps_rows() or [] if isinstance(r, dict) and r.get("agent") == name), name)

def _deps_install(name):
    """deps.json 里按各家登记的装法（官方安装脚本、命令或文档指引）；没登记返回空串，读不到、坏了就抛错，原因由 how_to 写进回执。"""
    rows = ag._deps_rows()
    if rows is None:   # 读不到、坏了：照旧抛错（原因由 how_to 写进回执）
        with open(ag._deps_path(), encoding="utf-8") as f: json.load(f)
    return str(next((r.get("install") or "" for r in rows or [] if isinstance(r, dict) and r.get("agent") == name), "") or "")

def _program(adapter):
    """这一家的程序路径；程序名以 deps.json 的 bin 为准，配置里的 bin/cmd 优先。"""
    try:
        if isinstance(adapter.conf.get("cmd"), list) and adapter.conf["cmd"]:
            return ag._exe(adapter.conf["cmd"][0])
        if callable(getattr(adapter, "bin", None)): return ag._exe(adapter.bin())
        if callable(getattr(adapter, "cli", None)): return ag._exe(adapter.cli(), script_ok=True)
        return ag._exe(ag._deps_bin(adapter.name))
    except Exception: return ""

_PROBE_GATE = threading.Lock()

_PROBE_THREADS = {}

_BG_LOCK = threading.Lock()

_BG_THREADS = []

def bg_track(th):
    """登记一个已经建好、马上要 start 的线程；返回线程本身（可 join 的句柄）。"""
    with ag._BG_LOCK:
        ag._BG_THREADS[:] = [x for x in ag._BG_THREADS if x.is_alive()]; ag._BG_THREADS.append(th)
    return th

def bg_start(name, target, args=(), kwargs=None):
    """起一个会自己结束的后台线程。名字统一带 yb-bg-，调用方拿到 Thread 句柄，收尾可 join。"""
    th = threading.Thread(target=target, args=args, kwargs=kwargs or {}, daemon=True, name=name)
    ag.bg_track(th)
    th.start()
    return th

def background_threads():
    """现在还活着的登记线程。死掉的随时清掉，免得实例越跑越久名单越长。"""
    with ag._BG_LOCK:
        ag._BG_THREADS[:] = [x for x in ag._BG_THREADS if x.is_alive()]
        return list(ag._BG_THREADS)

def join_background(timeout=30):
    """等登记过的后台线程结束；返回超时后仍活着的线程名。正常是空列表。"""
    deadline = time.time() + timeout
    while True:
        ths = ag.background_threads()
        if not ths: return []
        left = deadline - time.time()
        if left <= 0: return [x.name for x in ths]
        for th in ths: th.join(min(0.1, max(0.01, left)))

def _entry_rows(entry):
    """清单条目里的模型行：逐行核形状和模型标识，坏的行丢掉；显示名进缓存前也洗一遍。"""
    out = []
    for m in (entry or {}).get("models") or []:
        if not isinstance(m, dict) or not ag.valid_model_id(m.get("id")): continue
        x = dict(m); x["name"] = ag.safe_display(x.get("name") or x["id"]); x["detail"] = ag.safe_display(x.get("detail") or "")
        out.append(x)
    return out

def _probe_now(name, cls, conf, program):
    """真正跑 CLI 的唯一地方，永远在这个后台线程里。写完清单后 _PROBE_THREADS 里这条线程自然结束。"""
    if ag.is_blocked_harness(name, None, conf): return ag._blocked_entry()   # 本机策略禁用：连探测都不起
    try:
        got = cls(dict(conf)).probe_models()
    except Exception as e:
        got = {"ok": False, "login": None, "models": [], "efforts": list(getattr(cls, "efforts", ()) or ()), "error": f"{type(e).__name__}: {e}"}
    got["models"] = ag._entry_rows(got)
    ent = dict({"checked": time.time(), "supported": True, "program": program}, **got)
    with ag._CAT_LOCK:
        d = ag._cat_load(); d["agents"][name] = ent; ag._cat_save(d)
    return ent

def probe_thread_start(name, cls, conf, program):
    """同一家同时只跑一个探测（单飞）。返回 (线程, 是不是这次新起的)。"""
    with ag._PROBE_GATE:
        th = ag._PROBE_THREADS.get(name)
        if th and th.is_alive(): return th, False
        th = threading.Thread(target=ag._probe_now, args=(name, cls, dict(conf or {}), program), daemon=True, name=f"yb-bg-agent-probe-{name}")
        ag._PROBE_THREADS[name] = th; ag.bg_track(th)
        th.start()
        return th, True

def _catalog_entry(name, cls, conf, installed, refresh=False, probe=True, wait_probe=True, program="", bootstrap=False):
    """读模型清单缓存。成员和任务路径 probe=False：已有缓存哪怕过期也照用；只有这家从来没查过时冷启动补一次初始探测。允许探测时只起后台单飞线程；wait_probe 为真才等它回来。"""
    if ag.is_blocked_harness(name): return ag._blocked_entry()   # 本机策略禁用：也不拿旧缓存说可用
    if not getattr(cls, "discover", False):
        return {"supported": False, "ok": False, "models": [], "efforts": list(getattr(cls, "efforts", ()) or ())}
    with ag._CAT_LOCK:
        d = ag._cat_load(); old = (d.get("agents") or {}).get(name)
        old = dict(old) if isinstance(old, dict) else {}
    fresh = isinstance(old.get("checked"), (int, float)) and time.time() - old["checked"] < ag.CACHE_S
    if not probe or not installed or (fresh and not refresh):
        # 兼容老实例第一次启动前的空清单：只有“从来没有查过”才补一次；已有缓存哪怕过期，成员和任务路径也绝不触发。
        if bootstrap and not probe and installed and not isinstance(old.get("checked"), (int, float)) and not conf.get("model"):
            th, _ = ag.probe_thread_start(name, cls, conf, program); th.join(max(2, ag.PROBE_TIMEOUT * 2 + 5))
            with ag._CAT_LOCK:
                now = (ag._cat_load().get("agents") or {}).get(name)
                now = dict(now) if isinstance(now, dict) else {}
            if isinstance(now.get("checked"), (int, float)): now["models"] = ag._entry_rows(now); return now
        out = dict(old, supported=True, stale=bool(isinstance(old.get("checked"), (int, float)) and time.time() - old["checked"] >= ag.CACHE_S)); out["models"] = ag._entry_rows(old)
        return out
    th, _new = ag.probe_thread_start(name, cls, conf, program)
    if wait_probe:
        th.join(max(2, ag.PROBE_TIMEOUT * 2 + 5))   # Devin 最多两条只读命令；卡住时也不把服务线程永远吊住
        with ag._CAT_LOCK:
            now = (ag._cat_load().get("agents") or {}).get(name)
            now = dict(now) if isinstance(now, dict) else {}
        if isinstance(now.get("checked"), (int, float)) and now.get("checked") != old.get("checked"):
            now["models"] = ag._entry_rows(now); return now
    out = dict(old, supported=True, stale=bool(isinstance(old.get("checked"), (int, float)) and time.time() - old["checked"] >= ag.CACHE_S)); out["models"] = ag._entry_rows(old)
    out["requerying"] = th.is_alive()
    return out

_IMPLICIT_MODEL_CACHE = {}

_IMPLICIT_MODEL_TTL = 60

def _model_token(text):
    """外部程序或配置文本里认一个模型标识：优先 model: x / model=x（含 JSON 写法），其次 Claude 的 claude-* 型号名。"""
    for pat in (r"(?i)[\"']?model[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9._:/@+-]{1,160})", r"(?i)(?:^|\s)model\s+[\"']?([A-Za-z0-9._:/@+-]{1,160})"):
        m = re.search(pat, text or "")
        if m and ag.valid_model_id(m.group(1)): return m.group(1)
    for tok in re.findall(r"\bclaude-[A-Za-z0-9._-]{1,120}\b", text or ""):
        if tok.lower() not in ("claude-code",) and ag.valid_model_id(tok): return tok
    return ""

def _effort_token(text):
    """外部程序或配置文本里认一个思考档；只认显式键，不把正文里的 high 之类的词当档位。"""
    for key in ("effort", "thinking", "thinking_level", "reasoning_effort"):
        m = re.search(r"(?i)[\"']?" + key + r"[\"']?\s*[:=]\s*[\"']?(low|medium|high|xhigh|max)\b", text or "")
        if m: return m.group(1).lower()
    return ""

def _valid_effort(x):
    return str(x or "").lower() if str(x or "").lower() in ("low", "medium", "high", "xhigh", "max") else ""

def implicit_model_effort(name, program=""):
    """这家没显式指定时，尽力只读探知它自己会用哪个模型/思考档。探知不到返回空串，不猜、不把版本号当模型。
    Claude 看环境变量和用户级 settings.json，再只读跑一次 --version 让测试里的假程序能自报；结果按进程内短缓存，键带程序、PATH 解析结果和配置文件修改时间，改完配置下一屏就能看到。"""
    name = str(name or "")
    if ag.is_blocked_harness(name) or ag.is_blocked_harness(program): return "", ""   # 本机策略禁用：不读它的配置目录，也不为展示起一次程序
    if name != "claude": return "", ""
    env_model = os.environ.get("ANTHROPIC_MODEL") or ""
    env_effort = ""   # 思考档不认服务进程里碰巧存在的同名环境变量：只认配置文件和程序自报，免得把外层智能体的环境当成这家 CLI 的设置
    homes = []
    if os.environ.get("CLAUDE_CONFIG_DIR"): homes.append(os.path.join(os.path.expanduser(os.environ["CLAUDE_CONFIG_DIR"]), "settings.json"))
    if os.environ.get("HOME"): homes += [os.path.join(os.path.expanduser(os.environ["HOME"]), ".claude", "settings.json"), os.path.join(os.path.expanduser(os.environ["HOME"]), ".claude.json")]
    model = env_model if ag.valid_model_id(env_model) else ""
    effort = env_effort
    stamps = []
    for path in homes:
        try: stamps.append((path, os.stat(path).st_mtime_ns))
        except OSError: stamps.append((path, 0))
        try:
            with open(path, encoding="utf-8") as f: obj = json.load(f)
        except (OSError, ValueError, RecursionError): continue
        if isinstance(obj, dict):
            if not model and ag.valid_model_id(str(obj.get("model") or "")): model = str(obj.get("model") or "")
            if not effort:
                for k in ("effort", "thinking", "thinking_level", "reasoning_effort"):
                    effort = ag._valid_effort(obj.get(k))
                    if effort: break
    if model and effort: return model, effort   # 配置已经两项都写明：不再为展示起一次程序
    exe = ag._exe(program or name)
    try: stamp = os.stat(exe).st_mtime_ns if exe else 0
    except OSError: stamp = 0
    key = (name, exe, stamp, tuple(stamps), env_model, env_effort)
    now = time.time(); hit = ag._IMPLICIT_MODEL_CACHE.get(key)
    if hit and now - hit[0] < ag._IMPLICIT_MODEL_TTL: return hit[1], hit[2]
    if exe:
        rc, out, _tail, truncated, _no_start = ag._cli_meta([exe, "--version"], timeout=2, cap=4096)
        if rc == 0 and not truncated:
            model, effort = model or ag._model_token(out), effort or ag._effort_token(out)
    ag._IMPLICIT_MODEL_CACHE[key] = (now, model, effort)
    return model, effort
