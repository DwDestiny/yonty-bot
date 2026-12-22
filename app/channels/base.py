"""渠道层的中立模型、能力表和 Channel 基类。

Input:  实例配置和 bridge 模块（host）；渠道对象用到 host 的名字时现取
Output: Message / Click / Identity / Question 的字典约定、Caps、Channel（收、身份、发、提问、附件落盘、事件来源和回放角色的默认实现；ext 问渠道扩展）、im_cli
Pos:    app/channels/ 的地基。模型是字典不是类：字段会进实例状态和测试手拼事件，名字不按实现改。
        发送的路径规则（有原消息回原处、没有往会话发、连会话都没有私聊主人）写在渠道里，上层只问渠道对象。
        起真 IM 命令行（lark-cli、wecom-cli）的只有 im_cli 一处：各渠道模块的 lark_cli、wecom_cli 经它，不在服务里的看门狗用得上；
        实例有自己的 lark-cli 配置目录（state/lark-cli/）时，起 lark-cli 都带上它（use_lark_instance、lark_env），不碰用户级的 ~/.lark-cli
        附件落盘（save_files）也问渠道对象：触发消息自己的附件、它回复/引用的那一条的（只这一层）。默认做法是网关下好的照用、引用的那条取不到就写一句说明（企微）；飞书自己下载
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
import re
import subprocess

# 三个模型都是字典。这里只登记字段，不把字典包成类。
MESSAGE_REQUIRED = (
    "channel", "message_id", "chat_id", "chat_type", "sender_id", "sender_type",
    "content", "create_time", "message_type",
)
MESSAGE_OPTIONAL = (
    "sender_name", "files", "quoted", "mentions", "thread_id", "root_id", "reply_to", "parent_id",
    "reply_chat", "relay", "compact", "deliver", "task", "event", "ftask", "no_route", "idem", "resumed", "proj", "feishu_app",
)
CLICK_REQUIRED = ("event_id", "operator_id", "chat_id", "message_id", "action_value")
IDENTITY_REQUIRED = ("channel", "id", "name", "owner")
QUESTION_REQUIRED = ("id", "kind", "title", "body", "tone", "options", "hint")

Message = dict
Click = dict
Identity = dict
Question = dict


def missing_fields(d, required):
    """按字段登记表核对一个中立模型字典，返回缺的字段。只核对形状，不判断内容。"""
    return [k for k in required if k not in d]


def message_missing(msg):
    return missing_fields(msg, MESSAGE_REQUIRED)


def click_missing(ev):
    return missing_fields(ev, CLICK_REQUIRED)


def identity_missing(who):
    return missing_fields(who, IDENTITY_REQUIRED)


def question_missing(q):
    return missing_fields(q, QUESTION_REQUIRED)


LARK_ENV_KEYS = ("LARKSUITE_CLI_CONFIG_DIR", "LARKSUITE_CLI_DATA_DIR")   # lark-cli 认的两个环境变量：配置目录、数据目录（应用密钥的加密文件和主密钥在数据目录里）
_LARK_DIRS = {}


def use_lark_instance(inst):
    """登记这个实例自己的 lark-cli 目录（上手向导建在 <实例>/state/lark-cli/，分 config、data 两层；以 config/config.json 在不在为准）。
    在：之后起 lark-cli（lark_env）都带那两个环境变量，它只读写实例这一份，不碰用户级的 ~/.lark-cli——用户本机的 lark-cli 可能正给别的应用用着。
    不在（老实例、假 IM）：清掉，起 lark-cli 什么都不带，它用它自己的缺省；老实例升级后照旧能用，要迁到实例里就重跑上手向导（docs/setup.md）。
    服务启动时由登记表 bind 调，不在服务里的看门狗由 tell_owner_standalone 调。"""
    config, data = os.path.join(inst or "", "state", "lark-cli", "config"), os.path.join(inst or "", "state", "lark-cli", "data")
    _LARK_DIRS.clear()
    if os.path.isfile(os.path.join(config, "config.json")): _LARK_DIRS.update(zip(LARK_ENV_KEYS, (config, data)))


def lark_env(base_env=None):
    """起 lark-cli 给它的环境：登记了实例自己的目录，就是在 base_env（不给就是本进程的环境）上多带那两个变量；没登记原样返回 base_env
    （不给就是 None：子进程照常继承本进程的环境）。起 lark-cli 的四处（im_cli、收事件的三处 Popen）都经这里。"""
    return dict(os.environ if base_env is None else base_env, **_LARK_DIRS) if _LARK_DIRS else base_env


def im_cli(exe, args, stdin=None, timeout=60):
    """起一条真 IM 命令行的命令，全仓只在这里按名字起它们来发消息、调接口。程序由渠道模块的入口给
    （feishu.lark_cli 给 lark-cli，wecom.wecom_cli 给 wecom-cli）；服务不在时的看门狗（单独的进程，没有 bridge）也经它。
    起的是 lark-cli 时带上实例自己的配置目录（lark_env）。"""
    return subprocess.run([exe, *args], input=stdin, capture_output=True, text=True, timeout=timeout, env=lark_env() if exe == "lark-cli" else None)


@dataclass
class Caps:
    """一个渠道做不到什么、怎么做，上层只问这张表，不按渠道名分支。"""

    cards: bool = False
    card_update: bool = False
    reactions: bool = False
    typing: str = "none"          # reaction / stream / transient / none
    history: bool = False
    quote_by_id: bool = False
    topics: bool = False
    key_prefix: str = ""
    addressed_only: bool = False
    fold: bool = False
    async_send: bool = False
    max_chars: int | None = None
    max_bytes: int | None = None
    id_kind: str = "user"
    local_proto: bool = False   # 自己的本地协议收发（原生 app 渠道）：假 IM 的进程隔离不截流它，消息由它自己的套接字线程收


FILE_TYPES = ("file", "image", "media", "audio", "sticker")   # 正文不是文字、带一个资源的消息类型
SECRET_WORDS = ("secret", "token", "password", "api_key", "credentials")   # 配置键里有这些字样的都算密钥：public_config 不往外给，apply_configure 归到 secret_kv（凭据文件路径键例外）
CONFIG_PATH_KEYS = ("credentials", "credentials_file")   # 指向凭据文件的键：只许实例内的相对路径（apply_configure 拦绝对路径和 .. 穿越）；它们是路径配置不是密钥值，走 config_patch


def secret_key(name, keys=()):
    """这个配置键是不是密钥：CONFIG_PATH_KEYS 里的路径键不算密钥值；其余在渠道自己登记的键里，或名字里有密钥字样（不分大小写）。"""
    low = str(name or "").lower()
    if low in CONFIG_PATH_KEYS: return False
    return low in {str(k).lower() for k in keys or ()} or any(w in low for w in SECRET_WORDS)


def unsafe_path_problems(patch):
    """patch 里指向凭据文件的键写没写绝对路径、~ 或 .. 穿越。返回这些键名；空列表是干净的。"""
    bad = []
    if isinstance(patch, dict):
        for k, v in patch.items():
            if str(k).lower() in CONFIG_PATH_KEYS:
                text = v.strip() if isinstance(v, str) else ""
                parts = text.replace("\\", "/").split("/")
                if (not text or os.path.isabs(text) or text.startswith("~") or re.match(r"^[A-Za-z]:[\\/]", text)
                        or any(p == ".." for p in parts)):
                    bad.append(str(k))
            bad += unsafe_path_problems(v)
    elif isinstance(patch, (list, tuple)):
        for v in patch: bad += unsafe_path_problems(v)
    return bad


def caps_copy(caps):
    return replace(caps)


def question_text(q):
    """提问的文字版：标题、正文、选项和提示。文字内容都来自 q 本身，不在这里新增给人看的固定文案。
    q 带 text 时是提问生成处按既有文案拼好的全文（权限请求要和迁移前逐字相同），这里原样用。"""
    if q.get("text"): return str(q["text"])
    lines = []
    if q.get("title"): lines.append(str(q["title"]))
    lines += [str(x) for x in q.get("body") or []]
    for i, op in enumerate(q.get("options") or [], 1):
        label = str((op or {}).get("label") or i)
        value = (op or {}).get("value")
        suffix = " " + json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else ""
        lines.append(f"{i}. {label}{suffix}")
    if q.get("hint"): lines.append(str(q["hint"]))
    return "\n".join(lines)


class Channel:
    """渠道接口的默认实现。子类只写这个平台真正不同的部分；host 的名字全部调用时现取，测试加载后替换仍能生效。"""

    name = ""
    id_kind = "user"
    caps = Caps()

    def __init__(self, host, cfg=None):
        self.host = host
        self.cfg = dict(cfg or {})
        self.caps = caps_copy(self.caps)

    @property
    def owner_id(self):
        return str(self.cfg.get("owner_id") or "")

    @property
    def label(self):
        labels = getattr(self.host, "CHANNEL_LABEL", {}) or {}
        return labels.get(self.name, self.name)

    # 生命周期
    def loops(self):
        """收事件的常驻线程：main() 统一起，每个带停止事件 (stopping,)。不起的渠道返回空。"""
        return []

    def more_loops(self):
        """这个渠道第二类收事件的常驻线程（开了才有），各渠道的收消息线程都起了以后再起。默认没有。"""
        return []

    def extras(self):
        """只这个渠道有的功能的常驻线程：每项 (函数, 带不带停止事件)。核心只问有没有，不按渠道名分支。"""
        return []

    # 收
    def normalize(self, raw):
        if raw is None: return None
        msg = dict(raw)
        msg.setdefault("channel", self.name)
        return msg

    @classmethod
    def event_sources(cls):
        """这个渠道的事件形状来源名 → 入口种类。来源名是导出文件的稳定协议，由渠道类用 cls.name 拼，核心层不写渠道名。"""
        return {}

    def event_source(self, kind):
        """按入口种类取录制/回放用的来源名；这个渠道没有这种入口时抛 KeyError，不悄悄拼一个。"""
        for source, got in type(self).event_sources().items():
            if got == kind: return source
        raise KeyError(kind)

    def replay_entry(self, source):
        """一个录制来源在回放时进哪个公开入口。不认识的来源返回 None，调用方按 unknown-source 明确跳过。"""
        return None

    def recording_roles(self, source, raw):
        """录制时要散列进 roles 的真 ID。默认只有主人；多应用、机器人另有编号的渠道自己改写。"""
        return {"owner": self.owner_id}

    def replay_role_targets(self, raw):
        """回放实例里 owner/bot 两个角色现在的真 ID。默认单账号渠道只有主人；机器人另有编号的渠道自己改写。"""
        return {"owner": self.owner_id, "bot": ""}

    def session_key(self, msg):
        kind = "p2p" if msg.get("chat_type") == "p2p" else "grp"
        key = f"{kind}:{msg.get('chat_id', '')}"
        if self.caps.topics and kind == "grp" and msg.get("thread_id"):
            key += ":" + str(msg["thread_id"])
        return self.caps.key_prefix + key

    def owner_session_key(self):
        return self.caps.key_prefix + "p2p:" + self.owner_id

    def owner_session_chat(self):
        """服务替主人私聊时记下的聊天 ID：私聊 ID 就是主人 ID 的渠道（企微）填主人 ID，别的渠道空着、发的时候按主人 ID 找私聊。"""
        return ""

    def addressed_to_bot(self, msg):
        if msg.get("sender_type") != "user": return False
        if self.caps.addressed_only: return bool(msg.get("content") or msg.get("files"))
        if msg.get("chat_type") == "p2p": return True
        bot = getattr(self.host, "BOT_OPEN_ID", "")
        return any((m or {}).get("id") == bot for m in (msg.get("mentions") or []))

    def fetch_context(self, msg, session):
        return [], msg.get("quoted")

    def save_files(self, msg, quoted=None):
        """把这条消息带的附件落到本机：触发消息自己的、它回复/引用的那一条的（只这一层），本机路径写进 msg["files"]，取不到的在 msg["file_notes"] 里写明。
        默认做法（企微、假 IM）：触发消息的附件由网关下好、随消息带来，照用；引用的那条只有文字，带附件也取不到，退成一句说明，让人把文件直接发来。飞书自己改写。"""
        q = quoted if quoted is not None else msg.get("quoted")
        if q and not q.get("files") and q.get("message_type") in FILE_TYPES:
            msg.setdefault("file_notes", []).append(self.host.tasks.tr("files.quoted_unavailable", kind=q["message_type"], label=self.label))
        return list(msg.get("files") or [])

    # 身份
    def is_owner(self, msg):
        return bool(self.owner_id) and msg.get("sender_id") == self.owner_id

    def user_name(self, user_id):
        return str(user_id)

    def mention(self, user_id, name):
        return f"<@{user_id}>"

    def owner_ref(self, app=""):
        return self.mention(self.owner_id_for_app(app), getattr(self.host, "OWNER_NAME", self.owner_id))

    def chat_is_private(self, chat_id):
        return bool(chat_id)

    def hook_channel(self):
        return self.name

    @staticmethod
    def tell_owner_standalone(cfg, msg):
        """服务进程不在时（定时器起的看门狗）能不能单独提醒主人：默认不能，这个渠道只能在服务进程里发。能的渠道自己改写。"""
        return False

    rules_section = ""   # 实例守则的模板里只这个渠道有的一节（模板文件名），没有就空着

    @classmethod
    def rules_bits(cls, tr, owner="", owner_id=""):
        """实例守则里按渠道拼的三句，只要渠道类、不要绑定的服务（命令行里的 scaffold 也问得到）：name 给人看的名字、head 服务写出的消息头、
        dm 给主人发私信的写法；按要渲染的语言问 tr（rules_size.render_rules 给的）取。不进守则的渠道（假 IM）返回空字典。"""
        return {}

    def ext(self, name):
        """这个渠道有没有某项扩展（只飞书有的功能：ambient 旁听、task_sync 飞书任务和看板、menu 菜单、heartbeat 心跳）。
        核心只问有没有、拿到就用，不按渠道名分支；没有的渠道返回 None。"""
        return getattr(self, "ext_" + name, None)

    def owns(self, identity):
        """这个身份是不是这个渠道上的：只比较登记表键，不展开成渠道名分支。"""
        return (identity or {}).get("channel") == self.name

    def cards_on(self):
        return bool(self.caps.cards)

    def can_card(self, q):
        return self.cards_on()

    def roster_card_companion(self):
        """名单卡片发出后还要不要补一句说明。中立卡片自己带完整内容；飞书迁移期保留迁移前那句。"""
        return False

    # 发
    def reply(self, msg, text, in_thread=False, key=None):
        raise NotImplementedError

    def send(self, chat_id, text, key=None):
        raise NotImplementedError

    def send_user(self, user_id, text, key=None):
        raise NotImplementedError

    def to_origin(self, o, chat, text, key):
        """往一条记录（任务的 origin）指的会话发一句：渠道能按消息号回、又有原消息就回它，没有就往会话发（定时任务、触发器），连会话都没有就私聊主人。"""
        if o.get("message_id") and self.caps.quote_by_id:
            return self.reply({"channel": self.name, "message_id": o.get("message_id", ""), "chat_id": chat}, text, o.get("thread", False), key=key)
        if chat: return self.send(chat, text, key=key)
        return self.to_owner(text, key)

    def to_owner(self, text, key):
        """私聊主人。host.owner_post 的 None 是发出去了但没有消息 ID：这里换成 True，免得调用方当没发出去反复重发。"""
        out = self.host.owner_post(self.name, text, key)[1]
        return True if out is None else out

    def say_origin(self, o, text, key):
        """服务替自己起头的一句收尾（自动更新的回话）：有原消息回在原处，没有就私聊主人。"""
        if not o.get("message_id"): return self.host.owner_dm(self.name, text)
        return self.host.reply({"channel": self.name, "message_id": o.get("message_id", "")}, text, False, key=key)

    # 对外状态和配置（多态脱敏：bot.channels.list / configure 只经这几个方法，不在渠道目录外写渠道名）
    def status_info(self):
        """这个渠道现在的连接状态，给人看的只有连没连上和走的哪种传输。默认没连、传输空着。"""
        return {"connected": False, "transport": ""}

    def public_config(self):
        """能对外说的配置：密钥键一律不给，容器值（apps、列表）不给，只给安全标量和表示主人配没配的布尔。"""
        keys = self.secret_keys()
        out = {}
        for k, v in (self.cfg or {}).items():
            if secret_key(k, keys) or str(k).lower() in CONFIG_PATH_KEYS or isinstance(v, (dict, list, tuple, set)): continue
            if v is None or isinstance(v, (bool, int, float, str)): out[str(k)] = v
        out["ownerConfigured"] = bool(self.owner_id)
        return out

    def secret_keys(self):
        """这个渠道的密钥配置键：这些键只走 secret_kv，不写 config.json、不进 public_config。"""
        return ("secret", "token", "app_secret", "bot_secret", "api_key", "encrypt_key", "verification_token")

    def apply_configure(self, patch):
        """校验一份配置补丁，拆成要写 config.json 的 config_patch 和只交给调用方闭环保存的 secret_kv。
        patch 不是 dict、secrets 不是 dict、凭据文件写成绝对路径或含 .. 都抛 ValueError；返回 (config_patch, secret_kv, restart_required)。"""
        if not isinstance(patch, dict): raise ValueError("config patch must be an object")
        bad = unsafe_path_problems(patch)
        if bad: raise ValueError("unsafe credentials path: " + ", ".join(sorted(set(bad))))
        keys = self.secret_keys()
        config_patch, secret_kv = {}, {}
        for k, v in patch.items():
            if str(k) == "secrets":
                if not isinstance(v, dict): raise ValueError("secrets must be an object")
                for x, y in v.items():
                    if str(x).lower() in CONFIG_PATH_KEYS: config_patch[str(x)] = y
                    else: secret_kv[str(x)] = y
            elif secret_key(k, keys): secret_kv[str(k)] = v
            else: config_patch[str(k)] = v
        return config_patch, secret_kv, False

    def thinking_on(self, msg):
        return None

    def thinking_off(self, msg, handle):
        return None

    def limit(self, text):
        if self.caps.max_chars is not None and len(text) > self.caps.max_chars:
            return text[:self.caps.max_chars]
        if self.caps.max_bytes is not None:
            raw = text.encode("utf-8")
            if len(raw) > self.caps.max_bytes:
                return raw[:self.caps.max_bytes].decode("utf-8", "ignore")
        return text

    def owner_id_for_app(self, app=""):
        """这个渠道某个应用/账号下的主人编号。单账号渠道忽略 app；飞书按应用有不同的 open_id。"""
        return self.owner_id

    def _question_target(self, to):
        to = dict(to or {})
        if to.get("owner"):
            return {"user_id": self.owner_id}
        return to

    def _send_text(self, text, to, key=None):
        to = self._question_target(to)
        if to.get("chat_id"): return self.send(to.get("chat_id", ""), text, key=key)
        if to.get("user_id"): return self.send_user(to["user_id"], text, key=key)
        if self.owner_id: return self.send_user(self.owner_id, text, key=key)
        return False

    # 提问
    def ask(self, q, to, key=None):
        mid = self._send_text(question_text(q), to, key=key)
        return {"how": "text" if mid is not False else "failed", "mid": mid if isinstance(mid, str) else None, "channel": self.name}

    def resolve(self, q, mid, state_line):
        return False
