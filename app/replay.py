#!/usr/bin/env python3
"""渠道事件形状的脱敏录制、导出检查和离线回放入口。

Input:  入口处的原始渠道事件（飞书共享网关、lark-cli、企微网关）；实例 state 下的 event-shapes.jsonl
Output: 只含形状和假值的 JSONL；导出前的敏感形状检查；测试回放时的入口结果
Pos:    纯形状处理模块：正文和名字换成等长占位，ID 用加盐散列换成稳定假值；不存真值、不写事件内容日志
"""
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import time

SCHEMA = 1
STATE_FILE = "event-shapes.jsonl"
KEY_FILE = "event-shapes-key.json"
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
        prefix = text.split("_", 1)[0] + "_" if "_" in text and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,8}", text.split("_", 1)[0]) else "id_"
        return prefix + "fake_" + _digest_text(digest)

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

    def sanitize(self, value, key=""):
        if isinstance(value, dict):
            return {str(k): self.sanitize(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.sanitize(v, key) for v in value]
        if isinstance(value, str):
            if _key_name(key) in PRESERVE_VALUE_KEYS: return value
            if is_time_key(key): return "0"
            stripped = value.strip()
            if stripped.startswith(("{", "[")):
                try:
                    inner = json.loads(value)
                except ValueError:
                    inner = None
                else:
                    return json.dumps(self.sanitize(inner), ensure_ascii=False, separators=(",", ":"))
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


def record_event(root, fsio, source, raw):
    """把一条入口事件的形状追加进实例 state。只在配置打开时由服务调；内容已经全换成假值。"""
    shape = ShapeSanitizer(_salt(root, fsio)).sanitize(raw)
    row = {"schema": SCHEMA, "source": str(source), "shape": shape}
    path = os.path.join(root, "state", STATE_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fsio.append(path, json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    return row


def walk_strings(value, path="$"):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from walk_strings(v, path + "." + str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk_strings(v, path + "[" + str(i) + "]")
    elif isinstance(value, str):
        yield path, value


def sensitive_hits(value):
    """导出前的最后一遍扫描。返回 [(路径, 种类)]；不报原值，免得扫描输出本身泄密。"""
    hits = []
    for path, text in walk_strings(value):
        key = path.rsplit(".", 1)[-1].split("[", 1)[0]
        if REAL_ID.search(text) or is_id_key(key) and text and "fake" not in text.lower(): hits.append((path, "id"))
        if EMAIL.search(text): hits.append((path, "email"))
        if PHONE.search(text) or INTL_PHONE.search(text): hits.append((path, "phone"))
        if URL.search(text): hits.append((path, "url"))
    return hits


def shape_signature(value, key=""):
    """去重用的形状签名：键、容器类型、列表长度、消息类型原样；值的具体占位和长短不算新形状。"""
    if isinstance(value, dict):
        return ["dict", sorted((str(k), shape_signature(v, k)) for k, v in value.items())]
    if isinstance(value, list):
        return ["list", len(value), [shape_signature(v, key) for v in value]]
    if isinstance(value, str):
        if _key_name(key) in PRESERVE_VALUE_KEYS: return ["text", value]
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try: inner = json.loads(value)
            except ValueError: inner = None
            else: return ["json", shape_signature(inner)]
        return ["str-empty"] if value == "" else ["str"]
    if isinstance(value, bool): return ["bool"]
    if value is None: return ["none"]
    if isinstance(value, int): return ["int"]
    if isinstance(value, float): return ["float"]
    return [type(value).__name__]


def canonical(row):
    return json.dumps({"source": row.get("source"), "shape": shape_signature(row.get("shape"))}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def export_rows(inputs):
    """读若干 state jsonl，按 source+形状签名去重。返回 (行, 拒绝原因)；敏感值和坏行都在拒绝原因里，不写原值。"""
    rows, bad, seen = [], [], set()
    for name in inputs:
        with open(name, encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip(): continue
                try:
                    row = json.loads(line)
                    if row.get("schema") != SCHEMA or not isinstance(row.get("shape"), (dict, list)) or not row.get("source"):
                        raise ValueError("schema/source/shape")
                except (ValueError, TypeError) as e:
                    bad.append(f"{name}:{lineno}: {type(e).__name__}")
                    continue
                hits = sensitive_hits(row.get("shape"))
                if hits:
                    bad.extend(f"{name}:{lineno}:{path}: {kind}" for path, kind in hits)
                    continue
                key = canonical(row)
                if key not in seen:
                    seen.add(key)
                    rows.append({"schema": SCHEMA, "source": row["source"], "shape": row["shape"]})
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


def _legacy_replay_row(host, row):
    """历史代码没有入口收口函数时的同路回放：只给验证修复前修订用。异常不在这里吃掉，让它把回放测试打红。"""
    raw = freshen_times(copy.deepcopy(row.get("shape")))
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
    raw = freshen_times(copy.deepcopy(row.get("shape")))
    source = row.get("source")
    if not hasattr(host, "feishu_gateway_receive"): return _legacy_replay_row(host, row)
    if source == "feishu-gateway": return host.feishu_gateway_receive(raw)
    if source == "feishu-lark-message": return host.feishu_lark_message_event(raw)
    if source == "feishu-lark-card": return host.feishu_lark_kind_event(raw, "card")
    if source == "feishu-lark-menu": return host.feishu_lark_kind_event(raw, "menu")
    if source == "feishu-lark-task": return host.feishu_lark_kind_event(raw, "task")
    if source == "wecom": return host.wecom_message_event(raw)
    return {"status": "skipped", "reason": "unknown-source:" + str(source)}
