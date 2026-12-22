"""scope_guard 拆分守卫：门面 + 8 个同级部件不超过 600 行、无循环依赖、截断锚点与 _bind 顺序、只读无 __pycache__ 下进程内等价/加速/低延迟与缓存失效。

Input:  仓库 app/hooks/scope_guard*.py 源码；一次性 scaffold 实例（通关掉全部权限）的只读副本
Output: unittest 结果
Pos:    tests/ 下按功能放的测试；和 test_scope_guard/test_perf65_hook 共用同一个 agent_hook 公共入口
"""
import ast
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "app" / "hooks"
ANCHOR = "sched, path = os.environ.get"
PARTS = ("scope_guard_paths.py", "scope_guard_cred.py", "scope_guard_cred_scan.py", "scope_guard_lex.py",
         "scope_guard_readers.py", "scope_guard_classify.py", "scope_guard_git.py", "scope_guard_eval.py")


def _load_agent_hook(path):
    name = "yb_scope_split_agent_hook_" + str(abs(hash(str(path))))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _walk_chmod(tmp_dir, dmode, fmode):
    for d, dirs, files in os.walk(tmp_dir, topdown=False, followlinks=False):
        for f in files:
            p = os.path.join(d, f)
            if os.path.islink(p): continue
            os.chmod(p, fmode)
        for x in dirs:
            p = os.path.join(d, x)
            if os.path.islink(p): continue
            os.chmod(p, dmode)
        os.chmod(d, dmode)


