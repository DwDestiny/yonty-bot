"""云端执行：活儿在 Claude 官方云端的一次性例程里跑，本机只查分支头。后半是 Devin 云端会话（dcloud_*，规格 9.1）：
成员或 tasks.agents.devin 配了 cloud 才有，走 devin acp --cloud；仓库能不能上云、克隆地址问 platforms 的能力表，任务照常在本机的 Devin 轮次里等结果，做完把云端的分支拉回本机沙箱复验。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
        删目录只经 fsio 的安全入口：云端任务的独立 clone（仓库根）走 rmdir_tree_under，闸门目录走 rmdir_under
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, re, secrets, subprocess, sys, time, uuid

tk: object   # tasks.py 加载本模块前放进来
fsio = tk.fsio   # tasks 里一次绑好、不再换的模块

__all__ = ["github_slug", "cloud_clone_url", "cloud_ok", "cloud_mark", "cloud_prompt", "cloud_launch", "run_cloud", "inbox_pending", "cloud_poll", "_cloud_poll", "cloud_verify", "remove_worktree", "dcloud_plan", "dcloud_start", "dcloud_prompt", "dcloud_pullback", "dcloud_note"]


def github_slug(repo):
    """迁移期兼容入口：远端认出的、声明 cloud_clone 能力的平台上的 owner/name。名字沿用老入口，判断已经走平台登记表。
    只认网络地址（platforms.network_ref）：本地路径的裸仓库替身云端拿不到，不认。"""
    url = tk.git(repo, "remote", "get-url", "origin").stdout.strip()
    ps = getattr(tk, "platforms", None)
    ref = ps.network_ref(url) if ps else None
    if not ref: return ""
    platform = ps.get(ref.platform) if ref.platform in ps.PLATFORMS else None
    return ref.slug if platform and platform.caps.cloud_clone else ""


def _cloud_ref(repo):
    """能上云的仓库引用和平台对象。老测试、旧调用替换的是 github_slug：登记表现场认不出时按这个兼容缝补一份 RepoRef。
    和评审一样只认网络地址：云端拿不到本机的仓库。"""
    ps = getattr(tk, "platforms", None)
    if not ps: return None, None
    url = tk.git(repo, "remote", "get-url", "origin").stdout.strip()   # 跟迁移前同一个来源：git 会展开 url.insteadOf；platforms.network_ref 只解析展开后的地址
    ref = ps.network_ref(url)
    if ref is not None:
        platform = ps.get(ref.platform) if ref.platform in ps.PLATFORMS else None
        if not platform: return None, None
        return (platform, ref) if platform.caps.cloud_clone else (None, None)
    slug = tk.github_slug(repo)
    if not slug: return None, None
    for name in ps.PLATFORMS:
        platform = ps.get(name)
        if platform.caps.cloud_clone:
            return platform, ps.RepoRef(platform=platform.name, host=platform.host, path=slug, slug=slug, web_url="", clone_url="")
    return None, None


def cloud_clone_url(repo):
    """上云用的克隆地址，形状由平台适配器给；没有 cloud_clone 能力是空串。"""
    platform, ref = _cloud_ref(repo)
    return platform.cloud_clone_url(ref) if platform and ref else ""


def cloud_ok(repo, owner):
    """不能上云的原因；能上云返回 None。云端没有本机的护栏钩子，所以只给主人本人派的、平台声明能云端克隆的仓库。"""
    if not tk.CLOUD.get("environment_id"): return tk.tr("cloud.no_environment")
    if not owner: return T('只有{0}本人派的活能上云（云端没有本机的护栏）', tk.OWNER_NAME)
    if not _cloud_ref(repo)[0]: return tk.tr("cloud.only_github")
    return None


def cloud_mark(c):
    """这一轮要求的收尾标记后缀（#80）。老任务（升级前开的例程）没有 nonce，只认老写法。"""
    return f" turn={c['turn']} nonce={c['nonce']}" if c.get("nonce") else ""


