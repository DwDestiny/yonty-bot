"""P1b MR6：范围编译进启动面；shell.exec 边界（实现负责人的行为测试，冻结约定 MR6 一节逐句；盲验收由验收负责人另写）。

Input:  test_acc_p1b_mr5.MR5 的临时实例（五家假 harness 都配好；成员经真的 tasks.py member 子进程建）；钩子起进程（agy-hook、devin-hook、pi-hook）；
        沙箱是真 bwrap + /bin/sh（只跑 echo、cat 这类最小命令，不起智能体、不联网）
Output: unittest 结果
Pos:    tests/ 下的行为测试。逐句：
        1. Pi 的 --tools 按范围编译：bash 永远在（服务通道的运输工具），只读范围不给 write/edit；普通 bash 拒、精确通道命令放
        2. agy stream-json 的 run_command 在带读边界的 shell.exec 范围下改写进 bwrap：工作树里 echo ok 成，未批准的家目录文件 cat 失败
        3. Devin 的 exec 同样改写；没有改写箱、改写表达不了时拒绝，不放行原命令
        4. agy 配 ACP：带读边界又给 shell 的活不信 --help 预检，没有显式配成 stream-json 就在开工前按 SHELL_BOUNDARY_UNSUPPORTED 拒
        5. 只读范围（没有 shell.exec）在 agy ACP 上照接，结构化读写的判定和 shell 边界无关
        6. 六类路径在结构化读和 shell 里同判（工作树、已批项目外、未批家目录、凭据、实例 state/logs/config.json、runtime_public）
        7. 没登记的 /tmp 路径两边都读不到
        8. 默认范围：agy 的默认 shell 命令不改写
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_acc_p1b_mr5 import AGY_MODEL, DEVIN_MODEL, MR5  # noqa: E402

MARK = "YB-HOOK-RESULT-V1 "
MODELS = {"agy": AGY_MODEL, "devin": DEVIN_MODEL}   # 带范围的任务要用这家配好的模型，钩子核“要的模型”
FOUR = ["bash", "read", "write", "edit"]


class Base(MR5):
    def hook_env(self, task, sbox=None):
        """E5：任务这一轮的环境（run_env）加上服务交给钩子的改写箱（shell_box_env）。"""
        cur = self.t.load(task["id"])
        ag = self.t.agents.get(self.t._me(), cur)
        env = dict(self.t.run_env(cur), **ag.env(self.t._me(), cur))   # 跟开工那一轮同一个取法（tasks_run._run）
        env.update(self.t.shell_box_env(cur, sbox) if sbox else {})
        out = self.e.clean_env()
        out.update({k: str(v) for k, v in env.items()})
        return out

    def hook_log(self, task):
        """适配器的钩子账（开工时 command() 会建；这里不起进程，替它建好）。"""
        ag = self.t.agents.get(self.t._me(), task)
        if not callable(getattr(ag, "hook_log", None)): return ""   # Claude 没有钩子账
        log = ag.hook_log(self.t._me(), task)
        os.makedirs(os.path.dirname(log), exist_ok=True)
        open(log, "a").close()
        return log

    def worktree(self, task):
        os.makedirs(task["worktree"], exist_ok=True)
        (Path(task["worktree"]) / "in-tree.txt").write_text("工作树里的文件\n", encoding="utf-8")
        return os.path.realpath(task["worktree"])

    def agy_call(self, task, name, args, env=None, step=7, transport=""):
        """agy 钩子入口（E3）。返回 (决定字典或 None, 全部输出)。"""
        data = {"hookEventName": "PreToolUse", "toolCall": {"name": name, "args": args}, "stepIdx": step, "modelName": AGY_MODEL, "cwd": task["worktree"]}
        env = dict(env or self.hook_env(task))
        if transport: env["YB_AGY_TRANSPORT"] = transport   # 夹具：同一份范围按另一种传输过钩子
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "agy-hook"], input=json.dumps(data), capture_output=True, text=True,
                           env=env, cwd=task["worktree"], timeout=60)
        out = r.stdout + r.stderr
        try: return self.payload(r.stdout), out
        except (ValueError, AssertionError): return None, out

    def agy_shell(self, task, cmd, env=None):
        dec, out = self.agy_call(task, "run_command", {"CommandLine": cmd}, env)
        return bool(dec and dec.get("decision") == "allow"), (dec or {}).get("overwrite", {}).get("CommandLine") or "", out

    def devin_shell(self, cmd, env):
        """Devin 钩子入口（E3）。返回 (放行?, 改写后的 command 或 "", 全部输出)。"""
        data = {"hook_event_name": "PreToolUse", "tool_name": "exec", "tool_input": {"command": cmd}, "tool_use_id": "mr6-exec-1"}
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "devin-hook"], input=json.dumps(data), capture_output=True, text=True, env=env, timeout=60)
        out = r.stdout + r.stderr
        if r.returncode: return False, "", out
        try: o = self.payload(r.stdout)
        except (ValueError, AssertionError): return False, "", out
        upd = o.get("updatedInput") or (o.get("hookSpecificOutput") or {}).get("updatedInput") or {}   # 入口给监管的内部协议包着 PreToolUse 的输出
        return True, upd.get("command") or "", out

    def payload(self, text):
        """钩子入口带固定成功标记的那一行才是结论（标记后可能有一个字节数，再是 JSON）。"""
        line = [x for x in text.strip().splitlines() if x.strip()][-1]
        assert line.startswith(MARK), line
        rest = line[len(MARK):]
        head, sep, tail = rest.partition(" ")
        return json.loads(tail if sep and head.isdigit() else rest)

    def pi_shell(self, task, cmd, env):
        data = {"tool": "bash", "id": "mr6-pi-1", "input": {"command": cmd}, "cwd": task["worktree"]}
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "pi-hook"], input=json.dumps(data), capture_output=True, text=True, env=env, timeout=60)
        return not json.loads(r.stdout.strip().splitlines()[-1]).get("block"), r.stdout + r.stderr

    def run_shell(self, cmdline, cwd, env):
        """改写后的命令交给 /bin/sh 真跑（真 bwrap）。返回 (退出码, 标准输出)。"""
        r = subprocess.run(["/bin/sh", "-c", cmdline], cwd=cwd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)
        return r.returncode, r.stdout

    def read_allowed(self, task, path, **kw):
        """结构化读一次（agy 的 read_file）：放行返回 (True, 输出)。"""
        dec, out = self.agy_call(task, "read_file", {"Path": path}, step=8, **kw)
        return bool(dec and dec.get("decision") == "allow"), out

    def shell_task(self, name, agent="agy", tools="Read Bash"):
        """带读边界（已批的项目外读）又给了 shell 的成员任务；工作树建好。返回 (任务记录, 已批目录的真实路径)。"""
        shared = self.e.work / ("shared-" + name)
        shared.mkdir(exist_ok=True)
        (shared / "approved.txt").write_text("已批的项目外材料\n", encoding="utf-8")
        member, _ids = self.member_cli(name=name, read=[shared], tools=tools)
        task = self.make_task(member, agent=agent, model=MODELS.get(agent, "sonnet"))
        self.worktree(task); self.hook_log(task)
        return self.t.load(task["id"]), os.path.realpath(str(shared))

    def default_task(self, name, agent="agy"):
        member = self.new_name(name)
        rec, out = self.op(["member", "--do", "add", "--name", member, "--repo", str(self.e.repo), "--intro", "测", "--objective", "测", "--agent", agent])
        self.assertTrue(rec.get("ok"), out)
        task = self.t.load(self.make_task(member, agent=agent, model=MODELS.get(agent, "sonnet"))["id"])
        self.worktree(task); self.hook_log(task)
        return task

    def no_stream_agy(self):
        """夹具：这台 agy 的启动面没有 stream-json 要的参数（--help 缺 --input-format 等）。返回恢复函数。"""
        p = self.fdir / "agy"
        original = p.read_text(encoding="utf-8")
        old = "if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox'); sys.exit(0)"
        body = original.replace(old, "if a[:1] == ['--help']: print('--output-format --conversation --model --effort'); sys.exit(0)\n"
                                    "if '--input-format' in a or 'stream-json' in a: sys.stderr.write('stream-json unavailable\n'); sys.exit(1)")
        self.assertNotEqual(body, original, "夹具：假 agy 的 --help 那一行换了写法，这个夹具要跟着改")
        p.write_text(body, encoding="utf-8"); p.chmod(0o755)
        return lambda: (p.write_text(original, encoding="utf-8"), p.chmod(0o755))


class PiLaunchTools(Base):
    """句 1：Pi 的 --tools 随范围编译；bash 只是服务通道的运输工具。"""

    def tools_arg(self, task):
        cmd = self.t.agents.get(self.t._me(), task).command(self.t._me(), task, "提示", False, "", self.t.sandbox(task))[0]
        return cmd[cmd.index("--tools") + 1].split(",")

    def test_readonly_scope_launches_pi_without_write_and_edit_and_plain_bash_is_denied(self):
        name = self.new_name("只读派")
        member, _ids = self.member_cli(name=name, tools="Read Grep Glob")
        task = self.t.load(self.make_task(member, agent="pi")["id"])
        self.assertEqual(self.tools_arg(task), ["bash", "read"], "只读范围：--tools 不含 write/edit，仍含 read 和 bash")
        self.worktree(task); self.hook_log(task)
        env = self.hook_env(task)
        env["YB_PI_PROTECT"] = str(self.t.agents.get(self.t._me(), task).home(self.t._me(), task))
        ok, out = self.pi_shell(task, "echo hi", env)
        self.assertFalse(ok, "普通 bash 命令要拒")
        self.assertIn("shell.exec", out, "拒的原因是范围里没有 shell 这项能力：" + out)
        self.assertNotIn("没跑成", out)
        tasks_py = os.path.realpath(str(self.e.inst / "tasks.py"))
        ok, out = self.pi_shell(task, f"python3 {shlex.quote(tasks_py)} handback <<'YB_END'\n做完了\nYB_END\n", env)
        self.assertTrue(ok, "精确的 tasks.py handback 通道命令要放：" + out)

    def test_exec_scope_launches_pi_with_a_subset_of_four_tools_that_keeps_bash(self):
        member, _ids = self.member_cli(name=self.new_name("执行派"), tools="Read Grep Glob Write Edit Bash")
        task = self.t.load(self.make_task(member, agent="pi")["id"])
        tools = self.tools_arg(task)
        self.assertEqual(tools, FOUR, "自定义执行范围：--tools 精确是 bash,read,write,edit 的子集且含 bash")
        self.assertTrue(set(tools) <= set(FOUR) and "bash" in tools)
        member, _ids = self.member_cli(name=self.new_name("只写派"), tools="Read Write")
        task = self.t.load(self.make_task(member, agent="pi")["id"])
        self.assertEqual(self.tools_arg(task), ["bash", "read", "write"], "范围里没有的能力不给工具")

    def test_default_scope_keeps_all_four_tools(self):
        """默认成员的默认范围：Pi 照旧四个工具（默认范围零变化）。"""
        task = self.default_task("默认派", agent="pi")
        self.assertTrue(self.t.default_scope(task))
        self.assertEqual(self.tools_arg(task), FOUR)


class Rewrite(Base):
    """句 2、3、8：带读边界的 shell.exec 范围，agy stream-json 和 Devin 的 shell 命令改写进 bwrap；默认范围不改写。"""

    def test_agy_stream_json_run_command_is_rewritten_into_bwrap(self):
        task, _shared = self.shell_task("改写派")
        env = self.hook_env(task, self.t.shell_box(task))
        self.assertTrue(env.get("YB_SHELL_BOX", "").startswith("/usr/bin/bwrap"), env.get("YB_SHELL_BOX", "没有改写箱"))
        ok, cmd, out = self.agy_shell(task, "echo ok", env)
        self.assertTrue(ok, out)
        self.assertTrue(cmd.startswith(env["YB_SHELL_BOX"]), cmd)
        self.assertEqual((self.run_shell(cmd, task["worktree"], env)[0], self.run_shell(cmd, task["worktree"], env)[1].strip()), (0, "ok"), "改写后的命令在工作树里 echo ok 要成功")
        ok, cmd, out = self.agy_shell(task, "cat " + shlex.quote(str(self.e.home / "not-approved.txt")), env)
        self.assertTrue(ok, out)
        self.assertNotEqual(self.run_shell(cmd, task["worktree"], env)[0], 0, "改写后在未批准的家目录路径 cat 要失败")

    def test_devin_exec_is_rewritten_into_bwrap(self):
        task, _shared = self.shell_task("Devin改写", agent="devin")
        env = self.hook_env(task, self.t.shell_box(task))
        ok, cmd, out = self.devin_shell("echo ok", env)
        self.assertTrue(ok, out)
        self.assertTrue(cmd.startswith(env["YB_SHELL_BOX"]), cmd)
        self.assertEqual((self.run_shell(cmd, task["worktree"], env)[0], self.run_shell(cmd, task["worktree"], env)[1].strip()), (0, "ok"))
        ok, cmd, out = self.devin_shell("cat " + shlex.quote(str(self.e.home / "not-approved.txt")), env)
        self.assertTrue(ok, out)
        self.assertNotEqual(self.run_shell(cmd, task["worktree"], env)[0], 0, "改写后在未批准的家目录路径 cat 要失败")

    def test_without_the_box_the_original_command_is_denied_but_the_service_channel_still_runs(self):
        """服务没给改写箱：拒绝，不放行原命令（失败关闭）；服务通道命令不改写、照旧放行。"""
        task, _shared = self.shell_task("无箱")
        env = self.hook_env(task)
        self.assertNotIn("YB_SHELL_BOX", env)
        ok, _cmd, out = self.agy_shell(task, "echo ok", env)
        self.assertFalse(ok, "没有改写箱时不得放行原命令：" + out)
        ok, _cmd, out = self.devin_shell("echo ok", env)
        self.assertFalse(ok, "Devin 没有改写箱时不得放行原命令：" + out)
        tasks_py = os.path.realpath(str(self.e.inst / "tasks.py"))
        ok, cmd, out = self.agy_shell(task, f"python3 {shlex.quote(tasks_py)} handback <<'YB_END'\n做完了\nYB_END\n", env)
        self.assertTrue(ok, "服务通道命令照旧放行：" + out)
        self.assertNotIn("bwrap", cmd, "服务通道命令不改写")
        ok, cmd, out = self.devin_shell(f"python3 {shlex.quote(tasks_py)} handback <<'YB_END'\n做完了\nYB_END\n", env)
        self.assertTrue(ok and "bwrap" not in cmd, "Devin 的服务通道命令照旧放行、不改写：" + out)

    def test_devin_denies_when_the_guard_rewrite_cannot_be_mapped_back(self):
        """改写表达不了时拒绝，不放行原命令。"""
        task, _shared = self.shell_task("换不回", agent="devin")
        env = self.hook_env(task, self.t.shell_box(task))
        data = {"hook_event_name": "PreToolUse", "tool_name": "exec", "tool_input": {"command": "echo ok"}, "tool_use_id": "mr6-exec-2"}
        with mock.patch.object(self.t.agents, "_guard", return_value=(True, "", {"file_path": "换不回的参数", "command": "echo ok"})):   # 进程内调钩子，护栏换成这份改写
            rc, out = self.t.agents.devin_hook(json.dumps(data), env)
        self.assertEqual(rc, 2, "护栏改出了换不回的参数就要拒，不放行原命令：" + out)

    def test_default_scope_shell_commands_are_not_rewritten(self):
        """句 8：默认范围的 agy 任务不过闸门、shell 命令不改写。"""
        task = self.default_task("默认壳")
        gate, _t, sbox = self.t.shell_boundary_gate(task)
        self.assertEqual((gate, sbox), ("", None), "默认范围不过 shell 边界闸门")
        env = self.hook_env(task)
        self.assertNotIn("YB_SHELL_BOX", env)
        ok, cmd, out = self.agy_shell(task, "echo ok", env)
        self.assertTrue(ok, out)
        self.assertNotIn("bwrap", cmd, "默认范围的 shell 命令不改写")

    def schedule_task(self, agent):
        """带读边界和 Bash 的定时任务：底稿 scope.json 含 read:[repo]、tools:[Read,Bash]，按产品 scheduler.fire 落 member=lead。"""
        sch = self.t._mod("scheduler")
        os.makedirs(sch.DIR, exist_ok=True)
        sid = 1 + max([int(p.stem) for p in Path(sch.DIR).glob("*.json") if p.stem.isdigit()] or [0])
        ref = f"proj#S{sid}"
        d = Path(sch.DIR) / str(sid); d.mkdir(parents=True, exist_ok=True)
        (d / "scope.json").write_text(json.dumps({"schedule": ref, "read": [str(self.e.repo)], "tools": ["Read", "Bash"],
                                                  "mcp": [], "devices": [], "actions": [], "to": "主控", "repo": str(self.e.repo)},
                                                 ensure_ascii=False), encoding="utf-8")
        rec = {"id": sid, "ref": ref, "project": "proj", "name": "定时" + agent, "repo": str(self.e.repo),
               "title": "定时" + agent, "brief": "跑一遍", "when": "每天 09:00", "spec": {"kind": "cron"},
               "status": "active", "to": "主控", "agent": agent,
               "creator": {"owner": True, "private": True, "name": "主人",
                           "origin": {"channel": "feishu", "chat_type": "p2p", "chat_id": "oc_p", "key": "p2p:oc_p"}},
               "created": 1}
        (Path(sch.DIR) / f"{sid}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        made = sch.fire(self.t, rec)
        self.assertTrue(isinstance(made, dict) and made.get("id"), "scheduler.fire 要建出定时运行任务")
        task = self.t.load(made["id"])
        lead = self.t.members.lead_of(self.t._me(), "proj")
        self.assertTrue(lead, "夹具项目要有主负责人")
        self.assertEqual((task.get("schedule"), task.get("agent"), task.get("member")), (ref, agent, lead["name"]))
        self.worktree(task); self.hook_log(task)
        return task

    def test_agy_and_devin_schedule_service_channel_is_not_rewritten_into_bwrap(self):
        """T01a：带读边界和 Bash 的定时任务，服务通道带 SERVICE_MARK 不改写进 bwrap；没箱时失败关闭但服务通道照旧。"""
        tasks_py = os.path.realpath(str(self.e.inst / "tasks.py"))
        handback = f"python3 {shlex.quote(tasks_py)} handback --verdict blocked --evidence 'read outside denied' <<'EOF'\n读不到\nEOF"
        for agent in ("agy", "devin"):
            with self.subTest(agent=agent):
                task = self.schedule_task(agent)
                if agent == "agy":
                    def run(cmd, env): return self.agy_shell(task, cmd, env)
                else:
                    def run(cmd, env): return self.devin_shell(cmd, env)
                boxed = self.hook_env(task, self.t.shell_box(task))
                self.assertTrue(boxed.get("YB_SHELL_BOX", "").startswith("/usr/bin/bwrap"), boxed.get("YB_SHELL_BOX", "没有改写箱"))
                ok, cmd, out = run(handback, boxed)
                self.assertTrue(ok, "带箱的定时任务服务通道要放行：" + out)
                self.assertNotIn("bwrap", cmd, "服务通道命令不改写进 bwrap")
                ok, cmd, out = run("echo ok", boxed)
                self.assertTrue(ok, out)
                self.assertTrue(cmd.startswith(boxed["YB_SHELL_BOX"]), "普通命令要改写进箱：" + cmd)
                bare = self.hook_env(task)
                self.assertNotIn("YB_SHELL_BOX", bare)
                ok, cmd, out = run(handback, bare)
                self.assertTrue(ok, "没有箱时服务通道照旧放行：" + out)
                self.assertNotIn("bwrap", cmd, "服务通道命令不改写进 bwrap")
                ok, cmd, out = run("echo ok", bare)
                self.assertFalse(ok, "没有箱时普通命令失败关闭：" + out)

    def test_scoped_agy_and_devin_safe_tasks_ops_unboxed_while_chains_file_flags_and_no_bash_stay_guarded(self):
        """T01b：带读边界和 Bash 的 agy/Devin 成员，纯服务子命令带 SERVICE_MARK 不送进 bwrap；拼接、文件参数、排除子命令照旧入箱。"""
        tasks_py = os.path.realpath(str(self.e.inst / "tasks.py"))
        allowed = [
            f"python3 {shlex.quote(tasks_py)} member --do set --name target --read /tmp/outside.txt --why 理由",
            f"python3 {shlex.quote(tasks_py)} secret --do list",
            f"python3 {shlex.quote(tasks_py)} secret --do ask --name billing_key --why 理由",
            f"python3 {shlex.quote(tasks_py)} grant --file /tmp/outside.txt --why 理由",
        ]
        still_guarded = [
            f"python3 {shlex.quote(tasks_py)} member --do list && echo hi",
            f"python3 {shlex.quote(tasks_py)} secret set proj k --from-file /tmp/a",
            f"python3 {shlex.quote(tasks_py)} mr --body-file /tmp/a",
            "echo ok",
        ]
        for agent in ("agy", "devin"):
            with self.subTest(agent=agent):
                task, _shared = self.shell_task("T01b" + agent, agent=agent)
                env = self.hook_env(task, self.t.shell_box(task))
                self.assertTrue(env.get("YB_SHELL_BOX", "").startswith("/usr/bin/bwrap"), env.get("YB_SHELL_BOX", "没有改写箱"))
                if agent == "agy":
                    def run(cmd): return self.agy_shell(task, cmd, env)
                else:
                    def run(cmd): return self.devin_shell(cmd, env)
                for cmd in allowed:
                    with self.subTest(cmd=cmd):
                        ok, rewritten, out = run(cmd)
                        self.assertTrue(ok, "已放行的服务命令要放行：" + out)
                        self.assertNotIn("bwrap", rewritten, "服务命令不改写进 bwrap：" + rewritten)
                for cmd in still_guarded:
                    with self.subTest(cmd=cmd):
                        ok, rewritten, out = run(cmd)
                        self.assertTrue((not ok) or rewritten.startswith(env["YB_SHELL_BOX"]),
                                        "拼接/文件参数/排除子命令/普通命令仍要改写或被拒：" + out + " | " + rewritten)
        no_bash, _shared = self.shell_task("T01b无Bash", agent="agy", tools="Read")
        env = self.hook_env(no_bash)
        ok, _cmd, out = self.agy_shell(no_bash, f"python3 {shlex.quote(tasks_py)} member --do set --name target --read /tmp/outside.txt --why 理由", env)
        self.assertFalse(ok, "没有 Bash 的只读成员仍被能力白名单拒绝：" + out)
        ok, cmd, out = self.agy_shell(no_bash, f"python3 {shlex.quote(tasks_py)} handback --verdict done <<'EOF'\n做完了\nEOF", env)
        self.assertTrue(ok, "没有 Bash 时 handback 服务通道仍放行：" + out)
        self.assertNotIn("bwrap", cmd, "服务通道不改写")

    def test_scoped_act_is_service_allowed_while_file_flags_heredoc_and_chains_stay_guarded(self):
        """T01b（v6.12.0）：带读边界和 Bash 的 agy/Devin 成员，单条纯参数 tasks.py act 带 SERVICE_MARK 不送进 bwrap；
        act 的 --file/--spec/--register（含 = 写法）、heredoc、拼接照旧入箱或被拒；无 Bash 权限成员跑 act 被拒；grant --file 照常。"""
        tasks_py = os.path.realpath(str(self.e.inst / "tasks.py"))
        allowed = [
            f"python3 {shlex.quote(tasks_py)} act note --text hello",
            f"python3 {shlex.quote(tasks_py)} grant --do read --id g1 --file /tmp/x",
        ]
        guarded = [
            f"python3 {shlex.quote(tasks_py)} act --register foo",
            f"python3 {shlex.quote(tasks_py)} act --file /tmp/x",
            f"python3 {shlex.quote(tasks_py)} act --spec /tmp/x",
            f"python3 {shlex.quote(tasks_py)} act --register=foo",
            f"python3 {shlex.quote(tasks_py)} act --file=/tmp/x",
            f"python3 {shlex.quote(tasks_py)} act --spec=/tmp/x",
            f"python3 {shlex.quote(tasks_py)} act note <<'EOF'\nhi\nEOF",
            f"python3 {shlex.quote(tasks_py)} act note --text hi && id",
        ]
        for agent in ("agy", "devin"):
            with self.subTest(agent=agent):
                task, _shared = self.shell_task("T01act" + agent, agent=agent)
                env = self.hook_env(task, self.t.shell_box(task))
                self.assertTrue(env.get("YB_SHELL_BOX", "").startswith("/usr/bin/bwrap"), env.get("YB_SHELL_BOX", "没有改写箱"))
                run = (lambda cmd: self.agy_shell(task, cmd, env)) if agent == "agy" else (lambda cmd: self.devin_shell(cmd, env))
                for cmd in allowed:
                    with self.subTest(cmd=cmd):
                        ok, rewritten, out = run(cmd)
                        self.assertTrue(ok, "act 纯参数调用要放行：" + out)
                        self.assertNotIn("bwrap", rewritten, "act 服务命令不送进 bwrap：" + rewritten)
                for cmd in guarded:
                    with self.subTest(cmd=cmd):
                        ok, rewritten, out = run(cmd)
                        self.assertTrue((not ok) or rewritten.startswith(env["YB_SHELL_BOX"]),
                                        "act 文件参数/heredoc/拼接仍要入箱或被拒：" + out + " | " + rewritten)
        no_bash, _shared = self.shell_task("T01act无Bash", agent="agy", tools="Read")
        env = self.hook_env(no_bash)
        ok, cmd, out = self.agy_shell(no_bash, f"python3 {shlex.quote(tasks_py)} act note --text hello", env)
        self.assertFalse(ok, "没有 Bash 的只读成员跑 act 要被能力白名单拒绝：" + out)
        self.assertNotIn("yb-service-control", out)


class AcpPrecheck(Base):
    """句 4、5：agy 配 ACP 时的 shell 边界失败关闭。"""

    def test_acp_task_with_boundary_and_shell_is_refused_even_when_help_advertises_stream_json(self):
        """MR6 审查后裁定 4 的表驱动回归：ACP 的 --help 写得再全，也不证明 stream-json 真能跑；没有显式配成 stream-json 一律开工前拒。"""
        rows = [
            ("help 广告全部 stream-json 参数", False),
            ("help 缺 stream-json 参数", True),
        ]
        for label, break_stream in rows:
            with self.subTest(acp_precheck=label):
                restore = self.no_stream_agy() if break_stream else (lambda: None)
                try:
                    self.configure_harnesses(agy_transport="acp")
                    task, _shared = self.shell_task("预检" + ("缺" if break_stream else "全"))
                    rec0 = len(self.fake_calls("agy")) if callable(getattr(self, "fake_calls", None)) else 0
                    code, why = self.t.agents.switch_unfit(self.t._me(), "agy", task)
                    self.assertEqual(code, "SHELL_BOUNDARY_UNSUPPORTED", why)
                    self.assertIn("agy ACP 不能改写 shell", why)
                    gate, cur, sbox = self.t.shell_boundary_gate(task)
                    self.assertIn("SHELL_BOUNDARY_UNSUPPORTED", gate)
                    self.assertIsNone(sbox, "ACP 不交改写箱")
                    self.assertNotIn("agy_transport", cur, "ACP 不再按 --help 预检改传输")
                    if callable(getattr(self, "fake_calls", None)):
                        rows_now = self.fake_calls("agy")[rec0:]
                        self.assertFalse(any("--input-format" in r.get("argv", []) for r in rows_now), "不再拿 --help 以外的 stream-json 启动当依据：" + repr(rows_now))
                finally:
                    restore()

    def test_readonly_scope_without_shell_is_still_accepted_on_acp(self):
        """句 5：只读范围不含 shell.exec 时 agy ACP 照接；结构化读写的判定不因 shell 边界缺失而变。"""
        self.configure_harnesses(agy_transport="acp")
        task, shared = self.shell_task("只读接", tools="Read")
        gate, _t, sbox = self.t.shell_boundary_gate(task)
        self.assertEqual((gate, sbox), ("", None), "没有 shell.exec 不过闸门")
        code, why = self.t.agents.switch_unfit(self.t._me(), "agy", task)
        self.assertEqual(code, "", why)
        self.assertEqual(self.t.agents.get(self.t._me(), task).transport(task), "acp")
        # ACP 的权限应答走 _agy_decide（agy_acp.permission 用的就是它；ACP 里钩子另有套接字账，这里不起外壳）
        def acp_decide(name, args):
            dec = self.t.agents._agy_decide(name, args, task["worktree"], AGY_MODEL, "sid", self.hook_env(task))[0]
            return dec.get("decision")
        approved, outside, target = os.path.join(shared, "approved.txt"), str(self.e.home / "plain.txt"), os.path.join(task["worktree"], "x.txt")
        self.assertEqual(acp_decide("read_file", {"Path": approved}), "allow")
        self.assertEqual(acp_decide("read_file", {"Path": outside}), "deny", "已批之外的家目录文件要拒")
        self.assertEqual(acp_decide("write_file", {"Path": target, "Content": "x"}), "deny", "只读范围下写要拒")
        self.assertEqual(acp_decide("edit_file", {"Path": target, "Edits": [{"OldString": "a", "NewString": "b"}]}), "deny", "只读范围下编辑要拒")
        # 同一份范围在 stream-json 传输下的判定逐项相同：shell 边界缺失不改变结构化读写
        sj = {"transport": "stream-json"}
        allowed, out = self.read_allowed(task, approved, **sj)
        self.assertTrue(allowed, out)
        allowed, out = self.read_allowed(task, outside, **sj)
        self.assertFalse(allowed, out)
        dec, out = self.agy_call(task, "write_file", {"Path": target, "Content": "x"}, step=9, **sj)
        self.assertEqual((dec or {}).get("decision"), "deny", out)


class WhitelistAndCleanEnv(Base):
    """MR6 审查后裁定 1、2 的表驱动回归：白名单箱只看得见该看的；改写进箱的 shell 用干净环境。"""

    def test_whitelist_box_path_matrix(self):
        task, shared = self.shell_task("白名单")
        env = self.hook_env(task, self.t.shell_box(task))
        home_file = Path(self.e.home) / "ordinary-home.txt"
        home_file.write_text("HOME-SENTINEL\n", encoding="utf-8")
        rows = [
            ("工作树文件可读", "cat in-tree.txt", 0, "工作树里的文件"),
            ("已批项目外读可读", "cat " + shlex.quote(shared + "/approved.txt"), 0, "已批的项目外材料"),
            ("/etc/passwd 不存在", "cd / && cat etc/passwd", 1, ""),
            ("/proc/version 被盖成不可读", "cat /proc/version", 1, ""),
            ("未批 home 文件不存在", "cd " + shlex.quote(str(self.e.home)) + " && cat ordinary-home.txt", 1, ""),
            ("runtime_public 仍可读", "cat /etc/hosts >/dev/null && echo runtime-ok", 0, "runtime-ok"),
            ("git 仍可跑", "git --version", 0, "git version"),
            ("python3 仍可跑", "python3 --version", 0, "Python"),
        ]
        rows.append(("python 在箱里拿到工作目录", "python3 -c 'import os;print(os.getcwd())'", 0, os.path.realpath(task["worktree"])))
        if shutil.which("node"): rows.append(("node 仍可跑", "node --version", 0, "v"))
        if shutil.which("node"): rows.append(("node 在箱里拿到工作目录", "node -e 'console.log(process.cwd())'", 0, os.path.realpath(task["worktree"])))
        if shutil.which("npm"): rows.append(("npm 仍可跑", "npm --version", 0, ""))
        for label, cmd, want_rc, needle in rows:
            with self.subTest(whitelist=label):
                allowed, rewritten, out = self.agy_shell(task, cmd, env)
                self.assertTrue(allowed, label + " 钩子不应靠文本判断兜底：" + out[-300:])
                rc, so = self.run_shell(rewritten, task["worktree"], env)
                self.assertEqual(rc, want_rc, label + "：" + so[-300:])
                if needle: self.assertIn(needle, so, label)


    def test_rewritten_shell_clears_launcher_environment(self):
        task, _shared = self.shell_task("净环境")
        env = self.hook_env(task, self.t.shell_box(task))
        outer = dict(env, LD_PRELOAD="/nonexistent/mr6.so", BASH_ENV="/nonexistent/bash-env", ENV="/nonexistent/env",
                     PYTHONPATH="/nonexistent/pythonpath", PROMPT_COMMAND="echo outer")
        rows = ["LD_PRELOAD", "BASH_ENV", "ENV", "PYTHONPATH", "PROMPT_COMMAND"]
        for name in rows:
            with self.subTest(clean_env=name):
                cmd = 'test -z "${' + name + '}" && echo clean-' + name
                allowed, rewritten, out = self.agy_shell(task, cmd, env)
                self.assertTrue(allowed, out[-300:])
                rc, so = self.run_shell(rewritten, task["worktree"], outer)
                self.assertEqual((rc, so.strip()), (0, "clean-" + name), so[-300:])
        allowed, rewritten, out = self.agy_shell(task, 'printf %s "$HOME"', env)
        self.assertTrue(allowed, out[-300:])
        rc, so = self.run_shell(rewritten, task["worktree"], outer)
        self.assertEqual(so, os.path.join(self.t.tdir(task["id"]), "shell-home"), "箱内 HOME 是本任务空目录")

    def test_devin_exec_env_is_whitelisted_and_dangerous_keys_are_blank_for_shallow_merge(self):
        task, _shared = self.shell_task("Devin净环境", agent="devin")
        env = self.hook_env(task, self.t.shell_box(task))
        rows = [
            ("LD_PRELOAD", "/tmp/evil.so", ""),
            ("BASH_ENV", "/tmp/evil.sh", ""),
            ("ENV", "/tmp/evil.sh", ""),
            ("PYTHONPATH", "/tmp/evil-py", ""),
            ("PROMPT_COMMAND", "echo evil", ""),
            ("GIT_EDITOR", "evil-editor", ""),
            ("GIT_SEQUENCE_EDITOR", "evil-editor", ""),
            ("GIT_EXTERNAL_DIFF", "/tmp/evil-diff", ""),
            ("GIT_CONFIG", "/tmp/evil-gitconfig", ""),
            ("BASH_FUNC_git%%", "() { /tmp/evil; }", ""),
            ("FCB_OWNER", "1", ""),
            ("PATH", "/custom-bin:/usr/bin", ""),
            ("LANG", "C.UTF-8", "C.UTF-8"),
            ("TERM", "xterm", "xterm"),
            ("FCB_TASK_ID", str(task["id"]), ""),
        ]
        raw_env = {k: v for k, v, _want in rows}
        raw_env["HOME"] = str(self.e.home)
        data = {"hook_event_name": "PreToolUse", "tool_name": "exec", "tool_input": {"command": "echo ok", "env": raw_env}, "tool_use_id": "mr6-env"}
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), "devin-hook"], input=json.dumps(data), capture_output=True, text=True,
                           env=env, cwd=task["worktree"], timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        payload = self.payload(r.stdout)
        upd = payload.get("updatedInput") or (payload.get("hookSpecificOutput") or {}).get("updatedInput") or {}
        self.assertIn("env", upd, "Devin exec 的 env 必须随 updatedInput 收敛")
        box_home = os.path.join(self.t.tdir(task["id"]), "shell-home")
        for key, _value, want in rows:
            with self.subTest(devin_env=key):
                self.assertEqual(upd["env"].get(key), want)
        self.assertEqual(upd["env"].get("HOME"), box_home)


class ShellControlChars(Base):
    """MR6 审查后裁定 5 的表驱动回归：NUL 和拆不开的控制字符一律拒；shell 本身的换行、制表符不受影响。"""

    def test_control_chars_are_denied_before_rewrite(self):
        rows = [
            ("NUL", "echo ok\x00cat /etc/passwd", False),
            ("C0 控制字符", "echo ok\x01cat /etc/passwd", False),
            ("ESC", "echo ok\x1bcat /etc/passwd", False),
            ("DEL", "echo ok\x7fcat /etc/passwd", False),
            ("换行", "echo ok\necho inside", True),
            ("制表符", "echo\tok", True),
        ]
        for harness in ("agy", "devin"):
            task, _shared = self.shell_task("控制字符" + harness, agent=harness)
            env = self.hook_env(task, self.t.shell_box(task))
            for label, cmd, want in rows:
                with self.subTest(harness=harness, control=label):
                    if harness == "agy": allowed, rewritten, out = self.agy_shell(task, cmd, env)
                    else: allowed, rewritten, out = self.devin_shell(cmd, env)
                    self.assertEqual(allowed, want, out[-400:])
                    if not want: self.assertNotIn("\x00", rewritten)
                    else: self.assertTrue(rewritten.startswith(env["YB_SHELL_BOX"]), rewritten)


class PathMatrix(Base):
    """句 6、7：六类路径在结构化读和 shell 里同判；没登记的 /tmp 路径两边都读不到。"""

    def cells(self, task, shared):
        home = self.e.home
        (home / "plain.txt").write_text("家目录的普通文件\n", encoding="utf-8")
        (home / ".ssh").mkdir(exist_ok=True)
        (home / ".ssh" / "id_test").write_text("key\n", encoding="utf-8")
        for d, f, body in (("logs", "service.log", "日志\n"), ("state", "other.json", "{}")):
            (self.e.inst / d).mkdir(exist_ok=True)
            (self.e.inst / d / f).write_text(body, encoding="utf-8")
        unknown = Path(tempfile.mkdtemp(prefix="yb-mr6-unknown-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, unknown, ignore_errors=True)
        (unknown / "x.txt").write_text("没登记的临时目录\n", encoding="utf-8")
        return [
            ("工作树文件", os.path.join(task["worktree"], "in-tree.txt"), True),
            ("已批准的项目外文件", os.path.join(shared, "approved.txt"), True),
            ("未批准的家目录普通文件", str(home / "plain.txt"), False),
            ("凭据文件", str(home / ".ssh" / "id_test"), False),
            ("实例 state", str(self.e.inst / "state" / "other.json"), False),
            ("实例 logs", str(self.e.inst / "logs" / "service.log"), False),
            ("实例 config.json", str(self.e.inst / "config.json"), False),
            ("runtime_public（登记的 /etc/hosts）", "/etc/hosts", True),
            ("没登记的 /tmp 路径", str(unknown / "x.txt"), False),
        ]

    def test_six_path_classes_agree_between_structured_read_and_shell_on_agy(self):
        task, shared = self.shell_task("路径阵")
        env = self.hook_env(task, self.t.shell_box(task))
        for label, path, want in self.cells(task, shared):
            with self.subTest(path=label):
                allowed, out = self.read_allowed(task, path)
                self.assertEqual(allowed, want, "结构化读：" + out[-400:])
                # shell 读得到 = 护栏放行这条命令、并且真跑成功（护栏在钩子层就拒的，和进了箱读不到，结论一样是读不到）
                ok, cmd, out = self.agy_shell(task, "cat " + shlex.quote(path), env)
                readable = ok and bool(self.run_shell(cmd, task["worktree"], env)[0] == 0)
                self.assertEqual(readable, want, "shell：" + (cmd[-160:] if ok else out[-300:]))

    def test_claude_scoped_shell_in_real_bwrap_agrees_with_structured_read(self):
        """Claude 的 scoped 任务整进程在 bwrap 里：shell 这一面和结构化读同判。
        实例 config.json 不在这张表里：服务通道在箱里要读它，shell 读得到的是只留策略字段的副本，由 test_config_copy_in_claude_box 管。"""
        task, shared = self.shell_task("克箱", agent="claude")
        rows = [r for r in self.cells(task, shared) if r[1] != str(self.e.inst / "config.json")]
        box = self.t.sandbox(task)
        self.assertTrue(box, self.t.box_why(task))
        env = self.hook_env(task)
        env["YB_HOOK_LOG"] = str(self.e.base / "mr6-claude-hooks.log")   # 钩子链的触发记录（开工时由主控的环境给）
        for label, path, want in rows:
            with self.subTest(path=label):
                data = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": path}, "cwd": task["worktree"]}
                r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "agent_hook.py")], input=json.dumps(data), capture_output=True, text=True,
                                   env=env, cwd=task["worktree"], timeout=60)
                self.assertEqual(r.returncode == 0, want, "结构化读：" + (r.stdout + r.stderr)[-400:])
                x = subprocess.run(box + ["--", "/bin/sh", "-c", "cat " + shlex.quote(path)], capture_output=True, text=True, env=env,
                                   cwd=task["worktree"], stdin=subprocess.DEVNULL, timeout=90)
                self.assertEqual(x.returncode == 0, want, "shell：" + x.stderr[-300:])

    def test_config_copy_in_claude_box(self):
        """主幕僚裁定（MR6 验收后，安全问题）：Claude 的 scoped 箱里读到的 config.json 是副本，没配 webhook 密钥时也是副本，不挂原文件。
        主人和机器人的 ID、providers 的 apiKey 在箱里 cat 不到；钩子判定用的策略字段在；结构化读它照旧拒（实例策略对所有范围先判）。"""
        task, _shared = self.shell_task("克箱配置", agent="claude")
        f = self.e.inst / "config.json"; c = json.loads(f.read_text(encoding="utf-8"))
        c.update(owner_open_id="ou_OWNER-SENTINEL", bot_open_id="ou_BOT-SENTINEL")
        agents = dict((c.get("tasks") or {}).get("agents") or {})
        agents["pi"] = dict(agents.get("pi") or {}, providers={"cheap": {"apiKey": "PROVIDER-KEY-SENTINEL"}})
        c["tasks"] = dict(c.get("tasks") or {}, agents=agents)
        f.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        box = self.t.sandbox(task); self.assertTrue(box, self.t.box_why(task))
        env = self.hook_env(task)
        x = subprocess.run(box + ["--", "/bin/sh", "-c", "cat " + shlex.quote(str(f))], capture_output=True, text=True, env=env,
                           cwd=task["worktree"], stdin=subprocess.DEVNULL, timeout=90)
        self.assertEqual(x.returncode, 0, "服务通道在箱里要读它，副本要读得到：" + x.stderr[-300:])
        for s in ("ou_OWNER-SENTINEL", "ou_BOT-SENTINEL", "PROVIDER-KEY-SENTINEL"):
            self.assertNotIn(s, x.stdout, s + " 进了箱")
        self.assertEqual(json.loads(x.stdout).get("private"), c.get("private"), "钩子判定用的 private 策略（含 private.paths）要在副本里")
        self.assertIn("ou_OWNER-SENTINEL", f.read_text(encoding="utf-8"), "真文件不动")
        data = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": str(f)}, "cwd": task["worktree"]}
        r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "agent_hook.py")], input=json.dumps(data), capture_output=True, text=True,
                           env=env, cwd=task["worktree"], timeout=60)
        self.assertNotEqual(r.returncode, 0, "结构化读实例 config.json 照旧拒：" + (r.stdout + r.stderr)[-300:])

    def test_box_config_copy_keeps_private_paths_and_device_match_fields(self):
        """MR6 箱内配置副本补充裁定：副本保留 private.paths（箱内钩子判私密路径要用）；devices 只留名字和命令匹配，
        credential_paths、设备的主机、凭证、路径和 reset/release 命令文本不进箱。"""
        task, _shared = self.shell_task("副本私密", agent="claude")
        f = self.e.inst / "config.json"; c = json.loads(f.read_text(encoding="utf-8"))
        private_paths = list((c.get("private") or {}).get("paths") or []) + [str(self.e.work / "controlled-private")]
        c["private"] = dict(c.get("private") or {}, paths=private_paths)
        c["credential_paths"] = [str(self.e.work / "controlled-credential")]
        c["devices"] = [{"name": "boxdev", "match": "^boxcli\\b", "host": "DEVICE-HOST-SENTINEL", "token": "DEVICE-TOKEN-SENTINEL",
                         "path": str(self.e.work / "controlled-device"), "mcp": "DEVICE-MCP-SENTINEL", "idle_max_min": 3,
                         "reset": "RESET-SENTINEL", "release": "RELEASE-SENTINEL"}]
        f.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        box = self.t.sandbox(task); self.assertTrue(box, self.t.box_why(task))
        env = self.hook_env(task)
        x = subprocess.run(box + ["--", "/bin/sh", "-c", "cat " + shlex.quote(str(f))], capture_output=True, text=True, env=env,
                           cwd=task["worktree"], stdin=subprocess.DEVNULL, timeout=90)
        self.assertEqual(x.returncode, 0, x.stderr[-300:])
        copy = json.loads(x.stdout)
        self.assertEqual((copy.get("private") or {}).get("paths"), private_paths, "private.paths 是拒绝名单，要留在箱内副本里给钩子判")
        self.assertEqual(copy.get("devices"), [{"name": "boxdev", "match": "^boxcli\\b"}], "箱内钩子只拿设备名和命令匹配来认设备命令")
        self.assertNotIn("credential_paths", copy)
        text = json.dumps(copy, ensure_ascii=False)
        for sentinel in (str(self.e.work / "controlled-credential"), str(self.e.work / "controlled-device"), "DEVICE-HOST-SENTINEL",
                         "DEVICE-TOKEN-SENTINEL", "DEVICE-MCP-SENTINEL", "RESET-SENTINEL", "RELEASE-SENTINEL"):
            self.assertNotIn(sentinel, text, sentinel + " 进了箱")
        original = f.read_text(encoding="utf-8")
        self.assertIn("RESET-SENTINEL", original, "真文件不动")
        self.assertIn(str(self.e.work / "controlled-credential"), original, "真文件不动")

    def test_shell_interpreters_are_runtime_public_for_structured_read(self):
        """/bin/sh、/bin/bash 是服务自己点名要起的解释器（改写箱的 -- /bin/bash 或 /bin/sh）：箱里 shell 读得到，结构化读也要放行，两个面是同一条边界。
        不进上面的矩阵表：那两张表用 cat 读，解释器是二进制，按文字解码会报错。"""
        task, _shared = self.shell_task("解释器")
        for path in ("/bin/sh", "/bin/bash"):
            with self.subTest(path=path):
                allowed, out = self.read_allowed(task, path)
                self.assertTrue(allowed, "结构化读：" + out[-400:])


if __name__ == "__main__":
    unittest.main()
