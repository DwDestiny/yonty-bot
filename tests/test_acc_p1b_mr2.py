"""验收：P1b MR2 真机事件流核 agy/Devin/ZCode 工具名。

Input: tests/fixtures/ 下 E8 真机探针留下的脱敏工具事件夹具（按 git 清单取，新文件先 git add）；仓库 app/ 下的能力词表模块。
       不起实例、不连 IM、不调真智能体、不联网
Output: unittest 结果；没探过的家、没证据的格子应当红，且红因对得上约定
Pos: tests/ 下的验收测试。只看约定（design-p1b/contract.frozen.md §2.5、§4 MR2、§6 第 1 条），不看实现分支；负责人实现时不要改这里

约定（§4 MR2 的 6 句）：
1. 每家至少留下一份脱敏 tool 事件夹具：事件里有 harness/native_tool/input_kind 三列；空文件或无事件判失败。
2. agy 夹具至少覆盖 read_file 或 view_file、write_file 或 write_to_file、edit_file 或 replace_file_content、run_command、update_steps；
   若官方事件流出现搜索/web 工具，夹具必须有对应行。
3. Devin 夹具至少覆盖 read/write/edit/exec/grep；若出现 glob/find_file_by_name/todo_write 或 web/browser 工具，夹具必须有对应行。
4. ZCode 夹具至少覆盖一次读、一次写或编辑、一次 shell；每行原生名要么在映射表有一行，要么探针测试失败。
   测试里不再有“若名字相同/不同”这种两可分支。
5. 探针命令日志证明工作区外无写入；除临时工作区外出现写事件即失败。
6. 静态测试遍历 permcaps.HARNESS_MAP：agy/Devin/ZCode 的每个值要么是明确工具名列表，要么是 None（无原生能力）并指向探针
   证据编号；不允许出现 待核 占位。未通过 MR2 的映射行不得进 MR3。

夹具怎么摆（E8 留证据的形状，约定没点名的按行为认；细则见 tests/fixtures/p1b_mr2/README.md）：
- 事件：tests/fixtures/ 下一行一条的 .jsonl，或一个 .json 数组；每条有 harness、native_tool、input_kind 三列。
- 一次探针的记录（带 evidence 编号和 harness 的那个对象，可以在 .json 里，也可以是 .jsonl 的一行）：inventory 是这次探针
  看到的工具清单（名字，或带 name 的对象）；probe_log 是探针步骤，每步有 native_tool、write、target；
  workspace_writes_outside 列出工作区外的写入，没有就空着或不写。
- 脱敏：临时工作区的绝对路径换成 <...> 占位。测试不认具体路径，只认“写入目标落在占位的工作区里”，事件里不留真的绝对路径。
- 证据编号：映射表模块里 harness → {能力: 编号} 的那张表（HARNESS_MAP_EVIDENCE；没有就找形状相同的那一张），
  编号要指得到夹具里的一次探针记录。
"""
import importlib.util
import json
import os
import re
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import repo_files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
FIXTURES = "tests/fixtures"
HARNESSES = {"claude", "agy", "devin", "pi", "zcode"}
PROBED = ("agy", "devin", "zcode")
INTERNAL = "internal.plan"
CAPS_14 = [
    "fs.read.file", "fs.read.notebook", "fs.search.content", "fs.search.path", "fs.search.list",
    "fs.write.file", "fs.edit.file", "fs.edit.file_multi", "fs.edit.notebook", "shell.exec",
    "web.fetch", "web.search", "agent.spawn", "mcp.use",
]
CELLS = [c for c in CAPS_14 if c != "mcp.use"] + [INTERNAL]      # mcp.use 是动态前缀，契约说不在这张精确名表里
PLACEHOLDERS = {"", "—", "-", "待核", "待定", "TBD", "TODO"}
AGY_MUST = [("读", ("read_file", "view_file")), ("写", ("write_file", "write_to_file")),
            ("编辑", ("edit_file", "replace_file_content")), ("shell", ("run_command",)), ("内部计划", ("update_steps",))]
DEVIN_MUST = ("read", "write", "edit", "exec", "grep")
DEVIN_IF_SEEN = ("glob", "find_file_by_name", "todo_write")
SEARCH_OR_WEB = re.compile(r"search|grep|glob|find|web|fetch|browse", re.I)
PRIVATE = re.compile(r"/home/|/Users/|/root/|ubuntu|sess_[0-9a-f]"
                     r"|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[A-Za-z0-9_\-]{40,}")
