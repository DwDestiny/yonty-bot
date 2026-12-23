"""MCP / 工具环境与外部连接配置。

Input:  智能体、钩子和 MCP 配置
Output: 工具环境检查和命令拼组函数
Pos:    tasks.py 的工具环境部件。只放代码不放状态：全局名字都经 tk.X 现取，tasks.py 按 __all__ 绑回
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import bisect, copy, difflib, errno, gzip, hashlib, json, logging, math, os, re, secrets, subprocess, sys, threading, time, uuid, shutil, shlex, platform, signal, stat, fcntl, socket, contextlib, contextvars

import importlib.util, types

tk: object   # tasks.py 加载本模块前放进来

__all__ = ['hook_matcher_hit', 'usable_hook_command', '_hook_shape_problem', 'settings_problem_lines', 'claude_args', 'mcp_args', 'mcp_status',
    'GIT_ENV_PIN', 'hook_env', 'agents_seen_path', 'seen_agent_model', 'note_agent_model']


def hook_matcher_hit(matcher, tool="Bash"):
    """Claude Code 的 matcher：空和 * 全中；纯工具名按 | 拆开精确匹配；其余当正则（大小写敏感、不锚定），坏正则不中。"""
    if matcher in (None, "", "*"): return True
    if not isinstance(matcher, str): return False
    if re.fullmatch(r"[A-Za-z0-9_|]+", matcher): return tool in matcher.split("|")
    try: hit = re.search(matcher, tool) is not None
    except re.error as e: hit = e   # 坏正则在 Claude Code 里本来就不命中：负结果不是出错后的默认值
    return hit is True

def usable_hook_command(h):
    """这组钩子里能在 Bash 工具调用前真跑起来的 shell 命令：类型是 command（没写按 command），命令去空白后非空。"""
    return isinstance(h, dict) and h.get("type", "command") == "command" and isinstance(h.get("command"), str) and bool(h["command"].strip())

def _hook_shape_problem(data):
    """claude-settings.json 里 PreToolUse 这一段的形状错；返回写给主人看的位置。缺钩子不是形状错，按没有可用钩子报。"""
    hooks = data.get("hooks")
    if hooks is not None and not isinstance(hooks, dict): return tk.tr("hooksettings.shape.hooks_object")
    pre = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
    if pre is not None and not isinstance(pre, list): return tk.tr("hooksettings.shape.pre_list")
    for gi, g in enumerate(pre or [], 1):
        if not isinstance(g, dict): return tk.tr("hooksettings.shape.group_object", group=gi)
        if g.get("matcher") is not None and not isinstance(g.get("matcher"), str): return tk.tr("hooksettings.shape.matcher_string", group=gi)
        hs = g.get("hooks")
        if hs is not None and not isinstance(hs, list): return tk.tr("hooksettings.shape.group_hooks_list", group=gi)
        for hi, h in enumerate(hs or [], 1):
            if not isinstance(h, dict): return tk.tr("hooksettings.shape.hook_object", group=gi, index=hi)
            if "type" in h and not isinstance(h.get("type"), str): return tk.tr("hooksettings.shape.hook_type_string", group=gi, index=hi)
            if "command" in h and h.get("command") is not None and not isinstance(h.get("command"), str):
                return tk.tr("hooksettings.shape.hook_command_string", group=gi, index=hi)
    return ""

def settings_problem_lines(path=tk.SETTINGS):
    """实例 claude-settings.json 能不能作为验证护栏用。有问题返回一条用户可见写法：哪个文件、影响、怎么修。"""
    try:
        with open(path, encoding="utf-8") as f: text = f.read()
    except FileNotFoundError: problem = tk.tr("hooksettings.problem.missing")
    except (OSError, UnicodeDecodeError) as e: problem = tk.tr("hooksettings.problem.unreadable", error=e)
    else:
        if not text.strip(): problem = tk.tr("hooksettings.problem.empty")
        else:
            try: data = json.loads(text)
            except (json.JSONDecodeError, RecursionError) as e: problem = tk.tr("hooksettings.problem.bad_json", error=e)
            else:
                if not isinstance(data, dict): problem = tk.tr("hooksettings.problem.bad_shape")
                elif shape := tk._hook_shape_problem(data): problem = tk.tr("hooksettings.problem.shape", error=shape)
                else:
                    hooks = data.get("hooks")
                    pre = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
                    wired = any(tk.hook_matcher_hit(g.get("matcher")) and any(tk.usable_hook_command(h) for h in (g.get("hooks") or [])) for g in pre or [])
                    if not wired: problem = tk.tr("hooksettings.problem.no_pre")
                    else: return []
    return [tk.tr("hooksettings.line", path=path, problem=problem)]

def claude_args(rules=None):
    cmd = ["claude", "-p", "--permission-mode", tk.CFG.get("permission_mode", "auto"),
           "--append-system-prompt-file", rules or tk.RULES, "--settings", tk.SETTINGS,
           # 把 cwd、环境、git 状态挪出系统提示，系统提示前缀才能跨会话命中缓存
           "--exclude-dynamic-system-prompt-sections"]
    for d in tk.CFG.get("add_dirs", []): cmd += ["--add-dir", tk.X(d)]
    return cmd + tk.mcp_args()

# ---------- MCP：照用户级配置挂，等连上再开工 ----------
# 实测（2026-11-22，CLI 2.1.330）：-p 不等 MCP 连上就发第一个请求，慢一点的服务器那一刻还是 pending，工具列表少几个，
# 前缀就变了，约 18k token 要重写（5 个会话里 2 个）。MCP_CONNECTION_NONBLOCKING=0 让 CLI 先等连接（5/5 命中，多等 0–3 秒）。
# 连不上的服务器每次都是 failed，前缀照样稳定，只是每轮多等到它超时；这类服务器别挂成 MCP，改用命令行（如 mcporter）按需调。
def mcp_args():
    return ["--strict-mcp-config"] if tk.CFG.get("disable_mcp") else []   # disable_mcp: true 一个都不挂

def mcp_status(init):
    """init 事件里的 MCP 服务器状态：{名字: connected/pending/failed...}。"""
    return {s.get("name"): s.get("status") for s in (init.get("mcp_servers") or [])}

# 任务和会话里的 git：系统/全局配置不进来的，分页器、编辑器、凭据提问都钉死；实例自己的 core.hooksPath 仍经 GIT_CONFIG_* 注入（secfix A）。
GIT_ENV_PIN = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_COUNT": "0", "GIT_PAGER": "cat",
               "GIT_EDITOR": "true", "GIT_SEQUENCE_EDITOR": "true", "GIT_ASKPASS": "/bin/false",
               "GIT_TERMINAL_PROMPT": "0"}

def hook_env(owner, private, chat_id, channel=tk.DEFAULT_CHANNEL, task_id=None):
    env = dict(os.environ, FCB="1", FCB_CONFIG=tk.CFG_PATH, FCB_OWNER="1" if owner else "0",
               FCB_PRIVATE="1" if private else "0", FCB_CHAT_ID=chat_id, FCB_CHANNEL=channel)
    env.update(tk.GIT_ENV_PIN)
    if not private:   # 非主人私聊：不读不写自动记忆
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    gh = tk.GIT_HOOKS + ("-owner" if owner else "")
    if os.path.isdir(gh):
        # git 钩子换成实例的：pre-push 查新增内容里的密钥，非主人的（hooks/git）还只放行 bot/ 分支，其余转给仓库原来的钩子
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=gh)
    if task_id is not None:
        env["FCB_TASK_ID"] = str(task_id)
    else:
        env["TZ"] = tk.tz.name(tk.CFG)   # 主控说的时间是人的时间；任务不设，免得改了项目测试的时区
    env["MCP_CONNECTION_NONBLOCKING"] = "0"   # 等 MCP 连上再发第一个请求，工具列表才稳定（见上面 MCP 一节）
    return env

def agents_seen_path(): return os.path.join(tk.ROOT, "state", "agents-seen.json")

def seen_agent_model(name):
    """这个智能体的 CLI 自报过的实际模型名；没记过、文件坏了都是空串。"""
    try:
        with open(tk.agents_seen_path(), encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): return ""
    v = d.get(name) if isinstance(d, dict) else ""
    if isinstance(v, dict): v = v.get("model")
    return str(v or "")

def note_agent_model(name, model):
    """stream-json 的 init 自报了实际模型就记下来，给 /model 显示。记不上只是少一行展示，不能影响这一轮。"""
    name, model = str(name or "").strip(), str(model or "").strip()[:120]
    if not name or not model: return
    try:
        p = tk.agents_seen_path()
        with tk._Lock(p + ".lock"):
            try:
                with open(p, encoding="utf-8") as f: d = json.load(f)
            except (OSError, ValueError): d = {}
            d = d if isinstance(d, dict) else {}
            if d.get(name) == model: return
            d[name] = model
            tk.fsio.write_json(p, d, 1)
    except Exception:
        pass
