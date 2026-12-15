#!/usr/bin/env python3
"""升级前重放护栏：用最近真实执行成功的工具调用，对照实例现状和新代码会怎么判。

Input:  实例目录、新代码目录、天数（默认 7）；~/.claude/projects 下能对应到实例会话或任务工作树的 Claude jsonl
Output: 新增拦截按原因分组（条数和脱敏例子）、新增放行、未覆盖项；--json 时输出机器可读 JSON。有新增拦截退出 1，没有为 0，输入或护栏装配失败为 2
Pos:    升级前检查工具。只调护栏钩子判定，不执行被重放的工具、不联网、不写实例；钩子的日志、设备租约等状态写进临时影子实例，跑完随临时目录删除。
        非 Claude 的原生会话格式和 Claude 权限规则的非常规写法不在本版覆盖范围内，输出里写明；还原不出身份的调用单列，不按身份猜。
"""
import argparse
import copy
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from scaffold_manifest import CODE, CODE_DIRS, HOOKS
except ImportError:   # 脚本被单独拷走时仍能给出清楚错误，不去猜实例结构
    CODE, CODE_DIRS, HOOKS = (), (), ()

READ_TOOLS = {"Read", "NotebookRead", "Grep", "Glob", "LS"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
PATH_KEYS = ("file_path", "notebook_path", "path")
CONTENT_KEYS = {"content", "old_string", "new_string", "todos", "edits", "prompt", "description"}
HOOK_TIMEOUT = 20
CHAIN_TIMEOUT = 40


def xpand(path):
    return os.path.abspath(os.path.expanduser(str(path or "")))


def rpath(path, cwd=None):
    s = os.path.expanduser(str(path or ""))
    if s and not os.path.isabs(s): s = os.path.join(str(cwd or os.sep), s)
    return os.path.realpath(s) if s else ""


def under(path, root):
    if not path or not root: return False
    try: return os.path.commonpath((path, root)) == root
    except (OSError, ValueError): return False


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f: obj = json.load(f)
        return obj
    except (OSError, ValueError, RecursionError):
        return default


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def parse_ts(x, fallback=0.0):
    if isinstance(x, (int, float)): return float(x)
    if not isinstance(x, str) or not x.strip(): return float(fallback or 0)
    s = x.strip()
    try:
        if s.endswith("Z"): s = s[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(s).timestamp()
    except ValueError:
        return float(fallback or 0)


def clean_text(s, limit=240):
    s = "".join(ch if ch.isprintable() or ch in "\t" else "?" for ch in str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def sanitizer(ctx):
    rows = []
    for token, value in (("<实例>", ctx["instance"]), ("<工作区>", ctx["workdir"]), ("<任务根>", ctx["task_root"]), ("<临时>", ctx.get("tmp", ""))):
        if value: rows.append((value, token))
        if value: rows.append((os.path.realpath(value), token))
    if ctx.get("home"): rows.append((ctx["home"], "~"))
    rows = sorted(set(rows), key=lambda x: len(x[0]), reverse=True)

    def clean(s, limit=240):
        s = str(s or "")
        for src, dst in rows: s = s.replace(src, dst)
        return clean_text(s, limit)
    return clean


def instance_context(instance, days):
    inst_input = xpand(instance)
    inst = os.path.realpath(inst_input)
    cfg_path = os.path.join(inst, "config.json")
    cfg = load_json(cfg_path)
    if not isinstance(cfg, dict): raise RuntimeError("实例 config.json 读不出来或不是对象：" + inst)
    workdir = rpath(cfg.get("workdir") or "~")
    slug = str(cfg.get("service_name") or "fcb-" + os.path.basename(inst))
    task_root = rpath(os.path.join(xpand((cfg.get("tasks") or {}).get("root") or "~/work/.bot-tasks"), slug))
    cutoff = time.time() - float(days) * 86400
    warnings = []

    sessions = load_json(os.path.join(inst, "state", "sessions.json"), {})
    if not isinstance(sessions, dict):
        sessions = {}; warnings.append("state/sessions.json 读不出来，主控会话身份只能靠任务记录还原")
    session_rows = {}
    for key, row in sessions.items():
        if not isinstance(row, dict): continue
        sid = str(row.get("id") or "")
        if sid: session_rows[sid] = row
        if isinstance(key, str) and key: session_rows.setdefault(key, row)

    tasks = []
    troot = os.path.join(inst, "state", "tasks")
    try: names = sorted(os.listdir(troot)) if os.path.isdir(troot) else []
    except OSError: names = []
    for name in names:
        p = os.path.join(troot, name, "task.json")
        if not os.path.isfile(p): continue
        try:
            if os.path.getsize(p) > 5 * 1024 * 1024:
                warnings.append("任务记录过大未读：" + name); continue
            row = load_json(p)
        except OSError:
            row = None
        if isinstance(row, dict):
            row.setdefault("id", int(name) if name.isdigit() else name)
            tasks.append(row)
    if os.path.isdir(troot) and not tasks: warnings.append("没读到任务记录，任务会话身份可能还原不出来")

    target_cwds = {inst, workdir, task_root}
    chat_ws = os.path.join(inst, "chat-ws")
    try:
        for name in os.listdir(chat_ws):
            p = os.path.join(chat_ws, name)
            if os.path.isdir(p): target_cwds.add(os.path.realpath(p))
    except OSError: pass
    by_cwd, by_sid = {}, {}
    for t in tasks:
        wt = rpath(t.get("worktree") or "")
        if wt:
            target_cwds.add(wt); by_cwd.setdefault(wt, []).append(t)
        sid = str(t.get("session_id") or "")
        if sid: by_sid.setdefault(sid, []).append(t)
    nonclaude = sorted({str(t.get("agent") or "claude") for t in tasks
                        if str(t.get("agent") or "claude") != "claude" and float(t.get("created") or time.time()) >= cutoff})
    return {"instance": inst, "instance_input": inst_input, "config": cfg, "config_path": cfg_path, "workdir": workdir, "task_root": task_root,
            "chat_ws": os.path.realpath(chat_ws), "target_cwds": sorted(target_cwds), "sessions": session_rows,
            "tasks": tasks, "tasks_by_cwd": by_cwd, "tasks_by_sid": by_sid, "warnings": warnings,
            "cutoff": cutoff, "nonclaude": nonclaude}


def scoped_cwd(ctx, cwd, sid):
    rp = rpath(cwd or "")
    if sid and (sid in ctx["sessions"] or sid in ctx["tasks_by_sid"]): return True
    if not rp: return False
    if rp in ctx["target_cwds"]: return True
    if under(rp, ctx["task_root"]) or under(rp, ctx["chat_ws"]): return True
    return bool(ctx["workdir"] and under(rp, ctx["workdir"]))


def tail_lines(path, max_bytes):
    size = os.path.getsize(path)
    start = max(0, size - max_bytes)
    dropped = 0
    with open(path, "rb") as f:
        left = start
        while left > 0:   # 前面不读的部分只数行数，好在输出里写清截掉多少
            chunk = f.read(min(left, 1 << 20))
            if not chunk: break
            dropped += chunk.count(b"\n"); left -= len(chunk)
        f.seek(start)
        data = f.read()
    if start:
        cut = data.find(b"\n")
        data = data[cut + 1:] if cut >= 0 else b""
        dropped += 1
    return data.decode("utf-8", "replace").splitlines(), dropped, len(data)


def claude_project_files(home, cutoff):
    base = os.path.join(home, ".claude", "projects")
    out, notes = [], []
    if not os.path.isdir(base):
        notes.append("没有找到 ~/.claude/projects，Claude 会话记录未覆盖")
        return out, notes
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for name in files:
            if not name.endswith(".jsonl"): continue
            p = os.path.join(root, name)
            try: st = os.stat(p)
            except OSError: continue
            if st.st_mtime + 3600 < cutoff: continue
            out.append((p, st.st_mtime))
    out.sort(key=lambda x: x[1], reverse=True)
    if not out: notes.append("~/.claude/projects 里没有天数窗口内有改动的 jsonl")
    return out, notes


def iter_claude_success(path, mtime, cutoff, max_bytes, max_rows):
    lines, dropped, nbytes = tail_lines(path, max_bytes)
    if len(lines) > max_rows:
        dropped += len(lines) - max_rows
        lines = lines[-max_rows:]
    pending, rows, bad = {}, 0, 0
    for line in lines:
        rows += 1
        try: obj = json.loads(line)
        except ValueError:
            bad += 1; continue
        if not isinstance(obj, dict): continue
        typ = obj.get("type")
        stamp = parse_ts(obj.get("timestamp"), mtime)
        content = (obj.get("message") or {}).get("content") if isinstance(obj.get("message"), dict) else None
        if not isinstance(content, list): continue
        if typ == "assistant":
            for b in content:
                if not isinstance(b, dict) or b.get("type") != "tool_use": continue
                tid = str(b.get("id") or "")
                if not tid: continue
                pending[tid] = {"tool": str(b.get("name") or ""), "input": copy.deepcopy(b.get("input") or {}),
                                "cwd": str(obj.get("cwd") or ""), "session_id": str(obj.get("sessionId") or obj.get("session_id") or Path(path).stem),
                                "ts": stamp, "source": "claude"}
        elif typ == "user":
            for b in content:
                if not isinstance(b, dict) or b.get("type") != "tool_result": continue
                tid = str(b.get("tool_use_id") or "")
                ev = pending.pop(tid, None)
                if ev is None: continue
                if b.get("is_error") is True or str(b.get("is_error") or "").lower() == "true": continue
                if ev["ts"] >= cutoff or stamp >= cutoff:
                    ev["result_ts"] = stamp
                    yield ev
    if dropped:
        yield {"tool": "", "input": {}, "truncated_marker": True, "dropped": dropped, "bytes": nbytes, "bad_rows": bad, "source": "claude"}


def scan_claude(ctx, home, days, max_file_mb, max_rows):
    files, notes = claude_project_files(home, ctx["cutoff"])
    events, stats = [], {"files": 0, "rows_success": 0, "outside_scope": 0, "truncated_files": 0, "dropped_rows": 0}
    for path, mtime in files:
        stats["files"] += 1
        for ev in iter_claude_success(path, mtime, ctx["cutoff"], int(max_file_mb * 1024 * 1024), max_rows):
            if ev.get("truncated_marker"):
                stats["truncated_files"] += 1; stats["dropped_rows"] += ev["dropped"]; continue
            if not ev.get("tool"): continue
            if scoped_cwd(ctx, ev.get("cwd"), ev.get("session_id")):
                stats["rows_success"] += 1; events.append(ev)
            else:
                stats["outside_scope"] += 1
    notes += ctx["warnings"]
    return events, stats, notes


def bool01(x):
    if x is True: return "1"
    if x is False: return "0"
    return None


def session_identity(row):
    env = row.get("env")
    if not (isinstance(env, (list, tuple)) and len(env) >= 4): return None
    owner, private = bool01(env[0]), bool01(env[1])
    if owner is None or private is None: return None
    chat_id, channel = str(env[2] or ""), str(env[3] or "feishu")
    kind = "owner_private" if owner == "1" and private == "1" else "owner_chat" if owner == "1" else "chat"
    label = {"owner_private": "主人私聊", "owner_chat": "主人触发的会话", "chat": "普通会话"}[kind]
    return {"kind": kind, "label": label,
            "env": {"FCB_OWNER": owner, "FCB_PRIVATE": private, "FCB_CHAT_ID": chat_id, "FCB_CHANNEL": channel}}


def task_identity(t):
    if not isinstance(t.get("requester"), dict): return None
    origin = t.get("origin") if isinstance(t.get("origin"), dict) else {}
    owner = "1" if t["requester"].get("owner") else "0"
    env = {"FCB_OWNER": owner, "FCB_PRIVATE": "0", "FCB_CHAT_ID": str(origin.get("chat_id") or ""),
           "FCB_CHANNEL": str(origin.get("channel") or "feishu"), "FCB_TASK_ID": str(t.get("id") or "")}
    if t.get("schedule"):
        env["FCB_OWNER"] = "0"; env["FCB_SCHEDULE"] = str(t.get("schedule") or ""); env["FCB_SCOPE"] = str(t.get("scope") or "")
    elif t.get("member") and t.get("scope") and not t.get("box_scope"):
        env["FCB_SCOPE"] = str(t.get("scope") or "")
    if t.get("chat"): env["FCB_CHAT"] = "1"
    if t.get("schedule"): kind, label = "schedule", "定时运行"
    elif t.get("member") and t.get("scope") and not t.get("box_scope"): kind, label = "scoped_member", "带范围的成员"
    elif t.get("scope") and not t.get("box_scope"): kind, label = "scoped_task", "带范围的任务"
    elif t.get("member"): kind, label = "member", "成员任务"
    elif owner == "1": kind, label = "owner_task", "主人派的任务"
    else: kind, label = "task", "普通任务"
    return {"kind": kind, "label": label, "env": env, "task": t}


def resolve_identity(ev, ctx):
    cwd = rpath(ev.get("cwd") or "")
    rows = ctx["tasks_by_cwd"].get(cwd) or []
    if len(rows) == 1:
        ident = task_identity(rows[0])
        if ident: return ident, ""
    sid = str(ev.get("session_id") or "")
    rows = ctx["tasks_by_sid"].get(sid) or []
    if len(rows) == 1:
        ident = task_identity(rows[0])
        if ident: return ident, ""
    if len(rows) > 1: return None, "同一个会话号对应多件任务"
    row = ctx["sessions"].get(sid)
    if row:
        ident = session_identity(row)
        if ident: return ident, ""
        return None, "主控会话状态里没有可还原的身份"
    return None, "会话号不在实例状态里，cwd 也没对上任务工作树"


def copy_shadow_code(instance, shadow):
    shadow = Path(shadow); src = Path(instance)
    missing = []
    for name in CODE:
        if (src / name).is_file() or (src / name).is_symlink(): shutil.copy2(src / name, shadow / name)
        else: missing.append(name)
    for name in CODE_DIRS:
        if (src / name).is_dir(): shutil.copytree(src / name, shadow / name, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        else: missing.append(name + "/")
    (shadow / "hooks").mkdir(exist_ok=True)
    for name in HOOKS:
        if (src / "hooks" / name).is_file() or (src / "hooks" / name).is_symlink(): shutil.copy2(src / "hooks" / name, shadow / "hooks" / name)
        else: missing.append("hooks/" + name)
    return missing


def check_wired_hooks(settings, where):
    """设置里 PreToolUse 点名要跑的钩子文件都得在，缺一个判出来的就不是那份护栏，按装配失败报。
    只按清单缺的不算：实例还没升级时，本来就没有新版才加的钩子。"""
    gone = set()
    for group in (settings.get("hooks") or {}).get("PreToolUse") or []:
        for h in (group.get("hooks") or []) if isinstance(group, dict) else []:
            for path in re.findall(r"""[^\s"'=]+/hooks/[\w.-]+\.(?:py|sh|mjs)""", str(h.get("command") or "") if isinstance(h, dict) else ""):
                if not os.path.isfile(os.path.expanduser(path)): gone.add("hooks/" + os.path.basename(path))
    if gone: raise RuntimeError(where + "装配不起来：设置里要跑的钩子文件不在：" + "、".join(sorted(gone)))


def shadow_tasks(ctx, shadow):
    for t in ctx["tasks"]:
        tid = str(t.get("id") or "")
        if not tid.isdigit(): continue
        keep = {k: t.get(k) for k in ("id", "member", "scope", "scope_kind", "schedule", "status", "requester", "project", "num", "agent") if k in t}
        write_json(Path(shadow) / "state" / "tasks" / tid / "task.json", keep)


def prepare_old(ctx, tmp):
    shadow = Path(tmp) / "old"
    shadow.mkdir()
    missing = copy_shadow_code(ctx["instance"], shadow)
    shadow_tasks(ctx, shadow)
    settings = load_json(os.path.join(ctx["instance"], "claude-settings.json"))
    if not isinstance(settings, dict): raise RuntimeError("实例 claude-settings.json 读不出来或不是对象")
    check_wired_hooks(settings, "旧护栏")
    return {"root": str(shadow), "settings": settings, "missing": missing, "name": "旧护栏"}


def prepare_new(ctx, newcode, tmp):
    newcode = os.path.realpath(xpand(newcode))
    scaffold = os.path.join(newcode, "scripts", "scaffold.py")
    if not os.path.isfile(scaffold): raise RuntimeError("新代码目录里没有 scripts/scaffold.py：" + newcode)
    shadow = Path(tmp) / "new"
    shadow.mkdir()
    shutil.copy2(ctx["config_path"], shadow / "config.json")
    for extra in ("yonty-bot.json", os.path.join("state", "projects.json")):
        src = Path(ctx["instance"]) / extra
        if src.is_file():
            dst = shadow / extra; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src, dst)
    cmd = [sys.executable, scaffold, str(shadow), "--no-npm"]
    if ctx["config"].get("cross_im_read"): cmd.append("--confirm-cross-im")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run(cmd, cwd=newcode, capture_output=True, text=True, timeout=180, env=env)
    if r.returncode:
        raise RuntimeError("新代码 scaffold 影子实例失败：\n" + clean_text((r.stdout or "") + (r.stderr or ""), 1000))
    settings = load_json(shadow / "claude-settings.json")
    if not isinstance(settings, dict): raise RuntimeError("新代码 scaffold 没生成可读 claude-settings.json")
    # scaffold 在影子实例里生成权限规则，实例路径那一截写回真实实例；钩子命令仍指向影子里的新代码。
    perms = settings.get("permissions") or {}
    for key in ("deny", "allow"):
        if isinstance(perms.get(key), list):
            perms[key] = [x.replace(str(shadow), ctx["instance"]).replace(os.path.realpath(str(shadow)), ctx["instance"]) if isinstance(x, str) else x for x in perms[key]]
    shadow_tasks(ctx, shadow)
    check_wired_hooks(settings, "新护栏")
    return {"root": str(shadow), "settings": settings, "missing": [], "name": "新护栏"}


def hook_matcher_hit(matcher, tool):
    if matcher in (None, "", "*"): return True
    if not isinstance(matcher, str): return False
    if re.fullmatch(r"[A-Za-z0-9_|]+", matcher): return tool in matcher.split("|")
    try: return re.search(matcher, tool) is not None
    except re.error: return False


def hook_specs(side):
    out, unsupported = [], []
    groups = ((side["settings"].get("hooks") or {}).get("PreToolUse") or [])
    for group in groups:
        if not isinstance(group, dict): continue
        matcher = group.get("matcher")
        for h in group.get("hooks") or []:
            if not isinstance(h, dict) or h.get("type", "command") != "command": continue
            raw = str(h.get("command") or "")
            try: parts = shlex.split(raw)
            except ValueError:
                unsupported.append(raw[:80]); continue
            idx = next((i for i, x in enumerate(parts) if os.path.basename(x) in HOOKS and x.endswith((".py", ".sh", ".mjs"))), -1)
            if idx < 0:
                unsupported.append(raw[:80]); continue
            parts[idx] = os.path.join(side["root"], "hooks", os.path.basename(parts[idx]))
            if not os.path.isfile(parts[idx]):
                unsupported.append(os.path.basename(parts[idx]) + " 不在影子实例"); continue
            if idx and not os.path.isabs(parts[0]): parts[0] = sys.executable
            out.append({"matcher": matcher, "argv": parts, "hook": os.path.basename(parts[idx])})
    return out, sorted(set(unsupported))


def perm_glob(spec):
    """Claude 路径规则里的通配：**/ 盖任意层目录，/** 盖目录下全部，* 盖一层里的一段。"""
    out, i = "", 0
    while i < len(spec):
        if spec.startswith("**/", i): out += "(?:.*/)?"; i += 3
        elif spec.startswith("/**", i): out += "(?:/.*)?"; i += 3
        elif spec[i] == "*": out += "[^/]*"; i += 1
        else: out += re.escape(spec[i]); i += 1
    return out


def perm_paths(args, cwd):
    out = []
    vals = [args.get(k) for k in PATH_KEYS if isinstance(args.get(k), str) and args.get(k)]
    if not vals and cwd: vals = [cwd]
    for v in vals:
        x = os.path.expanduser(v)
        out += [os.path.normpath(x), os.path.realpath(os.path.join(cwd or os.sep, x))]
    return list(dict.fromkeys(out))


def perm_path_rule(spec, paths, cwd, home):
    """服务会写出的 Read/Edit/Write 路径规则：// 是绝对路径，/ 开头相对本轮项目根，~/ 是家目录，其余按通配。"""
    spec = str(spec or "")
    if spec.startswith("//"): core, wild = spec[1:], False
    elif spec.startswith("/"): core, wild = os.path.join(cwd or os.sep, spec[1:]), False
    elif spec.startswith("~/"): core, wild = os.path.join(home, spec[2:]), False
    else: core, wild = spec, True
    if wild:
        try: rx = re.compile("^" + perm_glob(core) + "$")
        except re.error: return False
        return any(rx.match(x) for x in paths)
    core = os.path.normpath(os.path.expanduser(core))
    if core.endswith(os.sep + "**") or core.endswith("/**"):
        base = os.path.normpath(core[:-3])
        return any(x == base or under(x, base) for x in paths)
    return any(x == core or under(x, core) for x in paths)


def native_denied(settings, tool, args, cwd, unsupported):
    deny = ((settings.get("permissions") or {}).get("deny") or [])
    if not isinstance(deny, list): return "", []
    bad, home = [], os.path.realpath(os.path.expanduser("~"))
    paths = perm_paths(args if isinstance(args, dict) else {}, cwd)
    cmd = str((args or {}).get("command") or "") if isinstance(args, dict) else ""
    parts = [cmd.strip()] + [x.strip() for x in re.split(r"\s*(?:&&|\|\||;|\|)\s*", cmd) if x.strip()]
    for rule in deny:
        if not isinstance(rule, str): continue
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9_]*)(?:\((.*)\))?", rule.strip())
        if not m:
            bad.append(rule); continue
        name, spec = m.group(1), m.group(2)
        if spec is None:
            if tool == name: return "Claude 权限拒绝表：" + rule, bad
            continue
        if name in ("Read", "Edit", "Write"):
            covered = {"Read": READ_TOOLS, "Edit": WRITE_TOOLS, "Write": {"Write"}}[name]
            if tool in covered and perm_path_rule(spec, paths, cwd, home): return "Claude 权限拒绝表：" + name + " 路径规则", bad
        elif name == "Bash" and spec.endswith(":*"):
            if tool == "Bash" and any(x == spec[:-2] or x.startswith(spec[:-2] + " ") for x in parts if x):
                return "Claude 权限拒绝表：Bash 前缀规则", bad
        elif name == "WebFetch" and spec.startswith("domain:"):
            if tool == "WebFetch":
                u = str((args or {}).get("url") or "")
                mm = re.match(r"\s*[a-z][a-z0-9+.-]*://([^/?#\s]+)", u, re.I)
                host = (mm.group(1) if mm else u).split("@")[-1].split(":")[0].split("/")[0].lower().rstrip(".")
                if host == spec[7:].lower().rstrip("."): return "Claude 权限拒绝表：WebFetch 域名规则", bad
        else:
            bad.append(rule)
    return "", sorted(set(bad))

def reset_dynamic_state(shadow):
    devices = Path(shadow) / "state" / "devices"
    if devices.exists(): shutil.rmtree(devices)
    devices.mkdir(parents=True, exist_ok=True)


def instance_rewrite(value, instance, shadow, instance_input=""):
    if not instance or instance == shadow: return value
    out = str(value or "").replace(instance, shadow).replace(os.path.realpath(instance), shadow)
    return out.replace(instance_input, shadow) if instance_input and instance_input != instance else out


def run_hook(spec, payload, env, cwd, timeout=HOOK_TIMEOUT):
    try:
        r = subprocess.run(spec["argv"], input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True,
                           env=env, cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"allow": False, "hook": spec["hook"], "category": "hook_timeout", "detail": spec["hook"] + " 超过时限"}
    except OSError as e:
        return {"allow": False, "hook": spec["hook"], "category": "hook_start_error", "detail": clean_text(e)}
    if r.returncode != 0:
        reason = clean_text(r.stderr or ("exit " + str(r.returncode)))
        return {"allow": False, "hook": spec["hook"], "category": category_of(reason, spec["hook"]), "detail": reason}
    out = (r.stdout or "").strip()
    if out:
        try:
            obj = json.loads(out)
            hook = obj.get("hookSpecificOutput") or {}
            decision = hook.get("permissionDecision")
            if decision in ("deny", "ask"):
                return {"allow": False, "hook": spec["hook"], "category": category_of(hook.get("permissionDecisionReason") or out, spec["hook"]),
                        "detail": hook.get("permissionDecisionReason") or clean_text(out)}
            if isinstance(hook.get("updatedInput"), dict):
                payload["tool_input"] = hook["updatedInput"]
        except ValueError:
            return {"allow": False, "hook": spec["hook"], "category": "hook_output_error", "detail": "stdout 不是规范 JSON"}
    return {"allow": True, "hook": spec["hook"], "category": "", "detail": ""}


HOOK_CATEGORIES = {
    "permissions": "native_permission",
    "scope_guard.py": "scope_boundary",
    "private_guard.py": "private_path",
    "git_guard.py": "git_boundary",
    "command_guard.py": "command_rule",
    "device_guard.py": "device_boundary",
    "irreversible_gate.py": "irreversible_gate",
    "lark_identity.py": "im_identity",
    "wecom_guard.py": "im_identity",
    "mcp_guard.py": "mcp_boundary",
}
CATEGORY_ZH = {
    "native_permission": "Claude 权限拒绝表", "scope_boundary": "权限范围边界", "credential": "凭据或登录态",
    "private_path": "私密路径", "git_boundary": "git/代码平台边界", "command_rule": "命令限制",
    "device_boundary": "设备红线或租约", "irreversible_gate": "不可逆操作闸门", "im_identity": "IM 身份边界",
    "mcp_boundary": "MCP 边界", "hook_timeout": "护栏超时", "hook_start_error": "护栏没跑起来",
    "hook_output_error": "护栏输出异常", "hook_deny": "护栏拦截",
}
CREDENTIAL_WORDS = ("/.ssh", "/.aws", "/.gnupg", "/.azure", "/.aliyun", "/.tccli", "/.config/gcloud", "/.netrc",
                    "/.git-credentials", "/.claude", r"\.ssh", r"\.aws")


def category_of(reason, hook):
    return HOOK_CATEGORIES.get(hook, "hook_deny")


def category_for_event(verdict, ev):
    cat = verdict.get("category") or "hook_deny"
    if verdict.get("hook") != "scope_guard.py": return cat
    text = json.dumps(ev.get("input") or {}, ensure_ascii=False).replace("~", os.path.expanduser("~")).casefold()
    return "credential" if any(w.casefold() in text for w in CREDENTIAL_WORDS) else cat

def base_env(ctx, ident, tmp):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": ctx.get("home") or os.path.expanduser("~"),
           "LANG": os.environ.get("LANG", "C.UTF-8"), "FCB_CONFIG": ctx["config_path"],
           "YB_HOOK_LOG": os.path.join(tmp, "hook.log"), "PYTHONDONTWRITEBYTECODE": "1"}
    for key in ("USER", "LOGNAME", "TMPDIR", "TZ"):
        if os.environ.get(key): env[key] = os.environ[key]
    env.update({k: str(v) for k, v in ident["env"].items()})
    return env


