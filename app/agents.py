#!/usr/bin/env python3
"""智能体适配层：任务用哪个智能体 CLI 跑。一个任务开工时选定，中途不换；不得不换时由 tasks.hand_over 让前一个写摘要，后一个开新会话接手。

Input:  tasks 模块（tk）、任务、提示；config.json 的 tasks.agents.<名字>
Output: command() 命令和标准输入，Stream 把各家的事件流翻成 Claude 的 stream-json 形状，env()、home()、binds() 给环境和沙箱用，usage() 查各家额度（统一形状）；
        available()/default_for() 的可用清单、能力表和缺省智能体判断；python3 agents.py agy-hook / pi-hook / devin-hook 是各家的钩子入口，devin-acp 是服务和 devin acp 之间的小客户端
Pos:    tasks.py 按文件路径加载。加一个智能体：在这里加一个类、登记进 AGENTS，run 循环不用改
        “这家用不了、怎么办”只有一个来源：每家在适配器类上登记登录命令 login_cmd，how_to 给装法（deps.json 的 install）和登录命令，
        refusal(info, then) 把原因和它接成一句，说这家不能用的回执都从它出
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util


def _load_permcaps():
    """The capability catalog beside this file, loaded by path because instances are copied file trees rather than packages.
    A copied or incomplete tree must not crash the hook entry before its fail-closed branch runs: the empty fallback maps no tool,
    so real calls are denied instead of being let through."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "permcaps.py")
    try:
        if not os.path.isfile(path): raise ImportError(path)
        st = os.stat(path)
        key = "yb_permcaps_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, path)
            if spec is None or spec.loader is None: raise ImportError(path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        return m
    except Exception:
        class MissingPermcaps:
            INTERNAL_PLAN = "internal.plan"
            SERVICE_CONTROL = "service.control"
            SCOPE_EXPAND = "scope.expand"
            CAPS_V1 = ()
            HARNESS_NAMES = ()
            CAPS_CATALOGS = {}
            HARNESS_MAP = {}
            HARNESS_MAP_EVIDENCE = {}
            SCOPE_EXPAND_TOOLS = {}
            INTERNAL_PLAN_TOOLS = ()
            LEGACY_TOOL_CAPS = {}
            LEGACY_INTERNAL_TOOLS = ()
            def native_tool_map(self, harness): return {}
            def capability_of(self, harness, native_tool): return ""
            def event_capability(self, harness, native_tool): return ""
            def mapping_state(self, harness, capability): return "none"
            def _deny_capabilities(self, values): return []
            def permission_rule(self, rule): return "", ""
            def native_deny_tools(self, values): return [x for x in (values or []) if isinstance(x, str) and x]   # 词表读不出时翻不了工具名：照旧原样交给原生
            def expand_caps(self, caps, catalog=None): return []
            def translate_legacy_tools(self, tools, strict=False): return []
        return MissingPermcaps()


permcaps = _load_permcaps()

HOOK_RESULT_MARK = "YB-HOOK-RESULT-V1"   # 入口 → 监管 → 外壳的显式成功信号；空输出永远不代表放行
log = logging.getLogger(__name__)


def _finite_json(obj):
    """递归拒掉 NaN、Infinity，以及 1e999 这种解析后变成 inf 的数。"""
    if isinstance(obj, float) and not math.isfinite(obj): raise ValueError("non-finite number")
    if isinstance(obj, dict):
        for v in obj.values(): _finite_json(v)
    elif isinstance(obj, list):
        for v in obj: _finite_json(v)


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError("duplicate key")
        out[k] = v
    return out


def _bad_constant(x):
    raise ValueError("non-finite constant " + x)


def _loads_strict(text):
    """钩子里的 JSON 一律按严格 JSON 读：重复键、NaN/Infinity、非有限数都非法。"""
    obj = json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_bad_constant)
    _finite_json(obj)
    return obj


def _canonical(obj):
    _finite_json(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _emit_hook_result(payload):
    """入口给监管的一行内部协议。写不出规范 JSON 时，也只能写成规范的 deny。"""
    try: line = _canonical(payload)
    except (TypeError, ValueError, RecursionError):
        line = _canonical({"decision": "deny", "reason": T('护栏输出不是规范 JSON，按拦下处理。')})
    print(HOOK_RESULT_MARK + " " + line)
    sys.stdout.flush()


def _devin_internal_payload(rc, out):
    """devin_hook 的外部形状翻成内部协议：无改写放行是显式 allow，不再是空输出。"""
    if rc == 0 and not out: return {"decision": "allow"}
    if rc == 0:
        try:
            obj = _loads_strict(out)
            hook = obj.get("hookSpecificOutput") or {}
            if hook.get("hookEventName") != "PreToolUse": raise ValueError("bad hook output")
            upd = hook.get("updatedInput")
            if upd is not None and not isinstance(upd, dict): raise ValueError("bad updatedInput")
            payload = {"decision": "allow"}
            if upd is not None: payload["updatedInput"] = upd
            return payload
        except (ValueError, TypeError, RecursionError):
            return {"decision": "deny", "reason": T('护栏输出不是规范 JSON，按拦下处理。')}
    try:
        obj = _loads_strict(out) if out else {}
        reason = obj.get("reason") if isinstance(obj.get("reason"), str) else ""
    except (ValueError, TypeError, RecursionError): reason = ""
    return {"decision": "deny", "reason": reason or T('护栏没跑成，按拦下处理。')}

_I18N = None


def _i18n():
    """同目录的 i18n.py 按路径加载：一个服务进程里可能有几份实例：按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录进 sys.modules 共享，各拿各实例的那一份、同一份只执行一次。"""
    global _I18N
    if _I18N is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
        st = os.stat(path)
        key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _I18N = m
    return _I18N


def tr(key, lang="", **kw):
    if not lang:
        try: lang = _i18n().language()
        except OSError: lang = "zh"   # 仓库里直接跑（scaffold/安装期，旁边还没有实例 config.json）：按中文缺省，实例里一定有配置、不受影响
    return _i18n().tr(lang, key, **kw)   # 缺省按实例语言：英文实例的 /agents、探针、卡片都该是英文


VERSIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "agents-versions.json")   # 各家的版本记录，agent_updates.py 经 fsio 写（原子换上去）
_LIVE = {}   # 读过的那一份：VERSIONS 的 (inode, 修改时间, 大小) -> 各家在用的独立目录版程序 {家: 真实路径}。文件换了一次才重读


class RecordBroken(RuntimeError):
    """agents-versions.json 在、读不出来（不是 JSON、不是一个对象、读的时候出错）。不吞成“没换过”：吞了任务就按 PATH 里那一版开工，钉进任务记录的也不是在用的那一版。
    抛出这一种，任务 runner 按失败收尾（tasks_run.run），不留在 running。"""


def live_bin(name):
    """这家在用的独立目录版程序（更新闭环换上的：VERSIONS 里这家记的 live.bin）。以盘上的为准，每次都核对文件换没换：
    任务 runner（python tasks.py run）是另一个进程，看不到服务进程的内存——换版以后新开的任务读盘就拿到新版，钉进任务记录的也是它；服务重启后也不用谁再放回来。
    没换过、那一份程序已经不在了返回空串（照原来的查法）。记录文件坏了抛 RecordBroken，不吞成“没换过”。"""
    if not os.path.exists(VERSIONS): return ""
    st = os.stat(VERSIONS)
    key = (st.st_ino, st.st_mtime_ns, st.st_size)
    if _LIVE.get("key") != key:
        try:
            with open(VERSIONS, encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError) as e:
            _LIVE.clear(); raise RecordBroken(f"{VERSIONS}: {type(e).__name__}: {e}"[:300]) from e
        if not isinstance(d, dict): _LIVE.clear(); raise RecordBroken(f"{VERSIONS}: not an object"[:300])
        _LIVE.clear(); _LIVE["key"] = key
        _LIVE["bins"] = {n: os.path.realpath(x["live"]["bin"]) for n, x in (d.get("agents") or {}).items()
                         if isinstance(x, dict) and isinstance(x.get("live"), dict) and isinstance(x["live"].get("bin"), str) and x["live"]["bin"]}
    b = _LIVE["bins"].get(name) or ""
    return b if b and os.path.exists(b) else ""


def _pinned(ag):
    """任务开工时记下的那一份程序（任务记录的 prog，get 放进适配器的 pinned）：更新闭环换了版本，这个任务后面每一轮还用它。没记过、换了智能体、文件已经不在了，返回空串（照现在的查法）。"""
    p = getattr(ag, "pinned", "")
    return p if p and os.path.exists(p) else ""


def _bad_display_char(c):
    """显示文本里不能留的字符：控制字符、双向控制字符和零宽字符。"""
    o = ord(c)
    return not (c == "\t" or (o >= 32 and not 127 <= o < 160)) or 0x202A <= o <= 0x202E or 0x2066 <= o <= 0x2069 or o in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF)


def _clean(s, line_cap=200):
    """回给 IM 之前的清洗：去掉控制字符（留换行和制表）、双向控制字符和零宽字符，过长的行截断。模型清单和错误输出都是外部程序的原文，不能不洗。"""
    out = []
    for line in (s or "").splitlines():
        line = "".join(c for c in line if not _bad_display_char(c))
        out.append(line if len(line) <= line_cap else line[:line_cap] + "…")
    return "\n".join(out)


def _tail(s, n=300):
    s = _clean((s or "").strip())
    return s[-n:]


MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,160}$")
MD_LINK_RE = re.compile(r"\[([^\]\n]{0,100})\]\([^)\n]{0,300}\)")


def valid_model_id(x):
    """模型标识只接受命令行参数里安全的一小串字符；别的行整个丢弃。"""
    return bool(isinstance(x, str) and MODEL_ID_RE.fullmatch(x))


def safe_display(x, cap=80):
    """外部程序给的显示名进 IM 前洗净：去掉尖括号标签、@、markdown 链接和反引号，压成一行并限长。"""
    s = _clean(str(x or ""), 2000)   # 先洗完整字符串再限长：截断不能把标签或 markdown 链接切成半截留下来
    s = re.sub(r"<[^>\n]{0,200}>", " ", s)
    s = MD_LINK_RE.sub(r"\1", s)
    s = re.sub(r"[`*_~@#\\\[\]<>]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:cap]


def _which_secure(prog):
    """PATH 发现只认绝对路径项：空项、点号和相对项一律不看。返回解析后的绝对真实路径。"""
    if not prog or os.sep in prog: return ""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d): continue
        p = os.path.join(d, prog)
        if os.path.isfile(p) and os.access(p, os.X_OK): return os.path.realpath(p)
    return ""


CLI_CAP = 4 * 1024 * 1024   # 模型清单的读取上限：真 devin 八百多行会超过 200KB


def _spawn_group(argv, **kw):
    """在自成进程组的新会话里起一个子进程，只读清单（_cli_meta）和零工具单轮（zero_launch）共用这一个入口：超时或判出不对时 os.killpg 整组杀掉，
    它起的子进程、孙进程都不能留下。程序由调用方给：只读清单是 self.bin() 的真实路径，零工具单轮是适配器 zero_chat() 拼的命令（别家是 bin() 的真实路径）。"""
    return subprocess.Popen(argv, start_new_session=True, **kw)


def _spawn_why(e):
    """起进程的 OSError 是哪一种，返回 (种类, 原文)：找不到程序（文件不在，或者 #! 里写的解释器不在——内核报的都是 ENOENT）、没有执行权限、别的（带上错的原文）。"""
    if isinstance(e, FileNotFoundError) or e.errno == errno.ENOENT: return "not_found", ""
    if isinstance(e, PermissionError) or e.errno in (errno.EACCES, errno.EPERM): return "no_exec", ""
    return "spawn", f"{type(e).__name__}: {e}"[:200]


def _cannot_start_why(no_start, cmd, lang=""):
    """"起不来"的原因那半句（接在“<程序> 起不来：”后面）：没在时限里回话、找不到程序、没有执行权限、起进程的别的错。"""
    kind, raw = no_start
    return tr("agents.timeout", lang, secs=raw, cmd=cmd) if kind == "timeout" else raw if kind == "spawn" else tr("agents.cannot_start." + kind, lang)


def _cli_meta(argv, timeout=None, cap=None):
    """只读地跑一个智能体 CLI 子命令。返回 (退出码, stdout, stdout+stderr 的末尾, 是不是被 cap 截断, 起不来的原因)。
    第五项 None 是程序起来了、退出了：退出码和输出是它的。不是 None 就是根本没问到——程序起不来（找不到、没有执行权限、起进程的别的错）或者没在时限里回话
    （("timeout", 秒数)）：这时前三项只是凑数的（退出码 1、输出空或者一句超时），调用方要照第五项说“<程序> 起不来：原因”，不能拿空的输出去判“认不出”。
    输出落临时文件、最多读 cap 字节：程序失控狂吐不会撑爆内存；截断时丢掉最后一条不完整的行。超过 timeout 秒算用不了，说明里写清是超时。"""
    import tempfile
    timeout = timeout if timeout is not None else (globals().get("PROBE_TIMEOUT") or 30)   # 读的时候现取，测试能换小
    cap = CLI_CAP if cap is None else cap
    try:
        with tempfile.TemporaryFile() as outf, tempfile.TemporaryFile() as errf:
            try:
                p = _spawn_group(argv, stdout=outf, stderr=errf, stdin=subprocess.DEVNULL)
            except OSError as e:
                return 1, "", f"{type(e).__name__}: {e}", False, _spawn_why(e)
            try:
                rc = p.wait(timeout)
            except subprocess.TimeoutExpired:
                try: os.killpg(p.pid, 9)   # 进程组整个杀掉：子进程又拉起的孙子也不能活
                except (ProcessLookupError, PermissionError, OSError): pass
                p.wait()
                return 1, "", tr("agents.timeout", secs=timeout, cmd=os.path.basename(str(argv[0] if argv else ""))), False, ("timeout", timeout)
            except subprocess.SubprocessError:
                return 1, "", tr("agents.timeout", secs=timeout, cmd=os.path.basename(str(argv[0] if argv else ""))), False, ("timeout", timeout)
            outf.seek(0); errf.seek(0)
            raw = outf.read(cap + 1)
            truncated = len(raw) > cap
            out = raw[:cap].decode("utf-8", errors="replace")
            if truncated:
                cut = out.rfind("\n")
                out = out[:cut + 1] if cut >= 0 else ""   # 最后半条不是完整行：整条不解析，并在探测结果里标 truncated
            err = errf.read(64000).decode("utf-8", errors="replace")
        return rc, out, _tail((out or "") + (err or "")), truncated, None
    except OSError as e:
        return 1, "", f"{type(e).__name__}: {e}", False, None


def _cli(argv, timeout=None, cap=None):
    """兼容旧的调用和测试：只要前三项。探测清单用 _cli_meta，好把 truncated 和“起不来”写进结果。"""
    rc, out, tail, _truncated, _no_start = _cli_meta(argv, timeout, cap)
    return rc, out, tail


def _run_failed(argv, tail, no_start):
    """子命令没跑成时给主人看的一句：程序起不来就说“<程序> 起不来：原因”（起进程的错的原文主人看不懂），起来了但报错退出就给输出末尾。"""
    cmd = os.path.basename(str(argv[0] if argv else ""))
    return tr("agents.cannot_start", cmd=cmd, why=_cannot_start_why(no_start, cmd)) if no_start else tail


# 登录判定的证据只有两类，别的一律“看不出”：JSON 对象里的布尔键、状态词；文本的首行。键名比之前去掉空格、下划线和横线、不分大小写。
LOGIN_BOOL_KEYS = ("loggedin", "signedin", "isloggedin", "issignedin", "authenticated", "isauthenticated")
LOGIN_STATE_WORDS = {"loggedin": True, "signedin": True, "authenticated": True,
                     "notloggedin": False, "notsignedin": False, "notauthenticated": False, "unauthenticated": False, "unauthorized": False,
                     "loggedout": False, "signedout": False, "loginrequired": False}
LOGIN_NONE_WORDS = ("none", "nologin", "notloggedin", "notsignedin", "loggedout", "signedout", "")   # authMethod 这类键的值：没登录
LOGIN_OUT_WORDS = ("not logged in", "not signed in", "logged out", "signed out", "not authenticated", "unauthenticated", "unauthorized",
                   "login required", "please login", "please log in", "authentication")   # 文本里出现就是没登录或登录失效


def _norm_key(x):
    return re.sub(r"[\s_-]", "", str(x or "").lower())


def _json_login(obj, depth=0):
    """JSON 对象里的登录证据：先看这层的布尔键（Claude Code 的 loggedIn），再看状态词（status、state、authMethod 的值），都没有才进嵌套的对象里找。"""
    if not isinstance(obj, dict) or depth > 4: return None
    items = [(_norm_key(k), v) for k, v in obj.items()]
    for k, v in items:
        if k in LOGIN_BOOL_KEYS and isinstance(v, bool): return v
    for k, v in items:
        if isinstance(v, str) and k in ("status", "state") and _norm_key(v) in LOGIN_STATE_WORDS: return LOGIN_STATE_WORDS[_norm_key(v)]
    for k, v in items:
        if isinstance(v, str) and k in ("authmethod", "authtype", "logintype") and _norm_key(v) in LOGIN_NONE_WORDS: return False
    for _k, v in items:
        got = _json_login(v, depth + 1)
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
            if isinstance(obj, list): obj = next((x for x in obj if isinstance(x, dict)), None)
            return (obj, i) if isinstance(obj, dict) else (None, i)
    return None, 0


def _text_login(text):
    """文本兜底：首个非空行 Logged in / Signed in / Authenticated 才算登录（行首的勾、星号这类符号不算）；行首或全文里是没登录的说法才算没登录。"""
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    word = re.sub(r"^[^a-z]+", "", line.lower())
    if word.startswith(("not logged in", "not signed in", "logged out", "signed out", "not authenticated", "unauthenticated", "unauthorized",
                        "login required", "please login", "please log in")): return False
    if word.startswith(("logged in", "signed in", "authenticated")): return True
    low = text.lower()
    if any(x in low for x in LOGIN_OUT_WORDS): return False
    return None


def auth_verdict(rc, out, tail=""):
    """<程序> auth status 的输出判登录，五家共用这一个口径：返回 (True 已登录 / False 没登录 / None 看不出, 原文)。
    JSON 优先（Claude Code 给 {"loggedIn": true, ...}），文本兜底（devin 的首行 Logged in / Not logged in）。
    None 只表示看不出：这家没有这个只读命令，或者输出格式认不出——调用方要说“看不出登录状态”，不能说“没登录”；
    支持自动发现的（agy）拿模型清单佐证。退出码不单独当证据：以输出为准。"""
    text = ((out or "") + "\n" + (tail or "")).strip()
    obj, at = _first_json(text)
    if obj is not None:
        got = _json_login(obj)
        if got is not None: return got, text
        return _text_login(text[:at]), text   # JSON 里没有登录的证据：JSON 前面那几行文字再兜一次底
    return _text_login(text), text


def auth_probe(argv, timeout=8, lang=""):
    """跑一次 <程序> auth status 并判登录（auth_verdict），上手向导、Devin 的自动发现、护栏自检共用这一个口径。返回 (结论, 原文, 没问成的原因)。
    结论 True 已登录、False 没登录、None 看不出；原因是空串就是问到了（认不出的由调用方说“看不出登录状态”）。
    程序起不来时结论 None、原因写清是哪一种（找不到、没有执行权限、没在时限里回话）；起来了但没说出登录不登录就报错退出、被信号结束的也算没问成，
    原因带退出码和它自己的输出末尾。这些都不是“回答认不出”，不能并成“看不出登录状态”。只读探测，不登录、不起会话。"""
    cmd = os.path.basename(str(argv[0] if argv else ""))
    rc, out, tail, _truncated, no_start = _cli_meta(argv, timeout=timeout)
    if no_start: return None, tail, tr("agents.cannot_start", lang, cmd=cmd, why=_cannot_start_why(no_start, cmd, lang))
    login, text = auth_verdict(rc, out, tail)
    if login is None and rc:   # 没答成：退出码不是 0，输出里也没有登录不登录的说法
        why = tr("agents.cannot_start.exit" if rc > 0 else "agents.cannot_start.signal", lang, rc=rc, sig=-rc)
        if _clean(tail): why += tr("agents.output_tail", lang, tail=_tail(tail, 160))
        return None, text, tr("agents.cannot_start", lang, cmd=cmd, why=why)
    return login, text, ""


def _parse_tab_models(out):
    rows, dropped = [], 0
    for line in (out or "").splitlines():
        mid, sep, label = line.strip().partition("\t")
        mid, label = mid.strip(), safe_display(label)
        if sep and mid and not mid.lower().startswith("fetching"):
            if not valid_model_id(mid): dropped += 1; continue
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
        detail = safe_display((m.group(3) or "").strip())
        mid, label = m.group(1).strip(), safe_display(m.group(2).strip())
        if not valid_model_id(mid): dropped += 1; continue
        rows.append({"id": mid, "name": label or mid, "free": "Free" in detail, "paid": "$" in detail, "detail": detail})
    return rows, dropped


BILLING_SUBSCRIPTION = "subscription"   # 订阅额度，不按模型计费
BILLING_PER_MODEL = "per_model"         # 按模型标价（清单里有 Free / $，或配置里写 cost）


def billing_mode(cls):
    """这一家的计费方式。适配器类上没写的按模型标价处理（保守：看不出价格的仍要主人亲手定）。"""
    return getattr(cls, "billing", BILLING_PER_MODEL)


def subscription_billing(cls):
    return billing_mode(cls) == BILLING_SUBSCRIPTION


def price_free(row):
    """真的免费：标了 Free 且同一行没有 $。既有 $ 又有 “Sidekick: Free” 的算付费。"""
    return bool((row or {}).get("free") and not (row or {}).get("paid"))


def _sorted_models(rows, cls=None):
    if subscription_billing(cls): return list(enumerate(rows or []))   # 订阅制不按价格重排：价格不随模型变
    return sorted(enumerate(rows or []), key=lambda x: (not price_free(x[1]), x[0]))


def _cost_state(cost):
    """Pi 配置里的 cost 全 0 才算免费；有正数算付费；没写 cost 价格未知。"""
    if not isinstance(cost, dict) or not cost: return False, False
    vals = [cost.get(k) or 0 for k in ("input", "output", "cacheRead", "cacheWrite")]
    if any(isinstance(x, (int, float)) and x > 0 for x in vals): return False, True
    return True, False


def _config_model_rows(name, conf):
    """不支持自动发现的这家，合法模型就是实例配置里写得出来的那些：model/models；Pi 还认 providers 里列出的 provider/id。"""
    conf = conf if isinstance(conf, dict) else {}
    rows, seen = [], set()
    def add(mid, label="", free=False, paid=False):
        mid = str(mid or "").strip()
        if not valid_model_id(mid) or mid in seen: return
        seen.add(mid); rows.append({"id": mid, "name": safe_display(label or mid), "free": bool(free), "paid": bool(paid), "detail": "config"})
    add(conf.get("model"))
    for x in conf.get("models") or []:
        if isinstance(x, str): add(x)
        elif isinstance(x, dict):
            free, paid = _cost_state(x.get("cost"))
            add(x.get("id"), x.get("name") or x.get("label") or "", free, paid)
    for provider, pdata in (conf.get("providers") or {}).items():
        if not isinstance(pdata, dict): continue
        for x in pdata.get("models") or []:
            mid, label, cost = "", "", {}
            if isinstance(x, str): mid = x
            elif isinstance(x, dict): mid, label, cost = x.get("id") or "", x.get("name") or x.get("label") or "", x.get("cost")
            free, paid = _cost_state(cost)
            add(f"{provider}/{mid}" if mid else "", label, free, paid)
    return rows


def legal_model_rows(info):
    """收口用的合法模型行：能自动发现的用当前清单；不能自动发现的用实例配置里列出的模型。"""
    if getattr(info.get("cls"), "discover", False): return list(info.get("models") or [])
    raw = info.get("raw") if isinstance(info.get("raw"), dict) else info.get("conf")
    return _config_model_rows(info.get("name") or "", raw or {})


CAP_KEYS = ("oneshot", "structured_output", "resume", "compact", "budget", "cloud_control", "terminal_handoff", "quota", "no_tools", "text_stream", "shell_qualifier")
# 智能体清单（/agents、默认智能体选择）对外列的能力字段：shell_qualifier 是权限执行层的事，由 members.shell_qualifier_exec 直接读能力表，不进清单
LISTED_CAPS = tuple(k for k in CAP_KEYS if k not in ("text_stream", "shell_qualifier"))   # 内部用的能力（出流、带限定的 shell）不进 /agents 对外清单
NO_CAPS = dict.fromkeys(CAP_KEYS, False)
# shell_qualifier：这家能把范围-工具里的带限定 shell（Bash(git:*)）按前缀逐条判到位。它是防误操作的前缀限制，不是安全边界（git 起程序的写法靠看命令文字堵不全，边界是沙箱，见 docs/boundary.md 4.1）。能力表的依据（各家如实填）：
#   claude：原生认 Tool(前缀:*) 这条规则写法；本实例对 Claude 的成员范围一律由实例护栏判（claude-settings.json 的 PreToolUse，exit 2 硬拦），限定在 scope_guard 按命令前缀逐段核。
#   agy：自己不认。stream-json 的工作区钩子 PreToolUse 回 deny 能硬拦（2026-12-03 实测）；ACP 的权限应答按同一个判定放或拒（_agy_decide）。靠钩子拦。
#   zcode：自己不认。钩子按 Claude 形状接 agent_hook.py（exit 2 拦，一轮里钩子一次都没触发就停）。靠钩子拦。
#   devin：自己不认。PreToolUse 钩子 exit 2 的工具不执行（2026-12-04 本机实测）。靠钩子拦。
#   pi：自己不认。扩展的 tool_call 事件能拦（2026-12-04 实测：扩展抛错也按拦下）。靠钩子拦。
# 没声明的家按不能执行：建成员、改范围时带限定的写法当场拒，已存档案派活当没给 shell（members.shell_qualifier_refusal、scope_file）。
# text_stream：这家做主控时适配层拿得到增量文字，能翻成 Claude 的 stream_event 喂给同一条流式卡片。
# no_tools：这家有官方办法跑一轮完全不执行工具的分析，复盘这类把不可信材料交给模型一次性判断的用途要用。只有确有官方办法的才登记，拿不准按没有；
# 各家的依据写在各自 caps 的旁边。别家的零工具单轮入口是 zero_chat（出命令）和 zero_env（让钩子拒绝一切工具），只由 zero_turn 调：
# 零工具单轮只有这一份，服务进程的复盘、旁听（bridge_turns.zero_agent_turn）和任务进程的验收判断（tasks_run.zero_agent_turn）都经它。


def caps_of(cls, conf=None):
    """适配器类声明的能力表；缺键一律按没有。agy 按传输分表：ACP 明确没有 structured_output。"""
    base = getattr(cls, "caps", None) or {}
    acp = getattr(cls, "caps_acp", None)
    if acp is not None and (conf or {}).get("transport") == "acp": base = acp
    return {k: bool(base.get(k, False)) for k in CAP_KEYS}


def missing_caps(cls, needs, conf=None):
    """needs 里这家没声明的能力，按 needs 的顺序。缺省解析（_default_skip）和派发前的复核共用这一个判断，不在别处再手写能力名。"""
    caps = caps_of(cls, conf)
    return [x for x in (needs or ()) if not caps.get(x)]


class Claude:
    name, label = "claude", "Claude Code"
    short_label = "Claude"
    builtin = True
    discover = False
    login_cmd = "claude"   # 装完在终端里运行一次它登录（docs/setup.md 第 5 节）
    efforts = ("low", "medium", "high", "xhigh", "max")
    boxed = False     # 一定在沙箱里跑
    fork = compact = budget = terminal = True   # 能分叉会话、能压缩、能按花费截停、人能在终端接手
    # no_tools 的依据：官方参数 --tools "" --strict-mcp-config，复盘那次调用一直在用（bridge_watch.retro_ask）
    caps = dict(NO_CAPS, oneshot=True, structured_output=True, resume=True, compact=True, budget=True, cloud_control=True, terminal_handoff=True, quota=True, no_tools=True,
                text_stream=True, shell_qualifier=True)   # 原生认 Bash(前缀:*)

    def __init__(self, conf=None): self.conf = conf or {}

    def bin(self):
        """Claude Code 在用的那一份程序：任务开工时记下的（pinned）优先，它也会被自动换；其次是盘上记的在用版（live_bin：更新闭环换上的那一版，
        updates.use_claude 写的，跟别的家同一份记录——任务 runner 读盘取，不靠服务起它时的 PATH）；没记过再按 claude 在 PATH 的绝对项里找
        （排在最前的是 updates.py 换上的独立目录版）。找不到返回空串（起程序时照旧按名字写，跟以前一样）。"""
        p = _pinned(self) or live_bin("claude") or _which_secure("claude")
        return os.path.realpath(os.path.expanduser(p)) if p else ""

    def session_command(self, tk, t):
        """Claude 自己的会话命令；模型、思考档、角色禁用的工具、常驻提示词整个任务不变。程序写绝对真实路径（bin()）：开工时记下的那一份。"""
        cmd = tk.claude_args(tk.rules_for_task(t))
        if (b := self.bin()): cmd[0] = b
        if t.get("model"): cmd += ["--model", t["model"]]
        if t.get("effort"): cmd += ["--effort", t["effort"]]
        deny = permcaps.native_deny_tools(tk.roles().get(t.get("role") or "", {}).get("deny") or [])   # 能力名、组名翻成工具名，原生才认
        if deny: cmd += ["--disallowedTools"] + deny
        return cmd

    def accept_command(self, tk, t, sid, budget):
        cmd = self.session_command(tk, t) + ["--output-format", "stream-json", "--verbose", "--session-id", sid, "--json-schema", tk.ACCEPT_SCHEMA]
        if budget: cmd += ["--max-budget-usd", f"{budget:.2f}"]
        return cmd

    def command(self, tk, t, prompt, resume, fork, box):
        cmd = tk.session_cmd(t) + ["--output-format", "stream-json", "--verbose"]
        if not tk.team_lead_task(t):
            left = (t.get("budget") or tk.T["budget_default"]) - (t.get("cost") or 0)
            cmd += ["--max-budget-usd", f"{max(0.5, left):.2f}"]   # 这一轮到检查点为止（CLI 按单次调用算）；停下后会话还在，加了预算接着跑
        if resume: cmd += ["--resume", t["session_id"]]
        elif fork: cmd += ["--resume", fork, "--fork-session", "--session-id", t["session_id"]]
        else: cmd += ["--session-id", t["session_id"]]
        return box + cmd, prompt

    def env(self, tk, t): return tk.advisor_env(t)

    def tips(self):
        """只有 Claude Code 才有的工具和拦截，给任务首条提示加几句；别家的 Agent 没有这些，不提。"""
        return [T('先用待办工具列计划。'),
                T('派子代理时按子活儿挑模型：查找、汇总、机械改动用 haiku，常规编码和测试用 sonnet，难的设计和排查才用 opus。'),
                T('读被拦的路径时，Claude Code 自己的权限拦截也一样走 `tasks.py grant` 申请，别换路去读。')]

    def stream(self, tk, t): return Passthrough()

    def usage(self, tk):
        """订阅额度：只读服务存的快照（tasks.quota()，Claude 每轮的 rate_limit_event 写的）。过了刷新时间的窗口不算。"""
        import time
        q, now, ws = tk.quota(), time.time(), []
        for k, n in (("five_hour", T('5 小时')), ("seven_day", T('7 天'))):
            w = (q.get("windows") or {}).get(k)
            if not w or (w.get("resetsAt") and w["resetsAt"] <= now): continue
            u = 1 if w.get("status") == "rejected" else (w.get("utilization") or 0)
            ws.append({"name": n, "left": max(0.0, min(1.0, 1 - u)), "resets_at": w.get("resetsAt") or None})
        return _usage(self, windows=ws, note="" if ws else T('还没有数据（任务跑起来后才有），或者窗口已经刷新'))


class Passthrough:
    trouble, quiet = "", False
    def feed(self, obj): return [obj]


# 智能体自己的钩子配置：全部转给 agent_hook.py，由它跑实例 claude-settings.json 里的同一套护栏
EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")


class ZCode:
    """智谱的 ZCode CLI。没有按规则的拒绝表，钩子坏了会放行，所以一定在沙箱里跑，并且核对钩子真的触发过、模型真的是要的那个。"""
    name, label = "zcode", "ZCode"
    discover = False   # 没有官方的列模型命令：要写配置才可用
    login_cmd = None    # 不自动发现，登录状态服务不查
    efforts = ("low", "medium", "high", "xhigh", "max")
    boxed = True
    fork = compact = budget = terminal = False
    caps = dict(NO_CAPS, oneshot=True, resume=True, shell_qualifier=True)   # 带限定的 shell 靠钩子按命令前缀拦；主控对话轮不支持（main 上就没有），text_stream 照实不标

    def __init__(self, conf=None): self.conf = conf or {}

    def tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

    def ready(self): return bool(self.conf.get("cmd")) and all(os.path.exists(x) for x in self.conf["cmd"] if x.startswith("/")) and bool(shutil.which("bwrap"))

    def home(self, tk, t): return os.path.join(tk.TASK_ROOT, "agents", str(t["id"]))

    def hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "zcode-hooks.log")

    def prepare(self, tk, t):
        """会话目录（每个任务一个，续接要用）。钩子配置和守则每次开工重写，进沙箱后只读。"""
        h = self.home(tk, t); cli = os.path.join(h, ".zcode", "cli")
        os.makedirs(cli, mode=0o700, exist_ok=True); os.chmod(h, 0o700); os.chmod(os.path.join(h, ".zcode"), 0o700)
        os.makedirs(os.path.dirname(self.hook_log(tk, t)), exist_ok=True)
        # 解释器写绝对路径，和 agy、Devin 的钩子外壳（agy_hook_cmd、devin_hook_cmd）同一规矩：按名字写 python3 会被排在 PATH 前面的假 python3 顶替
        hook = [{"matcher": "*", "hooks": [{"type": "command", "command": f"{shlex.quote(sys.executable)} {shlex.quote(os.path.join(tk.ROOT, 'hooks', 'agent_hook.py'))}", "timeoutMs": 60000}]}]
        tk.fsio.write(os.path.join(cli, "config.json"), json.dumps({
            "features": {"mcp": False, "subagent": False, "memory": False, "skill": False}, "memory": {"use": False},
            "plugins": {"enabled": False}, "skills": {"enabled": False}, "hooks": {"enabled": True, "events": {e: hook for e in EVENTS}}}))
        try:
            with open(tk.rules_for_task(t), encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
        except OSError: rules = ""
        tk.fsio.write(os.path.join(h, ".zcode", "AGENTS.md"), rules)
        if not os.path.exists(self.hook_log(tk, t)): tk.fsio.write(self.hook_log(tk, t), "")
        return h

    def reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

    def binds(self, tk, t):
        """沙箱里另外挂的：会话目录可写，里面的钩子配置和守则只读；共用的构建缓存可写（只给沙箱里的智能体用）。"""
        h = self.prepare(tk, t); log = self.hook_log(tk, t)
        a = ["--bind", h, h, "--bind", log, log]   # 钩子账在任务目录（箱里目录只读）：只把这一份文件绑回去给箱里的钩子追加，任务命令改不了别的
        for p in (os.path.join(h, ".zcode", "cli", "config.json"), os.path.join(h, ".zcode", "AGENTS.md")): a += ["--ro-bind", p, p]
        for p in self.conf.get("write") or []:
            p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
        return a

    def env(self, tk, t):
        g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
        n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
        deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
        e = {"GIT_AUTHOR_NAME": n, "GIT_AUTHOR_EMAIL": m, "GIT_COMMITTER_NAME": n, "GIT_COMMITTER_EMAIL": m, "YB_HOOK_LOG": self.hook_log(tk, t), "YB_HOOK_LIMIT": "40",
             "YB_ROLE_DENY": ",".join(deny)}
        return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

    def command(self, tk, t, prompt, resume, fork, box):
        if not box: raise RuntimeError(T('{0} 只在沙箱里跑，沙箱没搭成', self.label))
        os.makedirs(os.path.dirname(self.hook_log(tk, t)), exist_ok=True)
        tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
        bf = os.path.join(tk.tdir(t["id"]), "box.json")
        tk.fsio.write(bf, json.dumps({"argv": box, "home": self.home(tk, t)}))
        if len(prompt.encode()) > 100000:   # 提示只能走命令行参数，单个参数有上限
            pf = os.path.join(tk.tdir(t["id"]), "prompt.md"); tk.fsio.write(pf, prompt)
            prompt = T('[长任务] 任务说明在 {0}，先整份读完再开工，按它做。', pf)
        if prompt.startswith("-"): prompt = "\n" + prompt
        cmd = list(self.conf["cmd"]) + ["--box", bf, "--model", t.get("model") or self.conf["model"], "--reasoning", t.get("effort") or "high",
                                        "--", "--output-format", "stream-json", "--mode", "yolo"]
        deny = permcaps.native_deny_tools(tk.roles().get(t.get("role") or "", {}).get("deny") or [])   # 能力名、组名翻成工具名，原生才认
        if deny: cmd += ["--disallowed-tools", ",".join(deny)]
        if resume: cmd += ["--resume", t["session_id"]]
        return cmd + ["-p", prompt], ""

    def usage(self, tk):
        return _usage(self, note=T('ZCode 没有查剩余额度的命令；本地只记了每次请求用掉的 token，不知道套餐上限'))

    def stream(self, tk, t): return ZStream(t.get("model") or self.conf.get("model"), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))


