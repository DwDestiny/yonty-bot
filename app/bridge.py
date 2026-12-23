#!/usr/bin/env python3
"""IM 机器人桥接：飞书 / 企业微信消息 -> 本机 Claude Code 会话 -> 原渠道回复。

Input:  同目录 config.json；飞书：lark-cli event consume im.message.receive_v1 --as bot 的 NDJSON 事件流；
        企微：wecom_gateway.mjs（官方 SDK 长连接）的 NDJSON 事件流
Output: 用机器人身份回复原消息；会话映射 state/sessions.json；这一轮用办事命令（tasks.py handoff/instruct/task…）和 tasks.py do 交来的记录、标记块 state/turn_marks/；日志 logs/bridge.log
Pos:    实例目录里唯一的服务进程，由 systemd 用户服务或 launchd 常驻
结构:   每个渠道一个收消息线程（渠道声明、channels.start 统一起，各自断线重连，互不影响）-> dispatch（统一的事件格式）-> 按会话排队 -> run_claude
        -> 按 ev["channel"] 调对应渠道的回复函数。所有渠道共用同一套 Claude 参数、守则和开场白，缓存前缀跨渠道共享；
        渠道差异只出现在每条消息开头的消息头里。
功能:   私聊全收；群里只收 @ 机器人的；旁听白名单群（飞书，主人在群里发 “@机器人 /listen on|off” 开关）不 @ 也读，由 Claude 决定插不插话
用法:   python3 bridge.py                 # 常驻服务
        python3 bridge.py --cache-check 3 # 用服务同款参数开 3 个新会话，检查缓存是否跨会话命中
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import contextlib, hashlib, json, os, random, re, shlex, shutil, subprocess, sys, threading, time, uuid, queue, logging, signal, socket, struct, secrets
import importlib.machinery, importlib.util
# 长任务层（同目录 tasks.py），同时提供聊天和任务共用的 Claude 参数、钩子环境。按文件路径加载，不走 sys.path 缓存
_spec = importlib.util.spec_from_file_location("fcb_tasks_" + uuid.uuid4().hex[:8],
                                               os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasks.py"))
tasks = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(tasks)

_SLASH_REGISTRY = tasks._mod("slash_registry")
def slash_default(cid):
    """命令登记表里的默认 slash 写法；运行期可配的旁听命令仍在用实例配置值。"""
    return _SLASH_REGISTRY.token(_SLASH_REGISTRY.COMMAND_REGISTRY[cid])

ROOT = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(ROOT, "config.json")
with open(CFG_PATH) as f:
    CFG = json.load(f)
def config_problem_lines():
    """磁盘上当前 config.json 的护栏配置错误，一条一行（带改法）。/status、待办和启动体检共用；热改坏了也报，不看内存里的旧配置。"""
    wf = tasks._mod("wfpath")
    try:
        with open(CFG_PATH, encoding="utf-8") as f: cur = json.load(f)
    except Exception as e:
        return [wf.config_read_line(e, wf.cfg_lang(CFG))]
    return wf.regex_problem_lines(cur) + tasks.policy_problem_lines(cur, wf.cfg_lang(CFG)) + tasks.settings_problem_lines()


def config_problem_lines_or_error():
    """配置体检自己出错也不许变成启动 traceback 或 /status 里悄悄没有这一项：记日志，同时把“检查没跑成”摆到主人眼前。"""
    try: return config_problem_lines()
    except Exception:
        log.exception("config problem check failed")
        return [tasks.tr("configproblems.check_error")]
def install_problem_lines():
    """实例里还留着上次被打断的换入日志（服务启动前的回滚没还原干净）：一条一行，说清哪些文件可能是新旧混的、怎么办。
    /status 和启动后给主人的第一条消息共用；只读，不回滚。"""
    return tasks._mod("setupjournal").leftover_lines(ROOT, tasks.tr)


def install_problem_lines_or_error():
    """这一项自己出错也不许变成启动 traceback 或 /status 里悄悄没有：记日志，同时把“检查没跑成”摆到主人眼前。"""
    try: return install_problem_lines()
    except Exception:
        log.exception("install journal check failed")
        return [tasks.tr("setupjournal.check_error")]
X = os.path.expanduser
NAME = CFG.get("name", T('AI 助手'))
CHANNELS = tasks.config_section(CFG, "channels")
FEISHU_ON = tasks.config_section(CHANNELS, "feishu").get("enabled", True)
CARD_READY = {"at": 0}   # 4.1：卡片回调的接收进程起来了才发卡片，不然发文字（按了没人收）
MENU_READY = {"at": 0}   # 5.0：菜单事件（application.bot.menu_v6）的接收进程；独立于 CARD_READY，一个退出不清另一个
MENU_OFF = {"at": 0}     # 5.3.1：菜单事件没在开发者后台订阅，接收进程不再重连（记下的时间；0 是没停）；配置只在启动时读，服务重启才清
MENU_SEEN = []           # 5.0：处理过的菜单事件号（去重，留最近 200 个）
WECOM = dict({"enabled": False, "owner_userid": "", "credentials": "wecom-cli"}, **tasks.config_section(CHANNELS, "wecom"))
FAKE_ON = bool((CHANNELS.get("fake") or {}).get("enabled"))   # 开了假 IM 的实例就是测试实例：不收发真 IM
OWNER_OPEN_ID = CFG.get("owner_open_id", "")
OWNER_NAME = CFG.get("owner_name", "主人")
BOT_OPEN_ID = CFG.get("bot_open_id", "")
WORKDIR = X(CFG.get("workdir", "~"))          # 不要放在实例目录里，免得加载实例的 CLAUDE.md
ADD_DIRS = [X(d) for d in CFG.get("add_dirs", [])]
PERMISSION_MODE = CFG.get("permission_mode", "auto")
P2P_IDLE = CFG.get("p2p_idle_hours", 6) * 3600
GROUP_IDLE = CFG.get("group_idle_hours", 2) * 3600   # 群里（不在话题中）闲置多久开新会话
MAX_PARALLEL = CFG.get("max_parallel", 3)
CLAUDE_TIMEOUT = CFG.get("claude_timeout_min", 40) * 60
CHAT_COMMAND_TIMEOUT = CFG.get("chat_command_timeout_min", 5) * 60
CTX = dict({"enabled": True, "max": 20, "topic_max": 50, "group_window_h": 2, "p2p_window_h": 24,
            "max_chars": 400, "read_as": "user", "log_chars": 4000, "log_keep": 60}, **tasks.config_section(CFG, "context"))   # log_chars、log_keep：会话记事（服务给主控看过的消息原文）每条留多少字、留几条
CHATLOG_MAX = 50   # 任务里 tasks.py chatlog 一次最多读几条
SOURCE_MAX = 40   # 转交时记到需求根上的来由最多几条
PRIME_ON = CFG.get("prime", True)
EMOJI = CFG.get("processing_emoji", "OnIt")
DELIVERED_EMOJI = CFG.get("delivered_emoji", "DONE")   # 直达送到了：给人那条消息加这个表情回应（5.0 规格 13.1）
NEW_CMDS = set(CFG.get("new_session_commands", [slash_default("new")]))
RULES = os.path.join(ROOT, CFG.get("rules_file", "rules.md"))
SETTINGS = os.path.join(ROOT, "claude-settings.json")
STATE, LOGS = os.path.join(ROOT, "state"), os.path.join(ROOT, "logs")
MAX_REPLY_CHARS = 18000           # 飞书
WECOM_MAX_BYTES = 20000           # 企微 Markdown 上限 20480 字节（UTF-8），中文一个字 3 字节
MEDIA_DIR = os.path.join(ROOT, "inbox")   # 企微图片、文件落盘处（下载地址 5 分钟失效），3 天后删
CHANNEL_LABEL = {"feishu": T('飞书'), "wecom": T('企微'), "app": "App"}   # 内置 app 客户端：名字中英文统一写 App，不进翻译表（免得裸中文）
STALE_SECONDS = 10 * 60           # 重启时补投的旧消息不处理
EVENT_RECORDING = dict({"enabled": False}, **tasks.config_section(CFG, "event_recording"))
AMB = dict({"enabled": True, "poll_seconds": 40, "quiet_seconds": 25, "max_wait_seconds": 180, "max_batch": 30,
            "cooldown_min": 10, "rotate_turns": 40, "command": "/listen"}, **tasks.config_section(CFG, "ambient"))
AMBIENT_FILE = os.path.join(ROOT, "ambient.json")   # 旁听白名单：主人在群里用命令开关，默认空
AMB_SILENT = "[不回]"
AMB_SCHEMA = json.dumps({"type": "object", "properties": {"speak": {"type": "boolean", "description": T('插不插话')},   # 旁听的结果按结构交（3.27），不从文字里认
                                                          "reply_to": {"type": "string", "description": T('要接的那条消息 ID')},
                                                          "text": {"type": "string", "description": T('插话的内容')}}, "required": ["speak"]}, ensure_ascii=False)
PRIME = T('[会话开始] 这是{0}新会话的固定开场，不用做任何事，只回复“好”。', NAME)   # 改动会让缓存重写一次

os.makedirs(STATE, exist_ok=True); os.makedirs(LOGS, exist_ok=True)
logging.basicConfig(filename=os.path.join(LOGS, "bridge.log"), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bridge")
try:   # 升级到按项目编号：旧任务第一次启动时编号，幂等（编过的跳过）
    _migrated = tasks.migrate()
    if _migrated: log.info("task numbering: migrated %s old tasks to per-project numbers", _migrated)
except Exception: log.exception("task numbering migration failed")
if CFG.get("mcp_servers") is not None:
    log.warning("config mcp_servers is no longer used (1.3.0): MCP follows the user config; see docs/config.md")
lock = threading.Lock()
SESS_FILE, SEEN_FILE = os.path.join(STATE, "sessions.json"), os.path.join(STATE, "seen.json")

def load(path, default):
    try:
        with open(path) as f: return json.load(f)
    except Exception: return default

def save(path, obj):
    tasks.fsio.write_json(path, obj, 1)


_REPLAY = []

def event_recording_enabled():
    """事件形状录制是隐私开关：只认 JSON 布尔 true；字符串、数字这类“看着像”的值一律当关。"""
    return EVENT_RECORDING.get("enabled") is True


def event_recording_status():
    """/status 用的录制状态：优先看入口正在用的那份 replay 模块，内存里的写失败/运行失败标记才不会在另载一份模块后丢掉。"""
    replay = _REPLAY[0] if _REPLAY else tasks._mod("replay")
    return {"write_error": replay.recording_write_error(ROOT), "runtime_error": replay.recording_runtime_error(ROOT), "full": replay.recording_full(ROOT)}


def event_recording_roles(source, raw):
    """录制时按实例配置认出的角色真 ID，只交给 replay 立刻散列；这里不落盘。哪家渠道怎么认主人和机器人由渠道登记表回答。"""
    return channels.recording_roles(source, raw)


def record_channel_event(source, raw):
    """配置打开时在渠道入口录一份脱敏形状。写失败停录并只记一行不带事件内容的日志；任何录制失败都不挡住正常收发，失败种类进日志和 /status。"""
    if not event_recording_enabled(): return None
    row, error = None, ""
    with lock:   # 入口线程不止一条：一起写同一本 jsonl，也一起过第一次造盐的小窗
        if not _REPLAY: _REPLAY.append(tasks._mod("replay"))
        replay = _REPLAY[0]
        if replay.recording_runtime_error(ROOT): return None
        failed_before = replay.recording_write_error(ROOT)
        try:
            row = replay.record_event(ROOT, tasks.fsio, source, raw, EVENT_RECORDING, event_recording_roles(source, raw))
        except Exception as e:
            error = type(e).__name__
            if replay.recording_write_error(ROOT):
                if not failed_before: log.error("event shape recording write failed; recording stopped")
            else:
                replay.mark_recording_runtime_error(ROOT, e)
                log.error("event shape recording failed: %s; recording stopped", error)
    if error: return None
    return row

sessions = load(SESS_FILE, {})    # 会话 key：飞书 p2p:/grp:/amb: 开头，企微 wx:p2p:/wx:grp: 开头
for _s in sessions.values(): _s.pop("compacting", None)   # 上次退出时排着的压缩已经丢了，标记一起清掉
seen = load(SEEN_FILE, [])
names = {OWNER_OPEN_ID: OWNER_NAME}
sem = threading.Semaphore(MAX_PARALLEL)

class Cancelled(Exception):
    """主人撤回了消息或发了 /cancel：这一轮中止，不回复，不补跑。"""

ACTIVE = {}      # message_id -> {"chat","sender","cancel","p"}：正在跑的人发的一轮
RECALLED = []    # 撤回过的消息 ID（撤回事件可能比消息先到）
TL = threading.local()
TURN_TIMES = []  # 最近完成的聊天轮次计时（内存里留最近 20 轮；/status 看中位数）

def cancel_turn(a):
    """中止一轮：打标记，杀掉它的 claude 进程和所有后代。已经杀过或进程还没起都不报错。"""
    a["cancel"] = True
    p = a.get("p")
    if p and p.poll() is None: kill_tree(p.pid, term_first=bool(a.get("term_first")))


def kill_tree(pid, term_first=False):
    """杀掉一个进程和它所有后代。term_first=True 时先只给根进程 5 秒 SIGTERM（ACP 外壳用它发 session/cancel；整棵树一起收 SIGTERM 会先把对端打死），再按原样硬杀。后台 Bash 自己开了进程会话（setsid），只杀 claude 的进程组杀不到它，会留成孤儿接着跑（2026-12-04 实测）。
    先按 /proc 记下整棵树再杀：claude 一死，后代就挂到 init 下面，再找就找不到了。服务自己的进程组不整组杀。"""
    kids = {}
    for d in os.listdir("/proc"):
        if not d.isdigit(): continue
        try:
            with open(f"/proc/{d}/stat") as f: pp = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError): continue
        kids.setdefault(pp, []).append(int(d))
    tree, i = [pid], 0
    while i < len(tree): tree += kids.get(tree[i], []); i += 1
    mine = os.getpgid(0)
    waves = [(signal.SIGTERM, [pid]), (signal.SIGKILL, tree)] if term_first else [(signal.SIGKILL, tree)]
    for sig, nodes in waves:
        for x in nodes:
            try:
                g = os.getpgid(x)
                if g != mine: os.killpg(g, sig)
                else: os.kill(x, sig)
            except (ProcessLookupError, PermissionError): pass
        if sig != signal.SIGTERM: continue
        end = time.time() + 5
        while time.time() < end:
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as f: zombie = f.read().rpartition(")")[2].split()[0] == "Z"
            except (OSError, IndexError): zombie = True
            if zombie: break
            time.sleep(0.05)

def turn_cancelled():
    a = getattr(TL, "act", None)
    return bool(a and a.get("cancel"))

class QuotaOut(Exception):
    """订阅额度用完了，这一轮没跑成。调用方留着原样，恢复后再跑，不当失败。"""
workers = {}
worker_threads = {}
WORKER_STOP = object()   # 服务或测试夹具收尾时塞进会话队列的停线程标记
WORKER_CLOSING = False
WATCH_NOLEAD = {}   # 5.0：盯着的工作 → 上次因为“项目没有主负责人”提醒主人的时间（1 小时内不重复提醒）
following = {}                    # 会话 key -> 排着、正在处理的“短名#N 内容”消息 ID


# 聊天一轮最多走多少步（工具调用来回）。超了不硬停在半路：再给它几步，把剩下的活儿写成 [派活] 交给后台任务。
CHAT_MAX_TURNS = int(CFG.get("chat_max_turns", 60) or 0)
TASKS_CMD_ = "python3 " + shlex.quote(os.path.join(ROOT, "tasks.py"))   # 路径加引号：实例目录带空格时照抄才能跑（普通路径原样不变）
TURNS_NUDGE = (T('[系统] 这一轮已经用满 {0} 步，聊天里不再接着干。把做到哪、还剩什么用 ', CHAT_MAX_TURNS) + TASKS_CMD_ + T(' dispatch 交给后台任务（任务书从标准输入交、写全），再给发消息的人一两句说明。'))

hook_env = tasks.hook_env

# ---------- 身份套接字：命令行和任务进程问“我是谁”、交投递，都走这里（评审第二轮 1、2） ----------
tasks.dl.CC = lambda *a: cc_note(*a)   # 5.0：往上交的话送到成员的收件箱后记一条抄送（cc_note 在 bridge_relay，加载后才绑进来，调用时现取）
tasks.dl.KEY = secrets.token_bytes(32)   # 投递记录的签名钥匙，只在内存里；重启后旧记录一律按非主人送
GRANTS, GRANTS_LOCK = {}, threading.Lock()

def grant(pid, info):
    """登记 bridge 自己起的进程（聊天那一轮的 claude；popen 起的任务 runner）。带启动时间，进程号复用了不认。"""
    st = tasks._stat(pid)
    with GRANTS_LOCK: GRANTS[pid] = (st[19] if len(st) > 19 else "", dict(info))

def ungrant(pid):
    with GRANTS_LOCK: GRANTS.pop(pid, None)

tasks.ON_LAUNCH = lambda pid, tid: grant(pid, {"task": tid})
tasks.MEMBER_CMD = lambda me, op, req: task_cmd(me, op, req)   # 带范围的成员任务经发件箱来（5.0）

# ---------- tasks.py do：办事的标记块不写进回复，交给服务（3.21） ----------
# 回复只写给人的话，原样发出；块在这一轮收尾时拼到回复后面，交给原来的管线执行（闸门、退回重写、去重都不变），
# 回复就不会再被块吞掉（2026-11-28：[转交] 把后面给主人的话当成了备注）。
# 只收主代理自己发起的调用：流里先看到它的 Bash tool_use（parent_tool_use_id 为空、命令里有 tasks.py do），套接字才收一次。
# 子代理、后台进程、任务进程交不进来。收下的块按这一轮的 idem 落盘，额度用完、重启后重跑同一轮时还在。
BOXES, BOX_LOCK = {}, threading.Lock()
BOX_DIR = os.path.join(STATE, "turn_marks")
BOX_WAIT = 5.0
DO_CMD = re.compile(r"(^|[\s/;&|(])tasks\.py\s+(do|quiet|reply|batch|act|mr|grant|" + "|".join(tasks.ops.BOX + tasks.ops.NOW) + r")\b")   # 交进收件格、当场办的命令；一次 Bash 里写几条就数几次
BOX_TTL, BOX_SWEPT = 86400, [0.0]


OLD_CMD = re.compile(r"^\s*\[(转交|任务指令|停|继续|处置|改验证|取消任务|改依赖|挂起|撤方案|派活|方案|定时|看板|交接|投递|服务命令)(?:\s[^\]]*)?\]", re.M)   # 有命令的老标记（3.24、3.25）
OLD_CMD_NEW = {"转交": "handoff", "任务指令": "instruct", "停": "stop", "继续": "resume", "撤方案": "drop-plan", **{k: "task" for k in ("处置", "改验证", "取消任务", "改依赖", "挂起")},
               "派活": "dispatch", "方案": "plan", "定时": "schedule", "看板": "board", "交接": "handover", "投递": "send",
               "服务命令": "diag、act、mr"}
TASKS_CMD = tasks.TASKS_CMD   # 提示里给的命令写全路径，照抄就能跑
REC_ONLY_LINE = re.compile(r"^\s*(原因|发版|reason|release)\s*[:：]", re.M | re.I)   # 英文实例写的是 reason:/release:


PLAN_ONLY_LINE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?(" + tasks.i18n.alt("plan_field", "version", "another", "budget", "remove") + r")(?:\*\*)?\s*[:：]", re.M | re.I)   # 方案的这几项只认参数（3.25）；词形只经协议词表


# ---------- 命令交来的记录和老写法的块，一起交给原来的管线（3.25：派活、定时、投递） ----------


SCHED_FIELDS = {"repo": "仓库", "when": "时间表", "name": "名字", "title": "标题", "role": "角色", "model": "模型", "effort": "思考", "verify": "验证",
                "probe": "探针", "probe-every": "探针频率", "to": "发给", "read": "范围-读", "tools": "范围-工具", "mcp": "范围-MCP", "devices": "范围-设备", "actions": "范围-动作", "replace": "替换"}   # 机器键固定中文：英文写法 replace 归一成它，存盘不随语言变




inflight = 0   # 正在跑的聊天类会话数：/upgrade 重启前等它归零。闲置等着的常驻进程不算（它没在跑一轮）
CHAT_KEEPALIVE_MIN = tasks.keepalive_min(CFG)   # 主控私聊的常驻进程闲置几分钟收掉（bridge_keep）；0 是不留常驻进程，写错了按缺省 15 用（不让服务起不来）
KEEPS = {}   # 主控私聊的常驻进程：会话键 -> KeepProc（bridge_keep）
keep_banned = [0.0]   # 到这个时刻之前不起常驻进程：刚认出一个不认流式输入的程序


SVC_FILE, SVC_LOCK = os.path.join(ROOT, "state", "service_acts.json"), threading.Lock()


BOOT = time.time()


MARKS_NUDGE = (T('[服务回执] 这一条还没发出去：回复里写了标记行（{}）。3.27 起写在回复里的标记一律不执行，改用命令交给服务（python3 ') + os.path.join(ROOT, "tasks.py")
               + T(' help 看全部）：转交用 handoff，任务指令用 instruct，处置、改验证、取消任务、改依赖、挂起用 task，撤方案用 drop-plan，停工复工用 stop、resume，派活用 dispatch，方案用 plan，定时用 schedule，投递用 send，看板用 board，交接用 handover，诊断用 diag，动作用 act，合并请求用 mr。回复只写给人的话，会原样发出。前面已经交过的不要再交。重写整条回复。'))

EMPTY_NUDGE = (T('[服务回执] 这一轮的回复是空的，什么也没发出去。有话要说就把话写出来，或运行 python3 ') + os.path.join(ROOT, "tasks.py")
               + T(' reply 交回复正文。'))

CUT_NOTE = (T('[服务回执] 上一轮你的回复发出去以后，还有后台命令在跑；这时这个会话来了新消息，服务把它们停了，没有结果：{}。还要结果就重跑；要跑很久的派成任务，别在聊天里等。\n\n'))

OLDS_NOTE = (T('[服务回执] 这一轮上次没跑完。上次用 tasks.py do 交的这些块没执行（3.27 起不收标记块）：\n{}\n要办的改用命令重新交（') + TASKS_CMD + T(' help 看全部），再接着回下面这条。\n\n'))


quota_queue = []   # 额度用完时人发来的消息：恢复后接着处理（盘上的 pending.json 也留着，重启不丢）


CANCEL_CMD = slash_default("cancel")
CANCEL_WORDS = "|".join(re.escape(w) for w in tasks.i18n.aliases("chat_cancel", "cancel_turn"))
CANCEL_RE = re.compile(r"^(" + re.escape(CANCEL_CMD) + "|" + CANCEL_WORDS + r")\s*[。.!！]?$")


# 人发的、还没处理完的消息记在盘上：服务重启（升级、崩溃）后接着原会话处理，不丢也不从头来
PEND_FILE = os.path.join(STATE, "pending.json")
pending = load(PEND_FILE, {})
STREAMS_FILE = os.path.join(STATE, "streams.json")   # 开着的流式卡片：消息编号 -> 网关流式 ID、卡片实体 ID；服务重启后续跑凭它关旧卡
streams_open = load(STREAMS_FILE, {})
stream_close_scanning = False   # 网关接上后的补关扫描同一时间只跑一个
STOPPING = threading.Event()


# ---------- 长任务：派活、审批、命令、进度回报（任务存储和后台运行在 tasks.py） ----------
# 聊天里的 Claude 觉得活儿大，就在回复末尾写 [派活] 块；主人派的直接排队，别人派的先找主人批（群里就在群里 @ 主人，
# 私聊就私聊主人）。任务在独立工作树和分支里后台跑，进展、提问、结果都回到派活的那个会话。
TASKS_ON = tasks.T["enabled"]
APPROVAL_S = tasks.T["approval_hours"] * 3600
HEARTBEAT_S = tasks.T["heartbeat_min"] * 60
APPROVE_CMD, REJECT_CMD = slash_default("approve"), slash_default("reject")
APPROVE_RE = re.compile(r"^(" + re.escape(APPROVE_CMD) + "|" + re.escape(REJECT_CMD) + r")\s+([^\s#]*#\d+|\d+)\s*$")
FOLLOW_RE = re.compile(r"^([^\s#]*#\d+)\s+(.+)$", re.S)   # 短名#N 内容；只写 #N 也认（有歧义时列候选）
BT = chr(96)   # 反引号


# ---------- /upgrade：服务起一个独立的升级单元（upgrade.py），自己不升自己；状态经 state/upgrade.json 回来，服务自己的回报节流键写 state/upgrade-progress.json ----------
UPGRADE_FILE, UPGRADE_PROGRESS_FILE, STARTED_FILE = os.path.join(STATE, "upgrade.json"), os.path.join(STATE, "upgrade-progress.json"), os.path.join(STATE, "started.json")
META = load(os.path.join(ROOT, "yonty-bot.json"), {})   # 生成器写的：版本、源码仓库、服务名、生成参数
UP_FINAL = ("done", "failed", "rolled_back", "uptodate")


upd_run = threading.Lock()


STUCK_S = (tasks.T.get("stuck_min") or 0) * 60
CLOUD_POLL_S = 120
cloud_polled = {}

cpu_seen = {}                     # 任务号 -> [窗口起点的 CPU 纳秒, 窗口起点时间, 最近一次判定在忙的时间]


QUOTA_SENT = os.path.join(STATE, "quota_alerts.json")
quota_last = [0]
WORKFLOW_ALERT_FILE = os.path.join(STATE, "workflow_alerts.json")
WF_WATCH_NEXT = [0]
RULES_ALERT_FILE = os.path.join(STATE, "rules_alerts.json")   # 启动体检说过的话（指纹）：规则文件没变就不重复提醒


PLAN_SENT = os.path.join(STATE, "plan_alerts.json")
PLAN_STEPS = (1, 1.5, 2, 3, 4, 6, 8)
plan_watched = [0]


QUOTA_NAME = {"five_hour": T('5 小时'), "seven_day": T('7 天')}


quota_try = [0]


NUDGE_S, TELL_S = 15 * 60, 30 * 60


BOOT, SYNC_GAP_S, sync_last = time.time(), 20, {}


# ---------- 2.0：路由、投递、定时任务、设备、命令（方案第 4 至 8 节） ----------
def _mod(name):
    sp = importlib.util.spec_from_file_location(f"fcb_{name}_" + uuid.uuid4().hex[:8], os.path.join(ROOT, name + ".py"))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m

devices, sch, acts, team = _mod("devices"), _mod("scheduler"), _mod("actions"), _mod("team")
wh = _mod("webhook")
upg = _mod("upgrade")
proto = _mod("proto")   # 常驻协议服务端（state/proto.sock）：只在 main/run_standalone_proto 里起，模块顶层绝不自启
PROTO = None   # 起着的 ProtoServer；没起或起不来是 None

WH = wh.conf(CFG, ROOT)
WH_SRV = None   # 4.2：外部事件的监听；服务管的来源加上以后当场起（hook_reload）
WH_GATE = wh.Gate(os.path.join(ROOT, "state", "webhook_seen.json"))


updates, dm, retro, grants = _mod("updates"), _mod("decide"), _mod("retro"), _mod("grants")
dm.agents = tasks.agents   # 决策点的 haiku 后端按名字找程序只走 agents._exe
dm.tr = tasks.tr           # 退回标记、/decide 统计里的文案按实例语言取
updates.bg_start = tasks.agents.bg_start   # /updates 的有限后台线程也进同一个实例级登记
agent_updates = _mod("agent_updates"); agent_updates.updates = updates; agent_updates.adapters = tasks.agents   # 底层 Agent 程序的版本检测和一键更新（5.0 S8）；Claude Code 的装法走 updates
agent_updates.service_running = lambda name: agents_running(name)   # 换版本前没拿到 running：用服务自己查在跑任务的那个（现取，测试和别处改 bridge 的名字这里也看得到）
agent_updates.service_pins = lambda: agents_pins(); updates.pinned_dirs = agent_updates.pinned_dirs; updates.shared_hold = agent_updates.shared_hold   # 清理旧版目录：跳过还没结束的任务钉住的那一版（Claude Code 和别的家同一规矩；agents_pins 跟 agents_running 一样现取）
updates.claude_update = lambda meta: agent_updates.update("claude", tasks.T.get("agents"), lambda n: agents_running(n), meta, tasks.decide)   # 主人发 /updates up claude：跟 /agents update claude 同一条路
updates.live_note = agent_updates.claude_live   # Claude Code 换上的那一版记进 agents-versions.json 的 live：任务 runner 是另一个进程，读盘取在用的版本，不靠服务起它时的 PATH
TEAM = team.conf(CFG)
if (_wf := team.workflow(TEAM, inst=ROOT, cfg=CFG)).get("error"): log.warning("workflow: %s", _wf["error"])   # 项目负责人照样能干活，只是没有工作流正文
ROUTING = dict({"talk_min": 30, "fast_path": {"max_chars": 20}}, **tasks.config_section(CFG, "routing"))
TALK_MIN = int(ROUTING["talk_min"])   # 5.0：“对话中”多久没说话过期（分钟）
MEMO_MAX = 300   # 5.0：主控给成员的协调留言最多多少字（主控不产出给成员的指令）
POSTED_FILE, BIND_FILE = os.path.join(ROOT, "state", "posted.json"), os.path.join(ROOT, "state", "bindings.json")
TALK_FILE, CC_FILE = os.path.join(ROOT, "state", "talking.json"), os.path.join(ROOT, "state", "cc.jsonl")   # 5.0：对话中；主控的抄送
posted, bindings = load(POSTED_FILE, {}), load(BIND_FILE, {})
if {"max_running", "memory_max"} & set(tasks.config_section(CFG, "tasks")):
    log.warning("%s", T('config.json 的 tasks.max_running、memory_max 是 1.x 的配置，2.0 按资源放行，已不再生效'))   # 日志按实例语言写：英文实例运维看英文，/status log 给主人看的也是这份


HEAD_RE = re.compile(r"^\s*(?:<@[^>]*>\s*)?\[(\S+) · \S+ · q(\d+)\]")


HANDED = set()   # 已经转交过的（这一轮的幂等键, 成员, 协调留言摘要）
NEED_MISSING = {}   # 这一轮里转交没写 --need 被拒的（会话键 -> (该归属给谁的成员键, 主人这句, 这句被拒了几次)）：收尾时退回重写；同一句被拒两次还不定，服务按新根办
TURN_FAILS = {}   # 这一轮里主控当场敲的服务命令没办成的（会话键 -> [原因]）：主控自己在 Bash 输出里看到过，但它改口不说主人就不知道——收尾时照 NEED_MISSING 的样子附给主人


DL_INFLIGHT = set()   # 这个进程交给会话、还没处理完的投递；重启后不在这里的 handing 记录重新送


OUTBOX_BUSY = threading.Lock()


BOUNCED = set()
SENT_LOCK = threading.Lock()   # 网关线程“查记录、登记”和投递那一拍“记账、看有没有登记”不交错；发消息时不拿着


SCOPE_AT = [0]

FYI_ASK = re.compile(r"请|要你|要主控|[?？]|[活令]没[派转成]|没派成|等.{0,6}(?:定|拍板|答复)")


STALL_FILE, STALL_AFTER_S, stall_seen = os.path.join(STATE, "stalls.json"), 900, {}


RETRO_LABELS, RETRO_LAST, RETRO_BUSY = os.path.join(STATE, "retro_labels.json"), os.path.join(STATE, "retro.json"), threading.Lock()


SCH_BUSY = threading.Lock()


# ---------- 任务回报交给主控：后台任务的完成、提问、失败先进派活的那个会话，主控自己收尾，再对人汇报 ----------
RELAY_ON = tasks.T.get("relay", True)
OVERDUE = ("overdue", "overdue2")   # 跑太久，没停，等上级处置：先上级成员，没动静再升一级
NOT_REDO = retro.NOT_QUALITY_LINE   # 非质感返工原因词形只经 retro 的协议词表正则；做错、没做全、交回不实仍算质感返工
RELAY_KINDS = ("question", "done", "failed", "lost", "blocked", "nudge") + OVERDUE
RELAY_HEAD = {"done": T('完成'), "question": T('有提问'), "failed": T('失败'), "lost": T('中断'), "blocked": T('上游没成'), "nudge": T('要处理'), "overdue": T('超时，等处置'), "overdue2": T('超时，等处置')}
RELAY_MAX = int((CFG.get("tasks") or {}).get("relay_max") or 10)   # 防没人看着时智能体之间无限返工：每个任务最多自动多跑这么多轮，主人说句话就重新数
relaying = set()                  # (任务号, 事件序号)：已排进会话队列，还没处理完


CTL_MOOT = (T('没有在等处置的超时'),)


HOLD_REF = re.compile(r"[A-Za-z0-9_.-]+#\d+")


HOLD_H = (1, 4, 12)   # 没写等哪个任务的（等合并、部署），1 小时先提醒一次；写了的有结果会叫，4 小时才提醒


MR_RE = re.compile(r"https?://\S+?/(?:pull|merge_requests|change)s?/\d+")


# ---------- 旁听：白名单群不 @ 也读，攒一批交给 Claude 决定插不插话 ----------
# 用主人的用户身份定时拉消息，不开“读取群内所有消息”权限，非白名单群照旧收不到。
AMB_STATE = os.path.join(STATE, "ambient_state.json")
amb = load(AMB_STATE, {})         # chat_id -> {"seen": [...], "init": bool, "cool_until": ts, "turns": n}
amb_buf = {}                      # chat_id -> {"msgs": [...], "first": ts, "last": ts}
amb_lock = threading.Lock()       # 旁听同一时间只跑一个 Claude，不跟 @ 消息抢并发


HELD_FILE = os.path.join(STATE, "ambient_held.json")
amb_held = load(HELD_FILE, {})    # 判了不用叫醒、还没给 Claude 看的群消息


# ---------- 企业微信：wecom_gateway.mjs 子进程负责长连接，bridge 通过它的 stdin/stdout 收发 ----------
wecom_proc = None
wecom_lock = threading.Lock()


# ---------- 飞书：共享网关，或旧的 lark-cli event consume ----------
feishu_proc = None
feishu_gw_proc = None
feishu_gw_cond = threading.Condition()
feishu_gw_pending = {}
feishu_gw_results = {}
feishu_gw_seq = 0
feishu_gw_node_cache = {}   # node 真实路径 -> 主版本是否够 18；同一路径在本次运行里只探一次
feishu_gw_fallback = False   # 共享网关连续急退后，本次运行固定退回 lark-cli 接收
FEISHU_CARD_TOKENS = {}   # 卡片消息 ID -> 回调 token；延时更新必须在同步应答之后
FEISHU_CARDS = {}   # 卡片消息 ID -> 发出去的原件；核对不过的点击延时更新回原样
FEISHU_CARD_TOKEN_APPS = {}   # 卡片消息 ID -> 发出它的飞书应用；同一个回调 token 在原应用上延时更新


# ---------- 飞书任务：主人把任务指派给机器人 ----------
FT, ftask_proc = None, None




MR_URL = re.compile(r"https?://[^\s)）]+/(?:pull|merge_requests|change)/\d+")


BOARD = None
BOARD_ROWS, BOARD_LABEL_N = None, None   # 看板行缓存：bridge_channels.board_rows 按任务索引增量维护
STALL_SCAN = 0.0   # 停滞兜底上一次全量扫描时间（bridge_watch.stall_tick 低频用）
UPD_KICK = 0.0   # 更新检查上一次起线程时间（bridge_watch.updates_kick 一分钟一次）
UPD_FILES_KEY = None   # 上一拍看到的更新状态文件键：外部把到点时间拨回/改状态时立刻补一拍，不被一分钟降频吞掉
UPD_FILES_MEMO = {}   # 更新状态文件刚写过时的内容指纹：跨过两秒新鲜窗口后键保持稳定，不白补一拍


def request_stop():
    """要服务停下来（信号处理器、stdio 会话断开后）：只置停止位，收尾仍在 main 的最后一步。"""
    STOPPING.set()


def proto_start():
    """起常驻协议服务：起不来（目录不安全、已有服务在听）只记日志，不打断服务启动。"""
    try: return proto.proto_start(_Owner(globals()))
    except Exception as exc:
        log.exception("proto service not started: %s", exc)
    return None


def proto_stop():
    """停常驻协议服务并删掉自己的套接字；没起过时什么都不做。"""
    try: proto.proto_stop(_Owner(globals()))
    except Exception: log.exception("proto service not stopped")


def standalone_channels():
    """没有真 IM 又没开假 IM 的实例：把内存里的 app 渠道打开并重绑渠道表，纯 app 实例照样能对话、能审批。
    哪家算“外部 IM”问登记表和渠道能力表（caps.local_proto=False 的就是外部 IM），这里不写死渠道名：
    有一家外部 IM 开着就照原样走，全都关着（且不是假 IM）才补上 app 渠道。"""
    if FAKE_ON: return
    chans = CFG.setdefault("channels", {}) if isinstance(CFG, dict) else {}
    external = [n for n, cls in (channels.CHANNELS if channels is not None else {}).items()
                if not cls.caps.local_proto and channels._is_on(chans, n)]
    if external:
        log.info("standalone: external IM channel(s) already on: %s", ",".join(external)); return
    entry = chans.setdefault(channels.APP, {})
    entry["enabled"] = True; entry.setdefault("owner_id", "app_owner")
    globals()["CHANNELS"][channels.APP] = dict(entry)
    tcfg = getattr(tasks, "CFG", None)   # tasks 自己读了一份 config.json；内存启用 app 渠道要让守则渲染也看到
    if isinstance(tcfg, dict):
        tch = tcfg.setdefault("channels", {})
        if isinstance(tch, dict):
            tentry = tch.setdefault(channels.APP, {})
            if isinstance(tentry, dict):
                tentry["enabled"] = True; tentry.setdefault("owner_id", entry["owner_id"])
    if channels is not None: channels.bind(_Owner(globals()), CFG)


def run_standalone_proto(in_fd, out_fd):
    """scripts/proto_proxy.py --standalone 的入口：就地起服务、把 stdio 挂上去；会话断开后停服，正常退出返回 0。"""
    standalone_channels()
    if not _RULES_LANG_DONE and _rules_channels_ready():
        try: tasks.rules_follow_lang()
        except Exception: log.exception("rules follow language failed at startup")
    if proto_start() is None: return 1
    try: return proto.attach_stdio(_Owner(globals()), in_fd, out_fd)
    finally: proto_stop()


def main():
    """每个渠道一个线程，各自断线重连（由渠道声明、channels.start 统一起）；一个渠道挂了不影响另一个，也不打断正在跑的 Claude。"""
    if ident_connects(): sys.exit(tasks.tr("bridge.cli_already_running"))
    if FAKE_ON and CHANNELS_PROBLEM:
        log.error("%s", CHANNELS_PROBLEM)
        sys.exit(CHANNELS_PROBLEM)
    stopping = STOPPING; stopping.clear()
    def stop(*_):
        request_stop()
        keep_close_all()   # 主控私聊的常驻进程跟着服务收掉，不留孤儿
        for p in [feishu_proc, feishu_gw_proc, wecom_proc, ftask_proc]:   # SIGTERM，让子进程正常收尾；不要 kill -9
            if p and p.poll() is None: p.terminate()
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    loops = [] if FAKE_ON else channels.loops()   # 各渠道收事件的线程由渠道声明（app/channels/）；飞书撤回监听去掉了（#81）：lark-cli 没有撤回事件，连不上一直重试；中止一轮用 /cancel 或“算了”
    if not loops and not FAKE_ON: sys.exit(T('config.json 里没有启用任何渠道'))
    if TASKS_ON:   # 4.0：第一次起来时把在跑的定时任务建成成员、有负责人的方案标成版本线；5.0：每个项目定主负责人、成员补档案字段。都在起渠道线程之前做：第一条消息进来时路由和闸门看到的就是迁移后的
        try:
            heal_err = tasks.skillhub.self_heal(tasks._me())
            if heal_err: log.warning("SkillHub startup self-heal failed closed: %s", heal_err)
        except Exception: log.exception("SkillHub startup self-heal failed")
        migrate_start()
        try: team.migrate_legacy_held(tasks._me())
        except Exception: log.exception("legacy held migration failed")
        try:
            interrupted = tasks._mod("perms").recover_interrupted(tasks._me())
            if interrupted: log.warning("recovered interrupted permission executions: %s", ",".join(x["id"] for x in interrupted))
        except Exception: log.exception("interrupted permission recovery failed")
    try: ident_start()   # 先占身份套接字：已在跑的实例拒绝第二份，不打 Traceback、不启渠道/任务线程
    except RuntimeError as e: sys.exit(str(e))
    channels.start(stopping)   # 各渠道的常驻线程：收事件，和只这个渠道有的功能（飞书的旁听、卡片按钮回调、菜单点击）
    try: feishu_gateway_note_unavailable()   # 配置要共享网关但用不了：启动就说清原因（日志一行、私聊主人一次），不静默退回 lark-cli
    except Exception: log.exception("gateway unavailable note failed")
    # 定时检查：长任务的状态和进度回报（任务本身在独立单元里跑，不随本进程退出）、聊天会话快过期时压缩
    threading.Thread(target=task_loop, args=(stopping,), daemon=True).start()
    try: hook_reload()
    except OSError: log.exception("webhook listen failed")
    try: proto_start()   # 常驻协议服务：state/proto.sock 0600，起不来只记日志
    except Exception: log.exception("proto service start failed")
    try: tasks.agents.probe_background(tasks._me())   # 启动后后台补模型清单；成员和任务路径只读缓存
    except Exception: log.exception("agent catalog probe not started")
    try:
        if _left := install_leftover_notice(): log.warning("install journal left over: %s", _left)   # 启动后给主人的第一条消息：上次安装/升级没收尾就先说它
    except Exception: log.exception("install journal notice failed")
    try:
        x = updates.recover()
        if x: owner_say(x)
    except Exception: log.exception("updates not recovered")
    try: pend_resume()
    except Exception: log.exception("pending messages not resumed")
    miss = deps_missing()
    if miss:
        log.warning("missing deps: %s", upg.deps_text(miss))
        owner_say(T('这台机器缺系统依赖，相关功能会失败：{0}', upg.deps_text(miss)))
    cfg_bad = config_problem_lines_or_error()
    if cfg_bad:
        log.warning("config regex problems: %s", T('；').join(cfg_bad))
        owner_say(tasks.tr("configproblems.startup", lines="\n".join("· " + x for x in cfg_bad)))
    try: workflow_watch(force=True)
    except Exception: log.exception("workflow watch failed")
    try: startup_check()   # 启动体检：在用的主控、成员的规则文件装不装得下、现在能不能用：不行先告诉主人，不悄悄换智能体
    except Exception: log.exception("rules startup check failed")
    mode = "+".join(f.__name__.removesuffix("_loop") for f in loops) or "fake"   # feishu_task_loop 记成 feishu_task，不和 feishu 重名
    log.info("bridge started: %s v%s (%s)%s", NAME, tasks.i18n.version_label(META.get("version") or "?", META.get("builds"), META.get("commit") or "", tasks.LANG), mode, " " + tasks.tr("fakeim.log_tag") if FAKE_ON else "")
    save(STARTED_FILE, {"version": META.get("version"), "at": time.time(), "pid": os.getpid()})   # 升级单元靠它判断新服务起来了
    while not stopping.wait(3600): pass
    log.info("bridge stopping")
    try: proto_stop()
    except Exception: log.exception("proto service stop failed")
    sys.exit(0)

# ---------- 拆出去的模块（#86）：只放代码，经 br 现取本模块的全局名字；搬走的名字在这里绑回本模块，别处照旧用 bridge.名字 ----------
class _Owner:
    """拆出去的模块经它读写本模块的全局名字。测试和热替换改的是本模块的名字，拆出去的代码每次现取，看到的是同一份。"""
    def __init__(self, g): object.__setattr__(self, "_g", g)
    def __getattr__(self, k):
        try: return self._g[k]
        except KeyError: raise AttributeError(k) from None
    def __setattr__(self, k, v): self._g[k] = v

def _part(name):
    sp = importlib.util.spec_from_file_location(f"{name}_" + uuid.uuid4().hex[:8], os.path.join(ROOT, name + ".py"))
    m = importlib.util.module_from_spec(sp); m.br = _Owner(globals()); sp.loader.exec_module(m); return m

def _bind(m):
    for n in m.__all__: globals()[n] = getattr(m, n)

_bind(_part("bridge_channels"))
_bind(_part("bridge_turns"))
_bind(_part("bridge_keep"))
_bind(_part("bridge_marks"))
actor = _part("actor")   # 发起人认定和任务可见性的唯一入口（纯函数）：can_see、can_steer、飞书菜单、“总是允许”键都经它
_bind(_part("bridge_commands"))
tasks.HOME = owner_origin   # 没有来源聊天的话起的任务（下级的回报交闲着的上级）、缺字段的来源：回报去处按主人私聊
_bind(_part("bridge_watch"))
# 根下再起一轮时主人原话写进新节点的收件箱（/task move 挪过去的那一轮）：经 task_follow_put 已登记的那一处写，不另开写口
tasks.FOLLOW_PUT = lambda tid, who, own, text, idem, src, out, initiator=None: task_follow_put(tid, who, own, text, idem, src, out, initiator=initiator)
_bind(_part("bridge_routing"))
_bind(_part("bridge_relay"))
_bind(_part("bridge_ambient"))
_bind(_part("bridge_perms"))
_bind(_part("bridge_menu"))


def _load_channels():
    """加载实例里的渠道登记表。每个实例一份独立的包副本：测试同时装几个实例时，host 和配置不互相串。
    实例里没有 channels/（老夹具只照 CODE 逐个拷文件、没拷代码目录）：没开假 IM 时到导入路径上找本仓库的 app/channels（_import_path_registry），
    会话键、收不收这些就不用等发消息才失败；找不到才当没装（br.channels 是 None，用到时报错），手工搭实例的夹具要把代码目录也拷进去；
    开了假 IM 时装不上要明说，main 拒绝启动，不这样找。"""
    path = os.path.join(ROOT, "channels", "__init__.py")
    if not os.path.exists(path):
        if FAKE_ON: return None, tasks.tr("fakeim.registry_missing", path=os.path.dirname(path))
        path = _import_path_registry()
        if not path: return None, ""
    name = "fcb_channels_" + uuid.uuid4().hex[:8]
    sp = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[os.path.dirname(path)])
    m = importlib.util.module_from_spec(sp)
    sys.modules[name] = m
    try: sp.loader.exec_module(m)
    except Exception as e:
        if FAKE_ON: return None, tasks.tr("fakeim.registry_broken", error=str(e))
        raise
    return m, ""


def _import_path_registry():
    """实例里没有 channels/ 时，到导入路径上找本仓库的 app/channels（从仓库根跑的开发检出；只照 CODE 逐个拷文件的老夹具）。
    只认本产品的登记表：所在目录的上一级有 bridge.py、tasks.py（本仓库的 app/）的才算，同名的别的包不当它。返回登记表 __init__.py 的路径，找不到返回 ""。"""
    spec = importlib.machinery.PathFinder.find_spec("channels", [os.path.join(p, "app") for p in sys.path])   # 按显式路径找：找不到是 None，不导入、不抛错
    path = (getattr(spec, "origin", None) or "") if spec else ""
    up = os.path.dirname(os.path.dirname(path))
    ok = os.path.isfile(path) and all(os.path.isfile(os.path.join(up, f)) for f in ("bridge.py", "tasks.py"))
    return path if ok else ""


channels, CHANNELS_PROBLEM = _load_channels()
if channels is not None:
    try:
        channels.bind(_Owner(globals()), CFG)   # host 上的名字调用时现取：测试加载后替换 reply/lark，渠道对象看到的是同一份
        if FAKE_ON: channels.get("fake").install_process()
    except Exception as e:
        if not FAKE_ON: raise
        CHANNELS_PROBLEM = tasks.tr("fakeim.registry_broken", error=str(e))


def fake_im():
    """整进程假 IM 的渠道对象；没开或老实例没有 channels/ 时是 None。登记表本身的错误不吞：服务要当场暴露，不静默退回真渠道。"""
    if not FAKE_ON or channels is None: return None
    return channels.get("fake")

try: welcome_backfill()   # 升级上来的老实例已有聊天或成员：第一次私聊不补发新手欢迎
except Exception: log.exception("owner welcome backfill failed")
def _rules_channels_ready():
    """渠道表里有没有至少一家启用渠道能渲染守则（只问登记表，不写渠道名）；全关时模块加载先不跑，等 standalone 补开 app 渠道并重绑后再跑。"""
    if channels is None: return False
    cfg = CFG if isinstance(CFG, dict) else {}
    chans = cfg.get("channels") if isinstance(cfg.get("channels"), dict) else {}
    tr = lambda key, **kw: tasks.i18n.tr(tasks.LANG, "rules.tpl." + key, **kw)
    return bool(channels.rules_channels(chans, tr))

_RULES_LANG_DONE = False
if _rules_channels_ready():
    try: tasks.rules_follow_lang()   # 服务启动时做一次：实例换了语言（改 config.json 的 language 后重启），实例守则跟着换、结果写回 rules.md；之后每轮读守则（tasks.rules_text）只读文件
    except Exception: log.exception("rules follow language failed at startup")
    _RULES_LANG_DONE = True


def cli_main(argv):
    """bridge.py 的命令行入口：不带参数起服务；只认 --cache-check，别的参数报用法退出，不悄悄起第二份服务。"""
    if not argv:
        main()
        return 0
    if argv in (["--help"], ["-h"]):
        print(tasks.tr("bridge.cli_usage"))
        return 0
    if argv[0] == "--cache-check" and len(argv) <= 2:
        if len(argv) == 1: return cache_check(3)
        if argv[1].isdigit() and int(argv[1]) > 0: return cache_check(int(argv[1]))
    print(tasks.tr("bridge.cli_unknown_args", args=shlex.join(argv)), file=sys.stderr)
    print(tasks.tr("bridge.cli_usage"), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(cli_main(sys.argv[1:]))
