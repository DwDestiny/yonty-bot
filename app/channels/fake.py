"""假 IM 渠道：不连网、不起线程，收消息和点卡片都走 bridge 的公开入口。

Input:  bridge 模块（host）、config.json 的 channels.fake；receive(text, …) 和 click(mid, …)
Output: 内存 outbox() 里的中立发送记录；receive 拼出的消息进 host.dispatch，click 拼出的点击进 host.card_handle
Pos:    新验收和验证 skill 用的内置渠道。能力从配置读，测试可当场改 caps；不依赖 lark-cli、node 或真 IM
"""

import json
import time
import uuid

from .base import Caps, Channel
from .testing import Transport


class FakeCardStream:
    """假 IM 的流式卡片：和真渠道同一组入口，开、改、关都记进 outbox 供验证核对。"""

    def __init__(self, channel, msg, in_thread=False):
        self.channel, self.msg, self.in_thread = channel, msg, in_thread
        self.stream_id = "fake_stream_" + uuid.uuid4().hex[:8]
        self.message_id = ""
        self.started = self.closed = self.failed = self.final_complete = False
        self.text = ""

    def _start(self):
        if self.started or self.failed: return not self.failed
        if not self.channel._would_send():
            self.failed = True
            return False
        self.started = True
        self.message_id = self.channel._mid()
        self.channel._entry("stream_start", self.msg.get("chat_id", ""), "", None,
                            chat_id=self.msg.get("chat_id", ""), message_id=self.message_id,
                            in_reply_to=self.msg.get("message_id", ""), in_thread=bool(self.in_thread),
                            stream_id=self.stream_id)
        return True

    def push(self, text, force=False):
        text = text or ""
        if self.failed or self.closed or not text: return not self.failed
        if not self._start(): return False
        if text == self.text: return True
        self.text = text
        self.channel._entry("stream_push", self.msg.get("chat_id", ""), text, None,
                            chat_id=self.msg.get("chat_id", ""), message_id=self.message_id,
                            stream_id=self.stream_id)
        return True

    def finish(self, result):
        if self.failed or self.closed: return False
        final = result or ""
        if not self.push(final, force=True): return False
        self.final_complete = True
        self.closed = True
        self.channel._entry("stream_end", self.msg.get("chat_id", ""), final, None,
                            chat_id=self.msg.get("chat_id", ""), message_id=self.message_id,
                            stream_id=self.stream_id)
        return self.message_id or True

    def abort(self):
        if self.started and not self.closed:
            self.closed = True
            self.channel._entry("stream_end", self.msg.get("chat_id", ""), self.text, None,
                                chat_id=self.msg.get("chat_id", ""), message_id=self.message_id,
                                stream_id=self.stream_id, aborted=True)
        return bool(self.closed)