def _claude_stream_text(text, start=False):
    """别家智能体的增量文字翻成 Claude stream-json 的流式事件；bridge 只认这一种形状。"""
    out = []
    if start: out.append({"type": "stream_event", "event": {"type": "message_start"}})
    if text: out.append({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}})
    return out


class ZStream:
    """ZCode 的 NDJSON → Claude 的 stream-json 形状。trouble 非空就该停：钩子没触发、模型不对、超了请求上限。"""
    quiet = True
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.buf, self.trouble, self.requests = "", "", "", 0
        self.stream_open = False

    def feed(self, o):
        if not isinstance(o, dict): return []
        out, p, typ = [], o.get("payload") or {}, o.get("type")
        if not self.sid and o.get("sessionId"):
            self.sid = o["sessionId"]; out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        if p.get("type") == "model_request_started":
            self.requests += 1
            if p.get("modelId") != self.model: self.trouble = T('要的模型是 {0}，实际用了 {1}', self.model, p.get('modelId'))
            elif self.requests > self.max: self.trouble, self.trouble_kind = T('模型请求超过 {0} 次', self.max), 'agent'   # 请求跑超是这家自己没出息：换家算它的成绩（switched）；别的 trouble（钩子没触发、模型不对、崩了）是基础设施，不算
        elif typ == "model.streaming":
            if p.get("kind") == "text_delta" and (p.get("delta") or ""):
                out += _claude_stream_text(p.get("delta") or "", not self.stream_open)
                self.stream_open = True
                self.buf += p.get("delta") or ""
            elif p.get("kind") in ("text_end", "finish"):
                if self.buf:
                    out.append(self._msg({"type": "text", "text": self.buf})); self.buf = ""
                self.stream_open = False
        elif typ == "tool.updated":
            if p.get("kind") == "scheduled": out.append(self._msg({"type": "tool_use", "name": p.get("toolName"), "input": p.get("input") or {}}))
            elif p.get("kind") == "result" and not self._hooked(): self.trouble = T('护栏钩子一次都没触发')
        elif typ == "result":
            u, c = o.get("usage") or {}, (o.get("projection") or {}).get("contextUsed") or 0
            out.append({"type": "result", "result": o.get("response") or "", "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                        "usage": {"iterations": [{"input_tokens": c}]},
                        "agent_usage": {"requests": u.get("modelRequestCount") or 0, "input": u.get("inputTokens") or 0,
                                        "cached": u.get("cacheReadTokens") or 0, "output": u.get("outputTokens") or 0}})
        return out

    def _msg(self, b): return {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [b]}}

    def _hooked(self):
        """钩子账里要有这一轮真写下的结构化 GUARD 触发记录；空文件、垃圾字节、被截断/改坏的行都不算。"""
        try:
            with open(self.hook_log, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if _agy_hook_row(line, "GUARD"): return True
            return False
        except OSError: return False


# ---------- Antigravity CLI（agy） ----------
# agy 的原生工具名只经 permcaps 的能力映射归一；实例护栏仍吃 Claude 形状。映射表外的名字一律拦，配置不再能把私有名字塞进来。
AGY_TOOLS = permcaps.native_tool_map("agy")
AGY_KEYS = {"Bash": {"CommandLine": "command"}, "Write": {"Content": "content"}, "Edit": {"Target": "old_string", "Replacement": "new_string"}}
AGY_PATH = ("Path", "AbsolutePath", "TargetFile", "FilePath", "File")
AGY_PATH_KEYS = AGY_PATH + ("notebook_path",)
AGY_FILE_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit")   # 归一成 Claude 形状的文件类工具：读写走同一套路径护栏
AGY_DOTDIRS = (".agents", ".agent", "_agents", "_agent")   # agy 从工作目录往上到仓库根找这些目录里的配置：另一份同名钩子写 enabled false 就能关掉我们的（实测）
FOREIGN_DIRS = AGY_DOTDIRS + (".devin",)   # agy、Devin 会一并加载的上级配置目录：里面的钩子能关掉服务的，或者在本机直接跑、不过护栏
HOOK_LOG_TARGET_MAX = 500


def _agy_config_hashes(ws):
    """工作区里 agy 会认的配置目录下全部文件的 {相对路径: sha256}；任何一级是软链接返回 None。"""
    got = {}
    for d in AGY_DOTDIRS:
        p = os.path.join(ws, d)
        if os.path.islink(p): return None
        for root, dirs, files in os.walk(p):
            for n in dirs + files:
                if os.path.islink(os.path.join(root, n)): return None
            for n in files:
                f = os.path.join(root, n)
                with open(f, "rb") as h: got[os.path.relpath(f, ws)] = hashlib.sha256(h.read()).hexdigest()
    return got


def _agy_config_digest(files):
    """一份配置文件哈希表的稳定指纹：路径和内容差一个字节都不同。"""
    return hashlib.sha256(json.dumps(files or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


_WFPATH = []


def _wfpath():
    """同目录的 wfpath.py 按文件路径取一次（heredoc 正文的判法在那里，跟各护栏共用一份）；读不到返回 None，调用方按切不开处理。"""
    if not _WFPATH:
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wfpath.py")
            spec = importlib.util.spec_from_file_location("yb_agents_wfpath", path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _WFPATH.append(m)
        except Exception: _WFPATH.append(None)
    return _WFPATH[0]


def _cut_heredocs(s):
    """把一条命令文字切成 (要判的命令文字, 各个 heredoc 的正文)：判法只有一份（wfpath.cut_heredocs，各护栏共用）。
    实例的 wfpath.py 读不到就当切不开，整段照判。"""
    w = _wfpath()
    return w.cut_heredocs(s) if w else (str(s or ""), [])


def _agy_bash_refs_config(command):
    """Bash 命令里有没有提到 agy 的配置目录。agy 干活不需要读它；写法五花八门，提到就按不能改拦下。
    heredoc 的正文是交给程序的话（交回里常贴 ls 的输出），不是 shell 的引号串：先剥掉（_cut_heredocs），只判命令本身——命令行照旧切词，
    正文里的撇号（don't）不让命令变成切不开，正文里出现配置目录的名字也不算提到。
    剥不掉的（没有结束标记、bash 会展开的、交给 bash 这类拿标准输入当程序跑的命令的）整条照判：正文交给 bash 跑时引号拼出来的写法（'.ag'ents）也拦。"""
    s = _cut_heredocs(command)[0]
    if any(d in s for d in AGY_DOTDIRS): return True
    try: parts = shlex.split(s)
    except ValueError: return True   # 命令切不开就往严的方向按提到配置目录拦；误判只是拒绝
    for tok in parts:
        tok = re.sub(r"^\d*>>?", "", tok)
        if any(p in AGY_DOTDIRS for p in os.path.normpath(tok).split(os.sep)): return True
    return False


def _git_marker(ws):
    """ws 或它的上级里有没有 .git：(有, 查这件事本身出的错)。只用文件系统事实，不看 git 的提示文字。"""
    d = os.path.realpath(ws)
    while True:
        try:
            os.lstat(os.path.join(d, ".git")); return True, ""
        except FileNotFoundError: pass
        except OSError as e: return False, f"cannot check .git under {d}: {e.strerror or type(e).__name__}"
        up = os.path.dirname(d)
        if up == d: return False, ""
        d = up


def repo_root(ws):
    """git 工作区的根：(根, 错误)。rev-parse 退出码加 .git 存在性一起判：成功才是仓库；128 且上下都没有 .git 才按不是仓库；其余都按出错拒绝。"""
    try: r = subprocess.run(["git", "-C", ws, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    except OSError as e: return "", f"git rev-parse could not run ({e.strerror or type(e).__name__})"
    if r.returncode == 0 and r.stdout.strip(): return os.path.realpath(r.stdout.strip()), ""
    marker, merr = _git_marker(ws)
    if merr: return "", merr
    detail = (r.stderr or r.stdout or "").strip()
    if r.returncode == 128 and not marker: return "", ""
    return "", f"git rev-parse failed (exit {r.returncode}): {detail or 'no output'}"


def _instance_root_from_env():
    """FCB_CONFIG 推出实例根目录；没有这份环境就是不是服务的一轮，返回空串。"""
    cfg = os.environ.get("FCB_CONFIG") or ""
    if not cfg: return ""
    return os.path.realpath(os.path.dirname(os.path.realpath(os.path.expanduser(cfg))))


def _agy_scan_to_boundary(ws, boundary):
    """扫 ws 的上级到 boundary（含 boundary）里的 agy 配置目录。ws 自己的配置由开工前核对，不在这里算外来。"""
    d = os.path.dirname(ws)
    while _under(d, boundary):
        for n in AGY_DOTDIRS:
            if os.path.lexists(os.path.join(d, n)): return os.path.join(d, n)
        if d == boundary: break
        up = os.path.dirname(d)
        if up == d: break
        d = up
    return ""


def agy_foreign_above(ws, inst_root=""):
    """ws 上级的别人的 agy 配置目录：(命中的路径, git 错误)。agy 会一并加载这些配置。
    在 git 仓库里查到仓库根；不在仓库里只查到实例根（含实例根），不再往上碰主人自己的全局配置。实例根由服务给，
    外壳里没有时从初始环境 FCB_CONFIG 推；既不归仓库也不归实例的临时目录不在这里扫（零工具单轮另有 foreign_above 查到根）。"""
    ws = os.path.realpath(ws)
    top, err = repo_root(ws)
    if err: return "", err
    if top: return _agy_scan_to_boundary(ws, top), ""
    inst = os.path.realpath(inst_root) if inst_root else _instance_root_from_env()
    if not inst or not _under(ws, inst): return "", ""
    return _agy_scan_to_boundary(ws, inst), ""


def foreign_above(ws):
    """ws 的每一级上级（一直查到根）里有没有 agy、Devin 会一并加载的配置目录，有就返回它的路径。
    给实例目录外的临时工作区用（零工具单轮）：上级不一定属于主人，别人放的 .agents、.devin 不能让它加载。ws 自己由适配器开工前查。"""
    d = os.path.realpath(ws)
    while True:
        for n in FOREIGN_DIRS:
            if os.path.lexists(os.path.join(d, n)): return os.path.join(d, n)
        up = os.path.dirname(d)
        if up == d: return ""
        d = up


ZERO_WRAP = 2.0   # 判出、超时以后最多再等这么多秒就返回：杀完整组就走，不等管道 EOF（逃出去的后代可能一直攥着管道）
ZERO_MAX_OBJECT = 8 * 1024 * 1024   # 零工具单轮里一个事件的最大字节数：超过还没闭合按读不懂停下


# 零工具单轮的看护进程（子收养）。把自己登记成 child subreaper：被测程序的后代成了孤儿（父进程死了）都归它，setsid 出去的也一样，它逐个杀掉。
# 不用 PID 命名空间：命名空间里程序记下的进程号是 2、3、4，外面的脚本照着号核对、收尾会杀到别的进程（派工沙箱里 2 号就是智能体自己的运行时）。
_FENCE = r"""
import ctypes, os, signal, sys, time
libc = ctypes.CDLL(None, use_errno=True)
libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
if libc.prctl(36, 1, 0, 0, 0) != 0:   # PR_SET_CHILD_SUBREAPER: without it the tested program is not started
    sys.stderr.write("child subreaper unavailable: %s\n" % os.strerror(ctypes.get_errno())); sys.exit(126)
libc.prctl(1, signal.SIGKILL, 0, 0, 0)   # PR_SET_PDEATHSIG: the supervisor leaves with the thread that started it
report, cmd = int(sys.argv[1]), sys.argv[2:]
pid = os.fork()
if pid == 0:
    os.setsid()   # own session and process group: the guard kills this group without touching the supervisor or itself
    try: os.execvp(cmd[0], cmd)
    except OSError: os._exit(127)
try:
    os.write(report, str(pid).encode("ascii"))
finally: os.close(report)
_, status = os.waitpid(pid, 0)   # clean up only after the tested program is gone (finished or killed)
def kids():
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == pid: continue
        try: ppid = int(open("/proc/%s/stat" % d, "rb").read().rpartition(b")")[2].split()[1])
        except (OSError, ValueError, IndexError): continue
        if ppid == os.getpid(): out.append(int(d))
    return out
def reap():
    while True:   # collect zombies; leave when there is nothing left to collect
        try:
            if not os.waitpid(-1, os.WNOHANG)[0]: return
        except ChildProcessError: return
quiet, end = 0, time.time() + 1.5
while quiet < 2 and time.time() < end:   # kill until two passes in a row find nobody: setsid runaways and SIGTERM-ignorers die here
    ks = kids()
    for k in ks:
        try: os.kill(k, signal.SIGKILL)
        except OSError: pass
    reap()
    quiet = 0 if ks else quiet + 1
    if ks: time.sleep(0.02)
os._exit(os.waitstatus_to_exitcode(status) & 255)
"""


def _fenced(cmd, report_fd):
    """零工具单轮的起法：Linux 上经看护进程起（看护再起被测程序，标准输入输出原样接过来），返回 (命令, 要留给看护的文件描述符)；
    别的系统没有 /proc 和 prctl，原样返回，只靠进程组。"""
    if not (sys.platform.startswith("linux") and os.path.isdir("/proc")): return list(cmd), ()
    return [sys.executable, "-c", _FENCE, str(report_fd), *cmd], (report_fd,)


def _own_pgid():
    """我们自己所在的进程组号；问不到给 -1（和任何进程组都不等）。"""
    try: return os.getpgid(0)
    except OSError: return -1


def _kill_group(pgid):
    """杀一个进程组（SIGKILL；零工具单轮停的是不可信程序，不给 SIGTERM 处理器跑的机会）。要杀的组就是我们自己所在的组时不杀、返回 False：
    宁可这一轮按失败交回，也绝不杀到护栏自己。组已经不在是收尾的正常抢尾；别的错误交给调用方写进失败原因。"""
    if not pgid or pgid == _own_pgid(): return False
    try: os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError: pass
    return True


def _kids_of(pid):
    """/proc 里父进程是 pid 的进程号。/proc 整个读不到不是“没有孩子”：交给调用方写进失败原因。"""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit(): continue
        try: ppid = int(open("/proc/%s/stat" % d, "rb").read().rpartition(b")")[2].split()[1])
        except (OSError, ValueError, IndexError): continue
        if ppid == pid: out.append(int(d))
    return out


class _JsonObjects:
    """把别家智能体的标准输出切成一个个 JSON 对象：只认空白隔开的 {} 对象，按括号和引号配对找边界，对象一闭合就交出去，不等换行。
    别的都算读不懂（reason 非空）：对象之间出现了别的字符、闭合了但不是合法 JSON、一个对象超过上限还没完、输出到一半就断了。"""

    def __init__(self, cap=ZERO_MAX_OBJECT):
        self.cap, self.buf, self.pos, self.start, self.depth, self.in_str, self.esc, self.reason = cap, "", 0, 0, 0, False, False, ""

    def _closed(self):
        """从 pos 往后扫，扫到当前对象闭合返回 True，buf 用完返回 False（状态留着，下一段接着扫）。"""
        n = len(self.buf)
        while self.pos < n:
            c = self.buf[self.pos]
            if self.in_str:
                if self.esc: self.esc = False
                elif c == "\\": self.esc = True
                elif c == '"': self.in_str = False
            elif c == '"': self.in_str = True
            elif c in "{[": self.depth += 1
            elif c in "}]":
                self.depth -= 1
                if self.depth == 0: return True
            self.pos += 1
        return False

    def push(self, text):
        """喂一段新文本。返回 (这一段里切出来的对象, 读不懂的原因)；原因非空以后不再切。"""
        self.buf += text
        objs = []
        while not self.reason:
            if self.depth == 0:
                n = len(self.buf)
                while self.pos < n and self.buf[self.pos] in " \t\r\n": self.pos += 1
                if self.pos >= n: self.buf, self.pos = "", 0; break   # 到现在只有空白
                if self.buf[self.pos] != "{":
                    self.reason = tr("agents.zero_bad_head", head=safe_display(self.buf[self.pos:], 48)); break
                self.start, self.depth, self.pos = self.pos, 1, self.pos + 1
            if not self._closed():   # 这个对象还没完：留着，等下一段
                if len(self.buf) - self.start > self.cap: self.reason = tr("agents.zero_too_long", cap=self.cap)
                break
            try: o = json.loads(self.buf[self.start:self.pos + 1])
            except ValueError: self.reason = tr("agents.zero_bad_json")
            else:
                objs.append(o)
                self.buf, self.pos, self.depth = self.buf[self.pos + 1:], 0, 0
        return objs, self.reason

    def finish(self):
        """输出结束了：还剩半个对象就是读不懂。"""
        if not self.reason and self.depth: self.reason = tr("agents.zero_truncated", tail=safe_display(self.buf[self.start:], 48))
        return self.reason


def zero_launch(cmd, stdin, env, feed, cwd, limit, agent=""):
    """零工具单轮的起进程和读流，服务进程（复盘、旁听）和任务进程（验收判断）共用这一份。
    围栏：被测程序用 start_new_session 起（Linux 上经看护进程，见 _FENCE），自成进程组；它起的子进程跟着死，setsid 出去的成了孤儿归看护进程，逐个杀掉。
    边读边判：标准输出切成一个个 JSON 对象，对象一闭合就交给适配器判，不等换行；适配器一判出不对（模型不对、有一步工具没经过护栏、
    请求超限），或者输出读不懂（不是 JSON、超长没完、半截就断），就在读到的地方动手停它。不等管道 EOF：判出、超时以后最多再等 ZERO_WRAP 秒就返回。
    杀进程组之前先核对那不是我们自己所在的组（_kill_group）：是自己的组就不杀它，只按进程号结束被测程序和看护，这一轮按失败交回。
    读流自己管原始管道（os.read / os.close），每个读端只归一个线程关。输出只在内存里留最后一截。
    返回 (最后一个结果, 文本, 退出码, 输出尾巴)；起不来抛 OSError，判出不对、读不懂、超时抛 RuntimeError。"""
    in_r, in_w = os.pipe(); out_r, out_w = os.pipe(); err_r, err_w = os.pipe(); rep_r, rep_w = os.pipe()
    argv, keep = _fenced(cmd, rep_w)
    try:
        p = _spawn_group(argv, cwd=cwd, env=env, stdin=in_r, stdout=out_w, stderr=err_w, pass_fds=keep)
    except BaseException:
        for fd in (in_r, in_w, out_r, out_w, err_r, err_w, rep_r, rep_w):
            try: os.close(fd)
            except OSError: pass
        raise
    for fd in (in_r, out_w, err_w, rep_w): os.close(fd)   # 这几端是交给看护和被测程序的
    for fd in (in_w, out_r, err_r): os.set_blocking(fd, False)   # 读、写都先 select 再做：线程最多等一个轮询间隔就看得到 stop
    tail, err, last, why, target = bytearray(), bytearray(), [], [], [0]
    stop = threading.Event()
    def kill_pid(pid):
        """按进程号结束一个进程（我们自己除外）：组杀不到它时用。进程已经退出是收尾的正常抢尾；别的错误交给 kill() 写进失败原因。"""
        if pid and pid != os.getpid():
            try: os.kill(pid, signal.SIGKILL)
            except ProcessLookupError: pass
    def kill():
        """杀被测程序那一组（它自己 setsid 过的组；组号没报上来就先找看护的孩子），再按进程号补一刀（它自己又换过组时组杀不到它）。
        看护进程留着：被测程序一死，它那些成了孤儿的后代（setsid 出去的也是）归看护，由看护逐个杀掉，所以这里不动看护。
        要杀的组就是我们自己所在的组时不杀它，记成失败：绝不杀到护栏自己那一组。杀不动也不是清干净了：同样记成失败。"""
        try:
            pg = target[0]
            if not pg:   # 组号没报上来：看护的孩子就是被测程序
                for kid in _kids_of(p.pid):
                    if not _kill_group(kid): why.insert(0, tr("agents.zero_own_group", pgid=kid))   # 记在最前面：这一轮没跑成的原因就是它
                    kill_pid(kid)
                return
            if not _kill_group(pg): why.insert(0, tr("agents.zero_own_group", pgid=pg))
            kill_pid(pg)
        except OSError as e:
            why.insert(0, tr("agents.zero_kill_failed", error=e))
    def pipe_failed(stream, error):
        """管道读写自己出错：不是 EOF，也不是对端正常离场；这一轮按没跑成交回。"""
        if stop.is_set(): return
        why.append(tr("agents.zero_pipe_error", agent=agent, stream=stream, error=error))
        kill(); stop.set()
    def feed_in():
        """提示交给被测程序就关写端（读到 EOF 才开工的程序等着它）。写端只归这个线程关。"""
        data = stdin.encode("utf-8")
        try:
            while data and not stop.is_set():
                if not select.select([], [in_w], [], 0.1)[1]: continue
                try: n = os.write(in_w, data[:65536])
                except BlockingIOError: continue
                data = data[n:]
        except BrokenPipeError: pass   # 对面不读就关了管道：它交回什么由读端判，提示写端不卡住这边
        except OSError as e: pipe_failed("stdin", e)
        finally:
            try: os.close(in_w)
            except OSError: pass
    def judge():
        """读线程：读到就切、切出来就判，判出不对就在这里动手，不交回调用线程；输出读不懂也按不对处理。读端只归这个线程关。"""
        dec, objs = codecs.getincrementaldecoder("utf-8")(), _JsonObjects()
        def stop_with(reason):
            why.append(reason); kill(); stop.set()
        try:
            while not stop.is_set():
                if not select.select([out_r], [], [], 0.1)[0]: continue
                try: data = os.read(out_r, 65536)
                except BlockingIOError: continue
                if not data:   # 输出完了：解码器里还剩半个字、或者还剩半个对象，都是读不懂
                    try: text = dec.decode(b"", True)
                    except UnicodeDecodeError: return stop_with(tr("agents.zero_unreadable", agent=agent, why=tr("agents.zero_bad_utf8")))
                    bad = objs.push(text)[1] or objs.finish()
                    if bad: return stop_with(tr("agents.zero_unreadable", agent=agent, why=bad))
                    return
                tail.extend(data); del tail[:-1500]
                try: text = dec.decode(data)
                except UnicodeDecodeError: return stop_with(tr("agents.zero_unreadable", agent=agent, why=tr("agents.zero_bad_utf8")))
                xs, bad = objs.push(text)
                if bad: return stop_with(tr("agents.zero_unreadable", agent=agent, why=bad))
                for o in xs:
                    for x in feed.feed(o):
                        if x.get("type") == "result": last[:] = [x]
                    if feed.trouble: why.append(feed.trouble); kill(); stop.set(); return
        except OSError as e: pipe_failed("stdout", e)
        finally:
            try: os.close(out_r)
            except OSError: pass
    def drain():
        """标准错误只留最后一截，写进没跑成的原因。读端只归这个线程关。"""
        try:
            while not stop.is_set():
                if not select.select([err_r], [], [], 0.1)[0]: continue
                try: data = os.read(err_r, 65536)
                except BlockingIOError: continue
                if not data: return
                err.extend(data); del err[:-2000]
        except OSError as e: pipe_failed("stderr", e)
        finally:
            try: os.close(err_r)
            except OSError: pass
    judge_th = threading.Thread(target=judge, daemon=True)
    others = [threading.Thread(target=feed_in, daemon=True), threading.Thread(target=drain, daemon=True)]
    for t in [judge_th] + others: t.start()
    try:
        if rep_w in keep:   # 看护 fork 完就把被测程序的进程号（也是它那一组的组号）报上来；报不上来不能当围栏边界已经确认
            report_bad = False
            try:
                if select.select([rep_r], [], [], 2.0)[0]: target[0] = int(os.read(rep_r, 64) or 0)
            except (OSError, ValueError): report_bad = True
            if report_bad or not target[0]: why.append(tr("agents.zero_report_missing", agent=agent))
        else: target[0] = p.pid   # 没有看护进程的系统：被测程序自己开了新会话，进程号就是组号
        judge_th.join(limit)
        if judge_th.is_alive(): why.append(tr("tasks.zero_timeout", agent=agent, minutes=int(limit // 60)))
    finally:
        try: os.close(rep_r)
        except OSError: pass
        stop.set()
        kill()   # 判出、超时、读不懂、读完了都清一遍：钩子、工具起的子进程不能留下来接着用马上要删的工作区
        try: p.wait(timeout=ZERO_WRAP / 2)
        except subprocess.TimeoutExpired: p.kill()   # 看护没在时限里收完场：不再等它，也不去等管道 EOF
        for t in [judge_th] + others: t.join(ZERO_WRAP / 6)
    if why: raise RuntimeError(why[0])
    rc = p.poll()
    return (last[0] if last else None), "", (rc if rc is not None else -1), tail.decode("utf-8", "replace") + err.decode("utf-8", "replace")[-300:]


def zero_turn(tk, choice, prompt, schema=None):
    """别家智能体的零工具单轮：复盘、旁听、验收判断这类把不可信材料交给模型一次性判断的用途只许走这里，不走带工具的对话轮或任务轮。
    服务进程（bridge_turns.zero_agent_turn：复盘、旁听）和任务进程（tasks_run.zero_agent_turn：验收判断）共用这一份：开工前的核对、工作区、
    命令、环境、起进程和边读边判（zero_launch）都在这里；内置适配器不经这里（它用自己的官方零工具参数）。
    不续会话；工作目录是实例目录外新建的空目录（用完就删），上级不一定属于主人，有别人的智能体配置就不起它；
    适配器的 zero_chat 出命令（不自动批准工具），zero_env 让钩子拒绝一切工具调用；环境不带主人身份。
    schema（旁听、验收判断要的结构）只交给能力表里声明了 structured_output 的一家，不在这里绕过 default_for 点名没有的一家。
    返回 (最后一个结果, 文本)；没跑成抛 RuntimeError，原因是可以给人看的一句话。带了 schema 的轮，文本是结果里 structured_output 的 JSON：
    没有它（老版本不理约束、只回散文）就交回空文本，不把没受 schema 约束的话当 JSON 给调用方；不带 schema 的轮照旧交回它的回话。"""
    name = choice["agent"]
    cls = AGENTS.get(name)
    if not cls: raise RuntimeError(f"{name} has no zero-tool one-shot capability")
    info = profile(tk._me(), name, probe=False, bootstrap=False)
    if not info.get("usable"): raise RuntimeError(info.get("why") or f"{name} is not usable")
    caps = caps_of(cls, info.get("conf") or {})
    if not caps.get("no_tools"): raise RuntimeError(f"{name} has no zero-tool one-shot capability")
    if schema and not caps.get("structured_output"):
        raise RuntimeError(tr("agents.no_capability", label=getattr(cls, "label", name), capability="structured_output"))
    ag = cls(info.get("conf") or {})
    if not callable(getattr(ag, "zero_chat", None)): raise RuntimeError(f"{name} adapter has no zero-tool one-shot entry")
    model, effort = choice.get("model") or "", choice.get("effort") or ""
    if why := tk.rules_fit(name): raise RuntimeError(why)   # 跟主控对话轮同一个核对、同一份数据（主控聊天的规则文件）：装不下就不起它
    limit = float(tk.CFG.get("claude_timeout_min", 40)) * 60
    with tempfile.TemporaryDirectory(prefix="yonty-zero-") as ws:
        up = foreign_above(ws)   # 工作区在实例目录外，上级不一定属于主人：上级里有别家智能体的配置就不起它
        if up: raise RuntimeError(f"the workspace {ws} has a foreign agent config above it ({up}), not starting {name}")
        hl = os.path.join(ws, "hook.log")
        cmd, stdin, why = ag.zero_chat(tk, ws, prompt, model, effort, tk.rules_for(role="主控"), hl, schema)
        if why: raise RuntimeError(why)
        env = dict(tk.hook_env(False, False, ""), **ag.zero_env(model, hl))
        if not (name == "agy" and schema and ag.transport() != "acp"): env.pop("YB_AGY_SCHEMA", None)   # 外部继承来的不许漏进非带 schema 的轮
        try: out, text, rc, tail = zero_launch(cmd, stdin, env, ag.chat_stream(model, hl, 80), ws, limit, name)
        except OSError as e: raise RuntimeError(f"{name} did not start: {e}")
    if not out or out.get("is_error") or rc: raise RuntimeError((tail or "")[-300:] or f"{name} exit code {rc}")
    if schema:
        so = out.get("structured_output")
        return out, json.dumps(so, ensure_ascii=False) if isinstance(so, dict) else ""
    return out, (text or out.get("result") or "").strip()


def _same_json_value(a, b):
    """两个 JSON 值是不是同一个：类型不同就算不同，对象不看键的顺序。"""
    if type(a) is not type(b): return False
    if isinstance(a, dict): return a.keys() == b.keys() and all(_same_json_value(a[k], b[k]) for k in a)
    if isinstance(a, list): return len(a) == len(b) and all(_same_json_value(x, y) for x, y in zip(a, b))
    return a == b


def _merge_aliases(args, keymap):
    """按 keymap 归一参数名。同一个含义出现两种写法时，值相同才收；值不同返回冲突键，不能让护栏看一个、执行另一个。"""
    out, conflict = {}, []
    for k, v in args.items():
        dst = keymap.get(k, k)
        if dst in out:
            if _same_json_value(out[dst], v): continue
            conflict.append(dst)
        else:
            out[dst] = v
    return out, sorted(set(conflict))


def _agy_keymap(tool):
    keys = dict(AGY_KEYS.get(tool) or {})
    if tool in AGY_FILE_TOOLS:
        for k in AGY_PATH_KEYS: keys[k] = "file_path"
    return keys


def _agy_backmap(tool, args):
    """Claude 参数名换回 agy 参数名。路径按本次事件里实际用的写法换；别名碰撞已经在归一时拦掉。"""
    back = {v: k for k, v in (AGY_KEYS.get(tool) or {}).items()}
    if tool in AGY_FILE_TOOLS:
        back["file_path"] = "file_path" if "file_path" in args else next((k for k in AGY_PATH_KEYS if k in args), "Path")
    return back


def _hook_target_text(tool, args):
    """日志里记下的被判对象：Bash 是命令，文件工具是路径，别的工具是要紧参数的一行 JSON。截断；控制字符由 JSON 转义。"""
    if tool == "Bash": v = args.get("command")
    elif tool in AGY_FILE_TOOLS: v = args.get("file_path")
    else: v = args
    if not isinstance(v, str):
        try: v = _canonical(v)
        except (TypeError, ValueError, RecursionError): v = str(v)
    return v[:HOOK_LOG_TARGET_MAX] + ("…" if len(v) > HOOK_LOG_TARGET_MAX else "")


def _agy_fingerprint(tool, raw):
    """权限核对用的完整指纹：工具名加完整 rawInput，JSON 键排序、无空白；键顺序不同不算改参数，内容差一个字节都不同。"""
    obj = {"tool": str(tool or ""), "rawInput": raw}
    _finite_json(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def _write_agy_hook_log(path, step, model, tool, decision, target, fp, why="", source=""):
    """agy 钩子账：一行一个 JSON，模型名、命令里的换行和控制字符都转义，不能靠换行伪造一条记录；fp 是完整参数的指纹，target 只是给人看的截断摘要。拒绝的原因写在 why；source 标出不是钩子当场判的来源。"""
    row = {"tag": "AGY", "step": str(step or ""), "model": str(model or ""), "tool": str(tool or ""), "decision": decision, "target": target[:HOOK_LOG_TARGET_MAX + 1], "fp": str(fp or "")}
    if why: row["why"] = str(why)
    if source: row["source"] = str(source)
    with open(path, "a", encoding="utf-8") as f: f.write(_canonical(row) + "\n")


AGY_DECISION_MAX = 2 * 1024 * 1024   # 一条钩子判定上报的硬上限：钩子入口自己的事件上限是 1 MiB


def _peer_pid(conn):
    """Unix 套接字对端的进程号；不是同一个用户的连接不认。"""
    if hasattr(socket, "SO_PEERCRED"):
        try: pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        except OSError: return None
        return pid if uid == os.getuid() else None
    if sys.platform == "darwin":
        try: return struct.unpack("i", conn.getsockopt(0, 0x002, 4))[0]
        except OSError: return None
    return None


def _process_kids():
    """/proc 的父进程 → 子进程表。读不到的单个进程跳过；/proc 本身不可用返回空表（身份核对会失败关闭）。"""
    kids = {}
    try: names = os.listdir("/proc")
    except OSError: return kids
    for x in names:
        if not x.isdigit(): continue
        try:
            with open(f"/proc/{x}/stat", "rb") as f: ppid = int(f.read().rpartition(b")")[2].split()[1])
        except (OSError, ValueError, IndexError): continue
        kids.setdefault(ppid, []).append(int(x))
    return kids


def _in_process_tree(pid, root):
    """pid 是不是 root 这一轮拉起的进程树里的进程。"""
    if not pid or not root: return False
    if pid == root: return True
    kids, seen, stack = _process_kids(), {root}, [root]
    while stack:
        cur = stack.pop()
        for x in kids.get(cur, []):
            if x == pid: return True
            if x not in seen:
                seen.add(x); stack.append(x)
    return False


def _is_agy_hook_process(pid):
    """对端是不是 agents.py 的 agy-hook 入口进程（再看进程树；光在树里的任意 Bash 不算）。"""
    try:
        parts = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
    except OSError: return False
    if len(parts) < 4 or parts[-1] != b"": return False
    args = [x.decode("utf-8", "replace") for x in parts if x]
    if len(args) != 3 or args[2] != "agy-hook": return False
    return os.path.realpath(args[1]) == os.path.realpath(__file__)


def _become_child_subreaper():
    """Linux 上让本进程收养这一轮里被遗弃的后代：后台进程 setsid 逃出进程组，也 still 会在父进程退出后落回这里。"""
    if not sys.platform.startswith("linux"): return
    try:
        import ctypes
        ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)   # PR_SET_CHILD_SUBREAPER
    except (AttributeError, OSError): pass


def _kill_orphaned_children():
    """清掉因 subreaper 落到本进程名下的孤儿后代；逐轮杀，后代再落回来再杀。只在本轮根进程收尾后调用。"""
    me = os.getpid()
    for _ in range(20):
        kids = _process_kids().get(me, [])
        if not kids: return
        for pid in kids:
            try: os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError): pass
            try: os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, OSError): pass
        time.sleep(0.02)


class _AgyDecisionService:
    """一轮 ACP 的钩子报告内存账。套接字报告只能加拒绝：deny 记下后同号、同指纹都拒；allow 只留作展示，绝不当放行依据。
    进程树和 argv 核对只是少收噪声，不是身份边界：同用户同进程树的进程分不出真假钩子，权限放行不能靠这份账。"""

    def __init__(self):
        self.rows, self.root, self.on_deny = [], 0, None   # on_deny：钩子报来一次拒绝时叫一声（外壳据此看 agy 被拒以后还动不动）
        self.dir = tempfile.mkdtemp(prefix="yb-agy-decisions-", dir="/tmp")   # AF_UNIX 路径最多一百来字节：不能跟这一轮可能很深的 TMPDIR
        self.path = os.path.join(self.dir, "decisions.sock")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try: self.sock.bind(self.path)
        finally: os.umask(old)
        self.sock.listen(32)
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self):
        while True:
            try: conn, _ = self.sock.accept()
            except OSError: return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _trusted(self, conn):
        pid = _peer_pid(conn)
        return bool(pid and _in_process_tree(pid, self.root) and _is_agy_hook_process(pid))

    def _valid(self, obj):
        if not isinstance(obj, dict): return False
        if set(obj) != {"v", "step", "model", "tool", "args", "rawInput", "decision", "reason", "fp", "rewrite"}: return False
        if obj.get("v") != 1 or obj.get("decision") not in ("allow", "deny") or not isinstance(obj.get("rewrite"), bool): return False
        if not all(isinstance(obj.get(k), str) for k in ("step", "model", "tool", "reason", "fp")): return False
        if not isinstance(obj.get("args"), dict) or not isinstance(obj.get("rawInput"), dict): return False
        try: return obj["fp"] == _agy_fingerprint(obj["tool"], obj["rawInput"])
        except (TypeError, ValueError, RecursionError): return False

    def _serve(self, conn):
        try:
            conn.settimeout(3)
            ok, data = False, b""
            if self._trusted(conn):
                while len(data) <= AGY_DECISION_MAX and not data.endswith(b"\n"):
                    part = conn.recv(65536)
                    if not part: break
                    data += part
                if len(data) <= AGY_DECISION_MAX and data.endswith(b"\n"):
                    try:
                        obj = _loads_strict(data[:-1].decode("utf-8"))
                        ok = self._valid(obj)
                        if ok:
                            self.rows.append({k: obj[k] for k in ("step", "model", "tool", "args", "rawInput", "decision", "reason", "fp", "rewrite")})
                            if obj["decision"] == "deny" and self.on_deny:
                                try: self.on_deny(self.rows[-1])
                                except Exception as e: log.warning("deny note for the shell failed: %s", type(e).__name__)   # 只是提醒外壳：报不成这一次就不推，钩子的拒绝本身不受影响
                    except (UnicodeDecodeError, ValueError, RecursionError): ok = False
            conn.sendall((b'{"ok":true}\n' if ok else b'{"ok":false}\n'))
        except OSError: pass
        finally:
            try: conn.close()
            except OSError: pass

    def row(self, step):
        """同一个调用号最近一次判定；没有是 None。"""
        hit = [r for r in self.rows if step and r.get("step") == step]
        return hit[-1] if hit else None

    def denied(self, step, fp):
        """同一个调用号、或同一份完整参数指纹，有没有在这一轮的内存账里拒过。"""
        return any(r.get("decision") == "deny" and ((step and r.get("step") == step) or (fp and r.get("fp") == fp)) for r in self.rows)

    def reset(self):
        """清空上一轮的判定记忆（常驻进程每轮开始前调）：旧调用号、旧指纹不串到下一轮。"""
        self.rows.clear()

    def close(self):
        try: self.sock.close()
        except OSError: pass
        try: os.unlink(self.path)
        except OSError: pass
        try: os.rmdir(self.dir)
        except OSError: pass


def _report_agy_decision(env, row):
    """钩子入口把这一次判定同步报给这一轮 ACP 外壳的内存账。ACP 里报不上就是这次钩子判拒；stream-json 没有这条通道。"""
    if env.get("YB_AGY_TRANSPORT") != "acp": return True
    path = env.get("YB_AGY_DECISION_SOCK") or ""
    if not path: return False
    try:
        data = (_canonical(dict(row, v=1)) + "\n").encode("utf-8")
        if len(data) > AGY_DECISION_MAX: return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(path)
            s.sendall(data)
            ans = b""
            while not ans.endswith(b"\n") and len(ans) < 1024:
                part = s.recv(1024)
                if not part: break
                ans += part
        try: return bool(_loads_strict(ans.decode("utf-8").strip()).get("ok"))
        except (UnicodeDecodeError, ValueError, AttributeError): return False
    except (OSError, ValueError, TypeError, RecursionError): return False


def _agy_hook_workspace(env):
    """agy 钩子这一轮的工作区：(路径判断用的 cwd, 能不能拿它核对 agy 报的 cwd)。
    生产上由服务写进 YB_AGY_WORKSPACE（任务轮是任务工作树，对话轮是这个会话自己的工作区）。没有这份环境时，只有钩子进程的 cwd
    是工作区配置目录（实测是 <工作区>/.agents）才能推出工作区；别的直接调用没有可靠基准，只判路径、不判 cwd 不一致。"""
    configured = str(env.get("YB_AGY_WORKSPACE") or "")
    if configured: return os.path.realpath(os.path.expanduser(configured)), True
    here = os.path.realpath(os.getcwd())
    if os.path.basename(here) in AGY_DOTDIRS: return os.path.realpath(os.path.dirname(here)), True
    return here, False


def _agy_reported_workspace(reported, workspace):
    """agy 报来的 cwd 归一成真实路径；相对路径按这轮的工作区算，不按钩子进程当时所在的目录算。
    写成 file:// 地址的（ACP 的 cwd 可以写成地址，file:///目录 或 file://localhost/目录）先还原成路径。"""
    r = re.sub(r"^file://(?:localhost)?(?=/)", "", str(reported or ""))
    return os.path.realpath(os.path.join(workspace, os.path.expanduser(r)))


def _agy_same_workspace(reported, workspace):
    """agy 报来的 cwd 和这一轮的工作区是不是同一个目录：同一个目录的不同写法算一致，不拒。
    先比真实路径（软链、尾斜杠、. 和 ..、开头多一个斜杠都归一）；写法还不同、但两边都是现成的目录时比设备号和 inode
    （挂载点的另一种写法、不区分大小写或 Unicode 写法的文件系统：按写法解析不出同一条真实路径，目录却是同一个）。
    子目录、上级目录、不存在的路径、指向文件的都不一致。"""
    want, got = os.path.realpath(workspace), _agy_reported_workspace(reported, workspace)
    if want == got: return True
    if not (os.path.isdir(got) and os.path.isdir(want)): return False   # 有一边不是现成的目录（子目录以外的写法、不存在的、指向文件的）：只认真实路径的比法
    a, b = os.stat(got), os.stat(want)   # 上一行刚确认是现成的目录，这里再出错就照常抛出：钩子入口按“护栏没跑成”拦下并写明原因
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _agy_hook_row(line, tag="AGY"):
    """一行结构化钩子账；不是 JSON、不是这套字段都不算。tag 是 "AGY" 时认 agy 的步号账，是 "GUARD" 时认实例护栏的触发账（ZCode 核对钩子真的跑过）。"""
    try: row = json.loads(line)
    except ValueError: return None
    if not isinstance(row, dict) or row.get("tag") != tag: return None
    if tag == "GUARD":
        if row.get("event") != "PreToolUse": return None
        if not all(isinstance(row.get(k), str) for k in ("tool", "target")): return None
        if not row.get("tool"): return None
        return row
    if tag != "AGY": return None
    if row.get("decision") not in ("allow", "deny"): return None
    if not all(isinstance(row.get(k), str) for k in ("step", "model", "tool", "target")): return None
    if "fp" in row and not isinstance(row.get("fp"), str): return None
    if "why" in row and not isinstance(row.get("why"), str): return None
    return row


def _agy_spill_steps(sid, gemini):
    """agy 当前会话自己落盘的工具输出目录：~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps（gemini 是已经解析过的 ~/.gemini 真实路径）。
    命令输出太长时 agy 把输出存进 steps/<步号>/output.txt，再让模型用 Read 读回来（#296）。会话号必须是干净的一层目录名：没有会话号、带分隔符、
    带上级目录的都算不出来，返回空串（调用方照旧拒）。"""
    if not isinstance(sid, str) or not sid or sid in (".", "..") or any(c and c in sid for c in (os.sep, os.altsep, "\x00")): return ""
    return os.path.join(gemini, "antigravity-cli", "brain", sid, ".system_generated", "steps")


def _agy_own_spill(fp, sid, gemini):
    """这个真实路径是不是当前会话 steps 目录里的工具输出落盘文件（只给 Read 用）。
    路径解析后还要在这个目录里，目录本身不算；steps 目录自己也按真实路径再核一遍（目录链上有软链指到别处的不算），
    所以 steps 里放着软链、指到登录凭据或别的会话的文件不放。别的会话、~/.gemini 下的其他文件都进不了这个目录，照旧拒。"""
    steps = _agy_spill_steps(sid, gemini)
    return bool(steps and fp != steps and _under(fp, steps) and os.path.realpath(steps) == steps)


_AGY_CRED_FALLBACK = (".claude", ".claude.json", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                      ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                      ".azure", ".aliyun", ".tccli", ".huaweicloud", ".google", ".boto", ".oci", ".terraform.d")


def _agy_credential_names():
    """wfpath 的那份凭据目录清单（读不到时用同口径的兜底表，只许多不许少）。"""
    w = _wfpath()
    return tuple(getattr(w, "CREDENTIAL_HOME_NAMES", None) or _AGY_CRED_FALLBACK)


def _agy_expand(cwd, p, env, real=True):
    """agy 给的路径按这一轮的工作区和环境里的 HOME 解析软链/家目录；real=True 返回真实路径，False 只做词法归一（判有没有从 ~/.gemini 里逃出去）。"""
    home = os.path.realpath(env.get("HOME") or os.path.expanduser("~"))
    s = str(p)
    if s == "~": s = home
    elif s.startswith("~/"): s = os.path.join(home, s[2:])
    else: s = os.path.expanduser(s)
    p2 = os.path.join(os.path.realpath(cwd) if not real else cwd, s)
    return os.path.realpath(p2) if real else os.path.normpath(p2)


def _agy_has_dotdot(p):
    return ".." in str(p).replace("\\", "/").split("/")


def _agy_gemini_root(env):
    return os.path.realpath(os.path.join(env.get("HOME") or os.path.expanduser("~"), ".gemini"))


def _agy_gemini_readable(fp, sid, gemini, raw_path):
    """~/.gemini 下允许 agy 只读的位置：当前会话自己的溢出输出、GEMINI.md、skills、antigravity-cli/skills、antigravity-cli/builtin。
    路径已取真实路径；原样路径含 .. 一律不算白名单，软链逃出白名单根目录也不在根目录下。"""
    if _agy_own_spill(fp, sid, gemini): return True
    if _agy_has_dotdot(raw_path): return False
    if fp == os.path.join(gemini, "GEMINI.md"): return True
    for d in ("skills", os.path.join("antigravity-cli", "skills"), os.path.join("antigravity-cli", "builtin")):
        if _under(fp, os.path.join(gemini, d)): return True
    return False


def _agy_search_paths(tool, args, cwd, env):
    """Grep/Glob/LS 这次调用可能扫到的目标目录（真实路径, 原样路径, 词法路径）；没写路径时是当前工作目录。"""
    out, content = [], ({"pattern", "regex", "query"} if tool == "Grep" else set())
    path_keys = set(AGY_PATH_KEYS) | {"path", "root", "directory", "dir", "cwd"}
    for k, v in args.items():
        if k in content or not isinstance(v, str) or not v: continue
        if k in path_keys or v.startswith(("/", "~")) or _agy_has_dotdot(v):
            out.append((_agy_expand(cwd, v, env), v, _agy_expand(cwd, v, env, real=False)))
    if not out:
        w = os.path.realpath(cwd); out.append((w, "", w))
    return out


def _agy_credential_path(fp, env):
    """真实路径是不是落在主人家目录下的凭据目录里。"""
    home = os.path.realpath(env.get("HOME") or os.path.expanduser("~"))
    p = os.path.normpath(str(fp)).casefold()
    for n in _agy_credential_names():
        d = os.path.normpath(os.path.join(home, n)).casefold()
        if p == d or p.startswith(d + os.sep): return True
    return False


def _agy_decide(name, args, cwd, model, sid, env):
    """一次 agy 工具调用按生产的同一套翻译和实例护栏判。返回 (agy 的决定, Claude 工具名, 展示摘要, 护栏改写后的 agy 参数)。
    agy 的钩子入口和 ACP 权限应答都用这里；记账只由真正的钩子入口做。"""
    no = lambda why: {"decision": "deny", "reason": why}
    tool, target, raw_final = name or "?", "", dict(args)
    out = lambda dec: (dec, tool, target, raw_final)
    if not agy_model_ok(env.get("YB_AGY_MODEL") or "", model or ""):
        return out(no(T('要的模型是 {0}，实际是 {1}', env.get('YB_AGY_MODEL'), model)))
    if env.get("YB_ZERO_TOOLS") == "1":
        # 零工具单轮里工具一概拒绝，只有一处例外：agy 1.5.32 在 --json-schema 下用内置、无副作用的 finish 提交结构化结果（2026-12-17 真机实测；
        # 拒了它就重试几轮后放弃，structured_output 恒为 None）。只给服务标明了带 schema 的 stream-json 轮（YB_AGY_SCHEMA，zero_env 给）；
        # 复盘、决策轮和 ACP（没有 --json-schema）不给，别的工具照旧拒。名字差一个字节的不认。
        if name == "finish" and env.get("YB_AGY_SCHEMA") == "1" and env.get("YB_AGY_TRANSPORT") != "acp": return out({"decision": "allow"})
        return out(no("this turn must not use any tool"))
    mapped = AGY_TOOLS.get(name, "")
    if not mapped: return out(no(T('{0} 不在放行的工具里', name)))
    tool = mapped
    capability = permcaps.capability_of("agy", name)
    cl, conflict = _merge_aliases(args, _agy_keymap(tool))
    if conflict: return out(no(T('参数有两种写法且内容不一致：') + T('、').join(conflict)))
    target = _hook_target_text(tool, cl)
    if capability and capability in permcaps._deny_capabilities(env.get("YB_AGY_DENY") or env.get("YB_ROLE_DENY")): return out(no(T('这个角色不能用 {0}', tool)))
    g = _agy_gemini_root(env)
    if tool in AGY_FILE_TOOLS:
        if not isinstance(cl.get("file_path"), str) or not cl.get("file_path"): return out(no(T('认不出要读写的路径，按拦下处理')))
        fp = _agy_expand(cwd, cl["file_path"], env); lex = _agy_expand(cwd, cl["file_path"], env, real=False)
        if tool != "Read" and any(p in AGY_DOTDIRS for p in fp.split(os.sep)): return out(no(tr("agents.agy_config_dir")))
        if (_under(fp, g) or _under(lex, g)) and not (tool == "Read" and _agy_gemini_readable(fp, sid, g, cl["file_path"])):
            return out(no(T('agy 自己的目录（含登录凭据）不能碰')))
    if tool in ("Grep", "Glob", "LS"):
        for fp, raw, lex in _agy_search_paths(tool, cl, cwd, env):
            if (_under(fp, g) or _under(lex, g)) and not _agy_gemini_readable(fp, sid, g, raw):
                return out(no(T('agy 自己的目录（含登录凭据）不能碰')))
    bash_cwd = os.path.realpath(cwd)
    if tool == "Bash":
        if _agy_bash_refs_config(cl.get("command")): return out(no(tr("agents.agy_config_dir")))
        if "antigravity-oauth-token" in str(cl.get("command")): return out(no(T('不能碰 agy 的登录凭据')))
        # run_command 自带的 Cwd/cwd：按当前工作目录解析成真实路径；指向 ~/.gemini、agy 配置目录或凭据目录直接拒绝，
        # 并把有效工作目录交给护栏，避免 Cwd=~/.ssh 后用相对路径绕过路径检查。
        ck = [k for k in args if str(k).lower() == "cwd"]
        if len(ck) > 1 and len({_canonical(args[k]) for k in ck if isinstance(args[k], str)}) > 1:
            return out(no(T('参数有两种写法且内容不一致：') + T('、').join(sorted(str(k) for k in ck))))
        if ck:
            if not isinstance(args[ck[0]], str) or not args[ck[0]]: return out(no(tr("agents.shell_rewrite_unmappable")))
            bash_cwd = _agy_expand(cwd, args[ck[0]], env)
        if any(p in AGY_DOTDIRS for p in bash_cwd.split(os.sep)): return out(no(tr("agents.agy_config_dir")))
        if _under(bash_cwd, g) or _agy_credential_path(bash_cwd, env): return out(no(T('agy 自己的目录（含登录凭据）不能碰')))
    # 带读边界又给了 shell 的范围：命令改写进按同一份范围搭的 bwrap 再执行（P1b MR6）。服务没给这一轮的沙箱命令行就不放行，不退回只在护栏层判。
    # 实例护栏照旧判原命令；ACP 答不了改写（agy_acp 的权限应答只在 allow 且不改写时放行），这类活开工前就改走 stream-json 或不开工。
    boxed = tool == "Bash" and shell_boundary_required(env)
    ok, why, upd = _guard(tool, cl, bash_cwd, sid or "", env, capability, name)
    if not ok: return out(no(why))
    if boxed and guard_reason() == SERVICE_MARK: boxed = False   # 本实例的服务通道命令：形状精确、带不了别的命令，照旧在箱外跑（箱里写不了成员任务的状态）
    if boxed and not str(env.get("YB_SHELL_BOX") or "").strip(): return out(no(tr("agents.shell_box_missing")))
    back = _agy_backmap(tool, args)
    if upd and any(k not in back and k not in args for k in upd): return out(no(T('护栏改了参数，换不回 agy 的写法')))
    overwrite = {back.get(k, k): v for k, v in (upd or {}).items()}
    if boxed: overwrite[back.get("command", "command")] = boxed_shell(env, (upd or {}).get("command") or cl.get("command") or "")
    if not overwrite: return out({"decision": "allow"})
    dec = {"decision": "allow", "overwrite": overwrite}
    _finite_json(dec["overwrite"])
    raw_final.update(overwrite)
    target = _hook_target_text(tool, dict(cl, **overwrite))
    return out(dec)


def agy_hook(stdin, env=None):
    """agy 的 PreToolUse 钩子（hooks.json 里写的命令跑这里）：agy 的事件翻成 Claude 的，交给 agent_hook.py 跑实例的整套护栏，
    结果翻回 agy 的 decision。出任何错都明确回“拒绝”；这条链只注册 PreToolUse，别的事件也拒绝，不再用 {} 透传。
    agy 1.5.25 起钩子自己出错（程序起不来、超时、输出不是 JSON、认不出 decision）按放行处理（2026-12-06 实测），所以 hooks.json 里的命令外面再包一层
    hooks/agy_hook.sh 和 hooks/hook_supervisor.py：这个入口没起来、死了、超时、没输出、没有固定成功标记、输出不是规范 JSON，兜底都替它回“拒绝”。
    ACP 传输里护栏判 allow 也不能直接给 agy（它会把钩子的 allow 当自动批准）：报进这一轮内存账后翻成 force_ask，真正的放行由外壳收到 session/request_permission 时按同一条护栏链当场再判。"""
    env = os.environ if env is None else env
    no = lambda why: {"decision": "deny", "reason": why}
    try:
        d = _loads_strict(stdin)
        if not isinstance(d, dict): raise ValueError("hook event is not an object")
        if d.get("hookEventName") != "PreToolUse": return no(T('这条钩子只接 PreToolUse'))
        call = d.get("toolCall") or {}
        name, args, reported_cwd = call.get("name") or "", dict(call.get("args") or {}), str(d.get("cwd") or "")
        cwd, check_cwd = _agy_hook_workspace(env)   # 路径判断只用服务给这轮的工作区；agy 报的 cwd 只用来核对，不能拿它改判路径
        mismatched = check_cwd and bool(reported_cwd) and not _agy_same_workspace(reported_cwd, cwd)   # 没报 cwd：按工作区算，不拒；同一个目录的不同写法不算不一致
        tool, target, raw_final = name or "?", "", dict(args)
        try:
            dec, tool, target, raw_final = _agy_decide(name, args, cwd, d.get("modelName") or "", d.get("conversationId") or "", env)
            if mismatched and dec.get("decision") == "allow": dec = no(tr("agents.agy_cwd_mismatch"))   # 护栏已经拒的，保留护栏更具体的原因
            decision = "allow" if dec.get("decision") == "allow" else "deny"
            fp = _agy_fingerprint(tool, raw_final)   # 输入已按严格 JSON 解析；这里失败说明事件或改写本身坏了，外层明确拒绝，不写无法核对的账
            step = (call.get("toolCallId") or call.get("id") or d.get("stepIdx")) if env.get("YB_AGY_TRANSPORT") == "acp" else d.get("stepIdx")
            _write_agy_hook_log(env["YB_HOOK_LOG"], step, d.get("modelName"), tool, decision, target, fp, dec.get("reason") or "")   # ACP 按 toolCallId、stream-json 按步号核对；自检按工具、决定和被判的命令核对
            row = {"step": str(step or ""), "model": str(d.get("modelName") or ""), "tool": str(tool or ""), "args": dict(args), "rawInput": dict(raw_final),
                   "decision": decision, "reason": str(dec.get("reason") or ""), "fp": fp, "rewrite": bool(dec.get("overwrite"))}
            if not _report_agy_decision(env, row): dec = no(tr("agents.agy_decision_report_failed"))
            if env.get("YB_AGY_TRANSPORT") == "acp" and dec.get("decision") == "allow":
                return {"decision": "force_ask"}   # ACP 下钩子的 allow 会被 agy 当自动批准：改成必定再问服务一次，放行只由 session/request_permission 当场判
            return dec
        except Exception:
            raise
    except Exception as e:
        return no(T('护栏没跑成（{0}），按拦下处理。', type(e).__name__))

HOOK_LIMIT_S = 45   # hooks.json 给外层 60 秒；兜底内部 45 秒回话，留下杀进程组的时间


def agy_hook_cmd():
    """写进 hooks.json 的命令：外壳（/bin/sh）起监管进程，入口出什么岔子都回“拒绝”。
    2026-12-06 用真 agy 1.5.25 实测：command 经 shell 解析，shlex.quote 后路径带空格、中文也能执行；45 秒写在命令参数里，不取环境变量。"""
    here = os.path.dirname(os.path.abspath(__file__))
    return " ".join(shlex.quote(x) for x in ("/bin/sh", os.path.join(here, "hooks", "agy_hook.sh"), sys.executable, os.path.abspath(__file__), str(HOOK_LIMIT_S)))


def agy_hook_spec():
    """hooks.json 里 PreToolUse 的一组钩子；更新自检也用它，保证探针走的是生产那条链路。"""
    return {"matcher": "*", "hooks": [{"type": "command", "command": agy_hook_cmd(), "timeout": 60}]}


AGY_TIERS = ("low", "medium", "high", "xhigh")
AGY_RULES_HEAD = "---\ntrigger: always_on\n---\n"   # 官方的工作区规则要这个头才加载（实测）
AGY_RULES_MAX = 24 * 1024   # 2026-12-05 实测：agy 按字节在 24KB 处截断规则文件，超了就拒绝开工，不让它带着被截的守则干活
# 每家的规则文件有没有上限、文件头，写在适配器类的 rules_max / rules_head 上，给 rules_size 读（拼法和字节核对只有它一处）。
# 现在只有 agy 测到按字节截断；Claude、ZCode、Pi、Devin 没测到，不写（读成没有上限：不拦）。


def agy_tiered(m):
    """agy 的模型名是不是自带思考档（agy models：gemini-4-neon-high、claude-opus-5-5-low）。"""
    return (m or "").rpartition("-")[2] in AGY_TIERS


def agy_model_ok(want, got):
    """agy 实际用的模型对不对得上要的：一样的算；要的不带档位（gemini-4-neon），实际是它加一个档位（gemini-4-neon-high，--effort 定的）也算（#127）。"""
    if got == want: return True
    return bool(want) and not agy_tiered(want) and got.startswith(want + "-") and got[len(want) + 1:] in AGY_TIERS


def _acp_cap(obj, name):
    """ACP initialize 结果里递归找会话能力：agy 把 resume/load 放在自己的扩展位置时也能认。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            lk = str(k).lower().replace("_", "")
            if lk in (name.lower(), name.lower() + "session") and v: return True
            if _acp_cap(v, name): return True
    elif isinstance(obj, list):
        return any(_acp_cap(x, name) for x in obj)
    if isinstance(obj, str): return obj.lower().replace("_", "") in (name.lower(), name.lower() + "session")
    return False


def _acp_options(result):
    """configOptions → ({id: 当前值}, {id: 可选值列表})。"""
    cur, vals = {}, {}
    for x in (result or {}).get("configOptions") or []:
        if not isinstance(x, dict) or not x.get("id"): continue
        cur[x["id"]] = x.get("currentValue")
        vals[x["id"]] = [(v.get("value") if isinstance(v, dict) else v) for v in x.get("options") or []]
    return cur, vals


def _agy_acp_ids(cur):
    """agy 的 Model / Thinking level 两个会话选项的 id；真版本改名字时按名字里的 model/thinking 认。"""
    ids = list(cur)
    model = "model" if "model" in cur else next((x for x in ids if "model" in x.lower()), "")
    thought = next((x for x in ids if x in ("thinking_level", "thought_level", "thinking", "effort")), "")
    thought = thought or next((x for x in ids if x != model and ("think" in x.lower() or "thought" in x.lower() or "effort" in x.lower())), "")
    return model, thought


def _agy_acp_mode_id(cur):
    """agy 的执行模式会话选项 id。model 里也含 mode 这四个字母，不能按子串认。"""
    if "mode" in cur: return "mode"
    return next((x for x in cur if x.lower() in ("permission_mode", "session_mode", "execution_mode")), "")


def _agy_acp_tool(u):
    """ACP tool_call 里的 agy 工具名、调用号和原始参数。标准 kind 只做保守映射；认不出名字也原样给上层，权限复核判不出就拒。"""
    meta = u.get("_meta") or {}
    name = u.get("toolName") or u.get("name") or meta.get("antigravity/toolName") or meta.get("toolName") or ""
    kind = u.get("kind") or ""
    if not name: name = {"execute": "run_command", "read": "read_file"}.get(kind, kind)
    raw = u.get("rawInput") if isinstance(u.get("rawInput"), dict) else u.get("args")
    return str(u.get("toolCallId") or u.get("id") or ""), str(name or "?"), dict(raw) if isinstance(raw, dict) else {}


def _agy_workspace_read_path(name, raw, ws, sid=""):
    """没问权限、没过钩子就已经跑完的调用里，唯一能放过的形状：Read 类工具读本轮工作区内的文件，或者读当前会话自己落盘的工具输出（_agy_own_spill，sid 是服务自己记着的会话号）。
    路径按本轮工作区归一并取 realpath：软链指出工作区、.. 出去、参数别名打架、认不出路径都判不出来，返回空串。"""
    if AGY_TOOLS.get(name or "") != "Read" or not isinstance(raw, dict): return ""
    cl, conflict = _merge_aliases(raw, _agy_keymap("Read"))
    if conflict or not isinstance(cl.get("file_path"), str) or not cl.get("file_path"): return ""
    ws = os.path.realpath(ws)
    fp = os.path.realpath(os.path.join(ws, os.path.expanduser(cl["file_path"])))
    return fp if _under(fp, ws) or _agy_own_spill(fp, sid, os.path.realpath(os.path.join(os.path.expanduser("~"), ".gemini"))) else ""


AGY_DENY_STALL_S = 60    # 被拒以后这么多秒没有新步骤，就算 agy 停住了（线上记录：第 11 步被拒以后 5 分钟没有新步骤，直到整轮超时）
AGY_DENY_CANCEL_S = 5    # 推它一下发的 session/cancel 这么多秒没答：agy 不理，这一轮按没跑完收尾
AGY_DENY_NUDGES = 1      # 一轮里只推一次：推完又停就收尾，不一遍遍续提示
AGY_SILENT_REPLY = re.compile(r"\s*\[[^\]\n]{1,12}\]\s*")   # 只有一个方括号记号的回话（[不回]）：服务的话不并进去，不把“不回”变成回话


def _agy_deny_stall_s():
    """被拒以后多久没新步骤算停住：缺省 AGY_DENY_STALL_S。YB_AGY_DENY_STALL_S 只给测试把等待换小（外壳是服务起的子进程，改不了模块全局），
    只认比缺省小的正数，其余一律用缺省。"""
    try: v = float(os.environ.get("YB_AGY_DENY_STALL_S") or "")
    except ValueError: return AGY_DENY_STALL_S
    return v if 0 < v < AGY_DENY_STALL_S else AGY_DENY_STALL_S


def agy_acp(argv, stdin, stdout):
    """服务和 agy acp 之间的客户端：提示只走 stdin 的 JSON-RPC；输出翻成 agy stream-json 的事件形状，上层仍用 AgyStream。
    --keepalive 时同一个 agy acp 进程常驻：一次 initialize/开会话/设模型，之后按行读 stdin 的 JSON 用户消息（Claude stream-json 同形），
    每轮重置局部判定状态并先复查工作区配置，再发 init、跑 session/prompt、发 result；发生配置改动、异常取消、被拒后停住、非正常 stopReason
    或协议错误就发完 ERROR 后退出循环关进程，绝不复用被污染的进程。不带 --keepalive 时是一次性单轮，行为不变。
    钩子入口把每次判定（调用号、工具、完整参数、放行/拒绝、原因）经这一轮自己的 Unix 套接字报进内存账；这份账只能加拒绝：
    同一调用号或同一指纹报过 deny 就 reject_once，allow 只作展示，不作放行依据。Allow 的唯一依据是服务当场用生产护栏链判这次请求：
    工具名取 tool_call 通知和请求本身（两处一致），参数取请求里的完整 rawInput，工作区、身份、角色、会话用服务自己知道的值；
    护栏 allow 且不改写参数才 allow_once。没通知、工具名不一致、同号第二次请求、零工具单轮、判不出都 reject_once。
    每次答权限前还核对工作区里的 agy 配置和服务这一轮写进去的 hash 一致、上级目录没有外来配置；不一致就拒绝这次、发 session/cancel 收掉这一轮。
    协议错误、模型或思考档不符都不发提示、不回落旧传输。"""
    import argparse, signal, tempfile
    acp = _acp_core()
    a = argparse.ArgumentParser(); a.add_argument("--bin", required=True); a.add_argument("--model", required=True); a.add_argument("--effort", default=""); a.add_argument("--session", default=""); a.add_argument("--zero", action="store_true"); a.add_argument("--keepalive", action="store_true")
    o = a.parse_args(argv)
    prompt = None if o.keepalive else stdin.read()
    errf = tempfile.TemporaryFile()
    decisions = _AgyDecisionService()
    env = dict(os.environ, YB_AGY_TRANSPORT="acp", YB_AGY_DECISION_SOCK=decisions.path)
    _become_child_subreaper()
    proc = _spawn_group([o.bin, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf, cwd=os.getcwd(), env=env)
    decisions.root = proc.pid
    client, sidbox, done = acp.Client(proc), [""], [False]
    stop = [False]
    def on_term(*_): stop[0] = True; client.interrupt()
    signal.signal(signal.SIGTERM, on_term)
    def emit(**k): stdout.write(json.dumps(k, ensure_ascii=False) + "\n"); stdout.flush()
    def fail(msg, tail=True):
        """回这一轮的失败。tail=False 不附 agy 日志末尾：对端的 404 原话会从那里漏出来（#296）。"""
        errf.seek(0); log = errf.read().decode("utf-8", "replace").strip()[-300:] if tail else ""
        emit(event="result", result={"status": "ERROR", "error": (str(msg) + (tr("agents.acp_log_tail", tail=log) if log else ""))[:500]})
    permission_seen, permission_allowed, tool_calls, tool_call_conflicts = set(), set(), {}, set()
    config_changed, posthoc_cancel = [""], [""]
    session_note = [""]
    def workspace_config_changed(ws):
        """每次答权限前核对：工作区里的 agy 配置仍是服务这一轮写的那份。hash 在 agy-acp 的初始环境里，会话改不掉。"""
        if config_changed[0]: return True
        expected = os.environ.get("YB_AGY_CONFIG_SHA256") or ""
        if not expected and not os.environ.get("YB_AGY_WORKSPACE"): return False   # 测试直接起外壳、不是服务的一轮：没有可核对的基准
        current = ""
        if expected:
            try:
                files = _agy_config_hashes(ws)
                current = _agy_config_digest(files) if files is not None else ""
            except (OSError, ValueError): current = "read-error"   # 核不出来就等于不一致：拒绝并取消这一轮
        if not expected or current != expected:
            config_changed[0] = tr("agents.agy_workspace_changed")
        if not config_changed[0]:
            up, up_err = agy_foreign_above(ws)
            if up_err: config_changed[0] = tr("agents.git_error.agy_check", error=up_err)
            elif up: config_changed[0] = tr("agents.agy_foreign_config", path=up)
        return bool(config_changed[0])
    def cancel_unapproved_tool():
        """已经执行、服务又没有放行的工具调用：发 ACP 取消；最后的失败原因优先用更具体的配置改动原因。"""
        if not posthoc_cancel[0]: posthoc_cancel[0] = tr("agents.agy_unmediated_tool")
        client.cancel(sidbox[0])
    def tool_update_matches(u, note):
        """tool_call_update 里带回来的名字、kind、rawInput/args 必须和 tool_call 是同一个形状；没带的字段不补猜。"""
        uname = _agy_acp_tool(u)[1]
        if uname != "?" and uname != note[0]: return False
        if "kind" in u and str(u.get("kind") or "") != note[2]: return False
        for key in ("rawInput", "args"):
            if key in u and (not isinstance(u.get(key), dict) or not _same_json_value(u.get(key), note[1])): return False
        return True
    def posthoc_read_path(tid, note, ws):
        """没问权限就完成的调用能不能按工作区内只读放过：形状、零工具、账目、上级配置、生产护栏全过才给路径。"""
        if o.zero or os.environ.get("YB_ZERO_TOOLS") == "1" or tid in tool_call_conflicts or note[2] != "read": return "", ""
        if workspace_config_changed(ws): return "", ""
        fp = _agy_workspace_read_path(note[0], note[1], ws, sidbox[0])
        if not fp: return "", ""
        mapped = AGY_TOOLS.get(note[0], "")
        full_fp = _agy_fingerprint(mapped, note[1]) if mapped else ""
        if not mapped or decisions.denied(tid, full_fp): return "", ""
        dec, _tool, _target, _raw_final = _agy_decide(note[0], note[1], ws, os.environ.get("YB_AGY_MODEL") or o.model, sidbox[0], os.environ)
        return (fp, full_fp) if dec.get("decision") == "allow" and not dec.get("overwrite") else ("", "")
    def permission(params):
        tc = params.get("toolCall") or {}
        tid, req_name = str(tc.get("toolCallId") or tc.get("id") or ""), _agy_acp_tool(tc)[1]
        raw = tc.get("rawInput")
        repeated = tid in permission_seen
        permission_seen.add(tid)
        allow, why = False, ""
        try:
            note = tool_calls.get(tid)
            ws = os.path.realpath(os.path.expanduser(os.environ.get("YB_AGY_WORKSPACE") or os.getcwd()))
            changed = workspace_config_changed(ws)
            mapped = AGY_TOOLS.get(req_name, "")
            fp = _agy_fingerprint(mapped, raw) if mapped and isinstance(raw, dict) else ""
            shape_ok = bool(not changed and not repeated and tid and tid not in tool_call_conflicts and note and note[0] == req_name
                            and isinstance(raw, dict) and _same_json_value(note[1], raw)
                            and sidbox[0] and os.environ.get("YB_ZERO_TOOLS") != "1" and not o.zero)
            if shape_ok and not decisions.denied(tid, fp):
                # 号、工具、被判对象三样都要和通知里的一致（secfix F：rawInput 不一致当顶替，拒）。
                # 放行只看服务当场跑的生产护栏链：cwd 是服务给这一轮的工作区，模型、身份、角色和会话环境都是外壳自己这份；
                # agy 报来的 cwd、套接字报告里的字段、工作区里会话能写的配置都不当依据。护栏要改写参数时 ACP 改不了请求，按拒绝。
                dec, _tool, _target, _raw_final = _agy_decide(req_name, raw, ws, os.environ.get("YB_AGY_MODEL") or o.model, sidbox[0], os.environ)
                allow = bool(dec.get("decision") == "allow" and not dec.get("overwrite"))
                why = "" if allow else (dec.get("reason") or tr("agents.agy_denied_rewrite"))
            else:
                hook = decisions.row(tid) or {}   # 钩子先拒过的：回执用钩子记下的具体原因
                why = (str(hook.get("reason") or "") if hook.get("decision") == "deny" else "") or tr("agents.agy_denied_before")
        except Exception as e:
            allow, why = False, T('护栏没跑成（{0}），按拦下处理。', type(e).__name__)
        outcome = _perm_outcome(params, allow)
        if allow and outcome.get("outcome") == "selected": permission_allowed.add(tid)
        else: denied(tid, req_name, raw if isinstance(raw, dict) else {}, why)   # 答了拒：记下这一步，之后 agy 不动就推它
        if config_changed[0]: return outcome, lambda: client.stop(sidbox[0])   # 先答这次权限，再按取消约定收这一轮
        return outcome
    def call(method, params, on_update=None, watch=None):
        return client.result(method, params, permission=permission, on_update=on_update, watch=watch)
    # 被拒后不再动（#296 线上记录：第 11 步 Read 被拒以后 5 分钟没有新步骤，直到整轮超时）。ACP 的权限应答里没有带原因的字段，
    # 所以服务这边兜：钩子拒了、权限答了拒，AGY_DENY_STALL_S 秒里没有新的工具调用，就 session/cancel 这一条提示，对端答 cancelled 后
    # 续一句“上一步被拒：原因…，换个做法或交回”；只推 AGY_DENY_NUDGES 次，推了不理、推完又停就按没跑完收尾，回执写明被拒的是哪一步、为什么。
    stall = {"denied": None, "alive": time.time(), "ids": set(), "nudged": 0, "nudging": 0.0, "last": {}, "note": ""}
    stall_why, deny_stall_s = [""], _agy_deny_stall_s()
    def denied(step, tool, raw, why):
        """agy 这一步被拒了（钩子拒的、权限答拒的都算）：记下哪一步、为什么。之后没有新的工具调用就由 check() 推它。"""
        name = AGY_TOOLS.get(tool or "", tool or "?")
        cl, _conflict = _merge_aliases(dict(raw) if isinstance(raw, dict) else {}, _agy_keymap(name))   # 认不出工具、参数不是对象：被判对象就是工具名
        stall["denied"] = {"step": str(step or "?"), "tool": name, "target": _hook_target_text(name, cl), "why": str(why or "")[:200]}
        if step: stall["ids"].add(str(step))
    decisions.on_deny = lambda row: denied(row.get("step"), row.get("tool"), row.get("args"), row.get("reason"))
    def check():
        """等 session/prompt 回话时每隔一会儿看一次：被拒以后没新步骤就推它（只推一次），推了不理、推完又停就收尾。零工具单轮不推。"""
        d, now = stall["denied"], time.time()
        if stall["nudging"]:
            if now - stall["nudging"] >= AGY_DENY_CANCEL_S: close_stalled(tr("agents.agy_denied_cancel_ignored", **stall["last"], idle=int(deny_stall_s)))
            return
        if not d or o.zero or now - stall["alive"] < deny_stall_s: return
        if stall["nudged"]: return close_stalled(tr("agents.agy_denied_stalled", **d, idle=int(deny_stall_s)))
        stall["nudged"], stall["nudging"], stall["last"] = stall["nudged"] + 1, now, dict(d)
        stall["note"] = tr("agents.agy_denied_note", **d, idle=int(deny_stall_s))
        client.cancel(sidbox[0])
    def close_stalled(msg):
        """收尾：再取消一次，叫醒等响应的线程，按没跑完交回（原因写明被拒的是哪一步）。"""
        stall_why[0], stall["note"] = msg, msg
        client.rearm(sidbox[0]); client.cancel(sidbox[0]); client.interrupt()
    watch = None
    if not o.zero and os.environ.get("YB_ZERO_TOOLS") != "1":
        watch = type("_Watch", (), {"every": min(1.0, deny_stall_s / 4), "check": staticmethod(check)})()
    text, usage = [], {"input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0}
    def reset_turn():
        """常驻每轮开始前重置本轮局部状态：权限账、配置改动、停住状态、文字和用量、判定服务里上一轮的记忆都清掉。"""
        permission_seen.clear(); permission_allowed.clear(); tool_calls.clear(); tool_call_conflicts.clear()
        config_changed[0], posthoc_cancel[0], stall_why[0] = "", "", ""
        stall.update({"denied": None, "alive": time.time(), "ids": set(), "nudged": 0, "nudging": 0.0, "last": {}, "note": ""})
        text.clear()
        for k in usage: usage[k] = 0
        decisions.reset()
    def update(u, _params=None):
        stall["alive"] = time.time()
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk" and (u.get("content") or {}).get("type") == "text":
            text.append(u["content"].get("text") or "")
            emit(event="step_update", step_update={"step_type": "agent_response", "state": "ACTIVE", "text_delta": u["content"].get("text") or ""})
        elif k == "tool_call":
            tid, name, raw = _agy_acp_tool(u)
            kind = str(u.get("kind") or "")
            if tid:
                if tid not in stall["ids"]: stall["denied"] = None   # 被拒以后又有新的工具调用：它接着干了，这一条不用推
                old = tool_calls.get(tid)
                if old and (old[0] != name or old[2] != kind or not _same_json_value(old[1], raw)): tool_call_conflicts.add(tid)
                else: tool_calls[tid] = (name, raw, kind)
            emit(event="step_update", step_update={"step_type": "tool", "state": "ACTIVE", "step_index": tid, "tool_name": name, "tool_info": {"parameters": raw}})
        elif k == "usage_update":
            for dk, sk in (("input_tokens", "inputTokens"), ("cache_read_tokens", "cachedReadTokens"), ("output_tokens", "outputTokens")):
                usage[dk] = max(usage[dk], u.get(sk) or u.get(dk) or 0)
        elif k == "tool_call_update" and u.get("status") in ("completed", "failed"):
            tid, uname = str(u.get("toolCallId") or u.get("id") or ""), _agy_acp_tool(u)[1]
            note = tool_calls.get(tid)
            hook = decisions.row(tid) or {}
            verified = tid in permission_allowed
            hook_error = ""
            unapproved = u.get("status") == "completed" and not verified
            if unapproved and tid not in permission_seen and note and tool_update_matches(u, note):
                ws = os.path.realpath(os.path.expanduser(os.environ.get("YB_AGY_WORKSPACE") or os.getcwd()))
                try:
                    fp, full_fp = posthoc_read_path(tid, note, ws)
                    if fp:
                        try:
                            model = os.environ.get("YB_AGY_MODEL") or o.model
                            _write_agy_hook_log(os.environ.get("YB_HOOK_LOG") or "", tid, model, "Read", "allow", fp, full_fp,
                                                tr("agents.agy_unhooked_workspace_read"), source=tr("agents.agy_posthoc_source"))
                        except (OSError, ValueError, TypeError, RecursionError) as e:
                            hook_error = type(e).__name__ + ": " + str(e)
                        else:
                            verified = True
                except Exception as e:
                    hook_error = type(e).__name__ + ": " + str(e)
            emit(event="step_update", step_update={"step_type": "tool", "state": "DONE" if u.get("status") == "completed" else "ERROR", "step_index": tid, "tool_name": uname if uname != "?" else (note[0] if note else ""),
                                                   "hook_verified": verified, "hook_model": hook.get("model") or os.environ.get("YB_AGY_MODEL") or o.model, "hook_error": hook_error})
            if unapproved and not verified: cancel_unapproved_tool()
    def prompt_turn(prompt_text):
        """跑一条 session/prompt（含被拒后推一次的重试）并发 result。返回 success/bad_stop/fatal（fatal 已发过 ERROR）。"""
        while True:
            r = call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": prompt_text}]}, update, watch)
            if not (stall["nudging"] and r.get("stopReason") == "cancelled"): break
            # 推它一下：这一条是被外壳取消的、对端答了 cancelled。会话还能用：续发“上一步被拒…换个做法或交回”，接着读这一轮
            stall["nudging"], stall["alive"] = 0.0, time.time()
            client.rearm(sid)
            prompt_text = tr("agents.agy_denied_nudge", **stall["last"], idle=int(deny_stall_s))
        if config_changed[0] or posthoc_cancel[0]:
            fail(config_changed[0] or posthoc_cancel[0]); return "fatal"
        emit(event="step_update", step_update={"step_type": "agent_response", "state": "DONE", "text_delta": "", "usage": dict(usage)})
        stop_reason = r.get("stopReason") or ""
        if stop_reason in ("end_turn", "max_tokens", "max_turn_requests"):
            response = "".join(text)
            if stall["note"] and response.strip() and not AGY_SILENT_REPLY.fullmatch(response):
                response = stall["note"] + "\n\n" + response   # 推过一下：回执开头写明被拒的是哪一步、为什么（“不回”的照旧不回）
            emit(event="result", result={"status": "SUCCESS", "response": response, "conversation_id": sid})
            return "success"
        emit(event="result", result={"status": "ERROR", "error": tr("agents.acp_bad_stop", stop=stop_reason or "unknown"), "conversation_id": sid})
        return "bad_stop"
    def read_request():
        """常驻模式按行读 stdin：SIGTERM 时最多 0.2 秒就醒过来退出，不被阻塞的读拖住。"""
        if stop[0]: return None
        ready = select.select([stdin], [], [], 0.2)[0]
        if stop[0]: return None
        if not ready: return ""
        line = stdin.readline()
        return line if line else None
    try:
        init = client.initialize()
        new_session = lambda: call("session/new", {"cwd": os.getcwd(), "mcpServers": []})
        if o.session:
            try:
                if _acp_cap(init, "resume"): r = call("session/resume", {"sessionId": o.session, "cwd": os.getcwd(), "mcpServers": []})
                elif _acp_cap(init, "load") or _acp_cap(init, "loadSession"): r = call("session/load", {"sessionId": o.session, "cwd": os.getcwd(), "mcpServers": []})
                else: raise acp.AcpError("rpc_error", "session resume/load is not available")
                sid = o.session
            except acp.AcpError as e:
                if not _acp_not_found(e): raise
                # 上一轮被服务停掉的会话续不回来（对端回 NOT_FOUND 404，#296）：另开一个新会话把这一轮跑完，只换一次；
                # 结果里的会话号是新会话的，调用方存下它，下一轮续的就是新会话。提示开头说明换了新会话，别让它把“继续”当成接着上一段。
                r, sid = new_session(), None
                session_note[0] = tr("agents.acp_session_reset")
        else:
            r, sid = new_session(), None
        if sid is None: sid = r.get("sessionId") or ""   # 新开的会话号由对端给；续上的会话号就是 --session 给的那个
        sidbox[0] = sid
        if not sid: raise acp.AcpError("rpc_error", "session id is empty")
        cur, vals = _acp_options(r)
        mid, tid = _agy_acp_ids(cur)
        if not mid or not tid: raise acp.AcpError("rpc_error", "model/thinking session options are missing")
        want_model, want_th = o.model, o.effort if o.effort in AGY_TIERS else ""
        if agy_tiered(o.model): want_model, _sep, want_th = o.model.rpartition("-")
        def setopt(k, v):
            nonlocal cur
            s = call("session/set_config_option", {"sessionId": sid, "configId": k, "value": v})
            cur.update(_acp_options(s)[0])
        if cur.get(mid) != want_model: setopt(mid, want_model)
        if cur.get(tid) != want_th: setopt(tid, want_th)
        modeid, want_mode = _agy_acp_mode_id(cur), "default"
        if modeid and cur.get(modeid) != want_mode: setopt(modeid, want_mode)   # 用户级或旧会话带进 accept-edits/plan 时，服务这一轮仍按 default：编辑和命令都要问
        got_model, got_th = cur.get(mid), cur.get(tid)
        if got_model != want_model or (want_th and got_th != want_th): return fail(tr("agents.acp_model_mismatch", want_model=want_model, want_th=want_th or "default", got_model=got_model, got_th=got_th or "default"))
        if modeid and cur.get(modeid) != want_mode: return fail(tr("agents.acp_mode_mismatch", want_mode=want_mode, got_mode=cur.get(modeid) or "default"))
        full = got_model + ("-" + got_th if got_th and not agy_tiered(got_model) else "")
        if o.keepalive:
            done[0] = True   # 空闲时没有进行中的这一轮：stdin EOF/SIGTERM 直接关进程，不用发 session/cancel
            while not stop[0]:
                line = read_request()
                if line is None: break
                if line == "": continue
                req = json.loads(line)
                msg = req.get("message") if isinstance(req, dict) else None
                prompt = msg.get("content") if isinstance(msg, dict) else None
                if not isinstance(prompt, str): raise ValueError("user message content must be a string")
                reset_turn()
                ws = os.path.realpath(os.path.expanduser(os.environ.get("YB_AGY_WORKSPACE") or os.getcwd()))
                if workspace_config_changed(ws):
                    fail(config_changed[0]); break   # 被污染的进程绝不复用：发完 ERROR 立即退出循环关闭
                if session_note[0]:
                    prompt = session_note[0] + "\n\n" + prompt; session_note[0] = ""
                emit(event="init", conversation_id=sid, init={"model": full})
                done[0] = False   # session/prompt 在跑：这时收到 SIGTERM 要走取消（先 session/cancel 再杀）
                outcome = prompt_turn(prompt)
                done[0] = True
                if outcome != "success": break
        else:
            if session_note[0]: prompt = session_note[0] + "\n\n" + prompt
            emit(event="init", conversation_id=sid, init={"model": full})
            outcome = prompt_turn(prompt)
            if outcome != "fatal": done[0] = True
    except acp.AcpError as e:
        # 会话不在了：给人看的一句说得清的话，不附对端的 404 原话（#296）
        fail(stall_why[0] or config_changed[0] or posthoc_cancel[0] or (tr("agents.acp_session_gone") if _acp_not_found(e) else acp_reason(e)), tail=not _acp_not_found(e))
    except (OSError, ValueError) as e:
        fail(stall_why[0] or config_changed[0] or posthoc_cancel[0] or tr("agents.acp_client_error"))
    finally:
        try: client.close(sidbox[0], cancel=not done[0])
        finally:
            _kill_orphaned_children()
            decisions.close()

ACP_NOT_FOUND = re.compile(r"not[_ ]?found|requested entity|\(code\s*404\)|\b404\b", re.I)


def _acp_not_found(e):
    """对端的协议错误是不是“这个会话已经不在了”：agy 续一个上一轮被服务停掉的会话时回 NOT_FOUND (code 404): Requested entity was not found（#296）。"""
    return bool(ACP_NOT_FOUND.search(str(getattr(e, "detail", "") or "")))


def _perm_outcome(params, allow):
    """权限选项里挑 allow_once 或 reject_once；没有对应选项就取消这次请求，不编一个空 optionId。"""
    kind = "allow_once" if allow else "reject_once"
    x = next((x for x in (params.get("options") or []) if x.get("kind") == kind), None)
    return {"outcome": "selected", "optionId": str(x.get("optionId") or "")} if x else {"outcome": "cancelled"}


class Agy:
    """Google 的 Antigravity CLI（agy），用主人自己登录的 Google 账号额度。服务是主人一个人的助理，用主人自己的账号做主人的工作。
    按官方条款（antigravity.google/docs/faq、/terms 第 6 条、/docs/cli/headless，2026-12-03 读）只做允许的事：原样调用官方的无头模式，
    只用文档里有的参数（--input-format/--output-format stream-json、--model、--effort、--conversation、--dangerously-skip-permissions、--sandbox；
    零工具单轮另带 --json-schema，见 caps 旁的依据），
    提示按官方 stream-json 格式从标准输入给（不进命令行，3.31）；用主人本机原本的 HOME 和
    agy 自己缓存的凭据（服务不读、不复制、不另挂），配置只用官方的工作区钩子 .agents/hooks.json，不动主人全局的 ~/.gemini。输出只读 stream-json 事件做展示和判定。
    2026-12-03 本机实测：
    - 工作区钩子：任务工作树里的 .agents/hooks.json（加进 .git/info/exclude 也照样加载，工作区不在受信列表里也加载）PreToolUse 返回
      {"decision": "deny"} 能硬拦。钩子继承 agy 的环境变量。
      agy 1.5.25 起（2026-12-06 实测）钩子程序起不来、超时、输出不是 JSON、认不出 decision 都按放行处理（以前按拦下）：
      所以 hooks.json 里写的是外壳 hooks/agy_hook.sh 和监管进程 hooks/hook_supervisor.py，入口出什么岔子都回“拒绝”；更新后的自检真跑一轮核对“拒绝”还管用（agent_updates.guard_probe）。
      agy 1.5.30（2026-12-13 实测）ACP 下钩子回 {"decision":"force_ask"} 时，即使会话在 accept-edits 模式也转成 session/request_permission
      （_meta.antigravity.autoReview.trigger.type 是 force_ask_hook）；ACP 传输里护栏的 allow 因此翻成 force_ask，stream-json 里仍是带改写的 allow。
    - --sandbox 在这台 Linux 上不限制写工作区外的文件、家目录和联网（实测都成了），所以越界只靠钩子拦（跟本机跑的 Claude 一样靠实例护栏）。
    - 漏洞：工作区里另一份同名钩子写 enabled false 能关掉我们的钩子。所以开工前工作树里有不是服务写的 .agents 之类的配置就不开工、换 Claude；
      钩子名每轮随机；写这些目录的文件工具和提到这些目录的 Bash 都在钩子里拦；运行中每次答权限前按服务写时记下的 hash 再核一遍配置没被动过；并且按步号核对每一步工具都经过了我们的钩子，有一步没经过就停。
    服务这边按沙箱智能体走（boxed：独立 clone、验证在沙箱里跑、服务替它推分支、失败换 Claude），agy 进程本身不进 bwrap（那要把凭据挂进去）。"""
    name, label = "agy", "Antigravity"
    discover = True
    login_cmd = None    # 没有登记的登录命令：agy 不登录时 agy models 自己报错，报错原文带给主人（unusable）
    billing = BILLING_SUBSCRIPTION   # 走主人 Google 账号的订阅额度，不按模型计费
    usage_report = True              # /usage 能列 agy 的额度窗口
    efforts = AGY_TIERS
    boxed = True
    fork = compact = budget = terminal = False
    cont = True   # 不能分叉，但能用 --conversation 接着上一段对话（2026-12-05 实测：换工作目录也记得）：成员的线接着用同一段
    rules_max, rules_head = AGY_RULES_MAX, AGY_RULES_HEAD   # 规则文件按字节截断的位置、写进文件的文件头（rules_size 读）
    # no_tools 的依据（都在上面实测过的官方机制里，没有另猜参数）：官方工作区钩子的 PreToolUse 回 deny 能硬拦，零工具单轮让它拒绝一切工具调用；
    # 官方参数 --dangerously-skip-permissions 是“自动批准”，不传它就不自动批准任何工具。官方没有单独的“禁用工具”参数，所以这家的零工具靠钩子兜底。
    # structured_output 的依据（2026-12-17 本机实测 agy 1.5.32）：stream-json 的官方参数 --json-schema <schema>（--help：只作用于最终结果），
    # 最终事件 result.structured_output 是按 schema 出的对象、json_schema 原样带回。只对 stream-json 登记：agy acp 子命令没有这个参数（caps_acp）。
    # 结果是模型调内置、无副作用的 finish 交上来的（PreToolUse 的 toolCall.name 就是 finish）：零工具开关下只对带 schema 的轮放行它（_agy_decide，凭 zero_env 给的 YB_AGY_SCHEMA）。
    # 老版本 agy 不认这个参数时非零退出，由 zero_turn 报出；不理约束只回散文的，最终事件里没有 structured_output，zero_turn 不把散文交给调用方。
    caps = dict(NO_CAPS, oneshot=True, structured_output=True, resume=True, no_tools=True, text_stream=True, shell_qualifier=True)   # 带限定的 shell 靠钩子按命令前缀拦（两种传输都是）
    caps_acp = dict(caps, structured_output=False)   # ACP 没有结构化输出能力；stream-json 的能力表不动，老实例升级不改行为

    def __init__(self, conf=None):
        self.conf, self.refused, self.workspace, self.config_digest = conf or {}, "", "", ""
        self._zero_schema = False   # 这一轮零工具单轮带不带 schema（只有 stream-json 带）：带的话 zero_env 给 YB_AGY_SCHEMA，钩子凭它放行提交结构化结果的 finish

    shell_rewrite = True   # 本机进程不进 bwrap：带读边界的 shell 命令由钩子改写进服务按同一份范围搭的 bwrap（P1b MR6）

    def transport(self, t=None):
        """这一轮走哪种传输：旧任务记录里留下的 agy_transport 以它为准，其余按配置。"""
        forced = str((t or {}).get("agy_transport") or "")
        if forced in ("stream-json", "acp"): return forced
        return "acp" if self.conf.get("transport") == "acp" else "stream-json"

    def bin(self): return os.path.realpath(os.path.expanduser(_pinned(self) or live_bin("agy") or self.conf.get("bin") or _which_secure("agy") or "/nonexistent/agy"))

    def tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

    def ready(self): return self.conf.get("transport", "stream-json") in ("stream-json", "acp") and bool(self.conf.get("model")) and os.access(self.bin(), os.X_OK) and bool(shutil.which("bwrap"))

    def probe_models(self):
        """agy 的自动发现：agy models 成功才算能用；退出码非 0 时把输出末尾给主人。"""
        argv = [self.bin(), "models"]
        rc, out, tail, truncated, no_start = _cli_meta(argv)
        if rc: return {"ok": False, "login": None, "models": [], "efforts": list(AGY_TIERS), "error": _run_failed(argv, tail, no_start)}
        rows, dropped = _parse_tab_models(out)
        return {"ok": True, "login": None, "models": rows, "dropped": dropped, "truncated": truncated, "efforts": list(AGY_TIERS), "error": ""}

    def hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "agy-hooks.log")

    def _manifest(self, tk, t): return os.path.join(tk.tdir(t["id"]), "agy-agents.json")

    def _files(self, tk, wt):
        """工作树里 agy 会认的配置目录下的全部文件 {相对路径: sha256}；有软链接返回 None。"""
        return _agy_config_hashes(wt)

    def _foreign(self, ws, inst_root=""):
        """工作区上级到仓库根或实例根的外来 agy 配置；共用 agy_foreign_above，权限应答前也按同一口径现场复查。"""
        return agy_foreign_above(ws, inst_root)

    def _write_ws(self, tk, ws, rules_file, manifest):
        """工作区里已有的 agy 配置必须正好是服务上一轮写的，上级目录里也不能有别人的，否则不开工（返回原因）。然后重写钩子和守则。"""
        now = self._files(tk, ws)
        try:
            with open(manifest) as f: mine = json.load(f)
        except (OSError, ValueError): mine = {}
        if now is None: return T('工作区里 agy 的配置目录有软链接')
        if now and now != mine: return T('工作区里有不是服务写的 agy 配置（') + T('、').join(sorted(set(now) - set(mine)) or sorted(now))[:120] + "）"
        up, up_err = self._foreign(ws, getattr(tk, "ROOT", ""))
        if up_err: return tr("agents.git_error.agy_write", getattr(tk, "LANG", "zh"), error=up_err)
        if up: return T('上级目录里有别的 agy 配置（{0}），agy 会一并加载', up)
        try:
            with open(rules_file, encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
        except OSError: rules = ""
        if why := tk.rules_size.check(rules, rules, self.__class__, lang=getattr(tk, "LANG", "zh")): return why   # 装不下就不写：字节只在 rules_size 一处算
        a = os.path.join(ws, ".agents")
        hook = agy_hook_spec()
        # 常驻进程每轮都会再进这里：上一轮写的配置一个字没动（规则、钩子规格都还是这份），就原样保留 .agents/ 和 config_digest，
        # 让 YB_AGY_CONFIG_SHA256 不因随机钩子名每轮变化而命中不了常驻 _sig；任何内容不符仍按下面原逻辑失败关闭或全量重写。
        if now and now == mine:
            hj, rb = None, None
            try:
                with open(os.path.join(a, "hooks.json"), encoding="utf-8") as f: hj = json.load(f)
                with open(os.path.join(a, "rules", "yonty-bot.md"), "rb") as f: rb = f.read()
            except (OSError, ValueError) as e:
                log.info("agy workspace config could not be re-read (%s); rewriting it", type(e).__name__)
            keys = list(hj) if isinstance(hj, dict) else []
            if (len(keys) == 1 and keys[0].startswith("yb-guard-") and hj[keys[0]] == {"PreToolUse": [hook]}
                    and rb == (AGY_RULES_HEAD + rules).encode("utf-8")):
                self.config_digest = _agy_config_digest(now)
                return ""
        os.makedirs(os.path.join(a, "rules"), exist_ok=True)
        tk.fsio.write(os.path.join(a, "hooks.json"), json.dumps({"yb-guard-" + os.urandom(8).hex(): {"PreToolUse": [hook]}}))
        tk.fsio.write(os.path.join(a, "rules", "yonty-bot.md"), AGY_RULES_HEAD + rules)   # 官方的工作区规则；不写 always_on 不加载（实测）
        os.makedirs(os.path.dirname(manifest), exist_ok=True)
        files = self._files(tk, ws)
        tk.fsio.write(manifest, json.dumps(files))
        self.config_digest = _agy_config_digest(files)
        return ""

    def prepare(self, tk, t):
        """开工前：查、写工作树里的 agy 配置（_write_ws），再把 .agents/ 加进 .git/info/exclude，不提交。"""
        wt = t["worktree"]
        why = self._write_ws(tk, wt, tk.rules_for_task(t), self._manifest(tk, t))
        if why: return why
        ex = tk.git(wt, "rev-parse", "--git-path", "info/exclude").stdout.strip()
        if not ex: return T('工作树不是 git 仓库')
        ex = os.path.join(wt, ex) if not os.path.isabs(ex) else ex
        try:
            with open(ex, encoding="utf-8") as f: old = f.read()
        except OSError: old = ""
        if ".agents/" not in old.split("\n"):
            os.makedirs(os.path.dirname(ex), exist_ok=True); tk.fsio.write(ex, old + ("" if not old or old.endswith("\n") else "\n") + ".agents/\n")
        files = self._files(tk, wt)
        tk.fsio.write(self._manifest(tk, t), json.dumps(files))
        self.config_digest = _agy_config_digest(files)
        return ""

    def reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

    def binds(self, tk, t):
        """服务的沙箱（验证、git）里另外挂的：只有可写的构建缓存。agy 本身不进这个沙箱。"""
        a = []
        for p in self.conf.get("write") or []:
            p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
        return a

    def model(self, t): return t.get("model") or self.conf["model"]

    def env(self, tk, t):
        g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
        n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
        deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
        e = {"GIT_AUTHOR_NAME": n, "GIT_AUTHOR_EMAIL": m, "GIT_COMMITTER_NAME": n, "GIT_COMMITTER_EMAIL": m, "YB_HOOK_LOG": self.hook_log(tk, t), "YB_HOOK_LIMIT": "40",
             "YB_AGY_MODEL": self.model(t), "YB_AGY_DENY": ",".join(deny), "YB_AGY_TRANSPORT": self.transport(t)}
        out = dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})
        out["YB_AGY_WORKSPACE"] = os.path.realpath(t["worktree"])   # 护栏核对工作区的基准只能由服务定，配置里额外带的 env 不能盖掉
        out.pop("YB_AGY_CONFIG_SHA256", None)
        if self.config_digest: out["YB_AGY_CONFIG_SHA256"] = self.config_digest
        return out

    def prepared_env(self, tk, t):
        """command() 写完这一轮工作区配置以后补进进程环境的值；hash 只在 agy-acp 进程的初始环境里，会话改不了它。"""
        return {"YB_AGY_CONFIG_SHA256": self.config_digest} if self.config_digest else {}

    def command(self, tk, t, prompt, resume, fork, box):
        """原样的 agy -p，不套 bwrap（box 只给服务自己的验证和 git 用）。工作树里的配置不对就不起 agy，Stream 带着原因，服务按没跑成换 Claude。"""
        tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
        self.refused = self.prepare(tk, t)
        if self.refused: return [sys.executable, "-c", ""], ""
        cmd = self._cmd(self.model(t), t.get("effort") or "", t["session_id"] if resume else (fork or ""), transport=self.transport(t))
        return cmd, self.stdin(prompt, t)

    def _cmd(self, model, effort, conv, skip_permissions=True, zero=False, transport=None, schema=None, keepalive=False):
        """按传输拼命令。stream-json 沿用官方无头模式；ACP 起本文件的外壳，提示只经 stdin 里的 JSON-RPC 发给 agy，不进 argv。
        schema 是旁听、验收判断要的结构化输出（只走零工具单轮）：stream-json 用官方的 --json-schema 交给它；ACP 没有这个参数，不带。
        keepalive=True 只给 ACP 外壳多一个 --keepalive（主人私聊常驻多轮）；不传时和原来一字不差。"""
        if (transport or self.transport()) == "acp":
            cmd = [sys.executable, os.path.abspath(__file__), "agy-acp", "--bin", self.bin(), "--model", model]
            if effort in AGY_TIERS or agy_tiered(model): cmd += ["--effort", effort]
            if conv: cmd += ["--session", conv]
            if zero: cmd += ["--zero"]
            if keepalive: cmd += ["--keepalive"]
            return cmd
        cmd = [self.bin(), "--input-format", "stream-json", "--output-format", "stream-json", "--model", model]
        if skip_permissions: cmd += ["--dangerously-skip-permissions"]
        cmd += ["--sandbox"]
        if effort in AGY_TIERS and not agy_tiered(model): cmd += ["--effort", effort]   # 模型名自带档位的（gemini-4-neon-high）再加 --effort agy 拒收（#127）：以模型名为准
        if conv: cmd += ["--conversation", conv]
        if schema: cmd += ["--json-schema", schema]
        return cmd

    def stdin(self, prompt, t=None):
        return prompt if self.transport(t) == "acp" else json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"

    def chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log, keepalive=False):
        """主控的一轮对话：工作区是服务给这个会话单独建的目录（ws），钩子和守则写在里面。返回 (命令, 标准输入, 不开工的原因)。
        keepalive=True：ACP 模式下命令多带 --keepalive（主人私聊常驻多轮）；标准输入仍是回落一次性进程用的原样提示。"""
        self.workspace = os.path.realpath(ws)
        self._zero_schema = False
        why = self._write_ws(tk, ws, rules_file, hook_log[:-4] + ".agents.json")
        if why: return None, "", why
        os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")   # 每轮重新核对钩子
        return self._cmd(model or self.conf["model"], effort, conv, keepalive=keepalive), self.stdin(prompt), ""

    def zero_chat(self, tk, ws, prompt, model, effort, rules_file, hook_log, schema=None):
        """零工具单轮：一次性、不续会话；钩子和守则照对话轮写进工作区，但命令行不传 --dangerously-skip-permissions，不自动批准任何工具
        （工具调用一律由钩子拒绝，带 schema 的轮只多放行交结果的内置 finish，见 zero_env）。schema 是旁听、验收判断要的结构化输出：stream-json 用官方的 --json-schema 交给它
        （2026-12-17 实测 agy 1.5.32）；ACP 没有这个参数，带了 schema 就不出命令。"""
        self.workspace = os.path.realpath(ws)
        self._zero_schema = bool(schema) and self.transport() != "acp"
        if schema and self.transport() == "acp": return None, "", tr("agents.acp_no_structured")
        why = self._write_ws(tk, ws, rules_file, hook_log[:-4] + ".agents.json")
        if why: return None, "", why
        os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")
        return self._cmd(model or self.conf["model"], effort, "", skip_permissions=False, zero=True, schema=schema), self.stdin(prompt), ""

    def chat_env(self, model, hook_log):
        e = {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_AGY_MODEL": model or self.conf["model"], "YB_AGY_DENY": "", "YB_AGY_TRANSPORT": self.transport()}
        if self.workspace: e["YB_AGY_WORKSPACE"] = self.workspace
        if self.config_digest: e["YB_AGY_CONFIG_SHA256"] = self.config_digest
        return e

    def zero_env(self, model, hook_log):
        """零工具单轮的环境：钩子继承 agy 的环境变量（实测），看到 YB_ZERO_TOOLS 就把每一个工具调用都回“拒绝”，不交给实例护栏判。
        带 schema 的轮（zero_chat 记在 _zero_schema 上，只有 stream-json）另给 YB_AGY_SCHEMA=1：钩子凭它只放行提交结构化结果的内置 finish，别的照旧拒；
        不带的轮（复盘、决策、ACP）这里一定不给，继承环境里有的也去掉。"""
        e = dict(self.chat_env(model, hook_log), YB_ZERO_TOOLS="1")
        if self._zero_schema: e["YB_AGY_SCHEMA"] = "1"
        else: e.pop("YB_AGY_SCHEMA", None)
        return e

    def chat_stream(self, model, hook_log, max_requests): return AgyStream(model or self.conf["model"], hook_log, max_requests)

    def stream(self, tk, t):
        st = AgyStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))
        st.trouble = self.refused
        return st

    def usage(self, tk):
        """agy usage 的输出：分组、窗口、剩余百分比、刷新时间，制表符分隔。刷新时间是 1970 的表示这组模型没在用。"""
        try: r = subprocess.run([self.bin(), "usage"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            log.exception("agy usage probe failed")
            return _usage(self, note=tr("agents.usage_crashed", getattr(tk, "LANG", "zh"), cmd="agy usage", label=self.label))
        if r.returncode: return _usage(self, note=T('agy usage 出错（{0}）：{1}', r.returncode, (r.stderr or r.stdout).strip()[-200:]))
        ws = []
        for line in r.stdout.splitlines():
            f = [x.strip() for x in line.split("\t")]
            if len(f) != 4 or not f[2].endswith("%"): continue
            try: left = max(0.0, min(1.0, float(f[2][:-1]) / 100))
            except ValueError: continue
            win = T('7 天') if "Weekly" in f[1] else T('5 小时') if "Five Hour" in f[1] else f[1]
            ws.append({"name": f"{f[0]} {win}", "left": left, "resets_at": _epoch(f[3])})
        return _usage(self, windows=ws) if ws else _usage(self, note=T('agy usage 的输出认不出来'))


def _epoch(s):
    """ISO 时间 → 时间戳；1970 年（没在用）、认不出来的给 None。"""
    import datetime
    try:
        moment = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if moment.utcoffset() is None: return None   # 没有偏移量的 ISO 时间不能按机器本地时间猜
        v = moment.timestamp()
    except ValueError: return None
    return v if v > 86400 else None


def _usage(ag, windows=(), note=""):
    """各家额度的统一形状：windows 里 left 是剩余比例（0-1），resets_at 是刷新时间戳（不知道是 None）；查不到 ok 是 False，note 写原因。"""
    return {"agent": ag.name, "ok": bool(windows), "windows": list(windows), "note": note}


class AgyStream:
    """agy 的 stream-json → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过我们的钩子、超了请求上限、agy 自己报错。"""
    quiet = True
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.buf, self.trouble, self.requests = "", "", "", 0
        self.usage = {"input": 0, "cached": 0, "output": 0}
        self.stream_open = False

    def feed(self, o):
        if not isinstance(o, dict): return []
        out, ev = [], o.get("event")
        if ev == "init":
            self.sid = o.get("conversation_id") or self.sid
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
            got = (o.get("init") or {}).get("model")
            if not agy_model_ok(self.model, got or ""): self.trouble = T('要的模型是 {0}，实际用了 {1}', self.model, got)
        elif ev == "step_update":
            s = o.get("step_update") or {}
            if s.get("step_type") == "agent_response":
                delta = s.get("text_delta") or ""
                if delta:
                    out += _claude_stream_text(delta, not self.stream_open)
                    self.stream_open = True
                    self.buf += delta
                if s.get("state") == "DONE":
                    self.requests += 1
                    u = s.get("usage") or {}
                    for k, n in (("input", "input_tokens"), ("cached", "cache_read_tokens"), ("output", "output_tokens")): self.usage[k] += u.get(n) or 0
                    if self.requests > self.max: self.trouble, self.trouble_kind = T('模型请求超过 {0} 次', self.max), 'agent'
                    out.append(self._msg([{"type": "text", "text": self.buf}] if self.buf.strip() else [],
                                         {"input_tokens": u.get("input_tokens") or 0, "cache_read_input_tokens": u.get("cache_read_tokens") or 0}))
                    self.buf = ""
                    self.stream_open = False
            elif s.get("step_type") == "tool":
                info = s.get("tool_info") or {}
                tid = f"agy-{s.get('step_index')}"
                if s.get("state") == "ACTIVE":   # 翻成 Claude 的工具名和参数名：服务按 Bash 的 command 认办事命令（tasks.py do 的名额）
                    name = AGY_TOOLS.get(s.get("tool_name") or "", s.get("tool_name"))
                    params = info.get("parameters") or {}
                    cl, conflict = _merge_aliases(params, _agy_keymap(name)) if isinstance(params, dict) else ({}, [])
                    for key in conflict: cl.pop(key, None)   # 事件流没有拒绝通道：两种写法打架时两边都不准下游看见
                    out.append(self._msg([{"type": "tool_use", "id": tid, "name": name, "input": cl}]))
                elif s.get("state") in ("DONE", "ERROR"):
                    out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": tid}]}})   # 真跑了的一步得经过护栏；ACP 由外壳按它当场的权限判定标明，stream-json 看钩子日志
                    bad_model = lambda actual: T('要的模型是 {0}，实际用了 {1}', self.model, actual)
                    missed = T('护栏钩子没管到第 %s 步（%s）')
                    if "hook_verified" in s:
                        bad_dec = s.get("hook_decision") is not None and s.get("hook_decision") != "allow"
                        if s.get("state") == "DONE" and (s.get("hook_verified") is not True or bad_dec):
                            self.trouble = missed % (s.get("step_index"), s.get("tool_name"))
                        elif s.get("hook_verified") is True and not bad_dec and not agy_model_ok(self.model, s.get("hook_model") or ""):
                            self.trouble = bad_model(s.get("hook_model"))
                    else:
                        seen = self._hooked()
                        bad = [r.get("model") for r in seen if not agy_model_ok(self.model, r.get("model") or "")]
                        if bad: self.trouble = bad_model(bad[0])
                        elif s.get("state") == "DONE":
                            hits = [r for r in seen if str(r.get("step")) == str(s.get("step_index"))]
                            if not hits or any(r.get("decision") != "allow" for r in hits):
                                self.trouble = missed % (s.get("step_index"), s.get("tool_name")) if seen else T('护栏钩子一次都没触发')
        elif ev == "result":
            r = o.get("result") or {}
            if r.get("status") != "SUCCESS": self.trouble = self.trouble or T('agy 报错：{0}', (r.get('error') or r.get('status') or '')[:200])
            else:
                out.append({"type": "result", "result": r.get("response") or "", "session_id": r.get("conversation_id") or self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": self.usage["input"]}]}, "agent_usage": dict(self.usage, requests=self.requests),
                            **({"structured_output": r["structured_output"]} if isinstance(r.get("structured_output"), dict) else {})})   # 按 --json-schema 出的对象才带；散文、别的形状不带
        return out

    def _msg(self, content, usage=None):
        m = {"content": content}
        if usage: m["usage"] = usage
        return {"type": "assistant", "parent_tool_use_id": None, "message": m}

    def _hooked(self):
        """钩子日志里的结构化记录（步号、模型、决定）；只认一行一个合法 JSON 的 AGY 账，拒绝和缺失都不算已放行。"""
        try:
            with open(self.hook_log, encoding="utf-8", errors="replace") as f: return [r for r in (_agy_hook_row(l) for l in f) if r]
        except OSError: return []


# ---------- 共用：别家工具调用翻成 Claude 的，过实例的整套护栏 ----------
HERE = os.path.dirname(os.path.abspath(__file__))


SERVICE_MARK = "yb-service-control"   # 和 hooks/scope_guard.py 的标记一字不差：放行的是本实例的服务通道命令
GUARD_REASON = []   # 最近一次 _guard 放行时护栏给的标记（permissionDecisionReason）；钩子入口都是单线程的独立进程


def guard_reason(): return GUARD_REASON[-1] if GUARD_REASON else ""


def _guard(tool, args, cwd, sid, env, capability="", native_tool="", raw_path=""):
    """Claude 形状的一次工具调用交给 agent_hook.py。返回 (放行, 原因, 改过的参数或 None)。出错由调用方按拦下处理。
    护栏放行时给的标记（服务通道命令）留在 GUARD_REASON，调用方用 guard_reason() 取。"""
    data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": cwd, "session_id": sid}
    if capability: data["yb_capability"] = capability
    if native_tool: data["yb_native_tool"] = native_tool
    if raw_path: data["yb_raw_path"] = raw_path   # 智能体写的原样路径：上面给护栏的已经解过软链，技能目录里的软链只有原样路径认得出来
    r = subprocess.run([sys.executable, os.path.join(HERE, "hooks", "agent_hook.py")], input=_canonical(data), capture_output=True, text=True,
                       timeout=55, cwd=cwd or None, env=dict(env, YB_GUARD_CALL="1"))   # YB_GUARD_CALL：护栏链据此把服务通道命令的标记带回来
    GUARD_REASON[:] = [""]
    if r.returncode: return False, r.stderr.strip() or T('护栏拦下（{0}）', r.returncode), None
    whole = _loads_strict(r.stdout) if r.stdout.strip() else {}
    o = whole.get("hookSpecificOutput") or {}
    GUARD_REASON[:] = [SERVICE_MARK if whole.get("yb_service_control") else str(o.get("permissionDecisionReason") or "")]
    return True, "", o.get("updatedInput")


def _abs(cwd, p): return os.path.realpath(_lexical(cwd, p))


def _lexical(cwd, p): return os.path.join(cwd or "/", os.path.expanduser(str(p)))


def _under(p, d): return bool(d) and (p == d or p.startswith(d.rstrip(os.sep) + os.sep))


# ---------- P1b MR6：范围编译进启动面；shell.exec 边界 ----------


def scope_caps_of(sc):
    """一份范围文件给出的原子能力，跟钩子（scope_guard.scope_caps）同一个口径：v2 按冻结词表展开，旧的 tools 严格翻译（大小写和别名不归一）。
    默认范围和只为搭沙箱的范围返回 None（它们不是工具白名单）；范围形状不对、读不出能力就抛 ValueError，调用方按更窄处理，不换成空列表接着跑。"""
    if not isinstance(sc, dict): raise ValueError("scope is not an object")
    if sc.get("profile") == "default" or sc.get("caps") == "*" or sc.get("box_only") is True: return None
    if sc == {"read": [], "actions": [], "devices": []}: return None
    if "caps" in sc: return permcaps.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    if "tools" in sc:
        caps = permcaps.translate_legacy_tools(sc["tools"])
        if sc.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")
        return caps
    raise ValueError("permission scope has neither caps nor tools")


def shell_boundary_scope(sc):
    """这份权限范围要不要 shell 读边界（P1b MR6）：带读边界（profile scoped、旧的 enforce_read、或 read 名单非空）并且给了 shell.exec。
    默认范围没有成员级读边界，不算；只为搭沙箱的空范围不算；范围读不出能力按要算（失败关闭：钩子那边读到同样的范围也是什么都不放）。"""
    try: caps = scope_caps_of(sc) or []
    except ValueError: return isinstance(sc, dict)
    return "shell.exec" in caps and bool(sc.get("profile") == "scoped" or sc.get("enforce_read") or sc.get("read"))


def pi_launch_tools(sc):
    """Pi 启动参数 --tools 按范围编译（P1b MR6）。bash 永远在、在最前：它是服务通道（python3 实例/tasks.py handback 这类）的运输工具，
    不等于给了 shell，普通命令由钩子按范围拦；read/write/edit 只在范围给了对应能力时才给。
    没有范围、默认范围、只为搭沙箱的范围照旧四个（旧版本、文档和测试都按 bash,read,write,edit 认）。"""
    caps = scope_caps_of(sc)
    if caps is None: return list(PI_ORDER)
    return [n for n in PI_ORDER if n == "bash" or permcaps.capability_of("pi", n) in caps]


def shell_boundary_required(env):
    """这次钩子调用要不要 shell 读边界：服务把这一轮的沙箱命令行写进了环境（YB_SHELL_BOX）就是要；没写就看范围文件自己要不要。
    没有范围文件（主控的对话轮）不要；范围文件读不出按要算，失败关闭。"""
    if str(env.get("YB_SHELL_BOX") or "").strip(): return True
    p = str(env.get("FCB_SCOPE") or "")
    if not p: return False
    try:
        with open(p) as f: sc = json.load(f)
    except (OSError, ValueError): return True
    return shell_boundary_scope(sc)


EXEC_ENV_WHITELIST = ("LANG", "LC_ALL", "LC_CTYPE", "TERM", "COLORTERM", "NO_COLOR", "TZ")


def clean_exec_env(raw, box_home=""):
    """Devin exec 自带的 env 严格白名单：只原样放行只影响显示/时区的 LANG、LC_ALL、LC_CTYPE、TERM、COLORTERM、NO_COLOR、TZ；
    白名单外的一律置空（包括 PATH、FCB_*/YB_*、LD_*/DYLD_*、PYTHON*、BASH_ENV、ENV、PROMPT_COMMAND、GIT_EDITOR、
    GIT_SEQUENCE_EDITOR、GIT_EXTERNAL_DIFF、GIT_CONFIG*、GIT_EXEC_PATH、GIT_SSH*、BASH_FUNC_* 以及任意其他未列键），
    以适配 updatedInput.env 的浅合并（被剔除的键不能只是省略，要显式写成空串盖掉原值）。提供 box_home 时 HOME 强制设为 box_home。"""
    out = {}
    if not isinstance(raw, dict): return out
    safe = set(EXEC_ENV_WHITELIST)
    for k, v in raw.items():
        k = str(k)
        out[k] = (v if isinstance(v, str) else "") if k in safe else ""
    if box_home: out["HOME"] = box_home
    return out


def boxed_shell(env, cmd):
    """一条 shell 命令改写成“先进这一轮的 bwrap，再执行原命令”。前缀由服务写进环境（tasks_run.shell_box_env），钩子只在后面接上引号包住的原命令。"""
    return str(env["YB_SHELL_BOX"]).strip() + " " + shlex.quote(str(cmd or ""))


def _hooked_ids(log, tag):
    """钩子日志里 tag 开头的行：{调用号: 决定}。"""
    try:
        with open(log, encoding="utf-8") as f: return {l.split()[1]: l.split()[2] for l in f if l.startswith(tag + " ") and len(l.split()) >= 3}
    except OSError: return {}


# ---------- Pi（pi.dev，接便宜的第三方模型当力工） ----------
# Pi 的内置工具 → Claude 的工具名；参数名 path → file_path。默认只给这四个（--tools），别的工具不在表里一律拦。
PI_TOOLS = permcaps.native_tool_map("pi")
# Pi 启动参数的顺序是它的稳定操作面：bash 在最前，旧版本、文档和测试都按 bash,read,write,edit 认。
PI_ORDER = ("bash", "read", "write", "edit")
PI_TOOLS = {name: PI_TOOLS[name] for name in PI_ORDER if name in PI_TOOLS}


def pi_hook(stdin, env=None):
    """Pi 的护栏扩展（hooks/pi_guard.mjs）每次工具调用跑这里：翻成 Claude 的调用交给实例护栏。返回 {"block", "reason", "input"}；出任何错都拦。"""
    env = os.environ if env is None else env
    no = lambda why: {"block": True, "reason": why}
    try:
        d = json.loads(stdin)
        name, args, cid, cwd = d.get("tool") or "", dict(d.get("input") or {}), str(d.get("id") or "?"), d.get("cwd") or ""
        dec = no(T('没跑完'))
        try:
            tool = PI_TOOLS.get(name, "")
            if not tool: dec = no(T('{0} 不在放行的工具里', name)); return dec
            capability = permcaps.capability_of("pi", name)
            if capability and capability in permcaps._deny_capabilities(env.get("YB_PI_DENY") or env.get("YB_ROLE_DENY")): dec = no(T('这个角色不能用 {0}', tool)); return dec
            raw = ""
            if tool == "Bash": cl = {"command": str(args.get("command") or "")}
            else:
                if not args.get("path"): dec = no(T('认不出要读写的路径，按拦下处理')); return dec
                fp = _abs(cwd, args["path"])
                if tool != "Read" and any(_under(fp, os.path.realpath(x)) for x in (env.get("YB_PI_PROTECT") or "").split(":") if x):
                    dec = no(T('Pi 自己的配置和会话目录不能改')); return dec
                cl, raw = {"file_path": fp}, _lexical(cwd, args["path"])
                if tool == "Write": cl["content"] = args.get("content") or ""
                if tool == "Edit":
                    eds = args.get("edits") if isinstance(args.get("edits"), list) else [args]
                    cl.update(old_string="\n".join(str(e.get("oldText") or "") for e in eds if isinstance(e, dict)),
                              new_string="\n".join(str(e.get("newText") or "") for e in eds if isinstance(e, dict)))
            ok, why, upd = _guard(tool, cl, cwd, env.get("PI_SESSION_ID") or "", env, capability, name, raw)
            if not ok: dec = no(why); return dec
            if not upd: dec = {"block": False}; return dec
            if tool == "Bash" and set(upd) <= {"command"}: dec = {"block": False, "input": {"command": upd.get("command", cl["command"])}}; return dec
            dec = no(T('护栏改了参数，换不回 Pi 的写法')); return dec
        finally:
            with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"PI {cid} {'deny' if dec.get('block') else 'ok'} {name}\n")   # 服务按调用号核对每一步都经过了这里
    except Exception as e:
        return no(T('护栏没跑成（{0}），按拦下处理。', type(e).__name__))


class Pi:
    """Pi 编程智能体（npm @earendil-works/pi-coding-agent，pi.dev），用主人配的第三方模型（OpenAI 兼容接口之类，按 token 付费）当力工。
    Pi 没有权限确认，只能靠扩展拦（官方 docs/security.md：安全边界靠沙箱）。所以：
    - 任务层整个 Pi 进程跑在服务的 bwrap 沙箱里（跟 ZCode 一样：独立 clone、看不到 Claude 的登录态和私密路径、服务替它推分支、失败换 Claude）。
    - 每次工具调用由服务的扩展 hooks/pi_guard.mjs 交给实例护栏（tool_call 事件能拦，2026-12-04 实测：扩展抛错也按拦下）；
      -ne 关掉别的扩展，--no-approve 不加载项目里的 .pi 配置，--no-mcp、-ns、-np 不加载 MCP、技能、模板，--tools 只给四个工具。
    - 配置目录（--agent-dir，模型和提供方）每轮由服务重写，文件工具改它由护栏拦；会话在任务自己的目录。按调用号核对每一步都经过了护栏，模型不对、超请求数就停。
    配置：bin（pi 的 cli.js 或 .bin/pi）、model（provider/id）、providers（写进 models.json，key 用 "$变量名" 从 env 取）、env、env_file、max_min、max_requests。"""
    name, label = "pi", "Pi"
    discover = False   # 没有官方的列模型命令：要写配置才可用
    login_cmd = None    # 用配置里 providers 的密钥，不用登录
    efforts = ("low", "medium", "high", "xhigh", "max")
    boxed = True
    fork = compact = budget = terminal = False
    caps = dict(NO_CAPS, oneshot=True, resume=True, text_stream=True, shell_qualifier=True)   # 带限定的 shell 靠扩展钩子按命令前缀拦

    def __init__(self, conf=None): self.conf = conf or {}

    def tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

    # 程序和 node 都走 _which_secure：PATH 里的空项、点号和相对项不看（agy、Devin 的 bin() 同一规矩）
    def cli(self): return os.path.realpath(os.path.expanduser(_pinned(self) or live_bin("pi") or self.conf.get("bin") or _which_secure("pi") or "/nonexistent/pi"))

    def node(self): return os.path.realpath(_which_secure("node") or "/nonexistent/node")

    def argv0(self): return [self.node(), self.cli()] if self.cli().endswith((".js", ".mjs")) else [self.cli()]

    def ready(self):
        return bool(self.conf.get("model")) and bool(self.conf.get("providers")) and os.path.isfile(self.cli()) and \
            (os.access(self.node(), os.X_OK) or not self.cli().endswith((".js", ".mjs"))) and bool(shutil.which("bwrap"))

    def required_missing(self):
        return [k for k in ("providers",) if not self.conf.get(k)]

    def model(self, t=None): return (t or {}).get("model") or self.conf["model"]

    def home(self, tk, t): return os.path.join(tk.TASK_ROOT, "agents", str(t["id"]))

    def hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "pi-hooks.log")

    def _agent_dir(self, tk, d, rules_file):
        """Pi 的配置目录：models.json（主人配的提供方）、settings.json、守则。每轮重写。"""
        os.makedirs(d, mode=0o700, exist_ok=True)
        tk.fsio.write(os.path.join(d, "models.json"), json.dumps({"providers": self.conf.get("providers") or {}}), 0o600)
        tk.fsio.write(os.path.join(d, "settings.json"), json.dumps({"defaultProjectTrust": "deny", "quietStartup": True}))
        try:
            with open(rules_file, encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
        except OSError: rules = ""
        tk.fsio.write(os.path.join(d, "rules.md"), rules)
        return d

    def reads(self):
        """沙箱里只读放回的：pi 装在哪（整个 node_modules）、node 本身、配置里另写的。"""
        out, c = [], self.cli()
        while c != os.path.dirname(c) and os.path.basename(c) != "node_modules": c = os.path.dirname(c)
        out.append(c if os.path.basename(c) == "node_modules" else os.path.dirname(self.cli()))
        out.append(os.path.dirname(os.path.dirname(self.node())))
        return out + [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

    def binds(self, tk, t):
        """会话目录、配置目录可写（Pi 要在配置目录里写锁和 auth.json，只读就起不来，2026-12-04 实测）；配置每轮由服务重写，文件工具改它由护栏拦；共用的构建缓存可写。"""
        h = self.home(tk, t); os.makedirs(os.path.join(h, "sessions"), mode=0o700, exist_ok=True); os.chmod(h, 0o700)
        ad = self._agent_dir(tk, os.path.join(h, "agent"), tk.rules_for_task(t))
        log = self.hook_log(tk, t); os.makedirs(os.path.dirname(log), exist_ok=True)
        if not os.path.exists(log): tk.fsio.write(log, "")
        a = ["--bind", h, h, "--bind", log, log]   # 钩子账在任务目录（箱里目录只读）：只把这一份文件绑回去给箱里的钩子追加
        for p in self.conf.get("write") or []:
            p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
        return a

    def _env(self, hook_log, deny, protect):
        e = {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_PI_DENY": ",".join(deny), "YB_PI_PROTECT": ":".join(protect),
             "YB_PY": sys.executable, "YB_AGENTS": os.path.abspath(__file__), "PI_OFFLINE": "1"}
        ef = self.conf.get("env_file")
        if ef:
            try:
                with open(os.path.expanduser(ef), encoding="utf-8") as f:
                    for l in f:
                        k, s, v = l.strip().partition("=")
                        if s and k and not k.startswith("#"): e[k.replace("export ", "").strip()] = v.strip().strip('"').strip("'")
            except OSError: pass
        return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

    def env(self, tk, t):
        g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
        n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
        deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
        h = self.home(tk, t)
        return dict(self._env(self.hook_log(tk, t), deny, [os.path.join(h, "agent"), os.path.join(h, "sessions")]),
                    GIT_AUTHOR_NAME=n, GIT_AUTHOR_EMAIL=m, GIT_COMMITTER_NAME=n, GIT_COMMITTER_EMAIL=m)   # 这份环境服务的验证、git 也用：HOME 只给 pi 进程（见 command）

    def _cmd(self, agent_dir, sessions, sid, model, effort, tools=None):
        cmd = self.argv0() + ["--mode", "json", "--agent-dir", agent_dir, "--session-dir", sessions, "--session-id", sid,
                              "-ne", "-e", os.path.join(HERE, "hooks", "pi_guard.mjs"), "--no-approve", "--no-mcp", "-ns", "-np",
                              "--tools", ",".join(tools or PI_TOOLS), "--model", model, "--append-system-prompt", os.path.join(agent_dir, "rules.md")]
        return cmd + (["--thinking", effort] if effort in ("low", "medium", "high", "xhigh", "max") else [])

    def launch_tools(self, t):
        """这一轮的 --tools 按任务带的权限范围编译（P1b MR6，pi_launch_tools）。没有权限范围（只为搭沙箱的范围、默认范围）照旧四个；
        带了范围读不出就只留服务通道 bash，钩子那边同样失败关闭，不放行任何普通命令。"""
        if not t.get("scope") or t.get("box_scope") or t.get("scope_profile") == "default": return list(PI_ORDER)
        try:
            with open(t["scope"]) as f: sc = json.load(f)
            return pi_launch_tools(sc)
        except (OSError, ValueError): return ["bash"]   # 范围读不出、形状不对：只给服务通道（钩子读到同样的范围也是什么都不放）

    def command(self, tk, t, prompt, resume, fork, box):
        """沙箱里跑 pi --mode json。提示走标准输入，不进命令行。同一个 --session-id：有就接着，没有就新开。"""
        if not box: raise RuntimeError(T('{0} 只在沙箱里跑，沙箱没搭成', self.label))
        os.makedirs(os.path.dirname(self.hook_log(tk, t)), exist_ok=True)
        tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
        h = self.home(tk, t)
        return box + ["env", f"HOME={h}"] + self._cmd(os.path.join(h, "agent"), os.path.join(h, "sessions"), t["session_id"], self.model(t), t.get("effort") or "", self.launch_tools(t)), prompt

    def chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log):
        """主控的一轮：不进沙箱（跟 agy 一样靠护栏），配置和会话放在钩子日志旁边（实例目录里，智能体改不了）。"""
        import uuid
        base = hook_log[:-4] + ".pi"
        ad, ss = self._agent_dir(tk, os.path.join(base, "agent"), rules_file), os.path.join(base, "sessions")
        os.makedirs(ss, mode=0o700, exist_ok=True); tk.fsio.write(hook_log, "")
        return self._cmd(ad, ss, conv or str(uuid.uuid4()), model or self.conf["model"], effort), prompt, ""

    def chat_env(self, model, hook_log): return self._env(hook_log, [], [hook_log[:-4] + ".pi"])

    def chat_stream(self, model, hook_log, max_requests): return PiStream(model or self.conf["model"], hook_log, max_requests)

    def stream(self, tk, t): return PiStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))

    def usage(self, tk): return _usage(self, note=T('Pi 用的是第三方模型，按 token 付费给提供方，没有额度窗口可查'))


class PiStream:
    """pi --mode json 的事件 → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过护栏、超了请求上限、模型报错。"""
    quiet, noise = True, '"type":"message_update"'   # 逐字的增量不进日志
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.last, self.trouble, self.err, self.requests = "", "", "", "", 0
        self.usage = {"input": 0, "cached": 0, "output": 0}
        self.stream_open = False

    def feed(self, o):
        if not isinstance(o, dict): return []
        typ, out = o.get("type"), []
        if typ == "session":
            self.sid = o.get("id") or self.sid
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        elif typ == "message_start" and (o.get("message") or {}).get("role") == "assistant":
            self.stream_open = False   # 下一段文字是新的一条助手消息：第一个增量重新开 partial
        elif typ == "message_update":
            a = o.get("assistantMessageEvent") or {}
            if a.get("type") == "text_delta" and (a.get("delta") or ""):
                out += _claude_stream_text(a.get("delta") or "", not self.stream_open)
                self.stream_open = True
        elif typ == "message_end" and (o.get("message") or {}).get("role") == "assistant":
            self.stream_open = False
            m = o["message"]
            got = f"{m.get('provider')}/{m.get('model')}"
            if self.model not in (got, m.get("model")): self.trouble = T('要的模型是 {0}，实际用了 {1}', self.model, got)
            self.err = T('Pi 报错：{0}', str(m.get('errorMessage') or m.get('stopReason'))[:200]) if m.get("stopReason") in ("error", "aborted") else ""   # Pi 自己会重试：到收尾还是错才算
            self.requests += 1
            if self.requests > self.max: self.trouble, self.trouble_kind = T('模型请求超过 {0} 次', self.max), 'agent'
            u = m.get("usage") or {}
            for k, n in (("input", "input"), ("cached", "cacheRead"), ("output", "output")): self.usage[k] += u.get(n) or 0
            blocks = []
            for b in m.get("content") or []:
                if b.get("type") == "text" and (b.get("text") or "").strip(): blocks.append({"type": "text", "text": b["text"]})
                elif b.get("type") == "toolCall":   # 翻成 Claude 的工具名：服务按 Bash 的 command 认办事命令
                    a = b.get("arguments") or {}
                    a = {("file_path" if k == "path" else k): v for k, v in a.items()} if isinstance(a, dict) else {}
                    blocks.append({"type": "tool_use", "id": b.get("id"), "name": PI_TOOLS.get(b.get("name"), b.get("name")), "input": a})
            txt = "".join(b["text"] for b in blocks if b["type"] == "text")
            if txt: self.last = txt
            out.append({"type": "assistant", "parent_tool_use_id": None,
                        "message": {"content": blocks, "usage": {"input_tokens": u.get("input") or 0, "cache_read_input_tokens": u.get("cacheRead") or 0}}})
        elif typ == "tool_execution_end":
            cid = str(o.get("toolCallId"))
            out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": cid}]}})
            seen = _hooked_ids(self.hook_log, "PI")
            if not o.get("isError") and seen.get(cid) != "ok":
                self.trouble = T('护栏钩子没管到这一步（{0}）', o.get('toolName')) if seen else T('护栏钩子一次都没触发')
        elif typ == "agent_settled":
            if o.get("aborted") or self.err: self.trouble = self.trouble or self.err or T('Pi 中途停了')
            elif not self.trouble:
                out.append({"type": "result", "result": self.last, "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": self.usage["input"]}]}, "agent_usage": dict(self.usage, requests=self.requests)})
        return out


