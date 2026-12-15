"""验收红测试：guard_replay 会话记录被读取上限截断时，要写清截断了多少条。

任务书第 5 条要求“没覆盖到的写清：别家智能体的记录、截断了多少条”。
现在只报“1 个会话文件超过读取上限”，不报被截掉的记录/调用条数。
Input:  临时 HOME 和一次性假实例，手工造 Claude jsonl（不读真 ~/.claude）
Output: unittest 结果（实现补齐前应为红）
Pos:    tests/ 下验收测试，文件名 test_acc_*
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "guard_replay.py"


def ts(dt):
    return dt.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class GuardReplayTruncationReportTest(unittest.TestCase):
    def test_truncated_session_reports_how_many_records_were_dropped(self):
        with tempfile.TemporaryDirectory(prefix="yb-acc-gr-trunc-") as tmp:
            work = Path(tmp)
            home = work / "home"; home.mkdir()
            inst = work / "inst"
            cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
            cfg.update(workdir=str(work / "owner-work"), owner_open_id="ou_acc_owner", bot_open_id="ou_acc_bot")
            cfg["tasks"]["root"] = str(work / "task-root")
            Path(cfg["workdir"]).mkdir(parents=True)
            (work / "task-root").mkdir(parents=True)
            inst.mkdir()
            (inst / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
            env.pop("FCB_CONFIG", None)
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(inst), "--no-npm"],
                               cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=180)
            self.assertEqual(0, r.returncode, r.stdout + r.stderr)
            (inst / "state").mkdir(exist_ok=True)
            (inst / "state" / "sessions.json").write_text(
                json.dumps({"owner-session": {"id": "owner-session", "env": [True, True, "oc_private", "feishu"]}}),
                encoding="utf-8")
            base = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
            rows = []
            for n in range(1, 6):
                rows.append({"type": "assistant", "timestamp": ts(base + datetime.timedelta(seconds=n * 2)),
                             "cwd": cfg["workdir"], "sessionId": "owner-session",
                             "message": {"content": [{"type": "tool_use", "id": "u%d" % n, "name": "Read",
                                                      "input": {"file_path": str(Path(cfg["workdir"]) / ("f%d.txt" % n))}}]}})
                rows.append({"type": "user", "timestamp": ts(base + datetime.timedelta(seconds=n * 2 + 1)),
                             "cwd": cfg["workdir"], "sessionId": "owner-session",
                             "message": {"content": [{"type": "tool_result", "tool_use_id": "u%d" % n,
                                                      "content": "ok", "is_error": False}]}})
            log = home / ".claude" / "projects" / "-acc-trunc" / "s.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), str(inst), str(ROOT), "--days", "7", "--max-rows", "3", "--json"],
                               cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=180)
            self.assertNotEqual(2, r.returncode, r.stdout + r.stderr)
            out = json.loads(r.stdout)
            # 10 行只留尾部 3 行：丢了 7 行原始记录（4 条完整成功调用），输出必须说清这个数。
            text = json.dumps(out, ensure_ascii=False)
            self.assertRegex(text, r"(截断|截掉|漏掉|少|丢弃)[^0-9]{0,20}\d+",
                             "截断时只写文件数、没写截断了多少条记录/调用：" + text[-1200:])


if __name__ == "__main__":
    unittest.main()
