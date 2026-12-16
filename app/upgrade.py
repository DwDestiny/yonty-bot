#!/usr/bin/env python3
"""主人发 /upgrade 后，服务用 systemd-run 起的升级单元。服务重启时它还在，能看新服务起没起来，起不来就回滚。

Input:  环境变量 FCB_UPGRADE_TOKEN（要和 state/upgrade.json 里的一致，防止别处直接运行）；
        实例的 yonty-bot.json（生成器写的：源码仓库、版本、生成参数）
Output: 进度和结果写进 state/upgrade.json（status 依次是 running、announce、restarting，最后 done / failed / rolled_back / uptodate），
        服务读这个文件，向主人回报
Pos:    实例目录的 upgrade.py，由 scaffold.py 从 app/upgrade.py 复制
步骤：源码仓库干净、在 main → 只做快进 → 跑测试（第一遍没过的文件单独重跑一次） → 备份实例（不等任务：代码按版本放，只换一个链接；发布说明写了要等的、3.1 之前升上来的才等） → 先让服务回一句再重启 → 重新生成（守则只合并模板改动）
      → 重启服务 → 新服务写出 state/started.json 且版本对上就算好，否则用备份回滚。
        已知存量（不归自动更新批）：5.0 之前的备份还原完、删备份目录那一步还直接用 shutil.rmtree，没走 fsio.rmdir_under（删版本目录用的安全入口）
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import fcntl, importlib.util, json, os, shutil, subprocess, sys, tarfile, tempfile, time, urllib.request, uuid

INST = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(INST, "state")
F = os.path.join(STATE, "upgrade.json")
BACKUP = os.path.join(STATE, "upgrade-backup.tgz")
SKIP = {"releases", "current", "state", "logs", "inbox", "node_modules", "_tmp", "__pycache__", "chat-ws"}
# 冒烟只跑升级最怕撞坏、本机合计一分钟内的几类：拆出模块还能不能按原入口导入、给人看的文案齐不齐、生成/重装实例的关键路径、升级要读的依赖清单形状。
SMOKE_TESTS = ("test_split_modules.py", "test_i18n_static.py", "test_scaffold_install.py", "test_deps.py")


def _app_mod(name):
    p = os.path.join(INST, name + ".py")
    return _mod_path(name, p)


def _mod_path(name, p):
    """升级单元里按路径取同目录模块。这里故意不缓存：换入新版本后，同一进程后面再取要读到换入后的那份。"""
    spec = importlib.util.spec_from_file_location("upgrade_" + name + "_" + os.path.abspath(p), p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def load(p, d=None):
    try:
        with open(p) as f: return json.load(f)
    except Exception: return d

def lang():
    i18n = _app_mod("i18n")
    return i18n.language(load(os.path.join(INST, "config.json"), {}))


def tr(key, **kw):
    i18n = _app_mod("i18n")
    return i18n.tr(lang(), key, **kw)

def errtext(e):
    return str(e) or tr("upgrade.error_unknown")

def put(**kw):
    s = load(F, {}); s.update(kw, updated=time.time())
    tmp = f"{F}.{uuid.uuid4().hex}.tmp"   # 随机临时名，不跟软链接（fsio 可能正在被换，这里不依赖它）
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666), "w") as f: json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, F)
    return s

def sh(*cmd, cwd=None, timeout=300):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)

def git(src, *a, timeout=120):
    r = sh("git", "-C", src, *a, timeout=timeout)
    if r.returncode: raise RuntimeError(f"git {' '.join(a)}" + ('：' if lang() == 'zh' else ': ') + (r.stdout + r.stderr).strip()[-400:])   # upgrade 没有 T 包装：按语言现算
    return r.stdout.strip()

def builds_of(src, rev="HEAD"):
    """当前提交离最后一次改 VERSION 的提交隔了几次主线合并；算不出来返回 -1（浅克隆、没有 git、源码不是仓库、找不到历史）。"""
    if not src or not os.path.exists(os.path.join(str(src), ".git")): return -1
    try:
        r = sh("git", "-C", str(src), "rev-parse", "--is-shallow-repository", timeout=30)
        if r.returncode or r.stdout.strip() != "false": return -1
        r = sh("git", "-C", str(src), "rev-parse", "--verify", str(rev) + "^{commit}", timeout=30)
        if r.returncode or not r.stdout.strip(): return -1
        sha = r.stdout.strip()
        r = sh("git", "-C", str(src), "log", "--first-parent", "-1", "--format=%H", sha, "--", "VERSION", timeout=30)
        if r.returncode or not r.stdout.strip(): return -1
        base = r.stdout.strip().splitlines()[0]
        r = sh("git", "-C", str(src), "rev-list", "--count", "--first-parent", base + ".." + sha, timeout=30)
        if r.returncode or not r.stdout.strip().isdigit(): return -1
        return int(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError): return -1

def tail(r, n=1200): return (r.stdout + r.stderr).strip()[-n:]

def run_file(src, f):
    with tempfile.TemporaryFile("w+") as out:   # 写文件不用管道：测试留下的后台进程握着管道，会一直等不到头
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", f, "-q"], cwd=src, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=1800)
        out.seek(0); r.stdout, r.stderr = out.read(), ""
    return r

def smoke_missing(src):
    """目标版缺哪些固定冒烟文件。缺一个就不能说冒烟组跑全了，调用方退回本机全量。"""
    return [f for f in SMOKE_TESTS if not os.path.isfile(os.path.join(src, "tests", f))]


def run_tests(src, files=None, progress=None):
    """每个测试文件一个进程，最多 3 个一起跑（单进程全量要 7 分钟）。第一遍没过的文件逐个单独重跑；重跑过的文件名记在 retried_green。
    files 给定时只跑这组文件；目标版缺不缺冒烟文件由调用方先判（缺一个就传 None 跑全量）。"""
    if files:
        fs = [f for f in files if os.path.isfile(os.path.join(src, "tests", f))]
    else: fs = []
    if not fs: fs = sorted((f for f in os.listdir(os.path.join(src, "tests")) if f.startswith("test") and f.endswith(".py")), key=lambda f: -os.path.getsize(os.path.join(src, "tests", f)))
    rs = []
    with ThreadPoolExecutor(3) as ex:
        waits = {ex.submit(run_file, src, f): f for f in fs}
        done = 0
        for fut in as_completed(waits):
            f = waits[fut]
            rs.append((f, fut.result()))
            done += 1
            if progress: progress(done, len(fs))
    retried_green, second_bad = [], []
    for f, r in [x for x in rs if x[1].returncode]:
        r2 = run_file(src, f)
        if r2.returncode: second_bad.append((f, r, r2))
        else: retried_green.append(f)
    if second_bad:
        out = "\n\n".join(tr("upgrade.test_retry_failed_file", file=f, first=tail(r), second=tail(r2)) for f, r, r2 in second_bad)
        res = subprocess.CompletedProcess(second_bad[0][2].args, 1, out, "")
        res.detail = out
    else:
        good = next((r for _, r in rs if not r.returncode), None)
        res = good or (subprocess.CompletedProcess([], 0, "", "") if rs else sh(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q", cwd=src))
    res.retried_green = retried_green
    res.test_files = fs
    return res

def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "yonty-bot-upgrade", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _platforms():
    if INST not in sys.path: sys.path.insert(0, INST)
    import platforms
    return platforms


def ci_state(src, sha, version):
    """经代码平台适配器问目标提交 CI。答不了（离线、接口错、私有仓库没令牌、不是 GitHub）一律 unknown。"""
    try: platforms = _platforms()
    except Exception as e: return {"state": "unknown", "detail": "platform registry unavailable: " + type(e).__name__, "source": "none"}
    ref = platforms.network_ref(src)
    if ref is None: return {"state": "unknown", "detail": "no network platform remote", "source": "none"}
    try: platform = platforms.get(ref.platform)
    except KeyError: return {"state": "unknown", "detail": "unsupported platform " + ref.platform, "source": "none"}
    cfg = load(os.path.join(INST, "config.json"), {}) or {}
    required = str((cfg.get("updates") or {}).get("ci_check") or "")
    kw = {"required_check": required} if required else {}
    try: return platform.commit_ci(ref, sha, version, fetch=fetch_json, **kw)
    except Exception as e: return {"state": "unknown", "detail": type(e).__name__ + ": " + str(e)[:200], "source": "none"}


def put_stage(key, progress="", params=None, **kw):
    """升级单元只写机器键和本地化的展示文字；服务直接展示 stage，不再自己猜旧版写的中文。"""
    return put(stage=tr("upgrade.stage." + key, **(params or {})), stage_key=key, progress=progress, **kw)


def task_units(slug):

    r = sh("systemctl", "--user", "list-units", "--type=service", "--state=active", "--plain", "--no-legend", f"{slug}-task-*")
    return [l.split()[0] for l in r.stdout.splitlines() if l.strip()]

def backup():
    with tarfile.open(BACKUP, "w:gz") as tf:
        for n in os.listdir(INST):
            if n not in SKIP and not os.path.islink(os.path.join(INST, n)): tf.add(os.path.join(INST, n), arcname=n)

def current():
    try: return os.readlink(os.path.join(INST, "current"))
    except OSError: return ""

def restore(target=""):
    """换回原来的版本：有 releases 的只换 current 这一个链接；再恢复设置、守则这些文件。"""
    if target and os.path.isdir(os.path.join(INST, target)):
        tmp = os.path.join(INST, f"current.{uuid.uuid4().hex}.lnk")
        os.symlink(target, tmp); os.replace(tmp, os.path.join(INST, "current"))
    with tarfile.open(BACKUP) as tf:
        try:
            tf.extractall(INST, filter="tar")
        except TypeError as e:
            if "filter" not in str(e): raise
            tf.extractall(INST)

def ver_tuple(v): return tuple(int(x) for x in (v or "0").split(".")[:3] if x.isdigit())

def restore_state(frm, to):
    """从 5.0 以前升到 5.0 以后又回滚：5.0 的迁移改了成员、会话、团队状态，把 state/backup-5.0/ 里的原件放回去。
    备份用掉就删（下次升级重新备），projects.json 是 5.0 新建的，一并删。别的版本之间的回滚不碰它。返回放回去的文件名。"""
    bd = os.path.join(STATE, "backup-5.0")
    if not os.path.isdir(bd) or not ver_tuple(frm) < (5, 0, 0) <= ver_tuple(to): return []
    back = []
    for n in sorted(os.listdir(bd)):
        shutil.copy2(os.path.join(bd, n), os.path.join(STATE, n)); back.append(n)
    shutil.rmtree(bd, ignore_errors=True)
    try: os.remove(os.path.join(STATE, "projects.json"))
    except OSError: pass
    return back

DEFAULT_ON_CHANNEL = "feishu"   # config.json 的 channels 里没写它时当它开着（和渠道登记表里“飞书缺省开、其余缺省关”一致）

def missing_deps(manifest, cfg, which=shutil.which, plat=None):
    """依赖清单里这台机器上没有的（#67）。清单每项：cmd、why、install，可选 os（linux/darwin）、if（渠道名：这个渠道开着才要，开没开按实例配置算）。"""
    plat = plat or ("darwin" if sys.platform == "darwin" else "linux")
    chans = {k: v or {} for k, v in (cfg.get("channels") or {}).items()}
    default_on = (chans.get(DEFAULT_ON_CHANNEL) or {}).get("enabled", True)   # 飞书的节不在、或节在但没写 enabled：都按缺省开算（和迁移前一样）
    on = {k for k, v in chans.items() if v.get("enabled", k == DEFAULT_ON_CHANNEL)} | ({DEFAULT_ON_CHANNEL} if default_on else set())   # 开着的渠道
    out = []
    for r in manifest if isinstance(manifest, list) else []:
        if not isinstance(r, dict) or not r.get("cmd"): continue
        if r.get("os") and r["os"] != plat: continue
        if r.get("if") and r["if"] not in on: continue
        if not which(r["cmd"]): out.append(r)
    return out

