"""受控箱外合并请求合并的核心（6.14.0）：成员在任务里申请、主控在主人私聊里直接办、主人批准后服务代为合并。

Input:  tk（tasks 模块，函数第一个参数传 _me()）、成员 m、任务 t、操作请求 req（字段同 ops 表的 args）、审批请求 x、执行器 run
Output: 资格判定 member_has_open_line / member_can_merge / task_chain_ok；纯只读的规则判定 rule_auto_ok；--pr/--repo 解析 parse_pr_arg；三个业务入口
        request_from_task（成员申请）、merge_from_ctrl（主控直办）、execute_approved（主人批了以后执行，perms.decide 的执行器转到这里）
Pos:    app/ 下独立合并模块。平台细节只经 tk.platforms 的多态接口（caps、enabled、parse_mr_url、parse_remote、mr_info、merge_mr），不写平台名；审批只经 tk._mod("perms") 的
        ask_mergepr / finish_auto_exec。自己不起子进程（平台层要的执行器由调用方给，或退回 tasks 导出的 _fetch_gh_run、登记过的 updates.run）、不加锁、不写收件箱、不写实例状态（只写决策日志）；
        绝不对任务沙箱的 worktree 跑 git：仓库地址只从项目受控主仓问 origin（经 tk.git）。任何一步出错都按“不能合并”处理：判定 False，入口 {"err": …}。
"""

import os, re, sys, time, types, urllib.parse, logging

METHODS = ("merge", "squash", "rebase")
KIND = "不可逆"   # 权限请求的危险类别（perms.KINDS 之一）：合并写进目标分支，撤不回
TYPE = "mergepr"   # 权限请求执行器的类型名
NUMBER = re.compile(r"^\d{1,10}$")   # 纯编号：只认 1 到 10 位数字，#20、负数、空格、字母都不要
TRUTHY, FALSY = ("1", "true", "yes", "y", "on"), ("0", "false", "no", "n", "off", "")
WHY_KEY = {"not_open": "merge.err.not_open", "head_changed": "merge.err.head_changed", "target_changed": "merge.err.target_changed",   # 平台原因码 → 文案键
           "draft_locked": "merge.err.draft_locked", "conflict": "merge.err.conflict", "gate_blocked": "merge.err.gate_blocked", "auth": "merge.err.auth",
           "no_token": "merge.err.auth", "no_tool": "merge.err.no_tool", "timeout": "merge.err.network", "offline": "merge.err.network", "bad_reply": "merge.err.unknown"}   # bad_reply 是回话不对，不是网络
NEED = {"merge.err.not_open": ("url", "state"), "merge.err.head_changed": ("url",), "merge.err.target_changed": ("url",), "merge.err.uncertain": ("url",),   # 其余带 url 和 detail
        "merge.err.auth": ("detail",), "merge.err.network": ("detail",), "merge.err.unknown": ("detail",)}
KNOWN_WHY = set(WHY_KEY) | {"not_found", "unsupported", "unknown"}   # 平台层约定的原因码；proxy_* 也是 network；别的一律当 unknown（超时类的异常当 timeout）
SUPERSEDED = ("head_changed", "target_changed")   # 内容变了：旧单作废，成员核对后重新申请
RETRYABLE = ("draft_locked", "conflict", "gate_blocked", "auth", "no_token", "no_tool", "offline", "timeout")   # 主人稍后重试可能就通了：退回 pending；其余终态 failed

__all__ = ("METHODS", "member_has_open_line", "member_can_merge", "task_chain_ok", "rule_auto_ok", "parse_pr_arg", "request_from_task", "merge_from_ctrl", "execute_approved")


class MrFailed(ValueError):
    """平台查不到、合不了。why 是平台原因码（MrMergeError.why），detail 平台原话，state 平台状态，msg 给人看的回执。"""
    def __init__(self, why, detail="", code="", state="", msg=""):
        super().__init__(msg or detail or why)
        self.why, self.detail, self.code, self.state, self.msg = why or "unknown", str(detail or "")[-300:], str(code or ""), str(state or ""), msg


def _bad(tk, key="merge.err.bad_pr", **kw): return MrFailed("unsupported", msg=tk.tr(key, **kw))

def _warn(where, e): logging.getLogger("bridge").warning("merge_pr %s failed: %s: %s", where, type(e).__name__, e)

