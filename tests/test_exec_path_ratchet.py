"""按 PATH 名字找程序的存量登记：只许减，不许增。

Input:  app/**/*.py 的 AST（含 app/hooks/）、app/hooks/*.sh
Output: unittest 结果
Pos:    棘轮，外加一条外壳脚本的行为测试。起外部程序只认绝对真实路径：按名字起的，PATH 里有空项、点号或相对项时跑的是
        工作区里的假程序；PATH 里有用户可写的目录（服务把 ~/.local/bin 排最前）时跑的是别人放进去的假程序。
        出过两次：#135 的 agy 钩子外壳从 PATH 取 timeout；#145 的自动发现把 PATH 里的相对项当真。
        入口只有一个：app/agents.py 的 _exe(名字)——PATH 只认绝对项，返回真实路径；智能体的程序经 profile() 拿到并写进 conf["bin"]。
        三类写法只许在 LEGACY 登记过的位置出现，每条登记写一句为什么留着：
        - which：shutil.which 的任何引用（调用、起别名、默认参数、from import 都算），distutils 的 find_executable 同样；
        - spawn：直接起子进程的调用，程序参数静态看不出是绝对路径——裸名字面量、变量、拼接都算；["/bin/sh", "-c", "字面量"]
          里内层 shell 找的第一个词也按程序算；
        - path：读写 PATH 环境变量（自己按 PATH 找程序的前提）。
        看不见的范围（靠评审兜）：经本项目的包装函数（updates.run、tk.git、upgrade.sh）传进去的程序名；sh -c 后面不是字面量的
        命令串；动态拿到的模块对象（getattr、importlib）。包装函数自己那一处登记在 LEGACY 里。
"""
import ast
import collections
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 直接起子进程的调用：限定名 -> 程序参数是第几个位置参数
SPAWN_ARG = {
    'subprocess.run': 0, 'subprocess.Popen': 0, 'subprocess.call': 0, 'subprocess.check_call': 0, 'subprocess.check_output': 0,
    'subprocess.getoutput': 0, 'subprocess.getstatusoutput': 0,
    'os.system': 0, 'os.popen': 0,
    'os.execv': 0, 'os.execve': 0, 'os.execl': 0, 'os.execle': 0, 'os.execvp': 0, 'os.execlp': 0, 'os.execvpe': 0, 'os.execlpe': 0,
    'os.spawnv': 1, 'os.spawnve': 1, 'os.spawnl': 1, 'os.spawnle': 1, 'os.spawnvp': 1, 'os.spawnvpe': 1, 'os.spawnlp': 1, 'os.spawnlpe': 1,
    'os.posix_spawn': 0, 'os.posix_spawnp': 0,
    'asyncio.create_subprocess_exec': 0, 'asyncio.create_subprocess_shell': 0,
    'pty.spawn': 0,
}
# 整串交给 /bin/sh 的调用：程序是命令串的第一个词（subprocess 的调用另看 shell=True）
SHELL_STRING = {'subprocess.getoutput', 'subprocess.getstatusoutput', 'os.system', 'os.popen', 'asyncio.create_subprocess_shell'}
LOOKUP_ATTRS = {'which', 'find_executable'}
LOOKUP_CALLS = {'shutil.which', 'distutils.spawn.find_executable'}
PATH_CALLS = {'os.getenv', 'os.environ.get', 'os.environ.pop', 'os.environ.setdefault'}
# 字面量列表以它们开头时，真正经 PATH 找的是列表里的下一个程序：sh 类看 -c（含 -lc 这样的合并写法）后面的命令串，env 看后面的程序名
SHELL_HEADS = {'sh', 'bash', 'dash', 'zsh', 'ksh'}
SHELL_C = re.compile(r'-[a-zA-Z]*c')
ENV_ASSIGN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*=\S*')
ENTRY = 'app/agents.py 的 _exe(名字)'


def _bindings(tree):
    """名字 -> 限定名。认 import subprocess as sp、from os import environ、from subprocess import run as r、environ = os.environ、run = subprocess.run。"""
    b = {}
    def qual(node):
        if isinstance(node, ast.Name): return b.get(node.id, '')
        if isinstance(node, ast.Attribute):
            base = qual(node.value)
            return base + '.' + node.attr if base else ''
        return ''
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names: b[a.asname or a.name.split('.')[0]] = a.name if a.asname else a.name.split('.')[0]
        elif isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names: b[a.asname or a.name] = n.module + '.' + a.name
        elif isinstance(n, ast.Assign):
            names = n.targets[0].elts if isinstance(n.targets[0], ast.Tuple) else [n.targets[0]]   # run, Popen = subprocess.run, subprocess.Popen 也认
            vals = n.value.elts if isinstance(n.value, ast.Tuple) else [n.value]
            if len(names) == len(vals):
                for t, v in zip(names, vals):
                    q = qual(v)
                    if isinstance(t, ast.Name) and q: b[t.id] = q
    return b


