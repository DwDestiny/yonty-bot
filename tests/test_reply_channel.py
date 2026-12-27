"""显式对人发话通道（tasks.py reply）、收件格三字段原子提交、轮次裁决与流式防覆盖。

Input:  test_team 的临时实例（假 Claude、假 IM、不连真模型）
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的；覆盖正例、硬门禁、并发与旁路封口、流式与取消竞态
"""
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_team as TT  # noqa: E402


class RecStream:
    """记录流式卡片调用的假回复流。"""

    def __init__(self, started=True):
        self.started = started
        self.closed = False
        self.aborted = False
        self.pushes = []
        self.text = ""

    def push(self, text, force=False):
        self.pushes.append(text)
        self.text = text
        return True

    def finish(self, result):
        self.pushes.append(result)
        self.closed = True
        return "om_fin"

    def abort(self):
        self.aborted = True
        self.closed = True
        return True


class ReplyChannelTest(TT.Base):
    def setUp(self):
        super().setUp()
        old = self.b.BOX_WAIT
        self.b.BOX_WAIT = 0.2
        self.addCleanup(setattr, self.b, "BOX_WAIT", old)

    # ---- 小工具 ----
    def open_box(self, key="p2p:oc_r", idem=None, interactive=True, explicit_only=False, **kw):
        return self.b.box_open(key, idem or ("id-" + uuid.uuid4().hex[:8]), interactive=interactive, explicit_only=explicit_only, **kw)

    def grant_box(self, tok, slots=0, key="p2p:oc_r"):
        self.b.ungrant(os.getpid())
        self.b.grant(os.getpid(), {"key": key, "box": tok})
        self.addCleanup(self.b.ungrant, os.getpid())
        if slots:
            with self.b.BOX_LOCK:
                b = self.b.BOXES.get(tok)
                if b is not None:
                    b["slots"] = {"s%d" % i: 1 for i in range(slots)}
                    b["expect"] = slots

    def feed_turn(self, events, box=None, on_extra=None):
        q = queue.Queue()
        for o in events:
            q.put(json.dumps(o, ensure_ascii=False))
        q.put(None)

        class P:
            pid = 0

            def wait(self):
                return 0

            def kill(self):
                pass

            def poll(self):
                return 0

        return self.b._read_turn(P(), q, [], ["fake"], box, None, None, False, on_extra, None)

    def run_cli(self, args, stdin=""):
        return subprocess.run([sys.executable, str(self.e.inst / "tasks.py"), *args], input=stdin, capture_output=True, text=True,
                              env=self.e.clean_env(), timeout=60)

    def decisions(self):
        f = self.e.inst / "state" / "decisions.jsonl"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    # ---- 1. 正例：照样要能用 ----
    def test_interactive_free_reply_is_not_blocked(self):
        """真人交互轮常规自由回复正常流式发出、零误拦。"""
        tok = self.open_box()
        rec = RecStream()
        self.b.TL.reply_stream = rec
        self.addCleanup(setattr, self.b.TL, "reply_stream", None)
        events = [
            {"type": "stream_event", "event": {"type": "message_start"}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "你好"}}},
            {"type": "result", "result": "你好", "is_error": False, "session_id": "s", "usage": {}},
        ]
        last, text, rc, tail = self.feed_turn(events, box=tok)
        self.assertEqual(rec.pushes, ["你好"], "交互轮正常推流不被误拦")
        self.assertEqual(text, "你好")
        self.b.box_take_turn(tok)
        self.e.respond = lambda prompt, env, cmd: "正常自由回复"
        s = self.b.get_session("p2p:oc_r2")
        out = self.b.run_claude("p2p:oc_r2", s, "x", True, True, "oc_r2", idem="om_free_reply")
        self.assertEqual(out, "正常自由回复")
        self.assertEqual(len(self.e.streams), 1, "没触发退回重跑")

    def test_reply_cli_text_and_stdin_multiline(self):
        """tasks.py reply 的 --text 和标准输入多行都能锁定回复，同轮多次调用最后一次生效。"""
        srv = self.b.ident_start()
        self.addCleanup(lambda: (srv.shutdown(socket.SHUT_RDWR) if sys.platform.startswith("linux") else None, srv.close()))
        tok = self.open_box(idem="om_reply_cli")
        self.grant_box(tok, slots=0)
        self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
            "command": "python3 tasks.py reply --text x && python3 tasks.py reply"}}]}})
        r = self.run_cli(["reply", "--text", "第一行回复"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(self.b.BOXES[tok]["reply"], "第一行回复")
        self.assertFalse(self.b.BOXES[tok]["quiet"])
        r = self.run_cli(["reply"], "多行第一行\n多行第二行\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(self.b.BOXES[tok]["reply"], "多行第一行\n多行第二行")
        self.assertFalse(self.b.BOXES[tok]["quiet"])

    def test_explicit_reply_wins_and_mutes_stream(self):
        """真人交互轮 tasks.py reply 锁定回复，后续尾音不覆盖；已 reply 的流式增量不再推卡片。"""
        def respond(prompt, env, cmd):
            tok = env.get("FCB_BOX")
            self.b.grant(os.getpid(), {"key": "p2p:oc_r", "box": tok})
            self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
                "command": "python3 tasks.py reply --text 最终"}}]}})
            ok, msg = self.b.box_reply(os.getpid(), "最终回复")
            self.assertTrue(ok, msg)
            self.b.ungrant(os.getpid())
            return "后续尾音不该覆盖"
        self.e.respond = respond
        s = self.b.get_session("p2p:oc_r")
        out = self.b.run_claude("p2p:oc_r", s, "x", True, True, "oc_r", idem="om_explicit_win")
        self.assertEqual(out, "最终回复")
        self.assertNotIn("后续尾音", out)
        self.assertEqual(len(self.e.streams), 1)
        tok = self.open_box()
        self.grant_box(tok, slots=1)
        ok, msg = self.b.box_reply(os.getpid(), "锁定回复")
        self.assertTrue(ok, msg)
        rec = RecStream()
        self.b.TL.reply_stream = rec
        self.addCleanup(setattr, self.b.TL, "reply_stream", None)
        events = [
            {"type": "stream_event", "event": {"type": "message_start"}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "尾音"}}},
            {"type": "result", "result": "尾音", "session_id": "s", "usage": {}},
        ]
        self.feed_turn(events, box=tok)
        self.assertEqual(rec.pushes, [], "已 reply 后流式尾音不推卡片")
        self.b.box_take_turn(tok)

    def test_commands_and_reply_coexist_and_restart_restores_three_fields(self):
        """handoff/instruct 等常规服务命令与 reply 同轮共存，重启恢复 turn_marks 保留 blocks/quiet/reply 三字段。"""
        tok = self.open_box(idem="om_restart")
        self.grant_box(tok, slots=1)
        ok, msg = self.b.box_rec(os.getpid(), [{"op": "handoff", "project": "proj", "title": "处理事项", "text": "做"},
                                               {"op": "instruct", "task": "proj#1", "text": "接着做"}, {"op": "stop", "task": "proj#1"}])
        self.assertTrue(ok, msg)
        self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
            "command": "python3 tasks.py reply --text 同轮回复"}}]}})
        ok, msg = self.b.box_reply(os.getpid(), "同轮回复")
        self.assertTrue(ok, msg)
        with self.b.BOX_LOCK:
            b = self.b.BOXES.pop(tok)
        self.assertEqual(len(b["blocks"]), 3)
        # 模拟重启后同一 idem 重开：三字段从 turn_marks 原样带回
        tok2 = self.b.box_open("p2p:oc_r", "om_restart", interactive=False)
        b2 = self.b.BOXES[tok2]
        self.assertEqual([r["op"] for r in b2["blocks"]], ["handoff", "instruct", "stop"])
        self.assertEqual(b2["reply"], "同轮回复")
        self.assertFalse(b2["quiet"])
        disk = json.loads(Path(self.b._box_file("om_restart")).read_text(encoding="utf-8"))
        self.assertEqual(set(disk), {"key", "blocks", "quiet", "reply"})
        self.assertEqual((disk["quiet"], disk["reply"], len(disk["blocks"])), (False, "同轮回复", 3))
        self.b.box_take_turn(tok2)

    # ---- 2. 硬门禁（负例） ----
    def test_interactive_quiet_refused(self):
        """真人交互轮调 box_quiet 硬拒。"""
        tok = self.open_box(interactive=True)
        self.grant_box(tok, slots=1)
        ok, msg = self.b.box_quiet(os.getpid())
        self.assertFalse(ok)
        self.assertIn("这是真人发来等回复的对话轮，不能用 quiet；要回复人直接写正文或跑 tasks.py reply。", msg)
        self.assertFalse(self.b.box_state(tok)["quiet"])
        self.assertEqual(self.b.box_state("no-such-token"),
                         {"has_blocks": False, "quiet": False, "has_reply": False, "yielded": False, "explicit_only": False, "muted": False})

    def test_quiet_after_reply_refused(self):
        """已 box_reply 后调 box_quiet 硬拒。"""
        tok = self.open_box(interactive=False)
        self.grant_box(tok, slots=2)
        ok, msg = self.b.box_reply(os.getpid(), "已交回复")
        self.assertTrue(ok, msg)
        ok, msg = self.b.box_quiet(os.getpid())
        self.assertFalse(ok)
        self.assertIn("这一轮已经用 tasks.py reply 交过回复了，不能再 quiet。", msg)
        st = self.b.box_state(tok)
        self.assertTrue(st["has_reply"])
        self.assertFalse(st["quiet"])

    def test_box_reply_auth_and_input_gates(self):
        """子代理/无 slot、amb:*、空白、[不回]、超长都硬拒；边界最大长度照常收。"""
        self.b.ungrant(os.getpid())
        ok, msg = self.b.box_reply(os.getpid(), "x")
        self.assertFalse(ok); self.assertIn("认不出是哪一轮", msg)
        tok = self.open_box()
        self.grant_box(tok, slots=0)
        ok, msg = self.b.box_reply(os.getpid(), "x")
        self.assertFalse(ok); self.assertIn("只收主会话", msg)
        amb = self.open_box(key="amb:grp:1")
        self.grant_box(amb, slots=1, key="amb:grp:1")
        ok, msg = self.b.box_reply(os.getpid(), "x")
        self.assertFalse(ok); self.assertIn("旁听", msg)
        tok2 = self.open_box()
        self.grant_box(tok2, slots=7)
        bad = [("", "空的"), ("   \n\t ", "空的"), ("[不回]", "不能只写"), ("  [不回]  ", "不能只写"),
               (self.b.AMB_SILENT, "不能只写"), ("x" * (self.b.MAX_REPLY_CHARS + 1), "超过上限")]
        for text, want in bad:
            ok, msg = self.b.box_reply(os.getpid(), text)
            self.assertFalse(ok, repr(text[:20]))
            self.assertIn(want, msg)
        self.assertFalse(self.b.box_state(tok2)["has_reply"])
        self.assertFalse(self.b.box_state(tok2)["quiet"])
        tok3 = self.open_box()
        self.grant_box(tok3, slots=1)
        ok, msg = self.b.box_reply(os.getpid(), "x" * self.b.MAX_REPLY_CHARS)
        self.assertTrue(ok, msg)
        self.assertEqual(len(self.b.BOXES[tok3]["reply"]), self.b.MAX_REPLY_CHARS)
        # 上限按 strip 后的正文算：末尾带换行的最大长度正文照常收下
        tok4 = self.open_box()
        self.grant_box(tok4, slots=1)
        ok, msg = self.b.box_reply(os.getpid(), "y" * self.b.MAX_REPLY_CHARS + "\n")
        self.assertTrue(ok, msg)
        self.assertEqual(len(self.b.BOXES[tok4]["reply"]), self.b.MAX_REPLY_CHARS)

    def test_box_open_clears_stale_disk_quiet(self):
        """box_open(interactive=True) 或盘上有 reply 时清掉旧残留 quiet=True；写盘失败只记日志不崩。"""
        idem = "om_stale"
        path = Path(self.b._box_file(idem))
        path.parent.mkdir(parents=True, exist_ok=True)
        stale = {"key": "p2p:oc_r", "blocks": [{"op": "stop", "task": "proj#1"}], "quiet": True, "reply": ""}
        path.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
        tok = self.b.box_open("p2p:oc_r", idem, interactive=True)
        self.assertFalse(self.b.box_state(tok)["quiet"])
        disk = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((disk["quiet"], disk["blocks"][0]["op"], disk["reply"]), (False, "stop", ""))
        self.b.box_take_turn(tok)
        # 非交互兼容轮保留旧 quiet
        path.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
        tok = self.b.box_open("p2p:oc_r", idem, interactive=False)
        self.assertTrue(self.b.box_state(tok)["quiet"])
        self.b.box_take_turn(tok)
        # 非交互轮但盘上有 reply：照样清掉旧 quiet
        path.write_text(json.dumps(dict(stale, reply="旧回复"), ensure_ascii=False), encoding="utf-8")
        tok = self.b.box_open("p2p:oc_r", idem, interactive=False)
        st = self.b.box_state(tok)
        self.assertEqual((st["quiet"], st["has_reply"]), (False, True))
        self.b.box_take_turn(tok)
        # 写盘失败只记日志，不崩、内存照清清掉
        path.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
        real = self.b.save
        def boom(*a, **k):
            raise OSError("盘满了")
        self.b.save = boom
        try:
            tok = self.b.box_open("p2p:oc_r", idem, interactive=True)
        finally:
            self.b.save = real
        self.assertFalse(self.b.box_state(tok)["quiet"])
        self.b.box_take_turn(tok)

    # ---- 3. 并发与旁路封口 ----
    def test_concurrent_box_rec_and_box_reply_keep_all_fields(self):
        """_box_commit 并发 box_rec + box_reply 不丢任何字段；落盘三元组始终一起写。"""
        self.assertNotIn("_box_commit", self.b.box_quiet.__globals__["__all__"], "_box_commit 保持模块私有")
        tok = self.open_box(idem="om_concurrent")
        self.grant_box(tok, slots=2)
        real = self.b.save
        bar = threading.Barrier(2)
        lock = threading.Lock()
        calls = [0]
        def save(path, obj):
            with lock:
                calls[0] += 1
                n = calls[0]
            if n <= 2:
                bar.wait(timeout=5)
            return real(path, obj)
        self.b.save = save
        out = {}
        def do_rec():
            out["rec"] = self.b.box_rec(os.getpid(), [{"op": "stop", "task": "proj#1"}])
        def do_reply():
            out["reply"] = self.b.box_reply(os.getpid(), "并发回复")
        try:
            t1, t2 = threading.Thread(target=do_rec), threading.Thread(target=do_reply)
            t1.start(); t2.start(); t1.join(10); t2.join(10)
            self.assertFalse(t1.is_alive() or t2.is_alive(), "并发提交线程没退出")
        finally:
            self.b.save = real
        self.assertTrue(out["rec"][0], out["rec"][1])
        self.assertTrue(out["reply"][0], out["reply"][1])
        b = self.b.BOXES[tok]
        self.assertEqual(len(b["blocks"]), 1)
        self.assertEqual(b["reply"], "并发回复")
        self.assertFalse(b["quiet"])
        disk = json.loads(Path(self.b._box_file("om_concurrent")).read_text(encoding="utf-8"))
        self.assertEqual(set(disk), {"key", "blocks", "quiet", "reply"})
        self.assertEqual((len(disk["blocks"]), disk["reply"], disk["quiet"]), (1, "并发回复", False))

    def test_repeat_box_rec_skips_disk_write(self):
        """同一批记录重复交：不写盘，写盘坏了也不影响“已经收下过了”的回执。"""
        tok = self.open_box(idem="om_repeat_rec")
        self.grant_box(tok, slots=2)
        rec = [{"op": "stop", "task": "proj#1"}]
        ok, msg = self.b.box_rec(os.getpid(), rec)
        self.assertTrue(ok, msg)
        self.assertEqual(len(self.b.BOXES[tok]["blocks"]), 1)
        real = self.b.save
        calls = []
        def fail(path, obj):
            calls.append(path)
            raise OSError("盘满了")
        self.b.save = fail
        try:
            ok, msg = self.b.box_rec(os.getpid(), rec)
        finally:
            self.b.save = real
        self.assertTrue(ok, msg)
        self.assertIn("已经收下过了", msg)
        self.assertEqual(calls, [], "重复交同一批不应写盘")
        self.assertEqual(len(self.b.BOXES[tok]["blocks"]), 1)

    def test_explicit_only_blocks_side_channels_and_reply_sends(self):
        """explicit_only 轮自由文本不外发（含 flush/on_extra 旁路拦截）但 blocks 照常执行；调 reply 后正常外发。"""
        x = self.e.task(status="approved", title="要停的活")
        ref = self.t.ref(self.t.load(x["id"]))
        def respond(prompt, env, cmd):
            tok = env.get("FCB_BOX")
            self.b.grant(os.getpid(), {"key": "p2p:oc_e", "box": tok})
            self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
                "command": f"python3 tasks.py stop --task {ref}"}}]}})
            ok, msg = self.b.box_rec(os.getpid(), [{"op": "stop", "task": ref}])
            self.assertTrue(ok, msg)
            self.b.ungrant(os.getpid())
            return "自由文本不该外发"
        self.e.respond = respond
        s = self.b.get_session("p2p:oc_e")
        out = self.b.run_claude("p2p:oc_e", s, "x", True, False, "oc_e", idem="om_explicit_only", interactive=False, explicit_only=True)
        self.assertNotIn("自由文本不该外发", out)
        self.assertIn("[不回]", out)
        self.assertIn("非对话轮未调 reply", self.decisions())
        ev = self.e.ev("停那件")
        sent = []
        self.b.deliver(ev, "p2p:oc_e", out, False, sent)
        self.assertTrue(self.t.is_held(self.t.load(x["id"])), "explicit_only 轮收下的 blocks 照常执行")
        # 调 box_reply 后正常外发
        def respond_reply(prompt, env, cmd):
            tok = env.get("FCB_BOX")
            self.b.grant(os.getpid(), {"key": "p2p:oc_e2", "box": tok})
            self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
                "command": "python3 tasks.py reply --text 正常显式回复"}}]}})
            ok, msg = self.b.box_reply(os.getpid(), "正常显式回复")
            self.assertTrue(ok, msg)
            self.b.ungrant(os.getpid())
            return "尾音"
        self.e.respond = respond_reply
        s2 = self.b.get_session("p2p:oc_e2")
        out2 = self.b.run_claude("p2p:oc_e2", s2, "x", True, False, "oc_e2", idem="om_explicit_only_reply", interactive=False, explicit_only=True)
        self.assertEqual(out2, "正常显式回复")
        # flush / on_extra 旁路：explicit_only 轮中间结果不外发，流式也不推
        tok = self.open_box(interactive=False, explicit_only=True)
        rec = RecStream()
        self.b.TL.reply_stream = rec
        self.addCleanup(setattr, self.b.TL, "reply_stream", None)
        extra = []
        events = [
            {"type": "system", "subtype": "background_tasks_changed", "tasks": [{"description": "bg"}]},
            {"type": "stream_event", "event": {"type": "message_start"}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "中间自由文本"}}},
            {"type": "result", "result": "中间自由文本", "session_id": "s", "usage": {}},
        ]
        self.feed_turn(events, box=tok, on_extra=extra.append)
        self.assertEqual(extra, [], "explicit_only 轮的中间结果不能绕过协议经 on_extra 外发")
        self.assertEqual(rec.pushes, [], "explicit_only 轮的流不推卡片")
        self.b.box_take_turn(tok)

    def test_empty_push_muted_when_reply_or_explicit_only(self):
        """empty_push 在已 reply 或 explicit_only 时静音；普通交互轮不误静音。"""
        def run_push(box):
            events = [
                {"type": "user", "message": {"content": [{"type": "text", "text": "[Your previous response had no visible output"}]}},
                {"type": "result", "result": "逼出来的话", "session_id": "s", "usage": {}},
            ]
            return self.feed_turn(events, box=box)
        tok = self.open_box(interactive=True)
        self.grant_box(tok, slots=1)
        ok, msg = self.b.box_reply(os.getpid(), "已交")
        self.assertTrue(ok, msg)
        last, text, rc, tail = run_push(tok)
        self.assertEqual((last["result"], text), ("", ""))
        self.b.box_take_turn(tok)
        tok = self.open_box(interactive=False, explicit_only=True)
        last, text, rc, tail = run_push(tok)
        self.assertEqual((last["result"], text), ("", ""))
        self.b.box_take_turn(tok)
        tok = self.open_box(interactive=True)
        last, text, rc, tail = run_push(tok)
        self.assertEqual(text, "逼出来的话", "普通交互轮不误静音")
        self.b.box_take_turn(tok)

    def test_yielded_via_box_mark_yielded_not_quiet(self):
        """#110 yielded 走 box_mark_yielded，不污染 quiet。"""
        tok = self.open_box(idem="om_yield")
        s = self.b.get_session("p2p:oc_y")
        real = self.b.stream_claude
        self.b.stream_claude = lambda *a, **k: ({"yielded": ["后台任务"], "result": "已发", "session_id": "s-y", "usage": {}, "subtype": "success"}, "已发", 0, "")
        try:
            out = self.b.run_claude_once("p2p:oc_y", s, "x", True, True, "oc_y", box=tok)
        finally:
            self.b.stream_claude = real
        self.assertEqual(out, "已发")
        b = self.b.BOXES[tok]
        self.assertTrue(b["yielded"])
        self.assertFalse(b["quiet"])
        st = self.b.box_state(tok)
        self.assertEqual((st["yielded"], st["quiet"], st["muted"]), (True, False, True))
        self.assertEqual(self.b.box_take_turn(tok), ([], False, "", True))

    def test_empty_stdout_after_reply_no_nudge(self):
        """已 reply 时空 stdout 不误触发 EMPTY_NUDGE。"""
        def respond(prompt, env, cmd):
            tok = env.get("FCB_BOX")
            self.b.grant(os.getpid(), {"key": "p2p:oc_n", "box": tok})
            self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
                "command": "python3 tasks.py reply --text 已交回复"}}]}})
            ok, msg = self.b.box_reply(os.getpid(), "已交回复")
            self.assertTrue(ok, msg)
            self.b.ungrant(os.getpid())
            return ""
        self.e.respond = respond
        s = self.b.get_session("p2p:oc_n")
        out = self.b.run_claude("p2p:oc_n", s, "x", True, True, "oc_n", idem="om_empty_after_reply")
        self.assertEqual(out, "已交回复")
        self.assertEqual(len(self.e.streams), 1, "已 reply 时空 stdout 不触发 EMPTY_NUDGE")

    # ---- 4. 流式与取消竞态 ----
    def test_multistep_short_tail_does_not_overwrite_stream(self):
        """多步 message_start 下 715 字后紧跟 10 字短尾不覆盖流式卡片，长到 >=40 字后补推完整 partial。"""
        tok = self.open_box()
        rec = RecStream()
        self.b.TL.reply_stream = rec
        self.addCleanup(setattr, self.b.TL, "reply_stream", None)
        long_text, short_tail, more = "A" * 715, "B" * 10, "C" * 30
        events = [
            {"type": "stream_event", "event": {"type": "message_start"}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": long_text}}},
            {"type": "stream_event", "event": {"type": "message_start"}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": short_tail}}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": more}}},
            {"type": "result", "result": "done", "session_id": "s", "usage": {}},
        ]
        self.feed_turn(events, box=tok)
        self.assertEqual(rec.pushes, [long_text, short_tail + more],
                         "10 字短尾不覆盖卡片，长到 40 字后补推完整 partial")
        self.b.box_take_turn(tok)

    def test_cancel_clears_reply_stream_in_finally(self):
        """handle() 被取消或 QuotaOut 后 TL.reply_stream is None，同线程下一轮不串推旧卡片；turn_cancelled_end 同样清。"""
        b = self.b
        ch = b.channels.of(self.e.ev("x"))
        made = []
        orig_sr = ch.stream_reply
        def fake_stream_reply(msg, in_thread=False):
            rs = RecStream(started=True)
            made.append(rs)
            return rs
        ch.stream_reply = fake_stream_reply
        self.addCleanup(setattr, ch, "stream_reply", orig_sr)
        orig_rc = b.run_claude
        self.addCleanup(setattr, b, "run_claude", orig_rc)
        # 取消路径
        def cancelled(*a, **k):
            raise b.Cancelled()
        b.run_claude = cancelled
        ev = self.e.ev("取消我")
        b.handle(ev)
        self.assertIsNone(getattr(b.TL, "reply_stream", None))
        self.assertTrue(made and made[0].aborted)
        before = list(made[0].pushes)
        b.stream_progress("旧卡片不该收到")
        self.assertEqual(made[0].pushes, before)
        # turn_cancelled_end 直接清
        fs = RecStream(started=True)
        b.TL.reply_stream = fs
        b.turn_cancelled_end(ev, None, "中止")
        self.assertIsNone(getattr(b.TL, "reply_stream", None))
        self.assertTrue(fs.aborted)
        # QuotaOut 路径
        made.clear()
        def quota(*a, **k):
            raise b.QuotaOut()
        b.run_claude = quota
        ev2 = self.e.ev("额度用完")
        with self.assertRaises(b.QuotaOut):
            b.handle(ev2)
        self.assertIsNone(getattr(b.TL, "reply_stream", None))
        self.assertTrue(made and made[0].aborted)
        # 同线程下一轮只推新卡，旧卡不串推
        old, before = made[0], list(made[0].pushes)
        def next_turn(key, s, prompt, owner, private, chat_id, **k):
            b.stream_progress("新回复")
            return "新回复"
        b.run_claude = next_turn
        b.handle(self.e.ev("下一轮"))
        self.assertEqual(old.pushes, before, "旧卡片没被同线程下一轮串推")
        self.assertTrue(made and "新回复" in made[-1].pushes)


    # ---- 5. 内部机轮与任务回报：默认静默、显式 reply ----
    def tickd(self):
        tk = self.t._me()
        st = self.t.dl.limits(tk); st["merge"] = {}; self.t.dl.limits_save(tk, st)
        self.b.delivery_tick(); self.e.drain()

    def box_reply_from_stream(self, env, text):
        """假模型在流里用 Bash 跑一次 tasks.py reply，把正文交进这一轮收件格。"""
        tok = env.get("FCB_BOX")
        self.b.grant(os.getpid(), {"key": env.get("FCB_SESSION_KEY", ""), "box": tok})
        try:
            self.b.box_expect(tok, {"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
                "command": "python3 tasks.py reply"}}]}})
            ok, msg = self.b.box_reply(os.getpid(), text)
            self.assertTrue(ok, msg)
        finally:
            self.b.ungrant(os.getpid())

    def internal_delivery(self, sender, text, kind="节点"):
        tk = self.t._me()
        self.t.dl.submit(tk, self.t.dl.task_sender(tk, sender), "主控", kind, text)
        self.tickd()

    def test_machine_delivery_silent_by_default(self):
        """内部任务投递轮默认静默：自由文本不外发、task_say 0 次、记轻量决策日志，但同轮 handoff/instruct 照常执行。"""
        sender = self.e.task(title="内部投递的活", status="running")
        target = self.e.task(title="被指令的活", status="running")
        self.e.respond = lambda p, env, cmd: (
            "FREE-DELIVERY-TEXT\n[转交] proj\nHANDOFF-SILENT\n[任务指令] " + self.t.ref(target) + " INSTRUCT-SILENT")
        calls = []
        orig = self.b.task_say
        self.b.task_say = lambda t, text, key: calls.append((t.get("id"), text)) or orig(t, text, key)
        self.addCleanup(setattr, self.b, "task_say", orig)
        self.internal_delivery(sender, "SILENT-DELIVERY-TURN")
        self.assertEqual(calls, [], "内部投递轮自由文本不外发：task_say 0 次调用")
        self.assertFalse(any("[不回]" in c for a, b, c in self.e.sent), "静默轮有命令块时绝不把 [不回] 发进 IM")
        self.assertTrue(any(d.get("kind") == "非对话轮未调 reply" and "FREE-DELIVERY-TEXT" in str(d.get("text", "")) for d in self.e.decisions()),
                        "仅自由文本被静默时记轻量决策日志")
        lead = self.t.members.lead_of(self.t._me(), "proj")["name"]
        notes = [i["text"] for x in self.t.all_tasks() if x.get("member") == lead for i in self.t.inbox_items(x["id"]) if i["kind"] == "留言" and i["who"] == "主控"]
        self.assertTrue(any("HANDOFF-SILENT" in n for n in notes), f"handoff 经 blocks 照常执行：{notes}")
        self.assertTrue(any("INSTRUCT-SILENT" in i["text"] for i in self.t.inbox_items(target["id"])), "instruct 经 blocks 照常执行")
        prompt = [s["prompt"] for s in self.e.streams if "SILENT-DELIVERY-TURN" in s["prompt"]][-1]
        self.assertIn(f"{self.b.TASKS_CMD} reply", prompt)
        self.assertNotIn("回复留空", prompt)

    def test_machine_delivery_explicit_reply_sends(self):
        """内部任务投递轮调 tasks.py reply：准确经 task_say 发给派活人，自由尾音不覆盖。"""
        sender = self.e.task(title="要显式回复的活", status="running")
        def respond(prompt, env, cmd):
            self.box_reply_from_stream(env, "REPLY-TO-REQUESTER-一")
            return "自由尾音不该发"
        self.e.respond = respond
        calls = []
        orig = self.b.task_say
        self.b.task_say = lambda t, text, key: calls.append((t.get("id"), text, key)) or orig(t, text, key)
        self.addCleanup(setattr, self.b, "task_say", orig)
        self.internal_delivery(sender, "EXPLICIT-REPLY-DELIVERY")
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual((calls[0][0], calls[0][1]), (sender["id"], "REPLY-TO-REQUESTER-一"))
        out = self.e.out()
        self.assertIn("REPLY-TO-REQUESTER-一", out)
        self.assertNotIn("自由尾音不该发", out)

    def test_task_relay_explicit_only_and_done_fallback(self):
        """task_relay 切 explicit_only+on_extra=None：question 自由文本静默（中间 result 不外发），reply 正常发，done 未 reply 由 task_event_text 兜底。"""
        orig_stream, orig_rc = self.b.stream_claude, self.b.run_claude
        self.addCleanup(setattr, self.b, "stream_claude", orig_stream)
        self.addCleanup(setattr, self.b, "run_claude", orig_rc)
        kwargs, prompts, extra_seen = [], [], []
        def rc(*a, **k):
            kwargs.append(dict(k))
            return orig_rc(*a, **k)
        self.b.run_claude = rc
        def make_stream(body, reply_text=None):
            def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None):
                prompts.append(prompt); extra_seen.append(on_extra)
                if on_extra: on_extra("MID-STEP-FREE-TEXT")
                if reply_text is not None:
                    self.box_reply_from_stream(env, reply_text)
                    return {"result": "尾音不该发", "session_id": "s", "usage": {}}, "尾音不该发", 0, ""
                return {"result": body, "session_id": "s", "usage": {}}, body, 0, ""
            return stream
        def relay(kind, event_text, result_text=None, reply_text=None):
            t = self.e.task(title="回报-" + kind, status="waiting" if kind == "question" else "done")
            self.t.event(t["id"], kind, event_text)
            ev = {"relay": True, "task": t["id"], "idx": 0, "event": self.t.events(t["id"], 0)[0]}
            self.b.stream_claude = make_stream(result_text or event_text, reply_text)
            self.b.task_relay(ev)
            return t
        relay("question", "Q-FREE-EVENT", result_text="FREE-QUESTION-TEXT")
        self.assertIsNone(extra_seen[-1], "task_relay 传 on_extra=None，中间 result 无法旁路外发")
        self.assertIs(kwargs[-1].get("explicit_only"), True)
        self.assertNotIn("FREE-QUESTION-TEXT", self.e.out())
        self.assertNotIn("MID-STEP-FREE-TEXT", self.e.out())
        self.assertTrue(any(d.get("kind") == "非对话轮未调 reply" and "FREE-QUESTION-TEXT" in str(d.get("text", "")) for d in self.e.decisions()))
        self.assertIn(f"{self.b.TASKS_CMD} reply", prompts[-1]); self.assertNotIn("回复留空", prompts[-1])
        rp = self.b.relay_prompt(self.e.task(title="看提示", status="waiting"), {"kind": "question", "text": "x"})
        self.assertIn(f"{self.b.TASKS_CMD} reply", rp); self.assertNotIn("回复留空", rp)
        self.e.sent.clear()
        relay("question", "Q-REPLY-EVENT", result_text="尾音不该发", reply_text="ANSWER-EXPLICIT-一")
        self.assertIn("ANSWER-EXPLICIT-一", self.e.out())
        self.assertNotIn("尾音不该发", self.e.out())
        self.e.sent.clear()
        t_done = relay("done", "DONE-FALLBACK-BODY", result_text="FREE-DONE-TEXT")
        self.assertIn("DONE-FALLBACK-BODY", self.e.out())
        self.assertNotIn("FREE-DONE-TEXT", self.e.out())
        self.assertNotIn("[不回]", self.e.out())
        done_msgs = [c for a, mid, c in self.e.sent if "DONE-FALLBACK-BODY" in str(c)]
        self.assertEqual(len(done_msgs), 1, self.e.sent)
        self.assertIn("任务回报", done_msgs[0]); self.assertIn(f"/task {self.t.ref(t_done)}", done_msgs[0])
        self.assertLessEqual(len(done_msgs[0].splitlines()), 3, done_msgs[0])

    def test_cancel_then_same_thread_delivery_no_stream_leak(self):
        """取消人消息轮后，同一 worker 线程紧接着跑内部投递轮：TL.reply_stream is None，绝不串推到旧卡片。"""
        b = self.b
        ch = b.channels.of(self.e.ev("x"))
        made = []
        orig_sr = ch.stream_reply
        def fake_stream_reply(msg, in_thread=False):
            rs = RecStream(started=True)
            made.append(rs)
            return rs
        ch.stream_reply = fake_stream_reply
        self.addCleanup(setattr, ch, "stream_reply", orig_sr)
        orig_stream = b.stream_claude
        threads, streams_seen = [], []
        def stream(cmd, prompt, env, on_extra=None, feed=None, cwd=None):
            threads.append(threading.get_ident())
            streams_seen.append(getattr(b.TL, "reply_stream", "missing"))
            if len(threads) == 1: raise b.Cancelled()
            b.stream_progress("投递轮不该推旧卡")
            return {"result": "投递自由文本", "session_id": "s-dl", "usage": {}}, "投递自由文本", 0, ""
        b.stream_claude = stream
        self.addCleanup(setattr, b, "stream_claude", orig_stream)
        b.dispatch(self.e.ev("取消我"))
        self.e.drain()
        self.assertEqual(len(made), 1, "人消息轮开了流式卡片")
        old = made[0]
        self.assertTrue(old.aborted, "取消后旧卡片已中止")
        before = list(old.pushes)
        t = self.e.task(title="投递", status="running")
        tk = self.t._me()
        self.t.dl.submit(tk, self.t.dl.task_sender(tk, t), "主控", "节点", "DL-LEAK-CHECK")
        rec = [x for x in self.t.dl.load(tk) if x["text"] == "DL-LEAK-CHECK"][-1]
        key = b.session_key(self.e.ev("x"))
        b.enqueue(key, {"deliver": rec, "batch": [rec], "key": key})
        self.e.drain()
        self.assertEqual(len(threads), 2, f"两轮都应跑到：{threads}")
        self.assertEqual(threads[0], threads[1], "取消轮和投递轮在同一个 worker 线程")
        self.assertIsNone(streams_seen[1], "内部投递轮开始时 TL.reply_stream 必须为 None")
        self.assertEqual(old.pushes, before, "旧卡片没被同线程投递轮串推")

    def test_delivery_prompt_with_chinese_instance_path(self):
        """实例目录含中文时 TASKS_CMD 经 shell 引号包住路径，投递轮提示仍带完整可照抄的 reply 命令。"""
        parent = tempfile.mkdtemp(prefix="yb-reply-cn-")
        self.addCleanup(shutil.rmtree, parent, True)
        cn = TT.A.Inst(self, base_dir=os.path.join(parent, "wt-acc-reply68-turns-验收"))
        self.assertIn("'", cn.b.TASKS_CMD, f"中文路径的 TASKS_CMD 应被单引号包住：{cn.b.TASKS_CMD}")
        cn.respond = lambda prompt, env, cmd: "FREE-CN-DIR"
        tk = cn.t._me()
        sender = cn.task(title="中文路径投递", status="running")
        cn.t.dl.submit(tk, cn.t.dl.task_sender(tk, sender), "主控", "节点", "CN-DIR-DELIVERY")
        st = cn.t.dl.limits(tk); st["merge"] = {}; cn.t.dl.limits_save(tk, st)
        cn.b.delivery_tick(); cn.drain()
        prompt = [s["prompt"] for s in cn.streams if "CN-DIR-DELIVERY" in s["prompt"]][-1]
        self.assertIn(f"{cn.b.TASKS_CMD} reply", prompt)
        self.assertNotIn("回复留空", prompt)


if __name__ == "__main__":
    unittest.main()