def _msg(tk, why, url="", detail="", state=""):
    key = WHY_KEY.get(why) or ("merge.err.network" if why.startswith("proxy_") else "merge.err.unknown")
    detail = str(detail or "")[-300:]
    if not detail and why == "timeout": detail = tk.tr("merge.err.timeout_detail")   # 平台没给原话：括号里用本地话说明，不把英文原因码填进去
    kw = {"url": url, "detail": detail or why, "state": state or why}
    return tk.tr(key, **{k: kw[k] for k in NEED.get(key, ("url", "detail"))})


def _call(tk, url, fn, *a, **kw):
    """调平台接口；抛出来的异常归一成 MrFailed（按 why 分原因码，回执按文案键说，不带异常原文）。"""
    try:
        return fn(*a, **kw)
    except MrFailed:
        raise
    except Exception as e:
        why = str(w) if (w := getattr(e, "why", "")) else ""
        if why not in KNOWN_WHY and not why.startswith("proxy_"):
            why = "timeout" if isinstance(e, TimeoutError) or type(e).__name__ == "TimeoutExpired" else "unknown"
        detail, state = str(getattr(e, "detail", "") or ""), str(getattr(e, "state", "") or "")
        raise MrFailed(why, detail or (type(e).__name__ if why == "unknown" else ""), getattr(e, "code", ""), state, _msg(tk, why, url, detail, state)) from e


def _yesno(tk, flag):
    try: return tk.i18n.label("yesno", "yes" if flag else "no", tk.LANG)
    except Exception as e: _warn("_yesno", e); return "yes" if flag else "no"


def _method(tk, raw):
    """--method：不写或空白按 merge（绝不把空串交给平台层）；写了只认 METHODS 里的（大小写、首尾空白不计），别的报错不猜。"""
    text = str(raw or "").strip().lower()
    if text and text not in METHODS: raise ValueError(tk.tr("merge.err.unknown", detail=f"--method {raw}"))
    return text or "merge"


def _flag(tk, raw, name):
    """--delete-branch 这类开关：布尔照用，字符串只认真假两套写法，别的报错（删分支撤不回，不猜）。"""
    if isinstance(raw, bool): return raw
    text = str(raw or "").strip().lower()
    if text in TRUTHY: return True
    if text in FALSY: return False
    raise ValueError(tk.tr("merge.err.unknown", detail=f"--{name} {raw}"))


def _platforms(tk):
    """登记表里的平台对象（tk.platforms.PLATFORMS 的值是类就经登记表取实例）。"""
    ps = getattr(tk, "platforms", None)
    for name, cls in (getattr(ps, "PLATFORMS", None) or {}).items():
        if not isinstance(cls, type): yield cls; continue
        try: yield ps.get(name)
        except Exception as e: _warn("_platforms", e); yield cls()


def _platform_named(tk, name): return next((p for p in _platforms(tk) if p.name == name), None)


def _can_merge(tk, p):
    """平台启用、能力表声明能合并，缺一个都按没启用报。"""
    ok = False
    try: ok = bool(p.enabled(tk.CFG)) and bool(getattr(getattr(p, "caps", None), "merge_request_merge", False))
    except Exception as e: _warn("_can_merge", e)
    if not ok: raise _bad(tk, "merge.err.platform_disabled", platform=p.name or "?")


def _mrlink(tk, ref, number, url=""):
    """用平台层的 MRLink 模型拼一个链接对象；拿不到模型（平台层没装全）就当认不出。"""
    cls = getattr(getattr(tk, "platforms", None), "MRLink", None) or getattr(sys.modules.get(type(ref).__module__), "MRLink", None)
    if cls is None: raise _bad(tk)
    return cls(repo=ref, number=str(number), url=url)


# ---------- 资格与发起链 ----------

def member_has_open_line(tk, m) -> bool:
    """成员有没有开着的线：项目里开着、member 是它的线档案；4.x 老成员没记到档案里的看成员自己的 line 字段：有档案按档案的 open 算，没档案才算开着。查不出来 False。"""
    try:
        if not isinstance(m, dict) or not m.get("name"): return False
        M = tk.members
        if any((s.get("line") or {}).get("member") == m["name"] for s in M.lines(tk, project=m.get("project"), open_only=True) or []): return True
        if not m.get("line"): return False
        s = M.line_get(tk, m.get("repo") or "", m["line"])
        return True if s is None else bool((s.get("line") or {}).get("open"))
    except Exception as e: _warn("member_has_open_line", e)
    return False


