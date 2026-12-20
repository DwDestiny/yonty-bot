"""成员、线、触发器、token 策略和产品说明（4.0）。

成员：有名字的智能体身份。记它用哪个 Agent（Claude Code、agy、Pi、Devin、ZCode）、模型、思考档、负责哪条线、上级是谁、权限、会话方式、token 设置。
线：一个负责人从头做到尾的一条工作。版本线有结束的一天，常驻线没有。线就是原来那件“事”的档案，多记几个字段（kind、member、open）。
触发器：定时任务、外部事件，挂在成员身上；来了按成员的身份、权限跑一次，会话接着或新开。
权限：默认只到成员自己的项目（仓库）。超出项目的（读别处、MCP、设备、动作）要主人批；已获批的成员把同等或更小的权限给下级不用再批。动作和设备由服务每次调用现读当前已批范围；读、MCP、工具在任务启动时固定。
范围文件（TaskScope，P1b MR3）：新写的带 v2 头，caps 是工具能力（原子能力，词表在 permcaps.py），tools 只留作旧读者的对照；
默认成员的那份是默认范围（profile:"default"、caps:"*"，不带读边界）。升级前冻结的旧文件不重写，读的时候把旧工具名严格翻译成能力（scope_caps）
成员退场（retire、临时成员自动退场）时它名下的范围文件当场作废（revoke_scopes）：底稿和各任务目录里的冻结快照都清空工具、能力、MCP、读边界，钩子读到什么都不放；
已退场的成员也不再按档案发新范围：触发器开工（fire）、评审起轮（review.start）都先看它在不在岗

Input:  tasks 模块（tk，函数第一个参数）：配置 T、状态目录、任务和档案的函数；state/members.json；state/member-mail.json（成员的留言箱，12.10）；docs/agent/*.md
Output: 成员档案的读写，成员的留言箱，线的开收，权限审批，触发器，按 Agent 的 token 策略，tasks.py docs 的文字；项目主负责人（state/projects.json）、临时成员、5.0 迁移；member、line、trigger、project 命令的执行
Pos:    tasks.py、bridge.py 用 _mod("members") 加载。只新增文件和新键，不改原来档案的文件名和定时记录；5.0 迁移改了成员的上级（旧版本读到“主人”当找不到上级，只是不再下放权限），前先备份到 state/backup-5.0/（入口 migrate5）。设计见 docs/members.md
        规则文件的核对：fire 建任务前先核，装不下回 FireRefusal（带说给主人听的那句，记“触发器没开工”用 fire_refused）；
        建成员、改成员、给成员定模型按改完以后的那份档案核对（rules_input），装不下或算不出就整条拒绝；
        成员的名字（#134）：成员表的键是永久的内部标识，别的状态都记键；名字是记录里的 display 字段，改名只改它。按键取、按名字找、给人看的名字都在名字入口部件（members_names_store.py、members_names_lookup.py）里
        本文件是门面：保留顶层公共常量/基础入口与 _Owner/_part/_bind；实现拆在 10 个 members_*.py 部件，按 __all__ 绑回，别处照旧用 members.名字
"""

import os, sys   # i18n 包装助手用

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import contextlib, copy, difflib, hashlib, importlib.util, json, logging, os, re, time, types, unicodedata, uuid

log = logging.getLogger("bridge")

