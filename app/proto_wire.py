#!/usr/bin/env python3
"""YCP v1 的纯标准库 JSON-RPC 2.0 传输、握手和事件内核。

Input:  一条连接（reader.readline / write_fn(bytes) / close_fn）、EventHub、dispatcher(method, params, cancel_event)
Output: ycp/ready、initialize、ycp/ping、ycp/subscribe、ycp/shutdown、ycp/exit、$/cancelRequest 的应答和 ycp/event 事件流
Pos:    与 app/acp.py 同层的协议内核（ACP 是客户端，这里是对端服务端）；不含 bridge/tasks 依赖，业务方法由调用方注入；
        只做 YCP v1 的传输和握手硬检查：多路并发、环缓重放、每连接背压、帧上限和取消都在这里；时间只经同目录 tz.py。
"""
import concurrent.futures
import importlib.util
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import uuid
from collections import deque

PROTOCOL_VERSION = "1.0"
MAX_LINE = 8 * 1024 * 1024           # 一帧（不含换行）的硬上限
RING_CAP = 2048                      # 环缓条数上限
RING_MAX_BYTES = 16 * 1024 * 1024    # 环缓字节上限
CLIENT_QUEUE_CAP = 2048              # 单订阅者积压条数上限
CLIENT_QUEUE_BYTES = 4 * 1024 * 1024  # 单订阅者积压字节上限
ERROR_CODES = {
    "AUTH_REQUIRED": -32000, "UNSUPPORTED_VERSION": -32001, "NOT_FOUND": -32002, "CONFLICT": -32003,
    "POLICY_BLOCKED": -32004, "QUOTA_OR_RATE_LIMITED": -32005, "EXECUTION_TIMEOUT": -32006,
    "NOT_INITIALIZED": -32007, "CANCELLED": -32800}
_NAME_BY_CODE = {code: name for name, code in ERROR_CODES.items()}
_VERSION = re.compile(r"^1(\.\d+)*$")   # YCP v1：主版本 1，1.x 向下兼容
log = logging.getLogger("bridge")


