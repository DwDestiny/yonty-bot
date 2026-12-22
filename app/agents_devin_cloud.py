"""Devin 云端/任务模式适配与事件流解析（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。

Cognition 的 Devin CLI（devin acp，主人自己登录的 Devin 账号）。本机跑，不进 bwrap（要它自己的登录目录），跟 agy 一样靠钩子：
- 每轮服务写一份 Devin 配置（XDG_CONFIG_HOME 指过去，--config 指它）：不导入 Claude、Cursor 等别家配置和 MCP，不开子智能体，守则写成全局规则；
  PreToolUse 钩子交给实例护栏。Devin 的钩子出错、超时是放行（官方文档），所以钩子入口自己兜住一切错按拦下（exit 2），
  并且按调用号核对每一个跑完的工具调用都经过了钩子，有一个没经过就停、换 Claude。2026-12-04 本机实测：exec、read、edit、write 都先过钩子，钩子拦下的不执行。
- 服务按沙箱智能体走（boxed：独立 clone、验证在沙箱里跑、服务替它推分支、失败换 Claude）。
- 模型写 devin models list 里的名字，思考档和速度写在名字里（swe-2-1-max、swe-2-1-high-lightning）。ACP 把它拆成 model、thought_level、speed 三个会话选项：
  开会话后核对系列、思考档、速度都对得上才发提示（速度是防花钱的：要 standard 实际 ultrafast 必须停）；接着原来的会话时三个选项分开设（devin_acp）。
- 成员的线接着同一段会话（session/load，cont）。Devin 的日志（stderr）写进任务目录的 devin-stderr.log，不进任务流。
- 云端会话（devin acp --cloud，成员或 tasks.agents.devin 的 cloud 配置，默认关）：开工时 tasks_cloud.dcloud_start 定，只有主人列进名单的 GitHub 仓库能上云；
  云端机器自己从 GitHub 克隆、不过本机的钩子；结果是分支，服务拉回本机沙箱复验再收尾。每次显式设 platform、devin_version、repos 并核对，极速和免费档不开工。
配置：bin、model、tools（额外放行的 Devin 工具名）、read/write（服务验证沙箱的目录）、env、max_min、max_requests。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

__all__ = ('cloud_find', 'cloud_status', 'cloud_gpu', 'cloud_acu', 'cloud_repos', 'cloud_names', 'cloud_redact', 'cloud_scrub', 'cloud_check', 'devin_split', 'devin_values', 'devin_options', 'devin_want', 'devin_check', 'devin_init', 'devin_foreign', 'devin_tips', 'devin_bin', 'devin_ready', 'devin_probe_models', 'devin_model', 'devin_hook_log', 'devin_cfg_dir', 'devin_err_log', 'devin_reads', 'devin_binds', 'devin__env', 'devin_env', 'devin__cmd', 'devin_command', 'devin_chat', 'devin_zero_chat', 'devin_chat_env', 'devin_zero_env', 'devin_chat_stream', 'devin_stream', 'devin_usage', 'DevinStream')
__const__ = ('DEVIN_TOOLS', 'DEVIN_THOUGHTS', 'DEVIN_IMPORTS', 'CLOUD_PLATFORMS', 'CLOUD_DENY', 'CLOUD_SENDER', 'CLOUD_NAME_KEYS', '_MAIL_RE')

DEVIN_TOOLS = ag.permcaps.native_tool_map("devin")

if "find_file_by_name" in DEVIN_TOOLS: DEVIN_TOOLS["glob"] = DEVIN_TOOLS["find_file_by_name"]

DEVIN_THOUGHTS = ("low", "medium", "high", "xhigh", "max")

DEVIN_IMPORTS = ("cursor", "windsurf", "claude", "copilot", "codex", "kiro", "opencode", "zed", "cloud")

CLOUD_PLATFORMS = ("linux", "macos", "windows")

CLOUD_DENY = re.compile(r"lightning|free", re.I)   # 极速档要花钱；免费档官方不让服务开的会话用（发提示时被拒 -32001，而且那一轮按额度计）

CLOUD_SENDER = ("sender", "initiator", "createdBy", "created_by", "userInfo", "user_info", "email", "userEmail", "user_email", "emailAddress")   # 事件 _meta 里带发起人姓名邮箱的字段

CLOUD_NAME_KEYS = ("name", "displayName", "display_name", "fullName", "full_name", "firstName", "first_name", "lastName", "last_name", "login", "username")

_MAIL_RE = re.compile(r"(?:(?<![A-Za-z0-9_.+-])[A-Za-z0-9_.+-]+|(?<![\w.+-])[\w.+-]*[^\W\x00-\x7f])@(?:[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+(?![A-Za-z0-9_])|[\w-]+(?:\.[\w-]+)+)")   # 紧挨 @ 的是英文就只认那段英文（左边的汉字是正文）；紧挨 @ 的是汉字（张三@qq.com）整段算账户名

def cloud_find(obj, key):
    """在嵌套的事件里找第一个叫 key 的字段。"""
    if isinstance(obj, dict):
        if key in obj: return obj[key]
        for v in obj.values():
            r = ag.cloud_find(v, key)
            if r is not None: return r
    elif isinstance(obj, list):
        for v in obj:
            r = ag.cloud_find(v, key)
            if r is not None: return r
    return None

def cloud_status(u):
    """status_update 事件里的状态（statusEnum：blocked 是 Devin 做完在等人）；不是状态事件返回空串。"""
    v = ag.cloud_find(u, "statusEnum") if isinstance(u, dict) and (u.get("sessionUpdate") == "status_update" or "statusEnum" in json.dumps(u)) else None
    return v if isinstance(v, str) else ""

def cloud_gpu(u):
    """申请显卡等设备的 permission_request 事件（permissionType: session_devices）：返回会话链接（空串也算有），不是这种事件返回 None。"""
    if not isinstance(u, dict) or ag.cloud_find(u, "permissionType") != "session_devices": return None
    v = ag.cloud_find(u, "cognition.ai/url")
    return v if isinstance(v, str) else ""

def cloud_acu(u):
    """事件里的累计用量（cognition.ai/acuAmount、cognition.ai/overageDollars）：没有返回空 dict。事件名叫 acu_consumption_at_last_user_interaction，按累计值记（取最大，不相加）。"""
    out = {}
    for src, dst in (("cognition.ai/acuAmount", "acu"), ("cognition.ai/overageDollars", "overage")):
        v = ag.cloud_find(u, src)
        if isinstance(v, (int, float)) and not isinstance(v, bool): out[dst] = float(v)
    return out

def cloud_repos(v):
    """repos 选项的当前值（可能是字符串、列表或空）→ 仓库名列表。"""
    if v in (None, ""): return []
    if isinstance(v, str): return [x for x in re.split(r"[,\s]+", v) if x]
    if isinstance(v, list): return [str(x) for x in v if x]
    return [str(v)]

def cloud_names(obj, out):
    """事件里发起人的姓名收进 out，后面日志里再出现也要去掉。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ag.CLOUD_SENDER and isinstance(v, dict):
                for kk, vv in v.items():
                    if kk in ag.CLOUD_NAME_KEYS and isinstance(vv, str) and len(vv.strip()) >= 2: out.add(vv.strip())
            ag.cloud_names(v, out)
    elif isinstance(obj, list):
        for v in obj: ag.cloud_names(v, out)

