"""成员的名字（#134）：成员表的键不动，名字是记录里的字段；按键取人、按名字找人、给人看的名字都只走 members.py 的“名字入口”。

Input:  test_acc_member_names 的底座（临时实例：scaffold 生成，Claude、lark-cli 都是假的）；退回测试用 git worktree 检出 origin/main 的代码
Output: unittest 结果
Pos:    tests/ 下的行为测试。验收测试 test_acc_member_names.py 按约定写、不许改；这里是实现这一侧补的：
        名字入口自己的规矩（键不变、新名字的规则和唯一、默认名字、占位名、找不到时不猜）、改掉的名字在每一个入口都不认、
        静态棘轮（app/ 里按名字下标成员表、读名字字段、拿名字去比，只许在名字入口那一段里）、退回上一个版本读得懂这个版本写出的状态。
"""
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bases as TB  # noqa: E402
import test_acc_member_names as AN  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
BEGIN, END = "# <名字入口>", "# </名字入口>"


# ---------- 静态棘轮：扫 app/ 里“按名字下标成员表、读名字字段、拿名字去比”的写法 ----------
def code_only(path):
    """源码去掉注释和 docstring 以后的各行（行号不变）：棘轮只看代码，注释、docstring 里举例写的旧写法不算。"""
    import tokenize
    src = path.read_text(encoding='utf-8')
    lines = [list(l) for l in src.splitlines()]
    toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    hide = [t for t in toks if t.type == tokenize.COMMENT]
    for i, t in enumerate(toks):
        if t.type != tokenize.STRING: continue
        j = i - 1
        while j >= 0 and toks[j].type in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING): j -= 1
        if (j < 0 or toks[j].type == tokenize.NEWLINE) and toks[i + 1].type == tokenize.NEWLINE: hide.append(t)   # docstring：独占一个语句的字符串
    for t in hide:
        (r0, c0), (r1, c1) = t.start, t.end
        for r in range(r0 - 1, r1):
            ln = lines[r]
            for c in range(c0 if r == r0 - 1 else 0, min(c1 if r == r1 - 1 else len(ln), len(ln))): ln[c] = ' '
    return [''.join(l) for l in lines]


TABLE = re.compile(r"""\[\s*["']members["']\s*\]""")
TABLE_ITEM = re.compile(r"""\[\s*["']members["']\s*\]\s*(?:\[|\.get\(|\.pop\(|\.setdefault\()""")
FIELD = re.compile(r"""["']display["']""")
CMP = r"(?:==|!=|\bnot\s+in\b|\bin\b)"
SHOWN = r"(?:[A-Za-z_][\w.]*\.)?display\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)"
KEYREAD = r"""(?:\[\s*["'](?:name|member)["']\s*\]|\.\s*get\(\s*["'](?:name|member)["'](?:\s*,[^()]*)?\))"""
TYPED = r"""(?:(?<![\w.])(?:req|argv|text|content|raw|body|msg|word|arg|line|token|prefix|said)\b|[\w.]*\.group\(\s*\d*\s*\)|["'][^"'\n]+["'])"""
SEARCH = r"\.(?:startswith|endswith|find|rfind|index|count|split|rsplit|match|fullmatch|search|replace|strip)\("
# (规矩, 只管哪种文件, 写法)。“入口段”是 app/members.py 里 BEGIN、END 两行标记之间的代码
RULES = (
    ("按名字下标成员表的条目", "members", TABLE_ITEM),
    ("在 members.py 之外摸成员表", "others", TABLE),
    ("读名字字段 display", "all", FIELD),
    ("拿名字去比", "all", re.compile(SHOWN + r"\s*" + CMP)),
    ("拿名字去比", "all", re.compile(CMP + r"\s*" + SHOWN)),
    ("拿名字去比", "all", re.compile(SEARCH + r"\s*" + SHOWN)),
    ("拿成员的键去比请求、消息里截出来的文字或字面量", "all", re.compile(KEYREAD + r"\s*" + CMP + r"\s*" + TYPED)),
    ("拿成员的键去比请求、消息里截出来的文字或字面量", "all", re.compile(TYPED + r"\s*" + CMP + r"\s*" + KEYREAD)),
    ("拿成员的键去比请求、消息里截出来的文字或字面量", "all", re.compile(SEARCH + r"[^()\n]*" + KEYREAD)),
)
HOW = ("按键取记录用 members.get(tk, 键)；人写的名字找人用 members.resolve(tk, 名字) 或 members.by_name(tk, 名字)；要显示名字用 "
       "members.display(记录)、members.name_of(tk, 键)；改记录用 members.patch、create、editing")
