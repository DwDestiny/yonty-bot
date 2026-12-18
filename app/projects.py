"""项目的合并、挪仓库和撤销（5.6 写侧）。

Input:  tasks 模块（tk）、project 命令参数、state/projects.json、成员/线/定时/外部触发/群绑定/SkillHub 状态
Output: 预演文字；确认后的一次 projects.json 原子写，以及按 aliases 反复跑都幂等的对齐
Pos:    app/ 下的独立写侧模块，members.py 的 project 命令委托到这里。projects.json 不写墓碑、预演文件、指纹或写前日志；
        合并完成后只靠目标条目 aliases 里的旧短名补齐组织归属、线、触发器、群绑定、SkillHub 挂载和停工。任务、定时、触发记录里的 project 和编号不改写
"""
import json
import logging
import os
import time

LIVE_TRIGGERS = ("active", "paused", "proposed")


def _M(tk): return tk.members


def _join(tk, xs):
    xs = [str(x) for x in xs if str(x or "")]
    return tk.tr("misc.join").join(xs) or tk.tr("common.none")


def _rp(p): return os.path.realpath(os.path.expanduser(str(p or "")))


def _display(tk, key):
    return _M(tk).name_of(tk, key)


def _hook(ctx, name):
    return (ctx or {}).get(name) if isinstance(ctx, dict) else None


def _hooks(ctx):
    return {"notify": _hook(ctx, "notify"), "binding_update": _hook(ctx, "binding_update")}


def _notify(hooks, text):
    fn = (hooks or {}).get("notify")
    if not fn: return
    try: fn(text)
    except Exception: logging.getLogger("bridge").exception("project notify failed")


def _project_arg(tk, raw):
    """命令里的 --project 归一成 projects.json 里的项目名；仓库路径也算。返回 (项目, 错误)。"""
    v = str(raw or "").strip()
    if not v: return "", tk.tr("project.cmd.no_project", project=v, items="")
    if v.startswith(("/", "~")):
        repo, err = tk.check_repo(v)
        if err: return "", err
        v = _M(tk).proj_of(tk, repo)
    v = _M(tk).container_of_name(tk, v)
    if v in _M(tk).pload(tk): return v, ""
    return "", tk.tr("project.cmd.no_project", project=v, items=_join(tk, _M(tk).active_projects(tk)))


def _busy(tk):
    out = {}
    for t in tk.all_tasks():
        if t.get("status") not in tk.ACTIVE + ("pending",): continue
        key = t.get("member") or ""
        if key: out.setdefault(key, []).append(tk.ref(t))
    return out


def _project_tasks(tk, project, unfinished=False):
    out = []
    for t in tk.all_tasks():
        if t.get("project") != project and _M(tk).container_of_task(tk, t) != project: continue
        if unfinished and t.get("status") not in tk.ACTIVE + ("pending",): continue
        out.append(t)
    return out


def _alias_owner(tk, name):
    for project, e in _M(tk).pload(tk).items():
        if name in _M(tk).entry_aliases(e): return project
    return ""


def _cap_detail(tk, m):
    e = _M(tk).effective(tk, m)
    detail = _M(tk)._pc().translate_legacy_tools_detail(e.get("tools") or [])
    caps = list(detail.get("caps") or [])
    caps += ["tool:" + x for x in detail.get("unknown") or []]
    return e, set(caps)


def _read_covered(have, want):
    have = [_rp(x) for x in have or []]
    want = _rp(want)
    return any(want == r or want.startswith(r.rstrip(os.sep) + os.sep) for r in have)


def _widening(tk, old, new):
    """old 换成 new 时权限有没有变宽。仓库归属本身不算（合并是主人显式下令的组织调整）；比显式读、工具能力、MCP、设备、动作。"""
    if not old or not new: return []
    e0, c0 = _cap_detail(tk, old)
    e1, c1 = _cap_detail(tk, new)
    out = []
    if any(not _read_covered(e0.get("read") or [], r) for r in e1.get("read") or []): out.append("read")
    extra = c1 - c0
    if any(x.startswith(("fs.read", "fs.search")) for x in extra): out.append("read")
    if any(x.startswith(("fs.write", "fs.edit", "shell.exec")) for x in extra): out.append("write")
    if any(x == "mcp.use" for x in extra): out.append("mcp")
    if any(x.startswith(("web.", "agent.", "tool:")) for x in extra): out.append("actions")
    if any(x not in set(e0.get("mcp") or []) for x in e1.get("mcp") or []): out.append("mcp")
    if any(x not in set(e0.get("devices") or []) for x in e1.get("devices") or []): out.append("devices")
    if any(x not in set(e0.get("actions") or []) for x in e1.get("actions") or []): out.append("actions")
    return list(dict.fromkeys(out))


def _schedule_widening(tk, sc, old, new):
    """定时任务的读、MCP、工具在建的时候固定；换人只可能把动作、设备的交集放宽。"""
    if not old or not new: return []
    e0, _ = _cap_detail(tk, old)
    e1, _ = _cap_detail(tk, new)
    scope = sc.get("key_spec") or {}
    if not isinstance(scope, dict) or not any(k in scope for k in ("actions", "devices")):
        scope = _schedule_scope_for(tk, sc)
    out = []
    for k, label in (("actions", "actions"), ("devices", "devices")):
        fixed = set(scope.get(k) or [])
        before = fixed & set(e0.get(k) or [])
        after = fixed & set(e1.get(k) or [])
        if after - before: out.append(label)
    return out


def _schedule_scope_for(tk, sc):
    """定时任务建时固定下来的动作/设备范围。文件本来就没有是老形状；读坏直接抛错，不按没有固定范围继续。"""
    p = os.path.join(tk.T.get("schedules", {}).get("dir") or os.path.join(tk.ROOT, "state", "schedules"), str(sc.get("id")), "scope.json")
    if not os.path.exists(p): return {}
    with open(p, encoding="utf-8") as f: return json.load(f)


