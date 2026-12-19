"""app/texts/ 词表的行为测试：并入 TEXT 后占位符一致、英文不带中文字、实例和钩子沙箱里都读得到；tr.py 是 T 的唯一实现。

Input:  app/i18n.py、app/tr.py、app/texts/*.json、scripts/scaffold.py
Output: unittest 结果
Pos:    英文版第一批（5.8.0）的词表基建验收。占位符一致由显式调用 i18n.validate() 检查（导入时不再自动跑）；这里补英文质量和两处部署形态。
"""
import ast, importlib.util, json, os, re, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import i18n  # noqa: E402
from test_i18n_static import _docstring_constants  # noqa: E402
from bases import repo_files  # noqa: E402

CJK = re.compile(r'[㐀-䶿一-鿿豈-﫿]')


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


class TextsTableTest(unittest.TestCase):
    def test_en_has_no_chinese(self):
        """texts/ 词表英文行一个中文字都不许有：行式文件（{zh,en} 行）查 TEXT 里的英文；en.json 是 tr.py 的平表（中文原文 -> 英文），直接查值。内置 TEXT 里别的批次文件的存量不在这一批的范围。"""
        d = os.path.join(ROOT, "app", "texts")
        bad = []
        for name in os.listdir(d):
            if not name.endswith(".json"): continue
            rows = json.load(open(os.path.join(d, name), encoding="utf-8"))
            if name == "en.json":   # tr.py 平表：键是中文原文，值是英文；协议词在英文实例里就是英文写法（english-e）
                bad += [k for k, v in rows.items() if isinstance(v, str) and CJK.search(v)]
            else:
                bad += [k for k in rows if k in i18n.TEXT and CJK.search(i18n.TEXT[k]["en"])]
        self.assertEqual([], bad)

    def test_placeholders_match(self):
        """中英命名占位符一致（显式调用 validate() 时拦；这里再钉一条显式行为断言）。"""
        bad = []
        for k, row in i18n.TEXT.items():
            if i18n._fields(row["zh"]) != i18n._fields(row["en"]): bad.append(k)
        self.assertEqual([], bad)

    def test_texts_files_shape(self):
        """texts/*.json 每个文件最外层是对象：行式词表的值是 zh/en 两个字符串；en.json 是 tr.py 的平表，值是英文字符串。"""
        d = os.path.join(ROOT, "app", "texts")
        names = sorted(x for x in os.listdir(d) if x.endswith(".json"))
        self.assertTrue(names, "texts/ 下要有词表文件")
        for name in names:
            with open(os.path.join(d, name), encoding="utf-8") as f: rows = json.load(f)
            for k, row in rows.items():
                if name == "en.json":
                    self.assertIsInstance(row, str, f"{name}:{k} 平表的值是英文字符串")
                else:
                    self.assertEqual({"zh", "en"}, set(row), f"{name}:{k}")

    def test_duplicate_key_raises(self):
        """键重了当场报错：造一个和内置 TEXT 撞键的 texts 目录，加载 i18n 要抛。"""
        with tempfile.TemporaryDirectory() as td:
            for name in ("i18n.py",):
                with open(os.path.join(td, name), "w", encoding="utf-8") as f:
                    f.write(open(os.path.join(ROOT, "app", name), encoding="utf-8").read())
            os.mkdir(os.path.join(td, "texts"))
            dup = next(iter(i18n.TEXT))
            with open(os.path.join(td, "texts", "x.json"), "w", encoding="utf-8") as f:
                json.dump({dup: {"zh": "x", "en": "y"}}, f)
            with self.assertRaises(ValueError):
                _load(os.path.join(td, "i18n.py"), "yb_i18n_dup_test")

    def test_missing_texts_dir_falls_back(self):
        """texts 目录不在（钩子沙箱、升级中的老实例）：i18n 照常加载，内置词表可用，不崩。"""
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "i18n.py"), "w", encoding="utf-8") as f:
                f.write(open(os.path.join(ROOT, "app", "i18n.py"), encoding="utf-8").read())
            m = _load(os.path.join(td, "i18n.py"), "yb_i18n_fallback_test")
            self.assertTrue(m.tr("zh", dup_key_probe()))


