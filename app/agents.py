#!/usr/bin/env python3
"""智能体适配层：任务用哪个智能体 CLI 跑。一个任务开工时选定，中途不换；不得不换时由 tasks.hand_over 让前一个写摘要，后一个开新会话接手。

Input:  tasks 模块（tk）、任务、提示；config.json 的 tasks.agents.<名字>
Output: command() 命令和标准输入，Stream 把各家的事件流翻成 Claude 的 stream-json 形状，env()、home()、binds() 给环境和沙箱用，usage() 查各家额度（统一形状）；
        python3 agents.py agy-hook 是 agy 的钩子入口
Pos:    tasks.py 按文件路径加载。加一个智能体：在这里加一个类、登记进 AGENTS，run 循环不用改
"""
import json, os, shutil, subprocess, sys


class Claude:
    name, label = "claude", "Claude Code"
    boxed = False     # 一定在沙箱里跑
    fork = compact = budget = terminal = True   # 能分叉会话、能压缩、能按花费截停、人能在终端接手

    def __init__(self, conf=None): self.conf = conf or {}

    def command(self, tk, t, prompt, resume, fork, box):
        cmd = tk.session_cmd(t) + ["--output-format", "stream-json", "--verbose"]
        left = (t.get("budget") or tk.T["budget_default"]) - (t.get("cost") or 0)
        cmd += ["--max-budget-usd", f"{max(0.5, left):.2f}"]   # 这一轮到检查点为止（CLI 按单次调用算）；停下后会话还在，加了预算接着跑
        if resume: cmd += ["--resume", t["session_id"]]
        elif fork: cmd += ["--resume", fork, "--fork-session", "--session-id", t["session_id"]]
        else: cmd += ["--session-id", t["session_id"]]
        return box + cmd, prompt

    def env(self, tk, t): return tk.advisor_env(t)

    def stream(self, tk, t): return Passthrough()

    def usage(self, tk):
        """订阅额度：只读服务存的快照（tasks.quota()，Claude 每轮的 rate_limit_event 写的）。过了刷新时间的窗口不算。"""
        import time
        q, now, ws = tk.quota(), time.time(), []
        for k, n in (("five_hour", "5 小时"), ("seven_day", "7 天")):
            w = (q.get("windows") or {}).get(k)
            if not w or (w.get("resetsAt") and w["resetsAt"] <= now): continue
            u = 1 if w.get("status") == "rejected" else (w.get("utilization") or 0)
            ws.append({"name": n, "left": max(0.0, min(1.0, 1 - u)), "resets_at": w.get("resetsAt") or None})
        return _usage(self, windows=ws, note="" if ws else "还没有数据（任务跑起来后才有），或者窗口已经刷新")


class Passthrough:
    trouble, quiet = "", False
    def feed(self, obj): return [obj]


# 智能体自己的钩子配置：全部转给 agent_hook.py，由它跑实例 claude-settings.json 里的同一套护栏
EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")


