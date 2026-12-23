"""原生 app 渠道：本地协议（app/proto.py）的精确增量、非流式回复和不外推的静默轮。

Input:  bridge 模块（host）、config.json 的 channels.app；app/proto.py 注入的事件发布器（bind_emitter）和历史写入（bind_history），
        两者都是运行时注入接口，由 #385 第二波本地协议服务端（app/proto.py）在启动时绑定；
        静默标记问实例的 team 模块（和收尾判定同一个正则，拿不到时按同目录的 team.py 取一次）
Output: APP、AppChannel、app_owner_ids、app_loop、AppReplyStream
        事件形状（emitter(ev)）：{"type": "bot.message.delta"|"bot.message.final", "channel": "app", "turnId", "msgSeq",
        "inThread", "messageId", "mode": "append"|"replace", "delta"|"text", "chatId"|"userId", "aborted"?}
        history(rec) 收同一份收尾记录：{"turnId", "msgSeq", "messageId", "text", "channel", "at"}
Pos:    app/channels/ 的原生渠道。纯 app 实例（没配飞书/企微）靠 loops() 的常驻循环通过启动检查，owner_default/owner_channel 兜底到 app；
        文本只会变长时发 append，改写成别的发 replace（客户端整段替换，不叠字）；静默轮零事件，已经推过再撤稿发清屏，客户端不会留半截话。
        没绑发布器（没有 proto 客户端在线）时绝不误报已送达：单向投递（reply/send/send_user）返回 False、权限提问返回
        {"how": "failed", "mid": None, "channel": "app"}（对齐 Channel.ask 与 bridge_perms 的 ans.get("how") 契约），并各打一条告警；
        stream_reply 在未绑发布器或配置 stream_reply=false 时返回 None，让上层退回整条 reply()。
"""

import importlib.util
import itertools
import logging
import os
import sys
import threading
import time

from .base import Caps, Channel

APP = "app"
APP_SAFE_KEYS = ("enabled", "owner_id", "stream_reply")
_SEQ_MAX = 512   # 普通轮（turn_id）的序号计数器最多留这么多，超了淘汰最老的
_PERSIST_SEQ_PREFIXES = ("send:", "user:")   # 跨轮复用的会话键：序号只增不减，永不淘汰


def app_owner_ids(root, cfg, actor):
    """主人在 app 渠道上的编号：渠道开着才认，没配 owner_id 就按缺省 app_owner。只读配置，不绑服务，命令行进程也调得好。
    关着的 app 不贡献任何编号：缺省的 app_owner 不能凭空进 actor.owner_ids_of，否则没装客户端的实例会把陌生人当主人。"""
    app = ((cfg or {}).get("channels") or {}).get(APP) or {}
    if not bool(app.get("enabled")): return []
    return [str(app.get("owner_id") or "app_owner")]


def _team_silent(host):
    """静默标记的正则：先用 host 上绑好的 team（和收尾判定同一个）；测试里拿桩 host 时按同目录的 team.py 取一次。
    team.py 在同目录的上一级（实例根/app 目录）；按文件身份缓存，和别的模块加载 team 的方式一致。"""
    mod = getattr(host, "team", None)
    pat = getattr(mod, "SILENT", None) if mod is not None else None
    if pat is not None: return pat
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "team.py")
    st = os.stat(path)
    key = "yb_proto_team:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    mod = sys.modules.get(key)
    if mod is None:
        spec = importlib.util.spec_from_file_location(key, path)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); sys.modules[key] = mod
    return mod.SILENT


def app_loop(stopping):
    """app 渠道的收消息线程在 app/proto.py 的套接字里；这里是一个轻量常驻循环，让纯 app 实例通过 bridge 的渠道启动检查。
    stopping 置位就退出，和其他渠道的收事件线程同一个约定。"""
    while not stopping.wait(5): continue


