#!/usr/bin/env python3
"""YCP v1 bot.* 方法：快照、状态、成员、聊天收发/历史/取消、审批、渠道和智能体发现。

Input:  bridge 模块（br：tasks/channels/perms/PROTO/lock/ROOT/CFG）、proto_wire.EventHub（快照锚点）、请求 params 表
Output: dispatch(method, params, cancel_event) → 各 bot.* 的 JSON 结果；state/proto-idem.json（幂等窗，只存参数摘要与轻量回执）和
        state/proto-history.jsonl（单调 hid 的聊天历史）；append_history/external_ref_of/sanitize_external_ref 供服务端共用
Pos:    app/proto_handlers.py 与 proto_wire.py 同层，由 proto 服务端装配 ProtoHandlers(br, hub)；不反向依赖 bridge/proto 服务端，
        错误统一抛 proto_wire.YcpError。磁盘写只经 tasks.fsio.write_json/write/append，并发只由本实例一个 threading.Condition 串行保护。
"""
import copy, hashlib, json, logging, math, os, sys, threading, time, uuid
try:
    from . import proto_wire as _pw
except ImportError:
    def _load_pw():
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proto_wire.py"); real = os.path.realpath(path)
        for mod in list(sys.modules.values()):
            f = getattr(mod, "__file__", None)
            if f and os.path.realpath(f) == real and hasattr(mod, "YcpError"): return mod
        import importlib.util
        key = "yb_proto_wire_file:" + real; mod = sys.modules.get(key)
        if mod is None:
            spec = importlib.util.spec_from_file_location(key, path); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); sys.modules[key] = mod
        return mod
    _pw = _load_pw()

log = logging.getLogger("bridge")
__all__ = ["ProtoHandlers", "dispatch", "append_history", "external_ref_of", "sanitize_external_ref"]
_K_DISPLAY = "displayName"; _REF_KEYS = ("source", "turnId", "botTaskId", "chatId"); _SNAP_UNSET = object()
_IDEM_MAX = 5000; _IDEM_KEEP = 1000; _IDEM_TTL = 86400; _TEXT_MAX = 64 * 1024
_PAGE_MAX = 4 * 1024 * 1024; _DISK_MAX = 4 * 1024 * 1024; _COMPACT_MAX = 2 * 1024 * 1024
_HOT_MAX = 500; _HOT_BYTES = 4 * 1024 * 1024; _DEFAULT = None; _EXT_REFS = {}; _PATH_KEYS = ("credentials", "credentials_file")

def sanitize_external_ref(raw):
    """externalRef 只留白名单标量键 source/turnId/botTaskId/chatId，单值截到 200 字。"""
    if not isinstance(raw, dict): return {}
    out = {}
    for k in _REF_KEYS:
        if k not in raw: continue
        v = raw[k]
        if isinstance(v, bool):
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:200]
        elif isinstance(v, float):
            if math.isfinite(v):
                out[k] = v
        elif isinstance(v, int):
            if abs(v) <= (1 << 53):
                out[k] = v
    return out

def external_ref_of(turn_id):
    val = _EXT_REFS.get(str(turn_id or ""))
    return dict(val) if isinstance(val, dict) else None

def _err(code, message, data_code, data=None):
    extra = dict(data) if isinstance(data, dict) else {}; extra.setdefault("code", data_code)
    return _pw.YcpError(code, message, data_code, extra)

def _patch_secret_kv(ch, patch):
    """apply_configure 前先挑出补丁里的密钥值做预校验（飞书的 apply_configure 会先写凭据文件）。"""
    g = next((fn.__globals__ for cls in type(ch).__mro__ if (fn := cls.__dict__.get("apply_configure")) is not None and "secret_key" in getattr(fn, "__globals__", {})), {})
    sk = g.get("secret_key"); path_keys = set(g.get("CONFIG_PATH_KEYS") or _PATH_KEYS); keys = (ch.secret_keys() or ()) if hasattr(ch, "secret_keys") else (); out = {}
    for k, v in patch.items():
        if str(k) == "secrets":
            if isinstance(v, dict): out.update({str(x): y for x, y in v.items() if str(x).lower() not in path_keys})
        elif callable(sk) and sk(k, keys): out[str(k)] = v
    return out

def _check_secret_kv(tk, name, secret_kv):
    """校验渠道密钥：键非空合规、值非空白字符串；不合格抛 -32602（调用方保证零写盘）。"""
    ps = getattr(tk, "psecrets", None); good_key, good_proj = getattr(ps, "_safe_key", None), getattr(ps, "_safe_proj", None)
    for k, v in secret_kv.items():
        ok = isinstance(k, str) and bool(k) and k == k.strip() and not k.startswith("/") and "\0" not in k and isinstance(v, str) and bool(v.strip())
        ok = ok and (not callable(good_key) or bool(good_key(k))) and (not callable(good_proj) or bool(good_proj("_channel_" + str(name))))
        if not ok: raise _err(-32602, "invalid channel secret", "INVALID_PARAMS")

