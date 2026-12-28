"""团队：角色模板、每件事的负责人和档案；交回、提问、进展、交接的命令；成员的任务历史（tasks.py history）；角色检查和看改动（/task diff）。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, shlex, time

tk: object   # tasks.py 加载本模块前放进来
dl, fsio, ops = tk.dl, tk.fsio, tk.ops   # tasks 里一次绑好、不再换的模块

__all__ = ["roles", "role_of", "role_names", "role_label", "by_owner", "thing_name", "sibling_key", "_sib_path", "sibling", "sibling_notes", "parse_handoff", "_sib_write", "_conv_path", "sibling_save", "history_wire", "record_text", "things_of", "resolve_thing", "thing_busy", "member_busy", "verify_outside", "norm_verify", "shell_command_text", "verify_claims_marked", "task_op", "handover_take", "handback_take", "handback_text", "_flat", "old_marks", "old_nudge", "hb_nudge", "all_siblings", "sibling_fork", "sibling_head", "committed", "role_check", "_change_src", "changes", "change_diff", "_head_loc", "_member_sib_ref", "chat_reset_at", "reset_chat_head", "reset_chat_head_for_bucket", "sibling_drop_head", "sibling_head_compact"]


def roles():
    out = {}
    for f in (sorted(os.listdir(tk.ROLES_DIR)) if os.path.isdir(tk.ROLES_DIR) else []):
        if not f.endswith(".md"): continue
        with open(os.path.join(tk.ROLES_DIR, f), encoding="utf-8") as fh: txt = fh.read()
        m = re.match(r"---\n(.*?)\n---\n?(.*)", txt, re.S)
        meta = dict((k, v.strip()) for k, v in re.findall(r"^(\S+?)[ \t]*[:：][ \t]*(.*)$", m.group(1), re.M)) if m else {}
        # 模板的键按实例语言读：中文模板写 名称、模型……，英文模板写 name、model……；续接写 是/否 或 yes/no，没写是接着
        name = (meta.get(T('名称')) or "").strip() or f[:-3]
        out[name] = {"name": name, "model": (meta.get(T('模型')) or "").strip().lower(), "effort": (meta.get(T('思考')) or "").strip().lower(),
                     "resume": tk.i18n.canon("yesno", (meta.get(T('续接')) or "").strip()) != "no", "when": (meta.get(T('适合')) or "").strip(),
                     "no_advisor": [x for x in re.split(r"[\s,，]+", (meta.get(T('不带顾问')) or "").strip().lower()) if x],
                     "deny": [x for x in re.split(r"[\s,，]+", (meta.get(T('禁用工具')) or "").strip()) if x], "workflow": (meta.get(T('工作流')) or "").strip(),
                     "body": (m.group(2) if m else txt).strip()}
    return out


def role_of(v):
    """命令里写的角色名：模板名（中文），或它的英文写法（英文实例的会话照英文说明书写 developer、review），归一成模板名；不是模板名返回空串。"""
    v = (v or "").strip()
    if not v: return ""
    names = tk.roles()
    if v in names: return v
    c = tk.i18n.canon("role", v)
    return c if c and c in names else ""

def role_label(role, lang=""):
    """角色名给人看的写法：英文实例里内置的七个角色显示英文（developer、review……），自己加的角色文件原样；中文实例原样。"""
    return tk.i18n.label("role", role, lang or tk.LANG) if role and tk.i18n.canon("role", role) == role else role or ""

def role_names(lang=""):
    """模板名给人看的写法：英文实例是英文（developer、review……），中文实例就是模板名。"""
    return [tk.i18n.label("role", n, lang) if lang == "en" and tk.i18n.canon("role", n) == n else n for n in tk.roles()]

def by_owner(t):
    """派活人是不是主人本人（服务按 IM 身份填的）。负责人不分聊天、不分派活人，会话照样接着用；
    什么话能对谁说由各聊天的主控把关。这里只管档案的分量：同事任务定的决定标“没确认”，提的约定不进项目约定。"""
    return bool((t.get("requester") or {}).get("owner"))


def thing_name(v):
    """[派活] 里“事情:”写的名字。没写或照抄了模板就归到这个项目的主线。英文实例照显示写的 main line 归一成机器词。"""
    v = re.sub(r"\s+", " ", (v or "")).strip()[:40]
    return "" if not v or v.startswith("<") or tk.i18n.label("tree_placeholder", "omit", "zh") in v or v in (tk.MAIN_THING, tk.LEGACY_MAIN_THING_EN, "无", "-") else tk.canon_thing(v)


def sibling_key(t):
    """负责人按“项目 × 事”划分：同一件事的活，不管从哪个群、哪个私聊派来，都交给同一个负责人。"""
    import hashlib
    real = os.path.realpath(tk.X(t["repo"]))
    proj = re.sub(r"[^\w.-]", "_", os.path.basename(real)) + "-" + hashlib.sha1(real.encode()).hexdigest()[:6]   # 同名仓库不撞
    thing = tk.canon_thing(t.get("thing") or tk.MAIN_THING)
    slug = re.sub(r"[^\w-]", "_", thing)[:24] + "-" + hashlib.sha1(thing.encode()).hexdigest()[:4]
    return proj, slug


def _sib_path(t, ext):
    proj, k = tk.sibling_key(t)
    return os.path.join(tk.TEAM, proj, k + ext)


def _legacy_sib_path(t, ext):
    """5.8.0 机器值修复前英文实例默认事的档案路径（事名 hash 按 main line 算）：读到时归并。"""
    proj, _ = tk.sibling_key(t)
    import hashlib, re as _re
    thing = tk.LEGACY_MAIN_THING_EN
    slug = _re.sub(r"[^\w-]", "_", thing)[:24] + "-" + hashlib.sha1(thing.encode()).hexdigest()[:4]
    return os.path.join(tk.TEAM, proj, slug + ext)


def sibling(t):
    p = tk._sib_path(t, ".json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f: return json.load(f)   # 文件在却读不了、是坏 JSON 就当场抛：档案坏了要看得见，不悄悄当成没有
    if tk.canon_thing(t.get("thing") or tk.MAIN_THING) == tk.MAIN_THING:
        lp = _legacy_sib_path(t, ".json")
        if os.path.isfile(lp):   # 修复前英文实例的默认事档案：读到就归并搬正（.md 笔记一起搬）；读不了、搬不动当场抛
            with open(lp, encoding="utf-8") as f: s = json.load(f)
            for ext in (".json", ".md"):
                src, dst = _legacy_sib_path(t, ext), tk._sib_path(t, ext)
                if os.path.isfile(src): os.replace(src, dst)
            if s.get("thing"): s["thing"] = tk.MAIN_THING
            return s
    return {}


def sibling_notes(t, limit=6000):
    try: return open(tk._sib_path(t, ".md"), encoding="utf-8").read()[-limit:].strip()
    except FileNotFoundError: return ""


def parse_handoff(notes):
    """[交接] 段按“现状：/待办：/决定：/约定：/通知 某事：”分栏，其余算笔记。一栏可以跨多行，到下一个栏名为止。"""
    out, cur = {"notes": [], "notify": []}, "notes"
    for line in (notes or "").splitlines():
        m = re.match(r"\s*(" + tk.RECORD_HEAD_ALT + r")\s*[:：]\s*(.*)$", line, re.I)
        n = re.match(r"\s*(" + tk.RECORD_NOTICE_ALT + r")\s*(.{1,40}?)\s*[:：]\s*(.+)$", line, re.I)
        if n and not m:
            out["notify"].append((n.group(2).strip(), n.group(3).strip())); cur = "notes"; continue
        if m:
            cur = tk.canon_record_field(m.group(1)) or "notes"; out.setdefault(cur, []); line = m.group(2)
        elif not line.strip():
            cur = "notes"; continue   # 空行结束一栏
        if line.strip(): out[cur].append(line.strip())
    return out


def _sib_write(p, s):
    fsio.write_json(p, s, 1)


def _member_sib_ref(m):
    """成员档案对应的那件事档案引用：常驻成员没有 line 时归到「成员-键」，和 fire 建任务用同一个名字。"""
    if not isinstance(m, dict) or not m.get("repo"): return None
    return {"repo": m["repo"], "thing": m.get("line") or tk.members.thing_of(m)}


def _head_loc(t):
    """任务会话头落在档案的哪个槽位：(怎么存, 桶, 键)。空桶 fail-closed 返回 None。
    对话轮存 chat_heads[bucket][model]；非对话无成员、非系统/定时的普通工作存档 heads[model] 并更新顶层；
    有成员或系统/定时的非对话任务：owner-p2p 仍存 heads[model] 并更新顶层，其他非空桶存 heads[model@bucket]，不动顶层。"""
    model = (t or {}).get("model") or ""
    if tk.is_chat_task(t):
        bucket = tk.chat_bucket_of(t)
        return ("chat", bucket, model) if bucket else None
    sysish = bool((t or {}).get("schedule")) or tk.is_system_origin(t)
    if not (t or {}).get("member") and not sysish:
        return ("work", "", model)
    bucket = tk.chat_bucket_of(t)
    if not bucket: return None
    if bucket == "owner-p2p": return ("work", "owner-p2p", model)
    return ("work", bucket, f"{model}@{bucket}")


def chat_reset_at(m, bucket):
    """成员某个对话桶上次翻篇的时间；空桶、没有成员档案或没有仓库返回 0。"""
    if not bucket: return 0
    ref = tk._member_sib_ref(m)
    if not ref: return 0
    return (tk.sibling(ref).get("chat_reset_at") or {}).get(bucket) or 0


def reset_chat_head(member_key, bucket):
    """把成员的某个对话桶翻篇：删掉该桶的全部对话头并记下翻篇时间；空桶直接返回 False。"""
    if not bucket: return False
    m = tk.members.get(tk._me(), member_key)
    ref = tk._member_sib_ref(m)
    if not ref: return False
    p = tk._sib_path(ref, ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(ref)
        proj, _ = tk.sibling_key(ref)
        s.setdefault("project", proj)
        s.setdefault("thing", tk.canon_thing(ref["thing"]))
        if isinstance(s.get("chat_heads"), dict): s["chat_heads"].pop(bucket, None)
        s.setdefault("chat_reset_at", {})[bucket] = time.time()
        tk._sib_write(p, s)
    return True


def reset_chat_head_for_bucket(bucket):
    """给所有在岗成员翻同一个对话桶；空桶直接返回 False。"""
    if not bucket: return False
    for m in tk.members.live(tk._me()):
        tk.reset_chat_head(m["name"], bucket)
    return True


def sibling_drop_head(t, model):
    """按 _head_loc(t) 精确删掉一个会话头（换模型接手不再分叉）；只清对应槽位，work 的顶层 head 匹配时才清空。"""
    p = tk._sib_path(t, ".json")
    if not os.path.exists(p): return
    loc = tk._head_loc(dict(t, model=model))
    if not loc: return
    kind, bucket, key = loc
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t)
        if kind == "chat":
            chs = s.get("chat_heads") or {}
            b = chs.get(bucket) or {}
            h = b.get(key) or {}
            if h.get("head") != t.get("session_id"): return
            b.pop(key, None)
            if b: chs[bucket] = b
            else: chs.pop(bucket, None)
            s["chat_heads"] = chs
        else:
            hs = s.get("heads") or {}
            h = hs.get(key) or {}
            if h.get("head") != t.get("session_id"): return
            hs.pop(key, None)
            s["heads"] = hs
            if bucket in ("", "owner-p2p") and s.get("head") == h["head"]: s["head"] = ""
        tk._sib_write(p, s)


def sibling_head_compact(t, ok):
    """趁热压缩后按 _head_loc(t) 更新这个会话头；找不到对应头返回 False。"""
    loc = tk._head_loc(t)
    if not loc: return False
    kind, bucket, key = loc
    p = tk._sib_path(t, ".json")
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t)
        if kind == "chat":
            hs = ((s.get("chat_heads") or {}).get(bucket) or {})
            h = hs.get(key)
        else:
            hs = s.get("heads") or {}
            h = hs.get(key)
        if not h or h.get("head") != t.get("session_id"): return False
        now = time.time()
        h.update(compacted=now, **({"ctx": min(h.get("ctx") or 0, 30000), "last_used": now} if ok else {}))
        if kind == "chat":
            chs = s.get("chat_heads") or {}
            b = chs.get(bucket) or {}
            b[key] = h
            chs[bucket] = b
            s["chat_heads"] = chs
        else:
            s["heads"] = hs
            if bucket in ("", "owner-p2p") and s.get("head") == h["head"] and ok: s.update(ctx=h["ctx"], last_used=now)
        tk._sib_write(p, s)
    return True


def _conv_path(t):
    proj, _ = tk.sibling_key(t)
    return os.path.join(tk.TEAM, proj, '_约定.md')


def sibling_save(t, ctx, notes, total=0):
    """一轮做完后更新这件事的档案。只有服务写档案：现状和待办整栏替换，决定追加，约定记到项目级，通知记到别的事。
    评审这类每次新开的帮手只往档案里写，不把自己的会话当成负责人的会话。
    同事派的任务：决定标上“同事派的、主人没确认”；约定不进项目约定，记进笔记。"""
    p = tk._sib_path(t, ".json"); os.makedirs(os.path.dirname(p), exist_ok=True)
    h = tk.parse_handoff(notes)
    with tk._Lock(os.path.join(os.path.dirname(p), ".lock")):
        s = tk.sibling(t); proj, k = tk.sibling_key(t)
        done = [x for x in (s.get("tasks") or []) if x != t["id"]][-19:] + [t["id"]]
        s.update(project=proj, thing=tk.canon_thing(t.get("thing") or tk.MAIN_THING), tasks=done,
                 goal=s.get("goal") or t.get("title", ""), updated=time.time())
        ag = tk.agent_of(t)
        if (ag.fork or getattr(ag, "cont", False)) and tk.roles().get(t.get("role") or "", {}).get("resume", True):   # 会话头按模型和桶分，换模型的活不挤掉原来的头
            loc = tk._head_loc(t)
            if loc:
                kind, bucket, key = loc
                if kind == "chat":
                    reset_at = (s.get("chat_reset_at") or {}).get(bucket)
                    if not (reset_at and (t.get("created") or 0) <= reset_at):
                        chs = s.get("chat_heads") or {}
                        b = chs.get(bucket) or {}
                        old_head = b.get(key) or {}
                        residue = (int(old_head.get("residue") or 0) if t.get("forked_from") else 0) + int(t.get("ctx_head") or 0)
                        b[key] = {"head": t["session_id"], "ctx": ctx, "last_used": time.time(), "total": total, "task": t["id"], "residue": residue}
                        chs[bucket] = b
                        s["chat_heads"] = chs
                else:
                    heads = s.get("heads") or {}
                    old_head = heads.get(key) or {}
                    residue = (int(old_head.get("residue") or 0) if t.get("forked_from") else 0) + int(t.get("ctx_head") or 0)
                    heads[key] = {"head": t["session_id"], "ctx": ctx, "last_used": time.time(), "total": total, "task": t["id"], "residue": residue}
                    s["heads"] = heads
                    if bucket in ("", "owner-p2p"):
                        s.update(head=t["session_id"], ctx=ctx, model=t.get("model") or "", last_used=time.time())
        for key in ("now", "todo"):
            if h.get(key): s[key] = tk.cut("\n".join(h[key]), 1500)
        if h.get("decisions"):
            seen = {d["text"] for d in s.get("decisions") or []}
            new = [dict({"text": tk.cut(x.lstrip("-· ").strip(), 300), "task": t["id"], "at": time.time()}, **({} if tk.by_owner(t) else {"guest": t["requester"].get("name", "")}))
                   for x in h["decisions"]]
            s["decisions"] = ((s.get("decisions") or []) + [d for d in new if d["text"] and d["text"] not in seen])[-40:]
        tk._sib_write(p, s)
        if h.get("conventions") and not tk.by_owner(t):   # 同事任务提的约定不直接管整个项目，留在笔记里等主人的任务确认
            h["notes"] += [T('（{0}派的任务提议的项目约定，没确认）{1}', t['requester'].get('name', T('同事')), x) for x in h.pop("conventions")]
        if h["notes"]:
            with fsio.opened(tk._sib_path(t, ".md")) as f:
                f.write(f"\n## {tk.ref(t)} {t['title']}" + T('（') + tk.tzfmt('%Y-%m-%d') + T('）') + "\n" + "\n".join(h["notes"]) + "\n")
        if h.get("conventions"):
            with fsio.opened(tk._conv_path(t)) as f:
                f.write("".join("- " + x.lstrip('-· ').strip() + T('（') + tk.ref(t) + T('）') + "\n" for x in h["conventions"]))
    for name, text in h["notify"]:   # 跨事的改动：一个人改完，给受影响的那件事留话，它下次开工时会看到
        o = dict(t, thing=name); q = tk._sib_path(o, ".json")
        if name == tk.canon_thing(t.get("thing") or tk.MAIN_THING) or not os.path.exists(q):   # 只给已有的事留话；“通知用户：”这类不算
            fsio.append(tk._sib_path(t, ".md"), T('通知 {0}：{1}\n', name, text))
            continue
        with tk._Lock(os.path.join(os.path.dirname(q), ".lock")):
            s2 = tk.sibling(o)
            s2["inbound"] = ((s2.get("inbound") or []) + [{"from": tk.canon_thing(t.get("thing") or tk.MAIN_THING), "task": t["id"], "text": tk.cut(text, tk.NOTE_MAX), "at": time.time()}])[-20:]
            tk._sib_write(q, s2)


def record_text(t, limit=6000):
    """新开会话时给负责人看的档案：目标、现状、待办、决定、别处来的通知、项目约定、最近的笔记。"""
    s = tk.sibling(t)
    parts = []
    if s.get("goal"): parts.append(T('目标：') + s["goal"])
    if s.get("now"): parts.append(T('现状：\n') + s["now"])
    if s.get("todo"): parts.append(T('待办：\n') + s["todo"])
    if s.get("decisions"): parts.append(T('已定的决定（不要推翻，除非任务书要求）：\n') + "\n".join(
        "- " + d['text'] + T('（') + tk.tref(d['task']) + (T('，{0}派的任务定的，{1}没确认，有更好的做法可以改', d['guest'], tk.OWNER_NAME) if d.get("guest") else "") + T('）')
        for d in s["decisions"][-15:]))
    if s.get("inbound"): parts.append(T('别的事改动后给你留的话：\n') + "\n".join(T('- 来自“{0}” {1}：{2}', x['from'], tk.tref(x['task']), x['text']) for x in s["inbound"][-8:]))
    try: conv = open(tk._conv_path(t), encoding="utf-8").read()[-2000:].strip()
    except FileNotFoundError: conv = ""
    if conv: parts.append(T('项目约定（这个项目的所有事都遵守）：\n') + conv)
    notes = tk.sibling_notes(t, 3000)
    if notes: parts.append(T('以前的交接笔记：\n') + notes)
    out = []   # 按重要程度装：目标、现状、待办、决定在前，装不下时先丢后面的笔记和约定
    for p in parts:
        room = limit - sum(len(x) + 2 for x in out)
        if room <= 200: break
        out.append(p if len(p) <= room else p[:room - 20] + T('\n……（后面省略）'))
    return "\n\n".join(out)


def things_of(t):
    """同项目现有的事。"""
    proj, _ = tk.sibling_key(t)
    return [s for s in tk.all_siblings() if s.get("project") == proj and s.get("thing")]


def resolve_thing(t):
    """派活写的名字和现有的事对一下：一样的，或一个包含另一个的（“支付”和“支付对账”），归到现有的那件，少开重复的事。"""
    name = tk.canon_thing(t.get("thing") or tk.MAIN_THING)
    names = [tk.canon_thing(s["thing"]) for s in tk.things_of(t)]
    if name in names or name == tk.MAIN_THING: return name, False
    near = [n for n in names if n != tk.MAIN_THING and (n in name or name in n)]
    return (near[0], False) if len(near) == 1 else (name, True)


def thing_busy(t, pool=None):
    """同一件事同时只有一个负责人在写：已有任务在跑或停在提问（等回复后还要接着写），后来的排队。
    失败、中断、完成的不挡：失败的要人来定，不能让整件事一直卡着。等回复的最多挡 wait_block_min 分钟：
    过了让排队的先跑，并给主控补一条提醒（每次进等回复只提醒一次）。pool 是调用方这一轮已经读好的全部任务，不传就现读。"""
    k, now, busy = tk.sibling_key(t), time.time(), False
    for x in tk.all_tasks() if pool is None else pool:
        if x.get("status") not in ("running", "waiting") or x["id"] == t["id"] or tk.sibling_key(x) != k: continue   # 先按状态筛：算 sibling_key 要解析路径，做完的几百个不用算
        if x.get("status") == "running": busy = True
        elif x.get("status") == "waiting":
            since = x.get("waiting_since") or x.get("updated") or now
            if now - since < tk.T["wait_block_min"] * 60: busy = True
            elif not x.get("wait_nudged"):
                tk.update(x["id"], _touch=False, wait_nudged=True)
                tk.event(x["id"], "question", T('（提醒）{0} 等回复 {1} 分钟了，同一件事排队的 {2} 先跑了。还要它接着干就回答它的问题；不要了就取消。', tk.ref(x), int((now - since) // 60), tk.ref(t)))
    return busy


def member_busy(t, pool=None):
    """handoff --need new 在成员忙着时另起的工作节点，等这个成员空下来。成员忙只算它名下在跑的任务；
    等答复、排队的不算。同一个持久对话工作区（realpath 相同）有在跑的任务时一律占着，不看开工时间；
    没有工作区（老任务）沿用「只被更早的在跑任务挡住」；比它晚开工的不挡它。thing_busy 只管同一仓库同一件事；方案派出去的后台活不在这一层互相串行。"""
    if not t.get("member") or not t.get("chat"): return False
    mine = t.get("created") or t.get("id") or 0
    tw = t.get("worktree") or ""
    for x in tk.all_tasks() if pool is None else pool:
        if x["id"] == t["id"] or x.get("member") != t.get("member"): continue
        if x.get("status") != "running": continue
        xw = x.get("worktree") or ""
        if tw and xw and os.path.realpath(tw) == os.path.realpath(xw): return True
        if (x.get("created") or x.get("id") or 0) < mine: return True
    return False


def verify_outside(cmd, repo):
    """验证命令里指向主仓目录的绝对路径（#94）。任务在自己的工作树里干活，主仓里看不到它的产出，这种命令必然判失败。
    返回说明，空串就是没问题。登记时就退回给发命令的人，服务不替它改写命令。"""
    if not cmd or not repo: return ""
    root = os.path.realpath(repo)
    try: toks = shlex.split(cmd)
    except ValueError: toks = cmd.split()
    bad = []
    for tok in toks:
        for part in re.split(r"[=:]", tok):
            if not part.startswith(("/", "~")): continue
            p = os.path.realpath(os.path.expanduser(part))
            if p == root or p.startswith(root + os.sep): bad.append((part, os.path.relpath(p, root)))
    if not bad: return ""
    part, rel = bad[0]
    return (T('验证命令里的 {0} 指向主仓目录。任务在自己的工作树里干活，主仓里看不到它的产出，这条验证必然判失败。改成相对路径（这里是 {1}）再交', part, rel))


def norm_verify(v):
    """验证命令的归一：派活、定时任务都走这里。写“无”这类就是没有验证命令（#92：定时任务原来把“无”当命令跑）。
    停用词是机器值：大小写不敏感，英文实例照帮助写的 none/no need 也认（任何语言都认，存盘词不变）。"""
    v = (v or "").strip()
    return "" if tk.is_none_word(v) else v


def task_op(t, name, req):
    """任务请服务办的事。t 是认出来的本任务（按任务单元或发件箱认，不看请求里的字段）。返回回执文字，不该做的抛 ValueError。"""
    err = ops.check(name, req)
    if err: raise ValueError(err)
    if name == "cleanup":   # 后台任务子进程清理：按任务自身的可见发起人 can_steer 判，不按聊天轮次放行
        if not t or t.get("status") != "running": raise ValueError(tk.tr("tree.cmd.not_running"))
        ref = str(req.get("task") or "")
        alld = tk.all_tasks(); allby = {x.get("id"): x for x in alld if isinstance(x, dict)}
        target, cands = tk.resolve(ref, alld)
        if not target: raise ValueError(T('没有 {0} 这个任务', req.get('task')))
        speaker = tk.task_caller_speaker(t, alld)
        if not tk.task_caller_can_steer(t, target, speaker, pool=alld, by_id=allby):
            raise ValueError(tk.tr("task.not_visible"))
        ok, msg = tk.cleanup(target)
        if not ok: raise ValueError(msg)
        return msg
    if name in ("need", "tree"):
        if not t or t.get("status") != "running": raise ValueError(tk.tr("tree.cmd.not_running"))
        cur = tk.root_task(t)
        do = str(req.get("do") or "brief")
        read_op = name == "tree" or do in ("brief", "show", "list-adds", "")
        seen, seen_by, nf, ef, speaker, allp, allby = tk.task_need_scope(t)
        if name == "tree":
            root, why = tk.tree_target(req.get("task"), t, pool=seen, by_id=seen_by)
            if not root: raise ValueError(why)
            if root.get("id") not in seen_by: raise ValueError(tk.tr("task.not_visible"))
            return tk.tree_text(root, pool=seen, node_filter=nf, entry_filter=ef)
        if not read_op:
            root, why = tk.tree_target(req.get("task"), t, pool=seen, by_id=seen_by)
            if not root: raise ValueError(why)
            if root.get("id") not in seen_by: raise ValueError(tk.tr("task.not_visible"))
            if root and cur and root["id"] != cur["id"]: raise ValueError(tk.tr("tree.cmd.task_other"))
            if do == "close": raise ValueError(tk.tr("tree.owner_only", owner=tk.OWNER_NAME))
            if not tk.task_caller_can_steer(t, root, speaker, pool=allp, by_id=allby): raise ValueError(tk.tr("task.not_visible"))
            if do == "move":
                to = str(req.get("to") or "").strip()
                if to and to != "new":
                    dst, _cands = tk.resolve(to, seen)
                    if not dst or not tk.is_need_root(dst) or not tk.task_caller_can_steer(t, dst, speaker, pool=allp, by_id=allby):
                        raise ValueError(tk.tr("task.not_visible"))
        if read_op and not str(req.get("task") or "").strip():
            root = tk.root_task(t, seen, seen_by)
            if root is not None and root.get("id") not in seen_by: raise ValueError(tk.tr("task.not_visible"))
        if read_op and str(req.get("task") or "").strip():
            root, why = tk.tree_target(req.get("task"), t, pool=seen, by_id=seen_by)
            if not root: raise ValueError(why)
            if root.get("id") not in seen_by: raise ValueError(tk.tr("task.not_visible"))
        ok, msg = tk.need_command(req, task=t, pool=seen, by_id=seen_by, node_filter=nf, entry_filter=ef, speaker=speaker)
        if not ok: raise ValueError(msg)
        return msg
    if name in tk.MEMBER_OPS: raise ValueError(T('服务没在跑，{0} 没办：这条命令要服务按任务记录认人再办，等它起来再交', name))
    if name not in ("handback", "ask", "progress", "handover", "send"): raise ValueError(T('{0} 不在任务里用', name))
    if not t or t.get("status") != "running": raise ValueError(T('任务不在跑：交回、提问、进展、交接、投递只在任务自己的这一轮里用'))
    text = str(req.get("text") or "").strip()
    if name == "send":
        if not text: raise ValueError(T('要说的话是空的：从标准输入交，或写 --text'))
        to = tk._to_ok(t, req.get("to", ""))
        rp = req.get("reply")
        return dl.submit(tk._me(), dict(dl.task_sender(tk._me(), t), owner=False), to or req.get("to", ""), req.get("kind", ""), text, None,
                         None if rp is None else rp in (True, "是"), {"via": "cli", **({"idem": "ob-" + req["rid"]} if req.get("rid") else {})})
    if name == "handover":
        if not text: raise ValueError(T('交接是空的：从标准输入交'))
        fsio.write(os.path.join(tk.tdir(t["id"]), "handover.json"), json.dumps({"text": text[:20000], "turn": t.get("turn")}, ensure_ascii=False))
        return T('收下了。这一轮收尾时收进这件事的档案，不发给派活人；一轮只算最后一次。')
    if name == "progress":
        tk.event(t["id"], "progress", tk.cut(text, 500)); return T('转发了')
    rec = {"verdict": "question" if name == "ask" else req["verdict"], "text": text[:20000],
           "evidence": [str(x)[:300] for x in (req.get("evidence") or [])][:10], "turn": t.get("turn"), "at": time.time()}
    fsio.write(os.path.join(tk.tdir(t["id"]), "handback.json"), json.dumps(rec, ensure_ascii=False))
    return (T('收下了，一轮只算最后一次。写完回复就结束这一轮，服务按这个结局收尾。') if name == "handback"
            else T('收下了。结束这一轮等回复。'))


def handover_take(tid):
    """取出这一轮用 tasks.py handover 交的交接（取完删掉）；轮次对不上的不算。"""
    f = os.path.join(tk.tdir(tid), "handover.json")
    try:
        with open(f, encoding="utf-8") as fh: rec = json.load(fh)
    except (OSError, ValueError): rec = None
    try: os.unlink(f)
    except OSError: pass
    if not isinstance(rec, dict) or str(rec.get("turn")) != str((tk.load(tid) or {}).get("turn")): return ""
    return (rec.get("text") or "").strip()


def handback_take(tid, clear_only=False):
    """取出这一轮交回的结局（取完删掉）；轮次对不上的是上一轮剩下的，不算。clear_only：开新一轮前清掉旧的。"""
    f = os.path.join(tk.tdir(tid), "handback.json")
    try:
        with open(f, encoding="utf-8") as fh: rec = json.load(fh)
    except (OSError, ValueError): rec = None
    try: os.unlink(f)
    except OSError: pass
    if clear_only or not isinstance(rec, dict) or rec.get("verdict") not in tk.HB_VERDICT: return None
    return rec if str(rec.get("turn")) == str((tk.load(tid) or {}).get("turn")) else None


SHELL_TOOL_NAMES = {"bash", "run_command", "exec"}
VERIFY_COMMAND = re.compile(r"(?i)(pytest|py\.test|unittest|\bgo\s+test\b|\bcargo\s+test\b|\bnpm\s+(?:run\s+)?test\b|\bpnpm\s+(?:run\s+)?test\b|\byarn\s+test\b|\bctest\b|\bmake\s+test\b|\bmvn\s+test\b|\bgradle(?:w)?\s+test\b|\bvitest\b|\bjest\b|(?:^|[/\s])tests?/|(?:^|[/\s])test_[\w.-]*\.py\b)")


def shell_command_text(block):
    """流里的一个工具调用是不是 shell 命令；是就返回命令原文。各家的流在适配层大多已翻成 Claude 的 Bash/command，没翻的按已知的 shell 工具名认。"""
    if not isinstance(block, dict) or str(block.get("name") or "").lower() not in SHELL_TOOL_NAMES: return ""
    inp = block.get("input") or {}
    for k in ("command", "CommandLine", "cmd", "cmdline"):
        if isinstance(inp.get(k), str) and inp[k].strip(): return inp[k]
    return ""


def _verify_claim_re():
    sub, pas = tk.i18n.alt("verify_claim", "subject"), tk.i18n.alt("verify_claim", "pass")
    return re.compile(r"(?i)(?:" + sub + r")[^\n。；;]{0,36}(?:" + pas + r")")


def verify_claims_marked(text, shell_cmds, service_verify=""):
    """交回总结里“测试通过”这类话，只有这一轮真有测试/验证命令跑过、或服务自己会复跑验证命令时才照原样；否则逐行标“未经服务复跑”。"""
    if service_verify or any(VERIFY_COMMAND.search(c or "") for c in shell_cmds or []): return text
    mark = T('（未经服务复跑：这一轮没有对应的验证命令记录）')
    claim = _verify_claim_re()
    out = []
    for line in (text or "").splitlines():
        if claim.search(line): line += mark
        out.append(line)
    return "\n".join(out)


def _strip_reply_marks(s):
    """去掉回复里的收件标记（[收到 iN]、[ack iN]、[存疑 iN 理由]、[doubt iN …]，认法跟收件箱同一个 ACK_RE）：比较交回摘要和最后一条回复时只看正文字。"""
    return tk.ACK_RE.sub("", s or "").strip()


def _done_body(rec, text, chat):
    """done 时的正文怎么定。交回摘要和最后一条回复都有时：交付轮谁包含谁就留谁（不重复）；对话轮只按整段重复去重（最后回复完整带着摘要就只留回复，
    摘要里出现答复的字样不算重复），答复和摘要都留时完整答复放前、交回摘要接后
    （不设字数门槛：最后回复去了收件标记还有正文就留，“选 A”也不吞），交付轮只在最后回复是长报告（≥80 字、比摘要长）时摘要在前、长报告接后，
    短回执（“好了”“交了”）不拼。两边都不让一段被悄悄丢掉。"""
    hb_body = (rec.get("text") or "").strip()
    reply = (text or "").strip()
    if not hb_body: return reply
    if not reply: return hb_body
    ch, cr = _strip_reply_marks(hb_body), _strip_reply_marks(reply)
    if not cr: return hb_body   # 最后回复只是标记
    if chat:   # 对话轮只按整段重复去重：答复的字样出现在摘要里（“选 A 方案”是“我分析了选 A 方案的前提…”的一部分）不算已经有了
        return reply if not ch or tk._flat(ch) in tk._flat(cr) else f"{reply}\n\n{hb_body}"   # 交回只有标记，或最后回复已经完整带着交回摘要
    if tk._flat(cr) in tk._flat(ch): return hb_body   # 交付轮：摘要里已经有了
    if not ch or tk._flat(ch) in tk._flat(cr): return reply   # 交回只有标记，或最后回复已经完整带着交回摘要
    if len(cr) >= 80 and len(cr) > len(ch): return f"{hb_body}\n\n{reply}"
    return hb_body


def handback_text(rec, text, shell_cmds=None, service_verify="", chat=False):
    """交回的结局拼成给派活人看的话：结论行（卡住、做不成时）、交回的总结（没写就用最后一条回复）、证据。
    chat（对话轮）：done 时不让交回的短摘要盖掉最后一条回复里的完整答复，也不贴“未经服务复跑”。"""
    body = (rec.get("text") or "").strip() or text
    if rec.get("verdict") == "done":
        body = _done_body(rec, text, chat)
        if not chat: body = tk.verify_claims_marked(body, shell_cmds, service_verify)
    if rec["verdict"] == "question" and text and tk._flat(rec.get("text") or "") not in tk._flat(text): body = f"{body}\n\n{text}"
    ev = rec.get("evidence") or []
    return "\n\n".join(x for x in (tk.HB_HEAD.get(rec["verdict"], ""), body, (T('证据：') + T('、').join(ev)) if ev else "") if x)


def _flat(s): return re.sub(r"\s+", "", s or "")


def old_marks(tid, text, handed):
    """任务回复里还写着的老写法（3.24 以前教的 [提问]、[交接]、[投递]、结论:）：3.27 起不执行。用命令交过同一样的不算。返回名字列表。"""
    try:
        with open(os.path.join(tk.tdir(tid), "handback.json"), encoding="utf-8") as f: hb = json.load(f)
        hb = hb if isinstance(hb, dict) and str(hb.get("turn")) == str((tk.load(tid) or {}).get("turn")) else None
    except (OSError, ValueError): hb = None
    out = []
    for m in tk.OLD_TASK.finditer(text or ""):
        w = m.group(1) or m.group(2)
        if (w in ("结论", "提问") and hb) or (w == "交接" and handed) or w in out: continue
        out.append(w)
    return out


def old_nudge(olds):
    how = {"提问": T('要上级答的事：{0}', ops.usage('ask', tk.TASKS_CMD)), "交接": T('交接：{0}', ops.usage('handover', tk.TASKS_CMD)),
           "投递": T('给人发消息：{0}', ops.usage('send', tk.TASKS_CMD)), "结论": T('结局：{0}', ops.usage('handback', tk.TASKS_CMD))}
    return (T('[服务回执] 你的回复里写了 {0}，3.27 起写在文字里的这些服务不执行，这一轮还没收尾。改用命令交（运行）：\n', T('、').join(olds))
            + "\n".join("- " + how[w] for w in olds) + T('\n交完再写一句总结结束这一轮。'))


def hb_nudge():
    return (T('[交回] 这一轮结束了，但没交回结局，服务不知道算做成还是没做成。运行：{0}\n做成了写 done，前置没满足、卡住了写 blocked，做不成写 failed。要上级答的事改用：{1}。交完再写一句总结结束这一轮。', ops.usage('handback', tk.TASKS_CMD), ops.usage('ask', tk.TASKS_CMD)))


def all_siblings():
    out = []
    for proj in (sorted(os.listdir(tk.TEAM)) if os.path.isdir(tk.TEAM) else []):
        for f in sorted(os.listdir(os.path.join(tk.TEAM, proj))):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(tk.TEAM, proj, f)) as fh: s = json.load(fh)
                except ValueError: continue
                if "audience" not in s: out.append(s)   # 带 audience 的是按聊天分负责人时的旧文件，不再用
    return out


ACP_CWD_NOTE_MARK = "yb-acp-cwd-note:v1"   # 档案笔记里去重的机器标记：固定标识，不随实例语言变；人读的句子另按 T 译


def acp_cwd_note(tk, t, last):
    """agy 换工作树不续会话（stream-json 和 acp 都一样）：在档案笔记里记一笔为什么新开（同一件事的同一个原因只记一次，不刷屏）。
    ACP 沿用既有文案（兼容验收和 en.json），stream-json 用 agents.agy_cwd_fresh_mark。"""
    ag = tk.agent_of(t)
    is_acp = callable(getattr(ag, "transport", None)) and ag.transport(t) == "acp"
    mark = T('agy 走 ACP 续会话不能换工作目录') if is_acp else tk.tr("agents.agy_cwd_fresh_mark")
    line = f"\n## {tk.ref(t)} {t['title']}" + T('（') + tk.tzfmt('%Y-%m-%d') + T('）') + "\n" + \
        T('{0}：上一轮在 {1}（{2}），这轮工作区是 {3}，这轮新开会话，上一轮的上下文用 tasks.py history 查。', mark, last.get('worktree') or '?', tk.tref(last['id']), t.get('worktree') or '?') + \
        f"\n<!-- {ACP_CWD_NOTE_MARK} -->\n"
    p = tk._sib_path(t, ".md")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f: cur = f.read()
    else:
        cur = ""
    if ACP_CWD_NOTE_MARK in cur: return   # 记过就不再记
    fsio.append(p, line)


def sibling_fork(t):
    """新任务能接着哪个会话：同一件事（线），模型一样（缓存按模型分），按 token 策略（tk members.keep_head）没凉、没超上限。
    Claude 分叉出新会话，原会话不动；能续接不能分叉的 Agent（agy、Devin，cont）直接接着同一段对话。不满足就新开会话，读这件事的档案。
    成员按自己的策略：冷了上下文小也接着；“新开”的成员、触发器每次新开。不是成员的照原来的 55 分钟、15 万。"""
    if not tk.roles().get(t.get("role") or "", {}).get("resume", True): return ""
    ag = tk.agent_of(t)
    if not (ag.fork or getattr(ag, "cont", False)): return ""
    h = tk.sibling_head(t)
    if not h.get("head"): return ""
    if tk.members.keep_head(tk._me(), t, h): return ""
    residue_budget = int(tk.tree_conf().get("session_residue_chars") or 0)
    if residue_budget and int(h.get("residue") or 0) >= residue_budget: return ""   # 同一段会话里历次提示头累计到顶：下一件新开，不接着这段会话（任务树 MR4）

    last = tk.load(h["task"]) if str(h.get("task") or "").isdigit() else None
    strict = bool(t.get("member")) or bool(t.get("schedule")) or tk.is_system_origin(t) or tk.is_chat_task(t)
    if strict:
        tb = tk.chat_bucket_of(t)
        if not tb: return ""
        if h.get("task") and last is None: return ""
        if last is not None:
            if tk.chat_bucket_of(last) != tb: return ""
            if tk.is_chat_task(t):
                m = tk.members.get(tk._me(), t.get("member")) if t.get("member") else None
                reset_at = tk.chat_reset_at(m, tb) if m else 0
                if reset_at and (last.get("created") or 0) <= reset_at: return ""
    if last is not None and tk.agent_of(last).name != ag.name: return ""
    if not ag.fork:   # 续接同一段对话：上一个用它的任务必须收完（同一件事同时只有一个在跑，thing_busy 管）
        if not (last and last["id"] != t["id"] and last.get("status") == "done"): return ""
        if ag.name == "agy":
            lw, tw = (last.get("worktree") or ""), (t.get("worktree") or "")
            if (bool(lw) != bool(tw)) or (lw and tw and os.path.realpath(lw) != os.path.realpath(tw)):
                acp_cwd_note(tk, t, last)   # agy 续的是服务端会话，cwd 换不了（两种传输都一样）：换工作树新开，档案记一笔
                return ""
        return h["head"]
    for x in tk.all_tasks():
        if x.get("session_id") == h["head"] and x["id"] != t["id"]:
            if x.get("compacting"): return ""            # 正在压缩，缓存要重写
            if x.get("status") != "done": return ""      # 那个任务停在提问、失败或中断：半截的会话不拿来接新活
    return h["head"]


def sibling_head(t):
    """这件事在这个模型、这个桶上的会话头；空桶 fail-closed 返回空。"""
    loc = tk._head_loc(t)
    if not loc: return {}
    kind, bucket, key = loc
    s = tk.sibling(t)
    if kind == "chat":
        return ((s.get("chat_heads") or {}).get(bucket) or {}).get(key) or {}
    return (s.get("heads") or {}).get(key) or {}


def committed(t):
    """分支上有自己的提交（产品、需求交文档）。看不出来的按没有。"""
    if not os.path.isdir(t.get("worktree", "")): return False
    if t.get("clone"): return bool(tk.clone_git(t, "diff", "--name-only", t["base_sha"] + "...HEAD").strip())
    return bool(tk.git(t["worktree"], "diff", "--name-only", (t.get("base") or "HEAD") + "...HEAD").stdout.strip())


def role_check(t):
    """角色禁了改文件的工具，但 Bash 还能写。干完看一眼分支：评审不该有任何改动，产品和需求只该新增文件。"""
    deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
    if "Edit" not in deny or not os.path.isdir(t.get("worktree", "")): return ""
    base = t.get("base") or "HEAD"
    if t.get("clone"):
        out = tk.clone_git(t, "diff", "--name-status", t["base_sha"] + "...HEAD") + tk.clone_git(t, "status", "--porcelain", "--untracked-files=no")
    else:
        out = tk.git(t["worktree"], "diff", "--name-status", base + "...HEAD").stdout + tk.git(t["worktree"], "status", "--porcelain", "--untracked-files=no").stdout
    rows = [l.split(None, 1) for l in out.splitlines() if l.strip()]
    bad = [p for s, p in rows if "Write" in deny or not s.startswith(("A", "??"))]
    return T('（角色检查：{0}不该改已有文件，但这些有改动：{1}）', tk.role_label(t['role']), T('、').join(sorted(set(bad))[:8])) if bad else ""


def _change_src(t):
    """看改动用的 (在哪跑 git 的函数, 比较起点, 终点)：工作树在就看工作树（含没提交的），删了按分支看。看不了返回 None。"""
    wt = t.get("worktree") or ""
    if t.get("clone"):
        if not os.path.isdir(wt) or not t.get("base_sha"): return None
        return (lambda *a: tk.clone_git(t, *a)), t["base_sha"], None   # 定时运行的 clone：git 只在沙箱里跑
    run = lambda *a, at=None: tk.git(at or t["repo"], *a).stdout
    if os.path.isdir(wt):
        mb = tk.git(wt, "merge-base", t.get("base") or "HEAD", "HEAD").stdout.strip()
        return (lambda *a: tk.git(wt, *a).stdout), mb or (t.get("base") or "HEAD"), None
    br = t.get("branch") or ""
    if not br or tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + br).returncode: return None
    mb = tk.git(t["repo"], "merge-base", t.get("base") or "HEAD", br).stdout.strip()
    return (lambda *a: run(*a)), mb, br


def changes(t):
    """任务改了哪些文件（#107）：[(状态, 路径, 增, 删)]，含没提交的、新建没提交的。看不了返回 None。"""
    src = tk._change_src(t)
    if not src: return None
    g, a, b = src
    rng = [a] + ([b] if b else [])
    st = {}
    for l in g("diff", "--name-status", "--no-renames", *rng).splitlines():
        p = l.split("\t")
        if len(p) >= 2: st[p[-1]] = p[0][:1]
    out = []
    for l in g("diff", "--numstat", "--no-renames", *rng).splitlines():   # 改名按删一个、加一个列，路径不用解析 {a => b}
        p = l.split("\t", 2)
        if len(p) == 3: out.append((st.get(p[2], "M"), p[2], p[0], p[1]))
    if not b:
        for l in g("status", "--porcelain", "--untracked-files=all").splitlines():
            if l.startswith("?? "): out.append(("A", l[3:], "new", ""))
    return out


