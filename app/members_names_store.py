"""members_names_store：members 拆出的成员名录存储、规范化与原子落盘部件。

Input:  mb（members.py 加载时放进的全局名字代理）、tk 的实例状态/锁/fsio、state/members.json
Output: load/save/strict_load、记录读写、别名/改名/重名整理与写盘前成员引用核对；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的名字入口之一（members_names_store.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import contextlib, json, os, time, unicodedata

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
__all__ = ['_p', '_lock', 'load', 'table_of', '_norm', 'aliases_of', '_alias_hit', 'strict_load', 'rows', '_state_rel', '_is_name_not_key', 'name_not_keyed_as', 'name_not_key', 'check_state', 'state_not_json', '_read', 'clashes', '_spare_name', 'settle', 'member_name_error', 'name_problem', '_taken', '_taken_msg', 'taken', '_key', '_table_names', 'pick_name', 'create', 'patch', 'patch_agent', 'editing', '_project_names', 'alias_add', 'alias_remove', 'rename', 'save']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

# <名字入口>
def _p(tk): return os.path.join(tk.ROOT, "state", "members.json")

def _lock(tk): return tk._Lock(os.path.join(tk.ROOT, "state", ".members.lock"))

def load(tk):
    try:
        with open(mb._p(tk), encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): d = {}
    d.setdefault("members", {}); d.setdefault("approvals", []); d.setdefault("seq", 0)
    return d

def table_of(d):
    """从已经读出来的整份成员文件 d 里取成员表（给部件在锁里就地改；下标成员表只留在名字入口里）。"""
    return d["members"]

def _norm(s): return unicodedata.normalize("NFKC", s or "").casefold()   # 大小写、全半角归一：比重名用

def aliases_of(m):
    """成员的别名表（主人显式加的，按成员的键存在记录里，改名跟着走；成员退场就失效——认名字只认在岗成员的）。没有是空表。"""
    return [x for x in (m or {}).get("aliases") or [] if isinstance(x, str) and x.strip()]

def _alias_hit(ms, alias, me=None):
    """别名 alias 是不是已经被别的在岗成员占着（按归一后的写法比），返回占着的那个成员，没占返回 None。me：正在加别名/改名的成员自己的键。"""
    want = mb._norm(alias)
    return next((x for x in ms.values() if x.get("status") == "active" and x["name"] != me and want in (mb._norm(a) for a in mb.aliases_of(x))), None)

def strict_load(tk):
    """范围判定（#160 的 effective_scope）用的整份成员表：读不到、读坏、形状不对都抛 ValueError（原因是一句英文短话），
    不像 load 那样读坏了当空的。范围判定 宁可拒绝，不能把读坏当成“没有这个成员所以不拦”。"""
    try:
        with open(mb._p(tk), encoding="utf-8") as f: d = json.load(f)
    except FileNotFoundError: raise ValueError("members.json is missing") from None
    except (OSError, UnicodeDecodeError, ValueError, RecursionError): raise ValueError("members.json is unreadable or corrupt") from None
    if not isinstance(d, dict) or not isinstance(d.get("members"), dict): raise ValueError("members.json shape is wrong")
    return d

def rows(tk, sort=False, strict=False):
    """整张成员表的 [(键, 记录)]，含退场的：给要遍历全表的地方用（#165 的派活撤临时成员、启动时逐个成员核规则文件）。
    strict=True 用 strict_load 读：读不到、读坏、形状不对照常抛 ValueError（升级回执这类要知道列不出来的地方用）。
    app/ 里别处不自己 load(tk)["members"]；记录里的键是 m["name"]，给人看用 display(m)。"""
    ms = (mb.strict_load(tk) if strict else mb.load(tk))["members"]
    return sorted(ms.items()) if sort else list(ms.items())

def _state_rel(path):
    """状态文件相对 state/ 的路径（给拒写的话用）；不在 state/ 下返回空串。"""
    p = str(path).replace(os.sep, "/")
    i = p.find("/state/")
    return p[i + 7:] if i >= 0 else (p[6:] if p.startswith("state/") else "")

def _is_name_not_key(ms, s):
    """s 是某个成员（在岗的、退场的都算）的名字，却不是键：改名过的（名字给了别人或自己换了名）、键带 -2 的。存进成员引用字段，日后按它找人就认错人。"""
    s = (s or "").strip()
    return bool(s) and s not in ms and any(mb.display(m) == s for m in ms.values())

def name_not_keyed_as(tk, key):
    """成员 key 改过名时，它现在的名字（不是键的那个写法）；没改过名返回空串。老数据里按名字存过的东西（留言箱），读的时候按它找回来。"""
    m = mb.get(tk, key)
    return mb.display(m) if m and mb.display(m) != key else ""

def name_not_key(tk, s):
    """s 是某个成员的名字却不是键（给入口外面问“这个值是不是名字”用）。"""
    return mb._is_name_not_key(mb.load(tk)["members"], s)

def check_state(tk, path, obj, appended=False):
    """唯一的落盘口（fsio 的 write、append、create）写 state/ 下的 json、jsonl 之前调它；obj 是这次要落盘的内容（jsonl 是这一行的对象；
    appended 是逐行追加，这一行一定是新写的，不去读盘上原来那份）。
    按“文件 → 成员引用字段表”（STATE_FIELDS）核对：字段表里的字段，值是某个成员的名字却不是键，或者写了 =键 却没有这个键，抛 ValueError 拒写，
    说清哪个文件、哪个字段、什么值、该怎么写。字典、列表逐层看；成员引用字段的值是容器时，容器里面也查（投递目标 to={"to": "成员", "name": 键} 里的 name）；
    以成员为键的字典（KEYED_BY_MEMBER：权限规则的主体、留言箱）查键。
    静态棘轮只认写法，换写法就看不见；这里看的是落盘前的内容，写法无关——一个个保存函数去接总会漏（漏过 webhook、留言箱、动作记录、投递目标的里面），所以放在这一个口上。
    口径（主幕僚认可，2026-12）：只拦这次新写进去的值——同一个位置上盘上原来有的不重新判；谁的名字都不是的悬空写法放过，读的时候按找不到处理。"""
    rel = mb._state_rel(path)
    if not rel: return obj
    name = os.path.basename(str(path))
    fields = mb.STATE_FIELDS.get(name, mb.STATE_FIELDS["*"])
    ms = mb.load(tk)["members"]
    where = mb._i18n_tr(tk, "member.where_state", file=rel)
    old = None if appended else mb._read(path)

    def check(field, v):
        if v is None or isinstance(v, (bool, int, float, list, tuple, dict)): return
        word = mb._member_word(str(v).strip())
        if not (mb._is_name_not_key(ms, word) or (word.startswith("=") and word[1:].strip() not in ms)): return
        m = next((x for x in ms.values() if mb.display(x) == word), None)
        raise ValueError(mb._i18n_tr(tk, "member.ref_not_key" if m else "member.ref_bad_key", where=where, field=field, value=str(v).strip(),
                                  name=mb.display(m) if m else "", ident=m["name"] if m else ""))

    def keyed(new, was, what):
        if isinstance(new, dict):
            for k in new:
                if isinstance(k, str) and k != mb.OWNER_PARENT and k not in mb.OLD_PARENTS and not (isinstance(was, dict) and k in was): check(what, k)   # 主人、主控、项目经理（老写法）不是成员

    def walk(new, was, inside=False):
        if isinstance(new, dict):
            for k, v in new.items():
                had = was.get(k) if isinstance(was, dict) else None
                if isinstance(k, str) and k in fields:
                    if v != had: check(k, v)
                    walk(v, had, True)   # 容器里面也查
                else:
                    walk(v, had, inside)
                    if inside and k == "name" and v != had: check(mb._i18n_tr(tk, "member.target_name"), v)   # 投递目标 {"to": "成员", "name": 键}
        elif isinstance(new, (list, tuple)):
            for i, v in enumerate(new): walk(v, was[i] if isinstance(was, (list, tuple)) and i < len(was) else None, inside)

    if name in mb.KEYED_BY_MEMBER and isinstance(obj, dict):
        if name == "member-mail.json": keyed(obj, old, mb._i18n_tr(tk, "member.mail_box"))
        elif isinstance(obj.get("rules"), dict): keyed(obj["rules"], (old or {}).get("rules"), mb._i18n_tr(tk, "member.rules_subject"))
    walk(obj, old)
    return obj

def state_not_json(tk, path, err):
    """fsio 的落盘口用：要写进 state 的 json、jsonl 内容不是 JSON，里面的成员引用核不了，就不让写（话给调用方看）。"""
    return mb._i18n_tr(tk, "member.state_not_json", file=mb._state_rel(path), err=str(err)[:120])

def _read(p):
    """盘上原来那份：json 读成对象，jsonl 读成每一行的对象（整份重写时逐行对得上，原来就有的不算新写的）。"""
    try:
        with open(p, encoding="utf-8") as f: text = f.read()
    except OSError: return None
    try: return json.loads(text)
    except ValueError:
        try: return [json.loads(x) for x in text.splitlines() if x.strip()]
        except ValueError: return None

def clashes(ms):
    """在岗成员里重名的几组：{名字: [成员记录，按建档时间从早到晚]}。"""
    groups = {}
    for m in ms.values():
        if m.get("status") == "active": groups.setdefault(mb.display(m), []).append(m)
    return {n: sorted(g, key=lambda m: (m.get("created") or 0, m["name"])) for n, g in groups.items() if len(g) > 1}

def _spare_name(ms, base, me):
    """重名的后来者换成的名字：原名加 -2、-3……（和给新成员起键一个写法），太长就截短到新名字的上限，取第一个没被别的在岗成员的名字或键占着的。"""
    return next(c for i in range(2, 10000) if not mb._taken(ms, c := f"{base[:mb.NAME_MAX - len(str(i)) - 1]}-{i}", me))

def settle(tk):
    """把在岗成员里的重名理开。升级、退回上一版、旧版又建了同名的成员、再升级，就会出现两个在岗成员显示同一个名字，按名字找人分不清是谁。
    规矩：先建的那个留着原名，后来的加区分（_spare_name），记下 name_clash，/members 里提示主人给它改名。没有重名不写文件；可以做多遍。
    服务起来时做一次（bridge 的 migrate_start），按名字找人的时候遇到重名也会先做。返回 [(键, 原名, 新名)]。"""
    with mb._lock(tk):
        d = mb.load(tk); ms = d["members"]; done = []
        for name, group in mb.clashes(ms).items():
            for m in group[1:]:
                new = mb._spare_name(ms, name, m["name"])
                m.update({mb.DISPLAY: new, mb.CLASH: name, "updated": time.time()}); done.append((m["name"], name, new))
        if done: mb.save(tk, d)
    if done: tk.decide(T('重名区分'), members=T('；').join(f"{k}：{a}→{b}" for k, a, b in done)[:500])
    return done

def member_name_error(tk, name): return mb.name_problem(tk, name)   # 成员名的唯一判法入口：别处不再各写一套

def name_problem(tk, name):
    """一个新起的名字（建成员、改名）合不合规矩，不管有没有被占：返回退回的话，合规返回空串。升级前就有的名字不受这条管。"""
    name = (name or "").strip()
    if not 1 <= len(name) <= mb.NAME_MAX or any(not (c.isalnum() or c in "._-") for c in name): return tk.tr("member.bad_name")
    # 英文实例里投递目标和主控的英文写法（owner、coordinator、member、supervisor……）也另有含义，同样不能当名字
    if mb._norm(name) in {mb._norm(w) for w in mb.RESERVED} or (tk.LANG == "en" and (tk.i18n.canon("deliver_target", name) or tk.i18n.canon("layer", name))): return tk.tr("member.name_reserved", name=name)
    return ""

def _taken(ms, name, me=None):
    """名字 name 是不是已经有在岗成员占着（按大小写、全半角归一后比），返回占着的那个成员，没占返回 None。
    占着的分两种：别的在岗成员的名字；任何一个在岗成员的键（改名前的名字、同名前辈留下的键都算，自己的键也不例外，所以改过名的成员改不回原名）。
    退场的不占名字。me：正在改名的那个成员自己的键。"""
    want = mb._norm(name)
    return next((x for x in ms.values() if x.get("status") == "active" and ((x["name"] != me and want == mb._norm(mb.display(x))) or want == mb._norm(x["name"]))), None)

def _taken_msg(tk, hit, name):
    """名字被占时的话：占着的是别的成员的名字，还是某个成员改名前的名字（内部还当键用）。"""
    if mb.display(hit) != hit["name"] and mb._norm(name) == mb._norm(hit["name"]): return tk.tr("member.name_is_key", name=mb.display(hit))
    return tk.tr("member.name_taken", name=mb.display(hit))

def taken(tk, name, me=None): return mb._taken(mb.load(tk)["members"], name, me) is not None

def _key(ms, want):
    """新成员的键：想用的串没被任何成员占着（含退场的）就是它；被占了（退场的同名成员、改过名留下的旧键）加 -2、-3……取第一个空着的。"""
    if want not in ms: return want
    return next(k for i in range(2, 10000) if (k := f"{want[:19 - len(str(i))]}-{i}") not in ms)

def _table_names(tk): return tk.tr("member.names").split()

def pick_name(tk):
    """没给名字的新成员叫什么：内置名字表里按顺序取第一个没被在岗成员的名字或别名占用的（中文实例中文名，英文实例英文名）。都占用了返回空串。"""
    ms = mb.load(tk)["members"]
    return next((n for n in mb._table_names(tk) if not mb._taken(ms, n) and not mb._alias_hit(ms, n)), "")

def create(tk, rec, name, auto=False, key=""):
    """建成员的最后一步，在状态锁里：核名字没被别的在岗成员占，定键，落盘。rec 是记录的其余字段（不带 name），name 是想用的名字；
    auto：名字是从名字表里取的，锁外取的那个这会儿被占了就在锁里重挑；key：服务自己生成键的时候用它（占着就退回）。返回 (记录, "") 或 (None, 退回的话)。"""
    with mb._lock(tk):
        d = mb.load(tk); ms = d["members"]
        if auto and (mb._taken(ms, name) or mb._alias_hit(ms, name)): name = next((n for n in mb._table_names(tk) if not mb._taken(ms, n) and not mb._alias_hit(ms, n)), "")
        if not name: return None, tk.tr("member.names_used_up")
        if (hit := mb._taken(ms, name)): return None, mb._taken_msg(tk, hit, name)
        if (hit := mb._alias_hit(ms, name)): return None, tk.tr("member.alias_taken_alias", alias=name, who=mb.display(hit))   # 新成员的名字也不能跟别人的别名撞：不然别名认岔
        key = key or mb._key(ms, name)
        if key in ms: return None, tk.tr("member.key_taken", key=key)
        if rec.get("perms"): rec = dict(rec, perms_at=time.time())   # perms.to 是一条存下来的引用：记下写下的时候，读的时候核成员建得比它早
        rec = dict(rec, name=key, **({mb.DISPLAY: name} if key != name else {}))
        ms[key] = rec; mb.save(tk, d)
    return rec, ""

def patch(tk, key, **fields):
    """在状态锁里改一个成员的几个字段。没有这个成员返回 None，否则返回改后的记录。"""
    return mb.patch_agent(tk, key, **fields)[0]

def patch_agent(tk, key, **fields):
    """跟 patch 一样在状态锁里改，另外返回锁里改之前那一刻的智能体（成员不在返回 (None, "")）。
    换智能体要不要写交接按它判，不按调用方在锁外读到的：两个请求同时把同一家智能体写给同一个成员、都先读到了旧的那家时，
    只有真改掉的那一个前后不同，交接不会写重。"""
    with mb._lock(tk):
        d = mb.load(tk); m = mb.at(d, key)
        if m is None: return None, ""
        before = m.get("agent") or "claude"
        if fields.get("perms"): fields = dict(fields, perms_at=time.time())
        m.update(fields); mb.save(tk, d)
    return m, before

def editing(tk):
    """在状态锁里改成员表：with editing(tk) as (ms, d): ms 是成员表（{键: 记录}），d 是整份文件（seq、approvals、tmp_seq 这些）；就地改，正常退出时落盘。"""
    def run():
        with mb._lock(tk):
            d = mb.load(tk)
            yield d["members"], d
            mb.save(tk, d)
    return contextlib.contextmanager(run)()

def _project_names(tk):
    """全部项目名和项目别名（归一前的原样）：成员别名不能跟它们撞。"""
    out = []
    for k, e in mb.pload(tk).items():
        out.append(k); out += mb.entry_aliases(e)
    return out

def alias_add(tk, name, alias, by=""):
    """主人给在岗成员加别名：别名跟名字一样认（直达、/talk、tasks.py 写成员名的地方）。
    别名要过名字规则，不能跟在岗成员的名字或键、别的成员的别名、项目名（含项目别名）撞——撞了说清跟谁撞。返回 (成没成, 说明)。"""
    key = mb.resolve(tk, name)
    if not key: return False, mb.missing(tk, name)
    m = mb.get(tk, key)
    if m.get("status") != "active": return False, tk.tr("member.alias_retired", name=mb.display(m))
    alias = (alias or "").strip()
    err = mb.name_problem(tk, alias)
    if err: return False, err
    if mb._norm(alias) == mb._norm(mb.display(m)): return False, tk.tr("member.alias_is_name", name=mb.display(m))
    with mb.editing(tk) as (ms, _d):
        cur = ms.get(key)
        if not cur or cur.get("status") != "active": return False, tk.tr("member.alias_retired", name=mb.display(m))
        have = mb.aliases_of(cur)
        if alias in have: return False, tk.tr("member.alias_already", name=mb.display(cur), alias=alias)
        if (hit := mb._taken(ms, alias, me=key)): return False, tk.tr("member.alias_taken_name", alias=alias, who=mb.display(hit))
        if (hit := mb._alias_hit(ms, alias, me=key)): return False, tk.tr("member.alias_taken_alias", alias=alias, who=mb.display(hit))
        proj_hit = next((p for p in mb._project_names(tk) if mb._norm(p) == mb._norm(alias)), None)
        if proj_hit: return False, tk.tr("member.alias_taken_project", alias=alias, project=proj_hit)
        cur["aliases"] = have + [alias]
        cur["updated"] = time.time()
    tk.decide(T('成员加别名'), member=key, alias=alias, by=by)
    return True, tk.tr("member.alias_added", name=mb.display(m), alias=alias)

def alias_remove(tk, name, alias, by=""):
    """主人删成员的别名：删完这个名字不再认到它。返回 (成没成, 说明)。"""
    key = mb.resolve(tk, name)
    if not key: return False, mb.missing(tk, name)
    m = mb.get(tk, key)
    alias = (alias or "").strip()
    with mb.editing(tk) as (ms, _d):
        cur = ms.get(key)
        have = mb.aliases_of(cur)
        if not cur or alias not in have: return False, tk.tr("member.alias_missing", name=mb.display(m), alias=alias)
        cur["aliases"] = [x for x in have if x != alias]
        if not cur["aliases"]: cur.pop("aliases", None)
        cur["updated"] = time.time()
    tk.decide(T('成员删别名'), member=key, alias=alias, by=by)
    return True, tk.tr("member.alias_removed", name=mb.display(m), alias=alias)

def rename(tk, old, new, by=""):
    """主人给成员改名：old 是它现在的名字，new 是新名字。只改名字字段，键不动，所以档案、会话、任务、触发器、已批权限都跟着走；唯一性在状态锁里核。
    返回 (成没成, 说明)。"""
    key = mb.resolve(tk, old)
    if not key: return False, mb.missing(tk, old)
    m = mb.get(tk, key)
    if m.get("status") != "active": return False, tk.tr("member.rename_retired", name=mb.display(m))
    new = (new or "").strip()
    if new == mb.display(m): return False, tk.tr("member.rename_same", name=new)
    err = mb.name_problem(tk, new)
    if err: return False, err
    with mb._lock(tk):
        d = mb.load(tk); cur = mb.at(d, key)
        if not cur or cur.get("status") != "active": return False, tk.tr("member.rename_retired", name=mb.display(m))
        if (hit := mb._taken(d["members"], new, me=key)): return False, mb._taken_msg(tk, hit, new)
        if (hit := mb._alias_hit(d["members"], new, me=key)): return False, tk.tr("member.alias_taken_alias", alias=new, who=mb.display(hit))   # 新名字跟别人的别名撞也拦：不然别名就认岔了
        was = mb.display(cur)
        cur[mb.DISPLAY] = new   # 改回原名是不行的（原名字成了键，_taken 那里拦着），所以这里总会写下名字字段
        cur.pop(mb.CLASH, None)   # 主人起了名字，不再是服务临时加的
        cur["updated"] = time.time(); mb.save(tk, d)
    tk.decide(T('成员改名'), member=key, was=was, name=new, by=by)
    return True, tk.tr("member.renamed", old=was, new=new)

def save(tk, d):
    os.makedirs(os.path.dirname(mb._p(tk)), exist_ok=True)
    tk.fsio.write_json(mb._p(tk), d, 1)

# </名字入口>
