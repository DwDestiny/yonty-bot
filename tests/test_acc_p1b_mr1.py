"""验收：P1b MR1 中立能力词表、已知映射和兼容翻译（只加不改）。

Input: 仓库 app/ 下的能力词表模块（约定叫 app/permcaps.py，名字可议）；不起实例、不连 IM、不调真智能体
Output: unittest 结果；实现没合进主干时这些场景应当红，且红因对得上约定
Pos: tests/ 下的验收测试。只看约定（design-p1b/contract.frozen.md §2.4、§2.5、§4 MR1），不看实现分支；负责人实现时不要改这里

约定（§4 MR1 的 7 句）：
1. CAPS_V1 精确等于 §2.4 的 14 个原子能力；无空字符串、无重复、无别名组名。
2. caps="*" 展开结果精确等于 CAPS_V1，其中包含 web.fetch、web.search、agent.spawn、mcp.use；展开结果随 caps_catalog 冻结。
3. 映射表覆盖五家；每个已知原生工具名只归一个能力；internal.plan 表精确包含 TodoWrite/ToolSearch/update_steps/command_status/todo_write。
4. 旧 Read,Grep,Glob 翻译结果精确等于 fs.read.file、fs.search.content、fs.search.path，不含 fs.search.list 和 fs.read.notebook。
5. 旧 Read,Grep,Glob,Edit,Write,Bash 翻译结果精确等于 fs.read.file、fs.search.content、fs.search.path、fs.edit.file、fs.write.file、
   shell.exec，不含 fs.edit.file_multi、fs.edit.notebook、fs.search.list、fs.read.notebook。
6. 旧 LS/NotebookRead/MultiEdit/NotebookEdit 只有显式写在旧 tools 里才翻成对应原子能力；没写时这些能力不在翻译结果里。
7. 未登记的工具名翻译结果为空或报错，绝不默认当 fs.*。

约定没点名的名字和形状，本文件按行为认，不绑实现的名字：
- 模块：先找 app/permcaps.py；没有就找 app/ 下定义了 CAPS_V1 的那一个模块。
- 映射表：HARNESS_MAP（§4 MR2 句 6 点名）；每家一张表，“原生名→能力”和“能力→[原生名] 或占位”两种摆法都认。
- 展开入口：模块里把 "*" 按 v1 词表展开成 CAPS_V1 的公开函数，要能指明词表（第二个位置参数、catalog=、caps_catalog= 或一份快照）。
  词表登记处是模块里把 "v1" 对到 CAPS_V1 的那张表。
- 翻译入口：模块里把旧工具名翻成原子能力的公开函数（旧 Read 能翻出 fs.read.file、翻出来的都是词表里能力名的那个；
  翻得宽不宽交给各句自己断言）；旧 tools 给清单或逗号串，哪种认出用哪种。
- 翻译和展开的结果比的是能力集合加“没有重复”，不比顺序，也不比 list/set 的类型。
"""
import contextlib
import importlib.util
import inspect
import os
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
HARNESSES = {"claude", "agy", "devin", "pi", "zcode"}
INTERNAL = "internal.plan"
INTERNAL_NAMES = {"TodoWrite", "ToolSearch", "update_steps", "command_status", "todo_write"}
CAPS_14 = [
    "fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list",
    "fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook", "shell.exec",
    "web.fetch", "web.search", "agent.spawn", "mcp.use",
]
ALIASES = {"fs.read", "fs.search", "fs.edit"}            # §2.4 的输入别名（组名），不能混进 CAPS_V1
LEGACY = {                                                # §2.4“旧 tools 翻译规则”的 13 个旧 Claude 名
    "Read": "fs.read.file", "NotebookRead": "fs.read.notebook", "Grep": "fs.search.content", "Glob": "fs.search.path",
    "LS": "fs.search.list", "Write": "fs.write.file", "Edit": "fs.edit.file", "MultiEdit": "fs.edit.file_multi",
    "NotebookEdit": "fs.edit.notebook", "Bash": "shell.exec", "WebFetch": "web.fetch", "WebSearch": "web.search",
    "Task": "agent.spawn",
}
READ_ONLY = ["fs.read.file", "fs.search.content", "fs.search.path"]
EXEC = ["fs.read.file", "fs.search.content", "fs.search.path", "fs.write.file", "fs.edit.file", "shell.exec"]
RARE = {"LS": "fs.search.list", "NotebookRead": "fs.read.notebook", "MultiEdit": "fs.edit.file_multi",
        "NotebookEdit": "fs.edit.notebook"}
