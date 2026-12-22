#!/usr/bin/env python3
"""按 config.json 生成或更新一个 IM 机器人实例（飞书、企业微信、内置 app 客户端，可同时启用）。

Input:  实例目录（里面要有 config.json，样例见 app/config.example.json）
Output: 在实例目录写 bridge.py、tasks.py、hooks/（含 hooks/git/ 钩子分发器）、rules.md、claude-settings.json、服务文件（Linux: systemd 用户服务，起 bridge 之前先用 ExecStartPre 调 scripts/recover_install.py 按换入日志回滚；macOS: launchd plist）；
        启用企微时另写 wecom_gateway.mjs、package.json 并安装 @wecom/aibot-node-sdk；启用飞书共享网关时在实例 channels/feishu_gateway 里 npm ci 装官方 SDK
Pos:    Yonty Bot 的生成器
用法:   python3 scaffold.py <实例目录> [--rules | --rules-done] [--no-npm] [--confirm-cross-im]
        已有 rules.md 时，把模板的改动逐处合进去，实例改过的那一处不动并列出来；加 --rules 按模板整份重写；手工合完后加 --rules-done 记下已合。
        config.json 打开 cross_im_read 时，第一次生成要加 --confirm-cross-im（先把提醒给主人看、主人同意后再加）
"""
import difflib, fcntl, importlib.util, json, os, platform, re, shlex, shutil, subprocess, sys, tempfile

if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
    print(__doc__.strip()); sys.exit(0)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = os.path.join(ROOT, "app")
VERSION = open(os.path.join(ROOT, "VERSION"), encoding="utf-8").read().strip()
if len(sys.argv) < 2: sys.exit(__doc__)
INST = os.path.abspath(os.path.expanduser(sys.argv[1]))
HOME = os.path.expanduser("~")
X = lambda p: HOME + p[1:] if p.startswith("~") else p
CFG_FILE = os.path.join(INST, "config.json")
IS_MAC = platform.system() == "Darwin"


