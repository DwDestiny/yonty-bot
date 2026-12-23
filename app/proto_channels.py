#!/usr/bin/env python3
"""YCP v1 渠道列举、channels_configure、密文键值校验与凭据/密钥回滚辅助。

Input:  ProtoHandlers 实例（br/tasks/tk/root/cond）；请求 params 表；app/channel 对象的 apply_configure/public_config/status_info
Output: channels_list(ph, params, cancel_event) → {"channels": [...]}；channels_configure(ph, params, cancel_event) → 配置回执；
        以及 _patch_secret_kv/_check_secret_kv/_patch_path_cfg/_cred_snapshot/_rollback_cred/_rollback_secrets/_channel_instance/_broadcast_channel_status
Pos:    app/proto_handlers.py 的兄弟模块；由 ProtoHandlers.channels_list/channels_configure 薄委派；不反向依赖 bridge/proto 服务端；
        错误统一抛 proto_wire.YcpError；磁盘写只经 tasks.fsio。
"""
import copy, json, logging, os, sys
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
_SNAP_UNSET = object()
_PATH_KEYS = ("credentials", "credentials_file")

def _err(code, message, data_code, data=None):
    extra = dict(data) if isinstance(data, dict) else {}; extra.setdefault("code", data_code)
    return _pw.YcpError(code, message, data_code, extra)

def _patch_secret_kv(ch, patch):
    g = next((fn.__globals__ for cls in type(ch).__mro__ if (fn := cls.__dict__.get("apply_configure")) is not None and "secret_key" in getattr(fn, "__globals__", {})), {})
    sk = g.get("secret_key"); path_keys = set(g.get("CONFIG_PATH_KEYS") or _PATH_KEYS); keys = (ch.secret_keys() or ()) if hasattr(ch, "secret_keys") else (); out = {}
    for k, v in patch.items():
        if str(k) == "secrets":
            if isinstance(v, dict): out.update({str(x): y for x, y in v.items() if str(x).lower() not in path_keys})
        elif callable(sk) and sk(k, keys): out[str(k)] = v
    return out

def _check_secret_kv(tk, name, secret_kv):
    ps = getattr(tk, "psecrets", None); good_key, good_proj = getattr(ps, "_safe_key", None), getattr(ps, "_safe_proj", None)
    for k, v in secret_kv.items():
        ok = isinstance(k, str) and bool(k) and k == k.strip() and not k.startswith("/") and "\0" not in k and isinstance(v, str) and bool(v.strip())
        ok = ok and (not callable(good_key) or bool(good_key(k))) and (not callable(good_proj) or bool(good_proj("_channel_" + str(name))))
        if not ok: raise _err(-32602, "invalid channel secret", "INVALID_PARAMS")

def _patch_path_cfg(patch):
    out = {}
    for k, v in (patch.items() if isinstance(patch, dict) else ()):
        if str(k) == "secrets":
            if isinstance(v, dict): out.update({str(x): y for x, y in v.items() if str(x).lower() in _PATH_KEYS})
        elif str(k).lower() in _PATH_KEYS: out[str(k)] = v
    return out

def _cred_snapshot(tasks, ch, patch, root):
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

def _channel_instance(ph, name):
    chs = ph.br.channels; obj = getattr(chs, "_OBJECTS", {}).get(name)
    if obj is not None: return obj
    cls = chs.CHANNELS[name]; host_fn = getattr(chs, "_host", None); cfg_fn = getattr(chs, "_channel_cfg", None)
    if callable(host_fn) and callable(cfg_fn): return cls(host_fn(), cfg_fn(name))
    return chs.get(name)

def _broadcast_channel_status(ph, payload):
    proto = getattr(ph.br, "PROTO", None)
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

