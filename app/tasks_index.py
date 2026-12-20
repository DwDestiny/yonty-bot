"""任务索引、查询、编号解析与过滤。

Input:  任务目录、内存索引和查询条件
Output: 任务索引、轮视图、编号解析和查询函数
Pos:    tasks.py 的任务索引部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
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

__all__ = ['_dirty_path', '_task_file_key', '_mark_dirty', '_TaskIndex', '_task_index', '_index_put', '_Round', 'snapshot', '_no_round', 'carry',
    '_snap_put', 'in_round', 'round_tasks', 'indexed_tasks', 'live_tasks', 'member_pool', 'plan_pool', 'ids_pool', 'project_pool', 'all_tasks',
    'ALIASES', 'LIVE_S', 'REF_RE', 'short_name', '_real', 'project_of', 'next_num', 'ref', 'tref', 'parse_ref', 'resolve_index', 'resolve',
    'report_subject']


def _dirty_path():
    """跨进程任务改动清单：tasks.update 每写一份任务记录就追加一个任务号。服务一轮只 stat/读这一份，不逐件 stat。"""
    return os.path.join(tk.STORE, ".dirty")

def _task_file_key(tid):
    try: return os.stat(os.path.join(tk.tdir(tid), "task.json")).st_mtime_ns
    except OSError: return 0

def _mark_dirty(tid):
    """追加“哪件任务改到了哪个版本”。版本号用 task.json 的 mtime：本进程 update 已经并进索引的，服务下轮对账时不再重复 load。"""
    tk.fsio.append(tk._dirty_path(), f"{int(tid)} {tk._task_file_key(tid)}\n")

class _TaskIndex:
    """本进程的任务索引：启动（第一次用）建一次，之后 update 当场更新；外部 tasks.py 命令行的改动经 .dirty 清单在下轮并入。
    rows 是索引私有的 canonical 记录，永远只给拷贝；live 是未结束任务号，watching 是终态但回报还没交完、必须留在巡检里的任务号，
    gens 是每件任务最后变化的代次，byplan/byproject/bymember 是给热点判断取子集用。"""

    def __init__(self):
        self.store, self.rows, self.unreadable, self.live, self.gens = tk.STORE, {}, [], set(), {}
        self.watching = set()
        self.byplan, self.byproject, self.bymember, self.file_keys = {}, {}, {}, {}
        self.byprojnum, self.bynum = {}, {}   # resolve 用的编号索引：不按任务总数逐个扫
        self.mempeaks = {}   # (仓库, 角色, 方案小任务) -> 前两个 (峰值, 任务号)；查的时候能排除任务自己
        self.generation, self.cursors, self.changes, self.built = 0, {}, [], False   # changes 是 (代次, 任务号) 只追加的账：查“上一轮以来变过谁”用二分，不逐件扫 gens
        self.store_key, self.dirty_key, self.dirty_off = None, None, 0

    def _unindex(self, t):
        tid = t.get("id")
        for root, key in ((self.byplan, (t.get("project") or "", t.get("plan") or "")), (self.byproject, t.get("project") or ""), (self.bymember, t.get("member") or "")):
            xs = root.get(key)
            if xs: xs.discard(tid)
        for n in {t.get("num"), t.get("legacy")} - {None}:
            xs = self.bynum.get(int(n))
            if xs and tid in xs: xs.remove(tid)
        if t.get("num") is not None:
            xs = self.byprojnum.get((t.get("project") or "", int(t["num"])))
            if xs and tid in xs: xs.remove(tid)

    @staticmethod
    def _mem_key(t):
        small = bool(t.get("plan")) and not t.get("closing") and not t.get("lead")
        return (t.get("repo") or "", t.get("role") or "", small)

    def _index_parts(self, t):
        tid = t["id"]
        if t.get("plan"): self.byplan.setdefault((t.get("project") or "", t["plan"]), set()).add(tid)
        self.byproject.setdefault(t.get("project") or "", set()).add(tid)
        if t.get("member"): self.bymember.setdefault(t["member"], set()).add(tid)
        for n in {t.get("num"), t.get("legacy")} - {None}:
            xs = self.bynum.setdefault(int(n), [])
            if tid not in xs: xs.append(tid)
        if t.get("num") is not None:
            xs = self.byprojnum.setdefault((t.get("project") or "", int(t["num"])), [])
            if tid not in xs: xs.append(tid)
        if t.get("mem_peak"):
            key, pair = self._mem_key(t), (t.get("mem_peak") or 0, tid)
            rows = [x for x in self.mempeaks.get(key, []) if x[1] != tid] + [pair]
            self.mempeaks[key] = sorted(rows, reverse=True)[:2]

    def put(self, t, mark=True, file_key=None):
        if not isinstance(t, dict) or "id" not in t: return
        tid = int(t["id"])
        if file_key: self.file_keys[tid] = file_key
        old = self.rows.get(tid)
        if old: self._unindex(old)
        self.rows[tid] = dict(t)
        self._index_parts(self.rows[tid])
        if self.rows[tid].get("status") in tk.ENDED:
            self.live.discard(tid)
            if self.rows[tid].get("relay_wait"): self.watching.add(tid)   # 回报交给后台或等额度：终态也留在巡检里，交完才出去
            else: self.watching.discard(tid)
        else:
            self.live.add(tid); self.watching.discard(tid)
        if tid in self.unreadable: self.unreadable.remove(tid)
        if mark:
            self.generation += 1
            self.gens[tid] = self.generation
            self.changes.append((self.generation, tid))

    def remove(self, tid, mark=True):
        old = self.rows.pop(tid, None)
        if old: self._unindex(old)
        self.live.discard(tid); self.watching.discard(tid)
        self.gens.pop(tid, None)
        if tid not in self.unreadable and mark:
            self.generation += 1
            self.changes.append((self.generation, tid))

    def build(self):
        self.rows.clear(); self.unreadable.clear(); self.live.clear(); self.watching.clear(); self.gens.clear()
        self.byplan.clear(); self.byproject.clear(); self.bymember.clear(); self.byprojnum.clear(); self.bynum.clear(); self.mempeaks.clear()
        if os.path.isdir(tk.STORE):
            for d in sorted((d for d in os.listdir(tk.STORE) if d.isdigit()), key=int):
                t = tk.load(int(d))
                if isinstance(t, dict): self.put(t, mark=False)
                else: self.unreadable.append(int(d))
            try: self.store_key = os.stat(tk.STORE).st_mtime_ns
            except OSError: self.store_key = None
        self.generation = 1
        for tid in self.rows: self.gens[tid] = 1
        self.changes = [(1, tid) for tid in sorted(self.rows)]   # 第一条循环的第一轮把已有终态同步一次；之后靠游标 prune 掉
        try:
            st = os.stat(tk._dirty_path())
            self.dirty_key, self.dirty_off = (st.st_ino, st.st_mtime_ns, st.st_size), st.st_size   # 建索引已经看到盘上现状：旧账不再重放
        except OSError: self.dirty_key, self.dirty_off = None, 0
        self.built = True

    def refresh(self):
        """把外部改动并进来。未结束任务每轮 load 对账（没变只是一次 stat，升级前旧代码进程收尾不写 .dirty 也能看到）；终态任务的改动只看 STORE 目录本身（建/删任务目录）和 .dirty 这份清单。"""
        with tk._IDX_LOCK:
            if not self.built: self.build(); return
            for tid in sorted(self.live | self.watching):   # 升级前还在跑、内存里是旧代码的任务进程收尾不写 .dirty：未结束和回报未交完的每件每轮对账；load 没变只是一次 stat
                cur = tk.load(tid)
                if isinstance(cur, dict) and cur != self.rows.get(tid): self.put(cur, file_key=tk._task_file_key(tid))
            try: key = os.stat(tk.STORE).st_mtime_ns
            except OSError: key = None
            if key != self.store_key:
                names = {int(d) for d in os.listdir(tk.STORE) if d.isdigit()} if os.path.isdir(tk.STORE) else set()
                for tid in sorted(names - set(self.rows) - set(self.unreadable)):
                    t = tk.load(tid)
                    if isinstance(t, dict): self.put(t)
                    elif tid not in self.unreadable: self.unreadable.append(tid)
                for tid in sorted(set(self.rows) - names): self.remove(tid)
                self.store_key = key
            try: st = os.stat(tk._dirty_path())
            except OSError:
                self.dirty_key, self.dirty_off = None, 0
                return
            key = (st.st_ino, st.st_mtime_ns, st.st_size)
            if key == self.dirty_key: return
            off = self.dirty_off if self.dirty_key and self.dirty_key[0] == st.st_ino and self.dirty_off <= st.st_size else 0
            try:
                with open(tk._dirty_path(), "rb") as f:
                    f.seek(off); data = f.read()
                self.dirty_off = off + len(data)
            except OSError: data = b""
            self.dirty_key = key
            for line in data.splitlines():
                try:
                    part = line.split()
                    tid, key = int(part[0]), int(part[1]) if len(part) > 1 else 0
                except (ValueError, IndexError): continue
                if key and self.file_keys.get(tid) == key: continue   # 本进程 update 已经把这一版并进索引：dirty 只是给别的进程看的账
                t = tk.load(tid)
                if isinstance(t, dict): self.put(t, file_key=key or tk._task_file_key(tid))
                elif os.path.lexists(os.path.join(tk.tdir(tid), "task.json")):
                    if tid not in self.unreadable: self.unreadable.append(tid)
                    self.rows.pop(tid, None); self.live.discard(tid); self.watching.discard(tid)
                    self.generation += 1; self.gens[tid] = self.generation
                else: self.remove(tid)

def _task_index():
    if tk._IDX is None or tk._IDX.store != tk.STORE: tk._IDX = tk._TaskIndex()
    return tk._IDX

def _index_put(tid, t):
    idx = tk._task_index()
    with tk._IDX_LOCK:
        if idx.built: idx.put(t, file_key=tk._task_file_key(tid))

class _Round:
    """一轮的任务视图：开头从内存索引取未结束任务和上一轮以来看见变过的任务。all_tasks 仍能给逻辑上的全部任务（调用方真要看历史时才付这份拷贝），
    热点循环用 watched()，不随早已结束的活数量增长。rows 只放这一轮开始以后本进程新写/新加进来的覆盖记录。
    任务事件只有 task_tick 处理；投递等辅助节拍直接调用时用各自的游标，不能替它把变化吃掉。"""
    __slots__ = ("store", "rows", "unreadable", "order", "on", "index", "watch", "first", "changed")

    def __init__(self, name=None):
        idx = tk._task_index(); idx.refresh()
        with tk._IDX_LOCK:
            first = name is not None and name not in idx.cursors
            prev = 0 if name is None else idx.cursors.get(name, 0)
            if name is not None: idx.cursors[name] = idx.generation
            at = bisect.bisect_right(idx.changes, (prev, 10**18))
            self.first = first
            self.changed = {tid for gen, tid in idx.changes[at:]}
            self.watch = set(idx.rows) if first else set(idx.live) | set(idx.watching) | self.changed
            if idx.cursors:   # 已有游标都看过这些代次后，旧账不再留在内存里逐轮增长；没开飞书任务的实例没有 ftask 游标，不能空等它
                cutoff = min(idx.cursors.values())
                idx.changes = [x for x in idx.changes if x[0] > cutoff]
            self.unreadable = list(idx.unreadable)
        self.store, self.rows, self.order, self.on, self.index = tk.STORE, {}, None, True, idx

    def put(self, tid, t):
        if isinstance(tid, str) and tid.isdigit(): tid = int(tid)   # 任务号按目录名传来的，和快照里的编号对上
        self.rows[tid] = dict(t)
        if tid in self.unreadable: self.unreadable.remove(tid)

    def all(self, strict):
        if strict:
            for i in self.unreadable:
                if os.path.lexists(os.path.join(self.store, str(i), "task.json")): raise tk.UnreadableTask(f"task record #{i} is unreadable"[:200])
        ids = set(self.index.rows) | set(self.rows)
        if self.order is None: self.order = sorted(ids)
        else: self.order = sorted(ids)   # 本进程轮里新建的任务也按编号排进去
        out = []
        for i in self.order:
            t = self.rows.get(i) or self.index.rows.get(i)
            if t is not None: out.append(dict(t))
        return out

    def watched(self):
        ids = self.watch | set(self.rows)
        return [dict(self.rows.get(i) or self.index.rows[i]) for i in sorted(ids) if i in self.rows or i in self.index.rows]

@contextlib.contextmanager
def snapshot(name=None):
    """一轮一份任务视图：task_loop、ftask_loop 每轮开头进、轮末出。name 是这条循环自己的游标（同名相邻两轮之间变过的终态任务会进 watched）；
    别的进程经 tasks.update 写的改动由 .dirty 在下轮并入。load 不走它：读单件任务照旧每次核对文件状态。检查模式下不开，照旧一路核对缓存。"""
    if tk._LOAD_CHECK: yield; return
    s = tk._Round(name)
    tk._SNAPS[id(s)] = s
    tok = tk._SNAP.set(s)
    try: yield
    finally: tk._SNAP.reset(tok); tk._SNAPS.pop(id(s), None); s.on = False

@contextlib.contextmanager
def _no_round():
    """这一段里不用这一轮的任务快照，all_tasks 照旧现读（建任务定编号、认“同一件事”用）。"""
    tok = tk._SNAP.set(None)
    try: yield
    finally: tk._SNAP.reset(tok)

def carry(fn):
    """把这一轮的任务快照带进另起的线程（上下文变量不跟线程走）：在一轮里调，返回给 Thread 的目标函数；不在一轮里就是 fn 自己。"""
    if tk._SNAP.get() is None: return fn
    ctx = contextvars.copy_context()
    return lambda: ctx.run(fn)

def _snap_put(tid, t):
    """update 写完一份任务记录：写进本进程正在跑的各轮快照。"""
    for s in list(tk._SNAPS.values()): s.put(tid, t)

def in_round():
    s = tk._SNAP.get()
    return s is not None and s.on and s.store == tk.STORE

def round_tasks():
    """这一轮要看的任务：未结束的，加上这条循环上一轮以来看见变过的终态任务。不在一轮里时退回全部（命令行和低频调用保持原语义）。"""
    s = tk._SNAP.get()
    if s is not None and s.on and s.store == tk.STORE: return s.watched()
    return tk.all_tasks()

def indexed_tasks():
    """索引里的全部任务（含早已结束的）。只给低频全量兜底用；每拍热点用 round_tasks/live_tasks。"""
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK: return [dict(idx.rows[i]) for i in sorted(idx.rows)]

def live_tasks():
    """未结束的任务（open/pending/approved/running/waiting），从内存索引取；一轮里沿用这一轮的视图。"""
    if tk.in_round(): return [t for t in tk.round_tasks() if t.get("status") not in tk.ENDED]
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK:
        return [dict(idx.rows[i]) for i in sorted(idx.live) if i in idx.rows]

def member_pool(name):
    """某个成员名下的任务，从内存索引按副索引取。"""
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK:
        return [dict(idx.rows[i]) for i in sorted(idx.bymember.get(name or "", set())) if i in idx.rows]

def plan_pool(project, plan):
    """同一项目同一方案的任务，从内存索引按副索引取，不扫全部。"""
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK:
        return [dict(idx.rows[i]) for i in sorted(idx.byplan.get((project or "", plan or ""), set())) if i in idx.rows]

def ids_pool(ids):
    """按编号取任务，从内存索引取，不读盘；没有的跳过。"""
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK: return [dict(idx.rows[i]) for i in ids if i in idx.rows]

def project_pool(project):
    """同一项目的任务，从内存索引按副索引取。"""
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK:
        return [dict(idx.rows[i]) for i in sorted(idx.byproject.get(project or "", set())) if i in idx.rows]

def all_tasks(strict=False):
    """全部任务，按编号。strict：有一份任务记录在（task.json 在）却读不出来就抛 UnreadableTask，不当成没有这个任务——
    只给查钉住的目录用（bridge_watch.agents_pins、agent_updates.task_pins）：查不全就不删任何目录。别的查法照旧跳过读不出来的。
    在 task_loop、ftask_loop 的一轮里读的是这一轮的视图（见 snapshot）；热点循环应改用 round_tasks。"""
    s = tk._SNAP.get()
    if s is not None and s.on and s.store == tk.STORE: return s.all(strict)
    if not os.path.isdir(tk.STORE): return []
    out = []
    for d in sorted((d for d in os.listdir(tk.STORE) if d.isdigit()), key=int):
        t = tk.load(int(d))
        if t: out.append(t)
        elif strict and os.path.lexists(os.path.join(tk.STORE, d, "task.json")): raise tk.UnreadableTask(f"task record #{d} is unreadable"[:200])
    return out

# ---------- 任务编号：一个仓库是一个项目，短名取仓库目录名小写（tasks.project_alias 可改），项目内从 1 编 ----------
ALIASES = {os.path.realpath(tk.X(k)): v for k, v in (tk.T.get("project_alias") or {}).items() if k and v}

LIVE_S = 7 * 86400   # 只写 #N 时先在进行中和这么久以内动过的任务里找

REF_RE = re.compile(r"^([^\s#]*)#(\d+)$|^(\d+)$")

def short_name(s):
    """短名只留字母、数字、点、横线、下划线，放进分支名、写在 # 前面都不出歧义。"""
    return re.sub(r"[^\w.-]+", "-", (s or "").lower()).strip("-.") or "task"

