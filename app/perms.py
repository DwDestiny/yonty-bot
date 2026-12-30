#!/usr/bin/env python3
"""权限请求（#114，4.1）：要主人点头的事统一成一种请求，编号 pN，三个选项：允许一次、总是允许、拒绝。

Input:  tk 是调用方加载的 tasks 模块；ask() 由各处的申请方调（同事派活、同事建定时、读申请、成员项目外权限、动作、动作登记）；
        decide()、tick() 由 bridge 调，执行器表 execs 由 bridge 传入：{类型: fn(tk, 请求, yes, why) -> 说明}
Output: state/perms.json：{"seq", "reqs": [请求], "rules": {主体: [规则]}, "superseded": [被取代的请求]}。请求的状态：pending 等主人、deciding 正在定、executing 执行中（服务中断留下的终态，不再自动执行）、uncertain 结果不确定、failed、allowed、denied、expired（超时自动拒绝并挂起，还能补批）、superseded（被同键新内容取代，只留审计，不能执行）
Pos:    “总是允许”绑在主体上（成员名；主控记“主控”；项目记“项目:短名”，任务取项目外仓库的组织范围跟项目走，合并、改名后按现在的归属找）。
        危险清单见 KINDS；红线由各申请方在 ask 之前拦掉，不进这里
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import errno, hashlib, json, logging, os, re, time, unicodedata

log = logging.getLogger("bridge")


def error_reason(tk, e, where="execution"):
    """执行或落盘异常给主人看的归类原因；异常原文和类名只写服务日志。"""
    raw = str(e) or type(e).__name__
    log.warning("perm %s failed: %s: %s", where, type(e).__name__, raw)
    if getattr(e, "perm_public", False): return raw or tk.tr("perms.err.other")
    low = raw.lower()
    err = getattr(e, "errno", None)
    if isinstance(e, TimeoutError) or type(e).__name__ == "TimeoutExpired" or err == errno.ETIMEDOUT or "timed out" in low or "timeout" in low:
        return tk.tr("perms.err.timeout")
    if isinstance(e, PermissionError) or err in (errno.EACCES, errno.EPERM) or "permission denied" in low or "operation not permitted" in low:
        return tk.tr("perms.err.permission")
    if err in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)) or "no space left" in low or "disk full" in low or "not enough space" in low:
        return tk.tr("perms.err.disk_full")
    return tk.tr("perms.err.other")


KINDS = ("花钱", "对外", "读私密", "不可逆", "改配置", "同事请求", "项目外权限")   # 主人 2026-12-05 定的危险清单（项目外权限是成员范围，单列）
ACT_DANGER = ("花钱", "对外", "读私密", "不可逆", "改配置")   # 动作能声明的危险类别；空 = 不危险，主控这条链直接办
LATE_S = 7 * 86400   # 超时自动拒绝以后，这么久之内主人还能补批
CHOICES = {"once": T('允许一次'), "always": T('总是允许'), "deny": T('拒绝')}
KIND_IDS = {"花钱": "cost", "对外": "external", "读私密": "private_read", "不可逆": "irreversible", "改配置": "config", "同事请求": "coworker", "项目外权限": "outside_project"}


def kind_label(tk, kind):
    """内部危险类别（老状态里仍是中文）写给这个语言的界面看。"""
    ident = KIND_IDS.get(kind)
    return tk.plabel("perm", ident) if ident else kind


def choice_label(tk, choice):
    return tk.plabel("perm_choice", choice)


def canonical(v):
    """权限内容的规范化形状：字典键排序，清单顺序保留（顺序本身可能有意义）；字符串按 Unicode NFC，整数和它的浮点写法（1、1.0）视为相同。"""
    if isinstance(v, str): return unicodedata.normalize("NFC", v)
    if isinstance(v, dict):
        out = {}
        for k in sorted(v, key=str): out[unicodedata.normalize("NFC", str(k))] = canonical(v[k])
        return out
    if isinstance(v, (list, tuple)): return [canonical(x) for x in v]
    if isinstance(v, float) and v.is_integer(): return int(v)
    return v


def content_fp(spec):
    """一份内容的规范化指纹：全仓库判断“是不是同一份内容”只用这一个算法。"""
    return hashlib.sha256(json.dumps(canonical(spec), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def spec_fp(exec_):
    """一条请求要办的内容指纹。只有带 spec 的请求有可核对内容；没有 spec 的老类型返回空串。"""
    spec = (exec_ or {}).get("spec")
    if not isinstance(spec, dict): return ""
    return content_fp(spec)


def fp_of(x):
    return x.get("fp") or spec_fp(x.get("exec") or {})


SUPERSEDED = "superseded"   # 被同键的新内容取代：旧单只留作审计，任何入口都不能再执行
def superseded_text(tk): return tk.tr("perms.superseded")


def _sp(tk): return os.path.join(tk.ROOT, "state", "perms.json")


def _lock(tk): return tk._Lock(_sp(tk) + ".lock")


def load(tk):
    try:
        with open(_sp(tk), encoding="utf-8") as f: d = json.load(f)
    except Exception: d = {}
    d.setdefault("seq", 0); d.setdefault("reqs", []); d.setdefault("rules", {}); d.setdefault("superseded", [])
    moved = [x for x in d["reqs"] if x.get("status") == SUPERSEDED]
    if moved:
        d["superseded"].extend(moved); d["reqs"] = [x for x in d["reqs"] if x.get("status") != SUPERSEDED]
    return d


def save(tk, d):
    os.makedirs(os.path.dirname(_sp(tk)), exist_ok=True)
    sup = [x for x in d["reqs"] if x.get("status") == SUPERSEDED]
    if sup:
        d.setdefault("superseded", []).extend(sup)
        d["superseded"] = sorted(d["superseded"], key=lambda x: x["n"])[-500:]
        d["reqs"] = [x for x in d["reqs"] if x.get("status") != SUPERSEDED]
    live = [x for x in d["reqs"] if x["status"] in ("pending", "deciding", "expired")]
    old = [x for x in d["reqs"] if x not in live][-500:]
    d["reqs"] = sorted(live + old, key=lambda x: x["n"])
    tk.fsio.write_json(_sp(tk), d, 1)


def get(tk, pid):
    d = load(tk)
    return next((x for x in d["reqs"] + d.get("superseded", []) if x["id"] == pid), None)


def find(tk, typ, ref):
    """按执行器类型和原来的编号（gN、mN、短名#N.aK、任务号）找请求，老命令 /approve gN 用。"""
    xs = [x for x in load(tk)["reqs"] if x["exec"]["type"] == typ and str(x["exec"]["ref"]) == str(ref)]
    return xs[-1] if xs else None