class ZCode:
    """智谱的 ZCode CLI。没有按规则的拒绝表，钩子坏了会放行，所以一定在沙箱里跑，并且核对钩子真的触发过、模型真的是要的那个。"""
    name, label = "zcode", "ZCode"
    boxed = True
    fork = compact = budget = terminal = False

    def __init__(self, conf=None): self.conf = conf or {}

    def ready(self): return bool(self.conf.get("cmd")) and all(os.path.exists(x) for x in self.conf["cmd"] if x.startswith("/")) and bool(shutil.which("bwrap"))

    def home(self, tk, t): return os.path.join(tk.TASK_ROOT, "agents", str(t["id"]))

    def hook_log(self, tk, t): return os.path.join(self.home(tk, t), "hooks.log")

    def prepare(self, tk, t):
        """会话目录（每个任务一个，续接要用）。钩子配置和守则每次开工重写，进沙箱后只读。"""
        h = self.home(tk, t); cli = os.path.join(h, ".zcode", "cli")
        os.makedirs(cli, mode=0o700, exist_ok=True); os.chmod(h, 0o700); os.chmod(os.path.join(h, ".zcode"), 0o700)
        hook = [{"matcher": "*", "hooks": [{"type": "command", "command": f"python3 {os.path.join(tk.ROOT, 'hooks', 'agent_hook.py')}", "timeoutMs": 60000}]}]
        tk.fsio.write(os.path.join(cli, "config.json"), json.dumps({
            "features": {"mcp": False, "subagent": False, "memory": False, "skill": False}, "memory": {"use": False},
            "plugins": {"enabled": False}, "skills": {"enabled": False}, "hooks": {"enabled": True, "events": {e: hook for e in EVENTS}}}))
        try:
            with open(tk.rules_for(t.get("project") or "", t.get("role") or ""), encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
        except OSError: rules = ""
        tk.fsio.write(os.path.join(h, ".zcode", "AGENTS.md"), rules)
        if not os.path.exists(self.hook_log(tk, t)): tk.fsio.write(self.hook_log(tk, t), "")
        return h

    def reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

    def binds(self, tk, t):
        """沙箱里另外挂的：会话目录可写，里面的钩子配置和守则只读；共用的构建缓存可写（只给沙箱里的智能体用）。"""
        h = self.prepare(tk, t)
        a = ["--bind", h, h]
        for p in (os.path.join(h, ".zcode", "cli", "config.json"), os.path.join(h, ".zcode", "AGENTS.md")): a += ["--ro-bind", p, p]
        for p in self.conf.get("write") or []:
            p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
        return a

    def env(self, tk, t):
        g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
        n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
        e = {"GIT_AUTHOR_NAME": n, "GIT_AUTHOR_EMAIL": m, "GIT_COMMITTER_NAME": n, "GIT_COMMITTER_EMAIL": m, "YB_HOOK_LOG": self.hook_log(tk, t), "YB_HOOK_LIMIT": "40"}
        return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

    def command(self, tk, t, prompt, resume, fork, box):
        if not box: raise RuntimeError(f"{self.label} 只在沙箱里跑，沙箱没搭成")
        tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
        bf = os.path.join(tk.tdir(t["id"]), "box.json")
        tk.fsio.write(bf, json.dumps({"argv": box, "home": self.home(tk, t)}))
        if len(prompt.encode()) > 100000:   # 提示只能走命令行参数，单个参数有上限
            pf = os.path.join(tk.tdir(t["id"]), "prompt.md"); tk.fsio.write(pf, prompt)
            prompt = f"[长任务] 任务说明在 {pf}，先整份读完再开工，按它做。"
        if prompt.startswith("-"): prompt = "\n" + prompt
        cmd = list(self.conf["cmd"]) + ["--box", bf, "--model", t.get("model") or self.conf["model"], "--reasoning", t.get("effort") or "high",
                                        "--", "--output-format", "stream-json", "--mode", "yolo"]
        deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
        if deny: cmd += ["--disallowed-tools", ",".join(deny)]
        if resume: cmd += ["--resume", t["session_id"]]
        return cmd + ["-p", prompt], ""

    def usage(self, tk):
        return _usage(self, note="ZCode 没有查剩余额度的命令；本地只记了每次请求用掉的 token，不知道套餐上限")

    def stream(self, tk, t): return ZStream(t.get("model") or self.conf.get("model"), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))


class ZStream:
    """ZCode 的 NDJSON → Claude 的 stream-json 形状。trouble 非空就该停：钩子没触发、模型不对、超了请求上限。"""
    quiet = True
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.buf, self.trouble, self.requests = "", "", "", 0

    def feed(self, o):
        if not isinstance(o, dict): return []
        out, p, typ = [], o.get("payload") or {}, o.get("type")
        if not self.sid and o.get("sessionId"):
            self.sid = o["sessionId"]; out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        if p.get("type") == "model_request_started":
            self.requests += 1
            if p.get("modelId") != self.model: self.trouble = f"要的模型是 {self.model}，实际用了 {p.get('modelId')}"
            elif self.requests > self.max: self.trouble = f"模型请求超过 {self.max} 次"
        elif typ == "model.streaming":
            if p.get("kind") == "text_delta": self.buf += p.get("delta") or ""
            elif p.get("kind") in ("text_end", "finish") and self.buf:
                out.append(self._msg({"type": "text", "text": self.buf})); self.buf = ""
        elif typ == "tool.updated":
            if p.get("kind") == "scheduled": out.append(self._msg({"type": "tool_use", "name": p.get("toolName"), "input": p.get("input") or {}}))
            elif p.get("kind") == "result" and not self._hooked(): self.trouble = "护栏钩子一次都没触发"
        elif typ == "result":
            u, c = o.get("usage") or {}, (o.get("projection") or {}).get("contextUsed") or 0
            out.append({"type": "result", "result": o.get("response") or "", "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                        "usage": {"iterations": [{"input_tokens": c}]},
                        "agent_usage": {"requests": u.get("modelRequestCount") or 0, "input": u.get("inputTokens") or 0,
                                        "cached": u.get("cacheReadTokens") or 0, "output": u.get("outputTokens") or 0}})
        return out

    def _msg(self, b): return {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [b]}}

    def _hooked(self):
        try: return os.path.getsize(self.hook_log) > 0
        except OSError: return False