class AppReplyStream:
    """一轮的增量流：按 (turnId, msgSeq) 发 append/replace，收尾发 final；静默轮不往外吐字。"""

    def __init__(self, channel, msg, in_thread=False, msg_seq=1):
        self.channel, self.msg = channel, dict(msg or {})
        self.in_thread = bool(in_thread)
        self.turn_id = self.msg.get("turn_id") or self.msg.get("message_id") or ""
        self.msg_seq = int(msg_seq or 1)
        self.message_id = self.channel.msg_id(self.turn_id, self.msg_seq)
        self.prev_text, self.started, self.closed, self.final_complete = "", False, False, False

    def _send(self, kind, **fields):
        ev = {"type": kind, "channel": self.channel.name, "turnId": self.turn_id, "msgSeq": self.msg_seq,
              "inThread": self.in_thread, "messageId": self.message_id}
        ev.update(fields)
        self.channel.publish(ev)

    def _silent(self, text):
        return not str(text or "").strip() or self.channel.silent(text)

    def _grow(self, text):
        """推一段文本：比上一版长（前缀没变）发 append，改写发 replace；两种都不重发已经推过的全文。"""
        if text.startswith(self.prev_text):
            self._send("bot.message.delta", mode="append", delta=text[len(self.prev_text):])
        else:
            self._send("bot.message.delta", mode="replace", text=text)
        self.prev_text, self.started = text, True

    def _clear(self):
        self._send("bot.message.delta", mode="replace", text="")
        self._send("bot.message.final", text="", aborted=True)

    def push(self, text, force=False):
        """推一段累积文本：空串、和上一版一样、静默标记都不发。返回 False 只在已经收尾之后。"""
        text = str(text or "")
        if self.closed: return False
        if not text or text == self.prev_text or self._silent(text): return True
        self._grow(text)
        return True

    def finish(self, result):
        """收尾：静默/空结果时，推过就发清屏，没推过（6.8.0 静默机轮）就零发射；否则补最后一条增量、发 final、记 history。
        没绑发布器（直接构造的流）时告警并返回 False，绝不把没离开进程的内容报成已送达的 messageId。"""
        if self.closed: return False
        result = str(result or "")
        if self.channel._emitter is None:
            self.channel._warn("app channel message %r not delivered: protocol emitter not bound (no app client online)",
                               self.message_id)
            self.closed = True
            return False
        if self._silent(result):
            if self.started: self._clear()
            self.closed = True
            return True
        if result != self.prev_text: self._grow(result)
        self._send("bot.message.final", text=result)
        self.channel.note_history(self.turn_id, self.msg_seq, self.message_id, result)
        self.final_complete = self.closed = True
        return self.message_id

    def abort(self):
        """这一轮中止/出错：推过就发清屏再关，没推过就静默关掉，不留半截话。"""
        if self.closed: return True
        if self.started: self._clear()
        self.closed = True
        return True


