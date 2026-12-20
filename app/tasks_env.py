"""实例路径、环境、配置与基础读写辅助。

Input:  实例配置、规则文件和角色提示输入
Output: 环境/规则/提示辅助函数
Pos:    tasks.py 的环境与配置部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

tk: object   # tasks.py 加载本模块前放进来

__all__ = ['_owner_ids_cached', 'CH_LABEL', 'plabel', 'disp_wait_why', 'DECISIONS', 'PROMPTS', 'PERSONA_KINDS', 'NAME_OK', 'persona_path',
    'persona_parts', 'RULES_TASK_MAX', 'SHARED_DEFAULT', 'rules_for', 'chat_text', '_file_text', 'RULES_LANG', 'rules_text', 'rules_follow_lang',
    '_rules_lang_remind', '_rules_stamp', 'rules_lang_hint', 'rules_overrun', 'rules_fit', 'may_switch_agent', 'SWITCH_REASONS',
    'note_switch_refusal', 'switch_refused', 'agent_refusal_code', '_agent_decided', 'task_agent_unfit', 'launch_refusal', '_note_takeover',
    '_prompt_file', 'rules_for_task', 'task_rules_input', '_task_rules', 'task_text', 'charter', 'shared_titles', 'docs_oneliner', 'skill_list',
    'overview', 'persona_set', 'persona_list']


def _owner_ids_cached():
    """主人在各渠道次要身份下还能用的额外编号（各渠道自己查到后留下的缓存）：问渠道登记表的 extra_owner_ids，
    缓存在哪、怎么算指纹和过期都是渠道自己的事。读不到、写坏了按空给——只影响“认不认得出主人”，认不出按非主人走；
    登记表没装、导不进来也按空。"""
    ch = tk._channels()
    return ch.extra_owner_ids(tk.ROOT, tk.CFG, tk.actor) if ch else []

CH_LABEL = {"feishu": T('飞书'), "wecom": T('企微')}

def plabel(ns, ident, lang=None): return tk.i18n.label(ns, ident, lang or tk.LANG)

def disp_wait_why(why):
    """排队原因给人看：服务写死的类别经 wait_why 词表按实例语言翻；动态说明文字原样。"""
    ident = tk.i18n.canon("wait_why", why or "")
    return tk.plabel("wait_why", ident) if ident else (why or "")

DECISIONS = os.path.join(tk.ROOT, "state", "decisions.jsonl")

# ---------- Claude 参数和钩子环境：聊天会话和任务会话共用，缓存前缀才一致 ----------
# ---------- 常驻提示词（#103）：角色、项目各一份，服务开会话时主动注入 ----------
PROMPTS = os.path.join(tk.ROOT, "prompts")   # 实例目录，智能体只读（scaffold 的 INST_LOCKED），主人改文件或让主控用 tasks.py persona 交给服务写

PERSONA_KINDS = {"角色": "角色", "项目": "项目"}

NAME_OK = re.compile(r"[\w\u4e00-\u9fff.-]{1,40}")

def persona_path(kind, name=""):
    if kind not in ("角色", "项目") or not tk.NAME_OK.fullmatch(name or "") or name.startswith("."): return None
    return os.path.join(tk.PROMPTS, kind, name + ".md")

def persona_parts(project="", role=""):
    """这次会话要带的常驻提示词：[(标题, 正文)]，顺序固定（角色、项目），项目的最后、最具体。"""
    out = []
    for kind, name, on in (("角色", role, bool(role)), ("项目", project, bool(project))):
        p = tk.persona_path(kind, name) if on else None
        body = ""
        if p and os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f: body = f.read().strip()
            except OSError: pass
        if body: out.append((T('{0}{1}的常驻提示词（{2}定的）', kind, '：' + name if name else '', tk.OWNER_NAME), body))
    return out

RULES_TASK_MAX = 12 * 1024   # 任务和成员会话的系统提示超过这个只记一条决策，不拦（agy 另有 24KB 的硬限制，在 agents.py）

SHARED_DEFAULT = [T('隐私和安全'), T('安全底线')]

def rules_for(project="", role="", kind="chat", member="", profile=""):
    """一份系统提示文件，按会话种类拼（5.0）。内容一样就是同一个文件（按内容取名），缓存前缀稳定。
    kind="chat"：主控聊天和群聊旁听，准则 + 总览 + 实例守则全文 + 常驻提示词（S9：准则放最前，所有会话同一份）；
    kind="task"：成员和任务，准则 + 实例守则里的共享节 + 成员档案 + 常驻提示词 + skill 清单，不带总览和守则全文（任务调用都走 rules_for_task）。"""
    if kind == "task": return tk._task_rules({"project": project, "role": role, "member": member, "profile": profile})
    text = tk.chat_text(project, role)
    return tk._prompt_file(text)[0] if text else tk.RULES

def chat_text(project="", role=""):
    """主控聊天系统提示的正文：准则 → 总览 → 实例守则（硬规矩的节在前）→ 常驻提示词，拼法在 rules_size.join_chat。
    什么都没有（没有 docs-agent、没有常驻提示词）返回空串，调用方用守则文件本身。"""
    parts, ov, ch = tk.persona_parts(project, role), tk.overview(), tk.charter().strip()
    if not parts and not ov and not ch: return ""
    return tk.rules_size.join_chat(ch, ov, tk.rules_text(), parts)

def _file_text(path):
    try:
        with open(path, encoding="utf-8") as f: return f.read()
    except OSError: return ""

RULES_LANG = []   # 服务启动时算好的 /status 提示（rules_follow_lang 放进来的）：[那一句]，不用提示是 [""]；空表是这个进程还没算过

def rules_text():
    """实例守则的正文，只读盘上的文件。读守则的地方都从这里读，每轮重取（主人改了守则，下一个读到它的地方就是新的）。
    实例换了语言后守则跟着换的检查和改写不在这里、不在每轮做（每轮渲染另一种语言的模板来比对太慢）：服务启动时做一次，见 rules_follow_lang，结果就写回这个文件。"""
    return tk._file_text(tk.RULES)

def rules_follow_lang():
    """服务启动时做一次（bridge.py 加载时调它；测试里重新加载 bridge 就是重启）：实例换了语言（改 config.json 的 language 后重启），守则跟着走——
    文件还是另一种语言的模板原样（主人没改过：只比正文，抬头的版本号和日期行不比，跟当时那一版的渲染逐字一致）就先留底成 rules.md.<原语言>，再按当前语言的模板重写；
    文件不在就按当前语言的模板补一份（/status 里让主人“删掉后重启”靠的是这个）。
    跟模板对不上的（主人改过，或是旧版模板的正文）一个字不动（/status 里提示，见 rules_lang_hint）；守则是软链、写不了、渲染不出来，都照盘上现在的内容用，不拦服务启动。
    换过的、补过的就是当前语言的模板原样，/status 不用提示；没换的在这里把那一句提示算好放着。返回检查以后盘上的守则正文。"""
    text = tk._file_text(tk.RULES)
    try:
        version, today = tk._rules_stamp()
        old = tk.rules_size.stale_lang(text, tk.CFG, tk.ROOT, version, today, tk.LANG)
        if old or not text:
            new = tk.rules_size.rendered(tk.CFG, tk.ROOT, version, today, tk.LANG)
            if new and not os.path.islink(tk.RULES):
                if old: tk.fsio.write(tk.RULES + "." + old, text)
                tk.fsio.write(tk.RULES, new)
                kind = tk.tr("rules.followed", name=tk.tr("status.rules_lang." + tk.LANG))
                tk.decide(kind, why=tk.tr("status.rules_lang." + old) + " → " + tk.tr("status.rules_lang." + tk.LANG)) if old else tk.decide(kind)
                tk.RULES_LANG[:] = [""]
                return new
    except Exception:
        import logging
        logging.getLogger("bridge").exception("rules follow language failed")
    tk._rules_lang_remind(text)
    return text

def _rules_lang_remind(text):
    """/status 那句提示，按盘上现在的守则 text 算，结果放起来给 rules_lang_hint 读（只在这里渲染模板）。"""
    try:
        version, today = tk._rules_stamp()
        was = tk.rules_size.rules_lang(text, tk.CFG, tk.ROOT, version, today)
        hint = tk.tr("status.rules_lang", now=tk.tr("status.rules_lang." + tk.LANG), file=os.path.basename(tk.RULES)) if was and was != tk.LANG else ""
    except Exception as e:   # 生成记录或模板坏了：/status 照常出，这一行说清楚没查成
        hint = tk.tr("status.rules_lang_failed", why=type(e).__name__)
    tk.RULES_LANG[:] = [hint]

def _rules_stamp():
    """渲染守则用的后备版本号和日期（实例时区的今天）：实例守则抬头里记着生成时的那一版，读不出来才用这里的。版本号取生成记录（yonty-bot.json）里的。"""
    raw = tk._file_text(os.path.join(tk.ROOT, "yonty-bot.json"))
    version = str((json.loads(raw) if raw else {}).get("version") or "")   # 生成记录坏了照常抛：调用方记 exception 日志后用原守则
    return version, tk.tz.now(tk.CFG).date().isoformat()

def rules_lang_hint():
    """/status 用：实例换了语言、守则还是原来那种语言的（跟那种语言的模板对不上：主人改过，或是旧版模板的正文，服务没自动换）时的一句提示，
    中性的说法，说怎么换成新语言；不用换就是空串。读的是服务启动时算好的结果（rules_follow_lang），/status 不重渲染模板；
    这个进程还没算过（不经服务启动就调到这里）才在这里算一次，之后也只读结果。"""
    if not tk.RULES_LANG: tk.rules_follow_lang()
    return tk.RULES_LANG[0]

def rules_overrun():
    """主控显式设成的那家智能体有字节上限（现在是 agy）、聊天规则文件又超过它的上限时：给主人看的一段话（各节多大、怎么办），
    /status 和升级说明用。没超、没设、那家没有上限，都是空串。服务不静默截断。"""
    cls = tk.agents.AGENTS.get(tk.runtime("ctrl")["agent"])
    if not cls or not tk.rules_size.limit_of(cls): return ""
    rules = tk.rules_text()
    return tk.rules_size.overrun(tk.chat_text(role="主控") or rules, rules, agent=cls, lang=tk.LANG)

def rules_fit(agent, t=None):
    """这家智能体开工用的规则文件装不装得下——“换智能体”和“用某家开工”的地方都只问这里（入口登记在 tests/test_rules_layers.py 的 EntryPoints），
    字节只在 rules_size 一处算。t 是开工时实际要用的那一份数据，核对和开工读的是同一个取法（task_rules_input）：
    不给（None）是主控聊天，用 chat_text(role="主控")（和实际发送的那份提示口径一致）；给了就是任务的字段或任务记录（project、role、member、存下来的 profile），开工时 rules_for_task(t) 读的就是它。
    返回给主人看的原因（各节多大、精简哪里），空串是装得下；这家不认识、或者没有字节上限，也是空串。"""
    cls = tk.agents.AGENTS.get(agent)
    if not cls or not tk.rules_size.limit_of(cls): return ""
    if t is None:
        rules = tk.rules_text()
        return tk.rules_size.check(tk.chat_text(role="主控") or rules, rules, cls, lang=tk.LANG, kind="chat")
    return tk.rules_size.check(tk.task_text(*tk.task_rules_input(t)), "", cls, lang=tk.LANG, kind="task")

def may_switch_agent(t, new_agent=None, why=""):
    """换不换家只问这里：这条任务的智能体能不能换成 new_agent。许换返回空串，不许换返回说给主人的话（为什么不许、这次要换的原因 why）。
    new_agent 不给就是“换人接手”：系统沿缺省链挑下一家，这时换成谁都不行的任务先判，不去要摘要、不拆工作树。
    下一家是有人点的（/model）也不例外：这家是有人为这件任务点的就不换，和交接同口径，原因码 EXPLICIT_AGENT。
    是不是点名也只在这里判：派活时点名的、/model 换过的（任务上记着 agent_auto=False），才算定下来；成员档案里写的智能体只是偏好
    （成员偏好的那家装不下规则文件时照这里的许换分支换别家）。
    不许换（P1b MR5 起只有这一条）：系统要换，可这家是有人为这件任务点的（任务上记着 agent_auto=False：派活时点名的、/model 换的；升级前的老任务主人给这家定过模型）。
    带权限范围不再是理由：权限范围跟成员走，换 harness 不换、不清、不重批（交接时按成员重新冻结同一份范围，见 refreeze_scope）。
    许换：同一家；系统自己选的那家（agent_auto=True，或者任务上没写来源——按缺省解析出来的、成员档案带出来的、升级前的老任务）。
    派活（launch_refusal、task_agent_unfit）、交接（hand_over）、额度挪（to_agent）、/model（retier）、开工时按缺省解析（_run）都先问它。"""
    cur = tk.agent_of(t).name
    nxt = (tk.agents.ALIAS.get(str(new_agent).lower()) or str(new_agent).strip()) if new_agent is not None else None
    if nxt is not None and nxt == cur: return ""
    if t.get("agent_auto") is True: return ""
    if "agent_auto" not in t and not tk._agent_decided(t): return ""
    label = tk.agents.AGENTS[cur].label if cur in tk.agents.AGENTS else cur
    return tk.tr("model.no_switch_task", label=label, why=why)   # 它唯一会拒的理由，原因码是 EXPLICIT_AGENT（调用方用 note_switch_refusal 记）

SWITCH_REASONS = ("EXPLICIT_AGENT", "AGENT_NOT_INSTALLED", "MODEL_UNAVAILABLE", "RULES_TOO_LARGE", "RESUME_UNSUPPORTED",
                  "CAPABILITY_MISSING", "SHELL_BOUNDARY_UNSUPPORTED", "CLOUD_SCOPE_UNSUPPORTED")   # 换智能体被拒的全部原因码（P1b MR5）；权限按哪家批的不再是理由

def note_switch_refusal(t, code, why="", nxt="", now=False):
    """换智能体被拒时记下的机器可读一笔：任务记录的 switch_refusal（原因码、想去的那家、原因）和决策日志。原因码不在 SWITCH_REASONS 里按 CAPABILITY_MISSING 记。
    now：调用方已经拿着这个任务的锁（hand_over 在锁里挑下一家），走锁内部分。"""
    code = code if code in tk.SWITCH_REASONS else "CAPABILITY_MISSING"
    if t and t.get("id"):
        (tk.update if not now else tk._update_now)(t["id"], switch_refusal={"code": code, "why": (why or "")[:300], "target_agent": str(nxt or ""), "at": time.time()})
    tk.decide(tk.plabel("decision", "switch_refused"), task=tk.ref(t) if t else "", target_agent=str(nxt or ""), code=code, why=(why or "")[:300])
    return code

def switch_refused(t, code, why, nxt="", now=False):
    """换智能体被拒时说给主人的那句（P1b MR5）：原因后面带上机器可读的原因码，原因码同时记在任务和决策日志里。交接、/model、额度挪的拒绝都从这里出。
    now：调用方已经拿着这个任务的锁。"""
    return (why or "") + tk.tr("model.switch_reason_code", code=tk.note_switch_refusal(t, code, why, nxt, now=now))

def agent_refusal_code(tk, name):
    """这家智能体现在不能用的原因码：没选/选不了模型是 MODEL_UNAVAILABLE；没装、没配、没登录、更新没过、暂停是 AGENT_NOT_INSTALLED。"""
    info = tk.agents.profile(tk._me(), name, probe=False) if name in tk.agents.AGENTS else {}
    return "MODEL_UNAVAILABLE" if info.get("status") == "no_model" else "AGENT_NOT_INSTALLED"

def _agent_decided(t):
    """没写来源的老任务，智能体是不是有人为这件任务点下来的：主人给这家定过模型。成员档案带出来的不算（#163：成员没有已批的项目外权限，
    它的任务照交接链走）。"""
    return bool(t.get("agent_model_owner") or t.get("agent_model_req"))

def task_agent_unfit(t):
    """任务建好以后、开工之前：它存下的智能体装不装得下它开工要用的规则文件（核对输入就是这条任务记录，成员档案、常驻提示词都在里面）。
    装不下：系统自己选的那家（may_switch_agent 许换）不等开工那一刻，换成内置的那家接手并记下原因，返回 (原因, True)；
    定下来的那家不许换，任务照旧带着它、记一笔决策（开工时适配器还会拦），返回 (原因, False)。装得下是 ("", False)。"""
    why = tk.rules_fit(t.get("agent") or "", t)
    if not why: return "", False
    if tk.may_switch_agent(t, why=why):   # 定下来的那家不许换：任务照旧带着它，原因记在任务上（/task 看），开工时适配器还会拦
        tk.update(t["id"], agent_why=why)
        return why, False
    back = t.get("agent_back") or tk.TIERS[0]
    tk.update(t["id"], agent="", model=back.get("model") or t.get("model") or "", effort=back.get("effort") or t.get("effort") or "", auto_model=True, agent_why=why)
    tk._note_takeover(tk.load(t["id"]), why)
    return why, True

def launch_refusal(fields):
    """建任务之前先问一遍（派活入口用）：这份要建的任务，它的智能体装不装得下开工要用的规则文件（核对输入就是交给 create 的这些字段，跟存下来的是同一份）。
    装不下、又不许换别家（may_switch_agent）：返回拒绝的话（原因、精简办法），入口据此不建任务。装得下、或许换的，返回空串。"""
    why = tk.rules_fit(fields.get("agent") or "", fields)
    return tk.may_switch_agent(fields, why=why) if why else ""

def _note_takeover(t, why):
    """换智能体接手（开工前就知道用不了，或者跑到一半换人）记一笔决策，/why、/decide 看。"""
    tk.decide(T('换智能体接手'), task=tk.ref(t), why=why)

def _prompt_file(text):
    """系统提示按内容存进 state/prompts/；返回 (路径, 这次新写的)。"""
    p = os.path.join(tk.ROOT, "state", "prompts", hashlib.sha256(text.encode()).hexdigest()[:20] + ".md")
    fresh = not os.path.isfile(p)
    if fresh: os.makedirs(os.path.dirname(p), exist_ok=True); tk.fsio.write(p, text)
    return p, fresh

def rules_for_task(t):
    """这个任务（成员的一轮）的系统提示文件：开工、续跑、压缩、验收、沙箱补挂都用它，同一份。
    输入跟开工前的核对（rules_fit）取自同一处（task_rules_input）：核对的就是开工要用的。"""
    return tk._task_rules(t)

def task_rules_input(t):
    """成员和任务那一份规则文件的输入 (project, role, profile)。开工（rules_for_task）和开工前核对（rules_fit）都从这里取，核对的就是开工要用的。
    profile 用任务建立时存的那份（t["profile"]，create 渲染一次：续跑、压缩、沙箱用同一份，中途改下级也不换系统提示），没存才按 member 现渲染；
    project 没写的（建任务之前的字段）按 repo 现算，跟 create 里同一个算法。"""
    prof = t.get("profile")
    if not prof and t.get("member") and getattr(tk.members, "profile", None): prof = tk.members.profile(tk._me(), t.get("member"))
    proj = t.get("project") or (tk.project_of(t.get("repo") or "", tk.members.project_pool(tk._me())) if t.get("repo") else "")
    return proj, t.get("role") or "", prof

def _task_rules(t):
    """这个任务（成员的一轮）的系统提示文件。"""
    text = tk.task_text(*tk.task_rules_input(t))
    p, fresh = tk._prompt_file(text)
    if fresh:   # 只在新写的那一次记，不然每个任务都刷一条
        if not tk.shared_sections(): tk.decide(T('守则共享节'), why=T('实例守则里没有标题在 rules.shared 里的节（{0}），成员和任务只带准则', T('、').join(tk.shared_titles())))
        if n := tk.rules_size.over(text, tk.RULES_TASK_MAX): tk.decide(T('守则超长'), why=T('任务会话的系统提示 {0} 字节，超过 {1}', n, tk.RULES_TASK_MAX))
    return p

def task_text(project, role, profile=""):
    """成员和任务的系统提示正文（只拼不落盘，换智能体前核对大小也用它）：准则 → 守则里的共享节 → 成员档案 → 常驻提示词 → skill 清单，拼法在 rules_size.join_task。"""
    parts = [tk.charter().strip()]
    shared = tk.shared_sections()
    if shared: parts.append(shared)
    if profile and profile.strip(): parts.append(profile.strip())
    parts += [f"## {h}\n\n{b}" for h, b in tk.persona_parts(project, role)]
    sl = tk.skill_list()
    if sl: parts.append(sl)
    return tk.rules_size.join_task(parts)

def charter():
    """系统准则（docs-agent/准则.md，英文实例读 en/ 里的同名文件），所有会话都带：成员和任务放在最前，主控聊天和旁听放在总览前；{{OWNER}}、{{INSTANCE}} 在这里换掉。没有这个文件就是空串。"""
    try:
        with open(tk.members.wfpath.doc_path(os.path.join(tk.ROOT, "docs-agent"), tk.i18n.DOC_CHARTER, tk.CFG), encoding="utf-8") as f: s = f.read()
    except OSError: return ""
    return s.replace("{{OWNER}}", tk.OWNER_NAME).replace("{{INSTANCE}}", tk.ROOT)

def shared_titles():
    """实例守则里哪些 ## 节要带进成员和任务会话：config 的 rules.shared，没写用默认。"""
    r = tk.CFG.get("rules")
    v = r.get("shared") if isinstance(r, dict) else None
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else list(tk.SHARED_DEFAULT)

