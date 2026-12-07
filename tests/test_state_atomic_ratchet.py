"""状态原子性棘轮（H 类：检查和使用之间有缝）。

Input:  app/**/*.py 的 AST；本文件里的登记表 REGISTRY
Output: unittest 结果；红的时候每条带位置和改法（该走哪个入口）
Pos:    tests/ 下的静态棘轮，不连任何服务。四条规则各带合成片段的自测（改坏一条规则先在那里红）；
        登记表逐条对应产品里现在的一处，条数写死在 BASELINE，只许减

用法：
    python3 -m unittest tests.test_state_atomic_ratchet

规则（原子写的入口是 app/fsio.py 和 app/wfpath.py，入口文件自己不查）：
- W 写：入口之外自己开写句柄（带写模式的 open、os.open、os.fdopen，写向文件的 json.dump，shutil.copy*，pathlib 的 write_text）要登记。
- T 临时名：.tmp 一类临时名只在入口里起。固定的、只带 pid 的直接红，登记不了；其余要登记。
- L 锁：threading.Lock() / RLock() 要登记，写明守的是什么、为什么不用跨进程锁。
- P 超时：subprocess.run 一族带 timeout 的要登记（它的超时只杀直接子进程，孙进程会留下；带 start_new_session 也一样）。

登记表每条是 (规则, 文件, 函数, 这一行里逐字要有的一段, 为什么合法)，要恰好对上产品里的一处：新位置先改走入口；
确实合法才登记，并写明为什么（P 的理由必须写明不留后代，还是明知会留）。
"""
import ast
import collections
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
ENTRY = ('app/fsio.py', 'app/wfpath.py')   # 原子写的入口：临时名和写文件的旗标只在这里定

WRITE_MODE = re.compile(r'[wx+]')   # open 的 mode 里有这些字符就会盖掉已有内容；只追加的 a 不算
MODE_SHAPE = re.compile(r'[rwxab+]*(:[a-z0-9]+(\d+)?)?')   # 方法形式 x.open(…) 只有一个参数时，靠它分清是 mode 还是路径
TAILS = ('.tmp', '.temp', '.swp', '.partial', '.staging')   # 临时名的常见结尾（.old、.new 会撞上 trigger.session.new 这类键名，只靠变量名认）
TEMP_VAR = re.compile(r'(^|_)(tmp|temp(?!late)|staging)[a-z0-9_]*$')   # 变量名里的临时标记
RANDOM = ('token_hex', 'token_urlsafe', 'token_bytes', 'uuid4', 'urandom', 'getrandbits', 'randbits', 'SystemRandom', 'random',
          'randrange', 'randint', 'choice', 'choices', 'sample', 'mkstemp', 'mkdtemp', 'NamedTemporaryFile')
TIME = ('time_ns', 'monotonic_ns', 'monotonic', 'perf_counter_ns', 'perf_counter', 'process_time_ns', 'now', 'utcnow', 'today', 'time')
PID = ('getpid',)
FROM_TEMPFILE = ('mkstemp', 'mkdtemp', 'NamedTemporaryFile', 'TemporaryDirectory', 'TemporaryFile')   # 名字本来就随机：不算自己起
JOIN = ('join', 'joinpath', 'format')
SUBPROC = tuple('subprocess.' + n for n in ('run', 'check_output', 'check_call', 'call', 'Popen'))
LOCKS = ('threading.Lock', 'threading.RLock', '_thread.RLock', '_thread.allocate_lock')   # threading.Lock() 本身就是 _thread.allocate_lock
COPY = ('shutil.copy', 'shutil.copy2', 'shutil.copyfile', 'shutil.copytree', 'shutil.move')
RANK = {'fixed': 0, 'pid': 1, 'varies': 2}   # 同一行里有几个临时名时按最差的算

FIX = {
    'W': '写实例状态只走 app/fsio.py 的 write_json / write（要逐级确认父目录的用 app/wfpath.py 的 write_atomic）：'
         '随机临时名、O_EXCL、再 os.replace。确实不能走入口的（升级单元、锁文件、给子进程当输出的句柄），在 REGISTRY 登记并写明为什么',
    'T': '临时文件名只在 app/fsio.py 的 write 和 app/wfpath.py 的 write_atomic 里起（secrets.token_hex）：'
         '只带 pid 的名字同进程多线程会撞，固定的 .tmp 跨进程会互相覆盖',
    'L': '读-判-写放进跨进程的 tk._Lock(路径)（tasks._Lock，flock），不要自己起 threading.Lock()；'
         '只管进程内内存的，在 REGISTRY 登记并写明守的是什么',
    'P': 'subprocess.run 的 timeout 只杀直接子进程，孙进程会留下。要连孙进程一起杀就用 Popen(start_new_session=True) + '
         'communicate(timeout) + os.killpg（agents._cli_meta、agent_updates.run_group 是现成写法）；命令不会留后代的，在 REGISTRY 登记并写明为什么',
}

Site = collections.namedtuple('Site', 'rule path func line text kind')


def _imports(tree):
    """import 起的别名 → 点分原名：os、threading.Lock、subprocess.run。"""
    tab = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names: tab[a.asname or a.name.split('.')[0]] = a.name if a.asname else a.name.split('.')[0]
        elif isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names: tab[a.asname or a.name] = n.module + '.' + a.name
    return tab


