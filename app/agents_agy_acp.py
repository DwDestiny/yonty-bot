"""Antigravity（agy）ACP JSON-RPC 协议、常驻交互与事件流解析（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

__all__ = ('_agy_deny_stall_s', 'agy_acp', '_acp_not_found', '_perm_outcome', '_epoch', 'AgyStream')
__const__ = ('AGY_DENY_STALL_S', 'AGY_DENY_CANCEL_S', 'AGY_DENY_NUDGES', 'AGY_SILENT_REPLY', 'ACP_NOT_FOUND')

AGY_DENY_STALL_S = 60    # 被拒以后这么多秒没有新步骤，就算 agy 停住了（线上记录：第 11 步被拒以后 5 分钟没有新步骤，直到整轮超时）

AGY_DENY_CANCEL_S = 5    # 推它一下发的 session/cancel 这么多秒没答：agy 不理，这一轮按没跑完收尾

AGY_DENY_NUDGES = 1      # 一轮里只推一次：推完又停就收尾，不一遍遍续提示

AGY_SILENT_REPLY = re.compile(r"\s*\[[^\]\n]{1,12}\]\s*")   # 只有一个方括号记号的回话（[不回]）：服务的话不并进去，不把“不回”变成回话

def _agy_deny_stall_s():
    """被拒以后多久没新步骤算停住：缺省 AGY_DENY_STALL_S。YB_AGY_DENY_STALL_S 只给测试把等待换小（外壳是服务起的子进程，改不了模块全局），
    只认比缺省小的正数，其余一律用缺省。"""
    try: v = float(os.environ.get("YB_AGY_DENY_STALL_S") or "")
    except ValueError: return ag.AGY_DENY_STALL_S
    return v if 0 < v < ag.AGY_DENY_STALL_S else ag.AGY_DENY_STALL_S

def agy_acp(argv, stdin, stdout):
    """服务和 agy acp 之间的客户端：提示只走 stdin 的 JSON-RPC；输出翻成 agy stream-json 的事件形状，上层仍用 AgyStream。
    --keepalive 时同一个 agy acp 进程常驻：一次 initialize/开会话/设模型，之后按行读 stdin 的 JSON 用户消息（Claude stream-json 同形），
    每轮重置局部判定状态并先复查工作区配置，再发 init、跑 session/prompt、发 result；发生配置改动、异常取消、被拒后停住、非正常 stopReason
    或协议错误就发完 ERROR 后退出循环关进程，绝不复用被污染的进程。不带 --keepalive 时是一次性单轮，行为不变。
    钩子入口把每次判定（调用号、工具、完整参数、放行/拒绝、原因）经这一轮自己的 Unix 套接字报进内存账；这份账只能加拒绝：
    同一调用号或同一指纹报过 deny 就 reject_once，allow 只作展示，不作放行依据。Allow 的唯一依据是服务当场用生产护栏链判这次请求：
    工具名取 tool_call 通知和请求本身（两处一致），参数取请求里的完整 rawInput，工作区、身份、角色、会话用服务自己知道的值；
    护栏 allow 且不改写参数才 allow_once。没通知、工具名不一致、同号第二次请求、零工具单轮、判不出都 reject_once。
    每次答权限前还核对工作区里的 agy 配置和服务这一轮写进去的 hash 一致、上级目录没有外来配置；不一致就拒绝这次、发 session/cancel 收掉这一轮。
    协议错误、模型或思考档不符都不发提示、不回落旧传输。"""
    import argparse, signal, tempfile
    acp = ag._acp_core()
    a = argparse.ArgumentParser(); a.add_argument("--bin", required=True); a.add_argument("--model", required=True); a.add_argument("--effort", default=""); a.add_argument("--session", default=""); a.add_argument("--zero", action="store_true"); a.add_argument("--keepalive", action="store_true")
    o = a.parse_args(argv)
    prompt = None if o.keepalive else stdin.read()
    errf = tempfile.TemporaryFile()
    decisions = ag._AgyDecisionService()
    env = dict(os.environ, YB_AGY_TRANSPORT="acp", YB_AGY_DECISION_SOCK=decisions.path)
    ag._become_child_subreaper()
    proc = ag._spawn_group([o.bin, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf, cwd=os.getcwd(), env=env)
    decisions.root = proc.pid
    client, sidbox, done = acp.Client(proc), [""], [False]
    stop = [False]
    def on_term(*_): stop[0] = True; client.interrupt()
    signal.signal(signal.SIGTERM, on_term)
    def emit(**k): stdout.write(json.dumps(k, ensure_ascii=False) + "\n"); stdout.flush()
    def fail(msg, tail=True):
        """回这一轮的失败。tail=False 不附 agy 日志末尾：对端的 404 原话会从那里漏出来（#296）。"""
        errf.seek(0); log = errf.read().decode("utf-8", "replace").strip()[-300:] if tail else ""
        emit(event="result", result={"status": "ERROR", "error": (str(msg) + (ag.tr("agents.acp_log_tail", tail=log) if log else ""))[:500]})
    permission_seen, permission_allowed, tool_calls, tool_call_conflicts = set(), set(), {}, set()
    config_changed, posthoc_cancel = [""], [""]
    session_note = [""]
    def workspace_config_changed(ws):
        """每次答权限前核对：工作区里的 agy 配置仍是服务这一轮写的那份。hash 在 agy-acp 的初始环境里，会话改不掉。"""
        if config_changed[0]: return True
        expected = os.environ.get("YB_AGY_CONFIG_SHA256") or ""
        if not expected and not os.environ.get("YB_AGY_WORKSPACE"): return False   # 测试直接起外壳、不是服务的一轮：没有可核对的基准
        current = ""
        if expected:
            try:
                files = ag._agy_config_hashes(ws)
                current = ag._agy_config_digest(files) if files is not None else ""
            except (OSError, ValueError): current = "read-error"   # 核不出来就等于不一致：拒绝并取消这一轮
        if not expected or current != expected:
            config_changed[0] = ag.tr("agents.agy_workspace_changed")
        if not config_changed[0]:
            up, up_err = ag.agy_foreign_above(ws)
            if up_err: config_changed[0] = ag.tr("agents.git_error.agy_check", error=up_err)
            elif up: config_changed[0] = ag.tr("agents.agy_foreign_config", path=up)
        return bool(config_changed[0])
    def cancel_unapproved_tool():
        """已经执行、服务又没有放行的工具调用：发 ACP 取消；最后的失败原因优先用更具体的配置改动原因。"""
        if not posthoc_cancel[0]: posthoc_cancel[0] = ag.tr("agents.agy_unmediated_tool")
        client.cancel(sidbox[0])
    def tool_update_matches(u, note):
        """tool_call_update 里带回来的名字、kind、rawInput/args 必须和 tool_call 是同一个形状；没带的字段不补猜。"""
        uname = ag._agy_acp_tool(u)[1]
        if uname != "?" and uname != note[0]: return False
        if "kind" in u and str(u.get("kind") or "") != note[2]: return False
        for key in ("rawInput", "args"):
            if key in u and (not isinstance(u.get(key), dict) or not ag._same_json_value(u.get(key), note[1])): return False
        return True
    def posthoc_read_path(tid, note, ws):
        """没问权限就完成的调用能不能按工作区内只读放过：形状、零工具、账目、上级配置、生产护栏全过才给路径。"""
        if o.zero or os.environ.get("YB_ZERO_TOOLS") == "1" or tid in tool_call_conflicts or note[2] != "read": return "", ""
        if workspace_config_changed(ws): return "", ""
        fp = ag._agy_workspace_read_path(note[0], note[1], ws, sidbox[0])
        if not fp: return "", ""
        mapped = ag.AGY_TOOLS.get(note[0], "")
        full_fp = ag._agy_fingerprint(mapped, note[1]) if mapped else ""
        if not mapped or decisions.denied(tid, full_fp): return "", ""
        dec, _tool, _target, _raw_final = ag._agy_decide(note[0], note[1], ws, os.environ.get("YB_AGY_MODEL") or o.model, sidbox[0], os.environ)
        return (fp, full_fp) if dec.get("decision") == "allow" and not dec.get("overwrite") else ("", "")
    def permission(params):
        tc = params.get("toolCall") or {}
        tid, req_name = str(tc.get("toolCallId") or tc.get("id") or ""), ag._agy_acp_tool(tc)[1]
        raw = tc.get("rawInput")
        repeated = tid in permission_seen
        permission_seen.add(tid)
        allow, why = False, ""
        try:
            note = tool_calls.get(tid)
            ws = os.path.realpath(os.path.expanduser(os.environ.get("YB_AGY_WORKSPACE") or os.getcwd()))
            changed = workspace_config_changed(ws)
            mapped = ag.AGY_TOOLS.get(req_name, "")
            fp = ag._agy_fingerprint(mapped, raw) if mapped and isinstance(raw, dict) else ""
            shape_ok = bool(not changed and not repeated and tid and tid not in tool_call_conflicts and note and note[0] == req_name
                            and isinstance(raw, dict) and ag._same_json_value(note[1], raw)
                            and sidbox[0] and os.environ.get("YB_ZERO_TOOLS") != "1" and not o.zero)
            if shape_ok and not decisions.denied(tid, fp):
                # 号、工具、被判对象三样都要和通知里的一致（secfix F：rawInput 不一致当顶替，拒）。
                # 放行只看服务当场跑的生产护栏链：cwd 是服务给这一轮的工作区，模型、身份、角色和会话环境都是外壳自己这份；
                # agy 报来的 cwd、套接字报告里的字段、工作区里会话能写的配置都不当依据。护栏要改写参数时 ACP 改不了请求，按拒绝。
                dec, _tool, _target, _raw_final = ag._agy_decide(req_name, raw, ws, os.environ.get("YB_AGY_MODEL") or o.model, sidbox[0], os.environ)
                allow = bool(dec.get("decision") == "allow" and not dec.get("overwrite"))
                why = "" if allow else (dec.get("reason") or ag.tr("agents.agy_denied_rewrite"))
            else:
                hook = decisions.row(tid) or {}   # 钩子先拒过的：回执用钩子记下的具体原因
                why = (str(hook.get("reason") or "") if hook.get("decision") == "deny" else "") or ag.tr("agents.agy_denied_before")
        except Exception as e:
            allow, why = False, T('护栏没跑成（{0}），按拦下处理。', type(e).__name__)
        outcome = ag._perm_outcome(params, allow)
        if allow and outcome.get("outcome") == "selected": permission_allowed.add(tid)
        else: denied(tid, req_name, raw if isinstance(raw, dict) else {}, why)   # 答了拒：记下这一步，之后 agy 不动就推它
        if config_changed[0]: return outcome, lambda: client.stop(sidbox[0])   # 先答这次权限，再按取消约定收这一轮
        return outcome
    def call(method, params, on_update=None, watch=None):
        return client.result(method, params, permission=permission, on_update=on_update, watch=watch)
    # 被拒后不再动（#296 线上记录：第 11 步 Read 被拒以后 5 分钟没有新步骤，直到整轮超时）。ACP 的权限应答里没有带原因的字段，
    # 所以服务这边兜：钩子拒了、权限答了拒，AGY_DENY_STALL_S 秒里没有新的工具调用，就 session/cancel 这一条提示，对端答 cancelled 后
    # 续一句“上一步被拒：原因…，换个做法或交回”；只推 AGY_DENY_NUDGES 次，推了不理、推完又停就按没跑完收尾，回执写明被拒的是哪一步、为什么。
    stall = {"denied": None, "alive": time.time(), "ids": set(), "nudged": 0, "nudging": 0.0, "last": {}, "note": ""}
    stall_why, deny_stall_s = [""], ag._agy_deny_stall_s()
    def denied(step, tool, raw, why):
        """agy 这一步被拒了（钩子拒的、权限答拒的都算）：记下哪一步、为什么。之后没有新的工具调用就由 check() 推它。"""
        name = ag.AGY_TOOLS.get(tool or "", tool or "?")
        cl, _conflict = ag._merge_aliases(dict(raw) if isinstance(raw, dict) else {}, ag._agy_keymap(name))   # 认不出工具、参数不是对象：被判对象就是工具名
        stall["denied"] = {"step": str(step or "?"), "tool": name, "target": ag._hook_target_text(name, cl), "why": str(why or "")[:200]}
        if step: stall["ids"].add(str(step))
    decisions.on_deny = lambda row: denied(row.get("step"), row.get("tool"), row.get("args"), row.get("reason"))
    def check():
        """等 session/prompt 回话时每隔一会儿看一次：被拒以后没新步骤就推它（只推一次），推了不理、推完又停就收尾。零工具单轮不推。"""
        d, now = stall["denied"], time.time()
        if stall["nudging"]:
            if now - stall["nudging"] >= ag.AGY_DENY_CANCEL_S: close_stalled(ag.tr("agents.agy_denied_cancel_ignored", **stall["last"], idle=int(deny_stall_s)))
            return
        if not d or o.zero or now - stall["alive"] < deny_stall_s: return
        if stall["nudged"]: return close_stalled(ag.tr("agents.agy_denied_stalled", **d, idle=int(deny_stall_s)))
        stall["nudged"], stall["nudging"], stall["last"] = stall["nudged"] + 1, now, dict(d)
        stall["note"] = ag.tr("agents.agy_denied_note", **d, idle=int(deny_stall_s))
        client.cancel(sidbox[0])
    def close_stalled(msg):
        """收尾：再取消一次，叫醒等响应的线程，按没跑完交回（原因写明被拒的是哪一步）。"""
        stall_why[0], stall["note"] = msg, msg
        client.rearm(sidbox[0]); client.cancel(sidbox[0]); client.interrupt()
    watch = None
    if not o.zero and os.environ.get("YB_ZERO_TOOLS") != "1":
        watch = type("_Watch", (), {"every": min(1.0, deny_stall_s / 4), "check": staticmethod(check)})()
    text, usage = [], {"input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0}
    def reset_turn():
        """常驻每轮开始前重置本轮局部状态：权限账、配置改动、停住状态、文字和用量、判定服务里上一轮的记忆都清掉。"""
        permission_seen.clear(); permission_allowed.clear(); tool_calls.clear(); tool_call_conflicts.clear()
        config_changed[0], posthoc_cancel[0], stall_why[0] = "", "", ""
        stall.update({"denied": None, "alive": time.time(), "ids": set(), "nudged": 0, "nudging": 0.0, "last": {}, "note": ""})
        text.clear()
        for k in usage: usage[k] = 0
        decisions.reset()
    def update(u, _params=None):
        stall["alive"] = time.time()
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk" and (u.get("content") or {}).get("type") == "text":
            text.append(u["content"].get("text") or "")
            emit(event="step_update", step_update={"step_type": "agent_response", "state": "ACTIVE", "text_delta": u["content"].get("text") or ""})
        elif k == "tool_call":
            tid, name, raw = ag._agy_acp_tool(u)
            kind = str(u.get("kind") or "")
            if tid:
                if tid not in stall["ids"]: stall["denied"] = None   # 被拒以后又有新的工具调用：它接着干了，这一条不用推
                old = tool_calls.get(tid)
                if old and (old[0] != name or old[2] != kind or not ag._same_json_value(old[1], raw)): tool_call_conflicts.add(tid)
                else: tool_calls[tid] = (name, raw, kind)
            emit(event="step_update", step_update={"step_type": "tool", "state": "ACTIVE", "step_index": tid, "tool_name": name, "tool_info": {"parameters": raw}})
        elif k == "usage_update":
            for dk, sk in (("input_tokens", "inputTokens"), ("cache_read_tokens", "cachedReadTokens"), ("output_tokens", "outputTokens")):
                usage[dk] = max(usage[dk], u.get(sk) or u.get(dk) or 0)
        elif k == "tool_call_update" and u.get("status") in ("completed", "failed"):
            tid, uname = str(u.get("toolCallId") or u.get("id") or ""), ag._agy_acp_tool(u)[1]
            note = tool_calls.get(tid)
            hook = decisions.row(tid) or {}
            verified = tid in permission_allowed
            hook_error = ""
            unapproved = u.get("status") == "completed" and not verified
            if unapproved and tid not in permission_seen and note and tool_update_matches(u, note):
                ws = os.path.realpath(os.path.expanduser(os.environ.get("YB_AGY_WORKSPACE") or os.getcwd()))
                try:
                    fp, full_fp = posthoc_read_path(tid, note, ws)
                    if fp:
                        try:
                            model = os.environ.get("YB_AGY_MODEL") or o.model
                            ag._write_agy_hook_log(os.environ.get("YB_HOOK_LOG") or "", tid, model, "Read", "allow", fp, full_fp,
                                                ag.tr("agents.agy_unhooked_workspace_read"), source=ag.tr("agents.agy_posthoc_source"))
                        except (OSError, ValueError, TypeError, RecursionError) as e:
                            hook_error = type(e).__name__ + ": " + str(e)
                        else:
                            verified = True
                except Exception as e:
                    hook_error = type(e).__name__ + ": " + str(e)
            emit(event="step_update", step_update={"step_type": "tool", "state": "DONE" if u.get("status") == "completed" else "ERROR", "step_index": tid, "tool_name": uname if uname != "?" else (note[0] if note else ""),
                                                   "hook_verified": verified, "hook_model": hook.get("model") or os.environ.get("YB_AGY_MODEL") or o.model, "hook_error": hook_error})
            if unapproved and not verified: cancel_unapproved_tool()
    def prompt_turn(prompt_text):
        """跑一条 session/prompt（含被拒后推一次的重试）并发 result。返回 success/bad_stop/fatal（fatal 已发过 ERROR）。"""
        while True:
            r = call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": prompt_text}]}, update, watch)
            if not (stall["nudging"] and r.get("stopReason") == "cancelled"): break
            # 推它一下：这一条是被外壳取消的、对端答了 cancelled。会话还能用：续发“上一步被拒…换个做法或交回”，接着读这一轮
            stall["nudging"], stall["alive"] = 0.0, time.time()
            client.rearm(sid)
            prompt_text = ag.tr("agents.agy_denied_nudge", **stall["last"], idle=int(deny_stall_s))
        if config_changed[0] or posthoc_cancel[0]:
            fail(config_changed[0] or posthoc_cancel[0]); return "fatal"
        emit(event="step_update", step_update={"step_type": "agent_response", "state": "DONE", "text_delta": "", "usage": dict(usage)})
        stop_reason = r.get("stopReason") or ""
        if stop_reason in ("end_turn", "max_tokens", "max_turn_requests"):
            response = "".join(text)
            if stall["note"] and response.strip() and not ag.AGY_SILENT_REPLY.fullmatch(response):
                response = stall["note"] + "\n\n" + response   # 推过一下：回执开头写明被拒的是哪一步、为什么（“不回”的照旧不回）
            emit(event="result", result={"status": "SUCCESS", "response": response, "conversation_id": sid})
            return "success"
        emit(event="result", result={"status": "ERROR", "error": ag.tr("agents.acp_bad_stop", stop=stop_reason or "unknown"), "conversation_id": sid})
        return "bad_stop"
    def read_request():
        """常驻模式按行读 stdin：SIGTERM 时最多 0.2 秒就醒过来退出，不被阻塞的读拖住。"""
        if stop[0]: return None
        ready = select.select([stdin], [], [], 0.2)[0]
        if stop[0]: return None
        if not ready: return ""
        line = stdin.readline()
        return line if line else None
    try:
        init = client.initialize()
        new_session = lambda: call("session/new", {"cwd": os.getcwd(), "mcpServers": []})
        if o.session:
            try:
                if ag._acp_cap(init, "resume"): r = call("session/resume", {"sessionId": o.session, "cwd": os.getcwd(), "mcpServers": []})
                elif ag._acp_cap(init, "load") or ag._acp_cap(init, "loadSession"): r = call("session/load", {"sessionId": o.session, "cwd": os.getcwd(), "mcpServers": []})
                else: raise acp.AcpError("rpc_error", "session resume/load is not available")
                sid = o.session
            except acp.AcpError as e:
                if not ag._acp_not_found(e): raise
                # 上一轮被服务停掉的会话续不回来（对端回 NOT_FOUND 404，#296）：另开一个新会话把这一轮跑完，只换一次；
                # 结果里的会话号是新会话的，调用方存下它，下一轮续的就是新会话。提示开头说明换了新会话，别让它把“继续”当成接着上一段。
                r, sid = new_session(), None
                session_note[0] = ag.tr("agents.acp_session_reset")
        else:
            r, sid = new_session(), None
        if sid is None: sid = r.get("sessionId") or ""   # 新开的会话号由对端给；续上的会话号就是 --session 给的那个
        sidbox[0] = sid
        if not sid: raise acp.AcpError("rpc_error", "session id is empty")
        cur, vals = ag._acp_options(r)
        mid, tid = ag._agy_acp_ids(cur)
        if not mid or not tid: raise acp.AcpError("rpc_error", "model/thinking session options are missing")
        want_model, want_th = o.model, o.effort if o.effort in ag.AGY_TIERS else ""
        if ag.agy_tiered(o.model): want_model, _sep, want_th = o.model.rpartition("-")
        def setopt(k, v):
            nonlocal cur
            s = call("session/set_config_option", {"sessionId": sid, "configId": k, "value": v})
            cur.update(ag._acp_options(s)[0])
        if cur.get(mid) != want_model: setopt(mid, want_model)
        if cur.get(tid) != want_th: setopt(tid, want_th)
        modeid, want_mode = ag._agy_acp_mode_id(cur), "default"
        if modeid and cur.get(modeid) != want_mode: setopt(modeid, want_mode)   # 用户级或旧会话带进 accept-edits/plan 时，服务这一轮仍按 default：编辑和命令都要问
        got_model, got_th = cur.get(mid), cur.get(tid)
        if got_model != want_model or (want_th and got_th != want_th): return fail(ag.tr("agents.acp_model_mismatch", want_model=want_model, want_th=want_th or "default", got_model=got_model, got_th=got_th or "default"))
        if modeid and cur.get(modeid) != want_mode: return fail(ag.tr("agents.acp_mode_mismatch", want_mode=want_mode, got_mode=cur.get(modeid) or "default"))
        full = got_model + ("-" + got_th if got_th and not ag.agy_tiered(got_model) else "")
        if o.keepalive:
            done[0] = True   # 空闲时没有进行中的这一轮：stdin EOF/SIGTERM 直接关进程，不用发 session/cancel
            while not stop[0]:
                line = read_request()
                if line is None: break
                if line == "": continue
                req = json.loads(line)
                msg = req.get("message") if isinstance(req, dict) else None
                prompt = msg.get("content") if isinstance(msg, dict) else None
                if not isinstance(prompt, str): raise ValueError("user message content must be a string")
                reset_turn()
                ws = os.path.realpath(os.path.expanduser(os.environ.get("YB_AGY_WORKSPACE") or os.getcwd()))
                if workspace_config_changed(ws):
                    fail(config_changed[0]); break   # 被污染的进程绝不复用：发完 ERROR 立即退出循环关闭
                if session_note[0]:
                    prompt = session_note[0] + "\n\n" + prompt; session_note[0] = ""
                emit(event="init", conversation_id=sid, init={"model": full})
                done[0] = False   # session/prompt 在跑：这时收到 SIGTERM 要走取消（先 session/cancel 再杀）
                outcome = prompt_turn(prompt)
                done[0] = True
                if outcome != "success": break
        else:
            if session_note[0]: prompt = session_note[0] + "\n\n" + prompt
            emit(event="init", conversation_id=sid, init={"model": full})
            outcome = prompt_turn(prompt)
            if outcome != "fatal": done[0] = True
    except acp.AcpError as e:
        # 会话不在了：给人看的一句说得清的话，不附对端的 404 原话（#296）
        fail(stall_why[0] or config_changed[0] or posthoc_cancel[0] or (ag.tr("agents.acp_session_gone") if ag._acp_not_found(e) else ag.acp_reason(e)), tail=not ag._acp_not_found(e))
    except (OSError, ValueError) as e:
        fail(stall_why[0] or config_changed[0] or posthoc_cancel[0] or ag.tr("agents.acp_client_error"))
    finally:
        try: client.close(sidbox[0], cancel=not done[0])
        finally:
            ag._kill_orphaned_children()
            decisions.close()

ACP_NOT_FOUND = re.compile(r"not[_ ]?found|requested entity|\(code\s*404\)|\b404\b", re.I)

def _acp_not_found(e):
    """对端的协议错误是不是“这个会话已经不在了”：agy 续一个上一轮被服务停掉的会话时回 NOT_FOUND (code 404): Requested entity was not found（#296）。"""
    return bool(ag.ACP_NOT_FOUND.search(str(getattr(e, "detail", "") or "")))

def _perm_outcome(params, allow):
    """权限选项里挑 allow_once 或 reject_once；没有对应选项就取消这次请求，不编一个空 optionId。"""
    kind = "allow_once" if allow else "reject_once"
    x = next((x for x in (params.get("options") or []) if x.get("kind") == kind), None)
    return {"outcome": "selected", "optionId": str(x.get("optionId") or "")} if x else {"outcome": "cancelled"}

def _epoch(s):
    """ISO 时间 → 时间戳；1970 年（没在用）、认不出来的给 None。"""
    import datetime
    try:
        moment = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if moment.utcoffset() is None: return None   # 没有偏移量的 ISO 时间不能按机器本地时间猜
        v = moment.timestamp()
    except ValueError: return None
    return v if v > 86400 else None

class AgyStream:
    """agy 的 stream-json → Claude 的 stream-json 形状。trouble 非空就该停：模型不对、有一步工具没经过我们的钩子、超了请求上限、agy 自己报错。"""
    quiet = True
    def __init__(self, model, hook_log, max_requests):
        self.model, self.hook_log, self.max = model, hook_log, max_requests
        self.sid, self.buf, self.trouble, self.requests = "", "", "", 0
        self.usage = {"input": 0, "cached": 0, "output": 0}
        self.stream_open = False

    def feed(self, o):
        if not isinstance(o, dict): return []
        out, ev = [], o.get("event")
        if ev == "init":
            self.sid = o.get("conversation_id") or self.sid
            out.append({"type": "system", "subtype": "init", "session_id": self.sid})
            got = (o.get("init") or {}).get("model")
            if not ag.agy_model_ok(self.model, got or ""): self.trouble = T('要的模型是 {0}，实际用了 {1}', self.model, got)
        elif ev == "step_update":
            s = o.get("step_update") or {}
            if s.get("step_type") == "agent_response":
                delta = s.get("text_delta") or ""
                if delta:
                    out += ag._claude_stream_text(delta, not self.stream_open)
                    self.stream_open = True
                    self.buf += delta
                if s.get("state") == "DONE":
                    self.requests += 1
                    u = s.get("usage") or {}
                    for k, n in (("input", "input_tokens"), ("cached", "cache_read_tokens"), ("output", "output_tokens")): self.usage[k] += u.get(n) or 0
                    if self.requests > self.max: self.trouble, self.trouble_kind = T('模型请求超过 {0} 次', self.max), 'agent'
                    out.append(self._msg([{"type": "text", "text": self.buf}] if self.buf.strip() else [],
                                         {"input_tokens": u.get("input_tokens") or 0, "cache_read_input_tokens": u.get("cache_read_tokens") or 0}))
                    self.buf = ""
                    self.stream_open = False
            elif s.get("step_type") == "tool":
                info = s.get("tool_info") or {}
                tid = f"agy-{s.get('step_index')}"
                if s.get("state") == "ACTIVE":   # 翻成 Claude 的工具名和参数名：服务按 Bash 的 command 认办事命令（tasks.py do 的名额）
                    name = ag.AGY_TOOLS.get(s.get("tool_name") or "", s.get("tool_name"))
                    params = info.get("parameters") or {}
                    cl, conflict = ag._merge_aliases(params, ag._agy_keymap(name)) if isinstance(params, dict) else ({}, [])
                    for key in conflict: cl.pop(key, None)   # 事件流没有拒绝通道：两种写法打架时两边都不准下游看见
                    out.append(self._msg([{"type": "tool_use", "id": tid, "name": name, "input": cl}]))
                elif s.get("state") in ("DONE", "ERROR"):
                    out.append({"type": "user", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_result", "tool_use_id": tid}]}})   # 真跑了的一步得经过护栏；ACP 由外壳按它当场的权限判定标明，stream-json 看钩子日志
                    bad_model = lambda actual: T('要的模型是 {0}，实际用了 {1}', self.model, actual)
                    missed = T('护栏钩子没管到第 %s 步（%s）')
                    if "hook_verified" in s:
                        bad_dec = s.get("hook_decision") is not None and s.get("hook_decision") != "allow"
                        if s.get("state") == "DONE" and (s.get("hook_verified") is not True or bad_dec):
                            self.trouble = missed % (s.get("step_index"), s.get("tool_name"))
                        elif s.get("hook_verified") is True and not bad_dec and not ag.agy_model_ok(self.model, s.get("hook_model") or ""):
                            self.trouble = bad_model(s.get("hook_model"))
                    else:
                        seen = self._hooked()
                        bad = [r.get("model") for r in seen if not ag.agy_model_ok(self.model, r.get("model") or "")]
                        if bad: self.trouble = bad_model(bad[0])
                        elif s.get("state") == "DONE":
                            hits = [r for r in seen if str(r.get("step")) == str(s.get("step_index"))]
                            if not hits or any(r.get("decision") != "allow" for r in hits):
                                self.trouble = missed % (s.get("step_index"), s.get("tool_name")) if seen else T('护栏钩子一次都没触发')
        elif ev == "result":
            r = o.get("result") or {}
            if r.get("status") != "SUCCESS": self.trouble = self.trouble or T('agy 报错：{0}', (r.get('error') or r.get('status') or '')[:200])
            else:
                out.append({"type": "result", "result": r.get("response") or "", "session_id": r.get("conversation_id") or self.sid, "is_error": False, "total_cost_usd": 0,
                            "usage": {"iterations": [{"input_tokens": self.usage["input"]}]}, "agent_usage": dict(self.usage, requests=self.requests),
                            **({"structured_output": r["structured_output"]} if isinstance(r.get("structured_output"), dict) else {})})   # 按 --json-schema 出的对象才带；散文、别的形状不带
        return out

    def _msg(self, content, usage=None):
        m = {"content": content}
        if usage: m["usage"] = usage
        return {"type": "assistant", "parent_tool_use_id": None, "message": m}

    def _hooked(self):
        """钩子日志里的结构化记录（步号、模型、决定）；只认一行一个合法 JSON 的 AGY 账，拒绝和缺失都不算已放行。"""
        try:
            with open(self.hook_log, encoding="utf-8", errors="replace") as f: return [r for r in (ag._agy_hook_row(l) for l in f) if r]
        except OSError: return []