def member_can_merge(tk, m) -> bool:
    """在岗的正式成员（不是临时的、不是老定时留下的），而且是项目主负责人或有开着的线。"""
    try:
        if not m or m.get("status") != "active" or m.get("temp") or m.get("legacy_schedule"): return False
        return bool(tk.members.is_lead(tk, m) or member_has_open_line(tk, m))
    except Exception as e: _warn("member_can_merge", e)
    return False


def task_chain_ok(tk, t) -> bool:
    """任务链允许申请合并：不是定时任务、不是系统轮，而且服务认定的发起人是主人本人。"""
    try:
        if not t or t.get("schedule") or tk.is_system_task(t): return False
        ini = tk.clean_initiator(tk.task_initiator(t)) or {}
        return ini.get("type") == "human" and ini.get("owner") is True
    except Exception as e: _warn("task_chain_ok", e)
    return False


def repo_id_of(ref) -> str: return f"{ref.host.lower()}/{ref.path.lower()}"
def perm_key_of(ref) -> str: return f"merge:{ref.platform}:{repo_id_of(ref)}"
def _key_of(platform, host, path): return f"merge:{platform}:{str(host or '').lower()}/{str(path or '').lower()}"
def exec_ref_of(ref, number) -> str: return f"{ref.platform}:{repo_id_of(ref)}#{number}"


def _unread(tk, t):
    """任务里没取的真人指令；查不出来按“有”算（先取完再说）。"""
    try: return [x for x in tk.inbox_unfetched(t["id"], kind=tk.INSTRUCTION_KIND) if x] if t.get("id") is not None else []
    except Exception as e: _warn("_unread", e); return [{"n": "?"}]


def _origin_of(tk, main):
    """主仓 origin 的地址 → RepoRef；问不到、认不出平台返回 None。只对主仓问（tk.git，只读），不碰任务 worktree。"""
    res = tk.git(main, "remote", "get-url", "origin")
    return tk.platforms.ref((getattr(res, "stdout", "") or "").strip()) if getattr(res, "returncode", 1) == 0 else None


def _project_repos_map(tk, proj, m=None):
    """项目受控主仓 → {(平台, host 小写, path 小写): (主仓目录, RepoRef)}。仓库清单来自项目登记（M.repos_of_project），读不到、认不出平台的不进表。"""
    M, out = tk.members, {}
    container = M.container_of_repo(tk, proj or (m or {}).get("project") or "") or M.container_of_name(tk, proj or "")
    for r in (M.repos_of_project(tk, container) or []) if container else []:
        try:
            main = os.path.realpath(os.path.expanduser(str(r))); ref = _origin_of(tk, main) if os.path.isdir(main) else None
            if ref: out[(ref.platform, ref.host.lower(), ref.path.lower())] = (main, ref)
        except Exception as e: _warn("_project_repos_map", e)   # 读不到、认不出平台的不进表
    return out


def _pick_main(tk, repo, repos):
    """--repo 的写法落到受控主仓表里的一条：主仓目录、host/path、path 或 path 的尾巴都对得上；表里没有返回 None。"""
    if not (text := str(repo or "").strip()): return None
    low, real = text.lower().rstrip("/"), os.path.realpath(os.path.expanduser(text))
    return next((key for key, (main, ref) in repos.items() if real == os.path.realpath(main) or low in (f"{ref.host.lower()}/{ref.path.lower()}", ref.path.lower())
                 or ref.path.lower().endswith("/" + low)), None)


def _validate_pr_url(tk, raw):
    """合并请求链接 → (平台对象, MRLink)：只收 https、不带用户名密码、不写非默认端口的地址；显式写了默认端口 :443 的先去掉再交各平台的 parse_mr_url（它们的正则不认端口）。"""
    if "://" not in (text := str(raw or "").strip()): raise _bad(tk)
    try: u = urllib.parse.urlsplit(text); port = u.port
    except ValueError: raise _bad(tk)   # 地址写坏了（端口不是数字、方括号不配对）
    if u.scheme != "https" or u.username is not None or u.password is not None or port not in (None, 443) or not u.hostname: raise _bad(tk)
    if port == 443: text = urllib.parse.urlunsplit((u.scheme, u.netloc.rsplit(":", 1)[0], u.path, u.query, u.fragment))
    for p in _platforms(tk):
        fn = getattr(p, "parse_mr_url", None)
        if link := (fn(text) if callable(fn) else None): return p, link
    raise _bad(tk)


