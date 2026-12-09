"""验收：P1b MR3 拆 BoxSpec 和 TaskScope；修默认成员 BOX_SCOPE。

Input: 仓库现成的假实例、假的 IM 事件和假的智能体程序；不连真 IM、不起真智能体、不联网
Output: 按约定逐条写行为场景；实现没合进主干时这些场景应当红，且红因对得上约定
Pos: tests/ 下的验收测试。只看约定（design-p1b/contract.frozen.md 的公开入口、§4 MR3、§7），不看实现分支；负责人实现时不要改这里

约定（§4 MR3 的 8 句，加上议题 #199 现场）：
1. 默认成员任务在 agy/Pi/Devin/ZCode 上开工时，run_env 里的权限范围不是 legacy BOX_SCOPE；Read/Bash 等价物不再因“范围-工具：空”被拦。
2. 精确 legacy BOX_SCOPE（{"read":[],"actions":[],"devices":[]}）是沙箱遗留，不产生成员工具白名单；在跑旧任务不重启也能因新钩子恢复工具调用。
3. 默认成员的新 TaskScope 精确含 profile:"default"、caps:"*"、非空 caps_catalog；它不是“没有范围”。
4. Claude 默认成员任务 sandbox(t) 返回空数组，假 harness argv 不以 bwrap 开头；显式 scoped 成员任务 sandbox(t) 不返回空数组。两条同时断言。
5. 主人触发（FCB_OWNER=1）的默认范围 MCP 调用放行；非主人触发且服务器不在 mcp_open_to 的同一调用拒绝。两组输入只差 FCB_OWNER。
6. 非成员普通任务的沙箱仍只看到仓库/工作树和原有白名单；BoxSpec 派生结果不因本 MR 多放任何目录。
7. 显式只读成员任务仍冻结精确三能力集合；升级前冻结的旧 tools:["Read","Grep","Glob"] 读取后得到同一集合，且不含 fs.search.list/fs.read.notebook。
8. 损坏、缺字段、成员退场的范围仍失败关闭；不能因兼容 BOX_SCOPE 把形状不对的权限文件放行。

#199 现场必须单独保住：成员模板“执行”、权限“默认（照普通任务跑）”，从 Claude Code 换成 agy 后基础工具不被拦，
放行集合和 Claude 下相同；Claude 默认成员不进 bwrap。
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402

LEGACY_BOX = {"read": [], "actions": [], "devices": []}
READ_ONLY_CAPS = ["fs.read.file", "fs.search.content", "fs.search.path"]
AGY_MODEL = "gemini-4-neon-medium"
HOOK_MARK = "YB-HOOK-RESULT-V1 "


class MR3(OC.Harness):
    """MR3 的公开入口场景：成员经 tasks.py member 建；钩子起进程；任务只用夹具记录和 run_env，不起后台 runner。"""

    def setUp(self):
        super().setUp()
        A.vendor_fakes(self.e)   # member set --agent agy 的可用性检查要假 agy 报已登录、能列模型
        self.hook_log = self.e.base / "acc-p1b-mr3-hooks.log"
        self.hook_log.write_text("", encoding="utf-8")

    # ---- E1：成员命令行走真的 tasks.py 子进程 ----
    def run_cmd(self, args, stdin=""):
        r = subprocess.run([sys.executable, str(self.e.inst / "tasks.py"), *args], input=stdin, capture_output=True, text=True,
                           env=self.e.clean_env(), timeout=60)
        self.outs.append(r)
        return r

    def say_cmd(self, args, stdin=""):
        lead = self.e.lead_task() or self.e.wake_lead()
        self.b.grant(os.getpid(), {"task": lead["id"]})
        try:
            r = self.run_cmd(args, stdin)
        finally:
            self.b.ungrant(os.getpid())
        return r.stdout + r.stderr

    def op(self, args):
        out = self.say_cmd(args)
        lines = [x for x in out.splitlines() if x.strip()]
        rec = {}
        if lines:
            try:
                rec = json.loads(lines[-1])
            except ValueError:
                rec = {}
        return rec, out

    def add_member(self, name, *extra):
        rec, out = self.op(["member", "--do", "add", "--name", name, "--repo", str(self.e.repo),
                            "--intro", "验收成员", "--objective", "把活做好", *extra])
        self.assertTrue(rec.get("ok"), out)
        m = self.t.members.get(self.t._me(), name)
        self.assertTrue(m, out)
        return m

    def set_member_agent(self, name, agent):
        rec, out = self.op(["member", "--do", "set", "--name", name, "--agent", agent])
        self.assertTrue(rec.get("ok"), out)
        return self.t.members.get(self.t._me(), name)

    # ---- 任务和范围文件夹具（§5.2：任务用测试夹具记录，不起后台 runner；legacy 文件明确手写）----
    def make_task(self, member, harness, title=None):
        """造一个成员任务记录。agent_req="" 是 tasks.create 公开的“这次不绑成员档案那家”写法；这里只造 harness 场景，不测换家。"""
        return self.e.task(member=member, thing="x", title=title or (member + "-" + harness), agent=harness, agent_first=harness,
                           agent_req="", model="sonnet" if harness == "claude" else "acc-model", effort="high",
                           agent_back={"model": "sonnet", "effort": "high"})

    def require_task_scope(self, t, why="成员任务要有 TaskScope"):
        self.assertTrue(t.get("scope"), why + "；scope 不能是空串或缺失")
        p = Path(t["scope"])
        self.assertTrue(p.is_file(), why + f"；范围文件不存在：{p}")
        try:
            sc = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            self.fail(why + f"；范围文件不是 JSON：{e}")
        self.assertIsInstance(sc, dict, why + "；范围文件不是对象")
        return sc

    def v2_scope(self, name, profile="default", caps="*", member="", read=None, mcp=None):
        """按 §2.3 的公开 schema 写一份 MR3 后应能读的任务范围；只用于直接喂钩子，不绑实现内部名字。"""
        p = self.e.work / ("acc-p1b-" + name + ".json")
        sc = {
            "scope_version": 2,
            "caps_catalog": "v1",
            "kind": "member",
            "profile": profile,
            "member": member,
            "member_name": member,
            "freeze_id": "acc-" + name,
            "repo": os.path.realpath(self.e.repo),
            "read": list(read or []),
            "caps": caps,
            "mcp": list(mcp or []),
            "actions": [],
            "devices": [],
            "to": "",
            "schedule": "",
            "live": ["actions", "devices"],
        }
        p.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        return p

    def write_scope(self, name, obj):
        p = self.e.work / ("acc-p1b-" + name + ".json")
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return p

    # ---- E2：scope_guard.py 进程；输入是 Claude 形状 PreToolUse ----
    def scope_hook(self, tool, ti, scope=None, owner="1", cwd=None):
        env = {"FCB_OWNER": owner}
        if scope is not None:
            env["FCB_SCOPE"] = str(scope)
        data = {"tool_name": tool, "tool_input": ti, "cwd": str(cwd or self.e.repo)}
        return subprocess.run([sys.executable, str(self.e.inst / "hooks" / "scope_guard.py")], input=json.dumps(data),
                              capture_output=True, text=True, env=self.e.clean_env(**env), timeout=20)

    def scope_rc(self, tool, ti, scope=None, owner="1"):
        return self.scope_hook(tool, ti, scope, owner).returncode

    def mcp_chain_rc(self, scope, owner):
        """一次 MCP 调用要过的实例 PreToolUse 链：先看范围守卫，再看 MCP 守卫。两次调用的事件相同，只改 FCB_OWNER。"""
        tool, ti = "mcp__acc-server__run", {}
        r = self.scope_hook(tool, ti, scope, owner)
        if r.returncode:
            return r.returncode, r.stdout + r.stderr
        data = {"tool_name": tool, "tool_input": ti, "cwd": str(self.e.repo)}
        r2 = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "mcp_guard.py")], input=json.dumps(data),
                            capture_output=True, text=True, env=self.e.clean_env(FCB_OWNER=owner, FCB_SCOPE=str(scope)), timeout=20)
        return r2.returncode, (r.stdout + r.stderr + r2.stdout + r2.stderr)

    # ---- E3：各家适配器钩子进程；输入是各家原生事件，不起真 harness ----
    def hook_env(self, scope, owner="1", **extra):
        env = {"FCB_OWNER": owner, "FCB_SCOPE": str(scope), "YB_HOOK_LOG": str(self.hook_log), "HOME": str(self.e.home)}
        env.update({k: str(v) for k, v in extra.items()})
        return self.e.clean_env(**env)

    def agy_hook(self, native, args, scope, owner="1"):
        data = {"hookEventName": "PreToolUse", "toolCall": {"name": native, "args": args}, "stepIdx": 7,
                "modelName": AGY_MODEL, "cwd": str(self.e.repo)}
        env = self.hook_env(scope, owner, YB_AGY_MODEL=AGY_MODEL, YB_AGY_WORKSPACE=os.path.realpath(self.e.repo))
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "agy-hook"], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(self.e.repo), timeout=20)
        line = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
        decision = "deny"
        if line.startswith(HOOK_MARK):
            payload = line[len(HOOK_MARK):]
            head, sep, tail = payload.partition(" ")
            if sep and head.isdigit():
                payload = tail
            try:
                decision = json.loads(payload).get("decision") or "deny"
            except ValueError:
                decision = "deny"
        return decision == "allow", r.stdout + r.stderr

    def pi_hook(self, native, args, scope, owner="1"):
        data = {"tool": native, "id": "acc-pi-1", "input": args, "cwd": str(self.e.repo)}
        env = self.hook_env(scope, owner, YB_PI_PROTECT=str(self.e.base / "pi-agent-config"))
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "pi-hook"], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(self.e.repo), timeout=20)
        try:
            block = bool(json.loads(r.stdout).get("block"))
        except ValueError:
            block = True
        return not block and r.returncode == 0, r.stdout + r.stderr

    def devin_hook(self, native, args, scope, owner="1"):
        data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "tool_use_id": "acc-devin-1"}
        env = self.hook_env(scope, owner, XDG_CONFIG_HOME=str(self.e.base / "devin-xdg"), DEVIN_PROJECT_DIR=str(self.e.repo))
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "devin-hook"], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(self.e.repo), timeout=20)
        return r.returncode == 0, r.stdout + r.stderr

    def zcode_hook(self, native, args, scope, owner="1"):
        data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "cwd": str(self.e.repo)}
        env = self.hook_env(scope, owner)
        r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "agent_hook.py")], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=str(self.e.repo), timeout=20)
        return r.returncode == 0, r.stdout + r.stderr

    def native_allow(self, harness, native, args, scope):
        if harness == "agy":
            return self.agy_hook(native, args, scope)
        if harness == "pi":
            return self.pi_hook(native, args, scope)
        if harness == "devin":
            return self.devin_hook(native, args, scope)
        if harness == "zcode":
            return self.zcode_hook(native, args, scope)
        raise AssertionError(harness)

    # ---- 句 1、句 3：默认成员在四家 boxed harness 上有 default TaskScope，基础等价物不放行失败 ----
    def test_default_member_taskscope_on_four_boxed_harnesses(self):
        self.add_member("小权")
        target = str(self.e.repo / "a.txt")
        rows = {
            "agy": ("read_file", {"Path": target}, "run_command", {"CommandLine": "echo ok"}),
            "pi": ("read", {"path": target}, "bash", {"command": "echo ok"}),
            "devin": ("read", {"file_path": target}, "exec", {"command": "echo ok"}),
            "zcode": ("Read", {"file_path": target}, "Bash", {"command": "echo ok"}),
        }
        for harness, (read_tool, read_input, shell_tool, shell_input) in rows.items():
            with self.subTest(harness=harness):
                t = self.make_task("小权", harness)
                sc = self.require_task_scope(t, "默认成员任务在 " + harness + " 上开工时要有 TaskScope")
                self.assertEqual(sc.get("profile"), "default", "默认成员的 TaskScope 要用 profile:\"default\"")
                self.assertEqual(sc.get("caps"), "*", "默认成员的 TaskScope 要 caps:\"*\"")
                self.assertTrue(sc.get("caps_catalog"), "默认成员的 TaskScope 要冻结非空 caps_catalog")
                self.assertNotEqual(sc, LEGACY_BOX, "run_env 里的权限范围不能还是精确 legacy BOX_SCOPE")
                env = self.t.run_env(self.t.load(t["id"]))
                self.assertEqual(env.get("FCB_SCOPE"), t.get("scope"), "run_env 要把这份 TaskScope 交给钩子")
                ok, out = self.native_allow(harness, read_tool, read_input, t["scope"])
                self.assertTrue(ok, harness + " 的 Read 等价物不应被“范围-工具：空”拦：" + out[-500:])
                ok, out = self.native_allow(harness, shell_tool, shell_input, t["scope"])
                self.assertTrue(ok, harness + " 的 Bash 等价物不应被“范围-工具：空”拦：" + out[-500:])

    # ---- 议题 #199 现场：默认执行成员 Claude → agy；基础工具放行集合相同；Claude 默认不进 bwrap ----
    def test_issue199_default_member_switch_to_agy_basic_tools_match_claude(self):
        self.add_member("小执")
        claude_task = self.e.task(member="小执", thing="x", title="小执-claude")
        claude_scope = self.require_task_scope(claude_task, "#199：Claude 下的默认成员也要有 default TaskScope")
        self.assertEqual(claude_scope.get("profile"), "default")
        box = self.t.sandbox(claude_task)
        self.assertEqual(box, [], "Claude 默认成员任务不进 bwrap：sandbox(t) 要返回空数组")
        cmd, _ = self.t.agent_of(claude_task).command(self.t._me(), claude_task, "做", False, "", box)
        self.assertTrue(cmd, "假 harness 启动 argv 不能为空")
        self.assertNotEqual(os.path.basename(cmd[0]), "bwrap", "Claude 默认成员任务的 argv 不能以 bwrap 开头")

        m = self.set_member_agent("小执", "agy")
        self.assertEqual(m.get("agent"), "agy")
        agy_task = self.make_task("小执", "agy", "小执-agy")
        agy_scope = self.require_task_scope(agy_task, "#199：换成 agy 后默认成员仍要有 default TaskScope")
        self.assertEqual(agy_scope.get("profile"), "default")
        self.assertEqual(agy_scope.get("caps"), "*")

        target = str(self.e.repo / "a.txt")
        rows = [
            ("读文件", "Read", {"file_path": target}, "read_file", {"Path": target}),
            ("写文件", "Write", {"file_path": target, "content": "x"}, "write_file", {"Path": target, "Content": "x"}),
            ("编辑文件", "Edit", {"file_path": target, "old_string": "x", "new_string": "y"}, "edit_file", {"Path": target, "Edits": []}),
            ("执行 shell", "Bash", {"command": "echo ok"}, "run_command", {"CommandLine": "echo ok"}),
        ]
        for label, ct, ci, at, ai in rows:
            with self.subTest(tool=label):
                crc = self.scope_rc(ct, ci, claude_task["scope"])
                aok, aout = self.agy_hook(at, ai, agy_task["scope"])
                self.assertEqual(crc, 0, "Claude 下这个基础工具应放行")
                self.assertTrue(aok, "agy 下同一个基础工具应和 Claude 一样放行：" + aout[-500:])
                self.assertNotIn("范围-工具：空", aout, "#199 的原始现场不能再出现")

    # ---- 句 2：精确 legacy BOX_SCOPE 只是沙箱遗留；直接喂钩子就是在跑旧任务不重启进程的场景 ----
    def test_exact_legacy_box_scope_does_not_create_empty_tool_whitelist(self):
        sp = self.write_scope("legacy-box", LEGACY_BOX)
        target = str(self.e.repo / "a.txt")
        self.assertEqual(self.scope_rc("Read", {"file_path": target}, sp), 0,
                         "精确 legacy BOX_SCOPE 不能让 Read 因“范围-工具：空”被拦")
        self.assertEqual(self.scope_rc("Bash", {"command": "echo ok"}, sp), 0,
                         "精确 legacy BOX_SCOPE 不能让 Bash 因“范围-工具：空”被拦")

    def test_default_v2_scope_allows_star_caps_without_member_read_boundary(self):
        sp = self.v2_scope("default-direct")
        target = str(self.e.repo / "a.txt")
        for tool, ti in (
            ("Read", {"file_path": target}),
            ("Bash", {"command": "echo ok"}),
            ("Write", {"file_path": target, "content": "x"}),
            ("WebFetch", {"url": "https://example.invalid/"}),
            ("WebSearch", {"query": "x"}),
        ):
            with self.subTest(tool=tool):
                self.assertEqual(self.scope_rc(tool, ti, sp), 0,
                                 "profile:\"default\" + caps:\"*\" 要按 v1 能力全集放行，而不是按空 tools 白名单拦")

    # ---- 句 5：默认范围 MCP 的主人例外保留 ----
    def test_default_scope_mcp_owner_allowed_non_owner_denied(self):
        sp = self.v2_scope("default-mcp", mcp=[])
        owner_rc, owner_out = self.mcp_chain_rc(sp, "1")
        mate_rc, mate_out = self.mcp_chain_rc(sp, "0")
        self.assertEqual(owner_rc, 0, "主人触发的默认范围 MCP 调用要放行：" + owner_out[-500:])
        self.assertEqual(mate_rc, 2, "非主人触发且服务器不在 mcp_open_to 的同一 MCP 调用要拒绝：" + mate_out[-500:])

    # ---- 句 4：Claude 默认不进 bwrap；显式 scoped 成员仍进 ----
    def test_claude_default_not_sandboxed_but_scoped_member_is_sandboxed(self):
        self.add_member("小默")
        default_task = self.e.task(member="小默", thing="x", title="默认成员")
        self.require_task_scope(default_task, "Claude 默认成员也要有 TaskScope；它不是没有范围")
        self.assertEqual(self.t.sandbox(default_task), [], "Claude 默认成员任务 sandbox(t) 要返回空数组")

        self.add_member("小范围", "--tools", "Read Grep Glob")
        scoped_task = self.make_task("小范围", "claude", "显式只读成员")
        self.require_task_scope(scoped_task, "显式 scoped 成员也要有 TaskScope")
        Path(scoped_task["worktree"]).mkdir(parents=True, exist_ok=True)
        box = self.t.sandbox(scoped_task)
        self.assertIsInstance(box, list, "显式 scoped 成员任务仍要算得出 sandbox(t)")
        self.assertTrue(box, "显式 scoped 成员任务 sandbox(t) 不能返回空数组")

    # ---- 句 6：非成员普通任务的沙箱不多放目录 ----
    def test_non_member_legacy_box_sandbox_does_not_gain_unapproved_directories(self):
        canary = self.e.work / "acc-unapproved-canary"
        canary.mkdir(exist_ok=True)
        sp = self.write_scope("ordinary-legacy-box", LEGACY_BOX)
        t = self.e.task(title="普通", owner=False, scope=str(sp))
        Path(t["worktree"]).mkdir(parents=True, exist_ok=True)
        box = self.t.sandbox(self.t.load(t["id"]))
        self.assertIsInstance(box, list, "非成员普通任务的 legacy BOX_SCOPE 仍要只用于搭沙箱")
        self.assertTrue(box, "非成员普通任务的 legacy BOX_SCOPE 仍要只用于搭沙箱")
        real_repo = os.path.realpath(self.e.repo)
        real_wt = os.path.realpath(t["worktree"])
        real_canary = os.path.realpath(canary)
        self.assertIn(real_repo, box, "仓库仍在沙箱白名单里")
        self.assertIn(real_wt, box, "工作树仍在沙箱白名单里")
        self.assertNotIn(real_canary, box, "未批准、未登记的目录不能因为拆 BoxSpec 被多放进沙箱")

    # ---- 句 7：显式只读成员的新 TaskScope；旧 tools 快照兼容但不放大 ----
    def test_explicit_readonly_member_taskscope_freezes_exact_three_caps(self):
        self.add_member("小读", "--tools", "Read Grep Glob")
        t = self.make_task("小读", "claude", "只读成员")
        sc = self.require_task_scope(t, "显式只读成员任务要有 TaskScope")
        self.assertEqual(sc.get("profile"), "scoped", "显式写了 tools 的成员不是 default")
        self.assertEqual(sorted(sc.get("caps") or []), sorted(READ_ONLY_CAPS),
                         "旧 Read,Grep,Glob 只能翻成精确三能力集合")
        for cap in ("fs.search.list", "fs.read.notebook"):
            self.assertNotIn(cap, sc.get("caps") or [], "只读迁移不能放大到 LS/NotebookRead")

    def test_legacy_readonly_scope_translation_stays_exact(self):
        sc = {
            "read": [], "actions": [], "devices": [], "mcp": [], "tools": ["Read", "Grep", "Glob"],
            "member": "小读", "member_name": "小读", "repo": os.path.realpath(self.e.repo),
        }
        sp = self.write_scope("legacy-readonly", sc)
        target = str(self.e.repo / "a.txt")
        for tool, ti in (("Read", {"file_path": target}), ("Grep", {"pattern": "x"}), ("Glob", {"pattern": "*.txt"})):
            with self.subTest(tool=tool, expect="allow"):
                self.assertEqual(self.scope_rc(tool, ti, sp), 0, "升级前旧只读 tools 的等价能力仍放行")
        for tool, ti in (
            ("LS", {"path": target}), ("NotebookRead", {"notebook_path": target}),
            ("Edit", {"file_path": target}), ("Write", {"file_path": target}),
            ("Bash", {"command": "echo ok"}), ("WebFetch", {"url": "https://example.invalid/"}),
        ):
            with self.subTest(tool=tool, expect="deny"):
                self.assertEqual(self.scope_rc(tool, ti, sp), 2,
                                 "旧 Read,Grep,Glob 不能放大到 fs.search.list/fs.read.notebook，更不能放大到写、shell、web")

    # ---- 句 8：失败关闭 ----
    def test_corrupt_or_incomplete_scope_fails_closed(self):
        bad = self.e.work / "acc-p1b-corrupt-scope.json"
        bad.write_text("{这不是 JSON", encoding="utf-8")
        self.assertEqual(self.scope_rc("Read", {"file_path": str(self.e.repo / "a.txt")}, bad), 2,
                         "损坏的范围文件要失败关闭")
        incomplete = self.write_scope("incomplete", {"read": []})
        self.assertEqual(self.scope_rc("Read", {"file_path": str(self.e.repo / "a.txt")}, incomplete), 2,
                         "缺字段的范围文件要失败关闭")
        near_box = self.write_scope("near-box", dict(LEGACY_BOX, tools=[]))
        self.assertEqual(self.scope_rc("Read", {"file_path": str(self.e.repo / "a.txt")}, near_box), 2,
                         "只是像 BOX_SCOPE、却不是精确 legacy 形状的权限文件不能借兼容放行")

    def test_retired_member_scope_fails_closed(self):
        self.add_member("小退", "--tools", "Read Grep Glob")
        t = self.make_task("小退", "claude", "成员退场前的任务")
        self.require_task_scope(t, "夹具：先有一份成员范围快照")
        self.t.update(t["id"], status="done", _force=True)   # 成员还有在跑任务时不能退场；这里测的是已冻结快照在成员退场后的判定
        rec, out = self.op(["member", "--do", "retire", "--name", "小退", "--why", "验收退场"])
        self.assertTrue(rec.get("ok"), out)
        self.assertEqual(self.scope_rc("Read", {"file_path": str(self.e.repo / "a.txt")}, t["scope"]), 2,
                         "成员退场后，已冻结范围仍要失败关闭")


if __name__ == "__main__":
    unittest.main()
