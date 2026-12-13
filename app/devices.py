#!/usr/bin/env python3
"""设备租约和设备命令的红线检查（方案 4.8）。

Input:  实例 config.json 的 devices：[{"name", "match"（调用命令的正则，锚定命令开头）, "reset", "release", "idle_max_min"}]；
        钩子进程的环境变量（FCB_TASK_ID、FCB_OWNER、FCB_PRIVATE、FCB_CHAT_ID、FCB_SCOPE）；state/tasks/<id>/task.json
Output: check() 给 hooks/device_guard.py 用；租约文件 state/devices/<名字>.json（存在即被占）；tick() 释放过期租约
Pos:    钩子按文件路径 import 本模块；bridge 每拍调 tick()，聊天一轮结束调 release_holder()。设备侧包装脚本是红线的主防线，这里是第二道
"""
import importlib.util, itertools, json, os, re, shlex, subprocess, sys, time, types

ROOT = os.path.dirname(os.path.abspath(__file__))


def _mod(name):
    p = os.path.join(ROOT, name + ".py")
    if name in ("fsio", "wfpath"):
        st = os.stat(p)
        key = "yb_" + name + "_file:{}:{}:{}:{}:{}".format(st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, os.path.dirname(os.path.realpath(p)))
        m = sys.modules.get(key)
        if m is not None: return m
        spec = importlib.util.spec_from_file_location(key, p)
    else:
        spec = importlib.util.spec_from_file_location("fcb_dev_" + name, p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    if name in ("fsio", "wfpath"): sys.modules[key] = m
    return m


fsio, outbox, wfpath = _mod("fsio"), _mod("outbox"), _mod("wfpath")
DIR = os.path.join(ROOT, "state", "devices")
CHAT_MAX_CALLS, CHAT_MAX_S, IDLE_CAP_S = 10, 180, 7200
# 运行 claude、npx @anthropic-ai/claude-code、node …/claude-code/cli.js、打开 claude.ai 都算：设备命令里出现 claude 或 anthropic 字样就拦
REDLINE = re.compile(r"claude|anthropic", re.I)
# 设备命令里的变量和命令替换：同一条命令里赋过的字面值、几个固定的环境变量、几个只会输出数字或固定文字的命令算得出来，放行；
# 别的算不出最终在设备上跑的是什么，拦（剩下 DYNAMIC 匹配得到的就是算不出的）
SAFE_VAR = re.compile(r"\$(?:\{(HOME|USER|LOGNAME|HOSTNAME)\}|(HOME|USER|LOGNAME|HOSTNAME)(?!\w)|[?$#!])")
SAFE_SUB = re.compile(r"(?:\$\(|`)\s*(?:date(?: -u)?(?: [\"']?\+(?:%[-_0^#]?[A-Ya-z%]|[-:_./ T0-9])+[\"']?)?|whoami|hostname|id -u|uname(?: -[smr])?"
                      r"|uuidgen|nproc|mktemp(?: -d)?|seq(?: \d+){1,3})\s*(?:\)|`)|\$\(\([\d\s+*/%-]+\)\)")
SAFE_REDEF = re.compile(r"(?:^|[\s;&|({])(?:alias|source|function|eval|set(?!\s+[-+][a-z]+(?:\s+pipefail)?[ \t]*(?:[;&\n]|$))|enable|hash|trap|read|mapfile|readarray|getopts|typeset|declare|\.)\s|\(\s*\)|\bPATH=|\bprintf\s+-v")
DYNAMIC = re.compile(r"\$[({A-Za-z_0-9@*-]|`|[<>]\(")
FOR = re.compile(r"\bfor\s+([A-Za-z_]\w*)\s+in\s+([^;\n]*)")
VARIANTS = 64
# 设备命令名出现在这些命令的参数里，才算普通用途（搜索、查看、写进提交说明）；别的命令带着设备名，分不清是不是在调用，一律按设备命令处理
PLAIN = {"echo", "printf", "grep", "egrep", "fgrep", "cat", "head", "tail", "wc", "ls", "ll", "stat", "file", "cd", "pushd", "popd", "mkdir", "touch",
         "which", "type", "whereis", "tree", "du", "df", "diff", "cmp", "cut", "uniq", "jq", "basename", "dirname", "realpath", "readlink", "pwd", "date",
         "test", "[", "[[", "true", "false", ":", "lark-cli", "wecom-cli", "seq", "sleep", "kill", "pgrep", "rmdir"}
PLAIN_RX = re.compile(r"rg\b(?!.*\s--pre\b)|find\b(?!.*\s-(?:exec|execdir|ok|okdir|delete|fprint\w*)\b)|sed\s+-n\s+[\d,$p'\"]+(?:\s|$)|command\s+-[vV]\s"
                      r"|git\s+(?:-C\s+\S+\s+)?(?:commit|log|show|diff|status|add|grep|branch|push|fetch|pull|tag|blame|ls-files|rev-parse|mv|rm|restore|switch|merge|checkout)\b"
                      r"(?!.*\s(?:-O|-x|--exec\b|--open-files-in-pager|--upload-pack|--receive-pack|--ext-diff|--textconv))(?!.*\bext::)"
                      r"|gh\s+(?:pr|issue|run|repo|api|release)\b")
RUNNERS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "xargs", "parallel", "ssh"}
# 换行、管道之外还能让文字变成命令的写法：整条命令里有，设备名出现在哪儿都不算普通用途
REBIND = re.compile(r"(?:^|[\s;&|({])(?:alias|function|hash|enable|trap|coproc|complete)\s|\w\s*\(\s*\)")
KEYWORD = re.compile(r"^(?:(?:do|then|else|elif|if|while|until|time)\s+|[({!]\s*|(?:case\s+\S+\s+in\s+)|[^\s()]*\)\s+)+")
LITERAL_SUB = re.compile(r"(?:\$\(|`)\s*(?:printf|echo)(?:\s+-n)?\s+([\"']?)([\w./@:-]+)\1\s*(?:\)|`)")
EMPTY = re.compile(r"\$\{[^}]*\}|\$\w+|\$[@*#?!-]|\$\([^()]*\)|`[^`]*`")
START = re.compile(r"(?:^|(?<=[\s/=,:;(){}\[\]!@|&<>$`]))(?=\S)")
PREFIX =re.compile(r"^(?:(?:do|then|else|elif|if|while|until)\s+|(?:env|nohup|exec|time|command(?!\s+-[vV]\b)|sudo)(?:\s+-\S+)*\s+|[A-Za-z_]\w*=\S*\s+|[({!]\s*)+")


