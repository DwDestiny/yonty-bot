"""批准命令文案棘轮：人最后看到的输出里，有权限请求待批时只许出现 /allow pN。

Input:  app/i18n.py 运行时拼好的文案表、渲染出来的帮助和 /task 输出、app/rules/*.md 原文
Output: unittest 结果
Pos:    tests/ 下的输出棘轮，不连任何服务。扫的是渲染结果，不看源码字符串长什么样：拆开拼、加号拼、写进非 .py 模板都一样被抓。
        /allow、/deny、/approve、/schedule approve 这类命令仍只许由 app/present.py 的 approval_cmd 拼
"""
import importlib.util
import re
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bases import repo_files  # noqa: E402
CMD = re.compile(r"/(?:approve|reject)\b|/schedule\s+approve\b|sched\s+--do\s+approve\b", re.I)


def load_i18n():
    spec = importlib.util.spec_from_file_location("approval_i18n_" + uuid.uuid4().hex[:8], APP / "i18n.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values(): yield from strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x: yield from strings(v)


def hits(text, where, out):
    for m in CMD.finditer(text or ""):
        line = (text or "")[:m.start()].count("\n") + 1
        out.append(f"{where}:{line}: {m.group(0)}")
    return out


def template_hits():
    """i18n 运行时文案表里的旧批准入口。模块加载后取值，字符串是不是拼接出来的不影响结果。"""
    out = []
    for key, row in load_i18n().TEXT.items():
        for lang, text in row.items():
            hits(text, f"app/i18n.py TEXT[{key}][{lang}]", out)
    return out


def rules_hits():
    out = []
    for p in (x for x in repo_files('app/rules') if x.parent in (APP / 'rules', APP / 'rules' / 'en') and x.suffix == '.md'):   # 中文原件和 en/ 里的英文版都扫
        hits(p.read_text(encoding="utf-8"), p.relative_to(ROOT).as_posix(), out)
    return out


def rendered_hits(case):
    """真的渲染出来的帮助、/schedule 用法和带 pN 的 /task。实例和 IM 都是测试夹具，不连外部服务。"""
    sys.path.insert(0, str(ROOT / "tests"))
    import test_accept_flow as A  # noqa: PLC0415

    e = A.Inst(case)
    ev, out = e.ev("/help"), []
    for owner in (True, False):
        hits(e.b.help_text(ev, owner), f"help first owner={owner}", out)
        hits(e.b.help_text(ev, owner, "all"), f"help all owner={owner}", out)
    hits(e.b.sch.usage(e.t._me()), "schedule usage", out)
    t = e.task(owner=False, status="pending", perm="p99")
    for owner in (True, False):
        hits(e.b.task_detail(e.t.load(t["id"]), owner), f"task detail pending p99 owner={owner}", out)
    return out


class ApprovalCopyRatchet(unittest.TestCase):
    def test_scanner_sees_old_approval_entries(self):
        out = []
        hits("回 /approve p1，别回 /allow p1", "x", out)
        hits("tasks.py sched --do approve --ref proj#S1", "y", out)
        self.assertEqual(len(out), 2)

    def test_approval_commands_in_copy_are_built_by_one_function(self):
        out = template_hits() + rules_hits() + rendered_hits(self)
        self.assertEqual(out, [], "渲染出的帮助、回执模板和 app/rules 里不能出现旧批准入口；有待批 pN 的场景只许写 /allow pN\n" + "\n".join(out[:30]))


if __name__ == "__main__":
    unittest.main()
