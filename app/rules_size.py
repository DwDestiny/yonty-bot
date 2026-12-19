"""规则文件的拼法和字节核对，只有这一处。主控聊天按 准则 → 人设基调锚点（voice-anchor，单行、最长 160 字符）→ 总览 → 守则（开头和第一节不动，硬规矩的节紧随其后）→ 常驻提示词；
成员和任务按 准则 → 守则里的共享节 → 成员档案 → 常驻提示词 → skill 清单。每家智能体拿到多大的文件、硬规矩到哪一字节、装不装得下，也只在这里算。
实例守则（rules.md）按模板渲染成哪一种语言也只在这里（render_rules）：scripts/scaffold.py 写守则、服务在实例换语言后换守则，用的是同一个写法。

Input:  准则、总览、守则的文本，常驻提示词 [(标题, 正文)]；智能体的适配器类（读它上面的 rules_max、rules_head），或者直接给上限和文件头；
        模板的读法 read(文件名)、实例配置、实例目录、抬头里的版本号和日期、要渲染的语言（本目录 rules/ 是模板，en/ 里是英文版）
Output: 拼好的文件；字节数；超限时给主人看的一段话（各节多大、精简哪里），没超就是空串；渲染出来的守则；守则是哪种语言的模板原样；守则“群聊旁听”一节的原文
Pos:    tasks.py（拼系统提示、/status、换智能体、派活、触发器、每轮开工、启动体检，都经 tasks.rules_fit 来调；读实例守则经 tasks.rules_text）、agents.py 的 agy 适配器（写盘前，直接调）
        和 scripts/scaffold.py（渲染守则、升级后提示，直接调）共用，只用标准库；
        这里不 import agents、tasks（scaffold 会把它单独加载）：每家的上限和文件头是适配器类上的 rules_max / rules_head，没有的读成“没有上限、没有文件头”
"""
import importlib.util, os, re, sys

_exe = None   # 按名字找程序的入口，tasks.py 和 scaffold.py 加载后放进来（agents._exe / which_abs：PATH 只认绝对项，返回真实路径）；本模块只用标准库，自己不查 PATH

KB = 1024
RESERVE = 2 * KB        # 默认实例的文件离硬上限留这么多，给主人自己加的常驻提示词
TEMPLATE_MAX = 22 * KB  # 默认实例（scaffold 生成、没改守则）每家智能体的规则文件都不超过它，tests.test_rules_layers 守着
RULES_HARD_PROTOCOL_ALIASES = {"hard_titles": ("隐私和安全", "安全底线"), "hard_prefix": ("红线",),
                               "hard_titles_en": ("Privacy and security", "Safety baseline"), "hard_prefix_en": ("Red line",)}   # 内部协议词：和守则模板文件（中文原件、en/ 里的英文版）的 ## 标题逐字比对，存的值和比对不随实例语言变
HARD_TITLES = RULES_HARD_PROTOCOL_ALIASES["hard_titles"] + RULES_HARD_PROTOCOL_ALIASES["hard_titles_en"]   # 实例守则里这些 ## 节是硬规矩（两种语言的标题）
HARD_PREFIX = RULES_HARD_PROTOCOL_ALIASES["hard_prefix"] + RULES_HARD_PROTOCOL_ALIASES["hard_prefix_en"]   # 标题以它们开头的也是（人设里的“红线：私下的东西不外露”）


_I18N = None   # 同目录 i18n.py 的那一份：tasks 加载后把自己已经加载好的放进来（和 _exe 同一个注入口）；没放过就按路径加载，加载过一次放着

def _i18n():
    """同目录的 i18n.py。tasks 加载后放进来的是它已经加载好的那一份；没放过（rules_size 也会被 scaffold 单独加载，不能假定 tasks 已经把它放进 sys.modules）
    就按路径加载。加载过一次放着：每调一次 tr 就重新执行一遍整份词表，渲染一次守则要付五六遍。"""
    global _I18N
    if _I18N is not None: return _I18N
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
    st = os.stat(path)
    key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)   # tasks、tz、members… 按同一个键加载过的那一份
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    _I18N = m; return m


def split_rules(rules):
    """守则按 ## 标题切成 [(标题, 正文)]，第一个标题之前的标题是空串；原样接回去就是原文。### 小节跟着上一节。"""
    out, title, lines = [], "", []
    for line in rules.splitlines(keepends=True):
        if line.startswith("## "):
            if lines: out.append((title, "".join(lines)))
            title, lines = line[3:].strip(), []
        lines.append(line)
    out.append((title, "".join(lines)))
    return out


