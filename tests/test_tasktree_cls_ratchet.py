"""收件箱四类棘轮：inbox_add 的调用处传的 cls 正好是登记过的那些，多一处、少一处都红。

Input:  app/ 下 Python 源码（AST：每个 inbox_add(…) 调用的 cls= 实参）
Output: unittest 结果
Pos:    tests/ 下的静态棘轮（任务树 MR2 句 5、contract.frozen.md §2.11）。想新增一个进需求链的调用处，必须同时改这里的登记表；
        cls=材料 只有 grants.py 那一处写得出（授权材料不沿树扩散）
"""
import ast
import os
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

CLASS = (("MATERIAL_CLS", "材料"), ("RECOVERY_CLS", "恢复"), ("INSTRUCTION_CLS", "指令"), ("NEED_CLS", "需求"))
# (文件, 所在函数, 类别) -> 处数。需求、指令两类进需求链；恢复、材料两类只留在那一个任务的收件箱里
ALLOWED = Counter({
    ("app/bridge_commands.py", "task_follow", "需求"): 1,
    ("app/bridge_commands.py", "task_follow_put", "指令+需求"): 1,   # 写收件箱的那一处（约定 2.11 登记的是 task_follow 的第二处）：自己发的记需求；主控替人转的留言（memo）写指令（主幕僚裁定，MR2 审查后 1），
                                                                      # 聊天轮 task_follow、投递轮 relay_followups 都经它写，不另开调用处；kind 是留言，不进 adds
    ("app/bridge_routing.py", "answer", "需求"): 2,
    ("app/members_mailbox.py", "_owner_intent_intercept", "需求"): 1,
    ("app/members_mailbox.py", "deliver", "指令+需求"): 3,   # 主控 handoff 附的协调留言写指令（同上；kind 是留言，不进 adds）
    ("app/bridge_marks.py", "member_instruct", "指令"): 1,
    ("app/bridge_relay.py", "ctl_dispose", "恢复"): 1,
    ("app/bridge_relay.py", "ctl_deps", "恢复"): 1,
    ("app/tasks_lifecycle.py", "pause_one_task", "恢复"): 1,
    ("app/actions.py", "approve", "恢复"): 1,
    ("app/members_widen.py", "resolve_perm_wait", "恢复"): 1,   # 成员加宽申请批了以后给任务留恢复类说明：叫醒等批的任务接着干，和 _ex_fetchrepo 同一类，不进 adds
    ("app/bridge_perms.py", "_perm_recovery_note", "恢复"): 1,   # 项目外仓库批准/拒绝/结果与 schedread 审批结果共用这一处恢复类调用回进任务收件箱：和动作审批结果一样，是叫醒任务接着干的恢复类
    ("app/grants.py", "approve", "材料"): 1,
})
# 不写 cls 的调用处（留言、投递、回报、主控的留言）：不进需求链；多一处、少一处同样要来改这张表。
# 其中 tasks.inbox_rescue 是转移：带着原条目的 cls 照抄，类别看条目自己
NO_CLASS = {
    ("app/bridge_perms.py", "perm_hold"), ("app/bridge_relay.py", "ctl_resume"), ("app/bridge_routing.py", "watch_fire"), ("app/bridge_watch.py", "direct_out"),
    ("app/bridge_watch.py", "not_sent"), ("app/bridge_watch.py", "v2_tick"), ("app/delivery.py", "submit"),
    ("app/grants.py", "approve"), ("app/tasks_team_ops.py", "inbox_rescue"), ("app/tasks_box.py", "_outbox_ack"),
}


def kind_of(expr):
    """cls= 的表达式写得出哪几类：只认协议常量，两类都写得出的按上面的顺序用 + 连起来；别的（空串、变量）算没写。"""
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expr))
    return "+".join(k for w, k in CLASS if w in words)


def calls():
    """每个 inbox_add(…) 调用：(文件, 所在函数, 类别, 行号)。嵌套函数算在最外层顶层函数名下。"""
    out = []
    for p in sorted(repo_files("app/*.py")):
        rel = p.relative_to(ROOT).as_posix()
        text = p.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=rel)
        stack = []
        def walk(node):
            for x in ast.iter_child_nodes(node):
                if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not stack: stack.append(x.name)
                    walk(x)
                    if len(stack) == 1 and stack[0] == x.name: stack.pop()
                    continue
                if isinstance(x, ast.Call) and (x.func.attr if isinstance(x.func, ast.Attribute) else getattr(x.func, "id", "")) == "inbox_add":
                    kw = next((k for k in x.keywords if k.arg == "cls"), None)
                    expr = ast.get_source_segment(text, kw.value) if kw is not None else ""
                    out.append((rel, stack[0] if stack else "<module>", kind_of(expr) if kw is not None else "", x.lineno))
                walk(x)
        walk(tree)
    return out


class ClsRatchet(unittest.TestCase):
    def test_scanner_reads_the_class_of_the_cls_argument(self):
        self.assertEqual(kind_of("tasks.NEED_CLS if br.is_owner(ev) else ''"), "需求")
        self.assertEqual(kind_of("tk.RECOVERY_CLS"), "恢复")
        self.assertEqual(kind_of("x.get('cls') or ''"), "")
        self.assertEqual(kind_of("tk.NEED_CLS if owner else (tk.INSTRUCTION_CLS if memo else '')"), "指令+需求")
        self.assertEqual(calls() and True, True)

    def test_chain_and_box_classes_are_exactly_the_registered_sites(self):
        got = Counter((rel, fn, k) for rel, fn, k, _line in calls() if k)
        self.assertEqual(got, ALLOWED, "inbox_add 传 cls 的调用处必须正好是登记过的那些；新增进需求链的调用处要先改任务树约定（§2.11）\n"
                         + "\n".join(f"{rel}:{fn}:{k}:{n}" for (rel, fn, k), n in sorted(got.items())))

    def test_material_class_is_written_only_by_grants(self):
        got = [(rel, fn, line) for rel, fn, k, line in calls() if k == "材料"]
        self.assertEqual([(rel, fn) for rel, fn, _line in got], [("app/grants.py", "approve")], "授权材料只许 grants 那一处写进收件箱")

    def test_sites_without_a_class_do_not_change(self):
        got = {(rel, fn) for rel, fn, k, _line in calls() if not k}
        self.assertEqual(got, NO_CLASS, "没写 cls 的 inbox_add 调用处必须正好是登记过的这些\n" + "\n".join(f"{r}:{f}" for r, f in sorted(got)))


if __name__ == "__main__":
    unittest.main()