def judge(side, specs, ev, ident, ctx, tmp, unsupported_native):
    args = copy.deepcopy(ev.get("input") or {})
    reason, bad_rules = native_denied(side["settings"], ev["tool"], args, ev.get("cwd") or "", unsupported_native)
    unsupported_native.extend(bad_rules)
    if reason: return {"allow": False, "hook": "permissions", "category": "native_permission", "detail": reason}
    reset_dynamic_state(side["root"])
    env = base_env(ctx, ident, tmp)
    payload = {"hook_event_name": "PreToolUse", "tool_name": ev["tool"], "tool_input": args, "cwd": ev.get("cwd") or ctx["workdir"]}
    cwd = payload["cwd"] if os.path.isdir(payload["cwd"]) else side["root"]
    verdict = {"allow": True, "hook": "", "category": "", "detail": ""}
    deadline = time.monotonic() + CHAIN_TIMEOUT
    for spec in specs:
        if not hook_matcher_hit(spec["matcher"], ev["tool"]): continue
        one = copy.deepcopy(payload)
        cmd = ((one.get("tool_input") or {}).get("command"))
        if ev["tool"] == "Bash" and isinstance(cmd, str):
            one["tool_input"]["command"] = instance_rewrite(cmd, ctx["instance"], side["root"], ctx.get("instance_input", ""))
        left = deadline - time.monotonic()
        if left <= 0: return {"allow": False, "hook": spec["hook"], "category": "hook_timeout", "detail": "护栏链超过总时限"}
        verdict = run_hook(spec, one, env, cwd, timeout=min(HOOK_TIMEOUT, max(1, left)))
        if isinstance((one.get("tool_input") or {}), dict) and one["tool_input"] is not payload["tool_input"]:
            payload["tool_input"] = one["tool_input"]
        if not verdict["allow"]: return verdict
    return verdict


