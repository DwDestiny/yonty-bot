"""项目团队：方案、看板、停工，派活前的闸门，小任务之间的先后。

Input:  state/team3.json（方案、看板备注、停工、旧交接）；tasks 模块（各函数的 tk 参数，读任务状态）
Output: 方案登记和闸门结论、看板文字、哪些任务先别开
Pos:    bridge.py 用。结构：主人 ⇄ 成员（项目主负责人定版本、拆活、验收；一个版本一个负责人，从头做到尾；独立检查、换机器换工具的块另开，评审另派）；主控只协调。
        项目类的活一个版本一个方案、一个合并请求。3.19 以前登记的老方案（没有 lead）照老规矩：开发任务并行，各改各的文件，收口合到一起。看板按任务状态生成，不靠模型回忆
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, os, re, secrets, subprocess, threading, time

ROOT = os.path.dirname(os.path.abspath(__file__))


def _load_wfpath():
    """同目录 wfpath.py。安全路径助手无实例状态：按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享，同一实例只执行一次。"""
    path = os.path.join(ROOT, "wfpath.py")
    st = os.stat(path)
    key = "yb_wfpath_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


wfpath = _load_wfpath()


def _load_i18n():
    """同目录 i18n.py。词表按自己所在目录认实例（读 config.json）：同一个真实文件（设备号+inode）、同一文件状态、在同一个真实目录下，在进程里只执行一次；不同实例各一份；实例换语言仍由调用方逐 key 现取。"""
    path = os.path.join(ROOT, "i18n.py")
    st = os.stat(path)
    key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


i18n = _load_i18n()   # 只取协议词表（标记词、小标题的中英写法）；给人看的文案照旧走 T
F = os.path.join(ROOT, "state", "team3.json")
LK = threading.RLock()
DEFAULTS = {"max_parallel": 4, "max_tasks": 8, "max_reviews": 2, "brief_check": True, "workflow": ""}   # max_tasks：一个版本最多几项（负责人加另开的，做完的也算，不含评审）；老方案按没做完的开发任务数算，另加收口、评审两个
def brief_part(brief, h):
    """任务书里“h:”这一段有没有内容：同一行，或者到下一个小标题之前。h 是中文小标题；英文实例里它的英文写法（Verified、Boundaries……）照样算。"""
    heads = "|".join([re.escape(x) for x in BRIEF_HEADS] + [x for v in HEAD_EN.values() for x in v])
    m = re.search(r"^[ \t]*(?:[-*#]+[ \t]*)?(?:\*\*)?(?:" + "|".join([re.escape(h)] + HEAD_EN.get(h, [])) + r")(?:\*\*)?[ \t]*[:：](.*?)(?=^[ \t]*(?:[-*#]+[ \t]*)?(?:\*\*)?(?:" + heads + r")(?:\*\*)?[ \t]*[:：]|\Z)", brief or "", re.M | re.S | HEAD_FLAG)
    return m.group(1).strip(" *\n\t") if m else ""

BRIEF_HEADS = {"已核实": T('你自己确认过的事实和文件行'), "边界": T('失败、空、重复、并发、旧数据、别的入口要怎么处理'), "验收": T('能判断对错的条目，走查要写环境、账号、数据'), "交回": T('要哪些证据')}
BRIEF_IDS = {"已核实": "verified", "边界": "boundary", "验收": "acceptance", "交回": "hand_back"}   # 小标题 -> 协议词表里的词（英文写法从那里取）
# 英文实例：任务书小标题、方案第四栏的种类、评审标题也认英文写法（英文会话照英文说明书写的）；中文实例只认中文，行为不变
EN = os.path.isfile(os.path.join(ROOT, "config.json")) and i18n.language() == "en"
HEAD_EN = {h: [re.escape(x) for x in i18n.aliases("mark", i, "en")] for h, i in BRIEF_IDS.items()} if EN else {}
HEAD_FLAG = re.I if EN else 0

def brief_head(h):
    """小标题给人看的写法：英文实例是英文，中文实例就是中文。"""
    return i18n.label("mark", BRIEF_IDS[h], "en") if EN else h

def conf(cfg): return dict(DEFAULTS, **(cfg.get("team") or {}))

# ---------- 工作流：项目主负责人怎么定版本、怎么拆、怎么验收。内置一份，可以换成用户自己的 skill（3.22）----------
# 接口（命令、字段、服务退回什么）在 ops.py 的操作表和 docs-agent，换了工作流也不变；工作流的正文和它的检查跟着项目的工作流走。
WF_DIR = os.path.join(wfpath.module_dir(__file__), "workflows")
BUILTIN_WF = "版本负责人"
WF_BUILTIN = ("内置", BUILTIN_WF)
WF_OFF = "无"
WF_DEFAULT = "默认"
WF_SHAPE = "workflow_shape_error"
WF_SOURCE = "workflow_source"
WF_PROJECT = "workflow_project"


def _wf_text(v): return wfpath.workflow_text(v)


def _team_wf(c):
    """实例缺省的工作流写法。team 里的“默认”没有别的可回，按没写算。非字符串形状由调用方按失败关闭处理。"""
    wf = _wf_text((c or {}).get("workflow"))
    return "" if wf == WF_DEFAULT else wf


def builtin_wf_dir(cfg=None):
    """内置工作流读哪个目录：英文实例读它下面 en/ 里的英文版（SKILL.md 同名），没有退回中文原件；选法只有 wfpath.doc_path 一处。"""
    return os.path.dirname(wfpath.doc_path(os.path.join(WF_DIR, BUILTIN_WF), "SKILL.md", cfg))


def builtin_wf(c):
    """用的是不是内置工作流：配置里不写或写内置的名字。只有内置的才开它自己的检查（版本、任务书几段、评审轮数）。"""
    try: return _team_wf(c) in ("",) + WF_BUILTIN
    except wfpath.ShapeError: return False


def workflow(c=None, inst=None, cfg=None):
    """项目主负责人照着干的工作流。team.workflow 写的是用户自己的 skill：目录（读里面的 SKILL.md）或 .md 文件的路径，只从实例配置读。
    返回 {name, body, builtin, path}，读不到或路径不安全时 body 为空、多一个 error。内置的和自定义的同走 wfpath 这一个读取入口。"""
    try: v = _team_wf(c)
    except wfpath.ShapeError as x:
        return {"name": "", "body": "", "builtin": False, "path": "", "error": T('config.json 的 team.workflow 形状不对（{0}）', x)}
    on = builtin_wf(c)
    if v == WF_OFF: return {"name": v, "body": "", "builtin": False, "path": ""}
    err_code = ""
    try:
        r = wfpath.read_secure(builtin_wf_dir(cfg) if on else v, inst or ROOT, cfg or {})
        txt, f, err = r.body, r.content_path, ""
    except (wfpath.WorkflowError, ValueError) as e:
        txt, f, err, err_code = "", wfpath.content_file(builtin_wf_dir(cfg) if on else str(v)), str(e), getattr(e, "code", "")
    if err and v and v not in WF_BUILTIN and v != WF_OFF:
        err = workflow_error_remedy(v, err, inst or ROOT, (c or {}).get(WF_PROJECT, "") if (c or {}).get(WF_SOURCE) == "project" else "", err_code)
    if err:
        return {"name": v or BUILTIN_WF, "body": "", "builtin": on, "path": f, "error": err}
    m = re.match(r"---\n(.*?)\n---\n?(.*)", txt, re.S)
    meta = dict(re.findall(r"^(\w+)[ \t]*:[ \t]*(.*)$", m.group(1), re.M)) if m else {}
    return {"name": meta.get("name", "").strip() or os.path.basename(os.path.dirname(f)), "body": (m.group(2) if m else txt).strip(), "builtin": on, "path": f}


def effective_workflow(e, c, inst):
    """项目实际用哪份工作流：没有 workflow 键、null、空串、空白串、“默认”都按没设，回 team.workflow；只有显式“无”是关掉。
    自定义路径保留原写法（运行时的 read_secure 负责按实例目录拼相对路径并逐级校验），不先 realpath。"""
    wf = _wf_text((e or {}).get("workflow")) if isinstance(e, dict) and "workflow" in e else ""
    if wf in ("", "默认"): wf = _team_wf(c)
    return wf


def workflow_error_remedy(v, err, inst, project="", code=""):
    """软链接错误的改法：项目的写完整 project set 命令；实例缺省写改 config.json 哪一项。是不是软链接只看机器原因码。"""
    if code not in ("symlink", "symlink-advised"): return err
    rp = wfpath.resolved_path(v, inst)
    rem = wfpath.symlink_remedy(v, inst)
    if not rp or not rem: return err
    how = T('改法：') + wfpath.project_set_command(project, rp) if project else T('改法：把 config.json 的 team.workflow 改成 {0}（改完重启服务）', rp)
    return err + ("" if rem in err else T('。') + rem) + T('。') + how


def _custom_wf(v):
    return bool(v and v not in WF_BUILTIN and v != WF_OFF and v != "默认")


def workflow_issues(tk, c, inst, cfg):
    """当前配置里读不了的工作流，一条一行（含改法）。给 /status 和给主人的提醒共用。"""
    try: team_wf = _team_wf(c)
    except wfpath.ShapeError: return []
    try: projects = tk.members.pload(tk)
    except Exception: return []
    if not isinstance(projects, dict): return []

    def read_err(v, source, project=""):
        cc = dict(c or {}, workflow=v, **{WF_SOURCE: source, WF_PROJECT: project})
        return workflow(cc, inst=inst, cfg=cfg).get("error") or ""

    rows, follow_team = [], []
    for name, e in projects.items():
        if not isinstance(e, dict): continue
        try: ev = wfpath.workflow_text(e.get("workflow")) if "workflow" in e else ""
        except wfpath.ShapeError: continue   # 形状错误由失败关闭那套说明，不在这里混进路径问题
        if ev in ("", "默认"): follow_team.append(name)
    if _custom_wf(team_wf) and (err := read_err(team_wf, "team")):
        rows.append(T('缺省工作流 team.workflow 读不了') + (T('（影响项目 {0}）', T('、').join(sorted(follow_team))) if follow_team else "") + f"：{err}")
    for name, e in sorted(projects.items()):
        if not isinstance(e, dict) or "workflow" not in e: continue
        try: ev = wfpath.workflow_text(e.get("workflow"))
        except wfpath.ShapeError: continue
        if _custom_wf(ev) and (err := read_err(ev, "project", name)):
            rows.append(T('项目 {0} 的工作流读不了：{1}', name, err))
    return rows


def shape_error(c):
    """projects.json 的 workflow 形状问题；没有是空串。形状不对按失败关闭：方案不登记、活不派。"""
    return (c or {}).get(WF_SHAPE) or ""


def gate_conf(tk, project, c):
    """项目的派活闸门（5.0）：项目自己写了 workflow 用它；没写就用实例配置 team.workflow 当缺省；项目写“无”就是不要闸门；两处都没写也不设。
    返回给 gate、plan_check 用的配置；不设闸门返回 None。workflow 写 内置 或内置工作流的名字就是内置那套检查，写别的是用户自己的工作流。"""
    if pj_bad := tk.members.projects_file_error(tk):
        return dict(c or DEFAULTS, workflow="", **{WF_SHAPE: tk.tr("team.gate.projects_bad", err=pj_bad)})
    e = tk.members.pload(tk).get(project) or {}
    if isinstance(e, dict) and "workflow" in e:
        try: wfpath.workflow_text(e.get("workflow"))
        except wfpath.ShapeError as x:
            return dict(c or DEFAULTS, workflow="", **{WF_SHAPE: T('projects.json 形状不对：项目 {0} 的 {1}；主人在终端修好它再派活', project, x)})
    try: wf = effective_workflow(e, c, tk.ROOT)
    except wfpath.ShapeError as x:
        return dict(c or DEFAULTS, workflow="", **{WF_SHAPE: T('config.json 的 team.workflow 形状不对（{0}）；主人在终端修好它再派活', x)})
    if not wf or wf == WF_OFF: return None
    raw_project = ""
    if isinstance(e, dict) and "workflow" in e:
        try: raw_project = wfpath.workflow_text(e.get("workflow"))
        except wfpath.ShapeError: raw_project = ""
    source = "project" if raw_project not in ("", "默认") else "team"
    return dict(c or DEFAULTS, workflow="" if wf in WF_BUILTIN else wf, **{WF_SOURCE: source, WF_PROJECT: project})

# ---------- 回复里的标记 ----------
# 老写法的标记行（3.27 起不执行）：只用来认出来、从给人看的话里去掉，回复里还写着的退回。
# 标记词的中英写法取自 i18n 的协议词表（mark、task_do）：英文实例里英文会话写 [dispatch]、[no reply]，中文照旧认，不分大小写
_M = lambda *ids: i18n.alt("mark", *ids)
END = re.compile(r"^(?:\u2063OP:|\s*\[(?:/?(?:" + _M("dispatch", "instruct", "plan") + r")|" + _M("handoff", "board", "handover", "deliver", "schedule", "stop", "resume", "silent", "drop_plan", "task_do.handle", "task_do.reverify", "task_do.cancel", "task_do.redeps", "task_do.suspend") + r")(?:\s[^\]]*)?\])", re.I)   # 命令交来的记录行也断开块
DROP = re.compile(r"^\s*\[(?:" + _M("drop_plan") + r")\][ \t]*(.*)$", re.I)
REASON = re.compile(r"^\s*(?:" + _M("reason") + r")\s*[:：]\s*(.*)$", re.I)
SILENT = re.compile(r"^\s*\[(?:" + _M("silent") + r")\][\s。.!！~～]*$", re.I)
SILENT_OPEN = re.compile(r"^\s*\[(?:" + _M("silent") + r")\]", re.I)   # [不回] 开头，后面还写了几句
# 给人看的话里去掉的：一行就完的标记、收尾行、开了块的标记（投递后面带参数）
MARK_LINE = re.compile(r"^\s*\[(?:" + _M("board", "stop", "resume", "task_do.handle", "task_do.reverify", "task_do.cancel", "task_do.redeps", "task_do.suspend") + r")\]", re.I)
MARK_CLOSE = re.compile(r"^\s*\[/(?:" + _M("dispatch", "plan", "instruct") + r")\]\s*$", re.I)
MARK_OPEN = re.compile(r"^\s*\[(?:" + _M("handover", "plan", "handoff") + "|" + _M("deliver") + r"[^\]]*)\]", re.I)
MARK_HEAD = r"\[(?:" + _M("deliver") + r"[^\]]*|" + _M("schedule", "dispatch", "service_cmd") + r")\]"   # 还写着的老标记行（bridge_marks.reply_marks 退回给会话），调用处加 re.I
FENCE = re.compile(r"^\s*(?:`{3,}|~{3,})")

def fenced(lines):
    """哪些行在代码块里（含围栏行）。收尾的围栏要同一种符号、不比开头短、后面没有字。"""
    out, mark = set(), ""
    for i, l in enumerate(lines):
        m = re.match(r"^\s*(`{3,}|~{3,})(.*)$", l)
        if mark:
            out.add(i)
            if m and m.group(1)[0] == mark[0] and len(m.group(1)) >= len(mark) and not m.group(2).strip(): mark = ""
        elif m: out.add(i); mark = m.group(1)
    return out

REC_BLOCK = {"方案": "plan", "看板": "board", "交接": "handover"}   # 命令交来的记录（3.25）换成老写法块的 (头, 正文)

def rec_block(r):
    if r["op"] == "plan": return (r.get("name") or "").strip(), plan_body(r)
    if r["op"] == "board": return (r.get("text") or "").strip(), ""
    return "", (r.get("text") or "").strip()

def plan_body(r):
    """命令交来的方案：版本、另开、预算、去掉按参数拼成正文开头几行（服务写的，正文里这几行已经退回过），后面是标准输入交的定性和任务单。"""
    head = [f"{k}: {r[f]}" for k, f in (("版本", "version"), ("另开", "another"), ("预算", "budget"), ("去掉", "remove")) if (r.get(f) or "").strip()]
    return "\n".join(head + [(r.get("text") or "").strip()]).strip()

def blocks(text, name):
    """拆出命令交来的 [name] 那种记录（方案、看板、交接）。返回 (剩下的文字, [(头一行的字, 正文)])。"""
    text, recs = rec_take(text, {REC_BLOCK[name]})
    return text.strip(), [rec_block(r) for r in recs]

# ---------- 命令交来的记录（tasks.py 的办事命令，3.24） ----------
# 一条记录一行：前缀带本进程启动时随机生成的标签，后面是 JSON。模型写不出这个标签，所以只有服务从收件格拼进来的才认；
# 各处解析先认记录、按字段办，不再从文字里猜。前缀用 U+2063（不是空白，strip 去不掉）。
REC_MARK = "\u2063OP:"
REC_TAG = REC_MARK + secrets.token_hex(8) + " "

def rec_line(r): return REC_TAG + json.dumps(r, ensure_ascii=False)

def rec_of(line):
    """这一行是服务拼进来的记录就返回它，否则 None。"""
    if not (line or "").startswith(REC_TAG): return None
    try: r = json.loads(line[len(REC_TAG):])
    except ValueError: return None
    return r if isinstance(r, dict) else None

def rec_take(text, ops):
    """取出文字里指定操作的记录。返回 (去掉这些记录的文字, [记录])。"""
    keep, out = [], []
    for l in (text or "").split("\n"):
        r = rec_of(l)
        if r is not None and r.get("op") in ops: out.append(r)
        else: keep.append(l)
    return "\n".join(keep), out

class RecBody(str):
    """命令交来的指令正文：原因、发版只看字段（rec），不再从正文里认。拼接后变回普通字符串，正文里也带着这两行，照老规矩认。"""
    rec = None

def rec_body(r):
    body = (r.get("text") or "").strip()
    tail = [T('原因: {0}', r['reason'])] if r.get("reason") else []
    if r.get("release"): tail.append(T('发版: {0}', r['release']))
    if r.get("budget"): tail.append(T('预算加到 {0}', str(r['budget']).strip().lstrip('$')))   # 服务按字段写的，下游照这两句认（正文里写的已经退回过）
    if r.get("unlock-accept"): tail.append(T('放开验收测试'))
    b = RecBody("\n".join([body] + tail).strip()); b.rec = r
    return b

AT_ALL = re.compile(r'<at\s+(?:user_)?ids?\s*=\s*"?all"?\s*>.*?</at>|<@all>|(?<![\w@])@all\b', re.I)
HEADING = re.compile(r'^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$')
TABLE_SEP = re.compile(r'^:?-{3,}:?$')


def _table_cells(line):
    s = line.strip()
    if not (s.startswith('|') and s.endswith('|')): return None
    cells = [x.strip() for x in s.strip('|').split('|')]
    return cells if any(cells) else None


def _table_sep(line):
    cells = _table_cells(line)
    return bool(cells) and all(TABLE_SEP.fullmatch(x.replace(' ', '')) for x in cells)


INLINE_CODE = re.compile(r'`([^`\n]+)`')
# 强调记号判法（主幕僚裁定 2026-12-14）：外侧挨着中文、空白、标点或行首行尾才算记号、去掉；
# 外侧挨着英文字母或数字不算记号——a*b*c、x**2 + y**2、2*3 是乘号原样留。下划线记号内侧挨着
# 英文字母或数字也不算：__init__、snake_case_name 是标识符原样留。行首行尾按没有字符算（不挨字母数字）。
BOLD_MD = re.compile(r'(?<![A-Za-z0-9])(\*\*)(?!\s)(\S(?:.*?\S)?)(?<!\s)(\*\*)(?![A-Za-z0-9])')
BOLD_UNDER = re.compile(r'(?<![A-Za-z0-9])(__)(?![A-Za-z0-9\s])(\S(?:.*?\S)?)(?<![A-Za-z0-9\s])(__)(?![A-Za-z0-9])')
ITALIC_STAR = re.compile(r'(?<![A-Za-z0-9*])(\*)(?![*\s])(\S(?:.*?\S)?)(?<![*\s])(\*)(?![A-Za-z0-9*])')
ITALIC_UNDER = re.compile(r'(?<![A-Za-z0-9_])(_)(?![A-Za-z0-9_\s])(\S(?:.*?\S)?)(?<![A-Za-z0-9_\s])(_)(?![A-Za-z0-9_])')
ITALIC_MD = None   # 旧名单一正则停用，配对在 _plain_emphasis 里按 *, **, _, __ 分开判


def _plain_emphasis(text):
    """去掉加粗、斜体的配对记号，内容留下。重复跑收掉嵌套。星号、下划线分开按自己的边界判法配（记号判法见上面常量）。"""
    text = str(text or "")
    old = None
    while old != text:
        old = text
        text = BOLD_MD.sub(lambda m: m.group(2), text)
        text = BOLD_UNDER.sub(lambda m: m.group(2), text)
        text = ITALIC_STAR.sub(lambda m: m.group(2), text)
        text = ITALIC_UNDER.sub(lambda m: m.group(2), text)
    return text


def _plain_inline_line(line):
    """一行的行内代码：反引号去掉、内容按原字留下（里面的星号本来就是字面内容，不再当强调解析）；其余段去掉强调记号。"""
    out, at = [], 0
    for m in INLINE_CODE.finditer(line):
        out.append(_plain_emphasis(line[at:m.start()]))
        out.append(m.group(1))
        at = m.end()
    out.append(_plain_emphasis(line[at:]))
    return "".join(out)


def plain_inline(text):
    """纯文字投递时去掉行内 Markdown 记号：加粗、斜体、行内代码。 fenced 代码块里的原样保留。"""
    lines, fence = (text or "").splitlines(), set()
    if lines: fence = fenced(lines)
    return "\n".join(line if i in fence else _plain_inline_line(line) for i, line in enumerate(lines))


def plain_reply(text):
    """回复里不许真的 @ 所有人，也不许用表格和小标题：代码块外的这些 Markdown 改成纯文字列表。返回 (改后的文字, 改没改)。"""
    lines, fence, out, changed, i = (text or '').splitlines(), set(), [], False, 0
    if lines: fence = fenced(lines)
    label = i18n.tr(i18n.language(), 'send.at_all')
    while i < len(lines):
        line = lines[i]
        if i in fence:
            out.append(line); i += 1; continue
        line, n = AT_ALL.subn(label, line)
        changed = changed or bool(n)
        m = HEADING.match(line)
        if m:
            out.append('- ' + m.group(1).strip()); changed = True; i += 1; continue
        head = _table_cells(line)
        if head and i + 1 < len(lines) and i + 1 not in fence and _table_sep(lines[i + 1]):
            rows, j = [], i + 2
            while j < len(lines) and j not in fence and _table_cells(lines[j]):
                rows.append(_table_cells(lines[j])); j += 1
            if rows:
                for row in rows:
                    cells = []
                    for k, cell in enumerate(row):
                        name = head[k] if k < len(head) else ''
                        cells.append((name + T('：') if name else '') + cell)
                    out.append('- ' + T('；').join(x for x in cells if x))
                changed = True; i = j; continue
        out.append(line); i += 1
    return '\n'.join(out), changed


def visible(text):
    """要发给人的话：去掉内部标记行和块。返回空串就是不用发。正文里提到、代码块里写着的不动。"""
    keep, skip, fence, why = [], False, False, False
    text = "\n".join(l for l in (text or "").split("\n") if not l.startswith(REC_MARK))   # 命令交来的记录从不给人看
    for l in (text or "").split("\n"):
        if FENCE.match(l) and not skip: fence = not fence
        if fence: keep.append(l); continue
        if why and REASON.match(l): why = False; continue   # [撤方案] 的理由行跟着标记走
        why = bool(DROP.match(l))
        if why: skip = False; continue
        if SILENT.match(l) or MARK_LINE.match(l) or MARK_CLOSE.match(l): skip = False; continue
        if MARK_OPEN.match(l): skip = True; continue
        if skip and END.match(l): skip = False
        if not skip: keep.append(l)
    out = "\n".join(keep).strip()
    out, changed = plain_reply(out)
    return (out + "\n\n" + T('回复里的 @所有人、表格和小标题已由服务改成纯文字。')) if changed and out else out

# ---------- 状态 ----------
_FSIO = None

def _fsio():
    """同目录 fsio.py；团队状态每次改写都要用它，加载过一次放着。"""
    global _FSIO
    if _FSIO is None:
        p = os.path.join(ROOT, "fsio.py")
        st = os.stat(p)
        key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is None:
            sp = importlib.util.spec_from_file_location(key, p)
            m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); sys.modules[key] = m
        _FSIO = m
    return _FSIO

def load():
    try:
        with open(F, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return {}

def _change(fn):
    with LK:
        st = load(); r = fn(st)
        _fsio().write_json(F, st, 1)
        return r

def note(project, text): _change(lambda st: st.setdefault("notes", {}).__setitem__(project, text.strip()[:200]))
def clear_project(project):
    """撤项目的收尾：旧停工键、迁移记号、看板笔记一起抹掉。"""
    def f(st):
        for k in ("held", "held_migrated", "notes"):
            if isinstance(st.get(k), dict): st[k].pop(project, None)
    _change(f)
def handoff(key, text): _change(lambda st: st.setdefault("handoff", {}).__setitem__(key, text.strip()[-3000:]))
def last_handoff(key): return (load().get("handoff") or {}).get(key, "")

def _pending_legacy_held(st):
    """旧项目级停工里还没迁过的项目：{项目: 时间戳}。held_migrated 记下迁过的时间戳，旧 held 原样留着支持回滚和按新时间戳补迁。"""
    if not isinstance(st, dict): return {}
    held, mig = st.get("held"), st.get("held_migrated")
    if not isinstance(held, dict): return {}
    if not isinstance(mig, dict): mig = {}
    return {p: ts for p, ts in held.items() if mig.get(p) != ts}

def matches_legacy_held(tk, t, pending):
    """这个任务是否命中未迁的旧项目级停工：记录自己的 project 或归属容器在 pending 里都算。"""
    if not pending or not isinstance(t, dict): return False
    raw = t.get("project") or ""
    container = tk.members.container_of_task(tk, t)
    return bool(raw in pending or container in pending)

# ---------- 方案 ----------
ITEM = re.compile(r"^\s*[-*]\s+(.+)$")

LIVE_RELEASE = re.compile(r"stable|正式|生产|production|prod\b|上线", re.I)
RELEASE_LINE = re.compile(r"^[ \t]*(?:发版|release)[ \t]*[:：]", re.M | re.I)   # 负责人只认这一行发版，主人点过头的那一轮写（3.19.7）
RELEASE_ASK = re.compile(   # 明说发版的动作。只提到发版、标签、正式的不算：3.19.5 的词表把发版说明、打标签功能这类普通返修也拦了（3.19.7）
    r"发[ \t]*(?:到|一个|个|一版)?[ \t]*(?:GitHub[ \t]*)?(?:release|beta|stable|正式版)"
    r"|(?:建|创建|新建)[ \t]*(?:一个|个)?[ \t]*(?:GitHub[ \t]*)?release"
    r"|打[ \t]*v?\d+(?:\.\d+)+\S{0,12}?[ \t]*(?:的[ \t]*)?(?:标签|tag)|(?:打|推|建)[ \t]*(?:标签|tag)[ \t]*v?\d+(?:\.\d+)+"
    r"|推[ \t]*(?:到[ \t]*)?(?:stable|正式版?|生产|production|prod\b)"
    r"|\bgh[ \t]+release[ \t]+(?:create|upload|edit)\b|\bgit[ \t]+tag\b|\bgit[ \t]+push\b[^\n]*(?:--tags|[ \t]v\d+\.\d|refs/tags)|\bpublish\b", re.I)
CLAUSE = re.compile(r"[，,。；;！!？?：:\n]")
NOT_DO = re.compile(r"不|别|勿|禁|免")
RELEASE_HOW = T('负责人只认正文里单独一行 发版: 发到哪一步（比如 发版: 只发 beta），加上这一行再写；不是发版就换个说法')

def asks_release(body):
    """指令要发版：有一行“发版:”，或明说发版的动作，而且这一小句里没有不、别（“先不要打 v3.21.0 标签和发 Release”不算）。
    返回认出来的那段，不要发版返回空串（3.19.7）。命令交来的只看 --release 字段（3.24）。"""
    r = getattr(body, "rec", None)
    if r is not None: return T('发版: {0}', r['release']) if r.get("release") else ""
    body = body or ""
    m = RELEASE_LINE.search(body)
    if m: return m.group(0).strip()
    for m in RELEASE_ASK.finditer(body):
        if not NOT_DO.search(CLAUSE.split(body[:m.start()])[-1]) and body[m.start() - 1:m.start()] != "没": return m.group(0)
    return ""

def release_held(x, body):
    """主人没说过话的一轮（主控办完事转回来的、任务回报、提问、告警）：给负责人的发版指令不转，要主人点头（3.19.6）。
    只管负责人：老方案的任务照老规矩；任务标题带正式发布的另由 LIVE_RELEASE 管。返回认出来的那段。"""
    return asks_release(body) if x.get("lead") else ""

def release_unmarked(x, body):
    """主人说过话的一轮：主控、上级成员写给主人派的负责人、明说要发版的指令，没写“发版:”那一行的退回补上（负责人只认这一行，3.19.7）。"""
    if not (x.get("lead") and (x.get("requester") or {}).get("owner")) or RELEASE_LINE.search(body or ""): return ""
    return asks_release(body)

def limits(d):
    """不是主人亲口发的派活（成员派的、同事派的），不管项目设没设闸门，正式发布、自定预算、强行重派都要主人点头。返回不放行的原因，空串放行。"""
    if LIVE_RELEASE.search(d["title"]): return T('“{0}”是正式发布，要主人点头', d['title'])
    if d.get("budget"): return T('“{0}”写了预算：接着派不能自己定预算，去掉 --budget 按默认，要加预算找主人', d['title'])
    if d.get("review_ok") or d.get("forced"): return T('“{0}”带了 --review-again 或 --forced：这是主人才能定的', d['title'])
    return ""

def plan_of(project, name): return ((load().get("plans") or {}).get(project) or {}).get(name)

def rows(body):
    """[方案] 正文里“任务:”下面列的任务：[(标题, 第四栏)]。一行写 - 标题 | 文件 | 依赖 | 另开理由，第四栏只有另开的任务写。"""
    m = re.search(r"^\s*任务\s*[:：]\s*$", body or "", re.M)
    got = [[c.strip() for c in x.group(1).split("|")] for x in map(ITEM.match, (body[m.end():] if m else "").split("\n")) if x]
    return [(c[0], c[3] if len(c) > 3 else "") for c in got if not re.match(r"(?:\*\*)?(?:版本|预算|另开|去掉)(?:\*\*)?\s*[:：]", c[0])]

def titles(body):
    """[方案] 正文里“任务:”下面列的标题。"""
    return [x for x, _ in rows(body)]

# ---------- 一个版本一个负责人（2026-11-26 主人定）----------
# 负责人从头做到尾：调研、定性、写、自测、建合并请求都归它，要大量读的它开子代理。另开的只有这两种，评审另算
KINDS = {"检查": T('独立检查：扫描密钥和隐私、干净环境照文档装一遍、独立验收测试'), "独立": T('真正互不相干的块：换一台机器、换一整套工具')}
KIND_ALT = "|".join([re.escape(k) for k in KINDS] + ([i18n.alt("mark", "check", "separate")] if EN else []))
ANOTHER = "|".join([re.escape(i18n.aliases("mark", "another", "zh")[0])] + ([i18n.alt("mark", "another")] if EN else []))   # 第四栏前头的“另开:”
KIND_WORD = re.compile(r"^\s*(?:(?:" + ANOTHER + r")\s*[:：]\s*)?((?:" + KIND_ALT + r"))\s*(?:[:：，,、]\s*|\s+)(\S.*)$", HEAD_FLAG)

def is_review(title, lang="zh"):
    """任务单里标题带“评审”的当成评审；英文实例里英文标题带 review 这个词（Review login flow、Code review）也算，中文实例不认英文（行为不变）。"""
    return "评审" in (title or "") or (lang == "en" and bool(re.search(r"\breviews?\b", title or "", re.I)))

def kind_of(col):
    """第四栏：(种类, 理由)；不是“检查：理由”“独立：理由”的，种类是空串。"""
    m = KIND_WORD.match(col or "")
    return (i18n.label("mark", i18n.canon("mark", m.group(1)), "zh"), m.group(2).strip()) if m else ("", (col or "").strip())

def lead_task(tk, project, name, pool=None):
    """一个负责人的版本里，负责人那个任务（最新派的、没作废的）；没派或老方案返回 None。"""
    ld = (plan_of(project, name) or {}).get("lead")
    xs = [t for t in (pool if pool is not None else tk.all_tasks()) if ld and t.get("project") == project and t.get("plan") == name and t["title"] == ld and t["status"] not in DEAD]
    return max(xs, key=lambda t: t["id"]) if xs else None

NEXT = T('返修、发版也不另列任务，到时候用 tasks.py instruct 叫负责人接着做（返修加 --reason 评审必修；发版要主人点过头，那一轮加 --release 发到哪一步 --reason 下一步）')   # 一个负责人的版本没有单列的发版任务（3.19.4）
ONE_LEAD = (T('一个版本只派一个负责人任务：调研、定性、写、自测、跑全量、建合并请求都归它，要大量读的它在自己会话里开子代理，同一件事的几个阶段、几个方向都算它的。真要另开的只有两种，第四栏写“检查：理由”（') + KINDS["检查"] + T('）或“独立：理由”（') + KINDS["独立"] + T('）；评审照写。不派收口：负责人自己合、自己建合并请求。') + NEXT)

def register_plan(tk, project, name, body, c):
    """登记方案：项目有闸门（自己的 workflow，或没单独设时的 team.workflow 缺省）按工作流的规矩查、登记；没设就只登记任务单。返回出错说明，空串就是登记好了。"""
    g = gate_conf(tk, project, c)
    return (plan_check(tk, project, name, body, g) if g else "") or save_plan(project, name, body, tk, g or c, **({"loose": True} if g is None else {}))

def save_plan(project, name, body, tk=None, c=None, loose=False):
    """[方案] 名称：登记任务单。一行一个任务，写 - 标题 | 文件 | 依赖。返回出错说明，空串就是登记好了。
    重发同名的：任务单列全了原来的，整份换成新的；没列全就是往里补，原来的任务和正文都留着。不做的写一行“去掉: 标题一、标题二”（已经派出去的去不掉，用 [取消任务]）。
    新登记的版本是一个负责人的（记下 lead）：任务单里一个不写第四栏的任务是负责人，评审照写，另开的第四栏写“检查：理由”“独立：理由”，一个版本最多 max_tasks 项（做完的也算，不含评审）。
    3.19 以前登记的老方案（没有 lead）照老规矩往里补：没做完的开发任务最多 max_tasks 个，另加收口、评审。"""
    name = name.strip()
    if not name: return T('方案没写名称（--name）')
    items, old, text = titles(body), plan_of(project, name) or {}, body
    if old.get("dropped"): old = {}   # 撤掉的重登当新登记：没派的旧任务、旧正文不带回来，撤之前失败的也不算
    if not items and not (old and _line(body, "去掉", 600)): return T('方案“{0}”没有任务单：正文写一行“任务:”，下面一行一个任务，- 标题 | 文件 | 依赖', name)
    if len(set(items)) != len(items): return T('方案“{0}”里有重名的任务', name)
    mine = [t for t in tk.all_tasks() if t.get("project") == project and t.get("plan") == name and t["status"] not in DEAD] if tk else []
    mine = [t for t in mine if t["status"] not in ("failed", "lost") or t["title"] in (old.get("items") or [])]
    done, sent = {t["title"] for t in mine if t["status"] == "done"}, [t["title"] for t in mine]
    cut, drop = _line(body, "去掉", 600), set()
    for i in sorted(old.get("items") or [], key=len, reverse=True):   # 标题里带顿号、逗号的先整条认出来
        new = re.sub(r"(^|[,，、;；])\s*" + re.escape(i) + r"\s*(?=$|[,，、;；])", r"\1", cut)
        if new != cut: drop.add(i); cut = new
    left = [x.strip() for x in re.split(r"[,，、;；]+", cut) if x.strip()]
    if left: return T('要去掉的“{0}”不在方案“{1}”的任务单里（有：{2}），标题要一样', T('、').join(left), name, T('、').join(old.get('items') or []))
    if drop & set(sent): return T('“{0}”已经派出去了，从任务单里去不掉：不做了先用 tasks.py task --do 取消任务，再发一次', T('、').join(i for i in sent if i in drop))
    need = [(t, x) for t in mine if t["status"] not in ("done", "failed", "lost") for x in t.get("deps") or [] if x in drop]
    if need: return T('“{0}”还有 {1} 等着它，去不掉：先用 tasks.py task --do 取消任务 收掉它，改好依赖再派', need[0][1], tk.ref(need[0][0]))
    had = [i for i in old.get("items") or [] if i not in drop]
    if set(had) - set(items):   # 没列全：往里补
        items = had + [i for i in items if i not in had]
        head = (old.get("text") or "")[:max(1500, PLAN_TEXT - len(body) - 20)].rstrip()
        text = T('{0}\n\n[补充]\n{1}', head, body)
    items = [i for i in items if i not in drop]
    items += [i for i in dict.fromkeys(sent) if i not in items]
    new, c = [i for i in items if i not in done], c or DEFAULTS
    ver = version_of(body) or canon_ver(old.get("version")) or ""
    keep = {}
    if loose:   # 项目没设闸门：只登记任务单，不查版本、负责人、个数这些工作流的规矩
        _change(lambda st: st.setdefault("plans", {}).setdefault(project, {}).__setitem__(
            name, {"items": items, "text": text[:PLAN_TEXT], "at": time.time(), "version": ver, **({"budget": b} if (b := budget_of(body) or old.get("budget")) else {})}))
        return ""
    lg = getattr(tk, "LANG", "zh")
    if ver != ADHOC and (not old or "lead" in old):   # 一个负责人的版本：新登记的都是；老方案照老规矩收完
        lead = old.get("lead") if old.get("lead") in items else ""
        extra, cols, heads = {k: v for k, v in (old.get("extra") or {}).items() if k in items}, dict(rows(body)), []
        for i in items:
            if i == lead or i in extra or is_review(i, lg): continue
            k, why = kind_of(cols.get(i, ""))
            if k and len(why) >= 2: extra[i] = (k + T('：') + why)[:200]; continue
            if cols.get(i): return T('“{0}”第四栏写的是“{1}”：另开的只有两种，写“检查：理由”（{2}）或“独立：理由”（{3}）；同一件事的几个阶段、几个方向归负责人，不写第四栏就是负责人', i, cols[i][:40], KINDS['检查'], KINDS['独立'])
            heads.append(i)
        if lead and heads:
            lt = next((tk.ref(t) for t in sorted(mine, key=lambda t: -t["id"]) if t["title"] == lead), "") if tk else ""
            return (T('这个版本的负责人是“{0}”{1}：新需求点交给它，已经派出去的用 tasks.py instruct --task {2} --reason 需求变 补，还没派的写进它的任务书。“{3}”要是检查或互不相干的块，第四栏写“检查：理由”或“独立：理由”再发；', lead, lt, lt or T('短名#N'), T('、').join(heads)[:120]) + NEXT)
        if not lead:
            if not heads:
                rv = [i for i in items if is_review(i, lg)]
                return (T('方案“{0}”没有负责人任务：任务单里写一个不带第四栏的任务，这个版本由它从头做到尾', name)
                        + (T('（标题带“评审”的都当成评审了：{0}；负责人的标题别带这两个字）', T('、').join(rv)[:80]) if rv else "") + f"。{ONE_LEAD}")
            if len(heads) > 1: return T('方案“{0}”有 {1} 个负责人任务（{2}）。{3}', name, len(heads), T('、').join(heads)[:120], ONE_LEAD)
            lead = heads[0]
        n = len([i for i in items if not is_review(i, lg)])
        if n > c["max_tasks"]: return T('方案“{0}”有 {1} 项（负责人加另开的，做完的也算，不含评审），一个版本最多 {2} 项：同一件事的几个阶段、几个方向都归负责人；还是太多，这个版本先做最要紧的，其余放下一个版本', name, n, c['max_tasks'])
        keep = {"lead": lead, **({"extra": extra} if extra else {})}
    elif len(new) > c["max_tasks"] + 2:
        return T('方案“{0}”没做完的有 {1} 个，太多（开发任务最多 {2} 个，另加收口、评审）：同一类页面、同一套文件、一个接一个的活合成一个任务；还是太多，这个版本先做最要紧的，其余放下一个版本', name, len(new), c['max_tasks'])
    _change(lambda st: st.setdefault("plans", {}).setdefault(project, {}).__setitem__(
        name, {"items": items, "text": text[:PLAN_TEXT], "at": time.time(), "version": ver, **keep, **({"budget": b} if (b := budget_of(body) or old.get("budget")) else {})}))
    return ""

# ---------- 版本：项目类的活一个版本一个方案、一个合并请求，测试、CI、评审、发版每个版本只做一次（2026-11-25 主人定）----------
ADHOC = "临时"   # 机器值固定中文：存进 plans.json 的 version、比较都按它，不随语言变；给人看时才译（T('临时')），认输入中英两种（canon_ver）。一个任务就做完的小活：不派收口，自己测、自己建合并请求；改动要合并的后面跟一个评审
ADHOC_EN = "temporary"   # 英文写法的认词（小写归一后比）；修复前英文实例存进 plans.json 的 Temporary 也照它归一

def canon_ver(v):
    """版本号的机器归一：临时活的中英写法（和修复前英文实例存的 Temporary）都归一成固定中文 临时；其余版本号原样（版本号是人起的，不翻）。"""
    s = (v or "").strip()
    return ADHOC if s.startswith(ADHOC) or s.lower().startswith(ADHOC_EN) else s

ADHOC_DAY = 3    # 一个项目一天最多几个临时活，再多就该攒成一个版本
PLAN_TEXT = 6000   # 方案正文留多少字，派出去的任务都带着

def _line(body, name, n=60):
    m = re.search(r"^\s*(?:[-*]\s+)?(?:\*\*)?" + name + r"(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(\S.{0,%d}?)\s*(?:\*\*)?\s*$" % n, body or "", re.M)
    return m.group(1) if m else ""

def version_of(body):
    v = re.split(r"[（(]", _line(body, "版本"), maxsplit=1)[0].strip(" *`")
    return canon_ver(v)   # 版本行写 临时（…）/temporary… 都归一成机器值

SEMVER = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")

def repo_of(tk, project):
    """项目的仓库：这个项目最近一个任务的仓库；还没有任务的返回空串。"""
    ts = [t for t in tk.all_tasks() if t.get("project") == project and t.get("repo")] if tk else []
    return max(ts, key=lambda t: t["id"])["repo"] if ts else ""

def shipped(repo, ver):
    """版本号发过没有：仓库里有这个版本的标签，或者比最大的版本标签还旧。返回一句说明，没发过返回空串。
    只认 x.y.z（日期-主题、两段的不查）；仓库取不到、git 出错都不拦。起因（2026-11-26）：发版占了老方案登记的版本号，主负责人凭记忆重发方案会把版本号改回去。"""
    m = SEMVER.fullmatch(ver or "")
    if not m or not repo: return ""
    try: out = subprocess.run(["git", "-C", os.path.expanduser(str(repo)), "tag", "-l"], capture_output=True, text=True, timeout=10).stdout
    except Exception: return ""
    tags = [(tuple(map(int, x.groups())), x.group(0)) for x in map(SEMVER.fullmatch, out.split()) if x]
    if not tags: return ""
    me, top = tuple(map(int, m.groups())), max(tags)
    hit = next((s for v, s in tags if v == me), "")
    if hit: return T('版本 {0} 已经发过（标签 {1}）', ver, hit)
    return T('版本 {0} 比已经发的 {1} 旧', ver, top[1]) if me < top[0] else ""

def budget_of(body):
    m = re.match(r"\$?\s*(\d+(?:\.\d+)?)", _line(body, "预算"))
    return float(m.group(1)) if m and float(m.group(1)) > 0 else 0

def plan_open(tk, project, name):
    """方案还能往里补活：有没做完的、收口还没开工（一个负责人的版本：评审还没开工）。一天没动静又没有活的不算。"""
    p = plan_of(project, name) or {}
    if p.get("dropped"): return False
    ts = [t for t in tk.all_tasks() if t.get("project") == project and t.get("plan") == name and t["status"] not in DEAD]
    if any((t.get("closing") or ("lead" in p and t.get("role") == "评审")) and t["status"] in ("running", "waiting", "done") for t in ts): return False
    if not set(p.get("items") or ()) - {t["title"] for t in ts if t["status"] == "done"}: return False
    return any(t["status"] in tk.ACTIVE + ("pending",) for t in ts) or time.time() - max([p.get("at") or 0] + [t.get("updated") or 0 for t in ts]) < 86400

def plan_check(tk, project, name, body, c=None):
    """登记新方案前：写没写版本、是不是又另起了一个。返回不放行的原因，空串放行。这些都是内置工作流的规矩，换了工作流不查。"""
    if shape_error(c): return shape_error(c)
    if not builtin_wf(c): return ""
    name, plans = name.strip(), {n: p for n, p in ((load().get("plans") or {}).get(project) or {}).items() if not p.get("dropped")}   # 撤掉的不占版本、不挡新方案；同名重登照新方案查
    ver, why, small = version_of(body), _line(body, "另开", 600), [x for x in titles(body) if "评审" not in x]
    if name in plans:   # 重发已有的方案就是往里补；收口过的方案名不拿来做新版本，临时的不变成版本、版本的不变成临时
        was, on = canon_ver(plans[name].get("version")), plan_open(tk, project, name)
        if was == ADHOC:
            more = [x for x in small if x not in plans[name]["items"]]
            if not on and (more or (ver and ver != was)): return T('方案“{0}”是做完的临时活，不往里加：再有小活另起一个方案名加 --version {1}，几个点一起做就写版本号', name, T('临时'))
            if more and [x for x in plans[name]["items"] if "评审" not in x] or ver and ver != was: return T('方案“{0}”是临时活，只装一个任务：几个点一起做，另起一个方案写版本号', name)
            return ""
        if ver == ADHOC: return T('方案“{0}”不是临时活，不能改成 --version {1}：小活另起一个方案名', name, T('临时'))
        if ver and was and ver != was and not on: return T('方案“{0}”是版本 {1} 用过的，已经收口：新版本 {2} 换个方案名', name, was, ver)
        same = next((n for n, p in plans.items() if n != name and ver and ver != was and canon_ver(p.get("version")) == ver), "")
        if same: return T('版本 {0} 已经有方案“{1}”：一个版本只用一个方案', ver, same)
        s = shipped(repo_of(tk, project), ver or was) if on and not why else ""   # 记着旧版本号重发的、别的版本先发了的：改成没发过的新版本号
        return T('{0}：方案“{1}”改成一个没发过、比它新的版本号再发（--version x.y.z）；真要补发旧版本，加 --another 理由', s, name) if s else ""
    if not name: return ""
    if not ver: return T('方案“{0}”没写版本：加 --version x.y.z（没有版本号写 日期-主题）；一个任务就做完的小活写 --version {1}', name, T('临时'))
    if ver == ADHOC:
        if len(small) > 1: return T('--version {0} 的方案只装一个任务（要合并的再加一个评审），这里有 {1} 个：按版本做，写版本号', T('临时'), len(small))
        day = sum(1 for p in plans.values() if canon_ver(p.get("version")) == ADHOC and time.time() - (p.get("at") or 0) < 86400)
        return T('{0} 一天里已经有 {1} 个临时活：攒成一个版本做；真要单独做，加 --another 理由', project, day) if day >= ADHOC_DAY and not why else ""
    same = next((n for n, p in plans.items() if canon_ver(p.get("version")) == ver), "")
    if same and not why:
        if "lead" not in plans[same]: return T('版本 {0} 已经有方案“{1}”：这个版本的活（返修、预发、发版也算）都写进它的任务单，再交一次 tasks.py plan --name {2}；要做下一个版本就换版本号', ver, same, same)
        ld, lt = plans[same]["lead"], (lead_task(tk, project, same) if tk else None)   # 一个负责人的版本：写进任务单会被当成第二个负责人退回（3.19.4）
        how = T('用 tasks.py instruct --task {0} --reason X 叫它接着做（发版要主人点过头，那一轮加 --release 发到哪一步 --reason 下一步）', tk.ref(lt)) if lt else T('它还没派，写进它的任务书')
        return (T('版本 {0} 已经有方案“{1}”，这个版本的活都归它的负责人“{2}”：返修、发版不另列任务，{3}；要跟负责人分开的检查、互不相干的块加进方案 {4}（再交一次 tasks.py plan --name {5}），第四栏写理由；要做下一个版本就换版本号', ver, same, ld, how, same, same))
    s = "" if why else shipped(repo_of(tk, project), ver)
    if s: return T('{0}：换一个没发过、比它新的版本号；真要补发旧版本，加 --another 理由', s)
    op = sorted((p.get("at") or 0, n) for n, p in plans.items() if canon_ver(p.get("version")) != ADHOC and "lead" in p and plan_open(tk, project, n))
    if not op or why: return ""   # 开着的只有 3.19 以前登记的老方案：新需求另登一个负责人的版本，老方案照老规矩收完（3.19.2）
    o = op[-1][1]
    v, lt = plans[o].get("version"), lead_task(tk, project, o)
    return (T('{0} 的方案“{1}”{2}还没做完，同一个项目一次只做一个版本：新需求点交给它的负责人', project, o, T('（版本 {0}）', v) if v else '')
            + (T(' {0}，用 tasks.py instruct --task {1} --reason 需求变 补', tk.ref(lt), tk.ref(lt)) if lt else T('“{0}”，写进它的任务书再派', plans[o]['lead']))
            + T('；是检查、互不相干的块，就加进方案 {0}（再交一次 tasks.py plan --name {1}），第四栏写理由。一个任务就做完的小活写 --version {2}；真要另开一个版本（线上急修、互不相干的仓库）加 --another 理由”', o, o, T('临时')))

def drop_plan(tk, project, name, why, who, key=""):
    """[撤方案]：打上已撤标记，文字和任务都不动；同名重登就恢复。返回 (没办成的原因, 是不是重送)。"""
    def f(st):
        seen = st.setdefault("drop_seen", [])
        if key and key in seen: return "", True
        p = ((st.get("plans") or {}).get(project) or {}).get(name)
        if not p: return T('没有登记过方案“{0}”（名称要跟登记的一字不差）', name), False
        if p.get("dropped"): return T('方案“{0}”已经撤过了', name), False
        live = [t for t in tk.all_tasks() if t.get("project") == project and t.get("plan") == name and t["status"] in tk.ACTIVE + ("pending",)]
        if live: return T('方案“{0}”还有没完的任务：', name) + T('、').join(f"{tk.ref(t)}（{tk.LABEL.get(t['status'], t['status'])}）" for t in live) + T('，先收掉再撤'), False
        p["dropped"] = {"at": time.time(), "who": who[:80], "why": why[:300]}
        if key: st["drop_seen"] = (seen + [key])[-200:]
        return "", False
    return _change(f)

def dropped(project, name):
    """撤掉的方案返回 {at, who, why}，没撤返回 None。"""
    return (plan_of(project, name) or {}).get("dropped") if name else None

def left_over(t):
    """方案撤了还留着的失败任务：状态不动，不再当成要人定的事。"""
    return t["status"] in ("failed", "lost") and bool(dropped(t.get("project"), t.get("plan")))

def _stem(p): return re.split(r"[*?\[]", p, maxsplit=1)[0].rstrip("/")
def overlap(a, b):
    for x in a:
        for y in b:
            x1, y1 = _stem(x), _stem(y)
            if x1 == y1 or x1.startswith(y1 + "/") or y1.startswith(x1 + "/") or ("*" in x and y1.startswith(x1)) or ("*" in y and x1.startswith(y1)): return True
    return False

def gate(tk, project, d, c):
    """派活前的闸门。返回不放行的原因，空串就是放行。"""
    if shape_error(c): return f"“{d['title']}”{shape_error(c)}"
    if not d.get("plan"): return T('“{0}”没写 --plan：先用 tasks.py plan 登记任务单，再照着派', d['title'])
    p = plan_of(project, d["plan"])
    if not p: return T('没有登记过方案“{0}”：先用 tasks.py plan --name {1} 登记', d['plan'], d['plan'])
    if p.get("dropped"): return T('方案“{0}”已撤（{1}），不派；要接着做就重新登记（tasks.py plan --name {2}）', d['plan'], p['dropped'].get('why', '')[:80], d['plan'])
    v = canon_ver(p.get("version")) or ""   # 修复前英文实例存的 Temporary 归一成机器值再比
    if builtin_wf(c) and v != ADHOC and not _line(p.get("text"), "另开", 600) and plan_open(tk, project, d["plan"]) and (s := shipped(d.get("repo") or repo_of(tk, project), v)):   # 收口过的不查：版本号改不了，评审复核、返修照派（3.19.3）
        return T('{0}：方案“{1}”先改成一个没发过、比它新的版本号（重交 tasks.py plan --name {2} --version x.y.z），再派；真要用这个版本号，方案加 --another 理由', s, d['plan'], d['plan'])
    raw, got = d.get("deps_raw") or "", []
    for it in sorted((i for i in p["items"] if re.search(r"[,，、;；]", i)), key=len, reverse=True):   # 标题里带顿号、逗号的先整条认出来，再拆剩下的
        if it in raw: got.append(it); raw = raw.replace(it, "、")
    if got: d["deps"] = got + [x.strip() for x in re.split(r"[,，、;；]+", raw) if x.strip() and not tk.is_none_word(x)]
    if d["title"] not in p["items"]: return T('“{0}”不在方案“{1}”的任务单里（有：{2}），标题要一样；要加活先更新方案', d['title'], d['plan'], T('、').join(p['items']))
    if "lead" in p:   # 任务单没有角色栏，登记时按标题分了类：派的时候角色、收口要跟登记的对得上，不能换个写法绕过一个负责人
        if d.get("closing"): return T('方案“{0}”是一个负责人的版本，不派收口：负责人“{1}”自己合进另开任务的分支、跑全量、建合并请求；派活里去掉“收口: 是”', d['plan'], p['lead'])
        if is_review(d["title"], getattr(tk, "LANG", "zh")) and d.get("role") != "评审": return T('“{0}”在任务单里登记的是评审，角色写“评审”', d['title'])
        if not is_review(d["title"], getattr(tk, "LANG", "zh")) and d.get("role") == "评审": return T('“{0}”在任务单里登记的不是评审，角色不能写“评审”：评审的标题里要有“评审”两个字，先用 tasks.py plan 补进任务单', d['title'])
    mine = [t for t in tk.all_tasks() if t.get("project") == project and t.get("plan") == d["plan"]]
    if any(t["title"] == d["title"] and t["status"] not in ("cancelled", "rejected", "expired", "failed") for t in mine): return T('“{0}”已经派过了', d['title'])
    if len([t for t in mine if t["status"] not in DEAD]) >= c["max_tasks"] * 3: return T('方案“{0}”已经派了 {1} 个任务，先把这个版本收尾，剩下的放下一个版本', d['plan'], len(mine))
    if builtin_wf(c) and d.get("role") == "评审" and not d.get("review_ok"):   # 一轮全面看、一轮复核必修就够；再多是花钱磨，要人定
        n = sum(t.get("role") == "评审" and t["status"] not in DEAD + ("failed", "lost") for t in mine)
        if n >= c["max_reviews"]: return T('方案“{0}”已经评审过 {1} 轮，不自动开下一轮：剩下的必修项自己核对修没修好就收，拿不准用 tasks.py send --to 主人 --kind 问题 请主人定；要不要再审由主人另行安排，成员派活不能带 --review-again', d['plan'], n)
    if builtin_wf(c) and c["brief_check"] and d.get("role") in ("开发", "排查") and not d.get("closing"):   # 2026-11-24 逐条看过 28 次返工：约四成主要是任务书没核实、没列边界、没给验收办法
        miss = [h for h in BRIEF_HEADS if not brief_part(d.get("brief"), h)]
        if miss: return T('“{0}”的任务书缺“{1}”：各写一行开头，内容写实。{2}', d['title'], T('、').join(brief_head(h) for h in miss), T('；').join(brief_head(h) + '＝' + BRIEF_HEADS[h] for h in miss))
    if d.get("role") == "开发" and not d.get("verify") and not d.get("verify_said"): return T('“{0}”没写“验证:”：写一条能判断做没做成的命令，实在没有写 无', d['title'])
    fs = d.get("files") or []
    if not d.get("closing") and d.get("role") != "评审":
        if not fs: return T('“{0}”没写“文件:”：写它独占改的文件或目录', d['title'])
        if any(_stem(x) in ("", ".") for x in fs): return T('“{0}”的文件范围是整个仓库，要拆小', d['title'])
    bad = [x for x in d.get("deps") or [] if not x in p["items"] and not tk.resolve(x)[0]]
    return T('“{0}”依赖的 {1} 不在任务单里', d['title'], T('、').join(bad)) if bad else ""

DEAD = ("cancelled", "rejected", "expired")

def plan_tasks(t, pool):
    """同一方案里还算数的任务，一个标题只留最新的。"""
    by = {}
    for y in pool:
        if y.get("plan") == t.get("plan") and y.get("project") == t.get("project") and y["status"] not in DEAD: by[y["title"]] = y
    return by

def dep_tasks(tk, t, pool=None):
    """[(依赖写法, 任务或 None)]：按标题在同一方案里找最新的一个，或按短名#N 找。收口还等方案里的全部小任务，除了等它的（如评审）。"""
    pool = pool if pool is not None else tk.all_tasks()
    if t.get("plan") and hasattr(tk, "plan_pool"):
        have = {x["id"] for x in pool}
        pool = pool + [x for x in tk.plan_pool(t.get("project"), t.get("plan")) if x["id"] not in have]   # 只补同一方案，含已结束的依赖和取消记录
    by, out = plan_tasks(t, pool), []
    for x in t.get("deps") or []: out.append((x, by.get(x) if x != t["title"] else None) if x in by else (x, (tk.resolve_index(x) if hasattr(tk, "resolve_index") else tk.resolve(x, pool))[0]))
    if t.get("closing") or t.get("wait_all"):   # wait_all：一个负责人的版本里的评审，等齐负责人和另开的（不等别的评审），收口原来管的这件事归它
        ok = t.get("deps_ok") or []   # 失败后取消、还没重派的也要等；[改依赖] 收口之后不等
        skip = lambda y: t.get("wait_all") and y.get("role") == "评审"
        lost = {y["title"] for y in pool if y.get("cancelled_from") and y["status"] in DEAD and y.get("plan") == t["plan"] and y.get("project") == t.get("project") and y["id"] not in ok and not skip(y)} - set(by) - set(t.get("deps") or [])
        out += [(n, None) for n in sorted(lost)]
        after, grew = {t["title"]}, True
        while grew:
            new = {n for n, y in by.items() if n not in after and after & set(y.get("deps") or [])}
            after |= new; grew = bool(new)
        seen = {y["id"] for _, y in out if y}
        out += [(n, y) for n, y in by.items() if n not in after and y["id"] not in seen and y["id"] != t["id"] and not y.get("closing") and not skip(y)]
    return out

