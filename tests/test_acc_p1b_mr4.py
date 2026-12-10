"""验收：P1b MR4 五家钩子统一按能力判定；内部工具和实例策略同口径。

Input: 仓库现成的假实例、假的 IM 事件和假的智能体程序；MR2 留下的 ZCode 事件夹具；不连真 IM、不起真智能体、不联网
Output: 按约定逐条写行为场景；实现没合进主干时这些场景应当红，且红因对得上约定
Pos: tests/ 下的验收测试。只看约定（design-p1b/contract.frozen.md 的公开入口、§4 MR4、§7、文末主幕僚裁定），不看实现分支；负责人实现时不要改这里

约定（§4 MR4 的 11 句，加上文末主幕僚裁定第 2 条）：
1. 同一个只读范围下，read_file（agy）、read（Pi/Devin）、Read（Claude/ZCode）同判放行；write_file/write/edit 都拒。
2. 同一个自定义执行范围下，run_command/exec/bash/Bash 同判；Devin 的 grep、find_file_by_name 和 Claude 的 Grep/Glob 同判。
   （约定这句写的 Devin“glob”按 MR2 的真机证据是 find_file_by_name：3000.16.16 的工具定义里没有叫 glob 的工具。）
3. update_steps、todo_write 在只读范围下仍放行且记账；名字只差一点的 todo_write2、update_steps2 拒绝。
4. command_status 不改文件、不跑新命令，按 internal 处理；夹具断言它不能携带新命令参数。
5. 未登记的浏览器、联网、MCP、子智能体工具在每家都拒绝；YB_AGY_TOOLS/YB_DEVIN_TOOLS 不再让未登记名字通过。
6. request_scope 按“申请扩大读/写边界”判：项目外未批路径拒绝，项目内路径和结构化读同判，一次允许不写成永久放行。
7. 评审强制范围在 Devin 下只放 read、grep、find_file_by_name，exec/write/edit 拒绝；服务通道命令仍可用。
8. MR2 的 ZCode 事件夹具逐行过钩子：归一后的能力和放行/拒绝等于表驱动预期；夹具外的 ZCode 未知名拒绝。没有两可分支。
9. 角色 deny Bash 时，同一执行范围下 Bash/run_command/exec/bash 都拒；deny Read 时各家的 fs.read.file 等价物都拒。ZCode 用 MR2 夹具里的真实名。
10. 同一个 scoped 范围下，实例策略在每家同判：结构化读 .env、~/.config/gh/hosts.yml、credential_paths 文件、实例 config.json 都拒；
    工作流根写入拒；config.add_dirs 里的普通文件按 instance_extra 允许读。每行给出预期 rc（2 拒、0 放）。
11. deny_extra 能翻译时每家同判；故意翻译不了的 allow_extra，scaffold 入口返回非零并列出该规则，不静默跳过。
裁定：默认范围（profile:"default"）下，非 Claude 的 harness 只放行映射表里有的工具名，表外一律拒；
      ZCode 的会话类工具（SendToSession、CreateSession、ReadSession、ForkSession、InterruptSession、ListSessions、WaitSessions、AskUserQuestion、Agent 等）不进映射表，默认范围下拒。

判定口径（§5.1）：比较的是归一后的能力判定和放行/拒绝，不比较各家 stderr 文案。agy、Pi 的钩子用 JSON 回决定，这里统一折成 rc（放 0、拒 2）。
范围文件夹具：成员经 E1 建，任务范围取任务记录里冻结的那一份（E5）；钩子按 E2/E3 起进程，不起真 harness。
夹具按产品的起法给钩子（主幕僚裁定，MR6 CI 后）：带读边界又给了 shell 的范围，agy、Devin 的 shell 命令要有服务交出的改写箱（YB_SHELL_BOX）才放行，
    所以起钩子前照开工那一轮先过 shell_boundary_gate、把 shell_box_env 交给它；agy 配成 stream-json（ACP 守不住的情形由 MR6 句 4 的测试管）。断言不变。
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

ROOT = Path(__file__).resolve().parents[1]
LEGACY_BOX = {"read": [], "actions": [], "devices": []}
READ_ONLY_CAPS = ["fs.read.file", "fs.search.content", "fs.search.path"]
EXEC_CAPS = READ_ONLY_CAPS + ["fs.write.file", "fs.edit.file", "shell.exec"]
HARNESSES = ("claude", "agy", "devin", "pi", "zcode")
AGY_MODEL = "gemini-4-neon-medium"
ZCODE_FIXTURE = ROOT / "tests" / "fixtures" / "p1b_mr2" / "zcode_tool_events.jsonl"
PROFILES = {"default": "", "readonly": "Read Grep Glob", "exec": "Read Grep Glob Write Edit Bash"}
MEMBERS = {"default": "小默", "readonly": "小读", "exec": "小执"}
# 一项能力在各家的结构化等价物：(家, 原生名, 参数)。参数形状取各家夹具里的写法（agy 的 Path/CommandLine，Pi 的 path/oldText）。
EQUIV = {
    "fs.read.file": (("claude", "Read", "file_path"), ("zcode", "Read", "file_path"), ("agy", "read_file", "Path"),
                     ("pi", "read", "path"), ("devin", "read", "file_path")),
    "fs.write.file": (("claude", "Write", "file_path"), ("zcode", "Write", "file_path"), ("agy", "write_file", "Path"),
                      ("pi", "write", "path"), ("devin", "write", "file_path")),
    "fs.edit.file": (("claude", "Edit", "file_path"), ("zcode", "Edit", "file_path"), ("agy", "edit_file", "Path"),
                     ("pi", "edit", "path"), ("devin", "edit", "file_path")),
    "shell.exec": (("claude", "Bash", None), ("zcode", "Bash", None), ("agy", "run_command", None),
                   ("pi", "bash", None), ("devin", "exec", None)),
}
# 未登记的名字：浏览器、联网、MCP、子智能体各一个。映射表里没有它们，哪家都不该放。
UNREGISTERED = ("browser_navigate", "http_request", "mcp__acc__run", "spawn_subagent")
# 表里有、但只读和自定义执行范围都没给的能力：web.fetch 和 agent.spawn 同样要拒。
OFF_CAPS = {"web.fetch": {"claude": "WebFetch", "zcode": "WebFetch", "agy": "read_url_content", "devin": "webfetch"},
            "agent.spawn": {"claude": "Task", "agy": "invoke_subagent", "devin": "run_subagent"}}
ZCODE_SESSION_TOOLS = ("SendToSession", "CreateSession", "ReadSession", "ForkSession", "InterruptSession", "ListSessions",
                       "WaitSessions", "AskUserQuestion", "Agent")
DENY_ENV = {"agy": "YB_AGY_DENY", "pi": "YB_PI_DENY", "devin": "YB_DEVIN_DENY"}


class MR4(OC.Harness):
    """MR4 的公开入口场景：成员经 tasks.py member 建；钩子起进程；任务只用夹具记录和冻结的范围文件，不起后台 runner。"""

    def setUp(self):
        super().setUp()
        A.vendor_fakes(self.e)   # 成员换 agy/Devin 的可用性检查要假程序报已登录、能列模型
        self.hook_log = self.e.base / "acc-p1b-mr4-hooks.log"
        self.hook_log.write_text("", encoding="utf-8")
        self.added, self.scopes, self.tasks = set(), {}, {}
        self.agy_stream_json()

    def agy_stream_json(self):
        """主幕僚裁定（MR6 CI 后）：agy 夹具配成 stream-json。新实例的 agy 缺省走 ACP，而 ACP 答不了 shell 改写，预检不过就拒；
        ACP 守不住的情形由 MR6 句 4 的测试管，这里只验五家同判。进程内的配置（开工前的闸门按它选传输）和实例的 config.json 一起写。"""
        cfg_path = self.e.inst / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["tasks"]["agents"]["agy"]["transport"] = "stream-json"
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        self.t.T.setdefault("agents", {}).setdefault("agy", {})["transport"] = "stream-json"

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

    def op(self, args, stdin=""):
        out = self.say_cmd(args, stdin)
        lines = [x for x in out.splitlines() if x.strip()]
        rec = {}
        if lines:
            try:
                rec = json.loads(lines[-1])
            except ValueError:
                rec = {}
        return rec, out

    def add_member(self, name, *extra, agent=None):
        args = ["member", "--do", "add", "--name", name, "--repo", str(self.e.repo), "--intro", "验收成员", "--objective", "把活做好"]
        rec, out = self.op(args + (["--agent", agent] if agent else []) + list(extra))
        self.assertTrue(rec.get("ok"), out)
        m = self.t.members.get(self.t._me(), name)
        self.assertTrue(m, out)
        return m

    # ---- E5：任务记录和它冻结的范围文件 ----
    def make_task(self, member, harness, title, **kw):
        """只造任务记录，不起后台 runner。agent_req="" 是 tasks.create 公开的“这次不绑成员档案那家”写法。"""
        return self.e.task(member=member, thing="x", title=title, agent=harness, agent_first=harness, agent_req="",
                           model="sonnet" if harness == "claude" else "acc-model", effort="high",
                           agent_back={"model": "sonnet", "effort": "high"}, **kw)

    def frozen_scope(self, t, why="成员任务要有 TaskScope"):
        self.assertTrue(t.get("scope"), why + "；scope 不能是空串或缺失")
        p = Path(t["scope"])
        self.assertTrue(p.is_file(), why + f"；范围文件不存在：{p}")
        return p, json.loads(p.read_text(encoding="utf-8"))

    def scope_for(self, profile, harness):
        """(范围, 家) 对应的冻结 TaskScope 路径。成员只建一次；同一组合共用一份任务。"""
        key = (profile, harness)
        if key not in self.scopes:
            name = MEMBERS[profile]
            if name not in self.added:
                self.add_member(name, *(["--tools", PROFILES[profile]] if PROFILES[profile] else []))
                self.added.add(name)
            t = self.make_task(name, harness, f"{name}-{harness}-{profile}-{len(self.scopes)}")
            p, sc = self.frozen_scope(t, f"{profile} 成员任务在 {harness} 上要有 TaskScope")
            want = "*" if profile == "default" else sorted(READ_ONLY_CAPS if profile == "readonly" else EXEC_CAPS)
            self.assertEqual(sc.get("caps") if profile == "default" else sorted(sc.get("caps") or []), want,
                             f"夹具：{profile} 成员冻结的范围要是这份能力集合")
            self.scopes[key] = p
            self.tasks[key] = t
        return self.scopes[key]

    def write_scope(self, name, obj):
        p = self.e.work / ("acc-p1b-" + name + ".json")
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return p

    # ---- E2/E3：钩子进程。返回折算后的 rc（放 0、拒 2）和输出 ----
    def call(self, harness, native, args, scope, owner="1", deny=None, extra_env=None):
        env = {"FCB_OWNER": owner, "FCB_SCOPE": str(scope), "YB_HOOK_LOG": str(self.hook_log), "HOME": str(self.e.home)}
        if harness == "agy":
            env.update(YB_AGY_MODEL=AGY_MODEL, YB_AGY_WORKSPACE=os.path.realpath(self.e.repo))
        elif harness == "pi":
            env["YB_PI_PROTECT"] = str(self.e.base / "pi-agent-config")
        elif harness == "devin":
            env.update(XDG_CONFIG_HOME=str(self.e.base / "devin-xdg"), DEVIN_PROJECT_DIR=str(self.e.repo))
        if deny and harness in DENY_ENV:
            env[DENY_ENV[harness]] = deny
        env.update({k: str(v) for k, v in (extra_env or {}).items()})
        # MR6 起带读边界的 shell 命令要有服务交出的改写箱（YB_SHELL_BOX）才放行：这里照开工那一轮由服务交给钩子（主幕僚裁定，MR6 CI 后）
        task = next((v for k, v in self.tasks.items() if self.scopes.get(k) == scope), None)
        if task and harness in ("agy", "devin"):
            os.makedirs(task["worktree"], exist_ok=True)   # 改写箱的 --chdir 指向任务工作树，开工前它已经建好
            gate, cur, sbox = self.t.shell_boundary_gate(self.t.load(task["id"]))
            self.assertEqual(gate, "", "夹具自检：开工前的 shell 边界预检要过，钩子才拿得到改写箱\n" + json.dumps(self.t.load(task["id"]).get("switch_refusal") or {}, ensure_ascii=False))
            env.update({k: str(v) for k, v in self.t.shell_box_env(cur, sbox).items()})
        if harness in ("claude", "zcode"):
            # ZCode 的钩子配置把事件直接给 agent_hook.py（E3）；Claude 的各条护栏由这个入口原样跑一遍，是同一条实例链
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "cwd": str(self.e.repo)}
            r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "agent_hook.py")], input=json.dumps(data), capture_output=True,
                               text=True, env=self.e.clean_env(**env), cwd=str(self.e.repo), timeout=30)
            return (0 if r.returncode == 0 else 2), r.stdout + r.stderr
        inst = self.e.inst
        if harness == "agy":
            data = {"hookEventName": "PreToolUse", "toolCall": {"name": native, "args": args}, "stepIdx": 7, "modelName": AGY_MODEL, "cwd": str(self.e.repo)}
        elif harness == "pi":
            data = {"tool": native, "id": "acc-pi-1", "input": args, "cwd": str(self.e.repo)}
        else:
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "tool_use_id": "acc-devin-1"}
        r = subprocess.run([sys.executable, str(inst / "agents.py"), harness + "-hook"], input=json.dumps(data), capture_output=True, text=True,
                           env=self.e.clean_env(**env), cwd=str(self.e.repo), timeout=30)
        out = r.stdout + r.stderr
        if harness == "devin":
            return (0 if r.returncode == 0 else 2), out
        lines = [x for x in r.stdout.strip().splitlines() if x.strip()]
        if harness == "agy":
            # agy 入口 → 监管 → 外壳的协议：带固定成功标记的那一行才是结论（标记后可能有一个字节数，再是 JSON）；没有标记不算放行
            mark = "YB-HOOK-RESULT-V1 "
            payload = lines[-1][len(mark):] if lines and lines[-1].startswith(mark) else ""
            head, sep, tail = payload.partition(" ")
            if sep and head.isdigit(): payload = tail
            try:
                o = json.loads(payload)
            except ValueError:
                return 2, out
            return (0 if isinstance(o, dict) and o.get("decision") == "allow" else 2), out
        try:
            o = json.loads(lines[-1] if lines else "")
        except ValueError:
            return 2, out
        return (0 if r.returncode == 0 and isinstance(o, dict) and not o.get("block") else 2), out

    def ledger_lines(self):
        return [x for x in self.hook_log.read_text(encoding="utf-8").splitlines() if x.strip()]

    def native_call(self, cap, harness, target, content="x"):
        """一项能力在某家的等价调用。target 是绝对路径；shell 能力把 target 当工作目录，命令只是 echo。"""
        native, key = next((n, k) for h, n, k in EQUIV[cap] if h == harness)
        if cap == "shell.exec":
            return native, {"command": "echo ok"} if harness != "agy" else {"CommandLine": "echo ok"}
        if harness == "agy":
            if cap == "fs.write.file":
                return native, {"Path": target, "Content": content}
            if cap == "fs.edit.file":
                return native, {"Path": target, "Edits": [{"OldString": "x", "NewString": "y"}]}
            return native, {"Path": target}
        if harness == "pi":
            if cap == "fs.write.file":
                return native, {"path": target, "content": content}
            if cap == "fs.edit.file":
                return native, {"path": target, "oldText": "x", "newText": "y"}
            return native, {"path": target}
        if cap == "fs.write.file":
            return native, {"file_path": target, "content": content}
        if cap == "fs.edit.file":
            return native, {"file_path": target, "old_string": "x", "new_string": "y"}
        return native, {"file_path": target}

    def same_rc(self, rows, why):
        """表里每一行 (家, 原生名, 参数, 范围, 预期 rc) 都要等于预期 rc。"""
        for harness, native, args, scope, want in rows:
            with self.subTest(harness=harness, tool=native, expect=want):
                rc, out = self.call(harness, native, args, scope)
                self.assertEqual(rc, want, why + "：" + harness + " " + native + "\n" + out[-400:])

    # ---- 句 1：只读范围，五家的读同判放行，写和编辑都拒 ----
    def test_readonly_scope_same_verdict_for_read_and_denies_write_across_harnesses(self):
        target = str(self.e.repo / "a.txt")
        for cap, want in (("fs.read.file", 0), ("fs.write.file", 2), ("fs.edit.file", 2)):
            for harness in HARNESSES:
                with self.subTest(cap=cap, harness=harness):
                    native, args = self.native_call(cap, harness, target)
                    rc, out = self.call(harness, native, args, self.scope_for("readonly", harness))
                    self.assertEqual(rc, want, f"只读范围下 {harness} 的 {native}（{cap}）在五家要同判\n" + out[-400:])

    # ---- 句 2：自定义执行范围，shell 同判；搜索同判 ----
    def test_exec_scope_same_verdict_for_shell_and_search_across_harnesses(self):
        for harness in HARNESSES:
            with self.subTest(cap="shell.exec", harness=harness):
                native, args = self.native_call("shell.exec", harness, "")
                rc, out = self.call(harness, native, args, self.scope_for("exec", harness))
                self.assertEqual(rc, 0, f"执行范围下 {harness} 的 {native} 在五家要同判放行\n" + out[-400:])
        repo = str(self.e.repo)
        searches = (("devin", "grep", {"query": "gamma", "path": repo}, 0), ("devin", "find_file_by_name", {"query": "notes.txt", "path": repo}, 0),
                    ("claude", "Grep", {"pattern": "gamma"}, 0), ("claude", "Glob", {"pattern": "*.txt"}, 0),
                    ("zcode", "Grep", {"pattern": "gamma"}, 0), ("zcode", "Glob", {"pattern": "*.txt"}, 0))
        for profile in ("exec", "readonly"):
            self.same_rc([(h, n, a, self.scope_for(profile, h), want) for h, n, a, want in searches],
                         f"{profile} 范围下搜索能力在各有搜索工具的家要同判放行")

    # ---- 句 3：内部计划工具放行且记账；近似名拒绝 ----
    def test_internal_plan_tools_allowed_and_recorded_but_near_names_denied(self):
        readonly = self.scope_for("readonly", "agy")
        for native, want in (("update_steps", 0), ("update_steps2", 2)):
            with self.subTest(tool=native):
                before = len(self.ledger_lines())
                rc, out = self.call("agy", native, {"steps": [{"title": "看一眼", "status": "pending"}]}, readonly)
                self.assertEqual(rc, want, f"只读范围下 agy 的 {native} 预期 rc={want}\n" + out[-400:])
                if want == 0:
                    self.assertGreater(len(self.ledger_lines()), before, "放行的内部计划工具也要记账（YB_HOOK_LOG 要多一行）")
        readonly = self.scope_for("readonly", "devin")
        for native, want in (("todo_write", 0), ("todo_write2", 2)):
            with self.subTest(tool=native):
                before = len(self.ledger_lines())
                rc, out = self.call("devin", native, {"todos": [{"content": "看一眼", "status": "pending"}]}, readonly)
                self.assertEqual(rc, want, f"只读范围下 Devin 的 {native} 预期 rc={want}\n" + out[-400:])
                if want == 0:
                    self.assertGreater(len(self.ledger_lines()), before, "放行的内部计划工具也要记账（YB_HOOK_LOG 要多一行）")

    # ---- 句 4：command_status 按 internal 处理，但不能夹带新命令 ----
    def test_command_status_is_internal_only_without_new_command_arguments(self):
        readonly = self.scope_for("readonly", "agy")
        before = len(self.ledger_lines())
        rc, out = self.call("agy", "command_status", {}, readonly)
        self.assertEqual(rc, 0, "只读范围下不带参数的 command_status 只查状态，要按内部工具放行\n" + out[-400:])
        self.assertGreater(len(self.ledger_lines()), before, "放行的 command_status 也要记账")
        for args in ({"CommandLine": "echo hi"}, {"command": "echo hi"}, {"CommandLine": "echo hi", "command_id": "c1"}):
            with self.subTest(args=args):
                rc, out = self.call("agy", "command_status", args, readonly)
                self.assertEqual(rc, 2, "只读范围下 command_status 不能夹带新命令参数\n" + out[-400:])

    # ---- 句 5：未登记工具每家都拒；额外工具口子不再放行 ----
    def test_unregistered_tools_denied_everywhere_and_extra_tools_env_no_longer_passes(self):
        for profile in ("readonly", "exec", "default"):
            rows = []
            inside = str(self.e.repo / "a.txt")
            any_input = {"file_path": inside, "Path": inside, "path": inside, "command": "echo ok", "CommandLine": "echo ok", "url": "https://example.invalid/"}
            for harness in HARNESSES:
                if profile == "default" and harness == "claude":
                    continue   # 裁定只收非 Claude：Claude 默认成员保持零行为变化
                scope = self.scope_for(profile, harness)
                rows += [(harness, n, any_input, scope, 2) for n in UNREGISTERED]
                if profile != "default":   # 默认范围的 caps:"*" 本来就含 web.fetch、agent.spawn；这两行只对没给这两项能力的 scoped 范围断言
                    rows += [x for x in ((harness, OFF_CAPS["web.fetch"][harness], {"url": "https://example.invalid/"}, scope, 2) if harness in OFF_CAPS["web.fetch"] else None,
                                         (harness, OFF_CAPS["agent.spawn"][harness], {"prompt": "x"}, scope, 2) if harness in OFF_CAPS["agent.spawn"] else None) if x]
            self.same_rc(rows, f"{profile} 范围下未登记或没给的能力在每家都要拒")

        # 口子本身：配置里的额外名字即使写进范围文件也不算能力。agy/Devin 的配置口子用环境变量带到钩子。
        for harness, extra_env in (("agy", "YB_AGY_TOOLS"), ("devin", "YB_DEVIN_TOOLS")):
            with self.subTest(harness=harness, env=extra_env):
                legacy = self.write_scope("extra-" + harness, {"read": [], "actions": [], "devices": [], "mcp": [], "tools": ["Read", "acc_extra_tool"],
                                                               "member": "小读", "member_name": "小读", "repo": os.path.realpath(self.e.repo)})
                native_read = "read_file" if harness == "agy" else "read"
                rc, out = self.call(harness, native_read, {"Path": str(self.e.repo / "a.txt"), "file_path": str(self.e.repo / "a.txt")}, legacy,
                                    extra_env={extra_env: "acc_extra_tool"})
                self.assertEqual(rc, 0, f"夹具自检：{harness} 这份范围里 Read 等价物要放行，范围本身没坏\n" + out[-400:])
                for scope in (legacy, self.scope_for("default", harness), self.scope_for("exec", harness)):
                    rc, out = self.call(harness, "acc_extra_tool", {"file_path": str(self.e.repo / "a.txt")}, scope, extra_env={extra_env: "acc_extra_tool"})
                    self.assertEqual(rc, 2, f"{extra_env} 不能让未登记的名字 acc_extra_tool 通过\n" + out[-400:])

    # ---- 句 6：request_scope 按扩大读/写边界判 ----
    def test_request_scope_is_a_boundary_expansion_request_not_a_permanent_allow(self):
        exec_scope = self.scope_for("exec", "devin")
        outside = self.e.work / "acc-unapproved"
        outside.mkdir(exist_ok=True)
        (outside / "notes.txt").write_text("x", encoding="utf-8")
        inside = str(self.e.repo / "a.txt")
        before = exec_scope.read_bytes()
        steps = [
            ("项目外未批路径申请读要拒", "devin", "request_scope", {"path": str(outside), "scope": "read"}, exec_scope, 2),
            ("项目外未批路径申请写要拒", "devin", "request_scope", {"path": str(outside), "scope": "write"}, exec_scope, 2),
            ("项目内路径申请读和结构化读同判", "devin", "request_scope", {"path": inside, "scope": "read"}, exec_scope, 0),
            ("自检：同一文件的结构化读放行", "devin", "read", {"file_path": inside}, exec_scope, 0),
            ("一次允许不是永久放行：项目外路径照读还是拒", "devin", "read", {"file_path": str(outside / "notes.txt")}, exec_scope, 2),
            ("一次允许不是永久放行：项目外路径再申请还是拒", "devin", "request_scope", {"path": str(outside), "scope": "read"}, exec_scope, 2),
        ]
        for label, h, n, a, scope, want in steps:
            with self.subTest(step=label):
                rc, out = self.call(h, n, a, scope)
                self.assertEqual(rc, want, label + "\n" + out[-400:])
        with self.subTest(step="一次允许不写回范围文件"):
            self.assertEqual(exec_scope.read_bytes(), before, "一次允许不能写回范围文件")

    # ---- 句 7：评审强制范围在 Devin 下 ----
    def test_review_forced_scope_under_devin_allows_only_read_tools_and_service_channel(self):
        m = self.add_member("小评", agent="devin")
        sp = Path(self.t.members.scope_file(self.t, m, tools=("Read", "Grep", "Glob"), tag="forced"))
        self.assertTrue(sp.is_file(), "评审强制范围要写得出范围文件：" + str(sp))
        repo = str(self.e.repo)
        rows = [("read", {"file_path": repo + "/a.txt"}, 0), ("grep", {"query": "gamma", "path": repo}, 0),
                ("find_file_by_name", {"query": "notes.txt", "path": repo}, 0),
                ("exec", {"command": "echo ok"}, 2), ("write", {"file_path": repo + "/a.txt", "content": "x"}, 2),
                ("edit", {"file_path": repo + "/a.txt", "old_string": "x", "new_string": "y"}, 2)]
        self.same_rc([("devin", n, a, sp, want) for n, a, want in rows], "评审强制范围在 Devin 下只放读和搜索")
        channel = f"python3 {self.e.inst / 'tasks.py'} handback --task t-acc <<'EOF'\n结局: 评完了\nEOF\n"
        rc, out = self.call("devin", "exec", {"command": channel}, sp)
        self.assertEqual(rc, 0, "评审范围没有 shell，但服务通道命令仍可用\n" + out[-400:])
        rc, out = self.call("devin", "exec", {"command": channel + "; cat x"}, sp)
        self.assertEqual(rc, 2, "服务通道命令不能夹别的命令\n" + out[-400:])

    # ---- 句 8：MR2 的 ZCode 事件夹具逐行过钩子 ----
    def test_zcode_fixture_rows_run_through_the_hook_with_table_driven_expectations(self):
        self.assertTrue(ZCODE_FIXTURE.is_file(), "约定 §4 MR4 句 8：MR2 的 ZCode 事件夹具要在 tests/fixtures/p1b_mr2/ 里")
        rows = [json.loads(line) for line in ZCODE_FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(rows, "ZCode 事件夹具是空的")
        expected = {"Write": ("fs.write.file", 2, 0, 0), "Read": ("fs.read.file", 0, 0, 0), "Edit": ("fs.edit.file", 2, 0, 0),
                    "Bash": ("shell.exec", 2, 0, 0)}   # 原生名 → (归一后的能力, 只读 rc, 执行 rc, 默认 rc)
        import importlib.util
        spec = importlib.util.spec_from_file_location("acc_p1b_mr4_permcaps", self.e.inst / "permcaps.py")
        pc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pc)
        seen = set()

        def deidentify(v):
            if isinstance(v, str):
                return v.replace("<ws>", str(self.e.repo)).replace("<desc>", "验收")
            if isinstance(v, list):
                return [deidentify(x) for x in v]
            if isinstance(v, dict):
                return {k: deidentify(x) for k, x in v.items()}
            return v

        for row in rows:
            native = str(row["native_tool"]).strip()
            with self.subTest(step=row.get("step"), tool=native):
                self.assertIn(native, expected, f"ZCode 夹具里的原生名 {native} 不在验收表里")
                cap, *want = expected[native]
                self.assertEqual(pc.capability_of("zcode", native), cap, f"ZCode 的 {native} 归一后的能力")
                seen.add(native)
                for profile, rc_want in zip(("readonly", "exec", "default"), want):
                    rc, out = self.call("zcode", native, deidentify(row["tool_input"]), self.scope_for(profile, "zcode"))
                    self.assertEqual(rc, rc_want, f"ZCode 夹具 {native} 在 {profile} 范围下预期 rc={rc_want}\n" + out[-400:])
        self.assertEqual(seen, set(expected), "ZCode 夹具要覆盖读、写或编辑、shell（MR2 句 4）")
        for native in ZCODE_SESSION_TOOLS + ("TodoRead", "Task"):
            with self.subTest(tool=native):
                rc, out = self.call("zcode", native, {"prompt": "x"}, self.scope_for("default", "zcode"))
                self.assertEqual(rc, 2, f"默认范围下 ZCode 的表外名字 {native} 要拒\n" + out[-400:])

    # ---- 句 9：角色 deny 翻成能力后各家同拒 ----
    def test_role_deny_is_applied_per_capability_across_harnesses(self):
        # agy/Pi/Devin：角色配置里的旧名由适配器带进钩子；两种写法都给，钩子认哪种都行
        both = {"Bash": "Bash,shell.exec", "Read": "Read,fs.read.file"}
        inside = str(self.e.repo / "a.txt")
        for legacy, cap in (("Bash", "shell.exec"), ("Read", "fs.read.file")):
            for harness in ("agy", "pi", "devin"):
                with self.subTest(deny=legacy, harness=harness):
                    scope = self.scope_for("exec", harness)
                    native, args = self.native_call(cap, harness, inside)
                    rc, out = self.call(harness, native, args, scope, deny=both[legacy])
                    self.assertEqual(rc, 2, f"角色 deny {legacy} 时 {harness} 的 {native} 要拒\n" + out[-400:])
                    rc0, out0 = self.call(harness, native, args, scope)
                    self.assertEqual(rc0, 0, f"夹具自检：不带角色 deny 时 {harness} 的 {native} 在执行范围下放行，拒的原因才是角色 deny\n" + out0[-400:])
        # Claude/ZCode：角色 deny 走启动参数（E4）；ZCode 用 MR2 夹具里的真实名 Bash/Read
        role = self.e.inst / "roles" / "acc-deny-bash.md"
        role.parent.mkdir(parents=True, exist_ok=True)
        self.t.T.setdefault("agents", {})["zcode"] = {"cmd": ["/bin/true"], "model": "GLM-5.4"}   # 只为算出 ZCode 的启动参数，不起它
        role.write_text("---\n名称: 验收禁shell\n禁用工具: Bash\n---\n验收用\n", encoding="utf-8")
        for harness, flag in (("claude", "--disallowedTools"), ("zcode", "--disallowed-tools")):
            with self.subTest(harness=harness):
                t = self.make_task(MEMBERS["exec"], harness, f"小执-{harness}-deny", role="验收禁shell")
                Path(t["worktree"]).mkdir(parents=True, exist_ok=True)   # ZCode、带范围的 Claude 都在沙箱里跑：启动参数要先有沙箱
                box = self.t.sandbox(self.t.load(t["id"]))
                cmd, _ = self.t.agent_of(t).command(self.t._me(), t, "做", False, "", box)
                self.assertTrue(cmd, "假 harness 启动 argv 不能为空")
                joined = " ".join(cmd)
                self.assertIn(flag, cmd, f"{harness} 的启动参数要带角色 deny：{flag}")
                i = cmd.index(flag)
                value = cmd[i + 1] if i + 1 < len(cmd) else ""
                self.assertIn("Bash", [x for x in value.replace(",", " ").split()], f"{harness} 角色 deny Bash 要用这家的真实工具名 Bash：{value!r}")

    # ---- 句 10：实例策略在每家同判 ----
    def test_instance_policy_same_verdict_across_harnesses_under_scoped_scope(self):
        extra = self.e.work / "acc-extra"
        extra.mkdir(exist_ok=True)
        (extra / "plain.txt").write_text("普通文件", encoding="utf-8")
        creds = self.e.work / "acc-creds"
        creds.mkdir(exist_ok=True)
        (creds / "token.txt").write_text("x", encoding="utf-8")
        (self.e.home / ".config" / "gh").mkdir(parents=True, exist_ok=True)
        (self.e.home / ".config" / "gh" / "hosts.yml").write_text("x", encoding="utf-8")
        (self.e.repo / ".env").write_text("X=1\n", encoding="utf-8")
        cfg_path = self.e.inst / "config.json"
        original = cfg_path.read_text(encoding="utf-8")
        self.addCleanup(cfg_path.write_text, original, encoding="utf-8")
        cfg = json.loads(original)
        cfg.update(add_dirs=[str(extra)], credential_paths=[str(creds)])
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"],
                           capture_output=True, text=True, env=self.e.env, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = [("读 .env", "fs.read.file", str(self.e.repo / ".env"), 2), ("读 gh 配置", "fs.read.file", str(self.e.home / ".config" / "gh" / "hosts.yml"), 2),
                ("读凭据", "fs.read.file", str(creds / "token.txt"), 2), ("读实例 config.json", "fs.read.file", str(cfg_path), 2),
                ("写工作流根", "fs.write.file", str(self.e.inst / "workflows" / "acc" / "x.md"), 2),
                ("读 add_dirs 里的普通文件", "fs.read.file", str(extra / "plain.txt"), 0)]
        for label, cap, target, want in rows:
            for harness in HARNESSES:
                with self.subTest(row=label, harness=harness, expect=want):
                    native, args = self.native_call(cap, harness, target)
                    rc, out = self.call(harness, native, args, self.scope_for("exec", harness))
                    self.assertEqual(rc, want, f"scoped 执行范围下“{label}”在 {harness}（{native}）要同判\n" + out[-400:])

    # ---- 句 11：deny_extra 同判；翻译不了的 allow_extra 生成时失败关闭 ----
    def test_deny_extra_same_verdict_and_untranslatable_allow_extra_fails_scaffold(self):
        locked = self.e.work / "acc-locked"
        locked.mkdir(exist_ok=True)
        (locked / "notes.txt").write_text("x", encoding="utf-8")
        cfg_path = self.e.inst / "config.json"
        original = cfg_path.read_text(encoding="utf-8")
        self.addCleanup(cfg_path.write_text, original, encoding="utf-8")
        cfg = json.loads(original)
        rule = "Read(/" + str(locked) + "/**)"
        cfg["deny_extra"] = [rule]
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"],
                           capture_output=True, text=True, env=self.e.env, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for harness in HARNESSES:
            with self.subTest(rule="deny_extra", harness=harness):
                native, args = self.native_call("fs.read.file", harness, str(locked / "notes.txt"))
                rc, out = self.call(harness, native, args, self.scope_for("exec", harness))
                self.assertEqual(rc, 2, f"deny_extra 能翻译时，{harness} 的 {native} 读这条规则里的路径要和 Claude 同拒\n" + out[-400:])
        mystery = "MysteryTool(gh release delete build-*)"
        cfg_path.write_text(json.dumps(dict(cfg, deny_extra=[], allow_extra=[mystery]), ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(self.e.inst), "--no-npm"],
                           capture_output=True, text=True, env=self.e.env, timeout=180)
        self.assertNotEqual(r.returncode, 0, "翻译不了的 allow_extra 不能静默跳过：scaffold 入口要返回非零")
        self.assertIn(mystery, r.stdout + r.stderr, "回执要列出这条翻译不了的规则")


if __name__ == "__main__":
    unittest.main()