def path_class(path, cwd, ctx):
    p = rpath(path, cwd)
    home = ctx.get("home") or os.path.expanduser("~")
    readable = (os.path.join(home, ".claude", x) for x in ("skills", "commands", "agents", os.path.join("plugins", "cache"), os.path.join("plugins", "marketplaces")))
    if any(p == rpath(x) or under(p, rpath(x)) for x in readable): return "<claude-doc>"
    if under(p, os.path.join(home, ".claude")): return "<claude-state>"
    if under(p, ctx["instance"]): return "<instance>"
    if under(p, ctx["task_root"]): return "<task-worktree>"
    if under(p, ctx["workdir"]): return "<workdir>"
    if under(p, home): return "<home>"
    return "<abs>"


def command_shape(cmd, cwd, ctx):
    try: words = shlex.split(str(cmd or ""), posix=True)
    except ValueError: words = str(cmd or "").split()
    if not words: return ("empty",)
    base = os.path.basename(words[0])
    if base.startswith("python") and any(w.endswith("tasks.py") for w in words[1:3]):
        i = next((i for i, w in enumerate(words) if w.endswith("tasks.py")), 0)
        return ("python-tasks", words[i + 1] if i + 1 < len(words) else "")
    if base == "git": return ("git", words[1] if len(words) > 1 else "")
    if base in ("lark-cli", "wecom-cli"): return (base, words[1] if len(words) > 1 else "")
    return (base, len(words) > 1)


