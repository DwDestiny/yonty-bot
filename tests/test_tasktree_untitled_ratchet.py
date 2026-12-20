"""任务树空标题棘轮：untitled=True 只许登记过的三处入口写。

Input:  app/ 下 Python 源码文本
Output: unittest 结果
Pos:    tests/ 下的静态棘轮。MR1 只允许：直达建根的需求根、根下新起的工作节点、inbox_rescue 续办轮；
        服务不得用空标题绕过 check_title，其它入口必须给一句话目标
"""
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402
PAT = re.compile(r'(?:"untitled"\s*:\s*True|untitled"\]\s*=\s*True)')
ALLOWED = {
    ("app/tasks_tree_core.py", "create_need_root"),
    ("app/members_mailbox.py", "deliver"),
    ("app/tasks_team_ops.py", "inbox_rescue"),
}


def func_of(text, pos):
    """源码位置所在的顶层函数名；没有就拿模块级。棘轮只看登记处，不做完整语义分析。"""
    hits = list(re.finditer(r"(?m)^def ([A-Za-z_][A-Za-z0-9_]*)\(", text[:pos]))
    return hits[-1].group(1) if hits else "<module>"


def writes():
    out = []
    for p in repo_files("app/*.py"):
        rel = p.relative_to(ROOT).as_posix()
        text = p.read_text(encoding="utf-8")
        for m in PAT.finditer(text):
            line = text[:m.start()].count("\n") + 1
            out.append((rel, func_of(text, m.start()), line))
    return out


class UntitledRatchet(unittest.TestCase):
    def test_scanner_sees_registered_shape(self):
        self.assertTrue(PAT.search('x = {"untitled": True}'))
        self.assertTrue(PAT.search('fields["untitled"] = True'))

    def test_untitlted_true_write_sites_are_exactly_registered(self):
        got = {(rel, fn) for rel, fn, _line in writes()}
        self.assertEqual(got, ALLOWED, "untitled=True 的写入处必须正好是三处登记入口；新增空标题入口要先改任务树约定\n" + "\n".join(f"{r}:{fn}:{ln}" for r, fn, ln in writes()))


if __name__ == "__main__":
    unittest.main()
