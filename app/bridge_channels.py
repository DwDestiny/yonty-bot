"""通道的底层传输：飞书起 lark-cli（收事件、发消息、表情回应、飞书任务和看板），企业微信起 wecom_gateway.mjs 子进程。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到。
        回复、往会话发、私聊主人的做法在 app/channels/ 的渠道对象里；这里的 reply、wecom_reply 只是一行转发，
        lark、_lark_post、wecom_send、react、unreact 是两个渠道对象调的传输（起子进程和自己起锁的只有这里）
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, queue, re, signal, subprocess, time
br: object   # bridge.py 加载本模块前放进来
retro, tasks, team = br.retro, br.tasks, br.team   # bridge 里一次绑好、不再换的模块

__all__ = ["feishu_transport", "stop_stale_feishu_transport", "feishu_gateway_apps", "feishu_gateway_node", "feishu_gateway_deps_complete", "feishu_gateway_unavailable_reason", "feishu_gateway_available", "feishu_gateway_note_unavailable", "feishu_gateway_note_recovered", "feishu_gateway_running", "feishu_gateway_default_app", "feishu_app_current", "use_feishu_app", "feishu_app_entry", "feishu_app_usable", "feishu_out_app", "feishu_owner_open_id", "feishu_owner_delivery", "feishu_gateway_call", "feishu_gateway_lark", "feishu_app_bot_id", "feishu_gateway_loop", "feishu_gateway_event", "feishu_gateway_receive", "feishu_lark_message_event", "feishu_lark_kind_event", "wecom_message_event", "feishu_gateway_card_update", "lark", "sender_name", "remember_private_name", "react", "delivered_mark", "unreact", "ReactCall", "react_bg", "no_at_all", "reply", "_lark_post", "wecom_send", "wecom_reply", "wecom_event", "wecom_clean_inbox", "wecom_loop", "feishu_loop", "ftask_notify", "ftask_post", "ftask_submit", "ftask_result", "ftask_unplanned", "ftask_text", "cst", "ftask_span", "ftask_meta", "ftask_plan", "board_rows", "board_tick", "ftask_tick", "ftask_loop", "feishu_task_loop"]

def feishu_transport():
    """飞书传输：gateway（默认，一个共享 Node 长连接进程）或 lark-cli（旧的一个事件键一个 consume）。别的写法按 gateway。"""
    mode = ((br.CHANNELS.get(br.channels.FEISHU) or {}).get("transport") or "gateway").strip()
    return mode if mode in ("gateway", "lark-cli") else "gateway"


def _proc_entries():
    """Linux /proc 里的命令行和 cwd，只读。别的平台返回空：切换清场做不成也不影响正常启动。"""
    if os.name != "posix" or not os.path.isdir("/proc"): return []
    rows = []
    for name in os.listdir("/proc"):
        if not name.isdigit(): continue
        pid = int(name)
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f: argv = [x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x]
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError: continue   # 打开后进程刚被收尸会抛 ProcessLookupError；扫 /proc 时读不了就不当本实例进程
        rows.append({"pid": pid, "argv": argv, "cwd": cwd})
    return rows


def _instance_proc(row):
    cwd = row.get("cwd") or ""
    return bool(cwd) and os.path.realpath(cwd) == os.path.realpath(br.ROOT)

def _lark_consumer(row):
    argv = row.get("argv") or []
    names = [os.path.basename(a) for a in argv]
    if "lark-cli" not in names or not _instance_proc(row): return False
    i = names.index("lark-cli")
    rest = argv[i + 1:]
    return len(rest) >= 2 and rest[0] == "event" and rest[1] in ("consume", "_bus")


def _gateway_consumer(row):
    if not _instance_proc(row): return False
    script = os.path.join(br.ROOT, "channels", "feishu_gateway", "gateway.mjs")
    return any(os.path.realpath(a) == os.path.realpath(script) for a in row.get("argv") or [] if a.endswith("gateway.mjs"))


def _pid_running(pid):
    try:
        with open(f"/proc/{pid}/stat") as f: return f.read().split()[2] != "Z"
    except OSError: return False   # stat 打开后进程刚被收尸也是已退出；清场目标已经达到


def stop_stale_feishu_transport(selected):
    """切换传输时清掉另一种接收进程。长连接是集群模式，同一应用两边同时收会随机丢事件；
    只认 cwd 是这个实例目录的进程，先 SIGTERM，2 秒还不退才 SIGKILL。返回清掉的 PID。"""
    victim = _lark_consumer if selected == "gateway" else _gateway_consumer
    pids = [row["pid"] for row in _proc_entries() if victim(row)]
    for pid in pids:
        try: os.kill(pid, signal.SIGTERM)
        except ProcessLookupError: continue
        except OSError as e: br.log.warning("stale %s transport %s stop failed: %s", br.channels.FEISHU, pid, e)
    end = time.time() + 2
    for pid in pids:
        while _pid_running(pid) and time.time() < end: time.sleep(0.05)
        if _pid_running(pid):
            try: os.kill(pid, signal.SIGKILL)
            except ProcessLookupError: pass
            except OSError as e: br.log.warning("stale %s transport %s kill failed: %s", br.channels.FEISHU, pid, e)
    if pids: br.log.warning("stopped stale %s %s transport pids=%s before starting %s", br.channels.FEISHU, "lark-cli" if selected == "gateway" else "gateway", pids, selected)
    return pids


def feishu_gateway_dir():
    return os.path.realpath(os.path.join(br.ROOT, "channels", "feishu_gateway"))


def feishu_gateway_apps(log_errors=True):
    """配置里的全部飞书应用。主应用缺省读实例 state/<渠道>-credentials.json；apps 里每项写 name、app_id 和
    credentials 凭据文件引用（相对路径按实例目录）；app_secret 不明文进 config。凭据只读进内存、经 stdin 给网关，不写日志。"""
    fs = br.CHANNELS.get(br.channels.FEISHU) or {}
    entries = fs.get("apps")
    if entries is None:
        entries = [{"name": "main", "credentials": os.path.join("state", br.channels.FEISHU + "-credentials.json")}]
    elif isinstance(entries, dict):
        entries = [entries]
    out = []
    for i, e in enumerate(entries if isinstance(entries, list) else []):
        if not isinstance(e, dict): continue
        name = str(e.get("name") or ("main" if i == 0 else f"app{i + 1}"))
        app_id, secret, domain = str(e.get("app_id") or ""), "", str(e.get("domain") or e.get("api_base") or fs.get("domain") or fs.get("api_base") or "")   # app_secret 不明文进 config：apps 里写了也不读，只认凭据文件
        cred = str(e.get("credentials") or e.get("credentials_file") or "")
        path = ""
        if cred and not (app_id and secret):
            path = os.path.expanduser(cred)
            if not os.path.isabs(path): path = os.path.join(br.ROOT, path)
            try:
                with open(path, encoding="utf-8") as f: c = json.load(f)
                app_id = app_id or str(c.get("app_id") or "")
                secret = secret or str(c.get("app_secret") or c.get("secret") or "")
                domain = domain or str(c.get("domain") or c.get("api_base") or "")
            except Exception as x:
                if log_errors: br.log.warning("%s gateway credentials %s unreadable at %s: %s", br.channels.FEISHU, name, path, type(x).__name__)
        if app_id and secret:
            out.append({"name": name, "app_id": app_id, "app_secret": secret, **({"domain": domain} if domain else {})})
        elif log_errors:
            where = f" at {path}" if cred and path else ""
            br.log.warning("%s gateway app %s has no usable credentials%s", br.channels.FEISHU, name, where)
    return out


def _node_version():
    """node 的真实路径、--version 输出和错误原因。版本探测失败不是猜一个版本，调用方按不可用处理。"""
    exe = br.tasks.agents._exe("node")
    if not exe: return "", "", "node not found"
    try: r = subprocess.run([exe, "--version"], capture_output=True, text=True)
    except OSError as e: return exe, "", str(e) or type(e).__name__
    if r.returncode: return exe, "", (r.stderr or r.stdout or "exit " + str(r.returncode)).strip()[-200:]
    return exe, (r.stdout or "").strip(), ""


def feishu_gateway_node():
    """能跑网关的 node：找得到，而且主版本至少 18。版本输出读不出来按不能用算。"""
    exe, version, _why = _node_version()
    if not exe: return ""
    cache = getattr(br, "feishu_gw_node_cache", None)
    if cache is None: cache = br.feishu_gw_node_cache = {}
    if exe in cache: return exe if cache[exe] else ""
    m = re.match(r"v(\d+)(?:\.|$)", version)
    ok = bool(m and int(m.group(1)) >= 18)
    cache.update({exe: ok})
    return exe if ok else ""


def _gateway_lock(d):
    """gateway 的 package-lock 内容；读不到或不是合法 JSON 时把原因一起返回，调用方按依赖不完整处理。"""
    try:
        with open(os.path.join(d, "package-lock.json"), encoding="utf-8") as f: return json.load(f), ""
    except (OSError, ValueError) as e: return None, str(e) or type(e).__name__


def feishu_gateway_deps_complete(d):
    """node_modules 依 package-lock 核完整：包里登记的每个生产依赖目录都有 package.json。只看 SDK 目录会把半装的依赖当成可用。"""
    lock, _why = _gateway_lock(d)
    if not isinstance(lock, dict): return False
    keys = [k for k in (lock.get("packages") or {}) if k.startswith("node_modules/")]
    return bool(keys) and all(os.path.isfile(os.path.join(d, k, "package.json")) for k in keys)

def feishu_gateway_unavailable_reason():
    """共享网关为什么用不了：按顺序给第一个原因。返回 (原因键, 细节)；能用返回 ("", "")。
    细节是给人看的路径（凭据应在的路径、网关目录），不是凭据本身；transport 明写 lark-cli 也算一种原因，调用方按需要过滤。"""
    if not br.FEISHU_ON or br.FAKE_ON: return "off", ""
    if br.feishu_transport() != "gateway": return "not-gateway", ""
    if getattr(br, "feishu_gw_fallback", False): return "fallback", ""
    if not br.feishu_gateway_node(): return "no-node", ""
    d = feishu_gateway_dir()
    if not os.path.isfile(os.path.join(d, "gateway.mjs")) or not br.feishu_gateway_deps_complete(d): return "files", d
    if not br.feishu_gateway_apps(log_errors=False):
        entries = (br.CHANNELS.get(br.channels.FEISHU) or {}).get("apps")
        first = entries[0] if isinstance(entries, list) and entries and isinstance(entries[0], dict) else {}
        cred = str(first.get("credentials") or first.get("credentials_file") or os.path.join("state", br.channels.FEISHU + "-credentials.json"))
        path = cred if os.path.isabs(cred) else os.path.join(br.ROOT, cred)
        return "no-credentials", path
    return "", ""


def feishu_gateway_available():
    """这个实例现在能不能用共享网关。依赖没装上、node 太旧、凭据没配齐，或连续急退已经降级，都退回旧的 lark-cli 传输。"""
    return not br.feishu_gateway_unavailable_reason()[0]


def feishu_gateway_note_unavailable():
    """配置要 gateway 但用不了：日志 WARNING 一行带原因；私聊主人一次（幂等键带原因，同一原因不刷屏）。
    transport 明写 lark-cli 时什么都不说——那是主人自己选的。配置/依赖齐了只说明能试，还没验证长连接，不算恢复；
    恢复等主应用 ws_ready 后由 feishu_gateway_note_recovered 清记事并私聊。"""
    if br.feishu_transport() != "gateway": return
    key, detail = br.feishu_gateway_unavailable_reason()
    note_file = os.path.join(br.STATE, br.channels.FEISHU + "-gateway-note.json")   # 已私聊过的原因：重启、升级后同一原因不再私聊；网关恢复后清掉，下次出问题再说
    if not key: return
    if key in ("off", "not-gateway"): return
    reason = tasks.tr(f"gateway.unavailable.{key}", path=detail)
    br.log.warning("%s gateway unavailable, using lark-cli: %s", br.channels.FEISHU, reason)
    if br.load(note_file, {}).get("key") == key: return
    br.save(note_file, {"key": key, "at": time.time()})
    err = None
    try: br.owner_post(br.channels.owner_default(), tasks.tr("gateway.unavailable_dm", reason=reason), key=f"gw-unavailable-{key}")
    except Exception as e: err = e
    if err: br.log.warning("gateway unavailable notice failed: %s", err)


def feishu_gateway_note_recovered():
    """主应用长连接真接上（ws_ready）后：之前记过不可用才清记事并私聊主人一次“已恢复”；没记事不打扰。
    配置/依赖齐了不等于连上：凭据无效或网络不通时 ws_ready 不会来，就不会先报恢复再报急退。"""
    if br.feishu_transport() != "gateway": return
    note_file = os.path.join(br.STATE, br.channels.FEISHU + "-gateway-note.json")
    old = br.load(note_file, {})
    old_key = str(old.get("key") or "") if isinstance(old, dict) else ""
    if not old_key: return
    res, err = None, None
    try: res = br.owner_post(br.channels.owner_default(), tasks.tr("gateway.recovered_dm"), key=f"gw-recovered-{old_key}")
    except Exception as e: err = e
    if err:
        br.log.warning("gateway recovered notice failed: %s", err)
        return False
    if isinstance(res, tuple) and len(res) >= 2: ok = (res[0] is not None) and (res[1] is not False)
    else: ok = res is not False
    if not ok:
        br.log.warning("gateway recovered notice not sent: %s", res)
        return
    cur = br.load(note_file, {})
    if isinstance(cur, dict) and str(cur.get("key") or "") == old_key: br.save(note_file, {})


def feishu_gateway_running():
    p = br.feishu_gw_proc
    return bool(p and p.poll() is None)


def feishu_gateway_default_app():
    fs = br.CHANNELS.get(br.channels.FEISHU) or {}
    entries = fs.get("apps")
    if entries is None: entries = [{"name": "main"}]
    if isinstance(entries, dict): entries = [entries]
    names = [str(x.get("name") or ("main" if i == 0 else f"app{i + 1}")) for i, x in enumerate(entries if isinstance(entries, list) else []) if isinstance(x, dict)]
    return fs.get("default_app") or ("main" if "main" in names else (names[0] if names else ""))


def feishu_app_entry(app):
    """配置 apps 里这个应用那一项；名字缺省规则和网关一致。找不到返回 {}。"""
    app = str(app or "")
    fs = br.CHANNELS.get(br.channels.FEISHU) or {}
    entries = fs.get("apps")
    if entries is None: entries = [{"name": "main"}]
    if isinstance(entries, dict): entries = [entries]
    for i, x in enumerate(entries if isinstance(entries, list) else []):
        if isinstance(x, dict) and str(x.get("name") or ("main" if i == 0 else f"app{i + 1}")) == app: return x
    return {}


def _feishu_owner_cache_path():
    return os.path.join(br.STATE, br.channels.FEISHU + "-owner-open-ids.json")


FEISHU_OWNER_CACHE_TTL = 7 * 86400   # 主人编号缓存 7 天过期：飞书侧换了应用主体、重建应用，缓存再久也不该信


def _feishu_owner_fp(app=""):
    """主人编号缓存认的配置指纹，拼法在 actor.feishu_owner_fp（tasks 认主人用的同一份）。
    有效 app_id 按凭据文件解析后的算：apps 底下换成另一个应用（app_id 变了）缓存即失效。"""
    app_id = ""
    for x in br.feishu_gateway_apps(log_errors=False):
        if x.get("name") == app: app_id = str(x.get("app_id") or ""); break
    return br.actor.feishu_owner_fp(br.CFG, app_id)


def _feishu_owner_hit(row, fp):
    """一条缓存还能不能用：形状对、指纹对得上、没过期。at 坏了当过期：重查一遍，不当命中也不当永久失效。"""
    return br.actor.feishu_owner_cache_hit(row, fp, time.time(), FEISHU_OWNER_CACHE_TTL)


def _feishu_owner_cache():
    d = br.load(_feishu_owner_cache_path(), {})
    return d if isinstance(d, dict) else {}


def _feishu_owner_cache_save(d):
    br.save(_feishu_owner_cache_path(), d)


def _feishu_contact_get(app, user_id, user_id_type):
    """用 app 的租户凭据读一个联系人。返回 (用户对象, 错误)；错误不带凭据。"""
    if not user_id: return None, "empty user id"
    ok, data, err = br.feishu_gateway_call({"op": "contact_get", "app": app, "user_id": user_id, "user_id_type": user_id_type, "strict_app": True}, timeout=10)   # 不改派：查询进行中凭据失效也不能拿回主应用的编号
    if not ok: return None, err or "lookup failed"
    user = (data or {}).get("user") if isinstance(data, dict) else None
    if not isinstance(user, dict) and isinstance(data, dict): user = data
    return user if isinstance(user, dict) else None, "" if isinstance(user, dict) else "empty user"


def _feishu_owner_source(cache):
    """主人的跨应用身份：优先 union_id，其次 user_id。配置里可直接写 owner_union_id/owner_user_id；没写就用主应用按主应用 open_id 查一次并缓存。"""
    union, user_id = str(br.CFG.get("owner_union_id") or ""), str(br.CFG.get("owner_user_id") or "")
    if union or user_id: return {"open_id": br.OWNER_OPEN_ID, "union_id": union, "user_id": user_id}
    fp = _feishu_owner_fp(br.feishu_gateway_default_app())
    old = cache.get("source") if isinstance(cache.get("source"), dict) else {}
    at = old.get("at")
    fresh = isinstance(at, (int, float)) and time.time() - at <= FEISHU_OWNER_CACHE_TTL   # at 坏了当过期，重查
    if old.get("open_id") == br.OWNER_OPEN_ID and (old.get("union_id") or old.get("user_id")) and old.get("fp") == fp and fresh: return dict(old)
    user, err = _feishu_contact_get(br.feishu_gateway_default_app(), br.OWNER_OPEN_ID, "open_id")
    if not user:
        br.log.warning("%s owner identity lookup with main app credentials failed: %s", br.channels.FEISHU, err or "empty user")   # 第一次查询用的是主应用凭据：日志写明是哪个应用查失败
        return None
    out = {"open_id": br.OWNER_OPEN_ID, "union_id": str(user.get("union_id") or ""), "user_id": str(user.get("user_id") or ""), "at": time.time(), "fp": fp}
    if out["union_id"] or out["user_id"]:
        cache["source"] = out
        _feishu_owner_cache_save(cache)
        return out
    return None


def feishu_owner_open_id(app="", lookup=True):
    """主人在某个飞书应用下的 open_id。apps 这项可直接写 owner_open_id；没写时用它的租户凭据按主人的 union_id/user_id 换一次，成功缓存进实例状态。
    主应用永远用顶层 owner_open_id。查不到返回空串：接收侧不能拿主应用编号冒充这个应用下的主人。"""
    app = str(app or "") or br.feishu_gateway_default_app()
    main = br.feishu_gateway_default_app()
    if app == main: return br.OWNER_OPEN_ID
    ent = br.feishu_app_entry(app)
    configured = str(ent.get("owner_open_id") or "")
    if configured: return configured
    cache = _feishu_owner_cache()
    fp = _feishu_owner_fp(app)
    hit = (cache.get("apps") or {}).get(app) if isinstance(cache.get("apps"), dict) else None
    hit = _feishu_owner_hit(hit, fp)
    if hit and hit.get("source_open_id") == br.OWNER_OPEN_ID: return str(hit["open_id"])
    if not lookup or not br.feishu_gateway_running() or not br.feishu_app_usable(app): return ""
    fails = getattr(br, "feishu_owner_lookup_failed", None)
    if fails is None: fails = br.feishu_owner_lookup_failed = {}
    fail = fails.get(app) if isinstance(fails.get(app), dict) else {}
    if fail.get("fp") == fp and time.time() - float(fail.get("at") or 0) < 600: return ""   # 配置变了（指纹不同）立即重查，不等 600 秒
    source = _feishu_owner_source(cache)
    if not source:
        fails[app] = {"at": time.time(), "fp": fp}
        br.log.warning("%s owner identity lookup failed for %s: owner union/user id unavailable (main app query)", br.channels.FEISHU, app)
        return ""
    ident, typ = (source.get("union_id"), "union_id") if source.get("union_id") else (source.get("user_id"), "user_id")
    user, err = _feishu_contact_get(app, ident, typ)
    open_id = str((user or {}).get("open_id") or "")
    if not open_id:
        fails[app] = {"at": time.time(), "fp": fp}
        br.log.warning("%s owner open_id lookup failed for %s: %s", br.channels.FEISHU, app, err or "open_id missing")
        return ""
    fails.pop(app, None)
    apps = cache.setdefault("apps", {})
    apps[app] = {"open_id": open_id, "source_open_id": br.OWNER_OPEN_ID, "at": time.time(), "fp": fp}
    _feishu_owner_cache_save(cache)
    return open_id


def feishu_app_usable(app):
    """这个次要飞书应用现在能不能交给共享网关用：传输是 gateway，而且凭据文件读得出 app_id/secret。主应用是回退目标，始终算可用。"""
    app = str(app or "")
    if not app: return False
    if app == br.feishu_gateway_default_app(): return True
    if br.feishu_transport() != "gateway": return False
    return any(x.get("name") == app for x in br.feishu_gateway_apps(log_errors=False))


def feishu_out_app(app):
    """外发实际该用的应用：绑定的次要应用凭据不可用就回主应用，和配置撤掉一致。"""
    app = str(app or "") or br.feishu_gateway_default_app()
    return app if br.feishu_app_usable(app) else br.feishu_gateway_default_app()


def feishu_owner_delivery(app=""):
    """给主人发东西该用哪个应用、哪个 open_id。次要应用下主人编号查不到时一律回主应用，不能发到错的人。"""
    app = br.feishu_out_app(str(app or "") or br.feishu_app_current())
    main = br.feishu_gateway_default_app()
    if app == main: return main, br.OWNER_OPEN_ID
    open_id = br.feishu_owner_open_id(app)
    return (app, open_id) if open_id else (main, br.OWNER_OPEN_ID)


def feishu_app_current():
    """当前这一线程该用哪个飞书应用外发。处理事件时写成事件来源应用；成员主动回报由调用处临时写成它绑定的应用；都没写用主应用。"""
    return str(getattr(br.TL, "feishu_app", "") or "") or br.feishu_gateway_default_app()


class use_feishu_app:
    """在这一段里把飞书外发切到 app；空串不切。线程本地，事情办完恢复。"""
    def __init__(self, app):
        self.app, self.old, self.active = str(app or ""), "", False
    def __enter__(self):
        if not self.app: return self
        self.old = getattr(br.TL, "feishu_app", "")
        br.TL.feishu_app = self.app
        self.active = True
        return self
    def __exit__(self, exc, val, tb):
        if self.active: br.TL.feishu_app = self.old
        return False


def feishu_app_bot_id(app):
    """这个飞书应用的机器人 open_id。主应用用实例顶层 bot_open_id；别的应用可在 apps 里写 bot_open_id（没写时调用方只能按“有 @”宽判）。"""
    app = str(app or "")
    if not app or app == br.feishu_gateway_default_app(): return br.BOT_OPEN_ID
    entries = ((br.CHANNELS.get(br.channels.FEISHU) or {}).get("apps") or [])
    if isinstance(entries, dict): entries = [entries]
    for x in entries:
        if isinstance(x, dict) and x.get("name") == app: return str(x.get("bot_open_id") or "")
    return ""


def feishu_gateway_call(cmd, timeout=15):
    """给共享网关发一条命令并等结果。返回 (ok, data, error)；进程不在/写不进去是 (False, None, 'not-running')。
    命令带 strict_app 时不许改派主应用：应用不可用直接失败——联系人查询改派会拿到主应用编号写进次要应用的主人缓存。"""
    if br.feishu_transport() != "gateway" or not br.feishu_gateway_running(): return False, None, "not-running"
    with br.feishu_gw_cond:
        seq = br.feishu_gw_seq + 1
        br.feishu_gw_seq = seq
        gid = "py-" + str(seq)
        br.feishu_gw_pending[gid] = time.time()
    cmd = dict(cmd, id=gid)
    cmd.setdefault("app", br.feishu_app_current())
    if cmd.pop("strict_app", False) and str(cmd.get("app") or "") != br.feishu_gateway_default_app() and not br.feishu_app_usable(cmd.get("app")):
        with br.feishu_gw_cond:
            br.feishu_gw_pending.pop(gid, None)
        return False, None, "app-unusable"
    cmd["app"] = br.feishu_out_app(cmd.get("app"))
    try:
        with br.feishu_gw_cond:
            p = br.feishu_gw_proc
            if not p or p.poll() is not None: raise BrokenPipeError("gateway not running")
            p.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n"); p.stdin.flush()
    except Exception as e:
        with br.feishu_gw_cond:
            br.feishu_gw_pending.pop(gid, None)
            br.feishu_gw_cond.notify_all()
        br.log.warning("%s gateway command %s not written: %s", br.channels.FEISHU, cmd.get("op"), e)
        return False, None, "not-running"
    end = time.time() + timeout
    with br.feishu_gw_cond:
        while gid not in br.feishu_gw_results:
            left = end - time.time()
            if left <= 0:
                br.feishu_gw_pending.pop(gid, None)
                return False, None, "timeout"
            br.feishu_gw_cond.wait(left)
        row = br.feishu_gw_results.pop(gid)
    return bool(row.get("ok")), row.get("data"), str(row.get("error") or "")


def _cp(args, rc=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(args, rc, stdout, stderr)


def _content_text(content):
    """飞书消息正文 JSON -> 给主控看的纯文本。lark-cli 旧输出已经解成文字时原样返回。"""
    if content is None: return ""
    if isinstance(content, str):
        try: content = json.loads(content)
        except ValueError: return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str): return content["text"]
        post = content.get("zh_cn") or content.get("en_us") or {}
        parts = []
        for row in post.get("content") or []:
            for x in row if isinstance(row, list) else [row]:
                if isinstance(x, dict): parts.append(str(x.get("text") or x.get("content") or ""))
        if parts: return "".join(parts)
        return json.dumps(content, ensure_ascii=False)
    return str(content)


def _message_shape(m, history=False):
    """开放平台消息对象 -> 旧 lark-cli 归一形状；前文时间是系统本地格式，事件原文仍由调用处保留毫秒。"""
    if not isinstance(m, dict): return {}
    sender = m.get("sender") or {}
    sid = sender.get("id") or (sender.get("sender_id") or {}).get("open_id") or sender.get("open_id") or ""
    body = m.get("body") if isinstance(m.get("body"), dict) else {}
    content = m.get("content", body.get("content"))
    ts = str(m.get("create_time") or "")
    if history and ts.isdigit():
        ts = tasks.tz.strftime_system("%Y-%m-%d %H:%M", int(ts) / 1000)   # 这里是在仿 lark-cli 的机器输入；_ts 也按系统本地时间解析，不能用实例展示时区
    out = dict(m)
    out.update(message_id=m.get("message_id"), chat_id=m.get("chat_id"), chat_type=m.get("chat_type"),
               message_type=m.get("message_type") or m.get("msg_type"), content=_content_text(content), create_time=ts,
               sender={"id": sid, "name": sender.get("name") or sid, "sender_type": sender.get("sender_type") or "user"})
    if isinstance(m.get("mentions"), list):
        mentions = []
        for x in m["mentions"]:
            if not isinstance(x, dict): continue
            mid = x.get("id")
            if isinstance(mid, dict): mid = mid.get("open_id")
            mentions.append({"id": mid or x.get("open_id"), "name": x.get("name") or ""})
        out["mentions"] = mentions
    for k in ("direction", "at", "event_id", "stream_id"): out.pop(k, None)   # 网关内存的记账字段不进旧 lark-cli 形状
    return out


def _messages_result(data, key="items"):
    items = ((data or {}).get(key) or ((data or {}).get("data") or {}).get(key) or [])
    return {"data": {"messages": [_message_shape(x, history=True) for x in items]}}


def _operator_open_id(op):
    """事件里的操作人 open_id：官方菜单事件是 operator.operator_id.open_id；兼容旧抄写（operator.open_id）和字符串形状。"""
    if isinstance(op, str): return op
    if not isinstance(op, dict): return ""
    nested = op.get("operator_id")
    if isinstance(nested, dict) and nested.get("open_id"): return str(nested.get("open_id"))
    if isinstance(nested, str): return nested
    return str(op.get("open_id") or "")


def _post_content(text):
    return {"zh_cn": {"title": "", "content": [[{"tag": "text", "text": text}]]}}


def _after(args, flag):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else ""


def _data_object(args):
    """lark-cli --data 的 JSON 对象；合法 JSON 但是数组、字符串或数字也按调用错误返回说明，不抛 AttributeError。"""
    try: data = json.loads(_after(args, "--data") or "{}")
    except ValueError as e: return None, tasks.tr("gateway.bad_json", error=str(e))
    if not isinstance(data, dict): return None, tasks.tr("gateway.bad_json_object")
    return data, ""


def feishu_gateway_lark(args, stdin=None, timeout=60, app=None):
    """把旧 lark-cli 的发送、回复、表情、取历史折算成共享网关命令。不支持的和网关不在返回 None，由调用处退回 lark-cli。"""
    if br.feishu_transport() != "gateway": return None
    args = list(args or [])
    as_who = _after(args, "--as") or next((a.split("=", 1)[1] for a in args if a.startswith("--as=")), "")
    cmd = None
    if "+messages-send" in args or "+messages-reply" in args:
        reply = "+messages-reply" in args
        msg_type = _after(args, "--msg-type")
        content = _after(args, "--content")
        if not content:
            if stdin is not None: content = _post_content(stdin) if "--markdown" in args else {"text": stdin}
            elif "--text" in args: content = {"text": _after(args, "--text")}
        if not msg_type: msg_type = "post" if "--markdown" in args else "text"
        cmd = {"op": "reply" if reply else "send", "msg_type": msg_type, "content": content}
        if reply:
            cmd["message_id"] = _after(args, "--message-id")
            if "--reply-in-thread" in args: cmd["reply_in_thread"] = True
        else:
            if "--user-id" in args:
                cmd["receive_id"], cmd["receive_id_type"] = _after(args, "--user-id"), "open_id"
            else:
                cmd["receive_id"], cmd["receive_id_type"] = _after(args, "--chat-id"), "chat_id"
        if _after(args, "--idempotency-key"): cmd["uuid"] = _after(args, "--idempotency-key")
    elif args[:3] == ["im", "reactions", "create"] or ("reactions" in args and "create" in args):
        data, why = _data_object(args)
        if why: return _cp(args, 1, "", why)
        reaction = data.get("reaction_type")
        if not isinstance(reaction, dict): return _cp(args, 1, "", tasks.tr("gateway.bad_reaction_type"))
        emoji = reaction.get("emoji_type")
        if not isinstance(emoji, str) or not emoji: return _cp(args, 1, "", tasks.tr("gateway.bad_emoji_type"))
        cmd = {"op": "react", "message_id": _after(args, "--message-id"), "emoji_type": emoji}
    elif len(args) >= 3 and args[0] == "api" and args[1] == "DELETE" and "/reactions/" in args[2]:
        mid, rid = "", ""
        m = re.search(r"/messages/([^/]+)/reactions/([^/?]+)", args[2])
        if m: mid, rid = m.group(1), m.group(2)
        cmd = {"op": "unreact", "message_id": mid, "reaction_id": rid}
    elif "+chat-messages-list" in args or "+threads-messages-list" in args:
        cmd = {"op": "history", "n": int(_after(args, "--page-size") or 30)}
        if "+threads-messages-list" in args: cmd["thread_id"] = _after(args, "--thread")
        else:
            cmd["chat_id"] = _after(args, "--chat-id")
            if cmd["chat_id"]:   # 私聊会话最近见过的消息号带过去：网关内存连续命中就不用起 lark-cli 子进程
                with br.lock:
                    s_sess = br.sessions.get("p2p:" + cmd["chat_id"])
                    ids = list(s_sess.get("ctx_ids") or [])[-10:] if isinstance(s_sess, dict) else []
                ids = [x for x in ids if isinstance(x, str) and x]
                if ids: cmd["since_ids"] = ids
    elif "+messages-mget" in args:
        cmd = {"op": "messages_get", "message_ids": _after(args, "--message-ids")}
    elif len(args) >= 3 and args[0] == "api" and args[1] == "PATCH" and re.fullmatch(r"/open-apis/im/v1/messages/[^/]+", args[2]):
        data, why = _data_object(args)
        if why: return _cp(args, 1, "", why)
        content = data.get("content")
        if not isinstance(content, str): return _cp(args, 1, "", tasks.tr("gateway.bad_content_string"))
        cmd = {"op": "message_update", "message_id": args[2].rsplit("/", 1)[-1], "content": content}
    if cmd is None: return None
    if as_who and as_who != "bot":
        if cmd["op"] not in ("history", "messages_get"): return None   # 网关只用机器人身份；--as user 的发送、下载等照旧走 lark-cli
        cmd["memory_only"] = True   # 用户身份读前文：只吃网关已经看到的内存，不完整就退回 lark-cli 的用户身份 API
    cmd.setdefault("app", str(app or "") or br.feishu_app_current())
    ok, data, err = br.feishu_gateway_call(cmd, timeout=min(max(timeout, 5), 30))
    if err == "not-running":
        if (br.CHANNELS.get(br.channels.FEISHU) or {}).get("gateway_fallback", True): return None
        return _cp(args, 1, "", br.channels.FEISHU + " gateway is not running")
    if not ok:
        br.log.warning("%s gateway %s failed: %s", br.channels.FEISHU, cmd.get("op"), err[:300])
        return _cp(args, 1, "", br.channels.FEISHU + " gateway: " + err[:500])
    if cmd.get("memory_only") and not (data or {}).get("complete"): return None
    if cmd["op"] == "history": return _cp(args, 0, json.dumps(_messages_result(data), ensure_ascii=False), "")
    if cmd["op"] == "messages_get": return _cp(args, 0, json.dumps(_messages_result(data), ensure_ascii=False), "")
    return _cp(args, 0, json.dumps(data or {}, ensure_ascii=False), "")


def feishu_gateway_event(raw):
    """共享网关事件 -> 原来的处理函数认的形状。返回 (种类, 事件)。"""
    typ, app, data = raw.get("event_type"), raw.get("app") or "", raw.get("event") or {}
    if isinstance(data.get("event"), dict): data = data["event"]
    if typ == "im.message.receive_v1":
        m, sender = data.get("message") or {}, data.get("sender") or {}
        sid = (sender.get("sender_id") or {}).get("open_id") or sender.get("id") or ""
        ev = {"channel": br.channels.FEISHU, "feishu_app": app, "message_id": m.get("message_id") or "", "chat_id": m.get("chat_id") or "",
              "chat_type": m.get("chat_type") or "", "sender_id": sid, "sender_type": sender.get("sender_type") or "user",
              "content": _content_text(m.get("content")), "message_type": m.get("message_type") or m.get("msg_type"),
              "create_time": str(m.get("create_time") or ""), "thread_id": m.get("thread_id"), "root_id": m.get("root_id"),
              "reply_to": m.get("parent_id") or m.get("reply_to"), "parent_id": m.get("parent_id")}
        if isinstance(m.get("mentions"), list):
            ev["mentions"] = [{"id": (x.get("id") or {}).get("open_id") if isinstance(x.get("id"), dict) else x.get("id"),
                               "name": x.get("name") or ""} for x in m["mentions"] if isinstance(x, dict)]
        return "message", ev
    if typ == "im.message.recalled_v1":
        ev = {"channel": br.channels.FEISHU, "feishu_app": app, "message_id": data.get("message_id"), "chat_id": data.get("chat_id"),
              "recall_type": data.get("recall_type") or "", "recall_time": str(data.get("recall_time") or "")}
        return "recall", ev
    if typ == "card.action.trigger":
        action = data.get("action") or {}
        value = action.get("value") or {}
        ctx = data.get("context") or {}
        ev = {"channel": br.channels.FEISHU, "feishu_app": app, "event_id": data.get("event_id") or ((data.get("header") or {}).get("event_id")) or "",
              "operator_id": _operator_open_id(data.get("operator")) or data.get("operator_id") or "",
              "chat_id": ctx.get("open_chat_id") or data.get("open_chat_id") or "",
              "message_id": ctx.get("open_message_id") or data.get("open_message_id") or "",
              "action_value": json.dumps(value, ensure_ascii=False, sort_keys=True), "callback_token": data.get("token") or ""}
        if ev["message_id"] and ev["callback_token"]:
            br.FEISHU_CARD_TOKENS[ev["message_id"]] = ev["callback_token"]
            br.FEISHU_CARD_TOKEN_APPS[ev["message_id"]] = app
            while len(br.FEISHU_CARD_TOKENS) > 500:
                old = next(iter(br.FEISHU_CARD_TOKENS))
                br.FEISHU_CARD_TOKENS.pop(old); br.FEISHU_CARD_TOKEN_APPS.pop(old, None)
        return "card", ev
    if typ == "application.bot.menu_v6":
        return "menu", {"channel": br.channels.FEISHU, "feishu_app": app, "event_key": data.get("event_key"), "event_id": data.get("event_id") or "",
                        "operator_id": _operator_open_id(data.get("operator")) or data.get("operator_id") or data.get("operator_open_id") or ""}
    if typ == "task.task.update_user_access_v2":
        return "task", {"event": data, "header": {"app_id": ""}}
    return "unknown", data


def feishu_gateway_complete(raw):
    gid = raw.get("id")
    if not gid: return False
    with br.feishu_gw_cond:
        if gid in br.feishu_gw_pending:
            br.feishu_gw_pending.pop(gid, None)
            br.feishu_gw_results[gid] = {"ok": raw.get("type") == "result" and raw.get("ok", True), "data": raw.get("data"), "error": raw.get("error") or ""}
            br.feishu_gw_cond.notify_all()
            return True
    return False


def _gateway_fallback_to_lark_cli(stopping):
    """共享网关连续急退：这次服务运行内退回旧接收循环，卡片、菜单和任务事件也换回各自的 consume。只给主人报一次。"""
    if getattr(br, "feishu_gw_fallback", False): return
    br.feishu_gw_fallback = True
    br.log.warning("%s gateway fell back to lark-cli after repeated quick exits", br.channels.FEISHU)
    try:   # 记下这次运行期降级：下次重连/重启主应用 ws_ready 后也发一次“已恢复”，不靠启动时的配置检查
        note_file = os.path.join(br.STATE, br.channels.FEISHU + "-gateway-note.json")
        old = br.load(note_file, {})
        old_key = str(old.get("key") or "") if isinstance(old, dict) else ""
        if old_key != "fallback": br.save(note_file, {"key": "fallback", "at": time.time()})
    except Exception as e: br.log.warning("gateway fallback note failed: %s", e)
    try: br.owner_post(br.channels.owner_default(), tasks.tr("gateway.fallback"))
    except Exception: br.log.exception("gateway fallback notice failed")
    try: use_cards = br.channels.known(br.channels.FEISHU).cfg.get("cards", True)
    except Exception: use_cards = True
    if use_cards:
        br.threading.Thread(target=br.card_loop, args=(stopping,), daemon=True).start()
        br.threading.Thread(target=br.menu_loop, args=(stopping,), daemon=True).start()
    br.feishu_loop(stopping)


def _gateway_json_line(line):
    """网关 stdout 的一行 JSON；坏行把原因一起返回，调用方写日志后跳过，不悄悄当没收到。"""
    try: return json.loads(line), ""
    except ValueError as e: return None, str(e) or type(e).__name__


GATEWAY_WS_READY_TIMEOUT = 60   # ready 后主应用还没 ws_ready：网关其实没连上，按一次急退杀掉重试


def gateway_error_log(raw):
    """网关 stdout 的 error 行进服务日志：带应用名；同一副应用连续失败到第 3 次、以后每 10 次升 ERROR，/status 的最近报错数能看见。"""
    app = str(raw.get("app") or "")
    failures = int(raw.get("failures") or 0)
    where = f" app={app}" if app else ""
    msg = str(raw.get("error"))[:300]
    if failures == 3 or (failures >= 10 and failures % 10 == 0):
        br.log.error("%s gateway error%s x%s: %s", br.channels.FEISHU, where, failures, msg)
    else:
        br.log.warning("%s gateway error%s: %s", br.channels.FEISHU, where, msg)


def _entry_exception(what):
    br.log.exception("bad %s event", what)
    return {"status": "error", "reason": "exception"}


def feishu_gateway_receive(raw):
    """共享网关一条 type=event 的真实入口：先录形状，再按事件种类分发。返回入口结果，异常只落成 error，不抛给接收线程。"""
    source = br.channels.event_source(br.channels.FEISHU, "gateway")
    br.record_channel_event(source, raw)
    try:
        kind, ev = br.feishu_gateway_event(raw)
        if kind == "message": return br.dispatch_event(ev)
        if kind == "card":
            br.card_handle(ev); return {"status": "handled", "reason": "card"}
        if kind == "menu":
            br.menu_handle(ev); return {"status": "handled", "reason": "menu"}
        if kind == "recall":
            br.recall(ev.get("message_id"), ev.get("recall_type")); return {"status": "handled", "reason": "recall"}
        if kind == "task":
            if br.FT:
                br.FT.on_event(ev); return {"status": "handled", "reason": "task"}
            return {"status": "skipped", "reason": "no-task-sync"}
        br.log.warning("unknown %s gateway event: %s", br.channels.FEISHU, raw.get("event_type"))
        return {"status": "skipped", "reason": "unknown-gateway-event"}
    except Exception:
        return _entry_exception(source)


def feishu_lark_message_event(raw):
    """lark-cli 的 im.message.receive_v1 一行进服务的真实入口。"""
    source = br.channels.event_source(br.channels.FEISHU, "message")
    br.record_channel_event(source, raw)
    try:
        return br.dispatch_event(dict(raw, channel=br.channels.FEISHU))
    except Exception:
        return _entry_exception(source)


def feishu_lark_kind_event(raw, kind):
    """lark-cli 的卡片、菜单、任务事件入口。kind 只认这三类，别的按明确不收。"""
    kind = str(kind)
    known = set(br.channels.get(br.channels.FEISHU).event_sources().values())
    source = br.channels.event_source(br.channels.FEISHU, kind) if kind in known else ""
    if source: br.record_channel_event(source, raw)
    try:
        if kind == "card": br.card_handle(raw)
        elif kind == "menu": br.menu_handle(raw)
        elif kind == "task":
            if not br.FT: return {"status": "skipped", "reason": "no-task-sync"}
            br.FT.on_event(raw)
        else: return {"status": "skipped", "reason": "unknown-lark-event"}
        return {"status": "handled", "reason": kind}
    except Exception:
        return _entry_exception(source or kind)


def wecom_message_event(raw):
    """企微网关一条 message 的真实入口：先按企微形状归一成中立消息，再进统一 dispatch。"""
    source = br.channels.event_source(br.channels.WECOM, "message")
    br.record_channel_event(source, raw)
    try:
        return br.dispatch_event(br.wecom_event(raw))
    except Exception:
        return _entry_exception(source)


def feishu_gateway_loop(stopping):
    """共享飞书网关常驻：一个 Node 进程连配置里的全部应用；退出就隔一会儿重启。
    stdout 的到达顺序先放进一个 FIFO，唯一处理线程再逐个分发：/cancel、引用回复和入队前的同步分支也按这个顺序，不每条事件开线程。"""
    events = queue.Queue()

    def handle(raw):
        br.feishu_gateway_receive(raw)

    def pump():
        while not stopping.is_set():
            try: raw = events.get(timeout=0.2)
            except queue.Empty: continue
            try: handle(raw)
            finally: events.task_done()

    br.threading.Thread(target=pump, daemon=True).start()
    quick_exits = 0
    while not stopping.is_set():
        apps = br.feishu_gateway_apps()
        node = br.tasks.agents._exe("node")
        script = os.path.join(feishu_gateway_dir(), "gateway.mjs")
        if not apps or not br.feishu_gateway_available():
            br.log.warning("%s gateway not runnable (apps=%s node=%s script=%s deps=%s)", br.channels.FEISHU, bool(apps), bool(node), os.path.isfile(script), br.feishu_gateway_deps_complete(feishu_gateway_dir()))
            stopping.wait(60); continue
        br.stop_stale_feishu_transport("gateway")
        started_at = time.time()
        app_names = [x.get("name") for x in apps]
        main_app = ((br.CHANNELS.get(br.channels.FEISHU) or {}).get("default_app")
                    or ("main" if "main" in app_names else (app_names[0] if app_names else "")))
        p = subprocess.Popen([node, script], cwd=br.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            p.stdin.write(json.dumps({"apps": apps, "main_app": main_app}, ensure_ascii=False) + "\n"); p.stdin.flush()
        except Exception as e:
            br.log.warning("%s gateway config write failed: %s", br.channels.FEISHU, e)
        with br.feishu_gw_cond: br.feishu_gw_proc = p
        br.threading.Thread(target=lambda p=p: [br.log.info("[%s-gw] %s", br.channels.FEISHU, l.rstrip()) for l in p.stderr], daemon=True).start()
        ws_ready = {"main": False, "timeout": False}

        def ws_ready_watchdog(p=p, main_app=main_app, ws_ready=ws_ready):
            end = time.time() + GATEWAY_WS_READY_TIMEOUT
            while not stopping.is_set() and time.time() < end:
                if ws_ready["main"] or p.poll() is not None: return
                time.sleep(0.1)
            if not ws_ready["main"] and p.poll() is None:
                ws_ready["timeout"] = True
                br.log.warning("%s gateway main app %s had no ws_ready within %ss; restarting it", br.channels.FEISHU, main_app, GATEWAY_WS_READY_TIMEOUT)
                try: p.terminate()
                except OSError as e: br.log.warning("%s gateway ws_ready timeout terminate failed: %s", br.channels.FEISHU, e)

        br.threading.Thread(target=ws_ready_watchdog, daemon=True).start()
        for line in p.stdout:
            line = line.strip()
            if not line: continue
            raw, bad_json = _gateway_json_line(line)
            if bad_json:
                br.log.warning("%s gateway bad json line: %s", br.channels.FEISHU, line[:300])
                continue
            typ = raw.get("type")
            if typ in ("result", "error") and feishu_gateway_complete(raw): continue
            if typ == "ready":
                br.log.info("%s gateway ready: %s", br.channels.FEISHU, ",".join(raw.get("apps") or []))
            elif typ == "ws_ready":
                if raw.get("app") == main_app:
                    ws_ready["main"] = True
                    br.CARD_READY["at"] = br.CARD_READY["at"] or time.time(); br.MENU_READY["at"] = br.MENU_READY["at"] or time.time()   # ready 只是进程起了；卡片和菜单能走网关，要等主应用的长连接真接上
                    try: br.kick_stream_close_retry()   # 续跑开工那一下网关可能还没起：接上后把登记着的旧卡补关
                    except Exception: br.log.exception("stream close retry not started")
                    def _notify_recovered():   # 在网关 stdout 读线程里：同步调 owner_post 会等这条线程读回 result，自锁死
                        try: br.feishu_gateway_note_recovered()   # 长连接真接上后才报恢复：刚起进程或凭据错误时不算
                        except Exception: br.log.exception("gateway recovered notice failed")
                    br.threading.Thread(target=_notify_recovered, daemon=True).start()
            elif typ == "error": gateway_error_log(raw)
            elif typ == "event": events.put(raw)
        rc = p.wait()
        with br.feishu_gw_cond:
            for gid in list(br.feishu_gw_pending):
                br.feishu_gw_results[gid] = {"ok": False, "data": None, "error": "gateway exited"}
                br.feishu_gw_pending.pop(gid, None)
            br.feishu_gw_cond.notify_all()
        if br.feishu_gw_proc is p: br.feishu_gw_proc = None
        br.CARD_READY["at"] = 0; br.MENU_READY["at"] = 0
        br.log.warning("%s gateway exited rc=%s", br.channels.FEISHU, rc)
        quick_exits = quick_exits + 1 if ws_ready["timeout"] or time.time() - started_at < 60 else 0   # 没连上被 watchdog 杀掉也算一次；一次活过一分钟且有 ws_ready 才重新数
        if quick_exits >= 3:
            _gateway_fallback_to_lark_cli(stopping)
            return
        stopping.wait(10)


def feishu_gateway_card_update(token, card, app=None):
    """卡片回调后的延时更新：必须走回调 token；调用方拿不到 token 才退回普通消息更新。"""
    ok, data, err = br.feishu_gateway_call({"op": "card_update", "token": token, "card": card, "app": str(app or "") or br.feishu_app_current()}, timeout=10)
    if not ok and err != "not-running": br.log.warning("callback card update failed: %s", err[:300])
    return ok


def lark(args, stdin=None, timeout=60, app=None):
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if fake is not None: return fake._process_lark(args, stdin=stdin, timeout=timeout)
    if br.FAKE_ON:
        return subprocess.CompletedProcess(args, 1, "", getattr(br, "CHANNELS_PROBLEM", ""))   # 半开的假实例失败关闭：真 lark-cli 一次不起
    gw = br.feishu_gateway_lark(args, stdin=stdin, timeout=timeout, app=app)
    if gw is not None: return gw
    r = br.channels.lark_cli(args, stdin=stdin, timeout=timeout)   # 起真 lark-cli 的只有渠道层那一处
    if r.returncode != 0:
        br.log.warning("lark-cli %s failed: %s", args[:3], (r.stdout + r.stderr)[-500:])
    return r


def sender_name(open_id):
    if open_id in br.names: return br.names[open_id]
    name = open_id
    if br.feishu_transport() == "gateway" and br.feishu_gateway_running():
        ok, data, _err = False, None, ""
        try: ok, data, _err = br.feishu_gateway_call({"op": "contact_get", "user_id": open_id, "user_id_type": "open_id", "app": br.feishu_app_current()}, timeout=5)
        except Exception as e: br.log.warning("gateway name lookup failed: %s", e)
        if ok and isinstance(data, dict):
            user = data.get("user") if isinstance(data.get("user"), dict) else data
            v = str(user.get("name") or "").strip()
            if v and v != "null": name = v
    if name == open_id:
        try:   # 机器人身份通常没有通讯录权限，用主人的用户身份只读查名字
            r = br.lark(["contact", "+get-user", "--user-id", open_id, "--as", "user", "--jq", ".data.user.name // .data.name"])
            v = r.stdout.strip().strip('"')
            if r.returncode == 0 and v and v != "null": name = v
        except Exception as e:
            br.log.warning("name lookup failed: %s", e)
    br.names[open_id] = name
    if not re.match(r"^(?:ou|oc|om|on)_", name): br.remember_private_name("people", name)   # 查到的是名字才记；查不到时留下的是编号，不算
    return name


def remember_private_name(kind, *names):
    """把真人、群的名字记进实例的 state/private-names.json：hooks/git_guard.py 判“往公开仓库发帖带私人信息”时从这里取名字。
    只经 fsio 写；读不了、写不了都不挡正事（这次没记上，下次学到名字再记）。名字最多留 2000 个。"""
    path = os.path.join(br.STATE, "private-names.json")
    try:
        rows = br.load(path, {"people": [], "groups": []})
        if not isinstance(rows, dict): rows = {}
        have = [x for x in (rows.get(kind) or []) if isinstance(x, str)]
        before = len(have)
        for x in names:   # 同一次里的重复、已经记过的都不再记
            x = x.strip() if isinstance(x, str) else ""
            if x and x not in have: have.append(x)
        if len(have) == before: return
        rows[kind] = have[:2000]
        br.save(path, rows)
    except Exception: br.log.warning("private names file not updated", exc_info=True)


def react(message_id, emoji=None, app=None):
    with br.use_feishu_app(app):
        r = br.lark(["im", "reactions", "create", "--as", "bot", "--message-id", message_id,
                  "--data", json.dumps({"reaction_type": {"emoji_type": emoji or br.EMOJI}})])
    try: return json.loads(r.stdout)["data"]["reaction_id"]
    except Exception: return None


def delivered_mark(ev):
    """“送到了”的回执：给人发的那条消息加一个表情回应（5.0 规格 13.1），不回文字。渠道不支持表情回应、没有消息 ID、回应没加上，都返回 False，调用方改回文字。"""
    if not br.channels.of(ev).caps.reactions or not ev.get("message_id") or not br.FEISHU_ON: return False
    return bool(br.react(ev["message_id"], br.DELIVERED_EMOJI, app=ev.get("feishu_app")))


def unreact(message_id, reaction_id, app=None):
    if reaction_id:
        with br.use_feishu_app(app):
            br.lark(["api", "DELETE", f"/open-apis/im/v1/messages/{message_id}/reactions/{reaction_id}", "--as", "bot"])


REACT_START_WAIT = 5   # 发这一轮的线程最多等“表情请求交出去了”这么久；等不到也照常往下走


class ReactCall:
    """一次在后台线程里发的“在想”表情。wait() 等请求返回、给 reaction_id（没发成是 None）；off() 等到结果再撤，只撤一次。
    飞书应用是线程本地的（TL.feishu_app）：发这一轮的线程在 here 记下它，带进后台线程，撤的时候也用它。"""

    def __init__(self, message_id):
        self.mid, self.app = message_id, str(getattr(br.TL, "feishu_app", "") or "")
        self.at, self.rid, self.off_done = None, None, False
        self.started, self.done = br.threading.Event(), br.threading.Event()

    def _run(self):
        self.started.set()   # 请求马上交出去：发这一轮的线程只等到这里，不等它返回
        try:
            with br.use_feishu_app(self.app): self.rid = br.react(self.mid)
        except Exception as e:
            br.log.warning("processing reaction for %s failed: %s", self.mid, e)
        finally:
            self.at = time.time()
            self.done.set()

    def wait(self):
        """等请求返回。撤表情、记“收到→表情”之前都要等。返回 reaction_id。"""
        self.done.wait()
        return self.rid

    def off(self):
        """等到结果再撤。这一轮的每条结束路径都会叫它，只撤第一次。"""
        with br.lock:
            first = not self.off_done; self.off_done = True
        if first and self.wait(): br.unreact(self.mid, self.rid, app=self.app)


def react_bg(message_id):
    """“在想”的表情在后台线程里发（2026-12-11 实测这个请求 0.6 秒，原来挡在取前文前面）：请求一交出去这一轮就往下走。
    表情请求仍然先于取前文、起智能体交出去：这里只等后台线程开始发，不等它返回。线程起不来（start 抛错，或者一直没开始发）就当没发成，不挡这一轮，
    撤表情那边也不再等它。"""
    h = br.ReactCall(message_id)
    try:
        br.threading.Thread(target=h._run, daemon=True).start()
        if not h.started.wait(REACT_START_WAIT): h.done.set()   # 等满了还没开始发：不等它了
    except Exception as e:
        br.log.warning("processing reaction thread for %s not started: %s", message_id, e)
        h.done.set()
    return h


def no_at_all(text):
    """不许 @所有人：把 <at user_id="all"> 之类换成普通文字。"""
    return re.sub(r'<at\s+(user_)?ids?\s*=\s*"?all"?\s*>.*?</at>', "@所有人", text)


_OUT_SEQ = {}


def _outbound_seq(turn_id):
    """同一条消息回多次（进度、重写）时给每条一个序号：历史里按 (turnId, msgSeq) 各占一条。"""
    n = _OUT_SEQ.pop(turn_id, 0) + 1
    _OUT_SEQ[turn_id] = n
    if len(_OUT_SEQ) > 512: _OUT_SEQ.pop(next(iter(_OUT_SEQ)), None)
    return n


def record_outbound(ev, text, out_id):
    """真渠道发出去的回复收口到协议历史：只有确实发出去（拿到回执）、对端不是原生 app 渠道时才记。"""
    proto = getattr(br, "PROTO", None)
    if out_id is None or not out_id or proto is None: return
    fn = getattr(proto, "record_outbound", None)
    if not callable(fn): return
    ev = ev or {}
    if ev.get("channel") == br.channels.APP: return   # app 渠道自己发增量、自己记历史
    turn_id = str(ev.get("turn_id") or ev.get("message_id") or "")
    try:
        fn(ev.get("channel") or "", ev.get("proto_target") or ev.get("proto_member") or "coordinator", str(text or ""),
           turn_id, _outbound_seq(turn_id), ev.get("external_ref"), False, "")
    except Exception: br.log.exception("proto outbound record failed")


def reply(ev, text, in_thread, key=None):
    """回复 ev 那条消息，做法由消息来的渠道定（app/channels/）。key：同一条消息要回多次时（长任务的进度）用不同的 key，否则飞书按幂等键去重。"""
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if fake is not None: return fake._process_reply(ev, text, in_thread, key=key)
    if br.FAKE_ON: return False   # 半开的假实例失败关闭：不回真渠道
    out_id = br.channels.of(ev).reply(ev, text, in_thread, key=key)
    try: record_outbound(ev, text, out_id)
    except Exception: br.log.exception("proto outbound hook failed")
    return out_id


def _lark_post(args, text, app=None):
    """发一条飞书消息，返回消息 ID；发出去了但拿不到 ID 返回 None，没发出去返回 False。"""
    with br.use_feishu_app(app):
        r = br.lark(args, stdin=text)
    if getattr(r, "returncode", 0) != 0:   # markdown 失败时退回纯文本
        args = ["--text" if a == "--markdown" else a for a in args]
        text = team.plain_inline(text)
        with br.use_feishu_app(app):
            r = br.lark(args, stdin=text)
    where = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("--message-id", "--chat-id", "--user-id")), "?")
    if getattr(r, "returncode", 0) != 0:   # 发没发出去要在日志里一眼看到（2026-11-28：两次“没回”只能翻会话记录才分清）
        br.log.warning("send to %s failed (%d chars): %s", where, len(text), ((r.stdout or "") + (r.stderr or ""))[-300:]); return False
    try: mid = json.loads(r.stdout)["data"]["message_id"]
    except Exception: mid = None
    br.log.info("sent to %s -> %s (%d chars)", where, mid or "?", len(text))
    return mid


def wecom_send(cmd):
    """给网关发一条指令（thinking / reply / send）。网关没在跑时记日志返回 False，不抛异常。"""
    fake = br.fake_im() if hasattr(br, "fake_im") else None
    if fake is not None: return fake._process_wecom(cmd)
    if br.FAKE_ON: return False   # 半开的假实例失败关闭：不碰真网关
    with br.wecom_lock:
        p = br.wecom_proc
        if not p or p.poll() is not None:
            br.log.warning("gateway not running, drop %s", cmd.get("op")); return False
        try:
            p.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n"); p.stdin.flush()
        except Exception as e:
            br.log.warning("gateway send failed: %s", e); return False
    return True   # 交给网关了；真正发没发出去看日志 wecom sent 行


def wecom_reply(ev, text):
    """按消息来的渠道回复（现在的调用方只有企微消息）；做法在渠道对象里，和 reply(ev, text, False) 一样。"""
    return br.reply(ev, text, False)


def _wecom_private_media(files):
    """主人私聊附件挪进 inbox/private/。os.replace 失败（比如 EXDEV）先原子复制再删源；复制失败、或者删源重试两次仍删不掉，
    都失败关闭：记 warning、删掉刚复制的私密副本、不把它放进返回的文件列表，绝不留下公开 inbox 副本还当安全附件放行。"""
    priv = os.path.join(br.MEDIA_DIR, "private")
    os.makedirs(priv, exist_ok=True)
    moved = []
    for f in files:
        dst = os.path.join(priv, os.path.basename(str(f)))
        try:
            os.replace(f, dst)
        except OSError as e:
            br.log.warning("owner private media replace failed, copying %s: %s", os.path.basename(str(f)), e)
        else:
            moved.append(dst); continue
        try:
            with open(f, "rb") as src:
                with tasks.fsio.atomic_writer(dst, binary=True, mode=0o600) as out:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk: break
                        out.write(chunk)
            deleted = tasks.fsio.remove_under(f, br.MEDIA_DIR, "owner private media source removed after copy")
            if not deleted:
                deleted = tasks.fsio.remove_under(f, br.MEDIA_DIR, "owner private media source removed after copy retry")
            if not deleted:
                br.log.warning("owner private media source still in inbox, dropping private copy: %s", os.path.basename(str(f)))
                if not tasks.fsio.remove_under(dst, br.MEDIA_DIR, "owner private media copied file dropped after source delete failed"):
                    br.log.warning("owner private media copied file still in private: %s", os.path.basename(str(f)))
                continue
            moved.append(dst)
        except Exception as e:   # 复制或换名失败：失败关闭，不留公开路径
            br.log.warning("owner private media move failed, dropping %s: %s", os.path.basename(str(f)), e)
            tasks.fsio.remove_under(f, br.MEDIA_DIR, "owner private media move failed, drop public copy")
    return moved


def wecom_event(raw):
    """网关事件 -> 统一事件格式（字段名和飞书事件对齐，handle 不用区分渠道）。"""
    group = raw.get("chattype") == "group"
    uid = raw.get("userid", "")
    t = int(raw.get("create_time") or 0)
    t = t * 1000 if 0 < t < 10**12 else (t or int(time.time() * 1000))   # 秒或毫秒都转成毫秒
    text = (raw.get("text") or "").strip()
    if group:   # 群消息开头带 “@机器人名”，去掉
        text = re.sub(r"^\s*@" + re.escape(br.NAME) + r"\s*", "", text)
    files = raw.get("files") or []
    if files and not group and br.WECOM["owner_userid"] and uid == br.WECOM["owner_userid"]:
        # 主人私聊发来的附件挪到 inbox/private/，钩子会挡住别的会话去读；挪不过去就失败关闭
        files = _wecom_private_media(files)
    q = raw.get("quote") or {}
    quoted = {"content": q.get("text") or f"[{q.get('msgtype')}]", "sender": {}, "create_time": "", "message_type": q.get("msgtype")} if q else None
    return {"channel": br.channels.WECOM, "message_id": raw.get("msgid"), "chat_type": "group" if group else "p2p",
            "chat_id": raw.get("chatid") if group else uid, "sender_id": uid,
            "sender_name": br.OWNER_NAME if br.WECOM["owner_userid"] and uid == br.WECOM["owner_userid"] else uid,
            "sender_type": "user", "content": text, "message_type": raw.get("msgtype"), "create_time": str(t),
            "files": files, "quoted": quoted}


def wecom_clean_inbox():
    for d in (br.MEDIA_DIR, os.path.join(br.MEDIA_DIR, "private")):
        try:
            for f in os.listdir(d):
                p = os.path.join(d, f)
                if os.path.isfile(p) and time.time() - os.path.getmtime(p) > 3 * 86400: os.remove(p)
        except FileNotFoundError: pass


def wecom_loop(stopping):
    """长连接网关常驻；退出就隔一会儿重启。被别处的新连接挤下线（退出码 3）时等久一点，免得两边互相挤。"""
    gw = os.path.join(br.ROOT, "wecom_gateway.mjs")
    while not stopping.is_set():
        br.wecom_clean_inbox()
        env = dict(os.environ, FCB_WECOM_CREDENTIALS=br.X(br.WECOM["credentials"]), FCB_WECOM_MEDIA_DIR=br.MEDIA_DIR)
        p = subprocess.Popen(["node", gw], cwd=br.ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        with br.wecom_lock: br.wecom_proc = p
        br.threading.Thread(target=lambda: [br.log.info("%s", l.rstrip()) for l in p.stderr], daemon=True).start()
        for line in p.stdout:
            try: raw = json.loads(line)
            except Exception: continue
            if raw.get("type") == "ready": br.log.info("gateway ready")
            elif raw.get("type") == "sent":
                try: br.wecom_sent(raw)
                except Exception: br.log.exception("bad gateway sent: %s", line[:300])
            elif raw.get("type") == "message":
                br.wecom_message_event(raw)
        rc = p.wait()
        br.log.warning("gateway exited rc=%s", rc)
        stopping.wait(300 if rc == 3 else 10)


def feishu_loop(stopping):
    while not stopping.is_set():
        # stdin 用管道保持打开：lark-cli 在不限时运行时把 stdin EOF 当退出信号
        br.stop_stale_feishu_transport("lark-cli")
        p = subprocess.Popen(["lark-cli", "event", "consume", "im.message.receive_v1", "--as", "bot"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=br.channels.lark_env())
        br.feishu_proc = p
        br.threading.Thread(target=lambda: [br.log.info("[lark] %s", l.rstrip()) for l in p.stderr], daemon=True).start()
        for line in p.stdout:
            line = line.strip()
            if not line: continue
            try: br.feishu_lark_message_event(json.loads(line))
            except Exception: br.log.exception("bad event: %s", line[:300])
        rc = p.wait()
        br.log.warning("lark-cli exited rc=%s", rc)
        stopping.wait(10)


def ftask_notify(text):
    r = br.lark(["im", "+messages-send", "--as", "bot", "--user-id", br.OWNER_OPEN_ID, "--text", br.no_at_all(text)])
    try: d = json.loads(r.stdout)["data"]; return d.get("message_id"), d.get("chat_id")
    except Exception: return None, None


def ftask_post(chat, body, key):
    """发一行任务链接，返回消息 ID，没成返回空。"""
    body = json.dumps(body, ensure_ascii=False)
    r = br.lark(["im", "+messages-send", "--as", "bot", "--chat-id", chat, "--msg-type", "post", "--content", body, "--idempotency-key", ("ftc-" + key)[:50]])
    try: mid = json.loads(r.stdout)["data"]["message_id"]
    except Exception: return ""
    with br.lock: s = br.sessions.get("p2p:" + chat)
    if s is not None: br.mark_seen(s, [mid])   # 主控有看板，不用从前文里再读
    return mid


def ftask_submit(guid, mid, chat, text):
    ev = {"channel": br.channels.FEISHU, "message_id": mid, "chat_id": chat, "chat_type": "p2p", "sender_id": br.OWNER_OPEN_ID, "sender_type": "user", "sender_name": br.OWNER_NAME,
          "content": text, "create_time": str(int(time.time() * 1000)), "ftask": guid, "no_route": True}
    br.enqueue(br.session_key(ev), ev)


def ftask_result(t):
    e = [x["text"] for x in tasks.events(t["id"]) if x["kind"] in ("done", "failed", "lost")]
    return br.short(tasks.gate.SECRET_RE.sub(r"\1***", e[-1]), 600) if e else ""


def ftask_unplanned(t, pool=None):
    """方案里还有没派出去的活。pool 是这一轮已经读好的全部任务（#119：原来每条活重读一遍全部任务）。"""
    p = team.plan_of(t.get("project"), t["plan"]) if t.get("plan") else None
    if not p or p.get("dropped"): return False
    have = {x["title"] for x in (tasks.plan_pool(t.get("project"), t["plan"]) if pool is None else pool) if x.get("plan") == t["plan"]}
    return any(i not in have for i in p["items"])