def _real(p): return os.path.realpath(tk.X(p)) if p else ""

def project_of(repo, existing=None):
    """仓库的短名：projects.json 里登记了归属用登记的（显式现状，合并/挪仓库后不再沿用旧任务的短名）；
    否则配了别名用别名，否则沿用这个仓库已有任务的短名，再否则取目录名。
    不同仓库撞了名（两个 app 目录）就在后面加 -2、-3，写进任务里不再变。"""
    real = tk._real(repo)
    existing = tk.all_tasks() if existing is None else existing
    fixed = [x.get("project") for x in existing if x.get("fixed") and x.get("project") and tk._real(x.get("repo")) == real]
    if fixed: return fixed[0]   # projects.json 里登记的仓库归属是显式现状：合并、挪仓库以后，新任务不再沿用这个仓库旧任务的短名
    same = [x.get("project") for x in existing if x.get("project") and tk._real(x.get("repo")) == real]
    base = tk.short_name(tk.ALIASES[real]) if real in tk.ALIASES else (same[-1] if same else tk.short_name(os.path.basename(real)))
    if base in same: return base
    taken = {x.get("project") for x in existing if x.get("project") and tk._real(x.get("repo")) != real}
    name, i = base, 2
    while name in taken: name, i = f"{base}-{i}", i + 1
    return name