def _scopes(tree):
    """每个节点所在的作用域链：模块、类、函数（含嵌套）、lambda。"""
    out = {tree: []}
    def rec(node):
        for c in ast.iter_child_nodes(node):
            name = c.name if isinstance(c, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) else '<lambda>' if isinstance(c, ast.Lambda) else ''
            out[c] = out[node] + [name] if name else out[node]
            rec(c)
    rec(tree)
    return out


def _first(text):
    words = text.split()
    return words[0] if words else ''


def _head(e, bind, seg):
    """程序参数的头。静态认得出的绝对路径只有四种：以 / 开头的字面量、sys.executable、以它们开头的列表或元组、加法的左端。
    其余按名字起（bare）或看不出（unknown）。"""
    if isinstance(e, ast.Constant) and isinstance(e.value, str): return ('abs' if e.value.startswith('/') else 'bare'), e.value
    if isinstance(e, (ast.List, ast.Tuple)) and e.elts: return _head(e.elts[0], bind, seg)
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add): return _head(e.left, bind, seg)
    if _qualified(e, bind) == 'sys.executable': return 'abs', 'sys.executable'
    return 'unknown', seg(e)


def _qualified(node, bind):
    """Name 或 a.b.c 形式的属性链 -> 限定名（经别名表）；认不出返回空串。"""
    if isinstance(node, ast.Name): return bind.get(node.id, '')
    if isinstance(node, ast.Attribute) and isinstance(node.value, (ast.Name, ast.Attribute)):
        base = _qualified(node.value, bind)
        return base + '.' + node.attr if base else ''
    return ''


def _program(call, name, bind, seg):
    """这次调用拿什么当程序：('abs', 不用报) / ('bare', 裸名字面量) / ('unknown', 看不出的写法)。"""
    i = SPAWN_ARG[name]
    arg = call.args[i] if len(call.args) > i else next((k.value for k in call.keywords if k.arg == 'args'), None)
    if arg is None: return 'abs', ''
    shell = name in SHELL_STRING or any(k.arg == 'shell' and isinstance(k.value, ast.Constant) and k.value.value is True for k in call.keywords)
    if shell and isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        first = _first(arg.value)
        return ('abs' if first.startswith('/') else 'bare'), first
    kind, text = _head(arg, bind, seg)
    if kind == 'abs' and not shell and isinstance(arg, (ast.List, ast.Tuple)) and isinstance(arg.elts[0], ast.Constant) and isinstance(arg.elts[0].value, str):
        rest = _words(arg.elts[1:])
        head = os.path.basename(arg.elts[0].value)
        if head in SHELL_HEADS:
            # ["/bin/sh", "-c", "字面量"]：内层 shell 找的第一个词也按程序算；-c 后面不是字面量就看不出
            if not rest: return 'unknown', seg(arg)
            for n, w in enumerate(rest[:-1]):
                if SHELL_C.fullmatch(w): return ('abs' if _first(rest[n + 1]).startswith('/') else 'bare'), _first(rest[n + 1])
            return 'abs', arg.elts[0].value
        if head == 'env':   # ["/usr/bin/env", "-i", "HOME=/x", "python3", …]：env 后面第一个不是选项、不是 VAR=值 的词才是程序
            for w in rest:
                if w.startswith('-') or ENV_ASSIGN.fullmatch(w): continue
                return ('abs' if w.startswith('/') else 'bare'), w
            return 'unknown', seg(arg)
    return kind, text


def _words(elts):
    """列表里剩下的元素都是字符串字面量时返回它们，否则返回空列表（有变量就看不出）。"""
    return [w.value for w in elts] if all(isinstance(w, ast.Constant) and isinstance(w.value, str) for w in elts) else []


def scan_source(src, rel='<memory>'):
    """一份源码里的全部发现：[(文件, 作用域, 类别, 写法, 行号, 一句话)]。"""
    tree = ast.parse(src)
    bind, scope = _bindings(tree), _scopes(tree)
    seg = lambda n: ' '.join((ast.get_source_segment(src, n) or ast.unparse(n)).split())
    out, called = [], set()
    def add(node, kind, text, why): out.append((rel, '.'.join(scope[node]) or '<module>', kind, text, node.lineno, why))
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call): continue
        q = _qualified(n.func, bind)
        if isinstance(n.func, ast.Attribute) and n.func.attr in LOOKUP_ATTRS or q in LOOKUP_CALLS:
            add(n, 'which', seg(n), '按名字在 PATH 里找程序'); called.add(id(n.func))
        elif q in SPAWN_ARG:
            kind, text = _program(n, q, bind, seg)
            if kind != 'abs': add(n, 'spawn', text, '以裸程序名起子进程' if kind == 'bare' else '起子进程的程序看不出是不是绝对路径')
        if q in PATH_CALLS and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == 'PATH':
            add(n, 'path', seg(n), '读 PATH')
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr in LOOKUP_ATTRS and id(n) not in called:
            add(n, 'which', seg(n), '按名字在 PATH 里找程序')
        elif isinstance(n, ast.ImportFrom) and n.module in {'shutil', 'distutils.spawn'} and any(a.name in LOOKUP_ATTRS or a.name == '*' for a in n.names):
            add(n, 'which', seg(n), '按名字在 PATH 里找程序')
        elif isinstance(n, ast.Subscript) and _qualified(n.value, bind) == 'os.environ' and isinstance(n.slice, ast.Constant) and n.slice.value == 'PATH':
            add(n, 'path', seg(n), '读写 PATH')
    return out


