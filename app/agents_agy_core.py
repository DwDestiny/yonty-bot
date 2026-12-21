"""Antigravity（agy）基础配置、模型与参数组装（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

__all__ = ('_agy_config_hashes', '_agy_config_digest', '_agy_sha', '_agy_skill_scope', '_agy_skill_file_ok', '_agy_skill_link', '_agy_collect_dir', '_agy_is_allowed_skill_entry', '_agy_bad_skill_entries', '_agy_dotdir_is_repo_skills', '_wfpath', '_cut_heredocs', '_agy_bash_refs_config', '_git_marker', 'repo_root', '_instance_root_from_env', '_agy_scan_to_boundary', 'agy_foreign_above', 'foreign_above', '_same_json_value', '_merge_aliases', '_agy_keymap', '_agy_backmap', '_hook_target_text', '_agy_fingerprint', '_write_agy_hook_log', 'agy_tiered', 'agy_model_ok', '_acp_cap', '_acp_options', '_agy_acp_ids', '_agy_acp_mode_id', '_agy_acp_tool', '_agy_workspace_read_path')
__const__ = ('AGY_TOOLS', 'AGY_KEYS', 'AGY_PATH', 'AGY_PATH_KEYS', 'AGY_FILE_TOOLS', 'AGY_DOTDIRS', 'AGY_SKILL_DIRS', 'AGY_FORBIDDEN_SKILL_NAMES', 'FOREIGN_DIRS', 'HOOK_LOG_TARGET_MAX', '_WFPATH', 'AGY_TIERS', 'AGY_RULES_HEAD', 'AGY_RULES_MAX')

AGY_TOOLS = ag.permcaps.native_tool_map("agy")

AGY_KEYS = {"Bash": {"CommandLine": "command"}, "Write": {"Content": "content"}, "Edit": {"Target": "old_string", "Replacement": "new_string"}}

AGY_PATH = ("Path", "AbsolutePath", "TargetFile", "FilePath", "File")

AGY_PATH_KEYS = AGY_PATH + ("notebook_path",)

AGY_FILE_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit")   # 归一成 Claude 形状的文件类工具：读写走同一套路径护栏

AGY_DOTDIRS = (".agents", ".agent", "_agents", "_agent")   # agy 从工作目录往上到仓库根找这些目录里的配置：另一份同名钩子写 enabled false 就能关掉我们的（实测）

FOREIGN_DIRS = AGY_DOTDIRS + (".devin",)   # agy、Devin 会一并加载的上级配置目录：里面的钩子能关掉服务的，或者在本机直接跑、不过护栏

HOOK_LOG_TARGET_MAX = 500

AGY_SKILL_DIRS = (".agents", ".agent")   # 仓库自带 Agent Skills 只认这两个目录名下的 skills/；_agents、_agent 下无论什么文件一律不收
# 技能目录里任何一段路径命中这些名字就整条拒收（大小写无关）：agy 会当钩子、守则、插件、MCP 或清单加载的东西
AGY_FORBIDDEN_SKILL_NAMES = frozenset(("hooks.json", "plugin.json", "plugins.json", "mcp_config.json", "mcp.json", "rules.json", "skills.json",
                                      "config.json", "settings.json", "gemini-extension.json", ".antigravity-plugin", ".gemini-plugin", ".claude-plugin",
                                      "hooks", "rules", "plugins"))

def _agy_sha(path):
    """一个普通文件的内容指纹。"""
    with open(path, "rb") as h: return hashlib.sha256(h.read()).hexdigest()

def _agy_skill_scope(parts):
    """这条路径在不在仓库技能的范围里：.agents/skills 或 .agent/skills 本身及其下级。"""
    return len(parts) >= 2 and parts[0] in ag.AGY_SKILL_DIRS and parts[1] == "skills"

def _agy_skill_file_ok(ws, parts):
    """普通文件是不是放行的仓库技能：在 skills/<技能名>/ 之下，路径段没有危险清单名，那个技能目录里有 SKILL.md 普通文件。
    散落在 skills 根下的松散文件、没有 SKILL.md 的孤立目录都不算。"""
    if len(parts) < 4 or not ag._agy_skill_scope(parts): return False
    if any(str(p).casefold() in ag.AGY_FORBIDDEN_SKILL_NAMES for p in parts[2:]): return False
    return os.path.isfile(os.path.join(ws, parts[0], "skills", parts[2], "SKILL.md"))

def _agy_skill_link(ws, fp, parts):
    """一条软链能不能放行：必须是仓内相对链（不以 /、NUL、~ 开头），目标存在、指回 skills 之内、不是循环。
    skills 目录本身（.agent/skills -> ../.agents/skills）只许指到 .agents/skills 或 .agent/skills；下级的链必须严格在其内。
    合法返回目标的真实路径，否则空串（绝对链、逃出 skills、断链、环一律不放）。"""
    if not os.path.islink(fp): return ""
    raw = os.readlink(fp)
    if not raw or raw[0] in ("/", "\x00", "~"): return ""
    ws = os.path.realpath(ws)
    target = os.path.realpath(fp)
    if not os.path.exists(target): return ""   # 断链、自己指自己的环
    roots = [os.path.join(ws, d, "skills") for d in ag.AGY_SKILL_DIRS
             if not os.path.islink(os.path.join(ws, d))
             and not os.path.islink(os.path.join(ws, d, "skills"))
             and os.path.isdir(os.path.join(ws, d, "skills"))]
    if len(parts) == 2: return target if target in roots else ""
    return target if any(ag._under(target, r) and target != r for r in roots) else ""

def _agy_collect_dir(ws, path, parts, allow_skills, got, state):
    """递归收一个真实目录下的条目，不跟随没校验的软链。返回 False：有不合规的软链、特殊文件或软链环。
    普通文件（包括危险清单和松散文件）照收进 got，合不合规由 _agy_is_allowed_skill_entry 判；
    allow_skills=False 时任何软链都拒收（与原行为一致），True 时只收经 _agy_skill_link 校验的软链，目标下的文件按真实路径一并哈希。
    state 记着这条链上正在走的目录（防环）和已经走完的目录（软链指回已收过的目录不重复收）。"""
    st = os.stat(path)
    key = (st.st_dev, st.st_ino)
    if key in state["active"]: return False
    if key in state["done"]: return True
    state["active"].add(key)
    names = sorted(os.listdir(path))
    ok = True
    for n in names:
        f = os.path.join(path, n); p = parts + (n,)
        if os.path.islink(f):
            if not allow_skills or not ag._agy_skill_scope(p): ok = False; break
            target = ag._agy_skill_link(ws, f, p)
            if not target: ok = False; break
            got[os.path.relpath(f, ws)] = "symlink:" + os.readlink(f)
            rp = tuple(os.path.relpath(target, ws).split(os.sep))
            if os.path.isdir(target):
                if not ag._agy_collect_dir(ws, target, rp, allow_skills, got, state): ok = False; break
            elif os.path.isfile(target):
                if not ag._agy_skill_file_ok(ws, rp): ok = False; break
                got[os.path.relpath(target, ws)] = ag._agy_sha(target)
            else: ok = False; break
        elif os.path.isdir(f):
            if not ag._agy_collect_dir(ws, f, p, allow_skills, got, state): ok = False; break
        elif os.path.isfile(f):
            got[os.path.relpath(f, ws)] = ag._agy_sha(f)
        else: ok = False; break   # fifo、设备、套接字
    state["active"].discard(key); state["done"].add(key)
    return ok

def _agy_config_hashes(ws, allow_skills=True):
    """工作区里 agy 会认的配置目录下全部文件的 {相对路径: sha256 或 "symlink:目标"}；任何一级是不合规的软链接返回 None。
    allow_skills=True 是缺省：ACP 权限复核（agents_agy_acp）每次答权限前用同一个函数重算指纹，必须和首轮写出的一致，所以它能收任务工作树里
    经严格校验的仓库技能（.agents/skills、.agent/skills 及指向其内部的仓内相对软链）。chat-ws 与零工具单轮在 _write_ws 里显式传 False：
    只认服务自己写的那两份文件，任何外来 skills/ 或软链都不放行。上级目录扫描（_agy_scan_to_boundary）另按 allow_skills 分开。
    普通文件一律收进表里，合不合规由 _agy_is_allowed_skill_entry 判。"""
    got, ws = {}, os.path.realpath(ws)
    state = {"active": set(), "done": set()}
    for d in ag.AGY_DOTDIRS:
        p = os.path.join(ws, d)
        if os.path.islink(p): return None
        if not os.path.lexists(p): continue
        if not os.path.isdir(p): return None
        if not ag._agy_collect_dir(ws, p, (d,), allow_skills, got, state): return None
    return got

def _agy_is_allowed_skill_entry(ws, rel, val):
    """哈希表里这一条是不是合法的仓库技能：落在 skills/<技能名>/ 之下、路径段没有危险清单名、技能目录里有 SKILL.md；
    skills 目录本身的软链条目另按 _agy_skill_link 判；软链条目都按现在的软链重核一遍，被改过指向的不算。"""
    ws = os.path.realpath(ws)
    parts = tuple(str(rel).replace(os.sep, "/").split("/"))
    if not str(val).startswith("symlink:") and len(parts) < 4: return False
    if not ag._agy_skill_scope(parts): return False
    if len(parts) == 2: return str(val).startswith("symlink:") and bool(ag._agy_skill_link(ws, os.path.join(ws, *parts), parts))
    if any(str(p).casefold() in ag.AGY_FORBIDDEN_SKILL_NAMES for p in parts[2:]): return False
    if not os.path.isfile(os.path.join(ws, parts[0], "skills", parts[2], "SKILL.md")): return False
    if str(val).startswith("symlink:"): return bool(ag._agy_skill_link(ws, os.path.join(ws, *parts), parts))
    return True

def _agy_bad_skill_entries(ws, files, dots=None):
    """首轮放行仓库技能前逐条核对：每条都得是合法技能文件或合法软链；skills 根下不许松散文件，每个技能目录都要有 SKILL.md
    （空目录也算不合格）。返回不合格的相对路径（空列表就是全合规）。"""
    ws = os.path.realpath(ws)
    dots = ag.AGY_SKILL_DIRS if dots is None else dots
    bad = sorted(r for r, v in (files or {}).items() if not ag._agy_is_allowed_skill_entry(ws, r, v))
    if bad: return bad
    for d in dots:
        root = os.path.join(ws, d, "skills")
        if not os.path.lexists(root): continue
        if not os.path.isdir(root):
            bad.append(os.path.join(d, "skills"))
            continue
        names = sorted(os.listdir(root))
        for n in names:
            p = os.path.join(root, n)
            if not os.path.isfile(os.path.join(p, "SKILL.md")): bad.append(os.path.relpath(p, ws))
    return bad

def _agy_dotdir_is_repo_skills(top, name):
    """上级目录里的一个 agy 配置目录是不是只装着合法的仓库技能（同一套校验）：空目录、有钩子/守则/插件/清单/_agents
    或不合规软链都不算，照旧当外来配置。"""
    got, top = {}, os.path.realpath(top)
    p = os.path.join(top, name)
    if os.path.islink(p) or not os.path.isdir(p): return False
    if not ag._agy_collect_dir(top, p, (name,), True, got, {"active": set(), "done": set()}): return False
    return bool(got) and not ag._agy_bad_skill_entries(top, got, (name,))

def _agy_config_digest(files):
    """一份配置文件哈希表的稳定指纹：路径和内容差一个字节都不同。"""
    return hashlib.sha256(json.dumps(files or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

_WFPATH = []

def _wfpath():
    """同目录的 wfpath.py 按文件路径取一次（heredoc 正文的判法在那里，跟各护栏共用一份）；读不到返回 None，调用方按切不开处理。"""
    if not ag._WFPATH:
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "wfpath.py")
            spec = importlib.util.spec_from_file_location("yb_agents_wfpath", path)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); ag._WFPATH.append(m)
        except Exception: ag._WFPATH.append(None)
    return ag._WFPATH[0]

def _cut_heredocs(s):
    """把一条命令文字切成 (要判的命令文字, 各个 heredoc 的正文)：判法只有一份（wfpath.cut_heredocs，各护栏共用）。
    实例的 wfpath.py 读不到就当切不开，整段照判。"""
    w = ag._wfpath()
    return w.cut_heredocs(s) if w else (str(s or ""), [])

def _agy_bash_refs_config(command):
    """Bash 命令里有没有提到 agy 的配置目录。agy 干活不需要读它；写法五花八门，提到就按不能改拦下。
    heredoc 的正文是交给程序的话（交回里常贴 ls 的输出），不是 shell 的引号串：先剥掉（_cut_heredocs），只判命令本身——命令行照旧切词，
    正文里的撇号（don't）不让命令变成切不开，正文里出现配置目录的名字也不算提到。
    剥不掉的（没有结束标记、bash 会展开的、交给 bash 这类拿标准输入当程序跑的命令的）整条照判：正文交给 bash 跑时引号拼出来的写法（'.ag'ents）也拦。"""
    s = ag._cut_heredocs(command)[0]
    if any(d in s for d in ag.AGY_DOTDIRS): return True
    try: parts = shlex.split(s)
    except ValueError: return True   # 命令切不开就往严的方向按提到配置目录拦；误判只是拒绝
    for tok in parts:
        tok = re.sub(r"^\d*>>?", "", tok)
        if any(p in ag.AGY_DOTDIRS for p in os.path.normpath(tok).split(os.sep)): return True
    return False

def _git_marker(ws):
    """ws 或它的上级里有没有 .git：(有, 查这件事本身出的错)。只用文件系统事实，不看 git 的提示文字。"""
    d = os.path.realpath(ws)
    while True:
        try:
            os.lstat(os.path.join(d, ".git")); return True, ""
        except FileNotFoundError: pass
        except OSError as e: return False, f"cannot check .git under {d}: {e.strerror or type(e).__name__}"
        up = os.path.dirname(d)
        if up == d: return False, ""
        d = up

def repo_root(ws):
    """git 工作区的根：(根, 错误)。rev-parse 退出码加 .git 存在性一起判：成功才是仓库；128 且上下都没有 .git 才按不是仓库；其余都按出错拒绝。"""
    try: r = subprocess.run(["git", "-C", ws, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    except OSError as e: return "", f"git rev-parse could not run ({e.strerror or type(e).__name__})"
    if r.returncode == 0 and r.stdout.strip(): return os.path.realpath(r.stdout.strip()), ""
    marker, merr = ag._git_marker(ws)
    if merr: return "", merr
    detail = (r.stderr or r.stdout or "").strip()
    if r.returncode == 128 and not marker: return "", ""
    return "", f"git rev-parse failed (exit {r.returncode}): {detail or 'no output'}"

def _instance_root_from_env():
    """FCB_CONFIG 推出实例根目录；没有这份环境就是不是服务的一轮，返回空串。"""
    cfg = os.environ.get("FCB_CONFIG") or ""
    if not cfg: return ""
    return os.path.realpath(os.path.dirname(os.path.realpath(os.path.expanduser(cfg))))

def _agy_scan_to_boundary(ws, boundary, allow_skills=False):
    """扫 ws 的上级到 boundary（含 boundary）里的 agy 配置目录。ws 自己的配置由开工前核对，不在这里算外来。
    allow_skills=True（任务工作树在 git 仓库里）时，只装着合法仓库技能的 .agents/.agent 不算外来配置；
    有 _agents/_agent、钩子、守则、插件、清单或不安全软链的照旧返回命中的路径。"""
    d = os.path.dirname(ws)
    while ag._under(d, boundary):
        for n in ag.AGY_DOTDIRS:
            p = os.path.join(d, n)
            if not os.path.lexists(p): continue
            if allow_skills and n in ag.AGY_SKILL_DIRS and ag._agy_dotdir_is_repo_skills(d, n): continue
            return p
        if d == boundary: break
        up = os.path.dirname(d)
        if up == d: break
        d = up
    return ""

def agy_foreign_above(ws, inst_root="", allow_skills=True):
    """ws 上级的别人的 agy 配置目录：(命中的路径, git 错误)。agy 会一并加载这些配置。
    在 git 仓库里查到仓库根：那里只有合法仓库技能的 .agents/.agent 不算外来（单仓子目录的工作区不误判）。
    不在仓库里只查到实例根（含实例根），不再往上碰主人自己的全局配置；这一支和 zero-tool 的 foreign_above 都不放行任何上级技能目录。
    实例根由服务给，外壳里没有时从初始环境 FCB_CONFIG 推；既不归仓库也不归实例的临时目录不在这里扫。"""
    ws = os.path.realpath(ws)
    top, err = ag.repo_root(ws)
    if err: return "", err
    if top: return ag._agy_scan_to_boundary(ws, top, allow_skills), ""
    inst = os.path.realpath(inst_root) if inst_root else ag._instance_root_from_env()
    if not inst or not ag._under(ws, inst): return "", ""
    return ag._agy_scan_to_boundary(ws, inst), ""

def foreign_above(ws):
    """ws 的每一级上级（一直查到根）里有没有 agy、Devin 会一并加载的配置目录，有就返回它的路径。
    给实例目录外的临时工作区用（零工具单轮）：上级不一定属于主人，别人放的 .agents、.devin 不能让它加载。ws 自己由适配器开工前查。"""
    d = os.path.realpath(ws)
    while True:
        for n in ag.FOREIGN_DIRS:
            if os.path.lexists(os.path.join(d, n)): return os.path.join(d, n)
        up = os.path.dirname(d)
        if up == d: return ""
        d = up

def _same_json_value(a, b):
    """两个 JSON 值是不是同一个：类型不同就算不同，对象不看键的顺序。"""
    if type(a) is not type(b): return False
    if isinstance(a, dict): return a.keys() == b.keys() and all(ag._same_json_value(a[k], b[k]) for k in a)
    if isinstance(a, list): return len(a) == len(b) and all(ag._same_json_value(x, y) for x, y in zip(a, b))
    return a == b

def _merge_aliases(args, keymap):
    """按 keymap 归一参数名。同一个含义出现两种写法时，值相同才收；值不同返回冲突键，不能让护栏看一个、执行另一个。"""
    out, conflict = {}, []
    for k, v in args.items():
        dst = keymap.get(k, k)
        if dst in out:
            if ag._same_json_value(out[dst], v): continue
            conflict.append(dst)
        else:
            out[dst] = v
    return out, sorted(set(conflict))

def _agy_keymap(tool):
    keys = dict(ag.AGY_KEYS.get(tool) or {})
    if tool in ag.AGY_FILE_TOOLS:
        for k in ag.AGY_PATH_KEYS: keys[k] = "file_path"
    return keys

def _agy_backmap(tool, args):
    """Claude 参数名换回 agy 参数名。路径按本次事件里实际用的写法换；别名碰撞已经在归一时拦掉。"""
    back = {v: k for k, v in (ag.AGY_KEYS.get(tool) or {}).items()}
    if tool in ag.AGY_FILE_TOOLS:
        back["file_path"] = "file_path" if "file_path" in args else next((k for k in ag.AGY_PATH_KEYS if k in args), "Path")
    return back

def _hook_target_text(tool, args):
    """日志里记下的被判对象：Bash 是命令，文件工具是路径，别的工具是要紧参数的一行 JSON。截断；控制字符由 JSON 转义。"""
    if tool == "Bash": v = args.get("command")
    elif tool in ag.AGY_FILE_TOOLS: v = args.get("file_path")
    else: v = args
    if not isinstance(v, str):
        try: v = ag._canonical(v)
        except (TypeError, ValueError, RecursionError): v = str(v)
    return v[:ag.HOOK_LOG_TARGET_MAX] + ("…" if len(v) > ag.HOOK_LOG_TARGET_MAX else "")

def _agy_fingerprint(tool, raw):
    """权限核对用的完整指纹：工具名加完整 rawInput，JSON 键排序、无空白；键顺序不同不算改参数，内容差一个字节都不同。"""
    obj = {"tool": str(tool or ""), "rawInput": raw}
    ag._finite_json(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)

def _write_agy_hook_log(path, step, model, tool, decision, target, fp, why="", source=""):
    """agy 钩子账：一行一个 JSON，模型名、命令里的换行和控制字符都转义，不能靠换行伪造一条记录；fp 是完整参数的指纹，target 只是给人看的截断摘要。拒绝的原因写在 why；source 标出不是钩子当场判的来源。"""
    row = {"tag": "AGY", "step": str(step or ""), "model": str(model or ""), "tool": str(tool or ""), "decision": decision, "target": target[:ag.HOOK_LOG_TARGET_MAX + 1], "fp": str(fp or "")}
    if why: row["why"] = str(why)
    if source: row["source"] = str(source)
    with open(path, "a", encoding="utf-8") as f: f.write(ag._canonical(row) + "\n")

AGY_TIERS = ("low", "medium", "high", "xhigh")

AGY_RULES_HEAD = "---\ntrigger: always_on\n---\n"   # 官方的工作区规则要这个头才加载（实测）

AGY_RULES_MAX = 24 * 1024   # 2026-12-05 实测：agy 按字节在 24KB 处截断规则文件，超了就拒绝开工，不让它带着被截的守则干活

def agy_tiered(m):
    """agy 的模型名是不是自带思考档（agy models：gemini-4-neon-high、claude-opus-5-5-low）。"""
    return (m or "").rpartition("-")[2] in ag.AGY_TIERS

def agy_model_ok(want, got):
    """agy 实际用的模型对不对得上要的：一样的算；要的不带档位（gemini-4-neon），实际是它加一个档位（gemini-4-neon-high，--effort 定的）也算（#127）。"""
    if got == want: return True
    return bool(want) and not ag.agy_tiered(want) and got.startswith(want + "-") and got[len(want) + 1:] in ag.AGY_TIERS

