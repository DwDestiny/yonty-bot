"""每天检查自己和工具有没有新版；工具的补丁版空闲时自动装，其余问主人（#10）。
Yonty Bot 自己的新版缺省只提醒，updates.auto_patch 开了才自动升；模式包每天查一次上游有没有新版（自动更新批 B）。

Input:  bridge 的服务线程每分钟调 tick()；主人私聊的 /updates、/packs；/status 里读一行；官方 npm 源、GitHub、源码仓库
        （VERSION、UPGRADE.json、CHANGELOG.md）、模式包的清单（pack.json 的 upstream，或包目录里 NOTICE.md 旁的 JSON）里写的只读公开地址或仓库地址
Output: 装好的工具、state/updates.json 里的记录（info、packs）、state/pack-update-issues/ 里的议题草稿、给主人的提醒和私聊的草稿、决策日志
Pos:    只由服务进程用，没有命令行入口；会话和任务触发不了，也改不了（代码和 state 都锁着）。不碰守则、凭据、登录态。
        不自动向外部仓库发任何东西：议题草稿只在主人私聊回了 send 才用本机 gh 提交
"""
import glob, hashlib, importlib.util, json, logging, os, platform, re, secrets, shutil, subprocess, sys, tempfile, threading, time, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
F = os.path.join(ROOT, "state", "updates.json")
log = logging.getLogger("bridge")
lock, busy = threading.RLock(), threading.Lock()