# ---------- Devin（Cognition 的 Devin CLI，本机跑，走 ACP） ----------
# Devin 的原生工具名只经 permcaps 的能力映射归一；实例护栏仍吃 Claude 形状。配置 tools 不再是权限口子。
DEVIN_TOOLS = permcaps.native_tool_map("devin")
# 老 Devin 会话和既有安装里出现过小写 glob；真机工具清单没有这个名字，所以不进 permcaps 的证据映射，
# 只在适配层当 find_file_by_name 的兼容别名收下，能力判定不变。
if "find_file_by_name" in DEVIN_TOOLS: DEVIN_TOOLS["glob"] = DEVIN_TOOLS["find_file_by_name"]
DEVIN_THOUGHTS = ("low", "medium", "high", "xhigh", "max")
DEVIN_IMPORTS = ("cursor", "windsurf", "claude", "copilot", "codex", "kiro", "opencode", "zed", "cloud")


# ---------- Devin 云端会话（devin acp --cloud，规格 9.1、9.3） ----------
# 云端事件的包法只在 2026-12-05 的真机上看过一部分（发提示之后的形状没验证）：字段路径都经下面这几个函数找，真机回归时只改这里。
CLOUD_PLATFORMS = ("linux", "macos", "windows")
CLOUD_DENY = re.compile(r"lightning|free", re.I)   # 极速档要花钱；免费档官方不让服务开的会话用（发提示时被拒 -32001，而且那一轮按额度计）
CLOUD_SENDER = ("sender", "initiator", "createdBy", "created_by", "userInfo", "user_info", "email", "userEmail", "user_email", "emailAddress")   # 事件 _meta 里带发起人姓名邮箱的字段
CLOUD_NAME_KEYS = ("name", "displayName", "display_name", "fullName", "full_name", "firstName", "first_name", "lastName", "last_name", "login", "username")
_MAIL_RE = re.compile(r"(?:(?<![A-Za-z0-9_.+-])[A-Za-z0-9_.+-]+|(?<![\w.+-])[\w.+-]*[^\W\x00-\x7f])@(?:[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+(?![A-Za-z0-9_])|[\w-]+(?:\.[\w-]+)+)")   # 紧挨 @ 的是英文就只认那段英文（左边的汉字是正文）；紧挨 @ 的是汉字（张三@qq.com）整段算账户名


