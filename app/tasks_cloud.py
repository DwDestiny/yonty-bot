"""云端执行：活儿在 Claude 官方云端的一次性例程里跑，本机只查分支头。后半是 Devin 云端会话（dcloud_*，规格 9.1）：
成员或 tasks.agents.devin 配了 cloud 才有，走 devin acp --cloud；仓库能不能上云、克隆地址问 platforms 的能力表，任务照常在本机的 Devin 轮次里等结果，做完把云端的分支拉回本机沙箱复验。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
        删目录只经 fsio 的安全入口：云端任务的独立 clone（仓库根）走 rmdir_tree_under，闸门目录走 rmdir_under
        /task clean 的帮手也在这（跟 remove_worktree 放一起）：uncommitted 列工作区里没提交的改动（独立 clone 在沙箱里问：clone_uncommitted），archive_wip 是“存档后清”的存档提交；
        remove_worktree 删独立 clone 前先问一遍，有没提交的改动、问不出来都不删（目录是直接删的，git 不会替我们拦）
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

__all__ = ["github_slug", "cloud_clone_url", "cloud_ok", "cloud_mark", "cloud_prompt", "cloud_launch", "run_cloud", "inbox_pending", "cloud_poll", "_cloud_poll", "cloud_verify", "remove_worktree", "uncommitted", "clone_uncommitted", "uncommitted_text", "git_why", "git_failure_detail", "git_failure_advice", "git_step_why", "sentence_body", "archive_wip", "dcloud_plan", "dcloud_start", "dcloud_prompt", "dcloud_pullback", "dcloud_note"]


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
            T('\n## 收尾（必须）\n- 只推送 {0}。不开合并请求，不合并，不推其他分支。\n- 最后一次提交的正文写报告：做了什么、怎么验证的（命令和结果数字）、还剩什么、要人拍板的问题。\n- 最后一次提交信息末尾单独一行写 Cloud-Run: done{1}（做不下去写 Cloud-Run: stopped{2}，并写原因和剩余工作），这一行照抄，然后推送。\n- 提交说明（标题、正文）里不要写主人、同事的真名、群名、ID 和私人路径：主人写“主人”，同事写“同事”，群写“一个群”。云端推上去的提交不经过这台机器的推送前钩子，这里只能靠自觉。\n- 没有可提交的改动时，用 git commit --allow-empty 带上这一行推送。\n', t['branch'], mark, mark))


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
    try:   # 服务替成员收尾自动建（auto）：标题或正文里的私人信息换成通用写法再建；拦下的话（分支名命中）整句给，不截
        mr = tk.create_mr(["--title", t["title"], "--body", tk.cut(body, 6000) or t["title"], "--branch", br, "--repo", repo] + (["--target", t["target"]] if t.get("target") else []), auto=True).strip()
    except SystemExit as e: mr = T('合并请求没建成：{0}', str(e))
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


def git_why(t, text):
    """git 没办成（删工作区、删分支、拉回分支、存档）又不是没提交的改动挡的：给人说人话，不回它的原话
    （原话里带着工作区的完整路径；推的时候还带着远端地址）。认得出的几种直接说是什么事；认不出的只说没办成，
    原话（遮掉令牌）记进决策日志，/why 查得到。"""
    low = (text or "").lower()
    if "not a working tree" in low or "not a valid directory" in low or "not a git repository" in low:
        return T('git 已经不把这个目录当工作树了（登记丢了，或者里面已经不是工作区）')
    if "used by worktree" in low or "checked out" in low: return T('这条分支正被另一个工作区用着，git 不让删')
    if "is locked" in low: return T('git 把这个工作区锁着（标了正在用）')
    if "resource busy" in low: return T('这个目录还有程序在用，等它结束再清')
    if "permission denied" in low or "not permitted" in low or "access denied" in low: return T('服务没有权限动它')
    if "hook declined" in low or "remote rejected" in low or "protected" in low: return T('远端没接收（它的钩子或者保护规则不放行）')
    if any(x in low for x in ("could not resolve host", "connection", "timed out", "unable to access", "unreachable")): return T('连不上远端')
    tk.decide(T('git 没办成'), task=tk.ref(t), why=tk.SECRET((text or "").strip()[-300:]) or T('git 没说原因'))
    return T('git 没办成，原因认不出来（它的原话记在决策日志里，/why 查得到）')


def remove_worktree(t):
    """/task clean 和 cleanup 共用。返回 (成没成, 说明)：成的时候说明是空串（这次删的），或者“工作区已经清过了”（本来就不在，这次没删东西）。
    没删成的说明一定是人话：没提交的改动挡的列文件，别的原因不回 git 的原话（git_why）。"""
    if os.path.isdir((t.get("worktree") or "") + ".claude"):   # 换人前留的那份
        r = tk.git(t["repo"], "worktree", "remove", t["worktree"] + ".claude")
        if r.returncode:
            dirty = _status_in(t["worktree"] + ".claude")
            return False, T('换人前留下的那一份里还有没提交的改动（{0}）', tk.uncommitted_text(dirty)) if dirty else T('换人前留下的那一份删不掉：') + tk.git_why(t, r.stderr)
    if tk.is_persistent_chat_worktree(t): return _remove_persistent_chat_worktree(t)
    if not os.path.isdir(t.get("worktree") or ""): return True, T('工作区已经清过了')   # 不再去叫 git 删一个不在的目录
    if t.get("clone"):
        # 独立的 clone：先把分支拉回主仓库，再删目录（不在它里面跑 git）。它是仓库根，走 fsio.rmdir_tree_under：只删 TASK_ROOT 的下一级
        # 目录是直接删的，git 不会替我们拦没提交的改动：删之前在沙箱里问一遍，有改动、问不出来都不删
        dirty, why = tk.clone_uncommitted(t)
        if why: return False, T('没问出这个独立 clone 里有没有没提交的改动，先不删：') + why
        if dirty: return False, T('工作区里有没提交的改动（{0}）', tk.uncommitted_text(dirty))
        why = tk.clone_fetch(t)
        if why: return False, T('分支没拉回主仓库，先不删：') + tk.git_why(t, why)
        fsio.rmdir_tree_under(t["worktree"], tk.TASK_ROOT, "task clone")
        return not os.path.isdir(t["worktree"]), T('目录删不掉')
    fsio.rmdir_under(os.path.join(tk.TASK_ROOT, "gates", str(t["id"])), tk.TASK_ROOT, "verification gate directory")
    r = tk.git(t["repo"], "worktree", "remove", t["worktree"])
    if not r.returncode: return True, ""
    dirty = tk.uncommitted(t)   # git 因为没提交的改动拒删：回一句人话、列文件，不回它的原话（这个入口没有 --force）
    return False, T('工作区里有没提交的改动（{0}）', tk.uncommitted_text(dirty)) if dirty else tk.git_why(t, r.stderr or r.stdout)


def _remove_persistent_chat_worktree(t):
    """常驻成员持久对话工作区的删除：锁内检活跃共享任务；按盘上 .git 是不是目录判 clone，clone 的 git 全走 persistent_clone_box_task 沙箱
    （沙箱不可用即失败关闭），只拉回各任务记下的 bot/ 存档分支，不枚举 refs/heads、不碰默认分支；删后清 agy 清单并把同工作区的终态共享任务标 cleaned。"""
    wt = t.get("worktree") or ""
    with tk._Lock(tk.persistent_chat_lock_path(wt)):
        real = os.path.realpath(wt)
        sharers = [x for x in tk.all_tasks() if x.get("worktree") and os.path.realpath(x["worktree"]) == real]
        active = [x for x in sharers if x.get("status") in tk.ACTIVE + ("pending",)]
        if active:
            return False, T('这个常驻对话工作区还有没做完的任务在用（{0}），先等它们做完再删', T('、').join(tk.ref(x) for x in active))
        existed = os.path.isdir(wt)
        if existed:
            disk_clone = os.path.isdir(os.path.join(wt, ".git"))
            t_box = tk.persistent_clone_box_task(t) if disk_clone else t
            if disk_clone:
                dirty, why = tk.clone_uncommitted(t_box)
                if why: return False, T('没问出这个独立 clone 里有没有没提交的改动，先不删：') + why
                if dirty: return False, T('工作区里有没提交的改动（{0}）', tk.uncommitted_text(dirty))
                branches = sorted({x.get("archive_branch") for x in sharers + [t] if isinstance(x.get("archive_branch"), str) and x.get("archive_branch").startswith("bot/")})
                for ab in branches:
                    if tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + ab).returncode != 0:
                        why = tk.clone_fetch(dict(t_box, branch=ab))
                        if why: return False, T('分支没拉回主仓库，先不删：') + tk.git_why(t, why)
                fsio.rmdir_tree_under(wt, tk.TASK_ROOT, "task clone")
                if os.path.isdir(wt): return False, T('目录删不掉')
            else:
                fsio.rmdir_under(os.path.join(tk.TASK_ROOT, "gates", str(t["id"])), tk.TASK_ROOT, "verification gate directory")
                r = tk.git(t["repo"], "worktree", "remove", wt)
                if r.returncode:
                    dirty = tk.uncommitted(t)
                    return False, T('工作区里有没提交的改动（{0}）', tk.uncommitted_text(dirty)) if dirty else tk.git_why(t, r.stderr or r.stdout)
        manifest = tk.persistent_chat_agy_manifest(wt)
        if os.path.lexists(manifest): os.unlink(manifest)
        now = time.time()
        for x in sharers:
            if x.get("status") in tk.ENDED:
                tk.update(x["id"], _touch=False, cleaned=now)
        return (True, T('工作区已经清过了')) if not existed else (True, "")


def _status_in(d):
    """d 这个工作区里没提交的改动的相对路径；问不出来返回空。"""
    r = tk.git(d, "status", "--porcelain", "--ignore-submodules=none", "-z")
    return _status_files(r.stdout) if r.returncode == 0 else []


def _status_files(raw):
    """git status --porcelain -z 的输出 → 改动文件的相对路径（改了的、新加没跟踪的），照 git 的顺序。每条是“状态两格、空格、路径”；
    改名、复制的下一条是原路径，跟着上一条走。"""
    out, orig = [], False
    for row in raw.split("\0"):   # 每条以 \0 结尾
        if orig: orig = False
        elif len(row) > 3: out.append(row[3:]); orig = row[0] in "RC"
    return out


def uncommitted(t):
    """工作区里没提交的改动的相对路径（改了的、新加没跟踪的），照 git status 的顺序；工作区不在返回空。
    问法同 git 自己删工作树前的检查（含子模块），所以它因为没提交的改动拒删时这里一定列得出东西；换人前留下的那份（工作树.claude）一起看。
    独立 clone 里的 git 只在沙箱里跑：在沙箱里问（clone_uncommitted），问不出来返回空，删不删由 remove_worktree 自己问的那一遍定。"""
    wt = t.get("worktree") or ""
    if not os.path.isdir(wt): return []
    if tk.is_persistent_chat_worktree(t):
        if os.path.isdir(os.path.join(wt, ".git")): return tk.clone_uncommitted(tk.persistent_clone_box_task(t))[0]
    elif t.get("clone"): return tk.clone_uncommitted(t)[0]
    out = []
    for d in (wt, wt + ".claude"):
        if os.path.isdir(d): out += _status_in(d)
    return out


STATUS_OK = "yb-status-ok"   # clone_uncommitted 给 git status 加的尾巴：问成了输出末尾才有它（clone_git 只回标准输出，不带退出码）


def clone_uncommitted(t):
    """独立 clone 里没提交的改动，在沙箱里问（沙箱外不在它里面跑 git：里面的 git 配置归任务写）。返回 (相对路径, 没问出来的原因)。
    git status 报错、沙箱搭不起来都是问不出来：不知道有没有改动，调用方不删。"""
    if not tk.sandbox(t): return [], tk.box_why(t)
    out = tk.clone_git(t, "-c", f"alias.yb-dirty=!git status --porcelain --ignore-submodules=none -z && echo {STATUS_OK}", "yb-dirty")
    rows = out.split("\0")
    if rows[-1].strip() != STATUS_OK: return [], T('git 在这个 clone 里没答上来')
    return _status_files("\0".join(rows[:-1])), ""


def uncommitted_text(files):
    """拒删回执里列没提交的改动：前五个文件名，再多一句一共多少个。"""
    return T('、').join(files[:5]) + (T('，一共 {0} 个', len(files)) if len(files) > 5 else "")


def _embedded(raw):
    """git diff --cached --raw 的输出里当成 gitlink（模式 160000）的路径：工作区里嵌着的 git 仓库，它里面没提交的东西存不进存档提交。"""
    out = []
    for ln in raw.splitlines():
        head, _, path = ln.partition("\t")
        if path and len(head.split()) > 1 and head.split()[1] == "160000": out.append(path)
    return out


ARCHIVE_IDENT = ["-c", "user.name=yonty-bot", "-c", "user.email=yonty-bot@localhost"]   # 存档提交是服务做的，不借谁的登录态


def _archive_why(emb):
    return T('工作区里有嵌着的 git 仓库（{0}），它里面的东西存不进存档提交', T('、').join(emb[:5]))


def _git_why(t, text):
    """存档时 git 没办成的原因：认得出的两种（提交要签名却签不了、另一个 git 进程占着工作区）说人话，其余交给 git_why（也不回原话）。"""
    if "gpg failed to sign" in text or "FAILURE sign" in text:
        return T('提交要签名，但这台机器上签不了（仓库配了 commit.gpgsign，又没有可用的签名钥匙）')
    if "index.lock" in text: return T('另一个 git 进程正在这个工作区里干活，等它结束再清')
    return tk.git_why(t, text)


def _git_first_line(text):
    """git 原话里给主人看的第一行：压成一行、滤掉密钥样内容。没有输出返回空。"""
    for ln in tk.SECRET((text or "").strip()).splitlines():
        ln = ln.strip()
        if ln: return ln[:220]
    return ""


def git_failure_detail(t, text):
    """git 失败的原因：先给人话，再带 git 原话一句（不多行倒给主人）。text 是 git 的标准错误或输出。"""
    human = _git_why(t, text or "")
    line = _git_first_line(text or "")
    return human + (T('（git：{0}）', line) if line else "")


def git_failure_advice(t, text):
    """按 git 失败原因给下一步：认得出的说具体动作，认不出的给到工作区/clone 里手动处理。"""
    wt = t.get("worktree") or ""
    low = (text or "").lower()
    if "index.lock" in low: return T('确认没有 git 进程在跑后，删掉 {0} 里的 .git/index.lock，再试一次。', wt)
    if "gpg failed to sign" in low or "failure sign" in low or "no secret key" in low:
        return T('修好本机签名钥匙，或按仓库维护者的意思调整签名要求，再试一次。')
    if t.get("clone"): return T('到 clone 路径 {0} 里手动处理后再试一次。', wt)
    return T('到工作区 {0} 里手动处理后再试一次。', wt)


def git_step_why(t, step, text):
    """一步 git 没办成的完整说明：步骤人话 + 原因（含 git 原话一句）+ 下一步。"""
    return T('{0}：{1}；{2}', step, tk.git_failure_detail(t, text), tk.git_failure_advice(t, text))


def sentence_body(text):
    """把已经带句末标点的原因句嵌进下一句时去掉末尾标点，避免拼出“再试一次。。改动还在”。"""
    return (text or '').rstrip().rstrip('。.!！?？')


def _archive_persistent_chat(t, b):
    """常驻成员持久对话工作区的存档提交：锁内拒绝活跃共享任务；按盘上 .git 是不是目录判 clone，clone 的 git 全部经 persistent_clone_box_task
    在沙箱里跑（沙箱不可用即失败关闭），成功后 clone 立即把存档分支拉回主仓。"""
    wt = t["worktree"]
    with tk._Lock(tk.persistent_chat_lock_path(wt)):
        real = os.path.realpath(wt)
        sharers = [x for x in tk.all_tasks() if x["id"] != t["id"] and x.get("worktree") and x.get("status") in tk.ACTIVE + ("pending",)
                   and os.path.realpath(x["worktree"]) == real]
        if sharers:
            return "", T('这个常驻对话工作区还有没做完的任务在用（{0}），先等它们做完再存档', T('、').join(tk.ref(x) for x in sharers))
        disk_clone = os.path.isdir(os.path.join(wt, ".git"))
        t_box = tk.persistent_clone_box_task(t) if disk_clone else t
        if disk_clone and not tk.sandbox(t_box): return "", tk.box_why(t_box)
        st = _pchat_git(disk_clone, t_box, wt, "status", "--porcelain")
        if st is None: return "", tk.box_why(t_box)
        if st.returncode: return _pchat_fail(t_box, T('git 问工作区状态没成'), st)
        if not st.stdout.strip(): return "", ""
        orig_r = _pchat_git(disk_clone, t_box, wt, "rev-parse", "HEAD")
        if orig_r is None: return "", tk.box_why(t_box)
        if orig_r.returncode: return _pchat_fail(t_box, T('git 问分支头没成'), orig_r)
        orig_sha = orig_r.stdout.strip()
        seed = b if b.startswith("bot/") else "bot/" + (b or f"chat-{t['id']}")
        ts, arch_b, i = int(time.time()), seed, 0
        while True:
            main_has = tk.git(t["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + arch_b).returncode == 0
            if not main_has:
                wr = _pchat_git(disk_clone, t_box, wt, "rev-parse", "--verify", "--quiet", "refs/heads/" + arch_b)
                if wr is None: return "", tk.box_why(t)
                wt_has = wr.returncode == 0
            else: wt_has = False
            if not main_has and not wt_has: break
            i += 1
            arch_b = f"{seed}-{ts}" if i == 1 else f"{seed}-{ts}-{i}"
        co = _pchat_git(disk_clone, t_box, wt, "checkout", "-q", "-b", arch_b)
        if co is None: return "", tk.box_why(t)
        if co.returncode: return _pchat_fail(t_box, T('git 切存档分支没成'), co)
        ar = _pchat_git(disk_clone, t_box, wt, "add", "-A")
        if ar is None: return "", tk.box_why(t)
        if ar.returncode:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return _pchat_fail(t_box, T('git 没加成'), ar)
        d = _pchat_git(disk_clone, t_box, wt, "diff", "--cached", "--raw")
        if d is None:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return "", tk.box_why(t)
        if d.returncode:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return _pchat_fail(t_box, T('git 看暂存改动没成'), d)
        emb = _embedded(d.stdout)
        if emb:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return "", _archive_why(emb)
        q = _pchat_git(disk_clone, t_box, wt, "diff", "--cached", "--quiet")
        if q is None:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return "", tk.box_why(t)
        if q.returncode == 0:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return "", ""
        cr = _pchat_git(disk_clone, t_box, wt, *ARCHIVE_IDENT, "commit", "-q", "-m", T('清理前存档：{0} 没提交的改动', tk.ref(t)))
        if cr is None:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return "", tk.box_why(t)
        if cr.returncode:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return _pchat_fail(t_box, T('git 提交没成'), cr)
        sr = _pchat_git(disk_clone, t_box, wt, "rev-parse", "--short", "HEAD")
        if sr is None:
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return "", tk.box_why(t)
        if sr.returncode or not sr.stdout.strip():
            _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
            return _pchat_fail(t_box, T('git 问分支头没成'), sr) if sr.returncode else ("", T('存档提交没成'))
        short_sha = sr.stdout.strip()
        if disk_clone:
            why = tk.clone_fetch(dict(t_box, branch=arch_b))
            if why:
                _pchat_rollback(disk_clone, t_box, wt, orig_sha, arch_b)
                return "", T('存档提交拉回主仓库没成：{0}', tk.git_why(t, why))
        tk.update(t["id"], _touch=False, branch=arch_b, archive_branch=arch_b)
        t["branch"] = arch_b
        t["archive_branch"] = arch_b
        return short_sha, ""


def _pchat_git(clone, t, wt, *a):
    """持久工作区内的 git：盘上是 clone 时 t 是经 persistent_clone_box_task 强制沙箱的副本（失败返回 None），非 clone 走宿主机 tk.git。"""
    return tk.clone_git(t, *a, result=True) if clone else tk.git(wt, *a)


def _pchat_fail(t, step, r):
    if r is None: return "", T('{0}：{1}', step, tk.box_why(t))
    return "", tk.git_step_why(t, step, r.stderr or r.stdout)


def _pchat_rollback(clone, t, wt, orig_sha, arch_b):
    _pchat_git(clone, t, wt, "reset", "--mixed", orig_sha)
    _pchat_git(clone, t, wt, "checkout", "-q", "--detach", orig_sha)
    _pchat_git(clone, t, wt, "branch", "-D", arch_b)


def archive_wip(t):
    """/task clean 存档后清的第一步：工作区里所有改动（含没跟踪的文件；软链按软链自己存，不跟进去）提交成任务分支上的一个存档提交；
    被忽略的文件（.gitignore 里的，常是凭据）不存，本来也不挡删。没有要存的就不提交。
    返回 (存档提交的短哈希, 没存成的原因)，原因不空时调用方不删工作区。嵌着的 git 仓库存不进去：不存，刚才加进暂存区的撤回来。
    独立 clone（定时运行、带范围的成员）走 _archive_clone；分支由 remove_worktree 拉回主仓库。"""
    b = t.get("branch") or ""
    if not b: return "", T('这件还没开工，没有工作区可存档')   # 需求根这类不开会话的：记录里没有分支、没有工作区，没什么可存
    wt = t.get("worktree") or ""
    if not os.path.isdir(wt): return "", ""   # 没有东西可存：后面按普通清理回答“已经清过了”
    if tk.is_persistent_chat_worktree(t): return _archive_persistent_chat(t, b)
    if t.get("clone"): return _archive_clone(t, b)
    if tk.git(wt, "symbolic-ref", "--short", "HEAD").stdout.strip() != b: return "", T('工作树不在任务分支上（可能停在变基中途）')
    r = tk.git(wt, "add", "-A")
    if r.returncode: return "", tk.git_step_why(t, T('git 没加成'), r.stderr or r.stdout)
    d = tk.git(wt, "diff", "--cached", "--raw")
    if d.returncode: return "", tk.git_step_why(t, T('git 看暂存改动没成'), d.stderr or d.stdout)
    emb = _embedded(d.stdout)
    if emb: tk.git(wt, "reset", "-q"); return "", _archive_why(emb)
    if tk.git(wt, "diff", "--cached", "--quiet").returncode == 0: return "", ""   # 没有要存的
    r = tk.git(wt, *ARCHIVE_IDENT, "commit", "-q", "-m", T('清理前存档：{0} 没提交的改动', tk.ref(t)))
    if r.returncode: return "", tk.git_step_why(t, T('git 提交没成'), r.stderr or r.stdout)
    return tk.git(wt, "rev-parse", "--short", "HEAD").stdout.strip(), ""


def _archive_fail(t, step, r):
    """独立 clone 存档的一步没成：沙箱都搭不起来就没有 git 原话，其余带 git 原话一句。"""
    if r is None: return "", T('{0}：{1}', step, tk.box_why(t))
    return "", tk.git_step_why(t, step, r.stderr or r.stdout)


def _archive_clone(t, b):
    """独立 clone 里的存档提交：里面的 git 配置归任务写，沙箱外一条 git 都不对它跑，只走 clone_git（在沙箱里跑）；成没成看分支头换没换。"""
    if not tk.sandbox(t): return "", tk.box_why(t)
    before_r = tk.clone_git(t, "rev-parse", "--short", "HEAD", result=True)
    if before_r is None or before_r.returncode: return _archive_fail(t, T('git 问分支头没成'), before_r)
    before = before_r.stdout.strip()
    if not before or tk.clone_git(t, "symbolic-ref", "--short", "HEAD").strip() != b: return "", T('工作树不在任务分支上（可能停在变基中途）')
    st = tk.clone_git(t, "status", "--porcelain", result=True)
    if st is None or st.returncode: return _archive_fail(t, T('git 问工作区状态没成'), st)
    if not st.stdout.strip(): return "", ""   # 没有要存的
    ar = tk.clone_git(t, "add", "-A", result=True)
    if ar is None or ar.returncode: return _archive_fail(t, T('git 没加成'), ar)
    d = tk.clone_git(t, "diff", "--cached", "--raw", result=True)
    if d is None or d.returncode: return _archive_fail(t, T('git 看暂存改动没成'), d)
    emb = _embedded(d.stdout)
    if emb: tk.clone_git(t, "reset", "-q"); return "", _archive_why(emb)
    cr = tk.clone_git(t, *ARCHIVE_IDENT, "commit", "-q", "-m", T('清理前存档：{0} 没提交的改动', tk.ref(t)), result=True)
    if cr is None or cr.returncode: return _archive_fail(t, T('git 提交没成'), cr)
    after_r = tk.clone_git(t, "rev-parse", "--short", "HEAD", result=True)
    if after_r is None or after_r.returncode: return _archive_fail(t, T('git 问分支头没成'), after_r)
    after = after_r.stdout.strip()
    if not after or after == before: return "", T('存档提交没成')
    return after, ""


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
            T('\n## 收尾（必须）\n- 只推送 {0}。不开合并请求，不合并，不推其他分支。\n- 最后一次提交的正文写报告：做了什么、怎么验证的（命令和结果数字）、还剩什么、要人拍板的问题。\n- 提交说明（标题、正文）里不要写主人、同事的真名、群名、ID 和私人路径：主人写“主人”，同事写“同事”，群写“一个群”。云端推上去的提交不经过这台机器的推送前钩子，这里只能靠自觉。\n- 没有可提交的改动时，用 git commit --allow-empty 带上报告推送。回复里也写一句结论。\n', t['branch']))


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