def _load_wfpath():
    p = os.path.join(T, "wfpath.py")
    spec = importlib.util.spec_from_file_location("wfpath_scaffold", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


wfpath = _load_wfpath()


def _load_manifest():
    """软链清单只认 scripts/scaffold_manifest.py：setup 向导按文件路径读同一份，不靠 import 路径或语法树。"""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scaffold_manifest.py")
    spec = importlib.util.spec_from_file_location("scaffold_manifest", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


manifest = _load_manifest()
CODE, CODE_DIRS, HOOKS, INSTANCE_LINKS = manifest.CODE, manifest.CODE_DIRS, manifest.HOOKS, manifest.INSTANCE_LINKS
RETIRED = manifest.RETIRED


def _load_platforms():
    """代码平台登记表（app/platforms 是包）：动作样例按平台能力取，不在生成器里写平台自己的命令形状。"""
    root = os.path.join(T, "platforms")
    path = os.path.join(root, "__init__.py")
    mod = "yb_platforms_scaffold_" + str(abs(hash(path)))
    spec = importlib.util.spec_from_file_location(mod, path, submodule_search_locations=[root])
    m = importlib.util.module_from_spec(spec)
    sys.modules[mod] = m
    spec.loader.exec_module(m)
    return m


platforms = _load_platforms()


def _review_action():
    """登记了评审动作能力的平台给 _pr-review.json 的样例；都没有就不生成这个样例。"""
    for name in platforms.PLATFORMS:
        platform = platforms.get(name)
        if not platform.caps.review_comment: continue
        action = platform.review_action(None)
        if action: return action
    return None


def _load_app(name):
    p = os.path.join(T, name + ".py")
    spec = importlib.util.spec_from_file_location("scaffold_" + name, p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

tzone = _load_app("tz")
fsio = _load_app("fsio")
permcaps = _load_app("permcaps")
rules_size = _load_app("rules_size")   # 守则模板的渲染（render）：跟服务换语言时换守则是同一个写法
# 0. 检查：全部放在写盘之前，没过就退出，实例一个字不动。
def die(*errs):
    sys.stderr.write("没有生成，实例没动：\n" + "\n".join("  - " + e for e in errs) + "\n")
    sys.exit(2)   # 配置护栏读不出来时的拒绝生成：不能用普通异常退出码 1（钩子里 1 是“护栏没跑成”）

def load_object(path, hint):
    try:
        with open(path, encoding="utf-8") as f: text = f.read()
    except FileNotFoundError: die(f"找不到 {path}：{hint}")
    except (OSError, UnicodeDecodeError) as e: die(f"{path} 读不了（{e}）：检查权限，存成 UTF-8")
    if not text.strip(): die(f"{path} 是空的：{hint}")
    try: d = json.loads(text)
    except json.JSONDecodeError as e: die(f"{path} 第 {e.lineno} 行第 {e.colno} 列不是合法 JSON（{e.msg}）：常见的是多了或少了逗号、引号")
    except RecursionError: die(f"{path} 嵌套太深，不是合法的配置")
    if not isinstance(d, dict): die(f"{path} 最外层要是一个对象（花括号）：{hint}")
    return d

CFG_HINT = f"照 {os.path.join(T, 'config.example.json')} 写一份"
load_object(CFG_FILE, CFG_HINT)
# 同一个实例一次只跑一个：锁实例目录本身，不多留文件；进程退出自动放开
_lock = os.open(INST, os.O_RDONLY)
try: fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("这个实例有另一个 scaffold 在跑，等它做完", flush=True); fcntl.flock(_lock, fcntl.LOCK_EX)
except OSError: pass   # 这种文件系统不支持锁
CFG = load_object(CFG_FILE, CFG_HINT)   # 等锁时可能改过
# 上次被打断的换入（向导换进实例到一半被杀）会在实例里留下换入日志：拿到锁后先按日志只用 rename 回滚到换入前，还原不了就不动实例
_sj, _i18n = _load_app("setupjournal"), _load_app("i18n")
_jt = lambda key, **kw: _i18n.tr("zh", key, **kw)
if _sj.recover(INST, print, lambda text: print(text, file=sys.stderr, flush=True), _jt)[1]:
    sys.exit(_jt("setup.journal_unrecovered") + "\n" + _jt("setup.journal_unrecovered_how"))
META_FILE = os.path.join(INST, "yonty-bot.json")
META = load_object(META_FILE, "这是生成记录，从备份恢复；没有备份就删掉它重跑") if os.path.lexists(META_FILE) else {}
INSTALLED = bool(META)   # 装好过的实例：/upgrade 也走这里，以前放得过去的问题只警告，不让升级失败
ERRORS, NOTES = [], []   # 必须先改的；只提醒的，最后的“完成”会带上

def has_system_timezone(meta):
    """这个实例是不是“跟系统时区”落地之后生成的：只认生成记录里的明确标记，不按版本号猜。"""
    return meta.get("timezone_follows_system") is True

TZ_WRITE, TZ_FALLBACK, TZ_SYSTEM, TZ_UPGRADE = "", False, "", False   # 新实例写探测到的系统时区；老实例没写过或写空的补 Asia/Shanghai，升级不把原来的北京钟点改掉
_tz0 = CFG.get("timezone")
if _tz0 is None or (isinstance(_tz0, str) and not _tz0.strip()):
    TZ_SYSTEM, TZ_SYSTEM_FALLBACK = tzone.system_source()
    if INSTALLED and not has_system_timezone(META): TZ_WRITE, TZ_UPGRADE = "Asia/Shanghai", True
    elif not INSTALLED: TZ_WRITE, TZ_FALLBACK = TZ_SYSTEM, TZ_SYSTEM_FALLBACK
    if TZ_WRITE: CFG["timezone"] = TZ_WRITE

def soft(msg): (NOTES if INSTALLED else ERRORS).append(msg)
def bad(key, how): ERRORS.append(f"{CFG_FILE} 的 {key} {how}")
def sub(d, key, name):
    v = d.get(key, {})
    if not isinstance(v, dict): bad(name, "要写成对象（花括号）"); return {}
    return v

CH = sub(CFG, "channels", "channels")
_fs, _wx, _ap = sub(CH, "feishu", "channels.feishu"), sub(CH, "wecom", "channels.wecom"), sub(CH, "app", "channels.app")
FEISHU_ON, WECOM_ON, APP_ON = _fs.get("enabled", True), _wx.get("enabled", False), bool(_ap.get("enabled"))
FILL = {"name": "机器人的名字", "owner_name": "主人的名字", "owner_open_id": "主人的 open_id，scripts/ids.sh 能查", "bot_open_id": "机器人的 open_id，scripts/ids.sh 能查"}
for k in ["name", "owner_name"] + (["owner_open_id", "bot_open_id"] if FEISHU_ON else []):
    if not CFG.get(k) or "（" in str(CFG[k]): bad(k, f"还没填：填{FILL[k]}")
    elif not isinstance(CFG[k], str): soft(f"{CFG_FILE} 的 {k} 要写成字符串（加引号）")
if CFG.get("language", "zh") not in ("zh", "en"): bad("language", '要写成 "zh" 或 "en" / must be "zh" or "en"')   # 语言还读不出来，提示双语写死
_tzcfg = CFG.get("timezone")
if _tzcfg is not None and not isinstance(_tzcfg, str): bad("timezone", '要写成 IANA 时区名（例如 Asia/Shanghai），或不写按运行机器的系统时区')
elif isinstance(_tzcfg, str) and _tzcfg.strip() and not tzone.valid_name(_tzcfg.strip()): bad("timezone", f'写了 {_tzcfg!r}，本机 tzdata 里没有这个 IANA 时区；改成 Asia/Shanghai、UTC 这类名字，或不写按系统时区')
elif isinstance(_tzcfg, str): CFG["timezone"] = _tzcfg.strip()
if WECOM_ON:
    u = _wx.get("owner_userid")
    if not u or "（" in str(u): bad("channels.wecom.owner_userid", "还没填（主人私聊机器人一句，在 logs/bridge.log 的 recv 行里看）")
    elif not isinstance(u, str): bad("channels.wecom.owner_userid", "要写成字符串（加引号）")
if not (FEISHU_ON or WECOM_ON or APP_ON): bad("channels", "里至少启用一个渠道")
for k, d in (("workdir", "~"), ("rules_file", "rules.md")):
    if not isinstance(CFG.get(k, d), str) or not CFG.get(k, d): bad(k, "要写成非空的字符串"); CFG[k] = d
if "/" in str(CFG.get("service_name") or ""): bad("service_name", "不能有 /：只写服务名")
for k in ("credential_paths", "deny_extra", "allow_extra"):
    v = CFG.get(k, [])
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v): bad(k, '要写成字符串列表，例如 ["…"]'); CFG[k] = []
_pv = sub(CFG, "private", "private").get("paths", [])
if not isinstance(_pv, list) or not all(isinstance(x, str) for x in _pv): bad("private.paths", '要写成字符串列表，例如 ["…"]')
for _rxbad in wfpath.regex_problems(CFG):
    bad(wfpath.regex_problem_key(_rxbad, wfpath.cfg_lang(CFG)), wfpath.regex_problem_fix(_rxbad, wfpath.cfg_lang(CFG)))


def read_project_workflows():
    """projects.json 里各项目自己设的工作流。文件不存在是新实例；存在但读不了、不是合法 JSON 或不是对象时，没法判断要保护哪些工作流，生成必须停下。"""
    path = os.path.join(INST, "state", "projects.json")
    try:
        with open(path, encoding="utf-8") as f: d = json.load(f)
    except FileNotFoundError: return {}
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
        ERRORS.append(f"{path} 读不了或已经损坏（{getattr(e, 'strerror', None) or e}）：没法知道哪些项目设了工作流；修好它，或确认按新实例处理后删掉它")
        return {}
    if bad_shape := wfpath.projects_error(d, CFG):
        ERRORS.append(f"{path} 形状不对（{bad_shape}）：没法知道哪些项目设了工作流；修好它，或确认按新实例处理后删掉它")
        return {}
    return {name: wfpath.workflow_text(e.get("workflow")) for name, e in d.items()}

PROJECT_WFS = read_project_workflows()
# 额外放行：auto 模式下命中放行规则的命令不再交给自动判断。只接受窄规则（* 前至少 8 个字符），拒绝规则仍然优先；
# 放行对所有会话生效，按人限制靠钩子（例如 git_guard 不让同事删 Release、删远端分支）
for r in CFG.get("deny_extra", []):
    caps, _spec = permcaps.permission_rule_caps(r)
    if not caps: bad("deny_extra", f"里的 {r!r} 翻译不成中立能力，不能用")

for r in CFG.get("allow_extra", []):
    m = re.match(r"^(\w+)\((.*)\)$", r)
    if not m or len(m.group(2).split("*")[0].strip()) < 8:
        bad("allow_extra", f"里的 {r!r} 太宽：括号里 * 前至少写 8 个字符，例如 Bash(gh release delete build-*)")
    caps, _spec = permcaps.permission_rule_caps(r)
    if not caps: bad("allow_extra", f"里的 {r!r} 翻译不成中立能力，不能用")
EN = CFG.get("language") == "en"   # 英文实例：写进实例、给智能体读的文件（守则、角色模板、产品说明）用 en/ 里的英文版，文件名不变；scaffold 自己的提示仍是中文
say = lambda en, zh: en if EN else zh

STYLE_BAD = []   # 人设、风格认不出：守则没法按模板渲染
for k, d in (("persona", "work"), ("style", "veteran")):
    names = sorted(f[len(k) + 1:-3] for f in os.listdir(os.path.join(T, "rules")) if f.startswith(k + "-") and f.endswith(".md"))
    if CFG.get(k, d) not in names: STYLE_BAD.append(f"{CFG_FILE} 的 {k} 写了 {CFG.get(k, d)!r}，没有这一种：改成 {'、'.join(names)} 里的一个")

# 守则现在是什么样：没有、空的（只有空白也算）、有内容；能不能写
rules = os.path.join(INST, CFG.get("rules_file", "rules.md"))
def rules_now():
    """返回 (内容或 None, 不能写的原因)。"""
    d = os.path.dirname(rules)
    if os.path.islink(rules): why = f"守则 {rules} 是软链，不替你改：换成普通文件，或直接改它指向的文件"
    elif os.path.lexists(rules) and not os.path.isfile(rules): die(f"守则 {rules} 不是普通文件：挪开它再跑，或改 {CFG_FILE} 的 rules_file")
    elif os.path.exists(rules) and not os.access(rules, os.W_OK): why = f"守则 {rules} 没有写权限：chmod u+w 后再跑"
    elif not os.path.isdir(d): why = f"守则要放的目录 {d} 不存在：先建好，或改 {CFG_FILE} 的 rules_file"
    elif not os.access(d, os.W_OK | os.X_OK): why = f"目录 {d} 没有写权限，守则写不进去：chmod u+wx 后再跑"
    else: why = ""
    try:
        with open(rules, encoding="utf-8") as f: return f.read(), why
    except FileNotFoundError: return None, why
    except (OSError, UnicodeDecodeError) as e: die(f"守则 {rules} 读不了（{e}）：检查权限，存成 UTF-8")
RULES_TEXT, RULES_RO = rules_now()
RULES_BLANK = RULES_TEXT is not None and not RULES_TEXT.replace("﻿", "").strip()
RULES_WRITE = RULES_TEXT is None or RULES_BLANK or "--rules" in sys.argv   # 要按模板整份写
if RULES_WRITE: ERRORS += STYLE_BAD   # 守则要重写，人设又认不出：装好过的也不放过
else:
    for e in STYLE_BAD: soft(e)
if RULES_WRITE and RULES_RO:
    (NOTES if INSTALLED and "--rules" not in sys.argv else ERRORS).append(RULES_RO + ("（守则现在是空的）" if RULES_BLANK else ""))

# 环境：CLI 可能后装，只提醒；工作目录新装必须有，装好过的只提醒；企微的 npm 现在就要用，没有就停下
WORKDIR = X(CFG.get("workdir", "~"))
if os.path.realpath(WORKDIR) == os.path.realpath(INST): bad("workdir", "不能是实例目录本身，否则会加载实例目录的 CLAUDE.md")
elif not os.path.isdir(WORKDIR): soft(f"{CFG_FILE} 的 workdir 指向的目录 {WORKDIR} 不存在：先建好，或改成存在的目录")
_again = "装好后重跑 scaffold，服务的 PATH 才会带上它"


def which_abs(name):
    """生成服务单元时的 CLI 查找：跟自动发现一样只认绝对路径的 PATH 项，忽略空项、. 和相对项。"""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d): continue
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK): return os.path.realpath(p)
    return ""