class FakeChannel(Channel):
    name = "fake"
    id_kind = "user"
    caps = Caps(cards=True, card_update=True, reactions=True, typing="reaction", history=False,
                quote_by_id=True, topics=False, key_prefix="fake:", addressed_only=False, fold=False,
                async_send=False, max_chars=None, max_bytes=None, id_kind="user")

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self.caps.cards = bool(self.cfg.get("cards", True))
        self.caps.card_update = bool(self.cfg.get("cards", True))
        self.caps.reactions = bool(self.cfg.get("reactions", True))
        self.caps.typing = "reaction" if self.caps.reactions else "none"
        self.caps.history = bool(self.cfg.get("history", False))
        self.caps.fold = bool(self.cfg.get("fold", False))
        self.caps.async_send = bool(self.cfg.get("async_send", False))
        self.fail_next = bool(self.cfg.get("fail_next", False))
        self._out = []
        self._questions = {}
        self._n = 0
        self._wrapped = {}
        self._chat_types = {}
        self.transport = Transport()

    @property
    def owner_id(self):
        return str(self.cfg.get("owner_id") or "")

    def _require_enabled(self):
        if not self.cfg.get("enabled", False): raise RuntimeError("fake channel is not enabled")

    def _mid(self):
        self._n += 1
        return "fake_out" + str(self._n)

    def _entry(self, op, TARGET="", text="", key=None, **extra):
        # TARGET 是 IM 的会话或用户 ID，不是成员引用；大写是让成员引用棘轮按固定目标值看，成员棘轮的字段表管不着渠道投递地址。
        row = {"channel": self.name, "op": op, "to": TARGET, "text": text, "key": key,
               "chat_id": None, "user_id": None, "message_id": None, "question": None}
        row.update(extra)
        if extra.get("mirrored") and self._out:   # 整进程隔离时 reply 已经走渠道对象记过一条；镜像包装只补夹具替换 host.reply 的缺口
            sig = lambda x: (x.get("op"), x.get("to"), x.get("text"), x.get("key"), x.get("chat_id"), x.get("user_id"), x.get("in_reply_to"))
            if sig(self._out[-1]) == sig(row): return self._out[-1]
        self._out.append(row)
        self.transport.sent.append(("fake", op, json.dumps(row, ensure_ascii=False, default=str)))   # 假传输也留原始录音：审查能核对它确实没碰真传输
        return row

    def outbox(self):
        return [dict(x) for x in self._out]

    def clear(self):
        self._out.clear()

    def _would_send(self):
        return not self.fail_next

    def status_info(self):
        return {"connected": bool(self.cfg.get("enabled", False)), "transport": "memory"}

    def public_config(self):
        """假 IM 也走同一份脱敏：不把夹具里的密钥字段漏给调用方，只多给两项能力开关。"""
        out = super().public_config()
        out.update({"cards": bool(self.caps.cards), "reactions": bool(self.caps.reactions)})
        return out

    def stream_reply(self, msg, in_thread=False):
        """验证实例显式开 channels.fake.stream_reply 时提供流式卡片；默认不开，老用例的投递形状不变。"""
        if not self.cfg.get("stream_reply", False) or not self.caps.cards: return None
        return FakeCardStream(self, msg, in_thread)

    def reply(self, msg, text, in_thread=False, key=None):
        if not self._would_send(): return False
        mid = self._mid()
        self._entry("reply", msg.get("chat_id", ""), text, key, chat_id=msg.get("chat_id", ""),
                    message_id=mid, in_reply_to=msg.get("message_id", ""), in_thread=bool(in_thread))
        return mid

    def send(self, chat_id, text, key=None):
        if not self._would_send(): return False
        mid = self._mid()
        self._entry("send", chat_id, text, key, chat_id=chat_id, message_id=mid)
        return mid

    def send_user(self, user_id, text, key=None):
        if not self._would_send(): return False
        mid = self._mid()
        self._entry("send_user", user_id, text, key, user_id=user_id, message_id=mid)
        return mid

    def thinking_on(self, msg):
        if not self.caps.reactions: return None
        handle = "think-" + msg.get("message_id", "")
        self._entry("thinking_on", msg.get("chat_id", ""), "", None, message_id=msg.get("message_id", ""), handle=handle)
        return handle

    def thinking_off(self, msg, handle):
        if handle:
            self._entry("thinking_off", msg.get("chat_id", ""), "", None, message_id=msg.get("message_id", ""), handle=handle)

    def can_card(self, q):
        if not super().can_card(q): return False
        if q.get("kind") == "agents_update" and not q.get("options"): return False
        return True

    def ask(self, q, to, key=None):
        to = self._question_target(to)
        if not self.caps.cards:
            if q.get("fallback") is False: return {"how": "failed", "mid": None, "channel": self.name}
            return super().ask(q, to, key=key)
        if self._would_send():
            mid = self._mid()
            self._questions[mid] = {"question": dict(q), "to": dict(to)}
            self._entry("ask", to.get("chat_id") or to.get("user_id") or "", q.get("title", ""), key,
                        message_id=mid, question=dict(q))
            return {"how": "card", "mid": mid, "channel": self.name}
        if q.get("fallback") is False: return {"how": "failed", "mid": None, "channel": self.name}
        return super().ask(q, to, key=key)

    def resolve(self, q, mid, state_line):
        if not self.caps.card_update: return False
        self._entry("resolve", "", state_line, None, message_id=mid, question=dict(q))
        return True

    def normalize(self, raw):
        if raw is None: return None
        msg = dict(raw)
        msg.setdefault("channel", self.name)
        return msg

    def receive(self, text, sender=None, chat="fake_p", chat_type="p2p", **extra):
        """拼一条完整的进群消息并交给 host.dispatch。返回这条消息，调用方能拿 message_id 核对后续。"""
        self._require_enabled()
        msg = {"channel": self.name, "sender_id": sender or "fake_user", "sender_type": "user",
               "chat_id": chat, "chat_type": chat_type, "content": text,
               "message_id": "fake_in_" + uuid.uuid4().hex[:10], "create_time": str(int(time.time() * 1000)),
               "message_type": "text", "mentions": extra.pop("mentions", [])}
        msg.update(extra)
        self._chat_types[chat] = chat_type
        self._attach_host()
        self.host.dispatch(msg)
        return msg

    def _wrap(self, name, wrapper):
        cur = getattr(self.host, name, None)
        if cur is None: return
        if getattr(cur, "_fake_channel_wrap", False): return
        setattr(wrapper, "_fake_channel_wrap", True)
        setattr(wrapper, "_fake_channel_inner", cur)
        setattr(self.host, name, wrapper)
        self._wrapped[name] = wrapper

    def _attach_host(self):
        """桥接期核心还不认识 fake：在它回复时把同一条发送也录进 outbox，再调原函数。只包公开入口，不改调用处。"""
        host = self.host

        def reply(ev, text, in_thread=False, key=None):
            inner = getattr(reply, "_fake_channel_inner")
            out = inner(ev, text, in_thread, key=key)
            if ev.get("channel") == self.name and out is not False:
                self._entry("reply", ev.get("chat_id", ""), text, key, chat_id=ev.get("chat_id", ""),
                            message_id=out if isinstance(out, str) else "", in_reply_to=ev.get("message_id", ""),
                            in_thread=bool(in_thread), mirrored=True)
            return out
        reply._fake_channel_wrap = True
        self._wrap("reply", reply)

        def is_owner(ev):
            inner = getattr(is_owner, "_fake_channel_inner")
            if ev.get("channel") == self.name: return Channel.is_owner(self, ev)
            return inner(ev)
        is_owner._fake_channel_wrap = True
        self._wrap("is_owner", is_owner)



    # ---------- 整进程隔离 ----------
    def _process_reply(self, ev, text, in_thread=False, key=None):
        """开了假 IM 的实例里，host.reply 无论原来要回哪个真渠道，都只进假 IM。卡片合成的 reply_chat 按聊天发。
        自己的本地协议收发的渠道（原生 app）不截流：那是它自己进程里的回话，不是 IM 投递。"""
        ev = dict(ev or {})
        target = self.host.channels.known(ev.get("channel"))
        if target is not None and target.caps.local_proto:
            return target.reply(ev, text, in_thread, key=key)
        chat = ev.get("reply_chat") or ev.get("chat_id") or ""
        if ev.get("reply_chat") or not ev.get("message_id"):
            return self.send(chat, text, key=key) if chat else False
        return self.reply(ev, text, in_thread, key=key)

    def _record_lark(self, args, stdin):
        """把底层飞书发送折算成中立 outbox 记录；查询、表情只进 Transport.sent，不占 outbox。"""
        args = list(args or [])
        def after(flag):
            return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else ""
        text = stdin if stdin is not None else after("--content")
        key = after("--idempotency-key") or None
        if "+messages-reply" in args:
            mid = after("--message-id")
            self._entry("reply", "", text or "", key, message_id="", in_reply_to=mid, transport=True)
        elif "+messages-send" in args:
            if after("--user-id"):
                self._entry("send_user", after("--user-id"), text or "", key, user_id=after("--user-id"), message_id="", transport=True)
            elif after("--chat-id"):
                self._entry("send", after("--chat-id"), text or "", key, chat_id=after("--chat-id"), message_id="", transport=True)

    def _process_lark(self, args, stdin=None, timeout=60):
        r = self.transport.lark(args, stdin=stdin, timeout=timeout)
        self._record_lark(args, stdin)
        return r

    def _process_wecom(self, cmd):
        out = self.transport.wecom_send(cmd)
        cmd = dict(cmd or {})
        text = cmd.get("content") or ""
        if cmd.get("op") == "send" and cmd.get("chatid"):
            self._entry("send", cmd.get("chatid"), text, cmd.get("ref"), chat_id=cmd.get("chatid"), message_id="", transport=True)
        elif cmd.get("op") == "reply" and cmd.get("msgid"):
            self._entry("reply", "", text, cmd.get("ref"), message_id="", in_reply_to=cmd.get("msgid"), transport=True)
        return out

    def install_process(self):
        """把这个服务进程的真 IM 传输整体换成假传输：host.reply/lark/wecom_send 之后无论被哪条后台线程调，都不碰真 lark-cli 或真网关。"""
        if not self.cfg.get("enabled", False): return self
        host = self.host

        def reply(ev, text, in_thread=False, key=None):
            return self._process_reply(ev, text, in_thread, key=key)
        def lark(args, stdin=None, timeout=60):
            return self._process_lark(args, stdin=stdin, timeout=timeout)
        def wecom_send(cmd):
            return self._process_wecom(cmd)

        for name, fn in (("reply", reply), ("lark", lark), ("wecom_send", wecom_send)):
            cur = getattr(host, name, None)
            if cur is None or getattr(cur, "_fake_process_wrap", False): continue
            fn._fake_process_wrap = True
            fn._fake_process_inner = cur
            setattr(host, name, fn)
        self._attach_host()   # 主人身份和夹具镜像也从启动起装好，不等第一条 receive/click
        return self

    def _option_value(self, mid, option):
        if isinstance(option, dict): return option
        q = (self._questions.get(mid) or {}).get("question") or {}
        options = q.get("options") or []
        if isinstance(option, int) and 1 <= option <= len(options):
            return dict((options[option - 1] or {}).get("value") or {})
        if q.get("kind") == "perm" and isinstance(q.get("data"), dict) and isinstance(option, int):
            x = q["data"]
            choices = ["once"] + (["always"] if x.get("can_always") else []) + ["deny"]
            if 1 <= option <= len(choices): return {"perm": x["id"], "c": choices[option - 1], "n": x.get("nonce", "")}
        return {}

    def click(self, mid, option=1, by=None, chat=None):
        """点一张提问卡片。option 是 1 起始的选项序号，或直接给按钮值 dict；不绕过 card_handle 的核对。"""
        self._require_enabled()
        self._attach_host()
        value = self._option_value(mid, option)
        stored = self._questions.get(mid) or {}
        to = stored.get("to") or {}
        ev = {"event_id": "fake_click_" + uuid.uuid4().hex[:10], "operator_id": by or "fake_user", "channel": self.name,
              "chat_id": chat or to.get("chat_id") or to.get("user_id") or self.owner_id,
              "message_id": mid, "action_value": json.dumps(value, ensure_ascii=False, sort_keys=True)}
        self.host.card_handle(ev)
        return ev

    def chat_is_private(self, chat_id):
        if chat_id in self._chat_types: return self._chat_types[chat_id] == "p2p"
        if chat_id and chat_id == self.owner_id: return True
        return any((q.get("to") or {}).get("user_id") == chat_id for q in self._questions.values())

    def card_handle(self, ev):
        """假 IM 的点击和飞书走同一份核对；实现放在卡片界面所在的渠道模块里。"""
        return self.host.channels.card_ui().card_handle(ev)

    def send_result(self, ref, ok=True, error=""):
        ev = {"type": "sent", "ref": ref, "ok": ok}
        if error: ev["error"] = error
        return self.host.wecom_sent(ev)