def ftask_text(t):
    """同步出去的飞书任务的标题和说明：方案用方案的任务单，单个任务用任务书开头。"""
    if t.get("plan"): return f"{t.get('project')} · {t['plan']}", (team.plan_of(t.get("project"), t["plan"]) or {}).get("text", "")
    return f"{tasks.ref(t)} {t['title']}", br.short(t.get("brief") or "", 800)


def cst(ts): return tasks.tz.strftime("%m-%d %H:%M", br.CFG, ts) if ts else ""


def ftask_span(t):
    """任务真正的开始、结束时间：看事件；还没结束的结束时间是 0。"""
    evs = tasks.events(t["id"])
    if not t.get("turn") and t["status"] in tasks.ACTIVE + ("pending",) and not any(e["kind"] == "start" for e in evs): return 0, 0   # 还没开工
    start = next((e["ts"] for e in evs if e["kind"] == "start" and e.get("ts")), 0) or t.get("started") or t.get("launched") or t.get("created") or 0
    if t["status"] in tasks.ACTIVE + ("pending",): return start, 0
    end = next((e["ts"] for e in reversed(evs) if e["kind"] in ("done", "failed", "lost") and e.get("ts")), 0) or t.get("finished") or t.get("updated") or 0
    return start, max(start, end)


def ftask_meta(ts, sub=False):
    """飞书任务里能给的字段：说明、开始结束时间、自定义字段。sub：子任务，说明用它自己的任务书，不重复整个方案。"""
    spans = [br.ftask_span(t) for t in ts]
    start, live = min((s for s, _ in spans if s), default=0), any(not e for _, e in spans)
    end = 0 if live else max(e for _, e in spans)
    cost, models = sum(t.get("cost") or 0 for t in ts), list(dict.fromkeys(tasks.model_label(t) for t in ts))
    mrs = list(dict.fromkeys(u for t in ts for e in tasks.events(t["id"]) if e["kind"] == "done" for u in br.MR_URL.findall(e["text"])))
    t0, mins_ = ts[0], int(((end or time.time()) - start) / 60) if start else 0
    plan = team.plan_of(t0.get("project"), t0["plan"]) if t0.get("plan") else None
    who = list(dict.fromkeys(tasks.members.name_of(tasks._me(), t["member"]) for t in ts if t.get("member")))   # 任务记的是成员的键，这里要名字
    lines = [T('项目：{0}', t0.get('project')) + (T('\u3000方案：{0}', t0['plan']) if t0.get("plan") else "") + (T('\u3000成员：{0}', T('、').join(who)) if who else ""), T('派活人：{0}', t0['requester'].get('name')),
             T('时间（{0}）：', tasks.tz.label(br.CFG, tasks.LANG)) + (T('{0} 开始', br.cst(start)) if start else T('还没开工')) + (T('，{0} 结束，共 {1} 分钟', br.cst(end), mins_) if end else T('，还在进行') if start else ""),
             T('模型：{0}', T('、').join(models)), T('花费：{0} 美元当量', f"{cost:.2f}"), T('仓库：{0}\u3000目标分支：{1}', os.path.basename(t0.get('repo') or ''), t0.get('target') or (t0.get('base') or '').split('/', 1)[-1] or '默认')]
    if mrs: lines.append(T('合并请求：') + " ".join(mrs[:5]))
    lines += ["", T('任务：')] + [f"{tasks.ref(t)} {tasks.LABEL.get(t['status'], t['status'])}　{t['title']}　{br.cst(s)}" + (f"–{br.cst(e)}" if e else "") + (f"　{t['branch']}" if t.get("branch") else "") for t, (s, e) in zip(ts, spans)]
    body = (not sub and (plan or {}).get("text")) or t0.get("brief") or ""
    desc = "\n".join(lines) + ("\n\n" + br.short(body, 1200) if body else "")
    return {"start": start, "end": end, "desc": tasks.gate.SECRET_RE.sub(r"\1***", desc),
            "custom": {"项目": t0.get("project") or "", "模型": T('、').join(models), "花费（美元当量）": float(cost), "用时（分钟）": float(mins_), "任务数": f"{sum(t['status'] == 'done' for t in ts)}/{len(ts)}", "合并请求": " ".join(mrs[:5]),
                       "成员": T('、').join(dict.fromkeys(tasks.members.name_of(tasks._me(), t["member"]) for t in ts if t.get("member")))}}