def cloud_prompt(t, start, extra="", mark=""):
    v = t.get("verify")
    check = (T('- 验证命令（必须通过才算做完）：{0}\n', v) if v else T('- 做完跑仓库自带的测试，命令和结果写进提交正文。\n'))
    return (T('[长任务 {0}] {1}（云端执行，没人盯着，做完再说话）\n派活人：{2}（{3}本人）\n', tk.ref(t), t['title'], t['requester']['name'], tk.OWNER_NAME)
            + tk.need_context_block(t, cloud=True) +
            "\n" +
            T('开工：git fetch origin，然后 git checkout -B {0} {1}。只在这个分支上干。\n- 先列计划再做。能自己定的不要问；必须由人拍板的，写进最后一次提交的正文，按“做不下去”收尾。\n- 这台机器是新的，依赖自己装（npm ci、pip install 等）。\n', t['branch'], start) + check +
            (T('\n这件事（“{0}”）的档案，以前的负责人留下的，和代码对不上时以代码为准：\n{1}\n', tk.thing_label(t.get('thing') or tk.MAIN_THING), tk.record_text(t, 4000)) if tk.record_text(t, 4000) else "") +
            T('\n任务书：\n{0}\n', t['brief']) + (f"\n{extra}\n" if extra else "") +
            T('\n## 收尾（必须）\n- 只推送 {0}。不开合并请求，不合并，不推其他分支。\n- 最后一次提交的正文写报告：做了什么、怎么验证的（命令和结果数字）、还剩什么、要人拍板的问题。\n- 最后一次提交信息末尾单独一行写 Cloud-Run: done{1}（做不下去写 Cloud-Run: stopped{2}，并写原因和剩余工作），这一行照抄，然后推送。\n- 没有可提交的改动时，用 git commit --allow-empty 带上这一行推送。\n', t['branch'], mark, mark))


def cloud_launch(t, prompt):
    """一次性的 haiku 会话调 RemoteTrigger 建例程并立刻触发（约 1 美分）。返回 (例程号, 云端会话号)。"""
    body = {"name": f"{tk.SLUG} {tk.ref(t)} {t['title']}"[:80], "enabled": False,
            "job_config": {"ccr": {"environment_id": tk.CLOUD["environment_id"],
                "session_context": {"model": tk.CLOUD_MODELS.get(t.get("model") or "sonnet", tk.CLOUD_MODELS["sonnet"]),
                                    "sources": [{"git_repository": {"url": tk.cloud_clone_url(t["repo"])}}],
                                    "allowed_tools": ["Bash", "Read", "Write", "Edit", "Glob", "Grep"]},
                "events": [{"data": {"uuid": str(uuid.uuid4()), "session_id": "", "type": "user", "parent_tool_use_id": None,
                                     "message": {"role": "user", "content": prompt}}}]}}}
    path = os.path.join(tk.tdir(t["id"]), "cloud-body.json")
    fsio.write_json(path, body)
    ask = (f"Read the JSON file {path}. Call the RemoteTrigger tool with action create and body equal to that JSON, unchanged. "
           "Then call RemoteTrigger with action run and the trigger_id that create returned. "
           "Reply with exactly one line: TRIGGER=<trigger_id> SESSION=<session id from the run result, or none>. "
           "If a call fails, reply ERROR=<error text>.")
    r = subprocess.run(["claude", "-p", "--model", "haiku", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                        "--allowedTools", "Read,RemoteTrigger", "--output-format", "json", "--", ask],
                       capture_output=True, text=True, timeout=300, cwd=tk.tdir(t["id"]))
    try: res = json.loads(r.stdout).get("result") or ""
    except Exception: res = (r.stdout + r.stderr)[-300:]
    m = re.search(r"TRIGGER=(\S+)\s+SESSION=(\S+)", res)
    if not m: raise RuntimeError(T('云端例程没建成：') + res[-300:])
    return m.group(1), m.group(2)


