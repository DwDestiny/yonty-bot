"""proto 端到端行为测试：真守护进程/套接字/代理/参考客户端、standalone 冷启动与安全边界。

Input:  test_accept_flow.Inst 的临时实例（假 Claude/假命令/假 IM）、scripts/proto_proxy.py、
        scripts/proto_client_example.py、scripts/scaffold_manifest.py、app/proto.py
Output: unittest 结果；覆盖完整 Attach 生命周期、standalone 纯 app 冷启动、审批/渠道/禁用策略、UID 与目录边界
Pos:    tests/ 下按功能放的端到端测试（#385）；不连真 IM、不联网、不调真模型
"""
import importlib.util
import json
import os
import select
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROXY = ROOT / "scripts" / "proto_proxy.py"
CLIENT = ROOT / "scripts" / "proto_client_example.py"
MANIFEST = ROOT / "scripts" / "scaffold_manifest.py"
TIMEOUT = 30

CLAUDE_STREAM = r'''#!/usr/bin/env python3
import json, sys
if '--version' in sys.argv[1:]:
    print('claude-code 1.0.0'); sys.exit(0)
sys.stdin.readline() if '--input-format' in sys.argv[1:] else sys.stdin.read()
def p(o): print(json.dumps(o, ensure_ascii=False), flush=True)
p({"type": "system", "subtype": "init", "session_id": "sess-e2e"})
p({"type": "stream_event", "event": {"type": "message_start", "message": {}}})
p({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "你好"}}})
p({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "，世界"}}})
p({"type": "result", "subtype": "success", "result": "换个说法", "is_error": False, "total_cost_usd": 0.1, "session_id": "sess-e2e"})
'''

CLAUDE_REPLY = r'''#!/usr/bin/env python3
import json, sys
if '--version' in sys.argv[1:]:
    print('claude-code 1.0.0'); sys.exit(0)
sys.stdin.readline() if '--input-format' in sys.argv[1:] else sys.stdin.read()
def p(o): print(json.dumps(o, ensure_ascii=False), flush=True)
p({"type": "system", "subtype": "init", "session_id": "sess-standalone"})
p({"type": "result", "subtype": "success", "result": "standalone ok", "is_error": False, "total_cost_usd": 0.01, "session_id": "sess-standalone"})
'''