def ftask_plan(ts):
    """这一批的全部任务：[(标题, 状态, 短名#N, 任务)]。按方案的任务单来，没派的也列；同标题取最新一个。"""
    t0 = ts[0]
    if not t0.get("plan"): return []
    items = list((team.plan_of(t0.get("project"), t0["plan"]) or {}).get("items") or [])
    by = {t["title"]: t for t in sorted((x for x in tasks.plan_pool(t0.get("project"), t0["plan"]) if x.get("plan") == t0["plan"]), key=lambda x: x["id"])}
    cut = team.dropped(t0.get("project"), t0["plan"])
    if cut: items = [i for i in items if i in by]
    def state(t):
        if not t: return tasks.plabel("board_outcome", "unassigned")
        s = t["status"]
        if cut and s in ("failed", "lost"): return tasks.plabel("board_outcome", "dropped")
        if tasks.is_held(t) and s in tasks.ACTIVE: return tasks.plabel("board_outcome", "held")
        if s == "done": return tasks.plabel("board_outcome", "done") if tasks.accepted(t) else T('待验收')
        if s in ("failed", "lost"): return tasks.plabel("board_outcome", "not_done")
        if s in ("approved", "pending"): return tasks.plabel("board_outcome", "queued")
        return {"running": T('进行中'), "waiting": T('等答复')}.get(s, T('已取消'))
    return [(i, state(by.get(i)), tasks.ref(by[i]) if i in by else "", by.get(i)) for i in items + [k for k in by if k not in items]]