def _patch_path_cfg(patch):
    """补丁里指向凭据文件的路径配置（顶层或 secrets 里的 credentials/credentials_file）。"""
    out = {}
    for k, v in (patch.items() if isinstance(patch, dict) else ()):
        if str(k) == "secrets":
            if isinstance(v, dict): out.update({str(x): y for x, y in v.items() if str(x).lower() in _PATH_KEYS})
        elif str(k).lower() in _PATH_KEYS: out[str(k)] = v
    return out

def _cred_snapshot(tasks, ch, patch, root):
    """有 _credentials_path 的渠道（飞书）写盘前拍凭据文件快照：(路径, 原本是否存在, 原文)；路径必须落在实例根内。"""
    fn = getattr(ch, "_credentials_path", None)
    if not callable(fn): return None
    raw_root = str(root or "")
    if not raw_root or not os.path.isdir(raw_root): raise ValueError("instance root is not available")
    real_root = os.path.realpath(raw_root); path = os.path.join(real_root, str(fn(_patch_path_cfg(patch)) or ""))
    real = os.path.realpath(path)
    if real != real_root and not real.startswith(real_root + os.sep): raise ValueError("credentials path escapes the instance")
    existed = os.path.lexists(path)
    return path, existed, (tasks.fsio.read(path).decode("utf-8") if existed else None)

def _rollback_cred(tasks, cred):
    if not cred: return
    path, existed, old = cred
    try:
        if existed: tasks.fsio.write(path, old, mode=0o600)
        elif os.path.lexists(path): os.unlink(path)
    except Exception: log.exception("channel credentials rollback failed")

def _rollback_secrets(tasks, tk, scope, written, old_table):
    if not written: return
    try:
        with tasks.psecrets._lock(tk):
            if old_table is None: tasks.psecrets._drop_dir(tk, scope)
            else: tasks.psecrets._write(tk, scope, old_table["secrets"])
    except Exception: log.exception("channel secret rollback failed")