def merge_list(tk, t):
    """开工要先合进来的任务：依赖，加上同一方案里改过同一块文件、已经做完的。一个负责人的版本，评审只合负责人的分支（就是这个版本的合并请求），另开的合没合进去由评审核对。"""
    pool = tk.all_tasks()
    if t.get("wait_all"): return [y for y in [lead_task(tk, t.get("project"), t.get("plan"), pool)] if y]
    out = [y for _, y in dep_tasks(tk, t, pool) if y]
    ids = {y["id"] for y in out} | {t["id"]}
    return out + [y for y in plan_tasks(t, pool).values() if y["id"] not in ids and y["status"] == "done" and overlap(t.get("files") or [], y.get("files") or [])]

def blockers(tk, t, pool):
    """挡着这个任务、自己又不会再动的上游：[(认重用的键, 任务, 说明)]。失败、中断的过 3 分钟还没人管才算，取消作废的马上算。"""
    out, now = [], time.time()
    for x, y in dep_tasks(tk, t, pool):
        if not y:   # 按标题找不到还算数的：最近一个是取消、作废的
            dead = [z for z in pool if z.get("plan") == t.get("plan") and z.get("project") == t.get("project") and z["title"] == x and z["status"] in DEAD]
            y = dead[-1] if dead else None
        if not y: continue
        if y["status"] in DEAD or (y["status"] in ("failed", "lost") and now - (y.get("updated") or 0) > 180):
            out.append((f"{y['id']}:{y['status']}:{y.get('turn') or 0}", y, f"{tk.ref(y)} {tk.LABEL.get(y['status'])}" + T('：') + y['title']))
    return out