def cloud_redact(s, names=()):
    """文字里的邮箱和已知的发起人姓名换成 ***。"""
    s = ag._MAIL_RE.sub("***", s)
    for n in sorted(names, key=len, reverse=True):
        s = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])", "***", s) if n.isascii() else s.replace(n, "***")
    return s

def cloud_scrub(obj, names=()):
    """云端事件落日志前去掉发起人的姓名邮箱：带这些名字的字段整个删，文字里的邮箱和已知姓名换掉。"""
    if isinstance(obj, dict): return {k: ag.cloud_scrub(v, names) for k, v in obj.items() if k not in ag.CLOUD_SENDER}
    if isinstance(obj, list): return [ag.cloud_scrub(v, names) for v in obj]
    if isinstance(obj, str): return ag.cloud_redact(obj, names)
    return obj

def cloud_check(want, got):
    """开完云端会话后核对 platform、devin_version、repos 三个选项的当前值和要的一致（每次都显式设，不靠默认）。want：{platform, version, repos}；
    got：{platform, devin_version, repos, versions}。返回问题说明，对上了返回空串。极速（lightning）和免费（free）档不开工：前者花钱，后者官方不让服务开的会话用。"""
    ver, plat = want.get("version") or "", want.get("platform") or ""
    if not ver or ag.CLOUD_DENY.search(ver): return T('云端的档 {0} 是极速或免费档，不开工（极速要花钱，免费档官方不让服务开的会话用）', ver or T('没写'))
    cur = got.get("devin_version")
    if cur and ag.CLOUD_DENY.search(str(cur)): return T('云端实际用的档是 {0}（极速或免费档），不发提示', cur)
    if got.get("versions") and ver not in got["versions"]: return T('配置的云端档 {0} 不在 Devin 的 devin_version 选项里，不开工，请对照 Devin 后台改配置', ver)
    if cur != ver: return T('要的云端档是 {0}，实际是 {1}', ver, cur or T('认不出'))
    if got.get("platform") != plat: return T('要的云端平台是 {0}，实际是 {1}', plat, got.get('platform') or T('认不出'))
    w, g = sorted(x.lower() for x in want.get("repos") or []), sorted(x.lower() for x in ag.cloud_repos(got.get("repos")))
    if g != w: return T('要的云端仓库是 {0}，实际是 {1}（只有主人列进名单的仓库能上云）', T('、').join(w) or T('空'), T('、').join(g) or T('空'))
    return ""

