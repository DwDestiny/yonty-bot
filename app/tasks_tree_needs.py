"""需求根、待办/阻塞与 need 视图。

Input:  任务树节点、规则快照和上下文材料
Output: 需求视图、上下文包和节点文件函数
Pos:    tasks.py 的需求视图部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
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

__all__ = ['INDEX_ROWS', 'REPORT_MIN_CHARS', 'PRIOR_CHARS', '_node_ok', '_entry_ok', 'tree_text', 'attempts_of', '_add_mark', '_marked', 'need_adds',
    '_chain_path', 'need_view', '_fmt_entry_time', '_cut_chars', '_chain_row', 'need_chain', '_owner_line', '_add_line', '_context_relevant',
    '_read_json_rows', '_rules_snap_rows', '_rules_by_kind', 'rules_update_info', 'write_rules_new', '_rule_cap', '_flat_block_text',
    '_rule_excerpt', '_shared_rules_excerpt', '_workflow_cloud_excerpt', '_rule_kind_excerpt', '_is_project_lead_node', '_cloud_rules_lines',
    '_local_rules_lines', '_context_header', '_ctx_index_lines', '_mask_local_paths', 'need_context_block', '_rules_ref_shown', 'need_package_text',
    'write_need_file', 'need_file_text', 'need_entry_text', 'member_need_roots', 'need_root_ref', 'append_need_origin', 'tree_target',
    'close_need_root', 'close_need_text', 'set_need_goal', '_viewed_node', 'live_under']


INDEX_ROWS = 8                                        # 索引并成编号范围时每行放几条原话

REPORT_MIN_CHARS = 40                                 # 重做报告的摘录至少给这么多字，再少就只留指路的一行

PRIOR_CHARS = 600                                  # 重做带上的上一份报告最多这么多字

def _node_ok(f, t):
    return True if f is None else bool(f(t))

def _entry_ok(f, row, kind):
    if f is None: return True
    try: return bool(f(row, kind=kind))
    except TypeError: return bool(f(row))

def tree_text(root, pool=None, node_filter=None, entry_filter=None):
    """一棵树的纯文字视图：根一行，下面按父子缩进；状态只是展示，不改树的结构。node_filter 过滤不可见节点。"""
    if not root: return ""
    pool = tk.all_tasks() if pool is None else pool
    nodes = [x for x in tk.tree_nodes(root["id"], pool) if not x.get("superseded_by") and tk._node_ok(node_filter, x)]   # 被顶替的旧尝试不算当前节点：折叠进顶替它的那一行
    if not tk._node_ok(node_filter, root): return ""
    kids = {}
    for x in nodes:
        if x["id"] != root["id"]: kids.setdefault((x.get("tree") or {}).get("parent"), []).append(x)
    out = []
    def one(x, indent):
        st = tk.LABEL.get(x.get("status"), x.get("status") or "")
        out.append("  " * indent + f"{tk.ref(x)} {st} · {tk.node_title(x)}")
        for y in tk.attempts_of(x, pool):   # 旧尝试一行一个：编号加结论，原话、追加、报告都还在它的记录里
            if not tk._node_ok(node_filter, y): continue
            out.append("  " * indent + tk.tr("tree.view.prior_attempt", ref=tk.ref(y), text=tk._prior_of(y).get("head") or tk.tr("tree.view.no_report")))
        for y in sorted(kids.get(x["id"], []), key=lambda z: (z.get("created") or 0, z.get("id") or 0)): one(y, indent + 1)
    one(root, 0)
    return "\n".join(out)

def attempts_of(x, pool=None):
    """顶替了节点 x 的旧尝试（redo_of 链），最近的在前。被顶替的节点不列成当前节点，只在这里折叠成行。"""
    pool = tk.all_tasks() if pool is None else pool
    out, cur, seen = [], x.get("redo_of"), set()
    while cur and cur not in seen:
        old = next((y for y in pool if y.get("id") == cur), None)
        if not old: return out
        out.append(old); seen.add(cur); cur = old.get("redo_of")
    return out

def _add_mark(x):
    """adds、原话一条的标记文字：作废、转走的、移进来的；几样都有（移过来又作废的）就都写，去向和来路都看得到。"""
    out = []
    if x.get("void"): out.append(tk.tr("tree.adds.void") + (T('（{0}）', (x.get('void') or {}).get('why')) if (x.get("void") or {}).get("why") else ""))
    if x.get("moved_to"): out.append(tk.tr("tree.adds.moved_to", ref=x["moved_to"]))
    if x.get("moved_from"): out.append(tk.tr("tree.adds.moved_from", ref=x["moved_from"]))
    return tk.tr("misc.join").join(out)

def _marked(x):
    m = tk._add_mark(x)
    return f"{x.get('text') or ''}" + (T('（') + m + T('）') if m else "")

def need_adds(t):
    return list(t.get("adds") or []) if isinstance(t, dict) else []

def _chain_path(node, pool):
    """从根到这个节点的路径（不含根）。"""
    out, cur, seen = [], node, set()
    while cur and not tk.is_need_root(cur) and cur["id"] not in seen:
        seen.add(cur["id"]); out.append(cur)
        pid = (cur.get("tree") or {}).get("parent")
        cur = next((x for x in pool if x.get("id") == pid), None)
    return out[::-1]

def need_view(root, pool=None, node=None, node_filter=None, entry_filter=None):
    """需求根的完整查看：目标、树现在的节点、主人原话、补充和当时的项目规矩清单。缺原话就明说缺。
    node：看的是根下某个工作节点时，沿途（根到它）每个祖先和它自己的 adds 都列出来，各带去向和来路；不看节点时取最近的一个当前工作节点。
    只读 need.origin 和 adds：恢复类、材料类的收件箱条目不在这里，授权材料不随全貌扩散。node_filter/entry_filter 过滤不可见内容。"""
    if not root: return ""
    pool = tk.all_tasks() if pool is None else pool
    need = root.get("need") or tk.empty_need(True)
    lines = [tk.tr("tree.view.need", title=tk.node_title(root)), tk.tr("tree.view.goal", title=tk.node_title(root))]
    lines.append(tk.tr("tree.view.current", lines="\n" + tk.tree_text(root, pool, node_filter=node_filter)))
    lines.append(tk.tr("tree.view.rules", n=len(need.get("rules") or [])))
    lines.append(tk.tr("tree.view.origin"))
    origin = [x for x in (need.get("origin") or []) if tk._entry_ok(entry_filter, x, "origin")]
    if origin:
        lines += [f"{x.get('n') or (i + 1)}. {tk._marked(x)}" for i, x in enumerate(origin)]
    else:
        lines.append(tk.tr("tree.need.missing"))
        if root.get("tree_legacy"): lines.append(tk.tr("tree.need.selfroot"))
    if node is None: node = next((x for x in reversed(tk.tree_nodes(root["id"], pool)) if not x.get("superseded_by") and not tk.is_need_root(x) and tk._node_ok(node_filter, x)), None)
    path = tk._chain_path(node, pool) if node else []
    if not tk.is_need_root(root) and not any(a["id"] == root["id"] for a in path): path.append(root)   # 升级前的自根工作节点：它自己的追加也列
    rows = [(a, x) for a in path if tk._node_ok(node_filter, a) for x in tk.need_adds(a) if tk._chain_row(x) and tk._entry_ok(entry_filter, x, "adds")]   # 恢复、材料两类不进全貌（双写时就不进 adds；这里再拦一道）
    if rows:
        lines.append(tk.tr("tree.view.adds"))
        lines += [f"{tk.ref(a)} i{x.get('n')} {tk._marked(x)}" for a, x in rows[-40:]]
    return "\n".join(lines)

def _fmt_entry_time(ts):
    return tk.tz.strftime("%m-%d %H:%M", tk.CFG, ts) if ts else ""

def _cut_chars(text, n):
    """按字符数截一段，返回 (文字, 有没有截）。截断记号不算原文。"""
    text = str(text or "")
    if len(text) <= n: return text, False
    return text[:max(0, n)] + "……", True

def _chain_row(row):
    cls = str(row.get("cls") or "")
    return cls in tk.CHAIN_CLS or (not cls and bool(row.get("owner")))

def need_chain(t, pool=None):
    """这个节点的需求链：根上的主人原话，加上从根到它路径上各节点的 adds。只读结构，不读 inbox.jsonl。"""
    pool = tk.all_tasks() if pool is None else pool
    root = tk.root_task(t, pool) or t
    path = tk._chain_path(t, pool) if t else []
    adds = []
    for node in path:
        for row in tk.need_adds(node):
            if tk._chain_row(row): adds.append((node, row))
    origin = list(((root or {}).get("need") or {}).get("origin") or [])
    return {"root": root, "origin": origin, "adds": adds, "path": path}

def _owner_line(row, text=None):
    """主人原话一条的展示行。text 是截过的正文时由调用方给，标记（作废、转走）照旧挂在末尾。"""
    body = tk._marked(row) if text is None else str(text) + (T('（') + tk._add_mark(row) + T('）') if tk._add_mark(row) else "")
    return tk.tr("tree.entry.owner_line", n=row.get("n") or 0, time=tk._fmt_entry_time(row.get("ts")), text=body)

def _add_line(node, row, text=None):
    body = tk._marked(row) if text is None else str(text) + (T('（') + tk._add_mark(row) + T('）') if tk._add_mark(row) else "")
    return tk.tr("tree.entry.add_line", ref=tk.ref(node), n=row.get("n") or 0, who=row.get("who") or "", time=tk._fmt_entry_time(row.get("ts")), text=body)

def _context_relevant(t, root, chain):
    """刚建的服务合成自根任务（评审、定时、触发器）没有需求链，不拼这一块；升级前的自根任务、需求根下的节点都有。"""
    if not root: return False
    return bool(tk.is_need_root(root) or root.get("tree_legacy") or t.get("redo_of") or t.get("id") != root.get("id") or chain.get("origin") or chain.get("adds"))

def _read_json_rows(path):
    """读一份 JSON 清单。读不成不静默：回 (空清单, 异常的名字)，由调用处记进决策日志。"""
    try: rows, why = json.loads(tk.fsio.read(path).decode("utf-8")), ""
    except (OSError, ValueError) as e: rows, why = [], type(e).__name__
    return (rows if isinstance(rows, list) else []), why

def _rules_snap_rows(root):
    """根目录的规矩快照。升级前建的根没有这份文件（那时没有快照），按空清单算；读不成回空清单并记决策日志。"""
    if not root: return []
    path = os.path.join(tk.tdir(root["id"]), "rules-snap.json")
    if not os.path.isfile(path): return []
    rows, why = tk._read_json_rows(path)
    if why: tk.decide("rules_snapshot_unreadable", root=tk.ref(root), why=why)
    return rows

def _rules_by_kind(rows):
    out = {}
    for row in rows or []:
        if isinstance(row, dict) and row.get("kind"): out[row["kind"]] = row
    return out

def rules_update_info(t, root=None):
    """开工时的三样项目规矩和根上的快照逐样对哈希。返回更新了的 [{kind, ref, hash, old_hash, text}]。
    升级前的根 need.rules 是空清单：按约定不提示更新、不写 rules-new.md（那时没有提出时的快照）。"""
    root = root or tk.root_task(t)
    if not root or not tk.is_need_root(root): return []
    listed = (root.get("need") or {}).get("rules") or []
    if not listed: return []
    snap = tk._rules_by_kind(tk._rules_snap_rows(root))
    cur = tk.current_rules(t.get("project") or root.get("project") or "")
    out = []
    for row in cur:
        old = snap.get(row.get("kind"))
        if old and old.get("hash") == row.get("hash"): continue
        out.append(dict(row, old_hash=(old or {}).get("hash") or ""))
    return out

def write_rules_new(t, updates):
    """有更新过的规矩时，把新版全文写进本任务目录；返回文件路径，没更新是空串。全文只经 fsio 写。"""
    if not updates: return ""
    body = "\n\n".join("## " + tk.tr("tree.rules.kind." + x["kind"]) + "\n" + (x.get("text") or "") for x in updates) + "\n"
    path = os.path.join(tk.tdir(t["id"]), "rules-new.md")
    tk.fsio.write(path, body)
    return path

def _rule_cap(kind, cfg):
    return int(cfg.get({"prompt": "rules_prompt_chars", "rules": "rules_shared_chars", "workflow": "rules_flow_chars"}.get(kind, "rules_shared_chars")) or 0)

def _flat_block_text(text):
    """提示块里的节选排成连续行：空行去掉，正文逐行照旧。全文在 need.txt 和 rules-snap.json，块里只是有界节选。"""
    return re.sub(r"\n[ \t]*\n+", "\n", str(text or "").strip())

def _rule_excerpt(text, cap):
    text = tk._flat_block_text(text)
    if len(text) <= cap: return text
    return text[:cap] + "\n" + tk.tr("tree.rules.truncated", n=len(text), m=cap)

def _shared_rules_excerpt(text, cap):
    """守则共享节的节选：cap 按正文算。第一节先给全，后面的每节最多 100 字；标题照旧列出来，截了的写明总字数。"""
    parts = [x for x in re.split(r"(?m)^(?=## )", str(text or "").strip()) if x.strip()]
    if len(parts) <= 1: return tk._rule_excerpt(text, cap)
    out, left = [], max(0, cap)
    for i, part in enumerate(parts):
        lines = part.strip().splitlines()
        head, body = lines[0], tk._flat_block_text("\n".join(lines[1:]))
        take = max(0, min(len(body), left if i == 0 else min(100, left)))
        if i and take <= 0: break
        piece = body[:take]
        if take < len(body): piece += ("\n" if piece else "") + tk.tr("tree.rules.truncated", n=len(body), m=take)
        out.append(head + ("\n" + piece if piece else ""))
        left -= take
        if left <= 0: break
    return "\n".join(out)

def _workflow_cloud_excerpt(text, cap):
    """云端的工作流节选：栏名已经写明是工作流，文档题头和版本行不重复进节选；节选中不带成员或主人的名字，名字出现前就截住（全文在快照里）。"""
    lines = tk._flat_block_text(text).splitlines()
    while lines and (lines[0].startswith("#") or lines[0].startswith(">")): lines.pop(0)
    body = "\n".join(lines).strip()
    try: names = tk.members.names(tk._me()) + [tk.OWNER_NAME]
    except Exception: names = [tk.OWNER_NAME]
    hit = min((body.find(x) for x in names if len(str(x or "")) >= 2 and body.find(x) >= 0), default=-1)
    return tk._rule_excerpt(body, min(cap, hit) if hit >= 0 else cap)

def _rule_kind_excerpt(kind, text, cap):
    if kind == "rules": return tk._shared_rules_excerpt(text, cap)
    if kind == "workflow": return tk._workflow_cloud_excerpt(text, cap)
    return tk._rule_excerpt(text, cap)

def _is_project_lead_node(t):
    proj = t.get("project") or ""
    lead = tk.members.lead_of(tk._me(), proj, t.get("repo") or "") if proj else None
    return bool(lead and lead.get("name") == t.get("member") and not t.get("plan") and t.get("chat") and int((t.get("tree") or {}).get("depth") or 0) <= 1)

def _cloud_rules_lines(t, root, cfg):
    """云端包里的项目规矩节选。取建根时的快照；后来改了的那一样，提出时和现在各占这项预算的一半。"""
    if not root or not tk.is_need_root(root): return []
    project = t.get("project") or root.get("project") or ""
    snap = tk._rules_by_kind(tk._rules_snap_rows(root))
    cur = tk._rules_by_kind(tk.current_rules(project))
    lines, total = [], 0
    for kind in ("prompt", "rules", "workflow"):
        old, new = snap.get(kind), cur.get(kind)
        if not old and not new: continue
        cap = min(tk._rule_cap(kind, cfg), max(0, int(cfg.get("cloud_rules_chars") or 0) - total))
        if cap <= 0: break
        label = tk.tr("tree.rules.kind." + kind)
        if kind == "workflow" and not tk._is_project_lead_node(t):
            line = "## " + label + "\n" + tk.tr("tree.rules.workflow_outer")
            lines.append(line); total += len(line); continue
        updated = bool(old and new and old.get("hash") != new.get("hash"))
        if updated:
            half = max(1, cap // 2)
            old_part, new_part = tk._rule_kind_excerpt(kind, old.get("text") or "", half), tk._rule_kind_excerpt(kind, new.get("text") or "", cap - half)
            body = tk.tr("tree.rules.snapshot_part") + "\n" + old_part + "\n" + tk.tr("tree.rules.current_part") + "\n" + new_part
        else:
            body = tk._rule_kind_excerpt(kind, (old or new or {}).get("text") or "", cap)
        line = "## " + label + "\n" + body
        lines.append(line); total += len(line)
    return lines

def _local_rules_lines(root, t=None):
    """本地提示头里的项目规矩：只列清单和读取命令，正文照旧在系统提示里。主负责人自己的节点已经内联工作流，不再给一行命令。"""
    rows = (root.get("need") or {}).get("rules") or [] if root else []
    out = []
    for row in rows[:5]:
        kind = row.get("kind")
        if kind == "prompt": out.append(tk.tr("tree.ctx.rule_prompt"))
        elif kind == "rules": out.append(tk.tr("tree.ctx.rule_rules"))
        elif kind == "workflow" and not (t and tk._is_project_lead_node(t)): out.append(tk.tr("tree.ctx.rule_workflow", name=tk.i18n.doc_topic(row.get("ref") or "", tk.LANG)))   # 内置工作流的名字按实例语言写（英文实例：tasks.py docs release lead）
    return out

def _context_header(t, root):
    parent = tk.load((t.get("tree") or {}).get("parent")) if (t.get("tree") or {}).get("parent") else None
    if parent:
        return tk.tr("tree.ctx.belongs", root=tk.ref(root), title=tk.node_title(root), depth=int((t.get("tree") or {}).get("depth") or 0) + 1,
                  parent=tk.ref(parent), parent_title=tk.node_title(parent))
    return tk.tr("tree.ctx.self", root=tk.ref(root), title=tk.node_title(root))

def _ctx_index_lines(rows, per=1):
    """索引行。per=1 每条一行（oN 时间 谁 头 40 字）；per>1 连续 per 条并成一行（oA–oB 索引：头；头…）。每条原话只出现在一行里。"""
    out = []
    for i in range(0, len(rows), per):
        grp = rows[i:i + per]
        heads = [tk._cut_chars(x.get("text") or "", 40)[0] for x in grp]
        if per == 1: out.append(tk.tr("tree.entry.index_line", n=grp[0].get("n") or 0, time=tk._fmt_entry_time(grp[0].get("ts")), head=heads[0]))
        elif len(grp) == 1: out.append(tk.tr("tree.entry.index_one", n=grp[0].get("n") or 0, head=heads[0]))
        else: out.append(tk.tr("tree.entry.index_range", a=grp[0].get("n") or 0, b=grp[-1].get("n") or 0, heads=T('；').join(heads)))
    return out

def _mask_local_paths(text, *local):
    """云端内联的各段里，本机的绝对路径换成“<本机路径>”（主幕僚裁定，MR4 审查后 1）：家目录（~、$HOME、/home、/Users、/root）、实例目录、
    这件活的仓库和工作树，加上常见的本机目录（/tmp、/var、/opt…）。工作树里的相对路径不动；接口路径（/api/…）不是本机文件，也不动。"""
    roots = {os.path.abspath(str(x)) for x in (os.path.expanduser("~"), tk.ROOT, *local) if x and str(x).strip("/") and os.path.isabs(str(x))}
    pat = "|".join([r"(?<![A-Za-z0-9_./-])" + re.escape(x) + r"(?:/[\w.\-]+)*(?![A-Za-z0-9_.\-])" for x in sorted(roots, key=len, reverse=True) if len(x) > 1]
                   + [r"(?<![A-Za-z0-9_./-])(?:~|\$HOME)(?:/[\w.\-]+)+", r"(?<![A-Za-z0-9_./-])/(?:home|Users|root|tmp|var|opt|srv|mnt|media|data)(?:/[\w.\-]+)+"])
    word = tk.tr("tree.ctx.local_path")
    return re.compile(pat).sub(lambda m: word + "." * (len(m.group(0)) - len(m.group(0).rstrip("."))), str(text or ""))

def need_context_block(t, cloud=False):
    """第一条提示或云端提示里的 [来龙去脉] 块。本地按 head_chars，云端原话部分按 cloud_chars；云端规矩节选另有 cloud_rules_chars，不互相挤占。
    预算怎么分（主幕僚裁定，MR4 审查后 2）：主人首条原话优先全文，装不下才按上限截并写明全文见 need.txt；其次重做报告（report_chars）；
    再其次沿途的追加（最多占余下的一半）和其余原话。其余原话从最近的往前每条 item_chars 字装到七成，再远的列索引到九成；索引装不下就并成编号范围，
    还装不下把较旧的全文退成索引（保第一条和最近一条）、再从最远的索引行丢起，每退一步都重算，至少留一行“还有 N 条，见 need.txt”。
    块的次序：原话、缺原话说明、沿途追加，然后云端是重做报告、规矩节选，本地是规矩清单、重做报告（末行）。
    末行写共几条、全文几条、截断几条、只列索引几条，加起来是全部（只剩指路行“还有 N 条”的那些也算只列索引）；一条原话只出现一次。
    云端各段里的本机路径换成“<本机路径>”（裁定 1）。"""
    cfg = tk.tree_conf()
    budget = int(cfg.get("cloud_chars" if cloud else "head_chars") or 0)
    if budget <= 0: return ""   # 配成 0 就不带这一块（本地 head_chars、云端 cloud_chars 各自管）
    chain = tk.need_chain(t)
    root = chain["root"]
    if not tk._context_relevant(t, root, chain): return ""
    rows = sorted(chain["origin"], key=lambda x: x.get("n") or 0)
    pre = [tk._context_header(t, root)]
    if rows: pre.append(tk.tr("tree.ctx.owner_words", hint="" if cloud else tk.tr("tree.ctx.full_hint")))   # 一条原话都没有（升级前的根）就不摆这一节的空 header
    pre_text = "\n".join(pre) + "\n"
    lead, mid = [], []   # [(文字, 算不算进预算)]。lead：缺原话说明和任务书开头，排在追加前；mid：项目规矩、规矩更新，排在追加后
    if not rows and (root.get("tree_legacy") or (root.get("need") or {}).get("origin_missing")):
        brief = (root.get("brief") or t.get("brief") or "").strip()
        lead = [(tk.tr("tree.ctx.origin_missing"), True)]
        if brief: lead += [(tk.tr("tree.ctx.brief_head"), True), (tk._flat_block_text(brief[:1000]), True)]
    if not cloud and ((root.get("need") or {}).get("source") or []): lead.append((tk.tr("tree.ctx.source_hint"), True))   # 群里带出来的活：指一下原件包的“来由”一节（那一节全文只在 need.txt 里）
    if cloud:
        rlines = tk._cloud_rules_lines(t, root, cfg)
        if rlines: mid.append((tk.tr("tree.ctx.rules") + "\n" + "\n".join(rlines), False))   # 规矩节选独立预算，不挤原话的 4000
    else:
        rule_lines = tk._local_rules_lines(root, t)
        if rule_lines: mid = [(tk.tr("tree.ctx.rules"), True)] + [(x, True) for x in rule_lines]
    updates = tk.rules_update_info(t, root)
    if updates:
        tk.write_rules_new(t, updates)
        for row in updates:
            mid.append((tk.tr("tree.ctx.rules_updated", kind=tk.tr("tree.rules.kind." + row["kind"]), old=row.get("old_hash") or "-", new=row.get("hash") or "-"), True))
        if not cloud: mid.append((tk.tr("tree.ctx.rules_new_file"), True))
    fixed = len(pre_text) + sum(len(x) + 1 for x, c in lead + mid if c) + len(tk.tr("tree.ctx.summary", n=len(rows), full=0, cut=0, indexed=0) if rows else "") + 8   # 不参与分配的字数，末行多出来的位数留 8 字
    soft, hard = int(budget * 0.7), int(budget * 0.9)
    adds, prior = chain["adds"], t.get("prior") or {}
    rest_text = lambda n: tk.tr("tree.ctx.rest_cloud" if cloud else "tree.ctx.rest_need", n=n) if n > 0 else ""   # 索引降到底也要留的一行
    add_more = lambda n: tk.tr("tree.ctx.adds_more_cloud" if cloud else "tree.ctx.adds_more", n=n)
    missing = tk.tr("tree.ctx.redo_missing", ref=prior.get("ref") or "", hint="" if cloud else tk.tr("tree.ctx.full_hint")) if prior.get("text") else ""
    keep = sum(len(x) + 1 for x in (rest_text(len(rows) - 1), missing, tk.tr("tree.ctx.path_adds") + add_more(len(adds)) if adds else "") if x)   # 怎么挤都留下的指路行
    shown, idx, rest, add_out, report = [], [], 0, [], ""   # shown：[(原话, 行, full 还是截断)]；idx：[索引行]；rest：只剩指路行的条数
    def used():   # 算进预算的字数；云端的规矩节选不算
        return (fixed + sum(len(z[1]) + 1 for z in shown) + sum(len(x) + 1 for x in idx) + len(rest_text(rest)) + (1 if rest else 0)
                + sum(len(x) + 1 for x in add_out) + (len(report) + 1 if report else 0))
    if rows:
        first = rows[0]
        line, cap = tk._owner_line(first), max(0, hard - fixed - keep)
        if len(line) <= cap: shown.append((first, line, "full"))
        else:   # 单条装不下：按上限截，写明全文在哪（约定 2.7 怎么装 1、裁定 2）
            mark = (lambda _k: tk.tr("tree.ctx.first_cut")) if not cloud else (lambda k: "……（" + tk.tr("tree.rules.truncated", n=len(first.get("text") or ""), m=k) + "）")
            k = max(0, cap - len(tk._owner_line(first, "")) - len(mark(0)))
            while k > 0 and len(tk._owner_line(first, str(first.get("text") or "")[:k] + mark(k))) > cap: k -= 1
            shown.append((first, tk._owner_line(first, str(first.get("text") or "")[:k] + mark(k)), "cut"))
    if prior.get("text"):   # 其次重做报告：结论行加开头，截断记号后面那句“全文在哪”不丢
        ref = prior.get("ref") or ""
        room = hard - used() - (keep - len(missing))   # 给其余指路行留的位置
        cap = min(int(cfg.get("report_chars") or 600), room - len(tk.tr("tree.ctx.redo_cloud" if cloud else "tree.ctx.redo", ref=ref, text="")) - 2)
        if cap < tk.REPORT_MIN_CHARS: report = missing   # 摘录放不下几行了：只留指路的一行
        else:
            excerpt, _c = tk._cut_chars(prior.get("text") or "", cap)
            report = tk.tr("tree.ctx.redo_cloud" if cloud else "tree.ctx.redo", ref=ref, text=tk._flat_block_text(excerpt))
    if adds:   # 再其次沿途的追加：最多占余下的一半，另一半留给其余原话
        share, kept = max(0, hard - used() - len(rest_text(len(rows) - 1))) // 2, 0
        for node, row in reversed(adds[-int(cfg.get("path_items") or 10):]):   # 从最近的往前留
            line = tk._add_line(node, row, tk._cut_chars(row.get("text") or "", 60)[0])
            if kept + len(line) + 1 > share: break
            add_out.insert(0, line); kept += len(line) + 1
        add_out.insert(0, tk.tr("tree.ctx.path_adds"))
        if len(add_out) - 1 < len(adds): add_out.append(add_more(len(adds) - len(add_out) + 1))
    item_chars = int(cfg.get("item_chars") or 200)
    held = []
    for row in sorted(rows[1:], key=lambda x: x.get("n") or 0, reverse=True):   # 其余原话：从最近的往前装，每条 item_chars 字，装到七成
        text, truncated = tk._cut_chars(row.get("text") or "", item_chars)
        if used() + len(tk._owner_line(row, text)) + 1 <= soft: shown.append((row, tk._owner_line(row, text), "cut" if truncated else "full"))
        else: held.append(row)
    if held and held[0] is rows[-1]:   # 最近的至少接上一条：九成里装得下就接上，装不下就只在索引里出现一次
        text, truncated = tk._cut_chars(rows[-1].get("text") or "", item_chars)
        if used() + len(tk._owner_line(rows[-1], text)) + 1 <= hard:
            shown.append((rows[-1], tk._owner_line(rows[-1], text), "cut" if truncated else "full")); held.pop(0)
    shown.sort(key=lambda z: z[0].get("n") or 0); held.sort(key=lambda x: x.get("n") or 0)
    per_row = tk._ctx_index_lines(held)
    if used() + sum(len(x) + 1 for x in per_row) <= hard: idx = per_row   # 每条一行，装到九成
    else:
        while True:   # 装不下：并成编号范围；还超就把较旧的全文退成索引（保第一条和最近一条），每退一条重算
            idx = tk._ctx_index_lines(held, tk.INDEX_ROWS)
            if used() <= budget or len(shown) <= 2: break
            held.append(shown.pop(1)[0]); held.sort(key=lambda x: x.get("n") or 0)
        if used() > budget:   # 原话特别多，范围也装不下：从最远的索引行丢起，末尾留“还有 N 条，见 need.txt”
            lines, n = idx, len(held)
            last = n % tk.INDEX_ROWS or tk.INDEX_ROWS   # 并成范围后最后一行放几条（前面的行都是满的）
            covered = lambda k: 0 if k == 0 else (k - 1) * tk.INDEX_ROWS + last   # 留最近 k 行盖住多少条
            for k in range(len(lines), -1, -1):
                idx, rest = lines[len(lines) - k:], n - covered(k)
                if used() <= budget: break
            for j in range(tk.INDEX_ROWS - 1, 0, -1):   # 丢剩的那些再按装得下的条数补一行
                if rest - j < 0: continue
                old, idx, rest = (idx, rest), tk._ctx_index_lines(held[rest - j:rest], tk.INDEX_ROWS) + idx, rest - j
                if used() <= budget: break
                idx, rest = old
    summary = tk.tr("tree.ctx.summary", n=len(rows), full=sum(z[2] == "full" for z in shown), cut=sum(z[2] == "cut" for z in shown), indexed=len(held)) if rows else ""   # 只列索引含只剩指路行“还有 N 条”的那 rest 条：三项加起来是全部
    body = [z[1] for z in shown] + idx + ([rest_text(rest)] if rest else []) + ([summary] if summary else [])
    counted = pre_text + "".join(x + "\n" for x in body + [x for x, c in lead + mid if c] + add_out + ([report] if report else []))
    if len(counted) > budget: return counted[:max(0, budget - 1)] + "…\n"   # 算数部分硬截到预算内（罕见：固定行就超过预算的小配置）
    tail = [report] if report else []   # 重做报告算原话那一份预算：云端排在规矩节选之前（原话部分连成一段，规矩部分另成一段）；本地规矩只有几行清单，报告照旧垫底
    text = pre_text + "".join(x + "\n" for x in body + [x for x, _c in lead] + add_out + (tail + [x for x, _c in mid] if cloud else [x for x, _c in mid] + tail))
    return tk._mask_local_paths(text, t.get("repo"), t.get("worktree")) if cloud else text

def _rules_ref_shown(ref):
    """规矩快照里的节名按实例语言显示：英文实例把默认的中文守则节名换成守则里的英文节名；只换显示，快照里存的值和校验不动。"""
    if tk.LANG != "en": return str(ref or "")
    hard = tk.rules_size.RULES_HARD_PROTOCOL_ALIASES
    names = dict(zip(hard.get("hard_titles") or (), hard.get("hard_titles_en") or ()))
    return ",".join(names.get(x.strip(), x.strip()) for x in str(ref or "").split(","))

def need_package_text(t):
    """这个任务的原件包全文：need.origin 和路径上的 adds 逐条全文，加上一份报告和规矩快照。全文不截、不轮转；绝不读 inbox.jsonl。"""
    chain = tk.need_chain(t)
    root = chain["root"]
    lines = [tk.tr("tree.pkg.title", ref=tk.ref(t)), tk._context_header(t, root) if root else tk.ref(t)]
    rows = chain["origin"]
    lines.append(tk.tr("tree.pkg.owner_words"))
    if rows:
        lines += [tk._owner_line(x) for x in rows]
    elif root and ((root.get("need") or {}).get("origin_missing") or root.get("tree_legacy")):
        lines.append(tk.tr("tree.ctx.origin_missing"))
        brief = (root.get("brief") or t.get("brief") or "").strip()
        if brief: lines += [tk.tr("tree.ctx.brief_head"), brief]
    else: lines.append(tk.tr("tree.pkg.none"))
    source = ((root or {}).get("need") or {}).get("source") or []
    if source:   # 来由：转交那一轮服务给主控看过的消息原文（主人原话之外的那几条也在），原件、不转述
        lines.append(tk.tr("tree.pkg.source"))
        lines += [tk._source_line(x) for x in source]
    if chain["adds"]:
        lines.append(tk.tr("tree.pkg.path_adds"))
        lines += [tk._add_line(a, x) for a, x in chain["adds"]]
    snap = tk._rules_snap_rows(root)
    if snap:
        lines.append(tk.tr("tree.pkg.rules"))
        for row in snap:
            lines.append("## " + tk.tr("tree.rules.kind." + str(row.get("kind") or "rules")) + f" {tk._rules_ref_shown(row.get('ref'))} {row.get('hash') or ''}".rstrip())
            lines.append(row.get("text") or "")
    updates = tk.rules_update_info(t, root)
    if updates:
        tk.write_rules_new(t, updates)
        lines.append(tk.tr("tree.pkg.rules_new"))
        for row in updates:
            lines.append("## " + tk.tr("tree.rules.kind." + row["kind"]) + f" {row.get('hash') or ''}".rstrip())
            lines.append(row.get("text") or "")
    prior = t.get("prior") or {}
    if prior.get("text"):
        lines.append(tk.tr("tree.pkg.report", ref=prior.get("ref") or ""))
        lines.append(prior.get("text") or "")
    return "\n".join(lines) + "\n"

def write_need_file(t):
    """开工时把这个任务的原件包写进它自己的目录。生成失败不拦开工（原件包是视图，不是状态的存放处）。"""
    try:
        path = os.path.join(tk.tdir(t["id"]), "need.txt")
        tk.fsio.write(path, tk.need_package_text(t))
        return path
    except Exception as e:
        tk.decide("need_package_failed", task=tk.ref(t), why=type(e).__name__)
    return ""

def need_file_text(t):
    path = os.path.join(tk.tdir(t["id"]), "need.txt") if t else ""
    try: return tk.fsio.read(path).decode("utf-8")
    except (OSError, UnicodeDecodeError): return tk.need_package_text(t) if t else ""

def need_entry_text(root, node, entry, pool=None, by_id=None, entry_filter=None):
    """单条打印：oN 是根上的主人原话，iN 是点到那个节点 adds 里的追加。全文，不截。entry_filter 过滤不可见条目。"""
    m = re.fullmatch(r"([oi])(\d+)", str(entry or "").strip())
    if not m or not root: return ""
    kind, n = m.group(1), int(m.group(2))
    if kind == "o":
        row = next((x for x in ((root.get("need") or {}).get("origin") or []) if int(x.get("n") or 0) == n), None)
        if row and not tk._entry_ok(entry_filter, row, "origin"): row = None
        return tk._owner_line(row) + "\n" if row else ""
    node = node if node and not tk.is_need_root(node) else root
    row = next((x for x in tk.need_adds(node) if int(x.get("n") or 0) == n), None)
    if row and not tk._entry_ok(entry_filter, row, "adds"): row = None
    return tk._add_line(node, row) + "\n" if row else ""

def member_need_roots(member, pool=None):
    """一个成员名下的需求根：根下任何一个工作节点记了这个成员就算。主控 handoff 不写 --need 时用它列候选。pool 是可见任务池。"""
    ts = tk.all_tasks() if pool is None else pool
    out = []
    for r in ts:
        if tk.is_need_root(r) and any((x.get("tree") or {}).get("root") == r["id"] and x.get("member") == member for x in ts): out.append(r)
    return sorted(out, key=lambda x: -(x.get("updated") or x.get("created") or 0))

def need_root_ref(v, repo="", pool=None, by_id=None):
    """按短名#R 找一棵开着的本仓库需求根；返回 (根, 拒绝原因)。只在 pool（缺省全量）里解析。"""
    pool = tk.all_tasks() if pool is None else pool
    t, cands = tk.resolve(v, pool)
    if not t or not tk.is_need_root(t): return None, tk.tr("tree.need.ref_bad") if not t else tk.tr("tree.need.not_root", ref=tk.ref(t))
    if repo and os.path.realpath(tk.X(t.get("repo") or "")) != os.path.realpath(tk.X(repo)): return None, tk.tr("tree.need.repo_mismatch")
    if t.get("status") == "closed": return None, tk.tr("tree.need.closed")
    return t, ""

def append_need_origin(root, text, src=None, idem="", initiator=None):
    """给需求根追加一条主人原话。幂等：同一个 idem 已经记过就不再记。"""
    if not root or not text: return None
    need = dict(root.get("need") or tk.empty_need(True))
    rows = list(need.get("origin") or [])
    if idem and any(x.get("idem") == idem for x in rows): return root
    rows.append(dict(tk.need_origin(text, src, idem, initiator=initiator), n=len(rows) + 1))
    need.update(origin=rows, origin_missing=False)
    return tk.update(root["id"], need=need)

def tree_target(ref_text="", task=None, pool=None, by_id=None):
    """tree/need 命令找根：给了编号按编号；在任务里没给编号，就取这个任务所在的根。只在 pool（缺省全量）内解析。返回 (根, 错误)。"""
    pool = tk.all_tasks() if pool is None else pool
    if ref_text:
        t, cands = tk.resolve(ref_text, pool)
        if not t: return None, tk.tr("tree.need.ref_bad")
        return tk.root_task(t, pool, by_id) if not tk.is_need_root(t) else t, ""
    if task:
        r = tk.root_task(task, pool, by_id)
        if r: return r, ""
    return None, tk.Usage(tk.tr("tree.usage.tree"))

def close_need_root(root):
    """人显式关一棵需求根；服务不自动关。closed 只经 update 写。返回根的副本上带 closed_nodes（这次取消的活节点编号，不落盘）。"""
    if not tk.is_need_root(root): return None, tk.tr("tree.close.not_root", ref=tk.ref(root))
    if root.get("status") == "closed": return None, tk.tr("tree.close.already", ref=tk.ref(root))
    cancelled = []
    for x in tk.all_tasks():
        if x.get("id") != root["id"] and (x.get("tree") or {}).get("root") == root["id"] and x.get("status") in tk.ACTIVE + ("pending",):
            tk.update(x["id"], status="cancelled"); cancelled.append(tk.ref(x))
    need = dict(root.get("need") or tk.empty_need(True)); need["closed"] = time.time()
    t = dict(tk.update(root["id"], status="closed", need=need)); t["closed_nodes"] = cancelled
    return t, ""

def close_need_text(t):
    return tk.tr("tree.close.done_with", ref=tk.ref(t), nodes=T('、').join(t.get("closed_nodes") or [])) if t.get("closed_nodes") else tk.tr("tree.close.done", ref=tk.ref(t))

def set_need_goal(root, title):
    """给没写目标的需求根补一句话目标。照旧过 check_title；失败不改旧标题。"""
    first = ((root.get("need") or {}).get("origin") or [{}])[0].get("text", "")
    bad = "tree.title.short" if len(tk.title_text(title)) < tk.TITLE_LEN_MIN else tk.check_title(title, first)
    if bad: return None, tk.title_error(bad)
    return tk.update(root["id"], title=tk.title_text(title), title_source="goal", untitled=False), ""

def _viewed_node(s, task, root, pool=None, by_id=None):
    """need 命令点到的那条任务：是根下的工作节点就返回它（根自己、别的树的、没点编号都算没点。）。"""
    pool = tk.all_tasks() if pool is None else pool
    t = tk.resolve(s, pool)[0] if s else task
    return t if t and not tk.is_need_root(t) and t["id"] != root["id"] and (t.get("tree") or {}).get("root") == root["id"] else None

def live_under(t):
    """t 的子树里（不含自己）还活着的节点：排队、在跑、等答复、等批的。重做前要它们都收掉；取消时它们一起取消。"""
    kids, out, todo, seen = {}, [], [t["id"]], {t["id"]}
    for x in tk.all_tasks(): kids.setdefault((x.get("tree") or {}).get("parent"), []).append(x)
    while todo:
        for y in kids.get(todo.pop(), []):
            if y["id"] in seen: continue
            seen.add(y["id"]); todo.append(y["id"])
            if y.get("status") in tk.ACTIVE + ("pending",): out.append(y)
    return out
