"""企业微信渠道对象：能力表，回复、往会话发、私聊主人、thinking 流与真流式回复，以及不在服务里的提醒。

Input:  bridge 模块（host）；底层传输是 host 上的 wecom_send（往 wecom_gateway.mjs 的 stdin 写指令）；给人看的文字取 host.tasks.tr；
        不在服务里的看门狗只拿实例配置（channels.wecom.owner_userid），起 wecom-cli
Output: WecomChannel、WecomStream、事件来源和回放入口、wecom_cli、standalone_log
Pos:    app/channels/ 的企业微信实现。网关的 stdin 指令（thinking / stream_push / reply / send）形状不变，拼在这里；
        收不收、会话键（带 wx: 前缀）、主人身份、读不了前文、钩子环境写 wecom，都从基类的能力表来；私聊的聊天 ID 就是主人 ID；
        host 上的名字全部调用时现取，测试加载后替换仍能生效。
        流式回复走 thinking 打开的同一流：stream_push 推累积增量，reply 一次写最终全文收尾（finished=true）；
        网关不在或配置 stream_reply 关掉时 stream_reply 返回 None，退回整条 reply。
        附件：网关把触发消息自己的下好随消息带来；被引用的那条只有文字，带附件也取不到，走基类的默认做法（写一句说明，让人把文件直接发来）。
        按名字起 wecom-cli 的只有本模块的 wecom_cli 一处（实际起在 base.im_cli）：只有不在服务里的看门狗（tell_owner_standalone）用它
"""

import importlib.util
import json
import os
import re
import sys
import time

from .base import Caps, Channel, im_cli


def wecom_cli(args, stdin=None, timeout=60):
    """起一条真 wecom-cli 命令，按名字起它的入口只有这里（实际起在 base.im_cli）：服务里的发送走网关的 stdin，
    只有服务不在时的看门狗（单独的进程，没有 bridge）用它。"""
    return im_cli("wecom-cli", args, stdin, timeout)


