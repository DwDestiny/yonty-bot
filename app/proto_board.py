#!/usr/bin/env python3
"""YCP v1 read-only board snapshot and task list models (standard library only).

Input:  ProtoHandlers (br/tasks/tk/hub), request params, state/projects.json via members, task records/events via tasks
Output: board_snapshot(ph, params) -> {bootId, seq, generatedAt, range, summary, projects, columns, mergedDeliveries};
        tasks_list(ph, params) -> {tasks, total}; sanitize_mr/sanitize_applied_ops/sanitize_ui_prompt for proto events
Pos:    sibling of proto_handlers.py, registered as bot.board.snapshot and bot.tasks.list. Read-only: old tasks without a
        structured mr field get a lazy URL parse from their last done event and are never rewritten.
"""
import datetime, json, os, re, sys, time

try:
    from . import proto_wire as _pw
except ImportError:
    def _load_pw():
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proto_wire.py"); real = os.path.realpath(path)
        for mod in list(sys.modules.values()):
            f = getattr(mod, "__file__", None)
            if f and os.path.realpath(f) == real and hasattr(mod, "YcpError"): return mod
        import importlib.util
        key = "yb_proto_wire_file:" + real; mod = sys.modules.get(key)
        if mod is None:
            spec = importlib.util.spec_from_file_location(key, path); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); sys.modules[key] = mod
        return mod
    _pw = _load_pw()

_RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
_MR_STATES = ("draft", "open", "merged", "closed")
_TERMINAL = ("done", "failed", "lost", "cancelled", "rejected", "expired")
_SECRET_RE = re.compile(r"((?:token|key|secret|passw(?:or)?d|authorization)[\w-]*\s*[=:]\s*(?:(?:bearer|basic)\s+)?|bearer\s+)\S+", re.I)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{12,}|glpat-[A-Za-z0-9_-]{12,})\b")
_DANGER_KEYS = {"value", "secret", "secrets", "token", "password", "passwd", "apikey", "appsecret", "clientsecret",
                "privatekey", "plaintext", "credential", "credentials", "encryptkey"}


def _danger_key(k, v=None):
    low = str(k or "").lower()
    return (not (low == "secret" and isinstance(v, bool))) if low in _DANGER_KEYS else any(x in low for x in ("secret", "token", "password", "passwd", "credential", "privatekey", "plaintext", "apikey"))
_URL_RE = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+")
_PATH_RE = re.compile(r"(?<![\w:])(?:/home/[^/\s\"'<>]+|/Users/[^/\s\"'<>]+)(?:/[^\s\"'<>]*)?")
def _err(code, message, data_code, data=None):
    extra = dict(data) if isinstance(data, dict) else {}; extra.setdefault("code", data_code)
    return _pw.YcpError(code, message, data_code, extra)

def _clean_url(url):
    text = str(url or "").strip().rstrip(".,;)]}")
    if not re.match(r"^https?://", text, re.I): return ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    text = re.sub(r"^(https?://)[^/@\s]+@", r"\1", text, flags=re.I)
    return text[:1000]

def _clean_str(value, limit=500, redact=()):
    if value is None: return ""
    text = str(value)
    text = _SECRET_RE.sub(r"\1***", text)
    text = _SECRET_TOKEN_RE.sub("***", text)
    text = _PATH_RE.sub("<path>", text)
    for path in sorted({str(x) for x in (redact or ()) if x and str(x) != "/"}, key=len, reverse=True):
        text = text.replace(path, "<path>")
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    return text[:limit]