def board_rows():
    """仪表盘每个任务一行。行缓存跟着任务索引走：第一次同步看全部终态，稳态只重算未结束和这轮变过的；返工原因标签变了才全量重算一次。"""
    rows = br.BOARD_ROWS
    if rows is None: rows = br.BOARD_ROWS = {}
    br.BOARD.labels = labels = br.load(br.RETRO_LABELS, {})
    lsig = len(labels)
    if br.BOARD_LABEL_N != lsig:
        br.BOARD_LABEL_N = lsig
        br.BOARD.cache = {}
        rows.clear()
        pool = tasks.indexed_tasks()   # 返工原因标注变了：行里的复盘字段全变，低频全量重算一次
    else: pool = tasks.round_tasks()
    out = {}
    for t in pool:
        if tasks.is_need_root(t): continue   # 需求根只存需求，不是一件活
        key = (len([k for k in br.BOARD.labels if k.startswith(f"{t['id']}:")]), t["status"], t.get("updated"), t.get("cost"), tasks.is_held(t))
        live = t["status"] not in ("done", "failed", "lost", "cancelled", "rejected", "expired")
        hit = br.BOARD.cache.get(t["id"])
        if hit and hit[0] == key and not live:
            rows[t["id"]] = out[t["id"]] = hit[1]; continue
        s, e = br.ftask_span(t)
        if tasks.is_held(t) and live: st = tasks.plabel("board_outcome", "held")
        elif t["status"] == "done": st = tasks.plabel("board_outcome", "done")
        elif t["status"] in ("failed", "lost"): st = tasks.plabel("board_outcome", "not_done")
        elif t["status"] in ("cancelled", "rejected", "expired"): st = T('已取消')
        elif t["status"] == "running": st = T('进行中')
        elif t["status"] == "waiting": st = T('等你答复')
        else: st = tasks.plabel("board_outcome", "queued")
        stamp = lambda x: tasks.tz.strftime("%Y-%m-%d %H:%M", br.CFG, x) if x else None
        mrs = list(dict.fromkeys(u for x in tasks.events(t["id"]) if x["kind"] == "done" for u in br.MR_URL.findall(x["text"])))
        row = {"任务ID": t["id"], "任务": tasks.gate.SECRET_RE.sub(r"\1***", f"{tasks.ref(t)} {t['title']}")[:200], "项目": t.get("project") or T('（无）'), "状态": [st],
               "模型": t.get("model") or "默认", "角色": t.get("role") or T('（无）'), "方案": t.get("plan") or "", "开始": stamp(s), "结束": stamp(e),
               "完成日": tasks.tz.strftime("%m-%d", br.CFG, e) if e and t["status"] == "done" else "",
               "花费（美元当量）": round(t.get("cost") or 0, 2), "用时（分钟）": int((e - s) / 60) if e and s else None, "合并请求": " ".join(mrs[:5])}
        if ((br.CFG.get("feishu_tasks") or {}).get("board") or {}).get("retro"):
            f = retro.facts(t, tasks.events(t["id"]), tasks.inbox_items(t["id"]), "" if live else os.path.join(tasks.tdir(t["id"]), "stream.log"), br.BOARD.labels)
            row.update({"思考": t.get("effort") or "默认", "轮数": f["rounds"], "返工轮数": f["redo"], "验证没过": f["verify_fails"], "提问次数": f["questions"], "执行分钟": f["run_min"],
                        "返工原因": T('、').join(f["causes"]), "一次过": ("是" if f["clean"] else "否") if t["status"] in ("done", "failed", "lost") else ""})
        br.BOARD.cache[t["id"]] = (key, row); rows[t["id"]] = out[t["id"]] = row
    return out   # Board.tick 只核这一拍给的行；终态行没变时不参与每轮 diff


