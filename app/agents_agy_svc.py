"""Antigravity（agy）钩子判定服务进程与身份/工作区探活管理（门面 app/agents.py 的部件）。

Input:  门面 app/agents.py 绑定的全局名字（经 ag. 现取）与同目录辅助模块；不 import agents。
Output: 门面绑回的顶层函数/类/常量。
Pos:    由 app/agents.py 按同目录文件路径加载的扁平部件；只放代码，全局名字经 ag. 现取。
"""

import codecs, errno, hashlib, json, logging, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
import importlib.util

__all__ = ('_peer_pid', '_process_kids', '_in_process_tree', '_is_agy_hook_process', '_become_child_subreaper', '_kill_orphaned_children', '_AgyDecisionService', '_report_agy_decision', '_agy_hook_workspace', '_agy_reported_workspace', '_agy_same_workspace', '_agy_hook_row')
__const__ = ('AGY_DECISION_MAX',)

AGY_DECISION_MAX = 2 * 1024 * 1024   # 一条钩子判定上报的硬上限：钩子入口自己的事件上限是 1 MiB

def _peer_pid(conn):
    """Unix 套接字对端的进程号；不是同一个用户的连接不认。"""
    if hasattr(socket, "SO_PEERCRED"):
        try: pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        except OSError: return None
        return pid if uid == os.getuid() else None
    if sys.platform == "darwin":
        try: return struct.unpack("i", conn.getsockopt(0, 0x002, 4))[0]
        except OSError: return None
    return None

def _process_kids():
    """/proc 的父进程 → 子进程表。读不到的单个进程跳过；/proc 本身不可用返回空表（身份核对会失败关闭）。"""
    kids = {}
    try: names = os.listdir("/proc")
    except OSError: return kids
    for x in names:
        if not x.isdigit(): continue
        try:
            with open(f"/proc/{x}/stat", "rb") as f: ppid = int(f.read().rpartition(b")")[2].split()[1])
        except (OSError, ValueError, IndexError): continue
        kids.setdefault(ppid, []).append(int(x))
    return kids

def _in_process_tree(pid, root):
    """pid 是不是 root 这一轮拉起的进程树里的进程。"""
    if not pid or not root: return False
    if pid == root: return True
    kids, seen, stack = ag._process_kids(), {root}, [root]
    while stack:
        cur = stack.pop()
        for x in kids.get(cur, []):
            if x == pid: return True
            if x not in seen:
                seen.add(x); stack.append(x)
    return False

def _is_agy_hook_process(pid):
    """对端是不是 agents.py 的 agy-hook 入口进程（再看进程树；光在树里的任意 Bash 不算）。"""
    try:
        parts = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
    except OSError: return False
    if len(parts) < 4 or parts[-1] != b"": return False
    args = [x.decode("utf-8", "replace") for x in parts if x]
    if len(args) != 3 or args[2] != "agy-hook": return False
    return os.path.realpath(args[1]) == os.path.realpath(ag.__file__)

def _become_child_subreaper():
    """Linux 上让本进程收养这一轮里被遗弃的后代：后台进程 setsid 逃出进程组，也 still 会在父进程退出后落回这里。"""
    if not sys.platform.startswith("linux"): return
    try:
        import ctypes
        ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)   # PR_SET_CHILD_SUBREAPER
    except (AttributeError, OSError): pass

def _kill_orphaned_children():
    """清掉因 subreaper 落到本进程名下的孤儿后代；逐轮杀，后代再落回来再杀。只在本轮根进程收尾后调用。"""
    me = os.getpid()
    for _ in range(20):
        kids = ag._process_kids().get(me, [])
        if not kids: return
        for pid in kids:
            try: os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError): pass
            try: os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, OSError): pass
        time.sleep(0.02)

