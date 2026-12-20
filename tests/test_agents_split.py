"""agents 扁平拆分守卫：门面 app/agents.py + 11 个同级 agents_*.py 部件不超过 600 行、无循环导入、__all__ 绑定与 ag. 穿透、monkeypatch 穿透。

Input:  仓库 app/agents.py 与 11 个 app/agents_*.py 源码；importlib 加载门面后的模块对象
Output: unittest 结果
Pos:    tests/ 下的架构与兼容回归测试；复用 test_split_modules.SplitTest.check 与 deep_chains，不联网、不起真智能体
"""
import ast
import builtins
import dis
import importlib.util
import json
import os
import sys
import tempfile
import threading
import types
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
PARTS = (
    "agents_claude.py", "agents_agy_core.py", "agents_agy_svc.py", "agents_agy_acp.py", "agents_agy_cls.py",
    "agents_pi_guard.py", "agents_devin_acp.py", "agents_devin_cloud.py", "agents_discover.py", "agents_avail.py",
    "agents_routing.py",
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_split_modules as _tsm  # noqa: E402
from bases import repo_files  # noqa: E402


class AgentsSplitTest(unittest.TestCase):
    def setUp(self):
        name = "yb_agents_split_" + uuid.uuid4().hex[:8]
        spec = importlib.util.spec_from_file_location(name, APP / "agents.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_agents_parts(self):
        files = sorted(p.name for p in repo_files('app') if p.parent == APP and p.name.startswith('agents') and p.name.endswith('.py'))
        self.assertEqual(files, ['agents.py', *sorted(PARTS)])
        for name in files:
            path = APP / name
            text = path.read_text(encoding='utf-8')
            self.assertLessEqual(len(text.splitlines()), 600, f"{name} 超过 600 行")
            if name != 'agents.py':
                tree = ast.parse(text, str(path))
                doc = ast.get_docstring(tree) or ''
                for label in ('Input:', 'Output:', 'Pos:'):
                    self.assertIn(label, doc, f"{name} 缺 L3 {label} 文件头")
                # 部件不 import 门面或别的部件（不存在环），只经 ag. 访问门面全局名字
                for n in ast.walk(tree):
                    if isinstance(n, ast.Import):
                        for a in n.names:
                            self.assertFalse(a.name == 'agents' or a.name.startswith('agents_'), f"{name} 导入了 {a.name}")
                    elif isinstance(n, ast.ImportFrom):
                        mod = n.module or ''
                        self.assertFalse(mod == 'agents' or mod.startswith('agents_'), f"{name} from {mod} 导入")
                alls = next((n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == '__all__' for t in n.targets)), None)
                self.assertIsNotNone(alls, f"{name} 缺显式 __all__")
                names = ast.literal_eval(alls.value)
                self.assertTrue(names and all(isinstance(x, str) and x for x in names), f"{name} 的 __all__ 不是名字列表")
        # 复用拆分守卫：绑回门面的名字、__all__、LOAD_GLOBAL 只经 ag.、ag.X 在门面里真的存在
        checker = _tsm.SplitTest('test_bridge_parts')
        checker.check(self.mod, 'ag', list(PARTS))
        # 多级跨模块引用（ag.permcaps.native_tool_map 这类）在加载好的实例上逐级都取得到
        bad, seen = [], set()
        g = vars(self.mod)
        groups = [pg for pg, _ in checker.parts(self.mod, 'ag')] + [g]
        for pg in groups:
            fns = [(k, v) for k, v in pg.items() if isinstance(v, types.FunctionType) and v.__globals__ is pg]
            for k, v in pg.items():
                if isinstance(v, type):
                    fns += [(k + '.' + a, f) for a, f in vars(v).items() if isinstance(f, types.FunctionType) and f.__globals__ is pg]
            for k, fn in fns:
                for co in _tsm.codes(fn.__code__):
                    for chain in _tsm.deep_chains(co, (('LOAD_GLOBAL', 'ag'),)):
                        seen.add('.'.join(chain))
                        v = self.mod
                        for part in chain:
                            try:
                                v = getattr(v, part)
                            except AttributeError as e:
                                bad.append(f"{os.path.basename(pg.get('__file__') or '?')}:{k}: ag.{'.'.join(chain)} 运行时取不到（{e}）")
                                break
                            if v is None or isinstance(v, threading.local):
                                break
        self.assertEqual([], bad)
        self.assertGreater(len(seen), 20, '扫到的 ag. 多级引用少得不对：扫描本身失效了')
        self.assertIn('permcaps.capability_of', seen)

    def test_no_duplicate_top_level_definitions(self):
        """每个文件内不得有同名顶层 def/class（同名后一个覆盖前一个，如 pi_launch_tools），跨部件 __all__ 导出名也不得重复。"""
        for path in [APP / 'agents.py'] + [APP / name for name in PARTS]:
            tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
            names = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
            dupes = sorted({name for name in names if names.count(name) > 1})
            self.assertEqual([], dupes, f"{path.name} 有同名顶层定义：{dupes}")
        seen = {}
        for name in PARTS:
            tree = ast.parse((APP / name).read_text(encoding='utf-8'), name)
            alls = next(n for n in tree.body if isinstance(n, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == '__all__' for t in n.targets))
            for exported in ast.literal_eval(alls.value):
                self.assertNotIn(exported, seen, f"{name} 与 {seen.get(exported)} 重复导出 {exported}")
                seen[exported] = name

    def test_pi_launch_tools_with_non_default_scope(self):
        """带非默认 scope 的 Pi.launch_tools 走类方法和模块级 pi_launch_tools 时互不遮蔽，按范围只给 bash/read。"""
        sc = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "agents-split-pi-scope",
              "read": ["/tmp/repo"], "actions": [], "devices": [], "mcp": [], "profile": "scoped",
              "caps": ["fs.read.file", "shell.exec"], "tools": []}
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "scope.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(sc, f)
            self.assertEqual(self.mod.pi_launch_tools(sc), ["bash", "read"])
            got = self.mod.Pi().launch_tools({"scope": path})
            self.assertEqual(got, ["bash", "read"])

    def test_patch_on_owner_reaches_parts(self):
        # 函数替换：_merge_aliases 在 agents_agy_core.py 里，经 ag._same_json_value 现取门面的实现
        m = self.mod
        self.assertEqual(m._merge_aliases({'a': 1, 'b': 2}, {'a': 'x', 'b': 'x'}), ({'x': 1}, ['x']))
        orig = m._same_json_value
        m._same_json_value = lambda a, b: True
        try:
            self.assertEqual(m._merge_aliases({'a': 1, 'b': 2}, {'a': 'x', 'b': 'x'}), ({'x': 1}, []))
        finally:
            m._same_json_value = orig
        # 常量替换：_agy_keymap 在 agents_agy_core.py 里，经 ag.AGY_PATH_KEYS 现取门面绑定
        old = m.AGY_PATH_KEYS
        m.AGY_PATH_KEYS = ('WeirdPath',)
        try:
            self.assertEqual(m._agy_keymap('Read').get('WeirdPath'), 'file_path')
        finally:
            m.AGY_PATH_KEYS = old


if __name__ == '__main__':
    unittest.main()