def change_diff(t, path, limit=3500):
    """一个文件的改动（#107），太长截断。返回 (文字, 出错)。"""
    src = tk._change_src(t)
    if not src: return "", T('工作树和分支都不在了，看不了')
    g, a, b = src
    if path not in {p for _, p, _, _ in tk.changes(t) or []}: return "", T('{0} 没有改动（文件名照 /task diff 列的写）', path)
    wt = t.get("worktree") or ""
    top = wt if os.path.isdir(wt) else t["repo"]
    full = os.path.join(top, path)
    fp = os.path.realpath(full)
    if not fp.startswith(os.path.realpath(top) + os.sep): return "", T('路径指到工作树外面了，不给看')
    why = (T('私密路径') if tk.named_private(full) else "") or tk._mod("grants").never(tk._me(), fp) or (T('名字像凭据') if tk._mod("grants").SECRET_NAME.search(os.path.basename(path)) else "")
    if why: return "", T('这个文件不给看（{0}）', why)   # 服务替人读文件，跟智能体读一样守私密和凭据
    d = g("diff", "--no-renames", a, *([b] if b else []), "--", path)
    if not d.strip():   # 新建没提交的
        try:
            with open(fp, encoding="utf-8", errors="replace") as f: d = T('新文件（没提交）：\n') + "".join("+" + x for x in f.readlines()[:400])
        except OSError: return "", T('读不了 {0}', path)
    return (d if len(d) <= limit else d[:limit] + T('\n…（还有 {0} 字，完整的在终端看：cd {1} && git diff）', len(d) - limit, shlex.quote(t.get('worktree') or t['repo']))), ""