def shape_value(value, key, cwd, ctx):
    if isinstance(value, dict): return {str(k): shape_value(v, str(k), cwd, ctx) for k, v in sorted(value.items())}
    if isinstance(value, list): return ["<list>", len(value)]
    if isinstance(value, str):
        if key in CONTENT_KEYS: return "<content>"
        if key == "command": return command_shape(value, cwd, ctx)
        if key in PATH_KEYS or value.startswith(("/", "~/")): return path_class(value, cwd, ctx)
        return "<str>"
    return type(value).__name__


def event_shape(ev, ident):
    envkey = tuple(sorted((ident or {}).get("env", {}).items())) if ident else (("unknown", ""),)
    return json.dumps([ev["tool"], shape_value(ev.get("input") or {}, "", ev.get("cwd") or "", CURRENT_CTX),
                       path_class(ev.get("cwd") or "", None, CURRENT_CTX), envkey], ensure_ascii=False, sort_keys=True, default=str)


CURRENT_CTX = {}


def dedupe_events(events, ctx, limit):
    global CURRENT_CTX
    CURRENT_CTX = ctx
    events = sorted(events, key=lambda x: float(x.get("result_ts") or x.get("ts") or 0), reverse=True)
    out, seen, duplicates = [], set(), 0
    idents = {}
    unknown = []
    for ev in events:
        ident, why = resolve_identity(ev, ctx)
        key = event_shape(ev, ident)
        if key in seen:
            duplicates += 1; continue
        seen.add(key)
        ev = dict(ev); ev["identity"] = ident; ev["identity_why"] = why
        if ident is None: unknown.append(ev)
        else: out.append(ev)
        idents[key] = ident
    capped = max(0, len(out) - int(limit))
    return out[:int(limit)], unknown, {"unique": len(out), "duplicates": duplicates, "capped": capped}


