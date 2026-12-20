#!/usr/bin/env python3
"""长任务：派活、审批状态、后台运行、进度事件。

Input:  同目录 config.json；bridge.py 调用本模块的函数；python3 tasks.py run <id>（后台单元的入口）；
        聊天会话用的命令行：send、act、do（标记块从标准输入交给 bridge，3.21）、inbox、res；attach 短名#N 是操作表里的命令，服务核过主人私聊会话的身份才解析出终端接手的命令（见 attach_text）
Output: state/tasks/<id>/ 下的 task.json（任务状态）、events.jsonl（要发回聊天的事件）、inbox.jsonl（追加指令）、
        stream.log（Claude 原始输出）；state/agents-seen.json（各智能体自报的实际模型）；任务工作树 <tasks.root>/<服务名>/<id>，分支 bot/<短名>-<N>-<月日>
        <id> 是内部句柄（目录名、单元名、FCB_TASK_ID）；对人一律显示“短名#N”：每个项目（仓库）各自从 1 编，见 ref()
Pos:    bridge.py 的任务层。bridge 管收消息、审批、往聊天里发；本文件管任务存储和后台运行。
        后台任务跑在独立的 systemd 用户单元里（macOS 用独立进程组），bridge 重启不影响任务，重启后接着看事件。
规则文件和换家（5.0）：开工前核对规则文件装不装得下，只经 rules_fit(agent, 开工时实际要用的那一份数据)；任务和成员的开工输入只从 task_rules_input 取，核对和开工读同一份；
        换不换家只问 may_switch_agent；派活、建任务、老定时任务（scheduler.py 的 fire）建任务前先问 launch_refusal。
        新加会换智能体或用某家开工的函数：先让它调这些入口（数据给开工时真用的那份，别一项项拼字段），再到入口登记表（tests/test_rules_layers.py 的 AGENT_ENTRIES）
        登记一行，结构测试不认没登记的。各条规矩的细节见 docs/guide.md 的 5.0 实现记录和各函数的说明。
        删任务的工作区只经 fsio 的安全入口：换人时沙箱里的独立 clone（仓库根）走 rmdir_tree_under，只删 TASK_ROOT 的下一级
        收件箱兜底（5.3.1）：任务取消或失败时，没取出的条目转给同一成员下一个任务；没有就新起一轮。选转移不退回：指令通常要接着办，
        退给发件方会再绕一圈，现场里主控本就是要取消旧排队任务并重开。换智能体接手不搬：任务和收件箱还是同一个，接手提示已要求逐条重取。
        范围文件（P1b MR3）：任务记录的 scope 要么是权限范围（TaskScope：成员的已批范围、默认成员的默认范围、任务自带或定时的范围），要么是只为搭沙箱的
        BoxSpec（记录带 box_scope，文件显式 box_only）。是不是权限范围、是不是默认范围只认任务记录上服务写下的标记：member_perm_scope、default_scope；
        成员任务开工时缺 TaskScope 的由 ensure_task_scope 补冻结；沙箱范围不交给钩子（run_env）。
        成员明确已退场、成员表读坏的成员任务失败关闭（scope_owner_gone）：不补范围、不建任务、不开工；成员表里没有记录的名字照原行为走，不新增拒绝
"""

import os, sys   # i18n 包装助手用

def _T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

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