def _line_project(s):
    ln = (s or {}).get("line") or {}
    return ln.get("project") or (s or {}).get("project") or ""


def _open_lines(tk, project, container=False):
    """project 名下开着的线。container=True 按归属容器算（撤项目：合并前开在旧仓库的线一起收）；默认精确短名（合并转移只动源项目的线）。"""
    M = _M(tk)
    if container: return [s for s in M.lines(tk, open_only=True) if M.container_of_name(tk, _line_project(s)) == M.container_of_name(tk, project)]
    return [s for s in M.lines(tk, open_only=True) if _line_project(s) == project]


def _member_mark(m):
    x = (m or {}).get("retire_after")
    if isinstance(x, dict): return str(x.get("project") or ""), str(x.get("source") or "")
    return (str(x or ""), "") if x else ("", "")


def _set_mark(target, source):
    return {"project": target, "source": source, "at": time.time()}


def _align_members(tk, target, source):
    """成员组织归属的原子一步：项目名、源负责人降层、直属下级改汇报一起在 members.json 一次写。返回源负责人键。
    负责人只认条目里记着、合并时被打上“活完就退”标记的主负责人（_execute_merge 在条目还在时记下）；其余成员一律只换归属，
    不按上级是谁猜——源没有主负责人时成员的上级缺省就是主人，猜了会把普通成员全当成多余负责人退场。"""
    M = _M(tk)
    ms0 = [m for _, m in M.rows(tk)]
    source_ms = [m for m in ms0 if m.get("status") == "active" and m.get("project") == source]
    marked = [m["name"] for m in ms0 if _member_mark(m)[0] == target and (not _member_mark(m)[1] or _member_mark(m)[1] == source)]
    leads = sorted(set(marked))
    lead = M.lead_of(tk, target)
    lead_key = (lead or {}).get("name") or ""
    busy = _busy(tk)
    need = bool(source_ms)
    if lead_key:
        for key in leads:
            m = M.get(tk, key) or {}
            if m.get("status") == "active" and busy.get(key) and (m.get("parent") or "") != lead_key: need = True
        for m in ms0:
            if m.get("status") == "active" and (m.get("parent") or "") in leads and (m.get("parent") or "") != lead_key: need = True
    if need:
        with M.editing(tk) as (ms, d):
            for key, m in ms.items():
                if m.get("status") == "active" and m.get("project") == source:
                    m["project"] = target
            for key in leads:
                m = ms.get(key)
                if not m or m.get("status") != "active": continue
                if lead_key and busy.get(key): m["parent"] = lead_key
            if lead_key:
                for m in ms.values():
                    if m.get("status") == "active" and (m.get("parent") or "") in leads:
                        m["parent"] = lead_key
    return leads


def _reconcile_line_members(tk, line, old_key, new_key):
    M = _M(tk)
    with M.editing(tk) as (ms, d):
        old = ms.get(old_key)
        if old and old_key != new_key and old.get("line") == line: old["line"] = ""
        new = ms.get(new_key)
        if new and not new.get("line"): new["line"] = line


def _transfer_lines(tk, source, target, hooks=None):
    """源项目还开着的线转给目标主负责人；转过去权限变宽的先收线。重复跑会把半完成的一步补齐。"""
    M = _M(tk)
    lead = M.lead_of(tk, target)
    if not lead: return []
    notes = []
    for s in _open_lines(tk, source):
        ln = s["line"]
        name, repo, old_key = s.get("thing") or "", ln.get("repo") or "", ln.get("member") or ""
        old = M.get(tk, old_key) if old_key else None
        wid = _widening(tk, old, lead) if old else []
        if wid:
            if ln.get("open"):
                why = tk.tr("project.align.line_widened", line=name, items=_join(tk, wid))
                M.line_close(tk, repo, name, why)
                text = tk.tr("project.note.line_closed", line=name, project=target, items=_join(tk, wid))
                notes.append(text); _notify(hooks, text)
            continue
        if old_key != lead["name"]: M.line_set_member(tk, repo, name, lead["name"])
        _reconcile_line_members(tk, name, old_key, lead["name"])
    return notes


def _transfer_schedules(tk, member, target, hooks=None):
    M = _M(tk)
    lead = M.lead_of(tk, target)
    if not lead: return []
    sch = tk._mod("scheduler")
    notes = []
    for sc in M._sched(tk):
        if sc.get("member") != member or sc.get("status") not in LIVE_TRIGGERS: continue
        old = M.get(tk, member)
        wid = _schedule_widening(tk, sc, old, lead)
        if wid:
            if sc.get("status") != "paused":
                sch.stop_schedule(tk, sc["id"], by=tk.plabel("actor", "system", "zh"), why=tk.tr("project.align.trigger_widened", items=_join(tk, wid)))
                text = tk.tr("project.note.schedule_stopped", ref=sc["ref"], project=target, items=_join(tk, wid))
                notes.append(text); _notify(hooks, text)
            continue
        if sc.get("member") != lead["name"]: sch.patch(tk, sc["id"], member=lead["name"])
    return notes


def _transfer_watches(tk, member, target, hooks=None):
    M = _M(tk)
    lead = M.lead_of(tk, target)
    if not lead: return []
    wh = tk._mod("webhook")
    notes = []
    for w in wh.watches(tk.ROOT):
        if w.get("member") != member or w.get("status") not in LIVE_TRIGGERS: continue
        old = M.get(tk, member)
        wid = _widening(tk, old, lead) if old else []
        if wid:
            if w.get("status") != "paused":
                wh.set_status(tk.ROOT, w["ref"], "stopped", by=tk.plabel("actor", "system", "zh"), why=tk.tr("project.align.trigger_widened", items=_join(tk, wid)))
                text = tk.tr("project.note.watch_stopped", ref=w["ref"], project=target, items=_join(tk, wid))
                notes.append(text); _notify(hooks, text)
            continue
        if w.get("member") != lead["name"]: wh.assign_member(tk.ROOT, w["ref"], lead["name"])
    return notes