# ---------- Antigravity CLI（agy） ----------
# agy 的工具名、参数名 → Claude Code 的（实例的护栏按 Claude 的名字写）。不在表里的一律拦：浏览器、联网、MCP、子智能体、定时、发消息都不给。
AGY_TOOLS = {"run_command": "Bash", "command_status": "command_status", "read_file": "Read", "view_file": "Read", "write_file": "Write", "write_to_file": "Write",
             "edit_file": "Edit", "replace_file_content": "Edit", "multi_replace_file_content": "Edit", "update_steps": "update_steps"}   # update_steps 是 agy 自己记计划（像 TodoWrite），实测每个任务一开头就用
AGY_KEYS = {"Bash": {"CommandLine": "command"}, "Write": {"Content": "content"}, "Edit": {"Target": "old_string", "Replacement": "new_string"}}
AGY_PATH = ("Path", "AbsolutePath", "TargetFile", "FilePath", "File")
AGY_DOTDIRS = (".agents", ".agent", "_agents", "_agent")   # agy 从工作目录往上到仓库根找这些目录里的配置：另一份同名钩子写 enabled false 就能关掉我们的（实测）


def agy_hook(stdin, env=None):
    """agy 的 PreToolUse 钩子（hooks.json 里写的命令跑这里）：agy 的事件翻成 Claude 的，交给 agent_hook.py 跑实例的整套护栏，
    结果翻回 agy 的 decision。出任何错都拦（agy 钩子崩了、超时、输出不是 JSON、没写 decision 都按拦下，实测）。"""
    env = os.environ if env is None else env
    no = lambda why: {"decision": "deny", "reason": why}
    try:
        d = json.loads(stdin)
        if d.get("hookEventName") != "PreToolUse": return {}
        call = d.get("toolCall") or {}
        name, args, cwd = call.get("name") or "", dict(call.get("args") or {}), d.get("cwd") or ""
        with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"AGY {d.get('stepIdx')} {d.get('modelName')}\n")   # 服务按步号核对每一步都经过了这里
        if d.get("modelName") != env.get("YB_AGY_MODEL"): return no(f"要的模型是 {env.get('YB_AGY_MODEL')}，实际是 {d.get('modelName')}")
        tool = AGY_TOOLS.get(name) or (name if name and name in (env.get("YB_AGY_TOOLS") or "").split(",") else "")
        if not tool: return no(f"{name} 不在放行的工具里")
        if tool in (env.get("YB_AGY_DENY") or "").split(","): return no(f"这个角色不能用 {tool}")
        keys = dict(AGY_KEYS.get(tool) or {})
        if tool in ("Read", "Write", "Edit"):
            pk = next((k for k in AGY_PATH if args.get(k)), "")
            if not pk: return no("认不出要读写的路径，按拦下处理")
            keys[pk] = "file_path"
            fp = os.path.realpath(os.path.join(cwd, os.path.expanduser(str(args[pk]))))
            if tool != "Read" and any(p in AGY_DOTDIRS for p in fp.split(os.sep)): return no("agy 的配置目录不能改")
            g = os.path.realpath(os.path.join(env.get("HOME") or "/nonexistent", ".gemini"))
            if fp == g or fp.startswith(g + os.sep): return no("agy 自己的目录（含登录凭据）不能碰")
        if tool == "Bash" and "antigravity-oauth-token" in str(args.get("CommandLine")): return no("不能碰 agy 的登录凭据")
        data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {keys.get(k, k): v for k, v in args.items()},
                "cwd": cwd, "session_id": d.get("conversationId") or ""}
        hook = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks", "agent_hook.py")
        r = subprocess.run([sys.executable, hook], input=json.dumps(data), capture_output=True, text=True, timeout=55, cwd=cwd or None, env=dict(env))
        if r.returncode: return no(r.stderr.strip() or f"护栏拦下（{r.returncode}）")
        o = (json.loads(r.stdout).get("hookSpecificOutput") or {}) if r.stdout.strip() else {}
        if not o.get("updatedInput"): return {"decision": "allow"}
        back = {v: k for k, v in keys.items()}
        if any(k not in back and k not in args for k in o["updatedInput"]): return no("护栏改了参数，换不回 agy 的写法")
        return {"decision": "allow", "overwrite": {back.get(k, k): v for k, v in o["updatedInput"].items()}}
    except Exception as e:
        return no(f"护栏没跑成（{type(e).__name__}），按拦下处理。")


