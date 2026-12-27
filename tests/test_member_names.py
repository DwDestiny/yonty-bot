"""成员的名字（#134）：成员表的键不动，名字是记录里的字段；按键取人、按名字找人、给人看的名字都只走 members.py 门面里的“名字入口”（实现分在 members_names_store.py 与 members_names_lookup.py）。

Input:  test_acc_member_names 的底座（临时实例：scaffold 生成，Claude、lark-cli 都是假的）；退回测试用 git worktree 检出上一个发布 tag 的代码
Output: unittest 结果
Pos:    tests/ 下的行为测试。验收测试 test_acc_member_names.py 按约定写、不许改；这里是实现这一侧补的：
        名字入口自己的规矩（键不变、新名字的规则和唯一、默认名字、占位名、找不到时不猜）、改掉的名字在每一个入口都不认、
        新来的成员用了退场成员的名字（写的名字归在岗的那个，存下来的引用还认原来的键）、重名不卡死（退回以后旧版建了同名的成员）、
        存下来的“发给”是键（定时运行投给谁以它为准，老数据里按名字认到的成员建得比引用晚的不认）、企微引用回复按发出时的署名和正文找记录、
        改名后任务书里给人读的那句写当前名字、静态棘轮（app/ 里摸成员表、读名字字段、拿名字或键去比、把键拼进字符串，只许在名字入口那一段里）、
        结构测试（写进存储的成员引用字段，值必须是键）、写盘前核对（静态棘轮看不见的写法由它兜底）、
        退回上一个版本读得懂这个版本写出的状态。

静态棘轮看得见什么写在下面“静态棘轮”一段的开头。看不见的（知道，不要求堵；审查的时候靠人）：
  - 变量不叫约定俗成的名字、也不是直接从 members 取出来的成员记录：x = fetch(); f"{x['name']}"。
    “拿键去比”不管记录的来历（任何 ["name"]、["member"] 都算），“把键拼进字符串”只认得出来历明确的成员记录
  - 跨行拆开的字面量；用 %、.format、"".join、变量拼出来的 "members"、"display"；转成 bytes、反转、编码以后再当键
  - 把成员表转存到别的文件再读，或经 JSON 来回一趟；exec、importlib 动态取模块；函数指针中转（g = M.get; g(tk, x)）
  - 语法树只看同一个函数里和它外层的直接赋值：a = b = …、三元、在容器里转一手、当参数传进另一个函数再回来，都不追
  - 入口段（app/members_names_store.py 与 app/members_names_lookup.py 里 BEGIN、END 两行标记之间；对外调用仍经 app/members.py 门面）里的代码不查：那里本来就要下标成员表。别的字典碰巧也有 members 这个键（飞书任务），
    所以 .get("members") 只认得出历的：连着调用写的、load 的结果存进变量的；来历认不出的（参数、飞书任务的对象）不查
  - 标记要完好：两行标记被注掉，入口段的代码就按入口外查，会报一片；少了一行标记，守标记的那条测试先红。标记被人挪到别的位置，靠人审

静态棘轮只认写法，换个写法（dict([...])、位置参数的 update、setdefault、__setitem__、循环赋值、+=、经 or、三元、容器洗过）就看不见。
所以真正的硬拦在写入那一层：members.check_refs 在各个保存函数写盘前按同一张字段表核对落盘的内容，值是成员的名字却不是键就拒写
（下面“写盘前核对”一组测试用这些写法经真的保存函数各试了一遍）。静态棘轮保留，只当提早提醒；它看不见的写法由运行时核对兜底。
口径（主幕僚认可）：写盘前核对只拦这次新写进去的值，盘上同一个位置原来就有的不重新判；谁的名字都不是的悬空写法放过，读的时候按找不到处理。
核对接在 fsio 的写入口上（write、append、create，和 wfpath.write_atomic），按“文件 → 成员引用字段表”查、容器里面递归；
结构测试 StateWriteRatchet 管着 app/ 里自己开写句柄的写法：每一处都要登记，state/ 下的文件只能经 fsio 落盘。
它看不见的写法（别名、os.write、子进程写、转一手的句柄）写在下面那一段的开头，不追；经 fsio 写进去的内容由落盘口的运行时核对兜底，
真正绕开 fsio 的直写两边都看不见，靠另一套棘轮和人读登记理由。

结构测试（下面“结构测试”一段）查写进存储的成员引用字段里存的是不是键：字段表 REF_FIELDS（to、dest、recipient、subject、member、parent、
scope_member、to_member，新加的成员引用字段登记进去）；表外的字段写了名字也红，给人看的字段登记在 DISPLAY_KEYS。看不见的：经函数参数
转一手再存下来的（P.ask(subject=…)、create(**kw)）；拿元组、字典推导拼出来的字典；给人看的字段里恰好叫 name 的；
owner（这个仓库里它只是“是不是主人”的布尔标记，没有指成员的 owner 字段）。
"""
import ast
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_acc_member_names as AN  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
BEGIN, END = "# <名字入口>", "# </名字入口>"
ENTRY_FILES = ("app/members_names_store.py", "app/members_names_lookup.py")


def app_py_files(root):
    """要扫的 app/**/*.py：真仓库只取 git 管的文件；root 是合成夹具时才按目录遍历。"""
    if root == ROOT: return [p for p in TB.repo_files('app') if p.suffix == '.py']
    return sorted((root / 'app').rglob('*.py'))


# ---------- 静态棘轮：扫 app/ 里“摸成员表、读名字字段、拿名字或成员的键去比、把键拼进字符串”的写法 ----------
# 每个文件查两遍：按行跑正则（RULES 里带正则的条目），再按语法树看一层变量的来历（RULES 里 scope 是 ast 的条目，实现在 _ast_hits）。
# 看得见的（看不见的写在文件头）：
#   - 摸成员表：["members"]；连着调用写的 .get("members")（load(tk).get("members")）；json.load、load 的结果存进变量再 .get("members")。
#     名字入口部件（members_names_store.py、members_names_lookup.py）之外的任何一处；入口部件里入口段之外对条目的 [k]、.get、.pop、.setdefault
#   - 名字入口部件之外的字面量 members.json（不经过入口直读、直写；入口部件自己写这个文件名不算，它就是管这个文件的）
#   - 字面量 "display"（名字字段）。同一行里拆开写的字面量（["mem" "bers"]、m.get("disp" "lay")）先拼回来再查
#   - display(...) 的结果拿去 ==、!=、in，或拿去 startswith、match 这些
#   - 成员的键（["name"]、.get("name")、["member"]、dict.get(x, "name")、itemgetter("name")）拿去和请求、消息里截出来的文字、字面量比：
#     直接比算，隔一个变量也算（k = req.get("member") … m["name"] == k；who = mh.group(1) … r["from"].get("member") == who；
#     NAME = operator.itemgetter("name") … NAME(m) == req.get("member")），看的是同一个函数里和它外层的直接赋值；in [请求里的名字] 也算
#   - getattr 读 name、member、display；对象是成员记录、成员模块而字段名不是字面量（for n in 模块.__all__ 绑回名字的循环不算）；
#     成员记录 .get(键是个变量)；直接 import 成员模块；用常量（值是 name、member、display）当键
#   - 把成员的键拼进字符串：f-string、+ 拼接、%、.format、.join。成员记录认两种来历：约定俗成的变量名（m、cm、pm、lm、wm、mm、mem、member；
#     同一个函数里明写着它是从别处循环出来、赋值来的，就不算），或者从 members（含部件里的 mb 门面代理）的 get、by_name、of_task、lead_of、live 取出来的
# “入口段”是 app/members_names_store.py 与 app/members_names_lookup.py 里 BEGIN、END 两行标记之间的代码（对外调用仍经 app/members.py 门面），那里不查
KEYS = ("name", "member", "display")   # 成员记录的键（name）、任务里的 member、名字字段（display）
TYPED_VARS = ("req", "argv", "text", "content", "raw", "body", "msg", "word", "arg", "line", "token", "prefix", "said")   # 请求、消息里截出来的文字
MEMBER_BASES = ("m", "cm", "pm", "lm", "wm", "mm", "mem", "member")   # 约定俗成的成员记录变量名
MEMBER_GETTERS = ("get", "by_name", "of_task", "lead_of", "live")      # members 上取成员记录的函数
MODULES = ("M", "mm", "members", "mem", "mb")                         # 指向成员模块的变量名（mb 是部件里的 members 门面代理）
LOADERS = ("load", "loads")                                            # 读整份文件进来的函数名
TABLE = re.compile(r"""\[\s*["']members["']\s*\]|\)\s*\.\s*get\(\s*["']members["']""")
TABLE_ITEM = re.compile(r"""\[\s*["']members["']\s*\]\s*(?:\[|\.get\(|\.pop\(|\.setdefault\()""")
RAWFILE = re.compile(r"""members\.json""")
FIELD = re.compile(r"""["']display["']""")
CMP = r"(?:==|!=|\bnot\s+in\b|\bin\b)"
SHOWN = r"(?:[A-Za-z_][\w.]*\.)?display\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)"
KEYREAD = r"""(?:\[\s*["'](?:name|member)["']\s*\]|\.\s*get\(\s*["'](?:name|member)["'](?:\s*,[^()]*)?\)|\bget\(\s*[\w.]+\s*,\s*["'](?:name|member)["'](?:\s*,[^()]*)?\))"""
TYPED = r"""(?:(?:\[\s*)?(?<![\w.])(?:req|argv|text|content|raw|body|msg|word|arg|line|token|prefix|said)\b|[\w.]*\.group\(\s*\d*\s*\)|["'][^"'\n]+["'])"""
SEARCH = r"\.(?:startswith|endswith|find|rfind|index|count|split|rsplit|match|fullmatch|search|replace|strip)\("
R_TABLE_ITEM, R_TABLE, R_FILE, R_FIELD = "按名字下标成员表的条目", "在名字入口之外摸成员表", "不经过入口直读、直写 members.json", "读名字字段 display"
R_NAME, R_KEY = "拿名字去比", "拿成员的键去比请求、消息里截出来的文字或字面量"
R_KEY_RELAY = R_KEY + "（隔一个变量也算）"
R_TEXT, R_GETATTR, R_CONST, R_IMPORT = "把成员的键拼进字符串", "getattr 读成员的键、名字字段，或者字段名不是字面量", "用常量当字段的键", "在名字入口之外直接 import 成员模块"
# (规矩, 管哪种文件, 正则)。members 只管名字入口部件（ENTRY_FILES），others 只管别的文件，all 都管，ast 走语法树
RULES = (
    (R_TABLE_ITEM, "members", TABLE_ITEM),
    (R_TABLE, "others", TABLE),
    (R_TABLE, "ast", None),
    (R_FILE, "others", RAWFILE),
    (R_FIELD, "all", FIELD),
    (R_NAME, "all", re.compile(SHOWN + r"\s*" + CMP)),
    (R_NAME, "all", re.compile(CMP + r"\s*" + SHOWN)),
    (R_NAME, "all", re.compile(SEARCH + r"\s*" + SHOWN)),
    (R_KEY, "all", re.compile(KEYREAD + r"\s*" + CMP + r"\s*" + TYPED)),
    (R_KEY, "all", re.compile(TYPED + r"\s*" + CMP + r"\s*" + KEYREAD)),
    (R_KEY, "all", re.compile(SEARCH + r"[^()\n]*" + KEYREAD)),
    (R_KEY_RELAY, "ast", None),
    (R_TEXT, "ast", None),
    (R_GETATTR, "ast", None),
    (R_CONST, "ast", None),
    (R_IMPORT, "ast", None),
)
HOW = ("按键取记录用 members.get(tk, 键)；人写的名字找人用 members.resolve(tk, 名字) 或 members.by_name(tk, 名字)；存下来的引用用 "
       "members.by_ref(tk, 写法)；要显示名字用 members.display(记录)、members.name_of(tk, 键)；改记录用 members.patch、create、editing")
# 登记的例外：这里拼的不是给人看的名字，是内部标识，成员改名它不变。只许减少（下面有测试守着）
EXCEPTIONS = (
    ("app/agent_updates.py", 'if r["name"] == "claude" or not r["new"]', "各家 Agent 程序的名字"),
    ("app/bridge_marks.py", 'x.get("name") == "Bash"', "流里工具调用的工具名"),
    ("app/tasks_run.py", 'if b.get("name") == "TodoWrite":', "流里工具调用的工具名"),
    ("app/bridge_marks.py", '"sender_id": "member:" + m["name"]', "sender_id 是内部标识；同一个字典里的 sender_name 写的是名字"),
    ("app/members_profile.py", 'key = f"{m[\'name\']}:{ag}:{r[\'ignored\']}"', "提示只发一次用的内部标识"),
    ("app/rules_size.py", 'who = getattr(agent, "name", "") or name', "智能体适配器类的 name（哪一家智能体），不是成员"),
)
_LIT = r"""(?:"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')"""
_PAIR = re.compile(r"(" + _LIT + r")(\s+)(" + _LIT + r")")


def _join_literals(line):
    """"mem" "bers" → "members"：同一行里相邻两个字面量中间只有空白，就是在拼一个键，拼成一个再查。前面带 f、r 这类前缀的不拼。"""
    at = 0
    while (m := _PAIR.search(line, at)):
        if m.start(1) > 0 and (line[m.start(1) - 1].isalnum() or line[m.start(1) - 1] == "_"): at = m.start(3); continue
        try: joined = repr(ast.literal_eval(m.group(1)) + ast.literal_eval(m.group(3)))
        except (ValueError, SyntaxError): at = m.start(3); continue
        line, at = line[:m.start(1)] + joined + line[m.end(3):], m.start(1) + len(joined)
    return line


def code_only(path):
    """源码去掉注释和 docstring 以后的各行（行号不变；同一行里拆开写的字面量拼回来）：棘轮只看代码，
    注释、docstring 里举例写的旧写法不算。跨行拆开的字面量拼不回来（写在文件头的“看不见的”里）。"""
    src = path.read_text(encoding='utf-8')
    lines = [list(l) for l in src.splitlines()]
    toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    hide = [t for t in toks if t.type == tokenize.COMMENT]
    for i, t in enumerate(toks):
        if t.type != tokenize.STRING: continue
        j = i - 1
        while j >= 0 and toks[j].type in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING): j -= 1
        if (j < 0 or toks[j].type == tokenize.NEWLINE) and toks[i + 1].type == tokenize.NEWLINE: hide.append(t)   # docstring：独占一个语句的字符串
    for t in hide:
        (r0, c0), (r1, c1) = t.start, t.end
        for r in range(r0 - 1, r1):
            ln = lines[r]
            for c in range(c0 if r == r0 - 1 else 0, min(c1 if r == r1 - 1 else len(ln), len(ln))): ln[c] = ' '
    return [_join_literals(''.join(l)) for l in lines]


def _lit(n): return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def _idx(e): return e.slice.value if e.slice.__class__.__name__ == "Index" else e.slice


def _module(n): return (isinstance(n, ast.Name) and n.id in MODULES) or (isinstance(n, ast.Attribute) and n.attr == "members")


def _rooted(e, names):
    """e 的根是不是 names 里的变量：req.get("x")、req["x"]、req.attr。"""
    while isinstance(e, ast.Attribute) or isinstance(e, ast.Subscript) or isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute):
        e = e.func.value if isinstance(e, ast.Call) else e.value
    return isinstance(e, ast.Name) and e.id in names


def _classify(e, env, rel):
    """一个表达式是什么：(种类, 记录是不是有来历的成员记录)。种类：key 成员记录的键、keyfn 读键的函数、typed 请求、消息里截出来的文字或
    字面量、name 名字、member 成员记录、table 成员表、key-const 当键用的常量、module 成员模块、loaded 读出来的整份文件、
    unknown 来历不明的循环变量、module-attr 绑回模块名字的循环变量；认不出是空串。env 是这个作用域里变量各自的种类（见 _own）。"""
    if isinstance(e, ast.Name):
        if e.id in env: return env[e.id], False
        if e.id in TYPED_VARS: return "typed", False
        if e.id in MEMBER_BASES: return "member", True
        return "", False
    if isinstance(e, ast.Constant): return ("typed" if isinstance(e.value, str) and e.value else ""), False
    if isinstance(e, ast.BoolOp): return ("member" if any(_classify(v, env, rel)[0] == "member" for v in e.values) else ""), False
    if isinstance(e, ast.Subscript):
        bk, bmem = _classify(e.value, env, rel)
        k = _lit(_idx(e))
        if bk == "typed": return "typed", False
        if k == "display": return "name", bmem or bk == "member"
        if k in KEYS: return "key", bmem or bk == "member"
        return bk, False
    if isinstance(e, ast.Call):
        f = e.func
        if isinstance(f, ast.Name):
            if env.get(f.id) == "keyfn": return "key", any(_classify(a, env, rel)[1] for a in e.args)
            if rel in ENTRY_FILES and f.id in MEMBER_GETTERS: return "member", True
        if isinstance(f, ast.Attribute):
            bk, bmem = _classify(f.value, env, rel)
            if f.attr == "get" and e.args and _lit(e.args[0]) == "members": return ("table" if bk == "loaded" or isinstance(f.value, ast.Call) else bk), False
            k = _lit(e.args[0]) if f.attr == "get" and e.args else None
            if k == "display": return "name", bmem
            if k in KEYS or (f.attr == "get" and e.args and _classify(e.args[0], env, rel)[0] == "key-const"): return ("typed" if bk == "typed" else "key"), bmem or bk == "member"
            if f.attr == "get" and isinstance(f.value, ast.Name) and f.value.id == "dict" and len(e.args) > 1 and _lit(e.args[1]) in KEYS:
                return "key", _classify(e.args[0], env, rel)[1]
            if f.attr in ("itemgetter", "attrgetter") and any(_lit(a) in KEYS for a in e.args): return "keyfn", False
            if f.attr in ("display", "name_of"): return "name", False
            if f.attr == "group": return "typed", False
            if f.attr in MEMBER_GETTERS and _module(f.value): return "member", True
            if bk == "keyfn": return "key", any(_classify(a, env, rel)[1] for a in e.args)
        if _rooted(e, TYPED_VARS): return "typed", False
        return "", False
    if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
        ks = {_classify(x, env, rel)[0] for x in e.elts}
        return next((k for k in ("key", "typed", "name") if k in ks), ""), False
    return "", False