def _load_i18n():
    """同目录 i18n.py。词表按自己所在目录认实例（读 config.json）：同一个真实文件（设备号+inode）、同一文件状态、在同一个真实目录下，在进程里只执行一次；不同实例各一份；实例换语言仍由调用方逐 key 现取。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
    st = os.stat(path)
    key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m

i18n = _load_i18n()   # 只取协议词表；给人看的文案照旧走 T

VENDOR = {"agy": "Google", "pi": T('Pi 配的模型厂商'), "devin": "Cognition", "zcode": T('智谱')}   # 这些 Agent 读到的内容会发给各自的厂商

KINDS = ("版本", "常驻")   # 存盘值是中文系统词；用户输入两种语言都认，进校验前先归一（canon_line_kind）

SESSIONS = ("接着", "新开")   # 存盘值是中文系统词；输入两种语言都认，用前 canon_session 归一

def canon_input(tk, ns, value):
    """用户输入的协议词归一成存盘的中文系统词：中英文写法都认；认不出返回 None，调用方照旧报错。"""
    ident = tk.i18n.canon(ns, (value or "").strip())
    return tk.i18n.label(ns, ident, "zh") if ident else None

def kind_disp(tk, kind):
    """线的类型给人看的写法：存盘是中文系统词（版本、常驻），显示按实例语言查协议词表 line_kind（以前英文实例的建成员回执是
    “Now owns the 常驻 line”）；表里没有的原样。"""
    ident = tk.i18n.canon("line_kind", (kind or "").strip())
    return tk.i18n.label("line_kind", ident, tk.LANG) if ident else (kind or "")

GOAL_TODO = "（待补）"   # 机器值固定中文：成员 goal 缺省写它、todo_goal 按它认，不随语言变；给人看时才译（T('（待补）')）

GOAL_TODO_EN = "(to be filled in)"   # 修复前英文实例存过的写法：认的时候一并算待补

TEMPLATES = {
    "探查": {"role": "排查", "model": "haiku", "effort": "low", "tools": ["Read", "Grep", "Glob"], "session": "新开",
             "about": T('找文件、读代码、回答“在哪”。只读，小而快。')},
    "执行": {"role": "开发", "model": "", "effort": "", "tools": ["Read", "Grep", "Glob", "Edit", "Write", "Bash"], "session": "接着",
             "about": T('一条线从头做到尾，改自己的工作树。主力档，服务按活定模型。')},
    "评审": {"role": "评审", "model": "opus", "effort": "high", "tools": ["Read", "Grep", "Glob", "Bash"], "session": "新开",
             "about": T('按验收标准查，不看负责人的上下文。只读，能跑检查。')},
    "调研": {"role": T('产品'), "model": "sonnet", "effort": "medium", "tools": ["Read", "Grep", "Glob", "Write", "WebSearch", "WebFetch"], "session": "接着",
             "about": T('查外部资料，交结论和来源。只新增文件。')},
    "协调": {"role": "项目经理", "model": "", "effort": "", "tools": [], "session": "接着",
             "about": T('项目经理：开线、派成员、挂触发器、验收。不改文件。')},
}

TOKEN = {
    "claude": {"warm_min": 55, "max_ctx": 150000, "cold_ctx": 60000, "compact_window": 400000, "cache_ttl": "1h", "warm_compact": True},
    "agy": {},   # 没有 warm_min、max_ctx：不按缓存凉没凉、上下文多大断开，一直接着同一段对话
    "pi": {}, "devin": {}, "zcode": {},
}

TOKEN_KEYS = {"warm_min": int, "max_ctx": int, "cold_ctx": int, "compact_window": int, "cache_ttl": str, "warm_compact": bool}

NAME = re.compile(r"[^\s#/\\:：,，、;；'\"]{1,20}")

FIRE_TITLE_MAX = 80

def agent_names(tk): return T('、').join(tk.agents.AGENTS)

def _load_wfpath():
    """同目录 wfpath.py。安全路径助手无实例状态：按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享，同一实例只执行一次。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wfpath.py")
    st = os.stat(path)
    key = "yb_wfpath_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m

wfpath = _load_wfpath()