def standalone_log(cfg, key, **kw):
    """服务外的提醒发不成时记一条日志：看门狗是单独的进程，没有 bridge 和 logger，按路径取实例的 i18n.py（和 channels/ 放在一起）、
    照实例配置的语言翻一句写到 stderr（定时器单元把它收进日志）。"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "i18n.py")
    spec = importlib.util.spec_from_file_location("fcb_i18n_channels_wecom", path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    print(m.tr(m.language(cfg), key, **kw), file=sys.stderr, flush=True)


class WecomStream:
    """一条企业微信流式回复：thinking 已打开流，push 推累积文本，finish 用一条 reply 写最终全文收尾。
    网关进程不在时不会创建；任何一步发送失败就标记 failed，调用方退回原有整条回复。"""

    THROTTLE_SECONDS, THROTTLE_CHARS = 0.4, 80

    def __init__(self, channel, msg, in_thread=False):
        self.channel, self.msg, self.in_thread = channel, msg, in_thread
        self.host = channel.host
        self.msgid = self.message_id = msg.get("message_id") or ""
        self.started = self.closed = self.failed = self.final_complete = False
        self.text, self.last_push, self.raw_len = "", float("-inf"), 0

    def push(self, text, force=False):
        """推一段累积文本：清洗 @所有人、按字节上限截断、去重；节流到约 0.4 秒或新增 80 字才发。"""
        text = text or ""
        if self.failed or self.closed or not text: return not self.failed
        visible = self.channel._format(text)
        if not visible: return not self.failed
        now = time.monotonic()
        if not force and now - self.last_push < self.THROTTLE_SECONDS and len(visible) - self.raw_len < self.THROTTLE_CHARS:
            return True
        self.raw_len = len(visible)
        if visible == self.text: return True
        if not self.host.wecom_send({"op": "stream_push", "msgid": self.msgid, "content": visible}):
            self.failed = True
            return False
        self.text, self.last_push, self.started = visible, now, True
        return True

    def finish(self, result):
        """最终回复按 reply() 同一套规则处理，发一条 reply 结束流；成功返回 True，调用方不再另发整条回复。"""
        if self.failed or self.closed: return False
        final = self.channel._format(result, empty=True)
        if not self.host.wecom_send({"op": "reply", "msgid": self.msgid, "content": final}):
            self.failed = True
            return False
        self.text, self.started, self.closed, self.final_complete = final, True, True, True
        return True

    def abort(self):
        """这一轮中止/出错：只标记关闭，不提前耗掉原消息的流式帧；后续的 reply 或收尾消息还能用同一 msgid 送出。"""
        if self.started and not self.closed:
            self.closed = True
        return bool(self.closed)


class WecomChannel(Channel):
    name = "wecom"
    id_kind = "userid"
    caps = Caps(cards=False, card_update=False, reactions=False, typing="stream", history=False,
                quote_by_id=False, topics=False, key_prefix="wx:", addressed_only=True, fold=False,
                async_send=True, max_chars=None, max_bytes=20000, id_kind="userid")

    rules_section = "channel-wecom.md"   # 实例守则里只企微有的一节：读不了前文、引用回复怎么认

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self.caps.max_bytes = getattr(host, "WECOM_MAX_BYTES", self.caps.max_bytes)

    @classmethod
    def rules_bits(cls, tr, owner="", owner_id=""):
        return {"name": tr("channel.wecom"), "head": tr("head.wecom"), "dm": tr("dm_wecom", owner=owner)}

    @property
    def owner_id(self):
        return (getattr(self.host, "WECOM", {}) or {}).get("owner_userid", "")

    def loops(self):
        return [getattr(self.host, "wecom_loop")] if (getattr(self.host, "WECOM", {}) or {}).get("enabled") else []

    # 对外状态和配置：owner_userid 只给“配没配”，不把主人的企微编号给出去
    WECOM_SAFE_KEYS = ("enabled", "stream_reply", "owner_userid", "credentials", "transport")

    def secret_keys(self):
        return tuple(dict.fromkeys(super().secret_keys() + ("bot_secret",)))

    def status_info(self):
        return {"connected": bool((getattr(self.host, "WECOM", {}) or {}).get("enabled")), "transport": "gateway"}

    def public_config(self):
        return {"enabled": bool((getattr(self.host, "WECOM", {}) or {}).get("enabled")),
                "stream_reply": bool(self.cfg.get("stream_reply", True)), "ownerConfigured": bool(self.owner_id)}

    def apply_configure(self, patch):
        """白名单校验：只受理开关、流式和主人编号；密钥归 secret_kv，由调用方闭环保存，不写进 config.json。"""
        cfg, secrets, _ = super().apply_configure(patch)
        extra = [k for k in cfg if k not in self.WECOM_SAFE_KEYS]
        if extra: raise ValueError("unsupported wecom config key: " + ", ".join(sorted(extra)))
        return cfg, secrets, bool(secrets) or "enabled" in cfg

    def normalize(self, raw):
        return self.host.wecom_event(raw)

    @classmethod
    def event_sources(cls):
        """企微网关消息的录制来源名就是渠道名；没有 lark/cli 这类传输变体。"""
        return {cls.name: "message"}

    def replay_entry(self, source):
        return self.host.wecom_message_event if source in type(self).event_sources() else None

    def session_key(self, msg):
        kind = "p2p" if msg.get("chat_type") == "p2p" else "grp"
        return "wx:" + kind + ":" + (msg.get("chat_id") or "")

    def owner_session_chat(self):
        return self.owner_id   # 企微私聊的聊天 ID 就是 userid

    def addressed_to_bot(self, msg):
        return bool(msg.get("content") or msg.get("files"))

    def fetch_context(self, msg, session):
        return [], msg.get("quoted")

    def user_name(self, user_id):
        return str(user_id)

    def chat_is_private(self, chat_id):
        return bool(chat_id)

    def _format(self, text, empty=False):
        """回复正文的统一处理：空回复换提示（收尾时）、不许 @所有人、按字节截断。"""
        host = self.host
        text = text or ""
        if empty: text = text.strip() or host.tasks.tr("send.empty")
        text = re.sub(r"<@all>|@all\b", host.tasks.tr("send.at_all"), text)   # 不许 @所有人：换成普通文字
        return self.limit(text)

    def reply(self, msg, text, in_thread=False, key=None):
        """回复一条消息：空回复换一句提示、不许 @所有人、按字节截断。交给了网关、拿不到消息 ID，所以返回 None。"""
        self.host.wecom_send({"op": "reply", "msgid": msg.get("message_id", ""), "content": self._format(text, empty=True)})
        return None

    def stream_reply(self, msg, in_thread=False):
        """这条消息能不能用企微真流式回复。开关关掉、没有消息 ID 或网关进程不在都返回 None，调用方走原有 reply()。"""
        host = self.host
        if not self.cfg.get("stream_reply", True): return None
        if not msg or not msg.get("message_id"): return None
        if hasattr(host, "wecom_proc"):
            proc = host.wecom_proc
            poll = getattr(proc, "poll", None)
            running = proc is not None and callable(poll) and poll() is None
        else:
            # 没有进程句柄的测试/假传输：渠道启用且 wecom_send 可用时才走流式
            running = bool(self.cfg.get("enabled")) and callable(getattr(host, "wecom_send", None))
        if not running: return None
        return WecomStream(self, msg, in_thread)

    def send(self, chat_id, text, key=None):
        return self.host.wecom_send({"op": "send", "chatid": chat_id, "content": self.limit(text), "ref": key or "send"})

    def send_user(self, user_id, text, key=None):
        """私聊一个人（主人）：往它的 userid 发，内容按字节截断。"""
        return self.host.wecom_send({"op": "send", "chatid": user_id, "content": self.limit(text), "ref": key or "approve"})

    def to_origin(self, o, chat, text, key):
        """任务来源会话：企微不引用回复，一律往会话里发；连会话都没有就私聊主人。"""
        if not chat: return self.to_owner(text, key)
        return self.host.wecom_send({"op": "send", "chatid": chat, "content": self.limit(text), "ref": key})

    def say_origin(self, o, text, key):
        if not o.get("chat_id"): return self.host.owner_dm(self.name, text)
        return self.host.wecom_send({"op": "send", "chatid": o.get("chat_id", ""), "content": self.limit(text), "ref": key})

    def thinking_on(self, msg):
        return self.host.wecom_send({"op": "thinking", "msgid": msg.get("message_id", "")})

    def thinking_off(self, msg, handle):
        return None

    def limit(self, text):
        """按字节截断（网关的 Markdown 上限），留 200 字节给提示。"""
        host = self.host
        b = text.encode("utf-8")
        if len(b) <= host.WECOM_MAX_BYTES: return text
        return b[:host.WECOM_MAX_BYTES - 200].decode("utf-8", "ignore") + "\n\n" + host.tasks.tr("send.too_long")

    def send_result(self, ref, ok=True, error=""):
        ev = {"type": "sent", "ref": ref, "ok": ok}
        if error: ev["error"] = error
        return self.host.wecom_sent(ev)

    @classmethod
    def tell_owner_standalone(cls, cfg, msg):
        """服务进程不在时提醒主人（定时器起的看门狗）：网关随服务一起停了，改起 wecom-cli 以机器人身份往主人的单聊发一条 markdown。
        机器人只能主动发给最近有过往来的会话（docs/wecom.md 第 3 节）：先查和主人的单聊在不在，在才发。
        没配主人、单聊不在列表里返回 False；发出去了（wecom-cli 退出码 0）才返回 True，不然看门狗记成“提醒过”，下一拍就不重试了。
        列会话的输出不是 JSON（命令失败、输出坏了）：记一条日志，当作这次发不出去，返回 False，不把看门狗带崩。"""
        uid = (((cfg or {}).get("channels") or {}).get(cls.name) or {}).get("owner_userid")
        if not uid: return False
        broken = False
        try:
            listed = json.loads(wecom_cli(["message", "aibot", "sessions", "list"]).stdout)
            sessions = listed.get("sessions") if isinstance(listed, dict) else None
        except (TypeError, ValueError):
            standalone_log(cfg, "standalone.bad_output", tool="wecom-cli")   # 原因写进日志；下面照常返回“没发出去”
            broken = True
        if broken: return False
        if not [s for s in sessions or [] if s.get("chat_type") == "single" and s.get("chat_id") == uid]: return False
        body = {"chat_id": uid, "markdown": {"content": msg}}
        return wecom_cli(["message", "aibot", "send", "--json", json.dumps(body, ensure_ascii=False)]).returncode == 0