def dup_key_probe():
    """取第一条不带参数的文案：带 {参数} 的无参调用会缺参数报错，跟这里要测的回退无关。"""
    return next(k for k, v in i18n.TEXT.items() if "{" not in v.get("zh", ""))


class EnglishOutputTest(unittest.TestCase):
    """语言 en 时抽 10 处真实输出不含中文：权限请求、拦截说明、资源状态、更新提醒、设备报错等。"""

    SAMPLES = [
        ("outbox.parse.line_too_long", {}),
        ("outbox.parse.not_json", {}),
        ("outbox.parse.field_string", {"field": "op"}),
        ("upgrade.no_source", {}),
        ("upgrade.repo_dirty", {"src": "/x"}),
        ("upgrade.diverged", {}),
        ("upgrade.wait_timeout", {}),
        ("devices.redline_claude", {"name": "dev1"}),
        ("devices.redline_dynamic", {"name": "dev1"}),
        ("devices.busy_queue", {"name": "dev1", "label": "x", "n": 2}),
        ("devices.chat_cap", {"calls": 30, "mins": 3}),
        ("devices.free_notice", {"name": "dev1"}),
    ]

    def test_ten_real_outputs_have_no_chinese(self):
        for key, kw in self.SAMPLES:
            out = i18n.tr("en", key, **kw)
            self.assertFalse(CJK.search(out), f"{key}: {out}")

    def test_zh_unchanged_shape(self):
        """中文行还是中文（抽几条新词表）。"""
        for key, kw in self.SAMPLES[:4]:
            self.assertTrue(CJK.search(i18n.tr("zh", key, **kw)), key)

    def test_english_retro_counts_follow_the_number(self):
        """/retro 的英文复盘：结束 1 件写 “1 task”，2 件写 “2 tasks”；轮数、次数同理（验收 acc-trialux2 抓到 “1 tasks”）。"""
        one = i18n.tr("en", "retro.head", n=1, days=7, clean=1, failed=0, redo=1, next=1, cost="0.1")
        self.assertIn("1 task ended", one)
        self.assertIn("1 rework round ", one)
        self.assertNotIn("1 tasks", one)
        two = i18n.tr("en", "retro.head", n=2, days=7, clean=2, failed=0, redo=2, next=2, cost="0.1")
        self.assertIn("2 tasks ended", two)
        self.assertEqual(i18n.tr("en", "retro.note.failed", n=1), "1 task did not succeed; check why they failed first.")

    def test_english_count_sentences_use_singular_for_one(self):
        """带次数占位符的英文句子：1 次写 “1 time”，3 次写 “3 times”，不出 “1 times”。"""
        one = i18n.tr("en", "devices.chat_cap", calls=1, mins=1)
        self.assertIn("at most 1 time and 1 minute", one)
        self.assertNotIn("1 times", one)
        self.assertIn("at most 3 times and 5 minutes", i18n.tr("en", "devices.chat_cap", calls=3, mins=5))
        self.assertIn("only 1 task,", i18n.tr("en", "retro.note.clean_few", n=1))

    def test_english_counted_plurals_and_quotes_are_cleaned(self):
        """英文输出里带数量的词按数量落地，数量和名词之间隔着修饰词也一样；弯引号统一成直引号。中文输出一个字不变。"""
        key = "test.t14.plural"
        i18n.TEXT[key] = {"zh": "{n} 个任务", "en": "{n} more running task|tasks with “curly” and ‘bent’ quotes"}
        self.addCleanup(i18n.TEXT.pop, key, None)
        self.assertEqual(i18n.tr("en", key, n=1), '1 more running task with "curly" and \'bent\' quotes')
        self.assertEqual(i18n.tr("en", key, n=2), '2 more running tasks with "curly" and \'bent\' quotes')
        self.assertEqual(i18n.tr("zh", key, n=1), "1 个任务")


