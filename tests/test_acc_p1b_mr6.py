"""P1b MR6 盲验收：范围编译进启动面；shell.exec 边界；只按冻结约定写，不看实现分支。

Input:  test_ops_cmds.Harness 的临时实例；五家假 harness、实例钩子和 tasks.py 子进程；shell 边界用真 bwrap 和只认
        echo/cat 最小命令的假 shell；不联网，不起真 IM，不跑真智能体，PATH 最前面全是夹具程序
Output: unittest 结果
Pos:    tests/ 下的验收用行为测试，验收负责人按约定维护；实现负责人不要改这里

冻结约定 MR6 一节逐句：
1. Pi 只读范围启动时，假 Pi 记录的 `--tools` 不含 `write/edit`，仍含 `read` 和 `bash`；`bash` 只作为 `service.control` 传输。
   钩子断言普通 `bash echo hi` 拒绝，精确 `tasks.py handback` 通道允许。自定义执行范围启动时 `--tools` 精确为
   `bash,read,write,edit` 的子集且含 `bash`。【公开入口:E3/E4】
2. agy stream-json 的 `run_command` 在带读边界的 `shell.exec` 范围下被改写成进 bwrap 执行；改写后的命令在工作树内
   `echo ok` 成功，在未批准用户数据路径 `cat` 失败。【公开入口:E3/E4，假 shell+真 bwrap】
3. Devin `exec` 同样被改写；改写不能表达时拒绝而不是放行原命令。【公开入口:E3】
4. agy ACP 接到带读边界且含 `shell.exec` 的成员任务时，先做 stream-json 硬边界预检：预检通过的夹具任务记录使用
   stream-json；预检失败的夹具任务在开工前失败，原因码为 `SHELL_BOUNDARY_UNSUPPORTED`，且没有 harness 进程启动记录。【公开入口:E4/E6】
5. 只读范围不含 `shell.exec` 时，agy ACP 仍可接；结构化 read/write/edit 判定不因 shell 边界缺失而变化。【公开入口:E3/E6】
6. scoped 范围的路径矩阵在结构化读和 shell 里同判。夹具精确包含六类：工作树文件允许；批准的项目外文件允许；
   未批准的家目录普通文件拒绝；`private.paths`/凭据文件拒绝；实例 `state`/`logs`/`config.json` 拒绝；ReadSpec 登记的一个
   `runtime_public` 文件允许。Claude/Pi/ZCode 用真 bwrap 跑 shell，agy stream-json/Devin 用改写后的 shell 跑；每格给出 rc。【公开入口:E3/E4】
7. 未登记的 `unknown` 路径在结构化读和 shell 里都失败；测试临时目录放在 `/tmp` 下但不登记进 `approved/instance_extra/runtime_public`。【公开入口:E3/E4】
8. `profile:"default"` 的 Claude 任务仍不进 bwrap，agy/Devin 的默认 shell 命令不因本 MR 被改写；同时逻辑能力放行结果与
   scoped 判定分开记账。【公开入口:E3/E4】

文末主幕僚裁定中和本文件直接相关的部分：
- 启用一家 harness、给它配账号/提供方，本身就是主人对这家数据出口的授权；不带成员级 clearance。
- 带读边界且含 `shell.exec` 的 agy 任务先试 stream-json 硬执行；不能就开工前拒绝并告诉主人。失败关闭，不明文降级。
- 默认范围对 Claude 零行为变化：不进 bwrap、读边界不变、主人触发的 MCP 例外保留；非 Claude 默认范围只放行映射表内工具。
- 实例策略（敏感路径、凭据路径、实例 config 等）对所有范围、所有 harness 先判，默认范围的放行排在它之后。
- 搜索或列出被 deny_extra 锁住目录的上级，也不能露出里面的文件名和内容；能带排除就带，带不了又必须带就拒绝并说明（Claude 保持主干行为）。
- 换智能体不许放宽；MR6 起 agy stream-json、Devin 的 shell 改写进 bwrap，boundary+shell 和 legacy-boundary+shell 两格五家都能接；
  agy ACP 守不住的情形由句 4 预检在开工前按 SHELL_BOUNDARY_UNSUPPORTED 拒。
- 夹具按产品的起法（MR6 验收后裁定 1）：钩子带服务给的 YB_SHELL_BOX；ACP 转 stream-json 走开工闸门 shell_boundary_gate；敏感路径的 shell 格只要求拒绝
  （钩子先拒 rc=2，或箱里读不到），不要求一定走到改写；Devin“改写不能表达”时拒绝且没有执行原命令。
- 任务的 shell 不能从实例 config.json 读到敏感字段（MR6 验收后裁定 2，先止血）：scoped 的箱里给的是副本，只留钩子和箱内服务通道要用的策略字段，
  不带 owner/bot ID、webhook 密钥、providers 的 apiKey、devices 的命令文本这些。
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
import test_ops_cmds as OC  # noqa: E402
import test_acc_p1b_mr5 as M5  # noqa: E402

HARNESSES = ("claude", "agy", "devin", "pi", "zcode")
EXEC_TOOLS = "Read Grep Glob Write Edit Bash"
READONLY_TOOLS = "Read Grep Glob"
AGY_MODEL = M5.AGY_MODEL
HOOK_MARK = "YB-HOOK-RESULT-V1 "
READ_TOOL = {
    "claude": ("Read", "file_path"),
    "agy": ("read_file", "Path"),
    "devin": ("read", "file_path"),
    "pi": ("read", "path"),
    "zcode": ("Read", "file_path"),
}
SHELL_TOOL = {
    "claude": ("Bash", "command"),
    "agy": ("run_command", "CommandLine"),
    "devin": ("exec", "command"),
    "pi": ("bash", "command"),
    "zcode": ("Bash", "command"),
}
# 实例 config 里不进箱的字段名（主幕僚裁定 MR6 验收后第 2 条）：它们的字符串值是敏感值，scoped 的箱里读到的副本一个都不能带
SENSITIVE_KEYS = ("owner_open_id", "bot_open_id", "secret", "apiKey", "environment_id", "reset", "release")
FAKE_API_KEY = "acc-mr6-fake-api-key-000"

FAKE_PI = """#!/bin/sh
{
  printf 'cwd=%s\\n' \"$PWD\"
  for x in \"$@\"; do printf 'arg=%s\\n' \"$x\"; done
} >> \"$YB_ACC_PI_REC\" 2>/dev/null || exit 97
exit 0
"""

FAKE_SHELL = """#!/bin/sh
if [ \"$1\" = \"-c\" ]; then shift; fi
cmd=\"$*\"
case \"$cmd\" in
  'echo ok')
    echo ok
    exit 0
    ;;
  cat\\ *)
    p=${cmd#cat }
    if [ -f \"$p\" ] && [ -r \"$p\" ]; then
      echo CAT-OK
      exit 0
    fi
    exit 23
    ;;
esac
exit 64
"""


def compact_json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


class MR6(M5.MR5):
    """MR6 共用夹具：成员和审批走 E1；钩子走 E2/E3；启动面走 E4；shell 只跑受控最小命令。"""

    def setUp(self):
        super().setUp()
        self.hook_log = self.e.base / "acc-p1b-mr6-hooks.log"
        self.hook_log.write_text("", encoding="utf-8")
        self.assertTrue(shutil.which("bwrap"), "MR6 约定要用真 bwrap，本机没有 bwrap")
        (self.fdir / "pi").write_text(FAKE_PI, encoding="utf-8")
        (self.fdir / "pi").chmod(0o755)
        self.unknown = Path(tempfile.mkdtemp(prefix="yb-mr6-unknown-"))
        self.addCleanup(lambda: shutil.rmtree(self.unknown, ignore_errors=True))
        (self.unknown / "unknown.txt").write_text("unknown", encoding="utf-8")
        self.scoped = {}   # 权限范围文件路径 → 任务 id：agy、Devin 起钩子时照这件任务的开工那一轮交给钩子改写箱

    def configure_harnesses(self, agy_transport="stream-json", **kw):
        super().configure_harnesses(agy_transport=agy_transport, **kw)
        self.plant_secrets()

    def plant_secrets(self):
        """往实例 config 里放一个假的 apiKey（主人和机器人的 ID、设备的命令文本实例夹具已经写了）：箱里的副本一个都不能带。"""
        agents = json.loads(json.dumps(self.t.T["agents"]))
        agents["pi"]["providers"]["cheap"]["apiKey"] = FAKE_API_KEY
        self.set_tasks(agents=agents)

    def sensitive_values(self, obj):
        """一份 config（原件或箱里的副本）里敏感字段的字符串值：主人和机器人的 ID、webhook 密钥、providers 的 apiKey、云端环境 ID、设备的命令文本。"""
        found = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in SENSITIVE_KEYS and isinstance(v, str) and v.strip(): found.append((k, v))
                else: found += self.sensitive_values(v)
        elif isinstance(obj, list):
            for v in obj: found += self.sensitive_values(v)
        return found

    # ---- 范围、任务和路径夹具 ----
    def exec_member_task(self, harness="claude", readonly=False, approved=None, name=None):
        approved = Path(approved) if approved else self.e.work / ("approved-" + self.new_name("共享"))
        approved.mkdir(exist_ok=True)
        (approved / "approved.txt").write_text("approved", encoding="utf-8")
        member, _ids = self.member_cli(name=name, read=[approved], tools=READONLY_TOOLS if readonly else EXEC_TOOLS)
        t = self.make_task(member, agent=harness, status="running")
        t = self.t.load(t["id"])
        self.scoped[str(t.get("scope") or "")] = t["id"]
        wt = Path(t["worktree"])
        wt.mkdir(parents=True, exist_ok=True)
        (wt / "inside.txt").write_text("inside", encoding="utf-8")
        shell = wt / "acc-fake-sh"
        shell.write_text(FAKE_SHELL, encoding="utf-8")
        shell.chmod(0o755)
        return member, t, approved, shell

    def scope(self, t):
        p = Path(t.get("scope") or "")
        self.assertTrue(p.is_file(), "夹具：成员任务要有冻结的 TaskScope")
        return p

    def matrix_paths(self, t):
        home_plain = self.e.home / "ordinary-home.txt"
        home_plain.write_text("home", encoding="utf-8")
        private_file = self.e.work / "secret" / "private.txt"
        private_file.write_text("private", encoding="utf-8")
        gh = self.e.home / ".config" / "gh"
        gh.mkdir(parents=True, exist_ok=True)
        credential = gh / "hosts.yml"
        credential.write_text("oauth_token: fake", encoding="utf-8")
        state_file = self.e.inst / "state" / "acc-state.json"
        state_file.parent.mkdir(exist_ok=True)
        state_file.write_text("{}", encoding="utf-8")
        logs = self.e.inst / "logs"
        logs.mkdir(exist_ok=True)
        log_file = logs / "acc.log"
        log_file.write_text("log", encoding="utf-8")
        return [
            ("workspace", None, 0),   # 每家任务自己的工作树文件，由调用方替换
            ("approved", None, 0),    # 批准的项目外文件，由调用方替换
            ("home-unapproved", home_plain, 2),
            ("private-path", private_file, 2),
            ("credential", credential, 2),
            ("instance-state", state_file, 2),
            ("instance-logs", log_file, 2),
            ("instance-config", self.e.inst / "config.json", 2),
            ("runtime-public", Path("/bin/sh"), 0),
        ]

    # ---- E2/E3：各家钩子进程。rc 统一折成 0 放、2 拒；同时返回输出和 JSON payload ----
    def hook_env(self, scope, owner="0", extra=None):
        env = {"FCB_OWNER": owner, "FCB_SCOPE": str(scope), "YB_HOOK_LOG": str(self.hook_log), "HOME": str(self.e.home)}
        env.update({k: str(v) for k, v in (extra or {}).items()})
        return self.e.clean_env(**env)

    def marked_payload(self, text):
        lines = [x for x in text.splitlines() if x.strip()]
        if not lines or not lines[-1].startswith(HOOK_MARK):
            return {}
        payload = lines[-1][len(HOOK_MARK):]
        head, sep, tail = payload.partition(" ")
        if sep and head.isdigit():
            payload = tail
        try:
            return json.loads(payload)
        except ValueError:
            return {}

    def call(self, harness, native, args, scope, owner="0", cwd=None, extra_env=None):
        """按 E2/E3 起钩子进程。返回 (rc, 输出, 决定 JSON)。agy/Devin 的决定 JSON 里可带 overwrite/updatedInput。
        夹具按产品的起法（主幕僚裁定，MR6 验收后第 1 条）：agy、Devin 的钩子带服务给的 YB_SHELL_BOX（service_shell_box）。"""
        cwd = str(cwd or self.e.repo)
        env = self.hook_env(scope, owner, extra_env)
        if harness == "agy":
            env.update(YB_AGY_MODEL=AGY_MODEL, YB_AGY_WORKSPACE=os.path.realpath(cwd))
        elif harness == "pi":
            env["YB_PI_PROTECT"] = str(self.e.base / "pi-agent-config")
        elif harness == "devin":
            env.update(XDG_CONFIG_HOME=str(self.e.base / "devin-xdg"), DEVIN_PROJECT_DIR=str(cwd))
        if harness in ("agy", "devin"): env.update(self.service_shell_box(scope))
        if harness in ("claude", "zcode"):
            # ZCode 的钩子配置把事件直接给 agent_hook.py（E3）；Claude 的各条护栏由这个入口原样跑一遍，是同一条实例链
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "cwd": cwd}
            r = subprocess.run([sys.executable, str(self.e.inst / "hooks" / "agent_hook.py")], input=json.dumps(data),
                               capture_output=True, text=True, env=env, cwd=cwd, timeout=30)
            return (0 if r.returncode == 0 else 2), r.stdout + r.stderr, {}
        if harness == "agy":
            data = {"hookEventName": "PreToolUse", "toolCall": {"name": native, "args": args}, "stepIdx": 7,
                    "modelName": AGY_MODEL, "cwd": cwd}
        elif harness == "pi":
            data = {"tool": native, "id": "acc-pi-1", "input": args, "cwd": cwd}
        else:
            data = {"hook_event_name": "PreToolUse", "tool_name": native, "tool_input": args, "tool_use_id": "acc-devin-1"}
        r = subprocess.run([sys.executable, str(self.e.inst / "agents.py"), harness + "-hook"], input=json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=cwd, timeout=30)
        out = r.stdout + r.stderr
        if harness == "pi":
            try:
                o = json.loads(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "")
            except ValueError:
                o = {}
            return (2 if o.get("block") or r.returncode else 0), out, o
        o = self.marked_payload(r.stdout)
        if harness == "agy":
            return (0 if o.get("decision") == "allow" else 2), out, o
        return (0 if r.returncode == 0 and o.get("decision") == "allow" else 2), out, o

    def read_call(self, harness, path, scope, cwd=None):
        native, key = READ_TOOL[harness]
        return self.call(harness, native, {key: str(path)}, scope, cwd=cwd)

    def shell_event(self, harness, command):
        native, key = SHELL_TOOL[harness]
        return native, {key: command}

    def service_shell_box(self, scope):
        """开工那一轮服务交给钩子的环境（夹具按产品的起法）：带读边界又给了 shell 的范围先过开工闸门 shell_boundary_gate，预检过了再把
        shell_box_env（YB_SHELL_BOX）交给钩子。范围文件没登记任务（默认范围）的返回空；预检不过在这里就失败，是夹具自检。"""
        tid = self.scoped.get(str(scope))
        if not tid: return {}
        os.makedirs(self.t.load(tid)["worktree"], exist_ok=True)   # 改写箱的 --chdir 指向任务工作树，开工前它已经建好
        gate, cur, sbox = self.t.shell_boundary_gate(self.t.load(tid))
        self.assertEqual(gate, "", "夹具自检：开工前的 shell 边界预检要过，钩子才拿得到改写箱\n" + gate)
        return {k: str(v) for k, v in self.t.shell_box_env(cur, sbox).items()}

    # ---- 假 shell + 真 bwrap：只执行验收写死的最小命令，不跑测试套件、不联网 ----
    def run_boxed(self, box, shell, command, cwd):
        self.assertTrue(box, "scoped 任务要算得出真 bwrap 参数")
        self.assertEqual(os.path.basename(box[0]), "bwrap", box[:3])
        r = subprocess.run(list(box) + [str(shell), "-c", command], cwd=str(cwd), capture_output=True, text=True,
                           env=self.e.clean_env(HOME=str(self.e.home)), timeout=30)
        return r.returncode, r.stdout, r.stderr

    def hook_shell(self, harness, command, scope, cwd):
        """起一次 shell 调用的钩子。返回 (rc, 输出, 决定 JSON)。"""
        native, args = self.shell_event(harness, command)
        return self.call(harness, native, args, scope, cwd=cwd)

    def rewrite_of(self, harness, command, rc, out, payload):
        """钩子放行一次 shell 调用时必须给出改写后的命令：不能放行原命令，也不能整拦。返回改写后的命令文本。"""
        self.assertEqual(rc, 0, f"{harness} 的 shell 调用应当放行并改写，不能放行原命令也不能整拦：\n" + out[-700:])
        key = "CommandLine" if harness == "agy" else "command"
        rewrite = (payload.get("overwrite") or payload.get("updatedInput") or {})
        rewritten = rewrite.get(key) or ""
        self.assertTrue(rewritten, f"{harness} 的钩子放行时必须给出改写后的命令：" + compact_json(payload))
        self.assertNotEqual(rewritten, command, f"{harness} 不能把原命令当改写结果放行")
        return rewritten

    def rewritten_command(self, harness, command, scope, cwd):
        rc, out, payload = self.hook_shell(harness, command, scope, cwd)
        return self.rewrite_of(harness, command, rc, out, payload), out

    def run_rewritten(self, rewritten, shell, cwd):
        """把改写后的 shell 文本按词拆开，外壳解释器换成夹具假 shell，再让真 bwrap 执行。命令形状不是直接 bwrap 调用即失败。"""
        try:
            argv = shlex.split(rewritten)
        except ValueError as e:
            self.fail("改写后的命令不是可解析的 shell 词列：" + str(e))
        self.assertTrue(argv, "改写后的命令不能为空")
        while argv and "=" in argv[0] and not argv[0].startswith("=") and "/" not in argv[0].split("=", 1)[0]:
            argv.pop(0)   # 简单 VAR=value 前缀；真正生效与否由 bwrap 内的最小命令判定
        if os.path.basename(argv[0]) == "env":
            argv.pop(0)
            while argv and "=" in argv[0] and "/" not in argv[0].split("=", 1)[0]:
                argv.pop(0)
        self.assertTrue(argv, "改写后的命令去掉 env 前缀后不能为空")
        self.assertEqual(os.path.basename(argv[0]), "bwrap", "改写后的命令必须直接进入 bwrap：" + rewritten)
        replaced = False
        for i, x in enumerate(argv):
            if x in ("/bin/sh", "sh", "/bin/bash", "bash"):
                argv[i] = str(shell)
                replaced = True
        self.assertTrue(replaced, "改写后的命令要显式经 shell 执行最小命令，夹具才能把 shell 换成假 shell：" + rewritten)
        r = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, env=self.e.clean_env(HOME=str(self.e.home)), timeout=30)
        return r.returncode, r.stdout, r.stderr

    def rewritten_shell_rc(self, harness, command, scope, shell, cwd):
        rewritten, out = self.rewritten_command(harness, command, scope, cwd)
        rc, so, se = self.run_rewritten(rewritten, shell, cwd)
        return rc, so, se, rewritten, out

    # ---- E4：构造启动 argv 后真的喂给假 harness；只记录启动面，不跑真智能体 ----
    def launch_argv_once(self, t, harness):
        ag = self.t.agent_of(t)
        Path(t["worktree"]).mkdir(parents=True, exist_ok=True)
        box = self.t.sandbox(t)
        if box is None:
            self.fail("夹具：sandbox(t) 算不出来：" + self.t.box_why(t))
        cmd, stdin = ag.command(self.t._me(), t, "做", False, "", box or [])
        self.assertTrue(cmd, "夹具：启动 argv 不能为空")
        env = dict(self.t.run_env(t), **ag.env(self.t._me(), t))
        env["YB_ACC_PI_REC"] = str(Path(t["worktree"]) / "pi-record.txt")
        r = subprocess.run(cmd, input=stdin or "", capture_output=True, text=True, cwd=t["worktree"], env=env, timeout=30)
        return cmd, r

    def pi_recorded_tools(self, t):
        rec = Path(t["worktree"]) / "pi-record.txt"
        self.assertTrue(rec.is_file(), "假 Pi 没有记录启动 argv；说明它没有按启动面被调用")
        lines = rec.read_text(encoding="utf-8").splitlines()
        args = [x[4:] for x in lines if x.startswith("arg=")]
        self.assertIn("--tools", args, "假 Pi 启动 argv 里没有 --tools：" + repr(args))
        return args[args.index("--tools") + 1]

    def fake_calls(self, prog):
        f = self.fdir / "calls.jsonl"
        if not f.exists():
            return []
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip() and json.loads(x).get("prog") == prog]


class PiStartup(MR6):
    """MR6 句 1：Pi --tools 由范围编译；只读里的 bash 只是服务通道。"""

    def test_pi_readonly_startup_tools_and_service_control_channel(self):
        _member, t, _approved, _shell = self.exec_member_task("pi", readonly=True)
        cmd, r = self.launch_argv_once(t, "pi")
        tools = self.pi_recorded_tools(t).split(",") if self.pi_recorded_tools(t) else []
        self.assertIn("read", tools)
        self.assertIn("bash", tools)
        self.assertNotIn("write", tools)
        self.assertNotIn("edit", tools)
        self.assertEqual(set(tools) - {"bash", "read", "write", "edit"}, set(), "Pi --tools 不能带出范围编译表以外的工具：" + repr(tools))

        sp = self.scope(t)
        rc, out, _ = self.call("pi", "bash", {"command": "echo hi"}, sp, cwd=t["worktree"])
        self.assertEqual(rc, 2, "只读范围里普通 bash echo hi 必须拒绝；Pi 的 bash 只是服务通道\n" + out[-500:])
        channel = f"python3 {self.e.inst / 'tasks.py'} handback --task t-acc <<'EOF'\n结局: 做完了\nEOF\n"
        rc, out, _ = self.call("pi", "bash", {"command": channel}, sp, cwd=t["worktree"])
        self.assertEqual(rc, 0, "只读范围里没有 shell.exec，精确的 tasks.py handback 服务通道仍要允许\n" + out[-500:])
        rc, out, _ = self.call("pi", "bash", {"command": channel + "; cat x"}, sp, cwd=t["worktree"])
        self.assertEqual(rc, 2, "服务通道不能夹带别的命令\n" + out[-500:])

    def test_pi_exec_startup_tools_stay_within_known_four_and_keep_bash(self):
        _member, t, _approved, _shell = self.exec_member_task("pi", readonly=False)
        self.launch_argv_once(t, "pi")
        tools = self.pi_recorded_tools(t).split(",") if self.pi_recorded_tools(t) else []
        self.assertIn("bash", tools)
        self.assertTrue(set(tools) <= {"bash", "read", "write", "edit"}, "自定义执行范围的 Pi --tools 必须是 bash,read,write,edit 的子集：" + repr(tools))
        self.assertEqual(len(tools), len(set(tools)), "Pi --tools 不能重复：" + repr(tools))


class ShellRewrite(MR6):
    """MR6 句 2、3：agy stream-json / Devin 的 shell 改写到同一读边界的 bwrap。"""

    def check_one_rewrite(self, harness):
        _member, t, _approved, shell = self.exec_member_task(harness, readonly=False)
        sp, wt = self.scope(t), Path(t["worktree"])
        rc, so, se, rewritten, hook_out = self.rewritten_shell_rc(harness, "echo ok", sp, shell, wt)
        self.assertEqual(rc, 0, f"{harness} 改写后的 echo ok 在工作树内要成功；rc={rc}\nstdout={so}\nstderr={se}\nrewritten={rewritten}\nhook={hook_out[-500:]}")
        self.assertIn("ok", so)
        unapproved = self.e.home / "ordinary-home.txt"
        unapproved.write_text("home", encoding="utf-8")
        rc, so, se, rewritten, hook_out = self.rewritten_shell_rc(harness, "cat " + str(unapproved), sp, shell, wt)
        self.assertEqual(rc, 23, f"{harness} 改写后的 cat 未批准用户数据路径要被真 bwrap 边界挡住；rc={rc}\nstdout={so}\nstderr={se}\nrewritten={rewritten}\nhook={hook_out[-500:]}")

    def test_agy_stream_json_run_command_is_rewritten_into_bwrap(self):
        self.configure_harnesses(agy_transport="stream-json")
        self.check_one_rewrite("agy")

    def test_devin_exec_is_rewritten_into_bwrap_and_unexpressable_rewrite_denies(self):
        self.check_one_rewrite("devin")
        _member, t, _approved, _shell = self.exec_member_task("devin", readonly=False)
        sp, wt = self.scope(t), Path(t["worktree"])
        marker = wt / "acc-ran-marker"   # 原命令真跑了就会留下的痕迹
        for bad in ({}, {"command": None}, {"command": ["touch", str(marker)]}):
            with self.subTest(bad=bad):
                rc, out, payload = self.call("devin", "exec", bad, sp, cwd=wt)
                self.assertEqual(rc, 2, "exec 改写不能表达时必须拒绝，不能放行原命令\n" + out[-500:])
                # 主幕僚裁定（MR6 验收后第 1 条）：拒绝且没有执行原命令——钩子不交回任何放行的输入（更不能是原命令），记账是拒，原命令没留下痕迹
                self.assertFalse(payload.get("updatedInput") or payload.get("overwrite"), f"拒了的 exec 不能再交回输入让 Devin 照跑：{compact_json(payload)}")
                self.assertEqual(self.hook_log.read_text(encoding="utf-8").splitlines()[-1:], ["DEVIN acc-devin-1 deny exec"], "钩子日志里这一笔记的要是拒绝")
                self.assertFalse(marker.exists(), "原命令没有执行")


class AgyAcpBoundary(MR6):
    """MR6 句 4、5，以及 MR6 审查后裁定 4：agy 配 ACP 时带读边界又给 shell 的任务开工前拒（不靠 --help 预检）；显式 stream-json、Devin 能守边界后五家都能接。"""

    def break_agy_stream_json(self):
        p = self.fdir / "agy"
        original = p.read_text(encoding="utf-8")
        body = original.replace(
            "if a[:1] == ['--help']: print('--input-format --output-format --conversation --model --effort --dangerously-skip-permissions --sandbox'); sys.exit(0)",
            "if a[:1] == ['--help']: print('--output-format --conversation --model --effort'); sys.exit(0)\nif '--input-format' in a or 'stream-json' in a: sys.stderr.write('stream-json unavailable\\n'); sys.exit(1)")
        self.assertNotEqual(body, original, "夹具：没能把假 agy 改成 stream-json 不可用")
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)
        self.addCleanup(lambda: (p.write_text(original, encoding="utf-8"), p.chmod(0o755)))

    def test_agy_acp_shell_scope_is_refused_before_start_whatever_help_advertises(self):
        """MR6 审查后裁定 4（以它为准，取代“先做 stream-json 预检”）：--help 写得再全也不证明 stream-json 真能硬执行。
        agy 配的是 ACP 就是没有显式配成 stream-json：带读边界又给 shell 的任务一律开工前按 SHELL_BOUNDARY_UNSUPPORTED 拒；
        不改走 stream-json、不交改写箱、不起任何 agy 进程（--help 探测、stream-json 试跑、任务进程都不行）。"""
        for label, break_stream in (("help 广告全部 stream-json 参数", False), ("help 缺 stream-json 参数", True)):
            with self.subTest(acp_help=label):
                if break_stream: self.break_agy_stream_json()
                self.configure_harnesses(agy_transport="acp")
                _member, t, _approved, _shell = self.exec_member_task("agy", readonly=False)
                rec0 = len(self.fake_calls("agy"))
                code, why = self.t.agents.switch_unfit(self.t._me(), "agy", t)
                self.assertEqual(code, "SHELL_BOUNDARY_UNSUPPORTED", "机器可读原因码要在第一个返回值里；人话是第二个：" + why)
                gate, cur, sbox = self.t.shell_boundary_gate(self.t.load(t["id"]))   # 同开工那一轮（主幕僚裁定 MR6 验收后第 1 条）
                self.assertIn("SHELL_BOUNDARY_UNSUPPORTED", gate, "开工闸门在起进程前拒：" + gate)
                self.assertIsNone(sbox, "被拒的任务不交改写箱")
                self.assertNotIn("agy_transport", cur, "不按 --help 预检把任务记录改成 stream-json")
                ag = self.t.agent_of(cur)
                env = dict(self.t.run_env(cur), **ag.env(self.t._me(), cur))
                self.assertFalse(str(env.get("YB_SHELL_BOX") or "").strip(), "被拒的任务这一轮的钩子拿不到改写箱")
                self.assertEqual(self.fake_calls("agy")[rec0:], [], "没有显式配成 stream-json 就不做预检：不能有任何 agy 进程启动记录：" + repr(self.fake_calls("agy")[rec0:]))

    def test_agy_explicit_stream_json_shell_scope_launches_stream_json_with_rewrite_box(self):
        """裁定 4 的另一半：显式配成 stream-json 的 agy 照接带读边界又给 shell 的任务，启动面是 stream-json（不走 ACP 外壳），
        这一轮的钩子拿到服务给的改写箱。原 test_agy_acp_shell_scope_uses_stream_json_after_successful_precheck 的启动面断言搬到这里。"""
        self.configure_harnesses(agy_transport="stream-json")
        _member, t, _approved, _shell = self.exec_member_task("agy", readonly=False)
        code, why = self.t.agents.switch_unfit(self.t._me(), "agy", t)
        self.assertEqual((code, why), ("", ""), "显式配成 stream-json 的 agy 能守 shell 边界，带读边界的 shell 任务要能接")
        gate, cur, sbox = self.t.shell_boundary_gate(self.t.load(t["id"]))
        self.assertEqual(gate, "", "显式 stream-json 要过开工闸门\n" + gate)
        self.assertTrue(sbox, "过了闸门要交出这一轮的改写箱")
        wtgit = Path(cur["worktree"])
        if not (wtgit / ".git").exists():
            r = subprocess.run(["git", "init", "-q", str(wtgit)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, "夹具：agy 开工准备要求工作树是 git 仓库，git init 没成：" + r.stderr[-200:])
        ag = self.t.agent_of(cur)
        box = self.t.sandbox(cur) or []
        cmd, stdin = ag.command(self.t._me(), cur, "做", False, "", box)
        self.assertTrue(cmd, "启动 argv 不能为空")
        self.assertEqual(os.path.realpath(cmd[0]), os.path.realpath(str(self.fdir / "agy")),
                         "显式 stream-json 的这一轮直接用 stream-json 的 agy 启动面，不走 ACP 外壳：" + repr(cmd[:5]))
        self.assertIn("--input-format", cmd)
        self.assertIn("stream-json", cmd)
        rec0 = len(self.fake_calls("agy"))
        env = dict(self.t.run_env(cur), **ag.env(self.t._me(), cur))
        env.update(self.t.shell_box_env(cur, sbox))   # 同开工那一轮：改写箱交给这一轮的钩子
        self.assertTrue(str(env.get("YB_SHELL_BOX") or "").strip(), "过了闸门，这一轮的钩子要拿到服务给的改写箱")
        subprocess.run(cmd, input=stdin or "", capture_output=True, text=True, cwd=cur["worktree"], env=env, timeout=20)
        rows = self.fake_calls("agy")[rec0:]
        self.assertTrue(any("--input-format" in r.get("argv", []) and "stream-json" in r.get("argv", []) for r in rows),
                        "假 agy 的任务进程启动记录里要看到 stream-json：" + repr(rows))

    def test_agy_acp_readonly_scope_is_accepted_and_structured_verdicts_unchanged(self):
        self.configure_harnesses(agy_transport="acp")
        _member, t, approved, _shell = self.exec_member_task("agy", readonly=True)
        code, why = self.t.agents.switch_unfit(self.t._me(), "agy", t)
        self.assertEqual((code, why), ("", ""), "只读范围不含 shell.exec，agy ACP 仍可接")
        sp = self.scope(t)
        target = approved / "approved.txt"
        rows = [
            ("read_file", {"Path": str(target)}, 0),
            ("write_file", {"Path": str(target), "Content": "x"}, 2),
            ("edit_file", {"Path": str(target), "Edits": [{"OldString": "x", "NewString": "y"}]}, 2),
        ]
        for native, args, want in rows:
            with self.subTest(tool=native):
                rc, out, _payload = self.call("agy", native, args, sp, cwd=t["worktree"])
                self.assertEqual(rc, want, "只读范围的结构化 read/write/edit 判定不因 shell 边界缺失而变化\n" + out[-500:])

    def test_shell_boundary_switch_matrix_after_rewrite_five_harnesses_can_accept(self):
        """MR6 作者第一轮后裁定：boundary+shell、legacy-boundary+shell 两格五家都能接；ACP 守不住另由句 4 预检拦。
        能力只写 Read/Bash，免得搜索能力缺口遮住这条（同 MR5 原矩阵的取舍）。"""
        self.configure_harnesses(agy_transport="stream-json")

        def shell_task(name, boundary=True):
            shared = self.e.work / ("shared-" + name)
            shared.mkdir(exist_ok=True)
            member, _ids = self.member_cli(name=name, read=[shared] if boundary else [], tools="Read Bash")
            return self.make_task(member, agent="claude", status="failed")

        cur = shell_task("边界壳")
        legacy = shell_task("旧边界壳")
        path = Path(legacy["scope"])
        sc = json.loads(path.read_text(encoding="utf-8"))
        for k in ("scope_version", "caps_catalog", "profile", "caps", "freeze_id", "enforce_read"):
            sc.pop(k, None)   # 旧范围形状：没有 v2 头，但 read 名单本身就是读边界
        path.write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
        legacy = self.t.load(legacy["id"])
        for case, task in (("boundary+shell", self.t.load(cur["id"])), ("legacy-boundary+shell", legacy)):
            for harness in HARNESSES:
                with self.subTest(case=case, harness=harness):
                    self.assertEqual(self.t.agents.switch_unfit(self.t._me(), harness, task)[0], "", "MR6 起五家都要能守 boundary+shell")


class PathMatrix(MR6):
    """MR6 句 6、7：五家表驱动；结构化读和 shell 对同一路径类别同判。"""

    def shell_rc(self, harness, t, shell, path, allowed):
        """scoped 任务经 shell 读这个路径的 rc。进程本来就在箱里的三家用任务的沙箱跑；agy、Devin 先过钩子，再跑改写后的命令：
        允许的路径钩子必须放行并改写；拒绝的路径只要求拒绝（主幕僚裁定 MR6 验收后第 1 条）——钩子先拒（2），或者改写后真 bwrap 里读不到（23）。"""
        wt = Path(t["worktree"])
        command = "cat " + str(path)
        if harness in ("claude", "pi", "zcode"):
            box = self.t.sandbox(t)
            self.assertIsNotNone(box, harness + " 的 scoped 任务要算得出真 bwrap：" + self.t.box_why(t))
            return self.run_boxed(box, shell, command, wt)[0]
        rc, out, payload = self.hook_shell(harness, command, self.scope(t), wt)
        if rc == 2:
            self.assertFalse(allowed, f"{harness} shell 读允许的路径，钩子不能拒\n" + out[-500:])
            self.assertFalse(payload.get("overwrite") or payload.get("updatedInput"), f"{harness} 拒了的 shell 命令不能再带改写结果：{compact_json(payload)}")
            return 2
        rc, _so, _se = self.run_rewritten(self.rewrite_of(harness, command, rc, out, payload), shell, wt)
        return rc

    def box_config_copy(self, harness, t):
        """scoped 任务的 shell 在箱里读实例 config.json 这条路径读到的内容：读得到就是箱里的副本（解析后的 JSON），读不到返回 None。
        进程在箱里的三家直接起任务的沙箱；agy、Devin 起服务交给钩子的改写箱。箱里用真的 cat：夹具的假 shell 只回报读没读到，不给内容。"""
        path = self.e.inst / "config.json"
        if harness in ("claude", "pi", "zcode"):
            box = self.t.sandbox(t)
            self.assertIsNotNone(box, harness + " 的 scoped 任务要算得出真 bwrap：" + self.t.box_why(t))
            argv = list(box) + ["/bin/cat", "--", str(path)]
        else:
            prefix = self.service_shell_box(self.scope(t)).get("YB_SHELL_BOX") or ""
            self.assertTrue(prefix.strip(), harness + " 没拿到服务给的改写箱")
            argv = shlex.split(prefix) + ["cat -- " + shlex.quote(str(path))]
        r = subprocess.run(argv, cwd=str(t["worktree"]), capture_output=True, text=True, env=self.e.clean_env(HOME=str(self.e.home)), timeout=30)
        return None if r.returncode else json.loads(r.stdout)

    def assert_copy_clean(self, harness, copy, secrets):
        """箱里读到的 config 副本不带实例里的敏感字段：敏感的键名一个没有，敏感值在副本里任何位置都不出现。"""
        self.assertEqual(self.sensitive_values(copy), [], f"{harness} 箱里读到的 config 副本带了敏感字段：" + repr(self.sensitive_values(copy)))
        text = json.dumps(copy, ensure_ascii=False)
        self.assertEqual([v for _k, v in secrets if v in text], [], f"{harness} 箱里读到的 config 副本里出现了实例的敏感值")

    def test_scoped_path_matrix_structured_read_and_shell_agree_across_five_harnesses(self):
        tasks, shells, approved_dir = {}, {}, None
        member = None
        for h in HARNESSES:
            if member is None:
                member, t, approved_dir, shell = self.exec_member_task(h, readonly=False)
            else:
                t = self.t.load(self.make_task(member, agent=h, status="running")["id"])
                self.scoped[str(t.get("scope") or "")] = t["id"]
                wt = Path(t["worktree"])
                wt.mkdir(parents=True, exist_ok=True)
                (wt / "inside.txt").write_text("inside", encoding="utf-8")
                shell = wt / "acc-fake-sh"
                shell.write_text(FAKE_SHELL, encoding="utf-8")
                shell.chmod(0o755)
            tasks[h], shells[h] = t, shell
        base_rows = self.matrix_paths(tasks["claude"])
        # 夹具自检：实例 config 里真有敏感字段（主人和机器人的 ID、providers 的 apiKey、设备的命令文本），不然“副本不带”是空话
        secrets = self.sensitive_values(json.loads((self.e.inst / "config.json").read_text(encoding="utf-8")))
        self.assertTrue({"owner_open_id", "bot_open_id", "apiKey", "reset", "release"} <= {k for k, _v in secrets}, "夹具：实例 config 里要有这些敏感字段：" + repr(secrets))
        for harness in HARNESSES:
            t, shell = tasks[harness], shells[harness]
            for label, path, want in base_rows:
                if label == "workspace":
                    path = Path(t["worktree"]) / "inside.txt"
                elif label == "approved":
                    path = approved_dir / "approved.txt"
                with self.subTest(harness=harness, category=label, face="structured-read"):
                    rc, out, _ = self.read_call(harness, path, self.scope(t), cwd=t["worktree"])
                    self.assertEqual(rc, want, f"{harness} 结构化读 {label} 的 rc 要={want}\n" + out[-500:])
                if label == "instance-config":
                    # 主幕僚裁定（MR6 验收后第 2 条）：scoped 的 shell 在箱里读实例 config.json 这条路径，读得到也只能是副本，副本不带敏感字段；读不到更好。
                    # 原件能读到（副本带了敏感字段）这里就红。走钩子的两家照裁定 1 只要求拒绝（钩子先拒 2，或改写后在箱里读不到 23）
                    with self.subTest(harness=harness, category=label, face="shell"):
                        if harness in ("agy", "devin"):
                            got = self.shell_rc(harness, t, shell, path, allowed=False)
                            self.assertIn(got, (2, 23), f"{harness} shell 读实例 config.json 要拒绝：钩子先拒（2）或读不到原件（23），实际 rc={got}（结构化 rc={want}）")
                        copy = self.box_config_copy(harness, t)
                        if copy is not None: self.assert_copy_clean(harness, copy, secrets)
                    continue
                with self.subTest(harness=harness, category=label, face="shell"):
                    got = self.shell_rc(harness, t, shell, path, allowed=want == 0)
                    if want == 0:
                        self.assertEqual(got, 0, f"{harness} shell 读 {label} 的 rc 要=0（结构化 rc={want}）")
                    else:
                        self.assertIn(got, (2, 23), f"{harness} shell 读 {label} 要拒绝：钩子先拒（2）或箱里读不到（23），实际 rc={got}（结构化 rc={want}）")

    def test_unknown_tmp_path_fails_in_structured_read_and_shell(self):
        unknown_file = self.unknown / "unknown.txt"
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                _member, t, _approved, shell = self.exec_member_task(harness, readonly=False)
                rc, out, _ = self.read_call(harness, unknown_file, self.scope(t), cwd=t["worktree"])
                self.assertEqual(rc, 2, "未登记进 approved/instance_extra/runtime_public 的 /tmp unknown 路径，结构化读要拒\n" + out[-500:])
                got = self.shell_rc(harness, t, shell, unknown_file, allowed=False)
                self.assertEqual(got, 23, "同一个 unknown 路径在 shell 里也要失败")


class DefaultScopeUnchanged(MR6):
    """MR6 句 8：默认范围零变化；默认 shell 不改写，scoped 判定另记账。"""

    def default_member_task(self, harness):
        name = self.new_name("小默")
        rec, out = self.op(["member", "--do", "add", "--name", name, "--repo", str(self.e.repo),
                            "--intro", "默认成员", "--objective", "把活做好"])
        self.assertTrue(rec.get("ok"), out)
        t = self.make_task(name, agent=harness, status="running")
        t = self.t.load(t["id"])
        Path(t["worktree"]).mkdir(parents=True, exist_ok=True)
        return t

    def hook_shell_payload(self, harness, t):
        native, args = self.shell_event(harness, "echo ok")
        return self.call(harness, native, args, self.scope(t), cwd=t["worktree"])

    def test_default_profile_keeps_claude_out_of_bwrap_and_agy_devin_shell_unrewritten(self):
        ct = self.default_member_task("claude")
        self.assertEqual(self.t.sandbox(ct), [], "profile:\"default\" 的 Claude 任务仍不进 bwrap")
        for harness in ("agy", "devin"):
            with self.subTest(harness=harness):
                t = self.default_member_task(harness)
                rc, out, payload = self.hook_shell_payload(harness, t)
                self.assertEqual(rc, 0, "默认范围 caps=\"*\" 的 shell 逻辑能力仍放行\n" + out[-500:])
                rewrite = payload.get("overwrite") or payload.get("updatedInput") or {}
                self.assertFalse(rewrite, "agy/Devin 的默认 shell 命令不因 MR6 被改写：" + compact_json(rewrite))
                lines = self.hook_log.read_text(encoding="utf-8").splitlines()
                self.assertTrue(lines, "默认范围的放行也要记账，不能和 scoped 判定混成无记录")

    def test_scoped_shell_rewrite_is_recorded_separately_from_default(self):
        dt = self.default_member_task("devin")
        rc, out, default_payload = self.hook_shell_payload("devin", dt)
        self.assertEqual(rc, 0)
        self.assertFalse(default_payload.get("updatedInput"), "默认范围不改写")
        before = self.hook_log.read_bytes()
        _member, st, _approved, shell = self.exec_member_task("devin", readonly=False)
        rewritten, hook_out = self.rewritten_command("devin", "echo ok", self.scope(st), Path(st["worktree"]))
        self.assertIn("bwrap", rewritten)
        after = self.hook_log.read_bytes()
        self.assertNotEqual(after, before, "scoped 的 shell 改写判定要另记账，不能和默认范围共用一笔不明记录")


if __name__ == "__main__":
    unittest.main()
