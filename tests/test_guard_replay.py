"""guard_replay 的重放链路和“老本事”长期回归：会话记录解析、身份还原、影子护栏对照、技能和常用命令边界。

Input:  一次性临时实例、手工构造的 Claude jsonl 会话记录和范围文件（不读真实 ~/.claude，不连 IM、不起智能体）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试；6.0 把 ~/.claude 全当凭据后技能说明被锁死，这里长期守住升级前重放和三种身份的常用能力
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "guard_replay.py"


def ts(dt):
    return dt.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def claude_rows(cwd, sid, calls):
    """calls: (编号, 工具, 参数, 成没成功)。造成对的 Claude jsonl 行。"""
    base = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)
    rows = []
    for n, tool, args, ok in calls:
        use = {"type": "assistant", "timestamp": ts(base + datetime.timedelta(seconds=n * 2)), "cwd": str(cwd), "sessionId": sid,
               "message": {"content": [{"type": "tool_use", "id": "u" + str(n), "name": tool, "input": args}]}}
        got = {"type": "user", "timestamp": ts(base + datetime.timedelta(seconds=n * 2 + 1)), "cwd": str(cwd), "sessionId": sid,
               "message": {"content": [{"type": "tool_result", "tool_use_id": "u" + str(n), "content": "ok", "is_error": not ok}]}}
        rows += [use, got]
    return rows


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")


def base_config(home, work):
    cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
    cfg.update(workdir=str(work / "owner-work"), owner_open_id="ou_replay_owner", bot_open_id="ou_replay_bot")
    cfg["tasks"]["root"] = str(work / "task-root")
    return cfg


def scaffold_instance(inst, cfg, timeout=180):
    inst.mkdir(parents=True, exist_ok=True)
    Path(cfg["workdir"]).mkdir(parents=True, exist_ok=True)
    (inst / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(inst), "--no-npm"],
                       cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError("scaffold failed:\n" + r.stdout + r.stderr)


def scope_file(path, member, repo, read=(), schedule=""):
    obj = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "guard-replay-test", "read": list(read), "actions": [], "devices": [],
           "mcp": [], "member": member, "member_name": member, "repo": str(repo), "profile": "scoped",
           "caps": ["fs.read.file", "fs.search.content", "fs.search.path", "fs.write.file", "fs.edit.file", "shell.exec"],
           "tools": ["Read", "Grep", "Glob", "Write", "Edit", "Bash"]}
    if schedule: obj["schedule"] = schedule
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return str(path)


def copy_guard_tree(dst, mutate_old_skill_lock):
    """给“新代码目录”造一份够 scaffold 用的树；mutate_old_skill_lock 时把 scope_guard 改回 6.0 那种技能也当凭据的判法。"""
    dst.mkdir(parents=True)
    shutil.copytree(ROOT / "app", dst / "app", ignore=shutil.ignore_patterns("__pycache__"))
    (dst / "scripts").mkdir()
    for name in ("scaffold.py", "scaffold_manifest.py", "recover_install.py"):
        shutil.copy2(ROOT / "scripts" / name, dst / "scripts" / name)
    shutil.copy2(ROOT / "VERSION", dst / "VERSION")
    if not mutate_old_skill_lock: return
    p = dst / "app" / "hooks" / "scope_guard_cred.py"
    s = p.read_text(encoding="utf-8")
    old = "    home = home or sg._cred_home()\n    q = os.path.normpath"
    assert old in s
    s = s.replace(old, "    read = False\n" + old, 1)
    old_rx = ' + r")(?![\\w.-])" + docs\n'
    assert old_rx in s
    s = s.replace(old_rx, ' + r")(?![\\w.-])" + ""\n', 1)
    p.write_text(s, encoding="utf-8")


class GuardReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="yb-guard-replay-test-")
        cls.work = Path(cls.tmp.name)
        cls.home = cls.work / "home"
        cls.home.mkdir()
        cls.inst = cls.work / "inst"
        cfg = base_config(cls.home, cls.work)
        scaffold_instance(cls.inst, cfg)
        cls.cfg = cfg
        cls.skill = cls.home / ".claude" / "skills" / "alpha" / "SKILL.md"
        cls.skill.parent.mkdir(parents=True)
        cls.skill.write_text("SKILL-SECRET-不应出现在报告\n", encoding="utf-8")
        cls.plugin = cls.home / ".claude" / "plugins" / "cache" / "plug" / "skills" / "beta" / "SKILL.md"
        cls.plugin.parent.mkdir(parents=True)
        cls.plugin.write_text("PLUGIN-SECRET-不应出现在报告\n", encoding="utf-8")
        cls.project = Path(cfg["workdir"]) / "README.md"
        cls.project.write_text("project\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def tree_snapshot(self, base_root):
        out = {}
        for base, dirs, files in os.walk(base_root):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(files):
                p = Path(base) / name
                st = p.lstat()
                out[str(p.relative_to(base_root))] = (st.st_size, st.st_mtime_ns)
        return out

    def test_row_limit_keeps_the_recent_end(self):
        """单文件行数限量截断时留尾部：较新的成功调用不因前面的旧行挤掉。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("guard_replay_tested", SCRIPT)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        logdir = self.work / "case-limit" / ".claude" / "projects" / "-x"
        calls = [(n, "Read", {"file_path": str(self.work / ("f" + str(n) + ".txt"))}, True) for n in (1, 2, 3)]
        path = logdir / "s.jsonl"
        write_jsonl(path, claude_rows(self.cfg["workdir"], "sid", calls))
        rows = [x for x in mod.iter_claude_success(str(path), path.stat().st_mtime, 0, 1024 * 1024, 4) if not x.get("truncated_marker")]
        self.assertEqual([str(self.work / "f2.txt"), str(self.work / "f3.txt")], [x["input"]["file_path"] for x in rows])

    def test_box_only_scope_is_not_a_permission_scope(self):
        """只为搭沙箱写的 scope（box_scope）不进 FCB_SCOPE：身份环境照 run_env 原样还原。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("guard_replay_tested_env", SCRIPT)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        row = {"id": 9, "member": "阿宁", "scope": "/tmp/scope.json", "box_scope": True, "requester": {"owner": False}}
        ident = mod.task_identity(row)
        self.assertNotIn("FCB_SCOPE", ident["env"])
        self.assertEqual("member", ident["kind"])

    def test_replay_reports_skill_lock_regression_without_touching_instance(self):
        """红测试转正：把会把技能锁住的旧判法当“新护栏”，脚本要报出新增拦截；只回放手造的成功调用，身份还原不了的不猜，实例一个字节不动。"""
        cases = self.work / "case-replay"
        inst = cases / "inst"
        shutil.copytree(self.inst, inst, symlinks=True)
        cfg = json.loads((inst / "config.json").read_text(encoding="utf-8"))

        member_wt = self.work / "task-root" / "fcb-inst" / "101"
        sched_wt = self.work / "task-root" / "fcb-inst" / "102"
        for p in (member_wt, sched_wt): p.mkdir(parents=True, exist_ok=True)
        for p in (member_wt, sched_wt):
            (p / "_tmp" / "附件").mkdir(parents=True, exist_ok=True)
            (p / "_tmp" / "附件" / "材料.txt").write_text("attachment\n", encoding="utf-8")
        read_roots = [str(self.home / ".claude" / "skills"), str(self.home / ".claude" / "plugins" / "cache"), str(member_wt), str(sched_wt)]
        member_scope = scope_file(inst / "state" / "tasks" / "101" / "scope.json", "阿宁", self.project.parent, read_roots)
        sched_scope = scope_file(inst / "state" / "tasks" / "102" / "scope.json", "阿宁", self.project.parent, read_roots, schedule="proj#S1")

        state = inst / "state"
        (state / "sessions.json").write_text(json.dumps({
            "owner-session": {"id": "owner-session", "env": [True, True, "oc_private", "feishu"]},
        }, ensure_ascii=False), encoding="utf-8")
        for tid, sid, wt, scope, sched in (
                ("101", "member-session", member_wt, member_scope, ""),
                ("102", "schedule-session", sched_wt, sched_scope, "proj#S1")):
            d = state / "tasks" / tid
            d.mkdir(parents=True, exist_ok=True)
            rec = {"id": int(tid), "session_id": sid, "worktree": str(wt), "repo": str(self.project.parent), "member": "阿宁",
                   "scope": scope, "scope_kind": "member", "requester": {"owner": False}, "origin": {"chat_id": "oc_group", "channel": "feishu"},
                   "created": datetime.datetime.now().timestamp(), "status": "done", "agent": "claude"}
            if sched: rec["schedule"] = sched
            (d / "task.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

        logdir = self.home / ".claude" / "projects" / "-fake-guard-replay"
        rows = []
        rows += claude_rows(cfg["workdir"], "owner-session", [
            (1, "Read", {"file_path": str(self.skill)}, True),
            (2, "Bash", {"command": "cat ~/.claude/skills/alpha/SKILL.md"}, True),
            (3, "Read", {"file_path": str(self.project)}, True),
            (4, "Read", {"file_path": str(self.home / ".ssh" / "id_rsa")}, True),
            (5, "Read", {"file_path": str(self.skill)}, True),
            (6, "Bash", {"command": "cat ~/.ssh/id_rsa"}, False),
        ])
        rows += claude_rows(member_wt, "member-session", [
            (11, "Read", {"file_path": str(self.plugin)}, True),
            (12, "Bash", {"command": "git status --short"}, True),
        ])
        rows += claude_rows(sched_wt, "schedule-session", [
            (21, "Read", {"file_path": str(self.skill)}, True),
        ])
        rows += claude_rows(cfg["workdir"], "stray-session", [
            (31, "Read", {"file_path": str(self.project)}, True),
        ])
        write_jsonl(logdir / "mixed.jsonl", rows)

        newcode = cases / "newcode"
        copy_guard_tree(newcode, mutate_old_skill_lock=True)
        before = self.tree_snapshot(inst)
        env = dict(os.environ, HOME=str(self.home))
        env.pop("FCB_CONFIG", None)
        r = subprocess.run([sys.executable, str(SCRIPT), str(inst), str(newcode), "--days", "7", "--json"],
                           capture_output=True, text=True, env=env, timeout=180)
        self.assertNotEqual(r.returncode, 2, r.stdout + r.stderr)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            self.fail("guard_replay 没输出 JSON：\n" + r.stdout + r.stderr)
        self.assertEqual(1, r.returncode, json.dumps(out, ensure_ascii=False)[:1000] + r.stderr)
        self.assertEqual(9, out["scan"]["successful"])
        self.assertEqual(7, out["scan"]["replayed"])
        self.assertEqual({"主人私聊": 4, "带范围的成员": 2, "定时运行": 1}, out["scan"]["identities"])
        self.assertEqual(1, out["scan"]["unknown_identity"])
        self.assertEqual(4, sum(x["count"] for x in out["new_blocks"]))
        text = json.dumps(out, ensure_ascii=False)
        self.assertIn(".claude", text)
        self.assertIn("credential", text)
        self.assertIn("new_allows", out)
        self.assertNotIn("SKILL-SECRET", text)
        self.assertNotIn("PLUGIN-SECRET", text)
        self.assertFalse(any("stray-session" in json.dumps(x, ensure_ascii=False) for x in out.get("new_blocks", [])))

        cleancode = cases / "cleancode"
        copy_guard_tree(cleancode, mutate_old_skill_lock=False)
        same = subprocess.run([sys.executable, str(SCRIPT), str(inst), str(cleancode), "--days", "7", "--json"],
                              capture_output=True, text=True, env=env, timeout=180)
        self.assertEqual(0, same.returncode, "同一份代码不该判出新增拦截：\n" + same.stdout[-1200:] + same.stderr[-500:])
        same_out = json.loads(same.stdout)
        self.assertEqual([], same_out["new_blocks"])
        self.assertEqual([], same_out["new_allows"])

        self.assertEqual(before, self.tree_snapshot(inst), "重放写了实例文件")
        self.assertFalse(list(inst.rglob("guard-replay*")))
        self.assertFalse(list((inst / "state").rglob("outbox.jsonl")))
        self.assertFalse(list(inst.rglob("__pycache__")))


class OldCapabilitiesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="yb-old-caps-test-")
        cls.work = Path(cls.tmp.name)
        cls.home = cls.work / "home"
        cls.home.mkdir()
        cls.inst = cls.work / "inst"
        cfg = base_config(cls.home, cls.work)
        scaffold_instance(cls.inst, cfg)
        cls.cfg = cfg
        cls.workdir = Path(cfg["workdir"])
        cls.repo = cls.work / "repo"
        cls.repo.mkdir()
        (cls.repo / "README.md").write_text("project\n", encoding="utf-8")

        skill_root = cls.home / ".claude" / "skills"
        direct = skill_root / "direct" / "SKILL.md"
        direct.parent.mkdir(parents=True)
        direct.write_text("direct skill\n", encoding="utf-8")
        shared = cls.work / "shared-skills" / "linked"
        shared.mkdir(parents=True)
        (shared / "SKILL.md").write_text("linked skill\n", encoding="utf-8")
        os.symlink(shared, skill_root / "linked")
        plugin = cls.home / ".claude" / "plugins" / "cache" / "vendor" / "skills" / "plug" / "SKILL.md"
        plugin.parent.mkdir(parents=True)
        plugin.write_text("plugin skill\n", encoding="utf-8")
        cls.skill_paths = [direct, skill_root / "linked" / "SKILL.md", plugin]

        cls.member_wt = cls.work / "task-root" / "fcb-inst" / "201"
        cls.sched_wt = cls.work / "task-root" / "fcb-inst" / "202"
        for p in (cls.member_wt, cls.sched_wt):
            (p / "_tmp" / "附件").mkdir(parents=True, exist_ok=True)
            (p / "_tmp" / "附件" / "材料.txt").write_text("attachment\n", encoding="utf-8")
        (cls.inst / "inbox" / "private").mkdir(parents=True, exist_ok=True)
        (cls.inst / "inbox" / "private" / "om_file-0-材料.txt").write_text("owner attachment\n", encoding="utf-8")

        default_scope = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "old-caps-default", "read": [], "actions": [], "devices": [],
                         "mcp": [], "member": "阿宁", "member_name": "阿宁", "repo": str(cls.repo), "profile": "default", "caps": "*", "tools": []}
        member_scope_path = cls.inst / "state" / "tasks" / "201" / "scope.json"
        member_scope_path.parent.mkdir(parents=True, exist_ok=True)
        member_scope_path.write_text(json.dumps(default_scope, ensure_ascii=False), encoding="utf-8")
        cls.member_scope = str(member_scope_path)
        read = [str(cls.home / ".claude" / "skills"), str(cls.work / "shared-skills"), str(cls.home / ".claude" / "plugins" / "cache"),
                str(cls.repo), str(cls.sched_wt)]
        cls.sched_scope = scope_file(cls.inst / "state" / "tasks" / "202" / "scope.json", "阿宁", cls.repo, read, schedule="proj#S1")
        cls.hook_log = cls.work / "hook.log"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def call(self, tool, args, cwd, env_extra):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "LANG": "C.UTF-8",
               "FCB_CONFIG": str(self.inst / "config.json"), "YB_HOOK_LOG": str(self.hook_log), "PYTHONDONTWRITEBYTECODE": "1"}
        env.update(env_extra)
        data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": str(cwd)}
        r = subprocess.run([sys.executable, str(self.inst / "hooks" / "agent_hook.py")], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(cwd), timeout=40)
        return r.returncode, r.stdout + r.stderr

    def identities(self):
        owner = {"FCB_OWNER": "1", "FCB_PRIVATE": "1", "FCB_CHAT_ID": "oc_private", "FCB_CHANNEL": "feishu"}
        member = {"FCB_OWNER": "0", "FCB_PRIVATE": "0", "FCB_CHAT_ID": "oc_group", "FCB_CHANNEL": "feishu",
                  "FCB_TASK_ID": "201", "FCB_SCOPE": self.member_scope}
        sched = {"FCB_OWNER": "0", "FCB_PRIVATE": "0", "FCB_CHAT_ID": "oc_group", "FCB_CHANNEL": "feishu",
                 "FCB_TASK_ID": "202", "FCB_SCOPE": self.sched_scope, "FCB_SCHEDULE": "proj#S1"}
        return (("主控", self.workdir, owner, self.inst / "inbox" / "private" / "om_file-0-材料.txt"),
                ("成员", self.member_wt, member, self.member_wt / "_tmp" / "附件" / "材料.txt"),
                ("定时", self.sched_wt, sched, self.sched_wt / "_tmp" / "附件" / "材料.txt"))

    def test_owner_member_and_schedule_keep_old_capabilities(self):
        """老本事：三种身份都能读技能（直放、软链、插件）、项目文件和自己的附件，跑本实例 tasks.py 通道命令和 git 常用命令。"""
        for label, cwd, env, attachment in self.identities():
            with self.subTest(identity=label):
                for skill in self.skill_paths:
                    rc, out = self.call("Read", {"file_path": str(skill)}, cwd, env)
                    self.assertEqual(0, rc, label + " 读技能 " + str(skill) + " 被拦：" + out[-500:])
                rc, out = self.call("Read", {"file_path": str(self.repo / "README.md")}, cwd, env)
                self.assertEqual(0, rc, label + " 读项目文件被拦：" + out[-500:])
                rc, out = self.call("Read", {"file_path": str(attachment)}, cwd, env)
                self.assertEqual(0, rc, label + " 读自己的附件被拦：" + out[-500:])
                for op in ("help", "inbox"):
                    cmd = "python3 " + str(self.inst / "tasks.py") + " " + op + " i1"
                    rc, out = self.call("Bash", {"command": cmd}, cwd, env)
                    self.assertEqual(0, rc, label + " tasks.py " + op + " 被拦：" + out[-500:])
                for cmd in ("git status --short", "git diff --stat", "git log --oneline -3"):
                    rc, out = self.call("Bash", {"command": cmd}, cwd, env)
                    self.assertEqual(0, rc, label + " " + cmd + " 被拦：" + out[-500:])

    def test_credentials_stay_blocked_for_every_identity(self):
        """凭据照拦：结构化读和 Bash 尽力拦都不能因技能白名单放松；~/.claude/projects 仍是私密记录。"""
        rows = [
            ("Read", {"file_path": str(self.home / ".ssh" / "id_rsa")}),
            ("Read", {"file_path": str(self.home / ".claude" / "projects" / "x" / "s.jsonl")}),
            ("Bash", {"command": "cat ~/.aws/credentials"}),
        ]
        for label, cwd, env, _attachment in self.identities():
            for tool, args in rows:
                with self.subTest(identity=label, tool=tool):
                    rc, out = self.call(tool, args, cwd, env)
                    self.assertEqual(2, rc, label + " 凭据没被拦：" + out[-500:])


if __name__ == "__main__":
    unittest.main()