def _read_bindings(tk):
    """群绑定状态。文件不存在就是还没有绑定；存在但读坏、形状不对直接抛错，合并写侧不按“没有绑定”继续。"""
    path = os.path.join(tk.ROOT, "state", "bindings.json")
    if not os.path.exists(path): return {}, path
    try:
        with open(path, encoding="utf-8") as f: d = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as x:   # 不是合法 JSON：用能看懂的话拒，不抛原始解析异常
        raise ValueError(tk.tr("project.cmd.bindings_bad")) from x
    if not isinstance(d, dict): raise ValueError(tk.tr("project.cmd.bindings_bad"))
    return d, path


def _retarget_bindings(tk, source, target, hooks=None):
    d, path = _read_bindings(tk)
    hit = [k for k, v in d.items() if v == source]
    if not hit: return []
    changes = {}
    for k in hit:
        if target is None: d.pop(k, None); changes[k] = None
        else: d[k] = target; changes[k] = target
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tk.fsio.write_json(path, d, 1)
    fn = (hooks or {}).get("binding_update")
    if fn: fn(changes)
    return hit


def _mount_state(tk):
    hub = tk._mod("skillhub")
    try: return hub, hub.load(tk)
    except (OSError, ValueError): return hub, {"mounts": {}}


def _retarget_mounts(tk, source, target):
    hub, st0 = _mount_state(tk)
    if not any((m or {}).get("project") == source for m in (st0.get("mounts") or {}).values()): return [], []
    moved, dropped = [], []
    with hub._SecureLock(hub.lock_path(tk)):
        st = hub.load(tk)
        mounts = st.setdefault("mounts", {})
        for key, m in sorted(list(mounts.items())):
            if not isinstance(m, dict) or m.get("project") != source: continue
            name = m.get("name") or key.rsplit("/", 1)[-1]
            mounts.pop(key, None)
            newkey = target + "/" + name
            if target and newkey not in mounts:
                mounts[newkey] = dict(m, project=target)
                moved.append(name)
            else:
                dropped.append(name)
        hub.save(tk, st)
    return moved, dropped


def _clear_mounts(tk, project, repos=()):
    hub, st0 = _mount_state(tk)
    if not any((m or {}).get("project") == project for m in (st0.get("mounts") or {}).values()): return []
    removed = []
    with hub._SecureLock(hub.lock_path(tk)):
        st = hub.load(tk)
        mounts = st.setdefault("mounts", {})
        for key, m in sorted(list(mounts.items())):
            if not isinstance(m, dict) or m.get("project") != project: continue
            name = m.get("name") or key.rsplit("/", 1)[-1]
            mounts.pop(key, None)
            removed.append(name)
            target = os.path.join(hub.hub(tk), name)
            for repo in repos or []:
                hub.remove_link_result(repo, name, target)
        hub.save(tk, st)
    return removed


def _pause_container(tk, project):
    for t in tk.all_tasks():
        if _M(tk).container_of_task(tk, t) != project or t.get("schedule"): continue
        if t.get("status") == "running" and t.get("exec") != "cloud":
            tk.update(t["id"], status="waiting", held=True)
            tk.stop(t)


def _spread_hold(tk, source, target, hooks=None):
    tm = tk._mod("team")
    if not tm.held(source): return []
    tm.set_held(target, True)
    tm.set_held(source, False)
    _pause_container(tk, target)
    text = tk.tr("project.note.hold_spread", source=source, project=target)
    _notify(hooks, text)
    return [text]


def _clear_mark(tk, key):
    with _M(tk).editing(tk) as (ms, d):
        if key in ms: ms[key].pop("retire_after", None)


def _finish_marked(tk, key, hooks=None):
    """带“活完就退”标记的源负责人：权限更宽会出事的资产先转/停，没活了退场；已经退了但上次断在收尾的，把收尾补完。"""
    M = _M(tk)
    m = M.get(tk, key)
    if not m: return []
    target, source = _member_mark(m)
    if not target: return []
    notes = []
    if m.get("status") == "retired":
        left = M.revoke_scopes(tk, key)[1]
        M.stop_triggers(tk, key)
        _clear_mark(tk, key)
        return notes
    if m.get("status") != "active": return []
    busy = _busy(tk).get(key) or []
    if busy: return []
    lead = M.lead_of(tk, target)
    if lead:
        if source: notes += _transfer_lines(tk, source, target, hooks)
        notes += _transfer_schedules(tk, key, target, hooks)
        notes += _transfer_watches(tk, key, target, hooks)
    ok, msg = M.retire(tk, key, {}, tk.tr("project.align.retire_why", project=target))
    if ok: _clear_mark(tk, key)
    return notes


def finish_retirements(tk, hooks=None):
    """扫一遍所有“活完就退”的成员。任务收尾那拍和服务启动都走这里。"""
    M, out = _M(tk), []
    marked = [(k, m) for k, m in M.rows(tk) if _member_mark(m)[0]]
    if not marked: return out
    p = M.pload(tk)
    for key, m in marked:
        target, source = _member_mark(m)
        if source and m.get("status") == "active" and source not in M.entry_aliases(p.get(target) or {}):
            # 标记先于 projects.json 落盘：打完标记就崩的，合并没发生，不许照标记退；隔一分钟还没并进去就当作废清掉（正在合并的那一刻不清）
            x = m.get("retire_after")
            if target in p and source in p and isinstance(x, dict) and time.time() - float(x.get("at") or 0) > 60: _clear_mark(tk, key)
            continue
        out += _finish_marked(tk, key, hooks)
    return out


def _secret_rows_exact(tk, project):
    """按所写短名读密钥表，不经过别名归并：合并/撤销要分清项目自己和各个旧短名。只给项目生命周期钩子用。"""
    return (tk.psecrets._read(tk, project) or {}).get("secrets") or {}