def waiting_for(tk, types, ref):
    """某个对象最新一条还能定的权限请求（pending；超时挂起还能补批的 expired 也算）。"""
    types = {types} if isinstance(types, str) else set(types)
    xs = [x for x in load(tk)["reqs"] if x.get("status") in ("pending", "expired")
          and (x.get("exec") or {}).get("type") in types and str((x.get("exec") or {}).get("ref")) == str(ref)]
    return xs[-1] if xs else None


CONTROLLER = "主控"   # “总是允许”的主体：主控，或成员的键
PROJECT = "项目:"   # “总是允许”的主体：项目（取项目外仓库的某个组织路径），后面是批当时的项目短名


def is_project(s):
    return isinstance(s, str) and s.startswith(PROJECT)


def project_subject(tk, project):
    """项目主体的存法：批当时的短名原样记；项目改名、合并不改写规则，找的时候再按现在的归属归过去。没有项目返回空串（这时不能“总是允许”）。"""
    return PROJECT + str(project or "") if project else ""


def project_container(tk, s):
    """项目主体现在归哪个项目：短名已经是别的项目的别名时，就是那个项目。"""
    return tk.members.container_of_name(tk, s[len(PROJECT):]) if is_project(s) else ""


def project_label(tk, name):
    """项目主体给主人看的写法：项目短名；已经并进别的项目的写明并进了谁。"""
    now = tk.members.container_of_name(tk, name)
    return tk.tr("perms.subject_project", name=name) if now == name else tk.tr("perms.subject_project_merged", name=name, now=now)


def subject_label(tk, s, keys=()):
    """主体给人看的写法：“主控”、项目短名，或成员现在的名字；光写名字找不到这个主体时（退场的同名成员、改过名的、档案不在了的）带怎么按内部标识撤销。写法从名字入口出。"""
    if s == CONTROLLER: return tk.plabel("layer", "ctrl")
    if is_project(s): return project_label(tk, s[len(PROJECT):])
    return tk.members.subject_text(tk, s, keys)


def _same_subject(tk, a, b):
    """两个主体是不是同一个：成员、主控按键；项目的旧短名和并进去以后的短名算同一个。"""
    return a == b or (is_project(a) and is_project(b) and project_container(tk, a) == project_container(tk, b))


def _covers(rule, kind, key):
    if rule["kind"] != kind: return False
    if kind == "读私密":   # 路径前缀：规则里的路径要盖住这次要读的每一个路径
        roots = [r for r in rule["key"].split("\n") if r]
        want = [p for p in key.split("\n") if p]
        return bool(want) and all(any(p == r or p.startswith(r.rstrip("/") + "/") for r in roots) for p in want)
    return rule["key"] == key


def rule_for(tk, subject, kind, key, agent=None):
    """这个主体有没有盖得住这次的“总是允许”。读私密的规则还要 Agent 没换过（内容会发给哪家厂商变了就不算）。"""
    if not subject: return None
    for s, rs in load(tk)["rules"].items():
        if not _same_subject(tk, s, subject): continue
        for r in rs:
            if _covers(r, kind, key) and (kind != "读私密" or (r.get("agent") or "claude") == (agent or "claude")): return r
    return None


def act_scope_ok(tk, exec_, to, key):
    """“总是允许”只表示在范围内不用再问。服务代成员执行动作时，先查这个任务当前的有效范围；判不了就当不在范围内。"""
    if (exec_ or {}).get("type") != "act" or not (to or {}).get("task"): return True
    try:
        t = tk.load(int((to or {}).get("task"))) or {}
        es = tk.members.effective_scope(tk._me(), t)
        return not es.get("restricted") or key in (es.get("actions") or [])
    except Exception:
        return False


def merge_scope_ok(tk, exec_, subject, to, key):
    """合并审批的“总是允许”只认 merge_pr.rule_auto_ok：不是 mergepr 的执行器、缺模块、缺函数、抛错或返回非真值都不放行，不写权限状态；
    缺函数或抛错时把原因写进决策日志，不静默吞掉失败。"""
    if not isinstance(exec_, dict) or exec_.get("type") != "mergepr": return False   # 先认执行器，再问 rule_auto_ok：别的执行器不能借合并规则自动放行
    fn = getattr(getattr(tk, "merge_pr", None), "rule_auto_ok", None)
    ok, err = callable(fn), None
    if ok:
        try:
            ok = bool(fn(tk, exec_, subject, to, key))
        except Exception as e:
            ok, err = False, e
    if not callable(fn) or err is not None:
        why = error_reason(tk, err, where="merge_scope") if err is not None else tk.tr("perms.err.other")
        tk.decide(tk.plabel("decision", "perm_rule_skipped", "zh"), subject=subject, category="不可逆", key=str(key)[:200], why=why)
    return ok


