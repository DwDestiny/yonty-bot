"""飞书渠道对象：能力表，回复、往会话发、私聊主人、表情回应的实现。

Input:  bridge 模块（host）；底层传输是 host 上的 lark、_lark_post、react、unreact（起 lark-cli 的只有那里）；给人看的文字取 host.tasks.tr
Output: FeishuChannel
Pos:    app/channels/ 的飞书实现。host.reply、session_key、is_owner、should_handle 是一行转发，落到这里（收不收、会话键、主人身份从基类的能力表来）；
        host 上的名字全部调用时现取，测试加载后替换仍能生效。读前文的实现还在 host.fetch_context（静默兜底棘轮登记着那个位置），这里只转发。
        往任务来源会话发（to_origin）仍经 host.reply：那是测试和假 IM 替换的公开入口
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

    def is_owner(self, msg):
        return msg.get("sender_id") == self.owner_id   # 迁移前 bridge_turns.is_owner 的飞书分支原样

    def fetch_context(self, msg, session):
        return self.host.fetch_context(msg, session)

    def user_name(self, user_id):
        return self.host.sender_name(user_id)

    def mention(self, user_id, name):
        return f'<at user_id="{user_id}">{name}</at>'

    def chat_is_private(self, chat_id):
        return bool(self.host._p2p(chat_id))

    def _text(self, text):
        """飞书回复的正文：空回复换一句提示、不许 @所有人、超长截断（提示接在截断处后面）。"""
        host = self.host
        text = text.strip() or host.tasks.tr("send.empty")
        text = host.no_at_all(text)
        if len(text) > host.MAX_REPLY_CHARS: text = text[:host.MAX_REPLY_CHARS] + "\n\n" + host.tasks.tr("send.too_long")
        return text

    def reply(self, msg, text, in_thread=False, key=None):
        host, text = self.host, self._text(text)
        if msg.get("reply_chat"):   # 5.0：卡片按钮合成的事件没有真消息 ID（card-xxx），回不了“回复”，按聊天 ID 发
            return host._lark_post(["im", "+messages-send", "--as", "bot", "--chat-id", msg["reply_chat"], "--markdown", "-",
                                    "--idempotency-key", ("fcb-" + (key or "") + msg["message_id"])[:50]], text)
        args = ["im", "+messages-reply", "--as", "bot", "--message-id", msg["message_id"], "--markdown", "-",
                "--idempotency-key", ("fcb-" + (key or "") + msg["message_id"])[:50]]
        if in_thread: args.append("--reply-in-thread")
        return host._lark_post(args, text)

    def to_origin(self, o, chat, text, key):
        """任务来源会话：有原消息引用回复它（原消息在话题里就回在话题里）；没有原消息按聊天发，连聊天都没有就私聊主人。"""
        if o.get("message_id"):
            return self.host.reply({"channel": self.name, "message_id": o["message_id"], "chat_id": chat}, text, o.get("thread", False), key=key)
        if not chat: return self.host.owner_post(self.name, text, key)[1]
        return self.host.reply({"channel": self.name, "message_id": "", "reply_chat": chat, "chat_id": chat}, text, False, key=key)

    def send(self, chat_id, text, key=None):
        args = ["im", "+messages-send", "--as", "bot", "--chat-id", chat_id, "--markdown", "-"]
        if key: args += ["--idempotency-key", ("fcb-" + key)[:50]]
        return self.host._lark_post(args, text)

    def send_user(self, user_id, text, key=None):
        """私聊一个人（主人）：--user-id 发；key 是重发不重复的幂等键。返回值约定同 host.owner_post 的第二个值。"""
        args = ["im", "+messages-send", "--as", "bot", "--user-id", user_id, "--markdown", "-"] + (["--idempotency-key", ("fcb-" + key)[:50]] if key else [])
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