KNOWN = {                                                 # §2.5 已核实的已知映射；标“待核/判断”的行（ZCode 先按 Claude 名）不在这里
    "claude": dict(LEGACY, TodoWrite=INTERNAL, ToolSearch=INTERNAL),
    "agy": {"read_file": "fs.read.file", "view_file": "fs.read.file", "write_file": "fs.write.file",
            "write_to_file": "fs.write.file", "edit_file": "fs.edit.file", "replace_file_content": "fs.edit.file",
            "multi_replace_file_content": "fs.edit.file_multi", "run_command": "shell.exec",
            "update_steps": INTERNAL, "command_status": INTERNAL},
    "devin": {"read": "fs.read.file", "write": "fs.write.file", "edit": "fs.edit.file", "exec": "shell.exec",
              "grep": "fs.search.content", "find_file_by_name": "fs.search.path",   # 主幕僚裁定：MR2 两次真机探针都没有 glob，按证据去掉
              "todo_write": INTERNAL},
    "pi": {"read": "fs.read.file", "write": "fs.write.file", "edit": "fs.edit.file", "bash": "shell.exec"},
}
UNREGISTERED = ["browser", "web_search", "read_file", "run_command", "exec", "bash", "read", "Bash2"]
PLACEHOLDERS = {"", "—", "-", "待核", "待定", "TBD", "TODO"}
FEEDS = [("清单", list), ("逗号串", ",".join)]


def attempt(fn, *args, **kw):
    """调一下：返回 (结果, None) 或 (None, 抛出的异常)。约定允许未登记的名字报错，所以异常不算测试自己出错。"""
    try:
        return fn(*args, **kw), None
    except KeyboardInterrupt:
        raise
    except BaseException as e:      # 故意连 SystemExit 一起收：探的是模块里的公开函数，它退出不算测试自己出错
        return None, e


def words(value):
    """清单类的值摊平成列表（字典取键）；字符串和 None 不是清单，返回 None。"""
    if value is None or isinstance(value, (str, bytes, bytearray)):
        return None
    if isinstance(value, Mapping):
        return list(value)
    try:
        return list(value)
    except TypeError:
        return None


def caps_of(value):
    """结果里的能力清单；不是一串字符串返回 None。"""
    items = words(value)
    if items is None or not all(isinstance(x, str) for x in items):
        return None
    return items


def same_caps(value, want):
    items = caps_of(value)
    return items is not None and sorted(set(items)) == sorted(set(want))


def public_functions(mod):
    """模块自己定义的公开函数，按名字排序。"""
    return [(n, f) for n, f in sorted(vars(mod).items())
            if not n.startswith("_") and inspect.isfunction(f) and f.__module__ == mod.__name__]


def star_shapes(fn):
    """把 "*" 和词表名交给 fn 的几种自然写法：[(写法, 调用)]，调用收词表名。"""
    kwords = ["catalog", "caps_catalog"]
    try:
        kwords += [p.name for p in inspect.signature(fn).parameters.values() if p.default == "v1" and p.name not in kwords]
    except (TypeError, ValueError):
        pass
    shapes = [("第二个位置参数", lambda cat: fn("*", cat))]
    shapes += [(kw + "=", (lambda cat, kw=kw: fn("*", **{kw: cat}))) for kw in kwords]
    shapes.append(("快照的 caps/caps_catalog", lambda cat: fn({"caps": "*", "caps_catalog": cat})))
    return shapes


def is_cap(x):
    return isinstance(x, str) and (x in CAPS_14 or x in (INTERNAL, "service.control", "scope.expand"))


def is_internal(x):
    return isinstance(x, str) and x.replace("_", ".").lower() in (INTERNAL, "internal", "internal.tools")


