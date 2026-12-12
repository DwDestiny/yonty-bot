"""斜杠命令登记表棘轮：app/ 里所有按 id 用登记表的调用，id 必须真的登记过。

背景：slash_matches(text, "未登记id") 运行期 KeyError，分发整条炸掉，每句话都回"服务内部出错了"。
运行期查不到 id 也不许炸：slash_registry.matches 记日志、当没匹配（行为测试在第一条）。
静态扫描用 AST 收三种用法：直接常量参数（slash_matches/slash_token/slash_exact/slash_default）、
COMMAND_REGISTRY[常量] 下标、推导式里 for x in (常量元组) 配合变量用法的元组成员。
"""
import ast
import glob
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import slash_registry  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
LOOKUP_FUNCS = {"slash_matches", "matches", "slash_token", "slash_exact", "slash_default"}


def lookup_call(node):
    """这个 Call 是不是按 id 取登记表/认命令；返回 id 参数节点或 None。"""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
    if name not in LOOKUP_FUNCS or not node.args: return None
    if name == "matches" and isinstance(f, ast.Name): return None   # 别处的同名裸函数不算；登记表用法都经模块或 br. 调
    return node.args[1] if name in ("slash_matches", "matches") and len(node.args) > 1 else (node.args[0] if name in ("slash_token", "slash_exact", "slash_default") else None)


def ids_in_file(path):
    """一个文件里所有当 id 用的常量串。"""
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    out = []

    def const_str(n):
        return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            arg = lookup_call(node)
            if arg is not None:
                v = const_str(arg)
                if v: out.append((node.lineno, v))
        if isinstance(node, ast.Subscript):
            base = node.value
            if isinstance(base, ast.Name) and base.id == "COMMAND_REGISTRY" or isinstance(base, ast.Attribute) and base.attr == "COMMAND_REGISTRY":
                v = const_str(node.slice)
                if v: out.append((node.lineno, v))
    # 推导式：any/all(sum) 里 for c in ("a", "b") 的元组成员——元素里用了上面的调用或下标
    for node in ast.walk(tree):
        if isinstance(node, ast.GeneratorExp):
            uses_lookup = any(
                (isinstance(x, ast.Call) and lookup_call(x) is not None) or
                (isinstance(x, ast.Subscript) and isinstance(x.value, (ast.Name, ast.Attribute)) and getattr(x.value, "id", getattr(x.value, "attr", "")) == "COMMAND_REGISTRY")
                for x in ast.walk(node.elt))
            if not uses_lookup: continue
            for gen in node.generators:
                if isinstance(gen.iter, (ast.Tuple, ast.List)):
                    for elt in gen.iter.elts:
                        v = const_str(elt)
                        if v: out.append((node.lineno, v))
    return out


class StaticScan(unittest.TestCase):
    def test_every_lookup_id_is_registered(self):
        bad = []
        for path in sorted(glob.glob(os.path.join(APP, "*.py"))):
            if path.endswith("slash_registry.py"): continue
            for ln, cid in ids_in_file(path):
                if cid not in slash_registry.COMMAND_REGISTRY:
                    bad.append("%s:%s %r 不在登记表" % (os.path.basename(path), ln, cid))
        self.assertEqual([], bad)


class RuntimeNoBlowup(unittest.TestCase):
    def test_unregistered_id_is_a_miss_not_an_exception(self):
        with self.assertLogs("slash_registry", level="WARNING"):
            self.assertFalse(slash_registry.matches("未登记id 参数", "没这条命令"))
        self.assertFalse(slash_registry.matches("/status", "没这条命令"))

    def test_registered_id_still_matches(self):
        self.assertTrue(slash_registry.matches("/status", "status"))
        self.assertFalse(slash_registry.matches("/statusx", "status"))


if __name__ == "__main__":
    unittest.main()