def devin_split(name):
    """配置里的 Devin 模型名（devin models list 的写法）→ (系列, 思考档或空串, 速度)。名字带 -lightning 是 ultrafast（收费），不带是 standard；
    系列是去掉结尾的 -lightning 和思考档后缀剩下的。ACP 把模型拆成 model、thought_level、speed 三个会话选项，model 选项每个系列只有一个值（swe-2-1-medium），
    所以拿它比较前也要同样去掉思考档后缀。"""
    n, speed = str(name or ""), "standard"
    if n.endswith("-lightning"): n, speed = n[:-len("-lightning")], "ultrafast"
    head, _, tail = n.rpartition("-")
    return (head, tail, speed) if head and tail in ag.DEVIN_THOUGHTS else (n, "", speed)

def devin_values(options):
    """ACP 选项的取值列表摊平成字符串列表：可能是 {value} 的列表，也可能按组嵌套（{group, options}）。认不出的跳过。"""
    out = []
    for x in options or []:
        if isinstance(x, dict) and isinstance(x.get("options"), list): out += ag.devin_values(x["options"])
        elif isinstance(x, dict) and isinstance(x.get("value"), str): out.append(x["value"])
        elif isinstance(x, str): out.append(x)
    return out

def devin_options(res):
    """session/new、session/load、session/set_config_option 的返回里的 configOptions → {选项名: 当前值}，和 {选项名: 可选值列表}。"""
    cur, vals = {}, {}
    for x in (res or {}).get("configOptions") or []:
        if isinstance(x, dict) and x.get("id"): cur[x["id"]] = x.get("currentValue"); vals[x["id"]] = ag.devin_values(x.get("options"))
    return cur, vals

def devin_want(name, models):
    """要的三个选项值 {model, thought_level, speed}。model 是 model 选项里同系列的那个值，找不到是 None；名字没写思考档的 thought_level 是 None（不管它）。"""
    fam, th, sp = ag.devin_split(name)
    return {"model": next((v for v in models or [] if ag.devin_split(v)[0] == fam), None), "thought_level": th or None, "speed": sp}

def devin_check(name, got):
    """开完会话后核对实际用的模型：系列相同、思考档相同、速度相同。got 是 {model, thought_level, speed, models}（当前值和 model 选项的全部值）。
    返回问题说明，对上了返回空串。速度是防花钱的：要 standard 实际 ultrafast 必须停；选项里没有 speed 时，只有要 ultrafast 才算认不出。"""
    fam, th, sp = ag.devin_split(name)
    models, cur = got.get("models") or [], got.get("model")
    if models and fam not in {ag.devin_split(v)[0] for v in models}:
        return T('配置的模型 {0}（系列 {1}）不在 Devin 的模型选项里（有 {2}），不开工，请对照 devin models list 改配置', name, fam, T('、').join(models)[:200])
    if ag.devin_split(cur or "")[0] != fam: return T('要的模型是 {0}，实际用了 {1}', name, cur or T('认不出的模型'))
    if th and got.get("thought_level") != th: return T('要的思考档是 {0}，实际是 {1}（模型 {2}）', th, got.get('thought_level') or T('认不出'), name)
    spd = got.get("speed")
    if spd is None and sp == "standard": return ""
    if spd != sp: return T('要的速度是 {0}，实际是 {1}（ultrafast 要花钱，不开工）', sp, spd or T('认不出'))
    return ""

def devin_init(self, conf=None): self.conf, self.refused = conf or {}, ""

