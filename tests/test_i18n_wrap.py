"""i18n_wrap 改写引擎样例测试：每种写法一条，改写前后求值相等、内部词不动、跑两遍一样；贴进各模块的 T 助手的行为。

Input:  scripts/ci/i18n_wrap.py、app/i18n.py、app/tr.py、app/**/*.py（带助手的模块）
Output: unittest 结果
Pos:    英文版机器改写（5.8.0）的工具自证；全仓行为由判据里的行为测试兜底。
"""
import ast, importlib.util, json, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ci"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import i18n_wrap as W  # noqa: E402

def wrap_source(src, internal_words=()):
    """对一个源码片段走改写（不写盘），返回改写后的源码。"""
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "sample.py")
        open(p, "w", encoding="utf-8").write(src)
        sc = W.Scan(p, src)
        edits, stats = W.collect_edits(sc, set(internal_words))
        lines = src.splitlines(keepends=True)
        for node, call in sorted(edits, key=lambda e: (e[0].lineno, e[0].col_offset), reverse=True):
            lines = W.replace_span(lines, node, call)
        out = "".join(lines)
        if edits and not W.has_accessor(out):
            out = W.inject_accessor(out)
        return out, stats


def eval_exprs(original_expr, wrapped_src, expr_marker="X"):
    """在中文环境下求值对照：包过的不含 i18n（T 找不到 i18n.py 退回原文），所以结果要逐字节相等。"""
    g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
    exec(wrapped_src, g)
    return g


class WrapSamples(unittest.TestCase):
    def test_plain(self):
        src = 'X = "你好"\n'
        out, st = wrap_source(src)
        self.assertIn('T(\'你好\')', out)
        # T 无 i18n 可加载时退回原文
        g = eval_exprs(None, out)
        self.assertEqual("你好", g["X"])

    def test_fstring_simple(self):
        src = 'def f(x):\n    return f"你好{x}再见"\n'
        out, st = wrap_source(src)
        self.assertIn('T(\'你好{0}再见\', x)', out)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("你好5再见", g["f"](5))

    def test_fstring_conv_spec(self):
        src = 'def f(x, w):\n    return f"值{x!r}宽{w:>5}"\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual(f"值{'a'!r}宽{3:>5}", g["f"]('a', 3))
        self.assertIn('f"{x!r}"', out)

    def test_implicit_concat(self):
        src = 'X = ("第一段"\n     "第二段")\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("第一段第二段", g["X"])

    def test_ternary_and_list(self):
        src = 'def f(c):\n    xs = ["甲" if c else "乙", "丙"]\n    return xs\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual(["甲", "丙"], g["f"](True))
        self.assertEqual(["乙", "丙"], g["f"](False))

    def test_concat_chain(self):
        src = 'def f(n):\n    return "共" + str(n) + "件"\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("共7件", g["f"](7))

    def test_internal_compare_untouched(self):
        src = 'def f(x):\n    return x == "确认"\n'
        out, st = wrap_source(src)
        self.assertNotIn("T(", out.replace("def T(zh", ""))
        self.assertIn('"确认"', out)

    def test_internal_method_untouched(self):
        src = 'def f(x):\n    return x.startswith("前缀")\n'
        out, st = wrap_source(src)
        self.assertIn('"前缀"', out)
        self.assertNotIn("T('前缀'", out)

    def test_global_internal_word(self):
        src = 'X = "确认"\n'
        out, st = wrap_source(src, internal_words={"确认"})
        self.assertNotIn("T('确认'", out)

    def test_dict_key_untouched(self):
        src = 'X = {"键": "值"}\n'
        out, st = wrap_source(src)
        self.assertIn('"键"', out)
        self.assertIn("T('值')", out)

    def test_braces_in_plain(self):
        src = 'X = "写成 {参数名: 正则}"\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("写成 {参数名: 正则}", g["X"])

    def test_braces_in_fstring(self):
        src = 'def f(x):\n    return f"大括号{{}}和{x}"\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual(f"大括号{{}}和{1}", g["f"](1))

    def test_multiline_string(self):
        src = 'X = """第一行\n第二行中文"""\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("第一行\n第二行中文", g["X"])

    def test_module_level(self):
        src = 'LIMIT = "上限提示"\nX = 1\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("上限提示", g["LIMIT"])

    def test_log_untouched(self):
        src = 'def f(log):\n    log.info("跑了 %s", 1)\n'
        out, st = wrap_source(src)
        self.assertIn('"跑了 %s"', out)
        self.assertNotIn('T(\'跑了', out)

    def test_default_arg_untouched(self):
        src = 'def f(x="缺省"): return x\n'
        out, st = wrap_source(src)
        self.assertIn('"缺省"', out)
        self.assertNotIn("T('缺省'", out)

    def test_set_member_untouched(self):
        src = 'def f(x): return x in {"是", "否"}\n'
        out, st = wrap_source(src)
        self.assertNotIn("T('是'", out)

    def test_idempotent(self):
        src = 'X = "你好"\n'
        out1, _ = wrap_source(src)
        out2, st2 = wrap_source(out1)
        self.assertEqual(out1, out2)

    def test_subscript_untouched(self):
        src = 'def f(d): return d["键"]\n'
        out, st = wrap_source(src)
        self.assertNotIn("T('键'", out)

    def test_percent_format(self):
        src = 'def f(n):\n    return "共 %d 件" % n\n'
        out, st = wrap_source(src)
        g = {"__file__": "/tmp/nonexistent_dir_xyz/sample.py"}
        exec(out, g)
        self.assertEqual("共 3 件", g["f"](3))

    def test_keyword_arg(self):
        src = 'def f():\n    return print("中文")\n'
        out, st = wrap_source(src)
        self.assertIn('T(\'中文\')', out)


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


