"""命令行上手向导（6.0 P7）的盲验收测试：只按约定（九条）写，不看实现分支。每条测试的文档串开头写它查的是第几条。

Input:  仓库的 app/、scripts/ 等复制到临时目录，向导从副本里跑（探测缓存一类的文件不会弄脏真实检出）；
        PATH 只有夹具目录一个：假的 claude、agy、devin、pi、zcode（记下每次调用，auth status 报登录状态），假的 lark-cli、wecom-cli、npm、bwrap、systemd-run，
        真的 git、python3 和几个系统小工具；假的 IM 校验函数经环境变量注入；--answers 给一个 JSON 文件；交互式在伪终端里逐个提示喂答案
Output: unittest 结果
Pos:    tests/ 下的黑盒验收测试：只看终端输出、生成的文件和权限、假程序收到的调用，不 import 向导的实现。不联网，不跑真的智能体，内容全是虚构的

对接口的假设（约定没给死的，取最自然的写法；实现方向这里对齐，要改经主幕僚转告）：
1. --answers <JSON 文件>：是文件路径，不是命令行上的一段 JSON（凭据不该出现在命令行上）。JSON 是一个对象，键跟 config.json 同名：
   language（zh/en）、agent（主控智能体的登记名 claude/agy/devin/pi/zcode）、im（feishu/wecom）、instance（实例目录的绝对路径，还没有就由向导建）、
   name、owner_name、owner_open_id、bot_open_id（企微是 owner_userid）、飞书凭据 app_id/app_secret、企微凭据 bot_id/secret。
   键都可以不写：没写的取缺省（语言跟系统 locale），已有实例上取现值（约定 6）。
2. 假 IM 校验：环境变量 YB_SETUP_IM_CHECK=<py 文件绝对路径>:<函数名>；向导调 check(im, 凭据)，im 是 "feishu" 或 "wecom"，凭据是用户填的那几项
   （位置参数、关键字参数都行，夹具都记下来）；返回 (ok, 原因)。两种模式都认这个环境变量。
3. 假智能体：程序名以 app/deps.json 各家的 bin 为准，排在 PATH 最前；装没装看在不在 PATH 上；登录状态看 `<程序> auth status` 的输出：
   已登录以 Logged in 开头，没登录是 Not logged in，退出码都是 0（沿用 app/agents.py 查 devin 的写法）。列模型沿用现在的用法（agy models、devin models list）。
4. 交互式的提示：前三个提示按约定的顺序答（语言、主控智能体、IM）；之后的提示靠关键词认（App ID / Secret / 应用 ID / 密钥、open_id、名字、实例目录、workdir），
   认不出的依次答 ANS-n。已有实例上回车（空行）表示“保留现值”。
5. 选了谁当主控，实例里得记下来（config.json 的 tasks.default_agent、清单里的 default_agent、state/runtime.json 的 ctrl.agent，docs/config.md 写过的三处），
   或者实例自己的只读查询 tasks.py agents --do default --purpose ctrl_chat 答得出它。
6. 失败、中断的那些运行之后，夹具目录（fx/）和仓库副本之外不许多出任何文件；实例目录留个空目录不算。
"""
import codecs, fcntl, json, os, pty, re, select, shutil, signal, stat, struct, subprocess, sys, tempfile, termios, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]      # 真实的仓库检出；每条测试把它复制一份再跑向导
SETUP = Path('scripts') / 'setup.py'
DEPS = json.loads((ROOT / 'app' / 'deps.json').read_text(encoding='utf-8'))
AGENTS = {r['agent']: r for r in DEPS if isinstance(r, dict) and r.get('agent')}   # 登记名 -> deps.json 里这一家的那一项（label、bin）
BINS = {n: r.get('bin') or n for n, r in AGENTS.items()}
ORIG_PATH = os.environ.get('PATH', '')
IDLE, LONG, BUDGET = 0.8, 2.5, 40   # 看不出进程在不在等输入时的底线：输出停多久算在问；最多答多少次

CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
CSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>]')
PROMPTISH = re.compile(r'[:：>？?]\s*$|[\]）)]\s*$|…$|\.\.\.$')
IM_RE = r'飞书|企微|企业微信|feishu|lark|wecom|wechat|\bim\b'
CRED_RE = r'secret|密钥|密码|口令|app\s*[_-]?\s*id|appid|应用\s*(?:id|标识)|bot\s*[_-]?\s*id|机器人\s*(?:id|标识)'
SECRET_RE = r'secret|密钥|密码|口令'
LOGIN_RE = r'登录|log[\s_-]?in|sign[\s_-]?in|signed\s+in'
MISSING_RE = r'没装|未安装|没有装|找不到|not installed|not found|isn.t installed'
HOWTO_RE = r'重试|重新|再试|再输|检查|核对|重跑|安装|装好|运行|执行|retry|try again|re-?enter|check|verify|re-?run|install|\brun\b'
SEND_RE = (r'发给机器人|给机器人发|发消息给|发送|发一句|发一条|发条|发[:：]|私聊|\bsend\b|\bmessage\b|\btype\b|\btell\b|\bsay\b|\bdm\b|\bprivate\b|\bchat\b')
SLASH = re.compile(r'(?<![\w/])/(?:help|status|tasks|task|why|cancel|stop|resume|listen|quota|new|members|projects|todo|talk|back|team|schedules|updates|upgrade|retro'
                   r'|agents|model|persona|approve|reject|allow|always|deny|perms)\b', re.I)
HEALTH = re.compile(r'体检|依赖|health|dependenc|\b(?:git|bwrap|systemd-run|lark-cli)\b', re.I)
LOGIN_TOKEN = re.compile(r'log[\s_-]?in|log[\s_-]?out|sign[\s_-]?in|setup[\s_-]?token|oauth|device[\s_-]?auth|browser', re.I)
SESSION_TOKEN = re.compile(r'^--?(?:print|output-format|input-format|dangerously-skip-permissions|acp|chat|serve|mcp|repl|interactive|session)$|^-p$', re.I)
REAL_TOOLS = ('git', 'python3', 'sh', 'bash', 'env', 'uname', 'locale', 'id', 'whoami', 'dirname', 'basename', 'stty', 'sleep')