def config_read():
    """实例配置和读取错误。命令红线检查用这一个入口；读不了不能让设备规则凭空消失。"""
    try:
        with open(os.environ.get("FCB_CONFIG") or os.path.join(ROOT, "config.json")) as f: return json.load(f), ""
    except Exception as e:
        return {}, str(e)


def config():
    return config_read()[0]


def segments(cmd, raw=False):
    """按 && || ; | & 换行拆成几段（引号里的不拆）。raw：前面套的 env、赋值之类不去掉。"""
    out, cur, q, i = [], "", None, 0
    while i < len(cmd):
        c = cmd[i]
        if q:
            cur += c
            if c == q: q = None
        elif c in "'\"":
            q = c; cur += c
        elif cmd.startswith("&&", i) or cmd.startswith("||", i):
            out.append(cur); cur = ""; i += 2; continue
        elif c in ";|&\n":
            out.append(cur); cur = ""
        else:
            cur += c
        i += 1
    out.append(cur)
    return [s.strip() if raw else PREFIX.sub("", s.strip()) for s in out if s.strip()]


WRAP = re.compile(r"^(?:(?:ba|z|da|k)?sh|env\s+(?:ba|z|da)?sh)\s+(?:-[a-zA-Z]+\s+)*-[a-zA-Z]*c[a-zA-Z]*\s+(.+)$|^eval\s+(.+)$", re.S)
ASSIGN = re.compile(r"(?:^|[;&|\s({\"'])(?:export\s+|local\s+|readonly\s+)?([A-Za-z_]\w*)=((?:\$\([^()]*\)|`[^`]*`|\"[^\"]*\"|'[^']*'|[^\s;&|\"'`])*)")
INDIRECT = re.compile(r"^(?:\$|`)")