class AccessorTest(unittest.TestCase):
    """贴进各模块的 T/_T 助手：行数上限、和 i18n.T 是同一份、按目录找 tr.py、同一路径只载一份、不在旁边退回中文。"""

    def setUp(self):
        self.keys = set(k for k in sys.modules if k.startswith("yb_tr:"))

    def tearDown(self):
        for k in list(sys.modules):
            if k.startswith("yb_tr:") and k not in self.keys: del sys.modules[k]

    def _stub(self, path, src='X = "你好"\nY = T("带{0}参数", 5)\n'):
        """把一段源码走改写（会贴进助手）写成模块文件，返回路径。"""
        out, _ = wrap_source(src)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f: f.write(out)
        return path

    def _inst(self, td, language=None, en_rows=None, tr_src=True):
        app = os.path.join(td, "app"); os.makedirs(app)
        if tr_src is not None:
            with open(os.path.join(ROOT, "app", "tr.py"), encoding="utf-8") as f: real = f.read()
            with open(os.path.join(app, "tr.py"), "w", encoding="utf-8") as f: f.write(real if tr_src is True else tr_src)
        if language is not None:
            with open(os.path.join(app, "config.json"), "w", encoding="utf-8") as f: json.dump({"language": language}, f)
        if en_rows is not None:
            os.makedirs(os.path.join(app, "texts"))
            with open(os.path.join(app, "texts", "en.json"), "w", encoding="utf-8") as f: json.dump(en_rows, f, ensure_ascii=False)
        return app

    def test_accessor_within_line_budget(self):
        """贴进每个模块的代码去空行不超过 6 行（原来 30 行）。"""
        self.assertLessEqual(len([l for l in W.ACCESSOR.splitlines() if l.strip()]), W.ACCESSOR_LINES)
        self.assertLessEqual(len(W.ACCESSOR.splitlines()), W.ACCESSOR_LINES + 3)   # 连空行一起算

    def test_every_module_carries_exactly_the_accessor(self):
        """49 个模块里的助手和 ACCESSOR 逐字相同（tasks.py 让位叫 _T），旧的 _yb_t_i18n 一处不剩；tr.py、i18n.py 之外没有第三种写法。"""
        files = [p for p in W.py_files()]
        with_helper = []
        for p in files:
            src = open(p, encoding="utf-8").read()
            if not W.has_accessor(src): continue
            with_helper.append(os.path.relpath(p, ROOT))
            name = "_T" if W.wrapper_name(src) == "_T" else "T"
            self.assertIn(W.ACCESSOR.strip().replace("def T(zh, *args)", "def " + name + "(zh, *args)"), src, str(p))
        self.assertGreaterEqual(len(with_helper), 45, with_helper)
        for p in files:
            self.assertNotIn("_yb_t_i18n", open(p, encoding="utf-8").read(), str(p))

    def test_tool_and_i18n_share_one_stub(self):
        """i18n.T 就是这份 ACCESSOR（转调 tr.py）；工具不碰 tr.py 和 i18n.py。"""
        names = {os.path.basename(str(p)) for p in W.py_files()}
        self.assertNotIn("tr.py", names); self.assertNotIn("i18n.py", names)
        self.assertIn(W.ACCESSOR.strip(), open(os.path.join(ROOT, "app", "i18n.py"), encoding="utf-8").read())

    def test_tr_missing_falls_back_to_chinese(self):
        """钩子沙箱：单文件，旁边和上一层都没有 tr.py。退回中文原文，带参数照 format，不崩。"""
        with tempfile.TemporaryDirectory() as td:
            m = _load(self._stub(os.path.join(td, "solo.py")), "yb_solo_norepo")
            self.assertEqual("你好", m.X); self.assertEqual("带5参数", m.Y)
            self.assertEqual("中文原文", m.T("中文原文"))
            self.assertIs(False, sys.modules["yb_tr:" + os.path.dirname(td)])   # 两层都找过了、没有

    def test_one_level_up_and_loaded_once(self):
        """hooks/ 往一层找到 tr.py；app/ 下和 hooks/ 下两个模块用的是同一份 tr（记在 sys.modules 里，键带目录）。"""
        with tempfile.TemporaryDirectory() as td:
            en_rows = {"你好": "hello", "带{0}参数": "arg {0}"}
            app = self._inst(td, language="en", en_rows=en_rows)
            top = _load(self._stub(os.path.join(app, "mod.py")), "yb_top_mod")
            hook = _load(self._stub(os.path.join(app, "hooks", "guard.py")), "yb_hook_mod")
            for m in (top, hook): self.assertEqual("hello", m.X); self.assertEqual("arg 5", m.Y)
            k = "yb_tr:" + os.path.abspath(app)
            self.assertIn(k, sys.modules); self.assertEqual(os.path.join(app, "tr.py"), sys.modules[k].__file__)
            sys.modules[k].marker = 1
            self.assertEqual("hello", top.T("你好")); self.assertEqual("hello", hook.T("你好"))
            self.assertEqual([k], [x for x in sys.modules if x.startswith("yb_tr:") and x not in self.keys])
            self.assertEqual(1, getattr(sys.modules[k], "marker", None))   # 没有重新载入

    def test_two_instances_two_tables(self):
        """一个进程里载多个实例：各查各的词表，互不串。"""
        rows = []
        for i in (1, 2):
            with tempfile.TemporaryDirectory() as td:
                app = self._inst(td, language="en", en_rows={"你好": "hello " + str(i)})
                rows.append(_load(self._stub(os.path.join(app, "mod.py")), "yb_inst_mod" + str(i)))
        self.assertEqual(["hello 1", "hello 2"], [m.X for m in rows])

    def test_zh_instance_without_table(self):
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, language="zh")
            m = _load(self._stub(os.path.join(app, "mod.py")), "yb_zh_mod")
            self.assertEqual("你好", m.X); self.assertEqual("带5参数", m.Y)

    def test_broken_tr_not_cached(self):
        """tr.py 在却载不起来：照实报错，不把半截模块记进 sys.modules；修好后下一次调用就恢复。"""
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, tr_src="def broken(:\n")
            m = _load(self._stub(os.path.join(app, "mod.py"), src='def f():\n    return "你好"\n'), "yb_broken_mod")
            with self.assertRaises(SyntaxError): m.f()
            self.assertNotIn("yb_tr:" + os.path.abspath(app), sys.modules)
            with open(os.path.join(app, "tr.py"), "w", encoding="utf-8") as f: f.write(open(os.path.join(ROOT, "app", "tr.py"), encoding="utf-8").read())
            self.assertEqual("你好", m.f())


if __name__ == "__main__":
    unittest.main()
