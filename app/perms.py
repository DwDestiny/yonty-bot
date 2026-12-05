#!/usr/bin/env python3
"""权限请求（#114，4.1）：要主人点头的事统一成一种请求，编号 pN，三个选项：允许一次、总是允许、拒绝。

Input:  tk 是调用方加载的 tasks 模块；ask() 由各处的申请方调（同事派活、同事建定时、读申请、成员项目外权限、动作、动作登记）；
        decide()、tick() 由 bridge 调，执行器表 execs 由 bridge 传入：{类型: fn(tk, 请求, yes, why) -> 说明}
Output: state/perms.json：{"seq", "reqs": [请求], "rules": {主体: [规则]}}。请求的状态：pending 等主人、deciding 正在办、allowed、denied、expired（超时自动拒绝并挂起，还能补批）
Pos:    “总是允许”绑在主体上（成员名；主控记“主控”，项目经理记“项目经理:短名”）。危险清单见 KINDS；红线由各申请方在 ask 之前拦掉，不进这里
"""
import json, os, re, time

KINDS = ("花钱", "对外", "读私密", "不可逆", "改配置", "同事请求", "项目外权限")   # 主人 2026-12-05 定的危险清单（项目外权限是成员范围，单列）
ACT_DANGER = ("花钱", "对外", "读私密", "不可逆", "改配置")   # 动作能声明的危险类别；空 = 不危险，主控这条链直接办
LATE_S = 7 * 86400   # 超时自动拒绝以后，这么久之内主人还能补批
CHOICES = {"once": "允许一次", "always": "总是允许", "deny": "拒绝"}


def _sp(tk): return os.path.join(tk.ROOT, "state", "perms.json")


def _lock(tk): return tk._Lock(_sp(tk) + ".lock")


def load(tk):
    try:
        with open(_sp(tk), encoding="utf-8") as f: d = json.load(f)
    except Exception: d = {}
    d.setdefault("seq", 0); d.setdefault("reqs", []); d.setdefault("rules", {})
    return d


def save(tk, d):
    os.makedirs(os.path.dirname(_sp(tk)), exist_ok=True)
    live = [x for x in d["reqs"] if x["status"] in ("pending", "deciding", "expired")]
    old = [x for x in d["reqs"] if x not in live][-500:]
    d["reqs"] = sorted(live + old, key=lambda x: x["n"])
    tk.fsio.write_json(_sp(tk), d, 1)


def get(tk, pid): return next((x for x in load(tk)["reqs"] if x["id"] == pid), None)


def find(tk, typ, ref):
    """按执行器类型和原来的编号（gN、mN、短名#N.aK、任务号）找请求，老命令 /approve gN 用。"""
    xs = [x for x in load(tk)["reqs"] if x["exec"]["type"] == typ and str(x["exec"]["ref"]) == str(ref)]
    return xs[-1] if xs else None


def subject_label(s):
    return "主控" if s == "主控" else f"{s.split(':', 1)[1]} 的项目经理" if s.startswith("项目经理:") else f"成员 {s}"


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
    for r in load(tk)["rules"].get(subject) or []:
        if _covers(r, kind, key) and (kind != "读私密" or (r.get("agent") or "claude") == (agent or "claude")): return r
    return None