def _load_tz():
    """同目录 tz.py（实例时区的唯一入口）：按真实文件+文件状态+真实目录做键，进程里只载一份；不引 bridge/tasks。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tz.py"); st = os.stat(path)
    key = "yb_tz_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, path)
        sys.modules[key] = importlib.util.module_from_spec(spec); spec.loader.exec_module(sys.modules[key])
    return sys.modules[key]


def iso_now():
    """UTC ISO-8601，带毫秒（2026-12-22T08:00:00.123Z）；时区只经同目录 tz.py。"""
    tmod = _load_tz(); now = tmod.now({"timezone": tmod.UTC})
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _reject_nonfinite_constant(value):
    raise ValueError("non-finite constant not allowed: " + str(value))


def _decode(text):
    """解一帧 JSON；拒绝 NaN/Infinity/-Infinity 等非有限常量，抛 ValueError。"""
    return json.loads(text, parse_constant=_reject_nonfinite_constant)


def _size(obj):
    # 一条记录的线上字节数（不含换行）；落环缓前先算好，背压和重放共用
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _match(types, event_type):
    """订阅过滤：None/空表全收；精确匹配；尾缀 `*` 通配（`bot.*`）。"""
    if not types:
        return True
    return any(p in ("*", event_type) or (p.endswith("*") and event_type.startswith(p[:-1])) for p in types if isinstance(p, str))


def _merge_delta(sub, ev):
    # 队列满时把 delta 并进尾部同一 (turnId, msgSeq) 的增量；两 append 拼、replace 覆盖，尾部新建 dict（环缓那份不动）。
    if ev.get("type") != "bot.message.delta" or not sub["queue"]:
        return False
    tail, tail_size = sub["queue"][-1]
    if tail.get("type") != "bot.message.delta":
        return False
    old, new = tail.get("data") or {}, ev.get("data") or {}
    if (old.get("turnId"), old.get("msgSeq")) != (new.get("turnId"), new.get("msgSeq")):
        return False
    if "mode" in old or "mode" in new:
        old_mode = old.get("mode") if "mode" in old else ("replace" if old.get("op") == "replace" else "append")
        new_mode = new.get("mode") if "mode" in new else ("replace" if new.get("op") == "replace" else "append")
        data = dict(old)
        data.pop("delta", None)
        data.pop("text", None)
        if new_mode == "replace":
            data["mode"] = "replace"
            data["text"] = new.get("text") if new.get("text") is not None else (new.get("delta") or "")
        elif old_mode == "replace":
            data["mode"] = "replace"
            data["text"] = (old.get("text") or "") + (new.get("delta") or "")
        else:
            data["mode"] = "append"
            data["delta"] = (old.get("delta") or "") + (new.get("delta") or "")
        folded = dict(tail, seq=ev.get("seq"), ts=ev.get("ts"), data=data)
    else:
        if new.get("op") == "replace":
            merged = new.get("delta") or ""
        else:
            merged = (old.get("delta") or "") + (new.get("delta") or "")
        op = "replace" if "replace" in (old.get("op"), new.get("op")) else "append"
        folded = dict(tail, seq=ev.get("seq"), ts=ev.get("ts"), data=dict(old, delta=merged, op=op))
    size = _size(folded)
    if sub["bytes"] - tail_size + size > CLIENT_QUEUE_BYTES:
        return False
    sub["queue"][-1] = (folded, size)
    sub["bytes"] += size - tail_size
    return True


class YcpError(Exception):
    """协议层错误：code 是 ERROR_CODES 里的数，data_code 是给机器看的 ASCII 原因。"""

    def __init__(self, code, message="", data_code="", data=None):
        self.code = int(code)
        self.message = message or _NAME_BY_CODE.get(self.code, "ERROR")
        self.data_code = data_code or _NAME_BY_CODE.get(self.code, "ERROR")
        self.data = data
        super().__init__(f"{self.code} {self.message}")

    def to_error_obj(self):
        data = dict(self.data) if isinstance(self.data, dict) else {}
        data["code"] = self.data_code
        return {"code": self.code, "message": self.message, "data": data}


class EventHub:
    """进程内事件环缓：单调 seq、双上限淘汰、按订阅者过滤的有界队列；publish 不阻塞，重放和实时无缝隙。"""

    def __init__(self):
        self._cond = threading.Condition()
        self.boot_id = str(uuid.uuid4())
        self.seq = 0
        self.evicted = 0
        self._ring = deque()      # (event, size)
        self._ring_bytes = 0
        self._subs = {}           # sub_id -> {"queue": deque[(event, size)], "bytes": int, "types": list|None}

    def snapshot_anchor(self):
        with self._cond:
            return self.boot_id, self.seq

    def publish(self, event_type, data):
        with self._cond:
            self.seq += 1
            ev = {"bootId": self.boot_id, "seq": self.seq, "ts": iso_now(), "type": event_type, "data": data}
            size = _size(ev)
            self._ring.append((ev, size))
            self._ring_bytes += size
            before = self.evicted
            while len(self._ring) > RING_CAP or (self._ring_bytes > RING_MAX_BYTES and len(self._ring) > 1):
                _, old = self._ring.popleft()
                self._ring_bytes -= old
                self.evicted += 1
            if self.evicted != before:
                log.warning("ycp ring evicted %d event(s) at seq=%d", self.evicted - before, self.seq)
            for sub in self._subs.values():
                self._deliver(sub, ev, size)
            if self._subs:
                self._cond.notify_all()
            return ev

    def _deliver(self, sub, ev, size):
        # 队列满先并增量；仍满就清空积压改推一条 resync，绝不阻塞 publish
        if not _match(sub["types"], ev["type"]):
            return
        full = len(sub["queue"]) >= CLIENT_QUEUE_CAP or sub["bytes"] + size > CLIENT_QUEUE_BYTES
        if full and _merge_delta(sub, ev):
            return
        if not full:
            sub["queue"].append((ev, size)); sub["bytes"] += size
            return
        sub["queue"].clear()
        resync = {"bootId": self.boot_id, "seq": self.seq, "ts": iso_now(), "type": "ycp.stream.resync_required",
                  "data": {"reason": "backpressure", "bootId": self.boot_id, "currentSeq": self.seq}}
        rsize = _size(resync)
        sub["queue"].append((resync, rsize)); sub["bytes"] = rsize

    def subscribe(self, boot_id=None, since_seq=None, types=None):
        """原子判定 resyncRequired 并登记实时订阅，返回 (subId, 响应, 重放事件表)。"""
        with self._cond:
            wanted = ([types] if isinstance(types, str) else
                      [x for x in types if isinstance(x, str)] if isinstance(types, (list, tuple)) else None)
            resync = bool(boot_id is not None and boot_id != self.boot_id)
            if since_seq is not None:
                bad = isinstance(since_seq, bool) or not isinstance(since_seq, int)
                if bad or since_seq < 0 or since_seq > self.seq:
                    resync = True
                elif since_seq < self.seq:
                    first = self._ring[0][0]["seq"] if self._ring else self.seq
                    resync = since_seq + 1 < first
            replay = [] if resync or since_seq is None else [
                ev for ev, _ in self._ring if ev["seq"] > since_seq and _match(wanted, ev["type"])]
            sub_id = str(uuid.uuid4())
            self._subs[sub_id] = {"queue": deque(), "bytes": 0, "types": wanted}
            info = {"subscribed": True, "bootId": self.boot_id, "currentSeq": self.seq, "resyncRequired": resync}
            return sub_id, info, replay

    def unsubscribe(self, sub_id):
        with self._cond:
            self._subs.pop(sub_id, None)

    def has_subscriber(self, sub_id):
        with self._cond:
            return sub_id in self._subs

    def next_event(self, sub_id, timeout=0.5):
        """等这个订阅者的下一条事件；超时或订阅已撤返回 None。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while True:
                sub = self._subs.get(sub_id)
                if sub is None:
                    return None
                if sub["queue"]:
                    ev, size = sub["queue"].popleft()
                    sub["bytes"] -= size
                    return ev
                left = deadline - time.monotonic()
                if left <= 0: return None
                self._cond.wait(left)


