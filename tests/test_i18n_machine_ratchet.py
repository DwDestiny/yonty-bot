# tests/test_i18n_machine_ratchet.py — T()/_T() 的结果不许当机器值用（静态棘轮）
#
# 规矩：翻译过的文字不进入比较、in 判断、字典键、正则、存盘字段、命令行 choices。
# 本测试用 AST 扫 app/ 和 scripts/：
#   1. T()/_T() 调用直接出现在 Compare、in 判断、Subscript 键、re.* 模式、
#      startswith/endswith 参数、dict 键、choices= 参数里；
#   2. 先赋给变量/常量（X = T(...) 或元素含 T 调用的元组）再在上述位置用；
#   3. 模块级 T 常量经属性引用（tk.X / br.X / 模块.X）用在上述位置。
# 命中的每一处要么修掉（机器值固定中文或固定标识，显示时才译），
# 要么登记进 tests/i18n_machine_registry.json 写明为什么没问题。
# 登记只许减：登记了但扫不到的（死登记）测试红。
import ast
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY = os.path.join(ROOT, "tests", "i18n_machine_registry.json")

SCAN_DIRS = ("app", "scripts")
SKIP_FILES = set()   # 没有豁免的文件：逐处登记，不整文件豁免

T_NAMES = ("T", "_T")
RE_FUNCS = ("compile", "match", "search", "fullmatch", "findall", "finditer", "split", "sub")