# ---------- 任务历史（tasks.py history） ----------
HISTORY_LAST, HISTORY_MAX = 10, 50
_H_FINAL = ("done", "failed", "question")


def _h_label(tk, n):
    return getattr(tk.agents.AGENTS.get(n), "label", None) or ("Claude" if n == "claude" else str(n))


def _h_agent(tk, t):
    """这件任务当时用的智能体：现在记的那家；中途换过的（tried_agents 不止一家）把先后写出来。"""
    cur = t.get("agent") or "claude"
    used = list(dict.fromkeys([*(t.get("tried_agents") or []), cur]))
    return tk.tr("history.agent_switched", agent=_h_label(tk, cur), all=T('、').join(_h_label(tk, n) for n in used)) if len(used) > 1 else _h_label(tk, cur)


def _h_head(tk, t):
    return dict(ref=tk.ref(t), title=str(t.get("title") or ""), agent=_h_agent(tk, t),
                span=tk.tr("history.span", start=tk.tzfmt("%m-%d %H:%M", t.get("started") or t.get("created")),
                           end=tk.tzfmt("%m-%d %H:%M", t["finished"]) if t.get("finished") else tk.tr("history.unfinished")),
                outcome=tk.LABEL.get(t.get("status") or "", t.get("status") or ""))


