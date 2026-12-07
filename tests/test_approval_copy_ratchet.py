"""批准命令文案棘轮：/allow、/deny 这类给人看的命令只能由 present.approval_cmd 拼。

Input:  app/**/*.py 的 AST
Output: unittest 结果
Pos:    tests/ 下的静态结构测试，不连任何服务。正则、解析器和文档字符串里的命令不是文案，不扫；
        人可见的命令串若散在各处手写，这里直接红。修法和唯一入口：app/present.py 的 approval_cmd
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
ENTRY = APP / "present.py"
CMD = re.compile(r"/(?:allow|always|deny|approve|reject)\b|/schedule\s+approve\b|sched\s+--do\s+approve\b", re.I)
REGEX_CALLS = {"compile", "match", "fullmatch", "search"}


def _docstrings(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def _parents(tree):
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _scope(parents, node):
    while id(node) in parents:
        node = parents[id(node)]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return node.name
    return "<module>"


def _regex_pattern(parents, node):
    """这个字符串是不是 re.compile/re.match/search/fullmatch 第一个参数里的正则片段。"""
    child = node
    while id(child) in parents:
        parent = parents[id(child)]
        if isinstance(parent, ast.Call):
            fn = parent.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            if name in REGEX_CALLS and parent.args and child is parent.args[0]:
                return True
        child = parent
    return False


def scan_source(src, path):
    """返回 [(行, 函数, 文字)]：不是入口函数、也不是正则/文档字符串的批准命令文案。"""
    tree = ast.parse(src)
    parents, docs, out = _parents(tree), _docstrings(tree), []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and CMD.search(node.value)):
            continue
        if id(node) in docs or _regex_pattern(parents, node):
            continue
        scope = _scope(parents, node)
        if path == ENTRY and scope == "approval_cmd":
            continue
        out.append((node.lineno, scope, node.value[:120]))
    return out


def scan_app():
    out = []
    for path in sorted(APP.rglob("*.py")):
        for line, scope, text in scan_source(path.read_text(encoding="utf-8"), path):
            out.append(f"{path.relative_to(ROOT)}:{line} {scope}: {text}")
    return out


class ApprovalCopyRatchet(unittest.TestCase):
    def test_scanner_sees_copy_but_not_regex_or_docstring(self):
        src = '"""说明 /allow pN"""\nimport re\nre.compile(r"^/(approve|reject)")\nx = "回 /allow p1"\n'
        hits = scan_source(src, APP / "sample.py")
        self.assertEqual([(line, scope) for line, scope, _ in hits], [(4, "<module>")])

    def test_approval_commands_in_copy_are_built_by_one_function(self):
        self.assertEqual(scan_app(), [], "批准、拒绝命令的文案只能由 app/present.py 的 approval_cmd 拼；新位置改走它")


if __name__ == "__main__":
    unittest.main()
