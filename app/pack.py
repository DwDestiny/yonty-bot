#!/usr/bin/env python3
"""模式包 yonty.pack/v1：安全读包、校验、解析答案、生成只读启用计划。

Input:  tasks 模块（tk）、pack --do validate/plan 的请求、包目录和答案 JSON
Output: validate/plan 的一行 JSON 回执；plan 不写实例状态、不启动智能体程序、不联网
Pos:    tasks.py 按文件路径加载；bridge 只在主人私聊链上的主控那一轮调用 command()。
        包目录从根目录 fd 逐级 O_NOFOLLOW 打开，目录枚举、fstat 和文件读取不换成按路径重开
"""
import errno, hashlib, importlib.util, json, math, os, posixpath, re, stat, types

MAX_PACK_JSON = 64 * 1024
MAX_FILE = 256 * 1024
MAX_FILES = 200
MAX_ACTION_SPEC = 20 * 1024
VAR_RE = re.compile(r"\{\{([^{}]+)\}\}")
KEY_UNDERSCORE_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
KEY_DASH_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SKILL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
ACTION_NAME_RE = re.compile(r"^[a-z0-9][\w.-]{0,40}$")
FEATURES = {"skillhub/v1", "webhook/v1", "actions/v1", "review/v1"}
QUESTION_TYPES = {"string", "path", "choice", "boolean", "secret_file", "agent"}
SOURCE_TYPES = {"builtin", "local", "community"}
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
HOOK_KINDS = {"hmac", "github", "x"}
DEDUPE = {"service", "schedule_instance", "input_hash"}
UNSUPPORTED_FIELDS = {"install", "setup", "postinstall", "run_install", "trust_level", "trusted", "signed", "signature", "mounts"}
LANGS = {"zh-CN", "en-US"}
READ_HOOK = None   # 测试钩子：hook(phase, relpath)，生产永远是 None

_MODS = {}