def cloud_find(obj, key):
    """在嵌套的事件里找第一个叫 key 的字段。"""
    if isinstance(obj, dict):
        if key in obj: return obj[key]
        for v in obj.values():
            r = cloud_find(v, key)
            if r is not None: return r
    elif isinstance(obj, list):
        for v in obj:
            r = cloud_find(v, key)
            if r is not None: return r
    return None


def cloud_status(u):
    """status_update 事件里的状态（statusEnum：blocked 是 Devin 做完在等人）；不是状态事件返回空串。"""
    v = cloud_find(u, "statusEnum") if isinstance(u, dict) and (u.get("sessionUpdate") == "status_update" or "statusEnum" in json.dumps(u)) else None
    return v if isinstance(v, str) else ""


def cloud_gpu(u):
    """申请显卡等设备的 permission_request 事件（permissionType: session_devices）：返回会话链接（空串也算有），不是这种事件返回 None。"""
    if not isinstance(u, dict) or cloud_find(u, "permissionType") != "session_devices": return None
    v = cloud_find(u, "cognition.ai/url")
    return v if isinstance(v, str) else ""


def cloud_acu(u):
    """事件里的累计用量（cognition.ai/acuAmount、cognition.ai/overageDollars）：没有返回空 dict。事件名叫 acu_consumption_at_last_user_interaction，按累计值记（取最大，不相加）。"""
    out = {}
    for src, dst in (("cognition.ai/acuAmount", "acu"), ("cognition.ai/overageDollars", "overage")):
        v = cloud_find(u, src)
        if isinstance(v, (int, float)) and not isinstance(v, bool): out[dst] = float(v)
    return out