class _Scan(ast.NodeVisitor):
    """扫一个文件。调用记到它所在语句的那一行；一个名字取它最近一次赋的值。"""

    def __init__(self, text, path):
        self.path, self.lines = path, text.splitlines()
        self.tree = ast.parse(text)
        self.parent = {id(c): n for n in ast.walk(self.tree) for c in ast.iter_child_nodes(n)}
        self.imports = _imports(self.tree)
        self.scopes, self.stack, self.sites, self.temp, self.seen = [{}], ['<module>'], [], {}, set()

    def dotted(self, f):
        """调用对象写成点分名字；底座解析不了时第一项是空串，只看最后一项。"""
        parts = []
        while isinstance(f, ast.Attribute): parts.append(f.attr); f = f.value
        if not isinstance(f, ast.Name): return '', parts[0] if parts else ''
        return '.'.join([self.imports.get(f.id, f.id), *reversed(parts)]), parts[0] if parts else f.id

    @staticmethod
    def dotted_static(f):
        """被调的名字（os.path.join → join），不看 import 别名，给没有实例的地方用。"""
        parts = []
        while isinstance(f, ast.Attribute): parts.append(f.attr); f = f.value
        return parts[0] if parts else f.id if isinstance(f, ast.Name) else ''

    def arg(self, node, pos, kw):
        """第 pos 个位置参数，或叫 kw 的关键字参数；都没有是 None。"""
        return node.args[pos] if len(node.args) > pos else next((k.value for k in node.keywords if k.arg == kw), None)

    def stmt_line(self, node):
        while not isinstance(node, ast.stmt): node = self.parent[id(node)]
        return node.lineno

    def add(self, rule, node, kind=''):
        line = self.stmt_line(node)
        if (rule, line) in self.seen: return
        self.seen.add((rule, line))
        self.sites.append(Site(rule, self.path, self.stack[-1], line, self.lines[line - 1].strip(), kind))

    # ---- 名字的赋值：给临时名回溯“它靠什么变化”用 ----
    def defined(self, name):
        for sc in reversed(self.scopes):
            if name in sc: return sc[name]
        return None

    def bind(self, targets, values):
        for t, v in zip(targets, values):
            if isinstance(t, ast.Name): self.scopes[-1][t.id] = v
            elif isinstance(t, (ast.Tuple, ast.List)): self.bind(t.elts, v.elts if isinstance(v, (ast.Tuple, ast.List)) and len(v.elts) == len(t.elts) else [None] * len(t.elts))

    def visit_FunctionDef(self, node):
        a = node.args
        self.scopes.append({x.arg: None for x in a.args + a.kwonlyargs + a.posonlyargs + [x for x in (a.vararg, a.kwarg) if x]})
        self.stack.append(node.name); self.generic_visit(node); self.scopes.pop(); self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.scopes.append({}); self.generic_visit(node); self.scopes.pop()

    def visit_Lambda(self, node):
        a = node.args
        self.scopes.append({x.arg: None for x in a.args + a.kwonlyargs + a.posonlyargs + [x for x in (a.vararg, a.kwarg) if x]})
        self.generic_visit(node); self.scopes.pop()

    def visit_Assign(self, node):
        self.generic_visit(node)
        for t in node.targets:
            self.bind([t], [node.value])
            for name, v in self.pairs(t, node.value):
                if TEMP_VAR.search(name) and self.is_path_expr(v): self.note_temp(node, v)

    @staticmethod
    def is_path_expr(v):
        """拼路径的表达式：字面量、f-string、加号拼接、os.path.join 一类。别的调用（.get()、basename()）不算。"""
        return isinstance(v, (ast.JoinedStr, ast.BinOp)) or isinstance(v, ast.Constant) and isinstance(v.value, str) \
            or isinstance(v, ast.Call) and _Scan.dotted_static(v.func) in JOIN

    @staticmethod
    def pairs(target, value):
        """赋值左边每个名字对应右边哪一块。"""
        if isinstance(target, ast.Name): return [(target.id, value)]
        if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
            return [p for t, v in zip(target.elts, value.elts) for p in _Scan.pairs(t, v)]
        return []

    def visit_AnnAssign(self, node):
        self.generic_visit(node)
        if node.value is not None: self.bind([node.target], [node.value])

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        if isinstance(node.target, ast.Name): self.scopes[-1][node.target.id] = node

    def visit_NamedExpr(self, node):
        self.generic_visit(node); self.scopes[-1][node.target.id] = node.value

    def visit_For(self, node):
        self.generic_visit(node); self.bind([node.target], [node.iter])

    visit_AsyncFor = visit_For

    def visit_With(self, node):
        for it in node.items: self.visit(it.context_expr)   # 先认下 as 绑的名字，再进块：块里 json.dump(d, f) 才知道 f 是上面这个写句柄
        for it in node.items:
            if it.optional_vars is not None: self.bind([it.optional_vars], [it.context_expr]); self.visit(it.optional_vars)
        for st in node.body: self.visit(st)

    visit_AsyncWith = visit_With

    # ---- T：临时名 ----
    def visit_Constant(self, node):
        if isinstance(node.value, str) and node.value.endswith(TAILS): self.note_temp(node, self.temp_expr(node))

    def temp_expr(self, c):
        """从带临时结尾的字面量往上收，收成整个拼路径的表达式。"""
        e = c
        while True:
            p = self.parent.get(id(e))
            if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Add) or isinstance(p, ast.JoinedStr): e = p
            elif isinstance(p, ast.Call) and self.dotted(p.func)[1] in JOIN: e = p
            else: return e

    def note_temp(self, node, expr):
        line = self.stmt_line(node)
        src = self.sources(expr, 0, set())
        kind = 'fixed' if not src else 'pid' if src == {'pid'} else 'varies'
        if any(self._tempfile(expr, 0, set())): return   # tempfile 自己起的随机名，不算在这里自己起
        if line not in self.temp or RANK[kind] < RANK[self.temp[line][0]]:
            self.temp[line] = (kind, self.stack[-1])

    def _tempfile(self, node, depth, seen):
        if node is None or id(node) in seen or depth > 8: return
        seen.add(id(node))
        if isinstance(node, ast.Name):
            v = self.defined(node.id)
            if v is not None: yield from self._tempfile(v, depth + 1, seen)
        for c in ast.iter_child_nodes(node): yield from self._tempfile(c, depth + 1, seen)
        if isinstance(node, ast.Call):
            full, last = self.dotted(node.func)
            if last in FROM_TEMPFILE and full.startswith('tempfile.'): yield node

    def sources(self, node, depth, seen):
        """表达式里靠什么变化：random、time、pid。名字换成它赋的值再找。"""
        out = set()
        if node is None or id(node) in seen or depth > 8: return out
        seen.add(id(node))
        if isinstance(node, ast.Name):
            v = self.defined(node.id)
            if v is not None: out |= self.sources(v, depth + 1, seen)
        for c in ast.iter_child_nodes(node): out |= self.sources(c, depth + 1, seen)
        if isinstance(node, ast.Call):
            last = self.dotted(node.func)[1]
            for kind, names in (('random', RANDOM), ('time', TIME), ('pid', PID)):
                if last in names: out.add(kind)
        return out

    # ---- W、L、P：调用 ----
    @staticmethod
    def looks_mode(n):
        """像不像 open 的 mode（w、wb、w:gz），而不是一个路径。"""
        return isinstance(n, ast.Constant) and isinstance(n.value, str) and bool(MODE_SHAPE.fullmatch(n.value))

    def write_kind(self, node):
        """这个调用开了写句柄就是写法的说明，否则是空串。"""
        full, last = self.dotted(node.func)
        if last == 'open' and full != 'os.open':
            mode = self.arg(node, 1, 'mode')
            if mode is None and len(node.args) == 1 and self.looks_mode(node.args[0]): mode = node.args[0]   # 方法形式 x.open("w")：mode 是第一个参数
            if mode is None: return ''
            if isinstance(mode, ast.Constant) and isinstance(mode.value, str): return 'open 写模式 ' + mode.value if WRITE_MODE.search(mode.value) else ''
            return 'open 的 mode 不是字面量'
        if full == 'os.open':
            flags = ast.unparse(f) if (f := self.arg(node, 1, 'flags')) is not None else ''
            return 'os.open 写旗标' if not flags or 'O_TRUNC' in flags or ('O_WRONLY' in flags or 'O_RDWR' in flags) and 'O_APPEND' not in flags else ''
        if full == 'os.fdopen':
            mode = self.arg(node, 1, 'mode')
            if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and WRITE_MODE.search(mode.value): return 'os.fdopen 写模式 ' + mode.value
            return '' if isinstance(mode, ast.Constant) else 'os.fdopen 的 mode 不是字面量'
        if full in COPY: return full
        if last in ('write_text', 'write_bytes'): return last   # pathlib 的整文件覆盖写
        return ''

    def to_file(self, fh):
        """json.dump 的目标：已经是别处登记过的写句柄或标准输出，就不另算一处。"""
        for _ in range(8):
            if fh is None: return True
            if isinstance(fh, ast.Attribute) and fh.attr in ('stdout', 'stderr', 'buffer', 'write'): return True
            if isinstance(fh, ast.Call): return bool(self.write_kind(fh))
            if isinstance(fh, ast.Name):
                v = self.defined(fh.id)
                if v is None: return False
                fh = v
                continue
            return False
        return False

    def visit_Call(self, node):
        self.generic_visit(node)
        full, last = self.dotted(node.func)
        k = self.write_kind(node)
        if k: self.add('W', node, k)
        elif full == 'json.dump' and not self.to_file(self.arg(node, 1, 'fp')): self.add('W', node, 'json.dump')
        if full in LOCKS: self.add('L', node)
        elif full in SUBPROC and any(kw.arg == 'timeout' for kw in node.keywords): self.add('P', node)