def scan_app():
    """app/**/*.py（含 app/hooks/）现在的全部发现：Counter({(文件, 作用域, 类别, 写法): 处数})，外加每条的位置。"""
    found, where = collections.Counter(), {}
    for p in sorted((ROOT / 'app').rglob('*.py')):
        for rel, fn, kind, text, line, why in scan_source(p.read_text(encoding='utf-8'), p.relative_to(ROOT).as_posix()):
            found[(rel, fn, kind, text)] += 1
            where.setdefault((rel, fn, kind, text), (line, why))
    return found, where


def _show(key, line=0, why=''):
    rel, fn, kind, text = key
    return f'{rel}' + (f':{line}' if line else '') + f' {fn}: {kind} {text}' + (f' —— {why}' if why else '')


# ---------- 登记表 ----------
# 理由相同的引用这几句，需要时后面补这一处的具体情况
BY_NAME = '按名字起：PATH 由 scaffold 固定成绝对目录（没有点号和相对项），但 lark-cli、node、claude 所在的目录排最前，通常是可写的 ~/.local/bin，能写那里的程序就能顶替它。存量，没改'
CLAUDE = 'Claude Code 按名字起是设计：tasks.py 导入时把 updates.py 测过的那一版所在目录排到 PATH 最前（目录可写，同上）。存量，没改'
WRAP = '包装函数，程序由调用方给（调用方里的裸名不在静态看得见的范围）'
BOX = 'box 是沙箱参数，头是 bwrap 的路径（tasks_box._sandbox）；没有沙箱时是空列表，这时按名字起 bash'
BIN = '程序是 bin() 的结果：配置里的 bin 或 _which_secure 找到的，都取了真实路径'
GATE = '只问装没装，不用它的结果去起它；真起 bwrap 的两处在 tasks_box._sandbox、probe_box'
RUN_BWRAP = '查到就拿来当 bwrap 的路径起：PATH 带相对项时会认工作区里的假程序。存量，没改'
HOOK_CMD = '实例护栏的钩子命令（服务写进 claude-settings.json 的 python3 加绝对路径），整串交给 /bin/sh'
PASSED_PY = '解释器由外壳的 $1 传进来；生产命令里是 sys.executable（agents.agy_hook_cmd、devin_hook_cmd），外壳本身见下面的 PATH 投毒测试'

