"""members_names_lookup：members 拆出的成员名/别名唯一查询、解析与冲突检测部件。

Input:  mb 代理、tk、state/members.json、实例语言
Output: get/at/display/name_of、resolve/by_name/locate/by_ref、投递目标解析、缺失提示与占位名/飞书绑定判断；members.py 按 __all__ 绑回门面
Pos:    members.py 拆出来的名字入口之一（members_names_lookup.py）。只放代码不放状态：门面常量和别的部件函数都经 mb. 现取，本文件不反向导入门面
"""

import importlib.util, os, sys   # i18n 包装助手用
import difflib, os, re

mb: object   # members.py 加载本模块前放进来，用到门面/别的部件的名字时现取
# <名字入口>
__all__ = ['get', 'at', 'display', 'name_of', 'scope_owner_gone', 'resolve', 'by_name', 'resolve_loose', 'locate', 'by_ref', '_member_word', '_active_key', 'ref_key', 'ref_text', 'shown_ref', 'ref_dest', 'scoped_target', 'typed_target', 'stored_to', 'names', 'near', 'missing', '_auto_base', 'placeholder', 'name_hint', 'thing_of', 'any_member', '_feishu_channel', 'feishu_default_app_name', 'feishu_app_names', 'feishu_app_of', 'feishu_app_member', '_feishu_app_change', 'subject_text', '_join']

def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

DISPLAY = "display"
CLASH = "name_clash"   # 记录里：这个名字是服务为了区分重名临时加的，值是它原本的名字；/members 里提示主人给它改名
NAME_MAX = 12   # 新名字最多几个字；升级前的长名字原样可用
PLACEHOLDER = re.compile(r"负责人\d*$|-S\d+$|-lead\d*$")   # 服务以前起的占位名的尾巴：<项目>负责人、<项目>-S<N>（老定时）、<项目>-lead。前面是不是项目短名，见 placeholder()
RESERVED = ("主人", "主控", "项目经理", "上级", "派活人", "成员", "聊天", "记录", "owner", "controller")   # 上级、投递目标这些写法里另有含义的词，不能当名字
UPWARD = ("", "主控", "上级", "派活人", "项目经理")   # “发给”写成这些的，都按成员的上级算
MEMBER_REF = re.compile(r"成员\s+(\S+)$")        # 投递目标里写给成员的写法：“成员 X”

def get(tk, key):
    """按键取成员记录（退场的也取得到）；没有返回 None。拿到的是副本，要改用 patch 或 editing。"""
    return mb.load(tk)["members"].get((key or "").strip())

def at(d, key):
    """从已经读出来的整份文件 d 里按键取记录：拿着状态锁、马上要改它的那段用（get 是另读一份，改了不落盘）。"""
    return d["members"].get(key)

def display(m): return m.get(mb.DISPLAY) or m["name"]

def name_of(tk, key):
    """按键取给人看的名字；没有这个成员就照写键。"""
    m = mb.get(tk, key)
    return mb.display(m) if m else str(key)

def scope_owner_gone(tk, key):
    """按键问成员档案：它现在还能不能有 TaskScope（P1b MR3）。能，返回空串；不能，返回说给主人的原因。只有两种情况失败关闭：
    成员明确已退场（成员表里有它的记录，状态不在岗），或者成员表文件在但读坏了（读不出、形状不对，或者这一条记录读坏）。
    成员表里没有记录的名字（升级前按名派的旧任务、临时成员）、成员表文件根本不在，都不算：返回空串，调用方照原来的行为走——
    补范围时取不到档案就不补，不新增拒绝（按“读不到”拒绝会误伤升级前派的任务）。成员表只认 strict_load：读坏了不当成没有这个成员。
    成员表的路径、读法、记录的形状只在这一处看：tasks 那边只拿它返回的原因（补范围、建任务、开工都先问）。"""
    key = (key or "").strip()   # 跟 get 同一个键：补范围按它取档案，这里就按它判
    if not os.path.exists(mb._p(tk)): return ""   # 成员表文件不在：谈不上读坏，照原行为走（跟 load 读不到当空表一个口径）
    try: d = mb.strict_load(tk)
    except ValueError: return mb._i18n_tr(tk, "tasks.scope_member_unreadable", member=key)   # 文件在但读不出来：失败关闭
    if key not in d["members"]: return ""   # 成员表里没有这个记录：不拒绝，ensure_task_scope 取不到档案自然不补
    m = mb.at(d, key)
    shown = mb.display(m) if isinstance(m, dict) and m.get("name") else key
    if not isinstance(m, dict) or mb._member_shape(m): return mb._i18n_tr(tk, "tasks.scope_member_unreadable", member=shown)
    if m.get("status") != "active": return mb._i18n_tr(tk, "tasks.scope_member_retired", member=shown)
    return ""

