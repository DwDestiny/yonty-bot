"""测试用：把老写法的标记（3.24 以前写进回复的 [派活]、[转交]、[任务指令] 这些）翻成命令记录（3.25 起的 tasks.py 命令）。

Input:  假模型的回复文字；是不是项目经理那一轮；bridge 模块（拿操作表、模型、角色名单）
Output: translate() 返回 (给人的话, [记录 dict])，记录能过 rec_layer、rec_check；lines() 返回给人的话加记录行（直接喂给管线函数的测试用）
Pos:    3.27 删了服务里的文字解析，测试里假模型照老写法写的脚本由这里翻成命令，测的是命令那条路。认不出的标记行直接报错，不悄悄放过
"""
import re

HEAD = re.compile(r"^\s*\[(转交|派活|方案|任务指令|处置|改验证|取消任务|改依赖|挂起|撤方案|停|继续|定时|看板|交接|处理掉|不是我的|投递\s+\S+\s+\S+?)\](.*)$")
CLOSE = re.compile(r"^\s*\[/(派活|方案|任务指令|投递)\]\s*$")
ANY = re.compile(r"^\s*\[(?!不回\]|收到 |存疑 |下次 |/)[^\]\s][^\]]*\]")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})\w*\s*$")
FIELD = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?([^\s:：*]+)(?:\*\*)?\s*[:：]\s*(.*)$")
DISPATCH = {"仓库": "repo", "方案": "plan", "标题": "title", "文件": "files", "依赖": "deps", "验证": "verify", "目标分支": "target",
            "资源": "mem", "事情": "thing", "画面": "craft"}
SCHED = {"仓库": "repo", "时间表": "when", "名字": "name", "标题": "title", "角色": "role", "模型": "model", "思考": "effort", "验证": "verify",
         "探针": "probe", "探针频率": "probe-every", "发给": "to", "范围-读": "read", "范围-工具": "tools", "范围-MCP": "mcp", "范围-设备": "devices", "范围-动作": "actions"}
CTL = ("处置", "改验证", "取消任务", "改依赖", "挂起")


def _pick(v, ok):
    hit = {w for w in re.split(r"[\s,，/（()）]+", (v or "").lower()) if w in ok}
    return hit.pop() if len(hit) == 1 else ""


def _blocks(lines):
    """切块：[(头, 参数, [正文行])]，块外的行是 (None, 行, None)。块到下一个标记行、收尾行或结尾为止；[派活] 块里的 [任务指令] 是任务书的字。"""
    out, cur, fence = [], None, False
    for l in lines:
        if FENCE.match(l) and cur is None: fence = not fence
        m = None if fence else HEAD.match(l)
        if cur is not None and cur[0] == "派活" and m and m.group(1) in ("任务指令", "处置", "改验证", "取消任务", "改依赖", "挂起", "撤方案"): m = None
        if m:
            cur = [m.group(1), m.group(2).strip(), []]; out.append(cur); continue
        if cur is not None and CLOSE.match(l): cur = None; continue
        if cur is not None and not fence and re.match(r"^\s*\[不回\]", l): cur = None   # [不回] 收尾，不进块
        if cur is None:
            if not fence and ANY.match(l) and not l.strip().startswith("[不是我的]"): raise ValueError(f"认不出的标记行：{l!r}")
            out.append((None, l, None)); continue
        cur[2].append(l)
    return out


def _trim(ls):
    ls = list(ls)
    while ls and (not ls[-1].strip() or FENCE.match(ls[-1])): ls.pop()
    while ls and (not ls[0].strip() or FENCE.match(ls[0])): ls.pop(0)
    return "\n".join(ls).rstrip()


def _fields(body, names):
    """任务书之前的“字段: 值”行。返回 ({名: 值}, 任务书正文)。"""
    i = next((i for i, l in enumerate(body) if re.match(r"^\s*任务书\s*[:：]", l)), None)
    head, brief = (body[:i], [re.sub(r"^\s*任务书\s*[:：]\s*", "", body[i])] + body[i + 1:]) if i is not None else (body, [])
    f = {}
    for l in head:
        if FENCE.match(l): continue
        m = FIELD.match(l)
        if m and m.group(1) in names and m.group(1) not in f: f[m.group(1)] = m.group(2).strip()
    return f, _trim(brief)