def cloud_repos(v):
    """repos 选项的当前值（可能是字符串、列表或空）→ 仓库名列表。"""
    if v in (None, ""): return []
    if isinstance(v, str): return [x for x in re.split(r"[,\s]+", v) if x]
    if isinstance(v, list): return [str(x) for x in v if x]
    return [str(v)]


def cloud_names(obj, out):
    """事件里发起人的姓名收进 out，后面日志里再出现也要去掉。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in CLOUD_SENDER and isinstance(v, dict):
                for kk, vv in v.items():
                    if kk in CLOUD_NAME_KEYS and isinstance(vv, str) and len(vv.strip()) >= 2: out.add(vv.strip())
            cloud_names(v, out)
    elif isinstance(obj, list):
        for v in obj: cloud_names(v, out)


def cloud_redact(s, names=()):
    """文字里的邮箱和已知的发起人姓名换成 ***。"""
    s = _MAIL_RE.sub("***", s)
    for n in sorted(names, key=len, reverse=True):
        s = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])", "***", s) if n.isascii() else s.replace(n, "***")
    return s


def cloud_scrub(obj, names=()):
    """云端事件落日志前去掉发起人的姓名邮箱：带这些名字的字段整个删，文字里的邮箱和已知姓名换掉。"""
    if isinstance(obj, dict): return {k: cloud_scrub(v, names) for k, v in obj.items() if k not in CLOUD_SENDER}
    if isinstance(obj, list): return [cloud_scrub(v, names) for v in obj]
    if isinstance(obj, str): return cloud_redact(obj, names)
    return obj


def cloud_check(want, got):
    """开完云端会话后核对 platform、devin_version、repos 三个选项的当前值和要的一致（每次都显式设，不靠默认）。want：{platform, version, repos}；
    got：{platform, devin_version, repos, versions}。返回问题说明，对上了返回空串。极速（lightning）和免费（free）档不开工：前者花钱，后者官方不让服务开的会话用。"""
    ver, plat = want.get("version") or "", want.get("platform") or ""
    if not ver or CLOUD_DENY.search(ver): return T('云端的档 {0} 是极速或免费档，不开工（极速要花钱，免费档官方不让服务开的会话用）', ver or T('没写'))
    cur = got.get("devin_version")
    if cur and CLOUD_DENY.search(str(cur)): return T('云端实际用的档是 {0}（极速或免费档），不发提示', cur)
    if got.get("versions") and ver not in got["versions"]: return T('配置的云端档 {0} 不在 Devin 的 devin_version 选项里，不开工，请对照 Devin 后台改配置', ver)
    if cur != ver: return T('要的云端档是 {0}，实际是 {1}', ver, cur or T('认不出'))
    if got.get("platform") != plat: return T('要的云端平台是 {0}，实际是 {1}', plat, got.get('platform') or T('认不出'))
    w, g = sorted(x.lower() for x in want.get("repos") or []), sorted(x.lower() for x in cloud_repos(got.get("repos")))
    if g != w: return T('要的云端仓库是 {0}，实际是 {1}（只有主人列进名单的仓库能上云）', T('、').join(w) or T('空'), T('、').join(g) or T('空'))
    return ""


def devin_split(name):
    """配置里的 Devin 模型名（devin models list 的写法）→ (系列, 思考档或空串, 速度)。名字带 -lightning 是 ultrafast（收费），不带是 standard；
    系列是去掉结尾的 -lightning 和思考档后缀剩下的。ACP 把模型拆成 model、thought_level、speed 三个会话选项，model 选项每个系列只有一个值（swe-2-1-medium），
    所以拿它比较前也要同样去掉思考档后缀。"""
    n, speed = str(name or ""), "standard"
    if n.endswith("-lightning"): n, speed = n[:-len("-lightning")], "ultrafast"
    head, _, tail = n.rpartition("-")
    return (head, tail, speed) if head and tail in DEVIN_THOUGHTS else (n, "", speed)


def devin_values(options):
    """ACP 选项的取值列表摊平成字符串列表：可能是 {value} 的列表，也可能按组嵌套（{group, options}）。认不出的跳过。"""
    out = []
    for x in options or []:
        if isinstance(x, dict) and isinstance(x.get("options"), list): out += devin_values(x["options"])
        elif isinstance(x, dict) and isinstance(x.get("value"), str): out.append(x["value"])
        elif isinstance(x, str): out.append(x)
    return out


def devin_options(res):
    """session/new、session/load、session/set_config_option 的返回里的 configOptions → {选项名: 当前值}，和 {选项名: 可选值列表}。"""
    cur, vals = {}, {}
    for x in (res or {}).get("configOptions") or []:
        if isinstance(x, dict) and x.get("id"): cur[x["id"]] = x.get("currentValue"); vals[x["id"]] = devin_values(x.get("options"))
    return cur, vals


def devin_want(name, models):
    """要的三个选项值 {model, thought_level, speed}。model 是 model 选项里同系列的那个值，找不到是 None；名字没写思考档的 thought_level 是 None（不管它）。"""
    fam, th, sp = devin_split(name)
    return {"model": next((v for v in models or [] if devin_split(v)[0] == fam), None), "thought_level": th or None, "speed": sp}


def devin_check(name, got):
    """开完会话后核对实际用的模型：系列相同、思考档相同、速度相同。got 是 {model, thought_level, speed, models}（当前值和 model 选项的全部值）。
    返回问题说明，对上了返回空串。速度是防花钱的：要 standard 实际 ultrafast 必须停；选项里没有 speed 时，只有要 ultrafast 才算认不出。"""
    fam, th, sp = devin_split(name)
    models, cur = got.get("models") or [], got.get("model")
    if models and fam not in {devin_split(v)[0] for v in models}:
        return T('配置的模型 {0}（系列 {1}）不在 Devin 的模型选项里（有 {2}），不开工，请对照 devin models list 改配置', name, fam, T('、').join(models)[:200])
    if devin_split(cur or "")[0] != fam: return T('要的模型是 {0}，实际用了 {1}', name, cur or T('认不出的模型'))
    if th and got.get("thought_level") != th: return T('要的思考档是 {0}，实际是 {1}（模型 {2}）', th, got.get('thought_level') or T('认不出'), name)
    spd = got.get("speed")
    if spd is None and sp == "standard": return ""
    if spd != sp: return T('要的速度是 {0}，实际是 {1}（ultrafast 要花钱，不开工）', sp, spd or T('认不出'))
    return ""


def devin_hook_cmd():
    """写进 Devin 配置的钩子命令：和 agy 同一个监管进程。路径按 shell 加引号，空格、中文路径不会拆错。"""
    here = os.path.dirname(os.path.abspath(__file__))
    return " ".join(shlex.quote(x) for x in ("/bin/sh", os.path.join(here, "hooks", "devin_hook.sh"), sys.executable, os.path.abspath(__file__), str(HOOK_LIMIT_S)))


def devin_config(tk, d, model, rules_file):
    """Devin 这一轮用的配置目录（XDG_CONFIG_HOME）：不导入别家工具的配置（主人的 ~/.claude、MCP、技能都不进来，2026-12-04 实测），
    不开子智能体、不自动更新；每个工具调用先过服务的钩子；守则写成全局规则 AGENTS.md。返回 config.json 的路径。"""
    c = os.path.join(d, "devin"); os.makedirs(c, mode=0o700, exist_ok=True)
    hook = {"matcher": "", "hooks": [{"type": "command", "command": devin_hook_cmd(), "timeout": 60}]}
    cf = os.path.join(c, "config.json")
    tk.fsio.write(cf, json.dumps({"agent": {"model": model}, "read_config_from": dict({k: False for k in DEVIN_IMPORTS}, agents_standard=True),
                                  "subagents_enabled": False, "attribution": False, "auto_update": False, "notify": "never",
                                  "hooks": {"PreToolUse": [hook]}}))
    tk.fsio.write(os.path.join(c, "mcp_config.json"), json.dumps({"mcpServers": {}}))
    try:
        with open(rules_file, encoding="utf-8") as f: rules = f.read()
    except OSError: rules = ""
    tk.fsio.write(os.path.join(c, "AGENTS.md"), rules)
    return cf


def devin_hook(stdin, env=None):
    """Devin 的 PreToolUse 钩子：翻成 Claude 的调用交给实例护栏。返回 (退出码, 标准输出)：2 是拦下（Devin 的钩子别的退出码、超时都是放行，所以出任何错都返回 2）。"""
    env = os.environ if env is None else env
    no = lambda why: (2, json.dumps({"decision": "block", "reason": why}, ensure_ascii=False))
    try:
        d = _loads_strict(stdin)
        if not isinstance(d, dict): raise ValueError("hook event is not an object")
        if d.get("hook_event_name") != "PreToolUse": return no(T('这条钩子只接 PreToolUse'))
        name, args, cid = d.get("tool_name") or "", dict(d.get("tool_input") or {}), str(d.get("tool_use_id") or "?")
        cwd = env.get("DEVIN_PROJECT_DIR") or os.getcwd()
        dec = no(T('没跑完'))
        try:
            if env.get("YB_ZERO_TOOLS") == "1": dec = no("this turn must not use any tool"); return dec
            capability = permcaps.capability_of("devin", name)
            original_name = name   # Devin 自己的计划工具：不碰文件、不跑命令，不过护栏；finally 里照样按调用号记一行，工具跑完时的核对才对得上
            if name == "request_scope":   # Devin 要读写工作区外的目录前先申请范围：按读、写那个路径过护栏
                name, args = ("write" if args.get("scope") == "write" else "read"), {"file_path": args.get("path") or ""}
            tool = DEVIN_TOOLS.get(name, "")
            if not tool: dec = no(T('{0} 不在放行的工具里', name)); return dec
            if not capability and name == "glob": capability = permcaps.capability_of("devin", "find_file_by_name")
            if capability and capability in permcaps._deny_capabilities(env.get("YB_DEVIN_DENY") or env.get("YB_ROLE_DENY")): dec = no(T('这个角色不能用 {0}', tool)); return dec
            raw = ""
            own = [os.path.realpath(x) for x in (env.get("XDG_CONFIG_HOME"), os.path.join(env.get("HOME") or "/nonexistent", ".local", "share", "devin")) if x]
            if tool in ("Read", "Write", "Edit", "NotebookRead", "NotebookEdit"):
                pkeys = [k for k in ("file_path", "notebook_path") if k in args]
                if not pkeys: dec = no(T('认不出要读写的路径，按拦下处理')); return dec
                for k in pkeys:
                    if not isinstance(args.get(k), str) or not args.get(k): dec = no(T('认不出要读写的路径，按拦下处理')); return dec
                    fp = _abs(cwd, args[k])
                    if any(_under(fp, o) for o in own): dec = no(T('Devin 自己的配置和登录目录不能碰')); return dec
                    if not raw: raw = _lexical(cwd, args[k])
                    args[k] = fp
            if tool == "Bash" and any(x in str(args.get("command")) for x in ("credentials.toml", ".local/share/devin", env.get("XDG_CONFIG_HOME") or "\0")):
                dec = no(T('不能碰 Devin 的配置和登录凭据')); return dec
            # 带读边界又给了 shell 的范围：命令改写进按同一份范围搭的 bwrap 再执行（P1b MR6）。服务没给这一轮的沙箱命令行、或者改写表达不了，就不放行原命令。
            boxed = tool == "Bash" and shell_boundary_required(env)
            ok, why, upd = _guard(tool, args, cwd, d.get("session_id") or "", env, capability, original_name, raw)
            if not ok: dec = no(why); return dec
            if boxed and guard_reason() == SERVICE_MARK: boxed = False   # 服务通道命令不改写，照旧在箱外跑
            if boxed and not str(env.get("YB_SHELL_BOX") or "").strip(): dec = no(tr("agents.shell_box_missing")); return dec
            env_upd = None   # exec/Bash 的 env 不论是否进改写箱都按同一份清洗收敛（含 SERVICE_MARK 箱外路径）
            if tool == "Bash" and "env" in args:
                if not isinstance(args.get("env"), dict): dec = no(tr("agents.shell_rewrite_unmappable")); return dec
                env_upd = clean_exec_env(args.get("env"), env.get("YB_SHELL_HOME") or "")
            # 搜索带上排除（P1b MR5 裁定 1）会给 grep 加 glob_pattern：它是 Devin grep 自己的参数，换得回去；别的多出来的键换不回
            if upd and any(k not in args for k in upd) and not (name == "grep" and set(upd) - set(args) <= {"glob_pattern"}): dec = no(T('护栏改了参数，换不回 Devin 的写法')); return dec
            if tool == "Bash" and "YB_XDG_ORIG" in env:   # devin 进程的 XDG_CONFIG_HOME 是服务给的，它跑的命令换回主人原来的（git、gh 照常找配置）
                import shlex
                orig = env["YB_XDG_ORIG"]
                upd = dict(upd or {}, command=("unset XDG_CONFIG_HOME; " if not orig else f"export XDG_CONFIG_HOME={shlex.quote(orig)}; ") + str((upd or args).get("command") or ""))
            if boxed:
                if not isinstance((upd or args).get("command"), str): dec = no(tr("agents.shell_rewrite_unmappable")); return dec
                upd = dict(upd or {}, command=boxed_shell(env, (upd or args).get("command") or ""))
            if env_upd is not None: upd = dict(upd or {}, env=env_upd)
            if not upd: dec = (0, ""); return dec
            dec = (0, json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": upd}}, ensure_ascii=False)); return dec
        finally:
            with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"DEVIN {cid} {'deny' if dec[0] else 'ok'} {name}\n")
    except Exception as e:
        return no(T('护栏没跑成（{0}），按拦下处理。', type(e).__name__))


_ACP_CORE = None


def _acp_core():
    """同目录的 acp.py 按路径加载：agents.py 在实例里是独立文件，不能靠仓库的包结构。"""
    global _ACP_CORE
    if _ACP_CORE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "acp.py")
        spec = importlib.util.spec_from_file_location("yb_acp_" + str(abs(hash(path))), path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        _ACP_CORE = m
    return _ACP_CORE


def acp_reason(e):
    """ACP 协议错误翻成给人看的一句；对端返回的原文接在后面。"""
    key = {"bad_json": "agents.acp_bad_json", "too_long": "agents.acp_too_long", "eof": "agents.acp_eof",
           "id_mismatch": "agents.acp_id_mismatch", "protocol_version": "agents.acp_protocol_version",
           "cancelled": "agents.acp_cancelled", "io": "agents.acp_io"}.get(getattr(e, "code", ""), "agents.acp_error")
    return tr(key, detail=(getattr(e, "detail", "") or "")[:200])


def devin_acp(argv, stdin, stdout):
    """服务和 devin acp 之间的小客户端：传输走 acp.py 的 JSON-RPC 内核；这里只留 Devin 的云端、模型和事件适配。
    --cloud：每次都显式设 platform、devin_version、repos 并核对；事件和日志落盘前去掉发起人的姓名邮箱；显卡同意后重接同一个会话。"""
    import argparse, queue, threading
    import signal
    acp = _acp_core()
    a = argparse.ArgumentParser(); a.add_argument("--bin"); a.add_argument("--model"); a.add_argument("--config"); a.add_argument("--xdg"); a.add_argument("--session", default=""); a.add_argument("--stderr", default="")
    a.add_argument("--cloud", action="store_true"); a.add_argument("--platform", default=""); a.add_argument("--cversion", default=""); a.add_argument("--repos", default=""); a.add_argument("--cwd", default="")
    a.add_argument("--agent-type", default="")
    o = a.parse_args(argv)
    prompt = stdin.read()
    env = dict(os.environ, XDG_CONFIG_HOME=o.xdg, YB_XDG_ORIG=os.environ.get("XDG_CONFIG_HOME", ""))
    def die_with_me():
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL)
    errf, err0 = (open(o.stderr, "a"), os.path.getsize(o.stderr)) if o.stderr else (None, 0)
    cwd = o.cwd or os.getcwd()
    cmd = [o.bin, "--config", o.config, "acp"] + (["--cloud"] if o.cloud else ["--model", o.model]) + (["--agent-type", o.agent_type] if o.agent_type else [])
    proc = _spawn_group(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE if o.cloud and errf else errf,
                        cwd=cwd, env=env, preexec_fn=die_with_me)
    client = acp.Client(proc)
    names, sidbox, cp = set(), [""], [None]
    def rescrub():
        if not (o.cloud and cp[0] and o.stderr): return
        cp[0].join(1)
        try:
            with open(o.stderr, "r+b") as f:
                f.seek(err0); raw = f.read().decode("utf-8", "replace"); f.seek(err0); f.truncate(); f.write(cloud_redact(raw, names).encode("utf-8"))
        except OSError: pass
    def on_term(*_):
        if o.cloud:
            try: client.cancel_signal(sidbox[0])
            except (BrokenPipeError, OSError, ValueError):
                client.kill_group(); rescrub(); os._exit(143)   # 取消写不进去时立刻硬杀，不把异常盖成静默成功
            time.sleep(0.3)   # 云端会话关掉终端也不停：先给它取消，再杀本机客户端
        client.kill_group()
        rescrub()
        os._exit(143)
    signal.signal(signal.SIGTERM, on_term)
    def emit(**k):
        if o.cloud: k = cloud_scrub(k, names)
        stdout.write(json.dumps(k, ensure_ascii=False) + "\n"); stdout.flush()
    if o.cloud and errf:
        def cp_err():
            for line in client.p.stderr: errf.write(cloud_redact(line.decode("utf-8", "replace") if isinstance(line, bytes) else line, names)); errf.flush()
        cp[0] = threading.Thread(target=cp_err, daemon=True); cp[0].start()
    def fail(msg):
        try:
            with open(o.stderr, "rb") as f: f.seek(err0); rows = [x.strip() for x in f.read().decode("utf-8", "replace").splitlines() if x.strip()][-4:]
        except OSError: rows = []
        emit(ev="error", msg=str(msg)[:300] + (T('（Devin 日志末尾：{0}）', ' ｜ '.join(rows)[-400:]) if rows else ""))
    def permission(params):
        opts = params.get("options") or []
        if os.environ.get("YB_ZERO_TOOLS") == "1":
            pick = next((x for x in opts if x.get("kind") == "reject_once"), None)
        else:
            pick = next((x for x in opts if x.get("kind") == "allow_once"), None) or next((x for x in opts if x.get("kind") == "reject_once"), None)
        return {"outcome": "selected", "optionId": pick["optionId"]} if pick else {"outcome": "cancelled"}
    def call(method, params, on_update=None):
        try: return client.call(method, params, permission=permission, on_update=on_update)
        except acp.AcpError as e: return {"error": {"message": acp_reason(e)}}
    buf = []
    def flush():
        if buf: emit(ev="text", text="".join(buf)); buf.clear()
    status, gpu, use, done = [""], [False], {}, [False]
    wait_s = float(os.environ.get("YB_DEVIN_REATTACH_S") or 30 * 60)
    def update(u, _params=None):
        if o.cloud: cloud_names(u, names)
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk" and (u.get("content") or {}).get("type") == "text":
            piece = u["content"].get("text") or ""
            if o.cloud: buf.append(piece)   # 云端要先整段脱敏再出流；本机每个增量直接交给上层流式卡片
            elif piece: emit(ev="text", text=piece)
        elif k == "tool_call":
            flush()
            emit(ev="tool", id=u.get("toolCallId"), name=((u.get("_meta") or {}).get("cognition.ai/inferenceToolName") or u.get("kind") or ""), input=u.get("rawInput") or {})
        elif k == "tool_call_update" and u.get("status") in ("completed", "failed"): emit(ev="tool_done", id=u.get("toolCallId"), status=u["status"])
        if o.cloud:
            st = cloud_status(u)
            if st: status[0] = st
            g = cloud_gpu(u)
            if g is not None and not gpu[0]: gpu[0] = True; emit(ev="gpu", url=g)
            for kk, vv in cloud_acu(u).items(): use[kk] = max(use.get(kk, 0.0), vv)
    def reattach():
        r = call("session/load", {"sessionId": sidbox[0], "cwd": cwd, "mcpServers": []})
        if "error" in r: fail(T('重接云端会话失败：{0}', (r.get('error') or {}).get('message'))); return None
        status[0] = ""
        end = time.time() + wait_s
        while time.time() < end:
            try: kind, m = client.q.get(timeout=max(0.05, min(120, end - time.time())))
            except queue.Empty: continue
            if kind == "fatal": fail(acp_reason(m)); return None
            client._dispatch(m, permission, update)
            if status[0] == "blocked": return "blocked"
        client.cancel(sidbox[0])
        fail(T('重接云端会话 {0} 分钟没等到结束的信号（blocked）', f"{wait_s / 60:g}")); return None
    try:
        r = call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
        if "error" in r: return fail(T('初始化失败：{0}', r['error'].get('message')))
        if ((r.get("result") or {}).get("protocolVersion") or 1) != 1: return fail(T('初始化失败：') + tr("agents.acp_protocol_version", detail=(r.get("result") or {}).get("protocolVersion")))
        if o.session:
            r = call("session/load", {"sessionId": o.session, "cwd": cwd, "mcpServers": []})
            sid = o.session
        else:
            r = call("session/new", {"cwd": cwd, "mcpServers": []}); sid = (r.get("result") or {}).get("sessionId") or ""
        sidbox[0] = sid
        if "error" in r or not sid: return fail(T('开会话失败：{0}', (r.get('error') or {}).get('message') or r))
        cur, vals = devin_options(r.get("result"))
        if o.cloud:
            want = {"platform": o.platform, "version": o.cversion, "repos": cloud_repos(o.repos)}
            opts = {x.get("id"): x for x in (r.get("result") or {}).get("configOptions") or [] if isinstance(x, dict)}
            def setopt(k, v):
                nonlocal cur, vals
                s = call("session/set_config_option", {"sessionId": sid, "configId": k, "value": v})
                if "error" not in s: cur.update(devin_options(s.get("result"))[0]); vals.update(devin_options(s.get("result"))[1])
            if "platform" in cur and cur["platform"] != want["platform"]: setopt("platform", want["platform"])
            if "devin_version" in cur: setopt("devin_version", want["version"])
            if "repos" in cur and sorted(cloud_repos(cur["repos"])) != sorted(want["repos"]):
                lst = isinstance((opts.get("repos") or {}).get("currentValue"), list) or "multi" in str((opts.get("repos") or {}).get("type") or "").lower()
                setopt("repos", want["repos"] if lst else ",".join(want["repos"]))
            got = {"platform": cur.get("platform"), "devin_version": cur.get("devin_version"), "repos": cloud_repos(cur.get("repos")), "versions": vals.get("devin_version") or []}
            emit(ev="init", sid=sid, cloud=got)
            if cloud_check(want, got): return
        else:
            if o.session:
                want = devin_want(o.model, vals.get("model"))
                for k in ("model", "thought_level", "speed"):
                    if want[k] and k in cur and cur[k] != want[k]:
                        s = call("session/set_config_option", {"sessionId": sid, "configId": k, "value": want[k]})
                        if "error" not in s: cur.update(devin_options(s.get("result"))[0])
            got = {"model": cur.get("model"), "thought_level": cur.get("thought_level"), "speed": cur.get("speed"), "models": vals.get("model") or []}
            emit(ev="init", sid=sid, **got)
            if devin_check(o.model, got): return
        r = call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]}, update)
        flush()
        if "error" in r: return fail(r["error"].get("message"))
        res = r.get("result") or {}
        stop = res.get("stopReason")
        for _ in range(3):
            if not (o.cloud and gpu[0] and stop == "refusal"): break
            stop = reattach(); flush()
            if stop is None: return
        emit(ev="result", stop=stop, usage=res.get("usage") or {}, **({"cloud_use": use} if use else {}))
        done[0] = True
    finally:
        client.close(sidbox[0], cancel=bool(o.cloud and not done[0]))
        if cp[0]: cp[0].join(3)
        rescrub()
        if errf: errf.close()


class Devin:
    """Cognition 的 Devin CLI（devin acp，主人自己登录的 Devin 账号）。本机跑，不进 bwrap（要它自己的登录目录），跟 agy 一样靠钩子：
    - 每轮服务写一份 Devin 配置（XDG_CONFIG_HOME 指过去，--config 指它）：不导入 Claude、Cursor 等别家配置和 MCP，不开子智能体，守则写成全局规则；
      PreToolUse 钩子交给实例护栏。Devin 的钩子出错、超时是放行（官方文档），所以钩子入口自己兜住一切错按拦下（exit 2），
      并且按调用号核对每一个跑完的工具调用都经过了钩子，有一个没经过就停、换 Claude。2026-12-04 本机实测：exec、read、edit、write 都先过钩子，钩子拦下的不执行。
    - 服务按沙箱智能体走（boxed：独立 clone、验证在沙箱里跑、服务替它推分支、失败换 Claude）。
    - 模型写 devin models list 里的名字，思考档和速度写在名字里（swe-2-1-max、swe-2-1-high-lightning）。ACP 把它拆成 model、thought_level、speed 三个会话选项：
      开会话后核对系列、思考档、速度都对得上才发提示（速度是防花钱的：要 standard 实际 ultrafast 必须停）；接着原来的会话时三个选项分开设（devin_acp）。
    - 成员的线接着同一段会话（session/load，cont）。Devin 的日志（stderr）写进任务目录的 devin-stderr.log，不进任务流。
    - 云端会话（devin acp --cloud，成员或 tasks.agents.devin 的 cloud 配置，默认关）：开工时 tasks_cloud.dcloud_start 定，只有主人列进名单的 GitHub 仓库能上云；
      云端机器自己从 GitHub 克隆、不过本机的钩子；结果是分支，服务拉回本机沙箱复验再收尾。每次显式设 platform、devin_version、repos 并核对，极速和免费档不开工。
    配置：bin、model、tools（额外放行的 Devin 工具名）、read/write（服务验证沙箱的目录）、env、max_min、max_requests。"""
    name, label = "devin", "Devin"
    shell_rewrite = True   # 本机进程不进 bwrap：带读边界的 shell 命令由钩子改写进服务按同一份范围搭的 bwrap（P1b MR6）
    discover = True
    login_cmd = "devin auth login"   # devin auth status 不以 Logged in 开头时，它自己提示的就是这条
    billing = BILLING_PER_MODEL   # devin models list 里有 Free / $，按模型标价
    efforts = DEVIN_THOUGHTS
    boxed = True
    fork = compact = budget = terminal = False
    cont = True   # 不能分叉，但能 session/load 接着上一段会话（2026-12-05 真机已通）：成员的线接着用同一段，跟 agy 一样
    # no_tools 的依据（都是上面实测过的官方机制，没有另猜参数）：官方 PreToolUse 钩子拦下（退出码 2）的工具不执行，零工具单轮让它拒绝一切工具调用；
    # ACP 的权限请求（session/request_permission）由服务应答，零工具单轮一律答拒绝。ACP 里没有禁用工具的参数，所以这家的零工具靠这两道兜底。
    caps = dict(NO_CAPS, oneshot=True, resume=True, cloud_control=True, no_tools=True, text_stream=True, shell_qualifier=True)   # 带限定的 shell 靠钩子按命令前缀拦

    def __init__(self, conf=None): self.conf, self.refused = conf or {}, ""

    @staticmethod
    def foreign(ws):
        """ws 本身和往上到仓库根的 .devin 目录：(命中的路径, git 错误)。仓库自带的 Devin 配置会照样加载，钩子不过护栏。
        非仓库工作区自己的 .devin 也照拦；再往上取不到仓库根时不扫，git 自己出错由调用方拒绝开工并说清。"""
        ws = os.path.realpath(ws)
        own = os.path.join(ws, ".devin")
        if os.path.lexists(own): return own, ""
        top, err = repo_root(ws)
        if err or not top: return "", err
        d = ws
        while True:
            if os.path.lexists(os.path.join(d, ".devin")): return os.path.join(d, ".devin"), ""
            if d == top or not d.startswith(top + os.sep): return "", ""
            d = os.path.dirname(d)

    def tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

    def bin(self): return os.path.realpath(os.path.expanduser(_pinned(self) or live_bin("devin") or self.conf.get("bin") or _which_secure("devin") or "/nonexistent/devin"))

    def ready(self): return bool(self.conf.get("model")) and os.access(self.bin(), os.X_OK) and bool(shutil.which("bwrap"))

    def probe_models(self):
        """Devin 的自动发现：devin auth status 判登录（agents.auth_verdict：JSON 优先、文本兜底，真机是首行 Logged in）才列模型；模型清单解析 devin models list。
        auth status 的输出认不出时 login 记 None、带上 login_unknown：原因说“看不出登录状态”，不说“没登录”；
        程序起不来、没答成就报错退出时带上 cannot_start：原因说“devin 起不来：…”，不并成看不出。"""
        login, text, failed = auth_probe([self.bin(), "auth", "status"])
        if login is not True:
            return {"ok": False, "login": login, "login_unknown": login is None and not failed, "cannot_start": bool(failed), "models": [], "efforts": list(DEVIN_THOUGHTS),
                    "error": failed or (_tail(text) if login is None else "")}
        argv = [self.bin(), "models", "list"]
        rc, out, tail, truncated, no_start = _cli_meta(argv)
        if rc: return {"ok": False, "login": True, "models": [], "efforts": list(DEVIN_THOUGHTS), "error": _run_failed(argv, tail, no_start)}
        rows, dropped = _parse_devin_models(out)
        return {"ok": True, "login": True, "models": rows, "dropped": dropped, "truncated": truncated, "efforts": list(DEVIN_THOUGHTS), "error": ""}

    def model(self, t=None): return (t or {}).get("model") or self.conf["model"]

    def hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "devin-hooks.log")

    def cfg_dir(self, tk, t): return os.path.join(tk.tdir(t["id"]), "devin-cfg")

    def err_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "devin-stderr.log")

    def reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

    def binds(self, tk, t):
        a = []
        for p in self.conf.get("write") or []:
            p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
        return a

    def _env(self, hook_log, cfg, deny):
        e = {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_DEVIN_DENY": ",".join(deny),
             "DEVIN_PERMISSION_MODE": "accept-edits"}
        return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

    def env(self, tk, t):
        g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
        n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
        deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
        return dict(self._env(self.hook_log(tk, t), self.cfg_dir(tk, t), deny), GIT_AUTHOR_NAME=n, GIT_AUTHOR_EMAIL=m, GIT_COMMITTER_NAME=n, GIT_COMMITTER_EMAIL=m)

    def _cmd(self, cfg, model, conv, err, review=False, cloud=None, cwd=""):
        """cfg 是这一轮的 config.json；它所在目录的上一级给 devin 进程当 XDG_CONFIG_HOME（只给它，服务的 git、gh 不受影响）。err 是存 Devin 日志的文件。
        review：评审角色用官方的只读评审智能体（--agent-type review）。cloud：云端会话要的 {platform, version, repos}，cwd 给云端会话当工作目录（空目录，本机的东西不往上带）。"""
        return [sys.executable, os.path.abspath(__file__), "devin-acp", "--bin", self.bin(), "--model", model, "--config", cfg,
                "--xdg", os.path.dirname(os.path.dirname(cfg)), "--stderr", err] + (["--session", conv] if conv else []) + (["--agent-type", "review"] if review else []) \
            + (["--cloud", "--platform", cloud["platform"], "--cversion", cloud["version"], "--repos", ",".join(cloud["repos"]), "--cwd", cwd] if cloud else [])

    def command(self, tk, t, prompt, resume, fork, box):
        """不套 bwrap（box 只给服务自己的验证和 git 用）。提示走标准输入。"""
        tk.fsio.write(self.hook_log(tk, t), "")
        dc = t.get("dcloud") or None   # 云端会话（规格 9.1）：开工时 tasks_cloud.dcloud_start 定的，定了就一直是云端
        conv = t["session_id"] if resume else (fork or "")
        if dc:
            if dc.get("error"): self.refused = dc["error"]; return [sys.executable, "-c", ""], ""
            cwd = os.path.join(tk.tdir(t["id"]), "devin-cloud-cwd"); os.makedirs(cwd, exist_ok=True)   # 云端会话的工作目录给一个空的
            cf = devin_config(tk, self.cfg_dir(tk, t), self.model(t), "")   # 实例守则不写进云端会话能读到的配置里
            return self._cmd(cf, self.model(t), conv, self.err_log(tk, t), cloud=dc, cwd=cwd), prompt
        f, ferr = self.foreign(t["worktree"])
        self.refused = (tr("agents.git_error.devin_command", getattr(tk, "LANG", "zh"), error=ferr) if ferr else
                        T('仓库里有不是服务写的 Devin 配置（{0}），它的钩子不过护栏，不起 Devin', os.path.relpath(f, t['worktree'])) if f else "")
        if self.refused: return [sys.executable, "-c", ""], ""
        cf = devin_config(tk, self.cfg_dir(tk, t), self.model(t), tk.rules_for_task(t))
        return self._cmd(cf, self.model(t), conv, self.err_log(tk, t), review=t.get("role") == "评审"), prompt

    def chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log):
        f, ferr = self.foreign(ws)
        if ferr: return None, "", tr("agents.git_error.devin_chat", getattr(tk, "LANG", "zh"), error=ferr)
        if f: return None, "", T('工作区里有不是服务写的 Devin 配置（{0}），它的钩子不过护栏，不起 Devin', f)
        os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")
        cf = devin_config(tk, hook_log[:-4] + ".devin", model or self.conf["model"], rules_file)
        return self._cmd(cf, model or self.conf["model"], conv, hook_log[:-4] + ".devin-stderr.log"), prompt, ""

    def zero_chat(self, tk, ws, prompt, model, effort, rules_file, hook_log, schema=None):
        """零工具单轮：一次性、不续会话，命令和配置跟对话轮一样；工具调用全部由钩子拒绝（zero_env 的 YB_ZERO_TOOLS），
        权限请求也一律答拒绝，所以什么都执行不了。schema 是旁听、验收判断要的结构化输出：Devin 没有 structured_output 能力，这两个用途选不到它，这里用不上。"""
        return self.chat(tk, ws, prompt, "", model, effort, rules_file, hook_log)

    def chat_env(self, model, hook_log): return self._env(hook_log, hook_log[:-4] + ".devin", [])   # XDG 由小客户端只给 devin 进程

    def zero_env(self, model, hook_log):
        """零工具单轮的环境：Devin 的钩子进程和小客户端（devin-acp）都继承它，看到 YB_ZERO_TOOLS 就把每一个工具调用、每一个权限请求都回拒绝。"""
        return dict(self.chat_env(model, hook_log), YB_ZERO_TOOLS="1")

    def chat_stream(self, model, hook_log, max_requests): return DevinStream(model or self.conf["model"], hook_log, max_requests)

    def stream(self, tk, t):
        dc = t.get("dcloud") or None
        st = DevinStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)), cloud=dc)
        st.trouble = self.refused
        return st

    def usage(self, tk):
        try: r = subprocess.run([self.bin(), "auth", "status"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            log.exception("devin auth status probe failed")
            return _usage(self, note=tr("agents.usage_crashed", getattr(tk, "LANG", "zh"), cmd="devin auth status", label=self.label))
        plan = next((l.split(":", 1)[1].strip() for l in r.stdout.splitlines() if l.strip().startswith("Plan:")), "")
        return _usage(self, note=(T('套餐 {0}；', plan) if plan else "") + T('Devin 没有查剩余额度的命令，额度按天、按周算（官方文档）。本机的免费模型不扣额度；云端会话（成员配了 cloud）按动作和机器时间扣套餐额度，Windows 多约 9%，带显卡的收尾后 30 分钟才休眠，照样计时'))


class DevinStream:
    """devin-acp 小客户端出的事件 → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过护栏、工具调用太多、Devin 报错。"""
    quiet = False
    def __init__(self, model, hook_log, max_requests, cloud=None):
        self.model, self.hook_log, self.max, self.cloud = model, hook_log, max_requests, cloud   # cloud：云端会话要的 {platform, version, repos}，没有是本机
        self.sid, self.buf, self.last, self.trouble, self.tools = "", "", "", "", 0
        self.stream_open = False
        self.notes, self.cloud_use, self.overage_told = [], {}, False   # notes：要告诉主人的话（申请显卡要点同意、用了按需额度），run 循环取走；cloud_use：云端累计用量（acu、overage）
        self.spent = {}   # 这一轮已经花掉的用量。出了问题（trouble）没有 result 事件时也留着，服务照样记进任务的累计

    @property
    def requests(self):
        """这一轮见过的模型回应，服务按“一次都没有”判没起来（tasks_run.unfinished_why）。Devin 的事件里没有单独的模型请求：出过文字、调过工具都算模型答过话。"""
        return self.tools + int(bool(self.buf or self.last))

    def _flush(self):
        self.stream_open = False
        if not self.buf.strip(): self.buf = ""; return []
        self.last, self.buf = self.buf, ""
        return [{"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "text", "text": self.last}]}}]

    def feed(self, o):
        if not isinstance(o, dict): return []
        ev, out = o.get("ev"), []
        if ev == "init":
            self.sid = o.get("sid") or ""
            if self.cloud: self.trouble = self.trouble or cloud_check(self.cloud, o.get("cloud") or {})
            else: self.trouble = self.trouble or devin_check(self.model, {"model": o.get("model"), "thought_level": o.get("thought_level"), "speed": o.get("speed"), "models": o.get("models")})
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        elif ev == "text":
            delta = o.get("text") or ""
            if delta:
                out += _claude_stream_text(delta, not self.stream_open)
                self.stream_open = True
                self.buf += delta
        elif ev == "tool":
            out += self._flush(); self.tools += 1
            if self.tools > self.max: self.trouble = T('工具调用超过 {0} 次', self.max)
            out.append({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                {"type": "tool_use", "id": o.get("id"), "name": DEVIN_TOOLS.get(o.get("name"), o.get("name")), "input": o.get("input") or {}}]}})
        elif ev == "tool_done":
            out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": o.get("id")}]}})
            seen = {} if self.cloud else _hooked_ids(self.hook_log, "DEVIN")   # 云端的工具在云端机器上跑，不过本机的钩子，没有钩子账可核
            if not self.cloud and o.get("status") == "completed" and seen.get(str(o.get("id"))) != "ok":
                self.trouble = T('护栏钩子没管到这一步') if seen else T('护栏钩子一次都没触发')
        elif ev == "error": self.trouble = T('Devin 报错：{0}', o.get('msg'))
        elif ev == "gpu":
            link = o.get("url") or ""
            self.notes.append({"owner": True, "text": T('云端 Devin 申请了显卡（T4），要你在 Devin 的网页或 App 里点同意，同意后机器重启，服务会自己接上') + (f"：{link}" if link else T('，会话链接没拿到，去 Devin 网页的会话列表里找')) + T('。不点同意这个任务就一直等着。')})
        elif ev == "result":
            out += self._flush()
            cu = o.get("cloud_use") or {}
            if cu:
                self.cloud_use = cu
                if (cu.get("overage") or 0) > 0 and not self.overage_told:
                    self.overage_told = True
                    self.notes.append({"owner": True, "text": T('云端 Devin 用到了按需额度：已累计 {0} 美元（套餐额度之外要付费），先看看要不要停。', f"{cu['overage']:.2f}")})
            u = o.get("usage") or {}
            au = self.spent = {"input": u.get("inputTokens") or 0, "cached": u.get("cachedReadTokens") or 0, "output": u.get("outputTokens") or 0, "requests": self.tools}
            if o.get("stop") not in ("end_turn", "max_tokens", "max_turn_requests") + (("blocked",) if self.cloud else ()): self.trouble = self.trouble or T('Devin 没正常结束（{0}）', o.get('stop'))
            elif not self.trouble:
                out.append({"type": "result", "result": self.last, "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": au["input"]}]}, "agent_usage": au})
        return out


AGENTS = {a.name: a for a in (Claude, ZCode, Agy, Pi, Devin)}
ALIAS = {"claude": "claude", "claude code": "claude", "zcode": "zcode", "glm": "zcode", "agy": "agy", "antigravity": "agy", "pi": "pi", "devin": "devin"}


# ---------- 自动发现、模型清单和主人选定的模型 ----------
CACHE_S = 24 * 3600
PROBE_TIMEOUT = 30   # 列模型、查登录最多等多少秒，超时就当用不了
_CAT_LOCK = threading.RLock()


def _cat_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "agents-models.json")


def _load_fsio():
    """仓库写文件的原子写法（app/fsio.py，跟 agents.py 同一个目录、一起进实例）。钩子测试会把 agents.py 单独复制到临时目录，
    那里没有 fsio.py：这种副本只需要能进钩子入口，清单写文件用同一个原子写法的缩小版兜底。"""
    import importlib.util
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fsio.py")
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
    刚写过的文件默认不缓存（和 tasks.load 同一口径）：原子换新正好复用 inode、时间又落在同一格时，文件状态认不出来。cache_fresh=True 只给安装清单用：
    服务自己写清单时会顺手清缓存，deps.json 随安装换，都不是 agent-versions 这种两秒内反复改的状态文件。
    读不到、读坏了不缓存：调用方照旧每回重试，等它出现。返回的是缓存里那一份，调用方只读、不改（要改先拷一份）。"""
    key = _file_key(path)
    if key is None: _FILE_MEMO.pop(path, None); return load()
    hit = _FILE_MEMO.get(path)
    if hit is not None and hit[0] == key: return hit[1]
    obj = load()
    if obj is None or (not cache_fresh and time.time() - key[1] / 1e9 <= 2): _FILE_MEMO.pop(path, None)
    else: _FILE_MEMO[path] = (key, obj)
    return obj