def next_num(proj, existing=None):
    existing = tk.all_tasks() if existing is None else existing
    return 1 + max([x.get("num") or 0 for x in existing if x.get("project") == proj] or [0])

def ref(t):
    """对人显示的任务编号：短名#N。"""
    if not t: return "?"
    return f"{t.get('project') or 'task'}#{t.get('num') or t.get('id')}"

def tref(tid):
    """按内部 id 显示编号（档案里记的是内部 id）。"""
    return tk.ref(tk.load(tid)) if tk.load(tid) else f"任务{tid}"

def parse_ref(s):
    """“a#3”“#3”“3” -> (短名或 None, 3)；不是编号返回 None。"""
    m = tk.REF_RE.match((s or "").strip())
    if not m: return None
    return (tk.short_name(m.group(1)) if m.group(1) else None), int(m.group(2) or m.group(3))

def resolve_index(s):
    """按编号在任务索引里找，含早已结束的；候选筛选口径和 resolve 一样。派活依赖不能只按本轮热集合猜。"""
    p = tk.parse_ref(s) if isinstance(s, str) else s
    if not p: return None, []
    proj, n = p
    idx = tk._task_index(); idx.refresh()
    with tk._IDX_LOCK:
        ids = list(idx.byprojnum.get((proj, n), [])) if proj else list(idx.bynum.get(n, []))
        hit = [dict(idx.rows[i]) for i in ids if i in idx.rows]
    if not proj and len(hit) > 1:
        now = time.time()
        live = [t for t in hit if t.get("status") in tk.ACTIVE + ("pending",) or now - (t.get("updated") or 0) < tk.LIVE_S]
        hit = live or hit
    return (hit[0] if len(hit) == 1 else None), hit

