#!/usr/bin/env python3
"""把 app/ 里给人看的中文字面量机器包成 T(...)：中文留在原地当键，英文走 texts/en.json 对照表。

Input:  app/**/*.py（i18n.py 自己除外）
Output: 原地改写；stdout 三张清单（包了多少处、内部词、拿不准）；--check 验证改写后的文件和原样的对照
Pos:    scripts/ci/ 下的离线工具，只用标准库；可反复跑，结果一样（幂等）

分类规矩（保守：拿不准就不动、进清单）：
- 不动：文档字符串、注释（不在 AST）、i18n.py、*_ALIASES 表里的；
  比较/in、match/startswith/endswith/find/index/split/replace/count（含 r 开头变体）的接收者或直接参数、
  正则、字典键、下标、集合字面量、默认参数里的；
  同一文字在全仓任何一处以上面身份出现过的，别处出现也不动（全局内部词）；日志调用（log.info 等）里的单列不动。
- 包：其余普通串和 f 串。f 串改成 T("…{0}…", 表达式…)；带 !r/:格式 的先写成小 f 串渲染再传；隐式拼接由 AST 合成一句。
- 已经在 T(...) 里的跳过；一遍跑完再扫，包到不动点为止（f 串参数里的串下一遍才够得着）。
"""
import ast, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_i18n_static import _docstring_constants, _alias_table_constants, CJK  # noqa: E402

INTERNAL_METHODS = {"match", "startswith", "endswith", "find", "index", "split", "replace", "count",
                    "rfind", "rindex", "rsplit", "fullmatch", "search"}
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "critical", "exception", "log"}

# 贴进每个模块的助手：去空行不超过 6 行（ACCESSOR_LINES 卡着）。只找 tr.py（T 的唯一实现，40 行以内），
# 同一路径整进程只载一份：键放 sys.modules 且带目录（测试在一个进程里载多个实例）。tr.py 不在旁边（钩子沙箱只拷了单文件）
# 记成 False，退回中文原文不崩；载入失败不进 sys.modules，下次照实再报。
ACCESSOR = '''
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

'''
ACCESSOR_LINES = 6


def py_files():
    from bases import repo_files
    return sorted(p for p in repo_files("app") if p.suffix == ".py" and p.name not in ("i18n.py", "tr.py"))   # T 的实现自己不包