def _h_notes(tk, t):
    """这件事的交接笔记里属于这一件任务的那几段（标题带着它的编号）；别的任务的不给。"""
    p = tk._sib_path(t, ".md")
    if not os.path.isfile(p): return ""
    with open(p, encoding="utf-8") as f: s = f.read()
    return "\n".join(x.strip() for x in re.split(r"(?m)^## ", s) if x.startswith(tk.ref(t) + " ")).strip()


def history_wire(tk, key, req):
    """tasks.py history：成员看自己名下的任务（key 是成员的键）。只读任务记录，只认 member 是它自己的：别人的任务、实例别处的一概不给。
    不带 --task：列最近几件，每件编号、标题、当时用的智能体、起止时间、结局；带 --task：那一件的主人原话、它交给主人的回复、交接记录、交回总结，
    每段有界，超长截断并写明。对话记录本身不在这里（它读不到）。返回 {"ok": 文字} 或 {"err": 文字}。
    需求根不列：它只存需求、不进运行队列，不是成员干过的活（记录上带了成员也不算）；--task 指到它照“不是你名下的任务”拒。"""
    mine = sorted((x for x in tk.all_tasks() if x.get("member") == key and not tk.is_need_root(x)), key=lambda x: x.get("created") or 0, reverse=True)
    ref = str(req.get("task") or "").strip()
    if not ref:
        last = HISTORY_LAST
        if req.get("last") is not None:
            v = str(req["last"]).strip()
            if not v.isdigit() or not 1 <= int(v) <= HISTORY_MAX: return {"err": tk.tr("history.bad_last", max=HISTORY_MAX)}
            last = int(v)
        if not mine: return {"ok": tk.tr("history.empty")}
        return {"ok": "\n".join([tk.tr("history.head", n=min(last, len(mine)), cmd=tk.TASKS_CMD + " history"), *(tk.tr("history.row", **_h_head(tk, x)) for x in mine[:last])])}
    x, cands = tk.resolve(ref, mine)
    if not x:
        return {"err": tk.tr("history.ambiguous", cands=T('、').join(tk.ref(c) for c in cands)) if len(cands) > 1 else tk.tr("history.not_yours", ref=ref)}
    at = lambda ts: tk.tzfmt("%m-%d %H:%M", ts)
    out = [tk.tr("history.detail", **_h_head(tk, x))]
    words = [tk.tr("history.owner_item", n=i["n"], at=at(i.get("ts")), personal=tk.tr("history.personal") if tk.personal(i) else "", text=tk.cut(str(i.get("text") or ""), 600))
             for i in tk.inbox_items(x["id"]) if i.get("owner")]
    out += [tk.tr("history.owner"), *(words[-21:] or [tk.tr("history.none")])]
    evs = [e for e in tk.events(x["id"]) if e.get("kind") in _H_FINAL + ("progress",)]
    last = next((e for e in reversed(evs) if e.get("kind") in _H_FINAL), None)   # 最后一轮的结局放交回总结，回复里只列之前的
    replies = [tk.tr("history.reply", at=at(e.get("ts")), kind=tk.tr("history.kind." + e["kind"]), text=tk.cut(str(e.get("body") or e.get("text") or ""), 600))
               for e in [e for e in evs if e is not last][-6:]]
    out += [tk.tr("history.replies"), *(replies or [tk.tr("history.none")])]
    ho = x.get("handover") or {}
    notes = [tk.tr("history.handover", at=at(ho.get("at")), old=_h_label(tk, ho.get("from")), new=_h_label(tk, ho.get("to")), why=str(ho.get("why") or ""))] if ho.get("from") else []
    if text := _h_notes(tk, x): notes.append(tk.cut(text, 1500))
    out += [tk.tr("history.handovers"), *(notes or [tk.tr("history.none")])]
    out += [tk.tr("history.handback"), tk.cut(str(last.get("text") or ""), 1500) if last else tk.tr("history.none")]
    return {"ok": "\n".join(out)}