SLUG = CFG.get("service_name") or "fcb-" + os.path.basename(INST)
svc = os.path.join(INST, f"com.{SLUG}.plist" if IS_MAC else f"{SLUG}.service")

def service_python():
    """服务、Claude 护栏和 git 钩子用哪个 Python：装过的沿用服务文件里那个（重跑不换解释器），它没了或低于 3.9 就换成现在这个；新装用现在这个。
    一律写绝对路径：按名字写 python3，会被排在 PATH 前面的假 python3 顶替，护栏就成了摆设（agy、Devin 的钩子外壳同理，见 agents.agy_hook_cmd）。"""
    now = sys.executable or which_abs("python3") or "/usr/bin/python3"
    try:
        with open(svc, encoding="utf-8") as f: text = f.read()
    except (OSError, UnicodeDecodeError): return now
    m = re.search(r"<array><string>(.+?)</string>" if IS_MAC else r"(?m)^ExecStart=(\S+) ", text)
    if not m or m.group(1) == now: return now
    try: ok = subprocess.run([m.group(1), "-c", "import sys; sys.exit(sys.version_info < (3, 9))"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError): ok = False
    if ok: return m.group(1)
    print(f"服务原来的 Python {m.group(1)} 不能用了，换成 {now}")
    return now
PY = service_python()
_GIT_HOOK = open(os.path.join(T, "hooks", "git", "fcb-githook"), encoding="utf-8").read()
if not _GIT_HOOK.startswith("#!/usr/bin/env python3\n"): die(f"app/hooks/git/fcb-githook 的第一行是 {_GIT_HOOK.split(chr(10), 1)[0]!r}，不是 #!/usr/bin/env python3，换不成绝对路径的解释器")
if not which_abs("claude"): NOTES.append("没找到 claude（Claude Code）：装好并登录，" + _again)
if FEISHU_ON and not which_abs("lark-cli"): NOTES.append("没找到 lark-cli：装好并登录，" + _again)
NPM_EXE = which_abs("npm")
NPM = [NPM_EXE or "npm", "install", "--omit=dev", "--no-audit", "--no-fund"]
NPM_HINT = f"cd {shlex.quote(INST)} && npm install --omit=dev --no-audit --no-fund"
FEISHU_GW = FEISHU_ON and (_fs.get("transport") or "gateway") == "gateway"
FEISHU_GW_DIR = os.path.join(INST, "channels", "feishu_gateway")
FEISHU_NPM = [NPM_EXE or "npm", "ci", "--omit=dev", "--no-audit", "--no-fund"]
FEISHU_NPM_HINT = f"cd {shlex.quote(FEISHU_GW_DIR)} && npm ci --omit=dev --no-audit --no-fund"
DO_NPM = WECOM_ON and "--no-npm" not in sys.argv
DO_FEISHU_NPM = FEISHU_GW and "--no-npm" not in sys.argv
if (DO_NPM or DO_FEISHU_NPM) and not NPM_EXE:
    if DO_NPM:
        if INSTALLED and os.path.isdir(os.path.join(INST, "node_modules", "@wecom", "aibot-node-sdk")):   # 以前装好过，升级不因此失败
            DO_NPM = False; NOTES.append(f"没找到 npm，企微的依赖沿用已装的。装好 Node 18+ 后补：{NPM_HINT}")
        else: ERRORS.append("启用了企微，但没找到 npm：装好 Node 18+ 再跑；或加 --no-npm 先生成，之后自己装依赖")
    if DO_FEISHU_NPM:
        DO_FEISHU_NPM = False
        NOTES.append(f"没找到 npm，飞书共享网关的依赖没装；这次退回 lark-cli 传输。装好 Node 18+ 后补：{FEISHU_NPM_HINT}")
if not os.access(INST, os.W_OK | os.X_OK): ERRORS.append(f"实例目录 {INST} 没有写权限")
WF_SPECIAL = ("", "无", "默认", "内置", "版本负责人")
SECURE_WFS = {}   # 原始写法 -> 逐级打开确认过的设置路径；scaffold 不读正文二次使用，校验本身就是一次完整的安全读取

def workflow_values():
    """实例缺省和各项目的自定义工作流写法。形状不对的 team.workflow 按配置错误处理。"""
    try: team_wf = wfpath.workflow_text((CFG.get("team") or {}).get("workflow"))
    except wfpath.ShapeError as x:
        bad("team.workflow", str(x)); team_wf = ""
    return team_wf, [team_wf] + list(PROJECT_WFS.values())

_TEAM_WF, _WF_ALL = workflow_values()
for _raw in dict.fromkeys(_WF_ALL):
    if _raw in WF_SPECIAL: continue
    try: _p, _err, _code = wfpath.validate_detail(_raw, INST, CFG)
    except ValueError as e: _p, _err, _code = "", str(e), ""   # 私密正则已经在前面的配置错误里列出；这里不抛 Traceback
    if _err:
        _rp = wfpath.resolved_path(_raw, INST) if _code in ("symlink", "symlink-advised") else ""
        _rem = wfpath.symlink_remedy(_raw, INST) if _rp else ""
        _base = ("" if _rem in _err else "。" + _rem) if _rem else ""
        if _raw == _TEAM_WF:
            _fix = _base + (f"。改法：把 config.json 的 team.workflow 改成 {_rp}（改完重启服务）" if _rp else "")
            NOTES.append(f"team.workflow 读不了，按读不了处理：{_err}{_fix}")
        for _project in sorted(n for n, v in PROJECT_WFS.items() if v == _raw):
            _fix = _base + ("。改法：" + wfpath.project_set_command(_project, _rp) if _rp else "")
            NOTES.append(f"项目 {_project} 的 workflow 读不了，按读不了处理：{_err}{_fix}")
    else: SECURE_WFS[_raw] = _p
if ERRORS: die(*dict.fromkeys(ERRORS))

def write_atomic(path, text):
    """先写同目录的临时文件再一步换上；写到一半出错，原来的文件不动，也不留临时文件。"""
    fd, tmp = tempfile.mkstemp(prefix=".scaffold-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        try: mode = os.stat(path).st_mode & 0o777
        except OSError: um = os.umask(0); os.umask(um); mode = 0o666 & ~um
        os.chmod(tmp, mode); os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp): os.remove(tmp)
        raise


def write_timezone_cfg(value):
    """把 timezone 写进 config.json。patch_json 写前重读、只动这个顶层键；config.json 是软链时写它指向的真文件。
    写不进就抛错：调用点在切换 current 之前，升级不能把新代码换上去了才发现钟点要用的配置没写进去。"""
    real = os.path.realpath(CFG_FILE)
    where = CFG_FILE if real == CFG_FILE else f"{CFG_FILE}（实际文件 {real}）"
    try:
        with open(CFG_FILE, encoding="utf-8") as f: current = json.load(f)
        if not isinstance(current, dict): raise ValueError("top level is not an object")
        cur = current.get("timezone")
        if isinstance(cur, str) and cur.strip(): return ""
        if cur is not None and not isinstance(cur, str):
            raise RuntimeError(f"时区要写进 {where}，没写成：写前重读时 timezone 不是字符串")
        changed = fsio.patch_json(CFG_FILE, {"timezone": value})
    except RuntimeError: raise
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
        raise RuntimeError(f"时区要写进 {where}，没写成：{e}") from e
    return value if changed else ""

HARNESS_LIST_KEYS = ("repos", "roles")   # tasks.agents.<家> 上按智能体划的名单：已停用，权限跟成员走。tasks.agents.devin.cloud.repos 是云端机器要挂的仓库，不是名单，不动

def drop_harness_lists():
    """升级迁移：把 tasks.agents.<家> 的 repos、roles 从 config.json 删掉（写了也不再生效）。
    只经 fsio.patch_json 动这两个键，别的字节原样留下；config.json 是软链时写它指向的真文件。这一家只写了这两个键的，删完留一个空对象 {}：
    “主人显式配过”的语义不变（configured 照旧是 True），不能当成没写、连家一起删（那样会变成自动发现）。返回删掉的键（tasks.agents.<家>.<键>，按配置里的顺序）。
    删不成不挡升级（新代码本来就不看这两个键），抛 RuntimeError 给调用点说一声。"""
    real = os.path.realpath(CFG_FILE)
    where = CFG_FILE if real == CFG_FILE else f"{CFG_FILE}（实际文件 {real}）"
    try:
        with open(CFG_FILE, encoding="utf-8") as f: current = json.load(f)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
        raise RuntimeError(f"按智能体划的名单要从 {where} 删掉，没删成：{e}") from e
    tasks = current.get("tasks") if isinstance(current, dict) else None
    agents = tasks.get("agents") if isinstance(tasks, dict) else None
    agents = agents if isinstance(agents, dict) else {}
    hit = {n: [k for k in HARNESS_LIST_KEYS if k in v] for n, v in agents.items() if isinstance(v, dict)}
    hit = {n: ks for n, ks in hit.items() if ks}
    if not hit: return []
    try:
        fsio.patch_json(CFG_FILE, {"tasks": {"agents": {n: {k: fsio.DELETE for k in ks} for n, ks in hit.items()}}})
    except RuntimeError: raise
    except (OSError, ValueError) as e:
        raise RuntimeError(f"按智能体划的名单要从 {where} 删掉，没删成：{e}") from e
    return [f"tasks.agents.{n}.{k}" for n, ks in hit.items() for k in ks]

def _git(*args, timeout=60):
    """在源码仓库跑一条 git（不按裸名找 PATH 之外的东西）；没有 git、超时或出错都返回非零的完成对象，不抛。"""
    try: return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e: return subprocess.CompletedProcess(["git", *args], 127, "", str(e))

_head = _git("rev-parse", "HEAD")
HEAD = _head.stdout.strip() if _head.returncode == 0 and _head.stdout else ""
BUILDS = _load_app("upgrade").builds_of(ROOT)   # 算不出来（浅克隆、没有 git、源码不是仓库）是 -1：不写 builds 字段，不报错、不拦升级

def render(read, version):
    # 渲染只在 rules_size.render_rules 一处：服务启动时在实例换语言后换守则（tasks.rules_follow_lang）用的是同一个写法，两边渲染出来才逐字一样
    return rules_size.render_rules(read, CFG, INST, version, tzone.now(CFG).date().isoformat(), "en" if EN else "zh")

def tpl_now(n):
    with open(wfpath.doc_path(os.path.join(T, "rules"), n, CFG), encoding="utf-8") as f: return f.read()   # 英文实例读 rules/en/ 里的同名英文件，没有退回中文原件

# 守则要整份写的，先在内存里渲染好；渲染不出来就什么都不写
RULES_NEW = None
if RULES_WRITE and not RULES_RO:
    try: RULES_NEW = render(tpl_now, VERSION)
    except Exception as e: die(f"守则渲染失败（{type(e).__name__}: {e}）：检查 {CFG_FILE} 的 persona、style、name、owner_name")
    if not RULES_NEW.strip(): die(f"守则模板渲染出来是空的：检查 {os.path.join(T, 'rules')}")
CROSS_WARN = """跨 IM 读取（cross_im_read）要打开：
  - 飞书里的会话能读主人的企微聊天记录，企微里的会话能用主人身份读飞书聊天记录。
  - 同事触发时也能读（identity.others = "bot_read_im" 时）。读到的内容会不会被转述到另一边，只靠守则和 Claude 自己把关，钩子不拦。
  - 不想让同事触发时跨读，把 identity.others 设为 "bot"。"""
CROSS_MARK = os.path.join(INST, "state", "cross_im_confirmed")
if CFG.get("cross_im_read") and FEISHU_ON and WECOM_ON and not os.path.exists(CROSS_MARK):
    if "--confirm-cross-im" not in sys.argv:
        sys.exit(CROSS_WARN + "\n主人确认后，加 --confirm-cross-im 重新运行。")
    os.makedirs(os.path.dirname(CROSS_MARK), exist_ok=True)
    open(CROSS_MARK, "w").write(tzone.now(CFG).isoformat(timespec="seconds") + " 主人已确认\n")
    print(CROSS_WARN + "\n已记录主人确认。")

TZ_WRITTEN = ""
if TZ_WRITE:
    try: TZ_WRITTEN = write_timezone_cfg(TZ_WRITE)
    except RuntimeError as e:
        die(f"{e}。怎么办：让运行用户能写这个文件（或把 config.json 的软链指向可写的真文件），再重跑；实例留在旧版本，current 没换")
HARNESS_LISTS_DROPPED = []
try: HARNESS_LISTS_DROPPED = drop_harness_lists()
except RuntimeError as e: print(f"{e}。这两个键写了也不再生效（权限跟成员走），可以自己删；升级照常进行。")

# 1. 代码和钩子：整份放进 releases/<序号>-<提交>/，current 指向它；实例里的 bridge.py、hooks 等是指向 current/… 的软链。
#    换版本只换 current 一个链接，一步到位：在跑的任务不会读到半新半旧的文件，路径也不变（提示词、缓存前缀不动）。
def note_moved_aside(path, backup):
    """记下并说出主人自己的目录挪到了哪。向导经 YB_SCAFFOLD_REPORT 拿到同一份路径，换成实例里的最终路径再说一遍。"""
    report = os.environ.get("YB_SCAFFOLD_REPORT")
    if report:
        with open(report, "a", encoding="utf-8") as f:
            f.write(json.dumps({"path": path, "backup": backup}, ensure_ascii=False) + "\n")
    print(_jt("setup.scaffold_moved_aside", path=path, backup=backup))


def swap_link(target, path):
    """path 换成指向 target 的软链，原来是文件的一步换掉；原来是目录的先挪开，内容保留。"""
    tmp = f"{path}.{os.getpid()}.lnk"
    if os.path.lexists(tmp): os.remove(tmp)
    os.symlink(target, tmp)
    if os.path.isdir(path) and not os.path.islink(path):
        stamp = tzone.now(CFG).strftime("%Y%m%d-%H%M%S-%f")
        backup = f"{path}.before-{stamp}"
        n = 2
        while os.path.lexists(backup):
            backup = f"{path}.before-{stamp}-{n}"; n += 1
        os.rename(path, backup); os.replace(tmp, path)
        note_moved_aside(path, backup)
    else: os.replace(tmp, path)

def build_release():
    r = _git("rev-parse", "--short=10", "HEAD")
    head = (r.stdout.strip() if r.returncode == 0 else "") or "v" + VERSION
    rel = os.path.join(INST, "releases"); os.makedirs(rel, exist_ok=True)
    n = max([int(x.split("-")[0]) for x in os.listdir(rel) if x.split("-")[0].isdigit()] or [0]) + 1   # 只增不减：删过的编号不再用
    name = f"{n:04d}-{head}"; d = os.path.join(rel, f".{name}.{os.getpid()}")
    os.makedirs(os.path.join(d, "hooks", "git"))
    for f in CODE: shutil.copy(os.path.join(T, f), os.path.join(d, f))
    for f in CODE_DIRS: shutil.copytree(os.path.join(T, f), os.path.join(d, f), ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules"))
    for f in HOOKS: shutil.copy(os.path.join(T, "hooks", f), os.path.join(d, "hooks", f))
    shutil.copytree(os.path.join(T, "workflows"), os.path.join(d, "workflows"))   # 内置工作流跟代码一起按版本放，回滚时一起回去
    shutil.copytree(os.path.join(T, "docs-agent"), os.path.join(d, "docs-agent"))   # 给智能体的产品说明（4.0），随版本走
    shutil.copytree(os.path.join(T, "rules"), os.path.join(d, "rules"), ignore=shutil.ignore_patterns("__pycache__"))   # 守则模板：服务在实例换语言后按它重写 rules.md（rules_size.render_rules 读本目录的 rules/），不指向源码仓库
    # git 钩子分发器：机器人会话把 core.hooksPath 指到 hooks/git（主人的指到 hooks/git-owner），pre-push 查密钥，非主人触发的还只放行 bot/ 分支
    gh = os.path.join(d, "hooks", "git")
    shutil.copy(os.path.join(T, "hooks", "git", "fcb-forward"), os.path.join(gh, "fcb-forward")); os.chmod(os.path.join(gh, "fcb-forward"), 0o755)
    # git 钩子的解释器换成绝对路径：模板里的 #!/usr/bin/env python3 是按名字从 PATH 取的，pre-push 的密钥扫描会被排在 PATH 前面的假 python3 顶替
    with open(os.path.join(gh, "fcb-githook"), "w", encoding="utf-8") as f: f.write("#!" + PY + "\n" + _GIT_HOOK.split("\n", 1)[1])
    os.chmod(os.path.join(gh, "fcb-githook"), 0o755)
    for sub, at in (("git", ""), ("git-owner", "../git/")):
        os.makedirs(os.path.join(d, "hooks", sub), exist_ok=True)
        for h in ("pre-push", "pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge", "post-rewrite", "pre-merge-commit"):
            os.symlink(at + ("fcb-githook" if h == "pre-push" else "fcb-forward"), os.path.join(d, "hooks", sub, h))
    os.rename(d, os.path.join(rel, name))   # 每次生成都建新 release（同一提交、同一内容也一样）：向导那条路旧 release 由向导装完后清，这里不靠复用去挡
    return name

def write_meta(rules_commit="", rules_left=(), rules_oversize="", harness_lists_dropped=(), rules_left_new=()):
    """生成记录。rules_left：守则里没合进的全量（每次升级都会重新列出来，/status 里数一行）；rules_left_new：这一次比上一次记的多出来的，升级回执只报这些。
    builds：当前提交离最后一次改 VERSION 的提交隔了几次主线合并；算不出来（浅克隆、没有 git、源码不是仓库）就不写这个字段。"""
    meta = {"version": VERSION, "release": RELEASE, "source": ROOT, "commit": HEAD,
            **({"builds": BUILDS} if BUILDS >= 0 else {}),
            "rules_commit": rules_commit, "rules_left": rules_left, "rules_left_new": list(rules_left_new), "rules_oversize": rules_oversize, "service": SLUG,
            "timezone_follows_system": True, "flags": [a for a in sys.argv[2:] if a in ("--no-npm",)],
            "harness_lists_dropped": list(harness_lists_dropped)}
    write_atomic(META_FILE, json.dumps(meta, ensure_ascii=False, indent=1))


RELEASE = build_release()
try: _prev = os.path.basename(os.readlink(os.path.join(INST, "current")))
except OSError: _prev = ""
CUR = os.path.join(INST, "current")
if os.path.islink(CUR):   # 已有 current：先把这一版新增的顶层软链补好（只建不存在的，不碰实文件和已有软链），再切 current，切完不存在缺新模块的窗口
    for f in INSTANCE_LINKS:
        p = os.path.join(INST, f)
        if not os.path.lexists(p): os.symlink(os.path.join("current", f), p)
swap_link(os.path.join("releases", RELEASE), CUR)   # 没有 current 的旧真文件布局也先在这里建好 current，再逐项把旧真文件原子换成软链
for f in INSTANCE_LINKS:
    p = os.path.join(INST, f)
    if not (os.path.islink(p) and os.readlink(p) == os.path.join("current", f)): swap_link(os.path.join("current", f), p)
for f in RETIRED:   # 退役的顶层软链：只删确实是指向 current/<同名> 的软链；实文件和指向别处的不碰
    p = os.path.join(INST, f)
    if os.path.islink(p) and os.readlink(p) == os.path.join("current", f): os.remove(p)
# current 和 scaffold-meta 同步换到新 release：后面任何一步中断，回读到的版本指针都是一致的
write_meta(META.get("rules_commit", META.get("commit")) or HEAD, META.get("rules_left") or (), META.get("rules_oversize") or "", HARNESS_LISTS_DROPPED, META.get("rules_left_new") or [])
# 旧版本留最近 3 个：任务进程的代码开工时已读进内存，钩子总用当前版本（安全修复立即生效），不会再读旧目录
_rels = sorted(os.listdir(os.path.join(INST, "releases")))   # 以点开头的是没做完的半成品，排最前
for x in _rels[:-3] + [x for x in _rels[-3:] if x.startswith(".")]:
    if x not in (RELEASE, _prev): shutil.rmtree(os.path.join(INST, "releases", x), ignore_errors=True)
if WECOM_ON:
    shutil.copy(os.path.join(T, "wecom_gateway.mjs"), os.path.join(INST, "wecom_gateway.mjs"))
    pkg = os.path.join(INST, "package.json")
    if not os.path.exists(pkg):
        json.dump({"private": True, "type": "module", "dependencies": {"@wecom/aibot-node-sdk": "1.0.7"}},
                  open(pkg, "w"), indent=2)

def role_stock(f):
    """实例里的角色文件是不是某一版模板原样（没被主人改过）：跟仓库历史里的每一版比，中文原件和 en/ 里的英文版都比
    （英文实例升级前装的是中文的原样模板，也算没改过，换成英文版）。"""
    try: mine = open(os.path.join(INST, "roles", f), encoding="utf-8").read()
    except OSError: return False
    repo, base = os.path.dirname(T), os.path.join(os.path.basename(T), "roles")
    for rel in (os.path.join(base, f), os.path.join(base, "en", f)):
        if not os.path.exists(os.path.join(repo, ".git")): continue
        try: r = subprocess.run(["git", "-C", repo, "log", "--format=%H", "--", rel], capture_output=True, text=True)
        except OSError: continue
        for c in r.stdout.split():
            try: show = subprocess.run(["git", "-C", repo, "show", f"{c}:{rel}"], capture_output=True, text=True).stdout
            except OSError: return False
            if show == mine: return True
    return False

# 1.5 角色模板：缺哪个补哪个；没改过的跟着模板更新；主人改过的不动，列出来
os.makedirs(os.path.join(INST, "roles"), exist_ok=True)
for f in sorted(os.listdir(os.path.join(T, "roles"))):
    src = wfpath.doc_path(os.path.join(T, "roles"), f, CFG) if f.endswith(".md") else ""   # 英文实例装 en/ 里的英文版（文件名不变），没有的篇退回中文原件
    if f.endswith(".md") and not os.path.exists(os.path.join(INST, "roles", f)):
        shutil.copy(src, os.path.join(INST, "roles", f))
    elif f.endswith(".md") and open(src, encoding="utf-8").read() != open(os.path.join(INST, "roles", f), encoding="utf-8").read():
        if role_stock(f): shutil.copy(src, os.path.join(INST, "roles", f)); print("角色模板更新：", f)
        else: print("角色模板改了，实例的这份你改过，没动，请手工合：", f)

# 2. 守则：没有或带 --rules 就按模板写；已有就把模板的改动逐处合进去，实例自己改过的那一处不动并列出来


def tpl_at(commit):
    rel = lambda n: os.path.join("app", "rules", "en", n) if EN else os.path.join("app", "rules", n)   # 英文实例只跟英文模板的历史比：那个提交还没有英文件时取不到，整份不合（merge_rules 报出来）
    def show(n):
        r = _git("show", f"{commit}:{rel(n)}")
        if r.returncode: raise RuntimeError(r.stderr or f"git show {commit} failed")
        return r.stdout
    return show

def find_block(lines, block):
    n = len(block)
    return [i for i in range(len(lines) - n + 1) if lines[i:i + n] == block] if n else []

def rule_key(line):
    """一条守则的条目名：“- 常用参数：……”里的“常用参数”。没有就 None。"""
    m = re.match(r"\s*-\s+\**([^：:*\s][^：:]{1,15})\**[：:]", line)
    return m.group(1) if m else None


def merge_rules(base_commit):
    """把模板从 base_commit 到现在的改动逐处合进实例守则，返回 (新内容或 None, 没合进的清单或 None)。清单 None 表示基线取不到。
    守则一行一条，所以按整行对：原来那几行在实例里还在（只有一处）就换成新的；新增的放在原来的上一行或下一行旁边。
    不用 git merge-file：实例改了紧挨着的另一条，它也算冲突。"""
    if not base_commit: return None, None
    # 两边用同一个版本号、日期渲染：开头那行各实例会自己改，不参与合并
    try: old, new = (render(r, VERSION).split("\n") for r in (tpl_at(base_commit), tpl_now))
    except Exception: return None, None
    with open(rules, encoding="utf-8") as f: mine = f.read().split("\n")
    out, left = list(mine), []
    oldset = set(old)
    keys = {k for k in map(rule_key, (l for l in mine if l not in oldset)) if k}   # 只看实例里模板旧版没有的行：模板自己的同名条目不算
    for op, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal": continue
        was, now = old[a:b], new[c:d]
        body = [l for l in now if l.strip()]
        if body and all(l in out for l in body) and not any(l.strip() and l not in now and l in out for l in was): continue   # 已经合过
        if op == "insert" and not body: continue   # 只多了空行
        if was and any(l.strip() for l in was):
            at = find_block(out, was)
            if len(at) == 1: out[at[0]:at[0] + len(was)] = now; continue
            if op == "delete" and not any(l.strip() and l in out for l in was): continue   # 已经删了
        elif op == "insert":
            if any(k and k in keys for k in map(rule_key, body)):   # 实例里已经有同名的一条（基线落后、以前手工合过的旧写法）：插进去就是新旧两条并存，列出来让人合
                left.append(body[0][:60]); continue
            spot = None
            for k in (3, 2, 1):   # 上文或下文有一边能唯一对上就行，越长越先
                up, down = old[max(0, a - k):a], old[a:a + k]
                hit_up = find_block(out, up) if any(l.strip() for l in up) else []
                hit_down = find_block(out, down) if any(l.strip() for l in down) else []
                if len(hit_up) == 1: spot = hit_up[0] + len(up)
                elif len(hit_down) == 1: spot = hit_down[0]
                if spot is not None: break
            if spot is not None: out[spot:spot] = now; continue
        left.append((body or [l for l in was if l.strip()] or [""])[0][:60])
    return ("\n".join(out) if out != mine else None), left

# rules_commit：守则已经合到哪个提交的模板。有没合进的就不前移，下次升级还会再试，改动不会漏；已合的认得出，不会合两遍
rules_commit, rules_left = HEAD, []
if RULES_NEW is not None:
    write_atomic(rules, RULES_NEW)
    print("守则是空的，已按模板补回" if RULES_BLANK else "写了", rules)
elif RULES_WRITE:   # 只会是装好过的实例：守则没有或空着，又写不进去，不让升级失败，但记下来
    rules_commit, rules_left = META.get("rules_commit", META.get("commit")) or "", ["（" + RULES_RO + "）"]
    print("守则没写：", RULES_RO)
elif "--rules-done" in sys.argv: print("守则记为已合", rules)
else:
    base_commit = META.get("rules_commit", META.get("commit"))
    merged, left = merge_rules(base_commit)
    if merged is not None and RULES_RO: left = ["（" + RULES_RO + "）"]
    elif merged is not None:
        write_atomic(rules, merged)
        print("守则模板的改动已合并进", rules)
    if left is None or left: rules_commit = base_commit or ""
    if left is None: rules_left = ["（取不到上次的守则模板，整份没合）"]
    elif left: rules_left = left
    if rules_left: print("守则里没合进的：", *rules_left, sep="\n  ")
    elif merged is None: print("保留已有", rules, "（模板没有要合的）")

# 主控设成了 agy、合并后的主控系统提示（准则 + 总览 + 守则）又超过 agy 的字节上限：不静默截断，升级说明和 /status 里列出各节多大。
def load_app(name):
    spec = importlib.util.spec_from_file_location("app_" + name, os.path.join(T, name + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def controller_parts():
    """主控角色提示词（prompts/角色/主控.md）：和 tasks.chat_text(..., role="主控") 里的 persona_parts 同一份标题和正文拼法，没有就不带。"""
    p = os.path.join(INST, "prompts", "角色", "主控.md")
    try:
        with open(p, encoding="utf-8") as f: body = f.read().strip()
    except OSError: return []
    if not body: return []
    title = "{0}{1}的常驻提示词（{2}定的）"
    if wfpath.cfg_lang(CFG) == "en":
        try:
            with open(os.path.join(T, "texts", "en.json"), encoding="utf-8") as f: title = json.load(f).get(title, title)
        except (OSError, ValueError, TypeError): pass
    return [(title.format("角色", "：主控", CFG.get("owner_name", "主人")), body)]

def rules_oversize():
    try:
        with open(os.path.join(INST, "state", "runtime.json"), encoding="utf-8") as f: ctrl = (json.load(f).get("ctrl") or {}).get("agent")
        if ctrl != "agy": return ""
        with open(rules, encoding="utf-8") as f: mine = f.read()
        doc = lambda n: open(wfpath.doc_path(os.path.join(T, "docs-agent"), n, CFG), encoding="utf-8").read().replace("{{OWNER}}", CFG.get("owner_name", "主人")).replace("{{INSTANCE}}", INST)
        rs, ag = load_app("rules_size"), load_app("agents")
        rs._exe = which_abs   # 超限提示里“Claude 在不在”只认 PATH 的绝对项，跟服务里一样走同一个规矩
        return rs.overrun(rs.join_chat(doc("准则.md"), doc("总览.md"), mine, controller_parts()), mine, ag.AGY_RULES_MAX, ag.AGY_RULES_HEAD)
    except (OSError, ValueError, AttributeError): return ""   # 没有 state、没有 docs-agent、读不了：不拦升级，/status 里还会再查
RULES_OVERSIZE = rules_oversize()
if RULES_OVERSIZE: print("主控提示超限：", RULES_OVERSIZE); NOTES.append(RULES_OVERSIZE)

# 3. Claude 设置：权限拒绝表 + 钩子
# 实例目录里只有守则（行为偏好）机器人能改，且只在主人私聊里（private_guard 再按场景拦）；代码、钩子、配置、运行态一律不能改
# 代码文件段直接引用 scaffold_manifest.CODE，不在这里另抄一份（两处清单漂过一次，漏锁过 psecrets.py）；这里原先逐个列的是 bridge.py、tasks.py、rules_size.py、wfpath.py、bridge_channels.py、bridge_turns.py、bridge_keep.py、bridge_marks.py、bridge_commands.py、slash_registry.py、bridge_watch.py、bridge_routing.py、bridge_relay.py、bridge_ambient.py、bridge_perms.py、bridge_menu.py、tasks_quota.py、tasks_team.py、tasks_run.py、tasks_box.py、tasks_finish.py、tasks_diag.py、tasks_cloud.py、upgrade.py、delivery.py、resources.py、devices.py、scheduler.py、actions.py、fsio.py、outbox.py、team.py、updates.py、agent_updates.py、decide.py、agents.py、acp.py、gate.py、ops.py、feishu_tasks.py、retro.py、grants.py、webhook.py、members.py、projects.py、perms.py、permcaps.py、review.py、i18n.py、tr.py、present.py、sysreq.py、tz.py、scrub.py、replay.py、keyed.py、skillhub.py、setupjournal.py、deps.json，现在连同 psecrets.py 都在 CODE 里
INST_LOCKED = ["releases/**", "current", "current/**", *CODE, "channels", "channels/**", "texts", "texts/**", "platforms", "platforms/**", "docs-agent", "docs-agent/**", "prompts/**", "actions/**", "yonty-bot.json", "hooks/**", "workflows", "workflows/**", "claude-settings.json", "config.json", "ambient.json", "wecom_gateway.mjs",
               "package.json", "package-lock.json", "node_modules/**", "state/**", "logs/**", "inbox/**", "skillhub", "skillhub/**", "AGENTS.md", "CLAUDE.md",
               "*.service", "*.plist"]
deny = [f"Read({X(p)}/**)" for p in CFG.get("private", {}).get("paths", []) if p.startswith(("~", "/")) and "(" not in p and "\\" not in p]
deny += [f"Edit({X(p)}/**)" for p in CFG.get("private", {}).get("paths", []) if p.startswith(("~", "/")) and "(" not in p and "\\" not in p]
deny += ["Read(**/.private/**)", "Edit(**/.private/**)", f"Read({HOME}/.lark-cli/**)", "Read(**/.env)", "Read(**/.env.*)",
         "Bash(lark-cli config:*)", "Bash(lark-cli auth:*)", "Bash(lark-cli profile:*)", "Bash(lark-cli event:*)",
         f"Read({HOME}/.config/wecom/**)", f"Edit({HOME}/.config/wecom/**)", "Bash(wecom-cli auth:*)",
         f"Read({HOME}/.config/gh/**)", f"Read({HOME}/.config/yonty-bot/**)", f"Edit({HOME}/.config/yonty-bot/**)", f"Edit({HOME}/.local/share/yonty-bot/**)", "Bash(gh auth:*)",
         *[f"Edit({INST}/{p})" for p in INST_LOCKED], f"Read({INST}/state/**)", f"Read({INST}/logs/**)", f"Read({INST}/config.json)"]
deny += [f"Bash(systemctl --user stop {SLUG}:*)", f"Bash(launchctl unload:*)"]
for p in CFG.get("credential_paths", []):   # 代码平台凭据：Read 工具也不能读，Bash 由 git_guard 拦
    p = X(p).rstrip("/")
    deny += [f"Read({p})", f"Read({p}/**)", f"Edit({p})", f"Edit({p}/**)"]
def workflow_root(v):
    """要保护起来的工作流根：写 .md 时护住它所在的目录，写目录时护住整个目录。用逐级打开确认过的路径，不做 realpath。"""
    p = (SECURE_WFS.get(v) or wfpath.absolute(v, INST)).rstrip(os.sep) or os.sep
    return os.path.dirname(p) if p.endswith(".md") else p

def project_workflows():
    """实例里各项目自己设的工作流。projects.json 在开头已经读过；损坏时生成已经在写盘前退出。"""
    return list(PROJECT_WFS.values())

for _wf in _WF_ALL:
    if _wf in WF_SPECIAL: continue
    _root = workflow_root(_wf)   # 工作流 skill 会进主负责人的提示词：机器人会话一律不能改它，要改主人在终端里改
    deny += [f"Edit({_root})", f"Edit({_root}/**)"]
deny += CFG.get("deny_extra", [])
# Claude Code 权限规则里，文件路径以单个 / 开头是相对项目根，绝对路径要写成 //（实测：Read(/abs) 拦不住，Read(//abs) 能拦）
deny = [re.sub(r"^(Read|Edit|Write)\(/(?!/)", r"\1(//", r) for r in deny]
hook = lambda f: {"type": "command", "command": f"{shlex.quote(PY)} {shlex.quote(os.path.join(INST, 'hooks', f))}"}   # 解释器是绝对路径：不按名字从 PATH 取
allow = CFG.get("allow_extra", [])   # 宽窄在开头查过
settings = {"permissions": {"deny": list(dict.fromkeys(deny)), **({"allow": list(dict.fromkeys(allow))} if allow else {})},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [hook("lark_identity.py"), hook("wecom_guard.py"),
                                                                  hook("git_guard.py")]},
                                     {"matcher": "Read|NotebookRead|Grep|Glob|LS|Bash|Edit|MultiEdit|Write|NotebookEdit", "hooks": [hook("private_guard.py")]},
                                     {"matcher": "mcp__.*", "hooks": [hook("mcp_guard.py")]},
                                     {"matcher": "Bash", "hooks": [hook("command_guard.py"), hook("device_guard.py"), hook("irreversible_gate.py")]},
                                     {"matcher": "*", "hooks": [hook("scope_guard.py")]}],
                      # 长任务运行中把聊天里的补充指令塞进去；聊天会话里这个钩子直接退出
                      "PostToolUse": [{"matcher": "*", "hooks": [hook("task_inbox.py")]}]}}
_st = os.path.join(INST, "claude-settings.json")   # 在跑的会话随时会读：先写好再一步换上
with open(_st + ".tmp", "w") as f: json.dump(settings, f, ensure_ascii=False, indent=2)
os.replace(_st + ".tmp", _st)

# 4. 服务文件
os.makedirs(os.path.join(INST, "logs"), exist_ok=True)
def tool_dir(name):
    """lark-cli、node、claude 所在的目录：跟 agy、Devin 一样只认绝对路径的 PATH 项，取真实路径；找不到用约定的缺省目录。"""
    return os.path.dirname(which_abs(name) or f"/usr/local/bin/{name}")
path_env = ":".join(dict.fromkeys(d for d in [tool_dir("lark-cli"), tool_dir("node"), tool_dir("claude"),
                                              *([os.path.dirname(which_abs("agy"))] if which_abs("agy") else []),
                                              *([os.path.dirname(which_abs("devin"))] if which_abs("devin") else []),
                                              "/usr/local/bin", "/usr/bin", "/bin"] if os.path.isabs(d)))   # 服务的 PATH 只有绝对目录：空项、点号和相对项会让工作区里的假程序当真
if IS_MAC:
    open(svc, "w").write(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.{SLUG}</string>
  <key>ProgramArguments</key><array><string>{PY}</string><string>{INST}/bridge.py</string></array>
  <key>WorkingDirectory</key><string>{INST}</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>{path_env}</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>{INST}/logs/launchd.err</string>
</dict></plist>
""")
    print(f"服务文件：{svc}\n安装：mkdir -p ~/Library/LaunchAgents && ln -sf {shlex.quote(svc)} ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/com.{SLUG}.plist")
else:
    # 起服务之前先按换入日志回滚（上次向导把文件换进实例到一半被杀）；只用标准库的 scripts/recover_install.py，不走实例里的 current。
    # 前面的 - ：脚本没了、没还原干净都不挡服务启动，原因那一行写在系统日志里；
    # 没还原干净时日志留在实例里，bridge 启动后读得到：启动后给主人的第一条消息和 /status 里说清哪些文件可能是新旧混的、怎么办
    recover = os.path.join(ROOT, "scripts", "recover_install.py")
    open(svc, "w").write(f"""[Unit]
Description=Feishu Claude bot {CFG['name']}
After=network-online.target

[Service]
WorkingDirectory={INST}
ExecStartPre=-{PY} {recover} {INST}
ExecStart={PY} {INST}/bridge.py
Environment=PATH={path_env}
Restart=always
RestartSec=5
KillSignal=SIGTERM
TimeoutStopSec=20

[Install]
WantedBy=default.target
""")
    print(f"服务文件：{svc}\n安装：mkdir -p ~/.config/systemd/user && ln -sf {shlex.quote(svc)} ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now {SLUG}"
          f"\n服务器上还要：sudo loginctl enable-linger $USER")
# 服务的 /upgrade 靠这份记录：从哪个仓库、哪个提交生成的，下次用同样的参数重新生成（不带 --rules，守则只合并不重写）
# 动作目录：每个动作一个 json，以 _ 开头的是示例（方案第 8 节）
os.makedirs(os.path.join(INST, "actions"), exist_ok=True)
_ex = os.path.join(INST, "actions", "_example.json")
with open(_ex, "w") as f:   # 示例每次重写成当前格式（4.1 起 danger、daily、deny、undo）；真动作是不以 _ 开头的文件，不动
    json.dump({"script": "echo 发布 $ACT_TEXT; echo UNDO_REF=示例编号", "params": {"text": "[\\s\\S]{1,280}"}, "danger": "对外",
               "daily": 5, "daily_per": "member", "deny": {"text": ["保证收益", "内部数据"]},
               "undo": {"script": "echo 撤回 $ACT_REF", "danger": "对外"},
               "why": "示例：复制成 名字.json 才算登记。danger 留空是不危险的动作，主控这条链直接办；写了危险类别（花钱、对外、读私密、不可逆、改配置）要主人允许"}, f, ensure_ascii=False, indent=1)
# 评审成员贴评论用的动作样例（9.2）：复制成 pr-review.json 才算登记。评审的结果由服务用它发，不经智能体的手；danger 留空则每次直接发，写 对外 则每次问主人（或点“总是允许”）
_ra = _review_action()
if _ra:
    with open(os.path.join(INST, "actions", "_pr-review.json"), "w") as f:
        json.dump({"script": _ra["script"], "params": _ra["params"], "danger": "对外", "daily": 100,
                   "why": "示例：评审成员的评审意见贴到 GitHub 合并请求上（gh pr review --comment）。复制成 pr-review.json 才算登记；gh 要在运行机上登录好"}, f, ensure_ascii=False, indent=1)
# 看门狗：用户级 systemd 定时器每 2 分钟看一眼 state/heartbeat，超过 300 秒（5 分钟）没更新就私聊主人（不靠 bridge 活着）。
# 只写文件不启用（Mac 没有 systemd，不写）：systemctl --user link 这两个文件再 enable --now 定时器，见 docs/guide.md
if not IS_MAC:
    with open(os.path.join(INST, f"{SLUG}-yb-watchdog.service"), "w") as f:
        f.write(f"[Unit]\nDescription={SLUG} {say('watchdog: messages the owner directly when heartbeat is over 300 seconds stale', '看门狗：heartbeat 超过 300 秒没更新就私聊主人')}\n\n[Service]\nType=oneshot\n"
                f"WorkingDirectory={INST}\nEnvironment=PATH={path_env}\nExecStart={PY} {os.path.join(INST, 'scheduler.py')} watchdog\n")
    with open(os.path.join(INST, f"{SLUG}-yb-watchdog.timer"), "w") as f:
        f.write(f"[Unit]\nDescription={SLUG} {say('watchdog timer (every 2 minutes)', '看门狗定时器（每 2 分钟）')}\n\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=2min\n\n[Install]\nWantedBy=timers.target\n")
# 没合进的守则基线不前移，下次升级还会列出同一批：回执只报这一次新出现的（跟上一次记的 rules_left 比），以前报过的不再重复，全量照留。
# 同一次升级里 scaffold 被重跑（升级中断后接着做）：版本和全量都没变，沿用上次算出的新项，不清空
_rules_new = [x for x in rules_left if x not in (META.get("rules_left") or [])]
if META.get("commit") == HEAD and (META.get("rules_left") or []) == list(rules_left): _rules_new = list(META.get("rules_left_new") or [])
write_meta(rules_commit, rules_left, RULES_OVERSIZE, HARNESS_LISTS_DROPPED, _rules_new)
open(os.path.join(INST, ".gitignore"), "w").write("releases/\ncurrent\nstate/\nlogs/\ninbox/\nnode_modules/\n_tmp/\n__pycache__/\nchat-ws/\n")
if DO_NPM:   # 放最后：装不上也不留半成品
    try:
        r = subprocess.run(NPM, cwd=INST, capture_output=True, text=True)
        err = "" if r.returncode == 0 else r.stdout[-800:] + r.stderr[-800:] or f"退出码 {r.returncode}"
    except OSError as e: err = str(e)
    print("npm install:", "失败\n" + err if err else "成功")
    if err: NOTES.append(f"企微的依赖没装上，连不了企微。补：{NPM_HINT}")
if DO_FEISHU_NPM:   # 官方 SDK 装在新 release 的 channels/feishu_gateway 里；失败不挡生成，运行时退回 lark-cli 传输
    try:
        r = subprocess.run(FEISHU_NPM, cwd=FEISHU_GW_DIR, capture_output=True, text=True)
        err = "" if r.returncode == 0 else (r.stdout[-800:] + r.stderr[-800:] or f"退出码 {r.returncode}")
    except OSError as e: err = str(e)
    print("feishu gateway npm ci:", "失败\n" + err if err else "成功")
    if err: NOTES.append(f"飞书共享网关的依赖没装上，这次退回 lark-cli 传输（发消息仍可用，卡片没有同步应答）。补：{FEISHU_NPM_HINT}")
if HARNESS_LISTS_DROPPED:   # /upgrade 的回执另由服务从生成记录里取这一条（bridge_watch.upgrade_tick）
    print("智能体配置：" + _jt("upgrade.harness_lists_dropped", keys="、".join(HARNESS_LISTS_DROPPED)))
if TZ_WRITE:
    if TZ_WRITTEN and TZ_UPGRADE:
        print(f"时区：补了 {TZ_WRITE}（上一版没写或写空都按北京时间），定时任务钟点不变；要跟系统改成 {TZ_SYSTEM}：编辑 config.json 的 timezone，改完重启服务。")
    elif TZ_WRITTEN:
        print(f"时区：{TZ_WRITE}（" + ("没探到系统时区，按兜底 UTC" if TZ_FALLBACK else "按这台机器的系统时区") + "写入）。要改：编辑 config.json 的 timezone，改完重启服务。")
_DISP = _i18n.version_label(VERSION, BUILDS if BUILDS >= 0 else None, HEAD, "en" if EN else "zh")
if not NOTES: print(f"完成（Yonty Bot v{_DISP}）。下一步：python3 bridge.py --cache-check 3")
else: print(f"完成（Yonty Bot v{_DISP}），还差 {len(NOTES)} 样：\n" + "\n".join("  - " + n for n in NOTES) + "\n补齐后下一步：python3 bridge.py --cache-check 3")
