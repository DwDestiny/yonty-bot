"""Devin ACP 本地协议适配、钩子与配置（门面 app/agents.py 的部件）。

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

__all__ = ('devin_hook_cmd', 'devin_config', 'devin_hook', '_acp_core', 'acp_reason', 'devin_acp_client')
__const__ = ('_ACP_CORE',)

def devin_hook_cmd():
    """写进 Devin 配置的钩子命令：和 agy 同一个监管进程。路径按 shell 加引号，空格、中文路径不会拆错。"""
    here = os.path.dirname(os.path.abspath(ag.__file__))
    return " ".join(shlex.quote(x) for x in ("/bin/sh", os.path.join(here, "hooks", "devin_hook.sh"), sys.executable, os.path.abspath(ag.__file__), str(ag.HOOK_LIMIT_S)))

def devin_config(tk, d, model, rules_file):
    """Devin 这一轮用的配置目录（XDG_CONFIG_HOME）：不导入别家工具的配置（主人的 ~/.claude、MCP、技能都不进来，2026-12-04 实测），
    不开子智能体、不自动更新；每个工具调用先过服务的钩子；守则写成全局规则 AGENTS.md。返回 config.json 的路径。"""
    c = os.path.join(d, "devin"); os.makedirs(c, mode=0o700, exist_ok=True)
    hook = {"matcher": "", "hooks": [{"type": "command", "command": ag.devin_hook_cmd(), "timeout": 60}]}
    cf = os.path.join(c, "config.json")
    tk.fsio.write(cf, json.dumps({"agent": {"model": model}, "read_config_from": dict({k: False for k in ag.DEVIN_IMPORTS}, agents_standard=True),
                                  "subagents_enabled": False, "attribution": False, "auto_update": False, "notify": "never",
                                  "hooks": {"PreToolUse": [hook]}}))
    tk.fsio.write(os.path.join(c, "mcp_config.json"), json.dumps({"mcpServers": {}}))
    try:
        with open(rules_file, encoding="utf-8") as f: rules = f.read()
    except OSError: rules = ""
    tk.fsio.write(os.path.join(c, "AGENTS.md"), rules)
    return cf

def devin_hook(stdin, env=None):
    """Devin 的 PreToolUse 钩子：翻成 Claude 的调用交给实例护栏。返回 (退出码, 标准输出)：2 是拦下（Devin 的钩子别的退出码、超时都是放行，所以出任何错都返回 2）。"""
    env = os.environ if env is None else env
    no = lambda why: (2, json.dumps({"decision": "block", "reason": why}, ensure_ascii=False))
    try:
        d = ag._loads_strict(stdin)
        if not isinstance(d, dict): raise ValueError("hook event is not an object")
        if d.get("hook_event_name") != "PreToolUse": return no(T('这条钩子只接 PreToolUse'))
        name, args, cid = d.get("tool_name") or "", dict(d.get("tool_input") or {}), str(d.get("tool_use_id") or "?")
        cwd = env.get("DEVIN_PROJECT_DIR") or os.getcwd()
        dec = no(T('没跑完'))
        try:
            if env.get("YB_ZERO_TOOLS") == "1": dec = no("this turn must not use any tool"); return dec
            capability = ag.permcaps.capability_of("devin", name)
            original_name = name   # Devin 自己的计划工具：不碰文件、不跑命令，不过护栏；finally 里照样按调用号记一行，工具跑完时的核对才对得上
            if name == "request_scope":   # Devin 要读写工作区外的目录前先申请范围：按读、写那个路径过护栏
                name, args = ("write" if args.get("scope") == "write" else "read"), {"file_path": args.get("path") or ""}
            tool = ag.DEVIN_TOOLS.get(name, "")
            if not tool: dec = no(T('{0} 不在放行的工具里', name)); return dec
            if not capability and name == "glob": capability = ag.permcaps.capability_of("devin", "find_file_by_name")
            if capability and capability in ag.permcaps._deny_capabilities(env.get("YB_DEVIN_DENY") or env.get("YB_ROLE_DENY")): dec = no(T('这个角色不能用 {0}', tool)); return dec
            raw = ""
            own = [os.path.realpath(x) for x in (env.get("XDG_CONFIG_HOME"), os.path.join(env.get("HOME") or "/nonexistent", ".local", "share", "devin")) if x]
            if tool in ("Read", "Write", "Edit", "NotebookRead", "NotebookEdit"):
                pkeys = [k for k in ("file_path", "notebook_path") if k in args]
                if not pkeys: dec = no(T('认不出要读写的路径，按拦下处理')); return dec
                for k in pkeys:
                    if not isinstance(args.get(k), str) or not args.get(k): dec = no(T('认不出要读写的路径，按拦下处理')); return dec
                    fp = ag._abs(cwd, args[k])
                    if any(ag._under(fp, o) for o in own): dec = no(T('Devin 自己的配置和登录目录不能碰')); return dec
                    if not raw: raw = ag._lexical(cwd, args[k])
                    args[k] = fp
            if tool == "Bash" and any(x in str(args.get("command")) for x in ("credentials.toml", ".local/share/devin", env.get("XDG_CONFIG_HOME") or "\0")):
                dec = no(T('不能碰 Devin 的配置和登录凭据')); return dec
            # 带读边界又给了 shell 的范围：命令改写进按同一份范围搭的 bwrap 再执行（P1b MR6）。服务没给这一轮的沙箱命令行、或者改写表达不了，就不放行原命令。
            boxed = tool == "Bash" and ag.shell_boundary_required(env)
            ok, why, upd = ag._guard(tool, args, cwd, d.get("session_id") or "", env, capability, original_name, raw)
            if not ok: dec = no(why); return dec
            if boxed and ag.guard_reason() == ag.SERVICE_MARK: boxed = False   # 服务通道命令不改写，照旧在箱外跑
            if boxed and not str(env.get("YB_SHELL_BOX") or "").strip(): dec = no(ag.tr("agents.shell_box_missing")); return dec
            env_upd = None   # exec/Bash 的 env 不论是否进改写箱都按同一份清洗收敛（含 SERVICE_MARK 箱外路径）
            if tool == "Bash" and "env" in args:
                if not isinstance(args.get("env"), dict): dec = no(ag.tr("agents.shell_rewrite_unmappable")); return dec
                env_upd = ag.clean_exec_env(args.get("env"), env.get("YB_SHELL_HOME") or "")
            # 搜索带上排除（P1b MR5 裁定 1）会给 grep 加 glob_pattern：它是 Devin grep 自己的参数，换得回去；别的多出来的键换不回
            if upd and any(k not in args for k in upd) and not (name == "grep" and set(upd) - set(args) <= {"glob_pattern"}): dec = no(T('护栏改了参数，换不回 Devin 的写法')); return dec
            if tool == "Bash" and "YB_XDG_ORIG" in env:   # devin 进程的 XDG_CONFIG_HOME 是服务给的，它跑的命令换回主人原来的（git、gh 照常找配置）
                import shlex
                orig = env["YB_XDG_ORIG"]
                upd = dict(upd or {}, command=("unset XDG_CONFIG_HOME; " if not orig else f"export XDG_CONFIG_HOME={shlex.quote(orig)}; ") + str((upd or args).get("command") or ""))
            if boxed:
                if not isinstance((upd or args).get("command"), str): dec = no(ag.tr("agents.shell_rewrite_unmappable")); return dec
                upd = dict(upd or {}, command=ag.boxed_shell(env, (upd or args).get("command") or ""))
            if env_upd is not None: upd = dict(upd or {}, env=env_upd)
            if not upd: dec = (0, ""); return dec
            dec = (0, json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": upd}}, ensure_ascii=False)); return dec
        finally:
            with open(env["YB_HOOK_LOG"], "a") as f: f.write(f"DEVIN {cid} {'deny' if dec[0] else 'ok'} {name}\n")
    except Exception as e:
        return no(T('护栏没跑成（{0}），按拦下处理。', type(e).__name__))

_ACP_CORE = None

def _acp_core():
    """同目录的 acp.py 按路径加载：agents.py 在实例里是独立文件，不能靠仓库的包结构。"""
    global _ACP_CORE
    if ag._ACP_CORE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "acp.py")
        spec = importlib.util.spec_from_file_location("yb_acp_" + str(abs(hash(path))), path)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        ag._ACP_CORE = m
    return ag._ACP_CORE

def acp_reason(e):
    """ACP 协议错误翻成给人看的一句；对端返回的原文接在后面。"""
    key = {"bad_json": "agents.acp_bad_json", "too_long": "agents.acp_too_long", "eof": "agents.acp_eof",
           "id_mismatch": "agents.acp_id_mismatch", "protocol_version": "agents.acp_protocol_version",
           "cancelled": "agents.acp_cancelled", "io": "agents.acp_io"}.get(getattr(e, "code", ""), "agents.acp_error")
    return ag.tr(key, detail=(getattr(e, "detail", "") or "")[:200])

def devin_acp_client(argv, stdin, stdout):
    """服务和 devin acp 之间的小客户端：传输走 acp.py 的 JSON-RPC 内核；这里只留 Devin 的云端、模型和事件适配。
    --cloud：每次都显式设 platform、devin_version、repos 并核对；事件和日志落盘前去掉发起人的姓名邮箱；显卡同意后重接同一个会话。"""
    import argparse, queue, threading
    import signal
    acp = ag._acp_core()
    a = argparse.ArgumentParser(); a.add_argument("--bin"); a.add_argument("--model"); a.add_argument("--config"); a.add_argument("--xdg"); a.add_argument("--session", default=""); a.add_argument("--stderr", default="")
    a.add_argument("--cloud", action="store_true"); a.add_argument("--platform", default=""); a.add_argument("--cversion", default=""); a.add_argument("--repos", default=""); a.add_argument("--cwd", default="")
    a.add_argument("--agent-type", default="")
    o = a.parse_args(argv)
    prompt = stdin.read()
    env = dict(os.environ, XDG_CONFIG_HOME=o.xdg, YB_XDG_ORIG=os.environ.get("XDG_CONFIG_HOME", ""))
    def die_with_me():
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL)
    errf, err0 = (open(o.stderr, "a"), os.path.getsize(o.stderr)) if o.stderr else (None, 0)
    cwd = o.cwd or os.getcwd()
    cmd = [o.bin, "--config", o.config, "acp"] + (["--cloud"] if o.cloud else ["--model", o.model]) + (["--agent-type", o.agent_type] if o.agent_type else [])
    proc = ag._spawn_group(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE if o.cloud and errf else errf,
                        cwd=cwd, env=env, preexec_fn=die_with_me)
    client = acp.Client(proc)
    names, sidbox, cp = set(), [""], [None]
    def rescrub():
        if not (o.cloud and cp[0] and o.stderr): return
        cp[0].join(1)
        try:
            with open(o.stderr, "r+b") as f:
                f.seek(err0); raw = f.read().decode("utf-8", "replace"); f.seek(err0); f.truncate(); f.write(ag.cloud_redact(raw, names).encode("utf-8"))
        except OSError: pass
    def on_term(*_):
        if o.cloud:
            try: client.cancel_signal(sidbox[0])
            except (BrokenPipeError, OSError, ValueError):
                client.kill_group(); rescrub(); os._exit(143)   # 取消写不进去时立刻硬杀，不把异常盖成静默成功
            time.sleep(0.3)   # 云端会话关掉终端也不停：先给它取消，再杀本机客户端
        client.kill_group()
        rescrub()
        os._exit(143)
    signal.signal(signal.SIGTERM, on_term)
    def emit(**k):
        if o.cloud: k = ag.cloud_scrub(k, names)
        stdout.write(json.dumps(k, ensure_ascii=False) + "\n"); stdout.flush()
    if o.cloud and errf:
        def cp_err():
            for line in client.p.stderr: errf.write(ag.cloud_redact(line.decode("utf-8", "replace") if isinstance(line, bytes) else line, names)); errf.flush()
        cp[0] = threading.Thread(target=cp_err, daemon=True); cp[0].start()
    def fail(msg):
        try:
            with open(o.stderr, "rb") as f: f.seek(err0); rows = [x.strip() for x in f.read().decode("utf-8", "replace").splitlines() if x.strip()][-4:]
        except OSError: rows = []
        emit(ev="error", msg=str(msg)[:300] + (T('（Devin 日志末尾：{0}）', ' ｜ '.join(rows)[-400:]) if rows else ""))
    def permission(params):
        opts = params.get("options") or []
        if os.environ.get("YB_ZERO_TOOLS") == "1":
            pick = next((x for x in opts if x.get("kind") == "reject_once"), None)
        else:
            pick = next((x for x in opts if x.get("kind") == "allow_once"), None) or next((x for x in opts if x.get("kind") == "reject_once"), None)
        return {"outcome": "selected", "optionId": pick["optionId"]} if pick else {"outcome": "cancelled"}
    def call(method, params, on_update=None):
        try: return client.call(method, params, permission=permission, on_update=on_update)
        except acp.AcpError as e: return {"error": {"message": ag.acp_reason(e)}}
    buf = []
    def flush():
        if buf: emit(ev="text", text="".join(buf)); buf.clear()
    status, gpu, use, done = [""], [False], {}, [False]
    wait_s = float(os.environ.get("YB_DEVIN_REATTACH_S") or 30 * 60)
    def update(u, _params=None):
        if o.cloud: ag.cloud_names(u, names)
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk" and (u.get("content") or {}).get("type") == "text":
            piece = u["content"].get("text") or ""
            if o.cloud: buf.append(piece)   # 云端要先整段脱敏再出流；本机每个增量直接交给上层流式卡片
            elif piece: emit(ev="text", text=piece)
        elif k == "tool_call":
            flush()
            emit(ev="tool", id=u.get("toolCallId"), name=((u.get("_meta") or {}).get("cognition.ai/inferenceToolName") or u.get("kind") or ""), input=u.get("rawInput") or {})
        elif k == "tool_call_update" and u.get("status") in ("completed", "failed"): emit(ev="tool_done", id=u.get("toolCallId"), status=u["status"])
        if o.cloud:
            st = ag.cloud_status(u)
            if st: status[0] = st
            g = ag.cloud_gpu(u)
            if g is not None and not gpu[0]: gpu[0] = True; emit(ev="gpu", url=g)
            for kk, vv in ag.cloud_acu(u).items(): use[kk] = max(use.get(kk, 0.0), vv)
    def reattach():
        r = call("session/load", {"sessionId": sidbox[0], "cwd": cwd, "mcpServers": []})
        if "error" in r: fail(T('重接云端会话失败：{0}', (r.get('error') or {}).get('message'))); return None
        status[0] = ""
        end = time.time() + wait_s
        while time.time() < end:
            try: kind, m = client.q.get(timeout=max(0.05, min(120, end - time.time())))
            except queue.Empty: continue
            if kind == "fatal": fail(ag.acp_reason(m)); return None
            client._dispatch(m, permission, update)
            if status[0] == "blocked": return "blocked"
        client.cancel(sidbox[0])
        fail(T('重接云端会话 {0} 分钟没等到结束的信号（blocked）', f"{wait_s / 60:g}")); return None
    try:
        r = call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
        if "error" in r: return fail(T('初始化失败：{0}', r['error'].get('message')))
        if ((r.get("result") or {}).get("protocolVersion") or 1) != 1: return fail(T('初始化失败：') + ag.tr("agents.acp_protocol_version", detail=(r.get("result") or {}).get("protocolVersion")))
        if o.session:
            r = call("session/load", {"sessionId": o.session, "cwd": cwd, "mcpServers": []})
            sid = o.session
        else:
            r = call("session/new", {"cwd": cwd, "mcpServers": []}); sid = (r.get("result") or {}).get("sessionId") or ""
        sidbox[0] = sid
        if "error" in r or not sid: return fail(T('开会话失败：{0}', (r.get('error') or {}).get('message') or r))
        cur, vals = ag.devin_options(r.get("result"))
        if o.cloud:
            want = {"platform": o.platform, "version": o.cversion, "repos": ag.cloud_repos(o.repos)}
            opts = {x.get("id"): x for x in (r.get("result") or {}).get("configOptions") or [] if isinstance(x, dict)}
            def setopt(k, v):
                nonlocal cur, vals
                s = call("session/set_config_option", {"sessionId": sid, "configId": k, "value": v})
                if "error" not in s: cur.update(ag.devin_options(s.get("result"))[0]); vals.update(ag.devin_options(s.get("result"))[1])
            if "platform" in cur and cur["platform"] != want["platform"]: setopt("platform", want["platform"])
            if "devin_version" in cur: setopt("devin_version", want["version"])
            if "repos" in cur and sorted(ag.cloud_repos(cur["repos"])) != sorted(want["repos"]):
                lst = isinstance((opts.get("repos") or {}).get("currentValue"), list) or "multi" in str((opts.get("repos") or {}).get("type") or "").lower()
                setopt("repos", want["repos"] if lst else ",".join(want["repos"]))
            got = {"platform": cur.get("platform"), "devin_version": cur.get("devin_version"), "repos": ag.cloud_repos(cur.get("repos")), "versions": vals.get("devin_version") or []}
            emit(ev="init", sid=sid, cloud=got)
            if ag.cloud_check(want, got): return
        else:
            if o.session:
                want = ag.devin_want(o.model, vals.get("model"))
                for k in ("model", "thought_level", "speed"):
                    if want[k] and k in cur and cur[k] != want[k]:
                        s = call("session/set_config_option", {"sessionId": sid, "configId": k, "value": want[k]})
                        if "error" not in s: cur.update(ag.devin_options(s.get("result"))[0])
            got = {"model": cur.get("model"), "thought_level": cur.get("thought_level"), "speed": cur.get("speed"), "models": vals.get("model") or []}
            emit(ev="init", sid=sid, **got)
            if ag.devin_check(o.model, got): return
        r = call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]}, update)
        flush()
        if "error" in r: return fail(r["error"].get("message"))
        res = r.get("result") or {}
        stop = res.get("stopReason")
        for _ in range(3):
            if not (o.cloud and gpu[0] and stop == "refusal"): break
            stop = reattach(); flush()
            if stop is None: return
        emit(ev="result", stop=stop, usage=res.get("usage") or {}, **({"cloud_use": use} if use else {}))
        done[0] = True
    finally:
        client.close(sidbox[0], cancel=bool(o.cloud and not done[0]))
        if cp[0]: cp[0].join(3)
        rescrub()
        if errf: errf.close()