def resolve(tk, name):
    """按名字找人，返回它的键；找不到返回 None，不回落到别的成员。名字要正好一样。
    先认在岗成员里叫这个名字的；没有在岗的叫这个名字，才认退场的（看档案用）。改过名的成员，原来的名字（现在是键）不认：要按内部标识找写“=键”。
    两个在岗成员叫同一个名字（退回上一版、它又建了同名的成员，再升级就会出现）：先按 settle 的规矩把后来的理开再认，所以总认得到先来的那个，
    不会卡住。老成员之间只差写法的变体（Max、max）名字并不相同，各找各的。"""
    name = (name or "").strip()
    if not name: return None
    if name.startswith("=") and mb.get(tk, name[1:]): return name[1:].strip()
    ms = mb.load(tk)["members"]
    on = [m for m in ms.values() if m.get("status") == "active" and mb.display(m) == name]
    if len(on) > 1:
        mb.settle(tk); ms = mb.load(tk)["members"]
        on = [m for m in ms.values() if m.get("status") == "active" and mb.display(m) == name]
    if len(on) == 1: return on[0]["name"]
    al = [m for m in ms.values() if m.get("status") == "active" and name in mb.aliases_of(m)]   # 主人显式加的别名跟名字一样认；两个撞不了（加的时候拦），认到几个都只会有一个
    if len(al) == 1 and not on: return al[0]["name"]
    off = [m for m in ms.values() if m.get("status") != "active" and mb.display(m) == name]
    return off[0]["name"] if not on and not al and len(off) == 1 else None

def by_name(tk, name): return mb.get(tk, mb.resolve(tk, name))

def resolve_loose(tk, name):
    """按名字找人，大小写和全半角不敏感（主人叫成员时的写法不一定跟名字一字不差：max、ＭＡＸ）：在岗成员的名字或主人加的别名归一后（_norm）跟 name 一样。
    只有一个对得上才返回它的键；一个都对不上，或者对上几个（升级前只差大小写起的名字，各是各的人），返回 None，调用方照严格写法（resolve）走。"""
    want = mb._norm((name or "").strip())
    if not want: return None
    hit = [m for m in mb.load(tk)["members"].values() if m.get("status") == "active" and any(want == mb._norm(x) for x in (mb.display(m), *mb.aliases_of(m)))]
    return hit[0]["name"] if len(hit) == 1 else None

def locate(tk, s):
    """写给人或智能体照着写的一句话里的成员（企微引用回复的抬头、任务照任务书投的“成员 X”、范围文件里的“发给”）：先认现在叫这个名字的在岗成员，
    认不到再当键认（改名前写下的老名字、老数据）。找不到返回 None。"""
    s = (s or "").strip()
    return mb.resolve(tk, s) or (s if s and mb.get(tk, s) else None)