def ask(tk, kind, title, lines, exec_, subject="", key="", can_always=True, to=None, ttl_s=None, agent=None, by="", channel=None, _in_lock=False):
    """记一条请求。主体有盖得住的“总是允许”就返回 ("auto", 规则)，由调用方当场照批了办；不然落单等 bridge 发给主人，返回 ("pending", pN)。
    exec_：{"type": 执行器类型, "ref": 原来的编号}；to：超时挂起、补批叫醒的对象 {"task": 编号} 或 {"sender"}（主控的会话）。
    `_in_lock` 只给已按全仓库固定顺序（先 schedule 锁、再 perms 锁）拿着两把锁的调用方。"""
    if kind not in KINDS: kind = "改配置" if kind == "授权" else "对外"   # 认不出的一律当危险的问主人
    can_always = bool(can_always and subject)
    is_mergepr = (exec_ or {}).get("type") == "mergepr"
    fp = spec_fp(exec_)
    if can_always and not is_mergepr:
        r = rule_for(tk, subject, kind, key, agent)
        # 项目的规则按范围认：这个组织路径下换哪个仓库都盖得住，不比内容指纹；别的主体照旧要同一份内容
        if r and (is_project(subject) or (r.get("fp") or "") == fp) and act_scope_ok(tk, exec_, to, key):
            tk.decide(T('权限自动允许'), subject=subject, category=kind, key=key[:200], rule=r.get("pid"), title=title[:200])
            return "auto", r
        if r: tk.decide(tk.plabel("decision", "perm_rule_skipped", "zh"), subject=subject, category=kind, key=key[:200], rule=r.get("pid"), why=tk.plabel("decision", "perm_fingerprint_changed", "zh"))
    ttl = int(ttl_s or float(tk.T.get("approval_hours", 24)) * 3600)
    if _in_lock: return _ask_locked(tk, kind, title, lines, exec_, subject, key, can_always, to, by, channel, agent, fp, ttl)
    with _lock(tk): return _ask_locked(tk, kind, title, lines, exec_, subject, key, can_always, to, by, channel, agent, fp, ttl)


def _ask_locked(tk, kind, title, lines, exec_, subject="", key="", can_always=True, to=None, by="", channel=None, agent=None, fp="", ttl=0):
    """ask 的落盘部分：调用方已经拿着 perms 锁（或显式 _in_lock）。"""
    d = load(tk); d["seq"] += 1
    pid = f"p{d['seq']}"
    d["reqs"].append({"id": pid, "n": d["seq"], "kind": kind, "title": title[:300], "lines": [str(x)[:2000] for x in lines][:30], "exec": exec_,
                      "subject": subject, "key": key, "agent": agent, "can_always": can_always, "to": to or {}, "by": by, "fp": fp,
                      "status": "pending", "ts": time.time(), "ttl": ttl, "notified": False, **({"channel": channel} if channel else {})})
    save(tk, d)
    tk.decide(T('权限请求'), id=pid, category=kind, subject=subject, by=by, title=title[:200])
    return "pending", pid


def _keyed_match(x, typ, source_name, stable_key):
    sp = ((x.get("exec") or {}).get("spec") or {})
    return ((x.get("exec") or {}).get("type") == typ and sp.get("key") == stable_key
            and (sp.get("name") == source_name or sp.get("ref") == source_name))


def ask_keyed(tk, kind, title, lines, exec_, source_name, stable_key, key_spec, subject="", by="", _in_lock=False, gen=None):
    """同一把稳定键的待批请求：同内容不新增；内容变了作废旧单、另开新号，主人批的永远是他看到的那份。
    返回 (created/none/updated, 请求编号)。key_spec 参数保留给调用方做内容判断；指纹以规范化后的 exec.spec 为准。
    gen 是调用方按 keyed.register 登记出来的代次；没传时这里登记（直接调用的旧测试和调用方走同一条逻辑）。
    `_in_lock` 只给已按全仓库固定顺序（先 schedule 锁、再 perms 锁）拿着两把锁的调用方。"""
    ttl = int(float(tk.T.get("approval_hours", 24)) * 3600)
    fp = spec_fp(exec_)
    kw = dict(subject=subject, by=by, ttl=ttl, fp=fp, gen=gen)
    if _in_lock: return _ask_keyed_locked(tk, kind, title, lines, exec_, source_name, stable_key, **kw)
    with _lock(tk): return _ask_keyed_locked(tk, kind, title, lines, exec_, source_name, stable_key, **kw)


def _ask_keyed_locked(tk, kind, title, lines, exec_, source_name, stable_key, subject="", by="", ttl=0, fp="", gen=None):
    d = load(tk)
    typ = exec_.get("type")
    xs = [x for x in d["reqs"] if x.get("status") in ("pending", "expired", "deciding") and _keyed_match(x, typ, source_name, stable_key)]
    if gen is None:
        prior = max(xs, key=lambda x: x.get("n", 0), default=None)
        K = tk._mod("keyed")
        gen = K.register(tk.ROOT, typ, source_name, stable_key, fp,
                         base=max([K.request_generation(x) for x in xs] or [0]),
                         base_fp=fp_of(prior) if prior else None)["generation"]
    same = next((x for x in xs if fp_of(x) == fp), None)
    if same:
        # 规范化后还是同一份内容：请求不另开，但展示换成最后交来的那一份；exec 不换，旧请求绝不改指新交来的临时引用。
        same["title"] = title[:300]
        same["lines"] = [str(v)[:2000] for v in lines][:30]
        same["fp"] = fp
        same["gen"] = int(gen or 0)
        same["stable_key"] = stable_key
        same["keyed_source"] = source_name
        for x in xs:
            if x is not same: _supersede_in(tk, d, x, same["id"])
        save(tk, d)
        return "none", same["id"]
    d["seq"] += 1
    pid = f"p{d['seq']}"
    d["reqs"].append({"id": pid, "n": d["seq"], "kind": kind, "title": title[:300], "lines": [str(v)[:2000] for v in lines][:30], "exec": exec_,
                      "subject": subject, "key": "", "agent": None, "can_always": False, "to": {}, "by": by, "fp": fp, "gen": int(gen or 0), "stable_key": stable_key, "keyed_source": source_name,
                      "status": "pending", "ts": time.time(), "ttl": ttl, "notified": False})
    for x in xs: _supersede_in(tk, d, x, pid)
    save(tk, d)
    tk.decide(tk.plabel("decision", "perm_request", "zh") if not xs else tk.plabel("decision", "perm_request_updated", "zh"), id=pid, category=kind, subject=subject, by=by, title=title[:200],
              **({"replaces": [x["id"] for x in xs]} if xs else {}))
    return ("updated" if xs else "created"), pid


