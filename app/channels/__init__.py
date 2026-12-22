"""渠道登记表：一个 IM 一行；对外的模块级入口。

Input:  bridge 加载后 bind(host, config)；实例 config.json 的 channels.<渠道名>
Output: get/known/of/name_in/has_ext/by_key/owner_default/owner_channel/event_source/channel_for_event_source/recording_roles/replay_entry/replay_role_targets/mention/owner_ref/extra_owner_ids/enabled/loops/start/tell_owner_standalone/rules_channels/lark_cli/use_lark_instance/lark_env/text_of/label、DEFAULT_CHANNEL、FEISHU/WECOM/FAKE/APP
Pos:    渠道层入口。加一个 IM 是加 CHANNELS 一行和一个 app/channels/<名字>.py；登记表里没有的名字，get/of 抛 KeyError，不悄悄退回飞书；
        只有 mention、owner_ref 例外：存量状态里可能有手写的渠道名，退回迁移前的 <@id>（known）
"""

import os
import threading

from .base import Channel, Caps, question_text, use_lark_instance, lark_env
from .feishu import FeishuChannel, lark_cli, cached_owner_ids
from .wecom import WecomChannel
from .fake import FakeChannel
from .proto_app import APP, AppChannel, app_owner_ids

FEISHU, WECOM, FAKE = "feishu", "wecom", "fake"   # 渠道名只在登记表里写字面量：别处要用名字（配置键、底层传输所在的渠道）从这里取
CHANNELS = {FEISHU: FeishuChannel, WECOM: WecomChannel, FAKE: FakeChannel, APP: AppChannel}   # 加一个 IM 就是加一行

EXTRA_OWNER_IDS = {FEISHU: cached_owner_ids, APP: app_owner_ids}   # 认得出主人“额外编号”的渠道各一项 (渠道名, 函数 root, cfg, actor → 编号列表)；没有这类编号的渠道不写

DEFAULT_CHANNEL = FEISHU   # 事件、origin、requester 没写渠道时的缺省：两种缺省里的一种，不看飞书开没开（另一种是 owner_default）

_HOST = None
_CFG = {}
_OBJECTS = {}


def bind(host, cfg=None):
    """把登记表绑到一个实例的 bridge 上。每个实例加载自己的 channels 包副本，所以这里的模块级状态不跨实例串。"""
    global _HOST, _CFG
    _HOST = host
    _CFG = cfg or {}
    _OBJECTS.clear()
    use_lark_instance(getattr(host, "ROOT", ""))   # 实例有自己的 lark-cli 配置目录（state/lark-cli/）就登记上：这个进程里起 lark-cli 都带上它


def _host():
    if _HOST is None: raise RuntimeError("channels registry is not bound")
    return _HOST


def _channel_cfg(name):
    return dict(((_CFG.get("channels") or {}).get(name)) or {})


def get(name):
    """按登记表取渠道对象；没有这个名字抛 KeyError。"""
    if name not in CHANNELS: raise KeyError(name)
    if name not in _OBJECTS:
        _OBJECTS[name] = CHANNELS[name](_host(), _channel_cfg(name))
    return _OBJECTS[name]


def of(d, default=None):
    """事件 / origin / requester 字典 → 渠道。没有 channel 字段时按今天的缺省取飞书。"""
    return get((d or {}).get("channel") or default or DEFAULT_CHANNEL)


def name_in(d):
    """一条记录（事件的 origin / requester、成员的身份）点名的渠道名：没写就是缺省渠道。只取名字、不查登记表，
    存量记录里手写的、没登记的渠道名原样给回（和迁移前的 .get("channel", "feishu") 一样）。
    不叫 name_of：那个名字留给成员的名字入口，写进字典会被成员引用的棘轮当成“存了名字”抓。"""
    return (d or {}).get("channel") or DEFAULT_CHANNEL


def has_ext(d, name):
    """一条记录点名的渠道有没有某项扩展（只飞书有的功能）。没写渠道名的不算，没登记的渠道名也不算，都不抛错：和迁移前的“== 飞书”一样。"""
    ch = known((d or {}).get("channel"))
    return bool(ch and ch.ext(name))


def by_key(key):
    """会话键 → 渠道：wx: 企微、fake: 假 IM、app: 本地协议；不带前缀的是飞书。"""
    key = key or ""
    if key.startswith("wx:"): return get(WECOM)
    if key.startswith("fake:"): return get(FAKE)
    if key.startswith("app:"): return get(APP)
    return get(FEISHU)