def is_hard(title):
    return any(title.startswith(p) for p in HARD_PREFIX) or title in HARD_TITLES


def hard_first(rules):
    """守则的开头（第一个 ## 之前的几句）和第一节留在原位，硬规矩的节紧随其后，其余节的先后不变。
    开头和第一节原样接在准则、总览后面：守则的开头是身份，不挪（老验收也认它，拼好的提示里要原样找得到守则的开头）。
    规则文件是按字节从头读的：万一被截断，先截掉的该是办法、风格这些，不是隐私和安全。已经是这个顺序就原样返回。"""
    secs = split_rules(rules)
    head = [x for x in secs if not x[0]]
    rest = [x for x in secs if x[0]]
    ordered = head + rest[:1] + [x for x in rest[1:] if is_hard(x[0])] + [x for x in rest[1:] if not is_hard(x[0])]
    if ordered == secs: return rules
    return "".join(t.rstrip("\n") + ("\n" if i == len(ordered) - 1 else "\n\n") for i, (_, t) in enumerate(ordered))


VOICE_ANCHOR_MAX = 160   # 规则里单行注释锚点的最长字符数：防止多塞一大段把首屏撑大
VOICE_ANCHOR_RE = re.compile(r"^[ \t]*<!--[ \t]*voice-anchor[ \t]*[:：][ \t]*(.*?)[ \t]*-->[ \t]*\r?(?:\n|$)", re.M)   # 单行注释锚点；整行认，跨行的不算


def voice_anchor(rules):
    """规则文本里第一条单行注释锚点 <!-- voice-anchor: ... --> 的内容（去掉首尾空白，最长 160 字符）；
    没有、空的、跨行的都不算（空串），多了只认第一条。"""
    m = VOICE_ANCHOR_RE.search(rules or "")
    return m.group(1).strip()[:VOICE_ANCHOR_MAX] if m else ""


extract_voice_anchor = voice_anchor   # 兼容别名：按名字取锚点的调用方用哪个都认


def _without_voice_anchor(rules):
    """去掉规则里的 voice-anchor 注释行（置顶以后不在原文里重复出现）。"""
    return VOICE_ANCHOR_RE.sub("", rules or "")


def join_chat(charter, overview, rules, parts=()):
    """准则和总览放最前面：守则长，规则文件超过上限会截断后面的，截掉的该是主人自己加的那部分，不是准则。
    守则的 voice-anchor 单行注释置顶到准则之后、总览和硬规矩之前（原文里不再重复），让首屏先抓住人设基调；
    守则的开头和第一节不动，硬规矩的节紧随其后（hard_first），常驻提示词排在守则后面。"""
    anchor = voice_anchor(rules)
    body = _without_voice_anchor(rules) if anchor else rules
    items = [x.strip() for x in (charter, overview) if x and x.strip()]
    if anchor:
        line = f"<!-- voice-anchor: {anchor} -->"
        items.insert(1 if charter and charter.strip() else 0, line)   # 准则之后；没有准则就排最前，总览还在它后面
    head = "".join(x + "\n\n" for x in items)
    return head + hard_first(body).rstrip() + "".join(f"\n\n## {h}\n\n{b}" for h, b in parts) + "\n"


def join_task(parts):
    """成员和任务的系统提示：各段之间空一行。parts 是排好序的几段（准则、共享节、成员档案、常驻提示词、skill 清单）。"""
    return "\n\n".join(parts) + "\n"


def sections(rules, lang="zh"):
    """守则按 ## 标题分节：[(标题, 字节)]，第一个标题之前的叫“开头”。### 小节算在上一节里。"""
    out, cur, n = [], _i18n().tr(lang, "rules.preamble"), 0
    for line in rules.split("\n"):
        if line.startswith("## "):
            if n: out.append((cur, n))
            cur, n = line[3:].strip(), 0
        n += len(line.encode("utf-8")) + 1
    if n: out.append((cur, n))
    return out


# ---------- 每家智能体的文件有多大、装不装得下 ----------
def head_of(agent):
    """适配器写在规则文件最前面的（agy 的 trigger: always_on）。"""
    return getattr(agent, "rules_head", "") or ""


def limit_of(agent):
    """这家智能体的规则文件按字节截断的位置；没测到有截断的是 None（不拦）。"""
    return getattr(agent, "rules_max", None) or None


def size(text, agent=None, head=""):
    """这家智能体实际拿到的规则文件有多少字节（UTF-8，含文件头）。给了智能体就用它的文件头，否则用 head。"""
    return len(((head_of(agent) if agent is not None else head) + text).encode("utf-8"))