def scan_text(text, path='app/sample.py'):
    """一段源码里的全部位置。"""
    s = _Scan(text, path); s.visit(s.tree)
    for line, (kind, func) in s.temp.items(): s.sites.append(Site('T', path, func, line, s.lines[line - 1].strip(), kind))
    return sorted(s.sites, key=lambda x: (x.path, x.line, x.rule))


def scan_app(root=APP):
    """app/**/*.py 的全部位置。"""
    out = []
    for p in sorted(root.rglob('*.py')):
        rel = p.relative_to(root.parent).as_posix()
        out += scan_text(p.read_text(encoding='utf-8'), rel)
    return out


# 登记表：(规则, 文件, 函数, 这一行里逐字要有的一段, 为什么合法)。每一条对应产品里恰好一处；条数写在 BASELINE，只许减。
# P 的理由只有两种开头：CLEAN（命令不留后代）或 DEBT（会起子进程，超时只杀最外面一层，明知有缝、没改）。DEBT 的条数另写在 DEBT_BASELINE，只许减。
CLEAN, DEBT = '不留后代：', '后代没保证杀净（H11 同类）：'
UPGRADE = '升级单元不能依赖 fsio（升级时 fsio.py 自己可能正被换）；写法跟 fsio.write 相同：随机名、O_EXCL、O_NOFOLLOW、os.replace'
FALLBACK = 'fsio.write 的缩小版兜底：钩子测试把 agents.py 单独拷到临时目录、旁边没有 fsio.py 时才走得到；随机名、O_EXCL、O_NOFOLLOW、os.replace 都有'
GIT = '不留后代：git 的客户端命令，不 fork；它起的 ssh、凭据助手在 git 被杀后随管道关闭退出'
REGISTRY = (
    # ---- W：入口之外自己开的写句柄 ----
    ('W', 'app/agent_updates.py', 'guard_once', 'os.open(seen, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)',
     '探针的钩子日志：O_EXCL 建一个空文件（名字带 os.urandom），探针进程往里追加，不读改写'),
    ('W', 'app/agent_updates.py', 'guard_once', 'open(os.path.join(cwd, ".agents", "hooks.json"), "w")',
     '一次性探针工作区（tempfile.mkdtemp）里的钩子配置，跑完整个工作区删掉；不是实例状态'),
    ('W', 'app/agents.py', 'rescrub', 'open(o.stderr, "r+b")',
     '云端 Devin 的 stderr 日志收尾时就地洗掉姓名邮箱（同一个句柄读、截断、写回），进程已经退出；日志不是状态'),
    ('W', 'app/agents.py', 'write_json', 'fd = os.open(tmp,', FALLBACK),
    ('W', 'app/agents.py', 'write_json', 'with os.fdopen(fd, "w"', FALLBACK),
    ('W', 'app/gate.py', 'lock', 'os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)',
     '验证闸门的跨进程锁文件：打开只为 flock，不写内容'),
    ('W', 'app/gate.py', 'run', 'os.fdopen(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb")',
     '验证命令的输出日志：句柄交给子进程当 stdout/stderr，服务自己不写；日志不是状态'),
    ('W', 'app/gate.py', 'run', 'tfd = os.open(trace,',
     '验证命令的 xtrace 计时输出：fd 交给子进程写；日志不是状态'),
    ('W', 'app/members.py', '_backup5', 'shutil.copy2(src, dst)',
     '5.0 迁移前把原状态文件整份备份到 state/backup-5.0/：只复制、不读改写，已有的不覆盖（回滚要用最早的原件）'),
    ('W', 'app/upgrade.py', 'put', 'os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666), "w")',
     '升级进度和结果 state/upgrade.json。' + UPGRADE),
    ('W', 'app/upgrade.py', 'backup', 'tarfile.open(BACKUP, "w:gz")',
     '整实例的备份归档 state/upgrade-backup.tgz，一次写成、不读改写；升级单元不能依赖 fsio'),
    ('W', 'app/upgrade.py', 'restore_state', 'shutil.copy2(os.path.join(bd, n), os.path.join(STATE, n))',
     '回滚时把 5.0 迁移前的原件从 state/backup-5.0/ 放回 state/：整份复制；升级单元不能依赖 fsio'),
    ('W', 'app/upgrade.py', 'main', 'os.open(os.path.join(STATE, "heavy.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)',
     '全机只跑一份重测试的锁文件 heavy.lock：打开只为 flock，不写内容'),

    # ---- T：入口之外起的临时名（都带随机量或纳秒时间） ----
    ('T', 'app/agents.py', 'write_json', 'tmp = f"{path}.{secrets.token_hex(8)}.tmp"', FALLBACK),
    ('T', 'app/skillhub.py', 'register', 'staging, backup, target_name = token + ".tmp", token + ".old", name',
     'SkillHub 登记的暂存目录和备份名：pid 加纳秒时间；在 Hub 的跨进程锁（flock）里用 os.mkdir 原子创建，重名直接失败，崩溃后按登记表里的名字清理'),
    ('T', 'app/updates.py', 'fetch_claude', 'tmp = f"{d}.{secrets.token_hex(8)}.tmp"',
     '装 Claude Code 的暂存目录：secrets 随机名，npm 装好后整个目录 os.replace 换上去；是目录，fsio.write 写不了'),
    ('T', 'app/upgrade.py', 'put', 'tmp = f"{F}.{uuid.uuid4().hex}.tmp"', UPGRADE),
    ('T', 'app/upgrade.py', 'restore', 'tmp = os.path.join(INST, f"current.{uuid.uuid4().hex}.lnk")',
     '回滚时换 current 链接：先建随机名的临时链接再 os.replace；升级单元不能依赖 fsio'),

    # ---- L：进程内的 threading.Lock（守内存，或守只有服务进程写的文件） ----
    ('L', 'app/agent_updates.py', '<module>', 'lock = threading.RLock()',
     'state/agents-versions.json 的读-改-写（note、put_top、history）：只有服务进程写它，别处只读'),
    ('L', 'app/agent_updates.py', 'update', 'gate = updates.busy if updates else threading.Lock()',
     '同一时间只装一个程序的互斥；正常拿 updates.busy，没接上 updates 模块时才现起一把，只管本进程'),
    ('L', 'app/agents.py', 'devin_acp', 'nid, lock = [0], threading.Lock()',
     '一个 Devin 会话里多线程往同一个 stdin 写 JSON-RPC 的互斥；管道是进程内的东西，没有文件'),
    ('L', 'app/agents.py', '<module>', '_CAT_LOCK = threading.RLock()',
     '模型清单缓存 state/agents-models.json 的读-改-写，没有跨进程的 flock：服务进程和冷启动补探测的任务进程同时写时最多互相覆盖，文件由 fsio 原子换、不会写坏'),
    ('L', 'app/agents.py', '<module>', '_PROBE_GATE = threading.Lock()',
     '探测单飞：守进程内的 _PROBE_THREADS 表，同一家同时只跑一个探测线程'),
    ('L', 'app/agents.py', '<module>', '_BG_LOCK = threading.Lock()',
     '守进程内的后台线程登记表 _BG_THREADS；没有文件'),
    ('L', 'app/bridge.py', '<module>', 'lock = threading.Lock()',
     '会话映射和已见消息（内存里的 sessions、seen，落盘到 sessions.json、seen.json）：只有服务进程写（5.0 迁移读一次），落盘走 fsio'),
    ('L', 'app/bridge.py', '<module>', 'GRANTS, GRANTS_LOCK = {}, threading.Lock()',
     '守进程内的 GRANTS 表（任务进程报上来的授权）；没有文件'),
    ('L', 'app/bridge.py', '<module>', 'BOXES, BOX_LOCK = {}, threading.Lock()',
     '守进程内的 BOXES 表（一轮收到的块）；落盘的记录只由本进程经 fsio 写'),
    ('L', 'app/bridge.py', '<module>', 'SVC_FILE, SVC_LOCK = ',
     '服务命令只执行一次的记录 state/service_acts.json：读-判-写都在这把锁里，只有服务进程碰它'),
    ('L', 'app/bridge.py', '<module>', 'upd_run = threading.Lock()',
     '查更新的单飞：同一时间只跑一拍，纯进程内的标志'),
    ('L', 'app/bridge.py', '<module>', 'OUTBOX_BUSY = threading.Lock()',
     '发件箱泵的单飞：同一时间只跑一拍，纯进程内的标志'),
    ('L', 'app/bridge.py', '<module>', 'SENT_LOCK = threading.Lock()',
     '网关线程和投递之间查、记“已送达”的内存表；发消息时不拿着'),
    ('L', 'app/bridge.py', '<module>', 'RETRO_LABELS, RETRO_LAST, RETRO_BUSY = ',
     '复盘的单飞：同一时间只跑一次，纯进程内的标志（同一行的前两个是文件路径，不是锁）'),
    ('L', 'app/bridge.py', '<module>', 'SCH_BUSY = threading.Lock()',
     '定时任务扫描的单飞：同一时间只跑一拍，纯进程内的标志'),
    ('L', 'app/bridge.py', '<module>', 'amb_lock = threading.Lock()',
     '旁听同一时间只跑一轮，不跟 @ 消息抢并发；纯进程内的互斥'),
    ('L', 'app/bridge.py', '<module>', 'wecom_lock = threading.Lock()',
     '守进程内的企微网关子进程句柄 wecom_proc（起、停、换不交错）；没有文件'),
    ('L', 'app/feishu_tasks.py', '__init__', 'self.lock, self.next, self.app, self.meta, self.plan = threading.RLock()',
     '飞书任务同步在内存里的状态和计划；落盘到 state/feishu_tasks.json 只由服务进程经 fsio 写'),
    ('L', 'app/skillhub.py', '<module>', '_INTEGRITY_LOCK = threading.Lock()',
     '守进程内的完整性缓存 _INTEGRITY_CACHE；改 Hub 另有跨进程锁'),
    ('L', 'app/tasks.py', '<module>', 'ACTING, ACT_LOCK, ACT_MAX = {}, threading.Lock()',
     '守进程内的 ACTING 表（每个任务正在跑的动作数）；没有文件'),
    ('L', 'app/team.py', '<module>', 'LK = threading.RLock()',
     '方案、看板、停工（state/team3.json）的读-改-写：只有服务进程改它，tasks 命令行没有改它的入口；派活闸门和撤方案共用这把'),
    ('L', 'app/updates.py', '<module>', 'lock, busy = threading.RLock(), threading.Lock()',
     'lock 守 state/updates.json 的读-改-写（只有服务进程写，tasks.py 只读）；busy 是同一时间只装一个的互斥'),
    ('L', 'app/webhook.py', '__init__', 'self.path, self.lock, self.hits = path, threading.Lock()',
     '只守进程内的限流计数 self.hits；投递号去重的读-改-写另拿跨进程的 file_lock（flock）'),
    ('L', 'app/webhook.py', '<module>', '_WLOCK = threading.Lock()',
     '盯事的记录每次读-改-写都同时拿跨进程的 state_lock（flock）；这把只让同进程的线程排队'),

    # ---- P：带 timeout 的 subprocess.run（它的超时只杀直接子进程） ----
    ('P', 'app/actions.py', 'execute', 'subprocess.run(script or a["script"], shell=True',
     DEBT + '主人定的动作脚本（shell=True）。超时后脚本的子进程还活不活要先定行为，没改'),
    ('P', 'app/agent_updates.py', 'run', 'subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd',
     DEBT + '--version、--help，以及主人点了才跑的更新命令（npm install 一类会起子进程）；没改'),
    ('P', 'app/agents.py', 'usage', 'subprocess.run([self.bin(), "usage"]',
     DEBT + 'agy usage，agy 自己会起子进程；改成 agents._cli_meta 要连超时时的文案一起定，没改'),
    ('P', 'app/agents.py', '_guard', 'subprocess.run([sys.executable, os.path.join(HERE, "hooks", "agent_hook.py")]',
     CLEAN + '护栏入口脚本 agent_hook.py；它的子进程是实例自己的钩子命令，各有 20 秒超时，最多比它多活十几秒'),
    ('P', 'app/agents.py', 'usage', 'subprocess.run([self.bin(), "auth", "status"]',
     DEBT + 'devin auth status，devin 自己会起子进程；改成 agents._cli_meta 要连超时时的文案一起定，没改'),
    ('P', 'app/agents.py', 'summary', 'subprocess.run(cmd, cwd=t["worktree"], env=env, capture_output=True, text=True, timeout=300',
     DEBT + '交接前让智能体写摘要，带它自己的全套工具（可能在沙箱里），没改'),
    ('P', 'app/bridge_ambient.py', 'cc_run', 'subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=br.WORKDIR',
     DEBT + '缓存检查的 Claude 单轮，带工具，它起的 Bash 留下；没改'),
    ('P', 'app/bridge_channels.py', 'lark', 'subprocess.run(["lark-cli", *args]',
     CLEAN + 'lark-cli 的一条客户端命令（发消息、调接口）'),
    ('P', 'app/bridge_turns.py', 'prime', 'subprocess.run(br.base_cmd() + br.chat_tier() + ["--session-id", sid]',
     DEBT + '新会话的固定开场白，Claude 带工具，它起的 Bash 留下；没改'),
    ('P', 'app/bridge_turns.py', 'compact_chat', 'subprocess.run(br.base_cmd() + br.chat_tier() + ["--resume", sid]',
     DEBT + '主控会话的压缩，Claude 带工具，它起的 Bash 留下；没改'),
    ('P', 'app/bridge_watch.py', 'upgrade_request', 'subprocess.run(["systemd-run", "--user", "--collect"',
     CLEAN + 'systemd-run 起完升级单元就返回'),
    ('P', 'app/bridge_watch.py', 'unit_alive', 'subprocess.run(["systemctl", "--user", "is-active", unit]',
     CLEAN + 'systemctl is-active，问一句就返回'),
    ('P', 'app/bridge_watch.py', 'scope_tick', 'subprocess.run(["systemctl", "--user", "stop", scope]',
     CLEAN + 'systemctl stop，发完就返回'),
    ('P', 'app/bridge_watch.py', 'retro_ask', 'subprocess.run(br.base_cmd() + ["--session-id", str(uuid.uuid4()), "--tools", ""',
     CLEAN + '复盘的 Claude 单轮，--tools "" 且不带 MCP，起不了工具子进程'),
    ('P', 'app/decide.py', 'haiku', 'subprocess.run(["claude", "-p", "--model", "haiku"',
     CLEAN + '决策点的 Claude 单轮，--tools "" 且不带 MCP，起不了工具子进程'),
    ('P', 'app/devices.py', 'release', 'subprocess.run(d["release"], shell=True, timeout=60',
     DEBT + '主人定的设备释放脚本（shell=True），超时只杀 shell；没改'),
    ('P', 'app/hooks/agent_hook.py', 'main', 'subprocess.run(h["command"], shell=True',
     DEBT + '实例自己的钩子命令（shell=True），超时只杀 shell；没改'),
    ('P', 'app/review.py', 'fetch', 'f"+refs/pull/{n}/head', GIT),
    ('P', 'app/review.py', 'fetch', 'f"+refs/heads/{b}:refs/remotes/origin/{b}', GIT),
    ('P', 'app/scheduler.py', 'probe', 'subprocess.run(lim + box + ["/bin/sh", "-c", sc["probe"]]',
     DEBT + '定时任务的健康探针（沙箱里 sh -c），超时只直接杀最外面一层；没改'),
    ('P', 'app/scheduler.py', 'watchdog', 'subprocess.run(["lark-cli", "im", "+messages-send"',
     CLEAN + 'lark-cli 发一条提醒'),
    ('P', 'app/skillhub.py', 'write_exclude_result', '"rev-parse", "--git-path", "info/exclude"', GIT),
    ('P', 'app/skillhub.py', 'git_link_clean', '"status", "--porcelain", "--", line', GIT),
    ('P', 'app/tasks.py', 'unit_show', 'subprocess.run(["systemctl", "--user", "show", unit',
     CLEAN + 'systemctl show，问一句就返回'),
    ('P', 'app/tasks_cloud.py', 'cloud_launch', 'subprocess.run(["claude", "-p", "--model", "haiku"',
     CLEAN + '云端例程创建的 Claude 单轮，--allowedTools 只有 Read 和 RemoteTrigger，没有 Bash'),
    ('P', 'app/tasks_finish.py', 'merged_why', 'subprocess.run(["gh", "pr", "list"',
     CLEAN + 'gh pr list，一条客户端命令'),
    ('P', 'app/tasks_run.py', 'compact_task', 'subprocess.run(box + cmd, input=tk.COMPACT_KEEP',
     DEBT + '任务会话的压缩，Claude 带工具（可能在沙箱里），超时只直接杀最外面一层；没改'),
    ('P', 'app/tasks_run.py', 'stray_scopes', 'subprocess.run(["systemctl", "--user", "list-units"',
     CLEAN + 'systemctl list-units，问一句就返回'),
    ('P', 'app/team.py', 'shipped', 'subprocess.run(["git", "-C", os.path.expanduser(str(repo)), "tag", "-l"]',
     CLEAN + 'git tag -l，不 fork'),
    ('P', 'app/updates.py', 'run', 'subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd',
     DEBT + '--version、--help、git，以及更新时的 npm install 和整轮测试（后两样会起子进程）；没改'),
    ('P', 'app/upgrade.py', 'sh', 'subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)',
     DEBT + '多数是 git、systemctl；一个测试文件都没有时兜底跑整轮 unittest，会起子进程；没改'),
    ('P', 'app/upgrade.py', 'run_file', 'subprocess.run([sys.executable, "-m", "unittest", "discover"',
     DEBT + '升级前跑一个测试文件，测试进程还会起子进程，超时只杀 unittest 这一层；没改'),
)
BASELINE = {'W': 13, 'T': 5, 'L': 24, 'P': 32}
DEBT_BASELINE = 15   # P 里明知会留后代、还没改的条数：修掉一条就调小


