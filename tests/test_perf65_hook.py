"""perf65 进程内护栏引擎行为测试：内建护栏等价性、跨会话隔离、自定义钩子回落、失败关闭、重载与延迟对照。

Input:  一次性临时实例（真 scaffold 生成，app/hooks 当前代码）、手工构造的 TaskScope JSON；不联网、不起智能体程序
Output: unittest 结果
Pos:    tests/ 下按功能放的文件；走 app/hooks/agent_hook.py 的 run_inproc 公共入口与命令行子进程两种模式对照
"""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT_HOOK = ROOT / "app" / "hooks" / "agent_hook.py"


def _load_agent_hook():
    """按路径加载仓库里的 agent_hook.py（与实例 hooks 里的副本同一份代码）。"""
    sys.path.insert(0, str(ROOT / "app" / "hooks"))
    sys.path.insert(0, str(ROOT / "app"))
    spec = importlib.util.spec_from_file_location("yb_agent_hook_perf65", AGENT_HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parsed(stdout):
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return {"raw": text}


class HookInprocTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="yb-perf65-hook-")
        root = Path(cls.tmp.name)
        cls.work = root
        cls.home = root / "home"
        cls.repo = root / "repo"
        cls.inst = root / "inst"
        cls.scopes = root / "scopes"
        for d in (cls.home / "notes", cls.repo, cls.inst / "work", root / "secret", cls.scopes):
            d.mkdir(parents=True, exist_ok=True)
        (cls.home / "notes" / "note.txt").write_text("hello\n", encoding="utf-8")
        (cls.repo / "a.txt").write_text("alpha\n", encoding="utf-8")
        (root / "secret" / "s.txt").write_text("secret\n", encoding="utf-8")
        (cls.inst / "work" / "w.txt").write_text("work\n", encoding="utf-8")
        cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
        cfg.update(workdir=str(cls.inst / "work"), owner_open_id="ou_perf65_owner", bot_open_id="ou_perf65_bot",
                   private={"paths": [str(root / "secret")]})
        cls.config = cls.inst / "config.json"
        cls.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(cls.inst), "--no-npm"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        if r.returncode:
            raise RuntimeError("scaffold failed:\n" + r.stdout + r.stderr)
        cls.settings = cls.inst / "claude-settings.json"
        cls.original_settings = cls.settings.read_bytes()
        cls.original_config = cls.config.read_bytes()
        cls.hook_log = root / "hook.log"
        cls.ag = _load_agent_hook()
        head = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "perf65-scope", "read": [], "actions": [],
                "devices": [], "mcp": [], "member": "rv", "member_name": "rv", "repo": str(cls.repo)}
        cls.scope = {}
        for name, obj in (
            ("default", dict(head, profile="default", caps="*", tools=[])),
            ("exec", dict(head, profile="scoped", caps=["fs.read.file", "fs.search.content", "fs.search.path", "shell.exec"],
                          tools=["Read", "Grep", "Glob", "Bash"])),
            ("readonly", dict(head, profile="scoped", caps=["fs.read.file"], tools=["Read"])),
            ("read_secret", dict(head, profile="scoped", caps=["fs.read.file"], read=[str(root / "secret")], tools=["Read"])),
            ("read_none", dict(head, profile="scoped", caps=["fs.read.file"], read=[], tools=["Read"])),
        ):
            p = cls.scopes / (name + ".json")
            p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            cls.scope[name] = str(p)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.config.write_bytes(self.original_config)
        self.settings.write_bytes(self.original_settings)
        if self.hook_log.exists():
            self.hook_log.unlink()

    def tearDown(self):
        self.config.write_bytes(self.original_config)
        self.settings.write_bytes(self.original_settings)

    def env(self, **extra):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "LANG": "C.UTF-8",
               "FCB_CONFIG": str(self.config), "FCB_OWNER": "1", "FCB_PRIVATE": "0",
               "YB_HOOK_LOG": str(self.hook_log)}
        env.update(extra)
        return env

    def event(self, tool, args, ev="PreToolUse", extra=None):
        data = {"hook_event_name": ev, "tool_name": tool, "tool_input": args, "cwd": str(self.repo)}
        if extra:
            data.update(extra)
        return data

    def inproc(self, data, **env_extra):
        env = self.env(**env_extra)
        env["YB_HOOK_INPROC"] = "1"
        return self.ag.run_inproc(data, env=env, cwd=str(self.repo), settings_path=str(self.settings))

    def subproc(self, data, raw_input=None, **env_extra):
        env = self.env(**env_extra)
        env["YB_HOOK_INPROC"] = "0"
        inp = raw_input if raw_input is not None else json.dumps(data, ensure_ascii=False)
        r = subprocess.run([sys.executable, str(self.inst / "hooks" / "agent_hook.py")], input=inp,
                           capture_output=True, text=True, env=env, cwd=str(self.repo), timeout=40)
        return r.returncode, r.stdout, r.stderr

    def assert_same(self, data, **env_extra):
        """同进程与子进程模式：(rc, 解析后的 stdout, stderr 是否有内容) 完全一致。"""
        a = self.inproc(data, **env_extra)
        b = self.subproc(data, **env_extra)
        self.assertEqual((a[0], _parsed(a[1]), bool(a[2].strip())),
                         (b[0], _parsed(b[1]), bool(b[2].strip())),
                         f"inproc={a!r} subproc={b!r} data={data!r} env={env_extra!r}")
        return a, b

    def in_worker(self, data, **env_extra):
        """在工作线程里调用 run_inproc，返回 (rc, stdout, stderr)；线程里抛的异常带回主线程。"""
        box, errors = {}, []

        def run():
            try:
                box["out"] = self.inproc(data, **env_extra)
            except BaseException as exc:
                errors.append(exc)

        t = threading.Thread(target=run, name="perf65-worker")
        t.start()
        t.join(40)
        self.assertFalse(t.is_alive(), "工作线程 40 秒没返回")
        if errors:
            raise errors[0]
        return box["out"]

    # ---- 逐项等价性对照 ----
    def test_inproc_matches_subprocess_allow_and_deny(self):
        """正例全部放行、负例全部拦下，且进程内与子进程的 (rc, 解析 stdout, stderr 有无) 一致。"""
        allow = [
            ("git status", self.event("Bash", {"command": "git status"}), {}),
            ("Read 工作区文件", self.event("Read", {"file_path": str(self.repo / "a.txt")}), {}),
            ("MultiEdit 工作区文件", self.event("MultiEdit", {"file_path": str(self.repo / "a.txt"), "edits": []}), {}),
            ("tasks.py handover 服务通道标记", self.event("Bash", {
                "command": f"python3 {self.inst}/tasks.py handover --task proj#1 --text ok"}),
             {"YB_GUARD_CALL": "1", "YB_HARNESS": "agy", "FCB_SCOPE": self.scope["exec"]}),
        ]
        for label, data, env_extra in allow:
            with self.subTest(allow=label):
                a, b = self.assert_same(data, **env_extra)
                self.assertEqual(a[0], 0, f"{label} 应放行：{a!r}")
                if "handover" in label:
                    got = _parsed(a[1]) or {}
                    self.assertTrue(got.get("yb_service_control"), f"服务通道标记没透传：{a!r}")
                    self.assertTrue((_parsed(b[1]) or {}).get("yb_service_control"), f"子进程基线没有标记：{b!r}")
        deny = [
            ("非主人 wecom-cli auth show", self.event("Bash", {"command": "wecom-cli auth show"}), {"FCB_OWNER": "0"}),
            ("非主人 lark-cli --as user", self.event("Bash", {"command": "lark-cli im list --as user"}), {"FCB_OWNER": "0"}),
            ("git push --force origin main", self.event("Bash", {"command": "git push --force origin main"}), {}),
            ("MultiEdit 写实例 config.json", self.event("MultiEdit", {"file_path": str(self.config), "edits": []}), {}),
            ("未知工具", self.event("Frobnicate", {"x": 1}), {"FCB_SCOPE": self.scope["exec"]}),
        ]
        for label, data, env_extra in deny:
            with self.subTest(deny=label):
                a, b = self.assert_same(data, **env_extra)
                self.assertEqual(a[0], 2, f"{label} 应拦下：{a!r}")
        # 损坏 config.json：两边都 exit 2、stderr 非空
        with self.subTest(deny="损坏 config.json"):
            self.config.write_text("{bad", encoding="utf-8")
            a, _ = self.assert_same(self.event("Bash", {"command": "git status"}))
            self.assertEqual(a[0], 2)

    def test_bad_json_and_missing_settings_fail_closed(self):
        """坏 stdin JSON、坏 claude-settings.json：进程内和子进程同样失败关闭 rc=2、stderr 非空。"""
        # 坏 stdin 的 JSON 文本（命令行）与等价的不可解析输入（进程内）
        env0 = self.env(YB_HOOK_INPROC="1")
        with self.subTest(case="bad stdin JSON"):
            env = dict(env0)
            a = self.ag.run_inproc("{bad", env=env, cwd=str(self.repo), settings_path=str(self.settings))
            b = self.subproc(None, raw_input="{bad")
            self.assertEqual(a[0], 2); self.assertEqual(b[0], 2)
            self.assertTrue(a[2].strip()); self.assertTrue(b[2].strip())
        with self.subTest(case="bad settings JSON"):
            self.settings.write_text("{bad", encoding="utf-8")
            a, _ = self.assert_same(self.event("Bash", {"command": "git status"}))
            self.assertEqual(a[0], 2)
            self.assertTrue(a[2].strip())
        with self.subTest(case="missing settings JSON"):
            self.settings.unlink()
            a, _ = self.assert_same(self.event("Bash", {"command": "git status"}))
            self.assertEqual(a[0], 2)
        with self.subTest(case="empty PreToolUse"):
            self.settings.write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")
            a, _ = self.assert_same(self.event("Bash", {"command": "git status"}))
            self.assertEqual(a[0], 2)

    # ---- 身份切换隔离 ----
    def test_identity_and_scope_switch_do_not_leak_state(self):
        """同进程先主人再非主人、切换 FCB_SCOPE 文件，第二次绝不沿用第一次的权限/配置。"""
        cmd = "git push --force origin feature-x"
        ev = self.event("Bash", {"command": cmd})
        first = self.inproc(ev, FCB_OWNER="1")
        self.assertEqual(first[0], 0, f"主人应放行非 main 强推：{first!r}")
        second = self.inproc(ev, FCB_OWNER="0")
        self.assertEqual(second[0], 2, f"非主人不能沿用主人权限：{second!r}")
        third = self.inproc(ev, FCB_OWNER="1")
        self.assertEqual(third[0], 0, f"再切回主人应重新放行：{third!r}")
        # FCB_SCOPE 切换：exec 放 Bash，readonly 只给 Read
        bash_ev = self.event("Bash", {"command": "git status"})
        a = self.inproc(bash_ev, FCB_SCOPE=self.scope["exec"])
        self.assertEqual(a[0], 0, a)
        b = self.inproc(bash_ev, FCB_SCOPE=self.scope["readonly"])
        self.assertEqual(b[0], 2, b)
        c = self.inproc(bash_ev, FCB_SCOPE=self.scope["exec"])
        self.assertEqual(c[0], 0, c)
        # 私有路径范围文件也不能串：先带 secret 的读范围，再空读范围
        sec_ev = self.event("Read", {"file_path": str(self.work / "secret" / "s.txt")})
        s1 = self.inproc(sec_ev, FCB_OWNER="0", FCB_PRIVATE="0", FCB_SCOPE=self.scope["read_secret"])
        self.assertEqual(s1[0], 0, f"范围里批了 secret 应放行：{s1!r}")
        s2 = self.inproc(sec_ev, FCB_OWNER="0", FCB_PRIVATE="0", FCB_SCOPE=self.scope["read_none"])
        self.assertEqual(s2[0], 2, f"空读范围不能沿用上一次的 secret 放行：{s2!r}")
        # 环境/目录/stream 恢复
        before = (dict(os.environ), os.getcwd(), sys.stdin, sys.stdout, sys.stderr)
        self.ag.run_inproc(ev, env={"FCB_CONFIG": str(self.config), "YB_HOOK_LOG": str(self.hook_log), "YO_P65": "1"},
                           cwd=str(self.repo), settings_path=str(self.settings))
        self.assertNotIn("YO_P65", os.environ)
        self.assertEqual((dict(os.environ), os.getcwd(), sys.stdin, sys.stdout, sys.stderr), before)

    # ---- 自定义命令回落 ----
    def test_custom_hooks_fall_back_to_subprocess(self):
        """非 Python 自定义命令、带参数的 Python 调用、hooks 里的自定义 .py 都原样走子进程并生效。"""
        custom_py = self.inst / "hooks" / "my_custom.py"
        custom_py.write_text("import json,sys; json.load(sys.stdin); print(json.dumps({'hookSpecificOutput':{'permissionDecision':'deny','permissionDecisionReason':'custom-py'}}))\n", encoding="utf-8")
        cases = [
            ("sh -c", "sh -c 'echo '\\''{\"hookSpecificOutput\":{\"permissionDecision\":\"deny\",\"permissionDecisionReason\":\"custom-sh\"}}'\\'''", "custom-sh"),
            ("带参数 python", f"{sys.executable} {self.inst}/hooks/git_guard.py --extra", None),
            ("自定义 py", f"{sys.executable} {custom_py}", "custom-py"),
        ]
        for label, command, want in cases:
            with self.subTest(case=label):
                self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [
                    {"matcher": "Bash", "hooks": [{"type": "command", "command": command}]}]}}), encoding="utf-8")
                ev = self.event("Bash", {"command": "git status"})
                a, _ = self.assert_same(ev)
                if want:
                    self.assertEqual(a[0], 2, f"{label} 应拦下：{a!r}")
                    self.assertIn(want, a[2])
                else:
                    # 带参数的 git_guard 回落子进程：git status 放行
                    self.assertEqual(a[0], 0, a)

    # ---- 工作线程与外部锁 ----
    def test_run_inproc_in_worker_thread_handles_signal_and_device_rule(self):
        """工作线程调用 run_inproc：允许的 Bash 正常放行、禁止的强推正常拦下、设备 claude 由 device_guard 按红线拦下（不是 signal 失败关闭）。"""
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["devices"] = [{"name": "testbox", "match": r"^\s*devcli\b",
                            "reset": "devcli reset", "release": "devcli release"}]
        self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

        allow = self.in_worker(self.event("Bash", {"command": "git status"}))
        self.assertEqual(allow[0], 0, f"工作线程里允许的 Bash 被误拦：{allow!r}")
        self.assertNotIn("signal only works", allow[2])

        deny = self.in_worker(self.event("Bash", {"command": "git push --force origin main"}))
        self.assertEqual(deny[0], 2, deny)
        self.assertNotIn("护栏没跑成", deny[2])

        redline = self.in_worker(self.event("Bash", {"command": "devcli run claude -p hi"}))
        self.assertEqual(redline[0], 2, f"设备上的 claude 必须拦下：{redline!r}")
        self.assertIn("claude", redline[2].lower(), f"应是设备红线原因，不是其他失败关闭：{redline!r}")
        self.assertNotIn("护栏没跑成", redline[2])
        self.assertNotIn("signal only works", redline[2])

    def test_run_inproc_uses_caller_lock_and_has_no_builtin_lock(self):
        """run_inproc 接受外部上下文管理器锁，成功和失败退出都释放；模块不再有绕过棘轮的自建锁。"""
        class RecordingLock:
            def __init__(self):
                self.real = threading.Lock()
                self.enters = self.exits = 0

            def __enter__(self):
                self.enters += 1
                self.real.acquire()
                return self

            def __exit__(self, *exc):
                self.exits += 1
                self.real.release()
                return False

        lock = RecordingLock()
        env = self.env()
        env["YB_HOOK_INPROC"] = "1"
        ev = self.event("Bash", {"command": "git status"})
        ok = self.ag.run_inproc(ev, env=env, cwd=str(self.repo), settings_path=str(self.settings), lock=lock)
        self.assertEqual(ok[0], 0, ok)
        self.assertEqual((lock.enters, lock.exits), (1, 1))
        self.assertTrue(lock.real.acquire(blocking=False), "成功返回后外部锁没释放")
        lock.real.release()

        bad = self.ag.run_inproc("{bad", env=env, cwd=str(self.repo), settings_path=str(self.settings), lock=lock)
        self.assertEqual(bad[0], 2, bad)
        self.assertEqual((lock.enters, lock.exits), (2, 2))
        self.assertTrue(lock.real.acquire(blocking=False), "失败返回后外部锁没释放")
        lock.real.release()

        self.assertFalse(hasattr(self.ag, "_LOCK"), "agent_hook 又自带进程内全局锁了")
        self.assertNotIn("getattr(threading", AGENT_HOOK.read_text(encoding="utf-8"),
                         "不能用 getattr(threading, ...) 绕过状态原子性棘轮")

    # ---- 失败关闭 / 重载 ----
    def test_guard_exception_is_fail_closed_and_file_change_reloads(self):
        """内建护栏抛异常 -> PreToolUse 严格 rc=2；改动脚本文件后下次调用自动重新加载。"""
        guard = self.inst / "hooks" / "git_guard.py"
        original = guard.read_bytes()
        try:
            self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": f"{sys.executable} {guard}"}]}]}}), encoding="utf-8")
            ev = self.event("Bash", {"command": "git status"})
            text = original.decode("utf-8")
            anchor = "_hook_failclosed.install()\n"
            self.assertIn(anchor, text)
            broken = text.replace(anchor, anchor + "raise RuntimeError('perf65-boom')\n", 1)
            guard.write_text(broken, encoding="utf-8")
            a, _ = self.assert_same(ev)
            self.assertEqual(a[0], 2, f"护栏异常必须失败关闭：{a!r}")
            self.assertTrue(a[2].strip())
            # 恢复后 + 改标题文案，确认缓存按文件状态失效重载
            changed = original.decode("utf-8").replace("不能强推或删除 main/master。", "perf65 重载后的提示。")
            guard.write_text(changed, encoding="utf-8")
            force = self.event("Bash", {"command": "git push --force origin main"})
            b = self.inproc(force)
            self.assertEqual(b[0], 2)
            self.assertIn("perf65 重载后的提示", b[2])
        finally:
            guard.write_bytes(original)

    # ---- 延迟对照 ----
    def test_inproc_is_much_faster_than_subprocess(self):
        """连续 10 次进程内执行远快于子进程模式，单次平均远低于 100ms。"""
        ev = self.event("Bash", {"command": "git status"})
        self.inproc(ev)   # 预热（首次加载模块）
        t0 = time.perf_counter()
        for _ in range(10):
            r = self.inproc(ev)
            self.assertEqual(r[0], 0, r)
        inproc_avg = (time.perf_counter() - t0) / 10
        t0 = time.perf_counter()
        n = 3
        for _ in range(n):
            r = self.subproc(ev)
            self.assertEqual(r[0], 0, r)
        sub_avg = (time.perf_counter() - t0) / n
        self.assertLess(inproc_avg, 0.1, f"进程内单次平均 {inproc_avg*1000:.1f}ms 应远低于 100ms")
        self.assertGreater(sub_avg / inproc_avg if inproc_avg else 0, 5.0,
                           f"进程内 {inproc_avg*1000:.1f}ms 应至少比子进程 {sub_avg*1000:.1f}ms 快 5 倍")

    # ---- 白名单与顶层脚本直调 ----
    def test_inproc_whitelist_rejects_symlink_escape_and_custom_script(self):
        """进程内白名单只认实例 hooks/ 下真实落点也在 hooks/ 的内建脚本；软链逃逸和自定义脚本回落子进程。"""
        ok = self.ag._inproc_script(f"{sys.executable} {self.inst}/hooks/git_guard.py", [str(self.inst)])
        self.assertIsNot(ok, self.ag._NO_TARGET)
        with tempfile.TemporaryDirectory(prefix="yb-perf65-escape-") as d:
            fake = Path(d)
            hooks, outside = fake / "hooks", fake / "outside"
            hooks.mkdir(); outside.mkdir()
            target = outside / "scope_guard.py"
            target.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
            link = hooks / "scope_guard.py"
            link.symlink_to(target)
            self.assertIs(self.ag._inproc_script(f"{sys.executable} {link}", [str(fake)]), self.ag._NO_TARGET,
                          "软链逃出 hooks/ 的内建文件名不能进程内执行")
            custom = hooks / "my_custom.py"
            custom.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
            self.assertIs(self.ag._inproc_script(f"{sys.executable} {custom}", [str(fake)]), self.ag._NO_TARGET,
                          "不在白名单里的脚本必须回落子进程")

    def test_scope_guard_helpers_importable_without_name_error(self):
        """顶层脚本直接 import 进模块并调用依赖 data/tool 全局的辅助函数，不再因为没有 main() 外层而报 NameError。"""
        path = ROOT / "app" / "hooks" / "scope_guard.py"
        spec = importlib.util.spec_from_file_location("yb_perf65_scope_guard_direct", path)
        mod = importlib.util.module_from_spec(spec)
        old_stdin, old_path, old_excepthook = sys.stdin, list(sys.path), sys.excepthook
        sys.stdin = io.StringIO(json.dumps(self.event("TodoWrite", {})))
        sys.path[:0] = [str(path.parent), str(ROOT / "app")]
        try:
            try:
                spec.loader.exec_module(mod)
            except SystemExit:
                pass
        finally:
            sys.stdin, sys.path[:], sys.excepthook = old_stdin, old_path, old_excepthook
        w = mod._wfpath()
        self.assertIsNotNone(w, "app/wfpath.py 应能加载")
        home = str(self.home)
        # 这几个辅助函数直接引用模块级的 data/tool，只把执行主体搬进 main() 就会 NameError
        self.assertEqual(mod._own_claude_project(w, home), "")
        self.assertFalse(mod._own_agy_spill(str(self.repo / "a.txt"), home))
        self.assertFalse(mod._own_claude_session_dir(str(self.repo / "a.txt"), home))

    # ---- 服务通道标记与 PostToolUse 合并 ----
    def test_service_marker_and_posttooluse_additional_context(self):
        """yb-service-control 透传与 PostToolUse additionalContext 合并：与子进程逐字段一致。"""
        # yb-service-control 在上面的放行正例里已覆盖；这里专门验 PostToolUse 的 additionalContext 合并不误伤
        # 构造一个假任务状态文件让 task_inbox 有可提示的收件箱
        tid = "990001"
        d = self.inst / "state" / "tasks" / tid
        d.mkdir(parents=True, exist_ok=True)
        (d / "inbox.jsonl").write_text(json.dumps({"n": 1, "text": "新指令", "at": time.time()}, ensure_ascii=False) + "\n", encoding="utf-8")
        post = self.event("Bash", {"command": "git status"}, ev="PostToolUse")
        hint = d / "inbox.hint.json"
        hint.unlink(missing_ok=True)
        a = self.inproc(post, FCB_TASK_ID=tid)
        hint.unlink(missing_ok=True)
        b = self.subproc(post, FCB_TASK_ID=tid)
        self.assertEqual((a[0], _parsed(a[1])), (b[0], _parsed(b[1])), f"inproc={a!r} sub={b!r}")
        self.assertEqual(a[0], 0)