class _Entries(dict):
    """清单里 agents、defaults 两栏：取到的条目给一份浅拷贝，调用方原地改了也带不进缓存。"""
    def __getitem__(self, k): return dict(dict.__getitem__(self, k))
    def get(self, k, default=None):
        v = dict.get(self, k, default)
        return dict(v) if isinstance(v, dict) and default is not v else v
    def items(self): return [(k, dict(v) if isinstance(v, dict) else v) for k, v in dict.items(self)]


def _cat_load():
    """读清单文件。不是 JSON、形状不对（顶层不是字典、agents/defaults 不是字典）都按空的算：调用方就当没查过，重查。
    文件没变就用上次解析好的（_file_json），每次给一份新的顶层字典：调用方改顶层、换掉某一栏的条目再存，都碰不到缓存。"""
    def load():
        try:
            with open(_cat_path(), encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError): d = {}
        if not isinstance(d, dict): d = {}
        for k in ("agents", "defaults"):
            if not isinstance(d.get(k), dict): d[k] = {}
        return d
    d = _file_json(_cat_path(), load, cache_fresh=True)
    return dict(d, **{k: _Entries(d[k]) for k in ("agents", "defaults") if isinstance(d.get(k), dict)})


def _cat_save(d):
    """原子写（随机临时名再换上去）：两个请求同时触发重查，最多互相覆盖，文件不会写坏。换上去的是新文件，下一次 _cat_load 按状态认出来重读。"""
    with _CAT_LOCK:
        os.makedirs(os.path.dirname(_cat_path()), exist_ok=True)
        fsio.write_json(_cat_path(), d, indent=1)
        _FILE_MEMO.pop(_cat_path(), None)