def ask(tk, kind, title, lines, exec_, subject="", key="", can_always=True, to=None, ttl_s=None, agent=None, by="", channel=None):
    """记一条请求。主体有盖得住的“总是允许”就返回 ("auto", 规则)，由调用方当场照批了办；不然落单等 bridge 发给主人，返回 ("pending", pN)。
    exec_：{"type": 执行器类型, "ref": 原来的编号}；to：超时挂起、补批叫醒的对象 {"task": 编号} 或 {"sender", "pm"}。"""
    if kind not in KINDS: kind = "改配置" if kind == "授权" else "对外"   # 认不出的一律当危险的问主人
    can_always = bool(can_always and subject)
    if can_always:
        r = rule_for(tk, subject, kind, key, agent)
        if r:
            tk.decide("权限自动允许", subject=subject, category=kind, key=key[:200], rule=r.get("pid"), title=title[:200])
            return "auto", r
    ttl = int(ttl_s or float(tk.T.get("approval_hours", 24)) * 3600)
    with _lock(tk):
        d = load(tk); d["seq"] += 1
        pid = f"p{d['seq']}"
        d["reqs"].append({"id": pid, "n": d["seq"], "kind": kind, "title": title[:300], "lines": [str(x)[:2000] for x in lines][:30], "exec": exec_,
                          "subject": subject, "key": key, "agent": agent, "can_always": can_always, "to": to or {}, "by": by,
                          "status": "pending", "ts": time.time(), "ttl": ttl, "notified": False, **({"channel": channel} if channel else {})})
        save(tk, d)
    tk.decide("权限请求", id=pid, category=kind, subject=subject, by=by, title=title[:200])
    return "pending", pid


def text_of(tk, x, owner="主人"):
    """发给主人的文字版（没开卡片、企业微信、卡片发不出去时用）。"""
    h = max(1, round(x["ttl"] / 3600))
    head = f"【权限请求 {x['id']} · {x['kind']}】{x['title']}"
    how = (f"回 /allow {x['id']} 允许一次" + (f"，/always {x['id']} 总是允许（{subject_label(x['subject'])}以后同类的不再问）" if x["can_always"] else "")
           + f"，/deny {x['id']} 拒绝。{h} 小时内没回自动拒绝并挂起，之后还能补批。")
    return "\n".join([head, how] + x["lines"])   # 怎么回放在第二行：长的申请也一眼看到


def _claim(tk, pid, now):
    with _lock(tk):
        d = load(tk)
        x = next((y for y in d["reqs"] if y["id"] == pid), None)
        if not x: return None, f"没有 {pid} 这条请求。"
        if x["status"] == "deciding": return None, f"{pid} 正在办，稍等。"
        if x["status"] in ("allowed", "denied"): return None, f"{pid} 已经{'允许' if x['status'] == 'allowed' else '拒绝'}过了。"
        if x["status"] == "expired" and now - x.get("at", x["ts"]) > LATE_S: return None, f"{pid} 超时太久了，作废，要的话让它重新申请。"
        was = x["status"]; x["status"] = "deciding"; x["was"] = was; x["claimed"] = now
        save(tk, d)
        return dict(x), ""


def _finish(tk, pid, **kv):
    with _lock(tk):
        d = load(tk)
        x = next(y for y in d["reqs"] if y["id"] == pid)
        rule = kv.pop("rule", None)
        x.update(kv)
        if rule: d["rules"].setdefault(x["subject"], []).append(rule)
        save(tk, d)
        return dict(x)


def decide(tk, pid, choice, by, execs):
    """主人选了。先在锁里把请求从等着改成“正在办”（双击、卡片加文字同时到，只有一个办得成），再调执行器。返回 (给主人的话, 请求)。"""
    if choice not in CHOICES: return f"选项只有 {'、'.join(CHOICES)}。", None
    now = time.time()
    x, err = _claim(tk, pid, now)
    if not x: return err, None
    if choice == "always" and not x["can_always"]: choice = "once"
    yes = choice != "deny"
    fn = execs.get(x["exec"]["type"])
    try: msg = fn(tk, x, yes, "主人" + CHOICES[choice]) if fn else f"{pid} 的执行器 {x['exec']['type']} 不在了"
    except Exception as e:
        _finish(tk, pid, status=x["was"]); tk.decide("权限请求办失败", id=pid, why=f"{type(e).__name__}: {e}"[:200])
        return f"{pid} 没办成（{e or type(e).__name__}），还在等你定。", None
    rule = {"kind": x["kind"], "key": x["key"], "by": by, "at": now, "pid": pid, "agent": x.get("agent")} if choice == "always" else None
    y = _finish(tk, pid, status="allowed" if yes else "denied", choice=choice, decided_by=by, at=now, result=str(msg)[:500],
                **({"rule": rule} if rule else {}))
    tk.decide("权限请求定了", id=pid, choice=choice, by=by, late=x["was"] == "expired")
    tail = f"以后{subject_label(x['subject'])}同类的不再问，/perms 里能撤。" if rule else ""
    return f"{pid} {CHOICES[choice]}。{msg}{tail}".strip(), y


