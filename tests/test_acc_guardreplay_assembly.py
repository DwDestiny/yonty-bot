"""验收红测试：guard_replay 遇到旧护栏缺钩子文件（护栏装配不起来）时应按约定退出 2。

任务书第 1 条：装配不起来退出码 2。现在实例里缺 hooks/scope_guard.py 时只把缺的钩子写进
未覆盖项，继续用半套旧护栏对比，退出码变成 0 或 1，还可能把新护栏正常的拦截报成新增拦截。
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


class GuardReplayAssemblyFailureTest(unittest.TestCase):
    def test_missing_guard_hook_is_assembly_failure_exit_2(self):
        with tempfile.TemporaryDirectory(prefix="yb-acc-gr-assembly-") as tmp:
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
            skill = home / ".claude" / "skills" / "alpha" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("skill\n", encoding="utf-8")
            base = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
            rows = [
                {"type": "assistant", "timestamp": ts(base), "cwd": cfg["workdir"], "sessionId": "owner-session",
                 "message": {"content": [{"type": "tool_use", "id": "u1", "name": "Read",
                                          "input": {"file_path": str(skill)}}]}},
                {"type": "user", "timestamp": ts(base + datetime.timedelta(seconds=1)), "cwd": cfg["workdir"],
                 "sessionId": "owner-session",
                 "message": {"content": [{"type": "tool_result", "tool_use_id": "u1", "content": "ok", "is_error": False}]}},
            ]
            log = home / ".claude" / "projects" / "-acc-assembly" / "s.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
            # 旧护栏装配不起来：监听 PreToolUse 的 scope_guard.py 不在
            (inst / "hooks" / "scope_guard.py").unlink()
            r = subprocess.run([sys.executable, str(SCRIPT), str(inst), str(ROOT), "--days", "7", "--json"],
                               cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=180)
            self.assertEqual(2, r.returncode,
                             "旧护栏缺钩子文件属于装配不起来，应退出 2，实际 %s：%s%s" % (r.returncode, r.stdout[-600:], r.stderr[-600:]))


if __name__ == "__main__":
    unittest.main()