def _secret_scan(tk, project, aliases=()):
    """项目和各个旧短名名下的密钥名（带所属短名前缀，绝不带值）。坏文件不阻塞撤销：坏的名字单列出来。"""
    names, broken = [], []
    for name in dict.fromkeys([project] + list(aliases or [])):
        try: names += [name + "/" + k for k in sorted(_secret_rows_exact(tk, name))]
        except tk.psecrets.SecretStoreError: broken.append(name)
    return sorted(names), broken


def _merge_secrets(tk, target, source):
    """并项目/对齐时的密钥一步：源文件坏了只回一条“没并进”，别的对齐步骤和别的项目照常。返回回执行。"""
    try:
        count = len(_secret_rows_exact(tk, source))
        moved = tk.psecrets.merge(tk, source, target)
    except tk.psecrets.SecretStoreError as e:
        key = "project.note.secrets_drop_failed" if e.code == "drop_failed" else "project.note.secrets_stuck"   # 目标已经写好、只是源目录没删净：不说“没并进”
        return [tk.tr(key, source=source, target=target, why=str(e))]
    if moved: return [tk.tr("project.note.secrets_merged", target=target, items=_join(tk, moved))]
    if count: return [tk.tr("project.note.secrets_merged_plain", target=target, n=count)]
    return []


def _align_alias(tk, target, source, hooks=None):
    notes = []
    notes += _merge_secrets(tk, target, source)
    notes += _spread_hold(tk, source, target, hooks)
    leads = _align_members(tk, target, source)
    notes += _transfer_lines(tk, source, target, hooks)
    for key in leads:
        notes += _transfer_schedules(tk, key, target, hooks)
        notes += _transfer_watches(tk, key, target, hooks)
    chats = _retarget_bindings(tk, source, target, hooks)
    if chats: notes.append(tk.tr("project.note.bindings", items=_join(tk, chats), project=target))
    moved, dropped = _retarget_mounts(tk, source, target)
    if moved: notes.append(tk.tr("project.note.skills_moved", items=_join(tk, moved), project=target))
    if dropped: notes.append(tk.tr("project.note.skills_dropped", items=_join(tk, dropped), project=target))
    for key in leads: notes += _finish_marked(tk, key, hooks)
    return notes


def align(tk, hooks=None):
    """按 projects.json 的 aliases 补齐合并后的世界。只做已经能从别名确认的事；每一步幂等，服务启动、project 命令开头和命令执行后都跑。"""
    out = []
    for target, e in _M(tk).pload(tk).items():
        for source in _M(tk).entry_aliases(e):
            if source and source != target: out += _align_alias(tk, target, source, hooks)
    out += finish_retirements(tk, hooks)
    return out


def _write_merge(tk, target, source):
    M = _M(tk)
    with M._plock(tk):
        p = M.pload(tk)
        tgt, src = dict(p.get(target) or {}), dict(p.get(source) or {})
        repos = list(dict.fromkeys([_rp(x) for x in M.entry_repos(tgt)] + [_rp(x) for x in M.entry_repos(src)]))
        aliases = []
        for x in list(M.entry_aliases(tgt)) + [source] + list(M.entry_aliases(src)):
            if x and x != target and x not in aliases: aliases.append(x)
        p[target] = dict(tgt, repos=repos, repo=repos[0], aliases=aliases)
        p.pop(source, None)
        M.psave(tk, p)


def _write_move(tk, target, source, repo):
    M = _M(tk)
    real = _rp(repo)
    with M._plock(tk):
        p = M.pload(tk)
        tgt, src = dict(p.get(target) or {}), dict(p.get(source) or {})
        trepos = [_rp(x) for x in M.entry_repos(tgt)]
        if real not in trepos: trepos.append(real)
        srepos = [x for x in [_rp(x) for x in M.entry_repos(src)] if x != real]
        p[target] = dict(tgt, repos=trepos, repo=trepos[0])
        if srepos:
            p[source] = dict(src, repos=srepos, repo=srepos[0])
        else:
            aliases = []
            for x in list(M.entry_aliases(tgt)) + [source] + list(M.entry_aliases(src)):
                if x and x != target and x not in aliases: aliases.append(x)
            p[target]["aliases"] = aliases
            p.pop(source, None)
        M.psave(tk, p)


def _write_withdraw(tk, project):
    M = _M(tk)
    with M._plock(tk):
        p = M.pload(tk)
        p.pop(project, None)
        M.psave(tk, p)


def _write_split(tk, project, source, repo):
    """仓库和短名从 project 条目里拿出来：source 自己成一条（没有主负责人，要重新指定）。编号归属自动算回去，记录永不改写。"""
    M = _M(tk)
    real = _rp(repo)
    with M._plock(tk):
        p = M.pload(tk)
        tgt = dict(p.get(project) or {})
        repos = [r for r in M.entry_repos(tgt) if _rp(r) != real]
        aliases = [a for a in M.entry_aliases(tgt) if a != source]
        tgt["repos"] = repos
        if repos: tgt["repo"] = repos[0]
        if aliases: tgt["aliases"] = aliases
        else: tgt.pop("aliases", None)
        p[project] = tgt
        p[source] = {"repo": repo, "repos": [repo], "by": "split", "at": time.time()}
        M.psave(tk, p)


def _source_container(tk, repo):
    real = _rp(repo)
    for name, e in _M(tk).pload(tk).items():
        if real in [_rp(x) for x in _M(tk).entry_repos(e)]: return name, e
    return "", {}


def _trigger_rows(tk, project, member=""):
    M = _M(tk)
    schs = [x for x in M._sched(tk) if x.get("status") in LIVE_TRIGGERS and (x.get("project") == project or (member and x.get("member") == member))]
    watches = [x for x in tk._mod("webhook").watches(tk.ROOT) if x.get("status") in LIVE_TRIGGERS and (x.get("project") == project or (member and x.get("member") == member))]
    return schs, watches


def _binding_rows(tk, project):
    d, _ = _read_bindings(tk)
    return sorted(k for k, v in d.items() if v == project)