def resolve(s, pool=None):
    """按编号找任务，返回 (任务或 None, 候选)。带短名的精确匹配；只写 #N 时，新编号和升级前的旧全局号（legacy）一起算，
    候选多于一个先只留进行中和最近动过的；还剩一个就用它，剩好几个返回 None 和候选，由调用方列出来让人带上项目名，不猜。"""
    p = tk.parse_ref(s) if isinstance(s, str) else s
    if not p: return None, []
    proj, n = p
    pool = tk.all_tasks() if pool is None else pool
    if proj:
        hit = [t for t in pool if t.get("project") == proj and t.get("num") == n]
    else:
        hit = [t for t in pool if t.get("num") == n or t.get("legacy") == n]
        if len(hit) > 1:
            now = time.time()
            live = [t for t in hit if t.get("status") in tk.ACTIVE + ("pending",) or now - (t.get("updated") or 0) < tk.LIVE_S]
            hit = live or hit
    return (hit[0] if len(hit) == 1 else None), hit

def report_subject(t):
    """对话轮代收了下级完成回报时，回报真正说的是哪件任务；没有代收记录就是它自己。"""
    if not t or not tk.is_chat_task(t): return t
    hits = []
    for x in tk.inbox_items(t["id"]):
        a = x.get("about") or {}
        tid = a.get("task") if a.get("kind") == "done" else None
        y = tk.load(tid) if isinstance(tid, int) else None
        if y and y["id"] != t["id"]: hits.append((x.get("n") or 0, y))
    return max(hits, key=lambda z: z[0])[1] if hits else t