def _is_t_call(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in T_NAMES


def _has_t(node):
    return any(_is_t_call(n) for n in ast.walk(node))


class _TaintScan(ast.NodeVisitor):
    """一个文件一趟：T 污染的赋值名按作用域收，机器位置上的污染使用逐处报。

    只认「值本身就是 T 调用」的直接赋值（x = T(...)），和元素全是 T 调用的
    元组/列表常量：拼接、格式化出来的文案变量不算（拼过的串本来就是给人看的，
    拿它去比已经走形，但那是拼写处的责任——登记时逐处判）。
    """

    def __init__(self, relpath):
        self.rel = relpath
        self.scopes = [{}]   # 作用域栈：名字 -> 定义行
        self.module_tainted = set()
        self.hits = []

    # ---- 作用域 ----
    def _push(self):
        self.scopes.append({})

    def _pop(self):
        self.scopes.pop()

    def visit_FunctionDef(self, node):
        for dec in node.decorator_list:
            self.visit(dec)
        for d in node.args.defaults + [x for x in node.args.kw_defaults if x]:
            self.visit(d)
        self._push()
        for stmt in node.body:
            self.visit(stmt)
        self._pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        for d in node.args.defaults + [x for x in node.args.kw_defaults if x]:
            self.visit(d)
        self._push()
        self.visit(node.body)
        self._pop()

    def visit_ClassDef(self, node):
        for dec in node.decorator_list:
            self.visit(dec)
        for b in node.bases:
            self.visit(b)
        self._push()
        for stmt in node.body:
            self.visit(stmt)
        self._pop()

    # ---- 污染收集 ----
    @staticmethod
    def _pure_t_value(value):
        """值本身就是 T 调用，或元素全是 T 调用的元组/列表。"""
        if _is_t_call(value):
            return True
        if isinstance(value, (ast.Tuple, ast.List)) and value.elts:
            return all(_is_t_call(e) for e in value.elts)
        return False

    def _collect_assign(self, targets, value):
        if not self._pure_t_value(value):
            return
        for t in targets:
            if isinstance(t, ast.Name):
                self.scopes[-1][t.id] = True
                if len(self.scopes) == 1:
                    self.module_tainted.add(t.id)

    def visit_Assign(self, node):
        self._collect_assign(node.targets, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self._collect_assign([node.target], node.value)
        self.generic_visit(node)

    # ---- 使用判定 ----
    def _tainted_use(self, node, shallow=False):
        """节点里用到了 T 调用或污染名？返回说明串或 None。
        shallow=True（比较的操作数）不进非 T 调用的内部：owner_post(T(...)) is None
        比的是调用结果不是译文；但 .get/.setdefault/.pop 的键参数单独按字典键报。"""
        def walk(n):
            if _is_t_call(n):
                return "T()"
            if isinstance(n, ast.Name) and any(n.id in sc for sc in reversed(self.scopes)):
                return n.id
            if isinstance(n, ast.Attribute) and n.attr in self.module_tainted:
                return "." + n.attr
            if shallow and isinstance(n, ast.Call):
                # 透明包装（list()/tuple()/str()/sorted()/strip() 这类）结果还带着原值，穿进去看；
                # 别的调用（owner_post(T(...)) 这类）比的是调用结果不是译文，不进去
                fn = n.func
                transparent = (isinstance(fn, ast.Name) and fn.id in ("list", "tuple", "str", "sorted", "set", "frozenset")) or \
                              (isinstance(fn, ast.Attribute) and fn.attr in ("strip", "lower", "upper", "casefold", "lstrip", "rstrip"))
                if not transparent:
                    return None
            for ch in ast.iter_child_nodes(n):
                r = walk(ch)
                if r:
                    return r
            return None
        return walk(node)

    def _hit(self, node, what, why):
        try:
            seg = ast.get_source_segment(self.src, node) or ""
        except Exception:
            seg = ""
        key = "{}:{}".format(self.rel, " ".join(seg.split())[:80])
        self.hits.append((key, node.lineno, what, why))

    def visit_Compare(self, node):
        parts = [node.left] + list(node.comparators)
        for p in parts:
            t = self._tainted_use(p, shallow=True)
            if t:
                kind = "in 判断" if any(isinstance(o, (ast.In, ast.NotIn)) for o in node.ops) else "比较"
                self._hit(node, t, kind)
                break
        self.generic_visit(node)

    def visit_Subscript(self, node):
        t = self._tainted_use(node.slice)
        if t:
            self._hit(node, t, "下标键")
        self.generic_visit(node)

    def visit_Dict(self, node):
        for k, v in zip(node.keys, node.values):
            if k is None:
                continue
            t = self._tainted_use(k)
            if t:
                self._hit(node, t, "字典键")
                break
            # 操作表（ops.OPS）这类字面量里的 "choices": (...) 也是命令行可选值
            if isinstance(k, ast.Constant) and k.value == "choices":
                t = self._tainted_use(v)
                if t:
                    self._hit(node, t, "choices")
                    break
        self.generic_visit(node)

    def visit_Call(self, node):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in RE_FUNCS and isinstance(f.value, ast.Name) and f.value.id == "re":
            if node.args:
                t = self._tainted_use(node.args[0])
                if t:
                    self._hit(node, t, "正则模式")
        if isinstance(f, ast.Attribute) and f.attr in ("startswith", "endswith"):
            for a in node.args:
                t = self._tainted_use(a)
                if t:
                    self._hit(node, t, f.attr)
                    break
        # 命令行 choices：只认 argparse 的 add_argument（tr() 等展示格式化里的 choices 参数是文案）
        if isinstance(f, ast.Attribute) and f.attr == "add_argument":
            for kw in node.keywords:
                if kw.arg == "choices":
                    t = self._tainted_use(kw.value)
                    if t:
                        self._hit(node, t, "choices")
        # 字典键读取：x.get(T(...)) / setdefault / pop 的键是存盘字段，不许随语言变
        if isinstance(f, ast.Attribute) and f.attr in ("get", "setdefault", "pop") and node.args:
            t = self._tainted_use(node.args[0])
            if t and isinstance(node.args[0], (ast.Call, ast.Name, ast.Attribute)):
                self._hit(node, t, "字典键")
        self.generic_visit(node)

    def scan(self, src):
        self.src = src
        tree = ast.parse(src)
        self.visit(tree)
        return self.hits


def repo_py_files():
    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        for dirpath, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if fn.endswith(".py"):
                    path = os.path.join(dirpath, fn)
                    yield path, os.path.relpath(path, ROOT)


def parse_file(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    try:
        return src, ast.parse(src)
    except SyntaxError:
        return src, None


def scan_structural_marker_substrings():
    """带括号的中文类型标记不许靠子串认：谁替谁、换智能体的原因类型都该走结构化字段。
    扫描所有 “（类型” 形的中文常量进 in/not in 的位置；兼容旧存盘的唯一解析点另由行为测试钉住。"""
    hits = []
    for path, rel in repo_py_files():
        src, tree = parse_file(path)
        if tree is None:
            continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.Compare) or not any(isinstance(o, (ast.In, ast.NotIn)) for o in n.ops):
                continue
            for x in [n.left] + list(n.comparators):
                if isinstance(x, ast.Constant) and isinstance(x.value, str) and len(x.value) > 1 and x.value.startswith("（"):
                    try:
                        seg = " ".join((ast.get_source_segment(src, n) or "").split())[:100]
                    except Exception:
                        seg = ""
                    hits.append((rel, n.lineno, x.value, seg))
    return hits


def scan_direct_protocol_table_use():
    """PROTOCOL_ALIASES 是词表数据，不是解析入口：表外只许调 i18n.canon()/aliases()/label()。"""
    hits = []
    for path, rel in repo_py_files():
        if rel == os.path.join("app", "i18n.py"):
            continue
        src, tree = parse_file(path)
        if tree is None:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and n.id == "PROTOCOL_ALIASES":
                hits.append((rel, n.lineno, "PROTOCOL_ALIASES"))
            elif isinstance(n, ast.Attribute) and n.attr == "PROTOCOL_ALIASES":
                hits.append((rel, n.lineno, ".PROTOCOL_ALIASES"))
    return hits




def protocol_registered_words():
    """协议词表登记的所有写法：稳定标识、中文存盘词、英文别名、遗留别名。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("i18n_ratchet_scan", os.path.join(ROOT, "app", "i18n.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    registered = set()
    for table in mod.PROTOCOL_ALIASES.values():
        for ident, row in table.items():
            registered.add(ident)
            registered.update(row.get("zh", [])); registered.update(row.get("en", [])); registered.update(row.get("legacy", []))
    return registered


def scan_unregistered_equality_words():
    """机器位置（相等/不等）里的中文常量必须在协议词表登记。
    词表没收的词不许直接当类别、种类、主体词比较；模板占位和自然语言碎片不在相等比较里扫。"""
    registered = protocol_registered_words()
    hits = []
    for path, rel in repo_py_files():
        if rel == os.path.join("app", "i18n.py"):
            continue
        src, tree = parse_file(path)
        if tree is None:
            continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.Compare) or not any(isinstance(o, (ast.Eq, ast.NotEq)) for o in n.ops):
                continue
            def words(x):
                if isinstance(x, ast.Constant) and isinstance(x.value, str):
                    yield x.value
                elif isinstance(x, (ast.Tuple, ast.List, ast.Set)):
                    for y in x.elts:
                        if isinstance(y, ast.Constant) and isinstance(y.value, str): yield y.value
            for x in [n.left] + list(n.comparators):
                for word in words(x):
                    if len(word) > 1 and re.search(r"[\u3400-\u9fff]", word) and word not in registered:
                        try: seg = " ".join((ast.get_source_segment(src, n) or "").split())[:100]
                        except Exception: seg = ""
                        hits.append((rel, n.lineno, word, seg))
    return hits


def scan_unregistered_membership_words():
    """in/not in 里的中文常量必须在协议词表登记。
    存盘后按子串认类型正是漏法之一；能改结构字段的改结构字段，确是固定模板/兼容词的登记进词表。"""
    registered = protocol_registered_words()
    hits = []
    for path, rel in repo_py_files():
        if rel == os.path.join("app", "i18n.py"):
            continue
        src, tree = parse_file(path)
        if tree is None:
            continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.Compare) or not any(isinstance(o, (ast.In, ast.NotIn)) for o in n.ops):
                continue
            def words(x):
                if isinstance(x, ast.Constant) and isinstance(x.value, str):
                    yield x.value
                elif isinstance(x, (ast.Tuple, ast.List, ast.Set)):
                    for y in x.elts:
                        if isinstance(y, ast.Constant) and isinstance(y.value, str): yield y.value
            for x in [n.left] + list(n.comparators):
                for word in words(x):
                    if len(word) > 1 and re.search(r"[\u3400-\u9fff]", word) and word not in registered:
                        try: seg = " ".join((ast.get_source_segment(src, n) or "").split())[:100]
                        except Exception: seg = ""
                        hits.append((rel, n.lineno, word, seg))
    return hits


def scan_unregistered_machine_key_words():
    """字典键、下标键、get/setdefault/pop 的键里的中文常量必须在协议词表登记。
    这些键进命令载荷、状态文件或外部表结构；没登记的词不许散写成机器键。"""
    registered = protocol_registered_words()
    hits = []
    for path, rel in repo_py_files():
        if rel == os.path.join("app", "i18n.py"):
            continue
        src, tree = parse_file(path)
        if tree is None:
            continue
        for n in ast.walk(tree):
            vals, kind = [], ""
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
                vals, kind = [n.slice.value], "下标键"
            elif isinstance(n, ast.Dict):
                vals, kind = [k.value for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)], "字典键"
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("get", "setdefault", "pop") and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                vals, kind = [n.args[0].value], n.func.attr + " 键"
            for v in vals:
                if len(v) > 1 and re.search(r"[\u3400-\u9fff]", v) and v not in registered:
                    try: seg = " ".join((ast.get_source_segment(src, n) or "").split())[:100]
                    except Exception: seg = ""
                    hits.append((rel, n.lineno, v, kind, seg))
    return hits


MACHINE_VALUE_FIELDS = {"kind", "op", "cls", "act", "role", "danger", "wait_why", "type", "status", "session", "category"}


def scan_unregistered_machine_storage_values():
    """写进机器字段的中文字面量必须在协议词表登记。
    扫三类直接写法：字典字段值、调用关键字值、x["字段"] = 值。动态文本不算；固定类别不许散写。"""
    registered = protocol_registered_words()
    hits = []

    def bad(v):
        return isinstance(v, ast.Constant) and isinstance(v.value, str) and len(v.value) > 1 and re.search(r"[\u3400-\u9fff]", v.value) and v.value not in registered

    for path, rel in repo_py_files():
        if rel == os.path.join("app", "i18n.py"):
            continue
        src, tree = parse_file(path)
        if tree is None:
            continue
        for n in ast.walk(tree):
            found = []
            if isinstance(n, ast.Dict):
                found += [(k.value, v) for k, v in zip(n.keys, n.values)
                          if isinstance(k, ast.Constant) and k.value in MACHINE_VALUE_FIELDS and bad(v)]
            elif isinstance(n, ast.Call):
                found += [(kw.arg, kw.value) for kw in n.keywords if kw.arg in MACHINE_VALUE_FIELDS and bad(kw.value)]
            elif isinstance(n, (ast.Assign, ast.AnnAssign)) and bad(n.value):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                found += [(t.slice.value, n.value) for t in targets
                          if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value in MACHINE_VALUE_FIELDS]
            for field, v in found:
                try: seg = " ".join((ast.get_source_segment(src, n) or "").split())[:100]
                except Exception: seg = ""
                hits.append((rel, n.lineno, field, v.value, seg))
    return hits


def scan_repo():
    hits = []
    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        for dirpath, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if not fn.endswith(".py") or fn in SKIP_FILES:
                    continue
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, ROOT)
                with open(path, encoding="utf-8") as f:
                    src = f.read()
                try:
                    sc = _TaintScan(rel)
                    hits.extend(sc.scan(src))
                except SyntaxError:
                    pass
    return hits


class MachineValueRatchet(unittest.TestCase):
    def test_t_results_are_not_machine_values(self):
        hits = scan_repo()
        keys = sorted({h[0] for h in hits})
        with open(REGISTRY, encoding="utf-8") as f:
            reg = json.load(f)
        registered = reg.get("registered", {})
        unregistered = [k for k in keys if k not in registered]
        dead = [k for k in registered if k not in keys]
        lines = []
        if unregistered:
            lines.append("T()/_T() 的结果流进了机器位置（比较、in、键、正则、choices），没登记：")
            for k in unregistered:
                detail = next(h for h in hits if h[0] == k)
                lines.append("  - {}（{}，第 {} 行）".format(k, detail[3], detail[1]))
            lines.append("修掉（机器值固定中文或固定标识，显示时才译）；")
            lines.append("确有把握的登记进 tests/i18n_machine_registry.json 写明为什么，登记只许减。")
        if dead:
            lines.append("登记表里有扫不到的死登记（只许减，把这些条目删掉）：")
            lines.extend("  - " + k for k in sorted(dead))
        if lines:
            self.fail("\n".join(lines))

    def test_result_markers_are_result_objects_not_str(self):
        """FailText、OwnerMustSee 是结果对象，不是 str 子类：类型标记不能被 strip/拼接/JSON 一类字符串操作抹掉。"""
        bad = []
        for path, rel in repo_py_files():
            src, tree = parse_file(path)
            if tree is None:
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.ClassDef) and n.name in ("FailText", "OwnerMustSee"):
                    if any(isinstance(b, ast.Name) and b.id == "str" for b in n.bases):
                        bad.append(f"{rel}:{n.lineno} {n.name}(str)")
        self.assertEqual([], bad, "结果标记还是 str 子类：\n" + "\n".join(bad))

    def test_protocol_aliases_parse_only_through_canon(self):
        hits = scan_direct_protocol_table_use()
        self.assertEqual([], hits, "协议词表被绕过 i18n.canon 直接翻：\n" + "\n".join(f"{r}:{n} {x}" for r, n, x in hits))

    def test_structural_type_markers_are_not_matched_by_substring(self):
        hits = scan_structural_marker_substrings()
        self.assertEqual([], hits, "中文类型标记还在靠子串认（要改成结构化字段；旧数据只在唯一兼容解析点认）：\n" +
                         "\n".join(f"{r}:{n} {x}：{seg}" for r, n, x, seg in hits))

    def test_machine_word_constants_in_equality_are_registered(self):
        hits = scan_unregistered_equality_words()
        self.assertEqual([], hits, "没登记进 i18n 协议词表的中文词还在相等比较里当机器值：\n" +
                         "\n".join(f"{r}:{n} {x}：{seg}" for r, n, x, seg in hits))

    def test_machine_word_constants_in_membership_are_registered(self):
        hits = scan_unregistered_membership_words()
        self.assertEqual([], hits, "没登记进 i18n 协议词表的中文词还在按子串当机器值：\n" +
                         "\n".join(f"{r}:{n} {x}：{seg}" for r, n, x, seg in hits))

    def test_machine_word_constants_in_keys_are_registered(self):
        hits = scan_unregistered_machine_key_words()
        self.assertEqual([], hits, "没登记进 i18n 协议词表的中文词还在当机器键：\n" +
                         "\n".join(f"{r}:{n} {x}（{kind}）：{seg}" for r, n, x, kind, seg in hits))

    def test_machine_storage_value_constants_are_registered(self):
        hits = scan_unregistered_machine_storage_values()
        self.assertEqual([], hits, "没登记进 i18n 协议词表的中文词还在写进机器字段：\n" +
                         "\n".join(f"{r}:{n} {field}={x}：{seg}" for r, n, field, x, seg in hits))

    def test_schedule_machine_fields_are_registered(self):
        """定时任务交给 create() 的机器键（仓库、时间表、替换）也登记进 sched_field：键名不能只靠中文散写。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("i18n_ratchet_sched", os.path.join(ROOT, "app", "i18n.py"))
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        words = {w for row in mod.PROTOCOL_ALIASES["sched_field"].values() for w in row.get("zh", [])}
        missing = [x for x in ("仓库", "时间表", "替换") if x not in words]
        self.assertEqual([], missing, "sched_field 词表缺机器键：" + "、".join(missing))

    def test_registry_entries_have_reasons(self):
        with open(REGISTRY, encoding="utf-8") as f:
            reg = json.load(f)
        bad = [k for k, v in reg.get("registered", {}).items() if not (v or "").strip()]
        if bad:
            self.fail("登记没写为什么：\n" + "\n".join("  - " + k for k in sorted(bad)))


if __name__ == "__main__":
    unittest.main()