class _AgyDecisionService:
    """一轮 ACP 的钩子报告内存账。套接字报告只能加拒绝：deny 记下后同号、同指纹都拒；allow 只留作展示，绝不当放行依据。
    进程树和 argv 核对只是少收噪声，不是身份边界：同用户同进程树的进程分不出真假钩子，权限放行不能靠这份账。"""

    def __init__(self):
        self.rows, self.root, self.on_deny = [], 0, None   # on_deny：钩子报来一次拒绝时叫一声（外壳据此看 agy 被拒以后还动不动）
        self.dir = tempfile.mkdtemp(prefix="yb-agy-decisions-", dir="/tmp")   # AF_UNIX 路径最多一百来字节：不能跟这一轮可能很深的 TMPDIR
        self.path = os.path.join(self.dir, "decisions.sock")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try: self.sock.bind(self.path)
        finally: os.umask(old)
        self.sock.listen(32)
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self):
        while True:
            try: conn, _ = self.sock.accept()
            except OSError: return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _trusted(self, conn):
        pid = ag._peer_pid(conn)
        return bool(pid and ag._in_process_tree(pid, self.root) and ag._is_agy_hook_process(pid))

    def _valid(self, obj):
        if not isinstance(obj, dict): return False
        if set(obj) != {"v", "step", "model", "tool", "args", "rawInput", "decision", "reason", "fp", "rewrite"}: return False
        if obj.get("v") != 1 or obj.get("decision") not in ("allow", "deny") or not isinstance(obj.get("rewrite"), bool): return False
        if not all(isinstance(obj.get(k), str) for k in ("step", "model", "tool", "reason", "fp")): return False
        if not isinstance(obj.get("args"), dict) or not isinstance(obj.get("rawInput"), dict): return False
        try: return obj["fp"] == ag._agy_fingerprint(obj["tool"], obj["rawInput"])
        except (TypeError, ValueError, RecursionError): return False

    def _serve(self, conn):
        try:
            conn.settimeout(3)
            ok, data = False, b""
            if self._trusted(conn):
                while len(data) <= ag.AGY_DECISION_MAX and not data.endswith(b"\n"):
                    part = conn.recv(65536)
                    if not part: break
                    data += part
                if len(data) <= ag.AGY_DECISION_MAX and data.endswith(b"\n"):
                    try:
                        obj = ag._loads_strict(data[:-1].decode("utf-8"))
                        ok = self._valid(obj)
                        if ok:
                            self.rows.append({k: obj[k] for k in ("step", "model", "tool", "args", "rawInput", "decision", "reason", "fp", "rewrite")})
                            if obj["decision"] == "deny" and self.on_deny:
                                try: self.on_deny(self.rows[-1])
                                except Exception as e: ag.log.warning("deny note for the shell failed: %s", type(e).__name__)   # 只是提醒外壳：报不成这一次就不推，钩子的拒绝本身不受影响
                    except (UnicodeDecodeError, ValueError, RecursionError): ok = False
            conn.sendall((b'{"ok":true}\n' if ok else b'{"ok":false}\n'))
        except OSError: pass
        finally:
            try: conn.close()
            except OSError: pass

    def row(self, step):
        """同一个调用号最近一次判定；没有是 None。"""
        hit = [r for r in self.rows if step and r.get("step") == step]
        return hit[-1] if hit else None

    def denied(self, step, fp):
        """同一个调用号、或同一份完整参数指纹，有没有在这一轮的内存账里拒过。"""
        return any(r.get("decision") == "deny" and ((step and r.get("step") == step) or (fp and r.get("fp") == fp)) for r in self.rows)

    def reset(self):
        """清空上一轮的判定记忆（常驻进程每轮开始前调）：旧调用号、旧指纹不串到下一轮。"""
        self.rows.clear()

    def close(self):
        try: self.sock.close()
        except OSError: pass
        try: os.unlink(self.path)
        except OSError: pass
        try: os.rmdir(self.dir)
        except OSError: pass