class ProtoHandlers:
    def __init__(self, br, hub):
        self.br, self.hub = br, hub
        self._cond = threading.Condition(); self._inflight = set(); self._idem = {}
        self._history_hot = []; self._hot_bytes = 0; self._next_hid = 1; self._earliest_hid = 1
        self._state = os.path.join(self._root(), "state"); os.makedirs(self._state, exist_ok=True)
        self._idem_path = os.path.join(self._state, "proto-idem.json")
        self._hist_path = os.path.join(self._state, "proto-history.jsonl")
        self._load_idem(); self._load_history()
        global _DEFAULT
        _DEFAULT = self

    def _tasks(self): return getattr(self.br, "tasks", None)
    def _tk(self):
        t = self._tasks(); me = getattr(t, "_me", None)
        return me() if callable(me) else t
    def _fsio(self):
        t = self._tasks(); return getattr(t, "fsio", None) or getattr(self._tk(), "fsio", None)
    def _root(self):
        t = self._tasks(); return str(getattr(self.br, "ROOT", "") or getattr(t, "ROOT", "") or ".")

    def _read_json(self, path):
        data = {}
        try:
            with open(path, encoding="utf-8") as f: data = json.load(f)
        except FileNotFoundError:
            log.debug("proto state file absent: %s", os.path.basename(path))
        except (OSError, ValueError) as exc:
            log.warning("proto state file unreadable %s: %s", os.path.basename(path), exc)
        return data if isinstance(data, dict) else {}

    def _load_idem(self):
        data = self._read_json(self._idem_path); clean = {}
        for cid, row in data.items():
            if isinstance(cid, str) and isinstance(row, dict) and isinstance(row.get("digest"), str) and isinstance(row.get("result"), dict):
                clean[cid] = row
        self._idem = clean; self._prune_idem_locked()

    def _prune_idem_locked(self):
        if not self._idem: return
        now = time.time(); rows = sorted(self._idem.items(), key=lambda kv: float(kv[1].get("ts") or 0), reverse=True); kept = {}
        for i, (cid, row) in enumerate(rows):
            if i >= _IDEM_MAX: break
            if i < _IDEM_KEEP or now - float(row.get("ts") or 0) <= _IDEM_TTL: kept[cid] = row
        self._idem = kept

    def _save_idem_locked(self):
        fsio = self._fsio()
        if fsio is None: raise RuntimeError("tasks.fsio is unavailable")
        fsio.write_json(self._idem_path, self._idem, 1)

    @staticmethod
    def _line_bytes(rec):
        return len((json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))

    def _disk_rows(self):
        text = ""
        try:
            with open(self._hist_path, encoding="utf-8") as f: text = f.read()
        except FileNotFoundError:
            log.debug("proto history file absent")
        except OSError as exc:
            log.warning("proto history unreadable: %s", exc)
        rows = []
        for line in text.splitlines():
            if not line.strip(): continue
            try: rec = json.loads(line)
            except ValueError as exc:
                log.warning("proto history line unreadable: %s", exc); rec = {"_bad": 1}
            if isinstance(rec, dict) and not rec.get("_bad") and isinstance(rec.get("hid"), int): rows.append(rec)
        rows.sort(key=lambda r: r["hid"]); return rows

    def _trim_hot_locked(self):
        while self._history_hot and (len(self._history_hot) > _HOT_MAX or self._hot_bytes > _HOT_BYTES):
            self._hot_bytes -= self._line_bytes(self._history_hot.pop(0))

    def _load_history(self):
        rows = self._disk_rows()
        if rows:
            self._next_hid = max(r["hid"] for r in rows) + 1; self._earliest_hid = rows[0]["hid"]
            self._history_hot = rows[-_HOT_MAX:]; self._hot_bytes = sum(self._line_bytes(r) for r in self._history_hot); self._trim_hot_locked()
        if os.path.isfile(self._hist_path) and os.path.getsize(self._hist_path) > _DISK_MAX: self._compact_history_locked()

    def _compact_history_locked(self):
        rows = self._disk_rows(); kept, total = [], 0
        for rec in reversed(rows):
            line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"; b = len(line.encode("utf-8"))
            if len(kept) >= 2000 or total + b > _COMPACT_MAX: break
            kept.append((rec, line)); total += b
        kept.reverse(); fsio = self._fsio()
        if fsio is None: raise RuntimeError("tasks.fsio is unavailable")
        if kept:
            self._earliest_hid = kept[0][0]["hid"]; fsio.write(self._hist_path, "".join(line for _, line in kept))
            self._history_hot = [rec for rec, _ in kept[-_HOT_MAX:]]; self._hot_bytes = sum(self._line_bytes(r) for r in self._history_hot); self._trim_hot_locked()
        else:
            fsio.write(self._hist_path, ""); self._history_hot = []; self._hot_bytes = 0

    def append_history(self, target, role, text, turn_id="", msg_seq=0, message_id="", source_channel="app", external_ref=None, aborted=False):
        """唯一历史写盘入口：单调 hid、单条 64KiB 截断、4MiB 磁盘原子压缩、零 REF_FIELDS。"""
        s = str(text) if text is not None else ""; raw = s.encode("utf-8")
        truncated = len(raw) > _TEXT_MAX
        if truncated: s = raw[:_TEXT_MAX].decode("utf-8", "ignore")
        ext = sanitize_external_ref(external_ref) if external_ref is not None else None
        with self._cond:
            hid = self._next_hid; self._next_hid += 1
            rec = {"hid": hid, "target": str(target or ""), "role": str(role or ""), "text": s,
                   "turnId": str(turn_id or ""), "msgSeq": int(msg_seq or 0), "messageId": str(message_id or ""),
                   "channel": str(source_channel or ""), "ts": _pw.iso_now(), "externalRef": ext,
                   "aborted": bool(aborted), "truncated": bool(truncated)}
            line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"; fsio = self._fsio()
            if fsio is None: raise RuntimeError("tasks.fsio is unavailable")
            os.makedirs(self._state, exist_ok=True); fsio.append(self._hist_path, line)
            self._history_hot.append(rec); self._hot_bytes += len(line.encode("utf-8")); self._trim_hot_locked()
            if os.path.getsize(self._hist_path) > _DISK_MAX: self._compact_history_locked()
            return dict(rec)

    def external_ref_of(self, turn_id):
        with self._cond:
            val = _EXT_REFS.get(str(turn_id or ""))
        return dict(val) if isinstance(val, dict) else None

    def _coordinator_harness(self, tk):
        t = self._tasks(); rt = t.runtime("ctrl") if callable(getattr(t, "runtime", None)) else {}
        ag = str((rt or {}).get("agent") or "")
        if not ag and callable(getattr(t.agents, "default_for", None)):
            df = t.agents.default_for(tk, "ctrl_chat")
            ag = str((df or {}).get("agent") or "") if (df or {}).get("ok") else ""
        return ag or "claude"

    def _coordinator(self):
        name = str(getattr(self.br, "NAME", "") or getattr(self._tasks(), "SLUG", "") or "coordinator")
        return {"id": "coordinator", _K_DISPLAY: name, "role": "coordinator", "project": "", "line": "",
                "harness": self._coordinator_harness(self._tk()), "model": "", "status": "active", "pendingCount": 0}

    def _resolve_target(self, target):
        if not isinstance(target, str) or not target: raise _err(-32602, "target must be coordinator, member:<id> or project:<id>", "INVALID_PARAMS")
        tk, mb = self._tk(), self._tasks().members
        if target == "coordinator": return "coordinator", None, self._coordinator_harness(tk), None
        if target.startswith("member:"):
            ident = target[len("member:"):]
            if not ident: raise _err(-32602, "member target requires an id", "INVALID_PARAMS")
            key = ident if mb.get(tk, ident) else mb.resolve(tk, ident); rec = mb.get(tk, key) if key else None
            if not rec or rec.get("status") != "active": raise _err(-32002, "member not found", "NOT_FOUND", {"resourceType": "member"})
            return "member:" + key, key, str(rec.get("agent") or "claude"), rec
        if target.startswith("project:"):
            pid = target[len("project:"):]
            if not pid: raise _err(-32602, "project target requires an id", "INVALID_PARAMS")
            entries = mb.pload(tk); proj = mb.container_of_name(tk, pid)
            if pid not in entries and proj not in entries: raise _err(-32002, "project not found", "NOT_FOUND", {"resourceType": "project"})
            proj = proj if proj in entries else pid; lead = mb.lead_of(tk, proj)
            if not lead: raise _err(-32002, "project has no active lead", "NOT_FOUND", {"resourceType": "project"})
            mkey = mb.resolve(tk, mb.display(lead)) or ""
            if not mkey: raise _err(-32002, "project lead not resolvable", "NOT_FOUND", {"resourceType": "member"})
            return "project:" + proj, mkey, str(lead.get("agent") or "claude"), lead
        raise _err(-32602, "target must be coordinator, member:<id> or project:<id>", "INVALID_PARAMS")

    def _history_target(self, target):
        if target == "coordinator": return "coordinator"
        if target.startswith("member:"):
            ident = target[len("member:"):]
            if not ident: return target
            mb, tk = self._tasks().members, self._tk(); key = ident if mb.get(tk, ident) else mb.resolve(tk, ident)
            return "member:" + (key or ident)
        if target.startswith("project:"):
            pid = target[len("project:"):]
            if not pid: return target
            mb, tk = self._tasks().members, self._tk()
            return "project:" + (mb.container_of_name(tk, pid) or pid)
        return target

    def _blocked_or_raise(self, harness, rec=None):
        if self._tasks().agents.is_blocked_harness(harness, self._tk(), rec if isinstance(rec, dict) else None):
            raise _err(-32004, "harness blocked by local policy", "POLICY_BLOCKED",
                       {"code": "POLICY_BLOCKED", "policy": "blocked_harness", "exitCode": 126, "harness": harness})

    def _pending_counts(self, tk):
        counts = {}
        if not callable(getattr(self._tasks(), "_mod", None)): return counts
        try: d = self._tasks()._mod("perms").load(tk)
        except Exception as exc:
            log.warning("pending approval counts unavailable: %r", exc); return counts
        for x in d.get("reqs") or []:
            if isinstance(x, dict) and x.get("status") == "pending":
                s = str(x.get("subject") or "")
                if s: counts[s] = counts.get(s, 0) + 1
        return counts

    def snapshot(self, params=None, cancel_event=None):
        boot_id, seq = self.hub.snapshot_anchor()
        status = self.status({}, cancel_event)
        channels = self.channels_list({}, cancel_event)["channels"]
        listing = self.members_list({}, cancel_event)
        pending = self.approvals_list({"status": "pending"}, cancel_event)["approvals"]
        resources = status.get("resources") if isinstance(status.get("resources"), dict) else {}
        return {"bootId": boot_id, "seq": seq, "status": status, "channels": channels, "coordinator": listing["coordinator"],
                "members": listing.get("members", []), "pendingApprovals": pending, "resources": resources}

    def status(self, params=None, cancel_event=None):
        br, tasks, tk, root = self.br, self._tasks(), self._tk(), self._root()
        inst = os.path.basename(os.path.normpath(root)) if root else ""
        if not inst or inst == ".": inst = str(getattr(br, "NAME", "") or getattr(tasks, "SLUG", "") or "instance")
        meta = getattr(br, "META", None); version = str(meta.get("version") or "") if isinstance(meta, dict) else ""
        chs = self.channels_list({}, cancel_event)["channels"] if hasattr(br, "channels") else []
        mb = getattr(tasks, "members", None); rows = mb.rows(tk) if mb is not None and callable(getattr(mb, "rows", None)) else []
        active = 0; all_tasks = getattr(tasks, "all_tasks", None)
        if callable(all_tasks): active = sum(1 for t in all_tasks() if t.get("status") in getattr(tasks, "ACTIVE", ("approved", "running", "waiting")))
        resmod = getattr(tasks, "res", None)
        resources = resmod.snapshot(root) if resmod is not None and callable(getattr(resmod, "snapshot", None)) else {}
        return {"instanceId": inst, "version": version, "channels": chs,
                "memberCount": sum(1 for _, rec in rows if rec.get("status") == "active"),
                "activeTaskCount": active, "resources": resources}

    def members_list(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; project = params.get("project")
        if project is not None and not isinstance(project, str): raise _err(-32602, "project must be a string", "INVALID_PARAMS")
        tk, mb = self._tk(), self._tasks().members; counts = self._pending_counts(tk); items = []
        for mkey, rec in mb.rows(tk, sort=True):
            if project:
                proj = str(rec.get("project") or "")
                if proj != project and mb.container_of_name(tk, proj) != mb.container_of_name(tk, project): continue
            tpl = {}; templates = getattr(mb, "TEMPLATES", None)
            if isinstance(templates, dict): tpl = templates.get(rec.get("template") or "") or {}
            items.append({"id": mkey, _K_DISPLAY: mb.display(rec), "role": rec.get("role") or tpl.get("role") or "",
                          "project": rec.get("project") or "", "line": rec.get("line") or "",
                          "harness": rec.get("agent") or "claude", "model": rec.get("model") or "",
                          "status": rec.get("status") or "", "pendingCount": counts.get(mkey, 0)})
        return {"coordinator": self._coordinator(), "members": items}

    def chat_send(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}
        target, text, client_id = params.get("target"), params.get("text"), params.get("clientMsgId")
        if not isinstance(text, str) or not text.strip(): raise _err(-32602, "text must be a non-empty string", "INVALID_PARAMS")
        if not isinstance(client_id, str) or not client_id: raise _err(-32602, "clientMsgId must be a non-empty string", "INVALID_PARAMS")
        mentions = params.get("mentions")
        if mentions is not None and not isinstance(mentions, list): raise _err(-32602, "mentions must be a list", "INVALID_PARAMS")
        raw_ext = params.get("externalRef")
        if raw_ext is not None and not isinstance(raw_ext, dict): raise _err(-32602, "externalRef must be an object", "INVALID_PARAMS")
        ext = sanitize_external_ref(raw_ext) if raw_ext is not None else None
        canon, mkey, harness, rec = self._resolve_target(target); self._blocked_or_raise(harness, rec)
        digest_src = json.dumps({"target": canon, "text": text, "mentions": mentions, "externalRef": ext}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()
        with self._cond:
            while client_id in self._inflight: self._cond.wait()
            self._prune_idem_locked(); got = self._idem.get(client_id)
            if got is not None:
                if got.get("digest") != digest:
                    raise _err(-32003, "clientMsgId already used with different parameters", "CONFLICT", {"clientMsgId": client_id})
                return dict(got.get("result") or {})
            self._inflight.add(client_id)
        turn_id = "turn_" + uuid.uuid4().hex[:12]; result = {"turnId": turn_id, "accepted": True, "routedTo": canon}
        cfg = getattr(self.br, "CFG", None) or {}
        app_cfg = ((cfg.get("channels") or {}).get("app") or {}) if isinstance(cfg, dict) else {}
        ev = {"channel": "app", "sender_type": "user", "chat_type": "p2p", "sender_id": str(app_cfg.get("owner_id") or "app_owner"),
              "sender_name": str(getattr(self.br, "OWNER_NAME", "")), "chat_id": "proto", "content": text, "message_id": turn_id, "turn_id": turn_id,
              "create_time": str(int(time.time() * 1000))}
        if mentions is not None: ev["mentions"] = list(mentions)
        if ext is not None:
            ev["external_ref"] = dict(ext)
            with self._cond:
                _EXT_REFS[turn_id] = dict(ext)
                while len(_EXT_REFS) > 1000: _EXT_REFS.pop(next(iter(_EXT_REFS)), None)
        if target == "coordinator": ev["proto_target"] = "coordinator"
        else: ev["proto_member"] = mkey
        try: res = self.br.dispatch(ev)
        except Exception as exc:
            with self._cond: self._inflight.discard(client_id); _EXT_REFS.pop(turn_id, None); self._cond.notify_all()
            raise _err(-32000, "dispatch failed: " + (str(exc)[:160] or type(exc).__name__), "DISPATCH_FAILED") from exc
        if isinstance(res, str) and res.startswith("skipped:"):
            with self._cond: self._inflight.discard(client_id); _EXT_REFS.pop(turn_id, None); self._cond.notify_all()
            raise _err(-32000, "message was not accepted: " + res[:160], "DISPATCH_FAILED", {"reason": res[:200]})
        with self._cond:
            try:
                self._idem[client_id] = {"client_msg_id": client_id, "digest": digest, "result": dict(result), "ts": time.time(), "target": canon, "routed_to": canon}
                self._prune_idem_locked()
                self.append_history(canon, "user", text, turn_id=turn_id, msg_seq=0, message_id=turn_id,
                                    source_channel="app", external_ref=ext, aborted=False)
                self._save_idem_locked()
            finally:
                self._inflight.discard(client_id); self._cond.notify_all()
        return dict(result)

    def chat_history(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; target = params.get("target")
        if not isinstance(target, str) or not target.strip(): raise _err(-32602, "target must be a non-empty string", "INVALID_PARAMS")
        limit = params.get("limit", 50)
        if limit is None: limit = 50
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 200:
            raise _err(-32602, "limit must be an integer between 1 and 200", "INVALID_PARAMS")
        cursor = params.get("cursor")
        if cursor is not None and (isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 0):
            raise _err(-32602, "cursor must be a non-negative integer", "INVALID_PARAMS")
        canon = self._history_target(target)
        with self._cond:
            rows = self._disk_rows()
            if not rows: rows = list(self._history_hot)
            earliest = rows[0]["hid"] if rows else self._earliest_hid
            if cursor is not None and rows and cursor < earliest and not (cursor == 0 and earliest <= 1):
                raise _err(-32002, "history cursor expired", "NOT_FOUND", {"code": "NOT_FOUND", "resourceType": "cursor", "expired": True})
            sel = [r for r in rows if r.get("target") == canon]
            if cursor is not None and not (cursor == 0 and earliest <= 1): pool = [r for r in sel if r["hid"] < cursor][-limit:]
            else: pool = sel[-limit:]
            msgs, used = [], 0
            for rec in reversed(pool):
                b = len(json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                if msgs and used + b + 2 > _PAGE_MAX - 512: break
                msgs.append(dict(rec)); used += b + 2
            msgs.reverse(); next_cursor = None
            if msgs and any(r["hid"] < msgs[0]["hid"] for r in sel): next_cursor = msgs[0]["hid"]
            return {"messages": msgs, "nextCursor": next_cursor, "hasMore": next_cursor is not None}

    def chat_cancel(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; turn_id = params.get("turnId")
        if not isinstance(turn_id, str) or not turn_id: raise _err(-32602, "turnId must be a non-empty string", "INVALID_PARAMS")
        br = self.br; hit = False; cancels = []
        with br.lock:
            pending = getattr(br, "pending", None)
            if isinstance(pending, dict):
                changed = False
                for k in list(pending):
                    row = pending.get(k) or {}; ev = row.get("ev") if isinstance(row, dict) else None
                    if not row.get("started") and ((isinstance(ev, dict) and ev.get("message_id") == turn_id) or str(k).endswith("|" + turn_id)):
                        pending.pop(k, None); changed = True; hit = True
                if changed and callable(getattr(br, "save", None)) and getattr(br, "PEND_FILE", None): br.save(br.PEND_FILE, pending)
            active = getattr(br, "ACTIVE", None); a = active.get(turn_id) if isinstance(active, dict) else None
            if a: cancels.append(a); hit = True
            if hit and isinstance(getattr(br, "RECALLED", None), list) and turn_id not in br.RECALLED:
                br.RECALLED.append(turn_id); del br.RECALLED[:-500]
        for a in cancels: br.cancel_turn(a)
        return {"cancelled": bool(hit)}

    def approvals_list(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; status = params.get("status", "pending")
        if status is None: status = "pending"
        if status not in ("pending", "all"): raise _err(-32602, "status must be pending or all", "INVALID_PARAMS")
        tk = self._tk(); perms = self._tasks()._mod("perms"); perms.recover_interrupted(tk); d = perms.load(tk)
        rows = list(d.get("reqs") or [])
        if status == "all": rows += list(d.get("superseded") or [])
        else: rows = [x for x in rows if x.get("status") in ("pending", "expired")]
        rows.sort(key=lambda x: x.get("n") or 0)
        return {"approvals": [self.br.approval_public(x) for x in rows]}

    def approvals_decide(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; aid, dec = params.get("approvalId"), params.get("decision")
        if not isinstance(aid, str) or not aid: raise _err(-32602, "approvalId must be a non-empty string", "INVALID_PARAMS")
        if dec not in ("allow_once", "allow_always", "deny"): raise _err(-32602, "decision must be allow_once, allow_always or deny", "INVALID_PARAMS")
        mapped = {"allow_once": "once", "allow_always": "always", "deny": "deny"}[dec]
        by = getattr(self.br, "OWNER_NAME", None) or getattr(self._tk(), "OWNER_NAME", "")
        fn = getattr(self.br, "perm_decide_structured", None)
        if not callable(fn): raise RuntimeError("perm_decide_structured is unavailable")
        res = fn(aid, mapped, by=by)
        if not res.get("ok"):
            if res.get("error") == "not_found": raise _err(-32002, res.get("message") or "approval not found", "NOT_FOUND", {"resourceType": "approval", "approvalId": aid})
            if res.get("error") == "conflict": raise _err(-32003, res.get("message") or "approval already decided", "CONFLICT", {"resourceType": "approval", "approvalId": aid})
        return {"ok": bool(res.get("ok")), "error": res.get("error", ""), "approval": res.get("approval"), "message": res.get("message", "")}

    def _channel_instance(self, name):
        chs = self.br.channels; obj = getattr(chs, "_OBJECTS", {}).get(name)
        if obj is not None: return obj
        cls = chs.CHANNELS[name]; host_fn = getattr(chs, "_host", None); cfg_fn = getattr(chs, "_channel_cfg", None)
        if callable(host_fn) and callable(cfg_fn): return cls(host_fn(), cfg_fn(name))
        return chs.get(name)

    def channels_list(self, params=None, cancel_event=None):
        chs = self.br.channels; out = []
        for name in chs.CHANNELS:
            ch = self._channel_instance(name); info = dict(ch.status_info() or {}); cfg = dict(ch.public_config() or {})
            item = {"name": name, "status": info, "config": cfg}
            for k, v in info.items(): item.setdefault(k, v)
            for k, v in cfg.items(): item.setdefault(k, v)
            out.append(item)
        return {"channels": out}

    def _broadcast_channel_status(self, payload):
        proto = getattr(self.br, "PROTO", None)
        if proto is None: return
        fn = getattr(proto, "emit_channel_status_changed", None)
        try:
            if callable(fn): fn(payload); return
            fn = getattr(proto, "publish", None)
            if callable(fn): fn("bot.channel.status_changed", payload); return
            fn = getattr(proto, "emit", None)
            if callable(fn): fn("bot.channel.status_changed", payload); return
            hub = getattr(proto, "hub", None); fn = getattr(hub, "publish", None)
            if callable(fn): fn("bot.channel.status_changed", payload)
        except Exception:
            log.exception("channel status broadcast failed")

    def channels_configure(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; name, patch = params.get("channel"), params.get("patch")
        if not isinstance(name, str) or not name: raise _err(-32602, "channel must be a non-empty string", "INVALID_PARAMS")
        if not isinstance(patch, dict): raise _err(-32602, "patch must be an object", "INVALID_PARAMS")
        chs = self.br.channels
        if name not in chs.CHANNELS: raise _err(-32002, "channel not found", "NOT_FOUND", {"resourceType": "channel", "channel": name})
        ch, tasks, tk = self._channel_instance(name), self._tasks(), self._tk()
        scope = "_channel_" + name; cfg_patch, secret_kv, restart, written_keys, fps, secret_names, cred, old_table = {}, {}, False, [], {}, [], None, _SNAP_UNSET
        config_path = getattr(self.br, "CFG_PATH", None) or os.path.join(self._root(), "config.json")
        try:
            patch_secrets = _patch_secret_kv(ch, patch); _check_secret_kv(tk, name, patch_secrets)
            if patch_secrets: tasks.psecrets.meta(tk, scope); old_table = copy.deepcopy(tasks.psecrets._read(tk, scope))
            cred = _cred_snapshot(tasks, ch, patch, self._root())
            cfg_patch, secret_kv, restart = ch.apply_configure(patch)
            if not isinstance(cfg_patch, dict) or not isinstance(secret_kv, dict): raise ValueError("invalid channel config result")
            _check_secret_kv(tk, name, secret_kv)
            if secret_kv and old_table is _SNAP_UNSET: tasks.psecrets.meta(tk, scope); old_table = copy.deepcopy(tasks.psecrets._read(tk, scope))
            for k, v in sorted(secret_kv.items()):
                meta = tasks.psecrets.set_secret(tk, scope, k, v, purpose="channel:" + name, by="proto")
                written_keys.append(k); fps[k] = meta.get("fp") or ""; secret_names.append(k)
            writer = getattr(ch, "_write_credentials", None)
            if secret_kv and callable(writer): writer(cfg_patch, secret_kv)
            if cfg_patch: tasks.fsio.patch_json(config_path, {"channels": {name: cfg_patch}})
        except Exception as exc:
            _rollback_cred(tasks, cred); _rollback_secrets(tasks, tk, scope, written_keys, old_table)
            if isinstance(exc, _pw.YcpError): raise
            if isinstance(exc, ValueError): raise _err(-32602, str(exc)[:200] or "invalid channel config", "INVALID_PARAMS") from exc
            if isinstance(exc, OSError):
                log.exception("channel configure write failed")
                raise _err(-32000, "channel configure write failed: " + (exc.strerror or type(exc).__name__), "INTERNAL_ERROR") from exc
            raise _err(-32000, str(exc)[:200] or "channel configure failed", "INTERNAL_ERROR") from exc
        with self.br.lock:
            cfg = getattr(self.br, "CFG", None); entry = None
            if isinstance(cfg, dict):
                chans = cfg.setdefault("channels", {})
                if isinstance(chans, dict):
                    entry = chans.setdefault(name, {})
                    if isinstance(entry, dict): entry.update(cfg_patch)
            bch = getattr(self.br, "CHANNELS", None)
            if isinstance(bch, dict):
                e2 = bch.setdefault(name, {})
                if isinstance(e2, dict) and e2 is not entry: e2.update(cfg_patch)
            feishu = chs.FEISHU; wecom = chs.WECOM
            if feishu is not None and name == feishu and "enabled" in cfg_patch: self.br.FEISHU_ON = bool(cfg_patch.get("enabled"))
            if wecom is not None and name == wecom:
                now_cfg = dict(((bch or {}).get(name) or {})) if isinstance(bch, dict) else {}; w = self.br.WECOM
                if isinstance(w, dict): w.update(now_cfg)
                else: self.br.WECOM = now_cfg
            if cfg_patch:
                if isinstance(getattr(ch, "cfg", None), dict): ch.cfg.update(cfg_patch)
                obj = getattr(chs, "_OBJECTS", {}).get(name)
                if obj is not None and obj is not ch and isinstance(getattr(obj, "cfg", None), dict): obj.cfg.update(cfg_patch)
        info = dict(ch.status_info() or {}); pub = dict(ch.public_config() or {})
        payload = {"channel": name, "status": info, "config": pub, "secretsConfigured": secret_names, "fingerprints": fps, "secretFingerprints": fps, "restartRequired": bool(restart)}
        self._broadcast_channel_status(payload); out = dict(payload); out["ok"] = True; return out

    def agents_discover(self, params=None, cancel_event=None):
        params = params if isinstance(params, dict) else {}; refresh = params.get("refresh") is True
        tasks, tk = self._tasks(), self._tk(); agents = tasks.agents
        if refresh:
            th = agents.bg_start("yb-bg-proto-discover", lambda: agents.refresh_models(tk))
            if th is not None and callable(getattr(th, "join", None)): th.join()
        items = []
        for name, cls in agents.AGENTS.items():
            label = str(getattr(cls, "label", name) or name)
            if agents.is_blocked_harness(name, tk):
                items.append({"id": name, _K_DISPLAY: label, "harness": name, "harnessId": name, "model": "", "loginState": "blocked", "available": False, "status": "blocked", "blockReason": "policy_blocked", "models": []})
                continue
            info = agents.profile(tk, name, probe=False, bootstrap=False); st = str(info.get("status") or "")
            cat = info.get("catalog") if isinstance(info.get("catalog"), dict) else {}; login = cat.get("login")
            if st == "blocked": state = "blocked"
            elif login is False or st == "not_logged_in": state = "not_logged_in"
            elif login is True or info.get("usable"): state = "logged_in"
            else: state = "unknown"
            item = {"id": name, _K_DISPLAY: label, "harness": name, "harnessId": name, "model": info.get("model") or "",
                    "loginState": state, "available": bool(info.get("usable")), "status": st, "models": list(info.get("models") or [])}
            if st == "blocked": item.update(blockReason="policy_blocked", loginState="blocked", available=False)
            items.append(item)
        return {"agents": items}

    def dispatch(self, method, params, cancel_event=None):
        table = {"bot.snapshot": self.snapshot, "bot.status": self.status, "bot.members.list": self.members_list,
                 "bot.chat.send": self.chat_send, "bot.chat.history": self.chat_history, "bot.chat.cancel": self.chat_cancel,
                 "bot.approvals.list": self.approvals_list, "bot.approvals.decide": self.approvals_decide,
                 "bot.channels.list": self.channels_list, "bot.channels.configure": self.channels_configure,
                 "bot.agents.discover": self.agents_discover}
        fn = table.get(method)
        if fn is None: raise _pw.YcpError(-32601, f"method not found: {method}", "METHOD_NOT_FOUND")
        return fn(params if isinstance(params, dict) else {}, cancel_event)

def dispatch(method, params, cancel_event=None):
    if _DEFAULT is None: raise RuntimeError("ProtoHandlers is not initialized")
    return _DEFAULT.dispatch(method, params, cancel_event)

def append_history(target, role, text, turn_id="", msg_seq=0, message_id="", source_channel="app", external_ref=None, aborted=False):
    if _DEFAULT is None: raise RuntimeError("ProtoHandlers is not initialized")
    return _DEFAULT.append_history(target, role, text, turn_id=turn_id, msg_seq=msg_seq, message_id=message_id, source_channel=source_channel, external_ref=external_ref, aborted=aborted)
