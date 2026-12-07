"""CI 分片：片数自动算、各片不重复不遗漏、unittest discover 盲区、单片的执行核对。

Input:  scripts/ci/split_tests.py；临时目录里的小测试集
Output: unittest 结果
Pos:    tests/ 下测 CI 行为本身的测试
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def cli(self, *args):
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PATH"] = str(self.d / "fakebin") + os.pathsep + env.get("PATH", "")
        return subprocess.run([sys.executable, "scripts/ci/split_tests.py", *args], cwd=self.d, env=env,
                              capture_output=True, text=True, timeout=30)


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
        self.assertIn("单个测试文件自己超过每片上限", r.stdout)
        self.assertIn("第 1 片：31 条，1 个文件", r.stdout)
        self.assertNotIn("超过每片上限 150 秒；", r.stdout)
        r = repo.cli("count")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(int(r.stdout.strip()), 3, "超上限的单个文件再单独占一片，核对不红")


class RunShardTest(unittest.TestCase):
    def test_run_passes_on_small_fixture(self):
        repo = SmallRepo(self)
        repo.write("tests/test_a.py", PASS_TEST)
        r = repo.cli("run", "1", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("编号一致", r.stdout)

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