def channels_list(ph, params=None, cancel_event=None):
    chs = ph.br.channels; out = []
    for name in chs.CHANNELS:
        ch = _channel_instance(ph, name); info = dict(ch.status_info() or {}); cfg = dict(ch.public_config() or {})
        item = {"name": name, "status": info, "config": cfg}
        for k, v in info.items(): item.setdefault(k, v)
        for k, v in cfg.items(): item.setdefault(k, v)
        out.append(item)
    return {"channels": out}

def channels_configure(ph, params=None, cancel_event=None):
    params = params if isinstance(params, dict) else {}; name, patch = params.get("channel"), params.get("patch")
    if not isinstance(name, str) or not name: raise _err(-32602, "channel must be a non-empty string", "INVALID_PARAMS")
    if not isinstance(patch, dict): raise _err(-32602, "patch must be an object", "INVALID_PARAMS")
    chs = ph.br.channels
    if name not in chs.CHANNELS: raise _err(-32002, "channel not found", "NOT_FOUND", {"resourceType": "channel", "channel": name})
    ch, tasks, tk = _channel_instance(ph, name), ph._tasks(), ph._tk()
    scope = "_channel_" + name; cfg_patch, secret_kv, restart, written_keys, fps, secret_names, cred, old_table = {}, {}, False, [], {}, [], None, _SNAP_UNSET
    config_path = getattr(ph.br, "CFG_PATH", None) or os.path.join(ph._root(), "config.json")
    try:
        patch_secrets = _patch_secret_kv(ch, patch); _check_secret_kv(tk, name, patch_secrets)
        if patch_secrets: tasks.psecrets.meta(tk, scope); old_table = copy.deepcopy(tasks.psecrets._read(tk, scope))
        cred = _cred_snapshot(tasks, ch, patch, ph._root())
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
            log.exception("channel configure failed")
            raise _err(-32000, "channel configure failed: " + (exc.strerror or type(exc).__name__), "INTERNAL_ERROR") from exc
        raise _err(-32000, str(exc)[:200] or "channel configure failed", "INTERNAL_ERROR") from exc
    with ph.br.lock:
        cfg = getattr(ph.br, "CFG", None); entry = None
        if isinstance(cfg, dict):
            chans = cfg.setdefault("channels", {})
            if isinstance(chans, dict):
                entry = chans.setdefault(name, {})
                if isinstance(entry, dict): entry.update(cfg_patch)
        bch = getattr(ph.br, "CHANNELS", None)
        if isinstance(bch, dict):
            e2 = bch.setdefault(name, {})
            if isinstance(e2, dict) and e2 is not entry: e2.update(cfg_patch)
        feishu = chs.FEISHU; wecom = chs.WECOM
        if feishu is not None and name == feishu and "enabled" in cfg_patch: ph.br.FEISHU_ON = bool(cfg_patch.get("enabled"))
        if wecom is not None and name == wecom:
            now_cfg = dict(((bch or {}).get(name) or {})) if isinstance(bch, dict) else {}; w = ph.br.WECOM
            if isinstance(w, dict): w.update(now_cfg)
            else: ph.br.WECOM = now_cfg
        if cfg_patch:
            if isinstance(getattr(ch, "cfg", None), dict): ch.cfg.update(cfg_patch)
            obj = getattr(chs, "_OBJECTS", {}).get(name)
            if obj is not None and obj is not ch and isinstance(getattr(obj, "cfg", None), dict): obj.cfg.update(cfg_patch)
    info = dict(ch.status_info() or {}); pub = dict(ch.public_config() or {})
    payload = {"channel": name, "status": info, "config": pub, "secretsConfigured": secret_names, "fingerprints": fps, "secretFingerprints": fps, "restartRequired": bool(restart)}
    _broadcast_channel_status(ph, payload); out = dict(payload); out["ok"] = True; return out

__all__ = ["_SNAP_UNSET", "_patch_secret_kv", "_check_secret_kv", "_patch_path_cfg", "_cred_snapshot", "_rollback_cred",
           "_rollback_secrets", "_channel_instance", "_broadcast_channel_status", "channels_list", "channels_configure"]