def _set(t, kind, env):
    if isinstance(t, ast.Name): env[t.id] = kind
    elif isinstance(t, (ast.Tuple, ast.List)):
        for x in t.elts: _set(x, kind, env)
    elif isinstance(t, ast.Starred): _set(t.value, kind, env)


def _own(node, env, rel):
    """node 这一层（不进里层的函数、类）的赋值、循环变量、with … as，按出现的先后记下每个变量是什么（写在 env 里）。
    认不出来历的赋值记空串：这样的 m 不再当成成员记录（函数的参数没赋过值，照约定俗成算）。"""
    todo, i = list(ast.iter_child_nodes(node)), 0
    while i < len(todo):
        n = todo[i]; i += 1
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): continue
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            v = n.value
            loaded = isinstance(v, ast.Call) and (isinstance(v.func, ast.Attribute) and v.func.attr in LOADERS or isinstance(v.func, ast.Name) and v.func.id in LOADERS)
            kind = "key-const" if _lit(v) in KEYS else "module" if _module(v) else "loaded" if loaded else _classify(v, env, rel)[0]
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]): _set(t, kind, env)
        elif isinstance(n, ast.For) and isinstance(n.iter, ast.Attribute) and n.iter.attr == "__all__":
            _set(n.target, "module-attr", env)
        elif isinstance(n, (ast.For, ast.comprehension)):
            _set(n.target, _classify(n.iter, env, rel)[0] or "unknown", env)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            _set(n.optional_vars, _classify(n.context_expr, env, rel)[0], env)
        todo.extend(ast.iter_child_nodes(n))


def _ast_hits(tree, rel, entry, exc, raw):
    """按语法树查 RULES 里 scope 是 ast 的几条。entry：名字入口段的行号；exc：这个文件登记的例外；raw：源码各行。"""
    out = []

    def hit(n, name):
        if n.lineno not in entry and not any(f in raw[n.lineno - 1] for f in exc):
            out.append((rel, n.lineno, name, raw[n.lineno - 1].strip()[:120]))

    def kind(x, env): return _classify(x, env, rel)

    def keyy(x, env): return kind(x, env) == ("key", True)

    def into_text(n, env):
        """把成员的键拼进了字符串：f-string、+ 拼接、%、.format、.join。只和别的键拼（键 + 键）不算。"""
        if isinstance(n, ast.JoinedStr): return any(isinstance(v, ast.FormattedValue) and keyy(v.value, env) for v in n.values)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            ops, left = [n.right], n.left
            while isinstance(left, ast.BinOp) and isinstance(left.op, ast.Add): ops.append(left.right); left = left.left
            ops.append(left)
            return any(keyy(x, env) for x in ops) and any(kind(x, env)[0] not in ("key", "keyfn") for x in ops)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod) and isinstance(n.left, ast.Constant):
            return keyy(n.right, env) or isinstance(n.right, ast.Tuple) and any(keyy(x, env) for x in n.right.elts)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Constant) and n.func.attr in ("format", "join"):
            args = n.args + [kw.value for kw in n.keywords]
            if args and isinstance(args[0], (ast.GeneratorExp, ast.ListComp, ast.SetComp)): args = [args[0].elt]
            if args and isinstance(args[0], (ast.List, ast.Tuple)): args = args[0].elts
            return any(keyy(x, env) for x in args)
        return False

    def walk(n, env):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)): env = dict(env); _own(n, env, rel)
        if isinstance(n, ast.Compare):
            kinds = [kind(x, env)[0] for x in [n.left] + n.comparators]
            if "key" in kinds and "typed" in kinds: hit(n, R_KEY_RELAY)
            elif "name" in kinds and len(set(kinds) - {""}) > 1: hit(n, R_NAME)
        elif into_text(n, env): hit(n, R_TEXT)
        elif isinstance(n, ast.Name) and env.get(n.id) == "key-const": hit(n, R_CONST)
        elif rel not in ENTRY_FILES and kind(n, env)[0] == "table": hit(n, R_TABLE)
        elif isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id == "getattr" and len(n.args) > 1:
                obj, attr = n.args[:2]
                if _lit(attr) in KEYS or (not isinstance(attr, ast.Constant) and kind(attr, env)[0] != "module-attr" and (
                        kind(obj, env)[1] or kind(obj, env)[0] == "member" or _module(obj))): hit(n, R_GETATTR)
            elif isinstance(f, ast.Attribute) and f.attr == "get" and n.args and not isinstance(n.args[0], ast.Constant) and kind(f.value, env) == ("member", True):
                hit(n, R_GETATTR)
        elif isinstance(n, ast.Import) and rel != "app/members.py" and any(a.name == "members" or a.name.startswith("members.") for a in n.names):
            hit(n, R_IMPORT)
        elif isinstance(n, ast.ImportFrom) and rel != "app/members.py" and n.module == "members":
            hit(n, R_IMPORT)
        for child in ast.iter_child_nodes(n): walk(child, env)

    walk(tree, {})
    return out


def scan(root):
    """扫 root/app 下的 .py，返回 (文件, 行号, 规矩, 那一行)，名字入口段里的和登记了的例外不算。"""
    out = []
    for p in app_py_files(root):
        rel = p.relative_to(root).as_posix()
        raw = p.read_text(encoding="utf-8").splitlines()
        entry, on = set(), False
        for i, l in enumerate(raw):
            if l.strip() == BEGIN: on = True
            if on: entry.add(i + 1)
            if l.strip() == END: on = False
        exc = [frag for f, frag, _ in EXCEPTIONS if f == rel]
        mine = rel in ENTRY_FILES
        for i, l in enumerate(code_only(p)):
            if i + 1 in entry or any(frag in l for frag in exc): continue
            for name, scope, rx in RULES:
                if rx is not None and (scope == "all" or (scope == "members") == mine) and rx.search(l):
                    out.append((rel, i + 1, name, l.strip()[:120])); break
        try: out += _ast_hits(ast.parse("\n".join(raw) + "\n"), rel, entry, exc, raw)
        except SyntaxError as e: out.append((rel, e.lineno or 1, "语法树读不了", str(e)[:120]))
    return out


# ---------- 结构测试：写进存储的成员引用字段，值必须是键 ----------
# 为什么要查：存下来、日后要按它找人的引用记了名字，名字一换、一被别人复用就认错人（退回后旧版建了同名成员、定时任务的 --to 落到同名的新成员）。
# 成员引用字段表 REF_FIELDS 定义在 app/members.py 门面顶层（这里按路径加载来取）：静态棘轮和写盘前的运行时核对共用这一张表。
# 现在表里是：to、dest、recipient（收件人）、subject（权限规则和请求的主体）、member、parent、scope_member、to_member、lead。
# 新加一个存成员引用的字段：写进那张表，两边就都管上了；表外的字段写了名字由第二道查（见下）。
# 查什么：app/ 里（名字入口段和 app/i18n.py 之外）写字典、dict(...)、.update(...)、x["to"] = … 时，键在 REF_FIELDS 里的，值必须是：
#   - 固定的目标词、开关、容器（"主控"、"主人"、MEMBER 这种常量、{"task": 编号} 这种叫醒对象）
#   - 键：读成员记录的 name、member 字段，从别的收件人字段原样读出来的（scope["to"]、perms.get("to")），名字入口里返回键或存下来的引用的函数
#     （ref_key、ref_text、_active_key、by_ref、resolve、parent_of、lead_of、target_dest、dest_of、pick_name、stored_to、_key），以及这些赋值出来的变量
# 写名字（display、name_of、shown_ref 的结果，f-string 里带名字）直接红，登记不了；说不准的（请求里的字段、参数、别的函数的返回值）要登记，登记只许减。
# 第二道（管以后新加的字段）：任何键的字典、dict(...)、.update(...) 里写了名字（display、name_of、shown_ref 的结果）都红，除非这个键登记在
# DISPLAY_KEYS 里——它本来就是给人看的（署名、发话人、成员的显示名、回给人和智能体看的文字）。新加一个给人看的字段就登记，新加一个存成员引用的字段就写键。
# owner 在这个仓库里只有“是不是主人”的布尔标记和主人的称呼，没有指成员的 owner 字段，不查。
# 看不见的：经函数参数转一手再存下来的（P.ask(subject=…)、create(**kw)）；拿元组、字典推导拼出来的字典；给人看的字段里恰好叫 name 的。


def _members_table():
    """按路径单独加载 app/members.py（和设备钩子一个办法），只为了取字段表：静态棘轮和写盘前的运行时核对（members.check_refs）共用同一张表。"""
    spec = importlib.util.spec_from_file_location("yb_members_table_" + uuid.uuid4().hex[:8], ROOT / "app" / "members.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


REF_FIELDS = _members_table().REF_FIELDS
DISPLAY_KEYS = ("by", "content", "err", "label", "name", "sender_name", "member_name", "who", "lead_name", "leadDisplayName", "assigneeName")   # 本来就是给人看的键：可以写名字（lead 是 projects.json 里的主负责人，是成员引用，不在这里）
REF_KEY_FUNCS = ("ref_key", "ref_text", "_active_key", "by_ref", "resolve", "parent_of", "lead_of", "target_dest", "dest_of", "pick_name", "stored_to", "_key")
REF_NAME_FUNCS = ("display", "name_of", "shown_ref")
REF_HOW = ("成员引用字段写键：成员的键用 m[\"name\"]、parent_of、lead_of，往下存的引用用 ref_key、ref_text（members.py 门面里的名字入口）；"
           "给人看的名字写在别的字段或话里，不写进 to、dest、recipient")
# 登记的例外：这个字段不是找人的引用，或者值到了名字入口才换成键。只许减少（下面有测试守着）
REF_EXCEPTIONS = (
    ("app/tasks_env.py", 'if kind == "task": return tk._task_rules({"project": project, "role": role, "member": member, "profile": profile})', "拼规则文件的输入：member 是任务的成员键，参数传进来；这里不落盘"),
    ("app/members_add.py", "lead=name, repo=repo, by=T('升级（5.0）')", "迁移时按项目定主负责人：name 是成员的键"),
    ("app/team.py", 'keep = {"lead": lead,', "项目状态文件里的主负责人：lead 是成员的键（lead_of 给的）"),
    ("app/members_set.py", 'ch["parent"] = par', "par 是换模型时算出来的上级的键"),
    ("app/members_add.py", 'x["parent"] = name', "name 是迁移时这个成员的键"),
    # 下面是成员的键，只是静态看不出来（变量、参数）：登记在案，只许减
    ("app/actions.py", 'tk.fsio.append(_lp(tk), ', "权限请求的主体 subject：who() 给的成员键，参数传进来"),
    ("app/actions.py", 'xs.append({"id": aid, "n', "权限请求的主体 subject：who() 给的成员键，参数传进来"),
    ("app/bridge_commands.py", 'try: ok, msg = M.command', "project set 的命令参数：写的是名字，命令自己按名字换成键再存，这里不存"),
    ("app/bridge_commands.py", '**({"dispatched_by": {"m', "bym 是派活成员的键（事件里带的 by_member）"),
    ("app/bridge_commands.py", 'requester={"channel": ev', "bym 是派活成员的键（事件里带的 by_member）"),
    ("app/bridge_perms.py", 'return {"act": _ex_act, ', "权限请求执行器的对照表：这里的 member 是执行函数，不是成员"),
    ("app/delivery.py", 'sender = {"type": "membe', "name 是成员的键（direct 的参数：任务记录里的 member）"),
    ("app/members_projects.py", 's["line"] = dict(old, ki', "member 是负责这条线的成员的键（参数）"),
    ("app/members_projects.py", 'if s.get("line"): s["lin', "member 是负责这条线的成员的键（参数）"),
    ("app/members_add.py", 'req = dict(req, parent=c', "caller 是派活成员的键"),
    ("app/members_add.py", 'm = {"name": name, "template": tpl, "r', "par 是算出来的上级的键（parent_of 或调用它的成员）；name 在这里是临时的键（给规则文件核对看档案），create 里换成真正的键"),
    ("app/members_cli.py", 'return [dict(sc, member=', "触发器挂的成员的键：从定时记录原样读"),
    ("app/members_cli.py", 'cand.update(creator=dict', "caller 是挂触发器的成员的键，to_member 是它认过的上级的键"),
    ("app/members_cli.py", '**({"creator": dict(crea', "caller 是挂触发器的成员的键，to_member 是它认过的上级的键"),
    ("app/members_mailbox.py", 'return tk.update(t["id"], member=m', "mn 是临时成员的键"),
    ("app/members_add.py", 'if owner: tk.update(t["i', "owner 是升级时按定时任务建的成员的键"),
    ("app/perms.py", 'kw = dict(subject=subjec', "权限请求的主体 subject：成员的键，参数传进来"),
    ("app/perms.py", 'd["reqs"].append({"id": pid, "n": d["seq"], "kind": kind, "title": title[:300], "lines": [str(v', "权限请求的主体 subject：成员的键，参数传进来"),
    ("app/scheduler.py", 'if key: sc.update(key=ke', "key_member 是挂触发器的成员的键"),
    ("app/tasks_tree_ops.py", 'handover={"from": cur, "', "换智能体记录里的 to 是换到的智能体名，不是收件人"),
    ("app/tasks_run.py", 'return {"plan": (r.get("', "提示里带的成员：从任务记录里的键截短来的"),
    ("app/webhook.py", 'if member: old.update(me', "外部事件挂的成员的键（参数）"),
    ("app/webhook.py", '**({"member": member, "s', "外部事件挂的成员的键（参数）"),
    ("app/webhook.py", 'w["member"] = member', "转挂的成员的键（参数；调用方传 lead['name']）"),
    ("app/agent_updates.py", 'history({"ts": time.time(), "agent": name, "from": old, "to": now,', "更新记录里的版本号（从哪个版本到哪个版本），不是收件人"),
    ("app/updates.py", 'put(doing={"tool": tool, "from": old, "to": v})', "更新进度里的版本号，不是收件人"),
    ("app/delivery.py", 'if s in ("主人", "派活人", "聊天", "主控", "记录"): return {"to": s}', "目标词本身就是写法（上一行刚核过是这五个词之一）"),
    ("app/delivery.py", 'rec = dict(extra or {}, id=_next_id(tk, recs), ts=now, **{"from": sender}, to=tg,', "tg 是整个投递目标字典（parse_target 的结果），成员的键在它的 name 里"),
    ("app/grants.py", 'xs.append({"id": gid, "paths": real, "why": why, "ttl": ttl, "by": sender.get("ref"), "to": to,', "读私密申请发给谁去批（叫醒对象：任务编号或会话），不是成员的引用"),
    ("app/perms.py", '"lines": [str(x)[:2000] for x in lines][:30], "exec": exec_,', "权限请求超时挂起、补批时叫醒的对象（任务编号或会话），不是成员的引用"),
    ("app/members_cli.py", 'perms=mb._perms_of(tk, {"to": req.get("to") or "主控"}, m.get("template") or "执行")) or m', "只是把命令里的 --to 交给 _perms_of，存下去的是 ref_key 换好的键"),
)


def _ref_kind(v, env):
    """写进收件人字段的值是什么：fixed（固定的目标词、开关、容器）、key（成员的键）、ref（从别的收件人字段原样读出来的）、name（名字）、空串（说不准）。"""
    if isinstance(v, ast.Constant): return "fixed"
    if isinstance(v, (ast.Dict, ast.List, ast.Tuple, ast.Set, ast.ListComp, ast.DictComp, ast.GeneratorExp, ast.Starred, ast.Lambda, ast.NamedExpr, ast.UnaryOp)): return "fixed"
    if isinstance(v, ast.IfExp):
        a, b = _ref_kind(v.body, env), _ref_kind(v.orelse, env)
        return a if a == b else "key" if {a, b} <= {"fixed", "key", "ref"} else ""
    if isinstance(v, ast.BoolOp):
        ks = {_ref_kind(x, env) for x in v.values}
        return "key" if ks and ks <= {"fixed", "key", "ref"} else ""
    if isinstance(v, ast.JoinedStr): return "name" if "name" in {_ref_kind(x.value, env) for x in v.values if isinstance(x, ast.FormattedValue)} else ""
    if isinstance(v, ast.Name): return "fixed" if v.id.isupper() else env.get(v.id, "")
    if isinstance(v, ast.Attribute): return "fixed" if v.attr.isupper() else ""
    if isinstance(v, ast.Subscript):
        k = _lit(_idx(v))
        if _rooted(v.value, TYPED_VARS): return ""   # 请求、消息里的字段是人写的
        if k in REF_FIELDS: return "ref"
        return "key" if k in ("name", "member") else ""
    if isinstance(v, ast.Call):
        f = v.func
        if isinstance(f, ast.Name): return "fixed" if f.id == "dict" else "key" if f.id in REF_KEY_FUNCS else ""
        if not isinstance(f, ast.Attribute): return ""
        if f.attr in REF_NAME_FUNCS: return "name"
        if f.attr in REF_KEY_FUNCS: return "key"
        if f.attr == "get" and v.args and isinstance(v.args[0], ast.Constant): return _ref_kind(ast.Subscript(value=f.value, slice=ast.Constant(value=v.args[0].value), ctx=ast.Load()), env)
        if f.attr == "get" and len(v.args) > 1 and isinstance(v.args[0], ast.Constant) and v.args[0].value in ("lead", "scope_member") and _ref_kind(v.args[1], env) == "fixed": return "ref"
    return ""


def _ref_own(node, env):
    """node 这一层（不进里层的函数、类）的赋值、循环变量、with … as，按出现的先后记下每个变量是什么（写在 env 里）；参数不在里面，当说不准。"""
    todo, i = list(ast.iter_child_nodes(node)), 0
    while i < len(todo):
        n = todo[i]; i += 1
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): continue
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            k = _ref_kind(n.value, env) if n.value is not None else ""
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                if isinstance(t, ast.Name): env[t.id] = k
        elif isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name): env[n.target.id] = ""
        elif isinstance(n, ast.withitem) and isinstance(n.optional_vars, ast.Name): env[n.optional_vars.id] = ""
        todo.extend(ast.iter_child_nodes(n))


