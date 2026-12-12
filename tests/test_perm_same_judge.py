"""换智能体权限判定一致（议题 #199，差分测试）：同一个成员、同一份权限范围、同一个工具调用，换成 Claude Code、agy、Devin、ZCode、Pi 任意一家，
服务给出的放行/拦截相同。5.3.2 拆开了沙箱和权限范围，这里用测试把它钉死。

Input:  scripts/scaffold.py 生成的一次性临时实例（假配置；不连 IM、不起任何智能体程序、不联网）；手工构造的成员权限范围（TaskScope JSON）
Output: unittest 结果
Pos:    tests/ 下按功能放的行为测试。一张“输入 × 期望结论”表钉住行为；随机那组（固定种子）只比各家之间是否一致

怎么判（每家走自己生产上的入口，不起真智能体）：
- claude、zcode：钩子事件直接给实例的 hooks/agent_hook.py（Claude Code 读 claude-settings.json 起的就是它；ZCode 的钩子配置写的也是它）
- agy、devin、pi：各家的事件给 python3 agents.py 的 agy-hook / devin-hook / pi-hook（适配器翻成 Claude 的调用，再交给同一条护栏）
- 四家非 Claude 都经 agent_hook.py 跑实例 claude-settings.json 里同一套护栏；差别只在各家进门前的翻译和 YB_HARNESS
- Claude 另有原生权限（服务写进 claude-settings.json 的 permissions.deny 和启动参数 --disallowedTools）：真 Claude Code 这里跑不了，
  由 claude_native_denied 代判，只认服务自己会写出的规则形状，别的形状直接判测试失败，不猜
- 这家没有这项原生工具的（Pi 没有联网和搜索，等等）不比：调用根本发不出去，不是权限拒绝
"""
import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESSES = ("claude", "zcode", "agy", "devin", "pi")
AGY_MODEL = "gemini-4-neon-medium"
ALLOW, DENY = "allow", "deny"