def run_cloud(tid):
    t = tk.load(tid)
    c = t.get("cloud") or {}
    if c.get("since") and not c.get("closed"):   # 上一个例程还没交结果：不重复开（续做等它交了再开）
        tk.update(tid, status="running"); return
    fence = {"turn": t.get("turn") or 0, "nonce": secrets.token_hex(6)}   # 这一轮独有的收尾标记（#80）
    try:
        repo, br = t["repo"], t["branch"]
        tk.git(repo, "fetch", "--quiet", "origin")
        head = tk.git(repo, "ls-remote", "origin", "refs/heads/" + br).stdout.split()
        head = head[0] if head else ""
        if not t.get("session_started") or not head:
            start = "origin/" + (t.get("base_branch") or tk.default_branch(repo, t.get("target")))
            if t["turn"] == 1: tk.event(tid, "start", "")
            tk.write_need_file(t)
            prompt = tk.cloud_prompt(t, start, tk.format_inbox(tk.inbox_take(tid)), tk.cloud_mark(fence))
        else:   # 续做：例程跑完不能追加消息，新开一个例程，从分支头接着干
            start = "origin/" + br
            prompt = tk.cloud_prompt(t, start, T('这是续做：分支 {0} 上已有前面的提交（头是 {1}），在它上面接着改。\n', br, head[:10])
                                            + tk.format_inbox(tk.inbox_take(tid)), tk.cloud_mark(fence))
        trig, sess = tk.cloud_launch(t, prompt)
        tk.update(tid, session_started=True, base=t.get("base") or start,
               cloud={"trigger": trig, "session": sess, "after": head, "since": time.time(), **fence})
    except Exception as e:
        tk.update(tid, status="failed"); tk.event(tid, "failed", str(e)[-500:])


def inbox_pending(tid): return bool(tk.inbox_unfetched(tid))


def cloud_poll(tid):
    """查云端任务的分支头，有了结论就收尾。云端跑着时收到的追加要求，收尾后自动开下一轮带上。"""
    done = tk._cloud_poll(tid)
    if done and tk.inbox_pending(tid) and tk.load(tid)["status"] in ("done", "waiting", "failed", "lost"):
        tk.update(tid, status="approved")
    return done


def _cloud_poll(tid):
    t = tk.load(tid); c = t.get("cloud") or {}
    repo, br = t["repo"], t["branch"]
    out = tk.git(repo, "ls-remote", "origin", "refs/heads/" + br).stdout.split()
    head = out[0] if out else ""
    if not head or head == c.get("after"):
        lim = tk.CLOUD.get("timeout_min", 180)
        if time.time() - c.get("since", time.time()) > lim * 60:
            tk.update(tid, status="lost", cloud=dict(c, closed=True)); tk.event(tid, "lost", T('云端 {0} 分钟没交结果（例程 {1}）', lim, c.get('trigger')))
            return True
        return False
    tk.git(repo, "fetch", "--quiet", "origin", f"+refs/heads/{br}:refs/remotes/origin/{br}")
    msg = tk.git(repo, "log", "-1", "--format=%B", head).stdout
    m = tk.CLOUD_MARK.search(msg)
    if not m: return False                              # 中途推送，还没做完
    if c.get("nonce") and (m.group(2) != str(c.get("turn")) or m.group(3) != c["nonce"]):   # 别的轮（旧例程迟到）的标记：不收尾（#80）
        tk.decide(T('旧轮次丢弃'), task=tk.ref(t), why=T('云端分支头 {0} 的收尾标记是 {1}，这一轮是 turn={2}', head[:10], m.group(0).strip(), c.get('turn')))
        tk.update(tid, _touch=False, cloud=dict(c, after=head))
        return False
    body = re.sub(r"(?m)^(Cloud-Run:.*|Co-Authored-By:.*)$", "", msg).strip()
    if m.group(1) == "stopped":
        tk.update(tid, status="waiting", cloud=dict(c, after=head, closed=True))
        tk.event(tid, "question", T('云端做不下去，交回来了：\n') + tk.cut(body, 2500, True))
        return True
    verdict = T('结论：云端做完（没定验证命令，本机没复跑）')
    if t.get("verify"):   # 云端自己说过了不算：本机把分支拉下来复跑一遍验证命令
        ok, out = tk.cloud_verify(t)
        if not ok:
            tk.update(tid, status="failed", cloud=dict(c, after=head, closed=True))
            tk.event(tid, "failed", T('结论：BLOCKED（云端说做完了，本机复跑验证命令没过：{0}）\n{1}\n\n云端的报告：\n{2}', t['verify'], out, tk.cut(body, 2500, True)))
            return True
        verdict = T('结论：PASS（云端做完，本机复跑验证命令通过：{0}）', t['verify'])
    r = subprocess.run([sys.executable, os.path.abspath(tk.__file__), "mr", "--title", t["title"], "--body", tk.cut(body, 6000) or t["title"],
                        "--branch", br] + (["--target", t["target"]] if t.get("target") else []),
                       cwd=repo, capture_output=True, text=True)
    mr = (r.stdout + r.stderr).strip()[-400:]
    tk.update(tid, status="done", finished=time.time(), cloud=dict(c, after=head, closed=True))
    tk.event(tid, "done", T('{0}\n\n{1}\n\n合并请求：{2}', verdict, tk.cut(body, 3000, True), mr), body=tk.cut(body, 3000, True), note=T('{0}\n合并请求：{1}', verdict, mr))
    return True