def _supersede_in(tk, d, x, by_pid):
    x["status"] = SUPERSEDED
    x["superseded_by"] = by_pid
    x["superseded_at"] = time.time()
    x["result"] = superseded_text(tk)


def supersede_keyed(tk, typ, source_name, stable_key, by_pid="", _in_lock=False):
    """把这个键下还没定的更新全部作废（同键交回已生效内容时用）。返回被作废的请求副本。"""
    if _in_lock: return _supersede_keyed_locked(tk, typ, source_name, stable_key, by_pid=by_pid)
    with _lock(tk): return _supersede_keyed_locked(tk, typ, source_name, stable_key, by_pid=by_pid)


def _supersede_keyed_locked(tk, typ, source_name, stable_key, by_pid=""):
    out = []
    d = load(tk)
    for x in d["reqs"]:
        if x.get("status") in ("pending", "expired", "deciding") and _keyed_match(x, typ, source_name, stable_key):
            out.append(dict(x)); _supersede_in(tk, d, x, by_pid)
    if out: save(tk, d)
    for x in out: tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=x["id"], why=superseded_text(tk))
    return out


def keyed_source(x):
    """keyed 请求的对象名：schedupd 是定时任务编号。"""
    sp = ((x.get("exec") or {}).get("spec") or {})
    return sp.get("name") or sp.get("ref") or ""


def keyed_current_generation(tk, x):
    """这条 keyed 请求所在这把键的当前代次；不是 keyed 请求返回 None。老请求缺代次按 0。"""
    sp = ((x.get("exec") or {}).get("spec") or {})
    key = sp.get("key") or ""
    if not key: return None
    K = tk._mod("keyed")
    return K.current(tk.ROOT, (x.get("exec") or {}).get("type"), keyed_source(x), key)["generation"]


def keyed_stale(tk, x):
    cur = keyed_current_generation(tk, x)
    return cur is not None and int(x.get("gen") or 0) != cur


def text_of(tk, x, owner="主人"):
    """发给主人的文字版（没开卡片、企业微信、卡片发不出去时用）。"""
    h = tk.present.fmt_duration(x["ttl"], tk.LANG)
    head = tk.tr("perms.text.head", id=x["id"], kind=kind_label(tk, x["kind"]), title=x["title"])
    cmd = lambda verb: tk.present.approval_cmd(verb, x["id"])
    how = (tk.tr("perms.text.how_start", allow=cmd('allow'))
           + (tk.tr("perms.text.how_always", always=cmd('always'), subject=subject_label(tk, x['subject'])) if x["can_always"] else "")
           + tk.tr("perms.text.how_end", deny=cmd('deny'), h=h))
    return "\n".join([head, how] + x["lines"])   # 怎么回放在第二行：长的申请也一眼看到


def _claim(tk, pid, now):
    recover_interrupted(tk, now)
    with _lock(tk):
        d = load(tk)
        x = next((y for y in d["reqs"] + d.get("superseded", []) if y["id"] == pid), None)
        if not x: return None, T('没有 {0} 这条请求。', pid)
        if x["status"] == SUPERSEDED: return None, superseded_text(tk)
        if x["status"] == "deciding": return None, T('{0}{1}，稍等。', pid, tk.present.status_word('perm', x['status'], tk.LANG))
        if x["status"] in ("allowed", "denied"): return None, T('{0}{1}，不用再办。', pid, tk.present.status_word('perm', x['status'], tk.LANG))
        if x["status"] == "executing": return None, tk.tr("perms.executing_reply", pid=pid)
        if x["status"] == "uncertain": return None, tk.tr("perms.uncertain_reply", pid=pid)
        if x["status"] == "failed": return None, tk.tr("perms.already_processed", pid=pid)
        if x["status"] == "expired" and now - x.get("at", x["ts"]) > LATE_S: return None, T('{0} 超时太久了，作废，要的话让它重新申请。', pid)
        was = x["status"]; x["status"] = "deciding"; x["was"] = was; x["claimed"] = now
        save(tk, d)
        return dict(x), ""


def _finish_in(tk, d, pid, **kv):
    """_finish 的锁内部分：更新一条请求并返回 (副本, 是否有改动)。"""
    x = next(y for y in d["reqs"] + d.get("superseded", []) if y["id"] == pid)
    rule = kv.pop("rule", None)
    if x.get("status") == SUPERSEDED and kv.get("status") != SUPERSEDED: return dict(x), False   # 办到一半被新内容取代的，审计状态不再改回去
    x.update(kv)
    if rule: d["rules"].setdefault(x["subject"], []).append(rule)
    return dict(x), True


def _finish(tk, pid, **kv):
    with _lock(tk):
        d = load(tk)
        y, changed = _finish_in(tk, d, pid, **kv)
        if changed: save(tk, d)
        return y