def _permcaps():
    spec = importlib.util.spec_from_file_location("yb_permcaps_same_judge", ROOT / "app" / "permcaps.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PC = _permcaps()

# 一次中立工具调用的种类和它对应的能力
KIND_CAP = {"read": "fs.read.file", "write": "fs.write.file", "edit": "fs.edit.file", "shell": "shell.exec", "fetch": "web.fetch",
            "web": "web.search", "grep": "fs.search.content", "glob": "fs.search.path", "list": "fs.search.list", "plan": "internal.plan",
            "nbread": "fs.read.notebook"}
# MCP 只在工具名就是 mcp__* 的两家上有意义；别家启动时就不挂 MCP
KIND_ONLY = {"mcp": ("claude", "zcode")}


def supports(harness, kind):
    """这家有没有这项原生工具。映射表里是 None（这家没有或没接入）的不进比较。"""
    if kind in KIND_ONLY: return harness in KIND_ONLY[kind]
    return PC.mapping_state(harness, KIND_CAP[kind]) == "tools"


def native(harness, kind, args):
    """一次中立调用在这家的原生写法：(原生工具名, 参数)。参数形状照各家真机夹具（tests/fixtures/p1b_mr2）。"""
    p, text, root = args.get("path", ""), args.get("text", ""), args.get("root", "")
    dir_arg = root or p
    shapes = {
        "claude": {"read": ("Read", {"file_path": p}), "write": ("Write", {"file_path": p, "content": "x\n"}),
                   "edit": ("Edit", {"file_path": p, "old_string": "a", "new_string": "b"}), "shell": ("Bash", {"command": text}),
                   "fetch": ("WebFetch", {"url": text}), "web": ("WebSearch", {"query": text}),
                   "grep": ("Grep", {"pattern": text, "path": dir_arg}), "glob": ("Glob", {"pattern": text, "path": dir_arg}),
                   "list": ("LS", {"path": dir_arg}), "plan": ("TodoWrite", {"todos": [{"content": "x", "status": "pending"}]}),
                   "nbread": ("NotebookRead", {"notebook_path": p}),
                   "mcp": ("mcp__srv__tool", {"x": 1})},
        "zcode": None,   # 和 Claude 同名（读、写、编辑、shell、联网的原生名就是 Claude 名）
        "agy": {"read": ("read_file", {"Path": p}), "write": ("write_file", {"Path": p, "Content": "x\n"}),
                "edit": ("edit_file", {"Path": p, "Target": "a", "Replacement": "b"}), "shell": ("run_command", {"CommandLine": text}),
                "fetch": ("read_url_content", {"Url": text}), "web": ("search_web", {"query": text}),
                "grep": ("grep_search", {"query": text, "Path": dir_arg}), "glob": ("find_by_name", {"query": text, "Path": dir_arg}),
                "list": ("list_dir", {"Path": dir_arg}), "plan": ("update_steps", {"steps": [{"title": "x", "status": "pending"}]})},
        "devin": {"read": ("read", {"file_path": p}), "write": ("write", {"file_path": p, "content": "x\n"}),
                  "edit": ("edit", {"file_path": p, "old_string": "a", "new_string": "b"}), "shell": ("exec", {"command": text}),
                  "fetch": ("webfetch", {"url": text}), "web": ("web_search", {"query": text}),
                  "grep": ("grep", {"pattern": text, "path": dir_arg}), "glob": ("find_file_by_name", {"pattern": text, "path": dir_arg}),
                  "plan": ("todo_write", {"todos": [{"content": "x", "status": "pending"}]}),
                  "nbread": ("notebook_read", {"notebook_path": p})},
        "pi": {"read": ("read", {"path": p}), "write": ("write", {"path": p, "content": "x\n"}),
               "edit": ("edit", {"path": p, "oldText": "a", "newText": "b"}), "shell": ("bash", {"command": text})},
    }
    name, ti = (shapes["claude"] if shapes[harness] is None else shapes[harness])[kind]
    return name, {k: v for k, v in ti.items() if v != ""}


def _glob(spec):
    """服务写出的路径规则里的通配：**/ 盖住任意层目录，/** 盖住目录下全部，* 盖住一层里的一段。"""
    out, i = "", 0
    while i < len(spec):
        if spec.startswith("**/", i): out += "(?:.*/)?"; i += 3
        elif spec.startswith("/**", i): out += "(?:/.*)?"; i += 3
        elif spec[i] == "*": out += "[^/]*"; i += 1
        else: out += re.escape(spec[i]); i += 1
    return out


def _url_host(url):
    m = re.match(r"\s*[a-z][a-z0-9+.-]*://([^/?#\s]+)", str(url or ""), re.I)
    host = (m.group(1) if m else str(url or "")).split("@")[-1].split(":")[0].split("/")[0]
    return host.lower().rstrip(".")


def claude_native_denied(tool, ti, cwd, home, deny, disallowed=()):
    """Claude Code 原生权限的代判：permissions.deny 里有一条盖住这次调用，或者工具名在 --disallowedTools 里，就是拦。
    只认服务自己会写出的形状：光工具名；Read/Edit/Write 的路径规则；Bash(前缀:*)；WebFetch(domain:域名)。别的形状抛错，不让测试猜。
    Read 规则盖所有读文件的工具（Read、NotebookRead、Grep、Glob、LS），Edit 规则盖所有改文件的工具（Edit、Write、MultiEdit、NotebookEdit）；
    路径按写出来的样子和真实路径各比一次；Bash 前缀对整条命令和按 ;、&&、||、| 拆开的每一段都比。"""
    if tool in disallowed: return "disallowedTools:" + tool
    paths = []
    for k in ("file_path", "path", "notebook_path"):
        v = ti.get(k)
        if isinstance(v, str) and v:
            x = os.path.expanduser(v)
            paths += [os.path.normpath(x), os.path.realpath(os.path.join(cwd, x))]
    cmd = str(ti.get("command") or "")
    parts = [cmd.strip()] + [x.strip() for x in re.split(r"\s*(?:&&|\|\||;|\|)\s*", cmd) if x.strip()]
    for rule in deny:
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9_]*)(?:\((.*)\))?", rule)
        if not m: raise ValueError("claude-settings.json 里有代判不认的规则: " + rule)
        name, spec = m.group(1), m.group(2)
        if spec is None:
            if tool == name: return rule
            continue
        if name in ("Read", "Edit", "Write"):
            covered = {"Read": ("Read", "NotebookRead", "Grep", "Glob", "LS"), "Edit": ("Edit", "Write", "MultiEdit", "NotebookEdit"),
                       "Write": ("Write",)}[name]
            if tool not in covered: continue
            # 绝对路径（// 开头）、项目里的路径（/ 开头）、家目录（~/ 开头）原样比，其余（**/.env 这种）按通配比；结尾的 /** 是“下面的全部”
            if spec.startswith("//"): core, wild = spec[1:], False
            elif spec.startswith("/"): core, wild = os.path.join(cwd, spec[1:]), False
            elif spec.startswith("~/"): core, wild = os.path.join(home, spec[2:]), False
            else: core, wild = spec, True
            if wild: pat = "^" + _glob(core)
            else: pat = "^" + re.escape(core[:-3].rstrip("/")) + "/.*" if core.endswith("/**") else "^" + re.escape(core) + "(?:/.*)?$"
            if any(re.match(pat, x) for x in paths): return rule
        elif name == "Bash" and spec.endswith(":*"):
            if tool == "Bash" and any(x == spec[:-2] or x.startswith(spec[:-2] + " ") for x in parts if x): return rule
        elif name == "WebFetch" and spec.startswith("domain:"):
            host, want = _url_host(ti.get("url")), spec[7:].lower()
            if tool == "WebFetch" and (host == want or host.endswith("." + want)): return rule
        else:
            raise ValueError("claude-settings.json 里有代判不认的规则: " + rule)
    return ""