def _pick_repo(tk, repo, project_repos, default_repo, project):
    """纯编号时的仓库：先按 --repo，没写用成员任务缺省的主仓；都没有报 repo_required。返回 (主仓目录, RepoRef)。主控给的（没带项目主仓表）：仓库在登记项目里就按项目主仓表认，不猜。"""
    if not (pick := str(repo or "").strip() or str(default_repo or "").strip()): raise _bad(tk, "merge.err.repo_required")
    if project_repos is None:
        c = tk.members.container_of_repo(tk, pick)
        project_repos, project = _project_repos_map(tk, c), project or c
        if not c:   # 不在登记项目里的只认工作目录里的仓库
            main, err = tk.check_repo(pick)
            ref = _origin_of(tk, main) if main and not err else None
            if err or ref is None: raise MrFailed("unsupported", msg=str(err) or tk.tr("merge.err.repo_outside", project=project))
            return main, ref
    if (key := _pick_main(tk, pick, project_repos)) is None: raise _bad(tk, "merge.err.repo_outside", project=project)
    return project_repos[key]


def _main_of_ref(tk, ref):
    """链接里的仓库是哪个登记项目的主仓：按各项目的主仓表对一遍（host/path 小写比）；对不上返回空串（令牌退回主机令牌）。"""
    want = (ref.platform, ref.host.lower(), ref.path.lower())
    for name in getattr(tk.members, "active_projects", lambda *_: [])(tk) or []:
        if want in (repos := _project_repos_map(tk, name)): return repos[want][0]
    return ""


def _resolve_pr(tk, pr, repo="", project_repos=None, default_repo="", project=""):
    """--pr / --repo → (平台对象, MRLink, 受控主仓目录)。给了项目主仓表（成员任务里）只认表里的仓库，链接里的仓库也要落在表里；没给（主控）纯数字必须写 --repo。"""
    text = str(pr or "").strip()
    if "://" in text:
        platform, link = _validate_pr_url(tk, text); want = (link.repo.platform, link.repo.host.lower(), link.repo.path.lower())
        if project_repos is None: return platform, link, _main_of_ref(tk, link.repo)
        if (repo.strip() and _pick_main(tk, repo, project_repos) != want) or want not in project_repos: raise _bad(tk, "merge.err.repo_outside", project=project)
        return platform, link, project_repos[want][0]
    if not NUMBER.match(text): raise _bad(tk)
    main, ref = _pick_repo(tk, repo, project_repos, default_repo, project)
    platform = _platform_named(tk, ref.platform)
    if platform is None: raise _bad(tk, "merge.err.repo_outside", project=project)
    return platform, _mrlink(tk, ref, str(int(text))), main


def parse_pr_arg(tk, pr, repo="", project_repos=None, default_repo="") -> tuple:
    """--pr 和 --repo → (平台对象, MRLink)。--pr 是链接或纯编号；编号要知道仓库（--repo，或成员任务缺省的主仓）。不合格抛 ValueError。"""
    platform, link, _main = _resolve_pr(tk, pr, repo, project_repos, default_repo)
    return platform, link


def _project_token(tk, platform_obj, proj):
    """合并用的令牌：按平台声明的 secret_name 查项目密钥（psecrets 有通用的 resolve_project_secret 就用它，没有退回 resolve_codeup_token，它也按平台的 secret_name 取键）。
    密钥库坏了照抛（不回退、不当成没配）；平台没声明密钥名或不知道项目就是空串，由平台取主机令牌。"""
    ps, sn = getattr(tk, "psecrets", None), getattr(platform_obj, "secret_name", "") or ""
    if ps is None or not sn or not proj: return ""
    try: fn = getattr(ps, "resolve_project_secret", None); got = fn(tk, proj, sn) if callable(fn) else ps.resolve_codeup_token(tk, proj, cfg=tk.CFG, platform=platform_obj); return str((got[0] if isinstance(got, (tuple, list)) else got) or "")
    except Exception as e:
        raise ValueError(str(e) or type(e).__name__) from e