def _load_actor():
    """同目录 actor.py（发起人认定和可见性的唯一入口，纯函数）。同 _load_wfpath：按真实文件身份共享，同一实例只执行一次。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "actor.py")
    st = os.stat(path)
    key = "yb_actor_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m

actor = _load_actor()

ROOT = os.path.dirname(os.path.abspath(__file__))

CFG_PATH = os.path.join(ROOT, "config.json")

with open(CFG_PATH) as f:
    CFG = json.load(f)

def config_section(cfg, key):
    """一个对象配置节：写 null（或写坏成非对象）按没写算，调用方继续用默认值。"""
    v = (cfg or {}).get(key)
    return v if isinstance(v, dict) else {}

X = os.path.expanduser

SLUG = CFG.get("service_name") or "fcb-" + os.path.basename(ROOT)

OWNER_NAME = CFG.get("owner_name", "主人")

T = dict({"enabled": True, "root": "~/work/.bot-tasks", "approval_hours": 24, "heartbeat_min": 30,
          # 资源：普通任务没明写预算时检查点一律 budget_default，主控可改，到了交回主控定（不是硬停）；订阅额度用得快先提醒主人，到 quota_pause 暂停
          "budget_default": 20, "quota_alert": {"five_hour": 0.85, "five_hour_pace": 1.5, "seven_day_pace": 1.1, "plan_usd": 30}, "quota_pause": 0.95,
          # 质量：多久没动静算卡住（进程还在吃 CPU 不算）、验证没过最多返工几次
          "stuck_min": 40, "verify_retries": 2, "verify_timeout_min": 20,
          # 等回复的任务最多挡同一件事的排队多久（分钟）：过了让排队的先跑，并提醒主控一次
          "wait_block_min": 60,
          # 事的负责人：同一件事上次用过多久以内（缓存还热）、上下文多大以内，新任务就分叉接着它的会话
          "sibling_warm_min": 55, "sibling_max_ctx": 150000,
          "compact": {"idle_min": 50, "min_ctx": 120000},
          # 结束任务的原始运行日志 gzip 保留天数；摘要永久留
          "stream_keep_days": 30,
          "cloud": {}},
         **config_section(CFG, "tasks"))

TASK_ROOT = os.path.join(X(T["root"]), SLUG)

STORE = os.path.join(ROOT, "state", "tasks")

WORKDIR = os.path.realpath(X(CFG.get("workdir", "~")))

RULES = os.path.join(ROOT, CFG.get("rules_file", "rules.md"))

SETTINGS = os.path.join(ROOT, "claude-settings.json")

GIT_HOOKS = os.path.join(ROOT, "hooks", "git")

ACTIVE = ("approved", "running", "waiting")

TASK_STATUSES = ("open", "closed", "pending", "approved", "running", "waiting", "done", "failed", "lost", "cancelled", "rejected", "expired")

ENDED = tuple(x for x in TASK_STATUSES if x not in ("open", "pending") + ACTIVE)   # 终态：closed、done、failed、lost、cancelled、rejected、expired

LABEL = {}

DEFAULT_CHANNEL = "feishu"   # 事件、origin、requester 没写渠道时的缺省：和桥上 channels.DEFAULT_CHANNEL 是同一个值，不看飞书开没开

HOME = None   # bridge 设：主人私聊作为回报去处的 origin（渠道、聊天、会话键）。没有来源聊天的话起的任务、读缺字段的来源都从它取；命令行进程里没有，按缺省渠道的私聊

_ORIGIN_TOLD = set()   # 哪件任务的来源缺字段已经记过决策（一个进程里每件只记一次）

def _mod(name):
    """按路径加载同目录的模块（测试里一个进程会加载好几个实例）。i18n 是无状态词表：同一个真实文件、同一文件状态只执行一次；键里再带上模块所在的真实目录，不同实例各一份。"""
    p = os.path.join(ROOT, name + ".py")
    if name in ("i18n", "tz", "fsio", "wfpath"):
        st = os.stat(p)
        key = "yb_" + name + "_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is not None: return m
        spec = importlib.util.spec_from_file_location(key, p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        return m
    spec = importlib.util.spec_from_file_location(f"{SLUG}_{name}_{id(CFG)}", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def _me(): return types.SimpleNamespace(**globals())   # 交给 delivery、scheduler、actions 的本模块

def _pkg(name):
    """按路径加载同目录的包（登记表一类的代码目录）。和 _mod 同理：测试里一个进程会加载好几个实例，各加载各的副本，模块名带实例标记、
    不占这个名字本身；包里的相对导入要先能在 sys.modules 里找到父包，所以先登记再执行。目录不在（老夹具只拷了代码文件）返回 None。"""
    path = os.path.join(ROOT, name, "__init__.py")
    if not os.path.exists(path): return None
    mod = f"{SLUG}_{name}_{id(CFG)}"
    sp = importlib.util.spec_from_file_location(mod, path, submodule_search_locations=[os.path.dirname(path)])
    m = importlib.util.module_from_spec(sp); sys.modules[mod] = m; sp.loader.exec_module(m); return m

_CHANNELS = []   # 渠道登记表的缓存：第一次用到才加载（_channels），结果留在这里

def _channels():
    """这个实例的渠道登记表（app/channels/），第一次用到才按路径加载并缓存。不在模块加载时取：登记表导不进来只影响要用它的地方，
    不连累整个模块起不来（假 IM 实例下服务要能起来报告问题、失败关闭，见 bridge._load_channels）。
    实例里没装返回 None；导入失败也返回 None，原因记一条决策（一个进程一条），两种结果都缓存：登记表修好之前这个进程里不再反复试。"""
    if not _CHANNELS:
        try: _CHANNELS.append(_pkg("channels"))
        except Exception as e:
            _CHANNELS.append(None)
            decide(tr("origin.registry.decide"), why=tr("origin.registry.why", error=str(e)))
    return _CHANNELS[0]

def _key_parts(key):
    """会话键 → (渠道名, 去掉渠道前缀后的分段)：来源会话键的渠道和前缀问登记表的能力表，命令行进程没绑服务也能取。
    登记表没装或导不进来时只认键自己的形状：p2p:、grp: 开头的是缺省渠道，别的词开头的原样当渠道名留下。
    这时认不出那个词指哪个渠道，就不猜：不按缺省渠道补成飞书（键里的词没登记，哪个渠道的对象都不认它，发不出去也不发错地方）。"""
    ch = _channels()
    if ch: return ch.key_parts(key)
    ps = key.split(":") if key else []
    name = DEFAULT_CHANNEL
    if ps and ps[0] not in ("p2p", "grp"): name, ps = ps[0], ps[1:]
    return name, ps

fsio, outbox, res, dl, agents, gate, ops, rules_size, i18n, skillhub, present, tz = _mod("fsio"), _mod("outbox"), _mod("resources"), _mod("delivery"), _mod("agents"), _mod("gate"), _mod("ops"), _mod("rules_size"), _mod("i18n"), _mod("skillhub"), _mod("present"), _mod("tz")

rules_size._exe = agents._exe   # 超限提示里“Claude 在不在”只认 PATH 的绝对项（rules_size 自己不查 PATH）

rules_size._I18N = i18n   # 渲染守则、算各节多大要的词表用上面已经加载好的这一份（rules_size._i18n），不再每调一次就重新执行一遍

LANG = i18n.language(CFG)

platforms = _pkg("platforms")   # 代码平台登记表：建合并请求、查合并状态走它（tasks_finish）；实例里没装就是 None，那时哪个 host 都算不支持

LABEL.update({k: present.status_word("task", k, LANG) for k in TASK_STATUSES})

def ended_label(status):
    """嵌进“已经……”句式里的任务状态词：状态标签本身的完成态前缀去掉，免得拼成“已已”。"""
    x, done = LABEL.get(status, status), i18n.tr(LANG, "status.perfective")
    return x[len(done):] if done and x.startswith(done) else x

def tr(key, **kw): return i18n.tr(LANG, key, **kw)

ops.agent_names = lambda agents=agents: tuple(agents.AGENTS)

ops.translate = tr

members = _mod("members")   # 成员、线、触发器、token 策略、产品说明（4.0）：函数第一个参数传 _me()

psecrets = _mod("psecrets")   # 项目密钥的单文件存储（#313）：读写、指纹、并项目/撤项目时的迁移、体检；函数第一个参数传 _me()

def agent_of(t): return agents.get(_me(), t)

def decide(kind, **kv):
    """决策日志：放行、等待、改投、去重、排队、定时任务的跳过和暂停。每行一个 JSON，/why 读它。"""
    os.makedirs(os.path.dirname(DECISIONS), exist_ok=True)
    fsio.append(DECISIONS, json.dumps(dict(ts=time.time(), kind=kind, **kv), ensure_ascii=False) + "\n")

# 机器人用的 Claude Code：updates.py 测过才换的独立版本排在 PATH 最前；自己不自动升级
os.environ["DISABLE_AUTOUPDATER"] = "1"

try:
    with open(os.path.join(ROOT, "state", "updates.json"), encoding="utf-8") as _f: _cb = json.load(_f).get("claude_bin") or ""
except (OSError, ValueError): _cb = ""

if _cb and os.path.exists(os.path.join(_cb, "claude")) and _cb not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _cb + os.pathsep + os.environ.get("PATH", "")

def shared_sections():
    """从实例守则里按 ## 标题抽出共享节，原样拼在一起；一节都没抽到就是空串。运行时抽，主人改了守则下一个会话就变。
    没配 rules.shared 时硬规矩的节按中英两版标题都认（rules_size.HARD_TITLES）：英文实例的守则是 en/ 模板渲染的，标题是英文。"""
    want = shared_titles()
    # 配的是默认那两节（模板里写的是中文标题，英文实例的 SHARED_DEFAULT 是英文，按两种写法比）就把硬规矩的节都带上
    if want == list(SHARED_DEFAULT) or want == list(rules_size.RULES_HARD_PROTOCOL_ALIASES["hard_titles"]): want = want + [x for x in rules_size.HARD_TITLES if x not in want]
    text = rules_text()
    secs, cur = {}, None
    for line in text.split("\n"):
        if line.startswith("## "): cur = line[3:].strip(); secs.setdefault(cur, [line])
        elif line.startswith("# ") and not line.startswith("## "): cur = None
        elif cur is not None: secs[cur].append(line)
    return "\n\n".join("\n".join(secs[w]).strip() for w in want if w in secs).strip()

# ---------- 存储 ----------
class LockBusy(Exception):
    """文件锁在短超时里没拿到。"""

class _Lock:
    def __init__(self, path, timeout=None): self.path, self.timeout = path, timeout
    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = fsio.opened(self.path)
        if self.timeout is None:
            fcntl.flock(self.f, fcntl.LOCK_EX); return self
        end = time.monotonic() + self.timeout
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB); return self
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN):
                    self.f.close(); raise
                left = end - time.monotonic()
                if left <= 0:
                    self.f.close(); raise LockBusy(self.path) from None
                time.sleep(min(0.01, left))
    def __exit__(self, *a): fcntl.flock(self.f, fcntl.LOCK_UN); self.f.close()

_DIRS = {}   # (STORE, 任务号) -> 任务目录。每轮巡检里 tdir 被调上万次（每件活的锁、事件、发件箱、日志都要拼路径），拼好的留着复用；STORE 被测试换掉时按新目录重拼

def tdir(tid):
    k = (STORE, tid)
    d = _DIRS.get(k)
    if d is None: d = _DIRS[k] = os.path.join(STORE, str(tid))
    return d

_STREAM_LINK_NOTED = set()   # 原文是软链的任务警告过一次就不再刷：巡检每拍都来

_STREAM_PENDING = {}   # 原文还没压完的任务号 → 重试状态（dict 当有序集用）：压缩半途被撞（写端还在、快照对不上、临时包被丢）下一拍接着压，不靠任务再变一次；重启后首轮全扫重建

_STREAM_CLEAN_POS = [0]   # 过期清理在索引终态任务里轮换到的编号（列表装着免 global 声明）；每拍只清一件，空闲代价恒定

_LOADED = {}   # task.json 路径 -> ((inode, 修改时间, 大小), 解析好的任务)。#119：一轮巡检、一次飞书同步要把全部任务读好几遍，每遍都解析几 MB 的 JSON

_LOAD_CHECK = os.environ.get("FCB_LOAD_CHECK") == "1"   # 测试用：缓存所有读过的，命中时核对缓存没被调用方原地改过

def load(tid):
    """读一个任务。文件没变就用上次解析好的，给一份浅拷贝：调用方改顶层字段不影响缓存；嵌套的字段一律经 update 整个换掉，不原地改。
    只缓存修改时间已过去 2 秒以上的文件（跟 git 判断索引一样）：同一时刻里连写两次、大小又碰巧一样，也不会把旧内容当新的。"""
    p = os.path.join(tdir(tid), "task.json")
    try: st = os.stat(p)
    except OSError: _LOADED.pop(p, None); return None
    key, hit = (st.st_ino, st.st_mtime_ns, st.st_size), _LOADED.get(p)
    if hit is not None and hit[0] == key and not _LOAD_CHECK: return dict(hit[1])   # 没变：最快的一条路（每轮巡检走的就是它）
    if hit and hit[0] == key:
        if _LOAD_CHECK and json.dumps(hit[1], sort_keys=True) != hit[2]:
            with open(os.environ.get("FCB_LOAD_CHECK_LOG") or os.devnull, "a") as f: f.write(p + "\n" + "".join(__import__("traceback").format_stack(limit=6)) + "\n")
            raise AssertionError(_T('{0} 的缓存被调用方原地改了', p))
        return dict(hit[1])
    try:
        with open(p) as f: t = json.load(f)
    except Exception: return None
    if not isinstance(t, dict): return t
    if _LOAD_CHECK or time.time() - st.st_mtime > 2: _LOADED[p] = (key, t, json.dumps(t, sort_keys=True) if _LOAD_CHECK else None)
    else: _LOADED.pop(p, None)
    return dict(t)

# 任务状态机：允许的转换只在这里。所有改状态的地方都经过 update，不在表里的转换直接报错，不会悄悄写进去。
TRANSITIONS = {
    "open":      {"closed"},                                            # 需求根：只由人显式关闭，服务不自动关
    "closed":    {"open"},                                            # 需求根：人显式重开
    "pending":   {"approved", "rejected", "expired", "cancelled"},     # 同事派的等主人批
    "approved":  {"running", "cancelled"},                             # 排队，有名额就开工
    "running":   {"waiting", "done", "failed", "lost", "cancelled", "approved"},   # 跑一轮的结果；approved 是额度不够、退回排队等恢复
    "waiting":   {"approved", "cancelled", "failed"},                  # 有人回答或加预算后再排队；等权限批准被拒/超时的带原因交回
    "done":      {"approved", "failed"},                                         # 追加要求
    "failed":    {"approved", "cancelled"},                            # 接着干，或不要了
    "lost":      {"approved", "cancelled"},                            # 进程没了，接着干，或不要了
    "cancelled": set(), "rejected": set(), "expired": {"approved", "rejected"},   # 4.1：权限请求超时自动拒绝的，主人还能补批；再点拒绝照普通拒绝收尾
}

class InvalidTransition(ValueError):
    pass

class StaleTurn(RuntimeError):
    """这个进程跑的是旧的一轮：服务已经开了新的一轮（#80）。旧轮的结果、事件一律不写。"""

