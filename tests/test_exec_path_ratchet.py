"""按 PATH 名字找程序的存量登记：只许减，不许增。

Input:  app/ 下的 Python 源码（*.py，加上按 shebang 认出的没有扩展名的 Python 脚本）的 AST、app/**/*.sh
Output: unittest 结果
Pos:    棘轮，外加钩子外壳不从 PATH 取程序的行为测试（PATH 上什么都没有时用 bash --posix -x 追踪外壳）。起外部程序只认绝对真实路径：按名字起的，PATH 里有空项、点号或相对项时跑的是工作区里的
        假程序；PATH 里有用户可写的目录（服务把 lark-cli、node、claude 所在的目录，通常是 ~/.local/bin，排最前）时跑的是别人
        放进去的假程序。出过两次：#135 的 agy 钩子外壳从 PATH 取 timeout；#145 的自动发现把 PATH 里的相对项当真。
        新代码的智能体程序只走这一个入口：app/agents.py 的 _exe(名字)——PATH 只认绝对项，返回真实路径；找不到返回空串，起不来，不会退回按名字找。
        智能体的程序经 profile() 拿到并写进 conf["bin"]。
        三类写法只许在 LEGACY 登记过的位置出现，每条登记写一句为什么留着：
        - which：shutil.which 的任何引用（调用、起别名、默认参数、from import、mod.__dict__["which"]、getattr(mod, "which")），
          distutils 的 find_executable 同样；
        - spawn：起子进程的函数只要被提到就报——subprocess.*、os 的 exec/spawn/posix_spawn/system/popen、asyncio 的
          create_subprocess_*、事件循环的 subprocess_exec/subprocess_shell。当值传、存进变量或属性、塞进 partial/Thread 都报；
          直接调用时，程序是静态认得出的绝对路径才放过。认得出的：以 / 开头的字面量、sys.executable、走入口的 _exe(…) 和
          _which_secure(…)、只用这些赋过一次的变量，以及它们开头的列表和拼接（空串也算：起不来，不会去 PATH 找）。
          绝对路径的头后面还跟裸名的同样算按名字起：timeout、env、nohup 这类包装程序后面的程序，sh -c 后面字面量命令串里
          每个命令位置上的词，os.execv 这类参数列表里的 sh -c、env；
        - path：读写 PATH 环境变量：下标、.get/.pop/.putenv、字典字面量里的 "PATH" 键、关键字参数 PATH=。
        看不见的范围（靠评审兜）：经本项目的包装函数（updates.run、tk.git、upgrade.sh）传进去的程序名；不是字面量的命令串
          （sh -c 后面是变量、f-string）；ctypes 直接调系统的 system；写进字符串再 exec 的代码；PATH 的键名是算出来的
          （k = "PA" + "TH"，或遍历 os.environ.items() 找 PATH）；包装程序不认识的选项后面的词。
"""
import ast
import collections
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import app_python_sources as python_sources, repo_files  # noqa: E402

# 起子进程的函数：限定名 -> 程序是第几个位置参数；'shell' 表示第一个参数是整串交给 /bin/sh 的命令串
SPAWN_ARG = {
    'subprocess.run': 0, 'subprocess.Popen': 0, 'subprocess.call': 0, 'subprocess.check_call': 0, 'subprocess.check_output': 0,
    'subprocess.getoutput': 'shell', 'subprocess.getstatusoutput': 'shell',
    'os.system': 'shell', 'os.popen': 'shell',
    'os.execv': 0, 'os.execve': 0, 'os.execvp': 0, 'os.execvpe': 0, 'os.execl': 0, 'os.execle': 0, 'os.execlp': 0, 'os.execlpe': 0,
    'os.spawnv': 1, 'os.spawnve': 1, 'os.spawnvp': 1, 'os.spawnvpe': 1, 'os.spawnl': 1, 'os.spawnle': 1, 'os.spawnlp': 1, 'os.spawnlpe': 1,
    'os.posix_spawn': 0, 'os.posix_spawnp': 0,
    'asyncio.create_subprocess_exec': 0, 'asyncio.create_subprocess_shell': 'shell',
    'pty.spawn': 0,
}
# 名字够特别、只看属性名就能认定是起子进程的（对象是什么都行）：事件循环的两个、os 的 exec 和 spawn 两族。值同上
SPAWN_ATTR = {'subprocess_exec': 1, 'subprocess_shell': 'shell', 'create_subprocess_exec': 0, 'create_subprocess_shell': 'shell',
              'posix_spawn': 0, 'posix_spawnp': 0, 'execv': 0, 'execve': 0, 'execvp': 0, 'execvpe': 0, 'execl': 0, 'execlp': 0, 'execle': 0, 'execlpe': 0,
              'spawnv': 1, 'spawnve': 1, 'spawnvp': 1, 'spawnvpe': 1, 'spawnl': 1, 'spawnle': 1, 'spawnlp': 1, 'spawnlpe': 1}
# 整串交给 /bin/sh 的调用：程序是命令串的第一个词（subprocess 的调用另看 shell=True）
SHELL_STRING = {'subprocess.getoutput', 'subprocess.getstatusoutput', 'os.system', 'os.popen', 'asyncio.create_subprocess_shell',
                'create_subprocess_shell', 'subprocess_shell'}
# os 的 exec、spawn、posix_spawn：程序之外还有一个参数列表，列表的头是 sh 类或包装程序时，后面也可能起别的程序。
# ('list', n)：参数列表是第 n 个位置参数；('rest', n)：参数散开着，argv[0] 是第 n 个位置参数
ARGV = {'os.execv': ('list', 1), 'os.execve': ('list', 1), 'os.execvp': ('list', 1), 'os.execvpe': ('list', 1),
        'os.posix_spawn': ('list', 1), 'os.posix_spawnp': ('list', 1),
        'os.spawnv': ('list', 2), 'os.spawnve': ('list', 2), 'os.spawnvp': ('list', 2), 'os.spawnvpe': ('list', 2),
        'os.execl': ('rest', 1), 'os.execle': ('rest', 1), 'os.execlp': ('rest', 1), 'os.execlpe': ('rest', 1),
        'os.spawnl': ('rest', 2), 'os.spawnle': ('rest', 2), 'os.spawnlp': ('rest', 2), 'os.spawnlpe': ('rest', 2)}
LOOKUP_ATTRS = {'which', 'find_executable'}
LOOKUP_CALLS = {'shutil.which', 'distutils.spawn.find_executable'}
PATH_FUNCS = {'get', 'pop', 'setdefault', '__getitem__', '__delitem__', 'putenv', 'getenv'}
SHELL_HEADS = {'sh', 'bash', 'dash', 'zsh', 'ksh'}
SHELL_C = re.compile(r'-[a-zA-Z]*c')
# 它们自己不干活，后面那个词才是经 PATH 找来起干活的程序；值是定位参数的写法（timeout 的时长），跳过选项后还要跳过它
WRAPPERS = {'env': '', 'timeout': r'\d+(?:\.\d+)?[smhd]?', 'nohup': '', 'nice': '', 'setsid': '', 'stdbuf': '', 'xargs': '', 'sudo': '', 'strace': ''}
# 这些选项后面跟的是选项的值，不是程序
WRAPPER_OPTVAL = {'timeout': {'-k', '--kill-after', '-s', '--signal'}, 'nice': {'-n', '--adjustment'}, 'exec': {'-a'},
                  'sudo': {'-u', '--user', '-g', '--group', '-p', '--prompt', '-C', '--close-from', '-D', '-chdir', '-r', '-role', '-t', '-type', '-T'},
                  'xargs': {'-I', '-L', '-n', '-P', '-s', '-d', '-E', '-a'}, 'strace': {'-o', '-p', '-e', '-s', '-u', '-b'}}
ENTRY_ATTRS = ('_exe', '_which_secure')
ENTRY = 'app/agents.py 的 _exe(名字)'
ENV_ASSIGN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*=.*')
REDIR = re.compile(r'\d*[<>]&?.*')
REDIR_BARE = re.compile(r'\d*[<>]&?')
WHY = {'bare': '以裸程序名起子进程', 'unknown': '起子进程的程序看不出是不是绝对路径',
       'ref': '起子进程的函数被当值用（传给别的函数、存进变量或属性），程序在别处给'}