def anchored(anchor, text):
    """锚点要落在一个词的开头：lock = … 不算在 amb_lock = … 里。"""
    return any(not m.start() or not (text[m.start() - 1].isalnum() or text[m.start() - 1] in '_.')
               for m in re.finditer(re.escape(anchor), text))


def check(sites, registry=REGISTRY, entry=ENTRY):
    """返回问题清单，空就是通过。入口文件不查；固定的和只带 pid 的临时名直接红，登记不了。"""
    probs, used = [], set()
    left = [s for s in sites if s.path not in entry]
    red = {s for s in left if s.rule == 'T' and s.kind != 'varies'}
    for s in sorted(red, key=lambda x: x.line):
        probs.append(f'{s.path}:{s.line} 临时名{"只带 pid" if s.kind == "pid" else "固定"}：{s.text}\n    改法：{FIX["T"]}')
    for rule, path, func, anchor, _why in registry:
        hit = [s for s in left if (s.rule, s.path, s.func) == (rule, path, func) and anchored(anchor, s.text)]
        if not hit:
            probs.append(f'登记项对不上（{rule} {path} {func} 「{anchor}」）：产品里已经没有这一处。改掉或挪走了就删掉这条登记，BASELINE 调小。')
        elif hit[0] in red:
            probs.append(f'登记项对不上（{rule} {path} {func} 「{anchor}」）：这一处的临时名固定或只带 pid，登记不了，只能改走入口。')
        else:
            used.update(id(s) for s in hit)
            if len(hit) > 1: probs.append(f'登记项对不上（{rule} {path} {func} 「{anchor}」）：同一条写法出现在第 {"、".join(str(s.line) for s in hit)} 行，'
                                          '每处各登记一条（锚点写到能区分开为止）。')
    for s in left:
        if id(s) not in used and s not in red:
            probs.append(f'{s.path}:{s.line}（{s.func}）没有登记的 {s.rule}：{s.text}\n    改法：{FIX[s.rule]}')
    return probs