FAKE_AGENT = r'''#!__PY__
import json, os, select, sys
D = os.path.dirname(os.path.realpath(__file__)); n = os.path.basename(sys.argv[0]); a = sys.argv[1:]
def rd(f):
    p = os.path.join(D, f)
    return open(p, encoding='utf-8').read() if os.path.exists(p) else None
def put(x): sys.stdout.write(x); sys.stdout.flush()
line = ''
try:
    if not os.isatty(0) and select.select([0], [], [], 0.2)[0]: line = sys.stdin.readline()
except (OSError, ValueError): pass
with open(os.path.join(D, 'calls.jsonl'), 'a', encoding='utf-8') as f: f.write(json.dumps({'prog': n, 'argv': a, 'stdin': line}) + '\n')
low = [x.lower() for x in a]
if low[:1] in (['--version'], ['-v'], ['version']): put(n + ' 1.2.3\n'); sys.exit(0)
if low[:1] in (['--help'], ['-h'], ['help']): put('--help --version models list "auth status"\n'); sys.exit(0)
if low[:2] == ['auth', 'status']: put(rd(n + '.auth') or 'Not logged in\n'); sys.exit(0)
if n == 'devin' and low[:3] == ['models', 'list']: put(rd('devin.models') or ''); sys.exit(0)
if low == ['models']:
    if rd(n + '.fail') is not None: sys.stderr.write(rd(n + '.fail')); sys.exit(1)
    put(rd(n + '.models') or ''); sys.exit(0)
sys.exit(0)
'''
RECORDER = r'''#!__PY__
import json, os, sys
D = os.path.dirname(os.path.realpath(__file__)); n = os.path.basename(sys.argv[0]); a = sys.argv[1:]
with open(os.path.join(D, 'calls.jsonl'), 'a', encoding='utf-8') as f: f.write(json.dumps({'prog': n, 'argv': a, 'stdin': ''}) + '\n')
sys.stdout.write(n + ' 0.0.0\n' if a[:1] == ['--version'] else '{}\n')
'''
FAKE_IM = r'''import json, os

D = os.path.dirname(os.path.abspath(__file__))
BAD = __BAD__


def leaves(x):
    """参数里所有的字符串：位置参数、关键字参数，里面嵌着的字典和列表都摊开。"""
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from leaves(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from leaves(v)


def plan():
    """im.plan 一行管一次调用（第 n 行管第 n 次）：ok，或 fail:原因。写到的次数用完后一直用最后一行；没有这个文件就都通过。"""
    p = os.path.join(D, 'im.plan')
    return open(p, encoding='utf-8').read().splitlines() if os.path.exists(p) else []


def check(*args, **kwargs):
    """假的 IM 凭据校验：记下收到的参数；凭据里有 BAD、或者剧本让它失败，就回 (False, 原因)，不然 (True, '')。"""
    log = os.path.join(D, 'im_calls.jsonl')
    n = len(open(log, encoding='utf-8').read().splitlines()) if os.path.exists(log) else 0
    vals = [s for x in list(args) + list(kwargs.values()) for s in leaves(x)]
    with open(log, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'args': args, 'kwargs': kwargs}, ensure_ascii=False) + '\n')
    lines = plan()
    verdict = lines[n] if n < len(lines) else (lines[-1] if lines else 'ok')
    if verdict.startswith('fail:'):
        return False, verdict[5:]
    if BAD in vals:
        return False, 'IM rejected the wrong credential'
    return True, ''
'''
# 假 scaffold 之一：记下参数，故意失败（约定 2⑤：生成这一步必须是 scripts/scaffold.py 在干活）
STUB_FAIL = r'''#!__PY__
import json, os, sys
with open(os.path.join(__FX__, 'scaffold.json'), 'a', encoding='utf-8') as f: f.write(json.dumps({'argv': sys.argv[1:]}) + '\n')
sys.stderr.write('SCAFFOLD-STUB-REFUSED: the acc fixture refused on purpose\n'); sys.exit(3)
'''
# 假 scaffold 之二：先往拿到的实例目录写半截文件、报到，等 4 秒；没被打断才转去跑真的 scaffold（约定 5：生成到一半被打断）
STUB_SLOW = r'''#!__PY__
import json, os, sys, time
with open(os.path.join(__FX__, 'scaffold.json'), 'a', encoding='utf-8') as f: f.write(json.dumps({'pid': os.getpid(), 'argv': sys.argv[1:]}) + '\n')
inst = sys.argv[1]; os.makedirs(inst, exist_ok=True)
open(os.path.join(inst, 'bridge.py'), 'w').write('# half-written by the acc fixture\n')
open(os.path.join(inst, 'half.marker'), 'w').write('half\n')
open(os.path.join(__FX__, 'scaffold.started'), 'w').write('started\n')
time.sleep(4)
os.execv(sys.executable, [sys.executable, __REAL__] + sys.argv[1:])
'''


def agent_re(name):
    """这一家在输出里的名字：登记名（deps.json 的 bin）或显示名（label）。查的时候不分大小写。"""
    words = list(dict.fromkeys(w for w in (AGENTS[name].get('bin') or name, AGENTS[name].get('label') or '') if w))
    return r'(?<![a-z0-9])(?:' + '|'.join(re.escape(w).replace('\\ ', '\\s+') for w in words) + r')(?![a-z0-9])'


AGENT_ANY = '|'.join(agent_re(n) for n in AGENTS)


def login_like(argv):
    """这次调用像不像“替用户登录”或“会触发登录、起会话”的命令（约定 3 一条都不许有）：登录、登出、换令牌子命令；auth 后面跟的不是 status；
    起一轮对话或 ACP 会话的参数；什么都不带直接起程序（Claude Code 这样起就是登录）。只读的探测（--version、--help、models、auth status）不算。"""
    low = [x.lower() for x in argv]
    for i, x in enumerate(low):
        if LOGIN_TOKEN.search(x) or (x == 'auth' and (i + 1 >= len(low) or low[i + 1] != 'status')): return ' '.join(argv)
    if any(SESSION_TOKEN.search(x) for x in low): return ' '.join(argv)
    return '(没有参数，直接起程序)' if not argv else ''


def clean(text):
    """终端上人看到的字：去掉转义序列、回车和退格抹掉的字符。"""
    text = CSI.sub('', text).replace('\r', '')
    while '\b \b' in text: text = text.replace('\b \b', '')
    return ''.join(c for c in text if c in '\n\t' or ord(c) >= 32)


def last_line(text):
    lines = [l for l in text.split('\n') if l.strip()]
    return lines[-1] if lines else ''


def squash(text):
    """比较两段输出用：去掉所有空白，连续的数字并成一个 #（耗时、时间戳两次跑不一样）。"""
    return re.sub(r'\d+', '#', re.sub(r'\s+', '', text))


def found(pattern, text):
    return re.search(pattern, text, re.I) is not None


def leaves(x):
    if isinstance(x, str): yield x
    elif isinstance(x, dict):
        for v in x.values(): yield from leaves(v)
    elif isinstance(x, (list, tuple)):
        for v in x: yield from leaves(v)


def im_values(call):
    """假 IM 校验这一次调用收到的所有字符串。"""
    return [s for x in list(call.get('args') or []) + list((call.get('kwargs') or {}).values()) for s in leaves(x)]


def entries(top, skip=()):
    """目录下所有的文件和软链（不跟着软链走），相对路径的集合；skip 里的顶层子目录不看。空目录不算。"""
    out, stack = set(), [(str(top), '')]
    while stack:
        d, rel = stack.pop()
        with os.scandir(d) as it:
            for e in it:
                r = f'{rel}/{e.name}' if rel else e.name
                if r in skip: continue
                out.add(r)
                if e.is_dir(follow_symlinks=False): stack.append((e.path, r))
    return out


def files_with(secret, *roots):
    """这些目录下（不跟着软链走出目录）正文里含这串字的普通文件：[(路径, 权限位)]。"""
    out, needle = [], secret.encode('utf-8')
    for root in roots:
        for d, _dirs, files in os.walk(root, followlinks=False):
            for f in files:
                p = Path(d) / f
                if p.is_symlink() or not p.is_file(): continue
                with open(p, 'rb') as fh: body = fh.read()
                if needle in body: out.append((p, stat.S_IMODE(p.stat().st_mode)))
    return out


def is_log(p):
    return p.suffix == '.log' or 'logs' in p.parts


def sig(p):
    """一个文件“有没有被重写过”：inode、内容修改时间、状态变更时间、大小、权限。"""
    st = p.stat()
    return st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, stat.S_IMODE(st.st_mode)


def blocked_on_input(pid):
    """进程正卡在从终端读（Linux 的 /proc/<pid>/syscall：0 号 read，读的 fd 指向终端；getpass 读的 /dev/tty 也算）。
    回 True/False；看不出（别的系统、读不到 /proc）回 None。"""
    try:
        with open(f'/proc/{pid}/syscall', encoding='utf-8', errors='replace') as f: parts = f.read().split()
        if not parts or parts[0] != '0': return False
        where = os.readlink(f'/proc/{pid}/fd/{int(parts[1], 16)}')
    except (OSError, ValueError, IndexError): return None
    return where == '/dev/tty' or '/dev/pts/' in where


class Run:
    """一次向导运行看到的：输出、退出码、这次运行里假程序的调用、假 IM 校验的调用、运行前后多出来的文件；
    交互式的另有 .prompts（每次输入前的输出）、.final（最后一次输入之后的输出）、.fired（每次输入答的是哪一格）、.step5on（最后一个真提示起的输出）。"""

    def __init__(self, **kw):
        self.text, self.rc, self.calls, self.im, self.new = '', None, [], [], []
        self.prompts, self.inputs, self.final, self.fired, self.step5on, self.after_first, self.killed, self.pid, self.status = [], [], '', [], '', '', False, None, None
        self.__dict__.update(kw)