def _mount_rows(tk, project):
    hub, st = _mount_state(tk)
    return sorted((m.get("name") or "") for m in (st.get("mounts") or {}).values() if isinstance(m, dict) and m.get("project") == project)


def _base_plan(kind, target):
    return {"kind": kind, "project": target, "refusals": [], "noop": False, "repos": [], "aliases": [], "roster": [], "children": [],
            "lead_name": "", "lead_busy": [], "active": [], "lines": [], "lines_close": [], "schedules": [], "schedules_stop": [], "watches": [], "watches_stop": [],
            "bindings": [], "skills": [], "skills_drop": [], "discard": [], "held": False, "repo": "", "source": "", "source_left": False}


def _one_source(tk, source_raw, plan):
    """--source 是可重复参数，命令行交给服务的是列表：写了不止一个就拒，一个就取出那一个。merge 和 split 共用，不许各自 str()。"""
    if isinstance(source_raw, (list, tuple)):
        if len([x for x in source_raw if str(x or "").strip()]) > 1:
            plan["refusals"].append(tk.tr("project.cmd.multi_source"))
            return ""
        source_raw = source_raw[0] if source_raw else ""
    return str(source_raw or "").strip()


def plan_merge(tk, target_raw, source_raw, kind="merge"):
    M = _M(tk)
    target, err = _project_arg(tk, target_raw)
    plan = _base_plan(kind, target or str(target_raw or ""))
    plan["source"] = _one_source(tk, source_raw, plan)
    if plan["refusals"]: return plan
    if err: plan["refusals"].append(err); return plan
    source_raw = plan["source"]
    tgt_e = M.pload(tk).get(target) or {}
    if source_raw in M.entry_aliases(tgt_e):
        plan.update(noop=True, source=source_raw)
        return plan
    source = source_raw if source_raw in M.pload(tk) else ""
    if not source:
        plan["refusals"].append(tk.tr("project.cmd.no_source", source=source_raw)); return plan
    if source == target:
        plan["refusals"].append(tk.tr("project.cmd.same_project")); return plan
    p = M.pload(tk)
    src_e = p[source]
    plan["source"] = source
    plan["repos"] = [r for r in [_rp(x) for x in M.entry_repos(src_e)] if r not in [_rp(x) for x in M.entry_repos(tgt_e)]]
    aliases = []
    for x in [source] + list(M.entry_aliases(src_e)):
        if x and x != target and x not in aliases and x not in M.entry_aliases(tgt_e): aliases.append(x)
    plan["aliases"] = aliases
    for a in aliases:
        if a in p and a not in (source, target): plan["refusals"].append(tk.tr("project.cmd.alias_clash", name=a, project=a))
    owners = M._projects_cached(tk)[1]
    for r in M.entry_repos(src_e):
        owner = owners.get(_rp(r), "")
        if owner and owner not in (source, target): plan["refusals"].append(tk.tr("project.cmd.repo_clash", repo=r, project=owner))
    tlead = M.lead_of(tk, target)
    if not tlead: plan["refusals"].append(tk.tr("project.cmd.target_no_lead", project=target))
    slead_key = (src_e.get("lead") or "").strip()
    slead = M.get(tk, slead_key) if slead_key else None
    busy = _busy(tk)
    if slead and slead.get("status") == "active":
        plan["lead_name"] = M.display(slead)
        plan["lead_busy"] = busy.get(slead["name"]) or []
        kids = [m for m in M.live(tk, source) if M.parent_of(tk, m) == slead["name"]]
        plan["children"] = [M.display(x) for x in kids]
        if tlead:
            md, ms, mt = M.limits(tk)
            if len(M.children(tk, tlead["name"])) + len(kids) + (1 if plan["lead_busy"] else 0) > ms:
                plan["refusals"].append(tk.tr("project.cmd.too_many_subs", project=target, count=ms))
            if plan["lead_busy"] and M.depth(tk, tlead) + 1 > md:
                plan["refusals"].append(tk.tr("project.cmd.too_deep", project=target, count=md))
            for kid in kids:
                if err2 := M.guard(tk, tlead["name"], move=kid["name"]):
                    if err2 not in plan["refusals"]: plan["refusals"].append(err2)
    plan["roster"] = [M.display(m) for m in M.live(tk, source)]
    plan["active"] = [tk.ref(t) for t in _project_tasks(tk, source, unfinished=True)]
    for key in ("workflow", "accept_agent"):
        if src_e.get(key): plan["discard"].append(f"{key}={tk.members._shown_misc(tk, src_e[key])}")   # 存盘机器词（内置/默认）显示按语言
    plan["held"] = bool(tk._mod("team").held(source))
    for s in _open_lines(tk, source):
        name = s.get("thing") or ""
        old = M.get(tk, (s["line"] or {}).get("member") or "")
        if old and tlead and _widening(tk, old, tlead): plan["lines_close"].append(name)
        else: plan["lines"].append(name)
    if slead:
        schs = [x for x in M._sched(tk) if x.get("status") in LIVE_TRIGGERS and x.get("member") == slead["name"]]
        watches = [x for x in tk._mod("webhook").watches(tk.ROOT) if x.get("status") in LIVE_TRIGGERS and x.get("member") == slead["name"]]
        for sc in schs:
            (plan["schedules_stop"] if _schedule_widening(tk, sc, slead, tlead) else plan["schedules"]).append(sc["ref"])
        for w in watches:
            (plan["watches_stop"] if _widening(tk, slead, tlead) else plan["watches"]).append(w["ref"])
    plan["bindings"] = _binding_rows(tk, source)
    mounts = _mount_rows(tk, source)
    target_mounts = set(_mount_rows(tk, target))
    plan["skills"] = [x for x in mounts if x not in target_mounts]
    plan["skills_drop"] = [x for x in mounts if x in target_mounts]
    return plan


