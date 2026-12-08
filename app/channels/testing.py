"""假传输：录音式的 lark 和企微网关桩，给现有夹具共用。

Input:  测试实例加载后的 bridge 模块（host）
Output: Transport.sent 里按现有夹具的三种元组形状记录：('reply', 消息ID, 文字)、('wecom', None, 指令JSON)、('lark', 参数JSON, stdin)
Pos:    真渠道代码下面的假传输；事件渠道名仍是 feishu/wecom，现有断言不用改。MR1 只提供，不改夹具
"""

import contextlib
import json
import threading
import types


class Transport:
    def __init__(self):
        self.sent = []
        self.n_out = 0

    def reply(self, ev, text, in_thread=False, key=None):
        self.n_out += 1
        self.sent.append(("reply", ev.get("message_id"), text))
        return "om_out" + str(self.n_out)

    def wecom_send(self, cmd):
        self.sent.append(("wecom", None, json.dumps(cmd, ensure_ascii=False, default=str)))
        return True

    def lark(self, args, stdin=None, timeout=60):
        self.sent.append(("lark", json.dumps(args, ensure_ascii=False, default=str), stdin or ""))
        self.n_out += 1
        if "+messages-reply" in args or "+messages-send" in args:
            out = {"data": {"message_id": "fake_lark_out" + str(self.n_out)}}
        elif "reactions" in args and "create" in args:
            out = {"data": {"reaction_id": "fake_reaction" + str(self.n_out)}}
        elif any(x in args for x in ("+chat-messages-list", "+threads-messages-list", "+messages-mget")):
            out = {"data": {"messages": []}}
        elif "+get-user" in args:
            return types.SimpleNamespace(returncode=0, stdout=json.dumps("fake-user"), stderr="")
        elif "chats" in args and "get" in args:
            out = {"data": {"chat_mode": "p2p"}}
        else:
            out = {}
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(out, ensure_ascii=False), stderr="")

    def sender_name(self, user_id):
        return str(user_id)

    def install(self, host):
        host.reply = self.reply
        host.wecom_send = self.wecom_send
        host.lark = self.lark
        host.sender_name = self.sender_name
        return self


class TurnGuard:
    """把假 IM 的一轮同真传输隔开：只在处理 fake 事件（或这轮合成出来的事件）的线程里，
    lark-cli 和企微网关落到 Transport；别的事件、别的线程照旧走 host 上当时的函数。"""

    def __init__(self, host, channel, transport=None):
        self.host = host
        self.channel = channel
        self.transport = transport or Transport()
        self.local = threading.local()

    def active(self):
        return bool(getattr(self.local, "depth", 0))

    @contextlib.contextmanager
    def turn(self):
        self.local.depth = getattr(self.local, "depth", 0) + 1
        try:
            yield
        finally:
            self.local.depth -= 1

    def _fake_turn_event(self, ev):
        return isinstance(ev, dict) and (ev.get("channel") == self.channel.name or ev.get("_fake_turn"))

    def install(self):
        for name in ("dispatch", "handle", "card_handle"):
            self._wrap_entry(name)
        for name in ("lark", "wecom_send"):
            self._wrap_transport(name)
        return self

    def _chain_has(self, fn, mark):
        seen = set()
        while fn is not None and id(fn) not in seen:
            seen.add(id(fn))
            if getattr(fn, mark, False) and getattr(fn, "_fake_turn_guard", None) is self: return True
            fn = (getattr(fn, "_fake_channel_inner", None) or getattr(fn, "_fake_turn_inner", None)
                  or getattr(fn, "_fake_transport_inner", None))
        return False

    def _wrap_entry(self, name):
        cur = getattr(self.host, name, None)
        if cur is None or self._chain_has(cur, "_fake_turn_entry"): return

        def entry(ev, *args, **kwargs):
            inner = getattr(entry, "_fake_turn_inner")
            if self.active() or self._fake_turn_event(ev):
                if self.active() and isinstance(ev, dict) and ev.get("channel") != self.channel.name:
                    ev = dict(ev, _fake_turn=True)
                with self.turn():
                    return inner(ev, *args, **kwargs)
            return inner(ev, *args, **kwargs)
        entry._fake_turn_entry = True
        entry._fake_turn_guard = self
        entry._fake_turn_inner = cur
        setattr(self.host, name, entry)

    def _wrap_transport(self, name):
        cur = getattr(self.host, name, None)
        if cur is None or self._chain_has(cur, "_fake_turn_transport"): return

        def transport(*args, **kwargs):
            inner = getattr(transport, "_fake_transport_inner")
            if self.active(): return getattr(self.transport, name)(*args, **kwargs)
            return inner(*args, **kwargs)
        transport._fake_turn_transport = True
        transport._fake_turn_guard = self
        transport._fake_transport_inner = cur
        setattr(self.host, name, transport)


def isolate_turns(host, channel):
    """给假渠道装一轮传输隔离；重复调用不叠包。返回 guard，测试可读 guard.transport.sent。"""
    guard = getattr(channel, "_turn_guard", None)
    if guard is None:
        guard = TurnGuard(host, channel)
        channel._turn_guard = guard
        channel.transport = guard.transport
    return guard.install()
