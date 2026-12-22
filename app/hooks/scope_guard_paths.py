#!/usr/bin/env python3
"""路径规范化、软链与边界判定（路径读取/写入边界、实例私密形状、glob 展开）。

Input:  app/hooks/scope_guard.py 及部件源码、事件 tool_input/cwd/inst
Output: 路径集合/命中结果、边界判定布尔值
Pos:    app/hooks/scope_guard.py 拆出的同级部件；经 sg 现取门面全局名字
"""

import fnmatch, functools, importlib.util, json, os, re, shlex, sys, time, unicodedata

__all__ = (
    '_real', 'realpath', 'under', 'instance_root',
    'event_paths', '_cred_home', '_home_forms', '_cred_prefixes',
    '_realpath_cached', '_isdir_cached', '_lexists_cached', '_realpath_shell',
    '_resolve_shell_path', '_apply_virtual_links', '_shell_path_text', '_instance_private',
    '_instance_private_literal', '_instance_release_script', 'private_shape', '_in_gemini_dir',
    'search_covers_home', '_CHAT_WS_PROTECTED', '_chat_ws_protected', '_instance_core_protected',
    '_literal_home', '_in_claude_projects', '_SYSTEM_DIRS_FALLBACK', '_system_dirs',
    'RUNTIME_PUBLIC', 'read_boundary_ok', 'write_boundary_ok', '_shell_read_ignored',
    '_instance_write_allowed', '_GLOB_SCAN_ENTRIES', '_GLOB_SCAN_SECONDS', '_BRACE_LIMIT',
    '_brace_once', '_path_patternish', '_brace_expand', '_shell_glob_segment',
    '_glob_segments', '_glob_pattern_covers', '_glob_literal_under', '_glob_direct_hits',
    '_GlobBudget', '_finite_glob', '_glob_word_scan', '_glob_word_values',
)

def _real(p):
    """解软链的唯一入口。/proc/<别人的进程>/cwd 这类软链没权限解（PermissionError）：钩子解不开，命令本身也读不过去，
    按字面路径判，不让整条判定崩掉、把命令按“护栏没跑成”拦下。"""
    try: return os.path.realpath(p)
    except OSError: return os.path.normpath(os.path.abspath(p))