def plan_move(tk, target_raw, repo_raw):
    M = _M(tk)
    raw = str(target_raw or "").strip()
    if raw and not raw.startswith(("/", "~")) and raw not in M.pload(tk):
        owner = M.container_of_name(tk, raw)
        if owner and owner != raw and owner in M.pload(tk):
            plan = _base_plan("move-repo", raw)
            plan["refusals"].append(tk.tr("project.cmd.move_to_alias", name=raw, project=owner))
            return plan
    target, err = _project_arg(tk, target_raw)
    plan = _base_plan("move-repo", target or str(target_raw or ""))
    if err: plan["refusals"].append(err); return plan
    repo, err = tk.check_repo(str(repo_raw or ""))
    if err: plan["refusals"].append(err); return plan
    plan["repo"] = repo
    source, src_e = _source_container(tk, repo)
    if not source:
        plan["repos"] = [repo]
        return plan
    if source == target:
        plan["noop"] = True
        return plan
    if len(M.entry_repos(src_e)) <= 1:
        got = plan_merge(tk, target, source, kind="move-repo")
        got["repo"] = repo
        return got
    plan.update(source=source, repos=[repo], source_left=True)
    return plan


def plan_split(tk, target_raw, source_raw, repo_raw):
    """拆回来：仓库和短名从 project 拿出来，source 自己成一个项目。退了场的负责人不自动请回。"""
    M = _M(tk)
    target, err = _project_arg(tk, target_raw)
    plan = _base_plan("split", target or str(target_raw or ""))
    plan["source"] = _one_source(tk, source_raw, plan)
    if plan["refusals"]: return plan   # --source 写了两遍：不往下算，免得把列表当成短名去比
    if err: plan["refusals"].append(err); return plan
    source = plan["source"]
    if not source:
        plan["refusals"].append(tk.tr("project.cmd.split_no_source")); return plan
    if source in M.pload(tk):
        plan["refusals"].append(tk.tr("project.cmd.split_source_exists", source=source)); return plan
    repo, err = tk.check_repo(str(repo_raw or ""))
    if err: plan["refusals"].append(err); return plan
    plan["repo"] = repo
    tgt_e = M.pload(tk).get(target) or {}
    repos = [_rp(x) for x in M.entry_repos(tgt_e)]
    if _rp(repo) not in repos:
        plan["refusals"].append(tk.tr("project.cmd.split_repo_not_in", repo=repo, project=target)); return plan
    if len(repos) <= 1:
        plan["refusals"].append(tk.tr("project.cmd.split_last_repo", project=target)); return plan
    if source not in M.entry_aliases(tgt_e) and M.container_of_name(tk, source) != target:
        plan["refusals"].append(tk.tr("project.cmd.split_name_not_in", source=source, project=target)); return plan
    plan["aliases"] = [source]
    plan["repos"] = [repo]
    return plan


def plan_withdraw(tk, target_raw):
    """撤销只认 projects.json 里的精确条目。条目已经没了但成员档案还留着这个项目名时，按上次撤到一半继续补；全都退干净了就是幂等 no-op。"""
    M = _M(tk)
    raw = str(target_raw or "").strip()
    target = raw if raw in M.pload(tk) else ""
    plan = _base_plan("withdraw", target or raw)
    all_ms = [m for _, m in M.rows(tk) if m.get("project") == raw or M.container_of_member(tk, m) == raw]
    if not target:
        if not all_ms:
            plan["refusals"].append(tk.tr("project.cmd.no_project", project=raw, items=_join(tk, M.active_projects(tk)))); return plan
        target = raw; plan["project"] = raw
        if not any(m.get("status") == "active" for m in all_ms):
            plan["noop"] = True; return plan
    active = [tk.ref(t) for t in _project_tasks(tk, target, unfinished=True)]
    member_keys = [m["name"] for m in M.live_in_container(tk, target)]
    member_active = []
    busy = _busy(tk)
    for key in member_keys: member_active += busy.get(key) or []
    active = sorted(set(active + member_active))
    plan["active"] = active
    if active: plan["refusals"].append(tk.tr("project.cmd.withdraw_active", items=_join(tk, active)))
    plan["roster"] = [M.display(m) for m in M.live_in_container(tk, target)]
    plan["lines"] = [s.get("thing") or "" for s in _open_lines(tk, target, container=True)]
    schs = [x for x in M._sched(tk) if x.get("status") in LIVE_TRIGGERS]
    watches = [x for x in tk._mod("webhook").watches(tk.ROOT) if x.get("status") in LIVE_TRIGGERS]
    member_set = set(member_keys)
    plan["schedules"] = sorted({x["ref"] for x in schs if x.get("project") == target or x.get("member") in member_set})
    plan["watches"] = sorted({x["ref"] for x in watches if x.get("project") == target or x.get("member") in member_set})
    plan["bindings"] = _binding_rows(tk, target)
    plan["skills"] = _mount_rows(tk, target)
    entry = M.pload(tk).get(target) or {}
    plan["withdraw_aliases"] = list(M.entry_aliases(entry))   # 撤销是连旧短名一起删：不放进 plan["aliases"]（那是“将写进 aliases”），预演不说反
    plan["secrets"], plan["secrets_broken"] = _secret_scan(tk, target, plan["withdraw_aliases"])
    return plan