def _iso(ts=None):
    try: dt = datetime.datetime.fromtimestamp(float(time.time() if ts is None else ts), datetime.timezone.utc)
    except (TypeError, ValueError, OSError): dt = datetime.datetime.now(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (dt.microsecond // 1000)

def _number(value):
    if isinstance(value, bool) or value is None: return None
    if isinstance(value, int): return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit(): return int(value.strip())
    return None

def sanitize_mr(raw):
    """Whitelist a structured merge-request dict; extra keys, credentials and paths never pass through."""
    if not isinstance(raw, dict): return None
    state = raw.get("state") if raw.get("state") in _MR_STATES else "draft"
    return {"url": _clean_url(raw.get("url")), "number": _number(raw.get("number")),
            "platform": _clean_str(raw.get("platform"), 60), "state": state,
            "branch": _clean_str(raw.get("branch"), 200), "target": _clean_str(raw.get("target"), 200)}

def sanitize_applied_ops(raw):
    """Sanitize appliedOps: list of {op, summary, reversible, undoHint?}; unknown keys and secret text are dropped."""
    if not isinstance(raw, list): return None
    out = []
    for item in raw[:50]:
        if not isinstance(item, dict): continue
        row = {"op": _clean_str(item.get("op"), 100), "summary": _clean_str(item.get("summary"), 500),
               "reversible": bool(item.get("reversible"))}
        undo = item.get("undoHint")
        if isinstance(undo, str) and undo.strip(): row["undoHint"] = _clean_str(undo, 300)
        out.append(row)
    return out

def sanitize_ui_prompt(raw):
    """Sanitize uiPrompt (e.g. a secret_form descriptor): scalar/list fields only, no plaintext secret keys or values."""
    if not isinstance(raw, dict): return None
    out = {}
    for k, v in list(raw.items())[:40]:
        if not isinstance(k, str) or _danger_key(k, v): continue
        if k == "fields":
            if not isinstance(v, list): continue
            fields = []
            for item in v[:100]:
                if isinstance(item, str): fields.append(_clean_str(item, 200))
                elif isinstance(item, dict):
                    row = {}
                    for fk, fv in list(item.items())[:30]:
                        if not isinstance(fk, str) or _danger_key(fk, fv): continue
                        if isinstance(fv, str): row[fk] = _clean_str(fv, 200)
                        elif fv is None or isinstance(fv, (bool, int, float)): row[fk] = fv
                    fields.append(row)
            out["fields"] = fields
        elif isinstance(v, str): out[k] = _clean_str(v, 500)
        elif v is None or isinstance(v, (bool, int, float)): out[k] = v
        elif isinstance(v, list) and len(v) <= 50 and all(isinstance(x, (str, int, float, bool)) for x in v):
            out[k] = [_clean_str(x, 200) if isinstance(x, str) else x for x in v]
    return out or None

def _parse_mr_url(tk, url):
    clean = _clean_url(url)
    if not clean: return "", None
    ps = getattr(tk, "platforms", None)
    if ps is not None:
        for name in getattr(ps, "PLATFORMS", ()):
            try: link = ps.get(name).parse_mr_url(clean)
            except Exception: link = None
            if link is not None:
                return str(getattr(getattr(link, "repo", None), "platform", "") or name), _number(getattr(link, "number", None))
        try: detected = ps.detect(clean)
        except Exception: detected = None
        if detected is not None: return str(getattr(detected, "platform", "") or getattr(detected, "name", "")), None
    m = re.search(r"/pull/(\d{1,10})(?:[/?#]|$)", clean, re.I)
    if m: return "github", int(m.group(1))
    m = re.search(r"/(?:change_requests|changeRequests|merge_requests|change)/(\d{1,10})(?:[/?#]|$)", clean)
    if m: return "codeup", int(m.group(1))
    return "", None

def _extract_mr_url(tk, text):
    urls = _URL_RE.findall(str(text or ""))
    for raw in urls:
        clean = _clean_url(raw)
        if not clean: continue
        platform, number = _parse_mr_url(tk, clean)
        if platform or number is not None: return clean
    for raw in urls:
        clean = _clean_url(raw)
        if clean and re.search(r"/(?:pull|change_requests|changeRequests|merge_requests|change)/\d+", clean): return clean
    return ""

def _lazy_mr(tk, t):
    tid = t.get("id")
    if tid is None: return None
    try: evs = tk.events(tid)
    except Exception: return None
    done = next((e for e in reversed(evs) if isinstance(e, dict) and e.get("kind") == "done"), None)
    if not done: return None
    text = "\n".join(str(done.get(k) or "") for k in ("text", "body", "note"))
    url = _extract_mr_url(tk, text)
    if not url: return None
    platform, number = _parse_mr_url(tk, url)
    return {"url": url, "number": number, "platform": platform, "state": "draft",
            "branch": _clean_str(t.get("branch"), 200), "target": _clean_str(t.get("target"), 200)}

def _skip_task(tk, t):
    if not isinstance(t, dict): return True
    if t.get("schedule") or t.get("superseded_by") or t.get("cancelled_from") or t.get("cleaned"): return True
    for name in ("is_chat_task", "is_need_root"):
        fn = getattr(tk, name, None)
        if callable(fn):
            try:
                if fn(t): return True
            except Exception: pass
    return False

def _column(status):
    if status in ("pending", "approved"): return "queued"
    if status == "running": return "running"
    if status == "waiting": return "waiting_human"
    if status in _TERMINAL: return "done_recent"
    return ""

def _pending_by_task(tasks_mod, tk):
    try: data = tasks_mod._mod("perms").load(tk)
    except Exception: return {}
    out = {}
    for x in data.get("reqs") or []:
        if not isinstance(x, dict) or x.get("status") != "pending": continue
        aid = str(x.get("id") or "")
        if not aid: continue
        ids = []
        ex = x.get("exec") if isinstance(x.get("exec"), dict) else {}
        if ex.get("type") == "task" and ex.get("ref") not in (None, ""): ids.append(ex.get("ref"))
        to = x.get("to") if isinstance(x.get("to"), dict) else {}
        if to.get("task") not in (None, ""): ids.append(to.get("task"))
        spec = ex.get("spec") if isinstance(ex.get("spec"), dict) else {}
        if spec.get("task") not in (None, ""): ids.append(spec.get("task"))
        for tid in ids:
            key = int(tid) if isinstance(tid, int) or (isinstance(tid, str) and tid.isdigit()) else str(tid)
            out.setdefault(key, aid)
    return out

def _member(mb, tk, member_id):
    if not member_id: return None
    try: return mb.get(tk, member_id)
    except Exception: return None

def _project_names(mb, tk, entries, considered):
    names = {}
    for pid in entries:
        entry = entries.get(pid) if isinstance(entries.get(pid), dict) else {}
        name = entry.get("name") if isinstance(entry.get("name"), str) and entry.get("name").strip() else pid
        names[pid] = name
    for t in considered:
        try: c = mb.container_of_task(tk, t)
        except Exception: c = ""
        if c and c not in names: names[c] = c
    return names

def _task_item(tk, tasks_mod, t, names, pending, now):
    status = str(t.get("status") or "")
    col = _column(status)
    tid = t.get("id")
    aid = pending.get(tid)
    if aid is None and tid is not None: aid = pending.get(str(tid))
    if aid and col not in ("queued", "done_recent"): col = "waiting_human"
    if not col: return None
    mb = tasks_mod.members
    try: project_id = mb.container_of_task(tk, t) or str(t.get("project") or "")
    except Exception: project_id = str(t.get("project") or "")
    member_id = str(t.get("member") or "")
    rec = _member(mb, tk, member_id) if member_id else None
    try: assignee = mb.display(rec) if rec and callable(getattr(mb, "display", None)) else member_id
    except Exception: assignee = member_id
    harness = str(t.get("agent") or (rec or {}).get("agent") or "claude")
    model = str(t.get("model") or (rec or {}).get("model") or "")
    wait_why = ""
    if status == "approved" and t.get("wait_why"):
        fn = getattr(tk, "disp_wait_why", None)
        wait_why = fn(t.get("wait_why")) if callable(fn) else str(t.get("wait_why"))
    elif status == "waiting":
        fn = getattr(tk, "gate_text", None)
        if callable(fn):
            try: wait_why = fn(t) or ""
            except Exception: wait_why = ""
        if not wait_why and t.get("wait_why"):
            fn2 = getattr(tk, "disp_wait_why", None)
            wait_why = fn2(t.get("wait_why")) if callable(fn2) else str(t.get("wait_why"))
        if not wait_why and isinstance(t.get("hold"), dict): wait_why = str(t["hold"].get("why") or "")
    labels = getattr(tk, "LABEL", None)
    stage = str((labels.get(status) if isinstance(labels, dict) else "") or status)
    try: ref = tk.ref(t)
    except Exception: ref = f"{t.get('project') or 'task'}#{t.get('num') or t.get('id') or ''}"
    raw_mr = t.get("mr")
    mr = sanitize_mr(raw_mr) if isinstance(raw_mr, dict) else _lazy_mr(tk, t)
    if isinstance(mr, dict): mr = sanitize_mr(mr)
    redact = (getattr(tk, "ROOT", ""), getattr(tk, "TASK_ROOT", ""), os.path.expanduser("~"), t.get("repo"), t.get("worktree"))
    updated = t.get("updated") or t.get("finished") or t.get("created") or 0
    try: start = float(t.get("launched") or t.get("created") or updated or now)
    except (TypeError, ValueError): start = now
    end_raw = t.get("finished") or (updated if status in _TERMINAL else now)
    try: end = float(end_raw or now)
    except (TypeError, ValueError): end = now
    return {"taskId": tid, "ref": ref, "projectId": project_id, "projectName": names.get(project_id, project_id),
            "title": _clean_str(t.get("title"), 300, redact), "status": status, "column": col,
            "stageLabel": _clean_str(stage, 100, redact), "memberId": member_id,
            "assigneeName": _clean_str(assignee, 200, redact), "harness": _clean_str(harness, 60, redact),
            "model": _clean_str(model, 120, redact), "branch": _clean_str(t.get("branch"), 200, redact),
            "waitWhy": _clean_str(wait_why, 500, redact),
            "updatedAt": _iso(updated) if updated else "", "elapsedSec": int(max(0, end - start)),
            "mr": mr, "pendingApprovalId": aid or None}

def _end_ts(t):
    for key in ("finished", "updated", "created"):
        try:
            val = float(t.get(key) or 0)
            if val > 0: return val
        except (TypeError, ValueError): pass
    return 0.0

def _consider(ph, project):
    tasks_mod, tk = ph._tasks(), ph._tk(); mb = tasks_mod.members
    try: all_tasks = list(tasks_mod.all_tasks())
    except Exception: all_tasks = []
    target = ""
    if project:
        try: target = mb.container_of_name(tk, project)
        except Exception: target = project
    out = []
    for t in all_tasks:
        if _skip_task(tk, t): continue
        if project:
            try: c = mb.container_of_task(tk, t)
            except Exception: c = str(t.get("project") or "")
            if c != target and str(t.get("project") or "") != project: continue
        out.append(t)
    return tasks_mod, tk, mb, out

def board_snapshot(ph, params=None, cancel_event=None):
    params = params if isinstance(params, dict) else {}
    project = params.get("project")
    if project is not None and not isinstance(project, str): raise _err(-32602, "project must be a string", "INVALID_PARAMS")
    rng = params.get("range", "7d")
    if rng is None: rng = "7d"
    if rng not in _RANGES: raise _err(-32602, "range must be 24h, 7d or 30d", "INVALID_PARAMS")
    boot_id, seq = ph.hub.snapshot_anchor(); now = time.time(); window = _RANGES[rng]
    tasks_mod, tk, mb, considered = _consider(ph, project)
    try: entries = mb.pload(tk)
    except Exception: entries = {}
    if not isinstance(entries, dict): entries = {}
    names = _project_names(mb, tk, entries, considered)
    pids = set(entries) | {n for n in names}
    if project:
        try: target = mb.container_of_name(tk, project)
        except Exception: target = project
        containers = {mb.container_of_task(tk, t) for t in considered}
        pids = {p for p in pids if p == target or p == project or p in containers}
    pending = _pending_by_task(tasks_mod, tk)
    items = []
    for t in considered:
        item = _task_item(tk, tasks_mod, t, names, pending, now)
        if item is not None: items.append((item, t))
    columns = {"queued": [], "running": [], "waiting_human": [], "done_recent": []}
    for item, t in items:
        col = item["column"]
        if col == "done_recent" and now - _end_ts(t) > window: continue
        columns[col].append(item)
    for col in columns: columns[col].sort(key=lambda x: (x.get("updatedAt") or "", x.get("taskId") or 0), reverse=True)
    open_prs, merged_prs, merged = 0, 0, []
    for item, t in items:
        mr = item.get("mr")
        if not isinstance(mr, dict): continue
        if mr.get("state") in ("draft", "open"): open_prs += 1
        if mr.get("state") == "merged":
            merged_prs += 1
            if now - _end_ts(t) <= window: merged.append(item)
    merged.sort(key=lambda x: (x.get("updatedAt") or "", x.get("taskId") or 0), reverse=True)
    stats = {}
    for item, _t in items:
        pid = item["projectId"]
        st = stats.setdefault(pid, {"runningCount": 0, "openPrCount": 0, "waitingHumanCount": 0, "totalCount": 0})
        st["totalCount"] += 1
        if item["column"] == "running": st["runningCount"] += 1
        if item["column"] == "waiting_human": st["waitingHumanCount"] += 1
        mr = item.get("mr")
        if isinstance(mr, dict) and mr.get("state") in ("draft", "open"): st["openPrCount"] += 1
    projects = []
    for pid in sorted(pids):
        entry = entries.get(pid) if isinstance(entries.get(pid), dict) else {}
        lead = None
        if callable(getattr(mb, "lead_of", None)):
            try: lead = mb.lead_of(tk, pid)
            except Exception: lead = None
        lead_id = lead_display = lead_harness = lead_model = None
        if isinstance(lead, dict):
            lead_id = lead.get("name") or None
            try: lead_display = mb.display(lead) if callable(getattr(mb, "display", None)) else lead_id
            except Exception: lead_display = lead_id
            lead_harness = lead.get("agent") or "claude"; lead_model = lead.get("model") or ""
        st = stats.get(pid) or {"runningCount": 0, "openPrCount": 0, "waitingHumanCount": 0, "totalCount": 0}
        projects.append({"projectId": pid, "name": names.get(pid, pid), "leadMemberId": lead_id,
                         "leadDisplayName": lead_display, "leadHarness": lead_harness, "leadModel": lead_model,
                         "runningCount": st["runningCount"], "openPrCount": st["openPrCount"],
                         "waitingHumanCount": st["waitingHumanCount"], "totalCount": st["totalCount"]})
    summary = {"runningCount": sum(1 for it, _t in items if it["column"] == "running"),
               "openPrCount": open_prs,
               "waitingHumanCount": sum(1 for it, _t in items if it["column"] == "waiting_human"),
               "mergedInRangeCount": len(merged), "mergedPrsCount": merged_prs,
               "doneTasksCount": sum(1 for it in columns["done_recent"] if it.get("status") == "done")}
    return {"bootId": boot_id, "seq": seq, "generatedAt": _iso(now), "range": rng, "summary": summary,
            "projects": projects, "columns": columns, "mergedDeliveries": merged}

def tasks_list(ph, params=None, cancel_event=None):
    params = params if isinstance(params, dict) else {}
    project = params.get("project")
    if project is not None and not isinstance(project, str): raise _err(-32602, "project must be a string", "INVALID_PARAMS")
    status = params.get("status")
    if status is not None and not isinstance(status, str): raise _err(-32602, "status must be a string", "INVALID_PARAMS")
    if status == "": status = None
    tasks_mod = ph._tasks()
    valid = getattr(tasks_mod, "TASK_STATUSES", None)
    if status is not None and isinstance(valid, (tuple, list, set)) and status not in valid:
        raise _err(-32602, "status must be a known task status", "INVALID_PARAMS")
    limit = params.get("limit", 50)
    if limit is None: limit = 50
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 200:
        raise _err(-32602, "limit must be an integer between 1 and 200", "INVALID_PARAMS")
    tasks_mod, tk, mb, considered = _consider(ph, project)
    if status is not None: considered = [t for t in considered if str(t.get("status") or "") == status]
    considered.sort(key=lambda t: int(t.get("id") or 0), reverse=True)
    try: entries = mb.pload(tk)
    except Exception: entries = {}
    if not isinstance(entries, dict): entries = {}
    names = _project_names(mb, tk, entries, considered)
    pending = _pending_by_task(tasks_mod, tk); now = time.time()
    items = []
    for t in considered:
        item = _task_item(tk, tasks_mod, t, names, pending, now)
        if item is not None: items.append(item)
    return {"tasks": items[:limit], "total": len(items)}