def devin_foreign(ws):
    """ws 本身和往上到仓库根的 .devin 目录：(命中的路径, git 错误)。仓库自带的 Devin 配置会照样加载，钩子不过护栏。
    非仓库工作区自己的 .devin 也照拦；再往上取不到仓库根时不扫，git 自己出错由调用方拒绝开工并说清。"""
    ws = os.path.realpath(ws)
    own = os.path.join(ws, ".devin")
    if os.path.lexists(own): return own, ""
    top, err = ag.repo_root(ws)
    if err or not top: return "", err
    d = ws
    while True:
        if os.path.lexists(os.path.join(d, ".devin")): return os.path.join(d, ".devin"), ""
        if d == top or not d.startswith(top + os.sep): return "", ""
        d = os.path.dirname(d)

def devin_tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

def devin_bin(self): return os.path.realpath(os.path.expanduser(ag._pinned(self) or ag.live_bin("devin") or self.conf.get("bin") or ag._which_secure("devin") or "/nonexistent/devin"))

def devin_ready(self): return bool(self.conf.get("model")) and os.access(self.bin(), os.X_OK) and bool(shutil.which("bwrap"))

def devin_probe_models(self):
    """Devin 的自动发现：devin auth status 判登录（agents.auth_verdict：JSON 优先、文本兜底，真机是首行 Logged in）才列模型；模型清单解析 devin models list。
    auth status 的输出认不出时 login 记 None、带上 login_unknown：原因说“看不出登录状态”，不说“没登录”；
    程序起不来、没答成就报错退出时带上 cannot_start：原因说“devin 起不来：…”，不并成看不出。"""
    login, text, failed = ag.auth_probe([self.bin(), "auth", "status"])
    if login is not True:
        return {"ok": False, "login": login, "login_unknown": login is None and not failed, "cannot_start": bool(failed), "models": [], "efforts": list(ag.DEVIN_THOUGHTS),
                "error": failed or (ag._tail(text) if login is None else "")}
    argv = [self.bin(), "models", "list"]
    rc, out, tail, truncated, no_start = ag._cli_meta(argv)
    if rc: return {"ok": False, "login": True, "models": [], "efforts": list(ag.DEVIN_THOUGHTS), "error": ag._run_failed(argv, tail, no_start)}
    rows, dropped = ag._parse_devin_models(out)
    return {"ok": True, "login": True, "models": rows, "dropped": dropped, "truncated": truncated, "efforts": list(ag.DEVIN_THOUGHTS), "error": ""}

def devin_model(self, t=None): return (t or {}).get("model") or self.conf["model"]

def devin_hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "devin-hooks.log")

def devin_cfg_dir(self, tk, t): return os.path.join(tk.tdir(t["id"]), "devin-cfg")

def devin_err_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "devin-stderr.log")

def devin_reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

def devin_binds(self, tk, t):
    a = []
    for p in self.conf.get("write") or []:
        p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
    return a

def devin__env(self, hook_log, cfg, deny):
    e = {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_DEVIN_DENY": ",".join(deny),
         "DEVIN_PERMISSION_MODE": "accept-edits"}
    return dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})

def devin_env(self, tk, t):
    g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
    n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
    deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
    return dict(self._env(self.hook_log(tk, t), self.cfg_dir(tk, t), deny), GIT_AUTHOR_NAME=n, GIT_AUTHOR_EMAIL=m, GIT_COMMITTER_NAME=n, GIT_COMMITTER_EMAIL=m)

def devin__cmd(self, cfg, model, conv, err, review=False, cloud=None, cwd=""):
    """cfg 是这一轮的 config.json；它所在目录的上一级给 devin 进程当 XDG_CONFIG_HOME（只给它，服务的 git、gh 不受影响）。err 是存 Devin 日志的文件。
    review：评审角色用官方的只读评审智能体（--agent-type review）。cloud：云端会话要的 {platform, version, repos}，cwd 给云端会话当工作目录（空目录，本机的东西不往上带）。"""
    return [sys.executable, os.path.abspath(ag.__file__), "devin-acp", "--bin", self.bin(), "--model", model, "--config", cfg,
            "--xdg", os.path.dirname(os.path.dirname(cfg)), "--stderr", err] + (["--session", conv] if conv else []) + (["--agent-type", "review"] if review else []) \
        + (["--cloud", "--platform", cloud["platform"], "--cversion", cloud["version"], "--repos", ",".join(cloud["repos"]), "--cwd", cwd] if cloud else [])