def hard_tail(text, agent=None, head=""):
    """最后一条硬规矩到这家智能体文件的第几字节（含文件头，从 1 数）；文件里一条硬规矩都没有是 0。"""
    pos, end, cur = 0, 0, False
    for line in ((head_of(agent) if agent is not None else head) + text).splitlines(keepends=True):
        n = len(line.encode("utf-8"))
        if line.startswith("## "): cur = is_hard(line[3:].strip())
        if cur: end = pos + n
        pos += n
    return end


def over(text, limit, head=""):
    """过没过某条提醒线（任务版 12KB 这种只记一笔、不拦的）：过了返回字节数，没过返回 0。比字节的事都留在这里。"""
    n = size(text, None, head)
    return n if n > limit else 0


def hard_within(text, agent=None, head="", limit=None):
    """硬规矩是不是全在这家智能体读得到的那一段里（截断点以内）。没有上限的智能体、文件里没有硬规矩的，都算在。"""
    lim = limit if limit is not None else limit_of(agent)
    tail = hard_tail(text, agent, head)
    return not lim or not tail or tail <= lim


def _limit_text(n, lang):
    i = _i18n()
    return i.tr(lang, "rules.limit_kb", kb=n // KB, n=n) if n % KB == 0 else i.tr(lang, "rules.limit_bytes", n=n)


def _problem(text, rules, limit, head, who, lang, kind):
    """超限的那段话（不带句尾标点，后面接“怎么办”）：总字节和上限、这里删不了的部分占多少、守则里最大的几节、精简哪里。"""
    i = _i18n()
    total = size(text, None, head)
    rules = rules if rules else text
    fixed = total - len(rules.encode("utf-8"))   # 准则、总览、常驻提示词、文件头：这里删不了
    big = i.tr(lang, "misc.join").join(i.tr(lang, "rules.section", title=t, n=n) for t, n in sorted(sections(rules, lang), key=lambda x: -x[1])[:6])
    return (i.tr(lang, "rules.too_big", total=total, name=who, limit=_limit_text(limit, lang))
            + (i.tr(lang, "rules.breakdown", fixed=fixed, big=big) if kind == "chat" else i.tr(lang, "rules.breakdown_task", big=big))   # 成员那一份不分“删得了的守则”：各节直接列
            + i.tr(lang, "rules.trim" if kind == "chat" else "rules.trim_task"))


def _why(text, rules, agent, limit, head, lang, name, kind="chat"):
    """装不装得下：装得下（或这家没有上限）返回空串，装不下返回原因（不带句尾标点）。上限、文件头、名字：给了智能体就用它声明的，否则用 limit、head、name。"""
    lim = limit_of(agent) if agent is not None else limit
    if not lim: return ""
    h = head_of(agent) if agent is not None else head
    if size(text, None, h) <= lim: return ""
    who = getattr(agent, "name", "") or name
    if not who: raise ValueError("check() needs the agent's adapter class or its name")
    return _problem(text, rules, lim, h, who, lang, kind)


def check(text, rules, agent=None, limit=None, head="", lang="zh", name="", kind="chat"):
    """规则文件 text 交给这家智能体装不装得下。装得下返回空串；装不下返回给主人看的一段话（各节多大、精简哪里）。
    text 是拼好的文件，rules 是其中的守则原文（各节多大从它算；不给就按整个 text 算）。换哪一家、怎么换由调用方按当时谁能用接在后面。"""
    why = _why(text, rules, agent, limit, head, lang, name, kind)
    return why + _i18n().tr(lang, "rules.end") if why else ""


def overrun(text, rules, limit=None, head="", agent=None, lang="zh", name=""):
    """/status、升级说明用：check 的那段话，后面接上不看实例状态的“怎么办”（Claude 在 PATH 里就建议换回它，没有就建议换回缺省智能体）。
    只给上限和文件头、没给智能体的，按 agy 说（写这个函数时只有它有上限）。"""
    why = _why(text, rules, agent, limit, head, lang, name or "agy")
    if not why: return ""
    i = _i18n()
    way = i.tr(lang, "rules.back_claude") if callable(_exe) and _exe("claude") else i.tr(lang, "rules.overrun_suffix")   # Claude 真在 PATH 的绝对项里才保留旧建议；没有就不指给人一条走不通的路（找程序只经 _exe）
    return why + i.tr(lang, "rules.and") + way


# ---------- 实例守则的模板渲染和换语言：scaffold 写 rules.md 和服务切语言时换守则都只走这里的 render_rules ----------
RULES_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "rules")   # 守则模板，en/ 里是英文版；随版本放进 release（实例里的 rules_size.py 是指到 current/ 的软链，取真实路径才找得到同一版的模板），服务在这里渲染
RULES_LANGS = ("zh", "en")
_CH = ("", None)   # 同目录 channels/ 的渠道登记表：(目录, 模块)，按路径加载一次放着（_channels）


