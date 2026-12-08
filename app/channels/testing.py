"""假传输：录音式的 lark 和企微网关桩，给现有夹具共用。

Input:  测试实例加载后的 bridge 模块（host）
Output: Transport.sent 里按现有夹具的三种元组形状记录：('reply', 消息ID, 文字)、('wecom', None, 指令JSON)、('lark', 参数JSON, stdin)
Pos:    真渠道代码下面的假传输。开了 channels.fake 的实例把它装成整进程传输：真 lark-cli 和真网关一次不起
"""

import json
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

