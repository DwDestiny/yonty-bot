"""CI 分片和跳过判断：纯文档识别、三种触发的对比基准、tree 通过记录、各片测试不重复不遗漏。

Input:  scripts/ci/ci_changes.py、scripts/ci/split_tests.py；临时 git 仓库
Output: unittest 结果
Pos:    tests/ 下测 CI 行为本身的测试
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
sys.path.insert(0, str(ROOT / "scripts"))
import ci_changes as CC  # noqa: E402
import split_tests as ST  # noqa: E402


class DocsOnlyTest(unittest.TestCase):
    def test_doc_paths(self):
        good = ["docs/ci.md", "docs/assets/hero/x.svg", "README.md", "CHANGELOG.md", ".github/ISSUE_TEMPLATE/bug_report.yml", ".github/ISSUE_TEMPLATE.md", ".github/PULL_REQUEST_TEMPLATE.md"]
        self.assertTrue(CC.docs_only(good))
        self.assertTrue(CC.docs_only(["docs/x.md"]))

    def test_counterexamples_are_not_docs_only(self):
        for files in (["app/x.py", "docs/y.md"], ["tests/test_x.py"], [".github/workflows/ci.yml"], ["app/docs-agent/准则.md"], ["scripts/ci/split_tests.py"], []):
            with self.subTest(files=files):
                self.assertFalse(CC.docs_only(files))


class ScanRepo:
    def __init__(self, test):
        self.t = tempfile.TemporaryDirectory(); test.addCleanup(self.t.cleanup)
        self.d = self.t.name
        self.git("init", "-q", "-b", "main")
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
            self.git("config", k, v)

    def git(self, *a):
        return subprocess.run(["git", *a], cwd=self.d, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, path, text, message="x"):
        p = Path(self.d, path); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding="utf-8")
        self.git("add", path); self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def scan(self, event, ref, **kw):
        env = {"GITHUB_EVENT_NAME": event, "GITHUB_REF": ref, "CI_TOKEN": "", "GITHUB_REPOSITORY": "", "INPUT_FULL": ""}
        env.update(kw)
        return CC.scan_dir(self.d, env)


class ScanBaseTest(unittest.TestCase):
    def test_push_main_compares_with_before(self):
        r = ScanRepo(self); first = r.commit("app/x.py", "x=1\n"); r.commit("docs/y.md", "文档\n")
        out = r.scan("push", "refs/heads/main", EVENT_BEFORE=first)
        self.assertEqual((out["docs_only"], out["run_full"]), ("1", "0"))
        r.commit("app/x.py", "x=2\n")
        out = r.scan("push", "refs/heads/main", EVENT_BEFORE=first)
        self.assertEqual((out["docs_only"], out["run_full"]), ("0", "1"), "app+x.py 和文档一起改也不算纯文档")

    def test_push_ci_branch_and_dispatch_compare_with_main(self):
        r = ScanRepo(self); base = r.commit("app/x.py", "x=1\n"); r.git("update-ref", "refs/remotes/origin/main", base)
        r.git("checkout", "-q", "-b", "ci/demo"); r.commit("docs/y.md", "文档\n")
        for event, ref in (("push", "refs/heads/ci/demo"), ("workflow_dispatch", "refs/heads/ci/demo")):
            with self.subTest(event):
                out = r.scan(event, ref, EVENT_BEFORE=r.git("rev-parse", "HEAD~1"))
                self.assertEqual((out["docs_only"], out["run_full"]), ("1", "0"))

    def test_pull_request_compares_with_pr_base_and_empty_diff_is_not_docs(self):
        r = ScanRepo(self); base = r.commit("app/x.py", "x=1\n"); r.commit("docs/y.md", "文档\n")
        out = r.scan("pull_request", "refs/pull/1/merge", PR_BASE=base)
        self.assertEqual((out["docs_only"], out["run_full"]), ("1", "0"))
        out = r.scan("pull_request", "refs/pull/1/merge", PR_BASE=base, INPUT_FULL="true")
        self.assertEqual((out["docs_only"], out["run_full"]), ("1", "1"), "full=true 时仍识别纯文档，但强制跑全量")
        r.git("update-ref", "refs/remotes/origin/main", "HEAD")
        out = r.scan("workflow_dispatch", "refs/heads/main")
        self.assertEqual((out["docs_only"], out["run_full"]), ("0", "1"), "手动重跑 main 没有改动文件，不能按纯文档跳过")

    def test_uncomparable_diff_runs_full_and_pages(self):
        r = ScanRepo(self); r.commit("docs/y.md", "文档\n")
        out = r.scan("push", "refs/heads/main", EVENT_BEFORE="0" * 40)
        self.assertEqual((out["run_full"], out["pages"]), ("1", "1"), "比不出差异时全量测试和页面检查都按最保守处理")


class PassedTreeTest(unittest.TestCase):
    def test_full_ci_passed_requires_real_test_jobs(self):
        legacy = [{"name": "tests", "conclusion": "success"}, {"name": "sandbox", "conclusion": "success"}]
        self.assertTrue(CC.full_ci_passed(legacy))
        for jobs in (
            [{"name": "tests", "conclusion": "skipped"}, {"name": "sandbox", "conclusion": "success"}],
            [{"name": "tests", "conclusion": "success"}, {"name": "sandbox", "conclusion": "success"}, {"name": "hosted", "conclusion": "skipped"}],
        ):
            self.assertFalse(CC.full_ci_passed(jobs))
        new = legacy + [{"name": "hosted", "conclusion": "success"}]
        self.assertTrue(CC.full_ci_passed(new))

    def test_full_ci_passed_with_shards_requires_every_shard(self):
        jobs = [{"name": f"tests-{i}", "conclusion": "success"} for i in range(1, ST.SHARD_COUNT + 1)]
        self.assertTrue(CC.full_ci_passed(jobs))
        for bad in ("skipped", "failure", "cancelled"):
            one = [dict(x) for x in jobs]; one[2]["conclusion"] = bad
            self.assertFalse(CC.full_ci_passed(one), bad)

    def test_tree_already_passed_matches_only_full_runs(self):
        tree = "a" * 40
        def fetch(url):
            if url.endswith("runs?status=success&per_page=30"):
                return {"workflow_runs": [{"id": 7, "head_sha": "b" * 40, "head_commit": {"tree_id": tree}, "html_url": "https://example.test/run/7"},
                                          {"id": 8, "head_sha": "c" * 40, "head_commit": {"tree_id": tree}, "html_url": "https://example.test/run/8"}]}
            if "/actions/runs/7/" in url:
                return {"jobs": [{"name": "tests", "conclusion": "skipped"}, {"name": "sandbox", "conclusion": "success"}]}
            if "/actions/runs/8/" in url:
                return {"jobs": [{"name": "tests", "conclusion": "success"}, {"name": "sandbox", "conclusion": "success"}]}
            raise AssertionError(url)
        ok, note = CC.tree_already_passed(tree, "o/r", "token", fetch=fetch)
        self.assertTrue(ok, note); self.assertIn("同一份代码已在", note)

    def test_tree_can_come_from_commit_api(self):
        tree, sha = "a" * 40, "c" * 40
        def fetch(url):
            if "workflow_runs" in url or url.endswith("runs?status=success&per_page=30"):
                return {"workflow_runs": [{"id": 8, "head_sha": sha}]}
            if url.endswith("/commits/" + sha):
                return {"commit": {"tree": {"sha": tree}}}
            if "/actions/runs/8/" in url:
                return {"jobs": [{"name": "tests", "conclusion": "success"}, {"name": "sandbox", "conclusion": "success"}]}
            raise AssertionError(url)
        ok, note = CC.tree_already_passed(tree, "o/r", "token", fetch=fetch)
        self.assertTrue(ok, note)

    def test_tree_query_failure_means_not_passed(self):
        def fetch(url): raise OSError("offline")
        ok, note = CC.tree_already_passed("a" * 40, "o/r", "token", fetch=fetch)
        self.assertFalse(ok); self.assertIn("失败", note)


class SplitTest(unittest.TestCase):
    def plan(self):
        return ST.build()

    def test_shards_cover_each_test_once(self):
        part, bad, info = self.plan()
        self.assertEqual(bad, [])
        every = sorted(x for ids in part.values() for x in ids)
        self.assertEqual(len(every), len(set(every)), "各片里有重复编号")
        self.assertEqual(every, sorted(t.id() for t in ST.load()[0]), "各片相加不等于全量")
        self.assertEqual(len(part), ST.SHARD_COUNT)
        self.assertTrue(all(part.values()), "有空的分片")

    def test_sharding_is_deterministic_and_meets_the_time_budget(self):
        first, bad1, info1 = self.plan()
        second, bad2, info2 = self.plan()
        self.assertEqual((bad1, bad2), ([], []))
        self.assertEqual(first, second, "同一份代码两次分法不一样")
        totals = list(info1["totals"].values())
        self.assertLessEqual(max(totals), 240, "最慢一片的预估超过 4 分钟，要增加片数或更新耗时表")
        self.assertLessEqual(max(totals) - min(totals), 10, f"各片不均衡：{totals}")

    def test_matrix_output_matches_configured_shard_count(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ST.matrix()
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue()), list(range(1, ST.SHARD_COUNT + 1)))

    def test_duration_estimate_scales_and_unknown_files_use_average(self):
        estimates, avg = ST.estimate({"test_a": 10, "test_b": 4}, {"test_a": (10, 5)})
        self.assertEqual(avg, 2)
        self.assertEqual(estimates["test_a"], 20, "同一个文件用例数变了，历史耗时按条数比例折算")
        self.assertEqual(estimates["test_b"], 8, "没有历史的文件按平均单条耗时估")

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


if __name__ == "__main__":
    unittest.main()