def cloud_verify(t):
    """把云端推上来的分支检出到任务工作树，跑验证命令。云端没有本机的依赖，验证命令要自带准备步骤。"""
    repo, br, wt = t["repo"], t["branch"], t["worktree"]
    if os.path.isdir(wt):
        r = tk.git(wt, "checkout", "-q", "-B", br, "origin/" + br)
        if r.returncode == 0: r = tk.git(wt, "reset", "-q", "--hard", "origin/" + br)
    else:
        r = tk.git(repo, "worktree", "add", "-q", "-B", br, wt, "origin/" + br)
    if r.returncode != 0: return False, T('检出云端分支失败：') + r.stderr.strip()[-300:]
    return tk.run_verify(t)


def remove_worktree(t):
    if os.path.isdir((t.get("worktree") or "") + ".claude"):   # 换人前留的那份
        r = tk.git(t["repo"], "worktree", "remove", t["worktree"] + ".claude")
        if r.returncode: return False, r.stderr.strip()[-200:]
    if t.get("clone"):   # 独立的 clone：先把分支拉回主仓库，再删目录（不在它里面跑 git）。它是仓库根，走 fsio.rmdir_tree_under：只删 TASK_ROOT 的下一级
        why = tk.clone_fetch(t)
        if why: return False, T('分支没拉回主仓库，先不删：') + why
        fsio.rmdir_tree_under(t["worktree"], tk.TASK_ROOT, "task clone")
        return not os.path.isdir(t["worktree"]), T('目录删不掉')
    fsio.rmdir_under(os.path.join(tk.TASK_ROOT, "gates", str(t["id"])), tk.TASK_ROOT, "verification gate directory")
    r = tk.git(t["repo"], "worktree", "remove", t["worktree"])
    return r.returncode == 0, r.stderr.strip()[-200:]


# ---------- Devin 云端会话（规格 9.1、9.3；和上面 Claude 的云端例程是两回事，不共用 exec == "cloud"） ----------
DCLOUD_VERSION = "devin-swe21-max"