class Scan:
    """一个文件的分类结果：roles id(node) -> (role, why)；nodes id -> node。"""

    def __init__(self, path, src):
        self.path, self.src = path, src
        self.tree = ast.parse(src, str(path))
        self.skip = _docstring_constants(self.tree) | _alias_table_constants(self.tree)
        self.parents = {}
        for n in ast.walk(self.tree):
            for ch in ast.iter_child_nodes(n):
                self.parents[id(ch)] = n
        self.roles = {}
        self.scan()

    def is_zh_const(self, node):
        return isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in self.skip and CJK.search(node.value)

    def zh_nodes(self):
        """要处理的中文串节点。f 串片段也列出来（piece 属性 True）：不单独包（由 JoinedStr 整体包），
        但内部词登记要看它们（登记按字面值）。"""
        out = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.JoinedStr):
                if any(isinstance(x, ast.Constant) and isinstance(x.value, str) and CJK.search(x.value) for x in node.values):
                    if id(node) not in self.skip:
                        node._piece = False
                        out.append(node)
            elif self.is_zh_const(node):
                p = self.parents.get(id(node))
                if isinstance(p, ast.JoinedStr):
                    node._piece = True   # 片段：改写时不单独动，登记时用整串的身份
                    out.append(node)
                    continue
                node._piece = False
                out.append(node)
        return out

    def contains(self, tree, node):
        return tree is not None and any(x is node for x in ast.walk(tree))

    def scan(self):
        for node in self.zh_nodes():
            if getattr(node, "_piece", False):
                p = self.parents.get(id(node))
                self.roles[id(node)] = self.role(p) if p is not None else ("unsure", "片段找不到父串")
            else:
                self.roles[id(node)] = self.role(node)

    def role(self, node):
        """往上走父链定身份。透明节点继续往上；决定身份的节点当场定。"""
        cur = node
        for _ in range(30):
            p = self.parents.get(id(cur))
            if p is None: return ("unsure", "模块顶层或父链断了")
            if isinstance(p, ast.Call):
                fn = p.func
                if isinstance(fn, ast.Name) and fn.id in ("T", "_T") and self.contains(fn, node) is False and cur is not fn:
                    # 在 T(...) 的参数里：第一个参数是已经包过的
                    if p.args and self.contains(p.args[0], node): return ("already", "")
                    return ("wrap", "")
                if isinstance(fn, ast.Name) and fn.id in ("tr",) and p.args and self.contains(p.args[0], node):
                    return ("already", "tr 键")
                if isinstance(fn, ast.Attribute):
                    if fn.attr in LOG_METHODS:
                        owner = fn.value
                        nm = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
                        if "log" in nm.lower(): return ("log", "日志")
                        if isinstance(owner, ast.Attribute) and "log" in (owner.attr or "").lower(): return ("log", "日志")
                        if nm in ("logging",): return ("log", "日志")
                        # self.log.xxx / br.log.xxx 形态
                        seg = ast.get_source_segment(self.src, owner) or ""
                        if "log" in seg.lower(): return ("log", "日志")
                    if fn.attr in INTERNAL_METHODS:
                        return ("internal", "字符串方法 " + fn.attr)
                    if fn.attr in ("compile", "fullmatch", "match", "search", "findall", "finditer", "sub", "subn", "split", "escape"):
                        owner = fn.value
                        seg = ast.get_source_segment(self.src, owner) or ""
                        if seg == "re" or seg.endswith(".re") or isinstance(owner, ast.Name) and owner.id == "re":
                            return ("internal", "正则")
                        if fn.attr in ("search", "match", "fullmatch", "sub", "subn", "findall", "split"):
                            return ("internal", "正则对象方法")
                # 通用调用的参数是决策点：包。不再往上穿透——call/下标外面的比较、集合管不着串本身（f("中") == x 不算内部词）
                return ("wrap", "")
            if isinstance(p, ast.Compare): return ("internal", "比较")
            if isinstance(p, ast.Set): return ("internal", "集合字面量")
            if isinstance(p, ast.Dict):
                for k in p.keys:
                    if self.contains(k, node): return ("internal", "字典键")
                cur = p; continue
            if isinstance(p, ast.Subscript):
                if self.contains(p.slice, node): return ("internal", "下标")
                return ("wrap", "")   # 下标外面的比较管不着串本身
            if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in list(p.args.defaults) + [x for x in p.args.kw_defaults if x]:
                    if self.contains(d, node): return ("internal", "默认参数")
                cur = p; continue
            if isinstance(p, ast.Lambda):
                for d in list(p.args.defaults) + [x for x in p.args.kw_defaults if x]:
                    if self.contains(d, node): return ("internal", "默认参数")
                cur = p; continue
            if isinstance(p, ast.JoinedStr) and isinstance(node, ast.JoinedStr) is False:
                cur = p; continue
            if isinstance(p, ast.Attribute):
                return ("wrap", "")   # 属性外面的身份管不着串本身
            if isinstance(p, (ast.BoolOp, ast.IfExp, ast.List, ast.Tuple, ast.Starred, ast.keyword,
                              ast.Return, ast.Expr, ast.Yield, ast.Await, ast.Attribute, ast.Assert,
                              ast.ListComp, ast.GeneratorExp, ast.DictComp, ast.SetComp, ast.comprehension,
                              ast.Assign, ast.AnnAssign, ast.AugAssign, ast.FormattedValue, ast.JoinedStr,
                              ast.If, ast.While, ast.For, ast.With, ast.Raise, ast.Try, ast.ExceptHandler,
                              ast.UnaryOp, ast.NamedExpr, ast.Slice, ast.Delete, ast.ImportFrom, ast.ClassDef,
                              ast.Assert, ast.IfExp, ast.Attribute, ast.Subscript)):
                cur = p; continue
            if isinstance(p, (ast.BoolOp, ast.IfExp, ast.List, ast.Tuple, ast.Starred, ast.keyword,
                              ast.Return, ast.Expr, ast.Yield, ast.Await, ast.Attribute, ast.Assert,
                              ast.ListComp, ast.GeneratorExp, ast.DictComp, ast.SetComp, ast.comprehension,
                              ast.Assign, ast.AnnAssign, ast.AugAssign, ast.FormattedValue, ast.JoinedStr,
                              ast.If, ast.While, ast.For, ast.With, ast.Raise, ast.Try, ast.ExceptHandler,
                              ast.UnaryOp, ast.NamedExpr, ast.Slice, ast.Delete, ast.ImportFrom, ast.ClassDef)):
                cur = p; continue
            if isinstance(p, ast.BinOp):
                if isinstance(p.op, (ast.Add, ast.Mod)):
                    cur = p; continue
                return ("unsure", "非拼接运算里的串")
            if isinstance(p, ast.Module): return ("wrap", "模块级常量")
            cur = p
        return ("unsure", "父链超过 30 层")