def by_ref(tk, s, at=None):
    """存下来的引用（成员档案里的 perms.to、定时任务和范围文件里的“发给”；这个版本写下来的都是键，老版本写的名字就是键）认成谁的键。
    先当键认，认不到再当名字认（老数据里存成名字的）。不倒过来：写给老 Bo 的“发给 Bo”，在 Bo 退场、又来了一个叫 Bo 的以后，不能落到新的 Bo 手里。
    认到的成员必须不晚于这条引用写下的时候（at 是引用的建立时间）：成员是在引用之后才建的，说明这条引用写下时写的不是它（名字以后给了别人），不认；
    at 不知道的时候，按名字认到的一律不认。不认返回空串，调用方按“原成员已退场”办。找不到人返回 None。"""
    s = mb._member_word((s or "").strip())
    if not s: return None
    if s.startswith("="): return s[1:].strip() if mb.get(tk, s[1:].strip()) else None
    as_key = s if mb.get(tk, s) else ""
    k = as_key or mb.resolve(tk, s)
    if not k: return None
    born = (mb.get(tk, k) or {}).get("created") or 0
    return k if (as_key and (at is None or not born or born <= at)) or (not as_key and at and born and born <= at) else ""

def _member_word(s): return (mb.MEMBER_REF.match(s or "") or [None, s])[1]

def _active_key(tk, s):
    """一句话里写的成员（“成员 X”或裸的 X）是在岗成员时返回它的键，不是成员、不是在岗的返回空串。"""
    k = mb.resolve(tk, mb._member_word((s or "").strip()))
    return k if k and (mb.get(tk, k) or {}).get("status") == "active" else ""

def ref_key(tk, s):
    """写给成员的“发给”存进档案（perms.to）的样子：在岗的成员写键（裸的，不带“成员 ”），别的写法（主人、上级、主控、聊天、认不出的）原样。
    存键不存名字：以后这个名字给了别人（它退场后又建了同名的），这条引用还指着原来那个成员。"""
    return mb._active_key(tk, s) or (s or "").strip()

def ref_text(tk, s):
    """触发器的“发给”存下来的样子：写给在岗成员的一律存“成员 键”（投递的目标写法只认这一种），别的写法原样。
    老版本读到“成员 键”照样认：在它那边这个成员就叫这个名字。"""
    return T('成员 {0}', mb._active_key(tk, s)) if mb._active_key(tk, s) else (s or "").strip()

def shown_ref(tk, s):
    """写给成员的“发给”给人和智能体看的样子（定时任务书里的“结果投递给”、范围文件里的“发给”）：成员写它现在的名字，
    照着写就是现在的名字；键和名字一样的、不是成员的写法，原样。主控这类机器目标词按实例语言写（英文写法投递时照样认）。"""
    s = (s or "").strip()
    m = mb.get(tk, mb._member_word(s))
    if not m or m["name"] == mb.display(m):
        ident = tk.i18n.canon("deliver_target", s) if s == mb._member_word(s) else None   # “成员 名字”写法的不当目标词译
        return tk.i18n.label("deliver_target", ident, tk.LANG) if ident else s   # 机器目标词显示按语言；存盘的写法不变
    return T('成员 {0}', mb.display(m)) if s != mb._member_word(s) else mb.display(m)

def ref_dest(tk, m, s, at=None):
    """存下来的“发给”（范围文件、定时任务里的；s 是存下来的写法）这次该落到谁。返回 {"dest": 收件人, "ref": 它指的成员的键（不认的是空串）,
    "note": 要说明的（没有特别要说的是空串）, "shown": 给人看的“该投给谁”}。收件人是“主人”或成员的键；“主控”“上级”这些和空按成员 m 的上级算。
    它指的成员退场了、档案没了，或者老数据里按名字认到的成员比这条引用建得晚（不认）：交上级，note 里写清原因。
    聊天、记录、短名#N 这类不是找人的写法，还有引用的就是 m 自己的，返回空字典：调用方照老规矩办（只认一字不差）。"""
    s, up, who = (s or "").strip(), mb.parent_of(tk, m), mb.parent_shown(tk, m)
    if s in mb.UPWARD: return {"dest": up, "ref": up, "note": "", "shown": who, "as_is": True}   # 范围里写的就是“上级”：任务写“上级”照老规矩走（成员的结果发给谁）
    if s == mb.OWNER_PARENT: return {"dest": mb.OWNER_PARENT, "ref": mb.OWNER_PARENT, "note": "", "shown": tk.i18n.label("deliver_target", "owner", tk.LANG)}
    word = mb._member_word(s)
    if not mb.get(tk, word) and not mb.MEMBER_REF.match(s): return {}
    k = mb.by_ref(tk, s, at)
    x = mb.get(tk, k) if k else None
    if x and x["name"] == m.get("name"): return {}
    if x and x.get("status") == "active": return {"dest": x["name"], "ref": k, "note": "", "shown": tk.tr("perms.subject_member", name=mb.display(x))}
    if x: return {"dest": up, "ref": k, "note": tk.tr("member.ref_retired", name=mb.display(x), who=who), "shown": tk.tr("member.ref_retired_short", name=mb.display(x), who=who)}
    now = mb.resolve(tk, word)
    key = "member.ref_newer" if now else "member.ref_gone"
    return {"dest": up, "ref": "", "note": tk.tr(key, raw=word, name=mb.name_of(tk, now) if now else "", who=who), "shown": tk.tr(key + "_short", raw=word, who=who)}