class Script:
    """伪终端里怎么答：前三个提示按约定的固定顺序答（语言、主控智能体、IM），之后按提示里的关键词认；认不出的依次答 ANS-n。
    某一项的值给成列表就是“这一次答列表里的下一个”（重试同一格时用）。"""

    def __init__(self, values):
        self.v, self.fired, self.inputs, self.phase, self.n = values, [], [], 0, 0
        self.rules = [(name, re.compile(pat, re.I)) for name, pat in (
            ('workdir', r'work\s*dir|工作目录|代码(?:仓|库|目录)|仓库目录|项目目录|\bprojects?\b'),
            ('instance', r'实例|目录|放在|位置|哪里|\bwhere\b|instance|directory|folder|location|\bpath\b'),
            ('appid', r'app\s*[_-]?\s*id|appid|应用\s*(?:id|标识)'),
            ('botid', r'bot\s*[_-]?\s*id|机器人\s*(?:id|标识)'),
            ('secret', SECRET_RE),
            ('userid', r'user\s*[_-]?\s*id|userid|用户\s*(?:id|标识)'),
            ('bot_open', r'(?=.*open_?id)(?=.*(?:\bbot\b|机器人))'),
            ('owner_open', r'(?=.*open_?id)(?=.*(?:owner|主人|你\b|your))'),
            ('owner_name', r'(?=.*(?:名字|叫|\bname\b))(?=.*(?:owner|主人|你\b|your))'),
            ('bot_name', r'(?=.*(?:名字|叫|\bname\b))(?=.*(?:\bbot\b|机器人))'))]

    def count(self, name): return self.fired.count(name)

    def pick(self, name):
        v = self.v.get(name, '')
        return v[min(self.count(name), len(v) - 1)] if isinstance(v, list) else v

    def answer(self, pending):
        """该输入了：看这一段输出，返回要打的字。"""
        text, last = pending, last_line(pending)
        if self.phase == 0: name, self.phase = 'lang', 1
        elif self.phase == 1: name, self.phase = 'agent', 2
        elif self.phase == 2:
            name = 'agent' if (found(AGENT_ANY, text) and not found(IM_RE, text)) else 'im'   # 选了不能用的会被退回来重选
            if name == 'im': self.phase = 3
        else:
            name = next((n for scope in (last, text) for n, rx in self.rules if rx.search(scope)), '?')
            if name == '?': self.n += 1
        ans = f'ANS-{self.n}' if name == '?' else self.pick(name)   # 先取值再记账：列表里的值按这一格之前答过的次数往下取
        self.fired.append(name)
        self.inputs.append(ans)
        return ans


