"""规则文件的拼法和字节核对，只有这一处。主控聊天按 准则 → 总览 → 守则（开头和第一节不动，硬规矩的节紧随其后）→ 常驻提示词；
成员和任务按 准则 → 守则里的共享节 → 成员档案 → 常驻提示词 → skill 清单。每家智能体拿到多大的文件、硬规矩到哪一字节、装不装得下，也只在这里算。

Input:  准则、总览、守则的文本，常驻提示词 [(标题, 正文)]；智能体的适配器类（读它上面的 rules_max、rules_head），或者直接给上限和文件头
Output: 拼好的文件；字节数；超限时给主人看的一段话（各节多大、精简哪里），没超就是空串
Pos:    tasks.py（拼系统提示、/status、换智能体、派活、触发器、每轮开工、启动体检，都经 tasks.rules_fit 来调）、agents.py 的 agy 适配器（写盘前，直接调）
        和 scripts/scaffold.py（升级后提示，直接调）共用，只用标准库；
        这里不 import agents、tasks（scaffold 会把它单独加载）：每家的上限和文件头是适配器类上的 rules_max / rules_head，没有的读成“没有上限、没有文件头”
"""
import importlib.util, os

_exe = None   # 按名字找程序的入口，tasks.py 和 scaffold.py 加载后放进来（agents._exe / which_abs：PATH 只认绝对项，返回真实路径）；本模块只用标准库，自己不查 PATH

KB = 1024
RESERVE = 2 * KB        # 默认实例的文件离硬上限留这么多，给主人自己加的常驻提示词
TEMPLATE_MAX = 22 * KB  # 默认实例（scaffold 生成、没改守则）每家智能体的规则文件都不超过它，tests.test_rules_layers 守着
RULES_HARD_PROTOCOL_ALIASES = {"hard_titles": ("隐私和安全", "安全底线"), "hard_prefix": ("红线",),
                               "hard_titles_en": ("Privacy and security", "Safety baseline"), "hard_prefix_en": ("Red line",)}   # 内部协议词：和守则模板文件（中文原件、en/ 里的英文版）的 ## 标题逐字比对，存的值和比对不随实例语言变
HARD_TITLES = RULES_HARD_PROTOCOL_ALIASES["hard_titles"] + RULES_HARD_PROTOCOL_ALIASES["hard_titles_en"]   # 实例守则里这些 ## 节是硬规矩（两种语言的标题）
HARD_PREFIX = RULES_HARD_PROTOCOL_ALIASES["hard_prefix"] + RULES_HARD_PROTOCOL_ALIASES["hard_prefix_en"]   # 标题以它们开头的也是（人设里的“红线：私下的东西不外露”）


def _i18n():
    """同目录的 i18n.py 按路径加载：rules_size 也会被 scaffold 单独加载，不能假定 tasks 已经把它放进 sys.modules。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n.py")
    spec = importlib.util.spec_from_file_location("yb_rules_i18n_" + str(abs(hash(path))), path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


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


def join_chat(charter, overview, rules, parts=()):
    """准则和总览放最前面：守则长，规则文件超过上限会截断后面的，截掉的该是主人自己加的那部分，不是准则。
    守则的开头和第一节不动，硬规矩的节紧随其后（hard_first），常驻提示词排在守则后面。"""
    head = "".join(x.strip() + "\n\n" for x in (charter, overview) if x and x.strip())
    return head + hard_first(rules).rstrip() + "".join(f"\n\n## {h}\n\n{b}" for h, b in parts) + "\n"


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