def deps_text(miss, lang="zh", distro=""):
    """缺的依赖拼成一行。git/bwrap/systemd-run 的装法不写死 apt：和开工前预检共用 sysreq 的发行版判断；其余行仍用清单自己的说明。"""
    sysreq = _app_mod("sysreq")
    out = []
    for r in miss:
        install = r.get("install", "")
        cmd = r.get("cmd", "")
        if cmd in ("git", "bwrap", "systemd-run"):
            steps = sysreq.install_steps(lang, distro, [{"kind": "missing_cmd", "cmd": cmd}])
            if steps: install = "；".join(steps) if lang == "zh" else "; ".join(steps)
        out.append(T('{0}（{1}，装：{2}）', r['cmd'], r.get('why', ''), install))
    return "；".join(out)

def must_wait(src, cur):
    """这次要不要等任务跑完：实例还没有 releases（3.1 之前），或发布说明写了低于某版要等。"""
    info = load(os.path.join(src, "UPGRADE.json"), {})
    return not current() or ver_tuple(cur) < ver_tuple(info.get("wait_below"))

def healthy(slug, version, since, wait=90):
    """新服务起来了、写了 started.json、版本对得上，再过 15 秒还活着。"""
    end = time.time() + wait
    while time.time() < end:
        st = load(os.path.join(STATE, "started.json"), {})
        if st.get("at", 0) > since and st.get("version") == version:
            time.sleep(15)
            return sh("systemctl", "--user", "is-active", slug).stdout.strip() == "active"
        time.sleep(3)
    return False