class SetupWizard(unittest.TestCase):
    bot_name, owner_name, owner_userid = 'AccBot', 'AccOwner', 'accowner'
    owner_open_id, bot_open_id = 'ou_' + '0' * 32, 'ou_' + '1' * 32   # 假的飞书 ID：拼起来写，不像真的

    @classmethod
    def setUpClass(cls):
        cls._keep = tempfile.TemporaryDirectory(prefix='yb-acc-wizard-src-')
        cls.pristine = Path(cls._keep.name) / 'src'
        cls.pristine.mkdir()
        shutil.copytree(ROOT, cls.pristine, symlinks=True, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('.git', '_tmp', '__pycache__', '*.pyc', 'tests', '.github', 'assets'))
        for a in (('init', '-q'), ('add', '-A'), ('commit', '-q', '-m', 'init')):   # 一份干净的检出：scaffold 要读提交号，/upgrade 要它干净
            r = subprocess.run(['git', '-C', str(cls.pristine), '-c', 'user.name=acc', '-c', 'user.email=acc@example.invalid', '-c', 'commit.gpgsign=false', *a],
                               capture_output=True, text=True, timeout=120)
            assert r.returncode == 0, r.stderr

    @classmethod
    def tearDownClass(cls):
        cls._keep.cleanup()

    def setUp(self):
        keep = tempfile.TemporaryDirectory(prefix='yb-acc-wizard-'); self.addCleanup(keep.cleanup)
        self.base = Path(keep.name).resolve()
        self.repo, self.fx, self.bin = self.base / 'repo', self.base / 'fx', self.base / 'fx' / 'bin'
        shutil.copytree(self.pristine, self.repo, symlinks=True)
        self.bin.mkdir(parents=True)
        for d in ('home', 'work', 'inst', 'play', 'tmp'): (self.base / d).mkdir()
        for n in REAL_TOOLS:   # 真的系统工具：PATH 上只有夹具目录，要用的从系统引进来
            p = os.path.realpath(sys.executable) if n == 'python3' else shutil.which(n, path=ORIG_PATH)
            if p: os.symlink(p, self.bin / n)
        for n in ('lark-cli', 'wecom-cli', 'npm', 'bwrap', 'systemd-run'): self.tool(n, RECORDER)
        (self.fx / 'fake_im.py').write_text(FAKE_IM.replace('__BAD__', repr(self.bad_secret)), encoding='utf-8')
        (self.bin / 'agy.models').write_text('gemini-4-neon-high\tGemini 4 Neon (High)\ngemini-4-neon-low\tGemini 4 Neon (Low)\n', encoding='utf-8')
        (self.bin / 'devin.models').write_text('Available models (1 families)\n\nSWE-2.1 (swe-2.1)\n  swe-2-1-max                          SWE-2.1 Max  [262K context, Free]\n', encoding='utf-8')
        self.n_answers = 0
        self.install('claude', 'devin'); self.login('claude')   # 缺省：Claude 装了也登录了，Devin 装了没登录，其余没装

    # ---- 虚构的答案（ID、密钥都拼出来写，不像真的） ----
    @property
    def app_id(self): return 'cli_' + 'a1b2c3d4e5f60718'
    @property
    def app_secret(self): return 'acc-feishu-' + 'Zx9Qw4Ke7Lp2Vb6N'
    @property
    def bot_id(self): return 'botacc' + '0123456789'
    @property
    def wecom_secret(self): return 'acc-wecom-' + 'Mz8Jt6Rb3Wy5Hq1N'
    @property
    def bad_secret(self): return 'acc-wrong-' + '000'

    def tool(self, name, body):
        p = self.bin / name
        p.write_text(body.replace('__PY__', sys.executable), encoding='utf-8'); p.chmod(0o755)

    def install(self, *names):
        for n in names: self.tool(BINS[n], FAKE_AGENT)

    def login(self, *names):
        for n in names: (self.bin / f'{BINS[n]}.auth').write_text('Logged in as someone@example.com\n', encoding='utf-8')

    def logout(self, *names):
        for n in names:
            p = self.bin / f'{BINS[n]}.auth'
            if p.exists(): p.unlink()

    def env(self, locale='zh_CN.UTF-8'):
        """向导和它起的子进程的环境：家目录、PATH、临时目录都在夹具里，语言由 locale 定，假 IM 校验从环境变量注入。"""
        e = {k: v for k, v in os.environ.items() if not k.startswith(('FCB_', 'YB_', 'GIT_', 'LC_')) and k not in ('LANG', 'PYTHONPATH', 'PYTHONSTARTUP')}
        checker = f'{self.fx / "fake_im.py"}:check'
        e.update(HOME=str(self.base / 'home'), PATH=str(self.bin), LANG=locale, LC_ALL=locale, TMPDIR=str(self.base / 'tmp'), TERM='dumb', COLUMNS='120', LINES='40',
                 NO_COLOR='1', PYTHONUTF8='1', YB_SETUP_IM_CHECK=checker)
        return e

    def answers(self, im='feishu', **over):
        """一份完整的答案（键见文件头的假设）；over 覆盖，值给 None 的键去掉。"""
        a = dict(language='zh', agent='claude', im=im, instance=str(self.base / 'inst' / 'bot'), name=self.bot_name, owner_name=self.owner_name)
        if im == 'wecom': a.update(owner_userid=self.owner_userid, bot_id=self.bot_id, secret=self.wecom_secret)
        else: a.update(owner_open_id=self.owner_open_id, bot_open_id=self.bot_open_id, app_id=self.app_id, app_secret=self.app_secret)
        a.update(over)
        return {k: v for k, v in a.items() if v is not None}

    def script(self, lang='zh', agent='claude', im='feishu', keep=False, **over):
        """交互式怎么答；值跟 answers() 同一套，两种模式才比得了。keep：已有实例上每一格都回车（保留现值）。"""
        ident, secret = (self.bot_id, self.wecom_secret) if im == 'wecom' else (self.app_id, self.app_secret)
        v = dict(lang=lang, agent=agent, im=im, appid=ident, botid=ident, secret=secret, userid=self.owner_userid, bot_open=self.bot_open_id, owner_open=self.owner_open_id,
                 bot_name=self.bot_name, owner_name=self.owner_name, instance=str(self.base / 'inst' / 'bot'), workdir=str(self.base / 'work'))
        if keep: v.update({k: '' for k in v if k != 'instance'})
        v.update(over)
        return Script(v)

    # ---- 跑向导 ----
    def snapshot(self): return entries(self.base, skip=('repo', 'fx'))   # 仓库副本和夹具目录不算“留下的东西”

    def calls(self):
        p = self.bin / 'calls.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def im_log(self):
        p = self.fx / 'im_calls.jsonl'
        return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def write_answers(self, answers):
        self.n_answers += 1
        p = self.fx / f'answers-{self.n_answers}.json'
        p.write_text(json.dumps(answers, ensure_ascii=False), encoding='utf-8'); p.chmod(0o600)
        return p

    def start(self, args, locale='zh_CN.UTF-8'):
        p = subprocess.Popen([sys.executable, str(self.repo / SETUP), *args], cwd=str(self.base / 'play'), env=self.env(locale),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                             text=True, encoding='utf-8', errors='replace')
        p.acc = self.snapshot(), len(self.calls()), len(self.im_log())
        self.addCleanup(self._stop, p)
        return p

    def _stop(self, p):
        if p.poll() is None:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            p.wait()

    def finish(self, p, timeout=150):
        try: out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._stop(p); out, _ = p.communicate()
            self.fail(f'向导 {timeout} 秒没退出。输出：\n' + out[-3000:])
        before, nc, ni = p.acc
        return Run(text=out, rc=p.returncode, calls=self.calls()[nc:], im=self.im_log()[ni:], new=sorted(self.snapshot() - before))

    def run_answers(self, answers, locale='zh_CN.UTF-8'):
        return self.finish(self.start(['--answers', str(self.write_answers(answers))], locale))

    def pty_run(self, script, locale='zh_CN.UTF-8', interrupt=None, timeout=150):
        """伪终端里跑交互式向导：它一卡在等键盘输入（Linux 上看 /proc；看不出时等输出停下来）就喂 script.answer 的一行；
        interrupt(script, 这一段输出) 为真时改发 Ctrl-C。"""
        run, before, nc, ni = Run(fired=script.fired), self.snapshot(), len(self.calls()), len(self.im_log())
        pid, master = pty.fork()
        if pid == 0:   # 子进程：从副本里跑向导；出了什么事也别回到测试进程里来
            try:
                os.chdir(str(self.base / 'play'))
                os.execve(sys.executable, [sys.executable, str(self.repo / SETUP)], self.env(locale))
            except BaseException:
                os._exit(127)
        run.pid = pid
        fd = [master]   # 收尾只关一次：清理性回调可能来第二回，再关就把别的文件描述符关了
        self.addCleanup(self._reap, run, fd)
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
        os.set_blocking(master, False)
        dec, s, deadline = codecs.getincrementaldecoder('utf-8')('replace'), dict(whole='', pending='', starts=[]), time.time() + timeout

        def alive():
            if run.status is not None: return False
            try: p, st = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError: run.status = 0; return False
            if p: run.status = st; return False
            return True

        def waiting(quiet):
            """现在是不是它在等输入。看得出进程状态（/proc）就以它为准；看不出时：输出停了、末尾像个提示，或停了很久。"""
            tail, state = PROMPTISH.search(last_line(clean(s['pending']))), blocked_on_input(pid)
            if state is True: return quiet >= 0.15
            if state is False: return quiet >= LONG and bool(tail) or quiet >= 20
            return quiet >= IDLE and bool(tail) or quiet >= LONG

        def pump():
            """读到它在等输入，或进程结束、输出读干。返回 (还活着, 新来的字数)。"""
            n, last = 0, time.time()
            while True:
                r, _, _ = select.select([master], [], [], 0.05)
                if r:
                    try: chunk = os.read(master, 65536)
                    except BlockingIOError: continue
                    except OSError: chunk = b''   # 从机那头关了
                    if not chunk: return False, n
                    text = dec.decode(chunk); s['whole'] += text; s['pending'] += text; n += len(text); last = time.time()
                    continue
                if not alive():
                    if not select.select([master], [], [], 0)[0]: return False, n
                    continue
                if time.time() >= deadline: raise TimeoutError(timeout)
                if waiting(time.time() - last): return True, n

        try:
            while True:
                ok, _ = pump()
                if not ok: break
                s['starts'].append(len(s['whole']) - len(s['pending']))
                if interrupt and interrupt(script, s['pending']):
                    run.prompts.append(clean(s['pending'])); s['pending'] = ''
                    os.write(master, b'\x03'); break
                if len(script.inputs) >= BUDGET:
                    run.killed = True; self.fail(f'答了 {BUDGET} 次向导还在问。终端输出：\n' + clean(s['whole'])[-3000:])
                os.write(master, script.answer(s['pending']).encode('utf-8') + b'\n')
                run.prompts.append(clean(s['pending'])); s['pending'] = ''
            end = time.time() + 15   # 收尾：进程结束后把输出读干；Ctrl-C 之后它还不走就等一会儿，再不走杀掉
            while True:
                try: ok, _ = pump()
                except TimeoutError: ok = False; run.killed = True
                if not ok: break
                if time.time() > end: run.killed = True; break
        except TimeoutError:
            run.killed = True; self.fail(f'向导在伪终端里 {timeout} 秒跑不完。终端输出：\n' + clean(s['whole'])[-3000:])
        finally:
            for _ in range(200):   # 从机那头关了（输出读干）时进程多半已经退出：把退出状态收下来；还活着就交给清理性回调去杀
                if not alive(): break
                time.sleep(0.05)
            run.text, run.final = clean(s['whole']), clean(s['pending'])
            run.calls, run.im, run.new = self.calls()[nc:], self.im_log()[ni:], sorted(self.snapshot() - before)
            real = [i for i, f in enumerate(script.fired) if f != '?']
            run.step5on = clean(s['whole'][s['starts'][real[-1]]:]) if real and real[-1] < len(s['starts']) else run.text
            run.after_first = clean(s['whole'][s['starts'][1]:]) if len(s['starts']) > 1 else ''   # 答完第一个提示（语言）之后的全部输出
        if run.status is None:
            run.killed = True; self._reap(run, fd)
        run.rc = os.WEXITSTATUS(run.status) if os.WIFEXITED(run.status) else -os.WTERMSIG(run.status)
        return run

    def _reap(self, run, fd):
        if fd:
            try: os.close(fd.pop())
            except OSError: pass
        if run.status is None:
            try: os.killpg(run.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            try: _, run.status = os.waitpid(run.pid, 0)
            except ChildProcessError: run.status = 0

    def wait_file(self, p, timeout=60):
        end = time.time() + timeout
        while not p.exists():
            if time.time() > end: self.fail(f'{timeout} 秒内没等到 {p.name}')
            time.sleep(0.05)

    def kill_if_alive(self, pid):
        try: os.kill(pid, signal.SIGKILL)
        except ProcessLookupError: pass

    # ---- 看结果 ----
    def the_instance(self, r):
        """这次运行建出来的那一个实例，而且是建完的。"""
        got = sorted({self.base / x.parent for x in map(Path, r.new) if x.name == 'yonty-bot.json'})
        self.assertEqual(len(got), 1, f'应当正好建了一个实例，现在有 {[str(p) for p in got]}。输出末尾：\n{r.text[-1500:]}')
        self.assert_complete(got[0])
        return got[0]

    def assert_complete(self, inst, why='实例没建完'):
        """scaffold 建完的实例长什么样：生成记录在、current 指得着、bridge.py 和 tasks.py 在、config.json 读得出、守则写了。"""
        self.assertTrue((inst / 'yonty-bot.json').is_file(), f'{why}：没有生成记录 yonty-bot.json')
        meta = json.loads((inst / 'yonty-bot.json').read_text(encoding='utf-8'))
        cur, rel = inst / 'current', inst / 'releases' / str(meta.get('release') or '')   # current 是指向 releases/<这一版> 的相对软链
        self.assertTrue(meta.get('release') and rel.is_dir() and cur.is_dir() and os.path.realpath(cur) == os.path.realpath(rel), f'{why}：current 指不到这一版')
        for f in ('bridge.py', 'tasks.py'): self.assertTrue((inst / f).is_file(), f'{why}：缺 {f}')
        cfg = self.config(inst)
        for k in ('name', 'owner_name', 'language'): self.assertTrue(cfg.get(k), f'{why}：config.json 缺 {k}')
        rules = (inst / cfg.get('rules_file', 'rules.md')).read_text(encoding='utf-8')
        self.assertTrue(rules.strip() and '{{' not in rules, f'{why}：守则没写完')

    def config(self, inst): return json.loads((inst / 'config.json').read_text(encoding='utf-8'))

    def coordinators(self, inst):
        """实例说主控（缺省智能体）是谁：docs/config.md 写过的三处记录，加上拿实例自己的只读查询 tasks.py agents --do default --purpose ctrl_chat 问出来的。"""
        out = {}
        v = str((self.config(inst).get('tasks') or {}).get('default_agent') or '')
        if v: out['config.json: tasks.default_agent'] = v
        for p in (inst / 'state' / 'agents-models.json', inst / 'current' / 'state' / 'agents-models.json'):
            try: d = json.loads(p.read_text(encoding='utf-8'))
            except (OSError, ValueError): continue
            v = str(d.get('default_agent') or '') if isinstance(d, dict) else ''
            if v: out[str(p.relative_to(inst)) + ': default_agent'] = v
        p = inst / 'state' / 'runtime.json'
        try: d = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError): d = {}
        v = str(((d.get('ctrl') or {}) if isinstance(d, dict) else {}).get('agent') or '')
        if v: out['state/runtime.json: ctrl.agent'] = v
        q = subprocess.run([sys.executable, str(inst / 'tasks.py'), 'agents', '--do', 'default', '--purpose', 'ctrl_chat'], cwd=str(inst), env=self.env(),
                           capture_output=True, text=True, timeout=90)
        try: ans = json.loads(q.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError): ans = {}
        if isinstance(ans, dict) and ans.get('ok') and ans.get('agent'): out['tasks.py agents --do default --purpose ctrl_chat'] = str(ans['agent'])
        return out

    def assert_coordinator(self, inst, name):
        said = self.coordinators(inst)
        self.assertTrue(name in set(said.values()) and set(said.values()) <= {name}, f'实例没有把主控记成 {name}：{said}')

    def assert_line(self, out, *needles, why=''):
        """输出里有一行同时提到这几个词（每个是一条不分大小写的正则）；返回那一行。"""
        hit = [l for l in out.splitlines() if all(found(n, l) for n in needles)]
        self.assertTrue(hit, f'{why}输出里找不到同时提到 {" / ".join(needles)} 的一行。输出末尾：\n{out[-1800:]}')
        return hit[0]

    def nothing_left(self, r, why):
        self.assertEqual(r.new, [], f'{why}：向导没走完，却留下了文件 {r.new}')

    def prompt_before(self, run, name):
        """向导问 name 这一格之前的那一段输出（上一次输入之后到这次输入之前）。"""
        self.assertIn(name, run.fired, f'向导没问到 {name} 这一格。终端输出：\n{run.text[-1500:]}')
        return run.prompts[run.fired.index(name)]

    def first_spot(self, text, patterns):
        """这几条正则在 text 里最早出现的位置；都没出现回 -1。"""
        hits = [m.start() for p in patterns for m in [re.search(p, text, re.I | re.S)] if m]
        return min(hits) if hits else -1

    def tail(self, text):
        """体检和“下一步”两段里有内容的行：讲依赖、体检，或提到斜杠命令的；去掉路径、空白和数字。"""
        lines = [l.replace(str(self.base), '<PATH>') for l in text.splitlines() if l.strip() and (SLASH.search(l) or HEALTH.search(l))]
        return squash(''.join(lines))

    def cred_files(self, secret):
        return files_with(secret, *(self.base / d for d in ('home', 'inst', 'play', 'tmp')))

    def assert_secret_stored_quietly(self, r, secret, why=''):
        """约定 7 的文件这一半：存凭据的文件都在，权限 0600，没有一份是日志；输出里也没有凭据明文。"""
        self.assertNotIn(secret, r.text, f'{why}凭据明文出现在输出里')
        hits = self.cred_files(secret)
        self.assertTrue(hits, f'{why}实例和家目录里找不到存这份凭据的文件')
        self.assertEqual([str(p) for p, mode in hits if mode & 0o077], [], f'{why}存凭据的文件不止自己能读：{hits}')
        self.assertEqual([str(p) for p, _ in hits if is_log(p)], [], f'{why}凭据写进了日志：{hits}')

    def stub_scaffold(self, body, keep_real=False):
        real = self.repo / 'scripts' / 'scaffold.py'
        if keep_real: shutil.copy2(real, self.repo / 'scripts' / 'scaffold_real.py')
        text = body.replace('__PY__', sys.executable).replace('__FX__', repr(str(self.fx))).replace('__REAL__', repr(str(self.repo / 'scripts' / 'scaffold_real.py')))
        real.write_text(text, encoding='utf-8'); real.chmod(0o755)

    # ---- 约定 1：入口 ----
    def test_answers_mode_builds_a_complete_instance(self):
        """约定 1、2⑤：python3 scripts/setup.py --answers <JSON 文件> 不问一句话建完一个实例；config.json 就是填的那些值；
        实例是这份检出的 scripts/scaffold.py 生成的（生成记录里的来源仓库和提交号对得上）。"""
        a = self.answers()
        r = self.run_answers(a)
        self.assertEqual(r.rc, 0, r.text)
        inst = self.the_instance(r)
        cfg = self.config(inst)
        for k in ('name', 'owner_name', 'owner_open_id', 'bot_open_id', 'language'): self.assertEqual(cfg.get(k), a[k], f'config.json 的 {k}')
        self.assertTrue(cfg['channels']['feishu'].get('enabled', True), '选了飞书，飞书渠道要开着')
        self.assertFalse(cfg['channels']['wecom'].get('enabled', False), '没选企微，企微渠道要关着')
        meta = json.loads((inst / 'yonty-bot.json').read_text(encoding='utf-8'))
        self.assertEqual(os.path.realpath(str(meta.get('source'))), os.path.realpath(str(self.repo)), '生成记录里的来源仓库')
        head = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], capture_output=True, text=True, env=self.env(), timeout=60).stdout.strip()
        self.assertEqual(meta.get('commit'), head, '生成记录里的提交号')

    def test_interactive_and_answers_modes_walk_the_same_steps_in_both_languages(self):
        """约定 1、2、8：交互式（伪终端里逐个提示喂答案）和 --answers 走同一套步骤：生成的 config.json 相同，体检和下一步两段输出相同；
        zh、en 各跑一遍：选了英文，答完语言之后就没有中文（问语言那一句在选之前，跟系统走，不算），两种语言问的提示一一对应。
        步骤按约定的顺序出现：先问语言，再列出各家、选主控智能体，然后选 IM、填凭据，最后才是生成、体检、下一步。"""
        got = {}
        for lang in ('zh', 'en'):
            tty = self.pty_run(self.script(lang=lang, instance=str(self.base / 'inst' / f'bot-{lang}-tty')))
            self.assertEqual(tty.rc, 0, tty.text)
            r = self.run_answers(self.answers(language=lang, instance=str(self.base / 'inst' / f'bot-{lang}-json')))
            self.assertEqual(r.rc, 0, r.text)
            self.assertEqual(self.config(self.the_instance(tty)), self.config(self.the_instance(r)), f'{lang}：两种模式生成的 config.json 不一样')
            got[lang] = (tty, r)
        for lang in ('zh', 'en'):   # ⑥⑦ 两段（讲依赖、体检、斜杠命令的行）两种模式逐字相同
            self.assertEqual(self.tail(got[lang][0].step5on), self.tail(got[lang][1].text), f'{lang}：交互式的最后一段和 --answers 的输出不一样')
        for text in (got['en'][0].after_first, got['en'][1].text):   # 交互式里问语言的那一句在选之前，不算
            self.assertIsNone(CJK.search(text), '选了英文，输出里还有中文：\n' + text[-1500:])
        self.assertIsNotNone(CJK.search(got['zh'][1].text), '选了中文，输出里得有中文')
        zh, en = got['zh'][0], got['en'][0]
        self.assertEqual([f for f in zh.fired if f != '?'], [f for f in en.fired if f != '?'], '两种语言问的提示不一一对应')
        first = self.prompt_before(zh, 'lang')   # 第一步问的该是语言（zh、en 都列出来）
        self.assertTrue(found(r'\bzh\b', first) and found(r'\ben\b', first), first[-800:])
        listing = self.prompt_before(zh, 'agent')   # 选主控之前先把每一家列出来
        for n in AGENTS: self.assertTrue(found(agent_re(n), listing), f'选主控之前没把 {n} 列出来。\n{listing[-1200:]}')
        self.assertTrue(found(IM_RE, self.prompt_before(zh, 'im')), '选完主控智能体才问 IM')
        self.assertTrue(found(CRED_RE, self.prompt_before(zh, 'appid' if 'appid' in zh.fired else 'secret')), '选完 IM 才填凭据')
        final = zh.step5on
        i5 = self.first_spot(final, [re.escape(str(self.base / 'inst' / 'bot-zh-tty')), r'生成|实例|created|generated'])
        i6 = self.first_spot(final, [r'\bbwrap\b', r'体检|依赖|health|dependenc'])
        i7 = self.first_spot(final, [SLASH.pattern])
        self.assertTrue(0 <= i5 < i6 < i7, f'最后该是 生成（{i5}）→ 体检（{i6}）→ 下一步（{i7}）。输出：\n{final[-1500:]}')

    # ---- 约定 2：步骤 ----
    def test_detection_lists_every_family_and_why_it_cannot_be_used(self):
        """约定 2②、9：五家都列出来；装了没登录的说没登录，没装的说没装；装了的程序向导真的去问过它（假程序收到只读的探测调用）。"""
        r = self.run_answers(self.answers())
        self.assertEqual(r.rc, 0, r.text)
        for n in AGENTS: self.assert_line(r.text, agent_re(n), why=f'没列出 {n}：')
        self.assert_line(r.text, agent_re('devin'), LOGIN_RE, why='Devin 装了没登录，原因该是没登录：')
        for n in ('agy', 'pi', 'zcode'): self.assert_line(r.text, agent_re(n), MISSING_RE, why=f'{n} 没装，原因该是没装：')
        self.assertEqual({c['prog'] for c in r.calls} & set(BINS.values()), {'claude', 'devin'}, '装了的程序都该被探测过，没装的不会被调用')

    def test_only_usable_agents_can_be_the_coordinator(self):
        """约定 2③：主控只能选能用的。--answers 里选了没登录的 Devin 或没装的 ZCode：不建实例、不偷偷换成别的、说清为什么和怎么办、退出码非 0。
        交互式里选了不能用的：退回来重选，不退出；改选能用的之后建完，实例记的主控是改选的那个。"""
        for name, why in (('devin', LOGIN_RE), ('zcode', MISSING_RE)):
            with self.subTest(agent=name):
                r = self.run_answers(self.answers(agent=name))
                self.assertNotEqual(r.rc, 0, r.text)
                self.assert_line(r.text, agent_re(name), why, why='该说清为什么不能选：')
                self.assert_line(r.text, HOWTO_RE, why='该说清怎么办：')
                self.nothing_left(r, f'选了不能用的 {name}')   # 不许偷偷换一个人把实例建起来
        sc = self.script(agent=['devin', 'claude'])
        tty = self.pty_run(sc)
        self.assertEqual(tty.rc, 0, tty.text)
        self.assertEqual([sc.count(n) for n in ('lang', 'agent', 'im')], [1, 2, 1], f'选了不能用的该只把主控这一格重问一遍。输出：\n{tty.text[-1500:]}')
        self.assert_line(tty.text, agent_re('devin'), LOGIN_RE, why='退回来的时候该说原因：')
        self.assert_coordinator(self.the_instance(tty), 'claude')

    def test_coordinator_choice_is_recorded_in_the_instance(self):
        """约定 2③：选谁是主控，实例就说主控是谁；装了、登录了、能列模型的 Devin 和 Antigravity 也算能用、也选得上。"""
        self.install('agy'); self.login('devin', 'agy')
        for name in ('claude', 'devin', 'agy'):
            with self.subTest(agent=name):
                r = self.run_answers(self.answers(agent=name, instance=str(self.base / 'inst' / name)))
                self.assertEqual(r.rc, 0, r.text)
                self.assert_coordinator(self.the_instance(r), name)

    def test_generation_is_done_by_scripts_scaffold_py(self):
        """约定 2⑤、4、5：把副本里的 scripts/scaffold.py 换成一个只会记参数、故意失败的假货：向导得去调它（实例目录当第一个参数），
        把它说的原因告诉用户、说清怎么办、退出码非 0，不留任何东西。"""
        self.stub_scaffold(STUB_FAIL)
        target = self.base / 'inst' / 'bot'
        r = self.run_answers(self.answers(instance=str(target)))
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn('SCAFFOLD-STUB-REFUSED', r.text, 'scaffold 说的原因该给用户看：\n' + r.text[-1500:])
        self.assert_line(r.text, HOWTO_RE, why='生成失败该说清怎么办：')
        self.nothing_left(r, '生成这一步失败')
        calls = [json.loads(l) for l in (self.fx / 'scaffold.json').read_text(encoding='utf-8').splitlines()] if (self.fx / 'scaffold.json').exists() else []
        self.assertEqual(len(calls), 1, '向导该调 scripts/scaffold.py，而且只调一次')
        self.assertTrue(calls and calls[0]['argv'] and os.path.isabs(calls[0]['argv'][0]) and str(self.base) in calls[0]['argv'][0],
                        f'scaffold 的第一个参数该是正在建的实例目录（先建在临时目录里再挪过去也行）：{calls}')

    def test_health_check_names_a_missing_dependency_and_how_to_install_it(self):
        """约定 2⑥、4：体检用的是 /status 那份依赖清单：PATH 上没有 bwrap 时点名它、带上清单里的装法，并且不因此退出，
        下一步照常打印（实例在体检之前已经建完）；依赖齐全时不提它。"""
        (self.bin / 'bwrap').unlink()
        r = self.run_answers(self.answers(instance=str(self.base / 'inst' / 'thin')))
        self.assert_line(r.text, r'\bbwrap\b', why='体检该点名缺的 bwrap：')
        self.assert_line(r.text, r'bubblewrap', why='体检该带上清单里的装法：')
        self.assertGreaterEqual(len({m.group(0).lower() for m in SLASH.finditer(r.text)}), 3, f'体检不过也该接着打印下一步。输出末尾：\n{r.text[-1200:]}')
        self.assert_complete(self.base / 'inst' / 'thin', '体检在生成之后，实例该已经建完')
        self.tool('bwrap', RECORDER)   # 依赖放回去再跑一遍
        self.assertNotIn('bubblewrap', self.run_answers(self.answers(instance=str(self.base / 'inst' / 'full'))).text, '依赖齐全就别提装法')

    def test_next_steps_say_what_to_send_and_three_commands(self):
        """约定 2⑦：最后打印下一步：去 IM 里给机器人发什么（有一行既提到所选的 IM 又提到发什么），以及常用的命令，至少三条斜杠命令。"""
        r = self.run_answers(self.answers())
        self.assertEqual(r.rc, 0, r.text)
        self.assert_line(r.text, IM_RE, SEND_RE, why='该告诉用户去 IM 里发什么：')
        cmds = {m.group(0).lower() for m in SLASH.finditer(r.text)}
        self.assertGreaterEqual(len(cmds), 3, f'常用的命令该有三条，现在只有 {sorted(cmds)}。输出末尾：\n{r.text[-1200:]}')

    def test_language_defaults_to_the_system_locale(self):
        """约定 2①、8：答案里不写 language 时跟系统 locale（LANG/LC_ALL）：zh_CN 是中文、en_US 是英文（输出里没有中文）；
        既不是中文也不是英文环境（C）时落在这两种里的一种，输出跟实例语言一致。交互式里在语言提示上直接回车也是取这个缺省。"""
        for loc, want in (('zh_CN.UTF-8', 'zh'), ('en_US.UTF-8', 'en'), ('C', None)):
            with self.subTest(locale=loc):
                r = self.run_answers(self.answers(language=None, instance=str(self.base / 'inst' / loc.split('.')[0])), locale=loc)
                self.assertEqual(r.rc, 0, r.text)
                lang = self.config(self.the_instance(r)).get('language')
                self.assertIn(lang, ('zh', 'en'), '实例语言只能是 zh 或 en')
                if want: self.assertEqual(lang, want)
                self.assertEqual(bool(CJK.search(r.text)), lang == 'zh', '输出语言该跟实例语言一致')
        sc = self.script(lang='')
        tty = self.pty_run(sc, locale='en_US.UTF-8', interrupt=lambda s, p: s.count('lang') >= 1)   # 语言提示上回车，下一格出来就打断
        self.assertGreater(len(tty.prompts), 1, tty.text)
        self.assertIsNone(CJK.search(tty.prompts[1]), f'系统是英文环境，回车取缺省之后该还是英文：\n{tty.prompts[1][-600:]}')
        self.nothing_left(tty, '打断向导')

    # ---- 约定 3：只检测，不替用户登录 ----
    def test_wizard_never_logs_in_for_the_user(self):
        """约定 3：五家都装了、都没登录。向导只做只读的探测：假程序收到的调用里没有一条是登录、登出、起会话的命令，也没有不带参数直接起程序的；
        没登录的每一家都告诉用户自己去终端跑哪条命令（一行里既有这家的名字又有登录）。没有能用的，就不建实例、退出码非 0。"""
        self.install('agy', 'pi', 'zcode'); self.logout('claude')   # 五家都装了，都没登录
        r = self.run_answers(self.answers())
        self.assertNotEqual(r.rc, 0, r.text)
        progs = set(BINS.values())
        bad = [x for c in r.calls if c['prog'] in progs for x in [login_like(c['argv'])] if x]
        self.assertEqual(bad, [], f'向导替用户起了会登录或起会话的命令：{bad}')
        self.assertEqual({c['prog'] for c in r.calls} & progs, progs, '装了的每一家都该被探测过')
        for n in ('claude', 'agy', 'devin'): self.assert_line(r.text, agent_re(n), LOGIN_RE, why=f'该告诉用户 {n} 自己怎么登录：')
        self.assert_line(r.text, HOWTO_RE, why='该说清怎么办：')
        self.nothing_left(r, '一家都不可用')

    def test_login_state_is_read_from_the_fake_programs_on_every_run(self):
        """约定 3、9：登录状态以每次运行时假程序的回答为准，不拿上一次的结果凑数：Devin 没登录时选它不行；登录之后就行；再退出又不行。"""
        r = self.run_answers(self.answers(agent='devin'))
        self.assertNotEqual(r.rc, 0, r.text); self.nothing_left(r, 'Devin 没登录')
        self.assert_line(r.text, agent_re('devin'), LOGIN_RE, why='该说清是没登录：')
        self.login('devin')
        r = self.run_answers(self.answers(agent='devin'))
        self.assertEqual(r.rc, 0, r.text)
        self.assert_coordinator(self.the_instance(r), 'devin')
        self.logout('devin')
        r = self.run_answers(self.answers(agent='devin'))
        self.assertNotEqual(r.rc, 0, r.text)
        self.assert_line(r.text, agent_re('devin'), LOGIN_RE, why='Devin 又退出了，这次也该说没登录：')

    # ---- 约定 4：失败 ----
    def test_failed_im_credentials_explain_and_leave_nothing_behind(self):
        """约定 4、5：IM 校验没过（假校验函数回绝）：说清为什么（把校验说的原因告诉用户）和怎么办，退出码非 0，不建实例、不留文件。"""
        (self.fx / 'im.plan').write_text('fail:ACC-IM-REASON-7f3a\n', encoding='utf-8')
        r = self.run_answers(self.answers())
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertTrue(r.im, '凭据没有交给 IM 校验')
        self.assertIn('ACC-IM-REASON-7f3a', r.text, '校验说的原因该告诉用户：\n' + r.text[-1500:])
        self.assert_line(r.text, HOWTO_RE, why='该说清怎么办：')
        self.nothing_left(r, '凭据校验没过')

    def test_interactive_retry_only_redoes_the_failed_step(self):
        """约定 4：交互式里凭据填错一次：说清为什么和怎么办之后回到这一格重新问，不退出；改对之后建完，实例里存的是改对的那份。
        语言、主控、IM 这几步不重问。"""
        sc = self.script(secret=[self.bad_secret, self.app_secret])
        tty = self.pty_run(sc)
        self.assertEqual(tty.rc, 0, tty.text)
        self.assertEqual(len(tty.im), 2, f'校验该是错一次、对一次。终端输出：\n{tty.text[-1500:]}')
        self.assertIn(self.bad_secret, im_values(tty.im[0])); self.assertIn(self.app_secret, im_values(tty.im[1]))
        self.assertEqual([sc.count(n) for n in ('lang', 'agent', 'im')], [1, 1, 1], '只重试失败的这一格')
        self.assertIn('wrong credential', tty.text, '该说清为什么退回来')
        self.assert_line(tty.text, HOWTO_RE, why='该说清怎么办：')
        inst = self.the_instance(tty)
        self.assertTrue(self.cred_files(self.app_secret), '存的是改对的那份')
        self.assertEqual(self.cred_files(self.bad_secret), [], '填错的那份不该存下来')

    # ---- 约定 5：中途退出 ----
    def test_ctrl_c_at_a_prompt_leaves_nothing_and_the_next_run_starts_over(self):
        """约定 5：在问语言、问 IM、问密钥的时候按 Ctrl-C：向导就此退出（退出码非 0），不吐调用栈，别处不多一个文件；
        之后再跑一次能从头建完。"""
        at = {'语言': lambda s, p: True, 'IM': lambda s, p: s.phase == 2, '密钥': lambda s, p: bool(found(SECRET_RE, p))}
        for name, when in at.items():
            with self.subTest(at=name):
                tty = self.pty_run(self.script(), interrupt=when)
                self.assertNotEqual(tty.rc, 0, tty.text)
                self.assertNotIn('Traceback', tty.text, 'Ctrl-C 不该吐调用栈')
                self.nothing_left(tty, f'在问{name}的时候按了 Ctrl-C')
        r = self.run_answers(self.answers())
        self.assertEqual(r.rc, 0, r.text)
        self.the_instance(r)

    def test_ctrl_c_while_generating_leaves_no_half_built_instance(self):
        """约定 5：生成到一半按 Ctrl-C：要么没建、要么建完，不许留半个实例，也不许留临时的半成品目录；向导起的 scaffold 不许成了没人管的进程；
        之后重跑一次能从头建完。夹具把副本里的 scaffold.py 换成假的：先往它拿到的目录写半截文件、报到，等 4 秒，没被打断才转去跑真的。"""
        self.stub_scaffold(STUB_SLOW, keep_real=True)
        target = self.base / 'inst' / 'bot'
        p = self.start(['--answers', str(self.write_answers(self.answers(instance=str(target))))])
        self.wait_file(self.fx / 'scaffold.started')
        stub = json.loads((self.fx / 'scaffold.json').read_text(encoding='utf-8').splitlines()[-1])['pid']
        self.addCleanup(self.kill_if_alive, stub)
        os.killpg(p.pid, signal.SIGINT)
        r = self.finish(p)
        end = time.time() + 60
        while time.time() < end:
            try: os.kill(stub, 0)
            except ProcessLookupError: break
            time.sleep(0.1)
        else:
            self.fail('向导退出了，它起的 scaffold 还在跑')
        self.assertEqual([x for x in r.new if not x.startswith('inst/bot/')], [], f'中断之后别处留了文件。输出末尾：\n{r.text[-1200:]}')
        if target.exists() and entries(target): self.assert_complete(target, 'Ctrl-C 之后留了个建了一半的实例')
        shutil.copy2(self.repo / 'scripts' / 'scaffold_real.py', self.repo / 'scripts' / 'scaffold.py')
        again = self.run_answers(self.answers(instance=str(target)))
        self.assertEqual(again.rc, 0, again.text)
        self.assert_complete(target, '重跑一次该从头建完')

    # ---- 约定 6：重跑 ----
    def test_rerun_keeps_unchanged_values_and_rewrites_no_credentials(self):
        """约定 6：在已有实例上再跑：没写的答案取现值；改了名字只改名字这一项；凭据文件原样保留、不重写（inode 和时间都不变）、还是 0600；
        把一模一样的答案再交一遍也不重写。"""
        first = self.run_answers(self.answers())
        self.assertEqual(first.rc, 0, first.text)
        inst = self.the_instance(first)
        self.assert_secret_stored_quietly(first, self.app_secret)
        before_cfg = self.config(inst)
        keep = sorted((str(p), sig(p)) for p, _ in self.cred_files(self.app_secret))
        second = self.run_answers(dict(instance=str(inst), name='AccBot2'))
        self.assertEqual(second.rc, 0, second.text)
        self.assertEqual(self.config(inst), dict(before_cfg, name='AccBot2'), '只该改名字这一项')
        third = self.run_answers(self.answers(instance=str(inst), name='AccBot2'))
        self.assertEqual(third.rc, 0, third.text)
        self.assertEqual(self.config(inst), dict(before_cfg, name='AccBot2'), '答案没变，配置也不该变')
        self.assertEqual(sorted((str(p), sig(p)) for p, _ in self.cred_files(self.app_secret)), keep, '凭据文件该原样保留、不重写')

    def test_interactive_rerun_accepts_current_values_by_pressing_enter(self):
        """约定 6：已有实例上交互式重跑：每一格直接回车就是保留现值，实例配置和凭据文件一个字不变、不重写。"""
        first = self.run_answers(self.answers())
        self.assertEqual(first.rc, 0, first.text)
        inst = self.the_instance(first)
        before_cfg, keep = self.config(inst), sorted((str(p), sig(p)) for p, _ in self.cred_files(self.app_secret))
        tty = self.pty_run(self.script(keep=True))
        self.assertEqual(tty.rc, 0, tty.text)
        self.assertEqual(self.config(inst), before_cfg, '一路回车不该改任何一项')
        self.assertEqual(sorted((str(p), sig(p)) for p, _ in self.cred_files(self.app_secret)), keep, '一路回车凭据文件不该重写')

    # ---- 约定 7：凭据 ----
    def test_secret_input_is_not_echoed_on_the_terminal(self):
        """约定 7：交互式里输入的密钥不回显：伪终端上打进去的密钥一个字都不能出现在终端输出里（别的回答回显不回显不管）；
        --answers 那次的输出里也没有。飞书、企微各来一遍。"""
        for im, secret in (('feishu', self.app_secret), ('wecom', self.wecom_secret)):
            with self.subTest(im=im):
                sc = self.script(im=im, instance=str(self.base / 'inst' / f'echo-{im}'))
                tty = self.pty_run(sc, interrupt=lambda s, p: s.count('secret') >= 1 and any(secret in im_values(c) for c in self.im_log()))
                self.assertEqual(sc.inputs.count(secret), 1, f'密钥该在密钥提示上打进去一次。终端输出：\n{tty.text[-1500:]}')
                self.assertTrue(any(secret in im_values(c) for c in tty.im), '打进去的密钥该交给了 IM 校验')
                self.assertNotIn(secret, tty.text, '密钥回显了')
        r = self.run_answers(self.answers(instance=str(self.base / 'inst' / 'quiet')))
        self.assertNotIn(self.app_secret, r.text); self.assertNotIn(self.wecom_secret, r.text)

    def test_credentials_live_only_in_0600_files_and_never_in_logs(self):
        """约定 7：填进去的凭据确实存下来了（实例或家目录里有文件存着它），存它的文件权限都是 0600，没有一份是日志；输出里没有明文。
        飞书、企微各来一遍，选了的渠道开着、没选的关着。"""
        for im, secret in (('feishu', self.app_secret), ('wecom', self.wecom_secret)):
            with self.subTest(im=im):
                r = self.run_answers(self.answers(im=im, instance=str(self.base / 'inst' / f'mode-{im}')))
                self.assertEqual(r.rc, 0, r.text)
                on = self.config(self.the_instance(r))['channels']
                self.assertTrue(on[im].get('enabled', im == 'feishu'), f'选了 {im}，这个渠道要开着')
                other = 'wecom' if im == 'feishu' else 'feishu'
                self.assertFalse(on[other].get('enabled', other == 'feishu'), '没选的那个渠道要关着')
                self.assert_secret_stored_quietly(r, secret, why=f'{im}：')

    def test_error_messages_never_show_the_credential(self):
        """约定 7：IM 校验回的原因里带着凭据明文时，向导打印报错之前要把它遮掉：原因的其余部分照常说，明文不出现。"""
        (self.fx / 'im.plan').write_text(f'fail:IM said no ({self.app_secret}) ACC-IM-REASON-c0de\n', encoding='utf-8')
        r = self.run_answers(self.answers())
        self.assertNotEqual(r.rc, 0, r.text)
        self.assertIn('ACC-IM-REASON-c0de', r.text, '原因的其余部分该照常告诉用户')
        self.assertNotIn(self.app_secret, r.text, '校验回的原因里有凭据明文，打印前该遮掉')
        self.nothing_left(r, '凭据校验没过')

    # ---- 约定 9：注入 ----
    def test_injected_im_checker_receives_what_the_user_typed(self):
        """约定 9：飞书、企微的凭据校验走注入的那个本地假函数：用户填的 IM 和凭据原样交给它，它放行向导才往下建实例。"""
        for im, ident, secret in (('feishu', self.app_id, self.app_secret), ('wecom', self.bot_id, self.wecom_secret)):
            with self.subTest(im=im):
                r = self.run_answers(self.answers(im=im, instance=str(self.base / 'inst' / f'inject-{im}')))
                self.assertEqual(r.rc, 0, r.text)
                self.assertTrue(r.im, '没有调用注入的 IM 校验函数')
                vals = [v for c in r.im for v in im_values(c)]
                for v in (secret, ident, im): self.assertIn(v, vals, f'{v!r} 没交给校验函数')
                self.the_instance(r)

    # ----（约定 5 的延伸）----
    def test_wizard_leaves_the_source_checkout_clean(self):
        """（约定 5 的延伸）向导跑完，源码检出里不多出一个文件：/upgrade 要求源码仓库没有没提交的改动，探测缓存一类的文件写进检出，以后的升级就会被拒。"""
        r = self.run_answers(self.answers())
        self.assertEqual(r.rc, 0, r.text)
        st = subprocess.run(['git', '-C', str(self.repo), 'status', '--porcelain', '--ignored'], capture_output=True, text=True, env=self.env(), timeout=60)
        left = [l for l in st.stdout.splitlines() if '__pycache__' not in l]
        self.assertEqual(left, [], f'向导往源码检出里写了东西：{left}')


if __name__ == '__main__':
    unittest.main()