def summarize_bash(cmd):
    try: words = shlex.split(str(cmd or ""), posix=True)
    except ValueError: words = str(cmd or "").split()
    if not words: return "Bash（空命令）"
    if any(w.endswith("tasks.py") for w in words):
        i = next((i for i, w in enumerate(words) if w.endswith("tasks.py")), 0)
        op = words[i + 1] if i + 1 < len(words) else ""
        return "Bash python3 <实例>/tasks.py " + (op or "…") + " …"
    base = os.path.basename(words[0])
    if base == "git" and len(words) > 1: return "Bash git " + words[1] + " …"
    if base in ("lark-cli", "wecom-cli") and len(words) > 1: return "Bash " + base + " " + words[1] + " …"
    return "Bash " + base + (" …" if len(words) > 1 else "")


def summarize_event(ev, clean):
    tool, args = ev.get("tool"), ev.get("input") or {}
    if tool == "Bash": return summarize_bash(args.get("command") or "")
    for key in PATH_KEYS:
        if args.get(key): return tool + " " + clean(args[key], 150)
    if tool in ("WebFetch", "WebSearch"):
        u = str(args.get("url") or args.get("query") or "")
        host = re.sub(r"^[a-z]+://", "", u).split("/", 1)[0]
        return tool + " " + (host or "<参数已省>")
    keys = ",".join(sorted(args)[:4])
    return tool + ("(" + keys + ")" if keys else "")