def restart(slug):
    sh("systemctl", "--user", "daemon-reload"); return sh("systemctl", "--user", "restart", slug, timeout=60)

def main():
    s = load(F, {})
    if not s.get("token") or os.environ.get("FCB_UPGRADE_TOKEN") != s["token"]: sys.exit(tr("upgrade.no_request"))
    meta = load(os.path.join(INST, "yonty-bot.json"), {})
    src, slug, cur = meta.get("source"), meta.get("service"), meta.get("version")
    if not src or not os.path.isdir(os.path.join(src, ".git")): return put(status="failed", detail=tr("upgrade.no_source"))
    # 旧值记在 state/upgrade.json：升级单元重启/换版本后 old meta 不在，回执还要写清从哪到哪（原有字段不变，只加新字段）
    from_fields = {}
    if not s.get("from") and cur: from_fields["from"] = cur
    if "from_builds" not in s and meta.get("builds") is not None: from_fields["from_builds"] = meta.get("builds")
    if not s.get("from_commit") and meta.get("commit"): from_fields["from_commit"] = meta.get("commit")
    if from_fields: put(**from_fields)
    put_stage("check_source", status="running")
    if git(src, "status", "--porcelain"): return put(status="failed", detail=tr("upgrade.repo_dirty", src=src))
    if git(src, "branch", "--show-current") != "main": return put(status="failed", detail=tr("upgrade.not_main"))
    git(src, "fetch", "-q", "origin", "main")
    old, new = git(src, "rev-parse", "HEAD"), git(src, "rev-parse", "origin/main")
    if old == new and meta.get("commit") == old and load(os.path.join(STATE, "started.json"), {}).get("version", cur) == cur: return put(status="uptodate", to=cur)
    target_ver = git(src, "show", new + ":VERSION").strip()
    tb = builds_of(src, new)
    to_fields = {"to_commit": new}
    if tb >= 0: to_fields["to_builds"] = tb
    put_stage("check_ci", to=target_ver, commit=new[:10], **to_fields)
    ci = ci_state(src, new, target_ver)
    if ci.get("state") == "red":
        return put(status="failed", detail=tr("upgrade.ci_red", commit=new[:10], detail=ci.get("detail") or "CI"), ci_state="red", ci_detail=ci.get("detail") or "", **to_fields)
    if old != new:
        if sh("git", "-C", src, "merge-base", "--is-ancestor", old, new).returncode:
            return put(status="failed", detail=tr("upgrade.diverged"), **to_fields)
        git(src, "merge", "-q", "--ff-only", "origin/main")
    with open(os.path.join(src, "VERSION")) as f: ver = f.read().strip()
    ver_label = _app_mod("i18n").version_label(ver, tb if tb >= 0 else None, new, lang())
    req = ""
    syspath = os.path.join(src, "app", "sysreq.py")
    if os.path.exists(syspath):   # 5.5.x 实例本身没有 sysreq.py；前提按目标版本的检查器算
        sysreq = _mod_path("sysreq_target", syspath)
        note = sysreq.warning_sentence(lang(), sysreq.node_warnings())
        if note: print(note, flush=True)   # 升级单元的 stdout 进 systemd 日志；Node 只提示不挡
        req = sysreq.sentence(lang(), sysreq.problems())
    if req:
        if old != new: git(src, "reset", "-q", "--hard", old)
        return put(status="failed", detail=req)
    miss = missing_deps(load(os.path.join(src, "app", "deps.json"), []), load(os.path.join(INST, "config.json"), {}), _app_mod("agents")._exe)   # 新版本要的系统依赖，缺了不升（#67）
    if miss:
        if old != new: git(src, "reset", "-q", "--hard", old)
        return put(status="failed", detail=tr("upgrade.deps_missing", ver=ver_label, deps=deps_text(miss)), **to_fields)
    put_stage("wait_heavy", to=ver, commit=new[:10], progress="", **to_fields)
    hf, end = os.fdopen(os.open(os.path.join(STATE, "heavy.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "r+"), time.time() + 2700
    while time.time() < end:   # 全机同时只有一份重测试，跟任务的验证闸门取同一把锁；等 45 分钟还没有就不等了
        try: fcntl.flock(hf, fcntl.LOCK_EX | fcntl.LOCK_NB); break
        except OSError: time.sleep(5)
    missing_smoke = smoke_missing(src) if ci.get("state") == "green" else []
    smoke = ci.get("state") == "green" and not missing_smoke
    test_key, test_files = ("smoke_tests", list(SMOKE_TESTS)) if smoke else ("full_tests", None)
    note = tr("upgrade.smoke_missing", files=("、" if lang() == "zh" else ", ").join(missing_smoke)) if missing_smoke else ""
    put_stage(test_key, to=ver, commit=new[:10], progress=note, ci_state=ci.get("state"), ci_detail=ci.get("detail") or "", test_mode="smoke" if smoke else "full", smoke_missing=missing_smoke, **to_fields)
    r = run_tests(src, files=test_files, progress=lambda done, total: put_stage(test_key, progress=f"{done}/{total}" + (T('（{0}）', note) if note else "")))
    put(test_files=r.test_files)
    hf.close()
    if r.returncode:
        if old != new: git(src, "reset", "-q", "--hard", old)
        return put(status="failed", detail=tr("upgrade.tests_failed", detail=getattr(r, "detail", "") or tail(r)), flaky_tests=r.retried_green, **to_fields)
    rules = meta.get("commit") and sh("git", "-C", src, "diff", "--quiet", meta["commit"], new, "--", "app/rules").returncode == 1
    if must_wait(src, cur):
        end = time.time() + 6 * 3600
        while task_units(slug):
            if time.time() > end: return put(status="failed", detail=tr("upgrade.wait_timeout"), **to_fields)
            put_stage("wait_tasks", params={"units": ('、' if lang() == 'zh' else ', ').join(task_units(slug))}, waiting=True); time.sleep(30)
    put_stage("backup", progress="")
    backup()
    put_stage("announce", status="announce", waiting=False, rules_changed=bool(rules), old=old, new=new, prev=current(), flaky_tests=r.retried_green, progress="", **to_fields)
    switch(load(F, {}), meta)

def switch(s, meta):
    """换版本、重启、确认。被杀后重来也走这里：每一步都能重做。"""
    src, slug, cur, ver = meta.get("source"), meta.get("service"), s.get("from") or meta.get("version"), s.get("to")
    if s["status"] == "announce":
        end = time.time() + 900   # 服务先等手上的对话说完再回一句（最多 10 分钟），这里多留些余量
        while time.time() < end and not load(F, {}).get("announced"): time.sleep(2)
        put_stage("switch", status="restarting")
    if s["status"] != "rolling_back":
        if load(os.path.join(INST, "yonty-bot.json"), {}).get("commit") != s.get("new") or s["status"] == "restarting":
            r = sh(sys.executable, os.path.join(src, "scripts", "scaffold.py"), INST, *meta.get("flags", []), timeout=900)
            if r.returncode: return rollback(s, meta, tr("upgrade.regen_failed", tail=tail(r)))
        nm = load(os.path.join(INST, "yonty-bot.json"), {})   # 没合进守则的模板改动
        put(rules_left=nm.get("rules_left") or [], rules_left_new=nm.get("rules_left_new") or [], rules_oversize=nm.get("rules_oversize") or "", harness_lists_dropped=nm.get("harness_lists_dropped") or [])
        t0 = time.time()
        restart(slug)
        if healthy(slug, ver, t0): return put(status="done")
        j = sh("journalctl", "--user", "-u", slug, "-n", "15", "-o", "cat", "--no-pager", "--since", f"@{int(t0)}")
        return rollback(s, meta, tr("upgrade.new_version_dead", tail=tail(j, 1500)))
    rollback(s, meta, s.get("detail") or tr("upgrade.interrupted"))

def rollback(s, meta, why):
    put(status="rolling_back", detail=why)
    restore(s.get("prev") or "")
    try:
        back = restore_state(s.get("from") or meta.get("version"), s.get("to"))
        if back: why += tr("upgrade.state_restored", items=('、' if lang() == 'zh' else ', ').join(back))
    except Exception as e: why += tr("upgrade.state_restore_failed", err=errtext(e))
    if s.get("old") and s.get("old") != s.get("new"): sh("git", "-C", meta["source"], "reset", "-q", "--hard", s["old"])
    t1 = time.time(); restart(meta["service"])
    ok = healthy(meta["service"], s.get("from") or meta.get("version"), t1)
    put(status="rolled_back", detail=why, recovered=bool(ok))

if __name__ == "__main__":
    s0 = load(F, {})
    try:
        if s0.get("status") in ("announce", "restarting", "rolling_back") and s0.get("token") and os.environ.get("FCB_UPGRADE_TOKEN") == s0["token"]:
            switch(s0, load(os.path.join(INST, "yonty-bot.json"), {}))   # 上次做到一半被杀，systemd 又拉起来：接着做
        else: main()
    except Exception as e:
        s1 = load(F, {})
        if s1.get("status") in ("announce", "restarting", "rolling_back") and os.path.exists(BACKUP):   # 已经动了实例：恢复
            rollback(s1, load(os.path.join(INST, "yonty-bot.json"), {}), tr("upgrade.error_restored", err=errtext(e)))
        else: put(status="failed", detail=errtext(e))