def devin_command(self, tk, t, prompt, resume, fork, box):
    """不套 bwrap（box 只给服务自己的验证和 git 用）。提示走标准输入。"""
    tk.fsio.write(self.hook_log(tk, t), "")
    dc = t.get("dcloud") or None   # 云端会话（规格 9.1）：开工时 tasks_cloud.dcloud_start 定的，定了就一直是云端
    conv = t["session_id"] if resume else (fork or "")
    if dc:
        if dc.get("error"): self.refused = dc["error"]; return [sys.executable, "-c", ""], ""
        cwd = os.path.join(tk.tdir(t["id"]), "devin-cloud-cwd"); os.makedirs(cwd, exist_ok=True)   # 云端会话的工作目录给一个空的
        cf = ag.devin_config(tk, self.cfg_dir(tk, t), self.model(t), "")   # 实例守则不写进云端会话能读到的配置里
        return self._cmd(cf, self.model(t), conv, self.err_log(tk, t), cloud=dc, cwd=cwd), prompt
    f, ferr = self.foreign(t["worktree"])
    self.refused = (ag.tr("agents.git_error.devin_command", getattr(tk, "LANG", "zh"), error=ferr) if ferr else
                    T('仓库里有不是服务写的 Devin 配置（{0}），它的钩子不过护栏，不起 Devin', os.path.relpath(f, t['worktree'])) if f else "")
    if self.refused: return [sys.executable, "-c", ""], ""
    cf = ag.devin_config(tk, self.cfg_dir(tk, t), self.model(t), tk.rules_for_task(t))
    return self._cmd(cf, self.model(t), conv, self.err_log(tk, t), review=t.get("role") == "评审"), prompt

def devin_chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log):
    f, ferr = self.foreign(ws)
    if ferr: return None, "", ag.tr("agents.git_error.devin_chat", getattr(tk, "LANG", "zh"), error=ferr)
    if f: return None, "", T('工作区里有不是服务写的 Devin 配置（{0}），它的钩子不过护栏，不起 Devin', f)
    os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")
    cf = ag.devin_config(tk, hook_log[:-4] + ".devin", model or self.conf["model"], rules_file)
    return self._cmd(cf, model or self.conf["model"], conv, hook_log[:-4] + ".devin-stderr.log"), prompt, ""

def devin_zero_chat(self, tk, ws, prompt, model, effort, rules_file, hook_log, schema=None):
    """零工具单轮：一次性、不续会话，命令和配置跟对话轮一样；工具调用全部由钩子拒绝（zero_env 的 YB_ZERO_TOOLS），
    权限请求也一律答拒绝，所以什么都执行不了。schema 是旁听、验收判断要的结构化输出：Devin 没有 structured_output 能力，这两个用途选不到它，这里用不上。"""
    return self.chat(tk, ws, prompt, "", model, effort, rules_file, hook_log)

def devin_chat_env(self, model, hook_log): return self._env(hook_log, hook_log[:-4] + ".devin", [])   # XDG 由小客户端只给 devin 进程

def devin_zero_env(self, model, hook_log):
    """零工具单轮的环境：Devin 的钩子进程和小客户端（devin-acp）都继承它，看到 YB_ZERO_TOOLS 就把每一个工具调用、每一个权限请求都回拒绝。"""
    return dict(self.chat_env(model, hook_log), YB_ZERO_TOOLS="1")

def devin_chat_stream(self, model, hook_log, max_requests): return ag.DevinStream(model or self.conf["model"], hook_log, max_requests)

def devin_stream(self, tk, t):
    dc = t.get("dcloud") or None
    st = ag.DevinStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)), cloud=dc)
    st.trouble = self.refused
    return st

