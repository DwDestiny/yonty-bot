"""每天检查自己和工具有没有新版；工具的补丁版空闲时自动装，其余问主人（#10）。
Yonty Bot 自己的新版缺省只提醒，updates.auto_patch 开了才自动升。

Input:  bridge 的服务线程每分钟调 tick()；主人私聊的 /updates；/status 里读一行；官方 npm 源、GitHub、源码仓库
        （VERSION、UPGRADE.json、CHANGELOG.md）里写的只读公开地址
Output: 装好的工具、state/updates.json 里的记录（info）、给主人的提醒、决策日志
Pos:    只由服务进程用，没有命令行入口；会话和任务触发不了，也改不了（代码和 state 都锁着）。不碰守则、凭据、登录态。
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, logging, os, re, secrets, shutil, subprocess, sys, tempfile, threading, time, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
F = os.path.join(ROOT, "state", "updates.json")
log = logging.getLogger("bridge")
lock, busy = threading.RLock(), threading.Lock()

def _fsio():
    """同目录 fsio.py。状态写入口按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(ROOT, "fsio.py"))
    key = "yb_fsio_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(ROOT, "fsio.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(ROOT, "fsio.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m

fsio = _fsio()   # state/updates.json 只经它写：随机临时名、O_EXCL、再换上去


def _tzmod():
    """同目录 tz.py。时区模块按真实文件身份（设备号+inode）、文件状态和模块所在的真实目录共享：同一实例只执行一次。"""
    st = os.stat(os.path.join(ROOT, "tz.py"))
    key = "yb_tz_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(os.path.join(ROOT, "tz.py"))))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, os.path.join(ROOT, "tz.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


tzone = _tzmod()


def _i18n():
    """同目录 i18n.py。词表按自己所在目录认实例（读 config.json）：同一个真实文件（设备号+inode）、同一文件状态、在同一个真实目录下，在进程里只执行一次；不同实例各一份；实例换语言仍由调用方逐 key 现取。"""
    path = os.path.join(ROOT, "i18n.py")
    st = os.stat(path)
    key = "yb_i18n_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(path)))
    m = sys.modules.get(key)
    if m is None:
        spec = importlib.util.spec_from_file_location(key, path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
    return m


i18n = _i18n()


def inst_cfg():
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f: return json.load(f)

def claude_how():
    """提醒里 Claude Code 有新版时那句怎么办：跟 agent_updates 给写了独立目录装法的家同一句（没任务在跑时自动换，自测过了才换），不另写一套。"""
    return i18n.tr(i18n.language(inst_cfg()), "agents.tick.auto")

REG = "https://registry.npmjs.org"
# 工具清单：名字 -> 怎么装。npm：全局 npm 包，补丁版自动装；claude：独立目录装好、测过才换；其余只提醒
TOOLS = {"lark-cli": {"npm": "@larksuite/cli", "bin": "lark-cli"}, "wecom-cli": {"npm": "@wecom/cli", "bin": "wecom-cli"},
         "mcporter": {"npm": "mcporter", "bin": "mcporter"}, "claude": {"pkg": "@anthropic-ai/claude-code", "bin": "claude"},
         "wecom-sdk": {"dep": "@wecom/aibot-node-sdk", "note": T('随 yonty-bot 的版本走')}, "gh": {"bin": "gh", "note": T('在终端按官方说明装')}}
KEEP = 2   # Claude Code 独立目录留几个版本
BASE = os.path.expanduser("~/.local/share/yonty-bot/claude")   # Claude Code 的各版装进 <这里>/<版本>/：跟 agent_updates.ISO_BASE 同一个共享目录，同一个系统用户下的实例共用一份
shared_hold = None   # bridge 加载后放进来（agent_updates.shared_hold）：共用这个版本目录的实例不止一个就返回 True——清理旧版本一个都不删；没接上（不在服务里）就是查不了，同样不删
pinned_dirs = None   # bridge 加载后放进来（agent_updates.pinned_dirs）：要清理的版本目录里哪些被还没结束的任务钉住——这些跳过，等任务结束了下一次清理再删；返回 None 是查不了，一个都不删
claude_update = None   # bridge 加载后放进来：主人发 /updates up claude 时走 agent_updates.update（装进独立目录、自测、记下试过哪一版），返回 (成没成, 说明)
live_note = None   # bridge 加载后放进来（agent_updates.claude_live）：换上的这一版记进 state/agents-versions.json 的 live——在用的版本记在盘上，任务 runner 读盘取，不靠服务起它时的 PATH

def run(cmd, timeout=300, env=None, cwd=None):
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        minutes = timeout / 60
        minutes = int(minutes) if minutes == int(minutes) else round(minutes, 1)
        log.warning("update run timed out: %s: %s", type(e).__name__, e)   # 命令原文和原始报错只进日志：输出会拼进给主人的回执
        return 1, tr("update.run_timeout_one" if minutes == 1 else "update.run_timeout", minutes=minutes)
    except OSError as e:
        log.warning("update run failed: %s: %s", type(e).__name__, e)   # 类名只进日志：输出会拼进给主人的回执
        return 1, str(e)
    return r.returncode, r.stdout + r.stderr

def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "update-check", "Accept": "application/json"}), timeout=20) as r:
        return json.loads(r.read().decode())

