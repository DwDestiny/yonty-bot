"""云端执行：活儿在 Claude 官方云端的一次性例程里跑，本机只查分支头。

Input:  tasks.py 加载时放进来的 tk（tasks 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；tasks.py 按 __all__ 把它们绑回自己，别处照旧用 tasks.名字
Pos:    tasks.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 tk.X，测试和别处改 tasks 的名字这里也看得到
"""
import json, os, re, secrets, shutil, subprocess, sys, time, uuid

tk: object   # tasks.py 加载本模块前放进来
fsio = tk.fsio   # tasks 里一次绑好、不再换的模块

__all__ = ["github_slug", "cloud_ok", "cloud_mark", "cloud_prompt", "cloud_launch", "run_cloud", "inbox_pending", "cloud_poll", "_cloud_poll", "cloud_verify", "remove_worktree"]


def github_slug(repo):
    url = tk.git(repo, "remote", "get-url", "origin").stdout.strip()
    m = re.match(r"(?:https://|git@)github\.com[/:](.+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""


def cloud_ok(repo, owner):
    """不能上云的原因；能上云返回 None。云端没有本机的护栏钩子，所以只给主人本人派的 GitHub 仓库。"""
    if not tk.CLOUD.get("environment_id"): return "实例没配云端环境（tasks.cloud.environment_id）"
    if not owner: return f"只有{tk.OWNER_NAME}本人派的活能上云（云端没有本机的护栏）"
    if not tk.github_slug(repo): return "云端只能拉 GitHub 仓库"
    return None


def cloud_mark(c):
    """这一轮要求的收尾标记后缀（#80）。老任务（升级前开的例程）没有 nonce，只认老写法。"""
    return f" turn={c['turn']} nonce={c['nonce']}" if c.get("nonce") else ""


def cloud_prompt(t, start, extra="", mark=""):
    v = t.get("verify")
    check = (f"- 验证命令（必须通过才算做完）：{v}\n" if v else "- 做完跑仓库自带的测试，命令和结果写进提交正文。\n")
    return (f"[长任务 {tk.ref(t)}] {t['title']}（云端执行，没人盯着，做完再说话）\n"
            f"派活人：{t['requester']['name']}（{tk.OWNER_NAME}本人）\n"
            f"开工：git fetch origin，然后 git checkout -B {t['branch']} {start}。只在这个分支上干。\n"
            "- 先列计划再做。能自己定的不要问；必须由人拍板的，写进最后一次提交的正文，按“做不下去”收尾。\n"
            "- 这台机器是新的，依赖自己装（npm ci、pip install 等）。\n" + check +
            (f"\n这件事（“{t.get('thing') or tk.MAIN_THING}”）的档案，以前的负责人留下的，和代码对不上时以代码为准：\n{tk.record_text(t, 4000)}\n" if tk.record_text(t, 4000) else "") +
            f"\n任务书：\n{t['brief']}\n" + (f"\n{extra}\n" if extra else "") +
            "\n## 收尾（必须）\n"
            f"- 只推送 {t['branch']}。不开合并请求，不合并，不推其他分支。\n"
            "- 最后一次提交的正文写报告：做了什么、怎么验证的（命令和结果数字）、还剩什么、要人拍板的问题。\n"
            f"- 最后一次提交信息末尾单独一行写 Cloud-Run: done{mark}（做不下去写 Cloud-Run: stopped{mark}，并写原因和剩余工作），这一行照抄，然后推送。\n"
            "- 没有可提交的改动时，用 git commit --allow-empty 带上这一行推送。\n")


def cloud_launch(t, prompt):
    """一次性的 haiku 会话调 RemoteTrigger 建例程并立刻触发（约 1 美分）。返回 (例程号, 云端会话号)。"""
    body = {"name": f"{tk.SLUG} {tk.ref(t)} {t['title']}"[:80], "enabled": False,
            "job_config": {"ccr": {"environment_id": tk.CLOUD["environment_id"],
                "session_context": {"model": tk.CLOUD_MODELS.get(t.get("model") or "sonnet", tk.CLOUD_MODELS["sonnet"]),
                                    "sources": [{"git_repository": {"url": "https://github.com/" + tk.github_slug(t["repo"])}}],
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
    if not m: raise RuntimeError("云端例程没建成：" + res[-300:])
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
            prompt = tk.cloud_prompt(t, start, tk.format_inbox(tk.inbox_take(tid)), tk.cloud_mark(fence))
        else:   # 续做：例程跑完不能追加消息，新开一个例程，从分支头接着干
            start = "origin/" + br
            prompt = tk.cloud_prompt(t, start, f"这是续做：分支 {br} 上已有前面的提交（头是 {head[:10]}），在它上面接着改。\n"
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
            tk.update(tid, status="lost", cloud=dict(c, closed=True)); tk.event(tid, "lost", f"云端 {lim} 分钟没交结果（例程 {c.get('trigger')}）")
            return True
        return False
    tk.git(repo, "fetch", "--quiet", "origin", f"+refs/heads/{br}:refs/remotes/origin/{br}")
    msg = tk.git(repo, "log", "-1", "--format=%B", head).stdout
    m = tk.CLOUD_MARK.search(msg)
    if not m: return False                              # 中途推送，还没做完
    if c.get("nonce") and (m.group(2) != str(c.get("turn")) or m.group(3) != c["nonce"]):   # 别的轮（旧例程迟到）的标记：不收尾（#80）
        tk.decide("旧轮次丢弃", task=tk.ref(t), why=f"云端分支头 {head[:10]} 的收尾标记是 {m.group(0).strip()}，这一轮是 turn={c.get('turn')}")
        tk.update(tid, _touch=False, cloud=dict(c, after=head))
        return False
    body = re.sub(r"(?m)^(Cloud-Run:.*|Co-Authored-By:.*)$", "", msg).strip()
    if m.group(1) == "stopped":
        tk.update(tid, status="waiting", cloud=dict(c, after=head, closed=True))
        tk.event(tid, "question", "云端做不下去，交回来了：\n" + tk.cut(body, 2500, True))
        return True
    verdict = "结论：云端做完（没定验证命令，本机没复跑）"
    if t.get("verify"):   # 云端自己说过了不算：本机把分支拉下来复跑一遍验证命令
        ok, out = tk.cloud_verify(t)
        if not ok:
            tk.update(tid, status="failed", cloud=dict(c, after=head, closed=True))
            tk.event(tid, "failed", f"结论：BLOCKED（云端说做完了，本机复跑验证命令没过：{t['verify']}）\n{out}\n\n云端的报告：\n{tk.cut(body, 2500, True)}")
            return True
        verdict = f"结论：PASS（云端做完，本机复跑验证命令通过：{t['verify']}）"
    r = subprocess.run([sys.executable, os.path.abspath(tk.__file__), "mr", "--title", t["title"], "--body", tk.cut(body, 6000) or t["title"],
                        "--branch", br] + (["--target", t["target"]] if t.get("target") else []),
                       cwd=repo, capture_output=True, text=True)
    mr = (r.stdout + r.stderr).strip()[-400:]
    tk.update(tid, status="done", finished=time.time(), cloud=dict(c, after=head, closed=True))
    tk.event(tid, "done", f"{verdict}\n\n{tk.cut(body, 3000, True)}\n\n合并请求：{mr}", body=tk.cut(body, 3000, True), note=f"{verdict}\n合并请求：{mr}")
    return True


def cloud_verify(t):
    """把云端推上来的分支检出到任务工作树，跑验证命令。云端没有本机的依赖，验证命令要自带准备步骤。"""
    repo, br, wt = t["repo"], t["branch"], t["worktree"]
    if os.path.isdir(wt):
        r = tk.git(wt, "checkout", "-q", "-B", br, "origin/" + br)
        if r.returncode == 0: r = tk.git(wt, "reset", "-q", "--hard", "origin/" + br)
    else:
        r = tk.git(repo, "worktree", "add", "-q", "-B", br, wt, "origin/" + br)
    if r.returncode != 0: return False, "检出云端分支失败：" + r.stderr.strip()[-300:]
    return tk.run_verify(t)


def remove_worktree(t):
    if os.path.isdir((t.get("worktree") or "") + ".claude"):   # 换人前留的那份
        r = tk.git(t["repo"], "worktree", "remove", t["worktree"] + ".claude")
        if r.returncode: return False, r.stderr.strip()[-200:]
    if t.get("clone"):   # 独立的 clone：先把分支拉回主仓库，再直接删目录（不在它里面跑 git）
        why = tk.clone_fetch(t)
        if why: return False, "分支没拉回主仓库，先不删：" + why
        shutil.rmtree(t["worktree"], ignore_errors=True)
        return not os.path.isdir(t["worktree"]), "目录删不掉"
    shutil.rmtree(os.path.join(tk.TASK_ROOT, "gates", str(t["id"])), ignore_errors=True)
    r = tk.git(t["repo"], "worktree", "remove", t["worktree"])
    return r.returncode == 0, r.stderr.strip()[-200:]
