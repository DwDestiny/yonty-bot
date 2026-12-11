"""钩子放行依据的结构棘轮：app/hooks/ 里读实例 state/（或 FCB_SCOPE 指向的范围文件）做放行判断的地方，逐处登记为什么可信，只许减。

登记口径：会话自己写不了实例 state/（scope_guard.private_shape 把 state/、logs/、config.json 划成私密，判断形状硬编码在钩子里、不来自状态，
不构成循环依赖）；范围文件由服务在每次开火那一刻按成员当下权限现算写进实例状态（#241 起），不会过时。因此读它们做放行依据可信。
读状态只为了拦得更严（irreversible_gate 的未取指令、task_inbox 的提示）不是放行依据，不登记。

Input:  app/hooks/*.py 源码
Output: unittest 结果
Pos:    结构棘轮，登记表只许减；新加读 state 做放行判断的钩子要在这里写明为什么可信
"""
import os
import re
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "hooks")

# 读 state 但不是放行依据的（提示、节流），登记为什么不算，同样只许加注释不许删
NON_ALLOW = {
    "task_inbox.py": "PostToolUse 的提示节流：读了也只决定提不提醒，不放行任何工具",
}

# (文件, 锚点) -> 为什么可信。锚点是那处代码里的一小段原文，变了就得重看。
REGISTRY = {
    ("mcp_guard.py", 'def _default_scope'): "范围文件由服务开火时现算写进实例 state，会话写不了 state（private_shape 硬编码拦）；读不了走 hook_failclosed 拦下，不换成默认值",
    ("mcp_guard.py", 'allow = json.load(f).get("mcp")'): "同上：读失败 allow=[] 全拦，失败关闭",
    ("scope_guard.py", 'with open(path) as f: sc = json.load(f)'): "同上：范围文件读不了这一轮什么工具都不放，失败关闭",
    ("scope_guard.py", 'projects.json'): "projects.json 由服务写（实例 state，会话写不了）；读不了按失败关闭拦写，不猜",
    ("private_guard.py", 'projects.json'): "同 scope_guard 的 projects.json：只用来把项目工作流文件划得更严，读坏先拦下",
    ("irreversible_gate.py", 'inbox_unfetched'): "任务的收件箱在实例 state/，会话写不了；没取的指令只会让它拦得更严，不读就放行才是口子",
}

# 抓“读实例 state 或范围文件”的两类写法：open 环境变量给的 FCB_SCOPE，和 open 实例 state 下的文件
PATTERNS = [
    re.compile(r"""open\(os\.environ(?:\.get)?\[(?:"|')FCB_SCOPE(?:"|')\]|open\(os\.environ\.get\((?:"|')FCB_SCOPE"""),
    re.compile(r"""open\(pj\b|state/projects\.json|os\.path\.join\(inst, (?:"|')state"""),
    re.compile(r"""inbox_unfetched"""),
]
ANCHORS = ['def _default_scope', 'allow = json.load(f).get("mcp")', 'with open(path) as f: sc = json.load(f)', 'projects.json', 'inbox_unfetched']


def found():
    out = {}
    for fn in sorted(os.listdir(HOOKS)):
        if not fn.endswith(".py"): continue
        src = open(os.path.join(HOOKS, fn), encoding="utf-8").read()
        hits = set()
        for pat in PATTERNS:
            if pat.search(src): hits.add("state-read")
        for a in ANCHORS:
            if a in src and hits: hits.add(a)
        if hits: out[fn] = hits
    return out


class HookStateTrustRatchet(unittest.TestCase):
    def test_every_state_read_for_allow_is_registered(self):
        have = found()
        want = {}
        for (fn, anchor), why in REGISTRY.items():
            want.setdefault(fn, set()).add(anchor)
        missing, extra = [], []
        for fn, anchors in have.items():
            if fn in NON_ALLOW and not (anchors - {"state-read", "inbox_unfetched"}): continue
            if fn not in want: missing.append((fn, "整个文件没登记")); continue
            for a in anchors - {"state-read"}:
                if a not in want[fn]: missing.append((fn, a))
        for (fn, anchor), why in REGISTRY.items():
            if fn not in have or anchor not in have.get(fn, set()):
                extra.append((fn, anchor))
        msg = ""
        if missing: msg += "钩子读实例 state/范围文件做放行判断却没登记（逐处写明为什么可信，或改掉别读）：\n" + "\n".join(f"  {f} 的 {a}" for f, a in missing)
        if extra: msg += ("\n" if msg else "") + "登记的锚点在代码里找不到了，把登记删掉（只许减）：\n" + "\n".join(f"  {f} 的 {a}" for f, a in extra)
        if msg: self.fail(msg)

    def test_registry_has_reasons(self):
        for k, why in REGISTRY.items():
            self.assertTrue(why.strip(), f"{k} 没写为什么可信")


if __name__ == "__main__":
    unittest.main()
