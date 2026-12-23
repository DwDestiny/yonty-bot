"""YCP v1 传输与事件内核的行为测试：真 socketpair 跑读写线程，不连网、不跑任何智能体 CLI。

Input:  app/proto_wire.py 的 EventHub / ClientSession；测试里现搭的 socketpair 连接和假 dispatcher
Output: unittest 结果
Pos:    tests/ 下的离线行为测试，覆盖握手版本协商、并发与取消、订阅重放/背压和 8 MiB 帧上限。
"""
import json
import select
import socket
import sys
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import proto_wire as pw  # noqa: E402


class Reader:
    """按行切字节流，行为同二进制 file.readline(n)：最多 n 字节，有换行就连换行一起返回。"""

    def __init__(self, sock, timeout=5.0):
        self.sock, self.buf, self.timeout = sock, b"", timeout

    def readline(self, limit=pw.MAX_LINE + 1):
        while b"\n" not in self.buf and len(self.buf) < limit:
            self.sock.settimeout(self.timeout)
            chunk = self.sock.recv(65536)
            if not chunk:
                break
            self.buf += chunk
        idx = self.buf.find(b"\n")
        if 0 <= idx < limit:
            line, self.buf = self.buf[:idx + 1], self.buf[idx + 1:]
            return line
        line, self.buf = self.buf[:limit], self.buf[limit:]
        return line

    def maybe_line(self, timeout):
        if b"\n" not in self.buf:
            ready, _, _ = select.select([self.sock], [], [], timeout)
            if not ready:
                return None
        return self.readline()


def frame(obj):
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def drain_events(hub, sub_id, limit=8192):
    """把一个订阅者的积压一次取空（不等固定条数：没有下一条就停）。"""
    events = []
    while len(events) < limit:
        ev = hub.next_event(sub_id, 0.05)
        if ev is None:
            break
        events.append(ev)
    return events