def _dispatch(b, arg, body):
    names = list(DISPATCH) + ["模型", "思考", "智能体", "放行", "执行", "角色", "预算", "验收", "交付", "收口", "再审"]
    f, brief = _fields(body, names)
    r = {"op": "dispatch", "text": brief}
    for k, v in DISPATCH.items():
        if f.get(k): r[v] = f[k]
    t = b.tasks
    if (m := _pick(f.get("模型"), t.MODELS)): r["model"] = m
    if "主人指定" in f.get("模型", ""): r["forced"] = True
    if (e := _pick(f.get("思考"), t.ops.EFFORTS)): r["effort"] = e
    if (a := t.agents.ALIAS.get((f.get("智能体") or "").lower(), "")) in ("claude", "zcode"): r["agent"] = a
    if f.get("放行") == "立即": r["now"] = True
    if "云" in f.get("执行", "") and "本机" not in f.get("执行", ""): r["cloud"] = True
    hit = [n for n in t.roles() if n in f.get("角色", "")]
    if len(hit) == 1: r["role"] = hit[0]
    if re.match(r"\s*\$?\d+(?:\.\d+)?", f.get("预算", "")) and float(re.match(r"\s*\$?(\d+(?:\.\d+)?)", f["预算"]).group(1)) > 0: r["budget"] = f["预算"]
    if f.get("验收", "").strip() == "独立": r["accept"] = True
    if "看方向" in f.get("交付", ""): r["draft"] = True
    if f.get("收口") == "是": r["closing"] = True
    if "主人同意" in f.get("再审", ""): r["review-again"] = True
    v = r.get("verify", "")
    if v.startswith("<") or "命令，" in v: r.pop("verify")
    tg = r.get("target", "").split()[0] if r.get("target") else ""
    if tg: r["target"] = tg
    if r.get("deps") in ("无", "没有", "-"): r.pop("deps")
    return r


def _plan(arg, body):
    r, keep = {"op": "plan", "name": arg.strip()}, []
    for l in body:
        m = re.match(r"^\s*(?:[-*]\s+)?(?:\*\*)?(版本|另开|预算|去掉)(?:\*\*)?\s*[:：]\s*(.*)$", l)
        if not m: keep.append(l); continue
        k, v = m.group(1), m.group(2).strip()
        if k == "版本": r["version"] = re.split(r"[（(]", v, maxsplit=1)[0].strip(" *`")
        elif k == "另开": r["another"] = v
        elif k == "预算":
            n = re.match(r"\s*\$?(\d+(?:\.\d+)?)", v)
            if n: r["budget"] = n.group(1)
        else: r["remove"] = v
    r["text"] = _trim(keep)
    return r


def _instruct(arg, body):
    m = re.match(r"^([^\s#:：]*#\d+)\s*[:：]?[ \t]*(.*)$", arg)
    if not m: raise ValueError(f"[任务指令] 后面认不出编号：{arg!r}")
    r, keep = {"op": "instruct", "task": m.group(1)}, ([m.group(2)] if m.group(2).strip() else [])
    for l in body:
        mm = re.match(r"^\s*(原因|发版)\s*[:：]\s*(.*)$", l)
        if not mm: keep.append(l); continue
        if mm.group(1) == "发版": r["release"] = mm.group(2).strip(); continue
        v = mm.group(2).strip()
        r["reason"] = next((x for x in ("任务书漏", "评审必修", "CI没过", "环境", "需求变", "下一步", "没做全", "交回不实", "做错") if v.startswith(x)), "做错")
    text = _trim(keep)
    m = re.search(r"预算\s*(?:加到|调到|改成|改为|提到|放到|到)\s*(\d+(?:\.\d+)?)", text)
    if m: r["budget"] = m.group(1); text = (text[:m.start()] + text[m.end():]).strip()
    if "放开验收" in text: r["unlock-accept"] = True; text = re.sub(r"放开验收(测试)?", "", text).strip()
    r["text"] = text or "按上面的改"
    return r


def _reason(body):
    """块后面的“理由：…”行，返回 (理由, 剩下的行)。"""
    for i, l in enumerate(body):
        m = re.match(r"^\s*理由\s*[:：]\s*(.*)$", l)
        if m: return m.group(1).strip(), body[:i] + body[i + 1:]
    return "", body