def _fsio():
    spec = importlib.util.spec_from_file_location("fcb_fsio_updates", os.path.join(ROOT, "fsio.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m

fsio = _fsio()   # state/updates.json 只经它写：随机临时名、O_EXCL、再换上去


def _tzmod():
    spec = importlib.util.spec_from_file_location("fcb_tz_updates", os.path.join(ROOT, "tz.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


tzone = _tzmod()


def _i18n():
    spec = importlib.util.spec_from_file_location("fcb_i18n_updates", os.path.join(ROOT, "i18n.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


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
         "wecom-sdk": {"dep": "@wecom/aibot-node-sdk", "note": "随 yonty-bot 的版本走"}, "gh": {"bin": "gh", "note": "在终端按官方说明装"}}
KEEP = 2   # Claude Code 独立目录留几个版本
BASE = os.path.expanduser("~/.local/share/yonty-bot/claude")   # Claude Code 的各版装进 <这里>/<版本>/：跟 agent_updates.ISO_BASE 同一个共享目录，同一个系统用户下的实例共用一份
shared_hold = None   # bridge 加载后放进来（agent_updates.shared_hold）：共用这个版本目录的实例不止一个就返回 True——清理旧版本一个都不删；没接上（不在服务里）就是查不了，同样不删
pinned_dirs = None   # bridge 加载后放进来（agent_updates.pinned_dirs）：要清理的版本目录里哪些被还没结束的任务钉住——这些跳过，等任务结束了下一次清理再删；返回 None 是查不了，一个都不删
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
        s = state(); s.update(kw); fsio.write_json(F, s, 1)
    return s

def note(field, tool, value):
    with lock: put(**{field: {**state().get(field, {}), tool: value}})

def ver(text):
    m = re.search(r"\d+\.\d+\.\d+", text or "")
    return m.group(0) if m else ""

def tup(v): return tuple(int(x) for x in v.split("."))
def newer(a, b): return bool(a and b) and tup(a) > tup(b)
def patch(cur, new): return bool(cur and new) and tup(cur)[:2] == tup(new)[:2]

# ---------- 查 ----------
def current(tool):
    t = TOOLS[tool]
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
    if rc: raise RuntimeError("取不到源码仓库的更新：" + out[-200:])
    g = lambda *a: run(["git", "-C", src, *a])[1].strip()
    new = ver(g("show", "@{u}:VERSION"))
    notes, wait = {}, ""
    try: up = json.loads(g("show", "@{u}:UPGRADE.json")); notes, wait = up.get("notes") or {}, up.get("wait_below") or ""
    except ValueError: pass
    cur = meta.get("version") or ""
    manual = [v for v in notes if newer(v, cur) and not newer(v, new)]
    return {"current": cur, "latest": new, "changes": g("log", "--format=%s", f"{meta.get('commit') or 'HEAD'}..@{{u}}")[:600],
            "manual": "；".join(notes[v] for v in manual), "wait": newer(wait, cur),
            "points": changelog_points(g("show", "@{u}:CHANGELOG.md"), new)}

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
    out = [t("upd.bot_head", cur=x.get("current") or "?", new=x["latest"])] + [t("upd.bot_point", text=p) for p in x.get("points") or []]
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
    return False, f"{tool} {v} 没装成，" + (f"已退回 {old}" if back else tr("update.rollback_bad", old=old, tool=tool)) + (f"。{out.strip()[-200:]}" if rc else "。")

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
    """调用方说这一刻不能换（agent_updates：切换之前发现这家有任务在跑）：不算装失败，apply 不把它记进 failed。"""


def up_claude(v, meta, pre=None, tested=False):
    """tested：这一版上次已经装好、完整测试和缓存检查都过了（agent_updates 记着“已装好待切换”，只是那一刻有任务在跑），
    这次只核对独立目录里的程序还在就换，不重装、不重跑那两样。"""
    if tested:
        if not os.path.exists(os.path.join(claude_exe(v), "claude")): return False, i18n.tr("zh", "updates.claude.gone")
    else:
        ok, why = fetch_claude(v)
        if not ok: return False, "Claude Code 没下好：" + why
        env = {k: x for k, x in os.environ.items() if not k.startswith("FCB")}
        env.update(PATH=claude_exe(v) + os.pathsep + env.get("PATH", ""), DISABLE_AUTOUPDATER="1")
        src = meta.get("source") or ROOT
        tmp = scratch_dir()
        try: rc, out = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"], 2400, run_env(tmp, env), src)   # 同 pack_selfcheck：不往源码仓库里写
        finally: fsio.rmdir_under(tmp, scratch_root(), "selfcheck scratch directory")
        if rc: return False, "新版 Claude Code 下测试没过，没换。" + out.strip()[-300:]
        rc, out = run([sys.executable, os.path.join(ROOT, "bridge.py"), "--cache-check", "3"], 1200, env, ROOT)
        if rc: return False, "新版 Claude Code 的缓存检查没过，没换。" + out.strip()[-300:]
    if pre and (why := pre([os.path.join(claude_exe(v), "claude")])): return False, why   # 装好了、还没换：调用方的适配自测没过就不换，原因也由调用方给
    old = current("claude"); use_claude(v)
    return True, f"Claude Code {old} → {v}（测试和缓存检查都过了）"

def apply(tool, v, meta, pre=None, tested=False):
    """装一个；同一时间只装一个。失败的版本记下来，不自动重试；调用方说“这一刻不能换”（pre 抛 Hold）的不算失败。"""
    if not busy.acquire(blocking=False): return False, "已经有一个在装，等它装完。"
    try:
        ok, text = up_claude(v, meta, pre, tested) if tool == "claude" else up_npm(tool, v)
        if ok:
            with lock:
                i = state().get("info") or {}
                if tool in i: i[tool]["current"] = v; put(info=i)
        else: note("failed", tool, (state().get("failed") or {}).get(tool, []) + [v])
        return ok, text
    except Hold as e:
        return False, str(e)
    except Exception as e:
        log.exception("update %s failed", tool); note("failed", tool, (state().get("failed") or {}).get(tool, []) + [v])
        return False, f"{tool} {v} 没装成：{e or tr('upgrade.error_unknown')}"
    finally: busy.release()

def recover():
    """服务在装到一半时停了：装回原来的版本。"""
    d = state().get("doing")
    if not d: return ""
    note("failed", d["tool"], (state().get("failed") or {}).get(d["tool"], []) + [d["to"]])
    npm_install(TOOLS[d["tool"]]["npm"], d["from"]); put(doing=None)
    return f"{d['tool']} 装 {d['to']} 时服务停了，已退回 {d['from']}。"

def baseline():
    """第一次：把现在用的 Claude Code 原版本装一份到独立目录，以后终端里自动升级不会带着机器人换。"""
    v = current("claude")
    if state().get("claude_bin") or not v: return
    ok, why = fetch_claude(v)
    if ok: use_claude(v)
    else: log.warning("claude baseline failed: %s", why)

# ---------- 每天 ----------
def tick(cfg, meta, idle, tell, upgrade, decide=None, quiet=None):
    """服务线程每分钟调。一天查一次（自己的新版和模式包的上游同一拍）；提醒一版一次；自动装只在空闲时，忙就下次再看。
    decide：决策日志，查不到时记一条。quiet：不算任务的空闲判断（没有对话在跑、没有升级在做）。
    Yonty Bot 自己的补丁版在 wait_below 要求等任务的范围里时等完全空闲；不在范围里时 /upgrade 那条路自己处理在跑的任务
    （能换链接的实例不等任务），只要没人在对话就可以升。"""
    if not cfg.get("enabled", True): return
    s = state()
    if time.time() - s.get("last", 0) > 24 * 3600: check(meta, decide); baseline(); packs_tick(meta, tell, decide=decide); s = state()
    auto, asks = [], []
    for name, x in (s.get("info") or {}).items():
        k = kind(name, x, s, bool(cfg.get("auto_patch")))   # 产品自己的补丁版要不要自动升：updates.auto_patch，缺省关
        if k == "auto": auto.append(name)
        elif k and (s.get("told") or {}).get(name) != x["latest"]: asks.append((name, k, x))
    if asks:
        lines = ["有新版："]
        for name, k, x in asks:
            if name == "yonty-bot": lines += bot_lines(x, lang()); continue
            how = "发 /upgrade 升" if name == "yonty-bot" else TOOLS[name]["note"] if k == "tell" else claude_how() if name == "claude" and s.get("auto", True) else f"发 /updates up {name} 装"   # Claude Code 也走自动换（agent_updates.roll）；/updates off 之后才要主人自己发
            lines.append(f"· {name} {x['current']} → {x['latest']}，{how}" + (f"。要人工做：{x['manual']}" if x.get("manual") else ""))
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
            tell(tr("upd.bot_auto", cur=s["info"][name]["current"] or "?", new=v))
            try: return upgrade()
            except Exception as e:   # 没启动起来：主人要知道，这一版也不再自动试
                log.exception("auto upgrade %s failed", v)
                tell(tr("upd.bot_auto_failed", cur=s["info"][name]["current"] or "?", new=v, why=f"{type(e).__name__}: {e}"))
                raise   # 错误照常往上抛（updates_kick 记日志），不在这里咽掉
        ok, text = apply(name, v, meta)
        tell(("自动更新：" if ok else "自动更新没成：") + text)
        if not idle(): return

# ---------- 模式包的上游（自动更新批 B 第 5 条） ----------
PACK_TESTS = "test_pack.py"   # 包的自检跑的测试文件：里面有四个样例包的格式校验和能离线跑的测试
ISSUE_REPO = "DwDestiny/yonty-bot"   # 议题提交到哪个仓库的缺省（updates.issue_repo 没写时；写了空串是不要仓库）
ISSUE_DIR = os.path.join(ROOT, "state", "pack-update-issues")   # 议题草稿：包-版本.md
MAX_BYTES = 4 * 1024 * 1024   # 一个上游文件最多取这么多字节
VERSION_MAX = 256 * 1024      # 版本号那份内容最多这么大：再大的（整页网页之类）当查不到

def fetch_bytes(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "update-check"}), timeout=20) as r:
        return r.read(MAX_BYTES)

def fetch_or_why(url):
    """取一个只读的公开地址：返回 (内容, 查不到的原因)。原因给调用方记日志，不在这里咽掉。"""
    try: return fetch_bytes(url), ""
    except Exception as e: return b"", f"{type(e).__name__}: {e}"

def read_json(path):
    """读一份 JSON：返回 (内容, 读不到的原因)。"""
    try:
        with open(path, encoding="utf-8") as f: return json.load(f), ""
    except (OSError, ValueError) as e: return None, f"{type(e).__name__}: {e}"

def side_upstream(pdir):
    """pack.json 读不出来的时候：约定允许把清单放在 NOTICE.md 旁。包目录下名字带 upstream、manifest 或 notice 的 JSON，取它的 upstream，没有就取整份。"""
    for p in sorted(glob.glob(os.path.join(pdir, "*.json"))):
        if not re.search(r"upstream|manifest|notice", os.path.basename(p), re.I): continue
        d, why = read_json(p)
        if not why and isinstance(d, dict): return d["upstream"] if isinstance(d.get("upstream"), dict) else d
    return {}

def norm_upstream(raw):
    """清单的各种写法归成一份。约定只要求记下仓库地址、目录、依据的版本、依据的文件和各自的哈希，键名和文件表的形状没写死：
    仓库地址 repo 或 repository，目录 dir 或 directory，版本号从 version_url 取，或从仓库里的 version_file / version_path 取；
    文件表是 {路径: 哈希} 或 [{path, sha256 或 hash}]，哈希一律写成 sha256: 开头，空串是“还没记”。"""
    one = lambda *ks: next((raw[k] for k in ks if isinstance(raw.get(k), str) and raw[k]), "")
    flist = raw.get("files")
    rows = flist.items() if isinstance(flist, dict) else \
        [(x.get("path"), x.get("sha256") or x.get("hash")) for x in flist if isinstance(x, dict)] if isinstance(flist, list) else []
    files = {}
    for path, sha in rows:
        hit = re.search(r"[0-9a-f]{64}", sha) if isinstance(sha, str) else None
        if isinstance(path, str) and path and (sha is None or isinstance(sha, str)): files[path] = "sha256:" + hit.group(0) if hit else ""
    repo = one("repo", "repository")
    return {"name": one("name") or one("dir", "directory") or re.sub(r"\.git$", "", repo.rstrip("/").rsplit("/", 1)[-1]), "repo": repo,
            "dir": one("dir", "directory"), "version": one("version"), "version_url": one("version_url"), "version_file": one("version_file", "version_path"),
            "raw_url": one("raw_url"), "files": files}

def upstream_read(up, path):
    """从上游读一个文件：写了 raw_url 就拼地址取（路径是上游目录里的相对路径）；没写就按仓库地址加仓库相对路径，
    从打得开的本地仓库（file:// 或绝对路径，带工作树的那种）里读，别的地址要写 raw_url。返回 (内容, 取不到的原因)。"""
    if up.get("raw_url"): return fetch_or_why(up["raw_url"] + path)
    local = (up.get("repo") or "").replace("file://", "", 1) if (up.get("repo") or "").startswith("file://") else up.get("repo") or ""
    d = up.get("dir") or ""
    full = path if d and path.startswith(d + "/") else d + "/" + path if d else path
    if not os.path.isabs(local) or re.search(r"(^|/)\.\.(/|$)", full): return b"", tr("upd.pack_no_raw")
    try:
        with open(os.path.join(local, full), "rb") as f: return f.read(), ""
    except OSError as e: return b"", f"{type(e).__name__}: {e}"

def pack_upstreams(meta):
    """源码仓库里记了 upstream 的模式包：{包名: {id, i18n, upstream（归一后的）, broken}}。清单在 pack.json 里；pack.json 读不出来时看包目录里
    NOTICE.md 旁的那份（约定允许的另一种），broken 记下读不出来的原因，自检按没过算。没记 upstream 的包（不是改写来的）不算；读不了的记一条日志。"""
    root = os.path.join(meta.get("source") or "", "app", "packs")
    names, why = [], ""
    try: names = sorted(os.listdir(root))
    except OSError as e: why = f"{type(e).__name__}: {e}"
    if why: log.warning("pack upstreams not listed: %s", why)
    out = {}
    for n in names:
        m, why = read_json(os.path.join(root, n, "pack.json"))
        if why: log.warning("pack %s manifest unreadable: %s", n, why)
        up = m.get("upstream") if isinstance(m, dict) and isinstance(m.get("upstream"), dict) else side_upstream(os.path.join(root, n))
        if up: out[n] = {"id": (m or {}).get("id") or n, "i18n": (m or {}).get("i18n") or {}, "upstream": norm_upstream(up), "broken": why}
    return out

def pack_name(m, lang_="zh"):
    """包给人看的名字：按实例语言取 pack.json 的 name。"""
    return (m.get("i18n") or {}).get("zh-CN" if lang_ == "zh" else "en-US", {}).get("name") or m.get("id") or ""

def parse_json(text):
    """解一份 JSON 文本：返回 (内容, 解不了的原因)。"""
    try: return json.loads(text), ""
    except ValueError as e: return None, f"{type(e).__name__}: {e}"

def x_y_z(text): return text.strip() if re.fullmatch(r"\d+\.\d+\.\d+", text.strip()) else ""

def version_in(data, json_only=False):
    """上游版本那份内容里的版本号：是 JSON 就读它的 version（json_only 时不是 JSON 的不算，错误页里带着 x.y.z 也不认）；
    不是 JSON 就把整份当版本号文件。两种都只认 x.y.z（去掉首尾空白后从头到尾就是三段数字），别的写法给空串。"""
    text = data.decode("utf-8", "replace")
    d, _ = parse_json(text)
    if d is None: return "" if json_only else x_y_z(text)
    return x_y_z(d["version"]) if isinstance(d, dict) and isinstance(d.get("version"), str) else ""

def pack_latest(up):
    """上游现在的版本号：取 version_url（只认不超大的 JSON、version 是 x.y.z；错误页、别的东西都当查不到）；没写就读仓库里的
    version_file（纯文本的版本号文件或 JSON 都行，同样只认 x.y.z）。返回 (版本, 查不到的原因)，原因给调用方记日志和决策日志。"""
    where = up.get("version_url") or ""
    if not where and not up.get("version_file"): return "", "no version_url or version_file in the manifest"
    data, why = fetch_or_why(where) if where else upstream_read(up, up["version_file"])
    if why: return "", why
    if len(data) > VERSION_MAX: return "", tr("upd.pack_version_big", where=where or up["version_file"], n=VERSION_MAX)
    v = version_in(data, json_only=bool(where))
    return v, "" if v else tr("upd.pack_version_bad", where=where or up["version_file"])

def tree_dirty(src):
    """源码树 git status --porcelain 的结果（一行一条，干净是空串）。返回 (结果, 核对不了的原因)。"""
    rc, out = run(["git", "--no-optional-locks", "-C", src, "status", "--porcelain"], 60)
    return (out.strip(), "") if not rc else ("", tr("upd.pack_tree_unknown", detail=out.strip()[-300:]))

def scratch_root(): return os.path.join(ROOT, "state")


def scratch_dir():
    """实例状态目录下一个一次性的目录（名字随机），在源码仓库里跑测试时临时文件放这里；用完由调用方经 fsio.rmdir_under 删。"""
    return tempfile.mkdtemp(prefix="selfcheck-", dir=scratch_root())

def run_env(tmp, base=None):
    """在源码仓库里跑测试用的环境变量：从 base（缺省是服务自己的，不带 FCB*）取，加上两项不许被盖掉的：不写 .pyc、临时文件不放系统临时目录，放 tmp。"""
    env = {k: x for k, x in (base or os.environ).items() if not k.startswith("FCB")}
    env.update(PYTHONDONTWRITEBYTECODE="1", TMPDIR=tmp)
    return env

def pack_selfcheck(src, facts=None):
    """一个包的自检：在源码仓库里跑 tests/test_pack.py，里面有四个样例包（含这一个）的格式校验和能离线跑的那部分测试。返回 (过没过, 没过的说明)，
    说明给主人私聊看，可以带自检输出的原文。
    自检不往源码仓库里写：不写 .pyc（-B 和 PYTHONDONTWRITEBYTECODE=1），临时文件放实例状态目录下跑完就删的随机目录；跑完核对源码树的 git status，
    不干净就当自检没过并说明是哪些（跑自检时出现的还是之前就有的），核对不了也算没过。
    给了 facts（一个字典）就往里记议题草稿用的结构化字段（规矩同批 A）：why 是哪一项没过（nosrc、tree_unknown、scratch_failed、tests_failed、tree_dirty），
    rc 退出码，ran 跑了几个测试，failed 几个没过，new / old 是源码树里跑自检时出现的、之前就有的条数。议题草稿的说明只拿这些拼写死的句子
    （selfcheck_public），说明里的原文一个字不进草稿。"""
    facts = {} if facts is None else facts
    facts.clear()
    if not src or not os.path.isdir(os.path.join(src, "tests")): facts.update(why="nosrc"); return False, tr("upd.pack_nosrc")
    before, why = tree_dirty(src)
    if why: facts.update(why="tree_unknown"); return False, why
    try: tmp = scratch_dir()
    except OSError as e: facts.update(why="scratch_failed"); return False, tr("upd.pack_scratch_failed", err=str(e))
    try:
        rc, out = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", PACK_TESTS, "-q"], 900, run_env(tmp), src)
    finally: fsio.rmdir_under(tmp, scratch_root(), "selfcheck scratch directory")
    ran, failed = re.search(r"^Ran (\d+) tests? in ", out, re.M), re.search(r"^FAILED \((.*)\)", out, re.M)   # 只取数字：unittest 最后那两行里的
    facts.update(why="tests_failed", rc=rc, ran=int(ran.group(1)) if ran else 0, failed=sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", failed.group(1))) if failed else 0)
    text = "" if not rc else out.strip()[-600:]
    after, why = tree_dirty(src)
    if why: facts.update(why="tree_unknown"); return False, why + (("\n" + text) if text else "")
    if not after: return not rc, text
    old, rows = before.splitlines(), after.splitlines()
    facts.update(why="tree_dirty", new=sum(l not in old for l in rows), old=sum(l in old for l in rows))
    rows = "\n".join(tr("upd.pack_row_new" if l not in old else "upd.pack_row_old") + l for l in rows[:20])
    return False, tr("upd.pack_tree_dirty", rows=rows) + (("\n" + text) if text else "")

def pack_files(up):
    """依据的上游文件现在的样子：(哈希对不上的, 还没记哈希的, 取不到的)。一个文件都没记时三个都是空表，调用方按“没记”处理，不说“没变”。"""
    changed, unrecorded, missing = [], [], []
    for path, sha in sorted((up.get("files") or {}).items()):
        if not sha: unrecorded.append(path); continue
        data, why = upstream_read(up, path)
        if why: log.warning("pack upstream file %s not fetched: %s", path, why); missing.append(path)
        elif "sha256:" + hashlib.sha256(data).hexdigest() != sha: changed.append(path)
    return changed, unrecorded, missing

def pack_follow(pid, m, rec, cur, new, meta=None):
    """上游出了比记下的新的版本：先跑这个包的自检，再核对依据的上游文件。都没问题才把记下的版本改成新版（rec["followed"]）；
    哪一步有问题都不动，把没过的记进 rec["fail"]（议题草稿用它）。两种都返回给主人的话。"""
    up = m["upstream"]
    facts = {"why": "manifest"}   # 自检没过时记的是哪一项没过、退出码这些结构化字段：议题草稿只用它们拼说明，原文不进（同批 A）
    ok, detail = (False, m["broken"]) if m.get("broken") else pack_selfcheck((meta or {}).get("source"), facts)
    changed, unrecorded, missing = ([], [], []) if not ok else pack_files(up)
    who = dict(pack=pack_name(m, lang()), upstream=up.get("name", ""), cur=cur, new=new)
    if ok and up.get("files") and not (changed or unrecorded or missing):
        rec["followed"] = new; rec.pop("fail", None)
        return tr("upd.pack_followed", **who)
    rec["fail"] = {"v": new, "from": cur, "step": "selfcheck" if not ok else "files", "detail": detail, **({"facts": dict(facts)} if not ok else {}),
                   "changed": changed, "unrecorded": unrecorded, "missing": missing}
    if not ok: text = tr("upd.pack_fail_self", step=tr("upd.pack_step_manifest") if m.get("broken") else tr("upd.pack_step_self", file=PACK_TESTS), detail=detail, **who)
    else:
        text = tr("upd.pack_fail_files", **who)
        if not up.get("files"): text += "\n" + tr("upd.pack_no_files")
        for key, rows in (("changed", changed), ("unrecorded", unrecorded), ("missing", missing)):
            if rows: text += "\n" + tr("upd.pack_" + key, files=", ".join(rows))
    return text + "".join("\n" + tr("upd.pack_opt_" + k, id=pid) for k in ("skip", "issue"))

def pack_check(pid, m, rec, meta, force):
    """一个包这一拍：上游现在的版本号，和要说给主人的话（没有新版、主人说先不跟的、说过的那一版都返回空串）。上游查不到就抛错，由调用方记下来。"""
    new, why = pack_latest(m["upstream"])
    if why: raise RuntimeError(why)
    cur = rec.get("followed") or m["upstream"].get("version") or ""
    if not newer(new, cur) or new == rec.get("skipped") or (not force and new == rec.get("told")): return new, ""
    return new, pack_follow(pid, m, rec, cur, new, meta)

def packs_tick(meta, tell, force=False, decide=None):
    """查一遍模式包的上游：每天那一拍由 tick 调，/packs check 也调（force：同一版再说一次）。有比记下的新的版本：跑自检、核对依据的文件，
    都没问题才把记下的版本改成新版；有问题不动。两种都告诉主人，同一版只说一次；主人说先不跟的那一版不再提。
    一个包查不到只记日志和决策日志，保留它的上次记录，也不挡别的包。实例没有源码仓库（yonty-bot.json 没写 source）就没有内置的模式包，不查。"""
    if not meta.get("source"): return
    ps = dict(state().get("packs") or {})
    try:
        for pid, m in pack_upstreams(meta).items():
            rec = dict(ps.get(pid) or {})
            try: new, text = pack_check(pid, m, rec, meta, force)
            except Exception as e:
                log.warning("pack %s upstream check failed: %s", pid, e)
                record(decide, "upd.decide_pack", pack=pid, why=f"{type(e).__name__}: {e}"[:200])
            else:
                rec["latest"] = new; ps[pid] = rec
                if text and tell(text): rec["told"] = new
    finally: put(packs=ps, packs_last=time.time())

def pack_note(pid, **kw):
    """改一个包的记录里的几个键，别的包和别的键不动。"""
    with lock:
        ps = state().get("packs") or {}
        put(packs={**ps, pid: {**(ps.get(pid) or {}), **kw}})

def packs_text(ups):
    """/packs 的正文：每个记了上游的包一行，跟着哪一版、上游最新是哪一版。"""
    if not ups: return tr("packs.none")
    ps, out = state().get("packs") or {}, []
    for pid, m in sorted(ups.items()):
        rec, up = ps.get(pid) or {}, m["upstream"]
        cur = rec.get("followed") or up.get("version") or ""
        out.append(tr("packs.row", pack=pack_name(m, lang()), upstream=up.get("name", ""), cur=cur, new=rec.get("latest") or "?",
                      state=tr("packs.state_new") if newer(rec.get("latest"), cur) else ""))
    return "\n".join(out + [tr("packs.usage", names=", ".join(sorted(ups)))])

MARK = "\0up\0"   # 上游仓库是公开的网址时照写：先占位，这一行脱敏完再放回去（说明里写死的 /packs check 也是）
PACK_CHECK = "/packs check"   # 草稿里写死的复现命令，不过脱敏（同批 A）

def _scrub():
    spec = importlib.util.spec_from_file_location("fcb_scrub_updates", os.path.join(ROOT, "scrub.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

scrubber = _scrub()

def scrub(text, source=None):
    """议题草稿的一格过脱敏兜底（网址、ID、用户名、实例目录、源码目录、家目录、别的绝对路径换成记号，密钥类的串打码）：规矩和实现都在 scrub.py，
    批 A 合并后两批共用那一份。依据的上游文件的相对路径（workflow/plan.md 这样）不是绝对路径，照写：草稿本来要说哪几个文件变了。"""
    return scrubber.scrub(text, lang(), ROOT, source)

def issue_path(pid, v): return os.path.join(ISSUE_DIR, f"{pid}-{v}.md")

def issue_repo(cfg=None):
    """议题提交到哪个仓库：updates.issue_repo，看运行中的配置（cfg；没给就读实例的 config.json）。没写这个键是本产品的仓库，写了空串是不要仓库（只给草稿）。"""
    return str((((cfg or inst_cfg()).get("updates") or {}).get("issue_repo", ISSUE_REPO)) or "").strip()

def pack_fail(pid):
    return ((state().get("packs") or {}).get(pid) or {}).get("fail") or {}

WHY = {"nosrc": ("upd.pack_nosrc",), "tree_unknown": ("packs.issue.why_tree_unknown",), "scratch_failed": ("packs.issue.why_scratch_failed",),
       "manifest": ("packs.issue.why_manifest",), "tests_failed": ("packs.issue.why_tests_failed",), "tree_dirty": ("packs.issue.why_tree_dirty", "packs.issue.why_tests_failed")}

def selfcheck_public(m, fail):
    """议题草稿“说明”那一格在自检没过时写什么（规矩同批 A）：只用写死的句子和记录里的结构化字段（pack_selfcheck 记的 facts）拼——哪一项没过、
    退出码、跑了几个测试、几个没过、源码树里多了几条。数字只认整数，原因只认 WHY 里的几个，别的都不取；自检输出的原文（fail 的 detail，只给主人私聊看）
    一个字不进。记录里没有能用的 facts（老记录，或测试、复现脚本手拼的）、原因认不得、要用的数不是整数，都是“原文不进议题”那句。"""
    f = fail.get("facts") if isinstance(fail.get("facts"), dict) else {}
    keys = WHY.get(f.get("why")) if isinstance(f.get("why"), str) else None
    need = ("rc", "ran", "failed") if f.get("why") == "tests_failed" else ("new", "old", "rc") if f.get("why") == "tree_dirty" else ()
    if f.get("why") == "tree_dirty" and f.get("rc"): need += ("ran", "failed")   # 测试没跑完的也算上
    cmd = {"cmd": MARK}   # 写死的 /packs check 同复现命令那一行：先占位，这一格脱敏完再放回去
    if not keys or any(type(f.get(k)) is not int for k in need): return tr("packs.issue.detail_hidden", **cmd)
    if f["why"] == "tree_dirty" and not f["rc"]: keys = keys[:1]
    said = {"packs.issue.why_tests_failed": lambda: tr("packs.issue.why_tests_failed", rc=f["rc"], ran=f["ran"], failed=f["failed"]),
            "packs.issue.why_tree_dirty": lambda: tr("packs.issue.why_tree_dirty", new=f["new"], old=f["old"])}
    why = tr("packs.issue.join").join(said.get(k, lambda: tr(k))() for k in keys)
    step = tr("upd.pack_step_manifest") if f["why"] == "manifest" else tr("upd.pack_step_self", file=PACK_TESTS)
    return tr("packs.issue.selfcheck_public", step=step, why=why, **cmd)

def pack_issue_text(m, fail, meta):
    """议题草稿的正文（规矩同批 A 第 9 条）：只有哪个模式包、上游仓库和目录、从哪版到哪版、系统和架构、哪一步没过和说明、
    哪几个文件有变化、复现用的命令、Yonty Bot 的版本。说明那一格：自检没过时是 selfcheck_public 拼的（写死的句子和结构化字段，自检输出的原文不进），
    核对上游文件没过时是空的（哪几个文件变了另有一行）。除了写死的复现命令，每一格都过 scrub 兜底（标题也过）；
    上游仓库是公开的网址时照写（草稿本来就要写它），是本地仓库的路径就照脱敏。"""
    up = m.get("upstream") or {}
    src = (meta or {}).get("source")
    row = lambda k, v: "| " + tr(k) + " | " + scrub(v, src) + " |"
    files = [tr("packs.issue.f_" + k, files=", ".join(fail.get(k) or [])) for k in ("changed", "unrecorded", "missing") if fail.get(k)]
    repo = up.get("repo") or ""
    public = re.match(r"https?://", repo)
    pack_row = lambda: row("packs.issue.row_pack", tr("packs.issue.v_pack", pack=pack_name(m, lang()), id=m.get("id") or "",
                                                   repo=MARK if public else repo, dir=up.get("dir", ""))).replace(MARK, repo)
    return "\n".join(["# " + scrub(tr("packs.issue.title", pack=pack_name(m, lang()), upstream=up.get("name", ""), v=fail["v"]), src), "",
                      "| " + tr("packs.issue.head") + " | --- |", pack_row(),
                      row("packs.issue.row_version", f"{fail.get('from') or '?'} → {fail['v']}"),
                      row("packs.issue.row_os", f"{platform.system()} {platform.machine()}"),
                      row("packs.issue.row_step", tr("packs.issue.step_" + fail.get("step", "files"))),
                      (row("packs.issue.row_detail", selfcheck_public(m, fail)).replace(MARK, PACK_CHECK) if fail.get("step") == "selfcheck" else row("packs.issue.row_detail", "")),
                      row("packs.issue.row_files", "; ".join(files)),
                      "| " + tr("packs.issue.row_drill") + " | " + PACK_CHECK + " |",   # 写死的命令，不过脱敏（同批 A）
                      row("packs.issue.row_bot", (meta or {}).get("version") or "")])

def pack_issue_draft(pid, meta, tell=None, cfg=None):
    """/packs issue 包：按最近一次没跟上的记录写一份议题草稿，存进实例目录，并私聊发给主人（规矩同批 A 第 9 条）。
    不提交：提交只认主人的 send。"""
    m, fail = pack_upstreams(meta).get(pid) or {"id": pid}, pack_fail(pid)
    if not fail: return tr("packs.issue.none", pack=pack_name(m, lang()), id=pid)
    text = pack_issue_text(m, fail, meta or {})
    os.makedirs(ISSUE_DIR, exist_ok=True); path = issue_path(pid, fail["v"]); fsio.write(path, text)
    repo = issue_repo(cfg)
    head = tr("packs.issue.sent") if not tell or tell(text) else tr("packs.issue.not_sent", path=path)
    return head + "\n" + (tr("packs.issue.no_repo_draft") if not repo else tr("packs.issue.confirm", id=pid, repo=repo))

def gh_path():
    """本机 gh 的绝对路径，只认 agents 的入口（PATH 里只认绝对项，返回真实路径）；找不到返回空串，不按名字去 PATH 找。"""
    spec = importlib.util.spec_from_file_location("fcb_agents_for_updates", os.path.join(ROOT, "agents.py"))
    a = importlib.util.module_from_spec(spec); spec.loader.exec_module(a)
    return a._exe("gh") or ""

def pack_issue_send(pid, cfg=None):
    """/packs issue 包 send：主人看过草稿、在私聊里回了才到这里，用本机的 gh 把存着的草稿提交到 updates.issue_repo。
    没草稿、没配仓库、gh 没装或没登录：都不提交，说清怎么办。"""
    fail = pack_fail(pid)
    path = issue_path(pid, fail.get("v") or "")
    if not fail or not os.path.exists(path): return tr("packs.issue.no_draft", id=pid)
    repo = issue_repo(cfg)
    if not repo: return tr("packs.issue.no_repo", path=path)
    gh = gh_path()
    if not gh or run([gh, "auth", "status"], 30)[0]: return tr("packs.issue.gh_missing", path=path)
    with open(path, encoding="utf-8") as f: title = f.readline().strip().lstrip("#").strip()
    rc, out = run([gh, "issue", "create", "--repo", repo, "--title", title, "--body-file", path], 60)
    if rc: return tr("packs.issue.gh_failed", tail=out.strip()[-300:])
    pack_note(pid, submitted=fail["v"])
    return tr("packs.issue.submitted", url=next((w for w in out.split() if w.startswith("http")), repo))

def packs_command(text, meta, tell, cfg=None):
    """/packs、/packs check、/packs skip 包、/packs issue 包 [send]。只有主人私聊能用：bridge_commands 先拦，这里不认身份。
    cfg 是运行中的配置：提交议题到哪个仓库以它为准。"""
    a = text.split()[1:]
    ups = pack_upstreams(meta)
    if not a: return packs_text(ups)
    if (a[0] not in ("check", "skip", "issue") or (a[0] == "check" and len(a) != 1)
            or (a[0] != "check" and (len(a) < 2 or a[1] not in ups)) or (a[0] == "skip" and len(a) != 2)
            or (a[0] == "issue" and (len(a) not in (2, 3) or (len(a) == 3 and a[2] != "send")))):
        return tr("packs.usage", names=", ".join(sorted(ups)))
    if a[0] == "check":
        go = lambda: (packs_tick(meta, tell, force=True), tell(tr("packs.checked") + "\n" + packs_text(pack_upstreams(meta))))[1]
        start = globals().get("bg_start")
        if start: start("yb-bg-packs-check", go)
        else: threading.Thread(target=go, daemon=True, name="yb-bg-packs-check").start()
        return tr("packs.checking")
    pid = a[1]
    if a[0] == "issue": return pack_issue_send(pid, cfg) if len(a) == 3 else pack_issue_draft(pid, meta, tell, cfg)
    rec, new = ((state().get("packs") or {}).get(pid) or {}), (((state().get("packs") or {}).get(pid) or {}).get("latest")) or ""
    cur = rec.get("followed") or ups[pid]["upstream"].get("version") or ""
    if not newer(new, cur): return tr("packs.skip_none", pack=pack_name(ups[pid], lang()))
    pack_note(pid, skipped=new)
    return tr("packs.skip_done", pack=pack_name(ups[pid], lang()), v=new)

# ---------- /status ----------
def status_line(meta):
    """/status 里 Yonty Bot 自己有新版的那一行；没有新版、或停在现在的版本，返回空串。只读已存的记录，不跑程序。
    跟在跑的版本（yonty-bot.json 的 version）比，不跟记录里的 current 比：升完重启以后记录要到下次查才更新。"""
    s = state(); x = (s.get("info") or {}).get("yonty-bot") or {}
    if "yonty-bot" in (s.get("pin") or {}) or not newer(x.get("latest"), meta.get("version")): return ""
    return tr("upd.status_new", v=x["latest"])

# ---------- /updates ----------
def list_text():
    s = state(); info = s.get("info") or {}
    if not info: return "还没查过更新，发 /updates check 现在查。"
    todo = [n for n, x in info.items() if newer(x.get("latest"), x.get("current"))]
    out = [f"{len(todo)} 个有新版。" if todo else "都是最新。"]
    for n, x in info.items():
        pin, bad = (s.get("pin") or {}).get(n), x.get("latest") in (s.get("failed") or {}).get(n, [])
        out.append(f"· {n} {x['current'] or '？'}" + (f" → {x['latest']}" if n in todo else "") + ("（不自动更新）" if pin else "（装过没成）" if bad and n in todo else ""))
    out.append(f"自动装补丁版：{'开' if s.get('auto', True) else '关'}，上次查 {tzone.strftime('%m-%d %H:%M', inst_cfg(), s.get('last', 0))}")
    out.append("/updates check｜on｜off｜pin 名字｜unpin 名字｜up 名字")
    return "\n".join(out)

def command(text, meta, tell, upgrade):
    """/updates …（只给主人私聊用）。要等的放到后台做，做完再说。"""
    a = text.split()[1:]
    if not a: return list_text()
    def bg(f):
        start = globals().get("bg_start")
        if start: return start("yb-bg-updates-command", lambda: tell(f()))
        return threading.Thread(target=lambda: tell(f()), daemon=True, name="yb-bg-updates-command").start()
    if a[0] == "check": bg(lambda: (check(meta), list_text())[1]); return "在查。"
    if a[0] in ("on", "off") and len(a) == 1: put(auto=a[0] == "on"); return "补丁版自动装：" + ("开" if a[0] == "on" else "关")
    names = ["yonty-bot"] + list(TOOLS)
    if a[0] not in ("pin", "unpin", "up") or len(a) != 2 or a[1] not in names:
        return "写法：/updates check｜on｜off｜pin 名字｜unpin 名字｜up 名字。名字：" + "、".join(names)
    n, s = a[1], state()
    if a[0] == "pin": note("pin", n, (s.get("info") or {}).get(n, {}).get("current") or True); return f"{n} 停在现在的版本，不提醒也不自动装。"
    if a[0] == "unpin":
        with lock: put(pin={k: v for k, v in state().get("pin", {}).items() if k != n})
        return f"{n} 恢复更新。"
    x = (s.get("info") or {}).get(n)
    if n == "yonty-bot": return upgrade()
    if TOOLS[n].get("note"): return f"{n} {TOOLS[n]['note']}，这里不装。"
    if not x or not newer(x["latest"], x["current"]): return f"{n} 没有新版。"
    if n in (s.get("pin") or {}): return f"{n} 停在现在的版本，先发 /updates unpin {n}。"
    bg(lambda: (lambda r: ("装好了：" if r[0] else "没装成：") + r[1])(apply(n, x["latest"], meta)))
    return f"开始装 {n} {x['latest']}" + ("，要跑完整测试和缓存检查，十来分钟。" if n == "claude" else "。")
