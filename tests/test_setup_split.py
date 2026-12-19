"""安装向导拆分守约定：门面 + 5 个 setup_*.py 部件不超过行数上限、无循环导入、导出绑定回门面且 monkeypatch 穿透。

Input:  scripts/setup.py 与 scripts/setup_*.py；临时目录用来验证凭据写入的模块替换
Output: unittest 结果
Pos:    tests/ 下的架构与兼容回归测试；不联网、不起真智能体、不连真 IM
"""
import ast
import importlib.util
import os
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
PARTS = ("setup_answers.py", "setup_im_probe.py", "setup_steps.py", "setup_apply.py", "setup_checks.py")
ALL_FILES = ("setup.py",) + PARTS


class SetupSplitTest(unittest.TestCase):
    def _load_setup(self):
        sp = importlib.util.spec_from_file_location("yb_setup_split_test", SCRIPTS / "setup.py")
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        return mod

    def test_line_limits_and_no_cycles(self):
        for name in ALL_FILES:
            path = SCRIPTS / name
            self.assertTrue(path.is_file(), f"缺文件：{path}")
            text = path.read_text(encoding="utf-8")
            line_count = len(text.splitlines())
            self.assertLessEqual(line_count, 600, f"{name} 有 {line_count} 行，超过 600 行硬上限")
            doc = ast.get_docstring(ast.parse(text)) or ""
            for label in ("Input:", "Output:", "Pos:"):
                self.assertIn(label, doc, f"{name} 缺 L3 {label} 文件头")
        # setup_*.py 不 import setup，也不互相 import（因此不存在环）
        names = {Path(n).stem for n in ALL_FILES}
        graph = {}
        for name in ALL_FILES:
            tree = ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))
            targets = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        first = alias.name.split(".")[0]
                        targets.add(first)
                        if first == "setup" or first.startswith("setup_"):
                            self.fail(f"{name} 直接 import 了 {alias.name}，应只经 su 取门面名字")
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    if node.level:
                        self.fail(f"{name} 用了相对导入，不能靠 sys.path 找部件")
                    targets.add(mod)
                    if mod == "setup" or mod.startswith("setup_"):
                        self.fail(f"{name} 直接 from {node.module} import，应只经 su 取门面名字")
            graph[name] = {t + ".py" for t in targets if t + ".py" in names and t != Path(name).stem}
        visiting, done = set(), set()

        def visit(node):
            if node in done:
                return
            self.assertNotIn(node, visiting, f"setup 部件导入成环：{node}")
            visiting.add(node)
            for nxt in graph.get(node, ()):
                visit(nxt)
            visiting.remove(node)
            done.add(node)

        for name in ALL_FILES:
            visit(name)

    def test_exports_and_monkeypatch_passthrough(self):
        S = self._load_setup()
        owner = vars(S)
        for fname in PARTS:
            globs = None
            for value in owner.values():
                g = getattr(value, "__globals__", None)
                if g and "su" in g and os.path.basename(g.get("__file__", "")) == fname:
                    globs = g
                    break
                if isinstance(value, type):
                    for member in vars(value).values():
                        g = getattr(member, "__globals__", None)
                        if g and "su" in g and os.path.basename(g.get("__file__", "")) == fname:
                            globs = g
                            break
                    if globs is not None:
                        break
            self.assertIsNotNone(globs, f"{fname} 没有名字绑回 setup.py")
            self.assertIs(globs["su"]._g, owner, f"{fname} 的 su 应指向 setup.py 门面全局")
            self.assertIn("__all__", globs, f"{fname} 没声明 __all__")
            self.assertTrue(globs["__all__"], f"{fname} 的 __all__ 是空的")
            for name in globs["__all__"]:
                self.assertIn(name, owner, f"{fname}.{name} 没绑回 setup.py")
                self.assertIs(owner[name], globs[name], f"{fname}.{name} 绑回的不是同一个对象")

        # 辅助函数替换：setup.redact 换掉后，拆在 im_probe 里的 validate_wecom 走新实现
        orig_redact = S.redact
        def boom(channel, creds, context):
            raise RuntimeError("validation exploded")
        try:
            S.redact = lambda text, secrets: "PATCHED-REDACT"
            wiz = S.Wizard(answers={}, interactive=False, out=types.SimpleNamespace(write=lambda *a, **k: None),
                           err=types.SimpleNamespace(write=lambda *a, **k: None), env={"HOME": tempfile.gettempdir()})
            try:
                wiz.im_validator = boom
                ok, msg, _extra = wiz.validate_wecom({"bot_id": "b", "bot_secret": "s"})
            finally:
                wiz.close()
            self.assertFalse(ok)
            self.assertEqual(msg, "PATCHED-REDACT")
        finally:
            S.redact = orig_redact

        # 模块引用替换：setup.wfpath 换掉后，拆在 apply 里的 write_credentials_if_changed 用新模块写入
        orig_wfpath = S.wfpath
        calls = []
        fake_wfpath = types.SimpleNamespace(
            write_atomic_under=lambda root, path, text, mode=None: calls.append((root, path, text, mode)))
        try:
            S.wfpath = fake_wfpath
            with tempfile.TemporaryDirectory(prefix="yb-setup-split-") as tmp:
                wiz = S.Wizard(answers={}, interactive=False, out=types.SimpleNamespace(write=lambda *a, **k: None),
                               err=types.SimpleNamespace(write=lambda *a, **k: None), env={"HOME": tmp})
                try:
                    wiz.inst_dir = tmp
                    target = os.path.join(tmp, "state", "feishu-credentials.json")
                    wiz.write_credentials_if_changed(target, {"app_id": "cli_x"})
                finally:
                    wiz.close()
            self.assertEqual(len(calls), 1, "没有经 setup.wfpath 的新模块写入凭据")
            self.assertEqual(calls[0][1], target)
            self.assertEqual(calls[0][3], 0o600)
        finally:
            S.wfpath = orig_wfpath


if __name__ == "__main__":
    unittest.main()