def expand(cmd, depth=0):
    """把命令展开成要检查的几段：先代入同一条命令里赋过值的变量（D=devcli; $D …），再拆开 sh -c '…'、bash -c、eval 包的那一层。
    一个变量有几个可能的值（先后赋值、for 列表、在设备那头没这个变量所以是空），每种都展开一遍。"""
    out = []
    for c in variants((cmd or "").replace("\\\n", "")): out += _expand(c, depth)
    return list(dict.fromkeys(out))


def values(cmd):
    """同一条命令里给得出字面值的变量：{名字: [可能的值]}。还用别的办法赋值（read、+=、printf -v、for 通配符）的不算，留着当算不出。"""
    vs, n = {}, {}
    for k, v in ASSIGN.findall(cmd): vs.setdefault(k, []).append(v.strip("\"'")); n[k] = n.get(k, 0) + 1
    for k, ws in FOR.findall(cmd):
        n[k] = n.get(k, 0) + 1
        vs.setdefault(k, []).extend(["$_"] if re.search(r"[*?\[{]", ws) else [w.strip("\"'") for w in ws.split()])
    redef = redefines(cmd)
    for k in vs:   # 另有办法赋值：加一个“算不出”的值，用到它的设备命令就拦
        if redef or re.search(r"\b" + k + r"(?:\+=|\[)|\{" + k + r":?=", cmd): vs[k].append("$_")
    return vs


def redefines(cmd):
    """同一条命令里有没有能改掉变量、命令含义的写法（引号、反斜杠拆开的也算）。"""
    return bool(SAFE_REDEF.search(re.sub(r"[\"'\\]", "", cmd)))


def variants(cmd):
    vs = values(cmd)
    used = [k for k in vs if re.search(r"\$\{?" + k + r"(?!\w)", cmd)]
    if not used: return [cmd]
    opts = [list(dict.fromkeys(vs[k] + [""])) for k in used]
    total = 1
    for o in opts: total *= len(o)
    if total > VARIANTS: opts = [["$_"] if len(o) > 2 else o for o in opts][:6]; used = used[:6]
    out = []
    for combo in itertools.product(*opts):
        c = cmd
        for _ in range(3):   # 值里可能还引用别的变量
            for k, v in sorted(zip(used, combo), key=lambda kv: -len(kv[0])):
                c = re.sub(r"\$\{" + k + r"\}|\$" + k + r"(?!\w)", lambda m: v, c)
        out.append(c)
    return out


def unknown(s, cmd):
    """设备命令段最终跑什么：返回 (去掉算得出的部分之后要查红线的几种文字, 还有没有算不出的)。"""
    if not DYNAMIC.search(s) and not SAFE_VAR.search(s) and not ansi(s): return [s], False
    if redefines(cmd): return [s], True   # 同一条命令里能改掉“固定值”的含义
    texts = [SAFE_VAR.sub(x, SAFE_SUB.sub(x, s)) for x in ("", "0")]   # 空：设备那头可能没有这个变量或命令
    return texts, bool(DYNAMIC.search(texts[0])) or ansi(s)


def ansi(s):
    """有没有 $'…'（能用转义拼出任何文字）。单引号里的 $ 后面跟收尾的引号不算（grep 'x$'）。"""
    q, i = None, 0
    while i < len(s):
        if q != "'" and s[i] == "\\": i += 2; continue
        if q != "'" and s.startswith("$'", i): return True
        if q: q = None if s[i] == q else q
        elif s[i] in "'\"": q = s[i]
        i += 1
    return False


def _expand(cmd, depth):
    out = []
    for s in segments(cmd):
        m = WRAP.match(s)
        if m and depth < 4:
            inner = m.group(1) or m.group(2)
            try: inner = " ".join(shlex.split(inner)) if inner.strip()[:1] in "'\"" else inner
            except ValueError: pass
            out += expand(inner, depth + 1)
        else:
            out.append(s)
    return out