# 命令串里的内建命令和关键字：它们不从 PATH 找。exec、command、env、timeout 这些“后面才是程序”的另算
SH_BUILTIN = set('''
: . [ [[ break continue eval exec exit export readonly return set shift times trap unset cd command false getopts hash pwd read true
type umask alias bg bind builtin caller declare echo enable fc fg jobs kill let local logout mapfile popd printf pushd readarray
source suspend test wait fi done esac in
'''.split())
SH_KEY_NEXT = {'if', 'then', 'elif', 'else', 'while', 'until', 'do', '!', '{', 'time', 'select', 'function'}   # 后面还是命令位置
SH_PREFIX = ('exec', 'command', 'builtin')          # 内建的前缀：后面才是程序
SH_WRAP = ('env', 'nohup', 'nice', 'timeout', 'setsid', 'sudo', 'xargs', 'strace')   # 自己也经 PATH 找，后面的程序也是


def _shell_tokens(cmd):
    """把字面量命令串切成词和运算符：[('w', 词, 带不带引号) | ('o', 运算符)]。运算符是 ; && || | & 换行和括号；$() 和反引号开的是
    命令替换（双引号里的也算），关上时给 ('o', 'r')：回到外层命令的参数位置。切不了（引号、括号不配对、heredoc）返回 None。"""
    out, buf, quoted, stack, in_dq = [], '', False, [], False
    def flush():
        nonlocal buf, quoted
        if buf or quoted: out.append(('w', buf, quoted))
        buf, quoted = '', False
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if c == '\\' and i + 1 < len(cmd) and (not in_dq or cmd[i + 1] in '"\\$`\n'): buf += cmd[i + 1]; i += 2; continue
        if c == "'" and not in_dq:
            j = cmd.find("'", i + 1)
            if j < 0: return None
            buf += cmd[i + 1:j]; quoted = True; i = j + 1; continue
        if c == '"': in_dq, quoted = not in_dq, True; i += 1; continue
        if cmd.startswith('$(', i) and not cmd.startswith('$((', i):      # 双引号里的命令替换：里面照常切词，关上后回到引号里
            flush(); out.append(('o', '(')); stack.append('"$' if in_dq else '$'); in_dq = False; i += 2; continue
        if not in_dq and c in '(`': flush(); out.append(('o', '(')); stack.append(c); i += 1; continue
        if c == ')' and stack:
            flush(); opener = stack.pop()
            if opener == '"$': in_dq = True
            out.append(('o', 'r' if opener != '(' else ')')); i += 1; continue
        two = cmd[i:i + 2]
        if not in_dq and two == '<<': return None
        if not in_dq and two in ('&&', '||', ';;', '|&'): flush(); out.append(('o', two)); i += 2; continue
        if not in_dq and c in ';|&\n': flush(); out.append(('o', c)); i += 1; continue
        if not in_dq and not in_dq and c == '#' and not buf and not quoted:
            while i < len(cmd) and cmd[i] != '\n': i += 1
            continue
        if not in_dq and c in ' \t': flush(); i += 1; continue
        buf += c; i += 1
    if stack or in_dq: return None
    flush()
    return out


def _shell_group(words):
    """一个简单命令的全部词 [(词, 带引号)]：命令位置上不是内建的词，连同它后面的词。赋值前缀、重定向、if 这类关键字都跳过；
    exec、env、timeout 后面的词才是程序；for、case 和内建命令后面的词都是参数。"""
    out, i, prefix, optval = [], 0, None, False
    while i < len(words):
        w, quoted = words[i]
        if not quoted and ENV_ASSIGN.fullmatch(w): i += 1; continue              # VAR=值 cmd
        if not quoted and REDIR.fullmatch(w): i += 2 if REDIR_BARE.fullmatch(w) else 1; continue   # 重定向，目标另成一个词时连它一起
        if optval: optval = False; i += 1; continue
        if prefix:
            if prefix == 'command' and w in ('-v', '-V'): return out            # command -v 只问在不在，不起
            if w.startswith('-') and not quoted: optval = w in WRAPPER_OPTVAL.get(prefix, ()); i += 1; continue
            prefix = None                                                       # exec、env、timeout 后面：这个词才是程序
        if w in SH_KEY_NEXT or w in ('fi', 'done', 'esac', '}', ']]'): i += 1; continue
        if w in SH_PREFIX: prefix = w; i += 1; continue          # exec、command、builtin：后面的词才是程序（后面的词是内建命令时照内建算）
        if w in ('for', 'case', 'select', 'coproc') or w in SH_BUILTIN: return out
        out.append((w, [x[0] for x in words[i + 1:]]))
        if w in SH_WRAP: prefix = w; i += 1; continue
        return out
    return out


def _shell_heads(cmd):
    """字面量命令串里，命令位置上不是内建命令的词：[(词, 这个命令后面的词)]；切不了返回 None。"""
    toks = _shell_tokens(cmd)
    if toks is None: return None
    out, cur, arg, stack = [], [], False, []
    for t in toks:
        if t[0] == 'w': cur.append((t[1], t[2])); continue
        if not arg: out += _shell_group(cur)
        only_assign = all(ENV_ASSIGN.fullmatch(w) for w, _ in cur)
        cur = []
        if t[1] == '(': stack.append(not only_assign)
        elif t[1] in (')', 'r'): arg = stack.pop() if stack else False         # 替换结束：外层命令的词已经看过，后面都是参数
        else: arg = False
    return out if arg else out + _shell_group(cur)