def devin_usage(self, tk):
    if ag.is_blocked_harness(self.name, tk, self.conf):   # 本机策略禁用：不跑 devin auth status
        return ag._usage(self, note=ag.tr("agents.policy_blocked", getattr(tk, "LANG", "zh"), name=self.name))
    try: r = subprocess.run([self.bin(), "auth", "status"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        ag.log.exception("devin auth status probe failed")
        return ag._usage(self, note=ag.tr("agents.usage_crashed", getattr(tk, "LANG", "zh"), cmd="devin auth status", label=self.label))
    plan = next((l.split(":", 1)[1].strip() for l in r.stdout.splitlines() if l.strip().startswith("Plan:")), "")
    return ag._usage(self, note=(T('套餐 {0}；', plan) if plan else "") + T('Devin 没有查剩余额度的命令，额度按天、按周算（官方文档）。本机的免费模型不扣额度；云端会话（成员配了 cloud）按动作和机器时间扣套餐额度，Windows 多约 9%，带显卡的收尾后 30 分钟才休眠，照样计时'))

class DevinStream:
    """devin-acp 小客户端出的事件 → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过护栏、工具调用太多、Devin 报错。"""
    quiet = False
    def __init__(self, model, hook_log, max_requests, cloud=None):
        self.model, self.hook_log, self.max, self.cloud = model, hook_log, max_requests, cloud   # cloud：云端会话要的 {platform, version, repos}，没有是本机
        self.sid, self.buf, self.last, self.trouble, self.tools = "", "", "", "", 0
        self.stream_open = False
        self.notes, self.cloud_use, self.overage_told = [], {}, False   # notes：要告诉主人的话（申请显卡要点同意、用了按需额度），run 循环取走；cloud_use：云端累计用量（acu、overage）
        self.spent = {}   # 这一轮已经花掉的用量。出了问题（trouble）没有 result 事件时也留着，服务照样记进任务的累计

    @property
    def requests(self):
        """这一轮见过的模型回应，服务按“一次都没有”判没起来（tasks_run.unfinished_why）。Devin 的事件里没有单独的模型请求：出过文字、调过工具都算模型答过话。"""
        return self.tools + int(bool(self.buf or self.last))

    def _flush(self):
        self.stream_open = False
        if not self.buf.strip(): self.buf = ""; return []
        self.last, self.buf = self.buf, ""
        return [{"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "text", "text": self.last}]}}]

    def feed(self, o):
        if not isinstance(o, dict): return []
        ev, out = o.get("ev"), []
        if ev == "init":
            self.sid = o.get("sid") or ""
            if self.cloud: self.trouble = self.trouble or ag.cloud_check(self.cloud, o.get("cloud") or {})
            else: self.trouble = self.trouble or ag.devin_check(self.model, {"model": o.get("model"), "thought_level": o.get("thought_level"), "speed": o.get("speed"), "models": o.get("models")})
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
        elif ev == "text":
            delta = o.get("text") or ""
            if delta:
                out += ag._claude_stream_text(delta, not self.stream_open)
                self.stream_open = True
                self.buf += delta
        elif ev == "tool":
            out += self._flush(); self.tools += 1
            if self.tools > self.max: self.trouble = T('工具调用超过 {0} 次', self.max)
            out.append({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                {"type": "tool_use", "id": o.get("id"), "name": ag.DEVIN_TOOLS.get(o.get("name"), o.get("name")), "input": o.get("input") or {}}]}})
        elif ev == "tool_done":
            out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": o.get("id")}]}})
            seen = {} if self.cloud else ag._hooked_ids(self.hook_log, "DEVIN")   # 云端的工具在云端机器上跑，不过本机的钩子，没有钩子账可核
            if not self.cloud and o.get("status") == "completed" and seen.get(str(o.get("id"))) != "ok":
                self.trouble = T('护栏钩子没管到这一步') if seen else T('护栏钩子一次都没触发')
        elif ev == "error": self.trouble = T('Devin 报错：{0}', o.get('msg'))
        elif ev == "gpu":
            link = o.get("url") or ""
            self.notes.append({"owner": True, "text": T('云端 Devin 申请了显卡（T4），要你在 Devin 的网页或 App 里点同意，同意后机器重启，服务会自己接上') + (f"：{link}" if link else T('，会话链接没拿到，去 Devin 网页的会话列表里找')) + T('。不点同意这个任务就一直等着。')})
        elif ev == "result":
            out += self._flush()
            cu = o.get("cloud_use") or {}
            if cu:
                self.cloud_use = cu
                if (cu.get("overage") or 0) > 0 and not self.overage_told:
                    self.overage_told = True
                    self.notes.append({"owner": True, "text": T('云端 Devin 用到了按需额度：已累计 {0} 美元（套餐额度之外要付费），先看看要不要停。', f"{cu['overage']:.2f}")})
            u = o.get("usage") or {}
            au = self.spent = {"input": u.get("inputTokens") or 0, "cached": u.get("cachedReadTokens") or 0, "output": u.get("outputTokens") or 0, "requests": self.tools}
            if o.get("stop") not in ("end_turn", "max_tokens", "max_turn_requests") + (("blocked",) if self.cloud else ()): self.trouble = self.trouble or T('Devin 没正常结束（{0}）', o.get('stop'))
            elif not self.trouble:
                out.append({"type": "result", "result": self.last, "session_id": self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": au["input"]}]}, "agent_usage": au})
        return out