class ScaffoldCarriesTextsTest(unittest.TestCase):
    def test_manifest_and_locked(self):
        """共享清单和脚手架锁定清单都带 texts，实例里能读到。"""
        man = open(os.path.join(ROOT, "scripts", "scaffold_manifest.py"), encoding="utf-8").read()
        self.assertIn('"texts"', man)
        scaf = open(os.path.join(ROOT, "scripts", "scaffold.py"), encoding="utf-8").read()
        self.assertIn('"texts/**"', scaf)

    def test_scaffolded_instance_reads_texts(self):
        """照共享清单摆出的实例形态（i18n.py 和 texts/ 并排）：按路径加载能读到 texts 里的键。"""
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "i18n.py"), "w", encoding="utf-8") as f:
                f.write(open(os.path.join(ROOT, "app", "i18n.py"), encoding="utf-8").read())
            os.mkdir(os.path.join(td, "texts"))
            for p in repo_files('app/texts'):
                with open(p, encoding="utf-8") as src, \
                     open(os.path.join(td, "texts", p.name), "w", encoding="utf-8") as dst:
                    dst.write(src.read())
            m = _load(os.path.join(td, "i18n.py"), "yb_i18n_inst_test")
            self.assertEqual(m.tr("en", "outbox.parse.not_json"), "not JSON")
            self.assertIn("装", m.tr("zh", "upgrade.dep_item", cmd="c", why="w", install="i"))