# 登记的例外：读的不是成员的名字。只许减少（下面有测试守着）
EXCEPTIONS = (
    ("app/agent_updates.py", 'if r["name"] == "claude" or not r["new"]', "各家 Agent 程序的名字"),
    ("app/bridge_marks.py", 'x.get("name") == "Bash"', "流里工具调用的工具名"),
    ("app/tasks_run.py", 'if b.get("name") == "TodoWrite":', "流里工具调用的工具名"),
)


def scan(root):
    """扫 root/app 下的 .py，返回 (文件, 行号, 规矩, 那一行)，名字入口段里的和登记了的例外不算。"""
    out = []
    for p in sorted((root / "app").rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        lines = code_only(p)
        inside, on = [], False
        for i, l in enumerate(p.read_text(encoding="utf-8").splitlines()):
            if l.strip() == BEGIN: on = True
            inside.append(on)
            if l.strip() == END: on = False
        for i, l in enumerate(lines[:len(inside)]):
            if inside[i] or any(rel == f and frag in l for f, frag, _ in EXCEPTIONS): continue
            for name, scope, rx in RULES:
                if (scope == "all" or (scope == "members") == (rel == "app/members.py")) and rx.search(l):
                    out.append((rel, i + 1, name, l.strip()[:120]))
                    break
    return out


class NameEntryRatchet(unittest.TestCase):
    """静态棘轮：app/ 里按名字下标成员表、读名字字段、拿名字去比的写法，只许出现在 members.py 的名字入口那一段里。"""

    def test_name_lookup_and_comparison_only_in_the_name_entry(self):
        src = (ROOT / "app" / "members.py").read_text(encoding="utf-8")
        self.assertEqual((src.count(BEGIN), src.count(END)), (1, 1), "名字入口的起止标记各一行")
        hits = scan(ROOT)
        self.assertEqual(hits, [], "app/ 里有按名字下标成员表、读名字字段或拿名字去比的写法，出现在名字入口之外。%s。\n抓到的：\n%s"
                     % (HOW, "\n".join("  - %s:%d %s | %s" % h for h in hits)))

    def test_registered_exceptions_still_exist(self):
        """登记的例外只许减少：哪一条不在了就把它从登记表里删掉，别让登记表变成摆设。"""
        for rel, frag, why in EXCEPTIONS:
            with self.subTest(rel):
                self.assertIn(frag, (ROOT / rel).read_text(encoding="utf-8"), f"{rel} 里的 {frag!r}（{why}）不在了：从 EXCEPTIONS 里删掉这一条")

    def test_ratchet_catches_the_old_writings_and_passes_the_entry(self):
        """棘轮自己要灵：把以前的写法和绕开入口的新写法写进临时目录，逐条都该被抓到；走入口的写法、注释和 docstring、入口段里的，一条都不抓。"""
        bad = [
            ("app/bridge_x.py", 'm = tasks.members.load(tk)["members"].get(name)\n', "在 members.py 之外摸成员表"),
            ("app/bridge_x.py", 'for m in M.load(tk)["members"].values(): pass\n', "在 members.py 之外摸成员表"),
            ("app/tasks_x.py", 'if r["from"].get("member") == mh.group(1): pass\n', "拿成员的键去比"),
            ("app/tasks_x.py", 'if m.get("name") == req.get("member"): pass\n', "拿成员的键去比"),
            ("app/tasks_x.py", 'if t["member"] == text: pass\n', "拿成员的键去比"),
            ("app/bridge_x.py", 'if text.startswith(M.display(m)): pass\n', "拿名字去比"),
            ("app/bridge_x.py", 'if M.display(m) == text: pass\n', "拿名字去比"),
            ("app/bridge_x.py", 'if m["display"] in names: pass\n', "读名字字段"),
            ("app/members.py", 'def f(tk, k):\n    return load(tk)["members"][k]\n', "按名字下标成员表的条目"),
            ("app/members.py", 'def g(tk):\n    with _lock(tk):\n        d = load(tk); d["members"][k]["line"] = ""\n', "按名字下标成员表的条目"),
        ]
        good = [
            ("app/bridge_x.py", 'k = tasks.members.resolve(tk, text)\nm = tasks.members.get(tk, k)\nhead = f"【{tasks.members.display(m)}】"\n'),
            ("app/bridge_x.py", 'if r["from"].get("member") == k: pass\n'),
            ("app/bridge_x.py", '# 旧写法的例子，只是注释：d["members"][name]、m["display"] == text、mh.group(1)\n'),
            ("app/bridge_x.py", 'def h(m):\n    """docstring 里可以写旧写法：d["members"][name]、M.display(m) == text"""\n    return m["name"]\n'),
            ("app/members.py", BEGIN + '\ndef resolve(tk, name):\n    return [m for m in load(tk)["members"].values() if display(m) == name]\n' + END + '\n'),
            ("app/members.py", BEGIN + '\ndef at(d, key):\n    return d["members"].get(key)\n' + END + '\n'),
            ("app/members.py", 'def live(tk):\n    return [m for m in load(tk)["members"].values() if m.get("status") == "active"]\n'),
        ]
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="yb-ratchet-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        for rel, src, _ in bad:
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            with (tmp / rel).open("a", encoding="utf-8") as f: f.write(src)
        got = scan(tmp)
        for rel, src, want in bad:
            with self.subTest(src):
                mine = [h for h in got if h[0] == rel]
                self.assertTrue(mine, f"没被抓到：{src!r}；抓到的是 {got}")
                self.assertTrue(any(h[2].startswith(want) for h in mine), f"{src!r} 该按“{want}”抓，实际按 {mine}")
        self.assertGreaterEqual(len(got), len(bad), got)
        for rel in ("app/bridge_x.py", "app/tasks_x.py", "app/members.py"):
            (tmp / rel).write_text("", encoding="utf-8")
        for rel, src in good:
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True); (tmp / rel).write_text(src, encoding="utf-8")
        self.assertEqual(scan(tmp), [])