def dcloud_plan(t):
    """这个 Devin 任务能不能上云。返回 (要求, 在本机跑的原因)：要求是 {platform, version, repos, gpu, slug, base}，配置不对的带 error（不开工、换别家）；
    None 是本机跑，原因空串是没开云端（默认），不空是开了但这件活不能上。
    开关：成员的 cloud.on，没写看 tasks.agents.devin.cloud.on。名单：只认 tasks.agents.devin.cloud.repos（主人自己改配置文件），成员的 cloud.repos 只能再收窄。
    云端不过本机的钩子，实例的读写范围管不到它：带范围的任务、定时运行、实例目录里的仓库、要独立验收的、开工基准只在本机的，一律本机跑。"""
    base = (tk.agents.profile(tk._me(), "devin", probe=False).get("conf") or {}).get("cloud") or {}
    m = tk.members.get(tk._me(), t["member"]) if t.get("member") else None
    mc = (m or {}).get("cloud") or {}
    if not (mc["on"] if "on" in mc else base.get("on", False)): return None, ""
    if t.get("schedule") or (t.get("scope") and not tk.default_scope(t)): return None, T('带范围的任务和定时运行不上云（云端不过本机的钩子，实例的读写范围管不到它）')   # 默认范围不算带范围（P1b MR3）
    if t.get("accept"): return None, T('独立验收只在本机做')
    if t.get("review"): return None, T('评审合并请求的活只在本机跑（免费模型，只读）')
    repo = t.get("repo") or ""
    platform, ref = _cloud_ref(repo)
    if not platform: return None, T('云端只能拉 GitHub 仓库')
    slug = ref.slug
    root = tk._real(tk.ROOT)
    if tk._real(repo) == root or tk._real(repo).startswith(root + os.sep): return None, T('实例目录里的活不上云')
    if tk.named_private(repo): return None, T('仓库在私密路径里（config.json 的 private.paths，含它的子目录）：云端不过本机的钩子，私密内容不能离开这台机器，名单里列了也不上云')
    allow = {x.lower() for x in base.get("repos") or [] if isinstance(x, str)}
    if isinstance(mc.get("repos"), list): allow &= {x.lower() for x in mc["repos"] if isinstance(x, str)}
    if slug.lower() not in allow: return None, T('仓库 {0} 没在主人列的上云名单里（tasks.agents.devin.cloud.repos）', slug)
    start, err = tk.start_ref(repo, t.get("base_branch") or "", t.get("target") or "", fetch=False)
    if err or not start.startswith("origin/"): return None, T('开工基准分支 {0} 只在本机，云端看不到：先推上去', t.get('base_branch') or t.get('target') or T('主干'))
    plat = str(mc.get("platform") or base.get("platform") or "linux").lower()
    ver = str(mc.get("version") or base.get("version") or DCLOUD_VERSION)
    allowed = [str(x) for x in base.get("versions") or [base.get("version") or DCLOUD_VERSION]]
    gpu = bool(mc["gpu"] if "gpu" in mc else base.get("gpu", False))
    bad = ("" if plat in tk.agents.CLOUD_PLATFORMS else T('云端平台 {0} 不认识（只有 {1}）', plat, T('、').join(tk.agents.CLOUD_PLATFORMS))) \
        or (T('云端的档 {0} 是极速或免费档，不开工（极速要花钱，免费档官方不让服务开的会话用）', ver) if tk.agents.CLOUD_DENY.search(ver) else "") \
        or (T('云端的档 {0} 不在配置允许的名单里（{1}）', ver, T('、').join(allowed)) if ver not in allowed else "") \
        or (T('显卡只有 Linux、Windows 的云端机器有') if gpu and plat == "macos" else "")
    return dict({"platform": plat, "version": ver, "repos": [slug], "gpu": gpu, "slug": slug, "base": start[len("origin/"):]}, **({"error": bad} if bad else {})), ""


def dcloud_start(tid):
    """Devin 任务第一次开工时定上不上云，记进任务（dcloud；None 是本机），以后每一轮都认这个：云端会话的号本机接不上，不能中途换。返回新的任务。"""
    t = tk.load(tid)
    cfg, why = tk.dcloud_plan(t)
    tk.update(tid, _touch=False, dcloud=cfg, dcloud_why=why)
    if cfg and not cfg.get("error"):
        tk.event(tid, "progress", T('Devin 云端会话：{0}，档 {1}，仓库 {2}{3}。按套餐额度计，不过本机的护栏，做完把分支拉回本机复验。', cfg['platform'], cfg['version'], cfg['slug'], T('，要显卡') if cfg['gpu'] else ''), quiet=True)
    elif why:
        tk.event(tid, "progress", T('按本机跑（没上云端）：{0}', why), quiet=True)
    return tk.load(tid)


def _dcloud_host(t):
    """云端任务书里仓库地址的 host：不落进任务状态（老任务没有），按仓库现在的远端现认平台；认不出时取升级前能上云的那一家
    （platforms.legacy_cloud_host：升级前记下的字典只可能是它的）。测试和旧调用替换 github_slug 时照 _cloud_ref 的兼容缝补。"""
    platform, ref = _cloud_ref(t.get("repo") or "")
    if platform and ref: return ref.host or platform.host
    ps = getattr(tk, "platforms", None)
    return ps.legacy_cloud_host() if ps else ""


