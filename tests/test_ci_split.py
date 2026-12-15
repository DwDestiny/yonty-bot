"""CI 分片：片数自动算、各片不重复不遗漏、unittest discover 盲区、单片的执行核对。
分法本身断言到具体结果：手动给的片数、每片的文件清单、matrix 和 count 报的片数、命令行转给 run 的参数。

Input:  scripts/ci/split_tests.py；临时目录里的小测试集
Output: unittest 结果
Pos:    tests/ 下测 CI 行为本身的测试
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
sys.path.insert(0, str(ROOT / "scripts"))
import split_tests as ST  # noqa: E402


PASS_TEST = """import unittest
class T(unittest.TestCase):
    def test_x(self):
        pass
"""


def passing_tests(count):
    """一个有 count 条通过用例的测试文件。"""
    return ("import unittest\nclass T(unittest.TestCase):\n"
            + "".join(f"    def test_{i}(self):\n        pass\n" for i in range(count)))


def passing_tests_multi_class(classes):
    """一个有多台测试类的文件：{类名: 条数}。"""
    out = ["import unittest\n"]
    for name, count in classes.items():
        out.append(f"class {name}(unittest.TestCase):\n")
        out.append("".join(f"    def test_{i}(self):\n        pass\n" for i in range(count)))
    return "".join(out)


class SmallRepo:
    """一份可复制 split_tests.py 进去真跑的最小仓库。假的 systemctl 让单片不再包 systemd scope。"""

    def __init__(self, test):
        self.t = tempfile.TemporaryDirectory()
        test.addCleanup(self.t.cleanup)
        self.d = Path(self.t.name)
        (self.d / "scripts" / "ci").mkdir(parents=True)
        (self.d / "tests").mkdir()
        shutil.copy2(ROOT / "scripts" / "ci" / "split_tests.py", self.d / "scripts" / "ci" / "split_tests.py")
        (self.d / "scripts" / "ci" / "test-durations.txt").write_text("", encoding="utf-8")
        fakebin = self.d / "fakebin"
        fakebin.mkdir()
        systemctl = fakebin / "systemctl"
        systemctl.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        systemctl.chmod(0o755)

    def write(self, rel, text):
        path = self.d / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def history(self, *rows):
        """写历史耗时表，每行是“模块 秒 当时的条数”。"""
        self.write("scripts/ci/test-durations.txt", "".join(row + "\n" for row in rows))

    def files(self, *modules):
        """每个模块写一个只有一条通过用例的测试文件。"""
        for module in modules:
            self.write(f"tests/{module}.py", PASS_TEST)

    def cli(self, *args):
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PATH"] = str(self.d / "fakebin") + os.pathsep + env.get("PATH", "")
        return subprocess.run([sys.executable, "scripts/ci/split_tests.py", *args], cwd=self.d, env=env,
                              capture_output=True, text=True, timeout=30)


def plan_modules(text):
    """从 check 打印的分法里读出 {片号: [这一片的测试文件]}。"""
    shards, last = {}, None
    for line in text.splitlines():
        if line.startswith("第 ") and " 片：" in line:
            last = int(line.split(" 片：")[0][2:])
            shards[last] = []
        elif last is not None and line.startswith("  "):
            shards[last] = line.split()
        else:
            last = None
    return shards


class PartitionValidationTest(unittest.TestCase):
    def test_partition_check_rejects_wrong_count_overlap_and_incomplete_union(self):
        every = ["test_a.T.test_one", "test_a.T.test_two"]
        wrong_count = ST.partition_bad({1: every}, every, 2)
        self.assertTrue(any("片数要是 2" in x for x in wrong_count), wrong_count)

        overlap = ST.partition_bad({1: every, 2: every}, every, 2)
        self.assertTrue(any("两两不相交" in x for x in overlap), overlap)

        missing = ST.partition_bad({1: every[:1]}, every, 1)
        self.assertTrue(any("并集不等于 unittest discover 出的全量" in x for x in missing), missing)

    def test_check_rejects_test_file_that_unittest_discover_misses(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", PASS_TEST)
        repo.write("tests/hidden/test_b.py", PASS_TEST)   # hidden 没有 __init__.py，discover 看不到
        r = repo.cli("check", "1")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("hidden/test_b.py", r.stdout)
        self.assertIn("没被 unittest discover 收进来", r.stdout)

    def test_check_accepts_nested_package_that_unittest_discover_sees(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", PASS_TEST)
        repo.write("tests/pkg/__init__.py", "")
        repo.write("tests/pkg/test_b.py", PASS_TEST)
        r = repo.cli("check", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pkg.test_b", r.stdout)


class SplitTest(unittest.TestCase):
    def plan(self):
        return ST.build()

    def test_shards_cover_each_test_once(self):
        part, bad, info = self.plan()
        self.assertEqual(bad, [])
        every = sorted(x for ids in part.values() for x in ids)
        self.assertEqual(len(every), len(set(every)), "各片里有重复编号")
        self.assertEqual(every, sorted(t.id() for t in ST.load()[0]), "各片相加不等于全量")
        self.assertEqual(len(part), info["shard_count"])
        self.assertEqual(info["shard_count"], info["automatic_shard_count"])
        self.assertTrue(all(part.values()), "有空的分片")

    def test_sharding_is_deterministic_and_meets_the_time_budget(self):
        first, bad1, info1 = self.plan()
        second, bad2, info2 = self.plan()
        self.assertEqual((bad1, bad2), ([], []))
        self.assertEqual(first, second, "同一份代码两次分法不一样")
        totals = info1["totals"]
        over = []
        flexible = []
        for shard, total in totals.items():
            modules = info1["modules"][shard]
            single_over = len(modules) == 1 and info1["estimates"][modules[0]] > ST.SHARD_LIMIT
            if total > ST.SHARD_LIMIT and not single_over:
                over.append((shard, round(total), modules))
            if len(modules) > 1:
                flexible.append(total)
        self.assertEqual(over, [], "多文件组成的一片超过每片上限，要增加片数或更新耗时表")
        self.assertLessEqual(max(flexible) - min(flexible), 10, f"多文件组成的各片不均衡：{flexible}")

    def test_matrix_and_count_output_match_automatic_shard_count(self):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ST.matrix()
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["shards"], list(range(1, payload["shard_count"] + 1)))
        self.assertEqual(payload["shard_count"], ST.build()[2]["automatic_shard_count"])

        repo = SmallRepo(self)
        repo.write("tests/test_a.py", PASS_TEST)
        r = repo.cli("matrix")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("保守估", r.stderr, "CI 生成 matrix 时要把没历史耗时的文件写进日志")
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(int(r.stdout.strip()), 1)

    def test_duration_estimate_scales_and_unknown_files_use_conservative_value(self):
        estimates = ST.estimate({"test_a": 10, "test_b": 4}, {"test_a": (10, 5)})
        self.assertEqual(estimates["test_a"], 20, "同一个文件用例数变了，历史耗时按条数比例折算")
        self.assertEqual(estimates["test_b"], 4 * ST.UNKNOWN_TEST_SECONDS, "没有历史的文件按保守单条耗时估")

    def test_bad_duration_rows_are_reported(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "durations.txt"
            path.write_text("test_a 1\ntest_a x 2\ntest_a 1 1\ntest_a 2 1\ntest_b -1 1\n", encoding="utf-8")
            rows, bad = ST.read_durations(str(path))
        self.assertEqual(rows, {"test_a": (1, 1)})
        self.assertEqual(len(bad), 4, bad)
        self.assertTrue(any("不是三列" in x for x in bad))
        self.assertTrue(any("不是整数" in x for x in bad))
        self.assertTrue(any("模块重复" in x for x in bad))
        self.assertTrue(any("条数要大于 0" in x for x in bad))

    def test_over_limit_ignores_single_heavy_file_and_rejects_mixed_shard(self):
        info = {
            "totals": {1: 180, 2: 151, 3: 150},
            "modules": {1: ["test_heavy"], 2: ["test_a", "test_b"], 3: ["test_c", "test_d"]},
            "estimates": {"test_heavy": 180, "test_a": 100, "test_b": 51, "test_c": 100, "test_d": 50},
        }
        bad = ST.over_limit(info)
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("第 2 片", bad[0])

    def test_automatic_count_adds_shards_when_indivisible_files_do_not_fit(self):
        estimates = {"test_a": 80.0, "test_b": 80.0, "test_c": 80.0}
        self.assertEqual(ST.base_shard_count(estimates), 2, "240 秒按 120 秒目标先算出 2 片")
        self.assertEqual(ST.automatic_shard_count(estimates), 3, "3 个 80 秒文件装不进 2 片 150 秒上限，自动再加 1 片")

        mixed = {"test_heavy": 200.0, "test_a": 60.0, "test_b": 60.0}
        self.assertEqual(ST.base_shard_count(mixed), 2, "超上限文件自己占一片，它的时长不再摊进普通片的片数")

    def test_check_accepts_big_unknown_file_and_adds_one_shard(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", passing_tests(20))
        repo.write("tests/test_b.py", passing_tests(20))
        repo.write("scripts/ci/test-durations.txt", "test_a 40 20\ntest_b 40 20\n")
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(int(r.stdout.strip()), 1)

        repo.write("tests/test_newbig.py", passing_tests(25))   # 没历史，25 × 5 = 125 秒；总估值 205 秒，按 120 秒目标要两片
        r = repo.cli("check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("test_newbig", r.stdout)
        self.assertIn("没有历史时长", r.stdout)
        self.assertNotIn("单个测试文件自己超过每片上限", r.stdout)
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(int(r.stdout.strip()), 2, "一个没历史的大测试文件把总估值推过目标值，片数自动加一")

        repo.write("tests/test_huge.py", passing_tests(31))   # 31 × 5 = 155 秒，自己超过每片上限
        r = repo.cli("check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("拆不开仍超每片上限", r.stdout)
        self.assertIn("第 1 片：31 条，1 个文件", r.stdout)
        self.assertNotIn("超过每片上限 150 秒；", r.stdout)
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(int(r.stdout.strip()), 3, "超上限的单个文件再单独占一片，核对不红")

    def test_check_uses_the_manual_shard_count_and_lists_each_shards_files(self):
        repo = SmallRepo(self)
        repo.files("test_a", "test_b")
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(int(r.stdout.strip()), 1)
        r = repo.cli("check", "2")   # 自动是 1 片；手动给 2 就按 2 片分，不是照自动片数分完再报对得上
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("分 2 片", r.stdout)
        self.assertEqual(plan_modules(r.stdout), {1: ["test_a"], 2: ["test_b"]})

    def test_count_and_matrix_report_the_final_count_after_repacking(self):
        repo = SmallRepo(self)
        repo.files("test_a", "test_b", "test_c")
        repo.history("test_a 80 1", "test_b 80 1", "test_c 80 1")   # 起始 2 片装不进上限，自动加到 3 片
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "3", "count 输出加重装后的最终片数，不是起始片数")
        r = repo.cli("matrix")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout), {"shard_count": 3, "shards": [1, 2, 3]}, "片数和片号是同一份分法的")
        r = repo.cli("check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(plan_modules(r.stdout), {1: ["test_a"], 2: ["test_b"], 3: ["test_c"]})

    def test_target_leaves_margin_below_the_limit(self):
        estimates = {"test_a": 75.0, "test_b": 75.0}
        self.assertEqual(ST.base_shard_count(estimates), 2, "合计 150 秒正好压在上限上：目标值比上限低，分两片给估计误差留余量")
        repo = SmallRepo(self)
        repo.files("test_a", "test_b")
        repo.history("test_a 75 1", "test_b 75 1")
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "2")

    def test_starting_count_is_capped_at_the_number_of_files(self):
        estimates = {"test_a": 130.0, "test_b": 130.0}
        self.assertEqual(ST.base_shard_count(estimates), 2, "260 秒按目标要 3 片，但只有 2 个文件；文件不拆，片数封顶在文件数")
        repo = SmallRepo(self)
        repo.files("test_a", "test_b")
        repo.history("test_a 130 1", "test_b 130 1")
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "2", "多算出来的片是空的，count 不能把它报出去")

    def test_heavy_files_take_shards_from_the_slowest(self):
        self.assertEqual(ST.heavy_modules({"test_aaa": 160.0, "test_zzz": 300.0}), ["test_zzz", "test_aaa"])
        repo = SmallRepo(self)
        repo.files("test_aaa", "test_zzz")
        repo.history("test_aaa 160 1", "test_zzz 300 1")
        r = repo.cli("check", "2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(plan_modules(r.stdout), {1: ["test_zzz"], 2: ["test_aaa"]}, "超重文件按预估从慢到快各占一片，最慢的在第 1 片")

    def test_check_reports_a_multi_file_shard_over_the_limit(self):
        repo = SmallRepo(self)
        repo.files("test_a", "test_b")
        repo.history("test_a 100 1", "test_b 100 1")
        r = repo.cli("check", "1")   # 手动只给 1 片：两个文件 200 秒挤在一片，要报出来并红
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(plan_modules(r.stdout), {1: ["test_a", "test_b"]})
        self.assertEqual(r.stdout.splitlines()[-1], "第 1 片预估 200 秒，超过每片上限 150 秒；片数太少或耗时表不准")

    def test_over_limit_file_splits_by_class(self):
        """超过每片上限的多类文件按类拆：check 报出拆开的文件，类单元（模块.类）进分法、整文件单元不再出现。"""
        repo = SmallRepo(self)
        repo.write("tests/test_huge.py", passing_tests_multi_class({"Alpha": 20, "Beta": 20, "Gamma": 20}))
        repo.files("test_small")
        repo.history("test_huge 450 60", "test_small 10 1")
        r = repo.cli("check")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("超过每片上限、按测试类拆到多片的文件：test_huge", r.stdout)
        flat = []
        current = None
        for line in r.stdout.splitlines():
            h = re.match(r"第 (\d+) 片：", line)
            if h:
                current = int(h.group(1))
            elif line.startswith("  ") and current:
                flat += line.split()
        self.assertEqual(sorted(["test_huge.Alpha", "test_huge.Beta", "test_huge.Gamma"]),
                         sorted(u for u in flat if u.startswith("test_huge.")), "三类各是一个单元、不重复")
        self.assertNotIn("test_huge", [u for u in flat if "." not in u], "整文件单元不再出现")
        self.assertEqual(["test_small"], [u for u in flat if u == "test_small"], "不拆的文件照旧整文件一个单元")

    def test_matrix_and_check_survive_a_big_unknown_file_split_by_class(self):
        """没有历史、又大到要按类拆的文件：估时表里只有它各个类的键，列“没有历史时长”时要按整文件的估时算，matrix 和 check 照样出得来。"""
        repo = SmallRepo(self)
        repo.write("tests/test_big.py", passing_tests_multi_class({"Alpha": 20, "Beta": 20}))   # 40 条 × 5 秒 = 200 秒，超过每片上限，按类拆；没有历史
        repo.files("test_small")
        for cmd in ("matrix", "check"):
            with self.subTest(cmd=cmd):
                r = repo.cli(cmd)
                self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        r = repo.cli("matrix")
        shards = json.loads(r.stdout)
        self.assertEqual(shards["shards"], list(range(1, shards["shard_count"] + 1)))
        r = repo.cli("check")
        self.assertIn("超过每片上限、按测试类拆到多片的文件：test_big", r.stdout)
        self.assertIn("没有历史时长、按每条 5 秒保守估的文件：test_big（40 条，估 200 秒）、test_small", r.stdout)
        flat = [u for units in plan_modules(r.stdout).values() for u in units]
        self.assertIn("test_big.Alpha", flat, r.stdout)
        self.assertIn("test_big.Beta", flat, r.stdout)

    def test_split_shard_union_is_the_whole_file_and_classes_never_split(self):
        """拆类的分法在测试编号层面：全文件 60 条正好铺满各片、没有编号跨片重复、同一类的编号落在同一片。"""
        repo = SmallRepo(self)
        repo.write("tests/test_huge.py", passing_tests_multi_class({"Alpha": 20, "Beta": 20, "Gamma": 20}))
        repo.files("test_small")
        repo.history("test_huge 450 60", "test_small 10 1")
        r = repo.cli("check", "4")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        total_line = r.stdout.splitlines()[0]
        self.assertIn("全量 61 条", total_line)
        counts = {}
        for line in r.stdout.splitlines():
            h = re.match(r"第 (\d+) 片：(\d+) 条", line)
            if h: counts[int(h.group(1))] = int(h.group(2))
        self.assertEqual(61, sum(counts.values()), "各片条数相加等于全量：不重不漏")
        per_shard = {}
        current = None
        for line in r.stdout.splitlines():
            h = re.match(r"第 (\d+) 片：", line)
            if h: current = int(h.group(1))
            elif line.startswith("  ") and current:
                for u in line.split():
                    if u.startswith("test_huge."):
                        self.assertNotIn(u, per_shard, "同一个类不拆到两片")
                        per_shard[u] = current
        self.assertEqual(3, len(per_shard), "三个类单元都在分法里")

    def test_class_level_history_scales_by_class(self):
        """时长表里有 模块.类 行：这一类按它自己的秒数折算，不再按比例分摊文件耗时。"""
        rows = {"test_huge": (450, 60), "test_huge.Alpha": (300, 20)}
        every = [f"test_huge.{c}.test_{i}" for c, n in (("Alpha", 20), ("Beta", 20), ("Gamma", 20)) for i in range(n)]
        counts = {"test_huge": 60}
        units, unit_ids, module_est, split_list = ST.build_units(every, counts, rows)
        self.assertEqual(["test_huge"], split_list)
        self.assertEqual(300.0, units["test_huge.Alpha"], "类级行按条数折算（这里条数没变）")
        self.assertEqual(150.0, units["test_huge.Beta"], "没有类级行的按比例分摊文件预估")
        self.assertEqual(sorted(every), sorted(x for ids in unit_ids.values() for x in ids), "单元并集等于全集")

    def test_check_explains_manual_count_below_heavy_files_plus_one(self):
        repo = SmallRepo(self)
        repo.files("test_a", "test_b", "test_c")
        repo.history("test_a 200 1", "test_b 160 1", "test_c 10 1")
        r = repo.cli("check", "2")   # 两个超重文件各占一片，剩下的 test_c 至少还要一片
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(plan_modules(r.stdout), {1: ["test_a"], 2: ["test_b", "test_c"]})
        self.assertEqual(r.stdout.splitlines()[-2:], [
            "超过每片上限、拆不开的单元各占一片，剩余单元至少还要一片；片数至少是 3，收到 2",
            "第 2 片预估 170 秒，超过每片上限 150 秒；片数太少或耗时表不准",
        ])

    def test_over_limit_rejects_mixed_shard_with_a_heavy_file(self):
        estimates = {"test_h": 200.0, "test_a": 60.0}
        for first, second in (("test_h", "test_a"), ("test_a", "test_h")):
            info = {"totals": {1: 260}, "modules": {1: [first, second]}, "estimates": estimates}
            bad = ST.over_limit(info)
            self.assertEqual(len(bad), 1, f"超重文件和别的文件挤在同一片（{first} 在前），不算它自己撑起来的：{bad}")
            self.assertIn("第 1 片预估 260 秒", bad[0])
        alone = {"totals": {1: 200, 2: 60}, "modules": {1: ["test_h"], 2: ["test_a"]}, "estimates": estimates}
        self.assertEqual(ST.over_limit(alone), [], "单个超重文件自己占一片仍不报")


class RunShardTest(unittest.TestCase):
    def test_run_passes_on_small_fixture(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", PASS_TEST)
        r = repo.cli("run", "1", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("编号一致", r.stdout)

    def test_run_passes_the_manual_shard_count_to_run(self):
        repo = SmallRepo(self)
        repo.files("test_a", "test_b")   # 自动是 1 片
        r = repo.cli("run", "2", "2")   # 按手动的 2 片，第 2 片只有 test_b
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual({x.split()[-3] for x in r.stdout.splitlines() if "  rc=" in x}, {"test_b"}, "只跑第 2 片的文件")
        self.assertIn("rc=0  test_b  1/1 条", r.stdout)
        self.assertIn("该跑 1 条，跑到 1 条，编号一致", r.stdout)

        quiet = contextlib.ExitStack()   # main 会改 sys.path[0]；参数不对时它自己往 stdout、stderr 打印
        with quiet:
            quiet.enter_context(mock.patch.object(sys, "path", sys.path[:]))
            quiet.enter_context(contextlib.redirect_stdout(io.StringIO()))
            quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
            with mock.patch.object(ST, "run", return_value=0) as run:
                self.assertEqual(ST.main(["run", "2", "2"]), 0)
                run.assert_called_once_with(2, 2)
                run.reset_mock()
                self.assertEqual(ST.main(["run", "1"]), 0)
                run.assert_called_once_with(1, None)
                run.reset_mock()
                for argv in (["run", "1", "0"], ["run", "x", "2"], ["run", "1", "2", "3"]):
                    self.assertEqual(ST.main(argv), 2, argv)
                run.assert_not_called()

    def test_run_fails_when_ran_ids_differ_from_expected_ids(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", """import unittest