FENCE = {}   # 本进程正在跑的任务轮：{任务号: 轮次}。只有后台单元（run）里有

def stale(tid, t=None):
    """本进程跑的轮已经不是这个任务现在的轮了。"""
    if tid not in FENCE: return False
    t = t if t is not None else (load(tid) or {})
    return t.get("turn") != FENCE[tid]

def _rehung(old, new, pair):
    """重做需求根时子树改挂：只许 root 从旧根换成新根，直接挂在旧根下的再把 parent 换成新根；层深和别的键一个不动。"""
    return bool(pair) and old.get("root") == pair[0] and new.get("root") == pair[1] and new.get("depth") == old.get("depth") \
        and set(new) == set(old) and (new.get("parent") == pair[1] if old.get("parent") == pair[0] else new.get("parent") == old.get("parent"))

def _update_now(tid, _force=False, _touch=True, _from=None, _rehang=None, **kv):
    """update 锁内部分：调用方已经拿着这个任务的锁。_rehang 是 (旧根号, 新根号)：只在重做根、把子树改挂到新根时放开“父边和根不能改”。"""
    t = load(tid) or {}
    old, new = t.get("status"), kv.get("status")
    if not _force and stale(tid, t): raise StaleTurn(_T('{0} 现在是第 {1} 轮，这个进程跑的是第 {2} 轮', ref(t), t.get('turn'), FENCE[tid]))
    if _from and old != _from: raise InvalidTransition(_T('{0} 已经是 {1}，不是 {2}', ref(t), old, _from))
    if new and new not in TASK_STATUSES: raise InvalidTransition(tr("tree.invalid.status", ref=ref(t), status=new))
    if not _force and new and old and new != old and new not in TRANSITIONS.get(old, set()):
        raise InvalidTransition(_T('{0} 的状态不能从 {1} 变成 {2}', ref(t), old, new))
    if not _force and t.get("kind") and kv.get("kind") and kv["kind"] != t.get("kind"):
        raise InvalidTransition(tr("tree.invalid.kind", ref=ref(t)))
    if not _force and t.get("tree") and kv.get("tree") and kv["tree"] != t.get("tree") and not _rehung(t.get("tree") or {}, kv["tree"], _rehang):
        raise InvalidTransition(tr("tree.invalid.tree", ref=ref(t)))
    if new in ENDED and t.get("held") and "held" not in kv:
        kv.update(held=False, held_from=None)
    t.update(kv)
    if new == "waiting" and old != "waiting": t.update(waiting_since=time.time(), wait_nudged=False, nudged=0)
    if _touch or not t.get("updated"): t["updated"] = time.time()
    fsio.write_json(os.path.join(tdir(tid), "task.json"), t, 1)
    _index_put(tid, t)
    _mark_dirty(tid)
    _snap_put(tid, t)
    return t