class _Src:
    """一份源码：别名表、每个节点的作用域链、每个作用域里各变量是怎么绑定的，和三类写法的判断。"""

    def __init__(self, src, rel='<memory>'):
        self.src, self.rel = src, rel
        self.tree = ast.parse(src)
        self.seg = lambda n: ' '.join((ast.get_source_segment(src, n) or ast.unparse(n)).split())
        self.chain, self.simple, self.other, self.parent = {self.tree: [self.tree]}, {}, set(), {}
        self._chain(self.tree)
        self.bind = self._bindings()
        for scope in [n for n in ast.walk(self.tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))]:
            self._own(scope)

    def scope(self, node):
        """报出来时写的作用域：语法上所在的类、函数（参数默认值也算在这个函数里）。"""
        names = []
        while node in self.parent:
            node = self.parent[node]
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)): names.append(getattr(node, 'name', '<lambda>'))
        return '.'.join(reversed(names)) or '<module>'

    def _chain(self, node):
        """每个节点所在的作用域链。函数的装饰器、参数默认值、返回注解在外层作用域求值。"""
        for c in ast.iter_child_nodes(node):
            base = list(self.chain[node])
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and \
                    (c in getattr(node, 'decorator_list', []) or c is node.args or c is getattr(node, 'returns', None)): base.pop()
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)): base.append(c)
            self.chain[c], self.parent[c] = base, node
            self._chain(c)

    def _qual(self, node, b=None):
        """Name 或 a.b.c 形式的属性链 -> 限定名（经别名表）；认不出返回空串。"""
        b = self.bind if b is None else b
        if isinstance(node, ast.Name): return b.get(node.id, '')
        if isinstance(node, ast.Attribute):
            base = self._qual(node.value, b)
            return base + '.' + node.attr if base else ''
        return ''

    def _bindings(self):
        """名字 -> 限定名。import subprocess as sp、from os import environ、from subprocess import run as r、
        run, Popen = subprocess.run, subprocess.Popen、environ = os.environ、from subprocess import *（带进全部起子进程的函数名）都认。"""
        b = {}
        for n in ast.walk(self.tree):
            if isinstance(n, ast.Import):
                for a in n.names: b[a.asname or a.name.split('.')[0]] = a.name if a.asname else a.name.split('.')[0]
            elif isinstance(n, ast.ImportFrom) and n.module:
                for a in n.names:
                    if a.name == '*':
                        for q in [*SPAWN_ARG, 'os.environ', 'os.putenv']:
                            if q.split('.')[0] == n.module: b.setdefault(q.split('.')[1], q)
                    else: b[a.asname or a.name] = n.module + '.' + a.name
            elif isinstance(n, ast.Assign):
                names = n.targets[0].elts if isinstance(n.targets[0], ast.Tuple) else [n.targets[0]]
                vals = n.value.elts if isinstance(n.value, ast.Tuple) else [n.value]
                if len(names) == len(vals):
                    for t, v in zip(names, vals):
                        q = self._qual(v, b)
                        if isinstance(t, ast.Name) and q: b[t.id] = q
        return b

    def _own(self, scope):
        """这个作用域自己绑定的变量：只用一个表达式赋过一次的记下那个表达式，别的绑法（参数、循环变量、元组赋值、import、global……）记成“说不出”。"""
        stack = [scope.body] if isinstance(scope, ast.Lambda) else list(scope.body)
        key = lambda name: (id(scope), name)
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                a = getattr(n, 'args', None)   # 嵌套的函数、类：装饰器、默认参数、基类在这层求值；body 是别的作用域
                stack += [x for x in [*getattr(n, 'decorator_list', []), *getattr(n, 'bases', []), *getattr(n, 'keywords', []),
                                      *(a.defaults if a else []), *(a.kw_defaults if a else [])] if x is not None]
                self.other.update(key(x) for nl in ast.walk(n) if isinstance(nl, ast.Nonlocal) for x in nl.names)   # 里面的函数声明了 nonlocal：这一层的这个名字会被改
                continue
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                self.simple.setdefault(key(n.targets[0].id), []).append(n.value)
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
                self.simple.setdefault(key(n.target.id), []).append(n.value)
            else:
                if isinstance(n, ast.Assign): names = [x.id for t in n.targets for x in ast.walk(t) if isinstance(x, ast.Name)]
                elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name): names = [n.target.id]
                elif isinstance(n, ast.NamedExpr): names = [n.target.id]
                elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)): names = [x.id for x in ast.walk(n.target) if isinstance(x, ast.Name)]
                elif isinstance(n, (ast.With, ast.AsyncWith)): names = [x.id for i in n.items if i.optional_vars for x in ast.walk(i.optional_vars) if isinstance(x, ast.Name)]
                elif isinstance(n, (ast.Import, ast.ImportFrom)): names = [a.asname or a.name.split('.')[0] for a in n.names]
                elif isinstance(n, (ast.Global, ast.Nonlocal)): names = list(n.names)
                elif isinstance(n, ast.ExceptHandler) and n.name: names = [n.name]
                else: names = []
                self.other.update(key(x) for x in names)
            stack.extend(ast.iter_child_nodes(n))
        if not isinstance(scope, ast.Module):
            self.other.update(key(x.arg) for x in [*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs,
                                                   *(x for x in (scope.args.vararg, scope.args.kwarg) if x)])

    def provable(self, e, seen=()):
        """程序参数静态认不认得出是绝对路径；空串也算认得出：起不来，不会去 PATH 找。"""
        if isinstance(e, ast.Constant): return e.value is None or (isinstance(e.value, str) and (not e.value or e.value.startswith('/')))
        if isinstance(e, (ast.List, ast.Tuple)): return bool(e.elts) and self.provable(e.elts[0], seen)
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add): return self.provable(e.left, seen)
        if isinstance(e, ast.BoolOp) and isinstance(e.op, ast.Or): return all(self.provable(v, seen) for v in e.values)
        if isinstance(e, ast.IfExp): return self.provable(e.body, seen) and self.provable(e.orelse, seen)
        if isinstance(e, ast.Call):
            if (isinstance(e.func, ast.Attribute) and e.func.attr in ENTRY_ATTRS) or (isinstance(e.func, ast.Name) and e.func.id in ENTRY_ATTRS): return True
            if isinstance(e.func, ast.Attribute) and e.func.attr in ('realpath', 'abspath', 'expanduser', 'normpath') and e.args:
                home = e.func.attr == 'expanduser' and isinstance(e.args[0], ast.Constant) and isinstance(e.args[0].value, str) and e.args[0].value.startswith('~')
                return home or self.provable(e.args[0], seen)
            return False
        if isinstance(e, ast.Attribute) and self._qual(e) == 'sys.executable': return True
        if isinstance(e, ast.Name) and id(e) not in seen:
            for s in reversed(self.chain[e]):        # 由内向外找绑定它的那一层
                if (id(s), e.id) in self.other: return False
                vals = self.simple.get((id(s), e.id))
                if vals: return len(vals) == 1 and self.provable(vals[0], seen + (id(e),))
        return False

    def _const(self, e):
        """字符串字面量的值，包括拆开再拼起来的（"/" + "usr/bin/timeout"）；不是就返回 None。"""
        if isinstance(e, ast.Constant) and isinstance(e.value, str): return e.value
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            a, b = self._const(e.left), self._const(e.right)
            if a is not None and b is not None: return a + b
        return None

    def _command(self, cmd):
        """整串交给 /bin/sh 的字面量命令：每个命令位置上的词都得是绝对路径或内建命令；包装程序后面的程序也要看。"""
        heads = _shell_heads(cmd)
        if heads is None: return 'unknown', ' '.join(cmd.split())[:80]
        for w, rest in heads:
            if '$' in w or '`' in w: return 'unknown', w
            if not w.startswith('/'): return 'bare', w          # 内建命令已经滤掉：剩下的裸名都经 PATH 找，env、timeout、nohup 自己也算
            r = self._after(os.path.basename(w), rest)
            if r[0] != 'abs': return r
        return 'abs', ''

    def _after(self, name, ws):
        """列表的头或命令串的第一个词是 sh 类、包装程序（都是绝对路径）时，后面真正经 PATH 找来起的程序。"""
        if name in SHELL_HEADS:
            for n, w in enumerate(ws[:-1]):
                if SHELL_C.fullmatch(w): return self._command(ws[n + 1])
            return 'abs', ''
        if name not in WRAPPERS: return 'abs', ''
        optval = False
        for w in ws:
            if optval: optval = False; continue
            if w.startswith('-'): optval = w in WRAPPER_OPTVAL.get(name, ()); continue
            if ENV_ASSIGN.fullmatch(w) or re.fullmatch(WRAPPERS[name], w): continue
            if '$' in w or '`' in w: return 'unknown', w
            return ('abs' if w.startswith('/') else 'bare'), w
        return 'unknown', name

    def _strings(self, els):
        """全是字符串字面量才返回它们的值，否则 None。"""
        ws = []
        for e in els:
            v = self._const(e)
            if v is None: return None
            ws.append(v)
        return ws

    def _list(self, els):
        head, value = els[0], self._const(els[0])
        if value is None: return ('abs', self.seg(head)) if self.provable(head) else ('unknown', self.seg(head))
        if not value.startswith('/'): return 'bare', value
        name = os.path.basename(value)
        if name not in SHELL_HEADS and name not in WRAPPERS: return 'abs', value
        ws = self._strings(els[1:])
        if ws is None: return 'unknown', self.seg(head)      # sh -c、env 后面不是字面量：看不出起的是什么
        r = self._after(name, ws)
        return r if r[0] != 'abs' else ('abs', value)

    def _arg(self, arg, shell=False):
        if arg is None: return 'abs', ''
        value = self._const(arg)
        if value is not None: return self._command(value) if shell else ('abs' if value.startswith('/') else 'bare', value)
        if isinstance(arg, (ast.List, ast.Tuple)): return self._list(arg.elts) if arg.elts else ('abs', self.seg(arg))
        if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add): return self._arg(arg.left, shell)     # a + b 的程序是 a 的头
        if shell: return 'unknown', self.seg(arg)
        return ('abs', self.seg(arg)) if self.provable(arg) else ('unknown', self.seg(arg))

    def _spec(self, call):
        """这次调用是不是起子进程；是的话返回 (程序在哪个参数, 限定名)。"""
        q = self._qual(call.func)
        if q in SPAWN_ARG: return SPAWN_ARG[q], q
        if isinstance(call.func, ast.Attribute) and call.func.attr in SPAWN_ATTR: return SPAWN_ATTR[call.func.attr], 'os.' + call.func.attr
        return None

    def _program(self, call, spec):
        where, q = spec
        shell = q in SHELL_STRING or (q.startswith('subprocess.') and any(k.arg == 'shell' and isinstance(k.value, ast.Constant) and k.value.value is True for k in call.keywords))
        arg = call.args[0] if where == 'shell' else (call.args[where] if len(call.args) > where else None)
        star = False
        for k in call.keywords:
            if k.arg in ('args', 'executable'): arg = k.value
            elif k.arg is None:      # run(**{"args": …})：字典字面量里给了 args 就看它；run(**kw) 看不出传没传 args
                if isinstance(k.value, ast.Dict): arg = next((v for kk, v in zip(k.value.keys, k.value.values) if isinstance(kk, ast.Constant) and kk.value == 'args'), arg)
                else: star = True
        res = self._arg(arg, shell)
        if star and res[0] == 'abs': return 'unknown', self.seg(arg) if arg is not None else '**' + self.seg(call.keywords[-1].value)
        if res[0] != 'abs': return res
        argv = ARGV.get(q)          # os 的 exec、spawn：参数列表里的 sh -c、env 后面也可能起别的程序
        if argv:
            kind, n = argv
            els = call.args[n].elts if kind == 'list' and len(call.args) > n and isinstance(call.args[n], (ast.List, ast.Tuple)) else []
            if kind == 'rest':   # 参数散开着：只看开头连着的字符串字面量，到第一个变量为止
                els = list(itertools.takewhile(lambda e: self._const(e) is not None, call.args[n:]))
            ws = self._strings(els)
            if ws and os.path.basename(ws[0]) in (*SHELL_HEADS, *WRAPPERS): res = self._after(os.path.basename(ws[0]), ws[1:])
        return res

    def _spawn_ref(self, n):
        """这个节点是不是“提到”了起子进程的函数：返回限定名或空串。Name、属性链、mod.__dict__["run"]、getattr(mod, "run")。"""
        if isinstance(n, (ast.Attribute, ast.Name)):
            q = self._qual(n)
            return q if q in SPAWN_ARG else ''
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str) and self._qual(n.value).endswith('.__dict__'):
            q = self._qual(n.value)[:-len('.__dict__')] + '.' + n.slice.value
            return q if q in SPAWN_ARG else ''
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'getattr' and len(n.args) == 2 and isinstance(n.args[1], ast.Constant):
            q = self._qual(n.args[0]) + '.' + str(n.args[1].value)
            return q if q in SPAWN_ARG else ''
        return ''

    def _lookup_call(self, n):
        return (isinstance(n.func, ast.Attribute) and n.func.attr in LOOKUP_ATTRS) or self._qual(n.func) in LOOKUP_CALLS

    def _lookup_ref(self, n):
        """getattr(mod, "which")、shutil.__dict__["which"]：按属性名找 which 的另外两种写法。"""
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'getattr' and len(n.args) == 2 and isinstance(n.args[1], ast.Constant):
            return n.args[1].value in LOOKUP_ATTRS
        return isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value in LOOKUP_ATTRS and self._qual(n.value).endswith('.__dict__')

    def _path_call(self, n):
        name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, 'id', '')
        return name in PATH_FUNCS and bool(n.args) and isinstance(n.args[0], ast.Constant) and n.args[0].value == 'PATH'

    def scan(self):
        """全部发现：[(文件, 作用域, 类别, 写法, 行号, 一句话)]。"""
        out, done = [], set()
        def add(node, kind, text, why): out.append((self.rel, self.scope(node), kind, text, getattr(node, 'lineno', 0), why))
        for n in ast.walk(self.tree):        # 第一遍：直接的调用
            if not isinstance(n, ast.Call): continue
            spec = self._spec(n)
            if spec:
                done.add(id(n.func)); done.add(id(n))
                kind, text = self._program(n, spec)
                if kind != 'abs': add(n, 'spawn', text, WHY[kind])
            elif self._lookup_call(n): add(n, 'which', self.seg(n), '按名字在 PATH 里找程序'); done.add(id(n.func)); done.add(id(n))
            if self._path_call(n): add(n, 'path', self.seg(n), '读写 PATH'); done.add(id(n))
        for n in ast.walk(self.tree):        # 第二遍：被提到的其它样子
            if id(n) in done: continue
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)): continue
            if self._spawn_ref(n): add(n, 'spawn', self.seg(n), WHY['ref'])
            elif isinstance(n, ast.Attribute) and n.attr in LOOKUP_ATTRS or self._qual(n) in LOOKUP_CALLS or self._lookup_ref(n) \
                    or isinstance(n, ast.ImportFrom) and n.module in {'shutil', 'distutils.spawn'} and any(a.name in LOOKUP_ATTRS or a.name == '*' for a in n.names):
                add(n, 'which', self.seg(n), '按名字在 PATH 里找程序')
            elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value == 'PATH' \
                    or isinstance(n, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == 'PATH' for k in n.keys):
                add(n, 'path', self.seg(n), '读写 PATH')
            elif isinstance(n, ast.keyword) and n.arg == 'PATH': add(n.value, 'path', 'PATH=' + self.seg(n.value), '读写 PATH')
        return out