def scoped_target(tk, m, to, r, at=None):
    """定时运行里任务写的一条投递（to）对不对得上范围里存下来的“发给”：r 是 ref_dest 算出的这次该落到谁。投给谁以那条引用为准，不按任务里写的名字重新找人。
    对得上返回给投递的目标写法（成员写“成员 =键”，主人写“主人”），对不上抛 ValueError，话里写该投给谁。
    对得上：写的就是那条引用指的成员——现在的名字、改名前的名字（键）、=键 都行；它退场了（这次交上级）的时候，写它原来的写法或者“上级”“主控”都行。"""
    s, want, dest = (to or "").strip(), None, r["dest"]
    if s in mb.UPWARD: want = mb.parent_of(tk, m)
    elif s == mb.OWNER_PARENT: want = mb.OWNER_PARENT
    elif mb.MEMBER_REF.match(s) and (mb.by_ref(tk, s, at) == r["ref"] or (r["ref"] and mb.locate(tk, mb._member_word(s)) == r["ref"])): want = dest   # 写的是现在的名字（locate）：名字和键不一样的成员（键带 -2 的）也对得上
    if want == dest: return s if r.get("as_is") else mb.OWNER_PARENT if dest == mb.OWNER_PARENT else tk.tr("member.ref_target", ident=f"={dest}")
    raise ValueError(tk.tr("deliver.scope_only", to=r["shown"]))

def typed_target(tk, s, task=None):
    """任务里照任务书写的一条投递（send --to 成员 X）认成谁的键，返回 (键, 说明)。locate 的规矩：先认现在叫这个名字的在岗成员，认不到再当改名前的名字；
    =键 是明确指人，照键认。任务书是存下来的指令：按名字认到的成员是在这个任务建了以后才建的（task 是发这条投递的任务），任务书写下时指的不是它——
    不投给它，返回 ("", 说明)，调用方交上级、在回执里说清。找不到返回 (None, "")。"""
    name, task = (s or "").strip(), task or {}
    k = mb.locate(tk, name)
    if not k: return None, ""
    m = mb.get(tk, task.get("member")) if task.get("member") else None
    born = (mb.get(tk, k) or {}).get("created") or 0
    if not m or m.get("status") != "active" or name.startswith("=") or not task.get("created") or not born or born <= task["created"]: return k, ""
    return "", tk.tr("member.ref_late", raw=mb._member_word(name), name=mb.display(mb.get(tk, k)), ident=k, who=mb.parent_shown(tk, m))

def stored_to(tk, m, to=""):
    """写进范围文件的“发给”（给机器读的，投递前按它核）：写给成员的存键（“成员 键”），主人、聊天、记录、短名#N 这些照原样。
    不写名字：名字会换、会给别人；也不写“主控”这个字面目标。给人读的那句另写名字（shown_ref）。"""
    d_ = mb.target_dest(tk, m, to) if to else mb.dest_of(tk, m)
    return to if d_ is None else d_ if d_ == mb.OWNER_PARENT else tk.tr("member.ref_target", ident=d_)

def names(tk): return [mb.display(m) for m in mb.live(tk)]