# ---------- 名字入口自己的规矩 ----------
class WithMembers(AN.Names):
    """底座：项目里有两个成员 Max、Kid。M、me 是实例的 members 模块和它的 tk。本身没有测试。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Max", title="宣发经理", intro="管宣发的", objective="每周发三条")
        self.added("Kid", title="文案")

    def auto(self, **kw):
        """不给名字建一个成员，返回 (服务给的名字, 回执)。"""
        before = self.roster()
        r = self.add(None, **kw)
        self.assertIs(r["ok"], True, f"没给名字也应当建成（服务从名字表里取）：{r}")
        new = [n for n in self.roster() if n not in before]
        self.assertEqual(len(new), 1, f"名单上应当正好多一个人：{new}")
        return new[0], r


class EntryRules(WithMembers):
    def test_key_never_changes_and_the_name_is_a_field(self):
        """键和名字一样的新成员没有名字字段；改名只写名字字段，键和别的字段一个不动；按键还取得到，按新名字找得到，旧名字找不到。"""
        before = dict(TB.member(self.t, "Max"))
        self.assertEqual((before["name"], "display" in before), ("Max", False), "键就是名字时不写名字字段")
        self.assertIs(self.M.rename(self.me, "Max", "Lin", by="主人")[0], True)
        after = TB.member(self.t, "Lin")
        self.assertEqual((after["name"], after["display"]), ("Max", "Lin"))
        for k in ("title", "intro", "goal", "status", "created", "project", "parent", "perms", "session", "template", "agent", "repo"):
            self.assertEqual(after[k], before[k], k)
        self.assertEqual(self.M.get(self.me, "Max"), after, "按键取还是同一条记录（每次取都是新读的一份副本）")
        self.assertEqual((self.M.resolve(self.me, "Lin"), self.M.resolve(self.me, "Max")), ("Max", None))
        self.assertEqual((self.M.display(after), self.M.name_of(self.me, "Max"), self.M.name_of(self.me, "没有这个")), ("Lin", "Lin", "没有这个"))
        ok, msg = self.M.rename(self.me, "Lin", "Max")
        self.assertIs(ok, False, "原名字成了键，一直被占着：改不回原名，别的成员也不能叫这个名字")
        self.assertIn("改名前的名字", msg)
        self.assertEqual(TB.member(self.t, "Lin")["display"], "Lin")

    def test_new_name_rules(self):
        """新名字 1–12 个字，只用文字、数字和 . _ -；主人、主控、上级这些另有含义的词不能当名字。建成员和改名都按这条拦。"""
        bad = ("", "a b", "a\tb", "a#b", "a/b", "a@b", "@Max", "a:b", "a：b", "a,b", "a，b", "a、b", "a;b", "a'b", 'a"b', "a\\b", "a·b", "a「b", "a【b",
               "x" * 13, "林" * 13, "a(b)", "a$b", "a​b", "主人", "主控", "项目经理", "上级", "派活人", "成员", "聊天", "记录", "Owner")
        for n in bad:
            with self.subTest(n):
                self.assertTrue(self.M.name_problem(self.me, n), f"{n!r} 不该当新名字")
        for n in ("Max", "林", "x", "x" * 12, "小" * 12, "mini-max", "r2.d2", "小_明", "Ｍａｘ", "阿卜杜拉"):
            with self.subTest(n):
                self.assertEqual(self.M.name_problem(self.me, n), "")
        base = sorted(self.roster())
        for argv in (["member", "--do", "add", "--repo", self.repo, "--name", "a#b", "--intro", "x", "--objective", "y"],
                     ["member", "--do", "add", "--repo", self.repo, "--name", "主控", "--intro", "x", "--objective", "y"],
                     ["member", "--do", "add", "--repo", self.repo, "--name", "n" * 13, "--intro", "x", "--objective", "y"]):
            with self.subTest(" ".join(argv[-6:])):
                r = self.turn(argv)[0]
                self.assertIs(r["ok"], False, r); self.assertTrue(str(r.get("error") or "").strip(), r)
        self.assertEqual(sorted(self.roster()), base)
        for new in ("上级", "k" * 13, "a b"):
            with self.subTest(new):
                ok, msg = self.M.rename(self.me, "Kid", new)
                self.assertIs(ok, False, msg); self.assertTrue(msg.strip())
        self.assertIn("不能当名字", self.tell("/member rename Kid 上级"))

    def test_uniqueness_is_normalized_and_only_for_active_members(self):
        """新名字、改成的名字不能和在岗成员的名字或键相同（大小写、全半角归一后比）；退场的不占名字，但它的键还占着：新成员的键加 -2。"""
        for n in ("Max", "max", "MAX", "Ｍａｘ", "ｍａｘ", "kid"):
            with self.subTest(n):
                self.assertIs(self.add(n)["ok"], False, f"{n!r} 和在岗成员重名")
        self.assertFalse(self.M.rename(self.me, "Kid", "MAX")[0])
        self.assertFalse(self.M.rename(self.me, "Kid", "kid")[0], "不能改成另一个在岗成员的键的写法")
        self.assertEqual(sorted(self.roster()), sorted(["Kid", "Max", "负责人"]))
        ok, msg = self.M.rename(self.me, "Kid", "kid")
        self.assertIs(ok, False, "不能改成自己键的另一个写法（大小写变体）"); self.assertIn("Kid", msg)
        self.assertIs(self.M.rename(self.me, "Max", "Lin")[0], True)
        self.assertIs(self.add("Max")["ok"], False, "改过名的成员的键还是 Max：别的成员不能叫 Max")
        self.assertIs(self.add("ＭＡＸ")["ok"], False)
        self.assertIs(self.M.rename(self.me, "Kid", "Max")[0], False)
        r = self.turn(["member", "--do", "retire", "--name", "Kid", "--why", "不用了"])[0]
        self.assertIs(r["ok"], True, r)
        r = self.add("Kid", intro="新来的")
        self.assertIs(r["ok"], True, f"退场的成员不占名字：{r}")
        self.assertEqual((TB.member(self.t, "Kid")["name"], self.M.display(TB.member(self.t, "Kid"))), ("Kid-2", "Kid"))
        self.assertEqual(self.M.get(self.me, "Kid")["status"], "retired")
        self.assertEqual(self.M.resolve(self.me, "Kid"), "Kid-2")

    def test_rename_checks_uniqueness_inside_the_state_lock(self):
        """唯一性是在状态锁里核的：锁外查的时候名字还空着，轮到锁里已经被别的进程占了，这次照样拒。"""
        real, other = self.M._lock, []

        def racing_lock(path):   # 这次改名刚要拿锁，另一个进程先拿到锁、把 Kid 改成了 Lin
            self.M._lock = real
            try: other.append(self.M.rename(self.me, "Kid", "Lin"))
            finally: self.M._lock = racing_lock
            return real(path)

        self.M._lock = racing_lock
        try: ok, msg = self.M.rename(self.me, "Max", "Lin")
        finally: self.M._lock = real
        self.assertEqual((ok, [o[0] for o in other]), (False, [True]), msg)
        self.assertIn("Lin", msg)
        self.assertEqual(sorted(self.roster()), sorted(["Lin", "Max", "负责人"]))

    def test_default_names_come_from_the_table_in_order(self):
        """没给名字：按内置名字表的顺序取第一个没被在岗成员占用的；占用的跳过；回执写明给了哪个，自己起的名不说取了。"""
        table = self.M._table_names(self.me)
        self.assertGreaterEqual(len(table), 40)
        self.assertEqual(len(table), len(set(table)))
        self.assertTrue(all(self.M.name_problem(self.me, n) == "" and not self.M.placeholder({"name": n}) for n in table), table[:5])
        self.assertTrue(all(re.search(r"[一-鿿]", n) for n in table), "中文实例取中文名")
        self.assertIs(self.add(table[0])["ok"], True, "先把表里第一个名字占了")
        a, ra = self.auto(); b, rb = self.auto()
        self.assertEqual((a, b), (table[1], table[2]))
        self.assertIn(a, self.text_of(ra)); self.assertIn(b, self.text_of(rb))
        self.assertEqual(self.M.pick_name(self.me), table[3])
        named = self.text_of(self.add("Zed"))
        self.assertIn("Zed", named); self.assertNotIn("名字表", named)

    def test_placeholder_names_get_a_hint_only_in_the_roster(self):
        """服务以前起的占位名（<项目>负责人、<项目>-S<N>、<项目>-lead）在名单里带一句改名提示；正经名字、名字表里取的、临时成员不带。"""
        for n, want in (("proj负责人", True), ("proj负责人2", True), ("proj-S3", True), ("proj-lead", True), ("proj-lead2", True), ("负责人", True),
                        ("Max", False), ("小林", False), ("林", False), ("宣发经理", False)):
            with self.subTest(n):
                self.assertIs(self.M.placeholder({"name": n, "status": "active"}), want)
        self.assertIs(self.M.placeholder({"name": "临时-proj-1", "temp": True}), False)
        self.assertIs(self.M.placeholder(None), False)
        for n in ("Max", "Kid"):
            self.assertIsNone(AN.HINT.search(self.row(n)), n)
        self.assertIs(self.add("proj-S3")["ok"], True)
        self.assertRegex(self.row("proj-S3"), AN.HINT)

    def test_missing_name_refuses_and_lists_near_names(self):
        """按名字找不到人不回落到别人：说没有这个名字，列相近的（没有相近的列在岗的）；只差一个字母的写法能挑出来。"""
        for n in ("Mxa", "", "  ", None, "Nobody"):
            with self.subTest(n):
                self.assertIsNone(self.M.resolve(self.me, n)); self.assertIsNone(self.M.by_name(self.me, n))
        self.assertRegex(self.M.missing(self.me, "Mxa"), r"没有在岗的成员叫 Mxa.*Max")
        said = self.M.missing(self.me, "Nobody")
        self.assertTrue(said.startswith("没有在岗的成员叫 Nobody") and all(n in said for n in ("负责人", "Max", "Kid")), said)
        self.assertEqual(self.M.near(self.me, "Mxa"), ["Max"])
        self.assertEqual(self.M.near(self.me, "kd"), ["Kid"])
        self.assertEqual(self.M.near(self.me, "完全不像"), [])

    def test_stored_references_still_find_the_member_after_a_rename(self):
        """改名以前写下的引用（范围文件里的“发给”、成员的 perms.to）记的可能是键：改名后照旧找得到人；新写的名字也认；找不到的不猜。"""
        self.assertIs(self.M.rename(self.me, "Max", "Lin")[0], True)
        kid = TB.member(self.t, "Kid")
        self.assertEqual((self.M.target_dest(self.me, kid, "成员 Max"), self.M.target_dest(self.me, kid, "成员 Lin")), ("Max", "Max"))
        self.assertIsNone(self.M.target_dest(self.me, kid, "成员 没这个人"))
        self.assertEqual((self.M.locate(self.me, "Max"), self.M.locate(self.me, "Lin")), ("Max", "Max"))
        self.assertIsNone(self.M.locate(self.me, "Kid2"))


class EnglishEntry(AN.Names):
    """英文实例：名字表是英文名，找不到的话也是英文。"""
    LANG = "en"

    def test_english_table_and_messages(self):
        M, me = self.t.members, self.t._me()
        table = M._table_names(me)
        self.assertEqual(table[0], "Max")
        self.assertTrue(all(n.isascii() and re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{0,11}", n) for n in table), table[:5])
        self.assertGreaterEqual(len(table), 40)
        self.assertRegex(M.missing(me, "nobody"), r"[Nn]o active member named nobody")
        self.assertEqual(M.name_problem(me, "a#b"), self.t.tr("member.bad_name"))
        self.assertTrue(M.name_problem(me, "owner") and M.name_problem(me, "Controller"))


# ---------- 改掉的名字在每一个入口都不认 ----------
class AlwaysRule:
    """给主负责人（键 Max）的任务请一个“对外”动作，主人点总是允许。底座要有 direct、run_cmd、tell（AN.WithMax）。本身没有测试。"""

    def always_rule(self):
        """给 Lin（键还是 Max）的任务请一个“对外”动作，主人点总是允许。"""
        d = self.e.inst / "actions"; d.mkdir(exist_ok=True)
        (d / "post.json").write_text(json.dumps({"script": 'echo "POSTED $ACT_TEXT" >> posted.txt', "params": {"text": r"[\s\S]{1,50}"}, "danger": "对外", "daily": 9}), encoding="utf-8")
        t = self.direct("Lin")
        self.t.update(t["id"], status="running")
        self.b.grant(os.getpid(), {"task": t["id"]})
        try: out = self.run_cmd(["act", "post", "--text", "a"]).stdout
        finally: self.b.ungrant(os.getpid())
        m = re.search(r"权限请求 (p\d+)", out)
        self.assertTrue(m, out)
        self.assertIn("总是允许", self.tell("/always " + m.group(1)))


class OldNameRefused(AlwaysRule, AN.WithMax):
    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Kid", title="文案")
        self.rename("Max", "Lin")

    def test_direct_prefixes(self):
        t = self.direct("Lin")
        for prefix in ("Lin：", "@Lin ", "Lin，"):
            text = AN.uniq(); self.tell(prefix + text)
            self.assertEqual([x["id"] for x in self.landed(text)], [t["id"]], prefix)
        for old in ("Max", "max", "Ｍａｘ"):
            with self.subTest(old):
                self.not_direct(old)

    def test_talk_and_model(self):
        key = self.b.session_key(self.e.ev("x"))
        said = self.tell("/talk Max")
        self.assertIn("没有这个在岗成员", said); self.assertIsNone(self.b.talk_get(key), "旧名字进不了对话")
        self.assertIn("Lin", self.tell("/talk Lin"))
        self.assertEqual(self.b.talk_get(key), "Max", "对话中记的是键")
        self.assertIn("和 Lin 直接对话", self.tell("/talk"))
        self.assertIn("Lin", self.b.model_command(["Lin", "claude", "opus"]))
        said = self.b.model_command(["Max", "claude", "opus"])
        self.assertNotIn("定下了", said); self.assertIn("Max", said)

    def test_member_line_project_and_trigger_commands(self):
        self.assertIs(self.show("Lin")["ok"], True)
        self.assertIs(self.show("Max")["ok"], False, "旧名字查不到成员")
        add = ["member", "--do", "add", "--repo", self.repo, "--intro", "x", "--objective", "y"]
        for argv in (["member", "--do", "set", "--name", "Max", "--title", "x"], ["member", "--do", "retire", "--name", "Max", "--why", "x"],
                     add + ["--name", "Nia", "--parent", "Max"], ["member", "--do", "set", "--name", "Kid", "--parent", "Max"],
                     ["trigger", "--do", "add", "--member", "Max", "--when", "每 30 分钟", "--session", "新开"],
                     ["line", "--do", "open", "--name", "L1", "--member", "Max"], ["project", "--do", "set", "--project", "proj", "--member", "Max"]):
            with self.subTest(" ".join(argv)):
                r = self.turn(argv, stdin="看一眼")[0]
                self.assertIs(r["ok"], False, r); self.assertIn("Max", str(r.get("error") or ""), r)
        self.assertIsNone(self.M.line_get(self.me, self.repo, "L1"), "线没开")
        self.assertEqual(sorted(self.M.names(self.me)), sorted(["Kid", "Lin", "负责人"]))
        self.assertIs(self.turn(["trigger", "--do", "add", "--member", "Lin", "--when", "每 30 分钟", "--session", "新开"], stdin="看一眼")[0]["ok"], True)

    def test_handoff_dispatch_send_and_revoke(self):
        words = AN.uniq("把价格表重写一遍")
        self.turn(["handoff", "--to", "Max"], stdin="背景", words=words)
        self.assertEqual(self.landed(words), [], "handoff --to 旧名字送不到")
        words2 = AN.uniq("再改一下登录页")
        self.turn(["handoff", "--to", "Lin"], stdin="背景", words=words2)
        self.assertEqual(len(self.landed(words2)), 1)
        d, err = self.M.dispatch_fields(self.me, {"member": "Max"}, self.repo)
        self.assertEqual((d, "没有在岗的成员叫 Max" in str(err)), (None, True), err)
        t = self.direct("Lin")
        sender = dict(self.t.dl.task_sender(self.me, self.t.load(t["id"])), owner=False)
        with self.assertRaises(ValueError) as cm: self.t.dl.submit(self.me, sender, "成员 Max", "留言", "给旧名字的")
        self.assertIn("没有在岗的成员叫 Max", str(cm.exception))
        self.t.dl.submit(self.me, sender, "成员 Kid", "留言", "给新名字的")
        self.assertTrue([i for i in self.t.inbox_items(self.direct("Kid")["id"]) if "给新名字的" in i["text"]])
        self.always_rule()
        said = self.tell("/perms revoke Max 1")
        self.assertNotIn("撤了", said); self.assertIn("没有在岗的成员叫 Max", said)
        said = self.tell("/perms revoke Lin 1")
        self.assertRegex(said, r"撤了：成员 Lin")

    def test_rename_by_old_name_is_refused_and_the_new_one_works(self):
        said = self.tell("/member rename Max Eve")
        self.assertIn("没有在岗的成员叫 Max", said)
        self.assertIn("Lin", self.roster())
        self.assertIn("Lin 改名为 Eve", self.tell("/member rename Lin Eve"))


# ---------- 约定 8：退回上一个版本 ----------
class RollbackReads(AlwaysRule, AN.WithMax):
    """升级到这个版本、改过名、建过成员、派过活、挂过触发器、批过权限之后退回上一个版本：上一个版本的代码读同一份状态，
    每个成员、任务、触发器、权限都在，还指着原来那个成员。上一个版本用 git worktree 检出 origin/main，用它的 scaffold 生成实例，再把这里的配置和状态拷过去。"""

    def setUp(self):
        super().setUp()
        self.M, self.me = self.t.members, self.t._me()
        self.added("Kid", title="文案")
        self.rename("Max", "Lin")

    def auto(self):
        return WithMembers.auto(self)

    def old_version(self):
        repo = TB.ROOT
        rev = lambda r: subprocess.run(["git", "rev-parse", "--verify", "--quiet", r + "^{commit}"], cwd=repo, capture_output=True)
        ref = next((r for r in ("origin/main", "main") if rev(r).returncode == 0), None)
        if not ref: self.skipTest("这个检出里没有 origin/main，拿不到上一个版本的代码")
        wt = tempfile.mkdtemp(prefix="yb-old-")
        self.addCleanup(lambda: subprocess.run(["git", "worktree", "remove", "--force", wt], cwd=repo, capture_output=True))
        r = subprocess.run(["git", "worktree", "add", "--detach", wt, ref], cwd=repo, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        old = pathlib.Path(wt) / "old-instance"
        old.mkdir()
        shutil.copy(self.e.inst / "config.json", old / "config.json")   # 跟夹具同一个顺序：先写配置，再让（旧版的）脚手架往里放代码
        r = subprocess.run([sys.executable, str(pathlib.Path(wt) / "scripts" / "scaffold.py"), str(old), "--no-npm"], capture_output=True, text=True, env=self.e.env)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertNotIn("def resolve(", (old / "members.py").read_text(encoding="utf-8"), "检出的是旧代码")
        shutil.copytree(self.e.inst / "state", old / "state", dirs_exist_ok=True, symlinks=True, ignore=shutil.ignore_patterns("*.sock", "*.lock"))
        spec = importlib.util.spec_from_file_location("yb_old_tasks_" + uuid.uuid4().hex[:8], old / "tasks.py")
        ot = importlib.util.module_from_spec(spec); spec.loader.exec_module(ot)
        return ot, ot._me(), ref

    def test_previous_version_reads_what_this_version_wrote(self):
        t = self.direct("Lin")      # 任务挂在 Max 这个键上
        self.added("Ann", title="文案")
        self.assertIs(self.turn(["member", "--do", "retire", "--name", "Kid", "--why", "不用了"])[0]["ok"], True)
        self.assertIs(self.add("Kid", intro="新来的")["ok"], True)   # 同名的前辈退场了还占着键：新 Kid 的键是 Kid-2
        name, _ = self.auto()        # 没给名字：名字表里取的
        out = self.e.base / "rollback-shared"; out.mkdir(exist_ok=True)
        r = self.turn(["member", "--do", "set", "--name", "Lin", "--read", str(out), "--why", "要看共享资料"])[0]
        self.assertIs(r["ok"], True, r)
        m = re.search(r"权限请求 (p\d+)", self.text_of(r)); self.assertTrue(m, r)
        self.assertRegex(self.tell("/allow " + m.group(1)), "允许")
        self.always_rule()
        key = AN.uniq("k")
        r = self.turn(["trigger", "--do", "add", "--member", "Lin", "--when", "每 30 分钟", "--session", "新开", "--name", "n-" + key, "--key", key], stdin="看一眼数据")[0]
        self.assertIs(r["ok"], True, r); ref = r.get("ref")
        mine = dict(self.M.load(self.me)["members"])
        ot, ome, where = self.old_version()
        self.assertNotIn("resolve", vars(ot.members), f"{where} 是旧代码：没有名字入口")

        # 每个成员旧代码都认得：键、状态、建档时间都对得上
        for k, m in mine.items():
            o = ot.members.get(ome, k)
            self.assertIsNotNone(o, f"旧代码不认识成员 {k}")
            self.assertEqual((o["name"], o["status"], o.get("created")), (k, m["status"], m.get("created")), k)
        self.assertEqual(sorted(x["name"] for x in ot.members.live(ome)), sorted(k for k, m in mine.items() if m["status"] == "active"))
        # 任务还指着原来的成员
        for x in self.t.all_tasks():
            ox = ot.load(x["id"])
            self.assertEqual(ox.get("member"), x.get("member"))
            if x.get("member"):
                om = ot.members.of_task(ome, ox)
                self.assertEqual((om["name"], om["created"]), (mine[x["member"]]["name"], mine[x["member"]]["created"]))
        self.assertEqual(ot.members.of_task(ome, ot.load(t["id"]))["name"], "Max")
        # 触发器还挂在原来的成员身上
        sc = [x for x in ot._mod("scheduler").all_() if x["ref"] == ref]
        self.assertEqual(len(sc), 1); self.assertEqual(sc[0].get("member"), "Max")
        self.assertEqual(ot.members.get(ome, sc[0]["member"])["created"], mine["Max"]["created"])
        # 已批的权限：成员的项目外权限、总是允许的规则都还在，主体还是原来那个成员
        self.assertIn(str(out), ot.members.get(ome, "Max")["approved"]["read"])
        rules = ot._mod("perms").load(ome)["rules"]
        self.assertIn("Max", rules, rules)
        for s in rules:
            if s != "主控": self.assertEqual(ot.members.get(ome, s)["created"], mine[s]["created"])
        # 项目的主负责人、成员的上级、名单和详情：旧代码照旧算得出来、画得出来（改过的名字在旧版里显示回原来的名字，约定允许）
        self.assertEqual(ot.members.lead_of(ome, "proj")["name"], "Max")
        self.assertEqual(ot.members.parent_of(ome, ot.members.get(ome, "Kid-2")), "Max")
        self.assertIsNone(ot.members.get(ome, "Lin"))
        listing = ot.members.listing(ome)
        for k in ("Max", "Kid-2", "Ann", name):
            self.assertIn(k, listing)
        self.assertTrue(ot.members.show(ome, ot.members.get(ome, "Max")).startswith("Max"))
        self.assertIn("名字：Max", ot.members.profile(ome, "Max"))


if __name__ == "__main__":
    unittest.main()
