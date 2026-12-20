#!/usr/bin/env python3
"""智能体适配层：任务用哪个智能体 CLI 跑。一个任务开工时选定，中途不换；不得不换时由 tasks.hand_over 让前一个写摘要，后一个开新会话接手。

Input:  tasks 模块（tk）、任务、提示；config.json 的 tasks.agents.<名字>
Output: command() 命令和标准输入，Stream 把各家的事件流翻成 Claude 的 stream-json 形状，env()、home()、binds() 给环境和沙箱用，usage() 查各家额度（统一形状）；
        available()/default_for() 的可用清单、能力表和缺省智能体判断；python3 agents.py agy-hook / pi-hook / devin-hook 是各家的钩子入口，devin-acp 是服务和 devin acp 之间的小客户端
Pos:    tasks.py 按文件路径加载（门面：按 __all__ 绑定 11 个同目录 agents_*.py 部件，全局名字经 ag. 现取）。加一个智能体：在这里加一个类、登记进 AGENTS，run 循环不用改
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
import importlib.util, types, uuid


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


def _which_secure(prog):
    """PATH 发现只认绝对路径项：空项、点号和相对项一律不看。返回解析后的绝对真实路径。"""
    if not prog or os.sep in prog: return ""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d): continue
        p = os.path.join(d, prog)
        if os.path.isfile(p) and os.access(p, os.X_OK): return os.path.realpath(p)
    return ""


def _spawn_group(argv, **kw):
    """在自成进程组的新会话里起一个子进程，只读清单（_cli_meta）和零工具单轮（zero_launch）共用这一个入口：超时或判出不对时 os.killpg 整组杀掉，
    它起的子进程、孙进程都不能留下。程序由调用方给：只读清单是 self.bin() 的真实路径，零工具单轮是适配器 zero_chat() 拼的命令（别家是 bin() 的真实路径）。"""
    return subprocess.Popen(argv, start_new_session=True, **kw)


def _exe(p, script_ok=False):
    if not p: return ""
    p = os.path.expanduser(str(p))
    if os.sep not in p and not p.startswith("."):
        return _which_secure(p)
    p = os.path.realpath(p)
    return p if (os.path.isfile(p) if script_ok else os.access(p, os.X_OK)) else ""


# ---------- 拆出去的部件（arch67）：只放代码，经 ag 现取本模块的全局名字；搬走的名字在这里绑回本模块，别处照旧用 agents.名字 ----------
class _Owner:
    """拆出去的模块经它读写本模块的全局名字。测试和热替换改的是本模块的名字，拆出去的代码每次现取，看到的是同一份。"""
    def __init__(self, g): object.__setattr__(self, "_g", g)
    def __getattr__(self, k):
        try: return self._g[k]
        except KeyError: raise AttributeError(k) from None
    def __setattr__(self, k, v): self._g[k] = v

ag = _Owner(globals())

def _part(name):
    """加载同级部件：优先复用进程内字节码缓存回调（sys._yb_load_code），没有时按文件路径加载。"""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    mname = f"{name}_" + uuid.uuid4().hex[:8]
    loader = getattr(sys, "_yb_load_code", None)
    if loader is not None:
        m = types.ModuleType(mname)
        m.__file__ = p
        m.ag = ag
        exec(loader(p), m.__dict__)
        return m
    spec = importlib.util.spec_from_file_location(mname, p)
    m = importlib.util.module_from_spec(spec)
    m.__file__ = p
    m.ag = ag
    spec.loader.exec_module(m)
    return m

def _bind(mod):
    for n in mod.__all__: globals()[n] = getattr(mod, n)
    for n in getattr(mod, "__const__", ()): globals()[n] = getattr(mod, n)


_bind(_part("agents_claude"))


_bind(_part("agents_agy_core"))


_bind(_part("agents_agy_svc"))


_bind(_part("agents_agy_acp"))


_bind(_part("agents_agy_cls"))


_bind(_part("agents_pi_guard"))


_bind(_part("agents_devin_acp"))


_bind(_part("agents_devin_cloud"))


_bind(_part("agents_discover"))


_bind(_part("agents_avail"))


_bind(_part("agents_routing"))


PURPOSE_CAPS = {"member_chat": ("resume",), "accept": ("structured_output", "no_tools"), "ambient": ("structured_output", "no_tools"),
                "compact": ("compact",), "retro": ("oneshot", "no_tools"), "decide": ("no_tools",),
                "cloud_launch": ("cloud_control",), "terminal_handoff": ("terminal_handoff",)}


class Claude:
    """Claude 适配器薄壳：方法体在对应 agents_*.py 部件，调用经 ag.* 委派。"""
    name, label = "claude", "Claude Code"
    short_label = "Claude"
    builtin = True
    discover = False
    login_cmd = "claude"   # 装完在终端里运行一次它登录（docs/setup.md 第 5 节）
    efforts = ("low", "medium", "high", "xhigh", "max")
    boxed = False     # 一定在沙箱里跑
    fork = compact = budget = terminal = True   # 能分叉会话、能压缩、能按花费截停、人能在终端接手
    caps = dict(NO_CAPS, oneshot=True, structured_output=True, resume=True, compact=True, budget=True, cloud_control=True, terminal_handoff=True, quota=True, no_tools=True,
                text_stream=True, shell_qualifier=True)   # 原生认 Bash(前缀:*)
    def __init__(self, *args, **kwargs): return ag.claude_init(self, *args, **kwargs)
    def bin(self, *args, **kwargs): return ag.claude_bin(self, *args, **kwargs)
    def session_command(self, *args, **kwargs): return ag.claude_session_command(self, *args, **kwargs)
    def accept_command(self, *args, **kwargs): return ag.claude_accept_command(self, *args, **kwargs)
    def command(self, *args, **kwargs): return ag.claude_command(self, *args, **kwargs)
    def env(self, *args, **kwargs): return ag.claude_env(self, *args, **kwargs)
    def tips(self, *args, **kwargs): return ag.claude_tips(self, *args, **kwargs)
    def stream(self, *args, **kwargs): return ag.claude_stream(self, *args, **kwargs)
    def usage(self, *args, **kwargs): return ag.claude_usage(self, *args, **kwargs)


class ZCode:
    """ZCode 适配器薄壳：方法体在对应 agents_*.py 部件，调用经 ag.* 委派。"""
    name, label = "zcode", "ZCode"
    discover = False   # 没有官方的列模型命令：要写配置才可用
    login_cmd = None    # 不自动发现，登录状态服务不查
    efforts = ("low", "medium", "high", "xhigh", "max")
    boxed = True
    fork = compact = budget = terminal = False
    caps = dict(NO_CAPS, oneshot=True, resume=True, shell_qualifier=True)   # 带限定的 shell 靠钩子按命令前缀拦；主控对话轮不支持（main 上就没有），text_stream 照实不标
    def __init__(self, *args, **kwargs): return ag.zcode_init(self, *args, **kwargs)
    def tips(self, *args, **kwargs): return ag.zcode_tips(self, *args, **kwargs)
    def ready(self, *args, **kwargs): return ag.zcode_ready(self, *args, **kwargs)
    def home(self, *args, **kwargs): return ag.zcode_home(self, *args, **kwargs)
    def hook_log(self, *args, **kwargs): return ag.zcode_hook_log(self, *args, **kwargs)
    def prepare(self, *args, **kwargs): return ag.zcode_prepare(self, *args, **kwargs)
    def reads(self, *args, **kwargs): return ag.zcode_reads(self, *args, **kwargs)
    def binds(self, *args, **kwargs): return ag.zcode_binds(self, *args, **kwargs)
    def env(self, *args, **kwargs): return ag.zcode_env(self, *args, **kwargs)
    def command(self, *args, **kwargs): return ag.zcode_command(self, *args, **kwargs)
    def usage(self, *args, **kwargs): return ag.zcode_usage(self, *args, **kwargs)
    def stream(self, *args, **kwargs): return ag.zcode_stream(self, *args, **kwargs)


class Agy:
    """Agy 适配器薄壳：方法体在对应 agents_*.py 部件，调用经 ag.* 委派。"""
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
    caps = dict(NO_CAPS, oneshot=True, structured_output=True, resume=True, no_tools=True, text_stream=True, shell_qualifier=True)   # 带限定的 shell 靠钩子按命令前缀拦（两种传输都是）
    caps_acp = dict(caps, structured_output=False)   # ACP 没有结构化输出能力；stream-json 的能力表不动，老实例升级不改行为
    shell_rewrite = True   # 本机进程不进 bwrap：带读边界的 shell 命令由钩子改写进服务按同一份范围搭的 bwrap（P1b MR6）
    def __init__(self, *args, **kwargs): return ag.agy_init(self, *args, **kwargs)
    def transport(self, *args, **kwargs): return ag.agy_transport(self, *args, **kwargs)
    def bin(self, *args, **kwargs): return ag.agy_bin(self, *args, **kwargs)
    def tips(self, *args, **kwargs): return ag.agy_tips(self, *args, **kwargs)
    def ready(self, *args, **kwargs): return ag.agy_ready(self, *args, **kwargs)
    def probe_models(self, *args, **kwargs): return ag.agy_probe_models(self, *args, **kwargs)
    def hook_log(self, *args, **kwargs): return ag.agy_hook_log(self, *args, **kwargs)
    def _manifest(self, *args, **kwargs): return ag.agy__manifest(self, *args, **kwargs)
    def _files(self, *args, **kwargs): return ag.agy__files(self, *args, **kwargs)
    def _foreign(self, *args, **kwargs): return ag.agy__foreign(self, *args, **kwargs)
    def _write_ws(self, *args, **kwargs): return ag.agy__write_ws(self, *args, **kwargs)
    def prepare(self, *args, **kwargs): return ag.agy_prepare(self, *args, **kwargs)
    def reads(self, *args, **kwargs): return ag.agy_reads(self, *args, **kwargs)
    def binds(self, *args, **kwargs): return ag.agy_binds(self, *args, **kwargs)
    def model(self, *args, **kwargs): return ag.agy_model(self, *args, **kwargs)
    def env(self, *args, **kwargs): return ag.agy_env(self, *args, **kwargs)
    def prepared_env(self, *args, **kwargs): return ag.agy_prepared_env(self, *args, **kwargs)
    def command(self, *args, **kwargs): return ag.agy_command(self, *args, **kwargs)
    def _cmd(self, *args, **kwargs): return ag.agy__cmd(self, *args, **kwargs)
    def stdin(self, *args, **kwargs): return ag.agy_stdin(self, *args, **kwargs)
    def chat(self, *args, **kwargs): return ag.agy_chat(self, *args, **kwargs)
    def zero_chat(self, *args, **kwargs): return ag.agy_zero_chat(self, *args, **kwargs)
    def chat_env(self, *args, **kwargs): return ag.agy_chat_env(self, *args, **kwargs)
    def zero_env(self, *args, **kwargs): return ag.agy_zero_env(self, *args, **kwargs)
    def chat_stream(self, *args, **kwargs): return ag.agy_chat_stream(self, *args, **kwargs)
    def stream(self, *args, **kwargs): return ag.agy_stream(self, *args, **kwargs)
    def usage(self, *args, **kwargs): return ag.agy_usage(self, *args, **kwargs)


class Pi:
    """Pi 适配器薄壳：方法体在对应 agents_*.py 部件，调用经 ag.* 委派。"""
    name, label = "pi", "Pi"
    discover = False   # 没有官方的列模型命令：要写配置才可用
    login_cmd = None    # 用配置里 providers 的密钥，不用登录
    efforts = ("low", "medium", "high", "xhigh", "max")
    boxed = True
    fork = compact = budget = terminal = False
    caps = dict(NO_CAPS, oneshot=True, resume=True, text_stream=True, shell_qualifier=True)   # 带限定的 shell 靠扩展钩子按命令前缀拦
    def __init__(self, *args, **kwargs): return ag.pi_init(self, *args, **kwargs)
    def tips(self, *args, **kwargs): return ag.pi_tips(self, *args, **kwargs)
    def cli(self, *args, **kwargs): return ag.pi_cli(self, *args, **kwargs)
    def node(self, *args, **kwargs): return ag.pi_node(self, *args, **kwargs)
    def argv0(self, *args, **kwargs): return ag.pi_argv0(self, *args, **kwargs)
    def ready(self, *args, **kwargs): return ag.pi_ready(self, *args, **kwargs)
    def required_missing(self, *args, **kwargs): return ag.pi_required_missing(self, *args, **kwargs)
    def model(self, *args, **kwargs): return ag.pi_model(self, *args, **kwargs)
    def home(self, *args, **kwargs): return ag.pi_home(self, *args, **kwargs)
    def hook_log(self, *args, **kwargs): return ag.pi_hook_log(self, *args, **kwargs)
    def _agent_dir(self, *args, **kwargs): return ag.pi__agent_dir(self, *args, **kwargs)
    def reads(self, *args, **kwargs): return ag.pi_reads(self, *args, **kwargs)
    def binds(self, *args, **kwargs): return ag.pi_binds(self, *args, **kwargs)
    def _env(self, *args, **kwargs): return ag.pi__env(self, *args, **kwargs)
    def env(self, *args, **kwargs): return ag.pi_env(self, *args, **kwargs)
    def _cmd(self, *args, **kwargs): return ag.pi__cmd(self, *args, **kwargs)
    def launch_tools(self, *args, **kwargs): return ag.pi_cls_launch_tools(self, *args, **kwargs)
    def command(self, *args, **kwargs): return ag.pi_command(self, *args, **kwargs)
    def chat(self, *args, **kwargs): return ag.pi_chat(self, *args, **kwargs)
    def chat_env(self, *args, **kwargs): return ag.pi_chat_env(self, *args, **kwargs)
    def chat_stream(self, *args, **kwargs): return ag.pi_chat_stream(self, *args, **kwargs)
    def stream(self, *args, **kwargs): return ag.pi_stream(self, *args, **kwargs)
    def usage(self, *args, **kwargs): return ag.pi_usage(self, *args, **kwargs)


class Devin:
    """Devin 适配器薄壳：方法体在对应 agents_*.py 部件，调用经 ag.* 委派。"""
    name, label = "devin", "Devin"
    shell_rewrite = True   # 本机进程不进 bwrap：带读边界的 shell 命令由钩子改写进服务按同一份范围搭的 bwrap（P1b MR6）
    discover = True
    login_cmd = "devin auth login"   # devin auth status 不以 Logged in 开头时，它自己提示的就是这条
    billing = BILLING_PER_MODEL   # devin models list 里有 Free / $，按模型标价
    efforts = DEVIN_THOUGHTS
    boxed = True
    fork = compact = budget = terminal = False
    cont = True   # 不能分叉，但能 session/load 接着上一段会话（2026-12-05 真机已通）：成员的线接着用同一段，跟 agy 一样
    caps = dict(NO_CAPS, oneshot=True, resume=True, cloud_control=True, no_tools=True, text_stream=True, shell_qualifier=True)   # 带限定的 shell 靠钩子按命令前缀拦
    def __init__(self, *args, **kwargs): return ag.devin_init(self, *args, **kwargs)
    @staticmethod
    def foreign(*args, **kwargs): return ag.devin_foreign(*args, **kwargs)
    def tips(self, *args, **kwargs): return ag.devin_tips(self, *args, **kwargs)
    def bin(self, *args, **kwargs): return ag.devin_bin(self, *args, **kwargs)
    def ready(self, *args, **kwargs): return ag.devin_ready(self, *args, **kwargs)
    def probe_models(self, *args, **kwargs): return ag.devin_probe_models(self, *args, **kwargs)
    def model(self, *args, **kwargs): return ag.devin_model(self, *args, **kwargs)
    def hook_log(self, *args, **kwargs): return ag.devin_hook_log(self, *args, **kwargs)
    def cfg_dir(self, *args, **kwargs): return ag.devin_cfg_dir(self, *args, **kwargs)
    def err_log(self, *args, **kwargs): return ag.devin_err_log(self, *args, **kwargs)
    def reads(self, *args, **kwargs): return ag.devin_reads(self, *args, **kwargs)
    def binds(self, *args, **kwargs): return ag.devin_binds(self, *args, **kwargs)
    def _env(self, *args, **kwargs): return ag.devin__env(self, *args, **kwargs)
    def env(self, *args, **kwargs): return ag.devin_env(self, *args, **kwargs)
    def _cmd(self, *args, **kwargs): return ag.devin__cmd(self, *args, **kwargs)
    def command(self, *args, **kwargs): return ag.devin_command(self, *args, **kwargs)
    def chat(self, *args, **kwargs): return ag.devin_chat(self, *args, **kwargs)
    def zero_chat(self, *args, **kwargs): return ag.devin_zero_chat(self, *args, **kwargs)
    def chat_env(self, *args, **kwargs): return ag.devin_chat_env(self, *args, **kwargs)
    def zero_env(self, *args, **kwargs): return ag.devin_zero_env(self, *args, **kwargs)
    def chat_stream(self, *args, **kwargs): return ag.devin_chat_stream(self, *args, **kwargs)
    def stream(self, *args, **kwargs): return ag.devin_stream(self, *args, **kwargs)
    def usage(self, *args, **kwargs): return ag.devin_usage(self, *args, **kwargs)


AGENTS = {a.name: a for a in (Claude, ZCode, Agy, Pi, Devin)}


ALIAS = {"claude": "claude", "claude code": "claude", "zcode": "zcode", "glm": "zcode", "agy": "agy", "antigravity": "agy", "pi": "pi", "devin": "devin"}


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


def devin_acp(argv, stdin, stdout):
    """Devin ACP 本地客户端入口的薄壳：实现体在 agents_devin_acp.py。"""
    return ag.devin_acp_client(argv, stdin, stdout)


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