def inner(s, depth=0):
    """$(…)、反引号、<(…)、>(…) 里的命令，一层层拆出来。"""
    out, i = [], 0
    while i < len(s) and depth < 4:
        if s[i] == "`":
            j = s.find("`", i + 1)
            if j < 0: break
            out.append(s[i + 1:j]); i = j + 1; continue
        if s[i:i + 2] in ("$(", "<(", ">("):
            n, j = 1, i + 2
            while j < len(s) and n: n += {"(": 1, ")": -1}.get(s[j], 0); j += 1
            out.append(s[i + 2:j - 1 if not n else j]); i += 2; continue
        i += 1
    return [x for y in out for x in [y] + inner(y, depth + 1)]


def flatten(s):
    """去掉引号和反斜杠、还原 $'…'、把空白压成一个：d'ev'cli、de\\vcli、$'\\x64evcli' 都还原成 devcli。"""
    def ansi_c(m):
        try: return m.group(1).encode("latin-1", "replace").decode("unicode_escape")
        except UnicodeDecodeError: return m.group(1)
    s = LITERAL_SUB.sub(lambda m: m.group(2), re.sub(r"\$'((?:[^'\\]|\\.)*)'", ansi_c, s))
    return re.sub(r"\s+", " ", re.sub(r"[\"'\\]", "", s)).strip()


def mentions(s, d):
    """这段文字的哪个词的开头能匹配设备的调用正则（绝对路径看最后一级）。空变量、空替换拆开的（dev${X}cli）也看。"""
    for f in dict.fromkeys((flatten(s), flatten(EMPTY.sub("", LITERAL_SUB.sub(lambda m: m.group(2), s))))):
        for m in START.finditer(f):
            p = m.start()
            if p and f[p - 1] == "/" and "/" in f[p:].split(" ")[0]: continue   # 路径中间的一级目录，不是在调用它
            if re.match(d["match"], f[p:]): return True
    return False


def head_of(s):
    """(去掉关键字和前面的赋值之后的段, 前面的赋值)。"""
    s, pre = KEYWORD.sub("", s.strip()), ""
    while True:
        m = re.match(r"^[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|[^\s\"'])*\s+", s)
        if not m: return s, pre
        pre += m.group(0); s = s[m.end():]


def ordinary(raw, d):
    """这一段带着设备名，但能确定只是普通用途：注释、搜索、查看、写进提交说明、给一个普通变量赋值（用到的地方另外代入检查）。"""
    s, pre = head_of(raw)
    if s.startswith("#"): return True
    if re.match(r"^[A-Za-z_]\w*=\"?(?:\$\([^()]*\)|`[^`]*`)\"?$", KEYWORD.sub("", raw.strip())): return True   # X=$(…)：里面的命令单独拆出来查
    if pre and mentions(pre, d): return False   # GIT_PAGER=devcli git log
    m = re.match(r"^([A-Za-z_]\w*)=(?:\"[^\"]*\"|'[^']*'|[^\s\"'])*$", s)
    if m: return not re.search(r"PAGER|EDITOR|VISUAL|SHELL|BROWSER|CMD|COMMAND|SSH|ENV|PROMPT|PATH|IFS", m.group(1), re.I)
    w = s.split(None, 1)[0] if s else ""
    name = w.rsplit("/", 1)[-1] if w.startswith(("/bin/", "/usr/bin/")) else w
    return name in PLAIN or bool(PLAIN_RX.match(s))


def runs_text(raws, cmd):
    """整条命令里有没有把文字当命令跑的：套在任何东西后面的 shell、xargs、ssh，eval、source，拿变量或替换当命令，改名（alias、函数）。"""
    if REBIND.search(cmd): return True
    for r in raws:
        s, _ = head_of(r)
        ws = [w.rsplit("/", 1)[-1] for w in re.sub(r"[\"'\\]", "", s).split()]
        if not ws: continue
        if ws[0] in (".", "source", "eval") or ws[0][:1] in "$`": return True
        if ws[0] not in PLAIN and not PLAIN_RX.match(s) and set(ws) & RUNNERS: return True
    return False