def tpl_text(name, lang):
    """一种语言的守则模板正文：英文读 rules/en/<name>，没有这一篇退回中文原件 rules/<name>（跟 scaffold 的 tpl_now 同一个取法）。读不到返回 None。"""
    d = os.path.join(RULES_DIR, "en")
    if lang != "en" or not os.path.isfile(os.path.join(d, name)): d = RULES_DIR
    p = os.path.join(d, name)
    if not os.path.isfile(p): return None   # 没这一篇是正常情况（人设、风格按配置选）；读得到却出错的照常抛
    with open(p, encoding="utf-8") as f: return f.read()


def _channels():
    """同目录的 channels/ 渠道登记表按路径加载（和 _i18n 同一个道理：scaffold 单独加载本模块，登记表不一定在 sys.modules 里）；取真实路径，
    实例里的 rules_size.py 是指到 current/ 的软链，登记表和模板在同一版里。渲染守则只问渠道类上不要绑定的服务的那几句（rules_channels），不绑 bridge。"""
    d = os.path.join(os.path.dirname(os.path.realpath(__file__)), "channels")
    global _CH
    if _CH[0] != d:
        name = "yb_rules_channels_" + str(abs(hash(d)))
        spec = importlib.util.spec_from_file_location(name, os.path.join(d, "__init__.py"), submodule_search_locations=[d])
        m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m)
        _CH = (d, m)
    return _CH[1]


def render_rules(read, cfg, inst, version, date, lang):
    """实例守则按模板渲染成一种语言。read(文件名) 给这个语言的模板正文；version、date 写进抬头；lang 是要渲染成的语言（标签词按它选，不看实例现在的语言）。
    哪些渠道开着、各自的显示名、消息头、给主人发私信的写法、只它有的那一节，都问渠道登记表（channels.rules_channels，只要渠道类）：
    这里不写渠道名、不按渠道名分支；消息头和服务写出的同语言（bridge_turns 的头按实例语言译）。
    抬头那行各实例自己会改，合并模板改动时不参与，所以这里不替谁定版本号和日期。"""
    tr = lambda key, **kw: _i18n().tr(lang, "rules.tpl." + key, **kw)
    name, owner, owner_id = cfg["name"], cfg["owner_name"], cfg.get("owner_open_id", "")   # 实例配置里的实例名、主人名、主人的编号：不是成员的名字，直接读配置
    ch = cfg.get("channels")
    chans = _channels().rules_channels({k: v for k, v in ch.items() if isinstance(v, dict)} if isinstance(ch, dict) else {}, tr, owner, owner_id)
    if not chans: raise ValueError("no channel is enabled in config.json: cannot render the rules")
    persona = read(f"persona-{cfg.get('persona', 'work')}.md")
    style_raw = read(f"style-{cfg.get('style', 'veteran')}.md")
    label = style_raw.split("label:", 1)[1].split("-->", 1)[0].strip()
    style = style_raw.split("-->", 1)[1].strip()
    body = read("base.md")
    body = body.replace("{{PERSONA}}", persona.strip()).replace("{{STYLE}}", style)
    dm = chans[0][1]["dm"]   # 给主人发私信按排在最前的那个开着的渠道（登记表的顺序）
    body = (body.replace("{{CHANNELS}}", tr("and").join(b["name"] for _, b in chans)).replace("{{HEADS}}", tr("list").join(b["head"] for _, b in chans))
            .replace("{{WECOM_SECTION}}", "".join(read(c.rules_section) for c, _ in chans if c.rules_section)).replace("{{OWNER_DM}}", dm)
            )
    history = any(c.caps.history for c, _ in chans)   # 开了的渠道里有能自己翻前文的（能力表 history），才留模板里标了 {{FEISHU_ONLY}} 的那几行
    body = "\n".join(l.replace("{{FEISHU_ONLY}}", "") for l in body.split("\n") if history or "{{FEISHU_ONLY}}" not in l)
    body = body.replace("{{PERSONA_LABEL}}", tr("persona." + ("personal" if cfg.get("persona", "work") == "personal" else "work")))
    body = body.replace("{{STYLE_LABEL}}", label).replace("{{DATE}}", date).replace("{{VERSION}}", version)
    body = body.replace("{{NAME}}", name).replace("{{OWNER}}", owner).replace("{{OWNER_OPEN_ID}}", owner_id).replace("{{INSTANCE}}", inst)
    return body