def scan_source(src, rel='<memory>'):
    """一份源码里的全部发现：[(文件, 作用域, 类别, 写法, 行号, 一句话)]。"""
    return _Src(src, rel).scan()


def scan_app():
    """app/ 下 Python 源码现在的全部发现：Counter({(文件, 作用域, 类别, 写法): 处数})，外加每条的位置。"""
    found, where = collections.Counter(), {}
    for p in python_sources():
        for rel, fn, kind, text, line, why in scan_source(p.read_text(encoding='utf-8'), p.relative_to(ROOT).as_posix()):
            found[(rel, fn, kind, text)] += 1
            where.setdefault((rel, fn, kind, text), (line, why))
    return found, where


def _show(key, line=0, why=''):
    rel, fn, kind, text = key
    return f'{rel}' + (f':{line}' if line else '') + f' {fn}: {kind} {text}' + (f' —— {why}' if why else '')
# ---------- 登记表 ----------
# 理由相同的引用这几句，需要时后面补这一处的具体情况
BY_NAME = '按名字起：服务的 PATH 由 scaffold 固定，只有绝对目录（点号、空项、相对项都丢掉）；但 lark-cli、node、claude 所在的目录排最前，通常是可写的 ~/.local/bin，能写那里的程序就能顶替它。存量，没改'
CLAUDE = 'Claude Code 按名字起是设计：tasks.py 导入时把 updates.py 测过的那一版所在目录排到 PATH 最前（目录可写，同上）。存量，没改'
WRAP = '包装函数，程序由调用方给（调用方里的裸名不在静态看得见的范围）'
BWRAP = 'box 是沙箱参数，头是 bwrap 的路径（tasks_box._sandbox）'
BIN = '程序是 bin() 的结果：配置里的 bin 或 _which_secure 找到的，都取了真实路径'
GATE = '只问装没装，不用它的结果去起它；真起 bwrap 的两处在 tasks_box._sandbox、probe_box'
RUN_BWRAP = '查到就拿来当 bwrap 的路径起：服务的 PATH 只有绝对目录，但可写目录排最前，能写那里的程序就能顶替它。存量，没改'
HOOK_CMD = '实例护栏的钩子命令，整串交给 /bin/sh；命令里的解释器是绝对路径（scaffold 写 claude-settings.json 时用服务的 Python）'
PASSED_PY = '解释器由外壳的 $1 传进来；生产命令里是 sys.executable（agents.agy_hook_cmd、devin_hook_cmd），外壳本身见下面的 PATH 投毒测试'
GIT_HOOK = 'git 钩子里按名字起 git：跑钩子的 git 已经把它自己的目录放进 PATH'