def _rows_preview(tk, plan):
    rows = []
    if plan.get("refusals") and (plan["kind"] == "merge" and not (plan.get("project") and plan.get("source")) or plan["kind"] == "move-repo" and not (plan.get("project") and plan.get("repo")) or plan["kind"] in ("withdraw", "split") and not plan.get("project")):
        what = tk.tr("project.preview.what.bare")   # 拒绝的预演不许带空名（“把  并入 。”）
    else:
        what = tk.tr("project.preview.what." + plan["kind"], project=plan.get("project") or "", source=plan.get("source") or "", repo=plan.get("repo") or "")
    rows.append(tk.tr("project.preview.title", what=what))
    if plan.get("noop"):
        rows.append(tk.tr("project.preview.noop"))
        return "\n".join(rows)
    for r in plan.get("refusals") or []: rows.append(tk.tr("project.preview.refusal", why=r))
    if plan.get("repos"): rows.append(tk.tr("project.preview.repos", items=_join(tk, plan["repos"]), project=plan["project"]))
    if plan.get("repo") and plan["kind"] == "move-repo" and not plan.get("source_left"): rows.append(tk.tr("project.preview.repo", repo=plan["repo"], project=plan["project"]))
    if plan.get("repo") and plan.get("source_left"): rows.append(tk.tr("project.preview.repo_keep", repo=plan["repo"], project=plan["project"], source=plan["source"]))
    if plan.get("aliases"): rows.append(tk.tr("project.preview.aliases", items=_join(tk, plan["aliases"])))
    if plan.get("roster"):
        key = "project.preview.members_retire" if plan["kind"] == "withdraw" else "project.preview.members"
        rows.append(tk.tr(key, items=_join(tk, plan["roster"]), project=plan["project"]))
    if plan.get("lead_name"):
        key = "project.preview.lead_demote" if plan.get("lead_busy") else "project.preview.lead_retire"
        rows.append(tk.tr(key, name=plan["lead_name"], project=plan["project"], tasks=_join(tk, plan.get("lead_busy") or [])))
    if plan.get("children"): rows.append(tk.tr("project.preview.children", items=_join(tk, plan["children"]), project=plan["project"]))
    if plan.get("lines"):
        key = "project.preview.lines_close_withdraw" if plan["kind"] == "withdraw" else "project.preview.lines"
        rows.append(tk.tr(key, items=_join(tk, plan["lines"]), project=plan["project"]))
    if plan.get("lines_close"): rows.append(tk.tr("project.preview.lines_close", items=_join(tk, plan["lines_close"])))
    if plan.get("schedules"):
        key = "project.preview.schedules_stop_withdraw" if plan["kind"] == "withdraw" else "project.preview.schedules"
        rows.append(tk.tr(key, items=_join(tk, plan["schedules"]), project=plan["project"]))
    if plan.get("schedules_stop"): rows.append(tk.tr("project.preview.schedules_stop", items=_join(tk, plan["schedules_stop"])))
    if plan.get("watches"):
        key = "project.preview.watches_stop_withdraw" if plan["kind"] == "withdraw" else "project.preview.watches"
        rows.append(tk.tr(key, items=_join(tk, plan["watches"]), project=plan["project"]))
    if plan.get("watches_stop"): rows.append(tk.tr("project.preview.watches_stop", items=_join(tk, plan["watches_stop"])))
    if plan.get("bindings"):
        key = "project.preview.bindings_unbind" if plan["kind"] == "withdraw" else "project.preview.bindings"
        rows.append(tk.tr(key, items=_join(tk, plan["bindings"]), project=plan["project"]))
    if plan.get("skills"):
        key = "project.preview.skills_clear" if plan["kind"] == "withdraw" else "project.preview.skills"
        rows.append(tk.tr(key, items=_join(tk, plan["skills"]), project=plan["project"]))
    if plan.get("skills_drop"): rows.append(tk.tr("project.preview.skills_drop", items=_join(tk, plan["skills_drop"])))
    if plan.get("secrets"): rows.append(tk.tr("project.note.secrets_withdraw_preview", items=_join(tk, plan["secrets"])))
    for name in plan.get("secrets_broken") or []: rows.append(tk.tr("project.note.secrets_withdraw_broken", project=name))
    if plan.get("discard"): rows.append(tk.tr("project.preview.discard", items=_join(tk, plan["discard"])))
    if plan.get("active"):
        key = "project.preview.active_block" if plan["kind"] == "withdraw" else "project.preview.active"
        rows.append(tk.tr(key, items=_join(tk, plan["active"])))
    if plan.get("held"): rows.append(tk.tr("project.preview.held", source=plan.get("source") or "", project=plan.get("project") or ""))
    if plan["kind"] == "merge" and not plan.get("noop"): rows.append(tk.tr("project.preview.split_hint"))
    if not plan.get("refusals"):
        rows.append(tk.tr("project.preview.safe"))
        rows.append(tk.tr("project.preview.confirm"))
    return "\n".join(rows)


def preview_text(tk, plan):
    return _rows_preview(tk, plan)


def _done_text(tk, plan, notes):
    key = "project.done." + plan["kind"]
    rows = [tk.tr(key, project=plan.get("project") or "", source=plan.get("source") or "", repo=plan.get("repo") or "")]
    rows += [x for x in notes if x]
    if plan["kind"] in ("merge", "move-repo"): rows.append(tk.tr("project.done.split_hint"))
    rows.append(tk.tr("project.done.numbers"))
    return "\n".join(rows)


def _execute_merge(tk, plan, hooks):
    if plan.get("noop"): return True, tk.tr("project.done.noop")
    target, source = plan["project"], plan["source"]
    M = _M(tk)
    absorbed = plan["kind"] == "merge" or not plan.get("source_left")
    if absorbed:
        slead_key = ((M.pload(tk).get(source) or {}).get("lead") or "").strip()   # 条目还在时记下主负责人：写完之后条目没了，只能靠标记认
        slead = M.get(tk, slead_key) if slead_key else None
        if slead and slead.get("status") == "active" and not _member_mark(slead)[0]:
            with M.editing(tk) as (ms, d):
                m = ms.get(slead_key)
                if m and m.get("status") == "active" and not _member_mark(m)[0]:
                    m["retire_after"] = _set_mark(target, source)
    if plan["kind"] == "merge": _write_merge(tk, target, source)
    else: _write_move(tk, target, source, plan.get("repo") or (plan.get("repos") or [""])[-1])
    notes = align(tk, hooks)
    return True, _done_text(tk, plan, notes)


def _force_retire(tk, key, why):
    M = _M(tk)
    m = M.get(tk, key)
    if not m or m.get("status") != "active": return False
    M.patch(tk, key, status="retired", retired=time.time(), retire_why=why[:200])
    left = M.revoke_scopes(tk, key)[1]
    M.stop_triggers(tk, key)
    M._retired_decided(tk, key, why[:200], left)
    return True