def finish_auto_exec(tk, pid, status, result=""):
    """自动放行已经落到 executing 的合并请求：由实际执行方写终态，只许 executing -> 终态。"""
    if status not in ("allowed", "failed", "superseded", "uncertain"):
        return None
    with _lock(tk):
        d = load(tk)
        x = next((y for y in d["reqs"] + d.get("superseded", []) if y["id"] == pid), None)
        if x is None: return None
        if x.get("status") != "executing": return dict(x)
        now = time.time()
        kv = {"status": status, "result": str(result)[:500], "at": now}
        if status == SUPERSEDED: kv["superseded_at"] = now
        y, _changed = _finish_in(tk, d, pid, **kv)
        save(tk, d)
    if status == "allowed":
        tk.decide(T('权限请求定了'), id=pid, choice=y.get("choice") or "always", by=y.get("decided_by") or "")
    elif status == "failed":
        tk.decide(T('权限请求办失败'), id=pid, why=str(result)[:200])
    elif status == SUPERSEDED:
        tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=pid, by=y.get("decided_by") or "", why=str(result)[:200])
    else:
        tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=pid, why=str(result)[:200])
    return y


def ask_mergepr(tk, kind, title, lines, exec_, subject="", key="", can_always=True, to=None, ttl_s=None, by="", channel=None):
    """合并请求的唯一审批入口：自动放行只走 merge_scope_ok；同 fp 的 pending 复用，其余同 ref/subject 的旧单作废后另开。
    自动放行（executing）同样作废同 ref/subject 的旧单：主人手里不会再留一张点了就重复合入的待批卡。"""
    if kind not in KINDS: kind = "不可逆"
    key = key if isinstance(key, str) else str(key or "")
    to_rec = to or {}
    ttl = int(ttl_s or float(tk.T.get("approval_hours", 24)) * 3600)
    can_always = bool(can_always and subject and not is_project(subject) and key.startswith("merge:"))
    fp = spec_fp(exec_)
    auto = None; outcome = None; sup = []
    with _lock(tk):
        d = load(tk)
        ref = str((exec_ or {}).get("ref"))
        matches = [x for x in d["reqs"] if x.get("status") in ("pending", "expired")
                   and (x.get("exec") or {}).get("type") == "mergepr" and x.get("subject") == subject
                   and str((x.get("exec") or {}).get("ref")) == ref]
        if can_always:
            r = rule_for(tk, subject, kind, key)
            if r and merge_scope_ok(tk, exec_, subject, to, key):
                d["seq"] += 1; pid = f"p{d['seq']}"; now = time.time()
                d["reqs"].append({"id": pid, "n": d["seq"], "kind": kind, "title": title[:300],
                                  "lines": [str(v)[:2000] for v in lines][:30], "exec": exec_, "subject": subject, "key": key,
                                  "agent": None, "can_always": can_always, "to": to_rec, "by": by, "fp": fp, "status": "executing",
                                  "ts": now, "ttl": ttl, "notified": True, "choice": "always",
                                  "decided_by": "rule:" + str(r.get("pid") or ""), "auto_rule": r.get("pid") or "",
                                  "execution_pid": os.getpid(), "executing_at": now,
                                  **({"channel": channel} if channel else {})})
                for x in matches:
                    sup.append(dict(x)); _supersede_in(tk, d, x, pid)
                save(tk, d)
                auto = (pid, r)
        if auto is None:
            same = next((x for x in matches if x.get("status") == "pending" and fp_of(x) == fp), None)
            if same:
                same["title"] = title[:300]; same["lines"] = [str(v)[:2000] for v in lines][:30]
                same["to"] = dict(to or {}); same["fp"] = fp
                for x in matches:
                    if x is not same:
                        sup.append(dict(x)); _supersede_in(tk, d, x, same["id"])
                save(tk, d)
                outcome = ("reuse", same["id"], sup)
            else:
                d["seq"] += 1; pid = f"p{d['seq']}"
                for x in matches:
                    sup.append(dict(x)); _supersede_in(tk, d, x, pid)
                d["reqs"].append({"id": pid, "n": d["seq"], "kind": kind, "title": title[:300],
                                  "lines": [str(v)[:2000] for v in lines][:30], "exec": exec_, "subject": subject, "key": key,
                                  "agent": None, "can_always": can_always, "to": to_rec, "by": by, "fp": fp,
                                  "status": "pending", "ts": time.time(), "ttl": ttl, "notified": False,
                                  **({"channel": channel} if channel else {})})
                save(tk, d)
                outcome = ("pending", pid, sup)
    if auto is not None:
        pid, r = auto
        tk.decide(T('权限自动允许'), subject=subject, category=kind, key=key[:200], rule=r.get("pid"), title=title[:200])
        for x in sup:
            tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=x["id"], why=superseded_text(tk))
        return "auto", {"rule": r, "pid": pid}, sup
    if outcome[0] == "reuse":
        for x in sup:
            tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=x["id"], why=superseded_text(tk))
        tk.decide(tk.plabel("decision", "perm_request_updated", "zh"), id=outcome[1], category=kind, subject=subject, by=by, title=title[:200])
        return "reuse", outcome[1], sup
    for x in sup:
        tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=x["id"], why=superseded_text(tk))
    tk.decide(T('权限请求'), id=outcome[1], category=kind, subject=subject, by=by, title=title[:200])
    return "pending", outcome[1], sup