def waiting_on(tk, y, pool):
    """等着 y 的排队任务。"""
    return [t for t in pool if t["status"] == "approved" and t.get("plan") and t["id"] != y["id"] and t.get("project") == y.get("project")
            and (any(d and d["id"] == y["id"] for _, d in dep_tasks(tk, t, pool)) or (t.get("plan") == y.get("plan") and y["title"] in (t.get("deps") or []) and y["status"] in DEAD))]

def opened_on(tk, y, pool):
    """依赖 y、已经开工（在跑、停在提问）而且没挂起的任务。"""
    return [t for t in pool if t["status"] in ("running", "waiting") and t.get("plan") and not t.get("hold") and t["id"] != y["id"]
            and t.get("project") == y.get("project") and any(d and d["id"] == y["id"] for _, d in dep_tasks(tk, t, pool))]

def waits(tk, t, c, pool=None):
    """这个任务现在为什么先别开；空串就是可以开。pool 是调用方这一轮已经读好的全部任务，不传就现读。"""
    if matches_legacy_held(tk, t, _pending_legacy_held(load())): return T('项目停工（迁移未完成）')
    if tk.is_held(t): return T('任务停工')
    if t.get("hold"): return T('挂起：{0}', t['hold']['why'][:80])
    if not t.get("plan"): return ""
    pool = tk.all_tasks() if pool is None else pool
    for x, y in dep_tasks(tk, t, pool):
        if not y: return T('等依赖“{0}”派出来', x)
        if not tk.accepted(y): return T('等 {0}', tk.ref(y)) + (T('（做完了，它的上级还没收）') if y["status"] == "done" else "")
    mine = [x for x in pool if x.get("project") == t.get("project") and x["id"] != t["id"] and x.get("plan")]
    for x in mine:
        if not overlap(t.get("files") or [], x.get("files") or []): continue
        # 排在前面、自己也能开的才让；它还在等依赖就不让，免得绕一圈互相等
        if x["status"] in ("running", "waiting") or (x["status"] == "approved" and x["id"] < t["id"]
                                                     and not x.get("hold") and all(tk.accepted(y) for _, y in dep_tasks(tk, x, pool))):
            return T('跟 {0} 改同一块文件，等它', tk.ref(x))
    if sum(x["status"] == "running" for x in mine) >= c["max_parallel"]: return T('等名额：项目同时最多 {0} 个', c['max_parallel'])
    return ""

