"""飞书渠道对象：能力表和桥接期的方法。

Input:  bridge 模块（host）；lark-cli 收发仍由 host 上现有公开函数完成
Output: FeishuChannel
Pos:    app/channels/ 的飞书实现。MR1 只登记能力、不改调用处；发送实现暂时委托 host，后续合并请求再把实现搬进来
"""

from .base import Caps, Channel


class FeishuChannel(Channel):
    name = "feishu"
    id_kind = "open_id"
    caps = Caps(cards=True, card_update=True, reactions=True, typing="reaction", history=True,
                quote_by_id=True, topics=True, key_prefix="", addressed_only=False, fold=True,
                async_send=False, max_chars=18000, max_bytes=None, id_kind="open_id")

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self.caps.max_chars = getattr(host, "MAX_REPLY_CHARS", self.caps.max_chars)

    @property
    def owner_id(self):
        return getattr(self.host, "OWNER_OPEN_ID", "")

    def loops(self):
        return [getattr(self.host, "feishu_loop")] if getattr(self.host, "FEISHU_ON", False) else []

    def normalize(self, raw):
        if raw is None: return None
        return dict(raw, channel=self.name)

    def session_key(self, msg):
        if msg.get("chat_type") == "p2p": return "p2p:" + msg["chat_id"]
        if msg.get("thread_id") and msg.get("root_id"):
            return "grp:" + msg["chat_id"] + ":" + msg["thread_id"]
        return "grp:" + msg["chat_id"]

    def fetch_context(self, msg, session):
        return self.host.fetch_context(msg, session)

    def user_name(self, user_id):
        return self.host.sender_name(user_id)

    def mention(self, user_id, name):
        return f'<at user_id="{user_id}">{name}</at>'

    def chat_is_private(self, chat_id):
        return bool(self.host._p2p(chat_id))

    def reply(self, msg, text, in_thread=False, key=None):
        return self.host.reply(msg, text, in_thread, key=key)

    def send(self, chat_id, text, key=None):
        args = ["im", "+messages-send", "--as", "bot", "--chat-id", chat_id, "--markdown", "-"]
        if key: args += ["--idempotency-key", ("fcb-" + str(key))[:50]]
        return self.host._lark_post(args, text)

    def send_user(self, user_id, text, key=None):
        args = ["im", "+messages-send", "--as", "bot", "--user-id", user_id, "--markdown", "-"]
        if key: args += ["--idempotency-key", ("fcb-" + str(key))[:50]]
        return self.host._lark_post(args, text)

    def thinking_on(self, msg):
        return self.host.react(msg["message_id"])

    def thinking_off(self, msg, handle):
        return self.host.unreact(msg["message_id"], handle)

    def limit(self, text):
        return self.host.no_at_all(text)

    def _card(self, q, state_line=""):
        body = [{"tag": "markdown", "content": "\n".join(q.get("body") or []) or " "}]
        if state_line: body.append({"tag": "markdown", "content": "**" + state_line + "**"})
        if not state_line:
            body += self.host.btn_rows([self.host.card_btn(x.get("label", ""), x.get("value") or {}, x.get("kind") or "default")
                                        for x in q.get("options") or []])
        if q.get("hint"): body.append({"tag": "markdown", "content": q["hint"], "text_size": "notation"})
        template = {"info": "blue", "warn": "orange", "ok": "green", "danger": "red", "neutral": "grey"}.get(q.get("tone"), "blue")
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": q.get("title", "")}, "template": template},
                "body": {"elements": body}}

    def ask(self, q, to, key=None):
        to = self._question_target(to)
        if self.caps.cards and self.host.cards_on():
            mid = self.host.card_send(self._card(q), open_id=to.get("user_id"), chat_id=to.get("chat_id"))
            if mid: return {"how": "card", "mid": mid, "channel": self.name}
        return super().ask(q, to, key=key)

    def resolve(self, q, mid, state_line):
        if not self.caps.card_update: return False
        return bool(self.host.card_update(mid, self._card(q, state_line)))

    def ext_ambient(self):
        return True

    def ext_task_sync(self):
        return True

    def ext_menu(self):
        return True

    def ext_heartbeat(self):
        return True