def wait_for(predicate, timeout=2.0):
    """等到 predicate() 为真；时灵时不灵的线程收尾用等状态，不等固定时长。"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def ok_dispatcher(method, params, cancel_event):
    """默认业务方法：echo 原样回、boom 抛 YcpError、别的回 ok。"""
    if method == "bot.echo":
        return params
    if method == "bot.boom":
        raise pw.YcpError(pw.ERROR_CODES["CONFLICT"], "task moved again", "CONFLICT", {"taskId": "T1"})
    return {"ok": True, "method": method}


class Conn:
    """一条测试连接：server 端交给 ClientSession，client 端由测试线程读写。"""

    def __init__(self, case, hub, dispatcher=ok_dispatcher, on_close=None):
        self.case, self.hub, self.on_close_calls = case, hub, []
        self.in_srv, self.in_cli = socket.socketpair()
        self.out_srv, self.out_cli = socket.socketpair()
        self.reader, self.writer = Reader(self.in_srv), Reader(self.out_cli)
        self.closed = threading.Event()
        self.session = pw.ClientSession(self.reader, self.out_srv.sendall, self._close, hub, dispatcher,
                                        {"name": "fake-ycp", "version": "6.9.0"}, {"stream": True, "resync": True},
                                        on_close=lambda: self._on_close(on_close))

    def _on_close(self, callback):
        self.on_close_calls.append(1)
        if callback is not None:
            callback()

    def _close(self):
        self.closed.set()
        for sock in (self.in_srv, self.out_srv):
            try:
                sock.close()
            except OSError:
                pass

    def close(self):
        self.session.close("test_done")
        self.closed.wait(2)
        for sock in (self.in_srv, self.in_cli, self.out_srv, self.out_cli):
            try:
                sock.close()
            except OSError:
                pass

    # ---- 拉/推消息 ----
    def send(self, obj):
        self.in_cli.sendall(frame(obj))

    def send_raw(self, data):
        self.in_cli.sendall(data)

    def read(self):
        line = self.writer.readline()
        self.case.assertTrue(line, "服务端在回话前关掉了连接")
        return json.loads(line)

    def request(self, rid, method, **params):
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})

    def notify(self, method, **params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def ready(self):
        msg = self.read()
        self.case.assertEqual("ycp/ready", msg.get("method"), msg)
        self.case.assertEqual(self.hub.boot_id, msg["params"]["bootId"])
        return msg

    def initialize(self, rid=1, ver="1.0", **extra):
        self.request(rid, "initialize", protocolVersion=ver, **extra)
        return self.read()


class ProtoWireTest(unittest.TestCase):
    def expect_error(self, msg, code, data_code):
        self.assertIn("error", msg, msg)
        self.assertEqual(code, msg["error"]["code"], msg)
        self.assertEqual(data_code, msg["error"]["data"]["code"], msg)
        return msg["error"]

    def connect(self, hub=None, dispatcher=ok_dispatcher, on_close=None):
        hub = hub if hub is not None else pw.EventHub()
        conn = Conn(self, hub, dispatcher, on_close=on_close)
        self.addCleanup(conn.close)
        return conn, hub

    # ---- A1：握手、版本协商、未初始化拦截 ----
    def test_handshake_version_negotiation_and_not_initialized(self):
        conn, hub = self.connect()
        conn.ready()   # 建连首帧就是 ycp/ready（没有 id）

        conn.request(2, "ycp/ping")
        self.expect_error(conn.read(), -32007, "NOT_INITIALIZED")
        conn.request(3, "bot.echo", x=1)
        self.expect_error(conn.read(), -32007, "NOT_INITIALIZED")

        # 1.2 向下兼容，未知字段安全忽略，不回显
        res = conn.initialize(4, "1.2", futureField={"deep": [1, 2]}, clientInfo={"name": "probe"})
        self.assertNotIn("error", res, res)
        result = res["result"]
        self.assertEqual({"protocolVersion", "bootId", "serverInfo", "domains", "capabilities", "deprecations"},
                         set(result), result)
        self.assertEqual("1.0", result["protocolVersion"])
        self.assertEqual(hub.boot_id, result["bootId"])
        self.assertEqual({"name": "fake-ycp", "version": "6.9.0"}, result["serverInfo"])
        self.assertEqual(["bot"], result["domains"])
        self.assertEqual({"stream": True, "resync": True}, result["capabilities"])
        self.assertEqual([], result["deprecations"])

        # 主版本不是 1 一律 -32001：2.0、0.9、非字符串
        for bad in ("2.0", "0.9", 2, 1.0, None, "10.0", "1.x", {"major": 1}):
            conn.request(6, "initialize", protocolVersion=bad)
            self.expect_error(conn.read(), -32001, "UNSUPPORTED_VERSION")

        # 1.0.7 也是 v1：返 1.0，然后正常接活
        self.assertEqual("1.0", conn.initialize(7, "1.0.7")["result"]["protocolVersion"])
        conn.request(8, "ycp/ping")
        pong = conn.read()["result"]
        self.assertTrue(pong["pong"])
        self.assertEqual(hub.boot_id, pong["bootId"])
        self.assertIsInstance(pong["seq"], int)
        self.assertIn("ts", pong)
        self.assertRegex(pong["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$", "不是 UTC 毫秒 ISO-8601")
        drift = datetime.now(timezone.utc) - datetime.strptime(pong["ts"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
        self.assertLess(abs(drift.total_seconds()), 60, f"ts 不是 UTC：{pong['ts']}")
        self.assertEqual("T1", self._boom(conn)["data"]["taskId"])

    def _boom(self, conn):
        conn.request(50, "bot.boom")
        return conn.read()["error"]

    # ---- A2：慢请求不堵 ping、取消、shutdown/exit ----
    def test_concurrent_requests_and_cancel_and_shutdown(self):
        started, cancelled = threading.Event(), threading.Event()
        deadline = time.monotonic() + 3

        def dispatcher(method, params, cancel_event):
            if method == "bot.slow":
                started.set()
                while time.monotonic() < deadline:
                    if cancel_event.wait(0.02):
                        cancelled.set()
                        return {"cancelled": True}
                return {"cancelled": False}
            return ok_dispatcher(method, params, cancel_event)

        conn, hub = self.connect(dispatcher=dispatcher)
        conn.ready()
        conn.initialize()
        conn.request(2, "bot.slow")
        self.assertTrue(started.wait(2), "慢请求没进 dispatcher")

        began = time.monotonic()
        conn.request(3, "ycp/ping")
        ping = conn.read()
        self.assertEqual(3, ping["id"])
        self.assertLess(time.monotonic() - began, 1.5, "慢请求堵住了 ping")
        self.assertFalse(cancelled.is_set())

        # 另一个业务请求也不排队等慢请求
        conn.request(4, "bot.echo", text="parallel")
        echo = conn.read()
        self.assertEqual(4, echo["id"])
        self.assertEqual("parallel", echo["result"]["text"])

        conn.notify("$/cancelRequest", id=2)
        resp = conn.read()
        self.assertEqual(2, resp["id"], resp)
        self.assertEqual({"cancelled": True}, resp["result"])
        self.assertTrue(cancelled.wait(2))

        conn.request(5, "ycp/shutdown")
        self.assertEqual({"ok": True}, conn.read()["result"])
        self.assertTrue(conn.closed.wait(2), "shutdown 没有关连接")
        self.assertTrue(wait_for(lambda: conn.on_close_calls), "on_close 没回调")
        self.assertEqual([1], conn.on_close_calls)
        self.assertEqual(b"", conn.writer.maybe_line(2), "shutdown 后还有残留帧")

        # ycp/exit 是通知：立即关闭，没有响应
        calls = []
        conn2, _ = self.connect(dispatcher=lambda m, p, e: calls.append(m) or {"ok": True})
        conn2.ready()
        conn2.initialize()
        conn2.notify("ycp/exit")
        self.assertTrue(conn2.closed.wait(2), "exit 没有关连接")
        self.assertEqual([], calls)
        self.assertEqual(b"", conn2.writer.maybe_line(2))

    # ---- A3：订阅重放、resync、背压合并 ----
    def test_subscribe_replay_resync_and_backpressure(self):
        hub = pw.EventHub()
        for i in range(5):
            hub.publish("task.status", {"i": i})
        boot, seq = hub.snapshot_anchor()
        self.assertEqual(5, seq)

        sub_id, info, replay = hub.subscribe(boot, 2)
        self.assertEqual({"subscribed": True, "bootId": boot, "currentSeq": 5, "resyncRequired": False}, info)
        self.assertEqual([3, 4, 5], [ev["seq"] for ev in replay])
        self.assertEqual([2, 3, 4], [ev["data"]["i"] for ev in replay])
        hub.unsubscribe(sub_id)

        self.assertTrue(hub.subscribe("other-boot", 5)[1]["resyncRequired"])
        for bad in (-1, 6, 99):
            self.assertTrue(hub.subscribe(boot, bad)[1]["resyncRequired"], bad)
        self.assertFalse(hub.subscribe(boot, 5)[1]["resyncRequired"])
        self.assertEqual([], hub.subscribe(boot, 5)[2])

        # 溢出：最老的落出环缓，sinceSeq 太旧就 resync
        big = pw.EventHub()
        for i in range(pw.RING_CAP + 5):
            big.publish("task.status", {"i": i})
        boot, seq = big.snapshot_anchor()
        self.assertEqual(pw.RING_CAP + 5, seq)
        self.assertEqual(5, big.evicted)
        self.assertTrue(big.subscribe(boot, 0)[1]["resyncRequired"])
        keep_id, info, replay = big.subscribe(boot, 5)
        self.assertFalse(info["resyncRequired"])
        self.assertEqual(pw.RING_CAP, len(replay))
        self.assertEqual([6, seq], [replay[0]["seq"], replay[-1]["seq"]])
        self.assertEqual(6, replay[0]["seq"])   # 5 条被淘汰，从 6 起还能无损重放
        big.unsubscribe(keep_id)

        # 类型过滤：通配和精确匹配
        typed = pw.EventHub()
        typed.publish("bot.message.delta", {"delta": "a"})
        typed.publish("task.status", {"state": "running"})
        typed.publish("bot.message.final", {"delta": "b"})
        sub_id, _, replay = typed.subscribe(typed.boot_id, 0, ["bot.*"])
        self.assertEqual(["bot.message.delta", "bot.message.final"], [ev["type"] for ev in replay])
        self.assertEqual(["task.status"], [ev["type"] for ev in typed.subscribe(typed.boot_id, 0, ["task.status"])[2]])
        typed.publish("bot.message.delta", {"delta": "live"})
        self.assertEqual("live", typed.next_event(sub_id)["data"]["delta"])
        self.assertIsNone(typed.next_event(sub_id, 0.05))

        # 背压：满队先并同 (turnId, msgSeq) 的 delta，再满就清队推 resync，publish 不阻塞
        bp = pw.EventHub()
        sub_id, _, _ = bp.subscribe()
        for i in range(pw.CLIENT_QUEUE_CAP - 1):
            bp.publish("task.status", {"i": i})
        first = bp.publish("bot.message.delta", {"turnId": "t1", "msgSeq": 1, "op": "append", "delta": "a"})
        second = bp.publish("bot.message.delta", {"turnId": "t1", "msgSeq": 1, "op": "append", "delta": "b"})
        self.assertEqual(bp.seq, second["seq"])
        seen = drain_events(bp, sub_id)
        self.assertEqual(pw.CLIENT_QUEUE_CAP, len(seen))
        self.assertNotIn("ycp.stream.resync_required", [ev["type"] for ev in seen])
        merged = seen[-1]
        self.assertEqual("ab", merged["data"]["delta"])
        self.assertEqual("append", merged["data"]["op"])
        self.assertIsNone(bp.next_event(sub_id, 0.05))

        # 环缓里那条原始增量没被改：重放 d1 仍是 "a"，d2 仍是 "b"
        _, _, replay = bp.subscribe(bp.boot_id, first["seq"] - 1)
        self.assertEqual(["a", "b"], [ev["data"]["delta"] for ev in replay])
        self.assertEqual([first["seq"], second["seq"]], [ev["seq"] for ev in replay])

        # 满了又并不了：清空积压，只推一条 resync，发布者不被阻塞
        for i in range(pw.CLIENT_QUEUE_CAP):
            bp.publish("task.status", {"i": i})
        began = time.monotonic()
        third = bp.publish("bot.message.delta", {"turnId": "t1", "msgSeq": 2, "op": "append", "delta": "c"})
        self.assertLess(time.monotonic() - began, 1.0, "背压阻塞了发布者")
        resync = bp.next_event(sub_id, 1)
        self.assertEqual("ycp.stream.resync_required", resync["type"])
        self.assertEqual({"reason": "backpressure", "bootId": bp.boot_id, "currentSeq": third["seq"]}, resync["data"])
        self.assertIsNone(bp.next_event(sub_id, 0.05))

        # 字节上限：环缓总量超 RING_MAX_BYTES 也淘汰最老的
        mb = pw.EventHub()
        for i in range(9):
            mb.publish("task.status", {"blob": "x" * (2 * 1024 * 1024)})
        self.assertGreaterEqual(mb.evicted, 1)
        self.assertTrue(mb.subscribe(mb.boot_id, 0)[1]["resyncRequired"])

        # 字节上限：单条就超过 CLIENT_QUEUE_BYTES 的积压也按满队处理
        hb = pw.EventHub()
        hsid, _, _ = hb.subscribe()
        hb.publish("task.status", {"blob": "z" * (pw.CLIENT_QUEUE_BYTES + 1)})
        rs = hb.next_event(hsid, 1)
        self.assertEqual("ycp.stream.resync_required", rs["type"])
        self.assertEqual("backpressure", rs["data"]["reason"])

        # replace 覆盖前序增量
        rp = pw.EventHub()
        rid, _, _ = rp.subscribe()
        for i in range(pw.CLIENT_QUEUE_CAP - 1):
            rp.publish("task.status", {"i": i})
        rp.publish("bot.message.delta", {"turnId": "t2", "msgSeq": 1, "op": "append", "delta": "draft-"})
        rp.publish("bot.message.delta", {"turnId": "t2", "msgSeq": 1, "op": "replace", "delta": "final"})
        tail = drain_events(rp, rid)[-1]
        self.assertEqual("final", tail["data"]["delta"])
        self.assertEqual("replace", tail["data"]["op"])

        # mode 形状（真实渠道事件）：append+append / append+replace / replace+append 按 mode/text/delta 折叠，环缓原记录不动
        for first_data, second_data, want in (
            ({"turnId": "m1", "msgSeq": 1, "mode": "append", "delta": "a"},
             {"turnId": "m1", "msgSeq": 1, "mode": "append", "delta": "b"},
             {"mode": "append", "delta": "ab"}),
            ({"turnId": "m2", "msgSeq": 1, "mode": "append", "delta": "draft-"},
             {"turnId": "m2", "msgSeq": 1, "mode": "replace", "text": "final"},
             {"mode": "replace", "text": "final"}),
            ({"turnId": "m3", "msgSeq": 1, "mode": "replace", "text": "base"},
             {"turnId": "m3", "msgSeq": 1, "mode": "append", "delta": "more"},
             {"mode": "replace", "text": "basemore"}),
        ):
            mh = pw.EventHub()
            msid, _, _ = mh.subscribe()
            for i in range(pw.CLIENT_QUEUE_CAP - 1):
                mh.publish("task.status", {"i": i})
            original = [dict(first_data), dict(second_data)]
            e1 = mh.publish("bot.message.delta", first_data)
            e2 = mh.publish("bot.message.delta", second_data)
            seen = drain_events(mh, msid)
            mtail = seen[-1]
            self.assertEqual(e2["seq"], mtail["seq"], "合并后事件沿用后一条的 seq")
            for key, val in want.items():
                self.assertEqual(val, mtail["data"].get(key), (first_data, second_data, mtail))
            if want["mode"] == "replace":
                self.assertNotIn("delta", mtail["data"], mtail)
            else:
                self.assertNotIn("text", mtail["data"], mtail)
            _, _, replay = mh.subscribe(mh.boot_id, e1["seq"] - 1)
            self.assertEqual(original, [ev["data"] for ev in replay if ev["type"] == "bot.message.delta"],
                             "环缓里的原始增量不能被背压合并改写")
            self.assertEqual(original, [first_data, second_data], "原事件数据字典也不能被原地修改")

        # 会话层：subscribe → snapshot_anchor → 重放 + 实时，无丢包缝隙
        conn, chub = self.connect()
        conn.ready()
        conn.initialize()
        chub.publish("bot.message.delta", {"turnId": "t1", "msgSeq": 1, "op": "append", "delta": "he"})
        chub.publish("task.status", {"state": "running"})
        anchor, current = chub.snapshot_anchor()
        conn.request(2, "ycp/subscribe", bootId=anchor, sinceSeq=0, types=["bot.*"])
        sub = conn.read()
        self.assertEqual({"subscribed": True, "bootId": anchor, "currentSeq": current, "resyncRequired": False},
                         sub["result"])
        replay = conn.read()
        self.assertEqual("ycp/event", replay["method"])
        self.assertEqual(1, replay["params"]["seq"])
        chub.publish("bot.message.delta", {"turnId": "t1", "msgSeq": 1, "op": "append", "delta": "llo"})
        live = conn.read()
        self.assertEqual("ycp/event", live["method"])
        self.assertEqual(3, live["params"]["seq"])
        self.assertEqual("llo", live["params"]["data"]["delta"])

    # ---- 订阅入参校验与关闭竞态 ----
    def test_subscribe_rejects_invalid_types(self):
        """types 只收 None 或 list[str]：整数、裸字符串、混了非字符串的表一律 -32602，不静默当作全收。"""
        conn, hub = self.connect()
        conn.ready()
        conn.initialize()
        for rid, bad in ((2, 5), (3, "bot.*"), (4, [1, 2]), (5, ["bot.*", 7]), (6, {"type": "bot.*"}), (7, True)):
            conn.request(rid, "ycp/subscribe", types=bad)
            err = conn.read()
            self.assertEqual(rid, err.get("id"), err)
            self.expect_error(err, -32602, "INVALID_PARAMS")

        # 合法的照常订阅：None/空表全收，字符串表按前缀过滤
        hub.publish("task.status", {"state": "running"})
        hub.publish("bot.message.final", {"delta": "done"})
        both = ["task.status", "bot.message.final"]
        for rid, good, want in ((10, None, both), (11, [], both),
                                (12, ["bot.*"], ["bot.message.final"]), (13, ["bot.message.final"], ["bot.message.final"])):
            conn.request(rid, "ycp/subscribe", bootId=hub.boot_id, sinceSeq=0, types=good)
            res = conn.read()
            self.assertEqual(rid, res.get("id"), res)
            self.assertTrue(res["result"]["subscribed"], res)
            self.assertEqual(want, [conn.read()["params"]["type"] for _ in want], good)

    def test_subscribe_during_close_leaves_no_subscription(self):
        """登记订阅和会话收尾撞车：登记完发现会话已关就当场退订，不留没人取的永久空订阅。"""
        created, gone, held = [], [], {}
        case = self

        class CloseOnSubscribe(pw.EventHub):
            def subscribe(self, boot_id=None, since_seq=None, types=None):
                out = super().subscribe(boot_id, since_seq, types)
                created.append(out[0])
                held["conn"].session.close("race_in_subscribe")   # 登记刚完成、回响应前会话就关了
                case.assertTrue(wait_for(lambda: held["conn"].on_close_calls), "收尾没走完")
                return out

            def unsubscribe(self, sub_id):
                gone.append(sub_id)
                return super().unsubscribe(sub_id)

        conn, hub = self.connect(hub=CloseOnSubscribe())
        held["conn"] = conn
        conn.ready()
        conn.initialize()
        conn.request(2, "ycp/subscribe", types=None)
        self.assertTrue(wait_for(lambda: created), "subscribe 没走到 hub")
        self.assertTrue(wait_for(lambda: gone), "会话关了，刚登记的订阅还没退")

        # 会话已关还挂着订阅的话，这条事件会积在没人取的队列里被取出来
        hub.publish("task.status", {"race": 1})
        self.assertIsNone(hub.next_event(created[0], 0.1), "会话已关，订阅还挂着，事件积在没人取的队列里")

        conn.session._subscribe(3, {"types": []})   # 收尾都完了再来一帧：不登记新订阅
        self.assertEqual(1, len(created), "会话已关还在登记新订阅")

    # ---- A4：8 MiB 读/写帧防护 ----
    def test_frame_size_limit_read_and_write(self):
        # 读端：无换行超限也先回执，不会等对端补一辈子换行
        slow, _ = self.connect()
        slow.ready()
        slow.send_raw(b'{"jsonrpc":"2.0","method":"x","params":{"x":"' + b"a" * pw.MAX_LINE + b'"}}')
        self.assertEqual("FRAME_TOO_LARGE", slow.read()["error"]["data"]["code"])
        slow.send_raw(b"\n")   # 排空剩下这一帧，连接还能接着握手
        self.assertEqual("1.0", slow.initialize()["result"]["protocolVersion"])

        conn, hub = self.connect()
        conn.ready()
        conn.initialize()

        # 读端：超 8 MiB 且没有换行，服务端只读 MAX_LINE+1 就排空，不回 OOM
        huge = b'{"jsonrpc":"2.0","id":9,"method":"ycp/ping","params":{"x":"' + b"a" * pw.MAX_LINE + b'"}}'
        self.assertGreater(len(huge), pw.MAX_LINE)
        conn.send_raw(huge + b"\n")
        err = conn.read()
        self.assertIsNone(err["id"])
        self.assertEqual(-32600, err["error"]["code"])
        self.assertEqual("FRAME_TOO_LARGE", err["error"]["data"]["code"])
        conn.request(10, "ycp/ping")   # 连接还能接着用
        self.assertTrue(conn.read()["result"]["pong"])

        # 非法 UTF-8、非法 JSON、非对象
        conn.send_raw(b"\xff\xfe\n")
        self.expect_error(conn.read(), -32700, "INVALID_UTF8")
        conn.send_raw(b"{not json\n")
        self.expect_error(conn.read(), -32700, "PARSE_ERROR")
        conn.send_raw(b"[1,2]\n")
        self.expect_error(conn.read(), -32600, "INVALID_REQUEST")

        # 写端：响应编码后超 8 MiB → 同 id 回 -32603，连接继续可用
        big = self.connect(dispatcher=lambda m, p, e: {"blob": "x" * pw.MAX_LINE})[0]
        big.ready()
        big.initialize()
        big.request(11, "bot.big")
        err = big.read()
        self.assertEqual(11, err["id"])
        self.assertEqual(-32603, err["error"]["code"])
        self.assertEqual("RESPONSE_TOO_LARGE", err["error"]["data"]["code"])
        big.request(12, "ycp/ping")
        self.assertTrue(big.read()["result"]["pong"])

        # 写端：重放的事件编码后超 8 MiB → 改发 resync_required，不写死连接
        ev_conn, ev_hub = self.connect()
        ev_conn.ready()
        ev_conn.initialize()
        ev_hub.publish("task.status", {"state": "running"})
        giant = ev_hub.publish("bot.message.delta", {"blob": "y" * (pw.MAX_LINE + 1)})
        ev_conn.request(2, "ycp/subscribe", bootId=ev_hub.boot_id, sinceSeq=giant["seq"] - 1)
        self.assertFalse(ev_conn.read()["result"]["resyncRequired"])
        resync = ev_conn.read()
        self.assertEqual("ycp/event", resync["method"])
        self.assertEqual("ycp.stream.resync_required", resync["params"]["type"])
        self.assertEqual("frame_too_large", resync["params"]["data"]["reason"])
        ev_conn.request(3, "ycp/ping")
        self.assertTrue(ev_conn.read()["result"]["pong"])

        # 不可序列化的结果回 -32603，不是把写线程炸掉
        odd = self.connect(dispatcher=lambda m, p, e: {"blob": object()})[0]
        odd.ready()
        odd.initialize()
        odd.request(13, "bot.odd")
        self.expect_error(odd.read(), -32603, "SERIALIZATION_ERROR")

    # ---- 错误体超 8 MiB 时降级成最小安全错误帧 ----
    def test_send_error_oversize_fallback_within_max_line(self):
        """_send_error 收到超 8 MiB 的 message / extra 时降级成最小安全错误帧：合法 NDJSON、字节数 <= MAX_LINE、error.code 正确、不抛异常。"""
        conn, _ = self.connect()
        conn.ready()
        conn.initialize()
        cases = [(12, -32000, "m" * (pw.MAX_LINE + 1), "BIG_MESSAGE", None, False),
                 (13, -32602, "bad params", "BIG_EXTRA", {"blob": "x" * (pw.MAX_LINE + 1)}, True),
                 (14, -32603, "internal error", "ODD_EXTRA", {"blob": object()}, True)]
        for rid, code, message, data_code, extra, truncated in cases:
            try:
                conn.session._send_error(rid, code, message, data_code, extra)
            except Exception as exc:   # noqa: BLE001
                self.fail(f"_send_error 超长错误体抛了异常：{exc!r}")
            raw = conn.writer.readline()
            self.assertTrue(raw.endswith(b"\n") and raw.count(b"\n") == 1, "发出的是合法 NDJSON 单行帧")
            self.assertLessEqual(len(raw) - 1, pw.MAX_LINE, "降级后错误帧字节数不能超 MAX_LINE")
            msg = json.loads(raw)
            self.assertEqual("2.0", msg["jsonrpc"])
            self.assertEqual(rid, msg["id"])
            self.assertEqual(code, msg["error"]["code"])
            self.assertEqual(data_code, msg["error"]["data"]["code"])
            self.assertLessEqual(len(msg["error"]["message"]), 256)
            if truncated:
                self.assertIs(True, msg["error"]["data"].get("truncated"))
                self.assertEqual({"code", "truncated"}, set(msg["error"]["data"]), "降级时只留轻量 data")
            else:
                self.assertNotIn("truncated", msg["error"]["data"], "没超限的话不用降级")
        conn.request(15, "ycp/ping")
        self.assertTrue(conn.read()["result"]["pong"], "降级后连接还能接着用")


    def test_pump_exits_on_unsubscribe_and_frame_rejects_nonfinite(self):
        # 外部退订后 ycp-pump 线程 1 秒内退出，不空转
        conn, hub = self.connect()
        conn.ready()
        conn.initialize()
        conn.request(2, "ycp/subscribe", types=None)
        sub_resp = conn.read()
        self.assertTrue(sub_resp["result"]["subscribed"])
        sub_id = conn.session._subs[0]
        # 泵线程在订阅响应之后才起：最多等 1 秒等它出现（等状态，不假设读完响应就已存在）
        deadline, pumps = time.monotonic() + 1.0, []
        while True:
            pumps = [t for t in threading.enumerate() if t.name == "ycp-pump" and t.is_alive()]
            if pumps or time.monotonic() >= deadline: break
            time.sleep(0.01)
        self.assertTrue(pumps, "订阅后 1 秒内应有 ycp-pump 线程")
        hub.unsubscribe(sub_id)
        self.assertTrue(wait_for(lambda: not any(t.is_alive() for t in pumps), timeout=1.0),
                        "外部退订后 ycp-pump 线程未在 1 秒内退出")

        # dispatcher 返回非有限浮点时回 -32603 SERIALIZATION_ERROR，连接不断
        def dispatcher(method, params, cancel_event):
            if method == "bot.nan":
                return {"value": float("nan")}
            if method == "bot.inf":
                return {"value": float("inf")}
            return {"ok": True}

        for rid, method in ((11, "bot.nan"), (12, "bot.inf")):
            c, _ = self.connect(dispatcher=dispatcher)
            c.ready()
            c.initialize()
            c.request(rid, method)
            err = c.read()
            self.assertEqual(rid, err["id"], err)
            self.assertEqual(-32603, err["error"]["code"], err)
            self.assertEqual("SERIALIZATION_ERROR", err["error"]["data"]["code"], err)
            c.request(rid + 100, "ycp/ping")
            self.assertTrue(c.read()["result"]["pong"], "连接应继续可用")
            c.close()



if __name__ == "__main__":
    unittest.main()
