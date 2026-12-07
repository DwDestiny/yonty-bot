#!/usr/bin/env python3
"""PreToolUse 钩子：除了“主人私聊”，挡住私密资料的读取，并让知识库全库搜索自动跳过私密目录。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_PRIVATE（1 = 主人本人私聊）、FCB_CONFIG
Output: 命中时 exit 2，stderr 写原因；改写搜索命令时输出 updatedInput；否则 exit 0
Pos:    飞书机器人实例的硬限制，由 claude-settings.json 引用
配置（config.json 的 private）:
  paths:        正则列表，工具参数里出现就拦（路径里的 ~ 和 $HOME 会先展开）
  search_roots: [{"root": "~/notes/kb", "exclude": ["**/people/**", "**/entities/People*"]}]
                对这些目录的全库 rg/grep 自动加排除规则；Grep/Glob 工具和 find 等不能对整个目录用
"""
import importlib.util, json, os, re, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

HOME = os.path.expanduser("~")
PRIVATE = os.environ.get("FCB_PRIVATE") == "1"
def _load_wfpath():
    base = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 钩子在实例的 hooks/ 下，wfpath.py 在它上一层
    p = os.path.join(base, "wfpath.py")
    spec = importlib.util.spec_from_file_location("wfpath_guard_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


wfpath = _load_wfpath()
REDLINE_PREFIX = "机器人红线："
try:
    with open(os.environ["FCB_CONFIG"]) as f: full = json.load(f)
except Exception as e:
    sys.stderr.write(REDLINE_PREFIX + wfpath.config_read_line(e) + "\n")
    sys.exit(2)
cfg = full.get("private", {})


data = json.load(sys.stdin)
tool = data.get("tool_name", "")
ti = data.get("tool_input") or {}

# 实例目录的写入：只有守则能改，而且只在主人私聊里；代码、钩子、配置谁都不能改（行为偏好放守则，改代码走终端）
inst = os.path.dirname(os.environ.get("FCB_CONFIG", ""))
if inst and tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    fp = os.path.realpath(os.path.expanduser(str(ti.get("file_path") or ti.get("notebook_path") or "")))
    ri = os.path.realpath(inst)
    if fp.startswith(ri + os.sep):
        rules = os.path.realpath(os.path.join(inst, full.get("rules_file", "rules.md")))
        if fp == rules and PRIVATE:
            sys.exit(0)
        if not fp.startswith(os.path.join(ri, "_tmp") + os.sep):
            sys.stderr.write("机器人红线：实例目录里只有守则能改，而且只在主人私聊里。代码、钩子、配置要主人在终端里改，被拦了不要绕路。\n")
            sys.exit(2)

# 用户自己的工作流 skill（实例缺省和各项目自己设的）会进成员和任务的提示词：机器人会话谁都不能改，跟角色文件一样，要改主人在终端里改
if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    projects, broken = {}, ""
    if inst:
        pj = os.path.join(inst, "state", "projects.json")
        try:
            with open(pj, encoding="utf-8") as f: projects = json.load(f)
            if not isinstance(projects, dict): broken = "最外层不是对象"
        except FileNotFoundError: projects = {}   # 新实例还没有 projects.json：没有项目工作流，不拦
        except (OSError, ValueError, RecursionError) as e: broken = getattr(e, "strerror", None) or str(e)
        if not broken and (bad_shape := wfpath.projects_error(projects)): broken = "形状不对（" + bad_shape + "）"
        if broken:
            sys.stderr.write("机器人红线：state/projects.json 读不了或已经损坏（" + broken + "），没法判断哪些文件是项目工作流。这次写入先拦下；主人在终端修好它，或确认按新实例处理后删掉它。\n")
            sys.exit(2)
    try: vals = [wfpath.workflow_text((full.get("team") or {}).get("workflow"))]
    except wfpath.ShapeError as x:
        sys.stderr.write("机器人红线：config.json 的 team.workflow 形状不对（" + str(x) + "），没法判断哪些文件是工作流。这次写入先拦下；主人在终端修好它。\n")
        sys.exit(2)
    vals += [wfpath.workflow_text(e.get("workflow")) for e in projects.values()]
    fp = os.path.realpath(os.path.expanduser(str(ti.get("file_path") or ti.get("notebook_path") or "")))
    for wf in vals:
        if not wf or wf in ("无", "默认", "内置", "版本负责人"): continue
        w = wfpath.absolute(wf, inst or os.sep)   # 老数据里的相对路径按实例目录解释，跟钩子进程的 cwd 无关；保护范围不做 realpath
        w = os.path.dirname(w) if w.endswith(".md") else w
        if fp == w or fp.startswith(w + os.sep):
            sys.stderr.write("机器人红线：工作流 skill 只能主人在终端里改，被拦了不要绕路。\n")
            sys.exit(2)

if PRIVATE:
    sys.exit(0)

bad_private = [p for p in wfpath.regex_problems(full) if p["key"].startswith("private.paths")]
if bad_private:
    sys.stderr.write(REDLINE_PREFIX + wfpath.regex_problem_line(bad_private[0], wfpath.cfg_lang(full)) + "\n")
    sys.exit(2)

# 本实例 tasks.py 里“只带文字或编号、自己不读文件”的命令要放行：grant（申请读被拦路径，路径就写在命令里）、progress、ask、handback 等（正文里常提到私密路径）。
# 不放行的话，下面“命令里出现私密路径就拦”会把拦下提示里教的 grant 这条路拦死，也把一句“读 ~/x 失败了”的进度拦掉（2026-12-05 Devin 真机上撞到，Claude 同理）。
# 只认单独一条（可带前面的 cd … &&）、参数都是普通单词或不含 $ ` \ 的引号串（引号里可以换行），不许接别的命令、管道、替换，也只认本实例的 tasks.py；
# 读不读由服务那边按“永不批”清单和主人批不批来定。会带路径范围的命令（dispatch、member、plan、schedule 等）不在表里，照拦。
TASK_CMDS = ("grant", "progress", "ask", "handback", "docs", "board", "handover", "send", "instruct", "task", "inbox", "help")
_W = r"""(?:'[^']*'|"[^"$`\\]*"|[^\s'"$`\\;&|<>(){}*?\[\]!#]+)"""
_TASK_CMD = re.compile(r"(?:cd[ \t]+(" + _W + r")[ \t]*&&[ \t]*)?python3[ \t]+(" + _W + r")[ \t]+(?:" + "|".join(TASK_CMDS) + r")(?:[ \t]+" + _W + r")*")   # 词之间的空白只认空格和制表符：引号外的换行会接上第二条命令


def _unq(w): return w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w


def is_task_cmd(cmd, cwd):
    m = _TASK_CMD.fullmatch((cmd or "").strip())
    if not m: return False
    base = os.path.join(cwd, os.path.expanduser(_unq(m.group(1)))) if m.group(1) else cwd
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py 在它上一层
    p = os.path.expanduser(_unq(m.group(2)))
    return os.path.basename(p) == "tasks.py" and os.path.realpath(os.path.join(base, p)) == os.path.realpath(os.path.join(here, "tasks.py"))


if tool == "Bash" and is_task_cmd(ti.get("command"), data.get("cwd") or os.getcwd()):
    sys.exit(0)
X = lambda p: HOME + p[1:] if p.startswith("~") else p
text = " ".join(str(v) for v in ti.values() if isinstance(v, (str, int)))
for k in ("file_path", "path", "notebook_path"):   # 名字看不出来的软链接，落点也要看
    if isinstance(ti.get(k), str) and ti[k]: text += " " + os.path.realpath(os.path.expanduser(ti[k]))
text = text.replace("${HOME}", HOME).replace("$HOME", HOME)
text = re.sub(r"(?<![\w/])~(?=/|\s|$)", HOME, text)
# 定时任务的一次运行（FCB_SCOPE）：“范围-读”里明确列的私密目录放行，别的私密路径照拦（方案 6.6）
try:
    with open(os.environ.get("FCB_SCOPE") or "") as f: SCOPE_READ = [os.path.realpath(X(p)) for p in json.load(f).get("read") or []]
except Exception:
    SCOPE_READ = []
for r in SCOPE_READ:
    text = re.sub(re.escape(r) + r"(?=/|\s|$|['\"])", "<范围内>", text)

def block(msg):
    sys.stderr.write(REDLINE_PREFIX + msg + " 私密资料只在主人私聊里能碰，被拦了不要绕路。确实要读，用 python3 " + os.path.join(inst or ".", "tasks.py")
                     + " grant --read 绝对路径 --why 做什么用 申请，主人批了服务替你读。\n"); sys.exit(2)

# 实例自己的运行态和主人私聊里收到的附件，一律按私密处理
extra = [re.escape(os.path.join(inst, d)) for d in ("state", "logs", "inbox/private")] if inst else []
for pat in list(cfg.get("paths", [])) + extra:
    p = X(pat)
    if p in text or re.search(p, text):
        block("这个路径在当前场景不能读。")

def grep_ex(globs):
    out = []
    for g in globs:
        if g.endswith("/**"): out.append("--exclude-dir=" + g[:-3].split("/")[-1])
        else: out.append("--exclude='" + g.split("/")[-1] + "'")
    return " ".join(out)

if tool == "Bash":
    cmd = ti.get("command", "")
    new = cmd
    for sr in cfg.get("search_roots", []):
        root = X(sr["root"]).rstrip("/")
        whole = r"(" + re.escape(root) + r"|" + re.escape(sr["root"].rstrip("/")) + r")/?(?=[\s'\";&|)]|$)"
        cd_root = re.search(r"\bcd\s+(" + re.escape(root) + r"|" + re.escape(sr["root"].rstrip("/")) + r")/?(\s|&|;|$)", cmd)
        if not (re.search(whole, text) or cd_root):
            continue
        if re.search(r"\b(ag|ack|find|fd|tree|ls\s+-\w*R|cat\s+\*|xargs)\b", cmd):
            block(f"对 {sr['root']} 整个目录只能用 rg 或 grep 搜索（会自动跳过私密目录），或者指定子目录。")
        rg_ex = " ".join("--glob '!" + g + "'" for g in sr.get("exclude", []))
        new = re.sub(r"\brg(\s)", lambda m: "rg " + rg_ex + m.group(1), new)
        new = re.sub(r"\b(e?grep)(\s)", lambda m: m.group(1) + " " + grep_ex(sr.get("exclude", [])) + m.group(2), new)
    if new != cmd:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                          "permissionDecisionReason": "搜索已自动跳过私密目录",
                          "updatedInput": dict(ti, command=new)}}, ensure_ascii=False))
        sys.exit(0)
elif tool in ("Grep", "Glob"):
    path = X(str(ti.get("path", "")).rstrip("/"))
    for sr in cfg.get("search_roots", []):
        if path and path == X(sr["root"]).rstrip("/"):
            block(f"不能用 {tool} 对 {sr['root']} 整个目录搜索。改用 Bash 的 rg（会自动跳过私密目录），或者指定子目录。")
sys.exit(0)