def update(tid, _force=False, _touch=True, _from=None, _rehang=None, **kv):
    """改任务字段。改 status 要符合 TRANSITIONS；_force 只给测试造场景用；_touch=False 不改 updated（迁移用）；_from 现在不是这个状态就不改、报错；
    _rehang 只给重做根改挂子树用（见 _rehung）。"""
    with _Lock(os.path.join(tdir(tid), ".lock")):
        out = _update_now(tid, _force=_force, _touch=_touch, _from=_from, _rehang=_rehang, **kv)
    if kv.get("status") in ("cancelled", "rejected"):
        try: members.retire_unstarted_temp(_me(), out)   # 没开工就被取消/拒绝的临时成员不再留名额；超时还能补批，不当场退
        except Exception: decide(tr("member.temp_retire_failed"), task=ref(out), member=out.get("member") or "")
    return out

def _effective_policy(t):
    """生效的模型策略：tasks.model_policy 没写、或有一处形状不对，整段用缺省；写了就盖在缺省上，没写的项还是缺省。模型别名先统一小写（_norm_policy）；下划线开头的键是注释，不带上。"""
    mp = t.get("model_policy")
    mp = {k: v for k, v in _norm_policy(mp).items() if not str(k).startswith("_")} if isinstance(mp, dict) else mp
    return {**MODEL_POLICY, **mp} if isinstance(mp, dict) and not _policy_problems({"tasks": {"model_policy": mp, "models": t.get("models")}}) else MODEL_POLICY