def calls(cmd, devs):
    """命令里哪几段是在调用设备：(设备, 段, 是不是直接写在命令开头)。文字里出现设备命令名、又没法确定是普通用途的，都算。
    timeout、nice、setsid、xargs、ssh、env -u、sudo -u 套在前面的，$(…)、反引号、引号、反斜杠、绝对路径、函数体、case、变量里的都认得到；
    只是搜索、查看设备名的不算，除非同一条命令里还有把文字当命令跑的写法。"""
    devs = [d for d in devs if d.get("match")]
    if not devs: return []
    raws, flat = [], (cmd or "").replace("\\\n", "")
    for c in variants(flat):
        for text in [c] + inner(c): raws += segments(text, raw=True)
    raws = list(dict.fromkeys(raws))
    runs, out = runs_text(raws, flat), []
    for s in expand(cmd):   # 变量代入、sh -c 拆开之后写在段首的
        for d in devs:
            if re.match(d["match"], s): out.append((d, s, True))
    for s in raws:
        for d in devs:
            if mentions(s, d) and (runs or not ordinary(s, d)) and not any(x is d and t == PREFIX.sub("", s.strip()) for x, t, _ in out):
                out.append((d, s, False))
    return out


def _path(name): return os.path.join(DIR, re.sub(r"[^\w.-]", "_", name) + ".json")


def lease(name):
    try:
        with open(_path(name)) as f: return json.load(f)
    except Exception:
        return None


def _write(name, obj):
    """租约文件里没有成员引用：name 是设备名，holder 是 "task:任务号"，label 是任务短名，queue 里排的也是 holder。
    所以不接 members.check_refs（它按成员引用字段表查）；租约归谁看任务记录，不看成员。"""
    os.makedirs(DIR, exist_ok=True)
    fsio.write_json(_path(name), obj)


def release(name, cfg=None):
    """删掉租约，跑实例配置的释放命令（清掉认领的标签页之类）。返回原来的租约。"""
    l = lease(name)
    try: os.remove(_path(name))
    except FileNotFoundError: return None
    d = next((d for d in (cfg or config()).get("devices") or [] if d.get("name") == l.get("name", name)), {})
    if d.get("release"):
        try: subprocess.run(d["release"], shell=True, timeout=60, capture_output=True, stdin=subprocess.DEVNULL)
        except Exception: pass
    return l


def _task(tid):
    try:
        with open(os.path.join(ROOT, "state", "tasks", str(tid), "task.json")) as f: return json.load(f)
    except Exception:
        return None


def _effective(t):
    """这次设备调用的有效范围：钩子和箱内服务都只过 members.effective_scope。返回 (范围 dict, 拒绝理由)。"""
    try: return _mod("members").effective_scope(types.SimpleNamespace(ROOT=ROOT), t), ""
    except ValueError as e: return None, str(e)


def who(env):
    """(占用者, 显示名, 是不是聊天, 能用的设备（None 是都能用）, 拒绝理由, 成员范围要不要每次重问服务)。身份看任务记录和服务填的环境变量，不看命令文字。"""
    tid = env.get("FCB_TASK_ID")
    if tid:
        t = _task(tid) or {}
        label = f"{t.get('project') or 'task'}#{t.get('num') or tid}"
        if t.get("member") or t.get("scope") or t.get("schedule"):
            es, err = _effective(t)
            if err: return None, "", False, None, err, False
            if es.get("restricted") and es.get("devices") is not None:   # devices 是 None：设备这项不带范围（只为搭沙箱的空范围），落到下面照主人链判，同 origin/main
                return f"task:{tid}", label, False, set(es.get("devices") or []), None, bool(es.get("member"))
        if not (t.get("requester") or {}).get("owner"):
            return None, "", False, None, wfpath.tr_cfg("devices.owner_only_task", config()), False
        return f"task:{tid}", label, False, None, None, False
    if env.get("FCB_OWNER") == "1" and env.get("FCB_PRIVATE") == "1":
        return f"chat:{env.get('FCB_CHAT_ID', '')}", wfpath.tr_cfg("devices.owner_chat_label", config()), True, None, None, False
    return None, "", False, None, wfpath.tr_cfg("devices.owner_only_chat", config()), False