def tick(tk, execs, now=None):
    """超时的：自动拒绝并挂起（主人 2026-12-05 定）。执行器按“不批”走；挂起请求方由调用方按返回的请求办。返回这一拍超时的请求。"""
    now = now or time.time()
    out = []
    with _lock(tk):   # 办到一半服务停了：“正在办”超过 10 分钟的退回原来的状态，主人再定一次
        d = load(tk)
        stuck = [y for y in d["reqs"] if y["status"] == "deciding" and now - y.get("claimed", now) > 600]
        for y in stuck: y["status"] = y.get("was") or "pending"
        if stuck: save(tk, d)
    for x in [y for y in load(tk)["reqs"] if y["status"] == "pending" and now - y["ts"] > y["ttl"]]:
        c, _ = _claim(tk, x["id"], now)
        if not c: continue
        fn = execs.get(c["exec"]["type"])
        try: msg = fn(tk, c, False, "超时自动拒绝") if fn else ""
        except Exception as e: msg = f"执行器出错：{e}"
        out.append(_finish(tk, c["id"], status="expired", at=now, result=str(msg)[:500]))
        tk.decide("权限请求超时", id=c["id"], category=c["kind"], subject=c["subject"])
    return out


def mark_notified(tk, pid, mid=None, how=""):
    with _lock(tk):
        d = load(tk)
        for x in d["reqs"]:
            if x["id"] == pid: x["notified"] = True; x["mid"] = mid; x["how"] = how
        save(tk, d)


def unnotified(tk): return [x for x in load(tk)["reqs"] if x["status"] == "pending" and not x.get("notified")]


def revoke(tk, subject, n, by):
    """撤一条“总是允许”。n 从 1 数。"""
    with _lock(tk):
        d = load(tk)
        rs = d["rules"].get(subject) or []
        if not 1 <= n <= len(rs): return f"{subject_label(subject)}没有第 {n} 条规则。"
        r = rs.pop(n - 1)
        if not rs: d["rules"].pop(subject, None)
        save(tk, d)
    tk.decide("撤总是允许", subject=subject, category=r["kind"], key=r["key"][:200], by=by)
    return f"撤了：{subject_label(subject)}的“{r['kind']}：{_key_text(r)}”，以后同类的又要问你。"


def _key_text(r): return (r["key"] or "（全部）").replace("\n", "、")[:120]


def subjects(tk): return list(load(tk)["rules"])


def list_text(tk, now=None):
    now = now or time.time()
    d = load(tk)
    wait = [x for x in d["reqs"] if x["status"] in ("pending", "expired")]
    out = ["等你定的权限请求：" if wait else "没有等你定的权限请求。"]
    for x in wait:
        left = x["ttl"] - (now - x["ts"])
        out.append(f"- {x['id']} {x['kind']}：{x['title'][:80]}（" + (f"还剩 {max(1, int(left // 60))} 分钟" if x["status"] == "pending" else "超时已拒绝并挂起，还能补批") + "）")
    out.append("总是允许的规则：" if d["rules"] else "还没有总是允许的规则。")
    for s, rs in d["rules"].items():
        for i, r in enumerate(rs, 1): out.append(f"- {subject_label(s)} 第 {i} 条：{r['kind']}：{_key_text(r)}（{r.get('pid') or ''}）")
    if d["rules"]: out.append("撤一条：/perms revoke 主体 序号（主体写成员名、主控，或 项目经理:短名）")
    return "\n".join(out)