class AppChannel(Channel):
    name = APP
    caps = Caps(cards=True, card_update=True, reactions=False, typing="none", history=False, quote_by_id=True,
                topics=False, key_prefix="app:", addressed_only=False, local_proto=True)

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self._emitter = self._history_fn = None
        self._silent_pat = None
        self._cond = threading.Condition()  # 串行保护 _next_seq 的查找、计数、淘汰和高水位记录
        self._seqs, self._seq_hi = {}, {}   # 普通轮：turn_id -> count；被淘汰的键 -> 已经发到的高水位
        self._persistent_seqs = {}          # send:<chat>/user:<user>：每键一个计数器，永不淘汰
        self.events, self.history = [], []

    @property
    def owner_id(self):
        return str(self.cfg.get("owner_id") or "app_owner")

    @classmethod
    def rules_bits(cls, tr, owner="", owner_id=""):
        """进实例守则的三句：纯 app 实例（飞书、企微都关）也要能渲染出守则，否则 scaffold 不给生成实例。"""
        return {"name": tr("channel.app"), "head": tr("head.app"), "dm": tr("dm_app")}

    # 接线：app/proto.py 在服务起来时注入事件发布器与历史写入
    def bind_emitter(self, fn):
        self._emitter = fn if callable(fn) else None
        return self

    def bind_history(self, fn):
        self._history_fn = fn if callable(fn) else None
        return self

    def publish(self, ev):
        """发一条协议事件：绑了发布器就交给它；没绑（测试、命令行）记进内存缓冲，有上限，不往别处写。"""
        if self._emitter is not None: return self._emitter(ev)
        self.events.append(dict(ev))
        del self.events[:-200]
        return True

    def note_history(self, turn_id, msg_seq, message_id, text):
        rec = {"turnId": turn_id, "msgSeq": msg_seq, "messageId": message_id, "text": str(text or ""),
               "channel": self.name, "at": time.time()}
        if self._history_fn is not None: return self._history_fn(rec)
        self.history.append(rec)
        del self.history[:-200]
        return True

    def silent(self, text):
        if self._silent_pat is None: self._silent_pat = _team_silent(self.host)
        return bool(self._silent_pat.match(str(text or "")))

    def msg_id(self, turn_id, msg_seq):
        return "{}_{}_{}".format(self.name, turn_id or "turn", msg_seq)

    def _warn(self, msg, *args):
        """告警统一走一处：host 上有 log 就用它（和别的渠道一样），桩 host 没有时退回标准 logging，不把话吞掉。"""
        log = getattr(self.host, "log", None) or logging.getLogger("bridge")
        log.warning(msg, *args)

    def _next_seq(self, turn_id):
        """一轮消息的序号：普通轮从 1 起（同一轮再来一条接着数），send:/user: 这些跨轮复用的会话键单独记、永不淘汰。
        普通轮计数超 512 时淘汰最老的键，但记下它的高水位：老轮再来一条也不会重发 msgSeq 1 被客户端按幂等丢掉。
        并发：查找、计数、淘汰和高水位记录全部在 self._cond 内原子完成，不依赖 host.lock（host 是空桩也安全）；
        满表并发淘汰零异常，同轮严格递增、全新轮必从 1 起，且绝不淘汰当前 key。"""
        key = str(turn_id or "")
        with self._cond:
            if key.startswith(_PERSIST_SEQ_PREFIXES):
                return next(self._persistent_seqs.setdefault(key, itertools.count(1)))
            counter = self._seqs.get(key)
            if counter is None:
                counter = self._seqs.setdefault(key, itertools.count(self._seq_hi.get(key, 0) + 1))
                self._seq_hi.pop(key, None)
            n = next(counter)
            if len(self._seqs) > _SEQ_MAX:
                old = next(iter(self._seqs), None)
                if old == key: old = next((k for k in self._seqs if k != key), None)
                if old is not None:
                    evicted = self._seqs.pop(old, None)
                    if evicted is not None: self._seq_hi[old] = next(evicted) - 1
                if len(self._seq_hi) > _SEQ_MAX:
                    hi_old = next(iter(self._seq_hi), None)
                    self._seq_hi.pop(hi_old, None)
            return n

    def loops(self):
        return [app_loop]

    def stream_reply(self, msg, in_thread=False):
        """配置关掉流式或没绑协议发布器时返回 None，让上层走整条 reply()（进而返回 False 并告警）。"""
        if self.cfg.get("stream_reply", True) is False or self._emitter is None:
            return None
        msg = dict(msg or {})
        turn = msg.get("turn_id") or msg.get("message_id") or ""
        return AppReplyStream(self, msg, in_thread, self._next_seq(turn))

    def _one_way(self, turn_id, text, in_thread=False, **where):
        """不走增量的回话（斜杠命令、成员回报、定时投递）：按 (turnId, msgSeq) 发一条 final 并记 history。
        没绑发布器（没有 proto 客户端在线）时只进内存缓冲、打一条告警，返回 False：上层 owner_post 据此判“没送到”，不误报已送达。"""
        seq = self._next_seq(turn_id)
        mid = self.msg_id(turn_id, seq)
        ev = {"type": "bot.message.final", "channel": self.name, "turnId": turn_id, "msgSeq": seq,
              "inThread": bool(in_thread), "text": str(text or ""), "messageId": mid}
        ev.update(where)
        self.publish(ev)
        self.note_history(turn_id, seq, mid, text)
        if self._emitter is None:
            self._warn("app channel message %r not delivered: protocol emitter not bound (no app client online)", mid)
            return False
        return mid

    def reply(self, msg, text, in_thread=False, key=None):
        msg = dict(msg or {})
        return self._one_way(msg.get("turn_id") or msg.get("message_id") or "", text, in_thread)

    def send(self, chat_id, text, key=None):
        return self._one_way("send:" + str(chat_id or ""), text, chatId=str(chat_id or ""))

    def send_user(self, user_id, text, key=None):
        return self._one_way("user:" + str(user_id or ""), text, userId=str(user_id or ""))

    def ask(self, q, to, key=None):
        """本地协议里权限确认是客户端自己的卡片：给出卡片号，不走文字提问。
        没绑发布器（没有 proto 客户端在线）时打告警并返回 {"how": "failed", "mid": None, "channel": self.name}：
        Channel.ask 的契约和调用方 bridge_perms 的 ans.get("how") 都按字典读，返回 False 会抛 AttributeError，也绝不误报已送达。"""
        if self._emitter is None:
            self._warn("app channel permission question %r not delivered: protocol emitter not bound (no app client online)",
                       (q or {}).get("id", ""))
            return {"how": "failed", "mid": None, "channel": self.name}
        return {"how": "card", "mid": "app_perm_" + str((q or {}).get("id", "")), "channel": self.name}

    def resolve(self, q, mid, state_line):
        """卡片状态由客户端自己更新：认领了就不必再发纯文本兜底，也不会因超时重复发一遍。"""
        return True

    def status_info(self):
        return {"connected": bool(self.cfg.get("enabled", False)), "transport": "proto"}

    def public_config(self):
        out = super().public_config()
        out.pop("owner_id", None)
        return out

    def apply_configure(self, patch):
        cfg, secrets, _ = super().apply_configure(patch)
        extra = [k for k in cfg if k not in APP_SAFE_KEYS]
        if extra: raise ValueError("unsupported app config key: " + ", ".join(sorted(extra)) + "; allowed: " + ", ".join(sorted(APP_SAFE_KEYS)))
        return cfg, secrets, "enabled" in cfg