def withdraw_cleanup(tk, project, hooks=None, repos=()):
    """撤项目的可重跑清理：触发停、线收、绑定解、SkillHub 清、成员退。条目不在这里删，全部收干净后由调用方最后删。"""
    M = _M(tk)
    notes = []
    member_keys = [m["name"] for m in M.live_in_container(tk, project)]
    member_set = set(member_keys)
    sch = tk._mod("scheduler")
    for sc in M._sched(tk):
        if sc.get("status") in LIVE_TRIGGERS and (sc.get("project") == project or sc.get("member") in member_set):
            sch.stop_schedule(tk, sc["id"], by=tk.plabel("actor", "system", "zh"), why=tk.tr("project.withdraw.stop_why", project=project))
    wh = tk._mod("webhook")
    for w in wh.watches(tk.ROOT):
        if w.get("status") in LIVE_TRIGGERS and (w.get("project") == project or w.get("member") in member_set):
            wh.set_status(tk.ROOT, w["ref"], "stopped", by=tk.plabel("actor", "system", "zh"), why=tk.tr("project.withdraw.stop_why", project=project))
    for s in _open_lines(tk, project, container=True):
        M.line_close(tk, (s["line"] or {}).get("repo") or "", s.get("thing") or "", tk.tr("project.withdraw.stop_why", project=project))
    chats = _retarget_bindings(tk, project, None, hooks)
    if chats: notes.append(tk.tr("project.note.bindings_unbound", items=_join(tk, chats), project=project))
    skills = _clear_mounts(tk, project, repos)
    if skills: notes.append(tk.tr("project.note.skills_cleared", items=_join(tk, skills), project=project))
    entry = M.pload(tk).get(project) or {}
    aliases = list(M.entry_aliases(entry))
    gone = tk.psecrets.forget(tk, project, *aliases)   # 回执列 forget 实际删掉的清单
    if gone: notes.append(tk.tr("project.note.secrets_withdraw", items=_join(tk, gone)))
    tk._mod("perms").forget_project(tk, project)
    why = tk.tr("project.withdraw.retire_why", project=project)
    for key in member_keys: _force_retire(tk, key, why)
    tm = tk._mod("team")
    names = [project] + list(M.entry_aliases(M.pload(tk).get(project) or {}))
    cleared = [n for n in names if tm.held(n) or n in (tm.load().get("notes") or {})]
    for n in names: tm.clear_project(n)
    if cleared: notes.append(tk.tr("project.note.hold_cleared", items=_join(tk, sorted(set(cleared))), project=project))
    return notes


def _execute_withdraw(tk, plan, hooks):
    if plan.get("noop"): return True, tk.tr("project.done.noop")
    project = plan["project"]
    entry = _M(tk).pload(tk).get(project) or {}
    notes = withdraw_cleanup(tk, project, hooks, _M(tk).entry_repos(entry))
    _write_withdraw(tk, project)
    return True, _done_text(tk, plan, notes) + "\n" + tk.tr("project.done.withdraw_numbering")


def _execute_split(tk, plan, hooks):
    if plan.get("noop"): return True, tk.tr("project.done.noop")
    try: tk.psecrets.merge(tk, plan["source"], plan["project"])
    except tk.psecrets.SecretStoreError as e: return False, str(e)
    tk.psecrets.clear_origin(tk, plan["project"], plan["source"])   # 密钥合并做完（源目录已删净）就摘，赶在写 projects.json 之前：上一轮从它迁入的从此归 project 自己，这个短名以后再并回来按新的一轮算。写盘之后任意一点被杀，from=源 都已摘净，不会留下“拆开了、出处还在”，新短名复用时新值被 _already 跳掉
    _write_split(tk, plan["project"], plan["source"], plan.get("repo") or "")
    # 旧短名名下的“总是允许”不清：授权跟着被授权的那个项目走，短名已不是别名，原项目自然不再承接；只有不可逆的 withdraw 才连规则一起清
    note = tk.tr("project.note.secrets_split", source=plan["source"], project=plan["project"])
    return True, _done_text(tk, plan, [note]) + "\n" + tk.tr("project.done.split_relead", source=plan["source"])


def _build_plan(tk, req):
    do = req.get("do") or ""
    if do == "merge": return plan_merge(tk, req.get("project") or "", req.get("source") or "")
    if do == "move-repo": return plan_move(tk, req.get("project") or "", req.get("repo") or "")
    if do == "withdraw": return plan_withdraw(tk, req.get("project") or "")
    if do == "split": return plan_split(tk, req.get("project") or "", req.get("source") or "", req.get("repo") or "")
    return None


def command(tk, req, ctx):
    """project --do merge/move-repo/withdraw。不带 --confirm 只预演；带 --confirm 重新计算一遍再执行。"""
    try:
        if bad := _M(tk).projects_file_problem(tk): return False, bad   # 文件写坏、repos/aliases 形状不对：预演和确认都先拦，点名文件；不按“没有项目”往下算，也不放行预演
        plan = _build_plan(tk, req or {})
        if plan is None: return False, tk.tr("project.cmd.bad_do")
        if not (req or {}).get("confirm"): return not plan.get("refusals"), preview_text(tk, plan)   # 预演就被拒：ok 为 false，退出码非 0
        plan = _build_plan(tk, req or {})   # 确认时重算：预演到确认之间状态变了按新的算
        if plan.get("refusals"): return False, preview_text(tk, plan)
        hooks = _hooks(ctx)
        if plan["kind"] == "withdraw": return _execute_withdraw(tk, plan, hooks)
        if plan["kind"] == "split": return _execute_split(tk, plan, hooks)
        return _execute_merge(tk, plan, hooks)
    except ValueError as x:
        if "bindings" in str(x): return False, str(x)   # state/bindings.json 写坏：回执说清哪坏了，不抛原始解析异常
        raise