def scan_repo():
    """全仓扫一遍：每个文件的 Scan + 全局内部词集合。"""
    scans = {}
    for path in py_files():
        src = open(path, encoding="utf-8").read()
        scans[path] = Scan(path, src)
    internal_words = {}
    for path, sc in scans.items():
        for node in sc.zh_nodes():
            role, why = sc.roles[id(node)]
            if role == "internal" and isinstance(node, ast.Constant):
                internal_words.setdefault(node.value, why)
    return scans, internal_words


# ---------- 改写 ----------


def escape_braces(text):
    return text.replace("{", "{{").replace("}", "}}")


def fmt_spec_src(spec, src, args):
    """JoinedStr 格式的 format_spec 还原成小 f 串的身子（不含引号）。嵌套的格式化值直接拼进 args 不行——
    spec 里的替换域属于小 f 串自己，照原样重建嵌套表达式。"""
    parts = []
    for v in spec.values:
        if isinstance(v, ast.Constant): parts.append(v.value)
        elif isinstance(v, ast.FormattedValue):
            inner = formatted_expr_src(v, src, [])
            parts.append("{" + inner + "}")
    return "".join(parts)


def choose_quote(expr):
    for q in ('"', "'"):
        if q not in expr: return q
    return '"'


def formatted_expr_src(fv, src, args):
    """一个 FormattedValue 的表达式部分源码（不带外层大括号）。带 !r/:格式 的整段重建。"""
    base = ast.get_source_segment(src, fv.value)
    conv = "" if fv.conversion == -1 else "!" + chr(fv.conversion)
    spec = ""
    if fv.format_spec is not None:
        spec = ":" + fmt_spec_src(fv.format_spec, src, args)
    return base + conv + spec


def rewrite_joinedstr(node, src):
    """f 串 -> (模板, [参数表达式])。带转换/格式的参数先写成小 f 串预渲染。"""
    parts, args = [], []
    for v in node.values:
        if isinstance(v, ast.Constant):
            parts.append(escape_braces(v.value))
        elif isinstance(v, ast.FormattedValue):
            idx = len(args)
            parts.append("{" + str(idx) + "}")
            base = ast.get_source_segment(src, v.value)
            has_conv = v.conversion != -1
            has_spec = v.format_spec is not None
            if has_conv or has_spec:
                conv = "" if not has_conv else "!" + chr(v.conversion)
                spec = ""
                if has_spec:
                    spec = ":" + fmt_spec_src(v.format_spec, src, args)
                inner = base + conv + spec
                q = choose_quote(inner)
                args.append("f" + q + "{" + inner + "}" + q)
            else:
                args.append(base)
    return "".join(parts), args


def node_span_lines(src_lines, node):
    """取节点覆盖的源码行段（按 lineno/col_offset/end_lineno/end_col_offset）。"""
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def col_to_char(line, bytecol):
    """AST 的 col_offset 是该行 utf-8 字节下标，换成字符下标。"""
    n, b = 0, 0
    for ch in line:
        if b >= bytecol: break
        b += len(ch.encode("utf-8")); n += 1
    return n


