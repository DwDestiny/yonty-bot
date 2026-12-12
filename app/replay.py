#!/usr/bin/env python3
"""渠道事件形状的脱敏录制、导出检查和离线回放入口。

Input:  入口处的原始渠道事件（飞书共享网关、lark-cli、企微网关）；实例 state 下的 event-shapes.jsonl
Output: 只含形状和假值的 JSONL；导出前的敏感形状检查；测试回放时的入口结果
Pos:    纯形状处理模块：正文和名字换成等长占位，ID 用加盐散列换成稳定假值；不存真值、不写事件内容日志
"""
import copy
import hashlib
import hmac
import inspect
import json
import os
import re
import secrets
import stat
import time

SCHEMA = 1
STATE_FILE = "event-shapes.jsonl"
KEY_FILE = "event-shapes-key.json"
NOTE_FILE = "event-shapes-state.json"
DEFAULT_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_ROTATE_FILES = 1
PRESERVE_VALUE_KEYS = {
    "type", "event_type", "message_type", "msg_type", "msgtype", "chat_type", "chattype", "sender_type",
    "recall_type", "action_type", "kind", "sub_type", "scene", "status", "app", "feishu_app",
}
TIME_KEYS = {"create_time", "recall_time", "update_time", "timestamp", "time"}
ID_EXACT = {
    "id", "app_id", "open_id", "openid", "union_id", "unionid", "user_id", "userid", "chat_id", "chatid",
    "message_id", "messageid", "event_id", "eventid", "parent_id", "parentid", "root_id", "rootid", "thread_id", "threadid",
    "msgid", "token", "secret", "file_key", "filekey", "image_key", "imagekey", "callback_token", "callbacktoken", "tenant_key",
}
REAL_ID = re.compile(r"\b(?:ou|oc|om|on|omt|cli|evt)_[0-9a-f]{12,}\b", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?(?:1[3-9]\d{9}|09\d{8})(?!\d)")
INTL_PHONE = re.compile(r"(?<!\w)\+\d[\d\s().-]{7,}\d(?!\w)")
URL = re.compile(r"https?://", re.I)
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
COMMAND = re.compile(r"^(\s*/[A-Za-z][A-Za-z0-9_-]*)")
TOKEN = re.compile(r"(<at\s+user_id\s*=\s*\"?([^\">\s]+)\"?\s*>)([\s\S]*?)(</at>)|(@_user_\d+|@_all|@\u6240\u6709\u4eba|#\d+|[A-Za-z][A-Za-z0-9_-]*#\d+)")
FAKE_ALPHABET = "ghijklmnopqrstuvwxyz"
ID_PREFIXES = {"ou", "oc", "om", "on", "omt", "cli", "evt"}   # 平台固定的 ID 命名空间；企业自定义 ID 的下划线前缀不在这里，不能留进假值
ACTION_VALUE_KEYS = {"cmd", "perm", "c", "n", "talk", "back", "agent_update"}   # 卡片按钮回调里服务真正读取的固定键；其余键由发卡人和点卡人控制，不能原样留下
SERIALIZED_CONTENT_KEYS = {   # 消息 content 这类序列化 JSON 里平台和服务要读的固定键；其余键可被用户塞进去，录前换假键
    "text", "title", "content", "zh_cn", "en_us", "tag", "href", "user_id", "user_name", "open_id", "union_id",
    "image_key", "file_key", "file_name", "media_id", "video_key", "duration", "format", "width", "height", "size",
    "chat_id", "message_id", "latitude", "longitude", "address", "name", "code", "language", "markdown",
}


def _json_maybe(text):
    """试着按 JSON 读一个字符串，结果显式写成 ok/error；坏 JSON 由调用方按普通正文处理，不把异常换成含混的 None。"""
    try:
        return {"ok": True, "value": json.loads(text)}
    except ValueError as e:
        return {"ok": False, "error": type(e).__name__}


def _key_name(key):
    return str(key or "").lower()


def is_id_key(key):
    k = _key_name(key)
    return k in ID_EXACT or k.endswith("_id") or k.endswith("_key") or k.endswith("_token")


def is_time_key(key):
    return _key_name(key) in TIME_KEYS or _key_name(key).endswith("_time")


def _digest_text(digest, n=14):
    x = int.from_bytes(digest, "big")
    out = ""
    for _ in range(n):
        out = FAKE_ALPHABET[x % len(FAKE_ALPHABET)] + out
        x //= len(FAKE_ALPHABET)
    return out


class ShapeSanitizer:
    """一份录制数据集用的稳定假值映射。映射本身不落盘：用实例state里的随机盐做 HMAC，同一个真值总是同一个假值。"""

    def __init__(self, salt=b"yonty-event-shape-fixed-test-salt"):
        self.salt = salt if isinstance(salt, bytes) else str(salt).encode("utf-8")

    def fake_id(self, value, key=""):
        text = str(value)
        if not text: return text
        digest = hmac.new(self.salt, text.encode("utf-8"), hashlib.sha256).digest()
        head = text.split("_", 1)[0].lower() if "_" in text else ""
        prefix = head + "_" if head in ID_PREFIXES else "id_"
        return prefix + "fake_" + _digest_text(digest)

    def fake_key(self, key):
        """用户可控的字典键：换成稳定假键。键名本身不进 HMAC 以外的任何地方，服务协议要读的键由白名单原样留住。"""
        text = str(key)
        digest = hmac.new(self.salt, ("key\0" + text).encode("utf-8"), hashlib.sha256).digest()
        return "key_fake_" + _digest_text(digest, 18)

    def placeholder(self, text):
        """正文和名字的等长占位：空白留着，其余字符换掉；服务要认的命令词、@ 标记和编号写法留住。"""
        text = str(text)
        slash = COMMAND.match(text)
        head = slash.group(1) if slash else ""
        rest_pos = len(head)

        def mask_plain(part):
            return "".join(ch if ch.isspace() else (chr(0x6587) if CJK.match(ch) else "x") for ch in part)

        def replace_at(match):
            if match.group(1):
                inner = mask_plain(match.group(3))
                return '<at user_id="' + self.fake_id(match.group(2), "user_id") + '">' + inner + "</at>"
            return match.group(5)

        out = head
        pos = rest_pos
        for m in TOKEN.finditer(text, rest_pos):
            out += mask_plain(text[pos:m.start()])
            out += replace_at(m)
            pos = m.end()
        out += mask_plain(text[pos:])
        return out

    def sanitize(self, value, key="", parent="", key_mode=""):
        """递归脱敏。key_mode 是用户可控键的区域：action 用按钮协议白名单，content 用序列化消息内容白名单；其余键都换假键。"""
        if (key == "value" and parent == "action") or key == "action_value": mode = "action"
        elif key_mode: mode = key_mode
        elif key == "content": mode = "content"
        else: mode = ""
        whitelist = ACTION_VALUE_KEYS if mode == "action" else SERIALIZED_CONTENT_KEYS if mode else set()
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                name = str(k)
                if mode and name not in whitelist: name = self.fake_key(name)
                out[name] = self.sanitize(v, k, key, mode)
            return out
        if isinstance(value, list):
            return [self.sanitize(v, key, parent, mode) for v in value]
        if isinstance(value, str):
            if _key_name(key) in PRESERVE_VALUE_KEYS: return value
            if is_time_key(key): return "0"
            stripped = value.strip()
            if stripped.startswith(("{", "[")):
                parsed = _json_maybe(value)
                if parsed["ok"]:
                    return json.dumps(self.sanitize(parsed["value"], key_mode=mode or "content"), ensure_ascii=False, separators=(",", ":"))
            if is_id_key(key) or re.fullmatch(r"(?:ou|oc|om|on|omt|cli|evt)_[A-Za-z0-9_-]{4,}", value, re.I):
                return self.fake_id(value, key)
            return self.placeholder(value)
        if isinstance(value, bool) or value is None: return value
        if isinstance(value, (int, float)): return 0
        return self.placeholder(str(value))


def sanitize_event(raw, salt=None):
    return ShapeSanitizer(salt or b"yonty-event-shape-fixed-test-salt").sanitize(raw)


_SALTS = {}


def _salt(root, fsio):
    """录制数据集的盐：一份实例一份，坏了不悄悄换（换了以前录的引用就对不上）。只经 fsio 读写。"""
    if root in _SALTS: return _SALTS[root]
    path = os.path.join(root, "state", KEY_FILE)
    try:
        data = json.loads(fsio.read(path).decode("utf-8"))
        if not isinstance(data.get("key"), str) or len(data["key"]) < 64: raise ValueError("bad key")
        key = bytes.fromhex(data["key"])
    except FileNotFoundError:
        key = secrets.token_bytes(32)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fsio.write(path, json.dumps({"key": key.hex()}, ensure_ascii=False), 0o600)
    _SALTS[root] = key
    return key


def recording_limits(opts):
    """录制占用上限。配置写坏时退回默认：上限必须是一个正整数，轮转份数必须是非负整数（布尔不是整数配置）。"""
    opts = opts if isinstance(opts, dict) else {}
    max_bytes = opts.get("max_bytes")
    rotate_files = opts.get("rotate_files")
    if type(max_bytes) is not int or max_bytes <= 0: max_bytes = DEFAULT_MAX_BYTES
    if type(rotate_files) is not int or rotate_files < 0: rotate_files = DEFAULT_ROTATE_FILES
    return max_bytes, rotate_files


def _note_path(root):
    return os.path.join(root, "state", NOTE_FILE)


def recording_state(root):
    """录制停录状态。文件不存在是正常空账；读不出来或形状不对时把错误显式放进返回值，调用方失败关闭并在 /status 说明。"""
    path = _note_path(root)
    if not os.path.lexists(path): return {}
    try:
        with open(path, encoding="utf-8") as f: state = json.load(f)
    except (OSError, ValueError) as e:
        return {"state_error": type(e).__name__}
    return state if isinstance(state, dict) else {"state_error": "bad-shape"}


def recording_full(root):
    """上一次写不下时记下的停录状态。用户清理出轮转位置后，下一条事件会清掉这个标记。"""
    return bool(recording_state(root).get("full"))


_WRITE_ERROR_ROOTS = set()


def recording_write_error(root):
    """上一次写失败时记下的停录状态。状态文件自己也写不进去或读不出来时，内存标记至少保住这个进程里的 /status。"""
    state = recording_state(root)
    return root in _WRITE_ERROR_ROOTS or bool(state.get("write_error") or state.get("state_error"))


_RUNTIME_ERROR_ROOTS = {}


def recording_runtime_error(root):
    """本进程里最近一次非写盘类录制失败。重启后重试；失败原因只有异常类型，不带事件内容。"""
    return _RUNTIME_ERROR_ROOTS.get(root, "")


def mark_recording_runtime_error(root, err):
    """把非写盘类录制失败记成停录：消息入口不受影响，/status 能看到已经停下。返回给人看的错误种类。"""
    _RUNTIME_ERROR_ROOTS[root] = type(err).__name__
    return _RUNTIME_ERROR_ROOTS[root]


def _save_recording_state(root, fsio, state):
    os.makedirs(os.path.dirname(_note_path(root)), exist_ok=True)
    fsio.write_json(_note_path(root), state, 1)


def _mark_full(root, fsio, state, max_bytes, rotate_files, reason):
    state.update(full=True, reason=reason, at=time.time(), max_bytes=max_bytes, rotate_files=rotate_files)
    _save_recording_state(root, fsio, state)


def _clear_full(root, fsio, state):
    for key in ("full", "reason", "at", "max_bytes", "rotate_files"): state.pop(key, None)
    _save_recording_state(root, fsio, state)


def _mark_write_error(root, fsio, state, err):
    """记下写失败。返回 (状态文件有没有写进去, 没写进去的错误种类)：内存标记已经保住 /status，调用方不用靠再抛错盖住原来的失败。"""
    _WRITE_ERROR_ROOTS.add(root)
    state.pop("state_error", None)
    state.update(write_error=True, reason=type(err).__name__, at=time.time())
    try:
        _save_recording_state(root, fsio, state)
    except OSError as e:
        return False, type(e).__name__
    return True, ""


def _clear_write_error(root, fsio, state):
    for key in ("write_error", "reason", "at", "state_error"): state.pop(key, None)
    _save_recording_state(root, fsio, state)
    _WRITE_ERROR_ROOTS.discard(root)


def _write_target_ready(path):
    """停录后用户有没有把写入位置修好：只看不写。修好后的下一条事件照常被录，写不进去会再停下。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return os.access(os.path.dirname(path), os.W_OK | os.X_OK)
    return stat.S_ISREG(st.st_mode) and os.access(path, os.W_OK)


def _file_size(path):
    """录制活动文件现在多大。文件还没有是 0；stat 失败继续抛出，按写失败停录，不把不可读当成空文件接着写。"""
    if not os.path.lexists(path): return 0
    return os.lstat(path).st_size


def _can_rotate(path, keep):
    return keep > 0 and not os.path.lexists(path + "." + str(keep))


def _raise_recording_state_error(state):
    """停录状态本身读不出来时按写失败停下。错误由外层统一记进内存和状态文件，不用空状态继续录。"""
    if not state.get("state_error"): return
    raise OSError("recording state unreadable")


def record_event(root, fsio, source, raw, opts=None, role_ids=None):
    """把一条入口事件的形状追加进实例 state。只在配置打开时由服务调；内容已经全换成假值。
    role_ids 里是实例配置认出的主人/机器人真 ID：这里只写同一份盐散列后的假 ID，真值不落盘。
    单个文件到 max_bytes 就顺次轮转，轮转份数也满了就停录；不覆盖旧轮转文件，免得已录下的形状被悄悄丢掉。
    写不进去也停录：消息入口不受影响；用户把写入位置修好后，下一条事件自动继续。写失败先记状态再抛给入口收口。"""
    path = os.path.join(root, "state", STATE_FILE)
    state = recording_state(root)
    try:
        _raise_recording_state_error(state)
        if recording_write_error(root):
            if not _write_target_ready(path) or not _write_target_ready(_note_path(root)): return None
            _clear_write_error(root, fsio, state)
            state = recording_state(root)
            _raise_recording_state_error(state)
        sanitizer = ShapeSanitizer(_salt(root, fsio))
        shape = sanitizer.sanitize(raw)
        row = {"schema": SCHEMA, "source": str(source), "shape": shape}
        roles = {}
        for role in ("owner", "bot"):
            real = str((role_ids or {}).get(role) or "")
            if real: roles[role] = sanitizer.fake_id(real, "user_id")
        if roles: row["roles"] = roles
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        need = len(text.encode("utf-8"))
        max_bytes, keep = recording_limits(opts)
        size = _file_size(path)
        if state.get("full"):
            if size + need <= max_bytes or _can_rotate(path, keep): _clear_full(root, fsio, state)
            else: return None
        if need > max_bytes:
            _mark_full(root, fsio, state, max_bytes, keep, "row_too_large")
            return None
        if size + need > max_bytes:
            rotated = False
            if _can_rotate(path, keep): rotated = fsio.rotate_file(path, keep)
            if not rotated:
                _mark_full(root, fsio, state, max_bytes, keep, "size_limit")
                return None
        fsio.append(path, text)
        return row
    except OSError as e:
        _mark_write_error(root, fsio, state, e)
        raise


def _pattern_key_hit(text):
    """键名本身像不像一类敏感值。只用于扫描和路径脱敏，不把键名原文带进报告。"""
    return bool(REAL_ID.search(text) or EMAIL.search(text) or PHONE.search(text) or INTL_PHONE.search(text) or URL.search(text))


def _path_segment(key):
    text = str(key)
    return "<key>" if _pattern_key_hit(text) else text


def walk_strings(value, path="$"):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from walk_strings(v, path + "." + _path_segment(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk_strings(v, path + "[" + str(i) + "]")
    elif isinstance(value, str):
        yield path, value


def walk_key_strings(value, path="$"):
    """遍历字典键本身。路径里的可疑键换成占位，扫描结果才不反过来泄密。"""
    if isinstance(value, dict):
        for k, v in value.items():
            key_path = path + "." + _path_segment(k)
            yield key_path, str(k)
            yield from walk_key_strings(v, key_path)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk_key_strings(v, path + "[" + str(i) + "]")


def sensitive_hits(value):
    """导出前的最后一遍扫描，字符串值和字典键都扫。返回 [(路径, 种类)]；不报原值，免得扫描输出本身泄密。"""
    hits = []
    for path, text in walk_strings(value):
        key = path.rsplit(".", 1)[-1].split("[", 1)[0]
        if REAL_ID.search(text) or is_id_key(key) and text and "fake" not in text.lower(): hits.append((path, "id"))
        if EMAIL.search(text): hits.append((path, "email"))
        if PHONE.search(text) or INTL_PHONE.search(text): hits.append((path, "phone"))
        if URL.search(text): hits.append((path, "url"))
    for path, text in walk_key_strings(value):
        if REAL_ID.search(text): hits.append((path, "id"))
        if EMAIL.search(text): hits.append((path, "email"))
        if PHONE.search(text) or INTL_PHONE.search(text): hits.append((path, "phone"))
        if URL.search(text): hits.append((path, "url"))
    return hits


def shape_signature(value, key=""):
    """去重用的形状签名：键、容器类型、列表长度、消息类型原样；值的具体占位和长短不算新形状。斜杠命令按服务分流用的命令词计入签名。"""
    if isinstance(value, dict):
        return ["dict", sorted((str(k), shape_signature(v, k)) for k, v in value.items())]
    if isinstance(value, list):
        return ["list", len(value), [shape_signature(v, key) for v in value]]
    if isinstance(value, str):
        if _key_name(key) in PRESERVE_VALUE_KEYS: return ["text", value]
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            parsed = _json_maybe(value)
            if parsed["ok"]: return ["json", shape_signature(parsed["value"])]
        if value == "": return ["str-empty"]
        cmd = COMMAND.match(value)
        if cmd: return ["cmd", cmd.group(1).strip().lower()]
        return ["str"]
    if isinstance(value, bool): return ["bool"]
    if value is None: return ["none"]
    if isinstance(value, int): return ["int"]
    if isinstance(value, float): return ["float"]
    return [type(value).__name__]


def _id_scalar(value):
    """飞书 ID 在事件里的几种写法（字符串、{id: {open_id: …}}、operator_id 嵌套）取出一个标量；取不到是空串。"""
    if isinstance(value, str): return value
    if not isinstance(value, dict): return ""
    for key in ("open_id", "user_id", "union_id", "userid", "id", "operator_id", "sender_id"):
        got = _id_scalar(value.get(key))
        if got: return got
    return ""


def _gateway_data(shape):
    data = shape.get("event") if isinstance(shape, dict) else {}
    if isinstance(data, dict) and isinstance(data.get("event"), dict): data = data["event"]
    return data if isinstance(data, dict) else {}


def _event_sender_id(shape, source):
    """录制形状里发这件事的人：归一消息是 sender_id，卡片和菜单是 operator；网关原始形状在 event.sender / event.operator。"""
    if not isinstance(shape, dict): return ""
    if source == "wecom": return str(shape.get("userid") or "")
    for value in (shape.get("sender_id"), shape.get("operator_id"), shape.get("operator"), shape.get("sender")):
        got = _id_scalar(value)
        if got: return got
    origin = shape.get("origin")
    if isinstance(origin, dict):
        got = _id_scalar(origin.get("sender_id"))
        if got: return got
    data = _gateway_data(shape)
    for value in (data.get("sender"), data.get("operator"), data.get("operator_id")):
        got = _id_scalar(value)
        if got: return got
    return ""


def _event_mentions(shape):
    """消息事件里的 @ 对象。归一形状在顶层 mentions，网关原始形状在 event.message.mentions。"""
    rows = shape.get("mentions") if isinstance(shape, dict) else None
    if isinstance(rows, list): return rows
    msg = _gateway_data(shape).get("message")
    rows = msg.get("mentions") if isinstance(msg, dict) else None
    return rows if isinstance(rows, list) else []


def shape_roles(row):
    """去重用的角色形状：发送人是主人、机器人还是其他人；@ 的每个对象各是什么角色。只比对 roles 里录下的假 ID，不写真值。"""
    roles = row.get("roles")
    if not isinstance(roles, dict) or not (roles.get("owner") or roles.get("bot")): return {}
    shape = row.get("shape")

    def role(value):
        text = str(value or "")
        if text and text == str(roles.get("owner") or ""): return "owner"
        if text and text == str(roles.get("bot") or ""): return "bot"
        return "other"

    out = {}
    sender = _event_sender_id(shape, row.get("source"))
    if sender: out["sender"] = role(sender)
    mentioned = []
    for item in _event_mentions(shape):
        if not isinstance(item, dict): continue
        mid = _id_scalar(item.get("id")) or _id_scalar(item)
        if mid: mentioned.append(role(mid))
    if mentioned: out["mentions"] = sorted(mentioned)
    return out


def canonical(row):
    return json.dumps({"source": row.get("source"), "role_shape": shape_roles(row), "shape": shape_signature(row.get("shape"))}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def export_rows(inputs):
    """读若干 state jsonl，按 source+形状签名去重。返回 (行, 拒绝原因)；敏感值和坏行都在拒绝原因里，不写原值。"""
    rows, bad, seen = [], [], set()
    for name in inputs:
        with open(name, encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip(): continue
                try:
                    row = json.loads(line)
                    roles = row.get("roles")
                    if row.get("schema") != SCHEMA or not isinstance(row.get("shape"), (dict, list)) or not row.get("source"):
                        raise ValueError("schema/source/shape")
                    if roles is not None and (not isinstance(roles, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in roles.items())):
                        raise ValueError("roles")
                except (ValueError, TypeError) as e:
                    bad.append(f"{name}:{lineno}: {type(e).__name__}")
                else:
                    hits = sensitive_hits({"shape": row.get("shape"), "roles": roles or {}})
                    if hits:
                        bad.extend(f"{name}:{lineno}:{path}: {kind}" for path, kind in hits)
                        continue
                    key = canonical(row)
                    if key not in seen:
                        seen.add(key)
                        out = {"schema": SCHEMA, "source": row["source"], "shape": row["shape"]}
                        if roles: out["roles"] = dict(roles)
                        rows.append(out)
    return rows, bad


def freshen_times(value, key=""):
    """回放时把时间字段换成现在：静态 fixtures 不会因为变旧而被陈旧消息闸门外提前丢掉，形状和类型不变。"""
    if isinstance(value, dict): return {k: freshen_times(v, k) for k, v in value.items()}
    if isinstance(value, list): return [freshen_times(v, key) for v in value]
    if is_time_key(key) and isinstance(value, (str, int, float)) and not isinstance(value, bool):
        now = int(time.time() * 1000)
        if isinstance(value, int) and not isinstance(value, bool): return now
        if isinstance(value, float): return float(now)
        return str(now)
    return value


def _replace_role_ids(value, mapping):
    """把录制实例的角色假 ID 换成回放实例的角色假 ID。嵌套在 <at user_id=...> 正文里的也算，键名不动。"""
    if isinstance(value, dict): return {k: _replace_role_ids(v, mapping) for k, v in value.items()}
    if isinstance(value, list): return [_replace_role_ids(v, mapping) for v in value]
    if isinstance(value, str):
        for old, new in mapping.items():
            if old and new and old != new: value = value.replace(old, new)
        return value
    return value


def _call_owner_lookup(fn, app):
    """按函数真实签名决定带不带 lookup=False；函数自己出错继续抛给回放结果，不把查不到主人悄悄当成没有这个角色。"""
    params = inspect.signature(fn).parameters
    if "lookup" in params: return str(fn(app, lookup=False) or "")
    return str(fn(app) or "")


def _role_targets(host, source, raw):
    """回放实例里主人和机器人现在的 ID。次要飞书应用查不到主人时不能拿主应用的 ID 顶替；查询失败继续抛出让回放变红。"""
    out = {"owner": "", "bot": ""}
    if str(source).startswith("feishu"):
        app = str((raw or {}).get("app") or (raw or {}).get("feishu_app") or "")
        main = str(host.feishu_gateway_default_app()) if hasattr(host, "feishu_gateway_default_app") else ""
        if hasattr(host, "feishu_owner_open_id"):
            out["owner"] = _call_owner_lookup(host.feishu_owner_open_id, app)
        if not out["owner"] and (not app or app == main): out["owner"] = str(getattr(host, "OWNER_OPEN_ID", "") or "")
        if hasattr(host, "feishu_app_bot_id"):
            out["bot"] = str(host.feishu_app_bot_id(app) or "")
        if not out["bot"] and (not app or app == main): out["bot"] = str(getattr(host, "BOT_OPEN_ID", "") or "")
    elif source == "wecom":
        out["owner"] = str(((getattr(host, "WECOM", None) or {}).get("owner_userid")) or "")
    return out


def replay_role_mapping(host, row, raw):
    """roles 里记录的假 ID → 当前回放实例同角色的 ID。没有 roles 的老 fixtures 原样回放。"""
    roles = row.get("roles")
    if not isinstance(roles, dict): return {}
    targets = _role_targets(host, row.get("source"), raw)
    return {str(roles[role]): targets[role] for role in ("owner", "bot") if roles.get(role) and targets.get(role)}


def replay_shape(host, row):
    """回放前的一份形状：时间换成现在，录制实例的主人/机器人假 ID 换成回放实例同角色的 ID。"""
    raw = freshen_times(copy.deepcopy(row.get("shape")))
    return _replace_role_ids(raw, replay_role_mapping(host, row, raw))


def _legacy_replay_row(host, row):
    """历史代码没有入口收口函数时的同路回放：只给验证修复前修订用。异常不在这里吃掉，让它把回放测试打红。"""
    raw = replay_shape(host, row)
    source = row.get("source")

    def legacy_dispatch(ev):
        old_enqueue = host.enqueue
        queued = []
        def noticed(key, item):
            queued.append((key, item))
            return old_enqueue(key, item)
        host.enqueue = noticed
        try:
            host.dispatch(ev)
        finally:
            host.enqueue = old_enqueue
        return {"status": "queued", "reason": "queued"} if queued else {"status": "skipped", "reason": "legacy-not-queued"}

    if source == "feishu-gateway":
        kind, ev = host.feishu_gateway_event(raw)
        if kind == "message": return legacy_dispatch(ev)
        if kind == "card": host.card_handle(ev); return {"status": "handled", "reason": "card"}
        if kind == "menu": host.menu_handle(ev); return {"status": "handled", "reason": "menu"}
        if kind == "recall": host.recall(ev.get("message_id"), ev.get("recall_type")); return {"status": "handled", "reason": "recall"}
        if kind == "task":
            if host.FT: host.FT.on_event(ev); return {"status": "handled", "reason": "task"}
            return {"status": "skipped", "reason": "no-task-sync"}
        return {"status": "skipped", "reason": "unknown-gateway-event"}
    if source == "feishu-lark-message": return legacy_dispatch(dict(raw, channel="feishu"))
    if source == "feishu-lark-card": host.card_handle(raw); return {"status": "handled", "reason": "card"}
    if source == "feishu-lark-menu": host.menu_handle(raw); return {"status": "handled", "reason": "menu"}
    if source == "feishu-lark-task":
        if not host.FT: return {"status": "skipped", "reason": "no-task-sync"}
        host.FT.on_event(raw)
        return {"status": "handled", "reason": "task"}
    if source == "wecom": return legacy_dispatch(host.wecom_event(raw))
    return {"status": "skipped", "reason": "unknown-source:" + str(source)}


def replay_row(host, row):
    """把一条导出形状喂回服务的真实入口。入口函数返回同一个 outcome 形状，测试只看状态和原因，不碰真网络。"""
    raw = replay_shape(host, row)
    source = row.get("source")
    if not hasattr(host, "feishu_gateway_receive"): return _legacy_replay_row(host, row)
    if source == "feishu-gateway": return host.feishu_gateway_receive(raw)
    if source == "feishu-lark-message": return host.feishu_lark_message_event(raw)
    if source == "feishu-lark-card": return host.feishu_lark_kind_event(raw, "card")
    if source == "feishu-lark-menu": return host.feishu_lark_kind_event(raw, "menu")
    if source == "feishu-lark-task": return host.feishu_lark_kind_event(raw, "task")
    if source == "wecom": return host.wecom_message_event(raw)
    return {"status": "skipped", "reason": "unknown-source:" + str(source)}