def add_group(groups, ev, verdict, clean):
    verdict = dict(verdict, category=category_for_event(verdict, ev))
    key = verdict["hook"] + "｜" + verdict["category"]
    row = groups.setdefault(key, {"reason": verdict["category"], "hook": verdict["hook"], "count": 0, "examples": []})
    row["count"] += 1
    if len(row["examples"]) < 2:
        row["examples"].append({"identity": ev["identity"]["label"], "tool": ev.get("tool"), "summary": summarize_event(ev, clean),
                                "detail": verdict.get("category") or ""})


def compare(events, old, new, ctx, tmp):
    old_specs, old_bad = hook_specs(old)
    new_specs, new_bad = hook_specs(new)
    unsupported_native = []
    blocks, allows = {}, {}
    errors = []
    for ev in events:
        try:
            a = judge(old, old_specs, ev, ev["identity"], ctx, tmp, unsupported_native)
            b = judge(new, new_specs, ev, ev["identity"], ctx, tmp, unsupported_native)
        except Exception as e:
            errors.append("护栏判定异常：" + clean_text(e, 160)); continue
        clean = sanitizer(ctx)
        if a["allow"] and not b["allow"]: add_group(blocks, ev, b, clean)
        elif not a["allow"] and b["allow"]: add_group(allows, ev, a, clean)
    return list(blocks.values()), list(allows.values()), {"old_hooks": old_bad, "new_hooks": new_bad,
                                                          "native_rules": sorted(set(unsupported_native)), "errors": errors}