def _timeout_out(tk, out):
    """updates.run 的输出是不是“操作超过 N 分钟没完成”那一类：中英文模板去掉分钟数，前后两段都对得上就认（几分钟都认）；另认英文的 timed out / did not finish。"""
    low, heads = str(out or "").strip().lower(), []
    for lang in getattr(tk.i18n, "LANGS", ("zh", "en")):
        try:   # 带占位符的模板拆成分钟数前后两段；单数模板没有占位符，整句当一段
            parts = tk.i18n.tr(lang, "update.run_timeout", minutes="\0").lower().split("\0")
            heads.append((parts[0].strip(), parts[1].strip(), tk.i18n.tr(lang, "update.run_timeout_one").strip().lower()))
        except Exception as e: _warn("update_timeout_text", e)
    return any(low == one or (low.startswith(head) and low.endswith(tail)) for head, tail, one in heads) or "timed out" in low or "did not finish" in low


def _runner(tk, run=None):
    """平台层起程序用的执行器，绝不返回 None：调用方给的 → tasks 导出的 _fetch_gh_run → 退回登记过的 updates.run（程序名先经 agents._which_secure 锁成绝对路径，不按名字找）。
    一样都没有、或查不到程序：调到时抛 no_tool（平台层拿到 None 只会误报 bad_reply）。"""
    for fn in (run, getattr(tk, "_fetch_gh_run", None)):
        if callable(fn): return fn
    upd = getattr(tk, "_mod", lambda *_: None)("updates")
    which = getattr(getattr(tk, "agents", None), "_which_secure", None) if callable(getattr(upd, "run", None)) else None
    def _run(cmd, timeout=60, **_):
        exe = which(cmd[0]) if callable(which) else None
        if not exe: raise MrFailed("no_tool", msg=_msg(tk, "no_tool"))   # _call 对 MrFailed 原样抛：回执在这里就备好
        rc, out = upd.run([exe, *cmd[1:]], timeout=60, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), cwd=getattr(tk, "ROOT", None) or None)
        if rc != 0 and _timeout_out(tk, out): raise TimeoutError(out)
        return types.SimpleNamespace(returncode=rc, stdout=out, stderr="")
    return _run


def _info(tk, platform, link, run, token):
    """平台实时快照。"""
    info = _call(tk, getattr(link, "url", ""), platform.mr_info, link, run=_runner(tk, run), cfg=tk.CFG, token=token)
    return info, getattr(info, "url", "") or getattr(link, "url", "")   # 链接地址用快照里补全的


def rule_auto_ok(tk, exec_, subject, to, key) -> bool:
    """已有“总是允许”规则这次还盖不盖得住：纯只读，不查平台、不合并（mr_info / merge_mr 一次都不调），给 perms.merge_scope_ok 用。成员还能合并、任务还在跑且是本人这个任务、
    没未取的指令、链是主人私聊、目标仓库是成员当前项目的受控主仓且平台能合并、键对得上；任一步出错 False。"""
    try:
        P = tk._mod("perms")
        spec = exec_.get("spec") if isinstance(exec_, dict) else None
        subject = str(subject or "").strip()
        if not isinstance(exec_, dict) or exec_.get("type") != TYPE or not isinstance(spec, dict) or not subject: return False
        if subject.startswith(getattr(P, "PROJECT", "\x00")): return False
        m = tk.members.get(tk, subject)
        if not member_can_merge(tk, m): return False
        tid = (to or {}).get("task")
        t = tk.load(int(tid)) if tid is not None else None
        if not t or t.get("status") != "running" or t.get("member") != subject or _unread(tk, t): return False
        if not task_chain_ok(tk, t) or (tk.clean_initiator(tk.task_initiator(t)) or {}).get("chat_type") == "group": return False
        want = (str(spec.get("platform") or ""), str(spec.get("host") or "").lower(), str(spec.get("path") or "").lower())
        platform = _platform_named(tk, want[0])
        if want not in _project_repos_map(tk, m.get("project"), m) or platform is None: return False
        try: return bool(platform.enabled(tk.CFG)) and bool(getattr(getattr(platform, "caps", None), "merge_request_merge", False)) and key == _key_of(*want)
        except Exception as e: _warn("rule_auto_ok", e)
        return False
    except Exception as e: _warn("rule_auto_ok", e)
    return False