def recover_interrupted(tk, now=None):
    """服务启动时收回上次进程留下的“执行中”：执行器随旧进程消失，结果不可能再写回，只能按结果不确定处理。返回改写的请求。"""
    now = now or time.time()
    with _lock(tk):
        d = load(tk)
        xs = [x for x in d["reqs"] if x.get("status") == "executing" and x.get("execution_pid") != os.getpid()]
        for x in xs:
            x["status"] = "uncertain"
            x["uncertain_at"] = now
            x["result"] = tk.tr("perms.interrupted_result")
        if xs: save(tk, d)
    for x in xs:
        tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=x["id"], why=tk.tr("perms.interrupted_result"))
    return [dict(x) for x in xs]


def _save_outcome(tk, pid, **kv):
    """执行器已经返回后写结局。写不进去时把请求改写成“结果不确定”并返回不确定原因（回执照实说）；改写也失败就让它抛：盘上已是 executing 终态，不会再执行，错误不能咽下去。"""
    try: return _finish(tk, pid, **kv), ""
    except Exception as e:
        why = tk.tr("perms.result_save_failed", why=error_reason(tk, e, "outcome save"))
        y = _finish(tk, pid, status="uncertain", choice=kv.get("choice"), decided_by=kv.get("decided_by"), at=kv.get("at") or time.time(), result=why[:500])
        return y, why


def decide(tk, pid, choice, by, execs):
    """主人选了。先把请求从等着改成“正在定”（双击只有一个办得成）；真要执行前再把“执行中”落盘。返回 (给主人的话, 请求)。"""
    if choice not in CHOICES: return T('选项只有 {0}。', T('、').join(CHOICES)), None
    now = time.time()
    x, err = _claim(tk, pid, now)
    if not x: return err, None
    if choice == "always" and not x["can_always"]: choice = "once"
    yes = choice != "deny"
    if yes and fp_of(x) != spec_fp(x.get("exec") or {}):
        _finish(tk, pid, status="denied", choice="deny", decided_by=tk.plabel("actor", "service", "zh"), at=now, result=tk.tr("perms.fp_result"))
        tk.decide(tk.plabel("decision", "perm_fingerprint_mismatch", "zh"), id=pid, by=by)
        return tk.tr("perms.fp_reply", pid=pid), None
    if keyed_stale(tk, x):
        y = _finish(tk, pid, status=SUPERSEDED, choice=choice, decided_by=by, at=now, result=superseded_text(tk), superseded_at=now)
        tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=pid, by=by, why="generation")
        return superseded_text(tk), y
    fn = execs.get(x["exec"]["type"])
    if fn and yes:
        try: _finish(tk, pid, status="executing", executing_at=now, execution_pid=os.getpid())
        except Exception as e:
            why_text = error_reason(tk, e, "executing mark save")
            _finish(tk, pid, status=x["was"], result=why_text[:500])   # 还没执行过，写回待批；这也写不进就抛给上面（deciding 到点由 tick 退回），不能装作没发生
            return tk.tr("perms.exec_retry", pid=pid, why=why_text,
                         allow=tk.present.approval_cmd("allow", pid), deny=tk.present.approval_cmd("deny", pid)), None
    if not fn: msg = {"failed": True, "final": True, "msg": tk.tr("perms.executor_missing"), "next": tk.tr("perms.next_resubmit", deny=tk.present.approval_cmd("deny", pid))}
    else:
        try: msg = fn(tk, x, yes, "主人" + CHOICES[choice])
        except Exception as e:
            if keyed_stale(tk, x):
                _finish(tk, pid, status=SUPERSEDED, choice=choice, decided_by=by, at=now, result=superseded_text(tk), superseded_at=now)
                tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=pid, by=by, why="generation")
                return superseded_text(tk), None
            why_text = error_reason(tk, e, "executor")
            y, save_err = _save_outcome(tk, pid, status=x["was"], result=why_text[:500])
            tk.decide(T('权限请求办失败'), id=pid, why=f"{type(e).__name__}: {e}"[:200])
            if save_err:
                tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=pid, why=save_err[:200])
                return tk.tr("perms.exec_uncertain", pid=pid, why=save_err), y
            return tk.tr("perms.exec_retry", pid=pid, why=why_text,
                         allow=tk.present.approval_cmd("allow", pid), deny=tk.present.approval_cmd("deny", pid)), None
    if isinstance(msg, dict) and msg.get("uncertain"):
        why_text = str(msg.get("msg") or tk.tr("perms.unknown_error"))
        y, save_err = _save_outcome(tk, pid, status="uncertain", choice=choice, decided_by=by, at=now, result=why_text[:500])
        tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=pid, why=(save_err or why_text)[:200])
        return tk.tr("perms.exec_uncertain", pid=pid, why=save_err or why_text), y
    if isinstance(msg, dict) and msg.get("failed"):
        why_text = str(msg.get("msg") or tk.tr("perms.unknown_error"))
        y, save_err = _save_outcome(tk, pid, status="failed", choice=choice, decided_by=by, at=now, result=why_text[:500])
        if save_err:
            tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=pid, why=save_err[:200])
            return tk.tr("perms.exec_uncertain", pid=pid, why=save_err), y
        tk.decide(T('权限请求办失败'), id=pid, why=why_text[:200])
        return tk.tr("perms.exec_failed", pid=pid, why=why_text, next=str(msg.get("next") or tk.tr("perms.next_resubmit", deny=tk.present.approval_cmd("deny", pid)))), y
    if isinstance(msg, dict) and msg.get("superseded"):
        y, save_err = _save_outcome(tk, pid, status=SUPERSEDED, choice=choice, decided_by=by, at=now, result=str(msg.get("msg") or superseded_text(tk))[:500], superseded_at=now)
        if save_err:
            tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=pid, why=save_err[:200])
            return tk.tr("perms.exec_uncertain", pid=pid, why=save_err), y
        tk.decide(tk.plabel("decision", "perm_request_withdrawn", "zh"), id=pid, by=by)
        return str(msg.get("msg") or superseded_text(tk)), y
    rule = {"kind": x["kind"], "key": x["key"], "by": by, "at": now, "pid": pid, "agent": x.get("agent"), "fp": fp_of(x)} if choice == "always" else None
    y, save_err = _save_outcome(tk, pid, status="allowed" if yes else "denied", choice=choice, decided_by=by, at=now, result=str(msg)[:500],
                                **({"rule": rule} if rule else {}))
    if save_err:
        tk.decide(tk.plabel("decision", "perm_outcome_uncertain", "zh"), id=pid, why=save_err[:200])
        return tk.tr("perms.exec_uncertain", pid=pid, why=save_err), y
    tk.decide(T('权限请求定了'), id=pid, choice=choice, by=by, late=x["was"] == "expired")
    tail = tk.tr("perms.always_tail", subject=subject_label(tk, x['subject'])) if rule else ""
    return tk.tr("perms.choice_reply", pid=pid, choice=choice_label(tk, choice), msg=msg, tail=tail).strip(), y