def sibling(name):
    """按路径装同目录模块；一个进程里可有多个实例，不能靠 sys.modules。"""
    if name not in _MODS:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
        spec = importlib.util.spec_from_file_location("yb_pack_" + name + "_" + str(abs(hash(path))), path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _MODS[name] = m
    return _MODS[name]


def canonical(obj):
    """17.4 的规范化序列化：UTF-8、不转义非 ASCII、键递归字典序、紧凑分隔符、一行。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest_of(plan):
    body = {k: v for k, v in plan.items() if k != "digest"}
    return "sha256:" + hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def _finite(obj):
    if isinstance(obj, float) and not math.isfinite(obj): raise ValueError("non-finite number")
    if isinstance(obj, dict):
        for v in obj.values(): _finite(v)
    elif isinstance(obj, list):
        for v in obj: _finite(v)


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError("duplicate key")
        out[k] = v
    return out


def strict_json(data):
    """严格 JSON：重复键、NaN、Infinity、注释、尾随逗号都不是合法输入。"""
    if isinstance(data, bytes): text = data.decode("utf-8")
    else: text = str(data)
    obj = json.loads(text, object_pairs_hook=_pairs, parse_constant=lambda x: (_ for _ in ()).throw(ValueError("non-finite constant " + x)))
    _finite(obj)
    return obj


def lit(tk, ident):
    return tk.i18n.label("pack_literal", ident, "zh")


def lits(tk):
    return types.SimpleNamespace(
        owner=lit(tk, "owner"), cont=lit(tk, "continue"), new=lit(tk, "new"), version=lit(tk, "version_line"),
        permanent=lit(tk, "permanent"), no=lit(tk, "no"), execute=lit(tk, "execute"), explore=lit(tk, "explore"),
        review=lit(tk, "review"), research=lit(tk, "research"), provided=lit(tk, "provided"), missing=lit(tk, "missing"),
        never_title=lit(tk, "never_title"))


def err(errors, tr, path, code, detail=""):
    errors.append({"path": str(path), "code": code, "msg": tr("pack.err." + code[2:].lower(), detail=str(detail or path))})


def sorted_errors(errors):
    return sorted(errors, key=lambda x: (x.get("path") or "", x.get("code") or ""))


def result(errors, tr, ok_body=None):
    if errors:
        dedup = {(x.get("path"), x.get("code"), x.get("msg")): x for x in errors}
        return {"ok": False, "errors": sorted_errors(dedup.values())}
    return dict(ok_body or {}, ok=True)


def _path(parent, key):
    return (parent + "." if parent else "") + str(key)


def _unknown(errors, tr, obj, allowed, path):
    if not isinstance(obj, dict): return
    for k in obj:
        if k not in allowed: err(errors, tr, _path(path, k), "E_UNKNOWN_FIELD", k)


def _req(errors, tr, obj, key, path):
    if not isinstance(obj, dict) or key not in obj or obj.get(key) is None:
        err(errors, tr, _path(path, key), "E_MISSING_FIELD", key); return None, False
    return obj.get(key), True


def _is_num(v): return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
def _is_int(v): return isinstance(v, int) and not isinstance(v, bool)


def _str(errors, tr, v, path, minlen=0, maxlen=None, pattern=None, code="E_VALUE"):
    if not isinstance(v, str): err(errors, tr, path, "E_TYPE", "string"); return False
    if len(v) < minlen or (maxlen is not None and len(v) > maxlen) or (pattern and not pattern.fullmatch(v)):
        err(errors, tr, path, code, v); return False
    return True


def _str_len_maybe(errors, tr, v, path, minlen=0, maxlen=None, pattern=None, resolved=False):
    """含变量的长度/正则留到替换后查；类型始终现在查。"""
    if not isinstance(v, str): err(errors, tr, path, "E_TYPE", "string"); return False
    if _has_var(v) and not resolved: return True
    return _str(errors, tr, v, path, minlen, maxlen, pattern)


def _arr(errors, tr, v, path, strings=True, unique=False, maxlen=None):
    if not isinstance(v, list): err(errors, tr, path, "E_TYPE", "array"); return False
    ok = True
    if strings:
        for i, x in enumerate(v):
            if not isinstance(x, str): err(errors, tr, f"{path}[{i}]", "E_TYPE", "string"); ok = False
    if unique:
        seen = set()
        for i, x in enumerate(v):
            mark = json.dumps(x, ensure_ascii=False, sort_keys=True)
            if mark in seen: err(errors, tr, f"{path}[{i}]", "E_DUP", x); ok = False
            else: seen.add(mark)
    if maxlen is not None and len(v) > maxlen: err(errors, tr, path, "E_VALUE", len(v)); ok = False
    return ok


def _ltext(errors, tr, v, path):
    if not isinstance(v, dict): err(errors, tr, path, "E_TYPE", "ltext"); return False
    ok = True
    for k in v:
        if k not in LANGS: err(errors, tr, _path(path, k), "E_LOCALE", k); ok = False
    if "zh-CN" not in v: err(errors, tr, _path(path, "zh-CN"), "E_LOCALE", "zh-CN"); ok = False
    for k, x in v.items():
        if k not in LANGS: continue
        if not isinstance(x, str): err(errors, tr, _path(path, k), "E_TYPE", "string"); ok = False
        elif not x or len(x) > 2000: err(errors, tr, _path(path, k), "E_VALUE", len(x)); ok = False
    return ok


def pick_ltext(v, lang):
    """实例语言（zh/en）取 ltext；缺 en-US 回退 zh-CN。"""
    if isinstance(v, str): return v
    if not isinstance(v, dict): return ""
    tag = "zh-CN" if lang == "zh" else "en-US"
    return str(v.get(tag) or v.get("zh-CN") or "")


def _unsupported_scan(errors, tr, obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = _path(path, k)
            if k in UNSUPPORTED_FIELDS: err(errors, tr, p, "E_UNSUPPORTED", k)
            _unsupported_scan(errors, tr, v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj): _unsupported_scan(errors, tr, v, f"{path}[{i}]" if path else f"[{i}]")


def _posix_rel(v):
    if not isinstance(v, str) or not v or v.startswith("/") or "\0" in v: return ""
    parts = [x for x in v.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." or x == ".git" for x in parts): return ""
    return "/".join(parts)


def _fileref_items(v):
    """文件引用展开成（语言键或空串，路径）。语言键只用于错误 path 精确到引用字段。"""
    if isinstance(v, str): return [("", v)]
    if isinstance(v, dict): return [(k, x) for k, x in v.items() if k in LANGS]
    return []


def _fileref_paths(v):
    return [x for _k, x in _fileref_items(v) if isinstance(x, str)]


def _fileref(errors, tr, v, path):
    if isinstance(v, str):
        ok = bool(_posix_rel(v))
        if not ok: err(errors, tr, path, "E_FILE", v)
        return ok
    if not isinstance(v, dict): err(errors, tr, path, "E_TYPE", "file reference"); return False
    ok = True
    for k in v:
        if k not in LANGS: err(errors, tr, _path(path, k), "E_LOCALE", k); ok = False
    if "zh-CN" not in v: err(errors, tr, _path(path, "zh-CN"), "E_LOCALE", "zh-CN"); ok = False
    for k, x in v.items():
        if not isinstance(x, str): err(errors, tr, _path(path, k), "E_TYPE", "string"); ok = False
        elif not _posix_rel(x): err(errors, tr, _path(path, k), "E_FILE", x); ok = False
    return ok


def choose_file(v, lang):
    if isinstance(v, str): return _posix_rel(v)
    if isinstance(v, dict):
        tag = "zh-CN" if lang == "zh" else "en-US"
        return _posix_rel(v.get(tag) or v.get("zh-CN") or "")
    return ""


def _cond_parts(s):
    m = re.fullmatch(r"\s*([^\s=!<>()]+)\s*(?:(==|!=)\s*(.+?)\s*)?", s or "")
    if not m: return None
    key, op, val = m.groups()
    if any(x in s for x in ("(", ")")) or re.search(r"\b(?:and|or|contains)\b", s or "") or "<" in s: return None
    if op:
        if not val: return None
        if val.startswith('"'):
            q = re.fullmatch(r'"([^"\\]*)"', val)
            if not q: return None
            val = q.group(1)
        elif re.search(r"\s", val) or '"' in val: return None
    return key, op, val


def validate_cond(errors, tr, s, path, keys):
    if not isinstance(s, str): err(errors, tr, path, "E_TYPE", "string"); return False
    p = _cond_parts(s)
    if not p or p[0] not in keys: err(errors, tr, path, "E_COND", s); return False
    return True


def eval_cond(s, values):
    p = _cond_parts(s)
    if not p: return False
    key, op, val = p
    got = values.get(key)
    if not op: return got is True or (isinstance(got, str) and bool(got))
    text = "" if got is None or isinstance(got, bool) else str(got)
    return text == val if op == "==" else text != val


def scan_vars(text):
    return VAR_RE.findall(text or "")


def _scan_var_values(errors, tr, obj, path, valid, secret, missing_project=False):
    if isinstance(obj, dict):
        for k, v in obj.items(): _scan_var_values(errors, tr, v, _path(path, k), valid, secret, missing_project)
    elif isinstance(obj, list):
        for i, v in enumerate(obj): _scan_var_values(errors, tr, v, f"{path}[{i}]", valid, secret, missing_project)
    elif isinstance(obj, str):
        for key in scan_vars(obj):
            if key in secret: err(errors, tr, path, "E_VAR_SECRET", key)
            elif key == "project" and missing_project: err(errors, tr, path, "E_VAR_UNKNOWN", key)
            elif key not in valid and key != "project": err(errors, tr, path, "E_VAR_UNKNOWN", key)


def substitute(obj, values, errors, tr, path="", secret=()):
    if isinstance(obj, dict): return {k: substitute(v, values, errors, tr, _path(path, k), secret) for k, v in obj.items()}
    if isinstance(obj, list): return [substitute(v, values, errors, tr, f"{path}[{i}]", secret) for i, v in enumerate(obj)]
    if not isinstance(obj, str): return obj
    def repl(m):
        key = m.group(1)
        if key in secret:
            err(errors, tr, path, "E_VAR_SECRET", key); return m.group(0)
        if key not in values:
            err(errors, tr, path, "E_VAR_UNKNOWN", key); return m.group(0)
        return str(values[key])
    return VAR_RE.sub(repl, obj)


class PackDir:
    def __init__(self, files=None, dirs=None, errors=None, root=""):
        self.files, self.dirs, self.errors, self.root = files or {}, dirs or set(), errors or [], root


def _read_fd(fd, limit):
    data = b""
    while len(data) <= limit:
        x = os.read(fd, min(65536, limit + 1 - len(data)))
        if not x: break
        data += x
    return data


def read_pack_dir(tk, dirname, tr):
    """从包根 fd 递归读取。每级都 O_NOFOLLOW；fstat 与读取用同一 fd，打开后被换路径也不会读到新文件。"""
    errors, files, dirs = [], {}, set()
    wfpath = sibling("wfpath")
    raw = str(dirname or "")
    if "\0" in raw:
        err(errors, tr, "--dir", "E_PACK_DIR", "NUL"); return PackDir(errors=errors)
    path = wfpath._absolute(raw, tk.ROOT)
    missing = "missing"
    try:
        fb = wfpath._Forbid(tk.ROOT, tk.CFG or {})
        rootfd, shown = wfpath._open_secure(path, True, missing, fb)
    except Exception as e:
        err(errors, tr, "--dir", "E_PACK_DIR", type(e).__name__); return PackDir(errors=errors)
    count = [0]

    def scan(dfd, rel, active):
        try: names = sorted(os.listdir(dfd))
        except OSError as e:
            err(errors, tr, rel or ".", "E_PACK_LAYOUT", e.strerror or type(e).__name__); return
        for name in names:
            if name in (".", "..") or "/" in name or "\0" in name: continue
            relname = rel + "/" + name if rel else name
            flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | os.O_NOFOLLOW | os.O_NONBLOCK
            try: fd = os.open(name, flags, dir_fd=dfd)
            except OSError as e:
                if e.errno == errno.ELOOP: err(errors, tr, relname, "E_PACK_LAYOUT", "link")
                else: err(errors, tr, relname, "E_PACK_LAYOUT", e.strerror or type(e).__name__)
                continue
            try:
                try: st = os.fstat(fd)
                except OSError as e:
                    err(errors, tr, relname, "E_PACK_LAYOUT", e.strerror or type(e).__name__); continue
                if stat.S_ISDIR(st.st_mode):
                    inode = (st.st_dev, st.st_ino)
                    dirs.add(relname)
                    if inode in active: err(errors, tr, relname, "E_PACK_LAYOUT", "directory cycle")
                    else: scan(fd, relname, active | {inode})
                    continue
                count[0] += 1
                if count[0] > MAX_FILES * 5:   # 明显超限后不再把内存花在攻击目录上；包已经必然无效
                    continue
                if not stat.S_ISREG(st.st_mode):
                    err(errors, tr, relname, "E_PACK_LAYOUT", "special file"); continue
                if st.st_nlink != 1: err(errors, tr, relname, "E_PACK_LAYOUT", "hard link")
                if st.st_size > MAX_FILE: err(errors, tr, relname, "E_PACK_LAYOUT", "too large")
                data = b""
                if st.st_size <= MAX_FILE:
                    if READ_HOOK: READ_HOOK("before_read", relname)
                    try: data = _read_fd(fd, MAX_FILE)
                    except OSError as e:
                        err(errors, tr, relname, "E_PACK_LAYOUT", e.strerror or type(e).__name__); data = None
                    if READ_HOOK: READ_HOOK("after_read", relname)
                    if data is not None and len(data) != st.st_size: err(errors, tr, relname, "E_PACK_LAYOUT", "short read")
                files[relname] = {"data": data if data is not None else b"", "size": st.st_size, "ok": data is not None and not (st.st_size > MAX_FILE or st.st_nlink != 1)}
            finally:
                os.close(fd)

    try: scan(rootfd, "", {(os.fstat(rootfd).st_dev, os.fstat(rootfd).st_ino)})
    finally: os.close(rootfd)
    if count[0] > MAX_FILES: err(errors, tr, ".", "E_PACK_LAYOUT", "file count")
    return PackDir(files=files, dirs=dirs, errors=errors, root=shown)


def _file_text(pack, rel):
    x = pack.files.get(rel)
    if not x or not x.get("ok"): return None
    try:
        text = x["data"].decode("utf-8")
    except UnicodeDecodeError: return None
    return text if "\0" not in text else None


def _check_file_ref(errors, tr, pack, v, path, text_required=True):
    ok = True
    for langkey, raw in _fileref_items(v):
        ep = _path(path, langkey) if langkey else path
        rel = _posix_rel(raw)
        if not rel:
            err(errors, tr, ep, "E_FILE", raw); ok = False; continue
        if rel not in pack.files or rel in pack.dirs:
            err(errors, tr, ep, "E_FILE", raw); ok = False; continue
        if text_required and _file_text(pack, rel) is None:
            err(errors, tr, ep, "E_FILE", raw); ok = False
    return ok


def _agent_ok(tk, name):
    return bool(name in getattr(tk.agents, "ALIAS", {}))


def _has_var(v): return isinstance(v, str) and bool(scan_vars(v))


def _defer(v, resolved=False):
    """含占位符的最终形态按 P-190 留到替换后查。"""
    return isinstance(v, str) and not resolved and bool(scan_vars(v))


def _agent_name(errors, tr, tk, v, path, resolved=False):
    if not isinstance(v, str) or not v: err(errors, tr, path, "E_TYPE", "string"); return False
    if _has_var(v) and not resolved: return True
    if not _agent_ok(tk, v): err(errors, tr, path, "E_AGENT", v); return False
    return True


def _policy_shape(errors, tr, tk, v, path, note_allowed=True, resolved=False):
    if not isinstance(v, dict): err(errors, tr, path, "E_TYPE", "object"); return False
    allowed = {"prefer", "fallback", "model", "effort"} | ({"note"} if note_allowed else set())
    _unknown(errors, tr, v, allowed, path)
    prefer, okreq = _req(errors, tr, v, "prefer", path)
    if okreq: _agent_name(errors, tr, tk, prefer, _path(path, "prefer"), resolved)
    fb = v.get("fallback", [])
    if _arr(errors, tr, fb, _path(path, "fallback")):
        for i, x in enumerate(fb): _agent_name(errors, tr, tk, x, f"{path}.fallback[{i}]", resolved)
    model = v.get("model", {})
    if not isinstance(model, dict): err(errors, tr, _path(path, "model"), "E_TYPE", "object")
    else:
        for k, x in model.items():
            if not _agent_ok(tk, k): err(errors, tr, _path(path, "model"), "E_AGENT", k)
            if not isinstance(x, str): err(errors, tr, _path(path, "model"), "E_TYPE", "string")
    effort = v.get("effort")
    if effort is not None:
        if isinstance(effort, str):
            if effort not in EFFORTS: err(errors, tr, _path(path, "effort"), "E_VALUE", effort)
        elif isinstance(effort, dict):
            for k, x in effort.items():
                if not _agent_ok(tk, k): err(errors, tr, _path(path, "effort"), "E_AGENT", k)
                if x not in EFFORTS: err(errors, tr, _path(path, "effort"), "E_VALUE", x)
        else: err(errors, tr, _path(path, "effort"), "E_TYPE", "string/object")
    if note_allowed and "note" in v: _ltext(errors, tr, v.get("note"), _path(path, "note"))
    return True


def _policy_run(errors, tr, v, path):
    if not isinstance(v, dict): err(errors, tr, path, "E_TYPE", "object"); return False
    _unknown(errors, tr, v, {"budget_usd", "dedupe", "quiet"}, path)
    if "budget_usd" in v:
        if not _is_num(v["budget_usd"]): err(errors, tr, _path(path, "budget_usd"), "E_TYPE", "number")
        elif not 0 < v["budget_usd"] <= 1000: err(errors, tr, _path(path, "budget_usd"), "E_VALUE", v["budget_usd"])
    if "dedupe" in v:
        d = v["dedupe"]
        vals = [d] if isinstance(d, str) else d if isinstance(d, list) else None
        dp = _path(path, "dedupe")
        if vals is None: err(errors, tr, dp, "E_TYPE", "string/array")
        elif not vals: err(errors, tr, dp, "E_VALUE", d)
        else:
            seen = set()
            for i, x in enumerate(vals):
                ep = dp if isinstance(d, str) else f"{dp}[{i}]"
                if not isinstance(x, str): err(errors, tr, ep, "E_TYPE", "string")
                elif x not in DEDUPE: err(errors, tr, ep, "E_VALUE", x)
                elif x in seen: err(errors, tr, ep, "E_DUP", x)
                else: seen.add(x)
    if "quiet" in v:
        q = v["quiet"]
        if not isinstance(q, dict): err(errors, tr, _path(path, "quiet"), "E_TYPE", "object")
        else:
            _unknown(errors, tr, q, {"if_exactly", "then"}, _path(path, "quiet"))
            if not isinstance(q.get("if_exactly"), str): err(errors, tr, _path(path, "quiet.if_exactly"), "E_TYPE", "string")
            if q.get("then") != "record_only": err(errors, tr, _path(path, "quiet.then"), "E_VALUE", q.get("then"))
    return True


def validate_manifest(tk, pack, m, tr, resolved=False):
    """清单形状、取值、交叉引用和文件引用。resolved=False 时含变量的最终形态留到 plan 替换后再查。"""
    errors, L = [], lits(tk)
    if not isinstance(m, dict):
        err(errors, tr, "pack.json", "E_PACK_JSON", "not object"); return errors, {}
    _unsupported_scan(errors, tr, m)
    top = {"schema", "id", "version", "source", "i18n", "requires", "setup_questions", "vars", "agent_policy", "members", "triggers", "webhook_sources", "skills", "project", "prompts", "actions", "files", "policy", "healthcheck", "uninstall"}
    _unknown(errors, tr, m, top, "")
    schema, ok = _req(errors, tr, m, "schema", "")
    if ok and schema != "yonty.pack/v1": err(errors, tr, "schema", "E_SCHEMA", schema)
    pid, ok = _req(errors, tr, m, "id", "")
    if ok: _str(errors, tr, pid, "id", 1, 40, ID_RE)
    ver, ok = _req(errors, tr, m, "version", "")
    if ok and not (isinstance(ver, str) and SEMVER_RE.fullmatch(ver)): err(errors, tr, "version", "E_VALUE", ver)
    source, ok = _req(errors, tr, m, "source", "")
    if ok:
        if not isinstance(source, dict): err(errors, tr, "source", "E_TYPE", "object")
        else:
            _unknown(errors, tr, source, {"type", "publisher", "uri"}, "source")
            typ, o1 = _req(errors, tr, source, "type", "source")
            if o1 and typ not in SOURCE_TYPES: err(errors, tr, "source.type", "E_VALUE", typ)
            pub, o2 = _req(errors, tr, source, "publisher", "source")
            if o2: _str(errors, tr, pub, "source.publisher", 1, 80)
            if "uri" in source: _str(errors, tr, source.get("uri"), "source.uri", 0, 500)
    i18n, ok = _req(errors, tr, m, "i18n", "")
    if ok:
        if not isinstance(i18n, dict): err(errors, tr, "i18n", "E_TYPE", "object")
        else:
            for lang in i18n:
                if lang not in LANGS: err(errors, tr, _path("i18n", lang), "E_LOCALE", lang)
            if "zh-CN" not in i18n: err(errors, tr, "i18n.zh-CN", "E_LOCALE", "zh-CN")
            for lang, row in i18n.items():
                if lang not in LANGS: continue
                lp = _path("i18n", lang)
                if not isinstance(row, dict): err(errors, tr, lp, "E_TYPE", "object"); continue
                _unknown(errors, tr, row, {"name", "summary", "audience"}, lp)
                for k, cap in (("name", 80), ("summary", 300), ("audience", 200)):
                    v, has = _req(errors, tr, row, k, lp)
                    if has: _str(errors, tr, v, _path(lp, k), 1, cap)
    req = m.get("requires", {})
    if not isinstance(req, dict): err(errors, tr, "requires", "E_TYPE", "object"); req = {}
    else:
        _unknown(errors, tr, req, {"min_bot", "features"}, "requires")
        if "min_bot" in req and not (isinstance(req["min_bot"], str) and SEMVER_RE.fullmatch(req["min_bot"])): err(errors, tr, "requires.min_bot", "E_VALUE", req["min_bot"])
        fs = req.get("features", [])
        if _arr(errors, tr, fs, "requires.features", unique=True):
            for i, x in enumerate(fs):
                if x not in FEATURES: err(errors, tr, f"requires.features[{i}]", "E_FEATURE", x)
    vars_ = m.get("vars", {})
    if not isinstance(vars_, dict): err(errors, tr, "vars", "E_TYPE", "object"); vars_ = {}
    else:
        for k, v in vars_.items():
            if not KEY_UNDERSCORE_RE.fullmatch(k): err(errors, tr, _path("vars", k), "E_VALUE", k)
            if not isinstance(v, str): err(errors, tr, _path("vars", k), "E_TYPE", "string")
            elif len(v) > 500: err(errors, tr, _path("vars", k), "E_VALUE", len(v))
    questions = m.get("setup_questions", [])
    if not isinstance(questions, list): err(errors, tr, "setup_questions", "E_TYPE", "array"); questions = []
    qkeys, secret_q, cond_keys = [], {}, set(vars_)
    whkeys = [x.get("key") for x in m.get("webhook_sources", []) if isinstance(x, dict)] if isinstance(m.get("webhook_sources", []), list) else []
    for i, q in enumerate(questions):
        p = f"setup_questions[{i}]"
        if not isinstance(q, dict): err(errors, tr, p, "E_TYPE", "object"); continue
        _unknown(errors, tr, q, {"key", "type", "question", "options", "default", "required", "target", "when"}, p)
        key, has = _req(errors, tr, q, "key", p)
        if has:
            if not isinstance(key, str) or not KEY_UNDERSCORE_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
            elif key in qkeys: err(errors, tr, _path(p, "key"), "E_DUP", key)
            else: qkeys.append(key); cond_keys.add(key)
        typ, has = _req(errors, tr, q, "type", p)
        if has and typ not in QUESTION_TYPES: err(errors, tr, _path(p, "type"), "E_VALUE", typ)
        qq, has = _req(errors, tr, q, "question", p)
        if has: _ltext(errors, tr, qq, _path(p, "question"))
        opts = q.get("options")
        if typ == "choice":
            if opts is None: err(errors, tr, _path(p, "options"), "E_MISSING_FIELD", "options")
            elif not isinstance(opts, list) or not 1 <= len(opts) <= 20: err(errors, tr, _path(p, "options"), "E_VALUE", "options")
            else:
                seen = set()
                for j, o in enumerate(opts):
                    op = f"{p}.options[{j}]"
                    if not isinstance(o, dict): err(errors, tr, op, "E_TYPE", "object"); continue
                    _unknown(errors, tr, o, {"value", "label"}, op)
                    val, hv = _req(errors, tr, o, "value", op)
                    lab, hl = _req(errors, tr, o, "label", op)
                    if hv:
                        if not isinstance(val, str) or not val: err(errors, tr, _path(op, "value"), "E_VALUE", val)
                        elif val in seen: err(errors, tr, _path(op, "value"), "E_DUP", val)
                        else: seen.add(val)
                    if hl: _ltext(errors, tr, lab, _path(op, "label"))
        elif "options" in q: err(errors, tr, _path(p, "options"), "E_VALUE", "options")
        if "required" in q and not isinstance(q["required"], bool): err(errors, tr, _path(p, "required"), "E_TYPE", "boolean")
        if "default" in q:
            d, bad = q["default"], False
            if typ == "boolean": bad = not isinstance(d, bool)
            elif typ in QUESTION_TYPES: bad = not isinstance(d, str)
            else: bad = True
            if bad: err(errors, tr, _path(p, "default"), "E_TYPE", typ)
            elif typ == "choice" and isinstance(opts, list) and d not in [o.get("value") for o in opts if isinstance(o, dict)]: err(errors, tr, _path(p, "default"), "E_VALUE", d)
            elif typ == "agent" and not _agent_ok(tk, d): err(errors, tr, _path(p, "default"), "E_AGENT", d)
            elif typ == "secret_file" and not os.path.isabs(d): err(errors, tr, _path(p, "default"), "E_ANSWER_TYPE", d)
        target = q.get("target", key)
        if not isinstance(target, str) or not target: err(errors, tr, _path(p, "target"), "E_TYPE", "string")
        elif target != key and target != "project.repo" and not target.startswith("secret_file."):
            err(errors, tr, _path(p, "target"), "E_VALUE", target)
        if isinstance(target, str) and target.startswith("secret_file.") and typ != "secret_file":
            err(errors, tr, _path(p, "target"), "E_VALUE", target)
        if typ == "secret_file":
            secret_q[key] = target
            if "target" not in q:
                err(errors, tr, _path(p, "target"), "E_MISSING_FIELD", "target")
            elif isinstance(target, str) and not target.startswith("secret_file."):
                err(errors, tr, _path(p, "target"), "E_VALUE", target)
            elif isinstance(target, str) and target.split(".", 1)[1] not in whkeys:
                err(errors, tr, _path(p, "target"), "E_REF", target)
        if "when" in q and not isinstance(q["when"], str): err(errors, tr, _path(p, "when"), "E_TYPE", "string")
    cond_keys |= set(qkeys)
    for i, q in enumerate(questions):
        if isinstance(q, dict) and "when" in q and isinstance(q["when"], str): validate_cond(errors, tr, q["when"], f"setup_questions[{i}].when", cond_keys)

    ap = m.get("agent_policy", {})
    if not isinstance(ap, dict): err(errors, tr, "agent_policy", "E_TYPE", "object"); ap = {}
    else:
        for use, pol in ap.items():
            p = _path("agent_policy", use)
            if not KEY_UNDERSCORE_RE.fullmatch(use): err(errors, tr, p, "E_VALUE", use)
            _policy_shape(errors, tr, tk, pol, p, True, resolved)

    members = m.get("members", [])
    if not isinstance(members, list): err(errors, tr, "members", "E_TYPE", "array"); members = []
    mkeys, member_refs = [], []
    for i, mm in enumerate(members):
        p = f"members[{i}]"
        if not isinstance(mm, dict): err(errors, tr, p, "E_TYPE", "object"); continue
        allowed = {"key", "name", "template", "repo", "line", "kind", "goal", "intro", "objective", "persona_file", "title", "session", "token", "agent", "permissions", "never", "parent", "enabled_when"}
        _unknown(errors, tr, mm, allowed, p)
        key, has = _req(errors, tr, mm, "key", p)
        if has:
            if not isinstance(key, str) or not KEY_DASH_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
            elif key in mkeys: err(errors, tr, _path(p, "key"), "E_DUP", key)
            else: mkeys.append(key)
        name, has = _req(errors, tr, mm, "name", p)
        if has and isinstance(name, str) and (resolved or not _has_var(name)) and not 1 <= len(name) <= 20: err(errors, tr, _path(p, "name"), "E_VALUE", len(name))
        elif has and not isinstance(name, str): err(errors, tr, _path(p, "name"), "E_TYPE", "string")
        if "template" in mm and not _defer(mm["template"], resolved) and mm["template"] not in (L.explore, L.execute, L.review, L.research): err(errors, tr, _path(p, "template"), "E_VALUE", mm["template"])
        repo, has = _req(errors, tr, mm, "repo", p)
        if has:
            if not isinstance(repo, str): err(errors, tr, _path(p, "repo"), "E_TYPE", "string")
            elif (resolved or not _has_var(repo)) and not os.path.isabs(repo): err(errors, tr, _path(p, "repo"), "E_VALUE", repo)
        if "line" in mm: _str_len_maybe(errors, tr, mm.get("line"), _path(p, "line"), 1, 40, resolved=resolved)
        if "kind" in mm and not _defer(mm["kind"], resolved) and mm["kind"] not in (L.version, L.permanent): err(errors, tr, _path(p, "kind"), "E_VALUE", mm["kind"])
        if "goal" in mm: _str_len_maybe(errors, tr, mm.get("goal"), _path(p, "goal"), 1, 200, resolved=resolved)
        intro, has = _req(errors, tr, mm, "intro", p)
        if has: _ltext(errors, tr, intro, _path(p, "intro"))
        obj, has = _req(errors, tr, mm, "objective", p)
        if has: _ltext(errors, tr, obj, _path(p, "objective"))
        if "persona_file" in mm:
            if _fileref(errors, tr, mm.get("persona_file"), _path(p, "persona_file")) and (resolved or not any(_has_var(x) for x in _fileref_paths(mm.get("persona_file")))):
                _check_file_ref(errors, tr, pack, mm.get("persona_file"), _path(p, "persona_file"))
        if "title" in mm: _str_len_maybe(errors, tr, mm.get("title"), _path(p, "title"), 1, 40, resolved=resolved)
        if "session" in mm and not _defer(mm["session"], resolved) and mm["session"] not in (L.cont, L.new): err(errors, tr, _path(p, "session"), "E_VALUE", mm["session"])
        tok = mm.get("token")
        if tok is not None:
            if not isinstance(tok, dict): err(errors, tr, _path(p, "token"), "E_TYPE", "object")
            else:
                _unknown(errors, tr, tok, {"warm_min", "max_ctx", "cold_ctx", "compact_window", "cache_ttl", "warm_compact"}, _path(p, "token"))
                for k in ("warm_min", "max_ctx", "cold_ctx", "compact_window"):
                    if k in tok and not _is_int(tok[k]): err(errors, tr, _path(_path(p, "token"), k), "E_TYPE", "integer")
                if "cache_ttl" in tok and not isinstance(tok["cache_ttl"], str): err(errors, tr, _path(_path(p, "token"), "cache_ttl"), "E_TYPE", "string")
                if "warm_compact" in tok and not isinstance(tok["warm_compact"], bool): err(errors, tr, _path(_path(p, "token"), "warm_compact"), "E_TYPE", "boolean")
        if "agent" in mm: _policy_shape(errors, tr, tk, mm["agent"], _path(p, "agent"), False, resolved)
        perm = mm.get("permissions")
        if perm is not None:
            pp = _path(p, "permissions")
            if not isinstance(perm, dict): err(errors, tr, pp, "E_TYPE", "object")
            else:
                _unknown(errors, tr, perm, {"tools", "read", "mcp", "devices", "actions", "to", "why"}, pp)
                for k in ("tools", "read", "mcp", "devices", "actions"):
                    if k in perm and _arr(errors, tr, perm[k], _path(pp, k), unique=(k == "tools")) and k == "read":
                        for j, x in enumerate(perm[k]):
                            if isinstance(x, str) and (resolved or not _has_var(x)) and not os.path.isabs(x): err(errors, tr, f"{pp}.read[{j}]", "E_VALUE", x)
                if "to" in perm and not isinstance(perm["to"], str): err(errors, tr, _path(pp, "to"), "E_TYPE", "string")
                needs = any(perm.get(k) for k in ("read", "mcp", "devices", "actions"))
                if needs and "why" not in perm: err(errors, tr, _path(pp, "why"), "E_MISSING_FIELD", "why")
                if "why" in perm: _ltext(errors, tr, perm.get("why"), _path(pp, "why"))
        nev = mm.get("never", [])
        if _arr(errors, tr, nev, _path(p, "never"), maxlen=20):
            for j, x in enumerate(nev):
                if not 1 <= len(x) <= 200: err(errors, tr, f"{p}.never[{j}]", "E_VALUE", len(x))
        if "parent" in mm: member_refs.append((mm, _path(p, "parent")))
        if "enabled_when" in mm: validate_cond(errors, tr, mm["enabled_when"], _path(p, "enabled_when"), cond_keys)

    for mm, pp in member_refs:
        par = mm.get("parent")
        if not _defer(par, resolved) and par != lit(tk, "owner") and par not in mkeys: err(errors, tr, pp, "E_REF", par)
    bykey = {x.get("key"): x for x in members if isinstance(x, dict)}
    def cycle(key, seen):
        cur = key
        while cur in bykey:
            if cur in seen: return True
            seen.add(cur); cur = bykey[cur].get("parent")
        return False
    for i, x in enumerate(members):
        if isinstance(x, dict) and not _defer(x.get("parent"), resolved) and x.get("parent") in bykey and cycle(x.get("key"), set()): err(errors, tr, f"members[{i}].parent", "E_REF", x.get("parent"))

    triggers = m.get("triggers", [])
    if not isinstance(triggers, list): err(errors, tr, "triggers", "E_TYPE", "array"); triggers = []
    tkeys = []
    sched = sibling("scheduler")
    for i, tg in enumerate(triggers):
        p = f"triggers[{i}]"
        if not isinstance(tg, dict): err(errors, tr, p, "E_TYPE", "object"); continue
        allowed = {"key", "member", "type", "when", "source", "match", "name", "title", "brief_file", "session", "to", "verify", "probe", "probe_every", "policy", "enabled_when"}
        _unknown(errors, tr, tg, allowed, p)
        key, has = _req(errors, tr, tg, "key", p)
        if has:
            if not isinstance(key, str) or not KEY_DASH_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
            elif key in tkeys: err(errors, tr, _path(p, "key"), "E_DUP", key)
            else: tkeys.append(key)
            if isinstance(pid, str) and isinstance(key, str) and len("pack:" + pid + ":" + key) > 64: err(errors, tr, _path(p, "key"), "E_KEY_LEN", key)
        mem, has = _req(errors, tr, tg, "member", p)
        if has and not _defer(mem, resolved) and mem not in mkeys: err(errors, tr, _path(p, "member"), "E_REF", mem)
        typ, has = _req(errors, tr, tg, "type", p)
        if has:
            if typ == "event": err(errors, tr, _path(p, "type"), "E_UNSUPPORTED", typ)
            elif typ not in ("schedule", "webhook"): err(errors, tr, _path(p, "type"), "E_VALUE", typ)
        if typ == "schedule":
            w, hasw = _req(errors, tr, tg, "when", p)
            if hasw and isinstance(w, str) and (resolved or not _has_var(w)) and not sched.parse_when(w, tk.CFG): err(errors, tr, _path(p, "when"), "E_VALUE", w)
            nm, hasn = _req(errors, tr, tg, "name", p)
            if hasn: _str_len_maybe(errors, tr, nm, _path(p, "name"), 1, 80, resolved=resolved)
            bf, hasb = _req(errors, tr, tg, "brief_file", p)
            if hasb and _fileref(errors, tr, bf, _path(p, "brief_file")) and (resolved or not any(_has_var(x) for x in _fileref_paths(bf))): _check_file_ref(errors, tr, pack, bf, _path(p, "brief_file"))
        if typ == "webhook":
            src, hass = _req(errors, tr, tg, "source", p)
            if hass and not _defer(src, resolved) and src not in whkeys: err(errors, tr, _path(p, "source"), "E_REF", src)
        if "match" in tg and typ != "webhook": err(errors, tr, _path(p, "match"), "E_VALUE", "match")
        if "match" in tg and not isinstance(tg.get("match"), str): err(errors, tr, _path(p, "match"), "E_TYPE", "string")
        if "title" in tg: _str_len_maybe(errors, tr, tg.get("title"), _path(p, "title"), 1, 80, resolved=resolved)
        if "brief_file" in tg and typ != "schedule":
            if _fileref(errors, tr, tg.get("brief_file"), _path(p, "brief_file")): _check_file_ref(errors, tr, pack, tg.get("brief_file"), _path(p, "brief_file"))
        if "session" in tg and not _defer(tg["session"], resolved) and tg["session"] not in (lit(tk, "continue"), lit(tk, "new")): err(errors, tr, _path(p, "session"), "E_VALUE", tg["session"])
        for k in ("to", "verify", "probe", "probe_every"):
            if k in tg and not isinstance(tg[k], str): err(errors, tr, _path(p, k), "E_TYPE", "string")
        if "policy" in tg: _policy_run(errors, tr, tg["policy"], _path(p, "policy"))
        if "enabled_when" in tg: validate_cond(errors, tr, tg["enabled_when"], _path(p, "enabled_when"), cond_keys)

    whs = m.get("webhook_sources", [])
    if not isinstance(whs, list): err(errors, tr, "webhook_sources", "E_TYPE", "array")
    else:
        seen = []
        for i, w in enumerate(whs):
            p = f"webhook_sources[{i}]"
            if not isinstance(w, dict): err(errors, tr, p, "E_TYPE", "object"); continue
            _unknown(errors, tr, w, {"key", "name", "kind", "rate", "why", "enabled_when"}, p)
            key, has = _req(errors, tr, w, "key", p)
            if has:
                if not isinstance(key, str) or not KEY_DASH_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
                elif key in seen: err(errors, tr, _path(p, "key"), "E_DUP", key)
                else: seen.append(key)
            if "name" in w: _str_len_maybe(errors, tr, w.get("name"), _path(p, "name"), 1, 40, re.compile(r"^[a-z0-9-]{1,40}$"), resolved=resolved)
            if "kind" in w and w["kind"] not in HOOK_KINDS: err(errors, tr, _path(p, "kind"), "E_VALUE", w["kind"])
            if "rate" in w:
                if not _is_num(w["rate"]): err(errors, tr, _path(p, "rate"), "E_TYPE", "number")
                elif not 1 <= w["rate"] <= 600: err(errors, tr, _path(p, "rate"), "E_VALUE", w["rate"])
            why, has = _req(errors, tr, w, "why", p)
            if has: _ltext(errors, tr, why, _path(p, "why"))
            if "enabled_when" in w: validate_cond(errors, tr, w["enabled_when"], _path(p, "enabled_when"), cond_keys)

    sks = m.get("skills", [])
    skillnames = []
    if not isinstance(sks, list): err(errors, tr, "skills", "E_TYPE", "array")
    else:
        for i, s in enumerate(sks):
            p = f"skills[{i}]"
            if not isinstance(s, dict): err(errors, tr, p, "E_TYPE", "object"); continue
            _unknown(errors, tr, s, {"name", "source", "mount", "enabled_when"}, p)
            nm, has = _req(errors, tr, s, "name", p)
            if has:
                if not isinstance(nm, str) or not SKILL_RE.fullmatch(nm): err(errors, tr, _path(p, "name"), "E_VALUE", nm)
                elif nm in skillnames: err(errors, tr, _path(p, "name"), "E_DUP", nm)
                else: skillnames.append(nm)
            if "source" in s:
                rel = _posix_rel(s.get("source"))
                if not rel: err(errors, tr, _path(p, "source"), "E_FILE", s.get("source"))
                elif resolved or not _has_var(rel):
                    if rel not in pack.dirs: err(errors, tr, _path(p, "source"), "E_FILE", s.get("source"))
                    elif rel + "/SKILL.md" not in pack.files or _file_text(pack, rel + "/SKILL.md") is None: err(errors, tr, _path(p, "source"), "E_FILE", rel + "/SKILL.md")
            if "mount" in s and not isinstance(s["mount"], bool): err(errors, tr, _path(p, "mount"), "E_TYPE", "boolean")
            if "enabled_when" in s: validate_cond(errors, tr, s["enabled_when"], _path(p, "enabled_when"), cond_keys)

    proj = m.get("project")
    if proj is not None:
        if not isinstance(proj, dict): err(errors, tr, "project", "E_TYPE", "object"); proj = {}
        else:
            _unknown(errors, tr, proj, {"repo", "lead", "workflow", "accept_agent"}, "project")
            repo, has = _req(errors, tr, proj, "repo", "project")
            if has:
                if not isinstance(repo, str): err(errors, tr, "project.repo", "E_TYPE", "string")
                elif (resolved or not _has_var(repo)) and not os.path.isabs(repo): err(errors, tr, "project.repo", "E_VALUE", repo)
            if "lead" in proj and not _defer(proj["lead"], resolved) and proj["lead"] not in mkeys: err(errors, tr, "project.lead", "E_REF", proj["lead"])
            if "workflow" in proj:
                wf = proj["workflow"]
                if not isinstance(wf, str): err(errors, tr, "project.workflow", "E_TYPE", "string")
                elif resolved or not _has_var(wf):
                    if wf.startswith("skillhub:") and wf.split(":", 1)[1] not in skillnames: err(errors, tr, "project.workflow", "E_REF", wf)
                    elif wf not in (lit(tk, "builtin"), lit(tk, "none"), lit(tk, "default")) and not wf.startswith("skillhub:") and not os.path.isabs(wf): err(errors, tr, "project.workflow", "E_VALUE", wf)
            if "accept_agent" in proj: _agent_name(errors, tr, tk, proj["accept_agent"], "project.accept_agent", resolved)

    prs = m.get("prompts", [])
    pkeys = []
    if not isinstance(prs, list): err(errors, tr, "prompts", "E_TYPE", "array")
    else:
        for i, pr in enumerate(prs):
            p = f"prompts[{i}]"
            if not isinstance(pr, dict): err(errors, tr, p, "E_TYPE", "object"); continue
            _unknown(errors, tr, pr, {"key", "target", "file", "enabled_when"}, p)
            key, has = _req(errors, tr, pr, "key", p)
            if has:
                if not isinstance(key, str) or not KEY_DASH_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
                elif key in pkeys: err(errors, tr, _path(p, "key"), "E_DUP", key)
                else: pkeys.append(key)
            target, has = _req(errors, tr, pr, "target", p)
            if has:
                tp = _path(p, "target")
                if not isinstance(target, dict): err(errors, tr, tp, "E_TYPE", "object")
                else:
                    kind = target.get("kind")
                    if kind not in ("project", "role"): err(errors, tr, _path(tp, "kind"), "E_VALUE", kind)
                    need = "project" if kind == "project" else "name"
                    allowed = {"kind", need}
                    _unknown(errors, tr, target, allowed, tp)
                    val, hv = _req(errors, tr, target, need, tp)
                    if hv and not isinstance(val, str): err(errors, tr, _path(tp, need), "E_TYPE", "string")
            fl, has = _req(errors, tr, pr, "file", p)
            if has and _fileref(errors, tr, fl, _path(p, "file")) and (resolved or not any(_has_var(x) for x in _fileref_paths(fl))): _check_file_ref(errors, tr, pack, fl, _path(p, "file"))
            if "enabled_when" in pr: validate_cond(errors, tr, pr["enabled_when"], _path(p, "enabled_when"), cond_keys)

    acts = m.get("actions", [])
    akeys, anames = [], []
    if not isinstance(acts, list): err(errors, tr, "actions", "E_TYPE", "array")
    else:
        for i, a in enumerate(acts):
            p = f"actions[{i}]"
            if not isinstance(a, dict): err(errors, tr, p, "E_TYPE", "object"); continue
            _unknown(errors, tr, a, {"key", "name", "file", "enabled_when"}, p)
            key, has = _req(errors, tr, a, "key", p)
            if has:
                if not isinstance(key, str) or not KEY_DASH_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
                elif key in akeys: err(errors, tr, _path(p, "key"), "E_DUP", key)
                else: akeys.append(key)
            nm, has = _req(errors, tr, a, "name", p)
            if has:
                if not isinstance(nm, str) or not ACTION_NAME_RE.fullmatch(nm) or nm.startswith("_"): err(errors, tr, _path(p, "name"), "E_VALUE", nm)
                elif nm in anames: err(errors, tr, _path(p, "name"), "E_DUP", nm)
                else: anames.append(nm)
            fl, has = _req(errors, tr, a, "file", p)
            if has:
                if not isinstance(fl, str) or not _posix_rel(fl): err(errors, tr, _path(p, "file"), "E_FILE", fl)
                elif resolved or not _has_var(fl):
                    rel = _posix_rel(fl)
                    x = pack.files.get(rel)
                    if not x or not x.get("ok") or x["size"] > MAX_ACTION_SPEC: err(errors, tr, _path(p, "file"), "E_FILE", fl)
                    else:
                        try:
                            spec = strict_json(x["data"])
                            bad = tk._mod("actions").check_spec(spec) if hasattr(tk, "_mod") else sibling("actions").check_spec(spec)
                            if bad: err(errors, tr, _path(p, "file"), "E_VALUE", ";".join(bad))
                        except (ValueError, UnicodeDecodeError, RecursionError): err(errors, tr, _path(p, "file"), "E_FILE", fl)
            if "enabled_when" in a: validate_cond(errors, tr, a["enabled_when"], _path(a, "enabled_when") if False else _path(p, "enabled_when"), cond_keys)

    fs = m.get("files", [])
    fkeys = []
    if not isinstance(fs, list): err(errors, tr, "files", "E_TYPE", "array")
    else:
        for i, f in enumerate(fs):
            p = f"files[{i}]"
            if not isinstance(f, dict): err(errors, tr, p, "E_TYPE", "object"); continue
            _unknown(errors, tr, f, {"key", "path", "content_file", "if_missing", "enabled_when"}, p)
            key, has = _req(errors, tr, f, "key", p)
            if has:
                if not isinstance(key, str) or not KEY_DASH_RE.fullmatch(key): err(errors, tr, _path(p, "key"), "E_VALUE", key)
                elif key in fkeys: err(errors, tr, _path(p, "key"), "E_DUP", key)
                else: fkeys.append(key)
            pp, has = _req(errors, tr, f, "path", p)
            if has:
                if not isinstance(pp, str) or not _posix_rel(pp): err(errors, tr, _path(p, "path"), "E_VALUE", pp)
            cf, has = _req(errors, tr, f, "content_file", p)
            if has:
                if not isinstance(cf, str) or not _posix_rel(cf): err(errors, tr, _path(p, "content_file"), "E_FILE", cf)
                elif resolved or not _has_var(cf):
                    if cf not in pack.files or _file_text(pack, cf) is None: err(errors, tr, _path(p, "content_file"), "E_FILE", cf)
            if "if_missing" in f and not isinstance(f["if_missing"], bool): err(errors, tr, _path(p, "if_missing"), "E_TYPE", "boolean")
            if "enabled_when" in f: validate_cond(errors, tr, f["enabled_when"], _path(p, "enabled_when"), cond_keys)

    if "policy" in m: _policy_run(errors, tr, m["policy"], "policy")

    hc = m.get("healthcheck", [])
    if not isinstance(hc, list): err(errors, tr, "healthcheck", "E_TYPE", "array")
    else:
        for i, h in enumerate(hc):
            p = f"healthcheck[{i}]"
            if not isinstance(h, dict): err(errors, tr, p, "E_TYPE", "object"); continue
            typ = h.get("type")
            shapes = {
                "member": ({"type", "key", "expect", "enabled_when"}, {"status", "agent_connected"}),
                "trigger": ({"type", "key", "expect", "enabled_when"}, {"status"}),
                "project": ({"type", "expect", "enabled_when"}, {"workflow", "lead"}),
                "skill": ({"type", "name", "expect", "enabled_when"}, {"mounted"}),
                "mcp": ({"type", "name", "expect", "enabled_when"}, {"allowed_to_member"}),
                "command": ({"type", "run", "expect", "enabled_when"}, {"exit", "contains"}),
            }
            if not typ: err(errors, tr, _path(p, "type"), "E_MISSING_FIELD", "type"); continue
            if typ not in shapes: err(errors, tr, _path(p, "type"), "E_VALUE", typ); continue
            allowed, ekeys = shapes[typ]
            _unknown(errors, tr, h, allowed, p)
            if "key" in allowed:
                key, has = _req(errors, tr, h, "key", p)
                if has:
                    hay = mkeys if typ == "member" else tkeys
                    if not _defer(key, resolved) and key not in hay: err(errors, tr, _path(p, "key"), "E_REF", key)
            if "name" in allowed:
                nm, has = _req(errors, tr, h, "name", p)
                if has and typ == "skill" and not _defer(nm, resolved) and nm not in skillnames: err(errors, tr, _path(p, "name"), "E_REF", nm)
                if has and not isinstance(nm, str): err(errors, tr, _path(p, "name"), "E_TYPE", "string")
            if typ == "command":
                run, has = _req(errors, tr, h, "run", p)
                if has: _str(errors, tr, run, _path(p, "run"), 1, 500)
            exp, has = _req(errors, tr, h, "expect", p)
            if has:
                ep = _path(p, "expect")
                if not isinstance(exp, dict): err(errors, tr, ep, "E_TYPE", "object")
                else:
                    _unknown(errors, tr, exp, ekeys, ep)
                    if not exp: err(errors, tr, ep, "E_MISSING_FIELD", "expect")
                    for k, v in exp.items():
                        ep2 = _path(ep, k)
                        if k == "status" and typ == "member" and v not in ("active", "retired"): err(errors, tr, ep2, "E_VALUE", v)
                        elif k == "status" and typ == "trigger" and v not in ("active", "stopped"): err(errors, tr, ep2, "E_VALUE", v)
                        elif k in ("agent_connected", "mounted") and not isinstance(v, bool): err(errors, tr, ep2, "E_TYPE", "boolean")
                        elif k == "workflow" and not isinstance(v, str): err(errors, tr, ep2, "E_TYPE", "string")
                        elif k in ("lead", "allowed_to_member") and not _defer(v, resolved) and v not in mkeys: err(errors, tr, ep2, "E_REF", v)
                        elif k == "exit" and not _is_int(v): err(errors, tr, ep2, "E_TYPE", "integer")
                        elif k == "contains" and not isinstance(v, str): err(errors, tr, ep2, "E_TYPE", "string")
            if "enabled_when" in h: validate_cond(errors, tr, h["enabled_when"], _path(p, "enabled_when"), cond_keys)

    un = m.get("uninstall")
    if un is not None:
        if not isinstance(un, dict): err(errors, tr, "uninstall", "E_TYPE", "object")
        else:
            _unknown(errors, tr, un, {"mode", "members", "triggers", "prompts", "files", "project", "keep", "note"}, "uninstall")
            vals = (("mode", {"disable"}), ("members", {"retire", "keep"}), ("triggers", {"stop", "keep"}), ("prompts", {"remove", "keep"}), ("files", {"keep", "remove"}))
            for k, okv in vals:
                if k in un and un[k] not in okv: err(errors, tr, _path("uninstall", k), "E_VALUE", un[k])
            pr = un.get("project")
            if pr is not None:
                if not isinstance(pr, dict): err(errors, tr, "uninstall.project", "E_TYPE", "object")
                else:
                    _unknown(errors, tr, pr, {"clear"}, "uninstall.project")
                    cl = pr.get("clear", [])
                    if not isinstance(cl, list): err(errors, tr, "uninstall.project.clear", "E_TYPE", "array")
                    else:
                        for i, x in enumerate(cl):
                            if not isinstance(x, str): err(errors, tr, f"uninstall.project.clear[{i}]", "E_TYPE", "string")
                            elif x not in {"workflow", "lead", "accept_agent"}: err(errors, tr, f"uninstall.project.clear[{i}]", "E_VALUE", x)
            kp = un.get("keep", [])
            if not isinstance(kp, list): err(errors, tr, "uninstall.keep", "E_TYPE", "array")
            else:
                seen = set()
                for i, x in enumerate(kp):
                    if not isinstance(x, str): err(errors, tr, f"uninstall.keep[{i}]", "E_TYPE", "string")
                    elif x not in {"member_archive", "task_history", "skillhub", "seed_files", "mcp_auth", "webhook_sources"}: err(errors, tr, f"uninstall.keep[{i}]", "E_VALUE", x)
                    elif x in seen: err(errors, tr, f"uninstall.keep[{i}]", "E_DUP", x)
                    else: seen.add(x)
            if "note" in un: _ltext(errors, tr, un["note"], "uninstall.note")

    # 变量来源和清单正文里的占位符。validate 不看答案：问题 key 只要声明过就算有来源。
    project_possible = bool(isinstance(proj, dict) and proj.get("repo")) or any(isinstance(q, dict) and q.get("target") == "project.repo" for q in questions)
    valid = set(vars_) | set(qkeys)
    _scan_var_values(errors, tr, m, "", valid, set(secret_q), not project_possible)

    # 正文文件里的 payload 占位符：本版明确不支持。变量本身的来源也按同一份规则查。
    def scan_content(ref, path, substitute_vars=True):
        for langkey, raw in _fileref_items(ref):
            ep = _path(path, langkey) if langkey else path
            rel = _posix_rel(raw)
            if not rel or (not resolved and _has_var(raw)): continue
            text = _file_text(pack, rel)
            if text is None: continue
            if "{{payload." in text: err(errors, tr, ep, "E_UNSUPPORTED", "payload")
            if substitute_vars:
                for key in scan_vars(text):
                    if key.startswith("payload."): continue
                    if key in secret_q: err(errors, tr, ep, "E_VAR_SECRET", key)
                    elif key == "project" and not project_possible: err(errors, tr, ep, "E_VAR_UNKNOWN", key)
                    elif key not in valid and key != "project": err(errors, tr, ep, "E_VAR_UNKNOWN", key)
    for i, mm in enumerate(members):
        if isinstance(mm, dict) and "persona_file" in mm: scan_content(mm["persona_file"], f"members[{i}].persona_file")
    for i, tg in enumerate(triggers):
        if isinstance(tg, dict) and "brief_file" in tg: scan_content(tg["brief_file"], f"triggers[{i}].brief_file")
    for i, pr in enumerate(prs if isinstance(prs, list) else []):
        if isinstance(pr, dict) and "file" in pr: scan_content(pr["file"], f"prompts[{i}].file")
    for i, f in enumerate(fs if isinstance(fs, list) else []):
        if isinstance(f, dict) and "content_file" in f: scan_content(f["content_file"], f"files[{i}].content_file")
    info = {"questions": questions, "qkeys": qkeys, "secret_q": secret_q, "members": members, "mkeys": mkeys, "triggers": triggers, "tkeys": tkeys,
            "webhooks": whs if isinstance(whs, list) else [], "skills": sks if isinstance(sks, list) else [], "skillnames": skillnames,
            "prompts": prs if isinstance(prs, list) else [], "actions": acts if isinstance(acts, list) else [], "files": fs if isinstance(fs, list) else [],
            "project": proj if isinstance(proj, dict) else {}, "healthcheck": hc if isinstance(hc, list) else [], "vars": vars_}
    return errors, info


def validate_pack(tk, dirname, tr):
    pack = read_pack_dir(tk, dirname, tr)
    errors = list(pack.errors)
    pj = pack.files.get("pack.json")
    if not pj:
        err(errors, tr, "pack.json", "E_PACK_JSON", "missing")
        return result(errors, tr), pack, None
    if pj["size"] > MAX_PACK_JSON: err(errors, tr, "pack.json", "E_PACK_JSON", "too large")
    try: manifest = strict_json(pj["data"])
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        err(errors, tr, "pack.json", "E_PACK_JSON", type(e).__name__)
        return result(errors, tr), pack, None
    if not isinstance(manifest, dict):
        err(errors, tr, "pack.json", "E_PACK_JSON", "not object")
        return result(errors, tr), pack, None
    errs, _info = validate_manifest(tk, pack, manifest, tr, False)
    errors += errs
    if errors: return result(errors, tr), pack, manifest
    return {"ok": True, "id": manifest.get("id"), "version": manifest.get("version")}, pack, manifest


def load_answers(tk, req, tr):
    """答案 JSON：文件优先；不写文件才读标准输入；两者都没有是空对象。"""
    errors = []
    text = ""
    af = str(req.get("answers-file") or "")
    if af:
        try:
            with open(os.path.expanduser(af), "rb") as f: raw = f.read(MAX_PACK_JSON + 1)
            if len(raw) > MAX_PACK_JSON: raise ValueError("answers too large")
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError, ValueError) as e:
            err(errors, tr, "answers", "E_ANSWERS", type(e).__name__); return {}, errors
    else:
        text = str(req.get("text") or "").strip()
    if not text: return {}, errors
    try: obj = strict_json(text)
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        err(errors, tr, "answers", "E_ANSWERS", type(e).__name__); return {}, errors
    if not isinstance(obj, dict):
        err(errors, tr, "answers", "E_ANSWERS", "not object"); return {}, errors
    return obj, errors


def semver_tuple(v): return tuple(int(x) for x in str(v).split("."))


def merge_policy(base, override):
    out = dict(base or {})
    for k, v in (override or {}).items(): out[k] = v
    return out


def _policy_choose(tk, pol, repo, errors, tr, path):
    prefer = pol.get("prefer") or ""
    fallback = list(pol.get("fallback") or [])
    models = dict(pol.get("model") or {})
    eff = pol.get("effort")
    efforts = eff if isinstance(eff, dict) else {x: eff for x in [prefer] + fallback if isinstance(eff, str)}
    names, bad = tk.agents._candidate_names(prefer, fallback)
    if bad:
        err(errors, tr, path, "E_AGENT", bad); return None
    r = tk.agents.resolve_choice(tk, prefer, fallback, repo=repo or None, models=models, efforts=efforts)
    if not r.get("ok"):
        detail = r.get("error") or ";".join(x.get("name", "") for x in r.get("tried") or [])
        err(errors, tr, path, "E_AGENT_UNAVAILABLE", detail); return None
    return {"agent": r.get("agent") or "", "model": r.get("model") or "", "effort": r.get("effort") or "",
            "recommended": r.get("recommended") or "", "fell_back": bool(r.get("fell_back")), "tried": r.get("tried") or [],
            "prefer": prefer, "fallback": fallback}


def plan_pack(tk, dirname, req, tr):
    first, pack, manifest = validate_pack(tk, dirname, tr)
    if not first.get("ok"): return first
    errors, L = [], lits(tk)
    lang = getattr(tk, "LANG", "zh")
    answers_in, aerrs = load_answers(tk, req, tr)
    errors += aerrs
    questions = list(manifest.get("setup_questions") or [])
    qby = {q.get("key"): q for q in questions if isinstance(q, dict)}
    for k in sorted(set(answers_in) - set(qby)):
        err(errors, tr, "answers." + k, "E_ANSWER_UNKNOWN", k)
    # 先按 vars 和已答问题求问题可见性（声明顺序）；不可见问题按无答案。
    values, visible, answer_errors = dict(manifest.get("vars") or {}), {}, []
    raw_answers = {}
    for q in questions:
        key, typ = q.get("key"), q.get("type")
        ans = answers_in.get(key, q.get("default")) if key in answers_in or "default" in q else None
        has_answer = key in answers_in or "default" in q
        if has_answer:
            bad = False
            if typ in ("string", "path", "agent"): bad = not isinstance(ans, str)
            elif typ == "boolean": bad = not isinstance(ans, bool)
            elif typ == "choice": bad = ans not in [o.get("value") for o in q.get("options") or [] if isinstance(o, dict)]
            elif typ == "secret_file": bad = not isinstance(ans, str) or not os.path.isabs(ans)
            if typ == "agent" and not bad and not _agent_ok(tk, ans): bad = True
            if bad: err(errors, tr, "answers." + key, "E_ANSWER_TYPE", key)
            else: raw_answers[key] = ans
        cond = q.get("when")
        vis = eval_cond(cond, values) if cond else True
        visible[key] = vis
        if vis and key in raw_answers: values[key] = raw_answers[key]
    # 再求各对象条件。密钥答案只在运行时按 key 取，不进 values。
    cond_values = dict(values)
    repl_values = {k: v for k, v in values.items() if qby.get(k, {}).get("type") != "secret_file"}
    for q in questions:
        if not visible.get(q.get("key")): continue
        key = q.get("key")
        if q.get("required", True) and key not in raw_answers and key not in answers_in:
            err(errors, tr, "answers." + key, "E_ANSWER_MISSING", key)
    # {{project}}：project.repo 问题的答案优先，其次顶层 project.repo。
    repo_for_project = ""
    repoq = next((q for q in questions if q.get("target") == "project.repo"), None)
    if repoq and visible.get(repoq.get("key")) and repoq.get("key") in raw_answers: repo_for_project = raw_answers[repoq.get("key")]
    if not repo_for_project:
        praw = ((manifest.get("project") or {}).get("repo") or "")
        # 先换掉非 project 变量；它自己不能靠 {{project}} 推导。
        tmp_errors = []
        praw = substitute(praw, dict(repl_values), tmp_errors, tr, "project.repo")
        repo_for_project = praw if praw and "{{project}}" not in praw else ""
    if repo_for_project:
        try: cond_values["project"] = repl_values["project"] = tk.members.proj_of(tk, repo_for_project)
        except Exception:
            cond_values["project"] = tk.project_of(repo_for_project, tk.all_tasks())
    sub_errors = []
    sm = substitute(manifest, repl_values, sub_errors, tr, "", set(q for q, t in ((q.get("key"), q.get("type")) for q in questions) if t == "secret_file"))
    errors += sub_errors
    if errors: return result(errors, tr)
    verrs, info = validate_manifest(tk, pack, sm, tr, True)
    errors += verrs
    # min_bot 是计划期能力检查。features 本步只按受控词表校验，不探测还没实现的运行时。
    minbot = ((sm.get("requires") or {}).get("min_bot") or "")
    botver = ""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "yonty-bot.json"), encoding="utf-8") as f: botver = str(json.load(f).get("version") or "")
    except (OSError, ValueError): pass
    if not botver:
        try:
            with open(os.path.join(here, "..", "VERSION"), encoding="utf-8") as f: botver = f.read().strip()
        except OSError: botver = getattr(tk, "VERSION", "") or "0.0.0"
    if minbot and SEMVER_RE.fullmatch(minbot) and SEMVER_RE.fullmatch(botver) and semver_tuple(botver) < semver_tuple(minbot):
        err(errors, tr, "requires.min_bot", "E_FEATURE", minbot)
    if errors: return result(errors, tr)

    def enabled(obj):
        c = obj.get("enabled_when")
        return eval_cond(c, cond_values) if c else True
    members_all = [x for x in sm.get("members") or [] if isinstance(x, dict)]
    members_on = [x for x in members_all if enabled(x)]
    mon_keys = {x.get("key") for x in members_on}
    project = sm.get("project") or {}
    project_name = cond_values.get("project") or ""
    repo_default = project.get("repo") or repo_for_project

    agents_out = {}
    for use, pol in (sm.get("agent_policy") or {}).items():
        r = _policy_choose(tk, pol, repo_default, errors, tr, "agents." + use)
        if r: agents_out[use] = r
    for mm in members_on:
        if "agent" in mm:
            r = _policy_choose(tk, mm["agent"], mm.get("repo") or repo_default, errors, tr, "agents.member:" + mm.get("key"))
            if r: agents_out["member:" + mm.get("key")] = r
    if errors: return result(errors, tr)

    def content(ref):
        rel = choose_file(ref, lang)
        return _file_text(pack, rel) or ""
    def sub_text(text, path):
        es = []
        out = substitute(text, repl_values, es, tr, path, set(q.get("key") for q in questions if q.get("type") == "secret_file"))
        errors.extend(es)
        return out
    def file_content(ref, path): return sub_text(content(ref), path)
    def ltxt(v): return pick_ltext(v, lang)
    def policy_out(pol): return {k: v for k, v in (pol or {}).items() if v not in (None, {}, [])}

    steps, approvals = [], []
    skills = [x for x in sm.get("skills") or [] if enabled(x)]
    for s in skills:
        if s.get("source"): steps.append({"op": "skill_register", "args": {"name": s.get("name"), "source": _posix_rel(s.get("source"))}})
    for s in skills:
        if s.get("mount", True): steps.append({"op": "skill_mount", "args": {"name": s.get("name"), "project": project_name}})
    for i, f in enumerate(x for x in sm.get("files") or [] if enabled(x)):
        steps.append({"op": "file_seed", "args": {"project": project_name, "path": _posix_rel(f.get("path")), "content": file_content(f.get("content_file"), "files.content"), "if_missing": f.get("if_missing", True)}})
    for p in [x for x in sm.get("prompts") or [] if enabled(x)]:
        tg = p.get("target") or {}
        label = lit(tk, "project") if tg.get("kind") == "project" else lit(tk, "role")
        name = tg.get("project") if tg.get("kind") == "project" else tg.get("name")
        steps.append({"op": "prompt_write", "args": {"target": label + " " + str(name), "content": file_content(p.get("file"), "prompts.file")}})
    for a in [x for x in sm.get("actions") or [] if enabled(x)]:
        rel = _posix_rel(a.get("file")); spec = strict_json(pack.files[rel]["data"])
        steps.append({"op": "action_register", "args": {"name": a.get("name"), "spec": spec}})
        approvals.append({"kind": "action_register", "ref": a.get("name"), "why": str(spec.get("why") or "")})
    for mm in members_on:
        key = mm.get("key")
        ag = agents_out.get("member:" + key) or {}
        persona = file_content(mm.get("persona_file"), "members.persona") if mm.get("persona_file") else ""
        never = [x for x in mm.get("never") or []]
        if never:
            persona = persona.rstrip() + ("\n\n" if persona.strip() else "") + "## " + L.never_title + "\n" + "\n".join("- " + x for x in never)
        perm = mm.get("permissions") or {}
        why = ltxt(perm.get("why") or {})
        args = {"key": key, "name": mm.get("name"), "template": mm.get("template") or L.execute, "repo": mm.get("repo"), "intro": ltxt(mm.get("intro")), "objective": ltxt(mm.get("objective")),
                "persona": persona, "title": mm.get("title") or "", "session": mm.get("session") or L.cont, "agent": ag.get("agent") or "claude", "model": ag.get("model") or "", "effort": ag.get("effort") or "",
                "line": mm.get("line") or "", "kind": mm.get("kind") or L.permanent, "goal": mm.get("goal") or "", "to": perm.get("to") or L.owner,
                "read": perm.get("read") or [], "tools": perm.get("tools") or [], "mcp": perm.get("mcp") or [], "devices": perm.get("devices") or [], "actions": perm.get("actions") or [],
                "token": mm.get("token") or {}, "why": why}
        steps.append({"op": "member_upsert", "args": args})
        if any(perm.get(k) for k in ("read", "mcp", "devices", "actions")):
            approvals.append({"kind": "member_permission", "ref": key, "why": why})
    if project:
        pargs = {"project": project_name}
        if project.get("lead"): pargs["member"] = project.get("lead")
        if project.get("workflow"): pargs["workflow"] = project.get("workflow")
        if project.get("accept_agent"):
            pargs["accept_agent"] = tk.agents.ALIAS.get(str(project.get("accept_agent")).lower(), project.get("accept_agent"))
        steps.append({"op": "project_set", "args": pargs})
    secret_targets = {q.get("target", "").split(".", 1)[1]: q.get("key") for q in questions if q.get("type") == "secret_file" and visible.get(q.get("key")) and str(q.get("target", "")).startswith("secret_file.")}
    for w in [x for x in sm.get("webhook_sources") or [] if enabled(x)]:
        steps.append({"op": "hook_add", "args": {"name": w.get("name") or w.get("key"), "kind": w.get("kind") or "hmac", "rate": w.get("rate", 60), "why": ltxt(w.get("why")), "secret_question": secret_targets.get(w.get("key"), "")}})
        approvals.append({"kind": "webhook_source", "ref": w.get("name") or w.get("key"), "why": ltxt(w.get("why"))})
    basepol = sm.get("policy") or {}
    member_to = {x.get("key"): ((x.get("permissions") or {}).get("to") or L.owner) for x in members_on}
    for tg in [x for x in sm.get("triggers") or [] if enabled(x) and x.get("member") in mon_keys]:
        stable = "pack:" + sm.get("id", "") + ":" + tg.get("key", "")
        pol = merge_policy(basepol, tg.get("policy"))
        args = {"key": stable, "member": tg.get("member"), "type": tg.get("type"), "session": tg.get("session") or L.cont,
                "to": tg.get("to") or member_to.get(tg.get("member"), L.owner), "verify": "" if tg.get("verify") == L.no else tg.get("verify") or "", "probe": tg.get("probe") or "", "probe_every": tg.get("probe_every") or "", "policy": policy_out(pol)}
        if tg.get("type") == "schedule":
            args.update({"when": tg.get("when"), "name": tg.get("name"), "title": tg.get("title") or "", "brief": file_content(tg.get("brief_file"), "triggers.brief")})
        else:
            args.update({"source": tg.get("source"), "match": tg.get("match") or "", "brief": file_content(tg.get("brief_file"), "triggers.brief") if tg.get("brief_file") else ""})
        steps.append({"op": "trigger_upsert", "args": args})
    hc_items = []
    for h in [x for x in sm.get("healthcheck") or [] if enabled(x)]:
        if h.get("type") == "member" and h.get("key") not in mon_keys: continue
        if h.get("type") == "trigger":
            trg = next((x for x in sm.get("triggers") or [] if x.get("key") == h.get("key")), None)
            if trg and (not enabled(trg) or trg.get("member") not in mon_keys): continue
        hh = {k: v for k, v in h.items() if k != "enabled_when"}
        hc_items.append(hh)
        if h.get("type") == "command": approvals.append({"kind": "healthcheck_command", "ref": h.get("run"), "why": tr("pack.healthcheck_command_why", run=h.get("run"))})
    if hc_items: steps.append({"op": "healthcheck_run", "args": {"items": hc_items}})
    if errors: return result(errors, tr)
    answers_echo = {}
    for q in questions:
        key = q.get("key")
        if not visible.get(key): continue
        if q.get("type") == "secret_file": answers_echo[key] = L.provided if key in raw_answers else L.missing
        elif key in raw_answers: answers_echo[key] = raw_answers[key]
    plan = {"id": sm.get("id"), "version": sm.get("version"), "answers": answers_echo, "agents": agents_out, "steps": steps, "needs_approval": approvals}
    plan["digest"] = digest_of(plan)
    return {"ok": True, "plan": plan}


def command(tk, req):
    """操作表 pack 的纯数据回执。调用方（bridge）已经完成主人私聊链身份判断。"""
    lang = getattr(tk, "LANG", "zh")
    tr = lambda key, **kw: tk.i18n.tr(lang, key, **kw)
    do = str((req or {}).get("do") or "")
    dirname = str((req or {}).get("dir") or "")
    if do == "validate": return canonical(validate_pack(tk, dirname, tr)[0])
    if do == "plan": return canonical(plan_pack(tk, dirname, req or {}, tr))
    return canonical({"ok": False, "errors": [{"path": "do", "code": "E_VALUE", "msg": tr("pack.err.value", detail=do)}]})