def board_tick():
    c = (br.CFG.get("feishu_tasks") or {}).get("board") or {}
    if not (c.get("base") and c.get("table")): return
    if br.BOARD is None: br.BOARD = br._mod("feishu_tasks").Board(br.lark, c["base"], c["table"], br.log); br.BOARD.cache = {}
    br.BOARD.tick(br.board_rows)


def ftask_tick():
    """飞书任务/看板同步一拍。生产循环已经带快照；直接调用时自己补同一张。"""
    if tasks.in_round(): return _ftask_tick()
    with tasks.snapshot("ftask"): return _ftask_tick()


def _ftask_tick():
    br.board_tick()
    if not br.FT: return
    pool = tasks.round_tasks()
    br.FT.tick(pool, lambda t: tasks.gate_text(t) or tasks.LABEL.get(t["status"], t["status"]), tasks.ref, br.ftask_result, br.ftask_unplanned,
                   br.owner_dm_task, br.ftask_text, lambda t: [e["text"] for e in tasks.events(t["id"]) if e["kind"] == "progress"], br.ftask_meta, br.ftask_plan, team.left_over,
                   full=lambda k: tasks.plan_pool(*k.split("/", 1)) if "/" in k else tasks.ids_pool([int(k[1:])]) if k[1:].isdigit() else [])   # 汇总按整组算：终态任务从内存索引补（方案走副索引，单个任务按编号），不扫盘，每拍成本不随已结束总数


