#!/usr/bin/env python3
"""Agent Client Protocol（ACP v1）的 stdio JSON-RPC 客户端内核。

Input:  智能体程序的 argv、cwd、env；调用方给的权限应答和 session/update 处理函数
Output: initialize、session/new/load/resume、session/set_config_option、session/prompt、session/cancel 的返回值；事件逐条交给调用方
Pos:    只放双向 JSON-RPC 传输和协议硬检查；各家智能体的模型、云端、钩子和事件适配留在 agents.py
"""
import json, os, queue, signal, subprocess, threading, time

MAX_LINE = 8 * 1024 * 1024   # 一条 JSON-RPC 消息的硬上限：超过就是协议错误，不能接着猜
CANCEL_WAIT_S = 5.0          # 先 session/cancel，最多等这么久再杀整个进程组


class AcpError(Exception):
    """协议层错误。code 给适配层翻成人话；detail 是对端给的原文（可能为空）。"""
    def __init__(self, code, detail=""):
        super().__init__(code + (": " + detail if detail else ""))
        self.code, self.detail = code, detail


class Client:
    """一个 ACP 子进程。stdout 一行一条 JSON-RPC；读流线程只切消息和做硬检查，业务事件由 call() 当场分发。"""

    def __init__(self, proc):
        """proc 由适配层用已核过的绝对路径起好（stdin/stdout 都是管道，二进制模式）。这里只管协议。"""
        self.p = proc
        self.q, self._send_lock, self._nid, self._closed = queue.Queue(), threading.Lock(), [0], False
        self._cancel_sent = set()
        self._cancel_replied = threading.Event()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _fatal(self, err):
        self.q.put(("fatal", err))

    def _read(self):
        try:
            while True:
                raw = self.p.stdout.readline(MAX_LINE + 2)
                if not raw:
                    self._fatal(AcpError("eof")); return
                body = raw[:-1] if raw.endswith(b"\n") else raw
                if len(body) > MAX_LINE or (len(body) == MAX_LINE and not raw.endswith(b"\n")):
                    self._fatal(AcpError("too_long")); return
                try: text = body.decode("utf-8")
                except UnicodeDecodeError:
                    self._fatal(AcpError("bad_json")); return
                try: obj = json.loads(text)
                except ValueError:
                    self._fatal(AcpError("bad_json")); return
                if not isinstance(obj, dict):
                    self._fatal(AcpError("bad_json")); return
                r = obj.get("result")
                if isinstance(r, dict) and r.get("stopReason") == "cancelled": self._cancel_replied.set()
                self.q.put(("msg", obj))
        except (OSError, ValueError) as e:
            self._fatal(AcpError("io", str(e)))
        finally:
            self.p.stdout.close()

    def send(self, obj):
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._send_lock:
            try:
                self.p.stdin.write(data); self.p.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                raise AcpError("io", str(e))

    def interrupt(self):
        """SIGTERM 进来时叫醒等响应的线程：按取消路径收尾。不能在这里写管道（可能正拿着写锁）。"""
        self._fatal(AcpError("cancelled"))

    def _reply_error(self, mid, message="not supported", code=-32601):
        try: self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})
        except AcpError: pass

    def _dispatch(self, m, permission, on_update):
        meth = m.get("method")
        if meth and "id" in m:
            if meth == "session/request_permission" and permission:
                try: answered = permission(m.get("params") or {})
                except Exception: answered = {"outcome": "cancelled"}
                outcome, after = answered if isinstance(answered, tuple) else (answered, None)
                try:
                    self.send({"jsonrpc": "2.0", "id": m["id"], "result": {"outcome": outcome}})
                    if after: after()
                except (AcpError, OSError): pass
            else:
                self._reply_error(m["id"])
        elif meth == "session/update" and on_update:
            on_update((m.get("params") or {}).get("update") or {}, m.get("params") or {})

    def call(self, method, params, permission=None, on_update=None, watch=None):
        """发一个 JSON-RPC 请求并等它自己的响应。期间来的权限请求照常答，session/update 交给 on_update；
        别的响应 id 对不上、不是 JSON、单条超限、进程退出都抛 AcpError。
        watch（可选）：每等 watch.every 秒还没消息就叫一次 watch.check()——等 session/prompt 回话时看这一轮是不是停住了。"""
        self._nid[0] += 1
        i = self._nid[0]
        self.send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        while True:
            kind, m = self._next(watch)
            if kind == "fatal": raise m
            if "method" not in m and "id" in m:
                if m.get("id") != i: raise AcpError("id_mismatch", str(m.get("id")))
                return m
            self._dispatch(m, permission, on_update)

    def _next(self, watch):
        """等下一条消息。给了 watch：最多等 watch.every 秒，这一会儿没消息就叫一次 watch.check()，然后接着等（没有消息不是出错）。"""
        if watch is None: return self.q.get()
        while True:
            try: return self.q.get(timeout=max(0.05, float(watch.every)))
            except queue.Empty: watch.check()

    def result(self, method, params, permission=None, on_update=None, watch=None):
        r = self.call(method, params, permission, on_update, watch)
        if "error" in r: raise AcpError("rpc_error", str((r.get("error") or {}).get("message") or r.get("error")))
        return r.get("result") or {}

    def initialize(self):
        r = self.result("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
        if r.get("protocolVersion") != 1: raise AcpError("protocol_version", str(r.get("protocolVersion")))
        return r

    def cancel(self, sid):
        """ACP 的取消是通知，不等响应。同一个会话只发一次：调用方先取消、close 收尾再取消，不能变成两次。没开会话、管道已经断了都不再把收尾弄砸。"""
        if not sid or sid in self._cancel_sent: return
        try:
            self.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
            self._cancel_sent.add(sid)
        except AcpError: pass

    def cancel_signal(self, sid):
        """信号处理器里尽最大努力发取消：不能拿写锁（同一个线程可能正拿着它），单行直接写管道。同一个会话只发一次；写失败由调用方立即走硬杀收尾。"""
        if not sid or sid in self._cancel_sent: return
        self._cancel_sent.add(sid)
        data = (json.dumps({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}}, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        os.write(self.p.stdin.fileno(), data)

    def rearm(self, sid):
        """一次取消对端已经答了（上一条提示以 cancelled 回话）：这个会话后面还能再取消一次，收尾照旧先 cancel 再杀。"""
        self._cancel_sent.discard(sid)

    def stop(self, sid=""):
        """停这一轮：先 cancel；对端回报 stopReason=cancelled 后关 stdin。总共最多等 5 秒，还活着就杀整个进程组。"""
        self.cancel(sid)
        end = time.time() + CANCEL_WAIT_S
        stdin_closed = False
        while time.time() < end:
            if self.p.poll() is not None: return
            if not stdin_closed and self._cancel_replied.is_set() and not self.p.stdin.closed:
                self.p.stdin.close()
                stdin_closed = True
            time.sleep(0.05)
        if not stdin_closed and not self.p.stdin.closed: self.p.stdin.close()
        self.kill_group()

    def kill_group(self):
        try:
            os.killpg(self.p.pid, signal.SIGKILL)   # 根进程自己先退了也照杀：进程组还在，会话留下的后台进程不能靠根先退活下来
        except (ProcessLookupError, PermissionError, OSError): pass
        try: self.p.kill()
        except (ProcessLookupError, PermissionError, OSError): pass

    def close(self, sid="", cancel=False):
        """正常收尾：关掉 stdin，先温和结束，10 秒不走再杀整组。cancel=True 时先走 ACP cancel。"""
        if self._closed: return
        self._closed = True
        if cancel: self.stop(sid)
        try: self.p.stdin.close()
        except (BrokenPipeError, OSError): pass
        try: self.p.terminate()
        except (ProcessLookupError, PermissionError, OSError): pass
        try: self.p.wait(10)
        except subprocess.TimeoutExpired: pass
        except (ProcessLookupError, PermissionError, OSError): pass
        self.kill_group()   # 正常、超时、出错都一样：这一组里会话留下的后台进程不能活过这一轮