_SNAP = contextvars.ContextVar("tasks_round", default=None)   # 本线程正在跑的那一轮的任务快照：只有 task_loop、ftask_loop 的一轮里有

_SNAPS = {}   # 本进程正在跑的各轮快照 {id(快照): 快照}。update 写完一份任务记录就写进每一份：别的线程里正在跑的那一轮也当轮看得到

_IDX_LOCK = threading.RLock()   # 只守本进程内存里的任务索引；任务记录本身的并发写照旧走各任务目录的跨进程 _Lock

_IDX = None

# ---------- 缓存过期前压缩：只给大会话、只在还会接着用时做 ----------
# 缓存 1 小时过期。过期后续接，整段上下文按 2 倍价重写一遍；快过期时先压缩，之后续接只重写摘要。
# 压缩本身要读一遍上下文、写一份摘要，摘要还会丢细节，所以只给上下文大（默认 12 万以上）、而且大概率还会接着用的会话做：
# 等人回话的任务、还没到换新时间的聊天会话。每个闲置期最多压一次。
COMPACT_KEEP = (_T('/compact 保留：正在做的事和做到哪一步、已经定下的结论和决定、还没做完的事、涉及的文件路径、分支、任务编号和命令、对方提过的要求和偏好。'))

# ---------- 派活前的检查 ----------


