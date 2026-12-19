#!/usr/bin/env python3
"""PreToolUse 钩子：MCP 工具只给主人本人触发的会话用。

Input:  Claude Code 的 PreToolUse JSON（stdin）；环境变量 FCB_OWNER（1 = 主人本人发的或派的）、FCB_CONFIG
Output: 违规时 exit 2，stderr 写原因（Claude 能看到）；否则 exit 0
Pos:    飞书机器人实例的硬限制，由 claude-settings.json 引用（matcher: mcp__.*）
配置（config.json）:
  mcp_open_to:   这些服务器同事触发的会话也能用（默认空：全部只给主人）。挂哪些 MCP 跟用户级配置走（tasks.mcp_args）
为什么用钩子而不是只给主人的会话挂：所有会话挂同一套 MCP，工具列表一样，缓存前缀才能共用；能不能用由这里按人拦。
带权限范围的运行（FCB_SCHEDULE，或 FCB_SCOPE 指着成员的已批范围）只放“范围-MCP”里列的服务器；FCB_SCOPE 指着默认成员的默认范围
（profile:"default"，P1b MR3）时按普通任务的规则判，主人触发的例外照旧。不是 MCP 的调用直接放行，不读范围文件；MCP 调用遇上读不了的范围文件照旧拦（失败关闭）。
"""

import importlib.util, os, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh

import json, os, sys
import hook_failclosed as _hook_failclosed

_hook_failclosed.install()

def _config_read_failed(e):
    """config.json 读不了/坏了的统一说法（走实例 wfpath.config_read_line 的双语词表；wfpath 读不到时用固定英文）。"""
    w = _hook_failclosed._wfpath() if hasattr(_hook_failclosed, "_wfpath") else None
    if w is not None: return w.config_read_line(e)
    return "config.json unreadable: %s" % e

data = json.load(sys.stdin)
name = data.get("tool_name", "")
_cp = os.environ.get("FCB_CONFIG")
if _cp:
    try:
        with open(_cp, encoding="utf-8") as f: cfg = json.load(f)
        if not isinstance(cfg, dict): raise ValueError(T('最外层不是对象'))
    except Exception as e:
        sys.stderr.write(T('机器人规则：') + _config_read_failed(e) + "\n"); sys.exit(2)
else:
    cfg = {}
if name.startswith("mcp__") and name.count("__") >= 2:   # 设备的 MCP：红线按参数内容拦，主人也一样（设备侧包装脚本是主防线）
    import importlib.util
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _spec = importlib.util.spec_from_file_location("fcb_devices", os.path.join(_root, "devices.py"))
    _dev = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_dev)
    _rc, _msg = _dev.mcp_check(name.split("__")[1], data.get("tool_input") or {})
    if _rc: sys.stderr.write(_msg + "\n"); sys.exit(2)
def _default_scope():
    """FCB_SCOPE 指的是默认成员的范围：v2 头写全（版本 2、词表版本在册、冻结号），profile 是 default、caps 是 *，不带读边界和工具名单。
    是的话 MCP 按普通任务的规则判，主人触发的例外照旧。范围文件读不了、词表读不了就让钩子兜底拦下，不换成默认值接着判。"""
    import importlib.util
    with open(os.environ["FCB_SCOPE"], encoding="utf-8") as f: sc = json.load(f)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 钩子在实例的 hooks/ 下，词表在它上一层
    spec = importlib.util.spec_from_file_location("fcb_permcaps_mcp_guard", os.path.join(root, "permcaps.py"))
    pc = importlib.util.module_from_spec(spec); spec.loader.exec_module(pc)
    if not isinstance(sc, dict) or sc.get("profile") != "default" or sc.get("caps") != "*" or sc.get("read") or sc.get("tools") or sc.get("enforce_read"): return False
    if sc.get("scope_version") != 2 or sc.get("caps_catalog") not in pc.CAPS_CATALOGS: return False
    return isinstance(sc.get("freeze_id"), str) and bool(sc["freeze_id"])


if not name.startswith("mcp__"): sys.exit(0)   # 不是 MCP 的调用不看范围文件（跟升级前一样）：范围文件读坏了也不在这个钩子里拦，工具由 scope_guard 判
sched = os.environ.get("FCB_SCHEDULE")
scoped = bool(sched) or (bool(os.environ.get("FCB_SCOPE")) and not (not sched and _default_scope()))   # 带权限范围（定时运行、带范围的成员）才只放“范围-MCP”
if os.environ.get("FCB_OWNER") == "1" and not scoped:
    sys.exit(0)
server = name.split("__")[1] if name.count("__") >= 2 else ""
if scoped:   # 带权限范围的运行（定时任务、带范围的成员）：只放“范围-MCP”里列的服务器
    try:
        with open(os.environ.get("FCB_SCOPE") or "") as f: allow = json.load(f).get("mcp") or []
    except Exception:
        allow = []
    if server in allow: sys.exit(0)
    sys.stderr.write(T('机器人规则：MCP 服务器 {0} 不在这个定时任务的权限范围里。\n', server)); sys.exit(2)
if server in (cfg.get("mcp_open_to") or []):
    sys.exit(0)
sys.stderr.write(T('机器人规则：MCP 工具（{0}）只给主人本人触发的会话用。这件事请对方找主人。\n', server))
sys.exit(2)