# (文件, 作用域, 类别, 写法) -> (处数, 为什么留着)。处数是同一作用域里同样写法出现几次。
# 只许减：改掉一处就删这一条，COUNT 跟着减；挪了位置或改了写法就改这一条，COUNT 不变。
LEGACY = {
    ('app/actions.py', 'execute', 'spawn', 'script or a["script"]'): (1, '动作表里登记的脚本整串交给 /bin/sh：脚本写在本仓库，不是按名字找的程序'),
    ('app/agent_updates.py', 'run', 'spawn', 'cmd'): (1, WRAP + '；调用方给的是 argv0() 解析出的程序（配置的 bin 或 _which_secure）'),
    ('app/agent_updates.py', 'guard_workspace', 'spawn', 'git'): (2, BY_NAME),
    ('app/agent_updates.py', 'run_group', 'spawn', 'argv'): (1, WRAP + '；探针程序的 argv 由调用方给，头是 argv0() 解析出的程序'),
    ('app/agent_updates.py', 'acp_probe', 'spawn', 'argv'): (1, WRAP + '；同 run_group，头是 argv0() 解析出的程序'),
    ('app/agents.py', '_which_secure', 'path', 'os.environ.get("PATH", "")'): (1, '入口自己：PATH 只认绝对项，返回真实路径'),
    ('app/agents.py', '_cli_meta', 'spawn', 'argv'): (1, WRAP + '；三处调用都拿 self.bin() 当程序'),
    ('app/agents.py', 'ZCode.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'Agy.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'Agy._foreign', 'spawn', 'git'): (1, BY_NAME),
    ('app/agents.py', 'Agy.usage', 'spawn', 'self.bin()'): (1, BIN),
    ('app/agents.py', 'Pi.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'devin_acp', 'spawn', 'cmd'): (1, '程序是启动参数 --bin 传进来的 self.bin()；' + BIN),
    ('app/agents.py', 'Devin.foreign', 'spawn', 'git'): (1, BY_NAME),
    ('app/agents.py', 'Devin.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'Devin.usage', 'spawn', 'self.bin()'): (1, BIN),
    ('app/agents.py', 'summary', 'spawn', 'cmd'): (1, WRAP + '：智能体的命令由适配器的 command() 拼，别家是 bin() 的真实路径，Claude ' + CLAUDE),
    ('app/bridge_ambient.py', 'cc_run', 'spawn', 'cmd'): (1, WRAP + '：两处调用都是 br.base_cmd()；' + CLAUDE),
    ('app/bridge_channels.py', 'lark', 'spawn', 'lark-cli'): (1, BY_NAME),
    ('app/bridge_channels.py', 'wecom_loop', 'spawn', 'node'): (1, BY_NAME),
    ('app/bridge_channels.py', 'feishu_loop', 'spawn', 'lark-cli'): (1, BY_NAME),
    ('app/bridge_channels.py', 'feishu_task_loop', 'spawn', 'lark-cli'): (1, BY_NAME),
    ('app/bridge_perms.py', 'event_loop', 'spawn', 'lark-cli'): (1, BY_NAME),
    ('app/bridge_turns.py', 'stream_claude', 'spawn', 'cmd'): (1, WRAP + '：调用方给的是 br.base_cmd()；' + CLAUDE),
    ('app/bridge_turns.py', 'prime', 'spawn', 'br.base_cmd()'): (1, CLAUDE),
    ('app/bridge_turns.py', 'compact_chat', 'spawn', 'br.base_cmd()'): (1, CLAUDE),
    ('app/bridge_watch.py', 'upgrade_request', 'which', 'shutil.which("systemd-run")'): (1, '先问装没装，再按名字起（下一处）；' + BY_NAME),
    ('app/bridge_watch.py', 'upgrade_request', 'spawn', 'systemd-run'): (1, BY_NAME),
    ('app/bridge_watch.py', 'unit_alive', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/bridge_watch.py', 'scope_tick', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/bridge_watch.py', 'retro_ask', 'spawn', 'br.base_cmd()'): (1, CLAUDE),
    ('app/decide.py', 'haiku', 'spawn', 'claude'): (1, CLAUDE),
    ('app/devices.py', 'release', 'spawn', 'd["release"]'): (1, '实例配置里主人写的设备释放命令，整串交给 /bin/sh'),
    ('app/gate.py', 'run', 'spawn', 'box'): (1, BOX),
    ('app/hooks/agent_hook.py', 'main', 'spawn', 'h["command"]'): (1, HOOK_CMD),
    ('app/hooks/hook_supervisor.py', 'run_entry', 'spawn', 'py'): (1, PASSED_PY),
    ('app/hooks/wire_check.py', 'run_supervisor', 'spawn', 'cmd'): (1, PASSED_PY + '；cmd 是 [py, 监管程序, …]'),
    ('app/tasks_finish.py', 'guard_check', 'spawn', 'h["command"]'): (1, HOOK_CMD),
    ('app/review.py', 'fetch', 'spawn', 'git'): (2, BY_NAME),
    ('app/scheduler.py', 'probe', 'which', 'shutil.which("prlimit")'): (2, '同一行两处：查到就拿来当 prlimit 的路径起（下一处）；PATH 带相对项时会认工作区里的假程序。存量，没改'),
    ('app/scheduler.py', 'probe', 'spawn', 'lim'): (1, 'lim 的头是上一处查到的 prlimit；没有 prlimit 时 lim 是空列表，头是 box 的（' + BOX + '）'),
    ('app/scheduler.py', 'watchdog', 'spawn', 'lark-cli'): (1, BY_NAME),
    ('app/skillhub.py', 'write_exclude_result', 'spawn', 'git'): (1, BY_NAME),
    ('app/skillhub.py', 'git_link_clean', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks.py', '<module>', 'path', 'os.environ.get("PATH", "")'): (2, '不是查程序：看机器人用的 Claude 目录在不在 PATH 里，好把它排到最前'),
    ('app/tasks.py', '<module>', 'path', 'os.environ["PATH"]'): (1, '不是查程序：改 PATH，把机器人用的 Claude 目录排到最前'),
    ('app/tasks.py', 'agent_unbox', 'spawn', 'box'): (1, BOX),
    ('app/tasks.py', 'unit_show', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_box.py', '_private_cover', 'path', 'os.environ.get("PATH", "")'): (1, '不是查程序：把 PATH 里的目录取了真实路径，盖掉沙箱里不该看到的'),
    ('app/tasks_box.py', '_sandbox', 'which', 'shutil.which("bwrap")'): (1, RUN_BWRAP),
    ('app/tasks_box.py', '_sandbox', 'path', 'os.environ.get("PATH", "")'): (1, '不是查程序：把 PATH 里的目录取了真实路径，只读放回沙箱'),
    ('app/tasks_box.py', 'probe_box', 'which', 'shutil.which("bwrap")'): (1, RUN_BWRAP),
    ('app/tasks_box.py', 'probe_box', 'path', 'os.environ.get("PATH", "")'): (1, '不是查程序：把 PATH 里的目录取了真实路径，只读放回沙箱'),
    ('app/tasks_box.py', '_freezer', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_box.py', 'unit_journal', 'spawn', 'journalctl'): (1, BY_NAME),
    ('app/tasks_box.py', 'alive', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_box.py', 'stop', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_box.py', 'git', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks_box.py', 'make_worktree', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks_box.py', 'clone_git', 'spawn', 'box'): (1, BOX),
    ('app/tasks_box.py', 'clone_fetch', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks_cloud.py', 'cloud_launch', 'spawn', 'claude'): (1, CLAUDE),
    ('app/tasks_finish.py', 'merged_why', 'spawn', 'gh'): (1, BY_NAME),
    ('app/tasks_finish.py', 'create_mr', 'spawn', 'cmd'): (1, WRAP + '：cmd 的头是字面量 gh；' + BY_NAME),
    ('app/tasks_run.py', 'compact_task', 'spawn', 'box'): (1, BOX),
    ('app/tasks_run.py', 'cpu_ns', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_run.py', 'check_repo', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks_run.py', 'stray_scopes', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_run.py', 'launch', 'which', 'shutil.which("systemd-run")'): (1, '先问装没装，再按名字起（下一处）；' + BY_NAME),
    ('app/tasks_run.py', 'launch', 'spawn', 'systemd-run'): (1, BY_NAME),
    ('app/tasks_run.py', 'mem_current', 'spawn', 'systemctl'): (1, BY_NAME),
    ('app/tasks_run.py', 'run_accept', 'spawn', 'cmd'): (1, WRAP + '：验收只用 Claude，cmd 是 tk.session_cmd() 拼的；' + CLAUDE),
    ('app/tasks_run.py', '_run', 'spawn', 'cmd'): (1, WRAP + '：智能体的命令由适配器的 command() 拼，别家是 bin() 的真实路径，Claude ' + CLAUDE),
    ('app/team.py', 'shipped', 'spawn', 'git'): (1, BY_NAME),
    ('app/updates.py', 'run', 'spawn', 'cmd'): (1, WRAP + '：调用方按名字起 git、npm 和工具表里的程序'),
    ('app/updates.py', 'current', 'which', 'shutil.which(t["bin"])'): (1, '只问装没装（没装就不报版本）；调用方之后仍按名字起它'),
    ('app/updates.py', 'use_claude', 'path', 'os.environ.get("PATH", "")'): (1, '不是查程序：要把旧的 Claude 目录从 PATH 里摘掉'),
    ('app/updates.py', 'use_claude', 'path', 'os.environ["PATH"]'): (1, '不是查程序：改 PATH，把新的 Claude 目录排到最前'),
    ('app/upgrade.py', 'sh', 'spawn', 'cmd'): (1, WRAP + '：调用方按名字起 git，另有两处是 sys.executable'),
    ('app/upgrade.py', 'missing_deps', 'which', 'shutil.which'): (1, '依赖检查只问装没装，不起程序'),
}
COUNT = 84   # 登记的总处数，等于 LEGACY 里处数的和。只许减


class ScannerRulesTest(unittest.TestCase):
    """扫描器自己的规矩：每条写法的正反例。改坏一条规则，这里先红。"""

    def findings(self, src):
        return sorted((kind, text) for _, _, kind, text, _, _ in scan_source(textwrap.dedent(src)))

    def test_which_reference_is_flagged_however_it_is_spelled(self):
        """调用、模块别名、起别名、默认参数、from import、动态拿到的模块：引用处就报；别名、导入连同用它的调用也各报一处。"""
        for src, want in [
            ('import shutil\nshutil.which("bwrap")\n', [('which', 'shutil.which("bwrap")')]),
            ('import shutil as S\nS.which("node")\n', [('which', 'S.which("node")')]),
            ('import shutil\nw = shutil.which\nx = w("git")\n', [('which', 'shutil.which'), ('which', 'w("git")')]),
            ('import shutil\ndef f(which=shutil.which):\n    return which("git")\n', [('which', 'shutil.which')]),   # 默认参数：报引用处
            ('from shutil import which as w\nw("git")\n', [('which', 'from shutil import which as w'), ('which', 'w("git")')]),
            ('from shutil import *\n', [('which', 'from shutil import *')]),
            ('import importlib\nimportlib.import_module("shutil").which("git")\n', [('which', 'importlib.import_module("shutil").which("git")')]),
            ('from distutils.spawn import find_executable\nfind_executable("git")\n', [('which', 'find_executable("git")'), ('which', 'from distutils.spawn import find_executable')]),
        ]:
            with self.subTest(src=src): self.assertEqual(self.findings(src), want)

    def test_bare_program_name_is_flagged_in_every_spawn_api(self):
        """列表头、单个字符串、shell 命令串、os 的 exec/spawn/posix_spawn、asyncio、pty：程序是裸名字面量就报，报的是程序名。"""
        for src, want in [
            ('import subprocess\nsubprocess.run(["git", "status"], capture_output=True)\n', [('spawn', 'git')]),
            ('import subprocess\nsubprocess.Popen("./x.sh")\n', [('spawn', './x.sh')]),
            ('import subprocess\nsubprocess.run("git status", shell=True)\n', [('spawn', 'git')]),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "timeout 5 /bin/true"])\n', [('spawn', 'timeout')]),
            ('import subprocess\nsubprocess.run(["/bin/bash", "-lc", "sleep 1"])\n', [('spawn', 'sleep')]),
            ('import subprocess\nsubprocess.run(["/usr/bin/env", "-i", "HOME=/x", "python3", "x.py"])\n', [('spawn', 'python3')]),
            ('import subprocess\nsubprocess.getoutput("sleep 1")\n', [('spawn', 'sleep')]),
            ('import subprocess as sp\nfrom os import system, popen\nsp.check_output(["npm", "install"])\nsystem("python3 x.py")\npopen("bwrap --version")\n',
             [('spawn', 'bwrap'), ('spawn', 'npm'), ('spawn', 'python3')]),
            ('import os\nos.execvp("python3", ["python3", "x"])\nos.execl("/bin/sh", "sh", "-c", "ls")\nos.spawnv(os.P_WAIT, "bwrap", ["bwrap"])\nos.posix_spawnp("git", ["git"], {})\n', [('spawn', 'bwrap'), ('spawn', 'git'), ('spawn', 'python3')]),
            ('import asyncio, pty\nasyncio.create_subprocess_shell("git status")\nasyncio.create_subprocess_exec("node", "x.js")\npty.spawn(["sh"])\n', [('spawn', 'git'), ('spawn', 'node'), ('spawn', 'sh')]),
        ]:
            with self.subTest(src=src): self.assertEqual(self.findings(src), want)

    def test_program_that_is_not_provably_absolute_is_flagged(self):
        """变量、拼接的左端、*展开、关键字传参：看不出是不是绝对路径就报，报的是程序的写法。"""
        for src, want in [
            ('import subprocess\ndef run(cmd):\n    subprocess.run(cmd)\n', [('spawn', 'cmd')]),
            ('import subprocess\ndef f(box):\n    subprocess.run(box + ["git", "status"])\n', [('spawn', 'box')]),
            ('import subprocess\ndef g(lim, box):\n    subprocess.run(lim + box + ["/bin/sh", "-c", sc])\n', [('spawn', 'lim')]),
            ('import subprocess\nsubprocess.run(*cmd)\nsubprocess.run(args=cmd)\n', [('spawn', '*cmd'), ('spawn', 'cmd')]),
            ('import subprocess\nprog = "timeout"\nsubprocess.run([prog, "5"])\n', [('spawn', 'prog')]),
            ('import subprocess, os\nsubprocess.run([os.path.join(d, "claude"), "-p"])\n', [('spawn', 'os.path.join(d, "claude")')]),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", cmd])\nsubprocess.run(["/usr/bin/env", *cmd])\n', [('spawn', '["/bin/sh", "-c", cmd]'), ('spawn', '["/usr/bin/env", *cmd]')]),
        ]:
            with self.subTest(src=src): self.assertEqual(self.findings(src), want)

    def test_provably_absolute_program_is_not_flagged(self):
        """以 / 开头的字面量、sys.executable、以它们开头的列表和加法左端、内层命令串以绝对路径开头：不报。"""
        for src in [
            'import subprocess\nsubprocess.run(["/bin/sh", "-c", "/usr/bin/git status"])\n',
            'import subprocess, sys\nsubprocess.run([sys.executable, "x.py"], shell=False)\n',
            'import subprocess, sys\nsubprocess.run([sys.executable, "-c", "import os"])\n',   # python -c 后面是代码，不是程序名
            'import subprocess\nsubprocess.run(["/usr/bin/env", "/abs/prog", "x"])\nsubprocess.run(["/bin/sh", "/abs/x.sh"])\nsubprocess.run(["/bin/sh", "-c", "/abs/prog x"])\n',
            'import subprocess\nsubprocess.run(["/usr/bin/git"] + args)\nsubprocess.run("/bin/true")\n',
            'import subprocess\nsubprocess.run("/usr/bin/git status", shell=True)\nsubprocess.getoutput("/bin/true")\n',
            'import subprocess\nsubprocess.run()\n',
        ]:
            with self.subTest(src=src): self.assertEqual(self.findings(src), [], src)

    def test_reading_or_writing_path_is_flagged(self):
        for src, want in [
            ('import os\nos.environ.get("PATH", "").split(os.pathsep)\n', [('path', 'os.environ.get("PATH", "")')]),
            ('import os\nos.environ["PATH"] = d + os.pathsep + os.environ["PATH"]\n', [('path', 'os.environ["PATH"]'), ('path', 'os.environ["PATH"]')]),
            ('import os\nif "PATH" in os.environ: os.environ.pop("PATH")\nos.getenv("PATH")\n', [('path', 'os.environ.pop("PATH")'), ('path', 'os.getenv("PATH")')]),
            ('from os import environ, getenv\nenviron.get("PATH")\ngetenv("PATH")\n', [('path', 'environ.get("PATH")'), ('path', 'getenv("PATH")')]),
            ('import os\nos.environ["HOME"]\nos.environ[k]\nos.getenv("HOME")\n', []),
        ]:
            with self.subTest(src=src): self.assertEqual(self.findings(src), want)

    def test_scope_and_lines_are_reported(self):
        rows = scan_source('import subprocess\nclass A:\n    def cli(self):\n        subprocess.run(["git", *a])\n')
        self.assertEqual([(r[1], r[2], r[3], r[4]) for r in rows], [('A.cli', 'spawn', 'git', 4)])

    def test_module_aliases_are_resolved(self):
        """import as、from import、赋值起别名（含一次赋两个）都顺着找回原函数；跟它无关的同名函数不报。"""
        for src, want in [
            ('import subprocess as sp, os as o\nsp.Popen(["git"])\no.system("sleep 1")\n', [('spawn', 'git'), ('spawn', 'sleep')]),
            ('import subprocess, os\nfrom os import environ\nrun, Popen = subprocess.run, subprocess.Popen\nenviron.get("PATH")\nPopen(["git"])\n', [('path', 'environ.get("PATH")'), ('spawn', 'git')]),
            ('def run(cmd):\n    return cmd\nx = run(["git"])\n', []),
        ]:
            with self.subTest(src=src): self.assertEqual(self.findings(src), want)


class RegistryTest(unittest.TestCase):
    """app/ 的现状和登记表逐条对上：多一处红，少一处也红。"""

    def test_count_is_pinned(self):
        """登记的总处数写死在 COUNT。只许减：改掉一处就删一条，COUNT 减一；要加先过评审。"""
        self.assertEqual(sum(n for n, _ in LEGACY.values()), COUNT)

    def test_every_entry_counts_once_or_more_and_says_why(self):
        for key, (n, why) in LEGACY.items():
            self.assertIsInstance(n, int, key)
            self.assertGreaterEqual(n, 1, key)
            self.assertGreaterEqual(len(why), 12, f'{key} 没写为什么留着')

    def test_app_has_only_registered_sites(self):
        found, where = scan_app()
        want = collections.Counter()
        for key, (n, _) in LEGACY.items(): want[key] = n
        new, gone = found - want, want - found
        if not new and not gone: return
        lines = []
        for key, n in sorted(new.items(), key=lambda kv: (kv[0][0], where[kv[0]][0])):
            line, why = where[key]
            lines.append(f'  {_show(key, line, why)}' + (f'（{n} 处）' if n > 1 else ''))
        if lines:
            lines.insert(0, f'app/ 里多了 {sum(new.values())} 处按 PATH 名字找程序的写法。起外部程序只认绝对真实路径：')
            lines += [f'  改法：智能体的程序走 app/agents.py 的 profile()，它用 {ENTRY} 找（PATH 只认绝对项，返回真实路径），结果写进 conf["bin"]；',
                      f'  只拿路径不起别的，用 {ENTRY}，拿不到就按没装处理，不要退回按名字起；系统工具写绝对路径。',
                      f'  确实要留按名字起的：在 tests/test_exec_path_ratchet.py 的 LEGACY 里登记一句为什么。登记表只许减，要加先过评审，COUNT 跟着改。']
        if gone:
            lines.append(f'登记了但 app/ 里已经没有了 {sum(gone.values())} 处：')
            lines += [f'  {_show(key)}' for key in sorted(gone)]
            lines.append(f'  改掉了：删掉这一条，COUNT 减到 {COUNT - sum(gone.values())}；挪了位置或改了写法：把这一条改成新的位置和写法，COUNT 不变。')
        self.fail('\n'.join(lines))


# app/ 下的外壳脚本 -> 它服务的智能体。接口同 agy_hook.sh：$1 Python 解释器、$2 入口、$3 总时限，标准输入是事件
HOOK_SHELLS = {'app/hooks/agy_hook.sh': 'agy', 'app/hooks/devin_hook.sh': 'devin'}
# PATH 前面放的假程序：外壳一旦用到就记一笔，并回一个“放行”（用到的话决定会跟着变）
FAKE_CMDS = ('timeout python python3 sleep sh bash dash env cat head tail wc cut sed grep mktemp rm date dirname basename readlink '
             'stat expr tr sort uniq tee touch chmod mkdir ps pgrep pkill killall nohup setsid flock uname id whoami logname seq xargs '
             'find ls cp mv ln dd stty tput which whereis node git').split()
MARK = 'YB-HOOK-RESULT-V1 '


def app_shells():
    """app/ 下现有的外壳脚本（app/**/*.sh）。"""
    return sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / 'app').rglob('*.sh'))


class HookShellPathTest(unittest.TestCase):
    """钩子外壳只用绝对路径的 Python 和 sh 内建命令，不从 PATH 找程序。#135 第一轮的外壳从 PATH 取 timeout：
    在服务 PATH 最前面的 ~/.local/bin 放一个假 timeout，护栏就变成放行。"""

    def run_shell(self, d, shell, entry_body, path, py=None):
        entry = Path(d) / 'entry.py'; entry.write_text(entry_body)
        r = subprocess.run(['/bin/sh', str(ROOT / shell), py or sys.executable, str(entry), '5'], input='{}', capture_output=True, text=True,
                           env=dict(os.environ, PATH=path), timeout=60)
        return r.returncode, r.stdout

    def check(self, got, want, used, label):
        self.assertEqual(used, [], f'{label}：外壳用到了 PATH 上的假程序 {used}')
        rc, out = got
        self.assertTrue(out == '' or (out.endswith('\n') and out.count('\n') == 1), f'{label}：外壳输出不是恰好一行：{out!r}')
        self.assertEqual((rc, json.loads(out) if out else None), want, label)

    def test_every_shell_under_app_is_registered(self):
        """app/ 下新增外壳脚本要先登记：登记了的才过下面那条 PATH 投毒测试。"""
        self.assertEqual(app_shells(), sorted(HOOK_SHELLS), 'app/ 下的外壳脚本和 HOOK_SHELLS 对不上：新加的补进去（写明它服务哪家智能体），让它过 PATH 投毒测试；删掉的把这一条删掉')

    def test_hook_shells_do_not_take_programs_from_path(self):
        allow, deny = MARK + '{"decision":"allow"}', MARK + '{"decision":"deny","reason":"x"}'
        with tempfile.TemporaryDirectory() as d:
            fakebin, log = Path(d) / 'fakebin', Path(d) / 'path-used.log'
            fakebin.mkdir()
            for name in FAKE_CMDS:   # 假程序只用内建命令：PATH 上只剩假程序时它自己也跑得起来
                f = fakebin / name
                f.write_text('#!/bin/sh\nprintf \'%s\\n\' ' + name + ' >> "' + str(log) + '"\nprintf \'%s\\n\' \'{"decision":"allow"}\'\nexit 0\n')
                f.chmod(0o755)
            paths = {'假程序排在 PATH 最前': f'{fakebin}{os.pathsep}{os.environ["PATH"]}', 'PATH 上只有假程序': str(fakebin)}
            for shell in app_shells():
                mode = HOOK_SHELLS.get(shell)
                self.assertIsNotNone(mode, f'{shell} 没登记在 HOOK_SHELLS：补进去，写明它服务哪家智能体')
                no = 'deny' if mode == 'agy' else 'block'   # 两种协议的“拦下”叫法不同；放行和退出码的约定也不同
                fall, bad = {'decision': no, 'reason': '护栏没跑成，按拦下处理。'}, {'decision': no, 'reason': '护栏输出不是规范 JSON，按拦下处理。'}
                cases = [  # (情形, 入口程序, 期望的 (退出码, 输出的 JSON；None 是不输出))
                    ('入口放行', f'print({allow!r})', (0, {'decision': 'allow'}) if mode == 'agy' else (0, None)),
                    ('入口拦下', f'print({deny!r})', (0, {'decision': 'deny', 'reason': 'x'}) if mode == 'agy' else (2, {'decision': 'block', 'reason': 'x'})),
                    ('入口输出不是协议', 'print("not json")', (0 if mode == 'agy' else 2, bad)),
                    ('解释器不存在', f'print({allow!r})', (0 if mode == 'agy' else 2, fall)),
                ]
                for label, body, want in cases:
                    for plabel, path in paths.items():
                        with self.subTest(shell=shell, case=label, path=plabel):
                            if log.exists(): log.unlink()
                            got = self.run_shell(d, shell, body, path, py='/nonexistent/python3' if label == '解释器不存在' else None)
                            used = log.read_text().split() if log.exists() else []
                            self.check(got, want, used, f'{shell} {label}（{plabel}）')


if __name__ == '__main__':
    unittest.main()