# ---------- 后台运行 ----------


QUIET = {}   # (任务号, 轮) -> [(时间, CPU 纳秒)]

BOX_WHY = {}   # 任务号 -> 沙箱为什么没搭成

INST_KEEP = ("hooks", "roles", "actions", "texts", "config.json", "claude-settings.json", "yonty-bot.json", "docs-agent", "platforms")   # texts：tr.py 的英文词表，箱里起钩子要查

ACTING, ACT_LOCK, ACT_MAX = {}, threading.Lock(), 4   # 任务号 -> 正在后台跑的动作数；到上限就先不往后读，下一拍再来

_TEAM = []

# ---------- 云端执行：活儿在 Claude 官方云端的一次性例程里跑，不占本机；本机只查分支头（不花 token） ----------
CLOUD = T.get("cloud") or {}

CLOUD_MODELS = dict({"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}, **CLOUD.get("models", {}))

CLOUD_MARK = re.compile(r"(?m)^Cloud-Run: (done|stopped)(?: turn=(\d+) nonce=(\w+))?\s*$")

# ---------- 清理已合并任务的工作树和 bot/ 分支（tasks.py cleanup，#68）：服务按任务记录删，会话的 git 权限不放开 ----------


# ---------- 建草稿合并请求：发请求、起 gh 都由平台对象做（app/platforms，tasks_finish.create_mr）。这里留的是迁移前的两个旧名字：
# 凭据路径还给 grants 当凭据目录；平台对象没读到新键 platforms.codeup.* 时沿用它俩。凭据只在本进程里读，不打印；只建草稿，不合并 ----------
CODEUP_TOKEN = T.get("codeup_token", "~/.config/codeup/token")

CODEUP_API = "https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations"

ON_LAUNCH = None   # bridge 设：popen 起任务时登记 runner 的进程号

MEMBER_CMD = None   # bridge 设：成员的任务办 MEMBER_OPS 里的命令（5.0）：(任务的发送方, 操作, 请求) -> {"ok"|"err"}

FOLLOW_PUT = None   # bridge 设：根下再起一轮时把主人原话写进新节点收件箱：(任务号, 谁, 是不是主人, 原话, 幂等键, 来源, 预算回执)。写口是 bridge_commands.task_follow_put 已登记的那一处

# ---------- 拆出去的模块（#86）：只放代码，经 tk 现取本模块的全局名字；搬走的名字在这里绑回本模块，别处照旧用 tasks.名字 ----------
class _Owner:
    """拆出去的模块经它读写本模块的全局名字。测试和热替换改的是本模块的名字，拆出去的代码每次现取，看到的是同一份。"""
    def __init__(self, g): object.__setattr__(self, "_g", g)
    def __getattr__(self, k):
        try: return self._g[k]
        except KeyError: raise AttributeError(k) from None
    def __setattr__(self, k, v): self._g[k] = v


def _part(name):
    """加载同级部件：优先经 agent_hook 注入的编译缓存读字节码；没有回调时按路径加载。"""
    p = os.path.join(ROOT, name + ".py")
    loader = globals().get("_YB_LOAD_CODE") or getattr(sys, "_yb_load_code", None)
    if callable(loader):
        m = types.ModuleType(f"{name}_" + uuid.uuid4().hex[:8]); m.__file__ = p; m.tk = _Owner(globals())
        exec(loader(p), m.__dict__); return m
    sp = importlib.util.spec_from_file_location(f"{name}_" + uuid.uuid4().hex[:8], p)
    m = importlib.util.module_from_spec(sp); m.tk = _Owner(globals()); sp.loader.exec_module(m); return m


def _bind(m):
    for n in m.__all__: globals()[n] = getattr(m, n)

_bind(_part("tasks_quota"))
_bind(_part("tasks_team"))
_bind(_part("tasks_run"))
_bind(_part("tasks_box"))
_bind(_part("tasks_finish"))
_bind(_part("tasks_diag"))
_bind(_part("tasks_cloud"))
_bind(_part("tasks_env"))
_bind(_part("tasks_mcp"))
_bind(_part("tasks_stream"))
_bind(_part("tasks_lifecycle"))
_bind(_part("tasks_tree_core"))
_bind(_part("tasks_tree_needs"))
_bind(_part("tasks_tree_ops"))
_bind(_part("tasks_index"))
_bind(_part("tasks_cost"))
_bind(_part("tasks_team_ops"))
_bind(_part("tasks_sandbox"))
_bind(_part("tasks_cli"))

MP = _effective_policy(T)   # 生效的模型策略；TIERS、AUTO_ROLES 是它的两个视图（部件绑回后再算）
TIERS, AUTO_ROLES = tuple(MP["tiers"]), tuple(MP["auto_roles"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        run(int(sys.argv[2]))
    elif len(sys.argv) >= 2 and sys.argv[1] == "mr":
        if not svc_turn("mr", sys.argv[2:]): print(create_mr(sys.argv[2:]))
    elif len(sys.argv) >= 2 and (sys.argv[1] in ("inbox", "res", "act", "do", "help", "docs", "upgrade") or sys.argv[1] in ops.OPS):
        cli(sys.argv[1], sys.argv[2:])
    else:
        sys.exit(_T('用法：python3 tasks.py run <id>（由 bridge 启动）；python3 tasks.py mr --title T [--body-file F] [--target 分支]；python3 tasks.py diag [短名#N]；python3 tasks.py upgrade（本机属主升级实例）'))
