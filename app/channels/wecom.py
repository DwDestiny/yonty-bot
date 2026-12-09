"""企业微信渠道对象：能力表，回复、往会话发、私聊主人、thinking 流的实现。

Input:  bridge 模块（host）；底层传输是 host 上的 wecom_send（往 wecom_gateway.mjs 的 stdin 写指令）；给人看的文字取 host.tasks.tr
Output: WecomChannel
Pos:    app/channels/ 的企业微信实现。网关的 stdin 指令（thinking / reply / send）形状不变，拼在这里；
        收不收、会话键（带 wx: 前缀）、主人身份、读不了前文、钩子环境写 wecom，都从基类的能力表来；私聊的聊天 ID 就是主人 ID；
        host 上的名字全部调用时现取，测试加载后替换仍能生效
"""

import json
import re

from .base import Caps, Channel


class WecomChannel(Channel):
    name = "wecom"
    id_kind = "userid"
    caps = Caps(cards=False, card_update=False, reactions=False, typing="stream", history=False,
                quote_by_id=False, topics=False, key_prefix="wx:", addressed_only=True, fold=False,
                async_send=True, max_chars=None, max_bytes=20000, id_kind="userid")

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self.caps.max_bytes = getattr(host, "WECOM_MAX_BYTES", self.caps.max_bytes)

    @property
    def owner_id(self):
        return (getattr(self.host, "WECOM", {}) or {}).get("owner_userid", "")

    def loops(self):
        return [getattr(self.host, "wecom_loop")] if (getattr(self.host, "WECOM", {}) or {}).get("enabled") else []

    def normalize(self, raw):
        return self.host.wecom_event(raw)

    def session_key(self, msg):
        kind = "p2p" if msg.get("chat_type") == "p2p" else "grp"
        return "wx:" + kind + ":" + msg["chat_id"]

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

    def reply(self, msg, text, in_thread=False, key=None):
        """回复一条消息：空回复换一句提示、不许 @所有人、按字节截断。交给了网关、拿不到消息 ID，所以返回 None。"""
        host = self.host
        text = (text or "").strip() or host.tasks.tr("send.empty")
        text = re.sub(r"<@all>|@all\b", host.tasks.tr("send.at_all"), text)   # 不许 @所有人：换成普通文字
        host.wecom_send({"op": "reply", "msgid": msg["message_id"], "content": self.limit(text)})
        return None

    def send(self, chat_id, text, key=None):
        return self.host.wecom_send({"op": "send", "chatid": chat_id, "content": self.limit(text), "ref": key or "send"})

    def send_user(self, user_id, text, key=None):
        """私聊一个人（主人）：往它的 userid 发，内容按字节截断。"""
        return self.host.wecom_send({"op": "send", "chatid": user_id, "content": self.limit(text), "ref": key or "approve"})

    def to_origin(self, o, chat, text, key):
        """任务来源会话：企微不引用回复，一律往会话里发。"""
        return self.host.wecom_send({"op": "send", "chatid": chat, "content": self.limit(text), "ref": key})

    def say_origin(self, o, text, key):
        return self.host.wecom_send({"op": "send", "chatid": o["chat_id"], "content": self.limit(text), "ref": key})

    def thinking_on(self, msg):
        return self.host.wecom_send({"op": "thinking", "msgid": msg["message_id"]})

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