class ScopeGuardSplitTest(unittest.TestCase):
    def test_parts_and_size(self):
        """拆分文件不超过 600 行的命名入口（A4）：和 test_line_limits_and_no_cycles 同一份判法。"""
        self.test_line_limits_and_no_cycles()

    def test_line_limits_and_no_cycles(self):
        files = sorted(HOOKS.glob("scope_guard*.py"))
        self.assertEqual(9, len(files), [f.name for f in files])
        self.assertEqual({f.name for f in files}, {"scope_guard.py", *PARTS})
        counts = {f.name: len(f.read_text(encoding="utf-8").splitlines()) for f in files}
        too_long = {k: v for k, v in counts.items() if v > 600}
        self.assertEqual({}, too_long, f"scope_guard 拆分文件超过 600 行：{counts}")
        self.assertLessEqual(counts["scope_guard.py"], 600)

        parts = {f.name: f for f in files if f.name != "scope_guard.py"}
        all_bound = {}
        graph = {f.name: set() for f in files}
        for name, path in parts.items():
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            # 部件不得 import scope_guard 或其它部件（避免环）
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    for a in n.names:
                        self.assertFalse(a.name == "scope_guard" or a.name.startswith("scope_guard_"), f"{name} 导入了 {a.name}")
                        if a.name.startswith("scope_guard_") and a.name + ".py" in graph:
                            graph[name].add(a.name + ".py")
                elif isinstance(n, ast.ImportFrom):
                    mod = n.module or ""
                    self.assertFalse(mod == "scope_guard" or mod.startswith("scope_guard_"), f"{name} from {mod} 导入")
            # 顶层 __all__ 且全部是字符串名字，不和其它部件重复
            alls = []
            for n in tree.body:
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets):
                    self.assertEqual(1, len(n.targets))
                    alls = ast.literal_eval(n.value)
            self.assertTrue(isinstance(alls, (list, tuple)) and alls, f"{name} 缺少显式 __all__")
            self.assertTrue(all(isinstance(x, str) and x for x in alls), f"{name} 的 __all__ 不是名字列表")
            for x in alls:
                self.assertNotIn(x, all_bound, f"{name}.{x} 和 {all_bound.get(x)} 重复绑定")
                all_bound[x] = name
            defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            for n in tree.body:
                if isinstance(n, ast.Assign):
                    for t in n.targets:
                        if isinstance(t, ast.Name) and t.id != '__all__': defined.add(t.id)
            self.assertEqual(set(alls), defined, f"{name} 的 __all__ 和顶层定义对不上")

        # 动态加载边：门面对每个部件的 _bind(_part("..."))；不形成环（部件没有指回门面的导入，门面只是加载根）
        facade_path = HOOKS / "scope_guard.py"
        facade_src = facade_path.read_text(encoding="utf-8")
        facade_tree = ast.parse(facade_src, str(facade_path))
        bind_lines, bound_parts = [], []
        for n in ast.walk(facade_tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_bind" and n.args:
                arg = n.args[0]
                if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "_part" and arg.args:
                    pname = ast.literal_eval(arg.args[0])
                    bind_lines.append(n.lineno)
                    bound_parts.append(pname + ".py")
                    self.assertIn(pname + ".py", parts, f"门面绑定了不存在的部件 {pname}")
                    graph["scope_guard.py"].add(pname + ".py")
        self.assertEqual(sorted(bound_parts), sorted(PARTS), "门面没有把 8 个部件都绑回")
        # 环检测
        visiting, done = set(), set()
        def dfs(node):
            if node in done: return
            self.assertNotIn(node, visiting, f"scope_guard 部件依赖成环：{node}")
            visiting.add(node)
            for nxt in graph.get(node, ()): dfs(nxt)
            visiting.remove(node); done.add(node)
        for node in graph: dfs(node)
        # 截断锚点 + 全部 _bind 在它前面
        lines = facade_src.splitlines()
        anchor = next((i for i, line in enumerate(lines, 1) if line.startswith(ANCHOR)), None)
        self.assertIsNotNone(anchor, "scope_guard.py 丢失了 sched, path = os.environ.get 锚点")
        self.assertTrue(bind_lines and all(x < anchor for x in bind_lines), f"_bind 必须在截断锚点之前：{bind_lines} / {anchor}")
        # 顶层必须保留 3 个兜底常量与 tasks_upgrade_command（probe 截断可执行）
        top_names = set()
        for n in facade_tree.body:
            if isinstance(n, ast.FunctionDef): top_names.add(n.name)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name): top_names.add(t.id)
        for needed in ("_CRED_FALLBACK", "_CLAUDE_READABLE_FALLBACK", "_GEMINI_READABLE_FALLBACK", "tasks_upgrade_command", "T"):
            self.assertIn(needed, top_names, f"scope_guard.py 顶层缺少 {needed}")

    def test_truncation_anchor_and_inproc_no_pycache_latency(self):
        base = Path(tempfile.mkdtemp(prefix="yb-scope-split-"))
        self.addCleanup(lambda: (_walk_chmod(str(base), 0o755, 0o644), shutil.rmtree(base, ignore_errors=True)))
        home, repo, inst = base / "home", base / "repo", base / "inst"
        for d in (home / ".ssh", repo, inst):
            d.mkdir(parents=True, exist_ok=True)
        (home / ".ssh" / "id_rsa").write_text("KEY\n", encoding="utf-8")
        (repo / "a.txt").write_text("alpha\n", encoding="utf-8")
        cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
        cfg.update(workdir=str(repo), owner_open_id="ou_scope_split_owner", bot_open_id="ou_scope_split_bot",
                   private={"paths": [str(base / "secret")]})
        (inst / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(inst), "--no-npm"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # 只走 scope_guard 一条护栏链，便于量出单链 CPU 延迟
        settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
            {"type": "command", "command": f"{shlex.quote(sys.executable)} {shlex.quote(str(inst / 'hooks' / 'scope_guard.py'))}"}]}]}}
        (inst / "claude-settings.json").write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
        # 删掉任何 __pycache__，整个副本设只读
        for p in sorted(inst.rglob("__pycache__"), reverse=True):
            shutil.rmtree(p, ignore_errors=True)
        _walk_chmod(str(inst), 0o555, 0o444)
        self.assertEqual([], list(inst.rglob("__pycache__")), "只读副本应无 __pycache__")

        log = base / "hook.log"
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "LANG": "C.UTF-8",
               "FCB_CONFIG": str(inst / "config.json"), "FCB_OWNER": "1", "FCB_PRIVATE": "0",
               "YB_HOOK_LOG": str(log)}
        ag = _load_agent_hook(inst / "hooks" / "agent_hook.py")

        allow_read = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": str(repo / "a.txt")}, "cwd": str(repo)}
        allow_git = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(repo)}
        deny_cred = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": str(home / ".ssh" / "id_rsa")}, "cwd": str(repo)}
        deny_inst = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": str(inst / "config.json"), "content": "x"}, "cwd": str(repo)}
        rows = [("allow Read", allow_read, 0), ("allow git", allow_git, 0), ("deny cred", deny_cred, 2), ("deny inst", deny_inst, 2)]

        def inproc(data):
            e = dict(env); e["YB_HOOK_INPROC"] = None
            return ag.run_inproc(data, env=e, cwd=str(repo), settings_path=str(inst / "claude-settings.json"))

        def subproc(data):
            e = dict(env); e["YB_HOOK_INPROC"] = "0"
            p = subprocess.run([sys.executable, str(inst / "hooks" / "agent_hook.py")], input=json.dumps(data),
                               capture_output=True, text=True, cwd=str(repo), env=e, timeout=40)
            return p.returncode, p.stdout, p.stderr

        for label, data, want in rows:
            with self.subTest(label=label):
                a, b = inproc(data), subproc(data)
                self.assertEqual(a[0], want, f"{label} inproc rc：{a!r}")
                self.assertEqual(b[0], want, f"{label} subproc rc：{b!r}")
                self.assertEqual(a[0], b[0], f"{label} 判定不一致：inproc={a!r} subproc={b!r}")
                self.assertEqual(a[1].strip(), b[1].strip(), f"{label} stdout 不一致：inproc={a!r} subproc={b!r}")
                self.assertEqual(bool(a[2].strip()), bool(b[2].strip()), f"{label} stderr 有无不一致：inproc={a!r} subproc={b!r}")
        self.assertEqual([], list(inst.rglob("__pycache__")), "只读副本跑完不应产生 __pycache__")

        # 延迟：单链 CPU 时间保持低延迟，进程内相对子进程 >= 5x
        inproc(allow_git)  # 预热编译缓存
        n_in, n_sub = 5, 3
        t_cpu0, t_wall0 = time.process_time(), time.perf_counter()
        for _ in range(n_in):
            a = inproc(allow_git)
            self.assertEqual(a[0], 0, a)
        inproc_wall = (time.perf_counter() - t_wall0) / n_in
        inproc_cpu = (time.process_time() - t_cpu0) / n_in
        t0 = time.perf_counter()
        for _ in range(n_sub):
            b = subproc(allow_git)
            self.assertEqual(b[0], 0, b)
        sub_wall = (time.perf_counter() - t0) / n_sub
        speedup = sub_wall / inproc_wall if inproc_wall else 0.0
        print(f"[scope_guard_split] inproc wall={inproc_wall*1000:.2f}ms cpu={inproc_cpu*1000:.2f}ms; "
              f"subproc wall={sub_wall*1000:.2f}ms; speedup={speedup:.1f}x")
        self.assertLess(inproc_cpu, 0.025, f"单链进程内 CPU {inproc_cpu*1000:.2f}ms 应低于 25ms")
        self.assertGreaterEqual(speedup, 5.0, f"进程内加速比 {speedup:.1f}x 应 >= 5x（inproc={inproc_wall*1000:.2f}ms sub={sub_wall*1000:.2f}ms）")

        # 缓存失效：改部件文件 mtime（同 inode）与 inode（同 size/mtime）后都加载新逻辑
        _walk_chmod(str(inst), 0o755, 0o644)
        part = inst / "hooks" / "scope_guard_paths.py"
        orig = part.read_text(encoding="utf-8")
        self.assertEqual(inproc(allow_read)[0], 0, "原始部件应放行 Read 工作区文件")
        idx = orig.index("def private_shape(")
        pos = orig.index("    return False\n", idx)
        flipped = orig[:pos] + "    return True \n" + orig[pos + len("    return False\n"):]
        self.assertEqual(len(flipped.encode("utf-8")), len(orig.encode("utf-8")), "测试开关要同字节数，才能单独验 inode")
        st0 = part.stat()
        part.write_text(flipped, encoding="utf-8")   # 同 inode，新 mtime（强制推到原值之后）
        os.utime(part, ns=(st0.st_atime_ns, st0.st_mtime_ns + 2_000_000_000))
        a = inproc(allow_read)
        self.assertEqual(a[0], 2, f"改 mtime 后应加载新逻辑拦下 Read：{a!r}")
        st1 = part.stat()
        tmp = part.with_name(part.name + ".tmp-new")
        tmp.write_text(orig, encoding="utf-8")
        os.utime(tmp, ns=(st1.st_atime_ns, st1.st_mtime_ns))
        os.replace(tmp, part)                        # 新 inode，保持同 size/mtime
        st2 = part.stat()
        self.assertEqual((st2.st_size, st2.st_mtime_ns), (st1.st_size, st1.st_mtime_ns))
        self.assertNotEqual(st2.st_ino, st1.st_ino)
        a = inproc(allow_read)
        self.assertEqual(a[0], 0, f"改 inode 后应重新加载原始逻辑放行 Read：{a!r}")

        # wfpath 部件同样按 (realpath, inode, mtime_ns, size) 失效：同字节数只改 mtime
        wpart = inst / "wfpath_commit.py"
        worig = wpart.read_text(encoding="utf-8")
        self.assertEqual(inproc(deny_cred)[0], 2, "原始 wfpath 部件应拦下凭据读取")
        widx = worig.index("def claude_output_in_project(")
        wpos = worig.index("    if not project: return False\n", widx)
        wflipped = worig[:wpos] + "    if not project: return True \n" + worig[wpos + len("    if not project: return False\n"):]
        self.assertEqual(len(wflipped.encode("utf-8")), len(worig.encode("utf-8")), "wfpath 测试开关要同字节数，才能单独验 mtime")
        wst0 = wpart.stat()
        wpart.write_text(wflipped, encoding="utf-8")
        os.utime(wpart, ns=(wst0.st_atime_ns, wst0.st_mtime_ns + 2_000_000_000))
        a = inproc(deny_cred)
        self.assertEqual(a[0], 0, f"改 wfpath 部件 mtime 后应加载新逻辑放行凭据读：{a!r}")
        wst1 = wpart.stat()
        wpart.write_text(worig, encoding="utf-8")
        os.utime(wpart, ns=(wst1.st_atime_ns, wst1.st_mtime_ns + 2_000_000_000))
        a = inproc(deny_cred)
        self.assertEqual(a[0], 2, f"恢复 wfpath 部件后应重新拦下凭据读：{a!r}")


if __name__ == "__main__":
    unittest.main()