def translate(text, pm, b):
    """老写法 -> (给人的话, [记录])。认不出的标记行报错。"""
    if text is None: return None, []
    recs, keep = [], []
    for item in _blocks(text.split("\n")):
        if item[0] is None: keep.append(item[1]); continue
        what, arg, body = item
        if what == "转交":
            mm = re.match(r"^(\S+?)(?:\s+|[:：]|$)(.*)$", arg, re.S)
            memo = re.sub(r"^\s*备注\s*[:：]?\s*", "", "\n".join(x for x in ((mm.group(2) if mm else ""), _trim(body)) if x)).strip()
            recs.append({"op": "handoff", "project": mm.group(1) if mm else arg, **({"text": memo} if memo else {})})
        elif what == "派活": recs.append(_dispatch(b, arg, body))
        elif what == "方案": recs.append(_plan(arg, body))
        elif what == "任务指令": recs.append(_instruct(arg, body))
        elif what in CTL:
            m = re.match(r"^([^\s#:：]*#\d+)\s*[:：]?[ \t]*(.*)$", arg)
            if not m: raise ValueError(f"[{what}] 后面认不出编号：{arg!r}")
            why, rest = _reason(body)
            r = {"op": "task", "do": what, "task": m.group(1), **({"arg": m.group(2).strip()} if m.group(2).strip() else {}), **({"why": why} if why else {})}
            recs.append(r); keep.extend(rest)
        elif what == "撤方案":
            why, rest = _reason(body)
            parts = arg.split(None, 1)
            r = {"op": "drop-plan", "name": arg.strip()} if pm or len(parts) < 2 else {"op": "drop-plan", "project": parts[0], "name": parts[1].strip()}
            if why: r["why"] = why
            recs.append(r); keep.extend(rest)
        elif what in ("停", "继续"): recs.append({"op": "stop" if what == "停" else "resume", "project": arg.strip()}); keep.extend(body)
        elif what == "定时":
            f, brief = _fields(body, list(SCHED))
            recs.append({"op": "schedule", **{v: f[k] for k, v in SCHED.items() if f.get(k)}, "text": brief})
        elif what == "看板": recs.append({"op": "board", "text": arg or _trim(body[:1])}); keep.extend(body if arg else body[1:])
        elif what == "交接": recs.append({"op": "handover", "text": _trim(([arg] if arg else []) + body)})
        elif what == "处理掉": recs.append({"op": "dismiss", **({"why": arg} if arg else {})}); keep.extend(body)
        elif what == "不是我的": recs.append({"op": "not-mine", **({"why": arg} if arg else {})}); keep.extend(body)
        else:
            _, to, kind = what.split(None, 2)
            need, rest = None, []
            for l in body:
                mm = re.match(r"^\s*等回复\s*[:：]\s*(否|是)\s*$", l)
                if mm: need = mm.group(1)
                else: rest.append(l)
            recs.append({"op": "send", "to": to, "kind": kind, "text": _trim(rest), **({"reply": need} if need else {})})
    head = "\n".join(keep).strip()
    if head.startswith("[不是我的]"):
        recs.insert(0, {"op": "not-mine", **({"why": head[len("[不是我的]"):].strip()[:200]} if head[len("[不是我的]"):].strip() else {})}); head = ""
    return head, recs


def lines(b, text, pm=False):
    """直接喂给管线函数的测试用：给人的话后面接记录行。"""
    head, recs = translate(text, pm, b)
    return "\n".join(x for x in [head] + [b.team.rec_line(r) for r in recs] if x)


# 测试直接调管线函数时传的老写法文字：只翻测试文件里发起的调用，bridge 自己内部的调用不动（测的就是删了文字解析以后的行为）
ENTRY = {"chat_followups": 1, "relay_followups": 1, "pm_marks": 3, "pm_notes": 2, "hold_marks": 1, "process": 1, "task_directive": 1, "handover": 1,
         "schedule_directive": 1, "with_retry": 2, "deliver": 2, "split_taskcmds": 0, "pending_marks": 0, "apply_ctl": 0, "directives": 0, "directive1": 0,
         "follow_marks": 4, "follow_cmds": 1, "stray_handover": 0, "unrunnable": 3, "absorbed_of": 0, "not_mine": 0, "drop_marks": 0, "strip_absorb": 0}
PM_FN = ("pm_marks", "pm_notes", "follow_cmds")


def install(b):
    """给测试载入的 bridge 装上翻译：测试文件里直接调这些函数时，文字里的老写法先翻成记录行。"""
    import functools, inspect, os
    here = os.path.dirname(os.path.abspath(__file__))
    if getattr(b, "_legacy_installed", False): return b
    b._legacy_installed = True
    for name, pos in ENTRY.items():
        fn = getattr(b, name, None)
        if fn is None: continue
        def make(fn, name, pos):
            @functools.wraps(fn)
            def w(*a, **k):
                f = inspect.currentframe().f_back
                caller = os.path.abspath(f.f_code.co_filename) if f else ""
                if os.path.dirname(caller) == here and not caller.endswith("legacy_marks.py") and len(a) > pos and isinstance(a[pos], str) and _has_marks(a[pos]):
                    ev = a[0] if a and isinstance(a[0], dict) else {}
                    pm = name in PM_FN or bool(k.get("pm") or k.get("plan_pm") or ev.get("pm"))
                    a = list(a); a[pos] = lines(b, a[pos], pm)
                return fn(*a, **k)
            w.raw = fn
            return w
        setattr(b, name, make(fn, name, pos))
    return b


def _has_marks(text):
    return any(HEAD.match(l) for l in text.split("\n")) or text.lstrip().startswith("[不是我的]")


def parse_directive(b, text):
    """老的 tasks.parse_directive：老写法的 [派活] 块翻成 dispatch 记录，再按服务的字段规矩（directive_of）出字段。返回 (给人的话, 字段 dict 或 None)。"""
    return b.directive1.raw(lines(b, text)) if hasattr(b.directive1, "raw") else b.directive1(lines(b, text))
