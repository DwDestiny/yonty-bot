"""Pi / ZCode 适配器与共享护栏接线（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。

智谱的 ZCode CLI。没有按规则的拒绝表，钩子坏了会放行，所以一定在沙箱里跑，并且核对钩子真的触发过、模型真的是要的那个。

Pi 编程智能体（npm @earendil-works/pi-coding-agent，pi.dev），用主人配的第三方模型（OpenAI 兼容接口之类，按 token 付费）当力工。
Pi 没有权限确认，只能靠扩展拦（官方 docs/security.md：安全边界靠沙箱）。所以：
- 任务层整个 Pi 进程跑在服务的 bwrap 沙箱里（跟 ZCode 一样：独立 clone、看不到 Claude 的登录态和私密路径、服务替它推分支、失败换 Claude）。
- 每次工具调用由服务的扩展 hooks/pi_guard.mjs 交给实例护栏（tool_call 事件能拦，2026-12-04 实测：扩展抛错也按拦下）；
  -ne 关掉别的扩展，--no-approve 不加载项目里的 .pi 配置，--no-mcp、-ns、-np 不加载 MCP、技能、模板，--tools 只给四个工具。
- 配置目录（--agent-dir，模型和提供方）每轮由服务重写，文件工具改它由护栏拦；会话在任务自己的目录。按调用号核对每一步都经过了护栏，模型不对、超请求数就停。
配置：bin（pi 的 cli.js 或 .bin/pi）、model（provider/id）、providers（写进 models.json，key 用 "$变量名" 从 env 取）、env、env_file、max_min、max_requests。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

__all__ = ('zcode_init', 'zcode_tips', 'zcode_ready', 'zcode_home', 'zcode_hook_log', 'zcode_prepare', 'zcode_reads', 'zcode_binds', 'zcode_env', 'zcode_command', 'zcode_usage', 'zcode_stream', 'ZStream', 'pi_init', 'pi_tips', 'pi_cli', 'pi_node', 'pi_argv0', 'pi_ready', 'pi_required_missing', 'pi_model', 'pi_home', 'pi_hook_log', 'pi__agent_dir', 'pi_reads', 'pi_binds', 'pi__env', 'pi_env', 'pi__cmd', 'pi_launch_tools', 'pi_cls_launch_tools', 'pi_command', 'pi_chat', 'pi_chat_env', 'pi_chat_stream', 'pi_stream', 'pi_usage', 'PiStream', 'guard_reason', '_guard', '_abs', '_lexical', '_under', 'scope_caps_of', 'shell_boundary_scope', 'shell_boundary_required', 'clean_exec_env', 'boxed_shell', '_hooked_ids', 'pi_hook')
__const__ = ('EVENTS', 'HERE', 'SERVICE_MARK', 'GUARD_REASON', 'EXEC_ENV_WHITELIST', 'PI_TOOLS', 'PI_ORDER')

EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")

def zcode_init(self, conf=None): self.conf = conf or {}

def zcode_tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

def zcode_ready(self): return bool(self.conf.get("cmd")) and all(os.path.exists(x) for x in self.conf["cmd"] if x.startswith("/")) and bool(shutil.which("bwrap"))

def zcode_home(self, tk, t): return os.path.join(tk.TASK_ROOT, "agents", str(t["id"]))

def zcode_hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "zcode-hooks.log")

def zcode_prepare(self, tk, t):
    """会话目录（每个任务一个，续接要用）。钩子配置和守则每次开工重写，进沙箱后只读。"""
    h = self.home(tk, t); cli = os.path.join(h, ".zcode", "cli")
    os.makedirs(cli, mode=0o700, exist_ok=True); os.chmod(h, 0o700); os.chmod(os.path.join(h, ".zcode"), 0o700)
    os.makedirs(os.path.dirname(self.hook_log(tk, t)), exist_ok=True)
    # 解释器写绝对路径，和 agy、Devin 的钩子外壳（agy_hook_cmd、devin_hook_cmd）同一规矩：按名字写 python3 会被排在 PATH 前面的假 python3 顶替
    hook = [{"matcher": "*", "hooks": [{"type": "command", "command": f"{shlex.quote(sys.executable)} {shlex.quote(os.path.join(tk.ROOT, 'hooks', 'agent_hook.py'))}", "timeoutMs": 60000}]}]
    tk.fsio.write(os.path.join(cli, "config.json"), json.dumps({
        "features": {"mcp": False, "subagent": False, "memory": False, "skill": False}, "memory": {"use": False},
        "plugins": {"enabled": False}, "skills": {"enabled": False}, "hooks": {"enabled": True, "events": {e: hook for e in ag.EVENTS}}}))
    try:
        with open(tk.rules_for_task(t), encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
    except OSError: rules = ""
    tk.fsio.write(os.path.join(h, ".zcode", "AGENTS.md"), rules)
    if not os.path.exists(self.hook_log(tk, t)): tk.fsio.write(self.hook_log(tk, t), "")
    return h

def zcode_reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

def zcode_binds(self, tk, t):
    """沙箱里另外挂的：会话目录可写，里面的钩子配置和守则只读；共用的构建缓存可写（只给沙箱里的智能体用）。"""
    h = self.prepare(tk, t); log = self.hook_log(tk, t)
    a = ["--bind", h, h, "--bind", log, log]   # 钩子账在任务目录（箱里目录只读）：只把这一份文件绑回去给箱里的钩子追加，任务命令改不了别的
    for p in (os.path.join(h, ".zcode", "cli", "config.json"), os.path.join(h, ".zcode", "AGENTS.md")): a += ["--ro-bind", p, p]
    for p in self.conf.get("write") or []:
        p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
    return a

def zcode_env(self, tk, t):
    g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
    n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
    deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
    e = {"GIT_AUTHOR_NAME": n, "GIT_AUTHOR_EMAIL": m, "GIT_COMMITTER_NAME": n, "GIT_COMMITTER_EMAIL": m, "YB_HOOK_LOG": self.hook_log(tk, t), "YB_HOOK_LIMIT": "40",
         "YB_ROLE_DENY": ",".join(deny)}
    return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

def zcode_command(self, tk, t, prompt, resume, fork, box):
    if not box: raise RuntimeError(T('{0} 只在沙箱里跑，沙箱没搭成', self.label))
    os.makedirs(os.path.dirname(self.hook_log(tk, t)), exist_ok=True)
    tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
    bf = os.path.join(tk.tdir(t["id"]), "box.json")
    tk.fsio.write(bf, json.dumps({"argv": box, "home": self.home(tk, t)}))
    if len(prompt.encode()) > 100000:   # 提示只能走命令行参数，单个参数有上限
        pf = os.path.join(tk.tdir(t["id"]), "prompt.md"); tk.fsio.write(pf, prompt)
        prompt = T('[长任务] 任务说明在 {0}，先整份读完再开工，按它做。', pf)
    if prompt.startswith("-"): prompt = "\n" + prompt
    cmd = list(self.conf["cmd"]) + ["--box", bf, "--model", t.get("model") or self.conf["model"], "--reasoning", t.get("effort") or "high",
                                    "--", "--output-format", "stream-json", "--mode", "yolo"]
    deny = ag.permcaps.native_deny_tools(tk.roles().get(t.get("role") or "", {}).get("deny") or [])   # 能力名、组名翻成工具名，原生才认
    if deny: cmd += ["--disallowed-tools", ",".join(deny)]
    if resume: cmd += ["--resume", t["session_id"]]
    return cmd + ["-p", prompt], ""

def zcode_usage(self, tk):
    return ag._usage(self, note=T('ZCode 没有查剩余额度的命令；本地只记了每次请求用掉的 token，不知道套餐上限'))

def zcode_stream(self, tk, t): return ag.ZStream(t.get("model") or self.conf.get("model"), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))

class ZStream:
    """ZCode 的 NDJSON → Claude 的 stream-json 形状。trouble 非空就该停：钩子没触发、模型不对、超了请求上限。"""
    quiet = True
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.buf, self.trouble, self.requests = "", "", "", 0
        self.stream_open = False

    def feed(self, o):
        if not isinstance(o, dict): return []
        out, p, typ = [], o.get("payload") or {}, o.get("type")
        if not self.sid and o.get("sessionId"):
            self.sid = o["sessionId"]; out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        if p.get("type") == "model_request_started":
            self.requests += 1
            if p.get("modelId") != self.model: self.trouble = T('要的模型是 {0}，实际用了 {1}', self.model, p.get('modelId'))
            elif self.requests > self.max: self.trouble, self.trouble_kind = T('模型请求超过 {0} 次', self.max), 'agent'   # 请求跑超是这家自己没出息：换家算它的成绩（switched）；别的 trouble（钩子没触发、模型不对、崩了）是基础设施，不算
        elif typ == "model.streaming":
            if p.get("kind") == "text_delta" and (p.get("delta") or ""):
                out += ag._claude_stream_text(p.get("delta") or "", not self.stream_open)
                self.stream_open = True
                self.buf += p.get("delta") or ""
            elif p.get("kind") in ("text_end", "finish"):
                if self.buf:
                    out.append(self._msg({"type": "text", "text": self.buf})); self.buf = ""
                self.stream_open = False
        elif typ == "tool.updated":
            if p.get("kind") == "scheduled": out.append(self._msg({"type": "tool_use", "name": p.get("toolName"), "input": p.get("input") or {}}))
            elif p.get("kind") == "result" and not self._hooked(): self.trouble = T('护栏钩子一次都没触发')
        elif typ == "result":
            u, c = o.get("usage") or {}, (o.get("projection") or {}).get("contextUsed") or 0
            out.append({"type": "result", "result": o.get("response") or "", "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                        "usage": {"iterations": [{"input_tokens": c}]},
                        "agent_usage": {"requests": u.get("modelRequestCount") or 0, "input": u.get("inputTokens") or 0,
                                        "cached": u.get("cacheReadTokens") or 0, "output": u.get("outputTokens") or 0}})
        return out

    def _msg(self, b): return {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [b]}}

    def _hooked(self):
        """钩子账里要有这一轮真写下的结构化 GUARD 触发记录；空文件、垃圾字节、被截断/改坏的行都不算。"""
        try:
            with open(self.hook_log, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if ag._agy_hook_row(line, "GUARD"): return True
            return False
        except OSError: return False

HERE = os.path.dirname(os.path.abspath(ag.__file__))

SERVICE_MARK = "yb-service-control"   # 和 hooks/scope_guard.py 的标记一字不差：放行的是本实例的服务通道命令

GUARD_REASON = []   # 最近一次 _guard 放行时护栏给的标记（permissionDecisionReason）；钩子入口都是单线程的独立进程

def guard_reason(): return ag.GUARD_REASON[-1] if ag.GUARD_REASON else ""

def _guard(tool, args, cwd, sid, env, capability="", native_tool="", raw_path=""):
    """Claude 形状的一次工具调用交给 agent_hook.py。返回 (放行, 原因, 改过的参数或 None)。出错由调用方按拦下处理。
    护栏放行时给的标记（服务通道命令）留在 GUARD_REASON，调用方用 guard_reason() 取。"""
    data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": cwd, "session_id": sid}
    if capability: data["yb_capability"] = capability
    if native_tool: data["yb_native_tool"] = native_tool
    if raw_path: data["yb_raw_path"] = raw_path   # 智能体写的原样路径：上面给护栏的已经解过软链，技能目录里的软链只有原样路径认得出来
    r = subprocess.run([sys.executable, os.path.join(ag.HERE, "hooks", "agent_hook.py")], input=ag._canonical(data), capture_output=True, text=True,
                       timeout=55, cwd=cwd or None, env=dict(env, YB_GUARD_CALL="1"))   # YB_GUARD_CALL：护栏链据此把服务通道命令的标记带回来
    ag.GUARD_REASON[:] = [""]
    if r.returncode: return False, r.stderr.strip() or T('护栏拦下（{0}）', r.returncode), None
    whole = ag._loads_strict(r.stdout) if r.stdout.strip() else {}
    o = whole.get("hookSpecificOutput") or {}
    ag.GUARD_REASON[:] = [ag.SERVICE_MARK if whole.get("yb_service_control") else str(o.get("permissionDecisionReason") or "")]
    return True, "", o.get("updatedInput")

def _abs(cwd, p): return os.path.realpath(ag._lexical(cwd, p))

def _lexical(cwd, p): return os.path.join(cwd or "/", os.path.expanduser(str(p)))

def _under(p, d): return bool(d) and (p == d or p.startswith(d.rstrip(os.sep) + os.sep))

def scope_caps_of(sc):
    """一份范围文件给出的原子能力，跟钩子（scope_guard.scope_caps）同一个口径：v2 按冻结词表展开，旧的 tools 严格翻译（大小写和别名不归一）。
    默认范围和只为搭沙箱的范围返回 None（它们不是工具白名单）；范围形状不对、读不出能力就抛 ValueError，调用方按更窄处理，不换成空列表接着跑。"""
    if not isinstance(sc, dict): raise ValueError("scope is not an object")
    if sc.get("profile") == "default" or sc.get("caps") == "*" or sc.get("box_only") is True: return None
    if sc == {"read": [], "actions": [], "devices": []}: return None
    if "caps" in sc: return ag.permcaps.expand_caps(sc.get("caps"), sc.get("caps_catalog"))
    if "tools" in sc:
        caps = ag.permcaps.translate_legacy_tools(sc["tools"])
        if sc.get("mcp") and "mcp.use" not in caps: caps.append("mcp.use")
        return caps
    raise ValueError("permission scope has neither caps nor tools")

def shell_boundary_scope(sc):
    """这份权限范围要不要 shell 读边界（P1b MR6）：带读边界（profile scoped、旧的 enforce_read、或 read 名单非空）并且给了 shell.exec。
    默认范围没有成员级读边界，不算；只为搭沙箱的空范围不算；范围读不出能力按要算（失败关闭：钩子那边读到同样的范围也是什么都不放）。"""
    try: caps = ag.scope_caps_of(sc) or []
    except ValueError: return isinstance(sc, dict)
    return "shell.exec" in caps and bool(sc.get("profile") == "scoped" or sc.get("enforce_read") or sc.get("read"))

def pi_launch_tools(sc):
    """Pi 启动参数 --tools 按范围编译（P1b MR6）。bash 永远在、在最前：它是服务通道（python3 实例/tasks.py handback 这类）的运输工具，
    不等于给了 shell，普通命令由钩子按范围拦；read/write/edit 只在范围给了对应能力时才给。
    没有范围、默认范围、只为搭沙箱的范围照旧四个（旧版本、文档和测试都按 bash,read,write,edit 认）。"""
    caps = ag.scope_caps_of(sc)
    if caps is None: return list(ag.PI_ORDER)
    return [n for n in ag.PI_ORDER if n == "bash" or ag.permcaps.capability_of("pi", n) in caps]

def shell_boundary_required(env):
    """这次钩子调用要不要 shell 读边界：服务把这一轮的沙箱命令行写进了环境（YB_SHELL_BOX）就是要；没写就看范围文件自己要不要。
    没有范围文件（主控的对话轮）不要；范围文件读不出按要算，失败关闭。"""
    if str(env.get("YB_SHELL_BOX") or "").strip(): return True
    p = str(env.get("FCB_SCOPE") or "")
    if not p: return False
    try:
        with open(p) as f: sc = json.load(f)
    except (OSError, ValueError): return True
    return ag.shell_boundary_scope(sc)

EXEC_ENV_WHITELIST = ("LANG", "LC_ALL", "LC_CTYPE", "TERM", "COLORTERM", "NO_COLOR", "TZ")

def clean_exec_env(raw, box_home=""):
    """Devin exec 自带的 env 严格白名单：只原样放行只影响显示/时区的 LANG、LC_ALL、LC_CTYPE、TERM、COLORTERM、NO_COLOR、TZ；
    白名单外的一律置空（包括 PATH、FCB_*/YB_*、LD_*/DYLD_*、PYTHON*、BASH_ENV、ENV、PROMPT_COMMAND、GIT_EDITOR、
    GIT_SEQUENCE_EDITOR、GIT_EXTERNAL_DIFF、GIT_CONFIG*、GIT_EXEC_PATH、GIT_SSH*、BASH_FUNC_* 以及任意其他未列键），
    以适配 updatedInput.env 的浅合并（被剔除的键不能只是省略，要显式写成空串盖掉原值）。提供 box_home 时 HOME 强制设为 box_home。"""
    out = {}
    if not isinstance(raw, dict): return out
    safe = set(ag.EXEC_ENV_WHITELIST)
    for k, v in raw.items():
        k = str(k)
        out[k] = (v if isinstance(v, str) else "") if k in safe else ""
    if box_home: out["HOME"] = box_home
    return out

def boxed_shell(env, cmd):
    """一条 shell 命令改写成“先进这一轮的 bwrap，再执行原命令”。前缀由服务写进环境（tasks_run.shell_box_env），钩子只在后面接上引号包住的原命令。"""
    return str(env["YB_SHELL_BOX"]).strip() + " " + shlex.quote(str(cmd or ""))

def _hooked_ids(log, tag):
    """钩子日志里 tag 开头的行：{调用号: 决定}。"""
    try:
        with open(log, encoding="utf-8") as f: return {l.split()[1]: l.split()[2] for l in f if l.startswith(tag + " ") and len(l.split()) >= 3}
    except OSError: return {}

PI_TOOLS = ag.permcaps.native_tool_map("pi")

PI_ORDER = ("bash", "read", "write", "edit")

PI_TOOLS = {name: PI_TOOLS[name] for name in PI_ORDER if name in PI_TOOLS}

def pi_hook(stdin, env=None):
    """Pi 的护栏扩展（hooks/pi_guard.mjs）每次工具调用跑这里：翻成 Claude 的调用交给实例护栏。返回 {"block", "reason", "input"}；出任何错都拦。"""
    env = os.environ if env is None else env
    no = lambda why: {"block": True, "reason": why}
    try:
        d = json.loads(stdin)
        name, args, cid, cwd = d.get("tool") or "", dict(d.get("input") or {}), str(d.get("id") or "?"), d.get("cwd") or ""
        dec = no(T('没跑完'))
        try:
            tool = ag.PI_TOOLS.get(name, "")
            if not tool: dec = no(T('{0} 不在放行的工具里', name)); return dec
            capability = ag.permcaps.capability_of("pi", name)
            if capability and capability in ag.permcaps._deny_capabilities(env.get("YB_PI_DENY") or env.get("YB_ROLE_DENY")): dec = no(T('这个角色不能用 {0}', tool)); return dec
            raw = ""
            if tool == "Bash": cl = {"command": str(args.get("command") or "")}
            else:
                if not args.get("path"): dec = no(T('认不出要读写的路径，按拦下处理')); return dec
                fp = ag._abs(cwd, args["path"])
                if tool != "Read" and any(ag._under(fp, os.path.realpath(x)) for x in (env.get("YB_PI_PROTECT") or "").split(":") if x):
                    dec = no(T('Pi 自己的配置和会话目录不能改')); return dec
                cl, raw = {"file_path": fp}, ag._lexical(cwd, args["path"])
                if tool == "Write": cl["content"] = args.get("content") or ""
                if tool == "Edit":
                    eds = args.get("edits") if isinstance(args.get("edits"), list) else [args]
                    cl.update(old_string="\n".join(str(e.get("oldText") or "") for e in eds if isinstance(e, dict)),
                              new_string="\n".join(str(e.get("newText") or "") for e in eds if isinstance(e, dict)))
            ok, why, upd = ag._guard(tool, cl, cwd, env.get("PI_SESSION_ID") or "", env, capability, name, raw)
            if not ok: dec = no(why); return dec
            if not upd: dec = {"block": False}; return dec
            if tool == "Bash" and set(upd) <= {"command"}: dec = {"block": False, "input": {"command": upd.get("command", cl["command"])}}; return dec
            dec = no(T('护栏改了参数，换不回 Pi 的写法')); return dec
        finally:
            with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"PI {cid} {'deny' if dec.get('block') else 'ok'} {name}\n")   # 服务按调用号核对每一步都经过了这里
    except Exception as e:
        return no(T('护栏没跑成（{0}），按拦下处理。', type(e).__name__))

def pi_init(self, conf=None): self.conf = conf or {}

def pi_tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

def pi_cli(self): return os.path.realpath(os.path.expanduser(ag._pinned(self) or ag.live_bin("pi") or self.conf.get("bin") or ag._which_secure("pi") or "/nonexistent/pi"))

def pi_node(self): return os.path.realpath(ag._which_secure("node") or "/nonexistent/node")

def pi_argv0(self): return [self.node(), self.cli()] if self.cli().endswith((".js", ".mjs")) else [self.cli()]

def pi_ready(self):
    return bool(self.conf.get("model")) and bool(self.conf.get("providers")) and os.path.isfile(self.cli()) and \
        (os.access(self.node(), os.X_OK) or not self.cli().endswith((".js", ".mjs"))) and bool(shutil.which("bwrap"))

def pi_required_missing(self):
    return [k for k in ("providers",) if not self.conf.get(k)]

def pi_model(self, t=None): return (t or {}).get("model") or self.conf["model"]

def pi_home(self, tk, t): return os.path.join(tk.TASK_ROOT, "agents", str(t["id"]))

def pi_hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "pi-hooks.log")

def pi__agent_dir(self, tk, d, rules_file):
    """Pi 的配置目录：models.json（主人配的提供方）、settings.json、守则。每轮重写。"""
    os.makedirs(d, mode=0o700, exist_ok=True)
    tk.fsio.write(os.path.join(d, "models.json"), json.dumps({"providers": self.conf.get("providers") or {}}), 0o600)
    tk.fsio.write(os.path.join(d, "settings.json"), json.dumps({"defaultProjectTrust": "deny", "quietStartup": True}))
    try:
        with open(rules_file, encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
    except OSError: rules = ""
    tk.fsio.write(os.path.join(d, "rules.md"), rules)
    return d

def pi_reads(self):
    """沙箱里只读放回的：pi 装在哪（整个 node_modules）、node 本身、配置里另写的。"""
    out, c = [], self.cli()
    while c != os.path.dirname(c) and os.path.basename(c) != "node_modules": c = os.path.dirname(c)
    out.append(c if os.path.basename(c) == "node_modules" else os.path.dirname(self.cli()))
    out.append(os.path.dirname(os.path.dirname(self.node())))
    return out + [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

def pi_binds(self, tk, t):
    """会话目录、配置目录可写（Pi 要在配置目录里写锁和 auth.json，只读就起不来，2026-12-04 实测）；配置每轮由服务重写，文件工具改它由护栏拦；共用的构建缓存可写。"""
    h = self.home(tk, t); os.makedirs(os.path.join(h, "sessions"), mode=0o700, exist_ok=True); os.chmod(h, 0o700)
    ad = self._agent_dir(tk, os.path.join(h, "agent"), tk.rules_for_task(t))
    log = self.hook_log(tk, t); os.makedirs(os.path.dirname(log), exist_ok=True)
    if not os.path.exists(log): tk.fsio.write(log, "")
    a = ["--bind", h, h, "--bind", log, log]   # 钩子账在任务目录（箱里目录只读）：只把这一份文件绑回去给箱里的钩子追加
    for p in self.conf.get("write") or []:
        p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
    return a

def pi__env(self, hook_log, deny, protect):
    e = {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_PI_DENY": ",".join(deny), "YB_PI_PROTECT": ":".join(protect),
         "YB_PY": sys.executable, "YB_AGENTS": os.path.abspath(ag.__file__), "PI_OFFLINE": "1"}
    ef = self.conf.get("env_file")
    if ef:
        try:
            with open(os.path.expanduser(ef), encoding="utf-8") as f:
                for l in f:
                    k, s, v = l.strip().partition("=")
                    if s and k and not k.startswith("#"): e[k.replace("export ", "").strip()] = v.strip().strip('"').strip("'")
        except OSError: pass
    return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

def pi_env(self, tk, t):
    g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
    n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
    deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
    h = self.home(tk, t)
    return dict(self._env(self.hook_log(tk, t), deny, [os.path.join(h, "agent"), os.path.join(h, "sessions")]),
                GIT_AUTHOR_NAME=n, GIT_AUTHOR_EMAIL=m, GIT_COMMITTER_NAME=n, GIT_COMMITTER_EMAIL=m)   # 这份环境服务的验证、git 也用：HOME 只给 pi 进程（见 command）

def pi__cmd(self, agent_dir, sessions, sid, model, effort, tools=None):
    cmd = self.argv0() + ["--mode", "json", "--agent-dir", agent_dir, "--session-dir", sessions, "--session-id", sid,
                          "-ne", "-e", os.path.join(ag.HERE, "hooks", "pi_guard.mjs"), "--no-approve", "--no-mcp", "-ns", "-np",
                          "--tools", ",".join(tools or ag.PI_TOOLS), "--model", model, "--append-system-prompt", os.path.join(agent_dir, "rules.md")]
    return cmd + (["--thinking", effort] if effort in ("low", "medium", "high", "xhigh", "max") else [])

def pi_cls_launch_tools(self, t):
    """这一轮的 --tools 按任务带的权限范围编译（P1b MR6，pi_cls_launch_tools）。没有权限范围（只为搭沙箱的范围、默认范围）照旧四个；
    带了范围读不出就只留服务通道 bash，钩子那边同样失败关闭，不放行任何普通命令。"""
    if not t.get("scope") or t.get("box_scope") or t.get("scope_profile") == "default": return list(ag.PI_ORDER)
    try:
        with open(t["scope"]) as f: sc = json.load(f)
        return ag.pi_launch_tools(sc)
    except (OSError, ValueError): return ["bash"]   # 范围读不出、形状不对：只给服务通道（钩子读到同样的范围也是什么都不放）

def pi_command(self, tk, t, prompt, resume, fork, box):
    """沙箱里跑 pi --mode json。提示走标准输入，不进命令行。同一个 --session-id：有就接着，没有就新开。"""
    if not box: raise RuntimeError(T('{0} 只在沙箱里跑，沙箱没搭成', self.label))
    os.makedirs(os.path.dirname(self.hook_log(tk, t)), exist_ok=True)
    tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
    h = self.home(tk, t)
    return box + ["env", f"HOME={h}"] + self._cmd(os.path.join(h, "agent"), os.path.join(h, "sessions"), t["session_id"], self.model(t), t.get("effort") or "", self.launch_tools(t)), prompt

def pi_chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log):
    """主控的一轮：不进沙箱（跟 agy 一样靠护栏），配置和会话放在钩子日志旁边（实例目录里，智能体改不了）。"""
    import uuid
    base = hook_log[:-4] + ".pi"
    ad, ss = self._agent_dir(tk, os.path.join(base, "agent"), rules_file), os.path.join(base, "sessions")
    os.makedirs(ss, mode=0o700, exist_ok=True); tk.fsio.write(hook_log, "")
    return self._cmd(ad, ss, conv or str(uuid.uuid4()), model or self.conf["model"], effort), prompt, ""

def pi_chat_env(self, model, hook_log): return self._env(hook_log, [], [hook_log[:-4] + ".pi"])

def pi_chat_stream(self, model, hook_log, max_requests): return ag.PiStream(model or self.conf["model"], hook_log, max_requests)

def pi_stream(self, tk, t): return ag.PiStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))

def pi_usage(self, tk): return ag._usage(self, note=T('Pi 用的是第三方模型，按 token 付费给提供方，没有额度窗口可查'))

class PiStream:
    """pi --mode json 的事件 → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过护栏、超了请求上限、模型报错。"""
    quiet, noise = True, '"type":"message_update"'   # 逐字的增量不进日志
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.last, self.trouble, self.err, self.requests = "", "", "", "", 0
        self.usage = {"input": 0, "cached": 0, "output": 0}
        self.stream_open = False

    def feed(self, o):
        if not isinstance(o, dict): return []
        typ, out = o.get("type"), []
        if typ == "session":
            self.sid = o.get("id") or self.sid
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        elif typ == "message_start" and (o.get("message") or {}).get("role") == "assistant":
            self.stream_open = False   # 下一段文字是新的一条助手消息：第一个增量重新开 partial
        elif typ == "message_update":
            a = o.get("assistantMessageEvent") or {}
            if a.get("type") == "text_delta" and (a.get("delta") or ""):
                out += ag._claude_stream_text(a.get("delta") or "", not self.stream_open)
                self.stream_open = True
        elif typ == "message_end" and (o.get("message") or {}).get("role") == "assistant":
            self.stream_open = False
            m = o["message"]
            got = f"{m.get('provider')}/{m.get('model')}"
            if self.model not in (got, m.get("model")): self.trouble = T('要的模型是 {0}，实际用了 {1}', self.model, got)
            self.err = T('Pi 报错：{0}', str(m.get('errorMessage') or m.get('stopReason'))[:200]) if m.get("stopReason") in ("error", "aborted") else ""   # Pi 自己会重试：到收尾还是错才算
            self.requests += 1
            if self.requests > self.max: self.trouble, self.trouble_kind = T('模型请求超过 {0} 次', self.max), 'agent'
            u = m.get("usage") or {}
            for k, n in (("input", "input"), ("cached", "cacheRead"), ("output", "output")): self.usage[k] += u.get(n) or 0
            blocks = []
            for b in m.get("content") or []:
                if b.get("type") == "text" and (b.get("text") or "").strip(): blocks.append({"type": "text", "text": b["text"]})
                elif b.get("type") == "toolCall":   # 翻成 Claude 的工具名：服务按 Bash 的 command 认办事命令
                    a = b.get("arguments") or {}
                    a = {("file_path" if k == "path" else k): v for k, v in a.items()} if isinstance(a, dict) else {}
                    blocks.append({"type": "tool_use", "id": b.get("id"), "name": ag.PI_TOOLS.get(b.get("name"), b.get("name")), "input": a})
            txt = "".join(b["text"] for b in blocks if b["type"] == "text")
            if txt: self.last = txt
            out.append({"type": "assistant", "parent_tool_use_id": None,
                        "message": {"content": blocks, "usage": {"input_tokens": u.get("input") or 0, "cache_read_input_tokens": u.get("cacheRead") or 0}}})
        elif typ == "tool_execution_end":
            cid = str(o.get("toolCallId"))
            out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": cid}]}})
            seen = ag._hooked_ids(self.hook_log, "PI")
            if not o.get("isError") and seen.get(cid) != "ok":
                self.trouble = T('护栏钩子没管到这一步（{0}）', o.get('toolName')) if seen else T('护栏钩子一次都没触发')
        elif typ == "agent_settled":
            if o.get("aborted") or self.err: self.trouble = self.trouble or self.err or T('Pi 中途停了')
            elif not self.trouble:
                out.append({"type": "result", "result": self.last, "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": self.usage["input"]}]}, "agent_usage": dict(self.usage, requests=self.requests)})
        return out