def human_report(out):
    lines = ["护栏重放：最近 {days} 天，Claude 成功调用 {ok} 条，去重后重放 {n} 条，身份不明 {u} 条".format(
        days=out["days"], ok=out["scan"]["successful"], n=out["scan"]["replayed"], u=out["scan"]["unknown_identity"])]
    if out["new_blocks"]:
        lines.append("新增拦截 {} 类、{} 条：".format(len(out["new_blocks"]), sum(x["count"] for x in out["new_blocks"])))
        for g in out["new_blocks"]:
            lines.append("  - {}（{}，{} 条）".format(CATEGORY_ZH.get(g["reason"], g["reason"]), g["hook"], g["count"]))
            for ex in g["examples"]: lines.append("    例：{} {} {}".format(ex["identity"], ex["tool"], ex["summary"]))
    else:
        lines.append("新增拦截：无")
    if out["new_allows"]:
        lines.append("新增放行 {} 类、{} 条：".format(len(out["new_allows"]), sum(x["count"] for x in out["new_allows"])))
        for g in out["new_allows"]: lines.append("  - {}（{}，{} 条）".format(CATEGORY_ZH.get(g["reason"], g["reason"]), g["hook"], g["count"]))
    if out["uncovered"]:
        lines.append("未覆盖 / 注意：")
        for x in out["uncovered"]: lines.append("  - " + x)
    return "\n".join(lines) + "\n"