def _acp_cap(obj, name):
    """ACP initialize 结果里递归找会话能力：agy 把 resume/load 放在自己的扩展位置时也能认。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            lk = str(k).lower().replace("_", "")
            if lk in (name.lower(), name.lower() + "session") and v: return True
            if ag._acp_cap(v, name): return True
    elif isinstance(obj, list):
        return any(ag._acp_cap(x, name) for x in obj)
    if isinstance(obj, str): return obj.lower().replace("_", "") in (name.lower(), name.lower() + "session")
    return False

def _acp_options(result):
    """configOptions → ({id: 当前值}, {id: 可选值列表})。"""
    cur, vals = {}, {}
    for x in (result or {}).get("configOptions") or []:
        if not isinstance(x, dict) or not x.get("id"): continue
        cur[x["id"]] = x.get("currentValue")
        vals[x["id"]] = [(v.get("value") if isinstance(v, dict) else v) for v in x.get("options") or []]
    return cur, vals

def _agy_acp_ids(cur):
    """agy 的 Model / Thinking level 两个会话选项的 id；真版本改名字时按名字里的 model/thinking 认。"""
    ids = list(cur)
    model = "model" if "model" in cur else next((x for x in ids if "model" in x.lower()), "")
    thought = next((x for x in ids if x in ("thinking_level", "thought_level", "thinking", "effort")), "")
    thought = thought or next((x for x in ids if x != model and ("think" in x.lower() or "thought" in x.lower() or "effort" in x.lower())), "")
    return model, thought

def _agy_acp_mode_id(cur):
    """agy 的执行模式会话选项 id。model 里也含 mode 这四个字母，不能按子串认。"""
    if "mode" in cur: return "mode"
    return next((x for x in cur if x.lower() in ("permission_mode", "session_mode", "execution_mode")), "")

def _agy_acp_tool(u):
    """ACP tool_call 里的 agy 工具名、调用号和原始参数。标准 kind 只做保守映射；认不出名字也原样给上层，权限复核判不出就拒。"""
    meta = u.get("_meta") or {}
    name = u.get("toolName") or u.get("name") or meta.get("antigravity/toolName") or meta.get("toolName") or ""
    kind = u.get("kind") or ""
    if not name: name = {"execute": "run_command", "read": "read_file"}.get(kind, kind)
    raw = u.get("rawInput") if isinstance(u.get("rawInput"), dict) else u.get("args")
    return str(u.get("toolCallId") or u.get("id") or ""), str(name or "?"), dict(raw) if isinstance(raw, dict) else {}

def _agy_workspace_read_path(name, raw, ws, sid=""):
    """没问权限、没过钩子就已经跑完的调用里，唯一能放过的形状：Read 类工具读本轮工作区内的文件，或者读当前会话自己落盘的工具输出（_agy_own_spill，sid 是服务自己记着的会话号）。
    路径按本轮工作区归一并取 realpath：软链指出工作区、.. 出去、参数别名打架、认不出路径都判不出来，返回空串。"""
    if ag.AGY_TOOLS.get(name or "") != "Read" or not isinstance(raw, dict): return ""
    cl, conflict = ag._merge_aliases(raw, ag._agy_keymap("Read"))
    if conflict or not isinstance(cl.get("file_path"), str) or not cl.get("file_path"): return ""
    ws = os.path.realpath(ws)
    fp = os.path.realpath(os.path.join(ws, os.path.expanduser(cl["file_path"])))
    return fp if ag._under(fp, ws) or ag._agy_own_spill(fp, sid, os.path.realpath(os.path.join(os.path.expanduser("~"), ".gemini"))) else ""