def migrate_legacy_held(tk):
    """把旧的 team3.json["held"]（项目级停工）逐项迁到命中的任务上（任务级 held）。全部落盘成功后才记 held_migrated；
    磁盘上的旧 held 保留不动，支持回滚和“回滚—再停—再升”按新时间戳补迁。返回迁停的编号列表。"""
    st = load(); pending = _pending_legacy_held(st)
    if not pending: return []
    moved = []
    for t in tk.live_tasks():
        if t.get("schedule") or tk.is_need_root(t) or not matches_legacy_held(tk, t, pending): continue
        code, after = tk.pause_one_task(t, on=True)
        if code == "paused": moved.append(tk.ref(after or t))
        elif code == "cloud_running": tk.decide(T('旧项目停工跳过云端任务'), task=tk.ref(after or t), why=code)
    _change(lambda s: s.setdefault("held_migrated", {}).update(pending))
    tk.decide(T('迁移旧项目停工'), projects=T('、').join(sorted(pending)) if tk.LANG == "zh" else ", ".join(sorted(pending)),
              tasks=T('、').join(moved) if tk.LANG == "zh" else ", ".join(moved))
    return moved


# ---------- 看板 ----------
def board(tk, project=None, limit=1800):
    """按任务状态生成，主控和项目主负责人照它汇报。只有看板展示按归属容器归组（shop-admin 的活归在 shop 下）；
    方案、笔记、编号仍按任务记录里的原始 project 查，不搬不换——容器组里的方案行汇总所有归进这个容器的原始短名。"""
    cont = lambda t: tk.members.container_of_task(tk, t)
    ent_at = {}
    def recreated_after(t):   # 撤掉再同名重建：老项目的“最近结束”不算新项目的（任务结束时间早于条目重建时间）
        c = cont(t)
        if c not in ent_at: ent_at[c] = float((tk.members.pload(tk).get(c) or {}).get("at") or 0)
        return ent_at[c] and (t.get("updated") or 0) < ent_at[c]
    st, now, by, pool = load(), time.time(), {}, tk.all_tasks()
    orig_names = {}   # 容器 -> 归进它的原始 project 短名（方案、笔记按原始名查）
    for t in pool:
        orig_names.setdefault(cont(t), set()).add(t.get("project") or "task")
        if t.get("schedule") or (project and cont(t) != project) or t.get("cancelled_from") or t.get("superseded_by") or left_over(t): continue   # 被顶替的旧尝试不占看板的行
        if t["status"] in tk.ACTIVE + ("pending",) or (t["status"] in ("done", "failed", "lost", "cancelled") and now - (t.get("updated") or 0) < 12 * 3600 and not recreated_after(t)):
            by.setdefault(cont(t), []).append(t)
    out = []
    for p, ts in sorted(by.items()):
        out.append(f"{p}" + ("：" if tk.LANG == "zh" else ": ") + ((st.get("notes") or {}).get(p) or ""))
        names = orig_names.get(p) or {p}
        rest = {}
        for on in names:
            for n, x in ((st.get("plans") or {}).get(on) or {}).items():
                if now - x["at"] < 7 * 86400 and not x.get("dropped"):
                    rest[n] = [i for i in x["items"] if not any(t.get("plan") == n and t["title"] == i for t in pool if t.get("project") == on)]
        act = [t for t in ts if t["status"] in tk.ACTIVE + ("pending",)]
        for t in act + sorted((t for t in ts if t not in act), key=lambda t: -(t.get("updated") or 0))[:4]:
            why = tk.disp_wait_why(t.get("wait_why")) if t["status"] == "approved" else tk.gate_text(t)
            out.append(f"· {tk.ref(t)} {tk.LABEL.get(t['status'], t['status'])} {t['title'][:30]}" + (T('（') + why + T('）') if why else ""))
        for n, items in rest.items():
            if items: out.append(T('· 方案“{0}”还没派：{1}', n, T('、').join(items)[:120]))
        old = [n for on in names for n, x in ((st.get("plans") or {}).get(on) or {}).items() if "lead" not in x and canon_ver(x.get("version")) != ADHOC and not x.get("dropped") and plan_open(tk, on, n)]
        if old: out.append(T('· 老规矩的方案（3.19 升级前登记的，照原来的办法收完，不用改成一个负责人；新需求另登一个新版本）：{0}', T('、').join(old)[:120]))
    return "\n".join(out)[:limit]
