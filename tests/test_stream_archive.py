"""任务运行日志留存：终态压缩成 gzip、摘要接住复盘和花费估算、重做合并多轮、过期只删压缩包。不连 IM、不调真 Claude。

Input:  scripts/scaffold.py 生成的临时实例；手工造的小 stream.log
Output: unittest 结果
Pos:    tests/ 下按功能放的测试
"""
import copy
import errno
import fcntl
import gzip
import json
import os
import shutil
import signal
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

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

    def two_rounds(self, e, second_objs):
        """第一轮已经压好；重开后第二轮原文落地并进终态，但还没压。返回 (任务号, 第一轮字节, 第二轮字节)。"""
        x = e.task(title="压缩重试")
        tid = x["id"]
        first = self.write_stream(e, tid, [result(60000, 0.2), usage("oldtail")])
        e.t.update(tid, status="done")
        self.assertTrue(e.t.stream_finalize(tid))
        e.t.update(tid, status="approved")
        e.t.update(tid, status="running")
        second = self.write_stream(e, tid, second_objs)
        e.t.update(tid, status="done")
        return tid, first, second

    def gz_text(self, e, tid):
        return gzip.decompress(Path(e.t.stream_paths(tid)[1]).read_bytes())

    def tmp_names(self, e, tid):
        return [p for p in os.listdir(e.t.tdir(tid)) if p.startswith("stream.log.gz.") and p.endswith(".tmp")]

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

    def test_service_killed_mid_compression_retry_preserves_round2_raw(self):
        """第二轮压缩中途服务被杀：已落的是“未进压缩包”的半截摘要。重试要重压第二轮，不能照半截摘要删原文；留下的压缩临时文件也要清掉。"""
        e = Inst(self)
        tid, first, second = self.two_rounds(e, [result(90000, 0.3), usage("newtail")])
        real_copy = shutil.copyfileobj
        pid = os.fork()
        if pid == 0:   # 子进程扮服务：落完摘要，复制完旧压缩包、正要压第二轮时被 SIGKILL
            try:
                calls = []
                def copying(src, dst, n=-1):
                    calls.append(1)
                    if len(calls) == 2: os.kill(os.getpid(), signal.SIGKILL)
                    return real_copy(src, dst, n)
                shutil.copyfileobj = copying
                e.t.stream_finalize(tid)
                os._exit(1)
            except BaseException:
                os._exit(2)
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFSIGNALED(status), f"子进程没有被杀，退出状态 {status}")
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
        pre = e.t.stream_summary_read(tid)
        self.assertEqual(len(pre.get("rounds") or []), 2, "断掉之前摘要已经记了第二轮")
        self.assertNotIn("gz_bytes", pre["rounds"][-1], "这轮还没进压缩包，摘要不能有归档记号")
        self.assertTrue(self.tmp_names(e, tid), "被杀时应该留下一个没写完的压缩临时文件")

        self.assertTrue(e.t.stream_finalize(tid))
        self.assertEqual(self.gz_text(e, tid), first + second, "重试后两轮原文都要在压缩包里")
        self.assertEqual(self.tmp_names(e, tid), [], "重试前清掉上次被杀留下的压缩临时文件")
        self.assertEqual(e.t.stream_summary_read(tid)["results"], [[60000, 0.2], [90000, 0.3]])

    def test_enospc_once_then_retry_preserves_round2_raw(self):
        """压缩时磁盘满报一次错：下一拍重试同样不能把没进压缩包的第二轮原文删掉。"""
        e = Inst(self)
        tid, first, second = self.two_rounds(e, [result(90000, 0.3), usage("newtail")])
        with mock.patch.object(e.t.fsio, "atomic_writer", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            with self.assertRaises(OSError): e.t.stream_finalize(tid)
        self.assertTrue(os.path.exists(e.t.stream_paths(tid)[0]))

        self.assertTrue(e.t.stream_finalize(tid))
        self.assertEqual(self.gz_text(e, tid), first + second)
        self.assertEqual(e.t.stream_summary_read(tid)["results"], [[60000, 0.2], [90000, 0.3]])

    def test_failed_attempt_then_appended_round_does_not_double_count_results(self):
        """第一次压缩落完摘要就断，之后新的一轮接写在同一份原文上：半截摘要要丢掉，不能把前半段 result 再算一遍。"""
        e = Inst(self)
        x = e.task(title="断后续写")
        tid = x["id"]
        first = self.write_stream(e, tid, [result(60000, 0.2)])
        e.t.update(tid, status="done")
        with mock.patch.object(e.t.fsio, "atomic_writer", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            with self.assertRaises(OSError): e.t.stream_finalize(tid)
        e.t.update(tid, status="approved")
        e.t.update(tid, status="running")
        second = json.dumps(result(30000, 0.3), ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with open(os.path.join(e.t.tdir(tid), "stream.log"), "ab") as f: f.write(second)
        e.t.update(tid, status="done")

        self.assertTrue(e.t.stream_finalize(tid))
        self.assertEqual(e.t.stream_summary_read(tid)["results"], [[60000, 0.2], [30000, 0.3]])
        self.assertEqual(self.gz_text(e, tid), first + second)

    def test_failed_status_while_writer_alive_does_not_compress_or_delete(self):
        """按失败收是先置 failed 再停进程：进程还活着时不压不删，等它退出后再压。"""
        e = Inst(self)
        x = e.task(title="失败时还在写")
        tid = x["id"]
        self.write_stream(e, tid, [result(1000, 0.1)])
        logp = e.t.stream_paths(tid)[0]
        with mock.patch.object(e.t, "alive", return_value=True):
            e.t.update(tid, status="failed")
            self.assertFalse(e.t.stream_finalize(tid), "执行进程还活着：不能压缩，更不能删原文")
            self.assertTrue(os.path.exists(logp))
        self.assertTrue(e.t.stream_finalize(tid), "进程停了以后照常压缩")

    def test_cancelled_cloud_task_has_no_local_writer_and_compresses(self):
        """云端例程不写本机 stream.log：取消后没有本地写端要等，已有的原文照常归档。"""
        e = Inst(self)
        x = e.task(title="云端取消")
        tid = x["id"]
        self.write_stream(e, tid, [result(1000, 0.1)])
        e.t.update(tid, status="cancelled", exec="cloud", cloud={"id": "c1"}, unit=None, pid=None)
        self.assertTrue(e.t.stream_finalize(tid))

    def test_troubleshooting_hint_points_at_archive_that_survives_compression(self):
        """异常退出回报里的排障路径要指压缩包：任务进终态后原文会被删掉，写原文路径几秒后就失效。"""
        e = Inst(self)
        x = e.task(title="排障路径")
        tid = x["id"]
        self.write_stream(e, tid, [result(1000, 0.1)])
        hint = e.t.stream_display_path(tid)
        self.assertEqual(hint, f"state/tasks/{tid}/stream.log.gz")
        e.t.update(tid, status="failed")
        self.assertEqual(e.t.stream_sweep(), 1)
        self.assertTrue(os.path.exists(os.path.join(e.t.ROOT, hint)))

    def test_recurring_task_expires_old_rounds_without_losing_recent_round(self):
        """反复运行的任务按轮过期：老的 gzip 成员从前面剪掉，新一轮原文和全部摘要数字都留下。"""
        e = Inst(self)
        tid, first, second = self.two_rounds(e, [result(90000, 0.3), usage("newtail")])
        self.assertTrue(e.t.stream_finalize(tid))
        sp = e.t.stream_paths(tid)[2]
        s = e.t.stream_summary_read(tid)
        s["rounds"][0]["mtime"] = time.time() - 400 * 86400
        Path(sp).write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")

        self.assertTrue(e.t.stream_clean(tid, now=time.time()))
        self.assertEqual(self.gz_text(e, tid), second, "过期只剪掉第一轮，最近一轮原文还在压缩包里")
        out = e.t.stream_summary_read(tid)
        self.assertEqual(out["results"], [[60000, 0.2], [90000, 0.3]], "原文过期不清复盘和花费要用的摘要数字")
        self.assertTrue(out["rounds"][0].get("gz_dropped"))
        self.assertNotIn("gz_dropped", out["rounds"][1])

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

    def test_sweep_first_round_after_task_cursor_backfills_preexisting_tasks(self):
        """重启后先开 task 轮、压缩巡检的 stream 游标才第一次开轮：第一轮不依赖已被剪掉的改动账，照样补压盘上已有的终态原文。"""
        e = Inst(self)
        xs = [e.task(title=f"重启前老任务{i}") for i in range(3)]
        for x in xs:
            self.write_stream(e, x["id"], [result(1000, 0.1)])
            e.t.update(x["id"], status="done")
        e.t._IDX = None; e.t._STREAM_PENDING.clear()   # 服务重启：内存索引、游标和重试集都重建
        with e.t.snapshot("task"): pass   # 生产里 task 循环先开轮；第一代改动账到这里就被剪掉
        self.assertEqual(e.t.stream_sweep(limit=2), 2)
        self.assertEqual(e.t.stream_sweep(limit=2), 1)
        for x in xs:
            self.assertFalse(os.path.exists(os.path.join(e.t.tdir(x["id"]), "stream.log")), "后开轮的 stream 第一轮要看到重启前已有的终态任务")
            self.assertTrue(os.path.exists(os.path.join(e.t.tdir(x["id"]), "stream.log.gz")))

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


    def slow_copy(self, started, release):
        real = shutil.copyfileobj
        def slow(src, dst, n):
            started.set()
            self.assertTrue(release.wait(15), '测试自己卡住了')
            return real(src, dst, n)
        return slow

    def test_update_not_blocked_while_compressing(self):
        """压缩在任务锁外做：压缩线程已经吃进大文件时，这件任务的 tasks.update 不等压缩完，照常立刻落锁返回。"""
        e = Inst(self)
        x = e.task(title="压的时候还要记账"); tid = x["id"]
        self.write_stream(e, tid, [result(1000, 0.1), usage("m1")])
        e.t.update(tid, status="done")
        started, release = threading.Event(), threading.Event()
        with mock.patch.object(shutil, "copyfileobj", self.slow_copy(started, release)):
            th = threading.Thread(target=e.t.stream_finalize, args=(tid,), daemon=True)
            th.start()
            self.assertTrue(started.wait(5), "前提：压缩已经开始")
            t0 = time.time()
            e.t.update(tid, _touch=False, posted=1)   # 压缩还在半空：这一笔不该等它
            dt = time.time() - t0
            self.assertLess(dt, 2, f"压缩期间 tasks.update 被堵了 {dt:.1f} 秒")
            release.set(); th.join(15)
        self.assertFalse(th.is_alive(), "压缩线程没收尾")
        self.assertTrue(os.path.exists(e.t.stream_paths(tid)[1]), "放开以后压缩照常完成")

    def test_appended_during_compression_keeps_everything(self):
        """压缩期间原文被追加：核对快照不一致，丢掉临时包、原文一个字节不动；下一拍重压缩，压缩包里原文和追加都在。"""
        e = Inst(self)
        x = e.task(title="压到一半又写了"); tid = x["id"]
        first = self.write_stream(e, tid, [result(1000, 0.1), usage("m1")])
        e.t.update(tid, status="done")
        started, release = threading.Event(), threading.Event()
        path = e.t.stream_paths(tid)[0]
        with mock.patch.object(shutil, "copyfileobj", self.slow_copy(started, release)):
            th = threading.Thread(target=e.t.stream_finalize, args=(tid,), daemon=True)
            th.start()
            self.assertTrue(started.wait(5), "前提：压缩已经开始")
            with open(path, "ab") as f: f.write(json.dumps(result(2000, 0.2), ensure_ascii=False).encode() + b"\n")   # 压缩半空又追加一条
            release.set(); th.join(15)
        self.assertFalse(th.is_alive())
        self.assertTrue(os.path.exists(path), "原文被追加过：临时包丢掉，原文不能删")
        extra = os.path.getsize(path) - len(first)
        self.assertGreater(extra, 0)
        self.assertTrue(e.t.stream_finalize(tid), "下一拍重压缩")
        text = self.gz_text(e, tid).decode()
        self.assertIn('"duration_ms":1000', text.replace(" ", ""))
        self.assertIn('"duration_ms": 2000', text, "追加进原文的那条也得在压缩包里")
        self.assertEqual(len(gzip.decompress(Path(e.t.stream_paths(tid)[1]).read_bytes())), len(first) + extra, "一个字节都不丢")


    def test_symlink_stream_log_is_not_compressed(self):
        """stream.log 是软链：不跟着压（会把别处内容卷进压缩包），原文原样留着，也不出压缩包。"""
        e = Inst(self)
        x = e.task(title="软链原文"); tid = x["id"]
        target = Path(e.inst) / "elsewhere.log"
        target.write_text(json.dumps(result(1000, 0.1)) + "\n", encoding="utf-8")
        os.symlink(str(target), Path(e.t.tdir(tid)) / "stream.log")
        e.t.update(tid, status="done")
        self.assertFalse(e.t.stream_finalize(tid))
        self.assertTrue(os.path.islink(Path(e.t.tdir(tid)) / "stream.log"), "软链原样留着")
        self.assertFalse(os.path.exists(e.t.stream_paths(tid)[1]), "不出压缩包")


    def test_sweep_does_not_load_tasks_without_stream_files(self):
        """索引驱动后稳态巡检不读任务记录：新进入终态的任务靠改动账进视野，没原文可压的两三个 stat 就完事；
        过期轮换在内存索引里挑，也不 load。"""
        e = Inst(self)
        xs = [e.task(title=f"没日志{i}") for i in range(3)]
        for x in xs: e.t.update(x["id"], status="done")
        e.t.stream_sweep()   # 首轮建索引（这一遍本来就要全量），暖完再数
        real, loads = e.t.load, []
        def counted(tid, *a, **k):
            loads.append(tid); return real(tid, *a, **k)
        e.t.load = counted
        try: e.t.stream_sweep()
        finally: e.t.load = real
        self.assertEqual(loads, [], "稳态巡检不读任务记录")

    def test_sweep_retries_pending_without_new_changes(self):
        """压缩一拍没压成（写端还在）：任务本身没再变，下一拍巡检照Pending接着压，不靠再改一次状态。"""
        e = Inst(self)
        x = e.task(title="写端还没收"); tid = x["id"]
        self.write_stream(e, tid, [result(1000, 0.1)])
        e.t.update(tid, status="done")
        real_alive = e.t._stream_writer_alive
        e.t._stream_writer_alive = lambda t: True   # 第一拍写端还活着：压缩不动手
        try: e.t.stream_sweep()
        finally: e.t._stream_writer_alive = real_alive
        self.assertTrue(os.path.exists(os.path.join(e.t.tdir(tid), "stream.log")), "写端活着不能压")
        self.assertIn(tid, e.t._STREAM_PENDING, "没压完要进重试集")
        e.t._STREAM_PENDING.clear()   # 验证重试靠重试集而不是靠再扫到：清掉就不补（这一拍任务没再变）
        e.t.stream_sweep()
        self.assertTrue(os.path.exists(os.path.join(e.t.tdir(tid), "stream.log")), "重试集被清、任务没变：不该被扫到")
        e.t._STREAM_PENDING[tid] = True   # 恢复重试集（模拟它一直在集里）：再拍就压上
        e.t.stream_sweep()
        self.assertFalse(os.path.exists(os.path.join(e.t.tdir(tid), "stream.log")), "重试集在：下一拍压上")

    def test_sweep_lock_busy_does_not_stall_cursor(self):
        """任务锁被别的进程一直占着：压缩巡检短超时后放回重试集，stream 游标照常前进；锁放开后下一拍补压。"""
        e = Inst(self)
        a = e.task(title="锁被占的"); b = e.task(title="带动账的")
        tid = a["id"]
        self.write_stream(e, tid, [result(1000, 0.1)])
        e.t.update(tid, status="done")
        held = open(os.path.join(e.t.tdir(tid), ".lock"), "a")
        fcntl.flock(held, fcntl.LOCK_EX)
        idx = e.t._task_index()
        th = threading.Thread(target=e.t.stream_sweep, kwargs={"limit": 2}, daemon=True)
        try:
            th.start(); th.join(2)
            self.assertFalse(th.is_alive(), "拿不到任务锁时巡检线程不能一直卡住")
            self.assertIn(tid, e.t._STREAM_PENDING, "锁被占：放回重试集")
            first = idx.cursors.get("stream")
            e.t.update(b["id"], _touch=False, posted=1)
            t0 = time.time(); e.t.stream_sweep(limit=2); dt = time.time() - t0
            self.assertLess(dt, 2, f"第二拍仍被锁占着，巡检花了 {dt:.1f} 秒")
            self.assertGreater(idx.cursors.get("stream") or 0, first or 0, "锁被占不能挡住 stream 游标前进")
            self.assertTrue(os.path.exists(e.t.stream_paths(tid)[0]))
        finally:
            fcntl.flock(held, fcntl.LOCK_UN); held.close()
            if th.is_alive(): th.join(5)
        e.t.stream_sweep(limit=2)
        self.assertFalse(os.path.exists(e.t.stream_paths(tid)[0]), "锁放开后重试集下一拍补压")
        self.assertTrue(os.path.exists(e.t.stream_paths(tid)[1]))

    def test_commit_lock_busy_rolls_back_tmp_and_retries(self):
        """压缩完、换入前拿不到任务锁：丢掉临时包、原文不动，下一拍重试还能完整压上。"""
        e = Inst(self)
        x = e.task(title="换入前锁被占"); tid = x["id"]
        raw = self.write_stream(e, tid, [result(1000, 0.1)])
        e.t.update(tid, status="done")
        started, release, out = threading.Event(), threading.Event(), []
        path, gzpath, _ = e.t.stream_paths(tid)
        with mock.patch.object(shutil, "copyfileobj", self.slow_copy(started, release)):
            th = threading.Thread(target=lambda: out.append(e.t.stream_finalize(tid)), daemon=True)
            th.start()
            self.assertTrue(started.wait(5), "前提：压缩已经开始")
            held = open(os.path.join(e.t.tdir(tid), ".lock"), "a")
            fcntl.flock(held, fcntl.LOCK_EX)
            try:
                release.set(); th.join(2)
                self.assertFalse(th.is_alive(), "换入前拿不到任务锁时压缩线程不能一直卡住")
            finally:
                fcntl.flock(held, fcntl.LOCK_UN); held.close()
                if th.is_alive(): th.join(5)
        self.assertEqual(out, [False])
        self.assertEqual(Path(path).read_bytes(), raw, "原文一个字节不动")
        self.assertFalse(os.path.exists(gzpath), "没换入压缩包")
        self.assertEqual(self.tmp_names(e, tid), [], "临时包已丢掉")
        self.assertTrue(e.t.stream_finalize(tid))
        self.assertEqual(gzip.decompress(Path(gzpath).read_bytes()), raw)

    def test_sweep_retry_backoff_cap_and_task_change(self):
        """压一次报一次错的毒任务：按任务指数退避，连续失败到顶后不再自动试；整段自动重试只记一行决策日志，任务再变化后才重新试。"""
        e = Inst(self)
        x = e.task(title="毒原文"); tid = x["id"]
        logp = e.t.stream_paths(tid)[0]
        self.write_stream(e, tid, [result(1000, 0.1)])
        e.t.update(tid, status="done")
        os.chmod(logp, 0)
        self.addCleanup(lambda: os.path.exists(logp) and os.chmod(logp, 0o644))
        dec = Path(e.t.DECISIONS)
        lines = lambda: len(dec.read_text().splitlines()) if dec.exists() else 0
        real_finalize, calls = e.t.stream_finalize, []
        def counted(tid):
            calls.append(tid); return real_finalize(tid)
        e.t.stream_finalize = counted
        try:
            t0 = time.time(); base = lines()
            self.assertEqual(e.t.stream_sweep(limit=2, now=t0), 0)
            e.t.stream_sweep(limit=2, now=t0 + 1)
            self.assertEqual(len(calls), 1, "刚报错完下一秒不能又试")
            meta = e.t._STREAM_PENDING[tid]
            self.assertEqual((len(calls), meta["fails"], lines() - base), (1, 1, 1))
            self.assertAlmostEqual(meta["next"], t0 + e.t._STREAM_RETRY_BASE_S, places=3)

            e.t.stream_sweep(limit=2, now=meta["next"] - 0.01)
            self.assertEqual((len(calls), e.t._STREAM_PENDING[tid]["fails"]), (1, 1), "退避时间没到不能再试")
            e.t.stream_sweep(limit=2, now=meta["next"])
            meta = e.t._STREAM_PENDING[tid]
            self.assertEqual((len(calls), meta["fails"]), (2, 2), "退避时间到了再试一次")
            self.assertEqual(lines() - base, 1, "同一轮连续失败不重复记决策日志")

            for want in range(3, e.t._STREAM_RETRY_MAX + 1):
                due = meta["next"]
                e.t.stream_sweep(limit=2, now=due)
                meta = e.t._STREAM_PENDING[tid]
                self.assertEqual((len(calls), meta["fails"]), (want, want))
            self.assertEqual(meta["next"] - due, e.t._STREAM_RETRY_CAP_S, "指数退避到封顶值")
            e.t.stream_sweep(limit=2, now=meta["next"] + e.t._STREAM_RETRY_CAP_S)
            self.assertEqual(len(calls), e.t._STREAM_RETRY_MAX, "连续失败到顶后不再自动试")
            self.assertEqual(lines() - base, 1)

            e.t.update(tid, _touch=False, posted=1)
            e.t.stream_sweep(limit=2, now=meta["next"] + e.t._STREAM_RETRY_CAP_S)
            self.assertEqual(len(calls), e.t._STREAM_RETRY_MAX + 1, "任务再变化后要重新试")
            self.assertEqual(e.t._STREAM_PENDING[tid]["fails"], 1, "新的变化后连续失败重新算")
        finally:
            e.t.stream_finalize = real_finalize

    def test_watching_terminal_task_still_obeys_retry_backoff(self):
        """终态但回报没交完的任务每轮都在 round_tasks 里：这只是还在看，不是任务又变了，压缩报错后照样按退避来。"""
        e = Inst(self)
        x = e.task(title="回报没交完的毒原文"); tid = x["id"]
        logp = e.t.stream_paths(tid)[0]
        self.write_stream(e, tid, [result(1000, 0.1)])
        e.t.update(tid, status="done", relay_wait={"kind": "done"})
        os.chmod(logp, 0)
        self.addCleanup(lambda: os.path.exists(logp) and os.chmod(logp, 0o644))
        idx = e.t._task_index(); idx.refresh()
        self.assertIn(tid, idx.watching, "前提：这件终态任务每轮都在视野里")
        real_finalize, calls = e.t.stream_finalize, []
        def counted(tid):
            calls.append(tid); return real_finalize(tid)
        e.t.stream_finalize = counted
        try:
            t0 = time.time()
            e.t.stream_sweep(limit=2, now=t0)
            meta = e.t._STREAM_PENDING[tid]
            first_next = meta["next"]
            self.assertEqual((len(calls), meta["fails"]), (1, 1))
            e.t.stream_sweep(limit=2, now=t0 + 1)
            meta = e.t._STREAM_PENDING[tid]
            self.assertEqual((len(calls), meta["fails"], meta["next"]), (1, 1, first_next), "还在 watching 不能当成任务变化而绕过退避")
            e.t.stream_sweep(limit=2, now=first_next)
            self.assertEqual((len(calls), e.t._STREAM_PENDING[tid]["fails"]), (2, 2), "退避时间到了照常再试")
        finally:
            e.t.stream_finalize = real_finalize

    def test_sweep_clean_rotates_through_ended_tasks(self):
        """过期清理是时间活：压缩完的任务再没变化，巡检按轮换逐件看到，过期压缩包照样清掉。"""
        e = Inst(self)
        xs = [e.task(title=f"过期{i}") for i in range(2)]
        for x in xs:
            tid = x["id"]
            self.write_stream(e, tid, [result(1000, 0.1)])
            old = time.time() - 31 * 86400
            os.utime(os.path.join(e.t.tdir(tid), "stream.log"), (old, old))
            e.t.update(tid, status="done")
            self.assertTrue(e.t.stream_finalize(tid))
        for x in xs:   # 前提：压缩包还在；任务不再有任何变化
            self.assertTrue(os.path.exists(e.t.stream_paths(x["id"])[1]))
        for _ in range(4): e.t.stream_sweep()   # 每拍轮换一件，几拍内两件都该轮到
        for x in xs:
            self.assertFalse(os.path.exists(e.t.stream_paths(x["id"])[1]), "过期压缩包靠轮换清掉，不靠任务再变")



if __name__ == "__main__":
    unittest.main()