def docs_oneliner(path):
    """一篇产品说明的一句话：标题后第一行 “> ” 开头的。"""
    try:
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f):
                if line.startswith("> "): return line[2:].strip()
                if i > 6: break
    except OSError: pass
    return ""

def skill_list():
    """成员和任务会话带的产品说明清单：主题名 + 一句话，正文用 tasks.py docs 读（英文实例写英文名、读 en/ 里的英文件）。函数本身不截断；600 字节上限由 tests.test_projects 的门禁检查，新增主题靠 MASTER_ONLY 和一句话长度守住。没有 docs-agent 就是空串。"""
    d = os.path.join(tk.ROOT, "docs-agent")
    master_only = set(tk.members.MASTER_ONLY)
    names = [n for n in tk.members.topics(tk._me()) if n not in master_only and not n.startswith("recipes/")]   # 主控专用的细则和菜谱不进成员和任务的清单（清单有 600 字节的上限）
    if not names: return ""
    rows = []
    for n in names:
        p = tk.members.wfpath.doc_path(d, n + ".md", tk.CFG)
        one = tk.docs_oneliner(p)
        shown = tk.i18n.doc_topic(n, tk.LANG) if p != os.path.join(d, n + ".md") else n   # 读的是英文件才写英文名；退回中文原件的篇照中文篇名
        rows.append(tk.tr("docs.skill_row", name=shown, one=one) if one else f"- {shown}")
    return tk.tr("docs.skill_header") + "\n".join(rows)