def _perform_merge(tk, platform, link, spec, run, token, prefetched=None):
    """真合并：阶段一只读核对（开着、头和目标分支跟申请时一样），未发写命令，任何失败直接返回原因码；阶段二调 merge_mr，只有它超时才只读自查一次。返回 {"status", "msg", "url", "method"}：status 是 merged、平台原因码（timeout 是超时后自查仍开着）或 uncertain（自查也失败）。"""
    url, method = spec.get("url") or getattr(link, "url", "") or "", _method(tk, spec.get("method"))   # 老单存的是空串：照 merge
    try:
        info, url = prefetched if prefetched is not None else _info(tk, platform, link, run, token); state = str(getattr(info, "state", "") or "")
        if state != "open": raise MrFailed("not_open", state=state, msg=tk.tr("merge.err.not_open", url=url, state=state))
        head, target = str(getattr(info, "head_sha", "") or ""), str(getattr(info, "target", "") or "")
        if spec.get("head_sha") and head != spec["head_sha"]: raise MrFailed("head_changed", msg=tk.tr("merge.err.head_changed", url=url))
        if spec.get("target") and target != spec["target"]: raise MrFailed("target_changed", msg=tk.tr("merge.err.target_changed", url=url))
    except MrFailed as e: return {"status": e.why, "msg": e.msg, "url": url, "method": method}
    try:
        _call(tk, url, platform.merge_mr, link, head_sha=head, target=target, method=method, delete_branch=bool(spec.get("delete_branch")),
              run=_runner(tk, run), cfg=tk.CFG, token=token)
    except MrFailed as e:
        if e.why != "timeout": return {"status": e.why, "msg": e.msg, "url": url, "method": method}
        try: st = _call(tk, url, platform.mr_info, link, run=_runner(tk, run), cfg=tk.CFG, token=token); after = str(getattr(st, "state", "")) if getattr(st, "state", "") else ""   # 只读自查
        except MrFailed as e: _warn("merge_selfcheck", e); return {"status": "uncertain", "msg": tk.tr("merge.err.uncertain", url=url), "url": url, "method": method}
        if after == "open": return {"status": "timeout", "msg": e.msg, "url": url, "method": method}
        if after != "merged": return {"status": "not_open", "msg": tk.tr("merge.err.not_open", url=url, state=after), "url": url, "method": method}
    return {"status": "merged", "msg": tk.tr("merge.ok.merged", method=method, url=url), "url": url, "method": method}


def _spec_of(tk, m, ref, link, info, method, delete, container):
    """审批请求要办的内容（进指纹）：仓库、编号、分支、头提交、方式；不带任务号和理由（同一合并请求换任务、换理由还是同一份内容）。"""
    return {"platform": ref.platform, "host": ref.host, "path": ref.path, "slug": ref.slug, "number": str(link.number),
            "url": getattr(info, "url", "") or getattr(link, "url", ""), "source": getattr(info, "source", ""), "target": getattr(info, "target", ""), "head_sha": str(getattr(info, "head_sha", "") or ""), "method": method, "delete_branch": bool(delete), "member": m["name"], "project": container, "who": tk.members.display(m)}


def _card(tk, m, ref, link, info, method, delete, why):
    """审批卡的标题和各行：合并请求、分支和提交、删不删源分支、理由，最后一行明示“总是允许”的边界（这个仓库的任意合并请求）。"""
    who, repo, get = tk.members.display(m), f"{ref.host}/{ref.path}", lambda k: str(getattr(info, k, "") or "")
    lines = [tk.tr("merge.perm.line_pr", title=get("title"), url=get("url")),
             tk.tr("merge.perm.line_branches", source=get("source"), target=get("target"), sha=get("head_sha")[:12], method=method),
             tk.tr("merge.perm.line_delete", delete=_yesno(tk, delete))]
    if why: lines.append(tk.tr("merge.perm.line_why", why=str(why)[:500]))   # 理由只上卡片，不进指纹
    return tk.tr("merge.perm.title", number=str(link.number), repo=repo, who=who), lines + [tk.tr("merge.perm.line_always_warn", who=who, repo=repo)]


def _deny(tk, P, pid, why):
    """审批卡发不出去：新单标 denied（不留一张主人永远看不到的待批单）。写不进去让它抛：这时单还在 pending，由 tick 超时收口。"""
    fn = getattr(P, "deny_unsent", None) or getattr(P, "mark_denied", None)
    if callable(fn): return fn(tk, pid, why)
    return P._finish(tk, pid, status="denied", choice="deny", at=time.time(), result=why[:500])


