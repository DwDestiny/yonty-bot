"""企业微信渠道对象：能力表和桥接期的方法。

Input:  bridge 模块（host）；wecom_gateway.mjs 的 stdin/stdout 指令形状不变
Output: WecomChannel
Pos:    app/channels/ 的企业微信实现。MR1 只登记能力、不改调用处；发送实现暂时委托 host，后续合并请求再搬进来
"""

import json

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

    def addressed_to_bot(self, msg):
        return bool(msg.get("content") or msg.get("files"))

    def fetch_context(self, msg, session):
        return [], msg.get("quoted")

    def user_name(self, user_id):
        return str(user_id)

    def chat_is_private(self, chat_id):
        return bool(chat_id)

    def reply(self, msg, text, in_thread=False, key=None):
        return self.host.wecom_reply(msg, text)

    def send(self, chat_id, text, key=None):
        return self.host.wecom_send({"op": "send", "chatid": chat_id, "content": self.host.wecom_trim(text), "ref": key or "send"})

    def send_user(self, user_id, text, key=None):
        return self.send(user_id, text, key=key)

    def thinking_on(self, msg):
        return self.host.wecom_send({"op": "thinking", "msgid": msg["message_id"]})

    def thinking_off(self, msg, handle):
        return None

    def limit(self, text):
        return self.host.wecom_trim(text)

    def send_result(self, ref, ok=True, error=""):
        ev = {"type": "sent", "ref": ref, "ok": ok}
        if error: ev["error"] = error
        return self.host.wecom_sent(ev)