def state():
    try:
        with open(F, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return {}

def put(**kw):
    with lock:
        s = state()
        s.pop("packs", None); s.pop("packs_last", None)   # 5.6.0 删掉模式包上游跟踪：老实例残留键下次写状态时顺手去掉
        s.update(kw); fsio.write_json(F, s, 1)
    return s

def note(field, tool, value):
    with lock: put(**{field: {**state().get(field, {}), tool: value}})

def ver(text):
    m = re.search(r"\d+\.\d+\.\d+", text or "")
    return m.group(0) if m else ""

def tup(v): return tuple(int(x) for x in v.split("."))
def newer(a, b): return bool(a and b) and tup(a) > tup(b)
def patch(cur, new): return bool(cur and new) and tup(cur)[:2] == tup(new)[:2]

def builds_of(src, rev="HEAD"):
    """离最后一次改 VERSION 隔了几次主线合并。算法只有 upgrade.py 那一份（升级单元单独跑，不能反过来靠这里）；算不出来返回 -1。"""
    spec = importlib.util.spec_from_file_location("yb_updates_upgrade", os.path.join(ROOT, "upgrade.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.builds_of(src, rev)

# ---------- 查 ----------
_AG = []   # 同目录 agents.py 门面加载过一次就放着（按真实文件身份在进程里只加载一次）

def agents_mod():
    """同目录的 agents.py 门面：只用来问“这台机器禁用了这个 CLI 吗”（唯一真源在 agents_discover，这里不另写一套）。
    current() 每次查工具都会经过这里，所以按路径加载一次、放进 _AG 复用。"""
    if not _AG:
        p = os.path.join(ROOT, "agents.py"); st = os.stat(p)
        key = "yb_updates_agents:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is None:
            spec = importlib.util.spec_from_file_location(key, p)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules[key] = m
        _AG.append(m)
    return _AG[0]

def blocked_tool(tool):
    """这台机器的策略禁用了这个工具吗（YCP_BLOCKED_HARNESSES 或 config.json 的 agents.blocked / tasks.agents.blocked）。禁用的一律当没装：不起 --version。"""
    t = TOOLS.get(tool) or {}
    cfg = inst_cfg() if os.path.isfile(os.path.join(ROOT, "config.json")) else None
    return bool(agents_mod().is_blocked_harness(t.get("bin") or tool, cfg))

def current(tool):
    t = TOOLS[tool]
    if blocked_tool(tool): return ""   # 本机策略禁用：不跑它的 --version，也读不到版本（跟没装同一个结果）
    if t.get("dep"):
        try:
            with open(os.path.join(ROOT, "node_modules", t["dep"], "package.json")) as f: return ver(json.load(f).get("version"))
        except (OSError, ValueError): return ""
    if not shutil.which(t["bin"]): return ""
    rc, out = run([t["bin"], "--version"], 60)
    return "" if rc else ver(out)

def latest(tool):
    t = TOOLS[tool]
    if tool == "gh":
        d = fetch("https://api.github.com/repos/cli/cli/releases/latest")
        return ver(d.get("tag_name")), d.get("html_url", "")
    return ver(fetch(f"{REG}/{t.get('npm') or t.get('pkg') or t['dep']}/latest").get("version")), ""

def check_bot(meta):
    src = meta.get("source")
    if not src or not os.path.isdir(os.path.join(src, ".git")): return None
    rc, out = run(["git", "-C", src, "fetch", "-q", "origin"], 120)
    if rc: raise RuntimeError(T('取不到源码仓库的更新：') + out[-200:])
    g = lambda *a: run(["git", "-C", src, *a])[1].strip()
    new = ver(g("show", "@{u}:VERSION"))
    notes, wait = {}, ""
    try: up = json.loads(g("show", "@{u}:UPGRADE.json")); notes, wait = up.get("notes") or {}, up.get("wait_below") or ""
    except ValueError: pass
    cur = meta.get("version") or ""
    manual = [v for v in notes if newer(v, cur) and not newer(v, new)]
    lc_rc, lc_out = run(["git", "-C", src, "rev-parse", "--verify", "@{u}^{commit}"], 60)
    latest_commit = lc_out.strip() if lc_rc == 0 else ""
    x = {"current": cur, "latest": new, "changes": g("log", "--format=%s", f"{meta.get('commit') or 'HEAD'}..@{{u}}")[:600],
         "manual": T('；').join(notes[v] for v in manual), "wait": newer(wait, cur),
         "points": changelog_points(g("show", "@{u}:CHANGELOG.md"), new)}
    if meta.get("builds") is not None: x["current_builds"] = meta.get("builds")
    if meta.get("commit"): x["current_commit"] = meta.get("commit")
    if latest_commit: x["latest_commit"] = latest_commit
    lb = builds_of(src, latest_commit or "@{u}")
    if lb >= 0: x["latest_builds"] = lb
    return x

def gist(text, width=160):
    """一条要点太长时只留到一句完（按句号切），切不出一句就截断加省略号。"""
    s = re.sub(r"\s+", " ", text or "").strip()
    if len(s) <= width: return s
    head = s[:width]; end = max(head.rfind("。"), head.rfind(". "))
    return head[:end + 1] if end >= width // 4 else head.rstrip() + "…"

def changelog_points(text, version, n=3, width=160):
    """CHANGELOG 里 version 那一节的前 n 条要点：只认 "- " 开头的条目，到下一节（下一个 "## "）为止。
    节标题写成 "## [x.y.z]" 或 "## x.y.z"（后面可以带日期）都认；找不到这一节给空表。"""
    m = re.search(r"^##\s+\[?" + re.escape(version or "") + r"(?:\]|(?=[\s:：((-]))[^\n]*\n(.*?)(?=^##\s|\Z)", text or "", re.S | re.M)
    out = []
    for line in (m.group(1) if m else "").splitlines():
        if not line.startswith("- "): continue
        out.append(gist(line[2:], width))
        if len(out) == n: break
    return out

def lang(): return i18n.language(inst_cfg())

def tr(key, **kw): return i18n.tr(lang(), key, **kw)

def bot_lines(x, lang_="zh"):
    """产品自身有新版时提醒的那几行：从哪版到哪版、CHANGELOG 这一版的前几条、升的时候等不等任务、有没有人工步骤、怎么升。"""
    t = lambda key, **kw: i18n.tr(lang_, key, **kw)
    cur = i18n.version_label(x.get("current") or "?", x.get("current_builds"), x.get("current_commit") or "", lang_)
    new = i18n.version_label(x["latest"], x.get("latest_builds"), x.get("latest_commit") or "", lang_)
    out = [t("upd.bot_head", cur=cur, new=new)] + [t("upd.bot_point", text=p) for p in x.get("points") or []]
    return out + [t("upd.bot_wait" if x.get("wait") else "upd.bot_nowait") + t("upd.bot_sep")
                  + (t("upd.bot_manual", notes=x["manual"]) if x.get("manual") else t("upd.bot_nomanual")) + t("upd.bot_how")]

def record(decide, key, **kw):
    """记一条决策日志（决策点的名字从词表按实例语言取）；记不下来只写日志，不挡正事。"""
    if not decide: return
    try: decide(tr(key), **kw)
    except Exception as e: log.warning("decision log %s failed: %s", key, e)

def check(meta, decide=None):
    """查一遍。某一项查不到只写日志和决策日志（decide），保留上次的结果。"""
    info = dict(state().get("info") or {})
    for name in ["yonty-bot"] + list(TOOLS):
        try:
            if name == "yonty-bot":
                x = check_bot(meta)
                if x: info[name] = x
                continue
            cur = current(name)
            if not cur: info.pop(name, None); continue
            new, url = latest(name)
            info[name] = {"current": cur, "latest": new, "changes": url, "manual": ""}
        except Exception as e:
            log.warning("update check %s failed: %s", name, e)
            record(decide, "upd.decide_bot" if name == "yonty-bot" else "upd.decide_tool", tool=name, why=f"{type(e).__name__}: {e}"[:200])
    return put(info=info, last=time.time())["info"]

def kind(name, x, s, patch_on=False):
    """这一项该怎么办：''（没有新版、钉住、失败过）、auto、ask、tell（只提醒）。
    产品自身（yonty-bot）只有 updates.auto_patch 开了（patch_on）才是 auto，而且要同时是补丁版、没有人工步骤；缺省只提醒。"""
    if not newer(x.get("latest"), x.get("current")) or name in (s.get("pin") or {}): return ""
    if x["latest"] in (s.get("failed") or {}).get(name, []): return ""
    if TOOLS.get(name, {}).get("note"): return "tell"
    if name == "yonty-bot": return "auto" if patch_on and s.get("auto", True) and patch(x["current"], x["latest"]) and not x.get("manual") else "ask"
    if name == "claude" or x.get("manual") or not patch(x["current"], x["latest"]): return "ask"
    return "auto" if s.get("auto", True) else "ask"

# ---------- 装 ----------
def npm_install(pkg, v): return run(["npm", "install", "-g", "--no-audit", "--no-fund", "--registry", REG, f"{pkg}@{v}"], 600)

def up_npm(tool, v):
    """装一个全局 npm 工具，验不过就装回原来的。返回 (成没成, 说明)。"""
    t, old = TOOLS[tool], current(tool)
    put(doing={"tool": tool, "from": old, "to": v})
    rc, out = npm_install(t["npm"], v)
    ok = not rc and current(tool) == v and run([t["bin"], "--help"], 60)[0] == 0
    if ok: put(doing=None); return True, f"{tool} {old} → {v}"
    npm_install(t["npm"], old)
    back = current(tool) == old
    put(doing=None)
    return False, T('{0} {1} 没装成，', tool, v) + (T('已退回 {0}', old) if back else tr("update.rollback_bad", old=old, tool=tool)) + (T('。') + out.strip()[-200:] if rc else T('。'))

def claude_dir(v): return os.path.join(BASE, v)
def claude_exe(v): return os.path.join(claude_dir(v), "node_modules", ".bin")

def fetch_claude(v):
    d = claude_dir(v)
    exe = os.path.join(claude_exe(v), "claude")
    if not os.path.exists(exe):
        tmp = f"{d}.{secrets.token_hex(8)}.tmp"; os.makedirs(tmp)   # 随机名：谁同时在装都不会写进同一个暂存目录
        rc, out = run(["npm", "install", "--no-audit", "--no-fund", "--registry", REG, "--prefix", tmp, f"{TOOLS['claude']['pkg']}@{v}"], 900)
        if rc: fsio.rmdir_under(tmp, BASE, "staging directory"); return False, out.strip()[-300:]
        fsio.rmdir_under(d, BASE, "replaced version directory"); os.replace(tmp, d)
    rc, out = run([exe, "--version"], 60, env=dict(os.environ, DISABLE_AUTOUPDATER="1"))
    return (not rc and ver(out) == v), out.strip()[-300:]

def ver_dir(exe_dir):
    """记下的程序目录（…/<版本>/node_modules/.bin）说的版本目录（上两级）。"""
    return os.path.dirname(os.path.dirname(exe_dir))

def path_ver(exe_dir):
    """记录里的程序目录（…/<版本>/node_modules/.bin）说的是哪一版：尾巴对不上这个样子返回空串。只用来给记下的路径补版本号，不反过来拼路径。"""
    v = os.path.basename(os.path.dirname(os.path.dirname(exe_dir or "")))
    return v if re.fullmatch(r"\d+\.\d+\.\d+", v) else ""

def exe_ver(exe_dir):
    """这一版程序自己报的版本号（claude --version）；起不来、读不出来返回空串。"""
    rc, out = run([os.path.join(exe_dir, "claude"), "--version"], 60, env=dict(os.environ, DISABLE_AUTOUPDATER="1"))
    return "" if rc else ver(out)

def use_claude(v, exe_dir=None):
    """把机器人用的 Claude Code 换成独立目录里的这一版：新起的会话和任务用它，在跑的不受影响，终端里的不动。
    exe_dir 是这一版程序所在的目录（缺省是约定位置 BASE/<版本>/node_modules/.bin）。换了哪一版、上一版是哪一版，路径和版本号都记下来
    （claude_bin、claude_v、claude_prev、claude_prev_v）：回滚（rollback）、任务 runner、清理旧版都用记下的路径，不按版本号重拼。"""
    exe = exe_dir or claude_exe(v)
    s = state(); old = s.get("claude_bin") or ""
    if old != exe: put(claude_bin=exe, claude_v=v, claude_prev=old, claude_prev_v=s.get("claude_v") or path_ver(old))   # 上一版的版本号：老记录没记，就从记下的路径尾巴取
    else: put(claude_bin=exe, claude_v=v)
    if live_note:
        try: live_note(v, exe)   # 跟别的家同一规矩：在用的这一版记进 agents-versions.json（任务 runner 是另一个进程，从盘上读）。记不上不影响这次换：登记表照旧按 PATH 找
        except Exception: log.exception("claude live version not noted")
    path = [p for p in os.environ.get("PATH", "").split(os.pathsep) if not p.startswith(BASE + os.sep)]
    os.environ["PATH"] = os.pathsep.join([exe] + path)
    if not os.path.isdir(BASE): return   # 约定位置下还没有装过任何一版：没什么可清
    if shared_hold is None or shared_hold(): return   # 共用这个版本目录的实例不止一个：别的实例在用哪一版这里查不到，一个都不删；没接上查的函数（不在服务里）就是查不了，同样不删
    s = state()
    keep = {ver_dir(x) for x in (s.get("claude_bin"), s.get("claude_prev")) if x}   # 在用的、上一版的版本目录：按记下的路径
    vs = sorted((x for x in os.listdir(BASE) if re.fullmatch(r"\d+\.\d+\.\d+", x)), key=tup)
    old_dirs = [claude_dir(x) for x in vs[:-KEEP]]
    pinned = pinned_dirs(old_dirs) if pinned_dirs else None   # 跟别的家同一规矩：还没结束的任务钉住的目录这一轮不删；没接上查钉住的函数（不在服务里）就是查不了，一个都不删
    for d in old_dirs:
        if pinned is not None and d not in keep and d not in pinned: fsio.rmdir_under(d, BASE, "old version directory")

def rollback():
    """新版 Claude Code 换上后自检没过（agent_updates.py）：换回上一版，用记下的上一版路径（claude_prev），不按版本号重拼；返回退回的版本号。
    没有上一版（没记过、那一版的程序已经不在了、读不出它是哪一版）返回空串。"""
    s = state(); prev = s.get("claude_prev") or ""
    if not prev or not os.path.exists(os.path.join(prev, "claude")): return ""
    v = s.get("claude_prev_v") or path_ver(prev) or exe_ver(prev)   # 版本号先看记录；老记录没记：从路径尾巴取，再不行问程序
    if not re.fullmatch(r"\d+\.\d+\.\d+", v): return ""
    use_claude(v, exe_dir=prev)
    return v

class Hold(Exception):
    """调用方说这一刻不能换（agent_updates：缓存检查也过了、切换之前发现这家有任务在跑）：不算装失败，apply 不把它记进 failed。"""


class NotTested(Exception):
    """这一次没测成（npm 取不到、护栏自检没登录或额度用完、超时）：不是没过。apply 不记 failed，调用方不记 tried（agent_updates.roll 等下次每日检查再试）。"""


def timed_out(out, minutes):
    """updates.run 的输出是不是“操作超过 N 分钟没完成”那句（按实例语言现拼出来比对）：是的话这一步算没测成，不算没过。"""
    return (out or "").strip() in (tr("update.run_timeout", minutes=minutes), tr("update.run_timeout_one"))


def suite_timeout(detail):
    """失败记录的说明是不是“操作超过 N 分钟”那一类（update.run_timeout，中英都认，不管几分钟）。给 agent_updates.clear_suite_timeouts 认老记录，跟实例现在的语言无关。"""
    marks = [i18n.tr(l, "update.run_timeout", minutes="\0").split("\0")[0].strip().lower() for l in i18n.LANGS]
    return any(re.search(re.escape(m) + r"\s*\d", str(detail or "").lower()) for m in marks)


def up_claude(v, meta, pre=None, tested=False, gate=None):
    """tested：这一版上次已经装好、检查都过了（agent_updates 记着“已装好待切换”，只是那一刻有任务在跑），
    这次只核对独立目录里的程序还在就换，不重装、不重跑。不在这里跑源码仓库的整套单元测试：那要一个多小时，而且测试不调真 Claude，跑了也说明不了新版能不能用。
    不然按花费从小到大，前面没过后面不做（目标 5 分钟内）：装进独立目录 → pre（调用方的适配自测：版本号、--help 参数、护栏自检那一轮，连着核
    stream-json 的 init、result、usage 和 --resume）→ 缓存检查 → gate（调用方说这一刻能不能换，抛 Hold）。
    没测成（装不上、自测没测成、缓存检查超时）抛 NotTested；没过回 False。"""
    if tested:
        if not os.path.exists(os.path.join(claude_exe(v), "claude")): return False, i18n.tr("zh", "updates.claude.gone")
    else:
        ok, why = fetch_claude(v)
        if not ok: raise NotTested(T('Claude Code 没下好：') + why)
        env = {k: x for k, x in os.environ.items() if not k.startswith("FCB")}
        env.update(PATH=claude_exe(v) + os.pathsep + env.get("PATH", ""), DISABLE_AUTOUPDATER="1")
        exe = [os.path.join(claude_exe(v), "claude")]
        if why := pre(exe) if pre else "": return False, why   # 装好了、还没换：适配自测没过就不换，原因也由测的那一方给
        rc, out = run([sys.executable, os.path.join(ROOT, "bridge.py"), "--cache-check", "3"], 1200, env, ROOT)
        if timed_out(out, 20): raise NotTested(T('新版 Claude Code 的缓存检查没测成，没换。') + out.strip()[-300:])
        if rc: return False, T('新版 Claude Code 的缓存检查没过，没换。') + out.strip()[-300:]
    if gate: gate()
    old = current("claude"); use_claude(v)
    return True, T('Claude Code {0} → {1}（参数、护栏自检和缓存检查都过了）', old, v)

def apply(tool, v, meta, pre=None, tested=False, gate=None):
    """装一个；同一时间只装一个。没过的版本记下来，不自动重试；调用方说“这一刻不能换”（gate 抛 Hold）的不算失败；没测成（NotTested）往上抛，不记 failed。"""
    if not busy.acquire(blocking=False): return False, T('已经有一个在装，等它装完。')
    try:
        ok, text = up_claude(v, meta, pre, tested, gate) if tool == "claude" else up_npm(tool, v)
        if ok:
            with lock:
                i = state().get("info") or {}
                if tool in i: i[tool]["current"] = v; put(info=i)
        else: note("failed", tool, (state().get("failed") or {}).get(tool, []) + [v])
        return ok, text
    except Hold as e:
        return False, str(e)
    except NotTested:
        raise   # 没测成不是没过：不记 failed，怎么再试、什么时候告诉主人由调用方管
    except Exception as e:
        log.exception("update %s failed", tool); note("failed", tool, (state().get("failed") or {}).get(tool, []) + [v])
        return False, T('{0} {1} 没装成：{2}', tool, v, e or tr('upgrade.error_unknown'))
    finally: busy.release()

def unfail(tool, v):
    """把 tool 的 v 这一版从“装过没成”（failed）里拿掉：这一版的失败记录作废了（agent_updates.clear_suite_timeouts：以前整套测试超时那一类）。"""
    with lock:
        failed = {k: [x for x in vs if x != v] for k, vs in (state().get("failed") or {}).items()}
        put(failed={k: vs for k, vs in failed.items() if vs})

def recover():
    """服务在装到一半时停了：装回原来的版本。"""
    d = state().get("doing")
    if not d: return ""
    note("failed", d["tool"], (state().get("failed") or {}).get(d["tool"], []) + [d["to"]])
    npm_install(TOOLS[d["tool"]]["npm"], d["from"]); put(doing=None)
    return T('{0} 装 {1} 时服务停了，已退回 {2}。', d['tool'], d['to'], d['from'])

def baseline():
    """第一次：把现在用的 Claude Code 原版本装一份到独立目录，以后终端里自动升级不会带着机器人换。"""
    v = current("claude")
    if state().get("claude_bin") or not v: return
    ok, why = fetch_claude(v)
    if ok: use_claude(v)
    else: log.warning("claude baseline failed: %s", why)

# ---------- 每天 ----------
def tick(cfg, meta, idle, tell, upgrade, decide=None, quiet=None):
    """服务线程每分钟调。一天查一次；提醒一版一次；自动装只在空闲时，忙就下次再看。
    decide：决策日志，查不到时记一条。quiet：不算任务的空闲判断（没有对话在跑、没有升级在做）。
    Yonty Bot 自己的补丁版在 wait_below 要求等任务的范围里时等完全空闲；不在范围里时 /upgrade 那条路自己处理在跑的任务
    （能换链接的实例不等任务），只要没人在对话就可以升。"""
    if not cfg.get("enabled", True): return
    s = state()
    if time.time() - s.get("last", 0) > 24 * 3600: check(meta, decide); baseline(); s = state()
    auto, asks = [], []
    for name, x in (s.get("info") or {}).items():
        k = kind(name, x, s, bool(cfg.get("auto_patch")))   # 产品自己的补丁版要不要自动升：updates.auto_patch，缺省关
        if k == "auto": auto.append(name)
        elif k and (s.get("told") or {}).get(name) != x["latest"]: asks.append((name, k, x))
    if asks:
        lines = [T('有新版：')]
        for name, k, x in asks:
            if name == "yonty-bot": lines += bot_lines(x, lang()); continue
            how = T('发 /upgrade 升') if name == "yonty-bot" else TOOLS[name]["note"] if k == "tell" else claude_how() if name == "claude" and s.get("auto", True) else T('发 /updates up {0} 装', name)   # Claude Code 也走自动换（agent_updates.roll）；/updates off 之后才要主人自己发
            lines.append(f"· {name} {x['current']} → {x['latest']}，{how}" + (T('。要人工做：{0}', x['manual']) if x.get("manual") else ""))
            if x.get("changes") and name == "yonty-bot": lines += ["  " + l for l in x["changes"].splitlines()[:5]]
        if tell("\n".join(lines)):
            for name, _, x in asks: note("told", name, x["latest"])
    if not auto: return
    bot = s["info"].get("yonty-bot") if "yonty-bot" in auto else None
    room = idle() or (bool(bot) and not bot.get("wait") and bool(quiet) and quiet())   # 产品自己不等任务时，没人在对话就算空闲
    if not room: return
    for name in auto:
        v = s["info"][name]["latest"]
        if name != "yonty-bot" and not idle(): return   # 工具仍然只在完全空闲时装
        if name == "yonty-bot":
            # 走到这里空闲判断已经成立：wait_below 要等的已经等到了；不等任务的那条路由 /upgrade 自己处理在跑的任务。走的是 /upgrade 同一条路（升完或回滚由 upgrade_tick 告诉主人）
            note("failed", name, (state().get("failed") or {}).get(name, []) + [v])   # 只自动试一次：没升成的不再自动试
            x = s["info"][name]
            cur_lbl = i18n.version_label(x.get("current") or "?", x.get("current_builds"), x.get("current_commit") or "", lang())
            new_lbl = i18n.version_label(v, x.get("latest_builds"), x.get("latest_commit") or "", lang())
            tell(tr("upd.bot_auto", cur=cur_lbl, new=new_lbl))
            try: return upgrade()
            except Exception as e:   # 没启动起来：主人要知道，这一版也不再自动试
                log.exception("auto upgrade %s failed", v)
                tell(tr("upd.bot_auto_failed", cur=cur_lbl, new=new_lbl, why=f"{type(e).__name__}: {e}"))
                raise   # 错误照常往上抛（updates_kick 记日志），不在这里咽掉
        ok, text = apply(name, v, meta)   # 这里的 auto 只有 npm 工具（Claude Code 是 ask，不走这条路），没有“没测成”
        tell((T('自动更新：') if ok else T('自动更新没成：')) + text)
        if not idle(): return


# ---------- /status ----------
def status_line(meta):
    """/status 里 Yonty Bot 自己有新版的那一行；没有新版、或停在现在的版本，返回空串。只读已存的记录，不跑程序。
    跟在跑的版本（yonty-bot.json 的 version）比，不跟记录里的 current 比：升完重启以后记录要到下次查才更新。"""
    s = state(); x = (s.get("info") or {}).get("yonty-bot") or {}
    if "yonty-bot" in (s.get("pin") or {}) or not newer(x.get("latest"), meta.get("version")): return ""
    return tr("upd.status_new", v=i18n.version_label(x.get("latest") or "", x.get("latest_builds"), x.get("latest_commit") or "", lang()))

# ---------- /updates ----------
def list_text():
    s = state(); info = s.get("info") or {}
    if not info: return T('还没查过更新，发 /updates check 现在查。')
    todo = [n for n, x in info.items() if newer(x.get("latest"), x.get("current"))]
    out = [T('{0} 个有新版。', len(todo)) if todo else T('都是最新。')]
    for n, x in info.items():
        pin, bad = (s.get("pin") or {}).get(n), x.get("latest") in (s.get("failed") or {}).get(n, [])
        cur = i18n.version_label(x.get("current") or "？", x.get("current_builds"), x.get("current_commit") or "", lang())
        new = (" → " + i18n.version_label(x["latest"], x.get("latest_builds"), x.get("latest_commit") or "", lang())) if n in todo else ""
        out.append(f"· {n} {cur}" + new + (T('（不自动更新）') if pin else T('（装过没成）') if bad and n in todo else ""))
    out.append(T('自动装补丁版：{0}，上次查 {1}', '开' if s.get('auto', True) else T('关'), tzone.strftime('%m-%d %H:%M', inst_cfg(), s.get('last', 0))))
    out.append(T('/updates check｜on｜off｜pin 名字｜unpin 名字｜up 名字'))
    return "\n".join(out)

def command(text, meta, tell, upgrade):
    """/updates …（只给主人私聊用）。要等的放到后台做，做完再说。"""
    a = text.split()[1:]
    if not a: return list_text()
    def bg(f):
        start = globals().get("bg_start")
        if start: return start("yb-bg-updates-command", lambda: tell(f()))
        return threading.Thread(target=lambda: tell(f()), daemon=True, name="yb-bg-updates-command").start()
    def up_one(n, v):   # 装的结果；没测成（第一项是 None）不算没过：说清是没测成、下次每日检查再试
        r = claude_update(meta) if n == "claude" else apply(n, v, meta)   # Claude Code 跟 /agents update claude、自动换是同一条路
        return (T('装好了：') if r[0] else "" if r[0] is None else T('没装成：')) + r[1]   # None：这次没动（没测成、有任务在跑），说明里自己说清
    if a[0] == "check": bg(lambda: (check(meta), list_text())[1]); return T('在查。')
    if a[0] in ("on", "off") and len(a) == 1: put(auto=a[0] == "on"); return T('补丁版自动装：') + ("开" if a[0] == "on" else T('关'))
    names = ["yonty-bot"] + list(TOOLS)
    if a[0] not in ("pin", "unpin", "up") or len(a) != 2 or a[1] not in names:
        return T('写法：/updates check｜on｜off｜pin 名字｜unpin 名字｜up 名字。名字：') + T('、').join(names)
    n, s = a[1], state()
    if a[0] == "pin": note("pin", n, (s.get("info") or {}).get(n, {}).get("current") or True); return T('{0} 停在现在的版本，不提醒也不自动装。', n)
    if a[0] == "unpin":
        with lock: put(pin={k: v for k, v in state().get("pin", {}).items() if k != n})
        return T('{0} 恢复更新。', n)
    x = (s.get("info") or {}).get(n)
    if n == "yonty-bot": return upgrade()
    if TOOLS[n].get("note"): return T('{0} {1}，这里不装。', n, TOOLS[n]['note'])
    if not x or not newer(x["latest"], x["current"]): return T('{0} 没有新版。', n)
    if n in (s.get("pin") or {}): return T('{0} 停在现在的版本，先发 /updates unpin {1}。', n, n)
    bg(lambda: up_one(n, x["latest"]))
    return T('开始装 {0} {1}', n, x['latest']) + (T('，要做护栏自检和缓存检查，几分钟。') if n == "claude" else "。")