def _ref_hits(tree, rel, entry, exc, raw):
    out, env = [], {}

    def chk(v, n, env, key=""):
        if n.lineno in entry: return
        k = _ref_kind(v, env)
        if k in ("key", "ref", "fixed"): return
        if key not in REF_FIELDS and k != "name": return   # 表外的字段只管写名字
        text = " ".join(x.strip() for x in raw[n.lineno - 1:n.end_lineno])   # 字典字面量常常写好几行：登记的是整条里的一截
        if k != "name" and any(f in text for f in exc): return   # 说不准的登记了就不算；写名字的登记了也算红
        what = "写名字进成员引用字段" if key in REF_FIELDS else "写名字进字典"
        out.append((rel, n.lineno, what if k == "name" else "成员引用字段的值说不准是不是键", text[:160]))

    def walk(n, env, tree_ref=False):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)): env = dict(env); _ref_own(n, env)
        if isinstance(n, ast.Dict):
            keys = {k.value for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            treeish = tree_ref or {"root", "depth"} <= keys   # 任务树关系里的 parent 是任务编号，不是成员引用
            for k, v in zip(n.keys, n.values):
                key = k.value if isinstance(k, ast.Constant) and isinstance(k.value, str) else ""
                if key and (key in REF_FIELDS or key not in DISPLAY_KEYS) and not (key == "parent" and treeish): chk(v, n, env, key)
                walk(v, env, key == "tree" and isinstance(v, ast.Dict))
            return
        tree_value = None
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Subscript):
                    k = _lit(_idx(t))
                    if k == "tree" and isinstance(n.value, ast.Dict): tree_value = n.value
                    if isinstance(k, str) and (k in REF_FIELDS or k not in DISPLAY_KEYS): chk(n.value, n, env, k)
        if isinstance(n, ast.Call) and (isinstance(n.func, ast.Name) and n.func.id == "dict" or isinstance(n.func, ast.Attribute) and n.func.attr in ("update", "setdefault")):
            for kw in n.keywords:
                if kw.arg and (kw.arg in REF_FIELDS or kw.arg not in DISPLAY_KEYS): chk(kw.value, n, env, kw.arg)
        for c in ast.iter_child_nodes(n): walk(c, env, c is tree_value)

    walk(tree, env)
    return out


def ref_scan(root):
    """扫 root/app 下的 .py（app/i18n.py 不算），返回 (文件, 行号, 规矩, 那一行)：写进成员引用字段（REF_FIELDS）的值不是键、又没登记的，
    和任何字典里写了名字、那个键又不是登记过的给人看的键的。"""
    out = []
    for p in app_py_files(root):
        rel = p.relative_to(root).as_posix()
        if rel == "app/i18n.py": continue
        raw = p.read_text(encoding="utf-8").splitlines()
        entry, on = set(), False
        for i, l in enumerate(raw):
            if l.strip() == BEGIN: on = True
            if on: entry.add(i + 1)
            if l.strip() == END: on = False
        exc = [frag for f, frag, _ in REF_EXCEPTIONS if f == rel]
        out += _ref_hits(ast.parse("\n".join(raw) + "\n"), rel, entry, exc, raw)
    return out


# ---------- 结构测试：状态文件一律经 fsio 落盘 ----------
# 为什么查：成员引用字段的核对（members.check_state）接在 fsio 的写入口上（write、append、create，和要逐级确认父目录的 wfpath.write_atomic）。
# state/ 下的 json、jsonl 绕开它写，核对就看不见。
# 查什么：app/ 里自己开写句柄的写法——open(..., "w"/"a"/"x")、Path.open("w")、json.dump(…, open(...))、write_text、write_bytes。
# 每一处都要登记在 DIRECT_WRITES 里（文件、那一行、为什么不走 fsio），登记只许减；新写一处不登记就红。
# 看不见的（第七轮复审列过，知道，不追写法）：
#   - 起别名：w = open 以后 w(…, "w")；write_text 换个名字再调
#   - 绕开 open：os.open(…, O_WRONLY | O_APPEND) 配 os.write；子进程里写（sh -c "echo … > 文件"、tee）
#   - 经变量转一手的文件对象（f = 取个句柄； f.write(…)）
#   静态上也看不出一处 open 写的是不是 state/ 下的文件，所以一律登记、理由靠人读。
# 这些由落盘口的运行时核对兜底：只要内容是经 fsio（或 wfpath.write_atomic）写进 state/ 的，members.check_state 就在写之前按字段表查，
# 和写法无关——复审第七轮实测，上一轮漏的四处（watches.json、留言箱的键、actions_log.jsonl 追加、投递目标里面）都在运行时被拒。
# 边界要说清：真正绕开 fsio 的直写（上面这些写法真用到了 state/ 下），运行时核对同样看不见，只剩另一套棘轮
# （tests/test_state_atomic_ratchet.py，管 os.open、os.replace 这些）和登记表里人读的理由；所以登记表里不许出现“写 state/ 下文件”的理由。
DIRECT_WRITES = (
    ("app/agent_updates.py", 'with open(os.path.join(cwd, ".agents", "hooks.json"), "w") as f:', "写的是智能体工作目录里的钩子配置，不是实例状态"),
    ("app/agents_devin_acp.py", 'errf, err0 = (open(o.stderr, "a")', "Devin 的日志（stderr 文件），不是实例状态"),
    ("app/agents_agy_core.py", 'with open(path, "a", encoding="utf-8") as f: f.write(ag._canonical(row)', "智能体版本检查的记录，不是实例状态"),
    ("app/agents_devin_acp.py", 'with open(o.stderr, "r+b") as f:', "Devin 的日志文件：读出旧内容再截短，不是实例状态"),
    ("app/agents_pi_guard.py", 'with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"PI ', "Pi 的钩子日志，不是实例状态"),
    ("app/agents_devin_acp.py", 'with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"DEVIN ', "Devin 的钩子日志，不是实例状态"),
    ("app/hooks/agent_hook.py", 'with open(os.environ["YB_HOOK_LOG"], "a", encoding="utf-8") as f:', "钩子自己的日志，不是实例状态"),
    ("app/tasks_lifecycle.py", 'open(os.environ.get("FCB_LOAD_CHECK_LOG") or os.devnull, "a") as f: f.write(p + "\\n"', "负载自查的调试日志（没配就写 devnull），不是实例状态"),
)
DIRECT_HOW = "状态文件（state/ 下的 json、jsonl）只能经 fsio.write / write_json / append / create（要逐级确认父目录的用 wfpath.write_atomic）落盘：成员引用字段的核对接在那里"


def _write_kind(n):
    """这个调用是不是自己开了写句柄：是的话返回规矩名，不是返回空串。"""
    if not isinstance(n, ast.Call): return ""
    f = n.func
    if isinstance(f, ast.Name) and f.id == "dump" and any(isinstance(a, ast.Call) and _write_kind(a) for a in n.args): return "json.dump 进自己开的写句柄"
    if isinstance(f, ast.Attribute) and f.attr in ("write_text", "write_bytes"): return f.attr
    if isinstance(f, ast.Name) and f.id == "open" or isinstance(f, ast.Attribute) and f.attr == "open":
        mode = None
        if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) and isinstance(f, ast.Name): mode = n.args[1].value
        if isinstance(f, ast.Attribute) and n.args and isinstance(n.args[0], ast.Constant): mode = n.args[0].value
        mode = next((kw.value.value for kw in n.keywords if kw.arg == "mode" and isinstance(kw.value, ast.Constant)), mode)
        if isinstance(mode, str) and (mode[:1] in "wax" or mode[:1] == "r" and "+" in mode): return "open 写模式"
    return ""


def direct_writes(root):
    """扫 root/app 下的 .py，返回 (文件, 行号, 规矩, 那一行)：自己开写句柄、又没登记的。"""
    out = []
    for p in app_py_files(root):
        rel = p.relative_to(root).as_posix()
        raw = p.read_text(encoding="utf-8").splitlines()
        exc = [frag for f, frag, _ in DIRECT_WRITES if f == rel]
        for n in ast.walk(ast.parse("\n".join(raw) + "\n")):
            kind = _write_kind(n)
            if kind and not any(frag in raw[n.lineno - 1] for frag in exc): out.append((rel, n.lineno, kind, raw[n.lineno - 1].strip()[:120]))
    return out


class NameEntryRatchet(unittest.TestCase):
    """静态棘轮：app/ 里摸成员表、读名字字段、拿名字或成员的键去比、把键拼进字符串的写法，只许出现在名字入口部件（members_names_store.py、members_names_lookup.py）的那一段里。"""

    def test_markers_still_in_place(self):
        """名字入口的起止标记在两个部件里各一行：少一行入口外的代码会被当成入口段查错，多一行会把入口外的藏进去。"""
        for rel in ENTRY_FILES:
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual((src.count(BEGIN), src.count(END)), (1, 1), f"{rel} 名字入口的起止标记各一行")

    def test_name_lookup_and_comparison_only_in_the_name_entry(self):
        hits = scan(ROOT)
        self.assertEqual(hits, [], "app/ 里有摸成员表、读名字字段、拿名字或键去比、把键拼进字符串的写法，出现在名字入口之外。%s。\n抓到的：\n%s"
                     % (HOW, "\n".join("  - %s:%d %s | %s" % h for h in hits)))

    def test_registered_exceptions_still_exist(self):
        """登记的例外只许减少：哪一条不在了就把它从登记表里删掉，别让登记表变成摆设。"""
        for rel, frag, why in EXCEPTIONS:
            with self.subTest(rel):
                self.assertIn(frag, (ROOT / rel).read_text(encoding="utf-8"), f"{rel} 里的 {frag!r}（{why}）不在了：从 EXCEPTIONS 里删掉这一条")

    def test_ratchet_catches_the_old_writings_and_passes_the_entry(self):
        """棘轮自己要灵：把以前的写法和绕开入口的写法写进临时目录，逐条都该被抓到；走入口的写法、注释和 docstring、入口段里的，一条都不抓。"""
        bad = [   # 每条都是一段能解析的代码；(文件, 代码, 该按哪条规矩抓)
            ("app/bridge_x.py", 'def f(tk, name):\n    m = tasks.members.load(tk)["members"].get(name)\n', R_TABLE),
            ("app/bridge_x.py", 'def f(tk):\n    for m in M.load(tk)["members"].values(): pass\n', R_TABLE),
            ("app/bridge_x.py", 'def f(tk, s):\n    d = json.load(open(os.path.join(tk.ROOT, "state", "members.json")))\n    return {m.get("name"): m for m in d.get("members").values()}.get(s)\n', R_FILE),
            ("app/bridge_x.py", 'def f(tk, s):\n    d = json.load(open(os.path.join(tk.ROOT, "state", "mem" "bers.json")))\n    return {m.get("name"): m for m in d.get("members").values()}.get(s)\n', R_TABLE),
            ("app/bridge_x.py", 'def f(tk, s):\n    return {m["name"]: m for m in getattr(M, "load")(tk).get("members").values()}.get(s)\n', R_TABLE),
            ("app/bridge_x.py", 'def f(tk, s):\n    return M.load(tk)["mem" "bers"].get(s)\n', R_TABLE),
            ("app/bridge_x.py", 'def f(tk, s):\n    return M.load(tk)["members"].pop(s)\n', R_TABLE),
            ("app/tasks_x.py", 'def f(r, mh):\n    if r["from"].get("member") == mh.group(1): pass\n', R_KEY),
            ("app/tasks_x.py", 'def f(m, req):\n    if m.get("name") == req.get("member"): pass\n', R_KEY),
            ("app/tasks_x.py", 'def f(t, text):\n    if t["member"] == text: pass\n', R_KEY),
            ("app/tasks_x.py", 'def f(m, text):\n    if text.startswith(m["name"]): pass\n', R_KEY),
            ("app/tasks_x.py", 'def f(tk, req):\n    k = req.get("member")\n    return next((m for m in M.live(tk) if m["name"] == k), None)\n', R_KEY_RELAY),
            ("app/tasks_x.py", 'def f(tk, mh, dl):\n    who = mh.group(1)\n    return [r for r in dl.load(tk) if r["from"].get("member") == who]\n', R_KEY_RELAY),
            ("app/tasks_x.py", 'import operator\nNAME = operator.itemgetter("name")\ndef f(m, req): return NAME(m) == req.get("member")\n', R_KEY_RELAY),
            ("app/tasks_x.py", 'def f(tk, req):\n    for m in M.live(tk):\n        if m.get("name") in [req.get("member")]: return m\n', R_KEY),
            ("app/tasks_x.py", 'def f(m, req): return dict.get(m, "name") == req.get("member")\n', R_KEY),
            ("app/bridge_x.py", 'def f(m, text):\n    if text.startswith(M.display(m)): pass\n', R_NAME),
            ("app/bridge_x.py", 'def f(m, text):\n    if M.display(m) == text: pass\n', R_NAME),
            ("app/bridge_x.py", 'def f(m, names):\n    if m["display"] in names: pass\n', R_FIELD),
            ("app/bridge_x.py", 'def f(m):\n    return f"要对 {m[\'name\']} 说什么？"\n', R_TEXT),
            ("app/bridge_x.py", 'def f(m):\n    return "要对 " + m["name"] + " 说什么？"\n', R_TEXT),
            ("app/bridge_x.py", 'def f(tk):\n    return "、".join(x["name"] for x in M.live(tk))\n', R_TEXT),
            ("app/bridge_x.py", 'def f(m):\n    return m.get(FIELD) or m["name"]\n', R_GETATTR),
            ("app/bridge_x.py", 'def f(m, req): return getattr(m, "display") == req.get("member")\n', R_GETATTR),
            ("app/bridge_x.py", 'def f(tk): return {m["name"]: m for m in getattr(M, LOAD)(tk)["members"].values()}\n', R_GETATTR),
            ("app/bridge_x.py", 'from members import DISPLAY\ndef f(m): return m.get(DISPLAY) or m["name"]\n', R_IMPORT),
            ("app/bridge_x.py", 'NF = "name"\ndef f(m): return m[NF]\n', R_CONST),
            ("app/members_names_store.py", 'def f(tk, k):\n    return load(tk)["members"][k]\n', R_TABLE_ITEM),
            ("app/members_names_lookup.py", 'def g(tk, k):\n    with _lock(tk):\n        d = load(tk); d["members"][k]["line"] = ""\n', R_TABLE_ITEM),
            ("app/members_add.py", 'def f(tk, k):\n    m = mb.get(tk, k)\n    return f"成员 {m[\'name\']} 走了"\n', R_TEXT),
        ]
        good = [
            ("app/bridge_x.py", 'k = tasks.members.resolve(tk, text)\nm = tasks.members.get(tk, k)\nhead = f"【{tasks.members.display(m)}】"\n'),
            ("app/bridge_x.py", 'if r["from"].get("member") == k: pass\n'),
            ("app/bridge_x.py", 'def quoted(tk, mh, dl):\n    who = tasks.members.locate(tk, mh.group(1))\n    return [r for r in dl.load(tk) if r["from"].get("member") == who]\n'),
            ("app/bridge_x.py", 'def f(tk, req):\n    k = tasks.members.resolve(tk, req.get("member"))\n    return f"交给 成员 {tasks.members.name_of(tk, k)}"\n'),
            ("app/bridge_x.py", 'def bind(m):\n    for n in m.__all__:\n        globals()[n] = getattr(m, n)\n'),
            ("app/bridge_x.py", 'def f(x):\n    return x.get("title") == "主控" or x["name"] == x.get("name")\n'),
            ("app/bridge_x.py", '# 旧写法的例子，只是注释：d["members"][name]、m["display"] == text、mh.group(1)\n'),
            ("app/bridge_x.py", 'def h(m):\n    """docstring 里可以写旧写法：d["members"][name]、M.display(m) == text"""\n    return m["name"]\n'),
            ("app/members_names_lookup.py", BEGIN + '\ndef resolve(tk, name):\n    return [m for m in load(tk)["members"].values() if display(m) == name]\n' + END + '\n'),
            ("app/members_names_store.py", BEGIN + '\ndef at(d, key):\n    return d["members"].get(key)\n' + END + '\n'),
            ("app/members_names_lookup.py", 'def live(tk):\n    return [m for m in load(tk)["members"].values() if m.get("status") == "active"]\n'),
            ("app/members_add.py", 'def g(tk, k):\n    m = mb.get(tk, k)\n    return mb.name_of(tk, m["name"]) if m else f"成员 {k}"\n'),
        ]
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="yb-ratchet-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        spans = []   # (文件, 这一条写法占的行号范围, 该按哪条规矩抓)
        for rel, src, want in bad:
            f = tmp / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            start = len(f.read_text(encoding="utf-8").splitlines()) + 4 if f.exists() else 4   # 前面三行是 json、tasks、M 这些要用的名字
            with f.open("a", encoding="utf-8") as fh: fh.write("import json, os, operator\nimport tasks\nM = LOAD = tasks.members\n" + src)
            spans.append((rel, range(start, start + src.count("\n")), want, src))
        got = scan(tmp)
        for rel, lines, want, src in spans:   # 只看落在这一条写法的行号里的
            with self.subTest(src):
                mine = [h for h in got if h[0] == rel and h[1] in lines]
                self.assertTrue(mine, f"没被抓到：{src!r}；抓到的是 {got}")
                names = [h[2].replace("（隔一个变量也算）", "") for h in mine]   # 同一条规矩，写法直比和隔一个变量算一种
                self.assertIn(want.replace("（隔一个变量也算）", ""), names, f"{src!r} 该按“{want}”抓，实际按 {mine}")
        for rel in {r for r, _, _ in bad} | set(ENTRY_FILES):
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True); (tmp / rel).write_text("", encoding="utf-8")
        for rel, src in good:
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True); (tmp / rel).write_text(src, encoding="utf-8")
        self.assertEqual(scan(tmp), [])