def request_from_task(tk, m, t, req, rid="", run=None, send_perm=None, supersede_notify=None) -> dict:
    """成员在任务里申请合并：核资格、任务链、未取指令、仓库、平台，取实时快照后走审批（ask_mergepr）。有规则自动放行就当场合并并收口（finish_auto_exec）；已有同内容的单就复用；
    被顶替的旧单先通知（灰卡、广播；自动放行和等批准两条路一样），再发审批卡，发不出去新单作废（denied）。"""
    req = req if isinstance(req, dict) else {}
    try:
        if not member_can_merge(tk, m): return {"err": tk.tr("merge.err.not_member")}
        if not task_chain_ok(tk, t): return {"err": tk.tr("merge.err.chain_denied")}
        ini = tk.clean_initiator(tk.task_initiator(t)) or {}
        if ini.get("chat_type") == "group": return {"err": tk.tr("merge.err.owner_p2p_only")}
        if unread := _unread(tk, t): return {"err": tk.tr("merge.err.unread_inbox", items=", ".join(f"i{x.get('n', '?')}" for x in unread[:20]))}
        proj, M = m.get("project") or "", tk.members; repos = _project_repos_map(tk, proj, m)
        platform, link, _main = _resolve_pr(tk, req.get("pr"), str(req.get("repo") or ""), repos, m.get("repo") or "", proj)
        _can_merge(tk, platform)
        token = _project_token(tk, platform, M.container_of_name(tk, proj))
        info, url = _info(tk, platform, link, run, token)
        if (state := str(getattr(info, "state", "") or "")) != "open": return {"err": tk.tr("merge.err.not_open", url=url, state=state)}
        method, delete, why = _method(tk, req.get("method")), _flag(tk, req.get("delete_branch"), "delete-branch"), str(req.get("why") or "").strip()
        ref = link.repo
        spec = _spec_of(tk, m, ref, link, info, method, delete, M.container_of_name(tk, proj))
        exec_ = {"type": TYPE, "spec": spec, "ref": exec_ref_of(ref, link.number)}; title, lines = _card(tk, m, ref, link, info, method, delete, why)
        P = tk._mod("perms")
        st, payload, *rest = P.ask_mergepr(tk, KIND, title, lines, exec_, subject=m["name"], key=perm_key_of(ref), can_always=True,
                                           to={"task": t["id"]}, by=M.display(m), channel=ini.get("channel") or "")
    except MrFailed as e:
        return {"err": e.msg}
    except ValueError as e:
        return {"err": str(e)}
    if (sup := (rest[0] if rest else [])) and callable(supersede_notify):   # 被顶替的旧单（pending 和 auto 两条路 ask_mergepr 都已写成 superseded）：灰卡、广播；发不发得出去不影响新单
        try: supersede_notify(sup)
        except Exception as e: _warn("supersede_notify", e)
    if st == "auto":
        pid = payload.get("pid") if isinstance(payload, dict) else payload
        r = _perform_merge(tk, platform, link, spec, run, token, prefetched=(info, url))
        final = "allowed" if r["status"] == "merged" else "superseded" if r["status"] in SUPERSEDED else "uncertain" if r["status"] == "uncertain" else "failed"
        P.finish_auto_exec(tk, pid, final, r["msg"])
        if r["status"] == "merged": return {"ok": tk.tr("merge.ok.auto_merged", method=r["method"], url=r["url"], pid=pid), "status": "merged", "pid": pid, "url": r["url"]}
        return {"err": r["msg"], "status": r["status"], "pid": pid, "url": r["url"]}
    if st == "reuse": return {"ok": tk.tr("merge.ok.reused", pid=payload, url=url), "status": "pending", "pid": payload, "url": url}
    pid = payload
    sent = False
    try: sent = bool(send_perm(P.get(tk, pid))) if callable(send_perm) else False
    except Exception as e: _warn("send_perm", e)
    if not sent:
        _deny(tk, P, pid, tk.tr("merge.err.unsent"))
        return {"err": tk.tr("merge.err.unsent")}
    return {"ok": tk.tr("merge.ok.pending", pid=pid, url=url), "status": "pending", "pid": pid, "url": url}