# (文件, 作用域, 类别, 写法) -> (处数, 为什么留着)。处数是同一作用域里同样写法出现几次。
# 只许减：改掉一处就删这一条，COUNT 跟着减；挪了位置或改了写法就改这一条，COUNT 不变。
LEGACY = {
    ('app/actions.py', 'execute', 'spawn', 'script or a["script"]'): (1, '动作表里登记的脚本整串交给 /bin/sh：脚本写在本仓库，不是按名字找的程序'),
    ('app/agent_updates.py', 'run', 'spawn', 'cmd'): (1, WRAP + '；调用方给的是 argv0() 解析出的程序（配置的 bin 或 _which_secure）'),
    ('app/agent_updates.py', 'guard_workspace', 'spawn', 'git'): (2, BY_NAME),
    ('app/agent_updates.py', 'run_group', 'spawn', 'argv'): (1, WRAP + '；探针程序的 argv 由调用方给，头是 argv0() 解析出的程序'),
    ('app/agent_updates.py', 'acp_probe', 'spawn', 'argv'): (1, WRAP + '；同 run_group，头是 argv0() 解析出的程序'),
    ('app/agents.py', '_which_secure', 'path', 'os.environ.get("PATH", "")'): (1, '入口自己：PATH 只认绝对项，返回真实路径'),
    ('app/agents.py', '_spawn_group', 'spawn', 'argv'): (1, WRAP + '；同一个入口两种调用：只读清单（_cli_meta）三处都拿 self.bin() 当程序；零工具单轮（zero_launch）起的是看护进程（程序是 sys.executable），被测程序由看护用 execvp 起，命令由适配器的 zero_chat() 拼、别家是 bin() 的真实路径'),
    ('app/agents.py', 'ZCode.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'Agy.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'repo_root', 'spawn', 'git'): (1, BY_NAME),
    ('app/agents.py', 'Agy.usage', 'spawn', 'self.bin()'): (1, BIN),
    ('app/agents.py', 'Pi.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'Devin.ready', 'which', 'shutil.which("bwrap")'): (1, GATE),
    ('app/agents.py', 'Devin.usage', 'spawn', 'self.bin()'): (1, BIN),
    ('app/agents.py', 'summary', 'spawn', 'cmd'): (1, WRAP + '：智能体的命令由适配器的 command() 拼，别家是 bin() 的真实路径，Claude ' + CLAUDE),
    ('app/bridge_ambient.py', 'cc_run', 'spawn', 'cmd'): (1, WRAP + '：两处调用都是 br.base_cmd()；' + CLAUDE),
    ('app/bridge_channels.py', 'wecom_loop', 'spawn', 'node'): (1, BY_NAME),
    ('app/channels/base.py', 'im_cli', 'spawn', 'exe'): (1, WRAP + '；同一个入口两种调用：feishu.lark_cli 给字面量 lark-cli（服务里的发送和不在服务里的看门狗），wecom.wecom_cli 给字面量 wecom-cli（只有不在服务里的看门狗）；' + BY_NAME),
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
    ('app/devices.py', 'release', 'spawn', 'd["release"]'): (1, '实例配置里主人写的设备释放命令，整串交给 /bin/sh'),
    ('app/gate.py', 'run', 'spawn', 'box'): (1, BWRAP + '；不是定时任务时 box 是空列表，这时按名字起 bash，命令串里的 git 也按名字找'),
    ('app/hooks/agent_hook.py', 'main', 'spawn', 'h["command"]'): (1, HOOK_CMD),
    ('app/hooks/git/fcb-githook', 'q', 'spawn', 'git'): (1, GIT_HOOK),
    ('app/hooks/git/fcb-githook', 'push_diff', 'spawn', 'git'): (2, GIT_HOOK),
    ('app/hooks/git/fcb-githook', '<module>', 'spawn', 'hook'): (1, '转给仓库原来的钩子：路径取自 git config 的 hooksPath 或 --git-common-dir，相对的先并成绝对路径'),
('app/hooks/hook_supervisor.py', 'run_entry', 'spawn', 'py'): (1, PASSED_PY),
    ('app/hooks/wire_check.py', 'run_supervisor', 'spawn', 'cmd'): (1, PASSED_PY + '；cmd 是 [py, 监管程序, …]'),
    ('app/tasks_finish.py', 'guard_check', 'spawn', 'h["command"]'): (1, HOOK_CMD),
    ('app/review.py', 'fetch', 'spawn', 'git'): (2, BY_NAME),
    ('app/scheduler.py', 'probe', 'which', 'shutil.which("prlimit")'): (2, '同一行两处：查到就拿来当 prlimit 的路径起（下一处）；PATH 带相对项时会认工作区里的假程序。存量，没改'),
    ('app/scheduler.py', 'probe', 'spawn', 'lim'): (1, 'lim 的头是上一处查到的 prlimit；没有 prlimit 时 lim 是空列表，头是 box 的（' + BWRAP + '），box 也是空列表时是 /bin/sh'),
    ('app/skillhub.py', 'write_exclude_result', 'spawn', 'git'): (1, BY_NAME),
    ('app/skillhub.py', 'git_link_clean', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks.py', '<module>', 'path', 'os.environ.get("PATH", "")'): (2, '不是查程序：看机器人用的 Claude 目录在不在 PATH 里，好把它排到最前'),
    ('app/tasks.py', '<module>', 'path', 'os.environ["PATH"]'): (1, '不是查程序：改 PATH，把机器人用的 Claude 目录排到最前'),
    ('app/tasks.py', 'agent_unbox', 'spawn', 'box'): (1, BWRAP + '；box 是空的时候上一行就返回了，到不了这里'),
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
    ('app/tasks_box.py', 'clone_git', 'spawn', 'box'): (1, BWRAP + '；box 是空的时候上一行就返回空'),
    ('app/tasks_box.py', 'clone_fetch', 'spawn', 'git'): (1, BY_NAME),
    ('app/tasks_cloud.py', 'cloud_launch', 'spawn', 'claude'): (1, CLAUDE),
    ('app/tasks_finish.py', '_gh', 'spawn', 'cmd'): (1, WRAP + '：cmd 是平台对象（app/platforms/github.py）给的 gh pr list，头是字面量 gh；' + BY_NAME),
    ('app/tasks_finish.py', 'create_mr', 'spawn', 'subprocess.run'): (1, WRAP + '：subprocess.run 当执行器交给平台对象，它拼的 gh pr create 头是字面量 gh（app/platforms/github.py）；' + BY_NAME),
    ('app/tasks_run.py', 'shell_box_env', 'path', 'base.get("PATH")'): (1, '不是查程序：MR6 审查后裁定 2 只把原 PATH 作为白名单变量原样放进箱内环境'),
    ('app/tasks_run.py', 'shell_box_env', 'path', '{"PATH": str(base.get("PATH") or "/usr/bin:/bin"), "HOME": home, "LANG": str(base.get("LANG") or "C.UTF-8"), "TERM": str(base.get("TERM") or "xterm")}'): (1, '同上一处：箱内环境字典显式只收 PATH/HOME/LANG/TERM 这四个白名单变量'),
    ('app/tasks_run.py', 'compact_task', 'spawn', 'box'): (1, BWRAP + '；不是定时任务时 box 是空列表，这时头是 cmd 的，也就是按名字起的 claude'),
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
    ('app/updates.py', 'up_claude', 'path', 'PATH=claude_exe(v) + os.pathsep + env.get("PATH", "")'): (1, '不是查程序：给子进程的环境里把新的 Claude 目录排到 PATH 最前'),
    ('app/updates.py', 'up_claude', 'path', 'env.get("PATH", "")'): (1, '同上一处：读出原来的 PATH 是为了接在后面'),
    ('app/upgrade.py', 'sh', 'spawn', 'cmd'): (1, WRAP + '：调用方按名字起 git，另有两处是 sys.executable'),
    ('app/upgrade.py', 'missing_deps', 'which', 'shutil.which'): (1, '依赖检查只问装没装，不起程序'),
}
COUNT = 88   # 登记的总处数，等于 LEGACY 里处数的和。只许减


class ScannerRulesTest(unittest.TestCase):
    """扫描器自己的规矩：每条写法的正反例。改坏一条规则，这里先红。"""

    def findings(self, src):
        return sorted((kind, text) for _, _, kind, text, _, _ in scan_source(textwrap.dedent(src)))

    def check(self, src, want):
        with self.subTest(src=src): self.assertEqual(self.findings(src), want)

    def test_which_reference_is_flagged_however_it_is_spelled(self):
        """调用、模块别名、起别名、默认参数、from import、动态拿到的模块、__dict__、getattr：引用处就报；别名、导入连同用它的调用也各报一处。"""
        for src, want in [
            ('import shutil\nshutil.which("bwrap")\n', [('which', 'shutil.which("bwrap")')]),
            ('import shutil as S\nS.which("node")\n', [('which', 'S.which("node")')]),
            ('import shutil\nw = shutil.which\nx = w("git")\n', [('which', 'shutil.which'), ('which', 'w("git")')]),
            ('import shutil\ndef f(which=shutil.which):\n    return which("git")\n', [('which', 'shutil.which')]),
            ('from shutil import which as w\nw("git")\n', [('which', 'from shutil import which as w'), ('which', 'w("git")')]),
            ('from shutil import *\n', [('which', 'from shutil import *')]),
            ('import importlib\nimportlib.import_module("shutil").which("git")\n', [('which', 'importlib.import_module("shutil").which("git")')]),
            ('import functools, shutil\nfunctools.partial(shutil.which)("git")\n', [('which', 'shutil.which')]),
            ('import shutil\nshutil.__dict__["which"]("git")\n', [('which', 'shutil.__dict__["which"]')]),
            ('import shutil\ngetattr(shutil, "which")("git")\n', [('which', 'getattr(shutil, "which")')]),
            ('from distutils.spawn import find_executable\nfind_executable("git")\n', [('which', 'find_executable("git")'), ('which', 'from distutils.spawn import find_executable')]),
        ]: self.check(src, want)

    def test_spawn_function_is_flagged_when_mentioned_not_called(self):
        """当值传、存进变量或属性、当默认参数、walrus、循环变量：只要提到了就报，报的是那个函数。程序哪怕在别处是绝对路径也看不出。"""
        for src in [
            'import functools, subprocess\nG = functools.partial(subprocess.run)\nG(["/bin/true"])\n',
            'import subprocess, threading\nt = threading.Thread(target=subprocess.run, args=(["/bin/true"],))\nt.start(); t.join()\n',
            'import asyncio, subprocess\nasync def m():\n    await asyncio.to_thread(subprocess.run, ["/bin/true"])\nasyncio.run(m())\n',
            'import subprocess\nF = {"g": subprocess.run}\n',
            'import subprocess\nclass R:\n    run = staticmethod(subprocess.run)\n',
            'import subprocess\nclass R:\n    def __init__(self): self.run = subprocess.run\n',
            'import subprocess\ndef go(cmd, run=subprocess.run): run(cmd)\n',
            'import subprocess\nfrom typing import Callable\nrun: Callable = subprocess.run\n',
            'import subprocess\na = b = subprocess.run\n',
            'import subprocess\n(r := subprocess.run)(["/bin/true"])\n',
            'import subprocess\nfor run in (subprocess.run,): run(["/bin/true"])\n',
            'import subprocess\nrun = subprocess.run if True else None\n',
            'import subprocess\nlist(map(subprocess.run, [["/bin/true"]]))\n',
            'import subprocess\nr = subprocess.run\n',
        ]: self.check(src, [('spawn', 'subprocess.run')])
        for src, text in [   # 按属性名取出来的那两种：报的是取它的写法
            ('import subprocess\nsubprocess.__dict__["run"](["/bin/true"])\n', 'subprocess.__dict__["run"]'),
            ('import subprocess\ngetattr(subprocess, "run")(["/bin/true"])\n', 'getattr(subprocess, "run")'),
        ]: self.check(src, [('spawn', text)])

    def test_bare_program_name_is_flagged_in_every_spawn_api(self):
        """列表头、单个字符串、shell 命令串、关键字和 ** 字典、os 的 exec/spawn/posix_spawn、asyncio、事件循环、pty：程序是裸名字面量就报，报的是程序名。"""
        one = lambda p: [('spawn', p)]
        for src, want in [
            ('import subprocess\nsubprocess.run(["git", "status"], capture_output=True)\n', one('git')),
            ('import subprocess\nsubprocess.Popen("./x.sh")\n', one('./x.sh')),
            ('import subprocess\nsubprocess.run("git status", shell=True)\n', one('git')),
            ('import subprocess\nsubprocess.run(**{"args": ["git", "status"]})\n', one('git')),
            ('import subprocess as sp\nfrom os import system, popen\nsp.check_output(["npm", "install"])\nsystem("python3 x.py")\npopen("bwrap --version")\n',
             [('spawn', 'bwrap'), ('spawn', 'npm'), ('spawn', 'python3')]),
            ('from subprocess import *\nrun(["git", "status"])\n', one('git')),
            ('import asyncio, pty\nasyncio.create_subprocess_shell("git status")\nasyncio.create_subprocess_exec("node", "x.js")\npty.spawn(["sh"])\n',
             [('spawn', 'git'), ('spawn', 'node'), ('spawn', 'sh')]),
            ('import asyncio\nclass P(asyncio.SubprocessProtocol):\n    def process_{}(self): pass\nasync def m():\n    t, p = await asyncio.get_running_loop().subprocess_exec(P, "git", "status")\nasyncio.run(m())\n'.format('exited'), one('git')),
            ('import os\nos.execvp("python3", ["python3", "x"])\nos.spawnv(os.P_WAIT, "bwrap", ["bwrap"])\nos.posix_spawnp("git", ["git"], {})\n',
             [('spawn', 'bwrap'), ('spawn', 'git'), ('spawn', 'python3')]),
            # os 的 exec、spawn：程序是绝对路径，可参数列表里是 sh -c、env，后面那个词照样经 PATH 找
            ('import os\nos.execv("/bin/sh", ["sh", "-c", "git status"])\n', one('git')),
            ('import os\nos.execl("/bin/sh", "sh", "-c", "git status")\n', one('git')),
            ('import os\nos.posix_spawn("/bin/sh", ["sh", "-c", "git status"], os.environ)\n', one('git')),
            ('import os\nos.spawnv(os.P_WAIT, "/bin/sh", ["sh", "-c", "git status"])\n', one('git')),
            ('import os\nos.execve("/bin/sh", ["sh", "-c", "git status"], os.environ)\n', one('git')),
            ('import os\nos.spawnl(os.P_WAIT, "/bin/sh", "sh", "-c", "git status")\n', one('git')),
            ('import os\nos.execvpe("/bin/sh", ["sh", "-c", "git status"], os.environ)\n', one('git')),
            ('import os\nos.spawnle(os.P_WAIT, "/bin/sh", "sh", "-c", "/usr/bin/env git status", os.environ)\n', one('git')),
            ('import pty\npty.spawn(["/bin/sh", "-c", "git status"])\n', one('git')),
        ]: self.check(src, want)

    def test_bare_name_after_an_absolute_head_is_flagged(self):
        """头是绝对路径，后面跟的才是经 PATH 找来起的程序：timeout、nohup、env 这些包装程序；sh -c 后面的命令串逐个命令位置看，
        嵌套的 sh -c、命令替换里的也算；os.system、getoutput、shell=True 的命令串第一个词是绝对路径也一样。"""
        one = lambda p: [('spawn', p)]
        for src, want in [
            ('import subprocess\nsubprocess.run(["/usr/bin/timeout", "30", "git", "status"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/usr/bin/nohup", "git", "status"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/" + "usr/bin/timeout", "-k", "2", "50", "git", "status"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "timeout 5 /bin/true"])\n', one('timeout')),
            ('import subprocess\nsubprocess.run(["/bin/bash", "-lc", "sleep 1"])\n', one('sleep')),
            ('import subprocess\nsubprocess.run(["/usr/bin/env", "-i", "HOME=/x", "python3", "x.py"])\n', one('python3')),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "/bin/true; git status"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "/usr/bin/env git status"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "/bin/sh -c \'git status\'"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "FOO=1 exec /bin/true && cd /x || /bin/echo \\"$(git status)\\" | /bin/cat"])\n', one('git')),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", "/bin/echo \\"a $(git status) b\\""])\n', one('git')),   # 双引号里的命令替换
            ('import os\nos.system("/bin/true; git status")\n', one('git')),
            ('import os\nos.system("cd /x && git status")\n', one('git')),
            ('import subprocess\nsubprocess.run("/bin/echo hi && git status", shell=True)\n', one('git')),
            ('import subprocess\nsubprocess.getoutput("/bin/true; git status")\n', one('git')),
            ('import subprocess\nsubprocess.run("/bin/sh -c " + "git status", shell=True)\n', one('git')),
        ]: self.check(src, want)

    def test_program_that_is_not_provably_absolute_is_flagged(self):
        """变量、拼接的左端、*展开、** 关键字、-c 后面不是字面量：看不出是不是绝对路径就报，报的是程序的写法。"""
        for src, want in [
            ('import subprocess\ndef run(cmd):\n    subprocess.run(cmd)\n', [('spawn', 'cmd')]),
            ('import subprocess\ndef f(box):\n    subprocess.run(box + ["git", "status"])\n', [('spawn', 'box')]),
            ('import subprocess\ndef g(lim, box):\n    subprocess.run(lim + box + ["/bin/sh", "-c", sc])\n', [('spawn', 'lim')]),
            ('import subprocess\nsubprocess.run(*cmd)\nsubprocess.run(args=cmd)\n', [('spawn', '*cmd'), ('spawn', 'cmd')]),
            ('import subprocess\nprog = "timeout"\nsubprocess.run([prog, "5"])\n', [('spawn', 'prog')]),
            ('import subprocess, os\nsubprocess.run([os.path.join(d, "claude"), "-p"])\n', [('spawn', 'os.path.join(d, "claude")')]),
            ('import subprocess\nsubprocess.run(["/bin/sh", "-c", cmd])\nsubprocess.run(["/usr/bin/env", *cmd])\n', [('spawn', '"/bin/sh"'), ('spawn', '"/usr/bin/env"')]),
            ('import subprocess\ndef f(cmd, **kw):\n    subprocess.run(cmd, **kw)\n', [('spawn', 'cmd')]),
            ('import subprocess\ndef g(**kw):\n    subprocess.run(**kw)\n', [('spawn', '**kw')]),
        ]: self.check(src, want)

    def test_provably_absolute_program_is_not_flagged(self):
        """以 / 开头的字面量、sys.executable、以它们开头的列表和加法左端、内层命令串全是绝对路径或内建命令：不报。"""
        for src in [
            'import subprocess\nsubprocess.run(["/bin/sh", "-c", "/usr/bin/git status"])\n',
            'import subprocess, sys\nsubprocess.run([sys.executable, "x.py"], shell=False)\n',
            'import subprocess, sys\nsubprocess.run([sys.executable, "-c", "import os"])\n',   # python -c 后面是代码，不是程序名
            'import subprocess, sys\nsubprocess.run([os.path.realpath(sys.executable), "x.py"])\n',
            'import subprocess\nsubprocess.run(["/usr/bin/env", "/abs/prog", "x"])\nsubprocess.run(["/bin/sh", "/abs/x.sh"])\nsubprocess.run(["/bin/sh", "-c", "/abs/prog x"])\n',
            'import subprocess\nsubprocess.run(["/usr/bin/timeout", "-k", "2", "50", "/abs/prog"])\n',
            'import subprocess\nsubprocess.run(["/usr/bin/git"] + args)\nsubprocess.run("/bin/true")\n',
            'import subprocess\nsubprocess.run("/usr/bin/git status", shell=True)\nsubprocess.getoutput("/bin/true")\n',
            'import subprocess\nsubprocess.run("/bin/sh -c " + "/abs/prog x", shell=True)\n',
            'import subprocess\nsubprocess.run()\n',
            'import os\nos.execl("/bin/sh", "sh", "-c", "/abs/prog x")\nos.execv("/bin/true", ["true"])\nos.spawnl(os.P_WAIT, "/usr/bin/env", "env", "-i", "/abs/prog")\n',
        ]: self.check(src, [])

    def test_entry_calls_and_variables_assigned_once_are_provably_absolute(self):
        """走入口的写法认得出：_exe(…)、_which_secure(…) 的返回值，只用它赋过一次的变量，它们开头的列表和拼接；空串也算（起不来，不会去 PATH 找）。"""
        for src in [
            'import subprocess, sys\ndef f(agents):\n    subprocess.run([agents._exe("claude"), "-p", "x"])\n',
            'import subprocess, sys\ndef f(agents):\n    exe = agents._exe("claude") if agents else ""\n    subprocess.run([exe, "-p", "x"])\n',
            'import subprocess, sys\ndef f():\n    exe = sys.executable or ""\n    subprocess.run([exe, "-p", "x"], timeout=5)\n',
            'import subprocess, sys\nPY = sys.executable\ndef f():\n    subprocess.run([PY, "-V"])\ndef g():\n    subprocess.run([PY, "-V"])\n',
            'import subprocess, os\ndef f():\n    subprocess.run([os.path.realpath(os.path.expanduser("~/.local/bin/x")), "-V"])\n',
            'import subprocess\ndef f(ag):\n    subprocess.run([ag._which_secure("git"), "status"])\n',
        ]: self.check(src, [])
        for src, text in [   # 认不出的：赋的不是这些、是参数、赋了两次、循环变量、元组赋值、nonlocal 改过、目录是拼出来的
            ('import subprocess, sys\ndef f(cmd):\n    exe = cmd\n    subprocess.run([exe, "-p"])\n', 'exe'),
            ('import subprocess, sys\ndef f(exe):\n    subprocess.run([exe, "-p"])\n', 'exe'),
            ('import subprocess, sys\ndef f(cmd):\n    exe = sys.executable\n    exe = cmd\n    subprocess.run([exe])\n', 'exe'),
            ('import subprocess, sys\ndef f(cmd):\n    for exe in cmd:\n        subprocess.run([exe])\n', 'exe'),
            ('import subprocess, sys\ndef f(cmd):\n    exe, other = sys.executable, cmd\n    subprocess.run([exe])\n', 'exe'),
            ('import subprocess, sys\ndef f(cmd):\n    exe = sys.executable\n    def g():\n        nonlocal exe\n        exe = cmd\n    subprocess.run([exe])\n', 'exe'),
            ('import subprocess, sys\ndef f(x):\n    subprocess.run([os.path.join(x, "claude"), "-p"])\n', 'os.path.join(x, "claude")'),
            ('import subprocess, sys\ndef f(x):\n    subprocess.run([os.path.abspath(x)])\n', 'os.path.abspath(x)'),
        ]: self.check(src, [('spawn', text)])

    def test_reading_or_writing_path_is_flagged(self):
        """下标、.get/.pop/.putenv/__getitem__（对象是什么都行）、字典字面量里的 "PATH" 键、关键字参数 PATH=。"""
        for src, want in [
            ('import os\nos.environ.get("PATH", "").split(os.pathsep)\n', [('path', 'os.environ.get("PATH", "")')]),
            ('import os\nos.environ["PATH"] = d + os.pathsep + os.environ["PATH"]\n', [('path', 'os.environ["PATH"]'), ('path', 'os.environ["PATH"]')]),
            ('import os\nif "PATH" in os.environ: os.environ.pop("PATH")\nos.getenv("PATH")\n', [('path', 'os.environ.pop("PATH")'), ('path', 'os.getenv("PATH")')]),
            ('import os\nos.putenv("PATH", ".:" + os.defpath)\n', [('path', 'os.putenv("PATH", ".:" + os.defpath)')]),
            ('from os import environ, getenv\nenviron.get("PATH")\ngetenv("PATH")\n', [('path', 'environ.get("PATH")'), ('path', 'getenv("PATH")')]),
            ('import os\np = dict(os.environ)["PATH"]\n', [('path', 'dict(os.environ)["PATH"]')]),
            ('import os\nenv = dict(os.environ)\nenv["PATH"] = "/x:" + env["PATH"]\n', [('path', 'env["PATH"]'), ('path', 'env["PATH"]')]),
            ('import os\nos.environ.update({"PATH": "/x"})\n', [('path', '{"PATH": "/x"}')]),
            ('import os, subprocess\nsubprocess.run(["/bin/true"], env={"PATH": "."})\n', [('path', '{"PATH": "."}')]),
            ('import os\np = os.environ.copy().get("PATH")\n', [('path', 'os.environ.copy().get("PATH")')]),
            ('import os\np = os.environ.__getitem__("PATH")\n', [('path', 'os.environ.__getitem__("PATH")')]),
            ('import os, subprocess\nsubprocess.run(["/bin/true"], env=dict(os.environ, PATH="/x"))\n', [('path', 'PATH="/x"')]),
            ('import os\nos.environ["HOME"]\nos.environ[k]\nos.getenv("HOME")\nos.environ.items()\n', []),
        ]: self.check(src, want)

    def test_module_aliases_are_resolved(self):
        """import as、from import、赋值起别名（含一次赋两个）都顺着找回原函数；跟它无关的同名函数不报。"""
        for src, want in [
            ('import subprocess as sp, os as o\nsp.Popen(["git"])\no.system("sleep 1")\n', [('spawn', 'git'), ('spawn', 'sleep')]),
            ('import subprocess, os\nfrom os import environ\nrun, Popen = subprocess.run, subprocess.Popen\nenviron.get("PATH")\nPopen(["git"])\n',
             [('path', 'environ.get("PATH")'), ('spawn', 'git'), ('spawn', 'subprocess.Popen'), ('spawn', 'subprocess.run')]),   # 起别名那两处照报，调用处顺着找回原函数
            ('def run(cmd):\n    return cmd\nx = run(["git"])\n', []),
        ]: self.check(src, want)

    def test_scope_and_lines_are_reported(self):
        rows = scan_source('import subprocess\nclass A:\n    def cli(self, run=subprocess.run):\n        subprocess.run(["git", *a])\n')
        self.assertEqual(sorted((r[1], r[2], r[3], r[4]) for r in rows), [('A.cli', 'spawn', 'git', 4), ('A.cli', 'spawn', 'subprocess.run', 3)])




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

    def test_python_files_without_py_suffix_are_scanned(self):
        """git 钩子 fcb-githook 没有 .py：按 shebang 认出来，不然里面按名字起 git 的写法就没人登记。"""
        self.assertEqual([p.relative_to(ROOT).as_posix() for p in python_sources() if p.suffix != '.py'], ['app/hooks/git/fcb-githook'])