class StoredRefRatchet(unittest.TestCase):
    """结构测试：app/ 里写进存储的成员引用字段（REF_FIELDS），值必须是键；表外的新字段写了名字也红。"""

    def test_stored_recipient_fields_hold_keys(self):
        hits = ref_scan(ROOT)
        self.assertEqual(hits, [], "app/ 里有写进成员引用字段的值不是键（名字会换、会给别人，日后按它找人就认错人），或者新的字段写了名字没登记。%s。\n抓到的：\n%s"
                         % (REF_HOW, "\n".join("  - %s:%d %s | %s" % h for h in hits)))

    def test_registered_ref_exceptions_still_exist(self):
        """登记的例外只许减少：哪一条不在了就把它从登记表里删掉。写名字的那几种写法登记不了（登记表里不许出现 display、name_of、shown_ref）；
        扫描的时候写名字的从来不因为登记而放过（下一条自测里专门把一行写名字的登记进去，照样红）。"""
        for rel, frag, why in REF_EXCEPTIONS:
            with self.subTest(rel):
                self.assertIn(frag, (ROOT / rel).read_text(encoding="utf-8"), f"{rel} 里的 {frag!r}（{why}）不在了：从 REF_EXCEPTIONS 里删掉这一条")
                self.assertNotRegex(frag, r"\b(%s)\(" % "|".join(REF_NAME_FUNCS), "写名字进收件人字段的登记不了：改成写键")

    def test_ref_ratchet_catches_names_and_unproven_values(self):
        """棘轮自己要灵：成员引用字段表里的 9 个字段（含 projects.json 的 lead）写了名字都要红，表外的新字段写名字也红；说不准的值要登记；写键、固定目标词、从别的成员引用字段原样读的不抓。"""
        fields = ("to", "dest", "recipient", "subject", "member", "parent", "scope_member", "to_member", "lead")
        bad = [('app/bridge_x.py', 'a = {"%s": tk.members.display(m)}\n' % f, "写名字进成员引用字段") for f in fields] + [
            ("app/bridge_x.py", 'e["to"] = f"成员 {tk.members.name_of(tk._me(), d_)}"\n', "写名字进成员引用字段"),
            ("app/bridge_x.py", 'y = dict(to=tk.members.shown_ref(tk, to))\n', "写名字进成员引用字段"),
            ("app/bridge_x.py", 'b = {"whoever": tk.members.name_of(tk._me(), m["name"])}\n', "写名字进字典"),   # 表外的新字段写了名字：要登记是给人看的
            ("app/bridge_x.py", 'c = dict(new_field=tk.members.display(m))\n', "写名字进字典"),
            ("app/tasks_x.py", 'z = {"to": req.get("to") or "主控"}\n', "说不准"),
            ("app/tasks_x.py", 'def f(recipient):\n    return {"to": recipient}\n', "说不准"),
            ("app/bridge_x.py", 'def h(req):\n    req["dest"] = req.get("member")\n', "说不准"),   # 请求里的 member 字段是人写的名字
            ("app/bridge_x.py", 'def i(req):\n    return {"to": req["member"]}\n', "说不准"),
            ("app/members_names_lookup.py", 'def j(tk, m, to):\n    return {"to": to}\n', "说不准"),
            ("app/bridge_x.py", 'def k(n):\n    return {"recipient": n}\n', "说不准"),
            ("app/tasks_x.py", 'def o(sp):\n    sp.update(dest=sp.get("发给"))\n', "说不准"),     # 读的不是成员引用字段：说不准
            ("app/tasks_x.py", 'def p(sub):\n    return {"subject": sub}\n', "说不准"),
            ("app/tasks_x.py", 'def q(par):\n    return {"parent": par}\n', "说不准"),
            ("app/bridge_x.py", 'x2 = {"to": tk.members.display(m)}\n', "写名字进成员引用字段"),   # 这一行下面故意登记进例外表：照样红
        ]
        good = [
            ("app/bridge_x.py", 'M = tasks.members\nf = {"to": "主控", "dest": OWNER_PARENT, "recipient": MEMBER, "subject": "主控"}\n'),
            ("app/bridge_x.py", 'g = {"to": {"task": t["id"]}, "dest": [], "recipient": True}\n'),
            ("app/bridge_x.py", 'h = {"to": m["name"], "dest": M.parent_of(tk._me(), m), "recipient": (M.lead_of(tk._me(), p) or {}).get("name")}\n'),
            ("app/bridge_x.py", 'i = {"to": perms.get("to") or "主控", "dest": scope["to"], "recipient": sp.get("to") or ""}\n'),
            ("app/bridge_x.py", 'to = tasks.members.ref_text(tk, req.get("to") or "主控")\nj = {"to": to}\nk = dict(to=to)\n'),
            ("app/bridge_x.py", 'def l(sc):\n    d_ = M.target_dest(tk._me(), m, sc.get("to") or "") or ""\n    return {"to": d_ if d_ else "主控"}\n'),
            ("app/bridge_x.py", 'def m_(x):\n    return {"to": x.get("member"), "dest": (x.get("member") or {}).get("name")}\n'),
            ("app/bridge_x.py", 'def n(x):\n    x["to"] = x.get("to") or "主控"\n    x.update(to=x["to"])\n'),
            ("app/bridge_x.py", 'def r(rec, mm):\n    return {"subject": mm["name"], "member": rec.get("member"), "parent": M.parent_of(tk._me(), mm), "scope_member": rec["member"], "to_member": M.lead_of(tk._me(), p)["name"]}\n'),
            ("app/bridge_x.py", 's = {"member": "主控", "parent": "", "scope_member": OWNER_PARENT, "to_member": [], "subject": True}\n'),
            ("app/bridge_x.py", 't_ = {"sender_name": M.display(m), "label": M.name_of(tk._me(), m["name"]), "member_name": M.display(m), "lead_name": M.display(m)}\n'),   # 登记过的给人看的键
            ("app/bridge_x.py", 'u = {"tree": {"parent": root["id"]}}\n'),   # 任务树关系里的 parent 是任务编号
            ("app/bridge_x.py", 'v = {"root": root["id"], "parent": root["id"], "depth": 1}\n'),
            ("app/members_names_lookup.py", BEGIN + '\ndef stored_to(tk, m, to=""):\n    return {"to": f"成员 {to}", "member": M.display(m)}\n' + END + '\n'),
        ]
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="yb-ref-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        for rel in ("app/bridge_x.py", "app/tasks_x.py", *ENTRY_FILES):
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        for rel, src, _ in bad:
            with (tmp / rel).open("a", encoding="utf-8") as f: f.write("import tasks\nimport sys\nM = tasks.members\ntk = req = m = p = sp = scope = perms = None\nOWNER_PARENT = MEMBER = 'x'\n" + src)
        g, real = globals(), REF_EXCEPTIONS
        g["REF_EXCEPTIONS"] = real + (("app/bridge_x.py", 'x2 = {"to": tk.members.display(m)}', "故意登记的：写名字的不该因此放过"),)
        try: got = ref_scan(tmp)
        finally: g["REF_EXCEPTIONS"] = real
        self.assertEqual(len(got), len(bad), got)
        for rel, src, want in bad:
            with self.subTest(src):
                mine = [h for h in got if h[0] == rel and h[3] and h[3] in src.splitlines()[-1]]
                self.assertTrue(mine, f"没被抓到：{src!r}；抓到的是 {got}")
                self.assertTrue(any(want in h[2] for h in mine), f"{src!r} 该按“{want}”抓，实际按 {mine}")
        for rel in ("app/bridge_x.py", "app/tasks_x.py"):
            (tmp / rel).write_text("", encoding="utf-8")
        for rel, src in good:
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True); (tmp / rel).write_text(src, encoding="utf-8")
        self.assertEqual(ref_scan(tmp), [])


class StateWriteRatchet(unittest.TestCase):
    """结构测试：app/ 里自己开写句柄的写法都要登记；state/ 下的文件只能经 fsio 落盘（成员引用的核对接在那里）。"""

    def test_state_files_go_through_fsio(self):
        hits = direct_writes(ROOT)
        self.assertEqual(hits, [], "app/ 里有新开的写句柄没登记。%s；写的不是实例状态的，登记进 DIRECT_WRITES 并写明。\n抓到的：\n%s"
                         % (DIRECT_HOW, "\n".join("  - %s:%d %s | %s" % h for h in hits)))

    def test_registered_direct_writes_still_exist(self):
        """登记只许减少：哪一条不在了就把它从登记表里删掉。"""
        for rel, frag, why in DIRECT_WRITES:
            with self.subTest(rel=rel, frag=frag[:40]):
                self.assertIn(frag, (ROOT / rel).read_text(encoding="utf-8"), f"{rel} 里的 {frag!r}（{why}）不在了：从 DIRECT_WRITES 里删掉这一条")

    def test_ratchet_catches_new_writes_and_passes_reads_and_fsio(self):
        bad = [
            ("app/x.py", 'with open(os.path.join(tk.ROOT, "state", "x.json"), "w") as f: json.dump(d, f)\n'),
            ("app/x.py", 'with open(p, "a", encoding="utf-8") as f: f.write(line + "\\n")\n'),
            ("app/x.py", 'open(p, mode="w").write(text)\n'),
            ("app/x.py", 'pathlib.Path(p).write_text(json.dumps(d))\n'),
            ("app/x.py", 'Path(p).open("w").close()\n'),
            ("app/x.py", 'json.dump(d, open(p, "w"))\n'),
            ("app/x.py", '(p).write_bytes(b"x")\n'),
            ("app/x.py", 'f = open(p, "w")\nf.write("x")\n'),
            ("app/x.py", 'with open(p, "r+") as f: f.seek(0)\n'),
        ]
        good = [
            ("app/x.py", 'with open(p, encoding="utf-8") as f: d = json.load(f)\n'),
            ("app/x.py", 'try: return json.load(open(p))\nexcept OSError: return {}\n'),
            ("app/x.py", 'with open(p, "rb") as f: return f.read()\n'),
            ("app/x.py", 'tk.fsio.write_json(p, d, 1)\ntk.fsio.write(p, text)\ntk.fsio.append(p, line + "\\n")\ntk.fsio.create(p, data)\n'),
            ("app/x.py", 'fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)\nwith os.fdopen(fd, "w") as f: f.write(text)\nos.replace(tmp, p)\n'),
            ("app/x.py", 'json.dump(d, sys.stdout)\nf.write("x")\n'),
        ]
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="yb-fw-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "app").mkdir(); (tmp / "app" / "x.py").write_text("import json, os, pathlib\nfrom pathlib import Path\n", encoding="utf-8")
        with (tmp / "app" / "x.py").open("a", encoding="utf-8") as f: f.write("".join(src for _, src in bad))
        got = direct_writes(tmp)
        self.assertEqual(len(got), len(bad), got)
        (tmp / "app" / "x.py").write_text("import json, os, pathlib\nfrom pathlib import Path\n" + "".join(src for _, src in good), encoding="utf-8")
        self.assertEqual(direct_writes(tmp), [])


# ---------- 名字入口自己的规矩 ----------
class WithMembers(AN.Names):
    """底座：项目里有两个成员 Max、Kid。M、me 是实例的 members 模块和它的 tk。本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Max", title="宣发经理", intro="管宣发的", objective="每周发三条")
        self.added("Kid", title="文案")

    def auto(self, **kw):
        """不给名字建一个成员，返回 (服务给的名字, 回执)。"""
        before = self.roster()
        r = self.add(None, **kw)
        self.assertIs(r["ok"], True, f"没给名字也应当建成（服务从名字表里取）：{r}")
        new = [n for n in self.roster() if n not in before]
        self.assertEqual(len(new), 1, f"名单上应当正好多一个人：{new}")
        return new[0], r


class EntryRules(WithMembers):
    def test_key_never_changes_and_the_name_is_a_field(self):
        """键和名字一样的新成员没有名字字段；改名只写名字字段，键和别的字段一个不动；按键还取得到，按新名字找得到，旧名字找不到。"""
        before = dict(TB.member(self.t, "Max"))
        self.assertEqual((before["name"], "display" in before), ("Max", False), "键就是名字时不写名字字段")
        self.assertIs(self.M.rename(self.me, "Max", "Lin", by="主人")[0], True)
        after = TB.member(self.t, "Lin")
        self.assertEqual((after["name"], after["display"]), ("Max", "Lin"))
        for k in ("title", "intro", "goal", "status", "created", "project", "parent", "perms", "session", "template", "agent", "repo"):
            self.assertEqual(after[k], before[k], k)
        self.assertEqual(self.M.get(self.me, "Max"), after, "按键取还是同一条记录（每次取都是新读的一份副本）")
        self.assertEqual((self.M.resolve(self.me, "Lin"), self.M.resolve(self.me, "Max")), ("Max", None))
        self.assertEqual((self.M.display(after), self.M.name_of(self.me, "Max"), self.M.name_of(self.me, "没有这个")), ("Lin", "Lin", "没有这个"))
        ok, msg = self.M.rename(self.me, "Lin", "Max")
        self.assertIs(ok, False, "原名字成了键，一直被占着：改不回原名，别的成员也不能叫这个名字")
        self.assertIn("改名前的名字", msg)
        self.assertEqual(TB.member(self.t, "Lin")["display"], "Lin")

    def test_new_name_rules(self):
        """新名字 1–12 个字，只用文字、数字和 . _ -；主人、主控、上级这些另有含义的词不能当名字。建成员和改名都按这条拦。"""
        bad = ("", "a b", "a\tb", "a#b", "a/b", "a@b", "@Max", "a:b", "a：b", "a,b", "a，b", "a、b", "a;b", "a'b", 'a"b', "a\\b", "a·b", "a「b", "a【b",
               "x" * 13, "林" * 13, "a(b)", "a$b", "a​b", "主人", "主控", "项目经理", "上级", "派活人", "成员", "聊天", "记录", "Owner")
        for n in bad:
            with self.subTest(n):
                self.assertTrue(self.M.name_problem(self.me, n), f"{n!r} 不该当新名字")
        for n in ("Max", "林", "x", "x" * 12, "小" * 12, "mini-max", "r2.d2", "小_明", "Ｍａｘ", "阿卜杜拉"):
            with self.subTest(n):
                self.assertEqual(self.M.name_problem(self.me, n), "")
        base = sorted(self.roster())
        for argv in (["member", "--do", "add", "--repo", self.repo, "--name", "a#b", "--intro", "x", "--objective", "y"],
                     ["member", "--do", "add", "--repo", self.repo, "--name", "主控", "--intro", "x", "--objective", "y"],
                     ["member", "--do", "add", "--repo", self.repo, "--name", "n" * 13, "--intro", "x", "--objective", "y"]):
            with self.subTest(" ".join(argv[-6:])):
                r = self.turn(argv)[0]
                self.assertIs(r["ok"], False, r); self.assertTrue(str(r.get("error") or "").strip(), r)
        self.assertEqual(sorted(self.roster()), base)
        for new in ("上级", "k" * 13, "a b"):
            with self.subTest(new):
                ok, msg = self.M.rename(self.me, "Kid", new)
                self.assertIs(ok, False, msg); self.assertTrue(msg.strip())
        self.assertIn("不能当名字", self.tell("/member rename Kid 上级"))

    def test_uniqueness_is_normalized_and_only_for_active_members(self):
        """新名字、改成的名字不能和在岗成员的名字或键相同（大小写、全半角归一后比）；退场的不占名字，但它的键还占着：新成员的键加 -2。"""
        for n in ("Max", "max", "MAX", "Ｍａｘ", "ｍａｘ", "kid"):
            with self.subTest(n):
                self.assertIs(self.add(n)["ok"], False, f"{n!r} 和在岗成员重名")
        self.assertFalse(self.M.rename(self.me, "Kid", "MAX")[0])
        self.assertFalse(self.M.rename(self.me, "Kid", "kid")[0], "不能改成另一个在岗成员的键的写法")
        self.assertEqual(sorted(self.roster()), sorted(["Kid", "Max", "负责人"]))
        ok, msg = self.M.rename(self.me, "Kid", "kid")
        self.assertIs(ok, False, "不能改成自己键的另一个写法（大小写变体）"); self.assertIn("Kid", msg)
        self.assertIs(self.M.rename(self.me, "Max", "Lin")[0], True)
        self.assertIs(self.add("Max")["ok"], False, "改过名的成员的键还是 Max：别的成员不能叫 Max")
        self.assertIs(self.add("ＭＡＸ")["ok"], False)
        self.assertIs(self.M.rename(self.me, "Kid", "Max")[0], False)
        r = self.turn(["member", "--do", "retire", "--name", "Kid", "--why", "不用了"])[0]
        self.assertIs(r["ok"], True, r)
        r = self.add("Kid", intro="新来的")
        self.assertIs(r["ok"], True, f"退场的成员不占名字：{r}")
        self.assertEqual((TB.member(self.t, "Kid")["name"], self.M.display(TB.member(self.t, "Kid"))), ("Kid-2", "Kid"))
        self.assertEqual(self.M.get(self.me, "Kid")["status"], "retired")
        self.assertEqual(self.M.resolve(self.me, "Kid"), "Kid-2")

    def test_rename_checks_uniqueness_inside_the_state_lock(self):
        """唯一性是在状态锁里核的：锁外查的时候名字还空着，轮到锁里已经被别的进程占了，这次照样拒。"""
        real, other = self.M._lock, []

        def racing_lock(path):   # 这次改名刚要拿锁，另一个进程先拿到锁、把 Kid 改成了 Lin
            self.M._lock = real
            try: other.append(self.M.rename(self.me, "Kid", "Lin"))
            finally: self.M._lock = racing_lock
            return real(path)

        self.M._lock = racing_lock
        try: ok, msg = self.M.rename(self.me, "Max", "Lin")
        finally: self.M._lock = real
        self.assertEqual((ok, [o[0] for o in other]), (False, [True]), msg)
        self.assertIn("Lin", msg)
        self.assertEqual(sorted(self.roster()), sorted(["Lin", "Max", "负责人"]))

    def test_default_names_come_from_the_table_in_order(self):
        """没给名字：按内置名字表的顺序取第一个没被在岗成员占用的；占用的跳过；回执写明给了哪个，自己起的名不说取了。"""
        table = self.M._table_names(self.me)
        self.assertGreaterEqual(len(table), 40)
        self.assertEqual(len(table), len(set(table)))
        self.assertTrue(all(self.M.name_problem(self.me, n) == "" and not self.M.placeholder({"name": n}) for n in table), table[:5])
        self.assertTrue(all(re.search(r"[一-鿿]", n) for n in table), "中文实例取中文名")
        self.assertIs(self.add(table[0])["ok"], True, "先把表里第一个名字占了")
        a, ra = self.auto(); b, rb = self.auto()
        self.assertEqual((a, b), (table[1], table[2]))
        self.assertIn(a, self.text_of(ra)); self.assertIn(b, self.text_of(rb))
        self.assertEqual(self.M.pick_name(self.me), table[3])
        named = self.text_of(self.add("Zed"))
        self.assertIn("Zed", named); self.assertNotIn("名字表", named)

    def test_default_names_skip_names_taken_by_aliases(self):
        """别名也占名字：pick_name 和 tasks.py member --do add 不写 --name 都跳过被别名占着的表名。"""
        table = self.M._table_names(self.me)
        ok, msg = self.M.alias_add(self.me, 'Max', table[0], by='小王')
        self.assertTrue(ok, msg)
        self.assertEqual(self.M.pick_name(self.me), table[1])
        got, receipt = self.auto()
        self.assertEqual(got, table[1])

    def test_placeholder_names_get_a_hint_only_in_the_roster(self):
        """服务以前起的占位名（<项目>负责人、<项目>-S<N>、<项目>-lead）在名单里带一句改名提示；正经名字、名字表里取的、临时成员不带。"""
        for n, want in (("proj负责人", True), ("proj负责人2", True), ("proj-S3", True), ("proj-lead", True), ("proj-lead2", True), ("负责人", True),
                        ("Max", False), ("小林", False), ("林", False), ("宣发经理", False)):
            with self.subTest(n):
                self.assertIs(self.M.placeholder({"name": n, "status": "active", "project": "proj"}), want)
                self.assertIs(self.M.name_hint({"name": n, "status": "active", "project": "proj"}) == "placeholder", want)

    def test_owner_picked_names_that_only_look_like_a_placeholder_get_no_hint(self):
        """占位名只认服务自动起的那几种拼法：<项目>负责人、<项目>-S<N>、<项目>-lead，<项目>是成员自己项目的短名（服务替方案起的负责人是它那条线的名字）。
        主人自己起的名字只是长得像（主力负责人、运营-S2、销售-lead、交付负责人3）：不是占位名，/members 的文字名单和卡片里都不提示起名。"""
        for n in ("主力负责人", "运营-S2", "销售-lead", "交付负责人3"):
            self.assertIs(self.add(n, intro="正经成员")["ok"], True, n)
            self.assertIs(self.M.placeholder(TB.member(self.t, n)), False, n)
            self.assertEqual(self.M.name_hint(TB.member(self.t, n)), "", n)
            self.assertIsNone(AN.HINT.search(self.row(n)), f"{n} 是主人起的名字，名单里不该提示起名")
        card, _ = self.card()
        mine = [x.get('content', '') for x in AN.walk(card) if x.get('tag') == 'markdown' and str(x.get('content', '')).replace('**', '').startswith('主力负责人')]
        self.assertEqual(len(mine), 1, '夹具：卡片上有主力负责人这一块')
        self.assertIsNone(AN.HINT.search(mine[0]), '卡片上也不提示')
        for rec in ({"name": "proj负责人", "project": "proj"}, {"name": "proj-S3", "project": "proj"}, {"name": "proj-lead2", "project": "proj"},
                    {"name": "登录重构负责人", "project": "proj", "line": "登录重构"}):
            self.assertIs(self.M.placeholder(dict(rec, status="active")), True, rec)   # 服务起的照旧认
            self.assertIs(self.M.placeholder(dict(rec, status="active", temp=True)), False, rec)   # 临时成员不带
        self.assertIs(self.M.placeholder({"name": "临时-proj-1", "temp": True}), False)
        self.assertIs(self.M.placeholder(None), False)
        for n in ("Max", "Kid"):
            self.assertIsNone(AN.HINT.search(self.row(n)), n)
        self.assertIs(self.add("proj-S3")["ok"], True)
        self.assertRegex(self.row("proj-S3"), AN.HINT)

    def test_missing_name_refuses_and_lists_near_names(self):
        """按名字找不到人不回落到别人：说没有这个名字，列相近的（没有相近的列在岗的）；只差一个字母的写法能挑出来。"""
        for n in ("Mxa", "", "  ", None, "Nobody"):
            with self.subTest(n):
                self.assertIsNone(self.M.resolve(self.me, n)); self.assertIsNone(self.M.by_name(self.me, n))
        self.assertRegex(self.M.missing(self.me, "Mxa"), r"没有在岗的成员叫 Mxa.*Max")
        said = self.M.missing(self.me, "Nobody")
        self.assertTrue(said.startswith("没有在岗的成员叫 Nobody") and all(n in said for n in ("负责人", "Max", "Kid")), said)
        self.assertEqual(self.M.near(self.me, "Mxa"), ["Max"])
        self.assertEqual(self.M.near(self.me, "kd"), ["Kid"])
        self.assertEqual(self.M.near(self.me, "完全不像"), [])

    def test_stored_references_are_keys_and_names_are_only_for_reading(self):
        """存下来的引用（范围文件里的“发给”、成员的 perms.to）一律是键：改名后照旧找得到人。名字写法不当存下来的引用认（这个版本不往下存名字，
        名字会换、会给别人）；人、智能体照着给人读的那句话写的（locate）才先认现在的名字。找不到的不猜。"""
        self.assertIs(self.M.rename(self.me, "Max", "Lin")[0], True)
        kid = TB.member(self.t, "Kid")
        self.assertEqual(self.M.target_dest(self.me, kid, "成员 Max"), "Max", "键：改名以前的样子")
        self.assertEqual(self.M.target_dest(self.me, kid, "成员 =Max"), "Max", "写 =键 也认")
        self.assertIsNone(self.M.target_dest(self.me, kid, "成员 Lin"), "名字不当存下来的引用认")
        self.assertIsNone(self.M.target_dest(self.me, kid, "成员 没这个人"))
        self.assertEqual(self.M.locate(self.me, "Lin"), "Max", "照着给人读的那句话写（send --to 成员 Lin 里的那个名字）：认")
        self.assertEqual((self.M.by_ref(self.me, "Max"), self.M.by_ref(self.me, "成员 Max"), self.M.by_ref(self.me, "Lin")),
                         ("Max", "Max", ""), "按名字认到、又不知道这条引用是什么时候写的：不认（空串）")
        self.assertIsNone(self.M.by_ref(self.me, "没这个人"))


class EnglishEntry(AN.Names):
    """英文实例：名字表是英文名，找不到的话也是英文。"""
    LANG = "en"

    def test_english_table_and_messages(self):
        M, me = self.t.members, self.t._me()
        table = M._table_names(me)
        self.assertEqual(table[0], "Max")
        self.assertTrue(all(n.isascii() and re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{0,11}", n) for n in table), table[:5])
        self.assertGreaterEqual(len(table), 40)
        self.assertRegex(M.missing(me, "nobody"), r"[Nn]o active member named nobody")
        self.assertEqual(M.name_problem(me, "a#b"), self.t.tr("member.bad_name"))
        self.assertTrue(M.name_problem(me, "owner") and M.name_problem(me, "Controller"))


# ---------- 改掉的名字在每一个入口都不认 ----------
class AlwaysRule:
    """给主负责人（键 Max）立一条“总是允许”的规则。底座要有 tell（AN.WithMax）。本身没有测试。"""

    def always_rule(self):
        """给 Lin（键还是 Max）立一条“总是允许”的规则：成员的任务要读私密路径时发的“读私密”请求，主人点总是允许。
        #160 以后成员只做已批范围内的动作、批过的危险动作直接办，动作这条路上不再有“总是允许”；规则跟着成员的键走，看的、撤的都是它。"""
        P = self.t._mod("perms")
        pid = P.ask(self.me, "读私密", "Lin 要读 1 个路径", ["路径：/私密/资料"], {"type": "grant", "ref": "g1"}, subject="Max", key="/私密/资料", by="proj#1")[1]
        self.assertRegex(pid, r"^p\d+$")
        self.assertIn("总是允许", P.decide(self.me, pid, "always", "主人", {"grant": lambda tk, x, yes, by: "ok"})[0])
        self.assertIn("Lin", self.tell("/perms"))