def dcloud_prompt(t, start, extra=""):
    """云端会话的任务书：云端机器上没有本机的任何东西，也没有 tasks.py，所以不用本机那份首条提示；结果是推到 GitHub 的任务分支。"""
    c, v = t["dcloud"], t.get("verify")
    check = (T('- 验证命令（必须通过才算做完，服务会在本机再跑一遍）：{0}\n', v) if v else T('- 做完跑仓库自带的测试，命令和结果写进提交正文。\n'))
    gpu = (T('先申请显卡：用 request_gpu 工具，参数 {"devices":{"gpus":[{"type":"T4"}]}}，等人在网页里同意、机器重启后再往下做。\n') if c.get("gpu") else "")
    rec = tk.record_text(t, 4000)
    host = _dcloud_host(t)
    where = f"{host}/{c['slug']}" if host else str(c.get("slug") or "")
    return (gpu + T('[云端任务 {0}] {1}（在云端机器上跑，没人盯着，做完再说话）\n', tk.ref(t), t['title'])
            + tk.need_context_block(t, cloud=True) +
            T('仓库：{0}（云端自己克隆，这台机器上没有本机的任何文件，也没有 tasks.py 这类命令）\n开工：git fetch origin，然后 git checkout -B {1} origin/{2}。只在这个分支上干。\n- 先列计划再做。能自己定的不要问；必须由人拍板的，写进最后一次提交的正文和你的回复，按“做不下去”收尾。\n- 这台机器是新的，依赖自己装（npm ci、pip install 等）。\n', where, t['branch'], c['base']) + check +
            (T('\n这件事（“{0}”）的档案，以前的负责人留下的，和代码对不上时以代码为准：\n{1}\n', tk.thing_label(t.get('thing') or tk.MAIN_THING), rec) if rec else "") +
            T('\n任务书：\n{0}\n', t['brief']) + (f"\n{extra}\n" if extra else "") +
            T('\n## 收尾（必须）\n- 只推送 {0}。不开合并请求，不合并，不推其他分支。\n- 最后一次提交的正文写报告：做了什么、怎么验证的（命令和结果数字）、还剩什么、要人拍板的问题。\n- 没有可提交的改动时，用 git commit --allow-empty 带上报告推送。回复里也写一句结论。\n', t['branch']))


def dcloud_pullback(t):
    """云端做完：把它推到 GitHub 的任务分支拉回本机的工作树（之后照常在本机沙箱里跑验证、推分支、建合并请求）。返回出错原因，成功返回空串。"""
    br, wt = t["branch"], t["worktree"]
    if not tk.git(wt, "ls-remote", "origin", "refs/heads/" + br).stdout.split(): return T('云端没有把分支 {0} 推上来（做不下去、没有提交，或者推到了别的分支）', br)
    r = tk.git(wt, "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{br}:refs/remotes/origin/{br}")
    if r.returncode: return T('拉云端的分支失败：') + r.stderr.strip()[-200:]
    r = tk.git(wt, "checkout", "-q", "-f", "-B", br, "origin/" + br)
    if r.returncode == 0: r = tk.git(wt, "reset", "-q", "--hard", "origin/" + br)
    return T('检出云端的分支失败：') + r.stderr.strip()[-200:] if r.returncode else ""


def dcloud_note(t):
    """云端任务交回时附在后面的一句话：在哪儿跑、计额度、用量。"""
    c, u = t["dcloud"], t.get("cloud_usage") or {}
    use = T('；').join(x for x in (T('累计 {0} ACU', f"{u['acu']:g}") if u.get("acu") else "", T('按需额度 {0} 美元', f"{u['overage']:.2f}") if u.get("overage") else "") if x)
    return T('（云端会话：{0}，档 {1}，按套餐额度计{2}。分支 {3} 已拉回本机复验。）', c['platform'], c['version'], '；' + use if use else '', t['branch'])