def replace_span(lines, node, new_text):
    """用 new_text 替换 lines 里 node 的跨度，返回新行表。"""
    l1, l2 = node.lineno - 1, node.end_lineno - 1
    c1 = col_to_char(lines[l1].rstrip("\n"), node.col_offset)
    c2 = col_to_char(lines[l2].rstrip("\n"), node.end_col_offset)
    if l1 == l2:
        lines = lines[:]
        lines[l1] = lines[l1][:c1] + new_text + lines[l1][c2:]
        return lines
    head = lines[l1][:c1] + new_text
    tail = lines[l2][c2:]
    return lines[:l1] + [head + tail] + lines[l2 + 1:]


def pyrepr(text):
    """字符串内容的合法字面量：repr 在 py3 输出合法可解析字面量，非 ASCII 照源码 utf-8 原样。"""
    return repr(text)


def wrapper_name(src):
    """包装助手叫什么：模块里已经有模块级 T 赋值/定义的（tasks.py 的任务配置 T，验收夹具当公开 API 用），助手让位叫 _T。"""
    return "_T" if re.search(r"^T\s*=", src, re.M) and "def T(zh" not in src else "T"


def collect_edits(sc, internal_words):
    """一个文件要包的位置：[(node, 替换源码)]。跳过全局内部词、already、log、internal、unsure。"""
    edits = []
    wn = wrapper_name(sc.src)
    stats = {"wrap": 0, "internal": 0, "log": 0, "unsure": 0, "already": 0, "global_internal": 0}
    for node in sc.zh_nodes():
        if getattr(node, "_piece", False): continue   # f 串片段不单独包，由 JoinedStr 整体包
        role, why = sc.roles[id(node)]
        if role == "already": stats["already"] += 1; continue
        if role == "log": stats["log"] += 1; continue
        if role == "internal": stats["internal"] += 1; continue
        if role == "unsure": stats["unsure"] += 1; continue
        # 全局内部词：别处当内部词出现过的，这里也不动
        if isinstance(node, ast.Constant) and node.value in internal_words:
            stats["global_internal"] += 1; continue
        if isinstance(node, ast.JoinedStr):
            inner_consts = [x.value for x in node.values if isinstance(x, ast.Constant)]
            if all(x in internal_words for x in inner_consts if x) and any(inner_consts):
                stats["global_internal"] += 1; continue
        # 生成替换
        if isinstance(node, ast.Constant):
            template, args = node.value, []
        else:
            template, args = rewrite_joinedstr(node, sc.src)
        # 模板里没有中文又不在内部词表的（f 串参数含中文的情况）也要包吗？模板没中文整个 f 串不会被选中，走不到这里
        call = wn + "(" + pyrepr(template)
        for a in args:
            call += ", " + a
        call += ")"
        edits.append((node, call))
        stats["wrap"] += 1
    # 嵌套重叠：被别的编辑跨度整个盖住的（嵌套 f 串里的串、外层 f 串参数里的串）丢弃，计 unsure
    def span(n):
        return (n.lineno, n.col_offset, n.end_lineno, n.end_col_offset)
    def inside(a, b):
        return (span(b)[:2] <= span(a)[:2]) and (span(a)[2:] <= span(b)[2:]) and span(a) != span(b)
    kept = []
    for i, (node, call) in enumerate(edits):
        if any(inside(node, other) for j, (other, _) in enumerate(edits) if j != i):
            stats["wrap"] -= 1; stats["unsure"] += 1
            continue
        kept.append((node, call))
    return kept, stats


def has_accessor(src):
    return re.search(r"^def _?T\(zh, ?\*args\)", src, re.M) is not None