def build_uncovered(ctx, scan_notes, stats, unknown, compare_notes, capped, days):
    out = list(dict.fromkeys(scan_notes))
    if ctx["nonclaude"]:
        out.append("非 Claude（{}）任务的原生会话记录未接入，未覆盖".format("、".join(ctx["nonclaude"])))
    else:
        out.append("非 Claude 会话记录：近 {} 天任务状态里未发现；本版也未接入其原生记录".format(days))
    if unknown: out.append("有 {} 条调用还原不出身份，未判定（不猜身份）".format(len(unknown)))
    if stats.get("truncated_files"): out.append("{} 个会话文件超过读取上限，只取尾部，截掉前面 {} 行记录，可能漏掉窗口内较早的调用".format(stats["truncated_files"], stats["dropped_rows"]))
    if capped: out.append("去重后的调用超过限量，少回放 {} 条；可用 --limit 调整".format(capped))
    clean = sanitizer(ctx)
    if compare_notes["old_hooks"] or compare_notes["new_hooks"]:
        out.append("claude-settings.json 里有未能识别的钩子命令，未重放：旧 {}；新 {}".format(
            "、".join(clean(x, 80) for x in compare_notes["old_hooks"][:3]) or "无",
            "、".join(clean(x, 80) for x in compare_notes["new_hooks"][:3]) or "无"))
    if compare_notes["native_rules"]:
        out.append("Claude 权限拒绝表里有本版不能复核的规则形状：" + "、".join(clean(x, 100) for x in compare_notes["native_rules"][:4]))
    out.append("设备租约、任务未取指令等动态状态按空影子状态判定；两侧一致，但不一定等于当时瞬间")
    out.extend(compare_notes["errors"])
    return list(dict.fromkeys(x for x in out if x))


def replay(instance, newcode, days=7, limit=120, max_file_mb=32, max_rows=200000):
    home = os.path.realpath(os.path.expanduser("~"))
    ctx = instance_context(instance, days)
    ctx["home"] = home
    with tempfile.TemporaryDirectory(prefix="yonty-guard-replay-") as tmp:
        ctx["tmp"] = tmp
        events, stats, scan_notes = scan_claude(ctx, home, days, max_file_mb, max_rows)
        unique, unknown, dstats = dedupe_events(events, ctx, limit)
        old = prepare_old(ctx, tmp)
        new = prepare_new(ctx, newcode, tmp)
        blocks, allows, compare_notes = compare(unique, old, new, ctx, tmp)
        clean = sanitizer(ctx)
        unknown_examples = [{"tool": x.get("tool"), "summary": summarize_event(x, clean), "why": x.get("identity_why") or ""} for x in unknown[:5]]
        idcounts = {}
        for x in unique: idcounts[x["identity"]["label"]] = idcounts.get(x["identity"]["label"], 0) + 1
        scan = {"files": stats["files"], "successful": stats["rows_success"], "outside_scope": stats["outside_scope"], "identities": idcounts,
                "unique": dstats["unique"], "duplicates": dstats["duplicates"], "capped": dstats["capped"],
                "replayed": len(unique), "unknown_identity": len(unknown), "unknown_examples": unknown_examples}
        out = {"schema": 1, "days": days, "instance": clean(ctx["instance"]), "new_code": clean(os.path.realpath(xpand(newcode))),
               "scan": scan, "new_blocks": blocks, "new_allows": allows,
               "uncovered": build_uncovered(ctx, scan_notes, stats, unknown, compare_notes, dstats["capped"], days)}
        return out


def main(argv=None):
    p = argparse.ArgumentParser(description="升级前重放最近成功的工具调用，列出新护栏新增的拦截")
    p.add_argument("instance", help="实例目录")
    p.add_argument("new_code", help="新代码目录（仓库检出）")
    p.add_argument("--days", type=float, default=7, help="回看天数，默认 7")
    p.add_argument("--limit", type=int, default=120, help="去重后最多重放多少条，默认 120")
    p.add_argument("--max-file-mb", type=float, default=32, help="单个会话文件最多从尾部读多少 MB，默认 32")
    p.add_argument("--max-rows", type=int, default=200000, help="单个会话文件最多解析多少行，默认 200000")
    p.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = p.parse_args(argv)
    if args.days <= 0 or args.limit < 1 or args.max_file_mb <= 0 or args.max_rows < 1:
        print("--days 和 --max-file-mb 要大于 0，--limit 和 --max-rows 至少 1", file=sys.stderr); return 2
    try:
        out = replay(args.instance, args.new_code, args.days, args.limit, args.max_file_mb, args.max_rows)
    except Exception as e:
        print("guard_replay: " + clean_text(e, 500), file=sys.stderr)
        return 2
    if args.json: print(json.dumps(out, ensure_ascii=False, indent=2))
    else: sys.stdout.write(human_report(out))
    return 1 if out["new_blocks"] else 0


if __name__ == "__main__":
    sys.exit(main())