def _deps_path(): return os.path.join(os.path.dirname(os.path.abspath(__file__)), "deps.json")


def _deps_rows():
    """deps.json 解析好的一份，按文件状态缓存（每轮巡检里每件活都来问过程序名）；读不到、坏了返回 None。"""
    def load():
        try:
            with open(_deps_path(), encoding="utf-8") as f: return json.load(f)
        except (OSError, ValueError): return None
    return _file_json(_deps_path(), load, cache_fresh=True)


def _deps_bin(name):
    return next((r.get("bin") or name for r in _deps_rows() or [] if isinstance(r, dict) and r.get("agent") == name), name)


def _deps_install(name):
    """deps.json 里按各家登记的装法（官方安装脚本、命令或文档指引）；没登记返回空串。
    deps.json 读不到、坏了就抛错，不当成没登记：原因由 how_to 写进回执。"""
    rows = _deps_rows()
    if rows is None:   # 读不到、坏了：照旧抛错（原因由 how_to 写进回执）
        with open(_deps_path(), encoding="utf-8") as f: json.load(f)
    return str(next((r.get("install") or "" for r in rows or [] if isinstance(r, dict) and r.get("agent") == name), "") or "")


def _exe(p, script_ok=False):
    if not p: return ""
    p = os.path.expanduser(str(p))
    if os.sep not in p and not p.startswith("."):
        return _which_secure(p)
    p = os.path.realpath(p)
    return p if (os.path.isfile(p) if script_ok else os.access(p, os.X_OK)) else ""


def _program(ag):
    """这一家的程序路径；程序名以 deps.json 的 bin 为准，配置里的 bin/cmd 优先。"""
    try:
        if isinstance(ag.conf.get("cmd"), list) and ag.conf["cmd"]:
            return _exe(ag.conf["cmd"][0])
        if callable(getattr(ag, "bin", None)): return _exe(ag.bin())
        if callable(getattr(ag, "cli", None)): return _exe(ag.cli(), script_ok=True)
        return _exe(_deps_bin(ag.name))
    except Exception:
        return ""


_PROBE_GATE = threading.Lock()
_PROBE_THREADS = {}

# 会自己结束的本产品后台线程：登记后可按名字核对、按句柄等完。测试收尾靠它，不靠重试删目录。
_BG_LOCK = threading.Lock()
_BG_THREADS = []


def bg_track(th):
    """登记一个已经建好、马上要 start 的线程；返回线程本身（可 join 的句柄）。"""
    with _BG_LOCK:
        _BG_THREADS[:] = [x for x in _BG_THREADS if x.is_alive()]
        _BG_THREADS.append(th)
    return th


def bg_start(name, target, args=(), kwargs=None):
    """起一个会自己结束的后台线程。名字统一带 yb-bg-，调用方拿到 Thread 句柄，收尾可 join。"""
    th = threading.Thread(target=target, args=args, kwargs=kwargs or {}, daemon=True, name=name)
    bg_track(th)
    th.start()
    return th


def background_threads():
    """现在还活着的登记线程。死掉的随时清掉，免得实例越跑越久名单越长。"""
    with _BG_LOCK:
        _BG_THREADS[:] = [x for x in _BG_THREADS if x.is_alive()]
        return list(_BG_THREADS)


def join_background(timeout=30):
    """等登记过的后台线程结束；返回超时后仍活着的线程名。正常是空列表。"""
    deadline = time.time() + timeout
    while True:
        ths = background_threads()
        if not ths: return []
        left = deadline - time.time()
        if left <= 0: return [x.name for x in ths]
        for th in ths: th.join(min(0.1, max(0.01, left)))


def _entry_rows(entry):
    """清单条目里的模型行：逐行核形状和模型标识，坏的行丢掉；显示名进缓存前也洗一遍。"""
    out = []
    for m in (entry or {}).get("models") or []:
        if not isinstance(m, dict) or not valid_model_id(m.get("id")): continue
        x = dict(m); x["name"] = safe_display(x.get("name") or x["id"]); x["detail"] = safe_display(x.get("detail") or "")
        out.append(x)
    return out


def _probe_now(name, cls, conf, program):
    """真正跑 CLI 的唯一地方，永远在这个后台线程里。写完清单后 _PROBE_THREADS 里这条线程自然结束。"""
    try:
        got = cls(dict(conf)).probe_models()
    except Exception as e:
        got = {"ok": False, "login": None, "models": [], "efforts": list(getattr(cls, "efforts", ()) or ()), "error": f"{type(e).__name__}: {e}"}
    got["models"] = _entry_rows(got)
    ent = dict({"checked": time.time(), "supported": True, "program": program}, **got)
    with _CAT_LOCK:
        d = _cat_load(); d["agents"][name] = ent; _cat_save(d)
    return ent


def probe_thread_start(name, cls, conf, program):
    """同一家同时只跑一个探测（单飞）。返回 (线程, 是不是这次新起的)。"""
    with _PROBE_GATE:
        th = _PROBE_THREADS.get(name)
        if th and th.is_alive(): return th, False
        th = threading.Thread(target=_probe_now, args=(name, cls, dict(conf or {}), program), daemon=True, name=f"yb-bg-agent-probe-{name}")
        _PROBE_THREADS[name] = th
        bg_track(th)
        th.start()
        return th, True


def _catalog_entry(name, cls, conf, installed, refresh=False, probe=True, wait_probe=True, program="", bootstrap=False):
    """读模型清单缓存。成员和任务路径 probe=False：已有缓存哪怕过期也照用、绝不重查；只有这家从来没有清单可查时，
    冷启动补一次初始探测（否则成员/任务命令连可选清单都拿不出来）。允许探测时只起后台单飞线程；wait_probe 为真才等它回来。"""
    if not getattr(cls, "discover", False):
        return {"supported": False, "ok": False, "models": [], "efforts": list(getattr(cls, "efforts", ()) or ())}
    with _CAT_LOCK:
        d = _cat_load(); old = (d.get("agents") or {}).get(name)
        old = dict(old) if isinstance(old, dict) else {}
    fresh = isinstance(old.get("checked"), (int, float)) and time.time() - old["checked"] < CACHE_S
    if not probe or not installed or (fresh and not refresh):
        # 兼容老实例第一次启动前的空清单：只有“从来没有查过”才补一次；已有缓存哪怕过期，成员和任务路径也绝不触发。
        if bootstrap and not probe and installed and not isinstance(old.get("checked"), (int, float)) and not conf.get("model"):
            th, _ = probe_thread_start(name, cls, conf, program); th.join(max(2, PROBE_TIMEOUT * 2 + 5))
            with _CAT_LOCK:
                now = (_cat_load().get("agents") or {}).get(name)
                now = dict(now) if isinstance(now, dict) else {}
            if isinstance(now.get("checked"), (int, float)):
                now["models"] = _entry_rows(now); return now
        out = dict(old, supported=True); out["models"] = _entry_rows(old)
        out["stale"] = bool(isinstance(old.get("checked"), (int, float)) and time.time() - old["checked"] >= CACHE_S)
        return out
    th, _new = probe_thread_start(name, cls, conf, program)
    if wait_probe:
        th.join(max(2, PROBE_TIMEOUT * 2 + 5))   # Devin 最多两条只读命令；卡住时也不把服务线程永远吊住
        with _CAT_LOCK:
            now = (_cat_load().get("agents") or {}).get(name)
            now = dict(now) if isinstance(now, dict) else {}
        if isinstance(now.get("checked"), (int, float)) and now.get("checked") != old.get("checked"):
            now["models"] = _entry_rows(now); return now
    out = dict(old, supported=True); out["models"] = _entry_rows(old)
    out["stale"] = bool(isinstance(old.get("checked"), (int, float)) and time.time() - old["checked"] >= CACHE_S)
    out["requerying"] = th.is_alive()
    return out


def _confmap(src):
    if isinstance(src, dict):
        nested = src.get("agents")
        return nested if isinstance(nested, dict) else src
    return (getattr(src, "T", {}) or {}).get("agents") or {}


_IMPLICIT_MODEL_CACHE = {}
_IMPLICIT_MODEL_TTL = 60


