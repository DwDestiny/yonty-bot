"""任务运行日志留存：终态压缩成 gzip、摘要接住复盘和花费估算、重做合并多轮、过期只删压缩包。不连 IM、不调真 Claude。

Input:  scripts/scaffold.py 生成的临时实例；手工造的小 stream.log
Output: unittest 结果
Pos:    tests/ 下按功能放的测试
"""
import copy
import gzip
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_accept_flow import Inst  # noqa: E402


def usage(mid, model="claude-sonnet-4-5", input_tokens=1000, output_tokens=1000):
    return {"type": "assistant", "message": {"id": mid, "model": model, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
            "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}}


def result(ms, usd):
    return {"type": "result", "duration_ms": ms, "total_cost_usd": usd, "result": "完了", "is_error": False}


class TaskStreamArchiveTest(unittest.TestCase):
    def write_stream(self, e, tid, objs):
        data = "".join(json.dumps(o, ensure_ascii=False, separators=(",", ":")) + "\n" for o in objs).encode("utf-8")
        Path(e.t.tdir(tid), "stream.log").write_bytes(data)
        return data

    def board_row(self, e, tid):
        class Board: pass
        e.b.BOARD = Board(); e.b.BOARD.cache = {}
        e.b.CFG["feishu_tasks"] = {"board": {"retro": True}}
        return copy.deepcopy(e.b.board_rows()[tid])

    def test_facts_cost_and_board_are_identical_after_compression(self):
        e = Inst(self)
        x = e.task(title="日志压缩")
        tid = x["id"]
        objs = [usage("before"), result(120000, 0.5), usage("tail")]
        self.write_stream(e, tid, objs)
        e.t.update(tid, status="done")
        logp = os.path.join(e.t.tdir(tid), "stream.log")
        facts_before = e.b.retro.facts(e.t.load(tid), e.t.events(tid), e.t.inbox_items(tid), logp, {})
        tail_before = e.t.stream_tail_usage(tid)
        row_before = self.board_row(e, tid)
        mtime_before = e.t.stream_mtime(tid)

        self.assertTrue(e.t.stream_finalize(tid))
        self.assertFalse(os.path.exists(logp))
        self.assertTrue(os.path.exists(logp + ".gz"))
        self.assertTrue(os.path.exists(os.path.join(e.t.tdir(tid), "stream.summary.json")))

        self.assertEqual(facts_before, e.b.retro.facts(e.t.load(tid), e.t.events(tid), e.t.inbox_items(tid), logp, {}))
        self.assertEqual(tail_before, e.t.stream_tail_usage(tid))
        self.assertEqual(row_before, self.board_row(e, tid))
        self.assertEqual(mtime_before, e.t.stream_mtime(tid), "压缩动作本身不能变成任务的最近动静")

    def test_killed_cost_estimate_is_identical_after_compression(self):
        e = Inst(self)
        a, b = e.task(title="压缩前"), e.task(title="压缩后")
        objs = [result(1000, 0.1), usage("tail", input_tokens=2000, output_tokens=3000)]
        self.write_stream(e, a["id"], objs); self.write_stream(e, b["id"], objs)
        e.t.charge_killed(a["id"])
        before = e.t.load(a["id"]).get("cost")
        e.t.update(b["id"], status="done")
        self.assertTrue(e.t.stream_finalize(b["id"]))
        e.t.charge_killed(b["id"])
        after = e.t.load(b["id"]).get("cost")
        self.assertGreater(before or 0, 0)
        self.assertEqual(before, after)

    def test_redo_rounds_merge_without_losing_old_numbers_or_compressed_text(self):
        e = Inst(self)
        x = e.task(title="重做合并")
        tid = x["id"]
        first = self.write_stream(e, tid, [result(60000, 0.2), usage("oldtail")])
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))

        e.t.update(tid, status="approved")
        e.t.update(tid, status="running")
        second = self.write_stream(e, tid, [result(90000, 0.3), usage("newtail")])
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))

        s = e.t.stream_summary_read(tid)
        self.assertEqual(len(s["rounds"]), 2)
        self.assertEqual(s["results"], [[60000, 0.2], [90000, 0.3]])
        self.assertIn("oldtail", s["rounds"][0]["killed"])
        self.assertIn("newtail", s["rounds"][1]["killed"])
        self.assertEqual(list(s["killed"]), ["newtail"], "展开后的尾部用量跟整段原文一样：最后一个 result 之后只有新一轮")
        gz = os.path.join(e.t.tdir(tid), "stream.log.gz")
        self.assertEqual(gzip.decompress(Path(gz).read_bytes()), first + second)

    def test_identical_redo_logs_are_still_two_rounds(self):
        e = Inst(self)
        x = e.task(title="相同日志重做")
        tid = x["id"]
        objs = [result(1000, 0.1)]
        first = self.write_stream(e, tid, objs)
        os.utime(os.path.join(e.t.tdir(tid), "stream.log"), (1000000000, 1000000000))
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))
        e.t.update(tid, status="approved"); e.t.update(tid, status="running")
        second = self.write_stream(e, tid, objs)
        self.assertEqual(first, second)
        os.utime(os.path.join(e.t.tdir(tid), "stream.log"), (1000000100, 1000000100))
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))
        s = e.t.stream_summary_read(tid)
        self.assertEqual(len(s["rounds"]), 2)
        self.assertEqual(s["results"], [[1000, 0.1], [1000, 0.1]])

    def test_expired_gzip_is_removed_but_summary_stays(self):
        e = Inst(self)
        x = e.task(title="过期清理")
        tid = x["id"]
        self.write_stream(e, tid, [result(1000, 0.1)])
        old = time.time() - 31 * 86400
        os.utime(os.path.join(e.t.tdir(tid), "stream.log"), (old, old))
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))
        gz = e.t.stream_paths(tid)[1]
        summary = os.path.join(e.t.tdir(tid), "stream.summary.json")
        self.assertTrue(e.t.stream_clean(tid, now=time.time()), "补压缩一件早就结束的老任务，不能从压缩当天重新算 30 天")
        self.assertFalse(os.path.exists(gz))
        self.assertTrue(os.path.exists(summary))

    def test_sweep_backfills_finished_tasks_in_batches(self):
        e = Inst(self)
        xs = [e.task(title=f"老任务{i}") for i in range(3)]
        for x in xs:
            self.write_stream(e, x["id"], [result(1000, 0.1)])
            e.t.update(x["id"], status="done")
        self.assertEqual(e.t.stream_sweep(limit=2), 2)
        compressed = [not os.path.exists(os.path.join(e.t.tdir(x["id"]), "stream.log")) for x in xs]
        self.assertEqual(compressed.count(True), 2)
        self.assertEqual(e.t.stream_sweep(limit=2), 1)
        self.assertTrue(all(not os.path.exists(os.path.join(e.t.tdir(x["id"]), "stream.log")) for x in xs))

    def test_large_log_compresses_below_one_fifth(self):
        e = Inst(self)
        x = e.task(title="大日志")
        tid = x["id"]
        objs = []
        for i in range(1200):
            objs.append({"type": "assistant", "message": {"id": f"m{i}", "model": "claude-sonnet-4-5", "usage": {"input_tokens": 10, "output_tokens": 10},
                                                          "content": "重复的工具输出和上下文，占掉运行日志的大部分体积。" * 8}})
        data = self.write_stream(e, tid, objs)
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))
        gz = os.path.join(e.t.tdir(tid), "stream.log.gz")
        ratio = os.path.getsize(gz) / len(data)
        print(f"STREAM-RATIO raw={len(data)} gz={os.path.getsize(gz)} ratio={ratio:.4f}")
        self.assertLess(ratio, 0.2)


if __name__ == "__main__":
    unittest.main()