def names_of(value):
    """“能力→原生名”那一格里的原生名；空和“待核”这类占位算还没有，返回 []。"""
    if isinstance(value, str):
        return [] if value.strip() in PLACEHOLDERS else [value]
    return [x for x in (words(value) or []) if isinstance(x, str) and x.strip()]


def parse_table(table):
    """映射表摊平成 (家, 原生工具名, 能力值)。认三种摆法：每家一张“原生名→能力”或“能力→[原生名]/占位”，或者整张是 (家, 原生名)→能力。"""
    rows = []
    for key, entry in (table.items() if isinstance(table, Mapping) else table):
        if isinstance(key, tuple) and len(key) == 2:
            rows.append((str(key[0]).lower(), key[1], entry))
            continue
        for k, v in (entry.items() if isinstance(entry, Mapping) else entry):
            if is_cap(k):
                rows += [(str(key).lower(), n, k) for n in names_of(v)]
            else:
                rows.append((str(key).lower(), k, v))
    return rows


def clear_caches(mod):
    for f in vars(mod).values():
        clear = getattr(f, "cache_clear", None)
        if callable(clear):
            clear()


class PermCapsMR1(unittest.TestCase):
    """P1b MR1：只加一个中立能力词表模块；词表、映射、翻译都按 §4 MR1 的 7 句逐条对。"""

    def caps_module(self):
        """约定叫 app/permcaps.py（名字可议）：它不在，就找 app/ 下定义了 CAPS_V1 的那一个模块。一条测试里只加载一份。"""
        if not hasattr(self, "_mod"):
            self._mod = self._load_caps_module()
        return self._mod

    def _load_caps_module(self):
        files = [p for p in repo_files("app") if p.parent == APP and p.suffix == ".py"]
        named = [p for p in files if p.stem == "permcaps"]
        files = named or [p for p in files if "CAPS_V1" in p.read_text(encoding="utf-8")]
        found = []
        for p in files:
            spec = importlib.util.spec_from_file_location("acc_p1b_" + p.stem, p)
            mod = importlib.util.module_from_spec(spec)
            with mock.patch.object(sys, "path", [str(APP), *sys.path]):
                spec.loader.exec_module(mod)
            if hasattr(mod, "CAPS_V1"):
                found.append(mod)
        if len(found) == 1:
            return found[0]
        if named and not found:
            self.fail("约定 §4 MR1 句 1：app/permcaps.py 在，但没有定义 CAPS_V1")
        if not found:
            self.fail("约定 §4 MR1：app/ 下要有 permcaps.py（名字可议）并定义 CAPS_V1；仓库里没有这样的模块")
        self.fail("约定 §4 MR1：app/ 下不止一个模块定义了 CAPS_V1：" + "、".join(m.__name__ for m in found))

    def assertCaps(self, got, want, why):
        """got 精确等于 want：能力集合相同，且没有重复项。"""
        items = caps_of(got)
        self.assertIsNotNone(items, f"{why}：结果不是能力清单：{got!r}")
        self.assertEqual(len(items), len(set(items)), f"{why}：结果里有重复：{items!r}")
        self.assertEqual(sorted(items), sorted(set(want)), f"{why}：能力集合不对")

    def expanders(self):
        """句 2 的展开入口：把 "*" 按 v1 词表展开成 CAPS_V1 的公开函数，[(函数名, 词表怎么给, 调用)]。"""
        hits = []
        for name, fn in public_functions(self.caps_module()):
            for how, call in star_shapes(fn):
                got, _ = attempt(call, "v1")
                if same_caps(got, CAPS_14):
                    hits.append((name, how, call))
        return hits

    def translators(self):
        """句 4-7 的翻译入口：把旧 Read 翻出 fs.read.file、翻出来的又都是词表里能力名的公开函数，[(函数名, 旧 tools 怎么给, 调用)]。
        认入口只用“旧 Read”这一条；翻得宽不宽交给各句自己断言，红因落在哪句就是哪句。"""
        hits = []
        for name, fn in public_functions(self.caps_module()):
            for how, feed in FEEDS:
                got, _ = attempt(fn, feed(["Read"]))
                items = caps_of(got) or []
                if "fs.read.file" in items and set(items) <= set(CAPS_14) | {INTERNAL}:
                    hits.append((name, how, (lambda tools, fn=fn, feed=feed: fn(feed(tools)))))
        return hits

    def mapping_table(self):
        """句 3 的映射表：HARNESS_MAP；没有的话，模块里键覆盖五家的那一张表。"""
        mod = self.caps_module()
        table = getattr(mod, "HARNESS_MAP", None)
        if isinstance(table, Mapping):
            return table
        found = [v for n, v in vars(mod).items()
                 if not n.startswith("_") and isinstance(v, Mapping) and HARNESSES <= {str(k).strip().lower() for k in v}]
        self.assertTrue(found, "约定 §4 MR1 句 3（§4 MR2 句 6 点名 HARNESS_MAP）：模块里要有覆盖五家的映射表")
        self.assertEqual(len(found), 1, "约定 §4 MR1 句 3：覆盖五家的映射表不止一张，认不出哪张是 HARNESS_MAP")
        return found[0]

    def table_rows(self, table):
        try:
            return parse_table(table)
        except (TypeError, ValueError) as e:
            self.fail(f"约定 §4 MR1 句 3：映射表认不出（每家一张“原生名→能力”或“能力→[原生名]/占位”）：{e!r}")

    def cap_values(self, value):
        """“原生名→能力”那一格里的能力；写成一串就是归了几个能力。认不出返回 []。"""
        if isinstance(value, str):
            return [value]
        return caps_of(value) or []

    # ---- 句 1：词表 ----
    def test_caps_v1_is_exactly_the_14_atomic_caps(self):
        """CAPS_V1 就是 §2.4 那 14 个原子能力：不少不多、没有空串和重复、没有 fs.read 这类别名组名。"""
        got = caps_of(getattr(self.caps_module(), "CAPS_V1", None))
        self.assertIsNotNone(got, "约定 §4 MR1 句 1：CAPS_V1 要是一份能力清单")
        self.assertEqual([c for c in got if not c.strip()], [], "约定 §4 MR1 句 1：CAPS_V1 里不能有空字符串")
        self.assertEqual(len(got), len(set(got)), "约定 §4 MR1 句 1：CAPS_V1 里不能有重复")
        self.assertEqual(sorted(set(got)), sorted(CAPS_14), "约定 §4 MR1 句 1：CAPS_V1 要精确等于 §2.4 的 14 个原子能力")
        self.assertEqual(sorted(ALIASES & set(got)), [], "约定 §4 MR1 句 1：CAPS_V1 里不能有别名组名")
        self.assertEqual([c for c in got if c.rsplit(".", 1)[0] in got], [], "约定 §4 MR1 句 1：组名和它下面的原子能力不能一起收")

    # ---- 句 2：* 展开 ----
    def test_star_expands_to_caps_v1(self):
        """caps="*" 按 v1 词表展开，精确等于 CAPS_V1，含 web.fetch、web.search、agent.spawn、mcp.use。"""
        exps = self.expanders()
        self.assertTrue(exps, "约定 §4 MR1 句 2：模块里要有把 caps=\"*\" 按 v1 词表展开的公开函数（要能指明词表）")
        for name, how, call in exps:
            with self.subTest(entry=f"{name}（{how}）"):
                got, err = attempt(call, "v1")
                self.assertCaps(got, CAPS_14, f"{name} 展开 \"*\"")
                for cap in ("web.fetch", "web.search", "agent.spawn", "mcp.use"):
                    self.assertIn(cap, got)

    def test_star_expansion_is_frozen_with_caps_catalog(self):
        """展开结果跟着词表走：词表多登记一项，按这份词表展开才多那一项；按 v1 冻结的不跟着多。"""
        mod = self.caps_module()
        exps = self.expanders()
        self.assertTrue(exps, "约定 §4 MR1 句 2：模块里要有把 caps=\"*\" 按词表展开的公开函数（要能指明词表）")
        regs = [v for n, v in vars(mod).items()
                if not n.startswith("_") and isinstance(v, dict) and same_caps(v.get("v1"), CAPS_14)]
        self.assertTrue(regs, "约定 §2.3 规则 7、§4 MR1 句 2：要有把 v1 对到 CAPS_V1 的词表登记表（caps_catalog）")
        newer = CAPS_14 + ["zz.test"]

        def patched(extra):
            stack = contextlib.ExitStack()
            for reg in regs:
                stack.enter_context(mock.patch.dict(reg, extra))
            return stack

        for name, how, call in exps:
            with self.subTest(entry=f"{name}（{how}）"):
                with patched({"zz-v2": list(newer)}):
                    clear_caches(mod)
                    got, _ = attempt(call, "v1")
                    self.assertCaps(got, CAPS_14, "新词表登记后，按 v1 冻结的 \"*\"")
                    got_new, err_new = attempt(call, "zz-v2")
                if err_new is not None:      # 实现只认登记过的词表名：就地给 v1 多登记一项，看展开跟不跟
                    with patched({"v1": list(newer)}):
                        clear_caches(mod)
                        got_new, err_new = attempt(call, "v1")
                clear_caches(mod)
                self.assertIsNone(err_new, f"约定 §4 MR1 句 2：展开要随词表走，换词表就出错：{err_new!r}")
                self.assertCaps(got_new, newer, "词表多一项，按这份词表展开 \"*\"")

    # ---- 句 3：映射表 ----
    def test_harness_map_covers_five_harnesses(self):
        """映射表里 Claude、agy、Devin、Pi、ZCode 五家都有。"""
        table = self.mapping_table()
        keys = {str(k[0] if isinstance(k, tuple) else k).strip().lower() for k in table}
        self.assertEqual(sorted(HARNESSES - keys), [], "约定 §4 MR1 句 3：映射表要覆盖五家")

    def test_each_native_tool_belongs_to_one_capability(self):
        """每个已知原生工具名只归一个能力：不能同时是两个能力，也不能换了家就换能力。"""
        rows = self.table_rows(self.mapping_table())
        owners = {}
        for h, native, value in rows:
            caps = self.cap_values(value)
            self.assertTrue(caps, f"约定 §4 MR1 句 3：映射表里 {h} 的 {native!r} 认不出对应的能力：{value!r}")
            owners.setdefault(native, set()).update(caps)
        split = {n: sorted(c) for n, c in owners.items() if len(c) > 1}
        self.assertEqual(split, {}, "约定 §4 MR1 句 3：一个原生工具名只能归一个能力")

    def test_internal_plan_table_is_exactly_the_five_names(self):
        """internal.plan 表精确含 TodoWrite、ToolSearch、update_steps、command_status、todo_write：不少不多。"""
        mod = self.caps_module()
        rows = self.table_rows(self.mapping_table())
        flat = set()
        for name, value in vars(mod).items():      # 内部工具表可能单独放一张；也可能只是一串原生名
            if "INTERNAL" in name.upper() and isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value):
                flat |= set(value)
            elif "INTERNAL" in name.upper() and isinstance(value, (Mapping, list, tuple)):
                rows += self.table_rows(value)
        got = {native for _, native, value in rows if any(is_internal(c) for c in self.cap_values(value))}
        got |= flat   # 一串原生名也算进来：多了少了都会被下面的相等断言抓到
        self.assertEqual(got, INTERNAL_NAMES, "约定 §4 MR1 句 3：internal.plan 表要精确包含约定的五个名字")

    def test_known_native_names_map_to_their_capability(self):
        """§2.5 已核实的那些原生名各归各的能力（ZCode 的行标着判断，留给 MR2 核，这里只要求有这一家）。"""
        got = {(h, n): self.cap_values(v) for h, n, v in self.table_rows(self.mapping_table())}
        for h, tools in KNOWN.items():
            for native, cap in tools.items():
                with self.subTest(harness=h, tool=native):
                    self.assertEqual(got.get((h, native)), [cap], f"约定 §2.5：{h} 的 {native} 应只归 {cap}")

    # ---- 句 4-7：旧 tools 翻译 ----
    def test_legacy_read_grep_glob_translates_exactly(self):
        """旧 Read,Grep,Glob 只翻成三项，不多出 fs.search.list 和 fs.read.notebook。"""
        trs = self.translators()
        self.assertTrue(trs, "约定 §4 MR1 句 4：模块里要有把旧工具名翻成原子能力的公开函数")
        for name, how, call in trs:
            with self.subTest(entry=f"{name}（旧 tools 给{how}）"):
                got, err = attempt(call, ["Read", "Grep", "Glob"])
                self.assertCaps(got, READ_ONLY, "旧 Read,Grep,Glob 的翻译")
                for cap in ("fs.search.list", "fs.read.notebook"):
                    self.assertNotIn(cap, got)

    def test_legacy_exec_set_translates_exactly(self):
        """旧 Read,Grep,Glob,Edit,Write,Bash 只翻成六项，不多出四种不相关的细能力。"""
        trs = self.translators()
        self.assertTrue(trs, "约定 §4 MR1 句 5：模块里要有把旧工具名翻成原子能力的公开函数")
        for name, how, call in trs:
            with self.subTest(entry=f"{name}（旧 tools 给{how}）"):
                got, err = attempt(call, ["Read", "Grep", "Glob", "Edit", "Write", "Bash"])
                self.assertCaps(got, EXEC, "旧 Read,Grep,Glob,Edit,Write,Bash 的翻译")
                for cap in ("fs.edit.file_multi", "fs.edit.notebook", "fs.search.list", "fs.read.notebook"):
                    self.assertNotIn(cap, got)

    def test_rare_legacy_names_translate_only_when_explicit(self):
        """LS、NotebookRead、MultiEdit、NotebookEdit：旧 tools 里显式写了才翻出来；没写就不在结果里。"""
        trs = self.translators()
        self.assertTrue(trs, "约定 §4 MR1 句 6：模块里要有把旧工具名翻成原子能力的公开函数")
        for name, how, call in trs:
            for old, cap in RARE.items():
                for base in (READ_ONLY, EXEC):
                    with self.subTest(entry=f"{name}（旧 tools 给{how}）", old=old, tools=len(base)):
                        got, _ = attempt(call, [t for t in LEGACY if LEGACY[t] in base] + [old])
                        self.assertCaps(got, base + [cap], f"显式写了 {old}")
                        got, _ = attempt(call, [t for t in LEGACY if LEGACY[t] in base])
                        self.assertNotIn(cap, got, f"没写 {old} 就不该翻出 {cap}")

    def test_every_legacy_name_translates_to_its_own_capability(self):
        """§2.4 旧 tools 翻译规则的 13 个旧名，一对一翻成各自的原子能力，只许等价、不许放宽。"""
        trs = self.translators()
        self.assertTrue(trs, "约定 §4 MR1 句 4-7：模块里要有把旧工具名翻成原子能力的公开函数")
        for name, how, call in trs:
            for old, cap in LEGACY.items():
                with self.subTest(entry=f"{name}（旧 tools 给{how}）", old=old):
                    got, _ = attempt(call, [old])
                    self.assertCaps(got, [cap], f"旧 {old} 的翻译")

    def test_unregistered_names_translate_to_nothing_or_error(self):
        """没登记的工具名翻出来是空或报错，不当成任何 fs.*；夹在登记过的旧名里也一样。"""
        trs = self.translators()
        self.assertTrue(trs, "约定 §4 MR1 句 7：模块里要有把旧工具名翻成原子能力的公开函数")
        for name, how, call in trs:
            for bad in UNREGISTERED:
                with self.subTest(entry=f"{name}（旧 tools 给{how}）", tool=bad):
                    got, err = attempt(call, [bad])
                    if err is None:
                        self.assertTrue(got is None or caps_of(got) == [], f"约定 §4 MR1 句 7：没登记的 {bad} 翻出来的得是空：{got!r}")
                    got, err = attempt(call, ["Read", bad])
                    if err is None:
                        self.assertTrue(set(caps_of(got) or ["?"]) <= {"fs.read.file"},
                                        f"约定 §4 MR1 句 7：{bad} 没登记，不能翻出任何能力：{got!r}")


if __name__ == "__main__":
    unittest.main()