def _load_tz():
    """同目录 tz.py。时区模块按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tz.py"))
    key = "yb_tz_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tz.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tz.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m

tzone = _load_tz()

_TEAM = {}   # 实例根 -> team 模块。team.py 的 state 按它自己 __file__ 的目录算：必须按实例根的路径装（不 realpath），realpath 会解到发布目录、读写错的 team3.json

def _team(tk):
    """team 模块按实例根加载（和 bridge _mod 一个路径语义）：实例根没有 team.py（命令行在仓库模板目录跑）是布局事实，返回 None；
    文件在却坏了不兜，让错误抛出来。模块级缓存按根记，一个进程几个实例各用各的。"""
    root = os.path.abspath(str(tk.ROOT))
    if root not in _TEAM:
        p = os.path.join(root, "team.py")
        if not os.path.exists(p): _TEAM[root] = None
        else:
            spec = importlib.util.spec_from_file_location("team_members_" + root, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _TEAM[root] = m
    return _TEAM[root]

REF_FIELDS = ("to", "dest", "recipient", "subject", "member", "parent", "scope_member", "to_member", "lead")   # 存成员引用的字段（lead 是 projects.json 里项目的主负责人）：静态棘轮和写盘前的核对共用这一张表，新加的成员引用字段登记在这里

STATE_FIELDS = {"*": REF_FIELDS, "keyed.json": ()}   # 文件 → 成员引用字段表（键是状态文件名；“*”是没单独列的文件）。keyed.json 里没有成员引用

KEYED_BY_MEMBER = ("perms.json", "member-mail.json")   # 以成员为键的字典：权限规则的主体（rules）、成员的留言箱（顶层）

CLEAR_WORDS_PROTOCOL_ALIASES = ("", "无", "默认", "none", "default")   # 英文写法是输入别名：命中就是清除，不写进存盘

AUDIT_PERM_APPROVAL = T('成员权限审批')   # 决策日志类别：批、不批、收回成员的项目外权限都是这一类

OLD_PARENTS = ("主控", "项目经理", "")   # 4.x 的上级写法：读到按项目主负责人算

OWNER_PARENT = "主人"

MEMBER_THING_PREFIX = T('成员-')

TEMP_NAME_PREFIX = T('临时-')   # 临时成员的名字前缀：英文实例是 temp-

TEMP_INTRO_MARK = '临时成员，只做一件事：'

TEMP_ABOUT_PREFIX = '临时成员：'

MAIN_FIELDS = (("intro", 200), ("goal", 300), ("persona", 500), ("title", 20))

_PCACHE = {}   # projects.json 路径 -> (文件状态键, 内容, 显式归属表, 别名表, 冲突行, 负责人对账表)。写盘经 fsio 原子写，mtime 一定变，缓存自然失效

MAX_DEPTH, MAX_SUBS, MAX_TOTAL = 5, 8, 40   # config tasks.members.max_depth、max_subs、max_total 可改

APPROVED_PERM_KINDS = ("read", "mcp", "devices", "actions")

LIVE_SCOPE_KEYS = ("actions", "devices")

FIXED_SCOPE_KEYS = ("read", "mcp", "tools")

SCOPE_LIST_KEYS = FIXED_SCOPE_KEYS + LIVE_SCOPE_KEYS + ("live",)

SCOPE_STR_KEYS = ("member", "repo", "schedule", "to", "scope_kind", "scope_member")

_I18N = []   # [(设备号, i18n.py 的 inode、修改时间、大小, 模块所在的真实目录), 按路径加载的那一份]。落盘核对（fsio.check_state）每回都要翻译文案：原来每回重新加载、重新校验整份 i18n.py，文件没变就用上次那一份

_I18N_WARNED = set()   # 已经记过日志的坏文件键：回退期间不每写一次状态刷一遍；文件好过来（缓存键命中或新模块装上）后清掉，下次再坏再记

def _i18n_fallback(p, key, why):
    """这次加载不成时上次加载好的那一份；回退本身记一条日志，坏文件一直不好也不刷屏。没有可回退的返回 None。"""
    if len(_I18N) <= 1: return None
    mark = (p, key, why)
    if mark not in _I18N_WARNED:
        log.warning("members i18n catalog unavailable, using last loaded copy: %s: %s", p, why)
        _I18N_WARNED.add(mark)
    return _I18N[1]

def _i18n_mod(p):
    """同目录的 i18n.py，按文件状态留着复用（换了版本、改了文件就重新加载）。
    文件 stat 不到、读到一半或读出来缺 tr/language（升级换发布目录、共享代码目录换版本、旧发布目录被清的窗口）：回退到上次加载好的那一份，
    写状态不能因为文案文件暂时的空窗崩掉；一次都还没加载过才照原样抛。"""
    try:
        st = os.stat(p); key = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))   # 真实文件身份 + 文件状态 + 模块所在的真实目录：别的实例的文件删掉后 inode 会被新文件接着用，只认前四项会把两个实例当成同一份
    except OSError as e:
        cached = _i18n_fallback(p, None, f"{type(e).__name__}: {e}")
        if cached is not None: return cached
        raise
    if _I18N and _I18N[0] == key:
        _I18N_WARNED.clear()
        return _I18N[1]
    name = "yb_i18n_file:{}:{}:{}:{}:{}".format(*key)
    m = sys.modules.get(name)   # 别的模块（tasks、tz、agents…）按同一个键加载过的那一份
    if m is None:
        spec = importlib.util.spec_from_file_location(name, p)
        try:
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        except (OSError, SyntaxError, ValueError) as e:
            cached = _i18n_fallback(p, key, f"{type(e).__name__}: {e}")
            if cached is not None: return cached
            raise
        if not callable(getattr(m, "tr", None)) or not callable(getattr(m, "language", None)):
            cached = _i18n_fallback(p, key, "module has no callable tr/language")
            if cached is not None: return cached
            raise ValueError(f"{p}: i18n module has no callable tr/language")
        sys.modules[name] = m
    _I18N_WARNED.clear()
    _I18N[:] = [key, m]
    return _I18N[1]

def _i18n_tr(tk, key, **kw):
    """effective_scope 也给设备钩子这种独立进程用：没有 tasks 注入的 tr 时，按同目录的 i18n.py 现取（按文件状态缓存，见 _i18n_mod）。"""
    fn = getattr(tk, "tr", None)
    if callable(fn): return fn(key, **kw)
    m = _i18n_mod(os.path.join(os.path.dirname(os.path.realpath(__file__)), "i18n.py"))
    try: lang = m.language()
    except Exception: lang = "zh"
    return m.tr(lang, key, **kw)

SCOPE_VERSION = 2            # 范围文件写 v2 头（下面四个键）时的版本；升级前冻结的旧文件没有这些键，只按旧 tools 读

SCOPE_V2_KEYS = ("scope_version", "caps_catalog", "profile", "caps", "freeze_id")

SCOPE_PROFILES = ("default", "scoped")

_PC = None

def _pc():
    """能力词表（permcaps.py，和本模块同在实例根目录）：按文件路径加载。effective_scope 也给设备钩子这种独立进程用，不靠 sys.path；每次判定都重新执行太贵，加载过一次放着。"""
    global _PC
    if _PC is None:
        import importlib.util
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "permcaps.py")
        st = os.stat(p)
        key = "yb_permcaps_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _PC = m
    return _PC

CLOUD_KEYS = ("cloud", "cloud-platform", "cloud-version", "cloud-repos", "cloud-gpu")

SLUG = re.compile(r"[\w.-]+/[\w.-]+")

WIDEN_KINDS = FIXED_SCOPE_KEYS + LIVE_SCOPE_KEYS

CHAT_REUSE_S = 30 * 60   # 同一成员 30 分钟内的对话任务接着用，不为每句话新起一个任务

MAIL_KEEP = 100          # 一个成员最多留这么多条（先丢最老的已读的，再丢最老的未读的）

MAIL_READ_DAYS = 14      # 已读的留这么久，再老的清掉

TEMP_GRACE_S, TEMP_KEEP_S = 600, 30 * 86400

MASTER_ONLY = ("主控", "SkillHub")   # 只给主控读的主题：成员和任务的 skill 清单里不列（tasks.skill_list），tasks.py docs 照常能读

BACKUP5 = "backup-5.0"


# ---------- 拆出去的模块：只放代码，经 mb 现取本模块的全局名字；搬走的名字在这里绑回本模块，别处照旧用 members.名字 ----------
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
        m = types.ModuleType(f"{name}_" + uuid.uuid4().hex[:8]); m.__file__ = p; m.mb = _Owner(globals())
        exec(loader(p), m.__dict__); return m
    sp = importlib.util.spec_from_file_location(f"{name}_" + uuid.uuid4().hex[:8], p)
    m = importlib.util.module_from_spec(sp); m.mb = _Owner(globals()); sp.loader.exec_module(m); return m


def _bind(m):
    for n in m.__all__: globals()[n] = getattr(m, n)

_bind(_part("members_names_store"))
_lookup_part = _part("members_names_lookup")
_bind(_lookup_part)
for _const in ("DISPLAY", "CLASH", "NAME_MAX", "PLACEHOLDER", "RESERVED", "UPWARD", "MEMBER_REF"):
    globals()[_const] = getattr(_lookup_part, _const)
_bind(_part("members_projects"))
_bind(_part("members_perms"))
_bind(_part("members_widen"))
_bind(_part("members_add"))
_bind(_part("members_set"))
_bind(_part("members_profile"))
_bind(_part("members_mailbox"))
_bind(_part("members_cli"))
