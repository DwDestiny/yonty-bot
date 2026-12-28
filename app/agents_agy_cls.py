"""Antigravity（agy）适配器方法体与钩子接线（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。

Google 的 Antigravity CLI（agy），用主人自己登录的 Google 账号额度。服务是主人一个人的助理，用主人自己的账号做主人的工作。
按官方条款（antigravity.google/docs/faq、/terms 第 6 条、/docs/cli/headless，2026-12-03 读）只做允许的事：原样调用官方的无头模式，
只用文档里有的参数（--input-format/--output-format stream-json、--model、--effort、--conversation、--dangerously-skip-permissions、--sandbox；
零工具单轮另带 --json-schema，见 caps 旁的依据），
提示按官方 stream-json 格式从标准输入给（不进命令行，3.31）；用主人本机原本的 HOME 和
agy 自己缓存的凭据（服务不读、不复制、不另挂），配置只用官方的工作区钩子 .agents/hooks.json，不动主人全局的 ~/.gemini。输出只读 stream-json 事件做展示和判定。
2026-12-03 本机实测：
- 工作区钩子：任务工作树里的 .agents/hooks.json（加进 .git/info/exclude 也照样加载，工作区不在受信列表里也加载）PreToolUse 返回
  {"decision": "deny"} 能硬拦。钩子继承 agy 的环境变量。
  agy 1.5.25 起（2026-12-06 实测）钩子程序起不来、超时、输出不是 JSON、认不出 decision 都按放行处理（以前按拦下）：
  所以 hooks.json 里写的是外壳 hooks/agy_hook.sh 和监管进程 hooks/hook_supervisor.py，入口出什么岔子都回“拒绝”；更新后的自检真跑一轮核对“拒绝”还管用（agent_updates.guard_probe）。
  agy 1.5.30（2026-12-13 实测）ACP 下钩子回 {"decision":"force_ask"} 时，即使会话在 accept-edits 模式也转成 session/request_permission
  （_meta.antigravity.autoReview.trigger.type 是 force_ask_hook）；ACP 传输里护栏的 allow 因此翻成 force_ask，stream-json 里仍是带改写的 allow。
- --sandbox 在这台 Linux 上不限制写工作区外的文件、家目录和联网（实测都成了），所以越界只靠钩子拦（跟本机跑的 Claude 一样靠实例护栏）。
- 漏洞：工作区里另一份同名钩子写 enabled false 能关掉我们的钩子。所以开工前工作树里有不是服务写的 .agents 之类的配置就不开工、换 Claude；
  钩子名每轮随机；写这些目录的文件工具和提到这些目录的 Bash 都在钩子里拦；运行中每次答权限前按服务写时记下的 hash 再核一遍配置没被动过；并且按步号核对每一步工具都经过了我们的钩子，有一步没经过就停。
服务这边按沙箱智能体走（boxed：独立 clone、验证在沙箱里跑、服务替它推分支、失败换 Claude），agy 进程本身不进 bwrap（那要把凭据挂进去）。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

__all__ = ('agy_init', 'agy_transport', 'agy_bin', 'agy_tips', 'agy_ready', 'agy_probe_models', 'agy_hook_log', 'agy__manifest', 'agy__files', 'agy__foreign', 'agy__write_ws', 'agy_prepare', 'agy_reads', 'agy_binds', 'agy_model', 'agy_env', 'agy_prepared_env', 'agy_command', 'agy__cmd', 'agy_stdin', 'agy_chat', 'agy_zero_chat', 'agy_chat_env', 'agy_zero_env', 'agy_chat_stream', 'agy_stream', 'agy_usage', '_agy_spill_steps', '_agy_own_spill', '_agy_credential_names', '_agy_expand', '_agy_has_dotdot', '_agy_gemini_root', '_agy_gemini_readable', '_agy_search_paths', '_agy_credential_path', '_agy_decide', 'agy_hook', 'agy_hook_cmd', 'agy_hook_spec')
__const__ = ('_AGY_CRED_FALLBACK', 'HOOK_LIMIT_S')

def _agy_spill_steps(sid, gemini):
    """agy 当前会话自己落盘的工具输出目录：~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps（gemini 是已经解析过的 ~/.gemini 真实路径）。
    命令输出太长时 agy 把输出存进 steps/<步号>/output.txt，再让模型用 Read 读回来（#296）。会话号必须是干净的一层目录名：没有会话号、带分隔符、
    带上级目录的都算不出来，返回空串（调用方照旧拒）。"""
    if not isinstance(sid, str) or not sid or sid in (".", "..") or any(c and c in sid for c in (os.sep, os.altsep, "\x00")): return ""
    return os.path.join(gemini, "antigravity-cli", "brain", sid, ".system_generated", "steps")

def _agy_own_spill(fp, sid, gemini):
    """这个真实路径是不是当前会话 steps 目录里的工具输出落盘文件（只给 Read 用）。
    路径解析后还要在这个目录里，目录本身不算；steps 目录自己也按真实路径再核一遍（目录链上有软链指到别处的不算），
    所以 steps 里放着软链、指到登录凭据或别的会话的文件不放。别的会话、~/.gemini 下的其他文件都进不了这个目录，照旧拒。"""
    steps = ag._agy_spill_steps(sid, gemini)
    return bool(steps and fp != steps and ag._under(fp, steps) and os.path.realpath(steps) == steps)

_AGY_CRED_FALLBACK = (".claude", ".claude.json", ".ssh", ".aws", ".config", ".gnupg", ".docker", ".kube", ".lark-cli",
                      ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                      ".azure", ".aliyun", ".tccli", ".huaweicloud", ".google", ".boto", ".oci", ".terraform.d")

def _agy_credential_names():
    """wfpath 的那份凭据目录清单（读不到时用同口径的兜底表，只许多不许少）。"""
    w = ag._wfpath()
    return tuple(getattr(w, "CREDENTIAL_HOME_NAMES", None) or ag._AGY_CRED_FALLBACK)

def _agy_expand(cwd, p, env, real=True):
    """agy 给的路径按这一轮的工作区和环境里的 HOME 解析软链/家目录；real=True 返回真实路径，False 只做词法归一（判有没有从 ~/.gemini 里逃出去）。"""
    home = os.path.realpath(env.get("HOME") or os.path.expanduser("~"))
    s = str(p)
    if s == "~": s = home
    elif s.startswith("~/"): s = os.path.join(home, s[2:])
    else: s = os.path.expanduser(s)
    p2 = os.path.join(os.path.realpath(cwd) if not real else cwd, s)
    return os.path.realpath(p2) if real else os.path.normpath(p2)

def _agy_has_dotdot(p):
    return ".." in str(p).replace("\\", "/").split("/")

def _agy_gemini_root(env):
    return os.path.realpath(os.path.join(env.get("HOME") or os.path.expanduser("~"), ".gemini"))

def _agy_gemini_readable(fp, sid, gemini, raw_path, env=None):
    """~/.gemini 下允许 agy 只读的位置：当前会话自己的溢出输出、GEMINI.md、skills、antigravity-cli/skills、antigravity-cli/builtin；
    主人私聊主控另放行只读会话记录（transcript.jsonl / transcript_full.jsonl 及其遍历目录，判法只有 wfpath.owner_transcript_readable 一份）。
    路径已取真实路径；原样路径含 .. 一律不算白名单，软链逃出白名单根目录也不在根目录下。"""
    if ag._agy_own_spill(fp, sid, gemini): return True
    if ag._agy_has_dotdot(raw_path): return False
    env = os.environ if env is None else env
    cfg = None
    path = env.get("FCB_CONFIG")
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            pass
    home = os.path.realpath(env.get("HOME") or os.path.expanduser("~"))
    if (isinstance(cfg, dict) and cfg.get("owner_read_transcripts") is True
            and env.get("FCB_OWNER") == "1" and env.get("FCB_PRIVATE") == "1" and not env.get("FCB_SCOPE")
            and not env.get("FCB_SCHEDULE") and not env.get("FCB_TASK_ID")):
        w = ag._wfpath()
        fn = getattr(w, "owner_transcript_readable", None) if w is not None else None
        if fn is not None and fn(fp, home): return True
    if fp == os.path.join(gemini, "GEMINI.md"): return True
    for d in ("skills", os.path.join("antigravity-cli", "skills"), os.path.join("antigravity-cli", "builtin")):
        if ag._under(fp, os.path.join(gemini, d)): return True
    return False

def _agy_search_paths(tool, args, cwd, env):
    """Grep/Glob/LS 这次调用可能扫到的目标目录（真实路径, 原样路径, 词法路径）；没写路径时是当前工作目录。"""
    out, content = [], ({"pattern", "regex", "query"} if tool == "Grep" else set())
    path_keys = set(ag.AGY_PATH_KEYS) | {"path", "root", "directory", "dir", "cwd"}
    for k, v in args.items():
        if k in content or not isinstance(v, str) or not v: continue
        if k in path_keys or v.startswith(("/", "~")) or ag._agy_has_dotdot(v):
            out.append((ag._agy_expand(cwd, v, env), v, ag._agy_expand(cwd, v, env, real=False)))
    if not out:
        w = os.path.realpath(cwd); out.append((w, "", w))
    return out

def _agy_credential_path(fp, env):
    """真实路径是不是落在主人家目录下的凭据目录里。"""
    home = os.path.realpath(env.get("HOME") or os.path.expanduser("~"))
    p = os.path.normpath(str(fp)).casefold()
    for n in ag._agy_credential_names():
        d = os.path.normpath(os.path.join(home, n)).casefold()
        if p == d or p.startswith(d + os.sep): return True
    return False

def _agy_decide(name, args, cwd, model, sid, env):
    """一次 agy 工具调用按生产的同一套翻译和实例护栏判。返回 (agy 的决定, Claude 工具名, 展示摘要, 护栏改写后的 agy 参数)。
    agy 的钩子入口和 ACP 权限应答都用这里；记账只由真正的钩子入口做。"""
    no = lambda why: {"decision": "deny", "reason": why}
    tool, target, raw_final = name or "?", "", dict(args)
    out = lambda dec: (dec, tool, target, raw_final)
    if not ag.agy_model_ok(env.get("YB_AGY_MODEL") or "", model or ""):
        return out(no(T('要的模型是 {0}，实际是 {1}', env.get('YB_AGY_MODEL'), model)))
    if env.get("YB_ZERO_TOOLS") == "1":
        # 零工具单轮里工具一概拒绝，只有一处例外：agy 1.5.32 在 --json-schema 下用内置、无副作用的 finish 提交结构化结果（2026-12-17 真机实测；
        # 拒了它就重试几轮后放弃，structured_output 恒为 None）。只给服务标明了带 schema 的 stream-json 轮（YB_AGY_SCHEMA，zero_env 给）；
        # 复盘、决策轮和 ACP（没有 --json-schema）不给，别的工具照旧拒。名字差一个字节的不认。
        if name == "finish" and env.get("YB_AGY_SCHEMA") == "1" and env.get("YB_AGY_TRANSPORT") != "acp": return out({"decision": "allow"})
        return out(no("this turn must not use any tool"))
    mapped = ag.AGY_TOOLS.get(name, "")
    if not mapped: return out(no(T('{0} 不在放行的工具里', name)))
    tool = mapped
    capability = ag.permcaps.capability_of("agy", name)
    cl, conflict = ag._merge_aliases(args, ag._agy_keymap(tool))
    if conflict: return out(no(T('参数有两种写法且内容不一致：') + T('、').join(conflict)))
    target = ag._hook_target_text(tool, cl)
    if capability and capability in ag.permcaps._deny_capabilities(env.get("YB_AGY_DENY") or env.get("YB_ROLE_DENY")): return out(no(T('这个角色不能用 {0}', tool)))
    g = ag._agy_gemini_root(env)
    if tool in ag.AGY_FILE_TOOLS:
        if not isinstance(cl.get("file_path"), str) or not cl.get("file_path"): return out(no(T('认不出要读写的路径，按拦下处理')))
        fp = ag._agy_expand(cwd, cl["file_path"], env); lex = ag._agy_expand(cwd, cl["file_path"], env, real=False)
        if tool != "Read" and any(p in ag.AGY_DOTDIRS for p in fp.split(os.sep)): return out(no(ag.tr("agents.agy_config_dir")))
        if (ag._under(fp, g) or ag._under(lex, g)) and not (tool == "Read" and ag._agy_gemini_readable(fp, sid, g, cl["file_path"], env)):
            return out(no(T('agy 自己的目录（含登录凭据）不能碰')))
    if tool in ("Grep", "Glob", "LS"):
        for fp, raw, lex in ag._agy_search_paths(tool, cl, cwd, env):
            if (ag._under(fp, g) or ag._under(lex, g)) and not ag._agy_gemini_readable(fp, sid, g, raw, env):
                return out(no(T('agy 自己的目录（含登录凭据）不能碰')))
    bash_cwd = os.path.realpath(cwd)
    if tool == "Bash":
        if ag._agy_bash_refs_config(cl.get("command")): return out(no(ag.tr("agents.agy_config_dir")))
        if "antigravity-oauth-token" in str(cl.get("command")): return out(no(T('不能碰 agy 的登录凭据')))
        # run_command 自带的 Cwd/cwd：按当前工作目录解析成真实路径；指向 ~/.gemini、agy 配置目录或凭据目录直接拒绝，
        # 并把有效工作目录交给护栏，避免 Cwd=~/.ssh 后用相对路径绕过路径检查。
        ck = [k for k in args if str(k).lower() == "cwd"]
        if len(ck) > 1 and len({ag._canonical(args[k]) for k in ck if isinstance(args[k], str)}) > 1:
            return out(no(T('参数有两种写法且内容不一致：') + T('、').join(sorted(str(k) for k in ck))))
        if ck:
            if not isinstance(args[ck[0]], str) or not args[ck[0]]: return out(no(ag.tr("agents.shell_rewrite_unmappable")))
            bash_cwd = ag._agy_expand(cwd, args[ck[0]], env)
        if any(p in ag.AGY_DOTDIRS for p in bash_cwd.split(os.sep)): return out(no(ag.tr("agents.agy_config_dir")))
        if ag._under(bash_cwd, g) or ag._agy_credential_path(bash_cwd, env): return out(no(T('agy 自己的目录（含登录凭据）不能碰')))
    # 带读边界又给了 shell 的范围：命令改写进按同一份范围搭的 bwrap 再执行（P1b MR6）。服务没给这一轮的沙箱命令行就不放行，不退回只在护栏层判。
    # 实例护栏照旧判原命令；ACP 答不了改写（agy_acp 的权限应答只在 allow 且不改写时放行），这类活开工前就改走 stream-json 或不开工。
    boxed = tool == "Bash" and ag.shell_boundary_required(env)
    ok, why, upd = ag._guard(tool, cl, bash_cwd, sid or "", env, capability, name)
    if not ok: return out(no(why))
    if boxed and ag.guard_reason() == ag.SERVICE_MARK: boxed = False   # 本实例的服务通道命令：形状精确、带不了别的命令，照旧在箱外跑（箱里写不了成员任务的状态）
    if boxed and not str(env.get("YB_SHELL_BOX") or "").strip(): return out(no(ag.tr("agents.shell_box_missing")))
    back = ag._agy_backmap(tool, args)
    if upd and any(k not in back and k not in args for k in upd): return out(no(T('护栏改了参数，换不回 agy 的写法')))
    overwrite = {back.get(k, k): v for k, v in (upd or {}).items()}
    if boxed: overwrite[back.get("command", "command")] = ag.boxed_shell(env, (upd or {}).get("command") or cl.get("command") or "")
    if not overwrite: return out({"decision": "allow"})
    dec = {"decision": "allow", "overwrite": overwrite}
    ag._finite_json(dec["overwrite"])
    raw_final.update(overwrite)
    target = ag._hook_target_text(tool, dict(cl, **overwrite))
    return out(dec)

def agy_hook(stdin, env=None):
    """agy 的 PreToolUse 钩子（hooks.json 里写的命令跑这里）：agy 的事件翻成 Claude 的，交给 agent_hook.py 跑实例的整套护栏，
    结果翻回 agy 的 decision。出任何错都明确回“拒绝”；这条链只注册 PreToolUse，别的事件也拒绝，不再用 {} 透传。
    agy 1.5.25 起钩子自己出错（程序起不来、超时、输出不是 JSON、认不出 decision）按放行处理（2026-12-06 实测），所以 hooks.json 里的命令外面再包一层
    hooks/agy_hook.sh 和 hooks/hook_supervisor.py：这个入口没起来、死了、超时、没输出、没有固定成功标记、输出不是规范 JSON，兜底都替它回“拒绝”。
    ACP 传输里护栏判 allow 也不能直接给 agy（它会把钩子的 allow 当自动批准）：报进这一轮内存账后翻成 force_ask，真正的放行由外壳收到 session/request_permission 时按同一条护栏链当场再判。"""
    env = os.environ if env is None else env
    no = lambda why: {"decision": "deny", "reason": why}
    try:
        d = ag._loads_strict(stdin)
        if not isinstance(d, dict): raise ValueError("hook event is not an object")
        if d.get("hookEventName") != "PreToolUse": return no(T('这条钩子只接 PreToolUse'))
        call = d.get("toolCall") or {}
        name, args, reported_cwd = call.get("name") or "", dict(call.get("args") or {}), str(d.get("cwd") or "")
        cwd, check_cwd = ag._agy_hook_workspace(env)   # 路径判断只用服务给这轮的工作区；agy 报的 cwd 只用来核对，不能拿它改判路径
        mismatched = check_cwd and bool(reported_cwd) and not ag._agy_same_workspace(reported_cwd, cwd)   # 没报 cwd：按工作区算，不拒；同一个目录的不同写法不算不一致
        tool, target, raw_final = name or "?", "", dict(args)
        try:
            dec, tool, target, raw_final = ag._agy_decide(name, args, cwd, d.get("modelName") or "", d.get("conversationId") or "", env)
            if mismatched and dec.get("decision") == "allow": dec = no(ag.tr("agents.agy_cwd_mismatch"))   # 护栏已经拒的，保留护栏更具体的原因
            decision = "allow" if dec.get("decision") == "allow" else "deny"
            fp = ag._agy_fingerprint(tool, raw_final)   # 输入已按严格 JSON 解析；这里失败说明事件或改写本身坏了，外层明确拒绝，不写无法核对的账
            step = (call.get("toolCallId") or call.get("id") or d.get("stepIdx")) if env.get("YB_AGY_TRANSPORT") == "acp" else d.get("stepIdx")
            ag._write_agy_hook_log(env["YB_HOOK_LOG"], step, d.get("modelName"), tool, decision, target, fp, dec.get("reason") or "")   # ACP 按 toolCallId、stream-json 按步号核对；自检按工具、决定和被判的命令核对
            row = {"step": str(step or ""), "model": str(d.get("modelName") or ""), "tool": str(tool or ""), "args": dict(args), "rawInput": dict(raw_final),
                   "decision": decision, "reason": str(dec.get("reason") or ""), "fp": fp, "rewrite": bool(dec.get("overwrite"))}
            if not ag._report_agy_decision(env, row): dec = no(ag.tr("agents.agy_decision_report_failed"))
            if env.get("YB_AGY_TRANSPORT") == "acp" and dec.get("decision") == "allow":
                return {"decision": "force_ask"}   # ACP 下钩子的 allow 会被 agy 当自动批准：改成必定再问服务一次，放行只由 session/request_permission 当场判
            return dec
        except Exception:
            raise
    except Exception as e:
        return no(T('护栏没跑成（{0}），按拦下处理。', type(e).__name__))

HOOK_LIMIT_S = 45   # hooks.json 给外层 60 秒；兜底内部 45 秒回话，留下杀进程组的时间

def agy_hook_cmd():
    """写进 hooks.json 的命令：外壳（/bin/sh）起监管进程，入口出什么岔子都回“拒绝”。
    2026-12-06 用真 agy 1.5.25 实测：command 经 shell 解析，shlex.quote 后路径带空格、中文也能执行；45 秒写在命令参数里，不取环境变量。"""
    here = os.path.dirname(os.path.abspath(ag.__file__))
    return " ".join(shlex.quote(x) for x in ("/bin/sh", os.path.join(here, "hooks", "agy_hook.sh"), sys.executable, os.path.abspath(ag.__file__), str(ag.HOOK_LIMIT_S)))

def agy_hook_spec():
    """hooks.json 里 PreToolUse 的一组钩子；更新自检也用它，保证探针走的是生产那条链路。"""
    return {"matcher": "*", "hooks": [{"type": "command", "command": ag.agy_hook_cmd(), "timeout": 60}]}

def agy_init(self, conf=None):
    self.conf, self.refused, self.workspace, self.config_digest = conf or {}, "", "", ""
    self._zero_schema = False   # 这一轮零工具单轮带不带 schema（只有 stream-json 带）：带的话 zero_env 给 YB_AGY_SCHEMA，钩子凭它放行提交结构化结果的 finish

def agy_transport(self, t=None):
    """这一轮走哪种传输：旧任务记录里留下的 agy_transport 以它为准，其余按配置。"""
    forced = str((t or {}).get("agy_transport") or "")
    if forced in ("stream-json", "acp"): return forced
    return "acp" if self.conf.get("transport") == "acp" else "stream-json"

def agy_bin(self): return os.path.realpath(os.path.expanduser(ag._pinned(self) or ag.live_bin("agy") or self.conf.get("bin") or ag._which_secure("agy") or "/nonexistent/agy"))

def agy_tips(self): return []   # 没有 Claude 专有的工具和拦截（先用待办工具、派子代理这几句只给 Claude）

def agy_ready(self): return self.conf.get("transport", "stream-json") in ("stream-json", "acp") and bool(self.conf.get("model")) and os.access(self.bin(), os.X_OK) and bool(shutil.which("bwrap"))

def agy_probe_models(self):
    """agy 的自动发现：agy models 成功才算能用；退出码非 0 时把输出末尾给主人。"""
    argv = [self.bin(), "models"]
    rc, out, tail, truncated, no_start = ag._cli_meta(argv)
    if rc: return {"ok": False, "login": None, "models": [], "efforts": list(ag.AGY_TIERS), "error": ag._run_failed(argv, tail, no_start)}
    rows, dropped = ag._parse_tab_models(out)
    return {"ok": True, "login": None, "models": rows, "dropped": dropped, "truncated": truncated, "efforts": list(ag.AGY_TIERS), "error": ""}

def agy_hook_log(self, tk, t): return os.path.join(tk.tdir(t["id"]), "agy-hooks.log")

def agy__manifest(self, tk, t):
    if tk.is_persistent_chat_worktree(t): return tk.persistent_chat_agy_manifest(t["worktree"])
    return os.path.join(tk.tdir(t["id"]), "agy-agents.json")

def agy__files(self, tk, wt, allow=True):
    """工作树里 agy 会认的配置目录下的全部文件 {相对路径: sha256 或 symlink:目标}；有不合规软链接返回 None。
    allow=True（任务工作树、ACP 复核）时收经严格校验的仓库技能；chat-ws、零工具单轮传 False，只认服务自己写的那两份。"""
    return ag._agy_config_hashes(wt, allow)

def agy__foreign(self, ws, inst_root="", allow_skills=True):
    """工作区上级到仓库根或实例根的外来 agy 配置；共用 agy_foreign_above，权限应答前也按同一口径现场复查。"""
    return ag.agy_foreign_above(ws, inst_root, allow_skills)

def agy__write_ws(self, tk, ws, rules_file, manifest, allow_skills=False):
    """工作区里已有的 agy 配置必须正好是服务上一轮写的，上级目录里也不能有别人的，否则不开工（返回原因）。然后重写钩子和守则。
    allow_skills=True 只给任务工作树（agy_prepare）：首轮除了服务文件，还允许仓库自带的 .agents/skills、.agent/skills
    （含指向 skills 内部的仓内相对软链）；chat-ws 和零工具单轮传 False，只要出现服务文件以外的东西就不开工。
    续跑轮不管 allow_skills 都要和上一轮的清单一模一样：首轮和次轮之间偷偷塞文件或改内容也拒。"""
    now = self._files(tk, ws, allow_skills)
    try:
        with open(manifest) as f: mine = json.load(f)
    except (OSError, ValueError): mine = {}
    if now is None: return T('工作区里 agy 的配置目录有软链接')
    if now:
        if mine:
            if now != mine:
                # 工作树重建（仅剩与上次完全一致的合法仓库技能，服务写的两份文件均不在）允许重写服务文件；
                # 其余任何增删改（只删一份服务文件、改钩子、改/加技能、加 _agents）一律拒收，且报错名单不为空。
                own = (os.path.join(".agents", "hooks.json"), os.path.join(".agents", "rules", "yonty-bot.md"))
                mine_skills = {k: v for k, v in mine.items() if k not in own}
                if not (allow_skills and now == mine_skills and not ag._agy_bad_skill_entries(ws, now)):
                    diff = sorted(set(now) - set(mine)) or sorted(set(mine) - set(now)) or sorted(now)
                    return T('工作区里有不是服务写的 agy 配置（') + T('、').join(diff)[:120] + "）"
        else:
            bad = ag._agy_bad_skill_entries(ws, now) if allow_skills else sorted(now)
            if bad: return T('工作区里有不是服务写的 agy 配置（') + T('、').join(bad)[:120] + "）"
    up, up_err = self._foreign(ws, getattr(tk, "ROOT", ""), allow_skills)
    if up_err: return ag.tr("agents.git_error.agy_write", getattr(tk, "LANG", "zh"), error=up_err)
    if up: return T('上级目录里有别的 agy 配置（{0}），agy 会一并加载', up)
    try:
        with open(rules_file, encoding="utf-8") as f: rules = f.read()   # 守则加常驻提示词
    except OSError: rules = ""
    if why := tk.rules_size.check(rules, rules, self.__class__, lang=getattr(tk, "LANG", "zh")): return why   # 装不下就不写：字节只在 rules_size 一处算
    a = os.path.join(ws, ".agents")
    hook = ag.agy_hook_spec()
    # 常驻进程每轮都会再进这里：上一轮写的配置一个字没动（规则、钩子规格都还是这份），就原样保留 .agents/ 和 config_digest，
    # 让 YB_AGY_CONFIG_SHA256 不因随机钩子名每轮变化而命中不了常驻 _sig；任何内容不符仍按下面原逻辑失败关闭或全量重写。
    if now and now == mine:
        hj, rb = None, None
        try:
            with open(os.path.join(a, "hooks.json"), encoding="utf-8") as f: hj = json.load(f)
            with open(os.path.join(a, "rules", "yonty-bot.md"), "rb") as f: rb = f.read()
        except (OSError, ValueError) as e:
            ag.log.info("agy workspace config could not be re-read (%s); rewriting it", type(e).__name__)
        keys = list(hj) if isinstance(hj, dict) else []
        if (len(keys) == 1 and keys[0].startswith("yb-guard-") and hj[keys[0]] == {"PreToolUse": [hook]}
                and rb == (ag.AGY_RULES_HEAD + rules).encode("utf-8")):
            self.config_digest = ag._agy_config_digest(now)
            return ""
    os.makedirs(os.path.join(a, "rules"), exist_ok=True)
    tk.fsio.write(os.path.join(a, "hooks.json"), json.dumps({"yb-guard-" + os.urandom(8).hex(): {"PreToolUse": [hook]}}))
    tk.fsio.write(os.path.join(a, "rules", "yonty-bot.md"), ag.AGY_RULES_HEAD + rules)   # 官方的工作区规则；不写 always_on 不加载（实测）
    os.makedirs(os.path.dirname(manifest), exist_ok=True)
    files = self._files(tk, ws, allow_skills)
    tk.fsio.write(manifest, json.dumps(files))
    self.config_digest = ag._agy_config_digest(files)
    return ""

def agy_prepare(self, tk, t):
    """开工前：查、写工作树里的 agy 配置（_write_ws，允许仓库自带技能），再把服务自己写的两份文件加进 .git/info/exclude，不提交。
    只屏蔽这两行，不屏蔽整棵 .agents/：带已跟踪 .agents/skills/ 的仓库照样干净，误建的未跟踪文件也不会被隐藏。"""
    wt = t["worktree"]
    why = self._write_ws(tk, wt, tk.rules_for_task(t), self._manifest(tk, t), allow_skills=True)
    if why: return why
    ex = tk.git(wt, "rev-parse", "--git-path", "info/exclude").stdout.strip()
    if not ex: return T('工作树不是 git 仓库')
    ex = os.path.join(wt, ex) if not os.path.isabs(ex) else ex
    try:
        with open(ex, encoding="utf-8") as f: old = f.read()
    except OSError: old = ""
    lines = old.split("\n")
    keep = [x for x in lines if x != ".agents/"]   # 旧版本屏蔽的是整棵 .agents/：换成下面两条精确的
    add = [w for w in ("/.agents/hooks.json", "/.agents/rules/yonty-bot.md") if w not in keep]
    if add or keep != lines:
        body = "\n".join(keep).rstrip("\n")
        os.makedirs(os.path.dirname(ex), exist_ok=True)
        tk.fsio.write(ex, (body + "\n" if body else "") + "".join(w + "\n" for w in add))
    files = self._files(tk, wt, True)
    tk.fsio.write(self._manifest(tk, t), json.dumps(files))
    self.config_digest = ag._agy_config_digest(files)
    return ""

def agy_reads(self): return [os.path.realpath(os.path.expanduser(p)) for p in self.conf.get("read") or []]

def agy_binds(self, tk, t):
    """服务的沙箱（验证、git）里另外挂的：只有可写的构建缓存。agy 本身不进这个沙箱。"""
    a = []
    for p in self.conf.get("write") or []:
        p = os.path.realpath(os.path.expanduser(p)); os.makedirs(p, exist_ok=True); a += ["--bind", p, p]
    return a

def agy_model(self, t): return t.get("model") or self.conf["model"]

def agy_env(self, tk, t):
    g = lambda k, d: tk.git(t["repo"], "config", k).stdout.strip() or d
    n, m = g("user.name", "yonty-bot"), g("user.email", "yonty-bot@localhost")
    deny = tk.roles().get(t.get("role") or "", {}).get("deny") or []
    e = {"GIT_AUTHOR_NAME": n, "GIT_AUTHOR_EMAIL": m, "GIT_COMMITTER_NAME": n, "GIT_COMMITTER_EMAIL": m, "YB_HOOK_LOG": self.hook_log(tk, t), "YB_HOOK_LIMIT": "40",
         "YB_AGY_MODEL": self.model(t), "YB_AGY_DENY": ",".join(deny), "YB_AGY_TRANSPORT": self.transport(t)}
    out = dict(e, **{k: os.path.expanduser(v) for k, v in (self.conf.get("env") or {}).items()})
    out["YB_AGY_WORKSPACE"] = os.path.realpath(t["worktree"])   # 护栏核对工作区的基准只能由服务定，配置里额外带的 env 不能盖掉
    out.pop("YB_AGY_CONFIG_SHA256", None)
    if self.config_digest: out["YB_AGY_CONFIG_SHA256"] = self.config_digest
    return out

def agy_prepared_env(self, tk, t):
    """command() 写完这一轮工作区配置以后补进进程环境的值；hash 只在 agy-acp 进程的初始环境里，会话改不了它。"""
    return {"YB_AGY_CONFIG_SHA256": self.config_digest} if self.config_digest else {}

def agy_command(self, tk, t, prompt, resume, fork, box):
    """原样的 agy -p，不套 bwrap（box 只给服务自己的验证和 git 用）。工作树里的配置不对就不起 agy，Stream 带着原因，服务按没跑成换 Claude。"""
    tk.fsio.write(self.hook_log(tk, t), "")   # 每轮重新核对钩子
    self.refused = self.prepare(tk, t)
    if self.refused: return [sys.executable, "-c", ""], ""
    cmd = self._cmd(self.model(t), t.get("effort") or "", t["session_id"] if resume else (fork or ""), transport=self.transport(t))
    return cmd, self.stdin(prompt, t)

def agy__cmd(self, model, effort, conv, skip_permissions=True, zero=False, transport=None, schema=None, keepalive=False):
    """按传输拼命令。stream-json 沿用官方无头模式；ACP 起本文件的外壳，提示只经 stdin 里的 JSON-RPC 发给 agy，不进 argv。
    schema 是旁听、验收判断要的结构化输出（只走零工具单轮）：stream-json 用官方的 --json-schema 交给它；ACP 没有这个参数，不带。
    keepalive=True 只给 ACP 外壳多一个 --keepalive（主人私聊常驻多轮）；不传时和原来一字不差。"""
    if (transport or self.transport()) == "acp":
        cmd = [sys.executable, os.path.abspath(ag.__file__), "agy-acp", "--bin", self.bin(), "--model", model]
        if effort in ag.AGY_TIERS or ag.agy_tiered(model): cmd += ["--effort", effort]
        if conv: cmd += ["--session", conv]
        if zero: cmd += ["--zero"]
        if keepalive: cmd += ["--keepalive"]
        return cmd
    cmd = [self.bin(), "--input-format", "stream-json", "--output-format", "stream-json", "--model", model]
    if skip_permissions: cmd += ["--dangerously-skip-permissions"]
    cmd += ["--sandbox"]
    if effort in ag.AGY_TIERS and not ag.agy_tiered(model): cmd += ["--effort", effort]   # 模型名自带档位的（gemini-4-neon-high）再加 --effort agy 拒收（#127）：以模型名为准
    if conv: cmd += ["--conversation", conv]
    if schema: cmd += ["--json-schema", schema]
    return cmd

def agy_stdin(self, prompt, t=None):
    return prompt if self.transport(t) == "acp" else json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"

def agy_chat(self, tk, ws, prompt, conv, model, effort, rules_file, hook_log, keepalive=False):
    """主控的一轮对话：工作区是服务给这个会话单独建的目录（ws），钩子和守则写在里面。返回 (命令, 标准输入, 不开工的原因)。
    keepalive=True：ACP 模式下命令多带 --keepalive（主人私聊常驻多轮）；标准输入仍是回落一次性进程用的原样提示。"""
    self.workspace = os.path.realpath(ws)
    self._zero_schema = False
    why = self._write_ws(tk, ws, rules_file, hook_log[:-4] + ".agents.json")
    if why: return None, "", why
    os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")   # 每轮重新核对钩子
    return self._cmd(model or self.conf["model"], effort, conv, keepalive=keepalive), self.stdin(prompt), ""

def agy_zero_chat(self, tk, ws, prompt, model, effort, rules_file, hook_log, schema=None):
    """零工具单轮：一次性、不续会话；钩子和守则照对话轮写进工作区，但命令行不传 --dangerously-skip-permissions，不自动批准任何工具
    （工具调用一律由钩子拒绝，带 schema 的轮只多放行交结果的内置 finish，见 zero_env）。schema 是旁听、验收判断要的结构化输出：stream-json 用官方的 --json-schema 交给它
    （2026-12-17 实测 agy 1.5.32）；ACP 没有这个参数，带了 schema 就不出命令。"""
    self.workspace = os.path.realpath(ws)
    self._zero_schema = bool(schema) and self.transport() != "acp"
    if schema and self.transport() == "acp": return None, "", ag.tr("agents.acp_no_structured")
    why = self._write_ws(tk, ws, rules_file, hook_log[:-4] + ".agents.json")
    if why: return None, "", why
    os.makedirs(os.path.dirname(hook_log), exist_ok=True); tk.fsio.write(hook_log, "")
    return self._cmd(model or self.conf["model"], effort, "", skip_permissions=False, zero=True, schema=schema), self.stdin(prompt), ""

def agy_chat_env(self, model, hook_log):
    e = {"YB_HOOK_LOG": hook_log, "YB_HOOK_LIMIT": "40", "YB_AGY_MODEL": model or self.conf["model"], "YB_AGY_DENY": "", "YB_AGY_TRANSPORT": self.transport()}
    if self.workspace: e["YB_AGY_WORKSPACE"] = self.workspace
    if self.config_digest: e["YB_AGY_CONFIG_SHA256"] = self.config_digest
    return e

def agy_zero_env(self, model, hook_log):
    """零工具单轮的环境：钩子继承 agy 的环境变量（实测），看到 YB_ZERO_TOOLS 就把每一个工具调用都回“拒绝”，不交给实例护栏判。
    带 schema 的轮（zero_chat 记在 _zero_schema 上，只有 stream-json）另给 YB_AGY_SCHEMA=1：钩子凭它只放行提交结构化结果的内置 finish，别的照旧拒；
    不带的轮（复盘、决策、ACP）这里一定不给，继承环境里有的也去掉。"""
    e = dict(self.chat_env(model, hook_log), YB_ZERO_TOOLS="1")
    if self._zero_schema: e["YB_AGY_SCHEMA"] = "1"
    else: e.pop("YB_AGY_SCHEMA", None)
    return e

def agy_chat_stream(self, model, hook_log, max_requests): return ag.AgyStream(model or self.conf["model"], hook_log, max_requests)

def agy_stream(self, tk, t):
    st = ag.AgyStream(self.model(t), self.hook_log(tk, t), int(self.conf.get("max_requests", 200)))
    st.trouble = self.refused
    return st

def agy_usage(self, tk):
    """agy usage 的输出：分组、窗口、剩余百分比、刷新时间，制表符分隔。刷新时间是 1970 的表示这组模型没在用。"""
    if ag.is_blocked_harness(self.name, tk, self.conf):   # 本机策略禁用：不跑 agy usage
        return ag._usage(self, note=ag.tr("agents.policy_blocked", getattr(tk, "LANG", "zh"), name=self.name))
    try: r = subprocess.run([self.bin(), "usage"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        ag.log.exception("agy usage probe failed")
        return ag._usage(self, note=ag.tr("agents.usage_crashed", getattr(tk, "LANG", "zh"), cmd="agy usage", label=self.label))
    if r.returncode: return ag._usage(self, note=T('agy usage 出错（{0}）：{1}', r.returncode, (r.stderr or r.stdout).strip()[-200:]))
    ws = []
    for line in r.stdout.splitlines():
        f = [x.strip() for x in line.split("\t")]
        if len(f) != 4 or not f[2].endswith("%"): continue
        try: left = max(0.0, min(1.0, float(f[2][:-1]) / 100))
        except ValueError: continue
        win = T('7 天') if "Weekly" in f[1] else T('5 小时') if "Five Hour" in f[1] else f[1]
        ws.append({"name": f"{f[0]} {win}", "left": left, "resets_at": ag._epoch(f[3])})
    return ag._usage(self, windows=ws) if ws else ag._usage(self, note=T('agy usage 的输出认不出来'))