def _report_agy_decision(env, row):
    """钩子入口把这一次判定同步报给这一轮 ACP 外壳的内存账。ACP 里报不上就是这次钩子判拒；stream-json 没有这条通道。"""
    if env.get("YB_AGY_TRANSPORT") != "acp": return True
    path = env.get("YB_AGY_DECISION_SOCK") or ""
    if not path: return False
    try:
        data = (ag._canonical(dict(row, v=1)) + "\n").encode("utf-8")
        if len(data) > ag.AGY_DECISION_MAX: return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(path)
            s.sendall(data)
            ans = b""
            while not ans.endswith(b"\n") and len(ans) < 1024:
                part = s.recv(1024)
                if not part: break
                ans += part
        try: return bool(ag._loads_strict(ans.decode("utf-8").strip()).get("ok"))
        except (UnicodeDecodeError, ValueError, AttributeError): return False
    except (OSError, ValueError, TypeError, RecursionError): return False

def _agy_hook_workspace(env):
    """agy 钩子这一轮的工作区：(路径判断用的 cwd, 能不能拿它核对 agy 报的 cwd)。
    生产上由服务写进 YB_AGY_WORKSPACE（任务轮是任务工作树，对话轮是这个会话自己的工作区）。没有这份环境时，只有钩子进程的 cwd
    是工作区配置目录（实测是 <工作区>/.agents）才能推出工作区；别的直接调用没有可靠基准，只判路径、不判 cwd 不一致。"""
    configured = str(env.get("YB_AGY_WORKSPACE") or "")
    if configured: return os.path.realpath(os.path.expanduser(configured)), True
    here = os.path.realpath(os.getcwd())
    if os.path.basename(here) in ag.AGY_DOTDIRS: return os.path.realpath(os.path.dirname(here)), True
    return here, False

def _agy_reported_workspace(reported, workspace):
    """agy 报来的 cwd 归一成真实路径；相对路径按这轮的工作区算，不按钩子进程当时所在的目录算。
    写成 file:// 地址的（ACP 的 cwd 可以写成地址，file:///目录 或 file://localhost/目录）先还原成路径。"""
    r = re.sub(r"^file://(?:localhost)?(?=/)", "", str(reported or ""))
    return os.path.realpath(os.path.join(workspace, os.path.expanduser(r)))

def _agy_same_workspace(reported, workspace):
    """agy 报来的 cwd 和这一轮的工作区是不是同一个目录：同一个目录的不同写法算一致，不拒。
    先比真实路径（软链、尾斜杠、. 和 ..、开头多一个斜杠都归一）；写法还不同、但两边都是现成的目录时比设备号和 inode
    （挂载点的另一种写法、不区分大小写或 Unicode 写法的文件系统：按写法解析不出同一条真实路径，目录却是同一个）。
    子目录、上级目录、不存在的路径、指向文件的都不一致。"""
    want, got = os.path.realpath(workspace), ag._agy_reported_workspace(reported, workspace)
    if want == got: return True
    if not (os.path.isdir(got) and os.path.isdir(want)): return False   # 有一边不是现成的目录（子目录以外的写法、不存在的、指向文件的）：只认真实路径的比法
    a, b = os.stat(got), os.stat(want)   # 上一行刚确认是现成的目录，这里再出错就照常抛出：钩子入口按“护栏没跑成”拦下并写明原因
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)

def _agy_hook_row(line, tag="AGY"):
    """一行结构化钩子账；不是 JSON、不是这套字段都不算。tag 是 "AGY" 时认 agy 的步号账，是 "GUARD" 时认实例护栏的触发账（ZCode 核对钩子真的跑过）。"""
    try: row = json.loads(line)
    except ValueError: return None
    if not isinstance(row, dict) or row.get("tag") != tag: return None
    if tag == "GUARD":
        if row.get("event") != "PreToolUse": return None
        if not all(isinstance(row.get(k), str) for k in ("tool", "target")): return None
        if not row.get("tool"): return None
        return row
    if tag != "AGY": return None
    if row.get("decision") not in ("allow", "deny"): return None
    if not all(isinstance(row.get(k), str) for k in ("step", "model", "tool", "target")): return None
    if "fp" in row and not isinstance(row.get("fp"), str): return None
    if "why" in row and not isinstance(row.get("why"), str): return None
    return row