def near(tk, text, n=3):
    """和 text 写得相近的在岗成员的名字（写错时给人挑），最像的在前。"""
    want = mb._norm(text)
    got = sorted(((difflib.SequenceMatcher(None, want, mb._norm(mb.display(m))).ratio(), mb.display(m)) for m in mb.live(tk) if want), reverse=True)
    return [name for r, name in got if r >= 0.5][:n]

def missing(tk, name):
    """按名字找不到人时的话：说清没有这个名字，列几个相近的（没有相近的列在岗的），不猜。
    写的正好是某个成员的内部标识（它改过名，或者退场了）、或者有几位退场的成员都叫这个名字：说明现在叫什么、怎么找（=键），给一个能用的写法。"""
    name = (name or "").strip()
    join, close = tk.tr("misc.join"), mb.near(tk, name)
    suggest = tk.tr("member.near", names=join.join(close)) if close else tk.tr("member.have", names=join.join(mb.names(tk))) if mb.names(tk) else tk.tr("member.none")
    ms = mb.load(tk)["members"]
    extra = ""
    if name.startswith("="): pass
    elif (m := mb.get(tk, name)) and mb.display(m) != name:
        extra = tk.tr("member.clash_name" if m.get(mb.CLASH) else "member.retired_key" if m.get("status") != "active" else "member.was_name",
                      name=name, now=mb.display(m), ident=m["name"])
    else:
        same = [m for m in ms.values() if m.get("status") != "active" and mb.display(m) == name]
        if len(same) > 1: extra = tk.tr("member.same_name_retired", name=name, keys=join.join("=" + m["name"] for m in same))
    return tk.tr("member.not_found", name=name, suggest=suggest + extra)

def _auto_base(s): return re.sub(r"[\s#/\\:：,，、;；'\"]", "", s or "")   # 服务起占位名时项目（线）短名的写法：去掉空格和标点

def placeholder(m):
    """名字是不是服务以前自动起的占位名：<项目>负责人、<项目>负责人<N>、<项目>-S<N>（老定时）、<项目>-lead。<项目>是成员自己项目的短名（服务替方案起的负责人
    用它那条线的名字），光一个“负责人”也算。只认这几种拼法：主人自己起的名字只是带了“负责人”“-S2”“-lead”（主力负责人、销售-lead）不算占位名。"""
    if not m or m.get("temp"): return False
    hit = mb.PLACEHOLDER.search(mb.display(m))
    if not hit: return False
    stem = mb.display(m)[:hit.start()]   # 尾巴前面那段：得是它自己的项目或线的短名
    return stem == "" or any(b.startswith(stem) for b in map(mb._auto_base, (m.get("project"), m.get("line"))) if b)

def name_hint(m):
    """这个名字要不要在 /members 里提醒主人起个名字，提醒哪一种：重名区分时临时加的（clash）、服务以前起的占位名（placeholder）；不用提醒返回空串。"""
    if not m or m.get("temp"): return ""
    return "clash" if m.get(mb.CLASH) else "placeholder" if mb.placeholder(m) else ""

def thing_of(m):
    """成员名下的事默认叫什么：成员-键（前缀是 MEMBER_THING_PREFIX）。同一件事的档案、会话靠这个名字接上，所以用永久的键，不用会改的名字。"""
    return mb.MEMBER_THING_PREFIX + m["name"]

def any_member(tk):
    """成员表里有记录没有（退场的也算）：判断这个实例是不是头一回用。"""
    return bool(mb.load(tk)["members"])

def _feishu_channel(tk):
    """飞书渠道键，问渠道登记表；登记表导不进来时退回 tasks 的默认渠道。"""
    ch = tk._channels()
    return ch.FEISHU if ch else tk.DEFAULT_CHANNEL

def feishu_default_app_name(tk):
    """主控使用的飞书应用名：配置 default_app；没写时有 main 用 main，否则第一个。绑定成员时这个应用始终拒绝。"""
    fs = ((tk.CFG.get("channels") or {}).get(mb._feishu_channel(tk)) or {})
    entries = fs.get("apps")
    if entries is None: entries = [{"name": "main"}]
    if isinstance(entries, dict): entries = [entries]
    names = [str(x.get("name") or ("main" if i == 0 else f"app{i + 1}")) for i, x in enumerate(entries if isinstance(entries, list) else []) if isinstance(x, dict)]
    return str(fs.get("default_app") or ("main" if "main" in names else (names[0] if names else "main")))

