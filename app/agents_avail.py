"""可用性画像、合法模型表、降级与换家判断（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

__all__ = ('billing_mode', 'subscription_billing', 'price_free', '_sorted_models', '_cost_state', '_config_model_rows', 'legal_model_rows', 'caps_of', 'missing_caps', '_confmap', 'profile', 'resolve_launch_model', '_choice_profiles', 'available', '_canon_name', 'assignment_map', '_canon_overrides', '_candidate_names', 'how_to', 'with_how', '_tried_reason', 'resolve_choice', 'check_member_model', 'config_warnings', 'choose_hint', 'refusal', 'model_rows_text', 'models_text', 'refresh_models', 'set_default', '_usage', 'unfit', 'shell_boundary_ok', 'scope_gap', 'frozen_scope', 'switch_unfit', 'movable', 'task_agent_availability', 'explicit_agent_error')
__const__ = ('BILLING_SUBSCRIPTION', 'BILLING_PER_MODEL', 'CAP_KEYS', 'LISTED_CAPS', 'NO_CAPS')

BILLING_SUBSCRIPTION = "subscription"   # 订阅额度，不按模型计费

BILLING_PER_MODEL = "per_model"         # 按模型标价（清单里有 Free / $，或配置里写 cost）

def billing_mode(cls):
    """这一家的计费方式。适配器类上没写的按模型标价处理（保守：看不出价格的仍要主人亲手定）。"""
    return getattr(cls, "billing", ag.BILLING_PER_MODEL)

def subscription_billing(cls):
    return ag.billing_mode(cls) == ag.BILLING_SUBSCRIPTION

def price_free(row):
    """真的免费：标了 Free 且同一行没有 $。既有 $ 又有 “Sidekick: Free” 的算付费。"""
    return bool((row or {}).get("free") and not (row or {}).get("paid"))

def _sorted_models(rows, cls=None):
    if ag.subscription_billing(cls): return list(enumerate(rows or []))   # 订阅制不按价格重排：价格不随模型变
    return sorted(enumerate(rows or []), key=lambda x: (not ag.price_free(x[1]), x[0]))

def _cost_state(cost):
    """Pi 配置里的 cost 全 0 才算免费；有正数算付费；没写 cost 价格未知。"""
    if not isinstance(cost, dict) or not cost: return False, False
    vals = [cost.get(k) or 0 for k in ("input", "output", "cacheRead", "cacheWrite")]
    if any(isinstance(x, (int, float)) and x > 0 for x in vals): return False, True
    return True, False

def _config_model_rows(name, conf):
    """不支持自动发现的这家，合法模型就是实例配置里写得出来的那些：model/models；Pi 还认 providers 里列出的 provider/id。"""
    conf = conf if isinstance(conf, dict) else {}
    rows, seen = [], set()
    def add(mid, label="", free=False, paid=False):
        mid = str(mid or "").strip()
        if not ag.valid_model_id(mid) or mid in seen: return
        seen.add(mid); rows.append({"id": mid, "name": ag.safe_display(label or mid), "free": bool(free), "paid": bool(paid), "detail": "config"})
    add(conf.get("model"))
    for x in conf.get("models") or []:
        if isinstance(x, str): add(x)
        elif isinstance(x, dict):
            free, paid = ag._cost_state(x.get("cost"))
            add(x.get("id"), x.get("name") or x.get("label") or "", free, paid)
    for provider, pdata in (conf.get("providers") or {}).items():
        if not isinstance(pdata, dict): continue
        for x in pdata.get("models") or []:
            mid, label, cost = "", "", {}
            if isinstance(x, str): mid = x
            elif isinstance(x, dict): mid, label, cost = x.get("id") or "", x.get("name") or x.get("label") or "", x.get("cost")
            free, paid = ag._cost_state(cost)
            add(f"{provider}/{mid}" if mid else "", label, free, paid)
    return rows

def legal_model_rows(info):
    """收口用的合法模型行：能自动发现的用当前清单；不能自动发现的用实例配置里列出的模型。"""
    if getattr(info.get("cls"), "discover", False): return list(info.get("models") or [])
    raw = info.get("raw") if isinstance(info.get("raw"), dict) else info.get("conf")
    return ag._config_model_rows(info.get("name") or "", raw or {})

CAP_KEYS = ("oneshot", "structured_output", "resume", "compact", "budget", "cloud_control", "terminal_handoff", "quota", "no_tools", "text_stream", "shell_qualifier")

LISTED_CAPS = tuple(k for k in CAP_KEYS if k not in ("text_stream", "shell_qualifier"))   # 内部用的能力（出流、带限定的 shell）不进 /agents 对外清单

NO_CAPS = dict.fromkeys(CAP_KEYS, False)

def caps_of(cls, conf=None):
    """适配器类声明的能力表；缺键一律按没有。agy 按传输分表：ACP 明确没有 structured_output。"""
    base = getattr(cls, "caps", None) or {}
    acp = getattr(cls, "caps_acp", None)
    if acp is not None and (conf or {}).get("transport") == "acp": base = acp
    return {k: bool(base.get(k, False)) for k in ag.CAP_KEYS}

def missing_caps(cls, needs, conf=None):
    """needs 里这家没声明的能力，按 needs 的顺序。缺省解析（_default_skip）和派发前的复核共用这一个判断，不在别处再手写能力名。"""
    caps = ag.caps_of(cls, conf)
    return [x for x in (needs or ()) if not caps.get(x)]

def _usage(adapter, windows=(), note=""):
    """各家额度的统一形状：windows 里 left 是剩余比例（0-1），resets_at 是刷新时间戳（不知道是 None）；查不到 ok 是 False，note 写原因。"""
    return {"agent": adapter.name, "ok": bool(windows), "windows": list(windows), "note": note}

def _confmap(src):
    if isinstance(src, dict):
        nested = src.get("agents")
        return nested if isinstance(nested, dict) else src
    return (getattr(src, "T", {}) or {}).get("agents") or {}

def profile(src, name, refresh=False, probe=True, probe_configured=False, wait_probe=True, bootstrap=True, assume_model=""):
    """这一家的配置、发现、模型清单和可用性收在一处。返回 dict：name/label/cls/conf（生效配置，含复核过的主人定下的模型）、raw、configured、
    disabled、discovered、program、installed、catalog、models、model/effort/model_source/config_locked、missing、paused、ready、usable、status、why。
    status：ok、disabled、not_installed、not_configured、missing_config、not_logged_in、unusable、no_model、paused、not_ready、config_error。"""
    cls = ag.AGENTS.get(name)
    if not cls: return {"name": name, "usable": False, "status": "unknown", "why": ag.tr("agents.unknown", name=name), "models": [], "conf": {}}
    assumed = str(assume_model or "").strip()
    raw = ag._confmap(src).get(name)
    if ag.is_blocked_harness(name, src, raw if isinstance(raw, dict) else None):   # 本机策略禁用：连程序路径都不找，不碰 ~/.<cli>
        return {"name": name, "label": getattr(cls, "label", name), "cls": cls, "conf": dict(raw) if isinstance(raw, dict) else {}, "raw": raw, "configured": isinstance(raw, dict),
                "discovered": False, "program": "", "installed": False, "ready": False, "usable": False, "status": "blocked", "blockReason": "policy_blocked", "models": [], "catalog": ag._blocked_entry(),
                "why": ag.tr("agents.policy_blocked", name=name)}
    config_error = raw is not None and raw is not False and not isinstance(raw, dict)
    configured, disabled = isinstance(raw, dict), raw is False
    base = dict(raw) if configured else {}
    cat = ag._cat_load()
    chosen_raw = (cat.get("defaults") or {}).get(name)
    chosen_bad_shape = chosen_raw is not None and not isinstance(chosen_raw, dict)
    chosen = chosen_raw if isinstance(chosen_raw, dict) else {}
    conf = dict(base)
    adapter = cls(conf)
    program, installed = ag._program(adapter), False
    try: installed = bool(program)
    except Exception: installed = False
    discovered = bool(not configured and not disabled and not config_error and installed and getattr(cls, "discover", False))
    full_config = bool(configured and base.get("model"))
    need_probe = bool(getattr(cls, "discover", False) and installed and not disabled and not config_error and (probe or refresh) and (not full_config or probe_configured))
    entry = ag._catalog_entry(name, cls, conf, installed, refresh, need_probe, wait_probe, program, bootstrap and not disabled and not config_error) if getattr(cls, "discover", False) else {"supported": False, "ok": False, "models": [], "efforts": list(getattr(cls, "efforts", ()) or ())}
    if not (base.get("bin") or base.get("cmd")) and isinstance(entry.get("program"), str) and entry.get("program"):
        conf["bin"] = entry["program"]   # 清单里记下的绝对真实路径就是之后起程序用的路径
        adapter = cls(conf)
        program = ag._program(adapter)
        installed = bool(program)
    rows = [x for _, x in ag._sorted_models(entry.get("models") or [], cls)]
    ids = {m["id"] for m in rows}
    efforts_avail = list(entry.get("efforts") or getattr(cls, "efforts", ()) or ())
    default_bad = ""
    if getattr(cls, "discover", False) and not conf.get("model"):
        cm, ce = chosen.get("model"), str(chosen.get("effort") or "")
        if chosen_bad_shape:
            default_bad = T('主人定的模型记录形状不对')
        elif cm is not None:
            if not ag.valid_model_id(cm) or cm not in ids:
                default_bad = T('主人定的模型 {0} 不在当前清单里', cm if isinstance(cm, str) else '')
            elif ce and efforts_avail and ce not in efforts_avail:
                default_bad = T('主人定的思考档不在当前清单里')
            else:
                conf["model"] = cm
                if ce: conf["effort"] = ce
        if not default_bad and isinstance(chosen.get("effort"), str) and not chosen.get("model"):
            default_bad = T('主人定的模型记录形状不对')
    base_model = str(conf.get("model") or "")
    if assumed: conf["model"] = assumed   # 这次显式指定的模型也参与 ready/usable 判断；合法性和价格仍由调用方按清单另核
    adapter = cls(conf)   # state 里主人定下的模型复核后才并进来：重新建适配器，ready() 看得到最终配置
    missing = []
    try: missing = list(adapter.required_missing()) if callable(getattr(adapter, "required_missing", None)) else []
    except Exception: missing = []
    try: ready = bool(adapter.ready()) if callable(getattr(adapter, "ready", None)) else bool(installed)
    except Exception: ready = False
    pw = ag.paused(src if not isinstance(src, dict) else None, name)
    model = str(conf.get("model") or "")
    effort = str(conf.get("effort") or "")
    source = "explicit" if assumed else "config" if base.get("model") else "state" if chosen.get("model") and model == chosen.get("model") else ""
    status, why = "ok", ""
    binname = os.path.basename((base.get("bin") or ag._deps_bin(name) or name))
    if config_error:   # 写错了、写了 false 的主人配置对内置那家同样算数：先判配置，再判是不是内置
        status, why = "config_error", T('config.json 的 tasks.agents.{0} 写错了：只接受对象或 false（现在写成了 {1}）', name, type(raw).__name__)
    elif disabled:
        status, why = "disabled", ag.tr("agents.disabled", name=name)
    elif getattr(cls, "builtin", False):
        if not installed:
            status, why = "not_installed", ag.tr("agents.not_installed", bin=binname)
    elif not getattr(cls, "discover", False) and not configured:
        status, why = "not_configured", ag.tr("agents.not_configured", name=name)   # 不支持自动发现的：写没写配置在前，装没装在后面
    elif not installed:
        status, why = "not_installed", ag.tr("agents.not_installed", bin=binname)
    elif missing:
        status, why = "missing_config", ag.tr("agents.missing_config", missing=T('、').join(missing))
    elif getattr(cls, "discover", False) and not full_config:
        if entry.get("login") is False:
            status, why = "not_logged_in", ag.tr("agents.not_logged_in")
        elif not entry.get("ok"):
            tail = (entry.get("error") or "").strip()
            status, why = "unusable", ag.tr("agents.login_unknown" if entry.get("login_unknown") else "agents.unusable", tail=("：" + tail) if tail else "")
        elif default_bad:
            status, why = "no_model", default_bad + T('；请重新 /agents default')
        elif not model:
            status, why = "no_model", ag.tr("agents.no_model")
    if status == "ok" and not model and not getattr(cls, "builtin", False):
        status, why = "no_model", ag.tr("agents.no_model")
    if status == "ok" and pw:
        status, why = "paused", pw
    if status == "ok" and not ready:
        status, why = "not_ready", ag.tr("agents.not_ready")
    return {"name": name, "label": getattr(cls, "label", name), "cls": cls, "conf": conf, "raw": raw, "configured": configured,
            "disabled": disabled, "config_error": config_error, "discovered": discovered, "program": program, "installed": installed, "catalog": entry,
            "models": rows, "efforts": efforts_avail, "model": model, "effort": effort, "default_bad": default_bad,
            "model_source": source, "base_model": base_model, "config_locked": bool(base.get("model")), "missing": missing, "paused": pw, "ready": ready,
            "usable": status == "ok", "status": status, "why": why, "catalog_stale": bool(entry.get("stale")), "requerying": bool(entry.get("requerying")),
            "transport": conf.get("transport", "stream-json") if name == "agy" else ""}

def resolve_launch_model(src, name, stored="", stored_effort="", owner_override=False, ignore_pause=False, bootstrap=True):
    """这一轮最终用哪个模型的唯一收口。返回 {ok,model,effort,info,why,ignored}：
    - 没写 stored：用这家的合法模型（配置，或复核后仍在清单里的主人默认）。
    - stored 等于合法模型：接受（智能体命令复述当前值不算改模型）。
    - 不支持自动发现的：stored 必须是实例配置里列得出的模型，否则回落配置模型。
    - 支持自动发现的：订阅制（适配器类声明 billing）的清单模型都可接受；按模型标价的，清单标明免费的 stored 可接受，付费或价格未知的只有 owner_override 为真（主人亲手定过）才接受。
    - 其余 stored 不采用，回落合法模型，ignored 记下原值；这家本身不可用时 ok=False。"""
    req = str(stored or "").strip()
    info = ag.profile(src, name, probe=False, bootstrap=bootstrap, assume_model=req)
    if ignore_pause and info.get("status") == "paused":   # 更新自检是在“正在更新”的暂停期内跑：只借收口拿模型，不影响开工路径的暂停拦截
        info = dict(info, usable=True, status="ok", why="", paused="")
    if name == "claude":
        return {"ok": bool(info.get("usable", True)), "model": stored or info.get("model") or "", "effort": stored_effort or info.get("effort") or "", "info": info, "why": info.get("why", ""), "ignored": ""}
    if not info.get("usable"):
        return {"ok": False, "model": "", "effort": "", "info": info, "why": ag.refusal(info), "ignored": ""}
    base, effort = info.get("base_model") or info.get("model") or "", str(stored_effort or info.get("effort") or "")
    if not req or req == base:
        return {"ok": True, "model": base, "effort": effort, "info": info, "why": "", "ignored": ""}
    rows = {m["id"]: m for m in ag.legal_model_rows(info)}
    row = rows.get(req) if ag.valid_model_id(req) else None
    if row and (not getattr(info.get("cls"), "discover", False) or ag.subscription_billing(info.get("cls")) or ag.price_free(row) or owner_override):
        return {"ok": True, "model": req, "effort": effort, "info": info, "why": "", "ignored": ""}
    if not base:
        choices = T('、').join(list(rows)[:5]) or T('没有可选项')
        return {"ok": False, "model": "", "effort": "", "info": info, "why": ag.tr("agents.bad_model", model=req, label=info.get("label") or name, choices=choices), "ignored": req}
    return {"ok": True, "model": base, "effort": effort, "info": info, "why": "", "ignored": req}

def _choice_profiles(src):
    return {n: ag.profile(src, n, probe=False, bootstrap=False) for n in ag.AGENTS}

def available(src, repo=None):
    """登记表里各家的当前可用性，顺序和 /agents models 的总览一致。只读已有清单缓存，绝不触发探测。
    in_repo 恒为 True，键留着是让照它写的东西不坏：一家智能体不按仓库划（权限跟成员走），repo 参数不再参与判断。"""
    out = []
    for n, info in ag._choice_profiles(src).items():
        cls = info.get("cls")
        out.append({"name": n, "label": info.get("label") or n, "usable": bool(info.get("usable")), "status": info.get("status") or "",
                    "why": info.get("why") or "", "model": info.get("model") or "", "effort": info.get("effort") or "",
                    "billing": getattr(cls, "billing", "") if cls else "", "in_repo": True,
                    "caps": {k: v for k, v in (ag.caps_of(cls, info.get("conf") or {}) if cls else dict(ag.NO_CAPS)).items() if k in ag.LISTED_CAPS}})
    return out

def _canon_name(x):
    return ag.ALIAS.get(str(x or "").strip().lower(), "")

def assignment_map(text, kind):
    """命令行里的 名字=值,名字=值 覆盖表；键接受别名，结果一律是正式名字。"""
    out = {}
    for part in re.split(r"[,，]", str(text or "")):
        part = part.strip()
        if not part: continue
        key, sep, val = part.partition("=")
        name = ag._canon_name(key)
        if not sep or not key.strip() or not val.strip(): raise ValueError(ag.tr("agents.bad_assignment", kind=kind, value=part))
        if not name: raise ValueError(ag.tr("agents.unknown", name=key.strip()))
        out[name] = val.strip()
    return out

def _canon_overrides(v):
    """纯函数入口也接受还没按别名规整的 dict。"""
    out = {}
    for k, val in (v or {}).items():
        n = ag._canon_name(k)
        if n: out[n] = str(val or "").strip()
    return out

def _candidate_names(prefer, fallback):
    raw = [prefer] + ([x for x in re.split(r"[,，]", fallback) if x.strip()] if isinstance(fallback, str) else list(fallback or ()))
    out = []
    for x in raw:
        if not str(x or "").strip(): continue
        n = ag._canon_name(x)
        if not n: return out, str(x).strip()
        if n not in out: out.append(n)
    return out, ""

def how_to(name, status):
    """这家现在用不了、要主人亲手处理时，主人该怎么办：没装给装法（deps.json 按各家登记的 install；
    deps.json 读不到、坏了不悄悄当成没登记，回执里写明是哪份清单、什么错，通用装法照给），
    没登录给主人自己在终端里跑的登录命令（适配器类上登记的 login_cmd）。所有说“没装 / 没登录”的回执都从这里取，不各写各的；
    别的状况、给不出具体办法的，返回空串。返回的话不带句尾标点，由接它的人补。"""
    if status == "not_installed":
        try: install = ag._deps_install(name)
        except (OSError, ValueError) as e:
            detail = type(e).__name__ + (f": {e}" if isinstance(e, json.JSONDecodeError) else "")
            return ag.tr("agents.how_install_broken", error=detail, install=ag.tr("agents.install_doc"))
        return ag.tr("agents.how_install", install=install or ag.tr("agents.install_doc"))
    if status == "not_logged_in":
        cls = ag.AGENTS.get(name)
        cmd = getattr(cls, "login_cmd", None)
        return ag.tr("agents.how_login", cmd=cmd) if cmd else ag.tr("agents.how_login_none", label=getattr(cls, "label", name))
    if status == "unusable":   # 装了但列不出模型（agy 没登录时就是这一种）：它自己的报错原文已经在原因里
        return ag.tr("agents.how_unusable")
    return ""

def with_how(text, name, status):
    """一句原因后面接上“怎么办”（how_to 有才接）。"""
    how = ag.how_to(name, status)
    return text + ag.tr("rules.end") + how if how else text

def _tried_reason(x):
    return ag.tr("agents.choice_reason", name=x["name"], why=ag.with_how(x.get("why") or x.get("status") or "", x["name"], x.get("status")))

def resolve_choice(src, prefer, fallback=(), repo=None, models=None, efforts=None):
    """按 prefer、fallback 的顺序选第一家 usable 的。模型覆盖先过 check_member_model 的代办闸门，最终值仍由 resolve_launch_model 收口。
    repo 只留着兼容调用方，不参与判断：权限跟成员走，不按智能体划仓库。"""
    if not str(prefer or "").strip(): return {"ok": False, "error": ag.tr("agents.choice_need_prefer"), "tried": []}
    names, bad = ag._candidate_names(prefer, fallback)
    if bad: return {"ok": False, "error": ag.tr("agents.unknown", name=bad), "tried": []}
    models, efforts = ag._canon_overrides(models), ag._canon_overrides(efforts)
    infos, tried = ag._choice_profiles(src), []
    for name in names:
        info, row = infos[name], {"name": name}
        want, want_effort = models.get(name, ""), efforts.get(name, "")
        if want and not info.get("usable") and info.get("status") == "no_model":
            trial = ag.profile(src, name, probe=False, bootstrap=False, assume_model=want)
            if trial.get("usable"): info = trial
        status, why = info.get("status") or "", info.get("why") or ""
        if not info.get("usable"):
            tried.append(dict(row, status=status, why=why)); continue
        if want and name == "claude":
            legal = list(getattr(src, "MODELS", ()) or ())
            if legal and want.lower() not in legal:
                tried.append(dict(row, status="model_unknown", why=ag.tr("agents.model_unknown", model=want, label=info.get("label") or name))); continue
        if want and name != "claude":
            ok, _msg, _owner = ag.check_member_model(src, name, want, owner_direct=True, bootstrap=False)
            if not ok:
                rows = {m["id"] for m in ag.legal_model_rows(info)}
                status = "model_unknown" if not ag.valid_model_id(want) or want not in rows else "model_not_allowed"
                tried.append(dict(row, status=status, why=ag.tr("agents." + status, model=want, label=info.get("label") or name))); continue
        rr = ag.resolve_launch_model(src, name, want, want_effort, owner_override=False, bootstrap=False)
        if not rr.get("ok"):
            tried.append(dict(row, status=info.get("status") or "unusable", why=rr.get("why") or why)); continue
        if want and rr.get("ignored") == want:
            tried.append(dict(row, status="model_not_allowed", why=ag.tr("agents.model_not_allowed", model=want, label=info.get("label") or name))); continue
        tried.append(dict(row, status="ok", why=""))
        recommended = names[0]
        fell = name != recommended
        note = ""
        if fell:
            reasons = T('；').join(ag._tried_reason(x) for x in tried[:-1])
            note = ag.tr("agents.choice_note", recommended=recommended, agent=name, why=reasons)
        return {"ok": True, "agent": name, "model": rr.get("model") or "", "effort": rr.get("effort") or "",
                "recommended": recommended, "fell_back": fell, "tried": tried, "note": note}
    reasons = T('；').join(ag._tried_reason(x) for x in tried)
    return {"ok": False, "error": ag.tr("agents.choice_none", reasons=reasons), "tried": tried}

def check_member_model(src, name, model, owner_direct=False, bootstrap=True):
    """member add/set 带 model 时的硬闸门。返回 (接受?, 说明, 是不是主人单独指定且仍在清单)。
    主控在主人私聊里代办（owner_direct）只放行主人定下的模型、订阅制清单里的模型或清单标明免费的；按模型标价的付费和价格未知都只有主人亲手斜杠命令能定。"""
    want = str(model or "").strip()
    base_info = ag.profile(src, name, probe=False, bootstrap=bootstrap)
    info = base_info
    if not info.get("usable") and want and info.get("status") == "no_model":
        trial = ag.profile(src, name, probe=False, bootstrap=bootstrap, assume_model=want)
        if trial.get("usable"): info = trial
        else: return False, ag.refusal(trial), False
    if not info.get("usable"):
        msg = ag.refusal(info)
        if not want and info.get("status") == "no_model": msg += ag.tr("agents.need_model_member")
        return False, msg, False
    if not want: return True, "", False
    current = base_info.get("base_model") or base_info.get("model")
    if want == current: return True, "", False
    rows = {m["id"]: m for m in ag.legal_model_rows(info)}
    row = rows.get(want) if ag.valid_model_id(want) else None
    if owner_direct and row:
        if ag.subscription_billing(info.get("cls")) or ag.price_free(row): return True, "", False
        return False, T('付费模型请你本人发 /agents default {0} {1}，或 /model <成员名> {2}。', name, want, want), False
    why = T('模型由主人定：{0} 当前用 {1}。', info['label'], current or T('（没选）'))
    if owner_direct: why = T('{0} 不在 {1} 的当前合法模型里；', want, info['label']) + why
    return False, why + T('要换模型，主人发 /agents default；要给成员单独指定，也只能主人本人定清单里的模型。'), False

def config_warnings(src):
    """/status 里说明 tasks.agents 哪一项写错；只读配置形状，不探测。"""
    out = []
    for n in ag.AGENTS:
        raw = ag._confmap(src).get(n)
        if raw is not None and raw is not False and not isinstance(raw, dict):
            out.append(T('config.json 的 tasks.agents.{0} 写错了：只接受对象或 false（现在写成了 {1}），{2} 不可用。', n, type(raw).__name__, getattr(ag.AGENTS[n], 'label', n)))
    out.extend(ag.agents_config_problems(src))
    return out

def choose_hint(info, limit=5):
    ids = [m["id"] for m in info.get("models") or []]
    return ag.tr("agents.choose", command=T('/agents default {0} <模型>', info['name']), choices=T('、').join(ids[:limit]) or T('（清单是空的）'))

def refusal(info, then=""):
    """不能选这一家时给人看的完整原因；没选模型时带上怎么定和可选模型。then 接在原因后面（“，先不换”这类）；
    最后是主人该怎么办（how_to：没装、没登录才有）。说这家不能用的回执都从这里出，“怎么办”只有 how_to 一个来源。"""
    name, status = info.get("name") or "", info.get("status") or ""
    if status == "no_model" and (info.get("cls") and getattr(info["cls"], "discover", False)):
        detail = str(info.get("why") or "")
        head = ag.tr("agents.need_model_why", label=info["label"], why=detail) if detail and detail != ag.tr("agents.no_model") else ag.tr("agents.need_model", label=info["label"])
        return head + T('：') + ag.choose_hint(info) + then
    head, how = f"{info.get('label') or name} {info.get('why') or ''}".strip(), ag.how_to(name, status)
    if not how: return head + then
    return head + then.rstrip("\u3002.") + ag.tr("rules.end") + how   # then 自带句号时（“。没保存。”）不叠成两个

def model_rows_text(rows, limit=0, cls=None):
    """limit=0 也不是无限：清单来自外部程序，行数没上限，回给 IM 前必须有硬顶。"""
    out, total = [], len(rows or [])
    cap = limit if limit else 150
    show = rows if total <= cap else rows[:cap]
    priced = not ag.subscription_billing(cls)
    for m in show:
        line = "· " + m["id"] + ((" — " + m.get("name", "")) if m.get("name") and m.get("name") != m["id"] else "")
        if priced and m.get("paid"): line += T('（') + ag.tr('agents.paid') + T('）')
        elif priced and not m.get("free"): line += T('（') + ag.tr('agents.price_unknown') + T('）')
        out.append(line)
    return out, total, len(show)

def models_text(src, name="", refresh=False):
    """/agents models [名字]：总览每家一段；写名字时给完整清单。"""
    if name:
        name = ag.ALIAS.get(name.lower(), name.lower())
        if name not in ag.AGENTS: return ag.tr("agents.unknown", name=name) + T('。') + ag.tr("agents.models_usage")
    names = [name] if name else list(ag.AGENTS)
    out = []
    for n in names:
        info = ag.profile(src, n, refresh=refresh, probe=True, probe_configured=True, wait_probe=bool(refresh))
        if not refresh and info.get("requerying") and not info.get("models"):
            th = ag._PROBE_THREADS.get(n)
            if th: th.join(0.35)   # 首次还没有缓存可回时给快速 CLI 一个很短的窗口；慢 CLI 不堵 IM
            if th and not th.is_alive(): info = ag.profile(src, n, probe=False)
        cls = info["cls"]
        if getattr(cls, "builtin", False):
            out += [info['label'] + T('（') + n + T('）') + T('：') + ag.tr('agents.available') + T('，') + ag.tr('agents.builtin')]
            continue
        head = info['label'] + T('（') + n + T('）') + T('：')
        rows = info.get("models") or []
        if info.get("disabled") or info.get("status") in ("not_installed", "not_configured", "missing_config", "not_logged_in", "unusable", "config_error"):
            out.append(head + ag.with_how(info["why"], n, info.get("status")))
            continue
        sel = info.get("model") or ag.tr("agents.no_model")
        state = ag.tr("agents.available") if info.get("usable") else info.get("why") or ag.tr("agents.no_model")
        if info.get("status") == "no_model": out.append(head + sel)   # 还没选模型时不重复写“还没选模型；模型 还没选模型”
        else: out.append(head + T('{0}；模型 {1}', state, sel))
        if info.get("program"): out.append(T('  程序：') + info["program"])
        if info.get("transport"): out.append("  " + ag.tr("agents.transport", transport=info["transport"]))
        if info.get("requerying"): out.append(T('  正在后台重查清单，先给已有缓存。'))
        elif info.get("catalog_stale"): out.append(T('  清单超过 24 小时没重查，先按缓存显示；主人可发 /agents refresh。'))
        if info.get("catalog", {}).get("truncated"): out.append(T('  清单输出超过读取上限，末尾不完整的一条已丢弃（truncated）。'))
        if info.get("catalog", {}).get("dropped"): out.append(T('  外部程序输出的 {0} 行模型标识不合规，已丢弃。', info['catalog']['dropped']))
        if ag.subscription_billing(cls): out.append("  " + ag.tr("agents.subscription_usage" if getattr(cls, "usage_report", False) else "agents.subscription"))
        if rows:
            limit = 0 if name else 12
            lines, total, shown = ag.model_rows_text(rows, limit, cls)
            out.append("  " + ag.tr("agents.models_total", total=total))
            out += ["  " + x for x in lines]
            if total > shown: out.append("  " + ag.tr("agents.more", shown=shown, name=n))
        if info.get("efforts"): out.append("  " + ag.tr("agents.efforts", efforts=T('、').join(info["efforts"])))
        if not info.get("model") and getattr(cls, "discover", False): out.append("  " + ag.tr("agents.set_command", name=n))
    return "\n".join(out)

def refresh_models(src):
    for n, cls in ag.AGENTS.items():
        if getattr(cls, "discover", False): ag.profile(src, n, refresh=True, probe=True, probe_configured=True)
    return ag.tr("agents.refreshed")

def set_default(src, name, model, effort=""):
    """/agents default 名字 模型 [思考档]：存 state/agents-models.json，不改 config.json。"""
    name = ag.ALIAS.get((name or "").lower(), (name or "").lower())
    cls = ag.AGENTS.get(name)
    if not cls: return ag.tr("agents.unknown", name=name)
    if not getattr(cls, "discover", False): return ag.tr("agents.unsupported_default", label=getattr(cls, "label", name))
    info = ag.profile(src, name, refresh=True, probe=True, probe_configured=True)
    if info["status"] in ("disabled", "not_installed", "not_logged_in", "unusable"):
        return ag.refusal(info)
    if info.get("config_locked"):
        return ag.tr("agents.config_wins", model=info["model"])
    rows, ids = info.get("models") or [], [m["id"] for m in info.get("models") or []]
    chosen = model
    if chosen not in ids and effort and f"{model}-{effort}" in ids: chosen = f"{model}-{effort}"
    if chosen not in ids:
        return ag.tr("agents.bad_model", model=model, label=info["label"], choices=T('、').join(ids[:5]) or T('（清单是空的）'))
    efforts = list(info.get("efforts") or ())
    if effort and efforts and effort not in efforts: return ag.tr("agents.bad_effort", efforts=T('、').join(efforts))
    with ag._CAT_LOCK:
        d = ag._cat_load(); d["defaults"][name] = {"model": chosen, "effort": effort, "ts": time.time()}; ag._cat_save(d)
    return ag.tr("agents.default_saved", label=info["label"], model=chosen, effort=(T('（思考 {0}）', effort) if effort else ""))

def unfit(tk, z, d, owner, ex):
    """这件活不能交给它的原因（边界，谁点名都不放）；空串是能接。谁派的都一样：服务是主人一个人的助理（owner 参数留着兼容，不再看）。
    只看能力边界：没暂停、本机可用、规则文件装得下、云端和定时这类用途撑不撑得住。不看仓库和角色：权限跟成员走（成员已批的范围），
    没有成员的任务由任务自己的仓库和服务沙箱定。"""
    if why := ag.paused(tk, z.name): return f"{z.label} {why}"   # 更新后自检没过、或正在更新（S8）：谁派的都不接，换别家
    info = ag.profile(tk, z.name, probe=False, assume_model=ag._explicit_agent_model(d))
    if not info.get("usable"): return ag.refusal(info)
    if why := tk.rules_fit(z.name, d): return why   # 它装不下这件活的规则文件（成员档案、常驻提示词、共享节都在 d 这份字段里）：派活、换智能体、挪任务时就说清，不等开工才发现；字节只在 rules_size 算
    if d.get("member") or getattr(z, "builtin", False):   # 成员（上级定了用它）和内置 Claude 只看边界——不上云端、本机可用；定时、范围照接，验证、验收、收口这些只限制别家
        return T('不上云端') if ex == "cloud" else ""
    return (T('不上云端') if ex == "cloud" else T('定时运行不接（定时运行的读范围靠服务的沙箱，别家智能体不按它跑）') if d.get("schedule") or (d.get("scope") and not d.get("box_scope"))
            else T('要有验证命令') if not d.get("verify") else T('不配独立验收') if d.get("accept") else T('收口的活不接') if d.get("closing")
            else T('本机没装好') if callable(getattr(z, "ready", None)) and not z.ready() else "")

def shell_boundary_ok(cls, conf, lang="zh"):
    """这家能不能保证范围的 shell 边界（带读边界、又要跑 shell 的任务，shell 命令不能越出读边界）。能返回空串，不能返回原因。
    只认真实进程隔离：Claude 的 scoped 任务由服务沙箱给边界，Pi 整个进程进 bwrap，ZCode 按设计在沙箱内执行；agy 和 Devin 的本机进程不进 bwrap，
    P1b MR6 起它们的 shell 命令由钩子改写进服务按同一份范围搭的 bwrap（声明在 shell_rewrite；开工前还有一道真 bwrap 预检，tasks_run.shell_boundary_gate），
    本机没有 bwrap 时开工前的预检搭不出箱，同样不开工。agy 配的是 ACP：它改不了参数；MR6 审查后裁定不再信 --help 预检，没有显式配成 stream-json 就按 SHELL_BOUNDARY_UNSUPPORTED 拒。没声明 shell_rewrite 的新 harness 一律按不能接。"""
    if cls.name in ("claude", "pi", "zcode"): return ""
    if not getattr(cls, "shell_rewrite", False): return ag.tr("agents.shell_boundary_unsupported", lang)
    if cls.name == "agy" and (conf or {}).get("transport") == "acp":
        return ag.tr("agents.acp_shell_stream_unavailable", lang, why=ag.tr("agents.acp_stream_not_configured", lang))
    return ""

def scope_gap(cls, sc):
    """这份权限范围里，这家没有对应原生工具的能力（映射表里确认没有的格子）。默认范围（caps 是 *）不算：各家都按能力缺口处理，不当权限拒绝；
    待核的格子（没登记）也不算。"""
    if sc.get("profile") == "default" or sc.get("caps") == "*": return []
    caps = ag.permcaps.expand_caps(sc["caps"], sc.get("caps_catalog")) if "caps" in sc else ag.permcaps.translate_legacy_tools(sc.get("tools") or [])
    return [c for c in caps if c in ag.permcaps.CAPS_V1 and ag.permcaps.mapping_state(cls.name, c) == "none"]

def frozen_scope(tk, t):
    """任务带着的权限范围文件读出来的那一份。读不出、形状不对时是 {"unresolved": 原因}：换家的能力判断跳过范围这几项，
    交给后面的重新冻结（tasks.refreeze_scope）把原因报出去、不开工——不在这里把失败换成空值接着换家。"""
    try: return tk.members._read_scope(tk._me(), t["scope"])
    except ValueError as e: return {"unresolved": str(e)}

def switch_unfit(tk, name, t):
    """把任务 t 换给 name 这家，能力上的原因（P1b MR5）：返回 (原因码, 说给主人的话)。能换返回 ("", "")。
    原因码只取 tasks.SWITCH_REASONS 里“这家是点名的”（EXPLICIT_AGENT）以外的 7 个，那一条由 tasks.may_switch_agent 判。交接、/model、额度挪都问这里：
    没装、没配、没登录、更新没过、暂停是 AGENT_NOT_INSTALLED；没选模型是 MODEL_UNAVAILABLE；规则文件装不下是 RULES_TOO_LARGE；
    要云端执行、云端带不上范围是 CLOUD_SCOPE_UNSUPPORTED；带着一份权限范围换家时，范围里这家没有对应工具的能力是 CAPABILITY_MISSING；
    带读边界又要跑 shell、这家保证不了 shell 边界是 SHELL_BOUNDARY_UNSUPPORTED；在等人回话的成员对话轮、这家不能续接会话是 RESUME_UNSUPPORTED。
    派活时的边界（unfit：谁点名都不放的那几条）成员任务在这里就问完了；不是成员的任务，unfit 剩下的几条都按能力缺口记。"""
    cls = ag.AGENTS.get(name)
    same_agent_model = ((t or {}).get("model") or "") if name == ((t or {}).get("agent") or "claude") else ""
    info = ag.profile(tk, name, probe=False, assume_model=same_agent_model) if cls else {"usable": False, "conf": {}}
    conf, lang = info.get("conf") or {}, getattr(tk, "LANG", "zh")
    label = info.get("label") or getattr(cls, "label", name)
    if not cls or (not conf and not getattr(cls, "builtin", False)): return tk.agent_refusal_code(tk, name), (ag.refusal(info) if info.get("why") else ag.tr("agents.not_configured", lang, name=name))
    if why := ag.paused(tk, name): return "AGENT_NOT_INSTALLED", f"{cls.label} {why}"
    if not info.get("usable"): return tk.agent_refusal_code(tk, name), ag.refusal(info)
    no = lambda code, why: (code, ag.tr("model.cannot_switch", lang, name=name, why=why))   # 照原来的写法点名是哪一家（配置里的名字）
    if why := tk.rules_fit(name, t): return no("RULES_TOO_LARGE", why)
    if t.get("member"):
        if t.get("exec") == "cloud": return no("CLOUD_SCOPE_UNSUPPORTED", ag.tr("model.cloud_member_unsupported", lang))
    elif why := ag.unfit(tk, cls(conf), dict(t, agent_model=same_agent_model), True, t.get("exec")):
        return no("CLOUD_SCOPE_UNSUPPORTED" if t.get("exec") == "cloud" else "CAPABILITY_MISSING", why)
    # 带着一份权限范围换家（只为搭沙箱的空范围不算）：范围跟成员走，可这家得接得住这份范围
    if tk.member_perm_scope(t) and t.get("scope"):
        sc = ag.frozen_scope(tk, t)
        if not sc.get("unresolved"):   # 旧范围读不出、形状不对：不按某一家接不住算，交给后面的重新冻结失败关闭（refreeze_scope）
            if gap := ag.scope_gap(cls, sc): return "CAPABILITY_MISSING", ag.tr("model.scope_capability_missing", lang, label=label, caps=T('、').join(gap))
            if "shell.exec" in tk.members.scope_caps(sc) and (sc.get("enforce_read") or sc.get("profile") == "scoped" or sc.get("read")):
                if why := ag.shell_boundary_ok(cls, conf, lang): return no("SHELL_BOUNDARY_UNSUPPORTED", why)
    if t.get("chat") and "resume" in ag.missing_caps(cls, ("resume",), conf):
        return "RESUME_UNSUPPORTED", ag.tr("model.resume_unsupported", lang, label=label)
    return "", ""

def movable(tk, t, name="zcode", coded=False):
    """额度不够时，排着队的任务能不能换给它。主人点头才换，所以不看自动选的前端、风险那几条；能力边界和 /model、失败交接同问 switch_unfit。
    coded=True 返回 (原因码, 原因)：换智能体被拒的机器可读码和 /model、失败交接同一张枚举；不是换家判定的（本来就不是 Claude 在做）原因码是空串，落账时按 CAPABILITY_MISSING 记。"""
    out = lambda code, why: (code, why) if coded else why
    info = ag.profile(tk, name, probe=False) if name in ag.AGENTS else {"usable": False, "why": T('没配 {0}', name)}
    if name != "zcode" or not info.get("configured"): return out(tk.agent_refusal_code(tk, name) if name in ag.AGENTS else "AGENT_NOT_INSTALLED", T('没配 {0}', name))
    if ag.get(tk, t).name != "claude": return out("", T('本来就不是 Claude 在做'))
    if t.get("schedule"): return out("CAPABILITY_MISSING", T('定时任务不换'))
    code, why = ag.switch_unfit(tk, name, t)
    return out(code, why)

def task_agent_availability(tk, repo=None):
    """这个项目现在能用的智能体名字（展示用）：本机可用、没暂停。不看仓库（权限跟成员走），repo 留着兼容调用方。"""
    out = []
    for name, cls in ag.AGENTS.items():
        info = ag.profile(tk, name, probe=False)
        if not info.get("usable") or ag.paused(tk, name): continue
        out.append(info.get("label") or getattr(cls, "label", name))
    return out

def explicit_agent_error(tk, want, repo=None, model="", defer_no_model=False):
    """点名智能体能不能用。能返回 (规范名, 空串)；不能返回 (空串, 给人看的原因和现在可用的)。
    空 agent 是“没点名”，绝不进这里；点名的不可用也不在这里改投别家。只说能力原因：权限跟成员走，不看仓库。
    model 是这次显式指定的模型：可用性按它算；defer_no_model 给成员命令用，没选模型这件交由模型闸门给出怎么指定的回执。"""
    raw = str(want or "").strip()
    name = ag.ALIAS.get(raw.lower())
    if not name:
        avail = T('、').join(ag.task_agent_availability(tk, repo)) or tk.tr("agents.none_available")
        return "", tk.tr("agents.explicit_unknown", name=raw or "empty", avail=avail)
    cls, info = ag.AGENTS.get(name), ag.profile(tk, name, probe=False, assume_model=model)
    bad = ""
    if not cls or (not info.get("usable") and not (defer_no_model and info.get("status") == "no_model")): bad = ag.refusal(info)
    elif ag.paused(tk, name): bad = ag.paused(tk, name)
    if bad:
        avail = T('、').join(ag.task_agent_availability(tk, repo)) or tk.tr("agents.none_available")
        return "", tk.tr("agents.explicit_unavailable", label=info.get("label") or name, why=bad, avail=avail)
    return name, ""