def stale(l, now):
    h = l.get("holder", "")
    if h.startswith("chat:"): return now - l.get("last", 0) > CHAT_MAX_S
    t = _task(h[5:]) if h.startswith("task:") else None
    if not t or t.get("status") not in ("running", "waiting"): return True
    cap = min(IDLE_CAP_S, (l.get("idle_max_min") or 120) * 60)
    return t.get("status") == "waiting" and now - l.get("last", 0) > cap


CMD_MAX, SCAN_S = 64 * 1024, 10   # 命令最长多少字符、最多查多少秒：查不完就拦，不拖到钩子超时被放行

def check(cmd, env=None, now=None, scanned=lambda: None):
    """返回 (0, "") 放行，或 (2, 理由)。scanned：看完命令文字、开始取租约之前调一次（钩子用它停掉计时）。"""
    env = os.environ if env is None else env
    cfg, cfg_error = config_read()
    if cfg_error: return 2, wfpath.config_read_line(cfg_error)
    devs = cfg.get("devices") or []
    bad = [p for p in wfpath.regex_problems(cfg) if p["key"].startswith("devices")]
    if bad:
        return 2, wfpath.regex_problem_line(bad[0], wfpath.cfg_lang(cfg))
    if devs and len(cmd or "") > CMD_MAX:
        return 2, wfpath.tr_cfg("devices.cmd_too_long", cfg, n=len(cmd), max=CMD_MAX)
    hits = calls(cmd or "", devs)
    if devs and REDLINE.search(cmd or "") and any(INDIRECT.match(s) for s in expand(cmd or "")):
        return 2, wfpath.tr_cfg("devices.redline_indirect", cfg)
    if not hits: scanned(); return 0, ""
    loose = bool(re.search(r"(?<!\|)\|(?!\|)|<<|[<>]\(", cmd))   # 管道、heredoc 喂进去的文字也可能在设备上跑
    for d, s, direct in hits:
        texts, dyn = unknown(s, cmd)
        dyn = dyn or bool(re.search(r"\b(?:xargs|parallel)\b", s))   # 参数从标准输入来，算不出
        whole = [cmd, flatten(cmd)] + variants(cmd) if loose or not direct or len(texts) > 1 else []   # 不是直接写在命令开头的（套着别的、函数、case、替换里），查整条
        bare = [re.sub(r"[\"'\\]", "", x) for x in [s, flatten(s), *texts, *whole]]   # 引号、反斜杠拆开的（'cl''aude'、cl\aude）拼回去再查
        if any(REDLINE.search(x) for x in bare):
            return 2, wfpath.tr_cfg("devices.redline_claude", cfg, name=d["name"])
        if dyn:
            return 2, wfpath.tr_cfg("devices.redline_dynamic", cfg, name=d["name"])
    scanned()
    holder, label, chat, allow, err, recheck = who(env)
    if err: return 2, err
    now = now or time.time()
    tid = outbox.in_box(ROOT)
    for d in {d["name"]: d for d, *_ in hits}.values():
        if tid: rc, msg = box_lease(tid, d["name"], allow, recheck)
        else: rc, msg = acquire(d, holder, label, chat, allow, now, cfg)
        if rc: return rc, msg
    return 0, ""