def ftask_loop(stopping):
    """单独一个线程写飞书：网络慢不拖住任务调度。"""
    while not stopping.wait(5):
        try:
            with tasks.snapshot("ftask"):   # 一轮一份任务视图：看板第一次同步看全部终态，之后只看未结束和变过的
                br.ftask_tick()
        except Exception: br.log.exception("task sync failed")   # 取不了快照也是同步失败：记下，下一轮再试


def feishu_task_loop(stopping):
    """注册成任务智能体，收任务事件。权限没开通就每 10 分钟再试，开通了不用重启。"""
    ft, last = br._mod("feishu_tasks").FeishuTasks(br.lark, br.OWNER_OPEN_ID, os.path.join(br.STATE, "feishu_tasks.json"), br.save, br.log, br.ftask_notify, br.ftask_submit, br.ftask_post,
                                                        lambda o: br.channels.has_ext(o, "task_sync"), tasks.tr, cont=lambda t: tasks.members.container_of_task(tasks._me(), t)), ""   # 任务的来源在同步飞书任务的渠道上（渠道扩展）才往它的会话发
    br.threading.Thread(target=br.ftask_loop, args=(stopping,), daemon=True).start()
    while not stopping.is_set():
        try: ft.register()
        except Exception as e:
            why = re.sub(r"\d{6,}\w*", "", str(e))
            if why != last: br.log.warning("tasks not ready: %s", str(e)[:300]); last = why
            stopping.wait(600); continue
        br.FT = ft
        if br.feishu_gateway_available():
            while br.feishu_gateway_available() and not stopping.wait(5): pass   # 注册和写回照常；任务事件由共享网关分发给 br.FT。网关中途降级时马上换回旧 consume
            if br.feishu_gateway_available(): continue
        br.stop_stale_feishu_transport("lark-cli")
        p = br.ftask_proc = subprocess.Popen(["lark-cli", "event", "consume", "task.task.update_user_access_v2", "--as", "bot"],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=br.channels.lark_env())
        br.threading.Thread(target=lambda p=p: [br.log.info("[lark-task] %s", l.rstrip()) for l in p.stderr], daemon=True).start()
        for line in p.stdout:
            if not line.strip(): continue
            try: br.feishu_lark_kind_event(json.loads(line), "task")
            except Exception: br.log.exception("bad task event: %s", line[:300])
        br.log.warning("task events exited rc=%s", p.wait())
        stopping.wait(120)
