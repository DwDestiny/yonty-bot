#!/usr/bin/env python3
"""常驻协议服务端：state/proto.sock（0600）上的 YCP v1 会话、8 类事件广播与原生 app 渠道接线。

Input:  bridge 模块（br：ROOT、channels、tasks、OWNER_NAME、META）；proto_wire 的 EventHub/ClientSession；
        proto_handlers 的 ProtoHandlers；AppChannel 的 bind_emitter/bind_history 注入点；对端发来的 JSON-RPC 帧
Output: state/proto.sock 上的 bot.* 应答与 ycp/event 事件；聊天历史只经 handlers.append_history 一条写盘路径；
        proto_start(br)/proto_stop(br)/attach_stdio(br, in_fd, out_fd) 三个入口
Pos:    与 proto_wire.py、proto_handlers.py 同层的服务端装配。只被 bridge 的接线调用（PROTO、run_standalone_proto），
        不反向导入 bridge；出站事件只有 record_outbound/record_inbound 和各 emit_* 一处组装。
"""

import importlib.util
import logging
import re
import os
import socket
import stat
import struct
import sys
import threading

MAX_CLIENTS = 32          # 同时在线的客户端上限：超了直接关新连接，不排队
SOCK_NAME = "proto.sock"
LONG_PATH = 96            # Unix 套接字路径上限 108 字节；从这么长起走 /proc/self/fd 绕开
log = logging.getLogger("bridge")