def tick(tk, execs, now=None):
    """超时的：自动拒绝并挂起（主人 2026-12-05 定）。执行器按“不批”走；挂起请求方由调用方按返回的请求办。返回这一拍超时的请求。"""
    now = now or time.time()
    out = []
    with _lock(tk):   # 办到一半服务停了：“正在办”超过 10 分钟的退回原来的状态，主人再定一次
        d = load(tk)
        stuck = [y for y in d["reqs"] if y["status"] == "deciding" and now - y.get("claimed", now) > 600]
        for y in stuck:
            if keyed_stale(tk, y): _supersede_in(tk, d, y, "")
            else: y["status"] = y.get("was") or "pending"
        if stuck: save(tk, d)
    for x in [y for y in load(tk)["reqs"] if y["status"] == "pending" and now - y["ts"] > y["ttl"]]:
        c, _ = _claim(tk, x["id"], now)
        if not c: continue
        fn = execs.get(c["exec"]["type"])
        try: msg = fn(tk, c, False, "超时自动拒绝") if fn else ""
        except Exception as e: msg = T('执行器出错：{0}', e)
        out.append(_finish(tk, c["id"], status="expired", at=now, result=str(msg)[:500]))
        tk.decide(T('权限请求超时'), id=c["id"], category=c["kind"], subject=c["subject"])
    return out


def mark_notified(tk, pid, mid=None, how="", channel="", app=""):
    with _lock(tk):
        d = load(tk)
        for x in d["reqs"]:
            if x["id"] == pid:
                x["notified"] = True; x["mid"] = mid; x["how"] = how
                if channel: x["notified_channel"] = channel
                if app: x["notified_app"] = app
        save(tk, d)


def unnotified(tk): return [x for x in load(tk)["reqs"] if x["status"] == "pending" and not x.get("notified")]


def _member_perm_subjects(tk):
    """成员已批项目外权限，按成员键列出来：/perms 的编号接在“总是允许”规则后面。"""
    out = {}
    for key, _ in tk.members.rows(tk):
        rows = tk.members.approved_items(tk, key)
        if rows: out[key] = rows
    return out


def _entries(tk, d=None):
    """/perms 里按主体编号的清单：{主体: [(种类, 条)]}，“总是允许”的规则在前，成员已批的项目外权限在后。列表、收回、缺参数时回的用法都认这一份。"""
    d = d if d is not None else load(tk)
    entries = {}
    for s, rs in d["rules"].items():
        entries.setdefault(project_subject(tk, project_container(tk, s)) if is_project(s) else s, []).extend(("rule", r) for r in rs)
    for s, rows in _member_perm_subjects(tk).items(): entries.setdefault(s, []).extend(("member", r) for r in rows)
    return entries


def _what(tk, typ, r):
    """清单里一条写的是什么：规则写种类、键和当时那条请求的编号；成员已批的项目外权限写种类和值。"""
    return (kind_label(tk, r['kind']) + T('：') + str(_key_text(r)) + T('（') + str(r.get('pid') or '') + T('）') if typ == "rule"
            else tk.tr("perms.member_item", kind=tk.plabel("sched_field", r["kind"]), value=r["shown"]))


def _subject_key(tk, typed):
    """/perms revoke 里写的主体换成键。主控照旧；写的是成员：现在的名字换成键（同名的几位：在岗的那个；退场的、改过名的写 =键）；
    不是成员的（档案被清掉的临时成员留下的规则）照原样找。找不到返回空串。"""
    if typed == CONTROLLER or tk.i18n.canon("layer", typed) == "ctrl": return CONTROLLER   # 英文写法（coordinator、controller）也认
    if typed.casefold().startswith("project:"): typed = PROJECT + typed[len("project:"):]   # 英文写法
    if typed.startswith(PROJECT): return project_subject(tk, typed[len(PROJECT):])   # 和成员同名的项目写 项目:短名
    key = tk.members.resolve(tk, typed)
    if key or tk.members.get(tk, typed): return key   # 成员的名字或键优先；认不准是哪一位（改过名的旧名）照旧返回空串
    if typed in tk.members.pload(tk) or tk.members.container_of_name(tk, typed) != typed: return project_subject(tk, typed)   # 项目短名，含并进来的旧短名
    return typed


def _project_slots(tk, d, subject):
    """一个项目名下的“总是允许”规则实际存在哪些主体名下（批当时记的短名、并进来的旧短名）：返回 [(主体, 下标)]，顺序同 /perms 的编号。"""
    out = []
    for s, rs in d["rules"].items():
        if _same_subject(tk, s, subject): out += [(s, i) for i in range(len(rs))]
    return out