def key_parts(key):
    """会话键 → (渠道名, 去掉渠道前缀后的分段)。只读登记表的能力表，不用绑定的服务：命令行进程也能取。"""
    rest = key or ""
    name = DEFAULT_CHANNEL
    for n, cls in CHANNELS.items():
        prefix = cls.caps.key_prefix
        if prefix and rest.startswith(prefix):
            name, rest = n, rest[len(prefix):]
            break
    return name, (rest.split(":") if rest else [])


def label(name):
    """渠道名 → 给人看的名字（飞书 / 企微）；没登记的名字返回空串。"""
    ch = known(name)
    return ch.label if ch else ""


def known(name):
    """登记表里有这个名字才给渠道对象，没有返回 None：给存量状态里可能存着手写渠道名的调用处用。get 不变，没登记的名字照旧抛 KeyError。"""
    return get(name) if name in CHANNELS else None


def event_source(name, kind):
    """一个渠道某种入口的录制来源名。来源名是导出协议，但拼法只在渠道对象里。"""
    return get(name).event_source(kind)


def channel_for_event_source(source):
    """录制/导出的来源名 → 渠道对象。认不出来返回 None，调用方按 unknown-source 明确处理。"""
    for name, cls in CHANNELS.items():
        if source in cls.event_sources(): return get(name)
    return None


def recording_roles(source, raw):
    """录制一个来源的事件时要散列的角色 ID。来源不属于任何已登记渠道是入口接线错误，抛 KeyError 让失败露出来。"""
    ch = channel_for_event_source(source)
    if ch is None: raise KeyError(source)
    return ch.recording_roles(source, raw if isinstance(raw, dict) else {})


def replay_entry(source):
    """一个录制来源的回放入口。认不出来返回 None，回放层把它写成 unknown-source 结果。"""
    ch = channel_for_event_source(source)
    return ch.replay_entry(source) if ch else None


def replay_role_targets(source, raw):
    """一个录制来源在回放实例里的角色 ID。认不出来返回空角色，unknown-source 随后仍会明确跳过。"""
    ch = channel_for_event_source(source)
    return ch.replay_role_targets(raw if isinstance(raw, dict) else {}) if ch else {"owner": "", "bot": ""}


def mention(name, uid, user):
    """@ 一个人：登记了的渠道问渠道对象（飞书 <at user_id>，别的渠道 <@id>）。没登记的渠道名不抛 KeyError，退回迁移前的 <@id>。"""
    ch = known(name)
    return ch.mention(uid, user) if ch else f"<@{uid}>"


def owner_ref(name, app=""):
    """@ 主人：登记了的渠道问渠道对象；飞书这类多应用渠道按 app 取主人编号。没登记的渠道名退回迁移前：不是飞书的渠道，都拿企微主人的 userid 写 <@id>。"""
    ch = known(name)
    return ch.owner_ref(app) if ch else mention(name, get("wecom").owner_id, getattr(_host(), "OWNER_NAME", ""))


def owner_default():
    """主人的默认渠道：飞书开着是 feishu；否则企微开着是 wecom；否则只在 app 渠道开着时兜底到 app；都没开仍回 wecom（存量行为）。"""
    host = _host()
    if getattr(host, "FEISHU_ON", False): return FEISHU
    chans = getattr(host, "CHANNELS", None)
    if not isinstance(chans, dict): chans = ((_CFG or {}).get("channels") or {})
    if _is_on(chans, WECOM): return WECOM
    if _is_on(chans, APP): return APP
    return WECOM


def owner_channel(preferred, tries=0):
    """私聊主人实际走哪个渠道，一个都没配返回 None。逻辑就是今天 bridge_commands.owner_channel 的。
    app 只在配置里真打开时才算数：它不做成第三家轮换，飞书/企微都配好时顺序一点不变，只在两者都不可用时兜底。"""
    host = _host()
    wecom = getattr(host, "WECOM", {}) or {}
    chans = getattr(host, "CHANNELS", None)
    if not isinstance(chans, dict): chans = ((_CFG or {}).get("channels") or {})
    on = {"wecom": wecom.get("enabled") and wecom.get("owner_userid"),
          "feishu": getattr(host, "FEISHU_ON", False) and getattr(host, "OWNER_OPEN_ID", ""),
          APP: _is_on(chans, APP)}
    order = ["wecom", "feishu"] if preferred == "wecom" else ["feishu", "wecom"]
    if on[APP]: order = [APP] + order if preferred == APP else order + [APP]
    cs = [c for c in order if on[c]]
    return cs[tries % len(cs)] if cs else None


