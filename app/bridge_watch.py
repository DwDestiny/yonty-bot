"""后台定时看的事：升级、额度、卡住和等人的任务、飞书任务同步、投递和定时任务、复盘、发件箱。

Input:  bridge.py 加载时放进来的 br（bridge 的全局名字：配置、状态、别的函数），用到时现取
Output: 下面的函数；bridge.py 按 __all__ 把它们绑回自己，别处照旧用 bridge.名字
Pos:    bridge.py 拆出来的一块（#86）。只放代码不放状态：全局名字都写成 br.X，测试和别处改 bridge 的名字这里也看得到
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import hashlib, json, os, re, select, shutil, socket, subprocess, sys, time, uuid

br: object   # bridge.py 加载本模块前放进来
devices, retro, sch, tasks, team, updates = br.devices, br.retro, br.sch, br.tasks, br.team, br.updates   # bridge 里一次绑好、不再换的模块

__all__ = ["direct_out", "upgrade_request", "upgrade_launch", "upgrade_local", "upgrade_probe", "upgrade_probe_conn", "upgrade_cgroup_in_instance", "upgrade_service_slugs", "upgrade_report_text", "say_origin", "upgrading", "unit_alive", "idle_now", "quiet_now", "owner_say", "auto_upgrade", "updates_kick", "probation", "migrate_start", "migrate_late", "agents_running", "agents_pins", "agents_command", "startup_check", "install_leftover_notice", "agents_card", "agents_update", "upgrade_tick", "last_activity", "workflow_watch", "quota_check", "quota_top", "plan_watch", "quota_targets", "quota_stop", "quota_text", "quota_tick", "quota_command", "stuck_step", "wait_watch", "blocked_watch", "in_feishu_task", "plan_sync", "task_tick", "start_locked", "outbox_tick", "how_to_answer", "origin_gone", "owner_only", "asked_by", "not_sent", "tell_origin", "wecom_sent", "delivery_tick", "scope_tick", "v2_tick", "stall_tick", "retro_rows", "RetroNoAgent", "retro_agent_ask", "retro_ask", "retro_label", "retro_run", "retro_go", "retro_tick", "schedules_tick", "freeze_tick"]


def upgrade_report_text(up, text):
    """本机命令行发起的升级，进度和结果都带来源标签；聊天发起的不加。"""
    return tasks.tr("upgrade.cli_report", text=text) if (up or {}).get("source") == "cli" else text


def _prev_commit(prev):
    """升级记录里的 prev 是升级前 current 指的 release 名（releases/0081-a66f72b26e）：取最后一个“-”后面的提交号，只认 7 到 40 位十六进制；
    别的形状（取不到提交时 scaffold 起的 v<版本>、空、不是字符串）返回空串。"""
    if not isinstance(prev, str): return ""
    tail = prev.rstrip("/").rsplit("-", 1)[-1]
    return tail if re.fullmatch(r"[0-9a-f]{7,40}", tail) else ""


def _same_commit(a, b):
    """两个提交号是不是同一个：相等，或者一个长一个短、互为前缀。"""
    a, b = str(a or ""), str(b or "")
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def _up_label(up, side, meta, lang=None):
    """升级回执里一侧的版本显示（唯一显示函数在 i18n.version_label；比较和判断仍用 version、commit 原字段）。
    旧提交号：from_commit（新版升级单元写的）→ old_commit → 升级前 current 指的 release 名里的提交号（prev）→ 源码仓库升级前的提交（old）。
    后两条只在它跟新提交不是同一个时才用：有人先手动 git pull 过源码，old 就等于 new，写上去成了“从新版升到新版”，这时只写版本号。"""
    lang = lang or tasks.LANG
    up = up or {}
    if side == "from":
        ver = up.get("from")
        if not ver: return ""
        builds = up.get("from_builds") if "from_builds" in up else up.get("old_builds")
        commit = up.get("from_commit") if "from_commit" in up else up.get("old_commit")
        prev_c = _prev_commit(up.get("prev"))
        if not commit and not _same_commit(prev_c, up.get("new")): commit = prev_c
        if not commit and not _same_commit(up.get("old"), up.get("new")): commit = up.get("old") or ""
        return tasks.i18n.version_label(ver, builds, commit or "", lang)
    ver = up.get("to") or meta.get("version") or ""
    builds = up.get("to_builds") if "to_builds" in up else up.get("new_builds")
    commit = up.get("to_commit") if "to_commit" in up else up.get("new_commit")
    if not commit: commit = up.get("new") or up.get("commit") or ""
    if builds is None and ver and ver == (meta.get("version") or ""):
        mc = str(meta.get("commit") or "")
        if not commit or (mc and (mc.startswith(str(commit)) or str(commit).startswith(mc))):
            builds = meta.get("builds")
            commit = mc or commit
    return tasks.i18n.version_label(ver, builds, commit or "", lang)


def _up_text(up, meta, kind):
    """升级回执里“从哪升到哪”那一句，六种状态都走这里，不分新老记录。kind：announce（测试过了）、done（升好了）、attempted（没成或回滚了，本来要升到哪）、uptodate（已经是最新版，没动）。
    记录里没有旧值（老版本的升级单元写的）只写新的；没成而且还没走到知道目标版本那一步的，没有这一句。"""
    up = up or {}
    if kind == "attempted" and not up.get("to"): return ""
    if kind == "uptodate":
        return T('已经是最新版，没动：{0}。', _up_label(up, "to", meta) or tasks.i18n.version_label(meta, lang=tasks.LANG))
    old, new = _up_label(up, "from", meta), _up_label(up, "to", meta)
    return tasks.tr("upgrade." + kind + "_range", old=old, new=new) if old else tasks.tr("upgrade." + kind + "_new", new=new)


def upgrade_launch(ev, source="chat"):
    """写令牌并起同一个 systemd-run 升级单元。返回 (是否收下, 给人看的回执)；聊天和本机命令行共用这一段。"""
    up = br.load(br.UPGRADE_FILE, {})
    if up.get("status") and up["status"] not in br.UP_FINAL and time.time() - up.get("updated", up.get("requested", 0)) < 7 * 3600:
        return False, T('已经在升级了：{0}。', up.get('stage') or tasks.present.status_word('upgrade', up['status'], tasks.LANG))
    if not br.META.get("source") or not shutil.which("systemd-run"):
        return False, T('这台机器上没法自动升级（缺 yonty-bot.json 或 systemd），请回终端手动升级。')
    token, requested = uuid.uuid4().hex, time.time()
    o = {k: ev.get(k) for k in ("channel", "chat_id", "chat_type", "message_id", "sender_id")}
    br.save(br.UPGRADE_FILE, {"status": "queued", "token": token, "origin": o, "source": source, "from": br.META.get("version"), "requested": requested})
    br.save(br.UPGRADE_PROGRESS_FILE, {})
    env = [f"--setenv={k}={os.environ[k]}" for k in ("PATH", "HOME", "LANG", "USER") if k in os.environ]
    unit = f"{br.META.get('service', 'yonty')}-upgrade-{int(time.time())}"
    up = br.load(br.UPGRADE_FILE, {}); up["unit"] = unit; br.save(br.UPGRADE_FILE, up)
    r = subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unit}", "-p", "Restart=on-failure", "-p", "RestartSec=5",
                        f"--working-directory={br.ROOT}", f"--setenv=FCB_UPGRADE_TOKEN={token}", *env,
                        sys.executable, os.path.join(br.ROOT, "upgrade.py")], capture_output=True, text=True, timeout=30)
    if r.returncode:
        br.save(br.UPGRADE_FILE, {"status": "failed", "origin": o, "source": source, "requested": requested, "detail": (r.stdout + r.stderr)[-300:], "reported": True})
        br.log.error("upgrade launch failed: %s", (r.stdout + r.stderr)[-500:])
        return False, br.tasks.tr("upgrade.launch_failed", detail=clean_upgrade_detail((r.stdout + r.stderr).strip()[-300:]) or br.tasks.tr("upgrade.error_unknown"), version=tasks.i18n.version_label(br.META, lang=tasks.LANG))
    br.log.info("upgrade requested by owner, unit started")
    busy = [t for t in tasks.all_tasks() if t["status"] == "running"]
    text = (T('开始升级。现在是 {0}。拉代码、跑测试要几分钟，重启前和重启后都会告诉你。', tasks.i18n.version_label(br.META, lang=tasks.LANG))
            + (T('\n在跑的 {0} 个任务不受影响。', len(busy)) if busy and os.path.islink(os.path.join(br.ROOT, "current")) else T('\n有 {0} 个任务在跑，等它们跑完才重启。', len(busy)) if busy else ""))
    return True, br.upgrade_report_text({"source": source}, text)


def upgrade_request(ev):
    return br.upgrade_launch(ev)[1]


def upgrade_service_slugs():
    """本实例服务单元可能的 slug：现在配置里的、生成器写进元数据的，以及服务进程自己 cgroup 里真正在跑的那个。
    service_name 装好以后改过时，正在跑的还是旧单元；兜底认单元以最后一个 .service 组件为准，临时的升级单元不算服务单元。"""
    out = []
    def add(v):
        v = str(v or "")
        if v and v not in out: out.append(v)
    add(tasks.SLUG)
    add(br.META.get("service"))
    for line in tasks._cgroup(os.getpid()).splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3: continue
        units = re.findall(r"([^/]+)\.service(?=/|$)", parts[2])
        if units and not units[-1].startswith("user@") and not re.fullmatch(r".+-upgrade-\d+", units[-1]): add(units[-1])   # <slug>-upgrade-<时间> 是临时升级单元，不是服务正在跑的单元名
    return out


def upgrade_cgroup_in_instance(cg):
    """这段 cgroup 是不是落在本实例的服务、任务、定时或升级单元里。属主终端在登录会话或别的主机进程里，不在这棵 cgroup 下。"""
    rows = [line.split(":", 2)[2] for line in str(cg or "").splitlines() if len(line.split(":", 2)) == 3]
    for slug in br.upgrade_service_slugs():
        pat = re.compile(r"(?:^|/)" + re.escape(slug) + r"(?:-[^\n/]*)?\.service(?:/|$)")
        if any(pat.search(path) for path in rows): return True
    return False



def _upgrade_proc_chain(pid, limit=64):
    """accept 当场读 /proc：祖先链，以及链上每个 pid 当时的启动时间。读不到的进程不留启动时间，判定时按证据不全处理。"""
    ancestors, starts = [], {}
    st = tasks._stat(pid)
    if len(st) > 19: starts[pid] = st[19]
    for _ in range(limit):
        if len(st) <= 1: break
        pp = int(st[1])
        if pp <= 1: break
        st = tasks._stat(pp)
        if len(st) <= 19: break
        ancestors.append(pp)
        starts[pp] = st[19]
    return ancestors, starts


def upgrade_probe(pid):
    """accept 当场留下的来访进程 /proc 证据：pid 启动时间、cgroup、祖先链及各祖先启动时间。
    systemctl 和任务/会话身份判定都在这条连接自己的线程里做，不能让 accept 线程等用户级 systemd。"""
    facts = {"pid": pid, "start": "", "state": "", "cgroup": "", "ancestors": [], "starts": {}, "in_instance": False}
    if not pid: return facts
    st = tasks._stat(pid)
    if len(st) > 19: facts.update(start=st[19], state=st[0])
    facts["cgroup"] = tasks._cgroup(pid)
    facts["ancestors"], facts["starts"] = _upgrade_proc_chain(pid)
    facts["in_instance"] = br.upgrade_cgroup_in_instance(facts["cgroup"])
    return facts


def upgrade_probe_conn(conn):
    return br.upgrade_probe(br.peer_pid(conn))


def _upgrade_cgroup_known(cg):
    return any(len(line.split(":", 2)) == 3 for line in str(cg or "").splitlines())


def _upgrade_probe_reason(probe):
    """upgrade_probe 能不能证明它是实例属主的一个普通本机终端。sandbox 是确定在实例/bot 一侧；unknown 是证据不完整，失败关闭。"""
    if not probe or not probe.get("pid"): return "unknown"
    if not probe.get("start") or probe.get("state") in ("Z", "X") or not _upgrade_cgroup_known(probe.get("cgroup")): return "unknown"
    if probe.get("hit") or probe.get("me") or probe.get("box") or probe.get("in_instance"): return "sandbox"
    return ""


def _upgrade_pid_same(pid, probe):
    """办之前再核一次：pid 还在、启动时间和 accept 时相同（防 pid 复用），不是僵尸。"""
    st = tasks._stat(pid)
    return bool(st) and len(st) > 19 and st[19] == (probe or {}).get("start") and st[0] not in ("Z", "X")


def _upgrade_conn_open(conn):
    """对端还连着才算数。EOF/半关都按断开；没数据可读的 BlockingIOError/TimeoutError 是连接还开着。
    对端可以多塞几个字节再关：只偷看第一个字节会错以为还连着，所以把积压在前的数据读掉找 EOF；
    读 16 次还有数据不像一个等回执的正常客户端，也按断开。套接字本身的核对错误原样上抛，调用方把原因写进拒绝回执。"""
    for _ in range(16):
        ready, _w, _x = select.select([conn], [], [], 0)
        if not ready: return True
        try: data = conn.recv(65536, getattr(socket, "MSG_DONTWAIT", 0))
        except (BlockingIOError, TimeoutError): return True
        if not data: return False
    return False


def _upgrade_conn_open_or_reason(conn):
    """连接核对结果和核对异常原因；异常按认不出身份处理，但原因必须带到回执，不换成一个无话可说的 False。"""
    try: return _upgrade_conn_open(conn), ""
    except (OSError, ValueError) as e: return False, f"{type(e).__name__}: {e}"


def _upgrade_resolve(pid, probe, me=None):
    """在连接线程里按 accept 当场那份 /proc 快照判任务/会话身份；systemctl 只在这里等，不进 accept 线程。"""
    facts = dict(probe or {})
    facts["hit"], facts["sender"] = tasks.unit_sender(pid, facts)
    facts["me"] = me if me is not None else br.ident_of(pid, facts)
    facts["box"] = br.box_of(pid, facts)
    return facts


def upgrade_local(pid, me, probe=None, conn=None):
    """本机命令行的服务通道入口：认得出是实例属主的本机终端才放行。证据不全、进程已退、连接提前断开，一律失败关闭；
    任务单元校验不过、bot 会话、实例自己的 cgroup，一律按沙箱拒。"""
    try: owner_uid = os.stat(br.ROOT).st_uid
    except OSError: return {"err": tasks.tr("upgrade.cli_owner_only")}
    if not pid or os.getuid() != owner_uid: return {"err": tasks.tr("upgrade.cli_owner_only")}
    probe = dict(probe) if probe and probe.get("pid") == pid else br.upgrade_probe(pid)
    probe = _upgrade_resolve(pid, probe, me)
    reason, detail = _upgrade_probe_reason(probe), ""
    if not reason and conn is not None:
        open_, detail = _upgrade_conn_open_or_reason(conn)
        if not open_: reason = "unknown"
    if not reason and not _upgrade_pid_same(pid, probe): reason = "unknown"
    if not reason:
        cur = _upgrade_resolve(pid, br.upgrade_probe(pid), me)
        reason = "unknown" if cur.get("start") != probe.get("start") else _upgrade_probe_reason(cur)
    if not reason and conn is not None:
        open_, detail = _upgrade_conn_open_or_reason(conn)
        if not open_: reason = "unknown"
    if reason == "sandbox": return {"err": tasks.tr("upgrade.cli_sandbox")}
    if reason:
        text = tasks.tr("upgrade.cli_unknown")
        if detail: text += "\n" + tasks.tr("upgrade.cli_unknown_detail", detail=detail)
        return {"err": text}
    ev = dict(br.owner_origin(), sender_id=br.OWNER_OPEN_ID)
    ok, msg = br.upgrade_launch(ev, "cli")
    return {"ok": msg} if ok else {"err": msg}


def say_origin(o, text, key):
    """回升级请求来的地方，怎么发由那个渠道定：有原消息回原处；自动更新没有原消息，私聊主人。"""
    o = tasks.origin_place(o)
    return br.channels.of(o).say_origin(o, text, key)


def upgrading():
    """该先不开新任务：正在换版本的那一小段，或这次升级要等任务跑完。拉代码、跑测试时照常开。"""
    up = br.load(br.UPGRADE_FILE, {})
    return (up.get("status") in ("announce", "restarting", "rolling_back") or bool(up.get("waiting") and up.get("status") == "running")) and time.time() - up.get("updated", up.get("requested", 0)) < 7 * 3600


def unit_alive(unit):
    try: r = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired): return True
    return r.stdout.strip() in ("active", "activating", "reloading")


def idle_now():
    """自动更新只在没人用的时候：没有任务在跑、没有对话在跑、没有升级在做。"""
    with br.lock: busy = br.inflight
    up = br.load(br.UPGRADE_FILE, {})
    return not busy and not br.pending and not any(t["status"] == "running" for t in (tasks.live_tasks() if br.TASKS_ON else [])) \
        and (not up.get("status") or up["status"] in br.UP_FINAL)


def quiet_now():
    """没人在用：没有对话在跑、没有排队的事件、没有升级在做（idle_now 去掉任务那一项）。不算任务：Yonty Bot 自己的补丁版不在 wait_below 要求等任务的范围时，
    /upgrade 那条路自己处理在跑的任务，这样也算空闲（updates.tick 的 quiet）。"""
    with br.lock: busy = br.inflight
    up = br.load(br.UPGRADE_FILE, {})
    return not busy and not br.pending and (not up.get("status") or up["status"] in br.UP_FINAL)


def owner_say(text):
    """给主人发一条；False 是没发出去（没配渠道或发送失败），True/消息 ID/None 都算交给渠道了。"""
    c, r = br.owner_post(br.channels.owner_default(), text)
    return bool(c) and r is not False


def install_leftover_notice():
    """启动后给主人的第一条消息：实例里还留着上次被打断的换入日志。服务单元的 ExecStartPre 带 - ，没还原干净也不挡启动，
    所以这里读到残留日志就先说清：上次安装/升级没收尾、哪些文件可能是新旧混的、怎么办（跟 /status 是同一组行，第一行自己就是标题）。
    每次启动都说，不记“说过了”：日志还在就是还没收尾。返回发出去的话；没有残留日志或没发出去返回空串。"""
    lines = br.install_problem_lines_or_error()
    if not lines: return ""
    text = "\n".join(lines)
    return text if br.owner_say(text) else ""


def workflow_watch(force=False):
    """工作流读不了要直接到主人眼前：同一组问题只发一次；修好再坏才再发。"""
    now = time.time()
    if not force and now < br.WF_WATCH_NEXT[0]: return
    br.WF_WATCH_NEXT[0] = now + 60
    lines = br.workflow_problem_lines()
    fp = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest() if lines else ""
    st = br.load(br.WORKFLOW_ALERT_FILE, {})
    if lines and st.get("sent") != fp:
        if br.owner_say(T('工作流读不了，主负责人会按没有工作流正文干活。按下面改：\n') + "\n".join("· " + x for x in lines)):
            br.save(br.WORKFLOW_ALERT_FILE, {"sent": fp, "at": now})
    elif not lines and st.get("sent"):
        br.save(br.WORKFLOW_ALERT_FILE, {"sent": "", "at": now})


def auto_upgrade():
    ch = br.owner_channel(br.channels.owner_default())
    r = br.upgrade_request({"channel": ch, "chat_id": br.channels.get(ch).owner_session_chat() if ch else "", "chat_type": "p2p", "message_id": "", "sender_id": br.OWNER_OPEN_ID})
    br.owner_say(T('自动更新 ') + br.META.get("service", "") + T('。') + r)
    return r


def _updates_file_key(mod, memo):
    """一份更新状态文件的键。读不了不是按没变算：错误本身进键，下一拍仍按“状态不明”核对。"""
    try: st = os.stat(mod.F)
    except OSError as e: return ("error", "stat", type(e).__name__, str(e))
    key = (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    hit = memo.get(mod.F)
    if time.time() - st.st_mtime <= 2:   # 新鲜文件每次都按内容核对：stat 键正好撞上时不能信缓存
        try:
            with open(mod.F, "rb") as f: digest = hashlib.sha256(f.read()).hexdigest()
        except OSError as e: return ("error", "read", type(e).__name__, str(e))
        memo[mod.F] = (key, digest)
    elif hit and hit[0] == key: digest = hit[1]
    else: digest = ""
    return key + (digest,)


def _updates_files_key():
    """更新两份状态文件的键。没变的旧文件每轮只 stat；刚写过的两秒内读一份内容指纹并记住——小状态文件同尺寸快写正好复用 inode、时间落在同一格时，光靠 stat 会认不出来。"""
    return tuple(_updates_file_key(mod, br.UPD_FILES_MEMO) for mod in (updates, br.agent_updates))


def updates_kick():
    """查更新、装更新在单独线程里，不挡任务检查。本来就是一个分钟级节拍：状态没变时什么都不到点，不每 5 秒白起一个线程；
    状态文件变了（定时被拨回、开关改过、上一拍记下新版）不等这一分钟，到期检查照样跑。"""
    now = time.time()
    key = _updates_files_key()
    changed = key != br.UPD_FILES_KEY
    if (now - br.UPD_KICK < 60 and not changed) or tasks.quota_paused() or not br.upd_run.acquire(blocking=False): return
    br.UPD_KICK, br.UPD_FILES_KEY = now, key
    def go():
        try: updates.tick(dict(br.CFG.get("updates") or {}), br.META, br.idle_now, br.owner_say, br.auto_upgrade, decide=tasks.decide, quiet=br.quiet_now)
        except Exception: br.log.exception("updates tick failed")
        try: br.agent_updates.tick(dict(br.CFG.get("updates") or {}), tasks.T.get("agents"), br.owner_say, tasks.decide, running=br.agents_running, meta=br.META, lang=tasks.LANG)   # 底层 Agent 程序每天查一次、有新版自己换（S8）
        except Exception: br.log.exception("agent versions tick failed")
        finally:
            br.UPD_FILES_KEY = _updates_files_key()   # tick 自己记账造成的变化吃掉；别因为上一拍写了状态立刻白补一拍
            br.upd_run.release()
    return tasks.agents.bg_start("yb-bg-bridge-updates-tick", go)


def agents_running(name):
    """这家 Agent 名下在跑的任务编号：更新它之前要等这些跑完（S8）。"""
    return [tasks.ref(t) for t in tasks.live_tasks() if t["status"] == "running" and (t.get("agent") or "claude") == name] if br.TASKS_ON else []


def agents_pins():
    """还没结束的任务（等批、排队、在跑、等待）开工时记下的程序路径（任务记录的 prog）：这些任务后面每一轮还用那一份，
    清理旧版目录时跳过它们钉住的那一版（agent_updates.pinned_dirs），等任务结束了下一次清理再删。"""
    out = []
    for t in (tasks.all_tasks(strict=True) if br.TASKS_ON else []):   # strict：有一份任务记录读不出来就抛（task_pins 当“查不了”，一个目录都不删）
        pin = t.get("prog")
        if t.get("status") in tasks.ACTIVE + ("pending",) and isinstance(pin, dict) and isinstance(pin.get("path"), str) and pin["path"]: out.append(pin["path"])
    return out


def agents_command(text, owner):
    """/agents、/agents check|update 名字|resume 名字（S8）：bridge_commands 只放主人私聊进来；模块里对非主人的 update、resume、check 仍拒绝，卡片或别处调用也一样。
    /agents use 名字 是给新会话换缺省的主控：跟 /model 主控 一样先核对这家的规则文件装不装得下，装不下就不改。"""
    a = text.split()[1:]
    if owner and len(a) == 2 and a[0] == "use" and (name := tasks.agents.ALIAS.get(a[1].strip().lower(), "")) \
            and (refusal := br.rules_refusal(name, tasks.plabel("layer", "ctrl"), use=True)): return refusal
    return br.agent_updates.command(text, tasks.T.get("agents"), owner, br.agents_running, br.META, br.owner_say, tasks.decide, tasks_conf=tasks.T, lang=tasks.LANG)


def startup_check():
    """启动体检，私聊主人一次（同一句话不重复发），别等主人发话才发现：
    - 在用的主控（显式指定的那家，没有就是缺省那家）和用 agy 这类有字节上限的智能体的成员，规则文件装不装得下（字节只在 rules_size 算）；
    - 显式指定的主控、主人定的缺省智能体、在岗成员用的那家，现在能不能用（没装、没登录、暂停派活……）。
    装不下、不能用都不拦，也不悄悄换成别的智能体：那一轮开不了工时当场说清。这里说的“为什么、怎么办”跟当场说的是同一个来源
    （agents.refusal：没装给装法、没登录给登录命令）。"""
    A, tk, lines = tasks.agents, tasks._me(), []
    rt_ctrl = tasks.runtime("ctrl")
    name, eff = rt_ctrl["agent"], br.ctrl_effective()
    if name and not (info := A.profile(tk, name, probe=False, assume_model=rt_ctrl.get("model") or "")).get("usable"):   # 显式指定的主控现在不能用
        lines.append(tasks.tr("rules.startup_unusable", what=tasks.tr("rules.startup_what_ctrl", label=info.get("label") or name), why=A.refusal(info)))
    if not name:   # 没显式指定：看缺省那家选出来没有、是不是从主人定的那家降下来的
        d = eff.get("default") or {}
        if not eff.get("ok"): lines.append(tasks.tr("rules.startup_none", why=d.get("error") or ""))
        elif d.get("degraded"): lines.append(tasks.tr("rules.startup_degraded", label=A.AGENTS[d["agent"]].label, why=d.get("why") or ""))
    cur = (eff.get("runtime") or {}).get("agent") or "" if eff.get("ok") else ""
    if why := tasks.rules_fit(cur):
        lines.append(tasks.tr("rules.startup_ctrl", label=A.AGENTS[cur].label, why=why) + br.switch_hint(cur, to_owner=True))
    if (gw_missing := br.feishu_gateway_missing()) and (br.CHANNELS.get(br.channels.FEISHU) or {}).get("gateway_fallback") is not False:
        lines.append(tasks.tr("rules.startup_gateway_missing", missing=br.upg.deps_text(gw_missing)))   # 关掉退回的已经进系统依赖待办，不重复私聊两遍
    try: lines += br.feishu_multibot_warnings()
    except Exception: br.log.exception("%s multibot startup warnings failed", br.channels.FEISHU)
    for _, m in tasks.members.rows(tk, sort=True):
        agent = m.get("agent") or ""
        if m.get("status") != "active" or getattr(A.AGENTS.get(agent), "builtin", False): continue   # 只跳过内置的那家（它声明了 builtin = True）：它是底座，上面“没有一家能当主控”已经说到它
        what = tasks.tr("rules.startup_what_member", name=tasks.members.display(m), label=A.AGENTS[agent].label)   # 给人看写名字
        if not (info := A.profile(tk, agent, probe=False, assume_model=m.get("model") or "")).get("usable"):
            lines.append(tasks.tr("rules.startup_unusable", what=what, why=A.refusal(info)))
        elif why := tasks.rules_fit(agent, tasks.members.rules_input(tk, m)):
            lines.append(tasks.tr("rules.startup_member", name=m["name"], label=A.AGENTS[agent].label, why=why))
    if not lines: return
    fp = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    if br.load(br.RULES_ALERT_FILE, {}).get("told") == fp: return
    if br.owner_say(tasks.tr("rules.startup_head") + "\n" + "\n".join(lines)): br.save(br.RULES_ALERT_FILE, {"told": fp, "at": time.time()})


def agents_card():
    """飞书“Agent 程序”卡片用的数据：每家 {name, label, text, button}，button 非空才画“更新”按钮（S8 留给卡片的入口）。"""
    return br.agent_updates.card_rows(tasks.T.get("agents"))


def agents_update(name):
    """卡片的“更新”按钮：调用前由卡片回调确认点的人是主人。返回 (开始了没有, 回话)。"""
    return br.agent_updates.request_update(name, tasks.T.get("agents"), br.agents_running, br.META, br.owner_say, tasks.decide)


def probation():
    """升级单元正等着看新服务起不起得来（起不来它就换回旧版本）。这一小段里不做改状态的迁移：
    4.2.3 升 5.0 这一跳跑的是旧的 upgrade.py，回滚时不会还原 state/backup-5.0/，所以迁移等升级坐稳了再做，回滚时状态没动过。"""
    up = br.load(br.UPGRADE_FILE, {})
    return up.get("status") == "restarting" and time.time() - up.get("updated", up.get("requested", 0)) < 600


def _migrate(steps):
    for step, what in steps:
        try:
            did = step(tasks._me())
            if did: br.log.info("%s: %s", what, T('；').join(did))
        except Exception: br.log.exception("%s failed", what)


def projects_align_start(tk):
    """服务启动时的多仓库对齐；群绑定的内存表跟着 state 文件一起改。"""
    def bindings(changes):
        for chat, proj in (changes or {}).items():
            if proj is None: br.bindings.pop(chat, None)
            else: br.bindings[chat] = proj
    ch = br.channels.owner_default()
    hooks = {"binding_update": bindings, "notify": lambda txt: br.owner_post(ch, txt, "project-align-" + str(abs(hash(txt)))[:10])}
    return tasks._mod("projects").align(tk, hooks)


def migrate_start():
    """服务起来时做的迁移。4.0 的（定时任务建成成员）照做；5.0 的（定主负责人、改成员的上级）在升级的观察期里先不做，由 migrate_late 补。
    成员的重名（退回上一版、它又建了同名的成员，再升级）每次起来都理一遍：没有重名不写文件，不用等观察期。"""
    _migrate([(projects_align_start, "projects align")])   # 对齐排在所有会写 projects.json 的迁移前面：migrate5 看见的还是合并后的世界
    _migrate([(tasks.members.migrate, "members migrate"), (tasks.members.settle, "members settle")])
    if br.probation(): br.log.info("members migrate5: 升级还在观察期，等坐稳了再迁移")
    else: _migrate([(tasks.members.migrate5, "members migrate5"), (tasks.members.settle, "members settle")])


def migrate_late():
    """每分钟看一眼：旧项目停工迁移有未完成项就补跑；5.0 的迁移还没做、升级已经坐稳，就补上。"""
    if not br.TASKS_ON: return
    try: team.migrate_legacy_held(tasks._me())
    except Exception: br.log.exception("legacy held migration failed")
    if br.probation() or tasks.members.load(tasks._me()).get("migrated5"): return
    _migrate([(projects_align_start, "projects align"), (tasks.members.migrate5, "members migrate5")])


def clean_upgrade_detail(text):
    s = str(text or "")
    cls = r"(?:[A-Za-z_][\w.]*?)?(?:Error|Exception|Warning|TimeoutExpired|StopAsyncIteration|StopIteration|KeyboardInterrupt|SystemExit|GeneratorExit)"
    s = re.sub(r"\b" + cls + r"\b", tasks.tr("upgrade.error_internal"), s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()

def perms_cross_harness(limit=50):
    """已批项目外权限的成员（项目外读、MCP、设备、动作任一项批过）的展示名，按名字排，返回 (名单, 读不了的原因)。
    批准记录里的 agent 从此只是审计：这些权限换智能体后照用。成员表读不出来时名单是空的、原因写明是什么错：升级回执据此说“列不出来”，不悄悄省略。"""
    try:
        rows = tasks.members.rows(tasks._me(), strict=True)
    except Exception as e:
        br.log.exception("perms_cross_harness: members unreadable")
        return [], f"{type(e).__name__}: {e}"
    out = [tasks.members.display(m) for _key, m in rows if isinstance(m, dict) and not tasks.members._empty(m.get("approved") or {})]
    return sorted(out)[:limit], ""


CROSS_HARNESS_VER = (5, 4, 1)   # 已批项目外权限从这一版起跨 harness 有效


def cross_harness_applies(ver):
    """这次升级是不是从跨 harness 生效以前（5.4.1 之前）升上来的：升级回执里那条说明只发给这种情况。
    旧版本读不出来（很老的记录、不是版本号）照发。比版本用 upgrade.ver_tuple，跟升级单元“低于哪版要等任务”是同一个函数。"""
    try: return br.upg.ver_tuple(ver) < CROSS_HARNESS_VER
    except Exception: return True


def _save_upgrade_progress(up, **kw):
    """进度回报自己的键写单独文件：升级单元同时整份写 upgrade.json，服务不再读改写它，两个写入者不会互相盖。"""
    cur = br.load(br.UPGRADE_PROGRESS_FILE, {})
    cur.update(kw)
    br.save(br.UPGRADE_PROGRESS_FILE, cur)
    up.update(kw)


def upgrade_progress_report(up, o):
    """升级单元写 stage/progress，服务按这条链回报：新阶段立刻说；一分钟内多次变化只留最新一句；同一步 5 分钟没进展主动说还在等什么。"""
    st = up.get("status")
    if st in br.UP_FINAL or st == "announce" or not up.get("stage"): return
    now = time.time()
    stage, progress = str(up.get("stage") or ""), str(up.get("progress") or "")
    sig, shown = stage + "|" + progress, (" " + progress) if progress else ""
    prog = br.load(br.UPGRADE_PROGRESS_FILE, {})
    kw = {}
    if sig != prog.get("progress_sig"):
        kw.update(progress_sig=sig, progress_at=now, progress_pending=True)
    sent_at = float(prog.get("progress_sent") or 0)
    if kw.get("progress_pending", prog.get("progress_pending")) and now - sent_at >= 60:
        br.say_origin(o, br.upgrade_report_text(up, tasks.tr("upgrade.progress", stage=stage, progress=shown)), "upp" + str(int(up.get("requested", 0)))[-6:] + str(int(now // 60)))
        kw.update(progress_pending=False, progress_sent=now)
    elif not kw.get("progress_pending", prog.get("progress_pending")) and now - float(prog.get("progress_at") or now) > 300 and now - float(prog.get("progress_wait_sent") or 0) > 300:
        br.say_origin(o, br.upgrade_report_text(up, tasks.tr("upgrade.progress_waiting", stage=stage, progress=shown)), "upw" + str(int(up.get("requested", 0)))[-6:] + str(int(now // 300)))
        kw["progress_wait_sent"] = now
    if kw: _save_upgrade_progress(up, **kw)


def upgrade_tick():
    try: br.migrate_late()
    except Exception: br.log.exception("migrate_late failed")
    up = br.load(br.UPGRADE_FILE, {})
    st, o = up.get("status"), up.get("origin") or {}
    if not st or not o or up.get("reported"): return
    if st not in br.UP_FINAL and up.get("unit") and time.time() - up.get("updated", up.get("requested", 0)) > 120 and not br.unit_alive(up["unit"]):
        # 升级单元没了（机器重启、被停）：换到一半的，磁盘上是新版就当换好，否则按失败记，不一直挡着开任务
        now_ = br.load(os.path.join(br.ROOT, "yonty-bot.json"), {})
        up.update(status="done" if up.get("to") and br.META.get("version") == up["to"] == now_.get("version") else "failed", detail=T('升级中途断了（升级单元没了）。'), updated=time.time())
        br.save(br.UPGRADE_FILE, up); st = up["status"]
    if st not in br.UP_FINAL: upgrade_progress_report(up, o)
    if st == "announce" and not up.get("announced"):
        with br.lock: busy = br.inflight
        if busy and time.time() - up.get("updated", 0) < 600: return   # 有对话在跑：等它说完再重启，最多等 10 分钟
        br.say_origin(o, br.upgrade_report_text(up, _up_text(up, br.META, "announce") + (T('\n还有对话没跑完，重启后接着说。') if busy else "")), "upa")
        up["announced"] = True; br.save(br.UPGRADE_FILE, up); return
    if st not in br.UP_FINAL: return
    if st == "done":
        text = _up_text(up, br.META, "done")
        left = up.get("rules_left") or []
        # 没合进的守则基线不前移，下次升级还会列出同一批：回执只报这一次新出现的，以前报过的不再重复；全量留在生成记录里，/status 里数一行。
        # 第一次带这条的升级跑的是旧 upgrade.py，记录里没有 rules_left_new：新服务起来后看生成记录（scaffold 写的）；那里也没有就都当新的
        fresh = [x for x in (up["rules_left_new"] if "rules_left_new" in up else br.META.get("rules_left_new") if "rules_left_new" in br.META else left) if x in left]
        if fresh:
            text += "\n" + tasks.tr("upgrade.rules_left_new", n=len(fresh), items="\n".join(f"- {x}" for x in fresh[:5])) \
                    + (tasks.tr("upgrade.rules_left_old", n=len(left) - len(fresh)) if len(left) > len(fresh) else "")
        elif left:
            if up.get("rules_changed"): text += "\n" + tasks.tr("upgrade.rules_merged_with_left", n=len(left))
        elif up.get("rules_changed"): text += "\n" + tasks.tr("upgrade.rules_merged")
        # 4.2.3 升 5.0 这一跳跑的是升级前装好的旧 upgrade.py，记录里没有 rules_oversize 这个键：新服务起来后自己再算一遍
        over = up["rules_oversize"] if "rules_oversize" in up else tasks.rules_overrun()
        if over: text += "\n" + over
        # 同理，第一次带这条的升级跑的是旧 upgrade.py，记录里没有 harness_lists_dropped：新服务起来后看生成记录（scaffold 删了键就记在那儿）
        dropped = up["harness_lists_dropped"] if "harness_lists_dropped" in up else (br.META.get("harness_lists_dropped") or [])
        if dropped: text += "\n" + tasks.tr("upgrade.harness_lists_dropped", keys=("、" if tasks.LANG == "zh" else ", ").join(dropped))
        # P1b MR5：批准不再按智能体失效，升级回执明说这是一次有意的放宽，并列出相关成员，主人能逐个收回。
        # 这是 5.4.1 那一次的一次性说明：只发给从 5.4.1 以前升上来的（旧版本读不出来的老记录照发），以后每次升级不再重复，也不去读成员表
        if cross_harness_applies(up.get("from")):
            cross, cross_why = perms_cross_harness()
            if cross: text += "\n" + tasks.tr("upgrade.perms_cross_harness", members=("、" if tasks.LANG == "zh" else ", ").join(cross))
            elif cross_why: text += "\n" + tasks.tr("upgrade.perms_cross_harness_unknown", why=clean_upgrade_detail(cross_why))
    elif st == "uptodate": text = _up_text(up, br.META, "uptodate")
    elif st == "rolled_back":
        recovered = up.get("recovered")
        if recovered is None:
            detail0 = str(up.get("detail") or "").lower()
            markers = [tasks.i18n.tr(lang, "upgrade.rollback_down_legacy").lower() for lang in tasks.i18n.LANGS]
            recovered = not any(m in detail0 for m in markers)
        key = "upgrade.rolledback_ok" if recovered else "upgrade.rolledback_bad"
        text = br.tasks.tr(key, version=tasks.i18n.version_label(br.META, lang=tasks.LANG), detail=clean_upgrade_detail(up.get("detail")) or br.tasks.tr("upgrade.error_unknown"))
    else: text = br.tasks.tr("upgrade.failed_current", version=tasks.i18n.version_label(br.META, lang=tasks.LANG), detail=clean_upgrade_detail(up.get("detail")) or br.tasks.tr("upgrade.error_unknown"))
    if st in ("rolled_back", "failed"):
        went = _up_text(up, br.META, "attempted")
        if went: text += "\n" + went
    flaky = up.get("flaky_tests") or []
    if flaky: text += "\n" + tasks.tr("upgrade.flaky_tests", files=("、" if tasks.LANG == "zh" else ", ").join(flaky))
    br.say_origin(o, br.upgrade_report_text(up, text), "up" + st[:2] + str(int(up.get("requested", 0)))[-6:])
    up["reported"] = True; up.pop("token", None); br.save(br.UPGRADE_FILE, up)
    if st == "done" and not up.get("agents_probed"):   # 升完、新服务起来了：对在用的各家 Agent 程序跑一遍适配自测（只报告，不换、不暂停）
        up["agents_probed"] = True; br.save(br.UPGRADE_FILE, up)
        after_lbl = _up_label(up, "to", br.META)
        tasks.agents.bg_start("yb-bg-agents-after-upgrade", lambda: br.agent_updates.after_upgrade(tasks.T.get("agents"), after_lbl, br.owner_say, tasks.decide, lang=tasks.LANG))


def last_activity(t):
    """任务最近一次动静：开这一轮、调工具、Claude 输出了东西（stream.log 变了）、进程在吃 CPU（长时间编译、跑测试）。"""
    mt = tasks.stream_mtime(t["id"])
    now, v = time.time(), tasks.cpu_ns(t)
    if v is not None:
        c = br.cpu_seen.setdefault(t["id"], [v, now, now])   # 刚开始看（含 bridge 重启后）先当它在忙，看满 5 分钟再判
        if now - c[1] >= 300:   # 每 5 分钟看一次：平均占用超过 5% 个核就算在干活
            if (v - c[0]) / 1e9 / (now - c[1]) > 0.05: c[2] = now
            c[0], c[1] = v, now
        mt = max(mt, c[2])
    return max(t.get("launched") or 0, t.get("last_tool_at") or 0, t.get("thawed") or 0, mt)   # 刚解冻的从解冻算


def quota_check(now):
    """订阅额度用得快：私聊提醒主人（5 小时快满了一次，5 小时用得太快每涨两成一次，7 天窗口每涨一成一次）。真要停由 quota_tick 管，停了就不再提醒。"""
    if now - br.quota_last[0] < 300 or tasks.quota_paused(): return
    br.quota_last[0] = now
    sent = br.load(br.QUOTA_SENT, {})
    for k, u, reset, why in tasks.quota_alerts():
        key = f"{k}:{round(reset / 600)}:{int(u * 5 + 1e-9)}" if k == "five_hour_pace" else f"{k}:{reset}" + ("" if k == "five_hour" else f":{int(u * 10)}")
        if key in sent: continue
        run = [t for t in tasks.live_tasks() if t["status"] == "running"]
        lines = [T('额度提醒：{0}，{1}后刷新。', why, tasks.left_text(max(0, reset - now)))]
        if run: lines += [T('活先照常干，剩 {0}% 时自动暂停。在跑的：', round((1 - float(tasks.T.get('quota_pause', 0.95))) * 100)) if tasks.T.get("quota_pause", 0.95) else T('活照常干。在跑的：')] + [T('· {0} {1}（已用 {2}）', tasks.ref(t), br.short(t['title']), t.get('cost') or 0) for t in run] + [T('要省着用：{0}/stop 短名#N{1} 停工一个，或 {2}/task cancel 短名#N{3} 取消一个', br.BT, br.BT, br.BT, br.BT)]
        if k != "seven_day" and (top := br.quota_top(reset - tasks.WINDOW_S["five_hour"])): lines.insert(1, top)
        br.owner_dm(br.channels.owner_default(), "\n".join(lines))
        sent[key] = now
        br.save(br.QUOTA_SENT, dict(list(sent.items())[-50:]))


def quota_top(since):
    """这段时间里花得最多的几个任务，没有就是空串。一轮跑完才入账。"""
    top = sorted(((v, t) for i, v in tasks.spent_since(since).items() if v >= 0.5 for t in [tasks.load(i)] if t), key=lambda x: -x[0])[:5]
    return T('这个窗口里花得最多的（一轮跑完才入账，美元当量）：') + T('、').join(f"{tasks.ref(t)} {v:.1f}" for v, t in top) if top else ""


def plan_watch(now):
    """方案花超了：私聊提醒主人，到预警线的 1、1.5、2、3 倍……各一次。只提醒，不停活（2026-11-25 主人定：方案预算不做硬限制）。
    预警线是方案里写的“预算: N”，没写用 quota_alert.plan_usd（0 就不提醒）。升级后第一次只记下现状，不补发。"""
    if now - br.plan_watched[0] < 300: return
    br.plan_watched[0] = now
    first, sent, by = not os.path.exists(br.PLAN_SENT), br.load(br.PLAN_SENT, {}), {}
    for t in tasks.indexed_tasks():
        if t.get("plan") and t.get("project"): by.setdefault((t["project"], t["plan"]), []).append(t)
    new = dict(sent)
    for (proj, name), ts in by.items():
        live = [t for t in ts if t["status"] in tasks.ACTIVE]
        said = (team.plan_of(proj, name) or {}).get("budget")
        base = (tasks.T.get("quota_alert") or {}).get("plan_usd", 30)
        line = min(said, 2 * base) if said and base else said or base   # 预算是上级写的，写多高都不能把提醒调没
        if not live or not line: continue
        cost = sum(t.get("cost") or 0 for t in ts)
        step, key = max([s for s in br.PLAN_STEPS if cost >= s * line], default=0), f"{proj}/{name}"
        if step <= (sent.get(key) or 0): continue
        if not first:
            top = T('、').join(f"{tasks.ref(t)} {t.get('cost') or 0:.1f}" for t in sorted(ts, key=lambda t: -(t.get("cost") or 0))[:3])
            br.owner_dm(br.channels.owner_default(), T('花费提醒：{0} 的方案“{1}”已花 {2}（美元当量，只算任务），超过{3} {4}', proj, name, f"{cost:.1f}", T('估的') if said == line else T('预警线'), f"{line:g}") + (T(' 的 {0} 倍', f"{step:g}") if step > 1 else "")
                     + T('。花得最多：{0}。还有 {1} 个没完：{2}。\n只提醒，不会停；要停工发 {3}/stop 短名#N{4}。', top, len(live), T('、').join(tasks.ref(t) for t in live[:8]), br.BT, br.BT))
        new[key] = step
    if first or new != sent: br.save(br.PLAN_SENT, dict(list(new.items())[-200:]))


def quota_targets():
    """暂停着、要用 Claude 的任务：(退回排队的, 能换给别的智能体的)。"""
    ts = [t for t in tasks.live_tasks() if t["status"] == "approved" and tasks.agent_of(t).name == "claude" and not tasks.is_held(t) and t.get("exec") != "cloud"]
    return [t for t in ts if t.get("quota_hold")], [t for t in ts if not tasks.agents.movable(tasks._me(), t)]


def quota_stop(now):
    """在跑的 Claude 任务退回排队。正在跑验证命令的不停：验证不花额度，跑完要返工时它自己会停。"""
    for t in tasks.live_tasks():
        if t["status"] != "running" or t.get("exec") == "cloud" or t.get("gate") or tasks.agent_of(t).name != "claude": continue
        if not tasks.quota_park(t["id"], **({"started": None} if t.get("schedule") else {})): continue   # 定时运行的总时长从恢复后重新算
        tasks.decide(T('额度暂停'), task=tasks.ref(t), why=T('额度不够，退回排队'))
        def go(t=t):
            if t.get("frozen"): tasks._freezer(t, False); tasks.update(t["id"], _touch=False, frozen=None, frozen_why="")
            tasks.stop(t)
        tasks.agents.bg_start(f"yb-bg-quota-stop-{t['id']}", go)


def quota_text(p, now):
    end, names = p["until"], T('、').join(br.QUOTA_NAME.get(k, k) for k in p["keys"])
    parked, mov = br.quota_targets()
    cloud = [t for t in tasks.live_tasks() if t["status"] == "running" and t.get("exec") == "cloud"]
    out = [T('Claude {0}额度', names) + (T('用完了') if p.get("out") else T('只剩 {0}%', max(0, round((1 - p['used']) * 100)))) + T('，任务都暂停了，{0} 恢复（还有 {1}）。', tasks.tzfmt('%m-%d %H:%M', end), tasks.left_text(max(0, end - now)))]
    if parked: out.append(T('停下 {0} 个：', len(parked)) + T('、').join(f"{tasks.ref(t)} {br.short(t['title'], 14)}" for t in parked[:10]) + (T(' 等') if len(parked) > 10 else ""))
    if cloud: out.append(T('云端的 {0} 个停不了，照跑：', len(cloud)) + T('、').join(tasks.ref(t) for t in cloud))
    if mov:
        out.append(T('要换 ZCode 接着干吗？能换的 {0} 个：', len(mov)) + T('、').join(f"{tasks.ref(t)} {br.short(t['title'], 14)}" for t in mov))
        out.append(T('全换回“换 ZCode”，只换一个发 {0}/quota zcode {1}{2}。不换不用回，到点自动接着干。', br.BT, tasks.ref(mov[0]), br.BT))
    else: out.append(T('这些任务没有能换给别的智能体的，到点自动接着干，不用回。'))
    if not p.get("out"): out.append(T('要把剩下的额度用完，发 {0}/quota go{1}。', br.BT, br.BT))
    return "\n".join(out)


def quota_tick(now):
    """额度剩得不够（tasks.quota_pause）或已经用完：暂停要用 Claude 的任务和自动轮次，只问主人一次；刷新后自动接着干。"""
    p = br.load(tasks.PAUSE, {})
    over = tasks.quota_over(now=now, on=p.get("keys") or () if p.get("on") else ())
    go = p.get("go") or {}
    need = [x for x in over if x[2] or abs((go.get(x[0]) or 0) - x[1]) > 600]
    if need:
        until, keys, out = max(x[1] for x in need), sorted(x[0] for x in need), any(x[2] for x in need)
        new = not p.get("on")
        if new: p, br.quota_try[0] = {"on": True, "since": now, "go": go, "told": False}, 0
        elif until - (p.get("until") or 0) > 600: p["told"] = False   # 又有一个更晚恢复的窗口不够了：再说一次
        was = dict(p)
        p.update(until=until, keys=keys, out=out, used=max(x[3] for x in need))
        if new or p != was: br.save(tasks.PAUSE, p)   # 先落盘再停：任务自己看得到，不会又开一轮
        if new: br.log.info("quota pause: %s until %s", keys, until)
        br.quota_stop(now)
        if not p["told"] and now - br.quota_try[0] > 30:
            br.quota_try[0] = now
            if br.owner_say(br.quota_text(p, now)): p["told"] = True; br.save(tasks.PAUSE, p)
    elif p.get("on"):
        br.save(tasks.PAUSE, {"on": False, "go": go})
        back = br.quota_targets()[0]
        for t in back: tasks.update(t["id"], _touch=False, wait_why="")
        with br.lock: msgs = list(br.quota_queue); br.quota_queue.clear()
        for k, ev in msgs: br.enqueue(k, ev)
        br.log.info("quota resume: %s tasks, %s messages", len(back), len(msgs))
        if p.get("told"): br.owner_say(T('额度恢复了') + (T('，{0} 个任务自动接着干：', len(back)) + T('、').join(tasks.ref(t) for t in back) if back else T('，没有停着的任务')) + T('。'))
    elif br.quota_queue:
        with br.lock: msgs = list(br.quota_queue); br.quota_queue.clear()
        for k, ev in msgs: br.enqueue(k, ev)


def quota_command(ev, text):
    """/quota 和暂停时主人的回答：服务自己办，不花额度。不是就返回 None。"""
    sreg = tasks._mod("slash_registry")
    quota_tok = sreg.token(sreg.COMMAND_REGISTRY["quota"], tasks.present.approval_cmd)
    m, p = re.match(r"^" + re.escape(quota_tok) + r"(?:\s+(.+))?$", text, re.S), tasks.quota_paused()
    arg = (m.group(1) or "").strip() if m else None
    if not m:
        if not p or not br.is_owner(ev) or ev.get("chat_type") != "p2p": return None
        if re.match(r"^(?:(?:都|全)?(?:换|换成|改用|用)|(?:switch|change|move)(?:\s+(?:all|everything))?\s+(?:to|over\s+to)?)\s*zcode[吧了。.!！]*$", text, re.I): arg = "zcode"
        elif re.match(r"^(?:不换|不用换|先不换|等恢复|no\s*,?\s*(?:don'?t\s+)?(?:switch|change)|keep\s+(?:it|current)|wait)[吧了。.!！.]*$", text, re.I): return T('好，不换。{0} 恢复后自动接着干。', tasks.tzfmt('%m-%d %H:%M', p['until']))
        else: return None
    if not br.is_owner(ev): return br.owner_refusal("/quota")
    if ev.get("chat_type") != "p2p": return T('请在私聊里发。')
    if not arg: return br.quota_text(p, time.time()) if p else (tasks.quota_text() or T('额度：还没有数据。'))
    if arg == "go":
        if not p: return T('现在没有因为额度暂停。')
        if p.get("out"): return T('额度已经用完，接不了。{0} 恢复后自动接着干。', tasks.tzfmt('%m-%d %H:%M', p['until']))
        br.save(tasks.PAUSE, {"on": False, "go": dict(p.get("go") or {}, **{x[0]: x[1] for x in tasks.quota_over(on=p["keys"])})})
        return T('好，接着干，用完了再停。')
    w = arg.split()
    if w[0].lower() not in ("zcode", "glm"): return T('用法：/quota 看状态；/quota zcode [短名#N] 换 ZCode；/quota go 把剩下的用完')
    if not p: return T('现在没有因为额度暂停，不用换。')
    mov = br.quota_targets()[1]
    if len(w) > 1:
        pick = []
        for x in w[1:]:
            t, cands = tasks.resolve(x, tasks.all_tasks())
            if not t: return br.ambiguous(x, cands)
            pick.append(t)
    else: pick = mov
    if not pick: return T('没有能换的任务。')
    ok, bad = [], []
    for t in pick:
        try: why = tasks.to_agent(t["id"])
        except Exception:
            br.log.exception("switch agent failed")
            why = tasks.tr("error.internal_short")
        (bad if why else ok).append(tasks.ref(t) + (T('（{0}）', why) if why else ""))
    return "\n".join(([T('换好了，ZCode 接着干：') + T('、').join(ok) + T('。它的结果等额度恢复后由主负责人收。')] if ok else []) + ([tasks.tr("quota.switch_failed", bad=T('、').join(bad), next=tasks.tr("quota.switch_next"))] if bad else []))


def stuck_step(t, now):
    """进程还在，但很久没有任何动作：先叫它的上级看，再升一级，一直没人处置才停。"""
    s, n, idle = t.get("stuck") or {}, t["id"], int((now - br.last_activity(t)) / 60)
    if now < (s.get("until") or 0): return
    def ask(kind, **kv):
        tasks.update(n, _touch=False, stuck=dict({"asked": now}, **kv))
        tasks.event(n, kind, T('{0} 分钟没有任何动作（没调工具、没输出、CPU 没动），多半卡住了，没停，等你处置。最近一次工具：{1}。重跑会停掉这一轮，同一个会话接着干。', idle, t.get('last_tool') or '没有'))
    if not s.get("asked"): ask("overdue")
    elif not s.get("level2") and now - s["asked"] > tasks.gate.ASK_MIN * 60: ask("overdue2", asked=s["asked"], level2=True)
    elif now - s["asked"] > tasks.gate.HARD_MIN * 60:
        tasks.stop(t); tasks.update(n, status="failed", stuck=None)
        tasks.event(n, "failed", T('结论：BLOCKED（{0} 分钟没有任何动作，叫了人没人处置，已停）。分支和会话都留着，可以接着干。', idle))


def wait_watch(t, now):
    """等上级答复的任务：15 分钟没动静催一次上级，30 分钟还没有就告诉派活人一次。已经在等人的不催。"""
    n, since = t["id"], t.get("waiting_since") or now
    if not t.get("v2") or tasks.is_held(t) or t.get("hold") or t.get("checkpoint") or now - since < br.NUDGE_S or (t.get("nudged") or 0) >= 2: return
    if len(tasks.events(n)) > (t.get("posted") or 0): return   # 提问还排着没处理
    if any((r["from"].get("task") == n or r.get("about") == n) and r.get("ts", 0) >= since - 60 and (r.get("need") or r["kind"] == "问题") for r in tasks.dl.load(tasks._me())): return
    if not t.get("nudged"):
        tasks.update(n, _touch=False, nudged=1)
        tasks.event(n, "nudge", T('它等答复 {0} 分钟了，还没人回。', int((now - since) // 60))); return
    if now - since < br.TELL_S: return
    tasks.update(n, _touch=False, nudged=2)
    q = [e for e in tasks.events(n) if e["kind"] == "question"]
    br.task_say(t, T('{0} 等答复 {1} 分钟了，上级没定下来：{2}\n', tasks.ref(t), int((now - since) // 60), t['title']) + (T('问的是：{0}\n', br.short(q[-1]['text'], 300)) if q else "") + T('你来定就回 {0}{1} 你的意见{2}', br.BT, tasks.ref(t), br.BT), f"t{n}wait{int(since)}")


def blocked_watch(t, pool):
    """上游失败、取消了还在干等：叫上级定，同一个上游只叫一次（等它的几个任务合成一条）。"""
    tk = tasks._me()
    new = [b for b in team.blockers(tk, t, pool) if b[0] not in (t.get("blocked_seen") or [])]
    if not new: return
    also = []
    for x in pool:
        if x["id"] == t["id"] or x["status"] != "approved" or not x.get("plan") or x.get("project") != t.get("project"): continue
        hit = {b[0] for b in team.blockers(tk, x, pool)} & {b[0] for b in new}
        if hit: also.append(tasks.ref(x)); tasks.update(x["id"], _touch=False, blocked_seen=sorted(set(x.get("blocked_seen") or []) | hit))
    tasks.update(t["id"], _touch=False, blocked_seen=sorted(set(t.get("blocked_seen") or []) | {b[0] for b in new}))
    tasks.event(t["id"], "blocked", T('在等的上游没成：\n') + "\n".join("· " + b[2] for b in new) + (T('\n一起等着的还有：{0}', T('、').join(also)) if also else ""))


def in_feishu_task(t):
    """这个任务的开工、进展已经在飞书任务里（会话侧栏看得到）：不再另发消息。同步没开、没权限、出错时照旧发。"""
    return bool(br.FT and br.FT.covers() and not t.get("schedule") and br.channels.has_ext(t.get("origin"), "task_sync") and br.owner_dm_task(t))


def plan_sync(now):
    """方案小任务的变更（开工、进展、完成、失败、等答复、停了）由服务直接发到主人私聊，不走模型；同一个私聊 20 秒合一条。飞书任务里有的不重复发。"""
    groups, every = {}, tasks.round_tasks()
    for t in every:
        if not t.get("plan") or t.get("schedule") or not br.owner_dm_task(t): continue
        evs = tasks.events(t["id"])
        sig, seen = f"{t['status']}-{t.get('turn') or 0}", t.get("dm_seen")
        if seen is None:
            seen = {"sig": sig, "n": len(evs)} if t["created"] < br.BOOT else {"sig": "", "n": 0}   # 升级前就有的不补发
            tasks.update(t["id"], _touch=False, dm_seen=seen)
        n, st, lines = tasks.ref(t), t["status"], []
        for e in evs[seen["n"]:]:
            if e["kind"] == "progress": lines.append(T('{0} 进展：{1}', n, br.short(e['text'], 150)))
        if sig != seen["sig"] and not (st == "running" and t.get("quota_turn") == t.get("turn")) and st in ("running", "waiting", "done", "failed", "lost", "cancelled"):
            mates = [x for x in tasks.plan_pool(t.get("project"), t["plan"]) if x["status"] not in team.DEAD]
            word = {"running": T('开工') if (t.get("turn") or 0) <= 1 else T('接着干'), "waiting": "停工" if tasks.is_held(t) else T('等答复')}.get(st) or tasks.LABEL.get(st, st)
            lines.append(f"{n} {word}：{t['title']}" + (T('（{0}）', f"{t['plan']} {sum(x['status'] == 'done' for x in mates)}/{len(mates)}") if st == "done" else ""))
            if st in ("failed", "lost"): lines[-1] += "，" + br.short(next((e["text"] for e in reversed(evs) if e["kind"] == st), "").split("\n")[0], 100)
        if br.in_feishu_task(t): lines = []
        if lines or sig != seen["sig"] or len(evs) != seen["n"]:
            o = tasks.origin_place(t.get("origin"), t); groups.setdefault((br.channels.name_in(o), br.origin_chat(o)), []).append((t, lines, {"sig": sig, "n": len(evs)}))
    for k, g in groups.items():
        lines = [tasks.gate.SECRET_RE.sub(r"\1***", l) for _, ls, _ in g for l in ls]
        if lines:
            if now - br.sync_last.get(k, 0) < br.SYNC_GAP_S: continue
            br.sync_last[k] = now
            key = "ps" + hashlib.sha1("|".join(f"{t['id']}:{s['sig']}:{s['n']}" for t, _, s in g).encode()).hexdigest()[:16]
            try: out = br.task_say(g[0][0], "\n".join(lines), key)
            except Exception: br.log.exception("plan sync failed"); continue
            if not out: continue   # 没发出去：下一拍再发
            with br.lock: s = br.sessions.get(br.origin_key(g[0][0]))
            if s is not None and isinstance(out, str): br.mark_seen(s, [out])   # 主控有看板，不用再从前文里读一遍
        for t, _, s in g: tasks.update(t["id"], _touch=False, dm_seen=s)


_PROTO_TASK_SEEN = {}   # 协议任务进度游标：task_id -> (status, 事件条数)，超 2000 条先淘汰最旧的
_PROTO_MEMBER_SEEN = None   # 协议成员基线：member_id -> 不含 pendingCount 的签名；None 表示还没记过
_PROTO_SEEN_ID = None   # 上面两份游标所属的 ProtoServer 实例 id；服务重启或测试切换 br.PROTO 就重置


def _proto_watch_reset(proto):
    """换了 proto 实例（服务重启 / 测试切换 br.PROTO）就清掉任务和成员游标，避免跨实例串扰。"""
    global _PROTO_SEEN_ID, _PROTO_MEMBER_SEEN
    if id(proto) == _PROTO_SEEN_ID: return
    _PROTO_SEEN_ID = id(proto)
    _PROTO_TASK_SEEN.clear()
    _PROTO_MEMBER_SEEN = None


def _proto_task_sync(every):
    """任务新建、状态变化或有新事件时广播 bot.task.progress；起服务前的终态旧任务只记游标不补发。
    不持 br.lock：这一拍要读磁盘上的 events.jsonl，拿全局锁会把收消息和执行一起卡住。"""
    proto = getattr(br, "PROTO", None)
    if proto is None: return
    _proto_watch_reset(proto)
    for t in every:
        tid = t.get("id")
        if tid is None: continue
        try:
            evs = tasks.events(tid)
            st = t.get("status") or ""
            cur, seen = (st, len(evs)), _PROTO_TASK_SEEN.get(tid)
            if seen == cur: continue
            if not (seen is None and t.get("created", 0) < br.BOOT and st in tasks.ENDED):
                last_ev = evs[-1] if evs else {}
                origin_mid = tasks.origin_place(t.get("origin"), t).get("message_id") if t.get("origin") else ""
                ext_ref = t.get("external_ref") or proto.handlers.external_ref_of(origin_mid)
                payload = {"taskId": tid, "ref": tasks.ref(t), "project": t.get("project") or "", "status": st,
                           "eventKind": last_ev.get("kind") or "", "summary": (last_ev.get("text") or t.get("title") or "")[:240]}
                if ext_ref: payload["externalRef"] = ext_ref
                proto.emit_task_progress(payload)
            _PROTO_TASK_SEEN[tid] = cur
            while len(_PROTO_TASK_SEEN) > 2000:
                _PROTO_TASK_SEEN.pop(next(iter(_PROTO_TASK_SEEN)), None)
        except Exception:
            br.log.exception("proto task progress broadcast failed")


def _proto_member_sync():
    """成员新增、属性变化、退场或被移除时广播 bot.member.updated；首次看到该 proto 实例只记基线不刷屏。"""
    proto = getattr(br, "PROTO", None)
    if proto is None: return
    global _PROTO_MEMBER_SEEN
    try:
        with br.lock:
            _proto_watch_reset(proto)
            listing = proto.handlers.members_list()
            rows = listing.get("members") or []
            cur = {}
            for m in rows:
                mid = m.get("id")
                if mid is None: continue
                sig = (m.get("displayName"), m.get("role"), m.get("project"), m.get("line"),
                       m.get("harness"), m.get("model"), m.get("status"))
                cur[mid] = (sig, m)
            if _PROTO_MEMBER_SEEN is None:
                _PROTO_MEMBER_SEEN = {mid: sig for mid, (sig, _) in cur.items()}
                return
            old = _PROTO_MEMBER_SEEN
            for mid, (sig, member) in cur.items():
                was = old.get(mid)
                if was is None:
                    action = "added"
                elif was == sig:
                    continue
                elif sig[6] == "retired" and was[6] != "retired":
                    action = "retired"
                else:
                    action = "updated"
                proto.emit_member_updated({"memberId": mid, "action": action, "member": dict(member)})
            for mid in old:
                if mid not in cur:
                    proto.emit_member_updated({"memberId": mid, "action": "removed"})
            _PROTO_MEMBER_SEEN = {mid: sig for mid, (sig, _) in cur.items()}
    except Exception:
        br.log.exception("proto member update broadcast failed")


def task_tick():
    """任务巡检一拍。生产循环已经带快照；测试或直接调用时自己补同一张，游标口径和 task_loop 一致。"""
    if tasks.in_round(): return _task_tick()
    with tasks.snapshot("task"): return _task_tick()


def _task_tick():
    now = time.time()
    cands = []
    try: br.keep_sweep(now)
    except Exception: br.log.exception("keep sweep failed")
    try: br.quota_tick(now)
    except Exception: br.log.exception("quota tick failed")
    try: tasks.stream_sweep_bg()   # 终态日志压缩和过期清理由后台分批做；启动后的老任务也靠这几拍补上，不卡这里
    except Exception: br.log.exception("stream sweep not started")
    paused = tasks.quota_paused()
    every = tasks.round_tasks()
    _proto_task_sync(every)
    _proto_member_sync()
    for t in every:
        try:
            n = t["id"]
            for e in tasks.events(n, t.get("posted", 0)):
                idx = t.get("posted", 0)
                if e.get("quiet"): t = tasks.update(n, _touch=False, posted=idx + 1); continue
                if t.get("cancelled_from") and e["kind"] in br.RELAY_KINDS:   # 失败后取消了：没处理的回报、催办都不再叫人
                    if (n, idx) in br.relaying: break
                    t = tasks.update(n, _touch=False, posted=idx + 1, relay_pending=None, relay_wait=None); continue
                if (e["kind"] in br.OVERDUE and not tasks.overdue_open(t)) or (e["kind"] == "blocked" and t["status"] != "approved"):   # 等到处理时已经过去了
                    if (n, idx) in br.relaying: break
                    t = tasks.update(n, posted=idx + 1, relay_wait=None); continue
                if e["kind"] == "failed" and t["status"] == "failed" and tasks.agent_of(t).name == "claude" and t.get("exec") != "cloud" and tasks.LIMIT_RE.match(e["text"]):   # 升级前开的单元撞了额度报的失败：当成暂停
                    t = tasks.update(n, posted=idx + 1, status="approved", quota_hold=now, quota_turn=(t.get("turn") or 0) + 1, relay_wait=None); continue
                if br.RELAY_ON and e["kind"] in br.RELAY_KINDS:   # 5.0：完成、提问、失败、催办交给成员的上级（主人原样、成员进收件箱），主控只收抄送；送不到、任务中断才叫醒主控
                    if (n, idx) not in br.relaying and e["kind"] != "lost":
                        try: said = br.member_say(t, e, idx)
                        except Exception: br.log.exception("task #%s member say failed", n); said = False
                        if said: t = tasks.update(n, _touch=False, posted=idx + 1, last_post=now, post_fail=0, relay_pending=None, relay_wait=None); continue
                    if (n, idx) not in br.relaying:
                        if not t.get("relay_wait"): tasks.update(n, _touch=False, relay_wait=True)   # 回报进后台或等额度：终态任务也留在巡检里，交完才出去
                        if not paused:
                            key = br.origin_key(t)   # 先算会话键：算不出来这一拍报错重试，不能先把事件记进回报中卡死
                            br.relaying.add((n, idx))
                            br.enqueue(key, {"relay": True, "task": n, "idx": idx, "event": e})
                    break                                     # 后面的事件等这条处理完
                if e["kind"] == "notice" and e.get("owner"):   # 要主人亲自办的事（云端会话申请显卡要点同意、用到按需额度）：不管任务的上级是谁，直接私聊主人
                    try: ch, res = br.owner_post(br.channels.owner_default(), br.task_event_text(t, e), f"t{n}e{idx}")
                    except Exception: br.log.exception("task #%s owner notice failed", n); ch, res = "x", False
                    if ch is not None and res is False and t.get("post_fail", 0) < 20: tasks.update(n, post_fail=t.get("post_fail", 0) + 1); break
                    sa = e.get("skillhub_alert") if isinstance(e.get("skillhub_alert"), dict) else None
                    if sa:
                        if ch is not None and res is not False: tasks.skillhub.mark_alert(tasks._me(), str(sa.get("name") or ""), str(sa.get("sha256") or ""))
                        else: tasks.skillhub.release_alert_pending(tasks._me(), str(sa.get("name") or ""), str(sa.get("sha256") or ""))
                    t = tasks.update(n, posted=idx + 1, last_post=now, post_fail=0); continue
                if e["kind"] in ("start", "progress") and (t.get("plan") or br.in_feishu_task(t)):   # 小任务的开工、进展进看板，不逐条刷屏
                    t = tasks.update(n, posted=t.get("posted", 0) + 1); continue
                if e["kind"] == "progress" and t.get("v2") and tasks.dl.progress_gate(tasks._me(), t, e["text"]) != "send":
                    t = tasks.update(n, posted=t.get("posted", 0) + 1); continue   # 没到间隔留着到点再发，到了条数上限只进记录（7.5）
                if e["kind"] in ("done", "failed", "lost"):
                    action, brief_text, reason = br.human_event_action(t, e, with_at=True)
                    if action == "silent":
                        tasks.decide(tasks.plabel("decision", reason), task=tasks.ref(t), why=e["kind"])
                        t = tasks.update(n, posted=t.get("posted", 0) + 1, last_post=now, post_fail=0)
                        continue
                    ev_text = brief_text if action == "brief" else br.task_event_text(t, e)
                else:
                    ev_text = br.task_event_text(t, e)
                try: ok = br.task_say(t, ev_text, f"t{n}e{t.get('posted', 0)}")
                except Exception: br.log.exception("task #%s post failed", n); ok = False
                fails = 0 if ok else t.get("post_fail", 0) + 1
                if not ok and fails < 20:   # 没发出去：下一轮重试（幂等键不变，飞书不会重复）
                    tasks.update(n, post_fail=fails); break
                if not ok: br.log.error("task #%s event %s dropped after 20 tries", n, t.get("posted", 0))
                if not ok: br.drop_tell_owner(t, e, idx=idx)   # 至少送到一次：丢弃前原样发到主人私聊
                t = tasks.update(n, posted=t.get("posted", 0) + 1, last_post=now, post_fail=0)   # 发完才记，重启后不丢不重
            st = t["status"]
            if st == "pending" and now - t["created"] > br.APPROVAL_S and not t.get("perm"):   # 4.1 起有权限请求的由 perm_tick 管超时
                t = tasks.update(n, status="expired")
                br.task_say(t, T('{0} 等了 {1} 小时没人批，作废了。', tasks.ref(t), tasks.T['approval_hours']), f"t{n}x")
            elif st == "running" and now - (t.get("launched") or now) > 20 and not tasks.alive(t):
                cur = tasks.load(n)
                if cur["status"] == "running" and cur.get("launching") and (cur.get("relaunched") or 0) < 2:   # 记了“正在启动”、单元没起来（服务半路重启）：重新排队（#80）
                    tasks.update(n, status="approved", launching=False, relaunched=(cur.get("relaunched") or 0) + 1)
                    tasks.decide(T('启动中断重排'), task=tasks.ref(cur), why=T('记了正在启动，单元没起来，重新排队'))
                elif cur["status"] == "running":   # 进程没了，也没写结果
                    tasks.charge_killed(n); tasks.update(n, status="lost", launching=False); tasks.event(n, "lost", tasks.lost_text(t))
                    if br.RELAY_ON and not paused:   # 服务自己写下的中断回报同一拍进 relay：不靠下一轮再扫到这件终态任务
                        evs = tasks.events(n); idx = len(evs) - 1
                        if idx >= 0 and evs[idx].get("kind") == "lost" and (n, idx) not in br.relaying:
                            tasks.update(n, _touch=False, relay_wait=True)   # 同拍进后台也记账：撞额度从 relaying 摘掉后，终态任务仍留在巡检里
                            key = br.origin_key(t)   # 同上报进回报中之前先算会话键
                            br.relaying.add((n, idx)); br.enqueue(key, {"relay": True, "task": n, "idx": idx, "event": evs[idx]})
            elif st == "running" and t.get("exec") == "cloud" and t.get("cloud"):
                if now - br.cloud_polled.get(n, 0) > br.CLOUD_POLL_S:   # 查分支头，不花 token
                    br.cloud_polled[n] = now
                    try: tasks.cloud_poll(n)
                    except Exception: br.log.exception("task #%s cloud poll failed", n)
            elif (st == "running" and t.get("schedule") and t.get("launched") and t.get("exec") != "cloud"
                  and now - (t.get("started") or t["launched"]) > float((br.CFG.get("schedules") or {}).get("max_run_min", 120)) * 60):
                if tasks.load(n)["status"] == "running":   # 定时任务的一次运行（含续跑，从 started 算）超过 schedules.max_run_min：停掉按失败交回
                    tasks.stop(t); tasks.update(n, status="failed")
                    tasks.event(n, "failed", T('结论：BLOCKED（定时运行超过 schedules.max_run_min {0} 分钟，已停）', (br.CFG.get('schedules') or {}).get('max_run_min', 120)))
            elif st == "running" and br.STUCK_S and t.get("exec") != "cloud" and not t.get("frozen") and not t.get("gate") and not t.get("turn_over") and now - br.last_activity(t) > br.STUCK_S:
                if tasks.load(n)["status"] == "running": br.stuck_step(tasks.load(n), now)
            elif st == "running" and t.get("stuck"): tasks.update(n, _touch=False, stuck=None)   # 又动起来了
            elif (st == "running" and not t.get("plan") and not br.in_feishu_task(t) and br.channels.has_ext(t.get("origin"), "heartbeat") and br.HEARTBEAT_S
                  and now - max(t.get("last_post") or 0, t.get("launched") or 0) > br.HEARTBEAT_S):
                br.task_say(t, br.heartbeat_text(t), f"t{n}h{int(now)}"); tasks.update(n, last_post=now)
        except Exception:
            br.log.exception("task #%s tick failed", t.get("id"))
    try: br.plan_sync(now)
    except Exception: br.log.exception("plan sync failed")
    running = sum(1 for t in tasks.round_tasks() if t["status"] == "running" and t.get("exec") != "cloud")   # 云端的不占本机名额
    br.quota_check(now)
    try: br.plan_watch(now)
    except Exception: br.log.exception("plan watch failed")
    if not paused:   # 4.0：成员线上的会话头趁热压缩（快到缓存过期、上下文大、手上没活）
        try:
            for tid in tasks.members.heads_due(tasks._me(), now):
                tasks.update(tid, _touch=False, compacting=now)
                tasks.agents.bg_start(f"yb-bg-compact-head-{tid}", tasks.compact_task, args=(tid, True))
        except Exception: br.log.exception("member compact check failed")
    pool = tasks.round_tasks()   # 排队、等依赖只看未结束和这轮变过的；真放行前再现读一次
    for t in pool:
        try:
            if t.get("compacting") and now - t["compacting"] < 1200: continue   # 正在压缩：压完再开工（超 20 分钟当它没了）
            try:
                if (t["status"] in ("waiting", "failed") and t.get("exec") != "cloud" and not paused
                        and tasks.compact_due(t.get("ctx"), t.get("idle_since"), t.get("compacted"), now)):
                    tasks.update(t["id"], compacting=now)
                    try: tasks.agents.bg_start(f"yb-bg-compact-task-{t['id']}", tasks.compact_task, args=(t["id"],))
                    except RuntimeError: tasks.update(t["id"], compacting=None); raise
                    continue
            except Exception: br.log.exception("task #%s compact check failed", t["id"])
            if t["status"] == "approved" and t.get("pending_member") and not t.get("member"):
                was_waiting = t.get("wait_why") == "member_slot"
                t2, ready, _why = tasks.materialize_pending_member(t)
                if not ready or not t2.get("member"): continue   # 名额还满：留在 approved 等额，不进放行候选
                t = t2
                if was_waiting:
                    try: br.task_say(t, tasks.tr("task.member_slot.ready", ref=tasks.ref(t), title=t.get("title") or ""), f"mr{t['id']}")
                    except Exception: br.log.exception("task #%s member slot ready notice failed", t["id"])
            if t["status"] == "approved" and t.get("exec") != "cloud" and br.upgrading(): continue   # 升级要等本机任务单元都停下：先不开新的
            if t["status"] == "approved" and paused and tasks.agent_of(t).name == "claude":
                if t.get("wait_why") != "等额度恢复": tasks.update(t["id"], _touch=False, wait_why="等额度恢复")
            elif t["status"] == "approved" and t.get("quota_hold") and tasks.alive(t): pass   # 上一轮还没停干净
            elif t["status"] == "approved" and not tasks.thing_busy(t, pool) and not tasks.member_busy(t, pool):
                why = team.waits(tasks._me(), t, br.TEAM, pool)
                if not why: cands.append(t)
                elif t.get("wait_why") != why: tasks.update(t["id"], _touch=False, wait_why=why)
                if why and t.get("plan"):
                    try: br.blocked_watch(tasks.load(t["id"]), pool)
                    except Exception: br.log.exception("task #%s blocked check failed", t["id"])
            if paused: pass   # 上级这时候也跑不了，不催
            elif t.get("hold") and t["status"] in ("waiting", "approved"):
                try: br.hold_watch(tasks.load(t["id"]), now)
                except Exception: br.log.exception("task #%s hold check failed", t["id"])
            elif t["status"] == "waiting":
                try: br.wait_watch(t, now)
                except Exception: br.log.exception("task #%s wait check failed", t["id"])
            if t.get("schedule") and (t["status"] in ("done", "failed", "lost") or t.get("cancelled_from")) and not t.get("sched_after"):
                tasks.update(t["id"], _touch=False, sched_after=True)
                done = [e["text"] for e in tasks.events(t["id"]) if e["kind"] in ("done", "failed")]
                alert = sch.after_run(tasks._me(), tasks.load(t["id"]), done[-1] if done else "")
                if alert: br.owner_dm(br.channels.name_in(t.get("origin")), alert)
        except Exception:
            br.log.exception("task #%s admission check failed", t.get("id"))
    cands.sort(key=lambda t: not t.get("quota_hold"))   # 额度停下的先接着干
    for t in tasks.admit(cands):   # 按资源放行（方案第 5 节），不再按固定并发数
        try:
            live = tasks.live_tasks()
            if tasks.thing_busy(tasks.load(t["id"]), live) or tasks.member_busy(tasks.load(t["id"]), live) or team.waits(tasks._me(), tasks.load(t["id"]), br.TEAM, live): continue
            if t.get("quota_hold"): tasks.update(t["id"], _touch=False, quota_hold=None)
            br.log.info("task #%s launch turn %s", t["id"], t.get("turn", 0) + 1)
            tasks.launch(t["id"])
        except Exception:
            br.log.exception("task #%s launch failed", t.get("id"))
    br.v2_tick()


def start_locked(fn, lk):
    """起线程跑 fn，fn 跑完自己放 lk。线程没起来就在这儿放，不然这把锁再也没人放。"""
    try: return tasks.agents.bg_start("yb-bg-watch-job-" + uuid.uuid4().hex[:8], fn)
    except BaseException:
        lk.release(); raise


def outbox_tick():
    """沙箱发件箱一拍。生产循环已经带快照；直接调用时用辅助节拍自己的游标，不能替 task_tick 吃掉任务事件。"""
    if tasks.in_round(): return _outbox_tick()
    with tasks.snapshot("task.aux"): return _outbox_tick()


def _outbox_tick():
    """定时运行在沙箱里写进发件箱的请求，按范围校验后在箱外执行。放在单独线程里分批办，每个任务一拍最多办 tasks.outbox_batch_s 秒，
    没办完的下一拍接着（不丢，箱里等到回执才算数）；投递、放行最多等它 1 秒。"""
    scoped = [t for t in tasks.round_tasks() if t.get("scope")]
    if not scoped or not br.OUTBOX_BUSY.acquire(blocking=False): return   # 没有带范围的活就不起泵线程：空轮转什么都不算
    def go():
        try:
            for t in scoped:   # 沙箱发件箱只看未结束和这轮变过的任务；终态任务没有新输出时不逐件扫
                try: tasks.outbox_drain(t["id"], slow=lambda fn: tasks.agents.bg_start("yb-bg-outbox-act-" + uuid.uuid4().hex[:8], fn), budget=float(tasks.T.get("outbox_batch_s", 3)))
                except Exception: br.log.exception("outbox of task #%s failed", t["id"])
        finally: br.OUTBOX_BUSY.release()
    br.start_locked(tasks.carry(go), br.OUTBOX_BUSY).join(1)   # 带上这一轮的任务快照：不在别的线程里再整扫一遍


def how_to_answer(r, t, channel):
    """要回复的请求末尾写明怎么回：飞书引用或写编号；企微发出去的消息拿不到 ID，写编号。发在同事会话里、只有主人能定的，写明只认谁（跟 can_answer 一致）。"""
    if not r.get("need"): return ""
    code = tasks.dl.qid(r["from"], r["q"]) if r.get("q") else r["from"].get("ref") if r["from"].get("task") else None
    if not code: return ""
    only = T('只认{0}的答复：', br.owner_as(False)) if t and not br.owner_only(r, t) and not t["requester"].get("owner") and r["kind"] in tasks.dl.OWNER_CATS else ""
    quote = bool(channel) and channel in br.channels.CHANNELS and br.channels.get(channel).caps.quote_by_id   # 引用带不带得了原消息 ID，问渠道的能力表
    return T('\n（{0}{1}发：{2} 你的答复）', only, T('引用这条回，或者') if quote else T('回这条就'), code)


def origin_gone(r, t):
    """主人自己派的、来源靠原消息回的渠道（飞书）上的任务，发给主人、派活人的，来源消息连着 3 次回不了（撤回了、群没了）：换主人私聊。
    按渠道能力问（quote_by_id），不写渠道名；没配主人私聊就接着试来源。"""
    och = br.channels.known((t.get("origin") or {}).get("channel")) if t else None   # 认“原来是不是靠原消息回的渠道”按原始值：没写渠道的老记录不能被 origin_place 补成飞书后改投递去处
    return bool(t and t["requester"].get("owner") and och and och.caps.quote_by_id and r["to"]["to"] in ("主人", "派活人")
                and (r.get("send_fail") or 0) >= 3 and br.owner_channel(och.name))


def owner_only(r, t):
    """这条发到主人自己的私聊：会话发的；给主人的、主人以外的人派的任务发的（发在派活人的会话里主人看不到）；来源消息回不了的。"""
    return not t or (r["to"]["to"] == "主人" and not t["requester"].get("owner")) or br.origin_gone(r, t)


def asked_by(t):
    o = tasks.origin_place(t.get("origin"), t)
    where = br.channels.label(o.get("channel")) + (T('私聊') if o.get("chat_type") == "p2p" else T('群里'))
    return " ".join(T('{0} 在{1}派的任务 {2}《{3}》', t['requester']['name'], where, tasks.ref(t), t['title']).split()) + "：\n"


def not_sent(rs, now, why, over=False):
    """没发出去：留着重发（幂等键不变；两个渠道都配了就换一个）。要回复的一直试，不用回复的试 20 次。
    任务给主人的，连着 3 次（over：试也没用）还没送到，就告诉派活人的会话和任务自己，只说没送到，不带正文。"""
    tk, dl, r = tasks._me(), tasks.dl, rs[0]
    n, fr = (r.get("send_fail") or 0) + 1, r["from"]
    t = tasks.load(fr["task"]) if fr.get("task") else None
    if n == 1 or n == 20: tasks.decide(T('没发出去'), sender=fr["ref"], category=r["kind"], why=T('第 {0} 次，{1}，', n, why) + (T('接着重发') if r.get("need") or n < 20 else T('不再发')))
    wait = 0 if n < 3 else min(600, 5 * 2 ** min(n, 7))   # 连着失败的放慢，最慢 10 分钟一次
    kv = {}
    if br.origin_gone(dict(r, send_fail=n), t) and not br.origin_gone(r, t):
        tasks.inbox_add(t["id"], "服务", False, T('{0} 回不到派活的那条消息（{1}），接着改发{2}的私聊。', dl.head(r), why, br.OWNER_NAME), kind="留言")
    if t and br.owner_only(r, t) and not r.get("fail_told") and (over or n >= 3):
        kv = {"fail_told": True, **({} if br.origin_gone(r, t) else {"tell": {"text": T('{0}：有件事要主人定，还没送到主人那里（{1}），留着接着发。', tasks.ref(t), why)}})}
        tasks.inbox_add(t["id"], "服务", False, T('给主人的 {0} 还没送到（{1}），服务留着接着发，送到之前别当主人看过了。', dl.head(r), why), kind="留言")
    for x in rs:
        x = dl.find(tk, x["id"]) or x
        tell = {"tell": None} if (x.get("tell") or {}).get("wait") else {}   # 还没说出口的“已转给主人”不说了
        dl.update(tk, x["id"], status="new" if x.get("need") or n < 20 else "dropped", send_fail=n, send_at=now + wait, **{**tell, **(kv if x["id"] == r["id"] else {})})


def tell_origin(late=False):
    """告诉派活人的会话“已转给主人”“还没送到”，没发出去就下一拍再发，最多 20 次。
    企微的发送结果要等网关回，“已转给主人”放到下一拍开头再说（late）。"""
    tk, dl = tasks._me(), tasks.dl
    for r in dl.load(tk):
        try:
            m = r.get("tell")
            t = tasks.load(r["from"]["task"]) if m and r["from"].get("task") else None
            if not t or (m.get("wait") and not late): continue
            try: ok = br.task_say(t, m["text"], f"dl{r['id']}t{r.get('send_fail') or 0}") is not False
            except Exception: br.log.exception("notice of delivery %s failed", r["id"]); ok = False
            n = (m.get("fail") or 0) + 1
            if not ok and n >= 20: tasks.decide(T('没发出去'), sender=r["from"]["ref"], why=T('给派活人会话的一句话 20 次都没发出去，不再发'))
            dl.update(tk, r["id"], tell=None if ok or n >= 20 else dict(m, fail=n))
        except Exception:
            br.log.exception("notice of delivery %s failed", r.get("id") if isinstance(r, dict) else "?")


def wecom_sent(raw):
    """网关报的发送结果。发到企微的投递（私聊、群、派活人）平台没发出去：退回去重发，不当成已经送到。"""
    ref = raw.get("ref")
    br.log.info("gateway sent %s ok=%s %s", ref, raw.get("ok"), raw.get("error", ""))
    if raw.get("ok") or not ref: return
    with br.SENT_LOCK:   # 升级前发到任务会话的，引用只有 dl 加编号，没带时间
        rs = [r for r in tasks.dl.load(tasks._me()) if r["status"] in ("open", "sent") and (r.get("sent_key") == ref or (r.get("sent_key") or "").startswith(ref + "-"))]
        if rs: br.not_sent(rs, time.time(), T('企微没发出去 {0}', raw.get('error', '')).strip())
        elif re.match(r"dl\d+-\d+$", ref): br.BOUNCED.add(ref)   # 结果比记账先到：记完账再退回去


def delivery_tick():
    """投递一拍。生产循环已经带快照；直接调用时用辅助节拍自己的游标，不能替 task_tick 吃掉任务事件。"""
    if tasks.in_round(): return _delivery_tick()
    with tasks.snapshot("task.aux"): return _delivery_tick()


def _delivery_tick():
    """把新投递送出去（方案 7.5 防刷屏）：主人、派活人、聊天发到来源聊天（带编号），主控排进会话队列。
    同一发送方发给同一目标的，离上一次送不到 2 分钟就等着，到点合成一条（要回复的找主人请求不合并）；
    进展按任务限频；落到主人私聊的每 10 分钟最多 4 条、每小时最多 12 条，超出的不用回复的进摘要，要回复的接着排队。"""
    tk, dl, now = tasks._me(), tasks.dl, time.time()
    c = dl.conf(br.CFG)
    br.outbox_tick()
    for t in tasks.round_tasks():   # runner 从输出里解析出的 [投递]，按任务记录的身份投；终态只留下没 drain 完的那一轮
        try: tasks.marks_drain(t["id"], t)
        except Exception: br.log.exception("marks of task #%s failed", t["id"])
    for tid, text in dl.progress_due(tk, now):   # 进展留着的那条到点了
        try:
            t = tasks.load(tid)
            if t: br.task_say(t, br.task_event_text(t, {"kind": "progress", "text": text}), f"pg{tid}_{int(now)}")
        except Exception: br.log.exception("held progress for task #%s failed", tid)
    br.tell_origin(True)
    dl.close_ended(tk)
    dl.release(tk)
    groups, handled = {}, set()
    for r in dl.load(tk):
        try:
            if r["status"] == "handing" and r["id"] not in br.DL_INFLIGHT:   # 交给会话后服务重启了或那一轮出错：重新送，最多 3 次
                n = (r.get("retried") or 0) + 1
                if n > 3:
                    dl.update(tk, r["id"], status="dropped"); tasks.decide(T('投递放弃'), sender=r["from"].get("ref"), why=T('交给会话 3 次都没处理完'))
                    continue
                dl.update(tk, r["id"], status="new", retried=n); r = dict(r, status="new", retried=n)
            if r["status"] != "new" or r.get("send_at", 0) > now or r["id"] in handled: continue
            if r.get("direct") and dl.signed(r): handled |= br.direct_out(r, now); continue   # 5.0：成员的话原样直达，不合并、不限额、不改投
            to, fr = r["to"]["to"], r["from"]
            t = tasks.load(fr.get("task") or r.get("about")) if (fr.get("task") or r.get("about")) else None
            if to in ("主人", "派活人", "聊天"):
                if r["kind"] == "进展" and t:
                    v = dl.progress_gate(tk, t, r["text"], now)
                    if v != "send": dl.update(tk, r["id"], status="held" if v == "hold" else "dropped"); continue
                dest = "p2p:" + br.OWNER_OPEN_ID if br.owner_only(r, t) else dl.origin_key(t, tasks)
                if r.get("need"): groups[("one", r["id"])] = [r]; continue   # 要回复的不合并：每条有自己的编号和引用回复
                groups.setdefault(("chat", fr["ref"], to, dest), []).append(r)
            elif to == "主控":
                k = fr.get("key") or ("p2p:" + br.OWNER_OPEN_ID)
                if br.grants.wake_of(tk, [r], k): groups[("wake", fr["ref"], k, r["id"])] = [r]   # 读批准的叫醒单独一轮、不等合并：跟别的投递合成一批就读不了
                else: groups.setdefault(("sess", fr["ref"], k), []).append(r)
        except Exception:
            br.log.exception("delivery %s prepare failed", r.get("id") if isinstance(r, dict) else "?")
    st = dl.limits(tk)
    for g, rs in groups.items():
        r, fr = rs[0], rs[0]["from"]
        gk = "|".join(map(str, g))
        if g[0] not in ("one", "wake") and now - (st.get("merge") or {}).get(gk, 0) < c["merge_s"]: continue   # 等着合并
        try:
            if g[0] in ("sess", "wake"):
                if tasks.quota_paused() and not (any(br.human_made(x) for x in rs) and not any(x[2] for x in tasks.quota_over())): continue
                for x in rs: dl.update(tk, x["id"], status="handing")   # 先落盘：会话那一轮处理完才标已送
                br.DL_INFLIGHT.update(x["id"] for x in rs)
                br.enqueue(g[2], {"deliver": r, "batch": rs, "key": g[2]})
                if len(rs) > 1: tasks.decide(T('合并'), sender=fr["ref"], to=g[2], why=T('{0} 条合成一轮处理', len(rs)))
            else:
                t = tasks.load(fr.get("task") or r.get("about")) if (fr.get("task") or r.get("about")) else None
                to_owner = r["to"]["to"] == "主人" or br.owner_only(r, t) or br.owner_dm_task(t)
                if to_owner and not dl.owner_room(tk, now):
                    if r.get("need"):
                        if not r.get("capped"):
                            dl.update(tk, r["id"], capped=True)
                            tasks.decide(T('限额排队'), sender=fr["ref"], category=r["kind"], why=T('主人私聊这段时间的条数到上限，要回复的接着排队'))
                    else:
                        for x in rs: dl.digest_add(tk, x); dl.update(tk, x["id"], status="digest")
                    continue
                dm, tries = br.owner_only(r, t), (r.get("send_fail") or 0) - (3 if br.origin_gone(r, t) else 0)   # 换私聊的从头轮渠道
                ch = br.owner_channel(br.channels.name_in(t and t.get("origin")), tries) if dm else tasks.origin_place(t.get("origin"), t)["channel"]
                by = br.asked_by(t) if dm and t else ""   # 主人在自己私聊里看到的：写明哪个任务、谁派的
                if len(rs) == 1: text = f"{dl.head(r)} {by}{r['text']}"
                else:
                    text = "\n".join(f"{dl.head(x)} {by}{x['text']}" for x in rs)
                    tasks.decide(T('合并'), sender=fr["ref"], why=T('{0} 条不用回复的合成一条', len(rs)))
                app = tasks.members.feishu_app_of(tasks._me(), fr.get("member") or "") if fr.get("type") == "member" else ""
                if r["to"]["to"] == "主人" and not t: text = br.owner_ref(ch or br.channels.DEFAULT_CHANNEL, app) + " " + text
                text += br.how_to_answer(r, t, ch)
                key = f"dl{r['id']}-{int(r['ts'])}"   # 发出去的引用和记的 sent_key 是同一个：企微网关报没发出去时按它认
                br.BOUNCED.discard(key)
                if dm: out = br.owner_post(br.channels.name_in(t and t.get("origin")), text, key, tries, app=app)[1]
                else: out = br.task_say(t, text, key)
                if out is False: br.not_sent(rs, now, T('没配主人的私聊') if dm and not ch else T('发不出去'), over=dm and not ch); continue
                if to_owner: dl.owner_sent(tk, now)
                if isinstance(out, str): br.post_note(out, r["id"])
                told = {"tell": {"text": T('{0}：有件事要主人定，已转给主人。', tasks.ref(t)), "wait": bool(ch) and ch in br.channels.CHANNELS and br.channels.get(ch).caps.async_send}} if dm and t and fr.get("task") and r.get("need") and not t["requester"].get("owner") else {}
                with br.SENT_LOCK:
                    for x in rs:
                        dl.update(tk, x["id"], status="open" if x.get("need") else "sent", sent_key=key, **told,
                                  chat=br.channels.get(ch).owner_session_key() if dm else dl.origin_key(t, tasks))
                    back = key in br.BOUNCED
                    if back: br.BOUNCED.discard(key); br.not_sent([dl.find(tk, x["id"]) for x in rs], now, T('企微没发出去'))
                if back: continue
            with dl.lock(tk):
                st2 = dl.limits(tk); st2.setdefault("merge", {})[gk] = now
                st2["merge"] = {k: v for k, v in st2["merge"].items() if now - v < 3600}; dl.limits_save(tk, st2)
        except Exception:
            br.log.exception("delivery %s failed", r["id"])
    br.tell_origin()
    dg = dl.limits(tk).get("digest")
    if dg and dl.owner_room(tk, now):   # 攒着的不用回复的，合成一条摘要发给主人
        dg = dl.digest_take(tk)
        if br.owner_post(br.channels.owner_default(), T('攒了 {0} 条不用回复的消息：\n', len(dg)) + "\n".join(f"{x['head']} {x['text']}" for x in dg))[1] is False:
            dl.digest_back(tk, dg)   # 没发出去：放回去，下一拍再发
        else: dl.owner_sent(tk, now)


def direct_out(r, now):
    """成员的话原样直达的唯一出口（事件回报和 send、ask 都登记成 direct 记录，由这里发）：正文在上，服务的话一行在下，开头一行 【名字 · 头衔】。
    成员的上级是主人、任务是主人私聊派的发主人私聊；同事派的、群里的发回消息来的那个聊天。同一成员 10 分钟超过 10 条，后面的合成一条摘要并告诉成员。
    返回这一拍处理掉的记录号。"""
    tk, dl = tasks._me(), tasks.dl
    fr = r["from"]; name = fr["member"]; t = tasks.load(fr["tid"]) if fr.get("tid") else None   # name 是成员的键（记录里存的）；署名用现在的名字
    m = tasks.members.get(tk, name) or {}
    shown = tasks.members.display(m) if m else tasks.members.name_of(tk, name)
    lb, rb = ("【", "】") if tasks.LANG == "zh" else ("[", "]")   # 话头括号按实例语言：英文实例主人看不到全角；企微引用按头认人的解析两种括号都认
    head = "" if r.get("svc") else lb + shown + (f" · {tasks.members.title_text(m)}" if m.get("title") else "") + rb   # 服务自己的催办不署成员的名（12.2）
    dm = (not t) or br.owner_dm_task(t)
    mine = [x for x in dl.load(tk) if x.get("direct") and not x.get("svc") and x["from"].get("member") == name]
    over = dm and not r.get("svc") and len([x for x in mine if x["status"] in ("sent", "open") and now - (x.get("sent_at") or x["ts"]) < dl.DIRECT_WIN_S]) >= dl.DIRECT_MAX
    rs = [x for x in mine if x["status"] == "new" and dl.signed(x)] if over else [r]
    if over: text = T('{0} 10 分钟内发得太多，后面 {1} 条合成一条：\n', head, len(rs)) + "\n".join("- " + br.short(x["full"], 80) for x in rs)
    else: text = (f"{head}\n" if head else "") + f"{r['full']}" + (T('\n\n（服务注：{0}）', r['note']) if r.get("note") else "")
    key = f"dl{r['id']}-{int(r['ts'])}"
    try:
        app = tasks.members.feishu_app_of(tasks._me(), name)
        out = br.owner_post(br.channels.name_in(t and t.get("origin")), text, key, r.get("send_fail") or 0, app=app)[1] if dm else br.task_say(t, text, key)
    except Exception: br.log.exception("direct %s failed", r["id"]); out = False
    if out is False: br.not_sent([r], now, T('发不出去')); return {r["id"]}
    if isinstance(out, str): br.post_note(out, r["id"])
    for x in rs: dl.update(tk, x["id"], status="sent", sent_key=key, sent_at=now)
    br.cc_note(shown, T('→主人') if dm else T('→来源聊天'), br.short(text, 200) if over else r["full"])   # 主控抄送：真发出去了才记（规格 12.8）
    if over:
        tasks.decide(T('直达限频'), member=name, why=T('10 分钟内超过 {0} 条，{1} 条合成一条', dl.DIRECT_MAX, len(rs)))
        if t and t["status"] in tasks.ACTIVE: tasks.inbox_add(t["id"], "服务", False, T('你发给主人的话 10 分钟内超过 {0} 条，后面 {1} 条合成了一条摘要，没逐条发。少发几条，一次说完。', dl.DIRECT_MAX, len(rs)), kind="留言")
    return {x["id"] for x in rs}


def scope_tick():
    """任务结束后还挂着的 Chrome：每分钟收一次。"""
    if sys.platform != "linux" or time.time() - br.SCOPE_AT[0] < 60: return
    br.SCOPE_AT[0] = time.time()
    for scope, n in tasks.stray_scopes():
        subprocess.run(["systemctl", "--user", "stop", scope], capture_output=True, timeout=30)
        tasks.decide(T('收掉残留进程'), task=n, why=scope)


def v2_tick():
    """任务服务后半拍。生产循环已经带快照；直接调用时用辅助节拍自己的游标，不能替 task_tick 吃掉任务事件。"""
    device_note = lambda tid, m: tasks.inbox_add(tid, "服务", False, m, kind="留言")
    if tasks.in_round(): return _v2_tick(device_note)
    with tasks.snapshot("task.aux"): return _v2_tick(device_note)


def _v2_tick(device_note):
    try:
        os.makedirs(os.path.join(br.ROOT, "state"), exist_ok=True)
        tasks.fsio.write(os.path.join(br.ROOT, "state", "heartbeat"), str(int(time.time())))   # 看门狗读它
    except OSError: pass
    for name, fn in (("service acts", br.service_unfinished), ("freeze", br.freeze_tick), ("scopes", br.scope_tick), ("delivery", br.delivery_tick),
                     ("devices", lambda: devices.tick(device_note)),
                     ("schedules", br.schedules_tick), ("stall", br.stall_tick), ("retro", br.retro_tick)):
        try: fn()
        except Exception: br.log.exception("%s tick failed", name)


def stall_tick():
    """兜底：主人私聊的项目，最近一个方案还有没派的活，又没有任务、投递、会话在动，15 分钟后告诉主人一句。不走模型，同一个状态只说一次。"""
    now = time.time()
    if br.STALL_AFTER_S >= 0 and now - br.STALL_SCAN < 60: return   # 这处判断要看方案的全部任务（含终态）：从每拍一次降到一分钟一次；负的测试口径仍是立即扫
    br.STALL_SCAN = now
    allt, told = tasks.indexed_tasks(), br.load(br.STALL_FILE, {})   # 低频兜底：这里必须真的看全部，快照里的热集合不算
    moving = {x["to"].get("project") or x["from"].get("project") for x in tasks.dl.load(tasks._me()) if x["status"] in ("new", "handing")}
    for p, plans in (team.load().get("plans") or {}).items():
        if not plans: continue
        name, pl = max(plans.items(), key=lambda kv: kv[1].get("at") or 0)
        if pl.get("dropped"):   # 最近的撤了就不提醒，也不去催更老的
            br.stall_seen.pop(p, None)
            if told.pop(p, None): br.save(br.STALL_FILE, told)
            continue
        ts = [t for t in allt if t.get("project") == p and not t.get("schedule")]
        left = [i for i in pl["items"] if not any(t.get("plan") == name and t["title"] == i for t in ts)]
        mine = [t for t in ts if br.owner_dm_task(t)]
        idle = now - max([pl.get("at") or 0] + [t.get("updated") or 0 for t in ts])
        sig = f"{name}|{'、'.join(left)}"   # 机器指纹（去重比对），不是给人看的，不译
        if (not left or not mine or p in moving or idle < br.STALL_AFTER_S or idle > 2 * 86400
                or any(t["status"] in ("pending", "approved", "running", "waiting") for t in ts) or told.get(p) == sig): br.stall_seen.pop(p, None); continue
        if br.stall_seen.setdefault(p, (sig, now))[0] != sig or now - br.stall_seen[p][1] < 120: continue   # 连着看到两分钟才算，错开刚收尾那一下
        if br.owner_post(br.channels.owner_default(), T('{0}：方案“{1}”还有 {2} 条没派（{3}），已经 {4} 分钟没有任务在跑。要接着就回“继续 {5}”。', p, name, len(left), T('、').join(left[:6]), int(idle / 60), p), f"stall{int(pl.get('at') or 0)}-{len(left)}")[1] is not False:
            told[p] = sig; br.save(br.STALL_FILE, told); tasks.decide(T('停滞提醒'), to=p, why=sig[:200])


def retro_rows():
    return [(t, tasks.events(t["id"]), tasks.inbox_items(t["id"]), os.path.join(tasks.tdir(t["id"]), "stream.log")) for t in tasks.indexed_tasks()]


class RetroNoAgent(Exception):
    """retro 用途选不出可用智能体：这是预期降级，不记服务异常。"""


def retro_agent_ask(prompt, choice):
    """复盘分析交给 retro 用途选出的非内置智能体。复盘材料里有别人能写的文字：只许走零工具单轮，工作区在实例目录外。"""
    return br.zero_agent_turn(choice, prompt)[1]


def retro_ask(prompt, model):
    """复盘的一次模型调用：不带工具、不带主人权限、不续会话。用哪家由 retro 用途的缺省解析决定：
    内置适配器照原来的官方零工具参数调用，别家交给 retro_agent_ask（调法和原来一样）。"""
    choice = tasks.agents.default_for(tasks._me(), "retro")
    if not choice.get("ok"): raise br.RetroNoAgent(choice.get("error") or "")
    cls = tasks.agents.AGENTS.get(choice["agent"])
    if not getattr(cls, "builtin", False): return br.retro_agent_ask(prompt, choice)
    r = subprocess.run(br.base_cmd() + ["--session-id", str(uuid.uuid4()), "--tools", "", "--strict-mcp-config", "--model", model], input=prompt, capture_output=True, text=True,
                       timeout=900, cwd=br.WORKDIR, env=br.hook_env(False, False, ""))
    d = json.loads(r.stdout)
    if r.returncode or d.get("is_error"): raise RuntimeError((r.stdout + r.stderr)[-300:])
    br.log.info("retro %s cost=$%.3f", model, d.get("total_cost_usd") or 0)
    return (d.get("result") or "").strip()


def retro_label(rows):
    """没标原因的返工让便宜模型标一次，存下来不重复标。"""
    labels = br.load(br.RETRO_LABELS, {})
    items = retro.rework_items(rows, labels)
    for k in range(0, len(items), 30):
        part = items[k:k + 30]
        prompt = retro.label_prompt(part, {t["id"]: tasks.ref(t) for _, t, _ in part})
        got = retro.parse_labels(br.retro_ask(prompt, "sonnet"), [x[0] for x in part])
        labels.update(got); br.save(br.RETRO_LABELS, labels)
    return labels


def _retro_data_only(rows, days):
    """没有能做分析的智能体：只给数据统计，开头写明原因和下一步。"""
    labels = br.load(br.RETRO_LABELS, {})
    head = retro.report(retro.pick(rows, labels, days), days, full=True, cont=lambda t: tasks.members.container_of_task(tasks._me(), t))
    return f"{tasks.tr('retro.no_agent')}\n\n{head}"


def retro_run(days):
    rows = br.retro_rows()
    if not tasks.agents.default_for(tasks._me(), "retro").get("ok"): return _retro_data_only(rows, days)
    try: labels = br.retro_label(rows)
    except br.RetroNoAgent: return _retro_data_only(rows, days)
    except Exception: br.log.exception("retro label failed"); labels = br.load(br.RETRO_LABELS, {})
    now = time.time()
    xs, prev = retro.pick(rows, labels, days, now), retro.pick([r for r in rows], labels, days, now - days * 86400)
    prev = [x for x in prev if x[1]["end"] <= now - days * 86400]
    head = retro.report(xs, days, full=True, cont=lambda t: tasks.members.container_of_task(tasks._me(), t))
    if not xs: return head
    ids = {t["id"] for t, _ in xs}
    ex = [T('{0}（{1}·{2}·{3}）{4}｜原因 {5}｜{6}', tasks.ref(t), t.get('role'), t.get('model'), t.get('effort'), t['title'], retro.cause_of(t['id'], i, labels) or '没标', br.short(i.get('text') or '', 300))
          for t, evs, ib, _ in rows if t["id"] in ids for r in retro.rounds(t, evs, ib) for i in r if retro.cause_of(t["id"], i, labels) not in retro.NOT_REWORK][:40]
    prompt = retro.review_prompt(head, retro.report(prev, days, full=True), ex)
    try: say = br.retro_ask(prompt, "opus")
    except br.RetroNoAgent: return _retro_data_only(rows, days)
    except Exception: br.log.exception("retro review failed"); say = T('（分析没跑成，只有数据。）')
    return T('每周复盘\n{0}\n\n同意哪条就回我，没同意的不改。\n\n{1}', say, head)


def retro_go(days, key):
    if not br.RETRO_BUSY.acquire(blocking=False): return False
    def go():
        try: br.owner_post(br.channels.owner_default(), tasks.gate.SECRET_RE.sub(r"\1***", br.retro_run(days)), key)
        except Exception: br.log.exception("retro failed")
        finally: br.RETRO_BUSY.release()
    tasks.agents.bg_start("yb-bg-retro-" + uuid.uuid4().hex[:8], go)
    return True


def retro_tick(now=None):
    """每周到点复盘一次；任务太少不跑。先记再跑，重启不重发。"""
    c = retro.conf(br.CFG)
    if not c["enabled"] or tasks.quota_paused(): return
    d = tasks.tz.at(now or time.time(), br.CFG)
    if d.weekday() != c["weekday"] or d.hour < c["hour"]: return
    day = d.strftime("%Y-%m-%d")
    if br.load(br.RETRO_LAST, {}).get("last") == day: return
    br.save(br.RETRO_LAST, {"last": day})
    if len(retro.pick(br.retro_rows(), br.load(br.RETRO_LABELS, {}), c["days"])) >= c["min_tasks"]: br.retro_go(c["days"], f"retro{day}")


def schedules_tick():
    """定时任务的到点处理放在单独线程：探针、开运行慢的时候不挡任务线程。最多等 tick_wait_s 秒，快的当拍做完；
    上一拍还没做完就跳过这一拍。"""
    if tasks.quota_paused() or not os.path.isdir(sch.DIR) or not any(f.endswith(".json") for f in os.listdir(sch.DIR)) or not br.SCH_BUSY.acquire(blocking=False): return   # 一个定时任务都没有就不起线程
    def go():
        try: [br.owner_dm(br.channels.owner_default(), a) for a in sch.tick(tasks._me(), upgrading=br.upgrading())]
        except Exception: br.log.exception("schedules tick failed")
        finally: br.SCH_BUSY.release()
    br.start_locked(go, br.SCH_BUSY).join(float((br.CFG.get("schedules") or {}).get("tick_wait_s", 3)))


def freeze_tick():
    """内存紧时冻结任务单元、缓过来解冻（方案 5.4），都私聊告诉主人。这是服务告警，不占主人私聊的限额。"""
    for act, t, why in tasks.freeze_tick():
        msg = {"冻结": T('内存紧，冻结了 {0}（{1}）：{2}。缓过来自动解冻。', tasks.ref(t), t['title'][:30], why),
               "停掉": T('{0}（{1}）{2}，按中断交回。', tasks.ref(t), t['title'][:30], why)}.get(act, T('解冻了 {0}（{1}）：{2}。', tasks.ref(t), t['title'][:30], why))
        br.owner_dm(br.channels.name_in(t.get("origin")), msg)