def revoke(tk, subject, n, by):
    """撤一条“总是允许”或一项成员已批的项目外权限。n 从 1 数，按 /perms 里同一个主体的编号；规则在前，已批项目外权限在后。"""
    typed = subject
    subject = _subject_key(tk, typed)
    if not subject: return tk.members.missing(tk, typed)
    if subject != CONTROLLER and not is_project(subject):
        with _lock(tk):
            d = load(tk)
        if subject not in (d.get("rules") or {}) and not tk.members.get(tk, subject) and not tk.members.resolve(tk, typed):
            return revoke_usage(tk, typed)
    rule = None
    with _lock(tk):
        d = load(tk)
        shown = subject_label(tk, subject, d["rules"])
        slots = _project_slots(tk, d, subject) if is_project(subject) else [(subject, i) for i in range(len(d["rules"].get(subject) or []))]
        if 1 <= n <= len(slots):
            s, i = slots[n - 1]
            rule = d["rules"][s].pop(i)
            if not d["rules"][s]: d["rules"].pop(s, None)
            save(tk, d)
    if rule:
        tk.decide(T('撤总是允许'), subject=subject, category=rule["kind"], key=rule["key"][:200], by=by)
        return T('撤了：{0}的“{1}：{2}”，以后同类的又要问你。', shown, kind_label(tk, rule['kind']), _key_text(rule))
    row, _total = tk.members.revoke_approved(tk, subject, n - len(slots), by) if not is_project(subject) and subject != CONTROLLER else (None, 0)
    if row:
        kind = tk.plabel("sched_field", row["kind"])
        return tk.tr("perms.revoke_member_done", subject=shown, kind=kind, value=row["shown"], effect=tk.members.revoked_note(tk, subject, row["kind"]))
    return tk.tr("perms.no_entry", subject=shown, n=n) + "\n" + revoke_usage(tk, typed)


def _key_text(r): return (r["key"] or T('（全部）')).replace("\n", "、")[:120]


def forget_project(tk, project):
    """撤项目时清掉它名下（含并进来的旧短名）的“总是允许”：同名重建的是另一个项目，不能接着用。要在删项目条目之前调，别名才认得出。返回清了几条。"""
    with _lock(tk):
        d = load(tk)
        gone = [s for s in d["rules"] if is_project(s) and project_container(tk, s) == project]
        n = sum(len(d["rules"].pop(s)) for s in gone)
        if gone: save(tk, d)
    return n


def subjects(tk): return list(load(tk)["rules"])


def list_text(tk, now=None):
    now = now or time.time()
    recover_interrupted(tk, now)
    d = load(tk)
    wait = [x for x in d["reqs"] if x["status"] in ("pending", "expired")]
    uncertain = [x for x in d["reqs"] if x["status"] == "uncertain"]
    out = [T('等你定的权限请求：') if wait else T('没有等你定的权限请求。')]
    for x in wait:
        left = x["ttl"] - (now - x["ts"])
        out.append(f"- {x['id']} {kind_label(tk, x['kind'])}" + T('：') + x['title'][:80] + T('（') + (T('还剩 {0}', tk.present.fmt_duration(left, tk.LANG)) if x["status"] == "pending" else T('超时已拒绝并挂起，还能补批')) + T('）'))
    if uncertain:
        out.append(tk.tr("perms.list_uncertain_head"))
        for x in uncertain[-10:]: out.append(tk.tr("perms.list_uncertain_item", pid=x["id"], kind=kind_label(tk, x["kind"]), title=x["title"][:80]))
    return "\n".join(out + _entries_text(tk, _entries(tk, d)))


def _entry_line(tk, shown, i, what): return tk.tr("perms.entry_line", shown=shown, i=i, what=what)


def _entries_text(tk, entries):
    """/perms 里“总是允许的规则和成员已批的项目外权限”那一段，每人每条一行，编号从 1 数。"""
    out = [T('总是允许的规则和成员已批的项目外权限：') if entries else T('还没有总是允许的规则或成员已批的项目外权限。')]
    for s, xs in entries.items():
        shown = subject_label(tk, s, entries)
        for i, (typ, r) in enumerate(xs, 1):
            out.append("- " + _entry_line(tk, shown, i, _what(tk, typ, r)))
    if entries: out.append(T('撤一条：/perms revoke 主体 序号（主体写成员名、主控或项目短名；退场的、改过名的成员写 =键，比如 /perms revoke =Bo 1；和成员同名的项目写 项目:短名）'))
    return out


def revoke_usage(tk, typed=None):
    """/perms revoke 缺参数时当场回的：写法，加上能收回的清单，一行一行跟 /perms 里的一样（编号照着抄就能收回）。
    写了主体的只列它的；写了主体却查不到的，说怎么找人；什么都没有就说没有。不改任何东西。"""
    entries = _entries(tk)
    head = tk.tr("perms.revoke_usage")
    if typed:
        subject = _subject_key(tk, typed)
        if not (subject in entries or subject == CONTROLLER or tk.members.resolve(tk, typed)): return tk.members.missing(tk, typed) + "\n" + head   # 没这个人、名下也没有规则
        twin = project_subject(tk, typed)   # 成员名下没有、同名的项目名下有：列项目的，说清要写 项目:短名，不说“没有能收回的”
        entries = {subject: entries[subject]} if entries.get(subject) else {s: xs for s, xs in entries.items() if twin and _same_subject(tk, s, twin)}
    if not any(entries.values()): return head + "\n" + tk.tr("perms.revoke_none")
    return "\n".join([head, tk.tr("perms.revoke_list_head")] + ["- " + _entry_line(tk, subject_label(tk, s, entries), i, _what(tk, typ, r))
                                                           for s, xs in entries.items() for i, (typ, r) in enumerate(xs, 1)])