def inject_accessor(src):
    """把 T/_T 助手插进文件：模块 docstring 之后、其他代码之前。os/sys/importlib.util 没引进就在助手块里补。"""
    tree = ast.parse(src)
    lines = src.splitlines(keepends=True)
    insert_at = 0
    # shebang
    if lines and lines[0].startswith("#!"): insert_at = 1
    # 模块 docstring
    if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str):
        insert_at = max(insert_at, tree.body[0].end_lineno)
    # from __future__
    for node in tree.body[1 if insert_at else 0:]:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            insert_at = max(insert_at, node.end_lineno)
    need_os = "import os" not in src
    need_sys = "import sys" not in src
    need_il = "importlib.util" not in src
    head = ""
    if need_os or need_sys or need_il:
        mods = []
        if need_il: mods.append("importlib.util")
        if need_os: mods.append("os")
        if need_sys: mods.append("sys")
        head = "import " + ", ".join(mods) + "   # i18n 包装助手用\n"
    txt = "\n" + head + ACCESSOR.lstrip("\n")
    if wrapper_name(src) == "_T":
        txt = txt.replace("def T(zh, *args)", "def _T(zh, *args)")
    lines.insert(insert_at, txt)
    return "".join(lines)


def rewrite_file(path, internal_words, write=True):
    src = open(path, encoding="utf-8").read()
    sc = Scan(path, src)
    edits, stats = collect_edits(sc, internal_words)
    if not edits: return stats, []
    lines = src.splitlines(keepends=True)
    # 按位置从后往前替换
    ordered = sorted(edits, key=lambda e: (e[0].lineno, e[0].col_offset), reverse=True)
    applied = []
    for node, call in ordered:
        lines = replace_span(lines, node, call)
        applied.append((node.lineno, call[:80]))
    out = "".join(lines)
    if not has_accessor(out):
        out = inject_accessor(out)
    # 重新解析验证
    try:
        ast.parse(out, str(path))
    except SyntaxError as e:
        raise ValueError(f"{path} 改写后解析失败：{e}")
    if write:
        with open(path, "w", encoding="utf-8") as f: f.write(out)
    return stats, applied


def main():
    """跑到不动点：f 串先包成 T(模板, 参数)，参数表达式里的串这时候才是调用的直接参数，下一遍才够得着。
    每一遍都重扫（分类看的是当前源码）；一遍没再包新的就停。"""
    check = "--check" in sys.argv
    totals = {"wrap": 0, "internal": 0, "log": 0, "unsure": 0, "already": 0, "global_internal": 0}
    internal_list, unsure_list, log_list = {}, {}, {}
    wrapped_files, passes, done = set(), 0, False
    while not done:
        scans, internal_words = scan_repo()
        internal_list, unsure_list, log_list = {}, {}, {}
        fresh, stats = 0, {"wrap": 0, "internal": 0, "log": 0, "unsure": 0, "already": 0, "global_internal": 0}
        for path, sc in sorted(scans.items()):
            rel = os.path.relpath(path, ROOT)
            # 清单收集
            for node in sc.zh_nodes():
                role, why = sc.roles[id(node)]
                text = node.value if isinstance(node, ast.Constant) else "(f 串)"
                if role == "internal" and isinstance(node, ast.Constant): internal_list.setdefault(node.value, (why, rel))
                elif role == "unsure": unsure_list.setdefault(text, (why, rel))
                elif role == "log": log_list.setdefault(text, rel)
            if check: continue
            one, applied = rewrite_file(path, internal_words, write=True)
            fresh += len(applied)
            if applied: wrapped_files.add(rel)
            for k in stats: stats[k] += one[k]
        totals["wrap"] += stats["wrap"]
        passes += 1
        done = check or fresh == 0   # 这一遍没再包新的：不动点
    print(f"包 {totals['wrap']} 处（{len(wrapped_files)} 个文件，跑了 {passes} 遍）；内部词 {len(internal_list)} 种（末遍另拦下全局复现 {stats['global_internal']} 处）；"
          f"日志 {stats['log']} 处；拿不准 {stats['unsure']} 处；已在 T 里 {stats['already']} 处")
    os.makedirs(os.path.join(ROOT, "_tmp", "notes"), exist_ok=True)
    out = {
        "internal": sorted((t, w[0], w[1]) for t, w in internal_list.items()),
        "unsure": sorted((t, w[0], w[1]) for t, w in unsure_list.items()),
        "logs": sorted(log_list),
    }
    with open(os.path.join(ROOT, "_tmp", "notes", "i18n-wrap-scan.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("清单写在 _tmp/notes/i18n-wrap-scan.json")


if __name__ == "__main__":
    main()