class ClientSession:
    """一条 YCP v1 连接：独立读/写线程，业务请求进 8 线程池，握手、订阅、背压和帧上限硬检查都在这里。
    reader 是二进制流（readline(n)）；write_fn(bytes) 只由写线程调用；close_fn() 关底层传输；on_close 在收尾后调一次。
    """

    def __init__(self, reader, write_fn, close_fn, hub, dispatcher, server_info, capabilities, on_close=None):
        self.reader, self.write_fn, self.close_fn = reader, write_fn, close_fn
        self.hub, self.dispatcher = hub, dispatcher
        self.server_info, self.capabilities, self.on_close = dict(server_info or {}), dict(capabilities or {}), on_close
        self._cond = threading.Condition()
        self._initialized = self._closed = self._finished = False
        self._out = queue.Queue()
        self._subs = []
        self._cancels = {}
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="ycp-request")
        self._writer = threading.Thread(target=self._write_loop, name="ycp-writer", daemon=True)
        self._writer.start()
        self._enqueue(self._frame({"jsonrpc": "2.0", "method": "ycp/ready",
                                   "params": {"bootId": self.hub.boot_id}})[0])
        self._reader_thread = threading.Thread(target=self._read_loop, name="ycp-reader", daemon=True)
        self._reader_thread.start()

    def close(self, reason="closed"):
        # 收尾：写线程把已排队帧冲刷完后关底层传输；重复调用无害
        with self._cond:
            if self._closed: return
            self._closed = True
        log.warning("ycp session closing: %s", reason)
        self._out.put(None)

    def _finish_close(self):
        # 写线程走到队尾时收尾：关传输、撤订阅、停线程池、回调 on_close，只做一次
        with self._cond:
            if self._finished:
                return
            self._finished = self._closed = True
        try:
            self.close_fn()
        except (OSError, ValueError) as exc:
            log.warning("ycp session close_fn failed: %s", exc)
        for sub_id in self._subs:
            self.hub.unsubscribe(sub_id)
        self._pool.shutdown(wait=False, cancel_futures=True)
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception as exc:   # 回调是调用方的代码，收尾错误不能把会话关闭吞掉
                log.warning("ycp on_close failed: %r", exc)

    def _frame(self, obj):
        """编码一帧；返回 (bytes, 原因)。原因非空表示这帧不能发（太大或不可序列化）。"""
        try:
            data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            return None, f"encode_error: {exc}"
        if len(data) > MAX_LINE:
            return None, "frame_too_large"
        return data + b"\n", ""

    def _enqueue(self, frame):
        if frame is not None:
            self._out.put(frame)

    def _write_loop(self):
        while True:
            frame = self._out.get()
            if frame is None:
                self._finish_close(); return "closed"
            try:
                self.write_fn(frame)
            except (OSError, ValueError) as exc:
                log.warning("ycp session write failed: %s", exc)
                self._finish_close()
                return "write_error"

    def _send_result(self, rid, result):
        frame, why = self._frame({"jsonrpc": "2.0", "id": rid, "result": result})
        if why == "frame_too_large":
            self._send_error(rid, -32603, "response too large", "RESPONSE_TOO_LARGE")
        elif why:
            self._send_error(rid, -32603, "response not serializable", "SERIALIZATION_ERROR")
        else:
            self._enqueue(frame)

    def _send_error(self, rid, code, message, data_code, extra=None):
        """回一条错误帧；message/extra 大到超帧上限（或编不出来）就降级成最小安全错误帧，绝不让错误回执本身发不出去。"""
        text = str(message)
        data = dict(extra) if isinstance(extra, dict) else {}
        data["code"] = data_code
        frame, why = self._frame({"jsonrpc": "2.0", "id": rid,
                                  "error": {"code": code, "message": text[:200], "data": data}})
        if why:   # 超 8 MiB 或 extra 不可序列化：只留最小字段，标 truncated，保住 jsonrpc/id/code
            frame, why = self._frame({"jsonrpc": "2.0", "id": rid,
                                      "error": {"code": code, "message": text[:256],
                                                "data": {"code": data_code, "truncated": True}}})
        if why:
            log.warning("ycp error frame dropped: %s", why)
            return
        self._enqueue(frame)

    def _send_event(self, ev):
        """发一条 ycp/event；超帧上限就改发一条 resync（事件不能把连接写死）。"""
        frame, why = self._frame({"jsonrpc": "2.0", "method": "ycp/event", "params": ev})
        if why:
            return self._send_resync("frame_too_large" if why == "frame_too_large" else "encode_error")
        self._enqueue(frame)

    def _send_resync(self, reason):
        ev = {"bootId": self.hub.boot_id, "seq": self.hub.seq, "ts": iso_now(), "type": "ycp.stream.resync_required",
              "data": {"reason": reason, "bootId": self.hub.boot_id, "currentSeq": self.hub.seq}}
        self._enqueue(self._frame({"jsonrpc": "2.0", "method": "ycp/event", "params": ev})[0])

    def _readline(self):
        # 读一行；返回 (原始字节, 原因)。原因为空表示读到了（EOF 时是 b""）
        try:
            return self.reader.readline(MAX_LINE + 1), ""
        except (OSError, ValueError) as exc:
            return None, f"read_error: {exc}"

    def _read_loop(self):
        while not self._closed:
            raw, why = self._readline()
            if why:
                log.warning("ycp session %s", why)
                self.close("read_error"); return why
            if not raw:
                if not self._closed:
                    self._pool.shutdown(wait=True)   # 等已提交的在途业务请求把回帧排进 _out，再按序关连接
                self.close("eof"); return "eof"
            try:
                self._handle_line(raw)
            except Exception as exc:   # 协议内核不能把单帧的解析炸点变成整条连接静默停住
                log.warning("ycp session handler failed: %r", exc)
                self._send_error(None, -32603, "internal error", "INTERNAL_ERROR")
        return "closed"

    def _drain(self):
        """丢掉超限帧剩下的部分直到换行；返回原因（空串表示排空成功）。"""
        while True:
            raw, why = self._readline()
            if why: self.close("read_error"); return why
            if not raw: self.close("eof"); return "eof"
            if raw.endswith(b"\n"):
                return ""

    def _parse(self, body):
        # 解一帧；返回 (消息, 问题)。问题非空时是 (code, message, dataCode)
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            return None, (-32700, f"invalid utf-8: {exc.reason}", "INVALID_UTF8")
        try:
            msg = _decode(text)
        except ValueError as exc:
            return None, (-32700, f"invalid json: {exc}"[:160], "PARSE_ERROR")
        if not isinstance(msg, dict):
            return None, (-32600, "not a json object", "INVALID_REQUEST")
        return msg, None

    def _handle_line(self, raw):
        body = raw[:-1] if raw.endswith(b"\n") else raw
        if len(body) > MAX_LINE:
            self._send_error(None, -32600, "frame too large", "FRAME_TOO_LARGE")
            if not raw.endswith(b"\n"):
                self._drain()   # 先回执再排空：对端一直不补换行也能看到错误
            return
        if body.endswith(b"\r"): body = body[:-1]
        msg, problem = self._parse(body)
        if problem: return self._send_error(None, *problem)
        self._dispatch(msg)

    def _dispatch(self, msg):
        method = msg.get("method")
        if not isinstance(method, str):
            if "id" in msg and not ("result" in msg or "error" in msg):
                self._send_error(msg["id"], -32600, "method must be a string", "INVALID_REQUEST")
            return          # 客户端发来的响应：这一侧从不发请求，不收
        rid = msg.get("id")
        request = "id" in msg
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "initialize":
            if request:
                self._initialize(rid, params)
        elif method == "$/cancelRequest":
            pending = params.get("id")
            if isinstance(pending, (str, int, float)) and (ev := self._cancels.get(pending)) is not None:
                ev.set()
        elif method == "ycp/exit":
            self.close("client_exit")
        elif not self._initialized:
            if request:
                self._send_error(rid, ERROR_CODES["NOT_INITIALIZED"], "initialize first", "NOT_INITIALIZED")
        elif method == "ycp/ping":
            if request:
                self._send_result(rid, {"pong": True, "bootId": self.hub.boot_id, "seq": self.hub.seq, "ts": iso_now()})
        elif method == "ycp/subscribe":
            if request:
                self._subscribe(rid, params)
        elif method == "ycp/shutdown":
            if request:
                self._send_result(rid, {"ok": True})
            self.close("shutdown")
        elif request:
            self._submit(rid, method, params)   # 未知通知按 JSON-RPC 2.0 静默忽略

    def _initialize(self, rid, params):
        ver = params.get("protocolVersion")
        if not isinstance(ver, str) or not _VERSION.match(ver):
            return self._send_error(rid, ERROR_CODES["UNSUPPORTED_VERSION"],
                                    f"unsupported protocol version: {ver!r}; supported: 1.x", "UNSUPPORTED_VERSION")
        self._initialized = True
        self._send_result(rid, {"protocolVersion": PROTOCOL_VERSION, "bootId": self.hub.boot_id, "domains": ["bot"],
                                "serverInfo": dict(self.server_info), "capabilities": dict(self.capabilities),
                                "deprecations": []})

    def _subscribe(self, rid, params):
        """先回响应，再按序冲刷重放事件和实时事件：订阅登记在锁内完成，两者之间没有缝隙；会话已经关了要退订回去。"""
        types = params.get("types")
        if types is not None and not (isinstance(types, list) and all(isinstance(t, str) for t in types)):
            return self._send_error(rid, -32602, "types must be a list of strings", "INVALID_PARAMS")
        if self._closed: return   # 已在收尾：不登记，也不回响应
        sub_id, info, replay = self.hub.subscribe(params.get("bootId"), params.get("sinceSeq"), types)
        with self._cond:   # 登记完再在锁里看一次：这期间会话关了，当场退订，不留没人取的永久空订阅
            if self._closed:
                self.hub.unsubscribe(sub_id); return
            self._subs.append(sub_id)
        self._send_result(rid, info)
        for ev in replay:
            self._send_event(ev)
        threading.Thread(target=self._pump, args=(sub_id,), name="ycp-pump", daemon=True).start()

    def _pump(self, sub_id):
        while not self._closed:
            ev = self.hub.next_event(sub_id)
            if ev is not None:
                self._send_event(ev)
                continue
            if not self.hub.has_subscriber(sub_id):
                break

    def _submit(self, rid, method, params):
        """业务请求交给 8 线程池：慢调用绝不堵住读线程上的 ping 和其他请求。"""
        ev, key = threading.Event(), rid if isinstance(rid, (str, int, float)) else None
        if key is not None:
            self._cancels[key] = ev
        try:
            self._pool.submit(self._run, rid, method, params, ev)
        except (RuntimeError, ValueError) as exc:
            if key is not None:
                self._cancels.pop(key, None)
            self._send_error(rid, -32603, f"request rejected: {exc}"[:160], "INTERNAL_ERROR")

    def _run(self, rid, method, params, cancel_event):
        """跑一个业务请求并把结果/错误写成响应；YcpError 走标准错误对象。"""
        try:
            result = self.dispatcher(method, params, cancel_event)
        except YcpError as exc:
            self._send_error(rid, exc.code, exc.message, exc.data_code, exc.data)
            return "ycp_error"
        except Exception as exc:   # dispatcher 是调用方代码：记日志并回标准 -32603
            log.warning("ycp dispatcher failed for %s: %r", method, exc)
            self._send_error(rid, -32603, "internal error", "INTERNAL_ERROR")
            return "internal_error"
        finally:
            if isinstance(rid, (str, int, float)):
                self._cancels.pop(rid, None)
        self._send_result(rid, result)