def box_lease(tid, name, allow, recheck=False):
    """定时运行的沙箱里看不到租约文件：请求进发件箱，服务按任务的范围在箱外取租约；记下了才放行。成员范围会变：同一轮也每次重新问服务，不复用收回前的回执。"""
    t = _task(tid) or {}
    es, es_err = _effective(t) if t.get("member") or t.get("scope") or t.get("schedule") else (None, "")
    if es is not None: recheck = bool(es.get("member"))
    elif es_err: recheck = True   # 判不了就不信旧回执：交给服务按同一个算法拒
    d = os.path.join(ROOT, "state", "tasks", str(tid))
    if not recheck and any(a.get("op") == "lease" and a.get("device") == name and a.get("ok") and a.get("turn") == t.get("turn")
                           for a in outbox._rows(os.path.join(d, "outbox.ack.jsonl"))): return 0, ""
    try: a = outbox.request(d, {"op": "lease", "device": name}, min(40, float((config().get("tasks") or {}).get("outbox_wait_s", 40))))
    except OSError as e: return 2, wfpath.tr_cfg("devices.lease_write_failed", config(), name=name, err=e)
    if a is None: return 2, wfpath.tr_cfg("devices.lease_no_ack", config(), name=name)
    return (0, "") if a.get("ok") else (2, a.get("msg") or wfpath.tr_cfg("devices.lease_denied", config()))


def take(t, name, allow, now=None):
    """服务在箱外替定时任务取租约：身份和范围看任务记录。"""
    cfg, cfg_error = config_read()
    if cfg_error: return 2, wfpath.config_read_line(cfg_error)
    d = next((d for d in cfg.get("devices") or [] if d.get("name") == name), None)
    if not d: return 2, wfpath.tr_cfg("devices.no_such", cfg, name=name)
    return acquire(d, f"task:{t['id']}", f"{t.get('project') or 'task'}#{t.get('num') or t['id']}", False, allow, now or time.time(), cfg)


def acquire(d, holder, label, chat, allow, now, cfg):
    name = d["name"]
    if allow is not None and name not in allow: return 2, wfpath.tr_cfg("devices.out_of_scope", cfg, name=name)
    l = lease(name)
    if l and l.get("holder") != holder:
        if stale(l, now):
            release(name, cfg); l = None
        else:
            q = l.get("queue") or []
            if holder not in q: q.append(holder); l["queue"] = q; _write(name, l)
            return 2, (wfpath.tr_cfg("devices.busy_queue", cfg, name=name, label=l.get("label"), n=q.index(holder) + 1)
                       + (wfpath.tr_cfg("devices.busy_chat", cfg) if chat else wfpath.tr_cfg("devices.busy_task", cfg)))
    if not l:
        l = {"name": name, "holder": holder, "label": label, "since": now, "count": 0, "chat": chat,
             "idle_max_min": d.get("idle_max_min") or 120}
    l["count"] = l.get("count", 0) + 1; l["last"] = now
    _write(name, l)
    if chat and (l["count"] > CHAT_MAX_CALLS or now - l["since"] > CHAT_MAX_S):
        return 2, wfpath.tr_cfg("devices.chat_cap", cfg, calls=CHAT_MAX_CALLS, mins=CHAT_MAX_S // 60)
    return 0, ""


def mcp_check(server, tool_input):
    """设备的 MCP 路径（devices[].mcp 写的服务器名）：参数里有 claude 或 claude.ai 一律拦。返回 (0, "") 或 (2, 理由)。"""
    cfg, cfg_error = config_read()
    if cfg_error: return 2, wfpath.config_read_line(cfg_error)
    for d in cfg.get("devices") or []:
        if d.get("mcp") and d["mcp"] == server and REDLINE.search(json.dumps(tool_input, ensure_ascii=False)):
            return 2, wfpath.tr_cfg("devices.redline_mcp", cfg, name=d["name"])
    return 0, ""


def leases():
    if not os.path.isdir(DIR): return []
    return [x for x in (lease(f[:-5]) for f in sorted(os.listdir(DIR)) if f.endswith(".json")) if x]


def tick(notify=None, now=None):
    """释放过期的租约（占用的任务离开进行中、等回复超过空闲上限、聊天会话 3 分钟没动）；排队的任务收到“设备空了”。"""
    now = now or time.time()
    cfg, out = config(), []
    for l in leases():
        if stale(l, now):
            release(l["name"], cfg); out.append(l["name"])
            for h in l.get("queue") or []:
                if h.startswith("task:") and notify: notify(int(h[5:]), wfpath.tr_cfg("devices.free_notice", cfg, name=l["name"]))
    return out


def release_holder(holder):
    for l in leases():
        if l.get("holder") == holder: release(l["name"])