def _load(name):
    """同目录模块按真实文件取：和测试里 import app.proto_wire / app.proto_handlers 的是同一份。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    real = os.path.realpath(path)
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if f and os.path.realpath(f) == real: return mod
    key = "yb_" + name + "_file:" + real
    mod = sys.modules.get(key)
    if mod is None:
        spec = importlib.util.spec_from_file_location(key, path)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); sys.modules[key] = mod
    return mod


_wire, _handlers = _load("proto_wire"), _load("proto_handlers")
_CAPABILITIES = {"bot": True, "board": True, "subscriptions": "ycp/subscribe"}
_SECRET_RE = re.compile(r"((?:token|key|secret|passw(?:or)?d|authorization)[\w-]*\s*[=:]\s*(?:(?:bearer|basic)\s+)?|bearer\s+)\S+", re.I)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{12,}|glpat-[A-Za-z0-9_-]{12,})\b")
_DANGER_KEYS = {"value", "secret", "secrets", "token", "password", "passwd", "apikey", "appsecret", "clientsecret",
                "privatekey", "plaintext", "credential", "credentials", "encryptkey"}


def _danger_key(k, v=None):
    low = str(k or "").lower()
    if low in _DANGER_KEYS: return not (low == "secret" and isinstance(v, bool))
    return any(x in low for x in ("secret", "token", "password", "passwd", "credential", "privatekey", "plaintext", "apikey"))
_MR_STATES = ("draft", "open", "merged", "closed")


def _clean(value, limit=500):
    if value is None: return ""
    text = str(value); text = _SECRET_RE.sub(r"\1***", text); text = _SECRET_TOKEN_RE.sub("***", text)
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)[:limit]


def _clean_url(url):
    text = str(url or "").strip().rstrip(".,;)]}")
    if not re.match(r"^https?://", text, re.I): return ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    return re.sub(r"^(https?://)[^/@\s]+@", r"\1", text, flags=re.I)[:1000]


def _number(value):
    if isinstance(value, bool) or value is None: return None
    if isinstance(value, int): return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit(): return int(value.strip())
    return None


def _sanitize_mr(raw):
    if not isinstance(raw, dict): return None
    state = raw.get("state") if raw.get("state") in _MR_STATES else "draft"
    return {"url": _clean_url(raw.get("url")), "number": _number(raw.get("number")),
            "platform": _clean(raw.get("platform"), 60), "state": state,
            "branch": _clean(raw.get("branch"), 200), "target": _clean(raw.get("target"), 200)}


def _sanitize_ops(raw):
    if not isinstance(raw, list): return None
    out = []
    for item in raw[:50]:
        if not isinstance(item, dict): continue
        row = {"op": _clean(item.get("op"), 100), "summary": _clean(item.get("summary"), 500),
               "reversible": bool(item.get("reversible"))}
        undo = item.get("undoHint")
        if isinstance(undo, str) and undo.strip(): row["undoHint"] = _clean(undo, 300)
        out.append(row)
    return out


def _sanitize_ui(raw):
    if not isinstance(raw, dict): return None
    out = {}
    for k, v in list(raw.items())[:40]:
        if not isinstance(k, str) or _danger_key(k, v): continue
        if k == "fields":
            if not isinstance(v, list): continue
            fields = []
            for item in v[:100]:
                if isinstance(item, str): fields.append(_clean(item, 200))
                elif isinstance(item, dict):
                    row = {}
                    for fk, fv in list(item.items())[:30]:
                        if not isinstance(fk, str) or _danger_key(fk, fv): continue
                        if isinstance(fv, str): row[fk] = _clean(fv, 200)
                        elif fv is None or isinstance(fv, (bool, int, float)): row[fk] = fv
                    fields.append(row)
            out["fields"] = fields
        elif isinstance(v, str): out[k] = _clean(v, 500)
        elif v is None or isinstance(v, (bool, int, float)): out[k] = v
        elif isinstance(v, list) and len(v) <= 50 and all(isinstance(x, (str, int, float, bool)) for x in v):
            out[k] = [_clean(x, 200) if isinstance(x, str) else x for x in v]
    return out or None


def _ref(raw):
    """externalRef 只留白名单标量键；没有就是 None（事件里不出现这个键）。"""
    ext = _handlers.sanitize_external_ref(raw) if raw else None
    return ext or None


def _peer_uid_ok(cred, uid):
    """SO_PEERCRED 的 3i 结构（pid, uid, gid）里取 peer uid 和本进程比；解不出来按放行（0600 属主已限住）。"""
    try: peer = struct.unpack("3i", cred)[1]
    except (struct.error, TypeError, ValueError): return True
    return peer == uid


def _verify_peer_uid(conn, uid=None):
    """核连接对端 uid：Linux 走 SO_PEERCRED，macOS 走 LOCAL_PEERCRED；拿不到凭据时放行。"""
    uid = os.getuid() if uid is None else uid
    if hasattr(socket, "SO_PEERCRED"):
        try: return _peer_uid_ok(conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")), uid)
        except OSError: return True
    local = getattr(socket, "LOCAL_PEERCRED", None)
    if local is None or sys.platform != "darwin": return True
    try: cred = conn.getsockopt(0, local, 12)
    except OSError: return True
    return len(cred) < 8 or struct.unpack("=I", cred[4:8])[0] == uid


class ProtoServer:
    """一个实例一份的协议服务：EventHub + ProtoHandlers + AF_UNIX 监听套接字 + 出站收口。"""

    def __init__(self, br):
        self.br = br
        self.hub = _wire.EventHub()
        self.handlers = _handlers.ProtoHandlers(br, self.hub)
        root = str(getattr(br, "ROOT", "") or "")
        self.state_dir = os.path.join(root, "state") if root else ""
        self.path = os.path.join(self.state_dir, SOCK_NAME) if self.state_dir else ""
        self._cond = threading.Condition()
        self._srv = self._thread = None
        self._clients = {}
        self._seen, self._targets = {}, {}
        self._stopped = True

    # ---------- 出站收口：历史只经 handlers.append_history，事件只在这里组装 ----------
    def _dedupe(self, role, turn_id, msg_seq):
        """(role, turnId, msgSeq) 幂等；用户入站固定 msgSeq=0，助手出站从 1 起，两方互不撞号。turnId 为空的（通知、汇报）不去重。返回 True 表示已经记过。"""
        if not str(turn_id or ""): return False
        key = (str(role or ""), str(turn_id), int(msg_seq or 0))
        with self._cond:
            if key in self._seen: return True
            self._seen[key] = True
            while len(self._seen) > 4000: self._seen.pop(next(iter(self._seen)))
            return False

    def _target_of(self, turn_id):
        with self._cond: return self._targets.get(str(turn_id or ""), "coordinator")

    def _remember_target(self, turn_id, target):
        if not str(turn_id or ""): return
        with self._cond:
            self._targets[str(turn_id)] = str(target or "coordinator")
            while len(self._targets) > 512: self._targets.pop(next(iter(self._targets)))

    @staticmethod
    def _message_id(channel, turn_id, msg_seq):
        return "{}_{}_{}".format(channel or "app", turn_id or "turn", int(msg_seq or 0))

    def _write_history(self, target, role, text, turn_id, msg_seq, message_id, channel, ext, aborted=False):
        try:
            self.handlers.append_history(target, role, text, turn_id=turn_id, msg_seq=msg_seq, message_id=message_id,
                                         source_channel=channel, external_ref=ext, aborted=aborted)
        except Exception: log.exception("proto history write failed")

    def record_outbound(self, channel, target, text, turn_id, msg_seq, external_ref=None, aborted=False, in_reply_to="",
                        applied_ops=None, ui_prompt=None, **extra):
        """一条已发出去的回复：按 (assistant, turnId, msgSeq) 去重，写一条历史，再发 bot.message.final。
        appliedOps/uiPrompt 只透传脱敏后的字段，明文密钥不进入事件。"""
        text = str(text or "")
        if self._dedupe("assistant", turn_id, msg_seq): return None
        mid = self._message_id(channel, turn_id, msg_seq)
        ext = self._ref_of_turn(turn_id, external_ref)
        self._write_history(target, "assistant", text, turn_id, msg_seq, mid, channel or "app", ext, bool(aborted))
        data = {"turnId": str(turn_id or ""), "msgSeq": int(msg_seq or 0), "messageId": mid, "target": str(target or ""),
                "sourceChannel": str(channel or "app"), "role": "assistant", "text": text}
        if aborted: data["aborted"] = True
        if in_reply_to: data["inReplyToTurnId"] = str(in_reply_to)
        if ext is not None: data["externalRef"] = ext
        ops = _sanitize_ops(applied_ops if applied_ops is not None else extra.get("appliedOps"))
        if ops is not None: data["appliedOps"] = ops
        ui = _sanitize_ui(ui_prompt if ui_prompt is not None else extra.get("uiPrompt"))
        if ui is not None: data["uiPrompt"] = ui
        self.hub.publish("bot.message.final", data)
        return mid

    def record_inbound(self, target, text, turn_id="", msg_seq=0, message_id="", source_channel="app", external_ref=None, history=True):
        """一条进来的用户消息（固定 msgSeq=0）：写历史（append_history 已经是唯一写盘路径，history=False 时由调用方先写过）并发 final。"""
        if self._dedupe("user", turn_id, msg_seq): return None
        self._remember_target(turn_id, target)
        mid = str(message_id or self._message_id(source_channel, turn_id, msg_seq))
        ext = self._ref_of_turn(turn_id, external_ref)
        if history: self._write_history(target, "user", str(text or ""), turn_id, msg_seq, mid, source_channel or "app", ext)
        data = {"turnId": str(turn_id or ""), "msgSeq": int(msg_seq or 0), "messageId": mid, "target": str(target or ""),
                "sourceChannel": str(source_channel or "app"), "role": "user", "text": str(text or "")}
        if ext is not None: data["externalRef"] = ext
        self.hub.publish("bot.message.final", data)
        return mid

    # ---------- 原生 app 渠道的注入点 ----------
    def _ref_of_turn(self, turn_id, raw=None):
        """externalRef：事件自己带的先认；没带就按 turnId 从 handlers 的索引里补上，链路下游（客户端、历史）不会丢这一栏。"""
        ext = _ref(raw)
        if ext is not None: return ext
        if not str(turn_id or ""): return None
        try: return _ref(self.handlers.external_ref_of(turn_id))
        except Exception as exc: log.warning("proto externalRef lookup failed for turn %s: %s", turn_id, exc)
        return None

    def _on_channel_event(self, ev):
        """AppChannel 发布的增量/收尾：转成冻结结构的 bot.message.delta / final。"""
        if not isinstance(ev, dict): return False
        typ, turn_id = ev.get("type"), str(ev.get("turnId") or "")
        seq = int(ev.get("msgSeq") or 0)
        channel = str(ev.get("channel") or "app")
        ext = self._ref_of_turn(turn_id, ev.get("externalRef"))
        if typ == "bot.message.delta":
            data = {"turnId": turn_id, "msgSeq": seq, "target": self._target_of(turn_id), "sourceChannel": channel,
                    "mode": "replace" if ev.get("mode") == "replace" else "append"}
            if data["mode"] == "replace": data["text"] = str(ev.get("text") or "")
            else: data["delta"] = str(ev.get("delta") or "")
            if ext is not None: data["externalRef"] = ext
            self.hub.publish(typ, data)
            return True
        if typ == "bot.message.final":
            mid = str(ev.get("messageId") or self._message_id(channel, turn_id, seq))
            data = {"turnId": turn_id, "msgSeq": seq, "messageId": mid, "target": self._target_of(turn_id),
                    "sourceChannel": channel, "role": "assistant", "text": str(ev.get("text") or "")}
            if ev.get("aborted"): data["aborted"] = True
            if ext is not None: data["externalRef"] = ext
            ops = _sanitize_ops(ev.get("appliedOps") if "appliedOps" in ev else ev.get("applied_ops"))
            if ops is not None: data["appliedOps"] = ops
            ui = _sanitize_ui(ev.get("uiPrompt") if "uiPrompt" in ev else ev.get("ui_prompt"))
            if ui is not None: data["uiPrompt"] = ui
            self.hub.publish(typ, data)
            return True
        return False

    def _on_channel_history(self, rec):
        """AppChannel 收尾后的历史记录：走同一条写盘入口，不另开第二条。"""
        rec = rec if isinstance(rec, dict) else {}
        turn_id, seq = str(rec.get("turnId") or ""), int(rec.get("msgSeq") or 0)
        channel = str(rec.get("channel") or "app")
        ext = self._ref_of_turn(turn_id, rec.get("externalRef"))
        with self._cond:   # 这条历史已经写过，(assistant, turnId, msgSeq) 记下来：后来的 record_outbound 不再重复写
            self._seen.setdefault(("assistant", turn_id, seq), True)
            while len(self._seen) > 4000: self._seen.pop(next(iter(self._seen)))
        self._write_history(self._target_of(turn_id), "assistant", str(rec.get("text") or ""), turn_id, seq,
                            str(rec.get("messageId") or self._message_id(channel, turn_id, seq)), channel, ext)
        return True

    def bind_channels(self):
        """把 app 渠道的发布器和历史写入接到本服务上；没开 app 渠道或没登记表时什么都不做。"""
        ch = self._app_channel()
        if ch is None: return []
        failed = ""
        try:
            ch.bind_emitter(self._on_channel_event); ch.bind_history(self._on_channel_history)
        except Exception as exc:
            log.exception("proto channel binding failed"); failed = "app channel binding: " + str(exc)
        return [] if failed else [ch]

    def _app_channel(self):
        chs = getattr(self.br, "channels", None)
        get, name = getattr(chs, "get", None), getattr(chs, "APP", "app")
        return get(name) if callable(get) else None

    # ---------- 广播：和 bridge_perms / proto_handlers 对齐的入口 ----------
    def publish(self, event_type, data):
        return self.hub.publish(str(event_type), data if isinstance(data, dict) else {})

    def emit_approval_requested(self, approval):
        self.hub.publish("bot.approval.requested", {"approval": dict(approval or {})})

    def emit_approval_resolved(self, approval):
        self.hub.publish("bot.approval.resolved", {"approval": dict(approval or {})})

    def emit_task_progress(self, payload):
        p = payload if isinstance(payload, dict) else {}
        data = {"taskId": p.get("taskId"), "ref": p.get("ref"), "project": p.get("project"), "status": p.get("status")}
        for key in ("eventKind", "summary"):
            if p.get(key) not in (None, ""): data[key] = p.get(key)
        for key in ("title", "memberId", "waitWhy"):
            if p.get(key) not in (None, ""): data[key] = _clean(p.get(key), 500)
        mr = _sanitize_mr(p.get("mr"))
        if mr is not None: data["mr"] = mr
        ext = _ref(p.get("externalRef"))
        if ext is not None: data["externalRef"] = ext
        return self.hub.publish("bot.task.progress", data)

    def emit_member_updated(self, payload):
        p = payload if isinstance(payload, dict) else {}
        data = {"memberId": p.get("memberId") or p.get("id") or "", "action": p.get("action") or ""}
        if isinstance(p.get("member"), dict): data["member"] = dict(p["member"])
        return self.hub.publish("bot.member.updated", data)

    def emit_channel_status_changed(self, payload):
        p = payload if isinstance(payload, dict) else {}
        data = {"channel": p.get("channel") or "", "enabled": bool(p.get("enabled") or (p.get("status") or {}).get("connected")),
                "connected": bool(p.get("connected", (p.get("status") or {}).get("connected")))}
        if "restartRequired" in p: data["restartRequired"] = bool(p.get("restartRequired"))
        return self.hub.publish("bot.channel.status_changed", data)

    emit_channel_status = emit_channel_status_changed

    def dispatch(self, method, params, cancel_event=None):
        """业务请求入口：bot.chat.send 接住以后立刻记一条进来的用户消息（历史由 chat_send 自己写过，只发事件）。"""
        res = self.handlers.dispatch(method, params, cancel_event)
        if method == "bot.chat.send" and isinstance(res, dict) and res.get("turnId"):
            self.record_inbound(res.get("routedTo") or "coordinator", (params or {}).get("text") or "", res["turnId"], 0,
                                res["turnId"], "app", (params or {}).get("externalRef"), history=False)
        return res

    # ---------- 监听套接字 ----------
    def _dir_problem(self):
        """逐级校验实例根和 state/：软链、非目录、别人属主、全局可写都拒绝起服务。返回原因，没问题返回空串。"""
        dirs = (("instance directory", str(getattr(self.br, "ROOT", "") or "")), ("state directory", self.state_dir))
        for label, path in dirs:
            if not path: return "{} is unknown".format(label)
            try: st = os.lstat(path)
            except OSError as exc: return "{} {}: {}".format(label, path, exc.strerror or exc)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode): return "{} {} is not a directory".format(label, path)
            if st.st_uid != os.getuid() or st.st_mode & 0o002: return "{} {} is not private to this user".format(label, path)
        return ""

    def _alive(self):
        """已有套接字在不在听（防抢活）：存在、是 socket、连得上；连不上就按没人听处理，原因写日志。"""
        state = "absent"
        try:
            if stat.S_ISSOCK(os.lstat(self.path).st_mode):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); probe.settimeout(1.0)
                try: probe.connect(self.path)
                finally: probe.close()
                state = "listening"
        except OSError as exc: log.debug("proto socket %s is not answering: %s", self.path, exc)
        return state == "listening"

    def _bind(self, srv):
        """长路径在 Linux 上走 /proc/self/fd/<dir_fd>/<名字>；state/ 以 O_NOFOLLOW 打开，不跟随软链。"""
        if len(os.fsencode(self.path)) >= LONG_PATH and sys.platform.startswith("linux"):
            dir_fd = os.open(self.state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try: srv.bind("/proc/self/fd/{}/{}".format(dir_fd, SOCK_NAME))
            finally: os.close(dir_fd)
        else: srv.bind(self.path)

    def start(self):
        """起监听：先校验目录、探活、清掉自己的旧套接字，再 umask 0o177 建、chmod 0600、listen(MAX_CLIENTS)。"""
        if self._srv is not None: return self
        problem = self._dir_problem()
        if problem:
            log.warning("proto service not started: %s", problem); return None
        if self._alive():
            log.warning("proto service already listening on %s; not starting a second one", self.path); return None
        failed = ""
        if os.path.lexists(self.path):
            try:
                if not stat.S_ISSOCK(os.lstat(self.path).st_mode): raise OSError("not a socket: " + self.path)
                os.unlink(self.path)
            except OSError as exc:
                log.warning("stale proto socket not removed: %s", exc); failed = "stale proto socket: " + str(exc)
        if failed: return None
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try: self._bind(srv)
        except OSError as exc:
            log.warning("proto socket bind failed: %s", exc); srv.close(); failed = "proto socket bind: " + str(exc)
        finally: os.umask(old_umask)
        if failed: return None
        try:
            os.chmod(self.path, 0o600); srv.listen(MAX_CLIENTS); srv.settimeout(0.2)
        except OSError as exc:
            log.warning("proto socket setup failed: %s", exc); srv.close(); self._unlink(); failed = "proto socket setup: " + str(exc)
        if failed: return None
        self._srv, self._stopped = srv, False
        self.bind_channels()
        self._thread = threading.Thread(target=self._accept_loop, name="proto-accept", daemon=True)
        self._thread.start()
        log.info("proto service listening on %s", self.path)
        return self

    def _accept_one(self):
        """等下一根连接：(连接, "") 表示拿到来客；超时是轮询阴性，给 (None, "timeout")；监听套接字关了就写日志给 (None, "closed")。"""
        try: return self._srv.accept()[0], ""
        except socket.timeout: return None, "timeout"
        except OSError as exc:
            log.info("proto accept loop stopped: %s", exc)
            return None, "closed"

    def _accept_loop(self):
        while not self._stopped:
            conn, why = self._accept_one()
            if why == "timeout": continue
            if why: return
            if not self._admit(conn): continue
            self._serve(conn)

    def _admit(self, conn):
        """准入：跨 uid 立刻拒连；超过 MAX_CLIENTS 也直接关；先占位登记槽位，防极速断连竞态。"""
        if not _verify_peer_uid(conn):
            log.warning("proto connection refused: peer uid is not %s", os.getuid())
            conn.close(); return False
        key = id(conn)
        with self._cond:
            if len(self._clients) >= MAX_CLIENTS:
                log.warning("proto connection refused: %d clients already connected", len(self._clients))
                conn.close(); return False
            self._clients[key] = (conn, None)
        return True

    def _serve(self, conn):
        key = id(conn)
        def closed():
            with self._cond: self._clients.pop(key, None)
        session = _wire.ClientSession(conn.makefile("rb"), conn.sendall, conn.close, self.hub, self.dispatch,
                                      self._server_info(), dict(_CAPABILITIES), on_close=closed)
        with self._cond:
            if key in self._clients and not getattr(session, "_finished", False):
                self._clients[key] = (conn, session)

    def _server_info(self):
        meta = getattr(self.br, "META", None)
        meta = meta if isinstance(meta, dict) else {}
        return {"name": str(getattr(self.br, "NAME", "") or "yonty-bot"), "version": str(meta.get("version") or "")}

    def _unlink(self):
        """只删自己那份套接字：不是 socket、不是自己属主的都不动。"""
        gone = ""
        try: st = os.lstat(self.path)
        except OSError as exc:
            log.debug("proto socket already gone: %s", exc); gone = "proto socket: " + str(exc)
        if gone: return
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
            log.warning("proto socket left in place: %s is not ours", self.path); return
        try: os.unlink(self.path)
        except OSError as exc: log.warning("proto socket not removed: %s", exc)

    def stop(self):
        """停服：客户端和监听套接字都先 shutdown(SHUT_RDWR) 再 close，等线程退出，最后删掉自己的套接字。"""
        self._stopped = True
        srv, thread = self._srv, self._thread
        self._srv = self._thread = None
        with self._cond: clients = list(self._clients.values()); self._clients.clear()
        for conn, session in clients:
            try: conn.shutdown(socket.SHUT_RDWR)
            except OSError as exc: log.debug("proto client already closed: %s", exc)
            if session is not None:   # 刚经 _admit 占位的 (conn, None) 还没有会话：只关套接字
                try: session.close("server_stop")
                except Exception: log.exception("proto session close failed")
                for worker in (getattr(session, "_writer", None), getattr(session, "_reader_thread", None)):
                    if isinstance(worker, threading.Thread) and worker is not threading.current_thread():
                        worker.join(2)
            try: conn.close()
            except OSError as exc: log.debug("proto client close: %s", exc)
        if srv is not None:
            try: srv.shutdown(socket.SHUT_RDWR)
            except OSError as exc: log.debug("proto listener shutdown: %s", exc)
            try: srv.close()
            except OSError as exc: log.debug("proto listener close: %s", exc)
        if isinstance(thread, threading.Thread) and thread is not threading.current_thread(): thread.join(2)
        self._unlink()
        log.info("proto service stopped")


_SERVER = []


def proto_start(br):
    """起常驻服务并把 br.PROTO 指过去；起不来（目录不安全、已有服务在听）返回 None，绝不打断 bridge 启动。"""
    existing = getattr(br, "PROTO", None)
    if isinstance(existing, ProtoServer): return existing
    if _SERVER: return _SERVER[0]
    failed, server = "", None
    try: server = ProtoServer(br).start()
    except Exception as exc:
        log.exception("proto service failed to start"); failed = "proto service start: " + str(exc)
    if failed or server is None: return None
    _SERVER.append(server)
    try: br.PROTO = server
    except Exception: log.warning("proto service not attached to br.PROTO")
    return server


def proto_stop(br):
    """停常驻服务：br.PROTO 清空，套接字删掉；没起过时什么都不做。"""
    server = _SERVER.pop() if _SERVER else getattr(br, "PROTO", None)
    if isinstance(server, ProtoServer):
        try: server.stop()
        except Exception: log.exception("proto service stop failed")
    try:
        if getattr(br, "PROTO", None) is not None: br.PROTO = None
    except Exception: log.debug("proto service not detached from br.PROTO")


def attach_stdio(br, in_fd, out_fd):
    """把一根 stdio 管道挂成本服务的会话：读到 EOF/服务端收尾后调 br.request_stop()，正常退出返回 0。"""
    server = proto_start(br)
    if server is None: return 1
    reader = os.fdopen(os.dup(in_fd), "rb", buffering=0)
    wfd = os.dup(out_fd)
    done = threading.Event()

    def write_fn(data):
        view = memoryview(data)
        while view: view = view[os.write(wfd, view):]

    def close_fn():
        for closer in (reader.close, lambda: os.close(wfd)):
            try: closer()
            except OSError as exc: log.debug("proto stdio already closed: %s", exc)

    session = _wire.ClientSession(reader, write_fn, close_fn, server.hub, server.dispatch,
                                  server._server_info(), dict(_CAPABILITIES),
                                  on_close=done.set)
    try: done.wait()
    finally:
        session.close("stdio_closed")
        request_stop = getattr(br, "request_stop", None)
        if callable(request_stop):
            try: request_stop()
            except Exception: log.exception("proto stop request failed")
    return 0