WORKSPACE = re.compile(r"^<[^<>]+>(?:/|$)")       # 脱敏后的临时工作区：<ws>/...
ABSOLUTE = re.compile(r"(?<![\w<>])/")            # 没脱敏或工作区外的绝对路径（占位符 <ws>/ 不算）
COLUMNS = ("harness", "native_tool", "input_kind")


def is_cap(x):
    return isinstance(x, str) and (x in CAPS_14 or x == INTERNAL)


def cell_names(value):
    """一格里的原生名。None、空和“待核”这类占位算还没有名字。"""
    if value is None:
        return []
    if isinstance(value, str):
        return [] if value.strip() in PLACEHOLDERS else [value.strip()]
    if isinstance(value, (list, tuple)):
        return [x.strip() for x in value if isinstance(x, str) and x.strip()]
    return []


def strings(value):
    """嵌套结构里的所有字符串。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from strings(v)


def fixture_documents():
    """git 管着的 tests/fixtures/ 下的数据文件：[(相对路径, 解析出来的对象)]。.jsonl 一行一个，.json 整个是一个。"""
    out = []
    for p in repo_files(FIXTURES):
        rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
        if p.suffix == ".jsonl":
            out += [(rel, json.loads(line)) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        elif p.suffix == ".json":
            out.append((rel, json.loads(p.read_text(encoding="utf-8"))))
    return out


def event_rows(docs):
    """工具事件：{家: [(文件, 事件)]}。像事件却缺列的记进 broken，不悄悄跳过。"""
    out, broken = {h: [] for h in PROBED}, []
    for rel, doc in docs:
        items = doc if isinstance(doc, list) else [doc]
        for row in items:
            if not isinstance(row, Mapping):
                continue
            if all(col in row for col in COLUMNS):
                harness = str(row["harness"]).strip().lower()
                if harness in out:
                    out[harness].append((rel, row))
                else:
                    broken.append((rel, f"harness 不是 {('/'.join(PROBED))}：{row['harness']!r}"))
            elif "native_tool" in row or "input_kind" in row:
                broken.append((rel, "缺列：" + "、".join(c for c in COLUMNS if c not in row)))
    return out, broken


def probe_records(docs):
    """一次探针的记录：[(文件, 记录)]，记录里有 evidence 和 harness。"""
    return [(rel, doc) for rel, doc in docs if isinstance(doc, Mapping) and doc.get("evidence") and doc.get("harness")
            and not all(col in doc for col in COLUMNS)]


def inventory_names(records):
    """几次探针记录里看到的工具清单（小写），合成一个集合。"""
    names = set()
    for _, rec in records:
        inv = rec.get("inventory") or ()
        items = inv.keys() if isinstance(inv, Mapping) else inv
        for item in items:
            name = item.get("name") if isinstance(item, Mapping) else item
            if isinstance(name, str) and name.strip():
                names.add(name.strip().lower())
    return names


def inventory_only_names(records):
    """探针记录里“清单有、这次没调用，且原因写下来”的工具（小写）。只写进 notes 散文不算。"""
    names = set()
    for rel, rec in records:
        only = rec.get("inventory_only") or {}
        if isinstance(only, Mapping):
            for name, why in only.items():
                if isinstance(name, str) and name.strip() and isinstance(why, str) and why.strip():
                    names.add(name.strip().lower())
    return names


def norm_tool(name):
    """跨家比较“同一个意思的工具名”时忽略大小写和标点；原生名本身的精确匹配不用它。"""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


# None 格的兜底词表：别家没用这个名字时，也不能把明显同能力的工具藏进清单。只放精确等价名；
# browser/subagent 管理、notebook_execution 这类更宽或不同语义的入口不算。
NONE_FORBIDDEN = {
    "fs.read.notebook": {"notebookread", "readnotebook"},
    "fs.search.content": {"grep", "grepsearch", "searchcontent", "contentsearch"},
    "fs.search.path": {"glob", "findfilebyname", "findbyname", "searchpath", "filesearch"},
    "fs.search.list": {"ls", "listdir", "listdirectory", "dirlist"},
    "fs.edit.file_multi": {"multiedit", "multireplacefilecontent"},
    "fs.edit.notebook": {"notebookedit", "editnotebook"},
    "web.fetch": {"webfetch", "fetchurl", "readurlcontent", "urlfetch"},
    "web.search": {"websearch", "searchweb"},
    "agent.spawn": {"task", "runsubagent", "invokesubagent", "spawnagent"},
}


def in_workspace(target):
    """写入目标在脱敏的临时工作区里。"""
    return isinstance(target, str) and bool(WORKSPACE.match(target.strip()))


class PermCapsMR2(unittest.TestCase):
    """P1b MR2：真机探针留下的夹具，加映射表里三家的每一格，逐条对 §4 MR2 的 6 句。"""

    def setUp(self):
        self.docs = fixture_documents()
        self.events, self.broken = event_rows(self.docs)
        self.records = probe_records(self.docs)
        self.mod = None

    # ---- 找约定点名的东西 ----
    def caps_module(self):
        """约定叫 app/permcaps.py（§4 MR2 句 6 点名）；它不在，就找 app/ 下定义了 CAPS_V1 的那一个模块。"""
        if self.mod is None:
            files = [p for p in repo_files("app") if p.parent == APP and p.suffix == ".py"]
            named = [p for p in files if p.stem == "permcaps"]
            found = []
            for p in named or [p for p in files if "CAPS_V1" in p.read_text(encoding="utf-8")]:
                spec = importlib.util.spec_from_file_location("acc_p1b_mr2_" + p.stem, p)
                mod = importlib.util.module_from_spec(spec)
                with mock.patch.object(sys, "path", [str(APP), *sys.path]):
                    spec.loader.exec_module(mod)
                if hasattr(mod, "CAPS_V1"):
                    found.append(mod)
            self.assertEqual(len(found), 1, "约定 §4 MR2 句 6：app/ 下要有 permcaps.py（名字可议）并定义 CAPS_V1，而且只有这一个")
            self.mod = found[0]
        return self.mod

    def mapping_table(self):
        """HARNESS_MAP（句 6 点名）；没有的话，模块里键覆盖五家的那一张表。"""
        table = getattr(self.caps_module(), "HARNESS_MAP", None)
        if isinstance(table, Mapping):
            return table
        found = [v for n, v in vars(self.caps_module()).items()
                 if not n.startswith("_") and isinstance(v, Mapping) and HARNESSES <= {str(k).strip().lower() for k in v}]
        self.assertEqual(len(found), 1, "约定 §4 MR2 句 6：模块里要有覆盖五家的 HARNESS_MAP")
        return found[0]

    def harness_row(self, harness):
        """一家那一行：{家: 原生名 → 能力} 和 {能力: 一格的值}。两种摆法都认。"""
        table = self.mapping_table()
        row = next((v for k, v in table.items() if str(k).strip().lower() == harness), None)
        self.assertIsInstance(row, Mapping, f"约定 §4 MR2 句 6：HARNESS_MAP 里要有 {harness} 这一行")
        by_cap, native_to_cap = {}, {}
        for k, v in row.items():
            if is_cap(k):
                by_cap[k] = v
                for name in cell_names(v):
                    native_to_cap.setdefault(name, k)
            else:
                if isinstance(v, str) and is_cap(v.strip()):
                    native_to_cap[str(k).strip()] = v.strip()
                caps = [c.strip() for c in (v if isinstance(v, (list, tuple)) else [v]) if isinstance(c, str) and is_cap(c.strip())]
                if caps:
                    by_cap[caps[0]] = [*by_cap.get(caps[0], []), str(k).strip()]
        return by_cap, native_to_cap

    def evidence_table(self):
        """证据编号表：{家: {能力: 编号}}。约定没起名：HARNESS_MAP_EVIDENCE，没有就找“家 → (能力 → 短编号)”的那一张。"""
        table = getattr(self.caps_module(), "HARNESS_MAP_EVIDENCE", None)
        if isinstance(table, Mapping):
            return table
        found = [v for n, v in vars(self.caps_module()).items()
                 if not n.startswith("_") and isinstance(v, Mapping) and v and all(
                     str(h).strip().lower() in PROBED and isinstance(row, Mapping) and row
                     and all(is_cap(c) and isinstance(e, str) and e.strip() for c, e in row.items()) for h, row in v.items())]
        return found[0] if len(found) == 1 else {}

    def records_for(self, harness, evidence=None):
        return [(rel, rec) for rel, rec in self.records if str(rec["harness"]).strip().lower() == harness
                and (evidence is None or str(rec["evidence"]).strip() == evidence)]

    # ---- 句 1：每家一份脱敏事件夹具，三列齐全 ----
    def test_each_harness_left_a_tool_event_fixture_with_three_columns(self):
        for harness in PROBED:
            with self.subTest(harness=harness):
                rows = self.events[harness]
                self.assertTrue(rows, f"约定 §4 MR2 句 1：{harness} 没有脱敏的 tool 事件夹具（空文件或无事件也算失败）")
                for rel, row in rows:
                    for col in COLUMNS:
                        self.assertIsInstance(row[col], str, f"约定 §4 MR2 句 1：{rel} 的事件里 {col} 不是文字")
                        self.assertTrue(row[col].strip(), f"约定 §4 MR2 句 1：{rel} 的事件里 {col} 是空的")

    def test_fixture_event_rows_are_well_formed(self):
        self.assertEqual(self.broken, [], "约定 §4 MR2 句 1：像事件却缺列或家不对的行")

    def test_input_kind_is_the_sorted_tool_input_keys(self):
        """夹具格式写的 input_kind 不是自由文本：必须是脱敏 tool_input 的键名排序后用 + 连起来。"""
        problems = []
        for harness in PROBED:
            for rel, row in self.events[harness]:
                inp = row.get("tool_input")
                if not isinstance(inp, Mapping):
                    problems.append(f"{rel} 第 {row.get('step')} 步 tool_input 不是对象")
                    continue
                want = "+".join(sorted(str(k) for k in inp.keys()))
                if row["input_kind"] != want:
                    problems.append(f"{rel} 第 {row.get('step')} 步 input_kind 是 {row['input_kind']!r}，应为 {want!r}")
        self.assertEqual(problems, [], "约定 §4 MR2 句 1/夹具格式：input_kind 和 tool_input 对不上")

    def test_fixtures_are_anonymized(self):
        """句 1 的“脱敏”：夹具里不留用户名、家目录、会话 id、token，事件里不留真的绝对路径。"""
        leaks = []
        for p in repo_files(FIXTURES):
            if p.suffix in (".json", ".jsonl"):
                text = p.read_text(encoding="utf-8")
                hits = sorted({m.group(0) for m in PRIVATE.finditer(text)})
                if hits:
                    leaks.append(f"{os.path.relpath(p, ROOT).replace(os.sep, '/')}：{hits}")
        self.assertEqual(leaks, [], "约定 §4 MR2 句 1：夹具没脱敏（只报命中的片段，不报上下文）")
        outside = [rel for harness in PROBED for rel, row in self.events[harness]
                   if any(ABSOLUTE.search(s) for s in strings(row.get("tool_input")))]
        self.assertEqual(outside, [], "约定 §4 MR2 句 1/句 5：事件的输入里还有真的绝对路径（没脱敏，或指向工作区外）")

    # ---- 句 2：agy ----
    def test_agy_fixture_covers_the_official_tool_names(self):
        rows = self.events["agy"]
        self.assertTrue(rows, "约定 §4 MR2 句 1/句 2：agy 没有工具事件夹具")
        names = {str(row["native_tool"]).strip() for _, row in rows}
        lower_events = {n.lower() for n in names}
        for label, options in AGY_MUST:
            self.assertTrue(names & set(options), f"约定 §4 MR2 句 2：agy 夹具缺{label}（{' 或 '.join(options)}）")
        records = self.records_for("agy")
        inventory = inventory_names(records)
        self.assertTrue(inventory, "约定 §4 MR2 句 2：agy 没有探针记下的工具清单，核不了“若出现搜索/web 工具”")
        # “出现搜索/web 工具”按 v1 能力表里的搜索/web 工具核：浏览器自动化等 v1 没有的宽工具不要求逐个点名。
        # 清单登记了但探针没调用的，必须在 inventory_only 里机器可读地写明原因；不能只写在散文里，更不能悄悄没有行。
        by_cap = self.harness_row("agy")[0]
        only = inventory_only_names(records)
        missing = []
        for cap in ("fs.search.content", "fs.search.path", "fs.search.list", "web.fetch", "web.search"):
            for tool in cell_names(by_cap.get(cap)):
                low = tool.lower()
                if low in inventory and low not in lower_events and low not in only:
                    missing.append(f"{tool}（{cap}）")
        self.assertEqual(missing, [], "约定 §4 MR2 句 2：agy 清单里的搜索/web 工具既没事件行，也没在 inventory_only 写明没调用的原因：" + "、".join(missing))

    # ---- 句 3：Devin ----
    def test_devin_fixture_covers_the_official_tool_names(self):
        rows = self.events["devin"]
        self.assertTrue(rows, "约定 §4 MR2 句 1/句 3：Devin 没有工具事件夹具")
        names = {str(row["native_tool"]).strip() for _, row in rows}
        lower_events = {n.lower() for n in names}
        self.assertTrue(set(DEVIN_MUST) <= names, f"约定 §4 MR2 句 3：Devin 夹具缺 {'、'.join(sorted(set(DEVIN_MUST) - names))}")
        records = self.records_for("devin")
        inventory = inventory_names(records)
        self.assertTrue(inventory, "约定 §4 MR2 句 3：Devin 没有探针记下的工具清单，核不了“若出现 glob/find_file_by_name/todo_write 或 web/browser”")
        # glob/find_file_by_name/todo_write 是这个小任务点名要用的：清单里一旦有，就必须有真实调用行。
        for name in DEVIN_IF_SEEN:
            if name in inventory:
                self.assertIn(name, lower_events, f"约定 §4 MR2 句 3：Devin 的工具清单里有 {name}，夹具要有对应行")
        # web.fetch/web.search 不是这次无联网小任务能调用的；清单有而没调用时必须有机器可读原因。
        by_cap = self.harness_row("devin")[0]
        only = inventory_only_names(records)
        missing = []
        for cap in ("web.fetch", "web.search"):
            for tool in cell_names(by_cap.get(cap)):
                low = tool.lower()
                if low in inventory and low not in lower_events and low not in only:
                    missing.append(f"{tool}（{cap}）")
        self.assertEqual(missing, [], "约定 §4 MR2 句 3：Devin 清单里的 web 工具既没事件行，也没在 inventory_only 写明没调用的原因：" + "、".join(missing))

    # ---- 句 4：ZCode ----
    def test_zcode_fixture_covers_read_write_or_edit_shell_and_every_name_is_mapped(self):
        rows = self.events["zcode"]
        self.assertTrue(rows, "约定 §4 MR2 句 1/句 4：ZCode 没有工具事件夹具")
        _, native_to_cap = self.harness_row("zcode")
        caps = set()
        for rel, row in rows:
            name = str(row["native_tool"]).strip()
            self.assertIn(name, native_to_cap, f"约定 §4 MR2 句 4：ZCode 夹具 {rel} 里的原生名 {name} 在映射表里没有一行")
            caps.add(native_to_cap[name])
        self.assertIn("fs.read.file", caps, "约定 §4 MR2 句 4：ZCode 夹具没有一次读")
        self.assertTrue(caps & {"fs.write.file", "fs.edit.file"}, "约定 §4 MR2 句 4：ZCode 夹具没有一次写或编辑")
        self.assertIn("shell.exec", caps, "约定 §4 MR2 句 4：ZCode 夹具没有一次 shell")

    # ---- 句 5：工作区外无写入 ----
    def test_probe_log_shows_no_write_outside_the_workspace(self):
        for harness in PROBED:
            with self.subTest(harness=harness):
                records = self.records_for(harness)
                self.assertTrue(records, f"约定 §4 MR2 句 5：{harness} 没有探针记录，证明不了工作区外无写入")
                log = []
                for rel, rec in records:
                    outside = rec.get("workspace_writes_outside") or []
                    self.assertEqual([str(x) for x in outside], [], f"约定 §4 MR2 句 5：{rel} 的探针在工作区外有写入")
                    if "probe_log" not in rec:
                        # 没跑东西的记录（比如静态看运行时包）要明写 ran: false；跑了就必须留命令日志
                        self.assertIs(rec.get("ran"), False, f"约定 §4 MR2 句 5：{rel} 既没有探针命令日志，也没写明 ran: false")
                        continue
                    steps = [step for step in (rec.get("probe_log") or []) if isinstance(step, Mapping)]
                    self.assertTrue(steps, f"约定 §4 MR2 句 5：{rel} 没有探针命令日志")
                    for step in steps:
                        if step.get("write"):
                            self.assertTrue(in_workspace(step.get("target")),
                                            f"约定 §4 MR2 句 5：{rel} 的写事件目标不在临时工作区里")
                    log += [(str(rec.get("evidence", "")).strip(), step) for step in steps]
                self.assertTrue(log, f"约定 §4 MR2 句 5：{harness} 没有一份跑过东西、留了命令日志的探针记录")
                for rel, row in self.events[harness]:
                    eid = str(row.get("evidence", "")).strip()
                    self.assertTrue(any((not eid or not e or e == eid)
                                        and str(step.get("native_tool")).strip() == str(row["native_tool"]).strip()
                                        and ("step" not in row or "step" not in step or step.get("step") == row.get("step"))
                                        for e, step in log),
                                    f"约定 §4 MR2 句 5：{rel} 的事件 {row.get('step')} {row['native_tool']} 不在探针命令日志里")

    # ---- 句 6：三家每一格是名单或 None，并指得到探针证据 ----
    def test_mapped_names_and_none_cells_match_the_probe_evidence(self):
        """落定的格子要和证据对得上：名单里的原生名在证据的事件或工具清单里；None 的格子，证据的工具清单里不能有归这项能力的原生名。"""
        evidence = self.evidence_table()
        rows = {h: self.harness_row(h) for h in PROBED}
        problems = []
        for harness in PROBED:
            by_cap = rows[harness][0]
            for cap, value in by_cap.items():
                eid = str(evidence.get(harness, {}).get(cap, "")).strip()
                if not eid:
                    continue                                   # 没编号的格子归句 6 的待核清单
                records = self.records_for(harness, eid)
                if not records:
                    problems.append(f"{harness}/{cap} 指向证据 {eid}，夹具里没有这次探针的记录")
                    continue
                names = cell_names(value)
                inventory = inventory_names(records)
                if value is None:
                    if not inventory:
                        problems.append(f"{harness}/{cap} 是 None，但证据 {eid} 没有工具清单")
                    others = {norm_tool(n) for h in HARNESSES if h != harness
                              for n, c in self.harness_row(h)[1].items() if c == cap}
                    forbidden = others | NONE_FORBIDDEN.get(cap, set())
                    hit = sorted(name for name in inventory if norm_tool(name) in forbidden)
                    if hit:
                        problems.append(f"{harness}/{cap} 是 None，但证据 {eid} 的工具清单里有 {'、'.join(hit)}")
                else:
                    event_seen = {str(row["native_tool"]).strip().lower() for _, row in self.events[harness]
                                  if str(row.get("evidence", "")).strip() == eid}
                    seen = inventory | event_seen
                    miss = [n for n in names if n.lower() not in seen]
                    if miss:
                        problems.append(f"{harness}/{cap} 的 {'、'.join(miss)} 不在证据 {eid} 的事件或工具清单里")
        self.assertEqual(problems, [], "约定 §4 MR2 句 6：映射和探针证据对不上")

    def test_no_cell_of_agy_devin_zcode_is_left_pending(self):
        evidence = self.evidence_table()
        pending = []
        for harness in PROBED:
            by_cap = self.harness_row(harness)[0]
            for cap in CELLS:
                if cap not in by_cap:
                    pending.append(f"{harness}/{cap}（映射表里没有这一格）")
                    continue
                value = by_cap[cap]
                if value is not None and not cell_names(value):
                    pending.append(f"{harness}/{cap}（是占位或空名单，不是工具名列表也不是 None）")
                elif not str(evidence.get(harness, {}).get(cap, "")).strip():
                    pending.append(f"{harness}/{cap}（{'None' if value is None else '名单'}，没有探针证据编号）")
        self.assertEqual(pending, [], "约定 §4 MR2 句 6：agy/Devin/ZCode 还有待核的格子（探针没跑或没留证据）：\n  " + "\n  ".join(pending))


if __name__ == "__main__":
    unittest.main()