def feishu_app_names(tk):
    """配置里交给共享网关的飞书应用名。没写 apps 时照网关的缺省：只有 main。"""
    fs = ((tk.CFG.get("channels") or {}).get(mb._feishu_channel(tk)) or {})
    entries = fs.get("apps")
    if entries is None: return ["main"]
    if isinstance(entries, dict): entries = [entries]
    return [str(x.get("name") or ("main" if i == 0 else f"app{i + 1}")) for i, x in enumerate(entries if isinstance(entries, list) else []) if isinstance(x, dict)]

def feishu_app_of(tk, who):
    """成员绑定、而且现在配置里还有的飞书应用名；没绑、绑的应用撤了都返回空串（调用方回主应用）。who 是键或记录。"""
    m = who if isinstance(who, dict) else mb.get(tk, who)
    app = str((m or {}).get("feishu_app") or "").strip()
    return app if app and app in mb.feishu_app_names(tk) else ""

def feishu_app_member(tk, app):
    """这个飞书应用绑给哪个在岗成员，返回成员的键；没绑返回空串。绑定是成员档案里的 feishu_app。"""
    app = str(app or "").strip()
    if not app: return ""
    return next((m["name"] for m in mb.live(tk) if mb.feishu_app_of(tk, m) == app), "")

def _feishu_app_change(tk, req, m, ctx, ch):
    """member add/set 的应用绑定参数：写进 ch；解绑写 无/默认/空。只有主人这条链能改；一个在岗成员只能占一个应用，一个应用只能绑一个在岗成员。"""
    raw = req.get("feishu_app", req.get("feishu-app"))
    if raw is None: return ""
    app = str(raw or "").strip()
    if ctx.get("caller") or not ctx.get("write"): return tk.tr("members.feishu_app_owner_only")
    if app in mb.CLEAR_WORDS_PROTOCOL_ALIASES:
        ch["feishu_app"] = ""
        return ""
    if app == "main" or app == mb.feishu_default_app_name(tk): return tk.tr("members.feishu_app_main", app=app)
    if app not in mb.feishu_app_names(tk): return tk.tr("members.feishu_app_unknown", app=app, apps=T('、').join(mb.feishu_app_names(tk)))
    hit = next((x for x in mb.live(tk) if x["name"] != (m or {}).get("name") and mb.feishu_app_of(tk, x) == app), None)
    if hit: return tk.tr("members.feishu_app_taken", app=app, member=mb.display(hit))
    ch["feishu_app"] = app
    return ""

def subject_text(tk, key, keys=()):
    """“总是允许”规则的主体（成员的键）在 /perms 里给人看的样子（keys 是一并列出来的别的主体，备用）：成员写它现在的名字。
    这个主体光写名字已经找不到了（它退场了又有同名的在岗成员；它改过名，名字给了别人；它的档案被清掉了），括号里写怎么按内部标识找：=键。
    规则按键存、按键撤，所以退场的同名成员各有各的规则，不会撤错。"""
    m = mb.get(tk, key)
    if not m:
        planned = key.startswith(mb.TEMP_NAME_PREFIX) and any((x.get("pending_member") or {}).get("name") == key for x in tk.all_tasks() if x.get("status") in tk.ACTIVE + ("pending",))
        return tk.tr("perms.subject_planned", ident=key) if planned else tk.tr("perms.subject_gone", ident=key)
    if mb.resolve(tk, mb.display(m)) == key: return tk.tr("perms.subject_member", name=mb.display(m))
    return tk.tr("perms.subject_retired" if m.get("status") != "active" else "perms.subject_renamed", name=mb.display(m), ident=key)

def _join(tk, xs): return tk.tr("misc.join").join(str(x) for x in xs)

# </名字入口>