def _is_on(chans, name):
    """实例配置里这个渠道开没开：飞书缺省开，其余缺省关（bridge 的 FEISHU_ON、WECOM.enabled 和依赖检查是同一个算法）。"""
    return bool(((chans or {}).get(name) or {}).get("enabled", name == DEFAULT_CHANNEL))


def enabled():
    """实例配置里开了的渠道，顺序照配置；登记表里有而配置没写的排在后面。开没开问 _is_on。"""
    cfg = getattr(_host(), "CHANNELS", {}) or {}
    names = list(cfg)
    names += [n for n in CHANNELS if n not in names]
    return [get(name) for name in names if name in CHANNELS and _is_on(cfg, name)]


def _on():
    """开了的渠道名。假 IM 实例整个进程只走假传输：一个真渠道的线程都不起。"""
    return set() if getattr(_host(), "FAKE_ON", False) else {ch.name for ch in enabled()}


def loops():
    """开了的渠道要起的收事件循环：先各渠道收消息的，再第二类的（飞书任务事件），都按登记表的顺序（不按配置里写的先后）。
    启动日志写渠道、“一个渠道都没开”的检查都看它。"""
    live = [get(name) for name in CHANNELS if name in _on()]
    return [fn for ch in live for fn in ch.loops()] + [fn for ch in live for fn in ch.more_loops()]


def start(stopping):
    """起各开了的渠道声明的常驻线程，替换 main() 里按渠道名逐个 if 的那段：先各渠道收事件的（带停止事件），
    再只这个渠道有的功能（旁听、卡片回调、菜单；带不带停止事件由渠道说）。返回起了的线程。"""
    threads = []
    def run(fn, args):
        t = threading.Thread(target=fn, args=args, daemon=True)
        t.start()
        return t
    threads += [run(fn, (stopping,)) for fn in loops()]
    threads += [run(fn, (stopping,) if stop else ()) for ch in [get(name) for name in CHANNELS if name in _on()] for fn, stop in ch.extras()]
    return threads


def tell_owner_standalone(cfg, msg):
    """服务进程之外（定时器起的看门狗）提醒主人：不绑 bridge。按实例实际启用的渠道选（开没开问 _is_on，和 owner_default 同一规则：
    飞书开着先飞书），不看配置里残留的 owner_open_id；照登记表的顺序问哪家启用的渠道能在服务外单独发，发成了（命令行退出码 0）才返回 True。
    这家发不成（没配主人、退出码不是 0、输出坏）就试下一家启用的，都不成返回 False：看门狗不记“提醒过”，下一拍再试。"""
    chans = (cfg or {}).get("channels") or {}
    if _HOST is None: use_lark_instance(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # 按路径从实例里加载的（<实例>/channels/）：上两级就是实例目录
    return any(CHANNELS[name].tell_owner_standalone(cfg, msg) for name in CHANNELS if _is_on(chans, name))


def rules_channels(chans, tr, owner="", owner_id=""):
    """实例守则里按渠道拼的那几句（rules_size.render_rules 用）：开了的渠道各一份、按登记表的顺序，每份 (渠道类, {name, head, dm})。
    只要渠道类、不要绑定的服务，命令行里的 scaffold 也问得到；不进守则的渠道（假 IM）和没开的不算。开没开问 _is_on，和服务的 FEISHU_ON、WECOM.enabled 是同一个算法。
    tr 按要渲染的语言取文案；owner、owner_id 是主人名和主人的编号，给“给主人发私信的写法”用。"""
    out = []
    for name, cls in CHANNELS.items():
        bits = cls.rules_bits(tr, owner, owner_id) if _is_on(chans, name) else {}
        if bits: out.append((cls, bits))
    return out


def text_of(q):
    """提问的文字版（退化用）。"""
    return question_text(q)


def extra_owner_ids(root, cfg, actor):
    """主人在各登记渠道的次要身份下还能用的额外编号，认发起人时并进 actor.owner_ids_of 那一批。按登记表的顺序问 EXTRA_OWNER_IDS 里有的渠道
    （飞书：各次要应用下查到的编号缓存），没有的渠道不贡献。渠道自己读不到、写坏了按空给，这里不抛；不绑服务，命令行进程也能调。"""
    ids = set()
    for name in CHANNELS:
        fn = EXTRA_OWNER_IDS.get(name)
        if fn: ids.update(fn(root, cfg, actor))
    return sorted(ids)


def card_ui():
    """迁移期做飞书卡片界面的渠道对象；桥上的旧公开名字经它一行转发。"""
    return get("feishu")