def _wait(predicate, timeout=10.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _stop_proc(proc, timeout=10.0):
    """只停自己起的那一个进程：先 SIGTERM，等不到再 kill。返回退出码。"""
    if proc is None:
        return None
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    return proc.poll()


def _fake_on(cfg):
    cfg["channels"]["fake"] = {"enabled": True, "cards": True, "owner_id": A.OWNER}


def _app_only_on(cfg):
    cfg["channels"]["feishu"]["enabled"] = False
    cfg["channels"]["wecom"]["enabled"] = False
    cfg["channels"]["app"] = {"enabled": True, "owner_id": "app_owner"}


class RpcError(Exception):
    def __init__(self, error):
        self.error = error if isinstance(error, dict) else {}
        self.code = self.error.get("code")
        self.data = self.error.get("data") if isinstance(self.error.get("data"), dict) else {}
        super().__init__("%s: %s" % (self.code, self.error.get("message")))


class YcpClient:
    """按行读写的 YCP 客户端：每条 stdout 行必须是合法 JSON-RPC 2.0，事件先存进 events。"""

    def __init__(self, read_fd, send_bytes):
        self.fd = read_fd
        self._send = send_bytes
        self._buf = b""
        self._next_id = 0
        self.ready = None
        self.events = []

    def send(self, method, params=None, rid=None):
        msg = {"jsonrpc": "2.0"}
        if rid is not None:
            msg["id"] = rid
        msg["method"] = method
        msg["params"] = params if params is not None else {}
        self._send((json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))

    def _line(self, timeout):
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("timed out waiting for a protocol line")
            ready, _, _ = select.select([self.fd], [], [], left)
            if not ready:
                raise TimeoutError("timed out waiting for a protocol line")
            chunk = os.read(self.fd, 65536)
            if not chunk:
                raise EOFError("protocol stream closed")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode("utf-8", "replace")

    def _message(self, timeout):
        raw = self._line(timeout)
        try:
            msg = json.loads(raw)
        except ValueError as exc:
            raise AssertionError("non-JSON protocol stdout line: %r" % (raw,)) from exc
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            raise AssertionError("stdout line is not a JSON-RPC 2.0 object: %r" % (raw,))
        if "method" in msg:
            if not isinstance(msg.get("method"), str):
                raise AssertionError("invalid notification: %r" % (raw,))
            if msg["method"] == "ycp/ready":
                self.ready = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            elif msg["method"] == "ycp/event":
                params = msg.get("params")
                if not isinstance(params, dict) or not isinstance(params.get("type"), str):
                    raise AssertionError("invalid event frame: %r" % (raw,))
                self.events.append(params)
        elif "id" not in msg or not ("result" in msg or "error" in msg):
            raise AssertionError("invalid JSON-RPC response: %r" % (raw,))
        return msg

    def wait_ready(self, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        while self.ready is None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("no ycp/ready received")
            self._message(left)
        return self.ready

    def request(self, method, params=None, timeout=TIMEOUT):
        self._next_id += 1
        rid = self._next_id
        self.send(method, params, rid)
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("no response for %s" % method)
            msg = self._message(left)
            if "id" in msg and msg.get("id") == rid and "method" not in msg:
                if "error" in msg:
                    raise RpcError(msg["error"])
                return msg.get("result")

    def wait_event(self, predicate, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        while True:
            for ev in self.events:
                if predicate(ev):
                    return ev
            left = deadline - time.monotonic()
            if left <= 0:
                raise AssertionError("timed out waiting for event; seen=%r" % (self.events[-5:],))
            msg = self._message(left)
            if "method" not in msg and "error" in msg:
                raise RpcError(msg["error"])

    def assert_no_non_json_tail(self):
        """剩下的字节也必须按 NDJSON 逐行是合法 JSON-RPC，不能混日志。"""
        chunks = [self._buf]
        while True:
            try:
                chunk = os.read(self.fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            chunks.append(chunk)
        raw = b"".join(chunks)
        self._buf = b""
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError as exc:
                raise AssertionError("non-JSON protocol tail: %r" % (line,)) from exc
            self.assert_jsonrpc(msg)

    @staticmethod
    def assert_jsonrpc(msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            raise AssertionError("not JSON-RPC 2.0: %r" % (msg,))


def _proxy_env(inst):
    return inst.clean_env()


def _socket_client(sock):
    return YcpClient(sock.fileno(), sock.sendall)


def _proxy_client(proc):
    return YcpClient(proc.stdout.fileno(), lambda data: (proc.stdin.write(data), proc.stdin.flush()))


def _close_pipe_streams(proc):
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream is not None:
                stream.close()
        except OSError:
            pass


def _cleanup_proc(proc):
    try:
        _stop_proc(proc)
    finally:
        _close_pipe_streams(proc)


class ProtoE2ETest(unittest.TestCase):
    def _stderr(self, proc):
        if proc.stderr is None or proc.stderr.closed:
            return ""
        return proc.stderr.read().decode("utf-8", "replace")

    def test_attach_full_lifecycle_and_daemon_survives_shutdown(self):
        e = A.Inst(self, cfg_patch=_fake_on, lead=True)
        # 覆盖假 Claude：吐出两个增量（append）再让结果与累积文本不同（replace），收尾发 final
        (e.bin / "claude").write_text(CLAUDE_STREAM, encoding="utf-8")
        err_path = e.inst / "state" / "daemon-stderr.log"
        env = _proxy_env(e)
        with open(err_path, "wb") as errf:
            daemon = subprocess.Popen([sys.executable, str(e.inst / "bridge.py")], cwd=str(e.inst), env=env,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errf)
        self.addCleanup(_cleanup_proc, daemon)
        sock_path = e.inst / "state" / "proto.sock"

        def listening():
            try:
                st = os.lstat(sock_path)
            except OSError:
                return False
            return stat.S_ISSOCK(st.st_mode) and st.st_size == 0

        self.assertTrue(_wait(lambda: listening() and daemon.poll() is None, 20), "守护进程要把 proto.sock 建起来")
        self.assertEqual(0o600, stat.S_IMODE(os.stat(sock_path).st_mode), "proto.sock 必须是 0600")

        proxy = subprocess.Popen([sys.executable, str(PROXY), "--instance", str(e.inst)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.addCleanup(_cleanup_proc, proxy)
        client = _proxy_client(proxy)
        ready = client.wait_ready()
        self.assertTrue(ready.get("bootId"))

        init = client.request("initialize", {"protocolVersion": "1.0", "clientInfo": {"name": "e2e", "version": "1"}})
        self.assertEqual("1.0", init.get("protocolVersion"))
        self.assertEqual(init.get("bootId"), ready.get("bootId"))
        sub = client.request("ycp/subscribe", {"types": ["bot.*"]})
        self.assertTrue(sub.get("subscribed"))
        self.assertEqual(init.get("bootId"), sub.get("bootId"))
        snap = client.request("bot.snapshot", {})
        self.assertEqual(init.get("bootId"), snap.get("bootId"))
        self.assertIsInstance(snap.get("seq"), int)
        self.assertGreaterEqual(snap.get("seq"), 0)
        ping = client.request("ycp/ping", {})
        self.assertTrue(ping.get("pong"))
        self.assertEqual(init.get("bootId"), ping.get("bootId"))

        ext = {"source": "app", "turnId": "ext-turn-1", "chatId": "chat-e2e", "botTaskId": "task-e2e"}
        sent = client.request("bot.chat.send", {"target": "coordinator", "text": "hello e2e",
                                                "clientMsgId": "e2e-1", "externalRef": ext})
        self.assertTrue(sent.get("accepted"))
        self.assertEqual("coordinator", sent.get("routedTo"))
        turn1 = sent["turnId"]
        self.assertTrue(turn1.startswith("turn_"))

        user_final = client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                       and ev["data"].get("turnId") == turn1 and ev["data"].get("role") == "user")
        self.assertEqual(0, user_final["data"].get("msgSeq"), "用户入站消息固定 msgSeq=0")
        self.assertEqual("hello e2e", user_final["data"].get("text"))
        self.assertEqual(ext, user_final["data"].get("externalRef"))

        asst_final = client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                       and ev["data"].get("turnId") == turn1 and ev["data"].get("role") == "assistant")
        self.assertEqual(1, asst_final["data"].get("msgSeq"), "助手首条回复从 msgSeq=1 起，不与用户撞号")
        self.assertEqual(ext, asst_final["data"].get("externalRef"))
        self.assertEqual("换个说法", asst_final["data"].get("text"))
        deltas = [ev for ev in client.events if ev.get("type") == "bot.message.delta"
                  and ev["data"].get("turnId") == turn1]
        self.assertTrue(deltas, "主控流式回复要发 bot.message.delta")
        self.assertTrue(any(ev["data"].get("mode") == "append" for ev in deltas), deltas)
        self.assertTrue(any(ev["data"].get("mode") == "replace" for ev in deltas), deltas)
        for ev in deltas:
            self.assertEqual(1, ev["data"].get("msgSeq"))
            self.assertEqual(ext, ev["data"].get("externalRef"), ev)
        user_msgs = [ev for ev in client.events if ev.get("type") == "bot.message.final"
                     and ev["data"].get("turnId") == turn1 and ev["data"].get("role") == "user"]
        self.assertTrue(all(ev["data"].get("msgSeq") == 0 for ev in user_msgs))

        help_res = client.request("bot.chat.send", {"target": "coordinator", "text": "/help",
                                                    "clientMsgId": "e2e-help"})
        help_turn = help_res["turnId"]
        help_final = client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                       and ev["data"].get("turnId") == help_turn
                                       and ev["data"].get("role") == "assistant")
        self.assertTrue(help_final["data"].get("text"))
        self.assertEqual(1, help_final["data"].get("msgSeq"))

        members = [m for m in snap.get("members", []) if m.get("status") == "active"]
        self.assertTrue(members, "夹具要有在岗成员才能验 member:<id> 直达")
        member_id = members[0]["id"]
        ext_member = {"source": "app", "turnId": "ext-member", "chatId": "chat-e2e"}
        member_res = client.request("bot.chat.send", {"target": "member:" + member_id, "text": "进展怎么样？",
                                                      "clientMsgId": "e2e-member", "externalRef": ext_member})
        self.assertTrue(member_res.get("accepted"))
        self.assertEqual("member:" + member_id, member_res.get("routedTo"))
        member_turn = member_res["turnId"]
        member_final = client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                         and ev["data"].get("turnId") == member_turn
                                         and ev["data"].get("role") == "assistant")
        self.assertEqual(1, member_final["data"].get("msgSeq"))
        self.assertEqual(ext_member, member_final["data"].get("externalRef"))
        member_user = client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                        and ev["data"].get("turnId") == member_turn and ev["data"].get("role") == "user")
        self.assertEqual(0, member_user["data"].get("msgSeq"))

        hist = client.request("bot.chat.history", {"target": "coordinator", "limit": 200})
        rows = [m for m in hist.get("messages", []) if m.get("turnId") == turn1]
        self.assertEqual({("user", 0), ("assistant", 1)}, {(r.get("role"), r.get("msgSeq")) for r in rows})
        for row in rows:
            self.assertEqual(ext, row.get("externalRef"), row)
        self.assertTrue(any(r.get("role") == "assistant" and r.get("text") == "换个说法" for r in rows))

        cancelled = client.request("bot.chat.cancel", {"turnId": turn1})
        self.assertIsInstance(cancelled.get("cancelled"), bool)

        shutdown = client.request("ycp/shutdown", {})
        self.assertTrue(shutdown.get("ok"))
        rc = proxy.wait(timeout=10)
        stderr = self._stderr(proxy)
        self.assertEqual(0, rc, stderr)
        self.assertNotIn("Traceback", stderr)
        client.assert_no_non_json_tail()
        _close_pipe_streams(proxy)
        self.assertIsNone(daemon.poll(), "Attach 客户端关掉后常驻守护进程必须还活着")
        self.assertTrue(os.path.exists(sock_path), "attached 客户端退出不删守护进程的套接字")

        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(10)
        probe.connect(str(sock_path))
        try:
            c2 = _socket_client(probe)
            c2.wait_ready()
            c2.request("initialize", {"protocolVersion": "1.0", "clientInfo": {"name": "e2e-2", "version": "1"}})
            self.assertTrue(c2.request("ycp/ping", {}).get("pong"))
        finally:
            probe.close()
        rc = _stop_proc(daemon)
        self.assertEqual(0, rc, err_path.read_text(encoding="utf-8", errors="replace")[-2000:])

    def test_standalone_app_only_cold_start_and_clean_stop(self):
        e = A.Inst(self, cfg_patch=_app_only_on, lead=False)
        (e.bin / "claude").write_text(CLAUDE_REPLY, encoding="utf-8")
        tk, P = e.t._me(), e.t._mod("perms")
        st, pid = P.ask(tk, "改配置", "独立模式审批", ["第一行"], {"type": "psecret", "ref": "ps-standalone",
                                                              "spec": {"project": "proj", "name": "token"}},
                        subject="主控", can_always=False)
        self.assertEqual("pending", st)
        # 纯 app 冷启动：把三个渠道都关掉，等 --standalone 启用内存 app 渠道
        e.t.fsio.patch_json(str(e.inst / "config.json"),
                            {"channels": {"feishu": {"enabled": False}, "wecom": {"enabled": False},
                                          "app": {"enabled": False}}})
        log_path = e.inst / "logs" / "bridge.log"
        offset = log_path.stat().st_size if log_path.exists() else 0
        env = _proxy_env(e)
        proxy = subprocess.Popen([sys.executable, str(PROXY), "--instance", str(e.inst), "--standalone"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.addCleanup(_cleanup_proc, proxy)
        client = _proxy_client(proxy)
        ready = client.wait_ready()
        self.assertTrue(ready.get("bootId"))
        init = client.request("initialize", {"protocolVersion": "1.0", "clientInfo": {"name": "standalone", "version": "1"}})
        self.assertEqual(init.get("bootId"), ready.get("bootId"))
        client.request("ycp/subscribe", {"types": ["bot.*"]})
        snap = client.request("bot.snapshot", {})
        self.assertEqual(init.get("bootId"), snap.get("bootId"))
        self.assertIn("channels", snap)
        self.assertTrue(any(c.get("name") == "app" for c in snap.get("channels", [])), snap.get("channels"))

        sent = client.request("bot.chat.send", {"target": "coordinator", "text": "hello standalone",
                                                "clientMsgId": "standalone-1"})
        turn = sent["turnId"]
        final = client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                  and ev["data"].get("turnId") == turn and ev["data"].get("role") == "assistant")
        self.assertEqual("standalone ok", final["data"].get("text"))

        listing = client.request("bot.approvals.list", {"status": "pending"})
        pending = [x for x in listing.get("approvals", []) if x.get("id") == pid]
        self.assertEqual(1, len(pending), listing)
        decided = client.request("bot.approvals.decide", {"approvalId": pid, "decision": "allow_once"})
        self.assertTrue(decided.get("ok"))
        self.assertEqual(("allowed", "allow_once"),
                         (decided["approval"].get("status"), decided["approval"].get("decision")))
        resolved = client.wait_event(lambda ev: ev.get("type") == "bot.approval.resolved"
                                     and ev["data"].get("approval", {}).get("id") == pid)
        self.assertNotIn("nonce", json.dumps(resolved, ensure_ascii=False))

        self.assertTrue(client.request("ycp/shutdown", {}).get("ok"))
        rc = proxy.wait(timeout=10)
        stderr = self._stderr(proxy)
        self.assertEqual(0, rc, stderr)
        self.assertNotIn("no channel is enabled", stderr)
        self.assertNotIn("Traceback", stderr)
        client.assert_no_non_json_tail()
        _close_pipe_streams(proxy)
        new_log = log_path.read_text(encoding="utf-8", errors="replace")[offset:] if log_path.exists() else ""
        self.assertNotIn("no channel is enabled", new_log)
        self.assertNotIn("ERROR", new_log)
        self.assertNotIn("Traceback", new_log)
        self.assertFalse((e.inst / "state" / "proto.sock").exists(), "standalone 停服要删掉自己的套接字")

    def test_task_progress_event_broadcast_on_task_tick(self):
        """任务新建、推进时 task_tick 广播 bot.task.progress（带 externalRef）；同状态重复 tick 不重复推。"""
        e = A.Inst(self, cfg_patch=_fake_on, lead=True)
        server = e.b.proto_start()
        self.assertIsNotNone(server, "协议服务要能在假 IM 实例上起来")
        self.addCleanup(lambda: e.b.proto_stop())
        sock_path = e.inst / "state" / "proto.sock"
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(TIMEOUT)
        sock.connect(str(sock_path))
        self.addCleanup(sock.close)
        client = _socket_client(sock)
        client.wait_ready()
        client.request("initialize", {"protocolVersion": "1.0", "clientInfo": {"name": "task-progress", "version": "1"}})
        client.request("ycp/subscribe", {"types": ["bot.*"]})

        ext = {"source": "app", "turnId": "ext-task-progress", "chatId": "chat-progress", "botTaskId": "bot-task-progress"}
        sent = client.request("bot.chat.send", {"target": "coordinator", "text": "记一条进展",
                                                "clientMsgId": "progress-seed", "externalRef": ext})
        turn_id = sent["turnId"]
        client.wait_event(lambda ev: ev.get("type") == "bot.message.final"
                                      and ev["data"].get("turnId") == turn_id
                                      and ev["data"].get("role") == "assistant")
        self.assertEqual(ext, e.b.PROTO.handlers.external_ref_of(turn_id))

        task = e.task(title="进展广播", status="running", launched=time.time(), origin={
            "channel": "app", "chat_type": "p2p", "chat_id": "proto", "message_id": turn_id, "key": "p2p:proto"})
        tid = task["id"]
        e.t.event(tid, "progress", "第一段进展", quiet=True)
        e.b.task_tick()
        ev = client.wait_event(lambda x: x.get("type") == "bot.task.progress"
                               and x["data"].get("taskId") == tid)
        data, cur = ev["data"], e.t.load(tid)
        self.assertEqual("running", data.get("status"))
        self.assertEqual(e.t.ref(cur), data.get("ref"))
        self.assertEqual(cur.get("project") or "", data.get("project"))
        self.assertEqual("progress", data.get("eventKind"))
        self.assertEqual("第一段进展", data.get("summary"))
        self.assertEqual(ext, data.get("externalRef"))

        e.b.task_tick()
        e.b.PROTO.hub.publish("bot.test.marker", {"n": 1})
        client.wait_event(lambda x: x.get("type") == "bot.test.marker" and x["data"].get("n") == 1)
        hits = [x for x in client.events if x.get("type") == "bot.task.progress" and x["data"].get("taskId") == tid]
        self.assertEqual(1, len(hits), "同状态重复 task_tick 不应重复推送")

        e.t.update(tid, status="done")
        e.t.event(tid, "done", "全部做完", quiet=True)
        e.b.task_tick()
        done = client.wait_event(lambda x: x.get("type") == "bot.task.progress"
                                 and x["data"].get("taskId") == tid and x["data"].get("status") == "done")
        self.assertEqual(e.t.ref(e.t.load(tid)), done["data"].get("ref"))
        self.assertEqual(cur.get("project") or "", done["data"].get("project"))
        self.assertEqual("done", done["data"].get("eventKind"))
        self.assertEqual("全部做完", done["data"].get("summary"))
        self.assertEqual(ext, done["data"].get("externalRef"))

        e.b.task_tick()
        e.b.PROTO.hub.publish("bot.test.marker", {"n": 2})
        client.wait_event(lambda x: x.get("type") == "bot.test.marker" and x["data"].get("n") == 2)
        hits = [x for x in client.events if x.get("type") == "bot.task.progress" and x["data"].get("taskId") == tid]
        self.assertEqual(2, len(hits), "同状态重复 task_tick 不应重复推送")

    def test_member_updated_event_broadcast_on_task_tick(self):
        """成员新增/修改/退场/移除时 task_tick 广播 bot.member.updated；首次巡检只记基线，无变更不重复推。"""
        e = A.Inst(self, cfg_patch=_fake_on, lead=True)
        server = e.b.proto_start()
        self.assertIsNotNone(server, "协议服务要能在假 IM 实例上起来")
        self.addCleanup(lambda: e.b.proto_stop())
        sock_path = e.inst / "state" / "proto.sock"
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(TIMEOUT)
        sock.connect(str(sock_path))
        self.addCleanup(sock.close)
        client = _socket_client(sock)
        client.wait_ready()
        client.request("initialize", {"protocolVersion": "1.0", "clientInfo": {"name": "member-sync", "version": "1"}})
        client.request("ycp/subscribe", {"types": ["bot.*"]})

        e.b.task_tick()
        e.b.PROTO.hub.publish("bot.test.marker", {"n": 1})
        client.wait_event(lambda x: x.get("type") == "bot.test.marker" and x["data"].get("n") == 1)
        self.assertEqual([], [x for x in client.events if x.get("type") == "bot.member.updated"],
                         "首次巡检只记成员基线，不应刷屏")

        tk = e.t._me()
        secret = "MEMBER-PRIVATE-VALUE-123"
        rec = {"repo": str(e.repo), "project": "proj", "role": "开发", "line": "", "agent": "claude",
               "model": "sonnet", "status": "active", "created": time.time(), "by": "test", "secret": secret}
        member, err = e.t.members.create(tk, rec, "验证成员")
        self.assertIsNotNone(member, err)
        mid = member["name"]

        e.b.task_tick()
        added = client.wait_event(lambda ev: ev.get("type") == "bot.member.updated"
                                  and ev["data"].get("memberId") == mid and ev["data"].get("action") == "added")
        payload = added["data"]["member"]
        self.assertEqual("验证成员", payload.get("displayName"))
        self.assertEqual(("active", "sonnet"), (payload.get("status"), payload.get("model")))
        self.assertTrue(set(payload) <= {"id", "displayName", "role", "project", "line", "harness", "model", "status", "pendingCount"}, payload)
        self.assertNotIn(secret, json.dumps(added, ensure_ascii=False), "成员广播只带脱敏后的列表字段")

        e.t.members.patch(tk, mid, model="opus")
        e.b.task_tick()
        updated = client.wait_event(lambda ev: ev.get("type") == "bot.member.updated"
                                    and ev["data"].get("memberId") == mid and ev["data"].get("action") == "updated")
        self.assertEqual("opus", updated["data"]["member"].get("model"))
        self.assertNotIn(secret, json.dumps(updated, ensure_ascii=False))

        e.t.members.patch(tk, mid, status="retired")
        e.b.task_tick()
        retired = client.wait_event(lambda ev: ev.get("type") == "bot.member.updated"
                                    and ev["data"].get("memberId") == mid and ev["data"].get("action") == "retired")
        self.assertEqual("retired", retired["data"]["member"].get("status"))
        self.assertNotIn(secret, json.dumps(retired, ensure_ascii=False))

        e.b.task_tick()
        e.b.PROTO.hub.publish("bot.test.marker", {"n": 2})
        client.wait_event(lambda x: x.get("type") == "bot.test.marker" and x["data"].get("n") == 2)
        hits = [x for x in client.events if x.get("type") == "bot.member.updated" and x["data"].get("memberId") == mid]
        self.assertEqual(["added", "updated", "retired"], [x["data"].get("action") for x in hits],
                         "无变更再次 task_tick 不应重复广播")

        with e.t.members.editing(tk) as (ms, _doc):
            ms.pop(mid, None)
        e.b.task_tick()
        removed = client.wait_event(lambda ev: ev.get("type") == "bot.member.updated"
                                    and ev["data"].get("memberId") == mid and ev["data"].get("action") == "removed")
        self.assertNotIn("member", removed["data"], "移除事件不带 member")
        e.b.task_tick()
        e.b.PROTO.hub.publish("bot.test.marker", {"n": 3})
        client.wait_event(lambda x: x.get("type") == "bot.test.marker" and x["data"].get("n") == 3)
        hits = [x for x in client.events if x.get("type") == "bot.member.updated" and x["data"].get("memberId") == mid]
        self.assertEqual(4, len(hits), "移除后无变更再次 task_tick 不应重复广播")

    def test_approvals_bidirectional_sync_channels_configure_and_blocked_policy(self):
        e = A.Inst(self, cfg_patch=_fake_on, lead=True)
        server = e.b.proto_start()
        self.assertIsNotNone(server, "协议服务要能在假 IM 实例上起来")
        self.addCleanup(lambda: e.b.proto_stop())
        sock_path = e.inst / "state" / "proto.sock"
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(TIMEOUT)
        sock.connect(str(sock_path))
        self.addCleanup(sock.close)
        client = _socket_client(sock)
        client.wait_ready()
        client.request("initialize", {"protocolVersion": "1.0", "clientInfo": {"name": "a3", "version": "1"}})
        client.request("ycp/subscribe", {"types": ["bot.*"]})

        tk, P = e.t._me(), e.t._mod("perms")
        st, pid = P.ask(tk, "改配置", "端到端审批", ["第一行"],
                        {"type": "psecret", "ref": "ps-a3", "spec": {"project": "proj", "name": "token"}},
                        subject="主控", can_always=True)
        self.assertEqual("pending", st)
        x = P.get(tk, pid)
        self.assertTrue(e.b.perm_send(x), "审批请求要能发出去")
        requested = client.wait_event(lambda ev: ev.get("type") == "bot.approval.requested"
                                      and ev["data"].get("approval", {}).get("id") == pid)
        self.assertNotIn("nonce", json.dumps(requested, ensure_ascii=False))
        self.assertEqual("pending", requested["data"]["approval"].get("status"))

        fake = e.b.channels.get("fake")
        asks = [r for r in fake.outbox() if r.get("op") == "ask" and (r.get("question") or {}).get("id") == pid]
        self.assertEqual(1, len(asks), fake.outbox())
        mid = asks[0]["message_id"]
        decided = client.request("bot.approvals.decide", {"approvalId": pid, "decision": "allow_once"})
        self.assertTrue(decided.get("ok"))
        self.assertEqual(("allowed", "allow_once"),
                         (decided["approval"].get("status"), decided["approval"].get("decision")))
        self.assertNotIn("nonce", json.dumps(decided, ensure_ascii=False))
        resolved = client.wait_event(lambda ev: ev.get("type") == "bot.approval.resolved"
                                     and ev["data"].get("approval", {}).get("id") == pid)
        self.assertNotIn("nonce", json.dumps(resolved, ensure_ascii=False))
        resolves = [r for r in fake.outbox() if r.get("op") == "resolve" and r.get("message_id") == mid]
        self.assertEqual(1, len(resolves), fake.outbox())
        self.assertTrue(resolves[0].get("text"), "卡片更新要带状态行")

        listing = client.request("bot.channels.list", {})
        self.assertTrue(any(c.get("name") == "app" for c in listing.get("channels", [])), listing)
        secret = "E2E-PLAIN-SECRET-987654"
        configured = client.request("bot.channels.configure", {"channel": "app",
                                                               "patch": {"stream_reply": False, "app_secret": secret}})
        self.assertTrue(configured.get("ok"))
        self.assertIn("app_secret", configured.get("secretsConfigured", []))
        self.assertNotIn(secret, json.dumps(configured, ensure_ascii=False))
        self.assertEqual(secret, e.t.psecrets.get_secret(tk, "_channel_app", "app_secret"))
        changed = client.wait_event(lambda ev: ev.get("type") == "bot.channel.status_changed"
                                    and ev["data"].get("channel") == "app")
        self.assertNotIn(secret, json.dumps(changed, ensure_ascii=False))
        self.assertNotIn(secret, json.dumps(client.events, ensure_ascii=False))

        with mock.patch.dict(os.environ, {"YCP_BLOCKED_HARNESSES": "claude"}):
            discovered = client.request("bot.agents.discover", {"refresh": False})
            row = next((x for x in discovered.get("agents", []) if x.get("id") == "claude"), None)
            self.assertIsNotNone(row, discovered)
            self.assertEqual(("blocked", "policy_blocked", "blocked", False),
                             (row.get("status"), row.get("blockReason"), row.get("loginState"), row.get("available")))
            with self.assertRaises(RpcError) as cm:
                client.request("bot.chat.send", {"target": "coordinator", "text": "blocked",
                                                 "clientMsgId": "blocked-1"})
            err = cm.exception
            self.assertEqual(-32004, err.code)
            self.assertEqual(126, err.data.get("exitCode"))
            self.assertEqual("POLICY_BLOCKED", err.data.get("code"))

    def test_rapid_disconnect_does_not_leak_client_slots(self):
        e = A.Inst(self, cfg_patch=_fake_on, lead=True)
        server = e.b.proto_start()
        self.assertIsNotNone(server, "协议服务要能在假 IM 实例上起来")
        self.addCleanup(lambda: e.b.proto_stop())
        sock_path = str(e.inst / "state" / "proto.sock")
        for _ in range(40):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(sock_path)
            s.close()
        self.assertTrue(_wait(lambda: len(server._clients) == 0, timeout=5.0),
                        "快速连续建连即断后槽位未清空")
        deadline = time.monotonic() + 5.0
        sock = None
        while time.monotonic() < deadline:
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(1.0)
                sock.connect(sock_path)
                break
            except OSError:
                if sock is not None:
                    try: sock.close()
                    except OSError: pass
                sock = None
                time.sleep(0.05)
        self.assertIsNotNone(sock, "新客户端无法连上")
        sock.settimeout(TIMEOUT)
        self.addCleanup(sock.close)
        client = _socket_client(sock)
        client.wait_ready()
        res = client.request("initialize", {"protocolVersion": "1.0"})
        self.assertEqual("1.0", res["protocolVersion"])

    def test_app_channel_seq_monotonic_and_history_channel_prefix(self):
        """审查回归：① AppChannel._next_seq 多线程多轮不撞号、从 1 连续递增；② 渠道收尾历史的 messageId 前缀与落盘渠道一致。"""
        e = A.Inst(self, cfg_patch=_fake_on, lead=True)
        server = e.b.proto_start()
        self.assertIsNotNone(server, "协议服务要能在假 IM 实例上起来")
        self.addCleanup(lambda: e.b.proto_stop())
        ch = server._app_channel()
        self.assertIsNotNone(ch, "app 渠道要能按登记表取到")

        got, errors, per_thread = [], [], 25
        def worker():
            try: got.extend(ch._next_seq("turn-seq") for _ in range(per_thread))
            except Exception as exc: errors.append(exc)
        threads = [threading.Thread(target=worker, name="seq-probe") for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join(TIMEOUT)
        self.assertEqual([], errors)
        total = per_thread * len(threads)
        self.assertEqual(total, len(got), "每个线程每轮都应拿到一个号")
        self.assertEqual(list(range(1, total + 1)), sorted(got), "_next_seq 发出的号不撞、从 1 连续递增")

        cases = (("fake", "fake"), ("feishu", "feishu"), ("", "app"))   # (传入 channel, 期望前缀)：空的退回 app
        for channel, _ in cases:
            self.assertTrue(server._on_channel_history({"turnId": "turn-hist-" + (channel or "blank"), "msgSeq": 3,
                                                        "text": "hi", "channel": channel}))
        with open(server.handlers._hist_path, encoding="utf-8") as fh:
            on_disk = {rec["turnId"]: rec for rec in map(json.loads, fh.read().splitlines())}
        for channel, want in cases:
            turn = "turn-hist-" + (channel or "blank")
            rec = on_disk[turn]
            self.assertEqual((want, "%s_%s_3" % (want, turn)), (rec["channel"], rec["messageId"]), rec)

    def test_peer_uid_reject_bad_parent_dir_and_manifest_code(self):
        e = A.Inst(self, cfg_patch=_fake_on, lead=False)
        proto_mod = e.b.proto

        spec = importlib.util.spec_from_file_location("yb_e2e_manifest", MANIFEST)
        manifest = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(manifest)
        for name in ("proto.py", "proto_wire.py", "proto_handlers.py"):
            self.assertIn(name, manifest.CODE)

        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.assertTrue(proto_mod._verify_peer_uid(left))
            self.assertFalse(proto_mod._verify_peer_uid(left, os.getuid() + 1), "跨 UID 对端必须判不通过")
        finally:
            left.close()
            right.close()

        def fake_br(root):
            return types.SimpleNamespace(ROOT=root, tasks=types.SimpleNamespace(ROOT=root, _me=lambda: None, fsio=None))

        with tempfile.TemporaryDirectory(prefix="yb-proto-dirs-") as td:
            root = os.path.join(td, "inst777")
            state = os.path.join(root, "state")
            os.makedirs(state)
            os.chmod(state, 0o700)
            os.chmod(root, 0o777)
            srv = proto_mod.ProtoServer(fake_br(root))
            self.assertIsNone(srv.start(), "0777 父目录必须拒绝起服务")
            self.assertFalse(os.path.exists(os.path.join(state, "proto.sock")))
            os.chmod(root, 0o700)

            root_state = os.path.join(td, "inst-state777")
            state2 = os.path.join(root_state, "state")
            os.makedirs(state2)
            os.chmod(root_state, 0o700)
            os.chmod(state2, 0o777)
            srv2 = proto_mod.ProtoServer(fake_br(root_state))
            self.assertIsNone(srv2.start(), "0777 state 目录必须拒绝起服务")
            self.assertFalse(os.path.exists(os.path.join(state2, "proto.sock")))
            os.chmod(state2, 0o700)

            root_link = os.path.join(td, "inst-link")
            real_state = os.path.join(td, "real-state")
            os.makedirs(root_link)
            os.makedirs(real_state)
            os.chmod(root_link, 0o700)
            os.chmod(real_state, 0o700)
            os.symlink(real_state, os.path.join(root_link, "state"))
            srv3 = proto_mod.ProtoServer(fake_br(root_link))
            self.assertIsNone(srv3.start(), "软链 state 目录必须拒绝起服务")
            self.assertFalse(os.path.exists(os.path.join(real_state, "proto.sock")))

        server = e.b.proto_start()
        self.assertIsNotNone(server)
        self.addCleanup(lambda: e.b.proto_stop())
        sock_path = e.inst / "state" / "proto.sock"
        result = subprocess.run([sys.executable, str(CLIENT), "--socket", str(sock_path)],
                                capture_output=True, text=True, timeout=TIMEOUT, env=e.clean_env())
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        summary = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(summary.get("ok"))
        self.assertTrue(summary["summary"].get("ycp/ready"))
        for step in ("initialize", "ycp/subscribe", "bot.snapshot", "bot.status", "ycp/ping", "ycp/shutdown"):
            self.assertIn(step, summary["summary"])

        orig = proto_mod._verify_peer_uid
        proto_mod._verify_peer_uid = lambda conn: orig(conn, os.getuid() + 1)
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(5)
        try:
            probe.connect(str(sock_path))
            try:
                probe.sendall(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"1.0"}}\n')
            except OSError:
                pass
            try:
                data = probe.recv(4096)
            except OSError:
                data = b""
            self.assertEqual(b"", data, "跨 UID 连接要被立刻拒连，不能回任何协议帧")
        finally:
            proto_mod._verify_peer_uid = orig
            probe.close()


if __name__ == "__main__":
    unittest.main()