def merge_from_ctrl(tk, req, used=None, run=None) -> dict:
    """主控在主人私聊里直接合并：--pr 是链接或编号（编号必须带 --repo，按登记项目或 tk.check_repo 认）。同一轮里同一个合并请求只合一次（used）。先取实时快照，再写前置决策日志 merge_pr_ctrl_start，合并后写 merge_pr_ctrl 终态。"""
    req = req if isinstance(req, dict) else {}
    try:
        platform, link, main = _resolve_pr(tk, req.get("pr"), str(req.get("repo") or "")); _can_merge(tk, platform)
        idem = exec_ref_of(link.repo, link.number)
        if used is not None and used.get(idem): return {"err": tk.tr("merge.err.already_merged_turn", url=getattr(link, "url", ""))}
        token = _project_token(tk, platform, tk.members.container_of_repo(tk, main) if main else ""); info, url = _info(tk, platform, link, run, token)
        if (state := str(getattr(info, "state", "") or "")) != "open": return {"err": tk.tr("merge.err.not_open", url=url, state=state)}
        spec = {"url": url, "target": getattr(info, "target", ""), "head_sha": str(getattr(info, "head_sha", "") or ""),
                "method": _method(tk, req.get("method")), "delete_branch": _flag(tk, req.get("delete_branch"), "delete-branch")}
        tk.decide("merge_pr_ctrl_start", url=url, head_sha=spec["head_sha"], target=spec["target"], method=spec["method"], pid=os.getpid())
        r = _perform_merge(tk, platform, link, spec, run, token, prefetched=(info, url))
    except MrFailed as e:
        return {"err": e.msg}
    except ValueError as e:
        return {"err": str(e)}
    tk.decide("merge_pr_ctrl", url=r["url"], status=r["status"], method=r["method"], pid=os.getpid())
    if r["status"] != "merged": return {"err": r["msg"], "status": r["status"], "url": r["url"]}
    if used is not None: used[idem] = True
    return {"ok": r["msg"], "status": "merged", "url": r["url"]}


def execute_approved(tk, x, yes, why, run=None) -> tuple:
    """主人定了以后 perms.decide 调的执行器（bridge_perms._ex_mergepr 转到这里）：返回 (给主人的回执, 进任务收件箱的说明)。没批：按拒绝或超时说原因。
    批了：任务已经 done 也照办；实时重核成员还能合并、仓库仍属它的项目、平台仍能合并，再按申请时的头提交和目标分支合并。头或目标变了 → superseded；关了、没了、平台不行 → failed 终态；
    草稿、冲突、闸门、凭据、断网、超时后仍开着 → 抛 ValueError(perm_public=True) 退回 pending；合并调用超时后自查也查不了 → uncertain。"""
    spec = dict(((x or {}).get("exec") or {}).get("spec") or {})
    pid, url = (x or {}).get("id") or "", spec.get("url") or ""
    if not yes:   # why 是 perms 交来的人话原因（主人拒绝、超时自动拒绝）
        return tk.tr("merge.ok.denied", url=url, reason=why), tk.tr("merge.inbox.denied", pid=pid, url=url, reason=why)
    failed = lambda msg: ({"failed": True, "final": True, "msg": msg}, tk.tr("merge.inbox.failed", pid=pid, url=url, reason=msg))
    try:
        m = tk.members.get(tk, spec.get("member"))
        if not member_can_merge(tk, m): return failed(tk.tr("merge.err.member_lost"))
        key = (str(spec.get("platform") or ""), str(spec.get("host") or "").lower(), str(spec.get("path") or "").lower()); repos = _project_repos_map(tk, m.get("project"), m)
        if key not in repos: return failed(tk.tr("merge.err.repo_outside", project=m.get("project") or ""))
        platform = _platform_named(tk, key[0])
        if platform is None: return failed(tk.tr("merge.err.platform_disabled", platform=key[0] or "?"))
        _can_merge(tk, platform)
        r = _perform_merge(tk, platform, _mrlink(tk, repos[key][1], spec.get("number") or "", url), spec, run, _project_token(tk, platform, m.get("project")))
    except MrFailed as e:
        r = {"status": e.why, "msg": e.msg, "url": url}
    except ValueError as e:
        r = {"status": "auth", "msg": str(e), "url": url}   # 凭据库坏了之类：照平台凭据类处理，退回 pending 让主人修好再批
    st = r["status"]
    if st == "merged": return tk.tr("merge.ok.merged", method=r["method"], url=r["url"]), tk.tr("merge.inbox.merged", pid=pid, url=r["url"])
    note = tk.tr("merge.inbox.failed", pid=pid, url=url, reason=r["msg"])
    if st in SUPERSEDED: return {"superseded": True, "msg": r["msg"]}, note
    if st == "uncertain": return {"uncertain": True, "msg": r["msg"]}, note
    if st in RETRYABLE or st.startswith("proxy_"):
        err = ValueError(r["msg"]); err.perm_public = True   # 回执给人看的原因：perms.decide 据此把请求退回 pending
        raise err
    return failed(r["msg"])