class RuleSelfTest(unittest.TestCase):
    """每条规则用合成片段自测：改坏一条规则，这里先红。"""

    def problems(self, src, path='app/sample.py', registry=()): return check(scan_text(src, path), registry)
    def rules(self, src, path='app/sample.py'): return [s.rule for s in scan_text(src, path)]

    def test_w_overwrite_opens_outside_the_entry_need_registering(self):
        for src in ('open(p, "w")', 'open(p, "wb")', 'open(p, mode="w+")', 'open(p, "r+b")', 'open(p, "x")',
                    'import io; io.open(p, "w")', 'import tarfile; tarfile.open(p, "w:gz")', 'open(p, m)',
                    'import os; os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)', 'import os; os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)',
                    'import os; os.fdopen(fd, "w")', 'f = open(p, "w"); json.dump(d, f)',
                    'import shutil; shutil.copy2(a, b)', 'import shutil as sh; sh.move(a, b)',
                    'from pathlib import Path; Path(p).write_text("x")', 'from pathlib import Path; Path(p).open("w")'):
            with self.subTest(src=src): self.assertEqual(self.rules(src), ['W'])
        for src in ('open(p)', 'open(p, "r")', 'open(p, encoding="utf-8")', 'open(p, "a")', 'open(p, "ab")', 'import tarfile; tarfile.open(BACKUP)',
                    'from pathlib import Path; Path(p).open(); Path(p).read_text()',
                    'import os; os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND)',
                    'import json, sys; json.dump(d, sys.stdout)', 'import json, sys; json.dump(d, sys.stdout.buffer)'):
            with self.subTest(src=src): self.assertEqual(self.rules(src), [])

    def test_entry_modules_may_open_and_name_temp_files(self):
        src = 'import os, secrets\ntmp = f"{p}.{os.getpid()}.tmp"\nwith open(tmp, "w") as f: f.write(x)\n'
        self.assertEqual(self.problems(src, 'app/fsio.py'), [])
        self.assertEqual(self.problems(src, 'app/wfpath.py'), [])
        self.assertEqual(len(self.problems(src)), 2, self.problems(src))

    def test_t_fixed_and_pid_only_temp_names_are_red_and_cannot_be_registered(self):
        for src in ('tmp = self.path + ".tmp"', 'tmp = _wpath(root) + ".tmp"', 'tmp = f"{path}.{os.getpid()}.tmp"',
                    'import os as O; tmp = f"{path}.{O.getpid()}.tmp"', 'tmp = os.path.join(d, "watches.json.tmp")',
                    'staging = "current.old"', 'staging = f".{n}.{os.getpid()}.staging"'):
            with self.subTest(src=src):
                sites = scan_text(src)
                self.assertEqual([(s.rule, s.kind) for s in sites], [('T', 'fixed' if 'pid' not in src else 'pid')])
                why = self.problems(src)
                self.assertEqual(len(why), 1)
                self.assertIn('fsio.py 的 write', why[0])
        why = self.problems('tmp = f"{path}.{os.getpid()}.tmp"', registry=(('T', 'app/sample.py', '<module>', 'tmp =', '想登记也登记不了'),))
        self.assertEqual(len(why), 2); self.assertIn('登记不了', why[1])

    def test_t_names_with_randomness_need_registering(self):
        for src in ('tmp = f"{path}.{secrets.token_hex(8)}.tmp"', 'import uuid; tmp = f"{F}.{uuid.uuid4().hex}.tmp"',
                    'from secrets import token_hex; tmp = p + "." + token_hex(6) + ".tmp"',
                    'token = f".{n}.{os.getpid()}.{time.time_ns()}"; staging = token + ".tmp"',
                    'tmp = os.path.join(INST, f"current.{uuid.uuid4().hex}.lnk")'):
            with self.subTest(src=src): self.assertEqual([(s.rule, s.kind) for s in scan_text(src)], [('T', 'varies')])
        self.assertEqual(self.problems('tmp = f"{path}.{secrets.token_hex(8)}.tmp"',
                                       registry=(('T', 'app/sample.py', '<module>', 'tmp =', '随机名'),)), [])
        self.assertEqual(self.rules('tmp = tempfile.mkdtemp()'), [])

    def test_ordinary_names_and_keys_are_not_temp_files(self):
        """main 上的误伤：模板变量 tmpl、i18n 键 trigger.session.new、从记录里取出来的 tmp。"""
        for src in ('tmpl = {"on": "orange"}.get(x, "blue")', 'return tk.tr("trigger.session.new", member=member)',
                    'tmp = os.path.basename(str(p.get("tmp") or ""))', 'template = "<a>.tmp</a>"', 'x = "好哒~"'):
            with self.subTest(src=src): self.assertEqual(self.rules(src), [])

    def test_json_dump_into_the_with_bound_handle_counts_once(self):
        src = 'import json\nwith open(p, "w") as f:\n    json.dump(d, f, indent=1)\n'
        self.assertEqual([(s.rule, s.line) for s in scan_text(src)], [('W', 2)])
        self.assertEqual(self.rules('def g(fh):\n    json.dump(d, fh)\n'), ['W'])

    def test_l_threading_locks_need_registering(self):
        for src, n in (('import threading; lock = threading.Lock()', 1), ('import threading as th; x = th.RLock()', 1),
                       ('from threading import Lock, RLock; a = Lock()\nb = RLock()', 2), ('import threading; a = threading.RLock()\nb = threading.Lock()', 2),
                       ('import _thread; a = _thread.RLock()\nb = _thread.allocate_lock()', 2)):
            with self.subTest(src=src): self.assertEqual(self.rules(src), ['L'] * n)
        self.assertEqual(self.rules('import threading; threading.Event(); threading.Semaphore()'), [])

    def test_p_subprocess_with_timeout_needs_registering_even_in_a_new_session(self):
        for src in ('import subprocess; subprocess.run(cmd, timeout=30)', 'from subprocess import run; run(cmd, timeout=t)',
                    'import subprocess; subprocess.check_output(cmd, timeout=3)', 'import subprocess; subprocess.run(cmd, timeout=3, start_new_session=True)'):
            with self.subTest(src=src): self.assertEqual(self.rules(src), ['P'])
        for src in ('import subprocess; subprocess.run(cmd)', 'import subprocess; subprocess.Popen(cmd, start_new_session=True)'):
            with self.subTest(src=src): self.assertEqual(self.rules(src), [])

    def test_unregistered_site_is_reported_with_the_entry_to_use(self):
        why = self.problems('import threading\nlock = threading.Lock()\n')
        self.assertEqual(len(why), 1); self.assertIn('tk._Lock', why[0]); self.assertIn('app/sample.py:2', why[0])
        why = self.problems('import subprocess\nsubprocess.run(cmd, timeout=5)\n')
        self.assertIn('killpg', why[0]); self.assertIn('os.killpg', why[0])

    def test_registry_entries_must_match_exactly_one_site(self):
        reg = (('W', 'app/sample.py', 'f', 'with open(p, "w")', '理由'),)
        self.assertEqual(self.problems('def f():\n    with open(p, "w") as fh: pass\n', registry=reg), [])
        stale = self.problems('def f():\n    with open(p) as fh: pass\n', registry=reg)
        self.assertEqual(len(stale), 1); self.assertIn('已经没有这一处', stale[0]); self.assertIn('BASELINE 调小', stale[0])
        twice = self.problems('def f():\n    with open(p, "w") as a: pass\n    with open(p, "w") as b: pass\n', registry=reg)
        self.assertEqual(len(twice), 1); self.assertIn('出现在第 2、3 行', twice[0])
        # 锚点要落在一个词的开头：登记了 lock = threading.Lock()，不能把 amb_lock = threading.Lock() 也算进去
        one = self.problems('amb_lock = threading.Lock()\nlock = threading.Lock()\n', registry=(('L', 'app/sample.py', '<module>', 'lock = threading.Lock()', '理由'),))
        self.assertEqual(len(one), 1); self.assertIn('app/sample.py:1', one[0]); self.assertIn('没有登记的 L', one[0])
        moved = self.problems('def g():\n    with open(p, "w") as fh: pass\n', registry=reg)
        self.assertTrue(any('没有登记的 W' in x for x in moved), moved)