def overview():
    """产品说明的内置一页（docs-agent/总览.md，英文实例读 en/ 里的同名文件），每个会话都带。没有就是空串。"""
    try:
        with open(tk.members.wfpath.doc_path(os.path.join(tk.ROOT, "docs-agent"), tk.i18n.DOC_OVERVIEW, tk.CFG), encoding="utf-8") as f: return f.read()
    except OSError: pass
    return ""

def persona_set(target, text, who):
    """写或删一份常驻提示词。target：“角色 名字”“项目 短名”。返回 (成没成, 说明)。"""
    w = (target or "").split()
    kind, name = (w[0] if w else ""), (w[1] if len(w) > 1 else "")
    p = tk.persona_path(kind, name)
    if not p: return False, T('写成 角色 名字、项目 短名')
    if text.strip():
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tk.fsio.write(p, text.strip() + "\n"); tk.decide(T('常驻提示词'), why=T('{0} 改了 {1}（{2} 字）', who, target, len(text.strip())))
        return True, T('{0} 的常驻提示词存好了，下一次开会话起带上（已经开着的会话不变，开新会话或任务换新会话才生效）。', target)
    if os.path.isfile(p): os.remove(p); tk.decide(T('常驻提示词'), why=T('{0} 删了 {1}', who, target))
    return True, T('{0} 的常驻提示词删了。', target)

def persona_list():
    out = []
    for root, _, fs in os.walk(tk.PROMPTS):
        for f in sorted(fs):
            if f.endswith(".md"):
                rel = os.path.relpath(os.path.join(root, f), tk.PROMPTS)[:-3].replace(os.sep, " ")
                try: n = len(open(os.path.join(root, f), encoding="utf-8").read().strip())
                except OSError: n = 0
                out.append(T('{0}（{1} 字）', rel, n))
    return out
