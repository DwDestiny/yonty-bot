#!/usr/bin/env python3
"""风格化日常互动文案层：给纯日常互动回复挑一句安全、有风格的模板，安全/审批/报错类键永远不走这里。

Input:  文案键（须在 VOICE_KEYS 白名单内）、风格名（如 tsundere）、语言（zh/en）、默认回退文案、实例目录（可选，读 prompts/voice-copy.json）、模板参数
Output: pick()/render_voice() 渲染好的文案；键不在白名单、风格为空或 default、实例或内置模板都不可用、缺参数或坏 JSON 时原样返回 default，不抛异常
Pos:    app/voice.py 独立薄层，只用标准库、只读文件；模板池在 app/texts/voice_styles.json（扁平键 voice.<style>.<key>，随 i18n 词表合并与校验）；
        优先读实例自定义 prompts/voice-copy.json，坏 JSON/缺失目录跳过并记日志、回退内置模板再回退 default；只服务日常互动，
        安全拒绝、权限审批、诊断错误、状态词、命令帮助键都不进白名单
"""
import json, logging, os, string, zlib

log = logging.getLogger("voice")
VOICE_KEYS = (
    "new_chat", "cancel_ack", "cancel_idle", "handoff_notice", "handoff_done",
    "queue_wait", "welcome", "welcome_back", "wrap_up", "good_morning",
    "good_night", "thanks", "pong", "busy", "on_it", "resume_ack",
    "take_rest", "small_talk",
)
_KEYS = frozenset(VOICE_KEYS)
MAX_COPY_BYTES = 512 * 1024
TEXTS_FILE = os.path.join(os.path.dirname(os.path.realpath(__file__)), "texts", "voice_styles.json")
_FORMATTER = string.Formatter()
_ROTATION = {}   # 进程内轮换计数器：style|key|lang -> 上次用的起始号（crc32 起步，每次调用 +1）


def reset_rotation():
    """清空进程内轮换计数器（测试或长进程重置用）。"""
    _ROTATION.clear()


def _lang_templates(row, lang):
    """一条模板行在一种语言下的模板池：{zh/en: 字符串或字符串列表}。"""
    if not isinstance(row, dict): return []
    v = row.get(lang)
    if isinstance(v, str): return [v] if v else []
    if isinstance(v, list): return [x for x in v if isinstance(x, str) and x]
    return []


def _collect(data, style, key, lang):
    """从自定义文件或内置模板池里取对应 style、key、lang 的模板池；兼容扁平 voice.<style>.<key>、style.key 和嵌套写法。"""
    out = []
    if not isinstance(data, dict): return out
    def add(row):
        if isinstance(row, dict): out.extend(_lang_templates(row, lang))
    base = f"voice.{style}.{key}"
    for k in sorted(data):
        if k == base or (isinstance(k, str) and k.startswith(base + ".")): add(data[k])
    if f"{style}.{key}" in data: add(data[f"{style}.{key}"])
    nested = data.get(style)
    if isinstance(nested, dict):
        if key in nested: add(nested[key])
        by_lang = nested.get(lang)
        if isinstance(by_lang, dict) and key in by_lang:
            v = by_lang[key]
            out.extend([x for x in v if isinstance(x, str) and x] if isinstance(v, list) else [v] if isinstance(v, str) and v else [])
    voice_ns = data.get("voice")
    if isinstance(voice_ns, dict):
        st = voice_ns.get(style)
        if isinstance(st, dict) and key in st: add(st[key])
    return list(dict.fromkeys(out))


def _custom_copy_path(inst_dir):
    """实例自定义文案文件路径；inst_dir 类型非法或转不成路径时返回空串并记日志，调用方回退内置模板。"""
    if not isinstance(inst_dir, (str, os.PathLike)):
        log.debug("voice: inst_dir is not a path (%s), skipping instance copy", type(inst_dir).__name__)
        return ""
    try:
        return os.path.join(os.fspath(inst_dir), "prompts", "voice-copy.json")
    except (TypeError, ValueError) as e:
        log.warning("voice: inst_dir cannot be used as a path, skipping instance copy: %s: %s", type(e).__name__, e)
    return ""


def _read_json(path):
    """只读一个小 JSON 文件；不存在、太大跳过，读不了或不是合法 JSON 记日志后返回 None（服务不崩）。"""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_COPY_BYTES: return None
        with open(path, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError) as e:
        log.warning("voice: cannot read %s, falling back to built-in templates: %s: %s", path, type(e).__name__, e)
    return None


def _safe_format(template, kw):
    """只替换命名的普通占位符（{name}）；缺参数、位置参数、属性/下标访问、坏格式都返回 None，不抛异常（跳过的原因记日志）。"""
    try:
        parts = list(_FORMATTER.parse(template))
    except (ValueError, TypeError) as e:
        log.debug("voice: malformed template syntax skipped: %s: %s", type(e).__name__, e)
    else:
        names = []
        for _, field, _conv, spec in parts:
            if field is None: continue
            if not field.isidentifier() or field.startswith("_") or field not in kw:
                log.debug("voice: template placeholder rejected: %r", field)
                return None
            if spec and ("{" in spec or "}" in spec):
                log.debug("voice: template format spec rejected: %r", spec)
                return None
            names.append(field)
        try:
            fields = dict.fromkeys(names)
            return template.format(**{k: kw[k] for k in fields})
        except (KeyError, IndexError, ValueError, AttributeError, TypeError) as e:
            log.debug("voice: template formatting failed, skipped: %s: %s", type(e).__name__, e)
    return None


def pick(key, style, lang="zh", default="", inst_dir="", seed=None, **kw):
    """挑一句风格化日常互动文案。键不在 VOICE_KEYS、风格为空/default、语言不认识、缺参数或模板不可用都原样返回 default。
    先查 inst_dir/prompts/voice-copy.json（只读，坏 JSON/缺失目录跳过，读失败记日志），再查内置 app/texts/voice_styles.json；
    池里有多条按确定性轮换挑，只做安全命名占位符格式化：
    传了 seed 按 crc32(style|key|lang|seed) % len(pool) 确定挑；不传 seed 同一 (style, key, lang) 从 crc32(style|key|lang) 起步每次 +1
    轮换池中合法模板（跳过缺参/坏模板）。"""
    if not isinstance(key, str) or key not in _KEYS: return default
    if not isinstance(style, str): return default
    style = style.strip().lower()
    if not style or style == "default": return default
    lang = lang.strip().lower() if isinstance(lang, str) else ""
    if lang not in ("zh", "en"): return default
    pool = []
    if inst_dir:
        custom = _custom_copy_path(inst_dir)
        if custom:
            data = _read_json(custom)
            if isinstance(data, dict): pool = _collect(data, style, key, lang)
    if not pool:
        data = _read_json(TEXTS_FILE)
        if isinstance(data, dict): pool = _collect(data, style, key, lang)
    if not pool: return default
    base = f"{style}|{key}|{lang}"
    if seed is not None:
        idx = zlib.crc32(f"{base}|{seed}".encode("utf-8")) % len(pool)
    else:
        n = _ROTATION.get(base)
        n = zlib.crc32(base.encode("utf-8")) if n is None else n + 1
        _ROTATION[base] = n
        idx = n % len(pool)
    for n in range(len(pool)):
        out = _safe_format(pool[(idx + n) % len(pool)], kw)
        if out: return out
    return default


render_voice = pick