class StateAtomicRatchetTest(unittest.TestCase):
    def test_app_writes_temp_names_locks_and_timeouts_are_all_registered(self):
        probs = check(scan_app())
        self.assertEqual(probs, [], '\n'.join(probs))

    def test_registry_count_only_decreases(self):
        self.assertEqual(dict(collections.Counter(r[0] for r in REGISTRY)), BASELINE,
                         '登记表条数和 BASELINE 不一致：新增一处必须改走入口；确实减少时把 BASELINE 调小一起提交')
        keys = [(r[0], r[1], r[2], r[3]) for r in REGISTRY]
        self.assertEqual(len(set(keys)), len(keys), '登记表里有重复的登记项')
        self.assertTrue(all(r[4].strip() for r in REGISTRY), '每条登记都要写为什么合法')

    def test_timeout_entries_say_whether_children_survive_and_the_debt_only_decreases(self):
        """带超时的子进程：登记时必须说清不留后代，还是明知会留（欠账）。欠账的条数只许减。"""
        for r in REGISTRY:
            if r[0] == 'P': self.assertTrue(r[4].startswith((CLEAN, DEBT)), f'P 的理由要以“不留后代：”或“后代没保证杀净（H11 同类）：”开头：{r}')
        self.assertEqual(sum(r[4].startswith(DEBT) for r in REGISTRY), DEBT_BASELINE,
                         '明知会留后代的条数变了：修掉一条就把 DEBT_BASELINE 调小；变多说明有新调用没走 Popen + killpg')


class EntryTest(unittest.TestCase):
    """入口自己得是原子的：随机临时名、O_EXCL、换上去，三样齐。"""

    def body(self, rel, name):
        tree = ast.parse((ROOT / rel).read_text(encoding='utf-8'))
        fns = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
        self.assertTrue(fns, f'{rel} 里没有函数 {name}：入口改名或挪走了，先改这里的规则再动入口')
        return ast.unparse(fns[0])

    def test_fsio_write_is_random_exclusive_and_replaces(self):
        src = self.body('app/fsio.py', 'write')
        for must in ('secrets.token_hex', 'os.O_EXCL', 'os.replace'): self.assertIn(must, src)
        self.assertNotIn('getpid', src)

    def test_wfpath_write_atomic_is_random_exclusive_and_renames(self):
        src = self.body('app/wfpath.py', 'write_atomic')
        for must in ('secrets.token_hex', 'os.O_EXCL', 'os.rename'): self.assertIn(must, src)
        self.assertNotIn('os.replace', src)


if __name__ == '__main__':
    unittest.main()