def _model_token(text):
    """外部程序或配置文本里认一个模型标识：优先 model: x / model=x（含 JSON 写法），其次 Claude 的 claude-* 型号名。"""
    for pat in (r"(?i)[\"']?model[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9._:/@+-]{1,160})",
                r"(?i)(?:^|\s)model\s+[\"']?([A-Za-z0-9._:/@+-]{1,160})"):
        m = re.search(pat, text or "")
        if m and valid_model_id(m.group(1)): return m.group(1)
    for tok in re.findall(r"\bclaude-[A-Za-z0-9._-]{1,120}\b", text or ""):
        if tok.lower() not in ("claude-code",) and valid_model_id(tok): return tok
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
    Claude 看环境变量和用户级 settings.json；再只读跑一次 --version 让测试里的假程序能自报 model/effort。结果按进程内短缓存，
    缓存键带程序、PATH 解析结果和配置文件修改时间：主人改完配置，下一屏就能看到，不给展示路径增加每次起程序的开销。"""
    name = str(name or "")
    if name != "claude": return "", ""
    env_model = os.environ.get("ANTHROPIC_MODEL") or ""
    env_effort = ""   # 思考档不认服务进程里碰巧存在的同名环境变量：只认配置文件和程序自报，免得把外层智能体的环境当成这家 CLI 的设置
    homes = []
    if os.environ.get("CLAUDE_CONFIG_DIR"): homes.append(os.path.join(os.path.expanduser(os.environ["CLAUDE_CONFIG_DIR"]), "settings.json"))
    if os.environ.get("HOME"): homes += [os.path.join(os.path.expanduser(os.environ["HOME"]), ".claude", "settings.json"), os.path.join(os.path.expanduser(os.environ["HOME"]), ".claude.json")]
    model = env_model if valid_model_id(env_model) else ""
    effort = env_effort
    stamps = []
    for path in homes:
        try: stamps.append((path, os.stat(path).st_mtime_ns))
        except OSError: stamps.append((path, 0))
        try:
            with open(path, encoding="utf-8") as f: obj = json.load(f)
        except (OSError, ValueError, RecursionError): continue
        if isinstance(obj, dict):
            if not model and valid_model_id(str(obj.get("model") or "")): model = str(obj.get("model") or "")
            if not effort:
                for k in ("effort", "thinking", "thinking_level", "reasoning_effort"):
                    effort = _valid_effort(obj.get(k))
                    if effort: break
    if model and effort: return model, effort   # 配置已经两项都写明：不再为展示起一次程序
    exe = _exe(program or name)
    try: stamp = os.stat(exe).st_mtime_ns if exe else 0
    except OSError: stamp = 0
    key = (name, exe, stamp, tuple(stamps), env_model, env_effort)
    now = time.time()
    hit = _IMPLICIT_MODEL_CACHE.get(key)
    if hit and now - hit[0] < _IMPLICIT_MODEL_TTL: return hit[1], hit[2]
    if exe:
        rc, out, _tail, truncated, _no_start = _cli_meta([exe, "--version"], timeout=2, cap=4096)
        if rc == 0 and not truncated:
            model = model or _model_token(out)
            effort = effort or _effort_token(out)
    _IMPLICIT_MODEL_CACHE[key] = (now, model, effort)
    return model, effort


def profile(src, name, refresh=False, probe=True, probe_configured=False, wait_probe=True, bootstrap=True, assume_model=""):
    """这一家的配置、发现、模型清单和可用性收在一处。返回 dict：name/label/cls/conf（生效配置，含复核过的主人定下的模型）、raw、configured、
    disabled、discovered、program、installed、catalog、models、model/effort/model_source/config_locked、missing、paused、ready、usable、status、why。
    status：ok、disabled、not_installed、not_configured、missing_config、not_logged_in、unusable、no_model、paused、not_ready、config_error。"""
    cls = AGENTS.get(name)
    if not cls: return {"name": name, "usable": False, "status": "unknown", "why": tr("agents.unknown", name=name), "models": [], "conf": {}}
    assumed = str(assume_model or "").strip()
    raw = _confmap(src).get(name)
    config_error = raw is not None and raw is not False and not isinstance(raw, dict)
    configured, disabled = isinstance(raw, dict), raw is False
    base = dict(raw) if configured else {}
    cat = _cat_load()
    chosen_raw = (cat.get("defaults") or {}).get(name)
    chosen_bad_shape = chosen_raw is not None and not isinstance(chosen_raw, dict)
    chosen = chosen_raw if isinstance(chosen_raw, dict) else {}
    conf = dict(base)
    ag = cls(conf)
    program, installed = _program(ag), False
    try: installed = bool(program)
    except Exception: installed = False
    discovered = bool(not configured and not disabled and not config_error and installed and getattr(cls, "discover", False))
    full_config = bool(configured and base.get("model"))
    need_probe = bool(getattr(cls, "discover", False) and installed and not disabled and not config_error and (probe or refresh) and (not full_config or probe_configured))
    entry = _catalog_entry(name, cls, conf, installed, refresh, need_probe, wait_probe, program, bootstrap and not disabled and not config_error) if getattr(cls, "discover", False) else {"supported": False, "ok": False, "models": [], "efforts": list(getattr(cls, "efforts", ()) or ())}
    if not (base.get("bin") or base.get("cmd")) and isinstance(entry.get("program"), str) and entry.get("program"):
        conf["bin"] = entry["program"]   # 清单里记下的绝对真实路径就是之后起程序用的路径
        ag = cls(conf)
        program = _program(ag)
        installed = bool(program)
    rows = [x for _, x in _sorted_models(entry.get("models") or [], cls)]
    ids = {m["id"] for m in rows}
    efforts_avail = list(entry.get("efforts") or getattr(cls, "efforts", ()) or ())
    default_bad = ""
    if getattr(cls, "discover", False) and not conf.get("model"):
        cm, ce = chosen.get("model"), str(chosen.get("effort") or "")
        if chosen_bad_shape:
            default_bad = T('主人定的模型记录形状不对')
        elif cm is not None:
            if not valid_model_id(cm) or cm not in ids:
                default_bad = T('主人定的模型 {0} 不在当前清单里', cm if isinstance(cm, str) else '')
            elif ce and efforts_avail and ce not in efforts_avail:
                default_bad = T('主人定的思考档不在当前清单里')
            else:
                conf["model"] = cm
                if ce: conf["effort"] = ce
        if not default_bad and isinstance(chosen.get("effort"), str) and not chosen.get("model"):
            default_bad = T('主人定的模型记录形状不对')
    base_model = str(conf.get("model") or "")
    if assumed: conf["model"] = assumed   # 这次显式指定的模型也参与 ready/usable 判断；合法性和价格仍由调用方按清单另核
    ag = cls(conf)   # state 里主人定下的模型复核后才并进来：重新建适配器，ready() 看得到最终配置
    missing = []
    try: missing = list(ag.required_missing()) if callable(getattr(ag, "required_missing", None)) else []
    except Exception: missing = []
    try: ready = bool(ag.ready()) if callable(getattr(ag, "ready", None)) else bool(installed)
    except Exception: ready = False
    pw = paused(src if not isinstance(src, dict) else None, name)
    model = str(conf.get("model") or "")
    effort = str(conf.get("effort") or "")
    source = "explicit" if assumed else "config" if base.get("model") else "state" if chosen.get("model") and model == chosen.get("model") else ""
    status, why = "ok", ""
    binname = os.path.basename((base.get("bin") or _deps_bin(name) or name))
    if getattr(cls, "builtin", False):
        if not installed:
            status, why = "not_installed", tr("agents.not_installed", bin=binname)
    elif config_error:
        status, why = "config_error", T('config.json 的 tasks.agents.{0} 写错了：只接受对象或 false（现在写成了 {1}）', name, type(raw).__name__)
    elif disabled:
        status, why = "disabled", tr("agents.disabled", name=name)
    elif not getattr(cls, "discover", False) and not configured:
        status, why = "not_configured", tr("agents.not_configured", name=name)   # 不支持自动发现的：写没写配置在前，装没装在后面
    elif not installed:
        status, why = "not_installed", tr("agents.not_installed", bin=binname)
    elif missing:
        status, why = "missing_config", tr("agents.missing_config", missing=T('、').join(missing))
    elif getattr(cls, "discover", False) and not full_config:
        if entry.get("login") is False:
            status, why = "not_logged_in", tr("agents.not_logged_in")
        elif not entry.get("ok"):
            tail = (entry.get("error") or "").strip()
            status, why = "unusable", tr("agents.login_unknown" if entry.get("login_unknown") else "agents.unusable", tail=("：" + tail) if tail else "")
        elif default_bad:
            status, why = "no_model", default_bad + T('；请重新 /agents default')
        elif not model:
            status, why = "no_model", tr("agents.no_model")
    if status == "ok" and not model and not getattr(cls, "builtin", False):
        status, why = "no_model", tr("agents.no_model")
    if status == "ok" and pw:
        status, why = "paused", pw
    if status == "ok" and not ready:
        status, why = "not_ready", tr("agents.not_ready")
    return {"name": name, "label": getattr(cls, "label", name), "cls": cls, "conf": conf, "raw": raw, "configured": configured,
            "disabled": disabled, "config_error": config_error, "discovered": discovered, "program": program, "installed": installed, "catalog": entry,
            "models": rows, "efforts": efforts_avail, "model": model, "effort": effort, "default_bad": default_bad,
            "model_source": source, "base_model": base_model, "config_locked": bool(base.get("model")), "missing": missing, "paused": pw, "ready": ready,
            "usable": status == "ok", "status": status, "why": why, "catalog_stale": bool(entry.get("stale")), "requerying": bool(entry.get("requerying")),
            "transport": conf.get("transport", "stream-json") if name == "agy" else ""}


def resolve_launch_model(src, name, stored="", stored_effort="", owner_override=False, ignore_pause=False, bootstrap=True):
    """这一轮最终用哪个模型的唯一收口。返回 {ok,model,effort,info,why,ignored}：
    - 没写 stored：用这家的合法模型（配置，或复核后仍在清单里的主人默认）。
    - stored 等于合法模型：接受（智能体命令复述当前值不算改模型）。
    - 不支持自动发现的：stored 必须是实例配置里列得出的模型，否则回落配置模型。
    - 支持自动发现的：订阅制（适配器类声明 billing）的清单模型都可接受；按模型标价的，清单标明免费的 stored 可接受，付费或价格未知的只有 owner_override 为真（主人亲手定过）才接受。
    - 其余 stored 不采用，回落合法模型，ignored 记下原值；这家本身不可用时 ok=False。"""
    req = str(stored or "").strip()
    info = profile(src, name, probe=False, bootstrap=bootstrap, assume_model=req)
    if ignore_pause and info.get("status") == "paused":   # 更新自检是在“正在更新”的暂停期内跑：只借收口拿模型，不影响开工路径的暂停拦截
        info = dict(info, usable=True, status="ok", why="", paused="")
    if name == "claude":
        return {"ok": bool(info.get("usable", True)), "model": stored or info.get("model") or "", "effort": stored_effort or info.get("effort") or "", "info": info, "why": info.get("why", ""), "ignored": ""}
    if not info.get("usable"):
        return {"ok": False, "model": "", "effort": "", "info": info, "why": refusal(info), "ignored": ""}
    base, effort = info.get("base_model") or info.get("model") or "", str(stored_effort or info.get("effort") or "")
    if not req or req == base:
        return {"ok": True, "model": base, "effort": effort, "info": info, "why": "", "ignored": ""}
    rows = {m["id"]: m for m in legal_model_rows(info)}
    row = rows.get(req) if valid_model_id(req) else None
    if row and (not getattr(info.get("cls"), "discover", False) or subscription_billing(info.get("cls")) or price_free(row) or owner_override):
        return {"ok": True, "model": req, "effort": effort, "info": info, "why": "", "ignored": ""}
    if not base:
        choices = T('、').join(list(rows)[:5]) or T('没有可选项')
        return {"ok": False, "model": "", "effort": "", "info": info, "why": tr("agents.bad_model", model=req, label=info.get("label") or name, choices=choices), "ignored": req}
    return {"ok": True, "model": base, "effort": effort, "info": info, "why": "", "ignored": req}


# ---------- 可用清单和按顺序选用（只读缓存，不触发探测） ----------
def _choice_profiles(src):
    return {n: profile(src, n, probe=False, bootstrap=False) for n in AGENTS}


def available(src, repo=None):
    """登记表里各家的当前可用性，顺序和 /agents models 的总览一致。只读已有清单缓存，绝不触发探测。
    in_repo 恒为 True，键留着是让照它写的东西不坏：一家智能体不按仓库划（权限跟成员走），repo 参数不再参与判断。"""
    out = []
    for n, info in _choice_profiles(src).items():
        cls = info.get("cls")
        out.append({"name": n, "label": info.get("label") or n, "usable": bool(info.get("usable")), "status": info.get("status") or "",
                    "why": info.get("why") or "", "model": info.get("model") or "", "effort": info.get("effort") or "",
                    "billing": getattr(cls, "billing", "") if cls else "", "in_repo": True,
                    "caps": {k: v for k, v in (caps_of(cls, info.get("conf") or {}) if cls else dict(NO_CAPS)).items() if k in LISTED_CAPS}})
    return out


def _canon_name(x):
    return ALIAS.get(str(x or "").strip().lower(), "")


def assignment_map(text, kind):
    """命令行里的 名字=值,名字=值 覆盖表；键接受别名，结果一律是正式名字。"""
    out = {}
    for part in re.split(r"[,，]", str(text or "")):
        part = part.strip()
        if not part: continue
        key, sep, val = part.partition("=")
        name = _canon_name(key)
        if not sep or not key.strip() or not val.strip(): raise ValueError(tr("agents.bad_assignment", kind=kind, value=part))
        if not name: raise ValueError(tr("agents.unknown", name=key.strip()))
        out[name] = val.strip()
    return out


def _canon_overrides(v):
    """纯函数入口也接受还没按别名规整的 dict。"""
    out = {}
    for k, val in (v or {}).items():
        n = _canon_name(k)
        if n: out[n] = str(val or "").strip()
    return out


def _candidate_names(prefer, fallback):
    raw = [prefer] + ([x for x in re.split(r"[,，]", fallback) if x.strip()] if isinstance(fallback, str) else list(fallback or ()))
    out = []
    for x in raw:
        if not str(x or "").strip(): continue
        n = _canon_name(x)
        if not n: return out, str(x).strip()
        if n not in out: out.append(n)
    return out, ""


def how_to(name, status):
    """这家现在用不了、要主人亲手处理时，主人该怎么办：没装给装法（deps.json 按各家登记的 install；
    deps.json 读不到、坏了不悄悄当成没登记，回执里写明是哪份清单、什么错，通用装法照给），
    没登录给主人自己在终端里跑的登录命令（适配器类上登记的 login_cmd）。所有说“没装 / 没登录”的回执都从这里取，不各写各的；
    别的状况、给不出具体办法的，返回空串。返回的话不带句尾标点，由接它的人补。"""
    if status == "not_installed":
        try: install = _deps_install(name)
        except (OSError, ValueError) as e:
            detail = type(e).__name__ + (f": {e}" if isinstance(e, json.JSONDecodeError) else "")
            return tr("agents.how_install_broken", error=detail, install=tr("agents.install_doc"))
        return tr("agents.how_install", install=install or tr("agents.install_doc"))
    if status == "not_logged_in":
        cls = AGENTS.get(name)
        cmd = getattr(cls, "login_cmd", None)
        return tr("agents.how_login", cmd=cmd) if cmd else tr("agents.how_login_none", label=getattr(cls, "label", name))
    if status == "unusable":   # 装了但列不出模型（agy 没登录时就是这一种）：它自己的报错原文已经在原因里
        return tr("agents.how_unusable")
    return ""


def with_how(text, name, status):
    """一句原因后面接上“怎么办”（how_to 有才接）。"""
    how = how_to(name, status)
    return text + tr("rules.end") + how if how else text


def _tried_reason(x):
    return tr("agents.choice_reason", name=x["name"], why=with_how(x.get("why") or x.get("status") or "", x["name"], x.get("status")))


def resolve_choice(src, prefer, fallback=(), repo=None, models=None, efforts=None):
    """按 prefer、fallback 的顺序选第一家 usable 的。模型覆盖先过 check_member_model 的代办闸门，最终值仍由 resolve_launch_model 收口。
    repo 只留着兼容调用方，不参与判断：权限跟成员走，不按智能体划仓库。"""
    if not str(prefer or "").strip(): return {"ok": False, "error": tr("agents.choice_need_prefer"), "tried": []}
    names, bad = _candidate_names(prefer, fallback)
    if bad: return {"ok": False, "error": tr("agents.unknown", name=bad), "tried": []}
    models, efforts = _canon_overrides(models), _canon_overrides(efforts)
    infos, tried = _choice_profiles(src), []
    for name in names:
        info, row = infos[name], {"name": name}
        want, want_effort = models.get(name, ""), efforts.get(name, "")
        if want and not info.get("usable") and info.get("status") == "no_model":
            trial = profile(src, name, probe=False, bootstrap=False, assume_model=want)
            if trial.get("usable"): info = trial
        status, why = info.get("status") or "", info.get("why") or ""
        if not info.get("usable"):
            tried.append(dict(row, status=status, why=why)); continue
        if want and name == "claude":
            legal = list(getattr(src, "MODELS", ()) or ())
            if legal and want.lower() not in legal:
                tried.append(dict(row, status="model_unknown", why=tr("agents.model_unknown", model=want, label=info.get("label") or name))); continue
        if want and name != "claude":
            ok, _msg, _owner = check_member_model(src, name, want, owner_direct=True, bootstrap=False)
            if not ok:
                rows = {m["id"] for m in legal_model_rows(info)}
                status = "model_unknown" if not valid_model_id(want) or want not in rows else "model_not_allowed"
                tried.append(dict(row, status=status, why=tr("agents." + status, model=want, label=info.get("label") or name))); continue
        rr = resolve_launch_model(src, name, want, want_effort, owner_override=False, bootstrap=False)
        if not rr.get("ok"):
            tried.append(dict(row, status=info.get("status") or "unusable", why=rr.get("why") or why)); continue
        if want and rr.get("ignored") == want:
            tried.append(dict(row, status="model_not_allowed", why=tr("agents.model_not_allowed", model=want, label=info.get("label") or name))); continue
        tried.append(dict(row, status="ok", why=""))
        recommended = names[0]
        fell = name != recommended
        note = ""
        if fell:
            reasons = T('；').join(_tried_reason(x) for x in tried[:-1])
            note = tr("agents.choice_note", recommended=recommended, agent=name, why=reasons)
        return {"ok": True, "agent": name, "model": rr.get("model") or "", "effort": rr.get("effort") or "",
                "recommended": recommended, "fell_back": fell, "tried": tried, "note": note}
    reasons = T('；').join(_tried_reason(x) for x in tried)
    return {"ok": False, "error": tr("agents.choice_none", reasons=reasons), "tried": tried}


# ---------- 缺省智能体：配置、主人选择和按顺序兜底 ----------
DEFAULT_ORDER = ("claude", "agy", "devin", "pi", "zcode")
PURPOSE_CAPS = {"member_chat": ("resume",), "accept": ("structured_output", "no_tools"), "ambient": ("structured_output", "no_tools"),
                "compact": ("compact",), "retro": ("oneshot", "no_tools"), "decide": ("no_tools",),
                "cloud_launch": ("cloud_control",), "terminal_handoff": ("terminal_handoff",)}
PURPOSES = ("ctrl_chat", "member_chat", "task_run", "accept", "ambient", "compact", "retro", "decide", "cloud_launch", "terminal_handoff")


def _tasks_conf(src):
    """完整 tasks 配置。纯函数测试也常只传 tasks.agents 那张表，这时没有缺省配置。"""
    if isinstance(src, dict):
        t = src.get("tasks")
        if isinstance(t, dict): return t
        return src if any(k in src for k in ("agents", "default_agent", "agents_order", "root")) else {}
    return getattr(src, "T", {}) or {}


def _raw_config_default(src):
    return str(_tasks_conf(src).get("default_agent") or "").strip()


def config_default_agent(src):
    raw = _raw_config_default(src)
    return _canon_name(raw) if raw else ""


def agents_order(src):
    """tasks.agents_order 归一成正式名字；不认识的忽略，漏掉的按缺省顺序接在后面。"""
    raw = _tasks_conf(src).get("agents_order")
    out = []
    if isinstance(raw, (list, tuple)):
        for x in raw:
            n = _canon_name(x) if isinstance(x, str) else ""
            if n and n not in out: out.append(n)
    for n in DEFAULT_ORDER:
        if n not in out: out.append(n)
    return out


def agents_config_problems(src):
    """tasks.default_agent / tasks.agents_order 的形状和名字错误；解析时忽略，/status 里给人看。"""
    out, t = [], _tasks_conf(src)
    raw_default = _raw_config_default(src)
    if raw_default and not _canon_name(raw_default):
        out.append(tr("agents.bad_default_agent", name=raw_default))
    if "agents_order" in t and not isinstance(t.get("agents_order"), (list, tuple)):
        out.append(tr("agents.bad_agents_order_type"))
    elif isinstance(t.get("agents_order"), (list, tuple)):
        bad = [str(x) for x in t.get("agents_order") if not isinstance(x, str) or not _canon_name(x)]
        if bad: out.append(tr("agents.bad_agents_order_names", names=T('、').join(bad)))
    return out


def owner_default_agent():
    with _CAT_LOCK:
        raw = _cat_load().get("default_agent")
    return _canon_name(raw) if isinstance(raw, str) else ""


def set_owner_default(src, name):
    """/agents use：主人本人定缺省智能体。存 state/agents-models.json，不改 config.json。"""
    raw = str(name or "").strip()
    if _raw_config_default(src): return False, tr("agents.use_config_locked")
    if raw.lower() == "auto":
        with _CAT_LOCK:
            d = _cat_load(); d.pop("default_agent", None); _cat_save(d)
        return True, tr("agents.use_cleared")
    canon = _canon_name(raw)
    if not canon: return False, tr("agents.unknown", name=raw)
    info = profile(src, canon, probe=False, bootstrap=False)
    if not info.get("usable"): return False, refusal(info, tr("agents.use_not_saved"))
    with _CAT_LOCK:
        d = _cat_load(); d["default_agent"] = canon; _cat_save(d)
    return True, tr("agents.use_saved", label=info.get("label") or canon, name=canon)


def _default_skip(src, info, repo, need):
    """候选不满足要求的第一原因：可用性沿用 list 的同一判断，再看能力。不看仓库（权限跟成员走），repo 参数留着兼容调用方。"""
    name, label = info.get("name") or "", info.get("label") or info.get("name") or ""
    if not info.get("usable"):
        return {"name": name, "status": info.get("status") or "unusable", "why": info.get("why") or ""}
    missing = missing_caps(info.get("cls"), need, info.get("conf"))
    if missing:
        return {"name": name, "status": "no_capability", "why": tr("agents.no_capability", label=label, capability=", ".join(missing))}
    return None


def default_for(src, purpose="task_run", repo=None, skip=()):
    """按 配置 → 主人定的 → agents_order 找缺省智能体。纯查询：只读配置、状态和清单缓存，不起程序、不写文件。skip 是交接时已试过的，直接越过。"""
    purpose = str(purpose or "task_run").strip() or "task_run"
    if purpose not in PURPOSES:
        return {"ok": False, "purpose": purpose, "error": tr("agents.unknown_purpose", purpose=purpose), "skipped": []}
    need = PURPOSE_CAPS.get(purpose)
    infos = _choice_profiles(src)
    cfg, owner = config_default_agent(src), owner_default_agent()
    planned = ([("config", cfg)] if cfg else []) + ([("owner", owner)] if owner else []) + [("order", n) for n in agents_order(src)]
    candidates, seen = [], set()
    for source, name in planned:
        if name and name not in seen:
            seen.add(name); candidates.append((source, name))
    skipped, preferred_bad = [], ""
    skipnames = {_canon_name(x) for x in skip if isinstance(x, str) and _canon_name(x)}
    top_preferred = cfg or owner or ""
    for source, name in candidates:
        if name in skipnames: continue
        info = infos.get(name) or profile(src, name, probe=False, bootstrap=False)
        bad = _default_skip(src, info, repo, need)
        if bad:
            skipped.append(bad)
            if source in ("config", "owner") and not preferred_bad:
                preferred_bad = tr("agents.default_preferred_bad_" + source, source=tr("agents.source_" + source), name=name,
                                   why=with_how(bad["why"] or bad["status"], name, bad.get("status")))
            continue
        degraded = bool(top_preferred and top_preferred != name)
        why = preferred_bad if degraded else ""
        return {"ok": True, "purpose": purpose, "agent": name, "model": info.get("model") or "", "effort": info.get("effort") or "",
                "source": source, "degraded": bool(degraded), "why": why, "skipped": skipped}
    reasons = T('；').join(_tried_reason(x) for x in skipped)   # 回执里的 skipped 还是原来的 why；这句给人看的 error 接上怎么办
    return {"ok": False, "purpose": purpose, "error": tr("agents.default_none", purpose=purpose, reasons=reasons), "skipped": skipped}


def default_line(src, repo=None, lang="zh"):
    """/agents 总览开头的缺省说明唯一拼装处：当前缺省是谁、来自哪里；自动选的同屏给固定、恢复自动和改顺序的办法，降级时写清原定的谁、为什么、这次用了谁。"""
    def display(name):
        label = getattr(AGENTS.get(name), "label", name)
        if not name or label == name: return label or name
        return f"{label}（{name}）" if lang == "zh" else f"{label} ({name})"

    d = default_for(src, "task_run", repo)
    if not d.get("ok"): return tr("agents.default_line_none", lang)
    label = getattr(AGENTS.get(d["agent"]), "label", d["agent"])
    first = tr("agents.default_line", lang, label=label, name=d["agent"], source=tr("agents.source_" + d["source"], lang))
    lines = [first, tr("agents.default_explain_" + d["source"], lang, name=d["agent"])]
    if d.get("degraded") and d.get("skipped"):
        skipped = d["skipped"][0]
        preferred = display(skipped.get("name") or "")
        def degraded_text(key):
            return tr(key, lang, preferred=preferred, why=skipped.get("why") or skipped.get("status") or "", label=label, name=d["agent"])
        if skipped.get("name") == config_default_agent(src):
            lines = [degraded_text("agents.default_degraded_config"), tr("agents.default_explain_config_degraded", lang)]
        else:
            lines.append(degraded_text("agents.default_degraded"))
    return "\n".join(lines)


def command_payload(src, req):
    """操作表 agents 命令的纯数据回执；ops.payload_receipt 按接口约定包成一行 JSON。"""
    do = str((req or {}).get("do") or "")
    repo = str((req or {}).get("repo") or "").strip()
    if do == "list": return {"ok": True, "agents": available(src, repo or None)}
    if do == "default": return default_for(src, (req or {}).get("purpose") or "task_run", repo or None)
    if do != "choose": return {"ok": False, "error": tr("agents.choice_bad_do")}
    try:
        models = assignment_map((req or {}).get("model") or "", "model")
        efforts = assignment_map((req or {}).get("effort") or "", "effort")
    except ValueError as e:
        return {"ok": False, "error": str(e), "tried": []}
    return resolve_choice(src, (req or {}).get("prefer") or "", (req or {}).get("fallback") or (), repo or None, models, efforts)


def check_member_model(src, name, model, owner_direct=False, bootstrap=True):
    """member add/set 带 model 时的硬闸门。返回 (接受?, 说明, 是不是主人单独指定且仍在清单)。
    主控在主人私聊里代办（owner_direct）只放行主人定下的模型、订阅制清单里的模型或清单标明免费的；按模型标价的付费和价格未知都只有主人亲手斜杠命令能定。"""
    want = str(model or "").strip()
    base_info = profile(src, name, probe=False, bootstrap=bootstrap)
    info = base_info
    if not info.get("usable") and want and info.get("status") == "no_model":
        trial = profile(src, name, probe=False, bootstrap=bootstrap, assume_model=want)
        if trial.get("usable"): info = trial
        else: return False, refusal(trial), False
    if not info.get("usable"):
        msg = refusal(info)
        if not want and info.get("status") == "no_model": msg += tr("agents.need_model_member")
        return False, msg, False
    if not want: return True, "", False
    current = base_info.get("base_model") or base_info.get("model")
    if want == current: return True, "", False
    rows = {m["id"]: m for m in legal_model_rows(info)}
    row = rows.get(want) if valid_model_id(want) else None
    if owner_direct and row:
        if subscription_billing(info.get("cls")) or price_free(row): return True, "", False
        return False, T('付费模型请你本人发 /agents default {0} {1}，或 /model <成员名> {2}。', name, want, want), False
    why = T('模型由主人定：{0} 当前用 {1}。', info['label'], current or T('（没选）'))
    if owner_direct: why = T('{0} 不在 {1} 的当前合法模型里；', want, info['label']) + why
    return False, why + T('要换模型，主人发 /agents default；要给成员单独指定，也只能主人本人定清单里的模型。'), False


def config_warnings(src):
    """/status 里说明 tasks.agents 哪一项写错；只读配置形状，不探测。"""
    out = []
    for n in AGENTS:
        raw = _confmap(src).get(n)
        if raw is not None and raw is not False and not isinstance(raw, dict):
            out.append(T('config.json 的 tasks.agents.{0} 写错了：只接受对象或 false（现在写成了 {1}），{2} 不可用。', n, type(raw).__name__, getattr(AGENTS[n], 'label', n)))
    out.extend(agents_config_problems(src))
    return out


def probe_background(src):
    """服务启动后的后台清单探测：只补过期或没有的缓存，成员和任务路径不触发。"""
    def go():
        for n, cls in AGENTS.items():
            if getattr(cls, "discover", False):
                try: profile(src, n, probe=True, probe_configured=True, wait_probe=False)
                except Exception: pass
    return bg_start("yb-bg-agent-catalog-startup", go)


def choose_hint(info, limit=5):
    ids = [m["id"] for m in info.get("models") or []]
    return tr("agents.choose", command=T('/agents default {0} <模型>', info['name']), choices=T('、').join(ids[:limit]) or T('（清单是空的）'))


def refusal(info, then=""):
    """不能选这一家时给人看的完整原因；没选模型时带上怎么定和可选模型。then 接在原因后面（“，先不换”这类）；
    最后是主人该怎么办（how_to：没装、没登录才有）。说这家不能用的回执都从这里出，“怎么办”只有 how_to 一个来源。"""
    name, status = info.get("name") or "", info.get("status") or ""
    if status == "no_model" and (info.get("cls") and getattr(info["cls"], "discover", False)):
        detail = str(info.get("why") or "")
        head = tr("agents.need_model_why", label=info["label"], why=detail) if detail and detail != tr("agents.no_model") else tr("agents.need_model", label=info["label"])
        return head + T('：') + choose_hint(info) + then
    head, how = f"{info.get('label') or name} {info.get('why') or ''}".strip(), how_to(name, status)
    if not how: return head + then
    return head + then.rstrip("\u3002.") + tr("rules.end") + how   # then 自带句号时（“。没保存。”）不叠成两个


def model_rows_text(rows, limit=0, cls=None):
    """limit=0 也不是无限：清单来自外部程序，行数没上限，回给 IM 前必须有硬顶。"""
    out, total = [], len(rows or [])
    cap = limit if limit else 150
    show = rows if total <= cap else rows[:cap]
    priced = not subscription_billing(cls)
    for m in show:
        line = "· " + m["id"] + ((" — " + m.get("name", "")) if m.get("name") and m.get("name") != m["id"] else "")
        if priced and m.get("paid"): line += T('（') + tr('agents.paid') + T('）')
        elif priced and not m.get("free"): line += T('（') + tr('agents.price_unknown') + T('）')
        out.append(line)
    return out, total, len(show)


def models_text(src, name="", refresh=False):
    """/agents models [名字]：总览每家一段；写名字时给完整清单。"""
    if name:
        name = ALIAS.get(name.lower(), name.lower())
        if name not in AGENTS: return tr("agents.unknown", name=name) + T('。') + tr("agents.models_usage")
    names = [name] if name else list(AGENTS)
    out = []
    for n in names:
        info = profile(src, n, refresh=refresh, probe=True, probe_configured=True, wait_probe=bool(refresh))
        if not refresh and info.get("requerying") and not info.get("models"):
            th = _PROBE_THREADS.get(n)
            if th: th.join(0.35)   # 首次还没有缓存可回时给快速 CLI 一个很短的窗口；慢 CLI 不堵 IM
            if th and not th.is_alive(): info = profile(src, n, probe=False)
        cls = info["cls"]
        if getattr(cls, "builtin", False):
            out += [info['label'] + T('（') + n + T('）') + T('：') + tr('agents.available') + T('，') + tr('agents.builtin')]
            continue
        head = info['label'] + T('（') + n + T('）') + T('：')
        rows = info.get("models") or []
        if info.get("disabled") or info.get("status") in ("not_installed", "not_configured", "missing_config", "not_logged_in", "unusable", "config_error"):
            out.append(head + with_how(info["why"], n, info.get("status")))
            continue
        sel = info.get("model") or tr("agents.no_model")
        state = tr("agents.available") if info.get("usable") else info.get("why") or tr("agents.no_model")
        if info.get("status") == "no_model": out.append(head + sel)   # 还没选模型时不重复写“还没选模型；模型 还没选模型”
        else: out.append(head + T('{0}；模型 {1}', state, sel))
        if info.get("program"): out.append(T('  程序：') + info["program"])
        if info.get("transport"): out.append("  " + tr("agents.transport", transport=info["transport"]))
        if info.get("requerying"): out.append(T('  正在后台重查清单，先给已有缓存。'))
        elif info.get("catalog_stale"): out.append(T('  清单超过 24 小时没重查，先按缓存显示；主人可发 /agents refresh。'))
        if info.get("catalog", {}).get("truncated"): out.append(T('  清单输出超过读取上限，末尾不完整的一条已丢弃（truncated）。'))
        if info.get("catalog", {}).get("dropped"): out.append(T('  外部程序输出的 {0} 行模型标识不合规，已丢弃。', info['catalog']['dropped']))
        if subscription_billing(cls): out.append("  " + tr("agents.subscription_usage" if getattr(cls, "usage_report", False) else "agents.subscription"))
        if rows:
            limit = 0 if name else 12
            lines, total, shown = model_rows_text(rows, limit, cls)
            out.append("  " + tr("agents.models_total", total=total))
            out += ["  " + x for x in lines]
            if total > shown: out.append("  " + tr("agents.more", shown=shown, name=n))
        if info.get("efforts"): out.append("  " + tr("agents.efforts", efforts=T('、').join(info["efforts"])))
        if not info.get("model") and getattr(cls, "discover", False): out.append("  " + tr("agents.set_command", name=n))
    return "\n".join(out)


def refresh_models(src):
    for n, cls in AGENTS.items():
        if getattr(cls, "discover", False): profile(src, n, refresh=True, probe=True, probe_configured=True)
    return tr("agents.refreshed")


def set_default(src, name, model, effort=""):
    """/agents default 名字 模型 [思考档]：存 state/agents-models.json，不改 config.json。"""
    name = ALIAS.get((name or "").lower(), (name or "").lower())
    cls = AGENTS.get(name)
    if not cls: return tr("agents.unknown", name=name)
    if not getattr(cls, "discover", False): return tr("agents.unsupported_default", label=getattr(cls, "label", name))
    info = profile(src, name, refresh=True, probe=True, probe_configured=True)
    if info["status"] in ("disabled", "not_installed", "not_logged_in", "unusable"):
        return refusal(info)
    if info.get("config_locked"):
        return tr("agents.config_wins", model=info["model"])
    rows, ids = info.get("models") or [], [m["id"] for m in info.get("models") or []]
    chosen = model
    if chosen not in ids and effort and f"{model}-{effort}" in ids: chosen = f"{model}-{effort}"
    if chosen not in ids:
        return tr("agents.bad_model", model=model, label=info["label"], choices=T('、').join(ids[:5]) or T('（清单是空的）'))
    efforts = list(info.get("efforts") or ())
    if effort and efforts and effort not in efforts: return tr("agents.bad_effort", efforts=T('、').join(efforts))
    with _CAT_LOCK:
        d = _cat_load(); d["defaults"][name] = {"model": chosen, "effort": effort, "ts": time.time()}; _cat_save(d)
    return tr("agents.default_saved", label=info["label"], model=chosen, effort=(T('（思考 {0}）', effort) if effort else ""))


def _read_json(path):
    """整读一份 JSON；读不到、读坏了照常抛出去，怎么兜由调用方定（给 _file_json 当读取函数：抛了就不缓存，下一回重试）。"""
    with open(path, encoding="utf-8") as f: return json.load(f)


def paused(tk, name):
    """这家 Agent 现在为什么不派活：更新后自检没过，或正在更新（state/agents-versions.json，agent_updates.py 写）。空串是能用。
    按文件状态缓存（_file_json）：每轮巡检每件活都来问，文件没变不再读、不再解析；agent_updates 换上去的是新文件，下一次就重读。读不到、读坏了不缓存，照旧每回重试。"""
    import time
    try:
        p = os.path.join(getattr(tk, "ROOT", os.path.dirname(os.path.abspath(__file__))), "state", "agents-versions.json")
        a = (_file_json(p, lambda: _read_json(p)).get("agents") or {}).get(name) or {}
    except (OSError, ValueError): return ""
    if a.get("paused"): return T('暂停派活：') + a["paused"]
    return T('正在更新，先不派活') if a.get("updating") and time.time() - a["updating"] < 2 * 3600 else ""


def get(tk, t):
    """这个任务的适配器。任务开工时记下的程序路径（任务记录的 prog：{"agent", "path"}，tasks_run 开工那一下写的）放进去：这家后面换了版本，在跑的任务后续每一轮还用开工时那一份。
    failed、lost 接着干时同样：prog 还是这家自己的、文件还在就沿用（旧程序还在就用旧的），不在了才记下现在在用的那一版（agents.task_pin、tasks_run._run）。"""
    n = (t or {}).get("agent") or "claude"
    z = AGENTS.get(n, Claude)(profile(tk, n, probe=False).get("conf") or {})
    pin = (t or {}).get("prog")
    if isinstance(pin, dict) and pin.get("agent") == n and isinstance(pin.get("path"), str): z.pinned = pin["path"]
    return z


def pin_path(ag):
    """开工时记进任务记录的程序路径：这家按 bin()（Pi 按 cli()，Claude Code 也按 bin()：盘上记的在用版，没记过才是 PATH 最前的独立目录版）现在解析出来的那一份。按 cmd 起的家不记（它的程序不走这条查法）。
    解析程序路径出了错就让它抛出去：这里不吞——同一个查法下一步起程序还要用，路径都解析不出的任务本来也开不了工。"""
    if isinstance(ag.conf.get("cmd"), list) and ag.conf["cmd"]: return ""
    if callable(getattr(ag, "bin", None)): return _exe(ag.bin())
    if callable(getattr(ag, "cli", None)): return _exe(ag.cli(), script_ok=True)
    return ""


def task_pin(t, ag):
    """任务记录里的 prog 还算不算数：是这家自己的、文件还在。"""
    pin = (t or {}).get("prog")
    return isinstance(pin, dict) and pin.get("agent") == ag.name and isinstance(pin.get("path"), str) and bool(os.path.exists(pin["path"]))


# ---------- 自动选：没点名智能体的活，哪些交给便宜的智能体 ----------
FRONT = r'前端|界面|页面|样式|布局|交互稿|视觉|frontEnd/|\.(vue|tsx|jsx|css|scss|less|html|svelte)\b|\b(?:frontend|front-end|ui|ux|styling|layout|web\s?design)\b'   # 内部比对词：活的内容中英文都认，不包 T（英文实例翻成英文正则就废了）
RISKY = r'权限|鉴权|登录|支付|付款|账单|订阅|密钥|凭据|加密|数据迁移|并发|生产环境|billing|payment|\bauth|\b(?:permission|login|credential|secret|encrypt|migration|production)\b'   # 内部比对词：同上

def stats(tk, name="zcode"):
    """自动选的成绩：开了几个、结束几个、一次过几个。取消的、没跑成的（拥堵、沙箱、护栏没触发，跟质量无关）不算。"""
    ts = [t for t in tk.all_tasks() if t.get("agent_first") == name and t.get("status") != "cancelled" and t.get("agent_out") != "infra"]
    end = [t for t in ts if t.get("agent_out") or t.get("status") == "failed"]
    return len(ts), len(end), sum(t.get("agent_out") == "pass" for t in end)

def report(tk, name="zcode"):
    n, end, ok = stats(tk, name)
    if not any(t.get("agent_first") == name for t in tk.all_tasks()): return ""
    us = [t["agent_usage"] for t in tk.all_tasks() if t.get("agent_first") == name and t.get("agent_usage")]
    g = lambda k: sum(u.get(k) or 0 for u in us)
    bad = sum(t.get("agent_out") == "infra" for t in tk.all_tasks() if t.get("agent_first") == name)
    return tr("agents.report", getattr(tk, "LANG", "zh"), label=AGENTS[name].label, n=n, end=end, ok=ok, bad=bad,
              input=g('input'), cached=g('cached'), output=g('output'))

def _explicit_agent_model(d):
    """这次点名智能体时显式给的模型：成员档案带出来的是 agent_model，派活块直写的是 agent_model_req。"""
    return str((d or {}).get("agent_model") or (d or {}).get("agent_model_req") or "").strip()


def unfit(tk, z, d, owner, ex):
    """这件活不能交给它的原因（边界，谁点名都不放）；空串是能接。谁派的都一样：服务是主人一个人的助理（owner 参数留着兼容，不再看）。
    只看能力边界：没暂停、本机可用、规则文件装得下、云端和定时这类用途撑不撑得住。不看仓库和角色：权限跟成员走（成员已批的范围），
    没有成员的任务由任务自己的仓库和服务沙箱定。"""
    if why := paused(tk, z.name): return f"{z.label} {why}"   # 更新后自检没过、或正在更新（S8）：谁派的都不接，换别家
    info = profile(tk, z.name, probe=False, assume_model=_explicit_agent_model(d))
    if not info.get("usable"): return refusal(info)
    if why := tk.rules_fit(z.name, d): return why   # 它装不下这件活的规则文件（成员档案、常驻提示词、共享节都在 d 这份字段里）：派活、换智能体、挪任务时就说清，不等开工才发现；字节只在 rules_size 算
    if d.get("member") or getattr(z, "builtin", False):   # 成员（上级定了用它）和内置 Claude 只看边界——不上云端、本机可用；定时、范围照接，验证、验收、收口这些只限制别家
        return T('不上云端') if ex == "cloud" else ""
    return (T('不上云端') if ex == "cloud" else T('定时运行不接（定时运行的读范围靠服务的沙箱，别家智能体不按它跑）') if d.get("schedule") or (d.get("scope") and not d.get("box_scope"))
            else T('要有验证命令') if not d.get("verify") else T('不配独立验收') if d.get("accept") else T('收口的活不接') if d.get("closing")
            else T('本机没装好') if callable(getattr(z, "ready", None)) and not z.ready() else "")


def shell_boundary_ok(cls, conf, lang="zh"):
    """这家能不能保证范围的 shell 边界（带读边界、又要跑 shell 的任务，shell 命令不能越出读边界）。能返回空串，不能返回原因。
    只认真实进程隔离：Claude 的 scoped 任务由服务沙箱给边界，Pi 整个进程进 bwrap，ZCode 按设计在沙箱内执行；agy 和 Devin 的本机进程不进 bwrap，
    P1b MR6 起它们的 shell 命令由钩子改写进服务按同一份范围搭的 bwrap（声明在 shell_rewrite；开工前还有一道真 bwrap 预检，tasks_run.shell_boundary_gate），
    本机没有 bwrap 时开工前的预检搭不出箱，同样不开工。agy 配的是 ACP：它改不了参数；MR6 审查后裁定不再信 --help 预检，没有显式配成 stream-json 就按 SHELL_BOUNDARY_UNSUPPORTED 拒。没声明 shell_rewrite 的新 harness 一律按不能接。"""
    if cls.name in ("claude", "pi", "zcode"): return ""
    if not getattr(cls, "shell_rewrite", False): return tr("agents.shell_boundary_unsupported", lang)
    if cls.name == "agy" and (conf or {}).get("transport") == "acp":
        return tr("agents.acp_shell_stream_unavailable", lang, why=tr("agents.acp_stream_not_configured", lang))
    return ""


def shell_boundary_precheck(tk, ag, t, lang="zh"):
    """开工前的 shell 边界预检（P1b MR6）：带读边界又给了 shell 的权限范围在 agy/Devin 上，真 bwrap 按这一份范围在箱里跑一条命令（clone_git：开工用的同一个
    登记入口），跑不出来硬边界就不算可用；agy 这一轮是 ACP 时直接失败关闭（MR6 审查后裁定 4：--help 会撒谎，没有显式配成 stream-json 就不接）。
    返回说给主人的原因，空串是通过。这里不起任何智能体任务。"""
    label = getattr(ag, "label", ag.name)
    if not str(tk.clone_git(t, "--version") or "").strip():
        return tr("agents.shell_box_probe_failed", lang, label=label, why=tk.box_why(t) if tk.sandbox(t) is None else tr("agents.probe_exit", lang, rc=1))
    if ag.name == "agy" and ag.transport(t) == "acp":
        return tr("agents.acp_shell_stream_unavailable", lang, why=tr("agents.acp_stream_not_configured", lang))
    return ""


def scope_gap(cls, sc):
    """这份权限范围里，这家没有对应原生工具的能力（映射表里确认没有的格子）。默认范围（caps 是 *）不算：各家都按能力缺口处理，不当权限拒绝；
    待核的格子（没登记）也不算。"""
    if sc.get("profile") == "default" or sc.get("caps") == "*": return []
    caps = permcaps.expand_caps(sc["caps"], sc.get("caps_catalog")) if "caps" in sc else permcaps.translate_legacy_tools(sc.get("tools") or [])
    return [c for c in caps if c in permcaps.CAPS_V1 and permcaps.mapping_state(cls.name, c) == "none"]


def frozen_scope(tk, t):
    """任务带着的权限范围文件读出来的那一份。读不出、形状不对时是 {"unresolved": 原因}：换家的能力判断跳过范围这几项，
    交给后面的重新冻结（tasks.refreeze_scope）把原因报出去、不开工——不在这里把失败换成空值接着换家。"""
    try: return tk.members._read_scope(tk._me(), t["scope"])
    except ValueError as e: return {"unresolved": str(e)}


def switch_unfit(tk, name, t):
    """把任务 t 换给 name 这家，能力上的原因（P1b MR5）：返回 (原因码, 说给主人的话)。能换返回 ("", "")。
    原因码只取 tasks.SWITCH_REASONS 里“这家是点名的”（EXPLICIT_AGENT）以外的 7 个，那一条由 tasks.may_switch_agent 判。交接、/model、额度挪都问这里：
    没装、没配、没登录、更新没过、暂停是 AGENT_NOT_INSTALLED；没选模型是 MODEL_UNAVAILABLE；规则文件装不下是 RULES_TOO_LARGE；
    要云端执行、云端带不上范围是 CLOUD_SCOPE_UNSUPPORTED；带着一份权限范围换家时，范围里这家没有对应工具的能力是 CAPABILITY_MISSING；
    带读边界又要跑 shell、这家保证不了 shell 边界是 SHELL_BOUNDARY_UNSUPPORTED；在等人回话的成员对话轮、这家不能续接会话是 RESUME_UNSUPPORTED。
    派活时的边界（unfit：谁点名都不放的那几条）成员任务在这里就问完了；不是成员的任务，unfit 剩下的几条都按能力缺口记。"""
    cls = AGENTS.get(name)
    same_agent_model = ((t or {}).get("model") or "") if name == ((t or {}).get("agent") or "claude") else ""
    info = profile(tk, name, probe=False, assume_model=same_agent_model) if cls else {"usable": False, "conf": {}}
    conf, lang = info.get("conf") or {}, getattr(tk, "LANG", "zh")
    label = info.get("label") or getattr(cls, "label", name)
    if not cls or (not conf and not getattr(cls, "builtin", False)): return tk.agent_refusal_code(tk, name), (refusal(info) if info.get("why") else tr("agents.not_configured", lang, name=name))
    if why := paused(tk, name): return "AGENT_NOT_INSTALLED", f"{cls.label} {why}"
    if not info.get("usable"): return tk.agent_refusal_code(tk, name), refusal(info)
    no = lambda code, why: (code, tr("model.cannot_switch", lang, name=name, why=why))   # 照原来的写法点名是哪一家（配置里的名字）
    if why := tk.rules_fit(name, t): return no("RULES_TOO_LARGE", why)
    if t.get("member"):
        if t.get("exec") == "cloud": return no("CLOUD_SCOPE_UNSUPPORTED", tr("model.cloud_member_unsupported", lang))
    elif why := unfit(tk, cls(conf), dict(t, agent_model=same_agent_model), True, t.get("exec")):
        return no("CLOUD_SCOPE_UNSUPPORTED" if t.get("exec") == "cloud" else "CAPABILITY_MISSING", why)
    # 带着一份权限范围换家（只为搭沙箱的空范围不算）：范围跟成员走，可这家得接得住这份范围
    if tk.member_perm_scope(t) and t.get("scope"):
        sc = frozen_scope(tk, t)
        if not sc.get("unresolved"):   # 旧范围读不出、形状不对：不按某一家接不住算，交给后面的重新冻结失败关闭（refreeze_scope）
            if gap := scope_gap(cls, sc): return "CAPABILITY_MISSING", tr("model.scope_capability_missing", lang, label=label, caps=T('、').join(gap))
            if "shell.exec" in tk.members.scope_caps(sc) and (sc.get("enforce_read") or sc.get("profile") == "scoped" or sc.get("read")):
                if why := shell_boundary_ok(cls, conf, lang): return no("SHELL_BOUNDARY_UNSUPPORTED", why)
    if t.get("chat") and "resume" in missing_caps(cls, ("resume",), conf):
        return "RESUME_UNSUPPORTED", tr("model.resume_unsupported", lang, label=label)
    return "", ""


def movable(tk, t, name="zcode", coded=False):
    """额度不够时，排着队的任务能不能换给它。主人点头才换，所以不看自动选的前端、风险那几条；能力边界和 /model、失败交接同问 switch_unfit。
    coded=True 返回 (原因码, 原因)：换智能体被拒的机器可读码和 /model、失败交接同一张枚举；不是换家判定的（本来就不是 Claude 在做）原因码是空串，落账时按 CAPABILITY_MISSING 记。"""
    out = lambda code, why: (code, why) if coded else why
    info = profile(tk, name, probe=False) if name in AGENTS else {"usable": False, "why": T('没配 {0}', name)}
    if name != "zcode" or not info.get("configured"): return out(tk.agent_refusal_code(tk, name) if name in AGENTS else "AGENT_NOT_INSTALLED", T('没配 {0}', name))
    if get(tk, t).name != "claude": return out("", T('本来就不是 Claude 在做'))
    if t.get("schedule"): return out("CAPABILITY_MISSING", T('定时任务不换'))
    code, why = switch_unfit(tk, name, t)
    return out(code, why)

def default_task_choice(tk, d, pm, skip=()):
    """没点名智能体的任务，按缺省链解析成要并进的任务字段。内置那家沿用原来的空 agent 写法，装了 Claude 的实例行为和事件不变。"""
    ch = default_for(tk, "task_run", d.get("repo") or d.get("project"), skip=skip)
    ch["fields"] = {}
    if not ch.get("ok"): return ch
    name, cls = ch["agent"], AGENTS.get(ch["agent"])
    if getattr(cls, "builtin", False): return ch
    info = profile(tk, name, probe=False)
    rmodel = resolve_launch_model(tk, name, ch.get("model") or "", ch.get("effort") or "", False)
    if not rmodel.get("ok"):
        ch.update(ok=False, error=rmodel.get("why") or ch.get("error") or "", agent="")
        return ch
    ch["fields"] = {"agent": name, "agent_first": name, "model": rmodel["model"], "effort": rmodel["effort"] or ch.get("effort") or "",
                    "auto_model": False, "agent_back": {"model": pm.get("model", ""), "effort": pm.get("effort", "")}, "tried_agents": [name]}
    return ch

def task_agent_availability(tk, repo=None):
    """这个项目现在能用的智能体名字（展示用）：本机可用、没暂停。不看仓库（权限跟成员走），repo 留着兼容调用方。"""
    out = []
    for name, cls in AGENTS.items():
        info = profile(tk, name, probe=False)
        if not info.get("usable") or paused(tk, name): continue
        out.append(info.get("label") or getattr(cls, "label", name))
    return out


def explicit_agent_error(tk, want, repo=None, model="", defer_no_model=False):
    """点名智能体能不能用。能返回 (规范名, 空串)；不能返回 (空串, 给人看的原因和现在可用的)。
    空 agent 是“没点名”，绝不进这里；点名的不可用也不在这里改投别家。只说能力原因：权限跟成员走，不看仓库。
    model 是这次显式指定的模型：可用性按它算；defer_no_model 给成员命令用，没选模型这件交由模型闸门给出怎么指定的回执。"""
    raw = str(want or "").strip()
    name = ALIAS.get(raw.lower())
    if not name:
        avail = T('、').join(task_agent_availability(tk, repo)) or tk.tr("agents.none_available")
        return "", tk.tr("agents.explicit_unknown", name=raw or "empty", avail=avail)
    cls, info = AGENTS.get(name), profile(tk, name, probe=False, assume_model=model)
    bad = ""
    if not cls or (not info.get("usable") and not (defer_no_model and info.get("status") == "no_model")): bad = refusal(info)
    elif paused(tk, name): bad = paused(tk, name)
    if bad:
        avail = T('、').join(task_agent_availability(tk, repo)) or tk.tr("agents.none_available")
        return "", tk.tr("agents.explicit_unavailable", label=info.get("label") or name, why=bad, avail=avail)
    return name, ""


def pick(tk, d, pm, owner, ex):
    """派活时定智能体，返回要并进任务的字段和没选上的原因。主人派的、本机跑、有验证命令、没配独立验收的开发活才考虑；
    没点名智能体时，前端、高风险、Jev 判风险不低的留给 Claude。"""
    import re
    want = d.get("agent_req") or d.get("agent") or ""
    def no_choice(why):
        """自动选没选上时，没点名的活按缺省链走；点名的照旧把原因交回派活处。"""
        if want: return {}, why
        ch = default_task_choice(tk, d, pm)
        return (ch["fields"], "") if ch.get("fields") else ({}, why)
    if d.get("member") and want in AGENTS and want != "claude":   # 成员的 Agent 是上级定的：不走自动选的条件，只看边界（4.0）
        z = AGENTS[want](profile(tk, want, probe=False, assume_model=_explicit_agent_model(d)).get("conf") or {})
        why = unfit(tk, z, d, owner, ex)
        if why: return {}, why
        info = profile(tk, want, probe=False, assume_model=_explicit_agent_model(d))
        base_model = info.get("base_model") or info.get("model") or z.conf.get("model") or ""
        if d.get("agent_model_req") and d.get("agent_model_req") != base_model:
            return {}, T('模型由主人定：{0} 当前用 {1}。要换模型，主人发 /agents default。', info.get('label') or want, base_model)
        rmodel = resolve_launch_model(tk, want, d.get("agent_model") or "", d.get("effort") or "", bool(d.get("agent_model_owner")))
        if not rmodel["ok"]: return {}, rmodel["why"]
        return {"agent": want, "agent_first": want, "model": rmodel["model"],
                "effort": rmodel["effort"] or z.conf.get("effort", "high"), "auto_model": False, "agent_back": {"model": pm["model"], "effort": pm["effort"]},
                **({"agent_model_owner": True} if d.get("agent_model_owner") else {})}, ""
    name = want if want in AGENTS and want != "claude" else "zcode"   # 没点名只试 ZCode；点名 agy 就只看 agy，没配就留给 Claude，不会变成 ZCode
    z = AGENTS[name](profile(tk, name, probe=False, assume_model=_explicit_agent_model(d)).get("conf") or {})
    if want == "claude" or (want and not profile(tk, want, probe=False).get("configured") and not profile(tk, want, probe=False).get("discovered")) or not z.conf: return no_choice("")
    hard = unfit(tk, z, d, owner, ex) or (T('主人指定了模型') if d.get("forced") else "")
    if hard: return no_choice(hard)
    if not want and (d.get("role") or "") not in tk.AUTO_ROLES: return no_choice(tr("agents.auto_dev_roles_only"))   # 自动选只拿开发的活（系统自己挑活时的保守规矩，不是按智能体划的权限）；点名的只看边界
    if not pm.get("auto_model") or pm.get("model") == "opus": return no_choice(T('要用更强的模型'))
    if d.get("lead") and not want: return no_choice(T('负责人的活留给 Claude'))   # 一个负责人做完整个版本，自动选只拿小活比
    if sum(t.get("agent_out") == "infra" for t in tk.all_tasks() if t.get("agent_first") == name) >= 5: return no_choice(T('没跑成的满 5 个，先查原因'))
    n, end, ok = stats(tk, name); trial, floor = int(z.conf.get("trial", 10)), float(z.conf.get("min_pass", 0.7))
    if end >= trial and ok / end < floor: return no_choice(T('先不自动派给它：{0} 个里一次过 {1} 个，不到 {2}', end, ok, f"{floor:.0%}"))
    if n >= trial and end < trial: return no_choice(T('先接着的几个还没出结果，等一等'))
    if not want:
        where = " ".join([d.get("title", ""), d.get("verify", ""), d.get("brief", ""), *(d.get("files") or [])])
        if re.search(FRONT, where, re.I): return no_choice(T('前端活'))
        if re.search(RISKY, where, re.I) or (pm.get("jev") or {}).get("risk", 0) >= 0.35: return no_choice(T('风险高'))   # 3.17 起不按风险分用 opus 了，这条线接上原来那道
    info = profile(tk, name, probe=False, assume_model=_explicit_agent_model(d))
    base_model = info.get("base_model") or info.get("model") or z.conf.get("model") or ""
    if d.get("agent_model_req") and d.get("agent_model_req") != base_model:
        return {}, T('模型由主人定：{0} 当前用 {1}。要换模型，主人发 /agents default。', info.get('label') or name, base_model)
    rmodel = resolve_launch_model(tk, name, d.get("agent_model") or "", d.get("effort") or "", bool(d.get("agent_model_owner")))
    if not rmodel["ok"]: return {}, rmodel["why"]
    return {"agent": name, "agent_first": name, "model": rmodel["model"], "effort": rmodel["effort"] or z.conf.get("effort", "high"),
            "agent_back": {"model": pm["model"], "effort": pm["effort"]},
            **({"agent_auto": True} if not want else {"agent_auto": False}),   # 点名的是定下来的；没点名、自动选挑中的是系统自己选的：这家接不了时 tasks.may_switch_agent 才许换别家
            **({"agent_model_owner": True} if d.get("agent_model_owner") else {})}, ""


def summary(tk, t, box, env):
    """换人前让前一个智能体写交接摘要（它自己的会话，缓存还热）。写不出返回空，由服务按 git 记录补。"""
    ag = get(tk, t)
    try:
        cmd, stdin = ag.command(tk, t, T('[交接] 这个任务要换另一个智能体接手。不要再改任何东西，只写一份压缩摘要：做到哪一步、改了哪些文件、定了什么做法和为什么、试过但没成的、还没做的、坑在哪。不超过 1500 字。'), True, "", box)
        r = subprocess.run(cmd, cwd=t["worktree"], env=env, capture_output=True, text=True, timeout=300, input=stdin or "")
        st, got = ag.stream(tk, t), ""
        for l in r.stdout.splitlines():
            try: rows = st.feed(json.loads(l))
            except ValueError: continue
            got = next((x["result"] for x in rows if x.get("type") == "result"), got)
        try: tk.usage_add(t["id"], getattr(st, "spent", None))   # 写摘要这一次的用量也算进任务的累计
        except Exception: pass
        return "" if st.trouble else got.strip()[:4000]
    except Exception as e:
        tk.decide(T('没写成交接摘要'), task=tk.ref(t), why=type(e).__name__); return ""


if __name__ == "__main__" and sys.argv[1:] == ["agy-hook"]:
    _emit_hook_result(agy_hook(sys.stdin.read()))
elif __name__ == "__main__" and sys.argv[1:] == ["pi-hook"]:
    print(json.dumps(pi_hook(sys.stdin.read()), ensure_ascii=False))
elif __name__ == "__main__" and sys.argv[1:] == ["devin-hook"]:
    rc, o = 2, ""
    try: rc, o = devin_hook(sys.stdin.read())
    finally:
        _emit_hook_result(_devin_internal_payload(rc, o))
        os._exit(rc)
elif __name__ == "__main__" and sys.argv[1:2] == ["devin-acp"]:
    devin_acp(sys.argv[2:], sys.stdin, sys.stdout)
elif __name__ == "__main__" and sys.argv[1:2] == ["agy-acp"]:
    agy_acp(sys.argv[2:], sys.stdin, sys.stdout)