class TWrapperInstanceTest(unittest.TestCase):
    """英文实例：假 en.json 取得到英文、缺的退回中文、钩子沙箱（单文件、旁边没 tr.py）也取得到/不崩。"""

    def _make(self, td, en_rows, language):
        for name in ("i18n.py", "tr.py"):   # 实例形态照共享清单：i18n.py 和 tr.py 并排
            with open(os.path.join(ROOT, "app", name), encoding="utf-8") as f: src = f.read()
            open(os.path.join(td, name), "w", encoding="utf-8").write(src)
        os.makedirs(os.path.join(td, "texts"), exist_ok=True)
        with open(os.path.join(td, "texts", "en.json"), "w", encoding="utf-8") as f: json.dump(en_rows, f, ensure_ascii=False)
        with open(os.path.join(td, "config.json"), "w", encoding="utf-8") as f: json.dump({"language": language}, f)

    def test_en_lookup_and_fallback(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            self._make(td, {"中文句子": "English sentence", "带{0}参数": "with {0} param"}, "en")
            m = _load(os.path.join(td, "i18n.py"), "yb_en_inst_test")
            self.assertEqual("English sentence", m.T("中文句子"))
            self.assertEqual("with 7 param", m.T("带{0}参数", 7))
            self.assertEqual("没翻过的", m.T("没翻过的"))   # 缺的退回中文

    def test_english_stop_resume_empty_candidates_are_grammatical(self):
        """英文 /stop、/resume 没有可操作任务时的 T 回执：代入 pause/resume 语法正确、句首大写、无中文残留。"""
        with open(os.path.join(ROOT, "app", "texts", "en.json"), encoding="utf-8") as f:
            en_rows = json.load(f)
        with tempfile.TemporaryDirectory() as td:
            self._make(td, en_rows, "en")
            m = _load(os.path.join(td, "i18n.py"), "yb_en_stop_resume_empty_test")
            for verb in ("pause", "resume"):
                with self.subTest(verb=verb):
                    out = m.T("现在没有可以{0}的任务。", verb)
                    self.assertEqual(f"There are currently no tasks to {verb}.", out)
                    self.assertRegex(out, r"^[A-Z]")
                    self.assertFalse(CJK.search(out), out)

    def test_zh_byte_identical(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            self._make(td, {"中文句子": "English sentence"}, "zh")
            m = _load(os.path.join(td, "i18n.py"), "yb_zh_inst_test")
            self.assertEqual("中文句子", m.T("中文句子"))
            self.assertEqual("带{0}参数".format(9), m.T("带{0}参数", 9))

    def test_hook_sandbox_single_file(self):
        """钩子沙箱形态：单文件拷出、旁边没 i18n.py：注入的 T 助手退回中文原文不崩。"""
        import tempfile
        src = open(os.path.join(ROOT, "app", "decide.py"), encoding="utf-8").read()
        if "def T(zh, *args)" not in src: self.skipTest("decide 未注入助手")
        with tempfile.TemporaryDirectory() as td:
            solo = os.path.join(td, "decide_solo.py")
            open(solo, "w", encoding="utf-8").write(src)
            m = _load(solo, "yb_outbox_solo_test")
            self.assertEqual("中文原文", m.T("中文原文"))
            self.assertEqual("带5参数", m.T("带{0}参数", 5))


class TrModuleTest(unittest.TestCase):
    """tr.py 是 T 的唯一实现：小、只用标准库、中文实例只读一次 config.json；i18n.T 和它走同一个模块。"""

    def setUp(self):
        self.keys = [k for k in sys.modules if k.startswith("yb_tr:")]

    def tearDown(self):
        for k in list(sys.modules):
            if k.startswith("yb_tr:") and k not in self.keys: del sys.modules[k]

    def _inst(self, td, language=None, en_rows=None, tr=True):
        app = os.path.join(td, "app"); os.makedirs(app)
        if tr:
            with open(os.path.join(ROOT, "app", "tr.py"), encoding="utf-8") as f: src = f.read()
            open(os.path.join(app, "tr.py"), "w", encoding="utf-8").write(src)
        if language is not None:
            with open(os.path.join(app, "config.json"), "w", encoding="utf-8") as f: json.dump({"language": language}, f)
        if en_rows is not None:
            os.makedirs(os.path.join(app, "texts"))
            with open(os.path.join(app, "texts", "en.json"), "w", encoding="utf-8") as f: json.dump(en_rows, f, ensure_ascii=False)
        return app

    def test_tr_small_stdlib_only_no_chinese_literal(self):
        """40 行以内；只 import 标准库；没有中文字面量（机器改写它会让 T 转调自己）。"""
        p = os.path.join(ROOT, "app", "tr.py"); src = open(p, encoding="utf-8").read()
        self.assertLessEqual(len(src.splitlines()), 40)
        tree = ast.parse(src)
        mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertTrue(mods <= {"json", "os", "re"}, mods)
        docs = _docstring_constants(tree)   # docstring 不算字面量
        self.assertEqual([], [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and CJK.search(n.value)])

    def test_zh_instance_reads_only_config(self):
        """中文实例：texts/en.json 是个读不了的目录也照常出中文，词表从头到尾没载（_EN 一直是 None）。"""
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, language="zh", en_rows=None)
            os.makedirs(os.path.join(app, "texts", "en.json"))   # 在却读不了：中文实例不该碰它
            m = _load(os.path.join(app, "tr.py"), "yb_tr_zh_only")
            self.assertEqual("中文原文", m.T("中文原文"))
            self.assertEqual("带5参数", m.T("带{0}参数", 5))
            self.assertIsNone(m._EN[0])

    def test_config_missing_or_broken_is_chinese(self):
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td)
            self.assertEqual("中文", _load(os.path.join(app, "tr.py"), "yb_tr_nocfg").T("中文"))
            with open(os.path.join(app, "config.json"), "w", encoding="utf-8") as f: f.write("{ 坏掉的")
            os.mkdir(os.path.join(app, "x"))   # 换个加载名，避开上一份的缓存
            self.assertEqual("中文", _load(os.path.join(app, "tr.py"), "yb_tr_badcfg").T("中文"))

    def _env_cfg(self, path, language):
        """在环境里放一份别的目录的 config.json（FCB_CONFIG），测完撤掉。"""
        old = os.environ.get("FCB_CONFIG")
        self.addCleanup(lambda: os.environ.__setitem__("FCB_CONFIG", old) if old else os.environ.pop("FCB_CONFIG", None))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if language is not None:
            with open(path, "w", encoding="utf-8") as f: json.dump({"language": language}, f)
        os.environ["FCB_CONFIG"] = path

    def test_no_config_beside_tr_reads_the_fcb_config_env(self):
        """同目录没有 config.json（模块按真实路径从 releases/ 里加载，实例的配置只在软链那一头）：读环境变量 FCB_CONFIG 指的那份认语言，词表还是读同目录的 texts/en.json。
        英文实例里 private_guard 经 wfpath 出的文案以前在这里退回中文。FCB_CONFIG 读不了或没设，照旧中文。"""
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, en_rows={"中文句子": "English sentence"})   # 同目录不放 config.json
            self._env_cfg(os.path.join(td, "inst", "config.json"), "en")
            self.assertEqual("English sentence", _load(os.path.join(app, "tr.py"), "yb_tr_envcfg_en").T("中文句子"))
            with open(os.environ["FCB_CONFIG"], "w", encoding="utf-8") as f: f.write("{ 坏掉的")
            self.assertEqual("中文句子", _load(os.path.join(app, "tr.py"), "yb_tr_envcfg_bad").T("中文句子"))
            os.environ.pop("FCB_CONFIG")
            self.assertEqual("中文句子", _load(os.path.join(app, "tr.py"), "yb_tr_envcfg_none").T("中文句子"))

    def test_config_beside_tr_wins_over_the_fcb_config_env(self):
        """同目录有 config.json 就以它为准：一个进程里载着几份实例时，环境里别的实例的 FCB_CONFIG 不能把这些实例的语言带偏。"""
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, language="zh", en_rows={"中文句子": "English sentence"})
            self._env_cfg(os.path.join(td, "other", "config.json"), "en")
            self.assertEqual("中文句子", _load(os.path.join(app, "tr.py"), "yb_tr_owncfg_wins").T("中文句子"))

    def test_en_lookup_fallback_and_broken_table_raises(self):
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, language="en", en_rows={"中文句子": "English sentence", "带{0}参数": "with {0} param", "空的": "", "{0}个任务": "{0} more running task|tasks", "弯引号": "“curly” and ‘bent’"})
            m = _load(os.path.join(app, "tr.py"), "yb_tr_en")
            self.assertEqual("English sentence", m.T("中文句子"))
            self.assertEqual("with 7 param", m.T("带{0}参数", 7))
            self.assertEqual("1 more running task", m.T("{0}个任务", 1))
            self.assertEqual("2 more running tasks", m.T("{0}个任务", 2))
            self.assertEqual('"curly" and \'bent\'', m.T("弯引号"))
            self.assertEqual("没翻过的", m.T("没翻过的"))   # 缺的退回中文
            self.assertEqual("空的", m.T("空的"))            # 英文是空串也退回中文
        with tempfile.TemporaryDirectory() as td:
            app = self._inst(td, language="en")
            os.makedirs(os.path.join(app, "texts"))
            with open(os.path.join(app, "texts", "en.json"), "w", encoding="utf-8") as f: f.write("[1, 2]")
            m = _load(os.path.join(app, "tr.py"), "yb_tr_badtable")
            with self.assertRaises(ValueError): m.T("中文")

    def test_i18n_T_goes_through_same_tr(self):
        """i18n.T 转调 tr.T：结果一致，走的是按目录记在 sys.modules 里的那一份。"""
        with tempfile.TemporaryDirectory() as td:
            for name in ("i18n.py", "tr.py"):
                with open(os.path.join(ROOT, "app", name), encoding="utf-8") as f: src = f.read()
                open(os.path.join(td, name), "w", encoding="utf-8").write(src)
            with open(os.path.join(td, "config.json"), "w", encoding="utf-8") as f: json.dump({"language": "en"}, f)
            os.makedirs(os.path.join(td, "texts"))
            with open(os.path.join(td, "texts", "en.json"), "w", encoding="utf-8") as f: json.dump({"中文句子": "English sentence"}, f, ensure_ascii=False)
            m = _load(os.path.join(td, "i18n.py"), "yb_i18n_delegates")
            self.assertEqual("English sentence", m.T("中文句子"))
            k = "yb_tr:" + os.path.abspath(td)
            self.assertIn(k, sys.modules)
            self.assertEqual("English sentence", sys.modules[k].T("中文句子"))
            sys.modules[k].marker = 1
            m.T("中文句子")
            self.assertEqual(1, getattr(sys.modules[k], "marker", None))


if __name__ == "__main__":
    unittest.main()