def rendered(cfg, inst, version, date, lang):
    """这个实例的守则在 lang 语言下的模板原样（服务这边用：模板就在本目录的 rules/）。底稿、人设、风格三篇有一篇读不到，或者配置渲染不了，都是空串。"""
    if lang not in RULES_LANGS or not isinstance(cfg, dict): return ""
    if not all(tpl_text(n, lang) for n in ("base.md", "persona-" + str(cfg.get("persona", "work")) + ".md", "style-" + str(cfg.get("style", "veteran")) + ".md")): return ""
    text = render_rules(lambda n: tpl_text(n, lang) or "", cfg, inst, version, date, lang)   # 渲染出错照常抛：服务读守则那一层（tasks.rules_text）记 exception 日志后用原文件
    return text if "{{" not in text else ""


HEAD_LINE = re.compile(r"Yonty Bot v([0-9][0-9A-Za-z.\-]*)")   # 守则抬头里记版本号和日期的那一行上的记号：版本号从这里读（rules_head），判“没改过”时带它的那一行不比（rules_body）


def rules_head(text, version="", date=""):
    """实例守则抬头里记的版本号和日期（“由 Yonty Bot v5.8.0 生成 · 2026-12-13 · …”）：比对照当时的那一版渲染，不然装好的第二天、升级以后就对不上。读不出来用给的后备值。"""
    m, d = HEAD_LINE.search(text), re.search(r"· (\d{4}-\d{2}-\d{2}) ·", text)
    return (m.group(1) if m else version), (d.group(1) if d else date)


def rules_body(text):
    """守则的正文：去掉抬头（第一个 ## 之前）里记版本号和日期的那一行。那一行各实例自己会改、升级合模板时也不参与（scripts/scaffold.py 的 merge_rules），
    判“主人没改过”只比正文。"""
    out, body = [], False
    for l in text.split("\n"):
        body = body or l.startswith("## ")
        if body or not HEAD_LINE.search(l): out.append(l)
    return "\n".join(out)


def stale_lang(text, cfg, inst, version="", date="", lang="zh"):
    """实例守则是不是另一种语言的模板原样（主人没改过）：只比正文（rules_body），抬头的版本号和日期行不比——升级后那一行跟模板对不上，
    模板换了版本的旧守则也认得出没改过。正文跟那种语言当时的渲染逐字一致才算，是就返回那种语言；正文本身变了（主人改过、模板正文升级过没合上）、读不出来，都是空串。"""
    other = "en" if lang != "en" else "zh"
    v, d = rules_head(text, version, date)
    tpl = rendered(cfg, inst, v, d, other)
    return other if tpl and rules_body(text) == rules_body(tpl) else ""


def rules_lang(text, cfg, inst, version="", date=""):
    """这份实例守则是哪种语言的模板来的：整行逐字比，跟哪种语言的渲染结果相同的行多就是哪种（主人改过几行不影响）。
    两种都对不上（主人整份自己重写的、模板读不到）返回空串。"""
    v, d = rules_head(text, version, date)
    lines = {l for l in text.split("\n") if l.strip()}
    hit = {lg: len(lines & {l for l in rendered(cfg, inst, v, d, lg).split("\n") if l.strip()}) for lg in RULES_LANGS}
    if not max(hit.values()) or hit["zh"] == hit["en"]: return ""
    return "zh" if hit["zh"] > hit["en"] else "en"


def section(rules, word):
    """守则里标题带 word 的那一节原文：从标题行到下一个标题前（几级标题都算，### 小节跟着上一节）；没有这一节返回空串。"""
    m = re.search(r"^#+[^\n]*" + re.escape(word) + r".*?(?=^#+ |\Z)", rules, re.S | re.M)
    return m.group(0) if m else ""


def ambient_section(rules, lang="zh"):
    """守则“群聊旁听”一节原文（旁听判断按它问，bridge_ambient.ambient_judge）。实例守则按实例语言渲染，节标题跟着变：标题词登记在 i18n（rules.section.ambient，
    两种语言的模板逐字对应），先按 lang 找；主人改过的守则可能还是另一种语言（服务不换，/status 有提示），那种语言的标题也认，不然这种实例的旁听判断就丢了这一节。都没有返回空串。"""
    i = _i18n()
    return next((s for lg in (lang,) + tuple(x for x in RULES_LANGS if x != lang) if (s := section(rules, i.tr(lg, "rules.section.ambient")))), "")