def instance_root(cfg):
    cp = os.environ.get("FCB_CONFIG")
    if cp: return sg._real(os.path.dirname(os.path.abspath(cp)))
    return sg._real(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def realpath(p, cwd):
    return sg._real(os.path.join(cwd, os.path.expanduser(str(p or ""))))

def under(p, root):
    root = sg._real(os.path.expanduser(str(root or "")))
    return bool(root) and (p == root or p.startswith(root.rstrip(os.sep) + os.sep))

def event_paths(ti, cwd):
    """结构化文件/搜索事件涉及的路径。写类只取目标路径；搜索类凡是像路径的参数都核。
    Glob/find_file_by_name 的 pattern/query 本身也能带目录：取通配符之前那一段按路径核；Grep 的搜索词不是路径。"""
    out = []

    def add(v):
        x = re.split(r"[*?\[{]", str(v), 1)[0]
        if x.startswith(("/", "~")) or ".." in x.split("/"): out.append(sg.realpath(x, cwd))

    for k in ("file_path", "path", "notebook_path"):
        if isinstance(ti.get(k), str) and ti.get(k): out.append(sg.realpath(ti[k], cwd))
    if sg.tool in ("Grep", "Glob", "LS"):
        content_keys = {"pattern", "regex", "query"} if sg.tool == "Grep" else set()
        for k, v in ti.items():
            if k in content_keys or k in ("file_path", "path", "notebook_path") or not isinstance(v, str): continue
            add(v)
    if not out and sg.tool in ("Read", "Grep", "Glob", "LS", "NotebookRead"): out.append(sg._real(cwd))
    return out

def _cred_home():
    return sg._real(os.path.expanduser("~"))

def _home_forms(home, name):
    """同 wfpath.home_forms（钩子沙箱里可能读不到那份）：本来的路径，自己是软链时再加真实落点；落点是家目录或它的上级时不加。"""
    d = os.path.join(home, name); real = sg._real(d)
    if real == d or sg.under(home, real): return (d.casefold(),)
    return (d.casefold(), real.casefold())

@functools.lru_cache(maxsize=16)
def _cred_prefixes(home):
    """一次钩子进程里的凭据前缀：home_forms 只在进进程时解一次，长命令的每个路径词不再反复 realpath 同一份清单。"""
    readable = tuple(os.path.join(b, x) for x in sg._claude_readable_names() for b in sg._home_forms(home, ".claude"))
    protected = tuple(d for x in sg._cred_home_names() for d in sg._home_forms(home, x))
    hq = os.path.normpath(home).casefold().rstrip(os.sep) + os.sep
    external = tuple(d for d in protected if not (d == hq.rstrip(os.sep) or d.startswith(hq)))
    return readable, protected, external

def _in_gemini_dir(p, home):
    """路径是不是落在 ~/.gemini（只读说明/技能和凭据目录）：读按白名单放行，写也拦。"""
    q = os.path.normpath(sg._real(str(p or ""))).casefold()
    return any(q == d or q.startswith(d.rstrip(os.sep) + os.sep) for d in sg._home_forms(home, ".gemini"))

def _instance_private(p, inst, read=False):
    """实例里不给读的路径形状：配置、状态、日志、项目密钥、钩子，以及 releases/、current 下的代码脚本。
    read=True 时 releases/<版本>/docs-agent、releases/<版本>/workflows 是给智能体读的产品说明和内置工作流（实例根下的同名软链指向这里），不算私密。
    实例根目录本身和 chat-ws/、守则.md、roles/、prompts/ 这类文档/运行工作区不在这里算私密；写边界照旧由 instance_policy 的 WRITE_CAPS 按 under(p, inst) 拦。"""
    if not inst: return False
    root = sg._real(inst)
    q = sg._real(str(p or ""))
    if not q or not sg.under(q, root): return False
    base = os.path.basename(q)
    if base == ".env" or base.startswith(".env."): return True
    for name in ("config.json", "state", "logs", "project-secrets", "hooks"):
        if sg.under(q, os.path.join(root, name)): return True
    rel_root = sg._real(os.path.join(root, "releases"))
    cur_root = sg._real(os.path.join(root, "current"))
    for base, offset in ((rel_root, 1), (cur_root, 0)):
        if not sg.under(q, base): continue
        if not read: return True
        rel = os.path.relpath(q, base)
        segs = [] if rel == "." else rel.split(os.sep)
        if len(segs) > offset and segs[offset] in ("docs-agent", "workflows"): return False
        return True
    return False

def _instance_private_literal(p, inst):
    """按词面路径判（不解软链）是不是落在实例的私密名字下。实例目录下的 .env、config.json、state、logs、project-secrets、hooks
    是指向实例外的软链时，_instance_private 按解开的落点判就不在实例里了；读它等于读实例外，照实例边界拦。releases/current 不在这里：
    实例根下的同名软链本来就指向实例里，脚本豁免照旧按真实路径判。"""
    if not inst: return False
    q = os.path.normpath(os.path.abspath(str(p or "")))
    inside = lambda x: x == q or q.startswith(x.rstrip(os.sep) + os.sep)   # 只比词面前缀：名字本身是指向实例外的软链时 under 会把它解开
    for root in {os.path.abspath(inst), sg._real(inst)}:
        if inside(root): break
    else: return False
    base = os.path.basename(q)
    if base == ".env" or base.startswith(".env."): return True
    return any(inside(os.path.join(root, n)) for n in ("config.json", "state", "logs", "project-secrets", "hooks"))

def _instance_release_script(p, inst):
    """真实路径是不是在实例的 releases/ 或 current/ 下（解释器第一个脚本位置只豁免这里的脚本，不豁免配置、状态、凭据这些实例敏感路径）。"""
    if not inst: return False
    q = sg._real(str(p or ""))
    root = sg._real(inst)
    return any(sg.under(q, base) for base in (os.path.join(root, "releases"), os.path.join(root, "current")))

def private_shape(p, cfg, inst, read=False):
    """实例通用护栏的私密路径形状：环境/凭据/实例里真正不给读的配置、状态、日志、密钥、钩子和 releases/current 代码（见 _instance_private）。
    所有 harness 的结构化读写同判；read=True 时 ~/.claude 下的技能这类说明和实例 releases 里的 docs-agent/workflows 不算。"""
    base = os.path.basename(p)
    home = sg._real(os.path.expanduser("~"))
    if base == ".env" or base.startswith(".env."): return True
    fixed = [os.path.join(home, ".config", "we" + "com"), os.path.join(home, ".config", "yonty-bot")]
    fixed += [os.path.expanduser(x) for x in cfg.get("credential_paths") or [] if isinstance(x, str)]
    if any(sg.under(p, x) for x in fixed): return True
    if sg.in_cred_dir(p, home, read): return True
    if sg._instance_private(p, inst, read): return True
    return False

def search_covers_home(paths):
    """搜索/找文件的根盖住了家目录：根本身是家目录或它的上级（/、/home）。家目录下有凭据目录，从上面搜会把里面的内容搜出来。"""
    home = sg._cred_home()
    return any(sg.under(home, p) for p in paths)


def _shell_path_text(w, home):
    s = str(w or "")
    if "\0" in s: return ""
    s = s.replace("${HOME}", home).replace("$HOME", home)
    pre = re.split(r"[$`]", s, maxsplit=1)[0]
    if pre != s: s = pre if pre.endswith("/") else ""
    if "=" in s and not s.startswith(("~", "/")): s = s.split("=", 1)[1]
    return s
def _apply_virtual_links(p, links):
    out = str(p or "")
    for _ in range(8):
        best = ""
        for link, targets in (links or {}).items():
            if not targets: continue
            base = link.rstrip(os.sep) or os.sep
            if (out == base or out.startswith(base.rstrip(os.sep) + os.sep)) and len(base) > len(best): best = base
        if not best: return out
        target = (links.get(best) or [""])[0]
        if not os.path.isabs(target): target = os.path.join(os.path.dirname(best), target)
        out = target + out[len(best):]
    return out
@functools.lru_cache(maxsize=32768)
def _realpath_cached(p): return sg._real(p)
@functools.lru_cache(maxsize=8192)
def _isdir_cached(p): return os.path.isdir(p)
@functools.lru_cache(maxsize=32768)
def _lexists_cached(p): return os.path.lexists(p)
def _realpath_shell(p):
    parent, leaf = os.path.split(p)
    if leaf and leaf not in (".", ".."):
        q = os.path.join(sg._realpath_cached(parent), leaf)
        if not sg._lexists_cached(q): return q
    return sg._realpath_cached(p)
def _resolve_shell_path(s, cwd, home, need_sep=True, links=None):
    if not s: return ""
    if need_sep and not (s.startswith(("~", "/", "./", "../")) or "/" in s): return ""
    if s == "~": s = home
    elif s.startswith("~"):
        if not s.startswith("~/"): return ""   # ~别的用户/…：落点算不出
        s = os.path.join(home, s[2:].lstrip("/"))   # 留着开头的 / 会被 join 当成绝对路径，家目录就丢了
    p = os.path.join(cwd, s)
    if links: p = sg._apply_virtual_links(p, links)
    return sg._realpath_shell(p)
_GLOB_SCAN_ENTRIES = 2000   # 一次通配展开最多看多少个目录项
_GLOB_SCAN_SECONDS = 0.5   # 一次通配展开最多花多少秒；到顶就按已经看到的判
_BRACE_LIMIT = 64
def _brace_once(s):
    start, depth, comma = -1, 0, False
    for i, c in enumerate(s):
        if c == "{":
            if depth == 0 and start < 0: start = i
            depth += 1
        elif c == "}" and depth:
            depth -= 1
            if depth == 0 and start >= 0:
                if not comma: return None
                body, parts, cur, nd = s[start + 1:i], [], [], 0
                for ch in body:
                    if ch == "{": nd += 1
                    elif ch == "}" and nd: nd -= 1
                    if ch == "," and nd == 0: parts.append("".join(cur)); cur = []
                    else: cur.append(ch)
                parts.append("".join(cur))
                return s[:start], parts, s[i + 1:]
        elif c == "," and depth == 1: comma = True
    return None
def _path_patternish(s):
    x = str(s or "")
    return bool(re.search(r"[*?\[]", x) or ("{" in x and sg._brace_once(x)))
def _brace_expand(s, limit=_BRACE_LIMIT):
    out = [str(s or "")]
    for _round in range(8):
        new, grew = [], False
        for x in out:
            one = sg._brace_once(x)
            if one is None:
                if x not in new: new.append(x)
                continue
            pre, choices, post = one
            for c in choices:
                y = pre + c + post
                if y not in new and len(new) < limit: new.append(y)
            grew = True
            if len(new) >= limit: break
        out = new[:limit]
        if not grew or len(out) >= limit: break
    return out
def _shell_glob_segment(pat, name):
    pat, name = str(pat or ""), str(name or "")
    if name.startswith(".") and not pat.startswith("."): return False
    return fnmatch.fnmatchcase(name.casefold(), pat.casefold())
def _glob_segments(p): return [x for x in os.path.normpath(str(p or "")).split(os.sep) if x]
def _glob_pattern_covers(pat, prefix):
    ps, ts = sg._glob_segments(pat), sg._glob_segments(prefix)
    if not ts or len(ps) < len(ts): return False
    return all(sg._shell_glob_segment(ps[i], ts[i]) for i in range(len(ts)))
def _glob_literal_under(pat, prefix):
    ps, ts = sg._glob_segments(pat), sg._glob_segments(prefix)
    return len(ps) >= len(ts) and all(not re.search(r"[*?\[]", ps[i]) and ps[i].casefold() == ts[i].casefold() for i in range(len(ts)))
def _glob_direct_hits(pat, home, target=""):
    readable, protected, _external = sg._cred_prefixes(home)
    hits = {"credentials": False, "instance_config": False}
    for prefix in protected:
        if not sg._glob_pattern_covers(pat, prefix): continue
        if any(sg._glob_literal_under(pat, r) for r in readable): continue   # ~/.claude/skills 这类说明目录本身可读；软链落点靠下面有限展开
        if sg._owner_transcript_enabled() and sg._owner_transcript_readable(pat, home): continue   # 主人私聊主控的通配会话记录；每个展开结果下面仍逐个判
        hits["credentials"] = True
        break
    if target and sg._glob_pattern_covers(pat, target): hits["instance_config"] = True
    return hits
class _GlobBudget:
    def __init__(self, entries=_GLOB_SCAN_ENTRIES, seconds=_GLOB_SCAN_SECONDS):
        self.left, self.deadline, self.stopped = entries, time.monotonic() + seconds, False
    def names(self, base):
        if self.stopped: return []
        out = []
        try:
            with os.scandir(base) as it:
                for ent in it:
                    if self.left <= 0 or time.monotonic() >= self.deadline:
                        self.stopped = True; break
                    self.left -= 1
                    out.append(ent.name)
        except OSError:
            return out   # 目录没权限/边扫边没：按已经看到的判，和 glob 一样不把一个目录的错误炸整条
        return out
def _finite_glob(pat, budget):
    if not pat or not os.path.isabs(pat): return []
    cur = [os.sep]
    for seg in [x for x in os.path.normpath(pat).split(os.sep) if x]:
        if re.search(r"[*?\[]", seg):
            nxt = []
            for base in cur:
                for name in budget.names(base):
                    if sg._shell_glob_segment(seg, name): nxt.append(os.path.join(base, name))
                if budget.stopped: break
            cur = nxt
        else:
            cur = [os.path.join(base, seg) for base in cur]
        if not cur: break
    return cur
def _glob_word_scan(val, cwds, home, limit=sg._CRED_LIMIT, target=""):
    val = str(val or "")
    hits = {"credentials": False, "instance_config": False}
    if not sg._path_patternish(val): return [val], hits
    pats = []
    for base in cwds:
        for alt in sg._brace_expand(val):
            pat = sg._tilde_join(alt, base, home)
            if pat and pat not in pats: pats.append(pat)
    for pat in pats:
        direct = sg._glob_direct_hits(pat, home, target)
        hits["credentials"] = hits["credentials"] or direct["credentials"]
        hits["instance_config"] = hits["instance_config"] or direct["instance_config"]
    budget, normal, interesting = sg._GlobBudget(), [], []
    for pat in pats:
        for x in sg._finite_glob(pat, budget):
            if x not in normal and len(normal) < limit: normal.append(x)
            p = sg._realpath_shell(x)
            hit_cred = sg.in_cred_dir(p, home, read=True)
            hit_conf = bool(target and p == target)
            if hit_cred or hit_conf:
                hits["credentials"] = hits["credentials"] or hit_cred
                hits["instance_config"] = hits["instance_config"] or hit_conf
                if x not in interesting: interesting.append(x)
        if budget.stopped: break
    out = [val]
    for x in interesting + normal:
        if x not in out and len(out) < limit: out.append(x)
    return out, hits
def _glob_word_values(val, cwds, home, limit=sg._CRED_LIMIT): return sg._glob_word_scan(val, cwds, home, limit)[0]
_CHAT_WS_PROTECTED = frozenset((".agents", ".gemini", ".devin", ".pi", ".zcode", ".claude",
                                "hooks", "state", "logs", "project-secrets", "releases", "current",
                                "config.json", "claude-settings.json"))

def _chat_ws_protected(ri, p):
    """<inst>/chat-ws/ 是 agy 会话的工作区：普通工作文件放行，智能体配置/钩子隐藏目录和实例受保护名字仍拦。"""
    root = os.path.join(ri, "chat-ws")
    if p == root: return True
    if not p.startswith(root + os.sep): return False
    for part in p[len(root) + 1:].split(os.sep):
        if part in sg._CHAT_WS_PROTECTED or part == ".env" or part.startswith(".env."): return True
    return False

def _instance_core_protected(ri, p):
    for name in ("hooks", "state", "logs", "project-secrets", "releases", "current"):
        d = os.path.join(ri, name)
        if p == d or p.startswith(d + os.sep): return True
    for name in ("config.json", "claude-settings.json"):
        if p == os.path.join(ri, name): return True
    b = os.path.basename(p)
    if b == ".env" or b.startswith(".env."): return True
    return sg._chat_ws_protected(ri, p)
def _literal_home(s, home):
    """路径文字里的 ~ 换成家目录，其余照词面（不解软链）。"""
    if s == "~": return home
    return os.path.join(home, s[2:].lstrip("/")) if s.startswith("~/") else s
def _in_claude_projects(p, home):
    root = sg._real(os.path.join(home, ".claude", "projects"))
    q = sg._real(str(p or ""))
    return bool(root) and (q == root or q.startswith(root.rstrip(os.sep) + os.sep))

# ReadSpec 的 runtime_public（P1b MR6）：启动智能体和操作系统要用的公共运行文件，显式逐项列，不写整棵 /。
# 结构化读检查放行它们，和沙箱同判：沙箱里这些本来就读得到，shell 能读、结构化工具却读不到就不是同一条边界。
# 两个 shell 解释器是服务自己点名要起的那两个（改写箱的 -- /bin/bash 或 /bin/sh、假 shell 和最小命令都经它们跑），按真实路径比：
# /bin 是 /usr/bin 的软链时，/bin/sh、/usr/bin/sh、dash 落到同一个真实路径。
RUNTIME_PUBLIC = tuple(getattr(sg._wfpath(), "RUNTIME_PUBLIC", ()))

_SYSTEM_DIRS_FALLBACK = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/run", "/sbin", "/sys", "/usr", "/var", "/System")

def _system_dirs():
    """沙箱里本来就有的系统目录（唯一清单 wfpath.SYSTEM_DIRS；钩子沙箱里 wfpath 读不到时用内嵌兜底）。"""
    w = sg._wfpath()
    return tuple(getattr(w, "SYSTEM_DIRS", None) or sg._SYSTEM_DIRS_FALLBACK)

def _shell_read_ignored(sc, cwd, cfg, inst):
    """带范围成员的 shell 读边界最终会忽略的路径（不拒）：系统目录、凭据、私密路径、已批准读范围、箱内自有 /tmp，
    以及箱外宿主上不存在的路径。采集 read_paths 和 shell_read_boundary_deny 拒的时候共用这一份：这些路径不能占 256 个
    名额把真正越界的路径挤掉（否则 256 个 /tmp 或不存在的路径就能让后面的项目外路径静默放行）。"""
    home = sg._cred_home()
    sysdirs = sg._system_dirs()
    in_box = os.environ.get("YB_IN_BOX") == "1"
    tmp = sg._real("/tmp")
    w = sg._wfpath()
    priv_rules = w.private_rules(cfg) if w is not None else None
    def ignored(p):
        if not p or p == os.sep: return True
        if any(sg.under(p, d) for d in sysdirs): return True
        if sg.in_cred_dir(p, home, read=True): return True
        if sg.private_shape(p, cfg, inst, read=True): return True
        if inst and sg.under(p, inst) and not sg._instance_private(p, inst, read=True): return True   # 实例里的合法可读文档/运行工作区
        if priv_rules is not None and (w.is_private(p, priv_rules) or w.named_private(p, priv_rules)): return True
        if sg.read_boundary_ok(p, sc, cwd, cfg): return True
        if in_box:
            if sg.under(p, tmp): return True
        elif not os.path.exists(p): return True
        return False
    return ignored

def read_boundary_ok(p, sc, cwd, cfg):
    """读边界：工作目录、项目仓库、已批准的项目外读、实例级额外工作根（add_dirs）、登记的公共运行文件、实例里的合法可读文档/工作区，
    以及这次会话自己的 Claude 后台子任务输出/工具结果。私密、凭据、实例状态在前面已经拒了。"""
    if sg._own_claude_output(p, sg._cred_home()): return True
    inst = sg.instance_root(cfg) if cfg else ""
    if inst and sg.under(p, inst) and not sg._instance_private(p, inst, read=True): return True
    roots = [cwd, sc.get("repo") or ""] + list(sc.get("read") or []) + list(cfg.get("add_dirs") or []) + [sg._real(x) for x in sg.RUNTIME_PUBLIC]
    return any(sg.under(p, x) for x in roots if isinstance(x, str) and x)

def write_boundary_ok(p, sc, cwd):
    """写边界：工作目录和项目仓库以内。已批的范围-读只给读；实例目录、工作流文件在 instance_policy 里已经拒了。"""
    roots = [cwd, sc.get("repo") or ""]
    return any(sg.under(p, x) for x in roots if isinstance(x, str) and x)

def _instance_write_allowed(p, inst, cfg, private_owner=False):
    """结构化写实例目录里放行的：_tmp/（所有身份）、chat-ws/ 普通工作文件、主人私聊的守则文件、项目工作区（workdir 在实例内时）。"""
    if not inst: return False
    ri, q = sg._real(inst), sg._real(str(p or ""))
    scratch_dir = os.path.join(ri, "_tmp")
    if q == scratch_dir or q.startswith(scratch_dir + os.sep): return True
    chat_dir = os.path.join(ri, "chat-ws")
    if q.startswith(chat_dir + os.sep) and not sg._chat_ws_protected(ri, q): return True
    if private_owner:
        rules = cfg.get("rules_file", "rules.md") if isinstance(cfg, dict) else "rules.md"
        if not isinstance(rules, str) or not rules.strip(): rules = "rules.md"
        rp = os.path.expanduser(rules)
        if not os.path.isabs(rp): rp = os.path.join(ri, rp)
        if q == sg._real(rp): return True
    wd = cfg.get("workdir") if isinstance(cfg, dict) else None
    if isinstance(wd, str) and wd.strip():
        wp = os.path.expanduser(wd)
        if not os.path.isabs(wp): wp = os.path.join(ri, wp)
        wp = sg._real(wp)
        if (wp != ri and wp.startswith(ri.rstrip(os.sep) + os.sep) and (q == wp or q.startswith(wp + os.sep))
                and not sg._instance_core_protected(ri, q)): return True
    return False