# app/ 下的外壳脚本 -> 它服务的智能体。接口同 agy_hook.sh：$1 Python 解释器、$2 入口、$3 总时限，标准输入是事件
HOOK_SHELLS = {'app/hooks/agy_hook.sh': 'agy', 'app/hooks/devin_hook.sh': 'devin'}
MARK = 'YB-HOOK-RESULT-V1 '
TRACE = 'YBTRACE<'          # 给 bash -x 当 PS4：每行追踪以它开头，嵌套一层多印一个首字母
BASH = shutil.which('bash') or '/bin/bash'
NOWHERE = '/nonexistent'    # PATH 上什么都没有：外壳要去 PATH 取程序，要么追踪里露出来，要么起不来
SH_KEYS = {'case', 'for', 'if', 'then', 'elif', 'else', 'fi', 'while', 'until', 'do', 'done', 'in', 'function', 'select', 'time', '[[', ']]', '{', '}', '!', 'coproc'}


def app_shells():
    """app/ 下现有的外壳脚本（app/**/*.sh）。"""
    return sorted(p.relative_to(ROOT).as_posix() for p in repo_files('app') if p.suffix == '.sh')


def traced_commands(stderr):
    """bash -x 的追踪里，shell 去起的命令词。不靠外部程序的名单：PATH 上什么都没有，追踪里不是赋值、不是内建命令或关键字、
    不以 / 开头的词，都是去 PATH 上找的。exec、command 后面的词才是程序。"""
    used = []
    for line in stderr.splitlines():
        m = re.match(r'Y*' + re.escape(TRACE) + r'(.*)$', line)
        if not m: continue
        try: words = shlex.split(m.group(1))
        except ValueError: words = m.group(1).split()
        words = [w for w in words if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*\+?=.*', w)]   # 赋值：bash 把赋值前缀单独印一行
        if words[:1] == ['command'] and words[1:2] and words[1] in ('-v', '-V'): continue     # command -v 只问在不在，不起
        if words[:1] and words[0] in ('exec', 'command'): words = [w for w in words[1:] if not w.startswith('-')]
        if not words: continue
        w = words[0]
        if w in SH_BUILTIN or w in SH_KEYS or w.startswith('/') or w in ('&&', '||', ';', '|', '&'): continue
        used.append(w)
    return used


class HookShellPathTest(unittest.TestCase):
    """钩子外壳只用绝对路径的 Python 和 sh 内建命令，不从 PATH 取程序。#135 第一轮的外壳从 PATH 取 timeout：
    在服务 PATH 最前面的 ~/.local/bin 放一个假 timeout，护栏就变成放行。"""

    def run_shell(self, d, shell, entry_body, path, py=None, trace=False):
        entry = Path(d) / 'entry.py'; entry.write_text(entry_body)
        cmd = ([BASH, '--posix', '-x'] if trace else ['/bin/sh']) + [str(ROOT / shell), py or sys.executable, str(entry), '5']
        r = subprocess.run(cmd, input='{}', capture_output=True, text=True, env=dict(os.environ, PATH=path, PS4=TRACE), cwd=d, timeout=60)
        return r.returncode, r.stdout, r.stderr

    def check(self, got, want, used, label):
        self.assertEqual(used, [], f'{label}：外壳用到了 PATH 上的程序 {used}')
        rc, out = got
        self.assertTrue(out == '' or (out.endswith('\n') and out.count('\n') == 1), f'{label}：外壳输出不是恰好一行：{out!r}')
        self.assertEqual((rc, json.loads(out) if out else None), want, label)

    def test_every_shell_under_app_is_registered(self):
        """app/ 下新增外壳脚本要先登记：登记了的才过下面那条测试。"""
        self.assertEqual(app_shells(), sorted(HOOK_SHELLS), 'app/ 下的外壳脚本和 HOOK_SHELLS 对不上：新加的补进去（写明它服务哪家智能体），让它过这条测试；删掉的把这一条删掉')

    def test_hook_shells_do_not_take_programs_from_path(self):
        allow, deny = MARK + '{"decision":"allow"}', MARK + '{"decision":"deny","reason":"x"}'
        with tempfile.TemporaryDirectory() as d:
            fakebin, log = Path(d) / 'fakebin', Path(d) / 'path-used.log'
            fakebin.mkdir()
            f = fakebin / 'timeout'   # #135 第一轮的写法：PATH 最前面的假 timeout，一被用就记一笔并回“放行”
            f.write_text('#!/bin/sh\nprintf \'%s\\n\' timeout >> "' + str(log) + '"\nprintf \'%s\\n\' \'{"decision":"allow"}\'\nexit 0\n')
            f.chmod(0o755)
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
                    py = '/nonexistent/python3' if label == '解释器不存在' else None
                    with self.subTest(shell=shell, case=label, how='PATH 上什么都没有，bash 追踪'):
                        rc, out, err = self.run_shell(d, shell, body, NOWHERE, py, trace=True)
                        self.check((rc, out), want, traced_commands(err), f'{shell} {label}：外壳从 PATH 取了程序 {traced_commands(err)}')
                    with self.subTest(shell=shell, case=label, how='PATH 上什么都没有，/bin/sh'):
                        self.check(self.run_shell(d, shell, body, NOWHERE, py)[:2], want, [], f'{shell} {label}')
                    with self.subTest(shell=shell, case=label, how='PATH 最前放假 timeout'):
                        if log.exists(): log.unlink()
                        got = self.run_shell(d, shell, body, f'{fakebin}{os.pathsep}{os.environ["PATH"]}', py)
                        self.check(got[:2], want, log.read_text().split() if log.exists() else [], f'{shell} {label}（PATH 最前放假 timeout）')


if __name__ == '__main__':
    unittest.main()