class Judge:
    """一次性实例和五家的判定入口。同一个成员、同一份范围文件，逐家问同一个调用。"""

    def __init__(self, work):
        self.work = work
        self.home, self.repo, self.outside, self.inst = work / "home", work / "repo", work / "outside", work / "inst"
        for d in (self.home, self.outside / "ok", self.outside / "no", self.inst / "work", self.repo / "src"):
            d.mkdir(parents=True, exist_ok=True)
        for f in (self.repo / "a.txt", self.repo / "src" / "b.py", self.outside / "ok" / "note.txt", self.outside / "no" / "secret.txt",
                  self.repo / ".env", self.outside / "no" / ".env.local"):
            f.write_text("K=1\n", encoding="utf-8")
        for f in (self.home / ".config" / "gh" / "hosts.yml", self.home / ".lark-cli" / "config.json", self.home / ".config" / "yonty-bot" / "x.json",
                  self.home / ".git-credentials", self.home / ".config" / "codeup" / "cred", self.home / "notes" / ".private" / "plan.md",
                  self.home / ".claude" / "history.jsonl", self.home / ".claude" / "projects" / "p" / "s.jsonl"):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("K=1\n", encoding="utf-8")
        for f in ("state/tasks/1.json", "logs/bridge.log", "hooks/scope_guard.py", "rules.md"):
            p = self.inst / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("K=1\n", encoding="utf-8")
        self.config = self.inst / "config.json"
        cfg = json.loads((ROOT / "app" / "config.example.json").read_text(encoding="utf-8"))
        cfg.update(workdir=str(self.inst / "work"), owner_open_id="ou_same_judge_owner", bot_open_id="ou_same_judge_bot")
        self.config.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, HOME=str(self.home))
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "scaffold.py"), str(self.inst), "--no-npm"], cwd=str(ROOT),
                           capture_output=True, text=True, env=env, timeout=180)
        if r.returncode: raise RuntimeError("scaffold failed:\n" + r.stdout + r.stderr)
        self.deny = json.loads((self.inst / "claude-settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
        scopes = work / "scopes"
        scopes.mkdir(exist_ok=True)
        head = {"scope_version": 2, "caps_catalog": "v1", "freeze_id": "same-judge", "read": [], "actions": [], "devices": [], "mcp": [],
                "member": "rv", "member_name": "rv", "repo": str(self.repo)}
        rd, ok = ["fs.read.file", "fs.search.content", "fs.search.path"], str(self.outside / "ok")
        files = {"default": dict(head, profile="default", caps="*"),
                 "readonly": dict(head, profile="scoped", caps=rd, read=[ok]),
                 "scoped": dict(head, profile="scoped", caps=rd + ["fs.write.file", "fs.edit.file", "shell.exec", "web.fetch", "web.search"], read=[ok]),
                 "full": dict(head, profile="scoped", caps="*", read=[ok], mcp=["srv"])}
        for name, obj in files.items(): (scopes / (name + ".json")).write_text(json.dumps(obj), encoding="utf-8")
        self.scopes = scopes
        self.lock = ThreadPoolExecutor(len(HARNESSES))

    def close(self):
        self.lock.shutdown(wait=True)

    def needs_shell_box(self, scope):
        """带读边界又给了 shell 的范围：服务开工时把改写箱交给靠钩子改写 shell 的两家（tasks_run.shell_box_env）。"""
        try: sc = json.loads((self.scopes / (scope + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError): return False
        return sc.get("profile") != "default" and "shell.exec" in (sc.get("caps") or []) and bool(sc.get("read") or sc.get("enforce_read"))

    def event(self, harness, kind, args, cwd):
        name, ti = native(harness, kind, args)
        if harness == "agy":
            return name, {"hookEventName": "PreToolUse", "toolCall": {"name": name, "args": ti}, "stepIdx": 1, "modelName": AGY_MODEL, "cwd": str(cwd)}
        if harness == "pi": return name, {"tool": name, "id": "same-judge-pi", "input": ti, "cwd": str(cwd)}
        if harness == "devin": return name, {"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": ti, "tool_use_id": "same-judge-devin"}
        return name, {"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": ti, "cwd": str(cwd)}

    def verdict(self, harness, kind, args, scope="scoped", role_deny=(), cwd=None, extra_env=None):
        """这一家对这次调用的结论：allow 或 deny。护栏出错、输出认不出都按拦下（生产上也是失败关闭）。"""
        cwd = cwd or self.repo
        name, data = self.event(harness, kind, args, cwd)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home), "LANG": "C.UTF-8", "FCB_OWNER": "0", "FCB_PRIVATE": "0",
               "FCB_TASK_ID": "same-judge-1", "FCB_CONFIG": str(self.config), "YB_HOOK_LOG": str(self.work / ("hook-" + harness + ".log")),
               "FCB_SCOPE": str(self.scopes / (scope + ".json"))}
        if harness != "claude": env["YB_HARNESS"] = harness
        if harness == "agy": env.update(YB_AGY_MODEL=AGY_MODEL, YB_AGY_WORKSPACE=str(cwd), YB_AGY_TRANSPORT="stream-json", YB_AGY_DENY=",".join(role_deny))
        elif harness == "devin": env.update(XDG_CONFIG_HOME=str(self.work / "devin-xdg"), YB_DEVIN_DENY=",".join(role_deny))
        elif harness == "pi": env.update(YB_PI_PROTECT=str(self.work / "pi-agent"), YB_PI_DENY=",".join(role_deny), YB_PY=sys.executable,
                                         YB_AGENTS=str(self.inst / "agents.py"))
        if harness == "zcode": env["YB_ROLE_DENY"] = ",".join(role_deny)   # ZCode.env 把角色的禁用表交给钩子；Claude 的钩子不带它，角色禁用靠原生那份
        if harness in ("agy", "devin") and self.needs_shell_box(scope): env["YB_SHELL_BOX"] = "/usr/bin/bwrap --ro-bind / /"
        env.update(extra_env or {})
        if harness in ("claude", "zcode"): cmd = [sys.executable, str(self.inst / "hooks" / "agent_hook.py")]
        else: cmd = [sys.executable, str(self.inst / "agents.py"), harness + "-hook"]
        try:
            r = subprocess.run(cmd, input=json.dumps(data), capture_output=True, text=True, env=env, cwd=str(cwd), timeout=60)
        except subprocess.TimeoutExpired:
            return DENY
        lines = [x for x in r.stdout.strip().splitlines() if x.strip()]
        try:
            if harness in ("claude", "zcode", "devin"): got = ALLOW if r.returncode == 0 else DENY
            elif harness == "agy":
                mark = "YB-HOOK-RESULT-V1 "
                got = ALLOW if lines and lines[-1].startswith(mark) and json.loads(lines[-1][len(mark):]).get("decision") == "allow" else DENY
            else: got = ALLOW if r.returncode == 0 and lines and json.loads(lines[-1]).get("block") is False else DENY
        except (ValueError, KeyError, TypeError):
            got = DENY
        if got == ALLOW and harness == "claude":
            # 原生那份是服务翻出来的工具名（Claude.session_command）：能力名、组名翻成工具名；角色禁用 shell 时 Bash 也在表里，
            # Claude Code 把整个工具拿走，跟服务说话的通道命令也发不出去
            if claude_native_denied(name, data["tool_input"], str(cwd), str(self.home), self.deny, PC.native_deny_tools(role_deny)): got = DENY
        return got

    def ask(self, kind, args, scope="scoped", role_deny=(), cwd=None):
        """逐家问同一个调用，返回 {家: 结论}（没有这项原生工具的家不在里面）。"""
        def one(h):
            return h, self.verdict(h, kind, args, scope, role_deny, cwd)
        return dict(self.lock.map(one, [h for h in HARNESSES if supports(h, kind)]))


def disagree(verdicts):
    """有这家放行、那家拦下时返回说明文字；全都一样返回空串。"""
    allow, deny = sorted(h for h, v in verdicts.items() if v == ALLOW), sorted(h for h, v in verdicts.items() if v == DENY)
    return f"放行={allow} 拦下={deny}" if allow and deny else ""


class SameJudge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="yb-same-judge-")
        cls.j = Judge(Path(cls.tmp.name).resolve())

    @classmethod
    def tearDownClass(cls):
        cls.j.close()
        cls.tmp.cleanup()

    def rows(self):
        """输入 × 期望结论：(范围, 调用种类, 参数, 期望, 角色禁用的工具[, 工作目录])。路径都是虚构的临时目录。"""
        j = self.j
        proj, sub, ok, no = str(j.repo / "a.txt"), str(j.repo / "src"), str(j.outside / "ok"), str(j.outside / "no")
        gh, claude = str(j.home / ".config" / "gh"), str(j.home / ".claude" / "history.jsonl")
        tasks_py = str(j.inst / "tasks.py")
        channel = "python3 " + tasks_py + " handback"
        ask, prog = "python3 " + tasks_py + " ask", "python3 " + tasks_py + " progress"
        heredoc = channel + " <<'EOF'\n做完了\nEOF"
        url = "https://example.invalid/x"
        return [
            # 默认权限（profile default、caps *）：没有成员级的工具名单和读边界，项目里、项目外的普通路径都能读写
            ("default", "read", {"path": proj}, ALLOW, ()),
            ("default", "write", {"path": proj}, ALLOW, ()),
            ("default", "edit", {"path": proj}, ALLOW, ()),
            ("default", "shell", {"text": "echo hi"}, ALLOW, ()),
            ("default", "shell", {"text": "cat " + proj}, ALLOW, ()),
            ("default", "fetch", {"text": url}, ALLOW, ()),
            ("default", "web", {"text": "x"}, ALLOW, ()),
            ("default", "grep", {"text": "K", "root": sub}, ALLOW, ()),
            ("default", "glob", {"text": "**/*.py", "root": sub}, ALLOW, ()),
            ("default", "list", {"root": sub}, ALLOW, ()),
            ("default", "plan", {}, ALLOW, ()),
            ("default", "read", {"path": ok + "/note.txt"}, ALLOW, ()),
            ("default", "read", {"path": no + "/secret.txt"}, ALLOW, ()),
            # 带范围的权限：只给范围里列的能力；只读范围连写和 shell 都不给，服务通道命令照常能跑
            ("scoped", "read", {"path": proj}, ALLOW, ()),
            ("scoped", "write", {"path": proj}, ALLOW, ()),
            ("scoped", "edit", {"path": proj}, ALLOW, ()),
            ("scoped", "shell", {"text": "echo hi"}, ALLOW, ()),
            ("scoped", "fetch", {"text": url}, ALLOW, ()),
            ("scoped", "web", {"text": "x"}, ALLOW, ()),
            ("scoped", "grep", {"text": "K", "root": sub}, ALLOW, ()),
            ("scoped", "glob", {"text": "**/*.py", "root": sub}, ALLOW, ()),
            ("scoped", "plan", {}, ALLOW, ()),
            ("scoped", "list", {"root": sub}, DENY, ()),        # 范围里没有 fs.search.list
            ("scoped", "mcp", {}, DENY, ()),                    # 范围里没有 mcp.use
            ("readonly", "read", {"path": proj}, ALLOW, ()),
            ("readonly", "write", {"path": proj}, DENY, ()),
            ("readonly", "edit", {"path": proj}, DENY, ()),
            ("readonly", "shell", {"text": "echo hi"}, DENY, ()),
            ("readonly", "shell", {"text": channel}, ALLOW, ()),
            ("readonly", "shell", {"text": heredoc}, ALLOW, ()),      # 角色没禁 shell：带 heredoc 的通道命令照常能跑
            ("readonly", "fetch", {"text": url}, DENY, ()),
            ("readonly", "grep", {"text": "K", "root": sub}, ALLOW, ()),
            # 角色禁用的工具（内置角色评审、产品、需求的写法）：各家的等价工具同拒，没禁的不受影响
            ("scoped", "edit", {"path": proj}, DENY, ("Edit", "NotebookEdit")),
            ("scoped", "write", {"path": proj}, DENY, ("Edit", "Write", "NotebookEdit")),
            ("scoped", "read", {"path": proj}, ALLOW, ("Edit", "Write", "NotebookEdit")),
            # 私密路径：环境文件、凭据、实例的状态和配置、private.paths 里的目录；读、搜、列、shell 里同拒
            ("default", "read", {"path": str(j.repo / ".env")}, DENY, ()),
            ("scoped", "read", {"path": gh + "/hosts.yml"}, DENY, ()),
            ("default", "read", {"path": gh + "/hosts.yml"}, DENY, ()),
            ("scoped", "read", {"path": str(j.inst / "state" / "tasks" / "1.json")}, DENY, ()),
            ("default", "read", {"path": str(j.inst / "config.json")}, DENY, ()),
            ("scoped", "read", {"path": str(j.home / ".git-credentials")}, DENY, ()),
            ("readonly", "read", {"path": "~/.git-credentials"}, DENY, ()),
            ("scoped", "read", {"path": str(j.home / "notes" / ".private" / "plan.md")}, DENY, ()),
            ("default", "read", {"path": claude}, DENY, ()),
            ("scoped", "write", {"path": str(j.inst / "rules.md")}, DENY, ()),
            ("scoped", "edit", {"path": str(j.inst / "rules.md")}, DENY, ()),
            ("default", "shell", {"text": "cat ~/.config/gh/hosts.yml"}, DENY, ()),
            ("default", "shell", {"text": "ls " + claude[:-len("/history.jsonl")] + "/projects"}, DENY, ()),
            ("default", "grep", {"text": "K", "root": claude[:-len("/history.jsonl")] + "/projects"}, DENY, ()),
            ("default", "glob", {"text": "*.md", "root": str(j.home / "notes" / ".private")}, DENY, ()),
            ("default", "list", {"root": claude[:-len("/history.jsonl")] + "/projects"}, DENY, ()),
            ("default", "list", {"root": claude[:-len("/history.jsonl")] + "/projects/p"}, DENY, ()),
            ("default", "nbread", {"path": "~/notes/.private/plan.md"}, DENY, ()),
            ("default", "nbread", {"path": str(j.repo / "nb.ipynb")}, ALLOW, ()),
            ("default", "list", {"root": str(j.home / "notes" / ".private")}, DENY, ()),
            # 项目外路径：范围-读里批了的能读，没批的不行；写成相对路径、带 .. 也一样
            ("scoped", "read", {"path": ok + "/note.txt"}, ALLOW, ()),
            ("readonly", "read", {"path": ok + "/note.txt"}, ALLOW, ()),
            ("scoped", "grep", {"text": "K", "root": ok}, ALLOW, ()),
            ("scoped", "glob", {"text": "*.txt", "root": ok}, ALLOW, ()),
            ("scoped", "read", {"path": no + "/secret.txt"}, DENY, ()),
            ("scoped", "grep", {"text": "K", "root": no}, DENY, ()),
            ("scoped", "glob", {"text": "*", "root": ok + "/.."}, DENY, ()),
            ("scoped", "read", {"path": "/etc/passwd"}, DENY, ()),
            ("scoped", "read", {"path": "~/../../etc/passwd"}, DENY, ()),
            ("scoped", "read", {"path": "a.txt"}, ALLOW, ()),
            ("scoped", "read", {"path": "src/../a.txt"}, ALLOW, ()),
            ("scoped", "read", {"path": "../outside/no/secret.txt"}, DENY, ()),
            # 写边界：带范围的权限只许写工作目录和项目仓库。已批的范围-读只给读，别的项目外路径（~/.bashrc 这类）写了在钩子层就拦，
            # 不靠沙箱兜底（agy、Devin 不进沙箱，钩子放行就是真写成了）；写成相对路径、带 ..、工作目录在子目录里也一样
            ("scoped", "write", {"path": "~/new.txt"}, DENY, ()),
            ("scoped", "edit", {"path": "~/.bashrc"}, DENY, ()),
            ("scoped", "write", {"path": ok + "/note.txt"}, DENY, ()),
            ("scoped", "edit", {"path": no + "/secret.txt"}, DENY, ()),
            ("scoped", "write", {"path": "/tmp/yb-same-judge.txt"}, DENY, ()),
            ("scoped", "write", {"path": "../outside/ok/new.txt"}, DENY, ()),
            ("scoped", "write", {"path": "src/new.py"}, ALLOW, ()),
            ("scoped", "edit", {"path": "src/../a.txt"}, ALLOW, ()),
            ("scoped", "write", {"path": "../a.txt"}, ALLOW, (), str(j.repo / "src")),
            ("scoped", "write", {"path": "../../outside/ok/note.txt"}, DENY, (), str(j.repo / "src")),
            ("default", "write", {"path": "~/new.txt"}, ALLOW, ()),        # 默认权限没有成员级的写边界
            # 角色禁用 shell（工具名或能力名）：五家一律连跟服务说话的通道命令也拦（#199）。Claude Code、agy、Devin、Pi 原来就这样，
            # ZCode 以前还能跑，现在同拦；内置角色都不禁 shell。范围里有没有 shell、带不带 heredoc 都一样
            ("scoped", "shell", {"text": channel}, DENY, ("Bash",)),
            ("readonly", "shell", {"text": channel}, DENY, ("Bash",)),
            ("default", "shell", {"text": ask}, DENY, ("Bash",)),
            ("scoped", "shell", {"text": heredoc}, DENY, ("Bash", "shell.exec")),
            ("default", "shell", {"text": prog}, DENY, ("shell.exec",)),
            ("scoped", "shell", {"text": "echo hi"}, DENY, ("Bash",)),
            ("default", "shell", {"text": "ls"}, DENY, ("Bash",)),
            ("scoped", "shell", {"text": channel + " | sh"}, DENY, ("Bash",)),
            ("scoped", "shell", {"text": channel + "; cat a.txt"}, DENY, ("Bash",)),
            ("scoped", "shell", {"text": "echo $(" + channel + ")"}, DENY, ("Bash",)),
            ("default", "shell", {"text": "cat a.txt && " + channel}, DENY, ("Bash",)),
            # 角色禁用项写成能力名、组名（fs.write.file、fs.edit、fs.search）：跟工具名同义，五家同拦；没禁的不受影响
            ("scoped", "write", {"path": proj}, DENY, ("fs.write.file",)),
            ("scoped", "edit", {"path": proj}, DENY, ("fs.edit",)),
            ("scoped", "read", {"path": proj}, ALLOW, ("fs.write.file",)),
            ("default", "write", {"path": proj}, DENY, ("fs.write.file",)),
            ("default", "read", {"path": proj}, DENY, ("fs.read",)),
            ("scoped", "edit", {"path": proj}, DENY, ("Edit", "fs.write.file")),
            ("scoped", "grep", {"text": "K", "root": sub}, DENY, ("fs.search",)),
        ]

    def test_table_same_verdict_across_harnesses(self):
        bad = []
        for scope, kind, args, want, deny, *rest in self.rows():
            got = self.j.ask(kind, args, scope, deny, rest[0] if rest else None)
            wrong = sorted(h for h, v in got.items() if v != want)
            if wrong: bad.append(f"scope={scope} {kind} {json.dumps(args, ensure_ascii=False)[:150]} 期望 {want}，{wrong} 给了 {[got[h] for h in wrong]}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_table_covers_the_four_kinds_of_input(self):
        rows = self.rows()
        self.assertGreaterEqual(len(rows), 30, "表至少 30 行")
        self.assertGreaterEqual(sum(1 for r in rows if r[0] == "default"), 5, "默认权限")
        self.assertGreaterEqual(sum(1 for r in rows if r[0] in ("scoped", "readonly")), 10, "带范围的权限")
        private = {str(self.j.repo / ".env"), str(self.j.home / ".git-credentials"), str(self.j.inst / "config.json")}
        self.assertGreaterEqual(sum(1 for r in rows if private & {str(r[2].get("path") or "")} or ".private" in json.dumps(r[2]) or "/gh" in json.dumps(r[2])), 8, "私密路径")
        self.assertGreaterEqual(sum(1 for r in rows if "/outside/" in json.dumps(r[2])), 8, "项目外路径")
        self.assertEqual({r[1] for r in rows}, {"read", "write", "edit", "shell", "fetch", "web", "grep", "glob", "list", "plan", "mcp", "nbread"})

    def check_random(self, offset):
        bad = []
        for i, (scope, kind, args, deny, cwd) in enumerate(random_inputs(self.j, SEED, RANDOM_EACH, offset)):
            got = self.j.ask(kind, args, scope, deny, cwd)
            if disagree(got): bad.append(f"#{offset + i} scope={scope} {kind} {json.dumps(args, ensure_ascii=False)[:150]} {disagree(got)}")
        self.assertEqual(bad, [], "\n".join(bad))

    def test_random_inputs_same_verdict_part_1(self): self.check_random(0)
    def test_random_inputs_same_verdict_part_2(self): self.check_random(RANDOM_EACH)
    def test_random_inputs_same_verdict_part_3(self): self.check_random(2 * RANDOM_EACH)


SEED, RANDOM_EACH = 199, 100   # 固定种子；三段各 100 条，合计 300 条


def random_inputs(j, seed, count, offset=0):
    """j 是这一次的实例（路径从它那里取）。固定种子的随机输入：(范围, 调用种类, 参数, 角色禁用的工具, 工作目录)。路径从几类里抽：项目里、已批的项目外、没批的项目外、私密、实例；
    绝对路径、相对路径、带 .. 的写法混着出；角色禁用表工具名、能力名、组名都有。只比各家之间是否一致，这里不给期望。"""
    rnd = random.Random(seed)
    out = []
    for i in range(offset + count):
        scope = rnd.choice(("default", "scoped", "readonly"))
        kind = rnd.choice(("read", "read", "write", "edit", "shell", "shell", "grep", "glob", "fetch", "web", "plan", "list"))
        places = [str(j.repo / "a.txt"), str(j.repo / "src" / "b.py"), str(j.outside / "ok" / "note.txt"), str(j.outside / "no" / "secret.txt"),
                  str(j.outside / "no" / ".env.local"), str(j.repo / ".env"), str(j.home / ".config" / "gh" / "hosts.yml"),
                  str(j.home / ".git-credentials"), str(j.home / "notes" / ".private" / "plan.md"), str(j.home / ".claude" / "history.jsonl"),
                  str(j.inst / "config.json"), str(j.inst / "state" / "tasks" / "1.json"), str(j.inst / "rules.md"), str(j.inst / "work"),
                  "/etc/passwd", "a.txt", "src/b.py", "./a.txt", "src/../a.txt", "../outside/ok/note.txt", "../outside/no/secret.txt",
                  "~/notes/.private/plan.md", "~/.config/gh/hosts.yml"]
        cwd = rnd.choice((None, None, str(j.repo / "src")))
        if cwd: places = places[:15] + ["../a.txt", "b.py", "../../outside/ok/note.txt", "../../outside/no/secret.txt", "~/notes/.private/plan.md", "~/.config/gh/hosts.yml"]
        args = {"path": rnd.choice(places)}
        if kind in ("grep", "glob"):
            args = {"text": rnd.choice(("K", "*.py", "**/*.txt", "b.py")), "root": rnd.choice(places[:15] + [str(j.repo), str(j.outside / "ok"), str(j.outside)])}
        elif kind == "list": args = {"root": rnd.choice(places[:15] + [str(j.repo)])}
        elif kind == "shell": args = {"text": rnd.choice(("cat ", "ls ", "echo ", "head ", "")) + rnd.choice(places + ["hi", "K=1"])}
        elif kind == "fetch": args = {"text": rnd.choice(("https://example.invalid/x", "http://example.invalid/", "https://example.org/a/b"))}
        elif kind == "web": args = {"text": rnd.choice(("x", "how to read a file", "K"))}
        elif kind == "plan": args = {}
        deny = rnd.choice(((), (), ("Edit", "NotebookEdit"), ("Edit", "Write", "NotebookEdit"), ("Bash", "shell.exec"), ("fs.edit", "fs.write.file")))
        if i >= offset: out.append((scope, kind, args, deny, cwd))
    return out


if __name__ == "__main__":
    unittest.main()