from pathlib import Path
p = Path(__file__).with_name("imports")
try:
    n = int(p.read_text())
except Exception:
    n = 0
p.write_text(str(n + 1))
class T(unittest.TestCase):
    def test_one(self):
        pass
    def test_two(self):
        pass
def flat(suite):
    for x in suite:
        if isinstance(x, unittest.TestSuite):
            yield from flat(x)
        else:
            yield x
def load_tests(loader, tests, pattern):
    xs = list(flat(tests))
    return unittest.TestSuite(xs if n == 0 else xs[:1])
""")
        r = repo.cli("run", "1", "1")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("编号对不上", r.stdout)
        self.assertIn("rc=0  test_a  1/2 条", r.stdout)

    def test_run_accepts_nested_package_that_unittest_discover_sees(self):
        repo = SmallRepo(self)
        repo.write("tests/pkg/__init__.py", "")
        repo.write("tests/pkg/test_b.py", PASS_TEST)
        r = repo.cli("run", "1", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pkg.test_b  1/1 条", r.stdout)

    def test_run_fails_when_a_test_is_skipped(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", """import unittest
class T(unittest.TestCase):
    @unittest.skip("故意")
    def test_x(self):
        pass
""")
        r = repo.cli("run", "1", "1")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("test_a.T.test_x", r.stdout)
        self.assertIn("故意", r.stdout)


if __name__ == "__main__":
    unittest.main()