class OldNameRefused(AlwaysRule, AN.WithMax):
    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Kid", title="文案")
        self.rename("Max", "Lin")

    def test_direct_prefixes(self):
        t = self.direct("Lin")
        for prefix in ("Lin：", "@Lin ", "Lin，"):
            text = AN.uniq(); self.tell(prefix + text)
            self.assertEqual([x["id"] for x in self.landed(text)], [t["id"]], prefix)
        for old in ("Max", "max", "Ｍａｘ"):
            with self.subTest(old):
                self.not_direct(old)

    def test_talk_and_model(self):
        key = self.b.session_key(self.e.ev("x"))
        said = self.tell("/talk Max")
        self.assertIn("没有这个在岗成员", said); self.assertIsNone(self.b.talk_get(key), "旧名字进不了对话")
        self.assertIn("Lin", self.tell("/talk Lin"))
        self.assertEqual(self.b.talk_get(key), "Max", "对话中记的是键")
        self.assertIn("和 Lin 直接对话", self.tell("/talk"))
        self.assertIn("Lin", self.b.model_command(["Lin", "claude", "opus"]))
        said = self.b.model_command(["Max", "claude", "opus"])
        self.assertNotIn("定下了", said); self.assertIn("Max", said)

    def test_member_line_project_and_trigger_commands(self):
        self.assertIs(self.show("Lin")["ok"], True)
        self.assertIs(self.show("Max")["ok"], False, "旧名字查不到成员")
        add = ["member", "--do", "add", "--repo", self.repo, "--intro", "x", "--objective", "y"]
        for argv in (["member", "--do", "set", "--name", "Max", "--title", "x"], ["member", "--do", "retire", "--name", "Max", "--why", "x"],
                     add + ["--name", "Nia", "--parent", "Max"], ["member", "--do", "set", "--name", "Kid", "--parent", "Max"],
                     ["trigger", "--do", "add", "--member", "Max", "--when", "每 30 分钟", "--session", "新开"],
                     ["line", "--do", "open", "--name", "L1", "--member", "Max"], ["project", "--do", "set", "--project", "proj", "--member", "Max"]):
            with self.subTest(" ".join(argv)):
                r = self.turn(argv, stdin="看一眼")[0]
                self.assertIs(r["ok"], False, r); self.assertIn("Max", str(r.get("error") or ""), r)
        self.assertIsNone(self.M.line_get(self.me, self.repo, "L1"), "线没开")
        self.assertEqual(sorted(self.M.names(self.me)), sorted(["Kid", "Lin", "负责人"]))
        self.assertIs(self.turn(["trigger", "--do", "add", "--member", "Lin", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]["ok"], True)

    def test_handoff_dispatch_send_and_revoke(self):
        words = AN.uniq("把价格表重写一遍")
        self.turn(["handoff", "--to", "Max", "--title", "重写价格表"], stdin="背景", words=words)
        self.assertEqual(self.landed(words), [], "handoff --to 旧名字送不到")
        words2 = AN.uniq("再改一下登录页")
        self.turn(["handoff", "--to", "Lin", "--title", "处理登录页"], stdin="背景", words=words2)
        self.assertEqual(len(self.landed(words2)), 1)
        d, err = self.M.dispatch_fields(self.me, {"member": "Max"}, self.repo)
        self.assertEqual((d, "没有在岗的成员叫 Max" in str(err)), (None, True), err)
        t = self.direct("Lin")
        kid = self.direct("Kid")
        lin_says = dict(self.t.dl.task_sender(self.me, self.t.load(t["id"])), owner=False)
        self.t.dl.submit(self.me, lin_says, "成员 Kid", "留言", "给新名字的")
        self.assertTrue([i for i in self.t.inbox_items(kid["id"]) if "给新名字的" in i["text"]])
        kid_says = dict(self.t.dl.task_sender(self.me, self.t.load(kid["id"])), owner=False)
        self.t.dl.submit(self.me, kid_says, "成员 Max", "留言", "给旧名字的")   # 改名前写下的任务书、范围文件里的“成员 旧名”照样送得到，不拒
        self.assertTrue([i for i in self.t.inbox_items(t["id"]) if "给旧名字的" in i["text"]])
        self.always_rule()
        listing = self.tell("/perms")
        self.assertRegex(listing, r"成员 Lin 第 1 条"); self.assertNotIn("成员 Max", listing)
        said = self.tell("/perms revoke Max 1")
        self.assertNotIn("撤了", said); self.assertIn("没有在岗的成员叫 Max", said); self.assertIn("=Max", said)
        said = self.tell("/perms revoke Lin 1")
        self.assertRegex(said, r"撤了：成员 Lin")

    def test_rename_by_old_name_is_refused_and_the_new_one_works(self):
        said = self.tell("/member rename Max Eve")
        self.assertIn("没有在岗的成员叫 Max", said)
        self.assertIn("Lin", self.roster())
        self.assertIn("Lin 改名为 Eve", self.tell("/member rename Lin Eve"))


# ---------- 新来的成员用了退场成员的名字（键带 -2）：写的名字归在岗的那个，存下来的引用还认原来的键 ----------
class SecondBo(AlwaysRule, AN.WithMax):
    """最早的 Bo（键 Bo）有下级 Zed（结果投给 Bo）。Bo 退场以后又来了一个叫 Bo 的（键 Bo-2）。底座本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Bo", title="文案", parent="Max")
        self.added("Kid", title="助理", parent="Max")
        self.added("Zed", title="给旧 Bo 打下手", parent="Max", to="Bo")
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Bo", "--why", "走了"])[0]["ok"], True)
        self.added("Bo", title="新来的", parent="Max")
        self.P, self.n = self.t._mod("perms"), 0

    def rule(self, subject):
        """给 subject（成员的键）立一条总是允许的规则。"""
        self.n += 1
        pid = self.P.ask(self.me, "对外", "成员任务要做事", ["行"], {"type": "probe", "ref": f"r{self.n}"}, subject=subject, key=f"r{self.n}", by="t")[1]
        self.assertIn("总是允许", self.P.decide(self.me, pid, "always", "测试", {"probe": lambda tk, x, yes, by: "ok"})[0])

    def rules(self): return {k: [r["key"] for r in rs] for k, rs in self.P.load(self.me)["rules"].items() if k != "主控"}

    def test_the_typed_name_is_the_active_member_and_the_key_form_reaches_the_retired_one(self):
        """写“Bo”是现在叫 Bo 的那个在岗成员（键 Bo-2）；写“=Bo”才是退场的那个。"""
        self.assertEqual((TB.member(self.t, "Bo")["name"], self.M.display(TB.member(self.t, "Bo"))), ("Bo-2", "Bo"))
        self.assertEqual(self.M.get(self.me, "Bo")["status"], "retired")
        self.assertEqual([self.M.resolve(self.me, w) for w in ("Bo", "=Bo", "Bo-2", "bo", "Ｂｏ")], ["Bo-2", "Bo", None, None, None], "按名字找只认现在的名字，要正好一样；键要写 =键")
        self.assertEqual([self.M.locate(self.me, w) for w in ("Bo", "=Bo", "Bo-2", "bo")], ["Bo-2", "Bo", "Bo-2", None], "写在任务书里的认不到名字可以当键认")
        self.assertEqual(self.M.by_name(self.me, "Bo")["name"], "Bo-2")
        self.assertEqual(self.M.by_name(self.me, "=Bo")["status"], "retired")

    def test_quote_reply_finds_the_member_by_the_name_it_has_now(self):
        """企微里引用成员说的话回复，引用头写的是它当时的名字：新来的 Bo 头上是【Bo】（键是 Bo-2，对不上）；它改了名，头上是改名后的名字。"""
        tb = self.direct("Bo")
        self.assertEqual(tb["member"], "Bo-2")
        self.quoted_lands(tb, "Bo · 新来的", "新 Bo 交回的话")
        self.rename("Bo", "Bao")
        self.quoted_lands(tb, "Bao · 新来的", "改名后交回的话")

    def quoted_lands(self, t, head, text):
        """成员的任务 t 直达了一句 text（企微私聊里发出去了）；主人在企微私聊里引用这条回复，话要落回 t，不进主控。"""
        idem = AN.uniq("q")
        self.t.dl.direct(self.me, self.t.load(t["id"]), "完成", text, idem=idem)
        rec = [x for x in self.t.dl.load(self.me) if x.get("idem") == idem][-1]
        self.t.dl.update(self.me, rec["id"], status="sent", sent_key="wecom-p2p")
        self.b.WECOM = dict(self.b.WECOM, owner_userid="boss")
        words, n = AN.uniq("引用着回"), len(self.e.streams)
        ev = self.e.ev(words, channel="wecom", sender="boss", chat="wecom-p2p"); ev["quoted"] = {"content": f"【{head}】\n{text}"}
        self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        self.assertEqual([x["id"] for x in self.landed(words)], [t["id"]], f"引用【{head}】的回复要送回它（收件箱里有这句原话的任务）")
        self.assertEqual(len(self.e.streams), n, "引用回复不进主控")

    def test_new_references_go_to_the_new_member_and_old_ones_stay_with_the_old_one(self):
        """写给最早的 Bo 的“发给 Bo”（存的是键）：Bo 退场以后结果交上级，不落到同名的后来者手里；后来写的“发给 Bo”给新的 Bo。"""
        zed = TB.member(self.t, "Zed")
        self.assertEqual(zed["perms"]["to"], "Bo")
        self.assertEqual((self.M.dest_of(self.me, zed), self.M.parent_of(self.me, zed)), ("Max", "Max"))
        self.added("Yan", title="给新 Bo 打下手", parent="Max", to="Bo")
        yan = TB.member(self.t, "Yan")
        self.assertEqual((yan["perms"]["to"], self.M.dest_of(self.me, yan)), ("Bo-2", "Bo-2"))
        self.assertEqual(self.M.target_dest(self.me, yan, "成员 Bo", self.M.locate), "Bo-2", "任务书里照现在的名字写的，按名字认")
        self.assertEqual(self.M.target_dest(self.me, yan, "Bo"), None, "存下来的引用按键认：裸的 Bo 是最早的那个，退场了就不发给任何人")
        self.assertIsNone(self.M.target_dest(self.me, yan, "成员 没这个人", self.M.locate))
        r = self.turn(["trigger", "--do", "add", "--member", "Yan", "--to", "成员 Bo", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        sc = [x for x in self.t._mod("scheduler").all_() if x.get("member") == "Yan"]
        self.assertEqual([(x.get("to")) for x in sc], ["成员 Bo-2"], "触发器的“发给”存键")

    def test_run_addressed_to_the_later_bo_reaches_the_later_bo(self):
        """新 Bo 的键是 Bo-2、名字是 Bo。给它写的触发器（存下来的“发给”是“成员 Bo-2”）跑起来：任务照任务书写的“成员 Bo”、照键写的“成员 Bo-2”都送到新 Bo。"""
        self.added("Yan", title="给新 Bo 打下手", parent="Max", to="Bo")
        r = self.turn(["trigger", "--do", "add", "--member", "Yan", "--to", "成员 Bo", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        run = self.t._mod("scheduler").fire(self.me, [x for x in self.t._mod("scheduler").all_() if x.get("member") == "Yan"][0])
        self.t.update(run["id"], status="running")
        self.assertRegex(run["brief"], r"结果投递给：成员 Bo（")
        for to in ("成员 Bo", "成员 Bo-2", "成员 =Bo-2"):
            with self.subTest(to):
                out = self.t._outbox_do(self.t.load(run["id"]), {"op": "send", "to": to, "kind": "留言", "text": "给新Bo-" + to})
                self.assertIn("已送到 Bo", out, out)
        got = sorted({x.get("member") for x in self.t.all_tasks() if any("给新Bo-" in (i.get("text") or "") for i in self.t.inbox_items(x["id"]))})
        self.assertEqual(got, ["Bo-2"], "都是新 Bo（Bo-2），不是退场的那个")
        with self.assertRaises(ValueError) as cm:
            self.t._outbox_do(self.t.load(run["id"]), {"op": "send", "to": "成员 Max", "kind": "留言", "text": "给新Bo-不该送"})
        self.assertIn("只能投给 成员 Bo", str(cm.exception))

    def test_perms_list_and_revoke_tell_the_two_apart(self):
        """/perms 里退场的 Bo 和在岗的 Bo 各列各的，退场的写明按 =键 撤；撤哪个就是哪个。"""
        self.rule("Bo"); self.rule("Bo-2")
        said = self.tell("/perms")
        rows = [l.strip("- ").strip() for l in said.splitlines() if l.startswith("- ")]
        self.assertEqual(len(rows), 2, said)
        self.assertTrue(any(l.startswith("成员 Bo 第 1 条") for l in rows), rows)
        self.assertTrue(any(l.startswith("成员 Bo（") and "=Bo" in l and "第 1 条" in l for l in rows), rows)
        self.assertIn("/perms revoke =Bo 1", said)
        said = self.tell("/perms revoke Bo 1")
        self.assertRegex(said, r"撤了")
        self.assertEqual(self.rules(), {"Bo": ["r1"]}, "撤的是在岗的 Bo（Bo-2）那条")
        said = self.tell("/perms revoke =Bo 1")
        self.assertRegex(said, r"撤了")
        self.assertEqual(self.rules(), {})


# ---------- 重名不卡死：退回上一版，它照名单上的名字又建了一个同名的成员，再升级 ----------
class SameName(AN.WithMax):
    """Bo 改名成 Lin（键还是 Bo）；退回上一版，它照名单上的 Lin 又建了一个成员（旧版的键就是名字，没有名字字段，建得比 Bo 晚）。底座本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Bo", title="文案", parent="Max")
        self.rename("Bo", "Lin")
        old = dict(TB.member(self.t, "Lin"), name="Lin", title="旧版建的", created=time.time() + 60)
        old.pop("display", None); old.pop("approved", None); old.pop("perms", None); old.pop("session", None)
        with self.M.editing(self.me) as (ms, d): ms["Lin"] = old

    def test_startup_tells_the_later_one_apart_and_the_roster_hints(self):
        """服务起来时把重名理开：先建的留原名，后来的加 -2，名单里提示主人给它改名；不改成员的键。"""
        self.assertEqual(sorted(self.M.display(m) for m in self.M.live(self.me) if self.M.display(m) == "Lin"), ["Lin", "Lin"])
        self.b.migrate_start()
        self.assertEqual((TB.member_key(self.t, "Lin"), TB.member_key(self.t, "Lin-2")), ("Bo", "Lin"))
        self.assertEqual(self.M.get(self.me, "Lin").get("name_clash"), "Lin")
        self.assertIsNone(AN.HINT.search(self.row("Lin")), "留着原名的那个不用改")
        self.assertRegex(self.row("Lin-2"), AN.HINT)
        self.assertEqual(self.b.migrate_start(), None, "再做一遍不报错")
        self.assertEqual(sorted(self.roster()), sorted(["Lin", "Lin-2", "Max", "负责人"]))

    def test_no_entry_gets_stuck(self):
        """不等人改名，每个按名字找人的入口都认得：写的 Lin 是先建的那个（键 Bo），Lin-2 是后来的。"""
        self.assertEqual(self.M.resolve(self.me, "Lin"), "Bo", "按名字找人遇到重名，先理开")
        self.assertEqual((self.M.locate(self.me, "Lin"), self.M.by_name(self.me, "Lin-2")["name"]), ("Bo", "Lin"))
        r = self.turn(["member", "--do", "set", "--name", "Lin", "--title", "改过了"])[0]
        self.assertIs(r["ok"], True, r)
        self.assertEqual((TB.member(self.t, "Lin")["title"], TB.member(self.t, "Lin")["name"]), ("改过了", "Bo"))
        self.assertIn("Lin-2 改名为 Nia", self.tell("/member rename Lin-2 Nia"))
        self.assertEqual(self.M.name_hint(TB.member(self.t, "Nia")), "", "主人给它改了名，提示撤了")
        key = self.b.session_key(self.e.ev("x"))
        self.assertIn("Lin", self.tell("/talk Lin")); self.assertEqual(self.b.talk_get(key), "Bo")
        self.b.talk_clear(key)
        d, err = self.M.dispatch_fields(self.me, {"member": "Lin"}, self.repo)
        self.assertEqual((d or {}).get("member"), "Bo", err)
        t = self.direct("Lin")
        self.assertEqual(t["member"], "Bo")
        self.t.update(t["id"], status="done", _force=True)
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Lin", "--why", "不用了"])[0]["ok"], True)
        self.assertEqual(self.M.get(self.me, "Bo")["status"], "retired")
        self.not_direct("Lin")   # 退场的不接活：没有在岗的叫这个名字，不派给退场的那个
        self.assertIs(self.show("Lin")["ok"], True, "看档案还认得退场的那个")

    def test_not_found_says_how_to_write_it(self):
        """找不到的时候给一个能用的写法：改过名的写 =键，退场的写 =键。"""
        said = self.M.missing(self.me, "Bo")
        self.assertIn("=Bo", said); self.assertIn("Lin", said)
        self.b.migrate_start()
        said = self.M.missing(self.me, "Nobody")
        self.assertTrue(said.startswith("没有在岗的成员叫 Nobody"), said)


# ---------- 改名以后：范围文件里给机器读的存键，任务书里给人读的写当前名字 ----------
class ScopeFile:
    @staticmethod
    def scope_of(path):
        with open(path, encoding="utf-8") as f: return json.load(f)


class RenamedInScope(ScopeFile, AN.WithMax):
    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Kid", title="文案")
        r = self.turn(["trigger", "--do", "add", "--member", "Kid", "--to", "成员 Max", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        self.S = self.t._mod("scheduler")
        self.sc = [x for x in self.S.all_() if x.get("member") == "Kid"][0]
        run0 = self.S.fire(self.me, self.sc)
        self.assertEqual(self.scope_of(run0["scope"])["to"], "成员 Max")
        self.t.update(run0["id"], status="done", _force=True)
        self.rename("Max", "Lin")

    def test_scope_stores_the_key_the_brief_says_the_name_and_both_arrive(self):
        """范围文件里给机器读的“发给”存键（退回上一版，旧版照它认得出原来那个人）；任务书里给人读的那句写现在的名字。
        照任务书写的（成员 Lin）、照范围文件写的（成员 Max）、“上级”都送到同一个人。"""
        run = self.S.fire(self.me, self.sc); self.t.update(run["id"], status="running")
        self.assertEqual((run["member"], self.scope_of(run["scope"])["to"]), ("Kid", "成员 Max"), "范围文件存的是键，不是名字")
        self.assertRegex(run["brief"], r"结果投递给：成员 Lin（")
        self.assertNotIn("成员 Max", run["brief"], "给人读的那句不出现旧名字")
        self.assertEqual(self.scope_of(os.path.join(self.S.DIR, str(self.sc["id"]), "scope.json"))["to"], "成员 Max")
        self.assertFalse(os.path.exists(os.path.join(self.S.DIR, str(self.sc["id"]), "scope-now.json")), "不为改名另写一份范围文件")
        self.assertIn("发给：成员 Lin", self.S.scope_text(self.sc, self.me), "同事建定时任务时发给主人批的范围：写名字")
        for to, mark in (("成员 Lin", "定时运行的话→新名字"), ("成员 Max", "定时运行的话→旧名字"), ("上级", "定时运行的话→上级")):
            with self.subTest(to):
                out = self.t._outbox_do(self.t.load(run["id"]), {"op": "send", "to": to, "kind": "留言", "text": mark})
                self.assertIn("已送到 Lin", out, out)
                got = sorted({(x.get("member"), x["id"]) for x in self.t.all_tasks() if any(mark in (i.get("text") or "") for i in self.t.inbox_items(x["id"]))})
                self.assertEqual([g[0] for g in got], ["Max"], f"{to}：{out!r}")
        with self.assertRaises(ValueError) as cm:
            self.t._outbox_do(self.t.load(run["id"]), {"op": "send", "to": "成员 Kid", "kind": "留言", "text": "定时运行的话→不该送"})
        self.assertIn("只能投给 成员 Lin", str(cm.exception))

    def test_plain_task_writes_the_old_name_too(self):
        kt = self.e.task(member="Kid", thing="成员-Kid", status="running", title="Kid 的活")
        sender = dict(self.t.dl.task_sender(self.me, kt), owner=False)
        for to, mark in (("成员 Max", "普通任务的话→旧名字"), ("成员 Lin", "普通任务的话→新名字")):
            with self.subTest(to):
                out = self.t.dl.submit(self.me, sender, to, "留言", mark)
                self.assertIn("已送到 Lin", out, out)   # 回执里也是现在的名字
        got = sorted({(x.get("member"), x["id"]) for x in self.t.all_tasks() if any("普通任务的话→" in (i.get("text") or "") for i in self.t.inbox_items(x["id"]))})
        self.assertEqual([g[0] for g in got], ["Max"], got)


# ---------- 改名以后：成员发出去的每条话署的都是它现在的名字 ----------
class RenamedSignature(AN.WithMax):
    def test_what_the_member_sends_is_signed_with_the_name_it_has_now(self):
        """成员改名以后，它发给主人的话（问题、回报）记下来的署名是现在的名字：/status、/todo 的“某某问你”读的就是这一栏；
        找人、引用回复用的内部标识还是键，不变。"""
        t = self.direct("Max")
        self.rename("Max", "Lin")
        me = self.t._me()
        self.t.update(t["id"], status="running")
        q = AN.uniq("要不要买")
        self.t.dl.submit(me, dict(self.t.dl.task_sender(me, self.t.load(t["id"])), owner=False), "主人", "问题", q)   # 成员的任务问主人一句：上级是主人，原样直达
        done = AN.uniq("做好了")
        self.t.dl.direct(me, self.t.load(t["id"]), "完成", done, idem=AN.uniq("d"))
        recs = [r for r in self.t.dl.load(me) if r.get("direct") and r["text"] in (q, done)]
        self.assertEqual(sorted(r["text"] for r in recs), sorted([q, done]))
        for r in recs:
            with self.subTest(r["kind"]):
                self.assertEqual((r["from"]["label"], r["from"]["type"]), ("Lin", "member"), "署名写现在的名字")
                self.assertEqual((r["from"]["member"], r["from"]["ref"]), ("Max", "Max"), "找人用的内部标识还是键")


# ---------- 存下来的“发给”是键：定时运行投给谁以它为准，不按任务里写的名字重新找人 ----------
class StaleNameRef(ScopeFile, AN.WithMax):
    """Yan 的定时任务建的时候写好了“发给 成员 Bo”（存下来的是最早那个 Bo 的键）。底座本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Bo", title="文案", parent="Max")
        self.added("Yan", title="助理", parent="Max")
        r = self.turn(["trigger", "--do", "add", "--member", "Yan", "--to", "成员 Bo", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        self.S = self.t._mod("scheduler")
        self.sc = [x for x in self.S.all_() if x.get("member") == "Yan"][0]
        self.assertEqual(self.sc.get("to"), "成员 Bo", "存下来的“发给”是键（最早那个 Bo 的键就是 Bo）")

    def second_bo(self):
        """最早的 Bo 退场，又来了一个叫 Bo 的（键 Bo-2）。"""
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Bo", "--why", "走了"])[0]["ok"], True)
        self.added("Bo", title="新来的", parent="Max")
        self.assertEqual(TB.member(self.t, "Bo")["name"], "Bo-2")

    def box_send(self, run, to, mark):
        """定时运行的沙箱里交的一条投递，服务照 _outbox_do 办。返回回执。"""
        return self.t._outbox_do(self.t.load(run["id"]), {"op": "send", "to": to, "kind": "留言", "text": mark})

    def landed(self, mark):
        return sorted({(x.get("member"), x["id"]) for x in self.t.all_tasks() if any(mark in (i.get("text") or "") for i in self.t.inbox_items(x["id"]))})

    def test_run_goes_to_the_upper_not_the_later_member_with_the_same_name(self):
        self.second_bo()
        run = self.S.fire(self.me, self.sc); self.t.update(run["id"], status="running")
        self.assertEqual(self.scope_of(run["scope"])["to"], "成员 Bo", "范围文件里给机器读的还是那条存下来的引用")
        out = self.box_send(run, "成员 Bo", "SREF-给Bo")
        self.assertIn("已送到 Max", out); self.assertIn("成员 Bo 已经退场：这次的结果交给上级 Max", out)
        self.assertEqual([m for m, _ in self.landed("SREF-给Bo")], ["Max"], "照任务书写的“成员 Bo”交给上级，不落到新的 Bo（Bo-2）手里")
        out = self.box_send(run, "上级", "SREF-给上级")
        self.assertIn("已送到 Max", out); self.assertEqual([m for m, _ in self.landed("SREF-给上级")], ["Max"])
        for to in ("成员 Bo-2", "成员 Kid"):
            with self.subTest(to):
                with self.assertRaises(ValueError) as cm: self.box_send(run, to, "SREF-不该送")
                self.assertIn("只能投给", str(cm.exception))
        self.assertEqual(self.landed("SREF-不该送"), [])

    def test_brief_tells_the_run_when_the_recipient_retired(self):
        run = self.S.fire(self.me, self.sc)
        self.assertRegex(run["brief"], r"结果投递给：成员 Bo（不用回复")
        self.t.update(run["id"], status="done", _force=True)
        self.second_bo()
        run = self.S.fire(self.me, self.sc)
        self.assertIn("结果投递给：成员 Bo（成员 Bo 已经退场：这次的结果交给上级 Max）", run["brief"])

    def test_a_note_that_cannot_be_figured_out_stops_the_delivery(self):
        """交上级时跟去的说明算不出来（定下该投给谁以后、再算说明时出错）：这次投递就失败，不悄悄投了却不说明。"""
        self.second_bo()
        run = self.S.fire(self.me, self.sc); self.t.update(run["id"], status="running")
        real, need = self.M.ref_dest, []
        def counting(*a, **kw): need.append(1); return real(*a, **kw)
        self.M.ref_dest = counting
        try: self.t._to_ok(self.t.load(run["id"]), "成员 Bo")
        finally: self.M.ref_dest = real
        seen = []
        def flaky(*a, **kw):
            seen.append(1)
            if len(seen) > len(need): raise OSError("范围文件这会儿读不了")
            return real(*a, **kw)
        self.M.ref_dest = flaky
        try:
            with self.assertRaises(OSError) as cm: self.box_send(run, "成员 Bo", "SREF-没说明")
        finally: self.M.ref_dest = real
        self.assertIn("读不了", str(cm.exception))
        self.assertGreater(len(seen), len(need), "错出在定下该投给谁以后（算说明的那一次）")
        self.assertEqual(self.landed("SREF-没说明"), [], "没投")

    def test_writing_upper_still_follows_the_members_own_recipient(self):
        """范围里写的是“主控”（建定时任务的时候成员没另设结果发给谁）：任务写“上级”“主控”照老规矩走成员自己的“结果发给谁”——
        后来给它设了 --to，就发给那个人；不是硬指它的上级。"""
        self.added("Ula", title="助理", parent="Max")
        r = self.turn(["trigger", "--do", "add", "--member", "Ula", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        sc = [x for x in self.S.all_() if x.get("member") == "Ula"][0]
        self.assertEqual(sc.get("to"), "主控")
        r = self.turn(["member", "--do", "set", "--name", "Ula", "--to", "Bo", "--why", "结果给 Bo 看"])[0]
        self.assertIs(r["ok"], True, r)
        self.assertEqual(TB.member(self.t, "Ula")["perms"]["to"], "Bo", "成员自己的“结果发给谁”存的是键")
        run = self.S.fire(self.me, sc); self.t.update(run["id"], status="running")
        for to, mark in (("上级", "UP-上级"), ("主控", "UP-主控")):
            with self.subTest(to):
                out = self.box_send(run, to, mark)
                self.assertIn("已送到 Bo", out, out)
                self.assertEqual([m for m, _ in self.landed(mark)], ["Bo"])
        self.assertIn("已送到 Max", self.box_send(run, "成员 Max", "UP-指名上级"), "指名写上级（和“上级”落到同一个人）照老规矩也放行")
        with self.assertRaises(ValueError): self.box_send(run, "成员 Yan", "UP-不该送")
        self.assertEqual(self.landed("UP-不该送"), [])

    def test_old_data_resolved_by_name_is_refused_when_that_member_is_newer(self):
        """老数据里存成名字的引用：原来那个成员的档案没了、名字给了别人以后，按名字认到的成员必须不晚于这条引用写下的时候才认；
        不认就按原成员已退场交上级。这条引用是后来才写的（成员建了以后才 --to 它），就认。"""
        self.added("Zed", title="给 Bo 打下手", parent="Max", to="Bo")
        zed = TB.member(self.t, "Zed")
        self.assertEqual(zed["perms"]["to"], "Bo")
        self.second_bo()
        with self.M.editing(self.me) as (ms, d): ms.pop("Bo")   # 最早那个 Bo 的档案被清掉了：存下来的 "Bo" 现在只剩按名字能认到新的 Bo（Bo-2）
        self.assertEqual((self.M.get(self.me, "Bo-2")["status"], self.M.resolve(self.me, "Bo")), ("active", "Bo-2"))
        self.assertEqual(self.M.by_ref(self.me, "Bo", at=zed["perms_at"]), "", "新的 Bo 建得比这条引用晚：不认")
        self.assertEqual(self.M.dest_of(self.me, zed), "Max", "按原成员已退场办：交上级")
        self.assertEqual(self.M.by_ref(self.me, "Bo"), "", "不知道引用是什么时候写的：按名字认到的一律不认")
        r = self.turn(["member", "--do", "set", "--name", "Zed", "--to", "Bo", "--why", "换成新的 Bo"])[0]
        self.assertIs(r["ok"], True, r)
        self.assertEqual(self.M.dest_of(self.me, TB.member(self.t, "Zed")), "Bo-2", "这条引用是新的 Bo 建了以后才写的：认")
        self.assertGreater(TB.member(self.t, "Zed")["perms_at"], self.M.get(self.me, "Bo-2")["created"])


# ---------- 企微引用回复：成员连着改名、名字又给了别人，引用的还是发出那条话的那个人 ----------
class QuoteAfterRenames(AN.WithMax):
    def sent(self, t, text):
        """成员的任务 t 直达了一句 text（企微私聊里发出去了）。"""
        me, idem = self.t._me(), AN.uniq("q")
        self.t.dl.direct(me, self.t.load(t["id"]), "完成", text, idem=idem)
        rec = [x for x in self.t.dl.load(me) if x.get("idem") == idem][-1]
        self.t.dl.update(me, rec["id"], status="sent", sent_key="wecom-p2p")
        return rec

    def quote_lands(self, name, body, t, mark):
        """主人在企微私聊里引用【name】发的那句 body 回一句话：要落回 t。"""
        self.b.WECOM = dict(self.b.WECOM, owner_userid="boss")
        n = len(self.e.streams)
        ev = self.e.ev(mark, channel="wecom", sender="boss", chat="wecom-p2p"); ev["quoted"] = {"content": f"【{name} · 宣发经理】\n{body}"}
        self.b.dispatch(ev); self.e.drain()
        for _ in range(3): self.b.delivery_tick(); self.e.drain()
        self.assertEqual([x["id"] for x in self.landed(mark)], [t["id"]], f"引用【{name}】发的“{body}”要送回发出它的那个成员")
        self.assertEqual(len(self.e.streams), n, "引用回复不进主控")

    def test_quote_reaches_whoever_sent_it_however_the_names_changed(self):
        t = self.direct("Max")
        self.added("Kid", title="文案")
        self.rename("Max", "Lin")
        self.assertEqual(self.sent(t, "中间名字时交回的话")["from"]["label"], "Lin", "记录里记的是发出时的署名")
        self.rename("Lin", "Ann")
        self.quote_lands("Lin", "中间名字时交回的话", t, "QR-回中间名")   # 连着改了两次名：引用它用中间名字发的话，还找得到
        self.rename("Kid", "Lin")
        kt = self.direct("Lin")
        self.sent(kt, "新 Lin 自己的话")
        self.quote_lands("Lin", "中间名字时交回的话", t, "QR-再回中间名")  # 名字给了别人：引用原来那条话，还是原来那个成员的
        self.quote_lands("Lin", "新 Lin 自己的话", kt, "QR-回新Lin")      # 引用的是新 Lin 的话：是新 Lin 的
        self.assertEqual((TB.member_key(self.t, "Lin"), TB.member_key(self.t, "Ann")), ("Kid", "Max"))


# ---------- 任务里照任务书写的“成员 X”：按名字认到的成员比这个任务建得晚，不投给它 ----------
class LateMember(AN.WithMax):
    """Kid 的任务书里写着“用 tasks.py send --to 成员 Bo 把结果交给 Bo”。底座本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Bo", title="文案", parent="Max")
        self.added("Kid", title="助理", parent="Max")
        self.task = self.e.task(member="Kid", thing="成员-Kid", status="running", title="照任务书投结果", brief="做完以后用 tasks.py send --to 成员 Bo --kind 留言 把结果交给 Bo。")

    def says(self, to, mark):
        return self.t.dl.submit(self.me, dict(self.t.dl.task_sender(self.me, self.t.load(self.task["id"])), owner=False), to, "留言", mark)

    def landed(self, mark):
        return sorted({(x.get("member"), x["id"]) for x in self.t.all_tasks() if any(mark in (i.get("text") or "") for i in self.t.inbox_items(x["id"]))})

    def test_name_that_went_to_a_member_built_after_the_task_goes_to_the_upper(self):
        """任务书写下的时候 Bo 是最早那个；Bo 退场、又来了一个叫 Bo 的（建得比任务晚）：照任务书投“成员 Bo”不落到新的 Bo 手里，
        交上级，回执里说清并给出能用的写法；照着写 =键 就投给它。"""
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Bo", "--why", "走了"])[0]["ok"], True)
        self.added("Bo", title="新来的", parent="Max")
        self.assertEqual(TB.member_key(self.t, "Bo"), "Bo-2")
        out = self.says("成员 Bo", "照任务书交给Bo")
        self.assertRegex(out, r"^没投给成员 Bo：它是这个任务建了以后才建的")
        self.assertIn("这次交给上级 Max", out); self.assertIn("写 send --to 成员 =Bo-2", out)
        self.assertEqual([m for m, _ in self.landed("照任务书交给Bo")], ["Max"], "交上级，不落到新的 Bo 手里")
        out = self.says("成员 =Bo-2", "明确指名给新Bo")
        self.assertIn("已送到 Bo", out, out)
        self.assertEqual([m for m, _ in self.landed("明确指名给新Bo")], ["Bo-2"], "写 =键 的是明确指人，放行")

    def test_member_that_was_there_when_the_task_was_written_is_reached_by_any_of_its_names(self):
        """任务书写下时就在的成员：照它现在的名字、改名前的名字（键）写都投得到（新任务、改过名都一样），不受这条规矩影响。"""
        self.assertIs(self.M.rename(self.me, "Bo", "Bao")[0], True)
        for to, mark in (("成员 Bao", "现在的名字"), ("成员 Bo", "改名前的名字"), ("成员 =Bo", "写 =键")):
            with self.subTest(to):
                self.assertIn("已送到 Bao", self.says(to, mark), to)
                self.assertEqual([m for m, _ in self.landed(mark)], ["Bo"])
        later = self.e.task(member="Kid", thing="成员-Kid", status="running", title="后来建的任务", brief="之后再投")
        self.t.update(self.task["id"], status="done", _force=True)
        self.assertIn("已送到 Bao", self.t.dl.submit(self.me, dict(self.t.dl.task_sender(self.me, later), owner=False), "成员 Bao", "留言", "后来建的"))
        self.assertEqual([m for m, _ in self.landed("后来建的")], ["Bo"])


# ---------- 留言箱：以成员的键为键；老数据、同名的人都认不错 ----------
class Mailbox(AN.WithMax):
    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()

    def stored(self):
        with open(self.M._mail_p(self.me), encoding="utf-8") as f: return json.load(f)

    def test_mail_for_an_older_member_with_the_same_name_stays_with_it(self):
        """复审第七轮：老 Bo 收过留言，退场；又来了一个叫 Bo 的（键 Bo-2）。给老 Bo 的留言不给新的 Bo，
        老 Bo 的箱（键 Bo）不并进 Bo-2、也不被删；按键读老 Bo 的箱还是它自己的。"""
        self.added("Bo", title="文案")
        self.M.mail_add(self.me, "Bo", "小王", "给老 Bo 的", idem="b1")
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Bo", "--why", "走了"])[0]["ok"], True)
        self.added("Bo", title="新来的")
        self.assertEqual(TB.member_key(self.t, "Bo"), "Bo-2")
        self.assertEqual(self.M.mail_unread(self.me, "Bo-2"), [], "新的 Bo 没收到给老 Bo 的留言")
        self.assertEqual(self.M.mail_take(self.me, "Bo-2"), [])
        self.assertEqual([x["text"] for x in self.stored()["Bo"]], ["给老 Bo 的"], "老 Bo 的箱原样留着")
        self.M.mail_add(self.me, "Bo", "小王", "给新 Bo 的", idem="b2")   # 拿名字来存：换成键 Bo-2
        self.assertEqual([x["text"] for x in self.M.mail_unread(self.me, "Bo-2")], ["给新 Bo 的"])
        self.assertEqual([x["text"] for x in self.M.mail_unread(self.me, "=Bo")], ["给老 Bo 的"], "按内部标识读老 Bo 的箱，还是它自己的")
        self.assertEqual([x["text"] for x in self.M.mail_unread(self.me, "Bo")], ["给新 Bo 的"], "写 Bo 是在岗的新 Bo，不是退场的那个")
        self.assertEqual([x["text"] for x in self.M.mail_take(self.me, "Bo-2")], ["给新 Bo 的"])
        self.assertEqual([x["text"] for x in self.stored()["Bo"]], ["给老 Bo 的"], "取走新 Bo 的留言不动老 Bo 的箱")

    def test_a_box_stored_by_name_yields_only_what_was_written_while_it_had_that_name(self):
        """老数据里按名字存的箱（改过名的成员）：只有写成时间不早于它建档的才是它的；比它建得早的是以前叫这个名字的成员的，留在原处，
        并在运行记录里说清。"""
        self.assertIs(self.M.rename(self.me, "Max", "Lin")[0], True)
        self.M.mail_add(self.me, "Lin", "小王", "按键存的", idem="m0")
        born = TB.member(self.t, "Lin")["created"]
        d = self.stored(); d["Lin"] = [{"n": 1, "ts": born - 100, "who": "老版本", "text": "比它建得早的", "idem": "", "read": 0},
                                       {"n": 2, "ts": born + 100, "who": "老版本", "text": "它叫这个名字时写的", "idem": "", "read": 0}]
        with open(self.M._mail_p(self.me), "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
        self.assertEqual(sorted(x["text"] for x in self.M.mail_unread(self.me, "Lin")), sorted(["按键存的", "它叫这个名字时写的"]))
        self.assertEqual(sorted(x["text"] for x in self.M.mail_take(self.me, "Lin")), sorted(["按键存的", "它叫这个名字时写的"]))
        with open(self.M._mail_p(self.me), encoding="utf-8") as f: d = json.load(f)
        self.assertEqual(([x["text"] for x in d["Lin"]], sorted(x["text"] for x in d["Max"])), (["比它建得早的"], sorted(["按键存的", "它叫这个名字时写的"])))
        self.assertTrue([x for x in self.e.decisions() if "比它建得早" in str(x)], "运行记录里说清了有一条留在原处")


# ---------- 写盘前核对：存进成员引用字段的必须是键。静态棘轮只认写法，换写法就看不见的，由这一层兜底 ----------
class RefsCheckedAtWrite(AN.WithMax):
    """Max 改名成 Lin（键还是 Max）。把“Lin”这个名字用复审列过的写法塞进要存盘的内容，经真的保存函数落盘：都要被拒，说清字段和值，盘上的文件不变。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Kid", title="文案")
        self.rename("Max", "Lin")
        self.P, self.S = self.t._mod("perms"), self.t._mod("scheduler")
        r = self.turn(["trigger", "--do", "add", "--member", "Kid", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        self.sc = [x for x in self.S.all_() if x.get("member") == "Kid"][0]

    def shown(self):
        m = self.M.by_name(self.me, "Lin")
        return self.M.display(m)

    def refused(self, what, save, stored, field):
        """save 经真的保存函数写盘；stored 是那个文件。要被拒（ValueError，说清字段、值、该怎么写），盘上的文件一字不变。"""
        before = pathlib.Path(stored).read_bytes() if stored and pathlib.Path(stored).exists() else None
        with self.assertRaises(ValueError) as cm: save()
        msg = str(cm.exception)
        self.assertIn(field, msg, msg); self.assertIn("Lin", msg, msg); self.assertIn("=Max", msg, "说清该怎么写（按内部标识 =Max）")
        if stored: self.assertEqual(pathlib.Path(stored).read_bytes() if before is not None else pathlib.Path(stored).exists(), before if before is not None else False, f"{what}：拒写了，盘上没变（原来没有这个文件的，也没建出来）")

    def sched(self, poison):
        sc = dict(self.S.all_() and [x for x in self.S.all_() if x.get("ref") == self.sc["ref"]][0])
        poison(sc)
        return lambda: self.S.save(sc)

    def test_dictionary_spellings_the_static_ratchet_cannot_see_are_refused_at_write(self):
        """dict([...])、位置参数的 update、setdefault、__setitem__、循环赋值、+=：静态棘轮一种都认不出，写盘前核对都拒。"""
        f = self.S._p(self.sc["id"])
        self.refused("dict([...])", self.sched(lambda sc: sc.update(dict([("to", "Lin")]))), f, "to")
        self.refused("位置参数的 update", self.sched(lambda sc: sc.update([("member", "Lin")])), f, "member")
        self.refused("setdefault", self.sched(lambda sc: sc.setdefault("to_member", "Lin")), f, "to_member")
        self.refused("循环赋值", self.sched(lambda sc: [sc.__setitem__(k, v) for k, v in [("to", "成员 Lin"), ("parent", "Lin")]]), f, "to")
        self.refused("循环赋值（第二个字段）", self.sched(lambda sc: [sc.__setitem__(k, v) for k, v in [("parent", "Lin")]]), f, "parent")
        def plus(sc): sc["to"] = "成员 "; sc["to"] += "Lin"
        self.refused("+=", self.sched(plus), f, "to")

    def test_values_laundered_through_or_ternary_container_tuple_are_refused_at_write(self):
        """名字经 or、三元、容器、元组解包洗过一道再存：值到了盘前还是名字，照样拒。"""
        f = self.S._p(self.sc["id"])
        self.refused("or 洗过", self.sched(lambda sc: sc.update(to=self.shown() or "")), f, "to")
        self.refused("三元洗过", self.sched(lambda sc: sc.update(dict([("to", self.shown() if True else "")]))), f, "to")
        def box(sc):
            hold = [self.shown()]
            sc["scope_member"] = hold[0]
        self.refused("容器洗过", self.sched(box), f, "scope_member")
        def tup(sc):
            n, other = self.shown(), ""
            sc["to"] = n
        self.refused("元组解包洗过", self.sched(tup), f, "to")

    def test_every_store_that_holds_member_references_checks_before_writing(self):
        """成员表、项目表、权限规则、任务记录：各经它自己的保存函数写进一个名字，都被拒；写键、写 =键 照存。"""
        mem = self.M._p(self.me)
        def member_table():
            d = self.M.load(self.me); rec = d["members"]["Kid"]; rec["perms"] = dict(rec.get("perms") or {}, **dict([("to", "Lin")])); self.M.save(self.me, d)
        self.refused("成员表", member_table, mem, "to")
        proj = self.M._pp(self.me)
        def projects():
            d = self.M.pload(self.me); d["proj"].__setitem__("lead", "Lin"); self.M.psave(self.me, d)
        self.refused("项目表（lead 是成员键）", projects, proj, "lead")
        pf = self.P._sp(self.me)
        pid = self.P.ask(self.me, "读私密", "Lin 要读 1 个路径", ["路径：/私密/资料"], {"type": "grant", "ref": "g1"}, subject="Max", key="/私密/资料", by="proj#1")[1]   # 先立一条真规则：权限文件有了，主体存的是键
        self.assertIn("总是允许", self.P.decide(self.me, pid, "always", "主人", {"grant": lambda tk, x, yes, by: "ok"})[0])
        self.assertIn("Max", self.P.load(self.me)["rules"])
        def perms():
            d = self.P.load(self.me); d["rules"] = dict(d["rules"]); d["rules"].update([("Lin", [{"kind": "读私密", "key": "/x"}])]); self.P.save(self.me, d)
        self.refused("权限规则（主体是字典的键）", perms, pf, "规则的主体")
        t = self.e.task(member="Kid", thing="成员-Kid", status="running", title="Kid 的活")
        self.refused("任务记录", lambda: self.t.update(t["id"], requester=dict(t["requester"], member="Lin")), None, "member")
        self.assertNotIn("Lin", json.dumps(self.t.load(t["id"]).get("requester") or {}, ensure_ascii=False), "拒写的不落盘")
        self.assertEqual(self.M.get(self.me, "Kid").get("parent"), "Max", "拒写的不落盘")
        # 写键、写 =键 照存
        d = self.M.pload(self.me); d["proj"]["lead"] = "=Max"; self.M.psave(self.me, d)
        with open(proj, encoding="utf-8") as f: self.assertEqual(json.load(f)["proj"]["lead"], "=Max")
        d = self.M.pload(self.me); d["proj"]["lead"] = "Max"; self.M.psave(self.me, d)
        sc = dict([x for x in self.S.all_() if x.get("ref") == self.sc["ref"]][0], to="成员 Max"); self.S.save(sc)
        self.assertEqual([x for x in self.S.all_() if x.get("ref") == self.sc["ref"]][0]["to"], "成员 Max")

    def test_text_that_is_not_json_is_refused_at_the_write_point(self):
        """往 state 的 json、jsonl 里写的不是 JSON（核不了里面有没有名字）：不照写，话说清哪个文件、哪儿坏了，盘上不变，原来没有的也不建出来；写得对的照存。"""
        F = self.t._mod("fsio")
        f = self.S._p(self.sc["id"]); before = pathlib.Path(f).read_bytes(); d = pathlib.Path(f).parent
        for what, save, path in (("整份重写", lambda: F.write(f, "成员 Lin"), pathlib.Path(f)), ("逐级确认的原子写", lambda: self.t._mod("wfpath").write_atomic(f, "{ 坏了"), pathlib.Path(f)),
                                 ("独占新建", lambda: F.create(d / "新.json", "文本"), d / "新.json"), ("追加一行", lambda: F.append(d / "新.jsonl", "不是 JSON"), d / "新.jsonl")):
            with self.subTest(what):
                with self.assertRaises(ValueError) as cm: save()
                self.assertIn("不是 JSON", str(cm.exception)); self.assertIn(path.name, str(cm.exception), "说清是哪个文件")
                if path == pathlib.Path(f): self.assertEqual(pathlib.Path(f).read_bytes(), before, "拒写了，盘上没变")
                else: self.assertFalse(path.exists(), "原来没有这个文件的，也没建出来")
        F.append(d / "新.jsonl", json.dumps({"to": "Kid"}) + "\n")
        self.assertEqual((d / "新.jsonl").read_text(encoding="utf-8"), json.dumps({"to": "Kid"}) + "\n", "写得对的照存")

    def test_the_places_the_sixth_review_found(self):
        """复审第六轮找到的漏点（上一版一个个保存函数去接时漏的）：都在落盘口被拒，盘上不变。"""
        st = pathlib.Path(self.t.ROOT) / "state"
        recs = self.t.dl.load(self.me)
        rec = {"id": 990001, "ts": time.time(), "from": {"type": "task", "task": 1, "ref": "proj#1", "hop": 0, "key": "p2p:x"}, "to": {"to": "成员", "name": "Lin"},
               "kind": "留言", "text": "R6-NESTED-TO", "full": "R6-NESTED-TO", "hop": 1, "need": False, "status": "new"}
        self.refused("投递记录里投递目标的里面", lambda: self.t.dl.save(self.me, recs + [rec]), st / "deliveries" / "records.json", "投递目标里的成员")
        wh = self.t._mod("webhook")
        self.refused("外部事件来源挂在成员上", lambda: wh.add(self.t.ROOT, "proj", "github", 0, "", "R6 webhook", "复审", member="Lin", session="接着"), st / "watches.json", "member")
        acts = self.t._mod("actions")
        self.refused("动作记录追加的一行", lambda: acts.execute(self.me, {"script": "true"}, {}, name="r6probe", by="复审", subject="Lin"), st / "actions_log.jsonl", "subject")

    def test_mailbox_is_keyed_by_the_member_key(self):
        """留言箱以成员的键为键：拿名字来存，换成键再存（不拒）；老数据里按名字存的，按键读得到，下一次写回并到键下面。"""
        self.M.mail_add(self.me, "Lin", "小王", "给 Lin 的", idem="m1")
        with open(self.M._mail_p(self.me), encoding="utf-8") as f: d = json.load(f)
        self.assertEqual(list(d), ["Max"], "按名字来存，落在键 Max 下面")
        self.assertEqual([len(self.M.mail_unread(self.me, x)) for x in ("Max", "Lin")], [1, 1])
        d["Lin"] = [{"n": 1, "ts": time.time(), "who": "老版本", "text": "按名字存的老数据", "idem": "", "read": 0}]   # 模拟老数据
        with open(self.M._mail_p(self.me), "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
        self.assertEqual(sorted(x["text"] for x in self.M.mail_unread(self.me, "Max")), sorted(["给 Lin 的", "按名字存的老数据"]), "按键读得到按名字存的老数据")
        self.assertEqual(len(self.M.mail_take(self.me, "Max")), 2)
        with open(self.M._mail_p(self.me), encoding="utf-8") as f: d = json.load(f)
        self.assertEqual(list(d), ["Max"], "写回以后只在键下面")

    def test_the_decision_log_goes_through_the_same_write_point(self):
        """抽查记录（state/decide/*.jsonl）原来自己 open 追加，绕开了落盘口：现在经 fsio.append，成员引用同样核。"""
        st = pathlib.Path(self.t.ROOT) / "state" / "decide" / "probe.jsonl"
        self.refused("抽查记录追加的一行", lambda: self.t._mod("decide").record("probe", answer="yes", member="Lin"), st, "member")
        self.t._mod("decide").record("probe", answer="yes", member="Max")
        with open(st, encoding="utf-8") as f: rows = [json.loads(x) for x in f if x.strip()]
        self.assertEqual([r["member"] for r in rows], ["Max"])

    def test_a_reference_that_was_already_on_disk_is_not_judged_again(self):
        """老数据里悬空的写法（原来那个成员的档案没了、键空着，后来又有人叫这个名字）：同一个位置上原来就有的值不重新判，
        这个文件照样存得进去；只有这次新写进去的才拦。"""
        self.added("Bo", title="文案")
        r = self.turn(["member", "--do", "set", "--name", "Kid", "--to", "Bo", "--why", "给 Bo 看"])[0]
        self.assertIs(r["ok"], True, r)
        with self.M.editing(self.me) as (ms, d): ms.pop("Bo")   # Bo 的档案被清掉了：Kid 的 perms.to 成了悬空的 "Bo"
        self.added("Bo", title="新来的")   # 新的 Bo 叫这个名字，键是 Bo
        self.assertEqual(self.M.load(self.me)["members"]["Kid"]["perms"]["to"], "Bo")
        self.assertIs(self.turn(["member", "--do", "set", "--name", "Kid", "--title", "改一下"])[0]["ok"], True, "成员表照样存得进去")
        r = self.turn(["member", "--do", "set", "--name", "Kid", "--to", "Bo", "--why", "给新的 Bo"])[0]
        self.assertIs(r["ok"], True, r)
        self.assertEqual(self.M.load(self.me)["members"]["Kid"]["perms"]["to"], "Bo", "新写的是新 Bo 的键")


# ---------- 约定 8：退回上一个版本 ----------
class RollbackReads(AlwaysRule, AN.WithMax):
    """升级到这个版本、改过名、建过成员、派过活、挂过触发器、批过权限之后退回成员键进来之前的版本：老版本的代码读同一份状态，
    每个成员、任务、触发器、权限都在，还指着原来那个成员。老版本用 git worktree 检出 release_before('5.1.0')，用它的 scaffold 生成实例，再把这里的配置和状态拷过去。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Kid", title="文案")
        self.rename("Max", "Lin")

    def auto(self):
        return WithMembers.auto(self)

    def old_version(self):
        repo = TB.ROOT
        ref = TB.release_before('5.1.0', repo)
        wt = tempfile.mkdtemp(prefix="yb-old-")
        self.addCleanup(lambda: subprocess.run(["git", "worktree", "remove", "--force", wt], cwd=repo, capture_output=True))
        r = subprocess.run(["git", "worktree", "add", "--detach", wt, ref], cwd=repo, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        old = pathlib.Path(wt) / "old-instance"
        old.mkdir()
        shutil.copy(self.e.inst / "config.json", old / "config.json")   # 跟夹具同一个顺序：先写配置，再让（旧版的）脚手架往里放代码
        r = subprocess.run([sys.executable, str(pathlib.Path(wt) / "scripts" / "scaffold.py"), str(old), "--no-npm"], capture_output=True, text=True, env=self.e.env)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertNotIn("def resolve(", (old / "members.py").read_text(encoding="utf-8"), "检出的是旧代码")
        shutil.copytree(self.e.inst / "state", old / "state", dirs_exist_ok=True, symlinks=True, ignore=shutil.ignore_patterns("*.sock", "*.lock"))
        spec = importlib.util.spec_from_file_location("yb_old_tasks_" + uuid.uuid4().hex[:8], old / "tasks.py")
        ot = importlib.util.module_from_spec(spec); spec.loader.exec_module(ot)
        return ot, ot._me(), ref

    def test_previous_version_reads_what_this_version_wrote(self):
        t = self.direct("Lin")      # 任务挂在 Max 这个键上
        self.added("Ann", title="文案")
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Kid", "--why", "不用了"])[0]["ok"], True)
        self.assertIs(self.add("Kid", intro="新来的")["ok"], True)   # 同名的前辈退场了还占着键：新 Kid 的键是 Kid-2
        name, _ = self.auto()        # 没给名字：名字表里取的
        out = self.e.base / "rollback-shared"; out.mkdir(exist_ok=True)
        r = self.turn(["member", "--do", "set", "--name", "Lin", "--read", str(out), "--why", "要看共享资料"])[0]
        self.assertIs(r["ok"], True, r)
        m = re.search(r"权限请求 (p\d+)", self.text_of(r)); self.assertTrue(m, r)
        self.assertRegex(self.tell("/allow " + m.group(1)), "允许")
        self.always_rule()
        key = AN.uniq("k")
        r = self.turn(["trigger", "--do", "add", "--member", "Lin", "--when", "每 30 分钟", "--session", "新开", "--name", "n-" + key, "--key", key], stdin="看一眼数据")[0]
        self.assertIs(r["ok"], True, r); ref = r.get("ref")
        mine = dict(self.M.load(self.me)["members"])
        ot, ome, where = self.old_version()
        self.assertNotIn("resolve", vars(ot.members), f"{where} 是旧代码：没有名字入口")

        # 每个成员旧代码都认得：键、状态、建档时间都对得上
        for k, m in mine.items():
            o = ot.members.get(ome, k)
            self.assertIsNotNone(o, f"旧代码不认识成员 {k}")
            self.assertEqual((o["name"], o["status"], o.get("created")), (k, m["status"], m.get("created")), k)
        self.assertEqual(sorted(x["name"] for x in ot.members.live(ome)), sorted(k for k, m in mine.items() if m["status"] == "active"))
        # 任务还指着原来的成员
        for x in self.t.all_tasks():
            ox = ot.load(x["id"])
            self.assertEqual(ox.get("member"), x.get("member"))
            if x.get("member"):
                om = ot.members.of_task(ome, ox)
                self.assertEqual((om["name"], om["created"]), (mine[x["member"]]["name"], mine[x["member"]]["created"]))
        self.assertEqual(ot.members.of_task(ome, ot.load(t["id"]))["name"], "Max")
        # 触发器还挂在原来的成员身上
        sc = [x for x in ot._mod("scheduler").all_() if x["ref"] == ref]
        self.assertEqual(len(sc), 1); self.assertEqual(sc[0].get("member"), "Max")
        self.assertEqual(ot.members.get(ome, sc[0]["member"])["created"], mine["Max"]["created"])
        # 已批的权限：成员的项目外权限、总是允许的规则都还在，主体还是原来那个成员
        self.assertIn(str(out), ot.members.get(ome, "Max")["approved"]["read"])
        rules = ot._mod("perms").load(ome)["rules"]
        self.assertIn("Max", rules, rules)
        for s in rules:
            if s != "主控": self.assertEqual(ot.members.get(ome, s)["created"], mine[s]["created"])
        # 项目的主负责人、成员的上级、名单和详情：旧代码照旧算得出来、画得出来（改过的名字在旧版里显示回原来的名字，约定允许）
        self.assertEqual(ot.members.lead_of(ome, "proj")["name"], "Max")
        self.assertEqual(ot.members.parent_of(ome, ot.members.get(ome, "Kid-2")), "Max")
        self.assertIsNone(ot.members.get(ome, "Lin"))
        listing = ot.members.listing(ome)
        for k in ("Max", "Kid-2", "Ann", name):
            self.assertIn(k, listing)
        self.assertTrue(ot.members.show(ome, ot.members.get(ome, "Max")).startswith("Max"))
        self.assertIn("名字：Max", ot.members.profile(ome, "Max"))

    def test_rolled_back_run_cannot_reach_a_new_same_named_member(self):
        """本版把 Max 改名 Lin 以后建的一次定时运行（范围文件里给机器读的“发给”存的是键）→ 退回上一个版本 → 旧版照名单新建一个 Lin：
        这次运行投“成员 Lin”不能落到新的 Lin 手里（旧版按范围文件拒了）；照范围文件写的（成员 Max）和“上级”照旧送到原来那个人。"""
        r = self.turn(["trigger", "--do", "add", "--member", "Kid", "--to", "成员 Lin", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]
        self.assertIs(r["ok"], True, r)
        sc = [x for x in self.t._mod("scheduler").all_() if x.get("member") == "Kid"][0]
        run = self.t._mod("scheduler").fire(self.me, sc); self.t.update(run["id"], status="running")
        with open(run["scope"], encoding="utf-8") as f: stored = json.load(f)["to"]
        self.assertEqual(stored, "成员 Max", "范围文件里给机器读的存键，不存名字")
        self.assertIn("结果投递给：成员 Lin", run["brief"], "给人读的那句写名字")
        ot, ome, where = self.old_version()
        ctx = {"by": "测试", "project": "", "write": True, "notify": lambda s: None, "creator": {"owner": True, "private": True, "name": "小王", "origin": {}}}
        ok, msg = ot.members.command(ome, "member", {"do": "add", "name": "Lin", "repo": self.repo, "intro": "写稿的", "objective": "写好", "parent": "Max"}, ctx)
        self.assertIs(ok, True, f"旧版新建同名成员没办成：{msg}")
        self.assertEqual(ot.members.get(ome, "Lin")["status"], "active")
        old_send = lambda to, mark: ot.task_op(ot.load(run["id"]), "send", {"to": to, "kind": "留言", "text": mark})   # 旧版的 task_op（tasks_team 拆出去的，绑在 tasks 上）
        with self.assertRaises(ValueError) as cm: old_send("成员 Lin", "RB-同名")
        self.assertIn("只能投给 成员 Max", str(cm.exception), "旧版按范围文件里存下来的键拒了，没有按名字去找新的 Lin")
        with self.assertRaises(ValueError): old_send("Lin", "RB-同名")
        self.assertEqual([x for x in ot.all_tasks() if x.get("member") == "Lin"], [], "新的 Lin 手里没有任务：什么都没落到它那儿")
        for to in ("成员 Max", "上级"):
            with self.subTest(to):
                self.assertIn("已送到 Max", old_send(to, "RB-" + to))
        got = sorted({x.get("member") for x in ot.all_tasks() if any((i.get("text") or "").startswith("RB-") for i in ot.inbox_items(x["id"]))})
        self.assertEqual(got, ["Max"], "都送到原来那个人（它在旧版里叫 Max）")


class I18nFallback(unittest.TestCase):
    """members._i18n_mod 的可靠回退：发布目录的 i18n.py stat 不到（目录被清/换走的窗口）或读到一半（共享代码目录换版本中途）时，
    回退到上次加载好的那一份，落盘核对不崩；一次都没加载过时照原样抛。"""

    def load_members(self, d):
        from bases import repo_files
        for p in repo_files('app/*.py'):
            if p.parent == ROOT / 'app': shutil.copy(p, os.path.join(d, p.name))   # members 按目录现取兄弟模块，整套抄过来
        shutil.copytree(ROOT / 'app' / 'texts', os.path.join(d, 'texts'))
        spec = importlib.util.spec_from_file_location('yb_mem_fb_' + uuid.uuid4().hex[:8], os.path.join(d, 'members.py'))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def test_missing_file_falls_back_to_loaded_module(self):
        with tempfile.TemporaryDirectory() as d:
            m = self.load_members(d)
            p = os.path.join(d, 'i18n.py')
            text = m._i18n_tr(object(), 'member.where_state', file='state/x.json')
            self.assertTrue(text)
            os.unlink(p)   # 发布目录被清的窗口：stat 不到，用上次加载好的那一份
            with self.assertLogs('bridge', level='WARNING'):
                self.assertEqual(text, m._i18n_tr(object(), 'member.where_state', file='state/x.json'))

    def test_halfwritten_file_falls_back_to_loaded_module(self):
        with tempfile.TemporaryDirectory() as d:
            m = self.load_members(d)
            p = os.path.join(d, 'i18n.py')
            text = m._i18n_tr(object(), 'member.where_state', file='state/x.json')
            with open(p, 'w', encoding='utf-8') as f: f.write('def broken(:')   # 换版本换到一半：语法都还不全
            with self.assertLogs('bridge', level='WARNING'):
                self.assertEqual(text, m._i18n_tr(object(), 'member.where_state', file='state/x.json'))

    def test_empty_file_falls_back_without_replacing_cache(self):
        """原地覆盖的第一步把 i18n.py 截成 0 字节：这也是读到一半，不能当成加载成功顶掉上次那份；文件恢复后照常重载。"""
        with tempfile.TemporaryDirectory() as d:
            m = self.load_members(d)
            p = os.path.join(d, 'i18n.py')
            original = pathlib.Path(p).read_text(encoding='utf-8')
            text = m._i18n_tr(object(), 'member.where_state', file='state/x.json')
            good = m._I18N[1]
            open(p, 'w').close()
            with self.assertLogs('bridge', level='WARNING') as logs:
                self.assertEqual(text, m._i18n_tr(object(), 'member.where_state', file='state/x.json'))
            self.assertIn('using last loaded copy', '\n'.join(logs.output), '回退要留日志，不能无痕迹地用旧文案')
            self.assertIs(good, m._I18N[1], '残缺文件不能顶掉缓存里好的那份')
            with open(p, 'w', encoding='utf-8') as f: f.write(original + '\n# restored\n')
            self.assertEqual(text, m._i18n_tr(object(), 'member.where_state', file='state/x.json'))
            self.assertIsNot(good, m._I18N[1], '文件恢复、stat 键变了以后重新加载，不停在旧版本')

    def test_statement_boundary_truncation_falls_back_to_loaded_module(self):
        """截在顶层语句边界（截掉的残文件仍是合法 Python，只是还没有 tr/language）：同样按加载失败回退，不顶掉缓存。"""
        with tempfile.TemporaryDirectory() as d:
            m = self.load_members(d)
            p = os.path.join(d, 'i18n.py')
            original = pathlib.Path(p).read_text(encoding='utf-8')
            text = m._i18n_tr(object(), 'member.where_state', file='state/x.json')
            good = m._I18N[1]
            with open(p, 'w', encoding='utf-8') as f: f.write(original[:original.index('\ndef tr(')])
            with self.assertLogs('bridge', level='WARNING'):
                self.assertEqual(text, m._i18n_tr(object(), 'member.where_state', file='state/x.json'))
            self.assertIs(good, m._I18N[1], '合法但残缺的模块不能顶掉缓存里好的那份')

    def test_never_loaded_still_raises(self):
        with tempfile.TemporaryDirectory() as d:
            m = self.load_members(d)
            os.unlink(os.path.join(d, 'i18n.py'))
            m._I18N[:] = []   # 一次都还没加载过：没有可回退的，照原样抛
            with self.assertRaises(OSError): m._i18n_tr(object(), 'member.where_state', file='state/x.json')


if __name__ == "__main__":
    unittest.main()
