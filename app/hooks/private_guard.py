#!/usr/bin/env python3
"""PreToolUse 钩子：除了“主人私聊”，挡住私密资料的读取，并让知识库全库搜索自动跳过私密目录。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_PRIVATE（1 = 主人本人私聊）、FCB_CHAT（1 = 对话轮，结构化写只许工作树 _tmp/）、FCB_CONFIG
Output: 命中时 exit 2，stderr 写原因；改写搜索命令时输出 updatedInput；否则 exit 0
Pos:    飞书机器人实例的硬限制，由 claude-settings.json 引用
配置（config.json 的 private）:
  paths:        正则列表，工具参数里出现就拦（路径里的 ~ 和 $HOME 会先展开）；Write、Edit 这类写入工具只看写到哪，正文是文字、里面提到不算
  search_roots: [{"root": "~/notes", "exclude": ["**/private/**"]}]
                对这些目录的全库 rg/grep 自动加排除规则；Grep/Glob 工具和 find 等不能对整个目录用
"""

import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import importlib.util, json, os, sys, types
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

HOME = os.path.expanduser("~")
PRIVATE = os.environ.get("FCB_PRIVATE") == "1"
def _load_wfpath():
    base = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 钩子在实例的 hooks/ 下，wfpath.py 在它上一层
    p = os.path.join(base, "wfpath.py")
    loader = globals().get("_YB_LOAD_CODE") or getattr(sys, "_yb_load_code", None)
    if callable(loader):
        m = types.ModuleType("wfpath_guard_" + os.path.abspath(p))
        m.__file__ = p
        exec(loader(p), m.__dict__)
        return m
    spec = importlib.util.spec_from_file_location("wfpath_guard_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


wfpath = _load_wfpath()
REDLINE_PREFIX = T('机器人红线：')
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
    fp = wfpath.real_or_literal(os.path.expanduser(str(ti.get("file_path") or ti.get("notebook_path") or "")))
    ri = os.path.realpath(inst)
    if fp.startswith(ri + os.sep):
        rules = os.path.realpath(os.path.join(inst, full.get("rules_file", "rules.md")))
        if fp == rules and PRIVATE:
            sys.exit(0)
        scratch_dir = os.path.join(ri, "_tmp")
        in_tmp = fp == scratch_dir or fp.startswith(scratch_dir + os.sep)
        chat_dir = os.path.join(ri, "chat-ws")
        in_chat = fp.startswith(chat_dir + os.sep) and not wfpath._chat_ws_protected(ri, fp)
        wd = full.get("workdir")
        in_wd = False
        if isinstance(wd, str) and wd.strip():
            wp = os.path.realpath(os.path.expanduser(wd) if os.path.isabs(os.path.expanduser(wd)) else os.path.join(inst, wd))
            # 工作区必须是实例目录里面的一层、且目标不是实例受保护路径；等于实例根或是它的上级祖先（workdir=/tmp、实例=/tmp/x）
            # 不能豁免实例受保护路径
            in_wd = (wp != ri and wp.startswith(ri.rstrip(os.sep) + os.sep) and (fp == wp or fp.startswith(wp + os.sep))
                     and not wfpath._instance_core_protected(ri, fp))
        if not in_tmp and not in_chat and not in_wd:
            sys.stderr.write(T('机器人红线：实例目录里只有守则能改，而且只在主人私聊里。代码、钩子、配置要主人在终端里改，被拦了不要绕路。\n'))
            sys.exit(2)

def _defer_write_parse_error(cmd):
    """没有实例路径/工作流路径/写重定向的解析失败交给 scope_guard 的读边界失败关闭，不让本钩子先以异常拦下。
    返回 (是否交给后面, 不能交的原因)。"""
    text = str(cmd or "")
    if any(c in text for c in "<>"): return False, "write redirect"
    roots = [inst, os.path.realpath(inst)] if inst else []
    if inst:
        try: roots += wfpath.workflow_skill_roots(full, inst)
        except Exception as e: return False, str(e) or type(e).__name__
    for r in roots:
        r = str(r or "").rstrip(os.sep)
        if r and (r in text or os.path.normpath(r) in text): return False, "instance/workflow path"
    return True, ""

# 非沙箱 Bash 写到实例受保护路径或工作流 skill：跟结构化写入同一条红线（守则只主人私聊可改，_tmp 和工作区照常）
write_parse_error = None
if inst and tool == "Bash":
    try:
        wt = wfpath.shell_write_targets(str(ti.get("command") or ""), data.get("cwd") or os.getcwd(), HOME)
    except ValueError as e:
        wt, write_parse_error = [], e
    for target in wt:
        why = wfpath.instance_write_forbidden(target, inst, full, PRIVATE)
        if why == "workflow":
            sys.stderr.write(T('机器人红线：工作流 skill 只能主人在终端里改，被拦了不要绕路。\n'))
            sys.exit(2)
        if why == "instance":
            sys.stderr.write(T('机器人红线：实例目录里只有守则能改，而且只在主人私聊里。代码、钩子、配置要主人在终端里改，被拦了不要绕路。\n'))
            sys.exit(2)

# 用户自己的工作流 skill（实例缺省和各项目自己设的）会进成员和任务的提示词：机器人会话谁都不能改，跟角色文件一样，要改主人在终端里改
if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    projects, broken = {}, ""
    if inst:
        pj = os.path.join(inst, "state", "projects.json")
        try:
            with open(pj, encoding="utf-8") as f: projects = json.load(f)
            if not isinstance(projects, dict): broken = T('最外层不是对象')
        except FileNotFoundError: projects = {}   # 新实例还没有 projects.json：没有项目工作流，不拦
        except (OSError, ValueError, RecursionError) as e: broken = getattr(e, "strerror", None) or str(e)
        if not broken and (bad_shape := wfpath.projects_error(projects, full)): broken = T('形状不对（{0}）', bad_shape)
        if broken:
            sys.stderr.write(T('机器人红线：state/projects.json 读不了或已经损坏（') + broken + T('），没法判断哪些文件是项目工作流。这次写入先拦下；主人在终端修好它，或确认按新实例处理后删掉它。\n'))
            sys.exit(2)
    try: vals = [wfpath.workflow_text((full.get("team") or {}).get("workflow"))]
    except wfpath.ShapeError as x:
        sys.stderr.write(T('机器人红线：config.json 的 team.workflow 形状不对（') + str(x) + T('），没法判断哪些文件是工作流。这次写入先拦下；主人在终端修好它。\n'))
        sys.exit(2)
    vals += [wfpath.workflow_text(e.get("workflow")) for e in projects.values()]
    fp = wfpath.real_or_literal(os.path.expanduser(str(ti.get("file_path") or ti.get("notebook_path") or "")))
    for wf in vals:
        if not wf or wf in ("无", "默认", "内置", "版本负责人"): continue
        w = wfpath.absolute(wf, inst or os.sep)   # 老数据里的相对路径按实例目录解释，跟钩子进程的 cwd 无关
        w = os.path.dirname(w) if w.endswith(".md") else w
        w = os.path.realpath(w)   # 比较前归一真实路径，防软链或 .. 绕过
        if fp == w or fp.startswith(w + os.sep):
            sys.stderr.write(T('机器人红线：工作流 skill 只能主人在终端里改，被拦了不要绕路。\n'))
            sys.exit(2)

if os.environ.get("FCB_CHAT") == "1" and tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    raw_fp = str(ti.get("file_path") or ti.get("notebook_path") or "")
    cwd = data.get("cwd") or os.getcwd()
    if not wfpath.chat_write_allowed(raw_fp, cwd):
        safe_fp = "".join(c if c.isprintable() else "?" for c in raw_fp)[:200]
        sys.stderr.write(REDLINE_PREFIX + wfpath.tr_cfg("scope.chat_write_blocked", full, path=safe_fp) + "\n")
        sys.exit(2)

if PRIVATE:
    sys.exit(0)

bad_private = [p for p in wfpath.regex_problems(full) if p["key"].startswith("private.paths")]
if bad_private:
    sys.stderr.write(REDLINE_PREFIX + wfpath.regex_problem_line(bad_private[0], wfpath.cfg_lang(full)) + "\n")
    sys.exit(2)

# 本实例 tasks.py 里“只带文字或编号、自己不读文件”的命令要放行：grant（申请读被拦路径，路径就写在命令里）、progress、ask、handback 等（正文里常提到私密路径）。
# 不放行的话，下面“命令里出现私密路径就拦”会把拦下提示里教的 grant 这条路拦死，也把一句“读 ~/x 失败了”的进度拦掉（2026-12-05 Devin 真机上撞到，Claude 同理）。
# 只认单独一条或几条连着写的（每条可带前面的 cd … &&、行末可带一个 heredoc：<<'EOF' 正文 EOF，正文是交给服务的话，不判）、参数都是普通单词
# 或不含 $ ` \ 的引号串（引号里可以换行），不许接别的命令、管道、替换，也只认本实例的 tasks.py；
# 读不读由服务那边按“永不批”清单和主人批不批来定。会带路径范围的命令（dispatch、member、plan、schedule 等）不在表里，照拦。
# 任务编号不加引号写成 短名#N 也认（bash 里只有词首的 # 是注释）。判法的细节都在 wfpath.control_cmd。
# 不是通道命令的普通命令，下面按路径规则判时（wfpath.private_hit）也先剥掉行末 heredoc 的正文，只判命令本身：哪些正文能当文字只有一份判法（wfpath.cut_heredocs），
# 跟 app/hooks/ 下别的看 Bash 命令行的护栏（经 hook_failclosed.heredoc_free）、agy 的配置目录护栏共用，五家一致。
TASK_CMDS = ("grant", "progress", "ask", "handback", "docs", "board", "handover", "send", "instruct", "task", "inbox", "help", "reply")


def is_task_cmd(cmd, cwd):
    """单独一条本实例 tasks.py 的通道命令（判法在 wfpath.control_cmd，跟服务共用）。"""
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 钩子在实例的 hooks/ 下，tasks.py 在它上一层
    return wfpath.control_cmd(TASK_CMDS, cmd, cwd, os.path.join(here, "tasks.py"))


if tool == "Bash" and is_task_cmd(ti.get("command"), data.get("cwd") or os.getcwd()):
    sys.exit(0)

X = lambda p: HOME + p[1:] if p.startswith("~") else p   # 范围-读里 ~ 的写法先换成家目录
# 定时任务的一次运行（FCB_SCOPE）：“范围-读”里明确列的私密目录放行，别的私密路径照拦（方案 6.6）
try:
    with open(os.environ.get("FCB_SCOPE") or "") as f: SCOPE_READ = [os.path.realpath(X(p)) for p in json.load(f).get("read") or []]
except Exception:
    SCOPE_READ = []


def block(msg):
    """拦截原因（都以句号收尾）接一句“私密资料只在主人私聊里能碰…”：两句之间留多少空看句末标点，中文句号后面不加空格、英文句号后面加一个
    （空格以前写死在下一句开头，中文实例是“…不能读。 私密资料…”）。scope_guard 的 block 是同一条规则。"""
    msg = (REDLINE_PREFIX + msg).rstrip()
    msg = msg if msg.endswith(("。", "！", "？", ".", "!", "?")) else msg + T('。')
    sys.stderr.write(msg + ("" if msg.endswith(("。", "！", "？")) else " ") + T('私密资料只在主人私聊里能碰，被拦了不要绕路。确实要读，用 python3 ')
                     + os.path.join(inst or ".", "tasks.py")
                     + T(' grant --read 绝对路径 --why 做什么用 申请，主人批了服务替你读。\n')); sys.exit(2)


# 按路径规则拦不拦只有一份判法（wfpath.private_hit）：入参里写到私密路径（config 的 private.paths、实例自己的运行态和主人私聊收到的附件；写入类工具只看写到哪），
# 或者对搜索根目录整个翻、整个搜。失败回执的服务注（tasks_run.private_denied）用同一个函数分清是隐私规则拦的还是权限范围拦的，不另写一套。
kind, hit = wfpath.private_hit(tool, ti, cfg, inst, HOME, SCOPE_READ, hook=data)
if kind == "path":
    block(T('这个路径在当前场景不能读。'))
if kind == "root":
    block(T('对 {0} 整个目录只能用 rg 或 grep 搜索（会自动跳过私密目录），或者指定子目录。', hit['root']) if tool == "Bash"
          else T('不能用 {0} 对 {1} 整个目录搜索。改用 Bash 的 rg（会自动跳过私密目录），或者指定子目录。', tool, hit['root']))
if kind == "rewrite":   # 搜根目录的 rg/grep：改成自动跳过私密目录以后放行
    if write_parse_error is not None: raise write_parse_error
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                      "permissionDecisionReason": T('搜索已自动跳过私密目录'),
                      "updatedInput": dict(ti, command=hit)}}, ensure_ascii=False))
if write_parse_error is not None and not _defer_write_parse_error(ti.get("command"))[0]:
    raise write_parse_error
sys.exit(0)