class Agy:
    """Google 的 Antigravity CLI（agy），用主人自己登录的 Google 账号额度。服务是主人一个人的助理，用主人自己的账号做主人的工作。
    按官方条款（antigravity.google/docs/faq、/terms 第 6 条、/docs/cli/headless，2026-12-03 读）只做允许的事：原样调用官方的无头模式，
    只用文档里有的参数（--input-format/--output-format stream-json、--model、--effort、--conversation、--dangerously-skip-permissions、--sandbox），
    提示按官方 stream-json 格式从标准输入给（不进命令行，3.31）；用主人本机原本的 HOME 和
    agy 自己缓存的凭据（服务不读、不复制、不另挂），配置只用官方的工作区钩子 .agents/hooks.json，不动主人全局的 ~/.gemini。输出只读 stream-json 事件做展示和判定。
    2026-12-03 本机实测：
    - 工作区钩子：任务工作树里的 .agents/hooks.json（加进 .git/info/exclude 也照样加载，工作区不在受信列表里也加载）PreToolUse 返回
      {"decision": "deny"} 能硬拦；钩子崩了、超时、输出不是 JSON、没写 decision 都按拦下。钩子继承 agy 的环境变量。
    - --sandbox 在这台 Linux 上不限制写工作区外的文件、家目录和联网（实测都成了），所以越界只靠钩子拦（跟本机跑的 Claude 一样靠实例护栏）。
    - 漏洞：工作区里另一份同名钩子写 enabled false 能关掉我们的钩子。所以开工前工作树里有不是服务写的 .agents 之类的配置就不开工、换 Claude；
      钩子名每轮随机；写这些目录的文件工具在钩子里拦；并且按步号核对每一步工具都经过了我们的钩子，有一步没经过就停。
    服务这边按沙箱智能体走（boxed：独立 clone、验证在沙箱里跑、服务替它推分支、失败换 Claude），agy 进程本身不进 bwrap（那要把凭据挂进去）。"""
    name, label = "agy", "Antigravity"
    boxed = True
    fork = compact = budget = terminal = False

    def __init__(self, conf=None): self.conf, self.refused = conf or {}, ""

    def bin(self): return os.path.realpath(os.path.expanduser(self.conf.get("bin") or shutil.which("agy") or "/nonexistent/agy"))

    def ready(self): return bool(self.conf.get("model")) and os.access(self.bin(), os.X_OK) and bool(shutil.which("bwrap"))

    def hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "agy-hooks.log")

    def _manifest(self, tk, t): return os.path.join(tk.tdir(t["id"]), "agy-agents.json")

    def _files(self, wt):
        """工作树里 agy 会认的配置目录下的全部文件 {相对路径: sha256}；有软链接返回 None。"""
        import hashlib
        got = {}
        for d in AGY_DOTDIRS:
            p = os.path.join(wt, d)
            if os.path.islink(p): return None
            for root, dirs, files in os.walk(p):
                for n in dirs + files:
                    if os.path.islink(os.path.join(root, n)): return None
                for n in files:
                    f = os.path.join(root, n)
                    with open(f, "rb") as fh: got[os.path.relpath(f, wt)] = hashlib.sha256(fh.read()).hexdigest()
        return got

    def _foreign(self, ws):
        """ws 往上到仓库根的各级目录里，别人的 agy 配置目录。agy 会一并加载（实测会读上级仓库根的 .agents），同名钩子能关掉我们的。"""
        ws = os.path.realpath(ws)
        r = subprocess.run(["git", "-C", ws, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        top = os.path.realpath(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else ws
        d = ws
        while d != top and d.startswith(top + os.sep):
            d = os.path.dirname(d)
            for n in AGY_DOTDIRS:
                if os.path.lexists(os.path.join(d, n)): return os.path.join(d, n)
        return ""

    def _write_ws(self, tk, ws, rules_file, manifest):
        """工作区里已有的 agy 配置必须正好是服务上一轮写的，上级目录里也不能有别人的，否则不开工（返回原因）。然后重写钩子和守则。"""
        now = self._files(ws)
        try:
            with open(manifest) as f: mine = json.load(f)
        except (OSError, ValueError): mine = {}
        if now is None: return "工作区里 agy 的配置目录有软链接"
        if now and now != mine: return "工作区里有不是服务写的 agy 配置（" + "、".join(sorted(set(now) - set(mine)) or sorted(now))[:120] + "）"
        up = self._foreign(ws)
        if up: return f"上级目录里有别的 agy 配置（{up}），agy 会一并加载"
        a = os.path.join(ws, ".agents")
        hook = {"matcher": "*", "hooks": [{"type": "command", "command": f"{sys.executable} {os.path.abspath(__file__)} agy-hook", "timeout": 60}]}
        os.makedirs(os.path.join(a, "rules"), exist_ok=True)
        tk.fsio.write(os.path.join(a, "hooks.json"), json.dumps({"yb-guard-" + os.urandom(8).hex(): {"PreToolUse": [hook]}}))
        try:
            with open(rules_file, encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
        except OSError: rules = ""
        tk.fsio.write(os.path.join(a, "rules", "yonty-bot.md"), "---\ntrigger: always_on\n---\n" + rules)   # 官方的工作区规则；不写 always_on 不加载（实测）
        os.makedirs(os.path.dirname(manifest), exist_ok=True)
        tk.fsio.write(manifest, json.dumps(self._files(ws)))
        return ""

    def prepare(self, tk, t):
        """开工前：查、写工作树里的 agy 配置（_write_ws），再把 .agents/ 加进 .git/info/exclude，不提交。"""
        wt = t["worktree"]
        why = self._write_ws(tk, wt, tk.rules_for(t.get("project") or "", t.get("role") or ""), self._manifest(tk, t))
        if why: return why
        ex = tk.git(wt, "rev-parse", "--git-path", "info/exclude").stdout.strip()
        if not ex: return "工作树不是 git 仓库"
        ex = os.path.join(wt, ex) if not os.path.isabs(ex) else ex
        try:
            with open(ex, encoding="utf-8") as f: old = f.read()
        except OSError: old = ""
        if ".agents/" not in old.split("\n"):
            os.makedirs(os.path.dirname(ex), exist_ok=True); tk.fsio.write(ex, old + ("" if not old or old.endswith("\n") else "\n") + ".agents/\n")
        tk.fsio.write(self._manifest(tk, t), json.dumps(self._files(wt)))
        return ""

    def reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

    def binds(self, tk, t):
        """服务的沙箱（验证、git）里另外挂的：只有可写的构建缓存。agy 本身不进这个沙箱。"""
        a = []
        for p in self.conf.get("write") or []:
            p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
        return a

    def model(self, t): return t.get("model") or self.conf["model"]

    def env(self, tk, t):
        g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
        n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
        deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
        e = {"GIT_AUTHOR_NAME": n, "GIT_AUTHOR_EMAIL": m, "GIT_COMMITTER_NAME": n, "GIT_COMMITTER_EMAIL": m, "YB_HOOK_LOG": self.hook_log(tk, t), "YB_HOOK_LIMIT": "40",
             "YB_AGY_MODEL": self.model(t), "YB_AGY_DENY": ",".join(deny), "YB_AGY_TOOLS": ",".join(self.conf.get("tools") or [])}
        return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

    def command(self, tk, t, prompt, resume, fork, box):
        """原样的 agy -p，不套 bwrap（box 只给服务自己的验证和 git 用）。工作树里的配置不对就不起 agy，Stream 带着原因，服务按没跑成换 Claude。"""
        tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
        self.refused = self.prepare(tk, t)
        if self.refused: return [sys.executable, "-c", ""], ""
        cmd = self._cmd(self.model(t), t.get("effort") or "", t["session_id"] if resume else "")
        return cmd, self.stdin(prompt)

    def _cmd(self, model, effort, conv):
        """官方无头模式（antigravity.google/docs/cli/headless）的参数：提示走标准输入（--input-format stream-json），不进命令行，别的进程从 /proc 看不到。
        放行交给钩子：每个工具调用都过实例的护栏。"""
        cmd = [self.bin(), "--input-format", "stream-json", "--output-format", "stream-json", "--model", model, "--dangerously-skip-permissions", "--sandbox"]
        if effort in ("low", "medium", "high", "xhigh", "max"): cmd += ["--effort", effort]
        if conv: cmd += ["--conversation", conv]
        return cmd

    @staticmethod
    def stdin(prompt): return json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"

    def chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log):
        """主控、项目经理的一轮对话：工作区是服务给这个会话单独建的目录（ws），钩子和守则写在里面。返回 (命令, 标准输入, 不开工的原因)。"""
        why = self._write_ws(tk, ws, rules_file, hook_log[:-4] + ".agents.json")
        if why: return None, "", why
        os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")   # 每轮重新核对钩子
        return self._cmd(model or self.conf["model"], effort, conv), self.stdin(prompt), ""

    def chat_env(self, model, hook_log):
        return {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_AGY_MODEL": model or self.conf["model"], "YB_AGY_DENY": "", "YB_AGY_TOOLS": ",".join(self.conf.get("tools") or [])}

    def chat_stream(self, model, hook_log, max_requests): return AgyStream(model or self.conf["model"], hook_log, max_requests)

    def stream(self, tk, t):
        st = AgyStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))
        st.trouble = self.refused
        return st

    def usage(self, tk):
        """agy usage 的输出：分组、窗口、剩余百分比、刷新时间，制表符分隔。刷新时间是 1970 的表示这组模型没在用。"""
        try: r = subprocess.run([self.bin(), "usage"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e: return _usage(self, note=f"agy usage 没跑成（{type(e).__name__}）")
        if r.returncode: return _usage(self, note=f"agy usage 出错（{r.returncode}）：{(r.stderr or r.stdout).strip()[-200:]}")
        ws = []
        for line in r.stdout.splitlines():
            f = [x.strip() for x in line.split("\t")]
            if len(f) != 4 or not f[2].endswith("%"): continue
            try: left = max(0.0, min(1.0, float(f[2][:-1]) / 100))
            except ValueError: continue
            win = "7 天" if "Weekly" in f[1] else "5 小时" if "Five Hour" in f[1] else f[1]
            ws.append({"name": f"{f[0]} {win}", "left": left, "resets_at": _epoch(f[3])})
        return _usage(self, windows=ws) if ws else _usage(self, note="agy usage 的输出认不出来")


def _epoch(s):
    """ISO 时间 → 时间戳；1970 年（没在用）、认不出来的给 None。"""
    import datetime
    try: v = datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError: return None
    return v if v > 86400 else None


def _usage(ag, windows=(), note=""):
    """各家额度的统一形状：windows 里 left 是剩余比例（0-1），resets_at 是刷新时间戳（不知道是 None）；查不到 ok 是 False，note 写原因。"""
    return {"agent": ag.name, "ok": bool(windows), "windows": list(windows), "note": note}


class AgyStream:
    """agy 的 stream-json → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过我们的钩子、超了请求上限、agy 自己报错。"""
    quiet = True
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.buf, self.trouble, self.requests = "", "", "", 0
        self.usage = {"input": 0, "cached": 0, "output": 0}

    def feed(self, o):
        if not isinstance(o, dict): return []
        out, ev = [], o.get("event")
        if ev == "init":
            self.sid = o.get("conversation_id") or self.sid
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
            got = (o.get("init") or {}).get("model")
            if got != self.model: self.trouble = f"要的模型是 {self.model}，实际用了 {got}"
        elif ev == "step_update":
            s = o.get("step_update") or {}
            if s.get("step_type") == "agent_response":
                self.buf += s.get("text_delta") or ""
                if s.get("state") == "DONE":
                    self.requests += 1
                    u = s.get("usage") or {}
                    for k, n in (("input", "input_tokens"), ("cached", "cache_read_tokens"), ("output", "output_tokens")): self.usage[k] += u.get(n) or 0
                    if self.requests > self.max: self.trouble = f"模型请求超过 {self.max} 次"
                    out.append(self._msg([{"type": "text", "text": self.buf}] if self.buf.strip() else [],
                                         {"input_tokens": u.get("input_tokens") or 0, "cache_read_input_tokens": u.get("cache_read_tokens") or 0}))
                    self.buf = ""
            elif s.get("step_type") == "tool":
                info = s.get("tool_info") or {}
                tid = f"agy-{s.get('step_index')}"
                if s.get("state") == "ACTIVE":   # 翻成 Claude 的工具名和参数名：服务按 Bash 的 command 认办事命令（tasks.py do 的名额）
                    name = AGY_TOOLS.get(s.get("tool_name") or "", s.get("tool_name"))
                    keys = AGY_KEYS.get(name) or {}
                    out.append(self._msg([{"type": "tool_use", "id": tid, "name": name, "input": {keys.get(k, k): v for k, v in (info.get("parameters") or {}).items()}}]))
                elif s.get("state") in ("DONE", "ERROR"):
                    out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": tid}]}})   # 钩子记的模型得对（钩子拦下的那步也看）；真跑了的一步得经过我们的钩子
                    seen = self._hooked()
                    bad = [m for _, m in seen if m != self.model]
                    if bad: self.trouble = f"要的模型是 {self.model}，实际用了 {bad[0]}"
                    elif s.get("state") == "DONE" and str(s.get("step_index")) not in {i for i, _ in seen}:
                        self.trouble = "护栏钩子没管到第 %s 步（%s）" % (s.get("step_index"), s.get("tool_name")) if seen else "护栏钩子一次都没触发"
        elif ev == "result":
            r = o.get("result") or {}
            if r.get("status") != "SUCCESS": self.trouble = self.trouble or f"agy 报错：{(r.get('error') or r.get('status') or '')[:200]}"
            else:
                out.append({"type": "result", "result": r.get("response") or "", "session_id": r.get("conversation_id") or self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": self.usage["input"]}]}, "agent_usage": dict(self.usage, requests=self.requests)})
        return out

    def _msg(self, content, usage=None):
        m = {"content": content}
        if usage: m["usage"] = usage
        return {"type": "assistant", "parent_tool_use_id": None, "message": m}

    def _hooked(self):
        """钩子日志里记的 [(步号, 模型)]。"""
        try:
            with open(self.hook_log, encoding="utf-8") as f: return [tuple(l.split()[1:3]) for l in f if l.startswith("AGY ") and len(l.split()) >= 3]
        except OSError: return []


AGENTS = {a.name: a for a in (Claude, ZCode, Agy)}
ALIAS = {"claude": "claude", "claude code": "claude", "zcode": "zcode", "glm": "zcode", "agy": "agy", "antigravity": "agy"}


def get(tk, t):
    n = (t or {}).get("agent") or "claude"
    return AGENTS.get(n, Claude)((tk.T.get("agents") or {}).get(n))


# ---------- 试点：哪些活交给便宜的智能体 ----------
FRONT = r"前端|界面|页面|样式|布局|交互稿|视觉|frontEnd/|\.(vue|tsx|jsx|css|scss|less|html|svelte)\b"
RISKY = r"权限|鉴权|登录|支付|付款|账单|订阅|密钥|凭据|加密|数据迁移|并发|生产环境|billing|payment|\bauth"

def stats(tk, name="zcode"):
    """试点成绩：开了几个、结束几个、一次过几个。取消的、没跑成的（拥堵、沙箱、护栏没触发，跟质量无关）不算。"""
    ts = [t for t in tk.all_tasks() if t.get("agent_first") == name and t.get("status") != "cancelled" and t.get("agent_out") != "infra"]
    end = [t for t in ts if t.get("agent_out") or t.get("status") == "failed"]
    return len(ts), len(end), sum(t.get("agent_out") == "pass" for t in end)

def report(tk, name="zcode"):
    n, end, ok = stats(tk, name)
    if not any(t.get("agent_first") == name for t in tk.all_tasks()): return ""
    us = [t["agent_usage"] for t in tk.all_tasks() if t.get("agent_first") == name and t.get("agent_usage")]
    g = lambda k: sum(u.get(k) or 0 for u in us)
    bad = sum(t.get("agent_out") == "infra" for t in tk.all_tasks() if t.get("agent_first") == name)
    return f"{AGENTS[name].label} 试点：派了 {n} 个，结束 {end} 个，一次过 {ok} 个，没跑成（不算成绩）{bad} 个；用量：输入 {g('input')}（缓存 {g('cached')}），输出 {g('output')}。"

def unfit(tk, z, d, owner, ex):
    """这件活不能交给它的原因（边界，谁点名都不放）；空串是能接。谁派的都一样：服务是主人一个人的助理（owner 参数留着兼容，不再看）。能接哪些角色默认是开发类（AUTO_ROLES），配置里 roles 可以改（比如让 agy 接宣发）。"""
    repos = [tk._real(r) for r in z.conf.get("repos") or []]
    return ("不上云端" if ex == "cloud" else "定时运行不接（定时运行的读范围靠服务的沙箱，别家智能体不按它跑）" if d.get("schedule") or d.get("scope") else "这个角色的活不接" if (d.get("role") or "") not in (z.conf.get("roles") or tk.AUTO_ROLES)
            else "要有验证命令" if not d.get("verify") else "不配独立验收" if d.get("accept") else "收口的活不接" if d.get("closing")
            else "这个仓库不在试点里" if tk._real(d.get("repo")) not in repos else "本机没装好" if not z.ready() else "")

def movable(tk, t, name="zcode"):
    """额度不够时，排着队的任务能不能换给它。主人点头才换，所以不看试点的前端、风险那几条，只看边界。"""
    if name != "zcode" or not (tk.T.get("agents") or {}).get(name): return f"没配 {name}"
    if get(tk, t).name != "claude": return "本来就不是 Claude 在做"
    if t.get("schedule"): return "定时任务不换"
    return unfit(tk, ZCode(tk.T["agents"][name]), t, bool((t.get("requester") or {}).get("owner")), t.get("exec"))

def pick(tk, d, pm, owner, ex):
    """派活时定智能体，返回要并进任务的字段和没选上的原因。主人派的、本机跑、有验证命令、没配独立验收的开发活才考虑；
    没点名智能体时，前端、高风险、Jev 判风险不低的留给 Claude。"""
    import re
    want = d.get("agent") or ""
    name = want if want in AGENTS and want != "claude" else "zcode"   # 没点名只试 ZCode；点名 agy 就只看 agy，没配就留给 Claude，不会变成 ZCode
    z = AGENTS[name]((tk.T.get("agents") or {}).get(name))
    if want == "claude" or not z.conf: return {}, ""
    hard = unfit(tk, z, d, owner, ex) or ("主人指定了模型" if d.get("forced") else "")
    if hard: return {}, hard
    if not pm.get("auto_model") or pm.get("model") == "opus": return {}, "要用更强的模型"
    if d.get("lead") and not want: return {}, "负责人的活留给 Claude"   # 一个负责人做完整个版本，试点只拿小活比
    if sum(t.get("agent_out") == "infra" for t in tk.all_tasks() if t.get("agent_first") == name) >= 5: return {}, "没跑成的满 5 个，先查原因"
    n, end, ok = stats(tk, name); trial, floor = int(z.conf.get("trial", 10)), float(z.conf.get("min_pass", 0.7))
    if end >= trial and ok / end < floor: return {}, f"试点停了：{end} 个里一次过 {ok} 个，不到 {floor:.0%}"
    if n >= trial and end < trial: return {}, "试点名额满了，等结果"
    if not want:
        where = " ".join([d.get("title", ""), d.get("verify", ""), d.get("brief", ""), *(d.get("files") or [])])
        if re.search(FRONT, where, re.I): return {}, "前端活"
        if re.search(RISKY, where, re.I) or (pm.get("jev") or {}).get("risk", 0) >= 0.35: return {}, "风险高"   # 3.17 起不按风险分用 opus 了，这条线接上原来那道
    return {"agent": name, "agent_first": name, "model": z.conf["model"], "effort": z.conf.get("effort", "high"),
            "agent_back": {"model": pm["model"], "effort": pm["effort"]}}, ""


def summary(tk, t, box, env):
    """换人前让前一个智能体写交接摘要（它自己的会话，缓存还热）。写不出返回空，由服务按 git 记录补。"""
    ag = get(tk, t)
    try:
        cmd, stdin = ag.command(tk, t, "[交接] 这个任务要换另一个智能体接手。不要再改任何东西，只写一份压缩摘要：做到哪一步、改了哪些文件、定了什么做法和为什么、"
                            "试过但没成的、还没做的、坑在哪。不超过 1500 字。", True, "", box)
        r = subprocess.run(cmd, cwd=t["worktree"], env=env, capture_output=True, text=True, timeout=300, input=stdin or "")
        st, got = ag.stream(tk, t), ""
        for l in r.stdout.splitlines():
            try: rows = st.feed(json.loads(l))
            except ValueError: continue
            got = next((x["result"] for x in rows if x.get("type") == "result"), got)
        return "" if st.trouble else got.strip()[:4000]
    except Exception as e:
        tk.decide("没写成交接摘要", task=tk.ref(t), why=type(e).__name__); return ""


if __name__ == "__main__" and sys.argv[1:] == ["agy-hook"]:
    print(json.dumps(agy_hook(sys.stdin.read()), ensure_ascii=False))
